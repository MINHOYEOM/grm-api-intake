#!/usr/bin/env python3
"""회원 시그널이 회사마다 몇 건 나올지 센다 — 저장하지 않는 세기 도구(229 거르는 기준을 정하려고).

`python mfds_permit_sync.py --mode volume` 이 부른다(GitHub 실행 전용 — 허가 자료 전체 받기가 이 PC 에서는 금지).
  1. 식약처 허가 자료 전체를 받는다(222 저장층에 쓰지 않는다 — 받은 줄은 메모리에만).
  2. raw_signals 의 식약처 회수·행정처분·GMP 실사(최근 --days 일)를 PostgREST GET 으로 읽는다. 쓰는 함수·rpc 는 부르지 않는다.
  3. 회사(업체 이름 키)마다 갈래별 시그널 수를 세고, 크기 칸으로 묶어 숫자만 낸다.

세는 갈래(근거를 한 줄로 댈 수 있는 것만 — 짐작해 채우지 않는다)
  direct            그 회사 제품의 회수·처분(품목코드·같은 업체 제품 이름 전체 일치), 그 회사가 받은 회사·제형 범위 처분, 그 회사 제조소 실사
  same_form         다른 회사 제품 회수 가운데 주성분 묶음이 같고 제형도 같은 것
  same_form_unknown 주성분 묶음은 같은데 어느 한쪽의 제형을 제품명으로 알 수 없는 것
  same_ingr_only    주성분 묶음은 같고 제형이 다른 것
  case_form_action  다른 회사의 '해당 제형' 처분 가운데 그 제형을 이 회사도 만드는 것
  case_item_action  다른 회사의 품목 처분 가운데 처분 품목의 제형을 이 회사도 만드는 것(주성분은 보지 않는다)
  case_ingr_form_action  다른 회사의 품목 처분 가운데 처분 품목과 주성분 묶음·제형이 모두 같은 제품이 이 회사에 있는 것
  case_ingr_form_unknown 위와 주성분 묶음은 같은데 어느 한쪽의 제형을 제품명으로 알 수 없는 것
  case_type_inspect 다른 회사 실사(지적 있음) 가운데 제조 형태(완제·원료)가 같은 것
화면 기본안(12-29 티로 기준) = direct + same_form + same_form_unknown + case_ingr_form_action + case_ingr_form_unknown.
  제형을 모르는 것은 '주성분이 같은 제품'으로 넣는다. 성분만 같고 제형이 다른 것·제형만 같은 처분·같은 제조 형태 실사는 뺀다.
옛 기본안(view_prev = direct + same_form + case_form_action + case_item_action)도 함께 내 견준다.

남기는 것: 크기 칸, 회사 수, 갈래마다 가운데값·상위 10%·최댓값·0건 비율, 빠진 수(modality 빈 줄·허가 자료에 없는 품목).
남기지 않는 것: 업체 이름·키·허가번호·사업자번호·품목명·원자료 응답. 오류가 나도 예외 이름만 찍는다. 파일을 쓰지 않는다.
"""
from __future__ import annotations

import json
import re
import statistics
import unicodedata
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Callable, Iterable

import grm_ingredient_match as gim
import grm_mfds_signal_products as gsp
import mfds_reeval as rv

KINDS = ("recall-quality", "admin-action", "gmp-inspection")
CATS = ("direct", "same_form", "same_form_unknown", "same_ingr_only",
        "case_form_action", "case_item_action", "case_ingr_form_action", "case_ingr_form_unknown",
        "case_type_inspect")
DEFAULT_VIEW = ("direct", "same_form", "same_form_unknown", "case_ingr_form_action", "case_ingr_form_unknown")
PREV_VIEW = ("direct", "same_form", "case_form_action", "case_item_action")
VIEWS = {"view_default": DEFAULT_VIEW, "view_prev": PREV_VIEW}
BUCKETS = ("≤10", "11–50", "51–200", "201–499", "≥500", "원료")
PERMIT_FIELDS = ("item_seq", "item_name", "entp_name", "entp_no", "cancel_name", "make_material_flag", "main_ingr_raw")

