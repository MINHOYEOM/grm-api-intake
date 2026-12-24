"""FDA 가이던스 추가 3건(품질 시스템 2006·무균 공정 2004·품질 계약 2016) — 조항 구조 고정(네트워크·PDF 없음).

파서 보강(부록·참고문헌·표·각주 표지 확인)은 문서 사양 플래그로만 켜진다. 이 시험은 그 결과가 정적 데이터에
실제로 실렸는지 본다: 부록이 XII 에 섞이지 않고, 참고문헌이 가짜 조항으로 쪼개지지 않고, 표가 행 단위로 남는지.
"""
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

DATA = Path(__file__).resolve().parent.parent / "web" / "data" / "clauses" / "fda_guidance.json"


def _doc(key: str) -> dict[str, dict]:
    obj = json.loads(DATA.read_text(encoding="utf-8"))
    return {c["number"]: c for c in obj["clauses"] if c["doc"] == key}


class UnderlinedSignTest(unittest.TestCase):
    """밑줄 그은 '>' 는 '≥' 다 — 글자만 뽑으면 선이 사라져 한도의 뜻이 바뀐다."""

    def test_table1_sign_matches_the_official_pdf(self):
        """원문 표 1 의 셋째 칸(대표가 공식 PDF 로 확인, 2026-12-24)과 국문 참고 번역."""
        text = _doc("aseptic-processing")["IV"]["text"]
        self.assertIn(" | ≥ 0.5 µm particles/m³ | ", text)
        outbox = DATA.parents[3] / "translations" / "clause_outbox" / "GD-FDA3-04.json"
        self.assertIn(" | ≥ 0.5 µm 입자/m³ | ", outbox.read_text(encoding="utf-8"))

    def test_reader_keeps_the_line_under_the_sign(self):
        from unittest import mock
        import fitz
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 100), "> 0.5 and > 9", fontsize=12)          # 앞의 것만 밑줄
        page.insert_text((72, 140), "< 100 CFU", fontsize=12)              # 밑줄 없음
        page.insert_text((72, 180), "< 7 days", fontsize=12)
        page.insert_text((72, 220), "a > b whole line", fontsize=12)       # 문장 전체 밑줄은 부등호가 아니다
        for x0, x1, y in ((72, 79, 101.5), (72, 79, 181.5), (72, 160, 221.5)):
            page.draw_line((x0, y), (x1, y), width=0.6)
        saved = fitz.open(stream=doc.tobytes(), filetype="pdf")
        with mock.patch.object(fitz, "open", return_value=saved):      # 파일을 만들지 않는다
            rows = [r["t"] for r in g.pdf_rows(Path("x.pdf"))]
        self.assertEqual(rows, ["≥ 0.5 and > 9", "< 100 CFU", "≤ 7 days", "a > b whole line"])


class Fda3StructureTest(unittest.TestCase):
    def test_specs_registered(self):
        keys = {d["key"] for d in g.DOCS if d["source"] == "fda_guidance"}
        self.assertTrue({"quality-systems", "aseptic-processing", "quality-agreements"} <= keys)

    def test_quality_systems_references_and_tables(self):
        qs = _doc("quality-systems")
        self.assertFalse([n for n in qs if re.fullmatch(r"V\.\d+", n)], "참고문헌 번호가 V 의 하위 조항으로 쪼개졌다")
        refs = qs["References"]["text"].split("\n\n")
        self.assertEqual(len(refs), 25)
        self.assertEqual([int(re.match(r"(\d+)\.", p).group(1)) for p in refs], list(range(1, 26)))
        self.assertIn("Glossary", qs)
        rows = [p for c in qs.values() for p in c["text"].split("\n\n") if p.startswith("Quality System Element: ")]
        self.assertGreaterEqual(len(rows), 19)          # 대응표 4장(경영·자원·제조·평가)의 행
        self.assertTrue(any("§ 211.22(d)" in p for p in rows))

    def test_aseptic_appendices_footnotes_and_table(self):
        ap = _doc("aseptic-processing")
        for n in ("IV.D.1", "IV.D.2", "Appendix 1", "Appendix 2", "Appendix 3", "References",
                  "Relevant Guidance Documents", "Glossary"):
            self.assertIn(n, ap)
        self.assertNotIn("APPENDIX", ap["XII"]["text"], "부록이 XII 에 섞였다")
        self.assertLess(len(ap["XI.A"]["notes"]), 5, "작은 글씨 인용·표가 각주로 오인됐다")
        rows = [p for p in ap["IV"]["text"].split("\n\n") if p.count(" | ") == 4]
        self.assertEqual(len(rows), 5)                   # 표 1: 머리글 + 등급 4행
        self.assertIn("3,520", "".join(rows))
        self.assertIn("10⁷ organisms per cm²", ap["IX.B"]["text"])   # 거듭제곱은 각주 표지가 아니다
        self.assertEqual(ap["XI.A"]["notes"], ["21. ."])   # 원문 각주 21 은 본문 없이 '.' 만 인쇄돼 있다
        self.assertNotIn(".", ap["XI.B"]["text"].split("\n\n"), "빈 각주의 '.' 줄이 본문 문단으로 샜다")

    def test_quality_agreements_outline(self):
        qa = _doc("quality-agreements")
        self.assertEqual(list(qa), ["Notice", "I", "II", "III", "IV", "IV.A", "IV.B", "IV.B.1", "IV.B.2",
                                    "V", "V.A", "V.B", "V.C", "VI"])
        self.assertIn("Case 1:", qa["V.A"]["text"])
        heads = [p for p in qa["IV.B.1"]["text"].split("\n\n") if re.fullmatch(r"[a-f]\. [A-Z].{2,60}", p)]
        self.assertEqual([h[0] for h in heads], list("abcdef"), "쪽 넘김에서 소제목 d. 가 앞 문단에 붙었다")


