"""[조항 읽기 블록 2026-12-16] 조항별 지적사례 페이지(`/findings/clause/<slug>/`)의 '조항 내용' 가드.

막는 것:
- 국문 페이지에 원문이 있는 21 CFR 조항이 번역 없이 나가는 것(번역이 빠지면 빌드 전에 빨갛다).
- 본문 손실(태그를 벗기면 원문 글자 그대로여야 한다 — 저장·화면 어디서도 자르지 않는다).
- 영문 트리에 번역 블록이 실리는 것(영문은 원문 + 용어 툴팁만).
- 식약처 별표 원문의 항목 쪼개기(가.·1)·(1)) 와 무손실.
- 항목 번호(A·B·E)·다른 조항 링크(C)·항목 인용 수의 계약.
뮤테이션 확인: `ClauseReadingMutationTest` 가 기능을 하나씩 꺼 보고 위 가드가 실제로 빨개지는지 잰다.
"""
import html as _html
import json
import pathlib
import re
import sys
import unittest
from unittest import mock

WEB = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

import clause_reading  # noqa: E402
import clause_text_page  # noqa: E402
import render  # noqa: E402

_TAG = re.compile(r"<[^>]+>")


def _plain(markup) -> str:
    return _html.unescape(_TAG.sub("", str(markup)))


def _cells(reading):
    for it in reading["items"]:
        for c in [it["head"]] + it["subs"]:
            yield c


# 해밀턴 팀의 식약처 별표 정본 모양(HWP 문단 한 줄 = 한 줄, 들여쓰기 없음, 장 인용은 '7.1 시험관리' 줄).
MFDS_FIXTURE = (
    "7. 품질관리\n"
    "가. 시험관리\n"
    "1) 시험은 승인된 시험방법에 따라 실시하여야 한다.\n"
    "2) 시험 결과는 기록하고 품질관리 책임자가 검토하여야 한다.\n"
    "이 경우 일탈은 조사하여야 한다.\n"
    "(1) 일탈 조사 기록을 보관한다.\n"
    "나. 검체 채취\n"
    "7.1 시험관리\n"
    "① 검체는 대표성이 있어야 한다."
)


class ClauseReadingUnitTest(unittest.TestCase):
    def test_sentence_spans_en_skip_abbreviations(self):
        t = "Equipment shall be cleaned, e.g. by washing. Records shall be kept per § 211.180. (b) More."
        spans = clause_reading.sentence_spans(t, "en")
        self.assertEqual([t[a:b] for a, b in spans],
                         ["Equipment shall be cleaned, e.g. by washing.",
                          "Records shall be kept per § 211.180.", "(b) More."])

    def test_sentence_spans_ko(self):
        t = "장비는 세척한다. 기록은 211.180 조에 따라 보관한다. 끝."
        self.assertEqual(len(clause_reading.sentence_spans(t, "ko")), 3)

    def test_xref_numbers_only_and_continuations(self):
        t = "as required by §§ 211.101(c), 211.103, and 211.188(b)(11)"
        got = [(t[a:b], sec) for a, b, sec in clause_reading.cfr_xref_spans(t)]
        self.assertEqual([g[1] for g in got], ["211.101", "211.103", "211.188"])
        self.assertTrue(all(not g[0].startswith("§") for g in got), got)  # 링크는 번호에만

    def test_group_items_anchors(self):
        rows = render.clause_para_rows(["(a) A.", "(b) B.", "(1) B1.", "(i) B1i.", "(c) C."])
        items = clause_reading.group_items(rows)
        self.assertEqual([i["anchor"] for i in items], ["a", "b", "c"])
        self.assertEqual([s["anchor"] for s in items[1]["subs"]], ["b-1", "b-1-i"])

    def test_cfr_item_counts(self):
        cit = {"codes": [{"code": "21 CFR 211.67(b)(3)", "inspections": 57},
                         {"code": "21 CFR 211.67(b)", "inspections": 264},
                         {"code": "21 CFR 211.68(a)", "inspections": 9}]}
        got = clause_reading.cfr_item_counts(cit, "211.67")
        self.assertEqual(got["b"]["n"], 264)
        self.assertEqual(got["b-3"]["n"], 57)
        self.assertNotIn("a", got)

    def test_mfds_rows_lossless_and_depth(self):
        rows = clause_reading.mfds_rows(MFDS_FIXTURE)
        self.assertEqual("\n".join(r["raw"] for r in rows), MFDS_FIXTURE)
        self.assertEqual([(r["label"], r["depth"]) for r in rows],
                         [("7.", 1), ("가.", 2), ("1)", 3), ("2)", 3), ("(1)", 4), ("나.", 2),
                          ("7.1", 1), ("①", 4)])
        self.assertIn("이 경우 일탈은", rows[3]["body"])  # 번호 없는 줄은 앞 항목에 이어진다


