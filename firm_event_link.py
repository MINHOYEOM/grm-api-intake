#!/usr/bin/env python3
"""업체 사건 표 firm_event 일일 갱신(178 · grm-kg-link.yml 의 한 단계, 멱등).

DB 함수 `grm_refresh_firm_event` 를 부른다. 기본은 드라이런(쓰기 0, 보고만) — `--apply` 를 줘야 쓴다.
함수는 483·실사 판정·경고서한·수입경보·식약처 처분/회수/적합판정을 한 줄씩 모으고, FEI 가 없는 사건은
이름 매칭으로 FEI 를 붙이되 정확도 게이트(leave-one-out 일치율)를 통과한 방식만 쓴다.
178 이 아직 적용되지 않았으면(404) 건너뛰고 0 으로 끝난다. 서비스 키는 출력하지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import requests

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials

DEFAULT_MIN_RATE = 0.98
DEFAULT_MIN_EVAL = 100
CLASSES = ("name_country_city", "name_country", "name_only")


def refresh(base: str, key: str, *, apply: bool, min_rate: float = DEFAULT_MIN_RATE,
            min_eval: int = DEFAULT_MIN_EVAL, timeout: float = 300.0) -> dict[str, Any] | None:
    """RPC 호출. 178 미적용이면 None."""
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    body = {"p_dry_run": not apply, "p_min_rate": min_rate, "p_min_eval": min_eval}
    try:
        resp = requests.post(f"{base}/rest/v1/rpc/grm_refresh_firm_event", headers=headers, json=body, timeout=timeout)
    except requests.RequestException as exc:
        raise RuntimeError(f"요청 실패: {type(exc).__name__}") from None
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise RuntimeError(f"grm_refresh_firm_event HTTP {resp.status_code}")
    return resp.json()


def summarize(rep: dict[str, Any]) -> list[str]:
    """보고 JSON 을 사람이 읽는 줄로. 게이트 판정을 방식별로 한 줄씩."""
    lines = [f"[firm-event] {'드라이런' if rep.get('dry_run') else '적용'} · 행 {rep.get('rows', 0):,}"
             f" (이전 {rep.get('rows_before', 0):,}) · upsert {rep.get('upserted', 0):,} · 삭제 {rep.get('deleted', 0):,}"]
    lines.append("[firm-event] 종류별: " + json.dumps(rep.get("by_kind", {}), ensure_ascii=False, sort_keys=True))
    lines.append("[firm-event] 종류/매칭: " + json.dumps(rep.get("by_kind_match_basis", {}), ensure_ascii=False, sort_keys=True))
    gate = rep.get("gate") or {}
    classes = gate.get("classes") or {}
    for cls in CLASSES:
        c = classes.get(cls)
        if not c:
            lines.append(f"[firm-event] 게이트 {cls}: 표본 없음 → 적재 안 함")
            continue
        lines.append(f"[firm-event] 게이트 {cls}: 일치 {c.get('agree')}/{c.get('eval')} (rate {c.get('rate')}) · "
                     f"후보 여럿 {c.get('ambiguous')} · {'통과' if c.get('pass') else '미달'}")
        for kind, k in sorted((c.get("by_kind") or {}).items()):
            lines.append(f"[firm-event]   └ {kind}: {k.get('agree')}/{k.get('eval')} (rate {k.get('rate')}) · "
                         f"{'통과' if k.get('pass') else '미달'}")
    return lines


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(기본은 드라이런 — DB 쓰기 0)")
    ap.add_argument("--min-rate", type=float, default=DEFAULT_MIN_RATE, help="게이트 일치율 기준")
    ap.add_argument("--min-eval", type=int, default=DEFAULT_MIN_EVAL, help="게이트 최소 표본")
    ap.add_argument("--offline", action="store_true", help="네트워크 0 으로 종료")
    ap.add_argument("--supabase-url", default=None)
    ap.add_argument("--service-role-key", default=None)
    a = ap.parse_args(argv)
    if a.offline:
        print("[firm-event] offline · 네트워크 0")
        return 0
    creds = resolve_supabase_service_credentials(a)
    if creds is None:
        print("[firm-event] SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 미설정", file=sys.stderr)
        return 2
    base = normalize_supabase_url(creds[0])
    if base is None:
        print("[firm-event] SUPABASE_URL 형식 오류", file=sys.stderr)
        return 2
    try:
        rep = refresh(base, creds[1], apply=a.apply, min_rate=a.min_rate, min_eval=a.min_eval)
    except RuntimeError as exc:
        print(f"[firm-event] 실패: {exc}", file=sys.stderr)
        return 1
    if rep is None:
        print("[firm-event] SKIP(178 미적용)")
        return 0
    print("\n".join(summarize(rep)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
