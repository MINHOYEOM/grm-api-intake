"""회람용 한 장(A4 인쇄)·복사 글·링크 미리보기 가드 (2026-12-25).

1. 지적 문서 면마다 '회람용 한 장' 버튼 하나, 인쇄 틀은 <template> 안(화면·검색 본문에 안 섞임).
2. circulate.js 는 화면에서 읽기만 한다 — 네트워크 호출·화면 문구 없음, 읽는 자리표가 템플릿에 실제로 있다.
3. 복사 글 = 제목·세 줄 이내·주소. 카드는 링크만으로 어느 카드인지 알 수 없어 글을 함께 복사한다.
4. 미리보기 제목에 기관·날짜, 설명에 첫 지적. 검색용 제목·설명은 따로다. 영문 면에 한글이 없다.
"""
from __future__ import annotations

import html as htmllib
import pathlib
import re
import shutil
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
WEB = REPO / "web"
for _p in (REPO, WEB / "tests", WEB):
    sys.path.insert(0, str(_p))
import render  # noqa: E402
import shared_site_build  # noqa: E402

HANGUL = re.compile(r"[가-힣]")


def _read(*parts: str) -> str:
    return WEB.joinpath(*parts).read_text(encoding="utf-8")


def _meta(page: str, attr: str, name: str) -> str:
    return htmllib.unescape(re.search(r'<meta %s="%s" content="([^"]*)"' % (attr, name), page).group(1))


class CirculatePagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_sheet_"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.out = cls.tmp / "site"
        shared_site_build.build_single_shared(cls.out, doc_pages=True)

    def test_every_doc_page(self):
        seen = {"ko": 0, "en": 0}
        for lang, root in (("ko", self.out), ("en", self.out / "en")):
            for path in sorted((root / "findings" / "doc").glob("*/index.html")):
                page, rel = path.read_text(encoding="utf-8"), path.parent.name
                seen[lang] += 1
                self.assertEqual(len(re.findall(r"<button[^>]*\bdata-sheet\b", page)), 1, rel)
                self.assertEqual(page.count('<template id="grm-sheet-tpl">'), 1, rel)
                title, desc = _meta(page, "property", "og:title"), _meta(page, "property", "og:description")
                h1 = htmllib.unescape(re.search(r'<h1 class="fd-h1">(.*?)</h1>', page, re.S).group(1)).strip()
                self.assertTrue(title.startswith(h1), f"{rel}: {title!r}")
                self.assertRegex(title, r"\d{4}-\d{2}-\d{2}", rel)
                self.assertLessEqual(len(desc), 200, rel)
                summary = htmllib.unescape(re.search(r'data-share-summary="([^"]*)"', page).group(1))
                self.assertLessEqual(len(summary.split("\n")), 3, rel)
                if lang == "en":
                    sheet = re.search(r'<div class="gs".*?</template>', page, re.S).group(0)
                    for text in (title, desc, summary, sheet):
                        self.assertIsNone(HANGUL.search(text), f"{rel}: {text[:80]!r}")
        self.assertTrue(seen["ko"] and seen["en"], seen)

    def test_brief_cards(self):
        page = next(p for p in sorted((self.out / "briefs").glob("*/index.html"))).read_text(encoding="utf-8")
        cards = page.count('class="grm-card-actions"')
        self.assertGreater(cards, 0)
        self.assertEqual(len(re.findall(r"<button[^>]*\bdata-sheet\b", page)), cards)
        self.assertEqual(page.count('<template id="grm-sheet-tpl">'), 1)


class CirculateSourceTest(unittest.TestCase):
    def test_script_only_reads_the_page(self):
        js = _read("assets", "circulate.js")
        self.assertIsNone(HANGUL.search(js))
        for bad in ("fetch(", "XMLHttpRequest", "sendBeacon", "innerHTML", "http://", "https://"):
            self.assertNotIn(bad, js)

    def test_every_slot_exists_in_the_template(self):
        js, tpl = _read("assets", "circulate.js"), _read("partials", "circulate_sheet.html")
        slots = set(re.findall(r"\b(?:q|put)\('([a-z-]+)'", js))
        self.assertGreater(len(slots), 8)
        for s in slots:
            self.assertIn(f'data-gs="{s}"', tpl)

    def test_selectors_match_the_templates(self):
        """화면 클래스 이름이 바뀌면 인쇄가 조용히 비므로, 읽는 이름이 템플릿에 남아 있는지 본다."""
        doc, card = _read("templates", "findings_doc.html"), _read("partials", "card.html")
        for name in ("fd-h1", "fd-meta", "fd-chip", "fd-gist", "fd-src", "fd-item", "fd-cat", "fd-text", "data-asof", "data-cat"):
            self.assertIn(name, doc)
        for name in ("kline", "c-title", "hook-line", "summary", "facts-meta", "insp-list", "facts2", "chk", "src", "obs-num"):
            self.assertIn(name, card)

    def test_normal_printing_is_untouched(self):
        tpl = _read("partials", "circulate_sheet.html")
        block = re.search(r"@media print\{(.*?)\n  \}", tpl, re.S).group(1)
        for line in filter(None, (x.strip() for x in block.splitlines())):
            self.assertTrue(line.startswith("html.gs-on"), line)
        self.assertLess(tpl.index("<template"), tpl.index("@page"))

    def test_card_copy_carries_text_and_address(self):
        base = _read("templates", "base.html")
        self.assertIn("writeText(text+'\\n'+url)", base)
        self.assertIn("out.length<3", base)


class ShareLinesTest(unittest.TestCase):
    DOC = {"agency": "FDA", "source": "FDA 483", "firm_name": "Acme", "published_date": "2026-12-01", "inspection_date": "2026-11-01",
           "findings": [{"text_ko": "가 " * 100, "text_orig": "word " * 60}, {"text_ko": "둘째 지적."}, {"text_ko": "셋째."}]}

    def test_long_text_is_marked_and_limited(self):
        lines = render.doc_share_lines(self.DOC)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith("…") and len(lines[0]) <= 113, lines[0])
        self.assertEqual(lines[1], "2. 둘째 지적.")

    def test_english_skips_korean_only_findings(self):
        lines = render.doc_share_lines(self.DOC, "en")
        self.assertEqual(len(lines), 1)
        self.assertIsNone(HANGUL.search(lines[0]))

    def test_mfds_title_names_the_agency(self):
        p = render.doc_link_preview({**self.DOC, "agency": "MFDS", "source": "MFDS"}, {"MFDS": "식품의약품안전처"})
        self.assertEqual(p["og_title"], "Acme 지적사항 (식품의약품안전처 2026-11-01 실사)")


if __name__ == "__main__":
    unittest.main()
