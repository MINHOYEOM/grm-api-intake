"""경고서한 본문 시작점·각주·위반항목 형식 수리 — fda.gov 실제 원문 표본 (2026-12-23).

12-22 에 다시 받아 읽은 원문 110건의 대조 결과를 고정한다. 표본(`tests/fixtures/wl_body_start_1223/`)은 전부 실서한이다.
공개 저장소라 사람 이름·개인 연락처·수신 주소만 가짜로 바꿨다(기관 공식 서명자는 그대로, 글의 구조는 원문 그대로).
  pages.json   — 원문 페이지의 본문 구역 HTML(스크립트·스타일만 제거)과 그때 DB 에 저장돼 있던 본문(`stored_body`)
  formats.json — 저장 본문과 새로 뽑힌 위반항목
고정하는 것: ① 저장본이 잃은 첫 문장이 원문에 있고, 다시 받으면 돌아온다('다시 받아도 같다'는 전제의 반증)
② `<fn text>` 각주가 사라지지 않는다 ③ 뽑힌 문장은 본문에 글자 그대로 있다 ④ 번호가 띄엄띄엄이거나 근거가 없으면 뽑지 않는다.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import backfill_wl_body_recovery as rec  # noqa: E402
import collect_intake as ci  # noqa: E402
from grm_common import body_shrunk  # noqa: E402

_FIX = os.path.join(_ROOT, "tests", "fixtures", "wl_body_start_1223")


def _load(name: str, key: str) -> list[dict]:
    with open(os.path.join(_FIX, name), encoding="utf-8") as f:
        return json.load(f)[key]


PAGES = {p["document_id"]: p for p in _load("pages.json", "pages")}
SAMPLES = {s["document_id"]: s for s in _load("formats.json", "samples")}


def _norm(s: str) -> str:
    return " ".join(str(s).split())


def _until_footer(s: str) -> str:
    return s.split("Content current as of")[0].strip()


class FootnoteNumberHeadTest(unittest.TestCase):
    """'1 As described below, …' 로 저장된 서한 — 서한 자체가 그렇게 시작하는 것이 아니다."""

    DOCS = ("07039ed4df0f", "0a5c23fb305d", "89b012e7846f")

    def test_stored_head_is_the_footnote_number_after_a_lost_first_sentence(self):
        for d in self.DOCS:
            with self.subTest(doc=d):
                p = PAGES[d]
                self.assertRegex(p["stored_body"], r"^1 As described below")
                full = ci._extract_wl_body_full(p["html"])
                self.assertTrue(full.startswith("This letter is to advise you that the United States Food"), full[:80])
                first, rest = full.split(" 1 As described below", 1)
                self.assertIn("semaglutide", first + rest)
                self.assertNotIn(first, p["stored_body"])       # 저장본에는 첫 문장이 없다
                self.assertTrue(rest)

    def test_refetch_changes_the_body_so_the_row_is_a_candidate(self):
        for d in self.DOCS:
            with self.subTest(doc=d):
                p = PAGES[d]
                self.assertTrue(rec.starts_after_cut_head(p["stored_body"]))
                self.assertTrue(rec.is_body_start_candidate({"wl_body_full": p["stored_body"]}))
                full = ci._extract_wl_body_full(p["html"])
                self.assertNotEqual(_norm(_until_footer(full)), _norm(_until_footer(p["stored_body"])))
                self.assertFalse(rec.starts_after_cut_head(full))   # 고친 뒤에는 다시 후보가 되지 않는다
                self.assertTrue(rec.old_body_inside_new(p["stored_body"], full))
                self.assertFalse(body_shrunk(_until_footer(p["stored_body"]), _until_footer(full)))


class FnAttributeFootnoteTest(unittest.TestCase):
    def test_attribute_footnotes_survive(self):
        for d in ("0a5c23fb305d", "89b012e7846f"):
            with self.subTest(doc=d):
                raw = PAGES[d]["html"]
                self.assertIn("<fn ", raw)
                text = ci._wl_html_to_text(raw)
                self.assertNotIn("<fn", text)
                for sentence in ("are drugs within the meaning of section 201(g) of the FDCA",
                                 "Overstatements of efficacy or minimization of risk are of particular concern"):
                    self.assertEqual(text.count(sentence), 1, sentence)
                self.assertLess(text.index("Overstatements of efficacy"), text.index("Content current as of"))

    def test_blank_number_continues_from_the_previous_one(self):
        raw = PAGES["89b012e7846f"]["html"]
        self.assertIn('<fn value=""', raw)
        text = ci._wl_html_to_text(raw)
        self.assertIn("misbranding violations. 2 ", text)
        self.assertRegex(text, r"\b2 Overstatements of efficacy")

    def test_markup_and_quotes_inside_the_attribute(self):
        out = ci._wl_html_to_text(
            '<p>Text.<fn value="3" text="See &lt;em&gt;Guide&lt;/em&gt; a > b, it\'s here.">&nbsp;</fn> Next.</p>')
        self.assertEqual(out, "Text. 3 Next. 3 See Guide a > b, it's here.")

    def test_page_without_fn_is_untouched(self):
        for d in ("07039ed4df0f", "d148a3924f5b"):
            html = PAGES[d]["html"]
            self.assertEqual(ci._wl_expand_footnotes(html), (html, ""))


class LetterStartTest(unittest.TestCase):
    def test_stored_body_is_kept_and_extended(self):
        heads = {
            "7509c98046ac": "This letter is to advise you that on May 7th, 2025",
            "d148a3924f5b": "The U.S. Food and Drug Administration (FDA) inspected your manufacturing facility, Madhu I",
            "b998ec4acef0": "This letter is to advise you that the United States Food and Drug Administration",
            "a2641f9f1ae0": "This is to advise you that the United States (U.S.) Food and Drug Administration",
        }
        for d, head in heads.items():
            with self.subTest(doc=d):
                p = PAGES[d]
                full = ci._extract_wl_body_full(p["html"])
                self.assertTrue(full.startswith(head), full[:100])
                self.assertIn(_norm(p["stored_body"])[:200], _norm(full))
                self.assertGreater(len(full), len(p["stored_body"]))

    def test_first_paragraph_finding_is_extracted_after_the_repair(self):
        for d, cite in (("d148a3924f5b", "501(a)(2)(A)"), ("b998ec4acef0", "505(a)"), ("a2641f9f1ae0", "503(b)")):
            with self.subTest(doc=d):
                p = PAGES[d]
                self.assertEqual(ci.extract_wl_violations_detail(p["stored_body"])[0], [])
                rows, fmt = ci.extract_wl_violations_detail(ci._extract_wl_body_full(p["html"]))
                self.assertEqual(fmt, "F4")
                self.assertIn(cite, rows[0]["citation"])


class NewFormatTest(unittest.TestCase):
    def test_real_letters(self):
        self.assertEqual({s["expect_format"] for s in SAMPLES.values()},
                         {"F8a", "F8b", "F8c", "F8d", "F8e", "opdp_promotional"})
        for d, s in SAMPLES.items():
            with self.subTest(doc=d):
                rows, fmt = ci.extract_wl_violations_detail(s["wl_body_full"])
                self.assertEqual(fmt, s["expect_format"])
                self.assertEqual([[r["number"], r["statement"], r["citation"]] for r in rows], s["expect"])
                body = _norm(s["wl_body_full"])
                for r in rows:
                    self.assertIn(_norm(r["statement"]), body)

    def test_new_formats_never_run_when_an_earlier_format_matched(self):
        for name in ("wl_violations_1123", "wl_violations_1124"):
            with open(os.path.join(_ROOT, "tests", "fixtures", name, "samples.json"), encoding="utf-8") as f:
                for s in json.load(f)["samples"]:
                    if s.get("expect_format") in ci.WL_VIOLATION_FORMATS and s.get("wl_body_full"):
                        self.assertFalse(ci.extract_wl_violations_detail(s["wl_body_full"])[1].startswith("F8"))

    def test_not_a_finding(self):
        for body in (
            "We discuss section headings. 1. Lack of adequate training records Your firm should reply.",     # 소제목 하나
            "Topics: 1. Lack of adequate training Your firm replied. 3. Lack of adequate review Your firm replied.",
            "Failure to respond to this letter may result in legal action without further notice.",
            "Failure to promptly address these matters may result in seizure [21 CFR 312.70] and injunction.",
            "The video describes how your products are used by patients.",
        ):
            with self.subTest(body=body):
                self.assertEqual(ci.extract_wl_violations_detail(body)[0], [])


if __name__ == "__main__":
    unittest.main()
