#!/usr/bin/env python3
"""새 규제 글을 허가 자료의 품목에 저절로 잇는 규칙(순수 함수, 읽기·쓰기 없음).

글 하나를 넣으면 셋 중 하나가 나온다.
  auto  회원에게 저절로 나간다. 아래 조건을 모두 지킨 것만
  hold  내보내지 않고 이슈에 모은다. 까닭(why)을 적는다
  skip  원료·첨가제·품목과 관계없는 글(다른 분야·행사·정기 현황 목록)

auto 의 조건
  가) 공식 원문 주소(OFFICIAL)
  나) 원문에 적힌 것이 허가 자료와 정확히 같다 — 품목기준코드, 제품명+업체명, 성분 이름 전체 가운데 하나.
      포함 검색은 하지 않는다. 염이 다르면 다른 이름이다(잇지 않은 이름은 unlinked 로 남긴다)
  다) 제목·공고일·기한·요약은 원문 글자 그대로. 해석이나 '조치 필요' 같은 말은 만들지 않는다

검산 — 뽑은 수를 원문이 적은 수와 맞춘다. 다르면 auto 가 아니라 hold 다.
  품목코드 목록  "232 품목" 같은 본문의 수
  제품명 표      연번이 1부터 빠짐없이 이어지는지 + 본문의 수
  성분 고시      "연번 172, 203를 … 하고, 연번 1681부터 1975까지" 처럼 바뀌거나 신설된 줄, 안내 공고는 연번·이름·제형 칸
"""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable
from urllib.parse import unquote

import grm_ingredient_match as gim
import mfds_reeval
import product_change_candidates as pcc
from law_links import public_law_links
from product_change_candidates import _COSMETIC_ACT, DRUG, OTHER_FIELD

OFFICIAL = re.compile(r"^https://(?:www\.)?(?:mfds\.go\.kr|nifds\.go\.kr|law\.go\.kr|federalregister\.gov|fda\.gov"
                      r"|ema\.europa\.eu|ich\.org|database\.ich\.org)/")
CODE = re.compile(r"(?<!\d)(?:19|20)\d{7}(?!\d)")

# 정기로 나오는 현황 목록·모집·행정 글. 새 조치가 아니다.
ROUTINE = re.compile(r"인정품목|기능성 원료|지정\s?현황|임시마약류|모집|공모|채용|민간자격|신약 지정 목록|숙련도|수수료|직제|반입차단"
                     r"|국가출하승인|희귀의약품 지정 공고|검토서|업무\s?절차|업무편람|질의\s?응답|사례집|매뉴얼|안내서")
NOTICE_LIST = re.compile(r"재평가|소량포장")
REFERENCE_DRUG = re.compile(r"대조약 선정")
DUR_RULE = re.compile(r"병용금기 성분 등의 지정")
DUR_INFO = re.compile(r"적정사용을 위한 주의|안전사용을 위한 정보")
GENERIC_GUIDE = re.compile(r"동등성 가이드라인\s*[-–]\s*(.+)$")
EMA_PSBG = re.compile(r"product-specific bioequivalence guidance", re.I)

# 특정 신청·허가 하나를 다루는 알림, 회의·의견 모음. 성분 이름이 있어도 다른 회사 제품에 미치지 않는다.
FR_ONE_PRODUCT = re.compile(
    r"\bdetermination\b|withdraw(?:al|n)\b.{0,40}\b(?:approval|sale)|proposal to withdraw|\bvoucher\b|advisory committee"
    r"|\bworkshop\b|\bpublic meeting\b|\bhearing\b|\bscheduling\b|\bdebarment\b|\bpatent\b|regulatory review period"
    r"|information collection|\bfee rates?\b|\bfiling of\b|\bemergency use\b|\blicens", re.I)
# 성분·제품을 짚는 조치인데 규칙이 이름을 꺼내 잇지 못하는 글. 버리지 않고 확인할 글로 남긴다(12개월 제목을 모두 읽어 찾은 것).
NAMED = re.compile(r"오[·ㆍ‧]?\s?남용\s?우려\s?의약품|오남용 방지를 위한 조치기준|국가필수의약품 지정"
                   r"|(?<!not )(?<!not been )withdrawn from sale for reasons of safety|drug efficacy study implementation"
                   r"|\breview of [\w\s-]+-containing medicin", re.I)
FR_GENERAL = re.compile(r"guidance for industry|over-the-counter monograph|\bOTC monograph\b|compliance polic", re.I)


def public_url(url: str) -> str:
    """공개해도 되는 주소. 국가법령정보센터 API 주소에는 우리 이용자 값이 붙어 있어 공개 화면으로 바꾼다. 못 바꾸면 빈 값."""
    url = public_law_links(url or "")
    return "" if re.search(r"/DRF/|[?&;]OC=", unquote(url), re.I) else url


@dataclass
class Doc:
    id: str                     # ntc0004-16397 · data0008-15216 · 2026-15920
    source: str
    kind: str
    date: str                   # YYYY-MM-DD
    title: str
    url: str
    text: str = ""              # 게시판 글 + 붙임(줄바꿈 살림)
    page: str = ""              # 게시판 글만
    abstract: str = ""
    cfr: tuple[tuple[int, int], ...] = ()
    effective: str = ""         # 연방관보가 준 시행일 칸
    complete: bool = True       # 붙임을 다 읽었나
    dates: str = ""             # 연방관보 DATES 칸
    basis: dict[str, str] = field(default_factory=dict)   # 예고가 고치는 현행 규정 {title, date, url}. 염 포함 문장을 원문에서 확인한 것만

    def __post_init__(self) -> None:     # 이슈·회원 화면으로 나가는 주소는 모두 여기를 지난다
        self.url = public_url(self.url)


@dataclass
class Target:
    seq: str
    via: tuple[str, ...] = ()       # 이어진 성분 이름(허가 자료에 적힌 그대로)
    role: str = ""                  # main | excipient
    no: int = 0
    grp: str = ""


@dataclass
class Result:
    verdict: str
    rule: str = ""
    why: str = ""
    kind_code: str = "ingredient"
    label: tuple[str, str] = ("", "")
    targets: list[Target] = field(default_factory=list)
    stages: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    checks: dict[str, Any] = field(default_factory=dict)
    unlinked: list[str] = field(default_factory=list)


# ── 허가 자료 ────────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Item:
    seq: str
    name: str
    entp_key: str
    active: bool
    main: tuple[str, ...] = ()
    other: tuple[str, ...] = ()


_FORM_NAMES = {"캡슐제", "정제", "주사제", "캡슐", "크림", "연고", "시럽", "과립", "산제", "액제"}


