#!/usr/bin/env python3
"""GRM MFDS Administrative Action Collector - Phase 2c.

Collects data.go.kr service 15058457 (MFDS medicinal administrative
actions) as enforcement-proxy intake rows for manufacturing/quality signals.
"""

from __future__ import annotations

import hashlib
import html
import re
import urllib.parse

import intake_exclusion as _xl
from grm_mfds_item_class import enrich_raw_payload
from datetime import date
from typing import Any

from grm_common import (
    cap_health,
    DatagoPageError,
    datago_paginate,
    env_flag,
    http_get_html,
    http_get_json,
    log,
    parse_datago_date,
    parse_int_safe,
    text_field,
    datago_normalize_items,
    datago_extract_items,
)
from collect_intake import (
    IntakeItem,
    SOURCE_MFDS,
    SRC_TYPE_OFFICIAL_API,
    _within_window,
)


ADMIN_API_ENDPOINT = (
    "https://apis.data.go.kr/1471000/MdcinExaathrService04"
    "/getMdcinExaathrList04"
)
DATASET_URL = "https://www.data.go.kr/data/15058457/openapi.do"
# 행정처분 건별 상세(L1 후보) — scaffold 가 raw.ADM_DISPS_SEQ 로 조립하는 것과 동형.
NEDRUG_ADMIN_DETAIL_TPL = (
    "https://nedrug.mfds.go.kr/pbp/CCBAO01/getItem?dispsApplySeq={seq}"
)

TYPE_ADMIN_ACTION = "admin-action"
LANGUAGE_KO = "KO"
REGION_MFDS = "Korea (MFDS)"

PAGE_SIZE = 100
MAX_PAGES = 20
TOTAL_COUNT_WARNING_THRESHOLD = 1_500
GRM_PROBLEM_PREFIX = "[GRM 문제]"

# [백필 관측 2026-08-05] recall 과 동형 — 페이지 실패는 1건이라도 수집했으면
# `(items, None)` 으로 조용히 부분 성공한다. 반환값 규약(매일 라인)은 그대로 두고
# 관측치만 모듈 전역에 남겨, 백필이 읽어 리포트·종료코드로 표면화한다.
LAST_HEALTH: dict[str, Any] = {}


def judge_page_order(page_edges: list[tuple[str, str]]) -> str:
    """페이지별 (첫 처분일, 끝 처분일) 목록으로 API 정렬 방향을 판정한다(순수 함수·추가 요청 0).

    첫 쪽 첫 건 vs 마지막 쪽 끝 건의 ISO 날짜를 비교한다. 반환: newest-first | oldest-first |
    unknown(날짜 없음·같음). `order=Y` 가 최신순이라는 설계 문서 근거를 실제 응답으로 한 번
    확인하기 위한 관측이다 — 2,000건(MAX_PAGES×PAGE_SIZE)을 넘으면 오래된순일 때 최신 몫이
    영구히 안 보이므로, 넘기 전에 확정해 둔다.
    """
    dated = [(a, b) for a, b in page_edges if a and b]
    if not dated:
        return "unknown"
    first, last = dated[0][0], dated[-1][1]
    if first > last:
        return "newest-first"
    if first < last:
        return "oldest-first"
    return "unknown"


def _set_last_health(
    *,
    collected: int,
    total_count: int,
    pages_seen: int,
    truncated: bool,
    filtered: int,
    page_warnings: list[str],
    cap: dict[str, Any] | None = None,
    window_count: int = 0,
    duplicate_count: int = 0,
    raw_count: int = 0,
    order_check: str = "",
) -> None:
    global LAST_HEALTH
    total_count_warning = ""
    if total_count > TOTAL_COUNT_WARNING_THRESHOLD:
        total_count_warning = (
            f"{GRM_PROBLEM_PREFIX} 식약처 행정처분 원천 총건수 {total_count:,}건 "
            f"— 경보 기준 {TOTAL_COUNT_WARNING_THRESHOLD:,}건 초과 "
            f"(수집 상한 {MAX_PAGES * PAGE_SIZE:,}건)"
        )
        log("WARN", total_count_warning)
    LAST_HEALTH = {
        **(cap or cap_health("식약처 행정처분", None, 0)),
        "collected": collected,
        "total_count": total_count,
        "total_count_warning": total_count_warning,
        "pages_seen": pages_seen,
        "truncated": truncated,
        "filtered": filtered,
        "page_warnings": list(page_warnings),
        "window_count": window_count,
        "excluded_count": filtered,
        "duplicate_count": duplicate_count,
        "raw_count": raw_count,
        "order_check": order_check,
    }

