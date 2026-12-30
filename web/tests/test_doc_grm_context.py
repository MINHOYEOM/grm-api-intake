#!/usr/bin/env python3
"""문서·업체 페이지의 GRM 고유 맥락 블록 (SEO 2단계 2026-11-09).

  · 다른 업체의 비슷한 지적(findings_similar.json — findings_similar_edges RPC)
  · 이 문서가 인용한 조항(조항 페이지가 있는 21 CFR 섹션만)
  · 업체 페이지: 비슷한 지적을 받은 다른 업체

블록은 데이터가 있을 때만 서고(빈 제목 금지), 링크는 그 언어 트리에 실제로 있는 페이지로만 간다.
CI 는 `tests/test_web_doc_grm_context.py` shim 으로 순회한다. 직접:
  python web/tests/test_doc_grm_context.py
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
import shared_site_build  # noqa: E402
import findings_docs_refresh as refresh  # noqa: E402

SINGLE_FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "single"
SIM_H = {"ko": "다른 업체의 비슷한 지적", "en": "Similar findings at other companies"}
CL_H = {"ko": "이 문서가 인용한 조항", "en": "Sections cited in this document"}
FIRM_H = {"ko": "비슷한 지적을 받은 다른 업체", "en": "Other companies with similar findings"}


def _f(fid, ko="한국어 본문", orig="English body", cfr=None):
    return {"finding_id": fid, "text_ko": ko, "text_orig": orig, "cfr_refs": cfr or []}


def _d(doc_id, firm, findings, date="2024-01-01"):
    return {"document_id": doc_id, "slug": doc_id, "firm_key": firm, "firm_name": firm.upper(),
            "agency": "FDA", "published_date": date, "inspection_date": "", "findings": findings}


class SelectSimilarTest(unittest.TestCase):
    """갱신 스크립트의 문서 단위 선택 — 양방향·다른 업체·업체당 1건·점수순."""

    def setUp(self):
        self.docs = [
            _d("A", "alpha", [_f("a1"), _f("a2")]),
            _d("B", "beta", [_f("b1")]),
            _d("B2", "beta", [_f("b2")]),
            _d("C", "gamma", [_f("c1")]),
            _d("A2", "alpha", [_f("a3")]),
        ]

    def test_both_directions_other_firm_one_per_firm(self):
        edges = [("a1", "b1", 0.5), ("b2", "a2", 0.7), ("c1", "a1", 0.45),
                 ("a1", "a3", 0.9),          # 같은 업체 → 제외
                 ("a2", "c1", 0.39)]         # 하한 미만 → 제외
        out = refresh.select_similar_by_document(self.docs, edges)
        self.assertEqual(out["A"], [["a2", "B2", "b2", 0.7], ["a1", "C", "c1", 0.45]])
        self.assertEqual(out["C"], [["c1", "A", "a1", 0.45]])
        self.assertNotIn("A2", out)

    def test_unknown_finding_ignored_and_per_doc_cap(self):
        docs = [_d("X", "x", [_f("x1")])] + [_d(f"T{i}", f"t{i}", [_f(f"t{i}")]) for i in range(8)]
        edges = [("x1", f"t{i}", 0.5 + i / 100) for i in range(8)] + [("x1", "ghost", 0.99)]
        out = refresh.select_similar_by_document(docs, edges, per_doc=3)
        self.assertEqual([r[1] for r in out["X"]], ["T7", "T6", "T5"])

    def test_write_is_line_per_document_and_loadable(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grm_sim_"))
        try:
            p = tmp / "s.json"
            refresh.write_similar(p, self.docs, [("a1", "b1", 0.5), ("c1", "a1", 0.45)], "2026-11-09")
            text = p.read_text(encoding="utf-8")
            self.assertEqual(json.loads(text)["by_document"]["A"][0], ["a1", "B", "b1", 0.5])
            self.assertEqual(render.load_findings_similar(p)["C"], [["c1", "A", "a1", 0.45]])
            self.assertGreaterEqual(text.count("\n"), 4)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_fetch_validates_rows(self):
        rows = [{"finding_id": "a1", "similar_id": "b1", "score": "0.51234"}]
        got = refresh.fetch_similar_edges("u", "k", ["a1", "b1"], post=lambda ids: rows, pacing=0)
        self.assertEqual(got, [("a1", "b1", 0.5123)])
        with self.assertRaises(RuntimeError):
            refresh.fetch_similar_edges("u", "k", ["a1"], post=lambda ids: [{"finding_id": "a1"}],
                                        pacing=0)


class LoaderDegradeTest(unittest.TestCase):
    def test_missing_or_wrong_schema_is_empty(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grm_sim_"))
        try:
            self.assertEqual(render.load_findings_similar(tmp / "none.json"), {})
            bad = tmp / "bad.json"
            bad.write_text(json.dumps({"schema_version": "x", "by_document": {"A": []}}), encoding="utf-8")
            self.assertEqual(render.load_findings_similar(bad), {})
            broken = tmp / "broken.json"
            broken.write_text("{", encoding="utf-8")
            self.assertEqual(render.load_findings_similar(broken), {})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ViewTest(unittest.TestCase):
    def setUp(self):
        self.a = _d("A", "alpha", [_f("a1"), _f("a2", cfr=["21 CFR 211.192(a)"])])
        self.b = _d("B", "beta", [_f("b1", ko="비슷한 본문", orig="Similar body")])
        self.b2 = _d("B2", "beta", [_f("b2")])
        self.c = _d("C", "gamma", [_f("c1", orig="한글 원문")])      # 영어판에서 빠진다
        self.a["finding_order"] = {"a2": [4, 4]}                   # 원문 번호를 아는 지적은 하나
        self.a2 = _d("A2", "alpha", [_f("a3")])
        self.by_id = {d["document_id"]: d for d in (self.a, self.b, self.b2, self.c, self.a2)}
        self.entries = [["a2", "B", "b1", 0.7], ["a1", "B2", "b2", 0.6], ["a1", "C", "c1", 0.5],
                        ["a1", "A2", "a3", 0.9], ["a1", "GONE", "x", 0.9]]

    def test_doc_view_filters(self):
        rows = render.doc_similar_view(self.a, self.entries, self.by_id, "ko", None)
        self.assertEqual([(r["slug"], r["no"]) for r in rows], [("B", 4), ("C", None)])
        self.assertEqual(rows[0]["excerpt"], "비슷한 본문")
        en = render.doc_similar_view(self.a, self.entries, self.by_id, "en", None)
        self.assertEqual([r["slug"] for r in en], ["B"])
        self.assertEqual(en[0]["excerpt"], "Similar body")
        only_c = render.doc_similar_view(self.a, self.entries, self.by_id, "ko", {"C"})
        self.assertEqual([r["slug"] for r in only_c], ["C"])
        self.assertEqual(render.doc_similar_view(self.a, None, self.by_id), [])

    def test_excerpt_is_bounded(self):
        long = "가" * 400
        self.assertLessEqual(len(render._excerpt(long)), render.SIMILAR_EXCERPT_CHARS + 1)
        self.assertTrue(render._excerpt(long).endswith("…"))
        self.assertEqual(render._excerpt("  짧은   문장 "), "짧은 문장")

    def test_clause_view(self):
        clauses = {"211.192": {"code": "21 CFR 211.192", "slug": "211-192", "title_en": "Review",
                               "documents": 5}}
        rows = render.doc_clause_view(self.a, clauses, "ko")
        self.assertEqual(rows, [{"code": "21 CFR 211.192", "slug": "211-192", "title_en": "Review",
                                 "others": 4, "nos": [2]}])
        self.assertEqual(render.doc_clause_view(self.b, clauses, "ko"), [])
        one = {"211.192": {**clauses["211.192"], "documents": 1}}
        self.assertEqual(render.doc_clause_view(self.a, one, "ko"), [])

    def test_firm_view_aggregates(self):
        sim = {"A": self.entries, "A2": [["a3", "B", "b1", 0.8]]}
        rows = render.firm_similar_view([self.a, self.a2], sim, self.by_id, "ko", None,
                                        lambda k: k, lambda t: "beta-firm" if t["firm_key"] == "beta" else None)
        self.assertEqual([(r["name"], r["count"], r["firm_slug"]) for r in rows],
                         [("BETA", 2, "beta-firm"), ("GAMMA", 1, None)])


class StandardRefsTest(unittest.TestCase):
    """GRM 연결이 빈 문서 — 본문이 글자 그대로 적은 기준의 원문 페이지 링크(DB 행 0)."""

    @classmethod
    def setUpClass(cls):
        import clause_text_page as ctp
        cls.ctp = ctp
        src = ctp.load_sources()
        if not src:
            raise unittest.SkipTest("clauses 정본 없음")
        cls.view = ctp.build(src)
        cls.labels = ctp.href_labels(cls.view)

    def _doc(self, orig, cfr=None, src="FDA Warning Letter"):
        return {"document_id": "X", "slug": "x", "source": src,
                "findings": [{"finding_id": "f1", "text_orig": orig, "text_ko": "", "cfr_refs": cfr or []}]}

    def test_labels_are_literal_only(self):
        d = self._doc("Not compliant with Annex 1 of EU GMP. See ICH Q9 and 21 CFR 211.68(a).")
        got = self.ctp.cited_standard_labels(d)
        self.assertEqual(got, ["21 CFR 211.68", "ICH Q9", "EU GMP Annex 1"])

    def test_annex1_needs_gmp_and_not_annex_11(self):
        self.assertEqual(self.ctp.cited_standard_labels(self._doc("per Annex 1 of the contract")), [])
        self.assertEqual(self.ctp.cited_standard_labels(self._doc("EU GMP Annex 11 computerised")), [])

    def test_mfds_byl_not_linked(self):
        d = self._doc("시험실 기타 [별표 1] 제7.1호 - 자재 관리방안", src="MFDS")
        self.assertEqual(render.doc_standard_view(d, self.view, self.labels), [])

    def test_view_links_exist_and_dedup(self):
        d = self._doc("x 21 CFR 211.68 y", cfr=["21 CFR 211.68(a)", "21 CFR 211.68(b)"])
        out = render.doc_standard_view(d, self.view, self.labels)
        self.assertEqual(len(out), 1)
        self.assertIn(out[0]["href"], self.labels)
        self.assertTrue(out[0]["href"].startswith("clauses/cfr21/"))

    def test_unknown_section_makes_nothing(self):
        d = self._doc("21 CFR 9999.9 was cited", cfr=["21 CFR 9999.9"])
        self.assertEqual(render.doc_standard_view(d, self.view, self.labels), [])


class KgClauseEdgesTest(unittest.TestCase):
    """[지식그래프 빈틈 12-15] DB 조항 엣지(findings_clauses.json)를 문서 페이지 조항 블록에 합친다.
    483(표준 관찰문 → 21 CFR)·캐나다(원문 regulation → C.02.xxx)는 본문 cfr_refs 가 비어 블록이 없었다."""

    CL = {"211.42": {"code": "21 CFR 211.42", "slug": "211-42", "title_en": "Design", "documents": 3},
          "211.192": {"code": "21 CFR 211.192", "slug": "211-192", "title_en": "Review", "documents": 5}}

    def test_483_std_citation_section_shows_with_link(self):
        d = _d("fda483-1", "acme", [_f("x1"), _f("x2")])
        rows = render.doc_clause_view(d, self.CL, "ko", [["x2", "21 CFR 211.42", "21 CFR 211.42(c)(10)"],
                                                         ["x1", "21 CFR 211.42", "21 CFR 211.42(c)"],
                                                         ["x1", "21 CFR 999.1", "nope"]])
        # [2026-12-16] 조항 페이지 집계가 DB 엣지도 세므로 이 문서도 그 집계에 들어 있다 → 다른 문서 수는 3-1.
        self.assertEqual(rows, [{"code": "21 CFR 211.42", "slug": "211-42", "title_en": "Design",
                                 "others": 2, "nos": [1, 2]}])

    def test_body_and_edge_same_section_counted_once(self):
        d = _d("W", "w", [_f("w1", cfr=["21 CFR 211.192(a)"])])
        rows = render.doc_clause_view(d, self.CL, "ko", [["w1", "21 CFR 211.192", "21 CFR 211.192"]])
        self.assertEqual([(r["code"], r["others"], r["nos"]) for r in rows], [("21 CFR 211.192", 4, [1])])

    def test_hc_clause_unlinked_with_original_title(self):
        d = {**_d("hc-1", "maple", [_f("h1"), _f("h2")]), "agency": "HC"}
        kg = [["h1", "Canada C.02.015", "C.02.015 - Quality control department"],
              ["h2", "Canada C.02.015", "C.02.015 - Quality control department"],
              ["h2", "Canada C.02.007", "C.02.007 - Sanitation"]]
        rows = render.doc_clause_view(d, self.CL, "ko", kg, {"C.02.015": 4, "C.02.007": 1})
        # C.02.007 은 다른 공개 문서가 없어 빠진다(기존 규칙). 링크 없음 = slug "".
        self.assertEqual(rows, [{"code": "C.02.015", "slug": "", "title_en": "Quality control department",
                                 "others": 3, "nos": [1, 2]}])

    def test_hc_counts_follow_language_tree(self):
        a = {**_d("hc-a", "a", [_f("a1")]), "agency": "HC"}
        b = {**_d("hc-b", "b", [_f("b1", orig="한글 원문")]), "agency": "HC"}   # 영어판 본문 없음
        cl = {"hc-a": [["a1", "Canada C.02.015", "C.02.015 - QC"]],
              "hc-b": [["b1", "Canada C.02.015", "C.02.015 - QC"]]}
        self.assertEqual(render.hc_clause_doc_counts([a, b], cl, "ko"), {"C.02.015": 2})
        self.assertEqual(render.hc_clause_doc_counts([a, b], cl, "en"), {"C.02.015": 1})
        self.assertEqual(render.hc_clause_doc_counts([a, b], cl, "ko", {"hc-a"}), {"C.02.015": 1})

    def test_loader_degrades(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grm_cl_"))
        try:
            self.assertEqual(render.load_findings_clauses(tmp / "none.json"), {})
            bad = tmp / "bad.json"
            bad.write_text(json.dumps({"schema_version": "x", "by_document": {"A": []}}), encoding="utf-8")
            self.assertEqual(render.load_findings_clauses(bad), {})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_committed_file_loads(self):
        self.assertIsInstance(render.load_findings_clauses(), dict)

    def test_refresh_filters_keys_and_writes_loadable(self):
        docs = [_d("D1", "x", [_f("f1"), _f("f2")]), _d("D2", "y", [_f("f3")])]
        rows = [{"finding_id": "f1", "citation_key": "21 CFR 211.42", "raw_ref": "21 CFR 211.42(c)"},
                {"finding_id": "f2", "citation_key": "Canada C.02.015", "raw_ref": "C.02.015 - QC"},
                {"finding_id": "f2", "citation_key": "21 USC 353", "raw_ref": "section 503"},     # 화면 밖 키
                {"finding_id": "f3", "citation_key": "21 CFR Part 211", "raw_ref": "Part 211"},  # 섹션 아님
                {"finding_id": "zz", "citation_key": "21 CFR 211.42", "raw_ref": ""}]           # 문서 밖 지적
        edges = refresh.fetch_clause_edges("u", "k", ["f1", "f2", "f3"], post=lambda chunk: rows, pacing=0)
        self.assertEqual(len(edges), 3)
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grm_cl_"))
        try:
            path = tmp / "c.json"
            self.assertEqual(refresh.write_clauses(path, docs, edges, "2026-12-15"), 1)
            self.assertEqual(render.load_findings_clauses(path),
                             {"D1": [["f1", "21 CFR 211.42", "21 CFR 211.42(c)"],
                                     ["f2", "Canada C.02.015", "C.02.015 - QC"]]})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_other_findings_round_trip(self):
        """자기 페이지가 없는 공개 문서의 지적 — 조항이 있는 것만, 원문은 자르지 않고 싣는다."""
        raw = [{"document_id": "S1", "source": "FDA 483", "published_date": "2026-01-02", "findings": [
                    {"finding_id": "s1", "finding_text_ko": "국문", "finding_text": "Original. " * 300, "cfr_refs": []},
                    {"finding_id": "s2", "finding_text_ko": "국문", "finding_text": "No clause."}]},
               {"document_id": "S2", "source": "MFDS", "published_date": "2026-01-03", "findings": [
                    {"finding_id": "s3", "finding_text_ko": "", "finding_text": "기록을 남길 것", "finding_language": "KO"},
                    {"finding_id": "s4", "finding_text_ko": "", "finding_text": "Not translated."}]}]
        others = refresh.other_finding_rows(raw)
        self.assertEqual([r["finding_id"] for r in others], ["s1", "s2", "s3"])     # 국문 본문이 없는 지적은 없다
        rule = "의약품 등의 안전에 관한 규칙 별표1 제7.1호"
        edges = [("f1", "21 CFR 211.42", ""), ("s1", "21 CFR 211.42", "21 CFR 211.42(c)"), ("s3", rule, rule)]
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grm_cl_"))
        try:
            path = tmp / "c.json"
            self.assertEqual(refresh.write_clauses(path, [_d("D1", "x", [_f("f1")])], edges, "2026-12-30", others), 1)
            self.assertEqual(render.load_findings_clauses(path), {"D1": [["f1", "21 CFR 211.42", ""]]})
            got = render.load_other_clause_findings(path)
            self.assertEqual([(r["finding_id"], r["clauses"]) for r in got],
                             [("s1", [["21 CFR 211.42", "21 CFR 211.42(c)"]]), ("s3", [[rule, rule]])])
            self.assertEqual(got[0]["text_orig"], ("Original. " * 300).strip())
            self.assertNotIn("text_orig", got[1])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_fetch_rejects_bad_rows(self):
        with self.assertRaises(RuntimeError):
            refresh.fetch_clause_edges("u", "k", ["f1"], post=lambda chunk: {"x": 1}, pacing=0)
        with self.assertRaises(RuntimeError):
            refresh.fetch_clause_edges("u", "k", ["f1"], post=lambda chunk: [{"finding_id": 1}], pacing=0)


class ClausePeersTest(unittest.TestCase):
    """[시안 2 2026-12-20] 문서 위쪽 '같은 조항, 다른 회사' — 조항 페이지 표본에서 다른 업체만, 그 언어 트리 문서만."""

    def _sample(self, slug, did, firm, date):
        return {"doc_slug": slug, "document_id": did, "firm_name": firm, "published_date": date}

    def test_other_firms_recent_first_and_capped(self):
        doc = {"slug": "me", "firm_key": "acme"}
        docs_by_id = {"a": {"firm_key": "acme"}, "b": {"firm_key": "beta"}, "c": {"firm_key": "gamma"},
                      "d": {"firm_key": "beta"}, "e": {"firm_key": "delta"}}
        view = {"slug": "211-192", "samples": [
            self._sample("me", "me", "Acme", "2026-12-01"),          # 자기 자신
            self._sample("a1", "a", "Acme Ltd", "2026-11-30"),       # 같은 업체(정규화 키)
            self._sample("b1", "b", "Beta", "2026-10-01"),
            self._sample("d1", "d", "Beta Inc", "2026-11-01"),        # 같은 업체 두 번째 — 최근 것 하나만
            self._sample("c1", "c", "Gamma", "2026-09-01"),
            self._sample("e1", "e", "Delta", "2026-12-02")]}         # 그 언어 트리에 없는 문서
        cited = [{"code": "21 CFR 211.192", "slug": "211-192", "title_en": "Production record review"},
                 {"code": "21 CFR 211.68", "slug": "", "title_en": ""}]   # 조항 페이지 없음 → 건너뜀
        out = render.doc_clause_peers(doc, cited, {"211-192": view}, docs_by_id,
                                      {"me", "a1", "b1", "c1", "d1"})
        self.assertEqual(len(out), 1)
        self.assertEqual([p["slug"] for p in out[0]["peers"]], ["d1", "c1"])
        self.assertEqual(len(out[0]["peers"]), render.DOC_PEERS_PER_CLAUSE)

    def test_empty_when_no_peers(self):
        self.assertEqual(render.doc_clause_peers({"slug": "x"}, [], {}, {}, None), [])


class RenderedPagesTest(unittest.TestCase):
    """실제 정본으로 짓고, 블록 유무가 뷰와 일치하는지·링크가 실재하는지 전수 대조."""

    @classmethod
    def setUpClass(cls):
        cls.data = render.load_findings_docs()
        cls.sim = render.load_findings_similar()
        if not cls.data or not cls.sim:
            raise unittest.SkipTest("findings_docs.json / findings_similar.json 미존재")
        cls._tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_ctx_"))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, ignore_errors=True)
        cls.out = cls._tmp / "site"
        # 같은 입력의 사이트를 프로세스당 한 번만 짓고 새 복사본을 받는다(shared_site_build 참조).
        shared_site_build.build_single_shared(cls.out, doc_pages=True)

    _HREF = re.compile(r'href="([^"#?]+)/?(?:#([^"]*))?"')

    def _section(self, html, heading):
        i = html.find(f">{heading}</h2>")
        if i < 0:
            return None
        return html[i:html.find("</section>", i)]

    def _resolve(self, page: pathlib.Path, href: str) -> pathlib.Path:
        target = (page.parent / href).resolve()
        return target / "index.html" if target.suffix != ".html" else target

    def _check_tree(self, lang, root):
        docs = [d for d in self.data["documents"]
                if lang == "ko" or render.doc_is_english(d)]
        seen_sim = seen_cl = seen_none = 0
        for d in docs:
            p = root / "findings" / "doc" / d["slug"] / "index.html"
            if not p.is_file():
                continue
            html = p.read_text(encoding="utf-8")
            for key, heading in (("sim", SIM_H[lang]), ("cl", CL_H[lang])):
                sec = self._section(html, heading)
                if sec is None:
                    continue
                items = re.findall(r"<li>", sec)
                self.assertTrue(items, f"빈 블록 {lang} {d['slug']} {key}")
                for href, anchor in self._HREF.findall(sec):
                    tgt = self._resolve(p, href)
                    self.assertTrue(tgt.is_file(), f"{lang} {d['slug']} → {href}")
                    if anchor:
                        self.assertIn(f'id="{anchor}"', tgt.read_text(encoding="utf-8"))
                if key == "sim":
                    seen_sim += 1
                else:
                    seen_cl += 1
            if SIM_H[lang] not in html and CL_H[lang] not in html:
                seen_none += 1
        self.assertGreater(seen_sim, 0)
        self.assertGreater(seen_cl, 0)
        self.assertGreater(seen_none, 0)   # 데이터가 없는 문서는 블록이 없다

    def test_ko_doc_pages(self):
        self._check_tree("ko", self.out)

    def test_en_doc_pages_no_korean_in_block(self):
        self._check_tree("en", self.out / "en")
        for p in list((self.out / "en" / "findings" / "doc").glob("*/index.html"))[:400]:
            sec = self._section(p.read_text(encoding="utf-8"), SIM_H["en"])
            if sec:
                body = re.sub(r"<[^>]+>", "", sec)
                self.assertIsNone(re.search(r"[가-힣]", body), str(p))

    def test_en_483_details_are_static_ko_stays_runtime(self):
        """[영문 483 정적 상세 2026-12-14] 영문 483 문서는 '구체 내용'이 HTML 에 있고(무절단 원문에서
        바닥글만 걷은 값), 국문 페이지는 종전대로 런타임이 붙인다(정적 상세 0)."""
        import html as _h
        details = render.load_findings_detail_en()
        if not details:
            self.skipTest("findings_detail_en.json 미존재")
        partial = render.load_partial_detail_ids()
        seen = 0
        orders = render.finding_order.load()
        for d in self.data["documents"]:
            if d.get("source") != "FDA 483" or not render.doc_is_english(d):
                continue
            # [원문 번호 2026-12-29] 화면은 원문 차례다 — 상세도 같은 순서로 짝지어야 한다.
            d = {**d, "finding_order": orders.get(d["document_id"])}
            d["findings"] = render.finding_order.in_order(d, d["findings"])
            en = self.out / "en" / "findings" / "doc" / d["slug"] / "index.html"
            ko = self.out / "findings" / "doc" / d["slug"] / "index.html"
            if not en.is_file():
                continue
            html = en.read_text(encoding="utf-8")
            want = [v for v in (render.doc_static_details(d, details, partial) or []) if v]
            got = re.findall(r'<details class="fd-detail"(?: open)?><summary>[^<]*</summary><p>(.*?)</p>', html, re.S)
            self.assertEqual([_h.unescape(g) for g in got], [v["text"] for v in want], d["slug"])
            # [2026-12-28] 펼쳐진 것은 첫 지적의 상세뿐 — 첫 지적에 상세가 없으면 하나도 펼치지 않는다.
            every = render.doc_static_details(d, details, partial) or []
            first = bool(every and every[0])
            self.assertEqual(html.count('<details class="fd-detail" open>'), int(first), d["slug"])
            if first:
                card = html.split('<article class="fd-item"', 2)[1].split("</article>", 1)[0]
                self.assertIn('<details class="fd-detail" open>', card, d["slug"])
            if ko.is_file():
                self.assertNotIn('<details class="fd-detail"', ko.read_text(encoding="utf-8"))
            seen += bool(want)
        self.assertGreater(seen, 1000)

    def test_firm_pages_links_resolve(self):
        seen = 0
        for lang, root in (("ko", self.out), ("en", self.out / "en")):
            for p in (root / "findings" / "firm").glob("*/index.html"):
                sec = self._section(p.read_text(encoding="utf-8"), FIRM_H[lang])
                if sec is None:
                    continue
                seen += 1
                hrefs = self._HREF.findall(sec)
                self.assertTrue(hrefs, str(p))
                for href, _a in hrefs:
                    self.assertTrue(self._resolve(p, href).is_file(), f"{p} → {href}")
        self.assertGreater(seen, 0)


if __name__ == "__main__":
    unittest.main()
