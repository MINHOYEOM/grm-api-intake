#!/usr/bin/env python3
"""GRM MFDS GMP Inspection Result Collector - Phase 2d.

Collects metadata from nedrug's public "의약품등 GMP 실사 결과공개"
HTML board, then best-effort extracts public attachment text.
"""

from __future__ import annotations

import functools
import io
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from grm_common import cap_health, env_flag, http_get_bytes, log
from collect_intake import (
    IntakeItem,
    SOURCE_MFDS,
    SRC_TYPE_OFFICIAL_SCRAPE,
    _within_window,
)


BOARD_URL = "https://nedrug.mfds.go.kr/pbp/CCBBD03"
LIST_URL = "https://nedrug.mfds.go.kr/pbp/CCBBD03/getList"
DOWNLOAD_URL_BASE = "https://nedrug.mfds.go.kr/cmn/edms/down/"

TYPE_GMP_INSPECTION = "gmp-inspection"
LANGUAGE_KO = "KO"
REGION_MFDS = "Korea (MFDS)"

PAGE_SIZE = 100
MAX_PAGES = 10
ATTACHMENT_REQUEST_DELAY_SECONDS = 1.0
# 2026-11-10 저장 단계 절단 제거(대표 지시: 저장은 원문 그대로, 줄이기는 표시 단계에서만).
HTTP_RETRIES = 3

LAST_HEALTH: dict[str, Any] = {}

_NO_DEFICIENCY_RE = re.compile(
    r"(지적\s*\(?보완\)?\s*사항\s*(?:\(Deficiencies\))?\s*없음|"
    r"지적\s*사항\s*없음|보완\s*사항\s*없음)"
)
# [2026-08-02 실측] 수입 **사전 GMP 평가** 보고서는 "지적(보완)사항" 섹션 자체가 없고
# 결론을 `❍ 실사 결과: 적합` 한 줄로만 쓴다. 위 _NO_DEFICIENCY_RE 가 그 어법을 몰라
# 7건이 `unknown`(판정 불능)으로 적재됐다 — 원문이 "적합"이라고 명시했는데 우리가
# "모르겠다"고 기록한 것이다([[부재 어휘]] 함정: 우리의 실패와 문서의 사실은 다른 값이다).
# 결과적으로 카드 본문에서 "지적사항 판정" 줄이 통째로 빠져, 적합 판정을 받은 실사인데
# 그 사실을 말하지 않는 카드가 나갔다.
#
# ★단순 문자열 `적합` 은 쓰지 않는다 — 실측상 "적합"을 포함한 문서 24건 중 **17건이
#   실제 지적사항을 갖고 있다**(부적합·적합성·적합하지 등 다른 용례). 반드시 `실사 결과`
#   앵커에 붙은 형태만 본다. 앵커 형태는 정확히 7건만 잡고 지적사항 보유 문서와 겹침 0.
# ★`(?<![부불])` — "실사 결과: 부적합" 을 통과시키지 않는다(이중 안전장치).
#
# ★[앵커 확장 2026-08-12] `실사 결과` 형태는 실제로는 **소수 어법**이었다. 2026-08-02 에
# 이 앵커를 만들 때의 모집단이 7건뿐이라 그게 전부인 줄 알았는데, 전수 실측(08-12)에서
# findings 0건 + assessment≠none 인 사전평가 87건 중 `실사 결과: 적합` 은 **7건뿐**이고
# **`평가 결과: 적합` 이 42건**이었다. 나머지는 여전히 `unknown` — 원문이 "적합"이라고
# 명시했는데 우리가 "모르겠다"로 적어 둔 상태가 3개월째 남아 있었다.
#
# ★`평가 결과` 는 periodic 의 결론 어법(`평가 결과: 지적(보완)사항 있음`)과 **접두어가
#   같다**. 그래서 `적합` 이 **바로 뒤에 붙는 형태만** 본다 — 사이에 '지적(보완)사항' 이
#   끼면 매칭되지 않는다. 전수 실측으로 검증했다: 이 앵커는 **findings 를 가진 문서
#   251건(present 146 + unknown 105) 중 0건**을 잡고, `평가 결과: 부적합` 형태도 0건이다.
#   즉 지적사항 보유 문서와 겹침이 없다(2026-08-02 에 `적합` 단순 문자열을 금지한 이유가
#   바로 이 겹침이었는데, 앵커 형태는 그 함정을 피한다).
# ★앵커 사이의 잡문자 허용 — 실측 43건이 `실사 涫 결과적합` 처럼 **글머리표(❍)가 깨진
#   글리프**로 남아 앵커를 갈랐다. 비한글·비영숫자 3자까지만 건너뛴다(`결과 적합` 만으로
#   느슨하게 잡으면 2026-08-02 에 금지한 '단순 적합' 함정으로 되돌아간다).
#   전수 실측: 이 관대형도 findings 보유 251건 중 **0건**·지적 표기 동반 **0건**이고,
#   회수는 58→96(/128)로 는다. `(?<![부불완])` 의 `완` 은 `보완적합`(=조건부 적합, 지적
#   있음) 차단용이다.
_INSPECTION_PASS_RE = re.compile(
    r"(?:실사|평가)\s*[^가-힣a-zA-Z0-9]{0,3}\s*결과\s*[:：]?\s*(?<![부불완])적합")
# present 는 헤더 근접 '분류 명사'만으로 판정하지 않는다(B3): 표지/목차 보일러플레이트
# '제조소 (일반)현황' 의 '제조' 가 .{0,80} 창에 걸려 정상 보고서가 Tier 3 로 오승격됐다.
# ① 명사 '제조' 는 '제조소' 를 제외한 형태만(제조 공정·제조위생 등 finding 본문),
# ② 명사 매칭 뒤 60자 내 판정 어휘(있음·미흡·부적합·불(적)합·일탈·N건) 동반을 요구.
# 판정 불충분이면 unknown → manual_review_required 경고 경로(과승격보다 안전).
# ★[표기 변형 2026-08-12] `보완` 을 **선택**으로 바꿨다. 종전 패턴은 `\(?보완\)?` 라
# 괄호만 선택이고 `보완` 자체는 필수여서 **"지적사항 분류 : 기타 1건"** 표기를 통째로
# 놓쳤다(실측: 사전 GMP 평가 중 `평가결과 : 보완적합` 계열). 원문이 "지적사항 N건"이라고
# 명시했는데 우리는 `unknown`(판정 불능)으로 적고 있었다 — [[부재 어휘]] 함정 그대로다.
# 안전: `none` 판정이 이 분기보다 **먼저** 실행되므로(무지적 명시 문서는 이미 반환됨)
# 넓혀도 `none` 문서는 구조적으로 영향을 못 받는다. 전수 실측으로 확인했다 —
# 현재 `none` 239건 중 넓힌 패턴에 걸리는 문서 **0건**, 바뀌는 건 `unknown` 뿐이다.
_DEFICIENCY_PRESENT_RE = re.compile(
    r"지적\s*(?:\(?\s*보완\s*\)?)?\s*사항\s*(?:\(Deficiencies\))?"
    r"(?:\s*있음"
    r"|.{0,30}?\d+\s*건"
    r"|.{0,80}(?:품질경영|시설장비|제조(?!소)|시험실|원자재|포장표시|허가관리|위탁|밸리데이션)"
    r".{0,60}?(?:있음|미흡|부적합|불\s*적?\s*합|일탈|\d+\s*건))",
    re.S,
)
# [표 본문 판정 2026-11-25 #9] 결론 줄이 "지적(보완)사항(Deficiencies)" 뒤에 각주(1)~3))가
# 끼는 서식(한국코러스 11-20)은 위 present 정규식의 '있음·N건·분야+판정어' 어느 것에도 안
# 걸려 `unknown` 이 됐다. 그런데 본문에는 지적 표(헤더+데이터 행)가 실재한다. 근거는 구조다:
# ① 표 헤더 `분야 구분 근거 법령 지적(보완)사항 요약`(각주 번호 1)·2)·3) 허용)가 있고
# ② **그 뒤에** `<분야어> <중대|중요|기타>` 데이터 행이 하나라도 있으면 present.
# 각주의 "품질경영, 시설장비, ..." 나열은 분야어 뒤가 쉼표라 안 맞고, 헤더만 있고 행이 없는
# 문서(표 내용이 텍스트층에 없는 경우)는 그대로 unknown 으로 남겨 사람이 본다.
# `none` 판정이 먼저 실행되므로 무지적 명시 문서에는 영향이 없다(승격 전용).
_DEFICIENCY_TABLE_HEADER_RE = re.compile(
    r"분야\s*\d?\)?\s*구분\s*\d?\)?\s*근거\s*법령\s*지적\s*\(?\s*보완\s*\)?\s*사항\s*요약")
_DEFICIENCY_TABLE_ROW_RE = re.compile(
    r"(?:품질경영|시설장비|제조(?!소)|시험실|원자재|포장표시|허가관리|품질)\s*(?:중대|중요|기타)(?![가-힣])")
# 표지·개요(제조소 현황·실사 개요)를 건너뛰고 '평가 결과 지적(보완)사항' 결론
# 섹션부터 잘라내기 위한 앵커(우선순위 순). PDF 본문은
# [표지 → 제조소 현황 → 실태조사 개요 → 실태조사 결과 → 평가 결과 지적(보완)사항(Deficiencies)]
# 순서라, 카드 인용이 표지 보일러플레이트가 아니라 실제 지적/결론을 가리키게 한다.
_DEFICIENCY_EXCERPT_PATTERNS = (
    # 1번 앵커: 실문은 "평가 결과: 지적(보완)사항" 처럼 콜론이 껴서 종전 정규식이 MISS 했다
    # (전문수집 트랙 실측 2026-07-02). `:?` 로 콜론 허용 — 무해·기존 무콜론 형태도 그대로 매칭.
    r"평가\s*결과\s*:?\s*지적\s*\(?\s*보완\s*\)?\s*사항",
    r"지적\s*\(?\s*보완\s*\)?\s*사항\s*\(\s*Deficiencies\s*\)",
    r"지적\s*\(?\s*보완\s*\)?\s*사항",
    # 마지막 앵커: 사전 GMP 평가 보고서는 "지적(보완)사항" 이라는 말 자체가 없고 결론이
    # `실사 결과: 적합` 뿐이다. **맨 뒤**에 둬야 기존 문서의 excerpt 가 바뀌지 않는다
    # (앞 앵커가 먼저 매칭되므로) — 오늘 excerpt 가 "" 인 문서만 값을 얻는다.
    # [앵커 확장 2026-08-12] `평가 결과: 적합` 도 같은 결론 어법이다(실측 42건). 위
    # 1번 앵커(`평가 결과: 지적(보완)사항`)가 먼저 매칭되므로 periodic 문서의 excerpt 는
    # 그대로다 — 순서가 회귀를 구조적으로 막는다.
    r"(?:실사|평가)\s*[^가-힣a-zA-Z0-9]{0,3}\s*결과\s*[:：]?\s*(?<![부불완])적합",
)

# ── [상세보기 결정론 승격 2026-07-02] 지적사항 표 구조 추출 ────────────────────
# nedrug 정기실태조사 PDF 는 지적(보완)사항을 5컬럼 표(분야·구분·근거법령·지적내용·비고)로
# 공개한다(전문수집 트랙 실측). PyMuPDF `find_tables()` 만으로 결정론 추출 — 새 의존성·OCR·LLM
# 전무, 환각 0. 사전 GMP 평가(수입) B형은 판정만 있어 표가 없다 → 유형 분기 후 periodic 만 시도.
_INSPECTION_TYPE_PERIODIC_RE = re.compile(
    r"정기\s*실태\s*조사|정기\s*실사"
    # [2026-08-05 전량 실측] 해외 제조소 현지실사 결과서도 **국내 정기실사와 같은 지적 표**를
    # 싣는다. 표제만 다르다("의약품 해외 제조소 현지실사 결과" / "해외제조소 실태조사(실사)
    # 결과" / "…현지실사(비대면 실사) 결과"). 그런데 이 표제가 두 정규식 어디에도 안 걸려
    # unknown 으로 떨어지고, 표 추출이 **시도조차 안 된 채**(skipped-type) 넘어갔다.
    # 실측: 게시판 626문서 중 398건(64%)이 skipped-type, 그중 지적이 있어야 할 102문서가
    # findings 66건뿐(36문서는 0건). 표본 5문서를 직접 열어 보니 지적 표가 전부 있었고
    # 기존 정규화기로 그대로 1~5행씩 추출됐다 — 파서가 아니라 **유형 게이트**가 원인이다.
    r"|해외\s*제조소\s*현지\s*실사|해외\s*제조소\s*실태\s*조사")
