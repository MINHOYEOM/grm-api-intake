"""[머리말 보존 2026-12-23] 저장 본문은 인사말 뒤부터 담고, 위반항목·등급·지적은 종전처럼 판정 구간만 읽는다.

시험 자료의 업체·사람·주소는 모두 지어낸 것이다.
"""
from __future__ import annotations

import json
import unittest
from unittest import mock

import backfill_wl_body_recovery as recovery
import backfill_wl_violations_reextract as reextract
import card_scaffold as cs
import collect_fda_backfill as cfb
import collect_intake as ci
import findings_extractors as fe
import findings_store
import raw_body_followup as rbf
import raw_update
from grm_common import SOURCE_FDA_WL
from wl_body_text import MAIN_START_KEY, WlBody, main_body, stored_body

LEAD = ("This warning letter advises you of significant violations identified during a U.S. Food and Drug "
        "Administration (FDA) review of your website, https://www.example.com, in November 2026. "
        "Within 15 working days, respond in writing. Send your written response to the address below. "
        "1. Correct the violations described in 21 CFR 211.22 as current good manufacturing practice requires.")
MAIN = ("FDA Review Violations were identified during the review of your website. Unapproved New Drug Violations "
        "Your firm failed to obtain approval for Exampledrug tablets, which are new drugs under section 505(a) "
        "of the FD&C Act, 21 U.S.C. 355(a). Your firm introduced these products into interstate commerce in "
        "violation of section 301(d) of the FD&C Act. Conclusion The violations cited in this letter are not "
        "intended to be an all-inclusive list.")
URL = "https://www.fda.gov/warning-letters/example-firm-123456-12112026"


def _html(salutation: str = "Reference number: MARCS-CMS 123456 <p>To Example Firm:</p>", lead: str = LEAD,
          main: str = MAIN) -> str:
    return (f"<nav>Home Menu</nav><p>Example Firm</p><p>December 11, 2026</p><h2>WARNING LETTER</h2>"
            f"{salutation} <p>{lead}</p> <p>{main}</p><footer>Content current as of: 12/15/2026</footer>")


def _raw(**kw: object) -> dict:
    return {"firm": "Example Firm", "posted_date": "12/15/2026", "letter_date": "12/11/2026",
            "issuing_office": "Center for Drug Evaluation and Research (CDER)",
            "subject": "Unapproved New Drugs/Misbranded", "url": URL, **kw}


def _build(html: str) -> dict:
    item = rbf.rebuild_wl_item(_raw(), excerpt=(ci._extract_wl_body_excerpt(html), "ok"),
                               full=(ci._extract_wl_body_full(html), "ok"), record_tier=False)
    return item.raw_payload | {"_tier": item.signal_tier}


def _old(html: str) -> dict:
    """머리말을 버리던 때의 저장본 — 판정 구간만, 위치 칸 없음."""
    raw = _build(html)
    raw["wl_body_full"] = main_body(raw)
    raw.pop(MAIN_START_KEY, None)
    raw.pop("_tier")
    return raw


def _findings(raw: dict) -> list[str]:
    item = rbf.rebuild_wl_item(raw, record_tier=False)
    signal = findings_store.raw_signal_from_intake_item(item) | {"raw_json": json.dumps(raw)}
    return [f["finding_text"] for f in fe.findings_from_raw_signal(signal)]


class StoredBodyTests(unittest.TestCase):
    def test_new_salutations_keep_the_whole_lead(self) -> None:
        for salutation in ("Reference number: MARCS-CMS 123456 <p>To Example Firm:</p>",
                           "Reference number: 320-27-99 <p>To Example Labs, Inc.:</p>",
                           "Reference Number: 123456 <p>To Sample Shop:</p>"):
            with self.subTest(salutation=salutation):
                full = ci._extract_wl_body_full(_html(salutation))
                self.assertTrue(full.startswith(LEAD))
                self.assertTrue(full.main.startswith("FDA Review Violations were identified"))
                self.assertEqual(full, f"{LEAD} {full.main}")

    def test_dear_letter_keeps_the_paragraphs_before_the_inspection_anchor(self) -> None:
        lead = "The FDA inspected your facility, Example Labs, at 1 Example Road, from March 1 to March 5, 2026."
        main = "During our inspection, our investigators observed that your firm failed to clean equipment. " * 4
        full = ci._extract_wl_body_full(_html("<p>Dear Sir:</p>", lead, main))
        self.assertTrue(full.startswith(lead))
        self.assertTrue(full.main.startswith("During our inspection"))

    def test_unknown_salutation_stores_from_the_title_and_keeps_the_main_region(self) -> None:
        """종전에는 판정 구간부터 저장해(main_start 0) 모르는 인사말의 서한이 앞부분을 말없이 잃었다. 이제 서한 제목부터
        담고, 위반을 판정하는 구간은 아는 인사말일 때와 글자까지 같다."""
        full = ci._extract_wl_body_full(_html("<p>Greetings Example Firm.</p>"))
        main = ci._extract_wl_body_full(_html()).main
        self.assertTrue(main.startswith(MAIN))
        self.assertEqual(full, f"WARNING LETTER Greetings Example Firm. {LEAD} {main}")
        self.assertEqual(full[full.main_start:], main)
        self.assertEqual(full.main, main)

    def test_excerpt_starts_at_the_main_region(self) -> None:
        self.assertTrue(ci._extract_wl_body_excerpt(_html()).startswith("FDA Review Violations"))

    def test_position_survives_storage_and_bad_positions_fall_back_to_the_whole_body(self) -> None:
        raw = json.loads(json.dumps(_build(_html())))
        self.assertEqual(raw[MAIN_START_KEY], len(LEAD) + 1)
        self.assertTrue(main_body(raw).startswith("FDA Review Violations"))
        for bad in (None, -1, True, "12", 10 ** 9):
            self.assertEqual(main_body({**raw, MAIN_START_KEY: bad}), raw["wl_body_full"])


