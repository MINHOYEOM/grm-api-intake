"""표준제조기준 후보 품목의 허가 문서(효능·효과, 용법·용량, 주의사항)를 읽고 판정만 남긴다. 저장·DB 쓰기 없음.

- 손으로만 돌린다: grm-mfds-permit-sync.yml 의 mode=otc. 예약 실행은 이 도구를 부르지 않는다.
- 입력: otc_standard_targets.json — {업체명: {품목기준코드: [장 번호]}}. 성분·배합·제형이 그 장에 맞는 신고 품목을 미리 추린 것이다.
  지금 것은 제2026-57호(제2·3·9·13·14장)용이다. 다음 개정 때는 바뀐 장의 품목으로 갈고, 없는 장이면 아래 TABLE·SCOPE·FRAME·cautions 에 그 장을 더한다.
- 회사별 조회(entp_name)만 쓴다. 판정 셋: 효능·효과가 그 장의 범위 안인가 / 1일 복용량(외용제는 농도)이 상·하한 안인가 /
  새 주의사항 문장이 '있음·다른 말로 있음·옛 문장·없음' 가운데 무엇인가.
- 결과를 사람이 보고 product_change_reviews.json 의 link 에 적은 품목만 회원에게 나간다.
- 문서 글은 남기지 않는다. 범위를 벗어난 낱말, 용법의 숫자, 읽지 못한 용법 줄의 앞 160자만 적는다. 로그에는 수만 찍는다.
- exit 2 = 한 회사라도 못 읽음(그 품목은 '확인 못 함').
"""
from __future__ import annotations

import argparse
import collections
import html
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import mfds_permit_sync as permit

TARGETS = Path(__file__).with_name("otc_standard_targets.json")
sp = lambda s: re.sub(r"\s+", "", s or "")  # noqa: E731


# ── 장마다 정한 양: 성분 → (항, 1일 최대, 1일 최소). 최소 None 은 정한 값이 없다 ────────────────────────────
def _tab(**groups: tuple[float | None, dict[str, Any]]) -> dict[str, tuple[str, float | None, float | None]]:
    out = {}
    for g, (share, names) in groups.items():
        for n, v in names.items():
            top, low = v if isinstance(v, tuple) else (v, v * share if share and v else None)
            out[n] = (g, top, low)
    return out


VIT = {**dict.fromkeys(("티아민염산염", "티아민질산염", "푸르설티아민", "벤포티아민"), (25, 1)),
       **dict.fromkeys(("리보플라빈", "리보플라빈포스페이트나트륨"), (12, 2)), **dict.fromkeys(("아스코르브산", "아스코르브산나트륨"), (500, 50))}
ANTACID = {"건조수산화알루미늄겔": 1000, "규산마그네슘": 3000, "메타규산알루민산마그네슘": 1500, "산화마그네슘": 500, "글리신": 900,
           "디히드록시알루미늄아미노아세테이트수화물": 1500, "탄산마그네슘": 2000, "합성규산알루미늄": 3000, "합성히드로탈시트": 4000}
