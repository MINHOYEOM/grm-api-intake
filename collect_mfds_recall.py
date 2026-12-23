#!/usr/bin/env python3
"""GRM MFDS Recall Collector - Phase 2c.

Collects data.go.kr service 15059114 (MFDS medicinal recall/sales-stop
records) as high-signal intake rows.
"""

from __future__ import annotations

import hashlib
from collections import Counter
import urllib.parse

import intake_exclusion as _xl
from grm_mfds_item_class import enrich_raw_payload
from datetime import date
from typing import Any

from grm_common import (
    cap_health,
    DatagoPageError,
    datago_paginate,
    http_get_json,
    log,
    parse_datago_date,
    parse_int_safe,
    text_field,
    datago_extract_items,
)
from collect_intake import (
    IntakeItem,
    SOURCE_MFDS,
    SRC_TYPE_OFFICIAL_API,
    _within_window,
)


# ★2026-12-06 Service04/List03 폐기(data.go.kr 응답 NO_OPENAPI_SERVICE_ERROR, 코드 12) →
#   Service05/List05 로 이전. 명세(15059114, 수정일 2026-08-20)상 요청 변수·응답 필드는 그대로다.
RECALL_API_ENDPOINT = (
    "https://apis.data.go.kr/1471000/MdcinRtrvlSleStpgeInfoService05"
    "/getMdcinRtrvlSleStpgelList05"
)
DATASET_URL = "https://www.data.go.kr/data/15059114/openapi.do"

TYPE_RECALL_QUALITY = "recall-quality"
LANGUAGE_KO = "KO"
REGION_MFDS = "Korea (MFDS)"

PAGE_SIZE = 100
MAX_PAGES = 25

# [백필 관측 2026-08-05] 페이지 단위 실패는 1건이라도 수집했으면 `(items, None)` 으로
# 돌아간다 — 매일 라인에서는 부분 수집이 옳지만(다음 날 다시 받는다), **1회성 백필에서는
# 조용한 부분 수집이 가장 위험하다.** 반환값 규약은 그대로 두고(매일 라인 동작 불변)
# 관측치만 모듈 전역에 남겨, 백필 스크립트가 읽어 리포트·종료코드로 표면화한다
# (collect_mfds_gmp_inspection.LAST_HEALTH 와 동형).
LAST_HEALTH: dict[str, Any] = {}

# [2026-12-23] 원천이 준 **모든** 행(창 필터 전)의 공개 칸 — 백필이 '원천 전체 목록'을
# 아티팩트로 남겨, DB 와 원천을 다시 부르지 않고 맞춰 보게 한다(옛 판·원천에서 내려간 문서).
# 반환값·적재에는 쓰지 않는다(매일 라인 동작 불변). 원천 공개 칸만 옮기고 자르지 않는다.
SOURCE_ROW_FIELDS: tuple[str, ...] = (
    "ENTRPS", "PRDUCT", "ITEM_SEQ", "STD_CD", "RECALL_COMMAND_DATE", "RTRVL_CMMND_DT",
    "RTRVL_RESN", "ENFRC_YN",
)
LAST_SOURCE_ROWS: list[dict[str, str]] = []
# [2026-12-23] 주간 전체 훑기(collect_mfds_backfill --only-missing) 전용. 여기 든 document_id 는 창 안이라도
# _to_item(품목별 허가정보 조회 포함) 전에 건너뛰고 known_count 로만 센다. 매일 수집은 비워 둔 채로 돈다.
KNOWN_DOCUMENT_IDS: frozenset[str] = frozenset()


def _source_row(raw: dict[str, Any]) -> dict[str, str]:
    return {"document_id": _document_id(raw), "stable_key": stable_key(raw),
            "date": _item_date(raw) or "", **{k: _text(raw, k) for k in SOURCE_ROW_FIELDS}}


def _set_last_health(
    *,
    collected: int,
    total_count: int,
    pages_seen: int,
    truncated: bool,
    page_warnings: list[str],
    cap: dict[str, Any] | None = None,
    window_count: int = 0,
    excluded_count: int = 0,
    duplicate_count: int = 0,
    raw_count: int = 0,
    known_count: int = 0,
) -> None:
    global LAST_HEALTH
    LAST_HEALTH = {
        **(cap or cap_health("식약처 회수", None, 0)),
        "collected": collected,
        "total_count": total_count,
        "pages_seen": pages_seen,
        "truncated": truncated,
        "page_warnings": list(page_warnings),
        "window_count": window_count,
        "excluded_count": excluded_count,
        "duplicate_count": duplicate_count,
        "raw_count": raw_count,
        "known_count": known_count,
    }


