"""번호 항목 뒤의 미승인 신약·허위표시·목록 등록 절은 앞 제조 위반과 갈라진다 (2026-12-25)."""
import json
import unittest

import collect_intake as ci
import findings_extractors as fe
import findings_store
import raw_body_followup as rbf
import wl_reextract as wr
from tests.test_wl_block_truncation import _wl_findings

GMP = ("CGMP Violations 1. Your firm failed to test each batch of drug product (21 CFR 211.165(a)). You released product untested. "
       "2. Your firm failed to establish a stability program (21 CFR 211.166(a)). You lack stability data. ")
DRUG = ("“Balm A” is a drug as defined by section 201(g)(1) of the FD&C Act because it is intended for use in the cure of disease. "
        "It is introduced without an approved application in violation of section 505(a). ")
CLAIM = "“Balm A” is a “drug” under section 201(g)(1). “Relieves pain with sterile components” [from the product label] "
LABEL = "“Balm A” is misbranded under section 502(f)(1) of the FD&C Act because the labeling fails to bear adequate directions. "
LISTING = "Section 510(j) of the FD&C Act and 21 CFR Part 207 require that every drug be listed. You failed to list it. "
END = "Conclusion The violations cited are not all-inclusive. Sincerely"


INTRO = ("The FDA inspected your drug manufacturing facility, Example Co., at 1 Example Road, from May 1 to 14, 2026. "
         "This warning letter summarizes significant violations of CGMP regulations for finished pharmaceuticals. ")


def rows(body):
    full = ci._extract_wl_body_full(
        f"<p>WARNING LETTER Dear Ms. Doe: {INTRO}{body}</p><footer>Content current as of: 12/15/2026</footer>")
    raw = {"firm": "Example Co.", "posted_date": "12/15/2026", "letter_date": "12/11/2026", "url": "https://www.fda.gov/x",
           "issuing_office": "Center for Drug Evaluation and Research (CDER)", "subject": "CGMP/Finished Pharmaceuticals/Adulterated"}
    item = rbf.rebuild_wl_item(raw, excerpt=(full.main[:1500], "ok"), full=(full, "ok"), record_tier=False)
    return fe.findings_from_raw_signal(
        findings_store.raw_signal_from_intake_item(item) | {"raw_json": json.dumps(item.raw_payload)})