class Permits:
    """허가 품목과 성분 이름. codes={성분코드: 이름}, english=[(성분코드, 품목 수, 영문 이름)] (주성분이 하나인 품목에서)."""

    def __init__(self, items: Iterable[Item], codes: dict[str, str], english: Iterable[tuple[str, int, str]] = ()):
        self.items = {i.seq: i for i in items}
        self.codes = codes
        self.by_name: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.by_main: dict[str, set[str]] = defaultdict(set)
        self.by_other: dict[str, set[str]] = defaultdict(set)
        for i in self.items.values():
            self.by_name[(mfds_reeval.name_key(i.name), i.entp_key)].append(i.seq)
            if i.active:
                for c in i.main:
                    self.by_main[c].add(i.seq)
                for c in i.other:
                    self.by_other[c].add(i.seq)
        self.ko: dict[str, set[str]] = defaultdict(set)
        for c, n in codes.items():
            k = gim.name_key(n)
            if len(k) >= 2 and k not in _FORM_NAMES:
                self.ko[k].add(c)
        # 업체가 적은 영문 이름이라 잘못 적은 것이 있다. 두 품목 이상이 쓰거나, 그 이름에 코드가 하나뿐일 때만 믿는다.
        en: dict[str, dict[str, int]] = defaultdict(dict)
        for c, n, name in english:
            e = en_key(name)
            en[e][c] = en[e].get(c, 0) + int(n)
        self.en: dict[str, set[str]] = {}
        for e, cs in en.items():
            top = max(cs.values())
            keep = {c for c, n in cs.items() if len(cs) == 1 or n >= 2 or top == 1}
            bases = {gim.base_key(codes.get(c, c)) for c in keep}
            if len(e) >= 4 and (len(bases) == 1 or top >= 2):
                self.en[e] = {c for name in keep for c in self.ko.get(gim.name_key(codes.get(name, "")), {name}) | {name}}
        for ko, e in COLOURS:
            self.en[en_key(e)] = set(self.colour(ko))

    def colour(self, ko: str) -> set[str]:
        """'적색3호' — 허가 자료에는 '적색3호', '식용색소적색3호' 처럼 앞말이 붙은 이름이 함께 있다. 레이크는 다른 이름이다."""
        k = re.compile(r"^(?:식용색소|식용|타르색소|식약청인정타르색소)?\(?" + re.escape(ko) + r"\)?(?:\(.*\))?$")
        return {c for c, n in self.codes.items() if k.match(re.sub(r"\s", "", n))}

    def lookup(self, name: str) -> set[str]:
        """이름 전체가 같은 성분코드. 없으면 빈 묶음."""
        name = re.sub(r"\s+", " ", name).strip()
        return set(self.ko.get(gim.name_key(name), ())) or set(self.en.get(en_key(name), ()))


    def lookup_salts(self, name: str) -> set[str]:
        """이름이 같은 성분과 그 염·수화물. 염을 뗀 뿌리가 글자 그대로 같은 것만이다(앞글자만 같은 이름은 다른 성분).
        영문 이름은 '뿌리 + 염 낱말'뿐인 허가 이름을 찾고, 그 한글 이름들의 뿌리가 하나일 때만 믿는다."""
        name = re.sub(r"\s+", " ", name).strip()
        if not hasattr(self, "_bases"):
            self._bases: dict[str, set[str]] = defaultdict(set)
            for c, n in self.codes.items():
                self._bases[gim.base_key(n)].add(c)
            self._en_bases: dict[str, set[str]] = defaultdict(set)
            for e, cs in self.en.items():
                self._en_bases[_en_base(e)] |= cs
        exact = self.lookup(name)
        found = exact or self._en_bases.get(en_key(name), set())
        roots = {gim.base_key(self.codes[c]) for c in found if c in self.codes}
        if len(roots) != 1:
            return exact
        root = roots.pop()
        # 에스테르는 염이 아니다(Roxatidine 과 록사티딘아세테이트염산염). 글에 그 이름이 그대로 있을 때만 잇는다.
        if not exact and re.search(r"[에테네]이트$", root):
            return exact
        # 이름이 이미 염이면(예: 클로르프로마진염산염) 다른 염으로 넓히지 않는다. 글이 그 염을 짚었다.
        if exact and (gim.name_key(name) != root if re.search("[가-힣]", name) else _en_base(name) != name):
            return exact
        return exact | self._bases[root]


COLOURS = (("적색3호", "FD&C Red No. 3"), ("적색40호", "FD&C Red No. 40"), ("황색4호", "FD&C Yellow No. 5"),
           ("황색5호", "FD&C Yellow No. 6"), ("청색1호", "FD&C Blue No. 1"), ("청색2호", "FD&C Blue No. 2"),
           ("녹색3호", "FD&C Green No. 3"))


def en_key(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip().lower()


_EN_SALT = re.compile(
    r"(?: (?:mono|di|tri|hemi|sesqui)?(?:hydrochloride|hydrobromide|hydrogen|sulfate|sulphate|phosphate|nitrate|citrate|tartrate|maleate"
    r"|fumarate|succinate|mesylate|mesilate|besylate|besilate|tosylate|camsylate|edisylate|esylate|acetate|lactate|gluconate|malate|oxalate"
    r"|pamoate|isethionate|ethanolate|benzoate|bromide|chloride|iodide|sodium|potassium|calcium|magnesium|hydrate|anhydrous|micronized|bitartrate|hemihydrate))+$", re.I)


def _en_base(name: str) -> str:
    return _EN_SALT.sub("", name)


# ── 제형 ────────────────────────────────────────────────────────────────────────────────────────────────
_SPECIAL_TAB = re.compile(r"서방|붕해|설하|구강용|박칼|질정|발포|츄|저작|현탁|용해|삽입|이알|씨알|에스알|엑스알|엑스엘|지속"
                          r"|오디|(?<![A-Za-z])(?:SR|CR|ER|XR|XL|OD|ODT|MR|PR|LA)(?![A-Za-z])", re.I)
_PROLONGED = re.compile(r"서방|지속|이알|씨알|에스알|엑스알|엑스엘|(?<![A-Za-z])(?:SR|CR|ER|XR|XL|PR|LA)(?![A-Za-z])", re.I)


def forms_of(item_name: str) -> set[str]:
    """제품명에서 읽을 수 있는 제형. 읽히지 않으면 빈 묶음 — 그때는 제형이 걸린 글에 잇지 않는다."""
    n = re.sub(r"\s", "", re.split(r"[(\[（［]", re.sub(r"\([A-Za-z]{1,5}\)(?=\S)", "", item_name))[0]).replace("캅셀", "캡슐")
    out = set()
    if "필름" not in n.replace("필름코팅", "") and re.search(r"정(?:[\d.]|/|$|[가-힣]?밀리|마이크로|플러스)", n) and not re.search(r"(?:점안|주사)", n):
        out.add("장용정" if "장용" in n else "서방정" if _PROLONGED.search(n) else "구강붕해정" if re.search("붕해|오디|OD", n)
                else "설하정" if "설하" in n else "박칼정" if re.search("박칼|구강정", n) else "질정" if re.search("질정|삽입", n) else "저작정" if re.search("츄|저작", n) else "정제" if not _SPECIAL_TAB.search(n) else "특수정")
    if "캡슐" in n and "흡입" not in n:
        out.add("서방캡슐" if _PROLONGED.search(n) else "캡슐제")
    if re.search(r"점안", n):
        out.add("점안제")
    elif re.search(r"주(?:사|[\d.]|$|\d|프리|펜|바이알|밀리)|프리필드|퓨전주", n):
        out.add("주사제")
    if re.search(r"(?<!외용)산(?:[\d.]+.*)?$", n) and not out:
        out.add("경구산제")
    for word, form in (("필름", "구강필름"), ("흡입", "흡입제"), ("이식", "이식제"), ("시럽", "경구용 액제"), ("내용액", "경구용 액제"), ("내복액", "경구용 액제"),
                       ("세립", "경구산제"), ("과립", "경구산제"),
                       ("패취", "경피흡수제"), ("패치", "경피흡수제"), ("크림", "크림제"), ("연고", "연고제"),
                       ("점비", "점비제"), ("나잘", "점비제"), ("질", "질제") if re.search("질(?:정|좌제|크림)", n) else ("\0", "")):
        if word in n:
            out.add(form)
    return out


# 원문의 제형 말 → forms_of 의 이름. 여기 없는 말이면 그 줄은 잇지 않는다.
_FORM_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"서방성?\s?캡슐제?|prolonged-release capsules?", ("서방캡슐",)),
    (r"서방정|서방성\s?정제|prolonged-release tablets?", ("서방정",)),
    (r"구강붕해정|orodispersible tablets?", ("구강붕해정",)),
    (r"설하정제?", ("설하정",)),
    (r"흡입(?:제|분말제|에어로솔제|액제)|inhalation", ("흡입제",)),
    (r"이식제|implant", ("이식제",)),
    (r"(?:현탁)?점안(?:제|액)|eye drops?", ("점안제",)),
    (r"서방주사제|주사제|solution for injection|injection", ("주사제",)),
    (r"경구용 ?액제|시럽제|내용액제|oral solution", ("경구용 액제",)),
    (r"경피흡수제|패취제|패치제", ("경피흡수제",)),
    (r"점비(?:제|액제)", ("점비제",)),
    (r"크림제", ("크림제",)), (r"박칼정|구강용정제", ("박칼정",)), (r"구강(?:용해|붕해|용)?필름제?", ("구강필름",)), (r"연고제", ("연고제",)),
    (r"저작정제?|chewable tablets?", ("저작정",)), (r"(?<![가-힣])산제", ("경구산제",)),
    (r"(?:경질|연질|장용성?)?\s?캡슐제?|capsules?", ("캡슐제", "서방캡슐")),
    (r"정제|tablets?", ("정제", "장용정")),
)


