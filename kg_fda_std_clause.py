#!/usr/bin/env python3
"""FDA 483 지적 → 조항 연결 — FDA 공식 표준 관찰문(fda_inspection_citations)과 글자 대조(결정적, LLM 없음).

규칙·게이트는 마이그레이션 177 의 SQL 한 벌(`grm_link_fda_std_clause_since`)이 가진다. 이 모듈은 그 RPC 를 부르고
결과를 사람이 읽는 줄로 바꾸며, 게이트(같은 실사의 공식 인용과 조항 일치율)가 기준 미만이면 실패로 끝낸다.
같은 호출에서 '기타 품질시스템' 지적의 유형 후보(finding_category_candidate)도 갱신한다 — category_code 는 바꾸지 않는다.

사용:
  python kg_fda_std_clause.py --days 7              # 매일(kg_link_new.py 가 같은 함수를 부른다)
  python kg_fda_std_clause.py --all --dry-run       # 전체 이력 드라이런: 쓰지 않고 연결 예정 수·게이트 일치율만 출력
  python kg_fda_std_clause.py --all                 # 전체 백필(게이트 통과 시에만 적재)
RPC 가 없으면(177 적용 전) 그 단계만 건너뛰고 0 으로 끝난다. 서비스 키는 출력하지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials

MIN_RATE = 0.98      # 게이트: 같은 실사 공식 인용과 조항 일치율 하한
MIN_SAMPLE = 20      # 그날 표본이 이보다 적으면 서버가 전체 이력으로 판정한다
ALL_SINCE = "-infinity"


class GateFailed(RuntimeError):
    """정확도 게이트 미달 — 적재하지 않았다."""


def _headers(key: str) -> dict[str, str]:
    return {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _rpc(base: str, key: str, name: str, payload: dict[str, Any], timeout: float) -> Any | None:
    try:
        resp = requests.post(f"{base}/rest/v1/rpc/{name}", headers=_headers(key), json=payload, timeout=timeout)
    except requests.RequestException as exc:  # 키가 담길 수 있는 메시지는 쓰지 않는다
        raise RuntimeError(f"{name} 요청 실패: {type(exc).__name__}") from None
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise RuntimeError(f"{name} HTTP {resp.status_code}")
    return resp.json()


def since_iso(days: int | None) -> str:
    if days is None:
        return ALL_SINCE
    return (datetime.now(timezone.utc) - timedelta(days=max(days, 1))).strftime("%Y-%m-%dT%H:%M:%SZ")


def link_std_clause(base: str, key: str, since: str, *, apply: bool, timeout: float = 300.0,
                    min_rate: float = MIN_RATE, min_sample: int = MIN_SAMPLE) -> dict[str, Any] | None:
    """표준 관찰문 조항 연결. 177 미적용이면 None. 적용 모드에서 게이트가 막으면 GateFailed."""
    out = _rpc(base, key, "grm_link_fda_std_clause_since",
               {"p_since": since, "p_apply": apply, "p_min_rate": min_rate, "p_min_sample": min_sample}, timeout)
    if out is None:
        return None
    gate = out.get("gate") or {}
    if not gate.get("passed", False):
        raise GateFailed(f"표준 관찰문 연결 게이트 미달 — 적재 안 함 · {format_gate(gate)}")
    return out


def refresh_category_candidates(base: str, key: str, since: str, *, apply: bool,
                                timeout: float = 300.0) -> dict[str, Any] | None:
    return _rpc(base, key, "grm_refresh_category_candidates_since", {"p_since": since, "p_apply": apply}, timeout)


def format_gate(gate: dict[str, Any]) -> str:
    rate = gate.get("rate")
    pct = "n/a" if rate is None else f"{float(rate) * 100:.2f}%"
    return (f"게이트({gate.get('mode')}) {pct} ({gate.get('agree', 0):,}/{gate.get('sample', 0):,}) "
            f"기준 {float(gate.get('min_rate', MIN_RATE)) * 100:g}%")


def format_result(out: dict[str, Any], *, dry_run: bool) -> str:
    gate = out.get("gate") or {}
    head = "드라이런(쓰기 0)" if dry_run else ("적재" if out.get("applied") else "미적재")
    return (f"{head} · 확정 지적 {int(out.get('unique_findings') or 0):,} · 신규 연결 예정 {int(out.get('would_insert') or 0):,}"
            f" · 여러 후보(연결 안 함) {int(out.get('multi_candidate_findings') or 0):,}"
            f" · 다른 조항과 공존 {int(out.get('coexisting_other_clause') or 0):,}"
            f" · 실제 삽입 {int(out.get('inserted') or 0):,} · {format_gate(gate)}")


def run(base: str, key: str, since: str, *, apply: bool) -> tuple[str, dict[str, Any] | None]:
    """한 번 돌리고 (출력 줄들, 결과). GateFailed 는 그대로 올린다."""
    out = link_std_clause(base, key, since, apply=apply)
    if out is None:
        return "SKIP(177 미적용)", None
    lines = [format_result(out, dry_run=not apply)]
    cand = refresh_category_candidates(base, key, since, apply=apply)
    if cand is not None:
        lines.append(f"유형 후보(기타 품질시스템 → 대응표) {json.dumps(cand, ensure_ascii=False)}")
    return "\n".join(lines), out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--all", action="store_true", help="전체 이력(백필)")
    ap.add_argument("--dry-run", action="store_true", help="쓰지 않고 연결 예정 수·게이트 결과만 출력")
    ap.add_argument("--supabase-url", default=None)
    ap.add_argument("--service-role-key", default=None)
    a = ap.parse_args(argv)
    creds = resolve_supabase_service_credentials(a)
    if creds is None:
        print("[std-clause] SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 미설정", file=sys.stderr)
        return 2
    base = normalize_supabase_url(creds[0])
    if base is None:
        print("[std-clause] SUPABASE_URL 형식 오류", file=sys.stderr)
        return 2
    try:
        text, _ = run(base, creds[1], ALL_SINCE if a.all else since_iso(a.days), apply=not a.dry_run)
    except GateFailed as exc:
        print(f"[std-clause] 실패: {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"[std-clause] 실패: {exc}", file=sys.stderr)
        return 1
    print("[std-clause] " + text.replace("\n", "\n[std-clause] "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
