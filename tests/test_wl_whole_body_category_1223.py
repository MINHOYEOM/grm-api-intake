"""번호 없는 경고서한(미승인 신약·허위표시)이 맺음말·제품 이름의 낱말 때문에 원료·무균 지적으로 분류되지 않는다."""
import unittest

import findings_extractors as fe
import grm_findings as gf

UNAPPROVED = ("This letter is to advise you that FDA reviewed your website. Based on our review, your products are "
              "unapproved new drugs introduced into interstate commerce in violation of section 505(a) of the FD&C Act. ")
CLOSING = "We advise you to review your websites and promotional materials to ensure that you are not misleading consumers."


def extract(body: str) -> list[str]:
    return [f["category_code"] for f in fe._from_warning_letter(
        {"raw_signal_id": "rs-1", "source": "FDA Warning Letter", "document_id": "d1", "firm_name": "F"},
        {"wl_body_full": body}, {})]


class WholeBodyCategoryTest(unittest.TestCase):
    def test_promotional_materials_is_not_a_material_finding(self):
        body = UNAPPROVED + CLOSING
        self.assertEqual(gf.classify_finding_category(body), "material_supplier_control")  # 낱말 분류기는 여전히 원료로 읽는다
        self.assertEqual(fe._wl_whole_body_category(body), "other_quality_system")

    def test_misbranded_letter_goes_to_labeling(self):
        body = UNAPPROVED + "Your products are also misbranded. " + CLOSING
        self.assertEqual(fe._wl_whole_body_category(body), "labeling_packaging")

    def test_homeopathic_notice_is_not_a_misbranding_charge(self):
        notice = ("Nothing in the FD&C Act exempts homeopathic drugs from any of the requirements related to "
                  "adulteration, misbranding, or FDA approval. ")
        self.assertEqual(fe._wl_whole_body_category(UNAPPROVED + notice + CLOSING), "other_quality_system")

    def test_product_name_and_claims_do_not_decide(self):
        for words in ("Your sterile eye drops are sold at https://example.test/sterile-drops.",
                      "You claim that the venom components cure cancer.",
                      "Folic acid helps make DNA, the genetic material in all cells."):
            with self.subTest(words):
                self.assertEqual(fe._wl_whole_body_category(UNAPPROVED + words), "other_quality_system")

    def test_food_adulteration_is_not_a_manufacturing_violation(self):
        for basis in ("adulterated under section 402(a)(2)(C)(i) as it becomes a component of any food",
                      "adulterated under section 501(a)(5) and lists each component"):
            with self.subTest(basis):
                self.assertEqual(fe._wl_whole_body_category(UNAPPROVED + "Your product is also " + basis + "."),
                                 "other_quality_system")

    def test_drug_listing_letter_goes_to_regulatory_reporting(self):
        body = ("Your drug listing information is inaccurate under section 510(j) of the FD&C Act. Failure to update a drug "
                "listing makes the product misbranded under section 502(o). Submit an updated drug listing file. "
                "If you receive a validation error, contact us.")
        self.assertEqual(gf.classify_finding_category(body), "validation_qualification")
        self.assertEqual(fe._wl_whole_body_category(body), "regulatory_reporting")

    def test_manufacturing_violations_keep_the_keyword_category(self):
        for body in (UNAPPROVED + "You failed to test each component under CGMP requirements.",
                     UNAPPROVED + "Your drugs are adulterated because each component was not tested.",
                     "You failed to qualify your supplier of raw material."):
            with self.subTest(body):
                self.assertEqual(fe._wl_whole_body_category(body), gf.classify_finding_category(body))
                self.assertEqual(fe._wl_whole_body_category(body), "material_supplier_control")

    def test_extractor_uses_the_rule_only_for_unnumbered_letters(self):
        self.assertEqual(extract(UNAPPROVED + CLOSING), ["other_quality_system"])
        numbered = ("1. Your firm failed to test samples of each component for identity (21 CFR 211.84(d)(1)). "
                    "2. Your firm failed to establish an adequate quality control unit (21 CFR 211.22(a)). ")
        self.assertIn("material_supplier_control", extract(numbered + UNAPPROVED))


if __name__ == "__main__":
    unittest.main()
