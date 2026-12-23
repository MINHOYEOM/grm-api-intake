"""[브리프 회신 칸 2026-12-23] 가드.

막는 것: 확인하지 않은 항목의 공개, 확인 뒤 고친 문장의 공개, 원문에 없는 인용, 다른 회사 회신을 그 회사
회신처럼 보이는 것, 같은 문장이 카드에 두 번 나오는 것, 배포에서 미리보기 값이 켜지는 것.
"""
import copy
import json
import os
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(WEB_DIR.parent))
import grm_i18n  # noqa: E402
import render  # noqa: E402
import reply_candidates  # noqa: E402
import reply_cards  # noqa: E402
import reply_page  # noqa: E402
import response_cases_page  # noqa: E402

J = lambda n: json.loads((WEB_DIR / "data" / n).read_text(encoding="utf-8"))  # noqa: E731
DOCS, CHECK, CASES = J("findings_docs.json"), J("reply_checklist.json"), response_cases_page.load()
DATA = reply_cards.load()
POOL = reply_cards.question_pool(CHECK, CASES)
BRIEFS = {i: J(f"briefs/brief_web_{i.replace('-', '_')}.json") for i in ("2026-11-16", "2026-12-07", "2026-12-21")}


def _load(checked: bool) -> dict:
    """라이브 자료를 전부 확인됨/전부 확인 전으로 놓고 읽는다(실제 확인 상태와 무관한 시험)."""
    d = copy.deepcopy(DATA)
    for k in ("wl", "fda483"):
        for e in d[k]:
            e["checked"] = {"by": "t", "date": "2026-12-23", "digest": reply_cards.digest(e, d)} if checked else None
    d["_pool"] = POOL
    d["_public"] = {(e["issue"], e["card_id"]): (k, e) for k in ("wl", "fda483") for e in d[k]
                    if reply_cards.is_checked(e, d)}
    return d


def _card(issue: str, cid: str, lang: str, data: dict) -> "tuple[dict, str]":
    tr = grm_i18n.Translator(lang)
    c = next(x for x in BRIEFS[issue]["cards"] if x["id"] == cid)
    cv = render._card_view(c, tr, lang)
    en_paths = {f"findings/doc/{x['doc_slug']}/" for x in data["cases"].values()}
    reply_cards.attach([cv], [c], issue, data, lang, tr, en_paths)
    env = render._make_env(lang) if lang == "ko" else render._make_env(lang, tr)
    if lang == "en":
        env.globals["_"] = tr.template_gettext()
    env.globals["reactions_enabled"] = False
    return cv, env.get_template("partials/card.html").render(card=cv, lang=lang, rel_root="../../")


