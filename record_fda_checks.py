"""FDA 483·경고서한·회수의 '확인을 마친 시각'을 남긴다(회원 화면, migration 250 이 읽는다).

수집(collect_intake.py)이 끝에 쓰는 health JSON 만 보고 자료별로 따로 정한다. 외부 요청은 없다.
새 문서가 0건이어도 목록을 끝까지 읽었으면 올린다. 아래 가운데 하나라도 걸리면 그 자료의 시각은 그대로 둔다.
  · 미리보기, 그 자료를 돌리지 않음, 오류, 목록을 일부만 읽음, 저장에 실패한 문서
  · 읽은 기간이 지난 확인일까지 닿지 않음(사이가 빈다) — 기간을 넓혀 다시 수집하면 이어진다
저장: mfds_permit_sync_state 의 job 세 줄(fda_483·fda_warning_letter·fda_recall), state.last_ok.at.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

# job(회원 화면의 kind) → (health 의 원천 key, 읽은 기간이 적힌 collection_caps 이름)
SOURCES = {
    "fda_483": ("fda483", "FDA 483 PDF"),
    "fda_warning_letter": ("wl", "FDA WL 목록"),
    "fda_recall": ("recall", "OpenFDA 회수"),
}
KST = timezone(timedelta(hours=9))


def decide(health: Any, job: str, last: dict[str, Any] | None) -> tuple[dict[str, Any] | None, str]:
    """→ (새 last_ok 또는 None, 까닭)."""
    key, cap_name = SOURCES[job]
    if not isinstance(health, dict) or health.get("schema_version") != "grm-health/v1":
        return None, "수집 기록 없음"
    if health.get("dry_run") is not False:
        return None, "미리보기"
    if key not in (health.get("ran_sources") or []):
        return None, "읽지 않음"
    row = next((r for r in health.get("sources") or [] if r.get("key") == key), None)
    if row is None or row.get("error") is not False:
        return None, "오류"
    if (health.get("listing_partial") or {}).get(key) is not False:   # 칸이 없으면 다 읽었다고 하지 않는다
        return None, "목록을 일부만 읽음"
    if int(row.get("failed") or 0):
        return None, "저장 실패"
    since = ((health.get("collection_caps") or {}).get(cap_name) or {}).get("window", [""])[0]
    if not since:
        return None, "읽은 기간 모름"
    at = datetime.fromisoformat(health["generated_at_kst"])
    if (last or {}).get("at"):
        before = datetime.fromisoformat(last["at"])
        if at <= before:
            return None, "더 새로운 확인이 있음"
        if since > before.astimezone(KST).date().isoformat():
            return None, "지난 확인일과 사이가 빔"
    return {"at": at.astimezone(timezone.utc).isoformat(), "since": since}, "ok"


def run(health: Any, store: Any, *, apply: bool) -> dict[str, str]:
    out = {}
    for job in SOURCES:
        state = store.get_state(job) if store else {}
        new, why = decide(health, job, state.get("last_ok"))
        if new and apply:
            store.set_state(job, dict(state, last_ok=new))
        out[job] = why
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("health")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    try:
        with open(a.health, encoding="utf-8") as f:
            health = json.load(f)
    except (OSError, ValueError):
        health = None
    url, key = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    store = None
    if url and key:
        from mfds_permit_sync import Store
        store = Store(url, key)
    elif a.apply:
        print("SUPABASE_URL · SUPABASE_SERVICE_ROLE_KEY 필요", file=sys.stderr)
        return 2
    for job, why in run(health, store, apply=a.apply).items():
        print(f"{job}: {'확인 시각 올림' if why == 'ok' and a.apply else why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
