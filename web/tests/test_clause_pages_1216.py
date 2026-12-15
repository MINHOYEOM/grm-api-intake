#!/usr/bin/env python3
"""조항 페이지 확장 (2026-12-16) — 집계 근거 확장(본문 ∪ DB 엣지)·캐나다 조항·표현 패턴·연도 비율·구글 얇음 규칙.

CI 는 `tests/test_web_clause_pages_1216.py` shim 으로 순회한다. 직접:
  python web/tests/test_clause_pages_1216.py
"""
from __future__ import annotations

import pathlib
import sys
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = WEB_DIR.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(REPO_ROOT))
import render  # noqa: E402

CAT = [{"code": "21 CFR 211.42", "title_en": "Design and construction features",
        "official_url": "https://www.ecfr.gov/x#p-211.42"},
       {"code": "21 CFR 211.34", "title_en": "Consultants", "official_url": ""},
       {"code": "21 CFR 211.100", "title_en": "Written procedures", "official_url": ""}]


def _f(fid, orig, ko="귀사는 절차를 따르지 않았다. 두 번째 문장이다.", refs=None):
    return {"finding_id": fid, "text_orig": orig, "text_ko": ko, "cfr_refs": refs or []}


def _doc(did, source, date, findings, firm=None):
    return {"document_id": did, "slug": did, "agency": "FDA", "source": source,
            "firm_name": firm or f"Firm {did}", "published_date": date,
            "evidence_url": "https://example.org/" + did, "findings": findings}


LEAD = "Your firm failed to establish adequate written procedures"


class EdgeCountingTest(unittest.TestCase):
    def setUp(self):
        # d1: 본문 인용 + 같은 지적이 엣지에도 있음(중복), d2: 엣지만, d3: 본문만, d4: 인용 없음
        self.docs = {"documents": [
            _doc("d1", "FDA 483", "2024-03-01", [_f("f1", LEAD + ".", refs=["21 CFR 211.42(a)"])]),
            _doc("d2", "FDA 483", "2024-04-01", [_f("f2", LEAD + ". More.")]),
            _doc("d3", "FDA Warning Letter", "2023-05-01", [_f("f3", LEAD + ".", refs=["21 CFR 211.42"])]),
            _doc("d4", "FDA 483", "2022-01-01", [_f("f4", "Other.")]),
        ]}
        self.edges = {"d1": [["f1", "21 CFR 211.42", "21 CFR 211.42(a)"]],
                      "d2": [["f2", "21 CFR 211.42", "21 CFR 211.42"]]}

    def test_default_none_equals_old_body_only(self):
        a = render.build_clause_views(self.docs, CAT)
        b = render.build_clause_views(self.docs, CAT, clauses_by_doc=None)
        self.assertEqual(a, b)
        self.assertEqual(a, [])          # 본문만으로는 2건 → 임계 3 미달

    def test_edges_counted_and_deduped(self):
        v = render.build_clause_views(self.docs, CAT, clauses_by_doc=self.edges)
        self.assertEqual([c["section"] for c in v], ["211.42"])
        self.assertEqual((v[0]["findings"], v[0]["documents"]), (3, 3))   # f1 은 한 번만
        self.assertEqual(v[0]["family"], "cfr")

    def test_en_tree_skips_hangul_bodies(self):
        self.docs["documents"][1]["findings"][0]["text_orig"] = "한글이 섞인 원문"
        v = render.build_clause_views(self.docs, CAT, lang="en", clauses_by_doc=self.edges)
        self.assertEqual(v, [])

    def test_consultant_boilerplate_not_counted_from_body(self):
        boiler = ("Because you failed to correct repeat violations, engaging a consultant qualified "
                  "as set forth in 21 CFR 211.34 to assist your firm.")
        docs = {"documents": [_doc(f"c{i}", "FDA Warning Letter", f"2023-0{i}-01",
                                   [_f(f"g{i}", boiler, refs=["21 CFR 211.34"])]) for i in range(1, 5)]}
        self.assertEqual(render.build_clause_views(docs, CAT), [])
        # DB 엣지로 온 211.34 는 그대로 센다
        edges = {f"c{i}": [[f"g{i}", "21 CFR 211.34", "21 CFR 211.34"]] for i in range(1, 4)}
        v = render.build_clause_views(docs, CAT, clauses_by_doc=edges)
        self.assertEqual([(c["section"], c["documents"]) for c in v], [("211.34", 3)])
        # 상투 문단이 아닌 본문 인용은 센다
        docs2 = {"documents": [_doc(f"e{i}", "FDA 483", f"2023-0{i}-01",
                                    [_f(f"h{i}", "Consultant lacked qualifications (21 CFR 211.34).",
                                        refs=["21 CFR 211.34"])]) for i in range(1, 4)]}
        self.assertEqual(len(render.build_clause_views(docs2, CAT)), 1)


