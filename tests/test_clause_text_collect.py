"""조항 원문 수집기(clause_text_collect) — 파서 순수 함수 + 커밋된 정적 데이터 불변식.

PDF·네트워크 없이 돈다(파서는 줄/문단 목록만 받는다)."""
from __future__ import annotations

import json
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import clause_text_collect as m  # noqa: E402

DATA = ROOT / "web" / "data" / "clauses"


def P(text: str, small: bool = False):
    return (text, m.Line(0, 0, 0, 0, 11, text), small)


class EcfrParse(unittest.TestCase):
    XML = """<DIV5 N="211" TYPE="PART"><HEAD>PART 211</HEAD>
<DIV6 N="J" TYPE="SUBPART"><HEAD>Subpart J&#x2014;Records and Reports</HEAD>
<DIV8 N="211.192" TYPE="SECTION"><HEAD>&#xA7; 211.192 Production record review.</HEAD>
<P>All drug product <E T="03">production</E> records shall be reviewed.</P>
<P>(a) Second paragraph.</P>
<CITA>[43 FR 45077, Sept. 29, 1978]</CITA></DIV8>
<DIV8 N="211.193" TYPE="SECTION"><HEAD>&#xA7; 211.193 [Reserved]</HEAD></DIV8>
</DIV6></DIV5>"""

    def test_section_text_title_path_notes(self):
        secs = m.parse_ecfr_part(self.XML, "211")
        s = secs[0]
        self.assertEqual(s["number"], "211.192")
        self.assertEqual(s["title"], "Production record review.")
        self.assertEqual(s["text"], "All drug product production records shall be reviewed.\n\n"
                                    "(a) Second paragraph.")
        self.assertEqual(s["path"], ["21 CFR Part 211", "Subpart J—Records and Reports"])
        self.assertEqual(s["notes"], ["[43 FR 45077, Sept. 29, 1978]"])
        self.assertTrue(secs[1]["reserved"])

    def test_amendment_link_notice_goes_to_notes_not_text(self):
        """[12-23] eCFR 이 조문 앞에 붙이는 개정 예고 문구는 조문이 아니다 — 본문에서 빼되 주석에 남긴다."""
        note = "Link to an amendment published at 91 FR 60004, Sept. 22, 2026."
        body = "The amendment published at 91 FR 60004 applies to this part."
        xml = (f'<DIV5 N="601" TYPE="PART"><DIV8 N="601.31" TYPE="SECTION"><HEAD>&#xA7; 601.31 Definition.</HEAD>'
               f'<P>{note}</P><P>{body}</P><CITA>[64 FR 26668]</CITA></DIV8></DIV5>')
        s = m.parse_ecfr_part(xml, "601")[0]
        self.assertEqual(s["text"], body)
        self.assertEqual(s["notes"], ["[64 FR 26668]", note])

    def test_shipped_cfr_text_has_no_amendment_link_notice(self):
        import json
        path = Path(m.__file__).parent / "web" / "data" / "clauses" / "cfr21.json"
        rows = json.loads(path.read_text(encoding="utf-8"))["clauses"]
        self.assertEqual([c["id"] for c in rows if "Link to an amendment" in c["text"]], [])

    def test_html_table_keeps_the_empty_cell(self):
        xml = """<DIV5 N="600" TYPE="PART"><HEAD>PART 600</HEAD>
<DIV8 N="600.15" TYPE="SECTION"><HEAD>&#xA7; 600.15 Temperatures during shipment.</HEAD>
<P>(a) Products.</P>
<DIV><DIV class="gpotbl_div"><TABLE><THEAD>
<TR>
<TH>Product</TH>
<TH>Temperature</TH>
</TR></THEAD><TBODY>
<TR>
<TD>Plasma</TD>
<TD></TD>
<TD>-18 C</TD>
</TR></TBODY></TABLE></DIV></DIV></DIV8></DIV5>"""
        s = m.parse_ecfr_part(xml, "600")[0]
        paras = s["text"].split("\n\n")
        self.assertEqual(paras, ["(a) Products.", "Product | Temperature\nPlasma |  | -18 C"])


