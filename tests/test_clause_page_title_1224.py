"""조항 페이지 <title> — 번호 뒤에 화면에 보이는 공식 제목(없으면 바로 위 소제목)을 붙인다."""
import collections
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "web"), str(ROOT)]
import render  # noqa: E402


class ClauseTitleSubjectTest(unittest.TestCase):
    def subject(self, lang="en", **clause):
        return render.clause_title_subject(clause, lang)

    def test_own_title_wins_and_korean_page_uses_the_korean_title(self):
        c = {"title": "Production record review.", "title_ko": "제조기록 검토", "path": ["Subpart J"]}
        self.assertEqual(self.subject(**c), "Production record review")
        self.assertEqual(self.subject("ko", **c), "제조기록 검토")

    def test_nearest_heading_is_used_without_its_number_or_footnote_mark(self):
        self.assertEqual(self.subject(title="", path=["4. Premises", "Cleanroom qualification[1]"]), "Cleanroom qualification")
        self.assertEqual(self.subject(title="", path=["2. Introduction"]), "Introduction")
        self.assertEqual(self.subject(title="", path=["B3. ANIMAL IMMUNOSERA PRODUCTS"]), "ANIMAL IMMUNOSERA PRODUCTS")

    def test_nothing_is_invented(self):
        self.assertEqual(self.subject(title="", path=[]), "")

    def test_a_title_already_in_the_number_is_not_repeated(self):
        self.assertEqual(self.subject(code="ICH Q10 Annex 2", title="Annex 2"), "")
        self.assertEqual(self.subject(code="FDA Process Validation Glossary", title="GLOSSARY"), "")
        self.assertEqual(self.subject(code="EU GMP Annex 1 2.1", title="Principle"), "Principle")

    def test_every_title_is_unique_and_made_of_text_on_the_page(self):
        ct = render.clause_text_page
        sources = ct.load_sources()
        for lang in ("ko", "en"):
            seen, with_subject = collections.Counter(), 0
            for _, c in ct.pages(ct.build(ct.for_lang(sources, lang))):
                subject = render.clause_title_subject(c, lang)
                seen[f"{c['code']} {subject}"] += 1
                visible = [c.get("title") or "", *(c.get("path") or [])] + ([c.get("title_ko") or ""] if lang == "ko" else [])
                shown = " ".join(" ".join(visible).split())
                for word in subject.split():
                    self.assertIn(word, shown, c["href"])
                self.assertFalse(subject and c["code"].casefold().endswith(subject.casefold()), c["code"])
                has_source = any(v.strip() and not c["code"].casefold().endswith(v.strip().rstrip(".").casefold())
                                 for v in visible)
                self.assertEqual(bool(subject), has_source, c["href"])
                with_subject += bool(subject)
            self.assertEqual([t for t, n in seen.items() if n > 1], [], lang)
            self.assertGreater(with_subject, len(seen) * 0.8, lang)


if __name__ == "__main__":
    unittest.main()