ADMIN_TIER3_TERMS = [
    "gmp",
    "우수의약품제조관리기준",
    "제조관리",
    "품질관리",
    "품질부적합",
    "품질검사",
    "제조업무정지",
    "제조정지",
    "기준서",
    "회수절차",
    "제조기록서",
    "거짓작성",
    "변경 미허가",
    "시험",
    "함량",
    "용출",
    "무균",
    "미생물",
    "불순물",
    "니트로사민",
    "자료",
    "데이터",
    "실태조사",
    "회수",
    "거짓",
    "부정",
]

PHARMA_RESCUE_TERMS = [
    "의약품",
    "마약류",
    "원료의약품",
    "생물학적제제",
    "제제",
    "정제",
    "캡슐",
    "주사",
    "밀리그램",
    "시럽",
]

DRUG_PRODUCT_RESCUE_TERMS = [
    "마약류",
    "원료의약품",
    "생물학적제제",
    "정제",
    "캡슐",
    "주사",
    "밀리그램",
    "시럽",
]

LOW_VALUE_ADMIN_TERMS = [
    "화장품",
    "광고업무정지",
    "광고 업무정지",
    "보건용마스크",
    "황사방역마스크",
    "방역마스크",
    "의료기기",
    "체외진단",
]


def _url_verify_enabled() -> bool:
    """E2 — `ENABLE_MFDS_URL_VERIFY`(기본 off). on 일 때만 후보 L1 을 collect 시점에
    live verify 해 official_url L1 을 승격/강등한다. off 면 수집기 동작·골든 전부 불변."""
    return env_flag("ENABLE_MFDS_URL_VERIFY")


# [12-22] data.go.kr 행정처분 API 가 12-10 수집분부터 EXPOSE_CONT(위반내용) 칸 없이 오는데 nedrug 공고 상세에는
# 위반내용이 있다. 칸이 비면 공고 상세(같은 처분일련번호)에서 읽어 채운다. 공고에도 정말 없으면 그렇다고 표시해
# 필드 계약이 '사유 있음'으로 보게 하고, 읽지 못하면 비운 채 사유를 남겨 매일 점검이 결손으로 올린다.
VIOLATION_SOURCE_KEY = "EXPOSE_CONT_source"     # 채운 출처 — "nedrug_notice"
VIOLATION_STATUS_KEY = "EXPOSE_CONT_status"     # 못 채운 사유 — absent_on_notice / notice_unreadable / notice_fetch_failed
VIOLATION_ABSENT = "absent_on_notice"
_NOTICE_VIOLATION_RE = re.compile(r'<th[^>]*>\s*위반내용\s*</th>\s*<td[^>]*>(.*?)</td>', re.S)


def _violation_fallback_enabled() -> bool:
    """`ENABLE_MFDS_ADMIN_VIOLATION_FALLBACK` — 수집 워크플로 기본 켬, 로컬·시험 기본 끔(네트워크)."""
    return env_flag("ENABLE_MFDS_ADMIN_VIOLATION_FALLBACK")


