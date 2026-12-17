"""EU GMP 조항별 지적사례 뷰(web/clause_eu_page.py) — 커밋 정본으로 검사한다.

python -X utf8 -m unittest tests.test_clause_eu_page
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))
import clause_eu_page as ce  # noqa: E402
import clause_text_page  # noqa: E402

DOCS = ["ch1", "ch2", "ch3", "ch4", "ch5", "ch6", "ch7", "ch8", "ch9", "annex1", "annex2", "annex3", "annex6", "annex7", "annex8",
        "annex9", "annex10", "annex11", "annex12", "annex13", "annex14", "annex15", "annex16", "annex17", "annex19", "annex21"]


class CommittedViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.findings = ce.load()
        cls.text_view = clause_text_page.build(clause_text_page.load_sources())
        cls.views = ce.build_views(cls.findings, cls.text_view)
        cls.by = {v["section"]: v for v in cls.views}

    def test_one_page_per_doc_in_source_order(self):
        self.assertEqual([v["section"] for v in self.views], DOCS)
        self.assertEqual({v["slug"] for v in self.views}, {f"eu-gmp-{d}" for d in DOCS})

    def test_count_is_sentences_plus_mhra_rows(self):
        """[대표 결정 12-16] 지적 수 = 지적 문장 + MHRA 2018·2019 인용 행 — 제9장은 6 + 71."""
        by_doc = self.findings["report"]["by_doc"]
        for d, v in self.by.items():
            self.assertEqual(v["findings"], by_doc[d]["findings"] + by_doc[d]["mhra_xlsx"], d)
        self.assertEqual((self.by["ch9"]["sentences"], self.by["ch9"]["xlsx"]["total"]), (6, 71))

    def test_doc_grades_sum_to_total(self):
        for d, v in self.by.items():
            x = v["xlsx"]
            self.assertEqual(x["critical"] + x["major"] + x["other"], x["total"], d)

    def test_annex1_not_linked_to_paragraphs(self):
        a1 = self.by["annex1"]
        self.assertFalse(a1["para_linked"])
        self.assertEqual(a1["top"], [])
        self.assertIn("2008년판", a1["para_note"])
        a13 = self.by["annex13"]
        self.assertFalse(a13["para_linked"])
        self.assertEqual(a13["top"], [])
        self.assertIn("옛 Annex 13 기준", a13["para_note"])
        self.assertEqual(self.by["ch4"]["para_note"], "")

    def test_top_rows_link_to_real_text_pages(self):
        paths = clause_text_page.tree_paths(self.text_view)
        for v in self.views:
            for r in v["top"]:
                self.assertIn(r["href"], paths, (v["slug"], r["number"]))
            totals = [r["total"] for r in v["top"]]
            self.assertEqual(totals, sorted(totals, reverse=True), v["slug"])
            self.assertLessEqual(len(v["top"]), ce.TOP_CLAUSES)
        self.assertIn(self.views[0]["text_href"], paths)

    def test_cases_not_truncated(self):
        cases = {c["id"]: c for k, e in self.findings["clauses"].items() for c in e.get("cases") or []}
        texts = {c["text"] for c in cases.values()}
        for v in self.views:
            self.assertLessEqual(len(v["cases"]), ce.MAX_CASES)
            for c in v["cases"]:
                self.assertIn(c["text"], texts)
                self.assertTrue(c["label"])

    def test_translated_counts(self):
        for v in self.views:
            self.assertEqual(v["n_ko"], v["n_clauses"], v["slug"])   # 12-16 번역 완료

    def test_deterministic(self):
        self.assertEqual(ce.build_views(self.findings, self.text_view), self.views)

    def test_missing_inputs_give_no_pages(self):
        self.assertEqual(ce.build_views(None, self.text_view), [])
        self.assertEqual(ce.build_views(self.findings, None), [])
        self.assertIsNone(ce.load(ROOT / "nope.json"))

    def test_description_numbers_from_view(self):
        v = self.by["ch4"]
        d = ce.description(v)
        self.assertIn(f"{v['xlsx']['total']:,}", d)
        self.assertIn(f"{v['sentences']:,}", d)


class OtherFamiliesUnchanged(unittest.TestCase):
    """[12-16 해밀턴 조건 2] EU 셈(문장 + MHRA 집계 행)은 EU 뷰에만 — 21 CFR·캐나다(·식약처) 조항 뷰의
    건수와 구글 제외 판정은 EU 정본이 있든 없든 같아야 한다."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT))
        import render  # noqa: E402
        cls.render = render
        docs = render.load_findings_docs()
        cat = render.load_cfr_catalog()
        edges = render.load_findings_clauses()
        cls.base = render.build_clause_views(docs, cat, render.load_glossary(), clauses_by_doc=edges)
        eu_file = ce.FINDINGS_FILE
        try:
            ce.FINDINGS_FILE = ROOT / "nope.json"          # EU 정본이 없는 세계
            cls.without_eu = render.build_clause_views(docs, cat, render.load_glossary(), clauses_by_doc=edges)
        finally:
            ce.FINDINGS_FILE = eu_file

    def test_no_eu_view_in_shared_builder(self):
        self.assertTrue(self.base)
        self.assertFalse({v["family"] for v in self.base} - {"cfr", "hc", "mfds"})
        self.assertFalse({v["slug"] for v in self.base} & {f"eu-gmp-{d}" for d in DOCS})

    def test_counts_and_noindex_independent_of_eu_data(self):
        key = [(v["slug"], v["findings"], v["documents"], self.render.clause_google_noindex(v)) for v in self.base]
        self.assertEqual(key, [(v["slug"], v["findings"], v["documents"],
                                self.render.clause_google_noindex(v)) for v in self.without_eu])

    def test_shared_views_carry_no_aggregate_rows(self):
        """공용 뷰에는 집계 행 필드가 없다 — findings 는 그 조항에 실린 지적 수 그대로."""
        for v in self.base:
            self.assertNotIn("xlsx", v)
            self.assertNotIn("sentences", v)
            self.assertLessEqual(sum(b["findings"] for b in v["by_source"]), v["findings"], v["slug"])


class NoindexPredicate(unittest.TestCase):
    """구글 제외는 공용 술어 하나 — EU 뷰의 findings 를 본다(기준선 10 은 그대로)."""

    def test_shared_threshold(self):
        sys.path.insert(0, str(ROOT))
        import render  # noqa: E402
        self.assertEqual(render.CLAUSE_GOOGLE_MIN_FINDINGS, 10)
        self.assertTrue(render.clause_google_noindex({"family": "eu", "findings": 9}))
        self.assertFalse(render.clause_google_noindex({"family": "eu", "findings": 10}))


if __name__ == "__main__":
    unittest.main()
