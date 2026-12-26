"""제품 글을 인용한 따옴표 안의 번호('1. Apply … 2. Cover …')는 위반 항목이 아니다 (2026-12-26)."""
import unittest
from unittest import mock

import findings_extractors as fe
import wl_reextract as wr
from tests.test_wl_drug_section_1225 import END, rows

INTRO = "This letter concerns your firm's distribution of a numbing cream, an unapproved new drug under section 505(a) of the FD&C Act. "
STEPS = "1. Use a thick amount of the cream on the area. 2. Cover the area with a plastic wrap. 3. Remove the wrap and start the procedure."
CHARGE = "The product is misbranded under section 502(ee) of the FD&C Act, because it does not comply with section 505G. "
ITEMS = ("1. Your firm failed to establish written procedures for production (21 CFR 211.100(a)). "
         "2. Your firm failed to test each batch before release (21 CFR 211.165(a)). ")


def texts(body):
    return [f["finding_text"] for f in rows(body)]


class QuotedListTest(unittest.TestCase):
    def assert_whole(self, body):
        out = texts(body + END)
        self.assertEqual(1, len(out))
        self.assertTrue(out[0].endswith(body.strip()), out[0])       # 앞은 시험 도우미가 붙이는 서한 첫 문장

    def test_letter_with_only_quoted_numbers_is_kept_whole(self):
        body = INTRO + "Claims include: “Directions: . . . " + STEPS + "” [from your website] " + CHARGE
        self.assert_whole(body)

    def test_closing_mark_with_the_wrong_shape(self):
        for close in ("”", "“", '"'):
            with self.subTest(close):
                body = INTRO + "“Directions: . . . " + STEPS + close + " [from your website] " + CHARGE
                self.assert_whole(body)

    def test_headings_still_split_the_letter_and_give_the_category(self):
        body = (INTRO + "Unapproved New Drug Violations The cream is an unapproved new drug under section 505(a). “Directions: . . . "
                + STEPS + "” [from your label] It is not approved. Misbranded Drug Violations " + CHARGE)
        out = rows(body + END)
        self.assertEqual(2, len(out))
        self.assertIn(STEPS, out[0]["finding_text"])
        self.assertEqual(CHARGE.strip(), out[1]["finding_text"])
        self.assertEqual({"labeling_packaging"}, {f["category_code"] for f in out})

    def test_real_items_are_never_dropped(self):
        for lead in ("Your significant violations are as follows: ",
                     "You are a “clinical investigator. We wish to emphasize the following: ",        # 닫는 따옴표가 빠진 서한
                     "The “(b)(4)” product was sampled. Violations are as follows: "):
            for tail in ("", "Your “Batch Record” was blank. ", "Your label states safe and effective” on the carton. "):   # 끝은 여는 따옴표가 빠진 인용
                if "“clinical" in lead and "effective”" in tail:
                    continue                 # 앞은 안 닫히고 뒤는 안 열린 서한은 인용문과 모양이 같다
                with self.subTest(lead=lead, tail=tail):
                    self.assertEqual(2, len(texts(INTRO + lead + ITEMS + tail + END)))

    def test_letter_that_also_has_real_items_keeps_its_ids(self):
        body = INTRO + "“Benefits: . . . " + STEPS + "” [from your website] Your significant violations are as follows: " + ITEMS + END
        now = [f["finding_id"] for f in rows(body)]
        with mock.patch.object(fe, "_wl_numbers_all_quoted", lambda _t, _a: False):
            self.assertEqual(now, [f["finding_id"] for f in rows(body)])

    def test_rule_takes_part_in_the_preview(self):
        self.assertEqual(set(wr._LEGACY), set(wr.CAUSES))
        body = INTRO + "“Directions: . . . " + STEPS + "” [from your website] " + CHARGE + END
        with mock.patch.object(wr, "_texts", lambda _s: texts(body)):
            self.assertIn("quoted_list", wr.diff_causes({"raw_signal_id": "r"})[2])


if __name__ == "__main__":
    unittest.main()
