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
            doc = o["mhra_guidance"]["docs"][0]
            self.assertIn("2021-09-27", doc["version"])          # GOV.UK 게시 페이지 판(GLP 절 추가일)을 판 표기에 밝힌다
            glp = [c for c in o["mhra_guidance"]["clauses"] if c["number"] == "GLP"]
            self.assertEqual(len(glp), 1)
            self.assertIn("gov.uk/government/publications/guidance-on-gxp-data-integrity", glp[0]["url"])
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

    def test_reference_chip_resolves_to_the_official_guidance_page(self):
        import render
        url = render._reg_ref_url("FDA Data Integrity Q&A Q1.d", render._load_reg_ref_catalogs())
        self.assertTrue(url.startswith("https://www.fda.gov/"), url)
        self.assertEqual(render._reg_ref_url("FDA Data Integrity Q&A Q1.d", {}), "")

    def test_links_resolve_to_a_page_that_lists_the_term(self):
        by = self.ct.terms_by_href(self.view, self.gl, "ko")
        for t in self.gl:
            for r in t.get("reg_refs") or []:
                if isinstance(r, str) and r.startswith(self.LABEL):
                    h = self.ct.ref_href(self.view, r)
                    q = r[len(self.LABEL):].lower().replace(".", "-")
                    self.assertEqual(h, f"clauses/fda-guidance/data-integrity-qa/{q}/", (t["id"], r))
                    self.assertIn(t["id"], [x["id"] for x in by[h]], (t["id"], r))


class GuidanceSectionLinkTest(unittest.TestCase):
    """공정 밸리데이션·OOS 가이던스: 카드가 출처 문장에서 인용한 절(또는 Glossary·각주가 든 절)에만 연결한다."""

    PV, OOS = "FDA Process Validation ", "FDA OOS Guidance "
    # 카드 id → [(라벨, 출처 문장이 그 절을 가리키는 표기, 조항 원문에 있어야 하는 낱말)]
    TABLE = {
        "state-of-control": [("PV Glossary", "Glossary", "state of control")],
        "qualification": [("PV §IV.C.1", "§IV.C.1", "qualification")],
        "process-validation": [("PV Glossary", "Glossary", "process validation"), ("PV §II.B", "§II.B", "stage 1")],
        "continued-process-verification": [("PV Glossary", "Glossary", "continued process verification"),
                                           ("PV §II.B", "§II.B", "stage 3")],
        "process-performance-qualification": [("PV §IV.C.2", "§IV.C.2", "ppq")],
        "process-design": [("PV Glossary", "Glossary", "process design"), ("PV §II.B", "§II.B", "stage 1")],
        "process-qualification": [("PV Glossary", "Glossary", "process qualification"), ("PV §II.B", "§II.B", "stage 2"),
                                  ("PV §IV.C", "§IV.C", "process qualification")],
        "concurrent-release": [("PV Glossary", "Glossary", "concurrent release"), ("PV §V", "§V ", "concurrent release")],
        "oos": [("OOS §I", "§I ", "out-of-specification")],
        "laboratory-investigation": [("OOS §III", "§III ", "laborator"), ("OOS §IV", "§IV ", "investigat")],
        "retesting": [("OOS §IV.B.2", "§IV.B.2", "retest")],
        "resampling": [("OOS §IV.B.2", "§IV.B.2", "resampl")],
        "reportable-result": [("OOS §IV.C.1", "footnote 12", "reportable result")],
        "outlier-test": [("OOS §IV.C.2", "§IV.C.2", "outlier")],
    }

    def setUp(self):
        import clause_text_page as ct
        self.ct = ct
        self.gl = {t["id"]: t for t in json.loads((ROOT / "web" / "data" / "glossary.json").read_text(encoding="utf-8"))}
        self.view = ct.build(ct.load_sources())
        self.raw = {(c["doc"], c["href_slug"] if "href_slug" in c else c["slug"]): c for c in
                    json.loads((DATA / "fda_guidance.json").read_text(encoding="utf-8"))["clauses"]}

    def label(self, short):
        return short.replace("PV ", self.PV, 1) if short.startswith("PV ") else short.replace("OOS ", self.OOS, 1)

    def test_table_is_exactly_the_guidance_labels_on_cards(self):
        have = {(tid, r) for tid, t in self.gl.items() for r in t.get("reg_refs") or []
                if isinstance(r, str) and r.startswith((self.PV, self.OOS))}
        want = {(tid, self.label(lab)) for tid, rows in self.TABLE.items() for lab, _u, _k in rows}
        self.assertEqual(have, want)

    def test_each_link_is_cited_by_the_card_and_found_in_the_clause(self):
        for tid, rows in self.TABLE.items():
            for lab, unit, kw in rows:
                label = self.label(lab)
                self.assertIn(unit.strip(), self.gl[tid]["definition_source"], (tid, label))
                href = self.ct.ref_href(self.view, label)
                self.assertTrue(href.startswith("clauses/fda-guidance/"), (tid, label, href))
                slug = href.rstrip("/").rsplit("/", 1)[1]
                doc = "process-validation" if label.startswith(self.PV) else "oos-investigation"
                c = self.raw[(doc, slug)]
                blob = " ".join([c["title"], c["text"]] + list(c["notes"])).lower()
                self.assertIn(kw, blob, (tid, label))
                by = self.ct.terms_by_href(self.view, list(self.gl.values()), "ko")
                self.assertIn(tid, [x["id"] for x in by[href]], (tid, label))


