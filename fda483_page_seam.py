# -*- coding: utf-8 -*-
"""FDA 483 쪽 넘김 자리의 양식 글자를 걷고 앞뒤 본문을 잇는다(순수 함수, 외부 요청 없음).

483 은 쪽마다 서명란(아래)과 머리말(위)이 다시 찍힌다. 스캔 글자층은 라벨을 깨뜨리고(`TYPEE6T r~lt:U`) 순서도
섞어, 라벨 하나를 닻으로 삼는 `collect_fda_483._join_483_pages` 는 주소·업체명·시설 유형 값을 관찰 글에 남기거나
그 자리에서 관찰을 끊었다. 라벨은 깨져도 **값은 한 문서 안에서 쪽마다 같다.** 그래서

  ① 문서에서 라벨 곁에 되풀이되는 줄(주소·업체명·수신인·서명자)을 배우고,
  ② 양식 줄이 모인 덩어리를 찾아 그 줄들만 걷는다. 글줄(산문)은 덩어리의 경계이고 걷지 않는다.

확신이 없으면 그대로 둔다 — 덩어리에 양식 근거가 셋 미만이거나, 뒤가 양식 뒷면 고지·문서 끝이면 손대지 않는다.
걷은 결과를 쓸지는 `merge_rows` 가 관찰마다 다시 본다: 종전 글이 하나라도 빠지면 종전 결과를 쓴다.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Callable

_FOLD = str.maketrans({"0": "o", "1": "i", "l": "i", "|": "i", "!": "i", "5": "s", "8": "b", "$": "s"})


def line_key(line: str) -> str:
    """판독 흔들림(l/1/I, O/0, S/5, B/8)과 띄어쓰기를 접은 줄 열쇠."""
    return re.sub(r"[^a-z0-9]", "", line.lower().translate(_FOLD))


# ── 양식 줄 ────────────────────────────────────────────────────────────────
# 라벨은 모두 대문자로 찍힌다. 대문자 고정이라 산문의 같은 낱말은 걸리지 않는다.
_HEADER_LABEL_RE = re.compile(
    r"DEPA\S{2,10}\s*OF\s*HEA|F[O0]{2}[DO0]\s*AN[DO0]\s*DR[UV][GC]\s*AD|DISTRICT\s*(?:OFFICE|ADD)|PHONE\s*NUM"
    r"|(?<!\*)DATE\S{0,5}\s*OF\s*INS|\bFE[I1l]\s*NUM|NAME\s*AND\s*T[I1l]T|WHOM\s*REP|FIRM\s*NAM|STREET\s*A|C[I1l]TY\s*[,.]\s*STAT"
    r"|Z[I1l]P\s*COD|TYPE\s*(?:OF\s*)?EST|ESTABL[I1l]SHMENT\s*[I1l]NS")
_HEADER_VALUE_RE = re.compile(
    r"Industry\s*[I1l]nform|www\.\s*fda|fda\.\s*gov|hhs\.\s*gov|Fax\s*:|\(\s*\d{3}\s*\)\s*\d{3}\s*-\s*\d{4}", re.I)
_FOOTER_LABEL_RE = re.compile(
    r"EMP\S{0,6}?O[YV]|SEE\s*REV|REVERSE\s*(?:OF|$)|\bOF\s*TH[I1l]S\s*PAGE|DATE\s*[I1l]SSU|F[O0]RM\s*F\s?D(?:A|\S{1,3}\s*483)|PREV\S{2,5}\s*ED"
    r"|[I1l]NSP\S{2,7}\s*O\S{0,2}BS?\.?SER|EDIT\S{2,3}\s*OBS|\bPA[GO]E\s*\S{1,3}\s*(?:[O0]F|of)\s*\S{1,3}(?:\s*PAGES?)?\s*$|^\s*(?:SEE|REVERSE|PAGES?|AMENDMENT\s*\d*)\s*$")
_FOOTER_ONLY_RE = re.compile(
    r"^\W*(?:EMP\S{0,6}?O[YV]E\S*\s*S[I1l]G|SEE\s*REVERSE|(?:REVERSE\s*)?OF\s*TH[I1l]S\s*PAGE|DATE\s*ISSUED|F[O0]RM\s*FDA|[I1l]NSPECTIONAL\s*OBSERV"
    r"|TYPE\s*(?:OF\s*)?ESTABL|CITY\s*[,.]\s*STATE\s*[,.]\s*Z|DISTRICT\s*(?:OFFICE\s*)?ADDRESS|NAME\s*AND\s*TITLE\s*OF)")
_STAMP_RE = re.compile(
    r"\b(?:D|O|o)\S{5,9}\s*s\S{1,3}n\S{1,2}\s*[bB]|^\W*\S{0,2}ate:?\s*\d{4}\.\d\d|^\W*\d\d:\d\d:\d\d\s*[-+]\d\d|^\W*X\s*$|^\s*Signed\s+By\b|\bDate\s+Signed\b", re.I)
# 의료기기용 체크박스 안내(`Use this check box to generate the required 483 statement on page 1 for medical device observations`) — 여러 줄로 갈린다.
_CHECKBOX_RE = re.compile(
    r"\bus\w\s+\S{3,5}\s+c\S{3,5}\s*box\b|required\s*483\s*s\w{4,9}\s*on\s*page|^\W*[1Il]?\s*for\s+medical\s+de\S{3,5}\s+ob\S{6,12}\W*$", re.I)
# 지적 끝의 `THIS IS A REPEAT OBSERVATION` — 대문자 한 줄이지만 본문이다.
_REPEAT_RE = re.compile(r"\bREPEAT\S{0,2}\s*(?:483\s*)?O\s?B\s?S\s?E|\bREPEAT\b.{0,40}(?:INSPECTION|483)", re.I)
_SIGNER_RE = re.compile(
    r",\s*(?:[A-Z][A-Za-z]{1,5}\s+)?(?:[I1l]\s?n\s?v\s?e\s?s\s?t\s?i\s?g\s?a\s?t|Consumer\s+Safety|CSO\b|Microbiolog|Chemist|Biologist|Compliance\s+Off"
    r"|National\s+Expert|Drug\s+Special|Staff\s+Fellow|Regulatory\s+Off|FDA\s+Center|Generic\s+Drug|Office\s+of\s+(?:Int|Reg|Pharm))")
_PAGE_NO_RE = re.compile(r"^\W*P[A-Z0]{1,2}[E£€]?S?\s*\S{1,3}\s*[o0][fl1ij]?\s*\S{1,3}\s*(?:P\S{2,5})?\W*$", re.I)
# 글자가 깨진 쪽 번호(`PAGB 3 OF 4 PAGBS`·`PAGE101' 11 PAGES`)
_PAGE_NO_LOOSE_RE = re.compile(r"^\W*(?:P|l'|I')[A-Z]\S{1,3}\s*\S{1,3}\s*\S{0,3}\s*\S{0,3}\s*P[A-Z]\S{2,5}\W*$")
_FORM_VOCAB = ("ADDRESS", "PHONENUMBER", "INSPECTION", "INDIVIDUAL", "REPORTISSUED", "STREETADDRESS", "ZIPCODE", "COUNTRY",
               "ESTABLISHMENT", "INSPECTED", "DEPARTMENT", "SERVICES", "ADMINISTRATION", "DISTRICT", "EMPLOYEE",
               "SIGNATURE", "REVERSE", "OBSOLETE", "EDITION", "PREVIOUS", "INSPECTIONAL", "OBSERVATIONS", "FEINUMBER", "FIRMNAME")
_CAPS_FIX = str.maketrans({"0": "O", "5": "S", "8": "B", "1": "I", "$": "S", "|": "I", "!": "I", "£": "E", "l": "I"})
_DATE_RE = re.compile(r"\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{2,4}\s*\*?")

# 양식 안내문 — 머리말 바로 뒤에 다시 찍힌 것만 걷는다.
_NOTICE_HEAD_RE = re.compile(r"^\W*Th\w{1,2}\s+document\s+lists\s+observations\b", re.I)
_NOTICE_TAIL_RE = re.compile(r"(?:\bWE\)?\s+OBSERVED\W*$|OBSERVED\s*:\s*$|address\s+above\W*$)", re.I)
_NOTICE_MAX_LINES = 14
# 여기부터는 관찰 목록이 아니다(양식 뒷면·주석·회신) — 앞 덩어리를 걷으면 고지가 마지막 관찰에 붙는다.
_LIST_END_RE = re.compile(
    r"observations?\s+of\s+objectionable|Section\s+704|Pursuant\s+to\s+Sec|Annotations?\s+to\s+Observ|^\s*Dear\b|\*?\s*DATES\s+OF\s+INSP", re.I)
_OBS_HEAD_RE = re.compile(r"^\s*O\s?B\s?S\s?E\s?R\s?V\S{2,6}?\W{0,3}\s*(?:#|No\.?)?\s*[0-9IlL|]{1,3}\b", re.I)
_PLAIN_WORD_RE = re.compile(r"(?<!\S)[(\"'“]?[a-z]{2,}[.,;:)\"'”]*(?!\S)")       # 띄어쓰기로 갈린 온전한 낱말
_LOWER_WORD_RE = re.compile(r"(?<![A-Za-z])[a-z]{2,}(?![A-Za-z])")


def _is_sentence(line: str) -> bool:
    """본문인 줄 — 항목 표지로 시작하거나 be 동사·조동사가 든 글, 함량·로트·건 번호가 든 표 줄. 머리말 값(주소·직함·시설 유형)에는 없다."""
    return bool(_BODY_RE.search(line) or _REPEAT_RE.search(line) or re.match(r"\s*(?:\(?(?:[ivx]{1,4}|[A-Za-z]|\d{1,2})[.)]\s+\S|[•·\-–]\s+[A-Z])", line) and _lower_words(line) >= 2
                or _lower_words(line) >= 3 and _VERB_RE.search(line)
                or re.match(r"\s*(?:Specifically|For example)\b", line))


_BODY_RE = re.compile(
    r"\d\s*(?:mg|mcg|ug|m[lL]|IU|CFU|cfu|ppm|days?)\b|\b(?:[Ll]ots?|BUD|[Bb]atch(?:es)?|[Cc]ase|QN|CAPA|SOP|Serial|Equipment\s+ID)\b|\b(?:made\s+on|dated)\b|medwatch", re.A)
_VERB_RE = re.compile(
    r"\b(?:is|are|was|were|be|been|not|did|does|do|has|have|had|which|that|this|your|you|during|when|failed|observed)\b")


def _broken_form_words(line: str) -> int:
    n = 0
    for tok in re.findall(r"\S{5,}", line):
        if "REDAC" in tok.upper():
            continue
        w = re.sub(r"[^A-Z]", "", tok.translate(_CAPS_FIX))
        if len(w) >= 5 and len(w) >= 0.6 * len(tok) and sum(c.isupper() for c in tok) >= 0.4 * len(tok):
            n += any(abs(len(w) - len(v)) <= 2 and SequenceMatcher(None, w, v).ratio() >= 0.72 for v in _FORM_VOCAB)
    return n


def _lower_words(line: str) -> int:
    return len(_LOWER_WORD_RE.findall(line))


def _is_heading(line: str) -> bool:
    """관찰 표제 줄 — 깨진 꼴(`OBSERVATIO~ 6`)까지. `INSPECTIONAL OBSERVATIONS` 는 양식 이름이라 아니다."""
    if _OBS_HEAD_RE.match(line) or re.match(r"\s*ITEM\s*#?\s*\S{1,2}\W*$", line):
        return True
    m = re.match(r"^\s*(\S.{4,16}?)[\s#.:\-]*(?<![0-9A-Za-z])[0-9IlL|]{1,2}\W*$", line)
    if not m:
        return False
    word = re.sub(r"[^A-Z]", "", m.group(1).translate(_CAPS_FIX).upper())
    return SequenceMatcher(None, word, "OBSERVATION").ratio() >= 0.72


def form_kind(line: str) -> str:
    """양식 줄이면 'H'(머리말)·'F'(서명란)·'V'(값뿐인 줄), 아니면 ''. 산문 낱말이 많은 줄은 양식 줄이 아니다."""
    s = line.strip()
    if not s or _is_heading(s):
        return ""
    if _CHECKBOX_RE.search(s):
        return "F"
    if _BODY_RE.search(s) or _is_sentence(s) and not _HEADER_VALUE_RE.search(s) or _lower_words(s) >= 6 and not _HEADER_VALUE_RE.search(s):
        return ""                                    # 본문 줄에 표지가 붙은 꼴 — 줄 단위로는 손대지 않는다
    if re.search(r"\d", s) and (_PAGE_NO_RE.match(s) or len(s) < 28 and _PAGE_NO_LOOSE_RE.match(s)) or _FOOTER_LABEL_RE.search(s) or _STAMP_RE.search(s) or (len(s) < 90 and _SIGNER_RE.search(s)):
        return "F"
    if _HEADER_LABEL_RE.search(s) or _HEADER_VALUE_RE.search(s):
        return "H"
    if _lower_words(s) <= 1 and _broken_form_words(s) >= 1:
        return "H"
    rest = _DATE_RE.sub("", s)
    if len(s) >= 7 and rest != s and not re.sub(r"[\W_]", "", rest):
        return "V"                                   # 날짜만 있는 줄
    return ""


# ── 되풀이되는 값 배우기 ────────────────────────────────────────────────────
_NEAR = 9
_KEY_MIN = 6


@dataclass
class HeaderValues:
    keys: set[str] = field(default_factory=set)
    signers: set[str] = field(default_factory=set)

    def match(self, line: str) -> bool:
        k = line_key(line)
        if len(k) < _KEY_MIN or _is_sentence(line) or _is_heading(line):
            return False
        if k in self.keys:
            return True
        if _lower_words(line) < 6 and any(s in k for s in self.signers):
            return True                              # 전자서명 스탬프(`<이름> -S …`)
        return any(abs(len(k) - len(h)) <= max(2, len(h) // 6) and SequenceMatcher(None, k, h, autojunk=False).ratio() >= 0.85
                   for h in self.keys if len(h) >= 8)


def learn_header_values(lines: list[str], kinds: list[str], hints: tuple[str, ...] = ()) -> HeaderValues:
    """라벨 곁에서 두 번 이상 되풀이된 줄. 본문 표에서 되풀이된 줄은 곁에 라벨이 없어 들어오지 않는다."""
    n = len(lines)
    near = [sum(1 for j in range(max(0, i - _NEAR), min(n, i + _NEAR + 1)) if j != i and kinds[j]) for i in range(n)]
    spots: dict[str, list[int]] = defaultdict(list)
    for i, ln in enumerate(lines):
        k = line_key(ln)
        if len(k) >= _KEY_MIN and not kinds[i] and not _is_heading(ln) and not _is_sentence(ln) and re.search(r"[A-Z0-9]", ln):
            spots[k].append(i)
    keys = {line_key(h) for h in hints if len(line_key(h)) >= _KEY_MIN}
    for k, at in spots.items():
        if len(at) >= 2 and at[-1] - at[0] > 2 * _NEAR and sum(near[i] >= 3 for i in at) >= 0.75 * len(at) \
                and not k.startswith(("specificaiiy", "forexampie")):
            keys.add(k)
    signers = set()
    for ln in lines:
        m = _SIGNER_RE.search(ln)
        if m and len(ln) < 120:
            name = re.search(r"(?:[A-Z][\w.'\-]*\s+){1,3}[A-Z][\w'\-]+\s*$", ln[:m.start()])
            if name and len(line_key(name.group(0))) >= 8:
                signers.add(line_key(name.group(0)))
    return HeaderValues(keys, signers)


# ── 덩어리 걷기 ────────────────────────────────────────────────────────────
_GAP_MAX = 7


def _is_text_line(line: str) -> bool:
    """본문일 수 있는 줄 — 소문자 낱말이 둘 이상이고 글자가 대부분이거나, 함량·로트·건 번호가 든 줄."""
    if _BODY_RE.search(line) or _REPEAT_RE.search(line) or _lower_words(line) >= 4 or re.match(r"\W*(?:Specifically|For\s+example)\b", line):
        return True
    s = re.sub(r"\s+", "", line)
    return len(_PLAIN_WORD_RE.findall(line)) >= 2 and sum(c.isalpha() for c in s) >= 0.6 * len(s)


_TERMINATED_RE = re.compile(r"[.;:?!][\"'”)]?\s*$")
_ITEM_MARK_RE = re.compile(r"^\s*\(?(?:[A-Za-z]|\d{1,2}|[ivx]{1,4})[.)]\s*$")


def _edge_junk_above(lines: list[str], top: int, floor: int) -> int:
    """덩어리 바로 위의 서명 찌꺼기(`~v~` 꼴)까지 넓힌 시작 줄. 앞 글이 마침표로 끝났을 때만."""
    j = top
    while j > floor and top - j < _GAP_MAX:
        prev = lines[j - 1]
        if _is_heading(prev):
            return j                                 # 표제가 쪽 바닥에 걸렸다 — 표제와 덩어리 사이는 서명 찌꺼기뿐이다
        if _TERMINATED_RE.search(prev) and re.search(r"[A-Za-z]{2}", prev) or _is_text_line(prev):
            return j if _TERMINATED_RE.search(prev) else top
        j -= 1
    return top


def _edge_junk_below(lines: list[str], last: int, after_heading: bool = False) -> int:
    """덩어리 바로 아래의 글자 없는 줄까지 넓힌 끝 줄(항목 표지 `A.` 는 남긴다). 표제 바로 뒤의 덩어리면 첫 글줄까지."""
    j = last
    if after_heading:
        for t in range(last + 1, min(len(lines), last + 1 + _GAP_MAX)):
            if _is_heading(lines[t]) or _ITEM_MARK_RE.match(lines[t]):
                break
            if _is_text_line(lines[t]):
                return t - 1
    while j + 1 < len(lines) and j - last < _GAP_MAX and not _ITEM_MARK_RE.match(lines[j + 1]) \
            and len(re.sub(r"[^A-Za-z0-9]", "", lines[j + 1])) < 3:
        j += 1
    return j


@dataclass
class Seams:
    text: str
    dropped: list[str] = field(default_factory=list)     # 걷은 양식 줄
    values: set[str] = field(default_factory=set)        # 이 문서에서 배운 머리말·서명란 값(`line_key` 꼴)
    between: list[str] = field(default_factory=list)     # 그 가운데 양식 근거 없이 사이에 끼어 걷힌 줄(본문일 수 있다)


def _repeated_lines(lines: list[str]) -> set[str]:
    """세 번 넘게 되풀이된, 문장이 아닌 줄. 걷는 근거로는 약해 `merge_rows` 의 '새로 붙은 양식 글자' 판정에만 쓴다."""
    n: dict[str, int] = defaultdict(int)
    for ln in lines:
        if "REDAC" not in ln.upper() and not _is_heading(ln):
            n[line_key(ln)] += 1
    return {k for k, c in n.items() if c >= 3 and len(k) >= 9 and not k.startswith("specificaiiy")}


def clean_page_seams(text: str, establishment_type: str = "", fei_number: str = "", firm_name: str = "",
                     start: int = 0) -> Seams:
    """`start` 뒤에서 쪽 넘김 양식 덩어리를 걷은 글과 걷은 줄. 걷을 것이 없으면 입력 그대로."""
    lines = text.split("\n")
    kinds = [form_kind(ln) for ln in lines]
    known = learn_header_values(lines, kinds, (establishment_type, fei_number, firm_name))
    strong = [bool(k) or known.match(ln) for k, ln in zip(kinds, lines)]
    pos, first = 0, 0
    for first, ln in enumerate(lines):               # start 이후의 첫 줄
        if pos >= start:
            break
        pos += len(ln) + 1
    often = Counter(line_key(ln) for ln in lines)
    drop: set[int] = set()
    sure: set[int] = set()
    i, n = first, len(lines)
    while i < n:
        if not strong[i]:
            i += 1
            continue
        block, gap, j = [i], 0, i + 1
        while j < n and gap <= _GAP_MAX:
            if strong[j]:
                block.append(j)
                gap = 0
            elif _NOTICE_HEAD_RE.match(lines[j]) and any(kinds[b] == "H" for b in block):
                stop = next((t for t in range(j, min(n, j + _NOTICE_MAX_LINES)) if _NOTICE_TAIL_RE.search(lines[t])), None)
                if stop is None:
                    break
                block.extend(range(j, stop + 1))
                j, gap = stop, 0
            elif _is_text_line(lines[j]) or _is_heading(lines[j]) or _LIST_END_RE.search(lines[j]):
                break
            elif lines[j].strip():
                gap += 1
            j += 1
        last = block[-1]
        i = last + 1
        labels = sum(1 for b in block if kinds[b] in ("H", "F"))
        distinct = {line_key(lines[b]) for b in block}
        # 서명란·머리말 라벨은 관찰 글에 나오지 않는 말이라 하나만 남아 있어도 쪽 경계다. 그 밖에는 근거 셋을 요구한다.
        if not any(_FOOTER_ONLY_RE.search(lines[b]) for b in block) and (len(distinct) < 3 or labels < 1):
            continue
        after = [ln for ln in lines[last + 1:last + 40] if ln.strip()][:6]
        if not after or any(_LIST_END_RE.search(ln) for ln in after):
            continue
        top = _edge_junk_above(lines, block[0], first)
        above = next((lines[t] for t in range(top - 1, first - 1, -1) if lines[t].strip()), "")
        sure.update(b for b in block if kinds[b] != "V" or "-" in lines[b] or often[line_key(lines[b])] > 1)
        drop.update(range(top, _edge_junk_below(lines, last, _is_heading(above)) + 1))
    return Seams("\n".join(ln for i, ln in enumerate(lines) if i not in drop), [lines[i] for i in sorted(drop)],
                 known.keys | known.signers | _repeated_lines(lines), [lines[i] for i in sorted(drop - sure)])


# ── 새 결과를 쓸지 ─────────────────────────────────────────────────────────
def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text)


def strip_form_words(fragment: str, dropped: list[str]) -> str:
    """토막에서 걷은 양식 줄의 낱말(이어진 두 낱말씩 견줌)을 뺀 나머지."""
    have: set[tuple[str, str]] = set()
    for ln in ("\n".join(dropped)).splitlines():
        t = [w.lower() for w in _tokens(ln)]
        have.update(zip(t, t[1:]))
    raw = _tokens(fragment)
    low = [w.lower() for w in raw]
    form = [False] * len(raw)
    for i, pair in enumerate(zip(low, low[1:])):
        if pair in have:
            form[i] = form[i + 1] = True
    return " ".join(w for w, f in zip(raw, form) if not f)


_REAL_WORD_RE = re.compile(r"(?<![A-Za-z])[a-z]{3,}(?![A-Za-z])")


# 머리말 값에 되풀이되는 말 — 판독이 갈라 놓아(`Drug Pr oducts`) 걷은 줄과 짝이 안 맞아도 양식 몫으로 본다.
_HEADER_VOCAB = frozenset(
    "producer sterile nonsterile non drug drugs product products manufacturer outsourcing facility pharmacy pharmaceutical "
    "pharmaceuticals finished repacker relabeler investigator information industry employee officer president director "
    "federal agencies response responses reverse page edition obsolete inspectional observations signature".split())


def _real_words(text: str) -> list[str]:
    # 가림 표지(`[redacted]`)는 원문 글이 아니라 우리가 붙인 표지라 세지 않는다.
    return [w for w in _REAL_WORD_RE.findall(text) if w != "redacted"]


def _trim_tail(new: dict[str, str], old: dict[str, str], dropped: list[str]) -> dict[str, str]:
    """상세 끝에 새로 붙은 찌꺼기(`… quality. ISSUED ~v.,`)를 뗀다. 종전 글에 있던 꼬리는 건드리지 않는다."""
    detail, before = new.get("detail") or "", old.get("detail") or ""
    end = before.strip()[-40:]
    at = detail.rfind(end) + len(end) if len(end) == 40 and end[-1] in ".;:?!)]" and end in detail else 0
    stops = [m.end() for m in re.finditer(r"[a-z)\]\d][.;:?!][\"'”)]?(?=\s)", detail)]
    # 종전 글이 끝난 바로 그 자리 뒤는 너그럽게(시설 유형·서명 스탬프), 다른 자리 뒤는 낱말이 거의 없을 때만.
    for cut, limit in ((at, 5), (stops[-1] if stops else 0, 2)):
        tail = detail[cut:].strip() if cut else ""
        if tail and tail not in before and "REPEAT" not in tail and len(_real_words(strip_form_words(tail, dropped))) < limit:
            return {**new, "detail": detail[:cut].rstrip()}
    return new


def _junk_len(fragments: list[str]) -> int:
    """토막들 가운데 글로 읽히지 않는 것(낱말 셋 중 하나도 못 되는 소문자 낱말, 함량·로트 표도 아님)의 길이."""
    return sum(len(x) for x in fragments
               if len(x) >= 12 and not _BODY_RE.search(x) and len(_real_words(x)) < 0.35 * len(x.split()))


def _ends_worse(old: dict[str, str], new: dict[str, str]) -> bool:
    """문장이 끝나 있던 관찰이 끊긴 채 끝나는가 — 글이 늘었어도 받지 않는다."""
    a, b = (r.get("detail") or r.get("deficiency") or "" for r in (old, new))
    return bool(_TERMINATED_RE.search(a)) and not _TERMINATED_RE.search(b)


# 대소문자까지 흐트러진 양식 글자. 산문에도 나올 수 있어 걷는 근거가 아니라 '새로 붙었나' 를 볼 때만 쓴다.
_LOOSE_MARK_RE = re.compile(r"\bOF\s*TH[I1l]S\s*PAGE|EMPLOYEE\(S\)|EMPLOYEE\S{0,3}\s*SIGNATURE|FDA\s*4\S{2}\s*\(\S|\bPAGE\s*\S{1,3}\s*OF\b", re.I)


def _signer_titles(text: str) -> int:
    """직함이 깨진 서명자(`…, tnve atigator`·`…, CSC`)까지 센 수 — '새로 붙었나' 를 볼 때만 쓴다."""
    n = len(re.findall(r"[a-z][,.]\s*(?:DDC|CS[COo])\b", text))
    for m in re.finditer(r"[,.]\s*(?=(\S[\w\s.~'|]{8,16}))", text):
        word = re.sub(r"[^a-z]", "", m.group(1).lower())
        n += any(SequenceMatcher(None, word[:k], "investigator").ratio() >= 0.8 for k in (10, 11, 12, 13))
    return n


def _row_text(row: dict[str, str]) -> str:
    return f"{row.get('deficiency') or ''} {row.get('detail') or ''}"


def _form_marks(row: dict[str, str], values: set[str]) -> Counter[str]:
    """그 관찰에 남아 있는 양식 글자(배운 값·라벨·서명자)와 나온 횟수."""
    text = _row_text(row)
    key = line_key(text)
    marks = Counter({v: key.count(v) for v in values if len(v) >= 8 and v in key})
    marks["signer"] = _signer_titles(text)
    return marks + Counter(
        re.sub(r"\W", "", m.group(0))[:6] for rx in (_HEADER_LABEL_RE, _HEADER_VALUE_RE, _FOOTER_LABEL_RE, _SIGNER_RE, _LOOSE_MARK_RE, _CHECKBOX_RE)
        for m in rx.finditer(text))


# 표 값 — 백분율·로트 꼴 번호. 양식 줄 사이에 끼어 있어도 본문이다.
_DATA_RE = re.compile(r"\d\s*%|\b[A-Z]{1,3}\d{3,}\b|\bvs\b", re.A)
_REDACTED_RE = re.compile(r"[<\[(]*\s*redact\w*(?:\s*b\s*\(?\d\)?)?\s*[>\])]*", re.I)


def _lost_body_line(old: dict[str, str], new: list[dict[str, str]], seams: Seams, vocab: set[str]) -> bool:
    """끼어 걷힌 줄 가운데 본문(표 값·본문에 나오는 낱말로 된 표 머리·낱개 날짜 여럿)이 이 관찰에서 빠졌는가.

    대문자로 시작하는 표 머리(`Assay Result`)는 이름·주소와 생김새가 같아, 그 문서 본문이 소문자로 쓰는 낱말인지로 가른다."""
    was, now, dates = line_key(_row_text(old)), line_key(" ".join(map(_row_text, new))), 0
    for ln in seams.between:
        parts = [line_key(p) for p in _REDACTED_RE.split(ln)]
        if not any(len(k) >= 4 and k in was and k not in now for k in parts):
            continue
        words = {w.lower() for w in re.findall(r"[A-Za-z]{5,}", _REDACTED_RE.sub(" ", ln))} - _HEADER_VOCAB
        if _DATA_RE.search(ln) or len(words & vocab) >= 2 or words and words <= vocab:
            return True
        dates += bool(_DATE_RE.search(ln))
    return dates >= 2


def merge_rows(old: list[dict[str, str]], new: list[dict[str, str]], seams: Seams,
               lost_text: Callable[[list[dict[str, str]], list[dict[str, str]]], list[str]],
               is_prose: Callable[[str], bool]) -> list[dict[str, str]]:
    """종전 결과(old)와 이음새를 걷은 결과(new) 가운데 나아진 것만 고른다.

    · 종전 글이 하나라도 빠지면(양식 줄 몫 제외) 그 관찰은 종전 행, 관찰 번호가 줄거나 뒤섞이면 문서 전체가 종전 결과.
    · 종전 글에 없던 양식 글자가 붙거나 읽히지 않는 글자가 늘거나 문장이 끊긴 채 끝나면 종전 행.
    · 글이 늘지도, 양식 글자가 빠지지도 않았으면 종전 행(찌꺼기만 붙은 꼴)."""
    dropped = seams.dropped
    between = set(seams.between)
    sure = [ln for ln in dropped if ln not in between]       # 끼어 걷힌 줄의 낱말은 양식 몫으로 치지 않는다
    form = {w.lower() for ln in sure for w in _tokens(ln)} | (_HEADER_VOCAB if dropped else set())

    vocab = {w for ln in seams.text.split("\n") if _is_text_line(ln) for w in re.findall(r"(?<![A-Za-z])[a-z]{5,}", ln)}

    def lost(a: list[dict[str, str]], b: list[dict[str, str]]) -> bool:
        if any(_lost_body_line(row, b, seams, vocab) for row in a):
            return True
        for x in lost_text(a, b):
            if _REPEAT_RE.search(x):
                return True
            words = [w for w in _real_words(strip_form_words(x, sure)) if w not in form]
            if len(words) >= 2 or any(len(w) >= 5 for w in words):
                return True
        return False

    def worse(a: dict[str, str], b: dict[str, str]) -> bool:
        t, u = a.get("deficiency") or "", b.get("deficiency") or ""
        if t != u and t[:1].isupper() and (u.endswith(t) or not u[:1].isupper()):
            return True                                  # 표제 앞에 찌꺼기가 붙었다
        return _ends_worse(a, b) or bool(_form_marks(b, seams.values) - _form_marks(a, seams.values))

    def repeats(*rows: dict[str, str]) -> int:
        return sum(len(re.findall(r"\bREPEAT", _row_text(r))) for r in rows)

    if not new or not old:
        return old
    unmarked = repeats(*old) > repeats(*new)             # `THIS IS A REPEAT OBSERVATION` 이 어딘가에서 빠졌다
    a, b = [r["number"] for r in old], [r["number"] for r in new]
    if a != b:
        nums = [int(x) for x in b if x.isdigit()]
        grown = len(nums) == len(b) and nums == sorted(set(nums)) and set(a) < set(b)
        was = {r["number"]: r for r in old}
        broke = any(worse(was[r["number"]], r) for r in new if r["number"] in was)
        return new if grown and not broke and not unmarked and not lost(old, new) else old
    out = []
    for o, n in zip(old, new):
        if o == n or unmarked and repeats(o) > repeats(n) or lost([o], new):
            out.append(o)
            continue
        gained = any(is_prose(x) for x in lost_text([n], [o]))
        removed = sum(len(x) for x in lost_text([o], [n]))
        added = sum(len(x) for x in lost_text([n], [o]))
        best = _trim_tail(n, o, dropped) if gained or removed > added else o
        more_junk = best is not o and _junk_len(lost_text([best], [o])) > _junk_len(lost_text([o], [best]))
        out.append(o if more_junk or worse(o, best) else best)
    return out
