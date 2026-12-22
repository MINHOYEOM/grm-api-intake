#!/usr/bin/env python3
"""[183 · 2026-12-10] 위반 지적이 아닌 공개 findings(서명 뒤 각주 등)를 '지적 아님'(scope_status=not_finding)으로 숨긴다.

명단 파일(docs/findings_not_finding_*.json, PR 로 머지된 것)만 받는다. 기본은 미리보기 — 행마다 지금 상태를 읽어
DB 함수(grm_findings_exclude)와 같은 조건으로 '숨김 예정/건너뜀(사유)'을 표로 낸다. `--apply` 일 때만 RPC 를
부른다(DB 가 같은 조건을 다시 확인하고, 숨기기 전 값을 findings_exclusions 에 남긴다 · 되돌리기
grm_findings_unexclude). review_status·번역 칸은 쓰지 않는다. 직접 UPDATE 없음.

exit: 자격증명·조회·명단 오류 2 · 적용 실패 또는 DB 가 건너뛴 행이 있으면 1 · 그 외 0.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

SCHEMA_VERSION = "grm-findings-not-finding/v1"
RPC = "grm_findings_exclude"
_TIMEOUT_S = 30
_ROW_SELECT = "finding_id,raw_signal_id,document_id,firm_name,review_status,scope_status"


def load_list(path: str) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("명단 schema_version 이 다르다")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("명단 items 가 비었다")
    seen = set()
    for it in items:
        fid = str(it.get("finding_id") or "")
        if not fid.startswith("finding-") or fid in seen or not str(it.get("reason") or ""):
            raise ValueError(f"명단 항목이 잘못됐다: {fid or '(빈 id)'}")
        seen.add(fid)
    return items


def preview(items: list[dict[str, Any]], rows: list[dict[str, Any]], siblings: list[dict[str, Any]]
            ) -> list[dict[str, Any]]:
    """DB 함수와 같은 조건으로 행마다 판정. 순수(네트워크 없음)."""
    by_id = {str(r.get("finding_id") or ""): r for r in rows}
    batch = {str(it["finding_id"]) for it in items}
    out = []
    for it in items:
        fid = str(it["finding_id"])
        row = by_id.get(fid)
        rec = {"finding_id": fid, "document_id": it.get("document_id", ""), "firm_name": it.get("firm_name", ""),
               "reason": it["reason"]}
        if row is None:
            rec["outcome"] = "skip:not_found"
        elif it.get("expected_raw_signal_id") and row.get("raw_signal_id") != it["expected_raw_signal_id"]:
            rec["outcome"] = "skip:raw_signal_mismatch"
        elif str(row.get("scope_status") or "") != "ok":
            rec["outcome"] = f"skip:not_ok:{row.get('scope_status')}"
        else:
            left = [s for s in siblings if s.get("raw_signal_id") == row.get("raw_signal_id")
                    and str(s.get("finding_id") or "") not in batch
                    and s.get("scope_status") == "ok" and s.get("review_status") != "rejected"]
            # 194: 항목이 allow_last_public_row=true 를 명시하면 마지막 공개 행도 숨긴다(DB 함수와 같은 조건).
            allow_last = it.get("allow_last_public_row") is True
            rec["outcome"] = "exclude" if (left or allow_last) else "skip:no_other_public_row"
            rec["other_public_rows"] = len(left)
        if row is not None:
            rec.update({"review_status": row.get("review_status"), "scope_status": row.get("scope_status")})
        out.append(rec)
    return out


def _get(base: str, key: str, params: dict[str, str]) -> list[dict[str, Any]]:
    import requests
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"}
    resp = requests.get(f"{base}/rest/v1/findings", headers=headers, params=params, timeout=_TIMEOUT_S)
    if resp.status_code >= 400:
        raise RuntimeError(f"findings 조회 http_{resp.status_code}")
    data = resp.json()
    if not isinstance(data, list):
        raise RuntimeError("findings 조회 응답 형식")
    return data


def _rpc(base: str, key: str, items: list[dict[str, Any]], changed_by: str) -> dict[str, Any]:
    import requests
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    payload = [{k: it[k] for k in ("finding_id", "reason", "expected_raw_signal_id", "allow_last_public_row") if it.get(k)} for it in items]
    resp = requests.post(f"{base}/rest/v1/rpc/{RPC}", headers=headers,
                         json={"p_items": payload, "p_changed_by": changed_by}, timeout=_TIMEOUT_S)
    if resp.status_code == 404:
        return {"error": "rpc_missing (migration 183 미적용)"}
    if resp.status_code >= 400:
        return {"error": f"http_{resp.status_code}"}
    data = resp.json()
    return data if isinstance(data, dict) else {"error": "invalid_rpc_response"}


def run(items: list[dict[str, Any]], *, apply: bool, get_fn: Callable[[dict[str, str]], list[dict[str, Any]]],
        rpc_fn: Callable[[list[dict[str, Any]]], dict[str, Any]]) -> dict[str, Any]:
    ids = [str(it["finding_id"]) for it in items]
    rows = get_fn({"select": _ROW_SELECT, "finding_id": "in.(" + ",".join(ids) + ")"})
    rids = sorted({str(r.get("raw_signal_id") or "") for r in rows if r.get("raw_signal_id")})
    siblings = get_fn({"select": "finding_id,raw_signal_id,review_status,scope_status",
                       "raw_signal_id": "in.(" + ",".join(rids) + ")"}) if rids else []
    table = preview(items, rows, siblings)
    report: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "apply": apply, "listed": len(items),
                              "would_exclude": sum(1 for r in table if r["outcome"] == "exclude"),
                              "would_skip": sum(1 for r in table if r["outcome"] != "exclude"),
                              "rows": table}
    if apply:
        res = rpc_fn([it for it, r in zip(items, table) if r["outcome"] == "exclude"]) if report["would_exclude"] else {"excluded": 0, "skipped": []}
        report["result"] = res
    return report


def _markdown(report: dict[str, Any]) -> str:
    head = "적용" if report["apply"] else "미리보기(쓰기 없음)"
    lines = [f"### 지적 아님(183) 숨김 — {head}", "",
             f"명단 {report['listed']}행 · 숨김 예정 **{report['would_exclude']}** · 건너뜀 {report['would_skip']}", ""]
    if "result" in report:
        lines += [f"결과: `{json.dumps(report['result'], ensure_ascii=False)}`", ""]
    lines += ["| finding_id | 업체 | 상태(검수·범위) | 판정 | 서한의 다른 공개 행 |", "|---|---|---|---|---|"]
    for r in report["rows"]:
        lines.append(f"| {r['finding_id']} | {r.get('firm_name', '')} | {r.get('review_status', '-')}·{r.get('scope_status', '-')} | "
                     f"{r['outcome']} | {r.get('other_public_rows', '-')} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="각주 등 지적 아닌 공개 행을 not_finding 으로 숨긴다(기본 미리보기).")
    p.add_argument("--list", required=True, help="docs/findings_not_finding_*.json")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--output", default="findings_exclude_report.json")
    p.add_argument("--summary-md", default="")
    p.add_argument("--supabase-url", default="")
    p.add_argument("--service-role-key", default="")
    args = p.parse_args(argv)
    try:
        items = load_list(args.list)
    except (OSError, ValueError) as exc:
        print(f"명단 오류: {exc}", file=sys.stderr)
        return 2
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    base, key = (normalize_supabase_url(creds[0]), creds[1]) if creds else (None, "")
    if not base or not key:
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 필요", file=sys.stderr)
        return 2
    import raw_versioning as rv
    try:
        report = run(items, apply=args.apply, get_fn=lambda params: _get(base, key, params),
                     rpc_fn=lambda its: _rpc(base, key, its, rv.run_label("findings_exclude")))
    except (RuntimeError, ValueError) as exc:
        print(f"조회 실패: {exc}", file=sys.stderr)
        return 2
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.summary_md:
        Path(args.summary_md).write_text(_markdown(report), encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, ensure_ascii=False))
    res = report.get("result") or {}
    if res.get("error") or res.get("skipped"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
