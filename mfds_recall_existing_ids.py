"""식약처 회수 안정 키 조회 — DB(raw_signals)를 **읽기 전용**으로 본다(MFDS 호스트는 치지 않는다).

collect_mfds_recall 에서 분리했다: 그 모듈은 MFDS 경로라 `requests` 직타를 쓰면
test_mfds_egress_wiring 이 프록시 경유를 요구한다. 이 호출은 Supabase 로 가는 것이다.
"""
from __future__ import annotations

import json
import os
from datetime import date

import requests

import collect_mfds_recall as recall


def fetch_existing_stable_ids(start: date, end: date) -> dict[str, str]:
    """{안정 키: 가장 먼저 적재된 document_id}. 실패하면 빈 dict(종전 동작)."""
    return {k: ids[0] for k, ids in fetch_existing_recall_index(start, end).items() if ids}


def fetch_existing_recall_index(start: date, end: date) -> dict[str, list[str]]:
    """DB(raw_signals, 읽기 전용)에서 창 안 회수 행의 {안정 키: document_id 목록(먼저 적재된 순)}.

    실패하면 빈 dict(종전 동작). ★같은 키의 행을 **전부** 돌려준다 — apply_stable_ids 가 '오늘 id 가 이미 있음'과
    '같은 키 행이 여럿(모호)'을 가려 남의 행을 덮어쓰지 않게 한다.
    """
    base = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base.startswith("https://") or not key:
        return {}
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    found: dict[str, list[tuple[str, str]]] = {}
    try:
        offset = 0
        while True:
            response = requests.get(
                f"{base}/rest/v1/raw_signals", headers=headers, timeout=20,
                params={"select": "document_id,raw_json,ingested_at", "source": f"eq.{recall.SOURCE_MFDS}",
                        "official_url": f"eq.{recall.DATASET_URL}",
                        "and": f"(published_date.gte.{start},published_date.lte.{end})",
                        "order": "document_id.asc", "limit": "1000", "offset": str(offset)})
            response.raise_for_status()
            rows = response.json()
            if not isinstance(rows, list):
                return {}
            for row in rows:
                try:
                    raw = json.loads(row.get("raw_json") or "{}")
                except (TypeError, ValueError):
                    continue
                skey = recall.stable_key(raw) if isinstance(raw, dict) else ""
                doc = row.get("document_id")
                if skey and isinstance(doc, str) and doc:
                    found.setdefault(skey, []).append((str(row.get("ingested_at") or ""), doc))
            if len(rows) < 1000:
                break
            offset += 1000
    except (requests.RequestException, ValueError) as error:
        recall.log("WARN", f"MFDS recall 기존 행 안정 키 조회 실패 — 종전 id 로 진행: {type(error).__name__}")
        return {}
    return {k: [doc for _stamp, doc in sorted(v)] for k, v in found.items()}
