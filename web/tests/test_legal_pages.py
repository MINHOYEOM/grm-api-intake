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
EFFECTIVE = {"privacy_ko": "시행일: 2026년 11월 16일", "terms_ko": "시행일: 2026년 11월 3일"}
EFFECTIVE_EN = {"privacy": "November 16, 2026", "terms": "November 3, 2026"}


class LegalPagesPublishedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = pathlib.Path(cls._tmp.name)
        test_render._build_single_shared(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_pages_emitted_indexable_and_final(self):
        for sub in ("privacy", "terms"):
            html = (self.out / sub / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("noindex", html)
            self.assertNotIn("확인 필요", html)
            self.assertNotIn("초안", html)
            self.assertIn("2026년 11월 16일" if sub == "privacy" else "2026년 11월 3일", html)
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


class PrivacyCompanyNoticeTest(unittest.TestCase):
    """[2026-12-30 · 대표 승인] 회사 등록 정보의 계정 저장 예고 — 시행 전에는 맨 위 예고만, 본문은 지금 방침 그대로.

    방침이 '중요한 변경은 30일 전 공지'를 약속한다. 예고가 떠 있는 동안 배포 스위치를 서버 저장(1)으로 켜면
    '그 전까지는 서버에 저장하지 않는다'가 거짓이 된다 — 시행일 전에는 local 만 쓴다."""

    def test_notice_only_until_effective_date(self):
        for stem, notice, off, word, mail in (
                ("privacy_ko", "개정 예고: 2027년 1월 29일부터", "그 전까지는 서버에 저장하지 않고", "회사 등록",
                 ("알림 메일(선택)", "언제든 끌 수 있습니다", "1년이 지나면 지우며", "Brevo의 이전 항목")),
                ("privacy_en", "Notice of change: from January 29, 2027", "Until then we do not store it on our servers", "company registration",
                 ("Alert emails (optional)", "turn them off at any time", "deleted after one year", "transferred to Brevo"))):
            _t, lead, secs = render.render_about_html((render.LEGAL_DIR / f"{stem}.md").read_text(encoding="utf-8"))
            self.assertIn(notice, str(lead), stem)
            self.assertIn(off, str(lead), stem)
            self.assertEqual(str(lead).count("<li>"), 4, stem)
            for said in mail:                                  # 알림 메일의 목적·보관·이전도 예고에 있다
                self.assertIn(said, str(lead), stem)
            for gone in ("처리 상태", "메모", "handling status", "notes"):   # 화면에서 받지 않는 것은 예고하지 않는다
                self.assertNotIn(gone, str(lead), stem)
            for s in secs:
                self.assertNotIn(word, str(s["body"]).lower(), stem)


class TermsChangeNoticeTest(unittest.TestCase):
    """[2026-12-22 · 대표 승인] WHO 지침 국문 번역의 CC BY-NC-SA 4.0 예외 — 시행 전에는 예고만 한다.

    약관이 '시행 7일 전에 사이트에 공지'를 약속한다. 예고 동안은 지금 약관(시행일 2026-11-03)이 유효하고,
    바뀔 문장과 시행일은 페이지 맨 위 리드에만 보인다. '저작권과 출처' 본문에 새 문장이 먼저 들어가면
    이미 효력이 있는 것처럼 읽히므로 막는다. 시행일에 번역 페이지 PR 이 본문 반영·시행일·개정 이력을 함께 바꾼다."""

    def _parts(self, stem):
        md = (render.LEGAL_DIR / f"{stem}.md").read_text(encoding="utf-8")
        _t, lead, secs = render.render_about_html(md)
        return str(lead), secs

    def test_notice_in_lead_and_body_unchanged(self):
        for stem, head, notice, keep in (
                ("terms_ko", "저작권과 출처", "개정 예고: 2027년 1월 4일부터", "그 전까지는 지금의 약관이 적용됩니다"),
                ("terms_en", "Copyright and sources", "Notice of change: from January 4, 2027", "Until then, the current Terms apply")):
            lead, secs = self._parts(stem)
            self.assertIn(notice, lead, stem)
            self.assertIn(keep, lead, stem)
            self.assertIn("CC BY-NC-SA 4.0", lead, stem)
            body = next(s for s in secs if s["title"] == head)
            self.assertNotIn("CC BY-NC-SA", str(body["body"]), stem)   # 시행 전 — 본문은 지금 약관 그대로
        self.assertIn(EFFECTIVE["terms_ko"], (render.LEGAL_DIR / "terms_ko.md").read_text(encoding="utf-8"))