def parse_notice_violation(html_text: str) -> str | None:
    """nedrug 행정처분 공고 상세의 위반내용 칸. 칸은 있는데 비었으면 "", 칸이 없으면(구조 변경) None. 자르지 않는다."""
    m = _NOTICE_VIOLATION_RE.search(html_text or "")
    if not m:
        return None
    text = re.sub(r"<br\s*/?>", "\n", m.group(1), flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


def fill_violation_from_notice(raw: dict[str, Any], *, get_html=None) -> dict[str, Any]:
    """API 행의 EXPOSE_CONT 가 비었으면 공고 상세에서 채운 **새** dict 를 돌려준다(원 행은 그대로).

    채우면 출처 표식을, 못 채우면 사유 표식을 남긴다. 채울 일이 없거나 처분일련번호가 없으면 원 행 그대로."""
    seq = _text(raw, "ADM_DISPS_SEQ")
    if _text(raw, "EXPOSE_CONT") or not seq:
        return raw
    out = dict(raw)
    url = NEDRUG_ADMIN_DETAIL_TPL.format(seq=urllib.parse.quote(seq, safe=""))
    try:
        text = parse_notice_violation((get_html or http_get_html)(url))
    except Exception as e:  # noqa: BLE001 — 그 행만 비운 채 사유를 남긴다(수집은 계속)
        log("WARN", f"행정처분 {seq} 공고 위반내용 읽기 실패: {e}")
        out[VIOLATION_STATUS_KEY] = "notice_fetch_failed"
        return out
    if text is None:
        out[VIOLATION_STATUS_KEY] = "notice_unreadable"
    elif not text:
        out[VIOLATION_STATUS_KEY] = VIOLATION_ABSENT
    else:
        out["EXPOSE_CONT"] = text
        out[VIOLATION_SOURCE_KEY] = "nedrug_notice"
    return out


def _admin_body_full_enabled() -> bool:
    """[소스확장 2026-07-02] `ENABLE_MFDS_ADMIN_BODY_FULL`(기본 off) — WL 의
    `ENABLE_WL_BODY_FULL` 과 동형. on 일 때만 다단락 Body(위반상세+근거법령+처분명·과징금)를
    raw 에 `admin_body_full` 로 노출해 심층분석(deep_analysis) fan-out 입력으로 쓴다. 외부
    fetch 0(이미 수집된 DB 필드 조립). off(기본) 면 키 부재 → scaffold deep_analysis_ready=False
    → 골든/동작 완전 불변(활성은 사람 게이트)."""
    return env_flag("ENABLE_MFDS_ADMIN_BODY_FULL")


def _verify_admin_l1(seq: str, firm: str) -> tuple[str, str]:
    """후보 L1(`CCBAO01/getItem?dispsApplySeq={seq}`)을 verify_url_live 로 판정.

    반환 (verdict, candidate_url). verdict ∈ {"pass","fail"} — pass 면 scaffold 가
    검증된 L1 으로 단언(⚠️ 없음), fail 이면 L2 인덱스 + ⚠️ fallback 으로 강등한다.
    nedrug getItem 은 무효 seq 도 HTTP 200(오류 셸·~2.6KB)이라 길이·오류마커로 판정
    (verify_url_live 가 200∧오류셸 아님∧길이≥min∧기대어 포함 을 ok 로 본다).
    """
    candidate = NEDRUG_ADMIN_DETAIL_TPL.format(
        seq=urllib.parse.quote(seq, safe=""))
    try:
        from brief_lint import verify_url_live  # lazy — flag off 면 import 도 안 함
        res = verify_url_live(candidate, expect_terms=["행정처분"])
        verdict = "pass" if res.get("ok") else "fail"
    except Exception:  # noqa: BLE001 — verify 불가는 미검증=강등(차단 측 안전)
        verdict = "fail"
    return verdict, candidate


_parse_int = parse_int_safe
_text = text_field
_parse_api_date = parse_datago_date


def _item_date(raw: dict[str, Any]) -> str:
    return _parse_api_date(_text(raw, "LAST_SETTLE_DATE"))


def _extract_items(data: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int, int, str]:
    return datago_extract_items(data, default_page_size=PAGE_SIZE)


def _document_id(raw: dict[str, Any]) -> str:
    seq = _text(raw, "ADM_DISPS_SEQ")
    if seq:
        return f"admin-{seq}"
    fallback = "|".join(
        [
            _text(raw, "ENTP_NAME"),
            _text(raw, "ITEM_NAME"),
            _text(raw, "LAST_SETTLE_DATE"),
            _text(raw, "ADM_DISPS_NAME"),
        ]
    )
    digest = hashlib.sha1(fallback.encode("utf-8")).hexdigest()[:12]
    return f"admin-{digest}"


def _tier_text(raw: dict[str, Any]) -> str:
    return "\n".join(
        [
            _text(raw, "ITEM_NAME"),
            _text(raw, "EXPOSE_CONT"),
            _text(raw, "ADM_DISPS_NAME"),
            _text(raw, "BEF_APPLY_LAW"),
        ]
    ).lower()


def _pharma_text(raw: dict[str, Any]) -> str:
    # rescue 검사용 haystack. 바 '정제'(tablet) 가 '정제수'(purified water·비의약품)를
    # 부분매칭하지 않도록 '정제수'를 선제거한다(compute_modality 의 haystack.replace
    # ("정제수","") 와 동형 — 다른 rescue term(주사·캡슐 등)에는 영향 없음).
    return "\n".join(
        [
            _text(raw, "ITEM_NAME"),
            _text(raw, "EXPOSE_CONT"),
            _text(raw, "ADM_DISPS_NAME"),
        ]
    ).lower().replace("정제수", "")


def _has_actionable_signal(raw: dict[str, Any]) -> bool:
    text = _tier_text(raw)
    return any(term.lower() in text for term in ADMIN_TIER3_TERMS)


def _has_pharma_signal(raw: dict[str, Any]) -> bool:
    text = _pharma_text(raw)
    return any(term.lower() in text for term in PHARMA_RESCUE_TERMS)


def _has_drug_product_signal(raw: dict[str, Any]) -> bool:
    text = _pharma_text(raw)
    return any(term.lower() in text for term in DRUG_PRODUCT_RESCUE_TERMS)


def _is_collectable(raw: dict[str, Any]) -> bool:
    text = _tier_text(raw)
    pharma_signal = _has_pharma_signal(raw)
    action_signal = _has_actionable_signal(raw)
    low_value = any(term.lower() in text for term in LOW_VALUE_ADMIN_TERMS)
    if low_value and not (action_signal and _has_drug_product_signal(raw)):
        return False
    return action_signal or pharma_signal


def _signal_tier(raw: dict[str, Any]) -> str:
    return "Tier 3" if _has_actionable_signal(raw) else "Tier 2"


def _body(raw: dict[str, Any]) -> str:
    parts = [
        _text(raw, "EXPOSE_CONT"),
        f"처분명: {_text(raw, 'ADM_DISPS_NAME')}" if _text(raw, "ADM_DISPS_NAME") else "",
        f"적용법령: {_text(raw, 'BEF_APPLY_LAW')}" if _text(raw, "BEF_APPLY_LAW") else "",
        f"최종처분일자: {_text(raw, 'LAST_SETTLE_DATE')}" if _text(raw, "LAST_SETTLE_DATE") else "",
        f"공개종료일자: {_text(raw, 'RLS_END_DATE')}" if _text(raw, "RLS_END_DATE") else "",
        f"업체주소: {_text(raw, 'ADDR')}" if _text(raw, "ADDR") else "",
        f"업체번호: {_text(raw, 'ENTP_NO')}" if _text(raw, "ENTP_NO") else "",
        f"사업자등록번호: {_text(raw, 'BIZRNO')}" if _text(raw, "BIZRNO") else "",
        f"품목기준코드: {_text(raw, 'ITEM_SEQ')}" if _text(raw, "ITEM_SEQ") else "",
    ]
    return "\n".join(part for part in parts if part)


_RULE_VERSION_CACHE: list[str] = []


def _exclusion_rule_version() -> str:
    """행정처분 수집 판정(`_is_collectable`)의 AST 지문 - 저가치·약 신호 어휘가 바뀌면 달라진다."""
    if not _RULE_VERSION_CACHE:
        _RULE_VERSION_CACHE.append(_xl.rule_fingerprint(
            ("_is_collectable",), ("collect_mfds_admin_action", "grm_taxonomy")))
    return _RULE_VERSION_CACHE[0]


def _record_exclusion(raw: dict[str, Any], title: str, date_iso: str, reason: str,
                      rule_version: str) -> None:
    """제외 장부에 행정처분 한 건(원천 대조 감시가 '의도적 제외'로 센다). 키는 수집됐다면 쓸 키와 같다."""
    _xl.record(source=SOURCE_MFDS, document_id=_document_id(raw), official_url=DATASET_URL,
               title=title or _text(raw, "ENTP_NAME"), published_date=date_iso,
               reason_code=reason, rule_version=rule_version, basis=_xl.BASIS_METADATA)


SITE_COUNTRY_KR = "대한민국"
# 수입 건이 아닌데 '수입' 글자가 들어가는 법령 이름·상투문. 이 글자 때문에 국내 제조업자 처분이 수입 건으로
# 읽혀 국가가 비었다(2026-12-26 실측 10건). 판정 전에 이 문구만 지운다.
_IMPORT_WORD_IN_LAW_RE = re.compile(
    r"제조업\s*및\s*수입자의\s*시설\s*기준(?:령)?|품목\s*제조\s*금지나\s*품목\s*수입\s*금지")
_KR_MAKER_RE = re.compile(r"제조(?!번호|일자|원)")   # 제품의 제조번호·제조일자 언급은 제조업 처분이 아니다
_KR_ADDRESS_RE = re.compile(
    r"^(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청|충북|충남|전라|전북|전남|경상|경북|경남|제주)")


def _site_country(raw: dict[str, Any]) -> str:
    """국내 제조업자 처분이면 '대한민국'. 수입 건이거나 주소가 없으면 ''(수입품의 제조소는 국외이고 원문에 없다).

    근거 셋이 다 있어야 한다: 업체 주소가 국내 시·도로 시작 · 처분명에 제조 · 법령 이름을 뺀 글에 '수입' 없음.
    """
    if not _KR_ADDRESS_RE.match(_text(raw, "ADDR")) or not _KR_MAKER_RE.search(_text(raw, "ADM_DISPS_NAME")):
        return ""
    text = " ".join(_text(raw, k) for k in ("ADM_DISPS_NAME", "EXPOSE_CONT", "BEF_APPLY_LAW", "ITEM_NAME"))
    return "" if "수입" in _IMPORT_WORD_IN_LAW_RE.sub("", text) else SITE_COUNTRY_KR


def _to_item(raw: dict[str, Any], api_query_url: str) -> IntakeItem | None:
    firm = _text(raw, "ENTP_NAME")
    subject = _text(raw, "ITEM_NAME") or _text(raw, "ADM_DISPS_NAME")
    date_iso = _item_date(raw)
    if not subject or not date_iso:
        _record_exclusion(raw, subject, date_iso, "missing_required_field", "static-1")
        return None
    if not _is_collectable(raw):
        _record_exclusion(raw, subject, date_iso, "not_collectable", _exclusion_rule_version())
        return None

    headline = f"[행정처분] {subject}"
    if firm:
        headline = f"{headline} — {firm}"
    signal_tier = _signal_tier(raw)

    # P0 개선: 듀얼 링크 추적성 보강. 항목별 공식 URL이 없어 official_url은 데이터셋(L2)을
    # 유지하되, 품목기준코드(ITEM_SEQ)가 있으면 nedrug 품목 상세 '후보(미검증)' URL을 raw에 남긴다.
    raw_payload: dict[str, Any] = {
        "api": "data.go.kr 15058457",
        "endpoint": ADMIN_API_ENDPOINT,
        **raw,
    }
    item_seq = _text(raw, "ITEM_SEQ")
    if item_seq:
        raw_payload["nedrug_item_candidate_url"] = (
            "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail"
            f"?itemSeq={urllib.parse.quote(item_seq, safe='')}"
        )
        raw_payload["nedrug_item_candidate_note"] = "Routine 검증 후 인용 (미검증 후보 URL)"
        # [2026-09-21] 제품군 **근거** 보강 — 품목기준코드로 MFDS 허가정보의 ATC·주성분을
        #   받아 raw_payload 에 싣는다. 판정은 compute_modality 가 한다(여기서 결론짓지
        #   않는다 — 판정 로직이 두 군데로 갈라지면 이번 사건이 반복된다).
        #   조회 실패·0건은 조용히 넘어가고 근거 없이 판정하지 않는다.
        enrich_raw_payload(raw_payload, item_seq)

    # E2(resolve & verify, ENABLE_MFDS_URL_VERIFY=on 일 때만): 행정처분 건별 L1 후보를
    # collect 시점에 실제 검증해 scaffold 가 검증된 L1(pass) 또는 L2 인덱스+⚠️(fail)로
    # 조립하게 한다. flag off(기본) 면 키를 남기지 않아 scaffold 가 현행대로 seq→L1 을
    # 단언한다(수집기 동작·golden 불변). K3 관찰·collector 불가침 보호용 게이트.
    adm_seq = _text(raw, "ADM_DISPS_SEQ")
    if _url_verify_enabled() and adm_seq:
        verdict, candidate = _verify_admin_l1(adm_seq, firm)
        raw_payload["admin_l1_verify"] = verdict
        raw_payload["admin_l1_candidate_url"] = candidate

    # [소스확장 2026-07-02] 심층분석 fan-out 입력(flag 게이트, WL wl_body_full 동형).
    if _admin_body_full_enabled():
        body_full = _body(raw)
        if body_full.strip():
            raw_payload["admin_body_full"] = body_full

    return IntakeItem(
        source=SOURCE_MFDS,
        document_id=_document_id(raw),
        date_iso=date_iso,
        headline=headline,
        official_url=DATASET_URL,
        type_or_class=TYPE_ADMIN_ACTION,
        firm=firm,
        body=_body(raw),
        api_query=api_query_url,
        qa_relevance="Likely" if signal_tier == "Tier 3" else "Possible",
        osd_relevance="N/A",
        source_type=SRC_TYPE_OFFICIAL_API,
        signal_tier=signal_tier,
        raw_payload=raw_payload,
        site_country=_site_country(raw),
        language=LANGUAGE_KO,
        region_jurisdiction=REGION_MFDS,
    )


def collect_mfds_admin_actions(
    start: date,
    end: date,
    service_key: str,
) -> tuple[list[IntakeItem], str | None]:
    """Collect MFDS administrative action records."""
    _set_last_health(collected=0, total_count=0, pages_seen=0, truncated=False,
                     filtered=0, page_warnings=[])
    if not service_key:
        return [], "DATA_GO_KR_SERVICE_KEY 환경변수 필요"

    items: list[IntakeItem] = []
    seen_ids: set[str] = set()
    tier3_count = 0
    tier2_count = 0
    filtered_count = 0
    window_count = duplicate_count = raw_count = 0
    pages_seen = 0
    page_edges: list[tuple[str, str]] = []
    paginator = datago_paginate(
        ADMIN_API_ENDPOINT, service_key=service_key, extract=_extract_items,
        http_get=http_get_json, max_pages=MAX_PAGES, page_size=PAGE_SIZE,
        extra_params={"order": "Y"})
    try:
        for raw_items, masked_url in paginator:
            pages_seen += 1
            raw_count += len(raw_items)
            page_dates = [d for d in (_item_date(r) for r in raw_items) if d]
            page_edges.append((page_dates[0], page_dates[-1]) if page_dates else ("", ""))
            for raw in raw_items:
                date_iso = _item_date(raw)
                if not _within_window(date_iso, start, end):
                    continue
                window_count += 1
                if _violation_fallback_enabled():
                    raw = fill_violation_from_notice(raw)   # 분류(_is_collectable)도 위반내용을 본다 — 판정 전에 채운다
                item = _to_item(raw, masked_url)
                if item is None:
                    filtered_count += 1
                    continue
                if item.document_id in seen_ids:
                    duplicate_count += 1
                    continue
                seen_ids.add(item.document_id)
                items.append(item)
                if item.signal_tier == "Tier 3":
                    tier3_count += 1
                else:
                    tier2_count += 1
    except DatagoPageError as e:
        msg = f"MFDS admin-action API page={e.page_no} 실패: {e.cause}"
        if items:
            log("WARN", msg)
            _set_last_health(collected=len(items), total_count=paginator.total_count,
                             cap=paginator.health("식약처 행정처분"),
                             pages_seen=pages_seen, truncated=False,
                             filtered=filtered_count, page_warnings=[msg], window_count=window_count,
                             duplicate_count=duplicate_count, raw_count=raw_count)
            return items, None
        _set_last_health(collected=0, total_count=paginator.total_count,
                         cap=paginator.health("식약처 행정처분"),
                         pages_seen=pages_seen, truncated=False,
                         filtered=filtered_count, page_warnings=[msg], window_count=window_count,
                         duplicate_count=duplicate_count, raw_count=raw_count)
        return [], msg

    total_count = paginator.total_count
    # P2 개선: page cap 도달을 WARN-only가 아니라 truncated 에러로 승격 (loud failure).
    truncated_msg: str | None = None
    if paginator.truncated:
        truncated_msg = (f"MFDS admin-action API max_pages={MAX_PAGES} 도달 — truncated "
                         f"(수집 {len(items)}건, totalCount={total_count}, 이후 항목 누락 가능)")
        log("WARN", truncated_msg)

    log(
        "INFO",
        "MFDS admin-action 수집 완료: "
        f"{len(items)}건 (Tier 3={tier3_count}, Tier 2={tier2_count}, "
        f"filtered={filtered_count}, totalCount={total_count})",
    )
    order_check = judge_page_order(page_edges)
    first_edge = next((a for a, _ in page_edges if a), "")
    last_edge = next((b for _, b in reversed(page_edges) if b), "")
    if order_check == "oldest-first":
        log("WARN", "[GRM 문제] 식약처 행정처분 API 정렬이 오래된순 — "
                    f"1쪽 {first_edge} < 끝쪽 {last_edge}. 2,000건 초과 시 최신 몫 누락")
    else:
        log("INFO", f"MFDS admin-action 정렬 확인: {order_check} "
                    f"(첫 쪽 첫 건 {first_edge or '-'}, 끝 쪽 끝 건 {last_edge or '-'}, "
                    f"쪽 {pages_seen})")
    _set_last_health(collected=len(items), total_count=total_count,
                     cap=paginator.health("식약처 행정처분"),
                     pages_seen=pages_seen, truncated=bool(paginator.truncated),
                     filtered=filtered_count, page_warnings=[], window_count=window_count,
                     duplicate_count=duplicate_count, raw_count=raw_count,
                     order_check=order_check)
    return items, truncated_msg
