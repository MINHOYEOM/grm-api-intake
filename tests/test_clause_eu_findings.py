"""EU GMP 조항 ↔ 지적 연결(clause_eu_findings) + Annex 11·15 수집 규칙 — 2026-12-16.

연결은 확실할 때만: 판이 다른 문단 번호(Annex 1)·장 표기뿐인 예시 문장·문서 묶음 밖 부속서는 조항에 잇지 않는다.
네트워크·DB 없이 돈다.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import clause_eu_findings as m  # noqa: E402
import clause_text_collect as ctc  # noqa: E402


def _clauses():
    return {"docs": [{"key": "ch1"}, {"key": "ch4"}, {"key": "annex1"}, {"key": "annex11"}],
            "clauses": [
                {"id": "eu_gmp/ch1/1-4", "doc": "ch1", "text": "Intro:\n\n(i) one;\n\n(xiv) fourteen."},
                {"id": "eu_gmp/ch1/1-13", "doc": "ch1", "text": "Lead:\n\ni) first\n\nii) second"},
                {"id": "eu_gmp/ch4/principle", "doc": "ch4", "text": "Good documentation ..."},
                {"id": "eu_gmp/ch4/4-8", "doc": "ch4", "text": "Records should be made ..."},
                {"id": "eu_gmp/annex1/8-37", "doc": "annex1", "text": "..."},
                {"id": "eu_gmp/annex11/12", "doc": "annex11", "text": ""},
            ]}


def _row(key, para, c=0, mj=0, o=1):
    return {"key": key, "para": para, "critical": c, "major": mj, "other": o, "insp": 1}


def _cases(rows, cases=()):
    return {"measured_on": "2026-11-10", "clause_counts": rows, "cases": list(cases),
            "sources": {"mhra:trend_2016": {"url": "https://example.org/t16.pdf"}}}


def _docs(*texts, source="EU GMP NCR (EudraGMDP)"):
    return {"measured_on": "2026-12-15", "documents": [
        {"document_id": f"d{i}", "slug": f"d{i}", "source": source, "published_date": "2026-04-21",
         "firm_name": "X", "evidence_url": "https://e/x",
         "findings": [{"finding_id": f"f{i}", "text_orig": t, "text_ko": "가"}]} for i, t in enumerate(texts)]}


class ParaTarget(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(m.para_target("4.8"), ("4-8", ""))
        self.assertEqual(m.para_target("1.4(xiv)"), ("1-4", "(xiv)"))
        self.assertEqual(m.para_target("1.4 (xii)"), ("1-4", "(xii)"))
        self.assertEqual(m.para_target("Principle"), ("principle", ""))
        self.assertEqual(m.para_target("1.10(i-xii)"), ("1-10", ""))   # 구간 = 조항 전체
        self.assertEqual(m.para_target("12(1-4)"), ("12", ""))
        self.assertIsNone(m.para_target("Glossary"))

    def test_item_marker_uses_original_form(self):
        self.assertEqual(m.item_marker("Lead:\n\ni) first\n\nii) second", "(ii)"), "ii)")
        self.assertEqual(m.item_marker("Intro:\n\n(xiv) fourteen.", "(xiv)"), "(xiv)")
        self.assertEqual(m.item_marker("Intro:\n\n(xiv) fourteen.", "(xiiii)"), "")
        self.assertEqual(m.item_marker("Intro:\n\nxi) eleven", "(i)"), "")     # 'xi)' 가 'i)' 로 잡히면 안 된다


class Build(unittest.TestCase):
    def test_paragraph_counts_items_and_fold(self):
        out = m.build(_clauses(), _cases([
            _row("EU GMP Chapter 4", "4.8", 1, 2, 3),
            _row("EU GMP Chapter 1", "1.13(ii)", 0, 1, 0),
            _row("EU GMP Chapter 1", "1.4(xiiii)", 0, 0, 2),      # 원문에 없는 항목 표기 → 조항 전체로
            _row("EU GMP Chapter 4", "4.40(b)"),                   # 원문에 없는 문단 → unmapped
        ]), _docs())
        c = out["clauses"]
        self.assertEqual(c["eu_gmp/ch4/4-8"]["counts"][0],
                         {"source": "mhra_xlsx", "years": "2018-2019", "critical": 1, "major": 2, "other": 3})
        self.assertEqual(list(c["eu_gmp/ch1/1-13"]["items"]), ["ii)"])
        self.assertEqual(c["eu_gmp/ch1/1-4"]["counts"][0]["other"], 2)
        self.assertEqual(c["eu_gmp/ch4"]["unmapped"][0]["para"], "4.40(b)")
        self.assertEqual(out["report"]["item_folded_rows"], 2)

    def test_annex1_never_linked_to_paragraph(self):
        """2018·2019 자료의 Annex 1 번호는 2008년판 — 2022년판 조항 8.37 에 이으면 오연결."""
        out = m.build(_clauses(), _cases([_row("EU GMP Annex 1", "8.37", 0, 1, 0)]), _docs())
        self.assertNotIn("eu_gmp/annex1/8-37", out["clauses"])
        self.assertEqual(out["clauses"]["eu_gmp/annex1"]["counts"][0]["major"], 1)
        self.assertNotIn("unmapped", out["clauses"]["eu_gmp/annex1"])

    def test_examples_and_ncr_stay_at_document_level(self):
        case = {"id": "mhra:trend_2016#1", "src": "mhra:trend_2016", "year": 2016, "loc": "p.30 #1",
                "keys": ["EU GMP Chapter 4", "EU GMP Annex 16"], "text": "Retention was inconsistent.",
                "text_ko": "보존이 일관되지 않았다."}
        out = m.build(_clauses(), _cases([], [case]),
                      _docs("data fail to meet the limits set out in Annex 1 of the EU GMP",
                            "e.g. Annex1 gap assessment is incomplete",
                            "not in accordance with Annex 16 EU GMP",
                            "listed in ANNEX 2 of the manufacturing authorisation"))
        c = out["clauses"]
        self.assertEqual([x["source"] for x in c["eu_gmp/ch4"]["cases"]], ["mhra_examples"])
        self.assertEqual(c["eu_gmp/ch4"]["cases"][0]["url"], "https://example.org/t16.pdf")
        self.assertEqual(len(c["eu_gmp/annex1"]["cases"]), 2)
        self.assertEqual(c["eu_gmp/annex1"]["counts"], [{"source": "ema_ncr", "n": 2}])
        self.assertFalse(any(k.startswith("eu_gmp/annex1/") for k in c))
        # 문서 묶음 밖(Annex 16·허가 부속서 Annex 2)은 잇지 않고 보고서에만
        self.assertEqual(out["report"]["outside"], {"ema_ncr:annex16": 1, "mhra_examples:EU GMP Annex 16": 1})

    def test_deterministic(self):
        a = m.build(_clauses(), _cases([_row("EU GMP Chapter 4", "4.8")]), _docs("Annex 11 was not met"))
        b = m.build(_clauses(), _cases([_row("EU GMP Chapter 4", "4.8")]), _docs("Annex 11 was not met"))
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))


class CommittedFile(unittest.TestCase):
    def test_file_is_fresh_and_keys_exist(self):
        """커밋된 eu_gmp_findings.json = 정본 입력에서 다시 만든 것과 같다 · 키는 원문에 있는 조항 · 텍스트 무절단."""
        self.assertEqual(m.OUT.read_text(encoding="utf-8"), m.render())
        out = json.loads(m.OUT.read_text(encoding="utf-8"))
        self.assertEqual(out["schema"], m.SCHEMA)
        src = json.loads(m.CLAUSES.read_text(encoding="utf-8"))
        ids = {c["id"] for c in src["clauses"]} | {f"eu_gmp/{d['key']}" for d in src["docs"]}
        texts = {c["id"]: c["text"] for c in src["clauses"]}
        for k, v in out["clauses"].items():
            self.assertIn(k, ids)
            self.assertFalse(k.startswith("eu_gmp/annex1/"), k)
            for it in v.get("items") or {}:
                self.assertTrue(any(p.strip().startswith(it) for p in texts[k].split("\n\n")), (k, it))


class AnnexCollect(unittest.TestCase):
    """Annex 11·15 의 번호 꼴 — 대문자 절 제목 끝 마침표 제거 · 장 번호 앞 묶음 제목을 path 에."""

    def P(self, text):
        return (text, ctc.Line(0, 0, 0, 0, 11, text), False)

    def test_upper_heading_dot(self):
        self.assertEqual(ctc._UPPER_HEAD_DOT.sub(r"\1", "3. QUALIFICATION STAGES FOR EQUIPMENT, FACILITIES, UTILITIES AND SYSTEMS."),
                         "3. QUALIFICATION STAGES FOR EQUIPMENT, FACILITIES, UTILITIES AND SYSTEMS")
        self.assertEqual(ctc._UPPER_HEAD_DOT.sub(r"\1", "3.8. IQ should be performed."), "3.8. IQ should be performed.")

    def test_group_heading_kept_in_path(self):
        paras = [self.P(t) for t in ("Principle", "This annex applies.", "Project Phase", "1. Validation",
                                     "1.1 The validation documentation should cover it.",
                                     "Operational Phase", "2. Data", "Systems should check data.")]
        res = ctc.split_clauses(paras, principle=True, top_mode="any")
        by = {c["number"]: c for c in res["clauses"]}
        self.assertEqual(by["1"]["path"], ["Project Phase"])
        self.assertEqual(by["2"]["path"], ["Operational Phase"])
        self.assertEqual(by["1.1"]["path"], ["1. Validation"])

    def test_group_heading_only_when_right_before_top_number(self):
        """[12-17 w3] 장 번호 바로 앞 문단일 때만 묶음 제목(path). 앞 장 안의 소제목을 다음 장이 물려받지 않는다
        (Annex 17 '5. Glossary' ← 'Sterilization Process', Annex 15 '4.' ← 'Performance qualification (PQ)')."""
        paras = [self.P(t) for t in ("1. Release", "1.1 Release text here.", "Sterilization Process",
                                     "1.2 More text here.", "2. Glossary", "2.1 Terms here.")]
        res = ctc.split_clauses(paras, top_mode="any")
        by = {c["number"]: c for c in res["clauses"]}
        self.assertEqual(by["2"]["path"], [])
        self.assertIn("Sterilization Process", by["1.2"]["path"])

    def test_two_level_heading_annex12(self):
        """[12-17 w3] Annex 12 — 'Commissioning of the plant' / 'General' / '12.' 처럼 제목이 두 단이면 둘 다 path.
        바깥 제목이 앞 조항 본문 끝에 붙으면 안 된다."""
        paras = [self.P(t) for t in ("1. Text of one.", "Commissioning of the plant", "General",
                                     "2. Text of two.")]
        ctc._TWO_HEAD[0] = True
        try:
            res = ctc.split_clauses(paras, top_mode="any")
        finally:
            ctc._TWO_HEAD[0] = False
        by = {c["number"]: c for c in res["clauses"]}
        self.assertEqual(by["1"]["text"], "Text of one.")
        self.assertEqual(by["2"]["path"], ["Commissioning of the plant", "General"])

    def test_committed_annexes(self):
        obj = json.loads(m.CLAUSES.read_text(encoding="utf-8"))
        keys = [d["key"] for d in obj["docs"]]
        # [12-17 w3] Annex 12·14·17 추가(번호 순서). [12-18 w4] Annex 7·10·21 추가.
        self.assertEqual(keys[9:], ["annex1", "annex2", "annex3", "annex6", "annex7", "annex8", "annex9", "annex10", "annex11", "annex12",
                                    "annex13", "annex14", "annex15", "annex16", "annex17", "annex19", "annex21"])
        n = {k: sum(1 for c in obj["clauses"] if c["doc"] == k) for k in keys[10:]}
        self.assertEqual(n, {"annex2": 109, "annex3": 52, "annex6": 47, "annex8": 6, "annex9": 10, "annex11": 39, "annex13": 28, "annex15": 117,
                             "annex16": 60, "annex19": 46, "annex12": 48, "annex14": 61, "annex17": 36,
                             "annex7": 17, "annex10": 10, "annex21": 29})

    def test_w4_running_head_footnotes_and_page_break(self):
        """[12-18 w4] 쪽 장식·각주·쪽 넘김이 본문을 망가뜨리지 않는다.
        · 옛 부속서 쪽 머리 'I Annex 8 Sampling of … ______' 는 본문이 아니다(annex8/3·annex10/5 에 붙어 국문에까지 옮겨졌다).
        · Annex 7 의 'Principle Because …' 를 떼어 각주 1·2 가 본문이 아니라 notes 로, 표 각주 3·4 는 표가 있는 Principle 로.
        · Annex 21 의 '… of Chapter' / '4 of the EU GMP Guide.' 는 한 문장(4 가 조항 번호가 아니다)."""
        obj = json.loads(m.CLAUSES.read_text(encoding="utf-8"))
        by = {c["id"]: c for c in obj["clauses"]}
        for c in obj["clauses"]:
            self.assertNotRegex(c["text"], r"_{5,}", c["id"])
        p7 = by["eu_gmp/annex7/principle"]
        self.assertEqual([n.split()[0] for n in p7["notes"]], ["1", "2", "3", "4"])
        self.assertNotIn("Throughout the annex", p7["text"])
        self.assertEqual(by["eu_gmp/annex7/1"]["notes"], [])
        self.assertEqual(by["eu_gmp/annex7/1"]["path"], ["Premises & Equipment", "Storage areas"])
        self.assertIn("Chapter 4 of the EU GMP Guide", by["eu_gmp/annex21/5-2"]["text"])
        self.assertNotIn("eu_gmp/annex21/4-of", by)

    def test_annex13_margin_line_numbers_dropped(self):
        """[12-16 4차] Annex 13 자리의 IMP 세부 지침은 왼쪽 여백에 줄 번호(1~565)를 찍었다 — 본문에 섞이면 안 된다.
        MHRA 문단 번호는 옛 Annex 13 기준이라 문서 단위로만 센다."""
        obj = json.loads(m.CLAUSES.read_text(encoding="utf-8"))
        by = {c["number"]: c for c in obj["clauses"] if c["doc"] == "annex13"}
        self.assertEqual(by["2.1"]["title"], "Product specification file")
        self.assertTrue(by["2.1"]["text"].startswith("Products specification file, in light of Article 2(3) of Commission Delegated Regulation"))
        self.assertIn("ii. Manufacturing methods;", by["2.1"]["text"])
        self.assertEqual(by["Glossary"]["title"], "GLOSSARY OF TERMS APPLICABLE TO THESE GUIDELINES")
        self.assertIn("annex13", m.NO_PARA_DOCS)
        f = json.loads(m.OUT.read_text(encoding="utf-8"))
        self.assertEqual(f["report"]["by_doc"]["annex13"]["clauses_with_counts"], 0)
        self.assertEqual(f["report"]["by_doc"]["annex13"]["mhra_xlsx"], 102)

    def test_annex2_structure(self):
        """[12-16 3차] Annex 2 — Part A 1~70(원문에 37·44 없음), Part B 는 절마다 번호가 다시 시작해 'B1.1' 꼴,
        여백 번호가 본문 속으로 밀렸던 9·14 는 제 조항으로, 범위 표(Table 1)는 front_matter 로."""
        obj = json.loads(m.CLAUSES.read_text(encoding="utf-8"))
        by = {c["number"]: c for c in obj["clauses"] if c["doc"] == "annex2"}
        part_a = [n for n in by if n.isdigit()]
        self.assertEqual(sorted(map(int, part_a)), [n for n in range(1, 71) if n not in (37, 44)])
        self.assertTrue(by["9"]["text"].startswith("For finishing (secondary) operations"))
        self.assertNotIn(" 9. ", by["9"]["text"])
        self.assertTrue(by["14"]["text"].startswith("Primary containment"))
        self.assertIn("ensure the prevention of escape", by["14"]["text"])
        self.assertEqual(by["B1.1"]["slug"], "b1-1")
        self.assertEqual(by["B4.5"]["path"][-1], "B4. VACCINES")
        self.assertIn("Zoonosis", by["Glossary"]["text"])
        doc = next(d for d in obj["docs"] if d["key"] == "annex2")
        self.assertIn("Table 1. Illustrative guide", doc["front_matter"])
        self.assertNotIn("Table 1. Illustrative guide", by["Scope"]["text"])

    def test_annex2_front_table(self):
        """표 1 — 공식 PDF 3~4쪽과 맞춘 값(2026-12-24). 회색(g)은 이 지침을 적용하는 단계."""
        doc = next(d for d in json.loads(m.CLAUSES.read_text(encoding="utf-8"))["docs"] if d["key"] == "annex2")
        t, = doc["front_tables"]
        paras = doc["front_matter"].split("\n\n")
        self.assertEqual(paras[t["at"]], ctc.table_text(t["rows"]))
        self.assertEqual(paras[t["at"] - 1], "Table 1. Illustrative guide to manufacturing activities within the scope of Annex 2.")
        self.assertEqual(paras[t["foot"]:], ["Increasing GMP requirements", "See Glossary for explanation of acronyms."])
        self.assertEqual([c.get("cs", 1) for c in t["rows"][0]], [1, 1, 4])
        self.assertEqual(["".join("g" if c.get("fill") else "." for c in r) for r in t["rows"][1:]],
                         ["..gggg"] * 4 + ["..g.gg", "..gggg", "...ggg"])
        self.assertEqual(t["rows"][1][1]["t"], "Heparins, insulin, enzymes, proteins, allergen extract, immunosera,")
        self.assertEqual([r[0]["t"] for r in t["rows"][3:6]], ["3. Biotech-nology - fermentation/ cell culture",
                                                              "4. Animal sources: transgenic", "5. Plant sources: transgenic"])
        self.assertEqual(t["rows"][5][3]["t"], "Growing, harvesting[9]")

    def test_line_break_hyphens_resolved_only_in_new_docs(self):
        """[12-16 3차] 'com-\\npetent' 같은 음절 끊김 하이픈은 빼고 'mix-up' 같은 원래 하이픈은 남긴다(새 문서만)."""
        obj = json.loads(m.CLAUSES.read_text(encoding="utf-8"))
        a19 = " ".join(c["text"] for c in obj["clauses"] if c["doc"] == "annex19")
        for broken in ("com-petent", "identi-cally", "sec-tion", "packag-ing", "\u00ad"):
            self.assertNotIn(broken, a19)
        self.assertIn("competent", a19)
        # [12-18] 2026 개정판엔 'mix-up' 이 없다 — 같은 뜻(원래 하이픈은 남긴다)을 개정판 낱말로 본다.
        # 'each re-' / 'packaging' 처럼 줄 끝에서 끊긴 접두사 하이픈도 공백 없이 남는다.
        self.assertIn("re-packaging operation", a19)
        self.assertNotIn("re- packag", a19)
        by = {c["number"]: c for c in obj["clauses"] if c["doc"] == "annex19"}
        self.assertEqual((by["1"]["title"], by["10"]["title"][:28]), ("Scope", "Reference and Retention Samp"))

    def test_annex19_2026_revision(self):
        """[12-18] Annex 19 를 2026 개정판(C(2026) 4135)으로 바꿨다. 절 번호는 왼쪽 칸에 1pt 낮게 찍혀 있어
        x 순서로 잇지 않으면 '… Detailed 1.2' 처럼 본문 끝에 붙고, 쪽 위의 '1.' 은 쪽 머리로 버려졌다."""
        obj = json.loads(m.CLAUSES.read_text(encoding="utf-8"))
        doc = next(d for d in obj["docs"] if d["key"] == "annex19")
        self.assertIn("c2026-4135", doc["url"])
        self.assertIn("applicable as of 24 September 2026", doc["version"])
        self.assertIn("replaces the 2005 version", doc["version"])
        by = {c["number"]: c for c in obj["clauses"] if c["doc"] == "annex19"}
        self.assertEqual([n for n in by if "." not in n], [str(i) for i in range(1, 11)])
        self.assertTrue(by["1.2"]["text"].startswith("Specific requirements"))
        self.assertTrue(by["1.2"]["text"].endswith("investigational medicinal products."))
        self.assertTrue(by["9"]["title"].endswith("Parallel Traded Products"))
        self.assertEqual(by["9"]["text"], "")
        self.assertIn("9.5.4", by)
        for c in by.values():
            self.assertNotRegex(c["text"], r"\s\d+(\.\d+)+\s*$", c["number"])

    def test_x_order_merge_only_where_enabled(self):
        """[12-18] 같은 기준선 병합의 x 순서 규칙은 켠 문서(EU_X_ORDER)에서만 — 다른 문서의 원문 해시는 그대로."""
        L = ctc.Line
        raw = [L(0, 100.4, 110, 107, 12, "Text of the clause"), L(0, 101.2, 111, 71, 12, "1.2"),
               L(0, 842, 842, 0, 0, "\x00PAGE_END")]
        self.assertEqual(ctc.finalize_lines(list(raw))[0].text, "Text of the clause 1.2")
        ctc._X_ORDER_MERGE[0] = True
        try:
            self.assertEqual(ctc.finalize_lines(list(raw))[0].text, "1.2 Text of the clause")
        finally:
            ctc._X_ORDER_MERGE[0] = False

    def test_annex16_sections(self):
        """[12-16 2차] Annex 16 — 머리 절 두 개·1.1(왼쪽 여백 번호)·마침표 든 절 제목·부록 I·II 가 제자리에."""
        obj = json.loads(m.CLAUSES.read_text(encoding="utf-8"))
        by = {c["number"]: c for c in obj["clauses"] if c["doc"] == "annex16"}
        self.assertEqual(list(by)[:4], ["Scope", "General principles", "1", "1.1"])
        self.assertTrue(by["1.1"]["text"].startswith("Each batch of finished product must be certified"))
        self.assertNotIn("1.1.", by["1.1"]["text"])
        self.assertEqual(by["2"]["title"], "RELYING ON GMP ASSESSMENTS BY THIRD PARTIES, E.G. AUDITS")
        self.assertTrue(by["2"]["text"].startswith("In some cases"))
        self.assertEqual([k for k in by if k.startswith("Appendix")], ["Appendix I", "Appendix II"])
        self.assertNotIn("6", by)          # 부록의 번호 목록을 조항으로 세지 않는다
        self.assertEqual(by["1.5.1"]["notes"][0][:12], "1 Informatio")


if __name__ == "__main__":
    unittest.main()