class ReplyCardDataTest(unittest.TestCase):
    def test_render_loads_cards_without_docs(self):
        """문서 정본 없이 짓는 시험 빌드에서도 카드 질문을 모두 안다(#2412 CI: 조항 묶음 질문이 목록에서 빠졌다)."""
        class Stop(Exception):
            pass
        real = reply_cards.load_checked

        def spy(*a, **k):
            real(*a, **k)
            raise Stop
        with (mock.patch.object(render, "load_findings_docs", return_value=None),
              mock.patch.object(render, "load_findings_facets", return_value=None),
              mock.patch.object(reply_cards, "load_checked", spy),
              tempfile.TemporaryDirectory() as tmp, self.assertRaises(Stop)):
            render.render_site(WEB_DIR / "tests" / "fixtures" / "single", pathlib.Path(tmp), render_doc_pages=False)

    def test_unknown_question_still_fails_as_exception(self):
        """모르는 질문은 여전히 막는다. SystemExit 이면 시험 프로세스가 통째로 죽는다."""
        d = copy.deepcopy(DATA)
        d["fda483"][0]["questions"] = ["없는 질문인가?"]
        with mock.patch.object(reply_cards, "load", return_value=d), self.assertRaisesRegex(ValueError, "모르는 질문"):
            reply_cards.load_checked(None, CHECK, CASES)

    def test_live_data_is_clean_and_not_vacuous(self):
        self.assertEqual(reply_cards.problems(DATA, DOCS, POOL), [])
        self.assertTrue(DATA["cases"] and DATA["wl"] and DATA["fda483"])
        known = {f["finding_id"] for d in DOCS["documents"] for f in d["findings"]}
        self.assertTrue({c["finding_id"] for c in DATA["cases"].values()} & known)

    def test_altered_quote_unknown_case_and_question_are_caught(self):
        def bad(fn):
            d = copy.deepcopy(DATA)
            fn(d)
            return reply_cards.problems(d, DOCS, POOL)
        first = next(iter(DATA["cases"]))
        self.assertTrue(bad(lambda d: d["cases"][first].update(judgment_en="FDA was satisfied.")))
        self.assertTrue(bad(lambda d: d["cases"][first].update(response_ko="")))
        self.assertTrue(bad(lambda d: d["wl"][0]["rows"][0].update(response_en="We fixed it.")))
        self.assertTrue(bad(lambda d: d["fda483"][0].update(case="nope")))
        self.assertTrue(bad(lambda d: d["fda483"][0].update(questions=["없는 질문?"])))
        self.assertTrue(bad(lambda d: d["fda483"].append(d["fda483"][0])))

    def test_every_entry_points_at_a_published_card(self):
        for k in ("wl", "fda483"):
            for e in DATA[k]:
                b = J(f"briefs/brief_web_{e['issue'].replace('-', '_')}.json")
                self.assertIn(e["card_id"], {c["id"] for c in b["cards"]})

    def test_wl_sentence_to_drop_is_in_the_card(self):
        for e in DATA["wl"]:
            b = J(f"briefs/brief_web_{e['issue'].replace('-', '_')}.json")
            c = next(x for x in b["cards"] if x["id"] == e["card_id"])
            self.assertIn(e["drop"]["ko"], c["implication"])
            self.assertIn(e["drop"]["en"], c["en"]["implication"])


class ReplyCardGateTest(unittest.TestCase):
    def test_unchecked_entry_is_not_shown(self):
        data = _load(False)
        for lang in ("ko", "en"):
            cv, html = _card("2026-12-07", "fda483-196566", lang, data)
            self.assertNotIn("reply_case", cv)
            self.assertNotIn("kdc/one", html)
            self.assertTrue(cv["reply_note"])
            self.assertNotIn("ry-p", _card("2026-12-21", "7a424b61205a", lang, data)[1])

    def test_editing_after_check_takes_it_down(self):
        d = _load(True)
        e = d["fda483"][0]
        self.assertTrue(reply_cards.is_checked(e, d))
        d["cases"][e["case"]]["judgment_ko"] += " 덧붙임"
        self.assertFalse(reply_cards.is_checked(e, d))

    def test_digest_alone_is_not_enough(self):
        d = _load(True)
        d["fda483"][0]["checked"]["by"] = ""
        self.assertFalse(reply_cards.is_checked(d["fda483"][0], d))

    def test_loader_applies_the_gate_and_preview_switch(self):
        env = {k: v for k, v in os.environ.items() if k != "GRM_REPLY_PREVIEW"}
        with mock.patch.dict(os.environ, env, clear=True):
            got = reply_cards.load_checked(DOCS, CHECK, CASES)
            self.assertEqual(set(got["_public"]), {(e["issue"], e["card_id"]) for k in ("wl", "fda483")
                                                   for e in DATA[k] if reply_cards.is_checked(e, DATA)})
        for p in (WEB_DIR.parent / ".github" / "workflows").glob("*.yml"):
            self.assertNotIn("GRM_REPLY_PREVIEW", p.read_text(encoding="utf-8"), p.name)


class ReplyCardViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = _load(True)

    def test_case_says_whose_response_it_is_right_under_the_title(self):
        ko = _card("2026-12-07", "fda483-196566", "ko", self.data)[1]
        self.assertRegex(ko, r"다른 회사의 회신</h4>\s*<p class=\"ry-oth\">Neutraderm, Inc\.의 회신이 아니라 "
                             r"<b>kdc/one Chatsworth, Inc\.</b>의 회신이다\.")
        en = _card("2026-12-07", "fda483-196566", "en", self.data)[1]
        self.assertIn("<b>kdc/one Chatsworth, Inc.</b>’s response, not Neutraderm, Inc.’s", en)
        block = en[en.index('<section class="ry">'):]
        self.assertIsNone(re.search(r"[가-힣]", block[:block.index("</section>")]))

    def test_note_is_not_repeated_inside_the_analysis(self):
        cv, html = _card("2026-12-07", "fda483-196695", "ko", self.data)
        self.assertTrue(cv["reply_note"])
        self.assertEqual(html.count("FDA의 최종 판단이 아니다."), 1)
        self.assertEqual(html.count(reply_cards.REPLY_VOLUNTARY), 1)
        self.assertNotIn("다른 회사", html)
        self.assertIn('href="../../findings/reply/index.html"', html)

    def test_firm_commitments_stay_in_the_analysis(self):
        c = {"id": "x", "card_type": "FDA 483 실사 관찰"}
        cv = {"weight": "deep", "deep_analysis": {"required_remediation": {
            "deadline": reply_cards.REPLY_VOLUNTARY, "items": ["회사 약속"]}}}
        reply_cards.attach([cv], [c], "2026-12-07", self.data, "ko", str)
        self.assertEqual(cv["deep_analysis"]["required_remediation"], {"deadline": "", "items": ["회사 약속"]})

    def test_issues_before_the_fixed_notice_are_untouched(self):
        c = next(x for x in BRIEFS["2026-11-16"]["cards"] if "483" in x["card_type"])
        cv = render._card_view(c)
        before = copy.deepcopy(cv)
        reply_cards.attach([cv], [c], "2026-11-16", self.data, "ko", str)
        self.assertEqual(cv, before)

    def test_wl_sentences_are_moved_not_repeated(self):
        for lang in ("ko", "en"):
            cv, html = _card("2026-12-21", "7a424b61205a", lang, self.data)
            self.assertEqual(html.count('class="ry-row"'), 3)
            self.assertNotIn(self.data["wl"][0]["drop"][lang], cv["implication"])
            self.assertTrue(cv["implication"])

    def test_source_line_stays_only_on_published_issues(self):
        e = next(x for x in DATA["wl"] if x["issue"] == "2026-12-21")
        for lang, line in (("ko", "회신 내용은 FDA가"), ("en", "as FDA summarized it")):
            self.assertIn(line, _card("2026-12-21", e["card_id"], lang, _load(True))[1])
            d = _load(True)
            d["_public"][("2026-12-28", e["card_id"])] = ("wl", e)
            with mock.patch.dict(BRIEFS, {"2026-12-28": BRIEFS["2026-12-21"]}):
                cv, html = _card("2026-12-28", e["card_id"], lang, d)
            self.assertTrue(cv["reply_wl"])
            self.assertNotIn(line, html)

    def test_no_card_text_when_the_sentence_to_drop_is_gone(self):
        d = copy.deepcopy(self.data)
        d["_public"] = {k: (kind, {**e, "drop": {"ko": "없는 문장", "en": "x"}} if kind == "wl" else e)
                        for k, (kind, e) in d["_public"].items()}
        self.assertNotIn("reply_wl", _card("2026-12-21", "7a424b61205a", "ko", d)[0])


class ReplyCandidateTest(unittest.TestCase):
    def test_candidates_share_the_clause_and_never_publish(self):
        edges = J("findings_clauses.json")["by_document"]
        before = copy.deepcopy(DATA)
        rows = reply_candidates.candidates(BRIEFS["2026-12-07"], DOCS["documents"], edges, DATA)
        self.assertTrue(any(r[0] == "fda483-196617" and "Strukmyer" in r[3] for r in rows))
        self.assertEqual(DATA, before)
        for _cid, _firm, where, cands in rows:
            for case in re.findall(r"\(([0-9a-f]{12}-\w+)\)", cands):
                self.assertIn(DATA["cases"][case]["clause"].split("(")[0], where)


if __name__ == "__main__":
    unittest.main()
