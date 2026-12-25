"""빠진 번호의 깨진 표제를 끼우는 규칙(`_with_missing_number_anchors`, #2241).

글 조각은 저장된 FDA 483 전문에서 옮긴 것이다(실사관 이름만 `Investigator` 로 바꿨다).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collect_fda_483 as c  # noqa: E402

HINTS = {"establishment_type": "Drug Manufacturer", "fei_number": "", "firm_name": "Example"}

OBS = {
    1: "OBSERVATION 1\nLaboratory records do not include complete data derived from all tests.\n"
       "Specifically, your firm did not retain the raw chromatographic data for the assay.\n",
    6: "OBSERVATION 6\nDrug product samples are not representative of the entire batch and properly identified.\n"
       "Your control procedure for sampling of finished products is inadequate.\n",
    # fda483-136642
    7: "OBSERV.\\fl.ON 7\n:\\septic pwcessing area;; are deficicnl regarding the system for monito1ing "
       "environmental Clmditions.\nThe Qualification Report was approved on 26 October 2019.\n",
    8: "OBSERV,\\TIO~ 8\nAn Alert Report was not submitted within three working days of receipt of information "
       "concerning significant chemical, physical or other change.\nYour Quality unit failed to submit reports.\n",
    9: "OBSERVATlON 9\nTesting and release of drug products for distribution do not include appropriate laboratory "
       "determination of\nsatisfactory conformance to the final specification prior to release.\n"
       "Specifically, your Quality Control department failed to review the analytical testing.\n",
    10: "OBSERVATION 10\nEquipment and utensils are not cleaned at appropriate intervals.\n"
        "Specifically, the mixer was not cleaned between batches.\n",
}


def rows(body: str) -> list[dict[str, str]]:
    return c._extract_483_observations_from_text(body, dict(HINTS))


def numbers(body: str) -> list[str]:
    return [r["number"] for r in rows(body)]


def body(*parts: str) -> str:
    return "DURING AN INSPECTION OF YOUR FIRM WE OBSERVED:\n" + "".join(parts)


class BrokenHeadingWordTest(unittest.TestCase):
    def test_broken_headings_become_their_own_observation(self):
        got = rows(body(*(OBS[n] for n in (6, 7, 8, 9, 10))))
        self.assertEqual([r["number"] for r in got], ["6", "7", "8", "9", "10"])
        self.assertIn("Alert Report was not submitted", got[2]["deficiency"])
        self.assertIn("Testing and release", got[3]["deficiency"])
        # 앞 관찰 상세에는 다음 관찰이 남지 않는다
        self.assertNotIn("Alert Report", got[1]["detail"])
        self.assertNotIn("Testing and release", got[2]["detail"])

    def test_without_the_rule_the_text_was_swallowed(self):
        with mock.patch.object(c, "_with_missing_number_anchors", lambda s, a, *_x, **_k: a):
            got = rows(body(OBS[8].replace("OBSERV,\\TIO~", "OBSERVATION"), OBS[9], OBS[10]))
        self.assertEqual([r["number"] for r in got], ["8", "10"])
        self.assertIn("Testing and release", got[0]["detail"])

    def test_broken_heading_before_the_first_and_after_the_last_anchor(self):
        first = OBS[9].replace("OBSERVATlON 9", "OBSERVATlON 1")
        self.assertEqual(numbers(body(first, OBS[6].replace(" 6", " 2", 1))), ["1", "2"])
        self.assertEqual(numbers(body(OBS[1], OBS[9].replace("ON 9", "ON 2", 1))), ["1", "2"])

    def test_far_trailing_number_is_not_filled(self):
        self.assertEqual(numbers(body(OBS[1], OBS[9])), ["1"])

    def test_clean_document_is_untouched(self):
        text = body(OBS[1], OBS[6], OBS[10])
        anchors = list(c._OBS_RE.finditer(text))
        self.assertIs(c._with_missing_number_anchors(text, anchors, HINTS, c._is_publishable_deficiency), anchors)

    def test_prose_words_and_cross_references_do_not_split(self):
        for line in ("Operational 4", "This was discussed in\nOBSERVATlON 7", "as noted in OBSERVATlON 7 above"):
            with self.subTest(line=line):
                text = body(OBS[6], line + "\nThe batch record was not reviewed by the quality unit before release.\n",
                            OBS[10])
                self.assertEqual(numbers(text), ["6", "10"])

    def test_only_a_broken_observation_word_is_a_heading(self):
        def read(line):
            m = c._HEADING_LINE_RE.search(line)
            return c._heading_line_number(m) if m else None
        for line, number in (("OBSERV,\\TIO~ 8", 8), ("OBSERVATlON l2", 12), ("OB·SERVATION 6", 6),
                             ("Operational 4", None), ("Submissions 7", None), ("OBSERVATION 7", None)):
            with self.subTest(line=line):
                self.assertEqual(read(line), number)


class SplitAndGlyphHeadingTest(unittest.TestCase):
    """[2026-12-25] 앞 관찰에 붙어 사라졌던 두 꼴 — 196551 `O⏎TION 4`, 196702 `OBSERAVTION 5`(1번이 `OBSERVATION |`)."""

    H3 = ("OBSERVATION 3\nWritten records are not made of investigations into unexplained discrepancies.\n"
          "Specifically,\nno investigation was performed to determine the impact.\nFurthermore\nis\n"
          "a raw component used in the manufacture of\n")
    FAR = ("ield Alert Report was not submitted within three working days of receipt of information\ncon\n"
           "g a failure of one or more distributed batches of a drug to meet the specifications.\nSpecifically,\n"
           "Your Quality Director determined that\na FAR was not required.\n")
    H5 = ("OBSERVATION 5\nDeviations from written test procedures are not justified.\n"
          "Specifically,\nyour microbiologist failed to follow the written test procedure.\n")

    def test_heading_split_over_two_lines(self):
        got = rows(body(self.H3, "O\nTION 4\n", self.FAR, self.H5))
        self.assertEqual([r["number"] for r in got], ["3", "4", "5"])
        self.assertTrue(got[0]["detail"].endswith("used in the manufacture of"))
        self.assertIn("Alert Report was not submitted", got[1]["deficiency"])
        self.assertIn("a FAR was not required.", got[1]["detail"])

    def test_misspelled_heading_after_a_glyph_first_heading(self):
        first = OBS[1].replace("OBSERVATION 1", "OBSERVATION\n|")
        second = OBS[6].replace("OBSERVATION 6", "OBSERVATION 2")
        third = ("OBSERAVTION 3\nWritten production and process control procedures are not followed in the execution of "
                 "production and process\ncontrol functions. Specifically, on April 7, 2026, an operator proceeded.\n")
        got = rows(body(first, second, third))
        self.assertEqual([r["number"] for r in got], ["1", "2", "3"])
        self.assertNotIn("Written production", got[1]["detail"])

    def test_other_split_lines_are_not_headings(self):
        for lines in ("O\nSECTION 4\n",                       # OBSERVATION 의 꼬리가 아닌 낱말
                      "O\nTION 6\n",                          # 빠진 번호가 아니다
                      "please refer to\nO\nTION 4\n",        # 줄을 넘긴 상호참조
                      "O\nTION 4 is repeated from the last inspection\n",
                      "TION 4\n"):
            with self.subTest(lines=lines):
                self.assertEqual(numbers(body(self.H3, lines, self.FAR, self.H5)), ["3", "5"])

    def test_split_heading_after_the_last_observation_is_not_guessed(self):
        self.assertEqual(numbers(body(self.H3, "O\nTION 4\n", self.FAR)), ["3"])

    def test_mentions_in_the_text_do_not_split(self):
        for line in ("Observation 4A is specific to the filling line.\n",
                     "This repeats OBSERAVTION 4 of the last form.\n",
                     "(see OBSERVATION 4).\n"):
            with self.subTest(line=line):
                self.assertEqual(numbers(body(self.H3, line, self.FAR, self.H5)), ["3", "5"])


class NotAnObservationTest(unittest.TestCase):
    def test_annotation_list_is_not_an_observation(self):          # fda483-77380
        notes = ("Observation Annotations\nObsenration 1:\nPromised to correct.\nObsenration 2:\n"
                 "Promised to correct within 30 days.\nObsenration 3:\nPromised to correct.\n")
        self.assertEqual(numbers(body(OBS[1], notes)), ["1"])

    def test_observation_withdrawn_by_fda_is_not_filled(self):     # fda483-128709
        withdrawn = ("OBSERV1'\\TION 7\nAn observation concerning the QCU lacking responsibility to approve drug "
                     "products review of documents revealed observation was entered in error after issuance of FDA 483) "
                     "was removed.\n")
        self.assertEqual(numbers(body(OBS[6], withdrawn, OBS[10])), ["6", "10"])

    def test_unreadable_title_is_not_filled(self):                 # 173114 유형 — 판독 불능 표제
        noise = "OBSERVATlON 7\nTh~ r;:sp0ns1b1l tt1~s ;1nd pr0c;:dur:~s 4ppl1c;~bl~ t0 th~ qu4l1ty c0ntr0l un1t.\n"
        self.assertEqual(numbers(body(OBS[6], noise, OBS[10])), ["6", "10"])
        self.assertFalse(c._filled_title_ok("Th~ r;:sp0ns1b1l tt1~s ;1nd pr0c;:dur:~s"))


class TextIsKeptTest(unittest.TestCase):
    def test_split_that_would_lose_text_is_refused(self):
        text = body(OBS[8].replace("OBSERV,\\TIO~", "OBSERVATION"), OBS[9], OBS[10])
        real = c._observations_from_anchors

        def cut_detail(part, finder, *args, **kwargs):             # 끼운 관찰의 상세가 쪽 경계에서 끊긴 경우(76169)
            out = real(part, finder, *args, **kwargs)
            return [dict(r, detail="") if r["number"] == "9" else r for r in out]

        long_text = text.replace("failed to review the analytical testing.",
                                 "failed to review the analytical testing. " + "The batch was released anyway. " * 12)
        anchors = list(c._OBS_RE.finditer(long_text))
        call = lambda: c._with_missing_number_anchors(  # noqa: E731
            long_text, anchors, HINTS, c._is_publishable_deficiency, fragment_heads=True)
        self.assertEqual([a.group(1) for a in call()], ["8", "9", "10"])
        with mock.patch.object(c, "_observations_from_anchors", cut_detail):
            self.assertEqual([a.group(1) for a in call()], ["8", "10"])


class NumberedListTest(unittest.TestCase):
    """번호 목록 양식(fda483-70798) — `54.There`·`51, There`."""

    ITEMS = {
        50: "50. There are a number of observations concerning the Validation and Qualification documents.\n",
        51: "51, There is no established written procedure to describe the acceptable equipment load\n"
            "configurations for the isolators.\n",
        52: "52. The 1999 and 2000 HEPA filter integrity tests for the Isolators document no leaks detected.\n",
        53: "53. There is no diagrams or system description for the Pressure Test Equipment used to leak test.\n",
        54: "54.There are a few concerns with the Automated Workstation that is used for sample preparation.\n",
        55: "55. SOP #009138 for GMP Computer Systems does not establish validation requirements.\n",
    }

    def _fill(self, text: str) -> list[str]:
        anchors = list(c._NUMBERED_OBS_RE.finditer(text))
        return [a.group(1) for a in c._with_missing_number_anchors(
            text, anchors, HINTS, c._is_publishable_deficiency, numbered=True)]

    def test_missing_items_are_filled(self):
        self.assertEqual(self._fill("".join(self.ITEMS.values())), ["50", "51", "52", "53", "54", "55"])

    def test_misread_spike_does_not_stop_the_fill(self):           # 혼자 튀는 번호(실측 70798: 21 → 91)
        text = "".join(self.ITEMS.values()).replace("52. The", "92. The")
        self.assertEqual(self._fill(text), ["50", "51", "92", "53", "54", "55"])

    def test_only_the_next_number_is_accepted(self):
        text = self.ITEMS[50] + self.ITEMS[54] + self.ITEMS[55]
        self.assertEqual(self._fill(text), ["50", "55"])


if __name__ == "__main__":
    unittest.main()
