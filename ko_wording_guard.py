"""식약처 한국어 원문을 옮긴 국문이 원문에 없는 말을 하지 않게 막는 검사(일일 번역 보류 + 적용 직전).

2026-12-29 식약처 GMP 실사 공개 지적에서 두 가지 흠이 나왔다.
 1) 원문의 요구('~할 것')가 국문에서 '~하지 않았다·미흡했다'로 바뀌었다(공개 108건 가운데 104건이 해밀턴이 읽어 확인한 글).
 2) 국문에 '미확인이다', '원문 말미에…', '발행 부서' 같이 옮긴이가 문서에 대해 한 말이 들어갔다(회수 포함 63건).
둘 다 한국어 원문일 때만 본다(영문 원문의 번역은 이 모양이 아니다). 표준 라이브러리만 쓴다.
규칙 1 은 운영 DB 식약처 984건에서 해밀턴의 104건을 모두 잡고, 더 걸리는 4건(판정·재세척 뒤집힘 2, 가림 행에서 요구가 사라진 2)도
요구가 실제로 사라진 글이다. 규칙 2 의 정규식은 reports/ko_wording_rules_1229.py(grm-ops)와 같다.
"""
from __future__ import annotations

import re

HANGUL_RE = re.compile(r"[가-힣]")

# 원문이 요구하는 말: "~할 것", "~하지 않을 것", 한 줄로 뭉친 글의 "관리 할 것 보완완료" (뒤에 말이 이어지는 '할 것으로'는 아니다)
DEMAND_RE = re.compile(r"[할될릴칠킬울출실인일길힐쓸볼둘줄들을]\s*것(?=\s*(?:[.,)\]\-–○ㆍ·①-⑳]|\d|$)|\s+[가-힣])")
# 국문에 요구가 남은 꼴: "~할 것(을)", "~해야", "요구·요청", "필요하다", "~하라", "바란다". '하는 것이 미흡했다' 는 요구가 아니다.
DEMAND_KEPT_RE = re.compile(
    r"[할될릴칠킬울출실인일길힐쓸볼둘줄들을]\s*것"
    r"|(?:해|되어|하여|돼|져|혀|켜|워|려|춰|내|둬|어|아)야|요구|요청|필요(?:하다|함|하며|하고)|하라|바란"
    # [2026-12-29] '따라야·줄여야·붙여야·옮겨야 한다'처럼 어간이 달라도 맺음이 요구면 요구다. '따라야 할 절차를 따르지 않았다',
    # '따라야 하는데 …', '따라야 한다는 규정을 어겼다'는 단정이므로 여기 넣지 않는다.
    r"|[가-힣]야\s*(?:한다(?!는)|함(?!에도)|하며|하고|된다(?!는))")

REMARK_RE = re.compile(
    r"미확인(?:이|임|\)|\.|$)|원문(?:이|에|은|에서|의| 말미| 하단| 문두| 문장| 표기)|발행 부서")
# 원문에 [sic]·(emphasis added) 를 옮긴 표시는 맞는 말이다.
_SOURCE_MARK_RE = re.compile(r"\[원문[^\]]*\]|\(원문에서 강조[^)]*\)")
_SOURCE_HAS_REMARK_RE = re.compile(r"미확인|원문|발행 부서")

DEMAND_LOST = "ko_demand_lost"
REMARK_ABOUT_DOCUMENT = "ko_remark_about_document"


def is_korean_source(source: str) -> bool:
    return bool(HANGUL_RE.search(source or ""))


def public_ko_text(finding: "dict[str, object]") -> str:
    """공개 조회(anon)가 돌려준 지적 한 줄의 국문 글. 국문 칸이 비었고 원문이 국문이면 원문을 그대로 쓴다.

    공개 조건(034 `findings_public_read`)은 `finding_text_ko <> '' or finding_language = 'KO'` 다. 식약처 글은 국문 칸이
    비어도 공개되고 검색 화면은 원문을 보여 준다. 정적 자료만 국문 칸을 보고 건너뛰어 475건이 빠졌다(2026-12-30).
    `findings_search` 응답에는 finding_language 가 없다. 응답에 있으면 그 값을 따르고, 없으면 공개 조건을 지나온 줄이라
    KO 이며 `is_korean_source` 로 한 번 더 본다. 영문 원문은 국문 자리에 나가지 않는다.
    """
    ko = str(finding.get("finding_text_ko") or "")
    if ko.strip():
        return ko
    source = str(finding.get("finding_text") or "").strip()
    language = str(finding.get("finding_language") or "KO")
    return source if language == "KO" and is_korean_source(source) else ""


def demand_lost(source: str, ko: str) -> bool:
    """한국어 원문의 요구('~할 것')가 국문 어디에도 요구로 남아 있지 않은가."""
    return bool(DEMAND_RE.search(source or "")) and not DEMAND_KEPT_RE.search(ko or "")


def remark_about_document(source: str, ko: str) -> bool:
    """국문에 '원문 말미에…', '미확인이다' 처럼 문서에 대해 한 말이 있는가(원문에는 없는데)."""
    text = _SOURCE_MARK_RE.sub("", ko)
    return bool(REMARK_RE.search(text)) and not _SOURCE_HAS_REMARK_RE.search(source)


def wording_hold_reason(source: str, ko: str) -> str | None:
    """적용하지 말아야 하면 이유 이름, 아니면 None. 원문이 한국어가 아니면 보지 않는다."""
    source, ko = source or "", ko or ""
    if not ko or not is_korean_source(source):
        return None
    if demand_lost(source, ko):
        return DEMAND_LOST
    if remark_about_document(source, ko):
        return REMARK_ABOUT_DOCUMENT
    return None
