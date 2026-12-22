"""조항 페이지 "이 조항 지적 뒤 1년 안의 경고서한" 블록 — 실제 렌더(ko·en, 데이터 있음/없음/표본 부족).

뷰·반올림·스냅샷 생성은 `tests/test_clause_outcome.py`. 여기는 render_site 가 블록을 정확히 그 조항 페이지에만
내고, 스냅샷이 없거나 표본이 부족하면 출력이 0 인지 본다.

CI 는 `tests/test_web_clause_outcome_page.py` shim 으로 순회한다. 직접:
  python web/tests/test_clause_outcome_page.py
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
REPO_ROOT = WEB_DIR.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(REPO_ROOT))
import render  # noqa: E402
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import site_tmp  # noqa: E402,F401  (임시 폴더를 프로세스 끝에 지운다)
import clause_outcome_page as co  # noqa: E402

SINGLE_FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "single"
KO_MARK = "이 조항 지적 뒤 1년 안의 경고서한"
EN_MARK = "Warning letters within one year of a citation"


def _e(key, n, k):
    return {"key": key, "n": n, "k": k, "lo": 0.1, "hi": 0.5}


def _snapshot(head_n=124, head_k=49):
    return {"schema_version": co.SCHEMA_VERSION, "source": "S", "as_of": "2026-01-02",
            "window_end": "2025-01-02", "base": {"n": 1000, "k": 96},
            "sections": [_e("21 CFR 211.192", head_n, head_k)],
            "codes": [_e("21 CFR 211.192(a)", 50, 20), _e("21 CFR 211.192(b)", 31, 3)]}


def _render(snap, owner):
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_co_"))
    owner.addClassCleanup(shutil.rmtree, tmp, ignore_errors=True)
    saved = co.DATA_FILE
    try:
        if snap is not None:
            p = tmp / "clause_outcome.json"
            p.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
            co.DATA_FILE = p
        else:
            co.DATA_FILE = tmp / "absent.json"
        out = tmp / "site"
        render.render_site(SINGLE_FIXTURES, out, render_doc_pages=True)
    finally:
        co.DATA_FILE = saved
    return tmp, out


def _clause_html(out, lang):
    root = out / "en" if lang == "en" else out
    p = root / "findings" / "clause" / "211-192" / "index.html"
    return p.read_text(encoding="utf-8") if p.is_file() else None


def _text_html(out, lang):
    """21 CFR 211.192 원문 페이지(/clauses/cfr21/211/211-192/)."""
    root = out / "en" if lang == "en" else out
    p = root / "clauses" / "cfr21" / "211" / "211-192" / "index.html"
    return p.read_text(encoding="utf-8") if p.is_file() else None


def _block(html, mark):
    i = html.find(mark)
    return None if i < 0 else html[i:html.find("</section>", i)]


class RenderedWithDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not render.load_findings_docs():
            raise unittest.SkipTest("findings_docs.json 미존재")
        cls.tmp, cls.out = _render(_snapshot(), cls)
        if _clause_html(cls.out, "ko") is None:
            raise unittest.SkipTest("211-192 조항 페이지 없음")

    def test_ko_sentence_and_table(self):
        blk = _block(_clause_html(self.out, "ko"), KO_MARK)
        self.assertIsNotNone(blk)
        self.assertIn("FDA 실사 124건 중 49건(39.5%)", blk)
        self.assertIn("전체 평균 9.6%", blk)
        self.assertIn("21 CFR 211.192(a)", blk)
        self.assertIn("40.0%", blk)
        self.assertIn("21 CFR 211.192(b)", blk)          # 표본 31(>=30)
        self.assertIn("9.7%", blk)                       # 3/31 = 9.677 → 9.7
        self.assertLess(blk.index("211.192(a)"), blk.index("211.192(b)"))   # 비율 내림

    def test_en_same_content_no_korean(self):
        blk = _block(_clause_html(self.out, "en"), EN_MARK)
        self.assertIsNotNone(blk)
        self.assertIn("Of 124 FDA inspections that cited this section, 49 (39.5%)", blk)
        self.assertIn("Average across all inspections: 9.6%", blk)
        self.assertIsNone(re.search(r"[가-힣]", re.sub(r"<[^>]+>", "", blk)))

    def test_no_causal_wording(self):
        blk = _block(_clause_html(self.out, "ko"), KO_MARK)
        for bad in ("때문", "초래", "원인이 되"):
            self.assertNotIn(bad, blk.replace("원인을 뜻하지 않습니다", ""))

    def test_only_that_clause_page(self):
        pages = [p for p in (self.out / "findings" / "clause").glob("*/index.html")
                 if KO_MARK in p.read_text(encoding="utf-8")]
        self.assertEqual([p.parent.name for p in pages], ["211-192"])


    # ── 21 CFR 원문 페이지(/clauses/cfr21/...) — 같은 블록·같은 스냅샷 ────────────────
    def test_text_page_ko_shows_same_block_polite_ending(self):
        html = _text_html(self.out, "ko")
        self.assertIsNotNone(html, "원문 페이지 211-192 없음")
        blk = _block(html, KO_MARK)
        self.assertIsNotNone(blk)
        self.assertIn("FDA 실사 124건 중 49건(39.5%)", blk)
        self.assertIn("21 CFR 211.192(a)", blk)
        self.assertIn("경고서한이 있으면 셉니다.", blk)         # 어미 통일(존댓말)
        self.assertNotIn("있으면 센다", blk)
        self.assertIn('<h2 class="ct-sec-h">' + KO_MARK, html)    # 원문 페이지 제목 스타일
        self.assertEqual(html.count(KO_MARK), 1)

    def test_text_page_en_same_content_no_korean(self):
        html = _text_html(self.out, "en")
        self.assertIsNotNone(html)
        blk = _block(html, EN_MARK)
        self.assertIsNotNone(blk)
        self.assertIn("Of 124 FDA inspections that cited this section, 49 (39.5%)", blk)
        self.assertIsNone(re.search(r"[가-힣]", re.sub(r"<[^>]+>", "", blk)))

    def test_text_page_block_sits_below_the_source_text(self):
        html = _text_html(self.out, "ko")
        self.assertLess(html.index('<h2 class="ct-sec-h">조항 원문'), html.index(KO_MARK))
        self.assertLess(html.index(KO_MARK), html.index("공식 원문 보기"))

    def test_text_page_only_for_cfr21_clauses_with_data(self):
        for lang in ("ko", "en"):
            root = (self.out / "en" if lang == "en" else self.out) / "clauses"
            mark = EN_MARK if lang == "en" else KO_MARK
            hit = sorted(p.relative_to(root).as_posix() for p in root.rglob("index.html")
                         if mark in p.read_text(encoding="utf-8"))
            self.assertEqual(hit, ["cfr21/211/211-192/index.html"], lang)

    def test_findings_clause_page_uses_polite_ending_too(self):
        blk = _block(_clause_html(self.out, "ko"), KO_MARK)
        self.assertIn("경고서한이 있으면 셉니다.", blk)
        self.assertIn('<h2 class="fx-sec-h">' + KO_MARK, _clause_html(self.out, "ko"))


class RenderedAbsentOrThinTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not render.load_findings_docs():
            raise unittest.SkipTest("findings_docs.json 미존재")
        cls.tmp_a, cls.out_a = _render(None, cls)
        cls.tmp_t, cls.out_t = _render(_snapshot(head_n=29, head_k=20), cls)

    def test_absent_snapshot_emits_nothing(self):
        for lang, mark in (("ko", KO_MARK), ("en", EN_MARK)):
            html = _clause_html(self.out_a, lang)
            if html is not None:
                self.assertNotIn(mark, html)

    def test_text_pages_emit_nothing_without_data(self):
        for lang, mark in (("ko", KO_MARK), ("en", EN_MARK)):
            html = _text_html(self.out_a, lang)
            if html is not None:
                self.assertNotIn(mark, html)
                self.assertNotIn("cc-sec", html)

    def test_text_page_thin_head_is_not_shown(self):
        html = _text_html(self.out_t, "ko")
        if html is not None:
            blk = _block(html, KO_MARK)
            self.assertTrue(blk is None or "FDA 실사 29건" not in blk)

    def test_thin_sample_head_is_not_shown(self):
        html = _clause_html(self.out_t, "ko")
        if html is not None:
            blk = _block(html, KO_MARK)
            # 머리 문장은 없고(표본 29), 하위 조항 표만 남을 수 있다.
            self.assertTrue(blk is None or "FDA 실사 29건" not in blk)

    def test_absent_equals_thin_head_free_pages_elsewhere(self):
        # 스냅샷이 없을 때와 있을 때 블록 밖의 다른 조항 페이지는 바이트가 같다.
        a = sorted((self.out_a / "findings" / "clause").glob("*/index.html"))
        t = self.out_t / "findings" / "clause"
        for p in a:
            if p.parent.name == "211-192":
                continue
            self.assertEqual(p.read_bytes(), (t / p.parent.name / "index.html").read_bytes(), p.parent.name)

    def test_absent_equals_thin_on_other_text_pages(self):
        a = self.out_a / "clauses" / "cfr21"
        t = self.out_t / "clauses" / "cfr21"
        for p in sorted(a.rglob("index.html")):
            if p.parent.name == "211-192":
                continue
            self.assertEqual(p.read_bytes(), (t / p.relative_to(a)).read_bytes(), p.parent.name)


if __name__ == "__main__":
    unittest.main()
