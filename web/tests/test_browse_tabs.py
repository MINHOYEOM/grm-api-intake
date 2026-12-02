"""[찾아보기 B+ 2026-12-02] /browse/ 검색창 + 3탭 한 화면 — 구조·링크·경로 줄 가드.

· 탭 내용은 전부 서버 렌더(JS 없이도 링크가 크롤된다)
· 옛 찾아보기가 잇던 면은 하나도 빠지지 않는다(안내 줄로 옮긴 것 포함) — 주소는 바꾸지 않는다
· 소식은 입구가 아니다 · 항목 쪽에는 경로 줄 재료(data-*)가 있고 /browse/ 자신에는 없다
· 해시 키는 BROWSE_DOORS 한 곳에서 나온다
"""
import pathlib
import re
import shutil
import sys
import tempfile
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(WEB_DIR.parent))
import render  # noqa: E402

SINGLE_FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "single"

#: 옛 /browse/ 가 잇던 면(2026-12-02 이전) — 하나라도 빠지면 그 면으로 가는 길이 끊긴다.
OLD_BROWSE_PATHS = [
    "findings/firm/", "findings/inspector/", "findings/clause/", "glossary/",
    "findings/trends/", "findings/c/", "findings/agency/", "findings/country/",
    "findings/citations/", "findings/inspections/", "findings/docs/", "findings/",
    "findings/examples/", "findings/import-alerts/", "library/", "clauses/",
    "findings/checklist/", "inspection-notes/", "findings/coverage/", "guide/",
]


class BrowseTabsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_browse_"))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, ignore_errors=True)
        cls.out = cls._tmp / "site"
        render.render_site(SINGLE_FIXTURES, cls.out, render_doc_pages=True)

    def _read(self, rel):
        return (self.out / rel).read_text(encoding="utf-8")

    def _main(self, rel="browse/index.html"):
        h = self._read(rel)
        return h[h.index('<main class="bw"'):h.index("</main>")]

    def test_keys_are_ascii_hash_safe(self):
        for dk, _n, _s, tabs in render.BROWSE_DOORS:
            self.assertRegex(dk, r"^[a-z]+$")
            for tk, *_ in tabs:
                self.assertRegex(tk, r"^[a-z]+$")

    def test_all_panels_are_server_rendered(self):
        main = self._main()
        for dk, _n, _s, tabs in render.BROWSE_DOORS:
            for tk, *_ in tabs:
                if tk == "etc":
                    continue
                self.assertIn(f'data-door="{dk}" data-tab="{tk}"', main, f"{dk}/{tk} 패널이 HTML 에 없다")
        # 세 입구(소식 없음)
        self.assertEqual([d[0] for d in render.BROWSE_DOORS], ["rule", "find", "learn"])
        self.assertNotIn('data-door="news"', main)

    def test_every_old_browse_target_is_still_linked(self):
        main = self._main()
        for p in OLD_BROWSE_PATHS:
            if not (self.out / p / "index.html").is_file():
                continue
            self.assertIn(f'href="../{p}index.html', main, f"찾아보기에서 {p} 로 가는 길이 끊겼다")

    def test_about_row_has_moved_items_and_no_news_door(self):
        main = self._main()
        about = main[main.index('class="bw-about"'):]
        for p in ("about/", "guide/", "findings/coverage/", "news/"):
            if (self.out / p / "index.html").is_file():
                self.assertIn(f'href="../{p}index.html', about, p)
        self.assertIn("guide/index.html#sec-8", about)

    def test_trail_data_on_item_pages_not_on_browse(self):
        self.assertNotIn("data-hash=", self._read("browse/index.html"))
        h = self._read("findings/inspections/index.html")
        m = re.search(r'<script src="/assets/browse-nav\.js[^>]*data-hash="([^"]+)"[^>]*data-door-hash="([^"]+)"', h)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "find/trend")
        self.assertEqual(m.group(2), "find/firm")

    def test_trail_resolution(self):
        axes = []
        self.assertEqual(render.browse_trail_for("findings/firm/", axes), ("find", "firm"))
        self.assertEqual(render.browse_trail_for("en/findings/firm/", axes), ("find", "firm"))
        self.assertEqual(render.browse_trail_for("clauses/cfr21/part-211/", axes), ("rule", "fda"))
        self.assertEqual(render.browse_trail_for("clauses/mfds-gmp/x/", axes), ("rule", "mfds"))
        self.assertEqual(render.browse_trail_for("library/ich/", axes), ("rule", "ich"))
        self.assertEqual(render.browse_trail_for("glossary/foo/", axes), ("learn", "glossary"))
        self.assertEqual(render.browse_trail_for("findings/doc/abc/", axes), ("find", "docs"))
        self.assertEqual(render.browse_trail_for("findings/", axes), ("find", "clause"))
        self.assertIsNone(render.browse_trail_for("browse/", axes))
        self.assertIsNone(render.browse_trail_for("", axes))
        self.assertIsNone(render.browse_trail_for("archive/", axes))

    def test_nav_memory_script_on_every_page(self):
        for rel in ("index.html", "archive/index.html", "browse/index.html"):
            self.assertIn("/assets/browse-nav.js?v=", self._read(rel), rel)
        js = (WEB_DIR / "assets" / "browse-nav.js").read_text(encoding="utf-8")
        for banned in ("fetch(", "XMLHttpRequest", "sendBeacon"):
            self.assertNotIn(banned, js)

    def test_no_offsite_or_changed_urls(self):
        """주소 변경 0 — 탭 링크는 전부 사이트 안 상대경로·기존 페이지."""
        main = self._main()
        for href in re.findall(r'href="([^"#]+)', main):
            if href.startswith(("http", "mailto:")):
                self.fail(f"외부 링크: {href}")
            t = (self.out / "browse" / href).resolve()
            self.assertTrue(t.is_file(), f"없는 면: {href}")


if __name__ == "__main__":
    unittest.main()