_parse_int = parse_int_safe
_text = text_field
_parse_api_date = parse_datago_date


def _item_date(raw: dict[str, Any]) -> str:
    return _parse_api_date(_text(raw, "RECALL_COMMAND_DATE")) or _parse_api_date(
        _text(raw, "RTRVL_CMMND_DT")
    )


def _extract_items(data: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int, int, str]:
    return datago_extract_items(data, default_page_size=PAGE_SIZE)


def _document_id(raw: dict[str, Any]) -> str:
    product = _text(raw, "PRDUCT")
    firm = _text(raw, "ENTRPS")
    recall_date = _text(raw, "RECALL_COMMAND_DATE") or _text(raw, "RTRVL_CMMND_DT")[:8]
    reason = _text(raw, "RTRVL_RESN")
    key = f"{product}|{firm}|{recall_date}|{reason}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    return f"recall-{digest}"


def stable_key(raw: dict[str, Any]) -> str:
    """회수 고시 한 행의 **수정돼도 안 변하는** 식별 키.

    `_document_id` 는 사유 문구(RTRVL_RESN)까지 해시해, 식약처가 사유를 고쳐 올리면 새 id 가 나오고
    옛 행이 고아로 남아 사이트 중복·건수 어긋남이 생겼다(2026-12 일일 대조 경보 반복). 이 키는 사유를
    빼고 품목기준코드·표준코드·사업자·회수명령일만 쓴다. 코드가 비면 품명·업체명으로 대신한다.
    원천 API 에는 일련번호 칸이 없다. 기존 행 id 는 건드리지 않는다 — 이 키는 기존 행을 **찾는**
    용도(`apply_stable_ids`)로만 쓰고, 신규 행의 document_id 는 종전 `_document_id` 그대로다.
    """
    recall_date = _text(raw, "RECALL_COMMAND_DATE") or _text(raw, "RTRVL_CMMND_DT")[:8]
    parts = [
        _text(raw, "ITEM_SEQ") or _text(raw, "PRDUCT"),
        _text(raw, "STD_CD"),
        _text(raw, "BIZRNO") or _text(raw, "ENTRPS"),
        recall_date,
    ]
    if not parts[0] or not parts[3]:
        return ""
    return "recallkey-" + hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


MAX_OLD_VERSION_CANDIDATES = 50


def apply_stable_ids(
    items: list[IntakeItem],
    existing: dict[str, str] | dict[str, list[str]],
    health: dict[str, Any] | None = None,
) -> list[IntakeItem]:
    """사유만 고쳐 다시 올린 고시는 **그 기존 행의 document_id 를 다시 쓴다** — 단, 확실할 때만.

    existing = {안정 키: 기존 document_id 목록(먼저 적재된 순)} (옛 형식 {키: id} 도 받는다).
    다시 쓰는 조건(셋 다): ① 오늘 항목의 document_id 가 DB 에 아직 없다 ② DB 에 같은 안정 키 행이 정확히 1개
    ③ 오늘 원천에도 그 안정 키 항목이 1개뿐. 기존 행은 삭제·수정하지 않는다.

    ★[2026-12-23] 그 밖에는 다시 쓰지 않는다:
      - 오늘 id 가 이미 DB 에 있으면 그 id 그대로 — 남의 행(같은 키의 옛 판)을 덮어쓰지 않는다. 같은 키의 다른
        DB 행은 '옛 판 후보'로 health 에만 남긴다(드림아이알지피: 새 판이 이미 있는데 옛 행이 새 사유로 덮였다).
      - 같은 안정 키가 원천에 여러 개면 서로 다른 고시다(같은 날 한 업체가 품목기준코드 하나로 여러 제품을 따로
        올린다 — 원천 957행 중 4묶음 9건). 합치지도 다시 쓰지도 않는다.
    같은 document_id 가 두 번 오면(원천이 같은 행을 두 번 준다) 하나로 합쳐 duplicate_count 에 더한다.
    """
    by_key: dict[str, list[str]] = {k: ([v] if isinstance(v, str) else list(v)) for k, v in existing.items()}
    present = {d for ids in by_key.values() for d in ids}
    key_of = {id(item): stable_key(item.raw_payload) for item in items}
    today_keys = Counter(k for k in key_of.values() if k)
    out: list[IntakeItem] = []
    seen_ids: set[str] = set()
    merged = held = 0
    for item in items:
        key = key_of[id(item)]
        known = by_key.get(key, []) if key else []
        if known and item.document_id not in present:
            if len(known) == 1 and today_keys[key] == 1:
                item.document_id = known[0]
            else:
                held += 1          # 모호하면 새 행으로 둔다(덮어쓰기보다 중복 한 줄이 안전 — 주간 점검이 잡는다)
        if item.document_id in seen_ids:
            merged += 1
            continue
        seen_ids.add(item.document_id)
        out.append(item)
    candidates: list[dict[str, Any]] = []
    for item in out:
        key = key_of[id(item)]
        olds = [d for d in by_key.get(key, []) if d not in seen_ids] if key else []
        if olds and item.document_id in present:
            candidates.append({"keep": item.document_id, "old": olds})
    if health is not None:
        if merged:
            health["collected"] = len(out)
            health["duplicate_count"] = int(health.get("duplicate_count") or 0) + merged
        health["stable_key_held"] = held
        health["old_version_candidates"] = candidates[:MAX_OLD_VERSION_CANDIDATES]
        health["old_version_candidate_count"] = len(candidates)
    if candidates:
        log("WARN", f"MFDS recall 옛 판 후보 {len(candidates)}건 — 같은 안정 키의 새 판이 이미 있어 옛 행은 그대로 둔다"
                    "(grm_findings_supersede_recall 미리보기로 확인)")
    return out


