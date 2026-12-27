"""회신 평가나 제품 글의 번호만 읽어 서한의 위반이 통째로 빠지던 두 경우 (2026-12-27)."""
import unittest

import findings_extractors as fe
import wl_reextract as wr
from tests.test_wl_drug_section_1225 import END, rows

LEAD = "Based on this inspection, it appears you produced drugs that violate the FDCA. B. Violations of the FDCA Adulterated Drug Products "
INSANITARY = ("FDA investigators noted that drug products intended to be sterile were prepared under insanitary conditions, causing them to be "
              "adulterated under section 501(a)(2)(A) of the FDCA. For example: An operator leaned into the ISO 5 hood. ")
CGMP = ("FDA investigators also noted CGMP violations at your facility. The violations include, for example: "
        "Your firm failed to establish an adequate system for monitoring environmental conditions (21 CFR 211.42(c)(10)(iv)). "
        "Your firm failed to thoroughly investigate any unexplained discrepancy (21 CFR 211.192). "
        "Outsourcing facilities must comply with CGMP requirements under section 501(a)(2)(B) of the FDCA. ")
REPLY = ("C. Corrective Actions We have reviewed your responses to the Form FDA 483. Some appear deficient: "
         "1. In your response to observation 1, you did not provide the revised procedure for our review. "
         "2. In your response to observation 2, you failed to provide the training records of your operators. ")


def texts(body):
    return [f["finding_text"] for f in rows(body)]


class UnnumberedViolationsTest(unittest.TestCase):
    def test_violations_before_the_reply_section_are_kept(self):
        out = rows(LEAD + INSANITARY + CGMP + REPLY + END)
        self.assertEqual(5, len(out))
        self.assertTrue(out[0]["finding_text"].startswith("In your response to observation 1"))   # 이미 있던 글의 순번은 그대로
        self.assertEqual(INSANITARY.strip(), out[2]["finding_text"])
        self.assertEqual(["21 CFR 211.42(c)(10)(iv)"], out[3]["cfr_refs"])
        self.assertTrue(out[4]["finding_text"].endswith("(21 CFR 211.192)."))

    def test_letters_with_numbered_violations_are_left_alone(self):
        items = "1. Your firm failed to test each batch before release (21 CFR 211.165(a)). "
        self.assertEqual([], fe._wl_unnumbered_violations(LEAD + INSANITARY + CGMP + items + REPLY))
        self.assertEqual([], fe._wl_unnumbered_violations(LEAD + INSANITARY + CGMP))

    def test_rule_takes_part_in_the_preview(self):
        body = LEAD + INSANITARY + CGMP + REPLY + END
        with wr.legacy_1210("unnumbered"):
            self.assertEqual(2, len(texts(body)))
        self.assertEqual(set(wr._LEGACY), set(wr.CAUSES))


class NumbersInClaimsTest(unittest.TestCase):
    CHARGE = "Based on our review, these products are unapproved new drugs sold in violation of section 505(a) of the FD&C Act. "
    CLAIMS = "Some examples of the claims on your website that establish the intended use include: “Best oils . . . 2. Antiviral” . . . ROSEMARY "

    def test_product_list_with_unpaired_marks_keeps_the_letter_whole(self):
        out = rows(self.CHARGE + self.CLAIMS + "OIL . . . 1. Antiviral . . . CLOVE OIL 2. Antiviral . . . LEMON OIL” [from your website] " + END)
        self.assertEqual(1, len(out))
        self.assertIn("unapproved new drugs", out[0]["finding_text"])

    def test_violation_items_after_the_claims_still_split(self):
        out = texts(self.CHARGE + self.CLAIMS + "OIL. 1. Your firm failed to test each batch (21 CFR 211.165(a)). "
                    "2. Your firm failed to keep records (21 CFR 211.180(a)). " + END)
        self.assertIn("Your firm failed to test each batch (21 CFR 211.165(a)).", out)

    def test_broadcast_advertisement_is_labeling(self):
        out = rows("FDA has reviewed the Direct-to-Consumer broadcast advertisement for a sterile immune globulin. The advertisement misbrands "
                   "the drug within the meaning of the FD&C Act. " + END)
        self.assertEqual("labeling_packaging", out[0]["category_code"])



ITEMS = ("1. Your firm failed to test each batch before release (21 CFR 211.165(a)). "
         "2. Your firm failed to clean equipment at appropriate intervals (21 CFR 211.67(a)). ")
UNLICENSED = ("During an inspection of your firm, FDA documented your manufacture of a human umbilical cord derived cellular product. "
              "Therefore, your products are biological products as defined in section 351(i) of the PHS Act [42 U.S.C. 262(i)]. "
              "None of your products are the subject of an approved biologics license application (BLA), nor is there an IND in effect for any of them. "
              "Based on this information, your actions have violated the FD&C Act and the PHS Act.")
CGMP_LEAD = " Additionally, during the inspection, FDA investigators documented evidence of significant deviations from CGMP, including the following: "
CONDITION = ("During the inspection, the FDA investigator noted that drug products produced by your firm failed to meet the conditions of section 503A. "
             "Specifically, your firm did not receive valid prescriptions for individually-identified patients.")
