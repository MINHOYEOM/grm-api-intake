"""공유 버튼 가드 (2026-12-11 · 대표 확정).

조항 원문(/clauses/…/<조항>/, /en/…)과 지적사항 문서(/findings/doc/…, /en/…) 면마다 '공유하기' 버튼이
정확히 두 개(제목 아래·아래 링크 줄)이고, 복사될 3줄이 면과 어긋나지 않는지 켠 빌드로 지어 모든 면을 센다.

1. 면마다 버튼 둘(share-top · share-bottom), data 3줄이 비어 있지 않고 두 버튼이 같다.
2. 3줄째 = 이 면의 canonical 그대로(추적 인자 없음), 1줄째 = 화면 머리말, 요약의 건수 = 화면의 카드 수.
3. 영문 면에는 한글이 없다(버튼·메시지·3줄 전부). 한·영 문구는 대표 확정 문안 그대로다.
4. 클릭 계측: base.html 의 rum_ui 가 data-share-id 만으로 'share' 를 센다 + migration 185 는 어휘만 넓힌다.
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
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))
sys.path.insert(0, str(REPO))
import render  # noqa: E402
import shared_site_build  # noqa: E402

BTN = re.compile(r"<button[^>]*\bdata-share\b[^>]*>.*?</button>", re.S)


def _attr(tag: str, name: str) -> str:
    m = re.search(r'\b%s="([^"]*)"' % re.escape(name), tag)
    return htmllib.unescape(m.group(1)) if m else ""


def _canonical(page: str) -> str:
    return htmllib.unescape(re.search(r'<link rel="canonical" href="([^"]*)"', page).group(1))


def _pages(out: pathlib.Path):
    for p in sorted(out.rglob("index.html")):
        rel = p.relative_to(out).as_posix()
        parts = rel.split("/")
        if parts[0] == "en":
            parts = parts[1:]
        if parts[:2] == ["findings", "doc"] and len(parts) == 4:
            yield "doc", rel, p.read_text(encoding="utf-8")
        elif parts[0] == "clauses" and len(parts) == 5:
            yield "clause", rel, p.read_text(encoding="utf-8")


def check_page(case: unittest.TestCase, kind: str, rel: str, page: str) -> None:
    en = rel.startswith("en/")
    btns = BTN.findall(page)
    case.assertEqual(len(btns), 2, f"{rel}: 공유 버튼이 둘이 아니다")
    case.assertEqual(sorted(_attr(b, "data-share-id") for b in btns), ["share-bottom", "share-top"], rel)
    texts = []
    for b in btns:
        title, summary, url = (_attr(b, "data-share-" + k) for k in ("title", "summary", "url"))
        for v in (title, summary, url):
            case.assertTrue(v.strip(), f"{rel}: 복사 문안에 빈 줄이 있다")
        case.assertEqual(url, _canonical(page), f"{rel}: 3줄째가 canonical 이 아니다")
        case.assertNotIn("?", url, f"{rel}: 주소에 추적 인자가 붙었다")
        texts.append((title, summary, url))
        case.assertEqual(_attr(b, "data-share-done"),
                         "Copied — share it with your colleagues" if en else "복사됐어요 — 동료와 나눠 보세요", rel)
        case.assertIn(">Share</button>" if en else ">공유하기</button>", b, rel)
        if en:
            case.assertIsNone(re.search(r"[가-힣]", b), f"{rel}: 영문 버튼에 한글이 섞였다")
    case.assertEqual(texts[0], texts[1], f"{rel}: 두 버튼의 복사 문안이 다르다")
    title, summary, _url = texts[0]
    if kind == "clause":
        h1 = htmllib.unescape(re.search(r'<h1 class="ct-h1">(.*?)</h1>', page, re.S).group(1)).strip()
        sub = re.search(r'<p class="ct-sub"[^>]*>(.*?)</p>', page, re.S)
        # 제목 줄 = 화면 머리(조항명 + 조항 제목). ko 면의 번역 제목 칸(ct-sub 가 둘일 수 있음)은 첫 것 = 원천 제목이 아니므로 h1 만 고정.
        case.assertTrue(title.startswith(h1), f"{rel}: 1줄째가 화면 조항명이 아니다: {title!r}")
        if sub and not page.count('class="ct-sub"') > 1:
            case.assertEqual(title, f"{h1} — {htmllib.unescape(sub.group(1)).strip()}", rel)
        topic = re.search(r'<div class="ct-cites ct-topic">(.*?)</div>\s*</section>', page, re.S)
        n_topic = topic.group(1).count('<article class="ct-cite">') if topic else 0
        total = page.count('<article class="ct-cite">')
        n_cite = total - n_topic
        # [2026-12-25] 사람이 고른 사례(picked)는 요약 표지가 '같은 요구를 다룬 지적'이다 — 화면 블록(ct-topic)은 같아서
        # 화면 쪽 셈은 그대로 두고, 요약에서 읽는 표지만 둘 다 안다(어느 쪽이든 화면 건수와 대조한다).
        want_topic = re.findall(r"(?:이 주제의 실제 지적 (\d+)건|(\d+) public inspection findings? on this topic"
                                r"|같은 요구를 다룬 지적 (\d+)건|(\d+) findings? on this requirement)", summary)
        want_cite = re.findall(r"(?:이 조항을 인용한 지적 (\d+)건|(\d+) findings? citing this section)", summary)
        got_topic = int(next(x for x in want_topic[0] if x)) if want_topic else 0
        got_cite = int(next(x for x in want_cite[0] if x)) if want_cite else 0
        case.assertEqual(got_topic, n_topic, f"{rel}: 요약의 주제 지적 건수가 화면과 다르다: {summary!r}")
        case.assertEqual(got_cite, n_cite, f"{rel}: 요약의 인용 지적 건수가 화면과 다르다: {summary!r}")
        case.assertTrue(summary.startswith("Section text" if en else "조항 원문"), rel)
    else:
        h1 = htmllib.unescape(re.search(r'<h1 class="fd-h1">(.*?)</h1>', page, re.S).group(1)).replace("&mdash;", "—").strip()
        case.assertTrue(title.startswith(h1), f"{rel}: 1줄째가 화면 머리말이 아니다: {title!r} / {h1!r}")
        n_items = page.count('class="fd-item"')
        m = re.search(r"(\d+)", summary)
        case.assertIsNotNone(m, rel)
        case.assertEqual(int(m.group(1)), n_items, f"{rel}: 요약의 지적 건수가 화면의 지적 수와 다르다: {summary!r}")
        # [회신 평가 2026-12-27] FDA 의 회신 평가를 끝에 모은 문서는 건수가 '지적 n건 · 회신 평가 m건' 이다.
        # 평가 칸이 있는 문서에서만 그렇게 적고, m 은 화면의 평가 줄 수이며, 복사 문안도 같은 말이다.
        ev = re.search(r'<section class="fd-ev" id="reply-eval">(.*?)</section>', page, re.S)
        chip = re.search(r'<span class="fd-chip">((?:\d+ findings?|지적 \d+건)'
                         + (r" · (?:(\d+) response assessments?|회신 평가 (\d+)건)" if ev else "") + r")</span>", page)
        case.assertIsNotNone(chip, rel)
        if ev:
            case.assertEqual(int(chip.group(2) or chip.group(3)), ev.group(1).count("<li "), f"{rel}: 회신 평가 건수")
            case.assertTrue(summary.startswith(chip.group(1) + " · "), f"{rel}: 복사 문안의 건수 {summary!r}")
        case.assertEqual(int(re.search(r"\d+", chip.group(1)).group()), n_items, rel)
        case.assertTrue("link to the original" in summary if en else "원문 링크" in summary, rel)
    if en:
        case.assertIsNone(re.search(r"[가-힣]", "\n".join(texts[0])), f"{rel}: 영문 복사 문안에 한글이 섞였다")


class ShareButtonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_share_"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.out = cls.tmp / "site"
        shared_site_build.build_single_shared(cls.out, doc_pages=True)

    def test_every_page_has_two_correct_share_buttons(self):
        seen = {("doc", "ko"): 0, ("doc", "en"): 0, ("clause", "ko"): 0, ("clause", "en"): 0}
        for kind, rel, page in _pages(self.out):
            seen[(kind, "en" if rel.startswith("en/") else "ko")] += 1
            check_page(self, kind, rel, page)
        for key, n in seen.items():
            self.assertGreater(n, 0, f"시험 빌드에 {key} 면이 없다 — 가드가 비어 돈다: {seen}")

    def test_assets_once_and_no_external_script(self):
        for _kind, rel, page in _pages(self.out):
            self.assertEqual(page.count("querySelectorAll('[data-share]')"), 1, rel)
            self.assertIn("document.execCommand('copy')", page, rel)
            break
        else:
            self.fail("면이 없다")


class ShareAssetsSourceTest(unittest.TestCase):
    def test_always_copy_never_native_share(self):
        """모바일 시트(navigator.share)는 쓰지 않는다 — 대표 확정: 항상 클립보드 복사. 공유 버튼 소스에는 외부 스크립트도 없다."""
        for name in ("share_btn.html", "share_assets.html"):
            src = (WEB / "partials" / name).read_text(encoding="utf-8")
            self.assertNotIn("navigator.share", src, name)
            self.assertNotIn("src=", src, name)
            self.assertNotIn("utm_", src, name)


class ShareMeasurementTest(unittest.TestCase):
    def test_base_counts_share_clicks_with_fixed_ids(self):
        base = (WEB / "templates" / "base.html").read_text(encoding="utf-8")
        self.assertIn("button[data-share]", base)
        self.assertIn("sid==='share-top'||sid==='share-bottom'", base)
        self.assertIn("ui('share',sh,sid)", base)

    def test_button_classes_avoid_generic_click_kinds(self):
        """일반 클릭 계측(chip·pill·tab·toggle 이름 규칙)이 같은 클릭을 한 번 더 세지 않게."""
        tpl = (WEB / "partials" / "share_btn.html").read_text(encoding="utf-8")
        cls = re.search(r'<button[^>]*class="([^"]*)"', tpl).group(1)
        self.assertNotRegex(cls.lower(), r"chip|pill|toggle|(^|[\s-])tabs?([\s-]|$)")
        self.assertNotIn("aria-pressed", tpl)
        self.assertNotIn("aria-expanded", tpl)

    def test_migration_185_only_widens_vocabulary(self):
        raw = (WEB / "migrations" / "185_rum_ui_share_kind.sql").read_bytes()
        self.assertNotIn(b"\r\n", raw)
        code = "\n".join(l for l in raw.decode("utf-8").splitlines() if not l.strip().startswith("--"))
        kinds = "('expand', 'tab', 'chip', 'toggle', 'filter', 'view', 'submit', 'share')"
        self.assertIn("ui_kind in " + kinds, code)
        self.assertIn("if k not in " + kinds + " then", code)
        self.assertIn("cap constant integer := 800;", code)
        self.assertIn("grant execute on function public.rum_ui_bump(text, text, text, text, text) to anon, authenticated;", code)
        self.assertNotRegex(code.lower(), r"drop (table|function|view)")


if __name__ == "__main__":
    unittest.main()