class DrugSectionTest(unittest.TestCase):
    def test_drug_sections_leave_the_last_gmp_item(self):
        out = rows(GMP + "Unapproved New Drug Violations " + DRUG + "Misbranded Drug Violations " + LABEL + END)
        self.assertEqual(4, len(out))
        self.assertTrue(out[1]["finding_text"].endswith("You lack stability data."))
        self.assertEqual("stability_storage", out[1]["category_code"])
        self.assertTrue(out[2]["finding_text"].startswith("“Balm A” is a drug"))
        self.assertTrue(out[3]["finding_text"].startswith("“Balm A” is misbranded"))

    def test_a_singular_heading_is_a_heading_too(self):
        for head in ("Misbranded Drug Violation ", "Misbranding Violation ", "Unapproved New Drug Charge "):
            with self.subTest(head):
                out = rows(GMP + head + LABEL + END)
                self.assertEqual(3, len(out))
                self.assertTrue(out[1]["finding_text"].endswith("You lack stability data."))
                self.assertTrue(out[2]["finding_text"].startswith("“Balm A” is misbranded"))
        # 본문 속의 단수 표현은 제목이 아니다
        out = rows(GMP + "This is a misbranding violation. You must correct it. " + END)
        self.assertEqual(2, len(out))

    def test_words_before_the_heading_go_with_it(self):
        for lead, body in (("Establishment Registration and Drug Listing Violations ", LISTING),
                           ("External Analgesics Misbranded Drug Violations ", LABEL),
                           ("Registration and Listing Misbranding Violations ", LISTING)):
            with self.subTest(lead):
                out = rows(GMP + lead + body + END)
                self.assertEqual(3, len(out))
                self.assertTrue(out[1]["finding_text"].endswith("You lack stability data."))

    def test_claims_under_a_grouped_heading_stay_with_their_violation(self):
        for grouped in ("Unapproved New Drug and Misbranding Violations ",
                        "Unapproved New Drug Violations and Misbranded Drug Violations "):
            with self.subTest(grouped):
                out = rows(GMP + grouped + CLAIM + "Unapproved New Drug Violations " + DRUG
                           + "Misbranded Drug Violations " + LABEL + END)
                self.assertEqual(4, len(out))
                self.assertIn("from the product label", out[2]["finding_text"])
                self.assertIn("section 505(a)", out[2]["finding_text"])
        out = rows(GMP + "Unapproved New Drug and Misbranding Violations Unapproved New Drug Violations " + DRUG + END)
        self.assertTrue(out[2]["finding_text"].startswith("“Balm A”"))

    def test_a_repeated_heading_continues_the_same_violation(self):
        out = rows(GMP + "Unapproved New Drug Violations " + CLAIM + "Unapproved New Drug Violations " + DRUG + END)
        self.assertEqual(3, len(out))
        out = rows(GMP + "Unapproved New Drug Violations " + DRUG + "Sunscreen Unapproved New Drug Violations "
                   + DRUG.replace("Balm A", "Sun B") + END)
        self.assertEqual(4, len(out))

    def test_the_comparison_switch_restores_the_old_split(self):
        letter = GMP + "Unapproved New Drug Violations " + DRUG + END
        with wr.legacy_1210("drug_section"):
            self.assertEqual(2, len(rows(letter)))
        self.assertEqual(3, len(rows(letter)))

    def test_product_wording_does_not_become_a_manufacturing_category(self):
        out = rows(GMP + "Unapproved New Drug Violations “Sterile component contamination cleaning equipment” is a drug. " + DRUG
                   + "Misbranded Drug Violations “Sterile component cleaning equipment” is misbranded. " + LABEL
                   + "Drug Listing Violations " + LISTING + END)
        for row in out[2:]:
            self.assertIn(row["category_code"], fe._WL_SECTION_CATEGORIES)
        self.assertEqual(["labeling_packaging", "labeling_packaging", "regulatory_reporting"], [r["category_code"] for r in out[2:]])

    def test_the_same_kind_of_violation_gets_one_category(self):
        """[2026-12-26] 502(ee) 허위표시와 미승인 신약이 '기타'로 빠지지 않는다."""
        ee = "“Balm A” is misbranded under section 502(ee) of the FD&C Act because it does not comply with section 505G. "
        for heading, body in (("Unapproved New Drug Violations ", DRUG), ("Misbranded Drug Violations ", ee),
                              ("Unapproved New Drug and Misbranding Violations ", DRUG + ee)):
            with self.subTest(heading):
                self.assertEqual("labeling_packaging", rows(GMP + heading + body + END)[2]["category_code"])

    def test_the_same_words_inside_a_sentence_do_not_split(self):
        out = rows(GMP + "We also reviewed Misbranding Violations described in our earlier letter. " + END)
        self.assertEqual(2, len(out))
        self.assertTrue(out[1]["finding_text"].endswith("described in our earlier letter."))
        out = rows(GMP + "See unapproved new drug violations “Balm A” discussed below. " + END)
        self.assertEqual(2, len(out))

    def test_example_list_stops_at_a_section_heading(self):
        text = ("1. Your firm failed to follow the protocol. Examples of this failure include: 1. Subject A was dosed. "
                "2. Subject B was dosed. Misbranded Drug Violations “Balm A” is misbranded under section 502(a).")
        flags = fe._wl_example_list_flags(text)
        self.assertEqual(len(fe._split_wl_violation_blocks(text)), len(flags))
        self.assertFalse(flags[-1])


class SterilizingEquipmentTest(unittest.TestCase):
    def test_a_label_on_the_sterilizing_unit_is_not_a_labeling_violation(self):
        for text in ("Your firm used an unsuitable (b)(4) unit to sterilize bulk drug solutions. The label on the (b)(4) unit states: “Not for patient care.”",
                     "Your firm failed to conduct (b)(4) testing on (b)(4) used to sterilize drug products."):
            self.assertEqual("aseptic_sterility_assurance", fe._wl_subject_category(text))
        self.assertEqual("", fe._wl_subject_category("Your drug products are misbranded because the label lacks directions."))
        self.assertEqual("", fe._wl_subject_category("Your firm used heat to sterilize the vials. The drug products were labeled wrongly."))