# 허가 자료에 없는 회수·처분 업체의 까닭. 앞의 것이 먼저다(한 업체에 하나). 글 판정은 원문 처분명·공개 내용·법 조항·
# 회수 제품명·사유의 낱말만 본다 — 업체 이름은 보지 않는다. 숫자만 내보낸다.
OUTSIDE_REASONS = ("name_differs", "herbal", "quasi_drug", "api", "medical_gas", "closed", "narcotic", "unknown")
_OUTSIDE_WORDS = (
    ("closed", re.compile(r"폐업|양도|업\s*(?:허가|등록|신고)(?:를|을)?\s*취소")),
    ("medical_gas", re.compile(r"고압\s*가스|의료용\s*(?:가스|산소|질소|아산화질소|이산화탄소)|액화\s*산소")),
    ("api", re.compile(r"원료\s*의약품|원료약|DMF|\d{8}-\d{2,3}-[A-Z]-")),
    ("herbal", re.compile(r"한약|생약")),
    ("quasi_drug", re.compile(r"의약외품|치약|가글|구중청량|마스크|생리대|소독|살균|탈모|염모|붕대|거즈|반창고")),
)
_GUBUN_REASON = {"한약(생약)제제등": "herbal", "의약외품": "quasi_drug", "마약류": "narcotic"}
_LEGAL_WORDS = re.compile(r"농업회사법인|영농조합법인|협동조합|합자회사|합명회사|\(합\)|\(유\)|\(재\)|\(사\)")


def loose_firm_key(name: str) -> str:
    """firm_key 에서 법인꼴 낱말·기호까지 뗀 것. 표기 차이로 못 만난 곳을 세는 데만 쓴다(잇기에는 쓰지 않는다)."""
    k = _LEGAL_WORDS.sub("", gsp.firm_key(name))
    return re.sub(r"[^0-9a-z가-힣]", "", k)
SIGNAL_SELECT = "raw_signal_id,source_kind,firm_name,published_date,raw_json,row_json"

