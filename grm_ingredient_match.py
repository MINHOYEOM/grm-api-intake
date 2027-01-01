#!/usr/bin/env python3
"""식약처 허가 자료의 성분을 풀고 견주는 규칙 — '같은 성분 회수' 연결의 정본.

입력은 허가정보 상세의 `[M040262]산화마그네슘|[M243785]산화아연` 꼴(MAIN_ITEM_INGR·INGR_NAME)이다.

규칙
----
1. **포함 검색을 하지 않는다.** 코드가 같거나, 정규화한 이름 **전체**가 같을 때만 잇는다.
   에스오메프라졸↔오메프라졸, 레보세티리진↔세티리진, 디에틸렌글리콜↔에틸렌글리콜은 서로 다른 성분이다.
2. 식약처 성분코드(M…)만으로 잇지 않는다. 같은 이름에 코드가 여럿이다(유당수화물 M223367·M254581).
3. 견준 결과는 세 가지다.
     same  — 코드가 같거나 이름이 같다(띄어쓰기·옛 표기 차이 포함)
     form  — 유효성분은 같고 염·수화물·규격만 다르다(클로피도그렐황산염 ↔ 클로피도그렐황산수소염).
             잇되 화면이 '염이 다름'을 밝힐 수 있게 따로 돌려준다
     ""    — 다르다
4. 염을 떼는 것은 **유기 유효성분**에만 한다. 염화나트륨에서 나트륨을 떼면 '염화'만 남는다.
   첨가제는 염이 곧 기능이라(스테아르산마그네슘 ↔ 스테아르산칼슘) 수화물·규격만 뗀다.
5. 추출물·엑스·생약은 용매와 비율이 이름의 일부라 떼지 않는다.
6. 성분을 모르면 '해당 없음'이 아니라 `unknown` 이다.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable

ROLE_MAIN = "main"
ROLE_EXCIPIENT = "excipient"

MATCH_SAME = "same"
MATCH_FORM = "form"
MATCH_NONE = ""

# 제품끼리 견준 결과
PRODUCT_ALL = "all"            # 주성분 구성이 같다
PRODUCT_PART = "part"          # 여러 성분 가운데 일부만 같다
PRODUCT_NONE = "none"
PRODUCT_UNKNOWN = "unknown"    # 어느 한쪽의 성분을 모른다 → 화면은 '확인 필요'

_CODED = re.compile(r"\[(M\d+)\]")

# 옛 표기 → 지금 표기. 뜻이 하나로 정해지는 것만 둔다.
_SPELLING = (
    ("메칠", "메틸"), ("에칠", "에틸"), ("부칠", "부틸"),
    ("칠렌", "틸렌"), ("아스코르빈산", "아스코르브산"),
    ("니코틴산아미드", "니코틴아미드"), ("말레인산", "말레산"), ("후마르산", "푸마르산"),
    ("구연산", "시트르산"), ("주석산", "타르타르산"), ("호박산", "숙신산"), ("초산", "아세트산"),
    ("젖산", "락트산"), ("에소메프라졸", "에스오메프라졸"), ("취화수소산", "브롬화수소산"),
)

_HYDRATE = re.compile(
    r"(?:(?:\d+(?:[./]\d+)?|헤미|세스퀴|일점오|이점오|반|일|이|삼|사|오|육|칠|팔|구|십)?수화물|무수물)$")
_PREFIX_SPEC = re.compile(r"^(?:무수|함수|미분화|초미분화)(?=[가-힣]{3,})")
_HEAD_SPEC = re.compile(r"^\d+(?:\.\d+)?%(?=[가-힣]{3,})")
_TAIL_SPEC = re.compile(r"(?:액\d+(?:\.\d+)?%|\d+배산|\d+(?:\.\d+)?%(?:과립|산|분말)|과립|제피과립|\(\d+(?:\.\d+)?\))$")
# 떼도 되는 괄호 = 만든 방법·균주·입도. 추출 비율이나 아종은 남긴다.
_NOTE = re.compile(r"\((?:[^()]*(?:균주|벡터|숙주|유전자재조합|미분화|무수물|원료|별규)[^()]*(?:\([^()]*\)[^()]*)*)\)")

_ACIDS = (
    "이염산", "염산", "황산수소", "황산", "브롬화수소산", "이브롬화수소산", "질산", "인산수소", "인산이수소", "이인산",
    "인산", "말레산", "푸마르산", "헤미푸마르산", "타르타르산", "숙신산", "시트르산", "아세트산", "락트산", "니코틴산",
    "옥살산", "캄실산", "베실산", "메실산", "토실산", "에실산", "에디실산", "파모산", "글루콘산", "말산", "말론산",
    "오로트산", "아스파르트산", "벤조산", "살리실산", "탄산", "스테아르산", "팔미트산", "운데실렌산",
)
_ACID_ALT = "|".join(sorted(_ACIDS, key=len, reverse=True))
_ANION_SALT = re.compile(rf"(?:일|이|삼|헤미|반)?(?:{_ACID_ALT})염$")
_HALIDE_SALT = re.compile(r"(?:염화물|브롬화물|요오드화물)$")
_ESTER_LIKE_SALT = re.compile(r"(?:말레에이트|푸마레이트|석시네이트|타르트레이트|리시네이트|메실레이트|베실레이트)$")
_METAL = "나트륨|칼륨|칼슘|마그네슘|아연|리튬"
_CATION_SALT = re.compile(rf"(?:일|이|삼|모노|디|헤미|반)?(?:{_METAL})염?$")
# 옛 어순: 염산노스카핀 → 노스카핀염산염. 뒤가 금속이면 무기염이라 건드리지 않는다(황산마그네슘).
_LEADING_ACID = re.compile(rf"^({_ACID_ALT})(?!염|수소|이수소|-)(.{{3,}})$")
_METAL_HEAD = re.compile(
    rf"^(?:일|이|삼|제일|제이|제삼|수소|이수소)*(?:{_METAL}|철|구리|동|망간|알루미늄|암모늄|바륨|크롬|셀레늄|비스무트|란탄)")

# 산 이름이 앞에 붙었어도 염이 아니라 에스테르인 것. 염으로 바꾸면 모체 약물과 묶인다.
_ESTER_NAMES = {"아세트산": "아세테이트", "벤조산": "벤조에이트", "팔미트산": "팔미테이트", "니코틴산": "니코티네이트",
                "숙신산": "석시네이트"}
_ESTER_BODY = re.compile(
    r"토코페롤|프로게스테론|코르티손|프레드니|덱사메타손|베타메타손|트리암시놀론|레티놀|에스트라디올|노르에티스테론|시프로테론"
    r"|테스토스테론|이소소르비드|이노시톨")
# 산 이름 뒤가 알코올이면 염이 아니라 에스테르다(살리실산글리콜 = 글리콜 살리실레이트). 뒤집으면 '글리콜'만 남아
# 다른 산의 글리콜 에스테르(스테아르산글리콜)와 한 묶음이 된다 → 이름을 그대로 둔다.
_ESTER_ALCOHOL = re.compile(
    r"(?:디|트리|테트라|폴리)?(?:에틸렌|프로필렌|부틸렌|헥실렌)?글리콜|이소프로필|이소부틸|이소아밀|글리세릴|글리세롤"
    r"|미리스틸|스테아릴|세토스테아릴|세틸|라우릴|올레일|옥틸도데실|에틸헥실|페녹시에틸|소르비탄|수크로스|벤질")

# 이 말만 남으면 유효성분이 아니라 무기염의 앞쪽이거나, 짝이 되는 금속이 곧 약효다 → 통째로 둔다.
_KEEP_WHOLE_STEMS = frozenset({
    "염화", "브롬화", "요오드화", "플루오르화", "불화", "산화", "수산화", "과산화", "황화", "탄산수소", "탄산", "침강탄산",
    "황산", "황산수소", "아황산", "아황산수소", "피로아황산", "메타중아황산", "티오황산", "질산", "아질산", "인산", "인산수소",
    "인산이수소", "인산일수소", "제일인산", "제이인산", "제삼인산", "아셀렌산", "규산", "메타규산", "붕산", "몰리브덴산",
    "아세트산", "시트르산", "글루콘산", "락트산", "타르타르산", "푸마르산", "아스파르트산", "글리세로인산", "스테아르산",
    "팔미트산", "소르브산", "벤조산", "폴리스티렌설폰산", "오로트산", "프로피온산", "카르복시메틸셀룰로오스", "전분글리콜산",
    "크로스카르멜로오스", "라우릴황산", "에데트산", "차아염소산", "과망간산", "피로인산", "메타인산",
})
_BOTANICAL_STRONG = re.compile(r"엑스|추출|→|틴크|아종|효모")


def _squash(name: str) -> str:
    # 가운뎃점은 NFKC 보다 먼저 맞춘다 — NFKC 가 'ㆍ'(U+318D)를 옛한글 아래아로 바꾼다.
    s = re.sub(r"[ㆍ・‧•]", "·", name or "")
    s = unicodedata.normalize("NFKC", s)
    return re.sub(r"\s+", "", s).rstrip(".,")


def _respell(s: str) -> str:
    s = _HEAD_SPEC.sub("", s)      # 20%염산폴리헥사메칠렌비구아니드 — 농도는 규격이다
    s = re.sub(r"^(?:디엘|DL|dl)-?(?=[가-힣])", "DL-", s)
    s = re.sub(r"^(?:엘|l|L)-(?=[가-힣])", "L-", s)
    # '…산칠수화물'(7수화물)의 '칠'은 옛 표기가 아니다. 수화물 꼬리는 떼어 두고 앞부분만 고친다.
    m = _HYDRATE.search(s)
    head, tail = (s[:m.start()], m.group(0)) if m else (s, "")
    for old, new in _SPELLING:
        head = head.replace(old, new)
    m = re.match(r"^(DL-|L-)?(.*)$", head)
    prefix, core = (m.group(1) or ""), m.group(2)
    lead = _LEADING_ACID.match(core)
    if lead and not _METAL_HEAD.match(lead.group(2)) and not lead.group(2).startswith(("에스테르", "에스텔")) \
            and not _BOTANICAL_STRONG.search(core) and not _ESTER_ALCOHOL.fullmatch(lead.group(2)):
        acid, body = lead.groups()
        if not _ESTER_BODY.search(body):
            core = f"{body}{acid}염"
        elif acid in _ESTER_NAMES:
            core = f"{body}{_ESTER_NAMES[acid]}"
    return prefix + core + tail


def name_key(name: str) -> str:
    """이름 전체를 견줄 키. 띄어쓰기·옛 표기만 맞추고 염과 수화물은 남긴다."""
    return _respell(_squash(name))


def _strip_spec(s: str) -> str:
    """수화물·입도·배산처럼 유효성분을 바꾸지 않는 꼬리표를 뗀다."""
    if _BOTANICAL_STRONG.search(s):
        return s
    while True:
        t = _NOTE.sub("", s)
        t = _TAIL_SPEC.sub("", t)
        t = _HYDRATE.sub("", t)
        t = _PREFIX_SPEC.sub("", t)
        if t == s or len(t) < 2:
            return s
        s = t


def base_key(name: str, role: str = ROLE_MAIN) -> str:
    """염·수화물·규격을 뗀 키. 뗄 수 없거나 떼면 뜻이 사라지는 이름은 그대로 돌려준다."""
    s = _strip_spec(name_key(name))
    if role != ROLE_MAIN or _BOTANICAL_STRONG.search(s):
        return s
    for pattern in (_ANION_SALT, _HALIDE_SALT, _ESTER_LIKE_SALT, _CATION_SALT):
        m = pattern.search(s)
        if not m:
            continue
        stem = _strip_spec(s[:m.start()])
        bare = re.sub(r"^(?:DL-|L-)", "", stem)
        if len(bare) < 2 or bare in _KEEP_WHOLE_STEMS or _METAL_HEAD.fullmatch(bare):
            return s
        return stem
    return s


@dataclass(frozen=True)
class Ingredient:
    code: str        # 식약처 성분코드(M…). 없으면 ""
    name: str        # 원문 표기(줄바꿈만 정리)
    role: str
    key: str
    base: str


def make(name: str, code: str = "", role: str = ROLE_MAIN) -> Ingredient:
    shown = re.sub(r"\s*[\r\n]+\s*", "", name or "").strip()
    return Ingredient(code=code, name=shown, role=role, key=name_key(shown), base=base_key(shown, role))


def parse(text: str | None, role: str = ROLE_MAIN) -> list[Ingredient]:
    """`[M코드]이름|[M코드]이름` → 성분 목록. 같은 성분이 되풀이되면 하나로 합치고, 순서는 원문대로 둔다.

    이름 안에 `|` 가 있어도 갈라지지 않게 코드 표지를 기준으로 나눈다. 코드가 하나도 없으면 `|` 로 나눈다.
    """
    text = text or ""
    marks = list(_CODED.finditer(text))
    pairs: list[tuple[str, str]] = []
    if marks:
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            pairs.append((m.group(1), text[m.end():end].strip().rstrip("|")))
    else:
        pairs = [("", part) for part in text.split("|")]
    out: list[Ingredient] = []
    seen: set[tuple[str, str]] = set()
    for code, name in pairs:
        if not name.strip():
            continue
        ing = make(name, code, role)
        if (ing.code, ing.key) in seen:
            continue
        seen.add((ing.code, ing.key))
        out.append(ing)
    return out


def match(a: Ingredient, b: Ingredient) -> str:
    """성분 둘을 견준다. 주성분과 첨가제가 섞이면 더 엄한 첨가제 규칙을 쓴다."""
    if (a.code and a.code == b.code) or (a.key and a.key == b.key):
        return MATCH_SAME
    if a.role == b.role:
        left, right = a.base, b.base
    else:
        left, right = base_key(a.name, ROLE_EXCIPIENT), base_key(b.name, ROLE_EXCIPIENT)
    return MATCH_FORM if left and left == right else MATCH_NONE


@dataclass(frozen=True)
class ProductMatch:
    status: str                                 # all | part | none | unknown
    shared: tuple[tuple[str, str, str], ...]    # (왼쪽 이름, 오른쪽 이름, same|form)

    @property
    def differs_in_form(self) -> bool:
        return any(kind == MATCH_FORM for _, _, kind in self.shared)


def match_products(mine: Iterable[Ingredient], theirs: Iterable[Ingredient]) -> ProductMatch:
    """주성분 목록 둘을 견준다. 한쪽이라도 비면 '다르다'가 아니라 '모른다'."""
    left, right = list(mine), list(theirs)
    if not left or not right:
        return ProductMatch(PRODUCT_UNKNOWN, ())
    shared: list[tuple[str, str, str]] = []
    hit_left: set[str] = set()
    hit_right: set[str] = set()
    for a in left:
        best: tuple[str, Ingredient] | None = None
        for b in right:
            kind = match(a, b)
            if kind == MATCH_SAME:
                best = (kind, b)
                break
            if kind == MATCH_FORM and best is None:
                best = (kind, b)
        if best:
            hit_left.add(a.base)
            hit_right.add(best[1].base)
            shared.append((a.name, best[1].name, best[0]))
    if not shared:
        return ProductMatch(PRODUCT_NONE, ())
    complete = {a.base for a in left} <= hit_left and {b.base for b in right} <= hit_right
    return ProductMatch(PRODUCT_ALL if complete else PRODUCT_PART, tuple(shared))


def group_codes(ingredients: Iterable[Ingredient]) -> dict[str, list[str]]:
    """이름 키 → 성분코드들. 코드가 둘 이상인 것이 '같은 물질에 코드가 여럿'인 경우다."""
    found: dict[str, set[str]] = {}
    for ing in ingredients:
        if ing.code:
            found.setdefault(ing.key, set()).add(ing.code)
    return {k: sorted(v) for k, v in sorted(found.items()) if len(v) > 1}