def wanted_forms(text: str) -> tuple[set[str], str]:
    """원문 제형 칸 → (맞는 제형들, 모르는 말). 긴 말부터 지우며 읽는다."""
    rest, out = text, set()
    for rx, names in _FORM_WORDS:
        rest, n = re.subn(rx, " ", rest, flags=re.I)
        if n:
            out.update(names)
    return out, re.sub(r"[\s,·/()0-9.%-]|전제형|단일제|mg|and|for|in|of", "", rest, flags=re.I)


ORAL = {"정제", "서방정", "장용정", "구강붕해정", "저작정", "특수정", "캡슐제", "서방캡슐", "경구용 액제", "경구산제"}


# ── 표 읽기 ─────────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Table:
    heading: str
    head: list[str]
    rows: list[list[str]]     # 연번을 뺀 칸들
    first: int
    last: int
    gaps: bool
    tabbed: bool = False


def tables(text: str) -> list[Table]:
    """'연번'으로 시작하는 표. 엑셀은 탭으로, 한글·PDF 는 칸마다 한 줄로 온다."""
    lines = [x.rstrip() for x in text.split("\n") if x.strip()]
    out: list[Table] = []
    i, n = 0, len(lines)
    while i < n:
        cells = [c.strip() for c in lines[i].split("\t")]
        if cells[0].replace(" ", "") not in ("연번", "번호", "No.", "NO"):
            i += 1
            continue
        heading = next((lines[j].strip() for j in range(i - 1, max(-1, i - 3), -1) if "\t" not in lines[j]), "")
        if len(cells) >= 3:                                  # 탭 표. 칸 안에서 줄이 바뀌면 다음 줄로 넘어온다
            grid, nums, j, more = [cells], [], i + 1, []
            while j < n:
                c = [x.replace("_x000D_", "").strip() for x in lines[j].split("\t")]
                if c[0].replace(" ", "") == "연번" or lines[j].startswith("[첨부]"):
                    break
                if re.fullmatch(r"\d{1,6}", c[0]) and (len(c) >= 2 and int(c[0]) == (nums[-1] + 1 if nums else 1)
                                                       or len(c) >= 3 and len(grid[-1]) >= len(grid[0]) - 1):
                    if more and nums:                    # 다 찬 줄의 마지막 칸(비고) 안에서 바뀐 줄
                        grid[-1][-1] = " ".join([grid[-1][-1], *more])
                    more = []
                    nums.append(int(c[0]))
                    grid.append(c)
                elif len(grid[-1]) < len(grid[0]) or len(grid) == 1:
                    grid[-1][-1] = grid[-1][-1] + c[0]
                    grid[-1] += c[1:]
                elif len(c) == 1:
                    more.append(c[0])
                j += 1
            if nums:
                out.append(Table(heading, grid[0][1:], [g[1:] for g in grid[1:]], nums[0], nums[-1],
                                 nums != list(range(nums[0], nums[0] + len(nums))), True))
            i = max(j, i + 1)
            continue
        j, head = i + 1, []                                  # 줄 표: 첫 번호가 나올 때까지가 머리
        while j < n and len(head) < 9 and not re.fullmatch(r"\d{1,5}", lines[j].strip()):
            head.append(lines[j].strip())
            j += 1
        if j >= n or not head or len(head) >= 9:
            i += 1
            continue
        num = first = int(lines[j])
        rows, cur, j = [], [], j + 1
        while j < n:
            s = lines[j].strip()
            if s == str(num + 1) and cur:
                rows.append(cur)
                num, cur = num + 1, []
            elif s.replace(" ", "") == "연번" or re.match(r"\[첨부\]|※|○|□|<|󰊱|󰊲|󰊳|\[[^\]]{1,30}\]$", s) or len(cur) > 12:
                break
            else:
                cur.append(s)
            j += 1
        # 마지막 줄: 표가 끝난 뒤 글이 붙지 않게 머리 칸 수까지만
        rows.append(cur[:len(head)])
        out.append(Table(heading, head, rows, first, num, False))
        i = max(j, i + 1)
    return out


def declared(text: str) -> set[int]:
    """원문이 적은 품목 수: '232 품목', '18,600개 품목', '1개사2품목', '(1,650개)'."""
    return {int(m.group(1).replace(",", "")) for m in re.finditer(r"(?<![\d.,])([\d,]*\d)\s*개?\s*품목", text)}


def _col(head: list[str], *names: str) -> int:
    flat = [re.sub(r"\s", "", h) for h in head]
    return next((i for i, h in enumerate(flat) if h in names), -1)


