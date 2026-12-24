"""OpenFDA 의약품 회수가 업체 이름에 든 낱말(Medical Devices·Cosmetic)로 Unrelated 가 되지 않는지."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collect_intake as ci  # noqa: E402

# D-0554-2026 원문 — 업체 이름이 제품 설명(Distributed by …)에도 들어 있다.
LIDOCAINE = (
    "Lidocaine HCl Injection USP, 25x5 mL, Single-Dose Ampules, Rx Only, Distributed by: Spectra Medical "
    "Devices, LLC, Wilmington, Made in S. Korea, NDC 65282-1605-1",
    "Lack of Assurance of Sterility", "Spectra Medical Devices, Llc", "USA Nationwide", "Drugs",
)
# D-0184-2027 원문
ACNE_WASH = (
    "shield labs BODY ACNE WASH (benzoyl peroxide10%), 8.5 fl oz / 250 mL bottles, Distributed by Shield Skin "
    "LLC, Miami, FL 333130 UPC 1 991284 72073 2",
    "CGMP Deviations", "Advanced Cosmetic Research Laboratories, Inc.", "NY only", "Drugs",
)


class RecallFirmNameRelevanceTest(unittest.TestCase):
    def test_old_rule_dropped_both_recalls(self):
        for case in (LIDOCAINE, ACNE_WASH):
            with self.subTest(firm=case[2]):
                self.assertEqual(ci.compute_document_relevance(*case), "Unrelated")

    def test_firm_name_words_no_longer_drop_drug_recalls(self):
        for case in (LIDOCAINE, ACNE_WASH):
            with self.subTest(firm=case[2]):
                self.assertNotEqual(ci.recall_relevance(*case), "Unrelated")

    def test_exclusion_from_product_text_itself_still_holds(self):
        # 제품 설명 자체가 의료기기면 이름을 지워도 그대로 Unrelated.
        case = ("Infusion pump tubing set, medical device", "Device malfunction", "Acme Medical Devices, Inc.",
                "USA", "Devices")
        self.assertEqual(ci.recall_relevance(*case), "Unrelated")

    def test_non_unrelated_verdicts_are_untouched(self):
        case = ("Metformin ER tablets", "CGMP Deviations: nitrosamine impurity", "Cosmetic Pharma Ltd",
                "USA", "Drugs")
        self.assertEqual(ci.recall_relevance(*case), ci.compute_document_relevance(*case))

    def test_strip_firm_name_removes_core_name_without_suffix(self):
        out = ci._strip_firm_name("Distributed by: Spectra Medical Devices, LLC, Wilmington",
                                  "Spectra Medical Devices, Llc")
        self.assertNotIn("Medical Devices", out)
        self.assertIn("Wilmington", out)

    def test_recall_item_uses_firm_safe_relevance(self):
        product, reason, firm, dist, ptype = LIDOCAINE
        item = ci._recall_to_item({
            "recall_number": "D-0554-2026", "classification": "Class II", "product_description": product,
            "reason_for_recall": reason, "recalling_firm": firm, "distribution_pattern": dist,
            "report_date": "20260610", "product_type": ptype,
        }, "https://api.fda.gov/drug/enforcement.json")
        self.assertNotEqual(item.qa_relevance, "Unrelated")


if __name__ == "__main__":
    unittest.main()