_INSPECTION_TYPE_PRE_MARKET_RE = re.compile(r"사전\s*GMP\s*평가|사전\s*평가\s*실태조사")
# 표 헤더 판별 토큰(모두 포함해야 지적 표로 채택) + 컬럼→필드 매핑 토큰.
_DEFICIENCY_HEADER_TOKENS = ("분야", "근거", "지적")
_DEFICIENCY_COLUMN_TOKENS = {
    "area": ("분야",),
    "severity": ("구분", "중대도"),
    "legal_basis": ("근거",),
    "summary": ("지적", "보완"),
    "followup": ("비고", "후속", "조치"),
}
_DEFICIENCY_FIELDS = ("area", "severity", "legal_basis", "summary", "followup")
# 여러 줄에 걸쳐 합쳐진 칸의 값을 아랫줄에도 적는 열. 채운 칸은 `merged_cells` 에 출처를 남긴다.
_MERGED_FIELDS = ("area", "severity")
_DEFICIENCY_TABLE_MAX_ROWS = 200  # 폭주 방어(정상 최대 수십 행)
# 지적 표로 채택하려면 서로 다른 열이 최소 이만큼 매핑돼야 한다(붕괴 colmap 가드).
_DEFICIENCY_MIN_COLUMNS = 3
# [이어진 표 2026-12-28] 다음 쪽으로 넘어간 표에는 제목 줄이 다시 찍히지 않는 서식이 많다.
# 열 경계가 이만큼 안에서 모두 겹칠 때만 앞 표의 제목 줄을 물려준다(같은 표는 1pt 안쪽).
_CARRIED_EDGE_TOLERANCE_PT = 3.0
# 표로 잡히지 않은 제목 줄을 다시 찾을 때, 글자 위로 이만큼 올려 칸의 윗선까지 담는다.
_HEADER_SEARCH_MARGIN_PT = 30.0
# 막대가 이만큼은 겹쳐야 그 줄에 닿은 것으로 본다(괘선 두께·반올림 오차 제외).
_REDACTION_BAR_TOUCH_PT = 2.0
# 요약 칸의 항목("- …할 것") 판정: 항목 표시, 같은 글줄로 볼 세로 차이, 첫머리로 볼 가로 차이.
_ITEM_DASHES = "-–·∙•"
_SYMBOL_TAIL_RE = re.compile(rf"(?<=\S)(?:\s+[{_ITEM_DASHES}]){{2,}}\s*$")  # 글 없이 되풀이된 항목 표시
_ITEM_LINE_GAP_PT = 5.0
_ITEM_START_TOLERANCE_PT = 4.0
# 좁은 칸에서 낱말 중간에 바뀐 줄을 붙일 때 쓴다(`_is_split_word`·`_join_split_words`).
_WORDS_PATH = Path(__file__).resolve().parent / "mfds_gmp_words.txt"
_PARTICLES = frozenset("을 를 의 에 에서 에게 과 와 은 는 으로 로".split())
_VERB_ENDINGS = frozenset("하여 하고 하는 하지 하도록 할 한 되도록 되지 되는 되어 된 될".split())
_SPACED_BEFORE_VERB = ("을", "를", "도록", "게", "은", "는", "로", "여", "며", "한", "된", "할", "될", "의", "및")
_ONE_LETTER_WORDS = frozenset(
    "본 동 당 타 각 매 총 전 현 구 신 그 이 저 및 등 중 후 시 내 외 간 별 때 수 것 바 더 안 못 잘 또 즉 약 단 꼭 차 회 건 년 월 일".split())
_SAME_LINE_PT = 3.0          # 같은 글줄로 볼 세로 차이
_LINE_END_SPACE_PT = 3.0     # 줄 끝 빈칸은 칸 선에 걸릴 수 있다
_DEFICIENCY_SEVERITIES = frozenset(("중대", "중요", "기타"))
# 적힌 총 건수와 원문에 보이는 지적 줄(공백을 모두 뺀 본문 기준) — `deficiency_row_gap`.
_STATED_TOTAL_RE = re.compile(
    r"사항[분문]류:?((?:(?:중대|중요|기타|\*+)(?:\([A-Za-z]+\))?\d+건[,.]?)+)")
_VISIBLE_ROW_RE = re.compile(r"(?:중대|중요|기타)\[별표")
# 지적 표 추출을 시도하는 첨부 포맷. hwp-ole(구형 바이너리)은 여전히 제외한다.
_DEFICIENCY_TABLE_FORMATS = ("pdf", "hwpx")

# ── [가림막 가드 2026-08-27 · docs/specs/GMP_지적표_추출불가_실측_2026-08-27.md] ──────
# 식약처는 일부 GMP 실사 결과 PDF 에서 **지적(보완)사항 요약·근거법령 칸의 일부를 검은
# 막대로 가려** 배포한다. 그런데 그 막대는 글자를 지운 게 아니라 **살아 있는 텍스트 위에
# 덧그린 벡터 사각형**이라 `page.get_text()` 는 막대 **아래 글자를 그대로 돌려준다**.
# 즉 파서가 원천이 의도적으로 감춘 문장을 읽어 낸다 — 추출이 안 되는 문제가 아니라
# **추출해도 되는 것인가**의 문제다.
#
# 실측(2026-08-27 · CONTROL 194문서/934행): 17문서에 가려진 단어가 있고, 그중 13문서가
# 가려진 단어를 포함한 35행을 낸다. ★그 13문서 중 **발행 브리프 카드에 도달한 것은 0건**
# 이므로 현재 실사고는 아니다. 다만 그 문서가 발행되거나 소급되는 순간 그대로 실현되는
# 잠복 결함이라 지금 막는다.
#
# ★막대 판별(조사 단계에서 검증된 기준 그대로): `fill` 이 어두운(채널 평균 < 0.25)
#   drawing 의 `re`(사각형) 항목 중 **가로 20pt·세로 5pt 이상**. 이 하한이 표 괘선·밑줄을
#   가른다(괘선은 세로 두께가 사실상 0, 밑줄은 낮다). 스펙 §3 이 실측했듯 이 문서들의
#   벡터 도형 수는 페이지당 1,000개대라, 하한 없이 모으면 표 전체가 가려진 것이 된다.
# ★단어가 "가려졌다"의 정의: 단어 rect 면적의 **절반 넘게** 한 막대와 겹칠 때.
#
# ★★★행을 통째로 버린다 — 가려진 칸만 비우지 않는다.
#   지적 한 행은 「분야·근거법령·지적사항」이 묶여 하나의 규제 진술이 된다. 가려진 칸만
#   비우면 **남은 칸이 온전한 진술처럼 읽히는** 행이 카드에 실린다: 근거법령이 가려진
#   행은 "근거 없이 지적받았다"로, 지적내용이 가려진 행은 "근거법령만 있고 지적은 없다"로
#   읽힌다. 규정에 대한 거짓 진술이 되므로 **없는 것보다 나쁘다**(위 스펙 §5 가 줄 파싱
#   산출물을 기각한 것과 같은 기준). 행을 버리면 기존 강등 경로(요약카드 유지)로 조용히
#   떨어지고, 이 트랙의 전제인 "생성 0 → 환각 0" 이 유지된다.
_REDACTION_BAR_MIN_WIDTH_PT = 20.0
_REDACTION_BAR_MIN_HEIGHT_PT = 5.0
_REDACTION_BAR_MAX_FILL_LEVEL = 0.25
_REDACTION_WORD_COVER_RATIO = 0.5

# 같은 가림을 **텍스트층에서** 하는 문서도 있다 — 지운 자리에 `0000…` 런이 들어간다
# (스펙 §4: TARGET 71건 중 10건이 이 형태). 그런 행은 `0000 0000 0000` 같은 쓰레기로
# 나오므로 같은 가드에서 함께 버린다. 이쪽은 좌표가 필요 없어 **PDF·HWPX 두 경로 공통**
# 으로 `_normalize_deficiency_table` 에 둔다.
# 판정: 공백을 걷어낸 칸이 통째로 0 넷 이상이거나(`0000`, `0000 0000 0000`), 0 이 여덟 개
# 이상 연달아 박혀 있을 때. 후자는 문장 안에 박힌 마스크를 잡되 `제0000호` 같은 정상
# 표기(0 넷)는 살린다 — 실제 법령 인용에 0 이 여덟 개 연달아 오는 표기는 없다.
_ZERO_MASK_WHOLE_RE = re.compile(r"^0{4,}$")
_ZERO_MASK_RUN_RE = re.compile(r"0{8,}")

# 의료용 고압가스 제조소는 GMP 공개 대상이지만, 경구 고형제 QA 다이제스트에서는
# 반복 노이즈가 컸다. 명시적 가스 업체/제품 단서만 Intake에서 제외한다.
# 한국어 단서는 substring, 영문 브랜드는 단어 경계(\b) 매칭 — "linde"가
# "Lindenberg Pharma" 같은 무관 업체명에 오탐하는 것을 방지.
# 단독 "수소"/"밀성산업"/"대성산업"은 제거: 전체 상호("한국수소" 등)·"가스" 토큰경계로 충분하며
# 부분 일치 시 무관 제약사 오탐 위험이 더 크다.
_MEDICAL_GAS_COMPANY_TERMS = [
    "에어퍼스트",
    "한국수소",
    "린데코리아",
    "에어프로덕츠",
    "프렉스에어",
]
_MEDICAL_GAS_COMPANY_WORD_RE = re.compile(
    r"\b(?:linde|praxair|air\s+first|air\s+products|air\s+liquide)\b"
)
# 한글 "가스"는 영문 브랜드(\b)와 동일하게 토큰경계로 매칭한다. 바 "가스" 부분문자열은
# "메가스터디제약"(메[가스]터디)·"한국가스공사 자회사 제약"(가스[공사]) 같은 무관 제약사를
# 과배제했다. "가스" 뒤에 한글이 이어지지 않을 때만(="○○산업가스" 류 접미사·단독 토큰)
# 가스 제조사로 본다 — "밀성산업가스"·"대성산업가스"는 잡고, 어중 "가스"는 흘려보낸다.
_MEDICAL_GAS_KO_COMPANY_RE = re.compile(r"가스(?![가-힣])")
_MEDICAL_GAS_CONTEXT_TERMS = [
    "의료용 고압가스", "의료용가스", "의료용 가스",
    "고압가스", "액화산소", "액화질소",
    "산소가스", "질소가스", "아산화질소", "혼합가스",
]


@dataclass
class _Cell:
    text: str = ""
    doc_id: str = ""


@dataclass
class _AttachmentParse:
    status: str
    file_format: str = ""
    text: str = ""
    deficiency: str = "unknown"
    deficiency_excerpt: str = ""   # 표지 너머 '지적(보완)사항' 결론 섹션(카드 인용용)
    bytes_downloaded: int = 0
    # [얇은 텍스트층 관측 2026-08-12] PDF 페이지 수. `pdf-ok` 가 "본문을 다 읽었다"를
    # 뜻하지 않으므로(표지만 읽힌 스캔본도 pdf-ok) 문서당 텍스트 밀도를 사후에 잴 수
    # 있도록 남긴다. 판정에는 아직 쓰지 않는다 — 실측 분포가 쌓이면 임계를 세운다.
    pages: int = 0
    error: str = ""
    # [상세보기 결정론 승격 2026-07-02] periodic PDF 지적 표 구조 추출 결과 + 관측 상태.
    deficiencies: list[dict[str, str]] = field(default_factory=list)
    covered_words: int = 0   # 검은 막대에 덮인 단어 수(PDF). 0보다 크면 요약을 보류한다
    withheld_rows: int = 0       # 가려져 싣지 않은 지적 줄 수(막대가 닿은 줄 + `0000` 줄)
    unlocated_tables: int = 0    # 막대가 닿았는데 어느 줄인지 못 가려 통째로 뺀 지적 표 수
    deficiency_table_status: str = ""  # extracted|empty|unreadable|gate-degraded|parse-fail|skipped-type


