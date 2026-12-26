"""표기를 사람이 정한 글을 자동 작업이 원문 표기로 되돌리지 못하는지. 이름은 모두 지어낸 것이다."""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import findings_hand_worded as hw  # noqa: E402
import findings_store  # noqa: E402
import findings_supabase_append as fsa  # noqa: E402
import findings_translate_apply_service as svc  # noqa: E402
import raw_body_followup as rbf  # noqa: E402

NAME = "Zorblat Quimby"
BODY = ("Dear Sir: The U.S. Food and Drug Administration inspected your drug manufacturing facility. CGMP Violations: "
        f"1. Your firm failed to establish an adequate quality unit, as your President, {NAME}, stated during the inspection "
        "(21 CFR 211.22(d)). 2. Your firm failed to validate the manufacturing processes for its drug products "
        "(21 CFR 211.100(a)). Conclusion The violations cited in this letter are not intended to be an all-inclusive list.")
BASE, KEY = "https://x.supabase.co", "k"


def _record(body):
    raw = {"firm": "Acme Pharma", "posted_date": "11/18/2026", "letter_date": "11/10/2026", "subject": "CGMP",
           "issuing_office": "Center for Drug Evaluation and Research | CDER", "wl_body_full": body,
           "url": "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/acme-1"}
    return findings_store.raw_signal_from_intake_item(rbf.rebuild_wl_item(raw, record_tier=False),
                                                      collected_at="2026-11-18T21:00:00Z")


def _mask(text):
    return text.replace(NAME, "[name omitted]")


class Base(unittest.TestCase):
    def setUp(self):
        self.old = _record(BODY)
        self.rid = self.old["raw_signal_id"]
        self.found = rbf.fe.findings_from_raw_signal(self.old)
        self.named = next(f for f in self.found if NAME in f["finding_text"])
        self.guard({self.rid: frozenset({self.named["finding_id"]})})

    def guard(self, ledger):
        p = mock.patch.object(hw, "hand_worded", return_value=ledger)
        p.start()
        self.addCleanup(p.stop)

    def live(self, *, masked, old_id=False):
        """저장된 행들. old_id = 저장된 번호가 지금 추출한 번호와 다른 글(옛 추출기로 저장)."""
        rows = [dict(f, scope_status="ok", review_status="accepted", finding_text_ko="국문",
                     finding_text=_mask(f["finding_text"]) if masked else f["finding_text"]) for f in self.found]
        fid = self.named["finding_id"]
        if old_id:
            fid = "finding-" + "0" * 24
            for r in rows:
                if r["finding_id"] == self.named["finding_id"]:
                    r["finding_id"] = fid
        self.guard({self.rid: frozenset({fid})})
        return rows

    def append(self, findings, live, **kw):
        posted, ids = [], {r["finding_id"] for r in live}

        def post(url, json=None, **_kw):
            new = [r for r in json if r["finding_id"] not in ids]      # on_conflict finding_id, ignore-duplicates
            posted.extend(new)
            resp = mock.Mock(status_code=201)
            resp.json.return_value = [{"finding_id": r["finding_id"]} for r in new]
            return resp

        def page(_b, _k, _t, **_kw):
            return 200, live, {"Content-Range": f"0-{len(live)}/{len(live)}"}, ""

        out = io.StringIO()
        with mock.patch.object(fsa.requests, "post", side_effect=post), \
                mock.patch("findings_supabase_backfill._get_page", side_effect=page), contextlib.redirect_stdout(out):
            result = fsa._append_findings_batch(BASE, KEY, findings, **kw)
        return posted, result, out.getvalue()


