#!/usr/bin/env python3
"""Brevo 리스트 구독자 수 → Supabase 일별 스냅샷 (077 newsletter_subscribers_daily).

"구독자가 늘고 있나"의 정본은 Brevo 다(더블옵트인을 마친 사람만 리스트에 남는다).
지금까지는 사람이 Brevo 화면을 캡처해 세었다(2026-09-01 "6→8"). 이 스크립트가 하루
1회(grm-rum-analytics.yml 의 두 번째 스텝) 리스트의 구독자 수를 읽어 그 날짜 행으로
남긴다. 같은 날 재실행은 덮어쓴다(멱등).

## 어느 수를 "구독자"로 부르나
Brevo `GET /v3/contacts/lists/{id}` 는 `uniqueSubscribers`·`totalSubscribers`·
`totalBlacklisted` 를 준다. Brevo 는 `totalSubscribers`/`totalBlacklisted` 지원 중단을
예고했고 그때는 **0 으로 온다** — 0 을 그대로 저장하면 "구독자 전원 이탈"로 읽힌다(침묵
실패). 그래서 ①`uniqueSubscribers` → ②`totalSubscribers` 순으로 읽고, ③둘 다 없거나
0 이면 `GET /contacts/lists/{id}/contacts?limit=1` 의 `count` 로 교차 확인한다.

## 로그
이 저장소는 PUBLIC 이라 Actions 로그가 공개다. 구독자 **수**는 운영 사실이지 개인정보가
아니므로 찍는다(newsletter.py 의 "개수는 남긴다" 관례). 이메일·이름은 애초에 읽지 않는다.

## 격리 겹침(구독 폭탄 보정)
KO 리스트 중 격리 리스트("GRM 격리(가짜가입)")에도 들어 있는 인원을 `quarantined_overlap`,
격리 리스트 전체 인원을 `quarantine_list_total` 로 같은 행에 남긴다. 성장 일보의 확정 구독자 =
`total_subscribers - quarantined_overlap`(growth_daily_v2). 격리 리스트는 환경변수
GRM_NEWSLETTER_QUARANTINE_LIST_ID 가 우선, 없으면 이름으로 찾는다(만들지 않는다). 겹침을 못 재면
(리스트 없음·API 오류) 두 열을 **비워 둔다**(0 으로 쓰면 "격리 0명"으로 읽힌다). 이메일은 메모리에서만 쓴다.

## 영문 리스트(194)
영문 리스트(환경변수 GRM_NEWSLETTER_LIST_ID_EN)도 **자기 행**으로 남긴다(list_id=영문 리스트 id,
`lang='en'`). KO 행은 종전 그대로 쓴다(`lang` 키를 보내지 않는다 = NULL = 국문). 읽는 쪽은 국문만
`newsletter_subscribers_daily_ko` 뷰로, 국문·영문·합계는 `newsletter_lang_summary` 로 읽는다(194).
`lang` 열은 194 마이그레이션이 만든다 — 열이 없으면(194 미적용) 영문 행 적재가 거부되므로 경고만 남기고
넘어간다. 그 덕에 194 전에는 영문 행이 표에 들어가지 않아, 리스트를 가리지 않고 "최신 행"을 읽는 옛 함수가
영문 행을 국문 수로 읽는 일이 없다. 영문 쪽 실패는 국문 스냅샷의 성공을 뒤집지 않는다(exit 0).
영문 격리 겹침은 국문 겹침을 재며 이미 받은 격리 리스트 행으로 함께 센다(추가 호출 없음).
두 리스트를 다 받는 사람 수(격리 제외)는 영문 행의 `ko_overlap`(196)에 남긴다 — 합계에서 한 번만 세려고.

## 클린 skip
`NEWSLETTER_API_KEY` 미설정 = exit 0 (RUM 수집기의 토큰 미설정 관례와 동형).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
from typing import Any

import grm_cli

BREVO_BASE = "https://api.brevo.com/v3"
TABLE = "newsletter_subscribers_daily"
KST = _dt.timezone(_dt.timedelta(hours=9))


def kst_today() -> str:
    return _dt.datetime.now(tz=KST).date().isoformat()


def _headers(api_key: str) -> "dict[str, str]":
    return {"api-key": api_key, "accept": "application/json"}


def fetch_list(api_key: str, list_id: int, *, timeout: float = 30.0) -> "dict[str, Any]":
    import requests  # 지연 import — 순수 함수만 쓰는 테스트는 네트워크 0
    r = requests.get(f"{BREVO_BASE}/contacts/lists/{int(list_id)}", timeout=timeout,
                     headers=_headers(api_key))
    r.raise_for_status()
    return r.json() or {}


def fetch_contacts_count(api_key: str, list_id: int, *, timeout: float = 30.0) -> "int | None":
    """리스트의 연락처 수(`count`). 리스트 상세의 집계 필드가 비었을 때의 교차 확인용."""
    import requests
    r = requests.get(f"{BREVO_BASE}/contacts/lists/{int(list_id)}/contacts",
                     params={"limit": 1, "offset": 0}, timeout=timeout,
                     headers=_headers(api_key))
    r.raise_for_status()
    body = r.json() or {}
    try:
        return int(body.get("count"))
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> "int | None":
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_counts(body: "dict[str, Any]", *, contacts_count: "int | None" = None) -> "dict[str, Any]":
    """리스트 상세 응답 → 저장 행의 수치 부분(순수 함수).

    `total_subscribers` 는 uniqueSubscribers → totalSubscribers → contacts_count 순.
    둘 다 0 인데 contacts_count 가 양수면 contacts_count 를 택한다(지원 중단 시 0 방어).
    """
    unique = _int_or_none(body.get("uniqueSubscribers"))
    total = _int_or_none(body.get("totalSubscribers"))
    blacklisted = _int_or_none(body.get("totalBlacklisted")) or 0
    chosen = unique if unique is not None else total
    source = "uniqueSubscribers" if unique is not None else ("totalSubscribers" if total is not None else "")
    if (chosen is None or chosen == 0) and contacts_count is not None and contacts_count > 0:
        chosen = contacts_count
        source = "contacts.count"
    if chosen is None:
        raise SystemExit("Brevo 응답에 구독자 수 필드가 없다(uniqueSubscribers/totalSubscribers/count) — "
                         f"keys={sorted(body.keys())}")
    return {"total_subscribers": int(chosen), "total_blacklisted": int(blacklisted),
            "unique_subscribers": unique, "source": source}


def build_row(counts: "dict[str, Any]", *, list_id: int, snap_date: str) -> "dict[str, Any]":
    return {"snap_date": snap_date, "list_id": int(list_id),
            "total_subscribers": counts["total_subscribers"],
            "total_blacklisted": counts["total_blacklisted"],
            "unique_subscribers": counts.get("unique_subscribers")}


def count_overlap(quarantine_rows: "list[dict[str, Any]]", ko_list_id: int,
                  ko_emails_loader=None) -> int:
    """격리 리스트 연락처 중 KO 리스트에도 속한 수.

    Brevo 연락처 행의 `listIds` 로 센다. 행에 `listIds` 키가 하나도 없으면(응답 모양 차이)
    `ko_emails_loader()` 가 주는 KO 주소 집합과의 교집합으로 센다."""
    if quarantine_rows and not any("listIds" in r for r in quarantine_rows):
        if ko_emails_loader is None:
            raise RuntimeError("격리 행에 listIds 가 없고 KO 주소 로더도 없다")
        ko = {str(e).lower() for e in ko_emails_loader()}
        return sum(1 for r in quarantine_rows if str(r.get("email") or "").lower() in ko)
    return sum(1 for r in quarantine_rows if int(ko_list_id) in [int(x) for x in (r.get("listIds") or [])])


def count_both(en_rows: "list[dict[str, Any]]", ko_emails: "set[str]", quarantined: "set[str]") -> int:
    """국문·영문을 다 받는 사람 수. 격리된 주소는 확정 수에서 이미 빠지므로 세지 않는다."""
    en = {str(r.get("email") or "").lower() for r in en_rows} - {""}
    return len((en & ko_emails) - quarantined)


def measure_quarantine(api_key: str, ko_list_id: int,
                       en_list_id: "int | None" = None) -> "dict[str, int] | None":
    """{'quarantined_overlap', 'quarantine_list_total'[, 'en_quarantined_overlap']} 또는 None(못 쟀다).

    en_list_id 를 주면 같은 격리 행으로 영문 리스트 겹침도 센다(못 세면 그 키만 뺀다). 주소는 로그에 쓰지 않는다."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
    import newsletter as nl
    try:
        sender = nl.BrevoSender(api_key)
        qid = nl._list_ids(os.environ.get("GRM_NEWSLETTER_QUARANTINE_LIST_ID", ""))
        qid = qid[0] if qid else sender.find_quarantine_list_id()
        if qid is None:
            print("격리 리스트 없음 — 겹침 열은 비워 둔다")
            return None
        rows = sender.list_contacts(qid)
        if not rows:  # 빈 응답과 '격리 0명'을 가를 수 없다 — 0 을 쓰면 확정 구독자가 부푼다
            print("::warning::격리 리스트가 빈 채로 왔다 — 겹침 열은 비워 둔다")
            return None
        overlap = count_overlap(rows, ko_list_id, lambda: sender._list_emails([int(ko_list_id)]))
        out = {"quarantined_overlap": overlap, "quarantine_list_total": len(rows)}
        if en_list_id is not None:
            try:
                out["en_quarantined_overlap"] = count_overlap(
                    rows, en_list_id, lambda: sender._list_emails([int(en_list_id)]))
            except Exception as exc:  # 영문 겹침 실패 = 영문 열만 비운다
                print(f"::warning::영문 격리 겹침 측정 실패 — 영문 열은 비워 둔다: {type(exc).__name__}")
            try:
                en_rows = sender.list_contacts(int(en_list_id))
                ko_emails = set(sender._list_emails([int(ko_list_id)]))
                if not en_rows or not ko_emails:
                    raise RuntimeError("국문 또는 영문 리스트가 빈 채로 왔다")
                out["ko_en_both"] = count_both(
                    en_rows, ko_emails, {str(r.get("email") or "").lower() for r in rows})
            except Exception as exc:  # 중복을 못 재면 비운다(0 = "중복 없음"으로 읽힌다)
                print(f"::warning::국문·영문 중복 측정 실패 — 비워 둔다: {type(exc).__name__}")
        return out
    except Exception as exc:  # 겹침 실패가 구독자 스냅샷 전체를 막지 않는다
        print(f"::warning::격리 겹침 측정 실패 — 열을 비워 둔다: {type(exc).__name__}")
        return None


