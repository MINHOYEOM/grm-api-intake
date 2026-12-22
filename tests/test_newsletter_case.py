"""주간 메일 코너 '회신이 왜 통하지 않았나'(`web/newsletter_case.py`, 2026-12-22).

올려 둔 사례 파일 전부를 여기서 검사한다 — 인용이 원문에 없는 사례는 PR 에서 막히고, 발송 때는 코너만 빠진다.
"""
from __future__ import annotations

import copy
import io
import json
import pathlib
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date

WEB = pathlib.Path(__file__).resolve().parent.parent / "web"
sys.path.insert(0, str(WEB))

import newsletter  # noqa: E402
import newsletter_case as nc  # noqa: E402

BASE = "https://grm-solutions.com"
BRIEF = {"brief": {"publish_date": "2026-12-28", "tldr": ["a", "b"]}, "cards": []}


class NewsletterCaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = json.loads(nc.DOCS_FILE.read_text(encoding="utf-8"))
        cls.files = sorted(nc.CASES_DIR.glob("*.json"))
        cls.case = json.loads(cls.files[0].read_text(encoding="utf-8"))

    def _block(self, cases_dir=nc.CASES_DIR, pub=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            html = nc.case_block_for_issue(pub or self.case["publish_date"], site_base_url=BASE,
                                           cases_dir=cases_dir, docs=self.docs)
        return html, out.getvalue(), err.getvalue()

    def test_every_committed_case_is_sound(self):
        for f in self.files:
            case = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual(nc.problems(case, f.stem, self.docs), [], f.name)
            self.assertEqual(date.fromisoformat(f.stem).weekday(), 0, f"{f.name}: 발행일은 월요일이다")
            self.assertRegex(case["self_check"], r"까\?$", f.name)

    def test_altered_quote_missing_page_and_blank_are_caught(self):
        for change, want in (({"quote_en": self.case["quote_en"] + " altered"}, "인용"),
                             ({"finding_id": "finding-none"}, "문서 페이지"), ({"slug": "none"}, "문서 페이지"),
                             ({"response": " "}, "빈 칸"), ({"requested": []}, "빈 칸"),
                             ({"publish_date": "2026-12-21"}, "발행일")):
            bad = nc.problems({**copy.deepcopy(self.case), **change}, self.files[0].stem, self.docs)
            self.assertTrue(any(want in b for b in bad), (change, bad))

    def test_no_case_or_broken_case_drops_the_corner_but_never_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            html, out, err = self._block(d)
            self.assertEqual((html, err), ("", ""))
            self.assertIn("사례 없음", out)
            f = d / f'{self.case["publish_date"]}.json'
            for text in ("{broken", "[]", json.dumps({**self.case, "quote_en": "Not in the letter."})):
                f.write_text(text, encoding="utf-8")
                html, _, err = self._block(d)
                self.assertEqual(html, "", text[:20])
                self.assertIn("::warning::", err)
        plain = newsletter.build_teaser(BRIEF, site_base_url=BASE, issue_no=1)["html"]
        self.assertNotIn(nc.CORNER, plain)

    def test_corner_is_in_the_mail_and_passes_the_link_gate(self):
        for f in self.files:
            block, _, err = self._block(pub=f.stem)
            self.assertEqual(err, "")
            mail = newsletter.build_teaser(BRIEF, site_base_url=BASE, issue_no=1, case_html=block)
            self.assertEqual(newsletter.gate_provenance(mail, BASE), [])
            self.assertLess(mail["html"].index(nc.CORNER), mail["html"].index("이번 주 퀴즈"))
            case = json.loads(f.read_text(encoding="utf-8"))
            self.assertIn(f'href="{BASE}/findings/doc/{case["slug"]}/?utm_source=newsletter&utm_medium=email'
                          f'&utm_campaign=brief_{f.stem}#{case["finding_id"]}"', block)

    def test_labels_notice_and_no_pill_buttons(self):
        block = self._block()[0]
        order = [block.index(t) for t in ("회사 회신<", "FDA 판단<", "FDA가 요구한 자료 일부<", "내 회신 점검<")]
        self.assertEqual(order, sorted(order))
        self.assertIn("회사 회신은 FDA가 서한에 적은 내용입니다. 국문은 참고 번역입니다.", block)
        self.assertNotIn("9999px", block)
        self.assertEqual(len(re.findall("<a ", block)), 1)

    def test_send_path_passes_the_corner_to_gate_and_final_mail(self):
        """게이트를 통과한 메일과 실제로 나가는 메일이 같은 코너를 싣는다."""
        src = (WEB / "newsletter.py").read_text(encoding="utf-8")
        main = src[src.index("def main("):]
        self.assertEqual(main.count("case_html=case_html"), 2)


if __name__ == "__main__":
    unittest.main()