def _body(raw: dict[str, Any]) -> str:
    parts = [
        _text(raw, "RTRVL_RESN"),
        f"강제여부: {_text(raw, 'ENFRC_YN')}" if _text(raw, "ENFRC_YN") else "",
        f"회수명령일자: {_text(raw, 'RECALL_COMMAND_DATE')}" if _text(raw, "RECALL_COMMAND_DATE") else "",
        f"승인일자: {_text(raw, 'RTRVL_CMMND_DT')}" if _text(raw, "RTRVL_CMMND_DT") else "",
        f"품목기준코드: {_text(raw, 'ITEM_SEQ')}" if _text(raw, "ITEM_SEQ") else "",
        f"표준코드: {_text(raw, 'STD_CD')}" if _text(raw, "STD_CD") else "",
        f"사업자등록번호: {_text(raw, 'BIZRNO')}" if _text(raw, "BIZRNO") else "",
    ]
    return "\n".join(part for part in parts if part)


def _to_item(raw: dict[str, Any], api_query_url: str) -> IntakeItem | None:
    product = _text(raw, "PRDUCT")
    firm = _text(raw, "ENTRPS")
    reason = _text(raw, "RTRVL_RESN")
    date_iso = _item_date(raw)
    if not product or not date_iso:
        # 제외 장부: 규칙이 아니라 원천 행의 필수 필드 결측(품명·일자). 수정되면 다음 실행에 같은 키가
        # 정상 수집되고 note_included 가 장부에서 푼다. 규칙 버전은 고정값.
        _xl.record(source=SOURCE_MFDS, document_id=_document_id(raw), official_url=DATASET_URL,
                   title=product or firm, published_date=date_iso,
                   reason_code="missing_required_field", rule_version="static-1",
                   basis=_xl.BASIS_METADATA)
        return None

    headline = f"[회수·판매중지] {product}"
    if firm:
        headline = f"{headline} — {firm}"

    # P0 개선: 듀얼 링크 추적성 보강. data.go.kr 회수 API는 항목별 공식 URL이 없어
    # official_url은 데이터셋 페이지(L2)로 유지하되, 품목기준코드(ITEM_SEQ)가 있으면
    # nedrug 품목 상세 '후보(미검증)' URL을 raw에 남겨 Routine이 검증·인용할 수 있게 한다.
    # (검증 안 된 링크를 official_url로 단언하지 않는다 — 신뢰성 원칙)
    raw_payload: dict[str, Any] = {
        "api": "data.go.kr 15059114",
        "endpoint": RECALL_API_ENDPOINT,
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

    return IntakeItem(
        source=SOURCE_MFDS,
        document_id=_document_id(raw),
        date_iso=date_iso,
        headline=headline,
        official_url=DATASET_URL,
        type_or_class=TYPE_RECALL_QUALITY,
        firm=firm,
        body=_body(raw),
        api_query=api_query_url,
        qa_relevance="Likely",
        osd_relevance="N/A",
        source_type=SRC_TYPE_OFFICIAL_API,
        signal_tier="Tier 3",
        raw_payload=raw_payload,
        language=LANGUAGE_KO,
        region_jurisdiction=REGION_MFDS,
    )


def collect_mfds_recall(
    start: date,
    end: date,
    service_key: str,
) -> tuple[list[IntakeItem], str | None]:
    """Collect MFDS medicinal recall/sales-stop records.

    Returns (items, error_msg). A page-level failure is fatal only if no item was
    collected; otherwise the partial collection is returned with a warning log.
    """
    _set_last_health(collected=0, total_count=0, pages_seen=0, truncated=False,
                     page_warnings=[])
    LAST_SOURCE_ROWS.clear()
    if not service_key:
        return [], "DATA_GO_KR_SERVICE_KEY 환경변수 필요"

    items: list[IntakeItem] = []
    seen_ids: set[str] = set()
    pages_seen = 0
    window_count = excluded_count = duplicate_count = raw_count = known_count = 0
    known = KNOWN_DOCUMENT_IDS
    # 정렬 비의존(B2): data.go.kr recall 응답의 정렬 순서를 가정하지 않는다. 요청에 order
    # 미지정(admin 의 order:Y 와 달리 미검증)이므로 날짜 기반 조기중단을 쓰지 않고 datago_paginate
    # 의 totalCount/빈 페이지 종료에만 의존한다(page 1 의 과거 행으로 후속 페이지 최신 회수 누락 방지).
    paginator = datago_paginate(
        RECALL_API_ENDPOINT, service_key=service_key, extract=_extract_items,
        http_get=http_get_json, max_pages=MAX_PAGES, page_size=PAGE_SIZE)
    try:
        for raw_items, masked_url in paginator:
            pages_seen += 1
            raw_count += len(raw_items)
            for raw in raw_items:
                LAST_SOURCE_ROWS.append(_source_row(raw))
                date_iso = _item_date(raw)
                if not _within_window(date_iso, start, end):
                    continue
                window_count += 1
                if known and _document_id(raw) in known:
                    known_count += 1
                    continue
                item = _to_item(raw, masked_url)
                if item is None:
                    excluded_count += 1
                    continue
                if item.document_id in seen_ids:
                    duplicate_count += 1
                    continue
                seen_ids.add(item.document_id)
                items.append(item)
    except DatagoPageError as e:
        msg = f"MFDS recall API page={e.page_no} 실패: {e.cause}"
        if items:
            # 매일 라인 계약 유지(부분 수집을 치명적으로 보지 않는다). 다만 흔적은 남긴다.
            log("WARN", msg)
            _set_last_health(collected=len(items), total_count=paginator.total_count,
                             cap=paginator.health("식약처 회수"),
                             pages_seen=pages_seen, truncated=False, page_warnings=[msg],
                             window_count=window_count, excluded_count=excluded_count,
                             duplicate_count=duplicate_count, raw_count=raw_count,
                             known_count=known_count)
            return items, None
        _set_last_health(collected=0, total_count=paginator.total_count,
                         cap=paginator.health("식약처 회수"),
                         pages_seen=pages_seen, truncated=False, page_warnings=[msg],
                         window_count=window_count, excluded_count=excluded_count,
                         duplicate_count=duplicate_count, raw_count=raw_count,
                             known_count=known_count)
        return [], msg

    total_count = paginator.total_count
    # P2 개선: page cap 도달은 WARN-only로 묻지 않고 truncated 에러로 올려
    # collect_intake summary/error에 드러나게 한다(scheduled run이 green으로 끝나는 것 방지).
    truncated_msg: str | None = None
    if paginator.truncated:
        truncated_msg = (f"MFDS recall API max_pages={MAX_PAGES} 도달 — truncated "
                         f"(수집 {len(items)}건, totalCount={total_count}, 이후 항목 누락 가능)")
        log("WARN", truncated_msg)

    log(
        "INFO",
        "MFDS recall 수집 완료: "
        f"{len(items)}건 (totalCount={total_count})",
    )
    _set_last_health(collected=len(items), total_count=total_count,
                     cap=paginator.health("식약처 회수"),
                     pages_seen=pages_seen, truncated=bool(paginator.truncated),
                     page_warnings=[], window_count=window_count, excluded_count=excluded_count,
                     duplicate_count=duplicate_count, raw_count=raw_count,
                             known_count=known_count)
    return items, truncated_msg
