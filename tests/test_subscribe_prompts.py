"""구독 권유 정리 가드 (2026-11-26).

처음 온 사람이 한 화면에서 구독 권유를 다섯 번 만났다(헤더·첫 화면 띠·중간 칸·하단 띠·팝업).
기관 목록도 곳마다 달랐고("FDA·EU·영국·WHO·캐나다·식약처"·"FDA·EMA·PIC/S·식약처"·
"FDA·EU·식약처"), 한국어 화면에 영문 제목("Weekly Newsletter")이 섞였다.

지키는 것
1. 한 화면에 구독 칸은 하나(하단 밴드 또는 그 화면 첫 화면 칸) + 하단 팝업 하나.
   켜진 빌드(env-on)를 실제로 지어 페이지마다 센다.
2. 구독 문구의 기관 목록은 render._make_env 한 곳에서만 온다 — 템플릿에 손으로 적으면 실패.
3. 한국어 화면에 "Weekly Newsletter" 가 없다.
4. 폼이 있는 칸은 모두 동의 범위 문장(공지 메일의 근거)을 싣는다.
5. 팝업은 검은 띠가 아니다.
"""
from __future__ import annotations

import pathlib
import re
import shutil
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
WEB = REPO / "web"
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))
sys.path.insert(0, str(REPO))
import render  # noqa: E402
import site_tmp  # noqa: E402,F401  (임시 폴더를 프로세스 끝에 지운다)

TEMPLATES = WEB / "templates"
PARTIAL = WEB / "partials" / "sub_inline.html"
CONSENT = "사이트에 새로운 기능이 생기면 함께 안내드립니다"
CONSENT_EN = "let you know when the site gains new features"
AGENCY_LIST_RE = re.compile(r"(FDA|EMA|EU|식약처|PIC/S)·(FDA|EMA|EU|식약처|PIC/S|영국|WHO)")


def _subscribe_regions(base: str) -> list[str]:
    band = base[base.index('<section class="subscribe"'):base.index("</div></section>")]
    cta = base[base.index('<aside class="grm-cta"'):]
    cta = cta[:cta.index("</aside>")]
    return [band, cta]


