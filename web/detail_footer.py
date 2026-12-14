"""483 '구체 내용' 화면 정리 — 끝에 붙은 483 양식 바닥글 잡음을 **화면에서만** 걷는다.

web/assets/doc-detail.js 의 `trimFormFooter` 를 그대로 옮긴 것이다(영문 문서 페이지는 상세를
서버 렌더로 싣기 때문에 같은 규칙이 파이썬에도 있어야 한다). 저장값은 바꾸지 않는다.
두 구현이 같은 답을 내는지는 tests/test_partial_detail_map.py 가 같은 고정값으로 대조한다.

JS 와 같게 하려는 정규식 차이:
  · `$` → `\\Z` (JS 의 `$` 는 m 플래그 없이 문자열 끝만 본다)
  · re.ASCII — JS(u 플래그 없음)의 `\\b`·`\\w` 는 ASCII 기준이다
"""
from __future__ import annotations

import re

_F = re.ASCII
_FI = re.ASCII | re.IGNORECASE

FOOTER_RULES: "list[tuple[str, re.Pattern[str]]]" = [
    ("fda_rep", re.compile(r"(?:\bTHIS\s+DOCUMENT\s+LISTS\s+)?(?:\bOBSERVATIONS?\s+MAD\S*\s+BY\s+\S+\s+)?\bFDA\s+R\S{0,3}PRESENTATIVE[\s\S]{0,120}\Z", _FI)),
    ("fda_rep", re.compile("\uc774\\s*\ubb38\uc11c\ub294[^.]{0,40}FDA\\s*(?:\ub2f4\ub2f9\uc790|\ub300\ud45c)[\\s\\S]{0,90}\\Z", _F)),
    ("doc_lists", re.compile(r"(?:\b\w{2,4}\s+)?\bDOCUMENT\s+LISTS?\b[\s\S]{0,60}\Z", _FI)),
    ("signature", re.compile(r"\bEMPL\S{2,5}\(?S\)?\s*SIGNAT[\s\S]{0,150}\Z", _FI)),
    ("see_reverse", re.compile(r"\bSEE\s+REVERSE\s*OF\s*THIS\s+PAGE[\s\S]{0,40}\Z", _FI)),
    ("address", re.compile(r"\b(?:NAME\s+AN\S\s+TITLE\s+OF\s+IND\S*|TITLE\s+OF\s+IND\S*|TO\s+WHOM\s+REPORT\s+ISSUED|F\s?IRM\s?NAME|STREET\s+AD\S{3,5}|C\S{1,3}Y[\s.,~]*(?:AND\s+)?STA\S{0,3}[\s.,~]+(?:\(?Z\S{1,2}P|\S{0,4}\s*<?\.?\.?ODE)|COUNTRY\s+TYPE|TYPE\s+EST\S*\s+INSPECTED)[\s\S]{0,320}\Z", _FI)),
    ("district", re.compile(r"\b(?:\S{0,3}ST\S{0,2}RICT\s?(?:OFFICE\s+)?ADD?RESS(?:\s+AND\s+PHONE\s+NUMBER)?|FE\S?\s?I\s?NUMBER|Industry\s+Information:|\(\d{3}\)\s?\d{3}-\s?\d{4}\s+Fax)[\s\S]{0,170}\Z", _FI)),
    ("district", re.compile(r"(?:\bDEP\s?ART[\s\S]{0,14}?)?(?:\S{0,8}\s+)?\bOF\s+[HI]{1,2}EAL\s?TH\s+A\S{1,3}\s+H\s?UMA\S{0,4}\s+SER\s?VICES[\s\S]{0,140}\Z", _FI)),
    ("page_mark", re.compile(r"\bPAGE\s+\S{1,3}\s+OF\s*\S{0,3}\s+PAGES?\b[\s\S]{0,60}\Z", _FI)),
    ("system_heading", re.compile(r"""([.!?"'”)\]])\s+(?:FACILIT\S*|EQUIPMENT|PRODUCTION|LABORATOR\S*|MATERIALS?|PACKAGING|LABELING|QUALITY|AND|&)(?:[\s.]*(?:FACILIT\S*|EQUIPMENT|PRODUCTION|LABORATOR\S*|MATERIALS?|PACKAGING|LABELING|QUALITY|AND|&))*[\s.]*SYSTEMS?(?:[\s.]+(?:FACILIT\S*|EQUIPMENT|PRODUCTION|LABORATOR\S*|MATERIALS?|PACKAGING|LABELING|QUALITY|AND|&)(?:[\s.]*(?:FACILIT\S*|EQUIPMENT|PRODUCTION|LABORATOR\S*|MATERIALS?|PACKAGING|LABELING|QUALITY|AND|&))*[\s.]*SYSTEMS?)*\s*(?:\([^)]{0,24}\))?\s*\Z""", _FI)),
    ("system_heading", re.compile(
        "([.!?\"'\u201d)\\]\ub2e4])\\s+(?:(?:FACILIT\\S*|EQUIPMENT|PRODUCTION|LABORATOR\\S*|MATERIALS?|PACKAGING|LABELING|QUALITY|AND|&)(?:[\\s.]*(?:FACILIT\\S*|EQUIPMENT|PRODUCTION|LABORATOR\\S*|MATERIALS?|PACKAGING|LABELING|QUALITY|AND|&))*[\\s.]*SYSTEMS?\\s*)?"
        "(?:\ud488\uc9c8|\uc2dc\uc124|\uc124\ube44|\uc7a5\ube44|\ud3ec\uc7a5|\ub77c\ubca8\ub9c1|\ud45c\uc2dc|\uc2dc\ud5d8\uc2e4|\uc2e4\ud5d8\uc2e4|\ubb3c\uc9c8|\uc790\uc7ac|\uc6d0\ub8cc|\uc0dd\uc0b0|\uc81c\uc870|\ubc0f|&|,|\u00b7)(?:\\([A-Za-z &.]{2,40}\\))?"
        "(?:\\s*(?:\ud488\uc9c8|\uc2dc\uc124|\uc124\ube44|\uc7a5\ube44|\ud3ec\uc7a5|\ub77c\ubca8\ub9c1|\ud45c\uc2dc|\uc2dc\ud5d8\uc2e4|\uc2e4\ud5d8\uc2e4|\ubb3c\uc9c8|\uc790\uc7ac|\uc6d0\ub8cc|\uc0dd\uc0b0|\uc81c\uc870|\ubc0f|&|,|\u00b7)(?:\\([A-Za-z &.]{2,40}\\))?)*"
        "\\s*\uc2dc\uc2a4\ud15c(?:\\s*\\([A-Za-z &.]{3,60}\\))?\\s*\\Z", _FI)),
    ("investigator", re.compile(r"([.!?])\s+[A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]*){0,3},\s*Invest\s?igator,?\s*\Z", _F)),
    ("stray_see", re.compile(r"([.!?\]])[\s\-–—·•.,~_|=*wm]*\s?[$S]EE\.?\s*\Z", _F)),
    ("trailing_junk", re.compile(r"""([.!?\]])[\s\-–—·•‘’'"~,_|=]+\Z""", _F)),
]
FOOTER_MIN_BODY = 40
_TAIL_SENT_END = re.compile("[a-z0-9)\\]\uac00-\ud7a3]\\s*[.!?]+[\"'\u201d\u2019)]?\\s*\\Z", _F)
_ADDR_LAST_LABEL = re.compile(r"INSPECT\S*|CO\S{0,3}NT\S{0,3}Y\b|ISS\S{0,3}E\S?D?\b", _FI)
_PROSE_RUN = re.compile(r"(?:\b[a-z]{3,}\b[\s,]+){3}\b[a-z]{3,}\b", _F)
# JS 의 \s 는 유니코드 공백 전체다 — 끝 공백 걷기만은 그 범위를 따른다.
_TRAIL_WS = re.compile(r"\s+\Z")


