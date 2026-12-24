"""/clauses/ 트리 뷰·근거 조항 해석기(web/clause_text_page.py) — 커밋 정본으로 돈다(네트워크 0)."""
from __future__ import annotations
import re

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))

import clause_text_page as ct  # noqa: E402


class ClauseTextView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = ct.build(ct.load_sources())

    def test_paths_cover_every_text_clause_and_no_heading_only(self):
        paths = ct.tree_paths(self.view)
        self.assertIn("clauses/", paths)
        self.assertIn("clauses/cfr21/211/211-192/", paths)
        self.assertIn("clauses/eu-gmp/annex1/8-123/", paths)
        self.assertIn("clauses/ich/q10/2-7/", paths)
        n_pages = sum(1 for _ in ct.pages(self.view))
        self.assertEqual(n_pages, self.view["total"])
        # 소제목뿐인 번호(Q7 2.1 Principles)는 페이지가 없다 — 빈 페이지 금지.
        self.assertNotIn("clauses/ich/q7/2-1/", paths)

    def test_text_is_not_truncated(self):
        for _d, c in ct.pages(self.view):
            self.assertEqual(sum(len(p) for p in c["paras"]) + 2 * (len(c["paras"]) - 1), c["chars"],
                             c["id"])

    def test_ref_href_resolves_only_when_certain(self):
        h = lambda lab: ct.ref_href(self.view, lab)  # noqa: E731
        self.assertEqual(h("21 CFR 211.192"), "clauses/cfr21/211/211-192/")
        self.assertEqual(h("21 CFR 211.42(c)(10)"), "clauses/cfr21/211/211-42/")
        self.assertEqual(h("21 CFR Part 211"), "clauses/cfr21/211/")
        self.assertEqual(h("21 CFR 211.160–211.194"), "")
        # 세 자리가 아닌 Part(1271·4)도 같은 규칙으로 잇는다.
        self.assertEqual(h("21 CFR 1271.150(c)"), "clauses/cfr21/1271/1271-150/")
        self.assertEqual(h("21 CFR 4.4"), "clauses/cfr21/4/4-4/")
        self.assertEqual(h("21 CFR Part 212"), "clauses/cfr21/212/")
        self.assertEqual(h("ICH Q10 §2.7"), "clauses/ich/q10/2-7/")
        self.assertEqual(h("ICH Q9(R1) §4.4"), "clauses/ich/q9/4-4/")
        self.assertEqual(h("ICH Q7 §§7–11"), "clauses/ich/q7/#c-7")
        self.assertEqual(h("EU GMP Part I Chapter 1 §1.12"), "clauses/eu-gmp/ch1/1-12/")
        self.assertEqual(h("EU GMP Part I Chapter 4"), "clauses/eu-gmp/ch4/")
        self.assertEqual(h("EU GMP Annex 1 §§4.1–4.32"), "clauses/eu-gmp/annex1/#c-4-1")
        self.assertEqual(h("EU GMP Annex 11 §4"), "clauses/eu-gmp/annex11/#c-4")
        self.assertEqual(h("EU GMP Annex 15"), "clauses/eu-gmp/annex15/")
        self.assertEqual(h("EU GMP Annex 16"), "clauses/eu-gmp/annex16/")
        # 부속서 라벨은 실제 생성되는 페이지로 정해진다: 페이지가 있으면 모두 이어지고, 없으면 "".
        paths = ct.tree_paths(self.view)
        have = sorted({m.group(1) for p in paths
                       if (m := re.fullmatch(r"clauses/eu-gmp/annex(\d+)/", p))}, key=int)
        self.assertGreater(len(have), 3, "부속서 문서 페이지를 못 찾았다 — 추출이 깨졌나?")
        for n in have:
            self.assertEqual(h(f"EU GMP Annex {n}"), f"clauses/eu-gmp/annex{n}/",
                             f"Annex {n} 페이지가 있는데 라벨이 이어지지 않는다")
        missing = [n for n in range(1, 40) if str(n) not in have]
        self.assertTrue(missing)
        self.assertEqual(h(f"EU GMP Annex {missing[0]}"), "")
        self.assertEqual(h(f"EU GMP Annex {missing[-1]} §1"), "")
        for lbl in ("EU GMP Annex 11 §4", "EU GMP Annex 15 §10"):
            self.assertIn(h(lbl).split("#")[0], paths)
        self.assertEqual(h("PIC/S PI 041-1"), "")

    def test_mfds_is_korean_tree_only(self):
        """식약처 고시(국문 원문)는 국문 뷰에만 — 영문 뷰·경로에는 없다."""
        ko = ct.tree_paths(self.view)
        en_view = ct.build(ct.for_lang(ct.load_sources(), "en"))
        en = ct.tree_paths(en_view)
        self.assertIn("clauses/mfds-gmp/rule/1/", ko)
        self.assertIn("clauses/mfds-gmp/byl1/", ko)
        self.assertIn("clauses/mfds-gmp/byl2-2/", ko)
        self.assertFalse({p for p in en if p.startswith("clauses/mfds-gmp/")})
        self.assertEqual(ko - en, {p for p in ko if p.startswith("clauses/mfds-gmp/")})
        self.assertEqual([s["key"] for s in self.view["sources"]][0], "mfds_gmp")
        self.assertEqual(self.view["sources"][0]["lang"], "ko")
        self.assertNotIn("mfds_gmp", [s["key"] for s in en_view["sources"]])

    def test_mfds_ref_href(self):
        h = lambda lab: ct.ref_href(self.view, lab)  # noqa: E731
        self.assertEqual(h("의약품 제조 및 품질관리에 관한 규정 [별표 1]"), "clauses/mfds-gmp/byl1/")
        self.assertEqual(h("의약품 제조 및 품질관리에 관한 규정 [별표 2의2]"), "clauses/mfds-gmp/byl2-2/")
        self.assertEqual(h("의약품 제조 및 품질관리에 관한 규정 제2조의2"), "clauses/mfds-gmp/rule/2-2/")
        self.assertEqual(h("의약품 제조 및 품질관리에 관한 규정 [별표 99]"), "")
        self.assertEqual(h("의약품 등의 안전에 관한 규칙 [별표 1]"), "")
        en_view = ct.build(ct.for_lang(ct.load_sources(), "en"))
        self.assertEqual(ct.ref_href(en_view, "의약품 제조 및 품질관리에 관한 규정 [별표 1]"), "")

    def test_resolved_targets_exist(self):
        paths = ct.tree_paths(self.view)
        for lab in ("21 CFR 211.192", "ICH Q7 Glossary", "EU GMP Annex 1 §8.123", "ICH Q10 §§1.5–1.8"):
            href = ct.ref_href(self.view, lab)
            self.assertTrue(href, lab)
            self.assertIn(href.split("#")[0], paths, lab)