# 회원 화면 member-company-data.js 의 DOSE(제품명 끝말 → 대한민국약전 제제총칙 이름)와 같은 순서·규칙.
# 위에서부터 먼저 맞는 것을 쓴다. 이름이 빈 줄은 뜻이 갈리는 말 — 걸리면 아래로 내려가지 않고 모르는 제형("").
_DOSE = [
    ("흡입[가-힣]*", "흡입제"),
    ("점안[가-힣]*겔", ""),
    ("점안[가-힣]*", "점안제"),
    ("안연고", "안연고제"),
    ("점이[가-힣]*", "점이제"),
    ("(?:나잘|비강)[가-힣]*(?:연고|크림|겔)", ""),
    ("점비[가-힣]*|(?:나잘|비강)[가-힣]*(?:스프레이|분무)액?|(?:나잘|비강)액", "점비제"),
    ("투석[가-힣]*", "투석제"),
    ("관류[가-힣]*", "관류제"),
    ("관장액?", "관장제"),
    ("외용[가-힣]*에어로[솔졸]", "에어로솔제"),
    ("스프레이액?|에어로[솔졸]|수액|유액|소프트겔", ""),
    ("현탁액", "현탁제"),
    ("시럽", "시럽제"),
    ("엘릭서", "엘릭서제"),
    ("주사액|주사|주|프리필드[가-힣]*", "주사제"),
    ("캡슐|캅셀|캅슐", "캡슐제"),
    ("연고", "연고제"),
    ("크림", "크림제"),
    ("로션", "로션제"),
    ("리니멘트", "리니멘트제"),
    ("겔", "겔제"),
    ("과립", "과립제"),
    ("엑스산|외용산|산제", "산제"),
    ("유동엑스", "유동엑스제"),
    ("연조엑스|건조엑스", "엑스제"),
    ("팅크|틴크", "틴크제"),
    ("환", "환제"),
    ("트로키", "트로키제"),
    ("껌", "껌제"),
    ("구강[가-힣]*필름", "구강용해필름"),
    ("좌제|좌약", "좌제"),
    ("패취|패치|첩부제|플라스타|플라스터|카타플라스마", "첩부제"),
    ("정", "정제"),
    ("액", "액제"),
]
# 처분문의 제형 이름(다른 이름 → 위 표의 이름). 화면 FORM 과 같다.
_FORM = {
    "외용액제": "액제",
    "내용액제": "액제",
    "경구용액제": "액제",
    "구강용액제": "액제",
    "가글제": "액제",
    "경질캡슐제": "캡슐제",
    "연질캡슐제": "캡슐제",
    "건조시럽제": "시럽제",
    "시럽용제": "시럽제",
    "카타플라스마제": "첩부제",
    "경피흡수제": "첩부제",
    "패취제": "첩부제",
    "패치제": "첩부제",
    "경고제": "첩부제",
    "점안액": "점안제",
    "점안현탁제": "점안제",
    "점비액제": "점비제",
    "점비분말제": "점비제",
    "흡입분말제": "흡입제",
    "흡입액제": "흡입제",
    "흡입에어로솔제": "흡입제",
    "복막투석제": "투석제",
    "혈액투석제": "투석제",
    "외용산제": "산제",
    "외용에어로솔제": "에어로솔제",
    "질용좌제": "좌제",
    "동결건조주사제": "주사제",
    "분말주사제": "주사제",
    "수액제": "주사제",
    "연조엑스제": "엑스제",
    "건조엑스제": "엑스제",
    "팅크제": "틴크제",
}
_DOSE_NAMES = frozenset(k for _, k in _DOSE if k)
_DOSE_RE = [(re.compile(f"(?:{p})(?=[\\d\\s]|$)"), name) for p, name in _DOSE]


def dose(name: str | None) -> str:
    """제품명 → 제형 이름(모르면 "")."""
    n = re.sub(r"\([^()]*\)", " ", unicodedata.normalize("NFKC", " ".join((name or "").split()))).strip()
    for rx, d in _DOSE_RE:
        if rx.search(n):
            return d
    return ""


def form_dose(text: str | None) -> str:
    """처분 원문의 제형 이름 → 표의 이름. FORM(다른 이름)을 먼저, 다음에 DOSE 의 이름과 견준다. 둘 다 아니면 ""(제형으로 빼지 않는다)."""
    t = "".join(unicodedata.normalize("NFKC", text or "").split())
    if t in _FORM:
        return _FORM[t]
    return t if t and t in _DOSE_NAMES else ""


def _material(flag: str | None) -> bool:
    return "원료" in (flag or "")


def bucket_of(active: int, material_share: float) -> str:
    if material_share > 0.5:
        return "원료"
    if active <= 10:
        return "≤10"
    if active <= 50:
        return "11–50"
    if active <= 200:
        return "51–200"
    if active < 500:
        return "201–499"
    return "≥500"


