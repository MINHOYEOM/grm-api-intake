"""gsc_index_sample.py — 순수 함수(표본 결정론·URL·요약) 확인. 네트워크 없음."""
from __future__ import annotations

import datetime as dt
from collections import Counter
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import gsc_index_sample as g  # noqa: E402


class GscIndexSampleTest(unittest.TestCase):
    def test_sample_is_deterministic_per_week_and_bounded(self):
        ids = [str(i) for i in range(100)]
        a = g.pick_sample(ids, 15, "2026-W46:ko:thin:")
        self.assertEqual(a, g.pick_sample(list(reversed(ids)), 15, "2026-W46:ko:thin:"))
        self.assertEqual(len(a), 15)
        self.assertNotEqual(a, g.pick_sample(ids, 15, "2026-W47:ko:thin:"))
        self.assertEqual(g.pick_sample(ids[:3], 15, "x"), sorted(ids[:3], key=lambda d: g.hashlib.sha256(("x" + d).encode()).hexdigest()))

    def test_urls(self):
        self.assertEqual(g.doc_url("159255", "ko"), "https://grm-solutions.com/findings/doc/159255/")
        self.assertEqual(g.doc_url("159255", "en"), "https://grm-solutions.com/en/findings/doc/159255/")

    def test_week_key(self):
        self.assertEqual(g.week_key(dt.date(2026, 11, 10)), "2026-W46")

    def test_summary_counts_by_bucket(self):
        rows = [{"lang": "ko", "bucket": "thin", "coverage": "Excluded by 'noindex' tag"},
                {"lang": "ko", "bucket": "thin", "coverage": "Excluded by 'noindex' tag"},
                {"lang": "en", "bucket": "thick", "error": "HTTP 429"}]
        s = g.summarize(rows)
        self.assertEqual(s["ko·thin"], {"Excluded by 'noindex' tag": 2})
        self.assertEqual(s["en·thick"], {"HTTP 429": 1})

    def test_buckets_use_render_predicate(self):
        thin = {"document_id": "a", "findings": [{"text_ko": "짧다"}]}
        thick = {"document_id": "b", "findings": [{"text_ko": "가" * 900} for _ in range(6)]}
        b = g.buckets([thin, thick], "ko")
        self.assertEqual(b, {"thin": ["a"], "thick": ["b"]})

    SITEMAP = (
        '<urlset>'
        '<url><loc>https://grm-solutions.com/</loc></url>'
        '<url><loc>https://grm-solutions.com/glossary/</loc></url>'
        '<url><loc>https://grm-solutions.com/glossary/oos/</loc></url>'
        '<url><loc>https://grm-solutions.com/glossary/capa/</loc></url>'
        '<url><loc>https://grm-solutions.com/glossary/deviation/</loc></url>'
        '<url><loc>https://grm-solutions.com/en/glossary/</loc></url>'
        '<url><loc>https://grm-solutions.com/en/glossary/oos/</loc></url>'
        '<url><loc>https://grm-solutions.com/en/glossary/capa/</loc></url>'
        '<url><loc>https://grm-solutions.com/findings/doc/1/</loc></url>'
        '<url><loc>https://grm-solutions.com/briefs/2026-11-30/</loc></url>'
        '<url><loc>https://grm-solutions.com/briefs/2026-12-07/</loc></url>'
        '</urlset>')

    def test_sitemap_glossary_slugs_split_by_language_and_skip_index(self):
        self.assertEqual(g.sitemap_glossary_slugs(self.SITEMAP),
                         {"ko": ["capa", "deviation", "oos"], "en": ["capa", "oos"]})
        self.assertEqual(g.sitemap_glossary_slugs(""), {"ko": [], "en": []})

    def test_latest_brief_from_sitemap(self):
        self.assertEqual(g.sitemap_latest_brief(self.SITEMAP), "2026-12-07")
        self.assertEqual(g.sitemap_latest_brief(""), "")

    def test_core_list_is_fixed(self):
        c = g.core_urls("2026-12-07")
        self.assertEqual(c["ko"], ["https://grm-solutions.com/", "https://grm-solutions.com/glossary/",
                                   "https://grm-solutions.com/findings/", "https://grm-solutions.com/archive/",
                                   "https://grm-solutions.com/briefs/2026-12-07/"])
        self.assertEqual(c["en"], ["https://grm-solutions.com/en/", "https://grm-solutions.com/en/glossary/",
                                   "https://grm-solutions.com/en/findings/"])
        self.assertEqual(len(g.core_urls("")["ko"]), 4)

    def test_extra_plan_buckets_are_deterministic_and_bounded(self):
        slugs = {"ko": [f"t{i}" for i in range(40)], "en": [f"t{i}" for i in range(39)]}
        plan = g.extra_url_plan("2026-W50", 15, slugs, "2026-12-07")
        self.assertEqual(plan, g.extra_url_plan("2026-W50", 15, {k: list(reversed(v)) for k, v in slugs.items()},
                                                "2026-12-07"))
        self.assertNotEqual(plan, g.extra_url_plan("2026-W51", 15, slugs, "2026-12-07"))
        counts = Counter((lang, bucket) for lang, bucket, _ in plan)
        self.assertEqual(counts, {("ko", "glossary"): 15, ("en", "glossary"): 15,
                                  ("ko", "core"): 5, ("en", "core"): 3})
        for lang, bucket, url in plan:
            if bucket == "glossary":
                self.assertTrue(url.startswith("https://grm-solutions.com/" + ("en/" if lang == "en" else "") + "glossary/"))
        # 하루 쿼터(2,000)·20분 제한 안 — 문서 4버킷(60) + 추가(38) 로 100 미만.
        self.assertLess(60 + len(plan), 100)

    def test_extra_plan_small_glossary_takes_all(self):
        plan = g.extra_url_plan("2026-W50", 15, {"ko": ["a"], "en": []}, "")
        self.assertEqual([p for p in plan if p[1] == "glossary"], [("ko", "glossary", "https://grm-solutions.com/glossary/a/")])

    def test_local_glossary_slugs_match_site_terms(self):
        s = g.local_glossary_slugs()
        self.assertEqual(s["ko"], s["en"])
        self.assertIn("gmp", s["ko"])

    def test_local_latest_brief_reads_file_names(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            for n in ("brief_web_2026_11_30.json", "brief_web_2026_12_07.json", "other.json"):
                (d / n).write_text("{}")
            self.assertEqual(g.local_latest_brief(d), "2026-12-07")

    def test_main_adds_glossary_and_core_rows_and_keeps_doc_rows(self):
        import json
        import os
        import tempfile
        from unittest.mock import patch
        docs = {"documents": [{"document_id": "a", "findings": [{"text_ko": "짧다"}]}]}
        with tempfile.TemporaryDirectory() as td:
            dp, op = pathlib.Path(td) / "docs.json", pathlib.Path(td) / "out.json"
            dp.write_text(json.dumps(docs), encoding="utf-8")
            fake_csc = type(sys)("collect_search_console")
            fake_csc.access_token = lambda raw: "tok"
            fake_csc.pick_site = lambda sites, host: "sc-domain:grm-solutions.com"
            fake_csc.list_sites = lambda tok: []
            with patch.dict(os.environ, {"GSC_SERVICE_ACCOUNT_JSON": "{}"}),                     patch.dict(sys.modules, {"collect_search_console": fake_csc}),                     patch.object(g, "fetch_sitemap", return_value=self.SITEMAP),                     patch.object(g, "inspect", return_value={"verdict": "PASS", "indexing": "INDEXING_ALLOWED"}):
                self.assertEqual(g.main(["--docs", str(dp), "--out", str(op)]), 0)
            rows = json.loads(op.read_text(encoding="utf-8"))["rows"]
        kinds = Counter((r["lang"], r["bucket"]) for r in rows)
        self.assertEqual(kinds[("ko", "thin")] + kinds[("en", "thin")], 2)
        self.assertEqual(kinds[("ko", "glossary")], 3)
        self.assertEqual(kinds[("en", "glossary")], 2)
        self.assertEqual(kinds[("ko", "core")], 5)
        self.assertEqual(kinds[("en", "core")], 3)

    def test_skips_cleanly_without_secret(self):
        import os
        old = os.environ.pop("GSC_SERVICE_ACCOUNT_JSON", None)
        try:
            self.assertEqual(g.main(["--docs", "nonexistent.json"]), 0)
        finally:
            if old is not None:
                os.environ["GSC_SERVICE_ACCOUNT_JSON"] = old


if __name__ == "__main__":
    unittest.main()
