#!/usr/bin/env python3
"""얇은 문서·업체 페이지의 googlebot 전용 noindex (2026-11-09 Search Console 대응).

네이버는 계속 색인해야 하므로 `name="robots"` noindex 는 절대 쓰지 않는다.
CI 는 `tests/test_web_thin_page_googlebot.py` shim 으로 순회한다. 직접:
  python web/tests/test_thin_page_googlebot.py
"""
from __future__ import annotations

import pathlib
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = WEB_DIR.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(REPO_ROOT))
import render  # noqa: E402
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import shared_site_build  # noqa: E402

SINGLE_FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "single"
GOOGLEBOT = '<meta name="googlebot" content="noindex, follow"'
ROBOTS_NOINDEX = re.compile(r'<meta\s+name="robots"[^>]*noindex', re.I)


def _doc(n_findings: int, text: str) -> dict:
    return {"findings": [{"text_ko": text, "text_orig": text} for _ in range(n_findings)]}


class ThinPredicateTest(unittest.TestCase):
    def test_doc_predicate(self):
        self.assertTrue(render.is_thin_doc_page(_doc(3, "a" * 100)))
        # 지적 수 초과 -> 얇지 않다(보수적: AND 규칙)
        self.assertFalse(render.is_thin_doc_page(
            _doc(render.THIN_DOC_MAX_FINDINGS + 1, "a" * 10)))
        # 본문 바이트 초과 -> 얇지 않다
        self.assertFalse(render.is_thin_doc_page(
            _doc(2, "a" * (render.THIN_DOC_MAX_BYTES // 2 + 1))))

    def test_doc_bytes_are_utf8(self):
        # 한글은 3바이트: 700자(2100B)는 2KB 초과 -> 얇지 않다
        self.assertFalse(render.is_thin_doc_page(_doc(1, "가" * 700)))
        self.assertTrue(render.is_thin_doc_page(_doc(1, "가" * 600)))

    def test_firm_predicate(self):
        thin = {"documents": [_doc(5, "a" * 300), _doc(6, "a" * 300)]}
        self.assertTrue(render.is_thin_firm_page(thin))
        many = {"documents": [_doc(1, "a")] * (render.THIN_FIRM_MAX_DOCS + 1)}
        self.assertFalse(render.is_thin_firm_page(many))
        big = {"documents": [_doc(1, "a" * 1500), _doc(1, "a" * 1500)]}
        self.assertFalse(render.is_thin_firm_page(big))


class DuplicateAndClausePredicateTest(unittest.TestCase):
    """[구글 품질 1단계 2026-11-19] 중복 B·조항 D/E 술어 — 기준을 넘으면 자동으로 돌아온다."""

    def test_duplicate_ratio(self):
        def d(i, *texts):
            return {"document_id": i, "findings": [{"text_ko": t, "text_orig": t} for t in texts]}
        docs = [d("a", "Same  Text", "x1", "x2", "x3", "x4"),
                d("b", "same text", "x1", "x2", "x3", "u1", "u2"),
                d("c", "x4", "x1", "x2", "x3", "own"),
                d("e", "solo")]
        r = render.doc_duplicate_ratios(docs)
        self.assertEqual(r["a"], 1.0)        # 공백·대소문자 정규화 후 5/5
        self.assertEqual(r["c"], 0.8)        # 4/5 = 경계(이상이면 중복)
        self.assertAlmostEqual(r["b"], 4 / 6)
        self.assertEqual(r["e"], 0.0)
        self.assertTrue(render.is_duplicate_doc_page(docs[2], r))
        self.assertFalse(render.is_duplicate_doc_page(docs[1], r))
        self.assertFalse(render.is_duplicate_doc_page(docs[3], r))
        # 보강으로 고유 지적이 늘면 비율이 내려가 자동 복귀
        docs[2]["findings"].append({"text_ko": "new", "text_orig": "new"})
        self.assertFalse(render.is_duplicate_doc_page(
            docs[2], render.doc_duplicate_ratios(docs)))

    def test_clause_reason(self):
        import clause_text_page as ct
        en_doc, ko_doc = {"source": {"lang": "en"}}, {"source": {"lang": "ko"}}
        long_c = {"chars": 500, "text_ko": ""}
        # [구글 회복 2026-12-11] 영문은 원문 재게시(G) — GRM 영문 산문(grm_prose)이 있어야 색인 대상이다.
        self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "ko"), "untranslated")
        self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "en"), "en_verbatim")
        # [구글 색인 회복 2026-12-22] 기대값 변경: 핵심 용어(grm_prose)만으로는 남지 않는다 — 용어사전 풀이가 여러 조항에
        # 글자 그대로 반복돼 원문 재게시와 구별되지 않았다. 직접 인용 문서가 GOOGLE_MIN_CITED_DOCS 건 이상이어야 남는다.
        self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "en", grm_prose=True), "en_verbatim")
        self.assertEqual(ct.google_noindex_reason(
            en_doc, long_c, "en", ct.GOOGLE_MIN_CITED_DOCS - 1, grm_prose=True), "en_verbatim")
        self.assertEqual(ct.google_noindex_reason(
            en_doc, long_c, "en", ct.GOOGLE_MIN_CITED_DOCS, grm_prose=True), "")
        # 인용만 있고 핵심 용어가 없으면 종전대로 제외(이번 단계는 빼기만 한다 — 새로 여는 페이지 0)
        self.assertEqual(ct.google_noindex_reason(
            en_doc, long_c, "en", ct.GOOGLE_MIN_CITED_DOCS), "en_verbatim")
        # 되돌리기 = 상수 한 줄: 끄면 종전(핵심 용어만 있어도 색인 대상)
        ct.EN_KEY_TERMS_NEED_CITES = False
        try:
            self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "en", grm_prose=True), "")
        finally:
            ct.EN_KEY_TERMS_NEED_CITES = True
        self.assertEqual(ct.google_noindex_reason(en_doc, {"chars": 299}, "en"), "short")
        # 국문은 한 단계 위 임계(300→600): 경계 직전은 제외, 경계는 색인
        self.assertEqual(ct.google_noindex_reason(ko_doc, {"chars": 299}, "ko"), "short")
        self.assertEqual(ct.google_noindex_reason(ko_doc, long_c, "ko"), "short")
        self.assertEqual(ct.google_noindex_reason(ko_doc, {"chars": ct.GOOGLE_MIN_CHARS_KO - 1}, "ko"), "short")
        self.assertEqual(ct.google_noindex_reason(ko_doc, {"chars": ct.GOOGLE_MIN_CHARS_KO}, "ko"), "")
        # 2단계에서 국문 번역이 생기면 국문 페이지가 돌아온다(번역 길이로 E 를 다시 잰다)
        self.assertEqual(ct.google_noindex_reason(
            en_doc, {"chars": 500, "text_ko": "가" * ct.GOOGLE_MIN_CHARS_KO}, "ko"), "")
        self.assertEqual(ct.google_noindex_reason(
            en_doc, {"chars": 500, "text_ko": "가" * 10}, "ko"), "short")
        # [2단계] 짧은 원문이라도 인용 문서가 3건 이상이면 인용 블록이 서서 E 에서 풀린다. D 는 그대로.
        self.assertEqual(ct.google_noindex_reason(en_doc, {"chars": 134}, "en", 2), "short")
        self.assertEqual(ct.google_noindex_reason(en_doc, {"chars": 134}, "en", 3), "en_verbatim")
        self.assertEqual(ct.google_noindex_reason(en_doc, {"chars": 134}, "en", 3, grm_prose=True), "")
        self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "ko", 50), "untranslated")

    def test_clause_bare_reason(self):
        """[구글 유입 2026-11-27] 원문뿐(GRM 덧붙임 0)인 조항은 길어도 구글에서 뺀다."""
        import clause_text_page as ct
        en_doc = {"source": {"lang": "en"}}
        long_c = {"chars": 500, "text_ko": ""}
        self.assertFalse(ct.has_grm_addition(0, [], ""))
        self.assertFalse(ct.has_grm_addition(0, None, ""))
        self.assertTrue(ct.has_grm_addition(1, [], ""))
        self.assertTrue(ct.has_grm_addition(0, [{"id": "t"}], ""))
        self.assertTrue(ct.has_grm_addition(0, [], "findings/clause/211-22/"))
        self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "en", 0, bare=True), "bare")
        # 덧붙임이 생겨도 영문은 GRM 영문 산문이 있어야 복귀한다(구글 회복 G)
        self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "en", 1, bare=False), "en_verbatim")
        # [2026-12-22] 기대값 변경: 핵심 용어가 있어도 직접 인용 문서가 GOOGLE_MIN_CITED_DOCS 건 미만이면 제외
        self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "en", 1, bare=False, grm_prose=True), "en_verbatim")
        self.assertEqual(ct.google_noindex_reason(
            en_doc, long_c, "en", ct.GOOGLE_MIN_CITED_DOCS, bare=False, grm_prose=True), "")
        # 국문은 G 와 무관 — 덧붙임이 있으면 그대로 색인
        ko_long = {"chars": 700}
        self.assertEqual(ct.google_noindex_reason({"source": {"lang": "ko"}}, ko_long, "ko", 1, bare=False), "")
        # 짧음(E)·미번역(D)이 우선한다
        self.assertEqual(ct.google_noindex_reason(en_doc, {"chars": 10}, "en", 0, bare=True), "short")
        self.assertEqual(ct.google_noindex_reason(en_doc, long_c, "ko", 0, bare=True), "untranslated")

    def test_render_wires_bare_at_both_sites(self):
        """렌더(페이지 meta)와 sitemap 제외 루프가 같은 bare 판정을 넘긴다 — 한쪽만 빠지면
        페이지는 noindex 인데 sitemap 에 남거나 그 반대가 된다."""
        src = pathlib.Path(render.__file__).read_text(encoding="utf-8")
        self.assertEqual(src.count("clause_text_page.google_noindex_reason("), 2)
        self.assertEqual(src.count("bare=not clause_text_page.has_grm_addition("), 2)
        # [구글 회복] GRM 영문 산문 예외(grm_prose)도 두 곳이 같은 값(핵심 용어 유무)을 넘긴다
        self.assertEqual(src.count("grm_prose=bool("), 2)

    def test_doc_bare_predicate(self):
        """[구글 유입 2026-11-27 규칙 F] 영문 문서에 GRM 블록이 하나도 없을 때만 bare. 하나라도 생기면 복귀."""
        f = render.doc_has_grm_addition
        empty_panel = {"title": "t", "cells": []}
        self.assertFalse(f([], [], [], [], empty_panel))
        self.assertFalse(f(None, None, None, None, None))
        self.assertTrue(f([{"slug": "a"}], [], [], [], empty_panel))   # 비슷한 지적
        self.assertTrue(f([], [{"code": "c"}], [], [], empty_panel))   # 인용 조항
        self.assertTrue(f([], [], [{"code": "s"}], [], empty_panel))   # 기준 링크
        self.assertTrue(f([], [], [], [{"id": "t"}], empty_panel))     # 관련 용어
        self.assertTrue(f([], [], [], [], {"cells": [{"key": "briefs"}]}))  # 실린 브리프 호

    def test_render_wires_doc_bare_to_meta_and_sitemap(self):
        """페이지 meta(google_noindex 인자)와 sitemap 제외(_mark_google_noindex)가 같은 _doc_bare 하나를 본다."""
        src = pathlib.Path(render.__file__).read_text(encoding="utf-8")
        self.assertEqual(src.count('_doc_bare = (_lg != DEFAULT_LANG and doc["slug"] not in en_google_allow\n'
                                   "                             and not doc_has_grm_addition("), 1)
        self.assertIn('"doc_bare")', src)
        self.assertIn("google_noindex=(doc[\"slug\"] in google_noindex_doc[_lg]) or _doc_bare or _doc_a2", src)

    def test_citing_findings(self):
        import clause_text_page as ct
        src = {"schema": ct.SCHEMA, "source": {"key": "cfr21", "lang": "en"},
               "docs": [{"key": "211", "code": "21 CFR Part 211", "url": "u"},
                        {"key": "1271", "code": "21 CFR Part 1271", "url": "u"}],
               "clauses": [
                   {"id": "a", "doc": "211", "number": "211.192", "slug": "211-192",
                    "code": "21 CFR 211.192", "text": "x", "chars": 1},
                   {"id": "b", "doc": "1271", "number": "1271.75", "slug": "1271-75",
                    "code": "21 CFR 1271.75", "text": "y", "chars": 1},
                   {"id": "c", "doc": "211", "number": "211.22", "slug": "211-22",
                    "code": "21 CFR 211.22", "text": "", "chars": 0}]}
        view = ct.build([src])
        docs = [
            {"document_id": "d1", "slug": "s1", "published_date": "2025-01-01", "findings": [
                {"finding_id": "f1", "text_ko": "가 (21 CFR 211.192(a)).",
                 "cfr_refs": ["21 CFR 211.192(a)", "21 CFR 211.192"]},
                {"finding_id": "f2", "text_ko": "나 (21 CFR 1271.75). 같은 문서의 211.22 도 보라.",
                 "cfr_refs": ["21 CFR 1271.75", "21 CFR 211.22"]}]},
            {"document_id": "d2", "slug": "s2", "published_date": "2026-01-01", "findings": [
                {"finding_id": "f3", "text_ko": "다", "text_orig": "C (21 CFR 211.192 and 211.22(a)).",
                 "cfr_refs": ["21 CFR 211.192"]},
                {"finding_id": "f4", "text_ko": "", "text_orig": "(21 CFR 211.192)",
                 "cfr_refs": ["21 CFR 211.192"]},
                # 권고문에 딸려 온 조항 — 본문 첫 인용에 없으면 세지 않는다(211.34 오염 사례)
                {"finding_id": "f5", "text_ko": "라 (21 CFR 211.100). 컨설턴트(211.192)를 권한다.",
                 "cfr_refs": ["21 CFR 211.100", "21 CFR 211.192"]}]},
        ]
        self.assertEqual(ct.headline_sections("x (21 CFR 211.22(a) and 211.192). y 211.34"),
                         {"211.22", "211.192"})
        self.assertEqual(ct.headline_sections("인용 없음"), set())
        self.assertEqual(ct.headline_sections("a" * 700 + " consultant (21 CFR 211.34)."), set())
        out = ct.citing_findings(docs, view, lambda f: f.get("text_ko") or "")
        h192 = "clauses/cfr21/211/211-192/"
        # 하위항은 섹션으로 접혀 한 지적이 두 번 세지지 않는다 · 빈 본문은 세지 않는다
        self.assertEqual((out[h192]["documents"], out[h192]["findings"]), (2, 2))
        self.assertEqual([s["finding_id"] for s in out[h192]["samples"]], ["f3", "f1"])
        self.assertEqual(out["clauses/cfr21/1271/1271-75/"]["findings"], 1)  # 네 자리 Part
        self.assertEqual(len(out), 2)  # 본문 없는 조항(목차에만 서는 번호)에는 붙이지 않는다
        only = ct.citing_findings(docs, view, lambda f: f.get("text_ko") or "",
                                  doc_ok=lambda d: d["slug"] == "s2")
        self.assertEqual(only[h192]["documents"], 1)


