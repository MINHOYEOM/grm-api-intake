"""원문에 적힌 제조소 주소에서 나라를 읽는다(순수 함수 · 네트워크·DB 0).

왜(2026-12-26): 경고서한은 본사 대표 앞으로 간다. 수신인 주소의 나라만 읽으면 독일 본사 앞으로 간
미국 공장 편지가 '독일'이 되거나, 다른 근거와 갈려 빈칸으로 남는다. 편지 첫 문단에는 실사한 제조소
주소가 따로 적혀 있으므로 그 주소를 먼저 읽는다. 483 도 목록의 State·Country 칸이 비면 서식의
업체 주소 칸을 읽는다.

주소에 나라·미국 주 이름이 적혀 있을 때만 값을 낸다. 업체 이름으로는 정하지 않는다.
"""

from __future__ import annotations

import re

US = "United States"
PUERTO_RICO = "푸에르토리코"   # normalize_country 가 아는 표기(country_region_map 과 같다)

_US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
_ZIP = r"\d{5}(?:\s*-\s*\d{4})?"
# 주 약어는 쉼표 뒤에 있을 때만 주로 본다. 'Georgia' 는 나라 이름이기도 해서 우편번호가 붙을 때만 받는다.
_STATE_ABBR_RE = re.compile(rf",\s*({'|'.join(_US_STATES)}|PR)\.?(?:,?\s+{_ZIP})?$")
_STATE_NAME_RE = re.compile(
    rf",\s*(?:(?:{'|'.join(n for n in _US_STATES.values() if n != 'Georgia')})(?:,?\s+{_ZIP})?|Georgia,?\s+{_ZIP})$")
# 이미 코드가 있는 나라의 다른 표기 → normalize_country 가 아는 표기.
_COUNTRY_SPELLINGS = {
    "puerto rico": PUERTO_RICO,
    "dominican republic": "Dominican Republic (the)",
    "hong kong": "Hong Kong SAR",
    "macau": "Macao", "macao sar": "Macao", "macau sar": "Macao",
    "macao sar china": "Macao", "macau sar china": "Macao",
    "u.s.": US, "u.s.a.": US, "us": US,
}
_TAIL_WORDS = 6
_POSTAL_TAIL_RE = re.compile(r"[\s,]+[0-9][0-9\- ]*$")


def country_at_end(text: str) -> str:
    """주소 끝 1~6 낱말이 나라 이름이면 그 표기(긴 쪽 먼저). 없으면 ''."""
    from grm_findings import normalize_country  # 지연 import — 수집기 기동 경로를 무겁게 하지 않는다

    words = text.replace(",", " ").split()
    for n in range(min(_TAIL_WORDS, len(words)), 0, -1):
        tail = " ".join(words[-n:])
        spelled = _COUNTRY_SPELLINGS.get(tail.lower(), tail)
        if normalize_country(spelled):
            if tail.lower() == "mexico" and n < len(words) and words[-n - 1].lower() == "new":
                return US   # New Mexico
            return spelled
    return ""


def _is_whole(segment: str, country: str) -> bool:
    seg = " ".join(segment.split())
    return bool(country) and _COUNTRY_SPELLINGS.get(seg.lower(), seg) == country


def address_country(address: str) -> str:
    """제조소 주소 한 줄 → 나라 표기. 나라 이름도 미국 주도 없으면 ''(도시 이름으로 짐작하지 않는다)."""
    addr = re.sub(r"\s+", " ", address or "").strip(" ,;")
    m = _STATE_ABBR_RE.search(addr)
    if m:
        return PUERTO_RICO if m.group(1) == "PR" else US
    if _STATE_NAME_RE.search(addr):
        return US
    # 마지막 쉼표 칸 **전체**가 나라 이름일 때만 받는다 — 'West Jordan'(유타주 도시)을 요르단으로 읽지 않는다.
    tail = _POSTAL_TAIL_RE.sub("", addr).rsplit(",", 1)
    if len(tail) < 2:
        return ""
    country = country_at_end(tail[1])
    return country if len(tail[1].split()) <= _TAIL_WORDS and _is_whole(tail[1], country) else ""


_MONTH = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December)")
# "inspected your drug manufacturing facility, X, FEI n, at <주소>, from June 4 to 9" 와 그 변형.
# 업체명·FEI 자리는 '. ' 를 품을 수 있어(Ltd. · Inc.) 길이로만 묶는다.
_FACILITY_RE = re.compile(
    r"(?:\binspected your|\binspection of your|\brecords\b.{0,420}?\bfor your|\bmanufactured at your)\s+"
    r"(?:[\w,/-]+ ){0,8}?(?:facility|facilities|laboratory|laboratories|firm|site)\b"
    r".{0,220}?(?:\blocated at|,\s*at|\)\s*at|\d\s+at)\s+"
    r"(?P<addr>[^\s].{4,240}?)"
    rf"(?:,?\s+(?:from|between|on)\s+{_MONTH}\b"
    r"|,\s+as well as\b|\.\s+(?=(?:This|These|During|Following|FDA|The|We|Your|On|In)\s))", re.S)