# ── 기한 ────────────────────────────────────────────────────────────────────────────────────────────────
_DUE = re.compile(r"[‘’'`´]?\s?(20\d{2}|\d{2})\s?[.년]\s?(\d{1,2})\s?[.월]\s?(\d{1,2})\s?[.일]?\s?(?:\([월화수목금토일]\))?\s?까지")


def _join(text: str) -> str:
    """줄이 낱말 가운데서 끊긴 PDF 를 잇는다. 글자는 바꾸지 않는다."""
    text = re.sub(r"\n- ?\d+ ?-\n", "\n", text)
    text = re.sub(r"(?<=[가-힣])\n(?=[가-힣])", "", text)
    return re.sub(r"\s+", " ", text)


def deadlines(text: str) -> list[dict[str, Any]]:
    """'제출기한' 문단에 '까지'로 적힌 날짜만. 이름표는 그 날짜 앞의 원문 구절."""
    m = re.search(r"\(?제출\s?기한\)?\s?[:：)]?", text[text.find("제출방법"):] if "제출방법" in text else text)
    if not m:
        return []
    base = max(text.find("제출방법"), 0)
    part = text[base + m.end():]
    m2 = re.search(r"제출\s?기한\s?\)?\s?[:：)]", part)      # '나. 제출방법 및 기한' 다음의 실제 항목
    if m2 and not _DUE.search(part[:m2.start()]):
        part = part[m2.end():]
    end = re.search(r"\n\s*(?:다\.|라\.|○|□)", part)
    part = _join(part[:end.start()] if end else part[:1500]).strip()
    out, at = [], 0
    for d in _DUE.finditer(part):
        y, mo, da = int(d.group(1)), int(d.group(2)), int(d.group(3))
        try:
            due = dt.date(y if y > 100 else 2000 + y, mo, da).isoformat()
        except ValueError:
            return []
        label = part[at:d.start()].strip(" ,.:;)‘’'")
        label = re.sub(r"^(?:제출할 것|제출하여야 하며|제출하여야하며)[.,]?\s*", "", label)
        label = re.sub(r"(?:은|는|을|를)$", "", label).strip()
        if not label or len(label) > 160 or (len(label) > 30 and label.count(" ") * 14 < len(label)):
            label = "제출기한"
        out.append({"key": f"d{len(out) + 1}", "due": due, "label": label})
        at = d.end()
    return out


# ── 규칙 ────────────────────────────────────────────────────────────────────────────────────────────────
def _latest(tabs: list[Table]) -> list[Table]:
    """같은 이름의 표가 날짜만 달리 여럿이면(변경 공고) 가장 늦은 것만."""
    def split(h: str) -> tuple[str, tuple[int, ...]]:
        m = re.search(r"\(\s?[‘’'`]?(\d{2,4})\.\s?(\d{1,2})\.\s?(\d{1,2})\.?\s?\)", h)
        return (h.replace(m.group(0), "").strip(), tuple(map(int, m.groups()))) if m else (h, ())
    best: dict[str, tuple[int, ...]] = {}
    for t in tabs:
        name, day = split(t.heading)
        if day:
            best[name] = max(best.get(name, ()), day)
    return [t for t in tabs if not split(t.heading)[1] or split(t.heading)[1] == best[split(t.heading)[0]]]


def unread(text: str, tabs: list[Table], used: list[Table], n: int, said: set[int]) -> str:
    """원문에 있는 줄을 다 읽었나. 읽은 n줄로 설명되지 않는 것이 하나라도 있으면 그 까닭을, 없으면 빈 글을 준다."""
    lines = [x.split("\t") for x in text.split("\n") if x.strip()]
    heads = sum(c[0].replace(" ", "") in ("연번", "순번", "번호", "No.", "NO") for c in lines)
    if heads != len(tabs):
        return f"번호 표 {heads}개 가운데 {len(tabs)}개만 읽었다"
    rows = sum(len(c) > 1 and bool(re.fullmatch(r"\d{1,6}", c[0].strip())) for c in lines)
    got = sum(len(t.rows) for t in tabs if t.tabbed)
    if rows != got:
        return f"번호가 붙은 줄 {rows}개 가운데 {got}개만 읽었다"
    if any(t.gaps or t.first != 1 for t in used):
        return "표의 연번이 이어지지 않는다"
    sizes = {len(t.rows) for t in tabs}
    extra = sorted(said - {n} - sizes)               # 원문이 적은 수는 모두 읽은 전체나 어느 한 표의 줄 수여야 한다
    if extra:
        return f"원문이 적은 {extra}개 품목을 읽은 표에서 찾지 못했다"
    if said and n not in said and not {len(t.rows) for t in used} <= said:
        return f"뽑은 품목 {n}개가 원문이 적은 수와 다르다"
    if not said and not all(t.tabbed for t in used):
        return "품목 수가 원문에 없고 엑셀 표도 아니어서 다 읽었는지 알 수 없다"
    return ""


def _codes(tabs: list[Table]) -> set[str]:
    return {c for t in tabs for r in t.rows for c in r if CODE.fullmatch(c)}


