"""Search and term-matching contracts for individual clause pages."""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"
sys.path.insert(0, str(WEB))
import render  # noqa: E402


class ClauseNarrowScreenTest(unittest.TestCase):
    """[2026-12-23] 좁은 화면: 찾기 칸은 한 줄, 접힌 목차 밑에 가로 스크롤 막대가 없다."""

    def setUp(self):
        self.css = (WEB / "templates" / "partials" / "clauses_style.html").read_text(encoding="utf-8")
        self.html = (WEB / "templates" / "clause_text.html").read_text(encoding="utf-8")

    def media(self, width):
        """그 폭의 @media 블록들을 이어 돌려준다(블록 끝은 들여쓰기 두 칸의 닫는 괄호)."""
        return "\n".join(re.findall(r"@media\(max-width:%dpx\)\{\n(.*?)\n  \}" % width, self.css, re.S))

    def test_folded_toc_does_not_scroll_sideways(self):
        self.assertRegex(self.css, r"\n  \.ct-side\{[^}]*position:sticky[^}]*overflow:auto")   # 넓은 화면은 세로로 민다
        self.assertRegex(self.media(899), r"\.ct-side\{position:static;[^}]*overflow:visible")

    def test_find_bar_stays_on_one_line_with_full_size_buttons(self):
        narrow = self.media(699)
        self.assertRegex(narrow, r"\.ct-find-controls[^{]*\{flex-wrap:nowrap\}")
        self.assertRegex(narrow, r"\.ct-find button\{flex:0 1 72px;min-width:44px;min-height:44px")

    def test_label_gap_stays_in_text_but_takes_no_width(self):
        prior = (WEB / "partials" / "clause_pending.html").read_text(encoding="utf-8")   # 이전 판 본문도 같은 모양
        for html in (self.html, prior):
            self.assertIn('<span class="ct-gap">{{ r.gap }}</span>', html)
        self.assertRegex(self.css, r"\n  \.ct-gap\{font-size:0\}")
        self.assertRegex(self.css, r"\n  \.ct-lab\{[^}]*padding-right:")   # 긴 번호가 본문에 붙지 않게

    def test_folded_toc_keeps_the_space_before_the_dot(self):
        self.assertIn('<span class="ct-side-cur"> · {{ clause.number }}</span>', self.html)
        self.assertRegex(self.media(899), r"\.ct-side-cur\{[^}]*white-space:pre-wrap")

    def test_find_button_names_stay_for_screen_readers(self):
        for hook, name in (("prev", "이전 일치"), ("next", "다음 일치")):
            self.assertRegex(self.html, r"data-find-%s disabled><span class=\"ct-find-t\">\{\{ _\('%s'\)" % (hook, name))
        self.assertIn('<label for="clause-query">', self.html)
        rule = re.search(r"\.ct-find label,\.ct-find-t\{([^}]*)\}", self.media(699)).group(1)
        self.assertIn("clip:rect(0 0 0 0)", rule)
        self.assertNotRegex(rule, r"display:none|visibility:hidden")


@unittest.skipUnless(shutil.which("node"), "Node.js is required to exercise the browser's search logic")
class ClauseFindLogicTest(unittest.TestCase):
    def run_search_logic(self, expression):
        script = f"""
const {{ findSpans, normalizeQuery, stepResult }} = require(process.argv[1]);
const find = (text, query) => findSpans(text.replace(/[A-Z]/g, c => c.toLowerCase()), normalizeQuery(query));
console.log(JSON.stringify({expression}));
"""
        out = subprocess.check_output(
            ["node", "-e", script, str(WEB / "assets" / "clause_find.js")], encoding="utf-8")
        return json.loads(out)

    def test_search_accepts_korean_particles_and_latin_case(self):
        self.assertEqual(self.run_search_logic(
            r'[normalizeQuery(" \tGMP의\u00a0"), find("수율이 수율을", "수율"), find("😀GMP gMp", "gmp")]'),
            ["gmp의", [[0, 2], [4, 6]], [[2, 5], [6, 9]]])

    def test_search_counts_overlapping_hits(self):
        self.assertEqual(self.run_search_logic('find("Banana", "ANA")'), [[1, 4], [3, 6]])

    def test_empty_query_has_no_results(self):
        self.assertEqual(self.run_search_logic(
            r'["", " \t\n", "\u00a0"].map(query => find("원문", query))'), [[], [], []])

    def test_search_treats_special_characters_as_literal(self):
        self.assertEqual(self.run_search_logic(r'find("[A+B](C)?.\\* [AAB](C)! ", "[A+B](C)?.\\*")'), [[0, 12]])

    def test_search_rejects_inner_korean_matches(self):
        self.assertEqual(self.run_search_logic('find("회수율 수율이", "수율")'), [[4, 6]])

    def test_result_navigation_wraps_in_both_directions(self):
        self.assertEqual(self.run_search_logic(
            '[[2,3,1],[0,3,-1],[-1,3,1],[-1,3,-1],[0,1,-1],[-1,0,1]].map(args => stepResult(...args))'),
            [0, 2, 0, 2, 0, -1])


class ClauseTermLogicTest(unittest.TestCase):
    def test_terms_treat_special_characters_as_literal(self):
        special = r"[A+B](C)?.\*"
        self.assertEqual(render.term_link_spans(
            f"{special} [AAB](C)! ", [(special, "special")], set(), "en"), [(0, len(special), "special")])

    def test_terms_accept_particles_and_reject_inner_korean_matches(self):
        selected = [("수율", "yield")]
        self.assertEqual(render.term_link_spans("회수율과 수율이", selected, set()), [(5, 7, "yield")])
        self.assertEqual(render.term_link_spans("회수율", selected, set()), [])

    def test_terms_use_actual_span_and_skip_verb_use(self):
        self.assertEqual(render.term_link_spans(
            "기록하고 무균\u00a0공정의 기록은", [("무균공정", "aseptic"), ("기록", "record")], set()),
            [(5, 10, "aseptic"), (12, 14, "record")])
        self.assertEqual(render.term_link_spans("무균  공정", [("무균공정", "aseptic")], set()), [])

    def test_overlapping_terms_keep_priority_and_try_the_next_location(self):
        self.assertEqual(render.term_link_spans(
            "audit trail trail", [("audit trail", "audit"), ("trail", "trail")], set(), "en"),
            [(0, 11, "audit"), (12, 17, "trail")])

    def test_term_selection_obeys_latin_boundaries_and_shared_used_set(self):
        used = set()
        selected = [("API", "api")]
        self.assertEqual(render.term_link_spans("RAPID api API", selected, used, "en"), [(6, 9, "api")])
        self.assertEqual(render.term_link_spans("API", selected, used, "en"), [])
        self.assertEqual(render.term_link_spans("api API는", selected, set()), [(4, 7, "api")])

    def test_link_and_tooltip_preserve_escaped_text_and_use_the_same_spans(self):
        text = "<기록> & 기록은"
        selected = [("기록", "record")]
        self.assertEqual(str(render.link_terms_in_text(text, selected, "../", set())),
                         '&lt;<a class="fd-term" href="../glossary/record/">기록</a>&gt; &amp; 기록은')
        [paragraph] = render.clause_term_paragraphs(
            [text], selected, {"record": '"<&>'}, "../", set(), "ko")
        self.assertEqual(str(paragraph),
                         '&lt;<a class="ct-term" href="../glossary/record/" '
                         'data-clause-definition="&#34;&lt;&amp;&gt;">기록</a>&gt; &amp; 기록은')
