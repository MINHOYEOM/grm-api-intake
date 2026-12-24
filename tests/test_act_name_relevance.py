#!/usr/bin/env python3
"""법 이름(Federal Food, Drug, and Cosmetic Act)의 Cosmetic 때문에 의약품 문서가 버려지지 않는지 본다.

① 법 이름·약칭을 뺀 글로 다시 판정한다 ② 화장품·기기·수의·담배·식품 문서는 그대로 버린다
③ 새로 버려지는 문서가 없다 ④ 과거 문서가 저절로 되돌아오지 않는다
"""
from __future__ import annotations

import ast
import itertools
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_intake as ci  # noqa: E402
import raw_body_followup as rbf  # noqa: E402
from grm_taxonomy import compute_document_relevance as doc_rel, compute_relevance  # noqa: E402

ACT = "Federal Food, Drug, and Cosmetic Act"
BULKS_503A = {
    "document_number": "2026-25439", "publication_date": "2026-12-15", "type": "Proposed Rule",
    "title": "Amendments to the Final Rule Regarding the List of Bulk Drug Substances That Can Be Used To "
             f"Compound Drug Products in Accordance With Section 503A of the {ACT}",
    "abstract": "The Food and Drug Administration (FDA) is proposing to amend the list of bulk drug substances "
                f"that can be used in compounding under section 503A of the {ACT} (FD&C Act).",
    "html_url": "https://www.federalregister.gov/documents/2026/12/15/2026-25439/x",
}
STILL_EXCLUDED = [
    ("Administrative Detention of Tobacco Products",
     f"The Food and Drug Administration is proposing requirements for tobacco products misbranded under the {ACT}."),
    ("Authorization of Emergency Use of an In Vitro Diagnostic Device in Response to an Outbreak of Mpox",
     f"The Food and Drug Administration (FDA) is announcing an authorization under the {ACT} (FD&C Act)."),
    ("Substances Generally Recognized as Safe",
     f"FDA is proposing to require GRAS notices for a human or animal food substance under the {ACT}."),
    ("Compliance Policy for Certain NIOSH Approved Air-Purifying Respirators",
     f"Certain devices regulated under the {ACT} (FD&C Act), specifically surgical N95 respirators."),
    ("Requirements for Cosmetic Products", f"Cosmetic product facility registration under the {ACT}."),
    ("Medical Device User Fee Rates", f"Fee rates under the {ACT} (FD&C Act)."),
    ("Animal Drug User Fee Rates", f"Fee rates under the {ACT} (FD&C Act)."),
    ("New Dietary Supplement Definition", f"Dietary supplement under the FD&C Act and the {ACT}."),
]


class ActNameRelevanceTest(unittest.TestCase):
    def test_act_name_alone_does_not_exclude_a_drug_document(self):
        self.assertEqual(compute_relevance(BULKS_503A["title"]), "Unrelated")   # 전제 — 고치기 전 결과
        self.assertEqual(ci._fr_to_item(BULKS_503A, "x").qa_relevance, "Pending")
        for act in (ACT, "Federal Food, Drug and Cosmetic Act", "Food, Drug, & Cosmetic Act",
                    "Federal Food, Drug, &amp; Cosmetic Act", "Federal Food,\nDrug, and Cosmetic Act"):
            self.assertNotEqual(doc_rel(f"Human drug compounding under the {act}"), "Unrelated", act)
        self.assertEqual(doc_rel("Biosimilar User Fee Rates", f"under the {ACT}"), "Likely")

    def test_non_drug_documents_stay_excluded(self):
        for title, abstract in STILL_EXCLUDED:
            self.assertEqual(doc_rel(title, abstract, "Notice"), "Unrelated", title)
        # 주제 낱말이 따로 있으면 법 이름을 빼도 버린다.
        self.assertEqual(doc_rel(f"Cosmetic drug products under the {ACT}"), "Unrelated")

    def test_only_an_excluded_text_with_the_act_name_can_change(self):
        """새로 나가는 문서 0 — 종전에 남던 판정은 값까지 그대로이고, 법 이름이 없으면 늘 같다."""
        words = ["", ACT, "FD&C Act", "drug", "cosmetics", "medical devices", "animal drugs", "food safety",
                 "drug product", "sterile injection", "cgmp", "tablet capsule"]
        for combo in itertools.combinations_with_replacement(words, 3):
            old, new = compute_relevance(*combo), doc_rel(*combo)
            if old != "Unrelated" or not {ACT, "FD&C Act"} & set(combo):
                self.assertEqual(new, old, combo)

    def test_stored_documents_are_not_reinserted_or_requeued(self):
        item = ci._fr_to_item(BULKS_503A, "x")
        queue: list = []
        got = ci.insert_items([item], datetime(2026, 12, 24, tzinfo=timezone.utc),
                              {f"{item.source}::{item.document_id}"}, False,
                              queue_new_items=queue, queue_on_store=True)
        self.assertEqual((got, queue), ((0, 1, 0), []))
        # 원문이 고쳐져도 저장된 연방관보 행의 관련도는 다시 계산하지 않는다.
        self.assertIsNone(rbf.reclassified_row_json(ci.SOURCE_FR, BULKS_503A, {"qa_relevance": "Unrelated"}))

    def test_exclusion_ledger_rules_do_not_move(self):
        """`compute_relevance` 는 제외 장부 지문의 재료다 — 법 이름 처리를 그 안에 넣으면 버린 문서를 다시 받는다."""
        tree = ast.parse((ROOT / "grm_taxonomy.py").read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "compute_relevance")
        names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        self.assertFalse(names & {"_ACT_NAME_RES", "compute_document_relevance"})

    def test_collectors_use_the_document_function(self):
        for name in ("collect_intake.py", "collect_search.py", "collect_who.py"):
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
            calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            self.assertIn("compute_document_relevance", calls, name)
            self.assertNotIn("compute_relevance", calls, name)


if __name__ == "__main__":
    unittest.main()