class SubscribeTemplateRulesTest(unittest.TestCase):
    def test_agency_list_comes_from_one_place(self):
        self.assertEqual("·".join(render.SUBSCRIBE_AGENCIES), "FDA·EU·영국·WHO·캐나다·식약처")
        ko = render._make_env("ko")
        self.assertEqual(str(ko.globals["sub_agencies"]), "·".join(render.SUBSCRIBE_AGENCIES))
        self.assertEqual(ko.globals["sub_agency_n"], len(render.SUBSCRIBE_AGENCIES))
        en = render._make_env("en")
        self.assertIsNone(re.search(r"[가-힣]", str(en.globals["sub_agencies"])))
        base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        for region in _subscribe_regions(base) + [PARTIAL.read_text(encoding="utf-8")]:
            self.assertIsNone(AGENCY_LIST_RE.search(region),
                              "구독 문구에 기관 목록을 손으로 적었다 — {{ sub_agencies }} 를 쓴다")

    def test_band_facts_align_on_every_wrapped_row(self):
        """[2026-12-23] 사실 칸이 두 줄로 접히면 둘째 줄 첫 칸에 구분선·여백이 남아 밀려 보였다.
        칸마다 선·여백만큼 바깥으로 빼고 목록이 잘라야 어느 줄이든 첫 칸이 왼쪽 끝에 선다."""
        base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        ul = re.search(r"^\.grm-band-facts\{([^}]*)\}", base, re.M).group(1)
        li = re.search(r"^\.grm-band-facts li\{([^}]*)\}", base, re.M).group(1)
        self.assertIn("overflow:hidden", ul)
        pad = int(re.search(r"padding-left:(\d+)px", li).group(1))
        line = int(re.search(r"border-left:(\d+)px", li).group(1))
        self.assertIn(f"margin-left:-{pad + line}px", li)
        self.assertNotIn(".grm-band-facts li:first-child", base, "첫 칸 규칙은 첫 줄에만 맞는다")

    def test_one_block_per_page_in_templates(self):
        base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        self.assertIn("and not sub_inline_on %}\n{# 뉴스레터 구독 밴드(T1)", base)
        for path in sorted(TEMPLATES.glob("*.html")):
            src = path.read_text(encoding="utf-8")
            if path.name == "base.html" or "sub_inline.html" not in src:
                continue
            self.assertEqual(src.count("sub_inline.html"), 1, f"{path.name}: 구독 칸이 둘 이상")
            self.assertRegex(src, r"\{% set sub_inline_on = [^%]+%\}", f"{path.name}: 하단 밴드를 끄지 않았다")
            self.assertTrue("sub_slot='top'" in src or "sub_slot='after-findings'" in src,
                            f"{path.name}: 첫 화면 칸(top) 또는 문맥 자리 칸(after-findings)만 둔다")
            self.assertTrue("sub_anchor=True" in src or "sub_band=True" in src,
                            f"{path.name}: #subscribe 도착점이 없다")

    def test_no_english_kicker_on_korean_pages(self):
        base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        for m in re.finditer(r"Weekly Newsletter", base):
            line = base[base.rfind("\n", 0, m.start()) + 1:base.find("\n", m.end())]
            if "{#" in line or "<script" in line:
                continue
            self.assertIn("{% if lang == 'en' %}", line, "한국어 화면에 영문 제목이 나간다")

    def test_every_form_block_carries_consent(self):
        src = PARTIAL.read_text(encoding="utf-8")
        self.assertEqual(src.count(CONSENT), 2, "홈 밴드·줄형 칸 둘 다 동의 범위 문장을 싣는다")
        base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        band = _subscribe_regions(base)[0]
        self.assertGreaterEqual(band.count(CONSENT), 3, "하단 밴드 세 갈래 모두")

    def test_popup_is_not_a_dark_band(self):
        base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        rule = re.search(r"\.grm-cta\{([^}]*)\}", base).group(1)
        self.assertNotIn("background:var(--ink", rule)
        self.assertNotIn("color:#fff", rule)


