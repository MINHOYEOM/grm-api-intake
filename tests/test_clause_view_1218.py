"""조항 읽기 화면 12-18 — 대조 라벨·원문 왼쪽/국문 오른쪽·목차 중복 제거·EU 제목의 부속서 목록(네트워크 0)."""
from __future__ import annotations
import json
import re
import sys
import unittest
from pathlib import Path

import jinja2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
import clause_text_page as ct  # noqa: E402

STYLE = (ROOT / "web/templates/partials/clauses_style.html").read_text(encoding="utf-8")
PAGE = (ROOT / "web/templates/clause_text.html").read_text(encoding="utf-8")
BLOCK = (ROOT / "web/partials/clause_read_block.html").read_text(encoding="utf-8")
EN = json.loads((ROOT / "web/data/i18n/en.json").read_text(encoding="utf-8"))


def _col(selector_tail: str) -> str:
    m = re.search(r"\.ct-pair \.ct-ps-" + selector_tail + r" \.ct-p\{grid-column:(\d)", STYLE)
    assert m, selector_tail
    return m.group(1)


class PairedColumns(unittest.TestCase):
    def test_source_left_korean_right(self):
        self.assertEqual(_col("src"), "1")
        self.assertEqual(_col("ko"), "2")

    def test_divider_sits_on_korean_column(self):
        self.assertRegex(STYLE, r"\.ct-ps-ko \.ct-p\{grid-column:2;border-left:1px solid")
        self.assertNotRegex(STYLE, r"\.ct-ps-src \.ct-p\{grid-column:\d;border-left")


class ToggleLabel(unittest.TestCase):
    def test_label_is_daejo(self):
        for src in (PAGE, BLOCK):
            self.assertIn("_('대조')", src)
            self.assertNotIn("_('나란히')", src)
        self.assertEqual(EN["대조"], "Parallel")
        self.assertNotIn("나란히", EN)

    def test_tab_order(self):
        self.assertRegex(PAGE, r"_\('국문'\).*_\('대조'\).*_\('원문'\)")


class TocNoDuplicate(unittest.TestCase):
    def test_title_hidden_when_equal_to_number(self):
        li = re.search(r"<li class=\"d\{\{ c\.depth \}\}\">.*?</li>", PAGE).group(0)
        env = jinja2.Environment()
        t = env.from_string(li)
        c = {"depth": 0, "href": "x/", "number": "Principle", "title": "Principle"}
        out = t.render(c=c, rel_root="", clause={"href": ""}, doc={"source": {"lang": "en"}})
        self.assertEqual(out.count("Principle"), 1)
        c2 = dict(c, number="1.1", title="Scope")
        self.assertIn("Scope", t.render(c=c2, rel_root="", clause={"href": ""}, doc={"source": {"lang": "en"}}))


class EuHeading(unittest.TestCase):
    def test_title_lists_every_annex_with_pages(self):
        view = ct.build(ct.load_sources())
        eu = next(s for s in view["sources"] if s["key"] == "eu_gmp")
        annexes = [d["key"][5:] for d in eu["docs"] if d["key"].startswith("annex") and d["n_pages"]]
        self.assertGreater(len(annexes), 3)
        m = re.search(r"Annexes? ([\d, ]+)$", eu["title"])
        self.assertIsNotNone(m, eu["title"])
        self.assertEqual(m.group(1).split(", "), annexes)

    def test_range_helper(self):
        self.assertEqual(ct._num_ranges([1, 2, 3, 4, 5, 6, 7, 8, 9]), "1–9")
        self.assertEqual(ct._num_ranges([1, 2, 5]), "1, 2, 5")


class IchOfficialKorean(unittest.TestCase):
    def test_ko_url_replaces_preparing_note(self):
        lib = json.loads((ROOT / "web/data/library/ich.json").read_text(encoding="utf-8"))["items"]
        urls = {i["code"]: i["ko_url"] for i in lib if i.get("ko_url")}
        view = ct.build(ct.load_sources())
        ich = next(s for s in view["sources"] if s["key"] == "ich")
        seen = 0
        for d in ich["docs"]:
            code = d["code"].replace("ICH ", "")
            want = urls.get(code) or urls.get(re.sub(r"\(R\d+\)$", "", code), "")
            self.assertEqual(d["ko_official_url"], want, d["code"])
            seen += bool(want)
        self.assertGreaterEqual(seen, 1)
        self.assertRegex(PAGE.replace("\n", " "), r"if doc\.ko_official_url.*?target=\"_blank\" rel=\"noopener\".*?else.*?준비 중")
        self.assertIn("식약처 한글본", EN)

    def test_older_edition_is_flagged(self):
        urls = {"Q9": "https://x/q9", "Q7": "https://x/q7"}
        self.assertEqual(ct._ich_ko_url("ich", "ICH Q9(R1)", urls), ("https://x/q9", "Q9"))
        self.assertEqual(ct._ich_ko_url("ich", "ICH Q7", urls), ("https://x/q7", ""))
        self.assertEqual(ct._ich_ko_url("ich", "ICH Q9(R1)", {"Q9(R1)": "https://x/r1"}), ("https://x/r1", ""))
        self.assertEqual(ct._ich_ko_url("ich", "ICH Q12", urls), ("", ""))
        self.assertEqual(ct._ich_ko_url("cfr21", "ICH Q7", urls), ("", ""))
        self.assertIn("ko_official_older", PAGE)
        self.assertIn("({old} 초판 — 현행 {rev} 아님)", EN)


if __name__ == "__main__":
    unittest.main()