class GoogleRecoveryRulesTest(unittest.TestCase):
    """[구글 회복 2026-12-11] 조치 1(영문 원문 재게시 제외)·조치 2(국문 임계 한 단계)·조치 3(hreflang 위생)의 술어."""

    def test_en_verbatim_switch(self):
        import clause_text_page as ct
        self.assertTrue(ct.EN_VERBATIM_GOOGLE_NOINDEX)
        self.assertTrue(render.en_verbatim_noindex("en"))
        self.assertFalse(render.en_verbatim_noindex("ko"))
        doc = _doc(30, "a" * 5000)   # 얇지도 중복도 아닌 영문 문서
        self.assertTrue(render.google_noindex_doc_page(doc, "en", {}))
        self.assertFalse(render.google_noindex_doc_page(doc, "ko", {}))
        firm = {"documents": [_doc(1, "a" * 3000)] * 10}
        self.assertTrue(render.google_noindex_firm_page(firm, "en"))
        self.assertFalse(render.google_noindex_firm_page(firm, "ko"))
        # 한 줄을 끄면 세 유형이 함께 복귀한다(되돌리기 = 상수 하나)
        ct.EN_VERBATIM_GOOGLE_NOINDEX = False
        try:
            self.assertFalse(render.en_verbatim_noindex("en"))
            self.assertFalse(render.google_noindex_doc_page(doc, "en", {}))
            self.assertFalse(render.google_noindex_firm_page(firm, "en"))
            self.assertEqual(ct.google_noindex_reason({"source": {"lang": "en"}}, {"chars": 900}, "en"), "")
        finally:
            ct.EN_VERBATIM_GOOGLE_NOINDEX = True

    def test_ko_doc_a2_boundary(self):
        n, b = render.THIN_DOC_A2_MAX_FINDINGS, render.THIN_DOC_A2_MAX_BYTES
        f = render.doc_a2_noindex
        none = (None, None, None)
        self.assertTrue(f(_doc(n, "a" * (b // n)), "ko", *none))          # 경계 = 제외
        self.assertFalse(f(_doc(n + 1, "a" * 10), "ko", *none))           # 지적 수 초과 = 색인
        self.assertFalse(f(_doc(2, "a" * (b // 2 + 1)), "ko", *none))     # 바이트 초과 = 색인
        # 강한 GRM 블록이 하나라도 있으면 색인(자동 복귀)
        d = _doc(5, "a" * 100)
        self.assertFalse(f(d, "ko", [{"slug": "x"}], None, None))
        self.assertFalse(f(d, "ko", None, [{"code": "c"}], None))
        self.assertFalse(f(d, "ko", None, None, {"text": "요지"}))
        # 영문에는 적용하지 않는다(영문은 EN_VERBATIM 이 맡는다)
        self.assertFalse(f(d, "en", *none))
        # 종전 A(4건·2KB)는 그대로이고 A2 는 그 위 단계다
        self.assertLess(render.THIN_DOC_MAX_FINDINGS, n)
        self.assertLess(render.THIN_DOC_MAX_BYTES, b)

    def test_firm_boundary(self):
        k = render.THIN_FIRM_MAX_DOCS
        self.assertEqual(k, 3)
        self.assertTrue(render.is_thin_firm_page({"documents": [_doc(1, "a")] * k}))
        self.assertFalse(render.is_thin_firm_page({"documents": [_doc(1, "a")] * (k + 1)}))

    def test_strip_hreflang_is_bidirectional(self):
        """제외된 페이지의 짝 선언도, 제외된 페이지 스스로의 선언도 지운다. 무관한 쌍은 건드리지 않는다."""
        link = ('<link rel="alternate" hreflang="ko" href="https://x/{p}" />\n'
                '<link rel="alternate" hreflang="en" href="https://x/en/{p}" />\n'
                '<link rel="alternate" hreflang="x-default" href="https://x/{p}" />\n')
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_hl_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for site, p in (("findings/doc/a/", "findings/doc/a/"), ("en/findings/doc/a/", "findings/doc/a/"),
                        ("findings/doc/b/", "findings/doc/b/"), ("en/findings/doc/b/", "findings/doc/b/")):
            f = tmp / site / "index.html"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("<head>\n" + link.format(p=p) + '<a hreflang="en" rel="alternate">EN</a></head>\n',
                        encoding="utf-8", newline="")
        n = render.strip_hreflang_for_google_excluded(tmp, {"en/findings/doc/a/"})
        self.assertEqual(n, 2)
        for site in ("findings/doc/a/", "en/findings/doc/a/"):
            html = (tmp / site / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("<link", html)
            self.assertIn('<a hreflang="en" rel="alternate">EN</a>', html)   # 전환 버튼은 그대로
        for site in ("findings/doc/b/", "en/findings/doc/b/"):
            self.assertEqual((tmp / site / "index.html").read_text(encoding="utf-8").count("<link"), 3)
        # 한쪽(ko)만 제외돼도 양쪽에서 지운다
        render.strip_hreflang_for_google_excluded(tmp, {"findings/doc/b/"})
        self.assertNotIn("<link", (tmp / "en/findings/doc/b/index.html").read_text(encoding="utf-8"))

    def test_known_exclusions_are_stripped_before_write_and_not_reopened(self):
        """제외가 정해진 짝은 쓰기 전에 걷고, 짝 선언이 없는 파일은 끝에서 다시 열지 않는다. 나중에 정해진 것만 연다."""
        def head(p):
            return (f'<link rel="alternate" hreflang="ko" href="https://x/{p}" />\n'
                    f'<link rel="alternate" hreflang="x-default" href="https://x/{p}" />\n<a hreflang="en">EN</a>\n')
        sites = ("a/", "en/a/", "b/", "en/b/", "c/", "en/c/")
        excluded, settled, raw = {"en/a/"}, set(), {}
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_hl_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for site in sites:
            raw[site] = head(site.removeprefix("en/"))
            render._write(tmp / site / "index.html",
                          render.strip_hreflang_before_write(raw[site], site, excluded, settled))
        self.assertEqual(settled, {"a/", "en/a/"})
        excluded.add("b/")   # b 는 두 언어판을 모두 쓴 뒤에 정해졌다
        opened = []
        real = pathlib.Path.read_text
        with mock.patch.object(pathlib.Path, "read_text", autospec=True,
                               side_effect=lambda f, *a, **k: opened.append(f) or real(f, *a, **k)):
            n = render.strip_hreflang_for_google_excluded(tmp, excluded, settled)
        self.assertEqual((n, len(opened)), (2, 2))
        for site in sites:   # 전부 쓴 뒤 한꺼번에 걷던 종전 방식과 같은 바이트
            want = raw[site] if "c/" in site else '<a hreflang="en">EN</a>\n'
            self.assertEqual((tmp / site / "index.html").read_bytes(), want.encode("utf-8"))

    def test_page_rewritten_with_links_is_no_longer_settled(self):
        settled = set()
        render.strip_hreflang_before_write("<p></p>", "a/", set(), settled)
        self.assertEqual(settled, {"a/"})
        render.strip_hreflang_before_write('<link rel="alternate" hreflang="ko" href="x" />\n', "a/", set(), settled)
        self.assertEqual(settled, set())

    def test_render_strips_hreflang_after_exclusion_set_is_complete(self):
        src = pathlib.Path(render.__file__).read_text(encoding="utf-8")
        self.assertIn("strip_hreflang_for_google_excluded(out_dir, google_noindex_paths, hreflang_settled)", src)
        # sitemap 두 벌을 쓰기 전에 걷는다(순서 고정 아님 — 둘 다 같은 집합을 본다)
        self.assertLess(src.index("strip_hreflang_for_google_excluded(out_dir"),
                        src.index('_write(out_dir / "sitemap.xml"'))


class EnSearchDemandAllowTest(unittest.TestCase):
    """[구글 개방 K1 2026-12-14] 검색 착지 수요 허용목록 — 영문만, 상한, 파일 이상이면 빈 목록."""

    def test_allow_opens_only_english(self):
        dup = {"slug": "x", "document_id": "x", "findings": [{"text_ko": "a", "text_orig": "a"}]}
        self.assertTrue(render.google_noindex_doc_page(dup, "en", {}))            # 얇음 A
        self.assertFalse(render.google_noindex_doc_page(dup, "en", {}, frozenset({"x"})))
        self.assertTrue(render.google_noindex_doc_page(dup, "ko", {}, frozenset({"x"})))

    def test_loader_caps_and_tolerates_bad_files(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grm_k1_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        f = tmp / "d.json"
        self.assertEqual(render.load_en_search_demand(f), frozenset())          # 없음
        f.write_text("{oops", encoding="utf-8")
        self.assertEqual(render.load_en_search_demand(f), frozenset())          # 깨짐
        f.write_text('{"schema_version": 1, "slugs": [%s]}' % ",".join(f'"s{i}"' for i in range(80)),
                     encoding="utf-8")
        self.assertEqual(len(render.load_en_search_demand(f)), render.EN_SEARCH_DEMAND_CAP)

    def test_committed_snapshot_is_within_cap_and_slug_only(self):
        import json
        data = json.loads(render.EN_SEARCH_DEMAND_FILE.read_text(encoding="utf-8"))
        self.assertLessEqual(len(data["slugs"]), render.EN_SEARCH_DEMAND_CAP)
        # 방문 수를 싣지 않는다 — 머리 키는 고정, 명단은 문자열뿐.
        self.assertEqual(set(data), {"schema_version", "as_of", "window_days", "min_visits", "cap", "slugs"})
        self.assertTrue(all(isinstance(x, str) for x in data["slugs"]))

    def test_bare_rule_respects_allow(self):
        src = (WEB_DIR / "render.py").read_text(encoding="utf-8")
        self.assertIn('doc["slug"] not in en_google_allow', src)


class A2ClauseOpenListTest(unittest.TestCase):
    """[A2 개방 표본 12-16 · 대표 "추천대로 7건만 열어"] 고정 목록과 판정 술어."""

    def test_list_is_fixed_fda483_with_clause_pages(self):
        opened = render.load_a2_clause_open()
        self.assertEqual(len(opened), 3)
        self.assertEqual(render.A2_CLAUSE_OPEN_CAP, 7)   # 승인 상한
        data = render.load_findings_docs()
        if not data:
            self.skipTest("findings_docs.json 미존재")
        by_slug = {d["slug"]: d for d in data["documents"]}
        clauses = render.load_findings_clauses()
        # DB 조항이 **조항 페이지가 있는 섹션**을 가리켜야 화면에 블록이 선다(212·606·630 은 페이지 없음).
        pages = {c["section"] for c in render.build_clause_views(
            data, render.load_cfr_catalog(), render.load_glossary(), clauses_by_doc=clauses)
            if c["family"] == "cfr"}
        for slug in opened:
            d = by_slug.get(slug)
            self.assertIsNotNone(d, slug)
            self.assertEqual(d["source"], "FDA 483", slug)
            secs = {render._cfr_section_of(e[1]) for e in clauses.get(d["document_id"]) or []}
            self.assertTrue(secs & pages, f"조항 페이지가 있는 DB 조항 없음: {slug}")

    def test_predicate_only_listed_korean_with_clauses(self):
        s = frozenset({"fda483-1"})
        self.assertTrue(render.a2_clause_open({"slug": "fda483-1"}, "ko", [{"code": "x"}], s))
        self.assertFalse(render.a2_clause_open({"slug": "fda483-2"}, "ko", [{"code": "x"}], s))
        self.assertFalse(render.a2_clause_open({"slug": "fda483-1"}, "en", [{"code": "x"}], s))
        self.assertFalse(render.a2_clause_open({"slug": "fda483-1"}, "ko", [], s))

    def test_only_a2_decision_reads_the_list(self):
        src = (WEB_DIR / "render.py").read_text(encoding="utf-8")
        self.assertEqual(src.count("a2_clause_open(doc,"), 1)
        self.assertEqual(src.count("load_a2_clause_open()"), 1)


class ThinPageMetaTest(unittest.TestCase):
    """실제 findings_docs.json 으로 짓고, 페이지별 메타가 술어와 일치하는지 전수 대조."""

    @classmethod
    def setUpClass(cls):
        cls.data = render.load_findings_docs()
        if not cls.data:
            raise unittest.SkipTest("findings_docs.json 미존재")
        cls._tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_thin_"))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, ignore_errors=True)
        cls.out = cls._tmp / "site"
        # 같은 입력의 사이트를 프로세스당 한 번만 짓고 새 복사본을 받는다(shared_site_build 참조).
        cls.manifest = shared_site_build.build_single_shared(cls.out, doc_pages=True)

    def test_a2_clause_open_list_is_indexed(self):
        """[A2 개방 표본 12-16] 고정 목록은 국문에서 구글 색인(googlebot noindex 없음)·sitemap 포함."""
        opened = render.load_a2_clause_open()
        by_slug = {d["slug"]: d for d in self.data["documents"]}
        sitemaps = "".join(p.read_text(encoding="utf-8") for p in self.out.glob("sitemap*.xml"))
        for slug in sorted(opened):
            self.assertIn(slug, by_slug, slug)
            html = (self.out / "findings" / "doc" / slug / "index.html").read_text(encoding="utf-8")
            self.assertNotIn(GOOGLEBOT, html, f"개방 목록인데 noindex: {slug}")
            self.assertIn('id="clauses"', html, slug)
            self.assertIn(f"findings/doc/{slug}/", sitemaps, f"개방 목록인데 sitemap 에 없음: {slug}")
        self.assertTrue(opened)
        # [12-22 기대값 변경] 종전엔 카운터 == 목록 길이(목록 전원이 이 규칙으로 열림)를 요구했다. 그러나 주간 문서
        # 데이터 갱신(grm-findings-docs.yml)이 목록 문서에 '비슷한 지적'을 새로 붙이면 그 문서는 A2 대상이 아니게
        # 되어 일반 규칙으로 색인된다(결과는 같다) — 그러면 데이터만 바꾸는 자동 PR 이 막힌다(#2337).
        # 그래서 기대값을 같은 데이터로 **정확히** 센다: 목록 문서 중 이 규칙이 없었다면 A2 로 빠졌을 문서 수.
        # A2 = 규칙 A·B 아님 · A2 크기 이하 · 비슷한 지적·요지·본문 cfr_refs 조항 블록 없음(render.doc_a2_noindex 와 같은 조건).
        ratios = render.doc_duplicate_ratios(self.data["documents"], "ko")
        body_by_sec = {c["section"]: c for c in render.build_clause_views(
            self.data, render.load_cfr_catalog(), render.load_glossary()) if c["family"] == "cfr"}
        want_open = 0
        for slug in sorted(opened):
            d = by_slug[slug]
            html = (self.out / "findings" / "doc" / slug / "index.html").read_text(encoding="utf-8")
            if (not render.google_noindex_doc_page(d, "ko", ratios, frozenset())
                    and render.is_a2_thin_doc_page(d, "ko")
                    and 'id="similar"' not in html and 'class="fd-gist"' not in html
                    and not render.doc_clause_view(d, body_by_sec, "ko")):
                want_open += 1
        self.assertEqual(self.manifest["google_noindex"].get("doc_a2_open:ko", 0), want_open)
        self.assertNotIn("doc_a2_open:en", self.manifest["google_noindex"])

    def test_shared_build_returns_manifest_copy(self):
        """공유 빌드도 render_site 처럼 manifest 를 돌려준다 — 다시 받으면 같은 값의 별도 사본."""
        self.assertIn("google_noindex", self.manifest)
        again = shared_site_build.build_single_shared(self._tmp / "again", doc_pages=True)
        self.assertEqual(again, self.manifest)
        self.assertIsNot(again, self.manifest)
        again["google_noindex"]["doc_a2_open:ko"] = -1
        self.assertNotEqual(self.manifest["google_noindex"].get("doc_a2_open:ko"), -1)

    def test_rule_a_b_docs_stay_noindex(self):
        """[A2 개방 표본 12-16] 규칙 A(얇음)·B(중복) 국문 문서는 개방과 무관하게 계속 구글에서 뺀다."""
        ratios = render.doc_duplicate_ratios(self.data["documents"], "ko")
        n = 0
        for d in self.data["documents"]:
            if not (render.is_thin_doc_page(d, "ko") or render.is_duplicate_doc_page(d, ratios)):
                continue
            p = self.out / "findings" / "doc" / d["slug"] / "index.html"
            if not p.is_file():
                continue
            self.assertNotIn(d["slug"], render.load_a2_clause_open(), d["slug"])
            self.assertIn(GOOGLEBOT, p.read_text(encoding="utf-8"), f"A·B 문서가 색인됨: {d['slug']}")
            n += 1
        self.assertGreater(n, 0)

    def _check_docs(self, root: pathlib.Path, lang: str, docs):
        thin = dup = kept = a2 = en_verb = 0
        ratios = render.doc_duplicate_ratios(self.data["documents"], lang)
        clauses_by_doc = render.load_findings_clauses()
        for d in docs:
            p = root / "findings" / "doc" / d["slug"] / "index.html"
            if not p.is_file():
                continue
            html = p.read_text(encoding="utf-8")
            allow = render.load_en_search_demand() if lang == "en" else frozenset()
            want = render.google_noindex_doc_page(d, lang, ratios, allow)
            if d["slug"] in allow:
                self.assertNotIn(GOOGLEBOT, html, f"[K1] 허용목록 {d['slug']}")
                self.assertNotIn('noindex', html.split("</head>")[0].lower(), d["slug"])
            if (lang == "ko" and not want and GOOGLEBOT in html):
                # [구글 회복 2026-12-11 규칙 A2] 국문: 한 단계 큰 얇음이고 강한 GRM 블록(비슷한 지적·인용 조항·요지)이 없다.
                self.assertTrue(render.is_a2_thin_doc_page(d, lang), d["slug"])
                # [12-16] A2 판정은 본문 cfr_refs 기준 그대로다(#2247 — DB 조항 엣지를 화면에 더한 것이 색인 정책을
                #   바꾸지 않게). 그래서 DB 엣지(findings_clauses.json)가 있는 문서는 A2 로 빠져도 조항 블록이 화면에 있다.
                markers = ['id="similar"', 'class="fd-gist"']
                if not clauses_by_doc.get(d["document_id"]):
                    markers.append('id="clauses"')
                for marker in markers:
                    self.assertNotIn(marker, html, f"{lang} {d['slug']} {marker}")
                a2 += 1
                want = True
            self.assertEqual(GOOGLEBOT in html, want, f"{lang} {d['slug']}")
            self.assertIsNone(ROBOTS_NOINDEX.search(html), d["slug"])
            if render.is_thin_doc_page(d, lang):
                thin += 1
            elif render.is_duplicate_doc_page(d, ratios):
                dup += 1
            elif want and lang == "en":
                en_verb += 1   # 영문 원문 재게시(구글 회복 조치 1)
            elif want:
                pass           # A2 (위에서 셈)
            else:
                kept += 1
        self.assertGreater(thin, 0)
        self.assertGreater(dup, 0)
        if lang == "en":
            # 영문 문서는 예외 없이 전부 구글에서 뺀다(GRM 영문 산문 블록이 아직 없다) — 색인 대상 0.
            # 단, K1(검색 착지 수요 허용목록, 상한 50)에 든 문서는 구글에 열려 있다.
            self.assertLessEqual(kept, render.EN_SEARCH_DEMAND_CAP)
            self.assertGreater(en_verb, 0)
        else:
            self.assertGreater(kept, 0)
            self.assertGreater(a2, 0)

    def test_ko_doc_pages(self):
        self._check_docs(self.out, "ko", self.data["documents"])

    def test_en_doc_pages(self):
        docs = [d for d in self.data["documents"] if render.doc_is_english(d)]
        self._check_docs(self.out / "en", "en", docs)

    def test_firm_pages_and_no_robots_noindex(self):
        seen_thin = seen_full = 0
        for lang, root in (("ko", self.out), ("en", self.out / "en")):
            for p in (root / "findings" / "firm").glob("*/index.html"):
                html = p.read_text(encoding="utf-8")
                self.assertIsNone(ROBOTS_NOINDEX.search(html), str(p))
                if GOOGLEBOT in html:
                    seen_thin += 1
                else:
                    seen_full += 1
        self.assertGreater(seen_thin, 0)
        self.assertGreater(seen_full, 0)

    def test_sitemap_agrees_with_page_meta(self):
        """[구글 품질 1단계 2026-11-19] 구글용 sitemap.xml 에 googlebot noindex 페이지가 하나도 없고,
        noindex 가 아닌 페이지는 하나도 빠지지 않는다. sitemap-full.xml 은 전부 싣는다(IndexNow 용)."""
        loc = re.compile(r"<loc>https?://[^/]+/([^<]*)</loc>")
        google = loc.findall((self.out / "sitemap.xml").read_text(encoding="utf-8"))
        full = loc.findall((self.out / "sitemap-full.xml").read_text(encoding="utf-8"))
        self.assertTrue(set(google) < set(full))
        self.assertEqual(len(google), len(set(google)))
        gset = set(google)
        noindexed = kept = 0
        for path in full:
            p = self.out / path / "index.html"
            if not p.is_file():
                continue
            has = GOOGLEBOT in p.read_text(encoding="utf-8")
            self.assertNotEqual(has, path in gset, path)
            noindexed += has
            kept += not has
        self.assertGreater(noindexed, 0)
        self.assertGreater(kept, 0)

    def test_clause_pages(self):
        """국문 트리의 외국어 원문 조항(D)·600자 미만 조항(E)·원문뿐 조항(F)과, 영문 트리의 GRM 영문 산문 없는 조항(G)만 구글에서 뺀다."""
        import clause_text_page as ct
        seen = {"untranslated": 0, "short": 0, "bare": 0, "en_verbatim": 0, "": 0}
        views = {lg: ct.build(ct.for_lang(ct.load_sources(), lg)) for lg in ("ko", "en")}
        cites = render.clause_text_cites(self.data, views)
        # [조항 덧붙임 2026-11-27] 렌더와 같은 입력: 용어 페이지가 실제로 만들어진 용어만
        gl = render.load_glossary()
        ids = {t["id"] for t in gl if (self.out / "glossary" / t["id"] / "index.html").is_file()}
        extra = render.clause_text_extras(self.data, views, gl, ids)
        rescued = with_block = 0
        for lang, root in (("ko", self.out), ("en", self.out / "en")):
            for d, c in ct.pages(views[lang]):
                p = root / c["href"] / "index.html"
                html = p.read_text(encoding="utf-8")
                cite = cites[lang].get(c["href"])
                n_docs = (cite or {}).get("documents", 0)
                terms = ct.terms_by_href(views[lang], render.load_glossary(), lang).get(c["href"])
                # 사례 모음 링크는 페이지에 실제로 실렸는지로 본다(렌더와 같은 판정의 결과물)
                has_cases = (d["source_key"] == "cfr21"
                             and f'findings/clause/{c["number"].replace(".", "-")}/' in html)
                why = ct.google_noindex_reason(
                    d, c, lang, n_docs,
                    bare=not ct.has_grm_addition(
                        n_docs, terms, "x" if has_cases else "",
                        extra[lang]["key_terms"].get(c["href"]), extra[lang]["topic_cases"].get(c["href"]),
                        extra[lang]["counterparts"].get(c["href"])),
                    grm_prose=bool(extra[lang]["key_terms"].get(c["href"])))
                self.assertEqual(GOOGLEBOT in html, bool(why), f"{lang} {c['href']}")
                self.assertIsNone(ROBOTS_NOINDEX.search(html), c["href"])
                seen[why] += 1
                # [2단계] 인용 블록은 인용이 있는 조항에만, 사례마다 문서 링크가 실제 페이지로 간다
                self.assertEqual('class="ct-cites"' in html, bool(cite), c["href"])
                if cite:
                    with_block += 1
                    for s in cite["samples"]:
                        self.assertIn(f'findings/doc/{s["doc_slug"]}/', html)
                        self.assertTrue((root / "findings" / "doc" / s["doc_slug"] / "index.html").is_file(),
                                        f"{lang} {s['doc_slug']}")
                    if not why and ct.google_noindex_reason(d, c, lang) == "short":
                        rescued += 1
        self.assertTrue(all(seen.values()), seen)
        self.assertGreater(with_block, 0)
        self.assertGreater(rescued, 0)  # 짧은 원문이지만 인용으로 돌아온 조항이 실제로 있다

    def test_stage2_translation_and_gist_blocks(self):
        """[구글 품질 2단계 2026-11-20] 국문 참고 번역·GRM 요지가 실빌드에 실리는가(국문 트리만).
        번역된 조항은 국문 블록이 있고 '준비 중' 문구가 없다. 600자 이상이면 sitemap.xml 로 돌아온다 —
        예외는 GRM 이 덧붙인 것이 없는 조항(규칙 F "bare") 하나뿐이고, 그때는 sitemap 에 없어야 한다.
        요지는 doc_gist.view 가 넘긴 문서에만, 영문 트리에는 없다."""
        import clause_text_page as ct
        import doc_gist
        gset = set(re.findall(r"<loc>https?://[^/]+/([^<]*)</loc>",
                              (self.out / "sitemap.xml").read_text(encoding="utf-8")))
        n_ko = n_back = n_tab = 0
        # 규칙 F 판정은 test_clause_pages 와 같은 입력(렌더와 같은 함수)으로 한다
        views = {lg: ct.build(ct.for_lang(ct.load_sources(), lg)) for lg in ("ko", "en")}
        gl = render.load_glossary()
        ids = {t["id"] for t in gl if (self.out / "glossary" / t["id"] / "index.html").is_file()}
        cites = render.clause_text_cites(self.data, views)["ko"]
        extra = render.clause_text_extras(self.data, views, gl, ids)["ko"]
        terms = ct.terms_by_href(views["ko"], gl, "ko")
        for d, c in ct.pages(views["ko"]):
            if d["source"]["lang"] == "ko":
                continue
            ko = (self.out / c["href"] / "index.html").read_text(encoding="utf-8")
            en = (self.out / "en" / c["href"] / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("국문 참고 번역", en, c["href"])
            if c["ko_paras"]:
                n_ko += 1
                self.assertIn("국문 참고 번역", ko, c["href"])
                import html as _h
                # 용어 툴팁이 본문 낱말을 <a class="ct-term"> 로 감싼다 — 보존하는 것은 태그를 벗긴 본문 텍스트다.
                first = c["ko_paras"][0]
                if any(t["at"] == 0 for t in c["ko_tables"]):
                    # 첫 문단이 표가 된 조항(MHRA 개정 이력) — 번역 원문 줄을 ' | ' 로 나눈 칸이 국문 블록의
                    # 첫 표 첫 행과 하나하나 같아야 한다(화면 코드가 만든 칸이 아니라 원문 줄과 견준다).
                    row = re.search(r"<table.*?<tr[^>]*>(.*?)</tr>", ko[ko.index("국문 참고 번역"):], re.S).group(1)
                    cells = [_h.unescape(re.sub(r"<[^>]+>", "", x)).strip()
                             for x in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]
                    self.assertEqual(cells, first.split(" | "), c["href"])
                    n_tab += 1
                else:
                    self.assertIn(first, _h.unescape(re.sub(r"<[^>]+>", "", ko)), c["href"])
                self.assertNotIn("국문 번역은 준비 중", ko, c["href"])
                if len(c["text_ko"]) >= ct.GOOGLE_MIN_CHARS_KO:
                    has_cases = (d["source_key"] == "cfr21"
                                 and f'findings/clause/{c["number"].replace(".", "-")}/' in ko)
                    added = ct.has_grm_addition(
                        (cites.get(c["href"]) or {}).get("documents", 0), terms.get(c["href"]),
                        "x" if has_cases else "", extra["key_terms"].get(c["href"]),
                        extra["topic_cases"].get(c["href"]), extra["counterparts"].get(c["href"]))
                    n_back += added
                    self.assertEqual(c["href"] in gset, added, c["href"])
            else:
                self.assertNotIn("국문 참고 번역", ko, c["href"])
        self.assertGreater(n_ko, 0)
        self.assertGreater(n_tab, 0)   # 표로 시작하는 번역이 하나도 없으면 위 표 대조가 헛돈다
        self.assertGreater(n_back, 0)
        gists = doc_gist.load_outbox()
        n_gist = 0
        for d in self.data["documents"]:
            p = self.out / "findings" / "doc" / d["slug"] / "index.html"
            if not p.is_file():
                continue
            v = doc_gist.view(d, gists)
            html = p.read_text(encoding="utf-8")
            self.assertEqual('class="fd-gist"' in html, v is not None, d["slug"])
            n_gist += v is not None
            pe = self.out / "en" / "findings" / "doc" / d["slug"] / "index.html"
            if pe.is_file():
                self.assertNotIn('class="fd-gist"', pe.read_text(encoding="utf-8"), d["slug"])
        self.assertGreater(n_gist, 0)

    def test_en_firm_and_clause_trees_excluded_but_topics_and_cases_kept(self):
        """[구글 회복 조치 1] 영문 업체 페이지는 전부, 영문 조항은 GRM 영문 산문(핵심 용어)이 없으면 구글에서 뺀다.
        GRM 이 모아 쓴 영문 면(용어사전·월간 주제·사례 모음)은 그대로 색인 대상이다."""
        for p in (self.out / "en" / "findings" / "firm").glob("*/index.html"):
            self.assertIn(GOOGLEBOT, p.read_text(encoding="utf-8"), str(p))
        loc = re.compile(r"<loc>https?://[^/]+/([^<]*)</loc>")
        google = loc.findall((self.out / "sitemap.xml").read_text(encoding="utf-8"))
        allow = {f"en/findings/doc/{s}/" for s in render.load_en_search_demand()}   # K1 허용목록만 열려 있다
        self.assertEqual([x for x in google if re.fullmatch(r"en/findings/doc/[^/]+/", x)
                          and x not in allow], [])
        self.assertEqual([x for x in google if re.fullmatch(r"en/findings/firm/[^/]+/", x)], [])
        en_clause = [x for x in google if re.fullmatch(r"en/clauses/[^/]+/(?:[^/]+/)?[^/]+/", x)]
        for x in en_clause:   # 남은 영문 조항은 모두 '핵심 용어'(GRM 영문 풀이) 블록이 있다
            if "table of contents" in (self.out / x / "index.html").read_text(encoding="utf-8"):
                continue   # 문서(Part) 목차 면은 조항 페이지가 아니다
            self.assertIn("Key terms in this clause", (self.out / x / "index.html").read_text(encoding="utf-8"), x)
            # [2026-12-22] 그리고 이 조항을 직접 인용한 지적 블록이 선다(핵심 용어만으로는 남지 않는다)
            self.assertIn('class="ct-cites"', (self.out / x / "index.html").read_text(encoding="utf-8"), x)
        kept = [x for x in google if x.startswith("en/")]
        self.assertTrue(any(x.startswith("en/glossary/") for x in kept))
        self.assertTrue(any(x.startswith("en/findings/clause/") for x in kept))
        full = loc.findall((self.out / "sitemap-full.xml").read_text(encoding="utf-8"))
        self.assertTrue(any(re.fullmatch(r"en/findings/doc/[^/]+/", x) for x in full))   # 전체 목록에는 있다

    def test_hreflang_never_points_at_a_googlebot_noindexed_page(self):
        """[구글 회복 조치 3] 양방향 — noindex 페이지는 hreflang 을 내지 않고, 어느 페이지의 hreflang 짝도 noindex 가 아니다."""
        hl = re.compile(r'<link rel="alternate" hreflang="(?:ko|en|x-default)" href="https?://[^/]+/([^"]*)"')
        checked = with_hreflang = 0
        for p in sorted(self.out.rglob("index.html")):
            html = p.read_text(encoding="utf-8")
            targets = hl.findall(html)
            if GOOGLEBOT in html:
                self.assertEqual(targets, [], f"noindex 페이지가 hreflang 을 낸다: {p}")
            if not targets:
                continue
            with_hreflang += 1
            for t in set(targets):
                q = self.out / t / "index.html"
                if q.is_file():
                    checked += 1
                    self.assertNotIn(GOOGLEBOT, q.read_text(encoding="utf-8"),
                                     f"{p.relative_to(self.out)} 의 hreflang 이 noindex 페이지 {t} 를 가리킨다")
        self.assertGreater(with_hreflang, 0)
        self.assertGreater(checked, 0)

    def test_other_pages_untouched(self):
        for rel in ("index.html", "findings/index.html", "sitemap.xml"):
            p = self.out / rel
            if p.is_file():
                self.assertNotIn('name="googlebot"', p.read_text(encoding="utf-8"), rel)


if __name__ == "__main__":
    unittest.main()
