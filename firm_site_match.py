#!/usr/bin/env python3
"""기관을 넘어 같은 공장 찾기 — 다른 기관 기록 한 건과 FDA 공장(FEI)을 견주는 규칙(순수 함수, 네트워크 0).

원칙: 틀리게 잇느니 비워 둔다.
  확정(confirmed)
    name_address : 이름 키 + 나라가 같고, 번지·길·우편번호까지 주소가 맞는 FEI 가 하나
    name_zip     : 미국 공장 — 이름 키 + 우편번호가 같은 FEI 가 하나
    name_city    : 이름 키 + 도시가 같고, 그 도시에 그 이름의 FDA 공장이 하나뿐(주소를 견줄 FDA 원문이 없을 때만).
                   인도·중국처럼 도시 칸에 넓은 구역을 적는 나라에서는 후보로만 둔다.
  후보(candidate) : 이름은 같은데 공장을 하나로 못 좁히거나, 호수(Unit)·도시·주소 근거가 모자란 것. 화면에 쓰지 않는다.
  탈락(rejected)  : 이름은 같지만 주소·호수·도시가 다른 공장.
이름이 비슷하기만 한 것은 후보로도 올리지 않는다. 본사와 공장, 같은 회사의 다른 공장은 주소로 가른다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

LEGAL = frozenset(
    "inc llc ltd co corp corporation company limited lp llp pvt private gmbh sa srl spa ag bv nv kg sas sarl ab as oy "
    "aps a s doo sro sl slu sau plc pty pte bhd sdn cokg kgaa se incorporated the and of dba lda unipessoal nvsa mbh "
    "ltda cv de rl k g b v p l n r o c ulc eood ad jsc".split())
SYNONYM = {
    "pharmaceuticals": "pharma", "pharmaceutical": "pharma", "pharm": "pharma", "pharmaceutics": "pharma",
    "laboratories": "lab", "laboratory": "lab", "laboratoires": "lab", "laboratoire": "lab", "labs": "lab",
    "chemicals": "chem", "chemical": "chem", "industries": "industry", "lifesciences": "lifescience",
    "sciences": "science", "technologies": "tech", "technology": "tech", "biotechnology": "biotech",
    "manufacturing": "mfg", "international": "intl",
}
# 주소에서 장소를 가리키지 못하는 낱말(길·동네 종류, 넓은 구역, 나라·주 이름).
GENERIC = frozenset(
    "road rd street st avenue ave no nos plot plots survey sy unit units village vill post taluka tal tehsil dist "
    "district mandal state province city town county area zone industrial industry industries industrielle estate park "
    "development economic technological technical technology hi tech high new east west north south central building "
    "block sector phase floor room ltd co company limited pharmaceutical pharma pharmaceuticals the of and near via "
    "strasse str rue route de la du des del di da den cedex bldg lane way drive dr blvd boulevard highway center "
    "centre zip code gidc midc sipcot sidco hsiidc riico kiadb sez idc idaa ida apiic apsez special first second "
    "third iii viii xii plant site factory taluk mandi "
    "drug drugs manufacturer manufacturing finished product products sterile biological active ingredient ingredients "
    "api otc intermediate contract testing repacker outsourcing facility human producer "
    "china india germany japan italy usa france spain kingdom united ireland canada belgium sweden taiwan "
    "andhra pradesh telangana maharashtra gujarat tamil nadu karnataka himachal madhya punjab goa haryana kerala "
    "zhejiang jiangsu shandong hebei henan hubei hunan sichuan guangdong fujian jiangxi anhui shanxi shaanxi "
    "ontario quebec puerto rico switzerland australia austria mexico turkey thailand vietnam brazil israel denmark "
    "netherlands poland portugal greece finland norway romania korea republic".split())
ROMAN = {r: str(i) for i, r in enumerate(
    "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(), 1)}
_UNIT = re.compile(
    r"\b(?:unit|plant|site|factory|facility|division|fto|cto|works)\s*[-:#.,]*\s*(?:no\.?\s*)?\(?\s*"
    r"([0-9]{1,3}|[ivx]{1,5}|[a-h])\b(?!\s*(?:st|nd|rd|th)\b)")
_PLANT_TAIL = re.compile(
    r"(\b(?:inc|ltd|limited|corporation|co|gmbh|llc|s\.?p\.?a|s\.?a)\b\.?)[\s,]+"
    r"(?:[a-z0-9-]+\s+){0,4}(?:plant|factory|site|works|cent(?:er|re)|branch)(?:\s+[a-z0-9]+)?\s*$")
# 도시 칸에 시·군보다 넓은 구역을 적는 나라 — 도시만으로는 공장을 가르지 못한다.
WIDE_CITY = frozenset({"IN", "CN"})


def fold(text: str | None) -> str:
    s = (text or "").replace("ß", "ss").replace("β", "ss").replace("ø", "o").replace("Ø", "O").replace("æ", "ae")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()
    return s.replace("&amp;", "&").replace("&#039;", "'").replace("’", "'")


def units(name: str | None) -> frozenset[str]:
    """이름에 적힌 공장 호수. 'Unit-II'·'Unit 2' 를 같은 값으로."""
    out = set()
    for m in _UNIT.finditer(fold(name)):
        v = m.group(1)
        out.add(ROMAN.get(v, v.lstrip("0") or "0"))
    return frozenset(out)


def name_key(name: str | None) -> str:
    """이름 키. 띄어쓰기('Bio-Tech'·'Biotech')와 움라우트 표기('Münster'·'Muenster')만 다른 이름은 같은 키가 된다."""
    s = re.split(r"\bd[./]?b[./]?a\b", fold(name))[0]
    s = re.sub(r"\([^)]*\)", " ", s)
    m = _PLANT_TAIL.search(s)          # 'Astellas Pharma Inc. Takaoka Plant' → 회사 이름만
    if m:
        s = s[:m.end(1)]
    s = _UNIT.sub(" ", s)
    s = re.sub(r"[^a-z0-9]+", " ", re.sub(r"[.']", "", s))
    key = "".join(SYNONYM.get(w, w) for w in s.split() if w not in LEGAL)
    return re.sub(r"(?<=[aou])e", "", key)


def tokens(text: str | None) -> list[str]:
    # '500 055'·'312-500' 처럼 갈라진 우편번호를 붙인다. 번지 범위('121-128')도 붙지만 양쪽이 같은 규칙이라 해가 없다.
    return re.findall(r"[a-z]+|[0-9]+", re.sub(r"(?<=\d{3})[ -](?=\d{3}\b)", "", fold(text)))


@dataclass
class Site:
    """FDA 공장 하나."""
    fei: str
    country: str
    names: set[str] = field(default_factory=set)
    cities: set[str] = field(default_factory=set)
    addresses: list[str] = field(default_factory=list)   # 483·경고서한에 적힌 공장 주소
    zips: set[str] = field(default_factory=set)          # 미국 공장만(FDA 실사 자료)


@dataclass(frozen=True)
class Decision:
    status: str                 # confirmed | candidate | rejected | none
    fei: str | None = None
    basis: str = ""
    reason: str = ""
    evidence: str = ""


_FORM_WORDS = re.compile(
    r"street\s+a\w+|cit[yv][,.]?\s+stat\w*[,.]?.{0,12}?zip\s*co\w*[,.;]?(?:\s*count\w*)?|"
    r"type\s+(?:of\s+)?estab\S+(?:\s+ins\S+)?", re.I)


def fda483_address(body: str | None) -> str:
    """483 첫 쪽 양식에서 공장 이름 칸 뒤 ~ 고정 안내문 앞(번지·도시). 양식 글자는 지운다. 사람 이름 칸은 앞쪽이라 들어오지 않는다."""
    t = re.sub(r"\s+", " ", body or "")
    i, j = re.search(r"F[IL]?RM NAME", t), re.search(r"TH[I1L]S DOCUMENT", t, re.I)
    if not i or not j or j.start() <= i.end() or j.start() - i.end() > 600:
        return ""
    return re.sub(r"\s+", " ", _FORM_WORDS.sub(" ", t[i.end():j.start()])).strip()


def letter_addresses(body: str | None) -> list[str]:
    """경고서한의 'FEI 1234567890, at <주소>, from/on …' 에 적힌 공장 주소."""
    t = re.sub(r"\s+", " ", body or "")
    return [m.group(1) for m in re.finditer(
        r"FEI[^A-Za-z]{0,6}(?:number )?\d{7,10}\)?,? (?:located )?(?:at|in) (.{10,220}?)(?:,? (?:from|on|between|and)\b|$)", t)]


def compare_address(a: str, b: str, name: str = "", city: str = "") -> tuple[str, str]:
    """두 주소가 같은 곳인가 → (same | near | differ | unknown, 근거). near 는 동네만 같은 것."""
    ta, tb = list(dict.fromkeys(tokens(a))), set(tokens(b))
    skip = set(tokens(name)) | GENERIC
    words = [w for w in ta if w.isalpha() and len(w) > 2 and w not in skip]
    nums = [n for n in ta if n.isdigit()]
    wb = [w for w in tb if w.isalpha() and len(w) > 2 and w not in skip]
    if not words and not nums or len(tb) < 4 or not wb and not any(n.isdigit() for n in tb):
        return "unknown", ""
    post = [n for n in nums if len(n) >= 5 and n in tb]
    street = [n for n in nums if len(n) < 5 and n in tb]
    hit = [w for w in words if w in tb]
    ev = " ".join(post + street + hit)
    cover = len(hit) / max(len(words), 1)
    road = [w for w in hit if w not in tokens(city)]         # 도시 이름 말고도 맞는 낱말(길·동네)
    short = len(road) / max(len([w for w in wb if w not in tokens(city)]), 1)
    if street and road and short >= 0.5:
        return "same", ev
    if city and any(len(n) >= 3 for n in street) and not [w for w in wb if w not in tokens(city)]:
        return "same", ev                                     # FDA 원문에 번지와 도시만 있을 때(일본 번지 등)
    if (street and (post or len(hit) >= 2 and cover >= 0.5)) or (post and len(hit) >= 2 and cover >= 0.5):
        return "same", ev
    if len(hit) >= 3 and cover >= 0.75:
        return "same", ev
    if post or hit:
        return "near", ev
    return "differ", ev


# 같은 도시의 두 이름(개명·철자). FDA 는 새 이름, 식약처는 옛 이름을 적는 일이 많다.
CITY_ALIAS = {"bangalore": "bengaluru", "carrigtohill": "carrigtwohill", "gqeberha": "portelizabeth"}


def city_hit(address: str, cities: Iterable[str]) -> str:
    address = " ".join(CITY_ALIAS.get(w, w) for w in re.split(r"[\s,]+", fold(address)))
    t = tokens(address)
    have, joined = set(t), "".join(t)
    for city in cities:
        for part in [city, *re.split(r"[,/(]", city)]:
            p = [w for w in tokens(part) if len(w) > 2 and w not in GENERIC]
            if p and all(w in have for w in p):
                return part.strip()
            j = "".join(tokens(part))
            if len(j) >= 6 and j in joined:
                return part.strip()
    return ""


def match(name: str, address: str, country: str, sites: Iterable[Site], city_only_ok: bool = True) -> Decision:
    """기록 한 건을 이름 키·나라가 같은 FDA 공장들과 견준다. sites 는 이름 키·나라로 이미 거른 것.
    city_only_ok=False 는 수입경보용 — 경보 주소는 판매 사무소인 일이 있어 도시만으로 확정하지 않는다."""
    sites = list(sites)
    if not sites:
        return Decision("none")
    mine = units(name) or units(address)
    rows = []
    for s in sites:
        theirs = frozenset().union(*(units(n) for n in s.names)) if s.names else frozenset()
        unit = "same" if mine & theirs else "differ" if mine and theirs else "one" if mine or theirs else ""
        levels = [compare_address(address, a, " ".join([name, *s.names]), " ".join(s.cities)) for a in s.addresses]
        levels = [x for x in levels if x[0] != "unknown"]
        rank = {"same": 0, "near": 1, "differ": 2}
        addr, ev = min(levels, key=lambda x: rank[x[0]]) if levels else ("unknown", "")
        z = next((z for z in s.zips if z and z in tokens(address)), "")
        rows.append((s, unit, addr, ev, city_hit(address, s.cities), z))

    same = [r for r in rows if r[2] == "same" and r[1] != "differ"]
    if len(same) > 1:   # 같은 단지의 여러 공장 — 호수가 맞는 것 하나만 살린다
        by_unit = [r for r in same if r[1] == "same"]
        if len(by_unit) != 1:
            return Decision("candidate", reason="several_same_address",
                            evidence=",".join(sorted(r[0].fei for r in same)))
        same = by_unit
    if same:
        s, _, _, ev, _, _ = same[0]
        return Decision("confirmed", s.fei, "name_address", evidence=ev)

    zips = [r for r in rows if r[5] and r[1] != "differ"]
    if len(zips) == 1:
        return Decision("confirmed", zips[0][0].fei, "name_zip", evidence=zips[0][5])
    if len(zips) > 1:
        return Decision("candidate", reason="several_same_zip", evidence=",".join(sorted(r[0].fei for r in zips)))
    if country in ("US", "PR"):
        return Decision("rejected", reason="zip_differs")

    city = [r for r in rows if r[4]]
    if not city:
        if len(sites) == 1 and rows[0][2] in ("near", "unknown"):
            return Decision("candidate", sites[0].fei, reason="city_not_confirmed")
        return Decision("rejected", reason="city_differs")
    city = [r for r in city if r[1] != "differ"]
    if not city:
        return Decision("rejected", reason="unit_differs")
    if len(city) > 1:
        return Decision("candidate", reason="several_same_city", evidence=",".join(sorted(r[0].fei for r in city)))
    s, unit, addr, ev, c, _ = city[0]
    if addr == "differ":
        return Decision("rejected", reason="address_differs")
    if addr == "near" and country not in WIDE_CITY and any(len(t) >= 5 and t.isdigit() for t in ev.split()):
        return Decision("confirmed", s.fei, "name_city", evidence=ev)      # FDA 원문에 번지는 없고 우편번호·도시가 같다
    if addr == "near":
        return Decision("candidate", s.fei, reason="address_not_confirmed", evidence=ev)
    if unit == "one":
        return Decision("candidate", s.fei, reason="unit_one_side", evidence=c)
    if country in WIDE_CITY:
        return Decision("candidate", s.fei, reason="wide_city", evidence=c)
    if not city_only_ok:
        return Decision("candidate", s.fei, reason="city_only", evidence=c)
    return Decision("confirmed", s.fei, "name_city", evidence=c)
