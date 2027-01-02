"""영문 원문을 옮긴 국문이 원문과 어긋났는지 공개 전에 보는 검사(일일 번역 보류 + 적용 직전 + 483 상세).

한국어 원문은 ko_wording_guard 가 본다. 여기는 영문 원문만 본다: 숫자·월, 확정 용어, 괄호 영어, 부정문.
확정 용어와 괄호 영어 목록은 company/translation/fixed_terms.json 한 곳에 있고 PLAYBOOK 2절과 짝이다.
글을 고치지 않고 걸린 까닭만 돌려준다. 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import ko_wording_guard

TERMS_PATH = Path(__file__).resolve().parent / "company" / "translation" / "fixed_terms.json"

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_EN_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen".split())}
_EN_WORDS.update({"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
                  "ninety": 90, "hundred": 100, "thousand": 1000, "once": 1, "twice": 2, "both": 2, "half": 0.5, "single": 1,
                  "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
                  "ninth": 9, "tenth": 10, "dozen": 12, "daily": 1, "weekly": 1, "monthly": 1, "annual": 1, "annually": 1,
                  "quarterly": 3, "biannual": 6, "semiannual": 6, "biweekly": 2, "secondary": 2, "primary": 1, "double": 2,
                  "triple": 3, "triplicate": 3, "duplicate": 2, "a": 1, "an": 1, "i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5})
_KO_WORDS = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7,
             "여덟": 8, "아홉": 9, "열": 10, "열한": 11, "열두": 12, "스무": 20, "절반": 0.5, "일주일": 7}
_BIG_EN = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
_BIG_KO = {"십": 10, "백": 100, "천": 1e3, "만": 1e4, "억": 1e8}
# 가림 표시는 숫자를 세기 전에 영문·국문 모두에서 지운다 — "<Redacted B4>" 의 4 는 수치가 아니다.
# 글자가 벌어진 "REDAC TED B4" 까지 잡는다. 표시 뒤의 사유 부호는 b 가 붙은 것만 지워 "redacted 4 lots" 의 4 는 남긴다.
_REDACTED_WORD = r"r ?e ?d ?a ?c ?t ?e ?d"
_REDACTED = re.compile(
    rf"<\s*{_REDACTED_WORD}[^<>]{{0,30}}>|\[\s*{_REDACTED_WORD}[^\[\]]{{0,30}}\]"
    rf"|\b{_REDACTED_WORD}\b(?:\s*\(?\s*b\s*\)?\s?\(?\s*[4-7]\s*\)?(?!\d))?"
    r"|\(6\)\s*\(4\)|\(?\s*\(?b\)?\s*\(\s*[467]\s*\)?\s*\)?", re.I)
_NUM = re.compile(r"\d+(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_MONTH_RE = re.compile(r"\b(" + "|".join(m.title() for m in _MONTHS) + r")\b(?=\.?,? (?:of )?\d)|(?<=\d )\b("
                       + "|".join(m.title() for m in _MONTHS) + r")\b")


@lru_cache(maxsize=1)
def _table() -> dict[str, Any]:
    table = json.loads(TERMS_PATH.read_text(encoding="utf-8"))
    for t in table["terms"] + table["words"]:
        for key in ("en", "ko_bad", "ko_need", "en_ok", "alt_en", "alt_ko"):
            if t.get(key):
                t["_" + key] = re.compile(t[key], re.I if key.startswith(("en", "alt_en")) else 0)
    return table


def _val(raw: str) -> float:
    return float(raw.replace(",", ""))


def _plain(text: str) -> str:
    return _REDACTED.sub(" ", text)


def _numbers(text: str) -> set[float]:
    return {_val(m) for m in _NUM.findall(_plain(text))}


def _solid_numbers(en: str) -> set[float]:
    """국문에 꼭 있어야 할 숫자. 글자에 붙은 한두 자리(faile4·tu1explained·9) 9))는 판독이 깨진 흔적이라 뺀다."""
    text, out = _plain(en), set()
    for m in _NUM.finditer(text):
        before, after = text[max(0, m.start() - 1):m.start()], text[m.end():m.end() + 2]
        short = len(m.group(0)) <= 2
        if short and (before.isalpha() and before.islower() or re.match(r"[a-z]{2}|[.!][a-z]|\)", after) and not
                      re.match(r"(?:mg|ml|mL|kg|cm|mm|nm|th|st|nd|rd|am|pm|hr)", after) and not re.match(r"\)", after)):
            continue
        out.add(_val(m.group(0)))
    return out


_LOOSE_MONTH_RE = re.compile(r"\b(" + "|".join(m.title() for m in _MONTHS) + r")\b")


def _months(en: str) -> set[int]:
    return {_MONTHS.index((a or b).lower()) + 1 for a, b in _MONTH_RE.findall(en)}


def _en_extra(en: str) -> set[float]:
    """원문이 글자로 적은 수·월·단위가 붙은 수."""
    out: set[float] = {float(_MONTHS.index(m.lower()) + 1) for m in _LOOSE_MONTH_RE.findall(en)}
    if re.search(r"more than one|multiple|secondary", en, re.I):
        out.add(2.0)
    if re.search(r"(?:around|round).the.clock", en, re.I):
        out.add(24.0)
    if re.search(r"quadruple", en, re.I):
        out.add(4.0)
    words = re.findall(r"[a-z]+", en.lower())
    for i, w in enumerate(words):
        if w in _EN_WORDS:
            out.add(float(_EN_WORDS[w]))
            if i + 1 < len(words) and words[i + 1] in _EN_WORDS and _EN_WORDS[w] >= 20:
                out.add(float(_EN_WORDS[w] + _EN_WORDS[words[i + 1]]))
    for num, unit in re.findall(r"(\d[\d,]*(?:\.\d+)?)[ -](thousand|million|billion)", en.lower()):
        out.add(_val(num) * _BIG_EN[unit])
    return out


def _ko_extra(ko: str) -> set[float]:
    """국문이 글자로 적은 수와 '120만'·'1억 2천만' 꼴."""
    out = {float(v) for w, v in _KO_WORDS.items() if re.search(rf"(?<![가-힣]){w}(?=\s?[가-힣]|\s|[,.)])", ko)}
    for m in re.finditer(r"(?:\d[\d,]*(?:\.\d+)?\s?[십백천만억]+\s?)+(?:\d[\d,]*)?", ko):
        total = 0.0
        for num, units in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s?([십백천만억]*)", m.group(0)):
            value = _val(num)
            for u in units:
                value *= _BIG_KO[u]
            total += value
            out.add(value)
        out.add(total)
    return out


def _same(value: float, pool: set[float], clock: bool) -> bool:
    if value in pool:
        return True
    if 0 <= value < 100 and ({2000 + value, 1900 + value} & pool):   # '23 ↔ 2023
        return True
    if 1900 <= value < 2100 and value % 100 in pool:
        return True
    if clock and value < 24 and value == int(value) and ({value + 12, value - 12} & pool):   # 오후 2시 ↔ 14시
        return True
    return False


def number_gaps(en: str, ko: str) -> tuple[list[str], list[str]]:
    """(국문에 없는 원문 숫자, 원문에 없는 국문 숫자)."""
    en_num, ko_num = _numbers(en), _numbers(ko)
    clock = bool(re.search(r"\d\s?(?:[ap]\.?m\b|hours?\b|hrs?\b)|\d:\d\d", en, re.I))
    # 인용문·관보 이름을 영문 그대로 둔 글은 영문 달 이름이 국문에 남는다.
    ko_all = ko_num | _ko_extra(ko) | {float(_MONTHS.index(m.lower()) + 1) for m in _LOOSE_MONTH_RE.findall(ko)}
    en_all = en_num | _en_extra(en)
    lost = {v for v in _solid_numbers(en) | {float(m) for m in _months(en)} if not _same(v, ko_all, clock)}
    for num, unit in re.findall(r"(\d[\d,]*(?:\.\d+)?)[ -](thousand|million|billion)", en.lower()):
        if _val(num) * _BIG_EN[unit] in ko_all:          # 8 billion ↔ 80억
            lost.discard(_val(num))
    added = {v for v in ko_num if not _same(v, en_all, clock)}
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s?([십백천만억]+)", ko):       # 120만 ↔ 1,200,000
        value = _val(m.group(1))
        for u in m.group(2):
            value *= _BIG_KO[u]
        if value in en_all:
            added.discard(_val(m.group(1)))
    show = lambda vs: [f"{v:g}" if v < 1e6 else f"{v:.0f}" for v in sorted(vs)]  # noqa: E731
    return show(lost), show(added)


def term_gaps(en: str, ko: str) -> list[dict[str, Any]]:
    out = []
    for t in _table()["terms"]:
        scope = en      # 'starting raw material' 처럼 그 자리만 다른 말이 맞는 문맥
        if t.get("_alt_ko") and t["_alt_ko"].search(ko):
            scope = t["_alt_en"].sub(" ", en)
        if not t["_en"].search(scope) or (t.get("_en_ok") and t["_en_ok"].search(en)):
            continue
        bad = t["_ko_bad"].search(ko) if t.get("_ko_bad") else None
        if bad or (t.get("_ko_need") and not t["_ko_need"].search(ko)):
            out.append({"id": t["id"], "found": bad.group(0) if bad else "", "hold": bool(t["hold"])})
    return out


def paren_english(ko: str) -> list[str]:
    words = set(_table()["paren_english"])
    return sorted({m for m in re.findall(r"[가-힣]\s?\(([a-z][A-Za-z \-]+)\)", ko) if m.lower() in words})


_EN_NEG = re.compile(r"\b(?:not|no|never|without|nor|neither|cannot|fail(?:s|ed|ure|ures|ing)?|lack(?:s|ed|ing)?|absence|"
                     r"inadequate(?:ly)?|insufficient(?:ly)?|unable|un[a-z]{4,}|in(?:complete|correct|appropriate|sufficient)[a-z]*)\b|n't\b", re.I)
_KO_NEG = re.compile(r"않|못|없|아니|아닌|아님|이르러서야|미흡|부족|부적|부재|누락|결여|실패|불[가-힣]|미[가-힣]{1,3}|비[가-힣]|안 [가-힣]|금지|위반|어긋|벗어|제외|빠[지졌진]|잘못|외에|이외|이전에|거부|중단|생략|소홀|결함|무[가-힣]")
# 'not established and followed' 를 '수립되어 준수되지 않았다'로 옮기면 수립은 된 것으로 읽힌다.
_V = r"[a-z]+(?:ed|en|ing|ten)"
_EN_NOT_BOTH = re.compile(rf"\bnot\s+(?:[a-z]+ly\s+)?(?:being\s+|been\s+)?{_V},?\s+and\s+(?:[a-z]+ly\s+)?(?:{_V}|written)\b", re.I)
_KO_HALF = re.compile(r"[가-힣]{2}(?:되어|되고|(?<=기재)하고|(?<=기입)하고) (?:(?![가-힣]*(?:음|것)을|[가-힣]*[않못])[가-힣·]+ ){0,4}?[가-힣·]*(?:되|하|지)(?:지|고 있지|어 있지) (?:않|못)")


def negation_gaps(en: str, ko: str) -> list[str]:
    out = []
    en = re.sub(r"\bnot (?:be )?(?:limited to|only|until)\b", " ", en, flags=re.I)     # 부정이 아닌 not
    ko = re.sub(r"\[[^\]]{0,20}\]", " ", ko)      # [이름 생략] 의 생략은 부정이 아니다
    if _EN_NEG.search(en) and re.search(r"\b(?:not|failed to|without)\b", en, re.I) and not _KO_NEG.search(ko):
        out.append("negation_lost")
    if _EN_NOT_BOTH.search(en) and _KO_HALF.search(ko):
        out.append("negation_half")
    return out


# 가림 표시. 글자가 깨진 도장("(6)(4)"·"Redacted b4")은 국문이 [redacted] 로 살릴 수 있어 상한에만 넣는다.
_MASK = re.compile(r"\[redacted\]|<redacted[^>]*>|\(\s*b\s*\)\s*\(\s*[4-7]\s*\)", re.I)
_MASK_BROKEN = re.compile(r"\bredacted\b|\(?[b6]\)?\s?\(?[4-7]\)|\b[b6]\s?\(?4\)?|\(4\)?|4\)|\bb4\b", re.I)


def mask_gap(en: str, ko: str) -> str:
    """가림 표시 수가 어긋나면 '영문→국문' 개수, 아니면 빈 글."""
    sure, shown = len(_MASK.findall(en)), len(_MASK.findall(ko))
    loose = len(_MASK_BROKEN.findall(_MASK.sub(" ", en)))
    return "" if sure <= shown <= sure + loose else f"{sure}→{shown}"


# 옮긴이가 원문 상태를 설명한 말. (판독 불가)·(일부 판독 불가) 표기는 괜찮다.
_REMARK = re.compile(r"원문(?:이|은|에는?|의) [^.]{0,20}(?:깨[져진졌]|손상|읽(?:히지|을 수)|잘[려린렸]|누락)|(?:글자|표)가 [^.]{0,10}깨[져진졌]|번역자|옮긴이|역주")
_PREV_INSPECTION = re.compile(r"\b(?:previous|last|prior)\s+(?:FDA )?inspection\s+(?:conducted |dated |performed |ending )?(?:in|on|from|of)?\s*(?:"
                              + "|".join(m.title() for m in _MONTHS) + r"|\d)")
_KO_BEFORE_INSPECTION = re.compile(r"[월일] 이전(?:의)? 실사")
_RUN_DATE = re.compile(r"\b(?:in|on|dated|since|from)\s+(?:0?[1-9]|1[0-2])\d{4,6}\b(?![-/])", re.I)
_RULED_LINE = re.compile(r"[-_=~]{4,}")
_FORM_WORDS = re.compile(r"DATE\(?S?\)? (?:ISSUED|OF INSPECTION)|FEI NUMBER|SEE REVERSE|EMPLOYEE\(S\)|Drug Products? Manufacturer(?= *(?:$|[A-Z]))")
_EN_FAIL_AND = re.compile(r"\b(?:not|failed to|failure to|fails to)\s+(?:[a-z]+ly\s+)?[a-z]+,?\s+and\s+[a-z]+", re.I)
_KO_DO_NOT_DO = re.compile(r"[가-힣]하고 (?:[가-힣·]+ ){0,3}?[가-힣]+(?:하|되)지 (?:않|못)")


def extra_gaps(en: str, ko: str) -> list[dict[str, Any]]:
    """483 재검사에서 나온 흠의 유형(2027-01-01). 막는 것과 표시만 하는 것이 섞여 있다."""
    out = []
    for rule, hold, detail in (
            ("mask_count", False, mask_gap(en, ko)),
            ("translator_remark", True, (_REMARK.search(ko) or [""])[0]),
            ("inspection_time", True, (_KO_BEFORE_INSPECTION.search(ko) or [""])[0] if _PREV_INSPECTION.search(en) else ""),
            ("unclear_date", False, (_RUN_DATE.search(en) or [""])[0] if re.search(r"\d월", ko) else ""),
            ("form_leftover", False, (_RULED_LINE.search(ko) or _FORM_WORDS.search(ko) or [""])[0]),
            ("negation_scope", False, (_KO_DO_NOT_DO.search(ko) or [""])[0] if _EN_FAIL_AND.search(en) else "")):
        if detail:
            out.append({"rule": rule, "hold": hold, "detail": detail})
    return out


# 영문 원문 한 건의 검사. 결과는 [{rule, hold, detail}] — hold 가 참이면 공개를 미루고, 거짓이면 표시만 한다.
# 막는 rule: num_lost · num_added · negation_lost · negation_half · paren · translator_remark · inspection_time · term:<id>
# 표시만: mask_count · unclear_date · form_leftover · negation_scope · word:<id>(PLAYBOOK 2절에 없는 낱말)
OK_KEY = "ko_check_ok"        # 항목에 붙이는 예외 {rule: 까닭}. 원문과 대조한 별도 실행만 붙인다.
HELD_REASON = "ko_source_check"


def check(en: str, ko: str, *, numbers: bool = True, ok: Any = None) -> list[dict[str, Any]]:
    """영문 원문만 본다(한국어 원문은 ko_wording_guard 의 몫). numbers=False 는 판독본(483 상세)용 —
    그쪽 숫자는 양식 번호가 섞여 있어 findings_detail_qa 가 따로 본다."""
    en, ko = str(en or ""), str(ko or "")
    if not en.strip() or not ko.strip() or ko_wording_guard.is_korean_source(en):
        return []
    found: list[dict[str, Any]] = []
    if numbers:
        lost, added = number_gaps(en, ko)
        if lost:
            found.append({"rule": "num_lost", "hold": True, "detail": ", ".join(lost)})
        if added:
            found.append({"rule": "num_added", "hold": True, "detail": ", ".join(added)})
    found += [{"rule": r, "hold": True, "detail": ""} for r in negation_gaps(en, ko)]
    found += [{"rule": "term:" + t["id"], "hold": t["hold"], "detail": t["found"]} for t in term_gaps(en, ko)]
    found += extra_gaps(en, ko)
    found += [{"rule": "word:" + t["id"], "hold": False, "detail": t["_ko_bad"].search(ko).group(0)}
              for t in _table()["words"] if t["_en"].search(en) and t["_ko_bad"].search(ko)]
    paren = paren_english(ko)
    if paren:
        found.append({"rule": "paren", "hold": True, "detail": ", ".join(paren)})
    allowed = ok if isinstance(ok, dict) else {}
    return [f for f in found if not str(allowed.get(f["rule"]) or "").strip()]


def held(en: str, ko: str, *, live_ko: str = "", numbers: bool = True, ok: Any = None) -> list[dict[str, Any]]:
    """공개를 미룰 까닭. 이미 공개된 국문(live_ko)을 고치는 묶음이면 새로 생긴 흠만 막는다 —
    한 가지 흠을 고친 글이 옛 흠이 남았다는 이유로 막히면 공개 글은 더 나쁜 채로 남는다."""
    now = [f for f in check(en, ko, numbers=numbers, ok=ok) if f["hold"]]
    if not now or not str(live_ko or "").strip():
        return now
    before = {(f["rule"], f["detail"] if f["rule"].startswith("num_") else "")
              for f in check(en, live_ko, numbers=numbers)}
    return [f for f in now if (f["rule"], f["detail"] if f["rule"].startswith("num_") else "") not in before]


def reason_text(found: list[dict[str, Any]]) -> str:
    """로그·보고서용 한 줄. 원문 글은 싣지 않는다 — 규칙 이름과 걸린 낱말·숫자만."""
    return "; ".join(f["rule"] + (f" ({f['detail']})" if f["detail"] else "") for f in found)


def main(argv: list[str] | None = None) -> int:
    """묶음 파일에서 걸린 글을 보여 준다(고치지 않는다). 막힐 것이 있으면 1."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="영문 원문과 국문이 어긋난 글 보기 — 막음과 표시")
    ap.add_argument("files", nargs="+", help="translations/outbox 또는 detail_outbox 묶음 JSON")
    args = ap.parse_args(argv)
    blocked = 0
    for name in args.files:
        for item in json.loads(Path(name).read_text(encoding="utf-8")):
            detail = "detail_text" in item
            en, ko = (item.get("detail_text"), item.get("detail_text_ko")) if detail else (
                item.get("finding_text"), item.get("finding_text_ko"))
            found = check(en, ko, numbers=not detail, ok=item.get(OK_KEY))
            for hold, label in ((True, "막음"), (False, "표시")):
                part = [f for f in found if f["hold"] is hold]
                if part:
                    blocked += hold
                    print(f"{item.get('finding_id')}\t{label}\t{reason_text(part)}")
    print(f"막힌 글 {blocked}건")
    return 1 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
