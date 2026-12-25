"""식약처 별표 PDF 의 위첨자가 평평하게 풀려 10⁷ 이 107 로 읽히던 것, 숫자로 시작한 줄이 문장을 끊던 것."""
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import clause_text_collect as collect  # noqa: E402

try:
    import fitz
except ImportError:  # 수집할 때만 쓰는 도구
    fitz = None


def _clauses() -> list[dict]:
    return json.loads((ROOT / "web/data/clauses/mfds_gmp.json").read_text(encoding="utf-8"))["clauses"]


class SuperscriptTest(unittest.TestCase):
    @staticmethod
    def _span(text: str, size: float, y: float) -> dict:
        return {"chars": [{"c": ch} for ch in text], "size": size, "origin_y": y}

    def test_only_raised_powers_and_units_change(self) -> None:
        body = self._span("본문", 12, 300)
        up, down = (lambda t: self._span(t, 7.7, 295)), (lambda t: self._span(t, 7.7, 303))
        self.assertEqual(collect.raised_number("최소 10", up("7"), body), "⁷")
        self.assertEqual(collect.raised_number("(SAL)이 10", up("-6"), body), "⁻⁶")
        self.assertEqual(collect.raised_number("CFU/cm", up("2"), body), "²")
        for before, span in (("시간 및 F", down("0")), ("log", down("10")), ("규정", up("1")), ("4hours", up("주1)")),
                             ("210", up("7")), ("최소 10", self._span("7", 12, 295)), ("최소 10", down("7"))):
            with self.subTest(before):
                self.assertEqual(collect.raised_number(before, span, body), "")

    @unittest.skipIf(fitz is None, "PyMuPDF 없음")
    def test_a_pdf_line_keeps_the_power(self) -> None:
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 100), "at least 10", fontsize=12)
        x = 72 + fitz.get_text_length("at least 10", fontsize=12)
        page.insert_text((x, 95), "7", fontsize=7.7)
        page.insert_text((x + 5, 100), " CFU", fontsize=12)
        text = " ".join(l.text for l in collect.kor_pdf_lines(doc.tobytes()))
        self.assertIn("10⁷", text)

    def test_spacing_step_still_matches_the_official_file(self) -> None:
        self.assertEqual(collect.respace("최소10⁷ CFU/cm²의농도", ["최소 107 CFU/cm2의 농도"]), ("최소 10⁷ CFU/cm²의 농도", 0))


