#!/usr/bin/env python3
"""[12-24] `Generic Drug User Fee` 직함 서명란 + 일부만 채워진 행 확장 + 옛 대 새 규칙 비교."""
from __future__ import annotations

import unittest

import backfill_483_inspectors_from_body as bf
import collect_fda_483 as fda483

SIG_130650 = ("EMPLOYEE(S) SIGNATURE\nDATE ISSUED\nSEE REVERSE\nArsen Karapetyan, Investigator - Dedicated\n8/23/2019\n"
              "OF THIS PAGE\nDrug Cadre\nPratik S Upadhyay, Generic Drug User Fee\nAmendments (GDUFA)\n"
              "FORM FDA 483 (09/08)\n")
SIG_97294 = ("EMPLOYEE(S) SIGNATURE\nDATE ISSUED\nSEE REVERSE\nOF THIS PAGE\nJogy George, Generic Drug User Fee\n"
             "Amendments (GDUFA)\nSaleem A Akhtar, Generic Drug User Fee\nAmendments (GDUFA)\n3/25/2016\n")


class GdufaTitleTest(unittest.TestCase):
    def test_gdufa_names_are_read(self):
        names, reason = fda483._extract_483_inspectors_detail(SIG_130650)
        self.assertEqual(reason, "ok")
        self.assertIn("Pratik S Upadhyay", names)
        self.assertIn("Arsen Karapetyan", names)
        names, _ = fda483._extract_483_inspectors_detail(SIG_97294)
        self.assertEqual(sorted(names), ["Jogy George", "Saleem A Akhtar"])

    def test_title_text_never_becomes_a_name(self):
        for body in (SIG_130650, SIG_97294):
            for n in fda483._extract_483_inspectors_detail(body)[0]:
                self.assertNotRegex(n, r"(?i)generic|drug|user|fee|gdufa|amendments")

    def test_prose_without_signature_context_is_not_a_name(self):
        body = "Our review of Fee Schedule shows John Smith, Generic Drug User Fee applies to your firm."
        self.assertEqual(fda483._extract_483_inspectors_detail(body)[0], [])

    def test_two_spellings_still_drop_the_document(self):
        body = ("EMPLOYEE(S) SIGNATURE\nSEE REVERSE\nEileen A. Liu, CSO\n03/02/2023\n"
                "Bileen A. Liu, CSO\n03/02/2023\n")
        names, reason = fda483._extract_483_inspectors_detail(body)
        self.assertEqual((names, reason), ([], fda483.INSPECTORS_OCR_CONFLICT))

    def test_old_rule_misses_new_gains(self):
        row = {"document_id": "fda483-1", "raw_json": '{"fda483_body_full": %s}' % __import__("json").dumps(SIG_130650)}
        d = bf.rule_diff(row)
        self.assertEqual(d["gained"], ["Pratik S Upadhyay"])
        self.assertEqual(d["lost"], [])
        # 비교가 끝나면 새 규칙이 복원돼 있어야 한다
        self.assertIn("Pratik S Upadhyay", fda483._extract_483_inspectors_detail(SIG_130650)[0])

    def test_partial_row_extends_without_touching_stored_names(self):
        import json
        row = {"document_id": "fda483-1", "raw_signal_id": "r1",
               "raw_json": json.dumps({"fda483_body_full": SIG_130650, "fda483_inspectors": ["Arsen Karapetyan"]})}
        line = bf.extension(row)
        self.assertEqual(line["before"], ["Arsen Karapetyan"])
        self.assertEqual(line["after"], ["Arsen Karapetyan", "Pratik S Upadhyay"])

    def test_variant_spelling_is_not_appended(self):
        import json
        body = ("EMPLOYEE(S) SIGNATURE\nSEE REVERSE\nEileen A. Liu, CSO\n03/02/2023\n")
        row = {"document_id": "d", "raw_signal_id": "r",
               "raw_json": json.dumps({"fda483_body_full": body, "fda483_inspectors": ["Eileen A. Liu"]})}
        self.assertIsNone(bf.extension(row))


if __name__ == "__main__":
    unittest.main()