def _optional_list_id(raw: Any) -> "int | None":
    try:
        return int(str(raw or "").strip())
    except ValueError:
        return None


def read_counts(api_key: str, list_id: int) -> "dict[str, Any]":
    body = fetch_list(api_key, list_id)
    probe = None
    if _int_or_none(body.get("uniqueSubscribers")) in (None, 0) \
            and _int_or_none(body.get("totalSubscribers")) in (None, 0):
        probe = fetch_contacts_count(api_key, list_id)
    counts = parse_counts(body, contacts_count=probe)
    # 운영 중인 리스트가 0명일 수는 없다. 장애 때 200 응답에 0 이 실려 와도 저장하지 않고 멈춘다.
    if counts["total_subscribers"] <= 0:
        raise SystemExit(f"리스트 {list_id} 구독자 수가 0 으로 왔다 — 저장하지 않는다(Brevo 응답 이상)")
    return counts


def build_en_row(counts: "dict[str, Any]", *, list_id: int, snap_date: str,
                 quarantine: "dict[str, int] | None") -> "dict[str, Any]":
    """영문 리스트 행(194). `lang='en'` 이 국문 행과 가르는 유일한 표지다. 겹침을 못 쟀으면 두 열을 비운다."""
    row = build_row(counts, list_id=list_id, snap_date=snap_date)
    row["lang"] = "en"
    if quarantine and quarantine.get("en_quarantined_overlap") is not None:
        row["quarantined_overlap"] = quarantine["en_quarantined_overlap"]
        row["quarantine_list_total"] = quarantine["quarantine_list_total"]
    if quarantine and quarantine.get("ko_en_both") is not None:
        row["ko_overlap"] = quarantine["ko_en_both"]
    return row