if __name__ == "__main__":
    unittest.main()


class Fda3GlossaryLinkTest(unittest.TestCase):
    """용어 카드 → FDA 추가 3건 조항 연결: 그 조항 원문(영어)에 카드 용어(또는 영문 별칭)가 실제로 나올 때만.
    조항 주제와 맞는 카드만 손으로 골랐다(2026-12-20). 이 시험은 '원문에 없는 용어 연결'을 막는다."""

    PREFIX = re.compile(r"^FDA (Quality Systems|Aseptic Processing|Quality Agreements) Guidance ")
    # 원문에 쓰인 표기가 카드 표제·별칭과 다른 짝(원문 낱말로 확인)
    SURFACE = {"self-inspection": "internal audit", "outsourced-activities": "outsourc",
               "senior-management": "senior management", "aseptic-process-simulation": "media fill",
               "filter-integrity-test": "integrity test", "container-closure": "closure",
               "critical-zone": "critical area", "growth-promotion-test": "growth promotion",
               "personnel-monitoring": "personnel", "quality-planning": "plan",
               "quality-objectives": "objectives", "quality-policy": "polic",
               "pressure-differential": "pressure differential", "sterilising-grade-filter": "steriliz"}

    def test_reference_chips_resolve_to_the_official_guidance_page(self):
        """용어사전 '관련 조항' 칩이 FDA 공식 가이던스 페이지로 이어진다(무링크 칩 금지)."""
        import render
        cats = render._load_reg_ref_catalogs()
        gl = json.loads((ROOT / "web" / "data" / "glossary.json").read_text(encoding="utf-8"))
        want = {"Quality Systems": "quality-systems-approach-pharmaceutical",
                "Aseptic Processing": "sterile-drug-products-produced-aseptic-processing",
                "Quality Agreements": "contract-manufacturing-arrangements-drugs-quality-agreements"}
        n = 0
        for t in gl:
            for r in t.get("reg_refs") or []:
                m = self.PREFIX.match(r) if isinstance(r, str) else None
                if not m:
                    continue
                url = render._reg_ref_url(r, cats)
                self.assertTrue(url.startswith("https://www.fda.gov/"), (t["id"], r, url))
                self.assertIn(want[m.group(1)], url, (t["id"], r))
                n += 1
        self.assertGreaterEqual(n, 25)

    def test_each_link_is_in_the_clause_original_and_lists_the_term(self):
        import clause_text_page as ct
        view = ct.build(ct.load_sources())
        gl = json.loads((ROOT / "web" / "data" / "glossary.json").read_text(encoding="utf-8"))
        text = {c["href"]: c for d, c in ct.pages(view)}
        by = ct.terms_by_href(view, gl, "ko")
        n = 0
        for t in gl:
            for r in t.get("reg_refs") or []:
                if not (isinstance(r, str) and self.PREFIX.match(r)):
                    continue
                h = ct.ref_href(view, r)
                self.assertTrue(h, (t["id"], r))
                en = " ".join(text[h]["paras"]).lower()
                word = self.SURFACE.get(t["id"], re.sub(r"\s*\([^)]*\)", "", t["term_en"]).lower())
                word = word.replace("isation", "ization").replace("ising", "izing")   # 카드는 영국식, FDA 는 미국식
                self.assertIn(word, en, (t["id"], r))
                self.assertIn(t["id"], [x["id"] for x in by[h]], (t["id"], r))
                n += 1
        self.assertGreaterEqual(n, 25)
