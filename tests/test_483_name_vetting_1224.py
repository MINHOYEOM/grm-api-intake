#!/usr/bin/env python3
"""[12-24] 전문 소급이 새로 채우는 실사관 이름 점검 — 1번만 나오고 다른 문서에 없으면 needs-eye."""
from __future__ import annotations

import json
import unittest

import backfill_483_body_full as bb
import backfill_483_inspectors_from_body as ib

BODY2 = ("EMPLOYEE(S) SIGNATURE\nSEE REVERSE\nArsen Karapetyan, Investigator\n8/23/2019\nOF THIS PAGE\n"
         "Digitally signed by Arsen Karapetyan\n")
BODY1 = "EMPLOYEE(S) SIGNATURE\nSEE REVERSE\nRachael A Molliver, Investigator\n8/23/2019\nOF THIS PAGE\n"


def row(doc, raw=None):
    return {"raw_signal_id": "r-" + doc, "document_id": doc, "raw_sha256": "x", "row_json": "",
            "raw_json": json.dumps(raw or {})}


class VetTest(unittest.TestCase):
    def test_two_mentions_fill(self):
        ok, eye = ib.vet_new_names(["Arsen Karapetyan"], BODY2, "d1", {})
        self.assertEqual((ok, eye), (["Arsen Karapetyan"], []))

    def test_single_mention_not_in_roster_is_needs_eye(self):
        ok, eye = ib.vet_new_names(["Rachael A Molliver"], BODY1, "d1", {})
        self.assertEqual(ok, [])
        self.assertEqual(eye[0]["name"], "Rachael A Molliver")
        self.assertEqual(eye[0]["count"], 1)

    def test_single_mention_in_other_document_roster_fills_ignoring_case_and_periods(self):
        roster = ib.build_roster([("d9", ["RACHAEL A. MOLLIVER"])])
        ok, _ = ib.vet_new_names(["Rachael A Molliver"], BODY1, "d1", roster)
        self.assertEqual(ok, ["Rachael A Molliver"])

    def test_own_document_in_roster_does_not_count(self):
        roster = ib.build_roster([("d1", ["Rachael A Molliver"])])
        ok, eye = ib.vet_new_names(["Rachael A Molliver"], BODY1, "d1", roster)
        self.assertEqual((ok, len(eye)), ([], 1))

    def test_roster_unavailable_fills_nothing(self):
        ok, eye = ib.vet_new_names(["Arsen Karapetyan"], BODY2, "d1", None)
        self.assertEqual(ok, [])
        self.assertEqual(eye[0]["reason"], "roster-unavailable")

    def test_new_record_keeps_name_blank_and_reports_needs_eye(self):
        eye: list = []
        rec, _ = bb.new_record(row("d1"), BODY1, {}, eye)
        self.assertNotIn("fda483_inspectors", json.loads(rec["raw_json"]))
        self.assertEqual(len(eye), 1)
        rec2, _ = bb.new_record(row("d2"), BODY2, {}, [])
        self.assertEqual(json.loads(rec2["raw_json"])["fda483_inspectors"], ["Arsen Karapetyan"])

    def test_default_call_keeps_old_behaviour(self):
        rec, _ = bb.new_record(row("d1"), BODY1)
        self.assertEqual(json.loads(rec["raw_json"])["fda483_inspectors"], ["Rachael A Molliver"])

    def test_audit_reports_stored_names_with_single_mention(self):
        r1 = {"document_id": "d1", "raw_signal_id": "r1",
              "raw_json": json.dumps({"fda483_body_full": BODY1, "fda483_inspectors": ["Rachael A Molliver"]})}
        r2 = {"document_id": "d2", "raw_signal_id": "r2",
              "raw_json": json.dumps({"fda483_body_full": BODY2, "fda483_inspectors": ["Arsen Karapetyan"]})}
        rep = ib.run([r1, r2], apply=False, audit_filled=True)
        self.assertEqual([x["name"] for x in rep.stored_needs_eye], ["Rachael A Molliver"])


if __name__ == "__main__":
    unittest.main()
