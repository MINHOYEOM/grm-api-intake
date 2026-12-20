"""FDA 가이던스 추가 3건(품질 시스템 2006·무균 공정 2004·품질 계약 2016) — 조항 구조 고정(네트워크·PDF 없음).

파서 보강(부록·참고문헌·표·각주 표지 확인)은 문서 사양 플래그로만 켜진다. 이 시험은 그 결과가 정적 데이터에
실제로 실렸는지 본다: 부록이 XII 에 섞이지 않고, 참고문헌이 가짜 조항으로 쪼개지지 않고, 표가 행 단위로 남는지.
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import clause_guidance_collect as g

DATA = Path(__file__).resolve().parent.parent / "web" / "data" / "clauses" / "fda_guidance.json"


def _doc(key: str) -> dict[str, dict]:
    obj = json.loads(DATA.read_text(encoding="utf-8"))
    return {c["number"]: c for c in obj["clauses"] if c["doc"] == key}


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
