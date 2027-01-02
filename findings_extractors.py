#!/usr/bin/env python3
"""FIND-1 M1d pure raw_signal -> grm-finding/v1 extractors.

This layer is intentionally offline and side-effect free.  It does not fetch
documents, write SQLite, or call Notion/Supabase; callers pass an already
captured grm-raw-signal/v1 record and receive deterministic findings.
"""

from __future__ import annotations

import json
import re
from typing import Any

import grm_findings as gf
import mfds_person_names
import ncr_deficiencies
import source_text_policy
from wl_body_text import main_body
from wl_manual_spans import WL_LEADS, WL_SPANS, WL_SPANS_ONLY
# [WL 절단 수리 · A-2] 문장 경계 절단은 새로 발명하지 않고 card_scaffold 의 기존 검증된
# 절단기를 재사용한다(§12C admin EXPOSE_CONT 규칙과 동일 알고리즘). card_scaffold.py 는
# stdlib 외 로컬 의존이 0(순수함수 모듈)이라 여기서 import 해도 순환 import 가 생기지
# 않는다 -- collect_intake.py 가 grm_health 의 언더스코어 프리픽스 헬퍼(`_evaluate_health`
# 등)를 그대로 재수출해 쓰는 선례가 이미 이 저장소에 있어, 모듈 간 프라이빗 헬퍼 재사용은
# 낯선 패턴이 아니다.


SOURCE_EU_GMP_NCR = "EU GMP NCR (EudraGMDP)"   # grm_common.SOURCE_EU_GMP_NCR 와 같은 값(순수 모듈 유지용 복제 -- 테스트가 대조)
MFDS_GMP_LIST_URL = "https://nedrug.mfds.go.kr/pbp/CCBBD03/getList?page=1&limit=100"
FDA_483_LIST_URL = (
    "https://www.fda.gov/about-fda/office-inspections-and-investigations/"
    "oii-foia-electronic-reading-room"
)
# [findings DB 구멍 수리 2026-07-12 · evidence_url 정정 2026-07-12] MFDS 행정처분/회수
# 의 "원본 확인" 링크는 nedrug 사용자 페이지여야 한다. raw_signal.official_url 은
# data.go.kr 오픈API 데이터셋 안내 페이지(개별 사건 열람 불가)이고 source_url 은
# serviceKey 포함 API 엔드포인트라 둘 다 부적합 — _evidence_url 을 쓰면 official_url 이
# 최우선 반환돼 데이터셋 페이지가 나온다(초기 배선 버그). card_scaffold._official_admin/
# _official_recall_quality 의 canonical 링크와 동일하게 직접 구성한다:
#   admin  = 행정처분 개별 레코드 L1 (CCBAO01/getItem?dispsApplySeq=<ADM_DISPS_SEQ>)
#            — 라이브 검증됨(card_scaffold 주석 §5.2). seq 없으면 목록 L2.
#   recall = 회수·폐기 공표 목록 L2 (CCBAI01) — data.go.kr payload 에 건별 nedrug seq 가
#            없어 건별 L1 불가(브리프도 동일하게 목록 인덱스 사용).
MFDS_ADMIN_ACTION_INDEX_URL = "https://nedrug.mfds.go.kr/pbp/CCBAO01"
MFDS_RECALL_INDEX_URL = "https://nedrug.mfds.go.kr/pbp/CCBAI01"
EU_GMP_NCR_SEARCH_URL = (
    "https://eudragmdp.ema.europa.eu/inspections/gmpc/searchGMPNonCompliance.do"
)
MHRA_GMP_NCR_SEARCH_URL = (
    "https://cms.mhra.gov.uk/mhra/gmp?f%5B0%5D=gmp_compliance%3ANon%20Compliant"
)
# Health Canada 실사 DB 검색 페이지(사람이 볼 수 있는 화면). 건별 리포트카드 링크가 raw 에
# 없을 때만 쓰는 최후 폴백이다 -- MFDS 회수가 목록 인덱스로 degrade 하는 것과 같은 계층.
# ★수집기가 쓰는 controller/*.ashx 엔드포인트(JSON 응답)를 여기 적지 않는다: evidence_url 은
# "원문 확인" 링크라 사람이 열어 읽을 수 있어야 한다(MFDS 사고2 계열 -- API 엔드포인트가
# 조용히 evidence_url 로 승격되던 경로).
HC_INSPECTION_SEARCH_URL = "https://www.drug-inspections.canada.ca/gmp/"

_CFR_RE = re.compile(
    # "21 CFR (211.160(b))" 의 여는 괄호는 절 번호(N.N) 앞에서만 — "21 CFR (21 U.S.C. 360…" 을 "21 CFR 21" 로 읽지 않는다.
    r"\b21\s*C\.?\s?F\.?\s?R\.?\s*(?:§\s*)?(?:\((?=\d+\.\d))?(?:Parts?\s*(?=\d+\.\d))?(?:Part\s*)?\d+(?:\.\d+)?(?:\([a-z0-9]+\))*"
    # [2026-12-27] "211.100 (a)" — 띄어 쓴 첫 괄호도 조항 끝이다. 소문자 한두 자만("211.100 (1) …; (2) …" 같은
    # 나열 번호는 받지 않는다), 가림 표시 "(b)(4)"·"(b)(6)" 은 조항이 아니라 FDA 가림막이라 받지 않는다.
    r"(?:\s(?-i:\((?!b\)\s*\([46]\)(?!\s*[\]);,]))[a-z]{1,2}\))(?:\([a-z0-9]+\))*)?",
    re.I,
)
# [2026-12-27] "21 CFR 211.84(d)(1) and 211.84(d)(2)" — 앞의 "21 CFR" 을 이어받는 목록 항목. 뒤 항목을
# 버리던 것(경고서한 325건)을 읽는다. 항목은 앞 항목과 같은 부(part)의 절 번호만 — "211.84 and 100.5 mg"
# 같은 수를 조항으로 읽지 않는다(공개 경고서한의 목록 항목 39개는 모두 같은 부였다). 띄어 쓴 괄호는 _CFR_RE 와 같다.
_CFR_CONT_RE = re.compile(
    r"\s*(?:,\s*and|,\s*or|,|and|or|&)\s*(?:§\s*)?"
    r"((\d{1,4})\.\d+(?:\([a-z0-9]+\))*(?:\s(?-i:\((?!b\)\s*\([46]\)(?!\s*[\]);,]))[a-z]{1,2}\))(?:\([a-z0-9]+\))*)?)"
    r"(?!\d)(?!\.\d)(?!\s*CFR)",
    re.I,
)

# [FIND-1 M11] 법조항 추출 강화 -- 21 CFR 만 잡던 옛 `_extract_cfr_refs`(단일 패턴, `_CFR_RE`)를
# 21 U.S.C./FD&C Act section 까지 잡는 `_extract_us_legal_refs` 로 승격한다. `_CFR_RE`(21 CFR 단일
# 패턴)는 그대로 재사용 -- 매칭 로직을 다시 쓰지 않고 이 상위 함수 안 CFR pass 에 그대로 포함시켰다.
# 483(`_from_fda_483_observations`)·WL(`_from_warning_letter`) 양쪽 호출부 모두 이 함수로 교체.
#
# "21 CFR parts 210 and 211" 처럼 한 접두사 뒤에 번호 목록이 이어지는 형태는 각 항으로 전개한다.
# 전개 시도 중 흔한 함정: 목록 계속(continuation) 패턴이 탐욕적으로 다음 절의 무관한 숫자까지
# 삼킬 수 있다(예 "21 U.S.C. § 351(a)(2)(B) and 21 CFR parts 210 and 211" 에서 " and " 뒤의
# "21"이 "21 CFR" 의 시작인데 U.S.C. 목록의 다음 항으로 오인될 수 있음) -- 그래서 U.S.C./section
# 목록의 계속 절은 바로 뒤에 "CFR" 이 오면 소비하지 않도록 부정 전방탐색을 둔다.
_LIST_SEP = r"(?:,\s*and\s+|,\s*|and\s+)"  # "and"/","/", and " -- longest-alt-first
_CFR_PARTS_LIST_RE = re.compile(
    r"21\s*CFR\s*parts\s+(\d++(?!\.\d)(?:\s*" + _LIST_SEP + r"\d++(?!\.\d))*)", re.I
)
_USC_PREFIX_RE = re.compile(r"21\s*U\.S\.C\.\s*(?:§\s*){0,2}", re.I)
# 조항 번호 하나. [2026-12-27] 숫자 바로 뒤 글자(503A·503B·353a·360eee-1)를 버리면 다른 조항이 된다
# (503A 와 503B 는 서로 다른 요건) — 붙은 글자 1~3자와 그 뒤 "-1" 까지 번호다. 서수(1st·2nd)와 띄어쓰기가 빠진 낱말("510of the")은 아니다.
_NUM = r"\d++(?:(?!(?:st|nd|rd|th|of|or|an|and|as|at|to|in|by|if|is|on|the|for)\b)[A-Za-z]{1,3}+(?![A-Za-z])(?:-\d++)?)?+(?:\([a-zA-Z0-9]+\))*+"
_NUM_FIND_RE = re.compile(r"\d+(?:(?!(?:st|nd|rd|th|of|or|an|and|as|at|to|in|by|if|is|on|the|for)\b)[A-Za-z]{1,3}(?![A-Za-z])(?:-\d+)?)?(?:\([a-zA-Z0-9]+\))*")
# NOTE: `\d++` (possessive) not `\d+` -- a plain greedy `\d+` can backtrack to a
# shorter digit run (e.g. "21" -> "2") purely to *satisfy* the trailing
# `(?!\s*CFR)` negative lookahead, which defeats the guard it's there for
# (observed live on "... and 21 CFR parts 210 ..." matching a phantom "2").
# Possessive quantifiers (Python 3.11+) forbid that backtrack.
_USC_RE = re.compile(
    r"21\s*U\.S\.C\.\s*(?:§\s*){0,2}" + _NUM + r"(?!\s*CFR)"   # [2026-12-27] "21 U.S.C. §§ 331(a) and 352(o)" — 복수 표기 §§
    r"(?:\s*(?:" + _LIST_SEP + r"|,?\s*or\s+|,?\s*&\s*)§?\s*" + _NUM + r"(?!\s*(?:CFR|U\.\s?S\.\s?C)))*",   # "… and 21 U.S.C. § 352" 의 21 은 항목이 아니다 · "353a or 353b" · "352(n), 321(n), & 331(a)"
    re.I,
)
# [2026-12-27] "21 CFR" 없이 괄호에 든 GMP 조항 — "(211.160(b))"·"(211.100)". 210·211·212 부만, 괄호가 조항 하나를
# 온전히 감쌀 때만 읽는다(다른 수와 섞이지 않게).
_CFR_BARE_RE = re.compile(r"(?<![\w.§])\((21[012]\.\d+(?:\([a-z0-9]+\))*)\)")
# [2026-12-27] "section 21 U.S.C. …" 의 21 은 법전 번호다(U.S.C. pass 가 따로 읽는다).
_NOT_CODE = r"(?!\s*(?:CFR|U\.\s?S\.\s?C))"
_SECTION_RE = re.compile(
    r"sections?\s+" + _NUM + _NOT_CODE
    + r"(?:\s*" + _LIST_SEP + _NUM + _NOT_CODE + r")*",
    re.I,
)
# [2026-12-27] 법 조항이 아닌 section — 절차서·의정서·동의서·이 편지의 절 번호(“section 6.4.11 of SOP”,
# “Section 18.2 of the protocol”, “Section 2.A. of this letter”, “Section 1 of the informed consent form”).
# 뒤에 하위 번호(.4 · .A.)가 이어지거나, 괄호·글자 없는 한두 자리 번호인데 가까이에 법(Act·U.S.C.) 이름이
# 없으면 조항이 아니다. FTC 법 “section 19(b)”·“section 5 of the FTC Act” 같은 다른 법 조항은 남는다.
_SECTION_SUBNUM_RE = re.compile(r"\.(?:\d|[A-Za-z]\b)")
# "section 310.305 of title 21, Code of Federal Regulations" · "section 310.305 of 21 CFR"(붙여 쓴 "of21 CFR" 도)는
# 21 CFR 310.305 다(절 번호로 버리지 않는다).
_SECTION_TITLE21_RE = re.compile(r"\.(\d+(?:\([a-z0-9]+\))*)\s+of\s*(?:title\s+21\b|21\s*C\.?\s?F\.?\s?R\b)", re.I)
# "21 CFR 312.2 (…). Section 312.2(b)(1) provides …" — 바로 앞에 같은 부의 21 CFR 인용이 있으면 CFR 절이다.
_SECTION_CFR_SUB_RE = re.compile(r"\.(\d+(?:\([a-z0-9]+\))*)")
_SECTION_LAW_NEAR_RE = re.compile(r"\bAct\b|U\.\s?S\.\s?C|\bFTC\b|\bCFR\b")
# [2026-12-27] 권고 문장의 211.34 — “you should engage a consultant qualified as set forth in 21 CFR 211.34”
# 는 위반 조항이 아니라 컨설턴트 자격의 출처다(경고서한 410건). 컨설턴트를 권하지 않는 문장의 211.34 는 남긴다.
# 판정: 문장에 consultant 가 있고 권하는 말(recommend·engage·retain·hire·set forth in)이 있으면 권고다.
# “Because you failed to correct repeat violations, we strongly recommend engaging a consultant …” 도 권고다.
_CONSULTANT_ADVICE_RE = re.compile(
    r"(?i)\bconsultant.*\b(?:recommend\w*|engag\w*|retain\w*|hire|set\s+forth\s+in)\b"
    r"|\b(?:recommend\w*|engag\w*|retain\w*|hire|set\s+forth\s+in)\b.*\bconsultant"
)


def _sentence_around(text: str, start: int, end: int) -> str:
    s = max(text.rfind(". ", 0, start), text.rfind("\n", 0, start))
    e_candidates = [i for i in (text.find(". ", end), text.find("\n", end)) if i != -1]
    e = min(e_candidates) if e_candidates else len(text)
    return text[s + 1:e]


def _is_consultant_advice(text: str, start: int, end: int) -> bool:
    sent = _sentence_around(text, start, end)
    return bool(_CONSULTANT_ADVICE_RE.search(sent))


def _is_document_section(text: str, item_end: int, number: str) -> bool:
    if _SECTION_SUBNUM_RE.match(text, item_end):
        return True
    if re.fullmatch(r"\d{1,2}", number):
        return not _SECTION_LAW_NEAR_RE.search(text, item_end, item_end + 80)
    return False


def _norm_cfr(ref: str) -> str:
    ref = re.sub(r"\s+", " ", ref).strip()
    ref = re.sub(r"(?i)^21 ?C\.? ?F\.? ?R\.? ?(?:§ ?)?\(?(?:parts ?(?=\d+\.\d))?(?:part ?)?",
                 lambda m: "21 CFR Part " if re.search(r"(?i)part\b", m.group(0)) else "21 CFR ", ref)
    return re.sub(r" \(", "(", ref)


# [2026-12-27] 옛 483 OCR 의 글자 오독 — 조항을 읽을 때만 고친다(본문은 그대로). 길이를 바꾸지 않는다(위치 계산 보존).
#  · 503B(a) 뒤 괄호의 "l0"·"I0"·"lO"·"IO"·"1O" 는 (10) 이다. 503B(a) 의 항은 (1)~(11) 뿐이라 이 자리로만 좁힌다
#    (다른 조항의 진짜 (I)·(l) 항은 건드리지 않는다). 21 U.S.C. 353b(a) 도 같은 항이다.
#  · "section 50 3B(a)" · "section 5 03B(a)" 처럼 번호 가운데가 띄어진 FD&C 조항(합쳐 세 자리 + 글자 + 괄호)은 붙인다.
_OCR_503B_A_TEN_RE = re.compile(r"(?:(?<=503B\(a\)\()|(?<=353b\(a\)\())(?!10\))[lI1t][0Oo](?=\))", re.I)
#  · 같은 자리의 "(S)" 는 (5), 503B(a)(10) 뒤 "(8)" 은 (B) 다(503B(a)(10) 의 아래 항은 (A)·(B) 뿐).
_OCR_503B_A_FIVE_RE = re.compile(r"(?:(?<=503B\(a\)\()|(?<=353b\(a\)\())S(?=\))")
_OCR_503B_A10_B_RE = re.compile(r"(?:(?<=503B\(a\)\(10\)\()|(?<=353b\(a\)\(10\)\())8(?=\))")
_OCR_SPLIT_SECTION_RE = re.compile(r"\b(sections?)(\s+)(\d{1,2}) (\d{1,2})([A-Za-z]\()", re.I)


def _ocr_fix_legal_refs(text: str) -> str:
    text = _OCR_503B_A_TEN_RE.sub("10", text)
    text = _OCR_503B_A_FIVE_RE.sub("5", text)
    text = _OCR_503B_A10_B_RE.sub("B", text)

    def _join(m: re.Match) -> str:
        if len(m.group(3) + m.group(4)) != 3:
            return m.group(0)
        return m.group(1) + m.group(2) + " " + m.group(3) + m.group(4) + m.group(5)
    return _OCR_SPLIT_SECTION_RE.sub(_join, text)


# [2026-12-27] 읽어 낸 조항 한 개의 꼴 맞춤(본문은 그대로).
#  · U.S.C. 번호 뒤 글자는 소문자(미국 법전 표기 — 355G → 355g · 356C → 356c). FD&C 조항(section 503B)은 대문자 그대로.
#  · "(bX2XA)" — OCR 이 ")(" 를 X 로 읽었다 → (b)(2)(A)
#  · "section 503(B)(d)(2)" — 503(b) 에는 (d) 항이 없다. 대문자 괄호 뒤에 다시 괄호가 오면 503B(d)(2)
#  · "(0)" — 법 조항의 항은 0 이 아니다(“section 502(o) … (21 U.S.C. § 352(0))”) → (o)
_REF_USC_UPPER_RE = re.compile(r"^(21 U\.S\.C\. § \d+)([A-Z]+)")
_REF_OCR_X_RE = re.compile(r"\(([a-z])X(\d{1,2})X([A-Z])\)")
_REF_503_PAREN_LETTER_RE = re.compile(r"^section 503\(([AB])\)(?=\()")


def _normalize_ref(ref: str) -> str:
    ref = _REF_USC_UPPER_RE.sub(lambda m: m.group(1) + m.group(2).lower(), ref)
    ref = _REF_OCR_X_RE.sub(r"(\1)(\2)(\3)", ref)
    ref = _REF_503_PAREN_LETTER_RE.sub(r"section 503\1", ref)
    if ref.startswith(("section ", "21 U.S.C.")):
        ref = ref.replace("(0)", "(o)")
    return ref


def _extract_us_legal_refs(text: str) -> list[str]:
    """Extract+normalize+dedupe 21 CFR / 21 U.S.C. / FD&C Act section references.

    List forms ("21 CFR parts 210 and 211", "sections 301(a), 301(d)",
    "21 CFR 211.84(d)(1) and 211.84(d)(2)") are expanded into one ref per item.

    """
    haystack = _ocr_fix_legal_refs(text or "")
    seen: set[str] = set()
    refs: list[str] = []
    consumed: list[tuple[int, int]] = []

    def _add(ref: str) -> None:
        ref = _normalize_ref(ref)
        key = ref.lower()
        if key not in seen:
            seen.add(key)
            refs.append(ref)

    def _overlaps(span: tuple[int, int]) -> bool:
        start, end = span
        return any(not (end <= s or start >= e) for s, e in consumed)

    for match in _CFR_PARTS_LIST_RE.finditer(haystack):
        consumed.append(match.span())
        for number in re.findall(r"\d+", match.group(1)):
            _add(f"21 CFR {number}")

    for match in _CFR_RE.finditer(haystack):
        if _overlaps(match.span()):
            continue
        ref = _norm_cfr(match.group(0))
        items = [(ref, match.start(), match.end())]
        if "." in ref:
            head_part = re.search(r"(\d+)\.", ref).group(1)
            pos = match.end()
            while True:
                cont = _CFR_CONT_RE.match(haystack, pos)
                if not cont or cont.group(2) != head_part:
                    break
                items.append((_norm_cfr("21 CFR " + cont.group(1)), cont.start(1), cont.end(1)))
                pos = cont.end()
        for item, s, e in items:
            if item.startswith("21 CFR 211.34") and _is_consultant_advice(haystack, s, e):
                continue
            _add(item)

    for match in _CFR_BARE_RE.finditer(haystack):
        if not _overlaps(match.span()):
            _add("21 CFR " + match.group(1))

    for match in _USC_RE.finditer(haystack):
        consumed.append(match.span())
        prefix = _USC_PREFIX_RE.match(match.group(0))
        body = match.group(0)[prefix.end():] if prefix else match.group(0)
        for number in _NUM_FIND_RE.findall(body):
            _add(f"21 U.S.C. § {number}")

    for match in _SECTION_RE.finditer(haystack):
        if _overlaps(match.span()):
            continue
        consumed.append(match.span())
        base = match.start()
        for item in _NUM_FIND_RE.finditer(match.group(0)):
            number = item.group(0)
            title21 = _SECTION_TITLE21_RE.match(haystack, base + item.end())
            if title21 and number.isdigit():
                _add(f"21 CFR {number}.{title21.group(1)}")   # "section 310.305 of title 21, CFR"
                continue
            cfr_sub = _SECTION_CFR_SUB_RE.match(haystack, base + item.end())
            if (cfr_sub and re.fullmatch(r"\d{2,4}", number)
                    and re.search(r"21\s*CFR\s*(?:§\s*)?" + number + r"\.", haystack[max(0, base - 300):base])):
                _add(f"21 CFR {number}.{cfr_sub.group(1)}")   # "… 21 CFR 312.2 … Section 312.2(b)(1) provides"
                continue
            if re.match(r"\d{1,2}[A-Za-z]", number):
                continue   # "section 2c"·"sub section 3B" — 한두 자리 번호에 글자가 붙은 것은 문서 절 번호다
            if _is_document_section(haystack, base + item.end(), number):
                continue
            _add(f"section {number}")

    return refs


