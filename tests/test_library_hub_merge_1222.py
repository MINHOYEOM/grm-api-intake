"""규정·조항 한 화면 (2026-12-22 · 대표 승인 시안 A '세 갈래 + 조항 한 집').

1. /library/ 허브 = '규정·조항'. 기관 탭 하나씩(점진 향상 — 서버는 기관 구역을 전부 그리고, 스크립트가
   고른 기관만 보인다. 주소 #kr·#us… 가 탭을 고른다). 첫 탭은 국문 식약처, 영문 미국 FDA.
2. 미국 FDA 탭에 'FDA 지적에서 많이 인용된 조항' 상위 4줄 — /findings/citations/ 와 같은 순위, 조항 원문
   페이지가 있으면 그리로 잇는다. 전체 순위·조항별 지적 링크.
3. 조항 원문 페이지·문서 목차의 빵부스러기 가운데 마디 = '규정·조항' → library/ (화면·JSON-LD 같은 주소).
   옛 조항 원문 색인(/clauses/)으로 가는 내부 링크는 어디에도 없다(llms 포함).
4. 찾아보기: 조항별·많이 인용된 조항은 규정·조항 문으로 옮겼다. 지적사항 문은 '경향 모아보기' 한 줄.
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "web"))
sys.path.insert(0, str(REPO / "web" / "tests"))
sys.path.insert(0, str(REPO))
import render  # noqa: E402
import site_tmp  # noqa: E402,F401  (임시 폴더를 프로세스 끝에 지운다)
from shared_site_build import build_single_shared  # noqa: E402

B = render.SITE_BASE_URL
LIB_TPL = (REPO / "web" / "templates" / "library.html").read_text(encoding="utf-8")


def _main(html: str, marker: str = "<main>") -> str:
    return html[html.index(marker):html.index("</main>")]


def _breadcrumb_items(html: str) -> list[dict]:
    for blob in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        data = json.loads(blob)
        for node in data.get("@graph", [data]) if isinstance(data, dict) else []:   # 조항 페이지는 한 묶음에 함께 싣는다
            if node.get("@type") == "BreadcrumbList":
                return node["itemListElement"]
    return []


class RegViewUnitTest(unittest.TestCase):
    """뷰 — 기관 순서·묶음 소제목·많이 인용된 조항."""

    @classmethod
    def setUpClass(cls):
        cls.catalogs = render.load_library()
        cls.ct = render.clause_text_page.build(render.clause_text_page.load_sources())
        cls.cit = render.clause_citations.load_snapshot()

    def test_agency_order_per_language(self):
        ko = render.build_reg_view(self.catalogs, self.ct, lang="ko")
        en = render.build_reg_view(self.catalogs, self.ct, lang="en")
        self.assertEqual(ko[0]["key"], "kr")
        self.assertEqual(en[0]["key"], "us")
        # 첫 탭만 앞으로 — 나머지는 REG_AGENCIES 순서 그대로, 앵커 키 집합은 같다.
        order = [a[0] for a in render.REG_AGENCIES]
        rest = [a["key"] for a in en[1:]]
        self.assertEqual(rest, [k for k in order if k in rest])
        self.assertEqual({a["key"] for a in ko}, {a["key"] for a in en})

    def test_us_groups_split_clauses_and_guidance(self):
        us = next(a for a in render.build_reg_view(self.catalogs, self.ct, lang="ko") if a["key"] == "us")
        labels = [g["label"] for g in us["groups"]]
        self.assertEqual(labels[0], "조항 원문")
        if any(s["key"] == "fda_guidance" for s in self.ct["sources"]):
            self.assertIn("가이던스 원문", labels)
        self.assertEqual(sum(len(g["items"]) for g in us["groups"]), len(us["clauses"]))

    def test_top_cited_only_on_us_and_matches_ranking(self):
        if not self.cit:
            self.skipTest("FDA 인용 스냅샷 없음")
        top = render.reg_top_cited(self.cit, self.ct, "ko")
        self.assertEqual(len(top), render.REG_TOP_CITED_N)
        rows = render.clause_citations.ranking_view(self.cit)["rows"][:render.REG_TOP_CITED_N]
        self.assertEqual([t["code"] for t in top], [r["code"].removeprefix("21 CFR ") for r in rows])
        self.assertEqual([t["inspections"] for t in top], [r["inspections"] for r in rows])
        for t in top:
            if t["href"]:
                self.assertTrue(t["href"].startswith("clauses/cfr21/"), t)
        self.assertTrue(any(t["href"] for t in top), "상위 조항 중 원문 페이지로 잇는 것이 하나도 없다")
        view = render.build_reg_view(self.catalogs, self.ct, lang="ko", top_cited=top)
        for a in view:
            self.assertEqual(bool(a["top"]), a["key"] == "us", a["key"])

    def test_top_cited_empty_without_snapshot(self):
        self.assertEqual(render.reg_top_cited(None, self.ct), [])

    def test_template_tabs_are_underline_not_pills(self):
        css = LIB_TPL[LIB_TPL.index("<style>"):]
        tabs = re.search(r"\.rg-tabs a\{([^}]*)\}", css).group(1)
        self.assertNotIn("border-radius", tabs)
        self.assertNotIn("background", tabs)
        self.assertIn("border-bottom:2px solid", tabs)
        self.assertNotIn("Reference Library", LIB_TPL)


class LibraryHubMergeRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_libhub_"))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, ignore_errors=True)
        cls.out = cls._tmp / "site"
        build_single_shared(cls.out, doc_pages=True)

    def _read(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding="utf-8")

    def _sections(self, html):
        return re.findall(r'<section class="rg-ag" id="([a-z]+)"', html)

    # ── 허브 ──
    def test_hub_title_tabs_and_progressive_script(self):
        for rel, h1, lead in (("library/index.html", "규정·조항", "kr"),
                              ("en/library/index.html", "Regulations and clauses", "us")):
            with self.subTest(rel=rel):
                html = self._read(rel)
                self.assertIn(f"<title>{h1} · GRM</title>", html)
                self.assertRegex(html, rf'<h1[^>]*>{re.escape(h1)}</h1>')
                secs = self._sections(html)
                self.assertGreaterEqual(len(secs), 3)
                self.assertEqual(secs[0], lead)
                tabs = re.search(r'<nav class="rg-tabs"[^>]*>(.*?)</nav>', html, re.S).group(1)
                self.assertEqual(re.findall(r'href="#([a-z]+)"', tabs), secs)
                # 서버 출력은 전부 보임(스크립트 없을 때·검색엔진) — 숨김 클래스는 스크립트가 단다.
                self.assertNotIn('class="rg rg-js"', html)
                self.assertNotIn('class="rg-ag is-on"', html)
                self.assertIn("root.classList.add('rg-js')", html)
                self.assertIn("location.hash", html)
                self.assertIn("history.replaceState", html)

    def test_us_tab_top_cited_block(self):
        cit = render.clause_citations.load_snapshot()
        if not cit:
            self.skipTest("FDA 인용 스냅샷 없음")
        for rel, head, unit in (("library/index.html", "미국 FDA 지적에서 많이 인용된 조항", "실사"),
                                ("en/library/index.html", "Sections most cited in US FDA findings", "inspections")):
            with self.subTest(rel=rel):
                html = self._read(rel)
                us = html[html.index('<section class="rg-ag" id="us"'):]
                us = us[:us.index("</section>")]
                self.assertIn(head, us)
                block = us[us.index('<div class="rg-top">'):]
                rows = re.findall(r"<li>(.*?)</li>", block[:block.index("</ul>")], re.S)
                self.assertEqual(len(rows), render.REG_TOP_CITED_N)
                linked = re.findall(r'<li><a href="\.\./(clauses/cfr21/[^"]+)"', block)
                self.assertTrue(linked)
                for h in linked:
                    self.assertTrue((self.out / h / "index.html").is_file(), h)
                self.assertRegex(block, rf"<em>[\d,]+ {unit}</em>")
                self.assertIn('href="../findings/citations/index.html"', block)
                self.assertIn('href="../findings/clause/index.html"', block)
                # 다른 기관 탭에는 없다
                self.assertEqual(html.count('<div class="rg-top">'), 1)

    def test_hub_breadcrumb_visible_and_json_ld_same_url(self):
        for rel, pfx, name in (("library/index.html", "", "규정·조항"),
                               ("en/library/index.html", "en/", "Regulations and clauses")):
            with self.subTest(rel=rel):
                html = self._read(rel)
                crumbs = re.search(r'<nav class="grm-crumbs"[^>]*>(.*?)</nav>', html, re.S).group(1)
                self.assertIn(f"<span>{name}</span>", crumbs)
                self.assertIn('href="../browse/"', crumbs)
                items = _breadcrumb_items(html)
                self.assertEqual(items[-1]["name"], name)
                self.assertEqual(items[1]["item"], f"{B}/{pfx}browse/")
                self.assertIn(f'<link rel="canonical" href="{B}/{pfx}library/" />', html)

    # ── 조항 원문·문서 목차 빵부스러기 ──
    def _clause_pages(self, root=""):
        base = self.out / root / "clauses" / "cfr21"
        docs = sorted(p for p in base.iterdir() if p.is_dir())
        doc = docs[0]
        clause = sorted(p for p in doc.iterdir() if (p / "index.html").is_file())[0]
        return doc / "index.html", clause / "index.html"

    def test_clause_crumbs_point_to_library(self):
        for root, pfx, name in (("", "", "규정·조항"), ("en", "en/", "Regulations and clauses")):
            for page in self._clause_pages(root):
                with self.subTest(page=str(page)):
                    html = page.read_text(encoding="utf-8")
                    rel_lib = re.search(rf'<a href="([./]*library/)">{re.escape(name)}</a>', html)
                    self.assertIsNotNone(rel_lib, "보이는 빵부스러기에 규정·조항 → library/ 없음")
                    self.assertTrue((page.parent / rel_lib.group(1) / "index.html").resolve().is_file())
                    items = _breadcrumb_items(html)
                    self.assertEqual(items[2]["name"], name)
                    self.assertEqual(items[2]["item"], f"{B}/{pfx}library/")
                    self.assertNotIn('clauses/">', html.split("<main", 1)[1].split("</nav>", 1)[0])

    def test_no_internal_link_to_clauses_hub(self):
        hub = re.compile(r'href="(?:\.\./)*(?:en/)?clauses/(?:index\.html)?(?:#[^"]*)?"')
        skip = {self.out / "clauses" / "index.html", self.out / "en" / "clauses" / "index.html"}
        bad = []
        for p in self.out.rglob("*.html"):
            if p in skip:
                continue
            txt = p.read_text(encoding="utf-8")
            for m in hub.finditer(txt):
                # 상대 경로를 풀어 정말 색인을 가리키는지 본다(조항 문서 목차 clauses/x/y/ 는 제외).
                target = (p.parent / m.group(0)[6:-1].split("#")[0]).resolve()
                if target in {(self.out / "clauses").resolve(), (self.out / "en" / "clauses").resolve(),
                              (self.out / "clauses" / "index.html").resolve(),
                              (self.out / "en" / "clauses" / "index.html").resolve()}:
                    bad.append(str(p.relative_to(self.out)))
        self.assertEqual(bad, [])
        llms = self._read("llms.txt")
        self.assertNotIn(f"]({B}/clauses/)", llms)
        self.assertNotIn(f"]({B}/en/clauses/)", llms)
        self.assertIn(f"]({B}/library/)", llms)

    # ── 찾아보기 ──
    def _door(self, html, key):
        i = html.index(f'aria-labelledby="bw-{key}"')
        return html[i:html.index("</section>", i)]

    def test_browse_doors_moved_links(self):
        for root in ("", "en/"):
            with self.subTest(root=root):
                html = self._read(root + "browse/index.html")
                fnd, rules = self._door(html, "findings"), self._door(html, "rules")
                for p in ("findings/clause/", "findings/citations/"):
                    self.assertNotIn(f'href="../{p}index.html"', fnd, p)
                    self.assertIn(f'href="../{p}index.html"', rules, p)
                self.assertIn('href="../findings/trends/index.html"><span>', fnd)
                # 세 축(분류·기관·국가)은 경향 화면이 잇지 않아 짧은 줄에 남는다 — 고아 금지.
                self.assertIn('href="../findings/c/index.html"', fnd)
                self.assertIn('href="../library/index.html"', rules)
        ko = self._read("browse/index.html")
        self.assertIn('<h2 id="bw-rules">규정·조항</h2>', ko)
        rules = self._door(ko, "rules")
        first = re.search(r'<ul class="bw-items">\s*<li><a href="\.\./library/index\.html#([a-z]+)"', rules)
        self.assertEqual(first.group(1), "kr")
        en_rules = self._door(self._read("en/browse/index.html"), "rules")
        first = re.search(r'<ul class="bw-items">\s*<li><a href="\.\./library/index\.html#([a-z]+)"', en_rules)
        self.assertEqual(first.group(1), "us")
        fmore = re.search(r'<p class="bw-more">(.*?)</p>', self._door(ko, "findings"), re.S).group(1)
        self.assertLess(fmore.count("<a "), 9, "지적사항 문의 작은 링크가 다시 늘었다")


if __name__ == "__main__":
    unittest.main()
