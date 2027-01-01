#!/usr/bin/env python3
"""
GRM API Intake Collector — v15.1 Phase 2

Federal Register API + OpenFDA Drug Enforcement API + RSS 피드 (EMA · MHRA · PIC/S · ECA)
+ FDA Warning Letters 를 호출해 지난 7일 (KST 기준) 항목을 수집하고,
Store the raw source records in Supabase raw_signals.

설계 원칙:
1. KST 기준 7일 윈도우 — 모든 날짜는 Asia/Seoul 로 계산
2. raw API 필드 보존 — Evidence A 조건 충족을 위해 원문 JSON 도 페이지 본문에 보관
3. graceful degradation — 한 소스 실패해도 다른 소스 계속 진행
4. 중복 제거 — source::document_id 키로 Run Date 내 중복 skip
5. QA relevance 1 차 휴리스틱만 부여, 최종 판정은 Routine 위임
6. Source Type 분류 — Official API / Official Regulatory Page / Official Regulator Blog
                      / Expert Secondary

환경 변수 (GitHub Secrets):
- OPENFDA_API_KEY    : OpenFDA 무료 API key (선택, 없으면 no-key 사용)

CLI 옵션:
- --dry-run : collect and summarize without writing
- --window-days N : 기본 7. 백필 테스트 시 변경
- --sources : 수집 소스 선택 (기본: all). 예: --sources fr recall ema mhra pics eca wl
"""

from __future__ import annotations

import argparse
import email.utils
import functools
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import unescape as _html_unescape
from html.parser import HTMLParser
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

import requests

import ema_document
import grm_queue
import intake_exclusion as _xl
from grm_http_policy import (
    FDA_WL_BODY_FETCH_ATTEMPTS as WL_BODY_FETCH_ATTEMPTS,
    FDA_WL_BODY_RETRY_BACKOFF_SECONDS as WL_BODY_RETRY_BACKOFF_SECONDS,
    FDA_WL_BODY_RETRYABLE_STATUS as _WL_RETRYABLE_STATUS,
)
from wl_body_text import WlBody, main_body
from grm_common import (
    cap_health, parse_int_safe,
    FDA_BOT_BLOCK,
    FdaBotBlockError,
    fda_checked_request,
    HTTPClientError,
    KR_EGRESS_PROXY_REACHABLE,
    KR_EGRESS_PROXY_UNREACHABLE,
    env_flag,
    http_get_json,
    http_get_xml,
    log,
    kr_proxy_circuit_trip,
    probe_kr_egress_proxy,
    kr_relay_config,
    retry_after_seconds,
)
from findings_store import (
    DEFAULT_FINDINGS_SQLITE_PATH,
    append_intake_item_to_sqlite,
    append_intake_item_with_findings_to_sqlite,
    raw_signal_from_intake_item,
)
from findings_supabase_append import (
    append_intake_item_to_supabase,
    append_intake_item_with_findings_to_supabase,
    existing_raw_signal_ids,
)
# K2: 결정론 카드 골격 조립기 (같은 폴더 평면 모듈)
from card_scaffold import (
    assemble_web_brief,
    build_card_scaffold,
    compute_render_plan,
    merge_recall_cards,
)

# ── [리팩토링 배치3 Phase1] health 판정 층을 grm_health 로 분리(verbatim 이동). 아래 재수출로
#    기존 참조 경로(collect_intake._evaluate_health 등)를 전부 보존한다(하위호환·테스트 무수정). ──
from grm_health import (
    HealthCheckResult,
    HealthFinding,
    _GLOBAL_PUBLIC_SOURCE_CODES,
    _MFDS_FEATURE_SOURCE_CODES,
    _MFDS_PUBLIC_ENDPOINT_SOURCE_CODES,
    _PUBLIC_ENDPOINT_403_SOURCE_CODES,
    _TRANSIENT_ELIGIBLE_SOURCE_CODES,
    _TRANSIENT_ERROR_MARKERS,
    _evaluate_health,
    _is_transient_source_error,
    _source_health_rows,
    _write_health_json,
    _write_health_summary,
    source_enabled_map,
)

# ── [리팩토링 배치3 Phase2] 분류 판정 순수함수 층을 grm_taxonomy 로 분리(verbatim 이동).
#    재수출로 기존 참조 경로(collect_intake.compute_modality 등) 전부 보존. compute_signal_tier
#    는 SOURCE_* 의존으로 잔류하며 여기 재수출된 _kw_match/_kw_any 를 사용한다. ──
from grm_taxonomy import (
    FDA_WL_DRUG_ONLY_KEYWORDS,
    FDA_WL_LOW_VALUE_KEYWORDS,
    FDA_WL_OFFICE_CONTEXTUAL,
    FDA_WL_OFFICE_EXCLUDE,
    FDA_WL_OFFICE_KEEP,
    MODALITY_BIOLOGIC,
    MODALITY_BIOLOGIC_BRANDS,
    MODALITY_BIOLOGIC_TERMS,
    MODALITY_CHEMICAL,
    MODALITY_CHEMICAL_EXPLICIT_TERMS,
    MODALITY_DRUG_PRODUCT_TERMS,
    MODALITY_KOREAN_FORM_TERMS,
    MODALITY_KOREAN_ORAL_FORM_TERMS,
    MODALITY_ORAL_SOLID_TERMS,
    MODALITY_OTHER,
    MODALITY_OUT_OF_SCOPE_FACILITY_TERMS,
    MODALITY_PRODUCT_NAME_KEYS,
    MODALITY_UNKNOWN,
    MODALITY_VET_EXCLUDE_TERMS,
    OSD_SOLID_TERMS,
    QA_CATEGORY_KEYWORDS,
    QA_DEVICE_DRUG_GUARD,
    QA_DEVICE_EXCLUDE_TERMS,
    QA_EXCLUDE_KEYWORDS,
    QA_HARD_EXCLUDE_TERMS,
    QA_LIKELY_BOOST,
    QA_MIN_MATCH,
    _KOREAN_FORM_SUFFIX_RE,
    _KOREAN_ORAL_FORM_SUFFIX_RE,
    _as_lower_set,
    _fda_wl_office_gate,
    _is_low_value_fda_warning_letter,
    _kw_any,
    _kw_match,
    _phrase_any,
    compute_modality,
    compute_osd_relevance,
    compute_document_relevance,
    agency_quality_title,
    fr_quality_title,
    compute_relevance,
    is_korean_non_pharma_domain,
    is_veterinary_domain,
)

# ── [배치5] Phase0 공용 relocate(SOURCE_*·truncate·chunk_text·_env_int·chunk상수) — grm_common 재수출(하위호환·테스트·위성 무수정) ──
from grm_common import (
    INTAKE_SOURCE_SPECS,
    NOTION_RICH_TEXT_CHUNK,
    SOURCE_BRAVE,
    SOURCE_ECA,
    SOURCE_EMA,
    SOURCE_EPR,
    SOURCE_EU_GMP_NCR,
    SOURCE_FDA_483,
    SOURCE_FDA_WL,
    SOURCE_FR,
    SOURCE_HANDOFF,
    SOURCE_HC,
    SOURCE_ICH,
    SOURCE_ISPE,
    SOURCE_MFDS,
    SOURCE_MHRA,
    SOURCE_MHRA_GMP_NCR,
    SOURCE_PICS,
    SOURCE_RAPS,
    SOURCE_RECALL,
    SOURCE_WHO,
    _env_int,
    canonical_url_key,
    chunk_text,
    truncate,
)
# ── [배치5] Phase2 handoff/web emit 층 분리 — grm_handoff 재수출(하위호환·테스트·위성 무수정) ──
from grm_handoff import (
    COVERAGE_SOURCE_LABELS,
    HANDOFF_SCHEMA_VERSION,
    HANDOFF_SCHEMA_VERSION_V2,
    TYPE_ROUTINE_HANDOFF,
    _COVERAGE_KNOWN_SOURCES,
    _DEFAULT_HANDOFF_WINDOW_DAYS,
    _HANDOFF_V2_ROW_KEEP,
    _KO_WEEKDAYS_FULL,
    _dedupe_latest_rows,
    _enable_handoff_idempotency_v2,
    _enable_handoff_v2,
    _enable_web_brief_emit,
    _plain_text,
    _prop_date,
    _prop_rich_text,
    _prop_select,
    _prop_title,
    _prop_url,
    build_coverage_collected,
    build_inmemory_raw,
    build_routine_handoff_payload,
    build_routine_handoff_payload_v2,
    build_web_brief_payload_v2,
    coverage_source_counts,
    emit_web_brief_file,
    unconsumed_publish_handoffs,
    resolve_handoff_window_days,
    resolve_web_brief_dir,
    web_brief_filename,
    weekday_kst,
)


# ─────────────────────────────────────────────────────────────────────────────
# 상수
# ─────────────────────────────────────────────────────────────────────────────

KST = ZoneInfo("Asia/Seoul")

FR_API_BASE = "https://www.federalregister.gov/api/v1/documents.json"
OPENFDA_API_BASE = "https://api.fda.gov/drug/enforcement.json"

# FDA Recalls/Enforcement L2 (OpenFDA 는 항목별 사용자 친화 URL 이 없음)
FDA_RECALLS_L2 = "https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts"

# Notion 속성 이름 (스키마 가이드와 1:1 대응 — 변경 시 양쪽 모두 수정)
PROP_SELF_CHECK = "Self-Check Required"  # retained in Notion, no longer written by collectors

# Phase 2a 신규 Notion 필드

# v15.1 Phase 2 — RSS / HTML 소스
# PL-10b/B1 근본해결: row 가 어느 handoff 에 포함됐는지 결정론적 표시(rich_text).
# 값 = handoff_id("routine-handoff::YYYY-MM-DD") — page id 가 아니라 handoff_id 를 쓰는
# 이유: ① 같은 날 재-emit 시 page 탐색 없이 자격 판정 가능 ② 사람이 읽을 수 있음
# ③ handoff page 재생성(삭제 후 upsert)에도 참조가 살아남음. Notion 속성은 사람이
# 사전 생성(ENABLE_HANDOFF_IDEMPOTENCY_V2 preflight 가 부재 시 v1 폴백).

# ── Phase 2a: Search / Scrape 소스 ──────────────────────────────────────────

# Source Type 분류 값 (Notion Select 옵션과 1:1 대응)
SRC_TYPE_OFFICIAL_API     = "Official API"              # FR, OpenFDA Recall, EMA RSS
SRC_TYPE_OFFICIAL_PAGE    = "Official Regulatory Page"  # PIC/S, FDA WL
SRC_TYPE_OFFICIAL_BLOG    = "Official Regulator Blog"   # MHRA Inspectorate
SRC_TYPE_EXPERT_SECONDARY = "Expert Secondary"          # ECA Academy
SRC_TYPE_SEARCH_RESULT    = "Search Result"             # Phase 2a: Brave Search
SRC_TYPE_OFFICIAL_SCRAPE  = "Official Page Scrape"      # Phase 2a: scrape 수집

# 소스별 Source Type 매핑
SOURCE_TYPE_MAP: dict[str, str] = {
    # 기존 7개
    SOURCE_FR:      SRC_TYPE_OFFICIAL_API,
    SOURCE_RECALL:  SRC_TYPE_OFFICIAL_API,
    SOURCE_EMA:     SRC_TYPE_OFFICIAL_API,
    SOURCE_MHRA:    SRC_TYPE_OFFICIAL_BLOG,
    SOURCE_PICS:    SRC_TYPE_OFFICIAL_PAGE,
    SOURCE_ECA:     SRC_TYPE_EXPERT_SECONDARY,
    SOURCE_FDA_WL:  SRC_TYPE_OFFICIAL_PAGE,
    SOURCE_MFDS:    SRC_TYPE_OFFICIAL_PAGE,
    SOURCE_ICH:     SRC_TYPE_OFFICIAL_PAGE,
    SOURCE_WHO:     SRC_TYPE_OFFICIAL_PAGE,
    SOURCE_HC:      SRC_TYPE_OFFICIAL_API,
    SOURCE_FDA_483: SRC_TYPE_OFFICIAL_PAGE,
    SOURCE_HANDOFF: SRC_TYPE_OFFICIAL_PAGE,
    # Phase 2a 신규
    SOURCE_BRAVE:   SRC_TYPE_SEARCH_RESULT,
    SOURCE_RAPS:    SRC_TYPE_EXPERT_SECONDARY,
    SOURCE_EPR:     SRC_TYPE_EXPERT_SECONDARY,
    # [전문지 브리핑 소스확장 2026-07-13] ISPE iSpeak 블로그 — ECA 와 동일 분류
    SOURCE_ISPE:    SRC_TYPE_EXPERT_SECONDARY,
    # [EU GMP NCR 2026-07-23] EudraGMDP 공식 규제 DB — FDA WL/PIC/S 와 동일 분류
    SOURCE_EU_GMP_NCR: SRC_TYPE_OFFICIAL_PAGE,
    # [MHRA GMP NCR 2026-07-23] MHRA GMDP 등록부 공식 규제 DB — EU NCR 과 동일 분류
    SOURCE_MHRA_GMP_NCR: SRC_TYPE_OFFICIAL_PAGE,
}

# RSS / HTML 엔드포인트 (v15.1 추가)
EMA_RSS_FEEDS: dict[str, str] = {
    # 올바른 EMA RSS URL 형식: https://www.ema.europa.eu/en/{feed}.xml
    # (https://www.ema.europa.eu/en/news-events/rss-feeds 에서 확인)
    "scientific-guidelines":  "https://www.ema.europa.eu/en/scientific-guidelines.xml",
    "inspections":            "https://www.ema.europa.eu/en/inspections.xml",
    "news":                   "https://www.ema.europa.eu/en/news.xml",
    "regulatory-guidelines":  "https://www.ema.europa.eu/en/regulatory-and-procedural-guideline.xml",
}
MHRA_RSS_URL = "https://mhrainspectorate.blog.gov.uk/feed/"   # Atom 형식
# [MHRA 회수 커버리지 수리 2026-07-12] gov.uk 의약품/의료기기 경보 finder 의 Atom 피드.
# Class 2/3/4 Medicines Recall·Medicines Defect 와 Device 경보(FSN)가 섞여 있어 category
# term 으로 의약품 회수/결함만 채택한다(_is_mhra_medicines_alert).
MHRA_ALERT_RSS_URL = "https://www.gov.uk/drug-device-alerts.atom"
PICS_RSS_URL = "https://picscheme.org/rss/general_en.rss"
ECA_RSS_URL  = "https://app.gxp-services.net/eca_newsfeed.xml"
# [수집 완전성 2026-12-22] ECA 사이트 뉴스 전체 목록(사이트 검색 화면이 쓰는 JSON). RSS 는 최근
# 10건뿐이고 사이트 기사 일부를 아예 싣지 않는다(11-24~12-22 대조에서 RSS 에 한 번도 없던 기사 확인).
# 그래서 RSS 를 이 목록으로 보충한다 — `collect_eca_rss`·`source_reconcile.fetch_eca` 가 같은 함수를 쓴다.
ECA_SITE_NEWS_URL = "https://www.gmp-compliance.org/files/ajax/ajax-all-news.php"
ECA_SITE_BASE = "https://www.gmp-compliance.org/"
# [전문지 브리핑 소스확장 2026-07-13] ISPE iSpeak 블로그(Drupal RSS 2.0). excerpt cap/delay/
# max-chars 는 별도 상수를 만들지 않고 ECA_ARTICLE_EXCERPT_* 를 그대로 재사용(값 동일 정책).
ISPE_RSS_URL = "https://ispe.org/pharmaceutical-engineering/ispeak-blogs/rss.xml"
FDA_WL_URL   = (
    "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations"
    "/compliance-actions-and-activities/warning-letters"
)
FDA_WL_SEARCH_API = (
    "https://api.fda.gov/other/warning_letters.json"   # 미공개 엔드포인트 — 폴백용
)

# WHY-1 #2: FDA Warning Letter 본문 위반 excerpt (flag 게이트 ENABLE_WL_BODY, 기본 off).
# 목록 메타(subject)만 잡던 것을 편지 본문의 위반 서술 구간까지 추출해 카드 "왜"를 살린다.
# in-window WL 은 부서 게이트 후 소수(주 한 줌) → fetch 부담 낮음. 실패는 graceful(키 미기록).
WL_BODY_MAX_CHARS = 1500   # 표시용 파생 발췌(카드 '왜'). 전문은 wl_body_full 에 저장
WL_BODY_FETCH_TIMEOUT = 20
# [WL 심층분석 fan-out 2026-07-01] 본문 전문(全文) 확보 (flag 게이트 ENABLE_WL_BODY_FULL,
# 기본 off). 기존 WL_BODY_MAX_CHARS(1500자) excerpt 는 카드 "왜"용 짧은 발췌를 그대로 유지하고,
# 이 상수는 카드 1건에 대한 별도 fan-out 심층분석(조항별 위반·구제조치·행정리스크 5섹션,
# docs/prompts/GRM_Prompt_DeepWL_v1.md)의 입력 컨텍스트용 전문을 담는다. 수집(Python·GitHub
# Actions) 단계 비용은 HTTP GET 1회뿐이라 상한을 넉넉히 잡아도 부담이 없다(LLM 비용은 fan-out
# 단계에서 카드별로 격리 — collect_intake 는 저장만 한다). 실패는 graceful(키 미기록).
# [2026-11-10] 상한 제거 — 저장 단계에선 절단하지 않는다(wl_body_full 은 전문).
# [상한 상향 2026-07-20, 폐기] 20000 → 30000. 실측(2026-07-20 WL 2건) 앵커~편지끝 21.4k·24.1k 로
# 종전 상한이 **회신 기한·시정요구 문단(편지 뒷부분)을 잘라내고 있었다** — fan-out 의
# `required_remediation.deadline` 이 근거를 잃는 자리다. 비용은 여전히 HTTP GET 1회.

# [전문지 브리핑 v2 2026-07-13] ECA 기사(gmp-compliance.org) 본문 흡수 — Routine summary 가
# 실기사 본문을 근거로 작성되도록 prose_input 을 풍부화(flag 게이트 ENABLE_ECA_ARTICLE_EXCERPT,
# 기본 off). off 면 collect_eca_rss 는 기존과 완전 동일(호출 자체가 없음 → 골든 바이트 불변).
# on 이어도 403/timeout 은 조용히 skip(WARN 로그 1줄, 카드는 기존 메타 그대로) — Routine 환경
# 403 이력이 있어 runner 에서도 막힐 가능성을 대비한 graceful 필수 요구.
ECA_ARTICLE_EXCERPT_MAX_CHARS = 1200
ECA_ARTICLE_EXCERPT_FETCH_TIMEOUT = 15
ECA_ARTICLE_EXCERPT_DELAY_SECONDS = 1.0
ECA_ARTICLE_EXCERPT_CAP = 10          # 실행당 fetch 상한(ECA 는 주 소수 항목 — 비용 낮음)

# 표지/머리말 보일러플레이트를 건너뛰고 위반 서술부터 자르기 위한 영문 앵커. 대소문자 무시(re.I).
# 2-tier 선별(2026-06-18): 위반 서술을 직접 가리키는 1차 앵커가 본문에 있으면 그 가장 이른
# 위치를 쓰고, 없을 때만 일반 머리말 폴백 앵커로 내려간다. (종전엔 전 앵커 통합 최이른 위치라
# "this warning letter/violations/cgmp/adulterated" 같은 일반어가 요약 머리말에서 먼저 걸려
# excerpt 앞부분이 보일러플레이트로 시작하던 문제 교정 — CGMP/기록검토/Telehealth 본문 모두.)
_WL_BODY_ANCHORS_PRIMARY = (
    r"during\s+(?:our|an|the)\s+inspection",
    r"(?:significant|specific)\s+violations\s+were\s+observed\s+including",
    r"observed\s+(?:specific\s+)?violations\s+including",
    r"we\s+(?:found|observed)\s+that",
    r"fda\s+observed\s+that",
    r"fda\s+review\s+violations",
    r"specifically,",
)
_WL_BODY_ANCHORS_WEAK = (r"specifically,",)   # 1차 앵커 중 위치가 서한 어디든 될 수 있는 것 — 단독이면 폴백이 앞설 때 양보
_WL_BODY_ANCHORS_FALLBACK = (
    r"this\s+warning\s+letter",
    r"\bviolations?\b",
    r"current\s+good\s+manufacturing\s+practice",
    r"\bcgmp\b",
    r"\badulterated\b",
)
# 하위호환: 통합 앵커 집합도 노출(외부 참조 안전망). 추출 선별은 PRIMARY→FALLBACK 순.
_WL_BODY_ANCHORS = _WL_BODY_ANCHORS_PRIMARY + _WL_BODY_ANCHORS_FALLBACK

# [리드인 건너뛰기 2026-07-20] 1차 앵커가 잡는 첫 문장이 정작 **내용이 없는 도입구**인 경우가
# 있다: "During our inspection, our investigators observed specific violations including, but not
# limited to, the following." — "아래와 같다"까지만 말하고 실제 위반은 그 뒤 번호 항목부터다.
# 이 한 문장이 excerpt 앞을 차지하면 하류(card_scaffold.prose_input)의 300자 문장경계 절단이
# **그 도입구 하나만 남기고 실제 위반을 통째로 버린다**(2026-07-20 실측 118자 — 이 때문에 LLM 이
# "세부 위반내용은 원문에 명시되지 않았다"는 거짓 요약을 썼다). 그래서 도입구가 확인되면 그
# **뒤**에서 자른다. 안전규약: 뒤에 실질 본문이 남을 때만 이동한다(아래 _WL_LEADIN_MIN_TAIL).
_WL_LEADIN_RE = re.compile(
    r"violations?\s+(?:were\s+observed\s+)?including,?\s+but\s+not\s+limited\s+to,?"
    r"\s+the\s+following\s*[.:]\s*", re.I)
_WL_LEADIN_MAX_OFFSET = 400   # 도입구는 앵커 직후에 온다 — 그보다 멀면 다른 문장이므로 무시
_WL_LEADIN_MIN_TAIL = 200     # 건너뛴 뒤 남는 본문이 이보다 짧으면 이동하지 않는다(정보 손실 금지)

# Signal Tier 자동 분류 키워드 (lowercase, 단어 경계 매칭 — _kw_match 사용)
# Tier 3 = 최고 신호 (CGMP 강제조치 · nitrosamine · 핵심 ICH), Tier 2 = 일반 GMP/품질 신호
SIGNAL_TIER3_KEYWORDS = [
    "cgmp", "current good manufacturing practice",
    "warning letter", "consent decree", "import alert",
    "annex 1", "ich q12", "ich q13",
    "nitrosamine", "ndma", "ndea", "n-nitroso",
    # 무균·바이오 고신호 (제품군 확장)
    "sterility failure", "non-sterility", "lack of sterility assurance",
    "viral contamination",
]
SIGNAL_TIER2_KEYWORDS = [
    "gmp", "manufacturing practice", "data integrity", "alcoa",
    "process validation", "cleaning validation", "dissolution",
    "out of specification", "oos", "stability", "capa", "deviation",
    "sterile", "aseptic", "supplier qualification", "recall", "class ii",
    # 무균·바이오 GMP/품질 신호 (제품군 확장)
    "media fill", "container closure integrity", "ccit", "biosimilar",
    "comparability", "immunogenicity", "lyophilized", "bioburden",
    "cold chain", "visible particulate",
    # ── [Tier 1 사각지대 회수 2026-08-03] ──────────────────────────────────────
    # Tier 1 전수 실측(450건)에서 확정된 미스는 **두 어휘 목록이 똑같이 비어 있던 영역**
    # 에서 나왔다 — `QA_CATEGORY_KEYWORDS` 에도 없어서 qa_relevance 가 전부 "Pending" 이었다
    # (확정 미스 26제목의 카테고리 매칭 = 0). 그래서 "두 목록의 분기를 메운다"는 접근으로는
    # 한 건도 회수되지 않는다. 아래는 실측으로 회수가 확인된 어휘만 담는다.
    #
    # ★`warning letter(s)` 를 여기 넣는 이유 — 종전엔 TIER3(2개 매칭 요구)과
    #   QA_LIKELY_BOOST(이미 매칭 있을 때만 가산)에만 있어, **"WL 해설" 하나가 유일한 신호인
    #   제목은 구조적으로 Tier 1 확정**이었다. 복수형도 함께 넣는다 — `_kw_match` 는
    #   `\bwarning letter\b` 라 "Warning Letters" 를 **못 잡는다**(실측 0).
    "warning letter", "warning letters",
    # 약전·공정서 — 규격 개정은 QA 직접 영향인데 어느 목록에도 없었다.
    "ph. eur", "pharmacopoeia", "edqm",
    # 실사 대응·데이터 신뢰성
    "gxp", "audit trail", "refusal to provide access", "quality unit",
    # 시험·검사
    "visual inspection", "method validation",
    # 오염관리·청정실
    "contamination control", "iso 14644",
    # 의약품 결함 공지(MHRA Class 1~4) — `recall` 로는 안 잡힌다.
    "defect notification", "medicines defect",
]

# 번호가 붙는 표제는 문자열 목록으로 감당이 안 된다 — `\bannex 1\b` 는 "Annex 15"·"Annex 19"
# 를 못 잡고(뒤가 \w), `ich q10` 은 "ICH Q8/Q9/Q10"(구분자 `/`)을 못 잡는다. 둘 다 실측 0 이었다.
# 그래서 **번호 패턴만 정규식으로 분리**한다(어휘 목록의 성격은 그대로 두고 층을 하나 더 얹는다).
# ⚠️ `annex\s+\d+` 는 제약 밖에서도 쓰인다(예: ICAO Annex 15 = 항공정보업무). 그래서 이 패턴은
#    **제약 도메인이 확정된 소스에서만** 적용한다(`_TIER2_PATTERN_SOURCES`).
SIGNAL_TIER2_PATTERNS = (
    re.compile(r"\bannex\s+\d+"),
    re.compile(r"\bich\s*q\s*\d+"),
)

# 위 정규식 층을 적용할 소스 — 제약 전문 소스로 한정(범용 검색·연방관보 제외).
_TIER2_PATTERN_SOURCES = frozenset({
    SOURCE_ECA, SOURCE_EMA, SOURCE_PICS, SOURCE_ISPE, SOURCE_MHRA, SOURCE_WHO,
})

# 무균·바이오 '치명적' 단일 신호 — 1개만 출현해도 Tier 3 floor 적용 (제품군 확장)
# (SIGNAL_TIER3_KEYWORDS 는 2개 매칭을 요구하므로, 단독 출현 시 누락되는 문제 보완)
STERILE_BIO_TIER3_FLOOR = [
    "sterility failure", "non-sterility", "lack of sterility assurance",
    "viral contamination", "media fill failure",
]

# OSD (경구 고형제) Relevance 분류 기준 (v15.1 추가)
OSD_ROUTES = {"oral"}
OSD_FORMS = {
    "tablet", "capsule", "extended-release tablet", "er tablet",
    "delayed-release tablet", "chewable tablet", "orally disintegrating tablet",
    "powder for oral solution", "oral solution", "oral suspension",
}

# ── 제품군(Modality) 분류 (제품군 확장) ───────────────────────────────────────
# 원료(active) 성격을 기준으로 한 '큰 틀' 제품군 태그. 특정 제품이 아닌 클래스 단위.
#   Chemical  = 화학합성(케미컬)의약품   Biologic = 생물의약품   Other = 기타·판별 곤란
# OSD Relevance(경구 고형제 전용)를 제품군 단위로 일반화한 것. 발행 섹션 그룹핑에 사용.
# Notion 의 'Modality' select 속성에 기록(ENABLE_MODALITY_TAG=true 일 때).

FR_PER_PAGE = 100  # API 최대치
# [2026-12-24] FR API 는 fields[] 를 안 주면 기본 칸 10개만 준다 — 의견 마감일(comments_close_on)이 거기 없어
# 저장된 연방관보 460건 전부 마감일이 비었다(원문에 날짜가 있는 것 183건). 기본 칸은 그대로 두고 더해서 요청한다.
FR_FIELDS = (
    "abstract", "agencies", "document_number", "excerpts", "html_url", "pdf_url",
    "public_inspection_pdf_url", "publication_date", "title", "type",
    "comments_close_on",
    # [2026-12-28] 시행일 — 기본 칸에 없어 저장된 연방관보 462건 전부 비어 있었다(effective_on 0/462).
    # effective_on 은 API 가 준 날짜 그대로, dates 는 원문 DATES 단락 문장 그대로 raw 에 남긴다(해석·추정 없음).
    "effective_on", "dates",
)
OPENFDA_LIMIT = 100  # no-key 한도, key 있어도 안전치
OPENFDA_MAX_TOTAL = 200  # 안전 상한 (의약품 리콜 주간 통상 < 50)


# ─────────────────────────────────────────────────────────────────────────────
# 데이터 클래스
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class IntakeItem:
    source: str  # SOURCE_FR | SOURCE_RECALL | SOURCE_EMA | SOURCE_MHRA | SOURCE_PICS | SOURCE_ECA | SOURCE_FDA_WL
    document_id: str
    date_iso: str  # YYYY-MM-DD
    headline: str
    official_url: str
    type_or_class: str = ""
    firm: str = ""
    body: str = ""
    distribution: str = ""
    comments_close_iso: str = ""
    api_query: str = ""
    qa_relevance: str = "Pending"
    osd_relevance: str = "N/A"   # "Direct" | "Indirect" | "N/A" — Recall 전용, 기타 N/A
    source_type: str = SRC_TYPE_OFFICIAL_API  # Source Type 분류 (v15.1)
    signal_tier: str = "Tier 1"  # "Tier 1" | "Tier 2" | "Tier 3" — compute_signal_tier 자동 분류
    raw_payload: dict[str, Any] = field(default_factory=dict)
    # ── Phase 2a 신규 필드 ────────────────────────────────────────────────────
    # 모두 default="" — 기존 FR/Recall 등 코드는 건드리지 않아도 됨
    source_url: str = ""           # 실제 수집/발견 페이지 URL (Search/Scrape 전용)
    raw_excerpt: str = ""          # ≤200자 snippet/excerpt
    search_query: str = ""         # Brave Search 실행 쿼리 (Search 전용)
    evidence_candidate: str = ""   # "A"/"B"/"C"/"D" — 수집기 후보, Routine 최종 판정
    language: str = ""             # KO / EN 등. MFDS Phase 2b부터 사용
    region_jurisdiction: str = ""  # 예: Korea (MFDS)
    site_country: str = ""          # 제조소 소재국. Region/Jurisdiction은 관할기관으로 유지.


@dataclass
class CollectionStats:
    # ── Phase 1 (Official API) ───────────────────────────────────────────────
    fr_fetched: int = 0
    fr_inserted: int = 0
    fr_skipped_dup: int = 0
    fr_insert_failed: int = 0       # Notion 삽입 최종 실패 건수
    fr_truncated: bool = False      # FR pagination 안전 상한 초과 여부
    fr_error: bool = False
    fr_error_msg: str = ""
    recall_fetched: int = 0
    recall_inserted: int = 0
    recall_skipped_dup: int = 0
    recall_insert_failed: int = 0   # Notion 삽입 최종 실패 건수
    recall_truncated: bool = False  # OPENFDA_MAX_TOTAL 상한 초과 여부 (v15.1)
    recall_error: bool = False
    recall_error_msg: str = ""
    # ── Phase 2 (RSS / HTML) ────────────────────────────────────────────────
    ema_fetched: int = 0
    ema_inserted: int = 0
    ema_skipped_dup: int = 0
    ema_insert_failed: int = 0
    ema_error: bool = False
    ema_error_msg: str = ""
    mhra_fetched: int = 0
    mhra_inserted: int = 0
    mhra_skipped_dup: int = 0
    mhra_insert_failed: int = 0
    mhra_error: bool = False
    mhra_error_msg: str = ""
    # [MHRA 회수 커버리지 수리 2026-07-12] 의약품 회수(Class 2/3/4)는 인스펙터 블로그가
    # 아니라 gov.uk/drug-device-alerts 채널(별도 Atom 피드)에 게시된다 — 감사 결과 이 채널을
    # 전혀 안 봐서 회수를 통째로 놓치고 있었다. item.source 는 기존 "MHRA Inspectorate" 를
    # 재사용(신규 Notion Source 옵션·coverage 라벨 추가 불요)하되, 수집 통계는 별도 prefix.
    mhra_alert_fetched: int = 0
    mhra_alert_inserted: int = 0
    mhra_alert_skipped_dup: int = 0
    mhra_alert_insert_failed: int = 0
    mhra_alert_error: bool = False
    mhra_alert_error_msg: str = ""
    pics_fetched: int = 0
    pics_inserted: int = 0
    pics_skipped_dup: int = 0
    pics_insert_failed: int = 0
    pics_error: bool = False
    pics_error_msg: str = ""
    eca_fetched: int = 0
    eca_inserted: int = 0
    eca_skipped_dup: int = 0
    eca_insert_failed: int = 0
    eca_error: bool = False
    eca_error_msg: str = ""
    wl_fetched: int = 0
    wl_inserted: int = 0
    wl_skipped_dup: int = 0
    wl_insert_failed: int = 0
    wl_error: bool = False
    wl_error_msg: str = ""
    # WHY-1 #2 P1: WL 본문 excerpt 관측 — 실패는 graceful(메타 카드 유지)이라 error 가
    # 아니며, _evaluate_health 가 warning 으로만 표면화한다(flag off 면 0 → 무발생).
    wl_body_attempted: int = 0
    wl_body_failed: int = 0
    # [WL 전문 결손 표면화 2026-10-27] 전문(심층분석 입력) 실패는 종전 어디에도 집계되지
    # 않았다 — excerpt 와 같은 warning-only 관측.
    wl_body_full_attempted: int = 0
    wl_body_full_failed: int = 0
    # [WL 위반항목 빈칸 2026-11-23] 본문은 있는데 위반항목이 빈 편지 — 사유별 수. `unsupported_format`
    # 은 새 형식 신호, '사유 없음'(unmarked)은 build_wl_item 을 거치지 않은 경로 신호.
    wl_violations_filled: int = 0
    wl_violations_unsupported: int = 0
    wl_violations_unmarked: int = 0
    wl_violations_unsupported_docs: list[str] = field(default_factory=list)
    wl_violations_out_of_scope: dict[str, int] = field(default_factory=dict)
    # [WL 목록 절단 2026-10-27] 목록을 어느 경로로 읽었는가 · 정적 HTML 폴백이 창을 다 못
    # 덮었을 가능성(절단 의심). 정적 페이지는 최신 10행만 준다.
    wl_listing_backbone: str = ""
    wl_listing_truncated: bool = False
    wl_listing_detail: str = ""
    # ── Phase 2a: Search ────────────────────────────────────────────────────
    search_fetched: int = 0
    search_inserted: int = 0
    search_skipped_dup: int = 0
    search_insert_failed: int = 0
    search_error: bool = False
    search_error_msg: str = ""
    # ── Phase 2b: MFDS ─────────────────────────────────────────────────────
    mfds_fetched: int = 0
    mfds_inserted: int = 0
    mfds_skipped_dup: int = 0
    mfds_insert_failed: int = 0
    mfds_error: bool = False
    mfds_error_msg: str = ""
    mfds_law_fetched: int = 0
    mfds_law_inserted: int = 0
    mfds_law_skipped_dup: int = 0
    mfds_law_insert_failed: int = 0
    mfds_law_error: bool = False
    mfds_law_error_msg: str = ""
    # ── Phase 2c: MFDS Recall / Self-Check ────────────────────────────────
    mfds_recall_fetched: int = 0
    mfds_recall_inserted: int = 0
    mfds_recall_skipped_dup: int = 0
    mfds_recall_insert_failed: int = 0
    mfds_recall_error: bool = False
    mfds_recall_error_msg: str = ""
    mfds_admin_fetched: int = 0
    mfds_admin_inserted: int = 0
    mfds_admin_skipped_dup: int = 0
    mfds_admin_insert_failed: int = 0
    mfds_admin_error: bool = False
    mfds_admin_error_msg: str = ""
    mfds_admin_total_count_warning: str = ""
    mfds_admin_item_code_warning: str = ""
    mfds_reconcile_health: dict[str, dict[str, Any]] = field(default_factory=dict)
    mfds_gmp_cert_fetched: int = 0
    mfds_gmp_cert_inserted: int = 0
    mfds_gmp_cert_skipped_dup: int = 0
    mfds_gmp_cert_insert_failed: int = 0
    mfds_gmp_cert_error: bool = False
    mfds_gmp_cert_error_msg: str = ""
    mfds_safety_letter_fetched: int = 0
    mfds_safety_letter_inserted: int = 0
    mfds_safety_letter_skipped_dup: int = 0
    mfds_safety_letter_insert_failed: int = 0
    mfds_safety_letter_error: bool = False
    mfds_safety_letter_error_msg: str = ""
    mfds_gmp_inspection_fetched: int = 0
    mfds_gmp_inspection_inserted: int = 0
    mfds_gmp_inspection_skipped_dup: int = 0
    mfds_gmp_inspection_insert_failed: int = 0
    mfds_gmp_inspection_error: bool = False
    mfds_gmp_inspection_error_msg: str = ""
    mfds_gmp_inspection_parse_status: dict[str, int] = field(default_factory=dict)
    mfds_gmp_inspection_deficiency: dict[str, int] = field(default_factory=dict)
    mfds_gmp_inspection_manual_review: int = 0
    mfds_gmp_inspection_unreadable_tables: int = 0
    mfds_gmp_inspection_page_warnings: list[str] = field(default_factory=list)
    # [상세보기 결정론 승격 2026-07-02] 지적 표 추출 관측 — collect_mfds_gmp_inspection.LAST_HEALTH
    # ["deficiency_table"] 집계분(WHOPIR excerpt health 동형). 실패/degrade 는 warning 표면화용.
    gmp_deficiency_table_enabled: bool = False
    gmp_deficiency_table_attempted: int = 0
    gmp_deficiency_table_extracted: int = 0
    gmp_deficiency_table_failed: int = 0
    gmp_deficiency_table_warnings: list[str] = field(default_factory=list)
    gmp_deficiency_row_gaps: list[str] = field(default_factory=list)   # 원문보다 적게 읽은 결과서
    # ── P1: ICH (직접 모니터링) ────────────────────────────────────────────
    ich_fetched: int = 0
    ich_inserted: int = 0
    ich_skipped_dup: int = 0
    ich_insert_failed: int = 0
    ich_error: bool = False
    ich_error_msg: str = ""
    # ── P1: WHO Prequalification ───────────────────────────────────────────
    who_fetched: int = 0
    who_inserted: int = 0
    who_skipped_dup: int = 0
    who_insert_failed: int = 0
    who_error: bool = False
    who_error_msg: str = ""
    # WHY-1 #1 P1: WHOPIR excerpt 관측 — collect_who.LAST_HEALTH 집계분. 실패/cap 은
    # graceful(링크 카드 유지)이라 warning 으로만 표면화(flag off 면 0 → 무발생).
    # 식약처 고시·안내서·법령 본문 채우기(mfds_attachment) — 새 문서 중 본문을 못 채운 까닭별 건수.
    ema_news_body: dict[str, Any] = field(default_factory=dict)   # enrich_new_ema_news 결과
    mfds_body_attempted: int = 0
    mfds_body_gaps: dict[str, int] = field(default_factory=dict)
    mfds_body_gap_docs: list[str] = field(default_factory=list)
    whopir_excerpt_attempted: int = 0
    whopir_excerpt_failed: int = 0
    whopir_excerpt_capped: int = 0   # cap 도달 여부(0/1) — 이후 항목 excerpt 생략 신호
    # [실사일 결손 2026-08-10] WHOPIR 목록에서 실사일을 못 뽑은 항목 수. 카드 날짜만의
    # 문제가 아니다 — published_date 가 비면 findings raw_signals 가 아예 만들어지지 않는다
    # (WHO raw_signals 0건이 3개월 산 이유). 전건 미추출은 수집기가 error 로 올리고,
    # 부분 결손은 이 카운터가 warning 으로 표면화한다(항목 자체는 링크 카드로 유지).
    whopir_dateless: int = 0
    # ── P1: Health Canada ──────────────────────────────────────────────────
    hc_fetched: int = 0
    hc_inserted: int = 0
    hc_skipped_dup: int = 0
    hc_insert_failed: int = 0
    hc_error: bool = False
    hc_error_msg: str = ""
    hc_unknown_orgs: dict[str, int] = field(default_factory=dict)   # 처음 보는 기관 이름 → 창 안 건수
    # ── WHY-1 #3: FDA 483 ──────────────────────────────────────────────────
    fda483_fetched: int = 0
    fda483_inserted: int = 0
    fda483_skipped_dup: int = 0
    fda483_insert_failed: int = 0
    fda483_error: bool = False
    fda483_error_msg: str = ""
    # P1: 483 excerpt 관측 — collect_fda_483.LAST_HEALTH 집계분. 실패/cap 은 graceful
    # (메타 카드 유지)이라 warning 으로만 표면화(flag off 면 0 → 무발생). source_degraded
    # 는 DataTables AJAX 실패 → 정적 HTML 폴백(부분·완전성 미보장) 신호.
    fda483_excerpt_attempted: int = 0
    fda483_excerpt_failed: int = 0
    fda483_excerpt_capped: int = 0    # cap 도달 여부(0/1)
    # 스캔 483 OCR 관측(2026-07-30) — engine_unavailable 은 "환경을 고치면 되찾을 수 있는"
    # 결손이라 별도로 센다(scan-no-text·scan-ocr-empty 와 성격이 다르다).
    fda483_ocr_engine_unavailable: int = 0
    fda483_ocr_engine_reason: str = ""
    fda483_ocr_budget_skipped: int = 0
    fda483_ocr_pages_used: int = 0
    fda483_ocr_exhausted: int = 0     # 실행당 페이지 예산 소진 여부(0/1)
    fda483_source_degraded: int = 0   # 부분/동결의심 수집 여부(0/1 — 정적 HTML 폴백·stale JSON)
    fda483_backbone: str = "datatables"   # 실사용 백본(datatables|legacy-json|static-html)
    # [FDA 483 상세보기 2026-07-02] Observation 구조 추출 관측 — 실패는 상세만 생략하고
    # 요약카드 유지. ENABLE_FDA_483_OBSERVATIONS=false 면 enabled=false·카운터 0.
    fda483_observations_enabled: bool = False
    fda483_observations_attempted: int = 0
    fda483_observations_extracted: int = 0
    fda483_observations_failed: int = 0
    fda483_observations_warnings: list[str] = field(default_factory=list)
    # ── [전문지 브리핑 소스확장 2026-07-13] ISPE iSpeak RSS (ENABLE_ISPE, 기본 off) ──────
    ispe_fetched: int = 0
    ispe_inserted: int = 0
    ispe_skipped_dup: int = 0
    ispe_insert_failed: int = 0
    ispe_error: bool = False
    ispe_error_msg: str = ""
    # ── [EU GMP NCR 2026-07-23] EudraGMDP GMP 비준수 (ENABLE_EU_GMP_NCR, 기본 off) ──────
    eu_gmp_ncr_fetched: int = 0
    eu_gmp_ncr_inserted: int = 0
    eu_gmp_ncr_skipped_dup: int = 0
    eu_gmp_ncr_insert_failed: int = 0
    eu_gmp_ncr_error: bool = False
    eu_gmp_ncr_error_msg: str = ""
    # ── [MHRA GMP NCR 2026-07-23] MHRA GMDP 비준수 (ENABLE_MHRA_GMP_NCR, 기본 off) ──────
    mhra_gmp_ncr_fetched: int = 0
    mhra_gmp_ncr_inserted: int = 0
    mhra_gmp_ncr_skipped_dup: int = 0
    mhra_gmp_ncr_insert_failed: int = 0
    mhra_gmp_ncr_error: bool = False
    mhra_gmp_ncr_error_msg: str = ""

    # ── 제외 장부(intake_exclusion) 실행 요약 — 가산 필드 ──────────────────────
    # LEDGER.summary(): 소스별 excluded·skipped_known·이유별 건수 + 읽기/저장 실패 카운터.
    exclusion_ledger: dict[str, Any] = field(default_factory=dict)

    # ── [대기열 0단계 2026-11-12] 저장 순서 요약 — 가산 필드 ──────────────────────
    # Supabase(정본)를 먼저 쓰고 Notion(주간 대기열)을 뒤에 쓴다. 두 곳의 성공·실패와
    # 중복 판정 기준(notion / supabase-fallback)을 따로 센다. 키는 `_new_store_counters()`.
    store_summary: dict[str, Any] = field(default_factory=dict)
    collection_caps: dict[str, dict[str, Any]] = field(default_factory=dict)
    collect_backlog: dict[str, Any] = field(default_factory=dict)   # N4-2 상한 이월 대기열 요약

    def total_insert_failures(self) -> int:
        return (
            self.fr_insert_failed + self.recall_insert_failed
            + self.ema_insert_failed + self.mhra_insert_failed
            + self.pics_insert_failed + self.eca_insert_failed
            + self.wl_insert_failed + self.search_insert_failed
            + self.mfds_insert_failed + self.mfds_law_insert_failed
            + self.mfds_recall_insert_failed
            + self.mfds_admin_insert_failed + self.mfds_gmp_cert_insert_failed
            + self.mfds_safety_letter_insert_failed
            + self.mfds_gmp_inspection_insert_failed
            + self.ich_insert_failed
            + self.who_insert_failed
            + self.hc_insert_failed
            + self.fda483_insert_failed
            + self.ispe_insert_failed
            + self.eu_gmp_ncr_insert_failed
            + self.mhra_gmp_ncr_insert_failed
        )

    def has_insert_failures(self) -> bool:
        return self.total_insert_failures() > 0

    def has_source_errors(self) -> bool:
        """수집기 레벨 오류 여부 (insert 실패와 별개).
        ENABLE_SEARCH=true + BRAVE_API_KEY 누락 같은 misconfiguration도 포함.
        workflow issue 생성 / exit code 판정에 이 메서드를 사용할 것.
        """
        return (
            self.fr_error or self.recall_error or self.ema_error
            or self.mhra_error or self.mhra_alert_error or self.pics_error or self.eca_error
            or self.wl_error
            or self.search_error   # Phase 2a 신규 — misconfiguration 포함
            or self.mfds_error
            or self.mfds_law_error
            or self.mfds_recall_error
            or self.mfds_admin_error
            or self.mfds_gmp_cert_error
            or self.mfds_safety_letter_error
            or self.mfds_gmp_inspection_error
            or self.ich_error
            or self.who_error
            or self.hc_error
            or self.fda483_error
            or self.ispe_error
            or self.eu_gmp_ncr_error
            or self.mhra_gmp_ncr_error
        )

    def summary(self) -> str:
        fr_warn = " ⚠️ TRUNCATED" if self.fr_truncated else ""
        rec_warn = " ⚠️ TRUNCATED" if self.recall_truncated else ""
        lines = [
            f"FR   fetched={self.fr_fetched}  inserted={self.fr_inserted}  "
            f"skip_dup={self.fr_skipped_dup}  failed={self.fr_insert_failed}  "
            f"error={self.fr_error}{fr_warn}",
            f"REC  fetched={self.recall_fetched}  inserted={self.recall_inserted}  "
            f"skip_dup={self.recall_skipped_dup}  failed={self.recall_insert_failed}  "
            f"error={self.recall_error}{rec_warn}",
            f"EMA  fetched={self.ema_fetched}  inserted={self.ema_inserted}  "
            f"skip_dup={self.ema_skipped_dup}  failed={self.ema_insert_failed}  "
            f"error={self.ema_error}",
            f"MHRA fetched={self.mhra_fetched}  inserted={self.mhra_inserted}  "
            f"skip_dup={self.mhra_skipped_dup}  failed={self.mhra_insert_failed}  "
            f"error={self.mhra_error}",
            f"MHRA-ALERT fetched={self.mhra_alert_fetched}  inserted={self.mhra_alert_inserted}  "
            f"skip_dup={self.mhra_alert_skipped_dup}  failed={self.mhra_alert_insert_failed}  "
            f"error={self.mhra_alert_error}",
            f"PICS fetched={self.pics_fetched}  inserted={self.pics_inserted}  "
            f"skip_dup={self.pics_skipped_dup}  failed={self.pics_insert_failed}  "
            f"error={self.pics_error}",
            f"ECA  fetched={self.eca_fetched}  inserted={self.eca_inserted}  "
            f"skip_dup={self.eca_skipped_dup}  failed={self.eca_insert_failed}  "
            f"error={self.eca_error}",
            f"WL   fetched={self.wl_fetched}  inserted={self.wl_inserted}  "
            f"skip_dup={self.wl_skipped_dup}  failed={self.wl_insert_failed}  "
            f"error={self.wl_error}",
            f"SRC  fetched={self.search_fetched}  inserted={self.search_inserted}  "
            f"skip_dup={self.search_skipped_dup}  failed={self.search_insert_failed}  "
            f"error={self.search_error}",
            f"MFDS fetched={self.mfds_fetched}  inserted={self.mfds_inserted}  "
            f"skip_dup={self.mfds_skipped_dup}  failed={self.mfds_insert_failed}  "
            f"error={self.mfds_error}",
            f"MFL  fetched={self.mfds_law_fetched}  inserted={self.mfds_law_inserted}  "
            f"skip_dup={self.mfds_law_skipped_dup}  failed={self.mfds_law_insert_failed}  "
            f"error={self.mfds_law_error}",
            f"MFR  fetched={self.mfds_recall_fetched}  inserted={self.mfds_recall_inserted}  "
            f"skip_dup={self.mfds_recall_skipped_dup}  failed={self.mfds_recall_insert_failed}  "
            f"error={self.mfds_recall_error}",
            f"MFA  fetched={self.mfds_admin_fetched}  inserted={self.mfds_admin_inserted}  "
            f"skip_dup={self.mfds_admin_skipped_dup}  failed={self.mfds_admin_insert_failed}  "
            f"error={self.mfds_admin_error}",
            f"MFC  fetched={self.mfds_gmp_cert_fetched}  inserted={self.mfds_gmp_cert_inserted}  "
            f"skip_dup={self.mfds_gmp_cert_skipped_dup}  failed={self.mfds_gmp_cert_insert_failed}  "
            f"error={self.mfds_gmp_cert_error}",
            f"MFS  fetched={self.mfds_safety_letter_fetched}  "
            f"inserted={self.mfds_safety_letter_inserted}  "
            f"skip_dup={self.mfds_safety_letter_skipped_dup}  "
            f"failed={self.mfds_safety_letter_insert_failed}  "
            f"error={self.mfds_safety_letter_error}",
            f"MFG  fetched={self.mfds_gmp_inspection_fetched}  "
            f"inserted={self.mfds_gmp_inspection_inserted}  "
            f"skip_dup={self.mfds_gmp_inspection_skipped_dup}  "
            f"failed={self.mfds_gmp_inspection_insert_failed}  "
            f"error={self.mfds_gmp_inspection_error}  "
            f"parse={self.mfds_gmp_inspection_parse_status}  "
            f"manual_review={self.mfds_gmp_inspection_manual_review}",
            f"ICH  fetched={self.ich_fetched}  inserted={self.ich_inserted}  "
            f"skip_dup={self.ich_skipped_dup}  failed={self.ich_insert_failed}  "
            f"error={self.ich_error}",
            f"WHO  fetched={self.who_fetched}  inserted={self.who_inserted}  "
            f"skip_dup={self.who_skipped_dup}  failed={self.who_insert_failed}  "
            f"error={self.who_error}",
            f"HC   fetched={self.hc_fetched}  inserted={self.hc_inserted}  "
            f"skip_dup={self.hc_skipped_dup}  failed={self.hc_insert_failed}  "
            f"error={self.hc_error}",
            f"483  fetched={self.fda483_fetched}  inserted={self.fda483_inserted}  "
            f"skip_dup={self.fda483_skipped_dup}  failed={self.fda483_insert_failed}  "
            f"error={self.fda483_error}",
            f"ISPE fetched={self.ispe_fetched}  inserted={self.ispe_inserted}  "
            f"skip_dup={self.ispe_skipped_dup}  failed={self.ispe_insert_failed}  "
            f"error={self.ispe_error}",
            f"EU-NCR fetched={self.eu_gmp_ncr_fetched}  inserted={self.eu_gmp_ncr_inserted}  "
            f"skip_dup={self.eu_gmp_ncr_skipped_dup}  failed={self.eu_gmp_ncr_insert_failed}  "
            f"error={self.eu_gmp_ncr_error}",
            f"MHRA-NCR fetched={self.mhra_gmp_ncr_fetched}  inserted={self.mhra_gmp_ncr_inserted}  "
            f"skip_dup={self.mhra_gmp_ncr_skipped_dup}  failed={self.mhra_gmp_ncr_insert_failed}  "
            f"error={self.mhra_gmp_ncr_error}",
        ]
        # [tier 관측 2026-08-03] 소스별 건수 아래에 tier 판정 계기를 **항상** 붙인다.
        # 별도 로그 라인으로 빼면 아무도 안 본다(warning 3일 방치 실사례) — 매 실행 요약에
        # 섞어 두면 소스 건수를 볼 때 자연히 같이 읽힌다.
        lines.extend(TIER_OBSERVER.summary_lines())
        return "\n".join(lines)


def _extended_source_enabled(env_on: bool, token: str, *, explicit: bool,
                             active: frozenset[str]) -> bool:
    """확장 소스(ICH·WHO·HC·483·ISPE·NCR)를 돌릴지.

    정기 실행(--sources 미지정): 종전 그대로 env 플래그(또는 토큰)로 켠다.
    기관을 명시한 실행(--sources ...): **명시한 기관만** 돈다 — env 플래그로 다른 기관이 함께
    저장되지 않게(2026-12-22 sources=eca 채우기에 식약처 고시가 함께 들어간 일).
    """
    if explicit:
        return token in active
    return env_on or token in active


def _mfds_source_enabled(env_on: bool, *, explicit: bool, active: frozenset[str]) -> bool:
    """식약처 계열(게시판·법령·회수·행정처분·GMP 인증·안전성서한·GMP 실사). 하위 기능은 종전대로
    각 env 플래그가 정하고, 기관을 명시한 실행에서는 `mfds` 토큰이 있을 때만 돈다."""
    return env_on and (not explicit or "mfds" in active)


@dataclass(frozen=True)
class RunConfig:
    """main() 실행 1회분의 환경변수·CLI 인자 파싱 결과(불변).

    [리팩토링 배치6 Phase1] 모든 ``ENABLE_*`` 플래그와 값형 env(윈도우·키·경로·dry-run)를
    실행 시작 시 ``from_env(args)`` 로 **1회** 파싱해 담는다. 이후 수집/삽입/handoff/health
    단계는 env 를 재독해하지 않고 이 객체를 참조한다. ``env_flag``/``_env_int`` 를 재사용하며,
    preflight 로 결정되는 *effective* 값(modality/handoff_idem)은 네트워크 의존이라 여기 담지
    않고 main 에서 ``*_requested`` 를 근거로 계산한다.
    """
    # ── CLI 인자 파생 ────────────────────────────────────────────────────────
    dry_run: bool
    window_days: int
    requested_sources: tuple[str, ...]
    explicit_sources: bool
    active: frozenset[str]
    # ── 자격증명 / 키 ────────────────────────────────────────────────────────
    openfda_key: str | None
    data_go_kr_key: str
    data_go_kr_service_key: str
    law_go_kr_oc: str
    brave_api_key: str
    # ── ENABLE_* 플래그 ──────────────────────────────────────────────────────
    enable_search: bool
    enable_mfds: bool
    enable_mfds_law: bool
    enable_mfds_recall: bool
    enable_mfds_admin: bool
    enable_mfds_gmp_cert: bool
    enable_mfds_safety_letter: bool
    enable_mfds_gmp_inspection: bool
    enable_ich: bool
    enable_who: bool
    enable_hc: bool
    enable_fda483: bool
    enable_fda483_observations: bool
    enable_ispe: bool
    enable_eu_gmp_ncr: bool
    enable_mhra_gmp_ncr: bool
    enable_moleg_api: bool
    enable_scrape: bool
    modality_requested: bool
    handoff_idem_requested: bool
    findings_sqlite_append_requested: bool
    findings_sqlite_findings_append_requested: bool
    findings_supabase_append_requested: bool
    findings_supabase_findings_append_requested: bool
    # ── 값형 env / 파생 ──────────────────────────────────────────────────────
    event_name: str
    health_json_path: str
    step_summary_path: str | None
    findings_sqlite_path: str
    findings_supabase_url: str
    findings_supabase_service_key_configured: bool
    mfds_http_proxy_configured: bool
    mfds_enforcement_window_days: int
    handoff_window_days: int

    @classmethod
    def from_env(cls, args: argparse.Namespace) -> "RunConfig":
        requested_sources = tuple(args.sources or _ALL_SOURCES)
        active = (frozenset() if "none" in requested_sources
                  else frozenset(requested_sources))
        explicit = args.sources is not None
        ext = functools.partial(_extended_source_enabled, explicit=explicit, active=active)
        mfds = functools.partial(_mfds_source_enabled, explicit=explicit, active=active)
        return cls(
            dry_run=args.dry_run,
            window_days=args.window_days,
            requested_sources=requested_sources,
            explicit_sources=args.sources is not None,
            active=active,
            openfda_key=os.environ.get("OPENFDA_API_KEY", "").strip() or None,
            data_go_kr_key=os.environ.get("DATA_GO_KR_KEY", "").strip(),
            data_go_kr_service_key=os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip(),
            law_go_kr_oc=os.environ.get("LAW_GO_KR_OC", "").strip(),
            brave_api_key=os.environ.get("BRAVE_API_KEY", ""),
            enable_search=env_flag("ENABLE_SEARCH"),
            enable_mfds=mfds(env_flag("ENABLE_MFDS")),
            enable_mfds_law=mfds(env_flag("ENABLE_MFDS_LAW")),
            enable_mfds_recall=mfds(env_flag("ENABLE_MFDS_RECALL")),
            enable_mfds_admin=mfds(env_flag("ENABLE_MFDS_ADMIN")),
            enable_mfds_gmp_cert=mfds(env_flag("ENABLE_MFDS_GMP_CERT")),
            enable_mfds_safety_letter=mfds(env_flag("ENABLE_MFDS_SAFETY_LETTER")),
            enable_mfds_gmp_inspection=mfds(env_flag("ENABLE_MFDS_GMP_INSPECTION")),
            enable_ich=ext(env_flag("ENABLE_ICH"), "ich"),
            enable_who=ext(env_flag("ENABLE_WHO"), "who"),
            enable_hc=ext(env_flag("ENABLE_HC"), "hc"),
            enable_fda483=ext(env_flag("ENABLE_FDA_483"), "fda483"),
            enable_fda483_observations=env_flag("ENABLE_FDA_483_OBSERVATIONS"),
            enable_ispe=ext(env_flag("ENABLE_ISPE"), "ispe"),
            enable_eu_gmp_ncr=ext(env_flag("ENABLE_EU_GMP_NCR"), "eu_gmp_ncr"),
            enable_mhra_gmp_ncr=ext(env_flag("ENABLE_MHRA_GMP_NCR"), "mhra_gmp_ncr"),
            enable_moleg_api=env_flag("ENABLE_MOLEG_API"),
            enable_scrape=env_flag("ENABLE_SCRAPE"),
            modality_requested=env_flag("ENABLE_MODALITY_TAG"),
            handoff_idem_requested=env_flag("ENABLE_HANDOFF_IDEMPOTENCY_V2"),
            findings_sqlite_append_requested=env_flag("ENABLE_FINDINGS_SQLITE_APPEND"),
            findings_sqlite_findings_append_requested=env_flag("ENABLE_FINDINGS_SQLITE_FINDINGS_APPEND"),
            findings_supabase_append_requested=env_flag("ENABLE_FINDINGS_SUPABASE_APPEND"),
            findings_supabase_findings_append_requested=env_flag("ENABLE_FINDINGS_SUPABASE_FINDINGS_APPEND"),
            event_name=os.environ.get("GRM_EVENT_NAME", "").strip(),
            health_json_path=os.environ.get("GRM_HEALTH_JSON", "grm-health.json").strip(),
            step_summary_path=os.environ.get("GITHUB_STEP_SUMMARY"),
            findings_sqlite_path=(
                os.environ.get("GRM_FINDINGS_SQLITE_PATH", DEFAULT_FINDINGS_SQLITE_PATH).strip()
                or DEFAULT_FINDINGS_SQLITE_PATH
            ),
            findings_supabase_url=os.environ.get("SUPABASE_URL", "").strip(),
            findings_supabase_service_key_configured=bool(
                os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
            ),
            mfds_http_proxy_configured=bool(os.environ.get("MFDS_HTTP_PROXY", "").strip() or kr_relay_config()),
            mfds_enforcement_window_days=max(
                args.window_days, _env_int("MFDS_ENFORCEMENT_WINDOW_DAYS", 30)),
            handoff_window_days=resolve_handoff_window_days(args.handoff_window_days),
        )


# ─────────────────────────────────────────────────────────────────────────────
# 유틸
# ─────────────────────────────────────────────────────────────────────────────


def now_kst() -> datetime:
    return datetime.now(tz=KST)


def kst_run_date(now: datetime | None = None) -> date:
    """KST 기준 '오늘' 의 자정 날짜."""
    return (now or now_kst()).astimezone(KST).date()


def date_window(run_date: date, window_days: int = 7) -> tuple[date, date]:
    start = run_date - timedelta(days=window_days)
    return start, run_date


# ─────────────────────────────────────────────────────────────────────────────
# RSS / Atom / HTML 헬퍼
# ─────────────────────────────────────────────────────────────────────────────

# XML 네임스페이스
_NS_ATOM  = "http://www.w3.org/2005/Atom"
_NS_DC    = "http://purl.org/dc/elements/1.1/"
_NS_DCTERMS = "http://purl.org/dc/terms/"
_NS_CONTENT = "http://purl.org/rss/1.0/modules/content/"


def _rss_text(el: ET.Element | None) -> str:
    """ElementTree 텍스트 안전 추출."""
    if el is None:
        return ""
    return (el.text or "").strip()


def _rss_find(parent: ET.Element, *tags: str) -> ET.Element | None:
    """네임스페이스 없는 태그 및 네임스페이스 조합 순차 탐색."""
    for tag in tags:
        el = parent.find(tag)
        if el is not None:
            return el
    return None


def _parse_rss2_date(raw: str) -> str:
    """RFC 2822 (RSS 2.0) 날짜 → YYYY-MM-DD. 실패 시 "" 반환."""
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        return dt.date().isoformat()
    except Exception:
        pass
    # 일부 피드가 ISO 8601 을 쓰는 경우 폴백
    return _parse_atom_date(raw)


def _parse_atom_date(raw: str) -> str:
    """Atom/ISO 8601 날짜 → YYYY-MM-DD. 실패 시 "" 반환."""
    if not raw:
        return ""
    # 공통 패턴: 2024-03-15T12:00:00Z / 2024-03-15T12:00:00+00:00 / 2024-03-15
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw[:25], fmt).date().isoformat()
        except ValueError:
            continue
    # fromisoformat (Python 3.11+) 폴백
    try:
        return datetime.fromisoformat(raw[:25].rstrip("Z")).date().isoformat()
    except ValueError:
        pass
    log("WARN", f"날짜 파싱 실패 (atom): {raw!r}")
    return ""


def _stable_doc_id(source: str, title: str, url: str, date_iso: str) -> str:
    """RSS 항목에 고유 document_id 가 없을 경우 콘텐츠 기반 안정 ID 생성.

    SHA-1 상위 12자리 사용 — URL+제목+날짜 조합이므로 동일 항목은 동일 ID 를 가진다.
    dedupe 목적에 충분한 고유성을 제공한다.
    """
    key = f"{source}|{url}|{title}|{date_iso}"
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def _within_window(date_iso: str, start: date, end: date) -> bool:
    """date_iso (YYYY-MM-DD) 가 [start, end] 구간에 포함 여부."""
    if not date_iso:
        return False
    try:
        d = date.fromisoformat(date_iso)
        return start <= d <= end
    except ValueError:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# RSS 수집 공통 파서
# ─────────────────────────────────────────────────────────────────────────────


def _rss2_items_from_root(root: ET.Element) -> list[ET.Element]:
    """RSS 2.0 channel → item 리스트. RDF(rss/1.0) 도 처리."""
    channel = root.find("channel")
    if channel is not None:
        return channel.findall("item")
    return root.findall("item")


def _atom_entries_from_root(root: ET.Element) -> list[ET.Element]:
    """Atom feed → entry 리스트. 네임스페이스 있는 경우 처리."""
    entries = root.findall(f"{{{_NS_ATOM}}}entry")
    if entries:
        return entries
    return root.findall("entry")


def _atom_text(entry: ET.Element, tag: str) -> str:
    """Atom 네임스페이스 포함 텍스트 추출 (네임스페이스 있는 버전, 없는 버전 모두)."""
    el = _rss_find(entry, f"{{{_NS_ATOM}}}{tag}", tag)
    if el is None:
        return ""
    # <content> / <summary> 등의 type="html" 처리
    text = (el.text or "").strip()
    # HTML 태그 간단 제거
    return re.sub(r"<[^>]+>", " ", text).strip()


def _atom_link(entry: ET.Element) -> str:
    """Atom <link href="..."> 추출."""
    # href 속성을 가진 link 먼저
    for link in entry.findall(f"{{{_NS_ATOM}}}link"):
        href = link.get("href", "")
        if href and link.get("rel", "alternate") == "alternate":
            return href
    for link in entry.findall(f"{{{_NS_ATOM}}}link"):
        href = link.get("href", "")
        if href:
            return href
    # 네임스페이스 없는 버전
    el = entry.find("link")
    return _rss_text(el)


# ─────────────────────────────────────────────────────────────────────────────
# QA Relevance 휴리스틱
# ─────────────────────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────────────────────
# Federal Register 수집
# ─────────────────────────────────────────────────────────────────────────────
# OSD Relevance 분류 (v15.1)
# ─────────────────────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────────────────────
# 제품군(Modality) 분류 (제품군 확장)
# ─────────────────────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────────────────────
# Signal Tier 자동 분류 (v15.x Phase 1)
# ─────────────────────────────────────────────────────────────────────────────


#: `Tier 1` 로 끝난 이유 중 **유일하게 위험한 값**. 나머지 이유는 "판정해서 Tier 1"이지만
#: 이 값은 "어떤 규칙에도 안 걸려 기본값으로 떨어졌다"는 뜻이다 — 어휘 공백의 지표.
REASON_DEFAULT_FALLTHROUGH = "default_fallthrough"


def _tier_kw_pattern(keyword: str) -> "re.Pattern[str]":
    """tier 키워드 1개 → **복수형을 허용하는** 단어경계 패턴.

    왜 tier 전용인가 — `_kw_match` 는 `compute_relevance` 의 **제외/구제 판정에도** 쓰인다.
    거기서 매칭을 넓히면 식품·화장품 제외 게이트의 성격이 바뀐다(MFDS 쪽에서 같은 함정을
    실측했다). 그래서 관련성 계층은 그대로 두고 **tier 계산에서만** 복수형을 흡수한다.
    """
    return re.compile(r"\b" + re.escape(keyword) + r"(?:e?s)?\b")


_TIER_KW_CACHE: "dict[str, re.Pattern[str]]" = {}


def _tier_kw_match(blob: str, keywords: "list[str] | tuple[str, ...]") -> int:
    """tier 전용 키워드 매칭 수(복수형 허용).

    실측 근거(findings 원문 코퍼스, 2026-08-03) — 규제 영문은 복수형이 더 흔하다:
      `deviations` 141행 vs `deviation` 58행 · `media fills` 112 vs 52 ·
      `warning letters` 40 · `recalls` 21 · `CAPAs` 18 · `audit trails` 7.
    즉 `\\b키워드\\b` 만 쓰면 **가장 흔한 표기를 통째로 놓친다.** 개별 복수형을 손으로
    나열하는 대신 매칭 층에서 흡수한다 — 앞으로 추가되는 키워드도 자동으로 커버된다.
    """
    count = 0
    for kw in keywords:
        pat = _TIER_KW_CACHE.get(kw)
        if pat is None:
            pat = _TIER_KW_CACHE[kw] = _tier_kw_pattern(kw)
        if pat.search(blob):
            count += 1
    return count


def _tier_kw_any(blob: str, keywords: "list[str] | tuple[str, ...]") -> bool:
    return _tier_kw_match(blob, keywords) > 0


def _relaxed_variants(keyword: str) -> "list[tuple[str, re.Pattern[str]]]":
    """키워드 하나에서 **완화 매칭** 정규식들을 만든다. (변형이름, 컴파일된 패턴)

    엄격 매칭(`\\b키워드\\b`)이 실패하는 **실제 유형**만 완화한다 — 2026-08-03 실측에서
    나온 세 가지다:
      · plural    — `\\bwarning letter\\b` 가 "Warning Letters" 를 못 잡는다(뒤가 \\w).
      · numbered  — `\\bannex 1\\b` 가 "Annex 15"·"Annex 19" 를 못 잡는다(뒤가 숫자).
      · separator — `ich q10` 이 "ICH Q8/Q9/Q10" 을 못 잡는다(구분자가 `/`).
    """
    variants: list[tuple[str, re.Pattern[str]]] = []
    esc = re.escape(keyword)
    # 규칙 복수형(-s/-es)은 `_tier_kw_match` 가 이미 흡수한다 → 여기서는 **불규칙 복수**만
    # 남긴다(`impurity`→`impurities`). 이미 닫힌 공백을 계속 지목하면 리포트가 거짓 경보로
    # 시끄러워지고, 그러면 아무도 안 본다.
    if keyword.endswith("y"):
        variants.append(("plural_irregular", re.compile(r"\b" + re.escape(keyword[:-1]) + r"ies\b")))
    m = re.match(r"^(.*?)(\d+)$", keyword)
    if m and m.group(1).strip():
        stem = re.escape(m.group(1).strip())
        variants.append(("numbered", re.compile(r"\b" + stem + r"\s*\d+")))
    if " " in keyword:
        loose = r"\s*[/\-\s]\s*".join(re.escape(tok) for tok in keyword.split())
        variants.append(("separator", re.compile(r"\b" + loose)))
    return variants


def _build_relaxed_table() -> "tuple[tuple[str, str, re.Pattern[str]], ...]":
    """완화 매칭용 사전 컴파일 테이블. 판정에는 **절대** 쓰지 않는다(관측 전용).

    `warning letter` 처럼 TIER2·TIER3 양쪽에 있는 키워드가 중복 보고되지 않도록 (키워드,
    변형) 쌍으로 dedup 한다 — 근접미스 리포트가 같은 말을 두 번 하면 사람이 안 본다.
    """
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str, re.Pattern[str]]] = []
    for kw in (*SIGNAL_TIER3_KEYWORDS, *SIGNAL_TIER2_KEYWORDS):
        for name, pat in _relaxed_variants(kw):
            if (kw, name) in seen:
                continue
            seen.add((kw, name))
            out.append((kw, name, pat))
    return tuple(out)


_RELAXED_TABLE: "tuple[tuple[str, str, re.Pattern[str]], ...]" = _build_relaxed_table()


def near_miss_keywords(blob: str) -> "list[tuple[str, str]]":
    """엄격 매칭은 실패했는데 **완화 매칭은 성공**한 (키워드, 변형) 목록.

    이게 비어있지 않은 Tier 1 항목 = "한 글자 차이로 놓쳤을 수 있는 것". 판정을 바꾸지
    않고 **지목만** 한다 — 완화 매칭은 오탐이 많아 자동 승격에 쓰면 티어 인플레이션이 된다.
    2026-08-03 결함 중 Talc(복수형) 2 · Annex 3 · ICH 2 = 7건을 이 장치가 지목했을 것이다.
    """
    text = (blob or "").lower()
    if not text.strip():
        return []
    hits: list[tuple[str, str]] = []
    for kw, name, pat in _RELAXED_TABLE:
        # 판정에 실제로 쓰이는 매처(`_tier_kw_match`, 복수형 허용)로 확인한다.
        # 여기서 엄격 매처를 쓰면 이미 닫힌 복수형 공백을 계속 지목해 거짓 경보가 된다.
        if _tier_kw_match(text, [kw]):
            continue  # 판정 매칭이 이미 성공 — 근접미스가 아니다
        if pat.search(text):
            hits.append((kw, name))
    return hits


class TierObserver:
    """tier 판정 근거를 세는 관측기. **판정에 영향을 주지 않는다.**

    ⚠️ 지표를 늘려도 아무도 안 보면 warning 과 같은 운명이 된다(OCR 낭비가 warning 으로
    3일간 방치된 실사례). 그래서 이 수치는 수집 요약(`CollectionStats.summary`)에
    **항상 한 줄로** 찍히고, 근접미스는 상위 N건까지 제목과 함께 남긴다.
    """

    SAMPLE_CAP = 20

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.reason_counts: dict[str, int] = {}
        self.default_fallthrough: int = 0
        self.near_miss_count: int = 0
        self.near_miss_samples: list[tuple[str, str, str]] = []  # (source, kw:variant, 제목)

    def record(self, decision: "TierDecision", source: str, blob: str) -> None:
        self.reason_counts[decision.reason] = self.reason_counts.get(decision.reason, 0) + 1
        if not decision.is_default_fallthrough:
            return
        self.default_fallthrough += 1
        # 근접미스 탐지는 **기본값 낙하 항목에만** 돌린다 — 대상이 좁아 비용이 낮고,
        # 다른 tier 에서 나온 근접미스는 이미 승격됐으므로 볼 이유가 없다.
        hits = near_miss_keywords(blob)
        if not hits:
            return
        self.near_miss_count += 1
        if len(self.near_miss_samples) < self.SAMPLE_CAP:
            label = ", ".join(f"{kw}:{name}" for kw, name in hits[:3])
            self.near_miss_samples.append((source, label, (blob or "")[:110]))

    def summary_lines(self) -> "list[str]":
        total = sum(self.reason_counts.values())
        if not total:
            return []
        pct = self.default_fallthrough / total * 100
        lines = [
            f"TIER 판정 {total}건 · 기본값 낙하(default_fallthrough) "
            f"{self.default_fallthrough}건({pct:.1f}%) · 근접미스 {self.near_miss_count}건",
        ]
        if self.near_miss_samples:
            lines.append("  ↓ 근접미스(엄격 실패·완화 성공) — 어휘/패턴 공백 후보")
            for source, label, title in self.near_miss_samples:
                lines.append(f"    · [{source}] {label} | {title}")
        return lines


#: 모듈 전역 관측기(수집 1회 = 프로세스 1회이므로 전역으로 충분).
TIER_OBSERVER = TierObserver()


@dataclass(frozen=True)
class TierDecision:
    """tier 와 **그 tier 가 된 이유**. 종전엔 문자열만 남아 둘을 구분할 수 없었다.

    왜 필요한가 — `Tier 1` 은 "중요하지 않다"(판정)와 "판단 근거를 못 찾았다"(기본값 낙하)를
    **같은 글자로** 저장한다. 그래서 어휘 공백이 생겨도 계기가 움직이지 않았고, 2026-08-03
    사각지대 43건은 시스템이 아니라 **사람이 화면을 보다** 발견했다(분류 침묵실패 4번째 사례).
    `reason` 을 함께 남기면 "떨어진 Tier 1"만 따로 셀 수 있다.
    """

    tier: str
    reason: str
    t2_matches: int = 0
    t3_matches: int = 0

    @property
    def is_default_fallthrough(self) -> bool:
        return self.reason == REASON_DEFAULT_FALLTHROUGH


def compute_signal_tier_detail(source: str, type_or_class: str, qa_relevance: str,
                                osd_relevance: str, *text_parts: str) -> TierDecision:
    """`compute_signal_tier` 의 판정 근거까지 돌려주는 **순수** 함수(부작용 없음).

    판정 로직은 종전과 **완전히 동일**하다 — 각 `return` 지점에 이유 라벨만 붙였다.
    (관측을 붙이면서 판정을 바꾸면, 나중에 지표가 움직였을 때 원인이 어휘인지 관측 변경인지
     구분할 수 없다. 계기판을 고치러 와서 판정을 바꾸지 않는다.)
    """
    blob = " ".join(t for t in text_parts if t).lower()
    type_lc = (type_or_class or "").lower()

    # Recall classification — 단어 경계로 Class I / II / III 정확히 구분
    is_class_i = source == SOURCE_RECALL and re.search(r"\bclass i\b", type_lc) is not None
    is_class_ii = source == SOURCE_RECALL and re.search(r"\bclass ii\b", type_lc) is not None
    # [MHRA 등급 배선 2026-08-27] MHRA 의약품 알림도 제목에 심각도 등급(Class 1~4)을 명시하는데
    # 위 두 분기가 `source == SOURCE_RECALL`(openFDA 전용)로 막혀 있어 **키워드 매칭에만
    # 의존**했다. 그게 왜 위험한지는 이 코퍼스 자신이 보여준다 —
    #
    #   · 2026-07-07~23 수집분 Class 4 세 건은 T2 키워드에 아무것도 안 걸려 **Tier 1** 로 저장됐다.
    #   · 2026-08-03 `#629`(Tier 1 사각지대 회수)가 어휘에 "defect notification"·"medicines
    #     defect" 를 추가하자, **같은 문서·같은 제목이 지금 코드에서는 Tier 2** 가 된다.
    #
    # 문서도 등급도 안 변했는데 **어휘 목록이 변해서 tier 가 움직였다.** 반대 방향도 똑같이
    # 성립한다 — 어휘가 빠지거나 문구가 바뀌면 Class 2 회수가 조용히 Tier 1 로 떨어진다.
    # Tier 1 은 판단이 아니라 폴스루 기본값이라(카드화 안 됨) 떨어져도 아무 소리가 안 난다.
    #
    # ★순수 가산이다 — `or` 로만 붙여 기존 승격을 **낮추지 않는다**. 배치도 openFDA 형제와
    # 동일하게 둔다(Class 1 은 qa_unrelated 클램프보다 앞 = 강제 예외, Class 2 는 뒤).
    # MHRA 는 **아라비아 숫자**를 쓴다 — 위 로마자 정규식에는 구조적으로 안 걸린다.
    #
    # ★Class 3/4 는 **바닥을 깔지 않는다.** 등급으로 tier 를 *내리는* 것은 지금 동작을 바꾸는
    # 일이고(위 #629 어휘로 현재 Tier 2 로 올라간다), "주의사용" 등급을 카드에서 뺄지는
    # 규제 판단이지 배선 결함이 아니다. 여기서 조용히 결정하지 않고 GRM_SYSTEM.md §6.2 에
    # 별건(MHRA-CLASS34-POLICY)으로 남긴다.
    is_mhra_medicines_alert = False
    if source == SOURCE_MHRA:
        mhra_class = _mhra_alert_class_number(type_or_class)
        is_class_i = is_class_i or mhra_class == 1
        is_class_ii = is_class_ii or mhra_class == 2
        # [MHRA-CLASS34-POLICY 2026-08-27] 나머지 의약품 알림(Class 3·4 와 **등급표기가
        # 없는 company-led 회수**)도 Tier 2 바닥을 깐다. `#821` 이 남겨 둔 규제 판단이다.
        #
        # 전수 실측(gov.uk search API 1,437건 중 의약품 427건):
        #   Class 1 = 6(1.4%) · Class 2 = 166(38.9%) · Class 3 = 68(15.9%)
        #   Class 4 = 165(38.6%) · 등급표기 없음 = 22(5.2%, 전부 "Company led medicines
        #   recall" — 수집기 keep 필터가 이미 받아들이는 진짜 회수다)
        #
        # ★내리지 않고 올린 이유 — **MHRA 등급은 환자 위해의 긴급도지 GMP 관련성이 아니다.**
        #   Class 3 실측: 잘못된 PIL 동봉 · GMP 일탈에 따른 예방적 회수 · 불순물 기준초과
        #   Class 4 실측: 병 속 이물 관찰 · 정제 수량 오류 · PIL/SmPC 안전정보 누락
        # 전부 제조·품질 일탈이다. 이 사이트의 독자(제약 GMP/품질 실무)에게는 바로 그
        # 제조 결함 정보가 목적물이므로, 환자위해 등급으로 낮추면 **목적과 정반대로**
        # 제조 결함 신호를 체계적으로 가리게 된다.
        #
        # ★현행 동작과 델타 0 이다 — 이들은 지금도 "recall"·"defect notification" 어휘로
        # Tier 2 에 닿는다. 바뀌는 것은 **어휘 의존이 사라지는 것**뿐이다(#629 가 어휘를
        # 바꾸자 같은 문서의 tier 가 움직였던 그 취약성).
        # 분량도 감당 범위다 — 2026년 실측 C2=15·C3=7·C4=15 로 월 2~3건 수준.
        is_mhra_medicines_alert = _MHRA_ALERT_KEEP_RE.search(type_or_class or "") is not None
    is_fr_rule = source == SOURCE_FR and "rule" in type_lc

    t3_matches = _tier_kw_match(blob, SIGNAL_TIER3_KEYWORDS)
    t2_matches = _tier_kw_match(blob, SIGNAL_TIER2_KEYWORDS)
    # 번호 표제(Annex N · ICH QN) 정규식 층 — 제약 도메인이 확정된 소스에서만
    # (ICAO Annex 15 같은 타 도메인 동형 표제를 승격시키지 않기 위해).
    if source in _TIER2_PATTERN_SOURCES:
        t2_matches += sum(1 for pat in SIGNAL_TIER2_PATTERNS if pat.search(blob))

    def _d(tier: str, reason: str) -> TierDecision:
        return TierDecision(tier, reason, t2_matches=t2_matches, t3_matches=t3_matches)

    # ── Tier 3 ─────────────────────────────────────────────────────────────
    if source == SOURCE_FDA_WL and _tier_kw_any(
            blob, ["cgmp", "current good manufacturing practice"]):
        return _d("Tier 3", "wl_cgmp")
    if is_class_i:
        return _d("Tier 3", "recall_class_i")
    # 제외 도메인(QA Unrelated: 의료기기·식품·화장품·수의 등)은 위 강제 예외(Class I·FDA WL cGMP)
    # 외에는 키워드로 Tier 2/3 승격하지 않고 Tier 1 로 고정(handoff·통계 노이즈 방지).
    if qa_relevance == "Unrelated":
        return _d("Tier 1", "qa_unrelated")
    if osd_relevance == "Direct" and _tier_kw_any(
            blob, ["dissolution", "nitrosamine", "subpotent"]):
        return _d("Tier 3", "osd_direct_failure_mode")
    # 무균·바이오 치명적 단일 신호는 1개만 있어도 Tier 3 (floor)
    # 단, QA 관련성이 Unrelated(의료기기·식품 등 제외 도메인)인 항목은 승격하지 않는다.
    if qa_relevance != "Unrelated" and _tier_kw_any(blob, STERILE_BIO_TIER3_FLOOR):
        return _d("Tier 3", "sterile_bio_floor")
    if t3_matches >= 2:
        return _d("Tier 3", "t3_keywords")
    if is_fr_rule and t3_matches >= 1:
        return _d("Tier 3", "fr_rule_t3")

    # ── Tier 2 ─────────────────────────────────────────────────────────────
    if qa_relevance == "Likely":
        return _d("Tier 2", "qa_likely")
    if is_class_ii:
        return _d("Tier 2", "recall_class_ii")
    # Class 3/4·등급표기 없는 MHRA 의약품 알림. ★라벨을 `recall_class_ii` 와 **분리**한다 —
    # 원인이 다른 사건을 한 카운터에 합치면 나중에 지표가 움직였을 때 진단이 틀린다.
    if is_mhra_medicines_alert:
        return _d("Tier 2", "mhra_medicines_alert")
    if t2_matches >= 1:
        return _d("Tier 2", "t2_keywords")
    if osd_relevance == "Direct":
        return _d("Tier 2", "osd_direct")

    return _d("Tier 1", REASON_DEFAULT_FALLTHROUGH)


def compute_signal_tier(source: str, type_or_class: str, qa_relevance: str,
                        osd_relevance: str, *text_parts: str) -> str:
    """수집 항목의 Signal Tier (Tier 1/2/3) 1차 자동 분류.

    최종 판정은 Routine 에 위임하되, 고신호 항목을 우선 노출하기 위한 휴리스틱.
        Tier 3 — 즉시 검토 가치가 높은 강제조치/핵심 GMP 신호
        Tier 2 — GMP/품질 관련 신호
        Tier 1 — 기본 (기타)

    인자:
        source         : SOURCE_* 상수
        type_or_class  : Recall classification("Class I"…) / FR type("Rule"…) / 카테고리
        qa_relevance   : compute_relevance 결과 ("Likely" 등)
        osd_relevance  : compute_osd_relevance 결과 ("Direct" 등)
        text_parts     : 키워드 매칭 대상 텍스트 (제목·본문·카테고리 등)

    ⚠️ text_parts 의 첫 값은 제목이다(EMA·WHO 제목 바닥이 그것만 본다). 그 밖의 판정은
    `compute_signal_tier_detail` 과 같다. 이 래퍼는 `TIER_OBSERVER` 에 판정 근거를 기록만 한다
    (관측 실패가 수집을 죽이면 안 되므로 기록은 예외를 밖으로 내보내지 않는다).
    """
    decision = compute_signal_tier_detail(
        source, type_or_class, qa_relevance, osd_relevance, *text_parts)
    # EMA·WHO 품질 제목의 바닥(Tier 1 만 올린다). 식약처는 식품·의료기기 제외어를 함께 봐야 해서 `_mfds_tier` 가 한다.
    if (source in (SOURCE_EMA, SOURCE_WHO) and decision.tier == "Tier 1" and qa_relevance != "Unrelated"
            and agency_quality_title(source, text_parts[0] if text_parts else "")):
        decision = TierDecision("Tier 2", "agency_quality_title",
                                t2_matches=decision.t2_matches, t3_matches=decision.t3_matches)
    record_tier_decision(decision, source, " ".join(t for t in text_parts if t))
    return decision.tier


# tier 문자열 → 서열. "올리기만" 하는 재판정(FDA WL 본문 cGMP floor)이 대소를 비교할 때 쓴다.
_TIER_RANK: dict[str, int] = {"Tier 1": 1, "Tier 2": 2, "Tier 3": 3}

# FDA WL 본문 cGMP floor 를 적용할 발행 부서 — 인체 의약품/바이오(CDER·CBER)만.
# 식품·수의·담배 부서 서한은 본문에 "current good manufacturing practice" 가 있어도
# 그건 21 CFR 111(건강기능식품 GMP) 등 **다른 축**이라 제약 GMP 신호가 아니다
# (실측: Human Foods Program 의 'Dietary Supplement/New Drug/Misbranded' 서한이
#  전문 재판정에서 Tier 3 로 잘못 올라갔다).
_WL_BODY_CGMP_OFFICES: tuple[str, ...] = ("cder", "cber",
                                          "center for drug evaluation",
                                          "center for biologics evaluation")

_WL_BODY_CGMP_MARKERS: tuple[str, ...] = ("cgmp", "current good manufacturing practice")

# 제약 GMP 규정 본체(21 CFR 210/211) 인용. 'current good manufacturing practice' 라는
# **말**만으로는 부족하다 — FDA 는 조제(compounding) 면제 조항을 설명하는 **각주**에서도
# 그 문구를 쓴다(실측: 케타민 판매 사이트 3건이 §503A 각주만으로 Tier 3 로 오승격).
# 실제로 그 업체의 cGMP 위반을 다투는 편지는 예외 없이 규정 조항을 함께 건다.
_WL_BODY_CGMP_CFR_RE = re.compile(r"21\s+cfr\s+(?:parts?\s+)?21[01]")


def fda_wl_body_cgmp_floor(issuing_office: str, body: str) -> bool:
    """FDA WL **본문**이 제약 cGMP 위반을 다투는가(→ Tier 3 floor).

    왜 '전문 재판정'이 아니라 이 좁은 floor 인가 — 본문(6~24k자)을 일반 어휘층
    (`SIGNAL_TIER2_KEYWORDS` 등)에 통째로 먹이면 거의 모든 편지가 무언가에 걸린다.
    실측(WL 49건 전수)에서 전문 재판정은 13건을 올렸고 그 대부분이 `t2_keywords` 노이즈
    (텔레헬스 과대광고·미승인의약품 판매 서한)였다. 어휘층은 **짧은 인덱스 표제**용으로
    보정된 층이라 전문에 그대로 쓰면 안 된다([[grm-taxonomy-split-word-v6]] — 측정
    모집단이 결론의 한계).

    그래서 세 조건을 **모두** 요구한다:
      ① 발행 부서가 인체 의약품/바이오(CDER·CBER) — 식품 부서의 21 CFR 111 은 다른 축
      ② 본문에 cGMP 표현
      ③ 본문에 21 CFR 210/211 인용 — ②만으로는 조제 면제 각주에 걸린다

    이는 기존 `wl_cgmp` 규칙(인덱스 Subject 의 'CGMP/' 접두)과 **같은 판단 기준을 같은
    증거원에 한 겹 더** 적용하는 것이지, 새 어휘를 들이는 것이 아니다.

    실측 정밀도(49건 전수) — 승격 2건(R3 Medical·Fagron BV) 모두 본문에 "CGMP Violations"
    절이 실재. 오승격 0. 같은 표제·같은 부서의 Blue Horizon(CBER, 미허가 생물의약품)은
    본문에 cGMP 가 없어 Tier 1 유지 = 표제가 아니라 내용으로 가른다는 증거.
    """
    if not body:
        return False
    office_lc = (issuing_office or "").lower()
    if not any(tok in office_lc for tok in _WL_BODY_CGMP_OFFICES):
        return False
    body_lc = body.lower()
    if not _tier_kw_any(body_lc, list(_WL_BODY_CGMP_MARKERS)):
        return False
    return _WL_BODY_CGMP_CFR_RE.search(body_lc) is not None


def record_tier_decision(decision: TierDecision, source: str, blob: str) -> None:
    """`TIER_OBSERVER` 기록 1회. **판정당 정확히 한 번만** 부르라.

    두 번 세면 `default_fallthrough`·근접미스 카운트가 부풀어, 어휘 공백을 잡으라고 만든
    계기가 도리어 못 믿을 값이 된다([[grm-tier-observability]] — 측정 코퍼스가 결론을 정한다).
    그래서 2단 판정(1차=인덱스 행 · 2차=본문)을 하는 FDA WL 경로는 `compute_signal_tier`
    (기록 포함 래퍼) 대신 순수 `compute_signal_tier_detail` 로 두 번 판정한 뒤,
    **이긴 판정 하나만** 이 함수로 기록한다.
    """
    try:
        TIER_OBSERVER.record(decision, source, blob)
    except Exception:  # noqa: BLE001 — 관측은 부수기능. 절대 수집을 중단시키지 않는다.
        pass


# ─────────────────────────────────────────────────────────────────────────────
# 날짜 유틸
# ─────────────────────────────────────────────────────────────────────────────


def _safe_date_iso(value: str, context: str = "") -> str:
    """날짜 문자열 검증 후 YYYY-MM-DD 반환. 실패 시 "" 반환 + WARN 로그.

    지원 포맷:
        - YYYY-MM-DD (ISO 8601)
        - YYYYMMDD   (OpenFDA report_date 형식) → 자동 변환
    """
    if not value:
        return ""
    # YYYYMMDD → YYYY-MM-DD
    if len(value) == 8 and value.isdigit():
        value = f"{value[0:4]}-{value[4:6]}-{value[6:8]}"
    try:
        datetime.fromisoformat(value)
        return value
    except ValueError:
        log("WARN", f"날짜 파싱 실패 (context={context}): {value!r} → 빈 문자열 처리")
        return ""


# ─────────────────────────────────────────────────────────────────────────────


def collect_federal_register(start: date, end: date) -> tuple[list[IntakeItem], str | None]:
    """FDA Federal Register 문서 지난 7 일 전수 수집 (pagination 처리)."""
    params: dict[str, Any] = {
        "conditions[agencies][]": "food-and-drug-administration",
        "conditions[publication_date][gte]": start.isoformat(),
        "conditions[publication_date][lte]": end.isoformat(),
        "per_page": FR_PER_PAGE,
        "order": "newest",
        "fields[]": list(FR_FIELDS),
    }
    api_query_url = FR_API_BASE + "?" + urllib.parse.urlencode(params, doseq=True)
    log("INFO", f"FR API 호출: {api_query_url}")

    items: list[IntakeItem] = []
    next_url: str | None = api_query_url
    page_count = 0
    try:
        while next_url:
            page_count += 1
            if page_count > 10:
                msg = (f"FR pagination 10페이지 상한 초과 — truncated "
                       f"(수집 {len(items)}건, 이후 항목 누락 가능)")
                log("WARN", msg)
                return items, msg   # fr_error=True 로 집계됨
            data = http_get_json(next_url)
            results = data.get("results", []) or []
            log("INFO", f"FR page {page_count}: {len(results)} 건")
            for r in results:
                items.append(_fr_to_item(r, api_query_url))
            next_url = data.get("next_page_url")
        return items, None
    except Exception as e:
        log("ERROR", f"FR 수집 실패: {e}")
        return items, str(e)


def fr_title_floor(decision: TierDecision, title: str, relevance: str) -> TierDecision:
    """연방관보 품질 제목의 Tier 2 바닥. Tier 1 만 올리고, 제외 도메인(Unrelated)과 내리는 일은 없다."""
    if decision.tier != "Tier 1" or relevance == "Unrelated" or not fr_quality_title(title):
        return decision
    return TierDecision("Tier 2", "fr_quality_title",
                        t2_matches=decision.t2_matches, t3_matches=decision.t3_matches)


def _fr_to_item(r: dict[str, Any], api_query_url: str) -> IntakeItem:
    doc_id = str(r.get("document_number") or "").strip()
    title = (r.get("title") or "").strip()
    pub = _safe_date_iso((r.get("publication_date") or "").strip(),
                         context=f"FR/{doc_id}")
    html_url = (r.get("html_url") or "").strip()
    doc_type = (r.get("type") or "").strip()
    abstract = (r.get("abstract") or "").strip()
    comments_close = _safe_date_iso((r.get("comments_close_on") or "").strip(),
                                    context=f"FR/{doc_id}/comments_close")
    if comments_close and pub and comments_close <= pub:
        # [2026-12-24] 의견 기간 연장·재개 공고는 API 가 원래 공고의 게재일을 마감일로 준다(2026-12937·15429·24021),
        # '언제든 의견' 공고는 게재일과 같은 날을 준다(2026-17229). 게재일 이전·당일 마감은 믿지 않고 비운다.
        comments_close = ""

    relevance = compute_document_relevance(title, abstract, doc_type)
    decision = fr_title_floor(
        compute_signal_tier_detail(SOURCE_FR, doc_type, relevance, "N/A", title, abstract, doc_type),
        title, relevance)
    record_tier_decision(decision, SOURCE_FR, " ".join(t for t in (title, abstract, doc_type) if t))
    tier = decision.tier

    return IntakeItem(
        source=SOURCE_FR,
        document_id=doc_id,
        date_iso=pub,
        headline=title,
        official_url=html_url,
        type_or_class=doc_type,
        body=abstract,
        comments_close_iso=comments_close,
        api_query=api_query_url,
        qa_relevance=relevance,
        # FR 항목은 OSD Relevance 분류 대상 아님
        osd_relevance="N/A",
        signal_tier=tier,
        raw_payload=r,
    )


# ─────────────────────────────────────────────────────────────────────────────
# OpenFDA Recall 수집
# ─────────────────────────────────────────────────────────────────────────────


LAST_CAP_HEALTH: dict[str, dict[str, Any]] = {}


def _record_cap(stats: CollectionStats, label: str, health: dict[str, Any],
                window: tuple[date, date] | None = None) -> None:
    """상한 기록(N4-1). window·상한 밖 문서 번호는 이월 대기열(N4-2, collect_backlog)이 쓴다."""
    if "cap_hit" in health:
        rec = {key: health[key] for key in ("source_total", "fetched", "cap_hit", "cap_warning")}
        if window is not None:
            rec["window"] = [window[0].isoformat(), window[1].isoformat()]
        for key in ("overflow_ids", "overflow_urls"):
            if health.get(key):
                rec[key] = health[key]
        stats.collection_caps[label] = rec


def collect_openfda_recalls(start: date, end: date,
                            api_key: str | None) -> tuple[list[IntakeItem], str | None]:
    """OpenFDA Drug Enforcement 항목 수집. report_date 는 지연 일괄 공개되므로
    호출부는 기본 7 일이 아닌 enforcement 윈도우(지연공개 대응, MFDS_ENFORCEMENT_WINDOW_DAYS)
    를 start 로 넘긴다."""
    search = f"report_date:[{start.strftime('%Y%m%d')}+TO+{end.strftime('%Y%m%d')}]"
    items: list[IntakeItem] = []
    skip = 0
    fetched = 0
    source_total = None
    cap_hit = False
    api_query_url_for_log: str | None = None
    try:
        while True:
            params = [
                ("search", search),
                ("limit", str(OPENFDA_LIMIT)),
                ("skip", str(skip)),
            ]
            if api_key:
                params.append(("api_key", api_key))
            url = OPENFDA_API_BASE + "?" + urllib.parse.urlencode(params, safe=":[]+")
            if api_query_url_for_log is None:
                # api_key 는 로그·Notion 저장에서 마스킹
                api_query_url_for_log = _mask_api_key(url)
                log("INFO", f"OpenFDA 호출: {api_query_url_for_log}")
            try:
                data = http_get_json(url)
            except HTTPClientError as e:
                # OpenFDA 는 해당 기간 결과 0건일 때 404 를 반환하는 것이 관행
                if e.status_code == 404:
                    if skip == 0:
                        source_total = 0
                    log("INFO", "OpenFDA 404 (해당 기간 결과 0건) — 정상 종료")
                    return items, None
                # 404 외 4xx (401, 403 등) 는 실제 에러로 처리
                raise RuntimeError(str(e)) from e
            results = data.get("results", []) or []
            fetched += len(results)
            meta = data.get("meta", {}).get("results", {}) or {}
            meta_total = meta.get("total", 0)
            if "total" in meta:
                source_total = parse_int_safe(meta_total, None)
            log("INFO", f"OpenFDA skip={skip}: {len(results)} 건 (total {meta_total})")
            for r in results:
                items.append(_recall_to_item(r, api_query_url_for_log or url))
            skip += len(results)
            if not results or skip >= meta_total:
                break
            if skip >= OPENFDA_MAX_TOTAL:
                cap_hit = True
                msg = (f"OpenFDA OPENFDA_MAX_TOTAL({OPENFDA_MAX_TOTAL}) 상한 초과 — truncated "
                       f"(수집 {len(items)}건, meta.total={meta_total}, 이후 항목 누락 가능)")
                log("WARN", msg)
                return items, msg   # recall_truncated=True 로 집계됨
        return items, None
    except Exception as e:
        log("ERROR", f"OpenFDA 수집 실패: {e}")
        return items, str(e)
    finally:
        LAST_CAP_HEALTH["recall"] = cap_health("OpenFDA 회수", source_total, fetched, cap_hit=cap_hit)


def _mask_api_key(url: str) -> str:
    return re.sub(r"(api_key=)[^&]+", r"\1***REDACTED***", url)


# OpenFDA 가 회수 번호 자리에 넣는 "값 없음" 표기. 이런 번호를 그대로 document_id 로 쓰면
# 서로 다른 회수가 `OpenFDA Recall::N/A` 하나로 합쳐지고, 빈 번호는 insert_items 에서 통째로
# 건너뛴다(2026-11-07 수집 완전성 진단).
_RECALL_NUMBER_PLACEHOLDERS = frozenset({"", "n/a", "na", "none", "null", "unknown", "-", "--"})
# 대체 키를 이루는 원천 필드 — 한 사건(event_id) 안에서도 제품·lot(code_info)별 레코드가
# 따로 오므로 둘 다 넣는다. 순서·구성을 바꾸면 이미 적재된 대체 키 행이 다시 들어온다(중복).
_RECALL_FALLBACK_KEY_FIELDS = ("event_id", "product_description", "code_info",
                               "recalling_firm", "report_date", "recall_initiation_date")


def recall_document_id(r: dict[str, Any]) -> str:
    """OpenFDA 회수 레코드의 document_id. 정상 회수 번호는 그대로(기존 행과 같은 키).

    번호가 비었거나 "N/A" 류면 원천 필드 해시로 `recall-fb-<16hex>` 를 만든다. 접두사는
    FDA 회수 번호 형식(`D-0123-2026`)과 겹칠 수 없어 기존 Notion 행과 충돌하지 않는다.
    원천 필드가 전부 비었으면 빈 문자열(→ 종전처럼 장부에 missing_document_id 로 남는다)."""
    recall_number = str(r.get("recall_number") or "").strip()
    if recall_number.lower() not in _RECALL_NUMBER_PLACEHOLDERS:
        return recall_number
    parts = [re.sub(r"\s+", " ", str(r.get(k) or "")).strip().lower()
             for k in _RECALL_FALLBACK_KEY_FIELDS]
    if not any(parts):
        return ""
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"recall-fb-{digest}"


_FIRM_SUFFIX_RE = re.compile(r",|\b(?:llc|l\.l\.c\.|inc|ltd|corp|co)\b\.?", re.I)


def _strip_firm_name(text: str, firm: str) -> str:
    """업체 이름(법인 접미 앞 본이름 포함)을 글에서 지운다. 너무 짧은 이름은 지우지 않는다."""
    core = _FIRM_SUFFIX_RE.split(firm, maxsplit=1)[0].strip()
    for name in sorted({firm.strip(), core}, key=len, reverse=True):
        if len(name) >= 4:
            text = re.sub(re.escape(name), " ", text, flags=re.I)
    return text


def recall_relevance(product: str, reason: str, firm: str, distribution: str, product_type: str) -> str:
    """OpenFDA 의약품 회수의 관련도. 업체 **이름**에 든 낱말로는 버리지 않는다.

    [2026-12-24] 'Spectra Medical Devices, LLC'(리도카인 주사 무균 보증 결여, D-0554-2026)·'Advanced Cosmetic
    Research Laboratories'(벤조일퍼옥사이드 CGMP 일탈, D-0184-2027)가 이름의 Medical Devices·Cosmetic 때문에
    Unrelated 가 됐다. 업체 이름은 제품 설명(Distributed by …)에도 들어 있어 칸 하나만 빼서는 안 된다.
    종전 판정이 Unrelated 일 때만 이름을 지우고 다시 본다 — 새로 버려지는 회수는 생기지 않는다.
    """
    verdict = compute_document_relevance(product, reason, firm, distribution, product_type)
    if verdict != "Unrelated" or not firm.strip():
        return verdict
    parts = [_strip_firm_name(t, firm) for t in (product, reason, distribution, product_type)]
    retry = compute_document_relevance(*parts)
    return retry if retry != "Unrelated" else verdict


def _recall_to_item(r: dict[str, Any], api_query_url: str) -> IntakeItem:
    recall_number = recall_document_id(r)
    classification = (r.get("classification") or "").strip()
    product = (r.get("product_description") or "").strip()
    reason = (r.get("reason_for_recall") or "").strip()
    firm = (r.get("recalling_firm") or "").strip()
    distribution = (r.get("distribution_pattern") or "").strip()
    report_date_raw = (r.get("report_date") or "").strip()  # YYYYMMDD
    product_type = (r.get("product_type") or "").strip()

    # report_date YYYYMMDD → YYYY-MM-DD (_safe_date_iso 가 변환 + 검증 처리)
    date_iso = _safe_date_iso(report_date_raw, context=f"Recall/{recall_number}")

    headline = product or firm or recall_number
    relevance = recall_relevance(product, reason, firm, distribution, product_type)
    osd_rel = compute_osd_relevance(r)
    tier = compute_signal_tier(SOURCE_RECALL, classification, relevance, osd_rel,
                               product, reason, firm, distribution, product_type)

    return IntakeItem(
        source=SOURCE_RECALL,
        document_id=recall_number,
        date_iso=date_iso,
        headline=headline,
        official_url=FDA_RECALLS_L2,  # OpenFDA 는 항목별 URL 부재 — L2 고정
        type_or_class=classification,
        firm=firm,
        body=reason,
        distribution=distribution,
        api_query=api_query_url,
        qa_relevance=relevance,
        osd_relevance=osd_rel,
        signal_tier=tier,
        raw_payload=r,
    )


# ─────────────────────────────────────────────────────────────────────────────
# RSS 수집기 제네릭 (배치6 Phase3) — EMA · MHRA · PIC/S · ECA
# ─────────────────────────────────────────────────────────────────────────────
# 4종 RSS/Atom 수집기의 공통 골격(fetch 루프·윈도우 필터·doc_id·relevance·tier·IntakeItem
# 조립)을 collect_rss_feed(spec) 하나로 통합한다. 소스별로 상이한 부분(피드 목록·item 반복자·
# 필드 추출·raw_payload·type_or_class·source_type)만 RssFeedSpec + per-source extractor 로
# 분리했다. **extractor 는 기존 각 수집기의 추출 로직을 그대로 옮긴 것**이라 doc_id/dedup 키를
# 포함한 산출 IntakeItem 이 입력과 무관하게 byte 동일하다(전면 재적재 방지 절대선).
#
# 새 RSS 소스 추가: extractor 1개 + RssFeedSpec 1개 + 얇은 공개 함수 1개.


@dataclass(frozen=True)
class _RssItemFields:
    """추출기가 반환하는 정규화 필드(수집기 공통 tail 이 IntakeItem 으로 조립)."""
    title: str
    link: str
    date_iso: str
    description: str
    category: str          # raw category (uses_category=True 소스만 relevance/tier 에 사용)
    type_or_class: str     # == compute_signal_tier 의 context 인자 (4종 모두 동일값)
    guid: str
    raw_payload: dict[str, Any]


@dataclass(frozen=True)
class RssFeedSpec:
    source: str            # SOURCE_* (doc_id/dedup 키의 일부)
    source_type: str       # SRC_TYPE_*
    label: str             # 로그 라벨 ("EMA RSS" 등)
    feeds: tuple[tuple[str, str], ...]       # (feed_name, url) — 단일피드는 1항
    iter_items: Callable[[ET.Element], list[ET.Element]]
    extract: Callable[[ET.Element, str, str], "_RssItemFields"]
    uses_category: bool = False       # relevance/tier 에 category 전달(EMA·MHRA)
    accumulate_errors: bool = False   # 멀티피드 누적(EMA); False=첫 실패 즉시 반환
    http_silent: bool = False         # HTTPClientError 를 경고없이 skip(ECA Expert Secondary)
    # 윈도우 통과 후 category 등으로 항목을 걸러내는 선택 훅(예: MHRA alerts 에서 의료기기
    # FSN 을 버리고 의약품 회수/결함만 채택). None(기본)이면 전건 채택 — 기존 4종 스펙은
    # 이 필드 미지정이라 산출 IntakeItem 이 byte 동일하게 유지된다.
    keep_item: Callable[["_RssItemFields"], bool] | None = None
    # keep_item 이 버린 항목을 제외 장부에 남길 때의 사유 코드(원천 대조 감시가 '의도적 제외'로 센다).
    # 규칙 버전은 keep_item 함수의 AST 지문 — 키워드가 바뀌면 그 항목은 다시 판정된다.
    exclude_reason: str = "keep_item_rejected"


# ── [기사 permalink 2차 dedup 2026-08-24] ────────────────────────────────────
# `official_url` 이 **기사 하나를 가리키는 permalink** 인 소스만. 여기 든 소스는
# doc_id 외에 정규화 URL 로도 중복을 막는다(`canonical_url_key`).
#
# ⛔ **넓히기 전에 반드시 실측하라 — 잘못 넣으면 그 소스가 통째로 사라진다.**
# `official_url` 을 **공용 목록/API 주소**로 쓰는 소스가 있고, 그런 소스에 이 dedup 을 걸면
# 두 번째 행부터 전부 "중복"이 되어 수집이 사실상 0 이 된다. 2026-08-24 전수 실측:
#     MFDS           1,760행 / 고유 URL   27  ← 공용 목록 URL. 넣으면 98.5% 유실
#     OpenFDA Recall   120행 / 고유 URL    1  ← API 엔드포인트. 넣으면 99.2% 유실
#     EMA               46행 / 고유 URL   43  ← 3건은 **문서 개정**(같은 PDF 재발행)이라
#                                              중복이 아니다 — 지우면 개정 신호가 죽는다
#     ECA Academy      126행 / 고유 URL   75  ← 진짜 중복 40.5%(간격 1~2일이 압도적)
#     ISPE              19행 / 고유 URL   19  ← 현재 중복 0. ECA 와 동일한 기사 permalink
#                                              구조라 예방적으로 포함(동작 변화 없음)
# 나머지(FDA WL·483·HC·PIC/S·MHRA·EU NCR)는 실측 중복 0 이라 손대지 않는다.
_CANONICAL_URL_DEDUP_SOURCES = frozenset({SOURCE_ECA, SOURCE_ISPE})


_RSS_RULE_VERSION_CACHE: dict[str, str] = {}


def _rss_exclusion_rule_version(keep_item: Callable[..., bool]) -> str:
    """keep_item 판정 함수(+ 그 함수가 읽는 키워드·정규식)의 AST 지문."""
    name = getattr(keep_item, "__name__", "")
    if name not in _RSS_RULE_VERSION_CACHE:
        _RSS_RULE_VERSION_CACHE[name] = _xl.rule_fingerprint(
            (name,), ("collect_intake", "grm_taxonomy"))
    return _RSS_RULE_VERSION_CACHE[name]


def _record_rss_exclusion(spec: "RssFeedSpec", doc_id: str, f: "_RssItemFields") -> None:
    """keep_item 이 버린 RSS 항목 한 건을 제외 장부에. document_id 는 수집됐다면 쓸 키와 같다."""
    if spec.keep_item is None:
        return
    _xl.record(source=spec.source, document_id=doc_id, official_url=f.link, title=f.title,
               published_date=f.date_iso, reason_code=spec.exclude_reason,
               rule_version=_rss_exclusion_rule_version(spec.keep_item),
               basis=_xl.BASIS_METADATA)


def collect_rss_feed(spec: RssFeedSpec, start: date,
                     end: date, *, health: dict[str, Any] | None = None
                     ) -> tuple[list[IntakeItem], str | None]:
    """RssFeedSpec 하나로 RSS/Atom 피드를 수집해 IntakeItem 리스트를 반환한다(배치6 Phase3)."""
    items: list[IntakeItem] = []
    errors: list[str] = []
    feed_total = 0
    for feed_name, feed_url in spec.feeds:
        if spec.accumulate_errors:
            log("INFO", f"{spec.label} 수집: {feed_name} ({feed_url})")
        else:
            log("INFO", f"{spec.label} 수집: {feed_url}")
        try:
            root = http_get_xml(feed_url)
        except Exception as e:
            # http_silent(ECA Expert Secondary) 은 HTTPClientError 만 경고 없이 skip.
            # 그 외에는 HTTPClientError 를 일반 예외와 동일 처리해야 한다 — 원 EMA 수집기가
            # HTTPClientError 를 bare ``except Exception`` 로 잡아 accumulate+continue 했기
            # 때문(멀티피드 소스에서 한 피드의 4xx/429 가 나머지 피드를 죽이면 안 됨).
            if spec.http_silent and isinstance(e, HTTPClientError):
                # Expert Secondary: 403/404 는 경고 없이 넘어감
                log("INFO", f"{spec.label} HTTP {e.status_code} — 건너뜀 (Expert Secondary 정책)")
                return [], None
            if spec.accumulate_errors:
                msg = f"{spec.label} '{feed_name}' 실패: {e}"
                log("WARN", msg)
                errors.append(msg)
                continue
            log("WARN", f"{spec.label} 실패: {e}")
            return [], str(e)

        for el in spec.iter_items(root):
            feed_total += 1
            f = spec.extract(el, feed_name, feed_url)
            if not _within_window(f.date_iso, start, end):
                continue
            doc_id = _stable_doc_id(spec.source, f.title, f.link, f.date_iso)
            if spec.keep_item is not None and not spec.keep_item(f):
                _record_rss_exclusion(spec, doc_id, f)
                continue
            if spec.uses_category:
                relevance = compute_document_relevance(f.title, f.description, f.category)
                tier = compute_signal_tier(spec.source, f.type_or_class, relevance,
                                           "N/A", f.title, f.description, f.category)
            else:
                relevance = compute_document_relevance(f.title, f.description)
                tier = compute_signal_tier(spec.source, f.type_or_class, relevance,
                                           "N/A", f.title, f.description)
            items.append(IntakeItem(
                source=spec.source,
                document_id=doc_id,
                date_iso=f.date_iso,
                headline=f.title,
                official_url=f.link,
                type_or_class=f.type_or_class,
                body=f.description,
                api_query=feed_url,
                qa_relevance=relevance,
                osd_relevance="N/A",
                source_type=spec.source_type,
                signal_tier=tier,
                raw_payload=f.raw_payload,
            ))

    if health is not None and not errors:
        health["source_total"] = feed_total
    if spec.accumulate_errors:
        # 오류가 있어도 다른 피드에서 수집한 항목은 반환 (graceful degradation)
        log("INFO", f"{spec.label} 수집 완료: {len(items)}건 (errors={len(errors)})")
        return items, ("; ".join(errors) if errors else None)
    log("INFO", f"{spec.label} 수집 완료: {len(items)}건")
    return items, None


def _rss2_or_atom_items(root: ET.Element) -> list[ET.Element]:
    """ECA: RSS 2.0 우선, 비면 Atom 폴백."""
    rss_items = _rss2_items_from_root(root)
    if not rss_items:
        rss_items = _atom_entries_from_root(root)
    return rss_items


def _extract_ema(el: ET.Element, feed_name: str, feed_url: str) -> _RssItemFields:
    title = _rss_text(el.find("title"))
    link  = _rss_text(el.find("link"))
    # <link> 가 CDATA 로 감싸진 경우 텍스트에 없고 tail 에 있을 수 있음
    if not link:
        link_el = el.find("link")
        if link_el is not None:
            link = (link_el.tail or "").strip()
    pub_raw = _rss_text(el.find("pubDate")) or _rss_text(el.find("pubdate"))
    # EMA 피드에 따라 dc:date 를 fallback 으로 사용
    if not pub_raw:
        dc_date = _rss_find(el, f"{{{_NS_DC}}}date", f"{{{_NS_DCTERMS}}}modified")
        pub_raw = _rss_text(dc_date)
    date_iso = _parse_rss2_date(pub_raw) if pub_raw else ""
    # dc:date 가 Atom 형식인 경우 재시도
    if not date_iso and pub_raw:
        date_iso = _parse_atom_date(pub_raw)
    description = _rss_text(el.find("description"))
    category_el = el.find("category")
    category = _rss_text(category_el)
    guid_el = el.find("guid")
    guid = _rss_text(guid_el) or link
    return _RssItemFields(
        title=title, link=link, date_iso=date_iso, description=description,
        category=category, type_or_class=category or feed_name, guid=guid,
        raw_payload={
            "feed": feed_name,
            "title": title,
            "link": link,
            "pubDate": pub_raw,
            "description": description,
            "category": category,
            "guid": guid,
        },
    )


def _extract_mhra(entry: ET.Element, feed_name: str, feed_url: str) -> _RssItemFields:
    title   = _atom_text(entry, "title")
    link    = _atom_link(entry)
    # Atom: <updated> 또는 <published>
    pub_raw = (
        _rss_text(entry.find(f"{{{_NS_ATOM}}}published"))
        or _rss_text(entry.find(f"{{{_NS_ATOM}}}updated"))
        or _rss_text(entry.find("published"))
        or _rss_text(entry.find("updated"))
    )
    date_iso = _parse_atom_date(pub_raw)
    summary  = _atom_text(entry, "summary") or _atom_text(entry, "content")
    cat_el = _rss_find(entry, f"{{{_NS_ATOM}}}category", "category")
    category = (cat_el.get("term", "") if cat_el is not None else "").strip()
    id_el = _rss_find(entry, f"{{{_NS_ATOM}}}id", "id")
    guid  = _rss_text(id_el) or link
    return _RssItemFields(
        title=title, link=link, date_iso=date_iso, description=summary,
        category=category, type_or_class=category or "Blog", guid=guid,
        raw_payload={
            "title": title, "link": link,
            "published": pub_raw, "summary": summary,
            "category": category, "id": guid,
        },
    )


# gov.uk drug-device-alerts 는 의약품 회수/결함과 의료기기 경보(FSN)가 한 피드에 섞여 있다.
# category term 이 의약품(medicine) 회수/결함인 항목만 채택하고, 순수 의료기기 경보(Field
# Safety Notice·Device)와 월간 Safety Roundup 요약은 버린다(감사 목표=의약품 회수 누락 차단).
_MHRA_ALERT_KEEP_RE = re.compile(r"medicines?\s+(recall|defect)", re.I)
_MHRA_ALERT_DROP_RE = re.compile(r"field\s+safety|device|safety\s+roundup", re.I)


def _is_mhra_medicines_alert(f: "_RssItemFields") -> bool:
    """의약품 회수/결함만 True. category term 우선, 없으면 제목으로 판별."""
    haystack = f"{f.category} {f.title}"
    if _MHRA_ALERT_KEEP_RE.search(haystack):
        return True
    # category 가 명시적 device/FSN/roundup 이면 확실히 제외
    if _MHRA_ALERT_DROP_RE.search(haystack):
        return False
    # 애매하면 제외(과수집보다 정밀도 우선 — 회수 category 는 항상 "... Medicines Recall" 형식)
    return False


# MHRA 알림 제목은 "Class N Medicines Recall/Defect Notification: <업체>, <제품>, <참조>" 형식이
# 안정적이다("UPDATE: " 접두가 붙는 경우도 있어 제목 처음에 고정하지 않는다).
_MHRA_ALERT_CLASS_RE = re.compile(
    r"\bClass\s+(\d+)\s+(Medicines?\s+(?:Recall|Defect\s+Notification))", re.I)


def _mhra_alert_type_or_class(title: str, category: str = "") -> str:
    """MHRA 알림의 `type_or_class` — **심각도 등급을 담아서** 돌려준다.

    ★2026-08-27 정정 — 원래 이 자리는 `category or "Medicines Recall"` 이었고 주석은
    category 가 "Class 2 Medicines Recall" 이라고 적어 뒀다. 그런데 gov.uk drug-device-alerts
    Atom 은 **`<category>` 자체를 내보내지 않는다**(전건 실측: 의약품 엔트리 7건 모두 없음).
    즉 등급은 늘 리터럴 폴백에 덮여 사라졌고, 그 여파가 두 곳이었다:
      ① tier 엔진이 등급을 못 읽어 **키워드 매칭에만 의존**했다(openFDA 는 Class I/II 를 직접
         본다). 실측 6건은 Class 2→Tier 2 · Class 4→Tier 1 로 결과가 타당해 보였지만 그건
         본문 어휘가 우연히 갈라준 것이라, 어휘가 바뀌면 Class 2 가 조용히 Tier 1 로 떨어진다.
      ② `card_scaffold._w2_extra_mhra_recall` 이 여기서 `Class N` 을 뽑아 카드 W2 표에 "Class"
         행을 넣게 돼 있는데, 값이 없어 **그 행이 한 번도 렌더되지 않았다**.
    등급은 제목에 늘 있으므로 제목에서 뽑는다. 못 뽑으면 종전 리터럴로 폴백(behavior 불변)."""
    if category:
        return category
    m = _MHRA_ALERT_CLASS_RE.search(title or "")
    if m:
        return f"Class {m.group(1)} {m.group(2)}"
    return "Medicines Recall"


def _mhra_alert_class_number(type_or_class: str) -> int:
    """MHRA 알림 등급(1~4). 없으면 0. ★MHRA 는 **아라비아 숫자**를 쓴다 — openFDA 의 로마자
    정규식(`\bclass i\b`)에는 구조적으로 걸리지 않으므로 별도 파서가 필요하다."""
    m = re.search(r"\bclass\s+(\d+)\b", (type_or_class or ""), re.I)
    return int(m.group(1)) if m else 0


def _extract_mhra_alert(entry: ET.Element, feed_name: str, feed_url: str) -> _RssItemFields:
    # gov.uk finder Atom 은 MHRA Inspectorate 블로그와 동일한 Atom 구조라 _extract_mhra 를
    # 재사용하되, type_or_class 에 등급을 담아 Recall 성격을 신호한다(블로그의 "Blog" 과 구분).
    f = _extract_mhra(entry, feed_name, feed_url)
    return _RssItemFields(
        title=f.title, link=f.link, date_iso=f.date_iso, description=f.description,
        category=f.category,
        type_or_class=_mhra_alert_type_or_class(f.title, f.category),
        guid=f.guid, raw_payload=f.raw_payload,
    )


def _extract_pics(el: ET.Element, feed_name: str, feed_url: str) -> _RssItemFields:
    title   = _rss_text(el.find("title"))
    link    = _rss_text(el.find("link"))
    pub_raw = _rss_text(el.find("pubDate")) or _rss_text(el.find("pubdate"))
    date_iso = _parse_rss2_date(pub_raw) if pub_raw else ""
    description = _rss_text(el.find("description"))
    guid_el = el.find("guid")
    guid    = _rss_text(guid_el) or link
    return _RssItemFields(
        title=title, link=link, date_iso=date_iso, description=description,
        category="", type_or_class="PIC/S", guid=guid,
        raw_payload={
            "title": title, "link": link,
            "pubDate": pub_raw, "description": description, "guid": guid,
        },
    )


def _extract_eca(el: ET.Element, feed_name: str, feed_url: str) -> _RssItemFields:
    # RSS 2.0 태그 우선, Atom 폴백
    title = (
        _rss_text(el.find("title"))
        or _atom_text(el, "title")
    )
    link = (
        _rss_text(el.find("link"))
        or _atom_link(el)
    )
    pub_raw = (
        _rss_text(el.find("pubDate"))
        or _rss_text(el.find("pubdate"))
        or _rss_text(el.find(f"{{{_NS_ATOM}}}published"))
        or _rss_text(el.find("published"))
    )
    date_iso = (
        _parse_rss2_date(pub_raw) if pub_raw
        else _parse_atom_date(pub_raw)
    )
    description = (
        _rss_text(el.find("description"))
        or _atom_text(el, "summary")
    )
    guid_el = el.find("guid")
    guid    = _rss_text(guid_el) or link
    return _RssItemFields(
        title=title, link=link, date_iso=date_iso, description=description,
        category="", type_or_class="GMP News", guid=guid,
        raw_payload={
            "title": title, "link": link,
            "pubDate": pub_raw, "description": description, "guid": guid,
        },
    )


# [전문지 브리핑 소스확장 2026-07-13] ISPE iSpeak(Drupal) RSS teaser <description> 정제.
# 실측 구조: 저자 span·<time>·story-type div("iSpeak Blog")·<h1> 제목 중복·배너 <img> 가
# 섞인 노드 teaser HTML 전체이며, 실제 요약문은 field--name-field-description div 안에 있다.
_ISPE_FIELD_DESCRIPTION_RE = re.compile(
    r'(?is)<div[^>]*class="[^"]*field--name-field-description[^"]*"[^>]*>(.*?)</div>'
)


def _ispe_teaser_text(html: str) -> str:
    """ISPE Drupal teaser HTML → 정제 요약 텍스트(≤800자, 순수 함수·무의존).

    1) field--name-field-description div 내부 텍스트를 regex 로 우선 추출(dotall·태그
       제거·`_html_unescape`·공백 collapse) — 실제 요약문 위치.
    2) 미발견 시 전체에서 태그 제거 후 정제하는 폴백. 저자명/날짜/story-type("iSpeak
       Blog")/제목 중복이 앞쪽에 섞일 수 있으나, 이 폴백 경로는 완벽 제거를 시도하지
       않는다(보수적·결정론 우선) — 800자 절단으로 노이즈 비중을 낮춘다.
    """
    text = html or ""
    m = _ISPE_FIELD_DESCRIPTION_RE.search(text)
    if m:
        inner = re.sub(r"(?s)<[^>]+>", " ", m.group(1))
        inner = _html_unescape(inner)
        inner = re.sub(r"\s+", " ", inner).strip()
        if inner:
            return inner[:800].strip()
    fallback = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    fallback = re.sub(r"(?s)<[^>]+>", " ", fallback)
    fallback = _html_unescape(fallback)
    fallback = re.sub(r"\s+", " ", fallback).strip()
    return fallback[:800].strip()


def _extract_ispe(el: ET.Element, feed_name: str, feed_url: str) -> _RssItemFields:
    # RSS 2.0 태그 우선, Atom 폴백(_extract_eca 와 동형 — ISPE 는 실측상 RSS2 전용이나
    # 방어적으로 동일 패턴 유지).
    title = (
        _rss_text(el.find("title"))
        or _atom_text(el, "title")
    )
    link = (
        _rss_text(el.find("link"))
        or _atom_link(el)
    )
    pub_raw = (
        _rss_text(el.find("pubDate"))
        or _rss_text(el.find("pubdate"))
        or _rss_text(el.find(f"{{{_NS_ATOM}}}published"))
        or _rss_text(el.find("published"))
    )
    date_iso = (
        _parse_rss2_date(pub_raw) if pub_raw
        else _parse_atom_date(pub_raw)
    )
    description_raw = (
        _rss_text(el.find("description"))
        or _atom_text(el, "summary")
    )
    description = _ispe_teaser_text(description_raw)
    guid_el = el.find("guid")
    guid    = _rss_text(guid_el) or link
    return _RssItemFields(
        title=title, link=link, date_iso=date_iso, description=description,
        category="", type_or_class="GMP News", guid=guid,
        raw_payload={
            "title": title, "link": link,
            "pubDate": pub_raw, "description": description, "guid": guid,
        },
    )


def _is_ispe_gmp_relevant(f: _RssItemFields) -> bool:
    """ISPE iSpeak keep_item — 협회 홍보성 항목(Board of Directors 후보 소개·Member
    Spotlight·Affiliate 소식·컨퍼런스 홍보 등, 실측 약 55%)을 걸러내고 GMP/품질 관련
    항목(water system GMP·batch disposition·GxP validation·Part 11 audit trail·QRM 등,
    약 45%)만 채택한다.

    새 키워드 리스트를 발명하지 않고 grm_taxonomy.compute_relevance 어휘를 그대로
    재사용한다(어휘 단일원천). MHRA alert keep_item(_is_mhra_medicines_alert) 선례와
    동일 철학으로 정밀도를 우선 — Board 후보/Member Spotlight 류는 카테고리 키워드
    미매칭 → "Pending" 판정 → 탈락.
    """
    return compute_document_relevance(f.title, f.description) in ("Likely", "Possible")


_EMA_FEED_SPEC = RssFeedSpec(
    source=SOURCE_EMA, source_type=SRC_TYPE_OFFICIAL_API, label="EMA RSS",
    feeds=tuple(EMA_RSS_FEEDS.items()),
    iter_items=_rss2_items_from_root, extract=_extract_ema,
    uses_category=True, accumulate_errors=True,
)
_MHRA_ALERT_FEED_SPEC = RssFeedSpec(
    source=SOURCE_MHRA, source_type=SRC_TYPE_OFFICIAL_PAGE, label="MHRA Drug/Device Alerts",
    feeds=(("mhra_alert", MHRA_ALERT_RSS_URL),),
    iter_items=_atom_entries_from_root, extract=_extract_mhra_alert,
    uses_category=True, keep_item=_is_mhra_medicines_alert,
    exclude_reason="not_medicines_alert",
)
_MHRA_FEED_SPEC = RssFeedSpec(
    source=SOURCE_MHRA, source_type=SRC_TYPE_OFFICIAL_BLOG, label="MHRA RSS",
    feeds=(("mhra", MHRA_RSS_URL),),
    iter_items=_atom_entries_from_root, extract=_extract_mhra,
    uses_category=True,
)
_PICS_FEED_SPEC = RssFeedSpec(
    source=SOURCE_PICS, source_type=SRC_TYPE_OFFICIAL_PAGE, label="PIC/S RSS",
    feeds=(("pics", PICS_RSS_URL),),
    iter_items=_rss2_items_from_root, extract=_extract_pics,
)
_ECA_FEED_SPEC = RssFeedSpec(
    source=SOURCE_ECA, source_type=SRC_TYPE_EXPERT_SECONDARY, label="ECA RSS",
    feeds=(("eca", ECA_RSS_URL),),
    iter_items=_rss2_or_atom_items, extract=_extract_eca,
    http_silent=True,
)
# [전문지 브리핑 소스확장 2026-07-13] ISPE iSpeak 블로그 — ECA 와 동일 분류(Expert
# Secondary)이되 keep_item 으로 협회 홍보성 항목을 걸러낸다(설계 결정 §2 정밀도 우선).
_ISPE_FEED_SPEC = RssFeedSpec(
    source=SOURCE_ISPE, source_type=SRC_TYPE_EXPERT_SECONDARY, label="ISPE RSS",
    feeds=(("ispe", ISPE_RSS_URL),),
    iter_items=_rss2_or_atom_items, extract=_extract_ispe,
    http_silent=True, keep_item=_is_ispe_gmp_relevant,
    exclude_reason="not_gmp_relevant",
)


def collect_ema_rss(start: date, end: date) -> tuple[list[IntakeItem], str | None]:
    """EMA 공식 RSS 피드 4개 수집. Source Type: Official API. Evidence: B 이상(RSS 요약).

    [EMA 본문 흡수 2026-09-21] EMA RSS 는 `<description>` 이 비어 오는 항목이 많아,
    카드 입력이 **제목 한 줄**뿐인 채로 발행까지 가고 있었다. 그 결과 두 갈래로 갈렸다:
      · 정직한 쪽 — "우리가 확보한 입력은 제목 수준이어서 세부 내용은 원문 확인이 필요"
        (2026-09-21 `59e513e60f06` GMP 실사 국제협력). 카드에 남는 정보가 제목뿐이고
        시사점 문단은 문서를 읽지 않고 쓰인다.
      · 위험한 쪽 — 제목만 받고도 구체 수치를 단정 (같은 호 `5f5b8279859d` "CHMP 가
        12개 의약품 허가 권고"). 실제 EMA 원문과 대조하니 12 는 맞았지만, **우리가 준
        입력에는 그 숫자가 없었다** — 맞았는지 틀렸는지 우리 층에서 가릴 방법이 없다.

    둘 다 원인이 하나다: 본문을 안 받아온 것. 그래서 받아온다. ECA/ISPE 와 같은 층·같은
    추출기(`_fetch_article_excerpt` — 제네릭 `<p>` 결합)를 쓴다. 실측(2026-09-21): 두
    페이지 모두 정적 HTML 200 이고 첫 문단이 곧 요지다("EMA's human medicines committee
    (CHMP) recommended 12 medicines for approval at its September 2026 meeting.").

    키는 제네릭 `article_excerpt` — `_has_source_body`/prose_input 이 이미 아는 키라
    싣는 즉시 `source_body_captured=True` 가 되고 카드 스캐폴드 수정이 필요없다.

    fetch 대상은 **카드가 될 항목만**(qa_relevance Likely/Possible)으로 좁힌다 — EMA 는
    주당 항목이 많아 전수 fetch 는 낭비다. 기본 off(`ENABLE_EMA_ARTICLE_EXCERPT`) —
    off 면 이 블록이 실행되지 않아 산출물이 기존과 byte 동일하다.
    """
    LAST_CAP_HEALTH["ema"] = cap_health("EMA 발췌", None, 0)
    items, err = collect_rss_feed(_EMA_FEED_SPEC, start, end, health=LAST_CAP_HEALTH["ema"])
    if env_flag("ENABLE_EMA_JSON_SUPPLEMENT"):
        items = items + ema_json_supplement_items(start, end, items)
    if items and env_flag("ENABLE_EMA_ARTICLE_EXCERPT"):
        _enrich_ema_article_excerpts(items)
    return items, err


# 독립 목록 보충은 게시 뒤 이만큼 지난 글만 받는다 — 늦게 RSS 에 실리는 글을 두 경로가 다른 키로 두 번 받지 않게.
# 기본 창(7일)보다 짧아 창 안에서 여러 번 기회가 있다.
LIST_SUPPLEMENT_MIN_AGE_DAYS = 2


def ema_json_supplement_items(start: date, end: date, rss_items: list[IntakeItem]) -> list[IntakeItem]:
    """EMA 공식 JSON(뉴스·과학/절차 지침)에서 **RSS 4개 피드 어디에도 없는** 창 안 글을 RSS 와 같은 모양으로 보충.

    읽기·주소 정규화는 원천 대조기(`source_reconcile.ema_json_docs`)와 같은 함수를 써서 두 경로가 같은 글을 같은
    키(`_stable_doc_id(EMA, 제목, 주소, 게시일)`)로 본다. 관련성·등급은 RSS 경로와 같은 식. 실패는 경고만 —
    RSS 수집분은 그대로 반환(보충이 본 수집을 깨지 않는다). 저장 단계에서 자르지 않는다(본문은 비워 둔다)."""
    import source_reconcile as sr
    try:
        news = sr._ema_json_rows(sr.EMA_NEWS_JSON_URL)
        documents = sr._ema_json_rows(sr.EMA_DOCS_JSON_URL)
        rss_urls = {sr._ema_url_key(it.official_url) for it in rss_items if it.official_url} | sr._ema_rss_all_urls()
        docs, _undated = sr.ema_json_docs(news, documents, rss_urls, start, end)
    except Exception as e:  # noqa: BLE001
        log("WARN", f"EMA JSON 보충 실패(RSS 수집분만): {e}")
        return []
    cutoff = (end - timedelta(days=LIST_SUPPLEMENT_MIN_AGE_DAYS)).isoformat()
    out: list[IntakeItem] = []
    for d in docs:
        if d.published > cutoff:
            continue
        type_or_class = "EMA News" if "/en/news/" in d.url else "EMA Guideline"
        relevance = compute_document_relevance(d.title, "")
        tier = compute_signal_tier(SOURCE_EMA, type_or_class, relevance, "N/A", d.title, "")
        out.append(IntakeItem(
            source=SOURCE_EMA, document_id=d.document_id, date_iso=d.published, headline=d.title,
            official_url=d.url, type_or_class=type_or_class, body="",
            api_query=sr.EMA_NEWS_JSON_URL if "/en/news/" in d.url else sr.EMA_DOCS_JSON_URL,
            qa_relevance=relevance, osd_relevance="N/A", source_type=SRC_TYPE_OFFICIAL_API, signal_tier=tier,
            raw_payload={"channel": "ema_json", "title": d.title, "link": d.url, "first_published": d.published},
        ))
    log("INFO", f"EMA JSON 보충: RSS 밖 {len(out)}건")
    return out


# EMA 는 ECA/ISPE(주 소수 항목)와 달리 피드 4개·주당 수십 항목이라 cap 10 이면 조용히
# 잘려나간다. 관련 항목만 받으므로 실사용 건수는 그보다 훨씬 적지만, 상한은 넉넉히 두고
# **도달 시 경고**한다(잘린 줄 모르는 것이 잘리는 것보다 나쁘다).
EMA_ARTICLE_EXCERPT_CAP = 30


def _enrich_ema_article_excerpts(items: list[IntakeItem]) -> None:
    """관련 EMA 항목의 원문 전문(기사 HTML·문서 PDF)을 raw_payload["article_excerpt"] 에 싣는다(in-place).

    판독 메타·실패 사유는 raw_payload["ema_document"] 에 남는다(ema_document.raw_patch).

    실패(403/timeout/본문 미발견)는 graceful — 그 항목만 본문 없이 남고 수집은 계속된다.
    """
    fetched = 0
    capped = False
    for item in items:
        if not item.official_url:
            continue
        # 카드가 될 항목만 — 무관 항목까지 긁지 않는다. [11-25 #8] 단, EMA 문서(PDF)는 제목에 분류
        # 키워드가 없어 미판정(Pending)으로 오는 일이 대부분이다(빈칸 106행 전부 Pending). 관련도 판정의
        # 근거가 본문뿐이므로 미판정 문서는 읽는다. 무관(Unrelated)은 여전히 읽지 않는다.
        if item.qa_relevance not in ("Likely", "Possible") and not (
                item.qa_relevance == "Pending" and ema_document.is_document_url(item.official_url)):
            continue
        if item.raw_payload.get("article_excerpt"):
            continue
        if fetched >= EMA_ARTICLE_EXCERPT_CAP:
            if not capped:
                log("WARN", f"EMA 기사 excerpt cap({EMA_ARTICLE_EXCERPT_CAP}) 도달 — "
                            "나머지 항목은 본문 없이 유지")
                capped = True
            break
        # [11-25 #8] 기사 HTML·문서 PDF 모두 공통 판독기(ema_document)가 **전문**을 읽는다. 저장
        # 단계에서 자르지 않는다(대표 결정) — 화면·브리프 입력은 card_scaffold 가 줄인다. 간격 2초·
        # 429 재시도는 판독기 안(#1938 값). 빈칸 백필(backfill_blank_excerpts)도 같은 함수를 부른다.
        doc = ema_document.read_ema_fulltext(item.official_url)
        fetched += 1
        ema_document.apply_to_raw(item.raw_payload, doc)
        if not doc.ok:
            level = "WARN" if ema_document.is_document_url(item.official_url) else "INFO"
            log(level, f"EMA 원문 전문 미확보({doc.status}) — 카드 그대로: {truncate(item.official_url, 80)}")
    LAST_CAP_HEALTH["ema"] = cap_health(
        "EMA 발췌", LAST_CAP_HEALTH.get("ema", {}).get("source_total"), fetched, cap_hit=capped)
    if fetched:
        log("INFO", f"EMA 원문 fetch {fetched}건 시도")


EMA_NEWS_BUDGET_SECONDS = 240      # 새 소식 본문 읽기 전체에 쓰는 시간
EMA_NEWS_FETCH_TIMEOUT = 20        # 소식 한 건의 응답 대기


def enrich_new_ema_news(items: Iterable[IntakeItem], known: Iterable[str] = (), *,
                        clock: Callable[[], float] = time.monotonic,
                        budget_seconds: float = EMA_NEWS_BUDGET_SECONDS) -> dict[str, Any]:
    """새로 저장할 미판정(Pending) EMA 소식·안내 페이지의 본문을 읽는다(in-place).

    수집 함수는 창 안의 글을 매일 다시 훑으므로 관련 글과 문서(PDF)만 읽는다. 그 바람에 미판정 소식은 본문이
    빈 채로 저장됐다(12-26: 24건). 중복 제거 뒤 불러 이미 있는 글(known = `소스::문서번호`)은 건너뛴다.
    무관은 읽지 않는다. 문서(PDF)는 글자 판독이 오래 걸릴 수 있어 여기서 다루지 않는다.

    건수(EMA_ARTICLE_EXCERPT_CAP)·전체 시간(budget_seconds) 상한에 닿거나 403·429 를 만나면 거기서 멈추고,
    남은 글에는 까닭(`not-read:…`)만 적는다 — 칸 대조가 결손으로 세어 다시 읽을 대상이 된다.
    """
    items, known = list(items), set(known)

    def status_of(item: IntakeItem) -> str:
        meta = item.raw_payload.get(ema_document.META_KEY) if isinstance(item.raw_payload, dict) else None
        return str(meta.get("status") or "") if isinstance(meta, dict) else ""

    targets = [i for i in items if i.qa_relevance == "Pending" and i.official_url
               and f"{i.source}::{i.document_id}" not in known and isinstance(i.raw_payload, dict)
               and not ema_document.is_document_url(i.official_url)
               and not status_of(i) and not i.raw_payload.get("article_excerpt")]
    # 같은 회차의 앞 단계에서 이미 막혔으면 한 건도 묻지 않는다.
    stop = "blocked" if any(status_of(i) in ema_document.BLOCKED_STATUSES for i in items) else ""
    health: dict[str, Any] = {"targets": len(targets), "attempted": 0, "ok": 0, "reasons": {}, "docs": []}
    deadline = clock() + budget_seconds
    for item in targets:
        # 요청 전 간격까지 쓰고 나면 남는 시간이 없을 때도 멈춘다.
        left = deadline - clock() - ema_document.BACKFILL_ARTICLE_DELAY_SECONDS
        if not stop and health["attempted"] >= EMA_ARTICLE_EXCERPT_CAP:
            stop = "count-limit"
        if not stop and left < 1:
            stop = "time-limit"
        if stop:
            status = ema_document.NOT_READ + stop
            item.raw_payload[ema_document.META_KEY] = {"status": status}
        else:
            doc = ema_document.read_ema_fulltext(
                item.official_url, timeout=min(EMA_NEWS_FETCH_TIMEOUT, left), retry_429=False)
            health["attempted"] += 1
            ema_document.apply_to_raw(item.raw_payload, doc)
            if doc.ok:
                health["ok"] += 1
                continue
            status = doc.status
            if status in ema_document.BLOCKED_STATUSES:
                stop = "blocked"
        health["reasons"][status] = health["reasons"].get(status, 0) + 1
        health["docs"].append(item.document_id)
    if targets:
        log("WARN" if health["reasons"] else "INFO",
            f"EMA 새 소식 본문: 대상 {len(targets)} · 요청 {health['attempted']} · 읽음 {health['ok']} · "
            f"못 읽음 {health['reasons'] or 0}")
    return health


def collect_mhra_rss(start: date, end: date) -> tuple[list[IntakeItem], str | None]:
    """MHRA Inspectorate Blog RSS(Atom) 수집. Source Type: Official Regulator Blog."""
    return collect_rss_feed(_MHRA_FEED_SPEC, start, end)


# ── [MHRA 회수 알림 본문 2026-08-26] ──────────────────────────────────────────
# MHRA 회수는 카드 부가층이 **W3 인용 한 줄**뿐이었다 — Atom 피드가 주는 것이 제목·요약
# 한 문장이라 결정론 상세를 배선할 원천이 없었기 때문이다(그래서 `mhra-recall` 만 회수
# 4종 중 유일하게 `detail` 미배선이었다).
#
# 그런데 gov.uk 는 **Content API** 를 공개한다(`/api/content/<base_path>`) — HTML 스크래핑이
# 아니라 발행 시스템이 직접 주는 JSON 이라 마크업 변경에 흔들리지 않는다. 실측(2026-08-26,
# Zentiva Fingolimod 회수): `details.body` 에 DMRC 참조번호 · 판매허가권자(MAH) · 의약품
# 상세(PL 번호·성분·SNOMED·GTIN) · **영향 배치/유효기한 표** · 배경(회수 사유)이 2,333자로
# 들어 있다. 피드 요약 한 문장과 비교할 수 없는 정보량이다.
#
# 수집 빈도는 월 2건 수준(실측 2026-06~08 6건)이라 fetch 비용이 낮다. ECA/ISPE 기사 보강과
# **같은 관용구**를 쓴다 — 플래그 게이트 · 실행당 상한 · per-item delay · 실패는 조용히 skip
# (카드는 그대로 발행). 플래그가 꺼져 있으면 이 블록 자체가 실행되지 않아 산출물이 기존과
# byte 동일하다.
# [상한 정정 2026-08-27] 4000 은 **발췌 상한의 숫자**였다 — 이 필드는 알림 전문(全文)을
# verbatim 으로 싣는 자리이므로 발췌가 아니라 전문 계열 상한을 써야 한다(WL_BODY_FULL 형제).
# 소급 실측(2026-08-27, 전건 6장): 2333 / 2663 / 4408 / 4604 / 5088 / 5222 자 — 4000 에서
# **4장이 잘렸고 그중 2장은 단어 중간**에서 끊겼다(환자 조치 안내 문장이 소실). 상세 블록은
# details 로 접혀 있어 길이가 화면을 밀지 않으므로 렌더상의 이유도 없었다. 30000 은 관측
# 최대치의 약 6배로, 자르기 위한 값이 아니라 폭주 방어용 상한이다.
MHRA_ALERT_BODY_CAP = 10               # 실행당 fetch 상한(월 2건 수준이라 여유 있음)
MHRA_ALERT_BODY_DELAY_SECONDS = 1.0
MHRA_ALERT_BODY_TIMEOUT = 15
_GOVUK_CONTENT_API = "https://www.gov.uk/api/content"
_GOVUK_HOST_PREFIX = "https://www.gov.uk/"
_MHRA_BODY_TAG_RE = re.compile(r"<[^>]+>")


def _govuk_content_api_url(page_url: str) -> str:
    """gov.uk 페이지 URL → Content API URL. gov.uk 가 아니면 ""(추측해 만들지 않는다)."""
    url = (page_url or "").split("?", 1)[0].split("#", 1)[0]
    if not url.startswith(_GOVUK_HOST_PREFIX):
        return ""
    path = url[len(_GOVUK_HOST_PREFIX):].strip("/")
    return f"{_GOVUK_CONTENT_API}/{path}" if path else ""


def _read_mhra_alert_body(page_url: str) -> tuple[str, str]:
    """gov.uk Content API의 전문 텍스트와 실패 사유를 반환한다."""
    api = _govuk_content_api_url(page_url)
    if not api:
        return "", "잘못된 gov.uk URL"
    try:
        resp = requests.get(api, timeout=MHRA_ALERT_BODY_TIMEOUT, headers={
            "User-Agent": "GRM-Intake/1.1 (+github-actions)",
            "Accept": "application/json",
        })
        resp.raise_for_status()
        payload = resp.json()
    except (requests.RequestException, ValueError) as exc:
        return "", f"Content API 조회 실패 ({type(exc).__name__})"
    details = payload.get("details") if isinstance(payload, dict) else None
    if not isinstance(details, dict):
        return "", "Content API 응답에 details 객체 없음"
    body = details.get("body")
    if body is None:
        return "", "본문 비어 있음"
    if not isinstance(body, str):
        return "", "Content API 본문 형식 오류"
    text = _html_unescape(_MHRA_BODY_TAG_RE.sub(" ", body))
    text = " ".join(text.split())
    return text, "" if text else "본문 비어 있음"


def _fetch_mhra_alert_body(page_url: str) -> str:
    """일일 수집기에 전문 텍스트를 반환한다. 실패 시 빈 문자열을 반환한다."""
    text, reason = _read_mhra_alert_body(page_url)
    if reason:
        level = "INFO" if reason == "본문 비어 있음" else "WARN"
        log(level, f"MHRA 알림 {reason} — 카드 그대로: {truncate(page_url, 80)}")
    return text


def collect_mhra_alerts(start: date, end: date) -> tuple[list[IntakeItem], str | None]:
    """MHRA gov.uk 의약품 회수/결함(drug-device-alerts) 수집. 의료기기 FSN 은 제외.
    item.source 는 "MHRA Inspectorate" 재사용(신규 Notion Source 옵션 불요).

    [알림 본문 2026-08-26] ENABLE_MHRA_ALERT_BODY=true 시 항목별 gov.uk **Content API** 를
    추가 조회해 알림 전문을 `raw_payload["mhra_alert_body"]` 에 싣는다(cap 10건·delay 1s·
    실패 조용히 skip). 기본 off — off 면 이 블록이 실행되지 않아 산출물 byte 동일.
    """
    LAST_CAP_HEALTH["mhra_alert"] = cap_health("MHRA 경보 본문", None, 0)
    items, err = collect_rss_feed(_MHRA_ALERT_FEED_SPEC, start, end, health=LAST_CAP_HEALTH["mhra_alert"])
    fetched = 0
    capped = False
    if items and env_flag("ENABLE_MHRA_ALERT_BODY"):
        for i, item in enumerate(items):
            if i >= MHRA_ALERT_BODY_CAP:
                if not capped:
                    log("WARN", f"MHRA 알림 본문 cap({MHRA_ALERT_BODY_CAP}) 도달 — "
                                "나머지 항목은 본문 없이 유지")
                    capped = True
                break
            if not item.official_url:
                continue
            time.sleep(MHRA_ALERT_BODY_DELAY_SECONDS)
            body = _fetch_mhra_alert_body(item.official_url)
            fetched += 1
            if body:
                item.raw_payload["mhra_alert_body"] = body
    LAST_CAP_HEALTH["mhra_alert"] = cap_health(
        "MHRA 경보 본문", LAST_CAP_HEALTH["mhra_alert"]["source_total"], fetched, cap_hit=capped)
    return items, err


def collect_pics_rss(start: date, end: date) -> tuple[list[IntakeItem], str | None]:
    """PIC/S 공식 RSS 수집. Source Type: Official Regulatory Page."""
    return collect_rss_feed(_PICS_FEED_SPEC, start, end)


def _extract_eca_article_excerpt(html_text: str) -> str:
    """gmp-compliance.org 기사 HTML → 본문 excerpt(≤1200자).

    간단·보수적 추출: script/style/nav/header/footer 제거 후 `<p>` 태그 텍스트만 이어붙인다
    (구조 파싱 불요 — 사이트 마크업 변경에 강건). 앵커 탐색 없이 문서 처음부터 순서대로 결합.
    """
    text = html_text or ""
    text = re.sub(r"(?is)<(script|style|nav|header|footer)[^>]*>.*?</\1>", " ", text)
    paras = re.findall(r"(?is)<p[^>]*>(.*?)</p>", text)
    parts: list[str] = []
    for p in paras:
        t = re.sub(r"(?s)<[^>]+>", " ", p)
        t = _html_unescape(t)
        t = re.sub(r"\s+", " ", t).strip()
        if t:
            parts.append(t)
    joined = " ".join(parts).strip()
    return joined[:ECA_ARTICLE_EXCERPT_MAX_CHARS].strip()


def _fetch_article_excerpt(url: str, log_label: str, fail: dict[str, str] | None = None) -> str:
    """전문지 기사 페이지 fetch → 본문 excerpt(_extract_eca_article_excerpt 재사용 — 내용
    무관 제네릭 <p> 결합 방식이라 ECA 외 소스에도 그대로 쓸 수 있다). 실패(403/timeout/
    네트워크)는 graceful("").

    [전문지 브리핑 소스확장 2026-07-13] `_fetch_eca_article_excerpt` 본문을 여기로
    옮기고 log_label 로 소스별 로그 문구를 조립한다 — ECA 는 f"{log_label} 기사 본문 403
    — ..." = "ECA 기사 본문 403 — ..." 로 기존과 byte 동일(회귀 tests/test_eca_article_excerpt.py
    보존).

    fail 을 주면 본문을 못 얻은 까닭을 fail["status"] 에 적는다(`http-404`·`fetch-fail:Timeout`·`html-no-paragraph`).
    """
    fail = {} if fail is None else fail
    try:
        resp = requests.get(url, timeout=ECA_ARTICLE_EXCERPT_FETCH_TIMEOUT, headers={
            "User-Agent": "GRM-Intake/1.1 (+github-actions)",
            "Accept": "text/html",
        })
        if resp.status_code == 403:
            log("WARN", f"{log_label} 기사 본문 403 — excerpt 건너뜀(카드 그대로): {truncate(url, 80)}")
            fail["status"] = "http-403"
            return ""
        resp.raise_for_status()
    except requests.RequestException as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        fail["status"] = f"http-{code}" if code else f"fetch-fail:{type(e).__name__}"
        log("WARN", f"{log_label} 기사 본문 fetch 실패(카드 그대로): {truncate(str(e), 120)}")
        return ""
    excerpt = _extract_eca_article_excerpt(resp.text)
    if not excerpt:
        log("INFO", f"{log_label} 기사 본문 <p> 텍스트 미발견 — 카드 그대로: {truncate(url, 80)}")
        fail["status"] = "html-no-paragraph"
    return excerpt


def _fetch_eca_article_excerpt(url: str, fail: dict[str, str] | None = None) -> str:
    """ECA 기사 페이지 fetch → 본문 excerpt. 얇은 래퍼 — tests/test_eca_article_excerpt.py
    가 이 심볼명을 직접 호출/패치하므로 이름과 첫 인자를 유지한다."""
    return _fetch_article_excerpt(url, "ECA", fail)


def _eca_slug(url: str) -> str:
    """ECA 기사 URL → 마지막 경로 조각(소문자). 질의·끝 슬래시는 버린다."""
    path = urllib.parse.urlsplit((url or "").strip()).path.rstrip("/")
    return path.rsplit("/", 1)[-1].lower() if path else ""


def _eca_title_key(title: str) -> str:
    # 사이트 목록·DB 제목에 HTML 엔티티(&lt; &#39; 등)가 섞여 온다 — 풀고 나서 비교한다.
    import html as _html
    return re.sub(r"[^0-9a-z]+", " ", _html.unescape(_html.unescape(title or "")).lower()).strip()


def eca_site_news_fields(payload: Any) -> list[_RssItemFields]:
    """ECA 사이트 뉴스 JSON(`{"news": {...} 또는 [...]}`) → 기사 필드 목록(NEWS 유형만).

    날짜는 사이트 표기(`date_formatted`, dd.mm.yyyy). URL 은 사이트 화면과 같은 식
    (`gmp-news/<alias>`). 모양이 어긋난 항목은 조용히 버린다 — 빈 목록이어도 RSS 수집은 그대로다."""
    news = payload.get("news") if isinstance(payload, dict) else None
    entries = list(news.values()) if isinstance(news, dict) else (news if isinstance(news, list) else [])
    out: list[_RssItemFields] = []
    for e in entries:
        if not isinstance(e, dict) or str(e.get("types") or "").upper() != "NEWS":
            continue
        alias = str(e.get("alias") or "").strip().strip("/")
        title = re.sub(r"\s+", " ", str(e.get("headline") or "")).strip()
        try:
            date_iso = datetime.strptime(str(e.get("date_formatted") or "").strip(),
                                         "%d.%m.%Y").date().isoformat()
        except ValueError:
            date_iso = ""
        if not alias or not title or not date_iso:
            continue
        link = f"{ECA_SITE_BASE}gmp-news/{alias}"
        teaser = re.sub(r"\s+", " ", str(e.get("teaser") or "")).strip()
        out.append(_RssItemFields(
            title=title, link=link, date_iso=date_iso, description=teaser,
            category="", type_or_class="GMP News", guid=link,
            raw_payload={"title": title, "link": link, "date_formatted": e.get("date_formatted"),
                         "description": teaser, "listing": "eca-site-news"},
        ))
    return out


# 앞부분 일치로 같은 기사라 볼 때 짧은 쪽의 최소 길이. 사이트 alias 가 잘린 실측 사례는 60자였다.
# 짧은 조각(예: "fda-warning-letter")이 엉뚱한 기사와 맞아 진짜 누락을 숨기지 않게 한다.
ECA_SLUG_PREFIX_MIN = 40
# 이미 가진 기사와 비교할 때 볼 기간(창 시작 전). 사이트 날짜가 RSS 날짜보다 늦은 경우(재게시)를 덮는다.
ECA_KNOWN_LOOKBACK_DAYS = 60


def eca_same_slug(a: str, b: str) -> bool:
    """두 ECA 주소 끝 조각이 같은 기사인가 — 같거나, 짧은 쪽(≥ECA_SLUG_PREFIX_MIN)이 긴 쪽의 앞부분."""
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= ECA_SLUG_PREFIX_MIN and long_.startswith(short)


def eca_site_only(site: list[_RssItemFields], known: Iterable[tuple[str, str]],
                  start: date, end: date) -> list[_RssItemFields]:
    """사이트 목록 중 창 안이면서 이미 아는 기사(`known` = (주소, 제목) — 지금 RSS 피드 전체 +
    DB 에 있는 ECA 기사)와 같지 않은 것만.

    같은 기사 판정 = 주소 끝 조각 일치(`eca_same_slug`) 또는 정규화 제목 일치. 날짜는 보지 않는다
    (사이트 날짜가 RSS 날짜보다 1~2일 늦은 경우가 많다). 창은 사이트 날짜로 본다."""
    known_slugs: set[str] = set()
    known_titles: set[str] = set()
    for url, title in known:
        s = _eca_slug(url)
        if s:
            known_slugs.add(s)
        t = _eca_title_key(title)
        if t:
            known_titles.add(t)
    out: list[_RssItemFields] = []
    seen: set[str] = set()
    for f in site:
        if not _within_window(f.date_iso, start, end):
            continue
        slug = _eca_slug(f.link)
        if not slug or slug in seen:
            continue
        if _eca_title_key(f.title) in known_titles:
            continue
        if slug in known_slugs or any(eca_same_slug(slug, k) for k in known_slugs):
            continue
        seen.add(slug)
        out.append(f)
    return out


def load_known_eca_articles(since: date, *, session: Any = None) -> list[tuple[str, str]] | None:
    """정본(raw_signals)의 ECA 기사 (주소, 제목) — 게시일 `since` 이후. 자격증명이 없거나 실패하면 None.

    None 이면 보충을 하지 않는다: 이미 가진 기사와 비교하지 못한 채 보충하면 RSS 에서 밀려난
    옛 기사를 '새 기사'로 다시 넣는다."""
    base = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base.startswith("https://") or not key:
        return None
    http = session or requests
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    out: list[tuple[str, str]] = []
    offset = 0
    for _page in range(20):
        params = {"select": "official_url,title", "source": f"eq.{SOURCE_ECA}",
                  "published_date": f"gte.{since.isoformat()}", "order": "raw_signal_id.asc",
                  "limit": "1000", "offset": str(offset)}
        try:
            resp = http.get(f"{base}/rest/v1/raw_signals", params=params, headers=headers, timeout=30)
            if resp.status_code >= 400:
                return None
            page = resp.json()
        except (requests.RequestException, ValueError):
            return None
        if not isinstance(page, list):
            return None
        out.extend((str(r.get("official_url") or ""), str(r.get("title") or ""))
                   for r in page if isinstance(r, dict))
        if len(page) < 1000:
            return out
        offset += 1000
    return None   # 상한 초과 — 판정 불가로 본다


def _fetch_eca_site_news() -> list[_RssItemFields]:
    """사이트 뉴스 목록. 실패하면 경고만 남기고 빈 목록(RSS 수집은 막지 않는다)."""
    try:
        payload = http_get_json(ECA_SITE_NEWS_URL, params={"term": ""}, timeout=30,
                                headers={"X-Requested-With": "XMLHttpRequest"})
    except Exception as e:  # noqa: BLE001
        log("WARN", f"ECA 사이트 뉴스 목록 실패 — RSS 만으로 진행: {type(e).__name__}")
        return []
    return eca_site_news_fields(payload)


def _eca_rss_fields() -> list[_RssItemFields] | None:
    """ECA RSS 피드 전체(창 무관) — 사이트 보충의 중복 판정용. 실패하면 None(빈 목록과 구분)."""
    try:
        root = http_get_xml(ECA_RSS_URL)
    except Exception:  # noqa: BLE001
        return None
    return [_ECA_FEED_SPEC.extract(el, "eca", ECA_RSS_URL) for el in _ECA_FEED_SPEC.iter_items(root)]


def eca_site_supplement(start: date, end: date) -> tuple[list[_RssItemFields], str]:
    """RSS 에 없는 사이트 기사. 판정 재료(사이트 목록·RSS 전체·DB 기사) 중 하나라도 못 읽으면
    보충하지 않고 ([], 사유) 를 돌려준다 — 비교 없이 보충하면 이미 가진 기사가 중복으로 들어간다."""
    site = _fetch_eca_site_news()
    if not site:
        return [], "사이트 뉴스 목록 없음"
    rss = _eca_rss_fields()
    if rss is None:
        return [], "RSS 피드를 다시 읽지 못함"
    known_db = load_known_eca_articles(start - timedelta(days=ECA_KNOWN_LOOKBACK_DAYS))
    if known_db is None:
        return [], "정본(raw_signals) ECA 기사 조회 실패·자격증명 없음"
    known = [(f.link, f.title) for f in rss] + known_db
    return eca_site_only(site, known, start, end), ""


def _eca_site_item(f: _RssItemFields) -> IntakeItem:
    relevance = compute_document_relevance(f.title, f.description)
    tier = compute_signal_tier(SOURCE_ECA, f.type_or_class, relevance, "N/A", f.title, f.description)
    return IntakeItem(
        source=SOURCE_ECA,
        document_id=_stable_doc_id(SOURCE_ECA, f.title, f.link, f.date_iso),
        date_iso=f.date_iso,
        headline=f.title,
        official_url=f.link,
        type_or_class=f.type_or_class,
        body=f.description,
        api_query=ECA_SITE_NEWS_URL,
        qa_relevance=relevance,
        osd_relevance="N/A",
        source_type=SRC_TYPE_EXPERT_SECONDARY,
        signal_tier=tier,
        raw_payload=f.raw_payload,
    )


def collect_eca_rss(start: date, end: date) -> tuple[list[IntakeItem], str | None]:
    """ECA Academy(gmp-compliance.org) RSS 수집. Source Type: Expert Secondary.
    403 발생 시 운영 경고 없이 진행(Expert Secondary 허용 정책).

    [전문지 브리핑 v2 2026-07-13] ENABLE_ECA_ARTICLE_EXCERPT=true 시 항목별 기사 URL
    (official_url)을 추가 fetch 해 본문 excerpt(≤1200자)를 raw_payload["eca_article_excerpt"]
    에 싣는다(cap 10건·per-item delay 1s·403/timeout 은 조용히 skip). 기본 off — off 면 이
    블록 자체가 실행되지 않아 산출물이 기존과 byte 동일(§4 골든 불변 하드 요구).
    """
    LAST_CAP_HEALTH["eca"] = cap_health("ECA 발췌", None, 0)
    items, err = collect_rss_feed(_ECA_FEED_SPEC, start, end, health=LAST_CAP_HEALTH["eca"])
    # [수집 완전성 2026-12-22] RSS 에 없는 사이트 기사 보충. 코드 기본은 끔(시험·골든이 네트워크를 안 타게) —
    # 운영은 grm-intake.yml 이 ENABLE_ECA_SITE_NEWS=true 로 켠다(vars 로 끌 수 있음).
    if env_flag("ENABLE_ECA_SITE_NEWS"):
        extra, skip_reason = eca_site_supplement(start, end)
        if skip_reason:
            log("WARN", f"ECA 사이트 목록 보충 건너뜀 — {skip_reason}")
        if extra:
            log("INFO", f"ECA 사이트 목록 보충: RSS 에 없는 기사 {len(extra)}건")
            items = list(items) + [_eca_site_item(f) for f in extra]
    fetched = 0
    capped = False
    if items and env_flag("ENABLE_ECA_ARTICLE_EXCERPT"):
        for i, item in enumerate(items):
            if i >= ECA_ARTICLE_EXCERPT_CAP:
                if not capped:
                    log("WARN", f"ECA 기사 excerpt cap({ECA_ARTICLE_EXCERPT_CAP}) 도달 — "
                                "나머지 항목은 excerpt 없이 유지")
                    capped = True
                break
            if not item.official_url:
                continue
            time.sleep(ECA_ARTICLE_EXCERPT_DELAY_SECONDS)
            fail: dict[str, str] = {}
            excerpt = _fetch_eca_article_excerpt(item.official_url, fail)
            fetched += 1
            if excerpt:
                item.raw_payload["eca_article_excerpt"] = excerpt
            elif fail.get("status"):
                item.raw_payload["eca_article_status"] = fail["status"]   # 왜 비었는지(field_contract 가 읽는다)
    LAST_CAP_HEALTH["eca"] = cap_health(
        "ECA 발췌", LAST_CAP_HEALTH["eca"]["source_total"], fetched, cap_hit=capped)
    return items, err


def collect_ispe_rss(start: date, end: date) -> tuple[list[IntakeItem], str | None]:
    """ISPE iSpeak(ispe.org) 블로그 RSS 수집. Source Type: Expert Secondary. keep_item
    관련성 필터(_is_ispe_gmp_relevant)로 협회 홍보성 항목을 배제한다(설계 결정 §2).

    [전문지 브리핑 소스확장 2026-07-13] ENABLE_ISPE_ARTICLE_EXCERPT=true 시 항목별 기사
    URL(official_url)을 추가 fetch 해 본문 excerpt(≤1200자)를
    raw_payload["article_excerpt"](제네릭 키 — 설계 결정 §3, ECA 의 "eca_article_excerpt"
    와 별개)에 싣는다. cap/delay/max-chars 는 ECA_ARTICLE_EXCERPT_* 상수를 그대로
    재사용한다(별도 상수 미신설 — 값 동일 정책: cap 10건·delay 1s·1200자). 기본 off —
    off 면 이 블록 자체가 실행되지 않아 산출물이 기존과 byte 동일(§4 골든 불변 하드 요구).
    """
    items, err = collect_rss_feed(_ISPE_FEED_SPEC, start, end)
    if items and env_flag("ENABLE_ISPE_ARTICLE_EXCERPT"):
        capped = False
        for i, item in enumerate(items):
            if i >= ECA_ARTICLE_EXCERPT_CAP:
                if not capped:
                    log("WARN", f"ISPE 기사 excerpt cap({ECA_ARTICLE_EXCERPT_CAP}) 도달 — "
                                "나머지 항목은 excerpt 없이 유지")
                    capped = True
                break
            if not item.official_url:
                continue
            time.sleep(ECA_ARTICLE_EXCERPT_DELAY_SECONDS)
            excerpt = _fetch_article_excerpt(item.official_url, "ISPE")
            if excerpt:
                item.raw_payload["article_excerpt"] = excerpt
    return items, err


# ─────────────────────────────────────────────────────────────────────────────
# FDA Warning Letters 수집 (v15.1) — HTML 파싱
# ─────────────────────────────────────────────────────────────────────────────


class _FDAWLTableParser(HTMLParser):
    """FDA Warning Letters 페이지 HTML 에서 테이블 행을 파싱.

    대상 테이블은 class="table" 이며 열 순서:
      Posted Date | Recipient | Letter Issue Date | Issuing Office | Subject (or close match)
    """

    def __init__(self) -> None:
        super().__init__()
        self._in_table: bool = False
        self._in_row: bool = False
        self._in_cell: bool = False
        self._cell_depth: int = 0
        self._current_row: list[str] = []
        self._current_cell: list[str] = []
        self._current_href: str = ""
        self.rows: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_dict = dict(attrs)
        if tag == "table" and "table" in (attr_dict.get("class") or ""):
            self._in_table = True
        if not self._in_table:
            return
        if tag == "tr":
            self._in_row = True
            self._current_row = []
        if tag in ("td", "th") and self._in_row:
            self._in_cell = True
            self._cell_depth = 1
            self._current_cell = []
            self._current_href = ""
        elif tag == "a" and self._in_cell:
            href = attr_dict.get("href") or ""
            if href and not self._current_href:
                self._current_href = href
        elif tag in ("td", "th") and self._in_cell:
            self._cell_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if not self._in_table:
            return
        if tag in ("td", "th") and self._in_cell:
            self._cell_depth -= 1
            if self._cell_depth <= 0:
                cell_text = " ".join(self._current_cell).strip()
                # href 와 함께 저장
                self._current_row.append(
                    f"{cell_text}|HREF:{self._current_href}" if self._current_href else cell_text
                )
                self._in_cell = False
        if tag == "tr" and self._in_row:
            self._in_row = False
            if len(self._current_row) >= 4:
                self.rows.append({"_cols": self._current_row})
        if tag == "table":
            self._in_table = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            stripped = data.strip()
            if stripped:
                self._current_cell.append(stripped)


def _parse_wl_date(raw: str) -> str:
    """FDA WL 날짜 형식 (MM/DD/YYYY 또는 YYYY-MM-DD) → YYYY-MM-DD."""
    raw = raw.strip()
    if re.match(r"^\d{2}/\d{2}/\d{4}$", raw):
        try:
            return datetime.strptime(raw, "%m/%d/%Y").date().isoformat()
        except ValueError:
            pass
    return _safe_date_iso(raw, context="FDA_WL")


# [각주 태그 2026-12-23] fda.gov 는 일부 서한의 각주를 화면용 <sup>·하단 목록 대신 `<fn value="1" text="각주 본문">&nbsp;</fn>`
# 로 내보낸다(12-22 실측: 경고서한 110건 중 37건). 각주 본문이 **속성값**이라 태그 제거가 통째로 지웠다 — 다시 받으면
# 서한당 627~3,982자가 준다. 속성값 안의 '>' 에서 태그가 끊기지 않게 따옴표 구간을 통째로 읽는다.
_WL_FN_TAG_RE = re.compile(r"""<fn\b((?:[^>"']|"[^"]*"|'[^']*')*)>(?:.*?</fn\s*>)?""", re.I | re.S)
_WL_FN_ATTR_RE = re.compile(r"""\b(value|text)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_WL_FN_INNER_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
_WL_PAGE_FOOTER_MARK = "Content current as of"


def _wl_expand_footnotes(html_text: str) -> tuple[str, str]:
    """`<fn value text>` → (본문 자리에 각주 번호만 남긴 HTML, 번호를 단 각주 본문 텍스트). 없으면 (원본, "").

    번호가 빈 각주(`value=""` — 89b012e7846f 실물)는 바로 앞 번호 + 1 로 읽는다."""
    notes: list[str] = []
    last = 0

    def _mark(m: "re.Match[str]") -> str:
        nonlocal last
        attrs = {k.lower(): (dq or sq) for k, dq, sq in _WL_FN_ATTR_RE.findall(m.group(1))}
        num = _html_unescape(attrs.get("value", "")).strip() or str(last + 1)
        if num.isdigit():
            last = int(num)
        body = _WL_FN_INNER_TAG_RE.sub(" ", _html_unescape(attrs.get("text", "")))
        if body.strip():
            notes.append(f"{num} {body}")
        return f" {num} "

    out = _WL_FN_TAG_RE.sub(_mark, html_text)
    return out, " ".join(" ".join(notes).split())


def _wl_html_to_text(html_text: str) -> str:
    """WL 편지 HTML → 평탄화 텍스트. script/style 제거 + 태그 제거 + 엔티티 복원 + 공백 정규화.

    PyMuPDF 불요(편지 본문은 HTML). 결정론·무의존(re + stdlib unescape).
    `<fn>` 각주는 서한 끝(페이지 꼬리 'Content current as of' 앞)에 번호 순서로 붙인다 — 화면용 페이지와 같은 자리.
    """
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html_text or "")
    text, notes = _wl_expand_footnotes(text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = _html_unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if notes:
        cut = text.rfind(_WL_PAGE_FOOTER_MARK)
        text = f"{text[:cut]}{notes} {text[cut:]}" if cut >= 0 else f"{text} {notes}".strip()
    return text


def _earliest_anchor(text: str, patterns: tuple[str, ...]) -> int | None:
    """patterns 중 text 에서 가장 이른 매치 시작 위치. 없으면 None (re.I)."""
    best: int | None = None
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m and (best is None or m.start() < best):
            best = m.start()
    return best


def _wl_body_region(text: str) -> tuple[int, int, int] | None:
    """편지 평문 → 판정 구간 (head, cut, resume) = `text[head:cut]` + `text[resume:]`. 앵커가 없으면 None.

    cut == resume 이면 `text[head:]` 그대로다. 다르면 그 사이의 내용 없는 도입구 문장을 뺀다.

    1차 앵커(위반 서술 직접 지시)가 있으면 그 가장 이른 위치, 없으면 폴백 앵커(일반 머리말).
    표지/머리말 보일러플레이트가 아니라 위반 서술을 카드 컨텍스트("왜")로 올리기 위한 위치다.
    FDA 페이지는 nav/푸터가 많아 앵커 미발견 시 앞부분 폴백을 하지 않고 메타 카드를 유지한다.
    """
    opening = _wl_letter_opening(text)
    start = _earliest_anchor(text, _WL_BODY_ANCHORS_PRIMARY)
    first_item = _wl_first_item_before(text, opening or 0, start) if start is not None else None
    if first_item is not None:
        # 번호 목록 앞에 따로 선 위반 판정(미승인 의약품·505(a) 등)이 있으면 첫 단락부터 — 목록만 남기면 그 판정이 빠진다.
        if opening is not None and _wl_cut_loses_finding(text, opening, first_item):
            return opening, opening, opening
        return first_item, first_item, first_item
    if start is not None and opening is not None and opening < start and (
            start == _earliest_anchor(text, _WL_BODY_ANCHORS_WEAK)
            or _wl_cut_loses_finding(text, opening, start)):
        # [본문 앞 결손 2026-12-23] ① 약한 앵커('Specifically,')뿐이면 첫 단락부터 ② 앵커 앞에 위반 판정 문장이나
        # 서명이 있으면 그 앵커는 본문의 시작이 아니다(Madhu: 501(a)(2)(A) 판정이 첫 단락 · Matte Beauty: 앵커가
        # 서명 뒤 각주) → 역시 첫 단락부터. 도입구도 건너뛰지 않는다(그 앞이 이미 본문이다).
        return opening, opening, opening
    if start is not None and start == _earliest_anchor(text, _WL_BODY_ANCHORS_WEAK):
        # [본문 앞 결손 2026-11-24] 'Specifically,' 는 서한 어느 단락에서든 나온다. 임상시험자·GLP·허위광고 서한은
        # 위반 서술 뒤 '회신이 부적절하다' 단락에서야 처음 나와(예: 11,348자 중 8,319번째) 거기서 자르면 본문이
        # 'Specifically,' 로 시작하고 앞의 위반 서술을 통째로 잃는다(저장 88행). 이 약한 앵커가 유일한 1차 앵커이고
        # 폴백 앵커(violation·this warning letter …)가 더 앞에 있으면 폴백 층으로 내려간다.
        fb = _earliest_anchor(text, _WL_BODY_ANCHORS_FALLBACK)
        if fb is not None and fb < start:
            start = None
    if start is None:
        start = _earliest_anchor(text, _WL_BODY_ANCHORS_FALLBACK)
        if start is not None and opening is not None and opening <= start:
            # 1차 앵커가 없는 양식(실사 거부·기록 요청·온라인 판매 등)은 첫 단락부터가 본문이다.
            start = opening
    if start is None:
        return None
    head = _wl_sentence_start(text, start, opening or 0)
    moved = _skip_wl_leadin(text, start)
    if moved == start:
        return head, head, head
    # [도입구만 잘라 내기 2026-10-28] 앵커 문장과 도입구 문장 사이의 실질 문장("We note that you
    # continue to ship …"·등록 취소·회신 미수신)은 남기고 도입구 문장만 뺀다. 종전엔 앵커부터
    # 도입구 끝까지 통째로 버려 06fdb805·568589dc 가 실질 문장을 잃었다(라이브 수집도 같음).
    return head, _wl_leadin_sentence_start(text, start, head), moved


# [본문 시작점 2026-10-28] 앵커는 **문장 안의 낱말**을 찾는다. 그 위치에서 자르면 본문이 문장
# 중간에서 시작한다 — Supabase WL 1,372행 중 478행(35%)이 소문자로 시작했다("violation of
# section …" 265 · "violations cited in …" 45 · "significant violations were …" 32 · "during the
# inspection …" 29 …). 1차 앵커가 없는 양식은 더 나빴다: 10-05 호 Kellin Chemicals(실사 거부
# 서한)는 폴백 앵커 `adulterated` 가 셋째 문장에서 걸려 첫 단락("Your firm is currently
# registered as a supplier …")을 통째로 잃었다. 그래서 ① 폴백 층은 서한 첫머리(`Dear …:`
# 인사말 뒤)부터, ② 그 밖에는 앵커가 든 문장의 첫머리로 물러선다.
# [2026-12-23] `https:` 의 콜론은 인사말의 끝이 아니다 — 콜론 없는 인사말 뒤 첫 콜론이 웹사이트 주소이면 본문이
# '//website.com/…' 로 시작하고 첫 문장 앞머리를 잃었다. `(?!//)` 로 막고, 그때는 아래 저장 폴백이 서한 제목부터 담는다.
_WL_SALUTATION_RE = re.compile(r"\bDear\s+[^:]{1,120}?:(?!//)\s*")
# [2026-12-24] 'Dear Jane Doe, The United States …' — 콜론 대신 쉼표로 끝나는 인사말. 못 알아보면 받는 이 이름이 지적에 들어간다.
_WL_COMMA_SALUTATION_RE = re.compile(
    r"\bDear\s+(?:(?:Mr|Ms|Mrs|Dr)\.?\s+)?[A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*){0,4},\s+(?=(?:The|This|Your|You|On|In|From|We|FDA|It)\b)")
# 앞 문장 끝의 각주 번호가 다음 문장 머리에 붙은 것('… website. 1 In addition, we observed …').
_WL_GLUED_NOTE_RE = re.compile(
    r"\d{1,2}\s+(?=(?:In addition|As|We|Your|The|This|These|During|FDA|Based|However|Furthermore|Moreover"
    r"|Additionally|Specifically)\b)")
_WL_SENTENCE_BREAK_RE = re.compile(r"[.!?:][\"”')\]]?\s+(?=[\"“(\[]?[A-Z0-9])")
# 마침표가 문장 끝이 아닌 약어(뒤에 대문자가 와도 문장이 이어진다).
_WL_ABBREV_TAIL_RE = re.compile(
    r"(?:^|[\s(])(?:[A-Z]|[A-Za-z]\.[A-Za-z]|U\.S|Inc|Co|Corp|Ltd|LLC|No|Nos|Mr|Mrs|Ms|Dr|St|Jr"
    r"|vs|al|etc|Sec|Fig|approx|U\.S\.C|C\.F\.R|e\.g|i\.e)$")
_WL_SENTENCE_LOOKBACK = 500   # 이보다 먼 마침표는 같은 문장이 아니다 — 못 찾으면 앵커 그대로


# [인사말 없는 서한 2026-11-24] 'Dear' 없이 `RE: 721806 Bernard Gramlich:` 로 시작하는 서한(미승인 의약품 인터넷 판매·
# 펩타이드·SARMs 등)은 위 정규식에 안 걸려 첫 단락이 '인사말 뒤'로 인정받지 못했다 — 폴백 앵커('violations')가 결론
# 단락('Conclusion The violations cited …')에서 처음 걸려 **본문이 'Conclusion' 으로 시작**하고 위반 서술이 통째로 빠졌다.
_WL_RE_SALUTATION_RE = re.compile(r"\bRE:\s+(?:[A-Za-z#.\- ]{0,24})?\d{5,7}\b[^:]{0,160}?:(?!//)\s*")


# [인사말 없는 서한 2 · 2026-12-23] 원격진료·조제약 광고 서한(2025-09-09·2026-02-20 묶음 86건)은 'Dear' 도 'RE:' 도 없이
# `WARNING LETTER September 9, 2025 Curex: This letter is to advise you …` 로 시작한다. 인사말로 인정받지 못해 폴백
# 앵커가 둘째 문장에서 걸렸고, 첫 문장(웹사이트·검토 시기·제품)이 빠진 채 첫 문장 끝의 각주 번호부터 저장됐다
# ('1 As described below, …'). `WARNING LETTER This is to advise …`(온라인 판매 서한)는 받는 이 이름조차 없다.
_WL_MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December")
_WL_DATED_SALUTATION_RE = re.compile(
    r"\bWARNING LETTER\s+(?:" + _WL_MONTHS + r")\s+\d{1,2},\s+\d{4}\s+[^:]{1,120}?:\s+(?=[A-Z])")
_WL_NO_SALUTATION_RE = re.compile(
    r"\bWARNING LETTER\s+(?=This (?:letter )?is to advise you\b)"
    # [2026-12-24] 'RE: <제목> This is to advise you …' — 제목 뒤에 콜론도 받는 이도 없다(온라인 판매 백신 서한).
    r"|\bRE:\s+[^.:]{1,160}?\s+(?=This (?:letter )?is to advise you\b)")


def _wl_letter_opening(text: str) -> int | None:
    """서한 인사말(`Dear Mr. X:` · `RE: 721806 Name:` · `WARNING LETTER <날짜> Name:`) 바로 뒤 위치. 없으면 None."""
    for pat in (_WL_COMMA_SALUTATION_RE, _WL_SALUTATION_RE, _WL_RE_SALUTATION_RE, _WL_DATED_SALUTATION_RE,
                _WL_NO_SALUTATION_RE):
        m = pat.search(text)
        if m:
            return m.end()
    return None


_WL_SIGNATURE_RE = re.compile(r"\bSincerely,")
# [2026-12-24] "During the inspection, …" 는 첫 위반 항목의 **설명 문단**에서도 나온다. 그 앞에 항목 표제가 있으면 판정
# 구간은 표제부터다 — 앵커부터 읽으면 항목 1(·2)이 머리말로 밀려 지적·위반항목에서 통째로 빠진다(서한 4통 실측).
_WL_FIRST_ITEM_RE = re.compile(
    r"(?:(?<=[.:)”\"] )|(?<=Violations ))1\.\s+(?=Your\s+(?:firm|facility|company)\b|You\s+failed\b"
    r"|Failure\s+(?:to|of)\b|Failed\s+to\b)")
_WL_FIRM_FAILED_RE = re.compile(r"\b[Yy]our\s+(?:firm|facility|company)\s+failed\s+to\b")


def _wl_first_item_before(text: str, opening: int, start: int) -> int | None:
    """`start` 앞에 있는 위반 항목 1 의 번호 위치. 없으면 None."""
    m = _WL_FIRST_ITEM_RE.search(text, opening, start)
    return m.start() if m else None


def _wl_cut_loses_finding(text: str, opening: int, start: int) -> bool:
    """`start` 에서 시작하면 버려지는 앞부분에 서명이나 위반 판정 문장(F4 상태 판정)이 있는가."""
    if _WL_SIGNATURE_RE.search(text, opening, start):
        return True
    head = _wl_sentence_start(text, start, opening)
    return any(_WL_FIRM_FAILED_RE.search(s)
               or (not _WL_F4_EXCLUDE_RE.search(s) and any(p.search(s) for p in _WL_F4_P1_RES))
               for s in _wl_sentences(text, opening, head))


def _wl_sentence_start(text: str, start: int, floor: int = 0) -> int:
    """`start` 가 든 문장의 첫 글자 위치(`floor` 보다 앞으로는 가지 않는다).

    `_WL_SENTENCE_LOOKBACK` 안에서 문장 경계를 못 찾으면 — 인사말이 그 안에 있으면 인사말 뒤,
    아니면 `start` 그대로(오늘보다 나빠지지 않는다)."""
    lo = max(floor, start - _WL_SENTENCE_LOOKBACK)
    best: int | None = None
    for m in _WL_SENTENCE_BREAK_RE.finditer(text, lo, start + 1):
        if m.end() > start:
            break
        if text[m.start()] == "." and _WL_ABBREV_TAIL_RE.search(text, lo, m.start()):
            continue
        best = m.end()
    if best is not None:
        note = _WL_GLUED_NOTE_RE.match(text, best, start + 1)
        return note.end() if note else best
    return floor if floor and start - floor <= _WL_SENTENCE_LOOKBACK else start


def _skip_wl_leadin(text: str, start: int) -> int:
    """앵커가 잡은 위치가 내용 없는 도입구면 그 **뒤**로 시작점을 옮긴다(못 옮기면 그대로).

    "…observed specific violations including, but not limited to, the following." 는 실제 위반을
    한 글자도 담지 않은 도입구다. 이게 excerpt 맨 앞을 차지하면 하류 300자 절단이 그 한 문장만
    남기고 실제 위반을 다 버린다(상수 주석의 2026-07-20 사고). 도입구를 앵커 직후
    (`_WL_LEADIN_MAX_OFFSET`) 에서만 찾고, 건너뛴 뒤 실질 본문이 `_WL_LEADIN_MIN_TAIL` 이상
    남을 때만 이동한다 — 형식이 다른 편지(번호 목록이 없는 미승인의약품 WL 등)에서 본문을
    잃지 않기 위한 보수적 게이트다.
    """
    m = _WL_LEADIN_RE.search(text, start, start + _WL_LEADIN_MAX_OFFSET)
    if not m:
        return start
    if len(text) - m.end() < _WL_LEADIN_MIN_TAIL:
        return start
    return m.end()


def _wl_leadin_sentence_start(text: str, start: int, head: int) -> int:
    """도입구가 든 문장의 첫머리(`head` 보다 앞으로는 가지 않는다).

    문장 경계를 못 찾으면 `head` — 도입구 조각을 남기느니 앞 문장을 남기지 않는 쪽을 고른다."""
    m = _WL_LEADIN_RE.search(text, start, start + _WL_LEADIN_MAX_OFFSET)
    if not m:
        return head
    s = _wl_sentence_start(text, m.start(), head)
    return head if s >= m.start() else s


# [머리말 보존 2026-12-23] 12월 새 양식은 인사말이 `WARNING LETTER Reference number: 123456 To X:` 다. 판정 구간의
# 시작을 정하는 `_wl_letter_opening` 에는 넣지 않는다(위반항목·등급·지적이 읽는 구간은 그대로 둔다) — 저장 시작점에만 쓴다.
_WL_REFERENCE_SALUTATION_RE = re.compile(
    r"\bWARNING LETTER\s+Reference\s+[Nn]umber:\s+[A-Za-z0-9#.\- ]{1,40}?\s+To\s+[^:]{1,160}?:\s+(?=[A-Z])")


_WL_TITLE_RE = re.compile(r"\bWARNING LETTER\b")


def _wl_storage_opening(text: str, before: int) -> int | None:
    """저장 본문의 첫 글자(인사말 바로 뒤). 모르는 인사말이면 `before`(판정 구간) 앞의 첫 서한 제목부터 —
    받는 이 주소가 함께 담기더라도 서한 앞부분을 말없이 버리지 않는다. 제목도 없으면 None."""
    opening = _wl_letter_opening(text)
    if opening is not None:
        return opening
    m = _WL_REFERENCE_SALUTATION_RE.search(text)
    if m:
        return m.end()
    m = _WL_TITLE_RE.search(text, 0, before)
    return m.start() if m else None


def _extract_wl_body_excerpt(html_text: str) -> str:
    """WL 본문 위반 서술 구간 excerpt(1500자, W1 카드 "왜"용) — 판정 구간부터. 앵커가 없으면 ""."""
    return _extract_wl_body_full(html_text).main[:WL_BODY_MAX_CHARS].strip()


def _extract_wl_body_full(html_text: str) -> WlBody:
    """[WL 심층분석 fan-out] WL 본문 전문(全文, 상한 없음) — 인사말 바로 뒤부터 끝까지. 앵커가 없으면 "".

    [2026-11-10] 저장 단계에서는 자르지 않는다. [2026-12-23] 종전엔 뒤만 안 잘랐고 앞은 판정 구간부터 담아
    머리말(검토한 웹사이트·업체 소재지·조치 요구·회신 기한)과 내용 없는 도입구를 버렸다. 이제 빠짐없이 담고, 판정
    구간의 위치를 `WlBody` 로 함께 넘긴다(`build_wl_item` 이 raw 에 저장). 발췌·판정은 종전과 같은 구간을 읽는다.
    """
    text = _wl_html_to_text(html_text)
    region = _wl_body_region(text) if text else None
    if region is None:
        return WlBody("")
    head, cut, resume = region
    # 도입구 앞에 남길 문장이 없으면 판정 구간은 도입구 뒤부터다. 있으면 도입구를 저장하되 건너뛸 구간으로 적는다.
    kept = bool(text[head:cut].strip())
    main_at = head if kept or cut == resume else resume
    main_at += len(text[main_at:]) - len(text[main_at:].lstrip())
    opening = _wl_storage_opening(text, main_at)
    base = opening if opening is not None and opening < main_at else main_at
    return WlBody(text[base:], main_at - base, (cut - base, resume - base) if kept and cut != resume else None)


# ── [WL 위반항목 결정론 추출 2026-07-20] ────────────────────────────────────────
# FDA cGMP Warning Letter 는 위반을 "번호 + 조항 표제문" 형태로 나열한다:
#     1. Your firm failed to thoroughly investigate any unexplained discrepancy … (21 CFR 211.192).
# 이 표제문을 원문 그대로 뽑아 카드의 **결정론 상세 슬롯**(환각 0)에 싣는다 — FDA 483 의
# `fda_483_observations` 와 완전 동형이다. WL 이 483 과 달리 상세를 못 보여주던 근본 원인이
# "결정론 층 부재 → LLM(deep_analysis fan-out) 단일 경로 의존"이었고, fan-out 이 안 돈 주에는
# 카드가 통째로 비었다(2026-07-20 사고). 이 파서가 그 **바닥**을 만든다.
#
# 표제 판별 신호(실측 2건으로 확정 — 번호만으로는 각주 번호와 구별되지 않는다):
#   ① 번호 뒤 도입부가 "Your firm failed / You failed / … did not …" 계열이고
#   ② 그 문장 안에 근거 조항 `21 CFR …` 인용이 있으며
#   ③ 인용 괄호가 닫힌 뒤 마침표로 표제문이 끝난다
# 셋을 모두 만족할 때만 위반으로 인정한다. 하나라도 없으면 건너뛴다(과소추출 우선 —
# 잘못된 표제를 카드에 싣는 것보다 안전). 번호가 역행/중복하면 버린다(각주 오인식 차단).
_WL_VIOLATION_HEAD_RE = re.compile(
    r"(?<![\w.)])(\d{1,2})\.\s+(?=(?:Your firm|Your|You)\b[^.]{0,80}?\b(?:failed|did not)\b)")
# [2026-11-03] "Your firm failed" 계열이 아닌 표제(PET 21 CFR 212 WL: "2. Procedures to ensure … are not
# adequately followed. (21 CFR 212.30(b)).")는 직전 번호 바로 다음(n+1)이고, 조항 인용 앞에 부정·결함
# 서술이 있고, 인용이 머리 가까이(`_WL_VIOLATION_PLAIN_CFR_WITHIN`) 있을 때만 인정한다(각주 오인식 차단).
_WL_VIOLATION_PLAIN_HEAD_RE = re.compile(r"(?<![\w.)])(\d{1,2})\.\s+(?=[A-Z])")
_WL_VIOLATION_PLAIN_DEFECT_RE = re.compile(
    r"\b(?:not|no|fail\w*|inadequate\w*|without|lack\w*|unable|insufficient\w*)\b", re.I)
_WL_VIOLATION_PLAIN_SKIP_RE = re.compile(r"(?:See|Refer|Id\b|Ibid|Source)", re.I)
_WL_VIOLATION_PLAIN_CFR_WITHIN = 600
_WL_VIOLATION_CFR_RE = re.compile(r"21 CFR\b")
_WL_VIOLATION_END_RE = re.compile(r"\)\s*\.")
_WL_VIOLATION_CITE_RE = re.compile(r"21 CFR \d+\.\d+(?:\([^()\s]{1,6}\))*")
_WL_VIOLATION_LOOKAHEAD = 1200   # 표제문 1개의 최대 길이(그 안에 조항 인용이 없으면 표제 아님)


def extract_wl_violations_from_text(text: str, *, extended: bool = True) -> list[dict[str, str]]:
    """WL 본문 텍스트 → 위반 표제 목록 `[{number, statement, citation[, heading]}]`(순수·결정론).

    `statement` 는 원문 영어 **그대로**(요약·의역 0), `citation` 은 표제문 안에 실제로 적힌 조항을
    등장 순서대로 ` · ` 로 이은 문자열(없으면 ""). 형식별 경계는 `extract_wl_violations_detail`.
    못 뽑으면 빈 리스트 — 호출부는 그때 상세 슬롯을 아예 달지 않는다.
    """
    return extract_wl_violations_detail(text, extended=extended)[0]


def _extract_wl_violations_f1(text: str, end_re: "re.Pattern[str]") -> list[dict[str, str]]:
    """F1(번호 + `Your firm failed … (21 CFR …).`) — 2026-07-20 원 파서. `end_re` 만 F1b 에서 넓힌다."""
    if not text:
        return []
    out: list[dict[str, str]] = []
    last_num = 0
    heads: dict[int, tuple[int, int, bool]] = {}   # 시작 위치 → (머리 끝, 번호, 표준 머리 여부)
    for m in _WL_VIOLATION_HEAD_RE.finditer(text):
        heads[m.start()] = (m.end(), int(m.group(1)), True)
    for m in _WL_VIOLATION_PLAIN_HEAD_RE.finditer(text):
        heads.setdefault(m.start(), (m.end(), int(m.group(1)), False))
    for pos in sorted(heads):
        h_end, num, standard = heads[pos]
        seg = text[h_end:h_end + _WL_VIOLATION_LOOKAHEAD]
        cfr = _WL_VIOLATION_CFR_RE.search(seg)
        if not cfr:
            continue                       # ② 조항 인용 없음 → 표제 아님
        if not standard and (
                num != last_num + 1 or cfr.start() > _WL_VIOLATION_PLAIN_CFR_WITHIN
                or _WL_VIOLATION_PLAIN_SKIP_RE.match(seg)
                or not _WL_VIOLATION_PLAIN_DEFECT_RE.search(seg[:cfr.start()])):
            continue
        end = end_re.search(seg, cfr.end())
        if not end:
            continue                       # ③ 표제문 종결 미확인 → 버린다
        if num <= last_num:
            continue                       # 번호 역행/중복 → 각주 등 오인식
        last_num = num
        statement = " ".join(seg[:end.end()].split())
        cites = list(dict.fromkeys(_WL_VIOLATION_CITE_RE.findall(statement)))
        out.append({"number": str(num), "statement": statement,
                    "citation": " · ".join(cites)})
    return out


# ── [WL 위반항목 형식 확장 2026-11-23] ───────────────────────────────────────────────
# 데이터품질팀 재현(공유 노트 wl_violations_repro_1123.md · tests/test_wl_violations_repro_1123.py):
# F1(번호 + 'Your firm failed … (21 CFR …).') 밖의 서한이 빈 목록으로 남았다. 대표 결정(11-22) —
# 비CGMP 경고서한도 위반항목 필수, 원문 문장 그대로·지어내기 금지. 공통 규칙:
#   · statement 는 원문 한 문장 그대로(공백만 정규화). 요약·의역·문장 잇기 0.
#   · heading 은 닫힌 어휘(`_WL_F4_HEADINGS`)에 있는 원문 소제목만. 밖이면 키를 달지 않는다.
#   · citation 은 그 문장 안에 실제로 적힌 조항만(21 CFR · section NNN). 없으면 "".
#   · F1 결과는 바이트 동일. 새 형식은 앞 형식이 빈 목록일 때만 차례로(F1b → F2 → F3 → F3b → F4).
#   · 못 뽑으면 빈 목록 + 사유(`wl_violations_status`) — 호출부(build_wl_item)가 raw 에 남긴다.
_WL_VIOLATION_END_F1B_RE = re.compile(r"[)\]]\s*\.")          # F1b: '[21 CFR 211.192].' 대괄호 종결
_WL_SENT_CITE_END_RE = re.compile(r"[)\]]\s*\.$")             # F3b: 문장이 인용 괄호로 끝난다
# 문장 끝: 마침표류(+닫는 따옴표) 또는 라벨 인용 출처 꼬리 '[from your product’s label]'(뒤 문장과 마침표 없이 붙는다).
_WL_SENT_BREAK_RE = re.compile(r"([.?!][\"”’)]?|\[from [^\]]{1,80}\])\s+(?=[A-Z“\"]|\d{1,2}\s+[A-Z])")
_WL_SENT_ABBREV = frozenset({"U.S", "U.S.C", "Co", "No", "Nos", "Mr", "Ms", "Mrs", "Dr", "e.g", "i.e",
                             "vs", "St", "al", "approx", "Fig", "Ref", "Vol", "Sec", "Corp"})
_WL_SENT_TOKEN_RE = re.compile(r"([A-Za-z][A-Za-z.]*)$")
_WL_FOOTNOTE_LEAD_RE = re.compile(r"^\d{1,2}\s+(?=[A-Z“\"])")
# 평문 본문에서 문장 머리에 붙어 버린 소제목(조제약국 서한 'Violations of the FDCA Adulterated Drug Products The FDA
# investigator noted …'). 닫힌 목록만 떼고 문장은 원문 그대로 둔다(소제목은 문장이 아니다).
_WL_GLUED_HEAD_RES = (
    re.compile(r"^Violations of the (?:FDCA|FD&C Act|Federal Food, Drug, and Cosmetic Act)\s+(?=[A-Z])"),
    re.compile(r"^(?:Adulterated|Misbranded) Drug Products\s+(?=[A-Z“\"])"),
)
_WL_REGION_START_RE = re.compile(
    r"Violations of the Federal Food, Drug, and Cosmetic Act|The following (?:are )?(?:deviations|violations)\b"
    r"|(?:deviations|violations) including, but not limited to, the following")
_WL_CONCLUSION_RE = re.compile(r"(?:(?<=[.?!”\")\]] )|^)Conclusion\b")
_WL_F1_HEAD_SENT_RE = re.compile(r"^(?:Your firm|Your|You)\b[^.]{0,80}?\b(?:failed|did not)\b")
_WL_F2_HEAD_RE = re.compile(r"(?<![\w.)])(\d{1,2})\.\s+(?=Failure (?:to|of)\b)")
_WL_FAILURE_SENT_RE = re.compile(r"^Failure (?:to|of)\b")
_WL_F3_LEAD_RE = re.compile(
    r"The following (?:are )?(?:deviations|violations)(?: (?:were|are))? identified during our "
    r"(?:inspection|review)(?: and (?:inspection|review))?\.\s+As a reminder, this is not an "
    r"all-inclusive list of [^.]{0,160}\.\s+")
# F4 닫힌 어휘 소제목(원문 표본 확인분만 — 늘릴 때는 원문 표본을 보고 추가). 긴 것부터.
_WL_F4_HEADINGS = (
    "Unapproved New Drug and Unlicensed Biological Product Violations",
    "Unapproved New Drug Violations",
    "Misbranded Drug Violations",
    "False or Misleading Risk Presentation",
    "Refusal to Provide Records",
)
_WL_F4_HEADING_RE = re.compile(
    r"(?:(?<=[.?!:”\")\]] )|^)(" + "|".join(re.escape(h) for h in _WL_F4_HEADINGS) + r")(?= [A-Z“\"]|$)")
_WL_F4_P1_RES = tuple(re.compile(p) for p in (
    r"\b(?:is|are)\s+(?:an?\s+)?(?:unapproved new drugs?|misbranded(?:\s+drugs?)?|adulterated)\b.*?"
    r"\b(?:under|within the meaning of|in violation of)\s+sections?\s+\d{3}",
    r"\b(?:renders?|causes?|causing)\b.*?\b(?:misbranded|adulterated)\s+under\s+sections?\s+\d{3}",
    r"\bYou failed to obtain approved applications?\s+pursuant to section 505\b",
    r"\bUnder section 501\(j\).*?\badulterated\b",
    r"\b(?:is|are)\s+(?:false or\s+)?misleading because\b",
    r"\bmisbrands?\b.*?\bin violation of\b",
))
_WL_F4_P2_RES = tuple(re.compile(p) for p in (
    r"\bviolates?\s+sections?\s+301\(",
    r"\bprohibited act under section 301\(",
    r"\bis prohibited under section 301\(",
))
# 정의·안내 문장 제외. CGMP 머리말('Because your methods, facilities, or controls …')도 뺀다 — CGMP 서한의
# 위반은 F1~F3b 의 표제여야 하고, 거기서 못 뽑으면 빈 목록 + 사유로 남겨 상시 점검에 걸리게 한다.
_WL_F4_EXCLUDE_RE = re.compile(
    r"\bif\b|\bas defined\b|^With certain exceptions|^A drug is\b|\bappears? to be\b|\bmay be detained\b"
    r"|^We may\b|\bmay (?:also )?(?:render|cause|be)\b|^Please be advised\b|\brecommend|\bbecause your methods, facilities, or controls", re.I)
_WL_SECTION_LIST_RE = re.compile(
    r"\bsections?\s+(\d{3}[A-Za-z]?(?:\([0-9A-Za-z]{1,6}\))*"
    r"(?:\s*(?:,\s*and|,|and|or)\s+\d{3}[A-Za-z]?(?:\([0-9A-Za-z]{1,6}\))*)*)")
_WL_SECTION_TOKEN_RE = re.compile(r"\d{3}[A-Za-z]?(?:\([0-9A-Za-z]{1,6}\))*")
_WL_PHS_ACT_RE = re.compile(r"\s*of the (?:Public Health Service Act|PHS Act)\b")
_WL_BODY_HEAD_TRUNCATED_RE = re.compile(r"^\s*(?:Specifically,|\d{1,2}\s+As described|Conclusion\b)")


# [2026-12-23] 저장 본문의 첫머리가 서한의 시작이 아닌 형태. 중간부터 시작한 50통의 첫 문장을 읽고 정했다: 앞말을 잇는
# 접속어, 소문자·주소 조각, 실사 중의 일을 이야기하는 문장, 그리고 모르는 인사말이라 제목부터 담은 본문(양식 추가 필요).
_WL_BODY_OPENING_LOST_RE = re.compile(
    r"^(?:\d{1,2}\s+)?(?:[a-z/]|WARNING LETTER\b"
    r"|(?:However|Furthermore|Additionally|In addition|Although|As such|Therefore|For example|Finally|Specifically|Conclusion"
    r"|An example of|Among the|These violations|You should take|As described below|As previously|Evidence obtained"
    r"|The results of|The claims on|We observed that you also|This inspection resulted|CGMP requirements when"
    r"|During (?:the|our) inspection)\b)")


def wl_body_opening_lost(text: str) -> bool:
    """저장 본문(머리말 포함 전문)이 서한의 첫 문장이 아닌 곳에서 시작하는 듯한가 — 매일 점검용."""
    return bool(_WL_BODY_OPENING_LOST_RE.match(" ".join(text[:400].split())))


def wl_body_head_truncated(text: str) -> bool:
    """저장 본문이 위반 문장 뒤의 문단이나 각주에서 시작하는 알려진 형태인가."""
    return bool(_WL_BODY_HEAD_TRUNCATED_RE.match(" ".join(text.split())))

# 빈 목록 사유(`wl_violations_status`) — 닫힌 목록.
WL_VIOLATIONS_STATUS_OUT_OF_SCOPE = "out_of_scope"            # 관련도 Unrelated·담배센터 — F2~F4 미적용
WL_VIOLATIONS_STATUS_BODY_HEAD_TRUNCATED = "body_head_truncated"  # 저장 본문이 'Specifically,'·각주로 시작
WL_VIOLATIONS_STATUS_UNSUPPORTED = "unsupported_format"
WL_VIOLATIONS_STATUS_OPDP = "opdp_promotional"
WL_VIOLATIONS_STATUS_DSCSA_OFFSET = "dscsa_numbering_offset"
WL_VIOLATIONS_STATUS_NARRATIVE_CGMP = "narrative_cgmp"
WL_VIOLATIONS_STATUS_NON_DRUG = "non_drug_scope"
WL_VIOLATIONS_SCOPE_STATUSES = (WL_VIOLATIONS_STATUS_OUT_OF_SCOPE, WL_VIOLATIONS_STATUS_OPDP,
                               WL_VIOLATIONS_STATUS_DSCSA_OFFSET, WL_VIOLATIONS_STATUS_NARRATIVE_CGMP,
                               WL_VIOLATIONS_STATUS_NON_DRUG)
WL_VIOLATIONS_STATUSES = (*WL_VIOLATIONS_SCOPE_STATUSES, WL_VIOLATIONS_STATUS_BODY_HEAD_TRUNCATED,
                          WL_VIOLATIONS_STATUS_UNSUPPORTED)
WL_VIOLATION_FORMATS = ("F1", "F1b", "F2", "F3", "F3b", "F4", "F5", "F6", "F7",
                        "F8a", "F8b", "F8c", "F8d", "F8e")


def _wl_sentence_end(t: str, start: int, limit: int) -> int:
    """`t[start:]` 의 첫 문장 끝(마침표 포함 위치 다음). 약어(U.S.·Co.·No. 등) 뒤는 끊지 않는다."""
    for m in _WL_SENT_BREAK_RE.finditer(t, start, limit):
        tok = _WL_SENT_TOKEN_RE.search(t, max(start, m.start() - 12), m.start())
        if tok and tok.group(1) in _WL_SENT_ABBREV:
            continue
        return m.end(1)
    return limit


def _wl_sentences(t: str, start: int, end: int) -> list[str]:
    """`t[start:end]` 를 문장으로 자른다(평문 본문 — 각주 번호 머리는 떼고, 공백만 정규화)."""
    out: list[str] = []
    pos = start
    while pos < end:
        while pos < end and t[pos] == " ":
            pos += 1
        if pos >= end:
            break
        stop = _wl_sentence_end(t, pos, end)
        s = _WL_FOOTNOTE_LEAD_RE.sub("", t[pos:stop].strip())
        for head_re in _WL_GLUED_HEAD_RES:
            s = head_re.sub("", s)
        if s:
            out.append(s)
        pos = stop
    return out


def _wl_citations(statement: str) -> str:
    """문장 안에 실제로 적힌 조항만 — `21 CFR …` 과 `section(s) NNN(..)` (법 이름이 PHS Act 면 그대로)."""
    cites: list[str] = list(_WL_VIOLATION_CITE_RE.findall(statement))
    for m in _WL_SECTION_LIST_RE.finditer(statement):
        act = "PHS Act" if _WL_PHS_ACT_RE.match(statement, m.end()) else "FD&C Act"
        cites.extend(f"{act} {tok}" for tok in _WL_SECTION_TOKEN_RE.findall(m.group(1)))
    return " · ".join(dict.fromkeys(cites))


def _wl_row(num: int, statement: str, heading: str = "") -> dict[str, str]:
    row = {"number": str(num), "statement": statement, "citation": _wl_citations(statement)}
    if heading:                       # 빈 소제목은 키 미추가 — 기존 골든·카드 계약 불변
        row["heading"] = heading
    return row


def _wl_violation_region(t: str) -> tuple[int, int] | None:
    """위반 구간: 'Violations of the FD&C Act' / 'The following (are) deviations|violations' ~ 'Conclusion' 앞."""
    m = _WL_REGION_START_RE.search(t)
    if not m:
        return None
    c = _WL_CONCLUSION_RE.search(t, m.end())
    return m.start(), (c.start() if c else len(t))


def _extract_wl_f2(t: str, region: tuple[int, int]) -> list[dict[str, str]]:
    """F2 — API 서한 'N. Failure (to|of) …' 번호 표제. 표제 = 번호 뒤 첫 문장, 번호는 1부터 연속만."""
    out: list[dict[str, str]] = []
    expect = 1
    for m in _WL_F2_HEAD_RE.finditer(t, region[0], region[1]):
        if int(m.group(1)) != expect:
            continue
        stop = _wl_sentence_end(t, m.end(), region[1])
        out.append(_wl_row(expect, t[m.end():stop].strip()))
        expect += 1
    return out


def _extract_wl_f3(t: str, region: tuple[int, int]) -> list[dict[str, str]]:
    """F3 — 번호 없는 단일 표제: 'The following … identified during our review. As a reminder, … .' 바로 다음 문장."""
    m = _WL_F3_LEAD_RE.search(t, region[0], region[1])
    if not m:
        return []
    s = _wl_sentences(t, m.end(), _wl_sentence_end(t, m.end(), region[1]))
    if s and (_WL_FAILURE_SENT_RE.match(s[0]) or _WL_F1_HEAD_SENT_RE.match(s[0])):
        return [_wl_row(1, s[0])]
    return []


def _extract_wl_f3b(t: str, region: tuple[int, int]) -> list[dict[str, str]]:
    """F3b — 번호 없는 'Your firm … failed … (21 CFR …).' 문장. F1 머리·종결 규칙을 번호 없이, 등장 순서대로."""
    out: list[dict[str, str]] = []
    for s in _wl_sentences(t, region[0], region[1]):
        if (_WL_F1_HEAD_SENT_RE.match(s) and _WL_VIOLATION_CFR_RE.search(s)
                and _WL_SENT_CITE_END_RE.search(s)):
            if s not in (r["statement"] for r in out):
                out.append(_wl_row(len(out) + 1, s))
    return out


def _wl_f4_pick(sentences: list[str]) -> str:
    for pats in (_WL_F4_P1_RES, _WL_F4_P2_RES):
        for s in sentences:
            if _WL_F4_EXCLUDE_RE.search(s):
                continue
            if any(p.search(s) for p in pats):
                return s
    return ""


def _extract_wl_f4(t: str) -> list[dict[str, str]]:
    """F4 — 법 조항 판정 문장. 닫힌 어휘 소제목 구간마다 첫 판정 문장 1개(P1 상태 → 없으면 P2 금지행위).
    소제목이 하나도 없으면 편지 전체(결론 앞)에서 1개."""
    c = _WL_CONCLUSION_RE.search(t)
    body_end = c.start() if c else len(t)
    heads = list(_WL_F4_HEADING_RE.finditer(t, 0, body_end))
    out: list[dict[str, str]] = []
    if not heads:
        s = _wl_f4_pick(_wl_sentences(t, 0, body_end))
        return [_wl_row(1, s)] if s else []
    for i, h in enumerate(heads):
        sec_end = heads[i + 1].start() if i + 1 < len(heads) else body_end
        s = _wl_f4_pick(_wl_sentences(t, h.end(), sec_end))
        if s:
            out.append(_wl_row(len(out) + 1, s, h.group(1)))
    if not out:
        # 소제목 아래엔 판정 문장이 없고 머리말에만 있는 서한(기록 제공 거부 00ae·7e75 — 판정 문장이
        # 'Refusal to Provide Records' 소제목보다 앞). 편지 전체에서 1개, 소제목은 달지 않는다(그 아래 문장이 아님).
        s = _wl_f4_pick(_wl_sentences(t, 0, body_end))
        return [_wl_row(1, s)] if s else []
    return out


# ── [지원 형식 확장 2026-11-24] F5·F6 ───────────────────────────────────────────────
# 11-23 수리 뒤에도 남은 '지원 형식 밖'(unsupported_format 58 + 앞부분 복원분)의 실서한을 분류해 추가한 두 형식이다.
# F5 — 번호 표제(`1.` · `1)`) 가 연속으로 이어진다: ① `N. Failure to …` (API 704(a)(4)·CGMP 번호 표제, 인용 없이 문장으로 끝남)
#      ② `N) Failure to … [21 CFR 1271.80(c)].` (인체세포·조직 HCT/P) ③ `N. Your firm … (FD&C Act Section 503(e))`
#      (DSCSA 도매유통). 표제는 번호 뒤 첫 문장이되, 인용 괄호 바로 뒤에 마침표 없이 본문이 이어지면 인용 끝까지.
# F6 — 번호 없는 BIMO(임상시험자·IRB·스폰서) 표제: `You failed to … [21 CFR 312.60].` 등장 순서대로.
# 둘 다 F4 뒤에 시도한다(앞 형식이 이미 뽑은 서한의 결과는 바뀌지 않는다 — 회귀 0).
_WL_F5_HEAD_RE = re.compile(r"(?<![\w.)(])(\d{1,2})[.)]\s+(?=(?:Failure (?:to|of)\b|(?:Your firm|Your|You)\b))")
_WL_DSCSA_RE = re.compile(r"\b(?:Drug Supply Chain Security Act|DSCSA)\b", re.I)
_WL_DSCSA_SECTION_582_RE = re.compile(r"\bsections?\s+582\b|\b360eee-1\b", re.I)
_WL_DSCSA_WHOLESALE_RE = re.compile(r"\bsections?\s+503\(e\)", re.I)
_WL_OPDP_RE = re.compile(r"\b(?:Office of Prescription Drug Promotion|OPDP)\b", re.I)
_WL_PROMOTIONAL_VIOLATION_RE = re.compile(
    r"(?:^|(?<=[.!?] ))Your promotional (?:communications?|materials?|claims?) "
    r"(?:is|are|was|were) (?:false(?: or misleading)?|misleading)\b"
    # [2026-12-23] OPDP 정형 결론 문장: 'Thus, the video misbrands Zepbound … within the meaning of the … Act'
    # (Eli Lilly) · 'Thus, the promotional materials misbrand your … within the meaning of the FD&C Act'(Imprimis).
    r"|(?<=[.!?] )Thus, the (?:video|promotional (?:communications?|materials?)) misbrands? [^.]{1,160}? "
    r"within the meaning of the F", re.I)
_WL_NON_DRUG_RE = re.compile(
    r"\bfecal microbiota (?:transplant(?:ation|s)?|products?)\b"
    r"|\bivermectin\b.{0,160}\b(?:for sale|for purchase|sold|selling)\b"
    r"|\b(?:offer(?:s|ed|ing)?|market(?:s|ed|ing)?|sell(?:s|ing)?|sold)\b.{0,120}\bivermectin\b", re.I)
_WL_DRUG_CGMP_RE = re.compile(
    r"\b(?:CGMP|current good manufacturing practice)s?\b"
    r"|\b21 CFR (?:parts? )?(?:210|211)\b|\b501\(a\)\(2\)\(B\)", re.I)
_WL_CGMP_DEFICIENCY_RE = re.compile(
    r"\b(?:violations?|deviations?|deficienc(?:y|ies)|fail(?:ed|ure)|did not|inadequate)\b", re.I)
_WL_NUMBERED_HEAD_RE = re.compile(r"(?<![\w.])(?:\(\d{1,2}\)|\d{1,2}[.)])\s+[A-Z]")
_WL_F5_CITE_GROUP_RE = re.compile(
    r"\[[^\[\]]{0,160}?(?:CFR|Act|[Ss]ection)[^\[\]]{0,160}?\]"
    r"|\((?:[^()]|\([^()]*\)|\((?:[^()]|\([^()]*\))*\))*?(?:21 CFR|FD&C Act|PHS Act|[Ss]ection \d{3})"
    r"(?:[^()]|\([^()]*\)|\((?:[^()]|\([^()]*\))*\))*\)")
_WL_F5_MAX_STATEMENT = 1200
_WL_F6_HEAD_RE = re.compile(
    r"(?:(?<=[.?!:”\")\]] )|^)((?:You|Your firm|Your)\b[^.\[\]]{0,40}?\b(?:failed|did not)\b[^\[\]]{5,700}?"
    r"\[(?:21 CFR|Section|section)[^\[\]]{3,160}\])(?:\.|(?=\s))")


def _wl_f5_statement(t: str, start: int, limit: int) -> tuple[str, int]:
    """번호 표제 1개의 문장(원문 그대로)과 끝 위치. 못 자르면 ("", start)."""
    s_end = _wl_sentence_end(t, start, limit)
    cite = _WL_F5_CITE_GROUP_RE.search(t, start, s_end if s_end > start else limit)
    end = s_end
    if cite is None:
        # 문장 끝 앞에서 인용이 안 잡혔어도, 마침표 없이 인용으로 끝나고 본문이 이어지는 표제가 있다.
        wide = _WL_F5_CITE_GROUP_RE.search(t, start, min(limit, start + 400))
        if wide is not None and re.match(r"\s+[A-Z]", t[wide.end():wide.end() + 3]) \
                and not re.search(r"[.?!]\s+[A-Z]", t[start:wide.start()]):
            end = wide.end()
    elif re.match(r"\.?\s+[A-Z“\"]", t[cite.end():cite.end() + 3]) and cite.end() < s_end:
        end = cite.end() + (1 if t[cite.end():cite.end() + 1] == "." else 0)
    stmt = t[start:end].strip()
    if not stmt or len(stmt) > _WL_F5_MAX_STATEMENT:
        return "", start
    return stmt, end


def _wl_dscsa_starts_at_two(t: str) -> bool:
    first = _WL_F5_HEAD_RE.search(t)
    if not first or first.group(1) != "2":
        return False
    if _WL_DSCSA_RE.search(t):
        return True
    next_head = _WL_F5_HEAD_RE.search(t, first.end())
    stmt, _ = _wl_f5_statement(t, first.end(), next_head.start() if next_head else len(t))
    return bool(_WL_DSCSA_SECTION_582_RE.search(stmt))


def _extract_wl_f5(t: str, *, dscsa_offset: bool = False,
                   head_re: "re.Pattern[str]" = _WL_F5_HEAD_RE) -> list[dict[str, str]]:
    """F5 — 연속 번호 표제. DSCSA 예외는 2부터 모든 후보 표제가 조건을 충족해야 한다."""
    c = _WL_CONCLUSION_RE.search(t)
    limit = c.start() if c else len(t)
    out: list[dict[str, str]] = []
    expect = 2 if dscsa_offset else 1
    heads = list(head_re.finditer(t, 0, limit))
    for i, m in enumerate(heads):
        if int(m.group(1)) != expect:
            if dscsa_offset:
                return []
            continue
        stop = heads[i + 1].start() if dscsa_offset and i + 1 < len(heads) else limit
        stmt, _end = _wl_f5_statement(t, m.end(), stop)
        if dscsa_offset and not (_WL_DSCSA_SECTION_582_RE.search(stmt) or _WL_DSCSA_WHOLESALE_RE.search(stmt)):
            return []
        if not stmt:
            continue
        # 표제 형태 확인: 결함 서술('Failure …')이거나 인용을 단 문장이어야 한다.
        if not (_WL_FAILURE_SENT_RE.match(stmt) or _wl_citations(stmt) or _WL_F5_CITE_GROUP_RE.search(stmt)):
            if dscsa_offset:
                return []
            continue
        row = _wl_row(expect, stmt)
        if not row["citation"]:           # 'FD&C Act Section 503(e)' 처럼 기존 인용 추출기가 못 읽는 괄호 인용 — 문장 안 글자 그대로
            groups = [g[1:-1].strip() for g in _WL_F5_CITE_GROUP_RE.findall(stmt)]
            row["citation"] = " · ".join(dict.fromkeys(g for g in groups if g))
        out.append(row)
        expect += 1
    return out


def _extract_wl_f6(t: str) -> list[dict[str, str]]:
    """F6 — 번호 없는 'You failed … [21 CFR …].' 표제(BIMO). 등장 순서대로, 같은 문장은 한 번만."""
    c = _WL_CONCLUSION_RE.search(t)
    limit = c.start() if c else len(t)
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in _WL_F6_HEAD_RE.finditer(t, 0, limit):
        stmt = m.group(1).strip()
        end = m.end(1)
        if t[end:end + 1] == ".":
            stmt += "."
        if stmt in seen:
            continue
        seen.add(stmt)
        out.append(_wl_row(len(out) + 1, stmt))
    return out


def _wl_violations_scope_reason(t: str, *, issuing_office: str = "") -> str:
    conclusion = _WL_CONCLUSION_RE.search(t)
    findings = t[:conclusion.start()] if conclusion else t
    if _WL_OPDP_RE.search(issuing_office) or _WL_PROMOTIONAL_VIOLATION_RE.search(findings):
        return WL_VIOLATIONS_STATUS_OPDP
    if _wl_dscsa_starts_at_two(findings):
        return WL_VIOLATIONS_STATUS_DSCSA_OFFSET
    if _WL_NON_DRUG_RE.search(findings):
        return WL_VIOLATIONS_STATUS_NON_DRUG
    if (_WL_DRUG_CGMP_RE.search(findings) and _WL_CGMP_DEFICIENCY_RE.search(findings)
            and not _WL_NUMBERED_HEAD_RE.search(findings)):
        return WL_VIOLATIONS_STATUS_NARRATIVE_CGMP
    return ""


_WL_GLP_CITE_RE = re.compile(r"\b(?:21\s+CFR|Section)\s+58\.\d+\b(?:\([0-9a-z]+\))*", re.I)
_WL_GLP_CONTEXT_RE = re.compile(
    r"\b(?:GLP(?!\s*[-‐‑–]?\s*[12](?!\d))|good\s+laboratory\s+practices?|21\s+CFR\s+Part\s+58)\b", re.I)
_WL_GLP_DEFECT_RE = re.compile(r"\b(?:failed\s+to|did\s+not|failure\s+(?:to|of))\b", re.I)
_WL_GLP_GUIDANCE_RE = re.compile(r"^(?:If|See|Refer|Please|Under)\b", re.I)


def is_wl_glp(raw: dict[str, Any]) -> bool:
    """제목·저장 본문의 GLP 용어/Part 58 인용으로 감사 대상을 찾는다."""
    return any(_WL_GLP_CONTEXT_RE.search(value) or _WL_GLP_CITE_RE.search(value)
               for value in (str(raw.get("subject") or ""), main_body(raw)))


def _extract_wl_f7(t: str) -> list[dict[str, str]]:
    """F7 — Part 58 인용과 결함 서술이 한 문장에 있는 GLP 위반."""
    conclusion = _WL_CONCLUSION_RE.search(t)
    end = conclusion.start() if conclusion else len(t)
    if not _WL_GLP_CITE_RE.search(t, 0, end):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    start = 0
    heads = [(m.start(), m.end() - 1) for m in _WL_NUMBERED_HEAD_RE.finditer(t, 0, end)]
    for stop, next_start in [*heads, (end, end)]:
        for statement in _wl_sentences(t, start, stop):
            cites = _WL_GLP_CITE_RE.findall(statement)
            if (cites and _WL_GLP_DEFECT_RE.search(statement) and not _WL_GLP_GUIDANCE_RE.search(statement)
                    and statement not in seen):
                seen.add(statement)
                out.append({"number": str(len(out) + 1), "statement": statement,
                            "citation": " · ".join(dict.fromkeys(cites))})
        start = next_start
    return out


# ── [지원 형식 확장 2026-12-23] F8a~F8e ─────────────────────────────────────────────
# 12-22 '지원 형식 밖' 19건을 원문과 대조해 나온 문장 형식이다. **F1~F7 이 모두 빈 목록일 때만** 본다 — 이미 위반항목이
# 있는 서한의 결과는 바뀌지 않는다. 문장은 앞 형식과 똑같이 원문 글자 그대로다.
# F8a — 번호와 글자가 붙은 HCT/P 표제 `1)Failure to test … [21 CFR 1271.85(a)].`(Green Valley)
# F8b — 도입구 뒤 번호 없는 `Your firm failed … (21 CFR 211.192).` 저장 본문은 도입구를 떼므로 구간 표지가 없다(Abraxis)
# F8c — 번호 없는 BIMO 표제가 'Failure to submit INDs … [21 CFR 312.20 …].' 이거나 한 문장에 조항이 둘(Kaleido·Bender)
# F8d — 조항 없는 번호 소제목 `1. Lack of adequate laboratory control mechanisms Your firm …`(시험기관, 2개 이상 연속일 때만)
# F8e — F4 목록 밖의 판정 문장(`… misbrands the drugs under section 503(b)(1)` · `… are both unapproved new drugs and …`)
_WL_F8A_HEAD_RE = re.compile(r"(?<![\w.)(])(\d{1,2})\)\s*(?=Failure (?:to|of)\b)")
_WL_F8C_HEAD_RE = re.compile(r"(?:(?<=[.?!:”\")\]] )|^)(?=(?:(?:You|Your firm) failed|Failure) (?:to|of)\b)")
_WL_F8C_CITE_RE = re.compile(r"\[21 CFR [^\[\]]{3,160}\]\.$")
_WL_F8D_HEAD_RE = re.compile(
    r"(?<![\w.)(])(\d{1,2})\.\s+(Lack of [a-z][^.;:]{5,100}?)(?=\s+(?:Your|You|The|In|During|We|On)\s)")
_WL_F8E_RES = (
    re.compile(r"\bmisbrands?\b.*?\bunder\s+sections?\s+\d{3}"),
    re.compile(r"\byour products are both unapproved new drugs and unlicensed biological products\b"),
)


def _extract_wl_f8c(t: str, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    pos = 0
    while (m := _WL_F8C_HEAD_RE.search(t, pos, limit)) is not None:
        stop = _wl_sentence_end(t, m.start(), limit)
        stmt = t[m.start():stop].strip()
        pos = max(stop, m.start() + 1)
        if (_WL_F8C_CITE_RE.search(stmt) and len(stmt) <= _WL_F5_MAX_STATEMENT
                and stmt not in (r["statement"] for r in out)):
            out.append(_wl_row(len(out) + 1, stmt))
    return out


def _extract_wl_f8d(t: str, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for m in _WL_F8D_HEAD_RE.finditer(t, 0, limit):
        if int(m.group(1)) == len(out) + 1:
            out.append(_wl_row(len(out) + 1, m.group(2)))
    return out if len(out) >= 2 else []


def _extract_wl_f8(t: str) -> tuple[list[dict[str, str]], str]:
    """F8a~F8e 를 차례로 본다 → (위반항목, 형식). 없으면 ([], "")."""
    c = _WL_CONCLUSION_RE.search(t)
    limit = c.start() if c else len(t)
    rows = _extract_wl_f5(t, head_re=_WL_F8A_HEAD_RE)
    if rows:
        return rows, "F8a"
    lead = _WL_LEADIN_RE.search(t, 0, limit)
    rows = _extract_wl_f3b(t, (lead.end() if lead else 0, limit))
    if rows:
        return rows, "F8b"
    rows = _extract_wl_f8c(t, limit)
    if rows:
        return rows, "F8c"
    rows = _extract_wl_f8d(t, limit)
    if rows:
        return rows, "F8d"
    for s in _wl_sentences(t, 0, limit):
        if not _WL_F4_EXCLUDE_RE.search(s) and any(p.search(s) for p in _WL_F8E_RES):
            return [_wl_row(1, s)], "F8e"
    return [], ""


def extract_wl_violations_detail(
    text: str, *, extended: bool = True, issuing_office: str = "",
) -> tuple[list[dict[str, str]], str]:
    """WL 본문 → (위반항목, 형식 또는 빈 사유). 일일 수집·과거분 백필·WL 복구·재추출이 모두 이 함수
    (`build_wl_item` 경유)를 부른다 — 경로마다 규칙이 갈라지는 일을 막는다.

    형식(`WL_VIOLATION_FORMATS`): F1 → F1b → F2 → F3 → F3b → F4 → F5 → F6 → F7 → F8a~F8e, 앞 형식이 빈 목록일 때만
    다음을 시도.
    `extended=False`(관련도 Unrelated·담배센터)면 F1·F1b 만 — 비의약 서한에 법 조항 문장이 붙지 않게.
    빈 목록이면 두 번째 값이 사유(`WL_VIOLATIONS_STATUSES`), 본문 자체가 없으면 "".
    """
    if not text or not text.strip():
        return [], ""
    rows = _extract_wl_violations_f1(text, _WL_VIOLATION_END_RE)
    if rows:
        return rows, "F1"
    rows = _extract_wl_violations_f1(text, _WL_VIOLATION_END_F1B_RE)
    if rows:
        return rows, "F1b"
    t = " ".join(text.split())
    if extended:
        region = _wl_violation_region(t)
        if region:
            for fmt, fn in (("F2", _extract_wl_f2), ("F3", _extract_wl_f3), ("F3b", _extract_wl_f3b)):
                rows = fn(t, region)
                if rows:
                    return rows, fmt
        rows = _extract_wl_f4(t)
        if rows:
            return rows, "F4"
        for fmt, fn in (("F5", _extract_wl_f5), ("F6", _extract_wl_f6)):
            rows = fn(t)
            if rows:
                return rows, fmt
        conclusion = _WL_CONCLUSION_RE.search(t)
        findings = t[:conclusion.start()] if conclusion else t
        if _wl_dscsa_starts_at_two(findings):
            rows = _extract_wl_f5(findings, dscsa_offset=True)
            if rows:
                return rows, "F5"
        rows = _extract_wl_f7(t)
        if rows:
            return rows, "F7"
        rows, fmt = _extract_wl_f8(t)
        if rows:
            return rows, fmt
    if wl_body_head_truncated(t):
        return [], WL_VIOLATIONS_STATUS_BODY_HEAD_TRUNCATED
    scope_reason = _wl_violations_scope_reason(t, issuing_office=issuing_office)
    if scope_reason:
        return [], scope_reason
    if not extended:
        return [], WL_VIOLATIONS_STATUS_OUT_OF_SCOPE
    return [], WL_VIOLATIONS_STATUS_UNSUPPORTED


def wl_violations_gap_kind(raw: dict[str, Any]) -> str:
    """WL raw 1행의 위반항목 상태 — "" (본문 없음) · "filled" · 사유(`WL_VIOLATIONS_STATUSES`) · "unmarked".

    "unmarked" = 본문이 있는데 위반항목도 사유 표식도 없다 → 추출을 부르지 않은 경로로 들어온 행
    (10-28 이전 백필 `_wl_item_from_row` 770행이 정확히 이 모양). 일일 수집 요약(health)·내용 완전성 감시·
    재추출 도구가 이 한 함수로 센다."""
    if not isinstance(raw, dict):
        return ""
    body = main_body(raw)
    if not body.strip():
        return ""
    if isinstance(raw.get("wl_violations"), list) and raw["wl_violations"]:
        return "filled"
    status = str(raw.get("wl_violations_status") or "")
    if status in (WL_VIOLATIONS_STATUS_UNSUPPORTED, WL_VIOLATIONS_STATUS_OUT_OF_SCOPE, WL_VIOLATIONS_STATUS_OPDP):
        reason = _wl_violations_scope_reason(
            " ".join(body.split()), issuing_office=str(raw.get("issuing_office") or ""))
        return reason or (WL_VIOLATIONS_STATUS_UNSUPPORTED if status == WL_VIOLATIONS_STATUS_OPDP else status)
    return status if status in WL_VIOLATIONS_STATUSES else "unmarked"


def wl_violations_run_counts(items: list[Any]) -> dict[str, Any]:
    """이번 수집분 WL 항목의 위반항목 집계 — 수집 요약 health 경고 입력."""
    out: dict[str, Any] = {"filled": 0, "unsupported": 0, "unmarked": 0, "unsupported_docs": [],
                           "out_of_scope": {}}
    for it in items:
        kind = wl_violations_gap_kind(getattr(it, "raw_payload", None) or {})
        if kind == "filled":
            out["filled"] += 1
        elif kind == "unmarked":
            out["unmarked"] += 1
        elif kind == WL_VIOLATIONS_STATUS_UNSUPPORTED:
            out["unsupported"] += 1
            out["unsupported_docs"].append(str(getattr(it, "document_id", "") or ""))
        elif kind in WL_VIOLATIONS_SCOPE_STATUSES:
            out["out_of_scope"][kind] = out["out_of_scope"].get(kind, 0) + 1
    return out


def wl_violations_extended_scope(qa_relevance: str, issuing_office: str) -> bool:
    """F2~F4(비CGMP 판정 문장 포함)를 적용할 서한인가 — 관련도 Unrelated·담배센터 발행은 아니다."""
    return qa_relevance != "Unrelated" and "tobacco" not in (issuing_office or "").lower()


# WHY-1 #2 P1: WL 본문 excerpt 관측용 — collect_who.LAST_HEALTH 동형 패턴.
# collect_fda_warning_letters 가 매 호출 갱신하고 오케스트레이터가 stats 로 옮긴다.
LAST_WL_HEALTH: dict[str, Any] = {}


# ── [WL 목록 절단 수리 2026-10-27] ───────────────────────────────────────────────
# 정적 WL 페이지(`FDA_WL_URL`)의 HTML 표는 **최신 10행만** 서버 렌더한다(나머지는 브라우저
# DataTables 가 AJAX 로 채운다). FDA 는 화요일에 한꺼번에 게시하는데 그 수가 10건을 넘는다
# (실측 게시일별 총수: 09/22 17 · 09/29 21 · 10/06 19 · 10/13 16). 10행 밖 편지는 수집기가
# **존재조차 몰랐다** — 경고 0건. 실사고: 10-05 호에서 09/29 게시 cGMP 경고서한 8건 중 4건
# (Fresenius Kabi USA · Fresenius Kabi AG · Kellin Chemicals · VeganicSKN)이 Notion 에 적재되지
# 않아 브리프에서 빠졌다(findings 백필은 같은 페이지의 DataTables 뷰를 써서 받았다).
#
# 그래서 목록은 백필(`collect_fda_backfill.run_wl`)과 같은 DataTables 뷰를 먼저 읽고, 그게 죽을
# 때만 정적 HTML 로 폴백한다. 폴백이 창을 다 덮었는지 확인할 수 없으면(10행 전부 창 안)
# **절단 의심**으로 health 경고를 남긴다 — 조용한 폴백 금지. 행 형식은 정적 파서와 같은
# `_cols`(셀 문자열, 업체 셀은 `|HREF:` 접미)로 맞춰 아래 판정 루프를 그대로 쓴다.
WL_LISTING_VIEW_NAME = "warning_letter_solr_index"
WL_LISTING_PAGE_LENGTH = 100
WL_LISTING_MAX_PAGES = 5          # 500행 ≈ 수개월치 — 7일 창은 1쪽이면 끝난다
WL_LISTING_NUM_COLUMNS = 6
WL_LISTING_BACKBONE_DATATABLES = "datatables"
WL_LISTING_BACKBONE_STATIC = "static-html"
_WL_HREF_ATTR_RE = re.compile(r'href="([^"]+)"', re.I)


def _wl_datatable_config(html_text: str) -> dict[str, Any] | None:
    """정적 WL 페이지의 drupal-settings JSON 에서 WL DataTables AJAX 설정을 찾는다."""
    import collect_fda_483 as fda483   # 지연 import — 오케스트레이터와 같은 관례
    m = fda483._DRUPAL_SETTINGS_RE.search(html_text or "")
    if not m:
        return None
    try:
        settings = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None
    for dt in (settings.get("datatables") or {}).values():
        if not isinstance(dt, dict):
            continue
        ajax = dt.get("ajax") or {}
        params = ajax.get("data") or {}
        if params.get("view_name") == WL_LISTING_VIEW_NAME:
            return {
                "url": urllib.parse.urljoin(fda483.FDA_MEDIA_BASE,
                                            ajax.get("url") or fda483.DATATABLE_AJAX_PATH),
                "params": dict(params),
            }
    return None


def _wl_datatable_cols(raw: Any) -> list[str] | None:
    """DataTables 행(HTML 셀 리스트) → 정적 파서와 같은 `_cols`. 데이터 행이 아니면 None."""
    import collect_fda_483 as fda483
    if not isinstance(raw, list) or len(raw) < 5:
        return None
    cols = [fda483._strip(cell) for cell in raw]
    href_m = _WL_HREF_ATTR_RE.search(str(raw[2]))
    if href_m:
        cols[2] = f"{cols[2]}|HREF:{_html_unescape(href_m.group(1))}"
    return cols


def _fetch_wl_listing_datatables(html_text: str, start: date, *,
                                 health: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """WL DataTables 뷰를 게시일 내림차순으로 창 시작일까지 읽는다. 실패는 예외로 올린다.

    창 시작일보다 오래된 행이 나오거나 원천이 끝나면 멈춘다. 쪽 상한에 걸리면 절단이므로
    RuntimeError — 호출부가 정적 폴백·경고로 처리한다(부분 목록을 정상으로 넘기지 않는다).
    """
    config = _wl_datatable_config(html_text)
    if config is None:
        raise RuntimeError("wl-datatables-config-missing")
    rows: list[dict[str, Any]] = []
    source_total = None
    fetched = 0
    for page in range(WL_LISTING_MAX_PAGES):
        params = dict(config["params"])
        params.update({
            "draw": str(page + 1), "start": str(page * WL_LISTING_PAGE_LENGTH),
            "length": str(WL_LISTING_PAGE_LENGTH),
            "search[value]": "", "search[regex]": "false",
            "order[0][column]": "0", "order[0][dir]": "desc",
        })
        for i in range(WL_LISTING_NUM_COLUMNS):
            params[f"columns[{i}][data]"] = str(i)
            params[f"columns[{i}][name]"] = ""
            params[f"columns[{i}][searchable]"] = "true"
            params[f"columns[{i}][orderable]"] = "true"
            params[f"columns[{i}][search][value]"] = ""
            params[f"columns[{i}][search][regex]"] = "false"
        resp = fda_checked_request(requests.get, config["url"] + "?" + urllib.parse.urlencode(params), timeout=30,
                            headers={
                                "User-Agent": "GRM-Intake/1.1 (+github-actions)",
                                "Accept": "application/json, text/javascript, */*; q=0.01",
                                "Referer": FDA_WL_URL,
                                "X-Requested-With": "XMLHttpRequest",
                            })
        resp.raise_for_status()
        data = json.loads(resp.text)
        raw_rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(raw_rows, list):
            raise RuntimeError("wl-datatables-bad-payload")
        total = parse_int_safe(data.get("recordsTotal"), None)
        if total is not None:
            source_total = total
        fetched += len(raw_rows)
        if health is not None:
            health.update(cap_health("FDA WL 목록", source_total, fetched))
        oldest = ""
        for raw in raw_rows:
            cols = _wl_datatable_cols(raw)
            if cols is None:
                continue
            rows.append({"_cols": cols})
            posted = _parse_wl_date(cols[0])
            if posted and (not oldest or posted < oldest):
                oldest = posted
        if len(raw_rows) < WL_LISTING_PAGE_LENGTH or (oldest and oldest < start.isoformat()):
            return rows
    if health is not None:
        health.update(cap_health("FDA WL 목록", source_total, fetched, cap_hit=True))
    raise RuntimeError(f"wl-datatables-page-cap({WL_LISTING_MAX_PAGES}) — 창 시작일 미도달")


def wl_static_listing_may_be_truncated(rows: list[dict[str, Any]], start: date) -> bool:
    """정적 표가 창 전체를 덮었다고 확인할 수 없는가(순수 함수).

    정적 표는 최신 N행만 준다. 가장 오래된 행이 창 시작일보다 이르면 창은 다 덮였다.
    전부 창 안이면(또는 날짜를 하나도 못 읽으면) 그 뒤에 창 안 편지가 더 있을 수 있다.
    """
    cells = [(r.get("_cols") or [""])[0].split("|HREF:")[0].strip() for r in rows]
    # 헤더 행(`Posted Date`)은 날짜가 아니다 — 파서에 넣으면 파싱 실패 WARN 만 늘린다.
    dates = [d for d in (_parse_wl_date(c) for c in cells if re.match(r"^\d", c)) if d]
    if not dates:
        return bool(rows)
    return min(dates) >= start.isoformat()


# [사유 전파 2026-07-20] 수집기는 본문을 왜 확보 못했는지 정확히 안다(403·timeout·앵커
# 미발견)인데 그 사유가 하류로 전달되지 않아 코드/LLM 이 이유를 지어내는 사고가 있었다
# (예: "스캔·비공개로 상세가 제공되지 않아" — 우리가 못 받았다는 사실에서 원문 상태까지
# 단정). 아래 고정 어휘만 status 로 쓴다 — 새 값을 함부로 추가하지 말 것(하류 매핑 계약).
WL_BODY_STATUS_OK = "ok"
WL_BODY_STATUS_403 = "fetch-403"
WL_BODY_STATUS_NO_ANCHOR = "no-anchor"
WL_BODY_STATUS_BOT_BLOCK = FDA_BOT_BLOCK


# [WL 본문 재시도 2026-10-28] 편지 페이지 GET 은 종전 **한 번**이었다. 일시 장애(5xx·429·
# 타임아웃·연결 오류) 한 번이면 그 편지는 본문 없이 적재되고, 이후 수집은 이미 저장된
# document_id 를 다시 받지 않으므로 영구 결손이 된다(#1218 이 health 경고로 드러내기만 했다).
# 그래서 일시 장애에 한해 짧게 재시도한다. **403 은 재시도하지 않는다** — fda.gov 의 403 은
# 같은 러너 IP 에 대한 봇 차단이라 몇 초 뒤 같은 IP 로 다시 두드려도 결과가 같고 차단만
# 길어진다. 403 은 다음 날 다른 러너에서 도는 예약 회수(`backfill_wl_body_recovery.py`)가 맡는다.
_wl_retry_sleep: Callable[[float], None] = time.sleep   # 테스트가 패치한다


# [국가 축 2026-12-16] FDA 경고서한 페이지 머리에는 수신인 주소 블록이 있다
#   "Recipient: Recipient Name … <주소> … Telangana India Issuing Office: …"
# 주소의 **마지막 낱말들**이 나라 이름이다. 본문(`wl_body_full`)은 인사말 뒤부터라 이 블록이 없다.
# 나라 이름은 `grm_findings.normalize_country` 가 아는 표기만 받는다 — 모르는 표기·블록 없음은 ''(추정 금지).
_WL_RECIPIENT_BLOCK_RE = re.compile(r"\bRecipient:\s*(.{5,600}?)\s+Issuing Office:", re.S)
# 나라 이름이 될 수 없는 낱말: 이메일 · URL(앞 글자가 잘린 'ttps://' 포함) · 도메인(소문자 최상위 도메인) · FOIA 가림 '(b)(6)'
_WL_RECIPIENT_NOISE_RE = re.compile(r"@|^(?:[Hh]?ttps?:|[Ww][Ww][Ww]\.)|^\S+\.[a-z]{2,}/?$|\(b\)")
# 같은 실행 안에서 편지 HTML 을 받은 URL → 수신인 주소의 나라 표기. build_wl_item 이 읽는다.
_WL_RECIPIENT_COUNTRY: dict[str, str] = {}
# 같은 실행 안에서 받은 URL → 실사한 제조소의 나라 표기. 편지에 제조소 주소가 있을 때만 키가 있다.
# 값 '' = 주소는 있으나 나라를 읽지 못했고 수신인 주소와도 다른 곳(수신인 나라로 채우면 안 된다).
_WL_FACILITY_COUNTRY: dict[str, str] = {}


def wl_recipient_country(text: str) -> str:
    """WL 편지 평탄화 텍스트 → 수신인 주소의 나라 표기(원문 그대로, 예: 'India'). 없으면 ''.

    주소 끝에서 1~6 낱말을 길게부터 잘라 `normalize_country` 가 아는 표기인지 본다.
    'Republic of Korea' 처럼 여러 낱말 나라 이름이 'Korea' 로 짧게 잘려 잡히지 않게 긴 쪽이 먼저다.
    """
    from site_country_evidence import country_at_end

    m = _WL_RECIPIENT_BLOCK_RE.search(text or "")
    if not m:
        return ""
    # 주소 뒤에 이메일·웹 주소·가림 표시가 붙는 편지가 있다
    # ("… United States info@x.com Issuing Office:", "… Japan (b)(4) Issuing Office:") — 그 낱말은 뺀다.
    words = [w for w in m.group(1).replace(",", " ").split() if not _WL_RECIPIENT_NOISE_RE.search(w)]
    return country_at_end(" ".join(words))


def wl_facility_country(text: str) -> str | None:
    """WL 편지 평탄화 텍스트 → 실사한 제조소의 나라 표기. 제조소 주소가 없는 편지는 None."""
    from site_country_evidence import wl_facility_address, wl_site_country

    address = wl_facility_address(text)
    if not address:
        return None
    m = _WL_RECIPIENT_BLOCK_RE.search(text or "")
    return wl_site_country(address, m.group(1) if m else "", wl_recipient_country(text))


def _fetch_wl_letter_html(url: str, label: str = "") -> tuple[str, str]:
    """WL 편지 페이지 GET → (html, status). 실패는 graceful(("", status)) — 예외를 올리지 않는다.

    status 고정 어휘: "ok" | "fetch-403" | "fetch-fail:<예외 요약 120자>". 일시 장애는
    `WL_BODY_FETCH_ATTEMPTS` 회까지 재시도하고, 끝내 실패하면 마지막 사유를 돌려준다.
    `_fetch_wl_body_excerpt`·`_fetch_wl_body_full`·예약 회수가 모두 이 한 함수를 쓴다.
    """
    last_error = ""
    for attempt in range(1, WL_BODY_FETCH_ATTEMPTS + 1):
        transient = False
        try:
            resp = fda_checked_request(requests.get, url, timeout=WL_BODY_FETCH_TIMEOUT, headers={
                "User-Agent": "GRM-Intake/1.1 (+github-actions)",
                "Accept": "text/html",
            })
            if resp.status_code == 403:
                log("WARN", f"FDA WL 본문{label} 403 — 건너뜀(메타 카드 유지): {truncate(url, 80)}")
                return "", WL_BODY_STATUS_403
            transient = resp.status_code in _WL_RETRYABLE_STATUS
            resp.raise_for_status()
            if attempt > 1:
                log("INFO", f"FDA WL 본문{label} 재시도 {attempt}회차 성공: {truncate(url, 80)}")
            letter_text = _wl_html_to_text(resp.text)
            country = wl_recipient_country(letter_text)
            if country:
                _WL_RECIPIENT_COUNTRY[url] = country
            facility_country = wl_facility_country(letter_text)
            if facility_country is not None:
                _WL_FACILITY_COUNTRY[url] = facility_country
            return resp.text, WL_BODY_STATUS_OK
        except FdaBotBlockError:
            return "", WL_BODY_STATUS_BOT_BLOCK
        except (requests.Timeout, requests.ConnectionError) as e:
            transient = True
            last_error = truncate(str(e), 120)
        except requests.RequestException as e:
            last_error = truncate(str(e), 120)
        if not transient or attempt >= WL_BODY_FETCH_ATTEMPTS:
            break
        wait = WL_BODY_RETRY_BACKOFF_SECONDS[min(attempt - 1, len(WL_BODY_RETRY_BACKOFF_SECONDS) - 1)]
        log("WARN", f"FDA WL 본문{label} 일시 장애 — {wait:g}초 뒤 재시도"
                    f"({attempt}/{WL_BODY_FETCH_ATTEMPTS}): {last_error}")
        _wl_retry_sleep(wait)
    log("WARN", f"FDA WL 본문{label} fetch 실패(메타 카드 유지): {last_error}")
    return "", f"fetch-fail:{last_error}"


def _fetch_wl_body_excerpt(url: str) -> tuple[str, str]:
    """WL 편지 페이지 fetch → (위반 excerpt, status). 실패(403/timeout/네트워크)는 graceful(("", status)).

    status 고정 어휘: "ok"(성공) | "fetch-403" | "fetch-fail:<예외 요약 120자>" |
    "no-anchor"(fetch 는 성공했으나 위반 앵커 미발견). 예외를 올리지 않는다.
    """
    html_text, status = _fetch_wl_letter_html(url)
    if not html_text:
        return "", status
    excerpt = _extract_wl_body_excerpt(html_text)
    if not excerpt:
        log("INFO", f"FDA WL 본문 위반 앵커 미발견 — 메타 카드 유지: {truncate(url, 80)}")
        return "", WL_BODY_STATUS_NO_ANCHOR
    return excerpt, WL_BODY_STATUS_OK


def _fetch_wl_body_full(url: str) -> tuple[str, str]:
    """[WL 심층분석 fan-out] WL 편지 페이지 fetch → (본문 전문, status). 실패는 graceful(("", status)).

    `_fetch_wl_body_excerpt` 와 별도 GET(단순성·격리 우선 — in-window WL 은 주 소수라
    중복 fetch 비용 무시 가능). 두 플래그가 모두 켜져도 서로 독립적으로 동작한다.
    status 어휘는 `_fetch_wl_body_excerpt` 와 동일(고정 어휘 — 하류 매핑 계약).
    """
    html_text, status = _fetch_wl_letter_html(url, "(전문)")
    if not html_text:
        return "", status
    full = _extract_wl_body_full(html_text)
    if not full:
        log("INFO", f"FDA WL 본문(전문) 위반 앵커 미발견 — 메타 카드 유지: {truncate(url, 80)}")
        return "", WL_BODY_STATUS_NO_ANCHOR
    return full, WL_BODY_STATUS_OK


def build_wl_item(
    *,
    firm: str,
    posted_raw: str,
    letter_date_raw: str,
    issuing_office: str,
    subject: str,
    wl_href: str,
    office_verdict: str,
    excerpt: tuple[str, str] | None,
    full: tuple[str, str] | None,
    record_tier: bool = True,
    recipient_country: str = "",
    facility_country: str | None = None,
) -> IntakeItem:
    """WL 목록 행 + 본문 fetch 결과 → IntakeItem (네트워크 0 · 결정론).

    `recipient_country` 는 저장 raw 를 다시 만들 때(`raw_body_followup.rebuild_wl_item`) 넘긴다. 비어 있으면
    이 실행에서 편지를 받았을 때 읽어 둔 값(`_WL_RECIPIENT_COUNTRY`)을 쓴다. `facility_country`(실사한
    제조소의 나라)도 같다 — None 이면 제조소 주소가 없는 편지이고, 그때만 수신인 나라가 소재국이 된다.

    `record_tier=False` 는 본문 교체 후속(`raw_body_followup`)이 **이미 저장된 행**의 분류를 다시
    계산할 때 쓴다 — 같은 판정을 두 번 세면 tier 관측 계기가 부푼다(`record_tier_decision`).

    라이브 수집(`collect_fda_warning_letters`)과 예약 회수(`backfill_wl_body_recovery.py`)가
    **같은 이 함수**로 행을 만든다 — 회수가 raw 를 손으로 기워 `raw_sha256`·tier 가 어긋나는
    일을 막는다. `excerpt`/`full` 은 (본문, status) 또는 None(시도 안 함 — 플래그 off·URL 없음).
    `wl_href` 는 절대 URL(정규화 후)이어야 한다 — document_id 가 이 값에 의존한다.
    """
    date_iso = _parse_wl_date(posted_raw) or _parse_wl_date(letter_date_raw)
    headline = subject or firm or "FDA Warning Letter"
    doc_id = _stable_doc_id(SOURCE_FDA_WL, firm, wl_href or FDA_WL_URL, date_iso)
    relevance = compute_document_relevance(headline, subject, issuing_office)
    # [WL tier 2단 판정 2026-08-31] 1차 = 인덱스 행(subject·부서)만. 최종 판정은 본문을 본
    # 뒤 내리므로 여기서는 **기록하지 않는 순수 함수**를 쓴다 — `record_tier_decision` 참조.
    tier_decision = compute_signal_tier_detail(
        SOURCE_FDA_WL, issuing_office or "Warning Letter",
        relevance, "N/A", headline, subject, issuing_office)

    wl_raw: dict[str, Any] = {
        "firm": firm, "posted_date": posted_raw,
        "letter_date": letter_date_raw,
        "issuing_office": issuing_office,
        "subject": subject, "url": wl_href,
    }
    # P2: 확정 제외/유지가 아닌 verdict(review·unknown)는 관측 가능하게 raw 에 남긴다.
    if office_verdict in ("review", "unknown"):
        wl_raw["office_gate_verdict"] = office_verdict
    # [국가 축 2026-12-16] 편지 머리 수신인 주소의 나라(이 실행에서 편지를 받았을 때만). 없으면 키를 달지 않는다.
    recipient_country = (recipient_country
                         or (_WL_RECIPIENT_COUNTRY.get(wl_href, "") if wl_href else ""))
    if recipient_country:
        wl_raw["recipient_country"] = recipient_country
    # [국가 축 2026-12-26] 수신인은 본사일 때가 많다. 편지에 실사한 제조소 주소가 있으면 그 나라가 소재국이다.
    if facility_country is None and wl_href:
        facility_country = _WL_FACILITY_COUNTRY.get(wl_href)
    if facility_country is not None:
        wl_raw["facility_country"] = facility_country

    # [사유 전파 2026-07-20] 본문을 확보하지 못한 경우에만 wl_body_status 를 남긴다 —
    # 성공은 사유가 없다(골든 additive, 기존 카드는 키가 안 생겨 불변).
    if excerpt is not None:
        body_excerpt, wl_body_status = excerpt
        if body_excerpt:
            wl_raw["wl_body_excerpt"] = body_excerpt
        else:
            wl_raw.setdefault("wl_body_status", wl_body_status)   # 왜 비었는지 — 하류가 이유를 지어내지 않게
    if full is not None:
        body_full, wl_body_full_status = full
        if body_full:
            wl_raw["wl_body_full"] = str(body_full)
            body = body_full if isinstance(body_full, WlBody) else WlBody(body_full)
            wl_raw.update(body.positions())
            # [WL 위반항목 결정론 추출 2026-07-20] 전문에서 위반 표제를 결정론 추출해
            # 함께 싣는다(FDA 483 의 `fda_483_observations` 동형 — 네트워크 0·순수 함수).
            # 카드 상세 슬롯의 입력. 형식이 달라 못 뽑으면 키 자체를 달지 않는다.
            # [2026-11-23] 못 뽑으면 사유(`wl_violations_status`)를 남긴다 — 상시 점검이 '본문 있음 ·
            # 위반항목 없음 · 사유 없음'을 세어 경로 누락(10-28 이전 백필 770행 같은)을 잡는다.
            violations, v_status = extract_wl_violations_detail(
                body.main, extended=wl_violations_extended_scope(relevance, issuing_office),
                issuing_office=issuing_office)
            if violations:
                wl_raw["wl_violations"] = violations
            elif v_status:
                wl_raw["wl_violations_status"] = v_status
        else:
            # excerpt 가 이미 사유를 남겼으면 덮어쓰지 않는다(setdefault) — 같은 편지
            # 이니 사유도 같을 확률이 높지만, excerpt 쪽 사유가 우선(먼저 시도됨).
            wl_raw.setdefault("wl_body_status", wl_body_full_status)

    # ── [WL tier 2차 판정 2026-08-31] 본문 cGMP floor(올리기만) ────────────────────
    # 왜: FDA WL 인덱스의 Subject 열은 사실상 통제어휘라 cGMP 서한은 "CGMP/…" 접두를
    # 단다. 그래서 1차 판정(인덱스 행만)이 `wl_cgmp` 규칙으로 대부분 잘 걸린다. 그런데
    # 표제가 다른 축(미승인의약품·미허가 생물의약품 등)인데 **본문에는 21 CFR 210/211
    # 위반이 들어 있는** 편지가 있다 — 2026-08-31 R3 Medical Companies(표제 "Unapproved
    # New Drugs/Unlicensed Biological Product Violations", 본문에 CGMP 위반 6건·무균공정
    # 밸리데이션·안정성·품질부서 미문서화)가 Tier 1 로 떨어져 그 주 브리프에서 빠졌다.
    # 본문은 이미 위에서 확보해 두고도 판정에 쓰지 않고 있었다(값은 있는데 안 읽는 슬롯).
    #
    # 본문에서 읽는 신호는 **cGMP 하나뿐**이다 — 전문을 일반 어휘층에 통째로 먹이면
    # 노이즈가 폭발한다(`fda_wl_body_cgmp_floor` docstring 의 실측 참조).
    # **올리기만 한다(floor, 내리지 않음).** 본문 확보 실패(403·no-anchor)가 기존 판정을
    # 조용히 강등시켜서는 안 되므로, 본문이 없으면 1차 판정이 그대로 최종이다.
    body_for_tier = main_body(wl_raw) or wl_raw.get("wl_body_excerpt") or ""
    tier_blob_parts = [headline, subject, issuing_office]
    if (_TIER_RANK.get(tier_decision.tier, 0) < 3
            and fda_wl_body_cgmp_floor(issuing_office, body_for_tier)):
        log("INFO",
            f"FDA WL tier 본문 cGMP floor {tier_decision.tier}→Tier 3: "
            f"{truncate(firm or headline, 60)}")
        tier_decision = TierDecision(
            "Tier 3", "wl_cgmp_body",
            t2_matches=tier_decision.t2_matches, t3_matches=tier_decision.t3_matches)
        tier_blob_parts.append(body_for_tier)
    if record_tier:
        record_tier_decision(tier_decision, SOURCE_FDA_WL,
                             " ".join(p for p in tier_blob_parts if p))

    return IntakeItem(
        source=SOURCE_FDA_WL,
        document_id=doc_id,
        date_iso=date_iso,
        headline=headline,
        official_url=wl_href or FDA_WL_URL,
        type_or_class=issuing_office or "Warning Letter",
        firm=firm,
        body=subject,
        api_query=FDA_WL_URL,
        site_country=recipient_country if facility_country is None else facility_country,
        qa_relevance=relevance,
        osd_relevance="N/A",
        source_type=SRC_TYPE_OFFICIAL_PAGE,
        signal_tier=tier_decision.tier,
        raw_payload=wl_raw,
    )


_WL_RULE_VERSION_CACHE: list[str] = []


def _wl_exclusion_rule_version() -> str:
    """WL 제외 규칙(부서 게이트·저가치 키워드)의 AST 지문 — 키워드가 바뀌면 달라진다."""
    if not _WL_RULE_VERSION_CACHE:
        _WL_RULE_VERSION_CACHE.append(_xl.rule_fingerprint(
            ("_fda_wl_office_gate", "_is_low_value_fda_warning_letter"), ("grm_taxonomy",)))
    return _WL_RULE_VERSION_CACHE[0]


def _record_wl_exclusion(firm: str, wl_href: str, date_iso: str, headline: str, reason: str) -> None:
    """제외 장부에 WL 한 건. document_id 는 build_wl_item 과 같은 식(수집됐다면 같은 키)."""
    _xl.record(source=SOURCE_FDA_WL,
               document_id=_stable_doc_id(SOURCE_FDA_WL, firm, wl_href or FDA_WL_URL, date_iso),
               official_url=wl_href or FDA_WL_URL, title=f"{firm} - {headline}" if firm else headline,
               published_date=date_iso, reason_code=reason,
               rule_version=_wl_exclusion_rule_version(), basis=_xl.BASIS_METADATA)


def collect_fda_warning_letters(start: date, end: date) -> tuple[list[IntakeItem], str | None]:
    """FDA Warning Letters 페이지 HTML 테이블 파싱 수집.

    Source Type: Official Regulatory Page.
    페이지: https://www.fda.gov/.../warning-letters

    FDA WL 페이지는 정적 HTML 테이블을 포함하므로 WebFetch 가능.
    JS-heavy 인 경우 content 부재 → 빈 결과 반환 (fail-silent).
    403/timeout 시 WARN 로그 후 빈 결과 반환.
    """
    log("INFO", f"FDA WL 수집: {FDA_WL_URL}")
    wl_body_enabled = env_flag("ENABLE_WL_BODY")
    # [WL 심층분석 fan-out] 전문 확보 게이트 — ENABLE_WL_BODY 와 독립(둘 다 off 가 기본).
    wl_body_full_enabled = env_flag("ENABLE_WL_BODY_FULL")
    # P1: excerpt 시도/실패 집계 — 시작 시점에 전역을 교체해(이른 return 포함) 항상
    # 이번 호출 분만 남긴다. dict 는 in-place 갱신이라 이후 증가분이 그대로 반영.
    global LAST_WL_HEALTH
    wl_body_health: dict[str, Any] = {
        "enabled": wl_body_enabled, "attempted": 0, "failed": 0,
    }
    wl_body_full_health: dict[str, Any] = {
        "enabled": wl_body_full_enabled, "attempted": 0, "failed": 0,
    }
    listing_health: dict[str, Any] = {"backbone": "", "rows": 0, "truncated": False, "detail": ""}
    listing_health.update(cap_health("FDA WL 목록", None, 0))
    LAST_WL_HEALTH = {"wl_body": wl_body_health, "wl_body_full": wl_body_full_health,
                      "listing": listing_health}
    try:
        resp = fda_checked_request(requests.get, FDA_WL_URL, timeout=30, headers={
            "User-Agent": "GRM-Intake/1.1 (+github-actions)",
            "Accept": "text/html",
        })
        if resp.status_code == 403:
            log("WARN", "FDA WL 403 — HTML 수집 불가, 이번 주 WL 슬롯 건너뜀")
            return [], "HTTP 403"
        resp.raise_for_status()
        html_text = resp.text
    except FdaBotBlockError:
        listing_health["detail"] = FDA_BOT_BLOCK
        return [], FDA_BOT_BLOCK
    except requests.RequestException as e:
        log("WARN", f"FDA WL HTTP 실패: {e}")
        return [], str(e)

    # [WL 목록 절단 수리 2026-10-27] DataTables 전수 뷰 1차 → 정적 HTML(최신 10행) 폴백.
    listing_rows: list[dict[str, Any]] = []
    try:
        listing_rows = _fetch_wl_listing_datatables(html_text, start, health=listing_health)
        listing_health["backbone"] = WL_LISTING_BACKBONE_DATATABLES
    except FdaBotBlockError:
        listing_health["detail"] = FDA_BOT_BLOCK
        return [], FDA_BOT_BLOCK
    except (requests.RequestException, ValueError, RuntimeError) as e:
        listing_health["detail"] = truncate(f"{type(e).__name__}: {e}", 160)
        log("WARN", f"FDA WL DataTables 목록 실패 — 정적 HTML(최신 10행)로 폴백: "
                    f"{listing_health['detail']}")
    if not listing_rows:
        parser = _FDAWLTableParser()
        parser.feed(html_text)
        listing_rows = parser.rows
        listing_health["backbone"] = WL_LISTING_BACKBONE_STATIC
        if not listing_health["fetched"]:
            listing_health["fetched"] = len(listing_rows)
        listing_health["truncated"] = wl_static_listing_may_be_truncated(listing_rows, start)
        if listing_health["truncated"]:
            log("WARN", f"FDA WL 정적 표 {len(listing_rows)}행이 전부 수집 창 안 — 창 안 "
                        "편지가 더 있어도 보이지 않는다(목록 절단 의심)")
    listing_health["rows"] = len(listing_rows)

    if not listing_rows:
        msg = "FDA WL HTML 테이블 미발견 — 구조 변경 또는 JS-rendered 가능성"
        log("WARN", msg)
        return [], msg

    items: list[IntakeItem] = []
    body_error = None
    for row in listing_rows:
        cols = row.get("_cols", [])
        if len(cols) < 4:
            continue
        # 실제 FDA WL 테이블 열 순서 (2026년 5월 확인):
        # [0] Posted Date  [1] Letter Issue Date  [2] Company Name(+href)
        # [3] Issuing Office  [4] Subject  [5] Response Letter  [6+] 기타
        posted_raw = cols[0].split("|HREF:")[0].strip()

        # 헤더 행 건너뜀 (col[0]이 날짜 패턴이 아닌 텍스트)
        if not re.match(r"^\d", posted_raw):
            continue

        letter_date_raw = cols[1].split("|HREF:")[0].strip() if len(cols) > 1 else ""

        # Company Name — href 포함 가능
        recipient_raw = cols[2] if len(cols) > 2 else ""
        wl_href = ""
        if "|HREF:" in recipient_raw:
            parts = recipient_raw.split("|HREF:", 1)
            recipient_raw = parts[0].strip()
            wl_href = parts[1].strip()

        issuing_office = cols[3].split("|HREF:")[0].strip() if len(cols) > 3 else ""
        subject = cols[4].split("|HREF:")[0].strip() if len(cols) > 4 else ""

        # Posted date 가 주 우선 날짜
        date_iso = _parse_wl_date(posted_raw) or _parse_wl_date(letter_date_raw)

        if not _within_window(date_iso, start, end):
            continue

        # URL 정규화
        if wl_href and wl_href.startswith("/"):
            wl_href = "https://www.fda.gov" + wl_href

        firm = recipient_raw
        headline = subject or firm or "FDA Warning Letter"

        # M0: 발행 부서 1차 게이트 (redesign §7). 부서 결측/미매핑은 본문 키워드 폴백.
        office_verdict = _fda_wl_office_gate(issuing_office, headline, subject, firm)
        if office_verdict == "exclude":
            log("INFO", f"FDA WL 부서 게이트 제외({truncate(issuing_office, 40)}): "
                        f"{truncate(firm or headline, 60)}")
            _record_wl_exclusion(firm, wl_href, date_iso, headline, "office_gate_exclude")
            continue
        if office_verdict == "unknown" and _is_low_value_fda_warning_letter(
            headline, subject, issuing_office, firm
        ):
            log("INFO", f"FDA WL 저가치 식품/보충제 항목 제외: {truncate(firm or headline, 80)}")
            _record_wl_exclusion(firm, wl_href, date_iso, headline, "low_value_food_supplement")
            continue
        # keep / review / unknown(본문 폴백 통과) → 유지. review(OII 맥락 모호)는
        # 보수적 비-드롭(약품 WL 오삭제 방지). 전용 Status 마킹은 인프라 부재로 K4 이월.

        # P2: 확정 제외/유지가 아닌 verdict(review·unknown)는 관측 가능하게 raw 에 남긴다
        # (머지 후 부서 게이트 오판 모니터링용). keep/exclude 는 자명하므로 기록 생략.
        if office_verdict in ("review", "unknown"):
            log("INFO", f"FDA WL 부서 게이트 {office_verdict}(유지·관측): "
                        f"{truncate(issuing_office or '부서결측', 40)} | "
                        f"{truncate(firm or headline, 50)}")

        # WHY-1 #2: 게이트 통과(유지) WL 의 편지 본문에서 위반 excerpt 추출(flag on 시).
        # 실패는 graceful(키 미기록 → 목록 메타 카드 유지). in-window 유지 WL 은 소수라 부담 낮음.
        excerpt_result: tuple[str, str] | None = None
        if wl_body_enabled and wl_href and not body_error:
            wl_body_health["attempted"] += 1
            excerpt_result = _fetch_wl_body_excerpt(wl_href)
            if excerpt_result[1] == FDA_BOT_BLOCK:
                body_error = FDA_BOT_BLOCK
            if not excerpt_result[0]:
                wl_body_health["failed"] += 1

        # [WL 심층분석 fan-out 2026-07-01] 전문 확보(flag on 시) — 카드별 fan-out 심층분석
        # (docs/prompts/GRM_Prompt_DeepWL_v1.md)의 유일한 입력. wl_body_enabled 와 완전
        # 독립 — 기존 excerpt 플로우는 이 블록의 영향을 받지 않는다(additive).
        full_result: tuple[str, str] | None = None
        if wl_body_full_enabled and wl_href and not body_error:
            wl_body_full_health["attempted"] += 1
            full_result = _fetch_wl_body_full(wl_href)
            if full_result[1] == FDA_BOT_BLOCK:
                body_error = FDA_BOT_BLOCK
            if not full_result[0]:
                wl_body_full_health["failed"] += 1

        items.append(build_wl_item(
            firm=firm, posted_raw=posted_raw, letter_date_raw=letter_date_raw,
            issuing_office=issuing_office, subject=subject, wl_href=wl_href,
            office_verdict=office_verdict, excerpt=excerpt_result, full=full_result,
        ))

    log("INFO", f"FDA WL 수집 완료: {len(items)}건")
    if body_error:
        listing_health["detail"] = body_error
    return items, body_error


# ─────────────────────────────────────────────────────────────────────────────
# Notion 헬퍼
# ─────────────────────────────────────────────────────────────────────────────


# B1 임시 방어: handoff 조회 윈도우는 발행 cadence(주간 7일)보다 커야 주간 Routine 이
# 1회 지연돼도 미소비 New row 가 Run Date 하한 밖으로 빠져 영구 누락되지 않는다.
# 기본 30일은 dedup(MFDS enforcement 30일)과 정합. enforcement 의미를 handoff 에
# 섞지 않도록 전용 환경변수를 둔다. 근본 해결(날짜 하한 제거)은 PL-10b 와 별도 트랙.


# B1 임시 방어 ②: 윈도우(30일)로도 못 막는 케이스(Routine 3주+ 누락)를 침묵 대신
# 경고로 띄운다. 카운트 목적이라 전수 페이지네이션 불요 — 상한 도달 시 하한값으로
# 충분하다(경고 트리거는 N>0 여부, 정확 수는 사람이 Notion 에서 확인).


# ── K2-prep: page_id 로 원 row raw API JSON 복원 → rows 에 부착 (card_spec §12(A)) ──
# v1 handoff snapshot 에는 raw 가 없다(원본 API 응답 JSON 전체는 Intake row 본문
# code block 에만 있고, `raw_excerpt` 속성은 잘린 발췌라 불충분). raw 의존 칸(W3 인용·
# MFDS W2·Modality 폴백)은 이 보강 후에만 결정론적이다(redesign §4, card_spec §12(A)).
# ⚠️ 이 단계는 네트워크 호출이므로 build_card_scaffold() 안에 두지 않는다(§12(G) 순수성).


# 한국어 요일(date.weekday(): 월=0..일=6). 발행 요일을 LLM 이 산술하지 않게 handoff 에
# 결정론 산출해 싣는다(06-17 dry-run D-1: LLM 이 수요일을 화요일로 오산). run_date 는 이미
# KST 달력일이라 weekday() 가 KST 요일과 일치(타임존 off-by-one 없음).


# ─────────────────────────────────────────────────────────────────────────────
# 수집 현황(커버리지) '수집' 컬럼 결정론화 (W1) — handoff source_counts 를 발행 커버리지
# callout 어휘로 미리 포맷한다. LLM 이 재집계·추정하지 않고 그대로 전사한다(요일 weekday_kst
# 와 동형). 라벨·순서는 v16 프롬프트 [블록 3 — 커버리지] callout 과 일치 — 코드가 단일 기준.
# 발행 후 탐지(verify_published_brief + brief_lint.lint_coverage_counts)도 같은 정본으로
# 발행물 숫자를 대조한다(W2). 06-17 검증: 발행=실제 카드수는 확인됐으나 수집/스킵은 LLM
# 집계라 무보증 클래스(요일 오산과 동형) → 수집은 코드가 산출·감사 가능하게 한다.
# ─────────────────────────────────────────────────────────────────────────────
# (source 문자열, 발행 callout 라벨) — 고정 순서. 실제 정의·설명은 grm_handoff 에 있다
# (COVERAGE_SOURCE_LABELS / _HANDOFF_V2_ROW_KEEP — 배치5 Phase2 모듈 분리 때 이전).
# 여기 남아 있던 `_HANDOFF_V2_ROW_KEEP` 설명 주석은 상수를 따라가지 못한 고아였고, 그 탓에
# 정의 지점에는 설명이 한 줄도 없었다 — 2026-08-12 에 정의 지점으로 옮겼다.


# ─────────────────────────────────────────────────────────────────────────────
# 메인
# ─────────────────────────────────────────────────────────────────────────────


def _new_store_counters() -> dict[str, Any]:
    """[대기열 0단계] 저장 순서 요약 카운터(health JSON `store` 키·경고 판정에 쓴다)."""
    return {
        "order": "supabase-first",
        "dedup_mode": "notion",           # notion | supabase-fallback
        "dedup_error": "",                # fallback 일 때 Notion 조회 실패 사유(짧게)
        "supabase_saved": 0,              # 새로 저장(inserted)
        "supabase_duplicate": 0,          # 이미 있음(ignore-duplicates)
        "supabase_failed": 0,             # 예외·거부 — 정본이 빈다
        "supabase_skipped_undated": 0,    # 게시일 없음(published_date NOT NULL) — 시도 안 함
        "notion_failed": 0,               # Notion 생성 최종 실패
        "notion_failed_supabase_kept": 0,  # 그중 Supabase 에는 저장된 건
        "fallback_deferred": 0,           # Notion 조회 실패일 때 판정 불가로 다음 실행에 미룬 건
    }


def _store_count(counters: dict[str, Any] | None, key: str) -> None:
    if counters is not None:
        counters[key] = int(counters.get(key) or 0) + 1


def _append_supabase_copy(findings_supabase: tuple[str, str], item: IntakeItem,
                          collected_at: datetime, *, include_findings: bool) -> str:
    """Supabase raw_signals(+findings) 에 1건 쓴다. 반환: saved | duplicate | failed | undated.

    [대기열 0단계 2026-11-12] Notion 보다 **먼저** 부른다 — DB(정본)가 Notion 성패에 묶이지 않게.
    게시일 없는 항목(ICH 토픽 스냅샷 등)도 쓴다 — published_date 는 null 로 저장된다(migration 147,
    2026-11-12). 날짜를 지어 넣지 않는다. ("undated" 반환값은 하위호환으로만 남아 있다.)
    """
    supabase_url, supabase_service_key = findings_supabase
    mode = "raw_signals+findings" if include_findings else "raw_signals"
    try:
        if include_findings:
            result = append_intake_item_with_findings_to_supabase(
                supabase_url, supabase_service_key, item, collected_at=collected_at)
            if result.status in {"inserted", "raw_signal_inserted"}:
                log("INFO", f"FIND-1 raw_signals+findings Supabase append 완료 "
                            f"doc={item.document_id} raw={result.raw_signal_status} "
                            f"findings_inserted={result.findings_inserted} "
                            f"duplicates={result.findings_duplicate} "
                            f"invalid={result.findings_invalid}")
                return "saved"
            if result.status == "duplicate":
                log("INFO", f"FIND-1 raw_signals+findings Supabase append 중복 skip "
                            f"doc={item.document_id} raw={result.raw_signal_status} "
                            f"findings_duplicate={result.findings_duplicate}")
                return "duplicate"
            log("WARN", f"FIND-1 raw_signals+findings Supabase append skip "
                        f"doc={item.document_id} status={result.status} "
                        f"raw={result.raw_signal_status} errors={list(result.errors)}")
            # 원문(raw_signal)은 들어갔고 findings 일부만 거부된 경우는 정본 보존으로 본다.
            if getattr(result, "raw_signal_status", "") in {"inserted", "duplicate"}:
                return "saved" if result.raw_signal_status == "inserted" else "duplicate"
            return "failed"
        result = append_intake_item_to_supabase(
            supabase_url, supabase_service_key, item, collected_at=collected_at)
        if result.status == "inserted":
            log("INFO", f"FIND-1 raw_signals Supabase append 완료 doc={item.document_id}")
            return "saved"
        if result.status == "duplicate":
            log("INFO", f"FIND-1 raw_signals Supabase append 중복 skip doc={item.document_id}")
            return "duplicate"
        log("WARN", f"FIND-1 raw_signals Supabase append skip doc={item.document_id} "
                    f"status={result.status} errors={list(result.errors)}")
        return "failed"
    except Exception as e:  # noqa: BLE001 — Supabase 실패가 Notion 대기열 적재를 막지 않는다.
        log("WARN", f"FIND-1 {mode} Supabase append 실패 doc={item.document_id}: {e}")
        return "failed"


def insert_items(items: Iterable[IntakeItem], collected_at: datetime,
                 existing_ids: set[str], dry_run: bool, *,
                 existing_url_keys: set[str] | None = None,
                 findings_sqlite_path: str | None = None,
                 findings_sqlite_include_findings: bool = False,
                 findings_supabase: tuple[str, str] | None = None,
                 findings_supabase_include_findings: bool = False,
                 heal_candidates: list[IntakeItem] | None = None,
                 store_counters: dict[str, Any] | None = None,
                 queue_new_items: list[IntakeItem] | None = None,
                 queue_on_store: bool = False,
                 queue_only_keys: set[str] | None = None) -> tuple[int, int, int]:
    """Store source records and report inserted, skipped, and failed counts."""
    inserted = 0
    skipped = 0
    failed = 0
    for item in items:
        if not item.document_id:
            log("WARN", f"document_id 없음 — skip (source={item.source})")
            # 제외 장부: 회수 번호 빈값 등 — 키가 없어 내용 해시로 합성한다(`noid-...`). 규칙이 아니라
            # 원천 결함이라 규칙 버전은 고정값. 수집기가 고쳐지면 같은 문서가 다른 키로 들어온다.
            _xl.record(
                source=item.source,
                document_id="noid-" + hashlib.sha1(
                    f"{item.official_url}|{item.headline}|{item.date_iso}".encode("utf-8")
                ).hexdigest()[:16],
                official_url=item.official_url, title=item.headline,
                published_date=item.date_iso, reason_code="missing_document_id",
                rule_version="static-1", basis=_xl.BASIS_METADATA)
            continue
        _xl.LEDGER.note_included(item.source, item.document_id)   # 규칙 변경으로 다시 들어온 문서 해제
        # dedupe key = "source::document_id" (source 포함으로 FR/Recall ID 충돌 방지)
        dedup_key = f"{item.source}::{item.document_id}"
        if dedup_key in existing_ids:
            skipped += 1
            if heal_candidates is not None:
                heal_candidates.append(item)
            continue
        if queue_only_keys and dedup_key in queue_only_keys:
            # [대기열 5단계] 보충 — 정본에는 이미 있고 대기열에만 없는 문서다(넣기 실패분·과거분 백필이
            # 먼저 받은 최근 문서). 정본·노션에는 다시 쓰지 않고 대기열에만 넣는다.
            if queue_new_items is not None and not dry_run:
                queue_new_items.append(item)
            _store_count(store_counters, "queue_healed")
            existing_ids.add(dedup_key)
            skipped += 1
            continue
        # 2차: 같은 기사가 날짜만 바꿔 다시 온 경우(doc_id 가 달라져 위 검사를 빠져나간다).
        # 누적(insert 후 add)이라 **배치 안 중복**과 **실행 간 중복**을 한자리에서 함께 막는다.
        url_key = ""
        if existing_url_keys is not None and item.source in _CANONICAL_URL_DEDUP_SOURCES:
            url_key = canonical_url_key(item.source, item.official_url)
            if url_key and url_key in existing_url_keys:
                log("INFO", f"기사 permalink 중복 skip source={item.source} "
                            f"id={item.document_id} url={truncate(item.official_url, 90)}")
                skipped += 1
                continue
        if dry_run:
            log("INFO", f"[DRY] insert source={item.source} id={item.document_id} "
                       f"date={item.date_iso} rel={item.qa_relevance} head={truncate(item.headline, 60)}")
            inserted += 1
            existing_ids.add(dedup_key)
            if url_key:
                existing_url_keys.add(url_key)
            continue
        # [대기열 0단계] 정본(Supabase) 먼저. 실패해도 Notion 대기열 적재는 계속한다.
        supa_status = ""
        if findings_supabase:
            supa_status = _append_supabase_copy(
                findings_supabase, item, collected_at,
                include_findings=findings_supabase_include_findings)
            _store_count(store_counters, {
                "saved": "supabase_saved", "duplicate": "supabase_duplicate",
                "failed": "supabase_failed", "undated": "supabase_skipped_undated",
            }[supa_status])
        if queue_on_store and queue_new_items is not None and supa_status in {"saved", "duplicate"}:
            # [대기열 5단계] 넣기 기준 = 정본에 있다는 것이 확인된 문서. 노션 행 생성의 성패와 무관하다.
            # 정본 저장이 실패한 문서는 넣지 않는다(FK) — 내일 다시 새 문서로 온다.
            queue_new_items.append(item)
        ok = supa_status in {"saved", "duplicate"}
        if ok:
            inserted += 1
            existing_ids.add(dedup_key)
            if url_key:
                existing_url_keys.add(url_key)
            if queue_new_items is not None and not queue_on_store:
                # [대기열 그림자 2026-11-12] 노션 대기열에 새로 들어간 항목 = DB 대기열에도 넣을 항목.
                # (queue_on_store 면 위에서 정본 저장 직후에 이미 넣었다.)
                queue_new_items.append(item)
            if findings_sqlite_path:
                try:
                    if findings_sqlite_include_findings:
                        result = append_intake_item_with_findings_to_sqlite(
                            findings_sqlite_path, item, collected_at=collected_at)
                        if result.status in {"inserted", "raw_signal_inserted"}:
                            log("INFO", f"FIND-1 raw_signals+findings SQLite append 완료 "
                                        f"doc={item.document_id} raw={result.raw_signal_status} "
                                        f"findings_inserted={result.findings_inserted} "
                                        f"duplicates={result.findings_duplicate} "
                                        f"invalid={result.findings_invalid}")
                        elif result.status == "duplicate":
                            log("INFO", f"FIND-1 raw_signals+findings SQLite append 중복 skip "
                                        f"doc={item.document_id} raw={result.raw_signal_status} "
                                        f"findings_duplicate={result.findings_duplicate}")
                        else:
                            log("WARN", f"FIND-1 raw_signals+findings SQLite append skip "
                                        f"doc={item.document_id} status={result.status} "
                                        f"raw={result.raw_signal_status} errors={list(result.errors)}")
                    else:
                        result = append_intake_item_to_sqlite(
                            findings_sqlite_path, item, collected_at=collected_at)
                        if result.status == "inserted":
                            log("INFO", f"FIND-1 raw_signals SQLite append 완료 doc={item.document_id}")
                        elif result.status == "duplicate":
                            log("INFO", f"FIND-1 raw_signals SQLite append 중복 skip doc={item.document_id}")
                        else:
                            log("WARN", f"FIND-1 raw_signals SQLite append skip doc={item.document_id} "
                                        f"status={result.status} errors={list(result.errors)}")
                except Exception as e:  # noqa: BLE001 — additive sidecar must not break Notion flow.
                    mode = "raw_signals+findings" if findings_sqlite_include_findings else "raw_signals"
                    log("WARN", f"FIND-1 {mode} SQLite append 실패 doc={item.document_id}: {e}")
        else:
            failed += 1
            log("WARN", f"정본 저장 실패 — 대기열에 넣지 않음(다음 수집에 다시 온다) "
                        f"source={item.source} doc={item.document_id} status={supa_status or '꺼짐'}")
    return inserted, skipped, failed


# [수집 완전성 2026-11-08] Supabase raw_signals 는 "이번 실행에 Notion 에 새로 넣은 행"만 받았다.
# 그래서 사본 append 를 켜기 전(07-08 이전)에 들어온 행, 그날 POST 가 실패한 행은 원천에 매일
# 다시 나와도 Notion 중복으로 건너뛰어 영영 사본에 없다(ICH 0행·WHO 171건 중 20행). 건너뛴
# 항목을 모아 사본에 없는 것만 같은 append 함수로 채운다. 조회가 실패하면 아무것도 쓰지 않는다
# (모르는 채로 전부 POST 하지 않는다 — ignore-duplicates 라 무해하지만 호출 수가 수백 배다).
RAW_SIGNALS_HEAL_MAX_DEFAULT = 300


def heal_supabase_copies(supabase_url: str, service_key: str, items: list[IntakeItem],
                         collected_at: datetime, *, include_findings: bool = False,
                         max_heal: int = RAW_SIGNALS_HEAL_MAX_DEFAULT) -> dict[str, int]:
    """Notion 에는 있고 Supabase 사본엔 없는 항목을 채운다. 반환: 집계 dict(로그용)."""
    summary = {"candidates": 0, "present": 0, "missing": 0, "healed": 0,
               "failed": 0, "deferred": 0, "lookup_failed": 0, "skipped_bare": 0}
    # WHOPIR 재수집분은 PDF 보강 전 bare raw 다(보강은 신규 항목에만 돈다). 이걸 넣으면 Notion 의
    # 보강본보다 못한 행이 append-only 사본에 영구히 박힌다 → 건너뛰고 백필 스크립트(Notion 본)가 맡는다.
    try:
        from collect_who import whopir_raw_is_bare as _bare
    except ImportError:
        def _bare(_raw: Any) -> bool:
            return False
    by_id: dict[str, IntakeItem] = {}
    for item in items:
        if item.source == SOURCE_WHO and _bare(item.raw_payload):
            summary["skipped_bare"] += 1
            continue
        # 게시일이 없는 항목(ICH 토픽 스냅샷)도 채운다 — published_date null 허용(migration 147).
        record = raw_signal_from_intake_item(item, collected_at=collected_at)
        rid = str(record.get("raw_signal_id") or "")
        if rid:
            by_id.setdefault(rid, item)
    summary["candidates"] = len(by_id)
    if not by_id:
        return summary
    present = existing_raw_signal_ids(supabase_url, service_key, list(by_id))
    if present is None:
        summary["lookup_failed"] = 1
        log("WARN", f"Supabase 사본 보충: raw_signals 조회 실패 — 이번 실행은 보충 생략 "
                    f"(후보 {len(by_id)}건)")
        return summary
    missing = [rid for rid in sorted(by_id) if rid not in present]
    summary["present"] = len(by_id) - len(missing)
    summary["missing"] = len(missing)
    if len(missing) > max_heal:
        summary["deferred"] = len(missing) - max_heal
        missing = missing[:max_heal]
    append = (append_intake_item_with_findings_to_supabase if include_findings
              else append_intake_item_to_supabase)
    for rid in missing:
        item = by_id[rid]
        try:
            result = append(supabase_url, service_key, item, collected_at=collected_at)
        except Exception as e:  # noqa: BLE001 — 부가 경로가 수집을 깨지 않게
            summary["failed"] += 1
            log("WARN", f"Supabase 사본 보충 예외 doc={item.document_id}: {type(e).__name__}")
            continue
        if result.status in {"inserted", "raw_signal_inserted", "duplicate", "partial"}:
            summary["healed"] += 1
        else:
            summary["failed"] += 1
            log("WARN", f"Supabase 사본 보충 실패 source={item.source} doc={item.document_id} "
                        f"status={result.status} errors={list(result.errors)[:2]}")
    log("INFO", f"Supabase 사본 보충: 후보 {summary['candidates']} · 이미 있음 {summary['present']} · "
                f"없음 {summary['missing']} · 채움 {summary['healed']} · 실패 {summary['failed']} · "
                f"다음 실행으로 미룸 {summary['deferred']} · WHO 보강 전 건너뜀 {summary['skipped_bare']} · "
                f"게시일 없음 건너뜀 {summary.get('skipped_undated', 0)}")
    return summary


_ALL_SOURCES = ["fr", "recall", "ema", "mhra", "pics", "eca", "wl"]
# ich/mfds 는 opt-in feature flag 소스라 _ALL_SOURCES(기본 all)엔 넣지 않되,
# --sources 선택지와 handoff source 매핑에는 포함한다.
_SOURCE_CHOICES = _ALL_SOURCES + ["mfds", "ich", "who", "hc", "fda483", "ispe",
                                  "eu_gmp_ncr", "mhra_gmp_ncr", "none"]
_SOURCE_TOKEN_TO_NOTION = {
    "fr": SOURCE_FR,
    "recall": SOURCE_RECALL,
    "ema": SOURCE_EMA,
    "mhra": SOURCE_MHRA,
    "pics": SOURCE_PICS,
    "eca": SOURCE_ECA,
    "wl": SOURCE_FDA_WL,
    "mfds": SOURCE_MFDS,
    "ich": SOURCE_ICH,
    "who": SOURCE_WHO,
    "hc": SOURCE_HC,
    "fda483": SOURCE_FDA_483,
    "ispe": SOURCE_ISPE,
    "eu_gmp_ncr": SOURCE_EU_GMP_NCR,
    "mhra_gmp_ncr": SOURCE_MHRA_GMP_NCR,
}


def ran_source_keys(enabled: dict[str, bool]) -> list[str]:
    """켜진 원천 가운데 health row 가 있는 것(= 이 실행이 부른 수집기). 오류 여부는 row 의 error 가 따로 말한다."""
    rows = {spec.prefix for spec in INTAKE_SOURCE_SPECS}
    return sorted(k for k, on in enabled.items() if on and k in rows)


def _listing_partial(stats: CollectionStats) -> dict[str, bool]:
    """FDA 목록을 끝까지 읽지 못했는가. record_fda_checks.py 가 '확인을 마친 시각'을 올릴지 정할 때 본다(가산 키).
    회수는 원천이 말한 건수와 받은 건수가 맞아야 한다(중간에 빈 쪽·404 로 끊긴 것을 잡는다)."""
    recall = stats.collection_caps.get("OpenFDA 회수") or {}
    total = recall.get("source_total")
    return {
        "recall": bool(stats.recall_truncated or recall.get("cap_hit") or total is None
                       or int(recall.get("fetched") or 0) < total),
        "wl": bool(stats.wl_listing_truncated),
        "fda483": bool(stats.fda483_source_degraded),
    }


def _health_payload(
    *,
    health: HealthCheckResult,
    stats: CollectionStats,
    run_date: date,
    start: date,
    end: date,
    event_name: str,
    dry_run: bool,
    requested_sources: list[str],
    active: set[str],
    flags: dict[str, bool],
    handoff_emitted: bool,
    handoff_failed: bool,
    handoff_row_count: int,
    handoff_url: str,
    handoff_error_msg: str,
    handoff_window_days: int = 0,
    aged_unconsumed_new: int = 0,
    ran_sources: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    return {
        "schema_version": "grm-health/v1",
        "generated_at_kst": now_kst().isoformat(),
        "run_date_kst": run_date.isoformat(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "event_name": event_name,
        "dry_run": dry_run,
        "requested_sources": requested_sources,
        "active_sources": sorted(active),
        # 실제로 돈 원천(health row key). active_sources 는 --sources 토큰뿐이라 ENABLE_* 로 켠 식약처 원천이 빠진다 —
        # 그 뜻은 바꾸지 않고 칸을 더한다(12-30: 회원 화면의 회수·처분·실사가 늘 '확인하지 못함'이었다).
        "ran_sources": sorted(ran_sources),
        "flags": flags,
        "health": health.to_dict(),
        "sources": _source_health_rows(stats),
        "collection_caps": dict(stats.collection_caps),
        "listing_partial": _listing_partial(stats),
        "collect_backlog": dict(stats.collect_backlog),
        "mfds_reconcile_health": stats.mfds_reconcile_health,
        "ema_news_body": dict(stats.ema_news_body),
        # 제외 장부 - 소스별 excluded 가 원천 대조(원천=수집+제외+미뤄짐)의 '제외' 항이다(가산 키).
        "exclusion_ledger": dict(stats.exclusion_ledger),
        # [대기열 0단계] 저장 순서·두 저장소 성패·중복 판정 기준(가산 키).
        "store": dict(stats.store_summary),
        "handoff": {
            "emitted": handoff_emitted,
            "failed": handoff_failed,
            "row_count": handoff_row_count,
            "url": handoff_url,
            "error_msg": handoff_error_msg,
            "window_days": handoff_window_days,
            "aged_unconsumed_new": aged_unconsumed_new,   # B1: 윈도우 밖 미소비 New(하한)
        },
    }


def _dedupe_abort_health_payload(
    *,
    error: Exception,
    stats: CollectionStats,
    run_date: date,
    start: date,
    end: date,
    event_name: str,
    dry_run: bool,
    requested_sources: list[str],
    active: set[str],
) -> dict[str, Any]:
    """Write health details when DB deduplication fails before insertion."""
    health = HealthCheckResult()
    health.add_failure(
        "intake-dedupe-db-failed", "Supabase",
        "정본·대기열 중복 조회 실패 — 중복 삽입을 막으려고 적재 전에 중단(이날 수집분 미적재·"
        "handoff 미생성). 일시 "
        "장애면 실패 job 재실행으로 복구한다(넘기면 다음 정기 실행이 수집 윈도우로 되받는다)",
        str(error),
    )
    health.finalize()
    return _health_payload(
        health=health, stats=stats, run_date=run_date, start=start, end=end,
        event_name=event_name, dry_run=dry_run, requested_sources=requested_sources,
        active=active, flags={}, handoff_emitted=False, handoff_failed=False,
        handoff_row_count=0, handoff_url="", handoff_error_msg="",
    )


def _fda483_prefetch_enabled(cfg: RunConfig, dry_run: bool) -> bool:
    """483 기보유 사전조회를 돌릴지 — **수집 게이트와 반드시 같은 조건**이어야 한다.

    ★2026-08-05 회귀. 종전 호출부 게이트는 ``("fda483" in active) and not dry_run`` 이었다.
      그런데 ``--sources`` 미지정(=일일 스케줄, GRM_SOURCES 빈 값)이면 active 는
      ``_ALL_SOURCES``(fr·recall·ema·mhra·pics·eca·wl)이고 **여기에 fda483 은 없다**.
      483 수집 자체는 ``ENABLE_FDA_483`` env 로 켜지므로(``cfg.enable_fda483``,
      RunConfig.from_env) 수집은 매일 돌면서 사전조회만 꺼져 있었다 — #619 가 넣은
      PDF·OCR 건너뛰기가 **정기 실행에서 한 번도 동작한 적이 없다.**

      실측 대조(같은 커밋):
        정기 3연속(08-02·03·04): 기보유 건너뜀 0   · OCR 200/200쪽 · 예산초과 24 · 신규 0~1건
        수동 --sources fda483  : 기보유 건너뜀 132 · OCR 14/200쪽  · 예산초과 0
      #619 의 검증이 하필 후자 한 번뿐이었다. **측정에 쓴 호출 형태가 결론을 정했다.**

    ★게이트가 갈리면 최적화는 소리 없이 사라진다(건수도 로그도 정상으로 보인다).
      조건을 이 한 곳에만 둔다 — 호출부에서 다시 인라인 식으로 적지 말 것.
      Fda483PrefetchGateTest 가 AST 로 호출부를 잠근다.
    """
    return cfg.enable_fda483 and not dry_run


def _fda483_prefetch_db(cfg: "RunConfig", dry_run: bool) -> "tuple[str, str] | None":
    """Connection settings for the FDA 483 queue prefetch."""
    if dry_run:
        return None
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not cfg.findings_supabase_url or not key:
        return None
    return cfg.findings_supabase_url, key


def _fda483_known_document_ids(
    run_date: date, enf_start: date, end: date, *, enabled: bool,
    db: "tuple[str, str] | None" = None,
) -> set[str] | None:
    """FDA 483 수집 **전에** 이미 저장된 문서 키를 조회한다(없으면 None → 종전 동작).

    ★왜 별도 조회인가: 기존 dedup 조회(아래 "3) Notion 기존 row")는 수집이 **끝난 뒤**에
      돈다. 그래서 483 수집기는 창(기본 30일) 안의 문서를 매일 전부 다시 받아 OCR 하고,
      그 결과를 적재 시점에 버렸다 — 2026-08-01 실측: **신규 1건**을 위해 OCR 200쪽(예산
      전량)을 태우고 17건을 예산 부족으로 건너뛰었으며, 3일 연속 같은 값이었다.
      기존 조회를 앞당기지 않고 483 전용 조회를 하나 더 두는 이유는 **기존 dedup 흐름을
      한 줄도 건드리지 않기 위해서**다(그 경로는 실패 시 중단이라 순서를 바꾸면 파급이 크다).

    ★실패는 절대 수집을 막지 않는다 — 조회가 죽으면 None 을 돌려 **오늘과 똑같이** 동작한다.
      건너뛰기는 비용 최적화이지 정합성 장치가 아니다(정합성은 적재 dedup 이 계속 책임진다).
    """
    if not enabled or db is None:
        return None
    window = max(1, (end - enf_start).days + 1)
    try:
        since = (run_date - timedelta(days=window)).isoformat()
        known = grm_queue.QueueStore(*db).queue_keys_for_source(SOURCE_FDA_483, since)
    except Exception as e:  # The prefetch only saves PDF and OCR work.
        log("WARN", f"FDA 483 queue lookup failed; proceeding with collection: {type(e).__name__}")
        return None
    log("INFO", f"FDA 483: {len(known)} documents already queued in the last {window} days")
    return known


def _eu_ncr_known_refs(
    db: "tuple[str, str] | None",
) -> "Callable[[list[str]], set[str] | None] | None":
    """EU NCR doc_ref 목록 → 정본(raw_signals)에 있는 것. DB 설정이 없으면 None(기본 창만 수집)."""
    if db is None:
        return None
    store = grm_queue.QueueStore(*db)

    def lookup(refs: list[str]) -> "set[str] | None":
        keys = store.existing_raw_keys([(SOURCE_EU_GMP_NCR, r) for r in refs])
        if keys is None:
            return None
        return {r for r in refs if grm_queue.row_key(SOURCE_EU_GMP_NCR, r) in keys}
    return lookup


# 제외 장부를 읽어 둘 소스 - 장부에 쓰는 소스(연결된 버림 지점이 있는 소스)와 일치시킨다.
_EXCLUSION_LEDGER_SOURCES = (SOURCE_FDA_483, SOURCE_FDA_WL, SOURCE_MFDS,
                             # 2026-11 원천 대조 확장에서 연결: MHRA 경보(의료기기 FSN)·ISPE(홍보성)·
                             # HC 회수(범위 밖 기관·Category·정정)·WHO RSS(범위 밖 프로그램)
                             SOURCE_MHRA, SOURCE_ISPE, SOURCE_HC, SOURCE_WHO,
                             SOURCE_ICH)   # 2026-12-26: 지침 번호가 있는데 버린 줄


def _configure_exclusion_ledger(dry_run: bool, active: set[str], cfg: RunConfig,
                                run_date: date) -> bool:
    """제외 장부 활성화 - `ENABLE_INTAKE_EXCLUSION_LEDGER`(기본 off) + SUPABASE_URL/SERVICE_ROLE_KEY.

    dry-run 에서는 쓰지 않는다. 읽기 실패는 수집을 막지 않는다(전량 재판정 = 오늘과 동일 동작).
    """
    _xl.LEDGER.reset()
    if not env_flag("ENABLE_INTAKE_EXCLUSION_LEDGER"):
        return False
    if dry_run:
        log("INFO", "ENABLE_INTAKE_EXCLUSION_LEDGER=true 이지만 dry-run 이므로 제외 장부 생략")
        return False
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not _xl.LEDGER.configure(cfg.findings_supabase_url, key, run_date):
        log("WARN", "ENABLE_INTAKE_EXCLUSION_LEDGER=true 이지만 SUPABASE_URL(https)/"
                    "SUPABASE_SERVICE_ROLE_KEY 미설정 - 제외 장부 비활성")
        return False
    try:
        n = _xl.LEDGER.load_known(_EXCLUSION_LEDGER_SOURCES)
    except Exception as e:  # noqa: BLE001
        _xl.LEDGER.load_failed = True
        n = 0
        log("WARN", f"제외 장부 읽기 중 예외(무시): {type(e).__name__}")
    if _xl.LEDGER.load_failed:
        log("WARN", f"제외 장부 읽기 실패({_xl.LEDGER.last_error}) - 전량 재판정으로 진행(비용만 증가)")
    else:
        log("INFO", f"제외 장부 {n}건 로드(소스 {len(_EXCLUSION_LEDGER_SOURCES)}종)")
    return True


def _log_exclusion_summary(summary: dict[str, Any]) -> None:
    if not summary.get("enabled"):
        return
    per = ", ".join(f"{s}: 제외 {v['excluded']}·건너뜀 {v['skipped_known']}"
                    for s, v in sorted(summary.get("by_source", {}).items())) or "없음"
    log("INFO", f"제외 장부: {per} · 저장 {summary['flushed']}(실패 {summary['flush_failed']}) · "
                f"해제 {summary['released']}(실패 {summary['release_failed']}) · "
                f"읽기실패={summary['load_failed']}")


def _run_collection(cfg: RunConfig, active: set[str], run_date: date,
                    start: date, end: date, enf_start: date,
                    *, fda483_known_ids: set[str] | None = None,
                    eu_ncr_known_refs: "Callable[[list[str]], set[str] | None] | None" = None,
                    ) -> tuple[CollectionStats, tuple[list[IntakeItem], ...]]:
    """[배치6 Phase4] 소스별 수집 블록(flag→수집→stats)을 실행해 stats 와 18개 소스
    item 리스트를 반환한다. 소스별 env alias 는 cfg 에서 재바인딩(바디 무수정). 수집 블록
    자체는 소스별 window/키/health 추출이 상이해 bespoke 유지 — 새 소스는 여기 블록 1개 +
    grm_common.INTAKE_SOURCE_SPECS 1건으로 insert/health 가 자동 처리된다."""
    openfda_key = cfg.openfda_key
    enable_mfds = cfg.enable_mfds
    data_go_kr_key = cfg.data_go_kr_key
    enable_moleg_api = cfg.enable_moleg_api
    enable_mfds_law = cfg.enable_mfds_law
    data_go_kr_service_key = cfg.data_go_kr_service_key
    law_go_kr_oc = cfg.law_go_kr_oc
    enable_mfds_recall = cfg.enable_mfds_recall
    enable_mfds_admin = cfg.enable_mfds_admin
    enable_mfds_gmp_cert = cfg.enable_mfds_gmp_cert
    enable_mfds_safety_letter = cfg.enable_mfds_safety_letter
    enable_mfds_gmp_inspection = cfg.enable_mfds_gmp_inspection
    enable_ich = cfg.enable_ich
    enable_who = cfg.enable_who
    enable_hc = cfg.enable_hc
    enable_fda483 = cfg.enable_fda483
    enable_ispe = cfg.enable_ispe
    enable_eu_gmp_ncr = cfg.enable_eu_gmp_ncr
    enable_mhra_gmp_ncr = cfg.enable_mhra_gmp_ncr
    stats = CollectionStats()

    # ── Phase 1: Official API ──────────────────────────────────────────────
    fr_items: list[IntakeItem] = []
    if "fr" in active:
        fr_items, fr_err = collect_federal_register(start, end)
        stats.fr_fetched = len(fr_items)
        if fr_err:
            stats.fr_error = True
            stats.fr_error_msg = fr_err
            if "truncated" in fr_err:
                stats.fr_truncated = True

    recall_items: list[IntakeItem] = []
    if "recall" in active:
        LAST_CAP_HEALTH.pop("recall", None)
        recall_items, rec_err = collect_openfda_recalls(enf_start, end, openfda_key)
        _record_cap(stats, "OpenFDA 회수", LAST_CAP_HEALTH.get("recall", {}), (enf_start, end))
        stats.recall_fetched = len(recall_items)
        if rec_err:
            stats.recall_error = True
            stats.recall_error_msg = rec_err
            if "truncated" in rec_err:
                stats.recall_truncated = True

    # ── Phase 2: RSS / HTML (v15.1) ───────────────────────────────────────
    ema_items: list[IntakeItem] = []
    if "ema" in active:
        LAST_CAP_HEALTH.pop("ema", None)
        ema_items, ema_err = collect_ema_rss(start, end)
        _record_cap(stats, "EMA 발췌", LAST_CAP_HEALTH.get("ema", {}), (start, end))
        stats.ema_fetched = len(ema_items)
        if ema_err:
            stats.ema_error = True
            stats.ema_error_msg = ema_err

    mhra_items: list[IntakeItem] = []
    mhra_alert_items: list[IntakeItem] = []
    if "mhra" in active:
        mhra_items, mhra_err = collect_mhra_rss(start, end)
        stats.mhra_fetched = len(mhra_items)
        if mhra_err:
            stats.mhra_error = True
            stats.mhra_error_msg = mhra_err
        # [MHRA 회수 커버리지 수리] 같은 "mhra" 토큰으로 의약품 회수 채널도 함께 수집.
        LAST_CAP_HEALTH.pop("mhra_alert", None)
        mhra_alert_items, mhra_alert_err = collect_mhra_alerts(start, end)
        _record_cap(stats, "MHRA 경보 본문", LAST_CAP_HEALTH.get("mhra_alert", {}), (start, end))
        stats.mhra_alert_fetched = len(mhra_alert_items)
        if mhra_alert_err:
            stats.mhra_alert_error = True
            stats.mhra_alert_error_msg = mhra_alert_err

    pics_items: list[IntakeItem] = []
    if "pics" in active:
        pics_items, pics_err = collect_pics_rss(start, end)
        stats.pics_fetched = len(pics_items)
        if pics_err:
            stats.pics_error = True
            stats.pics_error_msg = pics_err

    eca_items: list[IntakeItem] = []
    if "eca" in active:
        LAST_CAP_HEALTH.pop("eca", None)
        eca_items, eca_err = collect_eca_rss(start, end)
        _record_cap(stats, "ECA 발췌", LAST_CAP_HEALTH.get("eca", {}), (start, end))
        stats.eca_fetched = len(eca_items)
        if eca_err:
            stats.eca_error = True
            stats.eca_error_msg = eca_err

    wl_items: list[IntakeItem] = []
    if "wl" in active:
        wl_items, wl_err = collect_fda_warning_letters(start, end)
        stats.wl_fetched = len(wl_items)
        # P1: 본문 excerpt 실패는 graceful(메타 카드 유지) — warning 표면화용 집계.
        wl_body_health = LAST_WL_HEALTH.get("wl_body") or {}
        stats.wl_body_attempted = int(wl_body_health.get("attempted") or 0)
        stats.wl_body_failed = int(wl_body_health.get("failed") or 0)
        wl_body_full_health = LAST_WL_HEALTH.get("wl_body_full") or {}
        stats.wl_body_full_attempted = int(wl_body_full_health.get("attempted") or 0)
        stats.wl_body_full_failed = int(wl_body_full_health.get("failed") or 0)
        wl_v = wl_violations_run_counts(wl_items)
        stats.wl_violations_filled = wl_v["filled"]
        stats.wl_violations_unsupported = wl_v["unsupported"]
        stats.wl_violations_unmarked = wl_v["unmarked"]
        stats.wl_violations_unsupported_docs = wl_v["unsupported_docs"]
        stats.wl_violations_out_of_scope = wl_v["out_of_scope"]
        wl_listing = LAST_WL_HEALTH.get("listing") or {}
        _record_cap(stats, "FDA WL 목록", wl_listing, (start, end))
        stats.wl_listing_backbone = str(wl_listing.get("backbone") or "")
        stats.wl_listing_truncated = bool(wl_listing.get("truncated"))
        stats.wl_listing_detail = str(wl_listing.get("detail") or "")
        if wl_err:
            stats.wl_error = True
            stats.wl_error_msg = wl_err

    # ── Phase 2b: MFDS (ENABLE_MFDS=true 시 실행, 기본 false) ───────────────
    mfds_items: list[IntakeItem] = []
    if enable_mfds:
        log("INFO", "=== MFDS 수집 시작 ===")
        if data_go_kr_key and not enable_moleg_api:
            log("INFO", "DATA_GO_KR_KEY 존재하지만 ENABLE_MOLEG_API=false - ogLmPp 호출 없이 RSS primary 사용")
        try:
            from collect_mfds import collect_mfds
            mfds_key = data_go_kr_key if enable_moleg_api else None
            mfds_items, mfds_err = collect_mfds(start, end, mfds_key)
        except Exception as e:
            mfds_items, mfds_err = [], str(e)
        stats.mfds_fetched = len(mfds_items)
        if mfds_err:
            stats.mfds_error = True
            stats.mfds_error_msg = mfds_err
            log("WARN", f"MFDS 오류: {mfds_err}")
    else:
        log("INFO", "ENABLE_MFDS=false — MFDS 수집 건너뜀")

    # ── MFDS law/admrul official API replacements (ENABLE_MFDS_LAW=true) ─────
    mfds_law_items: list[IntakeItem] = []
    if enable_mfds_law:
        log("INFO", "=== MFDS 법제처 행정규칙·법령 API 수집 시작 ===")
        if not data_go_kr_service_key:
            mfds_law_err = "DATA_GO_KR_SERVICE_KEY 환경변수 필요"
            mfds_law_items = []
        else:
            try:
                from collect_mfds_law import collect_mfds_law
                mfds_law_items, mfds_law_err = collect_mfds_law(
                    start, end, data_go_kr_service_key, law_go_kr_oc=law_go_kr_oc)
            except Exception as e:
                mfds_law_items, mfds_law_err = [], str(e)
        stats.mfds_law_fetched = len(mfds_law_items)
        if mfds_law_err:
            stats.mfds_law_error = True
            stats.mfds_law_error_msg = mfds_law_err
            log("WARN", f"MFDS Law 오류: {mfds_law_err}")
    else:
        log("INFO", "ENABLE_MFDS_LAW=false — MFDS 법제처 행정규칙·법령 API 수집 건너뜀")

    # ── Phase 2c: MFDS Recall / Self-Check (ENABLE_MFDS_RECALL=true 시 실행) ─
    mfds_recall_items: list[IntakeItem] = []
    if enable_mfds_recall:
        log("INFO", "=== MFDS 회수·판매중지 수집 시작 ===")
        if not data_go_kr_service_key:
            mfds_recall_err = "DATA_GO_KR_SERVICE_KEY 환경변수 필요"
            mfds_recall_items = []
        else:
            try:
                import collect_mfds_recall as mfds_recall
                # P0: 지연공개 대응 — 넓은 enforcement 윈도우 사용
                mfds_recall_items, mfds_recall_err = mfds_recall.collect_mfds_recall(
                    enf_start, end, data_go_kr_service_key)
                _record_cap(stats, "식약처 회수", mfds_recall.LAST_HEALTH, (enf_start, end))
                recall_health = dict(
                    mfds_recall.LAST_HEALTH, window_start=enf_start.isoformat(),
                    window_end=end.isoformat(), failed=bool(mfds_recall_err))
                # 사유 문구가 고쳐져 새 id 가 된 고시는 기존 행의 id 를 다시 쓴다(고아·중복 행 방지).
                import mfds_recall_existing_ids
                mfds_recall_items = mfds_recall.apply_stable_ids(
                    mfds_recall_items,
                    mfds_recall_existing_ids.fetch_existing_recall_index(enf_start, end)
                    if mfds_recall_items else {},
                    recall_health)
                recall_health["collected_ids"] = [i.document_id for i in mfds_recall_items]
                stats.mfds_reconcile_health["mfds_recall"] = recall_health
            except Exception as e:
                mfds_recall_items, mfds_recall_err = [], str(e)
        stats.mfds_recall_fetched = len(mfds_recall_items)
        if mfds_recall_err:
            stats.mfds_recall_error = True
            stats.mfds_recall_error_msg = mfds_recall_err
            log("WARN", f"MFDS Recall 오류: {mfds_recall_err}")
    else:
        log("INFO", "ENABLE_MFDS_RECALL=false — MFDS 회수·판매중지 수집 건너뜀")

    # ── Phase 2c: MFDS Administrative Actions (ENABLE_MFDS_ADMIN=true 시 실행) ─
    mfds_admin_items: list[IntakeItem] = []
    if enable_mfds_admin:
        log("INFO", "=== MFDS 행정처분 수집 시작 ===")
        if not data_go_kr_service_key:
            mfds_admin_err = "DATA_GO_KR_SERVICE_KEY 환경변수 필요"
            mfds_admin_items = []
        else:
            try:
                import collect_mfds_admin_action as mfds_admin
                # P0: 지연공개 대응 — 넓은 enforcement 윈도우 사용
                mfds_admin_items, mfds_admin_err = mfds_admin.collect_mfds_admin_actions(
                    enf_start, end, data_go_kr_service_key)
                _record_cap(stats, "식약처 행정처분", mfds_admin.LAST_HEALTH, (enf_start, end))
                stats.mfds_admin_total_count_warning = mfds_admin.LAST_HEALTH.get(
                    "total_count_warning", "")
                stats.mfds_admin_item_code_warning = mfds_admin.LAST_HEALTH.get("item_code_warning", "")
                stats.mfds_reconcile_health["mfds_admin"] = dict(
                    mfds_admin.LAST_HEALTH, window_start=enf_start.isoformat(),
                    window_end=end.isoformat(), failed=bool(mfds_admin_err),
                    collected_ids=[i.document_id for i in mfds_admin_items])
            except Exception as e:
                mfds_admin_items, mfds_admin_err = [], str(e)
        stats.mfds_admin_fetched = len(mfds_admin_items)
        if mfds_admin_err:
            stats.mfds_admin_error = True
            stats.mfds_admin_error_msg = mfds_admin_err
            log("WARN", f"MFDS Admin 오류: {mfds_admin_err}")
    else:
        log("INFO", "ENABLE_MFDS_ADMIN=false — MFDS 행정처분 수집 건너뜀")

    # ── MFDS GMP Certificate Status (ENABLE_MFDS_GMP_CERT=true 시 실행) ─────
    mfds_gmp_cert_items: list[IntakeItem] = []
    if enable_mfds_gmp_cert:
        log("INFO", "=== MFDS GMP 적합판정서 발급현황 수집 시작 ===")
        if not data_go_kr_service_key:
            mfds_gmp_cert_err = "DATA_GO_KR_SERVICE_KEY 환경변수 필요"
            mfds_gmp_cert_items = []
        else:
            try:
                import collect_mfds_gmp_cert as mfds_gmp_cert
                mfds_gmp_cert_items, mfds_gmp_cert_err = mfds_gmp_cert.collect_mfds_gmp_certs(
                    start, end, data_go_kr_service_key)
                _record_cap(stats, "식약처 GMP 적합판정", mfds_gmp_cert.LAST_HEALTH, (start, end))
            except Exception as e:
                mfds_gmp_cert_items, mfds_gmp_cert_err = [], str(e)
        stats.mfds_gmp_cert_fetched = len(mfds_gmp_cert_items)
        if mfds_gmp_cert_err:
            stats.mfds_gmp_cert_error = True
            stats.mfds_gmp_cert_error_msg = mfds_gmp_cert_err
            log("WARN", f"MFDS GMP Certificate 오류: {mfds_gmp_cert_err}")
    else:
        log("INFO", "ENABLE_MFDS_GMP_CERT=false — MFDS GMP 적합판정서 수집 건너뜀")

    # ── MFDS Safety Letter API (ENABLE_MFDS_SAFETY_LETTER=true 시 실행) ─────
    mfds_safety_letter_items: list[IntakeItem] = []
    if enable_mfds_safety_letter:
        log("INFO", "=== MFDS 안전성서한 API 수집 시작 ===")
        if not data_go_kr_service_key:
            mfds_safety_letter_err = "DATA_GO_KR_SERVICE_KEY 환경변수 필요"
            mfds_safety_letter_items = []
        else:
            try:
                import collect_mfds_safety_letter as mfds_safety_letter
                mfds_safety_letter_items, mfds_safety_letter_err = mfds_safety_letter.collect_mfds_safety_letters(
                    start, end, data_go_kr_service_key)
                _record_cap(stats, "식약처 안전성서한", mfds_safety_letter.LAST_HEALTH, (start, end))
            except Exception as e:
                mfds_safety_letter_items, mfds_safety_letter_err = [], str(e)
        stats.mfds_safety_letter_fetched = len(mfds_safety_letter_items)
        if mfds_safety_letter_err:
            stats.mfds_safety_letter_error = True
            stats.mfds_safety_letter_error_msg = mfds_safety_letter_err
            log("WARN", f"MFDS Safety Letter 오류: {mfds_safety_letter_err}")
    else:
        log("INFO", "ENABLE_MFDS_SAFETY_LETTER=false — MFDS 안전성서한 API 수집 건너뜀")

    # ── Phase 2d: MFDS GMP Inspection Results (ENABLE_MFDS_GMP_INSPECTION=true 시 실행) ─
    mfds_gmp_inspection_items: list[IntakeItem] = []
    if enable_mfds_gmp_inspection:
        log("INFO", "=== MFDS GMP 실태조사 결과 수집 시작 ===")
        try:
            import collect_mfds_gmp_inspection as mfds_gmp_module
            mfds_gmp_inspection_items, mfds_gmp_inspection_err = mfds_gmp_module.collect_mfds_gmp_inspections(
                start, end)
            gmp_health = getattr(mfds_gmp_module, "LAST_HEALTH", {}) or {}
            _record_cap(stats, "식약처 GMP 실사", gmp_health, (start, end))
        except Exception as e:
            mfds_gmp_inspection_items, mfds_gmp_inspection_err = [], str(e)
            gmp_health = {}
        stats.mfds_gmp_inspection_fetched = len(mfds_gmp_inspection_items)
        stats.mfds_gmp_inspection_parse_status = dict(gmp_health.get("parse_status_counts") or {})
        stats.mfds_gmp_inspection_deficiency = dict(gmp_health.get("deficiency_counts") or {})
        stats.mfds_gmp_inspection_manual_review = int(gmp_health.get("manual_review_count") or 0)
        stats.mfds_gmp_inspection_unreadable_tables = sum(
            item.raw_payload.get("gmp_deficiency_table_status") == "unreadable"
            for item in mfds_gmp_inspection_items
        )
        stats.mfds_gmp_inspection_page_warnings = list(gmp_health.get("page_warnings") or [])
        # [상세보기 결정론 승격 2026-07-02] 지적 표 추출 관측(degrade 는 요약카드 유지 — 비차단).
        deficiency_table_health = gmp_health.get("deficiency_table") or {}
        stats.gmp_deficiency_table_enabled = bool(deficiency_table_health.get("enabled"))
        stats.gmp_deficiency_table_attempted = int(deficiency_table_health.get("attempted") or 0)
        stats.gmp_deficiency_table_extracted = int(deficiency_table_health.get("extracted") or 0)
        stats.gmp_deficiency_table_failed = int(deficiency_table_health.get("failed") or 0)
        stats.gmp_deficiency_table_warnings = list(deficiency_table_health.get("warnings") or [])
        stats.gmp_deficiency_row_gaps = list(deficiency_table_health.get("row_gaps") or [])
        if stats.gmp_deficiency_table_failed:
            log("WARN", "MFDS GMP 지적 표 추출 degrade "
                        f"{stats.gmp_deficiency_table_failed}건(요약카드 유지): "
                        f"{stats.gmp_deficiency_table_warnings}")
        if mfds_gmp_inspection_err:
            stats.mfds_gmp_inspection_error = True
            stats.mfds_gmp_inspection_error_msg = mfds_gmp_inspection_err
            log("WARN", f"MFDS GMP Inspection 오류: {mfds_gmp_inspection_err}")
    else:
        log("INFO", "ENABLE_MFDS_GMP_INSPECTION=false — MFDS GMP 실태조사 결과 수집 건너뜀")

    # ── P1: ICH 직접 모니터링 (ENABLE_ICH=true 시 실행) ──────────────────────
    ich_items: list[IntakeItem] = []
    if enable_ich:
        log("INFO", "=== ICH 수집 시작 ===")
        try:
            from collect_ich import collect_ich
            ich_items, ich_err = collect_ich(run_date)
        except Exception as e:  # noqa: BLE001
            ich_items, ich_err = [], str(e)
        stats.ich_fetched = len(ich_items)
        if ich_err:
            stats.ich_error = True
            stats.ich_error_msg = ich_err
            log("WARN", f"ICH 오류: {ich_err}")
    else:
        log("INFO", "ENABLE_ICH=false — ICH 수집 건너뜀")

    # ── P1: WHO Prequalification (ENABLE_WHO=true 또는 --sources who) ─────────
    who_items: list[IntakeItem] = []
    if enable_who:
        log("INFO", "=== WHO 수집 시작 ===")
        try:
            import collect_who as who_module
            who_items, who_err = who_module.collect_who(start, end)
            who_health = getattr(who_module, "LAST_HEALTH", {}) or {}
        except Exception as e:  # noqa: BLE001
            who_items, who_err = [], str(e)
            who_health = {}
        stats.who_fetched = len(who_items)
        # P1: WHOPIR excerpt 실패/cap 은 graceful(링크 카드 유지) — warning 표면화용 집계.
        whopir_excerpt_health = who_health.get("whopir_excerpt") or {}
        _record_cap(stats, "WHOPIR 발췌", whopir_excerpt_health, (start, end))
        stats.whopir_excerpt_attempted = int(whopir_excerpt_health.get("attempted") or 0)
        stats.whopir_excerpt_failed = int(whopir_excerpt_health.get("failed") or 0)
        stats.whopir_excerpt_capped = int(bool(whopir_excerpt_health.get("capped")))
        # 실사일 미추출(부분 결손) — 그 항목은 findings raw_signals 가 생성되지 않는다.
        stats.whopir_dateless = int((who_health.get("whopir_dates") or {}).get("dateless") or 0)
        if who_err:
            stats.who_error = True
            stats.who_error_msg = who_err
            log("WARN", f"WHO 오류: {who_err}")
    else:
        log("INFO", "ENABLE_WHO=false — WHO 수집 건너뜀")

    # ── P1: Health Canada (ENABLE_HC=true 또는 --sources hc) ─────────────────
    hc_items: list[IntakeItem] = []
    if enable_hc:
        log("INFO", "=== Health Canada 수집 시작 ===")
        try:
            import collect_hc as hc_module
            # recall/advisory 이므로 지연공개 대비 enforcement 윈도우 사용
            hc_items, hc_err = hc_module.collect_hc(enf_start, end)
            stats.hc_unknown_orgs = dict(hc_module.LAST_HEALTH.get("unknown_orgs") or {})
        except Exception as e:  # noqa: BLE001
            hc_items, hc_err = [], str(e)
        stats.hc_fetched = len(hc_items)
        if hc_err:
            stats.hc_error = True
            stats.hc_error_msg = hc_err
            log("WARN", f"HC 오류: {hc_err}")
    else:
        log("INFO", "ENABLE_HC=false — Health Canada 수집 건너뜀")

    # ── WHY-1 #3: FDA 483 (ENABLE_FDA_483=true 또는 --sources fda483) ─────────
    fda483_items: list[IntakeItem] = []
    if enable_fda483:
        log("INFO", "=== FDA 483 수집 시작 ===")
        try:
            import collect_fda_483 as fda483_module
            # 483 은 publish date 지연공개형 → enforcement 윈도우(MFDS_ENFORCEMENT_WINDOW_DAYS) 사용
            fda483_items, fda483_err = fda483_module.collect_fda_483(
                enf_start, end, skip_document_ids=fda483_known_ids)
            fda483_health = getattr(fda483_module, "LAST_HEALTH", {}) or {}
        except Exception as e:  # noqa: BLE001
            fda483_items, fda483_err = [], str(e)
            fda483_health = {}
        stats.fda483_fetched = len(fda483_items)
        # P1: 483 excerpt 실패/cap·전수 경로 degrade 는 graceful — warning 표면화용 집계.
        fda483_excerpt_health = fda483_health.get("fda483_excerpt") or {}
        _record_cap(stats, "FDA 483 PDF", fda483_excerpt_health, (enf_start, end))
        stats.fda483_excerpt_attempted = int(fda483_excerpt_health.get("attempted") or 0)
        stats.fda483_excerpt_failed = int(fda483_excerpt_health.get("failed") or 0)
        stats.fda483_excerpt_capped = int(bool(fda483_excerpt_health.get("capped")))
        stats.fda483_source_degraded = int(bool(fda483_health.get("source_degraded")))
        stats.fda483_backbone = str(fda483_health.get("backbone") or "datatables")
        fda483_obs_health = fda483_health.get("fda_483_observations") or {}
        stats.fda483_observations_enabled = bool(fda483_obs_health.get("enabled"))
        stats.fda483_observations_attempted = int(fda483_obs_health.get("attempted") or 0)
        stats.fda483_observations_extracted = int(fda483_obs_health.get("extracted") or 0)
        stats.fda483_observations_failed = int(fda483_obs_health.get("failed") or 0)
        stats.fda483_observations_warnings = list(fda483_obs_health.get("warnings") or [])
        # [OCR 관측 2026-07-30] LAST_HEALTH["fda_483_ocr"] 는 PR #458 부터 계산돼 있었지만
        # 여기서 **아무도 읽지 않아** 경보 경로에 오르지 못했다 — 엔진 부재도, 매 실행
        # 예산 소진도 로그 한 줄로 끝났다. 두 신호를 stats 로 끌어올려 grm_health 가 본다.
        fda483_ocr_health = fda483_health.get("fda_483_ocr") or {}
        _record_cap(stats, "FDA 483 OCR", fda483_ocr_health)
        stats.fda483_ocr_engine_unavailable = int(
            fda483_ocr_health.get("engine_unavailable") or 0)
        stats.fda483_ocr_engine_reason = str(fda483_ocr_health.get("engine_reason") or "")
        stats.fda483_ocr_budget_skipped = int(fda483_ocr_health.get("budget_skipped") or 0)
        stats.fda483_ocr_pages_used = int(fda483_ocr_health.get("pages_used") or 0)
        stats.fda483_ocr_exhausted = int(bool(fda483_ocr_health.get("exhausted")))
        if fda483_err:
            stats.fda483_error = True
            stats.fda483_error_msg = fda483_err
            log("WARN", f"FDA 483 오류: {fda483_err}")
    else:
        log("INFO", "ENABLE_FDA_483=false — FDA 483 수집 건너뜀")

    # ── [전문지 브리핑 소스확장 2026-07-13] ISPE iSpeak RSS (ENABLE_ISPE=true 또는
    # --sources ispe) — opt-in Expert Secondary. keep_item 관련성 필터로 협회 홍보성
    # 항목(Board 후보·Member Spotlight 등)을 차단한다(정밀도 우선). ────────────────
    ispe_items: list[IntakeItem] = []
    if enable_ispe:
        log("INFO", "=== ISPE 수집 시작 ===")
        # ISPE iSpeak 는 GMP 관련 글이 월 몇 편뿐인 성긴 블로그 → 기본 7일 창에서는
        # keep_item 통과분이 대부분 창 밖으로 빠져 만성 0 (실측 재현: 7일→0·14일→2·30일→5).
        # HC·FDA483 과 동일하게 enforcement 윈도우(기본 30일)를 사용한다. 재수집은 dedup 처리.
        ispe_items, ispe_err = collect_ispe_rss(enf_start, end)
        stats.ispe_fetched = len(ispe_items)
        if ispe_err:
            stats.ispe_error = True
            stats.ispe_error_msg = ispe_err
            log("WARN", f"ISPE 오류: {ispe_err}")
    else:
        log("INFO", "ENABLE_ISPE=false — ISPE 수집 건너뜀")

    # ── [EU GMP NCR 2026-07-23] EudraGMDP GMP 비준수 보고서 (ENABLE_EU_GMP_NCR=true 또는
    # --sources eu_gmp_ncr) — opt-in Official Page. EU/EEA 업체별 GMP 부적합을 FDA WL/483 과
    # 동일하게 News 카드 + Findings 로 편입. 발행일 지연공개형 + 성긴 소스(4년 61건)라 HC·
    # FDA483·ISPE 와 동일하게 enforcement 윈도우(기본 30일). 재수집은 dedup(doc_ref) 처리. ──
    eu_gmp_ncr_items: list[IntakeItem] = []
    if enable_eu_gmp_ncr:
        log("INFO", "=== EU GMP NCR 수집 시작 ===")
        from collect_eu_gmp_ncr import collect_eu_gmp_ncr
        eu_gmp_ncr_items, eu_gmp_ncr_err = collect_eu_gmp_ncr(
            enf_start, end, known_refs=eu_ncr_known_refs)
        stats.eu_gmp_ncr_fetched = len(eu_gmp_ncr_items)
        if eu_gmp_ncr_err:
            stats.eu_gmp_ncr_error = True
            stats.eu_gmp_ncr_error_msg = eu_gmp_ncr_err
            log("WARN", f"EU GMP NCR 오류: {eu_gmp_ncr_err}")
    else:
        log("INFO", "ENABLE_EU_GMP_NCR=false — EU GMP NCR 수집 건너뜀")

    # ── [MHRA GMP NCR 2026-07-23] MHRA GMDP 비준수 성명서 (ENABLE_MHRA_GMP_NCR=true 또는
    # --sources mhra_gmp_ncr) — opt-in Official Page. EU NCR 의 영국판. 영국 MHRA 업체별 GMP
    # 부적합을 FDA WL/483·EU NCR 과 동일하게 News 카드 + Findings 로 편입. 발행일 지연공개형 +
    # 성긴 소스(7년 6건)라 enforcement 윈도우(기본 30일). 재수집은 dedup(report_no) 처리. ──
    mhra_gmp_ncr_items: list[IntakeItem] = []
    if enable_mhra_gmp_ncr:
        log("INFO", "=== MHRA GMP NCR 수집 시작 ===")
        from collect_mhra_gmp_ncr import collect_mhra_gmp_ncr
        mhra_gmp_ncr_items, mhra_gmp_ncr_err = collect_mhra_gmp_ncr(enf_start, end)
        stats.mhra_gmp_ncr_fetched = len(mhra_gmp_ncr_items)
        if mhra_gmp_ncr_err:
            stats.mhra_gmp_ncr_error = True
            stats.mhra_gmp_ncr_error_msg = mhra_gmp_ncr_err
            log("WARN", f"MHRA GMP NCR 오류: {mhra_gmp_ncr_err}")
    else:
        log("INFO", "ENABLE_MHRA_GMP_NCR=false — MHRA GMP NCR 수집 건너뜀")

    total_fetched = (stats.fr_fetched + stats.recall_fetched + stats.ema_fetched
                     + stats.mhra_fetched + stats.mhra_alert_fetched + stats.pics_fetched
                     + stats.eca_fetched + stats.wl_fetched
                     + stats.mfds_fetched + stats.mfds_law_fetched
                     + stats.mfds_recall_fetched
                     + stats.mfds_admin_fetched + stats.mfds_gmp_cert_fetched
                     + stats.mfds_safety_letter_fetched
                     + stats.mfds_gmp_inspection_fetched
                     + stats.ich_fetched
                     + stats.who_fetched
                     + stats.hc_fetched
                     + stats.fda483_fetched
                     + stats.ispe_fetched
                     + stats.eu_gmp_ncr_fetched
                     + stats.mhra_gmp_ncr_fetched)
    log("INFO", (
        f"수집 완료: FR={stats.fr_fetched} · Recall={stats.recall_fetched} · "
        f"EMA={stats.ema_fetched} · MHRA={stats.mhra_fetched} · "
        f"MHRA-Alert={stats.mhra_alert_fetched} · "
        f"PICS={stats.pics_fetched} · ECA={stats.eca_fetched} · "
        f"WL={stats.wl_fetched} · MFDS={stats.mfds_fetched} · "
        f"MFDS-Law={stats.mfds_law_fetched} · "
        f"MFDS-Recall={stats.mfds_recall_fetched} · "
        f"MFDS-Admin={stats.mfds_admin_fetched} · "
        f"MFDS-GMPCert={stats.mfds_gmp_cert_fetched} · "
        f"MFDS-SafetyLetter={stats.mfds_safety_letter_fetched} · "
        f"MFDS-GMPInspection={stats.mfds_gmp_inspection_fetched} · "
        f"ICH={stats.ich_fetched} · WHO={stats.who_fetched} · "
        f"HC={stats.hc_fetched} · FDA483={stats.fda483_fetched} · "
        f"ISPE={stats.ispe_fetched} · EU-NCR={stats.eu_gmp_ncr_fetched} · "
        f"MHRA-NCR={stats.mhra_gmp_ncr_fetched} · "
        f"합계={total_fetched}건"
    ))
    # ★배선 주의(PR#201/#233 교훈) — 반환 tuple 끝에 추가한 신규 소스 항목은
    # main() 언패킹(~하단)에도 동일 위치로 반드시 반영할 것(누락 시 매 실행 NameError).
    return (stats, fr_items, recall_items, ema_items, mhra_items, mhra_alert_items, pics_items, eca_items, wl_items, mfds_items, mfds_law_items, mfds_recall_items, mfds_admin_items, mfds_gmp_cert_items, mfds_safety_letter_items, mfds_gmp_inspection_items, ich_items, who_items, hc_items, fda483_items, ispe_items, eu_gmp_ncr_items, mhra_gmp_ncr_items)


def _write_step_summary(cfg: RunConfig, args: argparse.Namespace,
                        stats: CollectionStats, health: HealthCheckResult,
                        run_date: date, start: date, end: date,
                        handoff_emitted: bool, handoff_failed: bool,
                        handoff_row_count: int, handoff_url: str,
                        handoff_error_msg: str) -> None:
    """[배치6 Phase4] GITHUB_STEP_SUMMARY 출력(문구·행순서 불변). enable_* alias 는 cfg
    에서 재바인딩(바디 무수정)."""
    enable_mfds = cfg.enable_mfds
    enable_mfds_recall = cfg.enable_mfds_recall
    enable_mfds_admin = cfg.enable_mfds_admin
    enable_mfds_gmp_inspection = cfg.enable_mfds_gmp_inspection
    enable_ich = cfg.enable_ich
    enable_who = cfg.enable_who
    enable_hc = cfg.enable_hc
    enable_fda483 = cfg.enable_fda483
    enable_ispe = cfg.enable_ispe
    enable_eu_gmp_ncr = cfg.enable_eu_gmp_ncr
    enable_mhra_gmp_ncr = cfg.enable_mhra_gmp_ncr
    enable_search = cfg.enable_search
    health_json_path = cfg.health_json_path
    # GitHub Actions 가 읽을 수 있는 GITHUB_STEP_SUMMARY 출력
    summary_path = cfg.step_summary_path
    if summary_path:
        try:
            with open(summary_path, "a", encoding="utf-8") as f:
                f.write("## GRM Intake Collection Summary\n\n")
                f.write(f"- Run date (KST): `{run_date.isoformat()}`\n")
                f.write(f"- Window: `{start.isoformat()}` ~ `{end.isoformat()}`\n")
                def _src_line(label: str, fetched: int, inserted: int,
                              skipped: int, failed: int, error: bool,
                              err_msg: str, truncated: bool = False) -> str:
                    prefix = "⚠️ " if (error or failed > 0 or truncated) else ""
                    trunc  = " · ⚠️ TRUNCATED" if truncated else ""
                    return (f"- {prefix}{label}: fetched {fetched} · "
                            f"inserted {inserted} · skip-dup {skipped} · "
                            f"failed {failed} · error `{err_msg or 'none'}`{trunc}\n")

                f.write(_src_line("Federal Register", stats.fr_fetched, stats.fr_inserted,
                                  stats.fr_skipped_dup, stats.fr_insert_failed,
                                  stats.fr_error, stats.fr_error_msg, stats.fr_truncated))
                f.write(_src_line("OpenFDA Recall", stats.recall_fetched, stats.recall_inserted,
                                  stats.recall_skipped_dup, stats.recall_insert_failed,
                                  stats.recall_error, stats.recall_error_msg, stats.recall_truncated))
                f.write(_src_line("EMA RSS", stats.ema_fetched, stats.ema_inserted,
                                  stats.ema_skipped_dup, stats.ema_insert_failed,
                                  stats.ema_error, stats.ema_error_msg))
                f.write(_src_line("MHRA RSS", stats.mhra_fetched, stats.mhra_inserted,
                                  stats.mhra_skipped_dup, stats.mhra_insert_failed,
                                  stats.mhra_error, stats.mhra_error_msg))
                f.write(_src_line("MHRA Drug/Device Alerts", stats.mhra_alert_fetched,
                                  stats.mhra_alert_inserted, stats.mhra_alert_skipped_dup,
                                  stats.mhra_alert_insert_failed,
                                  stats.mhra_alert_error, stats.mhra_alert_error_msg))
                f.write(_src_line("PIC/S RSS", stats.pics_fetched, stats.pics_inserted,
                                  stats.pics_skipped_dup, stats.pics_insert_failed,
                                  stats.pics_error, stats.pics_error_msg))
                f.write(_src_line("ECA Academy RSS", stats.eca_fetched, stats.eca_inserted,
                                  stats.eca_skipped_dup, stats.eca_insert_failed,
                                  stats.eca_error, stats.eca_error_msg))
                f.write(_src_line("FDA Warning Letters", stats.wl_fetched, stats.wl_inserted,
                                  stats.wl_skipped_dup, stats.wl_insert_failed,
                                  stats.wl_error, stats.wl_error_msg))
                if enable_mfds:
                    f.write(_src_line("MFDS", stats.mfds_fetched, stats.mfds_inserted,
                                      stats.mfds_skipped_dup, stats.mfds_insert_failed,
                                      stats.mfds_error, stats.mfds_error_msg))
                if enable_mfds_recall:
                    f.write(_src_line("MFDS Recall", stats.mfds_recall_fetched,
                                      stats.mfds_recall_inserted,
                                      stats.mfds_recall_skipped_dup,
                                      stats.mfds_recall_insert_failed,
                                      stats.mfds_recall_error,
                                      stats.mfds_recall_error_msg))
                if enable_mfds_admin:
                    f.write(_src_line("MFDS Admin", stats.mfds_admin_fetched,
                                      stats.mfds_admin_inserted,
                                      stats.mfds_admin_skipped_dup,
                                      stats.mfds_admin_insert_failed,
                                      stats.mfds_admin_error,
                                      stats.mfds_admin_error_msg))
                if enable_mfds_gmp_inspection:
                    f.write(_src_line("MFDS GMP Inspection",
                                      stats.mfds_gmp_inspection_fetched,
                                      stats.mfds_gmp_inspection_inserted,
                                      stats.mfds_gmp_inspection_skipped_dup,
                                      stats.mfds_gmp_inspection_insert_failed,
                                      stats.mfds_gmp_inspection_error,
                                      stats.mfds_gmp_inspection_error_msg))
                if enable_ich:
                    f.write(_src_line("ICH", stats.ich_fetched, stats.ich_inserted,
                                      stats.ich_skipped_dup, stats.ich_insert_failed,
                                      stats.ich_error, stats.ich_error_msg))
                if enable_who:
                    f.write(_src_line("WHO", stats.who_fetched, stats.who_inserted,
                                      stats.who_skipped_dup, stats.who_insert_failed,
                                      stats.who_error, stats.who_error_msg))
                if enable_hc:
                    f.write(_src_line("Health Canada", stats.hc_fetched, stats.hc_inserted,
                                      stats.hc_skipped_dup, stats.hc_insert_failed,
                                      stats.hc_error, stats.hc_error_msg))
                if enable_fda483:
                    f.write(_src_line("FDA 483", stats.fda483_fetched, stats.fda483_inserted,
                                      stats.fda483_skipped_dup, stats.fda483_insert_failed,
                                      stats.fda483_error, stats.fda483_error_msg))
                if enable_ispe:
                    f.write(_src_line("ISPE iSpeak RSS", stats.ispe_fetched, stats.ispe_inserted,
                                      stats.ispe_skipped_dup, stats.ispe_insert_failed,
                                      stats.ispe_error, stats.ispe_error_msg))
                if enable_eu_gmp_ncr:
                    f.write(_src_line("EU GMP NCR (EudraGMDP)", stats.eu_gmp_ncr_fetched,
                                      stats.eu_gmp_ncr_inserted, stats.eu_gmp_ncr_skipped_dup,
                                      stats.eu_gmp_ncr_insert_failed,
                                      stats.eu_gmp_ncr_error, stats.eu_gmp_ncr_error_msg))
                if enable_mhra_gmp_ncr:
                    f.write(_src_line("MHRA GMP NCR", stats.mhra_gmp_ncr_fetched,
                                      stats.mhra_gmp_ncr_inserted, stats.mhra_gmp_ncr_skipped_dup,
                                      stats.mhra_gmp_ncr_insert_failed,
                                      stats.mhra_gmp_ncr_error, stats.mhra_gmp_ncr_error_msg))
                if enable_search:
                    f.write(_src_line("Brave Search", stats.search_fetched, stats.search_inserted,
                                      stats.search_skipped_dup, stats.search_insert_failed,
                                      stats.search_error, stats.search_error_msg))
                if args.emit_routine_handoff:
                    if handoff_emitted:
                        f.write(f"- Routine handoff: `{handoff_row_count}` New rows · "
                                f"{handoff_url or 'url unavailable'}\n")
                    elif handoff_failed:
                        f.write(f"- ⚠️ Routine handoff: failed/skipped · "
                                f"`{handoff_error_msg[:160]}`\n")
                    else:
                        f.write("- Routine handoff: not emitted (dry-run)\n")
                _xl_sum = stats.exclusion_ledger or {}
                if _xl_sum.get("enabled"):
                    _warn = "⚠️ " if (_xl_sum.get("load_failed") or _xl_sum.get("flush_failed")
                                      or _xl_sum.get("release_failed")) else ""
                    _per = " · ".join(f"{s} excluded {v['excluded']} (skip {v['skipped_known']})"
                                      for s, v in sorted(_xl_sum.get("by_source", {}).items())) or "none"
                    f.write(f"- {_warn}Exclusion ledger: {_per} · saved {_xl_sum['flushed']} "
                            f"(failed {_xl_sum['flush_failed']}) · released {_xl_sum['released']} · "
                            f"read-failed `{_xl_sum['load_failed']}`\n")
                f.write(f"- Dry run: `{args.dry_run}`\n")
                # [tier 관측 2026-08-03] Actions 화면에도 남긴다 — 로그 깊숙이 있으면 안 본다.
                # 근접미스는 "한 글자 차이로 놓쳤을 수 있는 것" 목록이라 사람이 훑어야 값이 있다.
                _tier_lines = TIER_OBSERVER.summary_lines()
                if _tier_lines:
                    f.write("\n### Signal Tier 판정 계기\n\n")
                    f.write(f"- {_tier_lines[0]}\n")
                    if TIER_OBSERVER.near_miss_samples:
                        f.write("\n<details><summary>근접미스(엄격 매칭 실패·완화 매칭 성공) — "
                                "어휘/패턴 공백 후보</summary>\n\n")
                        for _src, _label, _title in TIER_OBSERVER.near_miss_samples:
                            f.write(f"- `{_src}` · **{_label}** · {_title}\n")
                        f.write("\n</details>\n")
                if stats.has_insert_failures() and (stats.store_summary or {}).get("notion") == "off":
                    f.write(f"\n> ⚠️ **정본 저장 실패 {stats.total_insert_failures()}건** — "
                            f"오늘 handoff 에 없는 문서입니다. 다음 수집에 다시 들어옵니다 "
                            f"(Actions 로그의 '정본 저장 실패' 줄에서 doc ID 확인).\n")
                elif stats.has_insert_failures():
                    total_fail = stats.total_insert_failures()
                    f.write(f"\n> ⚠️ **Notion 삽입 실패 {total_fail}건** — "
                            f"해당 항목은 이번 주 다이제스트에서 누락될 수 있습니다. "
                            f"Actions 로그에서 doc ID 확인 후 필요 시 수동 재실행.\n")
                if stats.has_source_errors():
                    f.write("\n> ❌ **수집기 오류 발생** — "
                            "Actions 로그에서 source별 error 메시지를 확인하세요.\n")
                    if stats.search_error:
                        f.write(f"> Brave Search error: `{stats.search_error_msg[:120] or 'none'}` "
                                f"— BRAVE_API_KEY 및 ENABLE_SEARCH 설정 확인.\n")
                    if stats.mfds_error:
                        f.write(f"> MFDS error: `{stats.mfds_error_msg[:120] or 'none'}` "
                                f"— ENABLE_MFDS 및 DATA_GO_KR_KEY 설정 확인.\n")
                    if stats.mfds_recall_error:
                        f.write(f"> MFDS Recall error: `{stats.mfds_recall_error_msg[:120] or 'none'}` "
                                f"— ENABLE_MFDS_RECALL 및 DATA_GO_KR_SERVICE_KEY 설정 확인.\n")
                    if stats.mfds_admin_error:
                        f.write(f"> MFDS Admin error: `{stats.mfds_admin_error_msg[:120] or 'none'}` "
                                f"— ENABLE_MFDS_ADMIN 및 DATA_GO_KR_SERVICE_KEY 설정 확인.\n")
                    if stats.mfds_gmp_inspection_error:
                        f.write(f"> MFDS GMP Inspection error: "
                                f"`{stats.mfds_gmp_inspection_error_msg[:120] or 'none'}` "
                                f"— ENABLE_MFDS_GMP_INSPECTION 및 nedrug HTML 구조 확인.\n")
                _write_health_summary(f, health, health_json_path)
        except OSError as e:
            log("WARN", f"STEP_SUMMARY 쓰기 실패: {e}")


def main() -> int:
    # 좁은 콘솔 인코딩(Windows cp949 등)에서 출력이 죽지 않게 한다 — cp949 는 한글은
    # 찍어도 em-dash/불릿 같은 글자를 못 찍어 UnicodeEncodeError 로 죽는다. ubuntu CI 는
    # UTF-8 이라 이 결함이 초록으로 숨는다. brief_lint.py 등과 동형.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="GRM API Intake Collector v15.1")
    parser.add_argument("--dry-run", action="store_true",
                        help="Notion 호출 없이 stdout 만 출력")
    parser.add_argument("--window-days", type=int, default=7,
                        choices=range(1, 91), metavar="N(1-90)",
                        help="수집 윈도우 일수 1~90 (default 7)")
    parser.add_argument("--sources", nargs="+", choices=_SOURCE_CHOICES,
                        default=None,
                        help="수집할 소스 선택 (기본: all). 예: --sources fr recall ema. "
                             "none은 feature-flag collector만 단독 실행")
    parser.add_argument("--emit-routine-handoff", action="store_true",
                        help="수집 후 Status=New row만 담은 Routine handoff 페이지를 Notion에 생성/갱신")
    parser.add_argument("--handoff-window-days", type=int, default=None,
                        choices=range(1, 91), metavar="N(1-90)",
                        help="Routine handoff 조회 윈도우. 기본 GRM_HANDOFF_WINDOW_DAYS"
                             "(미설정 시 30일 — 발행 cadence 초과로 미소비 New 누락 방지, B1)")
    parser.add_argument("--handoff-doc-ids", nargs="+", default=None,
                        help="검증/재처리용: 지정한 Document ID만 Routine handoff에 포함")
    args = parser.parse_args()

    # ── [배치6 Phase1] env·CLI 를 1회 파싱해 RunConfig 로 고정. 아래 로컬은 config 참조
    #    별칭(하위 main 본문 무수정) — Phase4 에서 하위 함수로 config 를 전달하며 정리한다. ──
    cfg = RunConfig.from_env(args)
    requested_sources = cfg.requested_sources

    active = set(cfg.active)

    openfda_key = cfg.openfda_key
    data_go_kr_key = cfg.data_go_kr_key
    data_go_kr_service_key = cfg.data_go_kr_service_key
    law_go_kr_oc = cfg.law_go_kr_oc
    enable_search = cfg.enable_search
    enable_mfds = cfg.enable_mfds
    enable_mfds_law = cfg.enable_mfds_law
    enable_mfds_recall = cfg.enable_mfds_recall
    enable_mfds_admin = cfg.enable_mfds_admin
    enable_mfds_gmp_cert = cfg.enable_mfds_gmp_cert
    enable_mfds_safety_letter = cfg.enable_mfds_safety_letter
    enable_mfds_gmp_inspection = cfg.enable_mfds_gmp_inspection
    enable_ich = cfg.enable_ich
    enable_who = cfg.enable_who
    enable_hc = cfg.enable_hc
    enable_fda483 = cfg.enable_fda483
    enable_fda483_observations = cfg.enable_fda483_observations
    enable_ispe = cfg.enable_ispe
    enable_eu_gmp_ncr = cfg.enable_eu_gmp_ncr
    enable_mhra_gmp_ncr = cfg.enable_mhra_gmp_ncr
    enable_moleg_api = cfg.enable_moleg_api
    enable_scrape = cfg.enable_scrape
    event_name = cfg.event_name
    health_json_path = cfg.health_json_path
    if enable_scrape:
        log("WARN", "ENABLE_SCRAPE=true 이지만 Web Scrape 수집기는 아직 미구현 — 건너뜀")

    if not args.dry_run and not (cfg.findings_supabase_append_requested and cfg.findings_supabase_url
                                 and os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()):
        log("ERROR", "수집하려면 Supabase 저장이 켜져 있어야 한다 — "
                     "ENABLE_FINDINGS_SUPABASE_APPEND=true · SUPABASE_URL · SUPABASE_SERVICE_ROLE_KEY 필요")
        return 2

    # Keep the health payload flags for retired intake preflights.
    modality_requested = cfg.modality_requested
    modality_preflight_disabled = modality_effective = False
    modality_preflight_skipped = modality_requested
    handoff_idem_requested = cfg.handoff_idem_requested
    handoff_idem_preflight_disabled = handoff_idem_effective = False
    handoff_idem_preflight_skipped = handoff_idem_requested

    now_k = now_kst()
    run_date = kst_run_date(now_k)
    start, end = date_window(run_date, args.window_days)
    log("INFO", f"실행일(KST)={run_date}  window={start}~{end}  dry_run={args.dry_run}")

    # ── [KR egress 프록시 preflight 2026-09-14] 설정 여부가 아니라 **도달 여부** ─────
    # `MFDS_HTTP_PROXY_CONFIGURED` 는 값이 있느냐만 말한다. 2026-09-08~14 프록시 1대가 죽었을
    # 때 이슈 #956 은 "MFDS 5종 실패"로만 보였고 원인이 프록시인지 원 서버인지 구분이 안 됐다.
    # TCP 연결 1회로 도달 여부를 재고, health 가 `kr-egress-proxy-unreachable` 경고로 표면화
    # 한다. 판정만 하고 수집은 계속한다(`kr_egress_get` 이 홉 실패 시 직결로 1회 폴백).
    kr_proxy_status, kr_proxy_detail = probe_kr_egress_proxy()
    if kr_proxy_status == KR_EGRESS_PROXY_UNREACHABLE:
        log("WARN", f"KR egress 프록시 도달 불가 — {kr_proxy_detail} "
                    "(MFDS 계열은 직결 폴백에 기댄다 · 프록시 복구는 사람 작업)")
        # 첫 요청부터 30초 타임아웃을 아낀다 — 회로를 미리 연다(쿨다운 뒤 자동 재시도).
        if kr_relay_config() is None:     # 중계가 켜져 있으면 probe 가 중계 회로를 연다
            kr_proxy_circuit_trip("preflight 도달 불가")
    elif kr_proxy_status == KR_EGRESS_PROXY_REACHABLE:
        log("INFO", f"KR egress 프록시 도달 확인 — {kr_proxy_detail}")

    # ── P0 개선: 지연공개 대응 윈도우(enforcement window) ─────────────────────
    # 사건일(회수명령일·최종처분일·report_date 등) 기준으로 윈도우를 거르는 소스는
    # 원천이 과거 일자 항목을 뒤늦게 일괄 공개하는 경우가 많아, 기본 7일 윈도우 밖으로
    # 빠지면 매일 돌려도 (날짜가 과거라) 영구 누락된다.
    # → MFDS 회수·행정처분(data.go.kr), HC, FDA 483, ISPE, EU/MHRA GMP NCR, openFDA
    #    Recall 은 이 넓은 윈도우로 수집해 backfill하고, 중복은 dedup_window_days가
    #    막는다. handoff는 Run Date(수집일) 기준 필터이므로, 넓은 윈도우로 오늘 새로
    #    잡힌 과거 일자 항목도 Run Date=오늘이 되어 Routine까지 정상 전달된다.
    mfds_enforcement_window_days = cfg.mfds_enforcement_window_days
    enf_start = run_date - timedelta(days=mfds_enforcement_window_days)
    log("INFO", f"MFDS enforcement window={enf_start}~{end} "
                f"({mfds_enforcement_window_days}일, 회수·행정처분 지연공개 대응)")

    _configure_exclusion_ledger(args.dry_run, active, cfg, run_date)

    (stats, fr_items, recall_items, ema_items, mhra_items, mhra_alert_items,
     pics_items, eca_items,
     wl_items, mfds_items, mfds_law_items, mfds_recall_items, mfds_admin_items,
     mfds_gmp_cert_items, mfds_safety_letter_items, mfds_gmp_inspection_items,
     ich_items, who_items, hc_items, fda483_items, ispe_items,
     eu_gmp_ncr_items, mhra_gmp_ncr_items) = _run_collection(
        cfg, active, run_date, start, end, enf_start,
        fda483_known_ids=_fda483_known_document_ids(
            run_date, enf_start, end,
            enabled=_fda483_prefetch_enabled(cfg, args.dry_run),
            db=_fda483_prefetch_db(cfg, args.dry_run)),
        eu_ncr_known_refs=_eu_ncr_known_refs(_fda483_prefetch_db(cfg, args.dry_run)))

    existing: set[str] = set()
    existing_url_keys: set[str] = set()
    collected_at = now_k
    findings_sqlite_path = None
    findings_sqlite_include_findings = False
    if cfg.findings_sqlite_append_requested:
        if args.dry_run:
            log("INFO", "ENABLE_FINDINGS_SQLITE_APPEND=true 이지만 dry-run 이므로 SQLite append 생략")
        else:
            findings_sqlite_path = cfg.findings_sqlite_path
            findings_sqlite_include_findings = cfg.findings_sqlite_findings_append_requested
            mode = "raw_signals+findings" if findings_sqlite_include_findings else "raw_signals"
            log("INFO", f"FIND-1 {mode} SQLite append 활성화 path={findings_sqlite_path}")
    elif cfg.findings_sqlite_findings_append_requested:
        log("WARN", "ENABLE_FINDINGS_SQLITE_FINDINGS_APPEND=true 이지만 "
                    "ENABLE_FINDINGS_SQLITE_APPEND=false 이므로 SQLite append 비활성")

    findings_supabase = None
    findings_supabase_include_findings = False
    if cfg.findings_supabase_append_requested:
        if args.dry_run:
            log("INFO", "ENABLE_FINDINGS_SUPABASE_APPEND=true 이지만 dry-run 이므로 Supabase append 생략")
        else:
            supabase_service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
            if not cfg.findings_supabase_url or not supabase_service_key:
                log("WARN", "ENABLE_FINDINGS_SUPABASE_APPEND=true 이지만 SUPABASE_URL 또는 "
                            "SUPABASE_SERVICE_ROLE_KEY 미설정 — Supabase append 비활성")
            else:
                findings_supabase = (cfg.findings_supabase_url, supabase_service_key)
                findings_supabase_include_findings = cfg.findings_supabase_findings_append_requested
                mode = "raw_signals+findings" if findings_supabase_include_findings else "raw_signals"
                log("INFO", f"FIND-1 {mode} Supabase append 활성화 url={cfg.findings_supabase_url}")
    elif cfg.findings_supabase_findings_append_requested:
        log("WARN", "ENABLE_FINDINGS_SUPABASE_FINDINGS_APPEND=true 이지만 "
                    "ENABLE_FINDINGS_SUPABASE_APPEND=false 이므로 Supabase append 비활성")

    store_counters = _new_store_counters()
    stats.store_summary = store_counters
    _all_collected: list[IntakeItem] = [
        it for group in (
            fr_items, recall_items, ema_items, mhra_items, mhra_alert_items, pics_items,
            eca_items, wl_items, mfds_items, mfds_law_items, mfds_recall_items,
            mfds_admin_items, mfds_gmp_cert_items, mfds_safety_letter_items,
            mfds_gmp_inspection_items, ich_items, who_items, hc_items, fda483_items,
            ispe_items, eu_gmp_ncr_items, mhra_gmp_ncr_items)
        for it in group]

    queue_db_dedup = False
    queue_only_keys: set[str] = set()
    if findings_supabase and not args.dry_run:
        try:
            _qstore = grm_queue.QueueStore(findings_supabase[0], findings_supabase[1])
            _classes = grm_queue.lookup_dedup(
                _qstore, [(it.source, it.document_id) for it in _all_collected], now_k)
        except Exception as e:  # noqa: BLE001 — 판정 준비가 수집을 죽이면 안 된다(노션 기준으로 간다)
            log("WARN", f"DB 기준 중복 판정 준비 실패 — 노션 기준으로 진행: {type(e).__name__}")
            _qstore, _classes = None, None
        if _classes is None:
            store_counters["dedup_shadow"] = {"error": "정본·대기열 조회 실패"}
        else:
            store_counters["dedup_shadow"] = dict(
                grm_queue.dedup_shadow_summary(_classes, set()), same=None,
                note="노션 끔 — 비교 없음")
            _url_keys = _qstore.source_url_keys(sorted(_CANONICAL_URL_DEDUP_SOURCES))
            if _url_keys is None:
                log("WARN", "DB 기준 URL 2차 중복 키 조회 실패 — 오늘은 노션 기준으로 판정")
            else:
                existing = {k for k, c in _classes.items()
                            if c in (grm_queue.DEDUP_HAVE, grm_queue.DEDUP_OLD)}
                existing_url_keys = _url_keys
                queue_only_keys = {k for k, c in _classes.items() if c == grm_queue.DEDUP_HEAL}
                queue_db_dedup = True
                store_counters["dedup_mode"] = "supabase"
                log("INFO", "중복 판정 DB 기준: "
                            + " · ".join(f"{k} {v}" for k, v in store_counters["dedup_shadow"]["db"].items()))
    if not args.dry_run and not queue_db_dedup:
        log("ERROR", "정본·대기열 중복 조회 실패 — 적재 단계 중단")
        store_counters["notion"] = "off"
        _write_health_json(health_json_path, _dedupe_abort_health_payload(
            error=RuntimeError("raw_signals·intake_queue 조회 실패"), stats=stats, run_date=run_date,
            start=start, end=end, event_name=event_name, dry_run=args.dry_run,
            requested_sources=list(requested_sources), active=active))
        return 1

    # 4) 삽입 (반환: inserted, skipped, failed)
    # [배치6 Phase2] 소스별 insert_items + stats 대입 19블록을 INTAKE_SOURCE_SPECS 레지스트리로
    # 구동한다(setattr). search 는 수집+삽입이 결합된 별도 블록(아래)이라 여기서 건너뛴다.
    # [WHOPIR 보강 시점 2026-07-27] WHO 실사보고서 PDF 는 **중복 제거 뒤 신규 항목에만** 받는다.
    # 종전엔 수집 루프 안에서 목록 순서대로 받았는데, WHO 목록은 최신순이 아니라 알파벳순이라
    # fetch 예산(40)을 매일 같은 앞쪽 40건이 다 써버렸다 — 새로 올라온 뒤쪽 보고서는 카드는
    # 나오되 상세가 영영 비었다. 여기(existing 확정 후)로 옮기면 목록 순서와 무관하게 신규
    # 전수가 보강되고, 매일 같은 PDF 를 다시 받던 낭비도 사라진다. 실패는 graceful(링크 카드).
    if enable_who and who_items:
        try:
            import collect_who as _who_enrich
            _new_who = [it for it in who_items
                        if f"{it.source}::{it.document_id}" not in existing]
            if _new_who:
                log("INFO", f"WHOPIR 보강 대상(신규): {len(_new_who)}건 / 수집 {len(who_items)}건")
            _h = _who_enrich.enrich_whopir_items(_new_who)
            _record_cap(stats, "WHOPIR 발췌", _h)
            stats.whopir_excerpt_attempted = int(_h.get("attempted") or 0)
            stats.whopir_excerpt_failed = int(_h.get("failed") or 0)
            stats.whopir_excerpt_capped = int(bool(_h.get("capped")))
        except Exception as e:  # noqa: BLE001
            log("WARN", f"WHOPIR 보강 실패(링크 카드로 유지): {e}")

    # [EMA 소식 2026-12-26] 미판정 소식도 같은 자리에서 새 글만 본문을 읽는다.
    if ema_items and not args.dry_run and env_flag("ENABLE_EMA_ARTICLE_EXCERPT"):
        try:
            stats.ema_news_body = enrich_new_ema_news(ema_items, existing | queue_only_keys)
        except Exception as e:  # noqa: BLE001
            stats.ema_news_body = {"reasons": {f"enrich-fail:{type(e).__name__}": 1}, "docs": []}
            log("WARN", f"EMA 소식 본문 채우기 실패(본문 없이 저장): {type(e).__name__}: {e}")

    # [식약처 본문 2026-12-24] 고시·안내서·법령도 같은 자리에서 새 문서만 첨부·본문 전문을 채운다.
    # 못 채운 문서는 까닭(mfds_attachment_status)을 달고 그대로 저장한다.
    _new_mfds = [it for it in (*mfds_items, *mfds_law_items)
                 if f"{it.source}::{it.document_id}" not in existing | queue_only_keys]
    if _new_mfds and not args.dry_run:
        try:
            import mfds_attachment
            _h = mfds_attachment.enrich_items(_new_mfds)
            stats.mfds_body_attempted = int(_h["attempted"])
            stats.mfds_body_gaps = dict(_h["reasons"])
            stats.mfds_body_gap_docs = list(_h["docs"])
        except Exception as e:  # noqa: BLE001
            log("WARN", f"식약처 본문 채우기 실패(목록 정보로 저장): {type(e).__name__}: {e}")
            stats.mfds_body_gaps = {f"enrich-fail:{type(e).__name__}": len(_new_mfds)}

    _insert_items_map = {
        "fr": fr_items, "recall": recall_items, "ema": ema_items,
        "mhra": mhra_items, "mhra_alert": mhra_alert_items,
        "pics": pics_items, "eca": eca_items, "wl": wl_items,
        "mfds": mfds_items, "mfds_law": mfds_law_items,
        "mfds_recall": mfds_recall_items, "mfds_admin": mfds_admin_items,
        "mfds_gmp_cert": mfds_gmp_cert_items,
        "mfds_safety_letter": mfds_safety_letter_items,
        "mfds_gmp_inspection": mfds_gmp_inspection_items,
        "ich": ich_items, "who": who_items, "hc": hc_items,
        "fda483": fda483_items,
        "ispe": ispe_items,
        "eu_gmp_ncr": eu_gmp_ncr_items,
        "mhra_gmp_ncr": mhra_gmp_ncr_items,
    }
    # Keep existing records for raw drift checks and version updates.
    heal_candidates: list[IntakeItem] | None = (
        [] if findings_supabase and env_flag("RAW_SIGNALS_HEAL", True) else None)
    handoff_db = bool(args.emit_routine_handoff and findings_supabase and not args.dry_run)
    queue_new_items: list[IntakeItem] | None = (
        [] if findings_supabase and not args.dry_run
        and (grm_queue.shadow_enabled() or queue_db_dedup or handoff_db) else None)
    for spec in INTAKE_SOURCE_SPECS:
        if spec.prefix == "search":
            continue  # search 는 아래 결합 블록에서 처리
        ins, sk, fail = insert_items(
            _insert_items_map[spec.prefix], collected_at, existing, args.dry_run,
            existing_url_keys=existing_url_keys,
            findings_sqlite_path=findings_sqlite_path,
            findings_sqlite_include_findings=findings_sqlite_include_findings,
            findings_supabase=findings_supabase,
            findings_supabase_include_findings=findings_supabase_include_findings,
            heal_candidates=heal_candidates,
            store_counters=store_counters,
            queue_new_items=queue_new_items,
            queue_on_store=queue_db_dedup, queue_only_keys=queue_only_keys)
        setattr(stats, f"{spec.prefix}_inserted", ins)
        setattr(stats, f"{spec.prefix}_skipped_dup", sk)
        setattr(stats, f"{spec.prefix}_insert_failed", fail)

    if findings_supabase and heal_candidates:
        try:
            heal_supabase_copies(
                findings_supabase[0], findings_supabase[1], heal_candidates, collected_at,
                include_findings=findings_supabase_include_findings,
                max_heal=_env_int("RAW_SIGNALS_HEAL_MAX", RAW_SIGNALS_HEAL_MAX_DEFAULT))
        except Exception as e:  # noqa: BLE001 — 사본 보충은 부가 장치
            log("WARN", f"Supabase 사본 보충 중 예외(무시): {type(e).__name__}")
        # [원문 갱신 규칙 R0 2026-11-12] 건너뛴 항목의 오늘 판을 정본과 비교해 **보고만** 한다
        # (health JSON store.drift). 쓰기 없음. 끄려면 RAW_DRIFT_MEASURE=false.
        if env_flag("RAW_DRIFT_MEASURE", True):
            try:
                import raw_drift
                store_counters["drift"] = raw_drift.measure_drift(
                    findings_supabase[0], findings_supabase[1], heal_candidates,
                    collected_at=collected_at,
                    max_items=_env_int("RAW_DRIFT_MAX", raw_drift._MAX_ITEMS_DEFAULT))
            except Exception as e:  # noqa: BLE001 — 측정은 부가 장치
                log("WARN", f"원문 비교(R0) 중 예외(무시): {type(e).__name__}")
        # [원문 갱신 규칙 R4 2026-11-12] 본문 칸이 바뀌었고 나빠지지 않았을 때만 정본을 갱신한다
        # (raw_signal_apply_version — 옛 판 보관). 지적사항은 restore 계획만 만든다(쓰기는 번역 경로).
        # 끄려면 RAW_UPDATE_APPLY=false. 하루 상한 RAW_UPDATE_MAX(기본 50).
        if env_flag("RAW_UPDATE_APPLY", True):
            try:
                import raw_update
                upd_summary, upd_plan = raw_update.apply_updates(
                    findings_supabase[0], findings_supabase[1], heal_candidates,
                    collected_at=collected_at, dry_run=args.dry_run,
                    max_apply=_env_int("RAW_UPDATE_MAX", raw_update.MAX_APPLY_DEFAULT))
                store_counters["raw_update"] = upd_summary
                if upd_plan["items"]:
                    from pathlib import Path as _Path
                    plan_dir = _Path(os.environ.get("RAW_UPDATE_PLAN_DIR", "_raw_update"))
                    plan_dir.mkdir(parents=True, exist_ok=True)
                    (plan_dir / f"raw-update-restore-plan-{run_date}.json").write_text(
                        json.dumps(upd_plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            except Exception as e:  # noqa: BLE001 — 갱신은 부가 장치(수집을 막지 않는다)
                log("WARN", f"원문 갱신(R4) 중 예외(무시): {type(e).__name__}")

    # 제외 장부 저장(실패해도 수집 결과·종료 코드에 영향 없음 - 카운터로만 남는다).
    try:
        _xl.LEDGER.flush()
    except Exception as e:  # noqa: BLE001 - 장부는 부가 장치
        log("WARN", f"제외 장부 저장 중 예외(무시): {type(e).__name__}")
    stats.exclusion_ledger = _xl.LEDGER.summary()
    _log_exclusion_summary(stats.exclusion_ledger)

    # 상한 이월 대기열(N4-2): 상한에 걸린 몫을 남기고, 상한 없이 같은 창을 덮은 몫은 닫는다.
    # ENABLE_COLLECT_BACKLOG=true(173 적용 뒤)일 때만. 실패해도 수집 결과·종료 코드에 영향 없음.
    try:
        import collect_backlog as _cb
        if not args.dry_run:
            stats.collect_backlog = _cb.record_run(stats.collection_caps, run_date)
        if stats.collect_backlog.get("enabled"):
            log("INFO", f"상한 이월 대기열: {stats.collect_backlog}")
    except Exception as e:  # noqa: BLE001 - 대기열은 부가 장치
        log("WARN", f"상한 이월 대기열 처리 중 예외(무시): {type(e).__name__}")

    # ── Phase 2a: Brave Search (ENABLE_SEARCH=true 시 실행) ──────────────────
    # enable_search는 위 dedupe 윈도우 계산 시 이미 정의됨 (재정의 불필요)
    search_items: list[IntakeItem] = []  # G2: inmemory_raw 집계에서 항상 참조 가능하게 선초기화
    if enable_search:
        brave_api_key = cfg.brave_api_key
        log("INFO", "=== Brave Search 수집 시작 ===")
        try:
            from collect_search import collect_brave_search
            search_items, search_err = collect_brave_search(brave_api_key)
        except Exception as e:
            search_items, search_err = [], str(e)

        stats.search_fetched = len(search_items)
        if search_err:
            stats.search_error = True
            stats.search_error_msg = search_err
            log("WARN", f"Brave Search 오류: {search_err}")

        src_in, src_sk, src_fail = insert_items(
            search_items, collected_at, existing, args.dry_run,
            existing_url_keys=existing_url_keys,
            findings_sqlite_path=findings_sqlite_path,
            findings_sqlite_include_findings=findings_sqlite_include_findings,
            findings_supabase=findings_supabase,
            findings_supabase_include_findings=findings_supabase_include_findings,
            store_counters=store_counters,
            queue_new_items=queue_new_items,
            queue_on_store=queue_db_dedup, queue_only_keys=queue_only_keys,
        )
        stats.search_inserted = src_in
        stats.search_skipped_dup = src_sk
        stats.search_insert_failed = src_fail
    else:
        log("INFO", "ENABLE_SEARCH=false — Brave Search 건너뜀")

    # ── [무음 감시 2026-09-14] Source 별 마지막 수집일 조회 ──────────────────
    # `*_error` 기반 보고는 **오류를 낸 소스만** 잡는다. 피드가 200 과 함께 빈 응답을
    # 주거나 스키마가 바뀌어 파서가 조용히 0건을 뽑으면 아무 경보도 안 난다 — 그 상태로
    # PIC/S 46일·MHRA 25/35일·EU GMP NCR 20일·WHO 12/16일·HC 13일·ICH 60일+ 이 멈춰
    # 있었다. 기본값 true 인 것이 의도다: 기본 off 인 안전망은 아무도 안 켠다.
    #
    # 조회는 소스당 1행짜리 정렬 쿼리라 가볍고, 실패해도 수집·발행에 영향이 없다
    # (실패한 소스는 판정에서 빠지고 그 사실만 경고로 남는다 — fail-soft).
    #
    # ★handoff **앞**에서 조회한다 — 무음 판정이 handoff 의 coverage 줄에도 실려야 한다
    #   (`PIC/S 0(점검필요)`). health 직전에 두면 발행 줄이 무음과 한산한 주를 구별하지
    #   못한다: 2026-09-14호가 6개 소스 정지를 `MHRA 0 · PIC/S 0 · …` 으로 찍어 발행했다.
    #   대기열 넣기는 이 뒤(run_shadow)라 조회에는 오늘 저장분이 없다 — with_stored_today 로 합친다.
    source_last_seen: dict[str, Any] | None = None
    source_silence_errors: tuple[str, ...] = ()
    coverage_silent_sources: set[str] = set()
    if env_flag("ENABLE_SOURCE_SILENCE_WATCHDOG", True) and findings_supabase and not args.dry_run:
        try:
            from source_silence import (
                evaluate_silence, query_last_seen_supabase, watched_sources, with_stored_today)
            _seen, _errs, _hist = query_last_seen_supabase(
                findings_supabase[0], findings_supabase[1],
                [w.notion_source for w in watched_sources()], run_date=run_date)
            _seen = with_stored_today(
                _seen, {item.source for item in queue_new_items or ()}, run_date=run_date)
            store_counters.setdefault("monitor", {})["silence"] = {
                "basis": "intake_queue",
                "history_start": _hist.isoformat() if _hist else "",
                "judged": len(_seen), "errors": len(_errs)}
            source_last_seen, source_silence_errors = _seen, tuple(_errs)
            # coverage 줄용 무음 집합 — health 와 **같은 판정 함수·같은 활성 매핑**을 쓴다
            # (두 계기가 다른 답을 내면 사람이 어느 쪽도 못 믿는다).
            _enabled_map = source_enabled_map(
                active=active, enable_search=enable_search,
                enable_mfds=enable_mfds, enable_mfds_law=enable_mfds_law,
                enable_mfds_recall=enable_mfds_recall,
                enable_mfds_admin=enable_mfds_admin,
                enable_mfds_gmp_cert=enable_mfds_gmp_cert,
                enable_mfds_safety_letter=enable_mfds_safety_letter,
                enable_mfds_gmp_inspection=enable_mfds_gmp_inspection,
                enable_ich=enable_ich, enable_who=enable_who, enable_hc=enable_hc,
                enable_fda483=enable_fda483, enable_ispe=enable_ispe,
                enable_eu_gmp_ncr=enable_eu_gmp_ncr,
                enable_mhra_gmp_ncr=enable_mhra_gmp_ncr,
            )
            coverage_silent_sources = {
                finding.notion_source
                for finding in evaluate_silence(
                    last_seen=_seen, run_date=run_date, source_enabled=_enabled_map)
            }
        except Exception as e:  # noqa: BLE001 — 감시가 수집을 죽이면 안 된다
            source_last_seen = None
            source_silence_errors = (f"watchdog: {e}",)
            coverage_silent_sources = set()
            log("WARN", f"무음 감시 건너뜀 — {e}")

    # ★[handoff 마감 누락 감시 2026-09-21] emit 경로가 STALE 봉인한 handoff 날짜를 여기에
    #   받는다. 발행일(월) 것이 섞여 있으면 그 주 Routine 이 마감을 안 한 것 — health 경고.
    handoff_sealed_dates: list[str] = []
    handoff_emitted = False
    handoff_failed = False
    handoff_row_count = 0
    handoff_url = ""
    handoff_error_msg = ""
    # B1: 윈도우는 emit 여부와 무관하게 결정(노후 미소비 New 경고 기준으로도 사용).
    handoff_window_days = cfg.handoff_window_days
    aged_unconsumed_new = 0
    shadow_report: dict[str, Any] | None = None
    if queue_new_items is not None and findings_supabase:
        try:
            _canonical_kwargs: dict[str, Any] = {}
            if handoff_db:
                _canonical_kwargs = {
                    "canonical": True,
                    "canonical_web_brief_dir": (
                        resolve_web_brief_dir() if _enable_web_brief_emit() else None)}
            shadow_report = grm_queue.run_shadow(
                findings_supabase, run_date=run_date, generated_at=collected_at,
                window_days=handoff_window_days, display_window_days=args.window_days,
                new_items=queue_new_items,
                silent_sources=coverage_silent_sources, **_canonical_kwargs)
            # health JSON 의 `store.queue` 로 남긴다(가산 키) — 넣기·보충·동결·경고 수.
            store_counters["queue"] = grm_queue.health_summary(shadow_report)
        except Exception as e:  # noqa: BLE001 — 그림자가 수집을 깨면 안 된다
            shadow_report = None
            log("WARN", f"대기열 그림자 실패(수집·노션 handoff 는 정상): "
                        f"{type(e).__name__}: {truncate(str(e), 160)}")

    if handoff_db:
        _canon = (shadow_report or {}).get("canonical") or {}
        store_counters["handoff_source"] = {
            "source": "db",
            "notion_mirror": "off",
            "notion_mirror_rows": handoff_row_count,
            "notion_mirror_error": handoff_error_msg,
            "frozen": str(_canon.get("frozen") or ""),
            "web_brief": bool(_canon.get("web_brief")),
        }
        handoff_emitted = bool(_canon.get("ok"))
        handoff_failed = not handoff_emitted
        handoff_row_count = int(_canon.get("rows") or 0)
        handoff_url = ""
        handoff_error_msg = "" if handoff_emitted else (
            str(_canon.get("error") or "") or "DB handoff 를 만들지 못했다(대기열 그림자 실패)")
        if handoff_failed:
            log("ERROR", f"DB handoff(정본) 생성 실패: {handoff_error_msg}")
        handoff_sealed_dates = [str(d) for d in (_canon.get("staled_dates") or [])]
        aged_unconsumed_new = int(_canon.get("aged_open") or 0)
    store_counters["notion"] = "off"

    aged_new_query_error = ""

    fda483_fulltext_gap_count = None
    fda483_fulltext_gap_query_failed = False
    if enable_fda483 and not args.dry_run and cfg.findings_supabase_url:
        gap_read_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if gap_read_key:
            from findings_supabase_backfill import read_fda483_fulltext_gap_count

            try:
                fda483_fulltext_gap_count = read_fda483_fulltext_gap_count(
                    cfg.findings_supabase_url, gap_read_key,
                )
            except RuntimeError:
                fda483_fulltext_gap_query_failed = True

    flags = {
        "ENABLE_SEARCH": enable_search,
        "ENABLE_MFDS": enable_mfds,
        "ENABLE_MFDS_LAW": enable_mfds_law,
        "ENABLE_MFDS_RECALL": enable_mfds_recall,
        "ENABLE_MFDS_ADMIN": enable_mfds_admin,
        "ENABLE_MFDS_GMP_CERT": enable_mfds_gmp_cert,
        "ENABLE_MFDS_SAFETY_LETTER": enable_mfds_safety_letter,
        "ENABLE_MFDS_GMP_INSPECTION": enable_mfds_gmp_inspection,
        "ENABLE_ICH": enable_ich,
        "ENABLE_WHO": enable_who,
        "ENABLE_HC": enable_hc,
        "ENABLE_FDA_483": enable_fda483,
        "ENABLE_FDA_483_OBSERVATIONS": enable_fda483_observations,
        "ENABLE_ISPE": enable_ispe,
        "ENABLE_EU_GMP_NCR": enable_eu_gmp_ncr,
        "ENABLE_MHRA_GMP_NCR": enable_mhra_gmp_ncr,
        "ENABLE_MOLEG_API": enable_moleg_api,
        "ENABLE_SCRAPE": enable_scrape,
        "ENABLE_MODALITY_TAG_REQUESTED": modality_requested,
        "ENABLE_MODALITY_TAG_EFFECTIVE": modality_effective,
        "ENABLE_MODALITY_TAG_PREFLIGHT_SKIPPED": modality_preflight_skipped,
        "ENABLE_HANDOFF_IDEMPOTENCY_V2_REQUESTED": handoff_idem_requested,
        "ENABLE_HANDOFF_IDEMPOTENCY_V2_EFFECTIVE": handoff_idem_effective,
        "ENABLE_HANDOFF_IDEMPOTENCY_V2_PREFLIGHT_SKIPPED": handoff_idem_preflight_skipped,
        "ENABLE_FINDINGS_SQLITE_APPEND": cfg.findings_sqlite_append_requested,
        "ENABLE_FINDINGS_SQLITE_FINDINGS_APPEND": cfg.findings_sqlite_findings_append_requested,
        "ENABLE_FINDINGS_SUPABASE_APPEND": cfg.findings_supabase_append_requested,
        "ENABLE_FINDINGS_SUPABASE_FINDINGS_APPEND": cfg.findings_supabase_findings_append_requested,
        "MFDS_HTTP_PROXY_CONFIGURED": cfg.mfds_http_proxy_configured,
        # 설정 여부(위)와 도달 여부(아래)는 다른 질문이다 — 2026-09-14 프록시 사망 때 위는
        # true, 아래는 unreachable 이었다. 값: unconfigured / reachable / unreachable.
        "MFDS_HTTP_PROXY_REACHABLE": kr_proxy_status,
        "LAW_GO_KR_OC_CONFIGURED": bool(law_go_kr_oc),
    }
    health = _evaluate_health(
        modality_preflight_disabled=modality_preflight_disabled,
        handoff_idem_preflight_disabled=handoff_idem_preflight_disabled,
        handoff_idem_effective=handoff_idem_effective,
        stats=stats,
        active=active,
        enable_search=enable_search,
        enable_mfds=enable_mfds,
        enable_mfds_law=enable_mfds_law,
        enable_mfds_recall=enable_mfds_recall,
        enable_mfds_admin=enable_mfds_admin,
        enable_mfds_gmp_cert=enable_mfds_gmp_cert,
        enable_mfds_safety_letter=enable_mfds_safety_letter,
        enable_mfds_gmp_inspection=enable_mfds_gmp_inspection,
        enable_ich=enable_ich,
        enable_who=enable_who,
        enable_hc=enable_hc,
        enable_fda483=enable_fda483,
        enable_ispe=enable_ispe,
        enable_eu_gmp_ncr=enable_eu_gmp_ncr,
        enable_mhra_gmp_ncr=enable_mhra_gmp_ncr,
        enable_moleg_api=enable_moleg_api,
        enable_scrape=enable_scrape,
        event_name=event_name,
        emit_routine_handoff=args.emit_routine_handoff,
        handoff_emitted=handoff_emitted,
        handoff_failed=handoff_failed,
        handoff_error_msg=handoff_error_msg,
        aged_unconsumed_new=aged_unconsumed_new,
        aged_new_query_error=aged_new_query_error,
        handoff_window_days=handoff_window_days,
        source_last_seen=source_last_seen,
        source_silence_errors=source_silence_errors,
        unconsumed_publish_handoff_dates=tuple(
            unconsumed_publish_handoffs(handoff_sealed_dates)),
        run_date=run_date,
        kr_egress_proxy_status=kr_proxy_status,
        kr_egress_proxy_detail=kr_proxy_detail,
        fda483_fulltext_gap_count=fda483_fulltext_gap_count,
        fda483_fulltext_gap_query_failed=fda483_fulltext_gap_query_failed,
    )
    health_payload = _health_payload(
        health=health,
        stats=stats,
        run_date=run_date,
        start=start,
        end=end,
        event_name=event_name,
        dry_run=args.dry_run,
        requested_sources=list(requested_sources),
        active=active,
        flags=flags,
        handoff_emitted=handoff_emitted,
        handoff_failed=handoff_failed,
        handoff_row_count=handoff_row_count,
        handoff_url=handoff_url,
        handoff_error_msg=handoff_error_msg,
        handoff_window_days=handoff_window_days,
        aged_unconsumed_new=aged_unconsumed_new,
        ran_sources=ran_source_keys(source_enabled_map(
            active=active, enable_search=enable_search,
            enable_mfds=enable_mfds, enable_mfds_law=enable_mfds_law,
            enable_mfds_recall=enable_mfds_recall,
            enable_mfds_admin=enable_mfds_admin,
            enable_mfds_gmp_cert=enable_mfds_gmp_cert,
            enable_mfds_safety_letter=enable_mfds_safety_letter,
            enable_mfds_gmp_inspection=enable_mfds_gmp_inspection,
            enable_ich=enable_ich, enable_who=enable_who, enable_hc=enable_hc,
            enable_fda483=enable_fda483, enable_ispe=enable_ispe,
            enable_eu_gmp_ncr=enable_eu_gmp_ncr,
            enable_mhra_gmp_ncr=enable_mhra_gmp_ncr,
        )),
    )
    _write_health_json(health_json_path, health_payload)

    log("INFO", "── Collection summary ──\n" + stats.summary())

    _write_step_summary(cfg, args, stats, health, run_date, start, end,
                        handoff_emitted, handoff_failed, handoff_row_count,
                        handoff_url, handoff_error_msg)

    # 종료 코드는 _evaluate_health() 하나만 기준으로 삼는다.
    # - failure → exit 1 (workflow failure Issue)
    # - warning → exit 0 (warning Issue/summary)
    # - ok      → exit 0
    for finding in health.failures:
        log("ERROR", f"health failure [{finding.code}] {finding.source}: {finding.message}")
    for finding in health.warnings:
        log("WARN", f"health warning [{finding.code}] {finding.source}: {finding.message}")
    return health.exit_code


if __name__ == "__main__":
    sys.exit(main())