class SameBodyTest(Base):
    """같은 본문을 다시 뽑아 넣을 때."""

    def test_masked_row_with_an_older_id_does_not_come_back(self):
        live = self.live(masked=True, old_id=True)
        posted, (inserted, duplicate, failed, notes), out = self.append(self.found, live)
        self.assertEqual((posted, inserted, failed), ([], 0, False))
        self.assertEqual(duplicate, len(self.found) - 1)
        self.assertIn(self.named["finding_id"], " ".join(notes))           # 버리지 않고 번호로 알린다
        self.assertIn(self.named["finding_id"], out)
        self.assertNotIn(NAME, " ".join(notes) + out)

    def test_without_the_list_the_name_would_come_back(self):
        """막는 장치가 실제로 하는 일 — 명단이 비면 이름이 든 글이 새 글로 들어간다."""
        live = self.live(masked=True, old_id=True)
        self.guard({})
        posted, _r, _out = self.append(self.found, live)
        self.assertEqual([p["finding_id"] for p in posted], [self.named["finding_id"]])

    def test_masked_row_with_the_same_id_is_a_plain_duplicate(self):
        posted, result, out = self.append(self.found, self.live(masked=True))
        self.assertEqual((posted, result), ([], (0, len(self.found), False, [])))
        self.assertEqual(out, "")

    def test_before_the_wording_is_changed_nothing_differs(self):
        for old_id in (False, True):
            posted, result, out = self.append(self.found, self.live(masked=False, old_id=old_id))
            self.assertEqual((posted, result, out), ([], (0, len(self.found), False, []), ""), old_id)

    def test_other_letters_are_untouched(self):
        self.guard({"rawsig-" + "f" * 24: frozenset({"finding-" + "f" * 24})})
        posted, (inserted, _d, failed, notes), _out = self.append(self.found, [])
        self.assertEqual((len(posted), inserted, failed, notes), (len(self.found), len(self.found), False, []))

    def test_a_person_can_approve_by_number(self):
        live = self.live(masked=True, old_id=True)
        posted, result, _out = self.append(self.found, live, approved_ids=[self.named["finding_id"]])
        self.assertEqual((len(posted), result[3]), (1, []))


class ChangedBodyTest(Base):
    """FDA 본문이 바뀌어 다시 맞출 때."""

    def follow(self, body, live, **kw):
        sent, out = [], io.StringIO()

        def append(_b, _k, rows):
            sent.extend(rows)
            return len(rows), 0, False, []
        with contextlib.redirect_stdout(out):
            summary, plan = rbf.followup(BASE, KEY, [(self.old, _record(body))], dry_run=False,
                                         get_rows=lambda *a: live, append_fn=append, **kw)
        return sent, summary, plan, out.getvalue()

    CHANGED = BODY.replace("(21 CFR 211.22(d)).", "(21 CFR 211.22(d)). Your firm also lacked written procedures.")

    def test_name_does_not_come_back_as_a_new_row_or_a_restore(self):
        for masked, old_id in ((True, False), (True, True), (False, False)):
            with self.subTest(masked=masked, old_id=old_id):
                live = self.live(masked=masked, old_id=old_id)
                sent, summary, plan, out = self.follow(self.CHANGED, live)
                self.assertEqual((sent, plan["items"]), ([], []))
                self.assertTrue(summary["hand_worded_held"])
                for h in summary["hand_worded_held"]:
                    self.assertEqual(h["raw_signal_id"], self.rid)
                    self.assertIn(h["finding_id"], out)
                self.assertNotIn(NAME, json.dumps(summary, ensure_ascii=False) + out)
                self.assertEqual(rbf.unresolved(summary), [])

    def test_text_put_in_front_is_held_too(self):
        body = BODY.replace("1. Your firm failed", "1. After review of your records, your firm failed", 1)
        for masked in (False, True):
            sent, summary, plan, _o = self.follow(body, self.live(masked=masked, old_id=True))
            self.assertFalse([t for t in sent + plan["items"] if NAME in t["finding_text"]], masked)
            self.assertTrue(summary["hand_worded_held"], masked)

    def test_without_the_list_the_name_would_come_back(self):
        live = self.live(masked=True)
        self.guard({})
        sent, summary, plan, _out = self.follow(self.CHANGED, live)
        self.assertTrue(any(NAME in f["finding_text"] for f in sent + plan["items"]))
        self.assertEqual(summary["hand_worded_held"], [])

    def test_a_person_can_approve_by_number(self):
        live = self.live(masked=True)
        _s, summary, _p, _o = self.follow(self.CHANGED, live)
        fid = summary["hand_worded_held"][0]["finding_id"]
        sent, summary, _p, _o = self.follow(self.CHANGED, live, insert_ids=[fid])
        self.assertEqual([f["finding_id"] for f in sent], [fid])
        self.assertEqual(summary["hand_worded_held"], [])

    def test_the_default_writer_receives_the_approved_numbers(self):
        with mock.patch.object(fsa, "_append_findings_batch", return_value=(0, 0, False, [])) as spy:
            rbf._default_append(BASE, KEY, [], bulk=None, approved_ids={"finding-a"})
        self.assertEqual(spy.call_args.kwargs["approved_ids"], {"finding-a"})


