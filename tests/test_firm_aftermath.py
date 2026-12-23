"""[이 회사의 그 뒤 2026-12-23] 연결 조건·확인 게이트·남은 일 판정. 오프라인.

막는 것: 이름만 같은 서한, 다른 실사의 서한, 실사 전 수입경보, 확인 전 회신 문장, 자기 회사 회신이 있는데 다른 회사 사례가 나오는 것.
"""
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "web", ROOT / "web" / "tests"):
    sys.path.insert(0, str(p))
import firm_aftermath as page  # noqa: E402
import firm_aftermath_refresh as rf  # noqa: E402
import grm_i18n  # noqa: E402
import reply_candidates as rc  # noqa: E402
import reply_cards  # noqa: E402
import test_reply_cards as base  # noqa: E402

URL = "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/acme-1-08012026"
HEAD = ("The U.S. Food and Drug Administration inspected your drug manufacturing facility, Acme, FEI 3001234567, "
        "at 1 Road, from February 26 to March 6, 2026. ")
ROW = {"doc_id": "fda483-1", "fei": "3001234567", "occurred_on": "2026-03-06", "event_date": "2026-12-01", "verdict": "OAI"}


def _raw(body=HEAD, day="08/01/2026", url=URL):
    return {"wl_body_full": body, "letter_date": day, "url": url}


def _build(raw, row=None, confirmed=None):
    return rf.build({"fda483-1"}, [{**ROW, **(row or {})}], [{"fei": ROW["fei"], "raw": raw}], confirmed or {})


class LinkRuleTest(unittest.TestCase):
    def test_same_fei_and_same_inspection_is_linked(self):
        got, todo = _build(_raw())
        self.assertEqual([w["date"] for w in got["fda483-1"]["letters"]], ["2026-08-01"])
        self.assertEqual(todo, [])
        self.assertEqual(page.problems({"schema_version": 1, "cards": got}), [])

    def test_date_forms_on_fda_letters(self):
        for text, end in (("from October 6 to 14, 2025", "2025-10-14"), ("from February 19 to February 27, 2026", "2026-02-27"),
                          ("from March 30 to April 3, 2026", "2026-04-03"), ("between June 6, 2025, and June 13, 2025", "2025-06-13")):
            f = rf.letter_facts(_raw(f"FDA inspected your facility, FEI 3001234567, {text}."), "3001234567")
            self.assertEqual(f["inspection_end"], end, text)

    def test_other_inspection_of_the_same_site_is_not_linked(self):
        got, todo = _build(_raw(), {"occurred_on": "2023-03-17"})
        self.assertEqual((got["fda483-1"]["letters"], todo), ([], []))

    def test_letter_without_fei_or_date_is_reported_not_linked(self):
        for body in (HEAD.replace("FEI 3001234567, ", ""), "FEI 3001234567. 1. Your firm failed to investigate."):
            got, todo = _build(_raw(body))
            self.assertEqual(got["fda483-1"]["letters"], [])
            self.assertEqual(len(todo), 1)

    def test_confirmed_value_fills_the_gap_and_skip_closes_it(self):
        body = "FEI 3001234567. 1. Your firm failed."
        ok = {"acme-1-08012026": {"fei": "3001234567", "inspection_end": "2026-03-06", "basis": "from February 26 to March 6, 2026"}}
        self.assertEqual(len(_build(_raw(body), confirmed=ok)[0]["fda483-1"]["letters"]), 1)
        got, todo = _build(_raw(body), confirmed={"acme-1-08012026": {"skip": "서한에 FEI 없음"}})
        self.assertEqual((got["fda483-1"]["letters"], todo), ([], []))

    def test_only_import_alert_after_the_inspection(self):
        line = " FDA placed all drugs offered for import into the United States from your firm on Import Alert 66-40 on {}."
        after = _build(_raw(HEAD + line.format("May 3, 2026")))[0]["fda483-1"]["letters"][0]["import_alerts"]
        before = _build(_raw(HEAD + line.format("May 3, 2023")))[0]["fda483-1"]["letters"][0]["import_alerts"]
        self.assertEqual((after, before), ([{"no": "66-40", "date": "2026-05-03"}], []))

    def test_no_public_record_makes_no_entry(self):
        self.assertEqual(rf.build({"fda483-1"}, [{**ROW, "verdict": None}], [], {})[0], {})

    def test_bad_data_stops_the_build(self):
        good = _build(_raw())[0]
        for change in ({"fei": "3009999999"}, {"inspection_end": "2025-01-01"}, {"basis": ""}, {"date": "2020-01-01"},
                       {"url": "https://example.com/x"}):
            d = copy.deepcopy(good)
            d["fda483-1"]["letters"][0].update(change)
            self.assertTrue(page.problems({"schema_version": 1, "cards": d}), change)


