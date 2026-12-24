"""용어 카드의 '규정의 정의' — 조항 원문의 글귀를 그대로 싣고, 뜻이 다른 정의는 싣지 않는다."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))

import clause_text_page  # noqa: E402
import glossary_definitions as gd  # noqa: E402
import render  # noqa: E402


class GlossaryDefinitionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sources = clause_text_page.load_sources()
        cls.text = {c["id"]: c.get("text") or "" for s in cls.sources for c in s["clauses"]}
        cls.terms = {t["id"]: t for t in render.load_glossary() or []}
        cls.items = gd.load()
        cls.ko = gd.build(clause_text_page.build(cls.sources), {k: t["easy_ko"] for k, t in cls.terms.items()})
        cls.en = gd.build(clause_text_page.build(clause_text_page.for_lang(cls.sources, "en")),
                          {k: t["easy_en"] for k, t in cls.terms.items()})

    @staticmethod
    def _all(entry: dict) -> list:
        return entry["shown"] + entry["more"] + entry["links"]

    def test_every_pair_is_found_word_for_word_in_the_regulation(self) -> None:
        self.assertGreater(len(self.items), 150)
        for term, rows in self.items.items():
            self.assertIn(term, self.terms)
            for r in rows:
                with self.subTest(term=term, clause=r["clause"]):
                    got = gd.cut(self.text[r["clause"]], r["start"], r["end"])
                    self.assertTrue(got.startswith(r["start"]) and got.endswith(r["end"]))

    def test_nothing_listed_is_dropped_on_the_korean_page(self) -> None:
        self.assertEqual({k: len(self._all(v)) for k, v in self.ko.items()},
                         {k: len(v) for k, v in self.items.items()})

    def test_a_definition_does_not_run_into_the_next_entry(self) -> None:
        for term, entry in self.ko.items():
            for d in self._all(entry):
                body = "\n\n".join(d["paras"])
                with self.subTest(term=term, doc=d["doc"]):
                    self.assertLess(len(body), 1000)
                    self.assertIsNone(re.search(r"\n\n[가-힣]\. [“\"]|\bSee (?:the )?[A-Z0-9]", body))

    def test_definition_opens_with_the_term_itself(self) -> None:
        """영문 정의는 용어의 영문 이름으로 시작한다 — 'Batch Number' 가 'Batch' 자리에 오는 식의 오답을 막는다."""
        for term, entry in self.en.items():
            names = [n.strip() for n in re.sub(r"\s*\([^()]*\)", "", self.terms[term]["term_en"]).split("/")]
            for d in self._all(entry):
                head = d["paras"][0]
                with self.subTest(term=term, doc=d["doc"]):
                    self.assertTrue(any(re.match(re.escape(n), head, re.I) for n in names), head[:60])
                    for other in self.terms.values():
                        o = re.sub(r"\s*\([^()]*\)", "", other["term_en"]).strip()
                        if any(o.lower().startswith(n.lower() + " ") for n in names):
                            self.assertFalse(re.match(f"(?i:{re.escape(o)})" + r"\s*(?:[:–—(-]|[A-Z])", head), head[:60])

    def test_misleading_pairs_stay_out(self) -> None:
        for term in ("authorized-person", "impurity-qualification", "container-closure", "aseptic-processing", "sterility"):
            self.assertNotIn(term, self.items)
        self.assertNotIn("mfds_gmp/byl12/1", [r["clause"] for r in self.items["manufacture"]])

    def test_korean_text_first_and_never_on_the_english_page(self) -> None:
        for entry in self.ko.values():
            langs = [d["lang"] for d in self._all(entry)]
            self.assertEqual(langs, sorted(langs, reverse=True))
        for entry in self.en.values():
            for d in self._all(entry):
                self.assertIsNone(re.search("[가-힣]", d["agency"] + d["doc"] + "".join(d["paras"])))

    def test_same_words_become_a_link_only(self) -> None:
        entry = self.ko["system-owner"]
        self.assertTrue(entry["links"] and not entry["shown"])
        entry = self.ko["bioburden"]
        self.assertEqual((len(entry["shown"]), len(entry["more"]), entry["links"]), (2, 5, []))

    def test_a_changed_regulation_shows_nothing_rather_than_a_wrong_cut(self) -> None:
        self.assertEqual(gd.cut("가. 나. 가.", "가.", "나."), "")
        self.assertEqual(gd.cut("가 나 다", "라", "다"), "")
        self.assertEqual(gd.cut("가 나 다", "나", "라"), "")
        self.assertEqual(gd.cut("가 나 다 라", "나", "다"), "나 다")


if __name__ == "__main__":
    unittest.main()