def upsert_row(url: str, key: str, row: "dict[str, Any]", *, timeout: float = 30.0) -> None:
    import requests
    base = grm_cli.normalize_supabase_url(url)
    if not base:
        raise SystemExit("SUPABASE_URL 형식 오류: " + repr(url))
    r = requests.post(base + "/rest/v1/" + TABLE, data=json.dumps([row]), timeout=timeout,
                      headers={"apikey": key, "Authorization": "Bearer " + key,
                               "Content-Type": "application/json",
                               "Prefer": "resolution=merge-duplicates,return=minimal"})
    if r.status_code >= 300:
        raise SystemExit(f"{TABLE} 적재 실패 {r.status_code}: {r.text[:400]}")


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Brevo 리스트 구독자 수 → Supabase 일별 스냅샷")
    ap.add_argument("--list-id", default=os.environ.get("GRM_NEWSLETTER_LIST_ID", ""),
                    help="Brevo 리스트 ID(기본: 환경변수 GRM_NEWSLETTER_LIST_ID)")
    ap.add_argument("--list-id-en", default=os.environ.get("GRM_NEWSLETTER_LIST_ID_EN", ""),
                    help="영문 Brevo 리스트 ID(기본: 환경변수 GRM_NEWSLETTER_LIST_ID_EN, 비면 영문 건너뜀)")
    ap.add_argument("--as-of", default=None, help="스냅샷 날짜(YYYY-MM-DD, 기본: KST 오늘)")
    ap.add_argument("--supabase-url", default=None)
    ap.add_argument("--service-role-key", default=None)
    ap.add_argument("--dry-run", action="store_true", help="읽기만 하고 적재하지 않는다")
    args = ap.parse_args(argv)

    api_key = (os.environ.get("NEWSLETTER_API_KEY") or "").strip()
    if not api_key:
        print("NEWSLETTER_API_KEY 미설정 — 구독자 스냅샷 건너뜀(클린 skip).")
        return 0
    try:
        list_id = int(str(args.list_id).strip())
    except ValueError:
        print("GRM_NEWSLETTER_LIST_ID(정수) 필요", file=sys.stderr)
        return 2

    en_list_id = _optional_list_id(args.list_id_en)
    if en_list_id == list_id:
        print("::warning::영문 리스트 ID 가 국문과 같다 — 영문 스냅샷 건너뜀")
        en_list_id = None

    counts = read_counts(api_key, list_id)
    snap_date = args.as_of or kst_today()
    row = build_row(counts, list_id=list_id, snap_date=snap_date)
    extra = (measure_quarantine(api_key, list_id, en_list_id) if en_list_id is not None
             else measure_quarantine(api_key, list_id))
    if extra:
        row.update({k: v for k, v in extra.items() if k in ("quarantined_overlap", "quarantine_list_total")})
    # 수는 운영 사실이라 찍는다. 이메일·이름은 읽지 않았다.
    print(f"{snap_date} 리스트 {list_id}: 구독자 {row['total_subscribers']}"
          f" · 수신거부 {row['total_blacklisted']} (출처 {counts['source']})"
          + (f" · 격리 겹침 {row['quarantined_overlap']}/{row['quarantine_list_total']}" if extra else ""))
    en_row = None
    if en_list_id is not None:
        try:
            en_counts = read_counts(api_key, en_list_id)
            en_row = build_en_row(en_counts, list_id=en_list_id, snap_date=snap_date, quarantine=extra)
            print(f"{snap_date} 영문 리스트 {en_list_id}: 구독자 {en_row['total_subscribers']}"
                  f" · 수신거부 {en_row['total_blacklisted']} (출처 {en_counts['source']})"
                  + (f" · 격리 겹침 {en_row['quarantined_overlap']}" if "quarantined_overlap" in en_row else ""))
        except (Exception, SystemExit) as exc:  # 영문 실패가 국문 스냅샷을 막지 않는다
            print(f"::warning::영문 리스트 {en_list_id} 읽기 실패 — 영문 행 건너뜀: {type(exc).__name__}")
            en_row = None
    if args.dry_run:
        return 0

    creds = grm_cli.resolve_supabase_service_credentials(args)
    if not creds:
        print("SUPABASE_URL/SERVICE_ROLE_KEY 미설정 — 적재 불가", file=sys.stderr)
        return 2
    url, key = creds
    try:
        upsert_row(url, key, row)
    except SystemExit as exc:
        if not extra:
            raise
        # 마이그레이션(열 추가) 전이면 새 열 때문에 실패한다 — 기존 열만으로 다시 시도하고 경고를 남긴다.
        print(f"::warning::새 열 포함 적재 실패({str(exc)[:120]}) — 기존 열만 적재(마이그레이션 176 미적용?)")
        for k in ("quarantined_overlap", "quarantine_list_total"):
            row.pop(k, None)
        upsert_row(url, key, row)
    print(f"{TABLE}: 1행 적재")
    if en_row is not None:
        try:
            try:
                upsert_row(url, key, en_row)
            except SystemExit:
                if "ko_overlap" not in en_row:
                    raise
                print("::warning::중복 인원 열 적재 실패 — 그 열만 빼고 적재(마이그레이션 196 미적용?)")
                en_row.pop("ko_overlap")
                upsert_row(url, key, en_row)
            print(f"{TABLE}: 영문 1행 적재")
        except SystemExit as exc:
            # lang 열이 없다 = 194 미적용. 영문 행을 넣지 않는 것이 옛 판독 함수를 지킨다(위 docstring).
            print(f"::warning::영문 행 적재 실패({str(exc)[:120]}) — 마이그레이션 194 미적용? 국문 행은 적재됨")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
