#!/usr/bin/env python3
"""[12-24] 깨진 판독의 쪽 머리말('DATE(S)OF INS~CTION … TYPE ESTABUSHt.ENT INSPECTED')도 표제 앞 머리말로 알아본다 (실측 98283)."""
from __future__ import annotations

import unittest

import findings_extractors as fe

REAL = ("DATE(S)OF INS~CTION 5/17/2016- 5/25/2016* FEINU..,tK 3006899675 , St e A TYPE ESTABUSHt.ENT INSPECTED "
        "Producer of Sterile Drugs Aseptic processing areas are deficient regarding the system for monitoring environmental conditions.")


class GarbledHeaderTest(unittest.TestCase):
    def test_real_98283_is_recovered(self):
        self.assertTrue(fe._fda483_is_form_header_leak(REAL))
        self.assertEqual(fe.strip_leaked_header_prefix(REAL, "Producer of Sterile Drugs"),
                         "Aseptic processing areas are deficient regarding the system for monitoring environmental conditions.")

    def test_previous_shapes_still_work(self):
        t = "Suite 1200 TYPE OF ESTASUSHMENT INSPECTED Outsourcing Facility Aseptic processing areas are deficient regarding the system for monitoring environmental conditions."
        self.assertEqual(fe.strip_leaked_header_prefix(t, "Outsourcing Facility"),
                         "Aseptic processing areas are deficient regarding the system for monitoring environmental conditions.")

    def test_normal_sentences_are_untouched(self):
        for s in (
            "Procedures designed to prevent microbiological contamination of drug products purporting to be sterile are not established.",
            "The date(s) of inspection were not recorded on the type of establishment inspected form.",
            "Written procedures for the type of establishment inspected were not followed and the date of inspection was missing.",
            "Aseptic processing areas are deficient regarding the system for monitoring environmental conditions.",
        ):
            self.assertFalse(fe._fda483_is_form_header_leak(s), s)
            self.assertEqual(fe.strip_leaked_header_prefix(s, ""), s)


if __name__ == "__main__":
    unittest.main()