class ClauseTableScreen(unittest.TestCase):
    """별표 본문 속 표를 화면에서도 표로(2026-12-23)."""

    @classmethod
    def setUpClass(cls):
        import render
        cls.r = render
        cls.view = ct.build(ct.load_sources())

    def _html(self, doc, number):
        import re
        d = self.view["index"][("mfds_gmp", doc)]
        c = next(c for c in d["clauses"] if c["number"] == number)
        rows = self.r.clause_place_tables(self.r.clause_para_rows(c["paras"]), c["paras"], c["tables"])
        html = self.r._make_env("ko").get_template("clause_text.html").render(
            doc=d, clause=c, source_rows=rows, ko_rows=[], rel_root="../../../../", lang="ko", page_title="x",
            description="x", terms=[], key_terms=[], topic_cases=[], topic_links=[], agency_labels={},
            clause_asset_versions={})
        return re.sub(r"\s+", " ", html), rows

    def test_only_the_unit_becomes_cubic(self):
        """'/m[3]' 만 m³ 다. 낱말 뒤의 '[3]' 은 각주 번호라 그대로 둔다."""
        cells = ["CFU /m[3]", "maximum/ m[3] <a>", "90 mm[3]", "form[3]", "m[3]"]
        row, = self.r.clause_place_tables([{"body": ""}], [""], [{"at": 0, "rows": [[{"t": "h"}], *[[{"t": c}, {"t": ""}] for c in cells]]}])
        self.assertEqual([str(r[0]["t"]) for r in row["table"][1:]],
                         ["CFU /m<sup>3</sup>", "maximum/ m<sup>3</sup> &lt;a&gt;", "90 mm[3]", "form[3]", "m[3]"])

    def test_annex2_front_table_is_shown_as_a_table(self):
        """Annex 2 표지의 표 1 — 표로 보이고 뭉친 글은 없다. 표가 없는 문서의 표지는 전과 같다."""
        tpl = self.r._make_env("ko").get_template("clauses_doc.html")
        show = lambda key: tpl.render(doc=self.r.clause_front_rows(self.view["index"][("eu_gmp", key)]), rel_root="../../../",  # noqa: E731
                                      lang="ko", page_title="x", description="x", guideline_links=[])
        html = show("annex2")
        self.assertEqual((html.count("<table>"), html.count('<td class="gray"')), (1, 26))
        self.assertIn('<th colspan="4" data-find-block>Application of this guide to manufacturing steps shown in grey</th>', html)
        self.assertIn("<td data-find-block>Growing, harvesting[9]</td>", html)
        self.assertEqual(html.count("Increasing GMP requirements"), 1)
        self.assertIn("<p>See Glossary for explanation of acronyms.</p>", html)
        self.assertNotIn("Example product | ", html)
        self.assertNotIn("ct-tbl", show("annex15"))

    def test_annex1_table_shows_the_same_limits_in_both_languages(self):
        """EU Annex 1 표 1 — 원문·국문 둘 다 표로, 단위는 m³ 로, 뭉친 줄은 화면에 없다."""
        import re
        d = self.view["index"][("eu_gmp", "annex1")]
        c = next(c for c in d["clauses"] if c["number"] == "4.27")
        place = self.r.clause_place_tables
        html = re.sub(r"\s+", " ", self.r._make_env("ko").get_template("clause_text.html").render(
            doc=d, clause=c, source_rows=place(self.r.clause_para_rows(c["paras"]), c["paras"], c["tables"]),
            ko_rows=place(self.r.clause_para_rows(c["ko_paras"]), c["ko_paras"], c["ko_tables"]),
            rel_root="../../../../", lang="ko", page_title="x", description="x", terms=[], key_terms=[],
            topic_cases=[], topic_links=[], agency_labels={}, clause_asset_versions={}))
        self.assertEqual(html.count("<table>"), 2)
        for cells in (("D", "3 520 000", "Not predetermined (b)", "29 300", "Not predetermined (b)"),
                      ("D", "3 520 000", "사전 결정되지 않음 (b)", "29 300", "사전 결정되지 않음 (b)"),
                      ("B", "3 520", "352 000", "Not specified (a)", "2 930"),
                      ("B", "3 520", "352 000", "지정 안 됨 (a)", "2 930")):
            self.assertIn("".join('<td data-find-block>%s</td>' % (   # 자릿수를 나눈 수는 줄이 끊기지 않는다
                f'<span class="ct-nb">{x}</span>' if " " in x and x[0].isdigit() else x) for x in cells), html)
        self.assertEqual(html.count("µm/m<sup>3</sup></th>"), 4)
        self.assertNotIn("m[3]", html)
        self.assertNotIn("3 520 | ", html)
        c = next(c for c in d["clauses"] if c["number"] == "8.10")
        for paras, tables in ((c["paras"], c["tables"]), (c["ko_paras"], c["ko_tables"])):
            t = next(r for r in place(self.r.clause_para_rows(paras), paras, tables) if r.get("table"))
            self.assertEqual((t["head"], len(t["table"])), (0, 4))      # A등급 행을 머리로 세우지 않는다

    def test_limits_table_reads_as_a_table(self):
        html, rows = self._html("byl1", "9.4")
        self.assertIn("<tr><td data-find-block>C</td><td data-find-block>100</td><td data-find-block>50</td>"
                      "<td data-find-block>25</td><td data-find-block>-</td></tr>", html)
        self.assertNotIn("C | 100", html)          # 글로 뭉친 줄이 화면에 남지 않는다
        self.assertEqual(html.count("<table>"), 1)
        # '주1)' 설명은 표 밖 글 — 휴대폰에서 표를 옆으로 밀지 않아도 읽힌다. 하나도 빠지지 않는다.
        for head in ("주1) A등급 및", "주2) 표면균", "주3) A등급에서", "참조1) 상기", "참조2) 문서"):
            self.assertIn(f'<p class="ct-tbl-n" data-find-block>{head}', html)
        self.assertNotIn("각주·출처 표기", html)

    def test_multi_row_heads(self):
        for number in ("4.2", "9.3"):              # 합친 머리 · 합치지 않고 비워 둔 머리
            _html, rows = self._html("byl1", number)
            self.assertEqual(next(r for r in rows if r.get("table"))["head"], 3, number)

    def test_shaded_cells_and_arrow_text(self):
        html, _ = self._html("byl2", "1")
        self.assertIn('class="gray" data-find-block>분리 및 정제', html)
        self.assertEqual(html.count("의약품 제조 및 품질관리 기준 요건 상승"), 1)
        self.assertIn('class="ct-tbl-f" data-find-block>의약품 제조 및 품질관리 기준 요건 상승', html)
        html, _ = self._html("byl2-2", "2")
        self.assertIn('class="hatch" data-find-block>플라스미드 제조', html)
        html, _ = self._html("byl5", "1")          # 색만 있고 글이 없는 칸은 화면 낭독기에도 전한다
        self.assertIn('<span class="ct-sr">색칠된 칸</span>', html)

    # ── 칸이 ' | ' 로 이어진 가이던스 표(FDA·MHRA) ──
    PIPE = {("fda_guidance", "quality-systems", "IV.A.5"): (6, 2), ("fda_guidance", "quality-systems", "IV.B.3"): (4, 2),
            ("fda_guidance", "quality-systems", "IV.B.4"): (2, 2), ("fda_guidance", "quality-systems", "IV.C.4"): (5, 2),
            ("fda_guidance", "quality-systems", "IV.D.6"): (7, 2), ("fda_guidance", "aseptic-processing", "IV"): (5, 5),
            ("mhra_guidance", "gxp-data-integrity", "Revision History"): (2, 3)}

    def _pipe(self):
        # 원본 파일에서 칸을 읽어 둔 표(별표·Annex 1, 문단 수 n 이 없다)는 다른 시험이 본다. 표가 안 된 ' | ' 문단은 여기 남아 걸린다.
        return {(d["source_key"], d["key"], c["number"]): c for d, c in ct.pages(self.view)
                if any(" | " in p for p in c["paras"]) and not (c["tables"] and all("n" not in t for t in c["tables"]))}

    def test_every_pipe_paragraph_becomes_a_table(self):
        got = {}
        for k, c in self._pipe().items():
            self.assertEqual(len(c["tables"]), 1, k)
            got[k] = (len(c["tables"][0]["rows"]), len(c["tables"][0]["rows"][0]))
            self.assertEqual(len(c["ko_tables"]), 1, k)     # 국문 번역도 같은 자리에 같은 표
            for paras, tables in ((c["paras"], c["tables"]), (c["ko_paras"], c["ko_tables"])):
                rows = self.r.clause_place_tables(self.r.clause_para_rows(paras), paras, tables)
                self.assertFalse([r for r in rows if " | " in str(r.get("body", ""))], k)
                self.assertEqual(len(rows), len(paras) - tables[0]["n"] + 1, k)
        self.assertEqual(got, self.PIPE)

    def test_pipe_table_keeps_every_letter(self):
        """표의 칸을 도로 이으면 저장된 글과 한 자도 다르지 않다(머리가 되풀이되는 표는 머리를 붙여서)."""
        for k, c in self._pipe().items():
            for paras, tables in ((c["paras"], c["tables"]), (c["ko_paras"], c["ko_tables"])):
                t = tables[0]
                rows, src = [[x["t"] for x in r] for r in t["rows"]], paras[t["at"]:t["at"] + t["n"]]
                if len(rows) == len(src) + 1:
                    rows = [[f"{h}: {x}" for h, x in zip(rows[0], r) if x] for r in rows[1:]]
                self.assertEqual([" | ".join(r) for r in rows], src, k)

    def test_row_with_an_empty_second_cell_stays_in_the_table(self):
        c = self._pipe()[("fda_guidance", "quality-systems", "IV.D.6")]
        self.assertEqual([x["t"] for x in c["tables"][0]["rows"][3]], ["3. Risk Assessment", ""])

    # ── 각주 표시는 위첨자로(글자는 그대로) ──
    def test_note_marks_are_superscript(self):
        import re
        c = self._pipe()[("fda_guidance", "aseptic-processing", "IV")]
        for paras, tables, want in (
                (c["paras"], c["tables"], ["a", "b", "c", "c,d", "e", "e"]),
                (c["ko_paras"], c["ko_tables"], ["a", "b", "c", "c,d", "e", "e"])):
            rows = self.r.clause_place_tables(self.r.clause_para_rows(paras), paras, tables)
            i = next(i for i, r in enumerate(rows) if r.get("table"))
            cells = [str(x["t"]) for r in rows[i]["table"] for x in r]
            shown = " ".join([str(rows[i - 1]["body"]), *cells])
            self.assertEqual(re.findall(r"<sup>(.*?)</sup>", shown), want)
            self.assertIn("1<sup>e</sup>", cells)
            self.assertTrue(any("/m³" in x and "³</sup>" not in x for x in cells))      # 단위는 그대로
            raw = [x["t"] for r in tables[0]["rows"] for x in r]
            self.assertEqual([self.r.Markup(x).striptags() for x in cells], [" ".join(x.split()) for x in raw])

    def test_korean_note_marks_are_superscript(self):
        html, _ = self._html("byl1", "9.4")
        for s in ("CFU/4hours<sup>주1)</sup>", "CFU/plate<sup>주2)</sup>", "No growth)<sup>주3)</sup>"):
            self.assertIn(s, html)
        self.assertIn('data-find-block>주1) A등급 및', html)       # 각주 글 자신의 머리는 그대로
        html, _ = self._html("byl5", "1")                          # 각주가 표 밖 문단에 있는 표
        self.assertIn("기준 적용<sup>주1)</sup>", html)

    def test_only_real_note_letters_are_raised(self):
        sup, words = self.r.clause_sup_marks, {"levels", "grades", "grade", "active"}
        ab = set("abcde")
        for text, want in (("Action Levelsc,d (diam. 90mm)", "Action Levels<sup>c,d</sup> (diam. 90mm)"),
                           ("Grade", "Grade"), ("Active", "Active"), ("Plate", "Plate"), ("cfu/m³", "cfu/m³"),
                           ("particles/ft³", "particles/ft³"), ("5f", "5f"), ("1e", "1<sup>e</sup>"),
                           ("수준c(cfu/m³)", "수준<sup>c</sup>(cfu/m³)"), ("a<b", "a&lt;b"),
                           ("기준주1)", "기준주1)")):
            self.assertEqual(str(sup(text, ab, words)), want)
        self.assertEqual(self.r.clause_note_marks(["본문", "a- 설명"], []), set())   # 표 바로 아래 각주만
        self.assertEqual(self.r.clause_note_marks(["a- 가", "c- 나"], ["주1) 다"]), {"a", "주1)"})

    def test_uneven_pipes_are_left_as_text(self):
        self.assertEqual(ct.pipe_tables(["a | b | c", "d | e"]), [])
        self.assertEqual(ct.pipe_tables(["본문", "a | b"]), [])
        self.assertEqual([(t["at"], t["n"]) for t in ct.pipe_tables(["글", "a | b", "c | d", "끝"])], [(1, 2)])

    def test_translation_with_another_shape_stays_text(self):
        src = [{"source": {"key": "mhra_guidance", "lang": "en"},
                "docs": [{"key": "x", "code": "X", "url": "u"}],
                "clauses": [{"id": "x/1", "doc": "x", "number": "1", "slug": "1", "code": "X 1", "text": "a | b\n\nc | d",
                             "text_ko": "가 | 나 | 다\n\n라 | 마 | 바"}]}]
        c = ct.build(src)["index"][("mhra_guidance", "x")]["clauses"][0]
        self.assertEqual((len(c["tables"]), c["ko_tables"]), (1, []))

    def test_pages_without_tables_carry_no_table_style(self):
        html, _ = self._html("byl1", "2")
        self.assertNotIn("ct-tbl", html)


if __name__ == "__main__":
    unittest.main()