class RefreshRunTest(unittest.TestCase):
    def _run(self, old_cards):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "a.json"
            out.write_text(rf.serialize({"confirmed": {"x": {"skip": "이유"}}, "cards": old_cards}), encoding="utf-8")
            with mock.patch.object(rf, "brief_cards", return_value={"fda483-1"}), \
                    mock.patch.object(rf, "fetch", return_value=([ROW], [{"fei": ROW["fei"], "raw": _raw()}])), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rf.main(["--supabase-url", "https://x.supabase.co", "--service-role-key", "k", "--out", str(out)], http=object())
            return code, json.loads(out.read_text(encoding="utf-8"))

    def test_write_nochange_and_drop_gate(self):
        code, d = self._run({})
        self.assertEqual((code, list(d["cards"]), d["confirmed"]), (0, ["fda483-1"], {"x": {"skip": "이유"}}))
        self.assertEqual(self._run(d["cards"])[0], rf.EXIT_NO_CHANGE)
        many = {f"fda483-{i}": d["cards"]["fda483-1"] for i in range(10, 20)}
        code, kept = self._run(many)
        self.assertEqual((code, len(kept["cards"])), (2, 10))


class MondayRunTest(unittest.TestCase):
    """12-28 호부터 — 발행 조립이 DB 에서 스스로 채운 자료가 그대로 카드에 나오고, 자료가 없으면 칸이 없다."""
    ISSUE, CID = "2026-12-28", "fda483-199999"

    class _Http:
        def __init__(self, down=False, empty=False):
            self.down, self.empty = down, empty

        def get(self, url, params, headers, timeout):
            if self.down:
                raise OSError("timeout")
            if self.empty:
                rows = []
            elif url.endswith("/raw_signals"):
                rows = [{"raw_signal_id": "r1", "raw_json": json.dumps(_raw())}]
            elif params["event_kind"] == "eq.fda_483":
                rows = [{**ROW, "doc_id": MondayRunTest.CID}]
            else:
                rows = [{"fei": ROW["fei"], "source_ref": "r1"}]
            return mock.Mock(status_code=200, json=lambda: rows)

    def _run(self, http):
        card = {**next(c for c in base.BRIEFS["2026-12-07"]["cards"] if c["id"] == "fda483-196566"), "id": self.CID}
        brief = {"cards": [card]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(base.BRIEFS, {self.ISSUE: brief}), \
                mock.patch.dict("os.environ"), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            os.environ.pop("GRM_REPLY_PREVIEW", None)
            (Path(tmp) / "brief_web_2026_12_28.json").write_text(json.dumps(brief), encoding="utf-8")
            out = Path(tmp) / "a.json"
            code = rf.main(["--supabase-url", "https://x.supabase.co", "--service-role-key", "k", "--briefs", tmp,
                            "--out", str(out)], http=http)
            data = base._load(True)
            data["_after"] = page.load_checked(out)
            return code, {lang: base._card(self.ISSUE, self.CID, lang, data) for lang in ("ko", "en")}

    def test_new_issue_fills_itself_from_the_database(self):
        code, got = self._run(self._Http())
        self.assertEqual(code, 0)
        self.assertEqual([(r["date"], r["sub"], r["text"]) for r in got["ko"][0]["aftermath"]["rows"]],
                         [("2026-03-06", "실사 종료", "OAI 중대"), ("2026-08-01", "서한 날짜", ""), ("2026-12-01", "공개", "")])
        self.assertIn("이 회사의 그 뒤", got["ko"][1])
        self.assertIn(URL, got["en"][1])

    def test_no_record_or_no_database_leaves_no_section(self):
        for http, want in ((self._Http(empty=True), rf.EXIT_NO_CHANGE), (self._Http(down=True), 2)):
            code, got = self._run(http)
            self.assertEqual(code, want)
            for cv, html in got.values():
                self.assertNotIn("aftermath", cv)
                self.assertNotIn('class="ry af"', html)

    def test_publish_workflow_refreshes_after_assembly_and_keeps_the_file(self):
        wf = (ROOT / ".github/workflows/grm-web-publish.yml").read_text(encoding="utf-8")
        i = wf.index("python firm_aftermath_refresh.py")
        self.assertLess(wf.index("python assemble_publish_brief.py"), i)
        self.assertLess(i, wf.index("reply_stage.py publish"))
        self.assertIn("continue-on-error: true", wf[wf.rindex("- name:", 0, i):i])
        self.assertRegex(wf, r'git add "\$OUT"[^\n]*web/data/firm_aftermath\.json')

    def test_published_issues_stay_closed(self):
        with mock.patch.dict("os.environ"):
            os.environ.pop("GRM_REPLY_PREVIEW", None)
            self.assertFalse(page.visible("2026-12-21"))
            self.assertTrue(page.visible("2026-12-28"))


class LiveDataTest(unittest.TestCase):
    def test_live_file_is_clean_and_every_card_exists(self):
        d = page.load_checked()
        self.assertTrue(any(e["letters"] for e in d["cards"].values()))
        self.assertLessEqual(set(d["cards"]), rf.brief_cards(ROOT / "web" / "data" / "briefs"))
        self.assertEqual(rf.serialize(d), page.DATA_FILE.read_text(encoding="utf-8"))

    def test_events_are_in_date_order_in_both_languages(self):
        e = page.load()["cards"]["fda483-196262"]
        for lang, want in (("ko", ["실사 종료", "등재", "서한 날짜", "공개"]),
                           ("en", ["Inspection ended", "Listed", "Letter date", "Published"])):
            rows = page.events(e, grm_i18n.Translator(lang))
            self.assertEqual([r["sub"] for r in rows], want)
            self.assertEqual([r["date"] for r in rows], sorted(r["date"] for r in rows))


class CardTest(unittest.TestCase):
    ISSUE, CID = "2026-12-07", "fda483-196570"      # 다른 회사 사례도 확인돼 있는 카드

    def setUp(self):
        self.shown = mock.patch.object(page, "FROM_ISSUE", self.ISSUE)
        self.shown.start()
        self.addCleanup(self.shown.stop)

    def test_issue_before_the_start_keeps_the_card_as_it_was(self):
        with mock.patch.object(page, "FROM_ISSUE", "2026-12-28"), mock.patch.dict("os.environ"):
            os.environ.pop("GRM_REPLY_PREVIEW", None)
            cv, html = base._card(self.ISSUE, self.CID, "ko", self._data(True))
        self.assertNotIn("aftermath", cv)
        self.assertIn("reply_case", cv)
        self.assertNotIn("이 회사의 그 뒤", html)

    def _data(self, own_checked):
        d = base._load(True)
        d["_after"] = page.load()
        d["_own"] = {(e["issue"], e["card_id"]): e for e in d["own"]} if own_checked else {}
        return d

    def test_unchecked_reply_stays_hidden_but_dates_show(self):
        for lang in ("ko", "en"):
            cv, html = base._card(self.ISSUE, self.CID, lang, self._data(False))
            self.assertIn("2025-02-26", html)
            self.assertEqual(cv["aftermath"]["replies"], [])
            self.assertIn("reply_case", cv)

    def test_checked_own_reply_replaces_other_firm_case_and_note(self):
        for lang in ("ko", "en"):
            cv, html = base._card(self.ISSUE, self.CID, lang, self._data(True))
            self.assertEqual(len(cv["aftermath"]["replies"]), 3)
            self.assertNotIn("reply_case", cv)
            self.assertNotIn("reply_note", cv)
            self.assertNotIn("ry-who", html)       # 출처 줄 없음 — 제목이 같은 뜻이다(대표 12-23)
            self.assertIn("/findings/reply/index.html", html.replace("../../findings", "/findings"))

    def test_card_without_record_has_no_section_and_no_absence_claim(self):
        cv, html = base._card(self.ISSUE, "fda483-196566", "ko", self._data(True))
        self.assertNotIn("aftermath", cv)
        self.assertNotIn("이 회사의 그 뒤", html)

    def test_own_entry_must_quote_the_linked_letter(self):
        d = copy.deepcopy(base.DATA)
        after = page.load()
        self.assertEqual(reply_cards.problems(d, base.DOCS, base.POOL, after), [])
        d["own"][0]["card_id"] = "fda483-196433"
        self.assertTrue(any("이어진 경고서한" in e for e in reply_cards.problems(d, base.DOCS, base.POOL, after)))


class TodoTest(unittest.TestCase):
    def test_todo_shrinks_only_by_check_or_reason(self):
        brief, docs = base.BRIEFS["2026-12-07"], base.DOCS["documents"]
        edges, after = base.J("findings_clauses.json")["by_document"], page.load()
        d = copy.deepcopy(base.DATA)
        d["own"] = [{**e, "checked": None} for e in d["own"]]

        def left():
            return {r[0]: r[2] for r in rc.todo(brief, docs, edges, d, after, "2026-12-07")}
        self.assertIn("--kind own", left()["fda483-196570"])
        e = next(x for x in d["own"] if x["card_id"] == "fda483-196570")
        e["checked"] = {"by": "t", "date": "2026-12-23", "digest": reply_cards.digest(e, d)}
        self.assertNotIn("fda483-196570", left())
        d["own"].remove(e)
        self.assertIn("쓰기", left()["fda483-196570"])
        d["none"] = [{"issue": "2026-12-07", "card_id": "fda483-196570", "reason": "x", "by": "t"}]
        self.assertNotIn("fda483-196570", left())

    def test_draft_is_not_accepted_until_korean_is_written(self):
        d = copy.deepcopy(base.DATA)
        d["own"] = []
        got = rc.draft(base.BRIEFS["2026-12-07"], base.DOCS["documents"], d, page.load(), "2026-12-07")
        self.assertIn("fda483-196570", [e["card_id"] for e in got["own"]])
        d["own"] = [{**e, "checked": None} for e in got["own"]]
        self.assertTrue(reply_cards.problems(d, base.DOCS, base.POOL, page.load()))



class NormTest(unittest.TestCase):
    def test_only_spaces_beside_marks_are_forgiven(self):
        n = reply_cards._norm
        self.assertEqual(n("USP < (b)(4) > and “ (b)(4) ” ."), n("USP <(b)(4)> and “(b)(4)”."))
        for a, b in (("does not", "doesnot"), ("a, b", "a b"), ("(b)(4) data", "(b)(4)data"), ("not adequate", "adequate")):
            self.assertNotEqual(n(a), n(b))


class LandTest(unittest.TestCase):
    """기자 reply.json → 교열 reply_check.json → 자료."""
    ISSUE, CID = "2026-12-21", "7a424b61205a"

    def setUp(self):
        self.data = copy.deepcopy(base.DATA)
        entry = next(e for e in self.data["wl"] if e["card_id"] == self.CID)
        self.data["wl"] = []
        self.draft = {"issue": self.ISSUE, "by": "기자", "wl": [{k: v for k, v in entry.items() if k != "checked"}]}

    def _land(self, draft=None, **over):
        raw = json.dumps(draft or self.draft, ensure_ascii=False).encode("utf-8")
        check = {"issue": self.ISSUE, "by": "교열", "reply_sha256": hashlib.sha256(raw).hexdigest(),
                 "cards": [{"kind": "wl", "card_id": self.CID, "result": "pass", "reason": "",
                            "against": "FDA 공식 서한"}], **over}
        return reply_cards.land(raw, check, self.data, base.BRIEFS[self.ISSUE], base.DOCS, base.POOL, page.load(), "2026-12-28")

    def test_passed_card_goes_in_checked(self):
        self.assertEqual(self._land(), (1, []))
        e = self.data["wl"][0]
        self.assertTrue(reply_cards.is_checked(e, self.data))
        self.assertEqual((e["checked"]["by"], e["checked"]["against"]), ("교열", "FDA 공식 서한"))

    def test_rejected_or_missing_verdict_stays_out(self):
        for cards in ([], [{"kind": "wl", "card_id": self.CID, "result": "reject", "reason": "다름"}],
                      [{"kind": "wl", "card_id": self.CID, "result": "unread", "reason": "서한을 열지 못함"}],
                      [{"kind": "wl", "card_id": self.CID, "result": "pass", "reason": ""}]):
            n, left = self._land(cards=cards)
            self.assertEqual((n, len(left), self.data["wl"]), (0, 1, []))

    def test_changed_file_or_same_person_is_refused(self):
        for over in ({"reply_sha256": "0" * 64}, {"by": "기자"}, {"by": ""}, {"issue": "2026-12-14"}):
            with self.assertRaises(ValueError):
                self._land(**over)

    def test_pass_does_not_override_the_quote_check(self):
        for field, value in (("response_en", "Your response was fine."), ("response_ko", ""), ("no", ""),
                             ("finding_id", "finding-none")):
            d = copy.deepcopy(self.draft)
            d["wl"][0]["rows"][0][field] = value
            self.assertEqual(self._land(d)[0], 0, field)
        d = copy.deepcopy(self.draft)
        d["wl"][0]["drop"]["en"] = "Not in the card."
        self.assertEqual(self._land(d)[0], 0)

    def test_existing_card_is_not_added_twice(self):
        self._land()
        self.assertEqual(self._land()[0], 0)
        self.assertEqual(len(self.data["wl"]), 1)


if __name__ == "__main__":
    unittest.main()
