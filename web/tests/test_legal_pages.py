#!/usr/bin/env python3
"""개인정보처리방침·이용약관 공개 페이지 가드 (2026-11-03 시행).

CI 는 `tests/test_web_legal_pages.py` shim 으로 순회. 직접: python web/tests/test_legal_pages.py
"""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(WEB_DIR / "tests"))
import render        # noqa: E402
import test_render   # noqa: E402

STEMS = ("privacy_ko", "terms_ko")
# 이용약관 2027-01-04 개정(WHO 지침 국문 번역의 CC BY-NC-SA 4.0 예외 한 문장 · 대표 승인 12-22) — 시행일이 바뀌어 기대값도 바꾼다.
EFFECTIVE = {"privacy_ko": "시행일: 2026년 11월 16일", "terms_ko": "시행일: 2027년 1월 4일"}
EFFECTIVE_EN = {"privacy": "November 16, 2026", "terms": "January 4, 2027"}


class LegalPagesPublishedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = pathlib.Path(cls._tmp.name)
        test_render._build_single(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_pages_emitted_indexable_and_final(self):
        for sub in ("privacy", "terms"):
            html = (self.out / sub / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("noindex", html)
            self.assertNotIn("확인 필요", html)
            self.assertNotIn("초안", html)
            self.assertIn(EFFECTIVE[f"{sub}_ko"].split(": ", 1)[1], html)   # 시행일은 EFFECTIVE 한 곳에서(약관 2027-01-04 개정 때 하드코딩이 낡았다)
            self.assertIn("data-legal-doc", html)
            self.assertIn(".legal-doc", html)
        self.assertFalse((self.out / "privacy-draft").exists())

    def test_sitemap_and_footer_link(self):
        sm = (self.out / "sitemap.xml").read_text(encoding="utf-8")
        self.assertIn("/privacy/</loc>", sm)
        self.assertIn("/terms/</loc>", sm)
        index = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="privacy/index.html"', index)
        self.assertIn('href="terms/index.html"', index)
        en_index = (self.out / "en" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="privacy/index.html"', en_index)
        self.assertIn("/en/privacy/</loc>", sm)
        self.assertIn("/en/terms/</loc>", sm)

    def test_english_pages_emitted(self):
        for sub in ("privacy", "terms"):
            html = (self.out / "en" / sub / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("noindex", html)
            self.assertIn(EFFECTIVE_EN[sub], html)


class LegalContentTest(unittest.TestCase):
    def test_final_text_has_no_open_items(self):
        for stem in STEMS:
            md = (render.LEGAL_DIR / f"{stem}.md").read_text(encoding="utf-8")
            title, _lead, secs = render.render_about_html(md)
            self.assertNotIn("초안", title)
            self.assertNotIn("확인 필요", md)
            self.assertIn(EFFECTIVE[stem], md)
            self.assertGreaterEqual(len(secs), 4)

    def test_under_14_sentence(self):
        md = (render.LEGAL_DIR / "privacy_ko.md").read_text(encoding="utf-8")
        self.assertIn("만 14세 미만은 회원으로 가입할 수 없습니다", md)

    def test_contact_is_the_real_address(self):
        real = json.loads((WEB_DIR / "data" / "contact.json").read_text(encoding="utf-8"))["email"]
        for stem in STEMS:
            md = (render.LEGAL_DIR / f"{stem}.md").read_text(encoding="utf-8")
            self.assertIn(real, md)

    def test_signup_links_resolve_to_emitted_paths(self):
        js = (WEB_DIR / "assets" / "reactions.js").read_text(encoding="utf-8")
        for _stem, _stem_en, path in render.LEGAL_PAGES:
            self.assertIn(f'legalHref("{path}")', js)

    def test_modal_contract(self):
        js = (WEB_DIR / "assets" / "reactions.js").read_text(encoding="utf-8")
        for token in ("data-legal>", "function openLegal", 'querySelector("[data-legal-doc]")',
                      'role="dialog" aria-modal="true"', "e.metaKey || e.ctrlKey", "window.open(url"):
            self.assertIn(token, js, token)
        # 본문 마크업은 legal.html 한 곳 — 모달이 가져가는 표지가 페이지에 있다.
        self.assertIn("data-legal-doc", (WEB_DIR / "templates" / "legal.html").read_text(encoding="utf-8"))
        # ESC 가 아래 가입 팝업까지 닫지 않게 전파를 막는다.
        self.assertIn("e.stopPropagation(); closeLegal()", js)

    def test_english_translation_mirrors_korean_structure(self):
        for stem, stem_en, _path in render.LEGAL_PAGES:
            _t, _l, ko = render.render_about_html((render.LEGAL_DIR / f"{stem}.md").read_text(encoding="utf-8"))
            _t, _l, en = render.render_about_html((render.LEGAL_DIR / f"{stem_en}.md").read_text(encoding="utf-8"))
            self.assertEqual(len(ko), len(en), stem)
            md_en = (render.LEGAL_DIR / f"{stem_en}.md").read_text(encoding="utf-8")
            self.assertIn("Korean version prevails", md_en)
            self.assertIn(EFFECTIVE_EN[stem_en.split("_")[0]], md_en)
            real = json.loads((WEB_DIR / "data" / "contact.json").read_text(encoding="utf-8"))["email"]
            self.assertIn(real, md_en)

    def test_newsletter_signup_path_items_disclosed(self):
        """구독 폼이 가입 페이지 경로·언어를 Brevo 연락처에 기록한다(GRM_SIGNUP_PATH_FIELDS) —
        처리방침이 수집 항목과 국외 이전 항목 양쪽에 같은 말을 해야 한다. 시행일·개정 이력도 함께 고정."""
        ko = (render.LEGAL_DIR / "privacy_ko.md").read_text(encoding="utf-8")
        en = (render.LEGAL_DIR / "privacy_en.md").read_text(encoding="utf-8")
        self.assertIn("이메일, 구독한 페이지 경로와 언어, 동의 시각, 동의 문안 버전", ko)
        self.assertIn("이전 항목: 이메일, 구독한 페이지 경로·언어, 구독 동의 시각", ko)
        self.assertIn("2026년 11월 16일: 구독 시 가입 페이지 경로·언어 수집 항목 추가", ko)
        self.assertIn("the page path and language you subscribed from, time of consent", en)
        self.assertIn("the page path and language you subscribed from, time of subscription consent", en)
        self.assertIn("November 16, 2026: Added", en)

    def test_english_privacy_has_under_14_clause(self):
        md = (render.LEGAL_DIR / "privacy_en.md").read_text(encoding="utf-8")
        self.assertIn("Children under 14 cannot sign up", md)


if __name__ == "__main__":
    unittest.main()


class TermsWhoTranslationClauseTest(unittest.TestCase):
    """[2027-01-04 시행] WHO 지침 국문 번역의 CC BY-NC-SA 4.0 예외 — 예고(#2385)를 거쳐 본문에 반영됐다.

    시행 뒤에는 예고 줄이 없어야 하고, 예외 문장은 '저작권과 출처'에만, 번역문에만 적용된다고 밝혀야 한다."""

    def test_applied_in_copyright_section_only_for_the_translation(self):
        for stem, head, hist, notice, scope in (
                ("terms_ko", "저작권과 출처", "서비스의 변경과 중단", "개정 예고", "이 조건은 해당 번역문에만 적용되고, 서비스의 다른 요약·구성에는 적용되지 않습니다."),
                ("terms_en", "Copyright and sources", "Changes to and suspension of the service", "Notice of change",
                 "This applies only to those translations, not to the service's other summaries and compilations.")):
            md = (render.LEGAL_DIR / f"{stem}.md").read_text(encoding="utf-8")
            _t, lead, secs = render.render_about_html(md)
            self.assertNotIn(notice, md, stem)
            body = next(s for s in secs if s["title"] == head)
            self.assertIn("CC BY-NC-SA 4.0", str(body["body"]), stem)
            self.assertIn(scope, md, stem)
            # 예외 문장은 '저작권과 출처'에만 — 개정 이력 줄(변경과 중단 절)이 그 사실을 적는 것 말고는 다른 절에 없다.
            self.assertEqual({s["title"] for s in secs if "CC BY-NC-SA" in str(s["body"])}, {head, hist}, stem)
        self.assertIn("2027년 1월 4일: '저작권과 출처'에 WHO 지침 국문 번역의 이용 조건", (render.LEGAL_DIR / "terms_ko.md").read_text(encoding="utf-8"))
