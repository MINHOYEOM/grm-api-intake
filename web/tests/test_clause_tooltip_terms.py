"""조항 원문 용어 툴팁 오정의 회귀 가드 (2026-12-15, 211.22 실측 두 건).

① '품질관리부서'의 앞머리 '품질관리'에 품질관리(QC 활동) 정의가 붙었다.
② '함량·역가시험'이 '·'로 쪼개져 '함량'(strength)에 정량시험(assay) 정의가 붙었다.
문서·브리프 경로(`link_terms_in_text`)는 바뀌지 않아야 한다.
"""
import json
import pathlib
import sys
import unittest

WEB = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))

import render  # noqa: E402


class ClauseTooltipTerms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        terms = json.loads((WEB / "data" / "glossary.json").read_text(encoding="utf-8"))
        cls.defs = {t["id"]: (t.get("easy_ko") or "x") for t in terms}
        cls.index = [(s, tid) for s, tid in render.build_doc_term_link_index(terms, "ko")
                     if (s, tid) not in render.CLAUSE_TOOLTIP_SURFACE_DENY]

    def _render(self, text):
        return str(render.clause_term_paragraphs([text], self.index, self.defs, "../", set(), "ko")[0])

    def test_compound_head_is_not_linked(self):
        html = self._render("품질관리부서는 모든 원료를 승인한다.")
        self.assertNotIn('>품질관리</a>', html)

    def test_standalone_term_still_linked(self):
        html = self._render("품질관리 활동을 문서로 남긴다.")
        self.assertIn('>품질관리</a>', html)

    def test_strength_is_not_assay(self):
        html = self._render("의약품의 확인, 함량, 품질 및 순도에 영향을 주는 절차")
        self.assertNotIn("glossary/assay/", html)

    def test_document_path_unchanged(self):
        # 문서 경로는 거부 규칙을 쓰지 않는다 — 종전과 같은 자리에 링크가 걸린다.
        full = render.build_doc_term_link_index(
            json.loads((WEB / "data" / "glossary.json").read_text(encoding="utf-8")), "ko")
        sel = [(s, t) for s, t in full if s == "품질관리"]
        html = str(render.link_terms_in_text("품질관리부서는", sel, "../", set()))
        self.assertIn(">품질관리</a>", html)


if __name__ == "__main__":
    unittest.main()
