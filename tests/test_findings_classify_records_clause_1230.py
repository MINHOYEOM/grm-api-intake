"""기록 유지관리 지적의 분류(2026-12-30): 인사 기록·안정성 기록·증빙·포장 책임자.

수집(findings_extractors)과 재분류(findings_reclassify_service)가 같은 답을 내는지도 함께 본다.
지적 문장은 모두 캐나다 실사 공개 원문 그대로다.
"""
from __future__ import annotations

import unittest
from unittest import mock

import findings_classification_audit as audit
import findings_extractors as ex
import findings_reclassify_service as svc
import grm_findings as gf

HC = gf.HC_INSPECTION_DOCUMENT_TYPE
RECORDS = "The maintenance of records was inadequate."
PERSONNEL = "The maintenance of personnel records was inadequate."
EVIDENCE = ("The maintenance of evidence was inadequate for manufacturing, packaging, labelling, required testing, "
            "storage, and/or distribution, including the respective conditions.")
PACKAGING_LEAD = ("The training, experience, and/or reporting structure of the individual responsible for "
                  "packaging operations was inadequate.")

# (원문 문장, 원문 조항, 맞는 분류)
CASES = (
    (RECORDS, "C.02.020 - Records", "documentation_records"),
    (RECORDS, "C.02.015 - Quality control department", "documentation_records"),
    (RECORDS, "C.02.027 - Stability", "stability_storage"),
    ('"' + RECORDS, "C.02.028  - Stability", "stability_storage"),
    ('"' + RECORDS, "C.02.024 - Records", "documentation_records"),
    (PERSONNEL, "C.02.006 - Personnel", "training_personnel"),
    (PERSONNEL, "C.02.020 - Records", "documentation_records"),
    # 글에 다른 말이 있으면 조항이 아니라 글을 따른다
    (PERSONNEL, "C.02.028 - Stability", "training_personnel"),
    (EVIDENCE, "C.02.028 - Stability", "documentation_records"),
    ("The maintenance of distribution records for drugs was inadequate.", "C.02.028 - Stability", "documentation_records"),
    (EVIDENCE + " The recorded information or details were inadequate.", "C.02.020 - Records", "documentation_records"),
    (EVIDENCE + " The retention time for records was inadequate.", "C.02.020 - Records", "documentation_records"),
    (PACKAGING_LEAD, "C.02.006 - Personnel", "training_personnel"),
    ("The ongoing stability program for a drug was inadequate. " + RECORDS, "C.02.028 - Stability", "stability_storage"),
)


def raw_signal(observations: list[dict]) -> dict:
    return gf.raw_signal_from_row(
        {"source": "Health Canada Inspection", "type_or_class": "hc-inspection", "document_id": "hc-insp-1",
         "date": "2026-12-01", "headline": "x", "firm": "F", "language": "EN"},
        {"hc_inspection_observations": observations, "report_card_url": "https://www.drug-inspections.canada.ca/gmp/x"})


class ClauseRuleTest(unittest.TestCase):
    def test_cases(self) -> None:
        for text, clause, want in CASES:
            with self.subTest(text=text[:60], clause=clause):
                self.assertEqual(gf.classify_finding_category(text, HC, clause), want)

    def test_clause_is_read_only_for_canadian_inspections(self) -> None:
        for document_type in ("483", "warning-letter", "gmp-non-compliance", ""):
            with self.subTest(document_type=document_type):
                self.assertEqual(gf.classify_finding_category(RECORDS, document_type, "C.02.028 - Stability"),
                                 "documentation_records")
                self.assertEqual(gf.clause_dependent_categories(RECORDS, document_type), frozenset())

    def test_clause_never_moves_a_text_that_names_its_subject(self) -> None:
        for text in ("The training of personnel in good manufacturing practices was inadequate.",
                     "The preventative maintenance program was inadequate for the equipment used in significant "
                     "processing and/or testing operations.",
                     RECORDS + " The electronic system was not validated for its intended use."):
            for clause in ("C.02.028 - Stability", "C.02.020 - Records", "C.02.006 - Personnel"):
                with self.subTest(text=text[:50], clause=clause):
                    self.assertEqual(gf.classify_finding_category(text, HC, clause),
                                     gf.classify_finding_category(text, HC))

    def test_real_storage_and_packaging_findings_stay(self) -> None:
        self.assertEqual(gf.classify_finding_category("The storage conditions of drugs were inadequate.", HC), "stability_storage")
        self.assertEqual(gf.classify_finding_category("The packaging operations were inadequate.", HC), "labeling_packaging")