def _stats(values: list[int]) -> dict[str, Any]:
    if not values:
        return {"median": None, "p90": None, "max": None, "zero_ratio": None}
    s = sorted(values)
    p90 = s[max(0, -(-len(s) * 9 // 10) - 1)]     # 가장 가까운 순위
    return {"median": statistics.median(s), "p90": p90, "max": s[-1],
            "zero_ratio": round(sum(1 for v in s if v == 0) / len(s), 3)}


class _Firm:
    __slots__ = ("active", "material", "doses", "types")

    def __init__(self) -> None:
        self.active = 0
        self.material = 0
        self.doses: set[str] = set()
        self.types: set[str] = set()        # 완제·원료


def count(permits: Iterable[dict[str, Any]], signals: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """순수 함수: 허가 줄·시그널 줄 → 크기 칸별 숫자. 회사·제품을 가리키는 값은 돌려주지 않는다."""
    firms: dict[str, _Firm] = defaultdict(_Firm)
    item: dict[str, tuple[str, str, frozenset[str]]] = {}    # 품목코드 → (회사 키, 제형, 주성분 묶음)
    by_ingr: dict[frozenset[str], list[tuple[str, str]]] = defaultdict(list)
    index_rows: list[gsp.Permit] = []
    permit_nos: set[str] = set()
    permit_loose: set[str] = set()
    flags: dict[str, dict[str, int]] = {"all": defaultdict(int), "active": defaultdict(int)}
    for p in permits:
        flag = (p.get("make_material_flag") or "").strip() or "(빈 값)"
        flags["all"][flag] += 1
        if (p.get("cancel_name") or "") == "정상":
            flags["active"][flag] += 1
        fk = gsp.firm_key(p.get("entp_name") or "")
        if not fk or not p.get("item_seq"):
            continue
        f = firms[fk]
        d = dose(p.get("item_name"))
        mat = _material(p.get("make_material_flag"))
        if (p.get("cancel_name") or "") == "정상":
            f.active += 1
            f.material += mat
            if d:
                f.doses.add(d)
            f.types.add("원료" if mat else "완제")
        ingr = frozenset(i.base for i in gim.parse(p.get("main_ingr_raw")) if i.base)
        item[p["item_seq"]] = (fk, d, ingr)
        if ingr and (p.get("cancel_name") or "") == "정상":
            by_ingr[ingr].append((fk, d))
        index_rows.append(gsp.Permit(p["item_seq"], p.get("item_name") or "", p.get("entp_name") or ""))
        if p.get("entp_no"):
            permit_nos.add(str(p["entp_no"]).strip())
        permit_loose.add(loose_firm_key(p.get("entp_name") or ""))
    index = gsp.PermitIndex(index_rows)

    hits: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    skipped = {"modality_blank": 0, "item_not_in_permits": 0, "recall_ingr_unknown": 0, "no_firm": 0,
               "inspect_no_finding": 0}
    seen = {k: 0 for k in KINDS}
    # 허가 자료에 없는 품목코드(서로 다른 코드 단위): 수집 때 조회한 품목구분 · 같은 업체에 같은 이름 허가가 있는지 · 코드의 연도
    missing: dict[str, dict[str, Any]] = {}
    form_actions = {"scope_dosage_form": 0, "forms_named": 0, "forms_mapped": 0, "forms_unmapped": 0}
    signal_firms: set[str] = set()       # 회수·처분을 받은 업체 키(수만 내보낸다)
    # 식약처 실사: 제조소명 업체 키가 허가 회사 키와 글자까지 같을 때만 잇는다고 볼 때의 수(이름은 내보내지 않는다)
    insp = {"docs": 0, "hangul_docs": 0, "latin_docs": 0, "linked_docs": 0}
    insp_linked: set[str] = set()
    insp_unlinked: set[str] = set()
    # 허가 자료에 없는 업체를 가르는 근거(업체 키 → 업체 허가번호·품목코드·품목구분·글 낱말 판정). 밖으로 내보내지 않는다.
    evidence: dict[str, dict[str, set[str]]] = defaultdict(lambda: {"nos": set(), "codes": set(), "reasons": set(), "keys": set()})
    for s in signals:
        kind = s.get("source_kind")
        if kind not in KINDS:
            continue
        seen[kind] += 1
        sid = s.get("raw_signal_id") or ""
        raw = _json(s.get("raw_json"))
        row = _json(s.get("row_json"))
        if not (row.get("modality") or "").strip():
            skipped["modality_blank"] += 1          # 셀 뿐, 짐작해 채우지 않는다(갈래 판정에 modality 를 쓰지 않는다)
        if kind == "gmp-inspection":
            fk = gsp.firm_key(raw.get("manufacturer") or s.get("firm_name") or "")
            if fk in firms:
                hits[fk]["direct"].add(sid)
            insp["docs"] += 1
            if re.search("[가-힣]", raw.get("manufacturer") or s.get("firm_name") or ""):
                insp["hangul_docs"] += 1
                if fk in firms:
                    insp["linked_docs"] += 1
                    insp_linked.add(fk)
                elif fk:
                    insp_unlinked.add(fk)
            else:
                insp["latin_docs"] += 1      # 영문 제조소명: 확인된 짝이 없으면 잇지 않는다
            if raw.get("attachment_deficiency_assessment") != "present":
                skipped["inspect_no_finding"] += 1
                continue
            pt = raw.get("product_type") or ""
            want = {t for t in ("완제", "원료") if t in pt}
            for other, f in firms.items():
                if other != fk and want & f.types:
                    hits[other]["case_type_inspect"].add(sid)
            continue

        found = gsp.link(gsp.extract(kind, raw), index)
        own_fk = gsp.firm_key(raw.get("ENTRPS") or raw.get("ENTP_NAME") or s.get("firm_name") or "")
        if not own_fk:
            skipped["no_firm"] += 1
        else:
            signal_firms.add(own_fk)
            ev = evidence[own_fk]
            ev["keys"].add(loose_firm_key(raw.get("ENTRPS") or raw.get("ENTP_NAME") or s.get("firm_name") or ""))
            if raw.get("ENTP_NO"):
                ev["nos"].add(str(raw["ENTP_NO"]).strip())
            ev["codes"].update(gsp.split_item_seqs(str(raw.get("ITEM_SEQ") or "")))
            if raw.get("mfds_gubun_lookup") == "ok" and _GUBUN_REASON.get(str(raw.get("mfds_item_gubun") or "")):
                ev["reasons"].add("gubun:" + _GUBUN_REASON[str(raw["mfds_item_gubun"])])
            text = " ".join(str(raw.get(k) or "") for k in ("ADM_DISPS_NAME", "EXPOSE_CONT", "BEF_APPLY_LAW", "PRDUCT", "RTRVL_RESN"))
            for reason, rx in _OUTSIDE_WORDS:
                if rx.search(text):
                    ev["reasons"].add(reason)
        linked = [lk.item_seq for lk in found.links if lk.item_seq]
        first_seq = (gsp.split_item_seqs(str(raw.get("ITEM_SEQ") or "")) or [""])[0]
        for lk in found.links:
            seq = lk.item_seq
            if not seq:
                continue
            if seq in item:
                hits[item[seq][0]]["direct"].add(sid)
                continue
            skipped["item_not_in_permits"] += 1
            m = missing.setdefault(seq, {"gubun": "", "renamed": False, "kinds": set()})
            m["kinds"].add(kind)
            if seq == first_seq and raw.get("mfds_gubun_lookup") == "ok" and raw.get("mfds_item_gubun"):
                m["gubun"] = str(raw["mfds_item_gubun"])
            if lk.mention.text and index.find(gsp.Mention(lk.mention.text, lk.mention.firm))[0]:
                m["renamed"] = True
        if kind == "recall-quality" and own_fk in firms and not any(q in item for q in linked):
            hits[own_fk]["direct"].add(sid)          # 그 회사가 회수했으나 제품을 잇지 못한 줄
        if kind == "admin-action" and own_fk in firms and set(found.scopes) & {gsp.SCOPE_FIRM, gsp.SCOPE_GMP_CERT, gsp.SCOPE_FORM}:
            hits[own_fk]["direct"].add(sid)
        owners = {item[q][0] for q in linked if q in item} | ({own_fk} if own_fk else set())

        if kind == "recall-quality":
            for seq in linked:
                if seq not in item:
                    continue
                _, rd, ringr = item[seq]
                if not ringr:
                    skipped["recall_ingr_unknown"] += 1
                    continue
                best: dict[str, str] = {}
                for fk, d in by_ingr.get(ringr, ()):
                    if fk in owners:
                        continue
                    cat = "same_form" if (d and rd and d == rd) else ("same_form_unknown" if not (d and rd) else "same_ingr_only")
                    if _rank(cat) < _rank(best.get(fk, "")):
                        best[fk] = cat
                for fk, cat in best.items():
                    hits[fk][cat].add(sid)
        else:
            forms = {form_dose(x) for x in found.forms} - {""}
            if gsp.SCOPE_FORM in found.scopes:
                form_actions["scope_dosage_form"] += 1
                form_actions["forms_named"] += bool(found.forms)
                form_actions["forms_mapped"] += bool(forms)
                # 원문 글은 찍지 않는다(제형 칸에 제품명이 섞여 올 수 있다) — 맞추지 못한 수만
                form_actions["forms_unmapped"] += sum(1 for x in found.forms if not form_dose(x))
            item_forms = {item[q][1] for q in linked if q in item and item[q][1]}
            for other, f in firms.items():
                if other in owners:
                    continue
                if gsp.SCOPE_FORM in found.scopes and forms & f.doses:
                    hits[other]["case_form_action"].add(sid)
                elif item_forms & f.doses:
                    hits[other]["case_item_action"].add(sid)
            # 처분 품목과 주성분 묶음까지 같은 제품을 가진 다른 회사(회수의 same_form 과 같은 규칙)
            best_a: dict[str, str] = {}
            for seq in linked:
                if seq not in item or not item[seq][2]:
                    continue
                _, ad, aingr = item[seq]
                for fk, d in by_ingr.get(aingr, ()):
                    if fk in owners:
                        continue
                    if d and ad and d == ad:
                        cat = "case_ingr_form_action"
                    elif not (d and ad):
                        cat = "case_ingr_form_unknown"
                    else:
                        continue
                    if _rank(cat) < _rank(best_a.get(fk, "")):
                        best_a[fk] = cat
            for fk, cat in best_a.items():
                hits[fk][cat].add(sid)

    per_bucket: dict[str, list[dict[str, int]]] = {b: [] for b in BUCKETS}
    no_active = 0
    for fk, f in firms.items():
        if not f.active:
            no_active += 1
            continue
        h = hits.get(fk, {})
        n = {c: len(h.get(c, ())) for c in CATS}
        for v, cats in VIEWS.items():
            n[v] = len(set().union(*(h.get(c, set()) for c in cats)))
        per_bucket[bucket_of(f.active, f.material / f.active)].append(n)
    out = {"buckets": {}, "firms_without_active_items": no_active, "signals_read": seen, "skipped": skipped}
    out["inspections"] = {**insp, "linked_firms": len(insp_linked), "unlinked_sites": len(insp_unlinked),
                          "unlinked_sites_in_signal_firms": len(insp_unlinked & signal_firms)}
    # 회수·처분 업체 가운데 허가 자료(완제·원료 의약품)에 없는 곳 = 회사 찾기·등록에 안 나오는 곳. 유효 품목이 없는 곳은 따로.
    out["signal_firms"] = {"distinct": len(signal_firms),
                           "not_in_permits": sum(1 for k in signal_firms if k not in firms),
                           "no_active_items": sum(1 for k in signal_firms if k in firms and not firms[k].active),
                           "outside": outside_reasons({k: evidence[k] for k in signal_firms if k not in firms},
                                                      firms, item, permit_nos, permit_loose)}
    for b, rows in per_bucket.items():
        out["buckets"][b] = {"firms": len(rows),
                             **{c: _stats([r[c] for r in rows]) for c in CATS + tuple(VIEWS)}}
    # 진단 — 값의 종류와 수만(업체·제품을 가리키지 않는다)
    share = [f.material / f.active for f in firms.values() if f.active]
    out["material"] = {
        "flag_values": {k: dict(sorted(v.items())) for k, v in flags.items()},
        "firms_with_any": sum(1 for x in share if x > 0),
        "firms_share_over_half": sum(1 for x in share if x > 0.5),
    }
    miss = {"codes": len(missing), "by_gubun": defaultdict(int), "same_firm_same_name": 0,
            "by_code_year": defaultdict(int), "by_kind": defaultdict(int)}
    for seq, m in missing.items():
        miss["by_gubun"][m["gubun"] or "(조회 기록 없음)"] += 1
        miss["same_firm_same_name"] += m["renamed"]
        y = seq[:4] if seq[:4].isdigit() else ""
        miss["by_code_year"]["2026" if y >= "2026" else "2020–2025" if y >= "2020" else "~2019" if y else "(형식 다름)"] += 1
        for k in m["kinds"]:
            miss["by_kind"][k] += 1
    out["missing_items"] = {k: (dict(sorted(v.items())) if isinstance(v, defaultdict) else v) for k, v in miss.items()}
    # 안쪽 칸: 품목코드 → 품목구분. 허가 API 재조회(run_volume)만 쓰고 출력 전에 뺀다(코드는 로그에 찍지 않는다).
    out["_missing_codes"] = {seq: (m["gubun"] or "(조회 기록 없음)") for seq, m in sorted(missing.items())}
    out["form_actions"] = form_actions
    return out


def reeval_name_links(permits: Iterable[dict[str, Any]], doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """이름·업체로 잇는 재평가 공고(224 와 같은 열쇠: rv.name_key·rv.entp_key)의 대상 줄이 허가 자료와 몇 개 이어지나.

    공고마다 숫자만: items(대상 줄), linked(같은 이름·같은 업체 허가가 있음), linked_active(그중 정상 허가),
    name_only(이름은 있는데 업체가 다르거나 원문 업체명이 빔), none(같은 이름 허가 없음). 이름·업체·코드는 돌려주지 않는다.
    unlinked_rows: 안 이어진 줄의 공고 번호('성분 묶음#번호', 묶음이 없으면 '#번호') — 새 공고 줄이 안 이어지면 드러나게.
    잇기 열쇠는 224 와 같이 match_item_name·match_entp_name(허가 화면 표기)이 있으면 그것을 먼저 쓴다.
    """
    pairs: dict[tuple[str, str], bool] = {}
    names: set[str] = set()
    for p in permits:
        nk = rv.name_key(p.get("item_name"))
        if not nk:
            continue
        k = (nk, rv.entp_key(p.get("entp_name")))
        pairs[k] = pairs.get(k, False) or (p.get("cancel_name") or "") == "정상"
        names.add(nk)
    out: dict[str, dict[str, int]] = {}
    for n in doc.get("notices", []):
        if n.get("match") != "name_and_firm":
            continue
        c: dict[str, Any] = {"items": 0, "linked": 0, "linked_active": 0, "name_only": 0, "none": 0}
        rows: list[str] = []
        for it in n.get("items", []):
            c["items"] += 1
            nk = rv.name_key(it.get("match_item_name") or it.get("item_name"))
            firm = it.get("match_entp_name") or it.get("entp_name")
            k = (nk, rv.entp_key(firm)) if firm else None
            if k is not None and k in pairs:
                c["linked"] += 1
                c["linked_active"] += pairs[k]
                continue
            c["name_only" if nk in names else "none"] += 1
            rows.append(f"{it.get('group') or ''}#{it.get('no')}")
        c["unlinked_rows"] = rows
        out[n["id"]] = c
    return out


def outside_reasons(ev: dict[str, dict[str, set[str]]], firms: dict[str, Any], item: dict[str, Any],
                    permit_nos: set[str], permit_loose: set[str]) -> dict[str, Any]:
    """허가 자료에 없는 업체마다 까닭 하나(OUTSIDE_REASONS 순서). 숫자만 돌려준다.
    name_differs = 업체 허가번호가 허가 자료에 있다 / 법인꼴·기호를 뗀 이름이 같다 / 원문 품목코드가 허가 자료에 있다(다른 업체 이름으로)."""
    primary = {r: 0 for r in OUTSIDE_REASONS}
    any_of = {r: 0 for r in OUTSIDE_REASONS if r not in ("unknown",)}
    how = {"entp_no": 0, "loose_name": 0, "code_in_permits": 0}
    for e in ev.values():
        by = {"entp_no": bool(e["nos"] & permit_nos), "loose_name": bool((e["keys"] - {""}) & permit_loose),
              "code_in_permits": any(c in item for c in e["codes"])}
        for k, v in by.items():
            how[k] += v
        found = set()
        if any(by.values()):
            found.add("name_differs")
        found |= {r.split(":", 1)[1] for r in e["reasons"] if r.startswith("gubun:")}
        found |= {r for r in e["reasons"] if not r.startswith("gubun:")}
        for r in found:
            if r in any_of:
                any_of[r] += 1
        primary[next((r for r in OUTSIDE_REASONS if r in found), "unknown")] += 1
    return {"firms": len(ev), "primary": primary, "any": any_of, "name_differs_by": how}


def _rank(cat: str) -> int:
    return {"same_form": 0, "same_form_unknown": 1, "same_ingr_only": 2,
            "case_ingr_form_action": 0, "case_ingr_form_unknown": 1}.get(cat, 9)


def _json(v: Any) -> dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        x = json.loads(v or "{}")
        return x if isinstance(x, dict) else {}
    except (TypeError, ValueError):
        return {}


def read_signals(base_url: str, key: str, since: str, *, get: Callable[..., Any] | None = None,
                 page: int = 200) -> list[dict[str, Any]]:
    """raw_signals 를 GET 으로만 읽는다(작은 쪽으로 나눠 한 번에 오래 걸리지 않게). 오류 글은 싣지 않는다."""
    if get is None:
        import requests
        get = requests.get
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"}
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        params = {"select": SIGNAL_SELECT, "source": "eq.MFDS", "source_kind": f"in.({','.join(KINDS)})",
                  "published_date": f"gte.{since}", "order": "raw_signal_id.asc",
                  "limit": str(page), "offset": str(offset)}
        resp = get(f"{base_url.rstrip('/')}/rest/v1/raw_signals", headers=h, params=params, timeout=30)
        if resp.status_code >= 300:
            raise RuntimeError(f"raw_signals HTTP {resp.status_code}")
        rows = resp.json()
        out.extend(rows)
        if len(rows) < page:
            return out
        offset += page


def run(fetch_permits: Callable[[Callable[[list[dict[str, Any]]], None]], None],
        read: Callable[[str], list[dict[str, Any]]], *, today: date, days: int = 90) -> dict[str, Any]:
    """허가 줄은 쪽마다 필요한 칸만 남긴다(메모리). 어떤 오류든 예외 이름만 돌려준다."""
    try:
        permits: list[dict[str, Any]] = []
        fetch_permits(lambda rows: permits.extend({k: r.get(k) for k in PERMIT_FIELDS} for r in rows))
        since = (today - timedelta(days=days)).isoformat()
        res = count(permits, read(since))
        res["reeval_name_links"] = reeval_name_links(permits, rv.load())
        return {"mode": "volume", "ok": True, "days": days, "since": since, "permits": len(permits), **res}
    except Exception as e:   # noqa: BLE001 — 오류 글에 업체·제품 값이 섞일 수 있어 이름만 남긴다
        return {"mode": "volume", "ok": False, "error": type(e).__name__}