CH3 = _tab(I=(.5, {"살리실산콜린": 3300, "살리실아미드": 3000, "아세트아미노펜": 1500, "아스피린": 1500, "아스피린알루미늄": 2000, "에텐자미드": 1500}),
           II=(.5, {"이부프로펜": 450}),
           III=(.5, {"d-클로르페니라민말레산염": 3.5, "클로르페니라민말레산염": 7.5, "카르비녹사민말레산염": 7.5, "트리펠레나민염산염": 120, "트리프롤리딘염산염수화물": 4,
                     "디펜히드라민염산염": 75, "브롬페니라민말레산염": 16, "독실아민숙신산염": 50, "페니라민말레산염": 40, "메피라민말레산염": 120, "메퀴타진": 4}),
           IV=(.5, {"구연산카르베타펜탄": 48, "구연산티페피딘": 60, "덱스트로메토르판브롬화수소산염수화물": 48, "클로페라스틴염산염": 48,
                    "펜디조산클로페라스틴": 84, "티페피딘히벤즈산염": 75, "염산알로클라미드": 75}),
           V1=(.5, {"dl-메틸에페드린염산염": 75, "에페드린염산염": 75}), V2=(.5, {"노스카핀염산염수화물": 48, "노스카핀": 48}),
           VI=(.5, {"슈도에페드린염산염": 90, "페닐레프린염산염": 30}), VII=(.5, {"구아야콜설폰산칼륨": 250, "구아이페네신": 250}),
           VIII=(None, {"브롬헥신염산염": (12, 8)}), IX=(.5, {"L-카르보시스테인": 750}), X=(None, {"벨라돈나총알칼로이드": (.3, .12), "벨라돈나총알카로이드": (.3, .12)}),
           XII=(.2, {"카페인무수물": 150, "벤조산나트륨카페인": 300, "카페인수화물": 150}), XIII=(None, VIT), XIV=(.2, ANTACID))
CH2 = _tab(I=(None, {"살리실산나트륨": 3000, "살리실아미드": 3000, "아세트아미노펜": 1500, "아스피린": 1500, "아스피린알루미늄": 2000, "에텐자미드": 1500, "살리실산콜린": 3300}),
           II=(None, {"이부프로펜": 1200}),
           III=(None, {"벤조산나트륨카페인": 300, "카페인수화물": 150, "카페인무수물": 150, "염화암모늄": 800, "파마브롬": 200}), IV=(None, VIT), V=(None, ANTACID))
CH2_ONCE = {"살리실산나트륨": 1000, "살리실아미드": 1000, "아세트아미노펜": 500, "아스피린": 750, "아스피린알루미늄": 1000, "에텐자미드": 500, "살리실산콜린": 1100,
            "이부프로펜": 400, "벤조산나트륨카페인": 100, "카페인수화물": 50, "카페인무수물": 50, "염화암모늄": 200, "파마브롬": 50}
CH9 = _tab(I=(.5, {"디페닐피랄린염산염": 12, "디펜히드라민염산염": 75, "트리프롤리딘염산염수화물": 6, "트리펠레나민염산염": 100, "카르비녹사민말레산염": 16,
                   "클로르페니라민말레산염": 12, "d-클로르페니라민말레산염": 6, "메퀴타진": 4}),
           II1=(.2, {"페닐레프린염산염": 30, "dl-메틸에페드린염산염": 110, "염산메톡시페나민": 150, "슈도에페드린염산염": 180}),
           II2=(.2, {"벨라돈나총알카로이드": .6, "벨라돈나총알칼로이드": .6, "벨라돈나알카로이드": .6}),
           IV=(.1, {"글리시리진산": 200, "글리시리진산이칼륨": 200 * 899.1 / 822.9}),            # 기준은 글리시리진산으로서의 양
           V=(.2, {"벤조산나트륨카페인": 300, "카페인수화물": 300, "카페인무수물": 300}))
# 외용제는 농도(%)의 최대·최소
CH13 = {"d-캄파": ("I1", 8, 3), "dl-캄파": ("I1", 8, 3), "dl-멘톨": ("I2", 10, 3), "l-멘톨": ("I2", 10, 3), "살리실산글리콜": ("I3", 2.5, 2.5), "살리실산메틸": ("I3", 30, 3),
        "노닐산바닐릴아미드": ("II", .03, .01), "클로르페니라민말레산염": ("III", .1, .1), "디펜히드라민": ("III", .1, .1), "티몰": ("IV", .3, .3),
        "에녹솔론": ("V", .05, .05), "토코페롤아세테이트": ("VI", .5, .1)}
TABLE = {2: CH2, 3: CH3, 9: CH9, 13: CH13}

