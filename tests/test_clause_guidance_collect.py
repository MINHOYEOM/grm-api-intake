"""가이던스 조항 수집기(clause_guidance_collect.py)·데이터 불변식·번역 검사 예외 — PDF·네트워크 없음."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
sys.path.insert(0, str(ROOT))

import clause_guidance_collect as g  # noqa: E402
import clause_translation as ctr  # noqa: E402

DATA = ROOT / "web" / "data" / "clauses"


def row(p, y, x, x1, t, sz=12.0, b=False, i=False):
    return {"p": p, "h": 792.0, "y": y, "x": x, "x1": x1, "sz": sz, "b": b, "i": i, "t": t}


class ParagraphRulesTest(unittest.TestCase):
    def test_same_baseline_rows_merge_and_far_columns_do_not(self):
        rows = [row(1, 100, 72, 90, "6.1."), row(1, 100.5, 95, 200, "Data"), row(1, 100, 300, 400, "far")]
        out = g.merge_rows(rows, max_gap=40)
        self.assertEqual([l.t for l in out], ["6.1. Data", "far"])

    def test_page_break_continues_unfinished_sentence(self):
        a = g.merge_rows([row(1, 700, 72, 540, "to be reviewed by the"), row(1, 713.8, 72, 200, "quality unit and"),
                          row(2, 72, 72, 400, "approved before release.")])
        self.assertEqual(g.to_paragraphs(a, 13.8, 72.0), ["to be reviewed by the quality unit and approved before release."])

    def test_page_break_ends_paragraph_after_full_stop_on_short_line(self):
        a = g.merge_rows([row(1, 700, 72, 540, "A sentence that fills the line."), row(1, 713.8, 72, 200, "Short end."),
                          row(2, 72, 72, 400, "Next paragraph starts here.")])
        self.assertEqual(len(g.to_paragraphs(a, 13.8, 72.0)), 2)

    def test_blank_gap_and_bullets_start_new_paragraphs(self):
        a = g.merge_rows([row(1, 100, 72, 500, "First paragraph text."), row(1, 127.6, 72, 500, "Second paragraph."),
                          row(1, 141.4, 90, 400, "• item one"), row(1, 155.2, 90, 400, "• item two")])
        self.assertEqual(len(g.to_paragraphs(a, 13.8, 72.0)), 4)

    def test_line_end_url_break_has_no_space(self):
        self.assertEqual(g._join(["see http://example.org/a_long_pa", "th/page.html."]),
                         "see http://example.org/a_long_path/page.html.")

    def test_outline_headings_numbers_and_footnote_marker(self):
        rows = [row(5, 100, 72, 90, "I.", b=True), row(5, 100, 108, 220, "INTRODUCTION", b=True),
                row(5, 130, 72, 500, "Body text with a note.[1]"),
                row(5, 160, 72, 90, "B.", b=True), row(5, 160, 108, 300, "Stage 1", b=True),
                row(5, 190, 72, 500, "Stage body."),
                row(5, 700, 72, 400, "1 The note text.", sz=10.0)]
        lines = g.merge_rows(rows)
        body, notes = g.split_footnotes(lines, 12.0)
        secs, _pre = g.parse_fda_outline(body)
        self.assertEqual([s.number for s in secs], ["I", "I.B"])
        self.assertEqual(secs[1].path, ["I. INTRODUCTION"])
        for s in secs:
            s.paras = g.to_paragraphs(s.lines, 13.8, 72.0)
        self.assertEqual(g.attach_notes(secs, notes), [])
        self.assertEqual(secs[0].notes, ["1. The note text."])


class DataInvariantsTest(unittest.TestCase):
    """가이던스 원천 파일이 있으면: 스키마·해시·번호·각주·이용 조건."""

    def files(self):
        return {k: json.loads((DATA / f"{k}.json").read_text(encoding="utf-8"))
                for k in ("fda_guidance", "mhra_guidance") if (DATA / f"{k}.json").is_file()}

    def test_schema_ids_sha_and_footnotes(self):
        for key, obj in self.files().items():
            self.assertEqual(obj["schema"], g.SCHEMA)
            ids = [c["id"] for c in obj["clauses"]]
            self.assertEqual(len(ids), len(set(ids)), key)
            docs = {d["key"] for d in obj["docs"]}
            for c in obj["clauses"]:
                self.assertIn(c["doc"], docs)
                self.assertEqual(c["sha"], g._sha(c["text"]), c["id"])
                self.assertEqual(c["chars"], len(c["text"]), c["id"])
                # MHRA 는 각주가 본문과 같은 글씨라 쪽 아래 문장이 본문 문단으로 남는다(원문 그대로) — FDA 만 notes 로 갖는다.
                for n in set(re.findall(r"\[(\d{1,2})\]", c["text"]) if key == "fda_guidance" else []):
                    self.assertTrue(any(x.startswith(f"{n}. ") for x in c["notes"]), f"{c['id']} 각주 {n} 없음")

    def test_licence_texts(self):
        o = self.files()
        if "mhra_guidance" in o:
            src = o["mhra_guidance"]["source"]
            self.assertIn("Contains public sector information licensed under the Open Government Licence v3.0", src["license"])
            self.assertIn("open-government-licence/version/3", src["license_url"])
        if "fda_guidance" in o:
            self.assertIn("public domain", o["fda_guidance"]["source"]["license"])


class GlossaryToClauseLinkTest(unittest.TestCase):
    """용어 카드 → FDA Data Integrity Q&A 조항 연결: 카드의 출처 문장이 그 질문을 인용할 때만, 인용한 질문은 모두."""

    LABEL = "FDA Data Integrity Q&A "

    def setUp(self):
        import clause_text_page as ct
        self.ct = ct
        self.gl = json.loads((ROOT / "web" / "data" / "glossary.json").read_text(encoding="utf-8"))
        self.view = ct.build(ct.load_sources())

    def cited(self, t):
        src = t.get("definition_source") or ""
        # 이 가이던스를 인용한 카드의 '§III Qn' 만 — 문서 전체만 인용한 카드는 비어 있다.
        return set(re.findall(r"§III (Q\d{1,2}(?:\.[a-f])?)", src)) if "Questions and Answers" in src else set()

    def test_every_cited_question_is_linked_and_only_those(self):
        n = 0
        for t in self.gl:
            linked = {r[len(self.LABEL):] for r in t.get("reg_refs") or [] if isinstance(r, str) and r.startswith(self.LABEL)}
            self.assertEqual(linked, self.cited(t), t["id"])
            n += len(linked)
        self.assertGreaterEqual(n, 8)

    def test_links_resolve_to_a_page_that_lists_the_term(self):
        by = self.ct.terms_by_href(self.view, self.gl, "ko")
        for t in self.gl:
            for r in t.get("reg_refs") or []:
                if isinstance(r, str) and r.startswith(self.LABEL):
                    h = self.ct.ref_href(self.view, r)
                    q = r[len(self.LABEL):].lower().replace(".", "-")
                    self.assertEqual(h, f"clauses/fda-guidance/data-integrity-qa/{q}/", (t["id"], r))
                    self.assertIn(t["id"], [x["id"] for x in by[h]], (t["id"], r))


class TermExceptionsTest(unittest.TestCase):
    def terms(self, en, ko):
        return [p for p in ctr.check(en, ko) if p.startswith("term:")]

    def test_standard_deviation_is_exempt_but_deviation_is_not(self):
        self.assertEqual(self.terms("The standard deviation is low.", "표준편차가 낮다."), [])
        self.assertTrue(self.terms("A deviation occurred.", "문제가 발생했다."))

    def test_yield_verb_is_exempt_but_yield_noun_is_not(self):
        self.assertEqual(self.terms("Retests yield the following results.", "재시험은 다음 결과를 낳는다."), [])
        self.assertTrue(self.terms("The yield of the batch was low.", "배치 결과가 낮았다."))


if __name__ == "__main__":
    unittest.main()
