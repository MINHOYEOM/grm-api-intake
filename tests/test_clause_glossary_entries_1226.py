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


class BoldHeadTest(unittest.TestCase):
    """용어 정의 조항의 표제만 굵게 — 세 조항의 국·영에만, 글자는 그대로."""

    @classmethod
    def setUpClass(cls):
        import clause_text_page as ctp
        import render
        cls.ctp, cls.render = ctp, render
        cls.pages = list(ctp.pages(ctp.build(ctp.for_lang(ctp.load_sources(), "ko"))))

    def _hit(self):
        for d, c in self.pages:
            src, ko = self.ctp.entry_head_lengths(d["source_key"], d["key"], c)
            if any(src) or any(ko):
                yield d, c, src, ko

    def test_only_the_three_glossary_clauses(self):
        self.assertEqual({(d["key"], c["number"]) for d, c, _s, _k in self._hit()},
                         {(doc, number) for doc, (number, _h) in ctc.EU_ENTRY_HEADS.items()})

    def test_every_entry_has_a_head_in_both_languages_and_no_sentence_is_a_head(self):
        for d, c, src, ko in self._hit():
            heads = ctc.EU_ENTRY_HEADS[d["key"]][1]
            self.assertEqual(list(heads), [p[:n] for p, n in zip(c["paras"], src) if n])
            self.assertEqual([bool(n) for n in src], [bool(n) for n in ko], d["key"])
            for p, n in zip(c["ko_paras"], ko):
                if n:
                    with self.subTest(p[:n]):
                        self.assertRegex(p[:n], r"[^다][.:]$")
                        self.assertNotIn("다.", p[:n - 1].split("(")[0])
                        self.assertTrue(p[n:].strip())

    def test_a_korean_sentence_is_not_taken_as_a_head(self):
        c = {"number": "5", "paras": ["Importer. The holder."] * 3,
             "ko_paras": ["허가를 받은 사람이다. 뒤 문장.", "수입업자. 허가의 보유자.", "가" * 41 + ". 뒤 문장."]}
        self.assertEqual(self.ctp.entry_head_lengths("eu_gmp", "annex16", c)[1], [0, 5, 0])
        self.assertEqual(self.ctp.entry_head_lengths("eu_gmp", "annex16", {**c, "ko_paras": ["수입업자. 짝 없음."]})[1], [])

    def test_bold_wraps_the_head_and_keeps_every_letter(self):
        M = self.render.Markup
        ps = [M('<a class="ct-term" href="x">R&amp;D</a> 표제. 뜻'), M("머리 문장"), M('가 <a href="x">나다라</a>. 뜻')]
        out = self.render.clause_bold_heads(ps, [7, 0, 3])
        self.assertEqual(out[0], '<strong><a class="ct-term" href="x">R&amp;D</a> 표제.</strong> 뜻')
        self.assertEqual(out[1:], ps[1:])                       # 표제 없음 · 경계가 링크 안
        self.assertEqual([p.striptags() for p in ps], [p.striptags() for p in out])


if __name__ == "__main__":
    unittest.main()