class SplitClauses(unittest.TestCase):
    def test_eu_chapter_principle_heading_and_list_numbers(self):
        paras = [P("Principle"), P("The holder must comply."),
                 P("Quality Management"), P("1.1 Quality Management is a concept."),
                 P("3. Reviewing records is not a clause."), P("1.2 GMP applies."),
                 P("1 Footnote text", small=True)]
        r = m.split_clauses(paras, chapter=1, principle=True, top_mode="none")
        nums = [c["number"] for c in r["clauses"]]
        self.assertEqual(nums, ["Principle", "1.1", "1.2"])
        c11 = r["clauses"][1]
        self.assertEqual(c11["path"], ["Quality Management"])
        # 본문 속 번호 목록은 앞 조항 본문에 남는다(버리지 않는다).
        self.assertIn("3. Reviewing records", c11["text"])
        self.assertEqual(r["clauses"][2]["notes"], ["1 Footnote text"])

    def test_q7_decimal_order_and_upper_headings(self):
        paras = [P("1. INTRODUCTION"), P("1.1 Objective"), P("This is the objective."),
                 P("2."), P("QUALITY MANAGEMENT"), P("2.1 Principles"),
                 P("2.10 Quality should be everyone's responsibility."),
                 P("2.22 The quality unit should not delegate."),
                 P("2.3 Responsibility for Production Activities"),
                 P("1. Preparing instructions is a list item."),
                 P("3. PERSONNEL Personnel text follows here.")]
        r = m.split_clauses(paras, top_mode="upper", decimal=True)
        nums = [c["number"] for c in r["clauses"]]
        self.assertEqual(nums, ["1", "1.1", "2", "2.1", "2.10", "2.22", "2.3", "3"])
        by = {c["number"]: c for c in r["clauses"]}
        self.assertEqual(by["2"]["title"], "QUALITY MANAGEMENT")
        self.assertEqual(by["3"]["title"], "PERSONNEL")
        self.assertEqual(by["3"]["text"], "Personnel text follows here.")
        self.assertIn("1. Preparing instructions", by["2.3"]["text"])

    def test_appendix_and_no_space_number(self):
        paras = [P("1 Scope"), P("Scope text."), P("2 Principle"), P("2.1 First."),
                 P("2.2APS should not be used."), P("Glossary"), P("Airlock – a space.")]
        r = m.split_clauses(paras, top_mode="nodot")
        nums = [c["number"] for c in r["clauses"]]
        self.assertEqual(nums, ["1", "2", "2.1", "2.2", "Glossary"])
        self.assertEqual(r["clauses"][3]["text"], "APS should not be used.")
        self.assertEqual(r["clauses"][4]["text"], "Airlock – a space.")

    def test_body_start_skips_table_of_contents(self):
        paras = [P("Cover"), P("1. INTRODUCTION"), P("2. SCOPE"), P("1. INTRODUCTION"), P("Body.")]
        self.assertEqual(m.find_body_start(paras, "INTRODUCTION"), 3)


class MfdsParse(unittest.TestCase):
    def test_articles_strip_label_and_keep_paragraphs(self):
        html = ('<p>[시행 2024. 12. 30.] [식품의약품안전처고시 제2024-87호, 2024. 12. 30., 일부개정]</p>'
                '<div class="pgroup"><p class="x"><label for="a">제3조(유효기간 등)</label> ① 첫째 항.</p>'
                '<p>② 둘째 &amp; 항.</p></div>')
        r = m.parse_mfds_articles(html)
        self.assertEqual(r["meta"]["effective"], "2024. 12. 30.")
        a = r["articles"][0]
        self.assertEqual((a["number"], a["title"]), ("제3조", "유효기간 등"))
        self.assertEqual(a["text"], "① 첫째 항.\n\n② 둘째 & 항.")

    def test_byl_numbering_items_and_hangul_wrap(self):
        L = lambda t: m.Line(0, 0, 0, 0, 11, t)  # noqa: E731
        lines = [L("[별표 9]"), L("컴퓨터화 시스템"), L("1. 원칙"), L("가. 이 별표는 모든 시스"),
                 L("템을 대상으로 한다."), L("2. 일반사항"), L("2.1 위험관리"), L("위험관리는 적용되어야 한다."),
                 L("1. 이것은 목록이다"), L("3.2 건너뛴 번호는 받지 않는다")]
        r = m.split_kor_byl(lines)
        self.assertEqual([c["number"] for c in r["clauses"]], ["1", "2", "2.1"])
        self.assertEqual(r["clauses"][0]["text"], "가. 이 별표는 모든 시스템을 대상으로 한다.")
        self.assertEqual(r["clauses"][2]["path"], ["2. 일반사항"])
        self.assertIn("1. 이것은 목록이다", r["clauses"][2]["text"])
        self.assertEqual(r["front_matter"], "[별표 9] 컴퓨터화 시스템")

    def test_byl_line_end_space_and_split_sentence_end(self):
        # 한글 프로그램 PDF: 낱말 경계에서 바뀐 줄은 끝에 공백이 남고, 낱말 가운데서 바뀐 줄은 오른쪽 끝에서 끊긴다.
        L = lambda t, x1=524.0: m.Line(0, 0, 0, 0, 11, t, x1=x1)  # noqa: E731
        lines = [L("1. 개요", 118), L("가. 이 별표는 위험을 ", 528), L("최소화하기 위한 절차를 유지해야 한"),
                 L("다. 물품의 이송은 기록한다.", 300), L("나. 이 기준은 모든 시스"), L("템에 적용한"),
                 L("다.", 90), L("다. 다음 서류를 갖춘다", 250), L("1) 절차서", 150), L("라. 그 밖의 기록", 200)]
        r = m.split_kor_byl(lines)
        self.assertEqual(r["clauses"][0]["text"].split("\n\n"), [
            "가. 이 별표는 위험을 최소화하기 위한 절차를 유지해야 한다. 물품의 이송은 기록한다.",
            "나. 이 기준은 모든 시스템에 적용한다.", "다. 다음 서류를 갖춘다", "1) 절차서", "라. 그 밖의 기록"])

    def test_byl_real_item_after_short_line_stays_an_item(self):
        # 앞줄이 한글로 끝나도 오른쪽 끝까지 차지 않았으면 '다.' 는 진짜 항목이다.
        L = lambda t, x1=524.0: m.Line(0, 0, 0, 0, 11, t, x1=x1)  # noqa: E731
        lines = [L("1. 절차", 118), L("가. 첫째 줄은 끝까지 차서 다음 줄로"), L("이어지는 문장이고 또 이어지"),
                 L("는 문장이며 여기서 또 한 번 이어"), L("진다.", 100), L("나. 문서화된 검체채취 절차", 260),
                 L("다. 검체채취 방법", 200)]
        self.assertEqual(m.split_kor_byl(lines)["clauses"][0]["text"].split("\n\n")[1:],
                         ["나. 문서화된 검체채취 절차", "다. 검체채취 방법"])

    def test_respace_follows_official_hwp_and_never_changes_letters(self):
        official = ["가. 원료의약품 제조를 위한 기준", "나. 글러브 포트(glove)는 두 가지로", " 나눈다."]
        text = "가. 원료의약품제조를위한 기준\n\n나. 글러브 포트 (glove)는 두가지로나눈다.\n\n표에만 있는글자"
        got, missed = m.respace(text, official)
        self.assertEqual(got.split("\n\n"), ["가. 원료의약품 제조를 위한 기준",
                                             "나. 글러브 포트(glove)는 두 가지로 나눈다.", "표에만 있는글자"])
        self.assertEqual(missed, 1)
        self.assertEqual("".join(got.split()), "".join(text.split()))

    def test_respace_repeated_phrase_uses_the_one_in_order(self):
        got, _ = m.respace("1) 첫째 절\n\n가) 세척실\n\n2) 둘째 절\n\n가) 세척실",
                           ["1) 첫째 절", "가) 세척실", "2) 둘째 절", "가) 세척 실"])
        self.assertEqual(got.split("\n\n"), ["1) 첫째 절", "가) 세척실", "2) 둘째 절", "가) 세척 실"])

    def test_hwpx_paragraphs_reads_sections_in_number_order(self):
        import io
        import zipfile
        ns = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
        sec = lambda x: f"<sec {ns}>{x}</sec>"  # noqa: E731
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Contents/section10.xml", sec("<hp:p><hp:run><hp:t>끝</hp:t></hp:run></hp:p>"))
            z.writestr("Contents/section2.xml", sec(
                "<hp:p><hp:run><hp:t>가.<hp:nbSpace/>두</hp:t></hp:run><hp:run><hp:t> 가지</hp:t></hp:run></hp:p>"
                "<hp:p><hp:run/></hp:p>"))
        self.assertEqual(m.hwpx_paragraphs(buf.getvalue()), ["가. 두 가지", "끝"])

    def test_missing_hwp_stops_with_reason_and_drops_the_bad_file(self):
        import subprocess
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "mfds_byl3.hwpx"

            def html_error(url, path):
                path.write_text("<html>error</html>", encoding="utf-8")
                return path
            cases = {"링크 없음": ("", html_error), "zip 아님": ("flDownload.do?flSeq=1", html_error),
                     "연결 끊김": ("flDownload.do?flSeq=1",
                               mock.Mock(side_effect=subprocess.CalledProcessError(35, "curl")))}
            for name, (href, fetch) in cases.items():
                with self.subTest(name), mock.patch.object(m, "_fetch", fetch):
                    with self.assertRaisesRegex(RuntimeError, "별표 3: 한글 파일을 못 받아 멈춤, 기존 원문 유지"):
                        m.official_hwpx("별표 3", href, dest)
                    self.assertFalse(dest.exists())


