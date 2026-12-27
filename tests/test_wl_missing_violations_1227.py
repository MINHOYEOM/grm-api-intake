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


if __name__ == "__main__":
    unittest.main()
