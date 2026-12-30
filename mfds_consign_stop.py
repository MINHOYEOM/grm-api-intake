#!/usr/bin/env python3
"""제조를 맡은 업체(위탁 제조소)가 받은 처분에서 제조가 멈추는 범위와 기간을 읽는다(순수 함수, 외부 호출 없음). 238.

쓰는 곳: link_mfds_signal_products.py 가 매일 수집 뒤 모든 행정처분을 읽어 표 mfds_signal_stop 을 통째로 바꾼다.
제품에 잇는 일은 SQL(member_consign_links)이 한다. 허가 자료의 위탁제조업체 이름과 업체 키 전체가 같고 제형이 같은 제품만이다.

읽는 것: 해당 제형 제조업무정지 · 전 제조업무정지 · GMP 적합판정 취소 · 제조업 허가취소 · 제조소 폐쇄.
읽지 않는 것: 품목만 정지(그 품목은 223 이 잇는다), 수입·판매업무정지, 과징금으로 갈음한 것, 임상·마약류.
제형 이름이나 기간을 읽지 못하면 짐작하지 않고 unread 에 까닭을 남긴다. 회원에게 나가지 않고 확인할 글 이슈로 간다(product_change_auto.py).

제형 이름 → mfds_item_form(236)의 코드. near 는 그 제형 이름에 드는지 처분문만으로 정할 수 없는 가까운 제형이다(정제와 서방정 등).
  near 에 걸린 제품은 화면에 내지 않고 실행 기록에 건수로만 남긴다.
한계: 허가 자료는 지금 것뿐이라 처분 때의 위탁 관계와 다를 수 있다. 제조소가 여럿인 제품은 어느 곳에서 만들었는지 모른다.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from typing import Any

from grm_mfds_signal_products import quoted_names

SOLID_TAB = ("tab", "sr-tab", "ec-tab", "odt", "chew", "eff", "disp-tab")
SOLID_CAP = ("cap", "softcap", "sr-cap", "ec-cap")
# 이름: (같은 제형, 가까운 제형, 영문)
FORMS: dict[str, tuple[tuple[str, ...], tuple[str, ...], str]] = {
    "정제": (("tab",), SOLID_TAB[1:], "tablets"),
    "장용성필름코팅정": (("ec-tab",), (), "enteric film-coated tablets"),
    "장용정": (("ec-tab",), (), "enteric-coated tablets"),
    "서방정": (("sr-tab",), (), "extended-release tablets"),
    "캡슐제": (("cap",), SOLID_CAP[1:], "capsules"),
    "경질캡슐제": (("cap",), SOLID_CAP[1:], "hard capsules"),
    "연질캡슐제": (("softcap",), ("cap",), "soft capsules"),
    "내용고형제": (SOLID_TAB + SOLID_CAP + ("gran", "fgran", "pill"), ("pow", "susp-gran", "susp-pow", "drysyr"), "oral solids"),
    "과립제": (("gran",), ("fgran", "susp-gran"), "granules"),
    "산제": (("pow",), ("fgran", "susp-pow"), "powders"),
    "환제": (("pill",), (), "pills"),
    "시럽제": (("syrup",), ("drysyr", "susp", "elixir", "oral-sol"), "syrups"),
    "시럽제(액상)": (("syrup",), ("susp", "elixir", "oral-sol"), "syrups"),
    "시럽제(고형)": (("drysyr",), ("susp-pow", "susp-gran"), "dry syrups"),
    "건조시럽제": (("drysyr",), ("susp-pow", "susp-gran"), "dry syrups"),
    "현탁제": (("susp",), ("syrup", "eye-susp"), "suspensions"),
    "주사제": (("inj",), (), "injections"),
    "점안제": (("eye", "eye-susp"), ("eye-gel",), "eye drops"),
    "점안액제": (("eye",), ("eye-susp", "eye-gel"), "eye drops"),
    "안연고제": (("eye-oint",), (), "eye ointments"),
    "점이제": (("ear",), (), "ear drops"),
    "점비제": (("nasal-sol", "nasal-spray"), ("nasal-semi",), "nasal preparations"),
    "경구용액제": (("oral-sol",), ("syrup", "elixir"), "oral solutions"),
    "점비액제": (("nasal-sol", "nasal-spray"), (), "nasal solutions"),
    "연고제": (("oint",), ("eye-oint",), "ointments"),
    "크림제": (("cream",), (), "creams"),
    "겔제": (("gel",), (), "gels"),
    "로션제": (("lotion",), (), "lotions"),
    "좌제": (("supp",), ("vag-supp",), "suppositories"),
    "첩부제": (("plaster",), ("patch", "cata"), "plasters and patches"),
    "카타플라스마제": (("cata",), (), "cataplasms"),
}

WIDE = {"dosage_form", "firm", "gmp_cert", "other"}   # grm_mfds_signal_products.scopes_of 의 이름

_DAY = r"(20\d\d)\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?"
_RANGE = re.compile(_DAY + r"\s*~\s*(?:(20\d\d)\s*\.\s*)?(\d{1,2})\s*\.\s*(\d{1,2})")
_ONE = re.compile(_DAY)
_STOP = r"제조\s*업무\s*정지"
_FORM_NAMES = (re.compile(r"(?:해당|대상)\s*제형\s*\(((?:[^()\n]|\([^()\n]*\))+)\)"),
               re.compile(r"(?:\(\s*(?:대상|해당)\s*제형\s*\)|(?:해당|대상)\s*제형\s*[:：])\s*([^\n]+)"),
               re.compile(_STOP + r"[^\n]*?\)\s*[:：]\s*([^\n]+)"))


def _iso(y: str, m: str, d: str) -> str:
    try:
        return dt.date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return ""


def _range(text: str) -> tuple[str, str]:
    m = _RANGE.search(text)
    if not m:
        return "", ""
    a, b = _iso(m[1], m[2], m[3]), _iso(m[4] or m[1], m[5], m[6])
    return (a, b) if a and b and a <= b else ("", "")


def segments(text: str) -> list[str]:
    """처분 하나씩. 머리표(○·①·가.·<…>)로 시작하는 줄에서 끊고, 이어지는 설명(*·-)은 앞 처분에 둔다."""
    out: list[str] = []
    for line in text.split("\n"):
        if out and line.strip() and not re.match(r"\s*(?:[○ㅇ◯□■<]|\d{1,2}\s*[.)]\s*\D|[가-하]\s*\.\s)", line):
            out[-1] += "\n" + line
        elif line.strip():
            out.append(line)
    return out


def _forms(seg: str) -> list[str]:
    for pattern in _FORM_NAMES:
        got = [re.sub(r"\s+", "", x).strip(".*-") for m in pattern.finditer(seg) for x in re.split(r"[,、](?![^()]*\))|\s및\s", m.group(1))]
        if any(got):
            return list(dict.fromkeys(x for x in got if x))
    return []


def _row(label: str, label_en: str, start: str, end: str, names: list[str] | None, unread: str = "") -> dict[str, Any]:
    codes = near = None
    if names is not None:
        bad = [n for n in names if n not in FORMS]
        if not names:
            unread = unread or "제형 이름을 읽지 못했다"
        elif bad:
            unread = unread or "모르는 제형 이름: " + ", ".join(bad)[:80]
        codes = sorted({c for n in names if n in FORMS for c in FORMS[n][0]})
        near = sorted({c for n in names if n in FORMS for c in FORMS[n][1]} - set(codes))
        en = ", ".join(FORMS[n][2] for n in names if n in FORMS)
        label, label_en = label.replace("{f}", ", ".join(names)), label_en + (f" ({en})" if en else "")
    return {"label": label.strip(), "label_en": label_en, "stop_from": start or None, "stop_to": end or None,
            "forms": codes, "near": near, "unread": unread or None}


def read(disposition: str) -> list[dict[str, Any]]:
    """처분문(ADM_DISPS_NAME) → 제조가 멈추는 처분들. 해당하는 것이 없으면 빈 목록."""
    # ①②…는 NFKC 에서 그냥 숫자가 되어 머리표인지 알 수 없다 — 먼저 ○ 로 바꾼다
    text = unicodedata.normalize("NFKC", re.sub("[①-⑳]", "○", disposition or "")).replace("∼", "~")
    if "임상시험" in text or re.search(r"\(\s*마약류", text):
        return []
    out = []
    for seg in segments(text):
        head = seg.split("\n")[0]
        if "과징금" in seg:
            continue
        a, b = _range(seg)
        day = _ONE.search(seg)
        one = _iso(day[1], day[2], day[3]) if day else ""
        if re.search(r"적합\s*판정.{0,60}취소", seg, re.S):
            m = re.search(r"적합\s*판정\s*\(([^()\n]+)\)", seg)
            what = re.sub(r"\s+", "", m.group(1)) if m else ""
            if what in FORMS:
                out.append(_row("GMP 적합판정({f}) 취소", "GMP certificate revoked", one, "", [what], "" if one else "취소일을 읽지 못했다"))
            else:                                    # 합성·무균 같은 원료 제조방법이거나 범위가 따로 적힌 것
                out.append({**_row("GMP 적합판정 취소", "GMP certificate revoked", one, "", None),
                            "unread": "적합판정 취소의 제형을 읽지 못했다" + (f": {what[:40]}" if what else "")})
        elif re.search(r"제조업\s*허가\s*취소|제조소\s*폐쇄", seg):
            closed = "폐쇄" in head
            out.append(_row("제조소 폐쇄" if closed else "제조업 허가취소", "Manufacturing site closed" if closed else "Manufacturing licence revoked",
                            one, "", None, "" if one else "취소일을 읽지 못했다"))
        elif re.search(r"(?:^|[\s○])전\s*(?:\(全\))?\s*" + _STOP, seg):
            out.append(_row("전 제조업무정지", "All manufacturing suspended", a, b, None, "" if a else "기간을 읽지 못했다"))
        elif re.search(r"제형", seg) and re.search(_STOP, seg):
            out.append(_row("{f} 제조업무정지", "Manufacturing suspended", a, b, _forms(seg), "" if a else "기간을 읽지 못했다"))
    return out


def rows(raw_signal_id: str, raw: dict[str, Any], scopes: "list[str] | None" = None) -> list[dict[str, Any]]:
    """raw_signals 한 줄(행정처분) → 표 mfds_signal_stop 의 줄들.
    scopes 는 223 의 범위(gsp.extract). 품목을 넘는 제조 처분이라는데 여기서 하나도 못 읽었으면 unread 한 줄을 남긴다."""
    firm, text = str(raw.get("ENTP_NAME") or "").strip(), str(raw.get("ADM_DISPS_NAME") or "")
    if not firm:
        return []
    got = read(text)
    if not got and WIDE & set(scopes or []) and re.search(r"제조(?!번호)|폐쇄", text) and "과징금" not in text:
        got = [{**_row("처분", "Administrative action", "", "", None), "unread": "제조가 멈추는 범위를 읽지 못했다"}]
    # 사유에 적힌 제품 이름은 제형보다 먼저 본다(240). 240 앞의 함수는 이 칸을 읽지 않고 지나간다
    names = quoted_names(str(raw.get("EXPOSE_CONT") or "")) if got else []
    return [{"raw_signal_id": raw_signal_id, "ordinal": i, "firm_name": firm, **r, "names": names} for i, r in enumerate(got, 1)]
