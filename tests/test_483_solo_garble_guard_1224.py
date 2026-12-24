#!/usr/bin/env python3
"""[12-24] 단독 조각 대체(_fda483_solo_retitle)가 깨진 글자 문장을 새 표제로 삼지 않는다 (실측 181914 관찰 4번)."""
from __future__ import annotations

import unittest

import findings_extractors as fe


class SoloGarbleGuardTest(unittest.TestCase):
    def test_garbled_detail_is_not_promoted(self):
        detail = ("The process o <~material from thcl '~commonly performed during routine manufacturing, "
                  "including! [redacted] sed in <b><j more text follows here.")
        self.assertIsNone(fe._fda483_solo_retitle("A.", detail))

    def test_clean_detail_is_still_promoted(self):
        detail = "Specifically, The process of material transfer was not performed as written. More detail follows."
        got = fe._fda483_solo_retitle("A.", detail)
        self.assertIsNotNone(got)
        self.assertEqual(got[0], "The process of material transfer was not performed as written.")

    def test_redaction_tag_is_not_garble(self):
        detail = "The <Redacted B4> was not qualified for aseptic use in the area. More detail follows."
        got = fe._fda483_solo_retitle("A.", detail)
        self.assertIsNotNone(got)


if __name__ == "__main__":
    unittest.main()
