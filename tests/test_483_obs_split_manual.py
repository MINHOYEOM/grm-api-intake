"""backfill_483_obs_split — 사람 확정 경계·실사일(manual spec, 2026-12-16 #2241·#2242).

OCR 로 표지가 깨진 문서는 앵커 규칙이 못 나눈다. 사람이 PDF 로 정한 경계(context·label)로만 나누고,
PDF 실사일은 raw `inspection_date_verified` 와 findings.inspection_date 에 남긴다.
상세 조각은 실측 문서(fda483-136642·fda483-70798)의 표지 꼴만 남긴 합성 조각이다.
"""
from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backfill_483_obs_split as b  # noqa: E402
import grm_findings as gf  # noqa: E402

H6 = "Drug product samples are not representative of the entire batch and properly identified."
PRE = ("Your control procedure for sampling of in-process and finished products is inadequate "
       "in that it does not adopt statistical procedures. The stability samples interval is affected.")
H7 = "Aseptic processing areas are deficient regarding the system for monitoring environmental conditions."
D7 = "The filling machine is used to aseptically fill liquids and sterile drug vials into containers."
H8 = "A Field Alert Report was not submitted within three working days of receipt of information concerning change."
D8 = "Your Quality unit failed to submit Field Alert Reports within the required time frame for complaints."

ENTRY = {
    "document_id": "fda483-manual", "source": "https://www.fda.gov/media/1/download",
    "confirmed_by": "대표", "confirmed_at": "2026-12-15", "basis": "test", "host_number": "6",
    "cuts": [
        {"number": "7", "context": "REPEAT OBSERVATION OBSERV.\\fl.ON 7:", "label": "OBSERV.\\fl.ON 7:"},
        {"number": "8", "context": "OBSERV,\\TIO~ 8", "label": "OBSERV,\\TIO~ 8"},
    ],
    "inspection_date": {"date": "2001-02-23", "period": "1/29/01 - 2/23/01", "pdf_pages": "1"},
}


def _host_detail():
    return (f"{PRE} REPEAT OBSERVATION OBSERV.\\fl.ON 7: {H7} {D7} "
            f"OBSERV,\\TIO~ 8 {H8} {D8}")


def _obs():
    return [{"number": "5", "deficiency": "Procedures are not followed for sterile products.", "detail": "x"},
            {"number": "6", "deficiency": H6, "detail": _host_detail()},
            {"number": "10", "deficiency": "Control procedures are not established for the process.", "detail": "y"}]


def _row(obs, raw_extra=None):
    raw = {"firm": "X", "record_date": "07/11/2015", "fda_483_observations": obs, **(raw_extra or {})}
    return {"raw_signal_id": "rawsig-m", "document_id": "fda483-manual", "raw_sha256": "s",
            "raw_json": json.dumps(raw, ensure_ascii=False)}


class SplitManualTest(unittest.TestCase):
    def test_cuts_host_and_inserts_rows_after_it(self):
        new, plans = b.split_manual(_obs(), ENTRY)
        self.assertEqual([o["number"] for o in new], ["5", "6", "7", "8", "10"])
        self.assertEqual(new[1]["detail"], PRE)          # 앞 관찰은 경계 앞까지
        self.assertEqual(new[2]["deficiency"], H7)
        self.assertTrue(new[2]["detail"].startswith("REPEAT OBSERVATION "))   # 꼬리표는 새 관찰로
        self.assertIn(D7, new[2]["detail"])
        self.assertEqual(new[3]["deficiency"], H8)
        self.assertNotIn("OBSERV", new[3]["detail"])
        self.assertEqual(len(plans), 1)
        self.assertEqual([a["number"] for a in plans[0].added], ["7", "8"])

    def test_already_split_is_noop(self):
        new, _ = b.split_manual(_obs(), ENTRY)
        again, plans = b.split_manual(new, ENTRY)
        self.assertEqual(plans, [])
        self.assertEqual(again, new)

    def test_context_must_occur_exactly_once(self):
        obs = _obs()
        obs[1]["detail"] += " OBSERV,\\TIO~ 8 again"
        with self.assertRaises(b.ManualSplitError):
            b.split_manual(obs, ENTRY)

    def test_partial_numbers_present_is_refused(self):
        obs = _obs() + [{"number": "7", "deficiency": H7, "detail": ""}]
        with self.assertRaises(b.ManualSplitError):
            b.split_manual(obs, ENTRY)

    def test_spec_file_loads_and_lists_both_documents(self):
        spec = b.load_manual_spec()
        self.assertEqual(sorted(spec), ["fda483-136642", "fda483-70798"])
        self.assertEqual(spec["fda483-70798"]["inspection_date"]["date"], "2001-02-23")
        for entry in spec.values():
            self.assertTrue(entry["confirmed_by"])
            for cut in entry["cuts"]:
                self.assertIn(cut["label"], cut["context"])