class IngestAndReclassifyAgreeTest(unittest.TestCase):
    """다음 수집분도, 이미 저장된 글의 재분류도 같은 규칙을 쓴다."""

    def setUp(self) -> None:
        self.signals, self.findings, self.want = [], [], {}
        for n, (text, clause, want) in enumerate(CASES):
            signal = raw_signal([{"no": 3, "regulation": clause, "summary": text}])
            signal["raw_signal_id"] = f"rawsig-{n:024d}"
            made = ex.findings_from_raw_signal(signal)
            self.assertEqual(len(made), 1)
            self.signals.append(signal)
            self.findings.append(made[0])
            self.want[made[0]["finding_id"]] = want

    def _attach(self, rows: list[dict], signals: list[dict]) -> list[str]:
        asked: list[str] = []

        def pages(base, key, table, *, select, page_size, order=None, extra_params=None):
            self.assertEqual((table, select), ("raw_signals", "raw_signal_id,raw_json"))
            ids = extra_params["raw_signal_id"][len("in.("):-1].split(",")
            asked.extend(ids)
            return [s for s in signals if s["raw_signal_id"] in ids]

        with mock.patch.object(svc.fsb, "_fetch_all_pages", side_effect=pages):
            svc.attach_hc_regulations("https://x.supabase.co", "k", rows)
        return asked

    def test_ingest_uses_the_clause(self) -> None:
        self.assertEqual({f["finding_id"]: f["category_code"] for f in self.findings}, self.want)

    def test_reclassify_gives_the_same_answer_as_ingest(self) -> None:
        rows = [{**f, "category_code": "equipment_facility"} for f in self.findings]
        asked = self._attach(rows, self.signals)
        self.assertEqual({p["finding_id"]: p["new_category"] for p in svc.plan_reclassification(rows)}, self.want)
        # 조항이 필요한 글의 원문만 읽는다
        self.assertEqual(len(asked), sum(1 for t, _, _ in CASES if gf.clause_dependent_categories(t, HC)))
        # 이미 맞게 저장된 글은 움직이지 않는다
        self.assertEqual(svc.plan_reclassification([{**r, "category_code": self.want[r["finding_id"]]} for r in rows]), [])

    def test_missing_clause_leaves_the_row_alone(self) -> None:
        rows = [{**f, "category_code": "stability_storage"} for f in self.findings if f["finding_text"] == RECORDS]
        self._attach(rows, [])
        self.assertEqual(svc.plan_reclassification(rows), [])

    def test_unreadable_clauses_stop_the_run(self) -> None:
        with mock.patch.object(svc, "fetch_findings_for_reclassification", return_value=[dict(f) for f in self.findings]), \
                mock.patch.object(svc.fsb, "_fetch_all_pages", side_effect=RuntimeError("http_500")), \
                mock.patch.object(svc.requests, "patch") as patch:
            report = svc.run_reclassify("https://x.supabase.co", "k", dry_run=False)
        self.assertTrue(report["errors"])
        patch.assert_not_called()

    def test_audit_accepts_rows_split_by_clause(self) -> None:
        rows = [{**f, "scope_status": "ok"} for f in self.findings if f["finding_text"] == PERSONNEL]
        self.assertEqual({r["category_code"] for r in rows}, {"training_personnel", "documentation_records"})
        self.assertEqual(audit.find_twin_disagreements(rows), [])
        self.assertEqual(audit.find_classifier_drift(rows), [])
        rows[0]["category_code"] = "equipment_facility"   # 갈래 밖의 분류는 그대로 잡힌다
        self.assertEqual(len(audit.find_twin_disagreements(rows)), 1)
        self.assertEqual(len(audit.find_classifier_drift(rows)), 1)


class ReviewedKeepTest(unittest.TestCase):
    TEXT = "The separate or defined areas necessary to prevent contamination or mix-ups are deficient."

    def test_only_the_reviewed_483_row_is_kept(self) -> None:
        def row(finding_id: str) -> dict:
            return {"finding_id": finding_id, "source": "FDA 483", "document_type": "483", "finding_text": self.TEXT,
                    "category_code": "aseptic_sterility_assurance", "taxonomy_version": gf.TAXONOMY_VERSION}
        plan = svc.plan_reclassification([row("finding-9a79899391d4c69cbabf0b8c"), row("finding-other")])
        self.assertEqual([p["finding_id"] for p in plan], ["finding-other"])


if __name__ == "__main__":
    unittest.main()