# [2026-12-27] 서한 블록을 지적으로 내보낼지 가리는 게이트(_wl_block_is_regulatory)의 "조항처럼 생긴 것이
# 있는가" 판정은 조항 추출을 고치기 전 그대로 둔다 — 새로 읽는 꼴(§·C.F.R.·괄호만 쓴 조항)이나 빼는 문맥
# (권고 문장·절차서 절)이 게이트에 닿으면 서한 나누기가 바뀌고 글 번호(finding_id)가 흔들린다.
# 옛 판정은 "옛 추출 결과가 비어 있지 않은가"였다. 옛 추출의 네 갈래(parts 목록·CFR·U.S.C.·section)는
# 맞기만 하면 반드시 조항 하나를 냈으므로, 네 식 가운데 하나라도 맞는가와 같다. 식은 옛 코드 그대로다.
_LEGACY_LIST_SEP = r"(?:,\s*and\s+|,\s*|and\s+)"
_LEGACY_CFR_PARTS_LIST_RE = re.compile(
    r"21\s*CFR\s*parts\s+(\d+(?:\s*" + _LEGACY_LIST_SEP + r"\d+)*)", re.I
)
_LEGACY_CFR_RE = re.compile(r"\b21\s*CFR\s*(?:Part\s*)?\d+(?:\.\d+)?(?:\([a-z0-9]+\))*", re.I)
_LEGACY_USC_RE = re.compile(
    r"21\s*U\.S\.C\.\s*§?\s*\d++(?:\([a-zA-Z0-9]+\))*+(?!\s*CFR)"
    r"(?:\s*" + _LEGACY_LIST_SEP + r"§?\s*\d++(?:\([a-zA-Z0-9]+\))*+(?!\s*CFR))*",
    re.I,
)
_LEGACY_SECTION_RE = re.compile(
    r"sections?\s+\d++(?:\([a-zA-Z0-9]+\))*+(?!\s*CFR)"
    r"(?:\s*" + _LEGACY_LIST_SEP + r"\d++(?:\([a-zA-Z0-9]+\))*+(?!\s*CFR))*",
    re.I,
)


def _legacy_has_legal_ref(text: str) -> bool:
    t = text or ""
    return any(rx.search(t) for rx in (_LEGACY_CFR_PARTS_LIST_RE, _LEGACY_CFR_RE, _LEGACY_USC_RE, _LEGACY_SECTION_RE))


