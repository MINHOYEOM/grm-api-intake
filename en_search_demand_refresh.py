#!/usr/bin/env python3
"""[구글 개방 K1 · 2026-12-14] 검색 착지 수요 → 영문 문서 구글 허용목록 `web/data/en_search_demand.json`.

왜: 영문 문서 2,245장이 구글에서만 막혀 있는데(googlebot noindex — 얇음 A·중복 B·덧붙임 없음 F),
검색엔진으로 들어온 영문 문서 방문의 81%가 그 막힌 페이지에 떨어졌다(10-15~12-13). 사람이 실제로
검색해 찾는 페이지만 구글에 연다 — 대량 개방은 11-09 품질 강등 재발 위험이 커서 하지 않는다(대표 결정 12-14).

규칙: 최근 WINDOW_DAYS 일 동안 검색엔진 리퍼러로 착지한 방문이 MIN_VISITS 회 이상인 `/en/findings/doc/<slug>/`.
많은 순으로 CAP 장까지만. 읽는 것은 봇을 거른 `rum_referrer_path_daily_clean`(139) 하나 — service_role 읽기만.

★저장소가 PUBLIC 이라 파일에는 **슬러그만** 싣는다(방문 수를 남기지 않는다 — growth_daily.py 와 같은 원칙).
렌더(web/render.py `load_en_search_demand`)는 이 파일만 읽고, 없거나 모양이 다르면 허용목록이 비어
지금 규칙 그대로 돈다.

게이트: 형식 위반이면 파일 무변경 exit 2. 내용이 같으면 exit 10. exit 0 = 썼다.

    SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... python en_search_demand_refresh.py [--as-of 2026-12-13]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials

SCHEMA_VERSION = 1
DEFAULT_OUT = Path(__file__).resolve().parent / "web" / "data" / "en_search_demand.json"
VIEW = "rum_referrer_path_daily_clean"
WINDOW_DAYS = 60
MIN_VISITS = 2
CAP = 50
PAGE_SIZE = 1000
EXIT_NO_CHANGE = 10
# 검색엔진 리퍼러 — 직접·사내 메신저·AI 답변은 '검색 수요'가 아니다.
SEARCH_HOST_RE = re.compile(r"(^|\.)(bing|google|duckduckgo|yahoo|baidu|naver|yandex|ecosia|daum|qwant|brave)\.",
                            re.IGNORECASE)
DOC_PATH_RE = re.compile(r"^/en/findings/doc/([^/?#]+)/$")
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")


def fetch_rows(base_url: str, key: str, since: str, *, http: Any = None,
               page_size: int = PAGE_SIZE) -> list[dict[str, Any]]:
    """창 안의 영문 문서 착지 행만 읽는다. 예외 본문은 출력하지 않는다(키 유출 방지)."""
    if http is None:
        import requests  # 지연 import — 테스트는 http 를 주입한다
        http = requests
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        r = http.get(f"{base_url}/rest/v1/{VIEW}",
                     params={"select": "snap_date,referer_host,request_path,visits",
                             "snap_date": f"gte.{since}",
                             "request_path": "like./en/findings/doc/*",
                             "order": "snap_date.asc,request_path.asc,referer_host.asc",
                             "limit": str(page_size), "offset": str(offset)},
                     headers=headers, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"{VIEW} read HTTP {r.status_code}")
        chunk = r.json()
        if not isinstance(chunk, list):
            raise RuntimeError(f"{VIEW} read: 배열이 아닌 응답")
        rows.extend(chunk)
        if len(chunk) < page_size:
            return rows
        offset += page_size


def build_snapshot(rows: list[dict[str, Any]], as_of: str, *, min_visits: int = MIN_VISITS,
                   cap: int = CAP, window_days: int = WINDOW_DAYS) -> dict[str, Any]:
    """행 → 스냅샷(순수 함수). 많은 순·같으면 슬러그순으로 cap 장. 방문 수는 싣지 않는다."""
    since = (_dt.date.fromisoformat(as_of) - _dt.timedelta(days=window_days - 1)).isoformat()
    tally: dict[str, int] = {}
    for r in rows:
        d = str(r.get("snap_date") or "")[:10]
        if not (since <= d <= as_of):
            continue
        if not SEARCH_HOST_RE.search(str(r.get("referer_host") or "")):
            continue
        m = DOC_PATH_RE.match(str(r.get("request_path") or ""))
        if not m or not SLUG_RE.match(m.group(1)):
            continue
        tally[m.group(1)] = tally.get(m.group(1), 0) + int(r.get("visits") or 0)
    picked = sorted((s for s, v in tally.items() if v >= min_visits), key=lambda s: (-tally[s], s))[:cap]
    return {"schema_version": SCHEMA_VERSION, "as_of": as_of, "window_days": window_days,
            "min_visits": min_visits, "cap": cap, "slugs": sorted(picked)}


def validate(snap: Any) -> list[str]:
    errs: list[str] = []
    if not isinstance(snap, dict) or snap.get("schema_version") != SCHEMA_VERSION:
        return ["schema_version"]
    slugs = snap.get("slugs")
    if not isinstance(slugs, list) or not all(isinstance(s, str) and SLUG_RE.match(s) for s in slugs):
        errs.append("slugs")
    elif len(slugs) > int(snap.get("cap") or 0) or len(slugs) > CAP:
        errs.append("cap")
    return errs


def serialize(snap: dict[str, Any]) -> str:
    head = {k: v for k, v in snap.items() if k != "slugs"}
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + ', "slugs": [']
    for i, s in enumerate(snap["slugs"]):
        lines.append(json.dumps(s) + ("," if i < len(snap["slugs"]) - 1 else ""))
    lines.append("]}")
    return "\n".join(lines) + "\n"


def _load_old(path: Path) -> "dict[str, Any] | None":
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except ValueError:
        return None


def main(argv: "list[str] | None" = None, *,
         fetch: "Callable[[str, str, str], list[dict[str, Any]]] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="영문 문서 구글 허용목록(검색 착지 수요) 재생성")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--as-of", default="", help="창 끝 날짜(UTC, 포함). 비우면 어제.")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    creds = resolve_supabase_service_credentials(args)
    if creds is None:
        print("SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 필요합니다.", file=sys.stderr)
        return 2
    as_of = args.as_of or (_dt.datetime.now(_dt.timezone.utc).date() - _dt.timedelta(days=1)).isoformat()
    since = (_dt.date.fromisoformat(as_of) - _dt.timedelta(days=WINDOW_DAYS - 1)).isoformat()
    base = normalize_supabase_url(creds[0]) or ""
    try:
        snap = build_snapshot((fetch or fetch_rows)(base, creds[1], since), as_of)
    except (RuntimeError, KeyError, ValueError) as exc:
        print(f"스냅샷 실패(파일 무변경): {exc}", file=sys.stderr)
        return 2
    errs = validate(snap)
    if errs:
        print(f"검증 실패(파일 무변경): {errs}", file=sys.stderr)
        return 2
    print(f"허용 {len(snap['slugs'])}장 (창 {since}~{as_of}, {MIN_VISITS}회 이상, 상한 {CAP})")
    old = _load_old(args.out)
    if old and old.get("slugs") == snap["slugs"]:
        print("명단 변경 없음 — 쓰지 않습니다.")
        return EXIT_NO_CHANGE
    if args.dry_run:
        print("dry-run — 쓰지 않습니다.")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(serialize(snap), encoding="utf-8", newline="\n")
    print(f"기록: {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