class ClauseReadingMarkupTest(unittest.TestCase):
    def test_markup_is_lossless_with_terms_and_xrefs(self):
        text = "Written records shall be kept & reviewed per § 211.180 <and> § 211.182."
        sel = [("records", "record")]
        out = render.clause_reading_markup(text, "en", sel, {"record": "def <x>"}, "../../", set(),
                                           lambda s: f"findings/clause/{s.replace('.', '-')}/",
                                           sentence_ids=True)
        self.assertEqual(_plain(out), text)
        self.assertIn('class="cr-x" href="../../findings/clause/211-180/"', str(out))
        self.assertIn("data-clause-definition=", str(out))
        self.assertNotIn("<and>", str(out))  # 이스케이프


class ClauseReadingDataTest(unittest.TestCase):
    """커밋 정본으로 실제 뷰를 만들어 잰다(WebClausePageTest 와 같은 입력)."""

    @classmethod
    def setUpClass(cls):
        cls.docs = render.load_findings_docs()
        cls.terms = json.loads(render.GLOSSARY_FILE.read_text(encoding="utf-8"))
        cls.views = render.build_clause_views(cls.docs, render.load_cfr_catalog(), cls.terms,
                                              clauses_by_doc=render.load_findings_clauses())
        sources = clause_text_page.load_sources()
        cls.text_view = clause_text_page.build(sources)
        cls.text_view_en = clause_text_page.build(clause_text_page.for_lang(sources, "en"))
        cls.defs, cls.surf = render.clause_tooltip_selection(cls.terms, {t["id"] for t in cls.terms},
                                                             cls.text_view)
        cls.citations = render.clause_citations.load_snapshot()
        cls.item_findings = render.clause_item_findings(cls.docs)
        cls.slugs = {v["slug"] for v in cls.views}

    def _reading(self, v, lang="ko"):
        return render.build_clause_reading(
            v, lang=lang, text_view=self.text_view if lang == "ko" else self.text_view_en,
            rel_root="../../../", tooltip_definitions=self.defs, tooltip_surfaces=self.surf,
            citations=self.citations, item_findings=self.item_findings, doc_slugs=None,
            clause_slugs=self.slugs)

    def _cfr_with_text(self):
        out = []
        for v in self.views:
            if v.get("family") != "cfr":
                continue
            sec = v.get("section") or ""
            tc = clause_text_page._find(self.text_view, "cfr21", sec.split(".")[0], sec)
            if tc and tc.get("paras"):
                out.append((v, tc))
        return out

    def test_cfr_pages_with_text_exist(self):
        self.assertGreater(len(self._cfr_with_text()), 30, "원문이 붙는 21 CFR 조항 페이지가 너무 적다 — 배선 끊김")

    def test_every_cfr_page_with_text_is_translated_and_paired(self):
        """★빠지면 막는 시험 — 원문이 있는 국문 조항 페이지는 전부 나란히(번역) 모드여야 한다.
        새 조항이 지적 문턱을 넘어 페이지가 생기면, 번역(translations/clause_outbox)을 함께 넣어야 초록이다."""
        missing = []
        for v, tc in self._cfr_with_text():
            r = self._reading(v)
            if not r or r["mode"] != "pair" or not r["title_ko"]:
                missing.append(v["code"])
        self.assertEqual(missing, [], "번역 없는(또는 항 번호가 어긋난) 조항 페이지 — clause_outbox 번역을 추가하라")

    def test_reading_is_lossless(self):
        for v, tc in self._cfr_with_text():
            r = self._reading(v)
            src = [c["label"] + _plain(c["src"]) for c in _cells(r)]
            want = []
            for row in render.clause_para_rows(list(tc["paras"])):
                want.append(row["label"] + str(row["body"]))
            self.assertEqual(src, want, v["code"])
            ko = [c["label"] + _plain(c["ko"]) for c in _cells(r)]
            want_ko = [row["label"] + str(row["body"]) for row in render.clause_para_rows(list(tc["ko_paras"]))]
            self.assertEqual(ko, want_ko, v["code"])

    def test_english_tree_has_no_translation(self):
        for v, _tc in self._cfr_with_text():
            r = self._reading(v, "en")
            self.assertIsNotNone(r, v["code"])
            self.assertEqual(r["mode"], "single", v["code"])
            self.assertEqual(r["title_ko"], "", v["code"])
            for c in _cells(r):
                self.assertIsNone(c["ko"], v["code"])
                self.assertNotRegex(str(c["src"]), r"[가-힣]", v["code"])

    def test_211_67_item_counts_and_links(self):
        v = next(x for x in self.views if x.get("section") == "211.67")
        r = self._reading(v)
        by = {it["anchor"]: it for it in r["items"]}
        self.assertGreater(by["b"]["fda_n"], 0)
        self.assertTrue(any(s["label"] == "(b)(3)" for s in by["b"]["fda_subs"]))
        self.assertGreater(by["b"]["mine_n"], 0)
        self.assertIsNotNone(by["b"]["latest"])
        self.assertTrue(r["has_counts"] and r["fda_as_of"])

    def test_xrefs_link_to_other_clauses_not_self(self):
        linked = 0
        for v, _tc in self._cfr_with_text():
            r = self._reading(v)
            blob = "".join(str(c["src"]) + str(c["ko"]) for c in _cells(r))
            linked += blob.count('class="cr-x"')
            self.assertNotIn(f'findings/clause/{v["slug"]}/"', blob, v["code"])  # 자기 자신은 링크하지 않는다
        self.assertGreater(linked, 20, "다른 조항 링크(C)가 거의 없다 — 참조 인식이 끊겼다")

    def test_mfds_reading_single_korean_column(self):
        v = {"family": "mfds", "official_text": MFDS_FIXTURE, "law": "의약품 등의 안전에 관한 규칙 [별표 1]",
             "official_url": "https://www.law.go.kr/", "official_version": "2026-01-01"}
        r = self._reading(v)
        self.assertEqual(r["mode"], "single")
        self.assertEqual(r["src_lang"], "ko")
        self.assertEqual([it["label"] for it in r["items"]], ["7.", "7.1"])
        want = [r["label"] + r["body"] for r in clause_reading.mfds_rows(MFDS_FIXTURE)]
        self.assertEqual([c["label"] + _plain(c["src"]) for c in _cells(r)], want)
        self.assertTrue(all(c["ko"] is None for c in _cells(r)))
        self.assertIsNone(self._reading(v, "en"), "영문 트리에 식약처 국문 원문을 싣지 않는다")


