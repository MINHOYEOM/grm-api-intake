"""[2026-12-29] 문서 화면 — 식약처 문서종류, 업체 이름 끝 쉼표, 경고서한 'o' 줄 나누기."""
from __future__ import annotations

import html as html_mod
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
sys.path.insert(0, str(ROOT))
import render  # noqa: E402

DOCS = render.load_findings_docs()["documents"]


class DocHeading(unittest.TestCase):
    def test_mfds_kind_follows_document_id(self):
        want = {"gmpinspect-x": "식약처 GMP 실사", "admin-1": "식약처 행정처분", "recall-1": "식약처 회수", "other-1": ""}
        for did, label in want.items():
            self.assertEqual(render.doc_heading_label({"agency": "MFDS", "source": "MFDS", "document_id": did}), label)

    def test_other_agencies_unchanged(self):
        for d in DOCS:
            if d["agency"] != "MFDS":
                self.assertEqual(render.doc_heading_label(d), render.doc_source_label(d))

    def test_every_mfds_title_names_its_kind_and_stays_unique(self):
        titles = render.build_doc_page_titles(DOCS)
        self.assertEqual(len(set(titles.values())), len(titles))
        rows = [d for d in DOCS if d["agency"] == "MFDS"]
        self.assertGreater(len(rows), 100)
        for d in rows:
            self.assertRegex(titles[d["slug"]], r"식약처 (?:GMP 실사|행정처분|회수) \(\d{4}-")

    def test_no_trailing_comma_on_screen(self):
        self.assertEqual([d["slug"] for d in DOCS if re.search(r"[,\s]$", d["firm_name"])], [])


class BreakOItems(unittest.TestCase):
    @staticmethod
    def show(text):
        return str(render.break_o_items(render.link_terms_in_text(text, [], "/", set())))

    def test_breaks_before_each_mark_only(self):
        self.assertEqual(self.show("다음을 포함하라: o 독성 o 용해도. 요약을 제출하라."),
                         "다음을 포함하라: <br>o 독성 <br>o 용해도. 요약을 제출하라.")
        self.assertEqual(self.show("Photo of vitamin D to order"), "Photo of vitamin D to order")

    def test_no_letter_is_lost_in_any_warning_letter(self):
        broken = 0
        for d in DOCS:
            if d["source"] != "FDA Warning Letter":
                continue
            for f in d["findings"]:
                for lang in ("ko", "en"):
                    body = render.finding_body(f, lang)
                    out = self.show(body)
                    broken += "<br>" in out
                    self.assertEqual(html_mod.unescape(out.replace("<br>", "")), body)
        self.assertGreater(broken, 500)


if __name__ == "__main__":
    unittest.main()