def _listed(doc: Doc, permits: Permits) -> Result:
    """품목코드 목록 또는 제품명+업체명 표가 있는 공고."""
    reeval = "재평가" in doc.title
    label = (("의약품 재평가", "Re-evaluation") if reeval else ("소량포장단위", "Small-pack supply")
             if "소량포장" in doc.title else ("대조약", "Reference product"))
    if reeval and "동등성" in doc.title:
        label = ("의약품동등성 재평가", "Equivalence re-evaluation")
    res = Result("hold", "list", kind_code="reevaluation" if reeval else "notice", label=label)
    tabs = [t for t in tables(doc.text)]
    code_tabs, name_tabs, out_tabs = [], [], []
    for t in tabs:
        if (reeval or "소량포장" in doc.title) and re.search("제외|취소|삭제", t.heading) and "포함" not in t.heading:
            out_tabs.append(t)
            continue
        if _col(t.head, "품목기준코드", "품목코드") >= 0:
            code_tabs.append(t)
        elif _col(t.head, "제품명", "품목명") >= 0 and _col(t.head, "업체명", "업소명", "회사명") >= 0:
            name_tabs.append(t)
    said = declared(_join(doc.page + "\n" + doc.text))
    if code_tabs:
        res.rule = "code"
        every, code_tabs = code_tabs, _latest(code_tabs)
        seqs: dict[str, tuple[str, int]] = {}
        for t in code_tabs:
            for i, r in enumerate(t.rows):       # 빈 칸이 끼어 밀린 줄이 있어 자리로 읽지 않는다. 코드 칸이 하나인 줄만
                cs = [x for x in r if CODE.fullmatch(x)]
                if len(cs) == 1:
                    seqs.setdefault(cs[0], (t.heading, t.first + i))
        res.checks = {"listed": len(seqs), "declared": sorted(said), "ok": True}
        why = unread(doc.text, tabs, code_tabs, len(seqs), said)
        now, gone = set(seqs), _codes(out_tabs)
        if not why and (set(re.findall(r"(?<!\d)\d{9}(?!\d)", doc.text)) & set(permits.items)) - _codes(tabs):
            why = "표 밖에 적힌 품목코드가 있다"
        if not why and (now & gone or gone and _codes(every) - now != gone & _codes(every) or len(every) > len(code_tabs) and not gone and _codes(every) - now):
            why = "앞 목록에서 빠진 품목과 제외 목록이 맞지 않는다"
        hit = [s for s in seqs if s in permits.items]
        res.unlinked = [s for s in seqs if s not in permits.items]
        res.targets = [Target(s, no=n + 1) for n, s in enumerate(hit)]
        if why:
            res.checks["ok"], res.why = False, why
            return res
    elif name_tabs:
        res.rule = "name"
        name_tabs = _latest(name_tabs)
        n_rows = sum(len(t.rows) for t in name_tabs)
        why = unread(doc.text, tabs, name_tabs, n_rows, said) or ("원문에서 품목 수를 찾지 못했다" if reeval and not said else "")
        res.checks = {"listed": n_rows, "declared": sorted(said), "ok": not why}
        for t in name_tabs:
            a, b, c = _col(t.head, "제품명", "품목명"), _col(t.head, "업체명", "업소명", "회사명"), _col(t.head, "비고")
            for r in t.rows:
                name, entp = (r[a] if a < len(r) else ""), (r[b] if b < len(r) else "")
                found = permits.by_name.get((mfds_reeval.name_key(name), mfds_reeval.entp_key(entp) or ""), []) if entp else []
                found = [s for s in found if permits.items[s].active] or found        # 같은 이름의 옛 허가(취하)가 함께 있을 때
                note = re.sub(r"\s+", " ", re.sub(r"(?<=\S)\(", " (", r[c])).strip() if 0 <= c < len(r) else ""   # '대조약 취소 (생산중단)'
                note = note or (t.heading if re.search("취소|삭제|제외", t.heading) else "")
                if len(found) == 1:
                    res.targets.append(Target(found[0], (note,) if note else (), "note" if note else "", no=len(res.targets) + 1, grp=t.heading if len(name_tabs) > 1 else ""))
                else:
                    res.unlinked.append(f"{name} / {entp or '업체명 없음'}")
        if not res.checks["ok"]:
            res.why = why
            return res
    else:
        res.why = "품목 목록을 찾지 못했다"
        return res
    if reeval and "변경" in doc.title:
        res.why = "앞 공고의 대상을 바꾸는 글이다. 앞 시그널에서 빠질 품목을 함께 고쳐야 한다"
        return res
    if reeval:
        res.stages = deadlines(doc.text)
        if not res.stages:
            res.why = "제출기한을 원문에서 읽지 못했다"
            return res
    elif label[0] == "소량포장단위":
        m = re.search(r"적용\s?(?:시기|기간)\s*[:：]\s*(\d{4}년)", doc.page + "\n" + doc.text)
        if m:
            res.stages = [{"key": "period", "due": None, "label": "적용시기", "label_en": "Applies to",
                           "due_text": m.group(1), "due_text_en": m.group(1)[:4]}]
    if not res.targets:
        res.why = "허가 자료와 맞는 품목이 없다"
        return res
    res.verdict = "auto"
    return res


# 성분 고시·안내의 한 줄
@dataclass
class Entry:
    names: tuple[str, ...]        # 함께 들어 있어야 하는 성분(복합제면 여럿)
    alone: bool                   # 이 성분만으로 된 제품에 적용
    form: str = ""
    need: frozenset[str] = frozenset()   # 제형을 이미 읽었을 때


def _pair(text: str, sep: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in text.split(sep) if x.strip())


def _named(cell: str) -> Entry:
    """'Verapamil (주사제)' → 이름과 제형. 괄호가 제형도 이름의 일부도 아니면 이름에 남겨 잇지 못하게 둔다."""
    names, forms = [], []
    for part in _pair(cell, "+"):
        for p in re.findall(r"\(([^()]*)\)", part):
            if p.replace(" ", "") in ("전신제제",):
                part = part.replace(f"({p})", " ")
            elif wanted_forms(p)[0] and not wanted_forms(p)[1]:
                forms.append(p)
                part = part.replace(f"({p})", " ")
        names.append(re.sub(r"\s+", " ", part).strip())
    return Entry(tuple(names), False, ", ".join(forms))


def _cells(row: list[str]) -> list[str]:
    """줄이 바뀌어 나뉜 칸을 잇는다: 앞이 + 나 쉼표로 끝나거나 뒤가 괄호·+ 로 시작하면 한 칸이다."""
    out: list[str] = []
    for c in row:
        if out and (out[-1].endswith(("+", ",", "/")) or c.startswith(("(", "+"))):
            out[-1] += " " + c
        else:
            out.append(c)
    return out


def _rows_from(lines: list[str], nums: list[int]) -> list[list[str]]:
    """적힌 연번 차례대로 나오는 줄들. 연번은 이어지지 않을 수 있다('연번 172, 203를')."""
    rows: list[list[str]] = []
    for s in lines:
        if len(rows) < len(nums) and s == str(nums[len(rows)]):
            rows.append([])
        elif rows:
            if re.match(r"별표|부 ?칙|\[", s):
                break
            rows[-1].append(s)
    return rows


def _row_numbers(sentence: str) -> list[int]:
    """'연번 172, 203를 다음과 같이 하고, 연번 211부터 213까지를 … 신설한다' → 표에 다시 적힌 연번 모두. '삭제하고' 는 줄이 없으니 뺀다."""
    out: list[int] = []
    for clause in re.split(r"하고|하며", sentence):
        if "삭제" in clause:
            continue
        for a, b in re.findall(r"(\d+)(?:부터 ?(\d+)까지)?", clause.split("연번", 1)[-1]):
            out += range(int(a), int(b or a) + 1)
    return out


def _dur_rule(doc: Doc) -> tuple[list[Entry], str]:
    """「의약품 병용금기 성분 등의 지정에 관한 규정」 개정문이 새로 적은 줄(신설과 변경). (줄들, 못 읽은 까닭)"""
    m = list(re.finditer(r"일부를 다음과 같이 개정한다", doc.text))
    if not m:
        return [], "개정문을 찾지 못했다"
    body = doc.text[m[-1].end():]
    body = body[:body.find("[첨부]")] if "[첨부]" in body else body
    out: list[Entry] = []
    want = got = 0
    for sec in re.finditer(r"별표 ?(\d)에((?:(?!별표).){0,400}?(?:신설|삭제|같이) ?한다)\.?", body, re.S):
        no, nums = sec.group(1), _row_numbers(sec.group(2))
        rows = _rows_from([x.strip() for x in body[sec.end():].split("\n") if x.strip()], nums)
        want += len(nums)
        got += len(rows)
        for r in map(_cells, rows):
            if no == "1":
                if len(r) < 2:
                    return [], f"별표 1 줄 모양이 다르다({nums[0]}~{nums[-1]})"
                out += [_named(r[0]), _named(r[1])]
            else:
                # 별표 2 는 나이 칸을 뺀 나머지가 모두 제형이다. 모르는 제형이 하나라도 있으면 그 줄은 잇지 않는다(_match)
                form = ", ".join(c for c in r[1:] if not re.search("이하|미만|이상|초과", c)) if no == "2" else ""
                if not r or no == "2" and not form:
                    return [], f"별표 {no} 칸을 읽지 못했다({nums[0]}~{nums[-1]})"
                out.append(Entry(_named(r[0]).names, no == "2", form))
    if len(re.findall(r"별표 ?\d에", body)) != len(re.findall(r"별표 ?\d에(?:(?!별표).){0,400}?(?:신설|삭제|같이) ?한다", body, re.S)):
        return [], "개정문의 문장을 다 읽지 못했다"
    if not want:
        return [], "새로 적힌 줄이 없다"
    return (out, "") if want == got else ([], f"새로 적힌 {want}줄 가운데 {got}줄만 읽었다")


