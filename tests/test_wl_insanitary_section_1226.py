"""번호 항목 앞의 'Insanitary Conditions' 절도 지적으로 낸다 (2026-12-26)."""
import unittest
from unittest import mock

import findings_extractors as fe
import wl_reextract as wr
from tests.test_wl_drug_section_1225 import DRUG, END, GMP, rows

LEAD = "During our inspection, our investigators observed specific violations including, but not limited to, the following. "
CHARGE = ("Your drug products are adulterated under section 501(a)(2)(A) of the FD&C Act because they were prepared, packed, "
          "or held under insanitary conditions. ")
PESTS = CHARGE + "Our investigators observed live insects inside your supply of bottles and caps. We know of a consumer complaint of an insect."
STERILE = ("The FDA investigator noted that drug products intended to be sterile were held under insanitary conditions. "
           "Your facility lacked ISO classified areas for sterile drug product manufacturing under section 501(a)(2)(A).")


def texts(body):
    return [f["finding_text"] for f in rows(body)]


class InsanitarySectionTest(unittest.TestCase):
    def test_section_before_the_first_item_becomes_the_last_finding(self):
        before, after = rows(LEAD + GMP + END), rows(LEAD + "Insanitary Conditions " + PESTS + " " + GMP + END)
        self.assertEqual(len(before) + 1, len(after))
        self.assertEqual(PESTS, after[-1]["finding_text"])
        self.assertEqual(["section 501(a)(2)(A)"], after[-1]["cfr_refs"])
        # 이미 공개된 항목의 번호가 바뀌지 않는다
        self.assertEqual([f["finding_id"] for f in before], [f["finding_id"] for f in after[:-1]])

    def test_section_stays_last_when_drug_sections_follow(self):
        out = texts(LEAD + "Insanitary Conditions " + PESTS + " " + GMP + "Unapproved New Drug Violations " + DRUG + END)
        self.assertEqual(4, len(out))
        self.assertEqual(PESTS, out[-1])

    def test_the_next_section_title_is_left_out(self):
        for head, tail in (("Insanitary Conditions ", " CGMP Violations During our inspection we observed the following. "),
                           ("Adulterated Drug Products A. Insanitary Conditions ", " B. CGMP Noncompliance Your product was also adulterated. "),
                           ("Insanitary Conditions ", " ")):
            with self.subTest(tail):
                out = texts(LEAD + head + PESTS + tail + GMP.replace("CGMP Violations ", "") + END)
                self.assertEqual(PESTS, out[-1])

    def test_category(self):
        for body, code in ((PESTS, "equipment_facility"), (STERILE, "aseptic_sterility_assurance")):
            out = rows(LEAD + "Insanitary Conditions " + body + " " + GMP + END)
            self.assertEqual(code, out[-1]["category_code"])

    def test_only_a_title_before_numbered_items(self):
        plain = len(rows(LEAD + GMP + END))
        for body in (LEAD + "We found Insanitary Conditions Your firm did not fix. " + GMP,       # 문장 속
                     LEAD + "The insanitary conditions of your facility are serious. " + GMP,
                     LEAD + "Insanitary Conditions were discussed under section 501(a)(2)(A) with your firm. " + GMP,   # 제목이 아니다
                     LEAD + GMP + "Insanitary Conditions " + PESTS + " "):                        # 번호 항목 뒤
            with self.subTest(body[100:160]):
                self.assertEqual(plain, len(rows(body + END)))
        self.assertEqual("", fe._wl_insanitary_section(LEAD + "Insanitary Conditions " + PESTS))   # 번호 항목이 없는 서한은 종전대로

    def test_every_rule_takes_part_in_choosing_letters_for_the_preview(self):
        """CAUSES 에 빠진 규칙은 그 규칙으로만 달라지는 서한을 전체 미리보기가 조용히 건너뛴다(2통을 놓쳤다)."""
        self.assertEqual(set(wr._LEGACY), set(wr.CAUSES))
        body = LEAD + "Insanitary Conditions " + PESTS + " " + GMP + END
        with mock.patch.object(wr, "_texts", lambda _signal: texts(body)):
            self.assertIn("insanitary", wr.diff_causes({})[2])

    def test_rule_can_be_switched_off_for_comparison(self):
        body = LEAD + "Insanitary Conditions " + PESTS + " " + GMP + END
        with wr.legacy_1210("insanitary"):
            self.assertEqual(2, len(rows(body)))
        self.assertEqual(3, len(rows(body)))


if __name__ == "__main__":
    unittest.main()
