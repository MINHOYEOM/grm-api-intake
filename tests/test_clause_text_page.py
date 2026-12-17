"""/clauses/ 트리 뷰·근거 조항 해석기(web/clause_text_page.py) — 커밋 정본으로 돈다(네트워크 0)."""
from __future__ import annotations
import re

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))

import clause_text_page as ct  # noqa: E402


class ClauseTextView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = ct.build(ct.load_sources())

    def test_paths_cover_every_text_clause_and_no_heading_only(self):
        paths = ct.tree_paths(self.view)
        self.assertIn("clauses/", paths)
        self.assertIn("clauses/cfr21/211/211-192/", paths)
        self.assertIn("clauses/eu-gmp/annex1/8-123/", paths)
        self.assertIn("clauses/ich/q10/2-7/", paths)
        n_pages = sum(1 for _ in ct.pages(self.view))
        self.assertEqual(n_pages, self.view["total"])
        # 소제목뿐인 번호(Q7 2.1 Principles)는 페이지가 없다 — 빈 페이지 금지.
        self.assertNotIn("clauses/ich/q7/2-1/", paths)

    def test_text_is_not_truncated(self):
        for _d, c in ct.pages(self.view):
            self.assertEqual(sum(len(p) for p in c["paras"]) + 2 * (len(c["paras"]) - 1), c["chars"],
                             c["id"])

    def test_ref_href_resolves_only_when_certain(self):
        h = lambda lab: ct.ref_href(self.view, lab)  # noqa: E731
        self.assertEqual(h("21 CFR 211.192"), "clauses/cfr21/211/211-192/")
        self.assertEqual(h("21 CFR 211.42(c)(10)"), "clauses/cfr21/211/211-42/")
        self.assertEqual(h("21 CFR Part 211"), "clauses/cfr21/211/")
        self.assertEqual(h("21 CFR 211.160–211.194"), "")
        # 세 자리가 아닌 Part(1271·4)도 같은 규칙으로 잇는다.
        self.assertEqual(h("21 CFR 1271.150(c)"), "clauses/cfr21/1271/1271-150/")
        self.assertEqual(h("21 CFR 4.4"), "clauses/cfr21/4/4-4/")
        self.assertEqual(h("21 CFR Part 212"), "clauses/cfr21/212/")
        self.assertEqual(h("ICH Q10 §2.7"), "clauses/ich/q10/2-7/")
        self.assertEqual(h("ICH Q9(R1) §4.4"), "clauses/ich/q9/4-4/")
        self.assertEqual(h("ICH Q7 §§7–11"), "clauses/ich/q7/#c-7")
        self.assertEqual(h("EU GMP Part I Chapter 1 §1.12"), "clauses/eu-gmp/ch1/1-12/")
        self.assertEqual(h("EU GMP Part I Chapter 4"), "clauses/eu-gmp/ch4/")
        self.assertEqual(h("EU GMP Annex 1 §§4.1–4.32"), "clauses/eu-gmp/annex1/#c-4-1")
        self.assertEqual(h("EU GMP Annex 11 §4"), "clauses/eu-gmp/annex11/#c-4")
        self.assertEqual(h("EU GMP Annex 15"), "clauses/eu-gmp/annex15/")
        self.assertEqual(h("EU GMP Annex 16"), "clauses/eu-gmp/annex16/")
        # 부속서 라벨은 실제 생성되는 페이지로 정해진다: 페이지가 있으면 모두 이어지고, 없으면 "".
        paths = ct.tree_paths(self.view)
        have = sorted({m.group(1) for p in paths
                       if (m := re.fullmatch(r"clauses/eu-gmp/annex(\d+)/", p))}, key=int)
        self.assertGreater(len(have), 3, "부속서 문서 페이지를 못 찾았다 — 추출이 깨졌나?")
        for n in have:
            self.assertEqual(h(f"EU GMP Annex {n}"), f"clauses/eu-gmp/annex{n}/",
                             f"Annex {n} 페이지가 있는데 라벨이 이어지지 않는다")
        missing = [n for n in range(1, 40) if str(n) not in have]
        self.assertTrue(missing)
        self.assertEqual(h(f"EU GMP Annex {missing[0]}"), "")
        self.assertEqual(h(f"EU GMP Annex {missing[-1]} §1"), "")
        for lbl in ("EU GMP Annex 11 §4", "EU GMP Annex 15 §10"):
            self.assertIn(h(lbl).split("#")[0], paths)
        self.assertEqual(h("PIC/S PI 041-1"), "")

    def test_mfds_is_korean_tree_only(self):
        """식약처 고시(국문 원문)는 국문 뷰에만 — 영문 뷰·경로에는 없다."""
        ko = ct.tree_paths(self.view)
        en_view = ct.build(ct.for_lang(ct.load_sources(), "en"))
        en = ct.tree_paths(en_view)
        self.assertIn("clauses/mfds-gmp/rule/1/", ko)
        self.assertIn("clauses/mfds-gmp/byl1/", ko)
        self.assertIn("clauses/mfds-gmp/byl2-2/", ko)
        self.assertFalse({p for p in en if p.startswith("clauses/mfds-gmp/")})
        self.assertEqual(ko - en, {p for p in ko if p.startswith("clauses/mfds-gmp/")})
        self.assertEqual([s["key"] for s in self.view["sources"]][0], "mfds_gmp")
        self.assertEqual(self.view["sources"][0]["lang"], "ko")
        self.assertNotIn("mfds_gmp", [s["key"] for s in en_view["sources"]])

    def test_mfds_ref_href(self):
        h = lambda lab: ct.ref_href(self.view, lab)  # noqa: E731
        self.assertEqual(h("의약품 제조 및 품질관리에 관한 규정 [별표 1]"), "clauses/mfds-gmp/byl1/")
        self.assertEqual(h("의약품 제조 및 품질관리에 관한 규정 [별표 2의2]"), "clauses/mfds-gmp/byl2-2/")
        self.assertEqual(h("의약품 제조 및 품질관리에 관한 규정 제2조의2"), "clauses/mfds-gmp/rule/2-2/")
        self.assertEqual(h("의약품 제조 및 품질관리에 관한 규정 [별표 99]"), "")
        self.assertEqual(h("의약품 등의 안전에 관한 규칙 [별표 1]"), "")
        en_view = ct.build(ct.for_lang(ct.load_sources(), "en"))
        self.assertEqual(ct.ref_href(en_view, "의약품 제조 및 품질관리에 관한 규정 [별표 1]"), "")

    def test_resolved_targets_exist(self):
        paths = ct.tree_paths(self.view)
        for lab in ("21 CFR 211.192", "ICH Q7 Glossary", "EU GMP Annex 1 §8.123", "ICH Q10 §§1.5–1.8"):
            href = ct.ref_href(self.view, lab)
            self.assertTrue(href, lab)
            self.assertIn(href.split("#")[0], paths, lab)


if __name__ == "__main__":
    unittest.main()
