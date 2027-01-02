"""원문에서 이어 붙인 영문 상세에 다음 관찰사항의 번호 머리말이 섞였는지 잡는 시험."""
import unittest

import findings_detail_qa as qa

BASE = "Cleaning procedures do not exist for the major equipment (e.g., mixers)."


class AppendedHeadsTest(unittest.TestCase):
    def heads(self, tail):
        return qa.appended_observation_heads(BASE, BASE + tail)

    def test_bare_number_capital(self):
        self.assertEqual(self.heads(" 45. The procedure entitled Operation was not followed."), [45])

    def test_bare_number_lowercase(self):
        self.assertEqual(self.heads(" 4. adequate contamination control is not used."), [4])

    def test_after_redaction_mark(self):
        self.assertEqual(self.heads(" [redacted] 13. Per the SOP, no expiry date is assigned."), [13])

    def test_observation_word(self):
        self.assertEqual(self.heads(" OBSERVATION8 (Design Control) was not established."), [8])

    def test_reference_is_not_a_heading(self):
        self.assertEqual(self.heads(" Please refer to Observation 4 for details. See Observation 8-C."), [])

    def test_already_in_base_is_ignored(self):
        base = BASE + " 2. Written procedures were not followed."
        self.assertEqual(qa.appended_observation_heads(base, base + " This was noted twice."), [])

    def test_plain_numbers_are_ignored(self):
        self.assertEqual(self.heads(" The lot was released on January 18, 2023. Room 12 was used."), [])


if __name__ == "__main__":
    unittest.main()
