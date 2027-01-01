"""회사 크기별 시그널 세기(mfds_signal_volume) — 저장하지 않고, 숫자만 남긴다. 업체·제품은 지어낸 것."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import mfds_permit_sync as ps  # noqa: E402
import mfds_signal_volume as sv  # noqa: E402

TODAY = date(2026, 12, 29)


def _p(seq, name, firm, ingr, status="정상", flag="완제의약품"):
    return {"item_seq": seq, "item_name": name, "entp_name": firm, "cancel_name": status,
            "make_material_flag": flag, "main_ingr_raw": ingr}


PERMITS = (
    # 가상제약: 정제 둘(같은 주성분 A), 주사 하나
    [_p("200000001", "가상아세트정10mg", "가상제약(주)", "[M000001]아세트아미노펜"),
     _p("200000002", "가상로살탄정", "가상제약(주)", "[M000002]로사르탄칼륨"),
     _p("200000003", "가상주사액", "가상제약(주)", "[M000003]세파졸린나트륨")]
    # 구주제약: 같은 주성분 A 의 정제·시럽, 이름으로 제형을 모르는 제품 하나
    + [_p("200000011", "구주아세트정", "구주제약(주)", "[M000001]아세트아미노펜"),
       _p("200000012", "구주아세트시럽", "구주제약(주)", "[M000001]아세트아미노펜"),
       _p("200000013", "구주아세트", "구주제약(주)", "[M000001]아세트아미노펜")]
    # 원료 회사
    + [_p("200000021", "가상원료", "원료화학(주)", "[M000001]아세트아미노펜", flag="원료의약품")]
    # 큰 회사(정제 60개)
    + [_p(f"2000010{i:02d}", f"대형정{i}", "대형제약(주)", "[M000009]메트포르민염산염") for i in range(60)]
)


def _sig(sid, kind, raw, modality="Chemical"):
    return {"raw_signal_id": sid, "source_kind": kind, "firm_name": raw.get("ENTRPS") or raw.get("ENTP_NAME") or "",
            "published_date": "2026-12-01", "raw_json": json.dumps(raw, ensure_ascii=False),
            "row_json": json.dumps({"modality": modality})}


SIGNALS = [
    # 가상제약 정제 회수 → 가상제약 direct, 구주제약 같은 성분(정제=같은 제형·시럽=성분만·이름 모름=제형 모름 → 가장 가까운 하나)
    _sig("r1", "recall-quality", {"ENTRPS": "가상제약(주)", "PRDUCT": "가상아세트정10mg", "ITEM_SEQ": "200000001"}),
    # 구주 시럽 회수(제형 둘 다 앎, 가상제약 정제와 다름 → 가상제약 same_ingr_only)
    _sig("r2", "recall-quality", {"ENTRPS": "구주제약(주)", "PRDUCT": "구주아세트시럽", "ITEM_SEQ": "200000012"}, modality=""),
    # 다른 회사 '해당 제형(정제)' 처분 → 정제를 만드는 가상·구주·대형 제약 case_form_action
    _sig("a1", "admin-action", {"ENTP_NAME": "없는제약(주)", "ADM_DISPS_NAME": "해당제형(정제) 제조업무정지 1개월",
                                "ITEM_NAME": "", "ITEM_SEQ": "", "EXPOSE_CONT": ""}),
    # 실사(지적 있음, 완제) → 완제 회사 모두 case_type_inspect, 제조소 회사는 direct
    _sig("i1", "gmp-inspection", {"manufacturer": "대형제약(주)", "product_type": "완제(단일)",
                                  "attachment_deficiency_assessment": "present"}),
    _sig("i2", "gmp-inspection", {"manufacturer": "원료화학(주)", "product_type": "원료(단일)",
                                  "attachment_deficiency_assessment": "none"}),
]


class Count(unittest.TestCase):
    def setUp(self):
        self.res = sv.count(PERMITS, SIGNALS)
        self.b = self.res["buckets"]

    def test_buckets_by_size_and_material(self):
        self.assertEqual(self.b["≤10"]["firms"], 2)          # 가상·구주
        self.assertEqual(self.b["51–200"]["firms"], 1)       # 대형(60)
        self.assertEqual(self.b["원료"]["firms"], 1)
        self.assertEqual(sv.bucket_of(10, 0), "≤10")
        self.assertEqual(sv.bucket_of(11, 0), "11–50")
        self.assertEqual(sv.bucket_of(499, 0), "201–499")
        self.assertEqual(sv.bucket_of(500, 0), "≥500")
        self.assertEqual(sv.bucket_of(500, 0.6), "원료")

    def test_categories_are_kept_apart(self):
        small = self.b["≤10"]
        self.assertEqual(small["direct"]["max"], 1)            # 가상 r1, 구주 r2
        self.assertEqual(small["same_form"]["max"], 1)         # 구주: r1(정제↔정제)
        self.assertEqual(small["same_ingr_only"]["max"], 1)    # 가상: r2(시럽↔정제)
        self.assertEqual(small["case_form_action"]["max"], 1)  # a1
        self.assertEqual(small["case_type_inspect"]["max"], 1) # i1
        self.assertEqual(self.b["51–200"]["direct"]["max"], 1) # i1 이 대형 제조소
        self.assertEqual(self.b["원료"]["case_type_inspect"]["max"], 0)   # 완제 실사는 원료 회사와 무관

    def test_views(self):
        small = self.b["≤10"]
        # 기본안(12-29): 직접 + 주성분·제형 같은 회수(제형 모름 포함) + 주성분·제형 같은 품목 처분
        #   구주 = r2(직접)·r1(같은 성분·정제) = 2, 가상 = r1(직접) = 1 — r2(시럽)·a1(제형만 같은 처분)은 빠진다
        self.assertEqual(small["view_default"]["max"], 2)
        self.assertEqual(small["view_default"]["median"], 1.5)
        # 옛 기본안(직접 + 제형 같음 + 제형 처분 둘) — 견주기용
        self.assertEqual(small["view_prev"]["max"], 3)
        self.assertEqual(small["view_prev"]["median"], 2.5)

    def test_skips_are_counted_not_guessed(self):
        self.assertEqual(self.res["skipped"]["modality_blank"], 1)
        self.assertEqual(self.res["skipped"]["inspect_no_finding"], 1)
        self.assertEqual(self.res["signals_read"], {"recall-quality": 2, "admin-action": 1, "gmp-inspection": 2})

    def test_signal_firms_outside_permits_are_counted(self):
        # r1 가상·r2 구주는 허가 자료에 있고, a1 없는제약은 없다(회사 찾기에 안 나오는 곳)
        sf = self.res["signal_firms"]
        self.assertEqual({k: sf[k] for k in ("distinct", "not_in_permits", "no_active_items")},
                         {"distinct": 3, "not_in_permits": 1, "no_active_items": 0})
        self.assertEqual(sf["outside"]["firms"], 1)

    def test_firms_outside_permits_are_split_by_reason_numbers_only(self):
        permits = PERMITS + [dict(_p("200000031", "표기정", "표기제약(주)", "[M000001]아세트아미노펜"), entp_no="77")]
        sigs = [
            # 허가번호가 같다 → 이름 표기 차이
            _sig("o1", "admin-action", {"ENTP_NAME": "표기제약 주식회사(본사)", "ENTP_NO": "77", "ADM_DISPS_NAME": "제조업무정지",
                                        "ITEM_NAME": "", "ITEM_SEQ": "", "EXPOSE_CONT": ""}),
            # 원문 코드가 허가 자료에 있다(다른 업체 이름으로) → 이름 표기 차이
            _sig("o2", "recall-quality", {"ENTRPS": "가상제약 판매", "PRDUCT": "가상주사액", "ITEM_SEQ": "200000003"}),
            # 수집 때 조회한 품목구분
            _sig("o3", "recall-quality", {"ENTRPS": "한방원(주)", "PRDUCT": "가상환", "ITEM_SEQ": "201900001",
                                          "mfds_gubun_lookup": "ok", "mfds_item_gubun": "한약(생약)제제등"}),
            _sig("o4", "recall-quality", {"ENTRPS": "외품(주)", "PRDUCT": "가상가글", "ITEM_SEQ": "201900002"}),
            _sig("o5", "admin-action", {"ENTP_NAME": "가스(주)", "ADM_DISPS_NAME": "의료용 산소 제조업무정지",
                                        "ITEM_NAME": "", "ITEM_SEQ": "", "EXPOSE_CONT": ""}),
            _sig("o6", "admin-action", {"ENTP_NAME": "원료(주)", "ADM_DISPS_NAME": "원료의약품 등록 사항 위반",
                                        "ITEM_NAME": "", "ITEM_SEQ": "", "EXPOSE_CONT": ""}),
            _sig("o7", "admin-action", {"ENTP_NAME": "문닫음(주)", "ADM_DISPS_NAME": "제조업 허가 취소",
                                        "ITEM_NAME": "", "ITEM_SEQ": "", "EXPOSE_CONT": ""}),
            _sig("o8", "admin-action", {"ENTP_NAME": "모름(주)", "ADM_DISPS_NAME": "광고업무정지",
                                        "ITEM_NAME": "", "ITEM_SEQ": "", "EXPOSE_CONT": ""}),
        ]
        res = sv.count(permits, sigs)
        out = res["signal_firms"]["outside"]
        self.assertEqual(out["firms"], 8)
        self.assertEqual(out["primary"], {"name_differs": 2, "herbal": 1, "quasi_drug": 1, "api": 1, "medical_gas": 1,
                                          "closed": 1, "narcotic": 0, "unknown": 1})
        self.assertEqual(out["name_differs_by"], {"entp_no": 1, "loose_name": 0, "code_in_permits": 1})
        text = json.dumps(res["signal_firms"], ensure_ascii=False)
        for bad in ("제약", "주식회사", "77", "2000000", "2019", "가글", "산소"):
            self.assertNotIn(bad, text)

    def test_loose_key_only_drops_legal_words_and_marks(self):
        self.assertEqual(sv.loose_firm_key("농업회사법인 가나(주)"), sv.loose_firm_key("가나"))
        self.assertEqual(sv.loose_firm_key("가나·제약"), sv.loose_firm_key("가나제약"))
        self.assertNotEqual(sv.loose_firm_key("가나제약"), sv.loose_firm_key("가나약품"))

    def test_inspections_link_only_exact_hangul_firm_keys_numbers_only(self):
        sigs = [
            _sig("i1", "gmp-inspection", {"manufacturer": "가상제약(주)", "attachment_deficiency_assessment": "present"}),
            _sig("i2", "gmp-inspection", {"manufacturer": "가상제약 주식회사", "attachment_deficiency_assessment": "present"}),
            _sig("i3", "gmp-inspection", {"manufacturer": "모르는공장(주)", "attachment_deficiency_assessment": "present"}),
            _sig("i4", "gmp-inspection", {"manufacturer": "Overseas Pharma Ltd.", "attachment_deficiency_assessment": "present"}),
        ]
        res = sv.count(PERMITS, sigs)
        self.assertEqual(res["inspections"], {"docs": 4, "hangul_docs": 3, "latin_docs": 1, "linked_docs": 2,
                                              "linked_firms": 1, "unlinked_sites": 1, "unlinked_sites_in_signal_firms": 0})
        text = json.dumps(res["inspections"], ensure_ascii=False)
        for bad in ("가상", "모르는", "Overseas"):
            self.assertNotIn(bad, text)

    def test_stats(self):
        self.assertEqual(sv._stats([0, 0, 1, 5, 9, 2, 0, 0, 3, 4]),
                         {"median": 1.5, "p90": 5, "max": 9, "zero_ratio": 0.4})
        self.assertEqual(sv._stats([])["median"], None)

    def test_output_has_no_names_or_codes(self):
        text = json.dumps(self.res, ensure_ascii=False)
        for bad in ("제약", "화학", "가상", "2000000", "M00000", "아세트"):
            self.assertNotIn(bad, text)

    def test_dose_rules_match_screen(self):
        self.assertEqual(sv.dose("가상아세트정10mg"), "정제")
        self.assertEqual(sv.dose("구주아세트시럽"), "시럽제")
        self.assertEqual(sv.dose("구주아세트"), "")
        self.assertEqual(sv.form_dose("경질캡슐제"), "캡슐제")
        self.assertEqual(sv.form_dose("주사제"), "주사제")
        # 화면 test_member_company.test_dosage_forms_follow_the_pharmacopoeia 와 같은 끝말(이름은 가상). None = 모르는 제형.
        want = {"예시플라스타": "첩부제", "예시카타플라스마": "첩부제", "예시패취10": "첩부제", "예시로션": "로션제", "예시엑스산": "산제", "예시산제": "산제", "예시환": "환제", "예시트로키": "트로키제",
                "예시점이액": "점이제", "예시점비액": "점비제", "예시나잘스프레이": "점비제", "예시비강분무액": "점비제", "예시흡입액": "흡입제", "예시흡입용캡슐": "흡입제", "예시흡입에어로솔": "흡입제",
                "예시관류액": "관류제", "예시관류용멸균생리식염수": "관류제", "예시복막투석액": "투석제", "예시관장액": "관장제", "예시안연고": "안연고제", "예시점안액0.5%": "점안제", "예시외용에어로솔": "에어로솔제",
                "예시연조엑스": "엑스제", "예시유동엑스": "유동엑스제", "예시팅크": "틴크제", "예시껌2mg": "껌제", "예시구강붕해필름": "구강용해필름", "예시프리필드시린지": "주사제", "예시시린지주": "주사제",
                "도네페질정": "정제", "예시건조시럽": "시럽제", "예시외용액": "액제", "예시크림": "크림제",
                "예시구강스프레이액": None, "예시스프레이": None, "예시에어로솔": None, "예시식염수액": None, "예시유액": None, "예시소프트겔": None, "예시나잘연고": None, "예시가루": None, "예시파스": None, "예시엑스": None,
                "예시염산": None, "예시탄력밴드": None, "예시병원": None}
        self.assertEqual({k: sv.dose(k) or None for k in want}, want)
        self.assertEqual([sv.form_dose(x) for x in ["첩부제", "카타플라스마제", "경피흡수제", "경질캡슐제", "외용액제", "점비액제", "정제", "새제형", "", "산제", "점안제"]],
                         ["첩부제", "첩부제", "첩부제", "캡슐제", "액제", "점비제", "정제", "", "", "산제", "점안제"])

    def test_tables_are_the_screens_tables(self):
        # 화면 쪽 표가 이 가지에 있을 때(2838 의 FORM 이 들어온 뒤) 줄 순서·빈 이름 줄까지 같아야 한다
        js = (ROOT / "web" / "member" / "member-company-data.js")
        t = js.read_text(encoding="utf-8") if js.exists() else ""
        if "var FORM = {" not in t:
            self.skipTest("화면 DOSE·FORM 표가 아직 이 가지에 없다")
        a, b = t.index("var DOSE = ["), t.index("].map(", t.index("var DOSE = ["))
        rows = re.findall(r'\[\s*"((?:[^"\\]|\\.)*)"\s*,\s*"((?:[^"\\]|\\.)*)"\s*,\s*"(?:[^"\\]|\\.)*"\s*\]', t[a:b])
        self.assertEqual(rows, [(p, k) for p, k in sv._DOSE])
        fa = t.index("var FORM = {")
        self.assertEqual(dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]+)"', t[fa:t.index("};", fa)])), sv._FORM)



class ActionsAndDiagnostics(unittest.TestCase):
    """12-29 티로 확인 요청: 처분을 주성분까지 맞춘 수 · 원료 값 · 허가 자료에 없는 코드 · 제형 처분 0."""

    PERMITS = PERMITS + [
        _p("200000031", "남의아세트정", "남의제약(주)", "[M000001]아세트아미노펜"),
        _p("200000032", "가상패취", "가상제약(주)", "[M000004]케토프로펜"),
        _p("200000033", "구주패취", "구주제약(주)", "[M000004]케토프로펜", status="취소"),
    ]
    SIGNALS = [
        # 남의제약 정제(아세트아미노펜) 품목 처분 → 같은 주성분 정제를 가진 가상·구주 = case_ingr_form_action
        _sig("a2", "admin-action", {"ENTP_NAME": "남의제약(주)", "ADM_DISPS_NAME": "해당품목 제조업무정지 1개월",
                                    "ITEM_NAME": "남의아세트정", "ITEM_SEQ": "200000031", "EXPOSE_CONT": ""}),
        # '해당 제형: 첩부제' 처분 → 첩부제를 만드는 가상제약 = case_form_action(12-29 전에는 0)
        _sig("a3", "admin-action", {"ENTP_NAME": "없는제약(주)", "ITEM_NAME": "", "ITEM_SEQ": "", "EXPOSE_CONT": "",
                                    "ADM_DISPS_NAME": "○ 해당 제형* 제조업무정지 15일(2026. 11. 18. ~ 2026. 12. 2.)\n * 해당 제형: 첩부제"}),
        # 허가 자료에 없는 코드 셋: 의약외품 조회 기록 · 같은 업체 같은 이름 허가가 있는 것 · 기록 없는 것
        _sig("r9", "recall-quality", {"ENTRPS": "가상제약(주)", "PRDUCT": "가상외품", "ITEM_SEQ": "201900099",
                                      "mfds_gubun_lookup": "ok", "mfds_item_gubun": "의약외품"}),
        _sig("r8", "recall-quality", {"ENTRPS": "가상제약(주)", "PRDUCT": "가상아세트정10mg", "ITEM_SEQ": "202600088"}),
        _sig("r7", "recall-quality", {"ENTRPS": "가상제약(주)", "PRDUCT": "없는약", "ITEM_SEQ": "202300077"}),
    ]

    def setUp(self):
        self.res = sv.count(self.PERMITS, self.SIGNALS)

    def test_action_matched_down_to_ingredient_and_form(self):
        small = self.res["buckets"]["≤10"]
        self.assertEqual(small["case_ingr_form_action"]["max"], 1)    # 가상·구주 모두 a2
        self.assertEqual(small["case_ingr_form_action"]["median"], 1)
        self.assertEqual(small["case_item_action"]["max"], 1)

    def test_patch_dosage_form_action_matches(self):
        self.assertEqual(sv.form_dose("첩부제"), "첩부제")
        self.assertEqual(sv.form_dose("정제"), "정제")
        self.assertEqual(sv.form_dose("주사제"), "주사제")
        small = self.res["buckets"]["≤10"]
        self.assertEqual(small["case_form_action"]["max"], 1)   # 가상제약(가상패취)
        self.assertEqual(self.res["form_actions"],
                         {"scope_dosage_form": 1, "forms_named": 1, "forms_mapped": 1, "forms_unmapped": 0})

    def test_material_flag_values_are_counted(self):
        m = self.res["material"]
        self.assertEqual(m["flag_values"]["all"], {"완제의약품": 69, "원료의약품": 1})
        self.assertEqual(m["flag_values"]["active"], {"완제의약품": 68, "원료의약품": 1})
        self.assertEqual((m["firms_with_any"], m["firms_share_over_half"]), (1, 1))

    def test_missing_codes_are_sorted_into_kinds(self):
        miss = self.res["missing_items"]
        self.assertEqual(miss["codes"], 3)
        self.assertEqual(miss["by_gubun"], {"(조회 기록 없음)": 2, "의약외품": 1})
        self.assertEqual(miss["same_firm_same_name"], 1)       # r8: 같은 업체에 같은 이름 허가(코드가 바뀐 것으로 보임)
        self.assertEqual(miss["by_code_year"], {"2020–2025": 1, "2026": 1, "~2019": 1})
        self.assertEqual(miss["by_kind"], {"recall-quality": 3})

    def test_diagnostics_have_no_names_or_codes(self):
        text = json.dumps({k: self.res[k] for k in ("material", "missing_items", "form_actions")}, ensure_ascii=False)
        for bad in ("제약", "가상", "구주", "2000000", "2019000", "M00000", "아세트", "첩부"):   # 품목구분(의약외품 등)·허가 구분 값은 분류 이름이라 남긴다
            self.assertNotIn(bad, text)


class ReevalNameLinks(unittest.TestCase):
    def test_counts_by_the_224_keys(self):
        doc = {"notices": [
            {"id": "n1", "match": "name_and_firm", "items": [
                {"no": 1, "item_name": "가상주 1mg", "entp_name": "가상제약(주)"},     # 공백·(주) 는 열쇠에서 빠진다
                {"no": 2, "item_name": "가상주2mg", "entp_name": "가상제약(주)"},      # 취하만 있음
                {"no": 3, "item_name": "가상주3mg", "entp_name": "다른제약(주)"},      # 이름만 맞음
                {"no": 4, "item_name": "가상주3mg", "entp_name": None},               # 원문 업체명 빔
                {"no": 5, "item_name": "없는주", "entp_name": "가상제약(주)"}]},
            {"id": "n2", "match": "item_seq", "items": [{"no": 1, "item_seq": "1"}]}]}
        permits = [
            {"item_seq": "1", "item_name": "가상주1mg", "entp_name": "가상제약 주식회사", "cancel_name": "정상"},
            {"item_seq": "2", "item_name": "가상주2mg", "entp_name": "(주)가상제약", "cancel_name": "취하"},
            {"item_seq": "3", "item_name": "가상주3mg", "entp_name": "가상제약(주)", "cancel_name": "정상"}]
        got = sv.reeval_name_links(permits, doc)
        self.assertEqual(list(got), ["n1"])
        self.assertEqual(got["n1"], {"items": 5, "linked": 2, "linked_active": 1, "name_only": 2, "none": 1,
                                     "unlinked_rows": ["#3", "#4", "#5"]})

    def test_match_fields_are_the_keys(self):
        # 허가 화면 표기(match_*)가 있으면 그것으로 잇는다 — 공고 글자로는 이어지지 않는 줄
        doc = {"notices": [{"id": "n1", "match": "name_and_firm", "items": [
            {"no": 1, "group": "가상A", "item_name": "가상주(가상원)", "entp_name": "가상제약(주)", "match_item_name": "가상주(가상1)"},
            {"no": 2, "group": "가상A", "item_name": "가상정", "entp_name": "옛가상(주)", "match_entp_name": "새가상(주)"},
            {"no": 3, "group": "가상A", "item_name": "가상환", "entp_name": "가상제약(주)"}]}]}
        permits = [
            {"item_seq": "1", "item_name": "가상주(가상1)", "entp_name": "가상제약(주)", "cancel_name": "정상"},
            {"item_seq": "2", "item_name": "가상정", "entp_name": "새가상(주)", "cancel_name": "정상"}]
        self.assertEqual(sv.reeval_name_links(permits, doc)["n1"],
                         {"items": 3, "linked": 2, "linked_active": 2, "name_only": 0, "none": 1, "unlinked_rows": ["가상A#3"]})

    def test_all_68_rows_link_when_permits_carry_their_keys(self):
        # 정본 68줄: 줄마다 잇기 열쇠와 같은 허가가 있으면 모두 이어진다(491 의 취하 둘은 유효에서 빠진다)
        doc = sv.rv.load()
        permits = []
        for n in doc["notices"]:
            if n["match"] != "name_and_firm":
                continue
            for it in n["items"]:
                firm = it.get("match_entp_name") or it.get("entp_name")
                if not firm:
                    continue
                gone = n["id"] == "2026-491" and it.get("group") == "싸이모신알파1" and it["no"] in (11, 20)
                permits.append({"item_seq": str(len(permits) + 1), "item_name": it.get("match_item_name") or it["item_name"],
                                "entp_name": firm, "cancel_name": "취하" if gone else "정상"})
        got = sv.reeval_name_links(permits, doc)
        self.assertEqual(sum(v["linked"] for v in got.values()) + sum(v["name_only"] + v["none"] for v in got.values()), 68)
        blank = sum(1 for n in doc["notices"] if n["match"] == "name_and_firm"
                    for it in n["items"] if not (it.get("match_entp_name") or it.get("entp_name")))
        self.assertEqual(sum(v["linked"] for v in got.values()), 68 - blank)
        self.assertEqual(sum(v["linked_active"] for v in got.values()), 66 - blank)

    def test_real_notices_are_counted_and_only_numbers_leave(self):
        got = sv.reeval_name_links([], sv.rv.load())
        self.assertEqual(sorted(got), ["2026-491", "2026-494", "2026-526"])
        self.assertEqual(sum(v["items"] for v in got.values()), 68)
        self.assertTrue(all(isinstance(x, int) for v in got.values() for k, x in v.items() if k != "unlinked_rows"))
        # 줄 번호는 '성분 묶음#번호' 만 — 제품명·업체명은 나가지 않는다
        names = {w for n in sv.rv.load()["notices"] for it in n["items"]
                 for w in (it.get("item_name"), it.get("entp_name"), it.get("match_item_name"), it.get("match_entp_name")) if w}
        for v in got.values():
            for r in v["unlinked_rows"]:
                self.assertRegex(r, r"^[^#]*#\d+$")
                self.assertNotIn(r.split("#")[0], names)


class NeverWrites(unittest.TestCase):
    SRC = (ROOT / "mfds_signal_volume.py").read_text(encoding="utf-8")

    def test_no_write_calls(self):
        for bad in ("/rpc/", ".post(", ".patch(", ".delete(", ".put(", "open(", "Store(", "set_state", "save("):
            self.assertNotIn(bad, self.SRC, bad)

    def test_reads_with_get_in_small_pages_and_hides_error_body(self):
        calls = []

        class R:
            def __init__(self, code, rows):
                self.status_code, self._rows, self.text = code, rows, "업체 이름이 섞인 오류 글"

            def json(self):
                return self._rows

        pages = [[{"raw_signal_id": str(i)} for i in range(200)], [{"raw_signal_id": "x"}]]

        def get(url, headers, params, timeout):
            calls.append(params)
            return R(200, pages[len(calls) - 1])

        rows = sv.read_signals("https://x.supabase.co", "k", "2026-10-01", get=get)
        self.assertEqual(len(rows), 201)
        self.assertEqual([c["offset"] for c in calls], ["0", "200"])
        self.assertEqual(calls[0]["published_date"], "gte.2026-10-01")
        with self.assertRaises(RuntimeError) as cm:
            sv.read_signals("https://x.supabase.co", "k", "2026-10-01", get=lambda *a, **k: R(500, []))
        self.assertNotIn("업체", str(cm.exception))

    def test_any_error_leaves_only_its_name(self):
        def boom(keep):
            raise ValueError("가상제약(주) 200000001")
        res = sv.run(boom, lambda since: [], today=TODAY)
        self.assertEqual(res, {"mode": "volume", "ok": False, "error": "ValueError"})


class Cli(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("DATA_GO_KR_SERVICE_KEY")
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "SECRETKEY123"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("DATA_GO_KR_SERVICE_KEY", None)
        else:
            os.environ["DATA_GO_KR_SERVICE_KEY"] = self._old

    def test_refuses_apply_and_out(self):
        with self.assertRaises(SystemExit):
            ps.main(["--mode", "volume", "--apply"])
        with self.assertRaises(SystemExit):
            ps.main(["--mode", "volume", "--out", "x.json"])

    def test_runs_without_store_and_counts(self):
        items = [{"ITEM_SEQ": p["item_seq"], "ITEM_NAME": p["item_name"], "ENTP_NAME": p["entp_name"],
                  "ENTP_NO": "1", "CANCEL_NAME": p["cancel_name"], "MAKE_MATERIAL_FLAG": p["make_material_flag"],
                  "MAIN_ITEM_INGR": p["main_ingr_raw"], "BIZRNO": "1234567890"} for p in PERMITS]

        def get_json(url, params, timeout, retries):
            return {"header": {"resultCode": "00"}, "body": {"totalCount": len(items), "items": items}}

        args = argparse.Namespace(mode="volume", max_pages=0, delay=0, days=90)
        res = ps.run_volume(args, get_json=get_json, sleep=lambda s: None, today=TODAY, read=lambda since: SIGNALS)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["permits"], len(PERMITS))
        self.assertEqual(res["since"], "2026-09-30")
        self.assertNotIn("1234567890", json.dumps(res))
        self.assertNotRegex(json.dumps(res, ensure_ascii=False), r"제약|200000")
        self.assertNotIn("_missing_codes", res)
        chk = res["permit_api_check"]
        self.assertEqual(chk["detail_total"], len(items))
        self.assertEqual(chk["narcotic_kind"], {"(빈 칸)": len(items)})
        self.assertTrue(set(chk["induty_type"]) <= {"(빈 칸)"})


class PermitApiCheck(unittest.TestCase):
    def test_list_vs_detail_and_missing_codes_by_gubun(self):
        calls = []
        in_list, in_detail = {"300000001", "300000002"}, {"300000002", "300000003"}

        def get_json(url, params, timeout, retries):
            calls.append((url.rsplit("/", 1)[1], dict(params)))
            if url == ps.PERMIT_LIST_API:
                code = params.get("prdlst_Stdr_code")
                n = 50000 if code is None else int(code in in_list)
            else:
                n = int(params.get("item_seq") in in_detail)
            return {"header": {"resultCode": "00"}, "body": {"totalCount": n, "items": []}}

        slept = []
        codes = {"300000001": "한약(생약)제제등", "300000002": "한약(생약)제제등", "300000003": "의약외품",
                 "300000004": "(조회 기록 없음)"}
        out = ps.permit_api_check("K", codes, detail_total=42664, get_json=get_json, sleep=slept.append, delay=2)
        self.assertEqual(out["list_total"], 50000)
        self.assertEqual(out["detail_total"], 42664)
        self.assertEqual(out["missing_codes"], 4)
        self.assertEqual(out["missing_lookup"], {
            "(조회 기록 없음)": {"list_and_detail": 0, "list_only": 0, "detail_only": 0, "neither": 1, "error": 0},
            "의약외품": {"list_and_detail": 0, "list_only": 0, "detail_only": 1, "neither": 0, "error": 0},
            "한약(생약)제제등": {"list_and_detail": 1, "list_only": 1, "detail_only": 0, "neither": 0, "error": 0}})
        # 한 번에 하나씩, 사이마다 쉰다. 목록은 prdlst_Stdr_code, 상세는 item_seq 로 묻는다.
        self.assertEqual(len(calls), 1 + 2 * 4)
        self.assertEqual(slept, [2] * 8)
        self.assertTrue(all("item_seq" in p for op, p in calls if op.startswith("getDrugPrdtPrmsnDtl")))
        self.assertTrue(all("item_seq" not in p for op, p in calls if op == "getDrugPrdtPrmsnInq08"))
        self.assertNotRegex(json.dumps(out, ensure_ascii=False), r"3000000")

    def test_list_failure_is_counted_not_crashed(self):
        def get_json(url, params, timeout, retries):
            if url == ps.PERMIT_LIST_API:
                return {"header": {"resultCode": "12", "resultMsg": "NO_OPENAPI_SERVICE_ERROR"}}
            if params.get("item_seq") == "300000009":
                raise RuntimeError("가상제약 응답")
            return {"header": {"resultCode": "00"}, "body": {"totalCount": 1, "items": []}}

        out = ps.permit_api_check("K", {"300000001": "의약외품", "300000009": "의약외품"}, detail_total=1,
                                  get_json=get_json, sleep=lambda s: None, delay=0)
        self.assertIsNone(out["list_total"])
        self.assertTrue(out["list_error"])
        self.assertEqual(out["missing_lookup"]["의약외품"],
                         {"list_and_detail": 0, "list_only": 0, "detail_only": 1, "neither": 0, "error": 1})
        self.assertNotIn("가상제약", json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
