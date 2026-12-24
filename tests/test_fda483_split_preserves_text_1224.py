"""관찰을 다시 나누거나 상세를 다시 이을 때 관찰 글이 사라지지 않는다(2026-12-24, 독립 검증 지적).

약속: 옛 관찰의 글자는 표제 줄·쪽 머리말·서명란·양식 고지 말고는 새 관찰 어딘가에 반드시 있다.
글 조각은 저장된 FDA 483 전문의 줄 배열을 옮긴 것이다(사람·업체·주소는 예시로 바꿨다).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collect_fda_483 as c  # noqa: E402

HINTS = {"establishment_type": "Producer of non-sterile drugs", "fei_number": "", "firm_name": "Example"}
START = "DURING AN INSPECTION OF YOUR FIRM (I) (WE) OBSERVED:\n"
FOOTER = ("EMPLOYEE(S) SIGNATURE\nDATE ISSUED\nSEE REVERSE\nRobin M Sample, Investigator\nOF THIS PAGE\n"
          "FORM FDA 483 (09/08)\nPREVIOUS EDITION OBSOLETE\nINSPECTIONAL OBSERVATIONS\nPAGE 1 OF 2 PAGES\n")
HEADER = ("\nDEPARTMENT OF HEALTH AND HUMAN SERVICES\nFOOD AND DRUG ADMINISTRATION\n"
          "DISTRICT OFFICE ADDRESS AND PHONE NUMBER\n100 Example Drive, Suite 101\nExample City, MD 20000\n"
          "NAME AND TITLE OF INDIVIDUAL TO WHOM REPORT IS ISSUED\nTO: Alex Sample, Owner\n"
          "TYPE OF ESTABLISHMENT INSPECTED\nProducer of non-sterile drugs\n")
NOTICE = ("Ths document lists observations made by the FDA representative(s) during the inspection of your facility. "
          "They are inspectional observations, and do not represent a final Agency determination regarding your "
          "compliance. If you have an objection regarding an observation, you may discuss the objection or action with "
          "the FDA representative(s) during the inspection or submit this information to FDA at the address above. "
          "If you have any questions, please contact FDA at the phone number and address above.")


def rows(body: str) -> list[dict[str, str]]:
    return c._extract_483_observations_from_text(START + body, dict(HINTS))


def detail(body: str, number: str) -> str:
    return next(r["detail"] for r in rows(body) if r["number"] == number)


class LostTextTest(unittest.TestCase):
    OLD = [{"number": "1", "deficiency": "Utensils are not clean.",
            "detail": "Specifically, spatulas were reused. OBSERVATION 2 Equipment is not cleaned. The mixer was wiped "
                      "with a discolored rag from the sink."}]

    def test_split_keeps_every_word(self):
        new = [{"number": "1", "deficiency": "Utensils are not clean.", "detail": "Specifically, spatulas were reused."},
               {"number": "2", "deficiency": "Equipment is not cleaned.",
                "detail": "The mixer was wiped with a discolored rag from the sink."}]
        self.assertEqual(c.lost_483_text(self.OLD, new), ["OBSERVATION 2"])
        self.assertFalse(any(c._is_lost_prose(x) for x in c.lost_483_text(self.OLD, new)))

    def test_missing_piece_is_reported(self):
        new = [{"number": "1", "deficiency": "Utensils are not clean.", "detail": "Specifically, spatulas were reused."},
               {"number": "2", "deficiency": "Equipment is not cleaned.", "detail": ""}]
        lost = c.lost_483_text(self.OLD, new)
        self.assertTrue(any("wiped with a discolored rag" in x for x in lost), lost)
        self.assertTrue(any(c._is_lost_prose(x) for x in lost))

    def test_same_words_elsewhere_do_not_hide_a_missing_sentence(self):
        old = [{"deficiency": "", "detail": "The rag from the sink was used to wipe the mixer."}]
        new = [{"deficiency": "", "detail": "The mixer was used. A sink was to wipe. The rag from the store."}]
        self.assertTrue(any(c._is_lost_prose(x) for x in c.lost_483_text(old, new)))

    def test_header_words_are_not_observation_text(self):
        self.assertFalse(c._is_lost_prose("NAME AND TITLE OF INDIVIDUAL TO WHOM REPORT IS ISSUED Alex Sample"))
        self.assertFalse(c._is_lost_prose("SEE REVERSE of this page Robin M Sample Investigator and some other words"))


class SplitTest(unittest.TestCase):
    """fda483-106375 — 관찰 2 가 관찰 1 상세에 붙어 있고, 관찰 2 는 다음 쪽으로 넘어간다."""
    PAGE1 = ("OBSERVATION 1\nUtensils used for drug preparation are potentially absorptive or additive.\nSpecifically,\n"
             "we observed discolored spatulas in the drawer for use for mixing drug products.\n")
    TITLE2 = "OBSERV ATON 2\nEquipment and utensils are not cleaned appropriately to prevent contamination.\n"
    BODY2 = "Specifically, on May 10, 2017 we observed a technician clean the mixer. The blades are direct\n"
    PAGE2 = ("product contact surfaces. The blades were cleaned using a discolored rag that had been near the sink.\n"
             "On May 16, 2017 we observed four rags resting on the sink and counter top next to the sink.\n")

    def test_no_text_disappears_when_the_second_observation_crosses_a_page(self):
        body = self.PAGE1 + self.TITLE2 + self.BODY2 + FOOTER + HEADER + self.PAGE2
        with mock.patch.object(c, "_missing_number_anchors", return_value=[]):
            before = rows(body)
        after = rows(body)
        self.assertEqual([r["number"] for r in before], ["1"])
        self.assertEqual([r["number"] for r in after], ["1", "2"])
        self.assertIn("four rags resting on the sink", after[1]["detail"])
        self.assertFalse([x for x in c.lost_483_text(before, after) if c._is_lost_prose(x)])

    def test_split_is_dropped_when_text_would_disappear(self):
        body = self.PAGE1 + self.TITLE2 + self.BODY2 + self.PAGE2
        self.assertEqual([r["number"] for r in rows(body)], ["1", "2"])
        with mock.patch.object(c, "lost_483_text", return_value=["four rags resting on the sink and counter top"]):
            self.assertEqual([r["number"] for r in rows(body)], ["1"])


class FirmResponseLetterTest(unittest.TestCase):
    """fda483-80072 — 회사가 관찰을 옮겨 적고 답을 붙인 편지."""

    @staticmethod
    def letter(label: str, count: int) -> str:
        out = ["OBSERVATION 1\nThe written stability testing program is not followed.\nSpecifically, samples were late.\n"
               f"{label} We will revise the program.\n"]
        out += [f"OBSERV ATON {n}\nEquipment and utensils are not cleaned appropriately to prevent contamination.\n"
                f"Specifically, the mixer in room {n} was not cleaned between two batches.\n{label} We will retrain.\n"
                for n in range(2, count + 1)]
        return "".join(out)

    def test_letter_forms(self):
        for label in ("Example Group Response:", "Response:", "RESPONSE:", "Observation 1 response:"):
            self.assertTrue(c.is_firm_response_letter(self.letter(label, 3)), label)

    def test_fda_form_is_not_a_letter(self):
        self.assertFalse(c.is_firm_response_letter(""))
        self.assertFalse(c.is_firm_response_letter(self.letter("Example Group Response:", 2)))
        prose = "The firm's response to the complaint was late.\nThe response rate was low: 3 of 10.\n" * 4
        self.assertFalse(c.is_firm_response_letter(prose))

    def test_letter_is_not_split(self):
        self.assertEqual([r["number"] for r in rows(self.letter("Example Group Response:", 3))], ["1"])
        self.assertEqual([r["number"] for r in rows(self.letter("In summary,", 3))], ["1", "2", "3"])


class FormWordInProseTest(unittest.TestCase):
    TITLE = "OBSERVATION 1\nFailure to manufacture foods under conditions necessary to minimize growth.\n"

    def test_state_health_department_does_not_cut(self):
        got = detail(self.TITLE + "Specifically, ice cream tested positive by the Kansas Department of Health and\n"
                     "Environment. Your firm distributed 3oz cups of this lot.\n" + FOOTER, "1")   # 91871
        self.assertTrue(got.endswith("Your firm distributed 3oz cups of this lot."), got)

    def test_previous_form_name_does_not_cut(self):
        got = detail(self.TITLE + "Specifically, no testing was done. This is a repeat of Observation #1 on the previous "
                     "FDA-483, Inspectional\nObservations, dated 12/07/2015.\n" + FOOTER, "1")     # 107324
        self.assertTrue(got.endswith("dated 12/07/2015."), got)

    def test_form_lines_still_cut(self):
        for line in ("DEPARTMENT OF HEALTH AND HUMAN SERVICES", "Department of Health and Human Services",
                     "INSPECTIONAL OBSERVATIONS", "Inspectional Observations"):
            got = detail(self.TITLE + "Specifically, ice cream was left open on the line.\n" + line + "\nAlex Sample\n", "1")
            self.assertEqual(got, "Specifically, ice cream was left open on the line.", line)

    def test_header_after_an_unfinished_line_still_cuts(self):
        got = detail(self.TITLE + "Specifically, the operator did not follow the instructions from the\n"
                     "Department of Health and Human Services\nFood and Drug Administration\nAlex Sample\n", "1")
        self.assertEqual(got, "Specifically, the operator did not follow the instructions from the")


class NoticeAndTitleTest(unittest.TestCase):
    def test_notice_inside_the_text_is_removed_and_the_rest_kept(self):          # 139665 obs8
        got = detail("OBSERVATION 1\nThe facility design of your cleanroom is not suitable.\nSpecifically,\n"
                     f"the pharmacy was observed to have two wooden doors: {NOTICE} According to your recent report, the "
                     "area is a segregated area.\nThe door separates the anteroom from the buffer room.\n" + FOOTER, "1")
        self.assertIn("two wooden doors: According to your recent report", got)
        self.assertTrue(got.endswith("from the buffer room."), got)

    def test_text_after_a_notice_in_the_page_header_is_kept(self):               # 82039 obs44
        got = detail("OBSERVATION 1\nA worksheet was not initiated for the original result.\nAccording to the procedure, "
                     "samples are to be run within hours of preparation.\n"
                     "EMPLOYEE(S) NAME AND TITLE (Print or Type)\nDATE\nDISTRICT OFFICE ADDRESS\n100 Example Drive\n"
                     "Example City, Ohio 40000\nNAME AND TITLE OF INDIVIDUAL TO WHOM REPORT IS ISSUED\nTO:\n"
                     f"Alex Sample, President & CEO\nDURING AN INSPECTION OF YOUR FIRM (I)\n{NOTICE} During an "
                     "Insnection,ofyour faciljty we ob.s~ed.\noperators, manufacturing supervisor and auditors were aware "
                     "of the\nuse of these gloves. However, they did not intervene in the practice of using the gloves.\n",
                     "1")
        self.assertIn("they did not intervene in the practice of using the gloves", got)

    def test_medical_device_line_in_the_header_does_not_stop_the_join(self):     # 136642
        footer = ("SEE\nREVERSE\nOF THIS\nPAGE\nFORM FDA 483 {9108)\nPREVIOUS EDITION OBSOLETE\n"
                  "EMPLOYEE.(Sj NAME r\\lO TlTLE {Print or f.'lPe)\nROBIN M. SAMPLE. !'i'VESTJG.\\ TOR\n"
                  "INSPECT!ONAL OBSERVATIONS\n02 . 25 ''.?0~0\nPage9of25\n\n")
        header = ("DEPARTMENT OF HEAL TH AND HUMAN SERVICES\nUse this ;hecK bo'< to gei-,erate\n"
                  "\"'000 AND DRUG ACMI NfS rRA rON\nthe recuired ·~83 statement c:)f'l oaga\n"
                  "1 for medical device Jbserotatiors.\nDISTRICT OFFICE ADDRESS ·\\ND DHONE NLMBER\n"
                  "100 Example Drive, Ro,Jffl 2032\nNAME \">NO i!Ti.E OF iNO!ViDLlAL TO 'f>f.,CM !'<EPORT iS ISSUED\n"
                  "TO: Alex Sample. C'hidOp.:rating Offic<:r\nFIR!v1 NAi\\!E\nExample L11nited\n"
                  "CiTY STATE AND ZiP CODE\nJATE!S) :JF INSPECTION\nS\"REET t,ODRESS\n"
                  "I TYPE Of ::STABLlSHMENi INSPECTED\n")
        got = detail("OBSERVATION 1\nRecords are not complete.\nSpecifically, there is no documented evidence.\n"
                     + footer + header + "Out-of-Specification Report 0051 was initiated on 26 March and it was not closed.\n"
                     "The laboratory did not review the raw data for the batch.\n"
                     "OBSERVATION 2\nEquipment is not cleaned at appropriate intervals.\nSpecifically, the mixer was dirty.\n",
                     "1")
        self.assertIn("The laboratory did not review the raw data for the batch.", got)

    def test_old_detail_stays_when_a_sentence_would_disappear(self):
        body = ("OBSERVATION 1\nRecords are not complete.\nSpecifically, there is no evidence or\n" + FOOTER + HEADER
                + "justification for the vials.\n")
        old = "Specifically, vials. there is no evidence or"
        args = (body[14:], "Records are not complete.", old, HINTS)
        with mock.patch.object(c, "lost_483_text", return_value=["the vials were rejected without any record"]):
            self.assertEqual(c._full_observation_detail(*args), old)

    def test_unfinished_notice_is_left_alone(self):
        self.assertIsNone(c._INLINE_NOTICE_RE.search(NOTICE[:300]))

    def test_title_cut_at_the_page_end_continues_in_the_detail(self):            # 196274 obs4
        body = ("OBSERVATION 1\nThe firm explained that the filter is replaced according to the manufacturer and none of the\n"
                + FOOTER + HEADER + "replacement frequencies are specified in the maintenance schedule and it is unclear.\n")
        row = rows(body)[0]
        self.assertTrue(row["deficiency"].endswith("none of the"))              # 지적 문장은 바꾸지 않는다
        self.assertEqual(row["detail"],
                         "replacement frequencies are specified in the maintenance schedule and it is unclear.")


if __name__ == "__main__":
    unittest.main()