class EvidenceBeforeHeadingTest(unittest.TestCase):
    """번호 없이 소제목으로만 나뉜 서한 — 첫 절이 '위 근거'를 가리키면 그 근거가 지적에 남아야 한다(12-26)."""

    LEAD = ('This letter concerns your firm\'s eye drops. FDA has safety concerns about this product. Examples of claims that '
            'provide evidence of the intended use include: \u201cRelief for dry eyes, as seen in news reporting\u201d [from your website] ')
    UNAPPROVED = ("Based on the above evidence of intended use, your eye drops are intended for use as a drug. The product is an "
                  "unapproved new drug under section 505(a) of the FD&C Act, 21 U.S.C. 355(a). ")
    MISBRANDED = "Your sterile eye drops are misbranded under section 502(ee) of the FD&C Act, 21 U.S.C. 352(ee)."

    def body(self, unapproved=None):
        return (self.LEAD + "Unapproved New Drug Violations " + (unapproved or self.UNAPPROVED)
                + "Misbranded Drug Violations " + self.MISBRANDED)

    def test_evidence_stays_in_first_finding_only(self):
        rows = _wl_findings(self.body())
        self.assertEqual([r["finding_text"] for r in rows],
                         [self.LEAD + self.UNAPPROVED.strip(), self.MISBRANDED])

    def test_nothing_of_the_old_whole_letter_is_missing(self):
        texts = [r["finding_text"] for r in _wl_findings(self.body())]
        self.assertEqual(rbf.missing_sentences(self.body(), texts), [])

    def test_quoted_product_words_do_not_set_the_category(self):
        self.assertEqual([r["category_code"] for r in _wl_findings(self.body())], ["labeling_packaging"] * 2)

    def test_opening_is_still_dropped_when_first_section_does_not_point_above(self):
        own = self.UNAPPROVED.replace("Based on the above evidence of intended use,", "Based on a review of your website,")
        self.assertEqual([r["finding_text"] for r in _wl_findings(self.body(own))], [own.strip(), self.MISBRANDED])

    def test_numbered_letter_is_unchanged(self):
        body = ("Opening words of the letter. 1. Your firm failed to test each batch (21 CFR 211.165(a)). "
                "2. Your firm failed to clean equipment (21 CFR 211.67(a)). Unapproved New Drug Violations " + self.UNAPPROVED)
        texts = [r["finding_text"] for r in _wl_findings(body)]
        self.assertEqual(len(texts), 3)
        self.assertFalse(any("Opening words" in t for t in texts))


class ProductObtainedByFdaTest(unittest.TestCase):
    def test_every_rule_takes_part_in_choosing_letters_for_the_preview(self):
        self.assertEqual(set(wr._LEGACY), set(wr.CAUSES))

    """FDA 가 제품을 직접 구한 사실은 머리말에만 있다 — 소제목으로만 나뉜 서한에서 그 사실이 지적에 남아야 한다(12-26)."""

    OPENING = "FDA Review Violations were identified and documented during a review of your website in May 2026. "
    FACTS = ("In addition, FDA obtained a sample of your \u201cBalm A\u201d through your website. ",
             "In addition, FDA attempted to purchase \u201cBalm A\u201d through your website, but instead received \u201cBalm B\u201d from your firm. ",
             "In addition, FDA purchased \u201cBalm A\u201d through your website. ")
    FIRST = "Based on a review of your website, \u201cBalm A\u201d is a drug under section 201(g)(1) of the FD&C Act. "
    SECOND = "\u201cBalm A\u201d is misbranded under section 502(a) of the FD&C Act, 21 U.S.C. 352(a)."

    def body(self, fact):
        return (self.OPENING + fact + "Unapproved New Drug Violations " + self.FIRST + "Misbranded Drug Violations " + self.SECOND)

    def test_the_fact_stays_in_the_first_finding(self):
        for fact in self.FACTS:
            with self.subTest(fact):
                texts = [r["finding_text"] for r in _wl_findings(self.body(fact))]
                self.assertEqual(texts, [self.OPENING + fact + self.FIRST.strip(), self.SECOND])
                self.assertEqual(rbf.missing_sentences(self.body(fact), texts), [])

    def test_other_openings_are_still_dropped(self):
        for fact in ("", "This review was conducted as part of FDA\u2019s public health responsibility. ",
                     "You obtained a sample of your product. "):
            with self.subTest(fact):
                self.assertEqual([r["finding_text"] for r in _wl_findings(self.body(fact))], [self.FIRST.strip(), self.SECOND])

    def test_the_fact_inside_a_section_does_not_pull_in_the_opening(self):
        body = self.body("") + " FDA obtained a sample of this product."
        self.assertTrue(_wl_findings(body)[0]["finding_text"].startswith("Based on a review"))

    def test_numbered_letter_is_unchanged(self):
        body = self.OPENING + self.FACTS[0] + ("1. Your firm failed to test each batch (21 CFR 211.165(a)). "
                                               "2. Your firm failed to clean equipment (21 CFR 211.67(a)). "
                                               "Unapproved New Drug Violations " + self.FIRST
                                               + "Misbranded Drug Violations " + self.SECOND)
        texts = [r["finding_text"] for r in _wl_findings(body)]
        self.assertEqual(len(texts), 4)
        self.assertFalse(any("obtained" in t for t in texts))


class LeadInOnlyMissingTest(unittest.TestCase):
    def test_confirmed_lead_ins_and_titles_are_not_content(self):
        item = "Your firm failed to thoroughly investigate any unexplained discrepancy (21 CFR 211.192)."
        for lead in ("our investigators observed specific violations and deviations including, but not limited to, the following: "
                     "Finished Drug Violations 1. ",
                     "our investigator observed specific violations and deviations including, but not limited to, the following: "
                     "Active Pharmaceutical Ingredient CGMP Deviations 1. "):
            self.assertEqual(rbf.missing_sentences("During our inspection, " + lead + item, [item]), [])
        self.assertEqual(len(rbf.missing_sentences("Rodents were seen in the warehouse. " + item, [item])), 1)


if __name__ == "__main__":
    unittest.main()