def findings_from_raw_signal(raw_signal: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract deterministic v0 findings from one grm-raw-signal/v1 record."""
    findings, _report = findings_from_raw_signal_with_report(raw_signal)
    return findings


def findings_from_raw_signal_with_report(
    raw_signal: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extract findings plus a diagnostic report distinguishing "nothing to
    extract" from "extracted but dropped as invalid/duplicate".

    Report keys: extracted (attempts before dedupe/validation), kept,
    dropped_invalid, dropped_duplicate_text, invalid_errors (deduped, sorted
    validate_finding error strings).
    """
    if gf.validate_raw_signal(raw_signal):
        return [], _empty_extraction_report()

    raw = _json_object(raw_signal.get("raw_json"))
    row = _json_object(raw_signal.get("row_json"))
    if not raw:
        return [], _empty_extraction_report()

    signal = _raw_signal_with_firm_fallback(raw_signal, raw, row)
    findings: list[dict[str, Any]] = []
    findings.extend(_from_fda_483_observations(signal, raw, row))
    findings.extend(_from_mfds_gmp(signal, raw, row))
    findings.extend(_from_mfds_admin_action(signal, raw, row))
    findings.extend(_from_mfds_recall(signal, raw, row))
    findings.extend(_from_warning_letter(signal, raw, row))
    # WHOPIR(WHO 공개 실사보고서)은 여기에 없다 — 지적을 싣지 않는 문서다(근거는 아래
    # `_from_whopir` 제거 주석). 다시 배선하기 전에 그 주석을 먼저 읽을 것.
    findings.extend(_from_eu_gmp_ncr(signal, raw, row))
    # EU NCR 행은 MHRA 추출기를 건너뛴다 -- EU 쪽이 ncr_additional 을 덧붙이므로 두 추출기 결과가
    # 더는 같은 본문이 아니고, 건너뛰지 않으면 한 NCR 이 finding 2건이 된다(MHRA 로직은 불변).
    if _compact(signal.get("source")) != SOURCE_EU_GMP_NCR:
        findings.extend(_from_mhra_gmp_ncr(signal, raw, row))
    findings.extend(_from_hc_inspection(signal, raw, row))
    return _dedupe_valid_findings_with_report(findings)


def _empty_extraction_report() -> dict[str, Any]:
    return {
        "extracted": 0,
        "kept": 0,
        "dropped_invalid": 0,
        "dropped_duplicate_text": 0,
        "invalid_errors": [],
    }


def _from_fda_483_observations(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    return [finding for finding, _ordinal, _detail in _fda_483_observation_rows(raw_signal, raw, row)]


# [483 추출 수리 2026-11-12] 관찰 하나가 행이 되기 전에 거르는 두 가지.
# (1) 주석란 잡문 — 483 뒷면 주석란·업체 회신문이 관찰처럼 잘려 들어온 것. 표제 **첫머리**가 이
#     문구일 때만 잡문이다(실측: "Not annotated *DATES OF INSPECTION…", "Promised to correct within
#     24 weeks.", "on the FDA 483 dated 03/07/2014 and", "response: Advanced Care Infusion will…").
#     "AMENDMENT 1" 은 넣지 않는다 — 정상 표제 끝에 쪽 꼬리말로 붙은 실측(270자 표제)이 있다.
# [OCR 변형 흡수 2026-11-13] 스캔본은 글자를 바꾸고(`Repolted`) 공백을 흘린다. 실측 77380:
# "Repolted corrected not verified." 가 위 정확일치를 빠져나가 ok 로 남았다(같은 문서의
# "Promised to correct." 는 잡혔다). 머리 고정 + 꼬리 어휘(corrected / to correct) 요구라 산문 표제는 안 걸린다.
_FDA483_ANNOTATION_TITLE_RE = re.compile(
    r"^\W*(?:not\s*annot\w*|prom\w{2,5}d\s*to\s*correct|rep\w{2,6}d\s*corrected|corrected\s+not\s+verified"
    r"|response\s*:|on\s+the\s+fda\s+483\s+dated)",
    re.I,
)
# 상세가 실사일 꼬리말로 시작 — 표제가 조각일 때만 잡문으로 본다(정상 표제 + 꼬리말 상세는 실측
# 10건이 진짜 관찰이라 지우면 안 된다).
_FDA483_DATES_FOOTER_DETAIL_RE = re.compile(r"^\W*dates\s+of\s+inspection", re.I)
# (2) 조각 표제 — 30자 미만이면서 두 글자 이상 영단어가 3개 미만('.', 'A.', 'for details.', ', above.').
_FDA483_FRAGMENT_MAX_LEN = 30
_FDA483_WORD_RE = re.compile(r"[A-Za-z]{2,}")
# 표제를 잃은 진짜 관찰을 상세 첫 문장으로 되살릴 때 걷어 낼 머리(반복 적용).
_FDA483_DETAIL_LEAD_RES = (
    re.compile(r"^[\s.…,;:]+"),
    re.compile(r"^\(\s*repeat\s+observation\s*\)\s*", re.I),
    re.compile(r"^(?:[A-Za-z]|\d{1,2}[A-Za-z]?|[ivxIVX]{1,4})[.)]\s+"),
    re.compile(r"^\((?:[A-Za-z]|\d{1,2}|[ivxIVX]{1,4})\)\s+"),
)
_FDA483_RETITLE_MIN_LEN = 30
_FDA483_RETITLE_MIN_WORDS = 3


# [11-26] 표제에 **쪽 머리말 양식 라벨**이 섞인 꼴 — 관찰 표제가 쪽 맨 아래에 걸려 다음 쪽 머리말
# 값 줄(수신인·주소)부터 표제로 잡힌 것(실측 11-26 backfill 유입 4행: `<수신인 이름>, Vice President …
# CITY, STATE, ZIP CODE, COUNTRY … TYPE ESTABLISHMENT INSPECTED …`). 수집기 쪽 원인은 고쳤지만
# (collect_fda_483._is_page_header_value_line) 판독이 깨진 스캔·다른 쪽 순서로 다시 들어와도 findings 로
# **공개되지 않게** 여기서 막는다. 라벨은 대문자 고정 — 산문 표제는 이 낱말을 대문자로 쓰지 않는다.
# 깨진 판독(`ZIP COOE`·`ESTABUSHMENT`)도 받도록 낱말 머리만 본다.
_FDA483_FORM_HEADER_LEAK_RE = re.compile(
    r"(?-i:CITY,\s*STATE"
    # 판독 깨짐(실측 69958): `1i'PE ESTAllUSHMENT`·`FE/NUMBER`·`FElNUMBER`·`FE NUMBER`·`STREET AOORESS`
    r"|\S{0,2}[YP]PE\s+(?:OF\s+)?EST[A-Za-z!|.~]{4,10}\s+[I1l|]?NSPEC"
    r"|NAME\s+AND\s+TITLE\s+OF\s+INDI"
    r"|DISTRICT\s+(?:OFFICE\s+)?ADDRESS"
    r"|STREET\s+A[DO0]{2}RESS"
    r"|DATE\([S$]\)\s*OF\s*INS[A-Za-z~!|.]{0,8}"
    r"|\bFE[I1l/]?\s*NUMBER\b)")


def _fda483_is_form_header_leak(deficiency: str) -> bool:
    """머리말 라벨이 **첫 문장이 끝나기 전에** 나오면 혼입이다 — 머리말 블록은 표제 앞에 온다.
    정상 표제 **뒤**에 붙은 쪽 꼬리 잡음(`… not established. AMENDMENT 1 EMPLOYEE(S) SIGNATURE`)은
    진짜 관찰이라 여기서 지우지 않는다(서명란 낱말은 아예 보지 않는다)."""
    d = deficiency or ""
    m = _FDA483_FORM_HEADER_LEAK_RE.search(d)
    if not m:
        return False
    end = d.find(". ")
    return end == -1 or m.start() < end


# [12-24] 표제 **앞**에 쪽 머리말이 붙은 진짜 관찰 문장을 되살린다 — 지우지 않는다.
# 11-26 수집기 수리(`collect_fda_483.strip_leaked_header_prefix`)는 새로 수집하는 문서만 고쳤고, 여기 그물은
# 혼입 표제를 통째로 버렸다. 그래서 수리 전에 저장된 raw 를 다시 뽑으면(백필) 머리말 뒤의 진짜 문장
# (실측 120924·155471·167493·161553 …)이 영영 돌아오지 못했다. 같은 규칙을 이 순수 층으로 옮겨(수집기는 이쪽을
# 부른다) 두 길이 갈라지지 않게 한다. 확신이 없으면 원본을 돌려주고, 그러면 아래 그물이 종전대로 버린다.
# 걷어 내는 것은 머리말뿐이다 — 문장 글자는 하나도 고치거나 줄이지 않는다(결과는 항상 원문의 꼬리).
_FDA483_SENTENCE_HEAD_RE = re.compile(r"(?<![A-Za-z])[A-Z][a-z]+(?:[ ,]+[a-z]{2,}){3}")


def _fda483_est_words(text: str) -> list[str]:
    return [w[:-1] if w.endswith("s") and len(w) > 3 else w
            for w in re.findall(r"[a-z]+", (text or "").lower())]


# [12-28] 라벨은 이미 걷혔는데 **값**(주소·실사일·시설 유형)만 표제 앞에 남은 꼴. 라벨이 없어 위 그물이 못 본다
# (실측 공개분: 196262 `Jecheon, … 27159, Korea (…) | Sterile Drug Manufacturer Procedures designed…` ·
# 93052 `Producer of Ster ile and Non- Steri l e Dr uq Products Procedures designed…` · 79291).
# 시설 유형 값은 낱말이 정해져 있으므로, 글자만 모아(띄어쓰기 깨짐 흡수) **전부** 이 낱말로 풀릴 때만 값으로 본다.
_FDA483_EST_VOCAB = (
    r"(?:nonsterile|sterile|non|and|or|drugs?|dru[gq]|products?|pharmaceuticals?|human|animal|veterinary|finished|dosage"
    r"|forms?|active|ingredients?|api|medical|devices?|biologics?|biological|homeopathic|rx|otc|substances?"
    r"|intermediates?|contract|bulk|licensed|antigen|components?|for|ivds?|own|label)")
_FDA483_EST_VALUE_RE = re.compile(
    r"(?:" + _FDA483_EST_VOCAB + r"*(?:manufacturer(?:forivds?)?|outsourcingfacility)"
    r"|producerof" + _FDA483_EST_VOCAB + r"+|repackerrelabeler|repacker|relabeler)")
_FDA483_EST_PRODUCER_RE = re.compile(r"producerof")
_FDA483_VALUE_EVIDENCE_RE = re.compile(
    r"\b\d{5}(?:-\d{4})?\b|\d{1,2}/\d{1,2}/\d{2,4}|\b\d{10}\b|\|"
    r"|^\W*\d{1,5}(?:-\d+)?\s+(?:\S+\s+){1,6}(?:Dr|St|Ave|Rd|Blvd|Ln|Lane|Drive|Street|Avenue|Road|Way|Pkwy)\b"
    r"|\bA[DO0]{2}RESS\b|\bEST[A-Z0-9]{6,}\b")
_FDA483_VALUE_HEAD_MAX = 260


def fda483_is_est_value(text: str) -> bool:
    """글 전체가 양식의 `시설 유형` 값인가(`API Manufacturer`·`Pr o d uce r o f St e r i l e … Dr u g Pr o d ucts`)."""
    t = (text or "").strip()
    return len(t) <= 90 and t[:1].isupper() and bool(
        _FDA483_EST_VALUE_RE.fullmatch(re.sub(r"[^a-z]", "", t.lower())))


def _fda483_strip_value_head(d: str) -> str:
    """표제 앞에 남은 머리말 **값**을 걷어낸 표제. 확신이 없으면 원본(결과는 언제나 원문의 꼬리).

    문장 머리 앞이 `[주소·날짜 …] <시설 유형>` 일 때만 걷는다. 시설 유형만 있을 때는 `Producer of …` 이거나
    낱말이 넷 이상일 때만 걷는다 — `Contract Manufacturer Quality agreements are not …` 같은 진짜 문장을
    자르지 않으려고다(짧은 값은 줄이 살아 있는 수집기가 줄 단위로 걷는다)."""
    for m in _FDA483_SENTENCE_HEAD_RE.finditer(d, 0, _FDA483_VALUE_HEAD_MAX):
        pre = d[:m.start()].strip()
        if not pre:
            return d
        if re.search(r"[.?!]\s+[A-Z][a-z]+ [a-z]", pre):
            return d                                       # 앞에 이미 다른 문장이 있다
        words = [w for w in re.finditer(r"\S+", pre)]
        for w in words:                                    # 가장 긴 시설 유형 꼬리
            tail = pre[w.start():]
            if not fda483_is_est_value(tail):
                continue
            head = pre[:w.start()]
            if head.strip():
                ok = bool(_FDA483_VALUE_EVIDENCE_RE.search(head))
            else:
                ok = bool(_FDA483_EST_PRODUCER_RE.match(re.sub(r"[^a-z]", "", tail.lower()))) or len(tail.split()) >= 4
            out = d[m.start():].strip()
            return out if ok and len(out) >= 30 else d
    return d


def strip_leaked_header_prefix(deficiency: str, est_hint: str = "") -> str:
    """혼입 표제에서 머리말 앞부분을 걷어낸 표제(순수 함수). 혼입이 아니거나 확신이 없으면 원본."""
    d = deficiency or ""
    if not _fda483_is_form_header_leak(d):
        return _fda483_strip_value_head(d)
    end = d.find(". ")
    labels = [m for m in _FDA483_FORM_HEADER_LEAK_RE.finditer(d) if end == -1 or m.start() < end]
    if not labels:
        return d
    rest = d[labels[-1].end():]
    rest = re.sub(r"^[A-Z!|]*\s*", "", rest)          # 라벨 낱말 꼬리(`INSPEC|TED`)
    hint = set(_fda483_est_words(est_hint))
    m = None
    for cand in _FDA483_SENTENCE_HEAD_RE.finditer(rest):
        head = _fda483_est_words(cand.group(0))[:2]
        if hint and head and all(w in hint for w in head):
            continue                                       # 시설 유형 값(`Manufacturer of sterile …`)
        m = cand
        break
    if not m:
        return d
    out = rest[m.start():].strip()
    if len(out) < 30 or _fda483_is_form_header_leak(out):
        return d
    return out


def _fda483_is_annotation(deficiency: str) -> bool:
    return bool(_FDA483_ANNOTATION_TITLE_RE.search(deficiency or ""))


def _fda483_is_fragment_title(deficiency: str) -> bool:
    d = (deficiency or "").strip()
    return len(d) < _FDA483_FRAGMENT_MAX_LEN and len(_FDA483_WORD_RE.findall(d)) < 3


def _fda483_has_lost_title(deficiency: str) -> bool:
    """제목이 통째로 사라진 꼴('.'·'A.'·'l , .') — 두 글자 이상 영단어가 하나도 없다.

    상호참조 꼬리('for details.'·', above.')는 여기 들지 않는다 — 그쪽은 다른 관찰 본문 속
    "refer to OBSERVATION N for details" 에서 잘린 하위 항목이라 표제를 되살릴 대상이 아니다
    (실측 182460 관찰 3 "c) CAPA…" 는 관찰 1 의 하위 항목)."""
    return not _FDA483_WORD_RE.search(deficiency or "")


def _fda483_first_sentence(text: str) -> tuple[str, str]:
    """`collect_fda_483._first_sentence` 와 같은 규칙(그 모듈은 네트워크 의존이 있어 이 순수 층에서
    import 하지 않는다). 문장 경계가 없으면 전체가 표제다."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return "", ""
    m = re.search(r"(?<=[.!?])\s+", t)
    if m:
        return t[:m.start()].strip(), t[m.end():].strip()
    return t, ""


# [재표제화 표 가드 2026-11-13] 상세 첫 문장이 문장부호 없이 표(안정성 시험 등)를 지나면 표 찌꺼기가
# 표제가 된다(실측 163754 40e4d18d: "Both batches were not manufactured under Month/Stability
# Condition Initial Release % % 1 M Accelerated % …"). 표 신호가 있으면 대체하지 않고 종전대로 둔다
# (조각 표제 그대로 -> 분류기 fragment, 숨김 쪽이 잡음 공개보다 낫다).
_FDA483_LONE_PERCENT_RE = re.compile(r"(?:^|\s)%(?=\s|$)")
_FDA483_TABLE_CELL_RE = re.compile(r"\b\d+\s*M\s+(?:Accelerated|Long)\b|\bMonth/Stability\b", re.I)


def _fda483_looks_like_table(text: str) -> bool:
    t = text or ""
    if len(_FDA483_LONE_PERCENT_RE.findall(t)) >= 2 or _FDA483_TABLE_CELL_RE.search(t):
        return True
    tokens = t.split()
    if len(tokens) >= 8:
        numeric = sum(1 for tok in tokens if not re.search(r"[A-Za-z]{2,}", tok))
        if numeric >= 6 and numeric / len(tokens) >= 0.3:
            return True
    return False


def _fda483_title_from_detail(detail: str) -> tuple[str, str] | None:
    """상세 첫 문장을 표제로(머리의 `.`·`...`·`(REPEAT OBSERVATION)`·열거자 `A.` `a)` 를 걷고).
    표제가 30자 이상·영단어 3개 이상일 때만 (표제, 나머지 상세), 아니면 None(종전대로 둔다).
    표제 + 나머지 = 원 상세 — 자르지 않는다."""
    t = re.sub(r"\s+", " ", detail or "").strip()
    while True:
        before = t
        for lead_re in _FDA483_DETAIL_LEAD_RES:
            t = lead_re.sub("", t, count=1)
        if t == before:
            break
    title, rest = _fda483_first_sentence(t)
    if _fda483_looks_like_table(title):
        return None
    if len(title) < _FDA483_RETITLE_MIN_LEN or len(_FDA483_WORD_RE.findall(title)) < _FDA483_RETITLE_MIN_WORDS:
        return None
    return title, rest


# [단독 조각 대체 2026-11-13] 같은 조각 표제가 문서에 **한 번만** 나오는 관찰. 11-13 손 SQL(B 43행 +
# 복원 2행, _ops/reports/GRM_483단독조각_적용_sql_2026-11-13.sql · GRM_483복원2행_단독조각_sql_2026-11-13.sql)
# 의 규칙을 그대로 옮겼다 — 같은 규칙이어야 다음 재추출이 손으로 넣은 행과 같은 finding_id 를 낸다.
# 머리 스트립 5단(각 1회, 이 순서): 기호 전반 · 한 글자+비단어 머리(`I ' Laboratory`) · `Specifically,`
# (+열거자) · 열거자 `A.` `a)` `iv.` · 남은 기호. #1614 경로(`_FDA483_DETAIL_LEAD_RES`)와 다르다 —
# 그쪽은 이미 나간 id 를 지키려고 손대지 않는다.
_FDA483_SOLO_LEAD_RES = (
    re.compile(r"^[^A-Za-z0-9(\[]+"),
    re.compile(r"^[A-Za-z]\W+(?=[A-Z][a-z])"),
    re.compile(r"^Specifically,\s*(?:\(?[A-Za-z0-9]{1,3}[.)]+\s+)?"),
    re.compile(r"^(?:[A-Za-z]|\d{1,2}[A-Za-z]?|[ivxIVX]{1,4})[.)]\s+"),
    re.compile(r"^[^A-Za-z0-9(\[]+"),
)
# ① 대체 표제는 대문자로 시작해야 한다(소문자 시작은 문장 중간 — ④ 이거나 애매. 숫자·`(` 시작은
# 실측이 주소·실사일 꼬리말 `1'11 3000203232 4001 McEwen Rd` · 하위 항목 `(B) …` 뿐이었다).
_FDA483_SOLO_TITLE_START_RE = re.compile(r"^[A-Z]")
# ④ 표제가 문장 중간에서 끊긴 꼴("There is a." · "ISO 5 classified areas were." · "Failure to operate.")
# — 상세가 소문자로 이어지면 둘을 잇는다. 끊김의 증거는 **끝 낱말**이다: 관사·be 동사·전치사·접속사
# 이거나 `to + 동사`. "Risk analysis is inadequate." · "Batch records are inadequate." 같은 완결 짧은
# 표제(11-13 ② — 표제 유지가 결정)는 끝 낱말이 내용어라 잇지 않는다.
# 끝 마침표는 버리되 `no.`(번호 약어 — 상세가 숫자로 이어진다)는 둔다.
_FDA483_CUT_TITLE_RE = re.compile(
    r"(?:\b(?:a|an|the|is|are|was|were|be|been|not|no|to|of|for|and|or|with|by|that)"
    r"|\bto\s+[a-z]+)\.$"
)
_FDA483_CUT_TITLE_ABBREV_RE = re.compile(r"(?<=\s)no\.$")
# "Specifically, accuracy." + "accuracy calculations…" 처럼 상세와 겹치는 머리는 이으면 어색하다(11-13 제외분).
_FDA483_CUT_TITLE_SKIP_RE = re.compile(r"^\W*specifically\b", re.I)
# 표제가 상호참조 꼬리('… for details.' · ', above.')면 다른 관찰의 하위 항목이다 — 되살리지 않는다
# (`_fda483_has_lost_title` 와 같은 판단. 실측 171873 '.2 for details.').
_FDA483_CROSS_REF_TAIL_RE = re.compile(r"(?:for\s+details|above)\W*$", re.I)
# 대체 표제가 되면 안 되는 것(실측 전수 138 후보 중 잡문):
#   483 양식 꼬리말 — "Flo res, Investi gator 02/08/2024 REVERSE" · "s'EE:REVE,RSE" · "TYPE STABUSHMENT
#   INSPECTED" · "HEALTH AND HUMAN SERVICES FOOD:AND DRUG…"(OCR 변형이라 글자 사이 비단어 허용).
#   'investigator'·'Food and Drug Administration' 은 정상 표제에도 나와(임상시험 483) 넣지 않는다.
#   업체 회신문(1인칭 `our`) — "Triad Group will review our Procedure…".
#   면담 진술(`stated`) — "TJW stated that…" · "The Associate Director … stated they…"(증거 서술이지 관찰 표제가 아니다).
#   이어지는 문장(접속어 시작) — "These events along with…" · "For example, …" · "In addition, …".
#   약어 마침표에서 끊긴 첫 문장 — "… (e.g." · "(Rm.".
_FDA483_SOLO_JUNK_TITLE_RE = re.compile(
    r"s\W*e\W*e\W*r\W*e\W*v\W*e\W*r\W*s\W*e|\breverse\W*$|human\W+services"
    r"|stab\w*ment\W+inspected|\bour\b|\bstated\b",
    re.I,
)
_FDA483_SOLO_CONTINUATION_START_RE = re.compile(
    r"^(?:For\s+example|In\s+addition|In\s+\d{4}|Furthermore|Additionally|Moreover|However|Also|These|This)\b"
)
_FDA483_SOLO_ABBREV_END_RE = re.compile(r"(?:\be\.g|\bi\.e|\bRm|\bNo|\bMr|\bMs|\bDr|\bvs|\betc)\.$", re.I)


# 문장 경계: 마침표류 뒤 공백, 또는 공백 없이 바로 대문자+소문자(OCR 이 반복 문단을 붙인 꼴 —
# 실측 83772 "…to 12/21/10.Specifically, you…" · 83807 "…was molted.You did not…" 는 경계를 못 찾으면
# 같은 문장이 4~6번 붙은 539·924자 표제가 된다. 11-13 손 SQL 도 여기서 끊었다).
_FDA483_SOLO_SENTENCE_END_RE = re.compile(r"(?<=[.!?])(?:\s+|(?=[A-Z][a-z]))")


def _fda483_solo_first_sentence(s: str) -> tuple[str, str]:
    m = _FDA483_SOLO_SENTENCE_END_RE.search(s)
    if m:
        return s[:m.start()].strip(), s[m.end():].strip()
    return s, ""


def _fda483_solo_strip(detail: str) -> str:
    s = re.sub(r"\s+", " ", detail or "").strip()
    for lead_re in _FDA483_SOLO_LEAD_RES:
        s = lead_re.sub("", s, count=1)
    return s


# [12-24 깨진 글자 가드] 새 표제에 OCR 깨짐 기호 꼴(기호 두 개가 붙은 `<~` `'~` 따위. 낱개 `~`·`<` 는 정상 표제에도 있어 둔다 — 11-13 손 행 45건 재현)가 있으면 대체하지 않는다 —
# 실측 181914 관찰 4번: 'A.' + 상세 "The process o <~material from thcl '~commonly …" 가 새 행으로 ok 에 들어갈 뻔했다.
# 편집부호 `<Redacted B4>` 같은 꺾쇠 표지는 먼저 걷어 낸다(정상 표제에도 흔하다).
_FDA483_SOLO_REDACT_TAG_RE = re.compile(r"<[^<>]{0,24}>")
_FDA483_SOLO_GARBLE_RE = re.compile(r"[<>~|{}^_=][^\w\s]|[^\w\s][<>~|{}^_=]")


def _fda483_solo_title_ok(title: str) -> bool:
    return (
        not _FDA483_SOLO_GARBLE_RE.search(_FDA483_SOLO_REDACT_TAG_RE.sub(" ", title))
        and len(title) >= _FDA483_RETITLE_MIN_LEN
        and len(_FDA483_WORD_RE.findall(title)) >= _FDA483_RETITLE_MIN_WORDS
        and not _fda483_looks_like_table(title)
        and not _fda483_is_annotation(title)
        and not _FDA483_SOLO_JUNK_TITLE_RE.search(title)
    )


def _fda483_solo_retitle(deficiency: str, detail: str) -> tuple[str, str] | None:
    """한 번만 나오는 짧은 표제(30자 미만)의 관찰 → (새 표제, 나머지 상세) 또는 None(종전대로).

    ④ 끊긴 표제 + 소문자(또는 `no.` 뒤 숫자) 상세 머리 → `표제 + " " + 상세 첫 문장`.
    ① 표제가 조각(영단어 3개 미만)이면 → 상세 첫 문장(대문자·숫자·`(` 시작).
    둘 다 새 표제는 30자 이상·영단어 3개 이상·표 아님·주석란 잡문 아님.
    나머지 상세 = 스트립한 상세에서 첫 문장을 뺀 전부 — 자르지 않는다."""
    d = (deficiency or "").strip()
    s = _fda483_solo_strip(detail)
    if not s:
        return None
    first, rest = _fda483_solo_first_sentence(s)
    if (
        _FDA483_CUT_TITLE_RE.search(d)
        and not _FDA483_CUT_TITLE_SKIP_RE.search(d)
        and (s[0].islower() or (s[0].isdigit() and _FDA483_CUT_TITLE_ABBREV_RE.search(d)))
    ):
        head = d if _FDA483_CUT_TITLE_ABBREV_RE.search(d) else d[:-1]
        title = f"{head} {first}"
        return (title, rest) if _fda483_solo_title_ok(title) else None
    if (
        not _fda483_is_fragment_title(d)
        or _FDA483_CROSS_REF_TAIL_RE.search(d)
        or not _FDA483_SOLO_TITLE_START_RE.match(first)
        or _FDA483_SOLO_CONTINUATION_START_RE.match(first)
        or _FDA483_SOLO_ABBREV_END_RE.search(first)
    ):
        return None
    return (first, rest) if _fda483_solo_title_ok(first) else None


def _fda_483_observation_rows(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[tuple[dict[str, Any], int, str]]:
    """관찰 하나 → (finding, 관찰 번호, 그 관찰의 상세). 상세는 findings 행에 싣지 않지만 짝을 같은 경로에서
    내야 상세 채움이 표제 md5 가 아니라 관찰(= finding_id: raw_signal_id + 관찰 번호 + 표제)로 맞는다.

    [483 추출 수리 2026-11-12 · 보고서 _ops/reports/GRM_483추출수리_dry_2026-11-12.md]
      - 주석란 잡문(위 정규식)은 행을 만들지 않는다.
      - 같은 문서에서 **같은 조각 표제가 2번 이상** 나오면(표제 dedup 이 그것들을 1행으로 묶어
        fragment 로 숨기던 꼴):
          · 그 번호에 정상 표제(30자 이상) 관찰이 있으면 건너뛴다 — 상호참조 하위 항목이라 내용이
            부모 관찰 상세에 이미 있다(가짜 조각).
          · 없고 표제가 통째로 사라진 꼴이면 상세 첫 문장을 표제로 삼는다(고아 번호 = 진짜 관찰).
            못 하면 종전대로 둔다.
      - 한 번만 나오는 짧은 표제(30자 미만)는 `_fda483_solo_retitle`(2026-11-13 단독 조각 대체)로
        상세에서 표제를 되살린다. 같은 번호에 정상 표제가 있으면 둔다.
      - finding_id 규칙·ordinal(관찰 번호)·dedup 키(표제)는 바꾸지 않는다. 같은 제목의 서로 다른
        관찰은 여전히 1행이다 — findings 의 (raw_signal_id, md5(finding_text)) 유일 인덱스가
        같은 제약이라 키만 바꿔도 저장층에서 막힌다(대표 결정 대기)."""
    observations = _dicts(raw.get("fda_483_observations"))
    if not observations:
        return []

    # [FIND-1 M10a] 저장된 raw 재추출 방어(백필 경로) — Observation 이 이미 수집기 층에서
    # 스크럽됐어도(또는 스크럽 이전 raw 가 그대로 저장돼 있어도) 페이지 넘김 헤더 라벨-값
    # 인터리브를 여기서도 한 번 더 제거한다. finding_text 가 바뀌면 finding_id(해시)도
    # 바뀐다 -- 오염 텍스트를 깨끗한 텍스트로 교체하는 의도된 동작이다.
    header_hints = {
        "establishment_type": _compact(raw.get("establishment_type")),
        "fei_number": _compact(raw.get("fei_number")),
        "firm_name": _compact(raw_signal.get("firm_name")) or _compact(raw.get("firm")),
    }

    evidence_url = _evidence_url(raw_signal, raw, "pdf_url", "url", fallback=FDA_483_LIST_URL)
    # [FIND-1 483 inspector_names] 실사관 명단은 문서(raw_signal) 단위 사실이다 -- 483 PDF
    # 한 건에서 나오는 모든 observation/finding 이 동일한 리스트를 공유한다. 그래서 루프
    # 밖에서 한 번만 정규화한다(observation 별로 달라질 이유가 없다).
    inspector_names = _inspector_names(raw.get("fda483_inspectors"))
    cleaned: list[tuple[int, str, str, str]] = []
    for index, observation in enumerate(observations, start=1):
        deficiency = _compact(
            gf.strip_fda483_page_header(_compact(observation.get("deficiency")), **header_hints)
        )
        if not deficiency:
            continue
        detail = _compact(
            gf.strip_fda483_page_header(_compact(observation.get("detail")), **header_hints)
        )
        if _fda483_is_annotation(deficiency):
            continue
        if _fda483_is_form_header_leak(deficiency):
            # 머리말 혼입 표제 — 머리말 뒤에 진짜 문장이 있으면 그 문장만 되살리고(12-24), 없으면 버린다.
            recovered = strip_leaked_header_prefix(deficiency, header_hints["establishment_type"])
            if recovered == deficiency or _fda483_is_form_header_leak(recovered):
                continue
            deficiency = recovered
        else:
            deficiency = strip_leaked_header_prefix(deficiency, header_hints["establishment_type"])
        if _fda483_is_fragment_title(deficiency) and _FDA483_DATES_FOOTER_DETAIL_RE.search(detail):
            continue
        ordinal = _positive_int(observation.get("number"), default=index)
        cleaned.append((ordinal, deficiency, detail, str(observation.get("detail") or "").strip()))

    title_counts: dict[str, int] = {}
    titled_ordinals: set[int] = set()
    for ordinal, deficiency, _detail, _raw_detail in cleaned:
        key = deficiency.casefold()
        title_counts[key] = title_counts.get(key, 0) + 1
        if len(deficiency) >= _FDA483_FRAGMENT_MAX_LEN:
            titled_ordinals.add(ordinal)

    out: list[tuple[dict[str, Any], int, str]] = []
    for ordinal, deficiency, detail, raw_detail in cleaned:
        finding_text, finding_detail = deficiency, raw_detail
        if _fda483_is_fragment_title(deficiency) and title_counts[deficiency.casefold()] > 1:
            if ordinal in titled_ordinals:
                continue
            retitled = _fda483_title_from_detail(detail) if _fda483_has_lost_title(deficiency) else None
            if retitled is not None:
                finding_text, finding_detail = retitled
        elif (
            len(deficiency) < _FDA483_FRAGMENT_MAX_LEN
            and title_counts[deficiency.casefold()] == 1
            and ordinal not in titled_ordinals
        ):
            # [단독 조각 대체 2026-11-13] 같은 번호에 정상 표제가 있으면 상호참조 하위 항목이라 둔다.
            retitled = _fda483_solo_retitle(deficiency, detail)
            if retitled is not None:
                finding_text, finding_detail = retitled
        refs = _extract_us_legal_refs(" ".join(part for part in (finding_text, detail) if part))
        out.append((gf.finding_from_raw_signal(
            raw_signal,
            finding_text=finding_text,
            ordinal=ordinal,
            evidence_level="A",
            evidence_url=evidence_url,
            finding_language=_language(row, "EN"),
            inspector_names=inspector_names,
            cfr_refs=refs,
            confidence=0.95,
            review_status="accepted",
        ), ordinal, finding_detail))
    return out


def fda_483_observation_details(raw_signal: dict[str, Any]) -> list[dict[str, Any]]:
    """[483 상세 짝] 추출기가 남기는 FDA 483 finding 마다 그 관찰의 상세를 짝지어 낸다(순수 함수).

    반환 원소: {"finding_id", "raw_signal_id", "ordinal"(관찰 번호), "finding_text", "detail_text"}.
    짝은 관찰 단위다 — finding_id(raw_signal_id + 관찰 번호 + 표제 해시, 규칙 불변)로 묶으므로
    같은 표제가 둘인 문서에서도 남은 행이 **자기 관찰**의 상세를 받는다(표제 md5 단독 짝은 둘 중
    어느 상세인지 모른다). 표제 dedup 으로 버려진 관찰의 상세는 내지 않는다.
    detail_text 는 원 관찰 상세(앞뒤 공백만 걷음). 상세 첫 문장으로 표제를 되살린 관찰은 그 나머지다.
    """
    if gf.validate_raw_signal(raw_signal):
        return []
    raw = _json_object(raw_signal.get("raw_json"))
    row = _json_object(raw_signal.get("row_json"))
    if not raw:
        return []
    signal = _raw_signal_with_firm_fallback(raw_signal, raw, row)
    kept = {f["finding_id"] for f in findings_from_raw_signal(raw_signal)}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for finding, ordinal, detail in _fda_483_observation_rows(signal, raw, row):
        fid = finding["finding_id"]
        if fid not in kept or fid in seen:
            continue
        seen.add(fid)
        out.append({
            "finding_id": fid,
            "raw_signal_id": finding["raw_signal_id"],
            "ordinal": ordinal,
            "finding_text": finding["finding_text"],
            "detail_text": detail,
        })
    return out


def _ncr_item_findings(
    raw_signal: dict[str, Any], raw: dict[str, Any], row: dict[str, Any], evidence_url: str,
) -> list[dict[str, Any]]:
    """[NCR 나누기 2026-12-25] 수집기가 raw.ncr_items(결함별 자리)를 남긴 문서는 결함 하나가 지적 하나다.

    자리가 원문과 글자까지 맞을 때만 쓴다. 칸이 없으면(이미 저장된 모든 문서) [] → 종전대로 문서 1건.
    기관 조치·추가 정보는 줄마다 되풀이하지 않는다 — raw 에 그대로 있고 문서 화면이 한 번 보인다.
    """
    return [gf.finding_from_raw_signal(
        raw_signal, finding_text=item["text"], ordinal=n, evidence_level="A", evidence_url=evidence_url,
        finding_language=_language(row, "EN"), confidence=0.9, review_status="accepted",
    ) for n, item in enumerate(ncr_deficiencies.valid_items(raw.get("ncr_nature"), raw.get("ncr_items")), 1)]


def _from_eu_gmp_ncr(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    """EudraGMDP GMP 비준수(NCR) → 1 레코드 1 finding.

    게이트 = raw.ncr_nature(위반내용 원문·수집기가 상세 페이지에서 결정론 추출). finding_text
    = 위반내용 + 당국조치(둘 다 verbatim). evidence_url = 수집 시점에 아카이브한 공식 Statement
    PDF(pdf_archived_url), 부재 시 EudraGMDP 검색 페이지 폴백. `grm_classify_483_scope` 우회는
    자동(트리거가 source='FDA 483'/'FDA Warning Letter' 만 분기 → EU NCR 은 scope_status 기본 'ok').
    """
    if source_text_policy.is_withheld_source(raw_signal.get("source")):
        return []                       # MHRA 행은 `_from_mhra_gmp_ncr` 만 — 공개 글을 요약으로 만든다(2026-12-29)
    nature = _compact(raw.get("ncr_nature"))
    if not nature:
        return []
    action = _compact(raw.get("ncr_action"))
    finding_text = nature
    if action:
        finding_text = f"{nature}\n\nAction taken/proposed by the NCA: {action}"
    # [EU NCR additional] 후속 설명(ncr_additional)은 본문 끝에 덧붙여 findings/사이트에 닿게 한다.
    # 분류는 **덧붙이기 전 텍스트**로 고정한다(category_code 를 직접 넘김) -- 본문이 길어져도
    # 기존 분류가 바뀌지 않는다. additional 이 없으면 finding_text·finding_id 모두 종전 그대로.
    category_code = gf.classify_finding_category(finding_text)
    # MHRA 행도 이 추출기를 거치지만(ncr_additional = 제한사항) MHRA 본문은 불변이어야 하므로
    # 출처가 EU NCR 일 때만 덧붙인다.
    additional = _compact(raw.get("ncr_additional"))
    if additional and _compact(raw_signal.get("source")) == SOURCE_EU_GMP_NCR:
        finding_text = f"{finding_text}\n\nAdditional information: {additional}"
    evidence_url = _evidence_url(
        raw_signal, raw, "pdf_archived_url", "eudragmdp_search_url",
        fallback=EU_GMP_NCR_SEARCH_URL)
    split = _ncr_item_findings(raw_signal, raw, row, evidence_url)
    if split:
        return split
    return [gf.finding_from_raw_signal(
        raw_signal,
        finding_text=finding_text,
        category_code=category_code,
        ordinal=1,
        evidence_level="A",
        evidence_url=evidence_url,
        finding_language=_language(row, "EN"),
        confidence=0.9,
        review_status="accepted",
    )]


def _from_mhra_gmp_ncr(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    """MHRA GMDP 비준수(SoNC) → 1 레코드 1 finding. EU NCR 추출기의 영국판.

    게이트 = raw.ncr_nature(위반내용 원문·수집기가 상세 페이지에서 결정론 추출). finding_text
    = 위반내용 + 당국조치(둘 다 verbatim). evidence_url = 세션 독립 상세 페이지(mhra_detail_url·
    영속), 부재 시 MHRA 비준수 필터 폴백. `grm_classify_483_scope` 우회는 자동(트리거가
    source='FDA 483'/'FDA Warning Letter' 만 분기 → MHRA NCR 은 scope_status 기본 'ok').
    """
    nature = _compact(raw.get("ncr_nature"))
    if not nature:
        return []
    action = _compact(raw.get("ncr_action"))
    finding_text = nature
    if action:
        finding_text = f"{nature}\n\nAction taken/proposed by the NCA: {action}"
    evidence_url = _evidence_url(
        raw_signal, raw, "mhra_detail_url", "mhra_search_url",
        fallback=MHRA_GMP_NCR_SEARCH_URL)
    # [2026-12-29 · MHRA 이용 조건] 공개 글에는 MHRA 위반내용 원문을 싣지 않는다(source_text_policy.py). 그래서
    # 결함별로 나누지 않고(나눈 조각이 원문 문장이다) 문서당 한 건만 만든다. 분류와 finding_id 는 원문으로
    # 정해 종전 행과 같게 둔다(id 는 본문 해시 — 바뀌면 같은 문서가 두 행이 된다). 공개 글만 요약으로 바꾼다.
    f = gf.finding_from_raw_signal(
        raw_signal,
        finding_text=finding_text,
        category_code=gf.classify_finding_category(finding_text),   # 종전 EU 추출기 경로와 같은 분류
        ordinal=1,
        evidence_level="A",
        evidence_url=evidence_url,
        finding_language=_language(row, "EN"),
        confidence=0.9,
        review_status="accepted",
    )
    facts = {"issue_date": str(raw.get("issue_date") or row.get("published_date") or ""),
             "country": str(raw.get("country") or ""), "action": action}
    did = str(raw.get("report_no") or row.get("document_id") or raw_signal.get("document_id") or "")
    f["finding_text"] = source_text_policy.public_text(did, "en", **facts)
    f["finding_text_ko"] = source_text_policy.public_text(did, "ko", **facts)
    f["translation_method"] = "manual"
    return [f]


def _from_hc_inspection(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    """Health Canada GMP 실사 리포트카드 → **관찰 1개 = finding 1건**(483 과 같은 산출 단위).

    게이트 = raw.hc_inspection_observations. 형태는 수집기가 원천(fullReportCard 의
    data[])을 정규화한 [{"no", "regulation", "summary"}, ...] -- 원천의 summaryList 는
    배열이지만 raw 단계에서 공백 1칸으로 합쳐 문자열로 넣는 것이 계약이다.

    ★finding_text = summary **원문 그대로**다. 조항(regulation, 예 "C.02.015 - Quality
    control department")을 본문 앞에 붙이지 않는다 -- 이유 둘:
      1) 원문 무결성(이 저장소 불가침 규율). 조항 제목은 원문 관찰문에 없는 문자열이다.
      2) category_code 를 텍스트 분류기가 채우는데(아래 category_code 미전달), 조항 제목이
         본문에 섞이면 분류기가 관찰 내용이 아니라 **조항 제목 어휘**에 반응해 분류가
         오염된다(WL 정형문이 분류를 뒤집던 것과 같은 계열 -- _legacy_cap_for_classify 참조).
    조항 자체는 raw_json 에 그대로 남으므로 잃지 않는다. 캐나다 조항(C.02.xxx)을 taxonomy 로
    옮기는 조항맵은 도입하지 않기로 판정됐다(최빈 C.02.015 한 조항에 품질부서/불만조사/시험실이
    함께 들어 있어 조항맵이 category_code 를 대체할 수 없다). 예외는 하나다: 글이 "기록 유지관리가
    미흡하다"뿐이라 무엇의 기록인지 알 수 없을 때 분류기가 조항을 참고한다(그래서 regulation 을 넘긴다).

    review_status 는 넘기지 않는다 = 기본값 accepted. 공식 API 에서 조항 태그까지 붙어 오는
    구조화된 관찰이라 483 과 성격이 같고, needs_review 로 만들면 영구 적체한다 --
    findings_review_promote_service._TARGET_SOURCES 는 FDA WL/483/MFDS 뿐이라 이 소스는
    자동승격 대상이 아니다.
    """
    observations = _hc_observations(raw)
    if not observations:
        return []

    # 건별 리포트카드 링크는 수집기가 raw 에 실어주는 것이 정상 경로다(report_card_url/url).
    # 없으면 raw_signal.official_url/source_url(_evidence_url 이 자동으로 뒤에 붙인다) → 실사
    # DB 검색 페이지 순으로 degrade 한다.
    evidence_url = _evidence_url(
        raw_signal, raw, "report_card_url", "url", fallback=HC_INSPECTION_SEARCH_URL)
    out: list[dict[str, Any]] = []
    for ordinal, summary, regulation in observations:
        # ★"No deficiencies were recorded." 는 지적이 아니라 '지적 없음' 표기다(12-15 실측 151건이
        #   공개 지적으로 올라가 있었다). 문장 전체가 그 표기일 때만 건너뛴다. 실사 기록(raw_json·
        #   observation_count)은 그대로 남는다 — 지우는 게 아니라 지적으로 만들지 않을 뿐이다.
        if gf.is_hc_no_deficiency_placeholder(summary):
            continue
        out.append(gf.finding_from_raw_signal(
            raw_signal,
            finding_text=summary,
            ordinal=ordinal,
            evidence_level="A",
            evidence_url=evidence_url,
            finding_language=_language(row, "EN"),
            confidence=0.9,
            regulation=regulation,
        ))
    return out


def _hc_observations(raw: dict[str, Any]) -> list[tuple[int, str, str]]:
    """관찰별 (번호, 요약, 조항). 요약이 빈 관찰은 뺀다."""
    out: list[tuple[int, str, str]] = []
    for index, observation in enumerate(_dicts(raw.get("hc_inspection_observations")), start=1):
        summary = _hc_observation_summary(observation)
        if summary:
            out.append((_positive_int(observation.get("no"), default=index), summary,
                        _compact(observation.get("regulation"))))
    return out


def hc_regulations_by_finding_id(raw_signal: dict[str, Any]) -> dict[str, str]:
    """캐나다 실사 raw_signals 한 행 → {finding_id: 원문 조항}. 저장된 지적을 다시 분류할 때 쓴다."""
    raw = raw_signal.get("raw_json")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}
    return {gf.finding_id_for(raw_signal.get("raw_signal_id"), ordinal, summary): regulation
            for ordinal, summary, regulation in _hc_observations(raw) if regulation}


def _hc_observation_summary(observation: dict[str, Any]) -> str:
    """관찰 요약 1건을 문자열로 정규화한다(배열이 그대로 와도 흡수).

    수집기 계약은 "summaryList 를 공백 1칸으로 join 한 문자열"이지만, 계약이 깨져 배열이
    그대로 저장되면 `_compact` 는 빈 값이 아니라 `"['a', 'b']"` 라는 **쓰레기 문자열**을
    만들어 낸다 -- 게이트도 통과하고 건수도 정상이라 아무도 모르는 조용한 오염이 된다(이
    저장소가 반복해 데인 계열). 그래서 여기서 같은 join 규칙으로 한 번 더 받아낸다.
    """
    value = observation.get("summary")
    if isinstance(value, list):
        return _compact(" ".join(part for part in value if isinstance(part, str)))
    return _compact(value)


# ── MFDS GMP 실사 결과 PDF 의 정형문·페이지 장식 ────────────────────────────────
# 2026-08-05 전량 실측(626문서)에서 나온 문제: 옛 실사결과 PDF 는 PyMuPDF 가 지적 표의
# 헤더행을 못 잡아(데이터는 PDF 안에 있는데 표로 인식이 안 된다) 표 경로가 0행을 내고,
# 산문 발췌 경로로 폴백한다. 그때 발췌에 남는 건 **표 헤더 문자열 + 결재란 부서명**뿐인
# 경우가 많다 — 실측 128건 중 89건(70%)이 여기 해당했다.
#
#   "지적(보완)사항 분류 : 분야 구분 근거 법령 지적(보완)사항 요약 한약정책과"
#
# 이건 지적사항이 아니라 서식이다. ★건수로는 절대 안 걸러진다(정상적인 1건으로 보인다) —
# 같은 함정이 이 저장소에 이미 있다(용어사전 management review 7건 전부 경고서한 정형문).
# 부서명은 세로쓰기 결재란이라 "의 료 제 품 안 전 과" 처럼 한 글자씩 추출되기도 해서,
# 공백을 전부 지운 뒤 비교한다.
# 표의 **칸 이름**(열 머리말·분야·중대도)과 결재란 부서명. ★이건 열거형 라벨이지
# 지적 '내용'이 아니다 — 표가 비어 있으면 라벨만 줄줄이 남아 내용처럼 보인다.
# 실측 반례: "지적(보완)사항 분류 : 분야 구분 근거 법령 지적(보완)사항 요약 품질경영
# 품질경영 시설장비 - 2 - 원자재 z 시험실 제조 의 료 제 품 안 전 과"
_GMP_LABEL_TOKENS = frozenset((
    # 열 머리말
    "분야", "구분", "근거", "법령", "근거법령", "요약", "분류", "비고", "결과",
    "평가결과", "실사결과", "지적보완사항", "지적사항", "있음", "없음", "건", "및",
    # 중대도(PIC/S 구분)
    "기타", "중요", "중대", "other", "major", "critical",
    # GMP 감시 분야 6종 + 실측에 나온 변형
    "품질경영", "품질", "시설장비", "시설", "장비", "제조", "시험실", "원자재",
    "포장표시", "허가관리", "문서관리", "안정성",
    # 결재란 부서명
    "한약정책과", "의료제품안전과", "의약품관리과", "의약품정책과", "의약품품질과",
    "바이오의약품정책과", "바이오의약품품질과", "화장품정책과", "마약정책과",
))
# 정형문·라벨·기호·숫자를 걷어낸 뒤 남아야 하는 최소 실질 글자 수.
_GMP_MIN_SUBSTANTIVE_CHARS = 12
# 표의 요약 칸만 볼 때의 최소 실질 글자 수('차압 관리 미흡' = 6). 가린 표시·기호·한 글자는 0 이다.
_GMP_MIN_SUMMARY_CHARS = 6


def _gmp_substantive_residual(text: str) -> str:
    """라벨·서식·기호·숫자를 걷어내고 남은 실질 문자열(판정 전용·부작용 없음).

    ★**토큰 단위**로 지운다. 공백을 먼저 뭉개고 부분문자열로 지우면 '제조'가
    '제조기록서'를, '품질'이 '품질관리기록서'를 갉아먹어 진짜 지적까지 깎인다.
    어절이 라벨과 **정확히 같을 때만** 버리므로 '제조기록서'·'품질에'는 살아남는다.

    결재란 부서명은 세로쓰기라 '의 료 제 품 안 전 과' 로 한 글자씩 떨어져 나온다 →
    한 글자짜리 어절은 내용일 수 없으므로 함께 버린다.
    """
    out: list[str] = []
    for token in re.split(r"\s+", text or ""):
        word = re.sub(r"[^0-9A-Za-z가-힣]", "", token)
        if not word or word.isdigit():
            continue
        if len(word) == 1:  # 세로쓰기 결재란 조각·글머리표 잔해
            continue
        if word.lower() in _GMP_LABEL_TOKENS:
            continue
        if re.fullmatch(r"별표\d*(?:의\d+)?|제[0-9의]+호|\d+(?:\.\d+)*호?", word):
            continue
        out.append(word)
    joined = "".join(out)
    # 붙어 있는 정형문(공백 없이 한 어절로 추출되는 경우) 마지막 청소.
    for phrase in ("지적보완사항분류", "지적보완사항요약", "지적사항요약", "지적사항분류",
                   "분야구분근거법령", "근거법령", "평가결과"):
        joined = joined.replace(phrase, "")
    return re.sub(r"[^A-Za-z가-힣]", "", joined)


def _gmp_is_boilerplate(text: str) -> bool:
    """지적 내용이 없는 서식/장식뿐인 텍스트인가."""
    return len(_gmp_substantive_residual(text)) < _GMP_MIN_SUBSTANTIVE_CHARS


# 요약 칸 **전체가** 이 말일 때만 내용이 아니다('시험 기록 없음' 은 지적이다).
_GMP_NO_CONTENT_RE = re.compile(
    r"(?:해당|특이|지적|보완|이상)*(?:사항|내용)?없(?:음|습니다|다)"
    r"|(?:지적|보완|사항|요약|분류|분야|구분|근거|법령)+")


def _gmp_row_is_boilerplate(text: str, summary: str) -> bool:
    """표에서 읽은 줄에 지적 내용이 없는가.

    글자 수 하한은 산문 발췌용이다. 표는 요약 칸이 따로 있어 '차압 관리 미흡' 처럼 짧은
    문장도 지적임이 분명하므로, 요약 칸에 한글 내용이 있으면 길이로 버리지 않는다.
    """
    content = _gmp_substantive_residual(summary)
    if not content or _GMP_NO_CONTENT_RE.fullmatch(re.sub(r"[^A-Za-z가-힣]", "", summary)):
        return True
    return not re.search(r"[가-힣]{2}", content) and _gmp_is_boilerplate(text)


def _from_mfds_gmp(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    table_rows = _dicts(raw.get("gmp_deficiencies"))
    if table_rows:
        return _from_mfds_gmp_table(raw_signal, raw, row, table_rows)

    excerpt = _compact(raw.get("attachment_deficiency_excerpt"))
    if not excerpt or _compact(raw.get("attachment_deficiency_assessment")).lower() == "none":
        return []
    # ★표 추출이 실패해 서식만 남은 발췌는 지적사항으로 발행하지 않는다. 무지적 문서를
    # 억지로 findings 로 만들지 않는 것과 같은 원칙 — 없는 내용을 만들어내지 않는다.
    if _gmp_is_boilerplate(excerpt):
        return []

    return [gf.finding_from_raw_signal(
        raw_signal,
        finding_text=excerpt,
        ordinal=1,
        evidence_level="B",
        # [Fix A 2026-07-12] download_url = 실사 결과 PDF(raw_json, card_scaffold.
        # _official_gmp_inspection 과 동일 소스) — source_url/url 보다 먼저 시도한다.
        evidence_url=_evidence_url(raw_signal, raw, "download_url", "source_url", "url", fallback=MFDS_GMP_LIST_URL),
        finding_language=_language(row, "KO"),
        mfds_refs=_extract_mfds_refs(excerpt),
        confidence=0.72,
        review_status="needs_review",
    )]


def _from_mfds_gmp_table(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
    table_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    # [Fix A 2026-07-12 — 사고2 직접 수리] raw_json.download_url = 실사 결과 PDF
    # (card_scaffold._official_gmp_inspection 과 동일 소스). 실측: raw_json 에는 이
    # download_url 만 있고 source_url/url 은 null — 그런데도 옛 _evidence_url 은
    # raw_signal.official_url(목록 CCBBD03)을 최우선 반환해 사고가 났다. 위 _evidence_url
    # 재정렬로 raw_keys 가 official_url/source_url 보다 먼저 시도되므로 download_url 이
    # 최우선 채택된다.
    evidence_url = _evidence_url(raw_signal, raw, "download_url", "source_url", "url", fallback=MFDS_GMP_LIST_URL)
    out: list[dict[str, Any]] = []
    for index, item in enumerate(table_rows, start=1):
        text = _gmp_table_text(item)
        if not text:
            continue
        # 표 경로에도 빈 셀만 남은 행이 온다(실측: summary 가 'b' / '-' 인 1글자 finding 2건).
        # 표에서 왔다는 사실이 내용을 보장하지 않으므로 요약 칸을 따로 본다.
        if _gmp_row_is_boilerplate(text, _gmp_summary_text(item)):
            continue
        # 식약처가 지적 문장을 '*****' 로 바꿔 배포한 줄. 근거 법령이 남아 있어 위 기준은
        # 통과하지만 지적 내용이 없다. `ordinal` 은 표의 줄 순서라 걸러도 뒤 번호는 그대로다.
        if not re.search(r"[0-9A-Za-z가-힣]", _gmp_summary_text(item)):
            continue
        legal_basis = _compact(item.get("legal_basis") or item.get("basis") or item.get("law_ref"))
        refs = [legal_basis] if legal_basis else _extract_mfds_refs(text)
        out.append(gf.finding_from_raw_signal(
            raw_signal,
            finding_text=text,
            ordinal=gmp_row_ordinal(item, index),
            category_code=_classify_gmp_summary(_gmp_summary_text(item), "gmp-inspection"),
            evidence_level="A",
            evidence_url=evidence_url,
            finding_language=_language(row, "KO"),
            mfds_refs=refs,
            confidence=0.90,
            review_status="accepted",
        ))
    return out


# collect_mfds_admin_action._body 가 위반내용 뒤에 붙이는 줄의 이름.
_ADMIN_BODY_LABEL_RE = re.compile(
    r"(?:처분명|적용법령|최종처분일자|공개종료일자|업체주소|업체번호|사업자등록번호|품목기준코드)\s*:")


def _from_mfds_admin_action(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    # [findings DB 구멍 수리 2026-07-12] MFDS 행정처분(admin-action) raw_signal 은
    # 지금까지 findings 로 변환하는 추출기가 없어 검색 DB(`/findings/`)가 미국 FDA 483 에
    # 99.6% 편중되는 원인 중 하나였다(raw_signals 에는 적재되지만 findings 로 안 나감).
    # 트리거는 row/source_kind 문자열이 아니라 raw 필드 존재로 판별한다(collect_intake.py
    # 의 IntakeItem.type_or_class="admin-action" 이 row_json 에 "type_or_class" 로 실리지만,
    # raw 필드 자체(ADM_DISPS_SEQ + EXPOSE_CONT/admin_body_full)가 이 소스의 더 안정적인
    # 지문이다 -- collect_mfds_admin_action.py _document_id/_body 와 동일 필드).
    raw = mfds_person_names.mask_admin_raw(raw)      # 글을 내기 직전 — 원자료는 그대로
    adm_seq = _compact(raw.get("ADM_DISPS_SEQ"))
    expose_cont = _compact(raw.get("EXPOSE_CONT"))
    admin_body_full_raw = str(raw.get("admin_body_full") or "")
    admin_body_full = _compact(admin_body_full_raw)
    if not adm_seq or not (expose_cont or admin_body_full):
        return []

    # 첫 줄만 취할 때는 개행이 살아있는 원본에서 잘라야 한다 -- _compact() 는 개행도
    # 공백 하나로 접어버려 "첫 줄" 경계 자체가 사라진다(admin_body_full 은 위반상세/
    # 처분명/적용법령이 개행으로 구분된 다단락 텍스트, collect_mfds_admin_action._body).
    # [2026-12-29] 위반내용이 비면 첫 줄이 '처분명: …'이다. 처분 이름은 지적이 아니므로 내지 않는다 — 위반내용이
    # 채워지면(raw_update·recollect_mfds_admin_violation) 그때 지적이 나온다.
    finding_text = expose_cont or _compact(admin_body_full_raw.split("\n", 1)[0])
    if not finding_text or (not expose_cont and _ADMIN_BODY_LABEL_RE.match(finding_text)):
        return []

    bef_apply_law = _compact(raw.get("BEF_APPLY_LAW"))
    refs = _extract_mfds_refs(bef_apply_law) if bef_apply_law else _extract_mfds_refs(expose_cont)

    # 원본 확인 링크 = 행정처분 개별 레코드 L1. _evidence_url 은 official_url(data.go.kr
    # 데이터셋)을 최우선 반환하므로 쓰지 않고 직접 구성한다(card_scaffold._official_admin 동형).
    evidence_url = (
        f"https://nedrug.mfds.go.kr/pbp/CCBAO01/getItem?dispsApplySeq={adm_seq}"
        if adm_seq else MFDS_ADMIN_ACTION_INDEX_URL
    )

    return [gf.finding_from_raw_signal(
        raw_signal,
        finding_text=finding_text,
        ordinal=1,
        category_code=_classify_gmp_summary(expose_cont or finding_text, "admin-action"),
        evidence_level="A",
        evidence_url=evidence_url,
        finding_language=_language(row, "KO"),
        mfds_refs=refs,
        confidence=0.88,
        review_status="accepted",
    )]


def _from_mfds_recall(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    # [findings DB 구멍 수리 2026-07-12] MFDS 회수(recall-quality) raw_signal -- admin-action
    # 과 같은 원인(추출기 부재)으로 검색 DB에 안 들어가던 소스. collect_mfds_recall.py
    # _to_item 은 PRDUCT 없는 항목을 애초에 수집하지 않으므로(product 없으면 IntakeItem 자체가
    # None) 실 데이터에서 PRDUCT 는 항상 채워져 있다 -- ENTRPS 단독 존재는 방어적 트리거일 뿐.
    reason = _compact(raw.get("RTRVL_RESN"))
    product = _compact(raw.get("PRDUCT"))
    firm = _compact(raw.get("ENTRPS"))
    if not reason or not (product or firm):
        return []

    finding_text = f"{product}: {reason}" if product else reason

    return [gf.finding_from_raw_signal(
        raw_signal,
        finding_text=finding_text,
        ordinal=1,
        evidence_level="A",
        # 회수·폐기 공표 목록(건별 안정 URL 부재 — 브리프도 동일하게 목록 인덱스 사용).
        # official_url(data.go.kr 데이터셋)·source_url(API 엔드포인트)은 부적합이라 미사용.
        evidence_url=MFDS_RECALL_INDEX_URL,
        finding_language=_language(row, "KO"),
        mfds_refs=_extract_mfds_refs(reason),
        confidence=0.85,
        review_status="accepted",
    )]


def _from_warning_letter(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    # [FIND-1 M11] WL 본문을 483 Observation 처럼 개별 위반 finding 여러 건으로 분해한다(과거엔
    # 편지 전체가 finding 1건 -- 483 대비 정보 밀도가 완전히 달라 스캔이 불가능했다). 완전판
    # (wl_body_full 의 판정 구간 — 앞의 머리말은 지적이 아니다)이 있으면 그것을, 없으면 excerpt(1500자, 절단 감수)를 쓴다.
    full_text = _compact(main_body(raw))
    text = _strip_wl_page_headers(full_text or _compact(raw.get("wl_body_excerpt")), raw_signal.get("firm_name"))
    if not text:
        return []

    body = _cut_wl_footer(text) or text
    raw_blocks = _split_wl_violation_blocks(body)
    example_flags = _wl_example_list_flags(body)
    lead = _wl_evidence_lead(body)
    by_heading = lead or _wl_numbers_all_quoted(body, _wl_numbered_candidates(body))
    headings = _wl_evidence_headings(body) if by_heading else _wl_section_headings(body)
    parts, example_parts, part_headings = [], set(), []
    document_id = str(raw_signal.get("document_id") or "")
    letter = _strip_wl_page_headers(_compact(raw.get("wl_body_full")), raw_signal.get("firm_name"))   # 자리표는 머리말까지 본다
    if document_id in WL_SPANS_ONLY:
        raw_blocks = []
    charge = _wl_charge_lead(body)
    for index, block in enumerate(raw_blocks):
        if index < len(headings) and headings[index]:
            block = _WL_NEXT_LETTER_RE.sub("", block)
        block_parts = _wl_block_parts(block, cut_off=not full_text and index == len(raw_blocks) - 1)
        if not block_parts:
            continue
        if lead and index == 0:              # 분류 입력(셋째 칸)은 그대로 둔다 — 근거에 인용된 제품 문구로 분류하지 않는다
            block_parts = (f"{lead} {block_parts[0]}", f"{lead} {block_parts[1]}", block_parts[2])
        opening = charge if index == 0 else ""
        if not opening and document_id in WL_LEADS and block_parts[0].startswith(WL_LEADS[document_id][0]):
            opening = _wl_span(letter, *WL_LEADS[document_id][1:])
        if opening:                          # 분류 입력은 위와 같은 까닭으로 그대로 둔다
            block_parts = (f"{opening} {block_parts[0]}", f"{opening} {block_parts[1]}", block_parts[2])
        if index < len(example_flags) and example_flags[index]:
            example_parts.add(len(parts))
        parts.append(block_parts)
        part_headings.append(headings[index] if index < len(headings) else "")
    insanitary = _wl_block_parts(_wl_insanitary_section(body))
    if insanitary:                           # 순번은 맨 뒤 — 앞에 끼우면 이미 공개된 항목의 finding_id 가 모두 바뀐다
        parts.append(insanitary)
        part_headings.append("Insanitary Conditions")
    for block in _wl_unnumbered_violations(body):          # 순번은 맨 뒤(위와 같은 까닭)
        if block_parts := _wl_block_parts(block):
            parts.append(block_parts)
            part_headings.append("Insanitary Conditions" if "insanitary conditions" in block else "")
    unnumbered = [] if document_id in WL_SPANS_ONLY else _wl_opening_violations(body)
    unnumbered += [(heading, _wl_span(letter, start, end)) for heading, start, end in WL_SPANS.get(document_id, ())]
    for heading, block in unnumbered:                      # 순번은 맨 뒤(위와 같은 까닭)
        if block_parts := _wl_block_parts(block):
            example_parts.add(len(parts))    # 위반인 것을 이미 가렸다 — 아래 신호 게이트를 다시 태우지 않는다
            parts.append(block_parts)
            part_headings.append(heading)
    # [FIND-1 P1 A-S1] 품질 게이트 — 규제 지적 신호(조항 인용 or 위반 문형)가 있는 블록만
    # 방출한다. 화장품/OTC WL 이 인용한 제품 라벨 사용법·2인칭 명령형 지시문은 신호가 없어
    # 여기서 드랍된다(scope_status='ok' 오추출 유입 차단). 정당 위반 블록은 조항/문형을
    # 거의 항상 가지므로 통과한다.
    # [2026-12-10 BIMO] "Examples of this failure include …: 1. Subject … 2. Subject …" 의 하위 항목은 위반 표제·조항이
    # 목록 머리(직전 문단)에만 있어 항목 자체엔 신호가 없다 → 게이트가 버렸다. 그런 예시 목록의 항목은 살린다.
    payload = [(*part, part_headings[i]) for i, part in enumerate(parts)
               if i in example_parts or _wl_block_is_regulatory(part[0])]
    whole_body = False
    if not payload:
        # degrade -- 앵커(번호/헤딩)가 없거나 유효 블록이 하나도 안 남으면 현행 동작 그대로
        # 통짜 1건(길이 상한도 적용하지 않는다 -- 회귀 0 이 우선). 문서 단위로 유효 위반이
        # 하나도 안 남는 경우의 안전망: 정당 위반을 통째로 잃지 않는다(needs_review 로 남아
        # 검수/승격 대상이 되고, 신호 없는 통짜는 P2 자동승격에서 accepted 되지 않는다).
        # 항목이 하나뿐인 서한은 번호 '1. ' 만 뗀다(여럿일 때 앵커가 번호를 떼는 것과 같다).
        body = _WL_SINGLE_ITEM_LEAD_RE.sub("", body)
        payload = [(body, body, body, "")]
        whole_body = True

    evidence_url = _evidence_url(raw_signal, raw, "url", "source_url")
    out: list[dict[str, Any]] = []
    for ordinal, (full_block, finding_text, classify_src, heading) in enumerate(payload, start=1):
        out.append(gf.finding_from_raw_signal(
            raw_signal,
            finding_text=_drop_wl_reply_guidance(finding_text) or finding_text,   # 글에서만 뺀다 — 나누기·조항·분류는 그대로
            ordinal=ordinal,
            evidence_level="B",
            evidence_url=evidence_url,
            finding_language=_language(row, "EN"),
            cfr_refs=_extract_us_legal_refs(full_block),
            # [WL 절단 수리 · A-3 재설계] finding_from_raw_signal 은 category_code 를 안 주면
            # finding_text 로 분류한다 -- 그런데 이 수리로 finding_text 가 480→6000자로
            # 길어져, 가만 두면 **분류 입력이 통째로 바뀐다**(실측 1,282건·48.7% 재분류).
            # 그래서 분류만 옛 480자 절단본에 묶어 둔다(_legacy_cap_for_classify).
            # 이 수리의 범위는 **표시**이고 재분류는 별도 변경이다 -- 사유는 그 함수 주석에.
            # 483/MFDS/EU NCR 등 다른 호출부는 category_code 를 안 넘기던 그대로라 무변경.
            category_code=_wl_charge_category(
                full_block, _wl_subject_category(full_block)
                or (_wl_section_category(heading, classify_src) if heading
                    else _wl_whole_body_category(classify_src) if whole_body
                    else gf.classify_finding_category(classify_src))),
            confidence=0.72,
            review_status="needs_review",
        ))
    return out


# 편지 결론/서명/nav boilerplate -- 위반 서술 뒤에 오는 이 마커들 중 가장 이른 위치부터 잘라
# 버린다. ★대소문자를 반드시 구분한다(re.I 금지): 이 마커들은 전부 편지의 섹션 제목/맺음말/
# nav 로 나오는 고정 대문자 문구다. re.I 를 쓰면 위반 본문 산문의 소문자 "at the conclusion of
# the inspection"(Genzyme 실측) 같은 표현을 푸터로 오인해 위반 서술 뒷부분과 조항(21 CFR 211.22)
# 을 통째로 잘라내는 회귀가 난다 -- "위반을 살린다"는 M11 목표와 정반대. Title-Case 제목형만 잡아
# LyfeUnit 실측 "… section 505(a). Conclusion As previously stated …"(대문자 C) 는 정확히 절단하되
# 소문자 산문은 보존한다.
# [2026-12-10 Iotech] "Conclusion:"(콜론)은 서한 맺음 제목이 아니라 서한이 **인용한 제품 홍보 문구·논문 초록**의
# 소제목이다("… molecular iodine … Conclusion: The spread of infection …"). 이를 푸터로 보면 그 뒤 위반 서술
# 전체(Iotech: 18,668자 중 2,708자 이후)가 잘린다. 실 WL 본문 전수(12-10): "Conclusion:" 3서한 모두 인용문,
# 맺음 제목 "Conclusion <대문자>" 976서한은 콜론이 없다.
_WL_FOOTER_MARKERS_RE = re.compile(
    r"\bConclusion\b(?!\s*:)"
    r"|Send your written response"
    r"|\bSincerely\b"
    r"|/S/"
    r"|Content current as of"
    r"|Regulated Product\(s\)"
    r"|Please note FDA posts warning letters"
)

# 번호 리스트 앵커: "1. " "2. " 처럼 문장/구절 경계(문서 시작·마침표+공백·닫는괄호+공백·콜론+공백)
# 뒤에서 시작하고 이어서 대문자(또는 인용부호)로 시작하는 항목만 잡는다. 이 경계 요구가 없으면
# "21 CFR 211.22." 같은 조항번호의 소수점 뒷자리("22.")를 리스트 항목으로 오탐한다(실측 확인됨).
# 하위항목 "a. b." 는 숫자가 아니므로 이 패턴에 안 걸려 상위 번호 블록에 자연히 포함된다(과분해
# 방지 -- 스펙 요구사항).
# [2026-12-24] '1.Your firm …' 처럼 띄어쓰기가 빠진 번호는 뒤가 'Your firm' 일 때만 번호로 본다. '21. CFR 201.66' 은 조항 인용의 오타이지 항목이 아니다.
_WL_NUMBERED_ITEM_RE = re.compile(r"(\d{1,2})\.(?:\s+(?!CFR\b)(?=[A-Z\"“])|(?=Your\s+firm\b))")
_WL_NUMBERED_BOUNDARY_OK = ("\n", ". ", ") ", ": ")

# 섹션 헤딩 앵커: "Unapproved New Drug Violations" 처럼 2~5개의 Title-Case 단어 뒤에 "Violations"
# 로 끝나는 짧은 제목구. 바로 뒤에 공백+대문자가 이어질 때만 앵커로 인정한다 -- 원문 HTML 의
# <h2> 헤딩이 텍스트 추출 과정에서 다음 문단과 공백 하나로 그냥 이어붙는 특징(개행이 사라짐)을
# 이용한 판별이다. 이 조건이 없으면 문서 서두의 "FDA Review Violations were identified..."
# (뒤에 소문자 "were"가 옴 -- 진짜 헤딩이 아니라 페이지 타이틀+본문이 그냥 이어붙은 것)까지
# 헤딩으로 오탐해 서두가 첫 finding 이 돼 버린다(스펙: 서두는 반드시 버려야 함).
# [2026-12-24] 온라인 판매 서한은 제목 뒤가 제품 이름 따옴표이거나(… Violations “제품”) 앞이 인용 출처 대괄호다(… website] Unapproved …).
_WL_HEADING_RE = re.compile(r"((?:[A-Z][A-Za-z]*\s+){2,5}Violations)(?=\s+[A-Z\"“])")
_WL_HEADING_BOUNDARY_OK = (". ", "! ", "? ", "] ")

# [WL 절단 수리 · A-1 · 2026-08-04] 480 은 도입 커밋(6a224484, M11)의 "벽텍스트 방지" 주석
# 하나가 근거의 전부였다 -- 수치 근거·스펙·테스트 없이 그 뒤 한 번도 재검토되지 않았고,
# 실측 78%(2,441건 중 1,913건)가 문장 중간 절단으로 이어졌다. 그 목적(벽텍스트 방지)은 이미
# web/templates/findings.html 의 3줄 클램프+"자세히 보기" 토글이 화면에서 담당한다 -- 백엔드
# 캡은 펼쳤을 때 잘린 토막이 나오게 만드는 역효과만 냈다.
#
# 6000 으로 올린 근거: 캡을 걷어내고 재현한 조각 길이 분포(_split_wl_violation_blocks +
# _wl_block_parts, 실 raw_signals.raw_json.wl_body_full 1,295건)의 p90 이 6,119자다 -- 즉
# 위반 문단의 90%가 6,000자 밑에서 자연히 끝난다. 그 위(최대 21,372자 사례 포함)는 실제로는
# 제품별 인용이 길게 나열된 **미분해 블록**일 가능성이 크다(번호/헤딩 앵커가 성긴 편지에서
# _split_wl_violation_blocks 가 여러 위반을 하나로 묶어 넘긴 경우). 그래서 캡을 아예 없애지
# 않는다 -- 없애면 그런 미분해 덩어리가 "조각인 척" 그대로 들어온다. 이제 이 상한은
# "벽텍스트 방지"가 아니라 "한 위반으로 보기엔 너무 길다"는 신호다.
_WL_BLOCK_UNSPLIT_THRESHOLD = 6000   # [2026-11-10] 절단 상한 아님 -- '미분해 블록' 신호 임계값(_wl_block_looks_unsplit)
# [WL 절단 수리 · A-3 재설계] 분류기 전용 상한 -- **표시 상한과 일부러 분리한다.**
# 480 은 옛 표시 상한값 그대로다(_legacy_cap_for_classify 주석에 이유를 길게 적었다):
# 경고서한은 앞부분이 위반 서술·뒷부분이 FDA 표준 시정권고 정형문이라, 분류 입력을 넓히면
# 분류기가 정형문을 집는다. 이 값을 올리는 것은 **재분류**이므로 측정·검토를 따로 거쳐야 한다.
_WL_CLASSIFY_CHAR_CAP = 480
_WL_FRAGMENT_MIN_CHARS = 40

# [FIND-1 P1 A-S1 · 2026-07-21 RCA 원인 A] WL 블록 품질 게이트의 "규제 지적 신호". 화장품/OTC WL 이
# 본문에 인용하는 **제품 라벨 사용법·2인칭 명령형 지시문**("Use thick amount of the cream on the
# treatment area." · "Allow to absorb for 5-10 minutes." 등, SeeNext Venture 실측)은 조항 인용도,
# 아래 문형/조건 신호도 갖지 않아 finding 으로 방출되지 않는다(_wl_block_is_regulatory 에서 조항
# 인용과 OR 로 묶인다). 게이트는 "블록을 살릴지"를 permissive 하게 판정한다 — 신호를 놓쳐도(false
# negative) 문서 단위 통짜 폴백이 받으므로 정당 위반이 통째로 사라지지 않는다(회귀 0 우선).
#
# ★교정(라이브 3,144 accepted WL 대조): 두 그룹으로 나눈다.
#   (1) 위반 서술 문형("failed to"/"misbranded"/"your firm"…),
#   (2) GMP 환경/시설 조건 신호 — 무균·청정 관찰형 위반은 위 문형 없이 상태만 서술한다("aseptic
#       areas had visibly dirty surfaces" · "operator blocked first air" · "vermin were observed").
#   (2) 없이 (1)만 두면 이 조건형 위반 ~26건을 놓쳐 드랍한다. (2)를 더하면 accepted WL 의
#   99.9%가 신호를 갖고(2건만 경계형 미스), 화장품 라벨 어휘는 (1)(2) 어디에도 없어 판별력이
#   오히려 는다. re.I 로 대소문자 무관.
_WL_VIOLATION_SIGNAL_RE = re.compile(
    # (1) 위반 서술 문형
    r"fail(?:ed|s|ure)\b"
    r"|\b(?:did|does|do|was|were|is|are|has|have|had)\s+not\b"
    r"|\bnot\s+(?:be\s+)?(?:establish|validat|maintain|clean|document|adequate|"
    r"qualif|verif|approv|conduct|perform|in\s+compliance)"
    r"|adulterat|misbrand|\bviolat|unapproved|deviat|inadequate|contaminat"
    r"|\byour\s+(?:firm|response|quality|written|drug|product)"
    r"|\bC?GMP\b|current\s+good\s+manufacturing"
    r"|\b(?:we|fda|investigators?)\s+(?:observed|identified|documented|noted|found)"
    r"|inspection\s+(?:revealed|found|documented|identified)"
    r"|\b(?:is|are)\s+required\b|\brequired\s+to\b"
    r"|\black(?:ed|ing|s)?\s+of\b|\bnot\s+in\s+compliance\b|noncompliance"
    # (2) GMP 환경/시설 조건 신호 (무균/청정 관찰형 위반)
    r"|\bobserved\b|visibly\s+dirty|difficult\s+to\s+clean|particle[-\s]?generating"
    r"|\baseptic\b|\bsterile\b|\bnon-?sterile\b|\bfirst\s+air\b|\bclean[-\s]?room\b"
    r"|\bHEPA\b|\bISO[\s-]*(?:classified|\d)|\bvermin\b"
    r"|\bforeign\s+(?:matter|substance|material)|\bresidues?\b|\bdebris\b|\brust"
    r"|\bexposed\s+(?:skin|hair)",
    re.I,
)

# [FIND-1 P3 P-B · 2026-07-28] FDA WL 개별 항목의 정형 위반 표제. ICH Q7 API
# Warning Letter처럼 조항 인용이 서두에만 있고 각 항목에는 없는 경우를 위한 승격 신호다.
# 본문 중간의 failure/failed 인용·서술을 승격하지 않도록 반드시 문두에 앵커를 둔다.
_WL_STRONG_VIOLATION_HEADING_RE = re.compile(
    r"^\s*(?:Failure\s+(?:to|of)\b|Your\s+firm\s+failed\s+to\b|Failed\s+to\b)",
    re.I,
)

# [FIND-1 P3 P-C · 2026-07-28] MFDS GMP 실태조사 보완 지적 문형. 영문 WL 신호를
# 재사용하지 않고, MFDS PDF/표에서 실제로 쓰는 한국어 지적 표현만 별도 판정한다.
_MFDS_FINDING_SIGNAL_RE = re.compile(
    r"\uc9c0\uc801\s*\(\s*\ubcf4\uc644\s*\)\s*\uc0ac\ud56d"
    r"|\S+\s*\ud560\s*\uac83"
    r"|\S+\s*\ud558\uc9c0\s*\uc54a\uc558\uc74c"
    r"|\ubbf8\ud761"
    r"|\ubd80\uc801\ud569"
    r"|\ubcf4\uc644\s*\uc644\ub8cc",
)


def wl_violation_signal_present(text: str) -> bool:
    """text 에 WL 위반 서술/조건 신호(_WL_VIOLATION_SIGNAL_RE)가 있는지. A-S1 드랍 게이트와
    P2 검수 자동승격 서비스(findings_review_promote_service)가 **동일 신호 원천**을 공유하도록
    공개한다 — 승격은 저장 cfr_refs(조항 신호) AND 이 함수(위반 신호)로 판정한다(둘 다 있을 때만
    고신뢰). 조항 신호는 저장 열을 쓰므로 여기서 재추출하지 않는다."""
    return bool(_WL_VIOLATION_SIGNAL_RE.search(text or ""))


def wl_strong_violation_heading_present(text: str) -> bool:
    """FDA Warning Letter의 문두 정형 위반 표제(P-B)인지 판정한다.

    이 신호는 조항 없이도 승격할 수 있으므로, 중간 문장 일치를 막기 위한 문두 앵커가 계약이다.
    WL 파서 게이트와 자동승격 서비스가 하나의 정규식 원천을 공유한다.
    """
    return bool(_WL_STRONG_VIOLATION_HEADING_RE.search(text or ""))


# [FIND-1 P-D · 2026-11-08] 조항 없는 WL 하위 항목의 "결함 서술" 신호.
# 503B 외주조제·GLP·홍보물 WL 은 조항 인용이 상위 항목(또는 절 머리)에만 있고 그 밑의 관찰
# 항목("Your firm did not disinfect …" · "Your facility lacked …")에는 없다. 파서는 이 항목을
# 따로 떼어 내지만 cfr_refs 가 비어 P-A(조항+신호) 로도, 문두 표제가 "Failure to" 가 아니라
# P-B 로도 승격되지 못해 needs_review 에 영구 적체했다(11-08 실측 18건, 최고 33일).
#
# 일반 위반 신호(_WL_VIOLATION_SIGNAL_RE)는 여기 못 쓴다 — "your firm"·"aseptic"·"ISO 5" 같은
# 주제어만으로도 맞아서, 회사의 **시정 조치 서술**("Your firm revised your SOP …" · "Your firm
# performed smoke studies …")까지 끌어올린다. 그래서 이 신호는 **부정·결함 문형만** 본다.
# 라이브 대조(11-08): 같은 서한에 조항 인용 승격 형제가 있는 조항 없는 WL 행에서
#   rejected 19건 중 0건 일치 · needs_review 18건 중 18건 일치 · accepted 562건 중 291건 일치.
_WL_DEFICIENCY_SIGNAL_RE = re.compile(
    r"\bfail(?:ed|s|ure)?\b"
    r"|\b(?:did|does|do|was|were|is|are|has|have|had)\s+not\b"
    r"|\bnot\s+adequate(?:ly)?\b|\binadequate"
    r"|\black(?:ed|ing|s)?\b|\bpoor\s+practices?\b|\bdeficien|\binsufficient",
    re.I,
)

# FDA 가 회사 회신을 **인정·요약**하며 여는 문단("Regarding …, your response indicated …" ·
# "In response to Form FDA 483 Observation 1A, we acknowledge …")은 지적이 아니라 경과 서술이다.
# 과거 검수에서 전부 rejected 였다. 결함 문형이 섞여 있어도 P-D 로는 승격하지 않는다.
_WL_ACK_LEAD_RE = re.compile(
    r"^\s*(?:regarding\b|in\s+response\b|in\s+your\s+response\b|we\s+acknowledge\b)",
    re.I,
)


def wl_deficiency_signal_present(text: str) -> bool:
    """WL 하위 항목이 결함을 서술하는지(P-D). 회신 인정 문단으로 시작하면 False."""
    text = text or ""
    if _WL_ACK_LEAD_RE.search(text):
        return False
    return bool(_WL_DEFICIENCY_SIGNAL_RE.search(text))


# [FIND-1 P-E · 2026-12-03] 임상시험 연구자(BIMO) 서한의 시험계획서 위반 서술.
# 연구자 개인(M.D.) 대상 WL 은 조항이 서한 머리(21 CFR 312.60 등)에만 있고 항목 행에는 없다.
# 같은 서한의 형제도 전부 needs_review 라 P-D(조항 인용 accepted 형제)로도 풀리지 않아 12-03
# 기한 초과 8행(#2044)이 쌓였다. 시험계획서/protocol 문맥 + 결함 문형 + 회신 인정 문단 아님.
# 라이브 대조(12-03): 조항 없는 WL 행 중 이 신호 일치 — accepted 59 · rejected 1 · needs_review 8.
_WL_INVESTIGATOR_PROTOCOL_RE = re.compile(r"\b(?:investigational\s+plan|protocol)\b", re.I)
_WL_INVESTIGATOR_DEFICIENCY_RE = re.compile(
    r"\bfail(?:ed|ure|s)?\b|\b(?:was|were|did|is|are)\s+not\b|\bwithout\s+documentation\b|\bmissing\b",
    re.I,
)


def wl_investigator_protocol_deficiency_present(text: str) -> bool:
    """임상시험 연구자 WL 항목이 시험계획서 위반을 서술하는지(P-E). 회신 인정 문단이면 False."""
    text = text or ""
    if _WL_ACK_LEAD_RE.search(text):
        return False
    return bool(_WL_INVESTIGATOR_PROTOCOL_RE.search(text) and _WL_INVESTIGATOR_DEFICIENCY_RE.search(text))


def mfds_finding_signal_present(text: str) -> bool:
    """MFDS 평가 결과의 한국어 지적/보완 문형(P-C)이 있는지 판정한다.

    영문 WL 위반 신호와 의도적으로 분리한다. 이 함수는 MFDS 전용 자동승격 서비스가 사용한다.
    """
    return bool(_MFDS_FINDING_SIGNAL_RE.search(text or ""))


def _wl_block_is_regulatory(full_block: str) -> bool:
    """블록이 규제 지적 신호(21 CFR/U.S.C/FD&C 조항 인용 **또는** 위반 서술 문형)를 하나라도
    갖는지. 둘 다 없으면 인용된 제품 라벨 사용법·실질 없는 파편으로 보고 방출하지 않는다(A-S1).
    조항 추출은 방출 경로가 이미 계산하는 _extract_us_legal_refs 를 그대로 재사용한다. P-B의
    문두 강한 위반 표제도 같은 신호 원천으로 명시적으로 공유한다(현재 일반 위반 신호의 부분집합이라
    판정 범위는 바꾸지 않음)."""
    return (
        _legacy_has_legal_ref(full_block)
        or wl_violation_signal_present(full_block)
        or wl_strong_violation_heading_present(full_block)
    )


# [2026-12-26] 서한 PDF 의 쪽머리("업체명[, 도시] [FEI[:]] 번호 page N")가 본문 문장 사이에 낀 채 게시된 서한이 있다
# (저장 1,446통 중 8통, 그중 5통은 지적 글에 들어갔다). 문장·항목을 나누기 전에 떼고, 저장 본문은 그대로 둔다.
# 셋이 붙어 있을 때만 쪽머리로 본다: 그 서한의 업체명 → 주소 꼴 → 번호 + page N. 업체명이 없거나 사이에 문장이 있으면
# 본문이 말하는 다른 공장의 FEI·문서 쪽수일 수 있어 남긴다("page 8 of 12" 도 남긴다).
_WL_PAGE_HEADER_TAIL_RE = re.compile(
    r"(?<![\w-])(?:FEI\b[\s:#]*|(?:MARCS-)?CMS\b[\s:#]*|WL\b[\s:#]*)?(?:\d{5,10}|\d{3}-\d{2}-\d{2,3})"
    r",?\s+[Pp]age\s+\d{1,2}(?![\w-]|\.\d|\s+of\b)"
)
_WL_PAGE_HEADER_ADDRESS_RE = re.compile(r"[\s,.]*(?:(?:[A-Z0-9(&][^\s]*|of|and|de|dba)[\s,]+)*")
_WL_PAGE_HEADER_ADDRESS_MAX = 120
_WL_FIRM_ALIAS_RE = re.compile(r"\bd\.?/?b\.?/?a\b\.?|\ba/?k/?a\b|\bformerly\b|[()]", re.I)
_WL_FIRM_SUFFIX_RE = re.compile(
    r"(?:[\s,.]+(?:inc|incorporated|llc|l\.l\.c|ltd|limited|co|company|corp|corporation|pvt|private|n\.v|s\.r\.l|s\.a|gmbh))+[\s,.]*$",
    re.I,
)


def _wl_firm_name_res(firm_name: Any) -> list[re.Pattern[str]]:
    """업체명(과 dba 이름)을 띄어쓰기·구두점 차이를 무시하고 찾는 정규식들. 회사 형태(Inc. 등)는 빼고 견준다."""
    out = []
    for name in _WL_FIRM_ALIAS_RE.split(_compact(firm_name)):
        chars = [c for c in _WL_FIRM_SUFFIX_RE.sub("", name) if c.isalnum()]
        if len(chars) >= 4:
            out.append(re.compile(r"(?<!\w)" + r"[\W_]*".join(map(re.escape, chars)) + r"(?!\w)", re.I))
    return out


def _strip_wl_page_headers(text: str, firm_name: Any) -> str:
    """본문에 낀 쪽머리를 뗀다. 확실하지 않으면 그대로 둔다."""
    names: list[re.Pattern[str]] | None = None
    kept, position = [], 0
    for tail in _WL_PAGE_HEADER_TAIL_RE.finditer(text):
        if names is None:
            names = _wl_firm_name_res(firm_name)
        starts = [match.start() for name in names for match in name.finditer(text, position, tail.start())
                  if tail.start() - match.end() <= _WL_PAGE_HEADER_ADDRESS_MAX
                  and _WL_PAGE_HEADER_ADDRESS_RE.fullmatch(text, match.end(), tail.start())]
        if starts:
            kept.append(text[position:max(starts)].strip())
            position = tail.end()
    if not kept:
        return text
    return " ".join(part for part in (*kept, text[position:].strip()) if part)


def _cut_wl_footer(text: str) -> str:
    match = _WL_FOOTER_MARKERS_RE.search(text)
    if not match:
        return text
    return text[: match.start()].rstrip()


# [2026-12-26] 서한 끝의 회신 안내(기한·보낼 곳·문의처)는 지적이 아닌데 마지막 지적 글에 붙었고, 담당자 이름과 이메일이 함께 공개됐다.
# 'Conclusion' 제목 없이 끝나는 서한은 맺음말 자르기로 못 거른다. 안내 뒤에 법 위반 경고가 이어지는 서한이 많아 뒤를 통째로 자르지 않고,
# 안내 문형으로 시작하는 문장과 그에 바로 이어지는 주소·이름 줄만 뺀다. 저장된 서한 전체의 문장을 읽고 정했다. 문형이 다르면 남긴다.
# 시작점은 기한·이메일·전화가 든 안내 문장이다 — 그 앞의 'Include …' 같은 시정 요구는 지적 내용이다.
_WL_REPLY_SENTENCE_END_RE = re.compile(
    r"[.?!:”\"…]\s+(?=(?:\d{1,2}[.)]\s+)?[A-Z“\"\[•]|\d{3}[A-Z]\s+[A-Z])"
    r"|\S\s+(?=Please notify (?:this office|FDA) in writing\b|FTC Cease and Desist|Upon submission of your response)"      # 마침표 없이 붙은 문장
    r"|@[\w.-]+\s+(?=(?:In addition|Finally),)"
)
_WL_REPLY_ABBREVIATION_RE = re.compile(r"(?:\b(?:U\.S(?:\.C)?|M[rs]s?|Dr|Pharm\.D|Ph\.D|R\.Ph|M\.[DS]|M\.P\.H|No|Inc|Ltd|Co|Corp|D\.C|Jr|Sr|St|[A-Z])\.)$")
_WL_REPLY_SENTENCE_HEAD_RE = re.compile(r"(?:Your?|Please|If|Within|This|We|Include|All|Should|After|Failure|In|It)\b")
_WL_REPLY_DUE = r"(?:within|in)\s+(?:the\s+next\s+)?(?:\w+\s*)?(?:\(?\d+\)?\s*)?-?(?:(?:working|business|calendar)[\s-]+days?|days|hours)\b"
# 회신이 아니라 자료를 내라거나 등록 현황을 확인하라는 요구는 시정 요구다 — 기한이 있어도 남긴다.
_WL_REPLY_DEMAND = (r"(?i:[^.]*\b(?:provide|submit|send)\s+(?!(?:(?:fda|us|this|the|office|agency|your|an?|any|written|formal|electronic)\s+)*"
                    r"(?:response|reply|notification|e-?mail)\b)|respond\b[^.]*\bto\s+(?:confirm|update)\b)")
_WL_REPLY_RE = re.compile(r"""(?:In\ addition,\ |Additionally,\ |Alternatively,\ |Furthermore,\ )?(?:[Pp]lease\ )?(?:
   (?=[^.]*(?i:\b%(due)s))(?!%(demand)s)(?:[Ww]ithin|[Aa]fter\ you\ receive|[Nn]otify|[Rr]espond|[Pp]rovide|[Ss]end|[Ss]ubmit|[Rr]eply|(?:FDA|We|we)\ requests?\ that\ you|You\ (?:should|must)\ (?:respond|notify|reply|provide|submit|send))\b
     .*(?i:\bin\ writing|written|respon[ds]|reply|notif|e-?mail)
 | (?![^.]*\brationale\b)(?:[Ii]nclude|(?:Your|The|This)\ (?:written\ )?(?:response|reply|notification)\ should\ (?:also\ )?(?:include|describe|contain))\b
     .*(?:explanation\ of\ each|each\ step|necessary\ to\ show|copies\ of\ (?:related|relevant)|copy\ of\ this\ letter|unique\ identifier|case\ identification|subject\ line|reference\ )
 | [Ii]f\ you\ (?:cannot|can\ not|are\ unable\ to|need\ additional\ time|do\ not\ believe|believe|think|disagree|have\ (?:any\ |further\ |additional\ )*questions?|should\ have\ (?:any\ )?questions?|receive\ a\ validation\ error)\b
     .*(?:reasons?\ (?:for|and)|reasoning|contact|call|e-?mail|questions)
 | [Ii]f\ (?:the\ )?correct(?:ions?|ive)\b[^.]*cannot\ be\ completed\ within\b.*reason\ for
 | [Rr]efer\ to\ (?:the\ identification\ number\ )?CMS\b.*when\ replying
 | contact\ .{0,250}(?:for\ confirmation\ of\ the\ meeting|using\ the\ information\ below)
 | We\ encourage\ you\ to\ contact\ FDA.{0,120}@.*for\ assistance
 | Upon\ submission\ of\ your\ response\ to\ this\ letter,\ e-?mail\ .*to\ schedule\ a\ meeting
 | [Ii]f\ the\ IRB\ has\ any\ questions
 | With\ regard\ to\ the\ advertising\ claims\ [^.]*within\ .*notify
 | [Ss]hould\ you\ have\ (?:any\ )?questions\b
 | (?:[Dd]irect|[Ss]end|[Ss]ubmit|[Aa]ddress|[Ee]-?mail|[Ff]orward|also\ e-?mail)\ (?:your|any|all|the|an?)\ [^.]*?(?i:response|reply|replies|inquir|correspondence|questions|request\ to)
 | (?:Your|All|Any|The)\ [^.]{0,60}?(?i:response|reply|correspondence|notification)[^.]{0,140}?\ (?:should|must|may|can)\ (?:also\ )?(?:be\ (?:sent|directed|addressed|submitted|e-?mailed|forwarded)|include\ (?:a\ subject|the\ case|CMS|reference))
 | [Ii]dentify\ your\ (?:written\ )?(?:response|reply)\ with
 | (?:[Rr]eference|[Ii]nclude\ reference)\ [^.]*(?:documents|submissions|correspondence|e-?mail)
 | [Yy]ou\ may\ (?:also\ )?e-?mail\ |[Yy]ou\ may\ (?:also\ )?(?:respond|reply)\ by
 | be\ advised\ that\ only\ written\ communications
 | We\ (?:also\ )?request\ that\ you\ send\ a\ copy\ of\ your\ response
 | (?:In\ (?:your\ )?(?:written\ )?response\ to\ this\ letter,\ you|You)\ may\ provide\ (?:additional\ )?information\ for\ our\ consideration
 )""" % {"due": _WL_REPLY_DUE.replace(" ", r"\ "), "demand": _WL_REPLY_DEMAND}, re.X)
_WL_REPLY_CONTACT_RE = re.compile(r"(?i)" + _WL_REPLY_DUE + r"|@|\(?\d{3}\)?[-–. ]\s?\d{3}[-–. ]\d{4}")
_WL_REPLY_ADDRESS_RE = re.compile(r"(?i:new\s+hampshire|silver\s+spring|food\s+and\s+drug\s+administration|compliance\s+officer|division\s+of|office\s+of|document\s+control|building|\bsuite\b|avenue|\bstreet\b|\battn\b|@|\bstop\b|\b\d{5}\b)")
_WL_REPLY_NOT_ADDRESS_RE = re.compile(
    r"(?i)\b(?:is|are|was|were|may|must|should|have|has|did|failed?|we|you|your|violat\w*|request\w*)\b"
)
_WL_REPLY_ADDRESS_NOTE_RE = re.compile(r"(?i)please include.{0,90}$|\S+@\S+")      # 이메일 속 낱말(…Request@)은 문장이 아니다
_WL_REPLY_ADDRESS_MAX = 500


def _wl_reply_sentences(text: str) -> list[str]:
    """이어 붙이면 원문 그대로인 문장 조각."""
    out, start = [], 0
    for match in _WL_REPLY_SENTENCE_END_RE.finditer(text):
        if (_WL_REPLY_ABBREVIATION_RE.search(text[max(start, match.start() - 12):match.start() + 1])
                and not _WL_REPLY_SENTENCE_HEAD_RE.match(text, match.end())):
            continue
        out.append(text[start:match.end()])
        start = match.end()
    return [*out, text[start:]]


def _wl_is_reply_address(sentence: str) -> bool:
    if (len(sentence) >= _WL_REPLY_ADDRESS_MAX
            or _WL_REPLY_NOT_ADDRESS_RE.search(_WL_REPLY_ADDRESS_NOTE_RE.sub("", sentence))):
        return False
    return bool(_WL_REPLY_CONTACT_RE.search(sentence) or _WL_REPLY_ADDRESS_RE.search(sentence)
                or (len(sentence) < 60 and re.search(r"[A-Za-z]{2}", sentence)      # '3.' 은 다음 지적의 번호다
                    and not re.search(r"\b[a-z]{3,}\b", sentence)))


def _drop_wl_reply_guidance(text: str) -> str:
    """회신 안내 문장만 뺀다. 나머지는 글자 그대로 둔다."""
    kept, started, after_reply = [], False, False
    pieces = _wl_reply_sentences(text)
    for piece, following in zip(pieces, pieces[1:] + [""]):
        sentence = piece.strip()
        # 'Such steps may include: 1) …' 이 가리키는 문장과, 할 조치를 직접 적은 문장은 시정 요구의 일부다.
        is_reply = (bool(_WL_REPLY_RE.match(sentence)) and not following.lstrip().startswith("Such steps")
                    and "including steps you will take" not in sentence)
        started = started or (is_reply and bool(_WL_REPLY_CONTACT_RE.search(sentence)))
        after_reply = started and (is_reply or (after_reply and _wl_is_reply_address(sentence)))
        if not after_reply:
            kept.append(piece)
    return "".join(kept).rstrip() if started else text


# [2026-12-10 Exela] 앞 항목이 마침표 없이 끝나는 서한(회신 요구 글머리표 목록의 마지막 줄이 HTML→텍스트
# 변환에서 문장부호 없이 붙는다: "… with these and other remediations 2. Your firm failed to …")은 위 경계에
# 안 걸려 다음 위반 항목이 앞 항목에 통째로 붙었다(Exela: 항목 1+2+B절 머리 = 10,598자 한 행). 경계를
# 넓히면 "; 2. Providing a …" 같은 FDA 정형 하위 목록·날짜 숫자까지 앵커가 되므로, 셋이 **모두** 맞을 때만
# 앵커로 더 인정한다: ① 바로 앞이 공백이고 그 앞이 글자·숫자·닫는 따옴표(세미콜론·쉼표 아님)
# ② 번호 = 직전 앵커 번호 + 1 ③ 항목이 위반 표제 문형으로 시작("Your firm …"·"Failure to …" 등).
_WL_NUMBERED_RELAXED_PREV_RE = re.compile(r"[A-Za-z0-9\"”’\]*] $")
_WL_NUMBERED_RELAXED_HEAD_RE = re.compile(
    r"(?:Your\s+(?:firm|facility|company)\b|You\s+(?:failed|did)\b|Failure\s+(?:to|of)\b|Failed\s+to\b)"
)
# [2026-12-24] 양전자단층촬영 의약품(21 CFR 212) 서한은 항목이 'Procedures to ensure …' 로 시작한다. 순번이 이어질 때만 본다.
# [2026-12-31] 회신 평가 목록의 항목은 'Regarding your …'·'Your responses …'·'In response to …' 로 시작한다. 앞이 닫는 따옴표·대괄호·각주
# 번호·표의 날짜로 끝나면 앞 항목에 통째로 붙었다(저장 서한 1,446통 중 6통).
_WL_NUMBERED_NEXT_HEAD_RE = re.compile(
    r"(?:Procedures\s+to\s+ensure|Regarding\s+(?:your|our|the)|Your|You\s+have|In\s+(?:your\s+)?response)\b")
# [2026-12-24] 소제목·도입구는 마침표 없이 첫 항목에 붙는다('CGMP Violations 1. Your firm …'). 종전엔 항목 1 만 앵커가 안 되어 통째로
# 빠지거나, 항목이 둘이면 서한 전체가 한 덩어리가 됐다(48통). 앞말 + 번호 1 + 위반 표제 문형이 모두 맞을 때만 본다.
# 공장별로 번호가 다시 시작하는 서한은 앞말이 공장 이름이고('… Riverside 1. Your firm'), 503B 서한은 'For example, 1. Your …' 다.
# 따옴표로 끝난 문장 뒤('… medical claims.” 1. Your firm')도 본다 — 종전엔 1번 지적이 빠졌다(저장 서한 전체에서 2통).
# 앞말은 저장된 서한 전체에서 읽고 정했다. 'See item 1. Your firm …' 처럼 항목을 가리키는 말은 소문자라 안 걸린다.
_WL_FIRST_ITEM_PREV_RE = re.compile(r"(?:\b(?:[Vv]iolations|[Dd]eviations|Charges|following|Act|[Ff]or example,|at your facility)|\b[A-Z][A-Za-z]+ (?!Item|Observation|Violation|Number|Finding)[A-Z][a-z]+|[.?!][\"”’]) $")
_WL_FIRST_ITEM_HEAD_RE = re.compile(r"(?:" + _WL_NUMBERED_RELAXED_HEAD_RE.pattern + r"|You\s+firm\b)")
# [2026-12-24] 인체조직(HCT/P) 서한의 위반 목록은 '1) Failure to …' 꼴이다. 시정 권고의 '1) Identifying …' 은 뒤가 Failure 가 아니라 안 걸린다.
_WL_PAREN_ITEM_RE = re.compile(r"(?<![\w(])(\d{1,2})\)\s*(?=Failure\s+(?:to|of)\b)")


_WL_SINGLE_ITEM_LEAD_RE = re.compile(r"^1\.\s+(?=" + _WL_NUMBERED_RELAXED_HEAD_RE.pattern + ")")


# [2026-12-26] 의약품 판매 서한은 제품의 사용법·홍보 글을 그대로 인용하고, 그 안에 '1. Apply … 2. Cover …' 같은 번호가 있다. 이 번호를
# 위반 항목으로 읽어 앞의 위반 설명은 버리고 사용법 한 토막을 지적으로 냈다(8통). 따옴표 개수로는 못 가린다 — 짝이 안 맞는 서한이 흔하다.
# 번호 바로 앞뒤의 따옴표가 '여는 것 · 닫는 것'인지만 본다. 방향은 띄어쓰기로 정한다('right away.“ [from …' 처럼 모양이 틀린 것이 있다).
_WL_QUOTE_MARK_RE = re.compile("[“”\"]")


def _wl_quote_opens(text: str, index: int) -> bool | None:
    """따옴표가 여는 것이면 True, 닫는 것이면 False, 모르면 None."""
    before = text[index - 1] if index else " "
    after = text[index + 1] if index + 1 < len(text) else " "
    space_before = before.isspace() or before in "([…"
    space_after = after.isspace() or after in ".,;:)]"
    if space_before != space_after:
        return space_before
    return {"“": True, "”": False}.get(text[index])


def _wl_inside_quotation(text: str, index: int) -> bool:
    """index 가 인용문 안인가 — 바로 앞 따옴표가 여는 것이고 바로 뒤 따옴표가 닫는 것일 때만."""
    before = max(text.rfind(mark, 0, index) for mark in "“”\"")
    after = _WL_QUOTE_MARK_RE.search(text, index)
    return (before >= 0 and after is not None
            and _wl_quote_opens(text, before) is True and _wl_quote_opens(text, after.start()) is False)


def _wl_numbers_all_quoted(text: str, anchors: list[tuple[int, int]]) -> bool:
    """번호가 모두 인용문 안인가. 진짜 항목이 하나라도 있으면 False — 이미 공개된 항목의 순번(finding_id)을 바꾸지 않는다."""
    return bool(anchors) and (all(_wl_inside_quotation(text, start) for start, _end in anchors)
                              or _wl_numbers_in_claims(text, anchors))


# [2026-12-27] 인용문 안에 닫는 따옴표가 끼어 있으면('2. Antiviral” . . . CARDAMOM OIL') 위의 따옴표 판정이 안 된다. 홍보 문구 예시를 여는
# 문장 뒤에만 번호가 있고 어느 것도 위반 문형으로 시작하지 않으면 제품 글의 번호로 본다. 앞의 위반 판정이 통째로 버려진 서한 2통.
_WL_CLAIMS_LEAD_RE = re.compile(r"(?i)\bexamples? of (?:the )?(?:claims|statements|labeling)[^.:]{0,300}:")


def _wl_numbers_in_claims(text: str, anchors: list[tuple[int, int]]) -> bool:
    lead = _WL_CLAIMS_LEAD_RE.search(text)
    return (lead is not None and anchors[0][0] >= lead.end()
            and not any(_WL_FIRST_ITEM_HEAD_RE.match(text, end) for _start, end in anchors))


def _wl_numbered_anchors(text: str) -> list[tuple[int, int]]:
    anchors = _wl_numbered_candidates(text)
    return [] if _wl_numbers_all_quoted(text, anchors) else anchors


# [2026-12-29] 'OOS No. 14. The scope …'·'FD&C Red No. 3. We recommend …'·'SOP …, Rev. 00. However …' 의 수는 앞말에 딸린 번호다.
# 항목 번호로 읽어 그 자리에서 글이 끊겼다(저장 서한 1,446통 중 3통).
_WL_REFERENCE_NUMBER_PREV_RE = re.compile(r"\b(?:Nos?|Rev)\. $")


def _wl_numbered_candidates(text: str) -> list[tuple[int, int]]:
    anchors: list[tuple[int, int]] = []
    last_number = 0
    for match in _WL_NUMBERED_ITEM_RE.finditer(text):
        start = match.start()
        if _WL_REFERENCE_NUMBER_PREV_RE.search(text[max(0, start - 6):start]):
            continue
        number = int(match.group(1))
        if start == 0 or text[max(0, start - 2):start] in _WL_NUMBERED_BOUNDARY_OK:
            anchors.append((start, match.end()))
            last_number = number
        elif (anchors and number == last_number + 1
              and _WL_NUMBERED_RELAXED_PREV_RE.search(text[max(0, start - 2):start])
              and _WL_NUMBERED_RELAXED_HEAD_RE.match(text, match.end())):
            anchors.append((start, match.end()))
            last_number = number
        elif (anchors and number == last_number + 1
              and _WL_NUMBERED_RELAXED_PREV_RE.search(text[max(0, start - 2):start])
              and _WL_NUMBERED_NEXT_HEAD_RE.match(text, match.end())):
            anchors.append((start, match.end()))
            last_number = number
        elif (number == 1 and _WL_FIRST_ITEM_PREV_RE.search(text[max(0, start - 60):start])
              and _WL_FIRST_ITEM_HEAD_RE.match(text, match.end())):
            anchors.append((start, match.end()))
            last_number = number
    return anchors


def _wl_paren_anchors(text: str) -> list[tuple[int, int]]:
    """'1) Failure to …' 목록. 1 부터 순서대로 이어지는 것만."""
    anchors: list[tuple[int, int]] = []
    for match in _WL_PAREN_ITEM_RE.finditer(text):
        if int(match.group(1)) == len(anchors) + 1:
            anchors.append((match.start(), match.end()))
    return anchors


def _wl_item_anchors(text: str) -> list[tuple[int, int]]:
    """'N.' 목록과 'N)' 목록을 함께. 한 서한에 둘 다 있으면(인체조직 위반 + 의약품 위반) 어느 쪽도 버리지 않는다."""
    numbered, paren = _wl_numbered_anchors(text), _wl_paren_anchors(text)
    return sorted({*numbered, *paren}) if len(paren) >= 2 else numbered


def _wl_heading_anchors(text: str) -> list[tuple[int, int]]:
    anchors: list[tuple[int, int]] = []
    for match in _WL_HEADING_RE.finditer(text):
        start = match.start(1)
        if start == 0 or text[max(0, start - 2):start] in _WL_HEADING_BOUNDARY_OK or text[max(0, start - 1):start] == "\n":
            anchors.append((start, match.end(1)))
    return anchors


# [2026-12-25] 번호 목록이 있는 서한은 소제목을 보지 않아, 마지막 제조 위반 항목에 뒤따르는 '미승인 신약'·'허위표시'·'의약품 목록 등록'
# 절이 통째로 붙었다(공개된 지적 51건을 읽어 확인). 번호 항목 뒤에 이 제목이 나오면 거기서 끊고 별개의 위반으로 낸다.
# 제목 글자 그대로만 본다 — 소문자로 이어지는 본문의 'misbranding violations' 는 안 걸린다.
# [2026-12-27] 제목이 단수('Misbranded Drug Violation')인 서한 7통도 같은 까닭으로 붙어 있어 단수도 제목으로 본다.
# 제목 앞의 제품군·등록 말('External Analgesics …', 'Establishment Registration and …')도 제목이다 — 빼면 앞 지적 끝에 남는다.
_WL_DRUG_SECTION_NAME = r"(?:Unapproved New Drugs?|Misbranded Drugs?|Misbranding(?: Drugs?)?|Drug Listing)"
_WL_DRUG_SECTION_RE = re.compile(
    r"(?:(?<=[.!?\]\"”)] )(?:[A-Z][A-Za-z]+ (?:and )?){1,3}?)?(?<!\w)" + _WL_DRUG_SECTION_NAME
    + r"(?: (?:Violations?|Charges?))?(?:(?:,| and|, and) " + _WL_DRUG_SECTION_NAME
    + r")* (?:Violations?|Charges?)(?=\s+[A-Z(\"“‘'])")
_WL_SECTION_CATEGORIES = ("labeling_packaging", "regulatory_reporting")
# [2026-12-27] 'Violations' 로 끝나지 않는 절 제목과, 의약품 표시 말고 현장 보고·부작용 보고·실사 거부를 따로 둔 제목. 조제업체 서한은
# 'Unapproved New Drug Products' 처럼 적는다. 이 제목을 몰라 다른 위반(CGMP 등)의 끝에 붙어 있었다(66건). 문장이 끝난 자리에서만 본다.
_WL_OTHER_SECTION_RE = re.compile(
    r"(?:(?<=[.!?\]\"”)] )|(?<=being adulterated )|(?<=\(timepoint\) )|(?<=#_edn\d ))"
    r"(?:[A-Z]\. )?(?:Violations of the (?:FDCA|FD&C Act) )?"
    r"(?:Unapproved New Drug(?:s| Products| and Misbranding Violations)|Unapproved Drugs|Misbranded Drug(?:s| Products)"
    r"|Misbranding and (?:Registration/)?Listing Violations|Drug Registration and Listing(?! System)"
    r"|Field Alert Reporting(?: Violations)?|Failure to Report Adverse Events"
    r"|Access to Information During Inspection|(?:Delaying, Denying, Limiting, or Refusing a Drug|Limiting the) Inspection)"
    r"(?:(?=\s+[A-Z(\"“‘'])|(?<=and Misbranding Violations)(?=\s))")
_WL_REPORTING_TITLE_RE = re.compile(r"Listing|Field Alert|Adverse Events")
_WL_REFUSAL_TITLE_RE = re.compile(r"Access to Information|(?:Limiting|Refusing)\b.* Inspection")
_WL_NEXT_LETTER_RE = re.compile(r" [A-Z]\.\s*$")          # 다음 절의 'D. ' 만 끝에 남은 것


def _wl_section_anchors(text: str, items: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """번호 항목 뒤에 나오는 의약품 위반 절의 제목.

    'Unapproved New Drug and Misbranding Violations' 처럼 묶은 제목 아래에는 제품 문구 인용이 오고, 그 문구가 왜 위반인지는
    바로 다음의 'Unapproved New Drug Violations' 절이 말한다. 둘을 가르면 인용만 남은 지적이 생기므로 한 건으로 잇는다. 같은 제목이 되풀이될 때도 같다.
    """
    out: list[tuple[int, int]] = []
    unapproved = False                       # 바로 앞 절이 미승인 신약 절인가
    for match in sorted([*_WL_DRUG_SECTION_RE.finditer(text), *_WL_OTHER_SECTION_RE.finditer(text)], key=lambda m: m.start()):
        if out and match.start() < out[-1][1]:
            continue
        if not items or match.start() <= items[0][0]:
            continue
        heading = match.group()
        if unapproved and re.match(r"(?:[A-Z]\. )?Unapproved", heading):
            if match.start() - out[-1][1] <= 1:
                out[-1] = (out[-1][0], match.end())
            continue
        out.append((match.start(), match.end()))
        unapproved = "Unapproved" in heading
    return out


# [2026-12-26] 번호 항목 **앞에** 'Insanitary Conditions' 절을 따로 둔 서한이 있다. 벌레·설치류·파손 시설 관찰이 여기에만 적혀 있는데
# 첫 번호 앞이라 머리말로 보고 버렸다(9통). 이 제목이 문장 첫머리에 있고 뒤에 번호 항목이 올 때만 별개의 지적으로 낸다.
_WL_INSANITARY_RE = re.compile(r"(?:^|(?<=[.:] ))Insanitary Conditions(?= (?:Your|The) )")
_WL_CGMP_SECTION_RE = re.compile(r"(?:\b[A-Z]\. )?\bCGMP (?:Violations|Deviations|Noncompliance)(?= (?:[A-Z]|\d))")


def _wl_insanitary_section(text: str) -> str:
    """첫 번호 항목 앞의 'Insanitary Conditions' 절(제목과 다음 절 제목은 뺀다). 없으면 빈 문자열."""
    anchors = _wl_item_and_section_anchors(text)
    match = _WL_INSANITARY_RE.search(text, 0, anchors[0][0]) if anchors else None
    if match is None:
        return ""
    end = _WL_CGMP_SECTION_RE.search(text, match.end(), anchors[0][1])
    return text[match.end():end.start() if end else anchors[0][0]].strip()


# [2026-12-27] 위반은 번호 없이 적고 'Corrective Actions' 절의 회신 평가에만 번호를 단 서한이 있다. 번호만 보면 위반은 모두 빠지고
# 회신 평가만 지적으로 남는다. 첫 번호가 그 절 뒤에 있을 때만, 앞의 비위생 관찰과 조항을 괄호로 든 문장을 하나씩 지적으로 낸다.
_WL_CORRECTIVE_SECTION_RE = re.compile(r"\b(?:[A-Z]\. )?Corrective Actions?(?= We )")
_WL_INSANITARY_LEAD_RE = re.compile(r"(?:FDA|The) investigators? (?:also )?noted that drug products[^.]*?insanitary conditions")
_WL_CGMP_LEAD_RE = re.compile(r"FDA investigators? also noted CGMP violations")
_WL_CITED_SENTENCE_RE = re.compile(r"(?:Your firm|You) (?:failed|did not)\b[^.]*?\(21 CFR 21[01]\.[^.;]*?\)\.")


def _wl_unnumbered_violations(text: str) -> list[str]:
    """회신 평가에만 번호가 있는 서한의 위반. 그런 서한이 아니면 빈 목록."""
    anchors = _wl_item_and_section_anchors(text)
    section = _WL_CORRECTIVE_SECTION_RE.search(text)
    if not anchors or section is None or anchors[0][0] < section.start():
        return []
    head = text[:section.start()]
    cgmp = _WL_CGMP_LEAD_RE.search(head)
    insanitary = _WL_INSANITARY_LEAD_RE.search(head, 0, cgmp.start() if cgmp else len(head))
    out = [head[insanitary.start():cgmp.start() if cgmp else len(head)].strip()] if insanitary else []
    return out + [m.group() for m in _WL_CITED_SENTENCE_RE.finditer(head, cgmp.start() if cgmp else 0)]


# [2026-12-27] 첫 번호 항목 **앞에** 번호 없이 적힌 위반. 앞을 머리말로 보고 버려, 서한의 가장 무거운 판정이 통째로 빠져 있었다.
#  - 무허가 생물의약품: 인체세포·조직 제품이 허가(BLA) 없이 유통됐다는 판정. 제조 결함보다 앞에 온다.
#  - 503A·503B 조건 불충족: 조제 의약품이 면제 조건을 못 갖췄다는 절. 조건이 번호로 나뉜 서한은 그 번호가 이미 지적이라 해당하지 않는다.
#  - 실사 제한·거부.
_WL_UNLICENSED_RE = re.compile(r"(?:subjects? of (?:an )?approved|approved) (?:biologics license applications?|BLA)")
_WL_UNLICENSED_END_RE = re.compile(
    r"(?:(?:CGMP(?: and/or CGTP)?|Current Good Manufacturing Practice) Violations )?"
    r"(?:Additionally, during the inspection|FDA’s inspections? of your|During the inspection, FDA investigators also documented)")
_WL_CONDITION_RE = re.compile(
    r"Failure to Meet the Conditions of Section 503[AB] (?P<body>During the inspection.*?)"
    r" (?=In the remainder of this letter|Specific violations are described below)")
_WL_REFUSAL_RE = re.compile(
    r"Your firm (?:limited|delayed|denied|refused)[^.:]{0,40} the (?:FDA )?inspection as follows:.*?501\(j\) of the FD&C Act\.")


def _wl_opening_violations(text: str) -> list[tuple[str, str]]:
    """첫 번호 항목 앞에 번호 없이 적힌 위반의 (분류용 절 이름, 글). 번호 있는 서한이 아니면 빈 목록."""
    anchors = _wl_item_and_section_anchors(text)
    if not anchors:
        return []
    head = text[:anchors[0][0]]
    out = []
    verdicts = list(_WL_UNLICENSED_RE.finditer(head))
    end = _WL_UNLICENSED_END_RE.search(head, verdicts[-1].end()) if verdicts else None
    if end:
        out.append(("Unapproved New Drug", head[:end.start()].strip()))
    out += [("Unapproved New Drug", m.group("body")) for m in _WL_CONDITION_RE.finditer(head)]
    out += [("documentation_records", m.group()) for m in _WL_REFUSAL_RE.finditer(head)]
    return out


# [2026-12-27] 임상·비임상시험 서한은 'We wish to emphasize the following:' 뒤에 위반과 조항을 적고, 번호는 그 사례에만 단다.
# 번호부터 자르면 무엇을 어겼는지 없는 사례만 남는다. 그 문단을 첫 사례 앞에 붙인다.
_WL_CHARGE_MARK_RE = re.compile(r"\bemphasize the following\s*:")
_WL_CHARGE_MIN_CHARS = 40


def _wl_charge_lead(text: str) -> str:
    """첫 번호 사례 앞의 위반 문단. 없으면 빈 문자열."""
    anchors = _wl_item_and_section_anchors(text)
    mark = _WL_CHARGE_MARK_RE.search(text, 0, anchors[0][0]) if anchors else None
    lead = text[mark.end():anchors[0][0]].strip() if mark else ""
    return lead if len(lead) > _WL_CHARGE_MIN_CHARS else ""


def _wl_span(text: str, start: str, end: str) -> str:
    """start 로 시작해 end 로 끝나는 구간. 어느 한쪽이라도 없으면 빈 문자열."""
    begin = text.find(start)
    finish = text.find(end, begin) if begin >= 0 else -1
    return text[begin:finish + len(end)] if finish >= 0 else ""


def _wl_section_headings(text: str) -> list[str]:
    """_split_wl_violation_blocks 와 같은 순서로, 각 블록이 의약품 위반 절이면 그 제목, 아니면 빈 문자열."""
    sections = {start: text[start:end] for start, end in _wl_section_anchors(text, _wl_item_anchors(text))}
    return [sections.get(start, "") for start, _end in _wl_item_and_section_anchors(text)]


# [2026-12-26] 번호 없이 소제목으로만 나뉜 서한은 첫 소제목 앞을 머리말로 보고 버린다. 그런데 의약품 판매 서한은 제품 문구 인용
# (사용 목적의 근거)과 안전성 우려를 소제목 **앞에** 적고, 첫 절을 'Based on the above labeling evidence …' 로 시작한다.
# 앞을 버리면 '위 근거'가 없는 지적이 된다(12통). 첫 절이 스스로 앞을 가리킬 때만 앞부분을 붙인다 — 그 밖의 머리말은 종전대로 버린다.
_WL_POINTS_ABOVE_RE = re.compile(r"\s*Based on the above\b")
# FDA 가 제품을 직접 구했다는 사실(시료 확보, 주문했더니 다른 표시의 제품이 왔다)도 머리말에만 적힌다. 절은 그 시료의 검사 결과부터 말하므로
# 앞을 버리면 어디서 구한 제품인지 사라진다. 검토 시기·불량 판정 같은 정형 머리말은 여기 해당하지 않는다.
_WL_PRODUCT_OBTAINED_RE = re.compile(r"\bFDA (?:obtained|purchased|attempted to purchase)\b")


def _wl_evidence_lead(text: str) -> str:
    """첫 소제목 절이 '위 근거'를 가리키거나 앞부분에 FDA 가 제품을 구한 사실이 있으면 그 앞부분 전체, 아니면 빈 문자열."""
    if _wl_item_and_section_anchors(text):
        return ""
    anchors = _wl_heading_anchors(text)
    if len(anchors) < 2:
        return ""
    lead = _compact(text[:anchors[0][0]])
    return lead if _WL_POINTS_ABOVE_RE.match(text, anchors[0][1]) or _WL_PRODUCT_OBTAINED_RE.search(lead) else ""


def _wl_evidence_headings(text: str) -> list[str]:
    """근거를 붙인 서한의 소제목 가운데 의약품 위반 절의 제목. 나머지는 빈 문자열.

    번호 있는 서한과 같은 기준으로 분류하기 위해서다. 제품 이름의 'sterile' 이 무균 지적으로 읽혔다."""
    return [text[start:end] if re.match(_WL_DRUG_SECTION_NAME, text[start:end]) else ""
            for start, end in _wl_heading_anchors(text)]


def _wl_section_category(heading: str, block: str) -> str:
    """의약품 위반 절의 분류. 제품 문구의 낱말('sterile', 'components')이 제조 분류로 읽히지 않게 한다.

    [2026-12-26] 허위표시·미승인 신약은 둘 다 표시/포장이다 — 이미 공개된 같은 종류의 글이 대부분 그렇게 분류돼 있다.
    '기타'로 두면 같은 위반이 두 분류로 갈려 분류로 찾는 사람이 절반을 놓친다."""
    if heading in gf.FINDING_CATEGORY_CODES:     # 자리표가 분류를 바로 적은 것
        return heading
    if _WL_REFUSAL_TITLE_RE.search(heading):
        return "documentation_records"
    if _WL_REPORTING_TITLE_RE.search(heading):
        return "regulatory_reporting"
    code = gf.classify_finding_category(block)
    if heading.startswith("Insanitary"):     # 해충·파손 시설 관찰은 설비/시설이다. 앞 480자의 소비자 불만·배기 필터 낱말로 갈리지 않게 한다
        return code if code in ("aseptic_sterility_assurance", "contamination_control") else "equipment_facility"
    if code in _WL_SECTION_CATEGORIES:
        return code
    return "labeling_packaging"


def _wl_item_and_section_anchors(text: str) -> list[tuple[int, int]]:
    """번호 항목과 그 뒤의 의약품 위반 절. 둘을 합쳐 둘이 안 되면 빈 목록(번호가 하나뿐이어도 그것이 위반 문장이고 뒤에 절이 있으면 가른다)."""
    items = _wl_item_anchors(text)
    if len(items) == 1 and not re.match(r"Your?\b", text[items[0][1]:]):      # 각주 번호일 수 있다
        return []
    anchors = sorted({*items, *_wl_section_anchors(text, items)})
    return anchors if len(anchors) >= 2 else []


# [2026-12-29] 번호가 1 부터 다시 시작하는 서한은 그 앞에 다음 목록의 제목이나 공장 이름이 마침표 없이 온다('… download ). Ultra Seal
# Corporation 1. Your firm …'). 앞 지적의 끝에 붙어 있었다(저장 서한 중 2통 3건). 문장이 끝난 뒤 첫 글자가 대문자인 낱말만 이어질 때만 뗀다.
_WL_NEXT_LIST_TITLE_RE = re.compile(r"(?<=[.?!] )(?:[A-Z][A-Za-z]+ ){2,8}$")
# 번호가 이어지는 중간에도 절 제목이 낀다("2. … should be included. Finished Drug Product CGMP Violations 3. Your firm …"). 회사·제품 이름과
# 헷갈리지 않게 Violations·Deviations 로 끝나는 제목만 뗀다. "III. Conclusion" 은 맺음말을 자른 뒤 절 번호만 남는다.
_WL_MID_LIST_TITLE_RE = re.compile(r"(?<=[.?!] )(?:[A-Z][A-Za-z]+ ){1,8}(?:Violations|Deviations) $")
# [2026-12-31] 조제업체 서한의 절은 글자로 센다("… comprehensive evaluation. E. Conclusion"). 문장이 끝난 자리(각주 번호 뒤 포함)에서만
# 떼므로 "hepatitis E." 는 그대로다.
_WL_TRAILING_SECTION_NUMBER_RE = re.compile(r"(?:(?<=[.?!)] )(?:[IVX]{1,5}|[A-H])|(?<=[.?!] \d )[A-H])\.\s*$")


def _split_wl_violation_blocks(text: str) -> list[str]:
    """(우선순위 degrade) 번호 리스트 -> 섹션 헤딩 -> [] (호출부가 통짜 1건으로 되돌린다).

    각 anchor 는 (label_start, content_start): label_start 는 다음 anchor 를 만나기 전까지
    "이전 블록"의 끝 경계로, content_start 는 "이 블록" 자신의 시작(번호/헤딩 잔여를 뗀 지점)으로
    쓰인다.
    """
    anchors = _wl_item_and_section_anchors(text) or _wl_heading_anchors(text)
    if len(anchors) < 2:
        return []
    blocks = []
    for index, (_label_start, content_start) in enumerate(anchors):
        end = anchors[index + 1][0] if index + 1 < len(anchors) else len(text)
        block = text[content_start:end]
        if re.match(r"1\. ", text[end:]):
            block = _WL_NEXT_LIST_TITLE_RE.sub("", block)
        if re.match(r"\d{1,2}\. ", text[end:]):
            block = _WL_MID_LIST_TITLE_RE.sub("", block)
        block = _WL_TRAILING_SECTION_NUMBER_RE.sub("", block)
        blocks.append(block)
    return blocks


# 위반 예시 목록 머리. 위반·결함을 직접 가리키는 말이 있어야 한다 — "Examples of claims … include:" 같은
# 제품 홍보 문구 인용 목록은 A-S1 게이트 대상이라 여기 걸리면 안 된다.
_WL_EXAMPLE_LIST_LEAD_RE = re.compile(
    r"\b(?:examples?|instances?)\s+of\s+(?:this|these|the|such)\s+(?:failures?|violations?|deficienc\w*)\b"
    r"[^.:]{0,120}:\s*$",
    re.I,
)


def _wl_example_list_flags(text: str) -> list[bool]:
    """_split_wl_violation_blocks 와 같은 순서로, 각 블록이 '위반 예시 목록'의 항목인지.

    번호 앵커일 때만 본다: 번호 1 앵커 바로 앞(300자 안)이 위반 예시 목록 머리로 끝나면 그 목록이 시작되고,
    번호가 1씩 이어지는 동안 유지된다. 헤딩 앵커·앵커 부족이면 모두 False(종전 동작).
    """
    anchors = _wl_item_and_section_anchors(text)
    flags: list[bool] = []
    active, previous = False, 0
    for label_start, _content_start in anchors:
        label = re.match(r"\d+", text[label_start:])
        if label is None:                    # 의약품 위반 절의 제목 — 목록이 끝났다
            flags.append(False)
            active, previous = False, 0
            continue
        number = int(label.group())
        if number == 1:
            active = bool(_WL_EXAMPLE_LIST_LEAD_RE.search(text[max(0, label_start - 300):label_start]))
        elif number != previous + 1:
            active = False
        flags.append(active)
        previous = number
    return flags


def _wl_block_parts(raw_block: str, *, cut_off: bool = False) -> tuple[str, str, str] | None:
    """블록 1개 -> (조항추출용 원문 전체, 표시용 finding_text) 또는 미완결 조각이면 None.

    excerpt(1500자) 절단으로 마지막 블록이 문장 중간에서 잘리는 경우(`...data, i`)를 짧고
    미완결이면 버린다(<40자 + 문장부호 없음). 길면 -- 잘렸어도 -- 정보가 있으니 보존한다.
    """
    block = _compact(raw_block)
    if not block:
        return None
    ends_with_terminal = block[-1] in ".?!\""
    if not ends_with_terminal and len(block) < _WL_FRAGMENT_MIN_CHARS:
        return None
    return (block,
            _cap_wl_block_text(block, ends_with_terminal, cut_off=cut_off),
            _legacy_cap_for_classify(block, ends_with_terminal))


def _legacy_cap_for_classify(block: str, ends_with_terminal: bool) -> str:
    """[WL 절단 수리 · A-3 재설계] **분류기에만** 주는 입력 -- 옛 480자·단어경계 절단을 그대로 재현.

    이 함수의 존재 이유는 하나다: **표시를 고치면서 분류를 건드리지 않기 위해서**다.

    처음엔 반대로 갔다 -- "분류기가 잘린 글을 보는 건 이상하니 전체 본문을 보게 하자"고
    판단했다. 실측이 그 판단을 뒤집었다. 경고서한은 **앞부분이 실제 위반 서술이고 뒷부분이
    FDA 표준 시정권고 정형문**이다("customer notifications and product recalls... CAPA",
    "thorough review of production (e.g., batch manufacturing records...)", "Data Integrity
    Remediation ..." 등이 편지마다 그대로 반복된다). 분류 입력을 넓히면 분류기가 위반문이
    아니라 그 정형문을 집는다 -- 27건을 표본으로 읽어 확인했다(예: "failed to establish an
    adequate quality control unit..."(품질부서 감독)이 "completion and efficacy of all
    CAPAs..."(정형문) 때문에 deviation_capa 로 뒤집혔다).

    ★규모(2026-08-05 전 조각 2,631건 실측): 분류 입력을 상한 6000 표시문자열로 바꾸면
    **1,282건(48.7%)**, 전체 본문으로 바꾸면 1,288건의 카테고리가 달라진다. 즉 상한을
    올리는 것만으로 WL 카테고리 통계의 절반이 조용히 뒤집힌다. 단순 앞 480자(prefix)도
    옛 값과 127건 어긋난다 -- 옛 절단은 단어 경계로 되돌리고 꼬리 구두점을 떼기 때문이다.
    그래서 "비슷한 것"이 아니라 **옛 알고리즘 그대로**를 쓴다(차이 0 을 구조로 보장).

    즉 480 캡은 우연히 **정형문 차단기** 노릇을 하고 있었다. 그 효과를 잃지 않으려고
    분류 경로만 옛 동작에 묶어 둔다. 제대로 된 해법은 정형문 자체를 걷어내고 분류하는
    것이지만 그건 별도 작업이다 -- 이 수리의 범위는 **표시 절단**이고, 재분류는 측정·검토를
    따로 거쳐야 할 변경이다.
    """
    if len(block) <= _WL_CLASSIFY_CHAR_CAP:
        return block if ends_with_terminal else block.rstrip(" .,;:") + "…"
    truncated = block[:_WL_CLASSIFY_CHAR_CAP]
    cut = truncated.rfind(" ")
    if cut > 0:
        truncated = truncated[:cut]
    return truncated.rstrip(" .,;:") + "…"


# [2026-12-23] 번호 없는 통짜 서한은 본문 **전체**로 분류한다(위 480자 차단기를 안 탄다). 미승인 신약·허위표시
# 서한에서 맺음말의 "promotional materials", 제품 주소·이름의 "sterile", 효능 문구의 "components" 가
# 원료·무균 지적으로 읽혔다. 낱말을 하나씩 빼면 다음 낱말("genetic material")이 또 걸리므로, 제조 위반을
# 말하지 않는 서한은 제조 분류를 받지 않게 한다.
_WL_MANUFACTURING_RE = re.compile(
    r"\bCGMP\b|good manufacturing|21\s+C\.?F\.?R\.?\s+(?:parts?\s+)?21[01]\b|insanitary|501\(a\)\([12]\)", re.I)
# 식품첨가물(402)·동물용 미승인 신약(501(a)(5))의 "adulterated" 는 제조 위반이 아니다.
_WL_NON_CGMP_ADULTERATION_RE = re.compile(r"\b402\(a\)|\b501\(a\)\(5\)")
_WL_MARKETING_RE = re.compile(r"unapproved new drug|misbranded|\b505\(a\)", re.I)
_WL_DRUG_LISTING_RE = re.compile(r"drug listing", re.I)
# 명사 "misbranding" 은 세지 않는다 — 동종요법 서한의 안내문("…requirements related to adulteration, misbranding,
# or FDA approval")에만 나온 서한이 허위표시 위반으로 읽혔다.
_WL_MISBRANDED_RE = re.compile(r"misbranded|\b502\([a-z]", re.I)


# [2026-12-23] 첫머리에 무엇을 문제 삼는지 적는 세 갈래. 앞 480자에는 등록 안내("human drug manufacturer", "facility")와
# 제품 이름만 있어 문서화·설비·원료로 읽혔다. 공개된 행을 모두 읽어 정했다.
#   · FDA 가 제품을 시험해 함량 미달·메탄올·불순물이 나온 서한(시험 결과로 불량이라고 한 글) → 시험실/품질관리
#   · 처방약 광고의 허위·오인 주장(OPDP) → 표시/포장
#   · FDA 의 기록 요청(704(a)(4))에 답하지 않은 서한 → 문서화/기록관리
_WL_FDA_TESTED_RE = re.compile(
    r"FDA\)? (?:conducted|performed) testing of|results of (?:the )?FDA(?:['’]s)? laboratory testing", re.I)
# 미생물·비위생(501(a)(1)·501(a)(2)(A))을 든 서한은 시험 부적합이 아니라 오염·무균 문제라 종전 분류에 맡긴다.
_WL_FILTH_CHARGE_RE = re.compile(r"501\(a\)\((?:1\)|2\)\(A\))")
_WL_PROMOTION_RE = re.compile(
    r"Office of Prescription Drug Promotion|promotional communication|Direct-to-Consumer broadcast advertisement|sponsored links? misbrand", re.I)
_WL_RECORDS_REFUSED_RE = re.compile(
    r"attempted communications or otherwise provide the requested records"
    r"|(?:failed to|did not) respond to the (?:section )?704\(a\)\(4\)"
    r"|refused to provide the (?:duly )?requested records", re.I)
# [2026-12-25] 약액을 멸균하는 필터·장비의 부적합과 완전성 시험 누락은 멸균 보증 문제다. 장비에 붙은 'label' 이 표시/포장으로 읽혔다.
_WL_STERILIZING_RE = re.compile(r"\b(?:used?|using)\b[^.]{0,80}? to sterilize [^.]{0,40}?\bdrug (?:products?|solutions?)\b", re.I)
_WL_SUBJECT_LEAD_CHARS = 1500


def _wl_subject_category(block: str) -> str:
    """첫머리가 밝힌 문제로 정하는 분류. 해당 없으면 빈 문자열(종전 분류를 쓴다)."""
    if re.search(r"21 CFR 21[01]\.\d", block[:_WL_CLASSIFY_CHAR_CAP]):
        return ""                          # 조항을 들고 시작하는 지적은 그 조항의 위반이다
    lead = block[:_WL_SUBJECT_LEAD_CHARS]
    if _WL_STERILIZING_RE.search(lead):
        return "aseptic_sterility_assurance"
    if _WL_FDA_TESTED_RE.search(lead) and "adulterated" in lead and not _WL_FILTH_CHARGE_RE.search(lead):
        return "qc_lab_controls"
    if _WL_PROMOTION_RE.search(lead) and re.search(r"misbrand|misleading", block, re.I):
        return "labeling_packaging"
    return "documentation_records" if _WL_RECORDS_REFUSED_RE.search(block) else ""


# [2026-12-27] FDA 가 위반을 밝히는 정형 문장으로 정하는 분류. 낱말 규칙은 앞 480자에 낱말 하나("facility", "recall",
# "investigations", "sterile")만 있어도 그 분류로 읽어, 품질부서 책임·공정관리·시험실 관리 위반이 불만·일탈·설비로 갔다.
# 공개된 경고서한 글을 모두 대조해 정했다. 경고서한에만 쓴다 — 483 등 다른 기관이 쓰는 공용 낱말 규칙은 그대로다.
_WL_CHARGE_RES = tuple((code, re.compile(pattern, re.I)) for code, pattern in (
    ("quality_unit_oversight",
     r"quality (?:control )?unit (?:has |have |had )?(?:failed|did not|fails) (?:to )?(?:adequately |fully |effectively )?exercise"
     r"|failure of your quality unit to exercise"
     r"|(?:lacks?|lacked|fail\w* to (?:have|establish)) (?:an? )?(?:adequate )?quality (?:control )?unit\b"
     r"|responsibilities and procedures applicable to the quality (?:control )?unit"),
    ("process_validation", r"written procedures? for production and process controls?,? designed to assure"),
    ("qc_lab_controls",
     r"establish(?:ment of)? laboratory controls that include"
     r"|required laboratory control mechanisms"
     r"|acceptance criteria for the sampling and testing conducted by the quality control unit"
     r"|appropriate laboratory determination of satisfactory conformance|appropriate laboratory testing, as necessary"
     r"|accuracy, sensitivity, specificity,? and reproducibility of (?:(?:its|your|the|all) )?test methods"),
    ("material_supplier_control",
     r"withhold (?:from use )?each lot of components|each lot of components\b[^.]{0,60}withheld from use"
     r"|at least one (?:specific )?(?:identity )?test to verify the identity of each component"
     r"|samples of each component for identity"),
))
# 무균 위반을 함께 든 문장은 무균, 세척을 다룬 공정관리 위반은 세척으로 둔다.
_WL_CHARGE_STERILE_RE = re.compile(r"microbiological contamination of drug products purporting|211\.113|211\.167|\b610\.12\b", re.I)
_WL_CHARGE_CLEANING_RE = re.compile(r"\bclean", re.I)
_WL_503B_RES = (
    ("material_supplier_control", re.compile(r"(?:is|was) not a registered establishment under section 510", re.I)),
    ("regulatory_reporting", re.compile(
        r"adverse event reports? to (?:the )?FDA|submit (?:a )?reports? to (?:the )?FDA\b.{0,160}identifying the drug products", re.I)),
    ("labeling_packaging", re.compile(
        r"drug products?\b.{0,260}?\bdid not (?:include|contain|bear)\b.{0,200}?\bon the (?:label|container)", re.I)),
)
_WL_WEBSITE_RE = re.compile(r"\b(?:review of|reviewed) .{0,80}\bwebsite", re.I)


def _wl_charge_category(block: str, code: str) -> str:
    """첫머리의 정형 위반 문장으로 정한 분류. 해당 없으면 종전 분류(code)."""
    head = _legacy_cap_for_classify(block, True)      # 판정에만 쓰는 앞부분 — 저장 글은 자르지 않는다
    hits = [(m.start(), charge) for charge, regex in _WL_CHARGE_RES for m in [regex.search(head)] if m]
    if hits:
        charge = min(hits)[1]
        if code == "data_integrity" or (code == "aseptic_sterility_assurance" and _WL_CHARGE_STERILE_RE.search(head)):
            return code
        if code == "cleaning_validation" and charge == "process_validation" and _WL_CHARGE_CLEANING_RE.search(head):
            return code
        return charge
    facility = re.search(r"\b(?:your|the) facility", head, re.I)
    if facility and facility.end() <= 200:            # 외주조제시설(503B) 표시·보고 위반
        for charge, regex in _WL_503B_RES:
            if regex.search(head):
                return charge
    if (_WL_WEBSITE_RE.search(head) and not re.search(r"\binvestigators?\b|insanitary", block, re.I)
            and re.search(r"\b502\((?:a|bb)\)", block) and re.search(r"false or misleading|misbranded", block, re.I)):
        return "labeling_packaging"
    return code


def _wl_whole_body_category(body: str) -> str:
    """번호 없는 통짜 서한의 분류. 판매·표시 위반만 말하는 서한이면 제조 분류 대신 표시/포장(허위표시)·규제보고(목록 신고)·기타."""
    code = gf.classify_finding_category(body)
    manufacturing = _WL_MANUFACTURING_RE.search(body) or (
        "adulterated" in body.lower() and not _WL_NON_CGMP_ADULTERATION_RE.search(body))
    if manufacturing or not _WL_MARKETING_RE.search(body):
        return code
    if len(_WL_DRUG_LISTING_RE.findall(body)) >= 3 and "510(j)" in body:
        return "regulatory_reporting"      # 의약품 목록 신고 위반만 다루는 서한("validation error" 안내가 밸리데이션으로 읽혔다)
    if code in ("labeling_packaging", "other_quality_system"):
        return code
    return "labeling_packaging" if _WL_MISBRANDED_RE.search(body) else "other_quality_system"


def _wl_block_looks_unsplit(block: str) -> bool:
    """신호 전용: 6,000자를 넘으면 한 위반이 아니라 미분해 블록일 가능성이 크다. 저장엔 영향 없음."""
    return len(block) > _WL_BLOCK_UNSPLIT_THRESHOLD


def _cap_wl_block_text(block: str, ends_with_terminal: bool, *, cut_off: bool = False) -> str:
    """finding_text 로 저장할 블록 본문 -- [2026-11-10] 저장 단계 무절단(표시 단계에서만 줄인다).

    종전엔 6000자 초과 블록을 문장 경계에서 잘라 "…" 를 붙였다. 이제 전문을 그대로 싣는다.
    [2026-12-26] 문장부호 없이 끝나는 블록에 "…" 를 붙이지 않는다. 전문이 있는 서한에서는 원문이 그렇게 끝난 것이라
    (FDA 가 마침표를 빠뜨렸거나 다음 항목·제목이 바로 이어진 자리) 원문에 없는 생략 표시가 된다.
    발췌만 있어 정말로 잘린 마지막 블록(cut_off)에만 붙인다.
    """
    return block.rstrip(" .,;:") + "…" if cut_off and not ends_with_terminal else block


# ── WHOPIR 추출기(`_from_whopir`) 제거 2026-08-10 ────────────────────────────
# 여기에는 `raw["whopir_excerpt"]` 를 게이트로 문서당 finding 1건을 만드는 추출기가 있었다.
# 제거한다. 이유는 "품질이 낮아서"가 아니라 **그 소스에 지적이 없어서**다:
#
#   · WHOPIR(WHO Public Inspection Report)은 지적 목록을 싣지 않는 문서다. 25건 전수
#     조사에서 지적 목록 표제는 0건이었고, WHO 는 결론부에서 비순응은 **비공개 full
#     report** 에 있으며 "발행 전 모두 해소됐다"고 명시한다("All the non-compliances …
#     were addressed by the manufacturer, to a satisfactory level, prior to the
#     publication of the WHOPIR."). 즉 공개본에 남은 문장은 **지적이 없다는 진술**이다.
#   · 그런데 게이트인 `whopir_excerpt` 는 `collect_who._WHOPIR_EXCERPT_PATTERNS` 가
#     "deficiencies|non-compliance|conclusion|outcome" 앵커에서 잘라낸 구간이라, 실제로는
#     저 해소 진술과 적합 판정문("… operating at an acceptable level of the WHO guideline
#     on Good Manufacturing Practices (GMP) for finished pharmaceutical products.")을
#     그대로 담는다. 문서당 1건씩, 내용은 전부 같은 보일러플레이트다.
#   · 이 finding 은 `review_status="needs_review"` 로 들어오는데 승격 경로가 없다
#     (`findings_review_promote_service` 의 승격 규칙은 지적 신호어를 요구한다) → 영구
#     적체하며 백로그 임계만 갉는다. 즉 "지적이 없다"는 문장이 지적 DB 를 오염시킨다.
#
# 문구 탐지 가드(보일러플레이트 blocklist)를 두는 선택지도 있었으나 채택하지 않았다 —
# 문구가 조금만 바뀌면 새고, 새는 방향이 "가짜 지적 유입"이라 실패가 조용하다. 이 소스에서
# 지적을 뽑을 수 있다는 근거 자체가 없으므로 **게이트를 좁히는 게 아니라 배선을 끊는다**.
#
# WHOPIR 이 findings 에 기여할 게 아예 없다는 뜻은 아니다: 구조화 상세
# (`collect_who.extract_whopir_report` → 카드 상세 슬롯)는 그대로 살아 있고, 카드·검색은
# 계속 이 소스를 보여준다. 여기서 끊는 것은 **"지적사항 1건"으로 세는 경로**뿐이다.
# 다시 배선하려면 먼저 실제 WHOPIR 본문에서 지적 목록을 찾아 그 근거를 제시할 것.
# 회귀 가드 = `tests/test_findings_extractors.py::…::test_who_whopir_yields_no_findings`.


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _dicts(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _compact(value: Any) -> str:
    return " ".join(str(value or "").split())


_MAX_INSPECTOR_NAMES = 6


def _inspector_names(value: Any) -> list[str]:
    """Defensively normalize raw.fda483_inspectors into a clean name list.

    [FIND-1 483 inspector_names] `fda483_inspectors` comes from the collector
    layer (a separate track) as a plain list of strings, or is simply absent
    when the 483 PDF has no parseable signature block. This must never raise
    on any upstream shape -- non-list, non-string elements, blank/whitespace
    entries are all silently dropped rather than surfaced as errors, mirroring
    `_dicts`/`_compact` above. Capped at `_MAX_INSPECTOR_NAMES` (a 483 rarely
    lists more than a couple of investigators; a runaway list is a parsing
    defect upstream, not something to fan out here).
    """
    if not isinstance(value, list):
        return []
    names: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        name = _compact(item)
        if not name:
            continue
        names.append(name)
    return names[:_MAX_INSPECTOR_NAMES]


def _language(row: dict[str, Any], default: str) -> str:
    return _compact(row.get("language")) or default


def _raw_signal_with_firm_fallback(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    row: dict[str, Any],
) -> dict[str, Any]:
    if _compact(raw_signal.get("firm_name")):
        return raw_signal
    signal = dict(raw_signal)
    fallback = (
        _compact(raw.get("firm"))
        or _compact(raw.get("company"))
        or _compact(raw.get("manufacturer"))
        or _compact(raw.get("anchor_text"))
        or _compact(row.get("headline"))
        or _compact(raw_signal.get("title"))
    )
    signal["firm_name"] = fallback
    if not _compact(signal.get("site_name")):
        signal["site_name"] = fallback
    return signal


def _positive_int(value: Any, *, default: int) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _evidence_url(
    raw_signal: dict[str, Any],
    raw: dict[str, Any],
    *raw_keys: str,
    fallback: str = "",
) -> str:
    # [Fix A 2026-07-12 — findings evidence_url 품질 계층] 근본 원인 #1 수리: 추출기가
    # 명시한 문서급 raw 필드(raw_keys)를 최우선으로 시도한다. raw_signal 레벨(official_url/
    # source_url)은 소스마다 의미가 달라(483/WL=개별 문서, MFDS 계열=목록/데이터셋/API
    # 엔드포인트) 마지막 순위로 강등한다 -- 이전 순서(official_url 최우선)에서는 추출기가
    # "이 raw 필드가 문서급 링크"라고 명시해도 official_url 에 밀려 죽었다(사고2: MFDS GMP
    # 실사 raw.source_url=PDF 인데 official_url=목록 CCBBD03 이 승격). 모든 후보는 품질
    # 분류기(gf.evidence_url_quality_error)를 통과해야 채택된다 -- serviceKey/API 엔드포인트/
    # data.go.kr 데이터셋 페이지가 조용히 evidence_url 로 승격되는 경로를 차단한다.
    candidates = [raw.get(key) for key in raw_keys]
    candidates.append(raw_signal.get("official_url"))
    candidates.append(raw_signal.get("source_url"))
    for value in candidates:
        text = _compact(value)
        if text and not gf.evidence_url_quality_error(text):
            return text
    return fallback


def gmp_row_ordinal(item: dict[str, Any], position: int) -> int:
    """지적 번호를 만드는 순번. 줄에 적어 둔 `ordinal` 이 있으면 그것, 없으면 목록에서의 자리(1부터)."""
    value = item.get("ordinal")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else position


def carry_gmp_ordinals(
    anchors: list[tuple[int, str, dict[str, Any]]], rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[tuple[int, int]], list[int]]:
    """다시 읽은 지적 줄에 옛 순번을 물려준다 → (줄, [(옛 자리, 새 자리)] 글이 달라진 짝, 짝 없는 옛 자리).

    [2026-12-28] 지적 번호는 순번과 글로 만든다. 빠졌던 첫 쪽 줄이 앞에 끼면 자리가 밀려 이미 공개된 지적의 번호가
    모두 바뀌므로, 같은 지적은 옛 순번을 그대로 쓰고 새 줄은 옛 순번이 끝난 다음부터 받는다. anchors = (순번, 글, 줄).
    같은 지적인지는 **지적 문장**으로 정한다. 분야·중대도는 병합 칸이라 비었다가 나중에 채워지므로 보지 않는다. 띄어쓰기와
    기호도 보지 않는다(갈린 낱말을 나중에 붙이고, 깨진 기호를 나중에 고친다). 같은 문장이
    여럿이면 근거 조항까지 같은 것끼리 먼저, 그다음은 차례대로 하나씩 짝짓는다. 쪽 경계에서 갈렸던 지적은 네 칸이 모두 옛 칸으로
    시작하고 짝이 서로 하나뿐일 때만 같은 지적으로 본다. 순번이 모두 자리와 같으면 `ordinal` 을 적지 않는다.
    """
    fields = ("area", "severity", "legal_basis", "summary")

    def tight(value: Any) -> str:
        text = re.sub(r"\s+", "", str(value or ""))
        return re.sub(r"[\W_]+", "", text) or text       # 기호뿐인 칸('****')은 그대로 견준다

    texts, sentences = [_gmp_table_text(r) for r in rows], [tight(_gmp_summary_text(r)) for r in rows]
    basis = [tight(r.get("legal_basis")) for r in rows]

    def same(i: int, j: int, with_basis: bool) -> bool:
        _n, text, old = anchors[i]
        if not old:                         # 줄 없이 글만 아는 옛 지적: 글이 같거나 그 문장으로 끝난다
            return (tight(text) == tight(texts[j]) if with_basis
                    else len(sentences[j]) >= _GMP_MIN_SUMMARY_CHARS and tight(text).endswith(sentences[j]))
        if tight(_gmp_summary_text(old)) != sentences[j]:
            return False
        if with_basis:
            return tight(old.get("legal_basis")) == basis[j]
        return bool(_gmp_substantive_residual(sentences[j]))        # '****' 뿐인 줄은 조항까지 같아야 한다

    given: dict[int, int] = {}
    pair: dict[int, int] = {}
    for with_basis in (True, False):
        for i in range(len(anchors)):
            j = next((j for j in range(len(rows)) if j not in given and same(i, j, with_basis)), None) if i not in pair else None
            if j is not None:
                given[j], pair[i] = anchors[i][0], j
    # 칸이 한 칸씩 밀려 저장된 옛 줄(문장이 조항 칸에, 내용 칸에 '보완 완료'): 이어 붙인 글로 견준다. 짝이 서로 하나뿐일 때만.
    whole = {i: re.sub(r"보완완료$", "", tight(anchors[i][1])) for i in range(len(anchors)) if i not in pair}
    ends = {i: [j for j in range(len(rows)) if j not in given and len(w) >= _GMP_MIN_SUBSTANTIVE_CHARS
                and tight(texts[j]).endswith(w)] for i, w in whole.items()}
    for i, js in ends.items():
        if len(js) == 1 and sum(js[0] in other for other in ends.values()) == 1:
            given[js[0]], pair[i] = anchors[i][0], js[0]
    left = [i for i in range(len(anchors)) if i not in pair]
    longer = {i: [j for j, row in enumerate(rows) if j not in given and tight(anchors[i][2].get("summary"))
                  and all(tight(row.get(k)).startswith(tight(anchors[i][2].get(k))) for k in fields)]
              for i in left}
    grown = [(i, js[0]) for i, js in longer.items()
             if len(js) == 1 and sum(js[0] in other for other in longer.values()) == 1]
    given.update({j: anchors[i][0] for i, j in grown})
    changed = sorted(grown + [(i, j) for i, j in pair.items() if anchors[i][1] != texts[j]])
    top = max([a[0] for a in anchors], default=0)
    for j in range(len(rows)):
        if j not in given:
            top += 1
            given[j] = top
    plain = [{k: v for k, v in row.items() if k != "ordinal"} for row in rows]
    if any(given[j] != j + 1 for j in range(len(rows))):
        plain = [{**row, "ordinal": given[j]} for j, row in enumerate(plain)]
    return plain, changed, [i for i in left if i not in {g[0] for g in grown}]


def _gmp_table_text(item: dict[str, Any]) -> str:
    summary = _gmp_summary_text(item)
    if not summary:
        return ""
    parts = [
        _compact(item.get("area")),
        _compact(item.get("severity")),
        _compact(item.get("legal_basis") or item.get("basis") or item.get("law_ref")),
        summary,
    ]
    return _compact(" ".join(part for part in parts if part))


def _gmp_summary_text(item: dict[str, Any]) -> str:
    return _compact(item.get("summary") or item.get("deficiency") or item.get("finding") or item.get("issue"))


def _classify_gmp_summary(text: str, document_type: str) -> str:
    lowered = _compact(text).lower()
    if any(token in lowered for token in ("cross-contamination", "contamination", "교차오염", "오염")):
        return "contamination_control"
    return gf.classify_finding_category(text, document_type)


# 정형 `[별표 N(의M)] …` — 종전 출력 그대로(저장된 mfds_refs 와의 일관성).
_MFDS_REF_CANONICAL_RE = re.compile(r"\[별표\s*\d+(?:의\d+)?\]\s*[^,\.;\s]*(?:\s*[가-힣]목)?")

# [FIND-1 P-C 사각 수리 · 2026-09-10] 실사결과 PDF 의 텍스트 추출은 표 셀을 줄 단위로
# 재배열하면서 `[별표 1의2] 제11.1호` 를 `별표 의 [ 1 2] 11.1` · `별표 [ 1] 9.3` ·
# `별표 제 호 [ 1] 6.3` · `[별표 1의 2] 제 2.1호` 처럼 흩뜨린다. 정형만 알던 옛 정규식은
# 이런 발췌에서 mfds_refs 를 비웠고, 자동승격(P-C)이 mfds_refs 를 요구하므로 그 지적은
# needs_review 에 영구 적체했다(09-10 실측 13건 — 08-05 백필 유입분 12 + 08-25 신규 1).
# 흩어진 꼴은 조항 번호가 바로 뒤따를 때만 인정하고 정형 `[별표 N의M] 제X호( 목)` 으로
# 정규화한다. 라이브 rejected MFDS 행 67건에 역적용해 추가 매칭 0(정밀도 게이트).
_MFDS_REF_SCATTERED_RE = re.compile(
    r"(?:"
    # 대괄호가 번호만 감싼 꼴: 별표 [ 1] 9.3 · 별표 의 [ 1 2] 11.1 · 별표 의 제 호 [ 1 2] 2.1
    r"별표\s*(?:의\s*)?(?:제\s*호\s*)?\[\s*(?P<annex_a>\d+)(?:\s+(?P<sub_a>\d+))?\s*\]"
    r"|"
    # 대괄호는 정형인데 '의' 뒤에 공백이 든 꼴: [별표 1의 2] 제 2.1호
    r"\[별표\s*(?P<annex_b>\d+)의\s+(?P<sub_b>\d+)\]"
    r")"
    r"\s*(?:제\s*)?(?P<clause>\d+(?:\.\d+)*)\s*호?(?:\s*(?P<mok>[가-힣])목)?"
)


def _normalize_scattered_mfds_ref(match: "re.Match[str]") -> str:
    annex = match.group("annex_a") or match.group("annex_b")
    sub = match.group("sub_a") or match.group("sub_b")
    ref = f"[별표 {annex}{('의' + sub) if sub else ''}] 제{match.group('clause')}호"
    if match.group("mok"):
        ref += f" {match.group('mok')}목"
    return ref


def _extract_mfds_refs(text: str) -> list[str]:
    source = text or ""
    found: list[tuple[int, str]] = []
    for match in _MFDS_REF_CANONICAL_RE.finditer(source):
        found.append((match.start(), _compact(match.group(0))))
    for match in _MFDS_REF_SCATTERED_RE.finditer(source):
        found.append((match.start(), _normalize_scattered_mfds_ref(match)))
    refs: list[str] = []
    seen: set[str] = set()
    for _, ref in sorted(found, key=lambda item: item[0]):
        if ref and ref not in seen:
            seen.add(ref)
            refs.append(ref)
    return refs


def _dedupe_valid_findings_with_report(
    findings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen_texts: set[str] = set()
    dropped_invalid = 0
    dropped_duplicate_text = 0
    invalid_errors: set[str] = set()
    for finding in findings:
        key = _compact(finding.get("finding_text")).casefold()
        if not key or key in seen_texts:
            dropped_duplicate_text += 1
            continue
        errors = gf.validate_finding(finding)
        if errors:
            dropped_invalid += 1
            invalid_errors.update(errors)
            continue
        seen_texts.add(key)
        out.append(finding)
    report = {
        "extracted": len(findings),
        "kept": len(out),
        "dropped_invalid": dropped_invalid,
        "dropped_duplicate_text": dropped_duplicate_text,
        "invalid_errors": sorted(invalid_errors),
    }
    return out, report