class _InspectionTableParser(HTMLParser):
    """Parse the GMP inspection result board table.

    Expected columns:
      No | 사전/사후 | 완제/원료 | 국가 | 제조소명 | 소재지 |
      실사시작일 | 실사종료일 | 실사결과(download) | 등록일
    """

    def __init__(self) -> None:
        super().__init__()
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._cell_depth = 0
        self._cell_parts: list[str] = []
        self._cell_doc_id = ""
        self._row: list[_Cell] = []
        self.rows: list[list[_Cell]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_dict = dict(attrs)
        if tag == "table":
            self._in_table = True
        if not self._in_table:
            return
        if tag == "tr":
            self._in_row = True
            self._row = []
        if tag in ("td", "th") and self._in_row:
            if self._in_cell:
                self._cell_depth += 1
            else:
                self._in_cell = True
                self._cell_depth = 1
                self._cell_parts = []
                self._cell_doc_id = ""
        if self._in_cell:
            for value in attr_dict.values():
                if not value:
                    continue
                match = re.search(r"downFile\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", value)
                if match:
                    self._cell_doc_id = match.group(1).strip()

    def handle_endtag(self, tag: str) -> None:
        if not self._in_table:
            return
        if tag in ("td", "th") and self._in_cell:
            self._cell_depth -= 1
            if self._cell_depth <= 0:
                text = " ".join(part.strip() for part in self._cell_parts if part.strip()).strip()
                self._row.append(_Cell(text=text, doc_id=self._cell_doc_id))
                self._in_cell = False
        if tag == "tr" and self._in_row:
            self._in_row = False
            if self._row:
                self.rows.append(self._row)
        if tag == "table":
            self._in_table = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            stripped = data.strip()
            if stripped:
                self._cell_parts.append(stripped)


def _parse_date(raw: str) -> str:
    raw = (raw or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            return ""
    return ""


def _download_url(doc_id: str) -> str:
    return DOWNLOAD_URL_BASE + urllib.parse.quote(doc_id, safe="")


def _request_url(page_no: int) -> str:
    params = {
        "page": page_no,
        "limit": PAGE_SIZE,
    }
    return LIST_URL + "?" + urllib.parse.urlencode(params)


def _clean_cell_text(raw: str) -> str:
    return re.sub(r"\s+", " ", raw or "").strip()


def _is_medical_gas_gmp_noise(raw: dict[str, str]) -> bool:
    manufacturer = _clean_cell_text(raw.get("manufacturer", "")).lower()
    if manufacturer and (
        any(term in manufacturer for term in _MEDICAL_GAS_COMPANY_TERMS)
        or _MEDICAL_GAS_COMPANY_WORD_RE.search(manufacturer)
        or _MEDICAL_GAS_KO_COMPANY_RE.search(manufacturer)
    ):
        return True

    context = " ".join(
        _clean_cell_text(raw.get(key, ""))
        for key in ("manufacturer", "address", "product_type")
    ).lower()
    return any(term in context for term in _MEDICAL_GAS_CONTEXT_TERMS)


def _normalize_extracted_text(raw: str) -> str:
    text = (raw or "").replace("\x00", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def _detect_attachment_format(data: bytes) -> str:
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        return "zip"
    if data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        return "hwp-ole"
    return "unknown"


def _get_bytes(url: str, *, timeout: int = 30, accept: str = "*/*") -> bytes:
    return http_get_bytes(
        url,
        timeout=timeout,
        retries=HTTP_RETRIES,
        headers={"Accept": accept, "Referer": BOARD_URL},
        label="MFDS GMP inspection",
    )


# [서식 잡음 2026-11-25] 문서 맨 끝의 부서명 머리글이 글자 사이 공백으로 쪼개져("의 료 제 품 안
# 전 과", "한 약 정 책 과") 발췌 끝에 그대로 붙었다. 한 글자짜리 한글 토큰이 4개 이상 이어진
# **꼬리**만 자른다 — 본문 중간은 건드리지 않고, 실제 문장(토큰이 2자 이상)은 걸리지 않는다.
_EXCERPT_TRAILING_SPACED_NOISE_RE = re.compile(r"(?:\s+[가-힣](?=\s|$)){4,}\s*$")


def strip_excerpt_noise(excerpt: str) -> str:
    """발췌 끝에 붙은 글자 사이 공백 부서명 머리글을 제거(없으면 그대로). 순수 함수."""
    return _EXCERPT_TRAILING_SPACED_NOISE_RE.sub("", excerpt or "").strip()


def _extract_deficiency_excerpt(text: str) -> str:
    """표지·개요를 건너뛰고 '평가 결과 지적(보완)사항' 결론 섹션부터 반환(없으면 "").

    카드 W3 인용/요약이 표지(제조소명·실사목적 보일러플레이트)가 아니라 실제
    지적/결론을 가리키게 하기 위한 추출. 마커가 전혀 없으면 "" → 호출부가 전체
    본문으로 폴백한다.
    """
    compact = re.sub(r"\s+", " ", text or "").strip()
    if not compact:
        return ""
    for pat in _DEFICIENCY_EXCERPT_PATTERNS:
        m = re.search(pat, compact)
        if m:
            return strip_excerpt_noise(compact[m.start():].strip())
    return ""


def _assess_deficiency(text: str) -> str:
    compact = re.sub(r"\s+", " ", text or "").strip()
    if not compact:
        return "unknown"
    # none 우선: _NO_DEFICIENCY_RE 는 '지적/보완 사항 없음' 앵커 형태만 매칭하므로
    # (단독 '이상 없음'은 A1 에서 제거됨) 부수적 '없음'이 실제 지적을 가리지 않는다.
    # present 우선이면 결론 '없음' 뒤 '제조소 (일반)현황' 헤더의 '제조' 가
    # _DEFICIENCY_PRESENT_RE 의 .{0,80} 창에 걸려 정상 보고서가 오승격된다(B3).
    if _NO_DEFICIENCY_RE.search(compact):
        return "none"
    if _DEFICIENCY_PRESENT_RE.search(compact):
        return "present"
    # 사전 GMP 평가(수입) 보고서의 결론 어법 — `실사 결과: 적합`. **present 판정 뒤에**
    # 둔다: 지적사항이 실재하는 문서는 위에서 이미 present 로 확정되므로, 이 분기는
    # 오늘 `unknown` 이 나오는 문서만 `none` 으로 바꾼다(회귀가 구조로 불가능하다).
    if _INSPECTION_PASS_RE.search(compact):
        return "none"
    header = _DEFICIENCY_TABLE_HEADER_RE.search(compact)
    if header and _DEFICIENCY_TABLE_ROW_RE.search(compact, header.end()):
        return "present"
    # 종전 fallback("Deficiencies" 존재 + 어디에도 '없음' 없음 → present)은 B3 와
    # 동일한 오승격 경로(헤더만 있는 정상/영문 보고서를 Tier 3 로) — 제거.
    # 판정 근거 불충분은 unknown → manual_review_required 로 사람이 본다.
    return "unknown"


def assess_deficiency_with_rows(text: str, table_row_count: int = 0) -> str:
    """본문 판정 + 표 행 수 — 수집기와 소급 백필이 **같이 부르는 단일 함수**.

    표 행이 1개라도 추출됐으면 지적이 실재하는 것이므로 본문 판정이 unknown 이어도
    present 다(DB 실측: status=extracted 인데 판정 unknown 113건). none 은 건드리지 않는다
    — 본문이 '없음'이라는데 표 행이 있으면 사람이 봐야 하는 모순이라 승격하지 않는다.
    """
    base = _assess_deficiency(text)
    if base == "unknown" and table_row_count > 0:
        return "present"
    return base


def stated_deficiency_total(text: str) -> int | None:
    """결과서가 적은 지적 총 건수("지적(보완)사항 분류 : 중요 1건, 기타 7건" → 8). 없으면 None."""
    match = _STATED_TOTAL_RE.search(re.sub(r"\s+", "", text or ""))
    return sum(map(int, re.findall(r"(\d+)건", match.group(1)))) if match else None


def deficiency_row_gap(payload: dict[str, Any]) -> str:
    """원문에 보이는 지적 줄보다 읽은 줄이 적으면 그 까닭 문장, 아니면 "". PDF 없이 되산출한다.

    원문의 지적 줄은 '중요 [별표 1] …' 처럼 중대도 바로 뒤에 근거가 오는 자리로 센다. 적힌
    총 건수는 한 줄에 여러 지적이 든 결과서가 많아 같아야 하는 값이 아니다 — 총 건수가
    있는데 한 줄도 못 읽었거나, 읽은 줄이 총 건수보다 많을 때만 어긋난 것으로 본다.
    가려져 싣지 않은 줄(`gmp_deficiency_withheld_rows`)은 읽은 것으로 친다. 그 수를 남기기
    전에 저장된 가려진 결과서는 견줄 수 없어 건너뛴다.
    """
    withheld = int(payload.get("gmp_deficiency_withheld_rows") or 0)
    if not payload.get("gmp_deficiency_table_status") or (
            payload.get("attachment_covered_words") and not withheld):
        return ""
    text = str(payload.get("attachment_text") or "")
    rows = len(payload.get("gmp_deficiencies") or [])
    seen = len(_VISIBLE_ROW_RE.findall(re.sub(r"\s+", "", text)))
    stated = stated_deficiency_total(text)
    accounted = rows + withheld
    if accounted < seen or (stated and not accounted) or (stated is not None and rows > stated):
        return (f"원문 지적 줄 {seen} · 적힌 총 건수 {'없음' if stated is None else stated}"
                f" · 읽은 줄 {rows} · 가려져 싣지 않은 줄 {withheld}")
    return ""


def derive_table_status(text: str, table_row_count: int, deficiency: str) -> str:
    """저장된 행의 `gmp_deficiency_table_status` 를 수집 시점 규칙으로 되산출(PDF 불필요).

    `_parse_deficiency_table` 의 0행 분기와 같은 규칙: 사전평가 → skipped-type, 지적 present →
    gate-degraded, unknown → unreadable, 그 밖(none) → empty. 본문이 없으면 "" (판정 불가).
    """
    if table_row_count > 0:
        return "extracted"
    if not (text or "").strip():
        return ""
    if _detect_inspection_type(text) == "pre_market":
        return "skipped-type"
    if deficiency == "present":
        return "gate-degraded"
    if deficiency == "unknown":
        return "unreadable"
    return "empty"


def _deficiency_table_enabled() -> bool:
    """`ENABLE_GMP_DEFICIENCY_TABLE`(기본 off, opt-in) — WL `ENABLE_WL_BODY_FULL` 동형.

    off 면 기존 플로우 완전 무변경(현행 excerpt/assessment 그대로). on 이고 periodic 이고
    표 추출 성공 시만 raw_payload["gmp_deficiencies"] = rows 기록(점진 활성).
    """
    return env_flag("ENABLE_GMP_DEFICIENCY_TABLE")


def _detect_inspection_type(text: str) -> str:
    """제목 문자열로 문서 유형 분기: periodic(국내 정기실태조사)·pre_market(수입 사전평가)·unknown.

    ★반환값의 **역할이 바뀌었다**(2026-08-12): 종전엔 "periodic 만 표 추출"이라 이 함수가
    사실상 허용목록이었고, 표제가 낯설면 `unknown` → 추출 미시도였다. 지금은 `pre_market`
    만 차단하고 나머지는 전부 시도한다(호출부 주석 참조). 즉 `periodic` 과 `unknown` 은
    동작이 같고, 구분은 **관측용**으로만 남는다 — 새 표제가 늘고 있는지 볼 수 있게.
    결정론·LLM 없음.
    """
    compact = re.sub(r"\s+", " ", text or "")
    if not compact:
        return "unknown"
    # pre_market 을 먼저 본다: 사전평가 문서에도 "정기실태조사" 문구가 참조로 섞일 수 있어
    # 사전평가 표지가 우선 판별되도록(오분류 시 표 미추출=안전 쪽).
    if _INSPECTION_TYPE_PRE_MARKET_RE.search(compact):
        return "pre_market"
    if _INSPECTION_TYPE_PERIODIC_RE.search(compact):
        return "periodic"
    return "unknown"


def _clean_deficiency_cell(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("\n", " ")).strip()


def _is_zero_masked(value: str) -> bool:
    """텍스트층 가림(`0000…`)이 낀 칸이면 True. 순수 함수 — PDF·HWPX 공통 판정."""
    compact = re.sub(r"\s+", "", value or "")
    if not compact:
        return False
    return bool(_ZERO_MASK_WHOLE_RE.match(compact) or _ZERO_MASK_RUN_RE.search(compact))


def _rect_mostly_inside(outer: Any, inner: Any) -> bool:
    """`inner` 면적의 절반 넘게 `outer` 와 겹치면 True(빈/역전 rect 는 False)."""
    try:
        area = abs(inner)
        if area <= 0:
            return False
        overlap = outer & inner
        return (not overlap.is_empty) and abs(overlap) > _REDACTION_WORD_COVER_RATIO * area
    except Exception:      # noqa: BLE001 — rect 연산 붕괴는 "판정 불능"이지 "안 가려짐"이 아니다
        return True


def _is_axis_aligned_box(items: Any) -> bool:
    """가로·세로 직선 3~4개로만 된 채움 도형 = 사각형. 사선·곡선이 끼면 False. 순수 함수."""
    if len(items) not in (3, 4) or any(not i or i[0] != "l" for i in items):
        return False
    return all(abs(i[1].x - i[2].x) < 0.5 or abs(i[1].y - i[2].y) < 0.5 for i in items)


def _pdf_redaction_bars(page: Any) -> list[Any]:
    """페이지 위에 덧그려진 가림막(어두운 벡터 사각형) rect 목록. 없으면 [].

    drawing 을 못 읽으면 [] — 그 경우 이 페이지에는 가드가 걸리지 않는다. 가림막이 있는
    문서에서 `get_drawings()` 가 통째로 실패하는 일은 실측되지 않았고, 여기서 fail-closed
    로 가면 **가림막이 없는 194문서 전부**가 영향을 받아 산출이 흔들린다(가드의 대전제가
    "안 가려진 문서는 바이트 불변"이다). 판정 불능의 fail-closed 는 좌표를 실제로 다루는
    `_pdf_redacted_row_indices` 쪽에서 진다.
    """
    try:
        drawings = page.get_drawings()
    except Exception:      # noqa: BLE001
        return []
    bars: list[Any] = []
    for drawing in drawings or ():
        if not isinstance(drawing, dict):      # 예상 밖 모양이면 조용히 건너뛴다 —
            continue                           # 여기서 터지면 멀쩡한 표까지 parse-fail 된다
        fill = drawing.get("fill")
        # ★`if not fill` 로 쓰면 안 된다 — 회색조 단일 채널 검정 `0.0` 은 falsy 라
        #   **진짜 검은 막대를 놓친다**(가드가 조용히 무력화되는 형태).
        if fill is None:                       # 테두리만 있는 도형 = 가림막이 아니다
            continue
        if isinstance(fill, (int, float)):
            channels = [float(fill)]
        else:
            try:
                channels = [float(c) for c in fill]
            except (TypeError, ValueError):
                continue
        if not channels:
            continue
        if sum(channels) / len(channels) >= _REDACTION_BAR_MAX_FILL_LEVEL:
            continue
        items = drawing.get("items") or ()
        rects = [item[1] for item in items if item and item[0] == "re"]
        if not rects and _is_axis_aligned_box(items):
            rects = [drawing.get("rect")]      # 직선 네 개로 그린 막대(2026-12-25 실측)
        for rect in rects:
            try:
                wide_enough = rect.width >= _REDACTION_BAR_MIN_WIDTH_PT
                tall_enough = rect.height >= _REDACTION_BAR_MIN_HEIGHT_PT
            except AttributeError:
                continue
            if wide_enough and tall_enough:
                bars.append(rect)
    return bars


def _pdf_covered_word_rects(page: Any, bars: list[Any]) -> list[Any]:
    """가림막에 절반 넘게 덮인 단어들의 rect 목록. 막대가 없으면 [](추출 비용 0)."""
    if not bars:
        return []
    try:
        import fitz  # type: ignore[import-not-found]
        words = page.get_text("words")
    except Exception:      # noqa: BLE001
        return []
    covered: list[Any] = []
    for word in words or ():
        if len(word) < 4:
            continue
        rect = fitz.Rect(word[0], word[1], word[2], word[3])
        # 막대 **하나** 기준으로 잰다 — 여러 막대의 겹침을 더하면 인접 막대가 같은 단어를
        # 스칠 때 실제보다 크게 덮인 것으로 계산된다(경계 단어 오탐).
        if any(_rect_mostly_inside(bar, rect) for bar in bars):
            covered.append(rect)
    return covered


def _is_row_piece(table_row: Any, key_edges: tuple[float, ...] = ()) -> bool:
    """막대 테두리가 칸을 쪼개 생긴 조각 줄인가 — 칸 절반 이상이 None.

    쪽 여백 때문에 빈 열이 더 잡힌 표는 멀쩡한 줄도 절반이 None 이다. `key_edges`(분야·구분·
    근거 열의 왼쪽 x)에 제 칸이 하나라도 있으면 조각이 아니다. 모르면 조각으로 본다.
    """
    cells = list(getattr(table_row, "cells", None) or ())
    if not cells or sum(not c for c in cells) * 2 < len(cells):
        return False
    return not any(abs(float(cell[0]) - x) <= _CARRIED_EDGE_TOLERANCE_PT
                   for cell in cells if cell for x in key_edges)


def _key_column_edges(
    colmap: dict[str, int | None], edges: tuple[float, ...], column_count: int,
) -> tuple[float, ...]:
    """분야·구분·근거 열의 왼쪽 x 좌표. 열과 경계의 수가 안 맞으면 ()."""
    if len(edges) != column_count + 1:
        return ()
    return tuple(edges[colmap[name]] for name in ("area", "severity", "legal_basis")
                 if colmap.get(name) is not None)


def _bar_touches(bar: Any, box: Any) -> bool:
    """막대가 칸(표)에 실제로 걸쳤는가. 괘선에 살짝 닿은 정도는 세지 않는다."""
    overlap = bar & box
    return (not overlap.is_empty and overlap.width >= _REDACTION_BAR_TOUCH_PT
            and overlap.height >= _REDACTION_BAR_TOUCH_PT)


def _pdf_redacted_row_indices(
    table: Any, row_count: int, covered: list[Any], bars: list[Any] | None = None,
) -> frozenset[int]:
    """가려진 표 행 인덱스 집합. 행을 특정 못 하면 **표 전체**를 반환."""
    return _pdf_redacted_rows(table, row_count, covered, bars or [])[0]


def _pdf_redacted_rows(
    table: Any, row_count: int, covered: list[Any], bars: list[Any],
    key_edges: tuple[float, ...] = (),
) -> tuple[frozenset[int], bool]:
    """(가려진 표 행 인덱스 집합, 어느 행인지 가렸는가). 못 가리면 (표 전체, False).

    막대 아래 글자가 이미 지워진 결과서도 있다. 덮인 단어가 없어도 막대가 닿은 줄은 앞뒤가
    끊긴 문장이라 싣지 않는다.

    ★fail-closed 다. 가림막이 있는 페이지에서 좌표를 행에 대응시키지 못하면 그건
    "안 가려졌다"가 아니라 "모른다"이고, 모르는 채로 내보내면 가드가 없는 것과 같다.
    가림막이 **없는** 페이지는 `covered` 가 비어 있어 여기 오기 전에 빠진다.
    """
    if not covered and not bars:
        return frozenset(), True
    everything = frozenset(range(row_count))
    try:
        import fitz  # type: ignore[import-not-found]
        table_rows = list(table.rows)
        table_rect = fitz.Rect(table.bbox)
    except Exception:      # noqa: BLE001 — 기하 정보 없음 = 판정 불능
        return everything, False
    bars = [bar for bar in bars if _bar_touches(bar, table_rect)]
    if not covered and not bars:
        return frozenset(), True
    if len(table_rows) != row_count:           # extract() 와 행 수가 어긋나면 대응 불가
        return everything, False
    hit: set[int] = set()
    placed: set[int] = set()
    attributed: set[int] = set()
    for row_index, table_row in enumerate(table_rows):
        for cell in getattr(table_row, "cells", None) or ():
            if not cell:
                continue
            cell_rect = fitz.Rect(cell)
            for word_index, word_rect in enumerate(covered):
                if _rect_mostly_inside(cell_rect, word_rect):
                    hit.add(row_index)
                    attributed.add(word_index)
            for bar_index, bar in enumerate(bars):
                if _bar_touches(bar, cell_rect):
                    hit.add(row_index)
                    placed.add(bar_index)
    # 완결성 검사 — 표 안에 있는데 **어느 칸에도** 안 붙은 가려진 단어가 남으면(병합 셀·
    # 좌표 누락) 어느 행이 오염됐는지 말할 수 없다 → 표 전체를 버린다.
    for word_index, word_rect in enumerate(covered):
        if word_index not in attributed and _rect_mostly_inside(table_rect, word_rect):
            return everything, False
    if len(placed) < len(bars):
        return everything, False
    # 막대 테두리가 칸을 쪼개면 한 지적이 여러 줄로 읽힌다(둘째 줄부터 칸 절반 이상이 None).
    # 조각 하나라도 가려졌으면 그 지적의 조각을 모두 버린다.
    group: list[int] = []
    for row_index, table_row in enumerate([*table_rows, None]):
        if table_row is not None and _is_row_piece(table_row, key_edges):
            group.append(row_index)
            continue
        if hit.intersection(group):
            hit.update(group)
        group = [row_index]
    return frozenset(hit), True


def _match_deficiency_header(rows: list[list[str | None]]) -> tuple[int | None, dict[str, int | None]]:
    """지적 표 헤더행 인덱스 + 컬럼→필드 인덱스 매핑 반환(없으면 (None, {})).

    헤더에 분야·근거·지적 을 모두 포함하는 행만 지적 표로 채택(다른 표=제조소 현황 등 배제).
    컬럼 매핑은 위치가 아니라 헤더 토큰으로 — '근거 법령' vs '근거법령' 같은 표기차에 견고.
    """
    for i, row in enumerate(rows):
        cells = [_clean_deficiency_cell(c) for c in row]
        joined = " ".join(cells)
        if all(tok in joined for tok in _DEFICIENCY_HEADER_TOKENS):
            colmap: dict[str, int | None] = {}
            for field_name, tokens in _DEFICIENCY_COLUMN_TOKENS.items():
                idx = None
                for ci, cell in enumerate(cells):
                    compact = cell.replace(" ", "")
                    if any(tok in compact for tok in tokens):
                        idx = ci
                        break
                colmap[field_name] = idx
            # ★[붕괴 colmap 가드 2026-08-27] 헤더 토큰 3개가 **한 셀 안에** 다 들어 있으면
            # (병합 셀 하나에 페이지 전체 텍스트가 담긴 경우) 모든 필드가 같은 열을 가리킨다.
            # 그 표를 채택하면 데이터행 한 칸이 다섯 필드에 그대로 복제돼 `분야=근거법령=
            # 지적내용='한약정책과'` 같은 **가짜 행**이 나온다(HWPX 실측: 문서당 1행씩 6건).
            # 진짜 지적 표는 열이 갈린다(area=0·severity=1·legal_basis=2·summary=3).
            # ★PDF 경로에도 함께 적용된다 — 채택 전 회귀 코퍼스 194문서/934행 전건에 대해
            # 산출 지문이 **바이트 불변**임을 실측했다(불일치 0건).
            if len({v for v in colmap.values() if v is not None}) < _DEFICIENCY_MIN_COLUMNS:
                continue
            return i, colmap
    return None, {}


def _normalize_deficiency_table(
    rows: list[list[str | None]],
    *,
    redacted_rows: frozenset[int] = frozenset(),
    hidden_items: dict[int, int] | None = None,
    merged_cells: dict[int, dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """`Table.extract()` 표(행=셀 리스트)를 지적사항 dict 목록으로 정규화(순수·결정론).

    헤더행·주석행(구조 컬럼 전무)·빈행·반복 헤더 제외. 각 행은 근거법령 또는 지적내용이
    비어있지 않아야 유효(품질 게이트). LLM·fetch 없음.

    `redacted_rows` = 가림막에 덮인 **원본 표 행 인덱스**(PDF 경로만 채운다 — 좌표가 있는
    쪽이 계산한다). 인덱스는 `rows` 기준이므로 이 함수는 헤더 뒤를 슬라이스하지 않고
    전체를 훑으며 건너뛴다 — 슬라이스하면 인덱스가 헤더 위치만큼 밀린다.
    HWPX 경로는 좌표가 없어 항상 비어 있지만, 텍스트층 `0000…` 가림은 아래에서 두 경로가
    함께 걸러 낸다. 두 가드 모두 **행을 통째로 버린다**(근거는 상단 상수 블록 주석).

    `hidden_items` = 일부 항목만 통째로 가려진 행의 가려진 항목 수. 그 행에만 같은 이름의
    키로 남긴다. `merged_cells` = 합쳐진 칸에서 값을 옮겨 온 열과 출처(`_fill_merged_cells`).
    """
    if not rows:
        return []
    header_idx, colmap = _match_deficiency_header(rows)
    if header_idx is None:
        return []
    out: list[dict[str, str]] = []
    for row_index, row in enumerate(rows):
        if row_index <= header_idx or row_index in redacted_rows:
            continue
        rec: dict[str, str] = {}
        for field_name in _DEFICIENCY_FIELDS:
            ci = colmap.get(field_name)
            rec[field_name] = (_clean_deficiency_cell(row[ci])
                               if ci is not None and ci < len(row) else "")
        # 품질 게이트: 근거법령 또는 지적내용 둘 다 비면 주석/빈/구분줄 → 제외.
        if not (rec["legal_basis"] or rec["summary"]):
            continue
        # 페이지 걸친 반복 헤더행 방어.
        if rec["area"] == "분야" or rec["legal_basis"].replace(" ", "") == "근거법령":
            continue
        # [가림막 가드] 텍스트층 `0000…` 마스크가 **어느 칸에든** 끼면 버린다. 한 칸만
        # 마스크여도 그 행은 원천이 일부를 감춘 행이고, 남은 칸만 실으면 온전한 진술로
        # 읽힌다. 정상 칸이 통째로 0 넷 이상인 경우는 없으므로 오탐 여지가 없다.
        if any(_is_zero_masked(rec[field_name]) for field_name in _DEFICIENCY_FIELDS):
            continue
        if hidden_items and row_index in hidden_items:
            rec["hidden_items"] = hidden_items[row_index]
        if merged_cells and row_index in merged_cells:
            rec["merged_cells"] = merged_cells[row_index]
        out.append(rec)
        if len(out) >= _DEFICIENCY_TABLE_MAX_ROWS:
            break
    return out


def _hidden_item_count(
    page: Any, row_rect: Any, cell_rect: Any, bars: list[Any], covered: list[Any],
) -> tuple[int, bool]:
    """(통째로 가려진 항목 수, 마지막이 가려졌는가). 남은 항목이 온전하지 않으면 (0, False).

    요약 칸에 "- …할 것" 항목이 여럿이고 그중 몇 개만 통째로 가려진 줄은 남은 항목이
    온전한 지적이다. 다음을 모두 지킬 때만 그렇게 본다: 막대가 항목 첫머리에서 시작하고,
    막대와 같은 줄에 보이는 글이 없고, 막대 다음 글이 새 항목으로 시작하고, 막대 아래
    글자가 지워졌다. 막대는 모두 요약 칸 안에 있어야 한다.
    """
    slack = _REDACTION_BAR_TOUCH_PT
    if any(not (word & row_rect).is_empty for word in covered):
        return 0, False
    bars = [bar for bar in bars if _bar_touches(bar, row_rect)]
    if not bars or any(
            bar.x0 < cell_rect.x0 - slack or bar.x1 > cell_rect.x1 + slack
            or bar.y0 < cell_rect.y0 - slack or bar.y1 > cell_rect.y1 + slack for bar in bars):
        return 0, False
    marks = [((bar.y0 + bar.y1) / 2, bar.x0, "") for bar in bars]
    for x0, y0, x1, y1, text, *_rest in page.get_text("words"):
        if (cell_rect.x0 <= (x0 + x1) / 2 <= cell_rect.x1
                and cell_rect.y0 <= (y0 + y1) / 2 <= cell_rect.y1):
            marks.append(((y0 + y1) / 2, x0, text))
    lines: list[list[tuple[float, float, str]]] = []
    for mark in sorted(marks):
        if lines and mark[0] - lines[-1][-1][0] <= _ITEM_LINE_GAP_PT:
            lines[-1].append(mark)
        else:
            lines.append([mark])
    firsts = [min(line, key=lambda mark: mark[1]) for line in lines]
    dashes = [x for _y, x, text in firsts if text[:1] in _ITEM_DASHES and text]
    if not dashes:
        return 0, False
    starts = [x <= min(dashes) + _ITEM_START_TOLERANCE_PT for _y, x, _text in firsts]
    hidden = [any(not text for _y, _x, text in line) for line in lines]
    shown = [bool("".join(text for _y, _x, text in line).strip(_ITEM_DASHES)) for line in lines]
    if any(h and s for h, s in zip(hidden, shown)) or not any(shown) or not starts[0]:
        return 0, False
    if any(hidden[i] != hidden[i - 1] and not starts[i] for i in range(1, len(lines))):
        return 0, False
    return sum(h and s for h, s in zip(hidden, starts)), hidden[-1]


def _pdf_page_tables(page: Any) -> list[Any]:
    """쪽의 표를 위에서 아래 순서로. 제목 줄이 글로는 있는데 표로 안 잡히면 그 아래만 다시 찾는다.

    첫 쪽 여백의 로고가 짧은 세로선 수백 개라, 쪽 전체에서 찾으면 표의 세로선이 그쪽에
    끌려가 지적 표가 통째로 사라진다. 다시 찾은 결과는 지적 표 제목 줄이 있을 때만 쓴다.
    """
    tables = list(page.find_tables().tables)
    if any(_match_deficiency_header(t.extract())[0] is not None for t in tables):
        return tables
    lines: dict[int, list[Any]] = {}
    for word in page.get_text("words") or ():
        lines.setdefault(round((word[1] + word[3]) / 8), []).append(word)
    for key in sorted(lines):
        near = lines[key] + lines.get(key + 1, [])
        text = "".join(str(w[4]) for w in sorted(near, key=lambda w: w[0]))
        if not all(token in text for token in ("분야", "구분", "근거")):
            continue
        import fitz  # type: ignore[import-not-found]
        top = min(w[1] for w in near) - _HEADER_SEARCH_MARGIN_PT
        found = list(page.find_tables(
            clip=fitz.Rect(page.rect.x0, top, page.rect.x1, page.rect.y1)).tables)
        if any(_match_deficiency_header(t.extract())[0] is not None for t in found):
            return [t for t in tables if t.bbox[3] <= top] + found
    return tables


@dataclass
class _CarriedTable:
    """다음 쪽 표가 물려받을 앞 표의 모양. `last_kept` = 마지막 줄이 산출에 남았는가."""
    header: list[str | None]
    colmap: dict[str, int | None]
    edges: tuple[float, ...]
    page: int
    last_kept: bool = False
    last_ends_hidden: bool = False   # 마지막 줄이 가려진 항목으로 끝났는가
    last_open: bool = False          # 마지막 글줄이 낱말 중간에서 끝났을 수 있는가
    last_area: str = ""              # 마지막 줄의 분야 — 다음 쪽 첫 줄의 빈 분야 칸이 물려받는다


def _table_column_edges(table: Any) -> tuple[float, ...]:
    """표의 세로 경계 x 좌표(왼쪽→오른쪽). 칸이 가장 많은 줄에서 잰다. 못 재면 ()."""
    best: list[Any] = []
    try:
        for row in table.rows:
            cells = [c for c in row.cells if c]
            if len(cells) > len(best):
                best = cells
        return tuple(float(c[0]) for c in best) + (float(best[-1][2]),) if best else ()
    except Exception:      # noqa: BLE001 — 좌표를 모르면 물려주지 않는다
        return ()


@functools.lru_cache(maxsize=1)
def _known_words() -> frozenset[str]:
    """실사 문서 둘 이상에서 **줄 중간에** 온전히 나온 낱말. 파일이 없으면 빈 집합(아무것도 붙이지 않는다)."""
    try:
        return frozenset(_WORDS_PATH.read_text(encoding="utf-8").split())
    except OSError:
        return frozenset()


def _is_split_word(left: str, right: str) -> bool:
    """꽉 찬 줄이 빈칸 글자 없이 끝났을 때, 두 글줄 사이가 낱말 중간인가. 애매하면 False.

    한글 문서는 띄어쓰기 자리에서 줄이 바뀌면 줄 끝에 빈칸 글자를 남기지만, 그 빈칸이 칸
    밖으로 밀리면 남지 않는다. 그래서 빈칸이 없다는 것만으로는 붙이지 않고 낱말을 본다.
    """
    words = _known_words()
    before, after = re.search(r"[가-힣]+$", left), re.match(r"[가-힣]+", right)
    if not (words and before and after):
        return False
    head, tail = before.group(), after.group()
    if tail in _PARTICLES:
        return True
    if tail in _VERB_ENDINGS or tail == "이":
        # "관리를|할", "않도록|할", "평가가|되지", "관련한|이 장비" 는 띄어 쓰는 자리다.
        return not (head.endswith(_SPACED_BEFORE_VERB) or head[:-1] in words and head[-1] in "이가"
                    or tail == "이" and head not in words)
    known = (head in words) + (tail in words)
    if head + tail in words:
        return known < 2
    return known == 0 and min(len(head), len(tail)) == 1 and not {head, tail} & _ONE_LETTER_WORDS


def _merged_value(text: str | None) -> str:
    """합쳐진 칸에서 옮겨 적어도 되는 값. 기호('-*'·'**')나 가려진 값은 옮기지 않는다."""
    value = _clean_deficiency_cell(text)
    return value if re.search(r"[가-힣]", value) and not _is_zero_masked(value) else ""


def _fill_merged_cells(
    table: Any, rows: list[list[str | None]], colmap: dict[str, int | None],
    edges: tuple[float, ...], first: int, marks: list[Any], above_area: str = "", start: int = 0,
) -> dict[int, dict[str, str]]:
    """합쳐진 분야·중대도 칸의 값을 그 칸이 걸친 아랫줄에 적는다(`rows` 를 고친다).

    {줄: {열: 출처}} 를 돌려준다. 출처 `merged` = 같은 쪽에서 칸이 실제로 이 줄까지 걸쳐 있다.
    `prev_page` = 쪽의 첫 줄이고 분야만 비었다 — 앞 쪽 마지막 줄의 분야(`above_area`)를 잇는다.
    제 칸이 따로 있는데 빈 줄은 원문이 빈칸이므로 그대로 둔다. 중대도는 쪽을 넘겨 잇지 않는다.
    `marks` = 막대와 가려진 단어의 자리. 거기에 닿은 칸의 값은 옮기지 않는다. `start` 앞의 줄은
    앞 쪽 지적의 뒷부분이라 채우지 않는다.
    """
    filled: dict[int, dict[str, str]] = {}
    if len(rows) != len(table.rows):
        return filled
    import fitz  # type: ignore[import-not-found]
    before = [list(row) for row in rows]
    def blank(index: int, column: int | None) -> bool:
        return column is None or not _clean_deficiency_cell(before[index][column])
    for name in _MERGED_FIELDS:
        column = colmap.get(name)
        if column is None or column + 1 >= len(edges):
            continue
        middle = (edges[column] + edges[column + 1]) / 2
        for index in range(max(first, start), len(rows)):
            if not blank(index, column):
                continue
            y = (table.rows[index].bbox[1] + table.rows[index].bbox[3]) / 2
            source, cell = next(
                ((i, c) for i in range(index, first - 1, -1) for c in table.rows[i].cells
                 if c and c[0] <= middle <= c[2] and c[1] <= y <= c[3]), (None, None))
            if source is None or any(_bar_touches(mark, fitz.Rect(cell)) for mark in marks):
                continue
            value, origin = _merged_value(before[source][column]), "merged"
            if (not value and name == "area" and source == first and blank(first, column)
                    and (index > first or not blank(first, colmap.get("severity")))):
                value, origin = above_area, "prev_page"
            if value:
                rows[index][column] = value
                filled.setdefault(index, {})[name] = origin
    return filled


def _join_split_words(
    page: Any, table: Any, rows: list[list[str | None]], column: int | None,
    edges: tuple[float, ...],
) -> bool:
    """요약 칸에서 낱말 중간에 바뀐 줄을 붙인다(`rows` 를 고친다). 마지막 글줄이 낱말 중간일 수 있으면 True.

    글자는 바꾸지 않고 줄바꿈만 없앤다. 줄을 원문 좌표와 못 맞추면 그대로 둔다(빈칸이 된다).
    """
    if column is None or len(rows) != len(table.rows):
        return False
    import fitz  # type: ignore[import-not-found]
    chars = [
        ((c["bbox"][1] + c["bbox"][3]) / 2, c["bbox"][0], c["bbox"][2], c["c"])
        for block in page.get_text("rawdict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]
        for line in block.get("lines", ()) for span in line["spans"] for c in span["chars"]]
    last_open = False
    for row, place in zip(rows, table.rows):
        last_open = False
        cell = place.cells[column] if len(row) == len(place.cells) and column < len(place.cells) else None
        if cell is None and column + 1 < len(edges):
            cell = (edges[column], place.bbox[1], edges[column + 1], place.bbox[3])
        text = row[column] if column < len(row) else None
        if not (cell and text):
            continue
        lines: list[list[tuple[float, float, float, str]]] = []
        for char in sorted(c for c in chars if cell[1] <= c[0] < cell[3]
                           and cell[0] <= c[1] < cell[2] + _LINE_END_SPACE_PT):
            if lines and char[0] - lines[-1][-1][0] <= _SAME_LINE_PT:
                lines[-1].append(char)
            else:
                lines.append([char])
        ends: list[tuple[str, bool, float, float]] = []   # 글, 빈칸으로 끝남, 오른쪽 끝, 글자 너비
        for line in lines:
            line.sort(key=lambda c: c[1])
            seen = [c for c in line if c[3].strip()]
            if seen:
                ends.append(("".join(c[3] for c in seen), not line[-1][3].strip(),
                             seen[-1][2], max(c[2] - c[1] for c in seen)))
        right = max((end[2] for end in ends), default=0.0)
        parts = text.split("\n")
        joined, at = parts[0], 0
        for index, part in enumerate(parts):
            compact = re.sub(r"\s+", "", part)
            found = next((i for i in range(at, len(ends)) if ends[i][0] == compact), None)
            full = False
            if found is not None:
                at = found + 1
                _text, spaced, x1, width = ends[found]
                full = not spaced and right - x1 <= width and cell[2] - x1 <= width * 1.5
            if index + 1 < len(parts):
                after = parts[index + 1]
                joined += ("" if full and _is_split_word(part, after) else "\n") + after
            else:
                last_open = full
        row[column] = joined
    return last_open


def _drop_bare_symbols(row: dict[str, Any]) -> dict[str, Any]:
    """기호뿐인 중대도는 빈칸으로 두고, 지적 끝에 기호만 되풀이된 꼬리('- - -')를 뗀다.

    문장 안과 항목 머리의 '-', 끝에 하나만 붙은 '-' 는 그대로 둔다. 가린 표시(`*`)는 꼬리가 아니다.
    """
    severity, summary = str(row.get("severity") or ""), str(row.get("summary") or "")
    fixed = {"severity": severity if re.search(r"[0-9A-Za-z가-힣]", severity) else "",
             "summary": _SYMBOL_TAIL_RE.sub("", summary) if re.search(r"[가-힣]", summary) else summary}
    return {**row, **{k: v for k, v in fixed.items() if k in row}}


def keep_stored_wording(stored: Any, today: Any) -> Any:
    """저장된 지적 줄과 **빈칸만** 다른 오늘 줄은 저장된 글을 그대로 둔다. 순수 함수.

    지적 번호가 문장으로 정해지므로, 우리 쪽 빈칸 처리가 바뀌었다고 이미 공개된 글과 번호가
    바뀌면 안 된다. 글자가 다르거나 새로 읽은 줄은 오늘 글을 쓴다. 합쳐진 칸에서 옮겨 온 값
    (`merged_cells`)만 다른 줄도 저장된 글을 둔다 — 그 값도 지적 문장에 들어간다. 칸이 밀려 저장된
    줄도 알아보도록 칸을 나누지 않고 이어 붙인 글로 견준다. 기호 정리(`_drop_bare_symbols`) 전에
    저장된 줄도 같은 줄로 본다. 저장된 줄을 바로잡는 일은 따로 한다.
    """
    if not isinstance(stored, list) or not isinstance(today, list):
        return today
    def compact(row: dict[str, Any], skip: Any = ()) -> str:
        row = _drop_bare_symbols(row)
        return re.sub(r"\s+", "", "".join(
            str(row.get(k) or "") for k in _DEFICIENCY_FIELDS if k not in skip))
    known: dict[str, list[dict[str, Any]]] = {}
    for row in stored:
        if isinstance(row, dict):
            known.setdefault(compact(row), []).append(row)
    out = []
    for row in today:
        old = known.get(compact(row)) if isinstance(row, dict) else None
        if old is None and isinstance(row, dict) and row.get("merged_cells"):
            old = known.get(compact(row, row["merged_cells"]))
            if old:
                row = {k: v for k, v in row.items() if k != "merged_cells"}
        out.append({**row, **{k: old[0][k] for k in _DEFICIENCY_FIELDS if k in old[0]}} if old else row)
        if old and len(old) > 1:
            old.pop(0)
    return out


def _fit_carried_columns(
    rows: list[list[str | None]], edges: tuple[float, ...], target: tuple[float, ...],
) -> list[list[str | None]] | None:
    """이어진 표의 칸을 앞 표의 열에 맞춘다. 맞지 않으면 None.

    쪽 테두리나 글머리표 때문에 세로선이 더 잡힌 표가 있다. 앞 표의 세로선이 **모두**
    그 안에 있어야 하고, 앞 표 바깥에 놓이는 칸은 비어 있어야 한다.
    """
    if len(target) <= _DEFICIENCY_MIN_COLUMNS or any(len(r) != len(edges) - 1 for r in rows):
        return None
    at: list[int] = []
    for x in target:
        near = min(range(len(edges)), key=lambda i: abs(edges[i] - x), default=None)
        if near is None or abs(edges[near] - x) > _CARRIED_EDGE_TOLERANCE_PT:
            return None
        at.append(near)
    if any(_clean_deficiency_cell(c) for row in rows for c in (*row[:at[0]], *row[at[-1]:])):
        return None
    return [[" ".join(c for c in row[a:b] if c) or None for a, b in zip(at, at[1:])]
            for row in rows]


def _continues_table(
    carried: _CarriedTable | None, page_no: int,
    rows: list[list[str | None]] | None,
) -> bool:
    """제목 줄 없는 표가 바로 앞 쪽 지적 표의 이어진 부분인가. 순수 함수.

    `rows` 는 앞 표의 열에 맞춘 줄이다(`_fit_carried_columns`, 안 맞으면 None). 쪽이 바로
    이어지고(사이에 다른 표가 끼면 호출부가 `carried` 를 비운다), 중대도 칸에
    중대·중요·기타가 있어야 한다. 예외는 둘이다: 갈린 뒷부분만 넘어온 표, 그리고 합쳐진 중대도 칸이
    쪽을 넘어와 그 칸이 통째로 빈 표(모든 줄의 근거에 '별표'가 있을 때만). 하나라도 어긋나면 다른
    표로 보고 물려주지 않는다.
    """
    if carried is None or page_no != carried.page + 1 or not rows:
        return False
    severity = carried.colmap.get("severity")
    if severity is None or any(len(row) != len(carried.header) for row in rows):
        return False
    if any(_clean_deficiency_cell(row[severity]) in _DEFICIENCY_SEVERITIES for row in rows):
        return True
    basis = carried.colmap.get("legal_basis")
    if basis is not None and all(not _clean_deficiency_cell(row[severity])
                                 and "별표" in _clean_deficiency_cell(row[basis]) for row in rows):
        return True
    return all(_is_split_row(row, carried.colmap) for row in rows)


def _tail_row_count(rows: list[list[str | None]], colmap: dict[str, int | None]) -> int:
    """이어진 쪽 첫머리에서 앞 지적의 뒷부분인 줄 수.

    둘째 줄부터는 근거와 지적이 모두 적혀 있으면 새 지적이다 — 합쳐진 분야·중대도 칸이 쪽을
    넘어오면 그 두 칸은 새 지적에서도 비어 있다.
    """
    needed = [colmap[name] for name in ("legal_basis", "summary") if colmap.get(name) is not None]
    return next((i for i, row in enumerate(rows) if not _is_split_row(row, colmap)
                 or (i and all(_clean_deficiency_cell(row[c]) for c in needed))), len(rows))


def _repeated_header_tail_count(
    rows: list[list[str | None]], first: int, colmap: dict[str, int | None],
) -> int:
    """제목 줄이 되풀이된 쪽에서 앞 지적의 뒷부분인 줄 수 — 지적 칸 말고는 모두 빈 첫머리 줄.

    제목 줄이 있으면 새 표일 수도 있어, 근거 칸까지 비어 있을 때만 뒷부분으로 본다. 막대가 쪼갠
    줄은 지적 칸도 비어 읽히므로 글이 있는지는 따지지 않는다.
    """
    summary = colmap.get("summary")
    if summary is None:
        return 0
    def tail(row: list[str | None]) -> bool:
        return not any(
            _clean_deficiency_cell(cell) for i, cell in enumerate(row) if i != summary)
    return next((i for i, row in enumerate(rows[first:]) if not tail(row)), len(rows) - first)


def _is_split_row(row: list[str | None], colmap: dict[str, int | None]) -> bool:
    """쪽 경계에서 갈린 지적의 뒷부분인가 — 이어진 쪽의 첫 줄에 분야와 중대도가 모두 없다."""
    return not any(_clean_deficiency_cell(row[index])
                   for index in (colmap.get("area"), colmap.get("severity")) if index is not None)


def _hwpx_grid(tbl: Any) -> tuple[list[list[str]], dict[tuple[int, int], int]]:
    """HWPX 표 → (열 자리를 맞춘 줄들, {(줄, 열): 그 자리까지 걸친 칸이 시작한 줄}).

    위아래로 합쳐진 칸은 첫 줄에만 적혀 있어, 칸을 차례로 읽으면 아랫줄 값이 왼쪽으로 밀린다.
    칸마다 적힌 자리(`cellAddr`·`cellSpan`)로 놓는다. 자리가 없는 표는 적힌 차례대로 읽는다.
    """
    def kind(e: Any) -> str:
        return e.tag.rsplit("}", 1)[-1]
    lines = [[tc for tc in tr if kind(tc) == "tc"] for tr in tbl if kind(tr) == "tr"]
    def text(tc: Any) -> str:
        return " ".join(e.text for e in tc.iter() if kind(e) == "t" and e.text).strip()
    placed: dict[tuple[int, int], str] = {}
    spans: dict[tuple[int, int], int] = {}
    try:
        for tc in (tc for line in lines for tc in line):
            at = next(e for e in tc if kind(e) == "cellAddr")
            size = next(e for e in tc if kind(e) == "cellSpan")
            row, col = int(at.get("rowAddr")), int(at.get("colAddr"))
            placed[row, col] = text(tc)
            for below in range(row + 1, row + int(size.get("rowSpan"))):
                spans[below, col] = row
    except (StopIteration, TypeError, ValueError):
        return [[text(tc) for tc in line] for line in lines], {}
    width = max((col for _row, col in placed), default=-1) + 1
    height = max([len(lines), *(row + 1 for row, _col in (*placed, *spans))])
    return [[placed.get((r, c), "") for c in range(width)] for r in range(height)], spans


def _extract_hwpx_deficiency_table(data: bytes) -> list[dict[str, str]]:
    """HWPX 첨부에서 지적 표를 결정론 추출. 없으면 [].

    ★PDF 와 상황이 정반대다 — HWPX 는 표가 **명시 마크업**(hp:tbl / hp:tr / hp:tc)이라
    좌표 추정도 어휘 휴리스틱도 필요 없다. 셀을 그대로 읽어 PDF 경로와 **같은 정규화기**
    (`_normalize_deficiency_table`)에 넘긴다 — 산출 모양이 갈릴 자리가 없다.

    여태 배선이 없어 hwpx 문서 16건은 `gmp_deficiency_table_status` 가 통째로 비어 있었다
    (본문 텍스트는 `_extract_hwpx_text` 로 이미 뽑고 있었으므로 첨부 자체는 읽히고 있었다).
    실측(2026-08-27 전건 16): 지적 present 7건에서 23행 회수 · 지적 none 6건에서 0행
    (오탐 0) · unknown 3건은 표는 있으나 데이터행이 전부 비어 있어 0행이 정답이다.

    ★[가림막 가드 2026-08-27] 두 가드 중 **텍스트층 `0000…` 쪽만** 이 경로에 걸린다 —
    같은 정규화기를 쓰므로 자동이다. 벡터 막대 가드는 걸리지 않고, 걸릴 필요도 없다:
    hwpx 는 표가 명시 마크업이고 우리는 셀 텍스트만 읽으므로 "글자 위에 도형을 덧그려
    가린다"는 상황 자체가 이 리더에 존재하지 않는다(PDF 는 그리기 명령이 텍스트와 같은
    페이지에 섞여 있어 발생한다). ★단, 그건 **우리가 도형을 안 읽기 때문**이지 hwpx 원문에
    도형이 없다는 뜻은 아니다 — hwpx 셀 위에 도형을 덧그린 문서가 나오면 이 경로에도
    같은 계열의 가드가 필요해진다(현재 16문서 전건에서는 미관측).
    """
    tables: list[tuple[list[list[str]], dict[tuple[int, int], int]]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = sorted(
                name
                for name in zf.namelist()
                if name.startswith("Contents/section") and name.endswith(".xml")
            )
            for name in names:
                try:
                    root = ET.fromstring(zf.read(name))
                except ET.ParseError:
                    continue                       # 섹션 하나가 깨져도 나머지는 살린다
                for tbl in root.iter():
                    if tbl.tag.rsplit("}", 1)[-1] != "tbl":
                        continue
                    rows, spans = _hwpx_grid(tbl)
                    if rows:
                        tables.append((rows, spans))
    except (zipfile.BadZipFile, Exception):        # noqa: B014 — 첨부 붕괴는 degrade
        return []
    out: list[dict[str, str]] = []
    for rows, spans in tables:
        header_idx, colmap = _match_deficiency_header(rows)
        filled: dict[int, dict[str, str]] = {}
        for name in _MERGED_FIELDS if header_idx is not None else ():
            column = colmap.get(name)
            for (row, col), source in spans.items():
                value = _merged_value(rows[source][col]) if col == column and source > header_idx else ""
                if value:
                    rows[row][col] = value
                    filled.setdefault(row, {})[name] = "merged"
        out.extend(_normalize_deficiency_table(rows, merged_cells=filled))
    return [_drop_bare_symbols(row) for row in out]


def _partly_hidden_rows(
    page: Any, table: Any, rows: list[int], bars: list[Any], covered: list[Any],
    key_edges: tuple[float, ...], columns: tuple[dict[str, int | None], tuple[float, ...]],
) -> dict[int, tuple[int, bool]]:
    """가려진 줄 가운데 남은 항목이 온전한 줄 → (가려진 항목 수, 마지막이 가려졌는가)."""
    import fitz  # type: ignore[import-not-found]
    colmap, edges = columns
    summary = colmap.get("summary")
    if summary is None or summary >= len(edges):
        return {}
    found: dict[int, tuple[int, bool]] = {}
    for index in rows:
        # 막대 테두리가 줄을 조각낸 곳은 칸 글이 온전히 읽혔다고 볼 수 없다.
        if index + 1 < len(table.rows) and _is_row_piece(table.rows[index + 1], key_edges):
            continue
        cell = next((c for c in table.rows[index].cells if c and abs(
            float(c[0]) - edges[summary]) <= _CARRIED_EDGE_TOLERANCE_PT), None)
        if cell is None:
            continue
        count, ends_hidden = _hidden_item_count(
            page, fitz.Rect(table.rows[index].bbox), fitz.Rect(cell), bars, covered)
        if count:
            found[index] = (count, ends_hidden)
    return found


def _extract_deficiency_table(
    data: bytes, doc_id: str = "", withheld: dict[str, int] | None = None,
) -> list[dict[str, str]]:
    """PDF 바이트에서 지적사항 표를 결정론 추출(PyMuPDF find_tables). 없으면 [].

    페이지 걸친 다중 표를 누적. 개별 표/페이지 파싱 예외는 건너뛰되(부분 성공 우선),
    문서 열기 실패는 상위로 전파(호출부가 parse-fail 로 강등). OCR·LLM 없음.
    `withheld` 를 주면 가려져 싣지 않은 줄 수(rows)와 줄을 못 가린 표 수(tables)를 담는다.

    ★[가림막 가드 2026-08-27] 검은 막대에 덮인 단어가 든 행은 산출에서 제외한다. 막대는
    글자를 지운 게 아니라 위에 덧그린 벡터라 `get_text()` 가 아래를 읽어 버리기 때문이다
    (근거·기준·행 단위로 버리는 이유는 상단 상수 블록 주석).
    ★탐지는 **표가 잡힌 페이지에서만** 돈다 — 표 없는 페이지는 `get_drawings()` 호출조차
    없다. 가림막이 없는 페이지는 `covered` 가 비어 정규화기에 빈 집합이 가므로 기존 문서의
    산출은 바이트 불변이다(회귀 코퍼스 실측으로 확인: `verify_gmp_redaction_guard.py`).
    """
    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        return []
    out: list[dict[str, str]] = []
    guarded_rows = 0
    unlocated_tables = 0
    unread_pages: list[int] = []
    carried: _CarriedTable | None = None
    with fitz.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or doc.is_encrypted:
            return []
        for page_no, page in enumerate(doc, start=1):
            try:
                tables = _pdf_page_tables(page)
            except Exception:
                continue
            if not tables:
                continue
            bars = _pdf_redaction_bars(page)
            covered = _pdf_covered_word_rects(page, bars)
            for table in tables:
                try:
                    extracted = table.extract()
                except Exception:
                    carried = None
                    continue
                header_idx, colmap = _match_deficiency_header(extracted)
                edges = _table_column_edges(table)
                if header_idx is not None:
                    key_edges = _key_column_edges(colmap, edges, len(extracted[header_idx]))
                else:
                    key_edges = _key_column_edges(
                        carried.colmap, carried.edges, len(carried.header)) if carried else ()
                redacted, located = _pdf_redacted_rows(
                    table, len(extracted), covered, bars, key_edges)
                # 조각은 앞줄에 딸린 것이라 세지 않는다.
                whole = [i for i in redacted
                         if not (located and _is_row_piece(table.rows[i], key_edges))]
                partial = _partly_hidden_rows(
                    page, table, whole if located else [], bars, covered, key_edges,
                    (colmap, edges) if header_idx is not None else
                    (carried.colmap, carried.edges) if carried else ({}, ()))
                lead = 0
                first = 0                # `extracted` 에서 앞 지적의 뒷부분이 시작하는 줄
                before = carried
                marks = [*bars, *covered]
                above = carried.last_area if carried and carried.page + 1 == page_no else ""
                if header_idx is not None:
                    first = header_idx + 1
                    if not (carried and len(edges) == len(carried.edges) and all(
                            abs(a - b) <= _CARRIED_EDGE_TOLERANCE_PT
                            for a, b in zip(edges, carried.edges))):
                        above = ""
                    elif carried.page + 1 == page_no and carried.colmap == colmap:
                        lead = _repeated_header_tail_count(extracted, first, colmap)
                    carried = _CarriedTable(extracted[header_idx], colmap, edges, page_no)
                    filled = _fill_merged_cells(
                        table, extracted, colmap, edges, first, marks, above, first + lead)
                    last_open = _join_split_words(page, table, extracted, colmap.get("summary"), edges)
                elif _continues_table(carried, page_no, fitted := (
                        _fit_carried_columns(extracted, edges, carried.edges)
                        if carried else None)):
                    extracted = fitted
                    last_open = _join_split_words(
                        page, table, extracted, carried.colmap.get("summary"), carried.edges)
                    lead = _tail_row_count(extracted, carried.colmap)
                    filled = _fill_merged_cells(
                        table, extracted, carried.colmap, carried.edges, 0, marks, above, lead)
                else:
                    if any(_clean_deficiency_cell(cell) in _DEFICIENCY_SEVERITIES
                           for index, row in enumerate(extracted) if index not in redacted
                           for cell in row):
                        unread_pages.append(page_no)
                    carried = None
                    continue
                if lead:
                    # 첫머리의 `lead` 줄은 앞 쪽 마지막 지적의 뒷부분이다. 앞뒤 어느 한쪽이라도
                    # 가려졌으면 둘 다 버린다 — 남은 반쪽만 실으면 온전한 지적처럼 읽힌다.
                    for index in range(lead if before.last_kept else 0):
                        tail = {name: _clean_deficiency_cell(extracted[first + index][column])
                                for name, column in before.colmap.items() if column is not None}
                        cut = (index == 0 and before.last_ends_hidden
                               and tail.get("summary", "")[:1] not in tuple(_ITEM_DASHES))
                        if cut or redacted.intersection(range(first, first + lead)) or any(
                                map(_is_zero_masked, tail.values())):
                            out.pop()
                            guarded_rows += 1
                            before.last_kept = False
                            break
                        for name, text in tail.items():
                            split = (index == 0 and name == "summary" and before.last_open
                                     and _is_split_word(out[-1][name], text))
                            out[-1][name] = f"{out[-1][name]}{'' if split else ' '}{text}".strip()
                    extracted = extracted[:first] + extracted[first + lead:]
                    def shift(i: int) -> int:
                        return i - lead if i >= first + lead else i
                    gone = range(first, first + lead)
                    redacted = frozenset(shift(i) for i in redacted if i not in gone)
                    whole = [shift(i) for i in whole if i not in gone]
                    partial = {shift(i): v for i, v in partial.items() if i not in gone}
                    filled = {shift(i): v for i, v in filled.items() if i not in gone}
                    if header_idx is not None and len(extracted) == first:
                        # 뒷부분만 있던 쪽이다. 마지막 지적은 여전히 앞 쪽의 그 지적이다.
                        carried.last_kept, carried.last_ends_hidden, carried.last_area = (
                            before.last_kept, False, before.last_area)
                if header_idx is None:
                    # 제목 줄을 앞에 붙이므로 가려진 줄 번호도 한 칸씩 민다.
                    extracted = [carried.header, *extracted]
                    redacted = frozenset(i + 1 for i in redacted)
                    whole = [i + 1 for i in whole]
                    partial = {i + 1: v for i, v in partial.items()}
                    filled = {i + 1: v for i, v in filled.items()}
                    header_idx = 0
                    carried.page = page_no
                carried.last_open = last_open
                redacted -= partial.keys()
                whole = [i for i in whole if i not in partial]
                rows = _normalize_deficiency_table(
                    extracted, redacted_rows=redacted,
                    hidden_items={i: count for i, (count, _end) in partial.items()},
                    merged_cells=filled)
                out.extend(rows)
                unlocated_tables += not located
                guarded_rows += sum(i > header_idx for i in whole) + sum(
                    any(_is_zero_masked(cell) for cell in row)
                    for i, row in enumerate(extracted) if i > header_idx and i not in redacted)
                if len(extracted) > header_idx + 1:
                    area = carried.colmap.get("area")
                    last = len(extracted) - 1
                    carried.last_area = ("" if area is None or last in redacted
                                         else _merged_value(extracted[last][area]))
                    carried.last_kept = len(rows) > len(_normalize_deficiency_table(
                        extracted[:-1], redacted_rows=redacted))
                    carried.last_ends_hidden = partial.get(len(extracted) - 1, (0, False))[1]
    # 가드가 조용히 먹으면 "표가 없는 문서"와 구분이 안 된다 — 원천이 감춘 것과 우리가
    # 못 읽은 것은 다른 값이다. 수를 로그와 raw_payload(`gmp_deficiency_withheld_rows`)에 남긴다.
    if withheld is not None:
        withheld.update(rows=guarded_rows, tables=unlocated_tables)
    if guarded_rows:
        log("WARN", f"MFDS GMP 지적 표 가림막 가드 — 가려진 표 행 {guarded_rows}개 제외"
                    f"{f' · 줄을 못 가린 표 {unlocated_tables}개' if unlocated_tables else ''}"
                    f"{f': {doc_id}' if doc_id else ''}")
    if unread_pages:
        log("WARN", f"MFDS GMP 지적 표 — 읽지 못한 표가 있는 쪽 {sorted(set(unread_pages))}"
                    f"{f': {doc_id}' if doc_id else ''}")
    return [_drop_bare_symbols(row) for row in out]


def _pdf_page_count(data: bytes) -> int:
    """PDF 페이지 수(못 세면 0). 순수 관측용 — 실패해도 수집을 막지 않는다.

    ★`_extract_pdf_text` 에 얹지 않고 별도 함수로 둔 이유: 그 함수는 **공유 엔진**이다.
    `collect_fda_483`(2곳)·`collect_who`(3곳)가 `text, status = ...` 로 2-튜플 언팩하고
    있어서 반환값을 3-튜플로 바꾸면 그 호출부들이 런타임에 깨진다. 그런데 그 테스트들은
    이 함수를 **스텁으로 갈아끼우기 때문에** CI 는 초록인 채 프로덕션만 죽는다
    (#619/#655 와 같은 계열 — 테스트가 함수를 직접 호출하면 호출부 스코프는 미검사).
    """
    try:
        import fitz  # type: ignore[import-not-found]
        with fitz.open(stream=data, filetype="pdf") as doc:
            return int(doc.page_count)
    except Exception:      # noqa: BLE001 — 관측 실패는 수집 실패가 아니다
        return 0


def _extract_pdf_text(data: bytes, max_chars: int | None = None) -> tuple[str, str]:
    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        return "", "pdf-parser-missing"
    try:
        with fitz.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or doc.is_encrypted:
                # C4: 잠긴 PDF 는 scan-no-text/parse-fail 로 오라벨하지 않는다 —
                # 라우팅은 동일(unknown→manual_review)이나 수동 확인 메시지의
                # 진단이 '스캔본'이 아니라 '암호화'를 가리키게 정정.
                # (owner-pw 만 걸린 열람 가능 PDF 는 fitz 가 자동 해제해
                # 둘 다 False — 본문 추출 경로 유지.)
                return "", "pdf-encrypted"
            text = "\n".join(page.get_text("text") for page in doc)
    except Exception as e:
        return "", f"pdf-parse-fail:{type(e).__name__}"
    text = _normalize_extracted_text(text)
    if not text:
        return "", "scan-no-text"
    # ★[얇은 텍스트층 관측 2026-08-12] `scan-no-text` 는 **완전히 빈** 경우만 잡는다. 그래서
    # 본문이 스캔 이미지이고 텍스트층엔 표지 몇 줄만 있는 PDF 가 `pdf-ok` 로 통과한다 —
    # 483 에서 이미 겪은 "글자가 있다 ≠ 본문이 있다"([[grm-ocr-engine-wiring-drift]] 의
    # found > shown)와 같은 구조다. 실측(08-12): findings 0건인 gmp-inspection 128건이
    # 전부 `pdf-ok` 인데 평균 517자(정상군 1,051~1,248자)였다.
    #
    # ★그런데 여기서 임계를 세워 `pdf-ok-thin` 같은 새 status 를 내보내지는 **않는다**.
    # 두 가지 이유다:
    #   ① status 문자열은 하류 계약이다 — `manual_review_required` 가
    #      `status not in ("pdf-ok","hwpx-ok")` 로 판정하므로 새 값을 내는 순간 128건이
    #      한꺼번에 수동확인 대기로 뒤집힌다(동작 변경).
    #   ② "얇다"의 임계를 실측으로 방어할 수 없다. 페이지 수를 여태 기록하지 않아
    #      문서당 밀도 분포를 모르고, 임계를 잘못 잡으면 483 에서 경고해 둔 **가장 위험한
    #      방향**(멀쩡한 글자를 OCR 로 덮어쓰기)으로 틀린다.
    # 그래서 이번에는 **판정의 재료만 남긴다** — 페이지 수를 payload 에 싣고(아래
    # `attachment_pages`), 다음 수집분의 실측 분포로 임계를 정한다. 근거 없는 임계보다
    # 근거를 모으는 게 먼저다.
    return (text if max_chars is None else text[:max_chars]), "pdf-ok"


def _pdf_uncovered(data: bytes) -> tuple[bytes, int]:
    """(가려진 글자를 뺀 PDF, 가려진 단어 수). 가려진 것이 없으면 원본 그대로 0.

    표 경로와 같은 막대·단어 판정을 쓴다. 가려진 것을 찾았는데 깨끗이 빼지 못하면 (b"", n) —
    호출부는 본문을 통째로 비운다(모르는 채로 싣지 않는다).
    """
    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        return data, 0
    total = 0
    try:
        with fitz.open(stream=data, filetype="pdf") as doc:
            for page in doc:
                covered = _pdf_covered_word_rects(page, _pdf_redaction_bars(page))
                if not covered:
                    continue
                total += len(covered)
                for rect in covered:
                    # 위아래를 좁혀 이웃 줄의 보이는 글자를 건드리지 않는다.
                    trim = rect.height / 4
                    page.add_redact_annot(
                        fitz.Rect(rect.x0, rect.y0 + trim, rect.x1, rect.y1 - trim), fill=False)
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE,
                                      graphics=fitz.PDF_REDACT_LINE_ART_NONE)
                if _pdf_covered_word_rects(page, _pdf_redaction_bars(page)):
                    return b"", total
            return (doc.tobytes(), total) if total else (data, 0)
    except Exception:      # noqa: BLE001 — 본문도 못 여는 파일이면 _extract_pdf_text 가 상태를 남긴다
        return (b"", total) if total else (data, 0)


def _extract_hwpx_text(data: bytes) -> tuple[str, str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = sorted(
                name
                for name in zf.namelist()
                if name.startswith("Contents/section") and name.endswith(".xml")
            )
            if not names:
                return "", "zip-not-hwpx"

            parts: list[str] = []
            for name in names:
                try:
                    root = ET.fromstring(zf.read(name))
                except ET.ParseError:
                    continue
                for elem in root.iter():
                    local = elem.tag.rsplit("}", 1)[-1]
                    if local == "t" and elem.text:
                        parts.append(elem.text)
            text = _normalize_extracted_text(" ".join(parts))
            if not text:
                return "", "hwpx-no-text"
            return text, "hwpx-ok"
    except zipfile.BadZipFile:
        return "", "zip-bad"
    except Exception as e:
        return "", f"hwpx-parse-fail:{type(e).__name__}"


def _parse_attachment(doc_id: str) -> _AttachmentParse:
    if not doc_id:
        return _AttachmentParse(status="missing-doc-id")

    url = _download_url(doc_id)
    try:
        time.sleep(ATTACHMENT_REQUEST_DELAY_SECONDS)
        data = _get_bytes(url, timeout=45, accept="*/*")
    except RuntimeError as e:
        return _AttachmentParse(status="download-fail", error=str(e)[:200])

    file_format = _detect_attachment_format(data)
    pages = 0
    covered_words = 0
    if file_format == "pdf":
        clean, covered_words = _pdf_uncovered(data)
        text, status = _extract_pdf_text(clean) if clean else ("", "pdf-ok")
        pages = _pdf_page_count(data)
    elif file_format == "zip":
        text, status = _extract_hwpx_text(data)
        if status == "hwpx-ok":
            file_format = "hwpx"
    elif file_format == "hwp-ole":
        text, status = "", "hwp-skip"
    else:
        text, status = "", "unknown-format"

    deficiency = _assess_deficiency(text)
    withheld: dict[str, int] = {}
    deficiencies, table_status = _parse_deficiency_table(
        data, file_format, text, deficiency, doc_id, withheld)
    # 표 행이 추출됐는데 본문 판정만 unknown 인 모순을 막는다(소급 백필과 같은 함수).
    deficiency = assess_deficiency_with_rows(text, len(deficiencies))
    if covered_words:
        log("WARN", f"MFDS GMP 요약 가림막 가드 — 가려진 단어 {covered_words}개, 요약 보류: {doc_id}")
    return _AttachmentParse(
        status=status,
        file_format=file_format,
        text=text,
        deficiency=deficiency,
        # 가려진 데가 하나라도 있으면 요약은 싣지 않는다 — 남은 글만 이으면 온전한 지적처럼 읽힌다.
        deficiency_excerpt=("" if covered_words or withheld.get("rows")
                            or any(row.get("hidden_items") for row in deficiencies)
                            else _extract_deficiency_excerpt(text)),
        covered_words=covered_words,
        withheld_rows=withheld.get("rows", 0),
        unlocated_tables=withheld.get("tables", 0),
        bytes_downloaded=len(data),
        pages=pages,
        deficiencies=deficiencies,
        deficiency_table_status=table_status,
    )


def _parse_deficiency_table(
    data: bytes, file_format: str, text: str, deficiency: str, doc_id: str,
    withheld: dict[str, int] | None = None,
) -> tuple[list[dict[str, str]], str]:
    """지적 표 추출 오케스트레이션(플래그·유형분기·품질게이트). 반환 (rows, status).

    플래그 off·미지원 포맷·본문 없음은 ([], "")를 반환한다. 사전평가를 제외한
    PDF/HWPX에서 추출을 시도하고, 0행이면 본문 판정에 따라 상태를 기록한다.
    """
    if not (_deficiency_table_enabled() and text
            and file_format in _DEFICIENCY_TABLE_FORMATS):
        return [], ""
    itype = _detect_inspection_type(text)
    # ★[유형 게이트 기본값 반전 2026-08-12] 종전엔 `itype != "periodic"` 이라 **표제를 아는
    # 문서만** 표 추출을 시도했다. 그 손목록은 두 번 낡았다 — 08-05 에 해외 현지실사 3종을
    # 덧붙였는데, 실측(08-12) 결과 이번엔 국내 **"의약품 제조소 실태조사 결과"**(제목에
    # '정기'가 없는 형태) 8건이 또 `unknown` 으로 떨어져 시도조차 안 됐다.
    # **손목록으로 고친 손목록은 반드시 재발한다** → 목록을 늘리지 않고 기본을 뒤집는다.
    #
    # 안전한 이유: 표가 없으면 `_normalize_deficiency_table` 이 [] 를 돌려주고 아래에서
    # 조용히 요약카드로 degrade 한다(동작 무변경). 오탐도 구조적으로 막혀 있다 — 헤더행에
    # **분야·근거·지적 세 토큰이 전부** 있어야 지적 표로 채택하고, 각 데이터행도 근거법령
    # 또는 지적내용이 있어야 살아남는다(제조소 현황 표 등은 통과 못 한다).
    # 비용은 문서당 find_tables 호출 한 번뿐이다.
    if itype == "pre_market":
        return [], "skipped-type"  # 사전평가 B형은 판정만 있고 지적 표가 없다(설계)
    # [HWPX 배선 2026-08-27] hwpx 는 표가 **명시 마크업**이라 PDF 의 좌표 추정 문제가
    # 아예 없다 — 셀을 그대로 읽어 **같은 정규화기**에 넘기므로 산출 모양이 갈리지 않는다.
    # 여태 이 게이트가 `file_format == "pdf"` 였던 탓에 hwpx 16건은
    # `gmp_deficiency_table_status` 가 통째로 비어 있었다(본문 텍스트는 이미 뽑고 있었다).
    try:
        # PDF 경로에만 doc_id 를 넘긴다 — 가림막 가드가 발동하면 어느 문서인지 로그로
        # 남아야 한다(hwpx 경로는 좌표 가드가 없어 넘길 것이 없다).
        rows = (_extract_hwpx_deficiency_table(data) if file_format == "hwpx"
                else _extract_deficiency_table(data, doc_id, withheld))
    except Exception as e:  # noqa: BLE001 — 파싱 붕괴는 degrade(요약카드 유지)
        log("WARN", f"MFDS GMP 지적 표 추출 실패({type(e).__name__}) — 요약카드 유지: {doc_id}")
        return [], "parse-fail"
    if rows:
        return rows, "extracted"
    # 유효행 0. '지적사항 present' 인데 표가 안 잡히면(레이아웃 변이 등) 조용히 강등 + 경고.
    if deficiency == "present":
        log("WARN", "MFDS GMP 지적 표 0행(지적사항 present) — 요약카드 유지: " f"{doc_id}")
        return [], "gate-degraded"
    if deficiency == "unknown":
        # 점검 보고서 9-3절의 11-20 건은 원문 대조가 필요하다.
        # 0행만으로는 표의 존재나 지적 내용을 확정할 수 없다.
        log("WARN", f"MFDS GMP 결함표 판독 불명 — 원문 대조 필요: {doc_id}")
        return [], "unreadable"
    return [], "empty"  # '지적사항 없음' 정상(적합 배지) — 표 없음이 맞음


def _row_to_raw(row: list[_Cell]) -> dict[str, str] | None:
    if len(row) < 10:
        return None
    seq = _clean_cell_text(row[0].text)
    if not seq.isdigit():
        return None
    doc_id = row[8].doc_id
    if not doc_id:
        return None
    return {
        "seq": seq,
        "before_after": _clean_cell_text(row[1].text),
        "product_type": _clean_cell_text(row[2].text),
        "country": _clean_cell_text(row[3].text),
        "manufacturer": _clean_cell_text(row[4].text),
        "address": _clean_cell_text(row[5].text),
        "inspection_start": _clean_cell_text(row[6].text),
        "inspection_end": _clean_cell_text(row[7].text),
        "doc_id": doc_id,
        "registered_date": _clean_cell_text(row[9].text),
    }


def _parse_rows(html_text: str) -> list[dict[str, str]]:
    parser = _InspectionTableParser()
    parser.feed(html_text)
    rows: list[dict[str, str]] = []
    for row in parser.rows:
        raw = _row_to_raw(row)
        if raw:
            rows.append(raw)
    return rows


def _set_last_health(
    *,
    item_count: int,
    parsed_rows: int,
    parse_status_counts: dict[str, int],
    deficiency_counts: dict[str, int],
    manual_review_count: int,
    page_warnings: list[str],
    pages_seen: int,
    max_pages_reached: bool = False,
    deficiency_table: dict[str, Any] | None = None,
) -> None:
    global LAST_HEALTH
    LAST_HEALTH = {
        **cap_health("식약처 GMP 실사", None, parsed_rows, cap_hit=max_pages_reached),
        "item_count": item_count,
        "parsed_rows": parsed_rows,
        "parse_status_counts": dict(parse_status_counts),
        "deficiency_counts": dict(deficiency_counts),
        "manual_review_count": manual_review_count,
        "page_warnings": list(page_warnings),
        "pages_seen": pages_seen,
        "max_pages_reached": max_pages_reached,
        # [상세보기 결정론 승격 2026-07-02] 지적 표 추출 관측(collect_who WHOPIR health 동형).
        "deficiency_table": dict(deficiency_table or {}),
    }


def _body(raw: dict[str, str], attachment: _AttachmentParse,
          manual_review: bool = False) -> str:
    parts = []
    if attachment.deficiency_table_status == "unreadable":
        parts.append("⚠️ 결함표 판독 불명 — 원문 대조 필요")
    elif (attachment.covered_words or attachment.withheld_rows) and not attachment.deficiencies:
        parts.append("⚠️ 원문에 가려진 글이 있어 지적 요약 보류 — 원문 확인 필요")
    elif manual_review:
        parts.append("⚠️ 첨부 자동판독 불가 — 지적사항 유무 수동 확인 필요 "
                     f"(상태: {attachment.status}). 아래 다운로드 링크에서 직접 확인할 것.")
    parts += [
        f"제조소명: {raw.get('manufacturer', '')}",
        f"소재지: {raw.get('address', '')}",
        f"국가: {raw.get('country', '')}",
        f"구분: {raw.get('before_after', '')} / {raw.get('product_type', '')}",
        f"실사일자: {raw.get('inspection_start', '')} ~ {raw.get('inspection_end', '')}",
        f"등록일: {raw.get('registered_date', '')}",
        f"실사결과 다운로드: {_download_url(raw.get('doc_id', ''))}",
        f"첨부 본문 추출 상태: {attachment.status}",
    ]
    if attachment.file_format:
        parts.append(f"첨부 포맷: {attachment.file_format}")
    if attachment.deficiency != "unknown":
        parts.append(f"지적사항 판정: {attachment.deficiency}")
    if attachment.deficiency_excerpt:
        # 표지 너머 핵심(지적/결론)을 먼저 노출 — 사람·Routine 이 보일러플레이트를
        # 건너뛰지 않아도 되게 한다(전체 원문은 아래에 그대로 보존).
        parts.extend([
            "",
            "주요 지적/결론:",
            attachment.deficiency_excerpt,
        ])
    if attachment.text:
        parts.extend([
            "",
            "실사 결과/지적(보완)사항 원문:",
            attachment.text,
        ])
    elif attachment.error:
        parts.append(f"첨부 본문 추출 오류: {attachment.error}")
    return "\n".join(part for part in parts if not part.endswith(": "))


def attachment_payload_fields(attachment: _AttachmentParse,
                              manual_review: bool) -> dict[str, Any]:
    """첨부 파싱 결과 → raw_payload 의 첨부 관련 키 전부(수집기·재수집 CLI 공용 단일 함수).

    `_to_item` 이 쓰던 블록을 그대로 옮긴 것이다(키·조건 불변). 이미 있는 행의 본문을 다시
    채우는 도구(`recollect_mfds_gmp_attachment.py`)가 같은 키를 같은 규칙으로 만들게 한다.
    """
    out: dict[str, Any] = {
        "attachment_parse_status": attachment.status,
        "attachment_file_format": attachment.file_format,
        "attachment_bytes": attachment.bytes_downloaded,
        "attachment_pages": attachment.pages,
        "attachment_deficiency_assessment": attachment.deficiency,
        "manual_review_required": manual_review,
    }
    if attachment.error:
        out["attachment_parse_error"] = attachment.error
    if attachment.covered_words:
        out["attachment_covered_words"] = attachment.covered_words
    if attachment.withheld_rows:
        out["gmp_deficiency_withheld_rows"] = attachment.withheld_rows
    if attachment.unlocated_tables:
        out["gmp_deficiency_unlocated_tables"] = attachment.unlocated_tables
    if attachment.text:
        out["attachment_text"] = attachment.text
    if attachment.deficiency_excerpt:
        out["attachment_deficiency_excerpt"] = attachment.deficiency_excerpt
    # [상세보기 결정론 승격 2026-07-02] periodic 지적 표 성공 시만 구조 배열 기록(card_scaffold
    # deterministic_detail 소비). status 는 관측용(플래그 on 시도분만) — off 면 키 자체 부재.
    if attachment.deficiencies:
        out["gmp_deficiencies"] = attachment.deficiencies
    if attachment.deficiency_table_status:
        out["gmp_deficiency_table_status"] = attachment.deficiency_table_status
    return out


def attachment_manual_review(attachment: _AttachmentParse) -> bool:
    """`_to_item` 의 manual_review 판정과 같은 식(재수집 CLI 공용)."""
    if (attachment.covered_words or attachment.withheld_rows) and not attachment.deficiencies:
        return True      # 가려진 글이 있어 요약을 보류한 문서 — 사람이 원문을 본다
    return attachment.deficiency_table_status == "unreadable" or (
        attachment.deficiency == "unknown" and attachment.status not in ("pdf-ok", "hwpx-ok")
    )


def _to_item(raw: dict[str, str], api_query_url: str) -> IntakeItem | None:
    doc_id = raw.get("doc_id", "").strip()
    manufacturer = raw.get("manufacturer", "").strip()
    registered_date = _parse_date(raw.get("registered_date", ""))
    if not doc_id or not manufacturer or not registered_date:
        return None
    if _is_medical_gas_gmp_noise(raw):
        log("INFO", f"MFDS GMP 실태조사 의료용 가스 항목 제외: {manufacturer}")
        return None

    country = raw.get("country", "").strip()
    before_after = raw.get("before_after", "").strip()
    product_type = raw.get("product_type", "").strip()
    headline = f"[GMP실사] {manufacturer}"
    if country:
        headline += f" ({country})"
    detail = "·".join(part for part in [before_after, product_type] if part)
    if detail:
        headline += f" - {detail}"

    download_url = _download_url(doc_id)
    attachment = _parse_attachment(doc_id)
    qa_relevance = "Likely" if attachment.deficiency == "present" else "Possible"
    signal_tier = "Tier 3" if attachment.deficiency == "present" else "Tier 2"

    # P0 개선: 첨부를 자동판독하지 못해 지적사항 유무를 확정 못한 경우(주로 구형 .hwp/OLE,
    # 다운로드 실패, 스캔본 등)에는 침묵 강등되지 않도록 '수동확인 필요' 플래그를 남긴다.
    # 무차별 Tier 3 승격은 노이즈가 크므로 Tier 2는 유지하되, Routine이 사람 확인을 큐잉하도록 표시.
    manual_review = attachment_manual_review(attachment)

    raw_payload: dict[str, Any] = {
        "source": "nedrug CCBBD03",
        **raw,
        "download_url": download_url,
        **attachment_payload_fields(attachment, manual_review),
    }

    return IntakeItem(
        source=SOURCE_MFDS,
        document_id=f"gmpinspect-{doc_id}",
        date_iso=registered_date,
        headline=headline,
        official_url=BOARD_URL,
        type_or_class=TYPE_GMP_INSPECTION,
        firm=manufacturer,
        body=_body(raw, attachment, manual_review),
        api_query=api_query_url,
        qa_relevance=qa_relevance,
        osd_relevance="N/A",
        source_type=SRC_TYPE_OFFICIAL_SCRAPE,
        signal_tier=signal_tier,
        raw_payload=raw_payload,
        source_url=download_url,
        language=LANGUAGE_KO,
        region_jurisdiction=REGION_MFDS,
        site_country=country,
    )


def _tally_deficiency_table_health(health: dict[str, Any], item: IntakeItem) -> None:
    """수집 항목 1건의 지적 표 관측 상태를 health 누적기에 반영(결정론·부작용 없음)."""
    status = str(item.raw_payload.get("gmp_deficiency_table_status") or "")
    if gap := deficiency_row_gap(item.raw_payload):
        health["row_gaps"].append(f"{item.document_id}: {gap}")
    if status not in ("extracted", "empty", "unreadable", "gate-degraded", "parse-fail"):
        return  # 플래그 off / 비PDF / skipped-type 은 attempted 로 세지 않음
    health["attempted"] += 1
    if status == "extracted":
        health["extracted"] += 1
    elif status in ("gate-degraded", "parse-fail"):
        health["failed"] += 1
        health["warnings"].append(f"{status}: {item.firm}")
    elif status == "unreadable":
        health["warnings"].append(f"{status}: {item.firm}")
    elif status == "empty" and str(
            item.raw_payload.get("attachment_deficiency_assessment") or "") == "unknown":
        # 이전 수집 결과의 판독 불명 표기.
        health["warnings"].append(f"empty-unknown: {item.firm}")


def collect_mfds_gmp_inspections(
    start: date,
    end: date,
) -> tuple[list[IntakeItem], str | None]:
    """Collect GMP inspection result metadata from nedrug's public board."""
    items: list[IntakeItem] = []
    seen_ids: set[str] = set()
    page_no = 1
    pages_fetched = 0
    total_seen_rows = 0
    parse_status_counts: dict[str, int] = {}
    deficiency_counts: dict[str, int] = {}
    manual_review_count = 0
    page_warnings: list[str] = []
    deficiency_table_health: dict[str, Any] = {
        "enabled": _deficiency_table_enabled(),
        "attempted": 0, "extracted": 0, "failed": 0, "warnings": [], "row_gaps": [],
    }
    _set_last_health(
        item_count=0,
        parsed_rows=0,
        parse_status_counts=parse_status_counts,
        deficiency_counts=deficiency_counts,
        manual_review_count=0,
        page_warnings=page_warnings,
        pages_seen=0,
        deficiency_table=deficiency_table_health,
    )

    while page_no <= MAX_PAGES:
        url = _request_url(page_no)
        try:
            html_bytes = _get_bytes(
                url,
                timeout=30,
                accept="text/html,application/xhtml+xml",
            )
            html_text = html_bytes.decode("utf-8", errors="replace")
        except RuntimeError as e:
            msg = f"MFDS GMP inspection HTML page={page_no} 실패: {e}"
            if items:
                log("WARN", msg)
                page_warnings.append(msg)
                _set_last_health(
                    item_count=len(items),
                    parsed_rows=total_seen_rows,
                    parse_status_counts=parse_status_counts,
                    deficiency_counts=deficiency_counts,
                    manual_review_count=manual_review_count,
                    page_warnings=page_warnings,
                    pages_seen=pages_fetched,
                    deficiency_table=deficiency_table_health,
                )
                return items, None
            _set_last_health(
                item_count=0,
                parsed_rows=total_seen_rows,
                parse_status_counts=parse_status_counts,
                deficiency_counts=deficiency_counts,
                manual_review_count=manual_review_count,
                page_warnings=[msg],
                pages_seen=pages_fetched,
                deficiency_table=deficiency_table_health,
            )
            return [], msg

        rows = _parse_rows(html_text)
        total_seen_rows += len(rows)
        if not rows:
            msg = "MFDS GMP inspection HTML 테이블 행 미발견 — 구조 변경 가능성"
            if items or page_no > 1:
                log("WARN", msg)
                page_warnings.append(f"page={page_no}: {msg}")
                _set_last_health(
                    item_count=len(items),
                    parsed_rows=total_seen_rows,
                    parse_status_counts=parse_status_counts,
                    deficiency_counts=deficiency_counts,
                    manual_review_count=manual_review_count,
                    page_warnings=page_warnings,
                    pages_seen=pages_fetched,
                    deficiency_table=deficiency_table_health,
                )
                return items, None
            _set_last_health(
                item_count=0,
                parsed_rows=0,
                parse_status_counts=parse_status_counts,
                deficiency_counts=deficiency_counts,
                manual_review_count=manual_review_count,
                page_warnings=[msg],
                pages_seen=pages_fetched,
                deficiency_table=deficiency_table_health,
            )
            return [], msg

        pages_fetched += 1
        page_dates: list[date] = []
        for raw in rows:
            date_iso = _parse_date(raw.get("registered_date", ""))
            if date_iso:
                try:
                    page_dates.append(date.fromisoformat(date_iso))
                except ValueError:
                    pass
            if not _within_window(date_iso, start, end):
                continue
            item = _to_item(raw, url)
            if item is None or item.document_id in seen_ids:
                continue
            seen_ids.add(item.document_id)
            items.append(item)
            parse_status = str(item.raw_payload.get("attachment_parse_status") or "unknown")
            deficiency = str(item.raw_payload.get("attachment_deficiency_assessment") or "unknown")
            parse_status_counts[parse_status] = parse_status_counts.get(parse_status, 0) + 1
            deficiency_counts[deficiency] = deficiency_counts.get(deficiency, 0) + 1
            if item.raw_payload.get("manual_review_required"):
                manual_review_count += 1
            _tally_deficiency_table_health(deficiency_table_health, item)

        if page_dates and max(page_dates) < start:
            break
        page_no += 1

    if page_no > MAX_PAGES:
        msg = f"MFDS GMP inspection max_pages={MAX_PAGES} 도달 — 이후 항목 누락 가능"
        log("WARN", msg)
        page_warnings.append(msg)

    log(
        "INFO",
        "MFDS GMP inspection 수집 완료: "
        f"{len(items)}건 (parsed_rows={total_seen_rows})",
    )
    if items:
        log(
            "INFO",
            "MFDS GMP inspection attachment parse: "
            f"status={parse_status_counts} deficiency={deficiency_counts}",
        )
    if items and deficiency_table_health["enabled"]:
        log(
            "INFO",
            "MFDS GMP 지적 표: "
            f"attempted={deficiency_table_health['attempted']} "
            f"extracted={deficiency_table_health['extracted']} "
            f"failed={deficiency_table_health['failed']}",
        )
    _set_last_health(
        item_count=len(items),
        parsed_rows=total_seen_rows,
        parse_status_counts=parse_status_counts,
        deficiency_counts=deficiency_counts,
        manual_review_count=manual_review_count,
        page_warnings=page_warnings,
        pages_seen=pages_fetched,
        max_pages_reached=page_no > MAX_PAGES,
        deficiency_table=deficiency_table_health,
    )
    return items, None
