#!/usr/bin/env python3
"""식약처 행정처분 — 이미 있는 행의 위반내용(EXPOSE_CONT)을 처분 번호로 공고에서 다시 읽어 채우는 CLI.

## 왜 필요한가

12-10 수집분부터 data.go.kr 행정처분 API 가 위반내용 칸 없이 온다. 일일 수집은 공고 상세에서 채우고
(`collect_mfds_admin_action.fill_violation_from_notice`), 이미 있는 행은 원문 갱신(R4, `raw_update`)이
새 값을 얹는다. 그런데 R4 는 **그날 API 가 준 행**만 본다. API 가 창 안에서 더는 돌려주지 않는 행
(12-21 부터 일별 대조의 'DB에만 있음')은 어떤 경로로도 위반내용이 채워지지 않는다.

## 어떻게 채우는가 (수집기·R4 와 같은 함수 — 사본 금지)

1. `--ids` 로 받은 문서의 현재 행을 읽는다(`source=MFDS`, document_id `admin-<처분일련번호>`).
2. 정본에 위반내용이 이미 있으면 건너뛴다(`already_filled`).
3. 공고 상세(`NEDRUG_ADMIN_DETAIL_TPL`)를 수집기와 같은 `http_get_html`(KR egress)로 읽고, 수집기의
   `fill_violation_from_notice`·`parse_notice_violation` 으로 위반내용을 뽑는다.
   공고가 지금도 공개 중인지(`notice_live` = 받아졌고 위반내용 칸이 있고 업체명이 보임)를 함께 기록한다.
4. 공고를 못 읽었거나·내려갔거나·위반내용이 비었으면 **쓰지 않고** 이유를 남긴다.
5. 채운 오늘 판(정본 + 위반내용, `admin_body_full` 은 수집기와 같은 `_body` 로 다시 조립)을
   `raw_update.apply_updates` 에 그대로 넘긴다 — 나빠짐 판정(`decide`)·분류 칸 재계산·
   `raw_signal_apply_version`(옛 판 보관, change_kind=source_update)·지적사항 후속(`raw_body_followup`)이
   일일 수집의 R4 와 **같은 경로**다.

## 실행

기본은 dry-run(쓰기 없음). 번호가 없으면 거부한다. nedrug 는 해외 IP 를 막으므로 워크플로
`grm-mfds-admin-violation-refill.yml`(MFDS_HTTP_PROXY) 또는 국내 IP PC 에서 돌린다.

    python recollect_mfds_admin_violation.py --ids 2026008955,admin-2026008956            # dry
    python recollect_mfds_admin_violation.py --ids 2026008955 --apply --json out.json      # 반영

종료코드: 0 정상 · 1 쓰지 못한 번호가 있음(공고 실패·내려감·비어 있음·없는 번호·나빠짐·반영 실패) · 2 사용법/자격증명 오류.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from types import SimpleNamespace
from typing import Any, Callable

import requests

import collect_mfds_admin_action as adm
import raw_update
import raw_versioning as rv
from collect_intake import SOURCE_MFDS

_ID_PREFIX = "admin-"
_TIMEOUT = 30
_MAX_IDS = 50


def normalize_ids(raw: str) -> list[str]:
    """`2026008955`·`admin-2026008955` 를 모두 받아 document_id(`admin-…`)로. 숫자가 아닌 번호는 버린다."""
    out: list[str] = []
    for part in (raw or "").replace("\n", ",").replace(" ", ",").split(","):
        part = part.strip()
        if part.startswith(_ID_PREFIX):
            part = part[len(_ID_PREFIX):]
        if part.isdigit():
            doc = f"{_ID_PREFIX}{part}"
            if doc not in out:
                out.append(doc)
    return out


def _payload(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def read_notice(stored: dict[str, Any], get_html: Callable[[str], str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """공고 상세를 읽어 (채운 판, 공고 기록). 채우기는 수집기 함수 그대로 — 여기서는 공개 여부만 더 기록한다."""
    seen: dict[str, Any] = {"html": None, "error": ""}

    def _get(url: str) -> str:
        try:
            html_text = get_html(url)
        except Exception as exc:  # noqa: BLE001 — 기록하고 수집기 함수가 사유 표식을 남기게 다시 던진다
            seen["error"] = type(exc).__name__
            raise
        seen["html"] = html_text or ""
        return seen["html"]

    seq = str(stored.get("ADM_DISPS_SEQ") or "")
    filled = adm.fill_violation_from_notice(dict(stored), get_html=_get)
    html_text = seen["html"]
    firm = str(stored.get("ENTP_NAME") or "").strip()
    field_present = html_text is not None and adm.parse_notice_violation(html_text) is not None
    note = {
        "notice_url": adm.NEDRUG_ADMIN_DETAIL_TPL.format(seq=seq),
        "notice_fetch": "ok" if html_text is not None else f"failed:{seen['error'] or 'unknown'}",
        "violation_field_on_page": field_present,
        "firm_on_page": bool(html_text and firm and firm in html_text),
    }
    note["notice_live"] = bool(html_text is not None and field_present and note["firm_on_page"])
    return filled, note


def today_version(filled: dict[str, Any]) -> dict[str, Any]:
    """일일 수집기가 오늘 만들었을 판: 정본 + 위반내용 + (켜져 있으면) 같은 `_body` 로 다시 조립한 admin_body_full."""
    out = dict(filled)
    if adm._admin_body_full_enabled():
        body_full = adm._body(out)
        if body_full.strip():
            out["admin_body_full"] = body_full
    return out


def plan_row(row: dict[str, Any], get_html: Callable[[str], str]) -> dict[str, Any]:
    """한 행의 계획(쓰기 없음). result: already_filled | notice_fetch_failed | notice_not_live |
    notice_unreadable | absent_on_notice | rejected_worse | same | update."""
    stored = _payload(row.get("raw_json"))
    entry: dict[str, Any] = {"document_id": str(row.get("document_id") or "")}
    if str(stored.get("EXPOSE_CONT") or "").strip():
        entry["result"] = "already_filled"
        return entry
    if not str(stored.get("ADM_DISPS_SEQ") or "").strip():
        entry["result"] = "no_disposition_seq"
        return entry
    filled, note = read_notice(stored, get_html)
    entry.update(note)
    status = str(filled.get(adm.VIOLATION_STATUS_KEY) or "")
    text = str(filled.get("EXPOSE_CONT") or "")
    if status:
        entry["result"] = status                       # notice_fetch_failed / notice_unreadable / absent_on_notice
        return entry
    if not note["notice_live"]:
        entry["result"] = "notice_not_live"            # 받긴 했으나 공고로 볼 수 없다 — 채우지 않는다
        return entry
    today = today_version(filled)
    entry.update(new_ec_len=len(text), new_ec_md5=_md5(text))
    d = raw_update.decide(SOURCE_MFDS, stored, today)
    entry["result"] = d["kind"]
    if d["kind"] == "rejected_worse":
        entry["reasons"] = d["reasons"]
    elif d["kind"] == "update":
        entry["changed_fields"] = d["diff_summary"]["changed_fields"]
        entry["today"] = today
    return entry


def fetch_rows(base: str, key: str, doc_ids: list[str]) -> dict[str, dict[str, Any]]:
    """document_id → 현재 행. 서비스키는 로그·예외에 싣지 않는다."""
    wanted = ",".join(f'"{d}"' for d in doc_ids)
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    params = {"select": "raw_signal_id,document_id,source,source_kind,raw_sha256,raw_json,row_json",
              "source": f"eq.{SOURCE_MFDS}", "document_id": f"in.({wanted})"}
    try:
        resp = requests.get(f"{base}/rest/v1/raw_signals", params=params, headers=headers, timeout=_TIMEOUT)
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"raw_signals 조회 실패: {type(exc).__name__}") from None
    if resp.status_code >= 400:
        raise RuntimeError(f"raw_signals 조회 HTTP {resp.status_code}")
    return {str(r.get("document_id") or ""): r for r in resp.json() or []}


def run(doc_ids: list[str], apply: bool, *, base: str, key: str,
        rows: dict[str, dict[str, Any]] | None = None,
        get_html: Callable[[str], str] | None = None,
        apply_updates: Callable[..., tuple[dict[str, Any], dict[str, Any]]] | None = None,
        ) -> dict[str, Any]:
    """주입(rows·get_html·apply_updates)은 시험용. 기본은 실제 DB·네트워크·R4."""
    rows = fetch_rows(base, key, doc_ids) if rows is None else rows
    get_html = get_html or adm.http_get_html
    apply_updates = apply_updates or raw_update.apply_updates
    report: dict[str, Any] = {"mode": "apply" if apply else "dry_run", "requested": len(doc_ids),
                              "rows": [], "not_found": []}
    items = []
    for doc in doc_ids:
        row = rows.get(doc)
        if row is None:
            report["not_found"].append(doc)
            continue
        entry = plan_row(row, get_html)
        today = entry.pop("today", None)
        if today is not None:
            items.append(SimpleNamespace(source=SOURCE_MFDS, document_id=doc, raw_payload=today,
                                         type_or_class=str(row.get("source_kind") or "")))
        report["rows"].append(entry)
    if items:
        # 일일 수집의 R4 와 같은 함수 — 판정·분류 재계산·apply_version(옛 판 보관)·지적사항 후속.
        summary, plan = apply_updates(base, key, items, dry_run=not apply,
                                      changed_by=rv.run_label("recollect_mfds_admin_violation"))
        report["r4"] = {k: summary.get(k) for k in (
            "candidates", "applied", "would_apply", "conflict", "errors", "missing_in_db",
            "reclassified", "reclassify_errors", "findings_inserted", "findings_pending_insert",
            "findings", "by_source", "rejected_examples")}
        report["restore_plan_items"] = len((plan or {}).get("items") or [])
    return report


def unresolved(report: dict[str, Any]) -> list[str]:
    """쓰지 못한(또는 dry 에서 쓰지 않을) 번호. already_filled·same 은 할 일이 없어 정상이다."""
    bad = list(report.get("not_found") or [])
    bad += [r["document_id"] for r in report.get("rows") or []
            if r.get("result") not in ("update", "already_filled", "same")]
    r4 = report.get("r4") or {}
    if report.get("mode") == "apply" and (r4.get("conflict") or r4.get("errors")):
        bad.append("r4:conflict_or_error")
    return bad


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="식약처 행정처분 위반내용을 처분 번호로 공고에서 다시 채움(기본 dry-run)")
    ap.add_argument("--ids", required=True, help="처분일련번호(쉼표 구분). 예: 2026008955 또는 admin-2026008955")
    ap.add_argument("--apply", action="store_true", help="실제 반영(기본은 dry-run)")
    ap.add_argument("--json", default=None, help="리포트 JSON 저장 경로")
    args = ap.parse_args(argv)

    doc_ids = normalize_ids(args.ids)
    if not doc_ids:
        print("--ids 에 처분일련번호가 없습니다(숫자만)", file=sys.stderr)
        return 2
    if len(doc_ids) > _MAX_IDS:
        print(f"--ids 는 한 번에 {_MAX_IDS}건까지입니다({len(doc_ids)}건)", file=sys.stderr)
        return 2
    base = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base or not key:
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 미설정", file=sys.stderr)
        return 2

    report = run(doc_ids, apply=args.apply, base=base, key=key)
    report["unresolved"] = unresolved(report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    return 1 if report["unresolved"] else 0


if __name__ == "__main__":
    sys.exit(main())
