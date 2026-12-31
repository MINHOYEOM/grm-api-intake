#!/usr/bin/env python3
"""GRM FDA 483 Collector — WHY-1 #3 (가장 깊은 결함 원본).

ENABLE_FDA_483=true 또는 --sources fda483 일 때 collect_intake.main() 에서 호출된다.

데이터 소스 (2026-07-17 실측 보정 — 백본 3단):
  FDA OII FOIA Electronic Reading Room. 백본 우선순위:
  1차 = 리딩룸 페이지의 서버사이드 DataTables AJAX(`/datatables/views/ajax`) — Record Date·
    Company Name·FEI Number·Record Type·State·Country·Establishment Type·Publish Date +
    `/media/<id>/download` 링크(유일하게 Country 포함).
  2차 = 구 전수 JSON `https://www.fda.gov/datatables-json/ora-foia-reading.json`.
    2026-07-02 시점 404/timeout 으로 사망 판정했으나 2026-07-17 부활 실측(runner UA 200·
    전 레코드·publish 전일까지 최신). ★2026-07-16 부터 리딩룸 HTML 페이지가 Akamai Bot
    Manager 에 막혀(비브라우저 TLS 클라이언트 → `/core/install.php` 미끼 302 → apology 404,
    UA 무관·브라우저 UA 흉내도 차단) DataTables 설정 자체를 얻을 수 없게 됐다 — 이때 이
    JSON 이 전수 백본을 대신한다. Country 컬럼만 없어 site_country 는 State 기반
    ('United States'/'') 추정으로 degrade(그 외 필드 동일).
  3차 = 정적 HTML 본문 10행(부분 수집 — health warning 으로 완전성 리스크 표면화).
  - XLSX export 는 media id 가 없어 건별 PDF dedup/source 로 부적합. media id 패턴
    https://www.fda.gov/media/<id>/download 는 안정(직접 합성·Akamai 차단 무관 실측).

수집 흐름:
  백본 fetch(3단) → Record Type == 483 필터 → Publish Date 윈도우 → 노이즈/관련성
  게이트 → media id dedup → 건별 483 PDF 결함 excerpt + (옵션) Observation 구조 추출
  (P6 _extract_pdf_text 재사용·최신 N건 cap·graceful) → IntakeItem.

설계 역할:
  - 전수성: DataTables AJAX 를 Publish Date desc 로 페이지네이션, 실패 시 전수 JSON(2차),
    그것도 실패 시 정적 HTML 10행(3차) — 3차만 부분 소스이므로 fda483-source-degraded
    warning 으로 완전성 리스크를 표면화한다.
  - 483 = Tier 3(무균 시설/신호는 Tier 3 floor). distributor-only 는 하향(§4).
  - Site Country(HOLD②): Country(해외, HTML 보강) 우선 · 공란+State(미국) → "United States" ·
    둘 다 공란 → ""(미상). State(주)는 절대 Site Country 아님(raw site_state 분리).
  - Evidence = B(excerpt 는 prose_input 만 보강, W3 인용 승격 아님 — #1+#2 와 동일 정책).
  - Observation 상세보기는 ENABLE_FDA_483_OBSERVATIONS=true 일 때만 raw_payload 에
    fda_483_observations 를 쓴다. 추출 실패/OCR 오인식/구조 이질은 키 미기록 + 요약카드 유지.
  - excerpt/소스/Observation 실패는 graceful(키 미기록·메타 카드 유지·LAST_HEALTH 경고).
"""

from __future__ import annotations

from collections import Counter
import json
import os
import re
from difflib import SequenceMatcher
import shutil
import subprocess
import time
from datetime import date
from html import unescape as _html_unescape
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode, urljoin

import fda483_page_seam as _seam
import grm_findings as gf
import intake_exclusion as _xl
from site_country_evidence import form_483_country
from grm_taxonomy import (
    is_out_of_scope_483,
    is_out_of_scope_483_establishment,
    out_of_scope_483_terms,
    is_pharma_establishment_483,
    is_veterinary_domain,
    keeps_483_with_cosmetic_words,
    keeps_483_with_vet_words,
)
from grm_http_policy import FDA_483_PDF_DELAY_SECONDS, FDA_HTTP_RETRIES
from grm_common import (
    cap_health,
    FDA_BOT_BLOCK, FdaBotBlockError, _env_int, env_flag, http_get_bytes, http_get_html, http_get_json, log,
)
from collect_intake import (
    IntakeItem,
    SOURCE_FDA_483,
    SRC_TYPE_OFFICIAL_PAGE,
    STERILE_BIO_TIER3_FLOOR,
    QA_EXCLUDE_KEYWORDS,
    QA_HARD_EXCLUDE_TERMS,
    compute_relevance,
    _kw_any,
    _within_window,
    _FDAWLTableParser,
)


# 데이터 소스 (2026-07-02 — 현행 OII HTML/DataTables 표)
FDA_483_JSON_URL = "https://www.fda.gov/datatables-json/ora-foia-reading.json"
OII_READING_ROOM_URL = (
    "https://www.fda.gov/about-fda/office-inspections-and-investigations/"
    "oii-foia-electronic-reading-room"
)
FDA_MEDIA_BASE = "https://www.fda.gov"
DATATABLE_AJAX_PATH = "/datatables/views/ajax"

# Record Type — 이번 트랙은 FDA Form 483 Observation 만. EIR 은 별개 문서라 수집 대상 밖.
RECORD_TYPE_483 = "483"
RECORD_TYPE_EIR = "Establishment Inspection Report (EIR)"

TYPE_FDA_483 = "483"        # type_or_class(카드 분류) — 483
TYPE_FDA_EIR = "EIR"        # type_or_class — EIR
LANGUAGE_EN = "EN"
REGION_FDA = "USA (FDA)"

HTTP_RETRIES = FDA_HTTP_RETRIES
FDA_483_JSON_TIMEOUT = 60
FDA_483_HTML_TIMEOUT = 30
FDA_483_HTML_PAGE_LENGTH = 100
FDA_483_HTML_MAX_PAGES = 50

# HTML 표 컬럼 인덱스(probe 채록 — 9컬럼 고정 순서).
_COL_RECORD_DATE = 0
_COL_COMPANY = 1
_COL_FEI = 2
_COL_RECORD_TYPE = 3        # 셀에 /media/<id>/download href
_COL_STATE = 4
_COL_COUNTRY = 5
_COL_ESTABLISHMENT = 6
_COL_PUBLISH_DATE = 7
_MIN_COLS = 8

# WHY-1 #3: 483 PDF 결함 excerpt. P6(MFDS GMP)의 검증된 PDF 텍스트 엔진(_extract_pdf_text)을
# 재사용하고, 483 특유 관찰사항 앵커만 새로 둔다. 비용·예의: per-item timeout/delay + 최신 N건 cap.
FDA483_EXCERPT_MAX_CHARS = 1500
FDA483_EXCERPT_FETCH_TIMEOUT = 20
FDA483_EXCERPT_DELAY_SECONDS = FDA_483_PDF_DELAY_SECONDS
# [수집 사각 수리 2026-07-27] 종전 상한 40 은 **윈도우 후보 수(실측 108)의 3분의 1**이었다.
# 정렬이 publish desc 라 최신 40건 밖의 483 은 **어느 날 실행에서도** PDF 를 받지 못하고, 한 번
# Notion 에 들어가면 재시도 기회도 없다(스캐폴드는 New 행에서만 생성). 그렇게 통째로 건너뛴
# 문서가 실제로 발행됐다 — 2026-07-27 소급 복구 24건 중 **10건이 "텍스트층 정상인데 한 번도
# 시도되지 않은" 문서**였다(OCR 로 살린 14건과 별개의 원인). 상한을 올리되 무한정 늘리지 않고
# OCR 페이지 예산으로 실행시간을 닫는다.
FDA483_EXCERPT_MAX_ITEMS = _env_int("FDA483_PDF_MAX_ITEMS", 60)
# [2026-10-27 #1209] 위 상한은 **범위 안 문서** 수로 센다. 본문을 받아 봐야 범위 밖(기기·식품)
# 으로 판정되는 문서가 상한을 갉아먹었다 — 10-26 실행은 60건 중 11건을 버릴 문서에 쓰고 34건을
# 미시도로 남겼다. 다만 그러면 범위 밖 문서가 몰릴 때 요청 수가 무한정 늘 수 있으므로, 버린
# 문서까지 포함한 **총 PDF 요청 수**에도 별도 안전 상한을 둔다(OCR 시간은 예산이 따로 막는다).
FDA483_PDF_MAX_FETCHES = _env_int("FDA483_PDF_MAX_FETCHES", FDA483_EXCERPT_MAX_ITEMS * 2)
# 실행 1회당 OCR 페이지 예산 — 실측 ≈2.2s/쪽. 200쪽 ≈ 7분으로 intake 전체 예산 안에 든다.
# 소진 후 문서는 OCR 없이 진행(상태 `scan-ocr-budget`)해 **왜** 비었는지가 카드까지 전달된다.
FDA483_OCR_PAGE_BUDGET = _env_int("FDA483_OCR_PAGE_BUDGET", 200)
# [발행일 추가 예산 2026-10-27] 위 상한 밖 문서는 다음 날 grm-fda483-ocr-recovery 예약 실행
# (23:37 UTC = 08:37 KST)이 회수한다. 그런데 **월요일 수집분만은** 그 회수가 07:30 KST
# Routine 보다 늦다 — 월요일 실행이 상한에 걸리면 그 문서들은 그 주 브리프에 본문 없이 실린다
# (10-20 실행: OCR 예산 소진 1건). 그래서 발행일 실행에만 상한을 넓히되, 넓힌 몫은 **마감
# 시각(epoch 초)까지만** 쓴다 — 마감이 지나면 기본 상한으로 돌아가 handoff 생성이 Routine
# 뒤로 밀리지 않게 한다. 마감 전에도 기본 상한은 항상 보장된다(늦게 시작한 실행이 손해 보지
# 않는다). 셋 다 0(기본)이면 종전과 같다 — 워크플로가 발행일에만 env 로 켠다.
FDA483_BURST_PDF_MAX_ITEMS = _env_int("FDA483_BURST_PDF_MAX_ITEMS", 0)
FDA483_BURST_OCR_PAGE_BUDGET = _env_int("FDA483_BURST_OCR_PAGE_BUDGET", 0)
FDA483_BURST_DEADLINE_EPOCH = _env_int("FDA483_BURST_DEADLINE_EPOCH", 0)
# [2026-11-10] 관찰 상세(detail)에는 글자 상한이 없다 — "저장할 때는 자르지 않는다, 줄이는 건 화면에서만".
# (종전 1,200자에서 2,034건이 문장 중간에 잘렸다.) 길이는 관찰 구간(다음 번호 앞·문서 끝)이 정한다.
FDA483_TEXT_CORRUPTION_RATIO_MAX = 0.08
# [2026-12-23] 483 전문에도 글자 상한이 없다. 종전 20만 자 상한은 '현실 483 은 안 넘는다'고 봤지만 실제로 2건이
# 정확히 그 길이에서 문장 중간에 끊겨 저장됐다(fda483-70106·83629 — 회신·첨부가 붙은 PDF).

# [스캔 483 OCR 폴백 2026-07-27] FDA FOIA 전자열람실 483 의 대다수는 **스캔 이미지**다 —
# 실측(2026-07-26 intake, 시도 40건): 텍스트층이 온전한 483 은 5건뿐이고 나머지 35건은
# 관찰이 담긴 앞장이 전부 이미지였다. 그런데 그 스캔본에도 **마지막 장**에는 FDA 정형
# 고지문("The observations of objectionable conditions and practices …" ≈1133자)이 텍스트로
# 들어 있다. 종전 엔진은 문서 단위로 "텍스트가 하나라도 있으면 pdf-ok" 라 판정해, 이 고지문
# 한 장 때문에 스캔본이 **정상 텍스트 PDF 로 오분류**됐다. 그 결과 관찰 0건 → body_full 미보존
# → deep 델타에 source_text 없음 → 조립 시점 재추출도 불가 → 디제스트가 "원문이 제공되지
# 않아"라고 발행했다(원문은 공개돼 있는데도). 페이지 단위로 보고, 텍스트 없는 페이지만 OCR
# 한다. OCR 은 PyMuPDF 내장 경로(tesseract 바이너리 필요)만 쓰고 새 파이썬 의존성은 없다.
# [렌더 DPI 실행별 조절 2026-08-02] 기본 300 은 일상 수집의 비용/품질 균형점이고 그대로
# 둔다. 다만 잔여 회수 대상 52건의 PDF 를 직접 열어 본 결과 **원본 스캔이 대부분 ~163dpi**
# 였다(2026-08-01 실측: 10건 중 7건). 저해상도 원본에서는 렌더 DPI 를 올려 글리프를 키우는
# 것이 tesseract 인식률에 도움이 되는 경우가 있어, 1회성 회수 워크플로가 실행별로 시험할
# 수 있게 env 로 뺀다. 상한 600 — 그 이상은 렌더 시간만 늘고 163dpi 원본에 없는 정보를
# 만들어내지 못한다(업스케일은 정보를 늘리지 않는다).
FDA483_OCR_DPI = min(max(_env_int("FDA483_OCR_DPI", 300), 72), 600)
FDA483_OCR_MAX_PAGES = 30        # OCR 비용 상한(문서당) — 현실 483 은 10쪽 내외
# [CLI 판독 2026-10-28] 관찰 0건 문서의 전면 재판독(`_full_ocr_fallback`)은 tesseract **CLI** 로
# 쪽을 읽는다. 쪽당 상한 — 멈춘 프로세스가 잡을 붙잡지 않게.
FDA483_REOCR_PAGE_TIMEOUT = 120


def _force_ocr_enabled() -> bool:
    """[강제 판독 2026-11-25] `FDA483_FORCE_OCR` 가 켜져 있으면 텍스트층이 있어도 쪽 전체를 다시 판독한다.

    실측(11-25 dump-text run 45574640061): 189485·191183 은 PDF 에 **깨진 글자층**이 이미 있어
    ("Wh;le obsecv;\\;h;~puc setup") 400dpi 로 돌려도 그 글자층을 그대로 읽었다 — OCR 이 한 번도 돌지
    않았다. 1회성 회수 워크플로(grm-fda483-ocr-recovery `force_ocr`)에서만 켠다. 일일 수집·예약 실행은
    이 env 를 넣지 않으므로 동작이 바뀌지 않는다. 호출 시점에 읽어 테스트가 env 로 바꿀 수 있다."""
    return (os.environ.get("FDA483_FORCE_OCR") or "").strip().lower() in ("1", "true", "yes", "on")


# 483 마지막 장 정형 고지문 — 이 문구만 남은 텍스트층은 "본문 없음"과 같다(스캔 판정 신호).
_FDA483_NOTICE_ANCHOR = "observations of objectionable conditions"
# [2026-10-27] 식품 실사(FD&C Act **805**조) 양식의 고지문은 "conditions" 가 아니라
# "objectionable **practices**" 다(fda483-195259 C Czarnikow Sugar 실측). 이 변형을 못 알아봐
# 1·2쪽이 이미지인 스캔본이 "고지문뿐인 텍스트층"으로 판정되지 않았고, OCR 이 한 번도 돌지
# 않아 본문 없이 적재됐다.
_FDA483_NOTICE_RE = re.compile(r"observations\s+of\s+objectionable\s+(?:conditions|practices)")

# ── [텍스트층 위장 2026-08-02] "글자가 있다 ≠ 본문이 있다" ────────────────────────
# 실측 32건: 본문은 100% 스캔 이미지인데 텍스트층에 **FOIA 리댁션 주석·페이지 라벨·
# 접근성 고지**만 들어 있다. 7자(`(b) (4)`)짜리 문서까지 `text.strip()` 이 참이라
#   ① `_needs_ocr` 가 False → OCR 을 **한 번도 안 돌린다**
#   ② 돌리더라도 페이지 루프의 `if native.strip()` 이 전 페이지를 "글자 있음"으로 보고
#      건너뛴다(175834 는 15쪽 전부, 193692 는 4쪽 전부)
# 두 곳을 같이 고쳐야 한다 — ①만 고치면 ②가 그대로 막는다.
#
# 판정은 **아티팩트를 걷어낸 잔여 문자수**로 한다. 실측 근거:
#   · 관찰문이 정상 산출되는 대조군 42문서의 텍스트 길이 **최소 1,841자**
#   · 결손군 41문서는 최소 7자·중앙 2,133자(대부분 마커 반복)
#   · 페이지 단위로는 결손군 252쪽 중 120쪽이 걸리고 대조군 263쪽 중 **1쪽**만 걸린다
#     (그 1쪽도 `(b)(4)` 뿐인 진짜 이미지 페이지 — 오탐이 아니다)
_FDA483_TEXT_ARTIFACT_RES = (
    # (b)(4) · (b) (6) · (b)(7)(C). ★꼬리 하위표기는 **대문자만** 허용한다 — `[A-Za-z]`
    #   로 두면 다음 마커의 `(b)` 를 먹어치워 그 뒤 `(4)` 가 잔여로 남는다(실측: 175834
    #   2,133자가 잔여 132자 = 전부 `4`). 마커가 줄바꿈으로 이어 붙는 문서에서만 드러난다.
    #   ★`(?-i:...)` 로 그 그룹만 대소문자를 고정한다 — 패턴 전체가 re.I 라 그냥 `[A-Z]`
    #     라고 쓰면 소문자 b 도 매칭돼 같은 함정에 그대로 빠진다.
    re.compile(r"\(\s*b\s*\)\s*\(?\s*[0-9]\s*\)?(?:\s*\((?-i:[A-Z])\))?", re.I),
    re.compile(r"\bredacted\s+text\b", re.I),
    re.compile(r"\bpage\s+\d+\s+of\s+\d+\b", re.I),
    # FDA 가 스스로 "이 페이지는 대체텍스트를 제공할 수 없다"고 적은 고지 — 본문이
    # 이미지라는 **1차 사료적 증거**다(102220·102644 실측).
    re.compile(r"unfortunately,?\s+we\s+cannot\s+provide\s+alternative\s+text.*?assistance\.",
               re.I | re.S),
    re.compile(r"\bFDA\s+form\b|\bform\s+page\s+\d+\b", re.I),
)
# 잔여 24자 미만 = 서너 단어도 안 남음. 대조군 실측 최소가 1,841자라 안전 여유가 크다.
FDA483_SUBSTANTIVE_MIN_CHARS = 24
# 잔여가 원문 영숫자의 이 비율 미만이어야 "아티팩트가 **대부분**"이라고 말할 수 있다.
FDA483_ARTIFACT_DOMINANCE = 0.25


# [반복 머리말 2026-10-27] 본문이 이미지인 스캔본 중에는 텍스트층에 리댁션 마커와 함께
# **쪽마다 똑같은 머리말**만 실린 것이 있다 — fda483-195245 Berkshire Sterile: 7쪽 모두
# "Berkshire Sterile Manufacturing facility (FEI 3012144557) / October 14-21, 2024 /
# Attachment 1 - Form FDA 483, N of 8" + `(b) (4)` 반복. 머리말이 24자를 넘겨 "본문 있음"으로
# 판정됐고 OCR 이 한 번도 돌지 않았다. 여러 쪽에 반복되는 줄은 본문이 아니다(본문 산문은
# 쪽마다 다르다) — 그런 줄을 걷어낸 뒤 판정한다. 쪽 번호만 정규화해 "1 of 8"·"2 of 8" 을
# 같은 줄로 본다.
FDA483_REPEATED_LINE_MIN = 3


def _norm_boilerplate_line(line: str) -> str:
    # 쪽 번호("1 of 8")만 정규화한다 — 숫자 전부를 지우면 숫자만 다른 **진짜 문장**
    # ("line 1 was…" / "line 2 was…")까지 같은 줄로 묶여 본문이 아티팩트로 몰린다.
    s = re.sub(r"\s+", " ", line).strip().lower()
    return re.sub(r"\b\d+\s+of\s+\d+\b", "# of #", s)


def _repeated_lines(chunks: list[str]) -> frozenset[str]:
    """`chunks`(쪽 또는 줄 묶음) 가운데 서로 다른 덩어리 3곳 이상에 나오는 줄의 정규형."""
    seen: dict[str, int] = {}
    for chunk in chunks:
        for norm in {_norm_boilerplate_line(l) for l in (chunk or "").splitlines()}:
            if norm:
                seen[norm] = seen.get(norm, 0) + 1
    return frozenset(k for k, v in seen.items() if v >= FDA483_REPEATED_LINE_MIN)


def _drop_lines(text: str, boilerplate: frozenset[str]) -> str:
    if not boilerplate:
        return text or ""
    return "\n".join(l for l in (text or "").splitlines()
                     if _norm_boilerplate_line(l) not in boilerplate)


def _text_residue_after_artifacts(text: str) -> str:
    """리댁션 마커·페이지 라벨·접근성 고지를 걷어낸 뒤 남는 영숫자만 반환."""
    s = re.sub(r"\s+", " ", text or "")
    for pat in _FDA483_TEXT_ARTIFACT_RES:
        s = pat.sub(" ", s)
    return re.sub(r"[^A-Za-z0-9]+", "", s)


def _is_substantive_text(text: str, boilerplate: frozenset[str] = frozenset()) -> bool:
    """이 텍스트가 **읽을 본문**인가(마커·라벨 부스러기가 아니라).

    ★이 판정이 느슨하면 멀쩡한 텍스트 페이지를 OCR 결과로 덮어쓴다 — 가장 위험한 방향이다.
    그래서 두 조건을 **함께** 요구한다:
      ① 남은 글자가 절대적으로 적고(<24자 — 서너 단어도 안 됨), **그리고**
      ② 그 잔여가 원문 영숫자의 25% 미만 = 원문이 실제로 아티팩트 **덩어리**다.
    ②가 없으면 짧지만 진짜인 문장("OBSERVATION 1 real")까지 비실질로 몰려 OCR 이 멀쩡한
    글자를 덮어쓴다. 아티팩트뿐인 페이지는 잔여가 정확히 0 이라 두 조건을 늘 함께 만족한다
    (실측: `(b) (4)` 40회 반복 → 잔여 0 / 원문 영숫자 80).
    """
    text = _drop_lines(text, boilerplate)
    residue = len(_text_residue_after_artifacts(text))
    if residue >= FDA483_SUBSTANTIVE_MIN_CHARS:
        return True
    raw_alnum = len(re.sub(r"[^A-Za-z0-9]+", "", text or ""))
    if raw_alnum == 0:
        return False
    return residue >= raw_alnum * FDA483_ARTIFACT_DOMINANCE
# 표지/머리말을 건너뛰고 관찰사항(findings) 구간부터 잘라내기 위한 영문 앵커(우선순위 순).
_FDA483_EXCERPT_PATTERNS = (
    r"observation\s+1\b",
    r"during\s+an\s+inspection\s+of\s+your\s+(?:firm|facility|establishment)",
    r"this\s+document\s+lists\s+observations",
    r"\bobservations?\b",
    r"specifically,",
)

# excerpt·소스 관측용(dry-run 검증·운영 health). collect_who.LAST_HEALTH 패턴.
LAST_HEALTH: dict[str, Any] = {}

# 실행 1회당 OCR 페이지 예산(모듈 전역 — collect_fda_483() 진입 시 리셋). 예산 밖 문서는
# OCR 없이 진행하고 사유를 남긴다 — 조용히 빈 카드가 되지 않게.
_OCR_BUDGET: dict[str, int] = {"remaining": FDA483_OCR_PAGE_BUDGET, "used": 0}


def _burst_active(now: float | None = None) -> bool:
    """발행일 추가 예산이 지금 유효한가 — 마감 epoch 가 설정됐고 아직 안 지났을 때만."""
    if FDA483_BURST_DEADLINE_EPOCH <= 0:
        return False
    return (time.time() if now is None else now) < FDA483_BURST_DEADLINE_EPOCH


def _pdf_caps(burst: bool) -> tuple[int, int]:
    """(범위 안 문서 상한, 총 PDF 요청 상한). 추가 예산은 기본 상한을 **넓히기만** 한다."""
    if burst and FDA483_BURST_PDF_MAX_ITEMS > FDA483_EXCERPT_MAX_ITEMS:
        return FDA483_BURST_PDF_MAX_ITEMS, max(FDA483_PDF_MAX_FETCHES,
                                               FDA483_BURST_PDF_MAX_ITEMS * 2)
    return FDA483_EXCERPT_MAX_ITEMS, FDA483_PDF_MAX_FETCHES

# [OCR 엔진 부재 표면화 2026-07-30] OCR 결과를 **상태코드별로 센다**.
#
# 왜 필요한가: 종전에는 엔진이 아예 없어도 `_ocr_483_pdf_text` 가 status 문자열만 돌려주고
# 끝났다. 그 문자열은 raw_payload 에 묻히고, 워크플로는 초록으로 끝나고, health 경보에도
# 안 나왔다. 실제로 grm-findings-backfill-fetch 가 하루 3회 무인으로 31건을 빈 본문으로
# 적재하는 동안 **아무 신호도 없었다**(2026-07-30 실측). 엔진 부재는 문서 한 건의 사정이
# 아니라 **런타임 전체의 사정**이므로 실행 단위로 세어 경보 경로에 올린다.
#
# `engine_reason` 은 첫 실패 사유만 보관한다 — 전건이 같은 원인이므로 목록은 잡음이다.
_OCR_HEALTH: dict[str, Any] = {"ok": 0, "engine_unavailable": 0, "engine_reason": "",
                               "budget_skipped": 0, "empty": 0,
                               "reocr_tried": 0, "reocr_adopted": 0}

# 엔진 부재를 뜻하는 status 접두사 — 이 판정을 문자열 비교로 흩뿌리지 않는다(백필 경로도 쓴다).
_OCR_ENGINE_UNAVAILABLE_PREFIX = "scan-ocr-unavailable"


def is_ocr_engine_unavailable(status: str) -> bool:
    """이 status 가 "우리 쪽에 OCR 엔진이 없었다"를 뜻하는가(순수 함수).

    스캔본이라 OCR 이 필요했는데 엔진/tessdata 가 없어 시도조차 못 한 경우다. `scan-no-text`
    (OCR 비활성) · `scan-ocr-empty`(OCR 했으나 글자 0) · `scan-ocr-budget`(예산 소진)과
    구별해야 한다 — 이것만이 **환경을 고치면 되찾을 수 있는** 결손이다.
    """
    return str(status or "").startswith(_OCR_ENGINE_UNAVAILABLE_PREFIX)


def reset_ocr_health() -> None:
    """OCR 관측 카운터를 실행 시작 상태로 되돌린다(collect_fda_483·백필 진입점이 호출)."""
    _OCR_HEALTH.update({"ok": 0, "engine_unavailable": 0, "engine_reason": "",
                        "budget_skipped": 0, "empty": 0,
                        "reocr_tried": 0, "reocr_adopted": 0})


def ocr_health() -> dict[str, Any]:
    """이번 실행의 OCR 관측치 스냅샷 — 예산 사용량 + 상태코드별 건수 + 파생 플래그."""
    return {
        **cap_health("FDA 483 OCR", None, _OCR_BUDGET["used"],
                     cap_hit=_OCR_BUDGET["remaining"] <= 0),
        "pages_used": _OCR_BUDGET["used"],
        "budget": FDA483_OCR_PAGE_BUDGET,
        "exhausted": _OCR_BUDGET["remaining"] <= 0,
        "ok": _OCR_HEALTH["ok"],
        "engine_unavailable": _OCR_HEALTH["engine_unavailable"],
        "engine_reason": _OCR_HEALTH["engine_reason"],
        "budget_skipped": _OCR_HEALTH["budget_skipped"],
        "empty": _OCR_HEALTH["empty"],
        "reocr_tried": _OCR_HEALTH["reocr_tried"],
        "reocr_adopted": _OCR_HEALTH["reocr_adopted"],
    }


def _record_ocr_outcome(status: str) -> None:
    """OCR 한 건의 결과를 카운터에 반영한다(모든 반환 경로가 여기 한 곳을 지난다)."""
    if status == "pdf-ok-ocr":
        _OCR_HEALTH["ok"] += 1
    elif is_ocr_engine_unavailable(status):
        _OCR_HEALTH["engine_unavailable"] += 1
        if not _OCR_HEALTH["engine_reason"]:
            _OCR_HEALTH["engine_reason"] = status
    elif status == "scan-ocr-budget":
        _OCR_HEALTH["budget_skipped"] += 1
    elif status == "scan-ocr-empty":
        _OCR_HEALTH["empty"] += 1

# 직전 _fetch_html_rows 가 실제 사용한 백본(관측용 — LAST_HEALTH["backbone"] 로 표면화).
# collect_fda_483() 진입 시 "datatables" 로 리셋 — 테스트가 _fetch_html_rows 를 스텁해도
# 이전 실호출 값이 새 실행에 새지 않는다.
BACKBONE_DATATABLES = "datatables"
BACKBONE_LEGACY_JSON = "legacy-json"
BACKBONE_STATIC_HTML = "static-html"
_LAST_BACKBONE = BACKBONE_DATATABLES

_TAG_RE = re.compile(r"<[^>]+>")
_MEDIA_RE = re.compile(r"/media/(\d+)/download")
_MDY_RE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_DRUPAL_SETTINGS_RE = re.compile(
    r'<script[^>]+data-drupal-selector="drupal-settings-json"[^>]*>(.*?)</script>',
    re.S,
)
_OBS_RE = re.compile(r"\bOBSERVATION\s+(\d+)\b", re.I)
_WE_OBSERVED_RE = re.compile(r"\b(?:I\s*/\s*)?WE\s+OBSERVED\b", re.I)

# ── [관찰 회수 경로 2026-08-01] 아래 3종은 **오늘 0건인 문서에만** 쓰인다 ──────────
# 근거(라이브 실측 49문서 표본, 본문은 있는데 관찰 0건인 483):
#   · `OBS ERVAT ION 1`  — 스캔 텍스트층이 단어 안에 공백을 넣어 _OBS_RE 가 못 잡는다.
#   · `WE OBSERVED` 뒤가 `1. 2. 3.` 번호 목록이고 "OBSERVATION" 단어 자체가 없다(옛 양식).
#   · `WE OBSERVED` 마커가 관찰 표제 **뒤**에 있어, 그 지점에서 자르면 관찰을 통째로 버린다.
# 셋 다 정상 경로를 건드리지 않는다 — `_extract_483_observations_from_text` 가 기존 경로로
# 1건이라도 얻으면 그 결과를 그대로 반환하고 회수 경로에는 진입조차 하지 않는다.
_OBS_LOOSE_RE = re.compile(
    # 번호 앞 구분자에 `#` 를 포함한다 — 스캔 483 실측(2026-08-01, 회수 실패 171건 중 42건)이
    # `OBSERVATION #1` · `Observation #1:` 형태였고, 공백만 허용하는 `_OBS_RE` 가 전부 놓쳤다.
    r"\bO\s?B\s?S\s?E\s?R\s?V\s?A\s?T\s?I\s?O\s?N\s*[#.:\-]?\s*(\d{1,2})\b", re.I)

# [OCR 마커 변형 2026-08-01] 회수 경로 전용 "관찰 목록 시작" 마커.
# ★`_WE_OBSERVED_RE`(정상 경로·`_is_notice_only` 공용)는 **건드리지 않는다** — 그걸 넓히면
#   오늘 정상 파싱되는 문서의 컷 위치가 달라져 회귀 위험이 생긴다. 회수 경로에만 쓰는 별도
#   패턴을 둔다(품질 게이트·느슨한 앵커와 같은 격리 원칙).
# 실측 근거(회수 실패 171건, excerpt 기준): `(I) (WE) OBSERVED` 93건 · `| OBSERVED` 19건
#   (OCR 이 대문자 I 를 `|` 로 읽는다) · 평문 `WE OBSERVED` 15건. 즉 112건이 마커를 못 읽어
#   번호목록 폴백이 아예 켜지지 않았다 — 이 저장소에서 가장 큰 단일 결손 원인이었다.
# 괄호 안 대명사는 `(I)`·`(i)`·`(1)`·`(|)`·`(l)` 로 다양하게 깨진다.
_PRONOUN = r"[Ii1l|]"
_OBS_MARKER_RECOVERY_RE = re.compile(
    r"\(\s*" + _PRONOUN + r"\s*\)\s*\(\s*WE\s*\)\s*OBSERVED"      # (I) (WE) OBSERVED
    # 앞의 `(I)` 없이 `(WE) OBSERVED` 만 오는 변형 — 실측 151790
    # "DURING AN INSPECTION OF YOUR FIRM (WE) OBSERVED 1. There are no…".
    # 괄호가 `WE` 와 `OBSERVED` 사이를 끊어 아래 평문 패턴으로는 잡히지 않는다.
    r"|\(\s*WE\s*\)\s*OBSERVED"                                     # (WE) OBSERVED
    r"|" + _PRONOUN + r"\s*/\s*WE\s+OBSERVED"                       # I/WE OBSERVED
    r"|\bWE\s+OBSERVED\b"                                            # WE OBSERVED
    r"|(?:^|[\s:])" + _PRONOUN + r"\s+OBSERVED\s*[:.]"              # I OBSERVED: · | OBSERVED:
    r"|\bOBSERVED\s*:\s*(?=\S)"                                      # …OBSERVED: (최후 폴백)
    # [2026-10-27] OCR 이 마커 자체를 깨뜨린 꼴 — fda483-195640 Grand River 실측
    # "DURING AN INSPECTION OF YOUR FIR BSERVED:"(FIRM WE OBSERVED). 양식 앞부분
    # "INSPECTION OF YOUR FIR…" 에 고정해 산문 오탐을 막고, 뒤는 "…SERVED:" 만 요구한다.
    r"|INSPECTION\s+OF\s+YOUR\s+FIR\w*[^\n:]{0,15}?SERVED\s*:",
    re.I,
)
# [2026-10-28] 마커의 "OBSERVED" 쪽이 통째로 깨진 꼴 — 실측 195435 "OF YOURFIRM wnfee)ossenven",
# 195457 "OFYOUR FIRM ayeppaserven:", 195561 "(xe) PoseRven:". 양식 앞부분은 멀쩡하므로 그 줄
# 끝을 마커로 쓴다. 위 마커가 **하나도 없을 때만** 쓴다(_recover_483_observations) — 지금 회수되는
# 문서의 스코프 시작점은 바뀌지 않는다.
_FORM_MARKER_LINE_RE = re.compile(r"DURING\s+AN\s+INSPECTION\s+OF\s*YOUR\s*FIRM[^\n]{0,30}", re.I)
# 번호 목록 앵커 — 문장/줄 경계 뒤 "N. " + 대문자(따옴표 포함). WL 파서의
# `_WL_NUMBERED_ITEM_RE` 와 같은 경계 요구다(조항번호 소수점 뒷자리 오탐 방지).
_NUMBERED_OBS_RE = re.compile(r"(?:^|(?<=[.)\:])\s|\n)\s*(\d{1,2})\.\s+(?=[A-Z\"“])")

# [닫는 괄호 번호 2026-08-01] `1)` · `1.)` 형태. 잔여 39건 중 **22건**이 이 형태였다
# (`1) Procedures designed to prevent…` · `PRODUCTION SYSTEM 1.) Blending of…`).
# ★경계 조건이 위 패턴보다 느슨하다(단어 뒤에서도 시작 허용) — 실측 119171 은
#   "PRODUCTION SYSTEM 1.) Blending…" 처럼 **소제목 바로 뒤**에 번호가 붙어, 문장부호
#   뒤만 허용하는 위 경계로는 잡히지 않는다. 대신 **닫는 괄호를 필수**로 요구해 안전을
#   확보한다 — 산문 속 숫자("within 5 days")는 괄호가 없어 애초에 매치되지 않고,
#   뒤따르는 대문자 요구가 남은 오탐을 막는다.
# ★`(b) (4)` 마스킹은 걸리지 않는다 — `4)` 앞이 여는 괄호라 `(?:^|\s)` 경계를 못 만족한다.
_PAREN_NUMBERED_OBS_RE = re.compile(r"(?:^|\s)(\d{1,2})\s*\.?\)\s+(?=[A-Z\"“])")

# [하이픈 번호 2026-11-13] GCP/BIMO 양식(임상 스폰서·CRO 483) — `OBSERVED: 1-In study … 2-In study …
# 3- In study …`(실측 fda483-193617 ICON). "OBSERVATION" 단어도 `N.` 도 없어 ②~④ 가 전부 놓쳤다.
# 경계: 문장 경계/줄 머리 뒤 + 하이픈 뒤 **대문자 단어 + 공백**(`7-In-process` 처럼 하이픈으로 이어진
# 복합어는 공백 요구에서 걸린다). 이것만으로는 `15-Day Report`(실측 82100) 같은 산문도 잡히므로,
# 실제 채택은 `_select_hyphen_numbered_anchors` 가 "마커 바로 뒤 1번 + 순차 번호" 로만 한다.
_HYPHEN_NUMBERED_OBS_RE = re.compile(
    r"(?:^|(?<=[.:;)])\s+|\n)\s*(\d{1,2})\s?[-‐-—]\s?(?=[A-Z][a-z]*\s)")

# [서식 뒷면 안내문 2026-11-13] 483 양식 뒷면 인쇄문 "…are reported: 1. Pursuant to Section 704(b) of
# the Federal Food, Drug and Cosmetic Act, or 2. To assist firms inspected in complying with the Acts
# and regulations enforced by the Food and Drug Administration." 번호 목록 앵커가 이 `1.`·`2.` 를
# 관찰 번호로 잡아 안내문이 관찰 표제로 공개됐다(실측 4문서: 195517 Henogen·165565 `Toassist firms…`,
# 70841 `Pursuant te Section 704(b)…`, 89974 `P ursuant to Section 704(b)…`). OCR 이 단어를 붙이거나
# 가르므로(`Toassist` · `P ursuant` · `in spected`) 글자 사이 공백 하나까지 허용한다.
# ★좁게 둔다 — 정상 경로 게이트(_is_publishable_deficiency)에도 걸리므로 진짜 관찰을 지우면 안 된다.
#   · 704 는 **(b)** 만: 704(a) 는 실사 통지·기록 요청 근거라 진짜 관찰 문장에 나온다(실측 145127
#     "pursuant to Section 704(a)(1)" · 189059 "records requests pursuant to Section 704 …").
#   · `_FORM_BOILERPLATE_RE` 전체를 정상 경로에 걸지 않는다 — `EMPLOYEE(S) SIGNATURE` 등은 진짜 표제
#     꼬리에도 붙는다(실측 83317 obs 4 = 진짜 관찰 + 서명란 꼬리). 그 정규식은 회수 경로 전용으로 둔다.
_FORM_NOTICE_PATTERN = (
    r"T\s?O\s*A\s?S\s?S\s?I\s?S\s?T\s*F\s?I\s?R\s?M\s?S\s*I\s?N\s?S\s?P\s?E\s?C\s?T\s?E\s?D"
    r"|P\s?U\s?R\s?S\s?U\s?A\s?N\s?T\s*T\w\s*S\s?E\s?C\s?T\s?I\s?O\s?N\s*7\s?0\s?4\s*\(\s*[B6]\s*\)"
)
_FORM_NOTICE_RE = re.compile(_FORM_NOTICE_PATTERN, re.I)

# 483 **양식 문구**(관찰이 아니다). 회수 경로는 앵커를 느슨하게 잡으므로 양식 보일러플레이트가
# deficiency 자리에 들어올 수 있다 — 실측 2건: "OR PLAN TO IMPLEMENT CORRECTIVE ACTION IN
# RESPONSE TO AN OBSERVATION…"(양식 안내문), "Pursuant to Section 704(b) of the Federal Food,
# Drug and Cosmetic Act…"(법령 근거문). 공개 findings 에 이런 문장이 들어가면 지금의 침묵
# (0건)보다 나쁘다.
_FORM_BOILERPLATE_RE = re.compile(
    r"OR\s+PLAN\s+TO\s+IMPLEMENT\s+CORRECTIVE\s+ACTION"
    r"|PURSUANT\s+TO\s+SECTION\s+704"
    r"|SEE\s+REVERSE\s+OF\s+THIS\s+PAGE"
    r"|THIS\s+DOCUMENT\s+LISTS\s+OBSERVATIONS\s+MADE"
    r"|DURING\s+AN\s+INSPECTION\s+OF\s+YOUR"
    r"|FORM\s+FDA\s+483"
    r"|EMPLOYEE\(S\)\s+SIGNATURE"
    r"|ANNOTATIONS?\s+TO\s+OBSERVATIONS?"
    r"|ADD\s+CONTINUATION\s+PAGE"
    r"|DEPARTMENT\s+OF\s+HEALTH\s+AND\s+HUMAN\s+SERVICES"
    r"|INSPECTIONAL\s+OBSERVATIONS?\s*$"
    r"|NAME\s+AND\s+TITLE\s+OF\s+INDIVIDUAL"
    # 양식 뒷면 안내문(실측 192341) — "To assist firms inspected in complying with the Acts
    # and regulations enforced by the Food and Drug Administration…"
    r"|TO\s+ASSIST\s+FIRMS\s+INSPECTED\s+IN\s+COMPLYING"
    # OCR 붙음·갈라짐 꼴(`Toassist` · `Pursuant te` · `P ursuant`) — 위 두 줄이 놓친다(2026-11-13).
    r"|" + _FORM_NOTICE_PATTERN,
    re.I,
)

# 단어가 조각난 OCR 을 잡는 지표. `_text_corruption_ratio` 는 replacement/control 문자만 세기
# 때문에 "Thl ttiliv director failed to ass~re" · "pr eve ntion" 같은 **문자 단위 깨짐**을
# 0.0 으로 통과시킨다(실측). 토큰 단위로 다시 센다.
# ★기호 판정은 앞뒤 문장부호를 떼어 낸 **단어 속**에서만 한다 — 토큰 원문에 그대로 걸면
# "Consolidation:" 같은 정상 어미 콜론까지 깨짐으로 세어 멀쩡한 표제를 버린다(실측).
# `!`·`:`·`;` 를 포함하는 이유: OCR 이 글자를 이들로 바꿔 단어 안에 심는다
# ("perfonned for th:1!!!!l!!!Isolators" 실측).
_GARBLE_SYMBOL_RE = re.compile(r"[A-Za-z][~^|\\{}<>_!:;*#]|[~^|\\{}<>_!:;*#][A-Za-z]")
_ALPHA_WITH_DIGIT_RE = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9]+$")
# [2026-11-07] 대문자 접두 + 숫자 꼴은 OCR 깨짐이 아니라 **제품·문서 코드**다 — "V116(Capvaxive)"
# "PR1257198" "QN201223715". OCR 오독은 소문자와 숫자가 섞인다("th1s" "experimentaf" "l0t").
# 이 꼴까지 깨짐으로 세면 코드가 들어간 멀쩡한 표제가 통째로 기각된다(실측 fda483-195404).
_PRODUCT_CODE_RE = re.compile(r"^[A-Z]{1,5}-?\d{2,}[A-Z]?$")
# 실측 튜닝(49문서 표본): 0.10 이면 "Thl ttiliv director failed to ass~re"(1/12=0.083)가
# 통과했다. 0.08 로 내리면 그 표제는 걸리고, 회수된 정상 표제 7건은 전부 0.0 이라 무영향이다.
FDA483_DEFICIENCY_GARBLE_MAX = 0.08
# ⑤(번호 없는 단일 관찰) 표제의 최소 길이. 번호라는 구조적 근거가 없는 경로라 한두 단어
# 짜리 조각은 문장으로 보지 않는다. 실측 36건의 진짜 표제는 전부 40자를 넘었다.
FDA483_SINGLE_OBS_MIN_CHARS = 40
# FDA 483 페이지 하단 서명/양식 푸터 블록 시작 마커. 스캔 OCR 이 이 블록의 텍스트를 자주
# 깨뜨리고(EMPLOYEE(S)→EMPI..OYEE(S)/EMPLOYEE($), SIGNATURE→SIGNAT\JRE, FORM FDA 483→
# FORM FDA 4&3), 심지어 Observation 본문 자리로 흘려보내(본문을 통째로 대체) 서명블록이
# detail 로 들어온다(2026-07 Mixlab Obs2·5 실측 결함). 옛 정규식은 ① `EMPLOYEE\(S\)\b` 의
# 후행 `\b` 가 `)` 뒤에서 성립하지 않아 이 마커를 아예 못 잡고 ② OCR 변형에 취약했다.
# [2026-07-12 Catalent Indiana 실측 추가결함] ③ OCR 이 "OYEE" 내부까지 깨뜨려(문자 대신
# 숫자/콜론 삽입: OYEE→OY1:E) 옛 `[A-Z.]{0,4}` 갭이 문자 클래스 밖(숫자·콜론·아포스트로피·
# 백슬래시)까지는 못 건너뛰었고, 그 앞에 붙는 낱자 노이즈("I EMPi.OY1:E($) SIGJ'IAl\lRE")도
# 미흡수였다 → EMP~OY~E 사이 갭 클래스를 `[A-Z0-9.:'\\]`로 넓히고 선행 고립 I/l 을 옵션으로
# 흡수한다. ④ Observation 별 "Add Continuation Page" 연속페이지 마커도 신규 추가.
# [2026-07-12 Catalent(2번째 483) obs#8 실측 추가결함] ⑤ OCR 이 "EMPLOYEE(S)" 를 여는 괄호
# `(` 까지 통째로 삼켜(EMPLOYEE(S)→EMPt..oYEECS), 여닫는 괄호 중 여는 쪽이 아예 사라짐)
# 옛 패턴의 `\s*\([S$]\)`(여는 괄호 필수)가 못 잡았다 → 첫 EMP 마커 전체를 "EMP 로 시작해
# OY 를 거쳐 마지막 ')' 로 끝나는 임의 잡음"으로 재정의(여는 괄호 유무 무관, 갭 클래스에
# 공백·괄호류까지 포함). 대문자 EMP 고정((?-i:EMP))은 그대로 유지해 소문자 산문
# ("our employees)" 등)은 여전히 오탐하지 않는다.
# 아래는 가장 이른 푸터 마커에서 잘라내며, EMPLOYEE(S)/($) 는 소문자 산문("employees were
# observed")과 달리 반드시 대문자 EMP 로 시작하므로 오탐 없이 서명블록 시작을 잡는다.
_FDA483_FOOTER_RE = re.compile(
    r"(?:\b[IlL]\s+)?(?-i:EMP)[A-Za-z0-9.:'\\ ]{0,6}?OY[A-Za-z0-9.:'\\ ]{0,5}?E"
    r"[A-Za-z0-9.:'()$\\]{0,4}?\)"
    #   EMPLOYEE(S) / EMPLOYEE($) / EMPI..OYEE(S) / "I EMPi.OY1:E($)"(2026-07 Catalent 실측)
    #   / "EMPt..oYEECS)"(2026-07-12 Catalent 2번째 483 obs#8 실측 — 여는 괄호 소실)
    r"|(?-i:EMP)\S{0,6}?OY"                      # 게이트(render._FOOTER_GARBAGE_RE)와 동일한
    #   느슨한 EMP..OY 마커. 위 ①패턴은 닫는 괄호 `)` 로 끝나야 하는데 OCR 이 그 자리를 쉼표로
    #   깨뜨리면("EMPLOYEE(S," — 2026-07-20 193490 obs#2 실측) 못 잡았다. 게이트는 잡고 수집기는
    #   못 잡는 비대칭이 곧 "발행 직전에야 터지는 차단"이므로 수집기를 게이트 수준으로 맞춘다.
    r"|(?-i:AMENDMENT)"                          # 483 양식 하단 개정 스탬프 — 서명블록 바로 위에
    #   찍히며, EMP/SIGNATURE/DATE ISSUED 가 OCR 로 완전히 파괴돼도(“Et,40LOYE£ SIS G•.,-.n,,~
    #   oi:.1e 1ssueo” / “EJ·.tP!.OYEE{S) Sa'.:;!l.\'ATI..RE OA"E SSUED” — 둘 다 실측) 이 토큰만은
    #   살아남는 관찰이 반복됐다(2026-07-20 193490 obs#1·#4 는 기존 마커 전부 실패). 대문자 고정 —
    #   산문의 소문자 "amendment"(규정 개정 언급)는 오탐하지 않는다.
    r"|(?-i:SIGNATURE|SIGJ)"                     # [2026-07-27] 게이트에는 있는데 수집기에만
    #   없던 마커. 스캔 OCR 원문에서 서명란이 "! a Mae SIGNATURE |" 형태로 detail 끝에 남았고
    #   (fda483-193759 obs#8 실측), 수집기가 못 자른 채 게이트가 잡아 **발행 직전에 브리프
    #   전체가 차단**됐다 — 바로 아래 EMP..OY 주석이 경고한 비대칭이 다른 토큰에서 재발한 것.
    #   두 정규식의 마커 집합을 맞춰 둔다(대문자 고정 — 산문 "signature" 는 오탐하지 않는다).
    r"|,\s*Investigator\b(?!\s+[A-Z][a-z])"      # 서명블록 직함(`<이름>, Investigator`).
    #   산문 "Specifically, Investigator <이름> noted…" 는 쉼표도 앞에 오므로 쉼표만으로는
    #   못 가른다 — 결정적 차이는 **뒤에 사람 이름이 오느냐**다. 게이트와 같은 조건.
    r"|\bSEE\s+REVERSE\b"
    r"|\bFORM\s+FDA\s*4"                         # FORM FDA 483 / FORM FDA 4&3
    r"|PREVIOUS[\s.]*EDITION"
    r"|\bINSPECTIONAL\s+OBSERVATIONS?\b"
    r"|\bDEPARTMENT\s+OF\s+HEAL(?:TH)?"
    r"|(?-i:OFFICE\s+ADDRESS)"                   # [2026-08-02] 페이지 머리말 블록의 **첫 줄**
    #   (`DISTRICT OFFICE ADDRESS AND PHONE NUMBER`). 관찰문이 페이지 경계를 넘으면 이 블록이
    #   문장 한가운데 삽입되는데, 블록 안의 다른 마커는 OCR 로 파괴돼 못 잡는 경우가 있다 —
    #   실측 88475 obs#2: "…purporting to be sterile are not / OFFICE ADDRESS ANO NUMSER /
    #   Dallas District Office / 4040 North Central Expressway…"("DEPARTMENT"가
    #   "OEPARTIIENT"로 깨져 위 마커가 실패). 이 토큰은 블록 맨 앞이라 더 이르게 자른다.
    #   대문자 고정 + 전 코퍼스 실측(137문서 중 46문서 112회) 결과 **전부 양식 라벨**이고
    #   산문 용례가 0이라 오탐면이 없다.
    # [2026-10-27] 10-26 호 OCR 복구분에서 위 마커를 전부 빠져나간 서명블록 3종 — 게이트
    #   (render._FOOTER_GARBAGE_RE)에도 같은 마커를 넣어 둘을 맞춘다. 발행분 실측 25관찰.
    #   ① 전자서명 스탬프 "Muna Algharibeh -S Digitally signed by Muna Algharibeh -S Date: …"
    #      — 스탬프 앞 서명자 이름(대문자 시작 토큰 ≤3개 + 선택적 `-S`)까지 함께 자른다.
    #      대소문자 고정이라 앞 문장의 소문자 끝("For example:")에서 멈추고, 대문자 D 로 시작하는
    #      스탬프만 잡아 산문 "…was digitally signed by the analyst" 는 오탐하지 않는다. 스탬프 뒤
    #      서명자 표기는 OCR 로 제각각이라(대문자 이름·소문자·`_ '`·줄바꿈 — 원문 실측) 조건을 두지 않는다.
    r"|(?-i:(?:[A-Z][A-Za-z.'\-]*\s+){0,3}(?:-S\s+)?Digitally\s+signed\s+by)"
    #   ② 양식 뒷면 법령 고지문 "The observations of objectionable conditions and practices
    #      listed on the front of this form are reported: 1. Pursuant to Section 704(b)…"
    r"|(?:The\s+)?observations\s+of\s+objectionable\s+conditions"
    r"|PURSUANT\s+TO\s+SECTION\s+704\s*\(b\)"
    #   ③ OCR 이 Y 를 V 로 읽은 EMPLOYEE(S) — "EMPLOVEE(S" (위 EMP..OY 마커가 OY 를 못 찾는다).
    #      대문자 고정 — 산문의 "employees" 는 오탐하지 않는다.
    #      [11-25] EMP 뒤 L 을 소문자 l 로 읽은 "EMPlOVEE{S)"(189485 6쪽)도 잡는다 — 못 잡으면 뒤의
    #      `INSPECTIONAL OBSERVATIONS` 가 쪽 경계 시작이 돼 서명자 블록이 상세 본문에 남았다.
    r"|(?-i:EMP[A-Za-z.]{0,3}O[VY]EE?\s*[({\[]?[S$5])"
    #   ④ [2026-10-27] 연속 기재 양식(Continuation Sheet) 마지막 줄 "*DATES OF INSPECTION
    #      1/21/2026(Wed), … <실사관 이름>" — 발행분 42관찰의 detail 끝에 실사일 나열과 서명자
    #      이름이 그대로 실렸다. 대문자 고정이고 괄호 없는 "DATES" 만 잡는다 — 페이지 머리말 칸
    #      이름 "DATE(S) OF INSPECTION" 은 관찰 중간 쪽 경계에도 찍히므로 여기서 자르면 다음
    #      쪽으로 이어지는 본문이 잘린다. 산문 끝에 붙은 "Dates of inspection: June 12, …"
    #      (fda483-193759 obs#8 실측)은 콜론을 요구해 산문의 "dates of inspection" 언급과 가른다.
    r"|(?-i:[*\"]?\s*DATES\s+OF\s+INSPECTION)|Dates\s+of\s+inspection\s*:"
    r"|\bDATE\s+ISSUED\b"
    r"|\bPAGE\s+\d+\s+OF\s+\d+\b"
    r"|\bAdd\s+Continuation\s+Page\b",           # Observation 별 연속페이지 마커(2026-07-12 실측)
    re.I,
)
_BOILERPLATE_RE = _FDA483_FOOTER_RE  # 후방호환 별칭(옛 이름 참조 안전)

# [11-26] 맨 `SIGNATURE` 표지는 산문 표제와 겹친다 — "ELECTRONIC RECORDS AND ELECTRONIC SIGNATURES"(Part 11
# 관찰 소제목, 실측 193583 EIR 본문). 관찰 안에 이 표제가 오면 첫 표지에서 자르는 규칙이 그 뒤 문장을 지웠다
# (저장 단계 절단). 다른 양식 표지가 곁에 없는 **맨 SIGNATURE** 이고 뒤에 산문이 이어지면(산문 낱말 2개 초과,
# 판독 변형 서명란과 같은 기준 `grm_findings.FDA483_SIGNER_TAIL_MAX_PROSE`) 자르는 자리로 보지 않는다.
# 진짜 서명란은 EMPLOYEE(S)·SEE REVERSE·DATE ISSUED 같은 다른 표지가 함께 있거나 뒤가 이름·날짜뿐이라 그대로 잘린다.
_BARE_SIGNATURE_RE = re.compile(r"(?-i:SIGNATURE|SIGJ)")
_FOOTER_NEIGHBOR_WINDOW = 200


# [2026-12-24] 관찰 글 속의 기관·문서 이름은 양식 줄이 아니다 — `…by the Kansas Department of Health and
# Environment`(91871)·`…on the previous FDA-483, Inspectional Observations, dated 12/07/2015`(107324)에서 상세가 잘렸다.
def _is_form_word_in_prose(text: str, m: "re.Match[str]") -> bool:
    word = m.group(0)
    if word == word.upper():
        return False
    before, after = text[max(0, m.start() - 60):m.start()], text[m.end():m.end() + 40]
    if re.match(r"department\b", word, re.I):          # 양식의 부처 이름은 `… and Human Services` 로 이어진다
        return (not re.match(r"\w*\s*(?:and|&)\s*hum", after, re.I)
                and bool(re.search(r"\b(?:the|by|of|from|to|with)\s+(?:[A-Z][a-z]+\s+){0,3}$", before)))
    if re.match(r"inspectional\b", word, re.I):
        return bool(re.search(r"483\W{0,4}$", before) and re.match(r"\W{0,3}(?:dated|issued)\b", after))
    return False


def _footer_cut(text: str, pos: int = 0, endpos: int | None = None) -> "re.Match[str] | None":
    """`_FDA483_FOOTER_RE.search` 와 같되, 산문 표제의 맨 SIGNATURE 와 글 속의 기관·문서 이름은 건너뛴다(순수 함수)."""
    end = len(text) if endpos is None else endpos
    for m in _FDA483_FOOTER_RE.finditer(text, pos, end):
        if _is_form_word_in_prose(text, m):
            continue
        if not _BARE_SIGNATURE_RE.fullmatch(m.group(0)):
            return m
        lo, hi = max(0, m.start() - _FOOTER_NEIGHBOR_WINDOW), min(len(text), m.end() + _FOOTER_NEIGHBOR_WINDOW)
        others = [x for x in _FDA483_FOOTER_RE.finditer(text, lo, hi) if not _BARE_SIGNATURE_RE.fullmatch(x.group(0))]
        if gf.fda483_bare_signature_is_prose(text, m.end(), other_marker_near=bool(others), endpos=end):
            continue
        return m
    return None
# 위 EMPLOYEE 마커가 선행 고립 I/l 을 흡수하지 못하는 잔여 경우를 대비한 안전망(가벼운 후처리).
# 실제 산문에서 문장이 고립된 단일 I/l 로 끝나는 경우는 사실상 없어(대명사 "I"는 문장 중간),
# 오탐 위험 없이 절단 후 남은 낱자 잔재만 제거한다.
_TRAILING_STRAY_LETTER_RE = re.compile(r"\s+[IlL]$")

# ── [표제 선행 잡음 2026-08-01] 관찰 표제 **앞**에 붙는 OCR/양식 파편 ──────────
# 위 `_TRAILING_STRAY_LETTER_RE` 의 앞쪽 짝. 스캔 483 을 OCR 하면 표 테두리·페이지
# 괘선·글머리 기호가 본문 첫 글자 앞에 남는다(라이브 실측 106건):
#   "| There is a failure…" · "_ |Procedures describing…" · "· • ·· The Quality Unit…"
#   "!· ; There is a lack of…" · "— Equipment and utensils…" · ")* * * Specifically,…"
# 내용은 멀쩡한데 앞 2~6자만 잡음이라, 버릴 게 아니라 **떼어내면** 된다.
#
# 여는따옴표·여는괄호는 남긴다 — 실제 표제가 인용/괄호로 시작할 수 있다.
# ★`<` 도 반드시 남긴다: FDA 마스킹 표기 `<Redacted B4>` 가 표제 첫 글자인 경우가 있어
#   (실측 153584 "…<Redacted B4> testing to the <Redacted B4> was not performed.")
#   떼면 멀쩡한 표기가 깨진다 — 첫 측정에서 실제로 밟은 오탐이다.
_LEADING_SYMBOL_NOISE_RE = re.compile(r'^[^A-Za-z0-9"\'(<]+')
# 하위항목 마커·낱자 잔재("i The quality control unit…", "b. Written procedures…").
# 관사 "A"/"a" 와 대명사 "I" 는 진짜 문장 시작일 수 있어 **제외**한다 — 소문자 낱자가
# 대문자로 시작하는 다음 낱말 앞에 홀로 선 경우만 잡는다.
_LEADING_STRAY_LETTER_RE = re.compile(r"^(?!a\b)[b-z][.)]?\s+(?=[A-Z])")
# 양식 항목 라벨(`Item #1` · `ITEM 2.` · `Item No. 3`) — 표제가 아니라 번호칸이다.
# 뒤에 **대문자로 시작하는 실제 문장**이 와야만 뗀다(단독 "Item 1" 은 건드리지 않는다).
_LEADING_ITEM_LABEL_RE = re.compile(r"^\s*ITEM\s*(?:NO\.?\s*)?[#.:]?\s*\d{1,2}\s*[.):\-]?\s+(?=[A-Z])",
                                    re.I)
# 안전 상한 — 이보다 많이 깎이면 잡음 제거가 아니라 내용 절단이다(원본을 그대로 둔다).
FDA483_LEADING_NOISE_MAX_STRIP = 12
_DETAIL_MIN_ALPHA = 25  # 'Specifically,' 뒤 실질 내용이 이보다 적으면 detail 을 비운다
# `OBSERVATION N` 이 표제가 아니라 본문 속 상호참조인지 가리는 신호(→ _select_observation_anchors).
# 앵커 **앞** 문맥: "...Please refer to" / "see" / "per" 로 끝나면 참조다. 중간에 다른 참조가
# 끼는 실측 형태("Please refer to OBSERVATlON 2 and" — OCR 로 깨진 것은 앵커로 안 잡힌다)까지
# 흡수하도록 참조 대상 나열을 옵션으로 둔다.
_XREF_LOOKBEHIND = 60
# ★[대문자 SEE 오판 수리 2026-08-25] `see`·`per` 는 짧아서 **양식 인쇄물에도 나온다.** 483
# 페이지 하단 서명란("EMPLOYEE(S) SIGNATURE … SEE REVERSE OF THIS PAGE")이 OCR 로 깨지면
# 앵커 바로 앞이 대문자 `SEE` 로 끝나고, 그 뒤 진짜 관찰 표제가 상호참조로 오판돼 통째로
# 버려졌다(실측: 193455 관찰 2 · 193886 관찰 7 — before 가 각각
# `"…EMPi.OY1:E($) SIGJ'IAl\lRE /I SEE"` · `"…| a a raw material … | SEE"`).
# 산문 속 참조는 소문자이거나 문장 첫 글자만 대문자다("see Observation 3" / "Please refer to").
# 그래서 **전부 대문자인 `SEE`/`PER` 는 참조로 보지 않는다** — `refer to` 계열은 양식 인쇄물에
# 나오지 않으므로 대소문자 무관하게 종전대로 잡는다. 원래 사고(193490 "Please refer to
# Observation 3.")는 소문자라 그대로 걸리고, 그마저 실패해도 ②(뒤따르는 실질 문장 없음)가
# 같은 항목을 잡는 2겹이다.
_XREF_PREFIX_RE = re.compile(
    r"(?:refer(?:red|ring)?\s+to|see|per)\s*"
    r"(?:OBSERVAT\w*\s*\d*\s*(?:and|,|&)?\s*)*$",
    re.I,
)
# 양식 인쇄물 잔재 = 참조어가 **전부 대문자**인 경우("… SIGNATURE /I SEE"). `refer to` 계열은
# 양식에 나오지 않으므로 이 예외의 대상이 아니다(대소문자 무관 종전 동작 유지).
_XREF_FORMPRINT_RE = re.compile(
    r"\b(?:SEE|PER)\s*(?:OBSERVAT\w*\s*\d*\s*(?:and|,|&)?\s*)*$")
_HEADING_MIN_ALPHA = 6   # 표제 뒤 첫 문장의 최소 알파벳 수(참조문 잔재 '.' 는 0)
# ★[③규칙 OCR 오독 수리 2026-08-25] ③("뒤따르는 첫 문장이 소문자로 시작")은 **문장 중간에 낀
# 참조**를 잡으려는 규칙이다(193583: "…the Form FDA 483, OBSERVATION 1 and the Discussion
# Items…" — before 가 쉼표로 끝나고 뒤가 소문자 연결어). 그런데 스캔본에서는 진짜 표제 뒤
# 첫 글자를 OCR 이 오독해 소문자가 되기도 한다(실측 193759 관찰 7: "Facility" → "eacitity",
# 앞에 표 문자 `|` 까지 붙었다). 둘을 가르는 신호는 **앵커 앞이 문장 경계인가**다 —
# 진짜 표제는 앞 문장이 끝난 뒤 줄을 바꿔 시작하고("…the floor.\n"), 문장 속 참조는 문장이
# 안 끝난 채 이어진다("…FDA 483, "). 문장 경계 뒤라면 소문자여도 표제로 본다.
_SENTENCE_BOUNDARY_RE = re.compile(r"[.!?:]\s*$|\n\s*$")
_BAD_CHAR_RE = re.compile(r"[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f]")

# \u2500\u2500 [PDF \ub9ac\uac00\ucc98 \ubcf5\uc6d0 2026-07-20] \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
# 483 PDF \ub294 \uc11c\ube0c\uc14b \ud3f0\ud2b8\ub97c \uc4f0\ub294 \uacbd\uc6b0\uac00 \uc788\uc5b4 \ud14d\uc2a4\ud2b8\uce35\uc5d0\uc11c \ud569\uc790(ligature)\uac00 **\uc5c9\ub6b1\ud55c \uc720\ub2c8\ucf54\ub4dc
# \ubb38\uc790**\ub85c \ub098\uc628\ub2e4. \uc2e4\uce21(193570): "ini\u019fal receipt of the informa\u019fon" \u00b7 "wri\u01a9en procedures" \u00b7
# "Speci\ufb01cally" \u00b7 "iden\u019f\ufb01ed". U+019F=ti \u00b7 U+01A9=tt \u00b7 U+FB01=fi.
# \uc804\ubd80 **\uc815\uc0c1 \uc720\ub2c8\ucf54\ub4dc \ubb38\uc790**\ub77c `_text_corruption_ratio`(replacement/control \ubb38\uc790 \uae30\ubc18)\uc5d0
# \uac78\ub9ac\uc9c0 \uc54a\ub294\ub2e4 \u2014 \uae68\uc9d0 \ud310\uc815\uc744 \ud1b5\uacfc\ud574 \uadf8\ub300\ub85c \ubc1c\ud589\ub420 \uc218 \uc788\ub294 \uce68\ubb35 \uacb0\ud568\uc774\ub2e4.
# NFKC \ub97c \uc4f0\uc9c0 \uc54a\ub294 \uc774\uc720: \ud45c\uc900 \ud569\uc790 \ube14\ub85d(U+FB0x)\ub9cc \ud480\uace0 U+019F/U+01A9 \ub294 \uadf8\ub300\ub85c \ub450\uba74\uc11c
# \ub2e4\ub978 \uae30\ud638\ub294 \uc608\uc0c1 \ubc16\uc73c\ub85c \ubc14\uafbc\ub2e4. \uc2e4\uce21\ub41c \ubb38\uc790\ub9cc \uba85\uc2dc \ub9e4\ud551\ud55c\ub2e4(\uacb0\uc815\ub860\u00b7\uac80\uc99d \uac00\ub2a5).
_PDF_LIGATURES = {
    "\u019f": "ti",   # \uc11c\ube0c\uc14b \ud3f0\ud2b8\uc758 ti \ud569\uc790
    "\u01a9": "tt",   # tt \ud569\uc790
    "\u0296": "",     # \uae00\uba38\ub9ac \uae30\ud638 \uc794\uc7ac
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl",
    "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
}
_PDF_LIGATURE_RE = re.compile("[" + "".join(_PDF_LIGATURES) + "]")


def normalize_pdf_ligatures(text: str) -> str:
    """PDF \uc11c\ube0c\uc14b \ud3f0\ud2b8\uac00 \ub0a8\uae34 \ud569\uc790 \ubb38\uc790\ub97c \uc6d0\ub798 \uc54c\ud30c\ubcb3\uc73c\ub85c \ub418\ub3cc\ub9b0\ub2e4(\uc21c\uc218\u00b7\uacb0\uc815\ub860).

    \uc218\uc9d1 \uacbd\ub85c(`_fetch_fda483_pdf_text`)\uc640 \ud30c\uc11c(`_extract_483_observations_from_text`) \uc591\ucabd\uc5d0
    \uac74\ub2e4 \u2014 \ud30c\uc11c\uc5d0\ub3c4 \uac70\ub294 \uc774\uc720\ub294 **\uc774\ubbf8 \ucee4\ubc0b\ub41c `source_text`**(deep \ub378\ud0c0)\ub97c \uc870\ub9bd \uc2dc\uc810\uc5d0 \ub2e4\uc2dc
    \ud30c\uc2f1\ud560 \ub54c\ub3c4 \ubcf5\uc6d0\ub3fc\uc57c \ud558\uae30 \ub54c\ubb38\uc774\ub2e4(\ub0a1\uc740 \ud14d\uc2a4\ud2b8\ub97c \uc7ac\uc218\uc9d1 \uc5c6\uc774 \uace0\uce58\ub294 \uc720\uc77c\ud55c \uc9c0\uc810).
    """
    if not text:
        return text
    return _PDF_LIGATURE_RE.sub(lambda m: _PDF_LIGATURES[m.group(0)], text)


def _strip(value: Any) -> str:
    """HTML 태그 제거 + 엔티티 복원 + 공백 정규화(셀/필드 값 정리, 순수 함수).

    엔티티 복원이 필수인 이유(2026-07-16 실측): 이 함수의 입력은 전부 JSON 문자열이다
    (`_json_norm_rows` 는 `.json` 필드, `_datatable_norm_rows` 는 DataTables `data` 셀).
    FDA 원본이 이미 escape 해서 내려준다 — 라이브 3079행 중 217셀에 `&amp;`(129)·
    `&#039;`(95)·`&quot;`(2) 가 실재한다. HTML 표 경로(`_html_norm_rows`)는 HTMLParser
    (convert_charrefs=True)가 이미 복원하므로 무관 — JSON 경로만 새던 구멍이다.

    순서 고정(태그 제거 → 복원 → 공백 축약):
      - 복원을 뒤에 두어야 `&lt;b&gt;` 가 태그로 오인돼 삭제되지 않고 리터럴로 남는다.
      - 공백 축약을 맨 뒤에 두어야 `&nbsp;`(\\xa0) 가 복원된 뒤 정규 공백으로 흡수된다.
    """
    text = _TAG_RE.sub(" ", str(value or ""))
    return re.sub(r"\s+", " ", _html_unescape(text)).strip()


def _observations_enabled() -> bool:
    return env_flag("ENABLE_FDA_483_OBSERVATIONS")


def _deep_enabled() -> bool:
    """[483 분석층 2026-07-02] `ENABLE_FDA_483_DEEP`(기본 off) — WL 의 `ENABLE_WL_BODY_FULL`
    동형. on 일 때만 483 PDF 전문(全文)을 raw 에 `fda483_body_full` 로 보존해 심층분석
    (deep_analysis) fan-out 입력으로 쓴다. `ENABLE_FDA_483_OBSERVATIONS`(결정론 상세)와 **독립** —
    deep off 여도 결정론 Observation 상세는 그대로 나오고, deep on 이어도 결정론 층은 불변.
    off(기본) 면 키 부재 → scaffold deep_analysis_ready=False → 골든/동작 완전 불변(활성=사람 게이트)."""
    return env_flag("ENABLE_FDA_483_DEEP")


def _ocr_enabled() -> bool:
    """[스캔 483 OCR 2026-07-27] `ENABLE_FDA_483_OCR` — **기본 on**.

    다른 483 플래그(observations/deep)와 달리 기본을 켜 둔다. 이 경로는 새 산출물을 만드는
    기능이 아니라 **이미 있어야 할 원문을 못 읽던 결손의 수리**이고, off 면 FOIA 483 의
    87%(실측)가 계속 "원문 없음"으로 발행되기 때문이다. tesseract 가 없는 환경에서는
    자동으로 무해하게 건너뛴다(상태코드 `scan-ocr-unavailable` — 없는 이유가 남는다).
    """
    return env_flag("ENABLE_FDA_483_OCR", default=True)


def _parse_mdy(raw: str) -> str:
    """MM/DD/YYYY → ISO(YYYY-MM-DD). 실패 시 ''."""
    m = _MDY_RE.search(raw or "")
    if not m:
        return ""
    try:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return ""


def _norm_record_type(text: str) -> str:
    """텍스트 → 정규화 Record Type({483, EIR}) 또는 ''(비대상).

    수집 경로는 `483` 만 사용한다. EIR 인식은 제외 회귀 테스트/레거시 방어용으로 유지한다.
    """
    t = (text or "").strip()
    if t == RECORD_TYPE_483:
        return RECORD_TYPE_483
    low = t.lower()
    if "establishment inspection report" in low or re.search(r"\beir\b", low):
        return RECORD_TYPE_EIR
    return ""


def _pdf_url(media_id: str) -> str:
    return f"{FDA_MEDIA_BASE}/media/{media_id}/download" if media_id else ""


# ── 제외 장부(intake_exclusion) 연결 ─────────────────────────────────────────────
# 483 을 버리는 지점 4곳(시설유형·수의·범위밖 시설/본문·Unrelated 도메인)이 흔적을 남긴다.
# 규칙 버전 = 위 판정 함수들이 읽는 키워드·정규식·함수의 AST 지문 — 규칙이 바뀌면 달라져
# 장부에 있던 문서도 다시 받아 다시 판정한다. `_GATE_ORDER_REV` 는 AST 로 안 잡히는 게이트
# 순서(_to_item 의 분기 구조)를 바꿀 때 사람이 올린다.
# rev 2 (2026-11-08): 시설 유형이 의약품이면 관련성 판정에서 업체명을 뺀다(Hankook Cosmetics).
# rev 3 (2026-12-23): 수의·cosmetic 낱말로 버리기 전에 의약품 483 인지 본다(keeps_483_with_*).
_GATE_ORDER_REV = "3"
_RULE_VERSION_CACHE: list[str] = []


def exclusion_rule_version() -> str:
    if not _RULE_VERSION_CACHE:
        _RULE_VERSION_CACHE.append(_xl.rule_fingerprint(
            ("is_out_of_scope_483", "is_out_of_scope_483_establishment", "compute_relevance",
             "is_pharma_establishment_483", "strip_483_form_boilerplate", "_kw_any", "QA_HARD_EXCLUDE_TERMS",
             "keeps_483_with_vet_words", "keeps_483_with_cosmetic_words"),
            ("collect_fda_483", "grm_taxonomy"), salt=_GATE_ORDER_REV))
    return _RULE_VERSION_CACHE[0]


# [2026-12-23] rev 3 은 **새로 올라오는 문서에만** 적용한다. 규칙이 바뀌면 장부의 과거 문서를 다시 받는 것이
# 기본이지만, 이번에는 그러면 승인받지 않은 옛 지적이 공개된다. 그래서 rev 3 이전 규칙이 버린 행은 묶어 둔다.
# 버전 값은 운영 장부에 있던 두 값 그대로다(12-23 조회 423행).
HELD_RULE_VERSIONS = ("d36557a68d4b", "81246542312a")
# 장부를 못 읽은 날에도 새지 않게, 이번 수정으로 판정이 달라질 수 있는 과거 문서는 번호로도 막는다.
# 승인된 번호는 여기서 빼고 장부 행을 풀어야 다시 받는다.
HELD_MEDIA_IDS = frozenset({
    "78237", "78240", "78243", "83439", "70781", "85920", "92457", "94841",
    "94873", "120739", "128779", "133607", "161629", "169800", "180074", "187071",
    "190646", "193555", "193556", "195343", "195383", "196227", "196228", "196230",
    "196475", "196529", "196587", "196614",
})


def prior_483_exclusion(document_id: str) -> _xl.KnownEntry | None:
    """이미 버린 문서라 PDF 를 다시 받지 않을 근거. 없으면 None(받아서 판정한다)."""
    ledger = _xl.LEDGER
    entry = (ledger.current_entry(SOURCE_FDA_483, document_id, exclusion_rule_version())
             or ledger.held_entry(SOURCE_FDA_483, document_id, HELD_RULE_VERSIONS))
    if entry is None and document_id.removeprefix("fda483-") in HELD_MEDIA_IDS:
        return _xl.KnownEntry(rule_version="", reason_code="", basis="")   # 장부에 쓸 근거는 없다
    return entry


def _record_483_exclusion(nrow: dict[str, str], reason: str, basis: str,
                          rule_version: str | None = None, detail: str = "") -> None:
    """`rule_version` 은 묶어 둔 옛 행의 '마지막 본 날' 갱신용 — 옛 버전을 그대로 되돌려 적는다."""
    media_id = nrow.get("media_id", "")
    if not media_id:
        return
    est = nrow.get("establishment_type", "")
    if not detail and reason == "out_of_scope_type":   # 목록의 유형만으로 버렸으니 근거도 목록에 있다
        detail = ", ".join(out_of_scope_483_terms(est))
    _xl.record(source=SOURCE_FDA_483, document_id=f"fda483-{media_id}",
               official_url=_pdf_url(media_id), title=nrow.get("company", ""),
               published_date=_parse_mdy(nrow.get("publish_date", "")),
               reason_code=reason, basis=basis,
               rule_version=exclusion_rule_version() if rule_version is None else rule_version,
               establishment_type=est, rule_detail=detail)


def _matched_terms(text: str, terms: list[str]) -> str:
    return ", ".join(t for t in terms if _kw_any(text, [t]))


def _media_id_from(cell_html: str) -> str:
    """레코드의 483 PDF media id = /media/<id>/download href 의 <id>(안정 dedup·PDF 키).

    주의: JSON 의 node 'mid' 필드는 media id 와 다른 번호(신규 레코드에서 불일치) — href 만 신뢰.
    """
    m = _MEDIA_RE.search(cell_html or "")
    return m.group(1) if m else ""


# ── 정규화 행 dict 스키마(JSON·HTML 공통) ───────────────────────────────────────
#   {record_date, company, fei, record_type, media_id, state, country, publish_date}
def _json_norm_rows(data: list[Any]) -> list[dict[str, str]]:
    """전수 JSON(list[dict]) → 정규화 행. 2차 백본(_fetch_legacy_json_rows)이 사용한다."""
    rows: list[dict[str, str]] = []
    for r in data:
        if not isinstance(r, dict):
            continue
        rt_cell = str(r.get("field_foia_record_type_1", ""))
        record_type = _norm_record_type(_strip(r.get("field_foia_record_type")) or _strip(rt_cell))
        if not record_type:
            continue
        media_id = _media_id_from(rt_cell)
        if not media_id:
            continue
        rows.append({
            "record_date": _strip(r.get("field_record_date")),
            "company": _strip(r.get("field_company_name_1")),
            "fei": _strip(r.get("field_fein")),
            "record_type": record_type,
            "media_id": media_id,
            "state": _strip(r.get("field_state_1")),
            "country": "",                 # JSON 무 — HTML map 으로 보강
            "establishment_type": _strip(r.get("field_establishment_type_1")),
            "publish_date": _strip(r.get("field_publish_date")),
        })
    return rows


def _cell(cols: list[str], i: int) -> tuple[str, str]:
    """_FDAWLTableParser 셀('text|HREF:href') → (text, href). 범위 밖이면 ('', '')."""
    if i >= len(cols):
        return "", ""
    raw = cols[i]
    if "|HREF:" in raw:
        text, href = raw.split("|HREF:", 1)
        return text.strip(), href.strip()
    return raw.strip(), ""


def _html_norm_rows(html_text: str) -> tuple[list[dict[str, str]], int]:
    """HTML 표 → 정규화 행(483 만) + 데이터행 총수(sentinel 용). Country 컬럼 보존."""
    parser = _FDAWLTableParser()
    parser.feed(html_text)
    rows: list[dict[str, str]] = []
    data_row_count = 0
    for raw_row in parser.rows:
        cols = raw_row.get("_cols", [])
        if len(cols) < _MIN_COLS:
            continue
        date_text, _ = _cell(cols, _COL_RECORD_DATE)
        if not _MDY_RE.search(date_text):     # 헤더/비데이터 행 배제
            continue
        data_row_count += 1
        rtype_text, href = _cell(cols, _COL_RECORD_TYPE)
        record_type = _norm_record_type(rtype_text)
        if record_type != RECORD_TYPE_483:
            continue
        media_id = _media_id_from(href)
        if not media_id:
            continue
        company, _ = _cell(cols, _COL_COMPANY)
        fei, _ = _cell(cols, _COL_FEI)
        state, _ = _cell(cols, _COL_STATE)
        country, _ = _cell(cols, _COL_COUNTRY)
        establishment, _ = _cell(cols, _COL_ESTABLISHMENT)
        publish, _ = _cell(cols, _COL_PUBLISH_DATE)
        rows.append({
            "record_date": date_text,
            "company": company,
            "fei": fei,
            "record_type": record_type,
            "media_id": media_id,
            "state": state,
            "country": country,
            "establishment_type": establishment,
            "publish_date": publish,
        })
    return rows, data_row_count


def _datatable_norm_rows(data_rows: list[Any]) -> list[dict[str, str]]:
    """DataTables AJAX `data` 배열 → 정규화 행(483 만)."""
    rows: list[dict[str, str]] = []
    for raw in data_rows:
        if not isinstance(raw, list) or len(raw) < _MIN_COLS:
            continue
        record_type = _norm_record_type(_strip(raw[_COL_RECORD_TYPE]))
        if record_type != RECORD_TYPE_483:
            continue
        media_id = _media_id_from(str(raw[_COL_RECORD_TYPE]))
        if not media_id:
            continue
        rows.append({
            "record_date": _strip(raw[_COL_RECORD_DATE]),
            "company": _strip(raw[_COL_COMPANY]),
            "fei": _strip(raw[_COL_FEI]),
            "record_type": record_type,
            "media_id": media_id,
            "state": _strip(raw[_COL_STATE]),
            "country": _strip(raw[_COL_COUNTRY]),
            "establishment_type": _strip(raw[_COL_ESTABLISHMENT]),
            "publish_date": _strip(raw[_COL_PUBLISH_DATE]),
        })
    return rows


def _datatable_ajax_config(html_text: str) -> dict[str, Any] | None:
    """리딩룸 HTML 의 Drupal settings 에서 서버사이드 DataTables AJAX 설정을 추출."""
    m = _DRUPAL_SETTINGS_RE.search(html_text or "")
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
        if params.get("view_name") == "ora_foia_electronic_reading_room_solr":
            return {
                "url": urljoin(FDA_MEDIA_BASE, ajax.get("url") or DATATABLE_AJAX_PATH),
                "params": dict(params),
                "total_items": int(params.get("total_items") or 0),
            }
    return None


def _datatable_query(params: dict[str, Any], *, start: int, length: int, draw: int) -> dict[str, Any]:
    """DataTables 서버사이드 프로토콜 파라미터(필터=Record Type 483, Publish Date desc)."""
    out = dict(params)
    out.update({
        "draw": str(draw),
        "start": str(start),
        "length": str(length),
        "search[value]": "",
        "search[regex]": "false",
        "order[0][column]": str(_COL_PUBLISH_DATE),
        "order[0][dir]": "desc",
        "foia_record_type_name": RECORD_TYPE_483,
    })
    for i in range(9):
        out[f"columns[{i}][data]"] = str(i)
        out[f"columns[{i}][name]"] = ""
        out[f"columns[{i}][searchable]"] = "true"
        out[f"columns[{i}][orderable]"] = "true"
        out[f"columns[{i}][search][value]"] = ""
        out[f"columns[{i}][search][regex]"] = "false"
    return out


def _fetch_datatable_page(config: dict[str, Any], *, start: int, length: int, draw: int) -> dict[str, Any]:
    """현재 OII HTML 테이블의 서버사이드 페이지를 fetch. http_get_html 로 404도 retry/backoff."""
    params = _datatable_query(config["params"], start=start, length=length, draw=draw)
    url = config["url"] + "?" + urlencode(params)
    text = http_get_html(
        url, timeout=FDA_483_HTML_TIMEOUT, retries=HTTP_RETRIES,
        headers={
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": OII_READING_ROOM_URL,
            "X-Requested-With": "XMLHttpRequest",
        },
        label="FDA 483 DataTables",
    )
    data = json.loads(text)
    return data if isinstance(data, dict) else {}


def _fetch_legacy_json_rows() -> tuple[list[dict[str, str]], int]:
    """2차 백본: 전수 JSON fetch → (정규화 483 행, 전체 레코드 수). 실패 시 ([], 0).

    [2026-07-17 실측] 리딩룸 HTML 이 Akamai 봇매니저에 막힌 날에도 이 JSON 은 runner UA 로
    정상 응답하며 publish_date 전일까지의 전 레코드를 담는다(부활 확인 — 모듈 docstring 참조).
    `_json_norm_rows` 는 EIR 도 통과시키므로 여기서 483 만 남긴다(1·3차 백본과 동일 계약).
    """
    try:
        data = http_get_json(FDA_483_JSON_URL, timeout=FDA_483_JSON_TIMEOUT,
                             retries=HTTP_RETRIES)
    except FdaBotBlockError:
        raise
    except Exception as e:  # noqa: BLE001
        log("WARN", f"FDA 483 전수 JSON 백본 fetch 실패: {str(e)[:120]}")
        return [], 0
    if not isinstance(data, list):
        log("WARN", f"FDA 483 전수 JSON 백본 형식 이상(list 아님: {type(data).__name__})")
        return [], 0
    rows = [r for r in _json_norm_rows(data) if r["record_type"] == RECORD_TYPE_483]
    return rows, len(data)


def _fetch_html_rows(start_date: date | None = None) -> tuple[list[dict[str, str]], int, bool]:
    """백본 3단 fetch → (정규화 행, 데이터행 수, 부분 fallback 여부).

    1차 DataTables AJAX → 2차 전수 JSON → 3차 정적 HTML 10행. 부분 fallback 여부(True)는
    3차(정적 10행)와 **2차 JSON 동결(stale) 의심** — 2차 JSON 이 신선하면 전수라 degraded
    아님(WARN 로그로만 표면화). stale 판정: 윈도우 시작 이전에서 최신 publish 가 멈춘 경우
    (한번 사망했던 레거시 엔드포인트라 "살아있되 갱신 정지"가 현실 위험 — 침묵 누락 금지).
    사용 백본은 module 전역 `_LAST_BACKBONE` 에 기록(관측용).
    """
    global _LAST_BACKBONE
    static_rows: list[dict[str, str]] = []
    static_count = 0
    config = None
    try:
        html_text = http_get_html(OII_READING_ROOM_URL, timeout=FDA_483_HTML_TIMEOUT,
                                  retries=HTTP_RETRIES, label="FDA 483 HTML")
    except FdaBotBlockError:
        raise
    except Exception as e:  # noqa: BLE001
        log("WARN", f"FDA 483 HTML fetch 실패: {str(e)[:120]} — 전수 JSON 백본 시도")
    else:
        static_rows, static_count = _html_norm_rows(html_text)
        config = _datatable_ajax_config(html_text)
        if not config:
            log("WARN", "FDA 483 DataTables 설정 없음(봇차단/구조변경 의심) — 전수 JSON 백본 시도")

    if config:
        rows: list[dict[str, str]] = []
        total = 0
        capped = False
        try:
            for page in range(FDA_483_HTML_MAX_PAGES):
                start = page * FDA_483_HTML_PAGE_LENGTH
                data = _fetch_datatable_page(
                    config, start=start, length=FDA_483_HTML_PAGE_LENGTH, draw=page + 1)
                raw_rows = data.get("data") if isinstance(data.get("data"), list) else []
                total = int(data.get("recordsFiltered") or data.get("recordsTotal") or total or 0)
                page_rows = _datatable_norm_rows(raw_rows)
                rows.extend(page_rows)
                if not raw_rows or len(raw_rows) < FDA_483_HTML_PAGE_LENGTH:
                    break
                if start_date and page_rows:
                    dates = [_parse_mdy(r.get("publish_date", "")) for r in page_rows]
                    valid = [d for d in dates if d]
                    if valid and min(valid) < start_date.isoformat():
                        break
            else:   # 쪽 상한까지 갔는데 창 시작일에 닿지 않았다 — 부분 목록
                capped = True
        except FdaBotBlockError:
            raise
        except Exception as e:  # noqa: BLE001
            log("WARN", f"FDA 483 DataTables 페이지 fetch 실패: {str(e)[:160]} — "
                        "전수 JSON 백본 시도")
        else:
            if rows:
                _LAST_BACKBONE = BACKBONE_DATATABLES
                if capped:
                    log("WARN", f"FDA 483 DataTables 쪽 상한({FDA_483_HTML_MAX_PAGES}) — 부분 목록으로 표면화")
                return rows, total or len(rows), capped
            log("WARN", "FDA 483 DataTables 응답 483 행 0(이상) — 전수 JSON 백본 시도")

    json_rows, json_total = _fetch_legacy_json_rows()
    if json_rows:
        _LAST_BACKBONE = BACKBONE_LEGACY_JSON
        # 동결(stale) 가드: 최신 publish 가 윈도우 시작 이전 → 갱신 정지 의심. 행은 그대로
        # 쓰되 degraded=True 로 fda483-source-degraded warning 을 태워 완전성 리스크를
        # 표면화한다(진짜 발행 공백 주간이면 드문 무해 경보 — 침묵 누락보다 낫다).
        newest = max((p for p in (_parse_mdy(r["publish_date"]) for r in json_rows) if p),
                     default="")
        if start_date and newest and newest < start_date.isoformat():
            log("WARN", f"FDA 483 전수 JSON 백본 동결 의심 — 최신 publish {newest} < "
                        f"윈도우 시작 {start_date.isoformat()} → 부분 수집으로 표면화")
            return json_rows, json_total, True
        log("WARN", f"FDA 483 전수 JSON 백본으로 수집(전체 {json_total}레코드 중 483 "
                    f"{len(json_rows)}행·최신 publish {newest or '?'}) — "
                    "1차 DataTables 복구 시 자동 원복")
        return json_rows, json_total, False

    log("WARN", "FDA 483 전수 JSON 백본도 실패 — 정적 HTML 10행 fallback(부분 수집)")
    _LAST_BACKBONE = BACKBONE_STATIC_HTML
    return static_rows, static_count, True


def _extract_fda483_excerpt(text: str) -> str:
    """483 PDF 평탄화 텍스트 → 영문 관찰사항(findings) 구간 excerpt(없으면 '').

    표지/보일러플레이트가 아니라 결함(관찰사항)을 카드 컨텍스트("왜")로 올리기 위한 추출.
    앵커가 하나도 없으면 ''(빈 PDF/스캔본/구조 이질 → 호출부가 키 미기록·메타 카드 유지).
    """
    compact = re.sub(r"\s+", " ", text or "").strip()
    if not compact:
        return ""
    for pat in _FDA483_EXCERPT_PATTERNS:
        m = re.search(pat, compact, re.I)
        if m:
            return compact[m.start():][:FDA483_EXCERPT_MAX_CHARS].strip()
    return ""


# [2026-10-28] 483 양식 상용구 — 관련성 게이트 입력에서만 지운다(저장 excerpt·관찰 파서 불변).
# 뒷면 Section 704(b) 인용문("any food, drug, device, or cosmetic …")과 머리 체크박스 안내문
# ("… required 483 statement on page 1 for medical device observations.")은 모든 483 에
# 인쇄된다. OCR excerpt 에 섞이면 제외어 `cosmetic`·`medical device` 에 걸려 boost 2개 미만인
# 의약품 483 이 Unrelated 로 버려지고(Corixa·Linde 실측), 회수는 그걸 out-of-scope 로 찍었다.
# 뒷면 인용문은 ~1100자라 1500자 상한 안에서 끝("Secretary.")을 찾고, excerpt 절단으로 끝이
# 없으면 문자열 끝까지 지운다. 둘 다 아니면(OCR 훼손) 아래 구절 단위 패턴이 남은 조각을 지운다.
_FDA483_BOILERPLATE_RES = (
    re.compile(r"the observations of objectionable conditions and practices listed on the "
               r"front of this form.{0,1500}?(?:sent promptly to the secretary\.?\"?|$)", re.I),
    re.compile(r"use this check\s?box to generate", re.I),
    re.compile(r"(?:(?:the )?required 483 statement on page \S{1,3} )?"
               r"for medical device observations\.?", re.I),
    re.compile(r"(?:federal )?food,? drug,? (?:and|&) cosmetic act", re.I),
    re.compile(r"\bfd ?& ?c act\b", re.I),
    re.compile(r"food,? drug,? device,? (?:or|and) cosmetic", re.I),
)


def strip_483_form_boilerplate(text: str) -> str:
    """483 텍스트 → 양식 상용구를 지운 평탄화 텍스트(관련성 게이트 입력 전용)."""
    compact = re.sub(r"\s+", " ", text or "").strip()
    for pat in _FDA483_BOILERPLATE_RES:
        compact = pat.sub(" ", compact)
    return re.sub(r"\s+", " ", compact).strip()


def _fetch_fda483_pdf_text(pdf_url: str, max_chars: int | None = None) -> tuple[str, str]:
    """483 PDF fetch → 평탄화 텍스트. fetch 는 grm_common.http_get_bytes(404 포함 retry/backoff).

    ★길이 상한이 없다(`max_chars=None` 기본) — 이 글이 그대로 전문(`fda483_body_full`)으로 저장된다.
    공유 PDF 엔진의 옛 기본 상한(GMP용 12000)은 8쪽+ 483 의 뒤 Observation 을 잘라, 이 라이브 경로를 쓰는 **결정론
    Observation 추출**(ENABLE_FDA_483_OBSERVATIONS)과 **deep 전문 확보** 둘 다 앞 2~3건만 남기는
    절단 버그를 냈다. PR #57 이 public `_extract_483_observations` API 만 200000 으로 고치고 이
    라이브 경로(`_fetch_fda483_pdf_text`)는 12000 그대로 두었던 것을 보완한다. excerpt 경로도 이
    함수를 쓰지만 자체적으로 앵커 뒤 1500자만 다시 잘라 무해. GMP/WHO 는 각자 `_extract_pdf_text` 를 직접 호출해 무관.
    """
    _UNREAD_REASONS.clear()
    try:
        from collect_mfds_gmp_inspection import _extract_pdf_text
    except Exception as e:  # noqa: BLE001 — 임포트 실패도 graceful(키 미기록)
        return "", f"engine-missing:{type(e).__name__}"
    try:
        data = http_get_bytes(
            pdf_url, timeout=FDA483_EXCERPT_FETCH_TIMEOUT, retries=HTTP_RETRIES,
            headers={"Accept": "application/pdf"}, label="FDA 483 PDF",
        )
    except FdaBotBlockError:
        return "", FDA_BOT_BLOCK
    except RuntimeError as e:
        return "", f"fetch-fail:{str(e)[:120]}"
    text, status = _read_fda483_pdf_text(data, max_chars, _extract_pdf_text)
    if _force_ocr_enabled() and _ocr_enabled():
        return _forced_full_ocr(data, text, status, max_chars)
    if not text or _extract_483_observations_from_text(text):
        return text, status
    if not _ocr_enabled():
        _UNREAD_REASONS.add("ocr-off")
        return text, status
    # [전면 OCR 폴백 2026-10-28] 본문을 읽었는데 관찰이 0건이다. 실측(findings 0건 483 79건
    # 재현)에서 두 갈래가 확인됐다:
    #   · 표제(`OBSERVATION n`·지적 문장)는 **벡터 윤곽선**으로 찍혀 텍스트층에 없고, 리댁션
    #     오버레이 글자만 남은 PDF(106455·111291·161809 …) — 글자가 충분해 OCR 이 안 돈다.
    #   · 스캔본에 접근성 대체문구("redacted text"·"FDA Form page 2")나 깨진 내장 OCR 층만
    #     있는 PDF(102220·102644·162340 …) — 역시 "본문 있음"으로 통과한다.
    # 두 경우 모두 **쪽 전체를 렌더링해 OCR** 하면 관찰이 나온다(`_full_ocr_fallback`). 그 결과로
    # 관찰이 1건 이상 나올 때만 채택하고, 아니면 원래 텍스트를 그대로 돌려준다 — 지금 관찰이 나오는 문서는
    # 이 분기에 오지 않으므로 출력이 바뀌지 않는다(제어 흐름의 성질).
    return _full_ocr_fallback(data, text, status, max_chars)


def _read_fda483_pdf_text(
    data: bytes, max_chars: int | None, extract_pdf_text: Callable[..., tuple[str, str]],
) -> tuple[str, str]:
    """PDF bytes → 평탄화 텍스트(텍스트층, 필요하면 빈 쪽만 OCR). `_fetch_fda483_pdf_text` 본체."""
    text, status = extract_pdf_text(data, max_chars=max_chars)
    text = normalize_pdf_ligatures(text)           # [2026-07-20] 서브셋 폰트 합자 복원
    if not _needs_ocr(text):
        # [2026-11-12 섞인 PDF] 문서 전체로는 글자가 충분해도 **관찰 쪽 일부만 스캔 이미지**인
        # PDF 가 있다(실측 195468: 텍스트층 = 1쪽 + 뒷면, OBSERVATION 2~4 쪽은 이미지 → 관찰 1건만
        # 적재). 문서 단위 판정은 이걸 못 본다. 글자 없는 이미지 쪽이 하나라도 있으면 쪽 단위 OCR
        # (`_ocr_483_pdf_text` — 글자 있는 쪽은 그대로, 빈 쪽만 OCR)로 다시 읽는다. 결과가
        # 텍스트층보다 짧으면 버린다(축소 금지).
        if _ocr_enabled() and count_unread_image_pages(data) > 0:
            ocr_text, ocr_status = _ocr_483_pdf_text(data, max_chars=max_chars)
            ocr_text = normalize_pdf_ligatures(ocr_text) if ocr_text else ""
            if len(ocr_text) > len(text):
                return ocr_text, ocr_status
        return text, status
    # [스캔 483 OCR 폴백 2026-07-27] 텍스트층이 아예 없거나 뒷장 정형 고지문뿐이다 —
    # 관찰은 이미지 안에 있다. 페이지 단위 OCR 로 되살린다. 실패해도 기존 산출은 보존.
    ocr_text, ocr_status = _ocr_483_pdf_text(data, max_chars=max_chars)
    if ocr_text:
        return normalize_pdf_ligatures(ocr_text), ocr_status
    # OCR 이 못 살렸다 — 원래 텍스트가 고지문뿐이거나 **아예 비었다면** 그건 "본문 없음"
    # 이므로 사유를 OCR 실패 코드로 바꿔 하류에 정확히 알린다.
    #
    # ★`not text.strip()` 조건이 빠져 있어 사유가 통째로 버려졌다(2026-08-01 실측):
    #   텍스트층이 완전히 빈 스캔본은 `_is_notice_only("")` 가 False 라 이 줄이 원래
    #   status(`scan-no-text`)를 그대로 돌려줬고, `scan-ocr-budget`(예산 소진)·
    #   `scan-ocr-empty`(OCR 했으나 글자 0)·`scan-ocr-unavailable`(엔진 없음)이 전부
    #   `scan-no-text` 한 값으로 뭉개졌다. 그 결과 **"아직 시도 안 함"과 "시도했지만
    #   안 됨"이 구분되지 않았고**, `scan-no-text` 를 "엔진을 붙여도 결과가 같다"고 보고
    #   복구 대상에서 제외하는 `backfill_483_ocr_recovery.is_ocr_unavailable_row` 가
    #   예산 때문에 밀린 문서를 영구히 못 보게 만들었다(회수 실행 실측: 사유별 집계에
    #   scan-no-text 135 · scan-ocr-budget 42 로 갈렸는데 앞쪽에 예산 건이 섞여 있었다).
    #   [[부재 어휘]] 원칙 — "우리가 못 받았다"와 "원문에 없다"는 다른 말이어야 한다.
    if _is_notice_only(text) or not (text or "").strip():
        return "", ocr_status
    return text, status


def count_unread_image_pages(data: bytes) -> int:
    """텍스트층에 실질 글자가 없고 이미지가 있는 쪽 수(= OCR 해야 읽히는 쪽). 순수 판정(OCR 안 함).

    `_ocr_483_pdf_text_uncounted` 의 쪽 판정과 같은 규칙(반복 머리말 제외 후 `_is_substantive_text`).
    PDF 를 못 열면 0(종전 동작 유지)."""
    try:
        import fitz  # type: ignore[import-not-found]
        with fitz.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or doc.is_encrypted:
                return 0
            natives = [page.get_text("text") for page in doc]
            boilerplate = _repeated_lines(natives)
            return sum(1 for page, native in zip(doc, natives)
                       if not _is_substantive_text(native, boilerplate) and page.get_images(full=True))
    except Exception:  # noqa: BLE001 — 진단 실패가 수집을 멈추지 않는다
        return 0


def _is_notice_only(text: str) -> bool:
    """텍스트층이 483 마지막 장 정형 고지문뿐인가(= 본문은 스캔 이미지).

    관찰 앵커(`OBSERVATION n` / `WE OBSERVED`)가 하나도 없으면서 고지문 앵커만 있는 상태.
    이 판정이 없으면 1133자짜리 고지문 한 장이 `pdf-ok` 로 통과해 스캔본이 정상 PDF 로
    오분류된다(2026-07-27 실측 21건 — 디제스트 오발행의 직접 원인).
    """
    compact = re.sub(r"\s+", " ", text or "").strip()
    if not compact:
        return False
    if _OBS_RE.search(compact) or _WE_OBSERVED_RE.search(compact):
        return False
    return bool(_FDA483_NOTICE_RE.search(compact.lower()))


def _needs_ocr(text: str) -> bool:
    """OCR 폴백이 필요한가 — 텍스트층 부재·고지문 전용·**아티팩트 전용**(본문 이미지).

    세 번째 조건이 2026-08-02 추가분이다. 종전 두 조건은 "글자가 하나라도 있으면 본문이
    있다"고 가정했는데, FOIA 리댁션 주석만 실린 스캔본 32건이 그 가정을 깼다(7자짜리
    `(b) (4)` 문서까지 `pdf-ok` 로 통과해 OCR 을 한 번도 안 돌렸다).
    """
    if not _ocr_enabled():
        return False
    if not (text or "").strip():
        return True
    # 쪽 경계가 없는 평탄화 텍스트라 "줄 하나 = 덩어리 하나"로 세어 3회 이상 반복된 줄을 뺀다.
    boilerplate = _repeated_lines((text or "").splitlines())
    return _is_notice_only(text) or not _is_substantive_text(text, boilerplate)


def _ocr_483_pdf_text(data: bytes, max_chars: int | None = None) -> tuple[str, str]:
    """스캔 483 PDF → 페이지 단위 OCR 텍스트. 반환 (text, status).

    설계 원칙
      · **페이지 단위**로 본다 — 스캔 483 은 관찰 페이지만 이미지이고 마지막 장 고지문은
        텍스트다. 문서 단위 판정이 이 혼합 구조를 놓쳐 오분류를 냈다.
      · 텍스트가 있는 페이지는 **그대로 쓴다**(OCR 오인식을 이미 읽을 수 있는 글자에
        덧씌우지 않는다). 빈 페이지만 OCR.
      · 새 파이썬 의존성 0 — PyMuPDF 내장 OCR(`get_textpage_ocr`)만 쓴다. tesseract
        바이너리가 없으면 예외 → `scan-ocr-unavailable` 로 graceful degrade.
      · 비용 상한: 문서당 `FDA483_OCR_MAX_PAGES` 쪽까지만.

    status: `pdf-ok-ocr`(OCR 로 본문 확보) | `scan-ocr-unavailable`(엔진 없음) |
            `scan-ocr-empty`(OCR 했으나 글자 0) | `scan-ocr-budget`(예산 소진) |
            `pdf-parse-fail:<Err>`
    """
    text, status = _ocr_483_pdf_text_uncounted(data, max_chars)
    _record_ocr_outcome(status)
    _note_ocr_end(status)
    return text, status


def _ocr_483_pdf_text_uncounted(data: bytes, max_chars: int | None,
                                force_all: bool = False) -> tuple[str, str]:
    """실제 추출 본체. 반환 경로가 여섯 갈래라 **계수는 위 래퍼가 단독으로** 맡는다 —
    반환마다 카운터를 손으로 올리면 나중에 추가되는 경로가 반드시 하나 빠진다.

    `force_all` — 텍스트층이 있는 쪽도 OCR 한다(전면 OCR 폴백 전용, `_fetch_fda483_pdf_text`).
    벡터 윤곽선 표제는 이미지가 아니라서 이미지 유무로 거르지 않는다."""
    if _OCR_BUDGET["remaining"] <= 0:
        return "", "scan-ocr-budget"
    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        return "", "scan-ocr-unavailable:pymupdf"
    _ensure_tessdata_prefix()
    try:
        parts: list[str] = []
        ocr_pages = 0
        with fitz.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or doc.is_encrypted:
                return "", "pdf-encrypted"
            natives = [page.get_text("text") for page in doc]
            boilerplate = _repeated_lines(natives)     # 쪽마다 반복되는 머리말(위 주석)
            for page, native in zip(doc, natives):
                if not force_all and _is_substantive_text(native, boilerplate):
                    parts.append(native)
                    continue
                # ★여기가 32건을 실제로 막던 지점이다. 종전 조건은 `native.strip()` 이라
                #   `(b) (4)` 한 줄만 있어도 "글자 있음"으로 보고 건너뛰었다 — 175834 는
                #   15쪽 전부, 193692 는 4쪽 전부가 그렇게 통과했다. `_needs_ocr` 만 고치고
                #   여기를 두면 OCR 은 켜지되 **모든 페이지를 건너뛴다.**
                has_artifact_text = bool(native.strip())
                if not force_all and has_artifact_text and not page.get_images(full=True):
                    # 아티팩트뿐인데 이미지도 없다 = OCR 이 살릴 것이 없다. 예산을 쓰지
                    # 않고 원문을 그대로 둔다(종전 산출과 동일).
                    parts.append(native)
                    continue
                if ocr_pages >= FDA483_OCR_MAX_PAGES or _OCR_BUDGET["remaining"] <= 0:
                    _UNREAD_REASONS.add("page-cap" if ocr_pages >= FDA483_OCR_MAX_PAGES else "budget")
                    # ★예산이 없어 OCR 을 못 해도 **오늘의 산출을 줄이지는 않는다** —
                    #   종전에는 이 페이지가 위 분기에서 이미 append 됐었다.
                    if has_artifact_text:
                        parts.append(native)
                    continue
                ocr_pages += 1
                _OCR_BUDGET["remaining"] -= 1
                _OCR_BUDGET["used"] += 1
                tp = page.get_textpage_ocr(language="eng", dpi=FDA483_OCR_DPI,
                                           full=True, tessdata=_tessdata_dir())
                ocr_native = page.get_text("text", textpage=tp)
                # OCR 이 빈손이면 원문(아티팩트)이라도 보존 — 축소 금지 원칙.
                parts.append(ocr_native if ocr_native.strip() else native)
    except RuntimeError as e:
        # PyMuPDF 는 tesseract 미설치/tessdata 미탐지를 RuntimeError 로 던진다.
        return "", f"scan-ocr-unavailable:{str(e)[:80]}"
    except Exception as e:  # noqa: BLE001 — 어떤 실패도 수집을 멈추지 않는다
        return "", f"pdf-parse-fail:{type(e).__name__}"
    from collect_mfds_gmp_inspection import _normalize_extracted_text
    text = _normalize_extracted_text("\n".join(parts))
    if not text.strip():
        return "", "scan-ocr-empty"
    return text[:max_chars], "pdf-ok-ocr"


def _tessdata_dir() -> str:
    """tessdata 디렉터리 절대경로(못 찾으면 ''). TESSDATA_PREFIX 우선, 없으면 표준 위치 탐색.

    PyMuPDF 는 `TESSDATA_PREFIX` 가 없으면 OCR 을 거부한다. 러너·컨테이너마다 tesseract
    버전 디렉터리(`/usr/share/tesseract-ocr/5/tessdata` 등)가 달라 워크플로에 경로를
    하드코딩하면 조용히 깨진다 — 코드가 찾는다.
    """
    env = (os.environ.get("TESSDATA_PREFIX") or "").strip()
    if env and os.path.isdir(env):
        return env
    for cand in ("/usr/share/tesseract-ocr/5/tessdata",
                 "/usr/share/tesseract-ocr/4.00/tessdata",
                 "/usr/share/tesseract-ocr/tessdata",
                 "/usr/share/tessdata",
                 "/usr/local/share/tessdata"):
        if os.path.isdir(cand):
            return cand
    return ""


def _ensure_tessdata_prefix() -> None:
    """탐색한 tessdata 경로를 `TESSDATA_PREFIX` 로 심는다(미설정일 때만)."""
    if not (os.environ.get("TESSDATA_PREFIX") or "").strip():
        found = _tessdata_dir()
        if found:
            os.environ["TESSDATA_PREFIX"] = found


# 마지막 `_fetch_fda483_pdf_text` 가 **못 읽고 넘긴 쪽의 사유**. 판독이 모자라면 원래 글자층을 돌려주므로
# "다 읽었는데 없다"와 "예산·엔진·시간 때문에 덜 읽었다"가 반환값으로는 구분되지 않는다.
#   budget(쪽 예산 소진, 문서 중간 포함) · page-cap(문서당 상한) · page-error(쪽 판독 실패) · ocr-off · 그 밖은 OCR 상태코드
_UNREAD_REASONS: set[str] = set()


def unread_reasons() -> list[str]:
    """마지막 문서에서 덜 읽은 사유(정렬). 비어 있으면 끝까지 읽었다."""
    return sorted(_UNREAD_REASONS)


def _note_ocr_end(status: str) -> None:
    """OCR 이 통째로 실패한 상태코드를 사유로 남긴다. 쪽 단위로 빠진 것은 판독 고리가 직접 남긴다."""
    if status == "scan-ocr-budget":
        _UNREAD_REASONS.add("budget")
    elif status not in ("pdf-ok-ocr", "scan-ocr-empty"):
        _UNREAD_REASONS.add(status.split(":")[0])


def _full_ocr_fallback(data: bytes, text: str, status: str, max_chars: int | None) -> tuple[str, str]:
    """본문은 있는데 관찰 0건 → 모든 쪽을 렌더링해 다시 판독, 관찰이 나올 때만 채택한다.

    `_fetch_fda483_pdf_text` 의 마지막 단계(호출부가 "본문 있음·관찰 0건·OCR on"을 보장한다).
    지금 관찰이 나오는 문서는 여기 오지 않으므로 출력이 바뀌지 않는다. 관찰이 안 나오면 입력을
    그대로 돌려준다(산출을 줄이지 않는다).

    ★엔진은 apt `tesseract` **CLI** 가 우선이고, CLI 가 없을 때만 PyMuPDF 내장 엔진
      (`_ocr_483_pdf_text_uncounted(force_all=True)`, #1235 의 원래 경로)으로 같은 일을 한다.
      [2026-10-28 벤치마크 — docs/specs/FDA483_OCR_판독개선_벤치마크_2026-10-28.md] findings
      0건·본문 있음 47건을 수집 경로 그대로 재현했다. 같은 fast 모델·같은 DPI·같은 쪽수(159쪽)
      에서 CLI 는 28문서·관찰 92개, 내장 엔진은 26문서·87개를 냈다. 내장 엔진이 회수한 문서를
      CLI 가 잃은 것은 0건이고, 시간은 18% 짧았다(578s → 475s). 내장 경로는 페이지를 텍스트층으로
      재구성하며 단어 사이 공백을 자주 잃는다("ofthe"·"ofdrug") — 표제·번역·검색 품질에 직결된다.
    ★두 엔진을 **연달아** 돌리지 않는다 — CLI 가 0건인 문서에 내장 엔진을 다시 돌려도 회수
      문서가 늘지 않았고(벤치: CLI ⊇ 내장) 쪽 예산만 두 배로 쓴다.
    """
    _OCR_HEALTH["reocr_tried"] += 1
    _UNREAD_REASONS.clear()              # 모든 쪽을 처음부터 다시 읽는다 — 앞 단계의 빠진 쪽은 의미가 없다
    full_text, full_status = _reocr_483_pdf_text(data, max_chars)
    if is_ocr_engine_unavailable(full_status):
        full_text, full_status = _ocr_483_pdf_text_uncounted(data, max_chars, force_all=True)
    _note_ocr_end(full_status)
    full_text = normalize_pdf_ligatures(full_text)
    if full_text and _extract_483_observations_from_text(full_text):
        _record_ocr_outcome(full_status)
        _OCR_HEALTH["reocr_adopted"] += 1
        return full_text, full_status
    return text, status


def _forced_full_ocr(data: bytes, text: str, status: str, max_chars: int | None) -> tuple[str, str]:
    """`FDA483_FORCE_OCR` 경로 — 텍스트층을 무시하고 모든 쪽을 다시 판독한다(CLI 우선, 없으면 내장 엔진).

    채택 조건: 판독 결과가 비지 않고 관찰 수가 텍스트층보다 **줄지 않을 때**. 그렇지 않으면 원래 텍스트를
    그대로 돌려준다(산출을 줄이지 않는다). 운영 행 교체 여부는 이 함수가 아니라 회수 도구의 가드
    (named: 관찰 증가·표제 유지·본문 손실 차단, 공통: body_shrunk)가 그대로 정한다 — 강제 판독은 읽기만 바꾼다."""
    _OCR_HEALTH["reocr_tried"] += 1
    full_text, full_status = _reocr_483_pdf_text(data, max_chars)
    if is_ocr_engine_unavailable(full_status):
        full_text, full_status = _ocr_483_pdf_text_uncounted(data, max_chars, force_all=True)
    full_text = normalize_pdf_ligatures(full_text)
    _note_ocr_end(full_status)
    _LAST_FORCED_READ.update(text=full_text, status=full_status, adopted=False)
    if not full_text.strip():
        return text, status
    old_n = len(_extract_483_observations_from_text(text)) if text else 0
    if len(_extract_483_observations_from_text(full_text)) < old_n:
        return text, status
    _record_ocr_outcome(full_status)
    _OCR_HEALTH["reocr_adopted"] += 1
    _LAST_FORCED_READ["adopted"] = True
    return full_text, full_status


# [11-26] 마지막 강제 판독 결과 — 채택되지 않아도 사람 확인 자료로 남기기 위해 진단 덤프(dump_texts)가 읽는다.
# 수집·회수의 산출에는 쓰이지 않는다(읽기 전용 진단 상태). 191183: 강제 판독이 버려져 덤프에 글자층만 남았다.
_LAST_FORCED_READ: dict[str, Any] = {"text": "", "status": "", "adopted": False}


def reset_last_forced_read() -> None:
    _LAST_FORCED_READ.update(text="", status="", adopted=False)


def last_forced_read() -> dict[str, Any]:
    """직전 `_forced_full_ocr` 의 판독 전문·상태·채택 여부(없으면 text="")."""
    return dict(_LAST_FORCED_READ)


# tesseract CLI(fast)는 단어 끝 `l` 을 `!` 로 읽는 일이 잦다 — "quality contro! unit",
# "Michae! R. Shanks", "settle plate near Stopper bow!". 관찰 파서의 `_first_sentence` 는 `!` 를
# 문장 끝으로 보므로 표제가 거기서 잘린 채 공개 게이트를 통과했다(실측 191121 "…applicable to
# the quality contro!", 161809 "…critical utility used for the!"). 483 산문에는 느낌표가 쓰이지
# 않으므로, **글자 바로 뒤 `!` 다음에 소문자가 이어지는** 경우만(= 문장이 계속된다) 고친다:
# 앞 단어가 기능어면 `!` 를 지우고("the! manufacturing"), 아니면 `l` 로 바꾼다. CLI 출력에만 건다.
_CLI_BANG_RE = re.compile(r"([A-Za-z]+)!(?=\s*[a-z])")


def _repair_cli_bang(text: str) -> str:
    """CLI 판독 텍스트의 `l`→`!` 오독을 되돌린다(순수 함수)."""
    def _fix(m: re.Match[str]) -> str:
        word = m.group(1)
        return word if word.lower() in _FUNCTION_WORDS else word + "l"
    return _CLI_BANG_RE.sub(_fix, text or "")


def _reocr_483_pdf_text(data: bytes, max_chars: int | None) -> tuple[str, str]:
    """모든 쪽을 렌더링해 tesseract CLI 로 판독한다(텍스트층 무시). (text, status).

    전면 OCR 폴백(`force_all`)과 같은 이유로 이미지 유무로 거르지 않는다 — 표제가 벡터 윤곽선인
    쪽은 이미지가 아니다. `_ocr_483_pdf_text` 와 같은 OCR 페이지 예산(`_OCR_BUDGET`)·문서당
    상한을 쓴다 — 벽시계를 지키는 장치는 하나여야 한다. 예산·상한 밖 쪽은 원래 텍스트층을 쓴다.

    status: `pdf-ok-ocr` | `scan-ocr-budget` | `scan-ocr-unavailable:tesseract-cli` |
            `scan-ocr-empty` | `pdf-encrypted` | `pdf-parse-fail:<Err>`
    """
    if _OCR_BUDGET["remaining"] <= 0:
        return "", "scan-ocr-budget"
    exe = shutil.which("tesseract")
    if not exe:
        return "", "scan-ocr-unavailable:tesseract-cli"
    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        return "", "scan-ocr-unavailable:pymupdf"
    args = [exe, "stdin", "stdout", "-l", "eng", "--dpi", str(FDA483_OCR_DPI)]
    tessdata = _tessdata_dir()
    if tessdata:
        args += ["--tessdata-dir", tessdata]
    # apt tesseract 는 OpenMP 빌드다. 단일 스레드로 고정한다 — 다른 프로세스와 CPU 를 나눠
    # 쓰는 러너에서 OpenMP 스레드가 경합하면 쪽당 수 초가 수 분으로 늘어난다(실측).
    env = {**os.environ, "OMP_THREAD_LIMIT": os.environ.get("OMP_THREAD_LIMIT") or "1"}
    try:
        parts: list[str] = []
        ocr_pages = 0
        with fitz.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or doc.is_encrypted:
                return "", "pdf-encrypted"
            for page in doc:
                native = page.get_text("text")
                if ocr_pages >= FDA483_OCR_MAX_PAGES or _OCR_BUDGET["remaining"] <= 0:
                    _UNREAD_REASONS.add("page-cap" if ocr_pages >= FDA483_OCR_MAX_PAGES else "budget")
                    parts.append(native)
                    continue
                ocr_pages += 1
                _OCR_BUDGET["remaining"] -= 1
                _OCR_BUDGET["used"] += 1
                png = page.get_pixmap(dpi=FDA483_OCR_DPI, colorspace=fitz.csGRAY).tobytes("png")
                proc = subprocess.run(args, input=png, capture_output=True, env=env,
                                      timeout=FDA483_REOCR_PAGE_TIMEOUT, check=False)
                if proc.returncode:
                    _UNREAD_REASONS.add("page-error")
                ocr_native = _repair_cli_bang(proc.stdout.decode("utf-8", "replace"))
                parts.append(ocr_native if ocr_native.strip() else native)
    except Exception as e:  # noqa: BLE001 — 재판독 실패는 앞 단계 산출을 건드리지 않는다
        return "", f"pdf-parse-fail:{type(e).__name__}"
    if not ocr_pages:
        return "", "scan-ocr-budget"
    from collect_mfds_gmp_inspection import _normalize_extracted_text
    text = _normalize_extracted_text("\n".join(parts))
    if not text.strip():
        return "", "scan-ocr-empty"
    return text[:max_chars], "pdf-ok-ocr"


def _fetch_fda483_excerpt(pdf_url: str) -> tuple[str, str]:
    """483 PDF fetch → 영문 관찰사항 excerpt. 반환 (excerpt, status).

    status: 'ok' | 'no-excerpt' | 'fetch-fail:…' | PDF 엔진 status. 실패 시 excerpt='' →
    호출부가 raw_payload 에 키를 쓰지 않고 항목은 메타 카드로 유지(graceful degrade).
    P6 PDF 엔진(_extract_pdf_text) 재사용 — fetch 는 grm_common.http_get_bytes(공용 클라이언트).
    """
    text, status = _fetch_fda483_pdf_text(pdf_url)
    if not text:
        return "", status
    excerpt = _extract_fda483_excerpt(text)
    if not excerpt:
        return "", "no-excerpt"
    return excerpt, "ok"


# [OCR 판독 잡음 차단 2026-07-27] 관찰 표제로 인정할 최소 실질. 스캔본 OCR 이 들어오면서
# 페이지 여백의 잡음("/T" · "‘T" 같은 파편)이 `OBSERVATION n` 앵커 뒤에 걸려 **관찰 1건으로
# 발행되는** 사례가 소급 복구 표본에서 실측됐다(fda483-193759 obs 6 = "/T"). 표제는 문장이지
# 기호가 아니다 — 알파벳 실질이 이 수 미만이면 관찰로 세지 않는다. 기존 텍스트층 483 의
# 정상 표제는 전부 수십 자 이상이라 무영향(골든 불변).
FDA483_DEFICIENCY_MIN_ALPHA = 12
# 483 양식에서 관찰 목록이 끝나는 지점 — 이 뒤는 시정 약속 주석이지 관찰이 아니다.
# OCR 이 공백을 흘리는 경우가 있어 단어 사이 공백을 관대하게 둔다.
_ANNOTATIONS_RE = re.compile(r"\bAnnotations?\s+to\s+Observations?\b", re.I)


def _is_legible_deficiency(deficiency: str) -> bool:
    """이 문자열이 관찰 표제로 읽히는가 — 글자 실질 최소치 충족 여부(순수 함수).

    ASCII 가 아니라 **유니코드 글자**를 센다 — 483 표제는 영문이지만, 이 판정은 언어에
    의존하면 안 된다(한국어 표제가 들어오는 경로가 생기면 조용히 전건 탈락한다).
    현실 483 표제는 전부 수십 자 문장이고, 걸러내려는 대상은 1~3자 기호 파편이다.
    """
    return sum(1 for ch in (deficiency or "") if ch.isalpha()) >= FDA483_DEFICIENCY_MIN_ALPHA


# [양식 furniture 차단 2026-08-29] 관찰 표제는 **영문 산문**이지 양식 라벨·주소·로트줄이
# 아니다. 483 스캔본에서 페이지 푸터("EMPLOYEE(S) SIGNATURE / DATE ISSUED")·주소·날짜줄이
# `OBSERVATION n` 앵커 뒤에 걸려 관찰 1건으로 발행되는 사례가 라이브에서 실측됐다
# (fda483-193964 obs 2 = "EM!'I.O~SI S IGNATIJftf DATelMUED" — 진짜 obs 2 는 페이지 경계
# 너머에 있어 유실됐고, raw 의 관찰 번호가 1·2·3·4·**6** 으로 5번 결번이다).
#
# ★판정을 **기능어 유무**로 두는 이유 둘.
#   ① 푸터 문구는 OCR 이 문서마다 다르게 뭉갠다 — "EMPU>YEE(S) SIGMT\JRE" ·
#      "EMR.O'IEE(S) SIGNATURE OATEISSUEO" · "E~SIGW.TURE EMPLOVEE(SJ" · 위 obs 2.
#      같은 물리 문자열이 매번 달라지므로 축자 목록(_FORM_BOILERPLATE_RE)으로는 원리적으로
#      전수를 못 잡는다.
#   ② 기호 깨짐(_deficiency_garble)이 못 보는 계열이 따로 있다 — fda483-77278 의
#      "Matinaly Tnvesig iad FAY fe Vani wale yj gate, 422 2" 는 단어 속 기호 0 · 한 글자
#      조각 0 이라 그 게이트를 그대로 통과한다(단어 **모양**만 멀쩡하고 의미가 없다).
#   영문 산문은 기능어를 반드시 포함하고, 양식 라벨·주소·로트줄·OCR 무의미열은 포함하지
#   않는다 — 두 계열을 하나의 순수 신호로 함께 거른다.
#
# 실측(라이브 findings, FDA 483 전체 11,492행): 기능어 0개 = 185행이고 scope_status 별로
#   fragment 150 · non_pharma 26 · ok 9 다. 공개면에 남아 있던 ok 9 행은 **전부 관찰이
#   아니었다** — 양식 푸터 3 · 주소/날짜 2 · OCR 붕괴 2 · 제품 로트줄 1 · 문장 단편 1.
#   정밀도 9/9(오탈락 0). 기존 fragment 242행 중 150행이 이 신호를 공유해 교차 검증된다.
# ★임계값을 1 로 올리면 안 된다 — 기능어 1개 버킷(86행)에는 정상 표제가 다수 있다
#   ("Quality oversight is inadequate." · "Training practices are inadequate." ·
#    "Materials management is deficient."). 0 과 1 사이가 경계다.
#
# ★어휘는 두 무리다. 기능어만으로는 부족하다 — 관사·전치사 없이도 성립하는 정상 표제가
#   있다("Deficiency two concerns inadequate cleaning validation."). 483 표제는 **무언가가
#   미흡하다는 서술**이므로, 영문 글루가 없으면 결함 서술어가 대신 있다. 반대로 양식
#   furniture(서명란·주소·날짜·로트줄)는 **둘 다 없다** — 그게 판별선이다.
_FUNCTION_WORDS = frozenset((
    # ① 영문 글루
    "the", "of", "and", "are", "not", "is", "to", "in", "for", "that", "was", "were",
    "with", "a", "an", "by", "on", "as", "or", "be", "been", "have", "has", "had",
    "do", "does", "did", "no", "your", "you", "this", "these", "all", "at", "from",
    "it", "its", "there", "their", "each", "any",
    # ② 결함 서술어 — 글루 없는 표제를 살린다. 위 9행 furniture 에는 하나도 없다.
    "inadequate", "inadequately", "deficient", "deficiencies", "insufficient",
    "improper", "improperly", "incomplete", "failed", "failure", "fails",
    "lack", "lacks", "lacking", "concerns", "unable",
))

_NON_WORD_RE = re.compile(r"[^A-Za-z0-9]+")


def _has_function_word(deficiency: str) -> bool:
    """표제가 영문 산문인가 — 기능어를 하나라도 포함하는지(순수 함수).

    토큰화는 **관대하게** 한다. OCR 은 구두점을 흘리거나 덧붙이므로("procedures,are")
    영숫자 이외 문자를 전부 구분자로 보고 자른다 — 붙어 버린 기능어를 놓치지 않기 위해서다.
    """
    tokens = _NON_WORD_RE.split((deficiency or "").lower())
    return any(tok in _FUNCTION_WORDS for tok in tokens)


def _is_publishable_deficiency(deficiency: str) -> bool:
    """정상 경로 표제 게이트 — 글자 실질 하한 + 영문 산문 여부 + 서식 뒷면 안내문이 아님(순수 함수).

    ★2026-11-13 서식 안내문 검사(_FORM_NOTICE_RE)를 더했다 — '정상 경로 출력 byte 보존' 원칙의
      **의도적 예외**다. 출력이 바뀌는 문서는 안내문이 표제로 나오던 문서뿐이고(라이브 실측 4문서·
      4행), 그 문서의 다른 행 표제·상세는 그대로다(앵커 구간은 다음 앵커가 정한다 — 시험
      test_fda483_form_notice_gate 로 고정). 안내문 행만 있던 문서는 정상 경로가 0건이 되어 회수
      경로로 간다.
    """
    return (_is_legible_deficiency(deficiency) and _has_function_word(deficiency)
            and not _FORM_NOTICE_RE.search(deficiency or ""))


def _strip_redaction_markers(text: str) -> str:
    """483 본문의 **정상** 마스킹 표기를 지운다(깨짐 판정 전처리, 순수 함수).

    `<Redacted B4>` · `(b) (4)` 는 FDA 가 공개본에서 정보를 가린 흔적이지 OCR 깨짐이 아니다.
    지우지 않고 기호 검사를 돌리면 멀쩡한 관찰 표제가 `<`·`(` 때문에 통째로 기각된다.
    """
    out = re.sub(r"<[^<>]{0,40}>", " ", text or "")
    out = re.sub(r"\(\s*[b6]\s*\)\s*\(\s*\d\s*\)", " ", out, flags=re.I)
    return out


def _deficiency_garble(text: str) -> tuple[int, float]:
    """관찰 표제의 깨짐 신호 → (단어 속 기호 토큰 수, 한 글자 조각 비율). 순수 함수.

    `_text_corruption_ratio` 는 replacement/control 문자만 세어, 스캔 483 에서 흔한 문자
    단위 깨짐을 0.0 으로 통과시킨다(실측): "…failed to ass~re that all experimentaf data",
    "…perfonned for th:1!!!!l!!!Isolators".

    ★두 신호를 **다른 단위**로 낸다. 단어 속 기호(~ : ! | 등)·영문 속 숫자는 정상 문장에
      사실상 0이라 **절대 건수**로 봐야 한다 — 비율로 보면 긴 문장에서 희석돼(1/40=0.025)
      기각되지 않는다(실측으로 확인한 실패). 반면 한 글자 조각("Eac h batc h")은 정상
      문장에도 드물게 나오므로 비율로 본다.
    ★표제 **끝**의 `!` 하나는 기호로 세지 않는다. 표제는 `_first_sentence` 가 `.!?` 에서 자른
      것이라 마지막 `!` 는 그 함수가 고른 문장 끝 부호다. 리댁션 상자 테두리가 `!` 로 읽혀
      표제가 거기서 끊기면 단어 속 기호 1개로 기각돼 관찰이 통째로 사라졌다(실측
      fda483-195490: "…did not extend into the review ofthe! (b)(4) …"). 끝 하나만 빼므로
      `th:1!!!!l!!!Isolators` 같은 단어 속 깨짐은 그대로 잡힌다.
    """
    cleaned = _strip_redaction_markers(text)
    tokens = [t for t in re.split(r"\s+", cleaned.strip()) if t]
    if not tokens:
        return (0, 1.0)
    if re.search(r"[A-Za-z]!$", tokens[-1]):
        tokens[-1] = tokens[-1][:-1]
    symbols = 0
    fragments = 0
    for tok in tokens:
        core = tok.strip(".,;:()[]\"'“”")
        if not core:
            continue
        if _GARBLE_SYMBOL_RE.search(core) or (
                _ALPHA_WITH_DIGIT_RE.match(core) and not _PRODUCT_CODE_RE.match(core)):
            symbols += 1
        elif len(core) == 1 and core.isalpha() and core.lower() not in ("a", "i"):
            fragments += 1
    return (symbols, fragments / len(tokens))


def _is_recovered_deficiency_publishable(deficiency: str) -> bool:
    """회수 경로가 만든 관찰 표제를 공개해도 되는가(순수 함수).

    ★정상 경로에는 적용하지 않는다 — 오늘 관찰이 나오는 1,545개 문서의 출력은 byte 단위로
    그대로 둔다(회귀 0을 측정이 아니라 **구조로** 보장). 이 게이트는 앵커를 느슨하게 잡는
    회수 경로에만 걸린다. (예외 2026-11-13: ②의 일부인 서식 뒷면 안내문 검사 _FORM_NOTICE_RE
    만은 ①을 통해 정상 경로에도 걸린다 — _is_publishable_deficiency 참고.) 통과 조건 셋:
      ① 기존 가독성 하한 + 영문 산문 여부(_is_publishable_deficiency)
      ② 483 **양식 문구**가 아니다(_FORM_BOILERPLATE_RE)
      ③ 토큰 깨짐률이 하한 이하(_deficiency_garble_ratio)

    ※ 2026-08-29: ①이 _is_legible_deficiency 에서 _is_publishable_deficiency 로 바뀌었다.
      회수 경로는 정상 경로보다 **좁아야** 하는데, 기능어 게이트가 정상 경로에만 걸리면
      회수 경로가 더 넓어지는 역전이 생긴다.
    """
    if not _is_publishable_deficiency(deficiency):
        return False
    if _FORM_BOILERPLATE_RE.search(deficiency or ""):
        return False
    symbols, fragment_ratio = _deficiency_garble(deficiency)
    return symbols == 0 and fragment_ratio <= FDA483_DEFICIENCY_GARBLE_MAX


FDA483_GARBLED_LINE_RATIO = 0.3   # 이보다 제어/대체 문자가 많은 줄은 읽을 내용이 없다


def _drop_garbled_lines(text: str) -> str:
    """제어·대체 문자가 줄의 30% 이상인 줄을 뺀다(순수 함수)."""
    keep = []
    for line in (text or "").split("\n"):
        bad = len(_BAD_CHAR_RE.findall(line))
        if bad and bad >= len(line) * FDA483_GARBLED_LINE_RATIO:
            continue
        keep.append(line)
    return "\n".join(keep)


def _text_corruption_ratio(text: str) -> float:
    """PDF 텍스트층 깨짐률. replacement/control 문자가 과하면 상세 추출은 degrade."""
    if not text:
        return 1.0
    bad = len(_BAD_CHAR_RE.findall(text))
    return bad / max(len(text), 1)


# [11-26] 표제 **앞**에 쪽 머리말이 그대로 남은 꼴 — 판독이 라벨을 깨뜨려(`ESTABUSHMENT`·`FE/NUMBER`)
# 머리말 청소(`gf.strip_fda483_page_header`)를 빠져나온 것(실측 69958 obs3~5·78684 obs11·18:
# `08/19/2008 … FE/NUMBER … TYPE ESTABUSHMENT INSPECTED <시설 유형> <진짜 표제>`). 판정은 findings 가드와
# **같은 함수**(findings_extractors._fda483_is_form_header_leak)이고, 마지막 머리말 라벨 뒤에서 시설 유형
# 값을 건너뛴 **첫 문장 머리**(대문자 낱말 + 소문자 낱말 셋)부터를 표제로 쓴다. 확신이 없으면 그대로 둔다
# (그러면 findings 가드가 막는다 — 지어내지 않는다).
def strip_leaked_header_prefix(deficiency: str, est_hint: str = "") -> str:
    """혼입 표제에서 머리말 앞부분을 걷어낸 표제(순수 함수). 혼입이 아니거나 확신이 없으면 원본.
    [12-24] 본문은 findings_extractors.strip_leaked_header_prefix 로 옮겼다 — 수집과 재추출(백필)이 같은 규칙."""
    import findings_extractors as fe
    return fe.strip_leaked_header_prefix(deficiency, est_hint)


def strip_leading_observation_noise(deficiency: str) -> str:
    """관찰 표제 앞에 붙은 OCR/양식 파편을 떼어낸다(순수 함수).

    공개 API 로 둔다 — 신규 추출뿐 아니라 **이미 저장된 표제 재청소(backfill)** 에도 같은
    규칙을 써야 코드와 데이터가 갈리지 않는다(`_clean_observation_detail` 과 동일 관례).

    규칙(순서대로, 한 번만):
      ① 앞쪽 비문자 기호 제거 — 여는따옴표·여는괄호는 남긴다(진짜 표제가 그렇게 시작할 수 있다).
      ② 남은 것이 하위항목 마커/낱자면 제거("i The …", "b. Written …"). 관사 a/A·대명사 I 제외.
      ③ ②가 걷힌 뒤 다시 드러난 기호 한 겹 제거("_ |Procedures" 같은 이중 파편).

    ★상한(`FDA483_LEADING_NOISE_MAX_STRIP`) — 이보다 많이 깎이면 잡음 제거가 아니라 내용
      절단이다. 그럴 땐 **원본을 그대로 돌려준다**(의심스러우면 손대지 않는다).
    ★결과가 비면 원본을 돌려준다 — 표제를 통째로 지우는 일은 없어야 한다.
    """
    original = deficiency or ""
    # ⓪ 양식 항목 라벨(`Item #1` · `ITEM 2.`) — 표제가 아니라 번호칸이다. 상한 규칙 밖에
    #   두어야 하므로(라벨이 길면 ①~③ 상한에 걸려 통째로 되돌아간다) 먼저 떼어낸다.
    #   실측 94344: "Item #1 The designated quality control unit does not have the authority…"
    text = _LEADING_ITEM_LABEL_RE.sub("", original, count=1)
    stripped_label = len(original) - len(text)
    text = _LEADING_SYMBOL_NOISE_RE.sub("", text)
    text = _LEADING_STRAY_LETTER_RE.sub("", text)
    text = _LEADING_SYMBOL_NOISE_RE.sub("", text)
    text = text.lstrip()
    if stripped_label:
        # 라벨 제거분은 상한 계산에서 제외한다 — 내용 절단이 아니라 정형 라벨이다.
        return text or original
    if not text:
        return original
    if len(original) - len(text) > FDA483_LEADING_NOISE_MAX_STRIP:
        return original
    return text


# ── [페이지 경계 관찰 회수 2026-08-25] ────────────────────────────────────────
# `_clean_observation_chunk` 는 "가장 이른 푸터 마커에서 자른다" — 관찰이 페이지 **하단에서
# 끝날** 때는 맞다. 그런데 관찰 **표제**가 페이지 맨 아래에 걸리면 그 직후가 곧 페이지 경계라
# 서명블록·양식 헤더가 먼저 오고 진짜 본문은 다음 페이지에서 시작한다. 그러면 chunk 가 위치
# 0~1 에서 잘려 **통째로 비고** 관찰이 사라진다(실측 15건 전부 푸터 위치 = 1).
#
# 판정은 양성 신호 하나다 — **푸터가 표제 바로 뒤에서 시작하면** 그것은 관찰의 끝이 아니라
# 페이지 경계다. 정상 관찰은 표제 뒤에 곧바로 산문이 오므로 이 경로에 아예 들어오지 않는다.
#
# 본문 시작점은 양식 블록과 산문의 **줄 모양 차이**로 찾는다: 양식 블록은 라벨·이름·날짜라
# 짧고(실측 최장 49자 `NAME AND TITLE OF INDIVIDUAL TO WHOM REPORT ISSUED`) 대문자거나
# 소문자가 거의 없다. 산문은 길고 소문자가 많다. 두 조건을 **함께** 걸어야 안전하다 —
# 길이만 보면 긴 주소·이름줄에, 소문자만 보면 `Eileen A. Liu, Investigator` 에 걸린다.
# 경계를 못 찾으면 원본을 그대로 돌려준다(= 종전 동작 · 회귀 0).
_PAGEBREAK_FOOTER_HEAD = 8     # 표제 직후 이 범위 안에서 푸터가 시작하면 페이지 경계로 본다
_PROSE_LINE_MIN_LEN = 60       # 실측 양식 줄 최장 49자 < 이 값 < 실측 산문 첫 줄 최단 86자
_PROSE_LINE_MIN_LOWER = 15     # ALL-CAPS 라벨은 0, 이름줄(`…, Investigator`)은 길이에서 탈락


def _skip_pagebreak_block(chunk: str) -> str:
    """관찰 표제 **직후**에 온 페이지 경계 양식 블록을 건너뛴 본문을 돌려준다(순수 함수).

    푸터가 표제 바로 뒤가 아니면(= 관찰 끝의 정상 푸터) 입력을 그대로 돌려준다."""
    m = _footer_cut(chunk or "")
    if not m or m.start() > _PAGEBREAK_FOOTER_HEAD:
        return chunk
    lines = (chunk or "").splitlines(keepends=True)
    offset = 0
    for i, line in enumerate(lines):
        stripped = line.strip()
        if (len(stripped) >= _PROSE_LINE_MIN_LEN
                and sum(1 for c in stripped if c.islower()) >= _PROSE_LINE_MIN_LOWER
                and not _is_page_header_value_line(lines, i)):
            return chunk[offset:]
        offset += len(line)
    return chunk                # 경계 미확정 — 지어내지 않고 종전 동작을 유지한다


# [11-26] 다음 쪽 머리말의 **값 줄**(수신인 `<이름>, Vice President of Fulfillment Operations`·
# `10903 New Hampshire Avenue; White Oak Building 51, Room 2269 …`)도 길고 소문자가 많아 위 산문 기준을
# 통과했다 — 표제가 머리말 값부터 시작해 `… CITY, STATE, ZIP CODE … TYPE ESTABLISHMENT INSPECTED …` 가
# 표제로 저장됐다(실측 99355 obs2·175813 obs2·185443 obs11·193867 obs3, 11-26 backfill 유입 4행).
# 머리말 값 줄은 **뒤 몇 줄 안에 양식 라벨이 또 온다**(값-라벨이 번갈아 찍힌다). 본문 첫 줄 뒤에는
# 라벨이 오지 않는다 — 그 차이로 가른다. 줄 자체에 라벨이 있어도 값 줄이다.
_HEADER_VALUE_LOOKAHEAD = 3


def _is_page_header_value_line(lines: list[str], i: int) -> bool:
    def _form(s: str) -> bool:
        return bool(gf._FDA483_LABEL_RE.search(s) or _PAGE_HEADER_START_RE.search(s)
                    or _PAGE_HEADER_END_RE.search(s))
    if _form(lines[i]):
        return True
    seen = 0
    for nxt in lines[i + 1:]:
        if not nxt.strip():
            continue
        if _form(nxt):
            return True
        seen += 1
        if seen >= _HEADER_VALUE_LOOKAHEAD:
            break
    return False


# [12-28] 표제 바로 뒤에 온 머리말 **값 줄**. 스캔본은 `OBSERVATION N` 이 머리말 블록 사이에 찍혀, 라벨 몇 개와
# 값(실사일·FEI·주소·시설 유형)이 관찰 첫머리에 선다(실측 134892 `API Manufacturer` · 172773 `755,769 and 777
# Jersey ~venue … Repacker/Relabeler` · 88289 `1270 Don' s Lane … outsourcin facility`).
# 줄이 살아 있는 여기서 걷는다. 확실한 줄(라벨·날짜·번호·시설 유형)이 나오는 데까지만, 그 앞에 문장이 하나도
# 없을 때만 자른다 — 라벨이나 시설 유형이 하나도 없으면(날짜·번호 표로 시작하는 본문) 손대지 않는다.
_VALUE_LINE_SCAN = 16
_VALUE_LABEL_LINE_RE = re.compile(
    r"(?-i:DATE\S{0,4}\s+OF\s+INS|\bFE[I1l]\s*NUM|\bADDRESS\b|\bA[DO0]{2}RESS\b|\bFIRM\s+NAME\b|\bCITY\s*[,.]"
    r"|\bTYPE\s+(?:OF\s+)?EST|^\s*EST[A-Z0-9]{6,}\b|\bNAME\s+AND\s+TITLE\b)")
_VALUE_DATE_TOKEN_RE = re.compile(r"\d{1,2}/\s?\d{1,2}(?:/\s?\d{2,4})?|\d{1,2}[A-Z][a-z]{2}\d{4}")
_VALUE_BODY_HEAD_RE = re.compile(r"(?:Specifically|For example|The following|During|In addition|Observation)\b", re.I)


def _is_date_or_number_line(line: str) -> bool:
    rest = _VALUE_DATE_TOKEN_RE.sub("", line)
    return bool(re.search(r"\d", line)) and not re.search(r"[A-Za-z]", rest) and len(re.findall(r"\d", line)) >= 5


def _skip_leading_value_lines(chunk: str, est_hint: str = "") -> str:
    """관찰 첫머리의 머리말 라벨·값 줄을 건너뛴 본문. 확신이 없으면 입력 그대로(줄 단위로만 자른다)."""
    import findings_extractors as fe
    lines = (chunk or "").splitlines(keepends=True)
    cut = offset = seen = 0
    named = False
    prev = ""
    hint_key = re.sub(r"[^a-z]", "", (est_hint or "").lower())
    for raw in lines:
        s = raw.strip()
        offset += len(raw)
        if not s:
            continue
        seen += 1
        if seen > _VALUE_LINE_SCAN or _VALUE_BODY_HEAD_RE.match(s):
            break
        label = bool(_VALUE_LABEL_LINE_RE.search(s))
        # 시설 유형 값은 두 줄로 나뉘기도 한다(`Medical Device and Pharmaceutical` / `Manufacturer`).
        est = fe.fda483_is_est_value(s[:1].upper() + s[1:]) or (
            bool(prev) and fe.fda483_is_est_value(prev[:1].upper() + prev[1:] + " " + s))
        # 시설 유형 글자가 깨진 줄(`outsourcin facility`) — 바로 앞이 라벨·값 줄이고 힌트와 거의 같을 때만.
        if not est and named and hint_key:
            key = re.sub(r"[^a-z]", "", s.lower())
            est = SequenceMatcher(None, key, hint_key, autojunk=False).ratio() >= 0.9
        if label or est or _is_date_or_number_line(s):
            named = named or label or est
            cut = offset
        elif len(s) >= 70 or s[-1] in ".:;?" or len(re.findall(r"\b[a-z]{3,}\b", s)) >= 3:
            break                                    # 문장 — 여기서부터 본문이다
        prev = s
    if not (named and cut):
        return chunk
    # 남은 첫 줄이 문장일 때만 자른다. 이름·주소가 더 남은 채 일부만 자르면 뒤 단계가 머리말을 알아볼 라벨을
    # 잃어 오히려 나빠진다(실측 120891·77278·77184).
    rest = chunk[cut:]
    first = next((ln.strip() for ln in rest.splitlines() if ln.strip()), "")
    if re.match(r"[A-Z][A-Za-z0-9]", first) and len(re.findall(r"\b[a-z]{2,}\b", first)) >= 3:
        return rest
    return chunk


def _clean_observation_chunk(chunk: str) -> str:
    """Observation 본문 chunk 에서 페이지 하단 서명/양식 푸터 블록을 제거(가장 이른 마커에서 절단)."""
    text = re.sub(r"[\r\f]+", "\n", chunk or "")
    m = _footer_cut(text)
    if m:
        text = text[:m.start()]
    text = _TRAILING_STRAY_LETTER_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" :-\t\n")
    return text


def _clean_observation_detail(detail: str) -> str:
    """detail 잔여 푸터 절단 + 실질내용 검증. 'Specifically,' 만 남거나 알파벳 실질 내용이
    `_DETAIL_MIN_ALPHA` 미만이면 빈 문자열을 돌려준다 — 서명블록이 본문 자리를 차지한 관찰
    (Mixlab Obs2·5)은 deficiency 만 표시하고 detail 은 생략(garbage 미노출). 순수 함수.
    (재추출뿐 아니라 이미 저장된 detail 문자열 재청소(backfill)에도 그대로 쓴다.)"""
    text = re.sub(r"\s+", " ", detail or "").strip()
    m = _footer_cut(text)
    if m:
        # 주의: 여기서 `.` 를 rstrip 대상에서 제외한다(구버전은 " :-.\t" 로 마침표까지 잘라
        # 정상 문장의 종결 마침표까지 날리는 부작용이 있었다 — 2026-07-12 hardening 에서 수정).
        text = _TRAILING_STRAY_LETTER_RE.sub("", text[:m.start()]).rstrip(" :-\t")
    core = re.sub(r"^\s*specifically[,:]?\s*", "", text, flags=re.I)
    if len(re.sub(r"[^A-Za-z]", "", core)) < _DETAIL_MIN_ALPHA:
        return ""
    return text.strip()


# ── [실사관 추출 2026-07-30] 서명블록 이름 파서 ──────────────────────────────────────
# 483 양식 하단 서명블록은 **이름이 앞, 직함이 뒤**(`Jose F Velez, Investigator`) 어순이고,
# 관찰 산문은 정반대로 **직함이 앞**(`Investigator Piechocki noted…`)이다 — 이 어순 차이는
# web/render.py `_FOOTER_GARBAGE_RE`(2026-07-27 오탐 수리 주석)가 이미 실측으로 문서화한
# 판별 근거이고, 여기서도 그대로 판별 축으로 쓴다(그 파일은 발행 게이트 전용이라 건드리지
# 않는다 — 이 함수는 수집 시점에 **원시** PDF 텍스트에서 별도로 이름을 뽑아낼 뿐이다).
#
# 정밀도가 최우선이다(틀린 이름 노출 > 이름 누락) — 그래서 후보는 두 겹으로 검증한다:
#   ① 이름 문법(대문자 시작 토큰 2~4개 + 직함 허용목록)을 통과해야 "후보"가 되고,
#   ② 그 후보가 서명블록 문맥(날짜 인접 또는 SIGNATURE/EMPLOYEE 류 마커 인접)에 있다는
#      교차 확증까지 통과해야 "채택"된다. ①만으로는 산문 오탐을 못 막는다(예: 보고서 산문
#      "John A Smith, Investigator" 처럼 형태만 맞는 완전 무해한 문장도 있을 수 있어 —
#      실측 fda483-193541 류 사례에서 서명블록이 아닌 본문에 이런 형태가 낄 위험을 배제 못함).
#   [2026-07-30 교정] 프로덕션 재실측으로 3건 보정. ①`Biologist`·`FDA Center Employee` 추가
#   — 실측 "Sarah E Venti, FDA Center Employee"(EMPLOYEE(S) SIGNATURE 서명자는 전원 그 실사
#   FDA 인력이므로 문서 그대로 포함하지 않으면 서명자 누락). ②슬래시 복합 직함(실측
#   "Ivis L Negron Torres, Chemist/Biologist")은 별도 항목을 추가하지 않는다 — 아래 정규식이
#   `\b`(단어 경계)로 끝나므로 `Chemist` 단독 항목이 "Chemist/" 앞에서 그대로 매칭되고
#   ("t"→"/" 는 단어/비단어 경계), 직함 나머지("/Biologist")는 애초에 버리는 값이라 이름
#   추출 결과에 영향이 없다(직함 텍스트는 저장하지 않는다 — 반환값은 이름뿐).
_INSPECTOR_TITLES = (
    "Investigator", "Consumer Safety Officer", "Microbiologist", "Biologist",
    "Chemist", "Analyst", "FDA Center Employee",
)
# 이름 토큰 1개: 대문자 시작 + [a-zA-Z'-] 연속 + 마침표 0~1개(중간이니셜 `F.`). 길이 상한은
# 느슨히 두고(백트래킹 폭주 방지) 정밀 검사는 `_valid_inspector_name`이 담당한다.
# [2026-11-23] 하이픈은 뒤에 글자가 올 때만 토큰에 넣는다 — `Sran- Investigator` 처럼 이름 끝에 붙은
# 구분 하이픈을 토큰이 삼키면 뒤 구분자 판정이 어긋났다(Wilimczyk-Macri 같은 겹성은 그대로).
_INSPECTOR_TOKEN_RE = r"[A-Z](?:[a-zA-Z']|-(?=[A-Za-z])){0,24}\.?"
# 쉼표 앞의 "대문자 시작 토큰" 연속 구간(run) — 토큰 사이는 스페이스 1개(개행/파이프 등
# 다른 구분자가 끼면 그 자리에서 매칭이 끊긴다 — "SEE REVERSE| Jose…"의 `|`처럼 서식 잡음이
# 이름을 오염시키지 못하게 막는 부수 효과가 있다).
#
# 최대 2~4토큰이 아니라 **최대 8토큰까지** 느슨히 잡는다 — 실측(fda483 서명블록)에서
# "EMPLOYEE(S) SIGNATURE Christina K Theodorou," 처럼 양식 마커 단어가 스페이스 하나 사이로
# 이름 바로 앞에 들러붙는 사례가 있다. 이름만 2~4토큰으로 좁게 잡으면 그리디 매칭이
# "SIGNATURE Christina K"(4토큰, 진짜 이름이 아님)를 먼저 집어 전체를 무효 처리해버리고,
# `finditer`는 이미 소비한 구간을 되짚어 "Christina K Theodorou"만 다시 시도하지 않는다.
# 대신 run 전체를 잡은 뒤 `_extract_483_inspectors`가 **왼쪽부터 양식 어휘 토큰을 벗겨내고**
# 남은 것만 이름 문법으로 검증한다(아래). 8은 실측 마커 접두어(많아야 1~2단어)에 여유를 둔
# 임의 상한 — 성능/폭주 방지용일 뿐 의미론적 의미는 없다.
_INSPECTOR_RUN_RE = rf"{_INSPECTOR_TOKEN_RE}(?: {_INSPECTOR_TOKEN_RE}){{0,7}}"
_INSPECTOR_TITLE_ALT = "|".join(re.escape(t) for t in _INSPECTOR_TITLES)
# [2026-07-30 실측 보정] 쉼표 **앞** 공백을 허용한다(`LePage , Investigator`). 스캔 OCR 이
# 쉼표를 이름에서 한 칸 떼어놓는 변형이 프로덕션에 38문서 존재한다(정상 쉼표 421문서 대비
# ~9% 추가 회수). 오탐 위험은 없다 — 쉼표 앞 run 은 여전히 이름 문법(2~4토큰·양식어휘 제외)
# 검증을 통과해야 하고, 교차 확증 (a)/(b)도 그대로 요구된다. `[ \t]*` 로 좁혀 개행은 넘지
# 않는다(다른 줄의 토큰이 이름으로 붙는 것을 막는다).
_INSPECTOR_CANDIDATE_RE = re.compile(
    rf"(?<![A-Za-z'\-])(?P<run>{_INSPECTOR_RUN_RE})[ \t]*,[ \t\r\n]*(?P<title>{_INSPECTOR_TITLE_ALT})\b"
)
# ── [2026-11-23] 서명란 형식 확장 — 저장 전문 163행 실측(GRM 수집완전성 점검 11-22, 9-3 R4) ──
# 서명란이 있는데 이름을 못 뽑던 형식들. 직함 목록(`_INSPECTOR_TITLES`)은 상세 청소(`_SIGNER_TITLES`)가
# 함께 쓰므로 건드리지 않고, **추출 전용** 직함 패턴을 따로 둔다(직함 텍스트는 저장하지 않는다).
#   · 약칭·수식어: `Margaret M Annes, cso` · `Xiuju Lu, Lead CSO` · `Nicole Li, Lead Consumer Safety Officer`
#     · `Pratik S. Upadhyay, DDC Investigator` · `Steven A. Brettler, GDUFA- Investigator`
#     · `Wayne Seifert, Senior Regulatory Specialist` · `Athena Russell,\nStaff Fellow`
#   · OCR 로 깨진 직함: `Megan T Ziegler, I nvestigat or`
#   · 구분자: 쉼표 외에 ` - `(`Rowena S. Nguyen - Investigator`) · `/`(`Paula A. Trost/Investigator`)
#     · OCR 이 쉼표를 마침표로 읽은 꼴(`Prabhu P Raju. Investigator`)
#   · 학위가 끼는 꼴: `Liqun Zhao, Ph.D., Pharmaceutical Scientist` · `Hung H. Do, M.Sc., Investigator`
_INSPECTOR_TITLE_EXT_BASE_RX = (
    r"(?:(?:Lead|Senior|Sr\.?|Supervisory|Drug|DDC|ORA|GDUFA)[ \t=\-]*)*"
    r"(?:Investigator|INVESTIGATOR|I[ ]?nvest[ ]?igat[ ]?o[ ]?r|Inspector|Consumer[ \t\r\n]+Safety"
    r"|(?i:cso)|Microbiologist|Biologist|Chemist|Analyst|FDA[ \t]+Center[ \t]+Employee"
    r"|Staff[ \t\r\n]+[Ff]ellow|Biological[ \t\r\n]+Reviewer|Pharmaceutical[ \t\r\n]+(?:Scientist|Quality)"
    r"|Regulatory[ \t\r\n]+Specialist|Pharmacokineticist|Pharmacologist|Branch[ \t]+Chief"
    r"|Medical[ \t]+Officer|(?:Team|Inspection)[ \t]+Lead)\b"
)
# [12-24] 직함 줄이 `Generic Drug User Fee` + (다음 줄) `Amendments (GDUFA)` 로 갈라 찍힌 서명란 — 직함 앞 수식어
# (`GDUFA-`·`Drug`)만으로는 받지 못했다(실측 130650 `Pratik S Upadhyay, Generic Drug User Fee`·97294).
# 이름을 고치거나 보태지 않는다 — 직함은 이름 뒤 구분자 판정용일 뿐이며 저장하지 않는다. 확증 규칙(서명 마커·날짜)은 그대로.
_INSPECTOR_TITLE_GDUFA_RX = r"Generic[ \t\r\n]+Drug[ \t\r\n]+User[ \t\r\n]+Fee"
_INSPECTOR_TITLE_EXT_RX = rf"(?:{_INSPECTOR_TITLE_EXT_BASE_RX}|{_INSPECTOR_TITLE_GDUFA_RX}\b)"
# 학위 — 이름 바로 뒤 쉼표 다음에 오는 학위는 그 자리가 사람 이름이라는 강한 증거다.
# 박사급(STRONG)은 직함이 쪽 끝에서 잘려도(`Madushini Dharmasena, Ph.D.,` + 줄바꿈) 이름으로 받는다.
_INSPECTOR_STRONG_DEGREE_RX = r"(?:Ph\.?[ ]?[D0O]\.?|PhD|Pharm\.?[ ]?D\.?|PharmD|DHSc\.?)"
_INSPECTOR_DEGREE_RX = (
    rf"(?:{_INSPECTOR_STRONG_DEGREE_RX}|M\.?Sc\.?|MS/OSH|M\.?S\.?|MPH|RN|MBA|DVM)"
)
# 이름 뒤 구분자: 쉼표 · 공백-하이픈 · 하이픈-공백 · 슬래시 · (2글자 이상 토큰 끝 마침표 뒤) 공백.
_INSPECTOR_SEP_RX = (
    r"(?:[ \t]*,[ \t\r\n]*|[ \t]+-[ \t\r\n]*|-[ \t]+|[ \t]*/[ \t]*|(?<=[a-z]{2}\.)[ \t]+)"
)
_INSPECTOR_DEGREE_SEQ_RX = rf"(?:{_INSPECTOR_DEGREE_RX}[ \t]*[,.\-]*[ \t\r\n]*)*"
def _build_inspector_title_regexes(title_rx: str) -> tuple["re.Pattern[str]", "re.Pattern[str]"]:
    """(확장 서명란 후보 정규식, 전자 483 양식 정규식) — 직함 패턴만 바꿔 같은 모양으로 만든다.
    옛 규칙 대 새 규칙 비교(`backfill_483_inspectors_from_body`)가 같은 틀로 옛 정규식을 다시 만들 때도 쓴다."""
    ext = re.compile(
        rf"(?<![A-Za-z'\-])(?P<run>{_INSPECTOR_RUN_RE}){_INSPECTOR_SEP_RX}"
        rf"(?:{_INSPECTOR_DEGREE_SEQ_RX}(?P<title>{title_rx})"
        rf"|(?P<degree>{_INSPECTOR_STRONG_DEGREE_RX})(?=[\s,.\-]))"
    )
    # 전자 483 양식 — `SEE REVERSE | Robert J.\nHam,\nInvestigator`. 서명 칸 머리말 바로 뒤라 이름이
    # 줄바꿈으로 갈라져도 받는다(토큰 사이 공백 한 칸 대신 공백 문자 하나 — 개행 포함).
    eform = re.compile(
        r"(?:SEE[ \t]*REVERSE|OF[ \t]+THIS[ \t]+PAGE)\s*\|+\}?\s*"
        rf"(?P<run>{_INSPECTOR_TOKEN_RE}(?:\s{_INSPECTOR_TOKEN_RE}){{1,4}})[ \t]*,\s*"
        rf"(?P<title>{title_rx})"
    )
    return ext, eform


_INSPECTOR_EXT_CANDIDATE_RE, _INSPECTOR_EFORM_RE = _build_inspector_title_regexes(_INSPECTOR_TITLE_EXT_RX)
# 전자서명(PIV) 줄 — `Melissa D. Ray -S` · `WAYNE MCGRATH -S`. 대문자 이름도 받되 저장은 원문 그대로.
# 공백 + `-S` 만 받는다(`Dharmasena-S`·`Brettier-s` 처럼 붙거나 소문자인 OCR 꼴은 받지 않는다).
_INSPECTOR_PIV_TOKEN_RE = r"(?:[A-Z](?:[a-zA-Z']|-(?=[A-Za-z])){0,24}\.?)"
_INSPECTOR_PIV_RE = re.compile(
    rf"(?<![A-Za-z'\-])(?P<run>{_INSPECTOR_PIV_TOKEN_RE}(?: {_INSPECTOR_PIV_TOKEN_RE}){{1,7}})"
    r"[ \t]+-S(?![A-Za-z])"
)
_INSPECTOR_PIV_CONTEXT_RE = re.compile(r"Digitally|signed by|SIGNATURE|DATE\s+ISSUED|SEE\s+REVERSE")
_INSPECTOR_PIV_CONTEXT_WINDOW = 160
# 서명란 판정(남는 행 사유 분류용) — 보고서 9-3 의 정의 그대로.
_SIGNATURE_BLOCK_RE = re.compile(r"EMPLOYEE\(S\) SIGNATURE|Investigator")
# 원문 가림 — `(b)(6)`(개인정보) 가 서명란 근처에 있으면 이름이 가려진 것이다. 이름으로 바꾸지 않는다.
_INSPECTOR_REDACTION_RE = re.compile(r"\(\s*b\s*\)\s*\(\s*6\s*\)|Redacted\s*B6", re.I)
# 교차 확증 (a) — 직함 뒤 60자 이내 날짜. [2026-07-30 교정 확인] 서명블록 두 번째 이후
# 서명자는 날짜가 OCR 로 깨지는 경우(`0227-2026`·`0417-2026` — 슬래시 없음)가 실측에서
# 흔하다. 여기서 패턴을 넓히지 않는다 — 넓히면 산문 오탐이 늘어난다. 이런 경우는 (b)
# (같은 블록 안 서명 마커)가 구제한다 — 한 페이지 서명블록은 마커가 한 번만 등장하고
# 서명자 여럿이 그 뒤를 잇는 구조라, 뒤쪽 서명자도 200자 룩비하인드 안에 마커가 든다.
_INSPECTOR_DATE_RE = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}")
_INSPECTOR_DATE_LOOKAHEAD = 60
# 저장 전문 195241: 첫 서명 이름이 SEE REVERSE 앞에 있고 날짜가 OCR로 깨졌다.
_INSPECTOR_REVERSE_LINE_RE = re.compile(r"\n[ \t]*SEE[ \t]+REVERSE[ \t]*(?=\r?\n)")
# 교차 확증 (b) — 이름 앞 200자 이내 서명블록 마커. 대문자 고정(re.I 미사용) — 산문의 소문자
# "signature"/"employee" 언급을 오탐하지 않는다. EMP…OY 는 `_FDA483_FOOTER_RE`와 동형(OCR
# 변형 EMPLOYEE 흡수).
_INSPECTOR_MARKER_RE = re.compile(
    r"SIGNATURE|SIGJ|EMP\S{0,6}?OY|SEE\s+REVERSE|DATE\s+ISSUED"
)
_INSPECTOR_MARKER_LOOKBEHIND = 200
_INSPECTOR_MAX_RESULTS = 6
# 중복·조각 정리 **전** 원시 후보 상한. 상한이 정리보다 먼저 걸리면 조각이 자리를 차지해
# 진짜 이름이 밀려난다(상한을 선택보다 먼저 거는 고전적 실수) — 넉넉히 두고 정리 후 자른다.
_INSPECTOR_MAX_CANDIDATES = 24
# ── OCR 신뢰도 게이트 2종 [2026-07-30 백필 실측] ──────────────────────────────────
# 문제: 구형 스캔 483 은 **FDA 가 심어둔 텍스트층 자체가 이미 OCR 산물**이라 우리 파서가
# `pdf-ok`(정상 텍스트층)로 판정하는데도 이름 철자가 틀린다. 알파벳·대문자 시작·2~4토큰
# 문법은 전부 통과하므로 기존 검증으로는 못 잡는다. 실측 사례:
#   Ameridose : ['JUetlne M. Coraon', 'Nichole B. HUrpny', 'Aahley M. Whitehurot', …]
#   Delta     : ['Brandon C. Hcitmcier', 'Brandon C. Heitrueier', 'Brandon C. Heianeier', …]
#   Immacule  : ['Damaris Y. Hernandez', 'Damaris Y. Hemandez', …]   ← rn→m 오인식
# **틀린 실명을 노출하는 것은 이 기능의 최악 결과**라, 의심스러우면 문서 전체를 버린다.
#
# 게이트①(토큰 형태) — 토큰 중간의 대문자는 OCR 대소문자 혼동의 고전적 흔적이다
#   (JUetlne·HUrpny·BiswaS). 실존 이름의 내부 대문자는 Mc/Mac/O'/D'/Le/De 접두나
#   하이픈 뒤에만 온다(McDonald·O'Brien·LePage·Wilimczyk-Macri) — 그것만 허용한다.
#   ★[2026-07-30 감사 실측] 종전 구현은 `^(?:Mc|Mac|Le|De|…)` 를 **re.I 로** 매칭해
#   접두만 맞으면 **토큰 전체를 검사에서 면제**했다 → `DemitTia J. Argiropoulos` 가
#   그대로 통과(De 로 시작한다는 이유로 내부 대문자 T 를 아무도 안 봤다). Demitria·
#   Denise·Leslie·Lauren·Macey… De/Le/La/Mc 로 시작하는 **모든** 이름이 우회하던 구멍이다.
#   수리 = 면제를 토큰 단위가 아니라 **대문자가 나온 그 자리**에 준다: 접두가 정확히
#   거기서 끝날 때만(DeJesus·McGuckin·LaBounty) 허용하고, 대소문자를 구분한다.
_INSPECTOR_CAP_PREFIXES = ("Mc", "Mac", "Le", "La", "De", "Di", "Du", "Van", "Von", "O'", "D'")
# 게이트②(문서 내 합의) — 같은 문서에서 **거의 같은 이름이 두 가지 철자로** 나오면 그
#   문서의 텍스트를 신뢰할 수 없다는 직접 증거다(같은 서명을 두 번 다르게 읽었다는 뜻).
#   한 명이라도 그런 쌍이 있으면 **그 문서의 이름 전부를 버린다** — 어느 철자가 옳은지
#   알 방법이 없기 때문. 0.82 는 실측 6개 불량 문서를 전부 잡고 정상 문서(서로 다른 사람)는
#   건드리지 않는 값이다.
_INSPECTOR_NEAR_DUP_RATIO = 0.82
# 양식 어휘 — 서명블록 주변에 흔히 나오는 대문자 단어들이 우연히 "대문자 시작 토큰"
# 문법을 통과해 이름처럼 보이는 것을 막는다(예: "OF THIS PAGE", "DATE ISSUED").
_INSPECTOR_FORM_VOCAB = {
    "SEE", "REVERSE", "PAGE", "FORM", "DATE", "ISSUED", "EMPLOYEE", "SIGNATURE",
    "THIS", "AND", "THE", "OF", "FDA", "AMENDMENT", "REPORT", "FIRM", "NAME",
    "TITLE", "ADDRESS",
    # [2026-11-23] 전자서명 줄·가림 표시·직함 단어가 이름 자리에 끼는 것을 막는다.
    "DIGITALLY", "SIGNED", "BY", "REDACTED", "DISTRICT", "OFFICE", "INVESTIGATOR",
    "INSPECTOR", "CSO", "PREVIOUS", "EDITION", "OBSOLETE", "INSPECTIONAL", "OBSERVATIONS",
    # 직함 낱말 — `Thomas Finn, Team Lead, Microbiologist` 에서 `Team Lead` 가 이름으로 저장돼 있었다
    # (fda483-195531 실측). 첫 글자만 대문자여도 끝 토큰이 아니면 거부된다(`_valid_inspector_name`).
    "TEAM", "LEAD", "INSPECTION", "COMPLIANCE", "CONSUMER", "SAFETY", "SUPERVISORY", "SENIOR",
    "STAFF", "FELLOW", "REVIEWER", "SPECIALIST", "REGULATORY", "PHARMACEUTICAL", "BIOLOGICAL",
    "OFFICER", "BRANCH", "CHIEF", "SCIENTIST", "QUALITY",
    # 직함 둘째 줄 — `Lata C. Mathew, PhD⏎Preapproval Manager/ Investigator`(fda483-196378 실측).
    "MANAGER", "PREAPPROVAL", "DIRECTOR", "PRESIDENT", "HEAD", "PROGRAM", "COORDINATOR",
    "ASSOCIATE", "ASSISTANT", "DEPUTY", "ACTING", "SUPERVISOR", "ANALYST", "CHEMIST",
    "MICROBIOLOGIST", "BIOLOGIST",
}


def _inspector_token_shape_ok(token: str) -> bool:
    """토큰 형태 검사(게이트①) — 첫 글자 뒤의 대문자는 OCR 대소문자 혼동으로 본다.

    허용 예외는 실존 이름 관례뿐: 하이픈·어퍼스트로피 **바로 뒤**의 대문자
    (Wilimczyk-Macri·O'Brien), 그리고 Mc/Mac/Le/La/De/Di/Du/Van/Von/O'/D' 접두가
    **정확히 그 자리에서 끝날 때**의 대문자(DeJesus·McGuckin·LaBounty). 그 외 위치의
    대문자는 거부한다(JUetlne·HUrpny·BiswaS 실측).

    ★면제는 **토큰 전체가 아니라 대문자 한 자리**에만 준다 — 종전처럼 접두만 보고 토큰을
    통째로 면제하면 `DemitTia`(De 로 시작) 같은 OCR 오인식이 그대로 통과한다(실측 결함).
    """
    core = token.rstrip(".")
    for i, ch in enumerate(core):
        if i == 0 or not ch.isupper():
            continue
        if core[i - 1] in "-'":          # 하이픈·어퍼스트로피 뒤 대문자는 정상
            continue
        if core[:i] in _INSPECTOR_CAP_PREFIXES:   # 접두가 정확히 여기서 끝날 때만(대소문자 구분)
            continue
        return False
    return True


def _inspector_names_are_consistent(names: list[str]) -> bool:
    """문서 내 합의 검사(게이트②) — 거의 같은 이름이 두 철자로 있으면 False.

    같은 서명을 두 번 다르게 읽었다는 직접 증거이므로, 어느 쪽이 옳은지 알 수 없다.
    이 경우 호출측은 **그 문서의 이름 전부를 버린다**(정밀도 우선 계약).
    """
    from difflib import SequenceMatcher
    keys = [_inspector_key(n) for n in names]
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            if keys[i] == keys[j]:
                continue                                   # 정확 중복은 이미 정리됨
            if SequenceMatcher(None, keys[i], keys[j]).ratio() >= _INSPECTOR_NEAR_DUP_RATIO:
                return False
    return True


def _inspector_key(name: str) -> str:
    """중복 판정용 정규화 키 — 소문자·마침표 제거·공백 정규화.

    [2026-07-30 백필 dry-run 실측] 전자서명 레이어가 같은 사람을 여러 표기로 남긴다:
    `Barbara A. Rusin` 과 `Barbara A Rusin` 이 한 문서에 함께 나온다. 마침표를 무시하지
    않으면 같은 사람이 두 명으로 표시된다.
    """
    return re.sub(r"\s+", " ", (name or "").replace(".", "")).strip().lower()


def _dedupe_inspector_names(names: list[str]) -> list[str]:
    """부분 표기(조각)를 흡수한 최종 목록 — 등장 순서 유지.

    [2026-07-30 백필 dry-run 실측] 한 문서에서 이런 목록이 나왔다:
      ['Barbara A. Rusin', "L'Oreal D. Fowlkes", 'Sherri J. Blessman',
       'Barbara A Rusin', 'A. Rusin', 'D. Fowlkes']
    실제로는 **3명**인데 6명으로 보인다 — 마침표 변형(`Barbara A. Rusin`/`Barbara A Rusin`)
    과 **뒤쪽 조각**(`A. Rusin` ⊂ `Barbara A. Rusin`, `D. Fowlkes` ⊂ `L'Oreal D. Fowlkes`)이
    섞인 탓이다. 조각은 전자서명 필드가 이름을 짧게 다시 적으면서 생긴다.

    규칙: 정규화 토큰열이 **다른 이름의 접미(suffix)이면서 더 짧으면** 조각으로 보고 버린다
    (긴 쪽을 남긴다). 접미로 좁힌 이유 = 서명블록의 조각은 항상 "앞이 잘린" 형태이기 때문.
    `John Smith` 가 `Mary John Smith` 의 접미라 함께 있으면 병합되는 이론적 오탐이 있으나,
    한 서명블록 안에서 그 형태는 사실상 동일인이고, 3명을 6명으로 보여주는 쪽이 훨씬 나쁘다.
    """
    # ①정확 중복(마침표 변형 포함) 제거 — 첫 등장 표기를 남긴다. 추출 루프도 같은 키로
    #   거르지만, 이 함수가 단독으로도 완결되게(테스트·재사용) 여기서 다시 수행한다.
    uniq: list[str] = []
    seen: set[str] = set()
    for n in names:
        k = _inspector_key(n)
        if not k or k in seen:
            continue
        seen.add(k)
        uniq.append(n)
    # ②뒤쪽 조각 흡수.
    keys = [_inspector_key(n).split(" ") for n in uniq]
    out: list[str] = []
    for i, name in enumerate(uniq):
        toks = keys[i]
        if any(j != i and len(keys[j]) > len(toks) and keys[j][-len(toks):] == toks
               for j in range(len(uniq))):
            continue                                   # 더 긴 이름의 뒤쪽 조각 — 버린다
        out.append(name)
    return out


def _valid_inspector_name(name: str, *, allow_caps: bool = False, max_tokens: int = 4) -> bool:
    """이름 문법 검증(순수 함수) — 토큰 2~4개·토큰당 ≤20자·전체 4~60자·양식 어휘 제외.

    정규식(`_INSPECTOR_NAME_RE`)이 이미 대부분 걸러내지만, 여기서 다시 명시적으로 검사해
    거부 조건을 코드로 auditable 하게 남긴다(숫자·기호 오염은 애초에 정규식 문법이 막고,
    여기서는 길이 상한·양식 어휘까지 마저 확인).

    `allow_caps` — 전자서명 줄(`WAYNE MCGRATH -S`)처럼 **이름 전체가** 대문자인 경우만 받는다
    (대문자·소문자가 섞인 `Charles Y. KUO` 는 OCR 혼동으로 보고 거부)."""
    tokens = name.split(" ")
    if not (2 <= len(tokens) <= max_tokens):
        return False
    if not (4 <= len(name) <= 60):
        return False
    # [2026-07-30 실측] 첫 토큰이 홑이니셜인 이름(`I. Gaul`·`P. Cintron`·`A. Rusin`)은
    # 이름(given name)이 잘려나간 **조각**이다 — 483 서명블록은 항상 이름을 온전히 적는다.
    # 조각은 식별에 쓸모가 없을뿐더러 같은 사람을 중복 표시하게 만든다.
    if len(tokens[0].rstrip(".")) < 2:
        return False
    # [2026-11-23] 끝 토큰이 홑이니셜이면 성이 잘린 조각이다(`John M.`).
    if len(tokens[-1].rstrip(".")) < 2:
        return False
    all_caps = all(t.rstrip(".").isupper() for t in tokens)
    if all_caps and not allow_caps:
        return False
    for i, tok in enumerate(tokens):
        if len(tok) > 20 or not re.fullmatch(r"[A-Z][a-zA-Z'\-]*\.?", tok):
            return False
        core = tok.rstrip(".")
        # [2026-11-23] 마침표는 이니셜(한 글자) 뒤에만 — `Grieg. Margaret M. Annes` 처럼 앞줄 낱말이
        # 마침표째 이름에 붙는 OCR 꼴을 막는다.
        if tok.endswith(".") and len(core) != 1:
            return False
        # 양식 어휘 — 대문자로 적힌 양식 낱말은 어디서든 거부. 첫 글자만 대문자인 낱말은 성(끝 토큰)
        # 자리일 때만 허용한다(`Jackson Y See` 의 See 는 성이다 — 종전엔 SEE 로 보고 버렸다).
        if core.upper() in _INSPECTOR_FORM_VOCAB:
            if core.isupper() or i != len(tokens) - 1:
                return False
        if all_caps:
            continue                              # 전부 대문자인 전자서명 이름 — 형태 검사 대상 아님
        if not _inspector_token_shape_ok(tok):   # 게이트① OCR 대소문자 혼동
            return False
    return True


def _inspector_name_in_text(name: str, text: str, *, exact: bool = False) -> bool:
    """안전장치 — 이름이 그 문서 전문 안에 **글자 그대로** 있는가.

    토큰은 철자·대소문자·마침표까지 원문과 같아야 하고, 토큰 사이만 공백 문자(띄어쓰기·줄바꿈)
    차이를 허용한다(서명 칸에서 이름이 줄바꿈으로 갈라진 `Robert J.\\nHam` 을 위해서). 앞뒤는 글자
    경계여야 한다(`Shafigq` 안의 `Shafig` 는 일치로 보지 않는다).
    exact=True는 검증된 JSON 입력에 쓰며 공백까지 같은 부분 문자열만 받는다.
    이 검사를 통과하지 못한 이름은 어떤 경로로 만들어졌든 내보내지 않는다 — 다른 문서·프로파일에서
    빌려오거나 철자를 고쳐 쓰는 경로가 생겨도 여기서 막힌다."""
    if exact:
        return bool(name and name.strip()) and name in text
    toks = [t for t in (name or "").split(" ") if t]
    if not toks or not text:
        return False
    rx = r"(?<![A-Za-z])" + r"\s+".join(re.escape(t) for t in toks) + r"(?![A-Za-z])"
    return re.search(rx, text) is not None


def _same_person_middle_initial(a: str, b: str) -> bool:
    """같은 문서에서 가운데 이니셜만 있고 없는 두 표기(`Madushini Dharmasena` ↔
    `Madushini N. Dharmasena`)인가 — 첫·끝 토큰이 같고 남는 토큰이 전부 홑이니셜."""
    ka, kb = _inspector_key(a).split(" "), _inspector_key(b).split(" ")
    if len(ka) == len(kb) or ka[0] != kb[0] or ka[-1] != kb[-1]:
        return False
    longer, shorter = (ka, kb) if len(ka) > len(kb) else (kb, ka)
    extra = list(longer[1:-1])
    for t in shorter[1:-1]:
        if t in extra:
            extra.remove(t)
        else:
            return False
    return all(len(t) == 1 for t in extra)


def _same_person_initial_vs_middle(a: str, b: str) -> bool:
    """`Thuy Thanh Nguyen` ↔ `Thuy T. Nguyen` — 토큰 수가 같고, 다른 자리는 한쪽이 홑이니셜이며
    다른 쪽 낱말이 그 글자로 시작할 때만. 둘 다 원문 그대로이고, 남기는 쪽은 먼저 나온 표기다."""
    ka, kb = _inspector_key(a).split(" "), _inspector_key(b).split(" ")
    if len(ka) != len(kb) or len(ka) < 3 or ka[0] != kb[0] or ka[-1] != kb[-1]:
        return False
    diff = [(x, y) for x, y in zip(ka[1:-1], kb[1:-1]) if x != y]
    return bool(diff) and all(
        (len(x) == 1 and y.startswith(x)) or (len(y) == 1 and x.startswith(y)) for x, y in diff)


def _same_person_hyphen_given(a: str, b: str) -> bool:
    """`Bao-Ngoc Nguyen` ↔ `Bao Nguyen` — 나머지 토큰이 같고 첫 토큰 하나가 다른 쪽 겹이름의 앞부분."""
    ka, kb = _inspector_key(a).split(" "), _inspector_key(b).split(" ")
    if len(ka) != len(kb) or ka[1:] != kb[1:] or ka[0] == kb[0]:
        return False
    return ka[0].split("-")[0] == kb[0] or kb[0].split("-")[0] == ka[0]


# 실사관 추출 사유 코드 — 빈칸으로 남는 행이 왜 비었는지(사람 확인 대상 분류용).
INSPECTORS_OK = "ok"
INSPECTORS_NO_TEXT = "no-text"                      # 전문이 없다
INSPECTORS_NO_SIGNATURE = "no-signature-block"      # 전문에 서명란(EMPLOYEE(S) SIGNATURE·Investigator)이 없다
INSPECTORS_REDACTED = "redacted"                    # 서명란은 있으나 이름이 (b)(6) 로 가려졌다
INSPECTORS_OCR_CONFLICT = "ocr-spelling-conflict"   # 같은 사람이 두 철자로 읽혔다 — 어느 쪽인지 모른다
INSPECTORS_PARSER_LIMIT = "parser-limit"            # 서명란은 있으나 이름 형식을 못 읽었다(OCR 훼손 등)


def _inspector_confirmed(body: str, name_start: int, title_end: int) -> bool:
    """앞의 서명 마커, 뒤의 날짜 또는 독립된 서명 줄 뒤 SEE REVERSE로 확인한다."""
    before = body[max(0, name_start - _INSPECTOR_MARKER_LOOKBEHIND):name_start]
    after = body[title_end:title_end + _INSPECTOR_DATE_LOOKAHEAD]
    if _INSPECTOR_MARKER_RE.search(before) or _INSPECTOR_DATE_RE.search(after):
        return True
    line_start = body.rfind("\n", 0, name_start) + 1
    return (not body[line_start:name_start].strip() and not after.partition("\n")[0].strip()
            and bool(_INSPECTOR_REVERSE_LINE_RE.search(after)))


# [12-24] 수신인란(업체 사람)·시스템 알림 편지 수신인은 실사관이 아니다. 앞쪽 쪽의 `SEE REVERSE`·`DATE ISSUED` 가 200자
# 안에 있으면 다음 쪽 머리말의 수신인 이름(`Dora K. Vennerly, Pharm.D., Pharmacist In Charge`)이 서명 마커 확증을 받아
# 학위 후보로 들어갔다(실측 6문서: 120705·98830·133066·91384·107407·186633). 서명란 이름은 FDA 직함(Investigator 등)이
# 붙으므로 **직함 없이 학위만으로 받은 후보**에만 이 제외를 건다 — 서명란 밖 이름은 넣지 않는 쪽이 기본이다.
_INSPECTOR_RECIPIENT_LABEL_RE = re.compile(
    r"WHOM\s+(?:THIS\s+)?RE[A-Za-z.\u25a0 ]{0,8}(?:\s*IS+\S{0,6})?|REPORT\s+I{1,2}S\S{0,6}", re.I)
_INSPECTOR_RECIPIENT_END_RE = re.compile(r"FIRM[ \t]*NAME|STREET[ \t]*A|CITY,|Sfflf|TYPE[ \t]+ESTAB", re.I)
_INSPECTOR_RECIPIENT_MAX_SPAN = 200
_INSPECTOR_LETTER_RE = re.compile(r"Subject:[ \t]*System[ \t]+Notification", re.I)
_INSPECTOR_LETTER_LEAD = 450                       # 편지 머리(날짜·수신인 주소) — `Subject:` 앞 글자 수
_INSPECTOR_COMPANY_TITLE_RE = re.compile(
    r"[\s,.\-]*(?:RPh[\s,.]*)?(?:Pharmacist|O[ \t]?wner|President|CEO\b|Chief\b|General[ \t]+Manager|Vice[ \t]+President"
    r"|Director|Proprietor|Founder|Chairman)", re.I)


def _inspector_recipient_zones(body: str) -> list[tuple[int, int]]:
    zones: list[tuple[int, int]] = []
    for m in _INSPECTOR_RECIPIENT_LABEL_RE.finditer(body):
        end = _INSPECTOR_RECIPIENT_END_RE.search(body, m.end(), m.end() + _INSPECTOR_RECIPIENT_MAX_SPAN)
        zones.append((m.start(), end.start() if end else m.end() + _INSPECTOR_RECIPIENT_MAX_SPAN))
    letter = _INSPECTOR_LETTER_RE.search(body)
    if letter:
        zones.append((max(0, letter.start() - _INSPECTOR_LETTER_LEAD), len(body)))
    return zones


def _inspector_is_firm_person(body: str, name_start: int, match_end: int, zones: list[tuple[int, int]]) -> bool:
    """직함 없이 학위만으로 잡힌 후보가 수신인란·편지 수신인이거나 업체 직함(Owner·Pharmacist In Charge…)이 붙었는가."""
    if any(lo <= name_start < hi for lo, hi in zones):
        return True
    return bool(_INSPECTOR_COMPANY_TITLE_RE.match(body, match_end))


def _inspector_strip_run(run: str) -> tuple[str, int]:
    """run → (이름, 앞에서 벗겨낸 글자 수). 왼쪽 양식 어휘를 벗기고 끝 토큰의 마침표(이니셜 아님)를 뗀다.

    토큰 사이 공백 문자(개행 포함)는 띄어쓰기 한 칸으로 모은다 — 저장 이름은 원문 토큰 그대로다."""
    tokens = run.split()
    offset = 0
    rest = run
    # 전자서명 꼬리(`Feonen-S`)가 붙은 토큰까지는 앞줄 서명 잔여물이다 — 그 뒤부터가 이름 후보.
    glued = [i for i, t in enumerate(tokens) if t.rstrip(".").endswith("-S")]
    drop = glued[-1] + 1 if glued else 0
    while tokens and (drop > 0 or tokens[0].rstrip(".").upper() in _INSPECTOR_FORM_VOCAB):
        drop = max(0, drop - 1)
        idx = rest.find(tokens[0])
        cut = idx + len(tokens[0])
        while cut < len(rest) and rest[cut].isspace():
            cut += 1
        offset += cut
        rest = rest[cut:]
        tokens = tokens[1:]
    if tokens and tokens[-1].endswith(".") and len(tokens[-1].rstrip(".")) >= 2:
        tokens[-1] = tokens[-1].rstrip(".")      # `Raju.`(쉼표를 마침표로 읽은 OCR) → `Raju`
    return " ".join(tokens), offset


def _extract_483_inspectors_detail(text: str) -> tuple[list[str], str]:
    """`_extract_483_inspectors` 의 본체 — (이름 목록, 사유 코드). 사유는 이름이 있으면 `ok`.

    일일 수집·과거분 백필·OCR 복구·전문 백필·실사관 재추출 도구가 모두 이 함수(또는 이름만 돌려주는
    `_extract_483_inspectors`)를 부른다 — 규칙을 다른 곳에 베끼지 않는다.
    """
    body = text or ""
    if not body.strip():
        return [], INSPECTORS_NO_TEXT
    # (위치, 이름) — 서명 칸 이름(직함·학위·전자 양식) 먼저, 전자서명(PIV) 줄은 뒤에. 같은 사람의 두
    # 표기는 앞(인쇄된 이름)이 남는다.
    primary: list[tuple[int, str]] = []
    zones = _inspector_recipient_zones(body)
    for m in _INSPECTOR_EXT_CANDIDATE_RE.finditer(body):
        name, offset = _inspector_strip_run(m.group("run"))
        if not _valid_inspector_name(name):
            continue
        name_start = m.start("run") + offset
        end = m.end("title") if m.group("title") else m.end("degree")
        if not _inspector_confirmed(body, name_start, end):
            continue                                   # 확증 없음 — 산문 오탐 방지
        if not m.group("title") and _inspector_is_firm_person(body, name_start, end, zones):
            continue                                   # 수신인란·업체 직함 — 실사관 아님
        primary.append((name_start, name))
    for m in _INSPECTOR_EFORM_RE.finditer(body):
        name, offset = _inspector_strip_run(m.group("run"))
        # 전자 양식 서명 칸은 머리말 바로 뒤라 겹성(`Milton J De Jesus Tavarez`)까지 5토큰을 받는다.
        if not _valid_inspector_name(name, max_tokens=5):
            continue
        primary.append((m.start("run") + offset, name))   # 서명 칸 머리말 자체가 확증
    primary.sort(key=lambda p: p[0])
    piv: list[str] = []
    for m in _INSPECTOR_PIV_RE.finditer(body):
        name, _ = _inspector_strip_run(m.group("run"))
        if not _valid_inspector_name(name, allow_caps=True):
            continue
        lo = max(0, m.start() - _INSPECTOR_PIV_CONTEXT_WINDOW)
        if not _INSPECTOR_PIV_CONTEXT_RE.search(body, lo, m.end() + _INSPECTOR_PIV_CONTEXT_WINDOW):
            continue
        # 전자서명 줄은 글씨가 작아 OCR 이 앞 글자를 잘라 먹는다(실측 `MONE E. PITTS` ← SIMONE).
        # 그래서 ①인쇄된 이름(primary)과 비슷하면 버리고(인쇄된 이름이 기준) ②같은 표기가 문서에
        # **두 번 이상** 그대로 나올 때만 받는다 — 쪽마다 따로 읽힌 판독이 일치해야 믿는다.
        if any(SequenceMatcher(None, _inspector_key(name), _inspector_key(p)).ratio()
               >= _INSPECTOR_NEAR_DUP_RATIO for _, p in primary):
            continue
        if len(re.findall(r"(?<![A-Za-z])" + re.escape(m.group("run")) + r"[ \t]+-S(?![A-Za-z])",
                          body)) < 2:
            continue
        piv.append(name)
    out: list[str] = []
    seen: set[str] = set()
    for name in [n for _, n in primary] + piv:
        key = _inspector_key(name)
        if key in seen or any(_same_person_middle_initial(name, o)
                              or _same_person_initial_vs_middle(name, o)
                              or _same_person_hyphen_given(name, o) for o in out):
            continue
        seen.add(key)
        out.append(name)
        if len(out) >= _INSPECTOR_MAX_CANDIDATES:
            break                                      # 병리적 입력 상한(중복 정리 전 원시분)
    # 앞 낱말이 OCR 잡음인 긴 표기(`Qvrtee Margaret M. Annes`, 서명 칸 7번 중 1번)와 그 뒷부분 이름
    # (`Margaret M. Annes`, 4번)이 함께 있으면, 서명 칸 후보로 **더 자주** 읽힌 뒷부분 이름을 남긴다.
    # 횟수가 같으면 종전대로 긴 쪽(조각 흡수)이다.
    cand_count: dict[str, int] = {}
    for _, n in primary:
        cand_count[_inspector_key(n)] = cand_count.get(_inspector_key(n), 0) + 1
    keys = {n: _inspector_key(n).split(" ") for n in out}
    out = [n for n in out if not any(
        o != n and len(keys[o]) < len(keys[n]) and keys[n][-len(keys[o]):] == keys[o]
        and cand_count.get(" ".join(keys[o]), 0) > cand_count.get(" ".join(keys[n]), 0)
        for o in out)]
    final = _dedupe_inspector_names(out)
    # 안전장치 — 전문에 글자 그대로 없는 이름은 버린다(위 경로는 원문 조각만 쓰지만 계약으로 고정).
    final = [n for n in final if _inspector_name_in_text(n, body)]
    if final and not _inspector_names_are_consistent(final):
        # 게이트② 문서 내 합의 — 같은 이름이 두 철자로 읽힌 문서는 통째로 버린다.
        # (조각 흡수 **뒤에** 판정한다: 조각은 정상적으로 부분 일치하므로 먼저 걸러야
        #  근사 중복 판정이 오작동하지 않는다. 순서가 계약이다.)
        return [], INSPECTORS_OCR_CONFLICT
    if final:
        return final[:_INSPECTOR_MAX_RESULTS], INSPECTORS_OK
    if not _SIGNATURE_BLOCK_RE.search(body):
        return [], INSPECTORS_NO_SIGNATURE
    if any(_INSPECTOR_REDACTION_RE.search(body, max(0, m.start() - 300), m.end() + 300)
           for m in _INSPECTOR_MARKER_RE.finditer(body)):
        return [], INSPECTORS_REDACTED
    return [], INSPECTORS_PARSER_LIMIT


def _extract_483_inspectors(text: str) -> list[str]:
    """483 PDF **원시**(청소 전) 텍스트 → 서명블록 실사관 이름 목록(등장 순서·중복 제거).

    ★실사관 추출의 **유일한 공통 함수**다 — 일일 수집(`collect_fda_483`)·과거분 백필
    (`collect_fda_backfill`)·OCR 복구(`backfill_483_ocr_recovery._rebuild_item`)·전문 백필
    (`backfill_483_body_full`)·저장 전문 재추출(`backfill_483_inspectors_from_body`)이 모두 이것을 부른다.

    반드시 `_clean_observation_detail`/`_FDA483_FOOTER_RE` 로 청소하기 **전** 텍스트에서
    호출해야 한다 — 그 청소 로직은 서명블록을 지우는 것이 목적이고(발행 게이트가 그 결과에
    의존) 이 함수와는 반대 방향이다. 순수 함수·부작용 없음·네트워크 없음.

    계약: 이름 문법(`_valid_inspector_name`)을 통과하고, 서명블록 문맥 교차 확증(직함 뒤
    60자 이내 날짜 **또는** 이름 앞 200자 이내 서명블록 마커) 중 하나라도 만족해야 채택한다.
    ★돌려주는 모든 이름은 **그 text 안에 글자 그대로 있다**(`_inspector_name_in_text`) — 다른 문서·
    실사관 프로파일에서 빌려오거나 철자를 고치지 않는다. `(b)(6)` 가림은 이름으로 만들지 않는다.

    최대 `_INSPECTOR_MAX_RESULTS`명. 어떤 예외도 밖으로 던지지 않는다(입력이 비정상이어도
    빈 리스트 — 이름을 지어내거나 추측 보정하지 않는다: 확신이 없으면 빈 리스트가 정답).
    """
    try:
        return _extract_483_inspectors_detail(text)[0]
    except Exception:  # noqa: BLE001 — 어떤 실패도 이름을 지어내는 대신 빈 리스트로 degrade
        return []


# ── [483 상세 쪽 넘김 이어붙이기 2026-11-10] ──────────────────────────────────────────
# 관찰 하나가 여러 쪽에 걸치면 종전 `_clean_observation_chunk` 는 **첫 쪽 바닥의 서명란에서**
# 잘랐다 — 다음 쪽에 이어지는 본문이 통째로 사라졌다(실측 11-10: 저장된 상세 10,585건 중
# 문장이 온전히 끝나는 것은 48%뿐, fda483-195241 obs#4 는 "For example," 뒤가 없다).
# 서명란 이름은 마커보다 **앞** 줄에 찍히는 일이 많아(`Pratik S. Upadhyay, DDC Investigator`
# → 그 뒤에 SEE REVERSE) 이름까지 상세 꼬리에 남았다.
#
# 수리: 쪽 바닥(서명란·양식 줄·`Page N of M`)부터 다음 쪽 머리말(… `TYPE ESTABLISHMENT
# INSPECTED` + 주소·시설 유형 값 줄)까지를 걷어내고 본문을 이어 붙인다.
# ★표제(deficiency)는 종전 경로 그대로 만든다 — 이 수리는 **상세만** 늘린다. 이어 붙인 상세가
#   종전 상세로 시작하지 않으면(경계 판정이 어긋난 것) 종전 상세를 그대로 쓴다(회귀 0 방향).
# ★쪽 경계를 확신할 수 없으면(서명란 마커가 없거나 다음 쪽 본문 재개 줄을 못 찾으면) 그 자리에서
#   종전처럼 자른다 — 지어내지 않는다.
_PAGE_BLOCK_WINDOW = 2000        # 머리말 끝 앞 이 범위 안에서 서명란 시작을 찾는다(서명란+머리말 실측 ~1,100자)
_PAGE_HEADER_WINDOW = 1200       # 머리말 끝 뒤 이 범위 안에서 본문 재개 줄을 찾는다
# [11-11] 스캔 판독이 머리말 끝 낱말을 깨뜨린 꼴도 닻으로 받는다 — 실측 `TYPE ESTABUSHMEITT INSPECTED`
# (162642)·`TYPE ESTAllUSHMENT NSPECTEO`(112298)·`lYPE ESTIIIIUS-NT II'ISPEC'II!D`(84656). 깨진 꼴은
# 대문자 고정(`YPE` + `EST…` + 낱말 하나)이라 산문과 겹치지 않고, 닻은 앞쪽 서명란이 있어야만 쓰인다.
_PAGE_HEADER_END_RE = re.compile(
    r"(?i:TYPE\s+(?:OF\s+)?ESTABLISHMENT\s+INSPECTED)"
    r"|(?-i:\S?YPE\s+(?:OF\s+)?EST[A-Za-z!|'£$\-]{5,12}\s+[A-Za-z!|'£$\-]{5,14})")
# 서명란 이름줄 — `<이름>, [약칭] <직함>`. 약칭(DDC·ORA 등 대문자 2~5자)이 끼면 종전 푸터
# 정규식(`,\s*Investigator`)이 못 잡았다. 직함 뒤에 사람 이름이 오면 산문(`…, Investigator
# Smith noted`)이므로 제외한다(종전 푸터 정규식과 같은 조건).
# 실사관 이름 추출(`_INSPECTOR_TITLES`)보다 넓다 — 여기는 **지우는** 용도라 CBER 심사관 직함까지
# 받는다(11-10 dry-run 실측 `Susan S. Butler, Staff Fellow`·`Jacob L. Bitterman, Biological Reviewer`).
_SIGNER_TITLES = _INSPECTOR_TITLES + (
    "Staff Fellow", "Biological Reviewer", "Reviewer", "Medical Officer", "Pharmacologist",
    "Engineer", "Program Specialist", "Supervisory Consumer Safety Officer",
)
_SIGNER_TITLE_RE = re.compile(
    r",[ \t]*(?:[A-Z]{2,5}[ \t]+)?(?:" + "|".join(re.escape(t) for t in _SIGNER_TITLES)
    + r")\b(?![ \t]+[A-Z][a-z])")
# 깨진 서명란 꼬리 — `SIGNATURE` 가 `aeGNATURE`·`'NATURE,` 로, 머리말 첫 낱말 `DISTRICT` 가 끝에 남는다.
_DETAIL_TAIL_JUNK_RE = re.compile(r"(?-i:[A-Za-z']{0,4}NATURE\b|\bDISTRICT\b|\bOF THIS PAGE\b)")
_SIGNER_NAME_BEFORE_RE = re.compile(r"(?:[A-Z][A-Za-z'.\-]*[ \t]+){0,3}[A-Z][A-Za-z'.\-]*[ \t]*$")
_CITY_ZIP_LINE_RE = re.compile(r",.*\b\d{5}(?:-\d{4})?\b|,\s*(?:India|China|USA|United States)\b")


def _signer_cut(text: str, start: int = 0, end: int | None = None) -> int | None:
    """[start, end) 안 첫 서명란 이름줄의 시작 위치(이름 토큰까지 포함). 없으면 None."""
    m = _SIGNER_TITLE_RE.search(text, start, len(text) if end is None else end)
    if not m:
        return None
    line_start = text.rfind("\n", 0, m.start()) + 1
    nm = _SIGNER_NAME_BEFORE_RE.search(text, max(line_start, start), m.start())
    return nm.start() if nm else m.start()


def _footer_start(text: str, lo: int, hi: int) -> int | None:
    """쪽 번호(hi) 앞 서명란 블록의 시작. 마커가 하나도 없으면 None(쪽 경계로 보지 않는다)."""
    cands: list[int] = []
    m = _footer_cut(text, lo, hi)
    if m:
        cands.append(m.start())
    s = _signer_cut(text, lo, hi)
    if s is not None:
        cands.append(s)
    return min(cands) if cands else None


def _is_resume_line(line: str, est_hint: str) -> bool:
    """다음 쪽 머리말 뒤 본문이 다시 시작하는 줄인가(머리말 값 줄·표 조각이 아닌가)."""
    s = line.strip()
    if re.match(r"(?:Specifically|For example|In addition|Additionally)\b", s):
        return True                          # 관찰 본문의 전형적 첫 낱말 — 짧아도 재개다
    if len(s) < 25:
        return False
    letters = [c for c in s if c.isalpha()]
    if not letters or sum(c.islower() for c in letters) < 0.5 * len(letters):
        return False
    if gf._FDA483_LABEL_RE.search(s) or _CITY_ZIP_LINE_RE.search(s):
        return False
    if est_hint and re.sub(r"\s+", "", est_hint).lower() in re.sub(r"\s+", "", s).lower():
        return False
    if _looks_like_est_value(s, est_hint):
        return False
    return True


def _est_words(text: str) -> list[str]:
    return [w[:-1] if w.endswith("s") and len(w) > 3 else w
            for w in re.findall(r"[a-z]+", (text or "").lower())]


def _looks_like_est_value(line: str, est_hint: str) -> bool:
    """머리말 `시설 유형` 값 줄이 힌트와 표기만 다른 꼴인가(`Producer of Sterile and Non-Sterile Drugs`
    ↔ 힌트 `Producer of Sterile and Non Sterile Drug Products`, 실측 162642). 낱말 8개 이하이고
    그 80% 이상이 힌트 낱말이면 값 줄이다 — 본문 첫 줄로 받지 않는다."""
    words = _est_words(line)
    if not est_hint or not words or len(words) > 8:
        return False
    hint = set(_est_words(est_hint))
    return sum(w in hint for w in words) >= 0.8 * len(words)


# [11-11] 깨진 꼴(`FOOD AND DRUG ADMINlSTRATION`·`FOOD ANO DRUG`·`DEPARTMENT OF HEALm AND`)도 받는다 —
# 실측 162642·77669·91384·85899. 대문자 고정이라 산문 "Food and Drug Administration" 은 걸리지 않는다.
# [11-11] 깨진 닻으로 이은 쪽에서 재개 줄을 찾다가 **다음 관찰 표제**(앵커가 판독 잡음으로 못 잡힌
# `OBSERVATION· 5`, 실측 83807)를 만나면 이 관찰은 끝난 것이다 — 그 뒤 본문을 앞 관찰에 붙이지 않는다.
# 정상 닻(아래 EXACT)으로 잇는 종전 경로에는 걸지 않는다 — 이미 저장된 상세가 다시 읽기에서 짧아지지 않게
# (실측 110129 obs10: 종전 경로가 `OBSERVATlON 11` 뒤 본문을 이어 왔다).
_OBS_HEADING_LINE_RE = re.compile(r"\s*OBSERV\S{2,6}?\W{0,3}\s*(?:#|No\.?)?\s*[0-9IlL|]{1,3}\b", re.I)
_PAGE_HEADER_END_EXACT_RE = re.compile(r"TYPE\s+(?:OF\s+)?ESTABLISHMENT\s+INSPECTED", re.I)
_PAGE_HEADER_START_EXACT_RE = re.compile(r"(?-i:FOOD AND DRUG ADMINISTRATION|DEPARTMENT OF HEALTH AND HUMAN SERVICES)")
_PAGE_HEADER_START_RE = re.compile(
    r"(?-i:FOOD AND DRUG ADMINISTRATION|DEPARTMENT OF HEALTH AND HUMAN SERVICES"
    r"|F[O0]{2}[DO0]\s+AN[DO0]\s+DR[UV][GC]\s+AD[A-Za-z!|'\\/.\-]{6,14}"
    r"|DEPA[A-Za-z!|'\\:.\-]{2,10}\s*OF\s*HEA[A-Za-z!|'.\-]{1,4}\s+AN[DO0]\b)")


def _is_header_value_line(line: str, est_hint: str) -> bool:
    """머리말 블록의 줄인가 — 양식 낱말·이메일·시설 유형 값·FEI 번호."""
    s = line.strip()
    if not s:
        return False
    if gf._FDA483_LABEL_RE.search(s) or _PAGE_HEADER_START_RE.search(s) or _EMAIL_RE.search(s):
        return True
    if re.fullmatch(r"[\d\s()\-./]{6,}", s):            # 전화·FEI·날짜 범위만 있는 줄
        return True
    return bool(est_hint) and re.sub(r"\W+", "", est_hint).lower() == re.sub(r"\W+", "", s).lower()


def _resume_after_header_block(seg: str, start: int, est_hint: str, stop_at_heading: bool = False) -> int | None:
    """머리말 첫 줄 뒤 창 안에서, **마지막** 머리말 줄 다음에 오는 첫 본문 재개 줄의 위치."""
    end = min(len(seg), start + _PAGE_HEADER_WINDOW)
    lines: list[tuple[int, str]] = []
    p = seg.find("\n", start)
    while p != -1 and p < end:
        nxt = seg.find("\n", p + 1)
        lines.append((p + 1, seg[p + 1: nxt if nxt != -1 else len(seg)]))
        p = nxt
    # 머리말 줄은 **확실한 본문 줄**(소문자·전형적 첫 낱말로 시작) 앞에서만 센다 — 본문 속 날짜만 있는
    # 줄 같은 것이 머리말로 오인돼 재개 위치를 뒤로 밀지 않게.
    strong = next((i for i, (_o, ln) in enumerate(lines)
                   if re.match(r"\s*(?:[a-z]|Specifically\b|For example\b)", ln)
                   and not _is_header_value_line(ln, est_hint)), len(lines))
    last_hdr = -1
    for i, (_off, line) in enumerate(lines[:strong]):
        if _is_header_value_line(line, est_hint):
            last_hdr = i
    for off, line in lines[last_hdr + 1:]:
        if stop_at_heading and _OBS_HEADING_LINE_RE.match(line):
            return None                      # 다음 관찰 표제(앵커로 못 잡힌 꼴) — 이 관찰은 여기서 끝났다
        if _is_resume_line(line, est_hint) and not _is_header_value_line(line, est_hint):
            return off
    return None


def _body_between_blocks(seg: str, lo: int, fs: int, anchor_end: int, est_hint: str,
                         new_sentence_ok: bool) -> tuple[int, int, int] | None:
    """서명란(fs)과 다음 머리말 사이에 낀 본문의 (앞 블록 시작, 본문 시작, 본문 끝). 없으면 None.

    머리말 → 서명란 → 본문 순서의 쪽이 이어지면 앞 쪽 서명란부터 뒤 쪽 머리말까지를 한 경계로 보고
    그 사이의 한 쪽 본문을 통째로 버렸다(2026-12-24)."""
    ls = _signer_lines_start(seg, max(lo, fs - _PAGE_BLOCK_WINDOW), seg.rfind("\n", 0, fs) + 1)
    if ls < lo or _is_prose_line(seg[ls:fs]):
        ls = fs
    start = _header_block_start(seg, max(lo, fs - _PAGE_BLOCK_WINDOW), ls, est_hint)
    body = _footer_block_resume(seg, fs, seg[lo:start].rstrip(), est_hint, mark_from=ls,
                                new_sentence_ok=new_sentence_ok)
    if body is None or body >= anchor_end:
        return None
    nl = seg.find("\n", anchor_end)
    eol = len(seg) if nl == -1 else nl + 1
    header = _header_block_start(seg, body, eol, est_hint)
    if not body < header < eol:
        return None
    inner = _footer_start(seg, body, header)         # 낀 쪽의 서명란 — 남기면 뒤에서 거기까지만 살아남는다
    if inner is not None:
        header = max(body, _signer_lines_start(seg, body, max(body, seg.rfind("\n", 0, inner) + 1)))
    # 서명자 이름·주소 판독 잔재만 있는 자리는 본문이 아니다 — 글줄이 하나는 있어야 한다.
    real = any(_is_long_prose(ln, 6) and _is_prose_line(ln) and not _BROKEN_SIGNER_RE.search(re.sub(r"\s+", "", ln))
               and not _GARBLED_NOTICE_RE.search(ln) and not _FORM_483_NOTICE_RE.search(ln)
               for ln in seg[body:header].splitlines())
    return (start, body, header) if real else None


def _join_483_pages(seg: str, est_hint: str = "", next_follows: bool = False, keep_between: bool = True) -> str:
    """관찰 구간에서 쪽 경계 블록(서명란~다음 쪽 머리말)을 걷어내고 본문을 잇는다(순수 함수).

    경계는 **다음 쪽 머리말의 끝**(`TYPE ESTABLISHMENT INSPECTED`)을 닻으로 찾는다 — 쪽 번호
    (`Page 1 of 5`)는 스캔 판독이 `Page lof5` 처럼 깨뜨려 닻으로 못 쓴다(11-10 dry-run 실측).
    닻 앞 `_PAGE_BLOCK_WINDOW` 안 가장 이른 서명란·양식 마커부터 닻 뒤 본문 재개 줄 직전까지를
    걷어낸다. 닻이 없으면 입력을 그대로 돌려준다(뒤의 `_clean_observation_chunk` 가 첫 서명란에서
    자르므로 = 종전 동작). 재개 줄을 못 찾으면 그 쪽 서명란에서 잘라 끝낸다."""
    out: list[str] = []
    cursor = 0
    pos = 0
    while True:
        hdr = _PAGE_HEADER_END_RE.search(seg, pos)
        hs = _PAGE_HEADER_START_RE.search(seg, pos)
        if hs and (not hdr or hdr.start() - hs.start() > _PAGE_HEADER_WINDOW):
            # 머리말 끝 낱말을 스캔 판독이 빠뜨린 쪽(11-10 표본 대조 실측 195637·195665) — 머리말
            # **첫** 줄을 닻으로 삼고, 그 뒤 머리말 줄(양식 낱말·이메일·시설 유형 값)이 끝난 다음의
            # 본문 재개 줄을 찾는다.
            fs = _footer_start(seg, max(cursor, hs.start() - _PAGE_BLOCK_WINDOW), hs.start())
            if fs is None:
                pos = hs.end()
                continue
            resume = _resume_after_header_block(seg, hs.end(), est_hint,
                                                stop_at_heading=not _PAGE_HEADER_START_EXACT_RE.match(hs.group(0)))
            between = keep_between and _body_between_blocks(seg, cursor, fs, hs.end(), est_hint, next_follows)
            if between:
                out += [seg[cursor:between[0]], "\n", seg[between[1]:between[2]]]
            else:
                out.append(seg[cursor:fs])
            if resume is None:
                return "".join(out)
            out.append("\n")
            cursor = pos = resume
            continue
        if not hdr:
            out.append(seg[cursor:])
            break
        fs = _footer_start(seg, max(cursor, hdr.start() - _PAGE_BLOCK_WINDOW), hdr.start())
        if fs is None:                       # 마커 없는 머리말 낱말 — 쪽 경계로 보지 않는다
            pos = hdr.end()
            continue
        between = keep_between and _body_between_blocks(seg, cursor, fs, hdr.end(), est_hint, next_follows)
        if between:
            out += [seg[cursor:between[0]], "\n", seg[between[1]:between[2]]]
        else:
            out.append(seg[cursor:fs])
        nl = seg.find("\n", hdr.end())
        resume = None
        fuzzy = not _PAGE_HEADER_END_EXACT_RE.match(hdr.group(0))
        while nl != -1 and nl < hdr.end() + _PAGE_HEADER_WINDOW:
            nxt = seg.find("\n", nl + 1)
            line = seg[nl + 1: nxt if nxt != -1 else len(seg)]
            if fuzzy and _OBS_HEADING_LINE_RE.match(line):
                break                        # 다음 관찰 표제 — 이 관찰은 이 쪽에서 끝났다
            if _is_resume_line(line, est_hint):
                resume = nl + 1
                break
            nl = nxt
        if resume is None:
            return "".join(out)              # 이 관찰은 이 쪽에서 끝났다(뒤는 머리말뿐)
        out.append("\n")
        cursor = pos = resume
    return "".join(out)


# ── [483 상세 쪽 넘김 2단 2026-11-11] 머리말 닻이 없거나 서명란 **뒤**에 머리말이 오는 쪽 ─────────
# `_join_483_pages` 는 "서명란 → 머리말(닻) → 본문" 순서만 잇는다. 다시 읽기 뒤 잘림 띠에 남은 관찰을
# 원문과 대조하니(11-11 진단 63건) 텍스트층이 쪽 블록을 다른 순서로 내놓는 꼴이 남아 있었다.
#   ① 머리말 → 서명란 → 본문 (104451 obs2 `…TYPE ESTABLISHMENT INSPECTED / Producer of… / SEE REVERSE
#      … PAGE 3 OF 5PAGES / e)no environmental monitoring…`, 84656·106706·175135 같은 꼴)
#   ② 서명란 → 라벨 없는 머리말 값 → 본문 (96388 obs2 `…check of the / EMPLOYEE(S) SIGNATURE … /
#      3012038236 / Austin, TX / pressure differential only documents…`), 머리말 값 → 서명란 → 본문
#      (82819 obs2 `…Donor Center / SEE REVERSE / … OF THIS PAGe / c) Case ID# …`)
# 어느 꼴이든 닻이 없어 서명란에서 잘렸다. 여기서는 **서명란 블록 자체**를 닻으로 삼는다.
# ★확신 조건(하나라도 어긋나면 그 자리에서 종전처럼 자른다 — 지어내지 않는다):
#   · 블록 안에 서로 다른 서명란·양식 마커가 2종 이상(`SEE REVERSE`+`OF THIS PAGE` 등) — 본문 속
#     `…, Investigator` 한 번으로는 쪽 경계로 보지 않는다.
#   · 블록 뒤 첫 **산문 줄**(소문자 낱말 3개 이상, 서명·양식 고지 아님)이 이어지는 본문다워야 한다:
#     소문자로 시작(낱말이 쪽에서 끊김)·항목 표지(`c)`·`e)`·`•`·`ii.`)·`Specifically` 류로 시작해야 한다.
#     대문자 새 문장(다음 관찰 번호가 이어질 때만 예외, `new_sentence_ok`)·양식 뒷면 고지(`The observations of objectionable…`)·회신 편지(`Date: …`·`Dear …`)·
#     다음 관찰 표제(`OBSERVATION· 5`)는 붙지 않는다.
#   · 블록 바로 앞이 머리말(닻 줄부터 서명란까지 산문 줄 없음)이면 머리말도 함께 걷는다.
# 블록과 재개 줄 사이의 짧은 비산문 줄(표 칸·서명 스탬프 판독 잔재)은 함께 걷힌다.
_FOOTER_JOIN_WINDOW = 1500        # 서명란 시작 뒤 이 범위 안에서 재개 줄을 찾는다(서명자 15명 블록 실측 ~900자)
# 낱말 하나짜리 마커는 대문자 고정이다 — 산문 `Previously`·`signature` 를 마커로 세지 않게.
_FOOTER_MARK_RE = re.compile(
    r"(?i:\bSEE\s*RE\s*VERSE\b|\bOF\s*-?\s*TH[I1l]S\s*(?:PAGE|\[?\S?A[GC]E)\b|\bDATE\s*[I1l]SSU"
    r"|\bFORM\s+[FT]DA\s*\S|\bPREVIOUS\s+EDITION|\bINSPECTIONAL\s+OBSERVATION|\bPAGE\s*\S{1,3}\s*OF\s*\S{1,3}\s*PAGES?\b)"
    r"|(?-i:EMP\S{0,6}?O[YV]|SIGNAT|PREVIOUS|EDITION|EDmON|INSPECTIONAL|\bSEE\b|\bREVERSE\b)")
_FORM_NOTICE_SKIP_RE = re.compile(
    r"inspectional\s+observations|final\s+agency\s+determination|regarding\s+your\s+compliance"
    r"|objection\s+regarding|corrective\s+action\s+in\s+response|FDA\s+representative|address\s+above"
    r"|phone\s+number|This\s+document\s+lists|DURING\s+AN\s+INSPECTION"
    r"|Industry\s*I\s*n\s*f|www\.|fda\s*\.\s*gov|\bgov\s*/|\S@\S|Fax\s*:", re.I)
_FORM_NOTICE_END_RE = re.compile(
    r"objectionable\s+conditions|Section\s+704|Pursuant\s+to|^\s*(?:Dear\b|Date\s*:|Subject\s*:)", re.I)
_CONTINUATION_START_RE = re.compile(
    r"\s*(?:[a-z]|[•·\-–*]|\(?[A-Za-z0-9]{1,3}[).]|[ivxIVX]{1,4}[.)\-]"
    r"|(?:Specifically|For example|In addition|Additionally|Furthermore|However)\b)")
_LOWER_WORD_RE = re.compile(r"(?<![A-Za-z])[a-z]{3,}(?![A-Za-z])")
# 공백을 지운 줄에서 찾는 서명자 직함 — 본문 `investigation` 과 갈리게 `…gator`/`…gato` 꼴만.
_SPACED_SIGNER_RE = re.compile(
    r"(?i)vest[il1]ga?t[o0]|Microbiolog[i1]st|ConsumerSafety|Nat[i1]onalExpert|\bCSO\b")


def _is_prose_line(line: str) -> bool:
    s = line.strip()
    if len(_LOWER_WORD_RE.findall(s)) < 3 or _FORM_NOTICE_SKIP_RE.search(s):
        return False
    visible = re.sub(r"\s+", "", s)
    if sum(c.isalpha() for c in visible) < 0.7 * len(visible):
        return False                                 # 서명 스탬프·괘선 판독 잔재(기호 투성이)
    if len(visible) < 80 and _SPACED_SIGNER_RE.search(visible):
        return False                                 # 글자 사이가 벌어진 서명자 줄(`Gayl e S La wson , I n ve s tig ato r`)
    if re.match(r"\s*TO\s*:", s):
        return False                                 # 머리말 수신인 줄
    return not (_SIGNER_TITLE_RE.search(s) or _FOOTER_MARK_RE.search(s))


# 앞 글이 쉼표·쌍점에서 끊겼다(`Specifically,`) — 다음 쪽 첫 줄은 이 관찰의 이어짐이다.
_OPEN_ENDED_RE = re.compile(r"[,:;]\s*$")


# 대문자 새 문장을 받을 때만 쓰는 되짚기 — 깨진 양식 줄(`Producer of sterile and non-st erile drug`·
# `Philip ltrei ter, l nveetigator`)은 건너뛰고, 양식 고지·관찰 표제는 이어짐으로 보지 않는다.
_FORM_VOCAB = ("ADDRESS", "PHONE", "NUMBER", "INSPECTION", "INDIVIDUAL", "REPORT", "ISSUED", "STREET", "COUNTRY",
               "ESTABLISHMENT", "INSPECTED", "DEPARTMENT", "SERVICES", "ADMINISTRATION", "DISTRICT", "OFFICE",
               "EMPLOYEE", "SIGNATURE", "REVERSE", "OBSOLETE", "EDITION", "INSPECTIONAL", "OBSERVATIONS")
_GARBLED_NOTICE_RE = re.compile(
    r"lists\s+observations|observations\s+made|conditions\s+and\s+practices|front\s+of\s+th|check\s+box|Observations?\s+Annot", re.I)
# 의료기기용 양식 안내(`Use this check box to generate the required 483 statement on page 1`)의 판독 변형(실측 136642).
_FORM_483_NOTICE_RE = re.compile(r"\buse\s+t\w+\s+\W?c?he|83\s*\W?\s*.?ta.?\s?.?[e1]m"
    r"|^\W*\S?\s*for\s+me\S+\s+\S+\s+\S*bs\S+\W*$", re.I)
_BROKEN_SIGNER_RE = re.compile(
    r"(?i),?[il1]n?ve[a-z]{1,3}[il1]ga?t[o0]r|microb[il1]olog.{0,2}st|scient[il1]st|regulatoryofficer|fdacenterempl|empl.{0,2}oyeeof|(?-i:CSO)\b")


def _broken_form_words(line: str) -> int:
    """대문자 낱말 가운데 양식 라벨의 판독 변형 수(`OF,.ICE`·`INSP£CTIOM`)."""
    count = 0
    for token in re.findall(r"\S{4,}", line):
        if "REDAC" in token:                         # 가림 표기는 양식 라벨이 아니다(`INSPECTION` 과 닮았다)
            continue
        word = re.sub(r"[^A-Z]", "", token.translate(_HEADING_DIGIT_FIX))
        if len(word) >= 5 and len(word) >= 0.6 * len(token):
            count += any(abs(len(word) - len(v)) <= 3 and SequenceMatcher(None, word, v).ratio() >= 0.7
                         for v in _FORM_VOCAB)
    return count


def _prose_words(text: str) -> int:
    """소문자 낱말 수 — 머리말·서명란은 대부분 대문자라 관찰 글의 양을 잴 때 쓴다."""
    return len(re.findall(r"(?<![A-Za-z])[a-z]{2,}(?![A-Za-z])", text))


def _is_long_prose(line: str, words: int = 8) -> bool:
    """소문자 낱말이 여덟(`words`) 이상인 글줄 — 뒤에 머리말이 와도 머리말 값 줄이 아니다."""
    return _prose_words(line) >= words


def _is_broken_form_line(lines: list[str], est_hint: str) -> bool:
    """lines[0] 이 깨진 머리말 값·서명자 줄인가 — 뒤 몇 줄 안에 깨진 양식 라벨이 모여 있어도 그렇다."""
    line = lines[0]
    squashed = re.sub(r"[^A-Za-z]", "", line).lower()
    hint = re.sub(r"[^A-Za-z]", "", est_hint or "").lower()
    if re.search(r"fdagov|hhsgov|industryinf", squashed):    # 벌어진 `I n dust r y I nfo r mat i on: www.fda. g ov`
        return True
    if hint and len(squashed) <= len(hint) + 4 and SequenceMatcher(
            None, squashed, hint[:len(squashed)]).ratio() >= 0.8:
        return True
    if re.match(r"(?i)\W*[il1]\w{2,4}[a-z]{1,4}ry\s+[il1]n\S+", line):    # `lndustry lnformation: www.fda…`
        return True
    if len(line.strip()) < 80 and _BROKEN_SIGNER_RE.search(re.sub(r"\s+", "", line)):
        return True
    near = [_broken_form_words(ln) for ln in lines[1:] if ln.strip()][:8]
    return (_broken_form_words(line) >= 2 or sum(near[:_HEADER_VALUE_LOOKAHEAD]) >= 2
            or sum(near) >= 4)


def _starts_with_title(lines: list[str]) -> bool:
    """첫 문장 바로 뒤가 `Specifically,` 인가 — 표제가 앞선 **다른 관찰**의 시작이다(실측 97132·100127)."""
    text = " ".join(ln.strip() for ln in lines[:8])
    m = re.search(r"[.!?]\s+", text)
    return bool(m and re.match(r"Specifically\b", text[m.end():]))


def _footer_block_resume(text: str, fs: int, before: str, est_hint: str,
                         mark_from: int | None = None, new_sentence_ok: bool = False) -> int | None:
    """서명란 시작(fs) 뒤 본문 재개 줄의 시작 위치. 확신 조건을 못 넘으면 None.

    마커 종류는 `mark_from`(서명란 블록 맨 윗줄, 기본 fs)부터 센다 — [11-26 191183] 첫 잘림 마커가
    `FORM FDA` 이고 그 위 줄들(`SEE` / 이름 / `REVERSE OF` / 이름 / `THIS PAGE`)이 서명란인 쪽에서,
    fs 부터만 세면 마커가 1종뿐이라 잇지 못하고 관찰이 그 쪽 끝에서 잘렸다.

    `new_sentence_ok`: 대문자로 시작하는 새 문장(`Your firm has failed…`)도 받는다 — 부르는 쪽이 다음
    관찰 번호로 이 관찰의 이어짐임을 확인했을 때만 켠다."""
    end = min(len(text), fs + _FOOTER_JOIN_WINDOW)
    p = text.find("\n", fs)
    while p != -1 and p < end:
        nxt = text.find("\n", p + 1)
        line = text[p + 1: nxt if nxt != -1 else len(text)]
        if _FORM_NOTICE_END_RE.search(line) or _OBS_HEADING_LINE_RE.match(line):
            return None                              # 양식 뒷면 고지·회신 편지·다음 관찰 표제 — 관찰은 여기서 끝났다
        if _is_prose_line(line) and not _is_header_value_line(line, est_hint) \
                and not _looks_like_est_value(line, est_hint):
            lo = fs if mark_from is None else min(mark_from, fs)
            marks = {m.group(0).upper()[:5] for m in _FOOTER_MARK_RE.finditer(text, lo, p)}
            if len(marks) < 2 or not before.strip():
                return None
            # 대문자로 시작하는 새 문장은 받지 않는다 — 앵커를 잃은 **다음 관찰 표제**(실측 90268
            # `Compliant records are deficient…`)가 앞 관찰 상세에 붙는 것을 막는다.
            if _FORM_483_NOTICE_RE.search(line):
                p = nxt                              # 머리말 안의 의료기기용 안내 줄(136642) — 본문은 그 뒤다
                continue
            if _CONTINUATION_START_RE.match(line):
                return p + 1
            rest = text[p + 1:end].splitlines()
            if not new_sentence_ok or _GARBLED_NOTICE_RE.search(line) or _starts_with_title(rest):
                return None
            if _is_resume_line(line, est_hint) and (_is_long_prose(line) or not (
                    _is_page_header_value_line(rest, 0) or _is_broken_form_line(rest, est_hint))):
                return p + 1
        p = nxt
    return None


_SIGNER_WALKBACK_LINES = 12


def _signer_lines_start(text: str, lo: int, ls: int) -> int:
    """마커 줄(ls) 위로 올라가며, 산문 줄을 만나기 전 **가장 위의 서명자·양식 줄**의 시작.
    마커보다 먼저 찍힌 서명란 이름·스탬프 잔재(`Gayle S Lawson, Investigato r / (CTNH) / X Usa BOrr`,
    104451)를 함께 걷는다. 서명자·양식 줄이 없으면 ls 그대로 — 그 사이 짧은 줄은 건드리지 않는다."""
    best = ls
    cur = ls
    for _ in range(_SIGNER_WALKBACK_LINES):
        if cur <= lo:
            break
        prev = text.rfind("\n", 0, cur - 1) + 1
        line = text[prev:cur]
        if _is_prose_line(line):
            break
        visible = re.sub(r"\s+", "", line)
        if (_FOOTER_MARK_RE.search(line) or _SIGNER_TITLE_RE.search(line)
                or (len(visible) < 80 and _SPACED_SIGNER_RE.search(visible))):
            best = prev
        cur = prev
    return max(best, lo)


def _header_block_start(text: str, lo: int, fs: int, est_hint: str = "") -> int:
    """서명란(fs) 바로 앞이 머리말이면 머리말 첫 줄의 시작, 아니면 fs."""
    starts = [m.start() for m in _PAGE_HEADER_START_RE.finditer(text, lo, fs)]
    ends = [m.start() for m in _PAGE_HEADER_END_RE.finditer(text, lo, fs)]
    if not starts and not ends:
        return fs
    anchor = starts[-1] if starts else ends[-1]      # 머리말 첫 줄이 잡히면 거기부터
    ls = text.rfind("\n", 0, anchor) + 1
    lines = text[ls:fs].splitlines()
    # 글자 사이가 벌어진 머리말 값(`Executi ve Di rector of Pl ant Operat i ons`·`Produc er of St eril e Drugs`,
    # 실측 99908)은 소문자 낱말이 여럿이어도 본문이 아니다 — 뒤에 양식 라벨이 또 오거나 시설 유형과 같다.
    # 소문자 낱말이 여섯 이상이거나 마침표로 끝나는 줄에는 이 예외를 주지 않는다(관찰 글을 걷지 않게).
    if any(_is_prose_line(ln) and (_is_long_prose(ln, 6) or ln.rstrip().endswith(".") or not (
            _is_page_header_value_line(lines, i) or _is_header_value_line(ln, est_hint)
            or _looks_like_est_value(ln, est_hint))) for i, ln in enumerate(lines)):
        return fs                                    # 머리말과 서명란 사이에 본문이 있다 — 머리말만 따로 둔다
    prev_ls = text.rfind("\n", 0, max(0, ls - 1)) + 1  # 깨진 `DEPART!\fi:NT OF HEALTH …` 윗줄
    if ls > lo and re.search(r"(?-i:HEAL|SERVI|DEPAR)", text[prev_ls:ls]) and prev_ls >= lo:
        ls = prev_ls
    return ls


def _join_footer_pages(seg: str, est_hint: str = "", next_follows: bool = False) -> str:
    """`_join_483_pages` 가 못 이은 쪽 경계(머리말 닻 없음·서명란 뒤 머리말)를 잇는다(순수 함수).
    확신 조건을 못 넘는 첫 서명란에서 멈추고 나머지는 그대로 둔다(뒤의 `_clean_observation_chunk` 가
    그 서명란에서 자른다 = 종전 동작). 다만 그 서명란 바로 앞이 머리말이면 머리말 앞에서 끝낸다.

    [2026-12-24] 머리말 → 서명란 → 본문 순서의 쪽에서 본문이 `Your firm has failed…` 처럼 대문자 새 문장이면
    잇지 못했다(실측 107324 obs2·107854). `next_follows`(다음 관찰 번호가 바로 이어진다 = 이 구간에 잃어버린
    표제가 없다)이거나 앞 글이 쉼표·쌍점에서 끊겼을 때만 잇는다."""
    out: list[str] = []
    cursor = 0
    while True:
        m = _footer_cut(seg, cursor)
        if not m:
            break
        fs = m.start()
        ls = seg.rfind("\n", 0, fs) + 1
        prev_ls = seg.rfind("\n", 0, max(0, ls - 1)) + 1   # 마커 윗줄의 서명자 이름(`…, DDC Investigator`)
        signer = _signer_cut(seg, max(cursor, prev_ls), fs)
        if signer is not None:
            fs = signer
            ls = seg.rfind("\n", 0, fs) + 1
        if seg[ls:fs].strip() and _is_prose_line(seg[ls:fs]):
            ls = fs                                   # 서명란이 본문 줄 끝에 붙은 꼴 — 줄 앞은 본문
        else:
            ls = _signer_lines_start(seg, max(cursor, fs - _PAGE_BLOCK_WINDOW), ls)
        start = _header_block_start(seg, max(cursor, fs - _PAGE_BLOCK_WINDOW), ls, est_hint)
        before = seg[cursor:start].rstrip()
        has_header = start < ls
        resume = _footer_block_resume(
            seg, fs, before, est_hint, mark_from=ls,
            new_sentence_ok=next_follows or bool(_OPEN_ENDED_RE.search(before)))
        if resume is None:
            if has_header:                            # 뒤는 서명란에서 잘린다 — 머리말만 남기지 않는다
                out.append(seg[cursor:start])
                return "".join(out)
            break
        out.append(seg[cursor:start])
        out.append("\n")
        cursor = resume
    out.append(seg[cursor:])
    return "".join(out)


# FDA 가 가린 자리(`(b)(4)`)를 스캔 판독이 `m@`·`O©`·`(©)@)`·`@@` 같은 깨진 글자로 읽는다.
# 깨진 표시와 정상 표시를 모두 `[redacted]` 하나로 통일한다 — 가려진 내용을 추측하지 않는다.
# 기호 앞 한 글자는 가림 상자의 판독 잔재다(`Tabletsa@ mg` = "Tablets (b)(4) mg").
_REDACTION_GLYPH_RE = re.compile(
    r"\(?[A-Za-z]?[@©®]+\)?(?:[@©®]+\)?)*(?![A-Za-z0-9.\-]*\.[A-Za-z]{2,})")
_REDACTION_CANON_RE = re.compile(r"\(\s*[b6]\s*\)\s*\(\s*\d\s*\)(?:\s*,\s*\(\s*[b6]\s*\)\s*\(\s*\d\s*\))*"
                                 r"|<\s*Redacted[^<>]{0,20}>"
                                 # 판독 변형(11-10 dry-run 실측): (1) (4)·(D)(4)·(9) (4)·(Bb) (4)·
                                 # (1D) (4)·(6) (4~·(®)(4) — 앞 괄호 1~2자 + 뒤 괄호 4·6
                                 r"|\(\s*(?:[0-9A-Za-z]{1,2}|[@©®])\s*\)\s*\(\s*[46]\s*[)~]?", re.I)
_EMAIL_RE = re.compile(r"\S+@\S+\.[A-Za-z]{2,}")
REDACTED_TOKEN = "[redacted]"


def normalize_483_redactions(text: str) -> str:
    """가림 표시(정상·깨짐)를 `[redacted]` 로 통일하고 연달아 나오면 하나로 합친다(순수 함수)."""
    if not text:
        return text
    emails: list[str] = []

    def _keep(m: re.Match[str]) -> str:
        emails.append(m.group(0))
        return f"\x00{len(emails) - 1}\x00"

    t = _EMAIL_RE.sub(_keep, text)
    t = _REDACTION_CANON_RE.sub(f" {REDACTED_TOKEN} ", t)
    def _glyph(m: re.Match[str]) -> str:
        # 낱개 `@` 뒤에 숫자가 오면 "at" 의 약기(`incubated @ 30°C`)다 — 가림이 아니다.
        if m.group(0) == "@" and re.match(r"\s*\d", t[m.end():m.end() + 3]):
            return m.group(0)
        return f" {REDACTED_TOKEN} "

    t = _REDACTION_GLYPH_RE.sub(_glyph, t)
    # 가림 상자·표 괘선이 기호 낱말(`*`·`=`·`|`·`!`)로 판독된 잔재는 지운다(뜻 없는 기호).
    t = re.sub(r"(?<!\S)[*=|!~^_<>»«°•™]+(?!\S)", " ", t)
    t = re.sub(r"(?:\[redacted\]\s*){2,}", f"{REDACTED_TOKEN} ", t)
    t = re.sub(r"\x00(\d+)\x00", lambda m: emails[int(m.group(1))], t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"[ \t]+\n|\n[ \t]+", "\n", t)
    t = re.sub(r"\s+([.,;:)])", r"\1", t)
    return t.strip()


# 상세 **끝 80자 안**의 `<이름>, <직함>` 은 뒤에 대문자 낱말이 와도 서명란이다(`Burnell M Henry,
# Investigator Invest ogo` — 서명 스탬프 판독 잔재). 본문 중간에서는 종전 조건(뒤에 사람 이름이면 산문)을 지킨다.
_SIGNER_TITLE_TAIL_RE = re.compile(
    r",[ \t]*(?:[A-Z]{2,5}[ \t]+)?(?:" + "|".join(re.escape(t) for t in _SIGNER_TITLES) + r")\b")
_DETAIL_TAIL_SPAN = 80


def trim_detail_tail(detail: str) -> str:
    """상세 꼬리의 서명란 이름·깨진 양식 낱말을 걷어낸다(순수 함수). 공백은 한 칸으로 정규화."""
    d = re.sub(r"\s+", " ", detail or "").strip()
    # 양식 낱말이 먼저(이름 토큰이 그것을 삼키지 않게). 꼬리 구간에서만 찾는다 — 본문 중간의
    # 대문자 `DISTRICT` 같은 낱말에서 뒤를 통째로 자르지 않게.
    junk = _DETAIL_TAIL_JUNK_RE.search(d, max(0, len(d) - _DETAIL_TAIL_SPAN))
    if junk:
        d = d[:junk.start()].rstrip(" :-\t'\"")
    cut = _signer_cut(d)
    if cut is not None:
        d = d[:cut].rstrip(" :-\t")
    tail_from = max(0, len(d) - _DETAIL_TAIL_SPAN)
    m = _SIGNER_TITLE_TAIL_RE.search(d, tail_from)
    if m:
        nm = _SIGNER_NAME_BEFORE_RE.search(d, max(0, m.start() - 60), m.start())
        d = d[:nm.start() if nm else m.start()].rstrip(" :-\t")
    # [11-26] 판독 변형 서명란(`EMF'I..OYEE(S) SIGNA T…`) — 뒤에 산문이 없을 때만 걷는다(발행 게이트와 같은 함수).
    variant = gf.fda483_signer_variant_tail_start(d)
    if variant is not None:
        d = d[:variant].rstrip(" :-\t")
    return d


def _word_counts(text: str) -> Counter[str]:
    return Counter(re.findall(r"[a-z0-9]+", (text or "").lower()))


# 양식 머리의 고지문(`This document lists observations made by the FDA representative(s) … phone number and
# address above.`)이 관찰 글 한가운데 끼어 판독된 꼴(139665 obs8) — 처음과 끝이 다 있을 때만 걷는다.
_INLINE_NOTICE_RE = re.compile(
    r"Th\w{1,2}\s+document\s+lists\s+observations\s+made\s+by\b.{200,900}?phone\s+number\s+and\s+address\s+above\s*\.?",
    re.I | re.S)


def _is_lost_prose(fragment: str) -> bool:
    """빠진 토막이 관찰 글인가 — 소문자 낱말이 넷 이상이고 전체의 40% 이상이며 양식 낱말이 섞이지 않았다."""
    lower = len(_LOWER_WORD_RE.findall(fragment))
    return (lower >= 4 and lower >= 0.4 * len(fragment.split()) and not _FORM_NOTICE_SKIP_RE.search(fragment)
            and not _FOOTER_MARK_RE.search(fragment) and not gf._FDA483_LABEL_RE.search(fragment)
            and not _BROKEN_SIGNER_RE.search(re.sub(r"\s+", "", fragment)) and _broken_form_words(fragment) < 2)


def _full_observation_detail(seg: str, deficiency: str, old_detail: str,
                             hints: dict[str, str], next_follows: bool = False) -> str:
    """쪽 넘김을 이은 상세. 표제가 종전과 다르거나 종전 상세의 글이 빠지면 종전 상세를
    돌려준다(종전 상세 꼬리의 서명란 이름·양식 낱말만 지운다).

    [2026-12-24] 종전엔 새 상세가 종전 상세의 앞 80자로 시작해야만 받았다. 종전 상세가 다음 쪽 머리말로
    시작하면 제대로 이은 글을 버리고 머리말을 남겼다(실측 107324·100419). 이제 종전 상세에서 빠진 낱말이
    모두 **걷어낸 쪽 경계 블록의 낱말**이면 받는다 — 관찰 글은 하나도 빠지지 않는다."""
    est = hints.get("establishment_type", "")
    original = _skip_pagebreak_block(seg)
    notices = _INLINE_NOTICE_RE.findall(original)
    source = _INLINE_NOTICE_RE.sub("\n", original)

    def build(keep_between: bool, text: str) -> tuple[str, str, str]:
        joined = _join_footer_pages(_join_483_pages(text, est, next_follows, keep_between), est, next_follows)
        chunk = gf.strip_fda483_page_header(_clean_observation_chunk(joined), **hints)
        head, detail = _first_sentence(chunk)
        cleaned = gf.strip_fda483_page_header(trim_detail_tail(_clean_observation_detail(detail)), **hints)
        short = " ".join(detail.split())
        if not cleaned and (old_detail or "").strip() and _is_prose_line(short):
            cleaned = short                          # 머리말을 걷으니 짧은 한 문장만 남았다 — 지우지 않는다
        return joined, head, cleaned

    joined, head, detail = build(True, source)
    plain = build(False, source)
    if joined != plain[0] and _prose_words(detail) < _prose_words(plain[2]):
        joined, head, detail = plain                 # 끼운 글의 판독 잔재에서 뒤가 잘렸다 — 끼우지 않은 쪽이 온전하다(195406)
    if notices:                                      # 고지를 걷은 탓에 다음 쪽을 못 이었으면 걷지 않은 쪽을 쓴다(82039)
        whole = build(True, original)
        if any(_is_lost_prose(x) for x in lost_483_text([{"detail": whole[2]}], [{"detail": detail}])):
            joined, head, detail = whole
    norm_old = trim_detail_tail(old_detail)
    norm_new = re.sub(r"\s+", " ", detail or "").strip()
    if (not norm_old and deficiency and not re.search(r"[.!?:]$", deficiency)
            and strip_leading_observation_noise(head).startswith(deficiency + " ")):
        # 표제가 쪽 끝에서 끊겼다(196274 obs4 `… none ofthe@`) — 표제는 그대로 두고 다음 쪽의 나머지를 상세로 남긴다.
        rest = strip_leading_observation_noise(head)[len(deficiency):].strip()
        return f"{rest} {norm_new}".strip()
    if strip_leading_observation_noise(head) == deficiency:
        probe = norm_old[:min(len(norm_old), 80)]
        if norm_new.startswith(probe) and len(norm_new) >= len(norm_old):
            return detail
        # 걷어낸 줄 가운데 긴 글줄(양식 고지 제외)은 머리말이 아니다 — 그 낱말이 빠졌으면 받지 않는다.
        removed = Counter(source.splitlines()) - Counter(joined.splitlines())
        page_block = _word_counts("\n".join(
            [ln for ln in removed.elements() if not _is_long_prose(ln) or _FORM_NOTICE_SKIP_RE.search(ln)] + notices))
        lost = (_word_counts(norm_old) - _word_counts(norm_new)) - page_block
        if any(_is_lost_prose(x) for x in lost_483_text([{"detail": norm_old}], [{"detail": norm_new}])):
            return norm_old                      # 낱말은 다른 자리에도 있지만 글 토막이 빠졌다(82039 obs44)
        if not lost or (not norm_new and set(lost) <= {"specifically"}):
            return detail
    return norm_old if (old_detail or "").strip() else old_detail


def _finalize_detail(detail: str) -> str:
    return normalize_483_redactions(detail)


def _first_sentence(text: str) -> tuple[str, str]:
    """첫 문장(deficiency)과 나머지(detail). 문장 경계가 없으면 전체가 한 문장(표제)이다.

    [2026-11-10] 종전엔 280자에서 자르고 "..." 를 붙였다(표제 35건이 문장 중간에서 끊김).
    저장 단계에서는 자르지 않는다 — 긴 표제를 줄이는 건 화면의 일이다."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return "", ""
    m = re.search(r"(?<=[.!?])\s+", t)
    if m:
        return t[:m.start()].strip(), t[m.end():].strip()
    return t, ""


def _header_hint_kwargs(header_hints: dict[str, str] | None) -> dict[str, str]:
    """수집 행(nrow)/raw 의 힌트 dict → strip_fda483_page_header kwargs. None 은 힌트 없음(후방호환)."""
    hints = header_hints or {}
    return {
        "establishment_type": hints.get("establishment_type", ""),
        "fei_number": hints.get("fei_number", ""),
        "firm_name": hints.get("firm_name", ""),
    }


# 줄 머리 표제가 `Observation 1. There is…` 처럼 번호 뒤 마침표로 끝나는 꼴(실측 116184).
# 상호참조("…refer to Observation 3.")는 줄 중간에 오므로 줄 머리일 때만 마침표를 걷는다.
_LINE_HEAD_DOT_RE = re.compile(r"\.[ \t]+(?-i:[A-Z])")
# 구간 분해 전용 — 표제 번호 뒤 마침표 다음이 **줄바꿈**인 꼴(`OBSERVATION I.\nEstablished…`).
# 위 정규식은 같은 줄 공백만 허용해, 이 꼴이면 첫 문장이 "." 가 되어 관찰이 버려졌다
# (실측 fda483-195577 글리프 표제). 앵커 **선택**(_select_observation_anchors)에는 쓰지 않는다
# — 그쪽은 상호참조 판정에 이 신호를 쓰고, 정상 경로 출력을 구조로 불변에 두기 위해서다.
_LINE_HEAD_DOT_SEG_RE = re.compile(r"\.\s+(?-i:[A-Z])")


def _at_line_start(body: str, pos: int) -> bool:
    return not body[max(0, body.rfind("\n", 0, pos) + 1):pos].strip()


# ── [조각 표제 2026-11-12] ────────────────────────────────────────────────────
# `OBSERVATION 3.` 다음이 줄바꿈+`(REPEAT OBSERVATION) …` · `... Records…` · `. Your…` ·
# 줄 중간 `OBSERVATION 3. A. Annual…` 꼴이면 `_first_sentence` 가 선두 마침표(또는 `A.`)만
# 첫 문장으로 잡아 표제가 "." 가 된다. 그러면 앵커 선택 ②가 이 앵커를 상호참조로 보고 기각해
# **그 관찰 전문이 앞 관찰 상세 끝에 합쳐지고 행이 사라졌다**(실측 151431 관찰 3 · 91684 관찰 2).
# 걷어 낼 머리는 `findings_extractors._FDA483_DETAIL_LEAD_RES`(PR #1614, 이미 저장된 "." 표제를
# 상세 첫 문장으로 되살리는 규칙)와 **같다** — 같은 관찰이 소급(추출기)과 재수집(여기) 어느 쪽으로
# 되살아나도 표제가 같아야 finding_id(raw_signal_id + 번호 + 표제 해시)가 갈리지 않는다.
# 걷는 것은 표지(마침표 잔재·`(REPEAT OBSERVATION)`·열거자)뿐이고 원문 source_text 는 그대로다.
_FRAGMENT_LEAD_RES = (
    re.compile(r"^[\s.…,;:]+"),
    re.compile(r"^\(\s*repeat\s+observation\s*\)\s*", re.I),
    re.compile(r"^(?:[A-Za-z]|\d{1,2}[A-Za-z]?|[ivxIVX]{1,4})[.)]\s+"),
    re.compile(r"^\((?:[A-Za-z]|\d{1,2}|[ivxIVX]{1,4})\)\s+"),
)
# 소문자 낱자 열거자(`b.`·`c)`)는 상호참조 뒤 하위 항목("refer to OBSERVATION 2: .\nb. …")의
# 전형이다 — 앵커 **선택**에서는 이 머리를 걷어야만 문장이 나오는 앵커를 살리지 않는다.
_FRAGMENT_LOWER_ENUM_RE = re.compile(r"^\(?(?-i:[a-z])[.)]\s+")
# 앵커 바로 앞이 **같은 줄의 산문 낱말·쉼표**로 끝나면 문장 중간 참조다("…as noted in
# Observation 2. The quality unit…" — test_fda_483 116184 회귀 고정). 줄 머리·문장 경계 뒤·
# 표 잔재(`() ()`, 실측 70711) 뒤만 조각 표제 후보로 본다.
_MID_SENTENCE_BEFORE_RE = re.compile(r"[A-Za-z,;][ \t]*\Z")   # `$` 는 끝 줄바꿈 앞에도 맞는다


def _split_past_fragment_head(text: str) -> tuple[str, str, bool]:
    """조각 표제를 건너뛴 (표제, 상세, 소문자 열거자를 걷었는가). 순수 함수."""
    t = re.sub(r"\s+", " ", text or "").strip()
    lower_enum = False
    while True:
        before = t
        for lead_re in _FRAGMENT_LEAD_RES:
            lower_enum = lower_enum or bool(_FRAGMENT_LOWER_ENUM_RE.match(t))
            t = lead_re.sub("", t, count=1)
        if t == before:
            break
    head, rest = _first_sentence(t)
    return head, rest, lower_enum


def _alpha_count(text: str) -> int:
    return len(re.sub(r"[^A-Za-z]", "", text or ""))


# [2026-12-25] 표제 줄 바로 뒤가 본문이 아닌 두 꼴에서 관찰이 소리 없이 사라졌다(저장된 전문 24문서 재분리 실측):
#   ① 표제가 쪽 맨 아래에 걸려 서명란 조각(`SEE⏎&⏎AL⏎4`·`SATEISSED`)과 다음 쪽 머리말이 먼저 온다.
#      `_skip_pagebreak_block` 은 푸터가 표제 **바로** 뒤에서 시작할 때만 건너뛴다(196546·195249·116191).
#   ② 표제와 본문 사이에 가림 상자 조각(`.`·`oe`·`(b) (4)`) 줄이 낀다(196715·115338·107880).
# 표제를 못 읽어 **버려질 행에만** 쓴다 — 지금 나오는 행은 이 함수에 닿지 않는다.
_READABLE_HEAD_SCAN_LINES = 90          # 쪽 머리말 한 벌(실측 최장 60줄 안팎) + 여유
_READABLE_HEAD_LABEL_TAIL = 30            # 마지막 양식 라벨 뒤 이 줄 수 안에서 본문이 시작해야 한다
_JUNK_LINE_MAX_ALPHA = 14
_LEADING_ENUM_RE = re.compile(r"\s*(?:[A-Za-z]|[IVXivx]{1,4}|\d{1,2})[.)]\s+(?=[A-Z])")
# 제목 한 문장에 섞이면 양식 값이다 — 전화·우편번호·날짜·전자우편.
_TITLE_FORM_VALUE_RE = re.compile(
    r"\bTHIS\s+PAGE\b|CITY,\s*STATE|\bwww\.|\bcso\b|\bINSPECTED\b|\(\d{3}\)\s*\d{3}|\b[A-Z]{2}\s+\d{5}\b|fda\.gov|\w@\w+\.|\bInvestigator\b|Drug\s+Administration\b|^\S+\s+\S+,\s+\S*(?:President|Officer)", re.I)
# 시설 유형 값만 있는 줄(`Out sourc ing Fa c ility`·`Drug and Cosmet ic Manufact urer`) — 판독이 낱말을 쪼개므로
# 빈칸을 없애고 본다(실측 185964·189925·181933·182102). 이걸 제목 앞에 붙이면 안 된다.
_FACILITY_TYPE_LINE_RE = re.compile(
    r"(?:outsourcingfacility|producerof[a-z\-,/&]{4,70}|[a-z\-,/&]{0,50}(?:manufacturer|repackager|relabeler|laboratory|pharmacy))", re.I)
_READABLE_TITLE_MAX_SYMBOLS = 1         # 가림 상자 자국 하나까지. 둘부터는 판독이 깨진 글(195499 관찰 4·5)
_READABLE_TITLE_MAX_FRAGMENTS = 0.15
_FORM_VALUE_LINE_RE = re.compile(
    r"\bInvestigators?\b|\bManufacturer\b|\bSigned\b|\bReport(?:ed)?\s+Issued\b|\bOfficer\b|\bPresident\b"
    r"|\bDirector\b|\bManager\b|fda\.gov|\bPrevious\s+Edition\b|\bcheck\s+box\b|\bmedical\s+device\s+observations\b"
    r"|\brequired\s+483\s+statement\b", re.I)


# `C. Observation 14 of the Form FDA 483 dated … was not corrected`(196514) — 문장 경계 뒤라 ③ 을 통과했다.
# 이 하나가 정상 경로의 유일한 행이 되어, 진짜 번호 목록 1~13 이 회수 경로에 닿지 못했다.
_XREF_AFTER_RE = re.compile(r"\s+(?:of|from|on|in)\s+(?:the|your|this|a|our)\b(?=[^.]{0,60}(?:483|inspection|dated))")


def _readable_head_offset(seg: str) -> int | None:
    """버려질 관찰 구간에서 본문이 실제로 시작하는 자리. 확신이 없으면 None(순수 함수).

    건너뛰는 줄은 양식 칸·값이거나 글자가 거의 없는 조각이어야 한다 — 관찰 글을 건너뛰게 되면 포기한다."""
    lines = seg.splitlines(keepends=True)[:_READABLE_HEAD_SCAN_LINES]
    offset, filled, last_label = 0, 0, -1
    for i, line in enumerate(lines):
        here, offset = offset, offset + len(line)
        text = line.strip()
        if not text:
            continue
        filled += 1
        if (gf._FDA483_LABEL_RE.search(text) or _PAGE_HEADER_START_RE.search(text)
                or _PAGE_HEADER_END_RE.search(text) or _FORM_BOILERPLATE_RE.search(text)):
            last_label = filled
            continue
        lower = len(_LOWER_WORD_RE.findall(text))
        if ((_FORM_VALUE_LINE_RE.search(text) and lower < 8) or _is_page_header_value_line(lines, i)
                or _FACILITY_TYPE_LINE_RE.fullmatch(re.sub(r"\s+", "", text))):
            continue
        enum = _LEADING_ENUM_RE.match(line)
        start = here + (enum.end() if enum else len(line) - len(line.lstrip()))
        if lower >= 2 and seg[start].isupper():
            head, _ = _first_sentence(re.sub(r"\s+", " ", seg[start:start + 3000]))
            if _readable_title(head):
                far = last_label >= 0 and filled - last_label > _READABLE_HEAD_LABEL_TAIL
                return None if far else start
        if not _next_label_near(lines, i) and (_is_lost_prose(text) or (
                last_label < 0 and _alpha_count(text) > _JUNK_LINE_MAX_ALPHA)):
            return None                          # 관찰 글일 수 있는 줄 — 건너뛰면 글이 사라진다
    return None


def _readable_title(head: str) -> bool:
    """양식 값이 섞이지 않은, 끝까지 읽히는 한 문장인가."""
    # 절차서 번호(`SOP# 3.020`)와 빈칸 밑줄은 깨짐이 아니다(135414 관찰 6).
    symbols, fragments = _deficiency_garble(re.sub(r"[#_]|\d[\d./]*", "", _strip_redaction_markers(head)))
    if symbols > _READABLE_TITLE_MAX_SYMBOLS or fragments > _READABLE_TITLE_MAX_FRAGMENTS:
        return False
    return (_is_publishable_deficiency(head) and not _FORM_BOILERPLATE_RE.search(head)
            and not gf._FDA483_LABEL_RE.search(head) and not _TITLE_FORM_VALUE_RE.search(head)
            and len(_LOWER_WORD_RE.findall(head)) >= 2 and _filled_title_ok(head))


def _next_label_near(lines: list[str], i: int) -> bool:
    """이 줄이 서명란·머리말 조각인가 — 뒤 몇 줄 안에 양식 라벨이 온다."""
    near = "\n".join(lines[i + 1:i + 12])
    return bool(_PAGE_HEADER_START_RE.search(near) or _FORM_BOILERPLATE_RE.search(near)
                or gf._FDA483_LABEL_RE.search(near) or _FOOTER_MARK_RE.search(near))


def _select_observation_anchors(body: str, matches: list[re.Match[str]]) -> list[re.Match[str]]:
    """`OBSERVATION N` 매치 중 **진짜 항목 표제**만 남긴다(순수 함수).

    결함(2026-07-20 193490 실측): 483 본문은 다른 관찰을 상호참조한다 —
    "...Please refer to Observation 3." 옛 코드는 이 **문장 속 상호참조**까지 표제로 보고
    분할해, 관찰 1 하나가 4조각으로 찢어졌다. 찢긴 조각의 번호는 참조 대상 번호를 그대로
    물려받아 `1,1,3,4,2,3,4` 처럼 **중복**되고, 조각의 첫 문장은 참조문 끝의 마침표뿐이라
    deficiency 가 "." 가 된다. 중복 번호는 하류(inject_slots 의 번역 병합)가 number 를 키로
    쓰기 때문에 번역 오배치까지 유발한다.

    판정 근거 — 5개 문서 전수 실측(193490/193644/193675/193603/193616)에서 다음이 확인됐다.
    쓸 수 없는 신호:
      · 번호 순차성 — 193616 은 원문에 **관찰 1 과 3 만** 존재(2 없음), 193644 는 1,2,3.
        "1부터 +1" 규칙은 193616 의 관찰 3 을 통째로 **유실**시킨다.
      · 콜론 / 앞선 빈 줄 — 상호참조에도 똑같이 붙는다(`refer to\\n\\nOBSERVATION 3: .`).
    유일하게 갈리는 신호(전수 일치):
      · 진짜 표제 뒤에는 **실질 deficiency 문장**이 온다 — ': The responsibili…' ': Written standard…'
      · 상호참조 뒤에는 **참조문의 종결 마침표만** 남는다 — ': .' (다음 줄부터 하위항목 b./c./d.)

    [3번째 신호 2026-07-20 — 193583 실측] 위 두 신호를 **둘 다 통과하는** 문장 속 참조가 있다:
    "...the Form FDA 483, OBSERVATION 1 and the Discussion Items, had already been discussed
    with Dr. Yáñez..." — 앞이 "refer to/see/per" 가 아니고(①통과), 뒤에 실질 문장이 이어진다
    (②통과). 그 결과 번호 1 이 **중복**된 가짜 관찰이 하나 더 생겼다. 갈리는 신호는 하나:
      · 진짜 표제 뒤 문장은 **대문자로 시작**한다 — 실측 9개 문서·29개 관찰 전건
        ("There is a failure…" "The quality control unit…" "An investigation was not…").
      · 문장 중간에 낀 참조 뒤는 **소문자 연결어**로 이어진다("and the Discussion Items…").
    그래서 ③ 뒤따르는 첫 실질 문장이 소문자로 시작하면 기각한다. 실측 29개 정상 관찰 중
    소문자로 시작하는 것은 0건이라 정상 항목을 버리지 않는다.

    그래서 세 가지 **양성 검출**로만 기각한다(정상 항목을 버리지 않는 방향):
      ① 앵커 앞이 참조 문구("refer to" / "see" / "per", 중간에 낀 다른 참조 포함)로 끝난다
      ② 앵커 뒤 첫 문장에 실질 알파벳 내용이 없다(마침표·기호뿐)
      ③ 앵커 뒤 첫 문장이 소문자로 시작한다(문장 중간에 낀 참조)
    셋 다 결함의 직접 증거라, 번호가 건너뛰거나 중복돼도 **정상 관찰은 그대로 살아남는다**.

    [②의 예외 2026-11-12 — 조각 표제] ②는 표제가 "." 인 **진짜 관찰**도 기각했다
    (`OBSERVATION 3.⏎(REPEAT OBSERVATION) …` · `OBSERVATION 3. A. …` · `OBSERVATION 10⏎... …`).
    기각된 앵커의 본문은 앞 관찰 상세 끝에 합쳐져 행이 소리 없이 사라졌다. 그래서 ②로만
    기각된 앵커는 조각(`_split_past_fragment_head`)을 건너뛴 문장을 다시 보고, 다음을 **모두**
    만족할 때만 살린다:
      · 조각 뒤 문장이 실질 문장이고 대문자로 시작한다(소문자 낱자 열거자 `b.` 를 걷어야만
        나오는 문장은 상호참조 뒤 하위 항목의 전형이라 제외)
      · 앵커 앞이 같은 줄의 산문 낱말·쉼표로 끝나지 않는다(문장 중간 참조 제외)
      · 같은 번호의 정상 표제가 문서에 **없다**(고아 번호) — 상호참조는 참조 대상 관찰이
        같은 문서에 정상 표제로 있으므로 여기서 걸러진다(2026-11-12 전수 판정 기준과 동일)
    ①·③ 기각과 ②를 통과한 앵커는 손대지 않으므로, 정상 표제만 있는 문서의 출력은 불변이다.
    """
    normal: list[bool] = []
    fragment_ok: list[bool] = []
    for i, m in enumerate(matches):
        normal.append(False)
        fragment_ok.append(False)
        before = body[max(0, m.start() - _XREF_LOOKBEHIND):m.start()]
        if _XREF_PREFIX_RE.search(before) and not _XREF_FORMPRINT_RE.search(before):
            continue                                   # ① 문장 속 상호참조
        if _XREF_AFTER_RE.match(body, m.end()):
            continue                                   # ④ `Observation 14 of the Form FDA 483 dated …`
        nxt = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        after = body[m.end():nxt]
        if _LINE_HEAD_DOT_RE.match(after) and _at_line_start(body, m.start()):
            after = after.lstrip(" .")             # 줄 머리 `Observation 1. There is…` 꼴
        head, _ = _first_sentence(after.lstrip(" :\t\r\n"))
        if _alpha_count(head) < _HEADING_MIN_ALPHA:
            # ② 뒤따르는 실질 문장 없음 — 단, 조각 표제 뒤에 실질 문장이 있으면 후보로 둔다.
            frag_head, _, lower_enum = _split_past_fragment_head(after)
            first = next((c for c in frag_head if c.isalpha()), "")
            fragment_ok[i] = (not lower_enum and first.isupper()
                              and _alpha_count(frag_head) >= _HEADING_MIN_ALPHA
                              and not _MID_SENTENCE_BEFORE_RE.search(before))
            if (not fragment_ok[i] and _at_line_start(body, m.start())
                    and not _MID_SENTENCE_BEFORE_RE.search(before)
                    and re.match(r"[ \t]*[.:]?[ \t]*\n", after)):
                fragment_ok[i] = _readable_head_offset(after) is not None
            continue
        first_alpha = next((c for c in head if c.isalpha()), "")
        if (first_alpha and first_alpha.islower()
                and not _SENTENCE_BOUNDARY_RE.search(before)):
            continue                                   # ③ 문장 중간에 낀 참조
        normal[i] = True
    headed = {m.group(1) for m, ok in zip(matches, normal) if ok}
    return [m for m, ok, frag in zip(matches, normal, fragment_ok)
            if ok or (frag and m.group(1) not in headed)]


def fda483_observation_count(
    rows: list[dict[str, Any]], seen: list[str] | None = None,
) -> int | None:
    """원문 관찰 **건수**(카드 `deterministic_detail.count`·요약 "관찰사항 N건"의 근거). 순수 함수.

    [2026-11-23] 건수를 `len(rows)` 로 두면 조용히 틀린다 — rows 는 **공개 가능한 표제만**
    남긴 목록이라, 번호 표제를 찾고도 표제가 OCR 로 깨져 게이트에서 빠진 관찰은 건수에서도
    사라진다(실측 fda483-196455: 원문 1~6, rows 2·3·4 → "관찰사항 3건"). 건수는 rows 가 아니라
    **rows 를 만든 경로가 본 번호 표제 전체**(`seen` — `_extract_483_observations_from_text`
    가 채운다)에서 센다.

      ① `seen` 이 1..N 연속이고 rows 번호가 전부 그 안이면 → N (게이트에서 빠진 관찰 포함)
      ② 아니면 rows 번호 자체가 1..len 연속일 때만 → len(rows) (종전 값과 같다)
      ③ 둘 다 아니면 → **None**: 번호가 건너뛰거나(2·3·4) 중복되면 건수를 단정할 수 없다.
         호출부는 count 를 비워 둔다(조용히 틀린 숫자를 쓰지 않는다 — rows 는 그대로 둔다).
    """
    def _nums(values: list[str]) -> list[int] | None:
        out: list[int] = []
        for v in values:
            s = str(v or "").strip()
            if not s.isdigit():
                return None
            out.append(int(s))
        return out

    row_nums = _nums([str(r.get("number", "")) for r in rows if isinstance(r, dict)])
    if not row_nums:
        return None
    seen_nums = _nums(list(seen)) if seen else None
    if seen_nums and seen_nums == list(range(1, len(seen_nums) + 1)) \
            and all(1 <= n <= len(seen_nums) for n in row_nums):
        return len(seen_nums)
    if row_nums == list(range(1, len(row_nums) + 1)):
        return len(row_nums)
    return None


def _extract_483_observations_from_text(
    text: str, header_hints: dict[str, str] | None = None,
    seen: list[str] | None = None,
) -> list[dict[str, str]]:
    """483 PDF 텍스트층 → Observation 번호별 결정론 구조.

    `seen`(선택)을 넘기면 반환 rows 를 만든 경로가 본 **번호 표제 전체**(게이트에서 빠진
    표제 포함, 순서대로)를 채운다 — 건수는 `fda483_observation_count(rows, seen)` 로 센다.

    `WE OBSERVED` 이후 `OBSERVATION N` 앵커로 분할하고, 각 Observation 의 첫 문장을
    deficiency 로 둔다. 유효 deficiency 가 없거나 텍스트층 깨짐률이 높으면 [] 로 degrade.

    [FIND-1 M10a] `header_hints`(establishment_type/fei_number/firm_name)가 있으면
    `grm_findings.strip_fda483_page_header` 로 페이지 넘김 헤더 라벨-값 인터리브를 chunk·
    detail 양쪽에서 제거한다 — Observation 이 페이지 경계에 걸치면 STREET ADDRESS/FEI NUMBER/
    TYPE OF ESTABLISHMENT INSPECTED 등 헤더 파편이 deficiency 앞에 접두사로 섞여 들어오는
    라이브 오염(2026-07 VA San Diego 실측)을 방지한다. header_hints=None 은 힌트 없이도
    라벨/날짜/숫자런/주소는 그대로 제거된다(후방호환 — 기존 호출부는 그대로 동작).
    """
    if not text:
        return []
    if _text_corruption_ratio(text) > FDA483_TEXT_CORRUPTION_RATIO_MAX:
        # [2026-10-27] 깨짐이 문서 전체가 아니라 **특정 줄**에 몰린 경우만 살린다 — 실측
        # fda483-195262 PETNET·195263 Pharmalogic: 관찰이 든 앞 2쪽은 멀쩡한데 마지막 쪽
        # 텍스트층이 제어문자 덩어리라 문서 깨짐률이 15%·12% 가 됐고, 관찰 전부가 버려졌다.
        # 깨진 줄을 빼고도 임계를 넘으면 종전대로 버린다. 임계 안쪽 문서에는 닿지 않는
        # 분기라 정상 문서 출력은 구조적으로 불변이다.
        text = _drop_garbled_lines(text)
        if _text_corruption_ratio(text) > FDA483_TEXT_CORRUPTION_RATIO_MAX:
            return []
    hints = _header_hint_kwargs(header_hints)
    body = normalize_pdf_ligatures(text)   # [2026-07-20] 커밋된 낡은 source_text 도 여기서 복원
    m = _WE_OBSERVED_RE.search(body)
    scoped = _scope_to_observation_list(body)
    primary = _observations_from_anchors(
        _cut_at_annotations(scoped),
        lambda s: _with_missing_number_anchors(s, _with_gap_heading_anchors(s, _with_glyph_first_anchor(
            s, _select_observation_anchors(s, list(_OBS_RE.finditer(s))))),
            hints, _is_publishable_deficiency, fragment_heads=True),
        hints,
        gate=_is_publishable_deficiency,
        fragment_heads=True,
        seen=seen,
    )
    if primary:
        return primary
    # ── 여기부터 회수 경로 ────────────────────────────────────────────────────
    # 오늘 관찰이 **0건인 문서에만** 도달한다(위에서 1건이라도 나오면 그대로 반환했다) —
    # 정상 문서 1,545개의 출력이 byte 단위로 불변임을 측정이 아니라 구조로 보장한다.
    # (예외 2026-11-13: 정상 게이트가 서식 뒷면 안내문 표제를 거르므로, 안내문 행만 내던 문서는
    #  여기로 넘어온다 — _is_publishable_deficiency 참고.)
    return _recover_483_observations(body, m, hints, seen=seen)


def _page_seams(text: str, header_hints: dict[str, str] | None = None) -> _seam.Seams:
    """관찰 목록이 시작된 뒤의 쪽 넘김 양식 덩어리를 걷은 글."""
    body = normalize_pdf_ligatures(text)
    starts = [m.start() for m in (_OBS_RE.search(body),) if m]
    starts += [m.end() for m in (_WE_OBSERVED_RE.search(body), _OBS_MARKER_RECOVERY_RE.search(body)) if m]
    hints = {k: str((header_hints or {}).get(k) or "") for k in ("establishment_type", "fei_number", "firm_name")}
    return _seam.clean_page_seams(body, start=min(starts) if starts else len(body), **hints)


def extract_483_observations_joined(
    text: str, header_hints: dict[str, str] | None = None,
    seen: list[str] | None = None,
) -> list[dict[str, str]]:
    """쪽 넘김 양식 글자를 걷고 앞뒤 글을 이은 관찰. 인자·반환은 `_extract_483_observations_from_text` 와 같다.

    [2026-12-29] 일일 수집기가 새로 들어오는 문서에만 쓴다. 이미 공개된 글을 다시 뽑는 도구들은 종전 함수를
    그대로 쓴다. 결과가 종전과 달라진 문서에는 `fda_483_page_seam` 표지를 실어, 상세 새로고침은
    `extract_483_observations_for` 로 같은 함수를 고르고 브리프 조립기는 저장된 글을 다시 뽑지 않는다. 종전 결과를 먼저 내고
    관찰마다 나아진 것만 바꾸므로(`fda483_page_seam.merge_rows`) 종전에 관찰이 없던 문서는 여기서도 없다.
    """
    old_seen: list[str] = []
    old = _extract_483_observations_from_text(text, header_hints, seen=old_seen)
    rows, rows_seen = old, old_seen
    if old:
        seams = _page_seams(text, header_hints)
        if seams.dropped:
            new_seen: list[str] = []
            new = _extract_483_observations_from_text(seams.text, header_hints, seen=new_seen)
            rows = _seam.merge_rows(old, new, seams, lost_483_text, _is_lost_prose)
            if [r["number"] for r in rows] != [r["number"] for r in old]:
                rows_seen = new_seen
    if seen is not None:
        seen[:] = rows_seen
    return rows


def extract_483_observations_for(
    page_seam: bool, text: str, header_hints: dict[str, str] | None = None, seen: list[str] | None = None,
) -> list[dict[str, str]]:
    """저장된 문서를 다시 뽑을 때 — 그 문서를 처음 뽑은 함수로 뽑는다(표지 없는 문서는 종전 함수)."""
    fn = extract_483_observations_joined if page_seam else _extract_483_observations_from_text
    return fn(text, header_hints, seen=seen)


def _with_glyph_first_anchor(body: str, anchors: list[re.Match[str]]) -> list[re.Match[str]]:
    """첫 숫자 표제가 `OBSERVATION 2` 이고 그 앞에 글리프 표제(`OBSERVATION |`)가 있으면 앞에 붙인다.

    스캔 OCR 이 `1` 을 `I`·`l`·`|` 로 읽는 문제는 회수 경로(②b)가 이미 다루지만, 그 경로는
    관찰이 **0건**인 문서에서만 돈다. 2번부터는 숫자로 읽힌 문서는 정상 경로로 가므로 1번만
    소리 없이 빠졌다(실측 167686·170260 — 관찰 2·3 만 저장). 첫 숫자 표제가 2 일 때만, 그 앞
    구간에서만 찾으므로 1번이 이미 있는 문서의 출력은 바뀌지 않는다.
    """
    if not anchors or anchors[0].group(1) != "2":
        return anchors
    glyph = _OBS_GLYPH_NUM_RE.search(body, 0, anchors[0].start())
    if glyph is None:
        return anchors
    return [glyph, *anchors]


# [11-26 191183] 번호가 건너뛴 자리(1 → 3)의 깨진 표제 줄 — `OBSERVATIO~ 2`. 정상 앵커(`_OBS_RE`)가 못 읽어
# 관찰 2 가 관찰 1 상세에 통째로 붙거나(쪽 잇기 뒤) 사라졌다(쪽 끝 절단 때). **줄 전체가 표제뿐**인 줄만
# 받는다 — 문장 속 상호참조(`refer to Observation 2.`)는 같은 줄에 산문이 있어 걸리지 않는다.
_OBS_GAP_HEADING_RE = re.compile(
    r"(?m)^[ \t]*O\s?B\s?S\s?E\s?R\s?V\s?A\s?T\s?I\S{0,3}?[ \t]*[#.:\-]?[ \t]*(\d{1,2})[ \t]*[.:]?[ \t]*$")


_GAP_XREF_BEFORE_RE = re.compile(r"\b(?:refer\s+to|see|per|in|under|and|of)\s*[\r\n]+\s*$", re.I)


def _with_gap_heading_anchors(body: str, anchors: list[re.Match[str]]) -> list[re.Match[str]]:
    """앵커 번호가 건너뛴 구간(n → m, m-n ≥ 2)에서 빠진 번호의 깨진 표제 줄을 찾아 끼운다(순수 함수).

    빠진 번호가 아닌 줄·구간 밖 줄은 보지 않으므로 번호가 이어지는 문서의 출력은 바뀌지 않는다."""
    out: list[re.Match[str]] = []
    for i, a in enumerate(anchors):
        out.append(a)
        if i + 1 >= len(anchors):
            break
        b = anchors[i + 1]
        try:
            lo_n, hi_n = int(a.group(1)), int(b.group(1))
        except (TypeError, ValueError):
            continue
        if hi_n - lo_n < 2:
            continue
        want = lo_n + 1
        for g in _OBS_GAP_HEADING_RE.finditer(body, a.end(), b.start()):
            if _GAP_XREF_BEFORE_RE.search(body, max(a.end(), g.start() - 40), g.start()):
                continue                    # `…please refer to⏎OBSERVATION 2⏎` — 줄을 넘긴 상호참조
            if int(g.group(1)) == want:
                out.append(g)
                want += 1
                if want >= hi_n:
                    break
    return out


# [2026-12-24 #2241] 빠진 번호 자리의 깨진 표제. 스캔 글자층은 표제 낱말을 `OBSERVATlON 4`·`OBSERV,\TIO~ 8`·
# `OB·SERVATION 6` 으로, 번호 목록은 `54.There`·`23, The` 로 읽는다. 정상 앵커가 못 읽으면 그 관찰이 앞 관찰
# 상세에 통째로 붙거나(중간·끝) 버려졌다(첫 앵커 앞).
# 나누는 조건(전부): ① 이미 잡힌 앵커 사이·앞·뒤에서 **빠진 번호** ② 줄 머리의 표제 줄(문장 속 참조 아님)
# ③ 나눴을 때 그 관찰이 읽히는 표제의 행으로 나오고 앞 관찰 행도 그대로 남는다
# ④ 나눈 두 행의 글이 나누기 전보다 줄지 않는다(표제 줄·쪽 머리말 몫만 허용) — 하나라도 아니면 종전대로 둔다.
# 2026-12-24 전문 2,015건 옛·새 비교: 사라진 행 0(표는 PR 본문).
_HEADING_WORD = "OBSERVATION"
_HEADING_WORD_MIN_RATIO = 0.72
_HEADING_LINE_RE = re.compile(
    r"(?m)^[ \t]*(?P<word>\S[^\n]{5,17}?)[ \t]*[#.:\-]{0,2}[ \t]*"
    r"(?P<num>(?<![0-9A-Za-z|])[0-9Il|][ \t]?[0-9Il|]?|(?<=[Nn])\d{1,2})[ \t]*[.:]?[ \t]*$")
# 표제 낱말이 두 줄로 갈리고 가운데가 빠진 꼴(실측 196551 `O⏎TION 4` — 관찰 4 가 관찰 3 상세에 붙었다). 글자가 너무
# 적어 닮은 정도로는 못 가리므로 앞 줄이 `OBSERVATION` 의 머리, 다음 줄이 꼬리 + 번호**뿐**이고, 번호가 바로 다음
# 빠진 번호이며 뒤에 멀쩡한 표제가 더 있을 때만(앵커 사이) 받는다.
_SPLIT_HEADING_RE = re.compile(
    r"(?m)^[ \t]*(?P<head>O(?:B(?:S(?:E(?:R(?:V(?:A(?:T(?:IO?)?)?)?)?)?)?)?)?)[ \t]*\n[ \t]*(?P<tail>[A-Z]{0,7}TION|ION|ON|N)[ \t]*[#.:\-]?[ \t]*"
    r"(?P<num>\d{1,2})[ \t]*[.:]?[ \t]*$")
# 앞 관찰의 글이 `…manufacture of` 처럼 끊긴 채 표제가 온다(196551) — 갈린 표제에서는 of·and 를 참조로 보지 않는다.
_SPLIT_XREF_BEFORE_RE = re.compile(r"\b(?:refer\s+to|see|per|in|under)\s*[\r\n]+\s*$", re.I)
_HEADING_DIGIT_FIX = str.maketrans({"0": "O", "5": "S", "8": "B", "1": "I", "$": "S"})
_HEADING_TRAILING_JUMP_MAX = 3      # 마지막 앵커 뒤에서 건너뛰어도 되는 번호 폭
# 번호 목록(③)에서 마침표 뒤 공백이 없거나 마침표가 쉼표로 읽힌 항목 — 줄 머리에서만.
_NUMBERED_GAP_RE = re.compile(r"(?m)^[ \t]*(?P<num>\d{1,2})(?:\.(?=[A-Z][A-Za-z ])|,[ \t]+(?=[A-Z][A-Za-z ]))")


# 끼운 관찰의 표제가 읽히는가 — 멀쩡한 낱말의 비율. 실측 새 행은 0.43 이하(양식 머리말·판독 불능 3건)와
# 0.62 이상으로 갈린다(기존 행 11,158개 중 0.6 미만 13개).
_FILLED_TITLE_MIN_CLEAN = 0.6
_CLEAN_WORD_RE = re.compile(r"[\"'(\[“‘]*[A-Za-z][A-Za-z/'’\-]*[\"')\].,;:”’]*")
# FDA 가 스스로 물린 관찰(실측 128709 관찰 5 "…observation was entered in error") — 지적으로 세우지 않는다.
_WITHDRAWN_OBS_RE = re.compile(r"\bentered\s+in\s+error\b", re.I)
# 시정 약속 주석 `Obsenration 2: Promised to correct.` 의 본문 — 관찰 표제가 아니다(실측 77380).
_ANNOTATION_TITLE_RE = re.compile(
    r"\s*(?:Promised\s+to\s+correct|(?:Reported\s+)?Corrected\b.{0,20}\bverified|Under\s+consideration)\b", re.I)


def _filled_title_ok(title: str) -> bool:
    if _WITHDRAWN_OBS_RE.search(title) or _ANNOTATION_TITLE_RE.match(title):
        return False
    words = _strip_redaction_markers(title).split()
    clean = sum(1 for w in words if _CLEAN_WORD_RE.fullmatch(w))
    return bool(words) and clean / len(words) >= _FILLED_TITLE_MIN_CLEAN


# 나누면서 없어져도 되는 글자 수(영숫자). 실측 표제 줄·쪽 머리말은 110자 이하, 본문이 끊긴 76169 는 959자.
_FILLED_TEXT_LOSS_MAX = 200


# 회사가 관찰을 옮겨 적고 답을 붙인 회신 편지(`Example Group Response:`·`Observation 3 response:`)도 483 자료로
# 올라온다(실측 80072·80094·91684·92107). 여기서 관찰을 나누면 회사의 답이 FDA 관찰 상세가 된다.
_FIRM_RESPONSE_LINE_RE = re.compile(r"^[^\n:]{0,40}\bresponse[ \t]*:", re.I | re.M)
_FIRM_RESPONSE_MIN_LINES = 3


def is_firm_response_letter(text: str) -> bool:
    """전문이 FDA 483 이 아니라 회사 답변서인가 — 줄 머리 `… Response:` 가 세 번 이상 나온다(순수 함수)."""
    return len(_FIRM_RESPONSE_LINE_RE.findall(text or "")) >= _FIRM_RESPONSE_MIN_LINES


_LOST_TEXT_SHINGLE = 4


def lost_483_text(old_rows: list[dict[str, str]], new_rows: list[dict[str, str]]) -> list[str]:
    """옛 관찰(표제+상세)의 글 가운데 새 관찰 어디에도 없는 토막들(순수 함수).

    관찰을 다시 나누거나 상세를 다시 만들 때 지켜야 할 약속: 표제 줄과 쪽 머리말·서명란 말고는 하나도 없어지지
    않는다(106375 에서 약 700자가 사라졌다). 네 낱말 묶음으로 견주므로 다른 자리의 같은 낱말에 속지 않는다."""
    def words(row: dict[str, str]) -> list[str]:
        return re.findall(r"[^\W_]+", f"{row.get('deficiency') or ''} {row.get('detail') or ''}")

    size = _LOST_TEXT_SHINGLE
    have = set()
    for row in new_rows:
        low = [w.lower() for w in words(row)]
        have.update(tuple(low[i:i + size]) for i in range(max(1, len(low) - size + 1)))
    lost: list[str] = []
    for row in old_rows:
        raw = words(row)
        low = [w.lower() for w in raw]
        covered = [False] * len(low)
        for i in range(max(1, len(low) - size + 1)):
            if tuple(low[i:i + size]) in have:
                covered[i:i + size] = [True] * len(covered[i:i + size])
        run: list[str] = []
        for word, ok in [*zip(raw, covered), ("", True)]:
            if not ok:
                run.append(word)
            elif run:
                lost.append(" ".join(run))
                run = []
    return lost


def _row_chars(row: dict[str, str] | None) -> int:
    return len(_NON_WORD_RE.sub("", f"{row['deficiency']}{row['detail']}")) if row else 0


class _FilledAnchor:
    """re.Match 대신 끼우는 앵커 — 번호를 고쳐 읽은 값으로 돌려준다(`l2` → 12)."""

    def __init__(self, number: int, start: int, end: int) -> None:
        self._number, self._start, self._end = str(number), start, end

    def group(self, _index: int = 0) -> str:
        return self._number

    def start(self) -> int:
        return self._start

    def end(self) -> int:
        return self._end


def _heading_line_number(m: re.Match[str]) -> int | None:
    """표제 줄 후보의 낱말이 `OBSERVATION` 의 깨진 꼴이면 번호, 아니면 None."""
    if _OBS_RE.search(m.group(0)):
        return None                              # 멀쩡한 표제 — 정상 앵커가 이미 판정했다
    word = re.sub(r"[^A-Z]", "", m.group("word").translate(_HEADING_DIGIT_FIX).upper())
    if not 7 <= len(word) <= 13 or sum(ch in word for ch in "BSV") < 2:
        return None                              # `Operational 4` 같은 산문 낱말
    if SequenceMatcher(None, word, _HEADING_WORD).ratio() < _HEADING_WORD_MIN_RATIO:
        return None
    return int(re.sub(r"\s", "", re.sub(r"[Il|]", "1", m.group("num"))))


def _split_heading_number(m: re.Match[str]) -> int | None:
    """두 줄로 갈린 표제의 번호. 뒷줄이 `OBSERVATION` 의 꼬리가 아니면 None."""
    head, tail = m.group("head"), m.group("tail")
    if len(tail) < 4 and head + tail != _HEADING_WORD:
        return None                              # 짧은 꼬리(`OBSERVATI⏎ON 3`, 113271)는 이어 붙여 꼭 맞을 때만
    if not _HEADING_WORD.endswith(tail) or len(head) + len(tail) > len(_HEADING_WORD):
        return None                              # `O⏎SECTION 4` 같은 다른 낱말
    return int(m.group("num"))


def _anchor_number(anchor: Any) -> int:
    """앵커 번호. 맨 앞 글리프 표제(`OBSERVATION |`)는 언제나 1번이다(_OBS_GLYPH_NUM_RE 주석)."""
    value = str(anchor.group(1))
    return int(value) if value.isdigit() else 1


def _missing_number_anchors(
    body: str, anchors: list[Any], pattern: re.Pattern[str],
    number_of: Callable[[re.Match[str]], int | None], *, interior_only: bool,
    xref_before: re.Pattern[str] = _GAP_XREF_BEFORE_RE,
) -> list[_FilledAnchor]:
    """앵커 번호가 빈 구간에서 빠진 번호의 표제 줄을 찾는다(순수 함수). 번호는 구간 안에서 커지기만 한다."""
    if not anchors:
        return []
    numbers = [_anchor_number(a) for a in anchors]
    used = set(numbers)
    # 뒤쪽에 번호가 다시 열거되는 구간(시정 약속 주석 `Observation 7: Promised to correct.`, 실측 77380)은
    # 관찰 목록이 아니다 — 지금까지의 최대 번호보다 큰 번호로 이어지는 구간만 본다. 앞뒤 사이에서 혼자 튀는
    # 번호(20·91·22 — 21 의 오독, 실측 70798)는 최대 번호로 치지 않는다.
    steady = [n if not (0 < i < len(numbers) - 1 and numbers[i - 1] < numbers[i + 1] < n) else 0
              for i, n in enumerate(numbers)]
    spans = [(max(steady[:i + 1]), numbers[i + 1], anchors[i].end(), anchors[i + 1].start(), 99)
             for i in range(len(anchors) - 1)]
    if not interior_only:
        spans.insert(0, (0, numbers[0], 0, anchors[0].start(), 99))
        spans.append((max(steady), 100, anchors[-1].end(), len(body), _HEADING_TRAILING_JUMP_MAX))
    found: list[_FilledAnchor] = []
    for low, high, start, end, jump in spans:
        if high - low < 2:
            continue
        current = low
        for m in pattern.finditer(body, start, end):
            number = number_of(m)
            if number is None or not current < number < high or number in used:
                continue
            if interior_only and number != current + 1:
                continue
            if number - current > jump or xref_before.search(body, max(start, m.start() - 40), m.start()):
                continue
            found.append(_FilledAnchor(number, m.start(), m.end()))
            used.add(number)
            current = number
    return found


def _with_missing_number_anchors(
    body: str, anchors: list[Any], hints: dict[str, str], gate: Callable[[str], bool], *,
    fragment_heads: bool = False, numbered: bool = False,
) -> list[Any]:
    """빠진 번호의 깨진 표제를 끼우되, 새 행이 안 나오거나 앞 관찰 행이 사라질 앵커는 버린다.
    회사 답변서는 나누지 않는다."""
    if is_firm_response_letter(body):
        return anchors
    extra = _missing_number_anchors(
        body, anchors, _NUMBERED_GAP_RE if numbered else _HEADING_LINE_RE,
        (lambda m: int(m.group("num"))) if numbered else _heading_line_number, interior_only=numbered)
    if not numbered:
        extra += _missing_number_anchors(
            body, sorted([*anchors, *extra], key=lambda a: a.start()), _SPLIT_HEADING_RE, _split_heading_number,
            interior_only=True, xref_before=_SPLIT_XREF_BEFORE_RE)
        extra.sort(key=lambda a: a.start())
    if not extra:
        return anchors

    def _row(anchor: Any, end: int) -> dict[str, str] | None:
        rows = _observations_from_anchors(body[:end], lambda s: [anchor], hints, gate=gate,
                                          fragment_heads=fragment_heads)
        return rows[0] if rows else None

    merged = sorted([*anchors, *extra], key=lambda a: a.start())
    for item in reversed(extra):                 # 뒤에서부터 — 버리면 그 구간은 앞 관찰로 돌아간다
        at = merged.index(item)
        end = merged[at + 1].start() if at + 1 < len(merged) else len(body)
        host = merged[at - 1] if at else None
        row = _row(item, end)
        whole = _row(host, end) if host is not None else None      # 나누기 전 앞 관찰
        kept = _row(host, item.start()) if whole else None
        if (row is None or not _filled_title_ok(row["deficiency"]) or (whole and not kept)
                or _row_chars(whole) - _row_chars(kept) - _row_chars(row) > _FILLED_TEXT_LOSS_MAX
                or (whole and any(_is_lost_prose(x) for x in lost_483_text([whole], [kept, row])))):
            merged.pop(at)
    return merged


def _scope_to_observation_list(body: str) -> str:
    """`WE OBSERVED` 이후로 좁히되, **그 앞에 이미 관찰 표제가 있으면 좁히지 않는다.**

    `WE OBSERVED`("DURING AN INSPECTION OF YOUR FIRM (I/WE) OBSERVED:")는 관찰 목록의 시작
    표지라, 그 앞(주소·양식문·표지)을 버리는 것이 원래 의도다. 그런데 이 문구는 483 양식에서
    **페이지마다 반복 인쇄**되고, 스캔본 OCR 은 페이지를 원순서대로 붙이지 못하는 일이 있다.
    그래서 첫 매치가 목록 **중간**에 떨어지면 앞쪽 관찰이 통째로 잘렸다.

    실측(112문서 코퍼스): `WE OBSERVED` 매치 43건 중 **7건**에서 앞쪽 관찰이 잘렸다 —
    193906 13개 전부 · 193883 5개 · 193759 4개 · 193868 3개 · 192194 2개 · 193531 1개 ·
    193865 1개. 잘린 문서는 회수 경로로 빠지거나(0건) 앞 번호가 통째로 빈 카드가 됐다.

    판정 신호는 하나이고 **양성 검출**이다 — 잘려나갈 구간에 관찰 표제가 있으면 자르지
    않는다. 표제가 없으면 종전 그대로 자른다(표지·주소·양식문 제거 효과 유지). 자르지 않아도
    앞쪽 잡텍스트가 섞이지는 않는다 — 분할은 `OBSERVATION` 앵커가 하므로 첫 앵커 앞은 어차피
    버려진다.
    """
    m = _WE_OBSERVED_RE.search(body)
    if not m:
        return body
    if _OBS_RE.search(body[:m.start()]):
        return body                        # 앞쪽에 관찰이 있다 — 자르면 그게 곧 유실이다
    return body[m.end():]


def _cut_at_annotations(body: str) -> str:
    """[관찰목록 종료 마커 2026-07-27] 483 양식의 "Annotations to Observations" 절은 관찰이
    아니라 **어느 관찰을 시정하기로 했는지에 대한 주석**이고, 그 안에서 관찰 번호가 다시
    열거된다("8. Promised to correct."). 이 절까지 훑으면 같은 번호의 관찰이 **두 번**
    만들어지고(fda483-193541 실측: obs 8 이 중복), 국문 병기는 번호로 매칭하므로 번역이
    뒤쪽(주석) 항목에만 붙어 진짜 관찰 8 이 미번역으로 남아 발행이 막힌다.
    관찰 목록은 이 표제에서 끝난다 — 여기서 자른다."""
    cut = _ANNOTATIONS_RE.search(body)
    return body[:cut.start()] if cut else body


def _next_number_follows(anchors: list[Any], i: int) -> bool:
    """다음 앵커의 번호가 바로 다음 번호인가 — 그렇다면 이 관찰 구간에 잃어버린 표제가 없다."""
    if i + 1 >= len(anchors):
        return False
    here, after = anchors[i].group(1), anchors[i + 1].group(1)
    return here.isdigit() and after.isdigit() and int(after) == int(here) + 1


def _observations_from_anchors(
    body: str,
    finder: Callable[[str], list[re.Match[str]]],
    hints: dict[str, str],
    gate: Callable[[str], bool],
    fragment_heads: bool = False,
    seen: list[str] | None = None,
) -> list[dict[str, str]]:
    """앵커 목록 → Observation rows. 앵커 찾기(finder)와 표제 통과 기준(gate)만 갈아끼운다
    — 정상 경로와 회수 경로가 **같은 조립 코드**를 쓰게 해 둘이 갈라지지 않도록 한다.

    `fragment_heads`(`_select_observation_anchors` 를 쓰는 경로만 켠다): 표제가 조각(".")이라
    gate 에서 버려질 행만, 조각 머리를 건너뛴 문장(`_split_past_fragment_head`)으로 다시 본다.
    gate 를 통과하던 행은 이 분기에 닿지 않으므로 종전 출력이 그대로다. 회수 경로(②~⑤)는
    앵커에 상호참조 거름(①~③·고아 번호)이 없어 켜지 않는다.

    `seen`: 결과가 비어있지 않을 때만, 이 호출이 본 번호 표제 전체(gate 에서 빠진 것 포함)로
    **덮어쓴다** — 경로들이 "처음 비어있지 않은 결과"를 반환하므로 마지막으로 채워진 값이 곧
    반환 rows 를 만든 경로의 번호다(`fda483_observation_count` 입력)."""
    matches = finder(body)
    if not matches:
        return []
    out: list[dict[str, str]] = []
    numbers: list[str] = []
    for i, obs in enumerate(matches):
        start = obs.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        seg = body[start:end]
        if _LINE_HEAD_DOT_SEG_RE.match(seg) and _at_line_start(body, obs.start()):
            seg = seg.lstrip(" .\t\r\n")          # 줄 머리 `Observation 1. There is…` 꼴
        chunk = _clean_observation_chunk(_skip_leading_value_lines(
            _skip_pagebreak_block(seg), hints.get("establishment_type", "")))
        chunk = gf.strip_fda483_page_header(chunk, **hints)
        deficiency, detail = _first_sentence(chunk)
        # [표제 선행 잡음] **모든 경로**에 적용한다(회수 경로 전용 게이트와 달리) — OCR 로
        # 되살린 문서는 정상 앵커 경로로도 파싱되므로, 회수 경로에만 걸면 잡음이 그대로
        # 남는다(실측: 신규 727건 중 23건이 정상 경로로 들어오면서 "| There is a failure…"
        # 형태로 저장됐다). 순수 접두 제거라 정상 표제에는 영향이 없다(내용 절단 상한 있음).
        deficiency = strip_leading_observation_noise(deficiency)
        deficiency = strip_leaked_header_prefix(deficiency, hints.get("establishment_type", ""))
        # 건수 근거(`seen`)에는 gate 에서 빠질 표제도 넣는다 — 단, 서식 뒷면 안내문(`1. Pursuant
        # to Section 704(b)… 2. To assist firms…`)은 관찰이 아니므로 넣지 않는다(실측 196455:
        # 관찰 1~6 뒤에 안내문 1·2 가 붙어 번호가 1..6,1,2 가 됐다). 청소 전 구간 머리로 본다 —
        # 청소가 `704(b)` 의 `(b)` 를 마스킹 표기로 지워 표제로는 안내문 판정이 안 된다.
        if not (_FORM_NOTICE_RE.search(seg, 0, 200) or _FORM_NOTICE_RE.search(deficiency or "")):
            numbers.append(obs.group(1) if obs.group(1).isdigit() else "1")
        if not gate(deficiency) and fragment_heads:
            frag_head, frag_rest, lower_enum = _split_past_fragment_head(chunk)
            if not lower_enum and gate(frag_head):
                deficiency, detail = frag_head, frag_rest
        if not gate(deficiency) and re.match(r"[ \t]*[.:]?[ \t]*\n", body[start:end]):
            skip = _readable_head_offset(seg)
            if skip:
                seg = seg[skip:]
                chunk = gf.strip_fda483_page_header(_clean_observation_chunk(seg), **hints)
                deficiency, detail = _first_sentence(chunk)
        if not gate(deficiency):
            continue
        clean_detail = _clean_observation_detail(detail)
        clean_detail = gf.strip_fda483_page_header(clean_detail, **hints)
        clean_detail = _full_observation_detail(
            seg, deficiency, clean_detail, hints, next_follows=_next_number_follows(matches, i))
        row = {
            # 글리프 표제(`OBSERVATION |`)는 언제나 1번이다(_OBS_GLYPH_NUM_RE 주석).
            "number": obs.group(1) if obs.group(1).isdigit() else "1",
            "deficiency": deficiency,
            "detail": _finalize_detail(clean_detail),
        }
        out.append(row)
    if out and seen is not None:
        seen[:] = numbers
    return out


def _recover_483_observations(
    body: str, we_observed: re.Match[str] | None, hints: dict[str, str],
    seen: list[str] | None = None,
) -> list[dict[str, str]]:
    """정상 경로가 0건일 때만 도는 회수 경로(순서대로 시도, 처음 성공한 것을 쓴다).

    표제는 전부 `_is_recovered_deficiency_publishable` 를 통과해야 한다 — 앵커를 느슨하게
    잡는 만큼 양식 문구·OCR 조각이 섞여 들어오고, 그런 문장이 공개 findings 가 되면 지금의
    침묵(0건)보다 나쁘다.

    ① 비파괴 컷 — `WE OBSERVED` 마커가 관찰 표제 **뒤**에 있으면 자르지 않는다. 오늘은 그
       지점에서 잘라 관찰을 통째로 버린다(실측 83305: 앵커 @1151, 마커 @1345).
    ② 느슨한 앵커 — `OBS ERVAT ION 1` 처럼 단어 안에 공백이 낀 스캔 텍스트층.
    ③ 번호 목록 — `WE OBSERVED` 뒤가 `1. 2. 3.` 이고 "OBSERVATION" 단어가 없는 옛 양식.
       마커가 있을 때만 켠다(문서 어디의 번호 목록이든 잡으면 목차·별첨까지 관찰이 된다).
    """
    gate = _is_recovered_deficiency_publishable

    # ⓪ `ITEM 1`…`ITEM 9`(113612·120927·196513). 줄 전체가 표제이고 1부터 빠짐없이 셋 이상 이어질 때만 —
    #    없으면 관찰 속 절차서 목록(`1. SOP …`)이 ③ 에서 관찰이 됐다. `WE OBSERVED` 는 관찰 글 속에도 나와
    #    (196513) 마커로 자르지 않는다.
    listed = _cut_at_annotations(body)
    items = _item_heading_anchors(listed)
    if items:
        found = _observations_from_anchors(listed, lambda s: items, hints, gate=_loose_heading_gate(gate), seen=seen)
        if found:
            return found

    # ① 비파괴 컷: 자른 뒤에 앵커가 하나도 안 남으면 자르지 않는다.
    if we_observed is not None and _OBS_RE.search(body):
        after = body[we_observed.end():]
        if not _OBS_RE.search(after):
            found = _observations_from_anchors(
                _cut_at_annotations(body),
                lambda s: _select_observation_anchors(s, list(_OBS_RE.finditer(s))),
                hints, gate=gate, fragment_heads=True, seen=seen,
            )
            if found:
                return found

    # [OCR 마커 변형] 정상 경로 마커(`_WE_OBSERVED_RE`)가 못 잡은 문서라도 회수 경로에서는
    # 더 넓은 패턴으로 다시 찾는다 — `(I) (WE) OBSERVED` · `| OBSERVED:` 등. 실측상 회수
    # 실패의 최대 원인이었고, 이게 안 잡히면 아래 ③ 번호목록 폴백이 아예 켜지지 않는다.
    #
    # ★★마커를 **두 번** 시도한다(2026-08-02). `_WE_OBSERVED_RE` 는 양식 마커
    #   `(I) (WE) OBSERVED` 를 괄호 때문에 못 잡는 대신 **관찰문 본문 산문 속의
    #   "we observed"** 를 잡는다. 그것을 무조건 우선하면 스코프가 문서 꼬리로 밀려 관찰
    #   목록 전체가 잘린다 — 실측 151790 은 진짜 마커가 @1215 인데 산문이 @21993 에 걸려
    #   23,366자 중 마지막 1,362자만 남았다(156917 @670 vs @7126 · 88475 · 83323 · 92680 ·
    #   78991 동일). 관대한 마커를 만들어 놓고 낡은 마커에 가려 못 쓰던 배선 결함이다.
    #
    #   ★단, "더 이른 매치를 고른다"로 고치면 **회귀가 난다**. 스코프 시작점을 앞당기면
    #     읽는 텍스트가 늘어나 오탐도 같이 는다 — 실측 82987(American Red Cross)이 8건에서
    #     32건으로 부풀며 `REDACTION (b)(6) (entire last name)` 같은 리댁션 주석이 지적사항이
    #     됐다. "방향이 한쪽이라 안전하다"는 추론은 틀렸다.
    #   → 교체가 아니라 **폴백**으로 둔다: 기존 마커로 사다리를 끝까지 돌려 보고, 결과가
    #     0건일 때만 다른 마커로 한 번 더 돈다. 지금 무언가를 내고 있는 문서는 첫 패스에서
    #     그대로 반환되므로 **회귀가 구조적으로 불가능**하다(측정이 아니라 제어 흐름의 성질).
    recovery = _OBS_MARKER_RECOVERY_RE.search(body)
    if we_observed is None and recovery is None:
        recovery = _FORM_MARKER_LINE_RE.search(body)
    #
    # ★⑤(번호 없는 단일 관찰)는 **모든 마커가 번호 목록을 못 낼 때만** 쓴다(2026-11-23).
    #   첫 마커로 ⑤ 가 나오면 그대로 반환하던 탓에, 산문 "we observed"(관찰 본문 속 문장)가
    #   첫 마커가 되면 그 뒤 꼬리 한 문장이 "관찰 1건"이 되고, 양식 마커 `(I) (WE) OBSERVED`
    #   뒤의 진짜 번호 목록 `1) 2) 3) 4)` 는 두 번째 마커라 시도조차 안 됐다(실측
    #   fda483-196447: 원문 관찰 4건 → 관찰 4)a 의 꼬리를 "관찰 1"로 저장, 요약 "관찰사항 1건").
    #   ⑤ 는 번호라는 구조 근거가 없는 가장 약한 회수이므로, 번호 근거가 있는 결과보다 앞설
    #   수 없다. 첫 패스(⑤ 끔)에서 아무 마커도 못 내면 둘째 패스가 **종전과 같은 순서**로
    #   ⑤ 를 허용하므로, 번호 목록이 어느 마커로도 안 나오는 문서의 결과는 그대로다.
    markers = _marker_candidates(we_observed, recovery)
    for allow_single in (False, True):
        for marker in markers:
            found = _run_recovery_ladder(body, marker, hints, gate,
                                         allow_single=allow_single, seen=seen)
            if found:
                return found
    return []


def _marker_candidates(
    we_observed: re.Match[str] | None, recovery: re.Match[str] | None,
) -> list[re.Match[str] | None]:
    """사다리를 돌릴 마커 후보를 **기존 우선순위 그대로** 첫 번째에 두고, 다른 위치의
    마커가 있으면 두 번째 후보로 덧붙인다. 첫 후보는 종전과 동일하므로 첫 패스가 성공하는
    문서의 결과는 바뀌지 않는다."""
    first = we_observed or recovery
    out: list[re.Match[str] | None] = [first]
    for alt in (recovery, we_observed, None):
        if alt is first:
            continue
        if alt is None:
            # 마커 없이 전문 스코프로 도는 후보는 만들지 않는다 — 목차·별첨까지 관찰이
            # 된다(③ 이 `marker is None` 을 막는 이유와 같다).
            continue
        if any(a is not None and alt.start() == a.start() for a in out):
            continue
        out.append(alt)
    return out


_ITEM_HEADING_RE = re.compile(r"(?m)^[ \t]*ITEM[ \t]*#?\s{0,3}(\d{1,2}|[!|IlS&])[ \t]*[.:]?[ \t]*$")


_SIGNER_AFTER_ZERO_RE = re.compile(r"\s*[A-Z][\w'\-]+,\s*[A-Z]{2,4}\b[^\n]{0,20}(?:\n|$)")


def _item_heading_anchors(body: str) -> list[_FilledAnchor]:
    """`ITEM n` 표제 줄. 읽힌 숫자가 모두 1부터의 차례와 같을 때만(깨진 글자는 차례로 채운다), 아니면 []."""
    found = list(_ITEM_HEADING_RE.finditer(body))
    if len(found) < 3 or any(m.group(1).isdigit() and int(m.group(1)) != i for i, m in enumerate(found, 1)):
        return []
    return [_FilledAnchor(i, m.start(), m.end()) for i, m in enumerate(found, 1)]


def _loose_heading_gate(gate: Callable[[str], bool]) -> Callable[[str], bool]:
    """번호가 차례로 이어지는 표제에 쓰는 문턱 — 회수 문턱이거나, 양식 문구가 아닌 읽히는 산문."""
    return lambda text: gate(text) or _readable_title(text)


def _run_recovery_ladder(
    body: str, marker: re.Match[str] | None, hints: dict[str, str], gate: Any,
    allow_single: bool = True, seen: list[str] | None = None,
) -> list[dict[str, str]]:
    """주어진 마커 하나로 ②→③→④(→⑤) 를 순서대로 시도한다(처음 성공한 것을 쓴다).

    `allow_single=False` 면 ⑤(번호 없는 단일 관찰)를 건너뛴다 — `_recover_483_observations`
    가 번호 근거 있는 결과를 모든 마커에서 먼저 찾을 때 쓴다."""
    scoped = _cut_at_annotations(body[marker.end():] if marker is not None else body)

    # ② 느슨한 앵커(OCR 공백·`OBSERVATION #1`). 정상 앵커가 0건인 문서에서만 여기 온다.
    #   번호가 1부터 차례로 이어지면 표제가 맞다는 근거가 충분하므로, 가림 조각 몇 개로 행을 버리지 않는다.
    loose = [m for m in _OBS_LOOSE_RE.finditer(scoped) if not _XREF_AFTER_RE.match(scoped, m.end())]
    ordered = [int(m.group(1)) for m in loose[:3]] == [1, 2, 3]
    found = _observations_from_anchors(
        scoped, lambda s: _with_missing_number_anchors(s, loose, hints, gate),
        hints, gate=_loose_heading_gate(gate) if ordered else gate, seen=seen)
    if found:
        return found

    # ②b 글리프 오인식 표제 — `OBSERVATION l` · `OBSERVATIONS I` · `OBSERVAnON 1`.
    #    스캔 OCR 이 숫자 `1` 을 글자 `I`/`l`/`|` 로 읽는다. ② 는 `\d` 를 요구해 통째로
    #    놓친다(실측 120702·129953·142274·83523·167686). ⑤ 로 흘려보내면 표제가
    #    "OBSERVATION l ..." 처럼 앞머리가 붙은 채 저장되므로 여기서 제대로 잡는다.
    found = _observations_from_anchors(
        scoped, lambda s: list(_OBS_GLYPH_NUM_RE.finditer(s)), hints, gate=gate, seen=seen)
    if found:
        for row in found:
            row["number"] = "1"      # 글리프는 언제나 1(2 이상은 ②가 이미 숫자로 잡는다)
        return found

    # ③ 번호 목록 — 마커가 있는 문서로 한정(없으면 목차·별첨까지 관찰이 된다).
    if marker is None:
        return []

    # ②c 하이픈 번호(GCP/BIMO 양식 `1-In study …`). 마커 바로 뒤가 `1-` 인 문서에서만 켜진다 —
    #    ③ 이 잡는 `1. ` 양식 문서는 첫 앵커 조건에서 빠지므로 지금 회수되는 문서의 출력은 불변이다.
    found = _observations_from_anchors(
        scoped, lambda s: _select_hyphen_numbered_anchors(
            s, list(_HYPHEN_NUMBERED_OBS_RE.finditer(s))), hints, gate=gate, seen=seen)
    if found:
        return found

    #    서명줄 `O. <이름>, CSO` 가 `0.` 번 표제로 읽혀 다음 쪽 글을 통째로 버렸다(196514 관찰 12).
    #    번호가 `0` 으로 읽힌 진짜 관찰도 있어(70774) 서명줄 모양만 뺀다.
    found = _observations_from_anchors(
        scoped, lambda s: _with_missing_number_anchors(
            s, _with_missing_first_item(s, [m for m in _NUMBERED_OBS_RE.finditer(s)
                                           if int(m.group(1)) or not _SIGNER_AFTER_ZERO_RE.match(s, m.end())]),
            hints, gate, numbered=True),
        hints, gate=gate, seen=seen)
    if found:
        found = _repair_ocr_leading_digit(found)
        if seen is not None:      # 건수 근거도 같은 번호 교정을 거친다(13·4·6 → 3·4·6)
            seen[:] = [r["number"] for r in
                       _repair_ocr_leading_digit([{"number": n} for n in seen])]
        return found

    # ④ 닫는 괄호 번호(`1)` · `1.)`). ③ 이 0건일 때만 — 한 문서가 두 양식을 섞어 쓰지
    # 않으므로 순서대로 시도하면 충분하고, 서로의 오탐을 만들지 않는다.
    found = _observations_from_anchors(
        scoped, lambda s: _with_missing_first_item(
            s, list(_PAREN_NUMBERED_OBS_RE.finditer(s))), hints, gate=gate, seen=seen)
    if found:
        return found

    # ⑤ **번호가 아예 없는 단일 관찰**(옛 양식·조제약국 위생불량 483). 마커 바로 다음 줄이
    #   곧 지적문인데 ②③④ 는 전부 **번호를 전제**해 아무것도 못 잡는다(실측 36건).
    #   여기까지 왔다는 것은 정상 경로와 ①~④ 가 **모두 0건**이라는 뜻이다.
    if not allow_single:
        return []
    found = _single_unnumbered_observation(scoped, hints, gate)
    if found and seen is not None:
        seen[:] = ["1"]
    return found


# [첫 항목 번호 결손 2026-11-23] 번호 목록(③ `N.`·④ `N)`)의 **1번 표제만** 번호 모양이 깨져
# 앵커가 2번부터 잡히는 꼴. 스캔 OCR 이 `1)` 을 `|)` 로 읽거나(실측 fda483-196447
# "OBSERVED:\n|) Your firm failed…"), `1.` 의 마침표를 떨군다(실측 fda483-196455
# "OBSERVED:\n1 There i inadequate…"). 1번이 빠지면 관찰 하나가 통째로 사라지고 건수도 1 줄어든다.
# ★오탐면을 좁게: 첫 앵커가 정확히 `2` 일 때만, 그리고 **마커 바로 뒤**(사이에 공백·`:`·`.` 만)
#   에서만 찾는다 — 문서 중간의 `1`·`I`·`|` 는 볼 일이 없다. 1번이 이미 잡힌 문서는 손대지 않는다.
_FIRST_ITEM_RE = re.compile(r"[\s:.]*([1Il|])\s*[.)]?\s+(?=[A-Z\"“])")


def _with_missing_first_item(scoped: str, anchors: list[re.Match[str]]) -> list[re.Match[str]]:
    """번호 목록 앵커가 `2` 부터 시작하면, 마커 바로 뒤의 깨진 1번 표제를 앞에 붙인다(순수 함수)."""
    if not anchors or anchors[0].group(1) != "2":
        return anchors
    first = _FIRST_ITEM_RE.match(scoped)
    if first is None or first.end() > anchors[0].start():
        return anchors
    return [first, *anchors]


def _select_hyphen_numbered_anchors(
    scoped: str, matches: list[re.Match[str]],
) -> list[re.Match[str]]:
    """하이픈 번호 앵커(②c) 중 관찰 표제만 남긴다(순수 함수).

    · 첫 앵커는 번호 1 이고 마커 바로 뒤(사이에 공백·`:`·`.` 만)여야 한다 — 아니면 전부 버린다.
    · 이후는 **직전 번호 + 1** 인 앵커만 채택하고 나머지(본문 속 `15-Day` 등)는 건너뛴다.
    """
    if not matches or matches[0].group(1) != "1":
        return []
    if scoped[:matches[0].start()].strip(" :.\t\r\n"):
        return []
    out = [matches[0]]
    for m in matches[1:]:
        if int(m.group(1)) == int(out[-1].group(1)) + 1:
            out.append(m)
    return out


def _repair_ocr_leading_digit(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """번호 목록 회수(③)에서 OCR 이 앞에 군더더기 `1` 을 붙인 두 자리 번호를 바로잡는다.

    실측 195561: `3.` 이 `13.` 으로 읽혀 관찰 번호가 13·4·6 이 됐다. 다음 번호보다 큰 두 자리
    번호이고 끝자리가 이전·다음 번호 사이에 들어갈 때만 끝자리로 바꾼다 — 번호가 이미 오름차순인
    문서는 손대지 않는다.
    """
    nums = [int(r["number"]) if r["number"].isdigit() else None for r in rows]
    for i, n in enumerate(nums):
        if n is None or n < 10 or i + 1 >= len(nums) or nums[i + 1] is None:
            continue
        nxt = nums[i + 1]
        prev = next((p for p in reversed(nums[:i]) if p is not None), 0)
        if n > nxt and prev < n % 10 < nxt:
            rows[i] = {**rows[i], "number": str(n % 10)}
            nums[i] = n % 10
    return rows


# [글리프 오인식 표제] 스캔 OCR 이 표제 번호 `1` 을 글자 `I`·`l`·`|` 로 읽는다. 단어 자체도
# 깨지므로(`OBSERVAnON`·`OBSERVATIONS`) 철자에 관용을 두되, **오탐면이 좁도록** 두 가지를
# 요구한다:
#   ① 글리프 뒤가 문장부호이거나 **대문자로 시작하는 다음 단어**일 것
#      — 이게 없으면 산문 "OBSERVATION I observed the process…"(실측 106526)의 `I` 를
#        표제 번호로 오인해 문장을 두 동강 낸다. 대문자 요구가 그 둘을 가른다.
#   ② 단어 철자는 대소문자를 고정하지 않는다(OCR 이 섞는다) — 대신 ①이 문턱을 만든다.
# ★★`(?-i:[A-Z])` 필수. 패턴 전체가 re.I 라 그냥 `[A-Z]` 라고 쓰면 **소문자도 매칭돼**
#   조건이 무력화된다(이 파일에서 두 번째로 밟은 함정 — 리댁션 마커 정규식과 같다).
_OBS_GLYPH_NUM_RE = re.compile(
    r"\bO\s?B\s?S\s?E\s?R\s?V\s?A\s?[Tt]\s?[Ii]\s?[Oo]\s?[Nn]S?\s*[#.:\-]?\s*"
    r"([Il|])(?=[\s.:)]*(?:(?-i:[A-Z])|$))",
    re.I,
)

# 마커 뒤 첫 문장이 **결함 주장**인가. ⑤ 는 번호라는 구조적 근거 없이 문장 하나를 관찰로
# 승격하므로, 구조 대신 **의미**로 문턱을 만든다. 이게 없으면 마커 뒤에 오는 제품 설명
# ("Sterile, injectable liquid dosage form preparation" — 실측)이 그대로 지적사항이 된다.
# 어휘는 실측 36건의 첫 문장에서 뽑았다(not·failure·insanitary·improperly·non-·falls below…).
# ★거짓 음성(놓침)은 침묵으로 끝나지만 거짓 양성은 공개 DB 에 남는다 — 좁게 잡는다.
_DEFICIENCY_CLAIM_RE = re.compile(
    r"\bnot\b|\bno\b|\bnever\b|\bfail(?:ed|ure|s|ing)?\b|\binadequate(?:ly)?\b"
    r"|\bdeficien(?:t|cy|cies)\b|\bins?anitary\b|\bunsanitary\b|\block(?:ing|s|ed)?\b"
    r"|\black(?:ing|s|ed)?\b|\babsent\b|\bincomplete\b|\bimproper(?:ly)?\b|\bunable\b"
    r"|\bwithout\b|\bcontaminat\w*\b|\bdeviat\w*\b|\bexpired\b|\bunvalidated\b"
    r"|\buncalibrated\b|\bfalls?\s+below\b|\bdiffers?\s+from\b|\bnon-\w+"
    # [2026-11-07] 누출·유출을 서술하는 지적("allows for leaking/spilling" — 실측 fda483-195467)
    r"|\bleak(?:s|ing|ed|age)?\b|\bspill(?:s|ing|ed|age)?\b",
    re.I,
)
# 시스템 기반 483 의 **절 제목**(`DRUG SUBSTANCE (COMPONENT)` · `QUALITY SYSTEM`)이 번호 없는
# 단일 관찰 앞에 붙는 꼴. ⑤ 는 마커 바로 뒤를 표제로 삼으므로, 제목을 떼지 않으면 표제가
# "DRUG SUBSTANCE (COMPONENT) The design …" 으로 저장된다(실측 fda483-195467). 대문자 단어만
# 이어지고 바로 뒤에 일반 문장(대문자+소문자)이 올 때만 뗀다.
_LEADING_SECTION_HEADING_RE = re.compile(
    r"^\s*(?:[A-Z][A-Z&/\-]+(?:\s+\([A-Z][A-Z &/\-]*\))?\s+){1,6}(?=[A-Z][a-z])")


def _single_unnumbered_observation(
    scoped: str, hints: dict[str, str], gate: Any,
) -> list[dict[str, str]]:
    """마커 뒤 본문 전체를 **관찰 1건**으로 승격한다(번호 없는 옛 양식 전용).

    ★번호가 없으므로 "여기서 시작한다"는 구조적 근거가 마커 하나뿐이다. 그래서 통과
      조건을 셋으로 둔다:
        ① 기존 회수 게이트(_is_recovered_deficiency_publishable) — 양식 문구·깨짐 차단
        ② **결함 주장 어휘**(_DEFICIENCY_CLAIM_RE) — 제품 설명·표제 나열을 배제
        ③ 표제가 지나치게 짧지 않을 것 — 한두 단어짜리 조각은 문장이 아니다
      셋 다 만족하지 못하면 **아무것도 내지 않는다**(오늘의 침묵이 잘못된 공개보다 낫다).
    """
    # ②③④ 와 **같은 조립 코드**를 쓴다(둘이 갈라지지 않게) — 앵커만 "본문 맨 앞"이다.
    chunk = _clean_observation_chunk(scoped or "")
    chunk = gf.strip_fda483_page_header(chunk, **hints)
    chunk = _LEADING_SECTION_HEADING_RE.sub("", chunk, count=1)
    deficiency, detail = _first_sentence(chunk)
    deficiency = strip_leading_observation_noise(deficiency)
    deficiency = strip_leaked_header_prefix(deficiency, hints.get("establishment_type", ""))
    if len(deficiency) < FDA483_SINGLE_OBS_MIN_CHARS:
        return []
    if not _DEFICIENCY_CLAIM_RE.search(deficiency):
        return []
    if not gate(deficiency):
        return []
    clean_detail = _clean_observation_detail(detail)
    clean_detail = gf.strip_fda483_page_header(clean_detail, **hints)
    return [{
        "number": "1",
        "deficiency": deficiency,
        "detail": _finalize_detail(clean_detail),
    }]


def _extract_483_observations(
    pdf_bytes: bytes, header_hints: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """483 PDF bytes → Observation rows. 공개 API(테스트/후속 재사용용), LLM/OCR 없음."""
    try:
        from collect_mfds_gmp_inspection import _extract_pdf_text
    except Exception:  # noqa: BLE001
        return []
    text, _status = _extract_pdf_text(pdf_bytes, max_chars=None)
    return _extract_483_observations_from_text(text, header_hints)


def _signal_tier(record_type: str, establishment_type: str, excerpt: str) -> str:
    """483 = Tier 3. 무균 시설/신호는 Tier 3 floor, distributor-only 는 하향(§4)."""
    et = (establishment_type or "").lower()
    blob = f"{et} {excerpt}".lower()
    if "sterile" in blob or _kw_any(blob, STERILE_BIO_TIER3_FLOOR):
        return "Tier 3"            # 무균 시설/치명 신호 → Tier 3 floor
    base = "Tier 3" if record_type == RECORD_TYPE_483 else "Tier 2"
    if "distributor" in et and "manufactur" not in et:
        base = {"Tier 3": "Tier 2", "Tier 2": "Tier 1"}.get(base, base)
    return base


def _site_country(country: str, state: str) -> str:
    """Site Country(소재국) 매핑(HOLD②). Country 우선(해외), 공란+State(미국) → 'United States'.

    State(주)는 절대 Site Country 에 넣지 않는다 — GRM 의 Site Country 의미(소재국)와 어긋남.
    """
    if country:
        return country
    if state:
        return "United States"
    return ""


def _to_item(nrow: dict[str, str], excerpt: str,
             observations: list[dict[str, str]] | None = None,
             body_full: str = "", text_status: str = "",
             inspectors: list[str] | None = None,
             observation_count: int | None | str = "same",
             page_seam: bool = False) -> IntakeItem | None:
    """정규화 행(+excerpt) → IntakeItem. 수의/기기/식품 도메인은 None(드롭).

    `body_full`(비공백)이면 raw 에 `fda483_body_full` 로 실어 deep_analysis fan-out 입력으로 쓴다
    (ENABLE_FDA_483_DEEP 게이트 산출 — WL wl_body_full 동형). 결정론 Observation 상세와 별개 층.

    `text_status` 는 PDF 텍스트층 확보 결과 코드다. **아무 본문층도 못 얻은 경우에만**
    `fda483_text_status` 로 raw 에 남긴다 — 하류(card_scaffold.`_absent_reason`)가 "왜 비었는지"를
    사람 문장으로 바꿔 prose_input 에 실어, 코드와 LLM 이 사유를 **지어내지** 않게 하기 위해서다.
    본문을 얻었으면 사유가 없으므로 키 자체를 달지 않는다(골든 additive).

    `inspectors`(비어있지 않으면) raw 에 `fda483_inspectors` 로 실사관 이름 목록을 싣는다
    (`_extract_483_inspectors` 산출 — ENABLE_FDA_483_OBSERVATIONS/DEEP 과 독립인 순수 결정론
    층). 빈 리스트/None 이면 키 자체를 달지 않는다(다른 조건부 raw 필드와 동일 관례)."""
    record_type = nrow["record_type"]
    media_id = nrow["media_id"]
    company = nrow["company"]
    fei = nrow["fei"]
    state = nrow["state"]
    country = nrow.get("country", "")
    establishment_type = nrow.get("establishment_type", "")
    record_date = nrow["record_date"]                    # 실사일(원문 MM/DD/YYYY 유지)
    publish_iso = _parse_mdy(nrow["publish_date"])

    # 노이즈/관련성 게이트 — gate_blob 으로 도메인 판정. 입력에서 양식 상용구를 먼저 지운다
    # (뒷면 704(b) 인용문의 cosmetic·체크박스의 medical device 가 의약품 483 을 버리던 결함).
    gate_excerpt = strip_483_form_boilerplate(excerpt)
    gate_blob = " ".join([company, establishment_type, country, record_type, gate_excerpt])
    # 장부 basis: 본문을 읽었으면 text, 못 읽은 채 메타만으로 판정하면 text_missing(다음에 다시 본다).
    ledger_basis = _xl.BASIS_TEXT if text_status == "ok" else _xl.BASIS_TEXT_MISSING
    obs_text = " ".join(f"{o.get('deficiency', '')} {o.get('detail', '')}"
                        for o in (observations or []))
    body_text = f"{gate_excerpt} {strip_483_form_boilerplate(obs_text)}"
    vet_kept = keeps_483_with_vet_words(company, establishment_type, body_text)
    if _kw_any(gate_blob.lower(), QA_HARD_EXCLUDE_TERMS) and not vet_kept:   # 수의/동물용 하드 드롭
        _record_483_exclusion(nrow, "veterinary_hard_exclude", ledger_basis,
                              detail=_matched_terms(gate_blob.lower(), QA_HARD_EXCLUDE_TERMS))
        return None
    # [2026-10-26] 시설 유형·관찰 본문으로 범위 밖(혈액·조직·임상·식품·기기) 드롭.
    if is_out_of_scope_483(establishment_type, body_text):
        _record_483_exclusion(nrow, "out_of_scope_facility", ledger_basis,
                              detail=", ".join(out_of_scope_483_terms(establishment_type, body_text)))
        return None
    # [2026-11-08] 시설 유형이 의약품·생물의약품이면 업체명은 관련성 판정에 넣지 않는다 —
    # FDA 가 직접 적은 시설 분류가 업체 이름의 낱말보다 강한 증거다. OTC 의약품 제조소
    # Hankook Cosmetics 가 이름의 "Cosmetics" 때문에 Unrelated 로 버려졌다. 수의 하드 드롭은
    # 위에서 업체명까지 이미 봤으므로 그대로다. compute_relevance 자체는 손대지 않는다(FR·회수·
    # MFDS 도 같은 함수를 쓴다).
    pharma_est = is_pharma_establishment_483(establishment_type)
    relevance_parts = ((establishment_type, record_type, gate_excerpt)
                       if pharma_est
                       else (company, establishment_type, record_type, gate_excerpt))
    relevance = compute_relevance(*relevance_parts)
    # [2026-11-12] 같은 원칙을 본문 낱말에도 적용한다 — 의약품 시설의 483 본문이 식품·기기 낱말을
    # **지적 내용으로** 담는 경우(실측 195803 무균 조제 약국: "dietary supplement grade APIs were
    # observed in your firm's raw material storage" — 건기식 등급 원료를 의약품에 쓴 것 자체가 지적)
    # 제외 키워드가 Unrelated 를 냈다. 시설 유형이 의약품이면 제외 키워드로는 버리지 않는다.
    # 수의/동물용은 위에서 의약품 483 으로 확인된 것(vet_kept)만 남긴다.
    if (relevance == "Unrelated" and pharma_est
            and (vet_kept or not is_veterinary_domain(" ".join(relevance_parts).lower()))):
        relevance = "Possible"
    # [2026-12-23] 유형이 그냥 Manufacturer 이고 걸린 낱말이 cosmetic 뿐인 의약품 483 은 남긴다.
    if relevance == "Unrelated" and keeps_483_with_cosmetic_words(company, establishment_type, body_text):
        relevance = "Possible"
    if relevance == "Unrelated":           # 기기/식품/화장품 도메인 → 드롭(QA 범위 밖)
        _record_483_exclusion(nrow, "unrelated_domain", ledger_basis,
                              detail=_matched_terms(" ".join(relevance_parts).lower(),
                                                    QA_EXCLUDE_KEYWORDS))
        return None
    if relevance == "Pending":
        relevance = "Possible"             # 483 은 제조 실사 맥락 → 보수적 보존

    tier = _signal_tier(record_type, establishment_type, excerpt)
    type_or_class = TYPE_FDA_483 if record_type == RECORD_TYPE_483 else TYPE_FDA_EIR
    pdf_url = _pdf_url(media_id)
    # 목록의 State·Country 칸이 비는 483 이 있다 — 그때만 서식의 업체 주소 칸을 읽는다(2026-12-26).
    site_country = _site_country(country, state) or form_483_country(body_full)

    raw_payload: dict[str, Any] = {
        "channel": "fda-483",
        "firm": company,
        "fei_number": fei,
        "record_type": record_type,
        "establishment_type": establishment_type,
        "record_date": record_date,
        "publish_date": nrow["publish_date"],
        "country": country,
        "site_state": state,          # 미국 주(소재국 아님 — Site Country 와 분리)
        "media_id": media_id,
        "pdf_url": pdf_url,
        # compute_modality 가 시설유형의 'drug' 단서를 보도록 product_type 으로 정규화.
        "product_type": establishment_type,
    }
    if excerpt:
        raw_payload["fda483_excerpt"] = excerpt
    if observations:
        raw_payload["fda_483_observations"] = observations
        # [건수 2026-11-23] 원문 관찰 건수가 rows 길이와 다를 때만 싣는다(같으면 키 없음 — 골든
        # additive). None = 번호 불연속으로 단정 불가 → 스캐폴드가 count 를 비운다.
        # 기본값 "same" = 호출부가 건수를 따로 세지 않음(백필 등 — 스캐폴드가 rows 로 센다).
        if observation_count != "same" and observation_count != len(observations):
            raw_payload["fda_483_observation_count"] = observation_count
        if page_seam:
            raw_payload["fda_483_page_seam"] = True   # 쪽 이음새를 이어 뽑은 관찰(extract_483_observations_joined)
    if inspectors:
        raw_payload["fda483_inspectors"] = inspectors   # 서명블록 실사관 이름(결정론·정밀도 최우선)
    if body_full:
        raw_payload["fda483_body_full"] = body_full   # deep_analysis fan-out 입력(전문)
    if text_status and text_status not in ("ok", "") and not (excerpt or observations or body_full):
        raw_payload["fda483_text_status"] = text_status   # 결손 사유(본문 전무일 때만)

    # Modality 는 raw_signals 행을 만들 때 분류기가 raw_payload(product_type)+headline/body 로
    # compute_modality 한다(IntakeItem 에 저장 필드 없음 — 타 수집기와 동일).
    label = "FDA 483" if record_type == RECORD_TYPE_483 else "FDA EIR"
    locale = country or (f"{state}, United States" if state else "")
    body = (
        f"FDA {record_type} — OII FOIA Electronic Reading Room 공개 실사 기록.\n"
        # [어휘 분리 2026-07-20] '원문 미기재'는 원문에 없다는 단정이라 거짓일 수 있다 —
        # 여기서는 우리가 확보 못 했다는 사실만 말한다(card_scaffold.VALUE_UNKNOWN 과 동일 취지).
        f"제조소/업체: {company or '미확인'}"
        + (f" (FEI {fei})" if fei else "")
        + (f"\n시설 유형: {establishment_type}" if establishment_type else "")
        + (f"\n소재: {locale}" if locale else "")
        + f"\n출처: {OII_READING_ROOM_URL}"
    )

    return IntakeItem(
        source=SOURCE_FDA_483,
        document_id=f"fda483-{media_id}",            # media id 안정 → dedup
        date_iso=publish_iso,                        # 공개일(윈도우·카드 발행일)
        headline=f"[{label}] {company or media_id}",
        official_url=pdf_url,                        # 건별 483 PDF (per-item L1)
        type_or_class=type_or_class,
        firm=company,
        body=body,
        api_query=OII_READING_ROOM_URL,
        qa_relevance=relevance,
        osd_relevance="N/A",
        source_type=SRC_TYPE_OFFICIAL_PAGE,
        signal_tier=tier,
        raw_payload=raw_payload,
        source_url=OII_READING_ROOM_URL,
        site_country=site_country,                   # Country(해외) 또는 'United States'/''
        language=LANGUAGE_EN,
        region_jurisdiction=REGION_FDA,
    )


def collect_fda_483(
    start: date, end: date, *, skip_document_ids: set[str] | None = None,
) -> tuple[list[IntakeItem], str | None]:
    """FDA 483 수집 진입점. (items, error_msg).

    ★`skip_document_ids` — **이미 저장소에 있는 문서의 PDF fetch·OCR 을 건너뛴다**
      (2026-08-02 실측 결함). 종전에는 창(기본 30일) 안의 문서를 매일 전부 다시 받아
      OCR 하고, 440줄 뒤 적재 시점에 dedup 으로 버렸다 — 08-01 실행은 **신규 문서 1건**을
      위해 OCR 200쪽(예산 전량)을 태우고 17건을 예산 부족으로 넘겼다. 3일 연속 같은 값.
      건너뛴 문서는 어차피 `insert_items` 가 같은 키로 버리므로 **산출물은 불변**이고,
      handoff 의 `inmemory_raw` 도 과거 New row 는 Notion 에서 폴백 조회한다.
      키 형식은 적재 dedup 과 **같은** `"{source}::{document_id}"` — 두 곳이 갈리면
      건너뛴 문서가 되레 적재되거나 그 반대가 된다.

    전수 backbone = DataTables AJAX(1차) → 전수 JSON(2차). 둘 다 사망 시에만 정적 HTML
    폴백(부분) + warning.
    - 백본 3단 모두 실패 → error.
    - 483 행 0 → 구조 변경 의심 error(침묵 금지).
    - 윈도우 내 0건 → 정상(빈 리스트·error 없음).
    - PDF excerpt/Observation 실패는 graceful(키 미기록·메타 카드 유지·LAST_HEALTH 경고).
    """
    global LAST_HEALTH, _LAST_BACKBONE
    _LAST_BACKBONE = BACKBONE_DATATABLES     # 실행별 리셋(테스트 스텁 시 이전 값 누출 방지)
    # [발행일 추가 예산] 진입 시점에 마감 전이면 넓힌 예산으로 시작하고, 루프에서 마감이
    # 지나는 순간 기본 예산으로 되돌린다(이미 쓴 만큼은 기본 예산에서 차감).
    burst_granted = _burst_active()
    _OCR_BUDGET["remaining"] = (max(FDA483_OCR_PAGE_BUDGET, FDA483_BURST_OCR_PAGE_BUDGET)
                                if burst_granted else FDA483_OCR_PAGE_BUDGET)   # 실행별 리셋
    _OCR_BUDGET["used"] = 0
    reset_ocr_health()
    excerpt_health: dict[str, Any] = {
        **cap_health("FDA 483 PDF", None, 0),
        "attempted": 0, "ok": 0, "failed": 0, "capped": False, "warnings": [],
        # [수집 사각 표면화 2026-07-27] cap 때문에 **한 번도 시도되지 않은** 윈도우 내 문서 수.
        # 종전엔 "cap 도달" 한 줄만 남아 몇 건이 통째로 빠졌는지 아무도 몰랐고, 그 문서들이
        # "원문 없음" 카드로 발행됐다. 숫자를 남겨야 사각이 보인다.
        "skipped_no_attempt": 0,
        "overflow_ids": [], "overflow_urls": {},
        # [2026-10-26 #1168] PDF 를 받았지만 _to_item 이 범위 밖(기기·식품·수의)으로 버린 문서 수.
        # 이 문서들의 추출 실패는 아래에서 failed/warnings 에서 되돌린다 — 버릴 문서의 OCR
        # 품질이 7일 연속 "degraded" 경보로 올라왔다(10-20~26, 의료기기·FSVP 483 3건).
        "dropped_out_of_scope": 0,
        # 시설 유형(혈액·조직·임상·식품·기기)만으로 범위 밖이라 PDF 를 받지 않은 문서 수.
        "skipped_out_of_scope_type": 0,
        # [발행일 추가 예산] 넓힌 예산을 받았는가 · 실행 도중 마감이 지나 기본 상한으로 돌아갔는가.
        "burst_granted": burst_granted, "burst_deadline_hit": False,
    }
    observations_enabled = _observations_enabled()
    observations_health: dict[str, Any] = {
        "enabled": observations_enabled, "attempted": 0, "extracted": 0,
        "failed": 0, "warnings": [],
    }
    # [483 분석층 2026-07-02] deep(전문 보존) 관측. 결정론 Observation 과 독립(위 _deep_enabled).
    deep_enabled = _deep_enabled()
    deep_health: dict[str, Any] = {
        "enabled": deep_enabled, "attempted": 0, "stored": 0, "failed": 0, "warnings": [],
    }
    # [실사관 추출 2026-07-30] 순수 결정론 파서 — ENABLE_FDA_483_OBSERVATIONS/DEEP 과 독립으로
    # 항상 수행(네트워크 추가 요청 0, 이미 받은 text 재사용). "enabled" 키가 없는 것은 의도
    # (플래그 게이트 자체가 없다는 뜻 — observations_health/deep_health 와의 차이).
    inspectors_health: dict[str, Any] = {
        "attempted": 0, "extracted": 0, "failed": 0, "warnings": [],
    }
    LAST_HEALTH = {
        "fda483_excerpt": excerpt_health,
        "fda_483_observations": observations_health,
        "fda_483_deep": deep_health,
        "fda483_inspectors": inspectors_health,
        "source_degraded": False,
        "fda_483_ocr": ocr_health(),
    }

    log("INFO", f"FDA 483 수집(백본 3단 DataTables→전수JSON→정적HTML): {OII_READING_ROOM_URL}")
    try:
        keep_rows, html_data_count, source_degraded = _fetch_html_rows(start)
    except FdaBotBlockError:
        LAST_HEALTH["status"] = FDA_BOT_BLOCK
        return [], FDA_BOT_BLOCK
    if not keep_rows:
        LAST_HEALTH = {
            "fda483_excerpt": excerpt_health,
            "fda_483_observations": observations_health,
            "fda_483_deep": deep_health,
            "fda483_inspectors": inspectors_health,
            "source_degraded": source_degraded,
            "backbone": _LAST_BACKBONE,
            "fda_483_ocr": ocr_health(),
        }
        return [], ("FDA 483 수집 실패: 백본 3단(DataTables/전수JSON/정적HTML) 모두 483 행 0 — "
                    "소스 구조 변경 또는 일시 장애(수동 확인 필요)")

    # Publish Date 윈도우 필터(전수 평가·정렬 비의존). 최신 N건 excerpt cap 위해 publish desc 정렬.
    in_window = [r for r in keep_rows
                 if _within_window(_parse_mdy(r["publish_date"]), start, end)]
    in_window.sort(key=lambda r: _parse_mdy(r["publish_date"]), reverse=True)

    items: list[IntakeItem] = []
    seen: set[str] = set()
    known = skip_document_ids or set()
    skipped_known = 0
    skipped_excluded = 0
    body_error = None
    pdf_candidates = 0
    for nrow in in_window:
        media_id = nrow["media_id"]
        if not media_id or media_id in seen:
            continue
        seen.add(media_id)
        # ★이미 저장된 문서는 PDF 를 아예 받지 않는다. 적재 dedup 과 **동일한 키**를 쓴다.
        if known and f"{SOURCE_FDA_483}::fda483-{media_id}" in known:
            skipped_known += 1
            continue
        # 시설 유형만으로 범위 밖이면 PDF 도 받지 않는다(유형은 FDA 가 적은 확정값 — 본문이
        # 판정을 뒤집지 않는다). 본문이 필요한 기기 판정은 _to_item 에서 한다.
        if is_out_of_scope_483_establishment(nrow.get("establishment_type", "")):
            excerpt_health["skipped_out_of_scope_type"] += 1
            _record_483_exclusion(nrow, "out_of_scope_type", _xl.BASIS_METADATA)
            continue
        # ★제외 장부: **같은 규칙 버전으로 이미 버린** 문서는 PDF 를 다시 받지 않는다(하루 한도 낭비 방지).
        #   규칙 버전이 바뀌었으면 None → 아래로 내려가 다시 판정한다(묶어 둔 옛 버전은 예외).
        _prior = prior_483_exclusion(f"fda483-{media_id}")
        if _prior is not None:
            skipped_excluded += 1
            _record_483_exclusion(nrow, _prior.reason_code, _prior.basis, _prior.rule_version)   # 마지막 본 날 갱신
            continue

        # 483 PDF 결함 excerpt + Observation 상세 + (deep on) 전문 보존(cap 내 시도).
        # 실패는 키 미기록 + warning(graceful — 결정론/deep 어느 층이 빠져도 요약카드는 유지).
        excerpt = ""
        observations: list[dict[str, str]] = []
        observation_count: int | None | str = "same"
        page_seam = False
        body_full = ""
        inspectors: list[str] = []
        # [결손 사유 전파 2026-07-20] 본문을 못 얻었을 때 **왜** 못 얻었는지. 종전엔 이 사유가
        # health 카운터에만 남고 카드로는 "없음"만 갔고, 이유를 모르는 하류가 이유를 지어냈다
        # (디제스트가 "스캔·비공개로 상세가 제공되지 않아" 라고 단정한 사례). cap 에 걸려 아예
        # 시도하지 못한 경우도 결손이므로 사유를 남긴다.
        text_status = "not-attempted"
        fetched = False
        health_marks = [(h, h["failed"], len(h["warnings"]))
                        for h in (excerpt_health, observations_health, deep_health,
                                  inspectors_health)]
        pdf_url = _pdf_url(media_id)
        # [FIND-1 M10a] Observation 추출의 페이지헤더 스크럽 힌트 — 이 행(nrow)의 시설유형/
        # FEI/업체명을 strip_fda483_page_header 에 그대로 넘겨 OCR 공백변형까지 흡수한다.
        header_hints = {
            "establishment_type": nrow.get("establishment_type", ""),
            "fei_number": nrow.get("fei", ""),
            "firm_name": nrow.get("company", ""),
        }
        # ★ `capped` 로 루프를 빠져나가지 않는다 — 종전 `and not capped` 는 상한 도달 후
        #   첫 문서에서만 분기를 평가해 **몇 건이 통째로 빠졌는지 셀 수 없었다**. 이제 전건을
        #   지나가며 미시도 수를 센다(작업은 여전히 상한까지만 — 비용 불변).
        if pdf_url:
            pdf_candidates += 1
        if pdf_url and not body_error:
            in_scope_attempted = (excerpt_health["attempted"]
                                  - excerpt_health["dropped_out_of_scope"])
            burst = burst_granted and _burst_active()
            if burst_granted and not burst and not excerpt_health["burst_deadline_hit"]:
                excerpt_health["burst_deadline_hit"] = True
                _OCR_BUDGET["remaining"] = min(
                    _OCR_BUDGET["remaining"],
                    max(0, FDA483_OCR_PAGE_BUDGET - _OCR_BUDGET["used"]))
                log("INFO", "FDA 483 발행일 추가 예산 마감 — 이후 문서는 기본 상한"
                            f"({FDA483_EXCERPT_MAX_ITEMS}건·OCR {FDA483_OCR_PAGE_BUDGET}쪽)으로")
            max_items, max_fetches = _pdf_caps(burst)
            if (in_scope_attempted >= max_items
                    or excerpt_health["attempted"] >= max_fetches):
                excerpt_health["capped"] = True
                excerpt_health["skipped_no_attempt"] += 1
                # 상한 밖 문서 번호 — 이월 대기열(N4-2 collect_backlog)이 번호마다 남긴다.
                excerpt_health["overflow_ids"].append(f"fda483-{media_id}")
                excerpt_health["overflow_urls"][f"fda483-{media_id}"] = pdf_url
            else:
                excerpt_health["attempted"] += 1
                if FDA483_EXCERPT_DELAY_SECONDS:
                    time.sleep(FDA483_EXCERPT_DELAY_SECONDS)
                # 483 전문(200000 상한)을 읽는다 — 결정론 Observation·deep 전문 모두 8쪽+ 483 의
                # 뒤 Observation 까지 담기게(공유 엔진 12000 기본이 절단하던 것 보완). excerpt 는
                # 이 text 에서 앵커 뒤 1500자만 다시 잘라 산출물 불변.
                text, status = _fetch_fda483_pdf_text(pdf_url)
                if status == FDA_BOT_BLOCK:
                    body_error = FDA_BOT_BLOCK
                fetched = True
                text_status = status if not text else "ok"
                # [실사관 추출 2026-07-30] 반드시 **청소 이전** 원시 text 에서 추출한다 —
                # `_clean_observation_detail`/`_FDA483_FOOTER_RE` 는 서명블록을 지우는 것이
                # 목적이라(발행 게이트가 그 결과에 의존) 그 뒤 텍스트에는 이름이 남지 않는다.
                # 플래그와 무관(순수 파서, 추가 네트워크 요청 없음 — 이미 받은 text 재사용).
                inspectors_health["attempted"] += 1
                inspectors = _extract_483_inspectors(text) if text else []
                if inspectors:
                    inspectors_health["extracted"] += 1
                else:
                    inspectors_health["failed"] += 1
                    warn = (f"FDA 483 inspectors 미확보"
                            f"({status if not text else 'no-inspectors'}): {pdf_url}")
                    inspectors_health["warnings"].append(warn)
                    log("WARN", warn + " — 카드 발행에는 영향 없음(선택 슬롯)")
                excerpt = _extract_fda483_excerpt(text) if text else ""
                if excerpt:
                    excerpt_health["ok"] += 1
                else:
                    excerpt_health["failed"] += 1
                    warn = f"FDA 483 excerpt 실패({status if not text else 'no-excerpt'}): {pdf_url}"
                    excerpt_health["warnings"].append(warn)
                    log("WARN", warn + " — 메타 카드로 유지(manual_review)")
                if observations_enabled:
                    observations_health["attempted"] += 1
                    obs_seen: list[str] = []
                    observations = (
                        extract_483_observations_joined(text, header_hints, seen=obs_seen)
                        if text else []
                    )
                    page_seam = bool(observations) and observations != _extract_483_observations_from_text(
                        text, header_hints)
                    if observations:
                        observations_health["extracted"] += 1
                        observation_count = fda483_observation_count(observations, obs_seen)
                        if observation_count is None:
                            warn = (f"FDA 483 관찰 건수 단정 불가(번호 "
                                    f"{[o.get('number') for o in observations]}·표제 {obs_seen}): "
                                    f"{pdf_url}")
                            observations_health["warnings"].append(warn)
                            log("WARN", warn + " — count 비움(rows 는 보존)")
                    else:
                        observations_health["failed"] += 1
                        warn = (f"FDA 483 observations 실패"
                                f"({status if not text else 'no-observations'}): {pdf_url}")
                        observations_health["warnings"].append(warn)
                        log("WARN", warn + " — 요약카드로 유지")
                # [483 분석층] 전문 보존 — 파싱 가능한 실제 483(Observation ≥1)일 때만 보존해
                # fan-out 이 스캔본/표지-only/깨진 텍스트를 LLM 입력으로 삼지 않게 한다(환각 통제).
                # ENABLE_FDA_483_OBSERVATIONS 와 독립(순수 파서 재사용 — 그 플래그와 무관하게 판정).
                if deep_enabled:
                    deep_health["attempted"] += 1
                    parsed = (
                        _extract_483_observations_from_text(text, header_hints) if text else []
                    )
                    if parsed:
                        body_full = text
                        deep_health["stored"] += 1
                    else:
                        deep_health["failed"] += 1
                        warn = (f"FDA 483 deep 전문 미확보"
                                f"({status if not text else 'no-observations'}): {pdf_url}")
                        deep_health["warnings"].append(warn)
                        log("WARN", warn + " — 분석층 없이 발행(결정론 상세·요약카드는 유지)")

        item = _to_item(nrow, excerpt, observations, body_full, text_status,
                        inspectors=inspectors, observation_count=observation_count, page_seam=page_seam)
        if item is None and fetched:
            # 버린 문서의 추출 실패는 수집 품질이 아니다 — 시도(attempted)는 실제 비용이라 남기고
            # 실패·경고만 되돌린다. 경보 판정(grm_health)은 failed>0 만 본다.
            excerpt_health["dropped_out_of_scope"] += 1
            for h, failed0, nwarn0 in health_marks:
                h["failed"] = failed0
                del h["warnings"][nwarn0:]
        if item is not None:             # dedup 은 위 media_id seen 으로 보장(doc_id=fda483-<id>)
            items.append(item)

    excerpt_health.update(cap_health("FDA 483 PDF", pdf_candidates,
                                     excerpt_health["attempted"], cap_hit=excerpt_health["capped"]))
    LAST_HEALTH = {
        "fda483_excerpt": excerpt_health,
        "fda_483_observations": observations_health,
        "fda_483_deep": deep_health,
        "fda483_inspectors": inspectors_health,
        "source_degraded": source_degraded,
        "backbone": _LAST_BACKBONE,
        "fda_483_ocr": ocr_health(),
        # 조용한 최적화를 만들지 않는다 — 몇 건을 안 받았는지 표면화한다. 이 값이 창 안
        # 후보 수에 근접하는 것이 정상이고(신규는 하루 한두 건), 갑자기 0 이 되면 dedup
        # 조회가 죽어 폴백했다는 뜻이다.
        "fda483_skipped_known": skipped_known,
        "fda483_skipped_excluded": skipped_excluded,   # 제외 장부(같은 규칙 버전)로 건너뛴 수
    }
    if body_error:
        LAST_HEALTH["status"] = body_error
    # [침묵 금지 2026-07-30] 엔진 부재는 문서 사정이 아니라 **환경 사정**이다 — 고치면
    # 되찾을 수 있는 결손이므로 건수와 사유를 로그에 올리고, health 경보로도 승격시킨다
    # (grm_health.fda483-ocr-engine-missing). 종전에는 status 문자열만 raw 에 묻혔다.
    if _OCR_HEALTH["engine_unavailable"]:
        log("WARN", f"FDA 483 OCR 엔진 사용 불가 — 스캔본 {_OCR_HEALTH['engine_unavailable']}건이 "
                    f"본문 없이 처리됐다({_OCR_HEALTH['engine_reason']}). "
                    "러너에 tesseract-ocr + tesseract-ocr-eng 가 설치됐는지 확인하라 "
                    "(.github/actions/setup-ocr).")
    if excerpt_health["capped"]:
        log("WARN", f"FDA 483 PDF 상한({FDA483_EXCERPT_MAX_ITEMS}) 도달 — 윈도우 내 "
                    f"{excerpt_health['skipped_no_attempt']}건이 **한 번도 시도되지 않았다**. "
                    "그 문서들은 원문을 확보하지 못한 채 발행된다(FDA483_PDF_MAX_ITEMS 로 상향 가능)")
    if _OCR_BUDGET["remaining"] <= 0:
        log("WARN", f"FDA 483 OCR 페이지 예산({FDA483_OCR_PAGE_BUDGET}쪽) 소진 — "
                    "이후 스캔본은 OCR 없이 진행(FDA483_OCR_PAGE_BUDGET 로 상향 가능)")
    log("INFO", f"FDA 483 완료: {len(items)}건 (윈도우내 후보 {len(in_window)}, "
                f"기보유 건너뜀 {skipped_known}, 제외장부 건너뜀 {skipped_excluded}, "
                f"483 행 {len(keep_rows)}/{html_data_count}, "
                f"source={_LAST_BACKBONE}{'·부분/동결의심' if source_degraded else ''}) "
                f"· excerpt attempted={excerpt_health['attempted']} ok={excerpt_health['ok']} "
                f"failed={excerpt_health['failed']} "
                f"미시도={excerpt_health['skipped_no_attempt']} "
                f"범위밖드롭={excerpt_health['dropped_out_of_scope']} "
                f"범위밖유형={excerpt_health['skipped_out_of_scope_type']} "
                f"· OCR {_OCR_BUDGET['used']}/{FDA483_OCR_PAGE_BUDGET}쪽 "
                f"발행일추가예산={'on' if burst_granted else 'off'}"
                f"{'(마감 도달)' if excerpt_health['burst_deadline_hit'] else ''} "
                f"ok={_OCR_HEALTH['ok']} 엔진불가={_OCR_HEALTH['engine_unavailable']} "
                f"예산초과={_OCR_HEALTH['budget_skipped']} "
                f"전면재판독={_OCR_HEALTH['reocr_adopted']}/{_OCR_HEALTH['reocr_tried']} "
                f"· observations enabled={observations_enabled} "
                f"attempted={observations_health['attempted']} "
                f"extracted={observations_health['extracted']} "
                f"failed={observations_health['failed']} · deep enabled={deep_enabled} "
                f"attempted={deep_health['attempted']} stored={deep_health['stored']} "
                f"failed={deep_health['failed']} "
                f"· inspectors attempted={inspectors_health['attempted']} "
                f"extracted={inspectors_health['extracted']} "
                f"failed={inspectors_health['failed']}")
    return items, body_error
