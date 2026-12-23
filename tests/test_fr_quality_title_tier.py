#!/usr/bin/env python3
"""연방관보 품질 지침이 제목만으로 Tier 2 에 오르는지 본다.

① 낱말마다 걸리는 예·걸리면 안 되는 예 ② 459건 앞뒤 대조(오르는 것 9, 내려가는 것 0)
③ 저장된 문서가 저절로 후보로 되돌아오지 않는다
"""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_intake as ci  # noqa: E402
import raw_body_followup as rbf  # noqa: E402
from grm_taxonomy import FR_QUALITY_TITLE_PATTERNS, fr_quality_title  # noqa: E402

# [문서번호, 날짜, 종류, 제목, 관련도, 이 규칙이 없을 때의 등급] — 2026-05-15~12-22 전수
CORPUS = json.loads((ROOT / "tests/fixtures/federal_register_tiers_2026_05_12.json").read_text(encoding="utf-8"))
PROMOTED = {
    "2026-11690", "2026-12937", "2026-14073", "2026-14898", "2026-16638",
    "2026-18368", "2026-19277", "2026-22427", "2026-25439",
}
# 낱말: (걸리는 제목, 그 낱말에 걸리면 안 되는 제목)
EXAMPLES = {
    "compounding": ("Temporary Policies for Compounding Certain Drug Products; Guidance for Industry",
                    "Determination That a Compound Was Not Withdrawn From Sale"),
    "bulk_drug_substance": ("List of Bulk Drug Substances for Which There Is a Clinical Need",
                            "Bulk Import Procedures for Drug Products"),
    "outsourcing_facility": ("Outsourcing Facility Repackaging; Guidance for Industry",
                             "Outsourcing Clinical Trial Oversight; Guidance for Industry"),
    "cmc": ("Chemistry, Manufacturing, and Controls Development and Readiness Pilot Program",
            "Clinical Chemistry Studies of Drug Products"),
    "container_closure": ("Container Closure Systems for Human Drugs and Biological Products",
                          "Closure of the Public Docket for Drug Products"),
    "supac": ("Recommendations on Scale-Up and Postapproval Changes Guidances for Industry",
              "Postapproval Pregnancy Safety Studies; Guidance for Industry"),
    "manufacturing_change": ("Postapproval Manufacturing Changes to Biological Products",
                             "Labeling Changes to Approved Drug Products"),
    "gmp": ("Current Good Manufacturing Practice for Combination Drug Products",
            "Good Clinical Practice; Guidance for Industry"),
    "stability": ("Stability Testing of Drug Substances; Guidance for Industry",
                  "Market Stability of Prescription Drug Supply; Public Meeting"),
    "potency_assurance": ("Potency Assurance for Cellular and Gene Therapy Products",
                          "Quality Assurance of Clinical Trial Data"),
    "impurity": ("Control of Nitrosamine Impurities in Human Drugs",
                 "Pure Food and Drug Act Anniversary"),
    "drug_master_file": ("Drug Master Files; Guidance for Industry",
                         "Master Protocols for Drug Development"),
    "api": ("Active Pharmaceutical Ingredient Sourcing; Request for Information",
            "Inactive Ingredient Database; Request for Comments"),
    "establishment_registration": ("Drug Establishment Registration and Drug Listing Requirements",
                                   "Patient Registries for Drug Development"),
    "sterility": ("Sterility Testing of Biological Products", "Infertility Drug Development; Public Workshop"),
    "electronic_records": ("Electronic Records and Electronic Signatures in Drug Manufacturing",
                           "Providing Submissions in Electronic Format-Postmarketing Safety Reports"),
}
SKIPPED = [
    "Agency Information Collection Activities; Proposed Collection; Comment Request; Electronic Records",
    "Outsourcing Facility Fee Rates for Fiscal Year 2027",
    "Generic Drug User Fee Program; Active Pharmaceutical Ingredient Facilities",
    "Pharmacy Compounding Advisory Committee; Notice of Meeting; Drug Compounding",
    "General Hospital Devices; Reclassification of Sterility Indicators for Drug Containers",
    "Current Good Manufacturing Practice for Human Food",
    "Impurities in Color Additives; Request for Comments",
    "Sterility of Medical Devices; Guidance for Industry",
    "",
]


def floor(tier: str, title: str, relevance: str) -> str:
    return ci.fr_title_floor(ci.TierDecision(tier, "x"), title, relevance).tier


class FrQualityTitleTest(unittest.TestCase):
    def test_each_word_has_a_hit_and_a_miss(self):
        self.assertEqual(set(EXAMPLES), set(FR_QUALITY_TITLE_PATTERNS))
        for name, (hit, miss) in EXAMPLES.items():
            with self.subTest(name):
                matched = [n for n, p in FR_QUALITY_TITLE_PATTERNS.items() if p.search(hit)]
                self.assertIn(name, matched)
                self.assertTrue(fr_quality_title(hit))
                self.assertFalse(fr_quality_title(miss))

    def test_notices_that_must_not_rise(self):
        for title in SKIPPED:
            self.assertFalse(fr_quality_title(title), title)

    def test_corpus_before_and_after(self):
        self.assertEqual(len(CORPUS), 459)
        rose, fell = set(), set()
        for doc, _date, _type, title, relevance, before in CORPUS:
            after = floor(before, title, relevance)
            if ci._TIER_RANK[after] > ci._TIER_RANK[before]:
                rose.add(doc)
                self.assertEqual((before, after), ("Tier 1", "Tier 2"))
            elif after != before:
                fell.add(doc)
        self.assertEqual(rose, PROMOTED)
        self.assertEqual(fell, set())

    def test_never_lowers_and_keeps_excluded_domains(self):
        title = EXAMPLES["container_closure"][0]
        self.assertEqual(floor("Tier 3", title, "Likely"), "Tier 3")
        self.assertEqual(floor("Tier 2", "Any other notice", "Pending"), "Tier 2")
        self.assertEqual(floor("Tier 1", title, "Unrelated"), "Tier 1")

    def test_collector_uses_title_only(self):
        row = {"document_number": "2026-16638", "publication_date": "2026-08-14", "type": "Notice",
               "html_url": "https://www.federalregister.gov/d/2026-16638"}
        title = "Container Closure Systems for Human Drugs and Biological Products; Draft Guidance for Industry"
        self.assertEqual(ci._fr_to_item({**row, "title": title, "abstract": ""}, "x").signal_tier, "Tier 2")
        moved = {**row, "title": "Notice of Availability", "abstract": "Outsourcing facilities and human drugs."}
        self.assertEqual(ci._fr_to_item(moved, "x").signal_tier, "Tier 1")

    def test_stored_documents_do_not_come_back(self):
        titles = {r[0]: r for r in CORPUS}
        for doc in sorted(PROMOTED):
            _doc, day, kind, title, _rel, _tier = titles[doc]
            row = {"document_number": doc, "publication_date": day, "type": kind, "title": title,
                   "abstract": "", "html_url": f"https://www.federalregister.gov/d/{doc}"}
            item = ci._fr_to_item(row, "x")
            self.assertEqual(item.signal_tier, "Tier 2", doc)
            queue: list = []
            got = ci.insert_items([item], datetime(2026, 12, 24, tzinfo=timezone.utc),
                                  {f"{item.source}::{item.document_id}"}, False,
                                  queue_new_items=queue, queue_on_store=True)
            self.assertEqual((got, queue), ((0, 1, 0), []), doc)
            self.assertIsNone(rbf.reclassified_row_json(ci.SOURCE_FR, row, {"signal_tier": "Tier 1"}))


if __name__ == "__main__":
    unittest.main()
