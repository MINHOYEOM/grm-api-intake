"""경고서한 분류: FDA 의 정형 위반 문장이 앞 480자의 낱말보다 먼저다. 다른 기관이 쓰는 공용 규칙은 그대로다."""
import unittest

import findings_extractors as fe
import grm_findings as gf

QU = ("Your firm’s quality control unit failed to exercise its responsibility to ensure drug products manufactured are in "
      "compliance with CGMP (21 CFR 211.22). Your QU failed to ensure adequate investigations and complaint handling.")
PV = ("Your firm failed to establish adequate written procedures for production and process control designed to assure that "
      "the drug products you manufacture have the identity, strength, quality, and purity they purport (21 CFR 211.100(a)). ")


class ChargeCategoryTest(unittest.TestCase):
    def check(self, text, before, after):
        self.assertEqual(fe._wl_charge_category(text, before), after)

    def test_charge_sentence_beats_a_stray_word(self):
        self.check(QU, "deviation_capa", "quality_unit_oversight")
        self.check(PV + "Your batch records lacked parameters.", "documentation_records", "process_validation")
        self.check("Your firm failed to withhold from use each lot of components until the lot had been released for use by the "
                   "quality control unit (21 CFR 211.84(a)).", "quality_unit_oversight", "material_supplier_control")

    def test_narrower_charge_is_kept(self):
        self.check(QU, "data_integrity", "data_integrity")
        self.check(PV + "You did not validate the processes used to clean equipment.", "cleaning_validation", "cleaning_validation")
        self.check(PV + "You also failed to validate sterilization (21 CFR 211.113(b)).", "aseptic_sterility_assurance",
                   "aseptic_sterility_assurance")

    def test_outsourcing_facility_and_website(self):
        self.check("Your facility did not submit adverse event reports to FDA in accordance with the content and format "
                   "requirements.", "equipment_facility", "regulatory_reporting")
        self.check("Some of your facility’s drug products did not include the following on the label: “This is a compounded "
                   "drug.”", "equipment_facility", "labeling_packaging")
        site = "FDA reviewed your website and observed claims about an FDA-registered facility. "
        self.check(site + "The products are misbranded under sections 502(a) and 502(bb).", "equipment_facility",
                   "labeling_packaging")
        self.check(site + "Our investigators also saw misbranded products, section 502(a).", "equipment_facility",
                   "equipment_facility")

    def test_no_charge_sentence_changes_nothing(self):
        self.check("Your facility had peeling paint above the filling line.", "equipment_facility", "equipment_facility")

    def test_shared_word_rule_is_untouched(self):
        # 483·HC 등은 공용 낱말 규칙만 쓴다. 이 규칙이 거기로 번지면 이미 공개된 다른 기관 글의 분류가 바뀐다.
        self.assertFalse(hasattr(gf, "_wl_charge_category"))
        self.assertEqual(gf.classify_finding_category(PV + "Your batch records lacked parameters."), "documentation_records")


if __name__ == "__main__":
    unittest.main()
