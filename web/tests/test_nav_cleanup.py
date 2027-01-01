#!/usr/bin/env python3
"""[메뉴 3개·찾아보기·전역 검색 2026-11-12 · 대표 확정안] 상단 메뉴·찾아보기·푸터·'다음으로 볼 것'.

  · 상단 nav: 주간 브리프 / 찾아보기 / 관심 목록(반응 계층이 켜진 빌드만) — "지적사항" 메뉴 없음
  · 탭 3묶음(찾기·경향·점검, #1533)은 폐기 — 어느 면에도 `fnd-seg` 가 없다
  · 찾아보기(/browse/): 옛 탭이 잇던 면을 전부 잇고, 링크는 전부 실재하는 페이지로
  · 헤더 검색칸 → /search/(noindex·sitemap 제외), 색인 assets/lookup*.json
  · 푸터 '찾아보기' 열 · 옛 둘러보기 주소(/findings/browse/)는 /browse/ 로 301
  · 다음으로 볼 것: 용어 낱장·문서·업체 페이지에만, 링크는 전부 실재하는 페이지로

CI 는 `tests/test_web_nav_cleanup.py` shim 으로 순회한다. 직접:
  python web/tests/test_nav_cleanup.py
"""
from __future__ import annotations

import json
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
sys.path.insert(0, str(WEB_DIR / "tests"))
import shared_site_build  # noqa: E402


# 옛 탭 3묶음이 잇던 면 — 이제 찾아보기가 잇는다(nav 의 '찾아보기'가 켜진다).
ZONE_PAGES = [
    "findings/index.html", "findings/docs/index.html", "findings/c/index.html",
    "findings/agency/index.html", "findings/firm/index.html",
    "findings/import-alerts/index.html", "findings/inspector/index.html",
    "findings/trends/index.html", "findings/citations/index.html",
    "findings/citations/firms/index.html", "findings/inspections/index.html",
    "findings/coverage/index.html", "findings/examples/index.html",
    "findings/examples/pmda/index.html", "findings/examples/mhra/index.html",
    "findings/reply/index.html",
]
# 찾아보기가 반드시 잇는 면(옛 탭의 화면 전부 + 용어사전·자료실·이용안내).
BROWSE_MUST = [
    "findings/firm/", "findings/inspector/", "glossary/", "findings/trends/",
    "findings/c/", "findings/inspections/", "findings/docs/", "findings/",
    "findings/coverage/", "library/", "guide/",
]
# [2026-12-23] '483 회신 점검'(자가점검표 자리)은 첫 화면에 두지 않고 '많이 인용된 조항' 화면이 잇는다.
STRIP_H = "다음으로 볼 것"


def _nav(html: str) -> tuple[str, str]:
    m = re.search(r'<nav id="navmenu">(.*?)</nav>', html, re.S)
    assert m, "navmenu 없음"
    tabs, _sep, more = m.group(1).partition('<span class="navmore">')
    return tabs, more


def _labels(fragment: str) -> list[str]:
    return [re.sub(r"<[^>]+>", "", t).strip()
            for t in re.findall(r"<a [^>]*>(.*?)</a>", fragment, re.S)]


def _fnd_col(html: str, h5: str = "찾아보기") -> str:
    i = html.index(f'<div class="foot-fnd"><h5>{h5}</h5>')
    return html[i:html.index("</div>", i)]


def _strip(html: str) -> str | None:
    i = html.find('<aside class="wrap grm-next"')
    return None if i < 0 else html[i:html.index("</aside>", i)]


class NavCleanupRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_nav1_"))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, ignore_errors=True)
        cls.out = cls._tmp / "site"
        shared_site_build.build_single_shared(cls.out, doc_pages=True)

    def _read(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding="utf-8")

    def _all_pages(self):
        return sorted(self.out.rglob("index.html"))

    # ── 상단 nav ─────────────────────────────────────────────────────────
    def test_nav_is_brief_browse_watchlist(self):
        for rel in ("index.html", "archive/index.html", "findings/trends/index.html",
                    "glossary/index.html", "browse/index.html"):
            tabs, more = _nav(self._read(rel))
            self.assertNotIn("이번 주 소식", tabs + more, rel)
            # 반응 계층(관심 목록)은 로컬·CI 빌드에서 꺼져 있다.
            self.assertEqual(_labels(tabs), ["주간 브리프", "찾아보기"], rel)
            self.assertNotIn("지적사항", tabs, rel)
            self.assertNotIn("주간 퀴즈", tabs + more, rel)

    def test_blog_link_footer_only_ko_only(self):
        """[블로그 입구 2026-12-10] 네이버 블로그 입구는 두 곳뿐 — 국문판 푸터 콘텐츠 열 끝 하나(새 탭)와
        용어사전 첫 화면 안내 한 줄. 헤더 메뉴·홈 본문·개별 용어 페이지에는 없다(대표 결정).
        블로그가 한국어뿐이라 영문판(/en/)에는 어디에도 없다."""
        url = render.NAVER_BLOG_HOME
        a = f'href="{url}" target="_blank" rel="noopener"'
        for rel in ("index.html", "archive/index.html", "glossary/index.html", "browse/index.html"):
            html = self._read(rel)
            tabs, more = _nav(html)
            self.assertNotIn(url, tabs + more, rel)
            foot = html[html.index('<footer class="site">'):]
            i = foot.index("<h5>콘텐츠</h5>")
            col = foot[i:foot.index("</div>", i)]
            self.assertEqual(_labels(col)[-1], "블로그", rel)
            self.assertEqual(col.count(a), 1, rel)
            # 푸터 1(+ 용어사전 첫 화면 안내 한 줄) — 헤더·홈 본문 등 다른 자리에는 없다.
            want = 2 if rel == "glossary/index.html" else 1
            self.assertEqual(html.count(url), want, rel)
        gl = self._read("glossary/index.html")
        self.assertIn('<p class="gl-blog">용어를 현장 상황으로 풀어 쓴 글은 <a href="' + url, gl)
        # 개별 용어 페이지에는 안내 줄이 없다(푸터 하나뿐).
        terms = [p for p in sorted((self.out / "glossary").glob("*/index.html"))
                 if '<footer class="site">' in p.read_text(encoding="utf-8")][:5]
        self.assertTrue(terms)
        for p in terms:
            t = p.read_text(encoding="utf-8")
            self.assertNotIn("gl-blog", t, str(p))
            self.assertEqual(t.count(url), 1, str(p))
        for p in sorted((self.out / "en").rglob("index.html")):
            self.assertNotIn("blog.naver.com", p.read_text(encoding="utf-8"), str(p))

    def test_zone_pages_light_browse_tab(self):
        for rel in ZONE_PAGES + ["glossary/index.html", "library/index.html", "browse/index.html"]:
            tabs, _ = _nav(self._read(rel))
            self.assertIn('class="on">찾아보기</a>', tabs, rel)

    def test_archive_top_links_latest_issue(self):
        html = self._read("archive/index.html")
        m = re.search(r'<a class="arc-now[^"]*"[^>]*href="([^"]+)"', html)
        self.assertIsNotNone(m, "아카이브 맨 위 '이번 주 브리프' 블록이 없다")
        self.assertLess(html.index('class="arc-now'), html.index('id="static-issues"'))
        latest = re.search(r'<a class="issue latest" href="([^"]+)"', html)
        self.assertEqual(m.group(1), latest.group(1))
        self.assertTrue((self.out / "archive" / m.group(1)).resolve().is_file())

    # ── 탭 3묶음 폐기 · 찾아보기 ─────────────────────────────────────────
    def test_no_segment_tabs_anywhere(self):
        for p in self._all_pages():
            html = p.read_text(encoding="utf-8")
            self.assertNotIn('class="fnd-seg"', html, str(p))

    def test_browse_links_every_former_tab_target(self):
        for root in ("", "en/"):
            html = self._read(root + "browse/index.html")
            main = html[html.index('<main class="bw">'):html.index("</main>")]
            here = (self.out / root / "browse")
            # 기관·색인 바로가기는 같은 페이지의 앵커(#kr, #grp-0) — 파일 판정은 앵커를 떼고 본다.
            dests = {here.joinpath(h.split("#", 1)[0]).resolve()
                     for h in re.findall(r'href="([^"]+)"', main) if not h.startswith("#")}
            for d in dests:
                self.assertTrue(d.is_file(), f"{root}browse → {d}")
            for must in BROWSE_MUST:
                target = (self.out / root / must / "index.html").resolve()
                if root and not target.is_file():
                    continue  # 영어 트리에 없는 면은 광고하지 않는다
                self.assertIn(target, dests, f"{root}browse 에 {must} 없음")

    def test_reply_check_reached_from_citations(self):
        """483 회신 점검은 찾아보기 첫 화면에 없고, '많이 인용된 조항' 화면에서 닿는다."""
        browse = self._read("browse/index.html")
        self.assertNotIn("findings/reply/", browse[browse.index('<main class="bw">'):browse.index("</main>")])
        cit = self._read("findings/citations/index.html")
        self.assertIn('class="cc-dl" href="../../findings/reply/index.html"', cit)

    def test_facet_views_kept_on_facet_pages(self):
        html = self._read("findings/c/index.html")
        self.assertIn('class="fnd-views"', html)

    def test_browse_redirect_and_sitemap(self):
        self.assertFalse((self.out / "findings" / "browse").exists())
        sm = (self.out / "sitemap.xml").read_text(encoding="utf-8")
        self.assertNotIn("findings/browse/", sm)
        self.assertIn("/browse/</loc>", sm)
        self.assertNotIn("/search/", sm)
        red = (self.out / "_redirects").read_text(encoding="utf-8")
        self.assertIn("/findings/browse/ /browse/ 301\n", red)
        self.assertIn("/en/findings/browse/ /en/browse/ 301\n", red)
        # /briefs/ 는 면이 없어 404 였다(2026-11-15) — 지난 호 목록으로.
        self.assertIn("/briefs/ /archive/ 301\n", red)
        self.assertIn("/en/briefs/ /en/archive/ 301\n", red)
        self.assertFalse((self.out / "briefs" / "index.html").exists())

    def test_no_trace_of_the_company_intro_without_members(self):
        """[2027-01-01] 회원 기능이 꺼진 빌드: 옛 /company/ 를 가리키는 링크·규칙·목록이 없고 푸터 링크가 모두 실재한다."""
        self.assertFalse((self.out / "company").exists())
        self.assertFalse((self.out / "me").exists())
        for name in ("_redirects", "llms.txt", "sitemap.xml", "sitemap-full.xml"):
            self.assertNotRegex(self._read(name), r"(?m)(^|/en|solutions\.com)/company[/ ]", name)
        for p in self._all_pages():
            self.assertNotRegex(p.read_text(encoding="utf-8"), r'href="[./]*(en/)?company/', str(p))
        for rel in ("index.html", "en/index.html", "glossary/index.html", "en/glossary/index.html", "browse/index.html"):
            html = self._read(rel)
            for h in re.findall(r'href="([^"#?]+)', html[html.index('<footer class="site">'):]):
                if not re.match(r"[a-z]+:|/assets/", h):
                    f = (self.out / rel).parent / h
                    self.assertTrue((f / "index.html" if h.endswith("/") else f).resolve().is_file(), f"{rel} → {h}")

    # ── 전역 검색 ─────────────────────────────────────────────────────────
    def test_header_search_form_and_search_page(self):
        for root in ("", "en/"):
            html = self._read(root + "glossary/index.html")
            m = re.search(r'<form class="nav-search" action="([^"]+)"', html)
            self.assertIsNotNone(m, root)
            self.assertTrue((self.out / root / "glossary").joinpath(m.group(1)).resolve().is_file())
            sp = self._read(root + "search/index.html")
            self.assertIn('name="robots" content="noindex', sp)
            self.assertNotIn('class="nav-search"', sp)  # 검색 화면 자신은 헤더 칸이 없다
            self.assertIn('id="grm-search-cfg"', sp)
        for name, lang in (("lookup.json", "ko"), ("lookup.en.json", "en")):
            d = json.loads((self.out / "assets" / name).read_text(encoding="utf-8"))
            self.assertEqual(d["schema"], "grm-lookup/v1")
            self.assertEqual(d["lang"], lang)
            self.assertTrue(d["terms"])
            pfx = "" if lang == "ko" else "en/"
            for t in d["terms"][:20]:
                self.assertTrue((self.out / pfx / "glossary" / t["id"] / "index.html").is_file(), t["id"])
            for f in d["firms"]:
                self.assertTrue((self.out / pfx / "findings" / "firm" / f["slug"] / "index.html").is_file(), f["slug"])
            for c in d["clauses"]:
                self.assertTrue((self.out / pfx / "findings" / "clause" / c["slug"] / "index.html").is_file(), c["slug"])
            if lang == "en":
                blob = json.dumps(d, ensure_ascii=False)
                self.assertIsNone(re.search(r'"n": "[^"]*[가-힣]', blob), "영어 색인 표제에 한글")

    # ── 푸터 '찾아보기' 열 ────────────────────────────────────────────────
    def test_footer_browse_column(self):
        for rel in ("index.html", "findings/trends/index.html", "glossary/index.html"):
            html = self._read(rel)
            col = _fnd_col(html)
            self.assertEqual(_labels(col)[-1], "전체 색인", rel)
            for h in re.findall(r'href="([^"]+)"', col):
                self.assertTrue((self.out / rel).parent.joinpath(h).resolve().is_file(), f"{rel} → {h}")
            foot = html[html.index('<footer class="site">'):]
            self.assertNotIn("<h5>지적사항</h5>", foot, rel)
            self.assertNotIn('class="foot-grp"', foot, rel)

    def test_footer_content_links_news_after_brief(self):
        """[2026-11-10] /news/ 는 상단 nav 가 아니라 푸터 콘텐츠 열, 주간 브리프 바로 다음."""
        for rel in ("index.html", "findings/index.html"):
            html = self._read(rel)
            i = html.index("<h5>콘텐츠</h5>")
            col = html[i:html.index("</div>", i)]
            labels = _labels(col)
            self.assertEqual(labels[:2], ["주간 브리프", "최근 규제 소식"], rel)
            href = re.search(r'href="([^"]*news/index\.html)"', col).group(1)
            self.assertTrue((self.out / rel).parent.joinpath(href).resolve().is_file(), rel)
            tabs, _ = _nav(html)
            self.assertNotIn("news/", tabs, rel)

    # ── 다음으로 볼 것 ────────────────────────────────────────────────────
    def _strip_targets(self):
        def pick(d, n):
            # 별칭 리다이렉트 스텁(base.html 을 쓰지 않는 장)은 대상이 아니다.
            out = [p for p in sorted(d.glob("*/index.html"))
                   if '<footer class="site">' in p.read_text(encoding="utf-8")]
            return out[:n]
        return {
            "glossary": pick(self.out / "glossary", 5),
            "doc": pick(self.out / "findings" / "doc", 5),
            "firm": pick(self.out / "findings" / "firm", 5),
            "en_glossary": pick(self.out / "en" / "glossary", 3),
            "en_doc": pick(self.out / "en" / "findings" / "doc", 3),
        }

    def test_strip_on_entry_pages_and_links_resolve(self):
        for kind, pages in self._strip_targets().items():
            self.assertTrue(pages, f"{kind} 페이지가 픽스처 빌드에 없다")
            for p in pages:
                html = p.read_text(encoding="utf-8")
                strip = _strip(html)
                self.assertIsNotNone(strip, f"{kind} {p}")
                self.assertEqual(html.count('class="wrap grm-next"'), 1)
                # 본문(main) 뒤 · 푸터 앞
                self.assertLess(html.rindex("</main>"), html.index('class="wrap grm-next"'))
                self.assertLess(html.index('class="wrap grm-next"'), html.index('<footer class="site">'))
                hrefs = re.findall(r'href="([^"]+)"', strip)
                self.assertIn("findings/reply/index.html", " ".join(hrefs))
                for h in hrefs:
                    if h.startswith("#"):
                        self.assertIn(f'id="{h[1:]}"', html, f"{p} → {h}")
                        continue
                    self.assertTrue((p.parent / h).resolve().is_file(), f"{p} → {h}")
        ko = self._strip_targets()["glossary"][0].read_text(encoding="utf-8")
        self.assertEqual(_labels(_strip(ko))[:2], ["이번 주 브리프", "483 회신 점검"])

    def test_strip_absent_elsewhere(self):
        entry_dirs = {self.out / "glossary", self.out / "findings" / "doc",
                      self.out / "findings" / "firm",
                      self.out / "en" / "glossary", self.out / "en" / "findings" / "doc",
                      self.out / "en" / "findings" / "firm"}
        checked = 0
        for p in self._all_pages():
            if p.parent.parent in entry_dirs:
                continue
            html = p.read_text(encoding="utf-8")
            if '<footer class="site">' not in html:
                continue
            self.assertIsNone(_strip(html), str(p))
            checked += 1
        self.assertGreater(checked, 20)

    def test_strip_subscribe_link_only_with_band(self):
        """구독 링크는 구독 밴드(#subscribe)가 그려질 때만 — 로컬·CI 빌드는 밴드가 꺼져 있다."""
        p = self._strip_targets()["glossary"][0]
        html = p.read_text(encoding="utf-8")
        self.assertNotIn('class="subscribe"', html)
        self.assertNotIn('href="#subscribe"', _strip(html))


    # ── [경로 보강 2026-12-02 · 대표 지적 '들어가면 돌아갈 길이 없다'] ───────────────
    def _crumb(self, html: str) -> str:
        m = re.search(r'<nav class="[^"]*crumb[^"]*"[^>]*>(.*?)</nav>', html, re.S)
        return m.group(1) if m else ""

    def test_entry_pages_have_crumb_back_to_browse(self):
        """용어사전·퀴즈·업체 찾기·자료실·용어 낱장·문서·조항 원문 — 경로 줄에 찾아보기 고리가 있다."""
        rels = ["glossary/index.html", "findings/firm/index.html"]
        rels += [p.relative_to(self.out).as_posix() for p in (self.out / "quiz").glob("index.html")]
        for sub in ("library", "glossary", "findings/doc"):
            kids = sorted(p for p in (self.out / sub).glob("*/index.html"))
            self.assertTrue(kids, sub)
            rels.append(kids[0].relative_to(self.out).as_posix())
        texts = sorted(p for p in (self.out / "clauses").rglob("index.html")
                       if len(p.relative_to(self.out / "clauses").parts) >= 4)
        if texts:
            rels.append(texts[0].relative_to(self.out).as_posix())
        for rel in rels:
            crumb = self._crumb(self._read(rel))
            self.assertTrue(crumb, f"경로 줄 없음: {rel}")
            self.assertRegex(crumb, r'href="(\.\./)*browse/"', rel)

    def test_doc_crumb_uses_public_documents_label(self):
        doc = sorted((self.out / "findings" / "doc").glob("*/index.html"))[0]
        crumb = self._crumb(doc.read_text(encoding="utf-8"))
        self.assertIn("공개 문서", crumb)
        self.assertNotIn("규제기관별", crumb)
        self.assertNotIn("지적사항 검색", crumb)

    def test_library_item_titles_open_in_same_tab(self):
        """자료실 문서 제목은 같은 탭에서 원문으로 — 뒤로 가기로 목록에 돌아온다."""
        for e in render.LIBRARY_REGISTRY:
            f = self.out / "library" / e["slug"] / "index.html"
            if not f.exists():
                continue
            for a in re.findall(r'<a class="lib-item-a"[^>]*>', f.read_text(encoding="utf-8")):
                self.assertNotIn('target="_blank"', a, e["slug"])

class NavCleanupTemplateTest(unittest.TestCase):
    def test_strip_wired_only_for_entry_templates(self):
        src = (WEB_DIR / "render.py").read_text(encoding="utf-8")
        wired = re.findall(r'emit\("([a-z_]+\.html)",[^\n]*\n\s*next_strip=True', src)
        self.assertEqual(sorted(set(wired)),
                         ["findings_doc.html", "findings_firm_page.html", "glossary_term.html"])

    def test_seg_partials_removed(self):
        for name in ("trends_seg.html", "findings_seg.html"):
            self.assertFalse((WEB_DIR / "partials" / name).exists(), name)
            for tpl in (WEB_DIR / "templates").glob("*.html"):
                self.assertNotIn(name, tpl.read_text(encoding="utf-8"), tpl.name)


if __name__ == "__main__":
    unittest.main()