_SECTIONS = "용량주의 투여기간주의 효능군중복주의 노인주의 수유부주의 분할주의".split()


def _said_by_section(text: str) -> dict[str, int]:
    """'용량주의 성분 6개 추가·2개 변경, 투여기간주의 성분 1개 삭제' → 표에 있어야 할 줄 수(삭제는 뺀다)."""
    m = re.search(r"적정사용을 위해.{0,400}?공고합니다", re.sub(r"\s+", " ", text))
    out: dict[str, int] = {}
    if not m:
        return out
    parts = re.split("(" + "|".join(_SECTIONS) + ")", m.group(0))
    for name, body in zip(parts[1::2], parts[2::2]):
        out[name] = sum(int(x.group(1)) for x in re.finditer(r"(\d+)개(?!를? ?삭제| 삭제)", body))
    return out


def _dur_info(doc: Doc) -> tuple[list[Entry], str]:
    """적정사용 주의정보·안전사용 정보 공고의 '아래' 표. 붙임(총괄표)은 누적 목록이라 보지 않는다."""
    cut = doc.text.find("[첨부]", doc.text.find("[첨부]") + 5)
    body = re.sub(r"아\s*래\s*-", "아래 -", doc.text[:cut if cut > 0 else None])
    lines = [x.strip() for x in body[max(body.find("아래 -"), 0):].split("\n") if x.strip()]
    rows: list[tuple[str, list[str]]] = []
    section, cur = "", None
    for s in lines:
        head = re.fullmatch(r"\[(\S+주의)\]", s)
        if head:
            section, cur = head.group(1), None
        elif re.fullmatch(r"\d+(?:-\d+-\d+)?", s) and (section != "효능군중복주의" or "-" in s):
            cur = []
            rows.append((section, cur))
        elif s.replace(" ", "").startswith(("연번", "붙임", "구분1")):
            cur = None
        elif cur is not None:
            cur.append(s)
    out: list[Entry] = []
    count: dict[str, int] = defaultdict(int)
    for sec, cells in rows:
        k = next((i for i, c in enumerate(cells) if re.match(r"[A-Z][A-Za-z\-]", c) and not re.search("[가-힣]", c)), 0)
        if not k:                       # '<삭 제>' 줄
            continue
        end = k + 1
        while end < len(cells) and cells[end - 1].endswith("/") and re.match(r"[A-Za-z]", cells[end]):
            end += 1
        ko, en = _pair(" ".join(cells[:k]), "/"), _pair(" ".join(cells[k:end]), "/")
        if len(ko) != len(en):
            return [], f"성분 줄 모양이 다르다({sec} {ko})"
        rest: list[str] = []
        for c in cells[end:]:
            if rest and rest[-1].endswith(","):
                rest[-1] += " " + c
            else:
                rest.append(c)
        forms = [c for c in rest if wanted_forms(c)[0] and not wanted_forms(c)[1]]
        if sec == "노인주의" and not forms:
            return [], f"제형 칸을 읽지 못했다({ko})"
        out.append(Entry(ko, True, ", ".join(forms)))
        count[sec] += 1
    if not out:
        return [], "바뀐 성분이 본문에 적혀 있지 않다"
    said = _said_by_section(doc.text)
    wrong = {k: (count.get(k, 0), v) for k, v in said.items() if count.get(k, 0) != v}
    return (out, "") if not wrong else ([], f"부문별 줄 수가 본문과 다르다 {wrong}")


# 「의약품 병용금기 성분 등의 지정에 관한 규정」 제2조: 별도 표시가 없으면 전신작용을 나타내는 제제에 적용한다.
# 제품명에서 먹는 약·주사로 읽히는 것만 잇는다(점안·외용·질정·흡입은 원문에 그 제형이 적혀 있을 때만).
SYSTEMIC = {"정제", "서방정", "장용정", "구강붕해정", "설하정", "박칼정", "저작정", "특수정", "캡슐제", "서방캡슐", "주사제", "경구용 액제", "경구산제", "구강필름"}


# 고시가 스스로 '별도의 표시가 없는 한 해당 유효성분의 염, 수화물 또는 이성체 등을 포함한다'고 적은 글만.
SALTS_TOO = re.compile(r"유효성분의\s*염\s*,\s*수화물[^.]{0,20}포함한다")


def says_salts(text: str) -> bool:
    return bool(SALTS_TOO.search(re.sub(r"\s+", " ", text)))


def _match(entries: Iterable[Entry], permits: Permits, salts: bool = False) -> tuple[list[Target], list[str], int]:
    """줄마다 이름 전체가 같은 성분을 찾아 정상 품목에 잇는다. (대상, 잇지 않은 이름, 이은 이름 수)"""
    via: dict[str, dict[str, None]] = defaultdict(dict)
    missed: dict[str, None] = {}
    linked: set[str] = set()
    for e in entries:
        codes = [(permits.lookup_salts if salts else permits.lookup)(n) for n in e.names]
        if not e.names or not all(codes):
            missed.update({n: None for n, c in zip(e.names, codes) if not c})
            continue
        need, unknown = wanted_forms(e.form) if e.form else (set(e.need), "")
        if e.form and (unknown or not need):
            missed["/".join(e.names) + f" ({e.form})"] = None
            continue
        seqs = set.intersection(*[set().union(*(permits.by_main.get(c, set()) for c in cs)) for cs in codes])
        allowed = set().union(*codes)
        for s in seqs:
            it = permits.items[s]
            if e.alone and not set(it.main) <= allowed:
                continue
            if not (forms_of(it.name) & (need or SYSTEMIC)):
                continue
            for c in it.main:
                if c in allowed:
                    via[s][permits.codes.get(c, "")] = None
        linked.update(e.names)
    return ([Target(s, tuple(n for n in v if n), "main", i + 1) for i, (s, v) in enumerate(sorted(via.items()))],
            list(missed), len(linked))


_SALT_AFTER = re.compile(r"^[\s-]+(?:\w+ate|\w+ide|sodium|potassium|calcium|magnesium|acid|hydrate|anhydrous|\w+phate)\b", re.I)


