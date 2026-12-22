#!/usr/bin/env python3
"""[월간 주제 모음] DB(findings + finding_clause) → 커밋 스냅샷 `web/data/monthly_topics.json`.

렌더(web/monthly_topics_page.py)는 이 파일만 읽는다(네트워크 0). 이 스크립트는 service_role 로 읽는다 —
`finding_clause`(조항 연결)가 anon 에 회수돼 있어 공개 키로는 못 읽는다. 대신 **공개 집합과 같은 조건을
명시적으로 건다**(scope_status='ok' · review_status='accepted' · 본문 있음 · 원문 링크 http(s)) — service_role 은
RLS 를 우회하므로 이 조건이 곧 공개 게이트다(비공개 행을 공개 페이지에 올리지 않는다).

· 주제·분류 코드는 web/monthly_topics_page.TOPICS 표가 정한다(주제를 더하려면 그 표에 한 줄).
· **완성된 달만** 싣는다(오늘 달 이전) — 그중 **마지막 WINDOW_MONTHS(12)개월 롤링 창**만(page.WINDOW_MONTHS 한 상수). 그래서 스냅샷은 달이 하나 끝날 때와 과거 달이 바뀔 때만 변한다
  (기준일 필드를 두지 않는다 — 매주 diff 가 생기지 않게). `through` = 마지막 완성 달.
· 영어가 아닌 원문(original_is_english=false)은 싣지 않고 달마다 건수만 남긴다(영어 전용 페이지).
· 본문은 자르지 않는다(저장 단계 무절단 — 화면에서만 줄인다).

게이트(위반이면 파일을 건드리지 않고 exit 2): 0행 · 행 형식 위반 · 직전 파일의 어떤 달이 --max-drop-pct(기본 20%)
넘게 줄어듦(창 밖으로 밀려난 달은 비교 제외). 내용이 같으면 쓰지 않고 exit 10. exit 0 = 썼다.

    SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... python monthly_topics_refresh.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent / "web"))
import monthly_topics_page as page  # noqa: E402
import supabase_read_retry as rr  # noqa: E402

DEFAULT_OUT = Path(__file__).resolve().parent / "web" / "data" / "monthly_topics.json"
PAGE_SIZE = 500   # 행마다 finding_clause 를 붙인다 — 한 번에 읽는 양을 줄여 8초 제한에서 멀리 둔다
DEFAULT_MAX_DROP_PCT = 20
EXIT_NO_CHANGE = 10
SELECT = ("finding_id,document_id,agency,source,firm_name,site_country,published_date,finding_text,"
          "original_is_english,category_code,evidence_url,finding_clause(citation_key,confidence)")


class SnapshotError(ValueError):
    """스냅샷을 만들 수 없는 입력."""


def month_start(today: date) -> str:
    return f"{today.year}-{today.month:02d}-01"


def previous_month(today: date) -> str:
    y, m = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    return f"{y}-{m:02d}"


def window_start(today: date) -> str:
    """롤링 창의 첫날. 이보다 이른 행은 build_snapshot 이 버리므로 DB 에서도 읽지 않는다."""
    return page.window_floor(previous_month(today)) + "-01"


def fetch_rows(base_url: str, key: str, categories: tuple[str, ...], since: str, before: str, *,
               http: Any = None, page_size: int = PAGE_SIZE) -> list[dict[str, Any]]:
    """공개 조건을 건 행 전부(`since` 이상 `before` 미만). 예외 본문은 출력하지 않는다(키 유출 방지)."""
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        r = rr.get(f"{base_url}/rest/v1/findings", http=http,
                     params={"select": SELECT,
                             "category_code": "in.(" + ",".join(categories) + ")",
                             "scope_status": "eq.ok", "review_status": "eq.accepted",
                             "and": f"(published_date.gte.{since},published_date.lt.{before})",
                             "order": "published_date.asc,finding_id.asc",
                             "limit": str(page_size), "offset": str(offset)},
                     headers=headers, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"findings read {rr.error_label(r)}")
        chunk = r.json()
        if not isinstance(chunk, list):
            raise RuntimeError("findings read: 배열이 아닌 응답")
        rows.extend(chunk)
        if len(chunk) < page_size:
            return rows
        offset += page_size


def _clean_row(r: dict[str, Any]) -> "dict[str, Any] | None":
    """DB 행 → 스냅샷 행. 공개할 수 없는 행은 None."""
    text = (r.get("finding_text") or "").strip()
    url = (r.get("evidence_url") or "").strip()
    date_s = (r.get("published_date") or "").strip()
    if not text or not url.startswith(("http://", "https://")) or len(date_s) < 10:
        return None
    clauses = sorted({c["citation_key"] for c in (r.get("finding_clause") or [])
                      if c.get("citation_key") and (c.get("confidence") or 0) >= page.MIN_CLAUSE_CONFIDENCE})
    return {"id": r["finding_id"], "doc": r["document_id"], "ag": r.get("agency") or "",
            "src": r.get("source") or "", "firm": (r.get("firm_name") or "").strip(),
            "ctry": (r.get("site_country") or "").strip(), "date": date_s[:10],
            "text": text, "url": url, "cl": clauses}


def build_snapshot(rows_by_topic: dict[str, list[dict[str, Any]]], today: date) -> dict[str, Any]:
    through = previous_month(today)
    topics: dict[str, Any] = {}
    for slug, rows in rows_by_topic.items():
        cfg = page.topic_by_slug(slug)
        months: dict[str, Any] = {}
        for r in rows:
            clean = _clean_row(r)
            if clean is None:
                continue
            month = clean["date"][:7]
            if not page.in_window(month, through):   # 롤링 창(page.WINDOW_MONTHS) 밖은 싣지 않는다
                continue
            m = months.setdefault(month, {"non_english": 0, "rows": []})
            if r.get("original_is_english"):
                m["rows"].append(clean)
            else:
                m["non_english"] += 1
        for m in months.values():
            m["rows"].sort(key=lambda x: (x["date"], x["id"]))
        topics[slug] = {"categories": list(cfg["categories"]),
                        "months": {k: months[k] for k in sorted(months)}}
    snap = {"schema_version": page.SCHEMA, "through": through, "topics": topics}
    page.validate(snap)
    return snap


def gate(new: dict[str, Any], old: "dict[str, Any] | None", max_drop_pct: int) -> None:
    total = sum(len(m["rows"]) for t in new["topics"].values() for m in t["months"].values())
    if total == 0:
        raise SnapshotError("0행 — DB 장애를 '데이터 없음'으로 커밋하지 않는다")
    if not old:
        return
    floor = page.window_floor(new["through"])
    for slug, ot in old["topics"].items():
        for month, om in ot["months"].items():
            if month < floor:   # 창 밖으로 밀려난 달은 자료 손실이 아니다 — 겹치는 달만 비교한다
                continue
            nm = (new["topics"].get(slug, {}).get("months", {}) or {}).get(month)
            before, after = len(om["rows"]), len(nm["rows"]) if nm else 0
            if before and (before - after) * 100 > before * max_drop_pct:
                raise SnapshotError(f"{slug} {month}: {before} → {after} ({max_drop_pct}% 초과 감소)")


def dumps(snap: dict[str, Any]) -> str:
    return json.dumps(snap, ensure_ascii=False, indent=1, sort_keys=False) + "\n"


def main(argv: "list[str] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--max-drop-pct", type=int, default=DEFAULT_MAX_DROP_PCT)
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--today", default="", help="테스트용 기준일(YYYY-MM-DD)")
    args = ap.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    if not creds:
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 가 없다", file=sys.stderr)
        return 2
    base, key = normalize_supabase_url(creds[0]), creds[1]
    if not base:
        print("SUPABASE_URL 은 https:// 여야 한다", file=sys.stderr)
        return 2
    today = date.fromisoformat(args.today) if args.today else date.today()
    try:
        rows_by_topic = {t["slug"]: fetch_rows(base, key, t["categories"], window_start(today), month_start(today))
                         for t in page.TOPICS}
        snap = build_snapshot(rows_by_topic, today)
        old = json.loads(args.out.read_text(encoding="utf-8")) if args.out.is_file() else None
        gate(snap, old, args.max_drop_pct)
    except (SnapshotError, RuntimeError) as e:
        print(f"스냅샷 실패: {e}", file=sys.stderr)
        return 2
    except requests.exceptions.RequestException as e:   # 연결 실패 — 본문은 찍지 않는다
        print(f"스냅샷 실패: findings read {type(e).__name__}", file=sys.stderr)
        return 2
    text = dumps(snap)
    if args.out.is_file() and args.out.read_text(encoding="utf-8") == text:
        print("변경 없음")
        return EXIT_NO_CHANGE
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"썼다: through {snap['through']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