class NegativePowerTest(unittest.TestCase):
    """10⁻⁶ 이 10-6 으로 풀리지 않는다 — EU·FDA 원문 추출기 두 개와 저장된 자료."""

    def test_only_a_negative_power_of_ten_changes(self) -> None:
        for minus in "-−–":
            self.assertEqual(collect.raised_minus("(SAL) ≤10", f"{minus}6"), "⁻⁶")
        self.assertEqual(collect.raised_minus("less than 1 x 10", "-6 "), "⁻⁶ ")
        for before, text in (("210", "-6"), ("page 3", "-6"), ("10", "6"), ("10", "-6 to"), ("", "-6")):
            with self.subTest(before=before, text=text):
                self.assertEqual(collect.raised_minus(before, text), text)

    @unittest.skipIf(fitz is None, "PyMuPDF 없음")
    def test_both_extractors_keep_the_raised_power(self) -> None:
        import clause_guidance_collect as guidance

        def pdf(raised: bool):
            doc = fitz.open()
            page = doc.new_page()
            page.insert_text((72, 300), "a sterility assurance level of 10", fontsize=12)
            x = 72 + fitz.get_text_length("a sterility assurance level of 10", fontsize=12)
            page.insert_text((x, 295 if raised else 300), "-6", fontsize=7.7 if raised else 12)
            page.insert_text((x + 12, 300), " or better", fontsize=12)
            return doc
        row_reader = next(f for f in vars(guidance).values() if getattr(f, "__code__", None)
                          and "raised_minus" in f.__code__.co_names + f.__code__.co_varnames)
        for raised, want in ((True, "10⁻⁶"), (False, "10-6")):
            for read in (lambda: " ".join(l.text for l in collect.pdf_lines(Path("x.pdf"))),
                         lambda: " ".join(r["t"] for r in row_reader(Path("x.pdf")))):
                doc = pdf(raised)
                with mock.patch.object(fitz, "open", return_value=doc):
                    self.assertIn(want, read())

    def test_no_stored_clause_or_translation_has_a_flattened_power(self) -> None:
        flat = re.compile(r"(?:[x×≤≥<] ?|(?:of|than|to) )10[-−–]\d{1,2}(?![\d.%]| ?(?:%|°|days|years|min))")
        # FDA 무균공정 지침 두 곳 — 공식 파일을 아직 다시 보지 못해 그대로 둔다. 고치면 이 목록에서 뺀다.
        waiting = {"IX.C.1", "Glossary"}
        found = set()
        for path in sorted((ROOT / "web/data/clauses").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            for c in (data.get("clauses") if isinstance(data, dict) and isinstance(data.get("clauses"), list) else []):
                if flat.search(c.get("text") or ""):
                    found.add((path.name, c["doc"], c["number"]))
        self.assertEqual(found, {("fda_guidance.json", "aseptic-processing", n) for n in waiting})

    def test_annex1_values_translation_and_definition_agree(self) -> None:
        g = next(c for c in json.loads((ROOT / "web/data/clauses/eu_gmp.json").read_text(encoding="utf-8"))["clauses"]
                 if c["id"] == "eu_gmp/annex1/glossary")
        for part in ("(SAL) ≤10⁻⁶ but", "1 x 10⁻⁶ (one in a million)"):
            self.assertIn(part, g["text"])
        self.assertEqual((g["chars"], g["sha"]), (len(g["text"]), collect._sha(g["text"])))
        ko = json.loads((ROOT / "translations/clause_outbox/CL-EU-annex1-20.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(ko["sha"], g["sha"])                    # 번역이 지금 원문과 짝이다
        self.assertEqual(ko["text_ko"].count("10⁻⁶"), g["text"].count("10⁻⁶"))
        self.assertNotIn("10-6", ko["text_ko"])


class WrappedNumberTest(unittest.TestCase):
    def _paras(self, *rows: "tuple[str, float]") -> list[str]:
        full = [("이 별표에서 쓰는 말의 뜻은 다음과 같", 500.0)] * 3
        lines = [collect.Line(0, 0, 0, 0, 10, t, x1=x) for t, x in [("1. 용어", 100.0), *full, *rows]]
        return collect.split_kor_byl(lines)["clauses"][0]["text"].split("\n\n")

    def test_a_number_that_continues_the_sentence_is_joined(self) -> None:
        got = self._paras(("다.", 60.0), ("가. 이 경우 별표 ", 500.0), ("17 제3.3호를 대체한다.", 300.0))
        self.assertEqual(got[-1], "가. 이 경우 별표 17 제3.3호를 대체한다.")

    def test_a_numbered_line_after_a_finished_sentence_still_opens(self) -> None:
        for head in ("2. 이 항목은 새 문단이다.", "12 새 문단이다."):
            with self.subTest(head):
                self.assertEqual(self._paras(("다.", 60.0), ("가. 끝난 문장이다.", 300.0), (head, 300.0))[-1], head)
        self.assertEqual(self._paras(("다.", 60.0), ("가. 서류를 갖출 것", 300.0), ("12 새 문단", 300.0))[-1], "12 새 문단")
        self.assertEqual(self._paras(("다.", 60.0), ("가. 다음 각 호를 포함", 300.0), ("2. 둘째 항목이다.", 300.0))[-1], "2. 둘째 항목이다.")


class StoredTextTest(unittest.TestCase):
    def test_no_flattened_power_or_broken_sentence_is_left(self) -> None:
        flat = re.compile(r"\b10-\d\b(?!-)|\b10[2-9] ?CFU|\bcm[23]\b")
        broken = re.compile(r"[가-힣]\n\n\d+ (?=\S)")
        for c in _clauses():
            text = c.get("text") or ""
            with self.subTest(c["id"]):
                self.assertIsNone(flat.search(text))
                for m in broken.finditer(text):
                    self.assertRegex(text[:m.start() + 1], collect._KO_ENDED)

    def test_official_values_and_fingerprint(self) -> None:
        c = next(c for c in _clauses() if c["id"] == "mfds_gmp/byl1/11")
        for part in ("최소 10⁷ CFU/cm²의 농도", "이란 10⁻⁶으로", "1 × 10⁻⁶ (백만분의 일)", "(SAL)이 10⁻⁶ 이하", "적어도 12 log10 감소", "cm³ 당 CFU"):
            self.assertIn(part, c["text"])
        for c in _clauses():
            if c["id"] in ("mfds_gmp/byl1/11", "mfds_gmp/byl2-2/6-1"):
                self.assertEqual((c["chars"], c["sha"]), (len(c["text"]), collect._sha(c["text"])))


if __name__ == "__main__":
    unittest.main()
