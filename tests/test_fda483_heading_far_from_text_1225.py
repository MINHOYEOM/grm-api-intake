"""표제와 본문이 떨어져 있어 관찰이 소리 없이 사라지던 꼴(2026-12-25).

글 조각은 저장된 FDA 483 전문에서 옮긴 것이다(사람 이름·업체 이름은 예시로 바꿨다).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collect_fda_483 as c  # noqa: E402

HINTS = {"establishment_type": "Drug Manufacturer", "fei_number": "", "firm_name": "Example"}
FIRST = ("OBSERVATION 1\nLaboratory records do not include complete data derived from all tests.\n"
         "Specifically, your firm did not retain the raw chromatographic data for the assay.\n")
LAST = ("OBSERVATION 3\nEquipment and utensils are not cleaned at appropriate intervals.\n"
        "Specifically, the mixer was not cleaned between batches.\n")
# fda483-195249 — 서명란 조각, 다음 쪽 머리말, 그 뒤에야 본문
PAGE_BREAK = ("femme irasrasie\ngee\nSEE REVERSE | Alex\nExample, Investigator\n5/8/2026\nOF THIS PAGE | Pat Example, Investigator\n"
              "x arson\nFOOD AND DRUG ADMINISTRATION\nDISTRICT ADDRESS AND PHONE NUMBER\nDATE(S) OF INSPECTION\n"
              "158-15 Example Avenue\n5/4/2026-5/8/2026\nJamaica, NY 11433\n3450054\n~\n"
              "NAME AND TITLE OF INDIVIDUAL TO WHOM REPORT ISSUED\nFIRM NAME\nSTREET ADDRESS\n"
              "CITY, STATE, ZIP CODE, COUNTRY\nTYPE ESTABLISHMENT INSPECTED\n")
SECOND = ("Drug product containers are not protected from contamination during storage.\n"
          "Specifically, open containers were stored in the hallway.\n")


def rows(*parts: str) -> dict[str, dict[str, str]]:
    text = "DURING AN INSPECTION OF YOUR FIRM WE OBSERVED:\n" + "".join(parts)
    return {r["number"]: r for r in c._extract_483_observations_from_text(text, dict(HINTS))}


class HeadingAtPageBottomTest(unittest.TestCase):
    def test_text_on_the_next_page_belongs_to_the_heading(self):
        got = rows(FIRST, "OBSERVATION 2\n", PAGE_BREAK, SECOND, LAST)
        self.assertEqual(list(got), ["1", "2", "3"])
        self.assertEqual(got["2"]["deficiency"],
                         "Drug product containers are not protected from contamination during storage.")
        self.assertIn("open containers", got["2"]["detail"])
        self.assertNotIn("Investigator", got["2"]["deficiency"] + got["2"]["detail"])

    def test_redaction_scraps_between_heading_and_text(self):
        # fda483-107880 관찰 5 의 줄 모양
        got = rows(FIRST, "OBSERVATION 2\n(b) (4)\n.\nP\n“\n.\n", SECOND, LAST)
        self.assertEqual(list(got), ["1", "2", "3"])
        self.assertTrue(got["2"]["deficiency"].startswith("Drug product containers"))

    def test_heading_word_split_near_its_end(self):
        # fda483-113271 관찰 3
        got = rows(FIRST, "OBSERVATI\nON 2\n", SECOND, LAST)
        self.assertEqual(list(got), ["1", "2", "3"])
        self.assertNotIn("Drug product containers", got["1"]["detail"])

    def test_lost_prose_is_never_skipped(self):
        # 소문자로 이어지는 산문 뒤에 새 문장이 와도, 앞 글을 버리고 그 문장을 제목으로 삼지 않는다.
        seg = "\nand the records of the batch were not reviewed by the quality unit before release\n" + SECOND
        self.assertIsNone(c._readable_head_offset(seg))

    def test_form_values_are_not_a_title(self):
        self.assertIsNone(c._readable_head_offset("\n" + PAGE_BREAK))

    def test_facility_type_value_is_not_glued_to_the_title(self):
        # fda483-185964 — 판독이 낱말을 쪼갠 시설 유형 값
        got = rows(FIRST, "OBSERVATION 2\n", PAGE_BREAK, "Out sourc ing Fa c ility\n", SECOND, LAST)
        self.assertTrue(got["2"]["deficiency"].startswith("Drug product containers"))

    def test_garbled_text_stays_out(self):
        self.assertFalse(c._readable_title(
            "There is inadequate data in thCw sststi<CSstitsSSsS tM use v|lidation study to support a comparable}."))
        self.assertTrue(c._readable_title(
            "SOP# 3.020 entitled cleaning of the clean room does not identify the contact time used."))


class CrossReferenceTest(unittest.TestCase):
    def test_reference_to_an_earlier_483_does_not_hide_the_numbered_list(self):
        got = rows("1. Aseptic processing areas are deficient regarding the system for monitoring conditions.\n"
                   "Specifically, the alert level was not explained.\n"
                   "C. Observation 14 of the Form\nFDA 483 dated November 22, 2014 has not been corrected in that the\n"
                   "current vendor is not qualified.\n"
                   "2. Procedures designed to prevent microbiological contamination are not followed.\n"
                   "Specifically, operators did not sanitize gloves.\n"
                   "3. Written records of investigations are not always made.\nSpecifically, no record was made.\n")
        self.assertEqual(list(got), ["1", "2", "3"])

    def test_signature_read_as_number_zero_does_not_swallow_text(self):
        got = rows("1. Control procedures are not established which validate the manufacturing processes.\n"
                   "Specifically,\n"
                   "0. Example, CSO\nThere are no hold times validation for the bulk solution used in the manufacture.\n"
                   "2. Procedures designed to prevent microbiological contamination are not followed.\n"
                   "Specifically, operators did not sanitize gloves.\n")
        self.assertEqual(list(got), ["1", "2"])
        self.assertIn("hold times validation", got["1"]["detail"])

    def test_real_observation_read_as_number_zero_stays(self):
        # fda483-70774
        got = rows("0. The firm detected an unknown spot during the identity testing of eighteen lots.\n"
                   "Specifically, the first corrective action was to change the specification.\n")
        self.assertEqual(list(got), ["0"])


class ItemHeadingTest(unittest.TestCase):
    A = "Procedures designed to prevent contamination are not followed.\nSpecifically:\n1. SOP 100 was not followed by staff.\n2. SOP 200 was not followed by staff.\n"
    B = "Written records of investigations are not always made.\nSpecifically, no record was made.\n"
    C = "Hand washing facilities are not adequate for the work performed.\nSpecifically, no soap was available.\n"

    def test_item_headings_win_over_a_list_inside_an_item(self):
        # ITEM! · ITEM2 는 판독이 깨진 `ITEM 1` · 붙은 `ITEM 2`(120927)
        got = rows("ITEM!\n", self.A, "ITEM2\n", self.B, "ITEM\n\n3\n", self.C)
        self.assertEqual(list(got), ["1", "2", "3"])
        self.assertIn("SOP 200", got["1"]["detail"])

    def test_items_out_of_order_are_not_headings(self):
        self.assertEqual(c._item_heading_anchors("ITEM 1\nx\nITEM 4\nx\nITEM 9\nx\n"), [])
        self.assertEqual(c._item_heading_anchors("ITEM 1\nx\nITEM 2\nx\n"), [])


if __name__ == "__main__":
    unittest.main()