class MhraSectionLinkTest(unittest.TestCase):
    """MHRA GXP 데이터 완전성: 카드 reg_refs 의 절 중 **출처 문장이 인용한 절**에만 연결(인용 안 한 절은 라벨만)."""

    EXPECT = {  # 카드 id → 연결되어야 할 절
        "static-data": {"6.11.1"}, "dynamic-data": {"6.11.1"}, "data-migration": {"6.8"}, "data-transfer": {"6.8"},
        "hybrid-system": {"4.3"}, "data-retention": {"6.17"}, "exception-report": {"6.13"},
        "audit-trail-review": {"6.13"}, "electronic-signature": {"6.14"}, "access-control": {"6.16"},
        "data-review": {"6.15"},
    }
    KEYWORD = {"static-data": "static", "dynamic-data": "dynamic", "data-migration": "migrat", "data-transfer": "transfer",
               "hybrid-system": "hybrid", "data-retention": "retention", "exception-report": "exception report",
               "audit-trail-review": "audit trail",
               "electronic-signature": "electronic signature", "access-control": "access", "data-review": "review"}

    def setUp(self):
        import clause_text_page as ct
        self.ct = ct
        self.gl = {t["id"]: t for t in json.loads((ROOT / "web" / "data" / "glossary.json").read_text(encoding="utf-8"))}
        self.view = ct.build(ct.load_sources())
        self.clauses = {c["number"]: c for c in
                        json.loads((DATA / "mhra_guidance.json").read_text(encoding="utf-8"))["clauses"]}

    def linked(self, tid):
        t = self.gl[tid]
        out = set()
        for r in t.get("reg_refs") or []:
            if isinstance(r, str):
                for h in self.ct.ref_hrefs(self.view, r, t["definition_source"]):
                    if "mhra-guidance" in h:
                        out.add(next(n for n, c in self.clauses.items() if h.endswith("/" + c["slug"] + "/")))
        return out

    def test_only_cited_sections_are_linked(self):
        for tid, want in self.EXPECT.items():
            self.assertEqual(self.linked(tid), want, tid)
        # 어떤 카드도 이 표 밖에서 MHRA 조항에 연결되지 않는다
        for tid in self.gl:
            if tid not in self.EXPECT:
                self.assertEqual(self.linked(tid), set(), tid)

    def test_linked_clause_mentions_the_term(self):
        for tid, want in self.EXPECT.items():
            for n in want:
                c = self.clauses[n]
                self.assertIn(self.KEYWORD[tid], (c["title"] + " " + c["text"]).lower(), (tid, n))

    def test_term_block_appears_on_the_clause_page(self):
        by = self.ct.terms_by_href(self.view, list(self.gl.values()), "ko")
        for tid, want in self.EXPECT.items():
            for n in want:
                h = f"clauses/mhra-guidance/gxp-data-integrity/{self.clauses[n]['slug']}/"
                self.assertIn(tid, [x["id"] for x in by.get(h, [])], (tid, n))


