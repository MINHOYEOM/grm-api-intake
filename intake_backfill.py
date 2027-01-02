#!/usr/bin/env python3
"""수집 범위를 넓히기 전에 놓친 글을 문서번호로 지정해 정본에 넣는다. 기본은 미리보기다.

## 무엇을 쓰나

- 읽기·판정은 매일 수집기 함수 그대로:
  HC = `collect_hc._record_in_scope` + `collect_hc._to_item`(상세 보강 포함),
  WHO = `collect_who._collect_pq_news`, EMA = `collect_intake.ema_json_supplement_items`,
  식약처 = 공식 게시판 목록(`source_reconcile.mfds_board_list_docs`, KR egress 경로) + `collect_mfds` 의
  RSS 수집 게이트(`_mfds_relevance`·안전성 서한 예외)와 `_build_item`. 목록에는 본문이 없어 제목으로 판정한다.
  수집기가 제외하는 글은 넣지 않고, 그 사유를 보고한다. 제외 장부에는 쓰지 않는다.
  식약처 행정규칙·법령(`admrul-`·`law-`) = `collect_mfds_law.collect_mfds_law` + `mfds_attachment.enrich_items`.
  `--until` 을 주고 번호를 비우면 `--since`~`--until` 의 행정규칙·법령을 훑어 정본에 없는 것을 보여 준다(쓰기 없음).
- 적재는 `findings_supabase_append.append_intake_item_with_findings_to_supabase` 하나뿐이다.
  식약처·EU·MHRA 백필과 같은 길이다.

## 새 글처럼 올라가지 않는 이유

- **대기열(intake_queue)에 넣지 않는다.** 브리프 후보는 대기열에서만 나오므로, 넣은 글은 어느 호의
  후보도 되지 않는다. 이 모듈은 grm_queue 의 쓰기 함수를 부르지 않는다(시험이 막는다).
- 구독 알림(watchlist_notify_service)은 게시 21일 이내 지적만 보낸다. 백필 대상은 그보다 오래됐다.
  도구는 21일 이내 글이 섞이면 멈춘다(--allow-recent 없이는).
- 소식 화면은 게시일 순이라 옛 글은 그 날짜 자리에 들어간다(맨 위 새 글로 뜨지 않는다).

## 쓰기 안전

- 이미 정본에 있는 문서는 건너뛴다(raw_signal_id 조회 실패면 아무것도 쓰지 않는다).
- 지정한 문서 가운데 하나라도 수집기 목록에서 찾지 못하면 --apply 는 멈춘다(무엇이 빠졌는지 먼저 본다).
- 되돌리기: 결과의 raw_signal_id 목록으로 그 행과 지적사항을 지우거나 숨긴다(이 도구는 지우지 않는다).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import findings_supabase_append as fsa
import intake_exclusion as _xl
from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
from grm_findings import RAW_SIGNAL_SCHEMA_VERSION, stable_hash

SOURCES = ("hc", "who", "ema", "mfds")
# watchlist_notify_service.PUBLISHED_WINDOW_DAYS 와 같은 뜻 — 이보다 최근 글은 '새 지적' 알림에 걸린다.
RECENT_GUARD_DAYS = 21


def raw_signal_id_for(source: str, document_id: str) -> str:
    """grm_findings.raw_signal_from_row 와 같은 산식(source+document_id 고정 해시)."""
    return "rawsig-" + stable_hash({"schema_version": RAW_SIGNAL_SCHEMA_VERSION,
                                    "source": source, "document_id": document_id})[:24]


@contextmanager
def captured_exclusions() -> Iterator[dict[str, str]]:
    """수집기가 부르는 `intake_exclusion.record` 를 잠시 메모리 수집으로 바꾼다(장부에 쓰지 않는다)."""
    seen: dict[str, str] = {}
    original = _xl.record

    def _capture(**kw: Any) -> bool:
        seen[str(kw.get("document_id") or "")] = str(kw.get("reason_code") or "")
        return False

    _xl.record = _capture
    try:
        yield seen
    finally:
        _xl.record = original


def read_hc(ids: set[str], start: date, end: date) -> tuple[list[Any], dict[str, str]]:
    import collect_hc as hc
    from grm_common import http_get_json
    data = http_get_json(hc.HC_OPENDATA_URL, timeout=60, retries=2)
    if not isinstance(data, list) or not data:
        raise RuntimeError("HC 오픈데이터 형식 이상")
    items: list[Any] = []
    with captured_exclusions() as reasons:
        for rec in data:
            if not isinstance(rec, dict) or f"hc-{hc._text(rec, 'NID')}" not in ids:
                continue
            if not hc._record_in_scope(rec):
                reasons[f"hc-{hc._text(rec, 'NID')}"] = "out_of_scope_org"
                continue
            item = hc._to_item(rec, start, end, detail_fetcher=hc._fetch_recall_detail)
            if item is not None:
                items.append(item)
    return items, dict(reasons)


def read_who(ids: set[str], start: date, end: date) -> tuple[list[Any], dict[str, str]]:
    import collect_who as who
    with captured_exclusions() as reasons:
        items, err = who._collect_pq_news(start, end)
    if err:
        raise RuntimeError(err)
    return [i for i in items if i.document_id in ids], {k: v for k, v in reasons.items() if k in ids}


def read_ema(ids: set[str], start: date, end: date) -> tuple[list[Any], dict[str, str]]:
    import collect_intake as ci
    from grm_common import env_flag
    items = [i for i in ci.ema_json_supplement_items(start, end, []) if i.document_id in ids]
    if items and env_flag("ENABLE_EMA_ARTICLE_EXCERPT"):
        ci._enrich_ema_article_excerpts(items)   # 매일 수집과 같은 본문 보강(같은 스위치)
        ci.enrich_new_ema_news(items)            # 미판정 소식
    return items, {}


MFDS_LIST_MAX_PAGES = 40     # 쪽당 10건 — 지정한 글의 가장 이른 날짜까지 넘긴다


LAW_PREFIXES = ("admrul-", "law-")


def _read_mfds_law(start: date, end: date) -> tuple[list[Any], dict[str, str]]:
    """매일 수집의 법령 수집기 그대로. 기록은 stderr 로 보내 결과 JSON 과 섞지 않는다."""
    import collect_mfds_law as law
    service_key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
    with captured_exclusions() as reasons, contextlib.redirect_stdout(sys.stderr):
        items, err = law.collect_mfds_law(start, end, service_key,
                                          law_go_kr_oc=os.environ.get("LAW_GO_KR_OC", "").strip())
    if err:
        raise RuntimeError(err)
    return items, dict(reasons)


def _fill_bodies(items: list[Any]) -> None:
    if items:
        import mfds_attachment
        with contextlib.redirect_stdout(sys.stderr):
            mfds_attachment.enrich_items(items)   # 매일 수집과 같은 본문·별표 채우기


def law_columns(item: Any) -> dict[str, Any]:
    """미리보기 표에 더하는 칸: 시행일·본문 글자 수·별표(첨부) 수."""
    raw = item.raw_payload
    return {"effective_date": str(raw.get("시행일자") or ""),
            "body_chars": len(str(raw.get("law_go_kr_body_excerpt") or "")),
            "annexes": len(raw.get("mfds_attachments") or [])}


def read_mfds(ids: set[str], start: date, end: date) -> tuple[list[Any], dict[str, str]]:
    law_ids = {i for i in ids if i.startswith(LAW_PREFIXES)}
    items, reasons = [], {}
    if law_ids:
        found, why = _read_mfds_law(start, end)
        items = [i for i in found if i.document_id in law_ids]
        _fill_bodies(items)
        reasons = {k: v for k, v in why.items() if k in law_ids}
        ids = ids - law_ids
    if ids:
        more, why = _read_mfds_boards(ids, start, end)
        items, reasons = items + more, {**reasons, **why}
    return items, reasons


def _read_mfds_boards(ids: set[str], start: date, end: date) -> tuple[list[Any], dict[str, str]]:
    import collect_mfds as m
    import source_reconcile as sr
    boards = sorted({i.split("-", 1)[0] for i in ids if "-" in i})
    unknown = [b for b in boards if b not in m._MFDS_RSS_BOARD_MAP]
    if unknown:
        raise RuntimeError(f"모르는 보드: {', '.join(unknown)}")
    docs, partial, notes, _undated = sr.mfds_board_list_docs(boards, set(), start, end,
                                                             max_pages=MFDS_LIST_MAX_PAGES)
    found = {d.document_id: d for d in docs if d.document_id in ids}
    if partial and set(found) != ids:
        raise RuntimeError("게시판 목록 일부 확인 못 함: " + " / ".join(notes)[:300])
    items: list[Any] = []
    reasons: dict[str, str] = {}
    for doc_id, d in found.items():
        brd_id = doc_id.split("-", 1)[0]
        type_or_class = m._MFDS_RSS_BOARD_MAP[brd_id]
        # _collect_rss_feed 의 수집 게이트와 같은 판정(안전성 서한은 Pending 이어도 넣는다)
        if m._mfds_relevance(d.title, "") == "Pending" and type_or_class != m.TYPE_SAFETY_LETTER:
            reasons[doc_id] = "relevance_pending"
            continue
        items.append(m._build_item(
            brd_id=brd_id, type_or_class=type_or_class, feed_url=d.url,
            title=d.title, link=d.url, date_iso=d.published, body="",
            raw={"brdId": brd_id, "title": d.title, "link": d.url, "date": d.published,
                 "description": "", "format": "board_list"}))
    _fill_bodies(items)
    return items, reasons


READERS: dict[str, Callable[[set[str], date, date], tuple[list[Any], dict[str, str]]]] = {
    "hc": read_hc, "who": read_who, "ema": read_ema, "mfds": read_mfds}


def plan(ids: list[str], items: list[Any], reasons: dict[str, str], existing: set[str],
         *, today: date, allow_recent: bool) -> tuple[list[dict[str, Any]], bool]:
    """문서별 처리 판정(순수). 반환: (행, --apply 해도 되나)."""
    by_id = {i.document_id: i for i in items}
    recent_cut = (today - timedelta(days=RECENT_GUARD_DAYS)).isoformat()
    rows, ok = [], True
    for doc in ids:
        it = by_id.get(doc)
        if it is None:
            reason = reasons.get(doc, "")
            rows.append({"document_id": doc, "status": "excluded" if reason else "not_found",
                         "reason": reason})
            ok = ok and bool(reason)      # 사유 없이 못 찾은 글이 있으면 멈춘다
            continue
        rid = raw_signal_id_for(it.source, it.document_id)
        row = {"document_id": doc, "raw_signal_id": rid, "date": it.date_iso,
               "title": it.headline, "tier": it.signal_tier, "relevance": it.qa_relevance}
        if doc.startswith(LAW_PREFIXES):
            row.update(law_columns(it))
        if rid in existing:
            row["status"] = "exists"
        elif it.date_iso >= recent_cut and not allow_recent:
            row["status"] = "too_recent"     # 21일 이내 — 백필이 아니라 매일 수집의 몫
            ok = False
        else:
            row["status"] = "would_insert"
            row["_item"] = it
        rows.append(row)
    return rows, ok


def apply_rows(rows: list[dict[str, Any]], *, base: str, key: str, collected_at: str,
               append: Callable[..., Any] | None = None) -> bool:
    append = append or fsa.append_intake_item_with_findings_to_supabase
    all_ok = True
    for row in rows:
        if row.get("status") != "would_insert":
            continue
        res = append(base, key, row["_item"], collected_at=collected_at)
        status = str(getattr(res, "status", "") or "error")
        # 정본 행이 새로 들어갔고 지적사항 쪽도 실패가 없을 때만 성공(partial·invalid·error 는 실패로 센다)
        if status in ("inserted", "raw_signal_inserted") and getattr(res, "raw_signal_status", "") == "inserted":
            row["status"] = "inserted"
        elif status == "duplicate":
            row["status"] = "exists"          # 조회와 쓰기 사이에 다른 경로가 넣었다 — 덮지 않았다
        else:
            row["status"] = status
        row["findings_inserted"] = getattr(res, "findings_inserted", 0)
        all_ok = all_ok and row["status"] in ("inserted", "exists")
    return all_ok


def _public(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]


def scan_law(base: str, key: str, start: date, end: date) -> int:
    """기간 안의 행정규칙·법령 가운데 정본에 없는 것 — 읽기만 한다."""
    try:
        items, reasons = _read_mfds_law(start, end)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"mode": "scan", "ok": False, "error": f"원천 읽기 실패: {type(exc).__name__}"},
                         ensure_ascii=False))
        return 2
    existing = (fsa.existing_raw_signal_ids(base, key, [raw_signal_id_for(i.source, i.document_id) for i in items])
                if items else set())
    if existing is None:
        print(json.dumps({"mode": "scan", "ok": False, "error": "정본 조회 실패"}, ensure_ascii=False))
        return 2
    missing = [i for i in items if raw_signal_id_for(i.source, i.document_id) not in existing]
    _fill_bodies(missing)
    rows = [{"document_id": i.document_id, "date": i.date_iso, "title": i.headline,
             "relevance": i.qa_relevance, **law_columns(i)} for i in missing]
    print(json.dumps({"mode": "scan", "ok": True, "since": start.isoformat(), "until": end.isoformat(),
                      "collected": len(items), "missing": len(rows), "rows": rows,
                      "excluded": reasons}, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--source", required=True, choices=SOURCES)
    p.add_argument("--ids", default="", help="쉼표로 구분한 document_id")
    p.add_argument("--ids-file", type=Path, help="한 줄에 document_id 하나")
    p.add_argument("--since", default="", help="수집기 창 시작(YYYY-MM-DD). 기본 365일 전")
    p.add_argument("--apply", action="store_true", help="대표 승인 뒤에만")
    p.add_argument("--until", default="", help="식약처 법령 훑기 끝 날짜(번호 없이, 미리보기만)")
    p.add_argument("--allow-recent", action="store_true", help="21일 이내 글도 넣는다(알림에 걸릴 수 있음)")
    p.set_defaults(supabase_url="", service_role_key="")
    args = p.parse_args(argv)

    ids = [s.strip() for s in args.ids.split(",") if s.strip()]
    if args.ids_file:
        ids += [s.strip() for s in args.ids_file.read_text(encoding="utf-8").splitlines() if s.strip()]
    ids = list(dict.fromkeys(ids))
    scan = bool(args.until)
    if scan and (args.source != "mfds" or ids or args.apply or not args.since):
        p.error("--until 은 --source mfds 와 --since 만 함께 쓴다(번호·--apply 불가)")
    if not ids and not scan:
        p.error("--ids 또는 --ids-file 이 필요합니다")
    today = datetime.now(timezone.utc).date()
    start = date.fromisoformat(args.since) if args.since else today - timedelta(days=365)

    creds = resolve_supabase_service_credentials(args)
    base = normalize_supabase_url(creds[0]) if creds else None
    if base is None:
        p.error("SUPABASE_URL(https)과 SUPABASE_SERVICE_ROLE_KEY가 필요합니다")
    key = creds[1]
    if scan:
        return scan_law(base, key, start, date.fromisoformat(args.until))

    try:
        items, reasons = READERS[args.source](set(ids), start, today)
    except Exception as exc:  # noqa: BLE001 — 원천 실패는 '확인 못 함'이지 0건이 아니다
        print(json.dumps({"mode": "preview", "ok": False, "error": f"원천 읽기 실패: {type(exc).__name__}"},
                         ensure_ascii=False))
        return 2
    rids = [raw_signal_id_for(i.source, i.document_id) for i in items]
    existing = fsa.existing_raw_signal_ids(base, key, rids) if rids else set()
    if existing is None:
        print(json.dumps({"mode": "preview", "ok": False, "error": "정본 조회 실패 — 쓰지 않음"},
                         ensure_ascii=False))
        return 2
    rows, ok = plan(ids, items, reasons, existing, today=today, allow_recent=args.allow_recent)
    counts = Counter(r["status"] for r in rows)
    if not args.apply or not ok:
        print(json.dumps({"mode": "preview", "source": args.source, "ok": ok, "counts": counts,
                          "rows": _public(rows)}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    done = apply_rows(rows, base=base, key=key, collected_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({"mode": "apply", "source": args.source, "ok": done,
                      "counts": Counter(r["status"] for r in rows), "rows": _public(rows)},
                     ensure_ascii=False, indent=2))
    return 0 if done else 1


if __name__ == "__main__":
    raise SystemExit(main())
