"""grm-finding-taxonomy/v11 — 캐치올로 떨어지기 직전에만 보는 마지막 단계."""
import unittest
from unittest import mock

import findings_extractors as fe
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
FDA_483 = (
    ("deviation_capa", "Preventive actions were not implemented."),
    ("qc_lab_controls", "The analytical methods used are not appropriate."),
    ("aseptic_sterility_assurance", "The ISO 5 hood is located in an unclassified room."),
    ("process_validation", "Processes whose results cannot be fully verified are not controlled."),
    ("documentation_records", "Entries are not made concurrently with each step."),
    ("quality_unit_oversight", "The organizational structure is not defined."),
    ("regulatory_reporting", "An adverse drug experience was not sent to FDA in time."),
    ("documentation_records", "Critical documents are not kept."),
    ("contamination_control", "Drugs were held under insanitary conditions."),
    ("stability_storage", "Products are not stored under appropriate conditions."),
    ("environmental_monitoring", "Non-viable particles are not counted."),
    ("training_personnel", "Not all staff are trained for assigned tasks."),
)
MFDS_GMP = (
    ("regulatory_reporting", "의약품 재평가 자료 미제출"),
    ("data_integrity", "데이터완전성 관리 미흡"),
    ("computer_system_validation", "접근권한 관리 미흡"),
    ("material_supplier_control", "수탁업체 평가 미흡"),
    ("quality_unit_oversight", "GMP 위원회 운영 미흡"),
    ("aseptic_sterility_assurance", "멸균 조건 관리 미흡"),
    ("documentation_records", "작업 내용을 기록할 것"),
    ("qc_lab_controls", "입고시험 일부 미실시"),
    ("equipment_facility", "방충 관리 미흡"),
)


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


class LastStepByDocumentTest(unittest.TestCase):
    def test_every_rule_has_an_example(self):
        rules = gf._LAST_STEP_BY_DOCUMENT
        self.assertEqual([c for c, _ in rules["483"]], [c for c, _ in FDA_483])
        self.assertEqual([c for c, _ in rules["gmp-inspection"]], [c for c, _ in MFDS_GMP])
        self.assertEqual([c for c, _ in rules["admin-action"]], ["regulatory_reporting", "data_integrity"])

    def test_examples_and_only_in_their_own_document_type(self):
        for document_type, examples in (("483", FDA_483), ("gmp-inspection", MFDS_GMP), ("admin-action", MFDS_GMP[:2])):
            for code, text in examples:
                with self.subTest(document_type=document_type, text=text):
                    self.assertEqual(gf.classify_finding_category(text, document_type), code)
                    for other in ("", "warning-letter", "recall-quality", "gmp-non-compliance"):
                        self.assertEqual(gf.classify_finding_category(text, other), OTHER)

    def test_admin_actions_use_only_the_two_shared_rules(self):
        for _, text in MFDS_GMP[2:]:
            self.assertEqual(gf.classify_finding_category(text, "admin-action"), OTHER)

    def test_first_rule_wins_and_exceptions_hold(self):
        for text, code in (("위탁시험 기록할 것", "material_supplier_control"), ("백업 문서를 둘 것", "computer_system_validation"),
                           ("필터 확인시험 미흡", OTHER)):
            self.assertEqual(gf.classify_finding_category(text, "gmp-inspection"), code)
        for text in ("The ISO 5 hood was dusty.", "The room is unclassified."):
            self.assertEqual(gf.classify_finding_category(text, "483"), OTHER)

    def test_line_breaks_do_not_hide_a_match(self):
        self.assertEqual(gf.classify_finding_category("The ISO 5 hood is in\nan unclassified room.", "483"),
                         "aseptic_sterility_assurance")


class IngestTest(unittest.TestCase):
    def test_new_korean_records_use_the_same_rules(self):
        self.assertEqual(fe._classify_gmp_summary("방충 관리 미흡", "gmp-inspection"), "equipment_facility")
        gmp = fe._from_mfds_gmp_table({"raw_signal_id": "g", "source": "MFDS", "source_kind": "gmp-inspection"}, {}, {},
                                      [{"area": "제조", "severity": "기타", "summary": "작업장 방충 관리 미흡 사항 확인됨"}])
        admin = fe._from_mfds_admin_action({"raw_signal_id": "a", "source": "MFDS", "source_kind": "admin-action"},
                                           {"ADM_DISPS_SEQ": "1", "EXPOSE_CONT": "의약품 재평가 자료를 제출하지 아니함"}, {})
        self.assertEqual([(f["document_type"], f["category_code"]) for f in gmp + admin],
                         [("gmp-inspection", "equipment_facility"), ("admin-action", "regulatory_reporting")])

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

    def test_korean_rows_move_only_out_of_other(self):
        text = "방충 관리 미흡"
        rows = [row("a", text, OTHER, "MFDS"), row("b", text, "contamination_control", "MFDS"),
                row("c", "안정성 시험 미실시", OTHER, "MFDS"), row("d", "의약품 재평가 자료 미제출", OTHER, "MFDS", "admin-action"),
                row("e", "Not all staff are trained for assigned tasks.", OTHER, "FDA 483", "483"), row("f", "보관 상태 미흡", OTHER, "MFDS")]
        moved = [("a", "equipment_facility"), ("d", "regulatory_reporting"), ("e", "training_personnel")]
        self.assertEqual([(p["finding_id"], p["new_category"]) for p in rs.plan_reclassification(rows)], moved)
        with mock.patch.object(rs, "fetch_findings_for_reclassification", return_value=rows), \
                mock.patch.object(rs, "fetch_applied_category_keep", return_value={}):
            self.assertEqual(rs.run_reclassify("https://x.example", "k", dry_run=True)["ingest_owned_skipped"], 3)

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