class ClauseReadingTemplateTest(unittest.TestCase):
    """블록 템플릿 계약 — 렌더 환경으로 조각만 그려 본다."""

    @classmethod
    def setUpClass(cls):
        cls.src = (WEB / "partials" / "clause_read_block.html").read_text(encoding="utf-8")
        cls.page = (WEB / "templates" / "findings_clause.html").read_text(encoding="utf-8")

    def test_page_includes_block(self):
        self.assertIn('{%- include "partials/clause_read_block.html" %}', self.page)

    def test_block_wires_tooltip_and_reading_scripts(self):
        self.assertIn("assets/clause_tooltip.js", self.src)
        self.assertIn("assets/clause_read.js", self.src)
        self.assertIn("ct-text", self.src)  # 툴팁 스크립트가 찾는 칸

    def test_translation_column_only_in_pair_mode(self):
        i = self.src.index('class="cr-c cr-c-ko')
        self.assertIn("{%- if _pair %}", self.src[i - 200:i])

    def test_original_left_translation_right(self):
        """대표 결정(12-16): 나란히 보기는 왼쪽 원문 · 오른쪽 국문 — 칸 머리·본문·보기 탭 순서가 같다."""
        self.assertLess(self.src.index('class="cr-ch-src"'), self.src.index('class="cr-ch-ko"'))
        self.assertLess(self.src.index('class="cr-c cr-c-src'), self.src.index('class="cr-c cr-c-ko'))
        self.assertLess(self.src.index('label for="cr-v-src"'), self.src.index('label for="cr-v-ko"'))

    def test_no_letter_spacing(self):
        body = re.sub(r"\{#.*?#\}", "", self.src, flags=re.S)  # 주석 속 규칙 설명은 뺀다
        self.assertNotIn("letter-spacing", body)
        self.assertNotIn("text-transform", body)

    def test_tooltip_click_goes_to_term_page(self):
        js = (WEB / "assets" / "clause_tooltip.js").read_text(encoding="utf-8")
        self.assertIn("window.location.href = href", js)
        self.assertIn("ct-tool-more", js)


