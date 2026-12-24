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

    #: 규정이 같은 것을 다른 이름으로 부르는 경우 — 읽고 확인한 이름만.
    OTHER_NAMES = {
        "process-capability": ["Capability of a process"], "capa": ["CAPA"], "alert-limit": ["Alert level"],
        "action-limit": ["Action level"], "critical-zone": ["Critical Area"], "d-value": ["D value"],
        "sterilising-grade-filter": ["Sterilising grade filter", "Sterilizing grade filter"],
        "extractables-leachables": ["Extractables", "Leachables"], "randomization": ["Randomisation"],
        "alcoa-plus": ["ALCOA +"], "computerised-system": ["Computerized System"],
        "continued-process-verification": ["Ongoing Process Verification"], "cots-software": ["Commercial of the shelf software"],
        "product-lifecycle": ["Lifecycle"], "drug-product": ["Drug (Medicinal) Product"], "simulated-agent": ["Simulated agents"],
        "advanced-therapy-medicinal-product": ["Advanced therapy medicinal products"],
    }

    def test_definition_opens_with_the_term_itself(self) -> None:
        """영문 정의는 용어의 영문 이름으로 시작한다 — 'Batch Number' 가 'Batch' 자리에 오는 식의 오답을 막는다."""
        for term, entry in self.en.items():
            names = [n.strip() for n in re.sub(r"\s*\([^()]*\)", "", self.terms[term]["term_en"]).split("/")]
            names += self.OTHER_NAMES.get(term, [])
            for d in self._all(entry):
                head = d["paras"][0]
                with self.subTest(term=term, doc=d["doc"]):
                    self.assertTrue(any(re.match(re.escape(n), head, re.I) for n in names), head[:60])
                    for other in self.terms.values():
                        o = re.sub(r"\s*\([^()]*\)", "", other["term_en"]).strip()
                        if any(o.lower().startswith(n.lower() + " ") for n in names):
                            self.assertFalse(re.match(f"(?i:{re.escape(o)})" + r"\s*(?:[:–—(-]|[A-Z])", head), head[:60])

    def test_misleading_pairs_stay_out(self) -> None:
        for term in ("authorized-person", "impurity-qualification", "container-closure", "aseptic-processing", "sterility", "responsible-person"):
            self.assertNotIn(term, self.items)
        self.assertNotIn("mfds_gmp/byl12/1", [r["clause"] for r in self.items["manufacture"]])

    def test_no_definition_is_left_out_without_a_reason(self) -> None:
        """용어 조항의 표제어가 우리 용어의 영문 이름과 같으면, 목록에 있거나 뺀 까닭이 적혀 있어야 한다."""
        def norm(s: str) -> str:
            s = re.sub(r"[^a-z0-9 ]", " ", re.sub("(steril|computer|random)iz", r"\1is", s.lower()))
            return " ".join(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in s.split())
        names: dict = {}
        for t in self.terms.values():
            bare = re.sub(r"\([^()]*\)", "", t["term_en"])
            for n in [bare, *bare.split("/"), *re.findall(r"\(([A-Z][A-Za-z&+]{1,9})\)", t["term_en"])]:
                if len(norm(n)) > 1:
                    names.setdefault(norm(n), set()).add(t["id"])
        marks = [(k, r["clause"], r["start"]) for k, v in self.items.items() for r in v]
        marks += [(e["term"], e["clause"], e["start"]) for e in gd.excluded()]
        clauses = {r["clause"] for v in self.items.values() for r in v}
        checked = 0
        for cid in sorted(clauses):
            text = self.text[cid]
            known = {(k, text.find(s)) for k, c, s in marks if c == cid}
            heads = []
            if cid.startswith("mfds"):
                for m in re.finditer(r"[“\"]([^”\"\n]{2,90}?)\(([A-Za-z][^”\"\n]*)\)[”\"]", text):
                    heads += [(m.start(), x) for x in re.split(r"[,(]", m.group(2))]
            else:
                for m in re.finditer(r"(?:^|(?<=[.)\n] )|(?<=\n))([A-Z][A-Za-z'/()&+ -]{1,60}?)\s*(?:[.:–—]|-\s|(?= (?:An?|The|Any|All) ))", text):
                    heads += [(m.start(), re.sub(r"\([^()]*\)?", "", m.group(1)))]
                    heads += [(m.start(), x) for x in re.findall(r"\(([^()]*)\)", m.group(1))]
            for at, head in heads:
                for term in names.get(norm(head), ()):
                    checked += 1
                    with self.subTest(term=term, clause=cid):
                        self.assertIn((term, at), known, text[at:at + 80])
        self.assertGreater(checked, 250)

    def test_a_definition_for_one_kind_of_product_says_so(self) -> None:
        """별표 15(원료의약품)·Annex 13(임상시험용) 정의는 범위가 좁다 — 근거 이름에 제목이 붙는다."""
        for lang in (self.ko, self.en):
            for entry in lang.values():
                for d in self._all(entry):
                    narrow = d["lang"] == "ko" or d["doc"] in ("Q7", "Annex 2", "Annex 6", "Annex 13", "Annex 14")
                    self.assertEqual(bool(d["title"]), narrow, d["doc"])
        self.assertEqual({d["title"] for d in self._all(self.ko["yield"])},
                         {"원료의약품 제조", "Good Manufacturing Practice Guide for Active Pharmaceutical Ingredients"})

    def test_korean_text_first_and_never_on_the_english_page(self) -> None:
        for entry in self.ko.values():
            langs = [d["lang"] for d in self._all(entry)]
            self.assertEqual(langs, sorted(langs, reverse=True))
        for entry in self.en.values():
            for d in self._all(entry):
                self.assertIsNone(re.search("[가-힣]", d["agency"] + d["doc"] + d["title"] + "".join(d["paras"])))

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
