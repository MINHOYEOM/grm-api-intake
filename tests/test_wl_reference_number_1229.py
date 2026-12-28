"""앞말에 딸린 수('OOS No. 14.')는 항목 번호가 아니고, 다음 목록의 제목은 앞 지적에 붙지 않는다 (2026-12-29)."""
import unittest

import findings_extractors as fe
import wl_reextract as wr
from tests.test_wl_drug_section_1225 import END, rows

ITEM1 = "1. Your firm failed to clean equipment at appropriate intervals (21 CFR 211.67(a)). "
ITEM3 = "3. Your firm failed to test each batch before release (21 CFR 211.165(a)). "


def texts(body):
    return [f["finding_text"] for f in rows(body + END)]


class ReferenceNumberTest(unittest.TestCase):
    def test_number_after_no_or_rev_does_not_split_the_sentence(self):
        for ref in ("were investigated in OOS No. 14. The scope of the investigation was not adequate.",
                    "contained FD&C Red No. 3. We recommend you review whether your products are adulterated.",
                    "follow your SOP, Rev. 00. However, your SOP is inadequate."):
            with self.subTest(ref):
                item2 = "2. Your firm failed to investigate discrepancies (21 CFR 211.192). High results " + ref + " "
                out = texts(ITEM1 + item2 + ITEM3)
                self.assertEqual([ITEM1[3:].strip(), item2[3:].strip(), ITEM3[3:].strip()], out[-3:])

    def test_item_after_ordinary_sentence_is_still_an_item(self):
        body = ITEM1 + "2. Your firm answered no. " + ITEM3
        self.assertEqual(3, len(fe._wl_numbered_candidates(body)))


class NextListTitleTest(unittest.TestCase):
    def split(self, tail, restart="1. Your firm failed to establish a quality unit (21 CFR 211.22(a)). "):
        item2 = "2. Your firm failed to control its computer systems (21 CFR 211.68(b)). "
        return texts(ITEM1 + item2 + tail + restart + "2. Your firm failed to keep records (21 CFR 211.180). ")

    def test_title_before_a_restarted_list_is_dropped(self):
        for title in ("Example Holding Corporation ", "Medical Device Quality System Violations "):
            with self.subTest(title):
                self.assertTrue(any(t.endswith("(21 CFR 211.68(b)).") for t in self.split(title)))
                self.assertFalse(any(title.strip() in t for t in self.split(title)))

    def test_sentences_are_never_dropped(self):
        for tail in ("Also, particles were seen inside the machine ", "Provide this in your response: ", "Your response is inadequate. "):
            with self.subTest(tail):
                self.assertTrue(any(tail.strip().rstrip(":") in t for t in self.split(tail)))

    def test_title_is_kept_when_the_numbers_do_not_restart(self):
        self.assertTrue(any("Example Holding Corporation" in t for t in self.split("Example Holding Corporation ", ITEM3)))


class ReextractCauseTest(unittest.TestCase):
    def test_changed_letters_are_selected_by_cause(self):
        raw = "2. Your firm failed to investigate (21 CFR 211.192). Results were in OOS No. 14. The scope was not adequate. "
        with wr.legacy_1210("reference_number"):
            before = texts(ITEM1 + raw + ITEM3)
        self.assertNotEqual(before, texts(ITEM1 + raw + ITEM3))


if __name__ == "__main__":
    unittest.main()