class RunManualTest(unittest.TestCase):
    def test_dry_run_counts_split_date_and_findings_without_writing(self):
        calls, dates = [], []
        rep = b.run([_row(_obs())], dry_run=True, manual={"fda483-manual": ENTRY},
                    patch_fn=lambda r, raw: calls.append(raw),
                    findings_dates_fn=lambda rid: [{"finding_id": "f1", "inspection_date": "2015-07-11"},
                                                   {"finding_id": "f2", "inspection_date": "2015-07-11"}],
                    patch_dates_fn=lambda rid, d: dates.append(d) or 0)
        self.assertEqual((calls, dates), ([], []))
        self.assertEqual((rep.manual_docs, rep.docs_changed, rep.observations_added), (1, 1, 2))
        self.assertEqual((rep.inspection_dates_set, rep.findings_dates_to_fix), (1, 2))
        self.assertEqual(rep.docs_blocked, 0)

    def test_apply_writes_raw_then_findings_dates(self):
        order = []
        rep = b.run([_row(_obs())], dry_run=False, manual={"fda483-manual": ENTRY},
                    patch_fn=lambda r, raw: order.append(("raw", raw)),
                    findings_dates_fn=lambda rid: [],
                    patch_dates_fn=lambda rid, d: order.append(("dates", d)) or 37)
        self.assertEqual([k for k, _ in order], ["raw", "dates"])
        raw = order[0][1]
        self.assertEqual(raw[b.VERIFIED_DATE_KEY]["date"], "2001-02-23")
        self.assertEqual(raw[b.VERIFIED_DATE_KEY]["by"], "대표")
        self.assertEqual(raw["record_date"], "07/11/2015")          # 원천 메타데이터는 그대로
        self.assertEqual(gf.inspection_date_from_raw({"raw_json": raw}), "2001-02-23")
        self.assertEqual((rep.patched, rep.findings_dates_patched), (1, 37))

    def test_rerun_after_apply_only_reconciles_dates(self):
        new, _ = b.split_manual(_obs(), ENTRY)
        verified = b.verified_inspection_date(ENTRY)
        calls, dates = [], []
        rep = b.run([_row(new, {b.VERIFIED_DATE_KEY: verified})], dry_run=False,
                    manual={"fda483-manual": ENTRY}, patch_fn=lambda r, raw: calls.append(raw),
                    findings_dates_fn=lambda rid: [], patch_dates_fn=lambda rid, d: dates.append(d) or 0)
        self.assertEqual(calls, [])
        self.assertEqual(dates, ["2001-02-23"])
        self.assertEqual(rep.failed, 0)

    def test_bad_boundary_is_reported_not_written(self):
        entry = {**ENTRY, "cuts": [{"number": "7", "context": "NOT IN TEXT", "label": "NOT"}]}
        calls = []
        rep = b.run([_row(_obs())], dry_run=False, manual={"fda483-manual": entry},
                    patch_fn=lambda r, raw: calls.append(raw))
        self.assertEqual(calls, [])
        self.assertEqual(rep.failed, 1)
        self.assertIn("ManualSplitError", rep.errors[0])


class VerifiedInspectionDateTest(unittest.TestCase):
    def test_verified_date_wins_over_record_date(self):
        raw = {"record_date": "07/11/2015", "inspection_date_verified": {"date": "2001-02-23"}}
        self.assertEqual(gf.inspection_date_from_raw({"raw_json": raw}), "2001-02-23")

    def test_without_verified_record_date_is_used(self):
        self.assertEqual(gf.inspection_date_from_raw({"raw_json": {"record_date": "07/11/2015"}}), "2015-07-11")

    def test_invalid_verified_date_falls_back(self):
        raw = {"record_date": "07/11/2015", "inspection_date_verified": {"date": "2001-02-30"}}
        self.assertEqual(gf.inspection_date_from_raw({"raw_json": raw}), "2015-07-11")


if __name__ == "__main__":
    unittest.main()