class ApplyTest(Base):
    """번역·복원 묶음이 저장된 글을 덮을 때."""

    def apply(self, live, **item):
        wrote = []

        def send(verb, _b, _k, *, params, json_body=None, timeout=0):
            wrote.append(json_body)
            return 200, [{"finding_id": live["finding_id"]}], ""
        item = {"finding_id": live["finding_id"], "translation_method": "llm_assisted", **item}
        with mock.patch.object(svc, "_send_findings_request", side_effect=send):
            outcome, detail = svc._apply_one_finding(BASE, KEY, item, live_rows=[live])
        self.assertNotIn(NAME, detail)
        return outcome, detail, wrote

    def _restore(self, live, text, ko):
        return self.apply(live, kind="restore", finding_text_old_md5=svc._md5_text(live["finding_text"]),
                          finding_text=text, finding_text_ko=ko)

    def setUp(self):
        super().setUp()
        self.fid = self.named["finding_id"]
        self.plain = {"finding_id": self.fid, "finding_text": self.named["finding_text"], "finding_text_ko": f"대표 {NAME}의 진술",
                      "translation_method": "llm_assisted"}
        self.masked = dict(self.plain, finding_text=_mask(self.plain["finding_text"]), finding_text_ko="대표 [이름 생략]의 진술")

    def test_changing_the_wording_itself_is_allowed(self):
        outcome, _d, wrote = self._restore(self.plain, self.masked["finding_text"], self.masked["finding_text_ko"])
        self.assertEqual((outcome, len(wrote)), ("succeeded", 1))

    def test_going_back_is_refused_and_reported_by_number(self):
        longer = " Your firm also lacked written procedures."
        for text, ko in ((self.plain["finding_text"], self.plain["finding_text_ko"]),
                         (self.plain["finding_text"] + longer, self.masked["finding_text_ko"]),
                         (self.masked["finding_text"] + longer, self.plain["finding_text_ko"])):
            outcome, detail, wrote = self._restore(self.masked, text, ko)
            self.assertEqual((outcome, wrote), ("errored", []))
            self.assertIn(self.fid, detail)

    def test_korean_only_fix_must_keep_the_wording(self):
        outcome, _d, wrote = self.apply(self.masked, finding_text=self.masked["finding_text"],
                                        finding_text_ko=self.plain["finding_text_ko"])
        self.assertEqual((outcome, wrote), ("errored", []))
        outcome, _d, wrote = self.apply(self.masked, finding_text=self.masked["finding_text"],
                                        finding_text_ko="대표 [이름 생략]의 말")
        self.assertEqual((outcome, len(wrote)), ("succeeded", 1))

    def test_a_longer_text_that_keeps_the_wording_is_allowed(self):
        outcome, _d, _w = self._restore(self.masked, self.masked["finding_text"] + " More.", self.masked["finding_text_ko"])
        self.assertEqual(outcome, "succeeded")

    def test_rows_outside_the_list_are_untouched(self):
        self.guard({})
        self.assertEqual(self._restore(self.masked, self.plain["finding_text"], self.plain["finding_text_ko"])[0], "succeeded")


class LedgerTest(unittest.TestCase):
    def test_file_holds_numbers_only(self):
        ledger = hw.hand_worded()
        self.assertTrue(ledger)
        data = json.loads(hw.LEDGER.read_text(encoding="utf-8"))
        for it in data["items"]:
            self.assertEqual(set(it), {"raw_signal_id", "finding_id"})
        self.assertIsNone(re.search(r"md5|sha|hash", hw.LEDGER.read_text(encoding="utf-8")))

    def test_broken_or_missing_file_stops_instead_of_passing(self):
        good = {"raw_signal_id": "rawsig-" + "a" * 24, "finding_id": "finding-" + "a" * 24}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.json"
            for body in (None, "{", json.dumps({"schema_version": "other", "items": [good]}),
                         json.dumps({"schema_version": hw.SCHEMA_VERSION, "items": [dict(good, name="x")]})):
                if body is not None:
                    path.write_text(body, encoding="utf-8")
                with self.assertRaises(ValueError):
                    hw.hand_worded.__wrapped__(path)


if __name__ == "__main__":
    unittest.main()
