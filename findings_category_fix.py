#!/usr/bin/env python3
"""사람이 원문을 읽고 정한 명단대로만 경고서한 지적의 분류를 바꾼다. 기본은 미리보기(읽기만).

왜 따로 있나: grm-findings-reclassify 는 경고서한을 일부러 건너뛰고(적재 때 앞부분만으로 분류하는 계약), 181 의 후보
반영은 '기타 품질시스템' 행만 다룬다. 옛 규칙이 잘못 넣은 분류를 원문 대조로 바로잡을 길이 없었다.

명단(docs/findings_category_fix_*.json): {"schema_version", "source", "items": [{"finding_id", "from", "to",
"text_sha256", "reason"}]}. text_sha256 은 사람이 읽은 그 글의 지문이다.

한 행이라도 지금 상태가 명단과 다르면(없음·분류 다름·글 바뀜·공개 아님) **아무 행도 쓰지 않고** 멈춘다. 이미 바뀐 행은
건너뛰므로 중간에 끊겨도 같은 명단으로 다시 돌리면 이어진다. `--reverse` 는 같은 명단을 거꾸로(to → from) 적용하고,
적용할 때는 쓰기 전에 이번에 바꿀 행만 담은 되돌리기 명단도 남긴다. category_code·category_label_ko 만 쓴다.

exit: 명단·자격증명·조회 오류 2 · 명단과 다르거나 쓰기 실패 1 · 그 외 0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import grm_findings as gf
from grm_common import SOURCE_FDA_WL

SCHEMA_VERSION = "grm-findings-category-fix/v1"
_SELECT = "finding_id,source,category_code,scope_status,review_status,finding_text"
_CHUNK = 50
_TIMEOUT_S = 30


def load_list(path: str) -> list[dict[str, str]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("명단 schema_version 이 다르다")
    if data.get("source") != SOURCE_FDA_WL:
        raise ValueError("경고서한 명단만 받는다")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("명단 items 가 비었다")
    seen: set[str] = set()
    for it in items:
        fid = str(it.get("finding_id") or "")
        if not fid.startswith("finding-") or fid in seen:
            raise ValueError(f"finding_id 가 없거나 겹친다: {fid or '(빈 id)'}")
        seen.add(fid)
        if it.get("from") not in gf.CATEGORY_BY_CODE or it.get("to") not in gf.CATEGORY_BY_CODE or it["from"] == it["to"]:
            raise ValueError(f"분류 코드가 잘못됐다: {fid}")
        if len(str(it.get("text_sha256") or "")) != 64 or not it.get("reason"):
            raise ValueError(f"text_sha256·reason 이 없다: {fid}")
    return items


def reverse(items: list[dict[str, str]]) -> list[dict[str, str]]:
    return [{**it, "from": it["to"], "to": it["from"]} for it in items]


def judge(item: dict[str, str], row: dict[str, Any] | None) -> str:
    """change(바꿀 행) · done(이미 바뀜) · mismatch:<이유>. 순수."""
    if row is None:
        return "mismatch:not_found"
    if row.get("source") != SOURCE_FDA_WL:
        return "mismatch:source"
    if row.get("scope_status") != "ok" or row.get("review_status") == "rejected":
        return "mismatch:not_public"
    if hashlib.sha256(str(row.get("finding_text") or "").encode("utf-8")).hexdigest() != item["text_sha256"]:
        return "mismatch:text_changed"
    now = row.get("category_code")
    return "change" if now == item["from"] else "done" if now == item["to"] else "mismatch:category"


def run(items: list[dict[str, str]], *, apply: bool, get_fn: Callable[[list[str]], list[dict[str, Any]]],
        patch_fn: Callable[[dict[str, str]], int], undo_path: str = "") -> dict[str, Any]:
    ids = [it["finding_id"] for it in items]
    rows = {r["finding_id"]: r for i in range(0, len(ids), _CHUNK) for r in get_fn(ids[i:i + _CHUNK])}
    table = [{**it, "now": (rows.get(it["finding_id"]) or {}).get("category_code"),
              "outcome": judge(it, rows.get(it["finding_id"]))} for it in items]
    todo = [it for it, r in zip(items, table) if r["outcome"] == "change"]
    bad = sum(1 for r in table if r["outcome"].startswith("mismatch"))
    report = {"schema_version": SCHEMA_VERSION, "apply": apply, "listed": len(items), "to_change": len(todo),
              "already": len(items) - len(todo) - bad, "mismatch": bad, "changed": 0, "failed": [], "rows": table}
    if not apply or bad or not todo:
        return report
    if undo_path:
        Path(undo_path).write_text(json.dumps({"schema_version": SCHEMA_VERSION, "source": SOURCE_FDA_WL,
                                               "items": reverse(todo)}, ensure_ascii=False, indent=1) + "\n",
                                   encoding="utf-8")
    for it in todo:
        try:
            matched = patch_fn(it)
        except RuntimeError as exc:
            report["failed"].append(f"{it['finding_id']}: {exc}")
            continue
        if matched == 1:
            report["changed"] += 1
        else:
            report["failed"].append(f"{it['finding_id']}: {matched}행")
    return report


def _request(method: str, base: str, key: str, params: dict[str, str], body: dict[str, str] | None = None
             ) -> list[dict[str, Any]]:
    import requests
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Prefer": "return=representation"}
    try:
        resp = requests.request(method, f"{base}/rest/v1/findings", headers=headers, params=params, json=body,
                                timeout=_TIMEOUT_S)
    except requests.exceptions.RequestException as exc:   # 키가 섞일 수 있어 예외 이름만 남긴다
        raise RuntimeError(type(exc).__name__) from None
    if resp.status_code >= 400:
        raise RuntimeError(f"http_{resp.status_code}")
    data = resp.json()
    if not isinstance(data, list):
        raise RuntimeError("응답 형식")
    return data


def patch_request(item: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """(필터, 본문). 미리보기 뒤에 값이 달라졌으면 필터가 0행을 잡는다."""
    return ({"finding_id": f"eq.{item['finding_id']}", "category_code": f"eq.{item['from']}",
             "source": f"eq.{SOURCE_FDA_WL}", "scope_status": "eq.ok", "select": "finding_id"},
            {"category_code": item["to"], "category_label_ko": gf.CATEGORY_BY_CODE[item["to"]].label_ko})


def _markdown(report: dict[str, Any]) -> str:
    ko = lambda c: gf.CATEGORY_BY_CODE[c].label_ko if c in gf.CATEGORY_BY_CODE else str(c)  # noqa: E731
    lines = [f"### 분류 바로잡기 — {'적용' if report['apply'] else '미리보기(쓰기 없음)'}", "",
             f"명단 {report['listed']}행 · 바꿀 행 **{report['to_change']}** · 이미 바뀜 {report['already']} · "
             f"명단과 다름 **{report['mismatch']}** · 바꿈 {report['changed']} · 실패 {len(report['failed'])}", ""]
    if report["mismatch"]:
        lines += ["**명단과 다른 행이 있어 아무것도 쓰지 않습니다.**", ""]
        lines += [f"- {r['finding_id']}: {r['outcome']} (지금 {ko(r['now'])})" for r in report["rows"]
                  if r["outcome"].startswith("mismatch")] + [""]
    lines += [f"- 실패 {f}" for f in report["failed"]]
    lines += ["| 지금 → 바꿀 분류 | 행 |", "|---|---|"]
    moves = Counter((r["from"], r["to"]) for r in report["rows"] if r["outcome"] == "change")
    lines += [f"| {ko(a)} → {ko(b)} | {n} |" for (a, b), n in moves.most_common()]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="명단대로만 경고서한 지적의 분류를 바꾼다(기본 미리보기).")
    p.add_argument("--list", required=True, help="docs/findings_category_fix_*.json")
    p.add_argument("--reverse", action="store_true", help="같은 명단을 거꾸로 적용(되돌리기)")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--output", default="category_fix_report.json")
    p.add_argument("--undo", default="category_fix_undo.json", help="적용할 때 남기는 되돌리기 명단")
    p.add_argument("--summary-md", default="")
    p.add_argument("--supabase-url", default="")
    p.add_argument("--service-role-key", default="")
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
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
    try:
        report = run(reverse(items) if args.reverse else items, apply=args.apply, undo_path=args.undo,
                     get_fn=lambda ids: _request("GET", base, key, {"select": _SELECT, "finding_id": f"in.({','.join(ids)})"}),
                     patch_fn=lambda it: len(_request("PATCH", base, key, *patch_request(it))))
    except (RuntimeError, ValueError) as exc:
        print(f"조회 실패: {exc}", file=sys.stderr)
        return 2
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.summary_md:
        Path(args.summary_md).write_text(_markdown(report), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, ensure_ascii=False))
    return 1 if report["mismatch"] or report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