class MergedChildTest(unittest.TestCase):
    """하위 절은 따로 페이지를 두지 않고 상위 조항에 원문 전체·번역 전체와 함께 합쳐진다."""

    MERGED = {  # (source, 상위 id) → 합쳐진 하위 (번호, id)
        ("fda_guidance", "fda_guidance/process-validation/i"): ("II", "fda_guidance/process-validation/ii"),
        ("fda_guidance", "fda_guidance/oos-investigation/iii"): ("III.A", "fda_guidance/oos-investigation/iii-a"),
        ("fda_guidance", "fda_guidance/oos-investigation/iv"): ("IV.A", "fda_guidance/oos-investigation/iv-a"),
        ("mhra_guidance", "mhra_guidance/gxp-data-integrity/6-13"): ("6.12", "mhra_guidance/gxp-data-integrity/6-12"),
    }

    def setUp(self):
        self.cl = {}
        for s in ("fda_guidance", "mhra_guidance"):
            for c in json.loads((DATA / f"{s}.json").read_text(encoding="utf-8"))["clauses"]:
                self.cl[c["id"]] = c
        self.tr = {}
        for f in sorted((ROOT / "translations" / "clause_outbox").glob("GD-*.json")):
            for it in json.loads(f.read_text(encoding="utf-8")):
                self.tr[it["id"]] = it

    def test_child_pages_are_not_generated(self):
        for _, (num, cid) in self.MERGED.items():
            self.assertNotIn(cid, self.cl)
        for spec in g.DOCS:
            for child in spec.get("merge_into", {}):
                self.assertFalse(any(c["doc"] == spec["key"] and c["number"] == child for c in self.cl.values()), child)

    def test_parent_carries_whole_child_text(self):
        for (src, pid), (num, cid) in self.MERGED.items():
            p = self.cl[pid]
            self.assertIn(f"{num} ", p["text"])
            self.assertGreater(p["chars"], 1500 if pid.endswith("/iv") else 600, pid)

    def test_translation_covers_merged_text(self):
        for _, (num, cid) in self.MERGED.items():
            pid = next(k for k, v in self.MERGED.items() if v[1] == cid)[1]
            c, t = self.cl[pid], self.tr[pid]
            self.assertEqual(t["sha"], c["sha"], pid)
            self.assertEqual(len(t["text_ko"].split("\n\n")), len(c["text"].split("\n\n")), pid)
            self.assertIn(f"{num} ", t["text_ko"], pid)
            self.assertNotIn(cid, self.tr, cid)

    def test_merge_function_is_lossless(self):
        import clause_guidance_collect as g
        a = {"number": "1", "title": "A", "text": "p1", "notes": ["n1"]}
        b = {"number": "1.1", "title": "B", "text": "p2\n\np3", "notes": ["n2"]}
        out = g.merge_clauses([a, b], {"1.1": "1"})
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["text"], "p1\n\n1.1 B\n\np2\n\np3")
        self.assertEqual(out[0]["notes"], ["n1", "n2"])


class TermExceptionsTest(unittest.TestCase):
    def terms(self, en, ko):
        return [p for p in ctr.check(en, ko) if p.startswith("term:")]

    def test_standard_deviation_is_exempt_but_deviation_is_not(self):
        self.assertEqual(self.terms("The standard deviation is low.", "표준편차가 낮다."), [])
        self.assertTrue(self.terms("A deviation occurred.", "문제가 발생했다."))

    def test_yield_verb_is_exempt_but_yield_noun_is_not(self):
        self.assertEqual(self.terms("Retests yield the following results.", "재시험은 다음 결과를 낳는다."), [])
        self.assertEqual(self.terms("Samples should normally yield no microbiological contaminants.",
                                    "검체에서는 보통 미생물 오염물이 검출되지 않아야 한다."), [])   # 무균 공정 가이던스 IV
        self.assertTrue(self.terms("The yield of the batch was low.", "배치 결과가 낮았다."))


if __name__ == "__main__":
    unittest.main()