class SubscribeBuiltSiteTest(unittest.TestCase):
    """켜진 빌드를 실제로 지어 화면마다 구독 칸 수를 센다(env 게이트 뒤라 골든이 못 보는 자리)."""

    @classmethod
    def setUpClass(cls):
        from test_render import _minimal_brief, _DOC_PAGES_IN_TESTS
        cls.tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_subp_"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        data, out = cls.tmp / "data", cls.tmp / "out"
        data.mkdir(parents=True)
        import json
        br = _minimal_brief("2026-06-15")
        (data / "brief_web_2026-06-15.json").write_text(json.dumps(br, ensure_ascii=False), encoding="utf-8")
        saved = (render.NEWSLETTER_FORM_ACTION, render.NEWSLETTER_FORM_ACTION_EN)
        try:
            render.NEWSLETTER_FORM_ACTION = "https://ko.example.com/subscribe"
            render.NEWSLETTER_FORM_ACTION_EN = "https://en.example.com/subscribe"
            render.render_site(data, out, render_doc_pages=_DOC_PAGES_IN_TESTS)
        finally:
            render.NEWSLETTER_FORM_ACTION, render.NEWSLETTER_FORM_ACTION_EN = saved
        cls.out = out

    def _pages(self):
        for p in sorted(self.out.rglob("index.html")):
            html = p.read_text(encoding="utf-8")
            if 'id="grm-cta"' in html:
                yield p.relative_to(self.out).as_posix(), html

    def test_at_most_one_block_and_one_popup_per_page(self):
        seen = 0
        for rel, html in self._pages():
            seen += 1
            blocks = html.count('<section class="subscribe"') + html.count('<aside class="grm-inl')
            self.assertLessEqual(blocks, 1, f"{rel}: 구독 칸 {blocks}개")
            self.assertEqual(html.count('<aside class="grm-cta"'), 1, rel)
            if blocks:
                self.assertEqual(html.count('id="subscribe"'), 1, f"{rel}: #subscribe 도착점")
                self.assertIn(CONSENT_EN if rel.startswith("en/") else CONSENT, html,
                              f"{rel}: 동의 범위 문장이 없다")
        self.assertGreater(seen, 10)

    def test_home_keeps_its_band_only(self):
        for rel in ("index.html", "en/index.html"):
            html = (self.out / rel).read_text(encoding="utf-8")
            self.assertEqual(html.count('data-sub-zone="home-band"'), 1, rel)
            self.assertNotIn('<section class="subscribe"', html, rel)


    # [영문 구독 2026-11-27] 영문 독자는 지적사항 상세·업체·조항·용어 면으로 검색해 곧장 들어온다.
    # 맨 아래 띠까지 내려가지 않으므로 이 면들은 첫 화면에 줄형 칸을 가져야 한다. 새 영문 면을
    # 만들면서 칸을 빼먹으면(= 6주간 구독 1명이던 상태로 돌아가면) 여기서 걸린다.
    EN_LANDING_PREFIXES = ("en/findings/doc/", "en/findings/firm/", "en/findings/clause/", "en/clauses/", "en/glossary/")

    def test_english_landing_pages_open_with_an_inline_card(self):
        checked = {}
        for rel, html in self._pages():
            pref = next((p for p in self.EN_LANDING_PREFIXES if rel.startswith(p)), None)
            if not pref or rel == pref + "index.html":
                continue
            checked[pref] = checked.get(pref, 0) + 1
            self.assertEqual(html.count('<aside class="grm-inl'), 1, f"{rel}: 영문 첫 화면 구독 칸이 없다")
            if 'data-sub-slot="after-findings"' in html:
                # [구독 문맥 자리 2026-12-11] 지적 문서·조항 원문 면은 첫 화면이 아니라 지적 목록 바로 뒤 —
                # 위치·개수는 tests/test_subscribe_placement.py 가 지킨다.
                continue
            self.assertEqual(html.count('data-sub-slot="top"'), 1, rel)
            card = html[html.index('<aside class="grm-inl'):]
            card = card[:card.index("</aside>")]
            self.assertIsNone(re.search(r"[가-힣]", card), f"{rel}: 영문 칸에 한글이 섞였다")
            self.assertIn("https://en.example.com/subscribe", card, f"{rel}: 영문 리스트 폼이 아니다")
            # 첫 화면: 칸이 본문 뒤쪽이 아니라 앞쪽(제목 바로 아래)에 서야 한다.
            self.assertLess(html.index('<aside class="grm-inl'), len(html) * 0.5, f"{rel}: 칸이 첫 화면이 아니다")
        self.assertGreaterEqual(len(checked), 2, f"시험 빌드에 영문 상세 면이 거의 없다: {checked}")

    # [구독 칸 정비 2026-12-15] 영어 구독 문안은 한 벌 — 줄형 칸·하단 밴드·팝업이 같은 제목·설명.
    #   화면마다 달랐고("…FDA, Europe and Korea", "…6 regulators", "…Korean and English side by side"),
    #   영어 독자에게 '한·영 병기'는 구독할 이유가 아니었다.
    EN_TITLE = "See what inspectors cite under each GMP clause"
    EN_DESC = ("EU GMP, 21 CFR, ICH and MHRA clauses in one place, checked against the official texts every week and shown with real "
               "findings. We email you new findings from the FDA, EU, UK, WHO, Canada, MFDS once a week. Free, and you can unsubscribe in one click.")

    def test_english_copy_is_one_version_everywhere(self):
        seen = {"inline": 0, "band": 0, "cta": 0}
        for rel, html in self._pages():
            if not rel.startswith("en/"):
                continue
            cta = html[html.index('<aside class="grm-cta"'):]
            cta = cta[:cta.index("</aside>")]
            regions = [("cta", cta)]
            if '<aside class="grm-inl' in html:
                card = html[html.index('<aside class="grm-inl'):]
                regions.append(("inline", card[:card.index("</aside>")]))
            if '<section class="subscribe"' in html:
                band = html[html.index('<section class="subscribe"'):]
                regions.append(("band", band[:band.index("</section>")]))
            for name, region in regions:
                seen[name] += 1
                self.assertIn(self.EN_TITLE, region, f"{rel} {name}")
                # 홈 밴드는 설명 문장 대신 사실 칸(기관·업체 이력·조항·용어·무료)을 싣는다 — 제목만 같으면 된다.
                if 'data-sub-zone="home-band"' not in region:
                    self.assertIn(self.EN_DESC, region, f"{rel} {name}")
                for stale in ("side by side", "Korean and English", "Europe and Korea", "regulators, every week"):
                    self.assertNotIn(stale, region, f"{rel} {name}: 옛 문안 {stale!r}")
                self.assertIsNone(re.search(r"\d{2,}\s*(findings|documents|firms|companies)", region), "곧 낡는 숫자")
        for name, n in seen.items():
            self.assertGreater(n, 0, f"영어 {name} 칸이 시험 빌드에 없다: {seen}")

    # [구독 칸 정비 2026-12-15] 한국어 목록 화면도 첫 화면 칸(지금까지 페이지 끝 하단 밴드뿐이었다).
    # [규정·조항 2026-12-22] 옛 조항 원문 색인(clauses/)은 /library/ 로 301 — 목록 화면은 지적사항만 남는다.
    KO_LISTS = ("findings/index.html",)

    def test_korean_list_pages_open_with_an_inline_card(self):
        for rel in self.KO_LISTS:
            html = (self.out / rel).read_text(encoding="utf-8")
            self.assertEqual(html.count('<aside class="grm-inl'), 1, rel)
            self.assertEqual(html.count('data-sub-slot="top"'), 1, rel)
            self.assertNotIn('<section class="subscribe"', html, f"{rel}: 하단 밴드가 남았다(칸 둘)")
            card = html[html.index('<aside class="grm-inl'):]
            card = card[:card.index("</aside>")]
            self.assertIn("‘483 회신 점검 질문지’ PDF", card, rel)
            self.assertIn("매주 FDA·EU·영국·WHO·캐나다·식약처의 새 지적도 메일로 보냅니다.", card, rel)
            self.assertLess(html.index('<aside class="grm-inl'), len(html) * 0.5, f"{rel}: 칸이 앞쪽이 아니다")

    def test_findings_search_shows_results_first_and_box_after_third_document(self):
        """[내용부터 2026-12-28 · 대표 승인 시안] 검색 화면은 검색창 → 결과 순서다. 구독 칸은 결과 셋째 문서 뒤 하나,
        현황·범위 안내는 결과 뒤."""
        for rel in ("findings/index.html", "en/findings/index.html"):
            html = (self.out / rel).read_text(encoding="utf-8")
            main = html[html.index("<main"):html.index("</main>")]
            res = main.index('id="fnd-results"')
            end = main.index('id="fnd-pager-bottom"')
            box = main.index('<aside class="grm-inl')
            self.assertLess(main.index('id="fnd-tools"'), res, rel)
            for later in ('id="fnd-dash"', 'id="fnd-coverage-note"'):
                self.assertGreater(main.index(later), end, f"{rel}: {later} 가 결과보다 앞이다")
            self.assertTrue(res < box < end, f"{rel}: 구독 칸이 결과 목록 안에 있지 않다")
            rows = main[res:end].count('class="fnd-rc-row')
            self.assertGreater(rows, 3, rel)
            self.assertEqual(main[res:box].count('class="fnd-rc-row'), 3, f"{rel}: 칸이 셋째 문서 뒤가 아니다")

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_findings_js_keeps_the_box_when_results_change(self):
        """목록을 갈아도 칸은 떼지 않는다(쓰던 이메일·커서가 남는다). 결과가 셋보다 적거나 없으면 결과 끝에 남는다."""
        import json
        import subprocess
        src = (WEB / "assets" / "findings.js").read_text(encoding="utf-8")
        fns = src[src.index("  function clearResults() {"):src.index("  function showState(which) {")]
        self.assertNotIn('resultsEl.textContent = "";', src.replace(fns, ""), "구독 칸까지 지우는 비우기가 남았다")
        fns += "var nearEl=null;" + src[src.index("  function clearNear() {"):src.index("  function lookNear(token) {")]   # clearResults 가 부른다
        js = """
var removed=[];
var resultsEl={childNodes:['s1','BOX','s2'],removeChild:function(n){if(n==='BOX')removed.push(n);this.childNodes=this.childNodes.filter(function(x){return x!==n})},
 insertBefore:function(n,ref){var a=this.childNodes;a.splice(a.indexOf(ref),0,n)},appendChild:function(n){this.childNodes.push(n)}};
var subBox='BOX';
""" + fns + """
var out=[5,3,2,0].map(function(k){clearResults();var c=[];for(var i=1;i<=k;i++)c.push('d'+i);fillResults(c);return resultsEl.childNodes.join(' ')});
console.log(JSON.stringify([out,removed]));
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [["d1 d2 d3 BOX d4 d5", "d1 d2 d3 BOX", "d1 d2 BOX", "BOX"], []])

    def test_clause_hub_retired_and_library_links_every_clause_doc(self):
        # [규정·조항 2026-12-22 · 대표 승인 A안] 조항 원문 색인(/clauses/)은 내지 않는다(→ /library/ 301).
        # 색인이 하던 일 — 모든 조항 문서 목차로 잇기 + 헤더 '무료 구독'이 닿는 칸 하나 — 은 /library/ 가 한다.
        self.assertFalse((self.out / "clauses" / "index.html").exists())
        self.assertFalse((self.out / "en" / "clauses" / "index.html").exists())
        sources = render.clause_text_page.load_sources()
        for lang, rel in (("ko", "library/index.html"), ("en", "en/library/index.html")):
            with self.subTest(lang=lang):
                html = (self.out / rel).read_text(encoding="utf-8")
                self.assertEqual(html.count('id="subscribe"'), 1)
                self.assertNotIn('href="../clauses/index.html"', html)
                self.assertNotIn('href="../clauses/"', html)
                main = html[html.index("<main"):html.index("</main>")]
                view = render.clause_text_page.build(
                    render.clause_text_page.for_lang(sources, lang))
                for source in view["sources"]:
                    for doc in source["docs"]:
                        self.assertIn(f'href="../{doc["path"]}"', main)

    def test_korean_pages_have_no_english_kicker_or_other_agency_lists(self):
        for rel, html in self._pages():
            if rel.startswith("en/"):
                continue
            self.assertNotIn("Weekly Newsletter", html, rel)
            self.assertNotIn("PIC/S·식약처", html, rel)


class PhoneBarCloseButtonTest(unittest.TestCase):
    def test_close_button_stays_on_screen(self):
        """[2026-12-25] 휴대폰 아래 구독 띠: 영문 390px·국문 360px 에서 닫기(×)가 화면 밖(410~426px)으로 밀려났다.
        × 는 오른쪽 위에 고정하고, 나머지 세 개는 좁으면 줄을 바꾼다."""
        src = (pathlib.Path(__file__).resolve().parents[1] / "web" / "templates" / "base.html").read_text(encoding="utf-8")
        phone = src[src.index(".grm-cta-in{padding:12px 16px"):]
        phone = phone[:phone.index("</style>")]
        self.assertIn(".grm-cta-side{flex:1 1 100%;flex-wrap:wrap", phone)
        self.assertRegex(phone, r"\.grm-cta \.grm-cta-x\{position:absolute;top:\d+px;right:\d+px\}")


if __name__ == "__main__":
    unittest.main()
