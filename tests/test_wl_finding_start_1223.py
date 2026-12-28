"""새 경고서한 지적이 문장 첫머리에서 시작하는지 — 판정과 매일 점검 연결."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import findings_backlog_monitor as mon
import wl_finding_start as w

LAW = ("violation of sections 505(a) and 301(d) of the Federal Food, Drug, and Cosmetic Act (FD&C Act), "
       "21 U.S.C. 355(a) and 331(d). Your product is not recognized as safe.")
SENT = "As described below, your “Alpha” product is an unapproved new drug sold in " + LAW


class StartKindTest(unittest.TestCase):
    def test_cut_sentence_is_caught_whatever_its_first_letter(self):
        body = "FDA reviewed your website. " + SENT
        self.assertEqual(w.start_kind(body, LAW), w.START_MID)
        self.assertEqual(w.start_kind(body, SENT[SENT.index("“Alpha”"):]), w.START_MID)
        self.assertEqual(w.start_kind(LAW, LAW), w.START_MID)          # 저장 본문부터 잘린 서한
        self.assertEqual(w.start_kind("reviewed by the U.S. " + SENT, SENT), w.START_MID)
        self.assertEqual(w.start_kind("by the United States (U.S.) " + SENT, SENT), w.START_MID)

    def test_real_starts_are_fine(self):
        for before in ("", "FDA reviewed your website. ", "for “Alpha.” ", "in people. 1 ", "the following: ",
                       "with other remediations 2. ", "3) ", "Unapproved New Drug Violations ",
                       "the following. 1.", "Misbranded Drugs Charges ",
                       "August 1, 2025 WARNING LETTER ", "FDA Inspection "):
            self.assertEqual(w.start_kind(before + SENT, SENT), w.START_OK, before)

    def test_heading_without_a_period_is_a_real_start(self):
        """12-28: 새로 나눈 글 130건이 마침표 없는 소제목 뒤에서 시작한다고 잘못 걸렸다."""
        name = "“Alpha 5% Roll-On” is misbranded."
        for before, text in (("of the FDCA. Misbranded Drug Products ", "FDA investigators noted it."),
                             ("being adulterated Unapproved New Drug Products ", "Xerac AC products are drugs."),
                             ("your program. Misbranding Violation ", "ISLAND REMEDY is misbranded."),
                             ("Failure to register i. Misrepresentation in your registration ", "Your firm failed."),
                             ("B. Failure to Meet the Conditions of Section 503B ", "During the inspection, it failed."),
                             ("21 CFR 201.10(c)(4). Alpha 5% Roll-On ", name),
                             ("and 331(d). Misbranded Drug Violations Alpha 5% Roll-On ", name),
                             ("section 502(f)(2). Alpha 5% Roll-On and Beta Cream ", "Lastly, " + name)):
            self.assertEqual(w.start_kind(before + text, text), w.START_OK, before)
        for before, text in (("We reviewed your product ", name), ("We reviewed Alpha 5% Roll-On ", name),
                             ("product labeling for ", name), ("Marketing of ", "Xerac AC products are drugs.")):
            self.assertEqual(w.start_kind(before + text, text), w.START_MID, before)

    def test_same_product_list_in_an_earlier_sentence(self):
        names = "“Alpha Instant Rosacea and Acne Stopper Face Balm,” “Beta Body Acne Balm for Face and Body,” and “Gamma Joint and Muscle Repair Balm”"
        text = names + " are misbranded drugs."
        body = f"Based on a review of product labels, {names} are drugs. Misbranded Drug Violations {text}"
        self.assertGreater(len(names), w._PROBE_CHARS)
        self.assertEqual(w.start_kind(body, text), w.START_OK)
        self.assertEqual(w.start_kind(body, names + " are drugs."), w.START_MID)

    def test_lowercase_product_name_at_a_sentence_start_is_fine(self):
        for name in ("iKids-Growth is an unapproved new drug.", "www.example.com offers new drugs."):
            self.assertEqual(w.start_kind("We reviewed it. " + name, name), w.START_OK)
            self.assertEqual(w.start_kind(name, name), w.START_OK)

    def test_end_cut_is_judged_by_what_follows(self):
        body = SENT + " Please contact FDA at a@fda.hhs.gov Sincerely, /S/ and other remediations 2. Your firm failed"
        for end in ("introduct", "Food, Drug", "your “Alpha” product", "Your product is"):
            cut = SENT[:SENT.index(end) + len(end)] if end in SENT else SENT[:-20]
            self.assertTrue(w.end_is_cut(body, cut), cut[-30:])
            self.assertTrue(w.end_is_cut(body, cut + "…"), cut[-30:])
        for whole in (SENT, body[:body.index(" Sincerely")], body[:body.index(" 2. Your")] + "…", "Not in the body at all"):
            self.assertFalse(w.end_is_cut(body, whole), whole[-30:])
        self.assertFalse(w.end_is_cut("It treats people. 1 This product", "It treats people. 1"))
        # 문장부호로 끝났으면 뒤가 소문자 글머리(o)로 이어져도 잘린 것이 아니다
        self.assertFalse(w.end_is_cut("Your firm failed to test each batch. o Explain the plan.",
                                      "Your firm failed to test each batch."))

    def test_text_not_in_body_is_counted_apart(self):
        got = w.audit([{"finding_id": "a", "raw_signal_id": "r", "finding_text": LAW},
                       {"finding_id": "b", "raw_signal_id": "r", "finding_text": "Your firm failed to test."},
                       {"finding_id": "c", "raw_signal_id": "r", "finding_text": SENT}], {"r": SENT})
        self.assertEqual((got["checked"], got["ok"], got["mid_sentence"], got["not_in_body"], got["mid_ids"]),
                         (3, 1, 1, 1, ["a"]))


class ForeignTextTest(unittest.TestCase):
    def test_text_from_another_letter(self):
        other = "Failure to establish and maintain procedures for acceptance activities of the device. " * 3
        self.assertTrue(w.is_foreign(SENT, other))
        got = w.audit([{"finding_id": "a", "raw_signal_id": "r", "finding_text": other},
                       {"finding_id": "b", "raw_signal_id": "r", "finding_text": SENT}], {"r": SENT})
        self.assertEqual((got[w.FOREIGN], got["foreign_ids"]), (1, ["a"]))
        self.assertEqual([b["code"] for b in mon.evaluate_wl_start(got)], [mon.WL_FOREIGN_CODE])

    def test_own_text_is_not_foreign(self):
        old_head = "During our inspection we observed the following. " + SENT       # 옛 판본: 첫머리만 다르다
        old_tail = SENT + " This closing sentence was edited in a later version of the letter, which we stored."
        for text in (SENT, SENT + "…", old_head, old_tail):
            self.assertFalse(w.is_foreign(SENT, text), text[-40:])
        self.assertFalse(w.is_foreign("", SENT))                                    # 본문이 없으면 판정하지 않는다

    def test_the_part_before_the_judged_region_is_still_this_letter(self):
        raw = {"wl_body_full": "Dear Sir: " + SENT + " 2. Failure to clean equipment."}
        raw["wl_body_main_start"] = raw["wl_body_full"].index("2. Failure")
        got = w.audit([{"finding_id": "a", "raw_signal_id": "r", "finding_text": SENT}], {"r": w.stored_body(raw)})
        self.assertEqual(got[w.FOREIGN], 0)


class ItemGapTest(unittest.TestCase):
    ONE = "Your firm failed to test each lot of components for identity before use in drug products. None was done."
    TWO = "Failure to clean equipment at appropriate intervals to prevent contamination of the drug. Residue was seen."

    def test_every_item_has_its_finding(self):
        for body in (f"CGMP Violations 1. {self.ONE} 2. {self.TWO}", f"the following: 1) {self.ONE} 2){self.TWO}"):
            self.assertEqual(w.item_gaps(body, [self.ONE, self.TWO]), [])

    def test_swallowed_and_dropped_items(self):
        body = f"CGMP Violations 1. {self.ONE} 2. {self.TWO}"
        self.assertEqual(w.item_gaps(body, [f"{self.ONE} 2. {self.TWO}"]), [2])
        self.assertEqual(w.item_gaps(body, [self.TWO]), [1])

    def test_a_single_item_may_carry_its_lead_sentence(self):
        text = f"We observed violations including the following: 1. {self.ONE}"
        self.assertEqual(w.item_gaps(text, [text]), [])
        self.assertEqual(w.item_gaps(text, [self.TWO]), [1])

    def test_first_item_of_many_may_carry_a_short_lead_only(self):
        lead = "During our inspection we observed violations including the following: Finished Drug Violations "
        body = f"{lead}1. {self.ONE} 2. {self.TWO}"
        self.assertEqual(w.item_gaps(body, [f"{lead}1. {self.ONE}", self.TWO]), [])
        self.assertEqual(w.item_gaps(body, [f"{lead}1. {self.ONE} 2. {self.TWO}"]), [2])
        other = "FDA collected samples of your drug products and found microbial contamination in each lot. " * 5
        self.assertEqual(w.item_gaps(other + body, [f"{other}{lead}1. {self.ONE}", self.TWO]), [1])

    def test_the_part_before_the_judged_region_counts(self):
        raw = {"wl_body_full": f"Dear Sir: 1. {self.ONE} 2. {self.TWO}"}
        raw["wl_body_main_start"] = raw["wl_body_full"].index("2. Failure")
        audit = w.audit([{"finding_id": "f", "raw_signal_id": "r", "finding_text": self.TWO}],
                        {"r": w.stored_body(raw)}, {"r": [self.TWO]})
        self.assertEqual((audit[w.ITEM_GAP], audit["gap_ids"]), (1, ["r 1번"]))

    def test_other_numbers_are_not_items(self):
        for text in ("prevention of COVID-19. Your firm will be added to a list.", "21 CFR 211.22 Your firm lacks one.",
                     "21 CFR part 50. Failure to obtain consent.", "See item 1. Your firm did not answer.",
                     "under 21 CFR 312.2. You failed to comply."):
            self.assertEqual(w.item_gaps(text, []), [], text)


class ReviewedGapTest(unittest.TestCase):
    """사람이 판정한 항목만, 판정한 글이 그대로일 때만 접는다. 새 누락은 그대로 잡힌다."""
    RID = "rawsig-" + "a" * 24
    ONE, TWO, THREE = ItemGapTest.ONE, ItemGapTest.TWO, "Your firm failed to keep complete laboratory records for each batch (21 CFR 211.194)."
    INTRO = "FDA collected samples of your drug products and found microbial contamination in each lot. " * 6

    def setUp(self):
        self.body = f"{self.INTRO}CGMP Violations 1. {self.ONE} 2. {self.TWO} 3. {self.THREE}"
        self.held = f"{self.INTRO}CGMP Violations 1. {self.ONE}"
        self.listed = {(self.RID, 1): hashlib.md5(self.held.encode()).hexdigest()}

    def _audit(self, texts, *, body=None, rid=None, reviewed=None):
        rid = rid or self.RID
        out = w.audit([], {rid: body or self.body}, {rid: texts}, self.listed if reviewed is None else reviewed)
        return out["gap_ids"], out["gap_reviewed_ids"]

    def test_reviewed_item_is_counted_apart(self):
        texts = [self.held, self.TWO, self.THREE]
        self.assertEqual(self._audit(texts), ([], [f"{self.RID} 1번"]))
        self.assertEqual(self._audit(texts, reviewed={}), ([f"{self.RID} 1번"], []))

    def test_other_letters_and_other_items_still_alert(self):
        other = "rawsig-" + "b" * 24
        self.assertEqual(self._audit([self.held, self.TWO, self.THREE], rid=other), ([f"{other} 1번"], []))
        self.assertEqual(self._audit([self.held, self.THREE]), ([f"{self.RID} 2번"], [f"{self.RID} 1번"]))
        self.assertEqual(self._audit([self.held, f"{self.TWO} 3. {self.THREE}"]), ([f"{self.RID} 3번"], [f"{self.RID} 1번"]))

    def test_alert_returns_when_the_judged_text_changes_or_goes(self):
        for texts in ([self.TWO, self.THREE], [self.held + " More.", self.TWO, self.THREE],
                      [f"{self.INTRO}CGMP Violations", self.TWO, self.THREE]):
            self.assertEqual(self._audit(texts), ([f"{self.RID} 1번"], []), texts[0][-40:])

    def test_alert_returns_when_the_letter_gets_a_different_or_second_item_one(self):
        new = "Your firm failed to clean and sanitize equipment at appropriate intervals (21 CFR 211.67)."
        for body, label in ((self.body.replace(self.ONE, new), "1번"), (f"{self.body} Drug Violations 1. {new}", "1·1번")):
            self.assertEqual(self._audit([self.held, self.TWO, self.THREE], body=body), ([f"{self.RID} {label}"], []))

    def test_repository_list_is_valid(self):
        self.assertTrue(w.load_reviewed())

    def test_broken_list_is_refused(self):
        good = {"raw_signal_id": self.RID, "item": 1, "held_in_md5": "0" * 32, "reviewed_on": "2026-12-26", "reason": "r"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.json"
            path.write_text(json.dumps({"schema_version": w.REVIEWED_SCHEMA, "items": [good]}), encoding="utf-8")
            self.assertEqual(w.load_reviewed(path), {(self.RID, 1): "0" * 32})
            for bad in ({"items": [good]}, *({"schema_version": w.REVIEWED_SCHEMA, "items": items} for items in (
                    [dict(good, held_in_md5="")], [dict(good, item="1")], [dict(good, item=True)], [dict(good, reason="")], [good, good]))):
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError):
                    w.load_reviewed(path)
            with self.assertRaises(ValueError):
                w.load_reviewed(Path(tmp) / "none.json")


class _Resp:
    def __init__(self, rows, status=200):
        self.status_code, self._rows = status, rows

    def json(self):
        return self._rows


class MonitorTest(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 23, tzinfo=dt.timezone.utc)

    def _run(self, finding_text, status=200):
        seen = []

        def get(url, *, headers, params, timeout):
            seen.append((url, params))
            if url.endswith("/raw_signals"):
                return _Resp([{"raw_signal_id": "r", "raw_json": json.dumps({"wl_body_full": SENT})}])
            return _Resp([{"finding_id": "f1", "raw_signal_id": "r", "finding_text": finding_text}], status)

        rpc = {"findings_stats": {"totals": {"findings": 1, "public_findings": 1}, "by_review_status": []},
               "extraction_gap_by_source": {"generated_at": "2026-12-23T00:00:00Z", "sources": []},
               "findings_country_unmapped": []}
        with mock.patch.object(mon, "_post_stats_rpc",
                               lambda *a, rpc="findings_stats", _r=rpc, **k: (200, _r[rpc], "")), \
                mock.patch.object(w.requests, "get", get):
            report = mon.run_monitor("https://x.supabase.co", "KEY", now=self.NOW, wl_start_days=14)
        return report, seen

    def test_cut_finding_turns_the_monitor_red(self):
        report, seen = self._run(LAW)
        self.assertEqual(report["status"], "failure")
        self.assertIn(mon.WL_START_CODE, [b["code"] for b in report["breaches"]])
        self.assertIn("f1", report["breaches"][-1]["message"])
        self.assertNotIn("KEY", json.dumps(report))
        params = seen[0][1]
        self.assertEqual((params["source"], params["scope_status"], params["review_status"], params["ingested_at"]),
                         ("eq.FDA Warning Letter", "eq.ok", "neq.rejected", "gte.2026-12-09T00:00:00Z"))

    def test_finding_cut_at_the_end_turns_the_monitor_red(self):
        report, _ = self._run(SENT[:-25])
        self.assertEqual(report["status"], "failure")
        self.assertIn(mon.WL_END_CODE, [b["code"] for b in report["breaches"]])

    def test_whole_finding_is_green(self):
        report, _ = self._run(SENT)
        self.assertFalse({mon.WL_START_CODE, mon.WL_END_CODE} & {b["code"] for b in report["breaches"]})
        self.assertEqual(report["wl_finding_start"]["ok"], 1)

    def test_missing_item_turns_the_monitor_red(self):
        with mock.patch.object(w, "item_gaps", return_value=[2]):
            report, seen = self._run(SENT)
        breach = next(b for b in report["breaches"] if b["code"] == mon.WL_GAP_CODE)
        self.assertIn("r 2번", breach["message"])
        self.assertEqual(seen[-1][1]["raw_signal_id"], "in.(r)")
        self.assertNotIn("review_status", seen[-1][1])

    def test_unreadable_reviewed_list_is_error_and_hides_nothing(self):
        with mock.patch.object(w, "item_gaps", return_value=[2]), \
                mock.patch.object(w, "load_reviewed", side_effect=ValueError("x.json: KeyError")):
            report, _ = self._run(SENT)
        self.assertEqual(report["status"], "error")
        self.assertIn(mon.WL_GAP_CODE, [b["code"] for b in report["breaches"]])

    def test_query_failure_is_error_not_green(self):
        self.assertEqual(self._run(SENT, status=500)[0]["status"], "error")

    def test_daily_run_turns_the_check_on(self):
        with mock.patch.object(mon, "_resolve_credentials", return_value=("https://x.supabase.co", "KEY")), \
                mock.patch.object(mon, "run_monitor", return_value={"status": "ok", "breaches": [], "errors": []}) as run:
            mon.main([])
        self.assertEqual(run.call_args.kwargs["wl_start_days"], mon.DEFAULT_WL_START_DAYS)


if __name__ == "__main__":
    unittest.main()