class HealthCanadaTest(unittest.TestCase):
    def test_hc_view(self):
        docs = {"documents": [
            _doc(f"h{i}", "Health Canada Inspection", f"2024-0{i}-01", [_f(f"x{i}", "Quality control dept lacks authority.")])
            for i in range(1, 4)]}
        edges = {f"h{i}": [[f"x{i}", "Canada C.02.015", "C.02.015 - Quality control department"]] for i in range(1, 4)}
        v = render.build_clause_views(docs, CAT, clauses_by_doc=edges)
        self.assertEqual(len(v), 1)
        c = v[0]
        self.assertEqual((c["family"], c["slug"], c["code"], c["display"], c["section"]),
                         ("hc", "ca-c-02-015", "Canada C.02.015", "C.02.015", "C.02.015"))
        self.assertEqual(c["title_en"], "Quality control department")
        self.assertEqual(c["official_url"],
                         "https://laws-lois.justice.gc.ca/eng/regulations/C.R.C.,_c._870/FullText.html#s-C.02.015")
        self.assertEqual(c["terms"], [])
        self.assertEqual([b["source"] for b in c["by_source"]], ["Health Canada Inspection"])

    def test_doc_clause_view_links_hc_page(self):
        doc = {"findings": [_f("x1", "Quality control dept lacks authority.")]}
        kg = [["x1", "Canada C.02.015", "C.02.015 - Quality control department"]]
        pv = {"C.02.015": {"documents": 5, "slug": "ca-c-02-015", "title_en": "Quality control department"}}
        rows = render.doc_clause_view(doc, {}, "ko", kg, {"C.02.015": 9}, pv)
        self.assertEqual((rows[0]["slug"], rows[0]["others"]), ("ca-c-02-015", 4))
        rows = render.doc_clause_view(doc, {}, "ko", kg, {"C.02.015": 4})
        self.assertEqual((rows[0]["slug"], rows[0]["others"]), ("", 3))

    def test_doc_clause_view_counts_edge_for_others(self):
        cl = {"211.42": {"code": "21 CFR 211.42", "slug": "211-42", "documents": 3, "title_en": ""}}
        doc = {"findings": [_f("x1", "Some text.")]}
        rows = render.doc_clause_view(doc, cl, "ko", [["x1", "21 CFR 211.42", "211.42"]])
        self.assertEqual(rows[0]["others"], 2)      # 이 문서도 집계에 들어 있으므로 뺀다