# 머리(수신인 칸) 뒤 이 길이 안에서만 찾는다 — 뒤쪽의 다른 제조소 언급(같은 회사의 예전 편지)을 읽지 않게.
_FACILITY_WINDOW = 2600
_ISSUING_RE = re.compile(r"\bIssuing Office:")


def wl_facility_address(text: str) -> str:
    """경고서한 전체 평탄화 글 → 첫 문단의 실사 제조소 주소. 못 찾으면 ''."""
    head = _ISSUING_RE.search(text or "")
    if not head:
        return ""
    window = re.sub(r"\s+", " ", text[head.end():head.end() + _FACILITY_WINDOW * 2])
    start = re.search(r"\bDear\b|\bWARNING LETTER\b", window)
    begin = start.start() if start else 0
    m = _FACILITY_RE.search(window[begin:begin + _FACILITY_WINDOW])
    return m.group("addr").strip(" ,") if m else ""


def _address_words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z]{5,}", text)}


# 편지는 미국 제조소 주소에서 주를 빼고 적을 때가 있다('…, Edison'). 나라 이름과 같은 미국 도시는 수신인이
# 미국이면 나라로 읽지 않는다.
_US_TOWN_NAMES = frozenset({"Lebanon", "Jordan", "Poland", "Norway"})
_COMMON_ADDRESS_WORDS = frozenset({
    "pharma", "pharmaceutical", "pharmaceuticals", "limited", "private", "company", "corporation",
    "medical", "health", "laboratories", "laboratory", "international", "national", "economic",
    "technology", "development", "state", "route", "first", "second", "special", "manufacturing",
    "street", "avenue", "drive", "floor", "suite", "building", "industrial", "estate", "district",
    "village", "phase", "sector", "highway", "north", "south", "center", "centre", "parkway", "boulevard",
})


def wl_site_country(facility_address: str, recipient_block: str, recipient_country: str) -> str:
    """제조소 나라. 제조소 주소가 있으면 그 주소의 나라가 먼저다.

    주소에 나라가 안 적혀 있으면, 수신인 주소가 **같은 곳**(고유 낱말이 겹침)일 때만 수신인 나라를 쓴다.
    다른 곳이면 '' — 본사 나라를 공장 나라로 적지 않는다. 제조소 주소가 없는 편지(웹사이트 판매·광고)는
    종전대로 수신인 나라다.
    """
    if not facility_address:
        return recipient_country
    country = address_country(facility_address)
    us_town = country in _US_TOWN_NAMES and recipient_country in (US, "USA")
    if country and not us_town:
        return country
    shared = (_address_words(facility_address) & _address_words(recipient_block)) - _COMMON_ADDRESS_WORDS
    return recipient_country if shared else ""


# ── FDA 483 서식의 업체 주소 칸 ─────────────────────────────────────────────────
_FORM_FIRM_RE = re.compile(r"\bFIRM\s*NAME\b", re.I)
_FORM_END_RE = re.compile(r"\bTHIS\s+DOCUMENT\s+LISTS?\b|\bOBSERVATION\s+1\b|\bDURING\s+AN\s+INSPECTION\b", re.I)
_FORM_US_LINE_RE = re.compile(
    rf"(?:^|\n)[^\n]*?[A-Za-z][A-Za-z .'-]+,\s*({'|'.join(_US_STATES)}|PR)\s+{_ZIP}\s*(?=\n|$)")


def form_483_country(text: str) -> str:
    """483 본문 → 첫 서식의 업체 주소 칸(FIRM NAME 뒤 ~ 안내문 앞)에 적힌 나라. 없으면 ''.

    FDA 지방청 주소는 FIRM NAME 앞에 있어 읽지 않는다. 한 줄이 'City, WA 98043' 이면 미국,
    줄 끝이 쉼표 뒤 나라 이름('Ahmedabad, Gujarat, 382210, India')이면 그 나라다.
    두 나라가 나오면 ''.
    """
    m = _FORM_FIRM_RE.search(text or "")
    if not m:
        return ""
    rest = text[m.end():m.end() + 900]
    end = _FORM_END_RE.search(rest)
    if not end:
        return ""
    block = rest[:end.start()]
    # 해외 실사 서식에는 FDA 본부 주소(Silver Spring, MD 20993)가 적힌다 — 칸 순서가 섞여도 업체 주소로 읽지 않는다.
    found = {PUERTO_RICO if s.group(1) == "PR" else US
             for s in _FORM_US_LINE_RE.finditer(block) if "silver spring" not in s.group(0).lower()}
    for line in block.splitlines():
        if "," in line:
            country = country_at_end(line.rsplit(",", 1)[1])
            if country:
                found.add(country)
    return found.pop() if len(found) == 1 else ""