def names_in(text: str, permits: Permits) -> list[str]:
    """글에 그대로 적힌 허가 성분의 영문 이름. 긴 이름부터, 뒤에 다른 염이 붙으면 세지 않는다."""
    if not hasattr(permits, "_rx"):
        names = sorted(permits.en, key=len, reverse=True)
        permits._rx = re.compile(r"(?<![a-z0-9&-])(" + "|".join(map(re.escape, names)) + r")(?![a-z0-9-])") if names else None  # type: ignore[attr-defined]
    rx = permits._rx  # type: ignore[attr-defined]
    low = re.sub(r"\s+", " ", text).lower()
    low = re.sub(r"\b(red|yellow|blue|green) (\d+)\b", r"\1 no. \2", low)
    out: dict[str, None] = {}
    for m in rx.finditer(low) if rx else ():
        if not _SALT_AFTER.match(low[m.end():]):
            out[m.group(1)] = None
    return list(out)


def _one_product(doc: Doc) -> bool:
    """규정을 바꾸는 글(Rule)은 제목에 회사·청문이 있어도 거르지 않는다(2026-15920: 적색3호 삭제 확정)."""
    return doc.kind not in ("Rule", "Proposed Rule") and bool(FR_ONE_PRODUCT.search(doc.title))


def _fr(doc: Doc, permits: Permits) -> Result:
    text = f"{doc.title}\n{doc.abstract}"
    plain = _COSMETIC_ACT.sub(" ", text)
    parts = {p for t, p in doc.cfr if t == 21}
    drug_part = any(73 <= p <= 82 or 200 <= p <= 499 or 600 <= p <= 680 for p in parts)
    if _one_product(doc):
        return Result("skip", why="한 신청·회의를 다루는 알림")
    if doc.kind in ("Rule", "Proposed Rule"):
        if not drug_part or (OTHER_FIELD.search(plain) and not DRUG.search(plain)):
            return Result("skip", why="의약품 규정이 아니다")
    elif not FR_GENERAL.search(text) or (OTHER_FIELD.search(plain) and not DRUG.search(plain)):
        return Result("skip", why="일반 알림")
    names = names_in(text, permits)
    res = Result("hold", "fr", label=("미국 연방관보", "US Federal Register"), summary=doc.abstract)
    if not names:
        return Result("skip", why="허가 성분 이름이 없다")
    # 첨가제인지 주성분인지: 색소 규정(73~82)이면 첨가제 칸, 아니면 주성분만.
    excipient = any(73 <= p <= 82 for p in parts)
    oral = bool(re.search(r"\bingested drugs?\b", text, re.I))
    pool = permits.by_other if excipient else permits.by_main
    via: dict[str, dict[str, None]] = defaultdict(dict)
    for n in names:
        for c in permits.en[n]:
            for s in pool.get(c, ()):
                if oral and not (forms_of(permits.items[s].name) & ORAL):
                    continue
                via[s][permits.codes[c]] = None
    res.targets = [Target(s, tuple(v), "excipient" if excipient else "main", i + 1) for i, (s, v) in enumerate(sorted(via.items()))]
    res.checks = {"names": names, "role": "excipient" if excipient else "main", "oral": oral}
    res.stages = fr_dates(doc)
    if not res.targets:
        res.why = "허가 자료와 맞는 품목이 없다"
        return res
    res.verdict = "auto"
    return res


_MONTHS = {m: i + 1 for i, m in enumerate("january february march april may june july august september october november december".split())}


def fr_dates(doc: Doc) -> list[dict[str, Any]]:
    """기한은 약에 직접 붙은 날짜가 있으면 그것만, 없으면 시행일 칸 하나."""
    text = re.sub(r"\s+", " ", f"{doc.abstract} {doc.dates}")
    m = re.search(r"\bdrugs? \((?:compliance date|effective(?: date)?):? ([A-Z][a-z]+) (\d{1,2}), (\d{4})\)", text)
    if m and m.group(1).lower() in _MONTHS:
        due = dt.date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()
        return [{"key": "effective", "due": due, "label": "시행일", "label_en": "Effective date"}]
    # 시행일이 여럿이면(식품과 약이 다르다) 어느 날이 약의 날짜인지 코드로 정하지 않는다. 날짜 없이 원문만 잇는다.
    named = {d for d in re.findall(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4}",
                                   " ".join(x for x in re.split(r"(?<=\.)\s", doc.dates) if re.search(r"effective|compliance", x, re.I)))}
    if len(named) <= 1 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", doc.effective or ""):
        return [{"key": "effective", "due": doc.effective, "label": "시행일", "label_en": "Effective date"}]
    return []


def _title_guide(doc: Doc, permits: Permits) -> Result:
    """제목이 성분과 제형을 하나로 짚는 동등성 가이드라인(식약처·EMA)."""
    res = Result("hold", "title", label=("동등성 가이드라인", "Bioequivalence guidance"))
    if EMA_PSBG.search(doc.title):
        head = EMA_PSBG.split(doc.title)[0]
        names = names_in(head, permits)
        if len(names) != 1 or not head.lower().startswith(names[0]):
            res.why = "제목의 성분을 하나로 짚지 못했다"
            return res
        rest = re.sub(r"\band\s+[A-Z]\w+\b", " ", head[len(names[0]):])      # 'and FlexTouch' 같은 기기 이름
        rest = re.sub(r"\bin\s+pre-filled\s+\w+", " ", rest)
    else:
        tail = GENERIC_GUIDE.search(doc.title).group(1).strip()  # type: ignore[union-attr]
        # 성분과 제형을 가르는 자리: 앞에서부터 가장 긴 성분 이름
        names, rest = [], tail
        while rest:
            cut = next((k for k in range(len(rest), 1, -1) if permits.ko.get(gim.name_key(rest[:k]))
                        and not re.match(r"[가-힣]*(?:염|산염)", rest[k:])), 0)
            if not cut:
                break
            names.append(rest[:cut].strip())
            rest = rest[cut:].lstrip()
            if not rest.startswith(","):
                break
            rest = rest[1:].lstrip()
        if not names:
            res.why, res.unlinked = "제목의 성분이 허가 자료에 그대로 없다", [tail]
            return res
    rest = re.sub(r"\([^)]*\)", " ", rest)
    need, unknown = wanted_forms(rest)
    if not need or (unknown and not EMA_PSBG.search(doc.title)):
        res.why = f"제형을 읽지 못했다: {rest.strip()[:40]}"
        return res
    if len(need) > 1 and "서방캡슐" in need:
        need = {"캡슐제"}
    targets, missed, _ = _match([Entry(tuple(names), True, need=frozenset(need))], permits)
    prolonged = "서방주사제" in rest
    res.targets = [t for t in targets if forms_of(permits.items[t.seq].name) & need
                   and (not prolonged or _PROLONGED.search(permits.items[t.seq].name))]
    res.unlinked, res.checks = missed, {"names": names, "forms": sorted(need)}
    if not res.targets:
        res.why = "성분과 제형이 모두 맞는 허가 품목이 없다"
        return res
    res.verdict = "auto"
    return res


