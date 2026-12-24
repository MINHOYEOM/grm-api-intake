"""경고서한 지적 나누기 — 항목 경계 다섯 가지와, 나누면 안 되는 반대 예. 업체·제품은 지어낸 것이다."""
import unittest

import findings_extractors as fe
import wl_reextract as wr

ONE = "Your firm failed to test each component for identity (21 CFR 211.84(d)(1)). No tests were made. "
TWO = "Your firm failed to clean equipment at appropriate intervals (21 CFR 211.67(a)). Residue was seen. "
THREE = "Your firm failed to establish written procedures (21 CFR 211.100(a)). No study was made. "


def split(text):
    return [b.strip() for b in fe._split_wl_violation_blocks(text)]


class SplitTest(unittest.TestCase):
    def check(self, cause, text, expected):
        self.assertEqual(split(text), [e.strip() for e in expected])
        with wr.legacy_1210(cause):
            self.assertNotEqual(split(text), [e.strip() for e in expected], "수리를 되돌려도 결과가 같다")

    def test_first_item_right_after_a_heading_or_lead(self):
        for lead in ("CGMP Violations ", "CGMP Charges ", "Significant Deviations ", "We observed the following ",
                     "in violation of the FD&C Act ", "Related CGMP violations ",
                     "in violation of the FDCA. For example, ", "a list of deviations at your facility "):
            with self.subTest(lead=lead):
                self.check("first_after_heading", f"{lead}1. {ONE}2. {TWO}", [ONE, TWO])

    def test_first_item_right_after_a_quoted_sentence(self):
        for lead in ("You said the labels “appeared to have claims.” ", 'You wrote "we will stop." ', "You asked ‘why?’ "):
            with self.subTest(lead=lead):
                self.check("first_after_heading", f"{lead}1. {ONE}2. {TWO}", [ONE, TWO])
        # 문장이 끝나지 않은 따옴표 뒤, 위반 표제가 아닌 글, 1번이 아닌 번호는 첫 항목이 아니다.
        for text in (f"See “Table” 1. {ONE}2. {TWO}", f"You wrote “we will stop.” 1. The label lists claims. 2. {TWO}",
                     f"You wrote “we will stop.” 4. {ONE}2. {TWO}"):
            with self.subTest(text=text[:40]):
                self.assertNotEqual(split(text)[:1], [ONE.strip()])

    def test_numbering_restarts_for_each_site(self):
        self.check("first_after_heading",
                   f"Intro. Sample North 1. {ONE}2. {TWO}See the guidance (https://example.org/x ). Sample Seal Corporation 1. {THREE}",
                   [ONE, f"{TWO}See the guidance (https://example.org/x ). Sample Seal Corporation", THREE])
        self.check("first_after_heading", f"See https://example.org/x . SAMPLEtab North 1. {ONE}2. {TWO}", [ONE, TWO])
        self.assertEqual(len(split(f"Intro. 1. {ONE}2. {TWO}As noted in FDA Observation 1. {THREE}")), 2)

    def test_both_kinds_of_list_in_one_letter(self):
        a, b = "Failure to test a specimen (21 CFR 1271.80(a)). None was taken. ", "Failure to keep records (21 CFR 1271.55(d)). "
        text = f"Tissue violations include the following: 1) {a}2) {b}Drug violations include the following: 1. {ONE}2. {TWO}"
        self.check("paren", text, [a, f"{b}Drug violations include the following:", ONE, TWO])
        self.assertEqual(len(fe._wl_example_list_flags(text)), len(split(text)))

    def test_a_mistyped_citation_is_not_an_item(self):
        text = f"Intro. 1. {ONE}2. {TWO}It is listed under M006.10. 21. CFR 201.66(b)(2) defines the term. "
        self.assertEqual(len(split(text)), 2)

    def test_a_reference_to_an_item_is_not_a_boundary(self):
        text = f"Intro. 1. {ONE}See also item 1. Your firm did not answer this. 2. {TWO}"
        self.assertEqual(len(split(text)), 2)

    def test_tissue_letters_number_items_with_a_parenthesis(self):
        a, b = "Failure to test a specimen (21 CFR 1271.80(a)). None was taken. ", "Failure to keep records (21 CFR 1271.55(d)). "
        self.check("paren", f"Deviations include the following: 1) {a}2) {b}", [a, b])

    def test_parenthesis_glued_to_failure(self):
        a, b = "Failure to test a specimen (21 CFR 1271.80(a)). None was taken. ", "Failure to keep records (21 CFR 1271.55(d)). "
        self.check("paren", f"Deviations include the following: 1){a}2) {b}", [a, b])

    def test_advice_lists_with_a_parenthesis_are_not_split(self):
        self.assertEqual(split("Such steps may include: 1) Identifying the entities. 2) Failure to act is a risk. 3) Reviewing (b)(4) data."), [])

    def test_pet_items_that_start_with_procedures(self):
        third = "Procedures to ensure that all equipment is clean were not established (21 CFR 212.30(b)). "
        self.check("procedures", f"Intro. 1. {ONE}2. {TWO.strip().rstrip('.')} 3. {third}",
                   [ONE, TWO.strip().rstrip("."), third])

    def test_number_glued_to_the_sentence(self):
        self.check("glued", f"Intro. 1.{ONE}2. {TWO}3. {THREE}", [ONE, TWO, THREE])

    def test_section_numbers_are_not_items(self):
        self.assertEqual(split("See 21 CFR 211.1.Your procedures and section 2.Your records apply."), [])

    def test_headings_followed_by_a_quoted_product_or_after_a_source(self):
        first, second = "Your cream is an unapproved new drug under section 505(a). ", "Your cream is misbranded under section 502(f)(1). "
        self.check("heading_quote", f"Unapproved New Drug Violations {first}Misbranded Drug Violations “Sample Cream” {second}",
                   [first, f"“Sample Cream” {second}"])
        self.check("heading_bracket", f"“Relieves pain” [from your website] Unapproved New Drug Violations {first}"
                   f"Misbranded Drug Violations {second}", [first, second])


if __name__ == "__main__":
    unittest.main()