# ── 효능·효과의 범위 ────────────────────────────────────────────────────────────────────────────────────
SCOPE = {
    2: "두통 치통 발치후동통 인후통 귀의통증 관절통 신경통 요통 근육통 견통 어깨결림 타박통 골절통 염좌통 월경통 생리통 외상통 오한 발열",
    3: "콧물 코막힘 재채기 인후통 기침 가래 오한 발열 두통 관절통 근육통",
    9: "코막힘 콧물 재채기 눈물 인후통 머리무거움",
    13: "삠 타박상 근육통 관절통 골절통 요통 어깨결림 신경통 류마티스통증 피부가려움 벌레물린데 동창",
}
FRAME = {   # 그 장의 문구에서 증상이 아닌 부분. 앞의 것이 있어야 그 장의 문구다
    2: (r"진통|해열", r"다음증상의완화|다음증상|의진통|의해열|시의해열|진통|해열"),
    3: (r"감기의?제증상", r"감기의?제증상|의?완화"),
    9: (r"비염", r"코감기|알레르기성비염|알레르기비염|부비동염|비염|에의한|다음증상의완화|다음증상|의?완화"),
    13: (r"진통|소염", r"다음증상의진통소염|다음증상|의진통소염|진통소염|진통|소염"),
}


def plain(doc: Any) -> str:
    """허가 문서(XML·표)를 줄 글로."""
    s = html.unescape(html.unescape(str(doc or "")))
    s = re.sub(r'<(?:DOC|SECTION|ARTICLE)\b[^>]*?title="([^"]*)"[^>]*>', r"\n\1\n", s)
    s = s.replace("<![CDATA[", "").replace("]]>", "")
    s = re.sub(r"</t[dh]>", " | ", s, flags=re.I)
    s = re.sub(r"</(?:PARAGRAPH|ARTICLE|SECTION|p|tr|div|li)>|<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return "\n".join(x for x in (re.sub(r"[ \t\xa0\u3000]+", " ", y).strip() for y in s.split("\n")) if x)


def efficacy(text: str, ch: int) -> dict[str, Any]:
    """그 장의 문구 꼴이고 증상이 모두 범위 안인가. out = 범위에 없는 낱말, short = 범위에 있는데 안 적힌 낱말."""
    s = re.sub(r"^\s*(?:효능\s*[·ㆍ・,]?\s*효과|주효능.?효과)\s*$", "", text, flags=re.M)
    while (t := re.sub(r"\([^()]*\)|\[[^\[\]]*\]", lambda m: m.group(0)[1:-1] if len(m.group(0)) > 30 or re.search(r"[,，、]", m.group(0)) else "", s)) != s:
        s = t
    s = re.sub(r"^\s*(?:\d+[.)]|[-○●•·※①-⑩])\s*", "", s, flags=re.M)
    must, frame = FRAME[ch]
    if not re.search(must, sp(s)):
        return {"ok": False, "form": False, "out": [], "short": []}
    words = [re.sub(r"[.\s:“”\"'~|]", "", x) for x in re.split(r"[,，、·ㆍ・/\n:()]| 및 | 또는 |또는 ", s)]
    got, out = set(), []
    for w in words:
        w = re.sub(frame, "", re.sub(r"[·ㆍ・]", "", w))
        w = re.sub(r"(?:의|시|시의|등|등의|및)$", "", w)
        if not w:
            continue
        (got.add(w) if w in SCOPE[ch].split() else out.append(w[:30]))
    return {"ok": not out and bool(got), "form": True, "out": out[:12], "short": [w for w in SCOPE[ch].split() if w not in got]}


# ── 용법·용량 ───────────────────────────────────────────────────────────────────────────────────────────
UNIT = r"(정|캡슐|캅셀|캎셀|포|병|팩|스틱|바이알|mL|ml|㎖|밀리리터)"
_N = r"(\d+(?:\.\d+)?)"
_AGE = re.compile(r"(?:만\s*)?\d+\s*(?:세|개월)|소아|어린이|유아|성인")
_ADULT = re.compile(r"성인|15\s*세\s*(?:이상|부터|~|∼|-)")
_SAME = {"캅셀": "캡슐", "캎셀": "캡슐", "병": "포", "팩": "포", "스틱": "포", "바이알": "포", "ml": "mL", "㎖": "mL", "밀리리터": "mL"}


def dose(text: str) -> dict[str, Any]:
    """성인 용법의 1회 양(여러 단위일 수 있다)과 1일 횟수. {'once': {단위: (최소, 최대)}, 'times': (최소, 최대)} 또는 {'line': 못 읽은 줄}."""
    flat = re.sub(r"\s+", " ", text.replace("\n", " ; "))
    flat = flat.replace("∼", "~").replace("～", "~").replace("－", "-")
    m = _ADULT.search(flat)
    seg = flat[m.start():] if m else flat
    if m:                                       # 성인 줄에서 더 어린 나이 줄이 나오기 전까지
        head = re.match(r"(?:성인|만|및|또는|이상|청소년|15|세|부터|[\s,()|:~;-])+", seg)
        k = head.end() if head else 0
        nxt = re.search(r"(?:만\s*)?(?:[1-9]|1[0-4])\s*세|소아|어린이|유아", seg[k:])
        seg = seg[:k + nxt.start()] if nxt else seg
    elif _AGE.search(flat):
        return {"line": flat[:160], "why": "성인 줄 없음"}
    rng = rf"{_N}(?:\s*[~-]\s*{_N})?"
    once: dict[str, tuple[float, float]] = {}
    m1 = re.search(rf"1\s*회\s*(?:에|량|용량)?\s*[:|]?\s*{rng}\s*{UNIT}(?:\s*\(\s*{_N}\s*{UNIT}\s*\))?", seg) or \
        re.search(rf"{rng}\s*{UNIT}\s*씩", seg) or re.search(rf"(?:\||이상)\s*{rng}\s*{UNIT}(?:\s*\(\s*{_N}\s*{UNIT}\s*\))?", seg)
    if m1:
        once[_SAME.get(m1[3], m1[3])] = (float(m1[1]), float(m1[2] or m1[1]))
        if m1.lastindex and m1.lastindex >= 5 and m1[4]:
            once.setdefault(_SAME.get(m1[5], m1[5]), (float(m1[4]), float(m1[4])))
    t = re.findall(r"(?:1\s*일|하루)(?:에)?\s*(?:최대)?\s*(\d)(?:\s*회)?(?:\s*[~-]\s*(\d))?\s*회", seg) or \
        re.findall(r"(?:1\s*일|하루)(?:에)?\s*(?:최대)?\s*(\d)(?:\s*회)?(?:\s*[~-]\s*(\d))?\s*회", flat) or re.findall(r"\|\s*(\d)(?:\s*[~-]\s*(\d))?\s*회", seg)
    if not once or not t:
        return {"line": seg[:160], "why": "1회 양을 못 읽음" if not once else "1일 횟수를 못 읽음"}
    nums = [int(x) for pair in t for x in pair if x]
    return {"once": once, "times": (min(nums), max(nums))}


def contents(raw: str) -> tuple[dict[str, float], dict[str, float], str]:
    """원료 칸 → ({성분: 양 mg}, {단위: 그 양이 든 크기}, 못 읽은 까닭)."""
    rows = re.findall(r"총량\s*:\s*(.*?)\|성분명\s*:\s*(.*?)\|분량\s*:\s*(.*?)\|단위\s*:\s*(.*?)\|", raw or "", re.S)
    amount: dict[str, float] = {}
    size: dict[str, float] = {}
    if len({sp(r[0]) for r in rows}) != 1:
        return {}, {}, "총량 칸이 하나가 아니다"
    for m in re.finditer(rf"{_N}\s*(정|캡슐|캅셀|포|병|mL|ml|밀리리터|g|그램)", rows[0][0]):
        size.setdefault({"그램": "g", **_SAME}.get(m[2], m[2]), float(m[1]))
    half = len(rows) // 2
    if len(rows) > 2 and len(rows) % 2 == 0 and rows[:half] == rows[half:]:      # 같은 목록을 두 번 적은 품목
        rows = rows[:half]
    for _, name, q, unit in rows:
        n, k = sp(name).lower(), {"밀리그램": 1, "그램": 1000, "마이크로그램": .001}.get(unit.strip())
        q = q.replace(",", "").strip()
        if n in amount or k is None or not re.fullmatch(r"\d*\.?\d+", q):
            return {}, {}, f"양을 못 읽음: {name[:20]}"
        amount[n] = float(q) * k
    return amount, size, ""


def amounts(ch: int, raw: str, ud: dict[str, Any], liquid: bool) -> dict[str, Any]:
    """{ok: True·False·None(못 읽음), bad: [벗어난 것], day: 하루 몇 단위}."""
    amount, size, why = contents(raw)
    table = {k.lower(): (k, *v) for k, v in TABLE[ch].items()}
    if not why and (miss := [n for n in amount if n not in table]):
        why = f"표에 없는 성분: {', '.join(miss)[:60]}"
    if why:
        return {"ok": None, "why": why}
    eps, bad = 1.0005, []
    if ch == 13:
        base = size.get("g") or size.get("mL")
        if not base:
            return {"ok": None, "why": "농도의 기준 양을 못 읽음"}
        pct = {n: a / 10 / base for n, a in amount.items()}
        for n, p in pct.items():
            name, _, top, low = table[n]
            if not low / eps <= p <= top * eps:
                bad.append(f"{name} {p:.3g}%(기준 {low}~{top}%)")
        both = [sum(p for n, p in pct.items() if table[n][1] == g) for g in ("I1", "I3")]
        if all(both) and sum(both) > 12 * eps:
            bad.append(f"Ⅰ란 1항+3항 {sum(both):.3g}%(12% 이하)")
        return {"ok": not bad, "bad": bad}
    if "once" not in ud:
        return {"ok": None, "why": ud.get("why", "용법을 못 읽음")}
    unit = next((u for u in ("정", "캡슐", "포", "mL") if u in ud["once"] and u in size), None)
    if not unit:
        return {"ok": None, "why": f"용법의 단위({'·'.join(ud['once'])})와 허가 총량의 단위({'·'.join(size)})가 다르다"}
    lo1, hi1 = (x / size[unit] for x in ud["once"][unit])
    lot, hit = ud["times"]
    once, day = {n: a * hi1 for n, a in amount.items()}, {n: a * hi1 * hit for n, a in amount.items()}
    groups: dict[str, list[str]] = collections.defaultdict(list)
    for n in amount:
        groups[table[n][1]].append(n)
    for n, d in day.items():
        name, g, top, low = table[n]
        if ch == 2:
            top1 = CH2_ONCE.get(name)
            low = None if g != "IV" else low
            share = {"I": .5 if len(groups["I"]) == 1 else .2, "III": .2}.get(g)
            if top1 and once[n] > top1 * eps or top1 and share and once[n] < top1 * share / eps or g == "V" and top and once[n] < top / 15 / eps:
                bad.append(f"{name} 1회 {once[n]:g}mg(1회 최대 {top1 or '-'})")
        if ch == 3:
            if g == "I":
                low = 600 if name == "아세트아미노펜" and len(groups["I"]) == 1 else top * (.5 if len(groups["I"]) == 1 else .2)  # type: ignore[operator]
            if g == "XII" and liquid:
                top = 120 if name != "벤조산나트륨카페인" else top
                if once[n] > 30 * eps:
                    bad.append(f"{name} 1회 {once[n]:g}mg(내용액제 30mg 이하)")
        if ch == 9:
            if g == "V" and groups["II1"]:
                top, low = top / 2, low                                                                                       # type: ignore[operator]
            if top and once[n] > top / (6 if liquid else 3) * eps:
                bad.append(f"{name} 1회 {once[n]:g}mg(1회 최대 {top / (6 if liquid else 3):g})")
        if top and d > top * eps or low and d < low / eps:
            bad.append(f"{name} 1일 {d:g}mg(기준 {low or 0:g}~{top or 0:g})")

    def ratio(g: str, base: dict[str, float], tops: dict[str, float]) -> float:
        return sum(base[n] / tops[table[n][0]] for n in groups[g])
    if len(groups["I"]) > 1:
        r = ratio("I", once, CH2_ONCE) if ch == 2 else ratio("I", day, {k: v[1] for k, v in TABLE[ch].items()})             # type: ignore[misc]
        if not .5 / eps <= r <= (1.5 if ch == 2 else 1) * eps:
            bad.append(f"Ⅰ항 합 {r:.2f}")
    if ch == 3 and groups["V1"] and groups["XII"] and (r := ratio("V1", day, {k: v[1] for k, v in CH3.items()}) + ratio("XII", day, {k: v[1] for k, v in CH3.items()})) > 1.5 * eps:  # type: ignore[misc]
        bad.append(f"Ⅴ-1항+Ⅻ항 합 {r:.2f}")
    if ch == 9 and (r := sum(ratio(g, day, {k: v[1] for k, v in CH9.items()}) for g in ("II1", "II2"))) > 2 * eps:            # type: ignore[misc]
        bad.append(f"Ⅱ란 합 {r:.2f}")
    return {"ok": not bad, "bad": bad, "day": [round(lo1 * lot * size[unit], 2), round(hi1 * hit * size[unit], 2), unit]}


# ── 새 주의사항 문장 ────────────────────────────────────────────────────────────────────────────────────
def cautions(nb: str, ch: int, names: set[str]) -> dict[str, str]:
    """{고친 줄: 있음 | 다른 말로 있음 | 옛 문장 | 없음}. 풀이 괄호('중증[심한 증상]')가 끼어도 같은 문장으로 본다."""
    s = sp(re.sub(r"\[[^\[\]]{1,20}\]|\((?:심한 ?증상|콩팥|신장)\)", "", nb))
    out = {}
    if ch in (2, 3) and names & {"아스피린", "아스피린알루미늄", "이부프로펜"}:
        out["DRESS"] = "있음" if re.search(r"호산구증가및전신증상동반약물반응\(DRESS\):?열,발진", s) else "다른 말로 있음" if re.search(r"DRESS|드레스증후군|호산구증가.{0,12}전신|전신.{0,6}호산구증가", s, re.I) else "없음"
    if ch in (3, 9) and "슈도에페드린염산염" in names:
        out["신장질환"] = "있음" if re.search(r"중증급성또는만성신장질환/신부전환자", s) else "다른 말로 있음" if re.search(r"중증.{0,8}(?:신장질환|신부전)", s) else "없음"
    if ch == 13:
        if "살리실산글리콜" in names:
            out["임부"] = "있음" if re.search(r"임부또는임신하고있을가능성", s) else "없음"
        out["넓은 부위"] = "있음" if re.search(r"과량이흡수될경우전신부작용", s) else "옛 문장" if re.search(r"흡수될경우중독증상.{0,20}넓은", s) else "없음"
    return out


def near(nb: str, words: str) -> list[str]:
    """그 말이 나오는 자리의 앞뒤 몇 글자(최대 3곳). 다르게 적은 문장을 '없음'으로 읽지 않았는지 보려는 것이다."""
    s = re.sub(r"\s+", " ", nb)
    return [s[max(0, m.start() - 25):m.end() + 35] for m in re.finditer(words, s)][:3]


NEAR = {"DRESS": r"호산구|DRESS|드레스", "신장질환": r"신장\s?(?:질환|애|장애)|신부전|신기능", "임부": r"임부|임신", "넓은 부위": r"넓은|광범위|과량이? 흡수|장기간"}


# 감기약은 이 성분이 없으면 그 증상을 적을 수 없다(제3장 2.(5))
NEED = {"콧물 코막힘 재채기": r"페니라민|카르비녹사민|트리펠레나민|트리프롤리딘|디펜히드라민|독실아민|메피라민|메퀴타진|슈도에페드린|페닐레프린",
        "기침": r"카르베타펜탄|티페피딘|덱스트로메토르판|클로페라스틴|알로클라미드|메틸에페드린|^에페드린|노스카핀",
        "가래": r"티페피딘|메틸에페드린|^에페드린|노스카핀|구아야콜|구아이페네신|브롬헥신|카르보시스테인|세라티오|세미알칼리"}


def unsupported(got: dict[str, Any], names: set[str]) -> list[str]:
    return [w for ws, need in NEED.items() if not any(re.search(need, n) for n in names) for w in ws.split() if got["ok"] and w not in got["short"]]


def judge(item: dict[str, Any], chapters: list[int]) -> dict[str, Any]:
    ee, ud, nb = (plain(item.get(k)) for k in ("EE_DOC_DATA", "UD_DOC_DATA", "NB_DOC_DATA"))
    raw, name = str(item.get("MATERIAL_NAME") or ""), str(item.get("ITEM_NAME") or "")
    d = dose(ud)
    liquid = bool(re.search(r"시럽|액|현탁", name)) and not re.search(r"캡슐|정$|정\(", name)
    names = {sp(n) for n in re.findall(r"성분명\s*:\s*(.*?)\|", raw)}
    by = {}
    for c in chapters:
        e, q = efficacy(ee, c), cautions(nb, c, names)
        if c == 3 and (extra := unsupported(e, names)):
            e.update(ok=False, out=[f"{w}(해당 성분 없음)" for w in extra])
        by[str(c)] = {"efficacy": e, "amount": amounts(c, raw, d, liquid), "caution": q, "near": {k: near(nb, NEAR[k]) for k in q}}
    return {"name": name, "firm": item.get("ENTP_NAME"), "status": item.get("CANCEL_NAME"), "changed": str(item.get("CHANGE_DATE") or ""),
            "read": [bool(ee), bool(ud), bool(nb)], "dose": d,
            "by": by}


def run(targets: dict[str, dict[str, list[int]]], key: str, *, fetch=permit.fetch_all, get_json=None, sleep=time.sleep, delay: float = 2) -> dict[str, Any]:
    out: dict[str, Any] = {"items": {}, "missing": [], "failed": []}
    for no, (firm, want) in enumerate(targets.items(), 1):
        got: dict[str, Any] = {}

        def page(_no: int, items: list[dict[str, Any]], _total: int) -> None:
            for it in items:
                seq = str(it.get("ITEM_SEQ") or "")
                if seq in want:                                                        # noqa: B023
                    got[seq] = judge(it, want[seq])                                    # noqa: B023
        try:
            fetch(key, extra={"entp_name": firm}, start_page=1, max_pages=20, on_page=page, sleep=sleep, delay=delay,
                  get_json=get_json or permit.http_get_json)
        except (permit.PermitApiError, permit.SyncIncomplete) as e:
            out["failed"].append({"firm": firm, "why": str(e)[:120], "n": len(want)})
        out["items"].update(got)
        out["missing"] += [s for s in want if s not in got]
        print(f"{no}/{len(targets)} 업체: 찾은 품목 {len(got)}/{len(want)}", flush=True)
        sleep(delay)
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True)
    ap.add_argument("--delay", type=float, default=2)
    a = ap.parse_args(argv)
    key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
    if not key:
        print("DATA_GO_KR_SERVICE_KEY 없음", file=sys.stderr)
        return 2
    res = run(json.loads(TARGETS.read_text(encoding="utf-8")), key, delay=a.delay)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    n = collections.Counter()
    for it in res["items"].values():
        for v in it["by"].values():
            n[f"효능 {'맞음' if v['efficacy']['ok'] else '다름'} / 용량 { {True: '맞음', False: '벗어남', None: '못 읽음'}[v['amount']['ok']] }"] += 1
    print(json.dumps({"mode": "otc", "ok": not res["failed"], "received": len(res["items"]), "missing_items": len(res["missing"]), "buckets": n}, ensure_ascii=False, indent=2))
    return 2 if res["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