def _outline(doc: Doc) -> str:
    """요약 — 원문의 '주요내용' 항목이나 공고 문장 그대로."""
    src = doc.page or doc.text
    m = re.search(r"주요\s?내용\s*\n?(.*?)(?=\n?\s*3\.\s|\Z)", src, re.S)
    if m and m.group(1).strip():
        return re.sub(r"\s+", " ", m.group(1)).strip()
    m = re.search(r"의약품 적정사용을 위해 (.*?공고합니다\.)", re.sub(r"\s+", " ", src))
    return m.group(1) if m else ""


def _leftover(doc: Doc, res: Result) -> Result:
    """규칙이 잇지 못했지만 원료·첨가제 말이 있는 글(약전 개정, 불순물 한도 등)은 버리지 않고 확인할 글로 남긴다."""
    if NAMED.search(doc.title) and "extension" not in doc.title.lower():
        return Result("hold", "topic", "성분이나 제품을 짚는 조치인데 이름을 꺼내는 규칙이 없다")
    if res.why == "정기·행정 글" or doc.source == "Federal Register" and _one_product(doc):
        return res
    hit = pcc.judge(doc.source, doc.kind, doc.title, doc.abstract if doc.source in pcc.ABSTRACT_SOURCES else "")
    return Result("hold", "topic", f"제품을 짚는 이름이 없다: {', '.join(hit['topics'])}") if hit else res


# ── 행정예고와 고시 ──────────────────────────────────────────────────────────────────────────────────────
DRAFT_KIND = "legislative-notice"
_DAY = r"[’'‘`]?\s*(\d{2}|\d{4})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?\s*"
_CONSULTED = re.compile(rf"행정예고\s*\(\s*{_DAY}[∼~～–-]\s*{_DAY.replace(r'(\d{2}|\d{4})\s*\.\s*', r'(?:(\d{2}|\d{4})\s*\.\s*)?')}\)")
_COMMENTS_BY = re.compile(r"의견이 있는.{0,40}?(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일\s*까지")


def _law(title: str) -> str:
    """제목에서 고치는 규정의 이름만(괄호·띄어쓰기 없이). 개정 글이 아니면 빈 글."""
    m = re.match(r"(.+?)(?:일부|전부)?개정", re.sub(r"[\s「」『』]", "", title))
    return m.group(1) if m else ""


def _iso(y: str, m: str, d: str) -> str:
    return f"{int(y) + (2000 if len(y) == 2 else 0):04d}-{int(m):02d}-{int(d):02d}"


def consultation(doc: Doc) -> dict[str, str]:
    """예고문은 {규정, 예고한 날, 의견 마감일}, 고시문은 거기 적힌 '행정예고(시작∼끝)'. 하나로 읽히지 않으면 빈 것."""
    text = re.sub(r"\s+", " ", doc.text)
    if doc.kind == DRAFT_KIND:
        days = {(doc.date, _iso(*m)) for m in _COMMENTS_BY.findall(text)}
    else:
        days = {(_iso(*m[:3]), _iso(m[3] or m[0], *m[4:])) for m in _CONSULTED.findall(text)}   # 끝 날짜에 연도를 적지 않은 글은 시작한 해
    law = _law(doc.title)
    if not law or len(days) != 1:
        return {}
    start, until = days.pop()
    return {"law": law, "from": start, "until": until}


def amended_rule(doc: Doc) -> dict[str, str]:
    """예고문 첫머리의 '「규정」(식품의약품안전처고시 제2025-86호, 2025. 12. 23.)을 일부 개정' → 고치는 현행 규정. 하나로 읽히지 않으면 빈 것."""
    text = re.sub(r"\s+", " ", doc.text)
    got = {(name.strip(), f"{int(y)}-{int(n)}", _iso(*day)) for name, y, n, *day in re.findall(
        rf"「([^」]+)」\s*\(\s*식품의약품안전처\s*고시\s*제\s*(\d{{4}})\s*-\s*(\d+)\s*호\s*,\s*{_DAY}\)\s*을?\s*(?:일부|전부)\s*개정", text)
        if re.sub(r"\s", "", name) == _law(doc.title)}
    # 예고가 뜻풀이(제3조)를 고치면 현행 문장을 그대로 믿지 않는다
    if doc.kind != DRAFT_KIND or len(got) != 1 or re.search(r"제3조", text):
        return {}
    name, no, day = got.pop()
    return {"name": name, "no": no, "date": day}


def is_basis(rule: dict[str, str], doc: Doc) -> bool:
    """doc 이 그 고시이고, 염·수화물을 포함한다는 문장이 본문에 있나."""
    y, n = rule["no"].split("-")
    return doc.complete and doc.date == rule["date"] and _law(doc.title) == re.sub(r"\s", "", rule["name"]) and says_salts(doc.text) \
        and bool(re.search(rf"제\s*{y}\s*[-–]\s*{n}\s*호", doc.text))


def judge(doc: Doc, permits: Permits) -> Result:
    title = re.sub(r"\s+", " ", doc.title).strip()
    if doc.source == "Federal Register":
        res = _fr(doc, permits)
    elif doc.source == "MFDS" and REFERENCE_DRUG.search(title):
        res = _listed(doc, permits)
    elif doc.source == "MFDS" and NOTICE_LIST.search(title) and "공고" in title and not re.search(r"기능성|건강기능|화장품|의료기기|의약외품|위생용품", title):
        res = _listed(doc, permits)
    elif doc.source == "MFDS" and (DUR_RULE.search(title) or DUR_INFO.search(title)):
        entries, why = (_dur_rule if DUR_RULE.search(title) else _dur_info)(doc)
        res = Result("hold", "ingredient", why, label=("성분별 주의정보", "Ingredient-specific cautions"))
        if entries:
            salts = says_salts(doc.text) or doc.kind == DRAFT_KIND and bool(doc.basis)
            res.targets, res.unlinked, n = _match(entries, permits, salts)
            res.checks = {"rows": len(entries), "linked_names": n, "salts": salts}
            res.verdict, res.why = ("auto", "") if res.targets else ("hold", "허가 자료와 이름이 같은 성분이 없다")
        res.summary = _outline(doc)
    elif doc.source == "MFDS" and GENERIC_GUIDE.search(title) or doc.source == "EMA" and EMA_PSBG.search(title):
        res = _title_guide(doc, permits)
    else:
        res = Result("skip", why="정기·행정 글" if ROUTINE.search(title) else "규칙에 걸리지 않는다")
    if res.verdict == "skip":
        return _leftover(doc, res)
    if res.verdict == "auto" and not doc.complete:
        res.verdict, res.why = "hold", "붙임을 다 읽지 못했다"
    if res.verdict == "auto" and not OFFICIAL.match(doc.url):
        res.verdict, res.why = "hold", "공식 원문 주소가 아니다"
    if res.verdict == "auto" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", doc.date or ""):
        res.verdict, res.why = "hold", "공고일을 모른다"
    return res