class ClauseReadingMutationTest(unittest.TestCase):
    """뮤테이션 확인 — 기능을 꺼 보면 위 가드가 실제로 실패하는지 잰다(가드가 헛돌지 않게)."""

    def _run(self, case, name):
        res = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromName(name, case).run(res)
        return res.wasSuccessful()

    def test_dropping_translation_turns_blocking_test_red(self):
        real = clause_text_page.build

        def no_ko(sources):
            v = real(sources)
            for sv in v["sources"]:
                for d in sv["docs"]:
                    for c in d["clauses"]:
                        if c["number"] == "211.67":
                            c["ko_paras"] = []
                            c["title_ko"] = ""
            return v
        with mock.patch.object(clause_text_page, "build", no_ko):
            ClauseReadingDataTest.setUpClass()
            ok = self._run(ClauseReadingDataTest, "test_every_cfr_page_with_text_is_translated_and_paired")
        ClauseReadingDataTest.setUpClass()
        self.assertFalse(ok, "번역을 빼도 빠지면 막는 시험이 초록이다")

    def test_truncation_turns_lossless_test_red(self):
        real = render.clause_reading_markup

        def cut(text, *a, **k):
            return real(text[:40], *a, **k)
        with mock.patch.object(render, "clause_reading_markup", cut):
            ok = self._run(ClauseReadingDataTest, "test_reading_is_lossless")
        self.assertFalse(ok, "본문을 잘라도 무손실 시험이 초록이다")

    def test_translation_leak_turns_english_test_red(self):
        real = render.build_clause_reading

        def leak(clause, *, lang, **k):
            k["text_view"] = ClauseReadingDataTest.text_view  # 국문 뷰(번역 포함)를 영문 트리에 넘기는 실수
            return real(clause, lang="ko", **k)
        with mock.patch.object(render, "build_clause_reading", leak):
            ok = self._run(ClauseReadingDataTest, "test_english_tree_has_no_translation")
        self.assertFalse(ok, "영문에 번역이 새도 영문 시험이 초록이다")


if __name__ == "__main__":
    unittest.main()
