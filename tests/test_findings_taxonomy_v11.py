"""grm-finding-taxonomy/v11 — 캐치올로 떨어지기 직전에만 보는 마지막 단계."""
import unittest
from unittest import mock

import findings_reclassify_service as rs
import grm_findings as gf

OTHER = "other_quality_system"
CANADA = {
    "documentation_records": "The handling of standard operating procedures for good manufacturing practices was inadequate.",
    "quality_unit_oversight": "The implementation of a self-inspection program was inadequate.",
    "qc_lab_controls": "The receipt, preparation, and/or handling of reagents and culture media was inadequate.",
    "contamination_control": "The written sanitation program for clean areas was inadequate.",
    "computer_system_validation": "The electronic system was not validated for its intended use.",
    "data_integrity": "The controls put in place for electronic signatures were inadequate.",
    "environmental_monitoring": "The airborne particle monitoring system was inadequate.",
    "process_validation": "Critical production processes were not validated.",
    "equipment_facility": 'The "Water for Injection" was not produced, stored or distributed to prevent microbial growth.',
    "training_personnel": "The education, experience, and/or oversight of the individual in charge of the "
                          "manufacturing department was inadequate.",
}
RECALL = "가나다환: 중금속(카드뮴) 부적합"


def row(fid, text, category, source="Health Canada Inspection", doc="gmp-inspection", version=gf.TAXONOMY_VERSION):
    return {"finding_id": fid, "source": source, "document_type": doc, "finding_text": text,
            "category_code": category, "taxonomy_version": version}


class LastStepTest(unittest.TestCase):
    def test_version(self):
        self.assertEqual(gf.TAXONOMY_VERSION, "grm-finding-taxonomy/v11")
        self.assertIn("grm-finding-taxonomy/v10", gf.TAXONOMY_VERSIONS)
        self.assertEqual({code for code, _ in gf._LAST_STEP_RULES}, set(CANADA))

    def test_fixed_canadian_sentences(self):
        for code, text in CANADA.items():
            with self.subTest(code=code):
                self.assertEqual(gf.classify_finding_category(text), code)
                with mock.patch.object(gf, "_LAST_STEP_RULES", ()):
                    self.assertEqual(gf.classify_finding_category(text), OTHER)

    def test_only_the_opening_sentence_counts(self):
        self.assertEqual(gf.classify_finding_category("A note. " + CANADA["process_validation"]), OTHER)

    def test_undecided_sentences_stay(self):
        for text in ("The company's visual inspection of filled containers was inadequate.",
                     "The control of quarantine areas was inadequate.",
                     "The company's oversight of the contracted party was inadequate."):
            self.assertEqual(gf.classify_finding_category(text), OTHER)

    def test_earlier_rules_win(self):
        text = CANADA["documentation_records"] + " Employees did not receive training."
        self.assertEqual(gf.classify_finding_category(text), "training_personnel")
        self.assertEqual(gf.classify_finding_category("가나다정: 안정성 시험 함량 부적합", "recall-quality"),
                         gf.classify_finding_category("가나다정: 안정성 시험 함량 부적합"))

    def test_recall_reason_needs_the_document_type(self):
        self.assertEqual(gf.classify_finding_category(RECALL, "recall-quality"), "complaint_recall")
        for doc in ("", "gmp-inspection", "admin-action"):
            self.assertEqual(gf.classify_finding_category(RECALL, doc), OTHER)
        self.assertEqual(gf.classify_finding_category("가나다정: 재평가 결과 유용성 미입증", "recall-quality"), OTHER)


class IngestTest(unittest.TestCase):
    def test_new_recall_records_use_the_same_answer(self):
        signal = {"raw_signal_id": "r1", "source": "MFDS", "source_kind": "recall-quality", "document_id": "recall-1"}
        finding = gf.finding_from_raw_signal(signal, finding_text=RECALL)
        self.assertEqual((finding["document_type"], finding["category_code"]), ("recall-quality", "complaint_recall"))


class ReclassifyTest(unittest.TestCase):
    def test_stored_recall_rows_are_included_but_other_korean_rows_are_not(self):
        plan = rs.plan_reclassification([
            row("a", RECALL, OTHER, "MFDS", "recall-quality"), row("b", RECALL, OTHER, "MFDS", "gmp-inspection"),
            row("c", CANADA["data_integrity"], OTHER, "FDA Warning Letter", "warning-letter")])
        self.assertEqual([(p["finding_id"], p["new_category"]) for p in plan], [("a", "complaint_recall")])

    def test_changes_only_leaves_version_stamps_alone(self):
        rows = [row("a", CANADA["data_integrity"], OTHER, version="grm-finding-taxonomy/v10"),
                row("b", "Your firm lacks training records.", gf.classify_finding_category("Your firm lacks training records."),
                    version="grm-finding-taxonomy/v10")]
        with mock.patch.object(rs, "fetch_findings_for_reclassification", return_value=rows), \
                mock.patch.object(rs, "fetch_applied_category_keep", return_value={}):
            both, only = (rs.run_reclassify("https://x.example", "k", dry_run=True, changes_only=c) for c in (False, True))
        self.assertEqual((both["changes_planned"], only["changes_planned"], only["category_changes"]), (2, 1, 1))


if __name__ == "__main__":
    unittest.main()
