"""EU GMP Annex 11·15·16 용어 조항은 용어마다 한 문단이다 (2026-12-26)."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "web")]

import clause_text_collect as ctc  # noqa: E402
import clause_translation  # noqa: E402
import glossary_definitions as gd  # noqa: E402

HEADS = ("Batch.", "Batch Number.", "Yield.")


class SplitEntriesTest(unittest.TestCase):
    def test_every_entry_opens_a_paragraph_and_no_letter_changes(self):
        text = "Terms used here. Batch. A quantity made in one run. Batch Number. A mark.\n\nIt identifies a batch. Yield. The amount."
        out = ctc.split_entries(text, HEADS)
        self.assertEqual(["Terms used here.", "Batch. A quantity made in one run.",
                          "Batch Number. A mark. It identifies a batch.", "Yield. The amount."], out.split("\n\n"))
        self.assertEqual(re.sub(r"\s+", " ", text), re.sub(r"\s+", " ", out))
        self.assertEqual(out, ctc.split_entries(out, HEADS))

    def test_a_revised_original_stops_instead_of_guessing(self):
        for text in ("Batch. A quantity. Yield. The amount.",                       # 항목이 사라짐
                     "Batch Number. A mark. Batch. A quantity. Yield. The amount.",  # 순서가 바뀜
                     "Batch. A quantity. MyBatch Number. A mark. Yield. The amount."):
            with self.subTest(text), self.assertRaises(ValueError):
                ctc.split_entries(text, HEADS)


class StoredGlossaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = json.loads((ROOT / "web/data/clauses/eu_gmp.json").read_text(encoding="utf-8"))
        by_key = {(c["doc"], c["number"]): c for c in data["clauses"]}
        cls.clauses = {doc: (by_key[doc, number], heads) for doc, (number, heads) in ctc.EU_ENTRY_HEADS.items()}

    def test_stored_original_is_what_the_collector_makes(self):
        for doc, (clause, heads) in self.clauses.items():
            with self.subTest(doc):
                self.assertEqual(clause["text"], ctc.split_entries(clause["text"], heads))
                paras = clause["text"].split("\n\n")
                self.assertEqual(list(heads), [h for h in heads for p in paras if p.startswith(h + " ")])
                self.assertLessEqual(len(paras) - len(heads), 1)             # 머리 문장 하나까지만

    def test_korean_is_split_at_the_same_places(self):
        box = clause_translation.load_outbox()
        for doc, (clause, _heads) in self.clauses.items():
            with self.subTest(doc):
                item = box[clause["id"]]
                self.assertEqual(clause["sha"], item["sha"])
                self.assertEqual([], clause_translation.check(clause["text"], item["text_ko"], clause["title"], item["title_ko"]))

    def test_a_definition_on_a_term_page_is_one_whole_entry(self):
        by_id = {clause["id"]: clause["text"].split("\n\n") for clause, _heads in self.clauses.values()}
        seen = 0
        for term, rows in gd.load().items():
            for r in rows:
                if r["clause"] in by_id:
                    seen += 1
                    with self.subTest(term=term, clause=r["clause"]):
                        self.assertIn(gd.cut("\n\n".join(by_id[r["clause"]]), r["start"], r["end"]), by_id[r["clause"]])
        self.assertGreater(seen, 25)


if __name__ == "__main__":
    unittest.main()