class ConsumersReadTheMainRegionTests(unittest.TestCase):
    """머리말에 번호 항목·21 CFR 211·cGMP 낱말을 일부러 넣었다 — 전문을 읽는 소비처는 결과가 달라진다."""

    def test_violations_tier_and_findings_match_the_old_storage(self) -> None:
        new, old = _build(_html()), _old(_html())
        rebuilt = rbf.rebuild_wl_item(old, record_tier=False)
        self.assertEqual(new["_tier"], rebuilt.signal_tier)
        for key in ("wl_violations", "wl_violations_status", "wl_body_excerpt"):
            self.assertEqual(new.get(key), rebuilt.raw_payload.get(key), key)
        self.assertEqual(_findings(new), _findings(old))
        self.assertTrue(_findings(new))
        self.assertFalse(any("15 working days" in t for t in _findings(new)))

    def test_a_numbered_item_in_the_lead_is_not_a_violation(self) -> None:
        lead = "1. Your firm failed to establish adequate laboratory controls (21 CFR 211.160(b)). Details. "
        main = "2. Your firm failed to clean and maintain equipment (21 CFR 211.67(a)). Details."
        self.assertEqual(len(ci.extract_wl_violations_detail(lead + main)[0]), 2)
        item = rbf.rebuild_wl_item(_raw(), excerpt=(main, "ok"), full=(WlBody(lead + main, len(lead)), "ok"),
                                   record_tier=False)
        self.assertEqual(len(item.raw_payload["wl_violations"]), 1)
        self.assertIn("211.67(a)", json.dumps(item.raw_payload["wl_violations"]))

    def test_the_lead_would_change_the_tier_if_it_were_read(self) -> None:
        raw = _build(_html())
        office = raw["issuing_office"]
        self.assertTrue(ci.fda_wl_body_cgmp_floor(office, raw["wl_body_full"]))
        self.assertFalse(ci.fda_wl_body_cgmp_floor(office, main_body(raw)))

    def test_deep_analysis_input_is_the_main_region(self) -> None:
        """조립(`_refresh_wl_violations`)이 이 글에서 위반항목을 다시 뽑는다."""
        raw = _build(_html())
        card = cs.CardScaffold.__new__(cs.CardScaffold)
        card.__dict__.update(kind="warning-letter", raw=raw, deep_analysis_ready=True)
        self.assertEqual(card.deep_fields()["deep_analysis_input"]["body_full"], main_body(raw))

    def test_rebuilding_a_stored_row_keeps_the_position(self) -> None:
        raw = _build(_html())
        tier = raw.pop("_tier")
        item = rbf.rebuild_wl_item(raw, record_tier=False)
        self.assertEqual(item.raw_payload, raw)
        self.assertEqual(item.signal_tier, tier)
        rows, status, _fmt = reextract.reextract_raw(raw)
        self.assertEqual((rows, status), (raw.get("wl_violations") or [], raw.get("wl_violations_status", "")))

    def test_every_write_path_stores_the_position(self) -> None:
        html = _html()
        with mock.patch.object(ci, "_fetch_wl_letter_html", return_value=(html, "ok")):
            live = ci._fetch_wl_body_full(URL)
            _excerpt, recovered, _status = recovery._fetch_letter(URL)
        _ex, backfilled = cfb._wl_body_results(html, "ok")
        for full in (live[0], recovered, backfilled[0]):
            self.assertIsInstance(full, WlBody)
            self.assertEqual(full.main_start, len(LEAD) + 1)
        self.assertIn(MAIN_START_KEY, recovery.KNOWN_RAW_KEYS)


class DailyUpdateTests(unittest.TestCase):
    def test_daily_update_does_not_fill_leads_into_stored_letters(self) -> None:
        today = _build(_html())
        today.pop("_tier")
        self.assertEqual(raw_update.decide(SOURCE_FDA_WL, _old(_html()), today)["kind"], "same")

    def test_a_real_correction_is_still_applied_with_the_lead(self) -> None:
        today = _build(_html(main=MAIN.replace("Exampledrug tablets", "Exampledrug tablets and Otherdrug capsules")))
        today.pop("_tier")
        decision = raw_update.decide(SOURCE_FDA_WL, _old(_html()), today)
        self.assertEqual(decision["kind"], "update")
        self.assertTrue(decision["merged"]["wl_body_full"].startswith(LEAD))
        self.assertTrue(main_body(decision["merged"]).startswith("FDA Review Violations"))

    def test_a_correction_in_the_lead_is_applied_once_the_lead_is_stored(self) -> None:
        stored, today = _build(_html()), _build(_html(lead=LEAD.replace("15 working", "30 working")))
        self.assertEqual(raw_update.decide(SOURCE_FDA_WL, stored, today)["kind"], "update")

    def test_an_old_position_is_not_left_on_a_new_body(self) -> None:
        stored = _build(_html())
        merged = raw_update.merge_today(stored, {"wl_body_full": "Another body"})
        self.assertNotIn(MAIN_START_KEY, merged)
        self.assertEqual(stored_body(merged).main, "Another body")


if __name__ == "__main__":
    unittest.main()
