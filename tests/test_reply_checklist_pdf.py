"""483 회신 점검 질문지 PDF(`web/reply_checklist_pdf.py`) — 자료·HTML 조립 시험(Chrome 불필요, 2026-12-22)."""
from __future__ import annotations

import copy
import io
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

WEB = pathlib.Path(__file__).resolve().parent.parent / "web"
sys.path.insert(0, str(WEB))

import reply_checklist_pdf as rc  # noqa: E402


class ReplyChecklistTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = rc.load_checklist()
        cls.items = rc.items(cls.data)
        cls.published = rc.published_findings()
        cls.html = rc.build_html(cls.data, cls.published, font_links=False)

    def test_quotes_are_verbatim_in_our_source_text(self):
        self.assertEqual(rc.quote_problems(self.data, self.published), [])
        checked = [q for q in self.items if q["finding_id"] in self.published]
        self.assertTrue(checked, "견줄 원문이 하나도 없다 — 검사가 헛돈다")

    def test_changed_quote_is_caught_and_nothing_is_built(self):
        bad = copy.deepcopy(self.data)
        q = next(q for q in rc.items(bad) if q["finding_id"] in self.published)
        q["quote_en"] = q["quote_en"].replace("cannot", "can") + " altered"
        self.assertEqual(len(rc.quote_problems(bad, self.published)), 1)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rc, "load_checklist", return_value=bad), \
                mock.patch.object(rc, "published_findings", return_value=self.published), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(rc.main(["--out", tmp]), 1)
            self.assertEqual(list(pathlib.Path(tmp).rglob("*.*")), [])

    def test_every_question_is_a_question_with_source(self):
        for q in self.items:
            self.assertTrue(q["question"].endswith("까?"), q["question"])
            self.assertTrue(q["source_url"].startswith("https://www.fda.gov/"), q["source_url"])
            self.assertIn(rc._e(q["question"]), self.html)
            self.assertIn(rc._e(q["quote_en"]), self.html)
            self.assertIn(f'href="{rc._e(q["source_url"])}"', self.html)

    def test_case_link_only_when_the_page_exists(self):
        want = sum(1 for q in self.items if self.published.get(q["finding_id"], ("",))[0] == q["slug"])
        self.assertEqual(self.html.count(rc.CASE_LINK), want)
        for q in self.items:
            if q["finding_id"] in self.published:
                self.assertIn(f'/findings/doc/{q["slug"]}/?utm_source=reply_checklist&amp;utm_medium=pdf'
                              f'&amp;utm_campaign=reply_checklist#{q["finding_id"]}"', self.html)
        gone = rc.build_html(self.data, {}, font_links=False)
        self.assertNotIn(rc.CASE_LINK, gone)
        self.assertEqual(gone.count("FDA 원문</a>"), len(self.items))

    def test_no_pass_promise_and_required_notices(self):
        for phrase in ("통과", "승인받", "보장", "합격"):
            self.assertNotIn(phrase, self.html)
        for phrase in ("참고 번역", "생성형 AI", "법률 자문이 아닙니다", "판단하는 기준도 아닙니다"):
            self.assertIn(phrase, self.html)

    def test_pages_keep_questions_whole_and_the_note_last(self):
        pages = self.html.split('<div class="p">')[1:]
        self.assertEqual(len(pages), rc.PAGES)
        self.assertEqual(sum(p.count('<div class="q">') for p in pages), len(self.items))
        # 묶음 제목 바로 뒤에는 늘 질문이 온다 — 제목만 쪽 끝에 남지 않는다.
        for g in self.data["groups"]:
            self.assertIn(f'<h2>{rc._e(g["name"])}</h2><div class="q">', self.html)
        self.assertEqual([("함께 볼 점" in p) for p in pages], [False] * (rc.PAGES - 1) + [True])

    def test_added_question_stops_the_build_until_pages_are_reset(self):
        more = copy.deepcopy(self.data)
        more["groups"][-1]["items"].append(copy.deepcopy(self.items[-1]))
        with self.assertRaises(ValueError):
            rc.build_html(more, self.published, font_links=False)

    def test_every_source_line_has_the_letter_number(self):
        lines = re.findall(r'<p class="src">(.*?) · ', self.html)
        self.assertEqual(len(lines), len(self.items))
        for line in lines:
            self.assertRegex(line, r"^FDA 경고서한 \d{6}$")

    def test_links_go_to_production_or_fda_only(self):
        hosts = set(re.findall(r'href="https?://([^/"]+)', self.html))
        self.assertLessEqual(hosts, {"grm-solutions.com", "www.fda.gov"})

    def test_without_chrome_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rc.lc, "find_chrome", return_value=None), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(rc.main(["--out", tmp]), 2)

    def test_pdf_that_fails_the_check_is_not_left_for_deploy(self):
        """배포 단계는 비차단이다 — 확인에 실패하거나 도중에 멈춘 PDF 가 dist 에 남으면 구독자에게 나간다."""
        def write(_html, pdf, *_a, **_k):
            pathlib.Path(pdf).write_bytes(b"%PDF-1.4 broken")
        for verify in ({"return_value": ["쪽 수 3 ≠ 2"]}, {"side_effect": RuntimeError("열 수 없는 PDF")}):
            with self.subTest(verify=list(verify)), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(rc.lc, "find_chrome", return_value="chrome"), \
                    mock.patch.object(rc.lc, "render_pdf", side_effect=write), \
                    mock.patch.object(rc, "verify_pdf", **verify), redirect_stderr(io.StringIO()):
                if "side_effect" in verify:
                    with self.assertRaises(RuntimeError):
                        rc.main(["--out", tmp])
                else:
                    self.assertEqual(rc.main(["--out", tmp]), 1)
                self.assertEqual(list(pathlib.Path(tmp).rglob("*.*")), [])

    def test_popup_keeps_the_download_link_after_confirmation(self):
        """하단 창에서 확인을 마치면 grm-sub-ok 가 서는데, 스크롤마다 도는 tick() 이 그 값으로 창을 접으면 받기 링크가 사라진다."""
        base = (WEB / "templates" / "base.html").read_text(encoding="utf-8")
        self.assertIn("if(cta.classList.contains('on'))cta.setAttribute('data-done','');", base)
        tick = base[base.index("function tick(){"):]
        self.assertLess(tick.index("el.hasAttribute('data-done')"), tick.index("if(hidden())"))

    def test_popup_waits_while_the_korean_card_is_up(self):
        """하단 창과 국문 카드는 같은 질문지를 말한다 — 카드가 **화면에 보이는 동안만** 창이 기다린다(쓰는 중이면 접지 않는다).
        카드는 본문 끝에 늘 있으므로(2026-12-28) '있다'로 판정하면 국문에서 창이 영영 안 뜬다."""
        base = (WEB / "templates" / "base.html").read_text(encoding="utf-8")
        tick = base[base.index("function tick(){"):]
        rule = "if(cardUp()&&!el.contains(document.activeElement)){el.classList.remove('on');return;}"
        self.assertLess(tick.index(rule), tick.index("el.classList.add('on')"))
        fn = re.search(r"function cardUp\(\)\{.*\}", base).group(0)
        self.assertIn("document.querySelector('.grm-promo.one')", fn)
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        js = ("var innerHeight=800,R=null,document={querySelector:function(){return R&&{getBoundingClientRect:function(){return R}}}};"
              + fn + "console.log(JSON.stringify([null,[2000,2400],[500,900],[-500,-100],[0,0]].map(function(r){"
              "R=r&&{top:r[0],bottom:r[1],height:r[1]-r[0]};return cardUp()})))")
        out = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=60)
        #                      카드 없음 · 아래쪽  · 화면 안 · 지나감 · 숨김
        self.assertEqual(out.stdout.strip(), "[false,false,true,false,false]", out.stderr)


if __name__ == "__main__":
    unittest.main()