class WhoDataIntegrityTest(unittest.TestCase):
    """[2026-12-22] WHO TRS 1033 Annex 4 데이터 무결성 지침 — 원문 전체(문단 누락 0)·이용 조건·국문 고지."""

    @classmethod
    def setUpClass(cls):
        p = DATA / "who_guidance.json"
        if not p.is_file():
            raise unittest.SkipTest("who_guidance.json 없음")
        cls.obj = json.loads(p.read_text(encoding="utf-8"))
        cls.by = {c["number"]: c for c in cls.obj["clauses"]}

    def test_every_numbered_paragraph_and_annex_part(self):
        o = self.obj
        self.assertEqual(o["schema"], g.SCHEMA)
        self.assertEqual(len(o["clauses"]), 103)
        for c in o["clauses"]:
            self.assertEqual(c["sha"], g._sha(c["text"]), c["id"])
        for ch in range(1, 14):
            self.assertIn(str(ch), self.by)
        # 원문 12장은 12.1 없이 12.2 부터 시작한다(인쇄본 그대로) — 빠뜨린 것이 아니다.
        self.assertNotIn("12.1", self.by)
        self.assertIn("12.2", self.by)
        for n in ("References", "Further reading", "A1") + tuple(f"Example {i}" for i in range(1, 12)):
            self.assertIn(n, self.by)
        # 11장(컴퓨터화 시스템)은 원문 PDF 의 11.1~11.19 전부(2026-12-22 PDF 행과 대조).
        self.assertEqual([c["number"] for c in o["clauses"] if c["number"].startswith("11.")], [f"11.{i}" for i in range(1, 20)])

    def test_parenthesis_at_line_start_does_not_split_a_definition(self):
        # 'Certified true copy' 정의가 줄 첫머리 'used)' 에서 두 문단으로 갈라졌던 회귀(글머리는 • 뿐).
        paras = self.by["3"]["text"].split("\n\n")
        cert = [p for p in paras if p.startswith("Certified true copy")]
        self.assertEqual(len(cert), 1)
        self.assertIn("used) of the original record", cert[0])
        self.assertFalse(any(re.match(r"^\(?(?:[a-z]{1,4}|[ivx]+)\)\s", p) for c in self.obj["clauses"]
                             for p in c["text"].split("\n\n")))
        self.assertNotIn(",accessed", json.dumps(self.obj, ensure_ascii=False))

    def test_licence_and_no_endorsement(self):
        src = self.obj["source"]
        self.assertIn("Licence: CC BY-NC-SA 3.0 IGO", src["license"])
        self.assertIn("not created by WHO", src["license"])
        self.assertIn("Not endorsed by WHO", src["license"])
        self.assertIn("by-nc-sa/3.0/igo", src["license_url"])

    def test_korean_page_shows_notice_and_cc_scoped_to_the_translation(self):
        import clause_text_page as ct
        note = ct.KO_NOTE["who_guidance"]
        # WHO 가 정한 번역 고지 원문(영어) — 바꾸지 않는다.
        self.assertIn("This translation was not created by the World Health Organization (WHO). WHO is not responsible "
                      "for the content or accuracy of this translation.", note)
        self.assertIn("The original English edition", note)
        self.assertIn("binding and authentic edition", note)
        self.assertIn("CC BY-NC-SA 4.0", note)
        self.assertIn("creativecommons.org/licenses/by-nc-sa/4.0", note)
        self.assertIn("GRM 의 다른 자료에는 적용되지 않습니다", note)                 # CC 조건이 이 번역에만 미친다는 문장
        for bad in ("WHO 승인", "WHO 공인", "WHO 협력", "공식 번역", "logo"):
            self.assertNotIn(bad, note.replace("공식 번역이 아니", ""), bad)

    def test_glossary_reg_ref_resolves_to_who_clause_page(self):
        import clause_text_page as ct
        v = ct.build(ct.load_sources())
        self.assertEqual(ct.ref_href(v, "WHO TRS 1033 Annex 4"), "clauses/who-guidance/data-integrity/")
        self.assertEqual(ct.ref_href(v, "WHO TRS 1033 Annex 4 §11.10"), "clauses/who-guidance/data-integrity/11-10/")
        self.assertEqual(ct.ref_href(v, "WHO TRS 1033 Annex 3"), "")   # 물 부속서는 원문 페이지가 없다
        gl = json.loads((ROOT / "web" / "data" / "glossary.json").read_text(encoding="utf-8"))
        di = next(t for t in gl if t["id"] == "data-integrity")
        self.assertIn("WHO guideline on data integrity", di["definition_source"])
        self.assertIn("WHO TRS 1033 Annex 4", di["reg_refs"])


class UrlIsNotUntranslatedEnglishTest(unittest.TestCase):
    def test_hyphenated_url_is_not_an_untranslated_sentence(self):
        url = "https://www.fda.gov/files/drugs/published/Data-Integrity-and-Compliance-With-Current-Good-Manufacturing-Practice-Guidance-for-Industry.pdf"
        self.assertEqual(ctr.untranslated_runs(f"지침({url}, 2020년 6월 15일 접속)."), [])
        self.assertTrue(ctr.untranslated_runs("이 문장은 this part was not translated by the model at all 이다."))