class StatsTest(unittest.TestCase):
    def _rows(self):
        rows = []
        for i in range(4):
            rows.append({"source": "FDA 483", "document_id": f"a{i}", "finding_id": f"fa{i}",
                         "published_date": f"2024-0{i + 1}-01",
                         "text_orig": f"OBSERVATION {i + 1} {LEAD}. For batch {i}.",
                         "text_ko": "절차를 수립하지 않았다. 다음."})
        for i in range(3):
            rows.append({"source": "FDA Warning Letter", "document_id": f"w{i}", "finding_id": f"fw{i}",
                         "published_date": f"2023-0{i + 1}-01",
                         "text_orig": "Your firm failed to establish adequate written procedures. Next.",
                         "text_ko": "귀사는 절차를 수립하지 않았다. 둘째."})
        rows.append({"source": "FDA 483", "document_id": "z", "finding_id": "fz",
                     "published_date": "2021-01-01", "text_orig": "Unique one-off sentence here.", "text_ko": "단발이다."})
        rows.sort(key=lambda r: (r["published_date"], r["document_id"], r["finding_id"]), reverse=True)
        return rows

    def test_patterns_group_threshold_and_determinism(self):
        rows = self._rows()
        s1 = render.clause_stats(rows, {})
        s2 = render.clause_stats(list(rows), {})
        self.assertEqual(s1, s2)
        pats = s1["patterns"]
        self.assertEqual(len(pats), 1)                 # 12단어 키가 같은 건 WL 3건 + 483 4건(앞 12단어 동일)
        self.assertEqual(pats[0]["n"], 7)
        self.assertEqual(pats[0]["source"], "FDA 483")
        self.assertEqual(pats[0]["en"], "Your firm failed to establish adequate written procedures")
        self.assertEqual(pats[0]["ko"], "절차를 수립하지 않았다.")   # 가장 최근(483 2024-04) 지적의 국문 첫 문장
        self.assertEqual(s1["pattern_cover"], round(7 / 8, 3))
        self.assertEqual(render.clause_stats(rows, {}, "en")["patterns"][0]["ko"], "")

    def test_patterns_omitted_below_threshold(self):
        s = render.clause_stats(self._rows()[:2], {})
        self.assertEqual(s["patterns"], [])
        self.assertEqual(s["pattern_cover"], 0.0)

    def test_lead_helpers(self):
        self.assertEqual(render._clause_lead("OBSERVATION 3 Foo bar baz. Next."), "Foo bar baz")
        self.assertEqual(render._clause_lead("Inspected by U.S. staff. Next."), "Inspected by U.S. staff")
        self.assertEqual(render._clause_lead("Sentence ends CGMP. Then more (b)(4). End"), "Sentence ends CGMP. Then more (b)(4)")

    def test_by_source_order_and_latest(self):
        s = render.clause_stats(self._rows(), {})
        self.assertEqual([b["source"] for b in s["by_source"]], ["FDA 483", "FDA Warning Letter"])
        self.assertEqual(s["by_source"][0], {"source": "FDA 483", "findings": 5, "documents": 5})
        self.assertEqual(s["latest"], "2024-04-01")

    def test_year_share_denominator_gate(self):
        denoms = {("FDA 483", "2024"): 40, ("FDA 483", "2023"): 19, ("FDA Warning Letter", "2023"): 30}
        s = render.clause_stats(self._rows(), denoms)
        by = {blk["source"]: blk["rows"] for blk in s["years"]}
        self.assertEqual([c["year"] for c in by["FDA 483"]], ["2024"])      # 2023 은 분모 19 < 20
        self.assertEqual((by["FDA 483"][0]["n"], by["FDA 483"][0]["pct"]), (4, 10.0))
        self.assertEqual((by["FDA Warning Letter"][0]["n"], by["FDA Warning Letter"][0]["pct"]), (3, 10.0))

    def test_samples_per_source(self):
        v = render.build_clause_views(
            {"documents": [_doc(f"s{i}", "FDA 483" if i < 5 else "FDA Warning Letter", f"2024-0{i + 1}-01",
                                [_f(f"q{i}", LEAD + ".", refs=["21 CFR 211.100"])]) for i in range(8)]}, CAT)
        smp = v[0]["samples"]
        self.assertEqual([s["source"] for s in smp], ["FDA 483", "FDA 483", "FDA Warning Letter", "FDA Warning Letter"])
        self.assertTrue(all("lead" in s for s in smp))


class GoogleThinTest(unittest.TestCase):
    def test_predicate(self):
        n = render.CLAUSE_GOOGLE_MIN_FINDINGS
        self.assertTrue(render.clause_google_noindex({"findings": n - 1}))
        self.assertFalse(render.clause_google_noindex({"findings": n}))

    def test_groups_numeric_order(self):
        views = [{"section": s, "family": "cfr", "slug": s, "display": s, "code": s}
                 for s in ("211.100", "211.22", "211.42", "210.3")]
        views.append({"section": "C.02.015", "family": "hc", "slug": "ca", "display": "C.02.015", "code": "x"})
        g = render.build_clause_groups(views)
        self.assertEqual([x["key"] for x in g], ["cfr-210", "cfr-211-b", "cfr-211-c", "cfr-211-f", "hc-c.02"])


if __name__ == "__main__":
    unittest.main()
