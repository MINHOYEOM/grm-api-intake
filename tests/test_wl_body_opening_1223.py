"""경고서한 저장 본문이 서한 중간부터 시작하지 않는다 — 주소의 콜론·모르는 인사말·매일 점검 (2026-12-23)."""
import json
import unittest
from datetime import date

import collect_intake as ci
import content_completeness as cc

TAIL = " This letter is to advise you that your products are unapproved new drugs in violation of section 505(a)." + " More text here." * 20
FIRST = "The FDA reviewed your website at https://shop.example.com/a, through which your company sells cells."


def body(letter: str):
    return ci._extract_wl_body_full(f"<p>Home</p><h1>Firm</h1><p>{letter}</p>")


class OpeningTest(unittest.TestCase):
    def test_colon_of_a_web_address_does_not_end_the_greeting(self):
        for greet in ("Dear Ms. Doe, ", "RE: 712345 Firm "):
            got = body(f"WARNING LETTER {greet}{FIRST}{TAIL}")
            self.assertFalse(str(got).startswith("//"), str(got)[:60])
            self.assertIn(FIRST, str(got))
            self.assertFalse(got.main.startswith("//"))

    def test_known_greeting_still_starts_right_after_it(self):
        for greet in ("Dear Ms. Doe: ", "RE: 712345 Firm: "):
            self.assertTrue(str(body(f"WARNING LETTER {greet}{FIRST}{TAIL}")).startswith(FIRST))

    def test_unknown_greeting_keeps_the_front_and_the_judged_part(self):
        front = "WARNING LETTER To the owner - Your firm is registered as a supplier. FDA analysis found meloxicam. "
        rest = "We observed that your product is sold online." + TAIL
        got = body(front + rest)
        self.assertTrue(str(got).startswith(front))
        self.assertEqual(got.main, rest.strip())

    def test_checking_the_opening_leaves_a_long_body_whole(self):
        letter = f"{FIRST} We observed that your product is sold online. " + " ".join(f"Sentence number {i}." for i in range(2000)) + " The end."
        got = str(body(f"WARNING LETTER Dear Ms. Doe: {letter}"))
        self.assertEqual(got, letter)
        self.assertFalse(ci.wl_body_opening_lost(got))
        self.assertEqual(got, letter)

    def test_page_without_title_or_greeting_is_as_before(self):
        got = body("Some words. We observed that your product is sold online." + TAIL)
        self.assertTrue(str(got).startswith("We observed that"))
        self.assertEqual(got.main_start, 0)


class DailyCheckTest(unittest.TestCase):
    LOST = ("Furthermore, your product is misbranded.", "During the inspection, one of the units failed.", "//shop.example.com/a (last visited",
            "violation of section 301(a)", "1 In addition, we observed that", "You should take immediate action", "WARNING LETTER To the owner")
    WHOLE = ("This warning letter advises you of significant violations", "FDA Inspection Violations were observed", "Your firm is registered",
             "The United States Food and Drug Administration (FDA) reviewed", "During an inspection of your facility", "Violations were observed")

    def rows(self, heads, day="2026-12-24"):
        return [{"source": "FDA Warning Letter", "document_id": f"d{i}", "collected_at": day + "T01:00:00",
                 "raw_json": json.dumps({"wl_body_full": h, "wl_violations": [{"number": "1"}]})} for i, h in enumerate(heads)]

    def test_only_letters_without_their_opening_are_counted(self):
        self.assertEqual(cc.wl_opening_gaps(self.rows(self.LOST))["lost"], len(self.LOST))
        self.assertEqual(cc.wl_opening_gaps(self.rows(self.WHOLE)), {"checked": len(self.WHOLE), "lost": 0, "docs": []})
        self.assertEqual(cc.wl_opening_gaps(self.rows(self.LOST, "2026-11-03"))["checked"], 0)

    def test_a_new_letter_opens_an_issue_that_names_it(self):
        def plan(gaps):
            rep = cc.build_report([], {}, today=date(2026, 12, 24), opening_gaps=gaps)
            rep["truncation"], rep["usage"] = [], []
            for k in rep["counts"]:
                if k != "wl_opening_gaps":
                    rep["counts"][k] = 0
            return cc.plan_issues(rep)[0]
        one, two = plan({"lost": 1, "docs": ["d1"]}), plan({"lost": 1, "docs": ["d2"]})
        self.assertEqual(one["action"], "open")
        self.assertIn("d1", one["body"])
        self.assertNotEqual(one["fingerprint"], two["fingerprint"])
        self.assertEqual(plan({"lost": 0, "docs": []})["action"], "close")


if __name__ == "__main__":
    unittest.main()
