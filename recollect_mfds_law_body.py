#!/usr/bin/env python3
"""본문 없이 저장된 식약처 행정규칙·법령 행의 본문을 국가법령정보센터 공개 화면에서 다시 채운다.

매일 수집은 새 문서만 채우고(`mfds_attachment.enrich_items`), 적재는 먼저 쓴 것이 이긴다. 그 전에 저장된
행은 저절로 채워지지 않는다. 기본 dry-run(쓰기 없음). 법제처 이용자 ID 는 쓰지 않는다(공개 화면).
환경변수: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
"""
from __future__ import annotations

import argparse
import json
import sys
from types import SimpleNamespace
from typing import Any, Callable

import requests

import mfds_attachment as ma
import raw_versioning as rv
from recollect_mfds_gmp_attachment import _creds, _payload

TOOL = "recollect_mfds_law_body"


def fetch_rows(base: str, key: str, *, get: Callable[..., Any] = requests.get) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    for prefix in ma.LAW_PREFIXES:
        params = {"select": "raw_signal_id,document_id,official_url,raw_sha256,raw_json,row_json",
                  "source": "eq.MFDS", "document_id": f"like.{prefix}-*", "order": "document_id.asc",
                  "limit": "500"}
        resp = get(f"{base}/rest/v1/raw_signals", params=params, headers=headers, timeout=60)
        if resp.status_code >= 400:
            raise RuntimeError(f"raw_signals 조회 HTTP {resp.status_code}")
        rows = resp.json() or []
        if len(rows) >= 500:
            raise RuntimeError(f"{prefix} 행이 500 이상 — 나눠 읽게 고쳐야 한다")
        out += rows
    return out


def blank(row: dict[str, Any]) -> bool:
    raw = _payload(row.get("raw_json"))
    return bool(raw) and not str(raw.get(ma.LAW_TEXT_KEY) or "").strip()


def run(rows: list[dict[str, Any]], apply: bool, *, read: Callable[..., dict] = ma.read_law,
        get: Callable[[str], bytes] = ma.fetch,
        save: Callable[[dict[str, Any], dict[str, Any]], None] | None = None) -> dict[str, Any]:
    targets = [r for r in rows if blank(r)]
    report: dict[str, Any] = {"mode": "apply" if apply else "dry_run", "rows": len(rows),
                              "blank": len(targets), "filled": 0, "applied": 0, "failed": 0, "docs": []}
    for row in targets:
        doc = str(row["document_id"])
        item = SimpleNamespace(document_id=doc, official_url=str(row.get("official_url") or ""))
        entry: dict[str, Any] = {"doc_id": doc}
        report["docs"].append(entry)
        try:
            patch = read(item, get)
        except ma.Blocked as e:
            entry["result"] = f"blocked:{e}"
            report["failed"] += 1
            break                                   # 403·429 — 더 묻지 않는다
        except Exception as e:  # noqa: BLE001 - 한 문서의 실패가 나머지를 멈추지 않는다
            entry["result"] = f"fetch-fail:{type(e).__name__}"
            report["failed"] += 1
            continue
        text = str(patch.get(ma.LAW_TEXT_KEY) or "").strip()
        entry.update(result=str(patch.get(ma.STATUS_KEY) or ""), chars=len(text))
        if not text:
            report["failed"] += 1
            continue
        report["filled"] += 1
        if apply:
            new = {**_payload(row["raw_json"]), **patch, "law_go_kr_body_fetch_ok": True}
            new.pop("law_go_kr_body_error", None)
            try:
                save(row, new)
                report["applied"] += 1
            except RuntimeError as e:
                entry["result"] = f"save-fail:{e}"
                report["failed"] += 1
    return report


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="실제 반영(기본은 dry-run)")
    args = ap.parse_args(argv)
    base, key = _creds()

    def save(row: dict[str, Any], new: dict[str, Any]) -> None:
        rv.replace_raw(base, key, row, new, change_kind="repair", changed_by=rv.run_label(TOOL),
                       diff_summary={"reason": "mfds_law_body_recollect"})

    report = run(fetch_rows(base, key), args.apply, save=save)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
