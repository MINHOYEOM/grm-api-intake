#!/usr/bin/env python3
"""식약처 회수·행정처분 한 건에서 제품과 처분 범위를 꺼내 허가 제품에 잇는 규칙(순수 함수, 외부 호출 없음).

왜 있는가
---------
- 처분은 품목코드가 쉼표로 여럿 붙는다. 수집기는 첫 코드만 조회한다(`_first_item_seq`).
- 품목코드 칸이 빈 처분은 제품 이름이 처분명·본문에만 있고, 수탁사 처분에는 위탁사 제품이 본문에만 나온다.
- '해당 제형 제조업무정지'는 이름이 나온 제품보다 처분 범위가 넓다.

규칙
----
1. 원천의 품목코드는 그대로 믿는다(basis='code').
2. 이름으로 잇는 것은 **같은 업체의 허가 제품 이름과 전체가 같을 때만** 한다. 허가일자는 후보가 여럿일 때
   고르는 데만 쓴다 — 원문의 허가번호·허가일자에는 복사 실수가 있다(네 품목이 모두 제858호로 적힌 처분).
3. 후보가 여럿 남으면 고르지 않고 모두 `check` 로 둔다. 못 이은 이름도 버리지 않고 남긴다.
4. '등 77품목'처럼 원문이 목록을 줄였으면 `incomplete` 로 표시한다. 처분명이 품목코드보다 많은 제품을 적었을 때도
   그렇다 — 코드에 없는 이름은 이름 언급으로 더한다.
5. 원천의 품목코드가 허가 자료에서 다른 업체 것이면 그 연결은 `check` 로 둔다(상호 변경·양도·수탁일 수 있어 버리지 않는다).
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Iterable

RULE_VERSION = "mfds-signal-products/v3"

SCOPE_ITEMS = "items"          # 이름이 나온 품목
SCOPE_FORM = "dosage_form"     # 그 제형 전체
SCOPE_FIRM = "firm"            # 전 제조·수입업무, 업 허가취소, 제조소 폐쇄
SCOPE_GMP_CERT = "gmp_cert"    # 적합판정 취소
SCOPE_CLINICAL = "clinical"    # 임상시험
SCOPE_NARCOTIC = "narcotic"    # 마약류 취급 업무
SCOPE_OTHER = "other"

ROLE_HOLDER = "holder"         # 처분·회수를 받은 업체의 제품
ROLE_CONSIGNOR = "consignor"   # 수탁사 처분 본문에 나온 위탁사의 제품

BASIS_CODE = "code"
BASIS_NAME = "name"
BASIS_CHECK = "check"          # 후보가 여럿 — 사람이 확인
BASIS_NONE = "none"            # 이름은 있으나 허가 제품에서 못 찾음

_ITEM_SEQ = re.compile(r"^\d{9}$")
_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
_QUOTES = "‘’'“”\"`´"
_OPEN, _CLOSE = "([{<", ")]}>"

_LIST_HEAD = re.compile(r"(?:\(\s*(?:대상|해당)\s*품목\s*\)|(?<!\()해당\s*품목\s*[:：]|\*\s*해당\s*품목\s*[:：]|"
                        r"\(\s*(?:대상|해당)\s*원료의약품\s*\)|(?<!\()(?:해당|대상)\s*원료의약품\s*[:：])")
# '해당 원료의약품 제조업무정지 …: 이름(제…호)' 도 이름이 적힌 품목 처분이다(v3)
_SANCTION_COLON = re.compile(r"(?:해당\s*품목|품목|(?:해당|대상)\s*원료의약품).{0,60}?(?:정지|금지|취소)[^:：\n]{0,40}\([^\n()]*\)[^:：\n]{0,40}[:：]|"
                             r"과징금[^:：\n]{0,60}(?:부과|처분)[^:：\n]{0,10}[:：]")
# 콜론 없이 바로 번호 목록이 이어지는 꼴: '해당품목 판매업무정지 3개월(기간)\n\n 1. …'
_SANCTION_NUMBERED = re.compile(r"해당\s*(?:품목|원료의약품)[^\n:：]*(?:정지|금지|취소)[^\n:：]*\n(?=\s*(?:1\.|①))")
# 이름이 앞에 오는 꼴: 'A(제…호) 및 B(제…호)에 대하여 해당품목 …'
_NAMES_FIRST = re.compile(r"([^\n○:：]+?)에\s*대하여\s*해당\s*(?:품목|원료의약품)")
_BLOCK_END = re.compile(r"\n\s*(?:[○ㅇ￮※<]|-\s|\*\s*(?!\())|[○￮※]|$")
_FINE = re.compile(r"과징금\s*산정\)\s*([^=\n]+?)\s*=")
_META = re.compile(r"[(\[<]\s*(?:허가번호|허가일자|등록번호|원료의약품\s*등록|제\s*\d{5,})")
_DATE = re.compile(r"((?:19|20)\d{2})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})(?!\d)")
_MORE = re.compile(r"등\s*(?:총\s*)?(\d+)\s*(?:개\s*)?품목")
_CONSIGNOR_TAG = re.compile(
    r"[‘'“]([^‘’'“”\n]+)[’'”]\s*(?:\(\s*제조번호[^)]*\))?\s*\[\s*위탁자\s*[:：]\s*([^\]\n]+)\]")
_CONSIGNOR_FROM = re.compile(
    r"[‘'“]([^‘’'“”\n]+)[’'”]\s*(?:\([^)]*\))?\s*(?:을|를)?\s*([^\s,]{2,30}?)(?:으로부터|로부터)\s*(?:제조를?\s*)?위탁\s*받아")
_QUOTED = re.compile(r"[‘'“]([^‘’'“”\n]{2,80})[’'”‘]")     # 닫는 따옴표를 잘못 쓴 원문이 있다
_FORM_NAME = (
    re.compile(r"해당\s*제형\s*\(([^()\n]+)\)"),
    re.compile(r"(?:\(\s*대상\s*제형\s*\)|해당\s*제형\s*[:：])\s*([^\n]+)"),
    re.compile(r"해당\s*제형[^:：\n]*정지[^\n]*?\)\s*[:：]\s*([^\n]+)"),
)


@dataclass(frozen=True)
class Mention:
    text: str                      # 원문에 적힌 제품 이름("" = 코드만 있음)
    firm: str                      # 이 제품의 업체(위탁사 제품이면 위탁사)
    role: str = ROLE_HOLDER
    item_seq: str = ""
    permit_date: str = ""          # YYYY-MM-DD, 원문에 있을 때만


@dataclass(frozen=True)
class Link:
    mention: Mention
    item_seq: str
    basis: str


@dataclass
class SignalProducts:
    scopes: list[str]
    forms: list[str]
    mentions: list[Mention]
    declared_count: int = 0        # 원문이 '등 N품목'이라고 밝힌 수(없으면 0)
    links: list[Link] = field(default_factory=list)
    uncoded_names: int = 0         # 품목코드가 있는 처분에서 처분명에만 나온 제품 이름 수

    @property
    def incomplete(self) -> bool:
        named = sum(1 for m in self.mentions if m.role == ROLE_HOLDER)
        return self.declared_count > named or self.uncoded_names > 0


def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "")


def firm_key(name: str) -> str:
    """법인꼴·띄어쓰기를 뺀 업체 이름. 글자가 전부 같을 때만 같은 업체로 본다."""
    s = _nfkc((name or "").replace("㈜", "(주)"))
    s = re.sub(r"\((?:주|유|재|사)\)|주식회사|유한회사|재단법인|사단법인", "", s)
    return re.sub(r"\s+", "", s).lower()


def _unit(s: str) -> str:
    s = _nfkc(s).lower()
    s = re.sub(r"\s+", "", s)
    s = s.replace("밀리그람", "밀리그램").replace("그람", "그램").replace("캅셀", "캡슐").replace("패취", "패치")
    s = re.sub(r"(?<=\d)mg", "밀리그램", s)
    s = re.sub(r"(?<=\d)ml", "밀리리터", s)
    s = re.sub(r"/ml", "/밀리리터", s)
    return re.sub(rf"[{re.escape(_QUOTES)}]", "", s)


def _drop_brackets(s: str) -> str:
    out, depth = [], 0
    for ch in s:
        if ch in _OPEN:
            depth += 1
        elif ch in _CLOSE:
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def product_key(name: str) -> str:
    """괄호(성분·수출명·규격)를 뺀 제품 이름."""
    return _unit(_drop_brackets(_nfkc(name))).rstrip(".,-:")


def product_full_key(name: str) -> str:
    return _unit(name)


def split_item_seqs(value: str | None) -> list[str]:
    """쉼표로 붙은 품목코드 전부. 9자리가 아닌 값은 코드로 쓰지 않는다. 되풀이는 하나로."""
    out: list[str] = []
    for part in (value or "").split(","):
        code = part.strip()
        if _ITEM_SEQ.match(code) and code not in out:
            out.append(code)
    return out


def _split_commas(s: str) -> list[str]:
    parts, buf, depth = [], [], 0
    for ch in s:
        if ch in _OPEN:
            depth += 1
        elif ch in _CLOSE:
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def split_names(block: str) -> list[str]:
    """제품 목록 글 → 이름들. 번호(①, 1.)와 줄바꿈으로 먼저 끊고, 그 안에서 괄호 밖 쉼표로 끊는다.

    번호로 먼저 끊는 까닭: 원문에 닫는 괄호가 빠진 항목이 있어, 쉼표만 보면 다음 항목까지 한 이름이 된다.
    """
    s = re.sub(rf"[{_CIRCLED}]", "\n", block or "")
    s = re.sub(r"(^|[\n,])\s*\d{1,3}\.(?:\s+|(?=[가-힣A-Za-z]))", r"\1\n", s)
    names: list[str] = []
    for line in s.split("\n"):
        names.extend(p.strip() for p in _split_commas(line) if p.strip())
    return names


def _clean_name(raw: str) -> tuple[str, str]:
    """이름 한 조각 → (제품 이름, 허가일자)."""
    m = _META.search(raw)
    name, tail = (raw[:m.start()], raw[m.start():]) if m else (raw, "")
    # '의약품 ‘가나정’에 대하여', '의약품(한약재) ‘가나녹용’' — 따옴표 앞의 갈래 말은 이름이 아니다
    name = re.sub(rf"^\s*(?:의약품|의약외품)(?:\s*\([^()]*\))?(?:\s*수입\s*품목)?\s*(?=[{re.escape(_QUOTES)}])", "", name)
    name = re.sub(rf"^[\s\-*·:：{re.escape(_QUOTES)}]+|[\s.\-*{re.escape(_QUOTES)}]+$", "", name)
    more = _MORE.search(name)
    if more:
        name = name[:more.start()].strip()
    name = re.sub(rf"[{re.escape(_QUOTES)}]\s*$", "", name).strip()
    date = ""
    found = _DATE.findall(tail)
    if found:
        y, mo, d = (int(x) for x in found[-1])
        try:
            date = dt.date(y, mo, d).isoformat()
        except ValueError:
            date = ""
    return name, date


def _looks_like_product(name: str) -> bool:
    if not 2 <= len(name) <= 200 or not re.search(r"[가-힣A-Za-z]", name):
        return False
    return not re.search(r"업무\s*정지|과징금|하여야|사실이|위반|기준서|경고\s*\(|^경고$|붙임|별도\s*공지|^\d{4}\s*\.", name)


def scopes_of(disposition: str, body: str = "") -> list[str]:
    """처분이 미치는 범위. 한 처분에 둘 이상일 수 있다."""
    d = _nfkc(disposition)
    if "임상시험" in d or ("임상시험" in _nfkc(body) and re.match(r"\s*[○\-]?\s*경고", d)):
        return [SCOPE_CLINICAL]
    if re.search(r"\(\s*마약류", d):
        return [SCOPE_NARCOTIC]
    out = []
    if re.search(r"적합판정.{0,40}취소", d, re.S):
        out.append(SCOPE_GMP_CERT)
    if re.search(r"(?:^|[\s○])전\s*(?:\(全\))?\s*(?:제조|수입|판매)\s*업무\s*정지|업\s*허가\s*취소|제조소\s*폐쇄", d):
        out.append(SCOPE_FIRM)
    if re.search(r"해당\s*제형|대상\s*제형", d):
        out.append(SCOPE_FORM)
    if re.search(r"(?:해당|대상)\s*\*?\s*(?:품목|원료의약품)", d):
        out.append(SCOPE_ITEMS)
    return out or [SCOPE_OTHER]


def forms_of(disposition: str) -> list[str]:
    out: list[str] = []
    for pattern in _FORM_NAME:
        for m in pattern.finditer(disposition or ""):
            for name in _split_commas(m.group(1)):
                name = name.strip(" .*-")
                if name and len(name) <= 40 and name not in out:
                    out.append(name)
        if out:
            break
    return out


def _named_in_disposition(disposition: str) -> list[tuple[str, str]]:
    d = disposition or ""
    found: list[tuple[str, str]] = []
    starts = [m.end() for m in _LIST_HEAD.finditer(d)] + [m.end() for m in _SANCTION_COLON.finditer(d)]
    starts += [m.end() for m in _SANCTION_NUMBERED.finditer(d)]
    for start in sorted(set(starts)):
        end = _BLOCK_END.search(d, start)
        block = d[start:end.start() if end else len(d)]
        if re.match(r"\s*\(\s*(?:대상|해당)\s*품목", block):
            continue
        found += [_clean_name(x) for x in split_names(block)]
    found += [_clean_name(m.group(1)) for m in _FINE.finditer(d)]
    for m in _NAMES_FIRST.finditer(d):
        found += [_clean_name(x) for part in _split_commas(m.group(1)) for x in re.split(r"\s+및\s+", part)]
    if not found:
        found = [_clean_name(m.group(1)) for m in re.finditer(r"[‘']([^‘’'\n]+)[’'‘]", d)]
    return found


def consignors_of(body: str) -> list[Mention]:
    """수탁사 처분 본문에 나온 위탁사와 그 제품."""
    out: list[Mention] = []
    for pattern in (_CONSIGNOR_TAG, _CONSIGNOR_FROM):
        for m in pattern.finditer(body or ""):
            name, _ = _clean_name(m.group(1))
            mention = Mention(text=name, firm=m.group(2).strip(), role=ROLE_CONSIGNOR)
            if _looks_like_product(name) and mention not in out:
                out.append(mention)
    return out


def quoted_names(body: str) -> list[dict[str, str]]:
    """처분 사유에 따옴표로 적힌 이름들. 위탁사가 함께 적혔으면 firm 도 낸다(240).

    기준서 제목처럼 제품이 아닌 것도 섞인다. 허가 제품 이름과 전체가 같은지는 받는 쪽(mfds_signal_stop_replace)이 본다.
    """
    firms = {m.text: m.firm for m in consignors_of(body)}
    out: dict[str, dict[str, str]] = {}
    for m in _QUOTED.finditer(body or ""):
        name, _ = _clean_name(m.group(1))
        if _looks_like_product(name) and "문서번호" not in name:
            out[name] = {"name": name, **({"firm": firms[name]} if name in firms else {})}
    return list(out.values())


def _text(raw: dict[str, Any], key: str) -> str:
    return str(raw.get(key) or "").strip()


def _same_product(a: str, b: str) -> bool:
    """처분명의 이름과 품목명이 같은 제품인가. 괄호(성분·수출명)를 뺀 이름 전체가 같을 때만."""
    ka = product_key(a)
    return bool(ka) and ka == product_key(b)


def _uncoded_in_disposition(disposition: str, item_names: list[str], code_count: int) -> list[tuple[str, str]]:
    """품목코드가 있는 처분에서, 처분명이 코드보다 많은 제품을 적었을 때 품목명에 없는 이름들."""
    named: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name, date in _named_in_disposition(disposition):
        key = product_full_key(name)
        if _looks_like_product(name) and key not in seen:
            seen.add(key)
            named.append((name, date))
    if len(named) <= code_count:
        return []
    return [(n, d) for n, d in named if not any(_same_product(n, x) for x in item_names)]


def extract(kind: str, raw: dict[str, Any]) -> SignalProducts:
    """원천 한 행 → 제품 언급과 처분 범위. kind 는 'recall-quality' 또는 'admin-action'."""
    codes = split_item_seqs(_text(raw, "ITEM_SEQ"))
    if kind == "recall-quality":
        firm, name = _text(raw, "ENTRPS"), _text(raw, "PRDUCT")
        mentions = [Mention(text=name, firm=firm, item_seq=c) for c in codes] or (
            [Mention(text=name, firm=firm)] if name else [])
        return SignalProducts([SCOPE_ITEMS], [], mentions)

    firm = _text(raw, "ENTP_NAME")
    disposition, body = _text(raw, "ADM_DISPS_NAME"), _text(raw, "EXPOSE_CONT")
    scopes = scopes_of(disposition, body)
    mentions: list[Mention] = []
    uncoded = 0
    if codes:
        names = split_names(_text(raw, "ITEM_NAME"))
        paired = names if len(names) == len(codes) else [""] * len(codes)
        if len(codes) == 1:
            paired = [_text(raw, "ITEM_NAME")]
        mentions = [Mention(text=n, firm=firm, item_seq=c) for c, n in zip(codes, paired)]
        extra = _uncoded_in_disposition(disposition, names, len(codes))
        mentions += [Mention(text=n, firm=firm, permit_date=d) for n, d in extra]
        uncoded = len(extra)
    elif SCOPE_ITEMS in scopes or SCOPE_OTHER in scopes:
        seen: set[str] = set()
        for name, date in _named_in_disposition(disposition):
            key = product_full_key(name)
            if _looks_like_product(name) and key not in seen:
                seen.add(key)
                mentions.append(Mention(text=name, firm=firm, permit_date=date))
    mentions += consignors_of(body)
    declared = 0 if codes else sum(int(n) for n in _MORE.findall(disposition))
    if SCOPE_OTHER in scopes and mentions:
        scopes = [SCOPE_ITEMS]
    return SignalProducts(scopes, forms_of(disposition), mentions, declared, uncoded_names=uncoded)


@dataclass(frozen=True)
class Permit:
    item_seq: str
    name: str
    firm: str
    permit_date: str = ""


class PermitIndex:
    """업체 이름 키 → 그 업체의 허가 제품."""

    def __init__(self, permits: Iterable[Permit]) -> None:
        self._by_firm: dict[str, list[Permit]] = {}
        self.codes: set[str] = set()
        self.firm_of_code: dict[str, str] = {}
        for p in permits:
            if p.item_seq in self.codes:
                continue
            self._by_firm.setdefault(firm_key(p.firm), []).append(p)
            self.codes.add(p.item_seq)
            self.firm_of_code[p.item_seq] = firm_key(p.firm)

    def find(self, mention: Mention) -> tuple[list[str], str]:
        pool = self._by_firm.get(firm_key(mention.firm), [])
        full, short = product_full_key(mention.text), product_key(mention.text)
        if not short:
            return [], BASIS_NONE
        hits = [p for p in pool if product_full_key(p.name) == full]
        if not hits:
            hits = [p for p in pool if product_key(p.name) == short]
        if len(hits) > 1 and mention.permit_date:
            dated = [p for p in hits if p.permit_date == mention.permit_date]
            hits = dated or hits
        codes = sorted({p.item_seq for p in hits})
        if not codes:
            return [], BASIS_NONE
        return codes, BASIS_NAME if len(codes) == 1 else BASIS_CHECK


def _code_basis(m: Mention, index: PermitIndex) -> str:
    """원천 코드의 근거. 허가 자료에서 그 코드가 다른 업체 것이면 사람이 확인한다."""
    holder = index.firm_of_code.get(m.item_seq)
    if holder is not None and m.firm and holder != firm_key(m.firm):
        return BASIS_CHECK
    return BASIS_CODE


def link(found: SignalProducts, index: PermitIndex) -> SignalProducts:
    """언급마다 품목코드를 붙인다. 코드가 원천에 있으면 이름을 보지 않는다."""
    links: list[Link] = []
    taken: set[str] = set()
    for m in found.mentions:
        if m.item_seq:
            pairs = [(m.item_seq, _code_basis(m, index))]
        else:
            codes, basis = index.find(m)
            pairs = [(c, basis) for c in codes] or [("", BASIS_NONE)]
        for code, basis in pairs:
            if code and code in taken:
                continue
            taken.add(code) if code else None
            links.append(Link(m, code, basis))
    return replace(found, links=links)