class HwpxTables(unittest.TestCase):
    """별표 본문 속 표 — PDF 는 칸을 줄로 뭉개 본문과 각주에 흩어 놓는다(2026-12-23, 별표 6개·표 11개)."""

    @staticmethod
    def _hwpx(extra_cell="10"):
        import io
        import zipfile
        ns = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hh="h" xmlns:hc="c"'
        p = lambda t: f"<hp:p><hp:run><hp:t>{t}</hp:t></hp:run></hp:p>"  # noqa: E731

        def tc(t, r, c, cs=1, rs=1, bf="1"):
            return (f'<hp:tc borderFillIDRef="{bf}"><hp:subList>{p(t)}</hp:subList><hp:cellAddr colAddr="{c}" '
                    f'rowAddr="{r}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/></hp:tc>')
        zone = ('<hp:cellzoneList><hp:cellzone startRowAddr="2" startColAddr="1" endRowAddr="2" endColAddr="1" '
                'borderFillIDRef="2"/></hp:cellzoneList>')
        tbl = (f'<hp:tbl>{zone}<hp:tr>{tc("등급", 0, 0, rs=2)}{tc("한도", 0, 1, cs=2)}</hp:tr>'
               f'<hp:tr>{tc("비 작업 시", 1, 1)}{tc("작업 시", 1, 2)}</hp:tr>'
               f'<hp:tr>{tc("A", 2, 0)}{tc(extra_cell, 2, 1)}{tc("5", 2, 2, bf="3")}</hp:tr></hp:tbl>')
        arrow = f"<hp:polygon><hp:drawText><hp:subList>{p('요건 상승')}</hp:subList></hp:drawText></hp:polygon>"
        box = f'<hp:tbl><hp:tr>{tc("주1) 설명", 0, 0)}</hp:tr></hp:tbl>'
        fills = ('<hh:borderFill id="1"/><hh:borderFill id="2"><hc:winBrush faceColor="#BBBBBB"/></hh:borderFill>'
                 '<hh:borderFill id="3"><hc:winBrush faceColor="none" hatchStyle="BACK_SLASH"/></hh:borderFill>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Contents/header.xml", f"<head {ns}>{fills}</head>")
            z.writestr("Contents/section0.xml", f"<sec {ns}>{p('1. 시설')}{p('가. 한도')}<hp:p><hp:run>{tbl}{arrow}"
                       f"{box}</hp:run></hp:p>{p('나. 끝')}{p('2. 작업원')}{p('가. 교육')}</sec>")
        return buf.getvalue()

    @staticmethod
    def _clauses():
        return [{"number": "1", "title": "시설", "text": "가. 한도 등급 한도 A 10 5\n\n나. 끝",
                 "notes": ["비 작업 시 작업 시", "요건 상승 주1) 설명"]},
                {"number": "2", "title": "작업원", "text": "가. 교육", "notes": ["각주"]}]

    def test_table_goes_back_to_its_place(self):
        cs = self._clauses()
        self.assertEqual(m.place_tables("별표 1", cs, m.hwpx_blocks(self._hwpx())), 1)
        self.assertEqual(cs[0]["text"].split("\n\n"),
                         ["가. 한도", "등급 | 한도\n비 작업 시 | 작업 시\nA | 10 | 5", "요건 상승", "주1) 설명", "나. 끝"])
        self.assertEqual(cs[0]["notes"], [])
        t, = cs[0]["tables"]
        self.assertEqual((t["at"], t["foot"]), (1, 2))
        self.assertEqual(t["rows"][0], [{"t": "등급", "rs": 2}, {"t": "한도", "cs": 2}])
        # 영역으로 칠한 회색과 칸에 바로 칠한 빗금 — 원문에서 '적용하는 단계'라는 뜻이다.
        self.assertEqual(t["rows"][2], [{"t": "A"}, {"t": "10", "fill": "gray"}, {"t": "5", "fill": "hatch"}])
        self.assertEqual(cs[1], self._clauses()[1])   # 표 없는 조항은 그대로

    def test_one_letter_off_stops(self):
        cs = self._clauses()
        with self.assertRaisesRegex(RuntimeError, r"별표 1 1: 표를 넣은 글자가 PDF 와 달라 멈춤.*한글 파일에만 1자"):
            m.place_tables("별표 1", cs, m.hwpx_blocks(self._hwpx("100")))
        self.assertEqual(cs, self._clauses())


class EcfrTableTest(unittest.TestCase):
    XML = """<DIV5><DIV6><HEAD>Subpart A</HEAD><DIV8 N="1.2"><HEAD>§ 1.2 Equipment.</HEAD>
<P>Link to an amendment published at 90 FR 1, Jan. 1, 2026.</P><P>(a) Text.</P>
<DIV><TABLE><CAPTION><P class="title">Times</P></CAPTION><THEAD><TR><TH>Item</TH><TH>Check</TH><TH>Every</TH></TR></THEAD>
<TBODY><TR><TD colspan="3">Group</TD></TR><TR><TD>Scale</TD><TD/><TD>Day<sup>1</sup></TD></TR></TBODY></TABLE><P>Note.</P></DIV>
<P>(b) After.</P><CITA>[1]</CITA></DIV8></DIV6></DIV5>"""

    def test_table_is_one_paragraph_with_its_cells(self):
        s, = m.parse_ecfr_part(self.XML, "1")
        self.assertEqual(s["text"].split("\n\n"),
                         ["(a) Text.", "Times", "Item | Check | Every\nGroup\nScale |  | Day1", "Note.", "(b) After."])
        self.assertEqual(len(s["notes"]), 2)
        t, = s["tables"]
        self.assertEqual((t["at"], t["head"]), (2, 1))
        self.assertEqual(t["rows"][1:], [[{"t": "Group", "cs": 3}], [{"t": "Scale"}, {"t": ""}, {"t": "Day1"}]])


class PdfTableTest(unittest.TestCase):
    """PDF 표 → 칸. PyMuPDF 의 extract() 꼴만 흉내 낸다(시험에 fitz 가 필요 없다)."""

    RAW = [["Grade", "Limit\n≥ 5 µm/m3", None], [None, "at rest", "in\noperation"], ["A", "No growth (a)", None],
           ["B", "- One\nline.\n- Two.", "10"]]

    def _clauses(self, body="Limit ≥ 5 Grade µm/m[3]\n\nat rest in operation A No growth (a) B - One line. - Two. 10"):
        return [{"number": "1", "text": f"See Table 7.\n\nTable 7: Limits\n\n{body}\n\n(a) Note 10"},
                {"number": "2", "text": "Other"}]

    def test_cells_merge_and_wrap(self):
        self.assertEqual(m.pdf_table_rows(self.RAW), [
            [{"t": "Grade", "rs": 2}, {"t": "Limit ≥ 5 µm/m[3]", "cs": 2}], [{"t": "at rest"}, {"t": "in operation"}],
            [{"t": "A"}, {"t": "No growth (a)", "cs": 2}], [{"t": "B"}, {"t": "- One line.\n- Two."}, {"t": "10"}]])

    def test_table_replaces_only_its_own_paragraphs(self):
        cs = self._clauses()
        self.assertEqual(m.place_pdf_tables("x", cs, {"7": {"rows": m.pdf_table_rows(self.RAW), "head": 0}}), 1)
        ps = cs[0]["text"].split("\n\n")
        self.assertEqual((ps[:2], ps[3:]), (["See Table 7.", "Table 7: Limits"], ["(a) Note 10"]))
        self.assertEqual(ps[2], m.table_text(cs[0]["tables"][0]["rows"]))
        self.assertEqual((cs[0]["tables"][0]["at"], cs[0]["tables"][0]["head"]), (2, 0))
        self.assertEqual(cs[1], {"number": "2", "text": "Other"})

    def test_arrow_text_and_uncaptioned_table(self):
        rows = [[{"t": "Scenario"}, {"t": "Potential"}], [{"t": "1"}, {"t": "Go"}]]
        cs = [{"number": "1", "text": "Table I: X\n\nScenario Potential 1 Go\n\nmiddle\n\nScenario Potential\n\n1 Go\n\nend"}]
        self.assertEqual(m.place_pdf_tables("x", cs, {"I": {"rows": rows, "foot_text": "More"}, "Scenario": {"rows": rows}}), 2)
        ps, flat = cs[0]["text"].split("\n\n"), "Scenario | Potential\n1 | Go"
        self.assertEqual(ps, ["Table I: X", flat, "More", "middle", flat, "end"])
        self.assertEqual([(t["at"], t.get("foot")) for t in cs[0]["tables"]], [(1, 2), (4, None)])

    def test_one_letter_off_or_missing_table_stops(self):
        for cs, tables, why in ((self._clauses("Limit ≥ 5 Grade µm/m[3] at rest in operation A No growth (a) B - One "
                                               "line. - Two. 100"), {"7": {"rows": m.pdf_table_rows(self.RAW)}}, "글자가 본문과 달라"),
                                (self._clauses(), {}, "찾지 못해")):
            before = [dict(c) for c in cs]
            with self.assertRaisesRegex(RuntimeError, why):
                m.place_pdf_tables("x", cs, tables)
            self.assertEqual(cs, before)


class CommittedData(unittest.TestCase):
    """커밋된 web/data/clauses/*.json 불변식 — 화면이 기대는 계약."""

    @classmethod
    def setUpClass(cls):
        cls.files = {}
        for key in ("cfr21", "eu_gmp", "ich", "mfds_gmp", "fda_guidance", "mhra_guidance"):
            p = DATA / f"{key}.json"
            if p.is_file():
                cls.files[key] = json.loads(p.read_text(encoding="utf-8"))

    def test_schema_ids_and_hash(self):
        self.assertEqual(set(self.files), {"cfr21", "eu_gmp", "ich", "mfds_gmp", "fda_guidance", "mhra_guidance"})   # 원천이 늘면 이 집합도 같이 고친다
        seen = set()
        for key, obj in self.files.items():
            self.assertEqual(obj["schema"], m.SCHEMA)
            src = obj["source"]
            for f in ("title", "publisher", "url", "license", "license_url", "retrieved"):
                self.assertTrue(src.get(f), (key, f))
            docs = {d["key"] for d in obj["docs"]}
            for c in obj["clauses"]:
                self.assertNotIn(c["id"], seen)
                seen.add(c["id"])
                self.assertIn(c["doc"], docs)
                self.assertEqual(c["id"], f"{key}/{c['doc']}/{c['slug']}")
                self.assertEqual(c["chars"], len(c["text"]))
                self.assertEqual(c["sha"], m._sha(c["text"]))
                self.assertTrue(c["url"].startswith("https://"))

    def test_first_batch_coverage(self):
        """첫 묶음 범위가 통째로 빠지면 실패 — 파서가 조용히 0 건을 내는 회귀 방지."""
        def nums(key, doc):
            return {c["number"] for c in self.files[key]["clauses"] if c["doc"] == doc}
        self.assertTrue({"211.22", "211.100", "211.192", "211.194"} <= nums("cfr21", "211"))
        self.assertTrue({"210.1", "210.3"} <= nums("cfr21", "210"))
        self.assertTrue({"600.3", "600.14"} <= nums("cfr21", "600"))
        self.assertTrue({"601.2", "601.12"} <= nums("cfr21", "601"))
        self.assertTrue({"606.100", "606.160"} <= nums("cfr21", "606"))
        self.assertTrue({"610.12", "610.13"} <= nums("cfr21", "610"))
        self.assertTrue({"212.1", "212.100"} <= nums("cfr21", "212"))
        self.assertTrue({"1271.3", "1271.150", "1271.290"} <= nums("cfr21", "1271"))
        self.assertTrue({"4.1", "4.4"} <= nums("cfr21", "4"))
        for ch, last in ((1, 13), (2, 23), (3, 44), (4, 32), (5, 71), (6, 41), (7, 17), (8, 31), (9, 3)):
            got = nums("eu_gmp", f"ch{ch}")
            self.assertTrue({f"{ch}.{i}" for i in range(1, last + 1)} <= got, ch)
            self.assertIn("Principle", got)
        self.assertTrue({"2.1", "4.23", "8.123", "9.35", "Glossary"} <= nums("eu_gmp", "annex1"))
        self.assertTrue({"2.10", "2.3", "12.30", "20"} <= nums("ich", "q7"))
        self.assertTrue({"4.1", "4.6", "Annex I"} <= nums("ich", "q9"))
        self.assertTrue({"1.5.1", "3.2.2", "Annex 1"} <= nums("ich", "q10"))
        # 식약처 규정: 조문 제1조~제5조 + 별표 1~18(2의2 포함) 전부.
        self.assertTrue({"제1조", "제2조의2", "제4조", "제5조"} <= nums("mfds_gmp", "rule"))
        docs = {d["key"] for d in self.files["mfds_gmp"]["docs"]}
        self.assertEqual(docs, {"rule", "byl2-2"} | {f"byl{i}" for i in range(1, 19)})
        self.assertTrue({"2.1", "2.3", "4.13"} <= nums("mfds_gmp", "byl9"))
        self.assertTrue({"1.1", "5.8"} <= nums("mfds_gmp", "byl17"))

    def test_mfds_text_keeps_official_spacing(self):
        """PDF 줄바꿈에서 붙어 버렸던 어절이 되돌아오지 않는다(2026-12-23, 약 1,000곳)."""
        whole = "\n".join(c["text"] for c in self.files["mfds_gmp"]["clauses"])
        for bad in ("위험을최소화하기", "규정에따른다", "모두를포함한다", "벌크상태로", "글러브 포트 (glove"):
            self.assertNotIn(bad, whole)

    def test_mfds_tables_are_tables(self):
        """표가 다시 줄로 뭉개지면 실패 — 표 수, 칸 짜임(합친 칸까지 네모), 본문 글과 칸이 같은 내용인지."""
        have = {c["id"]: c for c in self.files["mfds_gmp"]["clauses"] if c.get("tables")}
        self.assertEqual({i.split("/", 1)[1]: len(c["tables"]) for i, c in have.items()},
                         {"byl1/4-2": 2, "byl1/8-1": 1, "byl1/8-2": 1, "byl1/9-3": 1, "byl1/9-4": 1, "byl2/1": 1,
                          "byl2-2/2": 1, "byl3/2": 1, "byl5/1": 1, "byl15/1-2": 1})
        for i, c in have.items():
            self.assertEqual(c["notes"], [], i)
            for t in c["tables"]:
                self.assertEqual(c["text"].split("\n\n")[t["at"]], m.table_text(t["rows"]), i)
                width = sum(x.get("cs", 1) for x in t["rows"][0])
                left = Counter()
                for r, row in enumerate(t["rows"]):
                    for x in row:
                        for k in range(x.get("rs", 1)):
                            left[r + k] += x.get("cs", 1)
                self.assertEqual(set(left.values()), {width}, i)
                self.assertEqual(len(left), len(t["rows"]), i)
        rows = have["mfds_gmp/byl1/9-4"]["tables"][0]["rows"]
        self.assertEqual([[x["t"] for x in r] for r in rows[2:5]],
                         [["B", "10", "5", "5", "5"], ["C", "100", "50", "25", "-"], ["D", "200", "100", "50", "-"]])
        gray = {i: sum(x.get("fill") == "gray" for t in c["tables"] for r in t["rows"] for x in r)
                for i, c in have.items()}
        for i in ("byl2/1", "byl2-2/2", "byl5/1", "byl15/1-2"):
            self.assertGreater(gray["mfds_gmp/" + i], 0, i)

    def test_annex1_tables_keep_grade_and_limit_together(self):
        """Annex 1 표 6개 — 공식 PDF 의 칸과 맞춘 값(2026-12-24). 등급과 한도의 짝이 다시 섞이면 실패."""
        have = {c["number"]: c for c in self.files["eu_gmp"]["clauses"] if c.get("tables")}
        self.assertEqual(sorted(have), ["4.27", "4.31", "8.10", "8.6", "9.15", "9.30"])
        for n, c in have.items():
            self.assertEqual(c["doc"], "annex1", n)
            t, = c["tables"]
            paras = c["text"].split("\n\n")
            self.assertRegex(paras[t["at"] - 1], r"^Table \d: ", n)
            self.assertEqual(paras[t["at"]], m.table_text(t["rows"]), n)
            left = Counter()
            for r, row in enumerate(t["rows"]):
                for x in row:
                    for k in range(x.get("rs", 1)):
                        left[r + k] += x.get("cs", 1)
            self.assertEqual(len(set(left.values())), 1, n)
            self.assertEqual(len(left), len(t["rows"]), n)

        # 표 3·4 는 원본에 머리 행이 없다.
        self.assertEqual({n for n, c in have.items() if c["tables"][0].get("head") == 0}, {"8.6", "8.10"})

        def body(n, skip):
            return [[x["t"] for x in r] for r in have[n]["tables"][0]["rows"][skip:]]
        ns, np = "Not specified (a)", "Not predetermined "
        self.assertEqual(body("4.27", 2), [
            ["A", "3 520", "3 520", ns, ns], ["B", "3 520", "352 000", ns, "2 930"],
            ["C", "352 000", "3 520 000", "2 930", "29 300"], ["D", "3 520 000", np + "(b)", "29 300", np + "(b)"]])
        self.assertEqual(body("9.15", 2), [
            ["A", "3 520", "3 520", "29", "29"], ["B", "3 520", "352 000", "29", "2 930"],
            ["C", "352 000", "3 520 000", "2 930", "29 300"], ["D", "3 520 000", np + "(a)", "29 300", np + "(a)"]])
        self.assertEqual(body("4.31", 1), [["A", "No growth"], ["B", "10", "5", "5"], ["C", "100", "50", "25"],
                                           ["D", "200", "100", "50"]])
        self.assertEqual(body("9.30", 1), [["A", "No growth(c)"], ["B", "10", "5", "5", "5"],
                                           ["C", "100", "50", "25", "-"], ["D", "200", "100", "50", "-"]])
        for n in ("4.27", "9.15"):
            self.assertEqual([x.get("cs") for x in have[n]["tables"][0]["rows"][0]], [None, 2, 2], n)
            self.assertIn("≥ 0.5", have[n]["tables"][0]["rows"][0][1]["t"])
            self.assertIn("≥ 5", have[n]["tables"][0]["rows"][0][2]["t"])
        self.assertEqual([(r[0]["t"], r[1]["t"].count("- ")) for r in have["8.10"]["tables"][0]["rows"]],
                         [("Grade A", 8), ("Grade B", 2), ("Grade C", 1), ("Grade D", 4)])
        self.assertEqual([(r[0]["t"], r[1]["t"].count("- ")) for r in have["8.6"]["tables"][0]["rows"]],
                         [("Grade A", 1), ("Grade C", 2), ("Grade D", 1)])

    def test_ich_tables(self):
        """ICH Q7 표 1(회색 = 이 지침을 적용하는 단계)과 Q10 표 — 공식 PDF 와 맞춘 값(2026-12-24)."""
        have = {c["id"][4:]: c for c in self.files["ich"]["clauses"] if c.get("tables")}
        self.assertEqual({i: (len(c["tables"][0]["rows"]), sum(x.get("cs", 1) for x in c["tables"][0]["rows"][0]))
                          for i, c in have.items()},
                         {"q7/1-3": (8, 6), "q10/3-2-1": (2, 4), "q10/3-2-2": (2, 4), "q10/3-2-3": (2, 4),
                          "q10/3-2-4": (2, 4), "q10/annex-1": (5, 2)})
        for i, c in have.items():
            t, = c["tables"]
            self.assertEqual(c["text"].split("\n\n")[t["at"]], m.table_text(t["rows"]), i)
            self.assertNotIn("head", t, i)
        t = have["q7/1-3"]["tables"][0]
        self.assertEqual({r[0]["t"]: "".join("g" if x.get("fill") else "." for x in r[1:]) for r in t["rows"][1:]}, {
            "Chemical Manufacturing": ".gggg", "API derived from animal sources": "..ggg",
            "API extracted from plant sources": "..ggg", "Herbal extracts used as API": "...gg",
            "API consisting of comminuted or powdered herbs": "....g",
            "Biotechnology: fermentation/ cell culture": ".gggg",
            "“Classical” Fermentation to produce an API": "..ggg"})
        self.assertEqual([x["t"] for x in t["rows"][5]][3:], ["", "", "Physical processing, and packaging"])
        self.assertEqual(have["q7/1-3"]["text"].split("\n\n")[t["foot"]], "Increasing GMP requirements")
        heads = ["Pharmaceutical Development", "Technology Transfer", "Commercial Manufacturing", "Product Discontinuation"]
        for n in "1234":
            self.assertEqual([x["t"] for x in have[f"q10/3-2-{n}"]["tables"][0]["rows"][0]], heads)

    def test_annex1_limits_match_mfds_annex1(self):
        """같은 한도를 싣는 식약처 별표 1 의 표와 칸 단위로 대조한다(열 순서만 다르다)."""
        eu = {c["number"]: c["tables"] for c in self.files["eu_gmp"]["clauses"] if c.get("tables")}
        kr = {c["number"]: c["tables"] for c in self.files["mfds_gmp"]["clauses"]
              if c["doc"] == "byl1" and c.get("tables")}

        def limits(t, order=None):
            out = {}
            for r in t["rows"]:
                if r[0]["t"] in "ABCD" and r[0]["t"]:
                    v = [x["t"].replace(",", "").replace(" ", "") for x in r[1:]]
                    out[r[0]["t"]] = [x if x.isdigit() or x == "-" else "글" for x in ([v[i] for i in order] if order else v)]
            return out
        for a, b, order in ((eu["4.27"][0], kr["4.2"][0], [0, 2, 1, 3]), (eu["4.31"][0], kr["4.2"][1], None),
                            (eu["9.15"][0], kr["9.3"][0], [0, 2, 1, 3]), (eu["9.30"][0], kr["9.4"][0], None)):
            got = limits(a)
            self.assertEqual(sorted(got), list("ABCD"))
            self.assertEqual(got, limits(b, order))

    def test_cfr_tables_keep_empty_cells(self):
        """21 CFR 표 — 행 수는 eCFR 원본과 같고(2026-11-12 판), 빈 칸이 남아 뒤 칸이 앞 열로 밀리지 않는다."""
        have = {c["number"]: c for c in self.files["cfr21"]["clauses"] if c.get("tables")}
        self.assertEqual({n: [(t["head"], len(t["rows"])) for t in c["tables"]] for n, c in have.items()}, {
            "600.15": [(1, 26)], "606.60": [(1, 16)], "606.65": [(1, 8)], "606.121": [(1, 5)],
            "610.40": [(1, 3), (1, 5), (1, 3)], "610.53": [(2, 32)]})
        for n, c in have.items():
            for t in c["tables"]:
                self.assertEqual(c["text"].split("\n\n")[t["at"]], m.table_text(t["rows"]), n)
                self.assertEqual(len({sum(x.get("cs", 1) for x in r) for r in t["rows"]}), 1, n)
        rows = {r[0]["t"]: [x["t"] for x in r[1:]] for r in have["606.60"]["tables"][0]["rows"]}
        self.assertEqual(rows["Equipment"], ["Performance check", "Frequency", "Frequency of calibration"])
        self.assertEqual(rows["General lab centrifuge"], ["", "", "Tachometer every 6 mo."])
        self.assertEqual(rows["Hemoglobinometer"], ["Standardize against cyanmethemoglobin standard", "......do", ""])
        self.assertEqual(rows["Automated blood-typing machine"][2], "")
        blood = [[x["t"] for x in r] for r in have["610.53"]["tables"][0]["rows"]]
        self.assertIn(["Frozen", "−65 °C or colder", "10 years from date of collection."], blood)
        self.assertEqual(have["610.53"]["text"].split("\n\n")[2],
                         "Whole Blood and Blood Components Storage Temperatures and Dating Periods")

    def test_mfds_sentence_end_is_not_split_into_a_paragraph(self):
        """'…해야 한' / '다.' 처럼 문장 끝이 떨어져 새 문단이 되면 안 된다(2026-12-23, 124곳)."""
        import re
        bad = []
        for c in self.files["mfds_gmp"]["clauses"]:
            ps = c["text"].split("\n\n")
            bad += [(c["id"], p[-12:]) for p, q in zip(ps, ps[1:])
                    if re.search(r"(?:한|된|있|없)$", p) and re.match(r"다\.", q)]
        self.assertEqual(bad, [])

    def test_translation_queue_matches_text(self):
        q = json.loads((DATA / "translation_queue.json").read_text(encoding="utf-8"))
        # 국문 원문(식약처)은 번역 대기열에 넣지 않는다.
        texts = {c["id"]: c for obj in self.files.values() if obj["source"].get("lang") != "ko"
                 for c in obj["clauses"] if c["text"]}
        self.assertEqual({r["id"] for r in q["items"]}, set(texts))
        for r in q["items"]:
            self.assertEqual(r["sha"], texts[r["id"]]["sha"])


if __name__ == "__main__":
    unittest.main()


class TranslationQueueKeepsStatus(unittest.TestCase):
    """[2026-12-22] 원천 하나를 다시 받아도 번역 대기열의 done 이 pending 으로 돌아가지 않는다.
    종전 write_translation_queue 는 파일을 통째로 새로 써서 done 1,560건을 잃었다(식약처 제2026-89호 재수집 때)."""

    def _run(self, files: dict, prev_items: list | None):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            for name, obj in files.items():
                (out / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            if prev_items is not None:
                (out / "translation_queue.json").write_text(json.dumps({"items": prev_items}), encoding="utf-8")
            with mock.patch.object(m, "OUT_DIR", out):
                m.write_translation_queue("2026-12-22")
            return json.loads((out / "translation_queue.json").read_text(encoding="utf-8"))["items"]

    def _src(self, clauses, lang="en"):
        return {"schema": m.SCHEMA, "source": {"lang": lang},
                "clauses": [{"id": i, "code": i, "chars": len(t), "sha": sha, "text": t} for i, sha, t in clauses]}

    def test_status_order_and_stale(self):
        files = {"a.json": self._src([("a/1", "s1", "x"), ("a/2", "s2-new", "y"), ("a/3", "s3", "z")]),
                 "b.json": self._src([("b/1", "t1", "w")]),
                 "k.json": self._src([("k/1", "u1", "v")], lang="ko")}
        prev = [{"id": "b/1", "sha": "t1", "status": "done"},
                {"id": "a/2", "sha": "s2-old", "status": "done"},
                {"id": "a/1", "sha": "s1", "status": "failed"},
                {"id": "gone/1", "sha": "g", "status": "done"}]
        items = self._run(files, prev)
        self.assertEqual([i["id"] for i in items], ["b/1", "a/2", "a/1", "a/3"])   # 종전 순서 + 새 조항 뒤, 사라진 것 뺌
        st = {i["id"]: i["status"] for i in items}
        self.assertEqual(st, {"b/1": "done", "a/2": "stale", "a/1": "failed", "a/3": "pending"})
        self.assertEqual({i["id"]: i["sha"] for i in items}["a/2"], "s2-new")

    def test_first_run_without_queue_is_all_pending(self):
        items = self._run({"a.json": self._src([("a/1", "s1", "x")])}, None)
        self.assertEqual([(i["id"], i["status"]) for i in items], [("a/1", "pending")])

    def test_rewrite_of_committed_queue_is_byte_identical(self):
        # 저장소 파일이 아니라 복사본에 쓴다 — 나란히 도는 시험 프로세스들이 web/data 를 함께 읽는다.
        import shutil
        import tempfile
        from unittest import mock
        before = (m.OUT_DIR / "translation_queue.json").read_bytes()
        with tempfile.TemporaryDirectory() as d:
            for src in m.OUT_DIR.glob("*.json"):
                shutil.copyfile(src, Path(d) / src.name)
            with mock.patch.object(m, "OUT_DIR", Path(d)):
                q = m.write_translation_queue(json.loads(before)["as_of"])
            self.assertEqual(q.parent, Path(d))
            self.assertEqual(q.read_bytes(), before, "커밋된 대기열을 다시 쓰면 그대로여야 한다(done 보존·순서 보존)")
