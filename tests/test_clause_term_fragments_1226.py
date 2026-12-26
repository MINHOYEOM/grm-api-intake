"""조항 본문의 핵심 용어: 이름에서 괄호를 떼어 만든 토막이 다른 뜻의 낱말에 붙지 않는다 (2026-12-26)."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "web")]

import clause_text_page as ctp  # noqa: E402

TERMS = json.loads((ROOT / "web/data/glossary.json").read_text(encoding="utf-8"))
WORD = r"(?<![A-Za-z0-9가-힣])%s(?![A-Za-z0-9가-힣])"


class FragmentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.surfaces = {lang: ctp._clause_surfaces(TERMS, lang) for lang in ("en", "ko")}

    def _hit(self, tid, text, lang="en"):
        flag = re.I if lang == "en" else 0
        return any(re.search(WORD % rx, text, flag) for rx in self.surfaces[lang][tid].values())

    def test_a_full_name_or_alias_is_never_dropped(self):
        for lang in ("en", "ko"):
            for t in TERMS:
                mine = ctp._term_names(t, lang)
                for s in ctp._term_surfaces(t, lang):
                    if s.lower() in mine:
                        self.assertEqual(self.surfaces[lang][t["id"]].get(s), re.escape(s), (t["id"], s))

    def test_a_fragment_that_is_another_terms_name_goes_to_that_term(self):
        for text, right, wrong in (("qualification of equipment", "qualification", "impurity-qualification"),
                                   ("the average potency", "potency", "assay"),
                                   ("studies under GLP", "good-laboratory-practice", "glp-quality-assurance-unit")):
            with self.subTest(text):
                self.assertTrue(self._hit(right, text))
                self.assertFalse(self._hit(wrong, text))

    def test_ordinary_words_are_not_terms(self):
        for text, wrong in (("(iii) An air supply", "recall-classification"), ("analytical methods", "linearity"),
                            ("analytical methods", "reproducibility"), ("in response to alarms", "linearity"),
                            ("the content of the record", "assay"), ("actual production", "yield"),
                            ("as far as possible", "field-alert")):
            with self.subTest(text):
                self.assertFalse(self._hit(wrong, text))
        for text, wrong in (("공정 책임자는", "responsible-person"), ("연속 공정 확인을", "continuous-manufacturing"),
                            ("재시험 일자", "retesting"), ("2단계 출하 승인", "process-qualification")):
            with self.subTest(text):
                self.assertFalse(self._hit(wrong, text, "ko"))

    def test_the_real_uses_stay(self):
        for text, right in (("a Class III recall", "recall-classification"), ("a field alert report (FAR) of", "field-alert"),
                            ("theoretical yield", "yield"), ("assay results", "assay"), ("linearity", "linearity"),
                            ("qualification of impurities", "impurity-qualification")):
            with self.subTest(text):
                self.assertTrue(self._hit(right, text))
        for text, right in (("(t) 책임자(Responsible person)란", "responsible-person"), ("연속 공정(예: 공기 분리)", "continuous-manufacturing"),
                            ("재시험 결과를", "retesting")):
            with self.subTest(text):
                self.assertTrue(self._hit(right, text, "ko"))

    def test_every_rule_still_names_a_fragment(self):
        """용어 이름이 바뀌어 규칙이 헛돌면 알린다."""
        frags = {(t["id"], s.lower()) for t in TERMS for lang in ("en", "ko")
                 for s in ctp._term_surfaces(t, lang) if s.lower() not in ctp._term_names(t, lang)}
        self.assertEqual(set(ctp.FRAGMENT_RULES) - frags, set())


if __name__ == "__main__":
    unittest.main()
