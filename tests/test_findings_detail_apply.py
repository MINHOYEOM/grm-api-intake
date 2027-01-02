"""483 구체 내용(상세 원문·국문) outbox 적용·검증 (2026-11-10 지식 그래프 1단계)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import findings_detail_apply as app  # noqa: E402
import findings_detail_qa as qa  # noqa: E402

EN = ("Specifically, your firm released lot 23-0412 on 3/27/2023 without testing per SOP-QC-012 "
      "and 21 CFR 211.84(d). The [redacted] HEPA filter was not certified.")
KO = ("구체적으로, 귀사는 로트 23-0412를 3/27/2023에 SOP-QC-012 및 21 CFR 211.84(d)에 따른 시험 없이 "
      "출하했다. [redacted] HEPA 필터는 인증되지 않았다.")


def _item(**over):
    it = {"finding_id": "f1", "finding_text_md5": app.md5_text("Heading."), "detail_text": EN, "detail_text_ko": KO}
    it.update(over)
    return it


class QaTest(unittest.TestCase):
    def test_good_translation_passes(self):
        self.assertEqual(qa.check(EN, KO), [])

    def test_missing_number_fails(self):
        self.assertTrue(any(p.startswith("numbers_missing") for p in qa.check(EN, KO.replace("211.84", "211"))))

    def test_hanja_and_no_hangul_fail(self):
        self.assertIn("hanja", qa.check(EN, KO + " 試驗"))
        self.assertIn("no_hangul", qa.check(EN, EN))

    def test_redacted_count_and_codes(self):
        self.assertTrue(any(p.startswith("redacted_count") for p in qa.check(EN, KO.replace("[redacted] ", ""))))
        self.assertTrue(any(p.startswith("codes_missing") for p in qa.check(EN, KO.replace("HEPA", "헤파"))))

    def test_strict_good_translation_passes(self):
        self.assertEqual(qa.check(EN, KO, strict=True), [])

    def test_strict_blocks_ocr_leftovers(self):
        """11-15 대표 신고 화면 그대로 — 옛 규칙은 통과, strict 는 실격."""
        en = ("The [redacted] tot# [redacted] c0A from [redacted] lists the following analyses: appearance. "
              "The firm's verification testing only included: purity and ignition on residue, "
              "Ube, Yamaguchi, Japan 759-0204 API Manufacturer Theb) (4) lot [redacted] cOA from [redacted] lists "
              "viscosity. The firm's veritication testing only included: [redacted] concentration.() (4) and gravity.")
        bad = ("[redacted] tot# [redacted] 의 [redacted] 발행 c0A는 다음 분석 항목을 기재한다. 외관. 귀사의 검증 시험에는 "
               "다음만 포함되었다. 순도와 강열 잔분, Ube, Yamaguchi, Japan 759-0204 API Manufacturer b) (4) lot "
               "[redacted] 의 cOA from [redacted] 는 점도를 기재한다. 귀사의 veritication 시험에는 [redacted] 농도 () (4) 및 비중.")
        good = ("[redacted] 로트 [redacted] 에 대한 [redacted] 의 시험성적서(COA)는 외관을 기재한다. 귀사의 검증 시험에는 "
                "순도와 강열 잔분만 포함되었다. [redacted] 로트 [redacted] 에 대한 [redacted] 의 COA 는 점도를 기재한다. "
                "귀사의 검증 시험에는 [redacted] 농도, [redacted] 및 비중만 포함되었다.")
        probs = qa.check(en, bad, strict=True)
        kinds = {p.split(":", 1)[0] for p in probs}
        self.assertTrue({"estab_header", "redact_variant", "ocr_token"} <= kinds, probs)
        self.assertEqual(qa.check(en, good, strict=True), [])

    def test_strict_does_not_force_keeping_shouted_or_broken_form_text(self):
        """대문자 강조문·철자 깨진 양식 칸의 낱말은 '약어 코드'가 아니다 — 번역·삭제해도 통과."""
        en = ("Specifically, the HEPA filter in room 12 was not certified. ***THIS IS A REPEAT OBSERVATION*** "
              "Sff REVERSE Of THIS PAGE CITY, STATEANDZIPCODE 262-271 ESTABLISMENTINPECTED")
        ko = "구체적으로, 12호실의 HEPA 필터는 인증되지 않았다. ***반복 관찰사항***"
        self.assertEqual(qa.check(en, ko, strict=True), [])
        self.assertTrue(any(p.startswith("codes_missing:HEPA") for p in qa.check(en, ko.replace("HEPA ", ""), strict=True)))

    def test_strict_ocr_dropped_declaration(self):
        en = "Specifically, the LJMS record for Lot 2017-04 dated March 14, 201'1 was not reviewed."
        ko = "구체적으로, 로트 2017-04 의 LIMS 기록(2017년 3월 14일자)은 검토되지 않았다."
        probs = qa.check(en, ko, strict=True)
        self.assertTrue(any(p.startswith("codes_missing:LJMS") for p in probs), probs)
        self.assertEqual(qa.check(en, ko, strict=True, ocr_dropped=["LJMS", "201", "1"]), [])
        # 원문에 없는 토큰을 면제로 내세우면 실격
        self.assertTrue(any(p.startswith("ocr_dropped_invalid") for p in
                            qa.check(en, ko, strict=True, ocr_dropped=["LJMS", "XYZ"])))

    def test_strict_kept_tokens_and_redacted_drop(self):
        en = "Specifically, the Anti-C3d assay for LZRSE-Col7A1 was not validated. [redacted] [redacted] lot."
        ko = "구체적으로, LZRSE-Col7A1 에 대한 Anti-C3d 시험은 밸리데이션되지 않았다. [redacted] 로트."
        probs = qa.check(en, ko, strict=True)
        self.assertTrue(any(p.startswith("ocr_token") for p in probs), probs)
        self.assertTrue(any(p.startswith("redacted_count") for p in probs), probs)
        self.assertEqual(qa.check(en, ko, strict=True, kept_tokens=["Anti-C3d", "LZRSE-Col7A1"],
                                  ocr_dropped=["[redacted]"]), [])
        self.assertTrue(any(p.startswith("kept_tokens_invalid") for p in
                            qa.check(en, ko, strict=True, kept_tokens=["c0A"])))

    def test_strict_statute_citation_is_not_redaction(self):
        """11-25 표제 실측: 503B(b)(2)(A)·211.67(b)(4) 는 조항 인용 — 가림 변형으로 실격시키지 않는다."""
        self.assertEqual(qa.readability("귀사는 section 503B(b)(2)(A)가 요구하는 보고서를 제출하지 않았다. "
                                        "21 CFR 211.67(b)(4) 참조."), [])
        for bad in ("귀사의 SOP는 (b) (4) 를 요구한다.", "귀사의 SOP는 the(b)(4) 를 요구한다.", "시험은 () (4) 이다."):
            self.assertTrue(any(p.startswith("redact_variant") for p in qa.readability(bad)), bad)

    def test_strict_lot_number_with_at_sign_kept_whole(self):
        """11-25 표제 실측: 로트 07022014@43 의 @43 을 [redacted] 로 바꾸고 43 만 ocr_dropped 로 빼면 통과하던 구멍."""
        en = "Specifically, on 7/2/2014 I observed lot 07022014@43 filled at 3ml into a 7 ml vial."
        good = "구체적으로, 7/2/2014 실사관은 로트 07022014@43 이 7 ml 바이알에 3ml 충전된 것을 관찰했다."
        bad = "구체적으로, 7/2/2014 실사관은 로트 07022014 [redacted] 이 7 ml 바이알에 3ml 충전된 것을 관찰했다."
        self.assertEqual(qa.check(en, good, strict=True), [])
        probs = qa.check(en, bad, strict=True, ocr_dropped=["43"])
        self.assertTrue(any(p.startswith("lot_missing:07022014@43") for p in probs), probs)
        # 로트 토큰 전체를 OCR 오독으로 신고한 경우만 면제
        self.assertFalse(any(p.startswith("lot_missing") for p in
                             qa.check(en, bad, strict=True, ocr_dropped=["07022014@43", "43"])))

    def test_medwatch_address_is_body_text_not_form_block(self):
        self.assertFalse(any(p.startswith("form_block") for p in qa.readability(
            "이상사례 보고 정보(www.fda.gov/medwatch 및 1-800-FDA-1088)가 라벨에 없다.")))
        for other in ("www.fda.gov/oc", "www.fda.gov", "www.fda.gov/medwatchx", "www.fda.gov/medwatch/report"):
            self.assertTrue(any(p.startswith("form_block") for p in qa.readability("아래 " + other + " 참조")), other)

    def test_strict_form_block_and_untranslated(self):
        self.assertTrue(any(p.startswith("form_block") for p in qa.readability(
            "귀사는 조사하지 않았다. DISTRICT ADDRESS AND PHONE NUMBER Industry Information: www.fda.gov/oc/industry")))
        self.assertTrue(any(p.startswith("untranslated") for p in qa.readability(
            "구체적으로, Should growth occur, the unit being tested is not released to the market.")))
        # 따옴표 안 공식 제목·제품명은 통과
        self.assertEqual(qa.readability('귀사의 절차 "Protocol for Review and Impact of the Deviation" 은 '
                                        "Sodium Chloride for Injection 을 다루지 않는다. q12h 투여."), [])

    def test_length_ratio(self):
        self.assertTrue(any(p.startswith("length_ratio") for p in qa.check(EN, "구체적으로 23-0412 3/27/2023")))


class GarbledFormMaskTest(unittest.TestCase):
    """#2074 (12-08): OCR 로 철자가 깨진 483 양식 칸은 양식 칸으로 가린다 — 지침 6(양식 칸은 옮기지 않음)을 지킨
    번역이 그 안의 숫자·코드 때문에 실격하지 않게. 본문 숫자·코드 누락 검출력은 그대로여야 한다(뮤테이션)."""

    BODY_EN = ("Specifically, lot 24-117 was released on 3/14/2024 although SOP-QC-031 required 512 units to be "
               "inspected. The firm did not extend the investigation to other lots manufactured on the same line. ")
    BODY_KO = ("구체적으로, 로트 24-117 은 SOP-QC-031 이 512개 단위의 검사를 요구했는데도 3/14/2024 에 출하되었다. "
               "귀사는 같은 라인에서 제조된 다른 로트로 조사를 넓히지 않았다. ")
    # 12-07 재번역 실격 32행에서 그대로 옮긴 깨진 양식 칸(서명·발행일·FEI·주소·부처 머리글·뒷면 고지)
    FORMS = (
        "OATG:ISSUEO R!:e!~SE EMPLO~VEE(S) SICNATWIE M.1..y 11...,'),el->. Richard Ledwidge, Senior Biologist "
        "OF THIS PAGE FORIII FDA 4&3 (09/08) PREVIOUS EOITIOH OBSOLETE",
        "T IIIS!'ECTW Producer of Sterile drug products DATE{S) OF 1/ISPECliON 02/19/2013 - 02/26/2013* "
        "FEIN\\IM8ER. 3004146124",
        "Ropar, Road, Nalagarh CITY, S11\\TE.:r:IP cooe, COUliTm' me EIITABI.ISHMENT NSP€0TEO Solan, "
        "Himacbal Pradesh, 174101, India",
        "DEPARTMENT Oli JIEAL'fH AND !-lUMAN SlmVJCES FOOD AND DRUGADMINISlRATION 6iS1RICT AOc;tF-SS ANCPHON!i "
        "NUMBER 1 OA.Tf(S) or tNS PECn ON 1' ~1 Har bor Bay Parkway Alameda, CA 94502 STRer,·, NJORESS 31145",
        "TA REVERSE OF Prat1k S. Upadhyay,:::nvestigator THIS PAGE ft--- 1 1/21/2025 j !ORM n,,- 43J (Oll/08)",
        "THIS DOCU~'ENTLISTS OBSERVATIONS MADE BY THE FDAREPRESE A FlflAt AGE~CY 0ETER\\1 NATION 3015448605",
    )

    def test_garbled_form_fields_are_masked(self):
        for form in self.FORMS:
            with self.subTest(form=form[:40]):
                self.assertEqual(qa.check(self.BODY_EN + form, self.BODY_KO, strict=True), [])

    def test_body_number_and_code_mutations_still_fail(self):
        """뮤테이션: 양식 칸이 붙어 있어도 본문 숫자·코드를 하나라도 빼면 실격."""
        for form in self.FORMS:
            en = self.BODY_EN + form
            for tok, kind in (("24-117", "numbers_missing"), ("3/14/2024", "numbers_missing"),
                              ("512", "numbers_missing"), ("SOP-QC-031", "codes_missing")):
                with self.subTest(form=form[:30], tok=tok):
                    bad = self.BODY_KO.replace(tok, "")
                    self.assertTrue(any(p.startswith(kind) for p in qa.check(en, bad, strict=True)), tok)

    def test_lowercase_body_words_do_not_mask(self):
        """양식 표지는 대소문자를 가린다 — 본문 소문자 낱말(issued·inspection·investigator·address)은 가리지 않는다."""
        en = ("Specifically, the firm issued recall 24-117 after the inspection; the investigator noted the "
              "department did not address 512 units, and the notice was issued on 3/14/2024.")
        ko = "구체적으로, 귀사는 실사 뒤 회수 24-117 을 발령했고, 실사관은 부서가 512개 단위를 다루지 않았음을 적었다. 발령일은 3/14/2024."
        self.assertEqual(qa.check(en, ko, strict=True), [])
        for tok in ("24-117", "512", "3/14/2024"):
            self.assertTrue(any(p.startswith("numbers_missing") for p in
                                qa.check(en, ko.replace(tok, ""), strict=True)), tok)

    def test_shouted_body_statement_does_not_mask(self):
        """본문 강조 문장(대문자·철자 멀쩡)은 양식 칸이 아니다 — 그 안의 연도·번호를 빼면 실격."""
        for en, ko, tok in (
            ("Specifically, the line was not cleaned. **THIS IS A REPEAT OBSERVATION FROM THE ESTABLISHMENT "
             "INSPECTION OF 2013**", "구체적으로, 라인은 세척되지 않았다. **2013년 실사에서 반복된 관찰사항**", "2013"),
            ("Specifically, the line was not cleaned. THE FIRM ISSUED A REPORT NUMBER 7731 TO THE STATE.",
             "구체적으로, 라인은 세척되지 않았다. 귀사는 보고서 7731 을 주 당국에 냈다.", "7731"),
        ):
            with self.subTest(tok=tok):
                self.assertEqual(qa.check(en, ko, strict=True), [])
                self.assertTrue(any(p.startswith("numbers_missing") for p in
                                    qa.check(en, ko.replace(tok, ""), strict=True)), tok)

    def test_body_words_near_form_markers_do_not_mask(self):
        """양식 표지와 철자가 닮은 본문 낱말 — 문장 첫머리 Investigation·대문자 COUNT·ADDRESSED — 은 가리지 않는다."""
        for en, ko, tok in (
            ("Investigation INV-24-031 did not extend to the 12 batches released afterwards.",
             "조사 INV-24-031 은 그 뒤 출하된 12개 배치로 넓혀지지 않았다.", "12"),
            ("Specifically, TOTAL AEROBIC MICROBIAL COUNT results of 250 CFU were not trended.",
             "구체적으로, 총 호기성 미생물 수 250 CFU 결과의 추세를 보지 않았다.", "250"),
            ("Specifically, the deviations WERE NOT ADDRESSED for 37 days.",
             "구체적으로, 일탈은 37일 동안 처리되지 않았다.", "37"),
        ):
            with self.subTest(tok=tok):
                self.assertEqual(qa.check(en, ko, strict=True), [])
                self.assertTrue(any(p.startswith("numbers_missing") for p in
                                    qa.check(en, ko.replace(tok, ""), strict=True)), tok)

    def test_body_right_before_and_after_garbled_form_still_checked(self):
        """깨진 표지의 앞뒤 창은 본문 문장에서 멈춘다 — 표지 바로 앞·뒤 본문 숫자도 빼면 실격(outbox 전수 실측 누수)."""
        en = ("Specifically, norepinephrine was added to 250 mL of dextrose without a second check. "
              "EMPLO~VEE(S) SICNATWIE M.1..y 11...,'),el->. Richard Ledwidge, Senior Biologist "
              "the firm did not review 37 batch records for the filling line.")
        ko = ("구체적으로, 노르에피네프린을 덱스트로스 250 mL 에 이중 확인 없이 넣었다. "
              "귀사는 충전 라인의 배치 기록 37건을 검토하지 않았다.")
        self.assertEqual(qa.check(en, ko, strict=True), [])
        for tok in ("250", "37"):
            self.assertTrue(any(p.startswith("numbers_missing") for p in
                                qa.check(en, ko.replace(tok, ""), strict=True)), tok)

    def test_sentence_tail_and_table_after_investigator_still_checked(self):
        """outbox 전수 실측 누수 두 꼴: 표지 바로 앞 본문 문장 끝의 날짜, 실사관 직함 뒤 안정성 표 숫자."""
        cases = (
            ("Specifically, the [redacted] used in this batch was expired on 2/20/2021. "
             "l lndu;t.ry lnfonnatit)n: TITLE OF INDIVIDUAL Mr. Jorn Doe",
             "구체적으로, 이 배치에 쓴 [redacted] 는 2/20/2021 에 만료되었다.", "2/20/2021"),
            ("Specifically, bags were made on 6/11/12 and shipped to RED ACTION [redacted] on 6/12/12. "
             "REDACTION [redacted] sterile processing of RED ACTION [redacted] was not validated.",
             "구체적으로, 백은 6/11/12 에 만들어져 6/12/12 에 [redacted] 로 출하되었다. [redacted] [redacted] 무균 공정은 "
             "밸리데이션되지 않았다.", "6/12/12"),
            ("Sterile Drug Manufacturer I nvestigat or 5°c ± 3°c 5°c ± 3°c 5°c ± 3°c 25°C/60% RH 275 Day(s) 183 Day(s) "
             "for the stability lots.",
             "안정성 로트의 5°c ± 3°c, 25°C/60% RH 조건 275일, 183일.", "275"),
            # 서명 표지 바로 앞 로트 번호·유효기한·용량, 숫자로 끝나는 문장
            ("Specifically, aseptic processing of Mitomycin 0.2mg/ml. Lot #20190620 e, 2. EflPLOYEEtSJ SIGNATURE",
             "구체적으로, 마이토마이신 0.2mg/ml 무균 공정. 로트 #20190620.", "20190620"),
            ("cream, <Redacted B4>kg, lot 05062021 :64, exp 11/02/21, compounded 05/06/21 to fill Rx "
             "(non-patient specific) EMPLO'l'EE(S) SIGNA.TURE DATE I SSUED",
             "크림, 로트 05062021 :64, 유효기한 11/02/21, 05/06/21 조제.", "11/02/21"),
            ("Lot 03232015@5 B. Biest 18.75 mg/ml (0.625 mg/drop) Sublingual Drops, Lot 030 92015@15 "
             "EMPLOYEE SIGNATURE. Tavo T Kest a, Inves tigator",
             "로트 03232015@5 B. Biest 18.75 mg/ml (0.625 mg/drop) 설하 점적제, 로트 030 92015@15", "18.75"),
            ("approximately 845 individual syringes (0.05mL) from June 2013 to December 2013. EMPLOVEE(S)",
             "2013년 6월부터 2013년 12월까지 시린지 약 845개(0.05mL).", "2013"),
            # 양식 꼬리말 뒤 "Specifically, On …" 로 본문이 다시 시작한다 / 본문 주어 "Investigators observed"
            ("EM:;!P'e SIGNAlURE SEE REVER~ OF THIS PAGE Specifically, On 03/21/2017, the following bulk drug",
             "구체적으로, 03/21/2017 에 다음 원료의약품이", "03/21/2017"),
            ("Los Al amitos, CA 90 720- 5401 Outsourc i ng Fac i l ity On 05/27/2025, Investigators observed a live insect",
             "05/27/2025 에 실사관은 살아 있는 벌레를 관찰했다.", "05/27/2025"),
        )
        for en, ko, tok in cases:
            with self.subTest(tok=tok):
                self.assertTrue(any(p.startswith("numbers_missing") for p in
                                    qa.check(en, ko.replace(tok, ""), strict=True)), tok)

    def test_firm_and_fda_address_without_label_is_masked(self):
        """2차(#2074): 표지 없이 값만 남은 업소·본청 주소 칸 — 인도 우편번호+India, 업소 유형 값 앞 주소, 깨진 Parklawn 번지."""
        en = (self.BODY_EN + " Velmor Pharma Limited, Unit VII Polepally Kesta Mandal, Mahabubnagar Telangana 509302 India "
              "Unit-VII, Sy No. 411/P, 425/P, 434/P & 458/P, Plot SI Part SEZ, TSIIC. Green Ind. Park "
              "Gainesv.i j 1~, C:A 30501 f-- Produc~r of St<:ril<:! Dt:U(jS "
              "OATE: IS~ !2-120 Parkl.l\\'11. Drhl!. Room 2ll.'2")
        self.assertEqual(qa.check(en, self.BODY_KO, strict=True), [])

    def test_body_number_before_address_markers_still_checked(self):
        cases = (
            ("Specifically, 64 batches were shipped. Telangana 509302 India Unit-VII", "구체적으로, 배치 64개가 출하되었다.",
             "64"),
            ("Specifically, the firm released 18 lots without review. Produc~r of St<:ril<:! Dt:U(jS",
             "구체적으로, 업소는 검토 없이 로트 18개를 출하했다.", "18"),
            # 주소 값 **뒤** 본문도 가리지 않는다(실측 누수: "…India The firm's SOP (1035-…", "…Drug Products A) On …").
            ("Telangana 509302 India The firm's SOP 1035 was not followed.", "업소는 SOP 1035 를 따르지 않았다.", "1035"),
            ("Producer of Sterile and Non-Sterile Drug Products A) 12 vials were broken.",
             "A) 바이알 12개가 깨졌다.", "12"),
        )
        for en, ko, tok in cases:
            with self.subTest(tok=tok):
                self.assertEqual(qa.check(en, ko, strict=True), [])
                self.assertTrue(any(p.startswith("numbers_missing") for p in
                                    qa.check(en, ko.replace(tok, ""), strict=True)), tok)

    def test_redaction_stamp_word_is_not_a_code(self):
        en = "Specifically, the following methods were used to test R EDACTED [redacted] RE DACTION [redacted] products."
        ko = "구체적으로, 다음 방법으로 [redacted] [redacted] 제품을 시험했다."
        self.assertEqual(qa.check(en, ko, strict=True), [])


class OutboxFilesQaTest(unittest.TestCase):
    """커밋된 detail_outbox 배치는 전부 검증 규칙을 통과해야 한다(CI 관문)."""

    def test_committed_batches_pass_qa(self):
        files = sorted((ROOT / "translations" / "detail_outbox").glob("*.json"))
        legacy = {ln.strip() for ln in (ROOT / "tests" / "fixtures" / "detail_outbox_legacy.txt")
                  .read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")}
        failures = {}
        for p in files:
            items = json.loads(p.read_text(encoding="utf-8"))
            for it in items:
                self.assertEqual(app.validate_item(it), "", f"{p.name} {it.get('finding_id')}")
            # [11-15] 새 배치는 읽기 좋음(strict) 규칙까지 — docs/specs/483_detail_translation_brief.md
            res = qa.check_items(items, strict=p.name not in legacy)
            if res:
                failures[p.name] = dict(list(res.items())[:5])
        self.assertEqual(failures, {})


class _Send:
    def __init__(self, live_text="Heading.", patched=1):
        self.live_text, self.patched, self.calls = live_text, patched, []

    def __call__(self, verb, base, key, *, params, json_body=None, **_):
        self.calls.append((verb, params, json_body))
        if verb == "get":
            return 200, [{"finding_text": self.live_text}], ""
        return 200, [{}] * self.patched, ""


class ApplyTest(unittest.TestCase):
    def _run(self, items, send, dry=False):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "b.json")
            p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            return app.run([p], "https://x", "k", dry_run=dry, send=send)

    def test_patches_both_columns_in_one_request(self):
        send = _Send()
        rep = self._run([_item()], send)
        self.assertEqual(rep["succeeded"], 1)
        verb, params, body = send.calls[-1]
        self.assertEqual(verb, "patch")
        self.assertEqual(set(body), {"detail_text", "detail_text_ko"})

    def test_changed_heading_is_not_written(self):
        send = _Send(live_text="Different heading.")
        rep = self._run([_item()], send)
        self.assertEqual(rep["matched_zero"], 1)
        self.assertEqual([c[0] for c in send.calls], ["get"])

    def test_invalid_items_are_not_sent(self):
        send = _Send()
        rep = self._run([_item(detail_text_ko=""), _item(finding_text_md5="x")], send)
        self.assertEqual(rep["invalid"], 2)
        self.assertEqual(send.calls, [])

    def test_dry_run_sends_nothing(self):
        send = _Send()
        rep = self._run([_item()], send, dry=True)
        self.assertEqual(send.calls, [])
        self.assertEqual(rep["mode"], "dry_run")

    # [DB 용량 3단계 · 2026-11-20] 라이브가 이미 같은 값이면 PATCH 를 보내지 않는다.
    # 뮤테이션: apply_item 의 unchanged 분기를 지우면 test_same_values_are_not_rewritten 이 깨진다.
    def _send_live(self, detail, detail_ko):
        calls = []

        def send(verb, base, key, *, params=None, json_body=None, **_kw):
            calls.append((verb, params, json_body))
            if verb == "get":
                return 200, [{"finding_text": "Heading.", "detail_text": detail, "detail_text_ko": detail_ko}], ""
            return 200, [{}], ""
        return send, calls

    def test_get_asks_for_current_detail(self):
        send = _Send()
        self._run([_item()], send)
        self.assertEqual(send.calls[0][1]["select"], "finding_text,detail_text,detail_text_ko")

    def test_same_values_are_not_rewritten(self):
        send, calls = self._send_live(EN, KO)
        rep = self._run([_item()], send)
        self.assertEqual(rep["unchanged"], 1)
        self.assertEqual(rep["succeeded"], 0)
        self.assertEqual([c[0] for c in calls], ["get"])

    def test_changed_ko_is_written(self):
        send, calls = self._send_live(EN, "옛 번역")
        rep = self._run([_item()], send)
        self.assertEqual(rep["succeeded"], 1)
        self.assertEqual([c[0] for c in calls], ["get", "patch"])

    def test_null_live_detail_is_written(self):
        send, calls = self._send_live(None, None)
        rep = self._run([_item()], send)
        self.assertEqual(rep["succeeded"], 1)
        self.assertEqual(rep["unchanged"], 0)

    # [국문 대조 · 2026-12-25] expected_detail_ko_md5 — 준비한 뒤 국문이 바뀐 행은 덮어쓰지 않는다.
    # 뮤테이션: apply_item 의 대조 분기를 지우면 test_expected_ko_mismatch_is_skipped_and_reported 가 깨진다.
    def test_expected_ko_match_is_written(self):
        send, calls = self._send_live(EN, "옛 번역")
        rep = self._run([_item(expected_detail_ko_md5=app.md5_text("옛 번역"))], send)
        self.assertEqual((rep["succeeded"], rep["ko_changed"]), (1, 0))
        self.assertEqual([c[0] for c in calls], ["get", "patch"])
        self.assertEqual(set(calls[-1][2]), {"detail_text", "detail_text_ko"})

    def test_expected_ko_mismatch_is_skipped_and_reported(self):
        send, calls = self._send_live(EN, "그 사이 고친 번역")
        rep = self._run([_item(expected_detail_ko_md5=app.md5_text("옛 번역"))], send)
        self.assertEqual((rep["succeeded"], rep["ko_changed"], rep["errored"]), (0, 1, 0))
        self.assertEqual([c[0] for c in calls], ["get"])
        self.assertTrue(any(e.startswith("f1: ") for e in rep["errors"]), rep["errors"])

    def test_expected_ko_already_applied_is_unchanged(self):
        send, calls = self._send_live(EN, KO)
        rep = self._run([_item(expected_detail_ko_md5=app.md5_text("옛 번역"))], send)
        self.assertEqual((rep["unchanged"], rep["ko_changed"]), (1, 0))
        self.assertEqual([c[0] for c in calls], ["get"])

    def test_expected_ko_of_empty_live_value(self):
        send, _calls = self._send_live(None, None)
        rep = self._run([_item(expected_detail_ko_md5=app.md5_text(""))], send)
        self.assertEqual(rep["succeeded"], 1)

    def test_expected_ko_holds_across_timeout_retry(self):
        """시간 초과로 기다리는 사이 국문이 바뀌면, 처음 대조를 통과했어도 다시 쓰지 않는다."""
        old = {"finding_text": "Heading.", "detail_text": EN, "detail_text_ko": "옛 번역"}
        reads, calls = [old, dict(old, detail_text_ko="그 사이 고친 번역")], []

        def send(verb, *_a, **_kw):
            calls.append(verb)
            return (200, [reads.pop(0)], "") if verb == "get" else (0, None, "timeout")

        with mock.patch.object(app.time, "sleep"):
            rep = self._run([_item(expected_detail_ko_md5=app.md5_text("옛 번역"))], send)
        self.assertEqual((rep["succeeded"], rep["errored"]), (0, 1))
        self.assertEqual(calls, ["get", "patch", "get"])

    def test_malformed_expected_ko_is_not_sent(self):
        send = _Send()
        rep = self._run([_item(expected_detail_ko_md5=v) for v in ("x", None, "", "A" * 32)], send)
        self.assertEqual(rep["invalid"], 4)
        self.assertEqual(send.calls, [])

    def test_ko_changed_fails_the_run(self):
        report = {"errored": 0, "invalid": 0, "ko_changed": 1}
        with mock.patch.object(app, "run", return_value=report), \
                mock.patch.object(app, "_resolve_credentials", return_value=("https://x.supabase.co", "k")):
            self.assertEqual(app.main(["--files"]), 1)
            report["ko_changed"] = 0
            self.assertEqual(app.main(["--files"]), 0)


class PatchTimeoutTest(unittest.TestCase):
    """PATCH 시간 초과 → 다시 읽어 확인, 안 들어갔으면 한 번만 더 (2026-12-25)."""

    OLD = {"finding_text": "Heading.", "detail_text": None, "detail_text_ko": None}
    NEW = {"finding_text": "Heading.", "detail_text": EN, "detail_text_ko": KO}

    def _apply(self, *replies):
        """replies = (동사, 응답) 순서대로. 남거나 모자라면 실패한다."""
        left = list(replies)

        def send(verb, base, key, *, params=None, json_body=None, **_kw):
            want, reply = left.pop(0)
            self.assertEqual(verb, want)
            return reply

        with mock.patch.object(app.time, "sleep") as sleep:
            got = app.apply_item("https://x", "k", _item(), send=send)
        self.assertEqual(left, [])
        return got, sleep.call_count

    @staticmethod
    def _get(*rows):
        return "get", (200, list(rows), "")

    PATCH_OK = ("patch", (200, [{}], ""))
    TIMEOUT = ("patch", (0, None, "timeout"))

    def test_saved_despite_timeout_is_success_without_second_patch(self):
        for err in ("timeout", "http_504"):
            got, waits = self._apply(self._get(self.OLD), ("patch", (0, None, err)), self._get(self.NEW))
            self.assertEqual((got, waits), (("succeeded", ""), 1))

    def test_not_saved_is_sent_once_more(self):
        got, _ = self._apply(self._get(self.OLD), self.TIMEOUT, self._get(self.OLD), self.PATCH_OK)
        self.assertEqual(got, ("succeeded", ""))

    def test_second_failure_stays_an_error(self):
        for err in ("timeout", "http_500"):
            got, waits = self._apply(self._get(self.OLD), self.TIMEOUT, self._get(self.OLD), ("patch", (0, None, err)))
            self.assertEqual((got, waits), (("errored", f"f1: PATCH {err}"), 1))

    def test_value_changed_by_someone_else_is_not_overwritten(self):
        for now in (dict(self.OLD, detail_text=EN, detail_text_ko="다른 번역"), dict(self.NEW, finding_text="Other.")):
            got, _ = self._apply(self._get(self.OLD), self.TIMEOUT, self._get(now))
            self.assertEqual(got[0], "errored")

    def test_missing_row_or_failed_recheck_is_an_error(self):
        for reply in (self._get(), ("get", (0, None, "timeout"))):
            self.assertEqual(self._apply(self._get(self.OLD), self.TIMEOUT, reply)[0][0], "errored")

    def test_other_errors_are_not_retried(self):
        for err in ("http_400", "http_500", "ConnectionError"):
            got, waits = self._apply(self._get(self.OLD), ("patch", (0, None, err)))
            self.assertEqual((got, waits), (("errored", f"f1: PATCH {err}"), 0))


class FullReapplyTest(unittest.TestCase):
    """전체 재적용은 글마다 가장 새 값만, 라이브가 더 새것·가린 것이면 쓰지 않는다."""

    K1, K2 = KO + " 첫째.", KO + " 둘째."
    V1, V2 = _item(detail_text_ko=K1), _item(detail_text_ko=K2)

    def _run(self, live_ko, items, history, edits=(), live_en=EN):
        patched = []

        def send(verb, base, key, *, params=None, json_body=None):
            if verb == "patch":
                patched.append(json_body["detail_text_ko"])
                return 200, [{}], ""
            return 200, [{"finding_text": "Heading.", "detail_text": live_en if live_ko else None,
                          "detail_text_ko": live_ko or None}], ""

        with tempfile.TemporaryDirectory() as d:
            paths = []
            for n, item in enumerate(items):
                paths.append(Path(d) / f"{n}.json")
                paths[-1].write_text(json.dumps([item]), encoding="utf-8")
            report = app.run(paths, "https://x", "k", send=send, history=history, edit_items=list(edits))
        return report, patched

    def _history(self, *pairs):
        return {app._value(item): at for item, at in pairs}

    def test_newest_by_history_not_file_order(self):
        report, patched = self._run("", [self.V2, self.V1], self._history((self.V2, 20), (self.V1, 10)))
        self.assertEqual((patched, report["superseded"]), ([self.K2], 1))

    def test_same_time_follows_expected_chain(self):
        v2 = dict(self.V2, expected_detail_ko_md5=app.md5_text(self.V1["detail_text_ko"]))
        _, patched = self._run("", [v2, self.V1], self._history((v2, 10), (self.V1, 10)))
        self.assertEqual(patched, [self.K2])

    def test_live_older_value_is_updated_and_newest_is_left_alone(self):
        history = self._history((self.V1, 10), (self.V2, 20))
        self.assertEqual(self._run(self.K1, [self.V1, self.V2], history)[1], [self.K2])
        report, patched = self._run(self.K2, [self.V1, self.V2], history)
        self.assertEqual((patched, report["unchanged"]), ([], 1))

    def test_value_overwritten_in_place_counts_as_older(self):
        history = self._history((self.V1, 10), (self.V2, 20))
        self.assertEqual(self._run(self.K1, [self.V2], history)[1], [self.K2])

    def test_unknown_live_value_is_newer(self):
        report, patched = self._run("[이름 생략] 가린 번역이다.", [self.V1], self._history((self.V1, 10)))
        self.assertEqual((patched, report["newer_live"], report["errored"]), ([], 1, 0))

    def test_correction_prepared_on_live_is_written(self):
        v2 = dict(self.V2, expected_detail_ko_md5=app.md5_text("가린 번역이다."))
        self.assertEqual(self._run("가린 번역이다.", [v2], {})[1], [self.K2])

    def test_pre_mask_value_and_cleared_finding_are_held(self):
        mask = {"op": "mask_names", "finding_id": "f1", "spans": [], "spans_ko": [[0, 1]],
                "old_detail_md5": app.md5_text(EN), "old_detail_ko_md5": app.md5_text(self.K1)}
        for edit in (mask, {"op": "clear_detail", "finding_id": "f1"}):
            report, patched = self._run("", [self.V1], {}, [edit])
            self.assertEqual((patched, report["held_by_edit"]), ([], 1), edit["op"])
        self.assertEqual(self._run("", [self.V2], {}, [mask])[1], [self.K2])   # 가린 칸의 옛 값이 아니다

    def test_named_files_keep_the_old_behaviour(self):
        report, patched = self._run("알 수 없는 값이다.", [self.V1, self.V2], None)
        self.assertEqual(patched, [self.K1, self.K2])
        self.assertNotIn("newer_live", report)


class GitHistoryTest(unittest.TestCase):
    def test_introduction_time_comes_from_commits(self):
        def git(*args, at=0):
            date = f"{1_700_000_000 + at} +0000"
            env = dict(os.environ, GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date)
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", *args],
                           check=True, capture_output=True, env=env)

        a, b, c = _item(detail_text_ko="가이다."), _item(finding_id="f2"), _item(detail_text_ko="나이다.")
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            os.chdir(d)
            try:
                git("init", "-q")
                Path("box").mkdir()
                for at, name, items in ((100, "Z.json", [a, b]), (200, "A.json", [c]), (300, "Z.json", [a])):
                    Path("box", name).write_text(json.dumps(items), encoding="utf-8")
                    git("add", "box")
                    git("commit", "-q", "-m", "x", at=at)
                history = app.git_history("box")
            finally:
                os.chdir(cwd)
        self.assertEqual([history[app._value(x)] for x in (a, b, c)], [1_700_000_000 + n for n in (100, 100, 200)])


if __name__ == "__main__":
    unittest.main()