def _rstrip(t: str) -> str:
    return _TRAIL_WS.sub("", t)


def _address_tail_ok(removed: str) -> bool:
    last = -1
    for m in _ADDR_LAST_LABEL.finditer(removed):
        last = m.end()
    tail = removed[last:] if last >= 0 else removed
    return len(tail) <= 90 and not _PROSE_RUN.search(removed)


def trim_form_footer(text: str) -> "tuple[str, list[str]]":
    """(걷은 본문, 걷힌 규칙 이름들). doc-detail.js trimFormFooter 와 같은 결과."""
    t = _rstrip(str(text or ""))
    cuts: list[str] = []
    for _round in range(4):
        changed = False
        for name, rx in FOOTER_RULES:
            m = rx.search(t)
            if not m:
                continue
            g1 = m.group(1) if rx.groups >= 1 else None
            keep = m.start() + (len(g1) if g1 and m.group(0).startswith(g1) else 0)
            rest = _rstrip(t[:keep])
            if len(rest) < FOOTER_MIN_BODY or rest == t:
                continue
            if name != "trailing_junk" and _TAIL_SENT_END.search(t[keep:]):
                continue
            if name == "address" and not _address_tail_ok(t[keep:]):
                continue
            if name == "district" and _PROSE_RUN.search(t[keep:]):
                continue
            t = rest
            cuts.append(name)
            changed = True
        if not changed:
            break
    return t, cuts
