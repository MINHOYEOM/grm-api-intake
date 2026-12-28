"""쪽이 바뀌는 자리의 양식 글자를 걷고 앞뒤 본문을 잇는 규칙(2026-12-29).

저장된 FDA 483 에서 깨진 라벨·뒤섞인 줄 순서 때문에 주소·업체명·서명자가 지적 글에 남거나 지적이 그 자리에서 끊겼다.
줄 배열만 실제 문서를 본떴고 사람·업체·주소는 모두 예시다. 걷는 것보다 **본문을 지우지 않는 것**을 더 많이 본다.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import assemble_publish_brief as apb  # noqa: E402
import card_scaffold  # noqa: E402
import collect_fda_483 as c  # noqa: E402
import fda483_page_seam as s  # noqa: E402

HINTS = {"establishment_type": "Sterile Drug Manufacturer", "fei_number": "3000000000", "firm_name": "Example Pharma LLC"}

TOP = """DEPARTMENT OF HEALTH AND HUMAN SERVICES
FOOD AND DRUG ADMINISTRATION
DISTRICT ADDRESS AND PHONE NUMBER
100 Example Valley Place, Suite 200
Sample City, FL 30000
FEI NUMBER
3000000000
FIRM NAME
Example Pharma LLC
STREET ADDRESS
22 Placeholder Industrial Road
CITY, STATE, ZIP CODE, COUNTRY
Sampleton, FL 30001
TYPE ESTABLISHMENT INSPECTED
Sterile Drug Manufacturer
"""
# 둘째 쪽 머리말 — 라벨이 깨지고 값이 먼저 나온다(종전 규칙이 닻을 못 찾던 꼴)
TOP_BROKEN = """OEPARTMEHT Of HEALlH ANO HUMAH SERVlCES
TYPE ESTA8LISHMENT lNSPECTEO
100 Example Valley Place, Suite 200
3000000000
Sample City, FL 30000
22 Placeholder Industrial Road
Sampleton, FL 30001
Sterile Drug Manufacturer
"""
FOOT_BROKEN = """EMPEOMEE(S) SlGNATlJRE
Alex B. Sample, Investigator
OATE lSSUEO
01/02/2026
PREVIOUS EOlTlON OBSOLETE
"""
FOOT = """EMPLOYEE(S) SIGNATURE
Alex B. Sample, Investigator
DATE ISSUED
01/02/2026
SEE REVERSE
OF THIS PAGE
FORM FDA 483 (09/08)
PREVIOUS EDITION OBSOLETE
INSPECTIONAL OBSERVATIONS
PAGE 1 OF 3 PAGES
"""
INTRO = "DURING AN INSPECTION OF YOUR FIRM WE OBSERVED:\n"
OBS1 = """OBSERVATION 1
Procedures designed to prevent microbiological contamination of sterile drug products are not established.
Specifically, the operator was observed touching the stopper bowl during the aseptic filling of lot 4411 and the
"""
OBS1_REST = """affected units were not removed from the line before the batch was released to the market.
"""
OBS2 = """OBSERVATION 2
Equipment used in the manufacture of drug products is not cleaned at appropriate intervals.
Specifically, white residue was observed on the filling needle after the documented cleaning.
"""
DOC = TOP + INTRO + OBS1 + FOOT_BROKEN + TOP_BROKEN + OBS1_REST + OBS2 + FOOT + TOP


def clean(text: str) -> s.Seams:
    return s.clean_page_seams(text, start=text.index("OBSERVATION 1"), **HINTS)


class CleanPageSeams(unittest.TestCase):
    def test_block_removed_and_sentence_joined(self) -> None:
        out = clean(DOC).text
        self.assertIn("filling of lot 4411 and the\naffected units were not removed", out)

    def test_header_before_the_list_is_untouched(self) -> None:
        self.assertTrue(clean(DOC).text.startswith(TOP + INTRO))

    def test_every_body_line_survives(self) -> None:
        out = clean(DOC).text.split("\n")
        for line in (OBS1 + OBS1_REST + OBS2).splitlines():
            self.assertIn(line, out)

    def test_heading_at_page_bottom_survives(self) -> None:
        doc = TOP + INTRO + OBS1 + OBS1_REST + "OBSERVATION 2\n" + FOOT + TOP_BROKEN + OBS2.split("\n", 1)[1] + FOOT + TOP
        self.assertIn("OBSERVATION 2\nEquipment used in the manufacture", clean(doc).text)

    def test_body_rows_next_to_a_block_survive(self) -> None:
        rows = ["Phenylephrine 100mg/250mL, BUD 104 days", "b. QN 201300000 - On 8/11, 8/24, and 8/28/2025, the maximum",
                "Specifically,", "reporting (www.fda.gov/medwatch), and the date that the drug was compounded:", "OBSERVATION 7"]
        for row in rows:
            with self.subTest(row=row):
                for doc in (DOC.replace(TOP_BROKEN, TOP_BROKEN + row + "\n"),          # 덩어리 끝
                            DOC.replace(FOOT_BROKEN + TOP_BROKEN, FOOT_BROKEN + row + "\n" + TOP_BROKEN)):   # 두 양식 사이
                    self.assertIn(row, clean(doc).text.split("\n"))

    def test_sentence_repeated_on_every_page_is_not_a_header_value(self) -> None:
        line = "This is a repeat observation from the previous inspection."
        doc = DOC.replace(OBS1_REST, OBS1_REST + line + "\n").replace(OBS2, OBS2 + line + "\n")
        self.assertEqual(clean(doc).text.count(line), 2)

    def test_product_row_repeated_beside_the_labels_is_not_learned(self) -> None:
        lines = (FOOT_BROKEN + "Cefazolin 100 mg\n" + TOP_BROKEN + "\n" * 20 + FOOT_BROKEN + "Cefazolin 100 mg\n" + TOP_BROKEN).split("\n")
        known = s.learn_header_values(lines, [s.form_kind(x) for x in lines])
        self.assertTrue(known.match("22 Placeholder Industrial Road"))
        self.assertFalse(known.match("Cefazolin 100 mg"))

    def test_a_single_look_alike_line_is_not_a_page_break(self) -> None:
        doc = TOP + INTRO + OBS1 + "01/02/2026\n" + OBS1_REST
        self.assertEqual(clean(doc).dropped, [])

    def test_block_before_the_back_page_notice_is_kept(self) -> None:
        notice = ("The observations of objectionable conditions and practices listed on the front of this form are "
                  "reported pursuant to Section 704(b).\n")
        doc = TOP + INTRO + OBS1 + OBS1_REST + FOOT + notice
        self.assertEqual(clean(doc).text, doc)

    def test_no_form_lines_returns_input(self) -> None:
        doc = "OBSERVATION 1\nWritten procedures are not followed.\nSpecifically, the log was blank.\n"
        self.assertEqual(clean(doc).text, doc)


class MergeRows(unittest.TestCase):
    OLD = {"number": "1", "deficiency": "Procedures are not followed.",
           "detail": "The operator did not record the cleaning step in the log for batch 12."}

    def merge(self, old: list, new: list, dropped: tuple = (), values: tuple = ()) -> list:
        return s.merge_rows(old, new, s.Seams("", list(dropped), set(values)), c.lost_483_text, c._is_lost_prose)

    def row(self, detail: str, number: str = "1", deficiency: str = "") -> dict:
        return {"number": number, "deficiency": deficiency or self.OLD["deficiency"], "detail": detail}

    def test_lost_body_text_keeps_the_old_row(self) -> None:
        self.assertEqual(self.merge([self.OLD], [self.row("The operator did not record the cleaning step.")]), [self.OLD])

    def test_added_body_text_is_taken(self) -> None:
        new = self.row(self.OLD["detail"] + " The supervisor signed the blank log without any review of the entries.")
        self.assertEqual(self.merge([self.OLD], [new]), [new])

    def test_removed_header_text_is_taken(self) -> None:
        old = self.row(self.OLD["detail"].replace("cleaning step", "cleaning 22 Placeholder Industrial Road Sampleton step"))
        self.assertEqual(self.merge([old], [self.OLD], ["22 Placeholder Industrial Road", "Sampleton"]), [self.OLD])

    def test_new_junk_tail_is_trimmed_or_refused(self) -> None:
        new = self.row(self.OLD["detail"] + " Dgtally sgned ~v. 07:36:11")
        self.assertEqual(self.merge([self.OLD], [new]), [self.OLD])

    def test_new_header_value_keeps_the_old_row(self) -> None:
        more = " The supervisor signed the blank log without any review 22 Placeholder Industrial Road of the entries."
        self.assertEqual(self.merge([self.OLD], [self.row(self.OLD["detail"] + more)],
                                    values=(s.line_key("22 Placeholder Industrial Road"),)), [self.OLD])

    def test_finished_sentence_never_becomes_a_broken_one(self) -> None:
        new = self.row(self.OLD["detail"] + " The supervisor signed the blank log without any review of the")
        self.assertEqual(self.merge([self.OLD], [new]), [self.OLD])

    def test_junk_before_the_title_keeps_the_old_row(self) -> None:
        new = self.row(self.OLD["detail"] + " The supervisor signed the blank log without any review of the entries.",
                       deficiency="pein gens " + self.OLD["deficiency"])
        self.assertEqual(self.merge([self.OLD], [new]), [self.OLD])

    def test_missing_number_keeps_the_whole_old_result(self) -> None:
        old = [self.OLD, self.row("The gauge was not calibrated.", "2")]
        self.assertEqual(self.merge(old, [self.OLD]), old)


class Wiring(unittest.TestCase):
    def test_joined_result_has_no_header_and_keeps_the_sentence(self) -> None:
        seen: list[str] = []
        rows = c.extract_483_observations_joined(DOC, HINTS, seen=seen)
        self.assertEqual([r["number"] for r in rows], ["1", "2"])
        self.assertEqual(c.fda483_observation_count(rows, seen), 2)
        self.assertIn("lot 4411 and the affected units were not removed", rows[0]["detail"])
        for junk in ("Placeholder", "Sampleton", "Investigator", "HEAL", "SERVlCES"):
            self.assertNotIn(junk, str(rows))

    def test_document_without_observations_stays_empty(self) -> None:
        self.assertEqual(c.extract_483_observations_joined(TOP + FOOT, HINTS), [])
        self.assertEqual(c.extract_483_observations_joined(""), [])

    def test_only_the_daily_collector_calls_it_directly(self) -> None:
        """이미 공개된 글을 다시 뽑는 도구는 종전 함수이거나, 문서에 실린 표지로 고른다."""
        root = Path(c.__file__).resolve().parent
        used = {p.name for p in root.glob("*.py") if "extract_483_observations_joined(" in p.read_text(encoding="utf-8")}
        self.assertEqual(used, {"collect_fda_483.py"})
        self.assertEqual(c.extract_483_observations_for(False, DOC, HINTS), c._extract_483_observations_from_text(DOC, HINTS))
        self.assertEqual(c.extract_483_observations_for(True, DOC, HINTS), c.extract_483_observations_joined(DOC, HINTS))

    def _assembled(self, raw: dict) -> dict:
        dd = card_scaffold._detail_fda_483_observations({}, raw)
        out = {"cards": [{"id": "fda483-1", "deterministic_detail": dd}]}
        apb._refresh_483_observations(out, {"fda483-1": {"source_text": DOC}}, apb.AssembleReport())
        return out["cards"][0]["deterministic_detail"]

    def test_marked_document_survives_reassembly_and_mark_is_not_published(self) -> None:
        new, old = c.extract_483_observations_joined(DOC, HINTS), c._extract_483_observations_from_text(DOC, HINTS)
        self.assertNotEqual(new, old)
        dd = self._assembled({"fda_483_observations": new, "fda_483_page_seam": True})
        self.assertEqual(dd["observations"], c.extract_483_observations_joined(DOC))
        self.assertNotIn("page_seam", dd)

    def test_unmarked_document_is_reassembled_as_before(self) -> None:
        old = c._extract_483_observations_from_text(DOC, HINTS)
        dd = self._assembled({"fda_483_observations": old})
        self.assertEqual(dd["observations"], c._extract_483_observations_from_text(DOC))

    def test_mark_is_removed_without_source_text(self) -> None:
        out = {"cards": [{"id": "fda483-1", "deterministic_detail": {
            "type": "fda_483_observations", "observations": [], "page_seam": True}}]}
        apb._refresh_483_observations(out, {}, apb.AssembleReport())
        self.assertNotIn("page_seam", out["cards"][0]["deterministic_detail"])


if __name__ == "__main__":
    unittest.main()
