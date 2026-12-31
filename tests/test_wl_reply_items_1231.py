"""회신 평가 목록의 항목이 앞 항목에 묻히지 않고, 다음 절의 글자가 글 끝에 남지 않는다 (2026-12-31)."""
import unittest

import findings_extractors as fe
from tests.test_wl_drug_section_1225 import END, rows

ITEM1 = "1. Your firm failed to clean equipment at appropriate intervals (21 CFR 211.67(a)). "
ITEM3 = "3. Your firm failed to test each batch before release (21 CFR 211.165(a)). "


def texts(body):
    return [f["finding_text"] for f in rows(body + END)]


class ReplyItemTest(unittest.TestCase):
    def test_reply_items_after_a_quote_bracket_or_date_are_split(self):
        for tail in ("the pharmacist will “decide on the integrity of the preparation.” ",
                     "as required [21 CFR 111.210(h)(5)] ", "as listed in the table 3/28/2025 "):
            for head in ("Regarding your failure to perform a disinfectant efficacy study, your response is inadequate. ",
                         "Your smoke studies remain inadequate to show unidirectional airflow. ",
                         "In response to Observation 3, you did not provide the revised procedure or training records. ",
                         "You have not provided documentation that your labeling deficiencies were corrected. "):
                with self.subTest(tail=tail, head=head):
                    item1 = ITEM1 + "Your procedure lacks detail, " + tail
                    self.assertEqual([item1[3:].strip(), head.strip(), ITEM3[3:].strip()],
                                     texts(item1 + "2. " + head + ITEM3)[-3:])

    def test_a_number_out_of_order_is_not_an_item(self):
        body = ITEM1 + "The label says “sterile” 7. Your response is inadequate. "
        self.assertEqual(1, len(fe._wl_numbered_candidates(body)))


class NextSectionLetterTest(unittest.TestCase):
    def last(self, tail):
        return fe._WL_TRAILING_SECTION_NUMBER_RE.sub("", tail).strip()

    def test_letter_of_the_next_section_is_dropped(self):
        for end in ("this comprehensive evaluation.", "misbranded under section 502(f)(1) of the FDCA. 9", "(21 CFR 211.67(a))"):
            with self.subTest(end):
                self.assertEqual(end, self.last(end + " D. "))

    def test_letter_that_belongs_to_the_sentence_is_kept(self):
        for text in ("Donors were not screened for hepatitis E.", "You did not test for vitamin D.", "The product was stored in Room 4 B."):
            with self.subTest(text):
                self.assertEqual(text, self.last(text))


if __name__ == "__main__":
    unittest.main()
