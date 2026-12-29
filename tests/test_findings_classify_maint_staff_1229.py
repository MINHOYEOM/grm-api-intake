"""분류 두 가지 보완(2026-12-29): 낱말만 보고 잘못 가르던 문형.

1) 'maintenance' 를 보면 설비/시설로 보내던 규칙 — "기록의 유지관리가 미흡"은 기록·문서다.
2) 인력 수가 부족하다는 지적이 'qualif…' 낱말 때문에 밸리데이션/적격성평가로 가던 것 — 인력/교육이다.
사례는 모두 공개 지적 원문 그대로다.
"""
from __future__ import annotations

import unittest

import grm_findings as gf

HC = "hc-inspection"


def old_cat(text: str) -> str:
    """이번 변경과 무관한 문장은 '인력 규칙이 없을 때'와 같아야 한다 — 규칙을 끈 분류와 견준다."""
    haystack = gf._repair_adhesion(gf._repair_split_words(text.lower()))
    return gf._first_keyword_category(haystack) or "other_quality_system"


def cat(text: str, dt: str = HC) -> str:
    return gf.classify_finding_category(text, dt)


class RecordMaintenanceTest(unittest.TestCase):
    def test_record_maintenance_is_documentation(self) -> None:
        for text in (
            "The maintenance of records was inadequate.",
            "\"The maintenance of records was inadequate.",
            "The maintenance of personnel records was inadequate.",   # 'personnel' 낱말에 끌려 교육으로 가던 글
            "The maintenance of records was inadequate. The electronic system was not validated for its intended use.",
            "The maintenance of documents was inadequate.",
        ):
            with self.subTest(text=text):
                self.assertEqual(cat(text), "documentation_records")

    def test_equipment_and_premises_maintenance_stay_equipment(self) -> None:
        for text in (
            "The preventative maintenance and repair of the equipment was inadequate.",
            "The maintenance of the premises was inadequate.",
            "The preventative maintenance program was inadequate for the equipment used in significant processing and/or testing operations.",
            "A preventative maintenance system had not been established for the equipment used in significant processing and/or testing operations",
            "The maintenance and/or monitoring of the ventilation system's air quality was inadequate.",
            "Written procedures for cleaning and maintenance fail to include description in sufficient detail of methods, equipment and materials used.",
            "The validation of equipment or the planned maintenance of equipment was inadequate.",
        ):
            with self.subTest(text=text):
                self.assertEqual(cat(text), "equipment_facility")

    def test_other_non_equipment_objects_of_maintenance(self) -> None:
        # 캐나다 고정 문장: 증거·데이터 거버넌스 계획·품질계약서의 'maintenance' 도 설비 신호가 아니다
        self.assertEqual(
            cat("The maintenance of evidence was inadequate for manufacturing, packaging, labelling, required testing, storage, and/or distribution, including the respective conditions."),
            "documentation_records")
        self.assertEqual(cat("The establishment and/or the maintenance of a data governance plan was inadequate."), "data_integrity")
        self.assertEqual(
            cat("The availability, content and/or maintenance of the quality agreements between the suppliers and the company was inadequate."),
            "material_supplier_control")

    def test_maintenance_alone_without_records_is_still_a_signal(self) -> None:
        self.assertEqual(cat("Maintenance logs were not reviewed and the pump was not serviced.", "483"), "equipment_facility")  # 'pump 정비' 문맥은 로그가 아니라 정비
        self.assertEqual(cat("Periodic maintenance was not performed.", "483"), "equipment_facility")

    def test_head_rule_reads_only_the_opening(self) -> None:
        # 첫머리가 아니면 앞 규칙대로: 교육 + 기록 유지관리가 한 문장에 있으면 교육 쪽
        self.assertEqual(
            cat("The training of personnel in good manufacturing practices and/or the maintenance of records was inadequate."),
            "training_personnel")


class StaffShortageTest(unittest.TestCase):
    def test_personnel_count_shortage_is_training_personnel(self) -> None:
        for text, dt in (
            ("The number of qualified personnel is inadequate to supervise the manufacture, processing, packing and holding of each drug product.", "483"),
            ("The number of qualified personnel is inadequate to perform and supervise the m anufacture, processing, packing, and holding of each drug product.", "483"),
            ("There is not an adequate number ofpersonnel qualified by appropriate training to perform and supervise the manufacture ofAPis.", "483"),
            ("The number of personnel with the necessary qualifications and/or on-site experience was inadequate.", HC),
            ("Qualified personnel did not adequately supervise the fabrication, packaging, labelling, testing, and/or storage of drugs. "
             "The number of personnel with the necessary qualifications and/or on-site experience was inadequate.", HC),
            ("작업자 수가 충분하지 않아 제조 작업을 감독하지 못하였다.", "gmp-inspection"),
        ):
            with self.subTest(text=text):
                self.assertEqual(cat(text, dt), "training_personnel")

    def test_qualification_sentences_about_other_things_do_not_move(self) -> None:
        for text in (
            "The qualification of the autoclave was not performed.",
            "The process qualification of the filling line was not completed.",
            "The ISO 5 hoods were certified, and the number of runs was inadequate.",
        ):
            with self.subTest(text=text):
                self.assertEqual(cat(text, "483"), old_cat(text))
                self.assertNotEqual(cat(text, "483"), "training_personnel")

    def test_staff_rule_is_narrow(self) -> None:
        # 사람 수 이야기가 아닌 'number of' 는 건드리지 않는다
        self.assertNotEqual(cat("The number of batches tested was inadequate.", "483"), "training_personnel")
        self.assertNotEqual(cat("An inadequate number of samples were collected from the aseptic area.", "483"), "training_personnel")


if __name__ == "__main__":
    unittest.main()
