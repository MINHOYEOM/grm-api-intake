"""조항 원문 페이지의 구조화 데이터 — 화면에 보이는 값만, 대조일은 실제 대조 기록만."""
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "web"), str(ROOT)]
import clause_check_status  # noqa: E402
import render  # noqa: E402

CRUMBS = render.build_breadcrumb_json_ld([("홈", "/"), ("10", "")])
DOC = {"code": "ICH Q10", "source": {"publisher": "ICH"}}
CLAUSE = {"code": "ICH Q10 1.1", "title": "Pharmaceutical <Development>", "url": "https://example.org/q10.pdf"}


def nodes(clause=CLAUSE, checked=None, lang="ko"):
    raw = render.build_clause_json_ld(CRUMBS, "https://grm-solutions.com/clauses/x/", lang, clause, DOC, checked)
    return raw, json.loads(raw)["@graph"]


class ClauseStructuredDataTest(unittest.TestCase):
    def test_breadcrumb_stays_and_the_page_node_points_to_the_official_text(self):
        raw, (crumb, page) = nodes()
        want = json.loads(CRUMBS)
        want.pop("@context")
        self.assertEqual(crumb, want)
        self.assertEqual(page["@type"], "WebPage")
        self.assertEqual((page["name"], page["alternateName"]), (CLAUSE["code"], CLAUSE["title"]))
        self.assertEqual(page["isBasedOn"]["url"], CLAUSE["url"])
        self.assertEqual(page["isBasedOn"]["publisher"]["name"], "ICH")
        self.assertNotIn("<", raw)

    def test_check_date_comes_only_from_a_clean_check_record(self):
        def date(checked):
            return nodes(checked=checked)[1][1].get("lastReviewed")
        self.assertEqual(date({"date": "2026-12-23", "changed": False}), "2026-12-23")
        for none in (None, {"date": "", "changed": False}, {"date": "2026-12-01", "changed": True}):
            self.assertIsNone(date(none), none)

    def test_every_clause_carries_only_its_own_visible_values(self):
        ct = render.clause_text_page
        dated = 0
        for lang in ("ko", "en"):
            for doc, clause in ct.pages(ct.build(ct.for_lang(ct.load_sources(), lang))):
                checked = clause_check_status.lookup(doc["source_key"], doc["key"])
                page = json.loads(render.build_clause_json_ld(
                    CRUMBS, "https://grm-solutions.com/" + clause["href"], lang, clause, doc, checked))["@graph"][1]
                self.assertTrue(page["isBasedOn"]["url"].startswith("https://"), clause["href"])
                self.assertTrue(page["isBasedOn"]["publisher"]["name"].strip(), clause["href"])
                self.assertEqual(page.get("alternateName"), clause["title"] or None, clause["href"])
                # 화면에 없는 문서 제목·요약·본문은 싣지 않는다.
                self.assertLessEqual(set(page), {"@type", "@id", "url", "name", "inLanguage", "alternateName",
                                                 "lastReviewed", "isBasedOn", "publisher"})
                dated += "lastReviewed" in page
        self.assertGreater(dated, 1000)


if __name__ == "__main__":
    unittest.main()
