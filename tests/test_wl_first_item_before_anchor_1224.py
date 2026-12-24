"""경고서한 판정 구간이 첫 위반 항목 앞에서 시작한다 — 시험 문장의 업체·사람은 지어낸 것이다."""
import json
import unittest

import collect_intake as ci
import findings_extractors as fe
import findings_store
import raw_body_followup as rbf
import wl_reextract as wr
from wl_body_text import MAIN_START_KEY

INTRO = ("The FDA inspected your drug manufacturing facility, Example Pharma, at 1 Example Road, from May 1 to 14, 2026. "
         "This warning letter summarizes significant violations of CGMP regulations for finished pharmaceuticals. ")
ITEM1 = ("1. Your firm failed to test samples of each component for identity (21 CFR 211.84(d)(1)). You failed to test "
         "incoming ingredients before manufacturing. ")
ITEM2 = ("2. Your firm failed to have appropriate laboratory determination for each batch (21 CFR 211.165(a)). You "
         "released product without assay testing. During the inspection, you stated that no assay was performed. ")
ITEM3 = "3. Your firm failed to establish written procedures for process control (21 CFR 211.100(a)). No study was made. "


def body(letter: str, greet: str = "Dear Ms. Doe: "):
    return ci._extract_wl_body_full(f"<p>WARNING LETTER {greet}{letter}</p><footer>Content current as of: 12/15/2026</footer>")


def signal(full) -> dict:
    raw = {"firm": "Example Pharma", "posted_date": "12/15/2026", "letter_date": "12/11/2026", "url": "https://www.fda.gov/x",
           "issuing_office": "Center for Drug Evaluation and Research (CDER)", "subject": "CGMP/Finished Pharmaceuticals/Adulterated"}
    item = rbf.rebuild_wl_item(raw, excerpt=(full.main[:1500], "ok"), full=(full, "ok"), record_tier=False)
    return findings_store.raw_signal_from_intake_item(item) | {"raw_json": json.dumps(item.raw_payload)}


def findings(full) -> list[str]:
    return [f["finding_text"] for f in fe.findings_from_raw_signal(signal(full))]


class FirstItemTest(unittest.TestCase):
    def test_items_before_the_inspection_sentence_are_findings(self):
        full = body(INTRO + ITEM1 + ITEM2 + ITEM3)
        self.assertTrue(full.startswith(INTRO))
        self.assertTrue(full.main.startswith("1. Your firm failed to test samples"))
        got = findings(full)
        self.assertEqual(len(got), 3)
        self.assertTrue(got[0].startswith("Your firm failed to test samples"))

    def test_item_right_after_a_section_heading(self):
        full = body(INTRO + "Your kits are drugs. CGMP Violations " + ITEM1 + ITEM2)
        self.assertTrue(full.main.startswith("1. Your firm failed"))

    def test_a_separate_violation_before_the_list_is_kept(self):
        drug = "Your product Sample Balm is an unapproved new drug in violation of section 505(a) of the FD&C Act. "
        full = body(INTRO + drug + "CGMP Violations " + ITEM1 + ITEM2 + ITEM3)
        self.assertEqual(full.main_start, 0)
        got = findings(full)
        self.assertIn("505(a)", full.main)
        self.assertEqual([t[:40] for t in got if t.startswith("Your firm failed")], [i[3:43] for i in (ITEM1, ITEM2, ITEM3)])

    def test_a_single_item_letter_keeps_the_separate_violation_in_its_finding(self):
        drug = "Your product Sample Balm is an unapproved new drug in violation of section 505(a) of the FD&C Act. "
        got = findings(body(INTRO + drug + "CGMP Violations " + ITEM1 + "During the inspection, torn records were found. "))
        self.assertTrue(any("505(a)" in t for t in got), got)

    def test_the_usual_adulteration_sentence_does_not_move_the_start(self):
        usual = ("Because your methods, facilities, or controls do not conform to CGMP, your drug products are adulterated within "
                 "the meaning of section 501(a)(2)(B) of the FD&C Act. ")
        full = body(INTRO + usual + "CGMP Violations " + ITEM1 + ITEM2 + ITEM3)
        self.assertTrue(full.main.startswith("1. Your firm failed"))
        self.assertEqual(len(findings(full)), 3)

    def test_item_right_after_a_closing_quote(self):
        for quote in ("”", '"'):
            full = body(INTRO + f"The label said “expires 2024.{quote} " + ITEM1 + ITEM2)
            self.assertTrue(full.main.startswith("1. Your firm failed"), full.main[:40])

    def test_single_item_letter_drops_only_the_number(self):
        got = findings(body(INTRO + ITEM1 + "During the inspection, torn records were found. "))
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].startswith("Your firm failed to test samples"))

    def test_a_request_list_in_the_lead_is_not_an_item(self):
        full = body(INTRO + "1. Correct the violations. During our inspection, our investigators observed dirty equipment. ")
        self.assertTrue(full.main.startswith("During our inspection"))

    def test_statement_without_a_number_keeps_the_first_paragraph(self):
        full = body(INTRO + "However, your firm failed to have adequate procedures. For example, during the inspection you "
                    "provided incomplete records. ")
        self.assertEqual(full.main_start, 0)
        self.assertTrue(full.startswith(INTRO))


class ComparisonTest(unittest.TestCase):
    def test_a_stored_letter_that_lost_items_is_reported(self):
        full = body(INTRO + ITEM1 + ITEM2 + ITEM3)
        row = signal(full)
        raw = json.loads(row["raw_json"])
        raw[MAIN_START_KEY] = full.index("During the inspection")      # 수리 전 규칙이 저장한 위치
        got = wr.region_shifts([dict(row, raw_json=json.dumps(raw)), row])
        self.assertEqual((got["with_start"], got["changed"], got["unchanged"]), (2, 1, 1))
        doc = got["per_doc"][0]
        self.assertEqual(doc["start"][1], full.main_start)
        self.assertEqual((doc["new"], doc["gained"]), (3, 3))

    def test_a_single_item_letter_is_attributed(self):
        self.assertEqual(wr.diff_causes(signal(body(INTRO + ITEM1 + "During the inspection, torn records were found. ")))[2], ["single_item"])


class PrefixTest(unittest.TestCase):
    def test_name_in_a_comma_greeting_is_not_stored_as_the_letter(self):
        full = body("The FDA has reviewed your listing. Your firm is in violation of section 510(j). ", "WL 2310 Dear Jane Doe, ")
        self.assertTrue(full.main.startswith("The FDA has reviewed"), full.main[:60])

    def test_heading_only_letter_starts_at_the_first_sentence(self):
        full = body("This is to advise you that the FDA has reviewed your website. The FDA has observed that you offer a vaccine. "
                    "This product is an unapproved new drug under section 505 of the FD&C Act. We found that it is sold online. ",
                    "Date: June 25, 2026 RE: Unapproved and Misbranded Product ")
        self.assertTrue(full.startswith("This is to advise you"), full[:60])

    def test_footnote_number_of_the_previous_sentence_is_dropped(self):
        full = body("The FDA reviewed your website. 1 In addition, we observed that your site takes orders. ")
        self.assertTrue(full.main.startswith("In addition, we observed"), full.main[:40])
        self.assertIn("1 In addition", full)


if __name__ == "__main__":
    unittest.main()