CHARGE = ("You failed to ensure that the investigation was conducted according to the investigational plan [21 CFR 312.60]. "
          "You failed to adhere to these requirements. Specifically:")


class OpeningViolationsTest(unittest.TestCase):
    """첫 번호 항목 앞에 번호 없이 적힌 위반."""

    def test_unlicensed_biologic_is_kept_after_the_numbered_items(self):
        out = rows(UNLICENSED + CGMP_LEAD + ITEMS + END)
        self.assertEqual(3, len(out))
        self.assertTrue(out[0]["finding_text"].startswith("Your firm failed to test each batch"))
        self.assertEqual(UNLICENSED, out[2]["finding_text"])
        self.assertEqual("labeling_packaging", out[2]["category_code"])

    def test_failed_condition_section_is_kept_unless_it_is_numbered(self):
        head = "B. Failure to Meet the Conditions of Section 503A " + CONDITION
        self.assertEqual(CONDITION, texts(head + " Specific violations are described below. C. Violations of the FDCA include: " + ITEMS + END)[-1])
        numbered = head + " For example, the investigator noted: " + ITEMS
        self.assertEqual([], fe._wl_opening_violations(numbered + "Specific violations are described below. " + END))

    def test_refused_inspection_is_kept(self):
        refusal = ("Your firm limited and delayed the FDA inspection as follows: Records were withheld for two days. "
                   "Such drugs are adulterated under section 501(j) of the FD&C Act.")
        self.assertEqual(refusal, texts(refusal + CGMP_LEAD + ITEMS + END)[-1])

    def test_charge_is_joined_to_the_first_case(self):
        cases = ("1. The plan required a safety test at Visit 2. Subject (b)(6) did not receive the test. "
                 "2. The plan required eligibility review. Subject (b)(6) did not undergo the review. ")
        out = rows("We wish to emphasize the following: " + CHARGE + " " + cases + END)
        self.assertEqual(2, len(out))
        self.assertTrue(out[0]["finding_text"].startswith(CHARGE + " The plan required a safety test"))
        self.assertIn("21 CFR 312.60", out[0]["cfr_refs"])
        self.assertTrue(out[1]["finding_text"].startswith("The plan required eligibility review"))

    def test_rules_take_part_in_the_preview(self):
        body = UNLICENSED + CGMP_LEAD + ITEMS + END
        with wr.legacy_1210("unlicensed"):
            self.assertEqual(2, len(rows(body)))


class OtherSectionsTest(unittest.TestCase):
    """다른 위반의 끝에 묻혀 있던, 제목만 있는 절."""

    NEW_DRUG = "Your sanitizer is an unapproved new drug marketed in violation of section 505(a) of the FD&C Act, 21 U.S.C. 355(a)."
    FIELD_ALERT = "You did not submit a Field Alert Report within three working days as required by 21 CFR 314.81(b)(1)(ii)."
    DENIED = "Your firm denied investigators access to two storage areas. Your drugs are adulterated under section 501(j) of the FD&C Act."

    def test_titled_sections_are_split_with_their_own_category(self):
        out = rows(ITEMS + "Unapproved New Drug Products " + self.NEW_DRUG + " Field Alert Reporting " + self.FIELD_ALERT
                   + " Access to Information During Inspection " + self.DENIED + " " + END)
        self.assertEqual([self.NEW_DRUG, self.FIELD_ALERT, self.DENIED], [r["finding_text"] for r in out[2:]])
        self.assertEqual(["labeling_packaging", "regulatory_reporting", "documentation_records"], [r["category_code"] for r in out[2:]])

    def test_title_words_inside_a_sentence_do_not_split(self):
        self.assertEqual(2, len(texts(ITEMS + "This also concerns Unapproved New Drug Products You make. " + END)))

    def test_single_numbered_violation_is_split_from_the_section(self):
        first = ITEMS.split(" 2. ")[0]
        self.assertEqual([first[3:], self.NEW_DRUG], texts(first + " Unapproved New Drug Products " + self.NEW_DRUG + " " + END))

    def test_single_footnote_number_does_not_split(self):
        self.assertEqual([], fe._wl_item_and_section_anchors("Your firm failed. 1. We note the guidance. Unapproved New Drug Products " + self.NEW_DRUG))


class ManualSpansTest(unittest.TestCase):
    def test_span_is_cut_from_the_stored_letter(self):
        self.assertEqual("b c d", fe._wl_span("a b c d e", "b", "d"))
        self.assertEqual("", fe._wl_span("a b c", "b", "x"))
        self.assertEqual("", fe._wl_span("a b c", "x", "c"))

    def test_table_is_well_formed(self):
        for document_id, spans in fe.WL_SPANS.items():
            self.assertRegex(document_id, r"^[0-9a-f]{12}$")
            for heading, start, end in spans:
                self.assertTrue(len(start) >= 60 and len(end) >= 60 and isinstance(heading, str))
        self.assertLessEqual(fe.WL_SPANS_ONLY, set(fe.WL_SPANS))


if __name__ == "__main__":
    unittest.main()
