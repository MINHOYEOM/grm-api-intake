#!/usr/bin/env python3
"""WL 추출 후속(2026-12-10) — 번호 경계(Exela) · 인용문 "Conclusion:"(Iotech) · 위반 예시 목록(BIMO) · 숨김 대조.

[번호 경계] 
Exela Pharma Sciences 서한은 항목 1 끝의 회신 요구 글머리표 목록이 문장부호 없이 끝나
"… with these and other remediations 2. Your firm failed to …" 로 이어진다. 종전 경계(". " ") " ": ")
에 안 걸려 항목 2 가 항목 1 에 붙어 10,598자 한 행이 됐다. 좁게 넓힌 경계(직전 번호+1 ∧ 위반 표제 문형
∧ 앞이 글자·숫자)만 더 인정하고, FDA 정형 하위 목록("; 2. Providing a …")·날짜 숫자는 여전히 앵커가 아니다.
오프라인 — DB·네트워크 없음.
"""

from __future__ import annotations

import unittest

import findings_extractors as fe
import raw_body_followup as rbf


def _heads(text: str) -> list[str]:
    return [b[:30] for b in fe._split_wl_violation_blocks(text)]


class RelaxedNumberedAnchorTest(unittest.TestCase):
    def test_item_after_unpunctuated_bullet_is_split(self) -> None:
        text = ("The violations include, for example: 1. Your firm failed to thoroughly investigate "
                "(21 CFR 211.192). In response to this letter, provide: A plan to update procedures "
                "with these and other remediations 2. Your firm failed to ensure that laboratory records "
                "included complete data (21 CFR 211.194(a)).")
        heads = _heads(text)
        self.assertEqual(len(heads), 2, heads)
        self.assertTrue(heads[1].startswith("Your firm failed to ensure"))

    def test_fda_boilerplate_sublist_is_not_an_anchor(self) -> None:
        text = ("Violations: 1. Your firm failed to validate (21 CFR 211.100). Include: 1. A review; "
                "2. Providing a list of products. 3. Your firm failed to clean (21 CFR 211.67).")
        heads = _heads(text)
        self.assertFalse(any(h.startswith("Providing") for h in heads), heads)

    def test_out_of_sequence_number_is_not_an_anchor(self) -> None:
        text = ("Violations: 1. Your firm failed to validate (21 CFR 211.100). See table "
                "5. Your firm failed to clean the equipment. 2. Failure to test (21 CFR 211.165).")
        heads = _heads(text)
        self.assertEqual(len(heads), 2, heads)
        self.assertTrue(heads[1].startswith("Failure to test"))

    def test_date_digits_are_not_anchors(self) -> None:
        text = ("Violations: 1. Your firm failed to validate (21 CFR 211.100). Your facility deregistered "
                "on December 20, 2024. Your firm stated it will stop. 2. Failure to test (21 CFR 211.165).")
        heads = _heads(text)
        self.assertEqual(len(heads), 2, heads)

    def test_non_violation_heading_needs_punctuated_boundary(self) -> None:
        text = ("Violations: 1. Your firm failed to validate (21 CFR 211.100) as stated "
                "2. The procedure lists steps. 3. Failure to test (21 CFR 211.165).")
        heads = _heads(text)
        self.assertFalse(any(h.startswith("The procedure") for h in heads), heads)

    def test_standard_boundaries_unchanged(self) -> None:
        text = ("Violations: 1. Your firm failed to validate (21 CFR 211.100). 2. Your firm failed to "
                "clean (21 CFR 211.67). 3. Failure to test (21 CFR 211.165).")
        self.assertEqual(len(_heads(text)), 3)


def _wl_texts(body: str) -> list[str]:
    return [f["finding_text"] for f in fe._from_warning_letter(
        {"raw_signal_id": "rs-1", "source": "FDA Warning Letter", "document_id": "d1", "firm_name": "F"},
        {"wl_body_full": body}, {})]


class QuotedConclusionIsNotFooterTest(unittest.TestCase):
    def test_colon_conclusion_inside_quoted_claim_does_not_cut(self) -> None:
        body = ("Your website claims: \"Our rinse inactivates the virus. Conclusion: The spread of infection is a "
                "concern.\" The violations include: 1. Your firm failed to obtain approval (21 U.S.C. 355(a)). 2. Your products are "
                "misbranded under section 502(ee). Sincerely, X")
        self.assertTrue(fe._cut_wl_footer(body).endswith("misbranded under section 502(ee)."))
        self.assertEqual(len(_wl_texts(body)), 2)

    def test_conclusion_heading_still_cuts(self) -> None:
        body = "1. Your firm failed (21 CFR 211.22). Conclusion The violations cited are not all-inclusive."
        self.assertTrue(fe._cut_wl_footer(body).endswith("(21 CFR 211.22)."))


class ExampleListItemsSurviveGateTest(unittest.TestCase):
    BODY = ("You failed to ensure that the investigation was conducted according to the investigational plan "
            "[21 CFR 312.60]. Examples of this failure include, but are not limited to, the following: "
            "1. Subject (b)(6) was enrolled into Protocol (b)(4) on (b)(6) . However, this subject was already "
            "enrolled in Protocol (b)(4) through (b)(6) . 2. Subject (b)(6) was enrolled into Protocol (b)(4) on "
            "(b)(6) . However, this subject was already enrolled in Protocol (b)(4) through (b)(6) . "
            "3. Subject (b)(6) was enrolled on (b)(6) . In your response you acknowledged this. Sincerely, X")

    def test_subject_items_are_kept(self) -> None:
        texts = _wl_texts(self.BODY)
        self.assertEqual(len(texts), 3, texts)
        self.assertTrue(all(t.startswith("Subject (b)(6)") for t in texts))

    def test_claim_example_list_is_not_rescued(self) -> None:
        body = ("Examples of claims on your website include: 1. Apply a thick layer daily on the skin. "
                "2. Allow to absorb for five minutes before rinsing. Sincerely, X")
        self.assertEqual(fe._wl_example_list_flags(fe._cut_wl_footer(body)), [False, False])


class StaleCoveredNormalizationTest(unittest.TestCase):
    def test_quote_shape_only_difference_is_covered(self) -> None:
        old = 'The stability studies you conducted titled "Stability Study Protocol for X" failed to support the date.'
        new = ["Lead. The stability studies you conducted titled \u201cStability Study Protocol for X\u201d failed to support the date."]
        self.assertTrue(rbf.stale_covered(old, new))

    def test_leading_section_heading_is_ignored(self) -> None:
        old = "Prohibited under section 301(d) of the Act. Misbranded Drug Violations Further, the products are misbranded."
        new = ["Prohibited under section 301(d) of the Act.", "Further, the products are misbranded."]
        self.assertTrue(rbf.stale_covered(old, new))

    def test_real_missing_sentence_still_uncovered(self) -> None:
        old = "Your firm failed to calibrate the balance. Your firm also failed to validate the method."
        self.assertFalse(rbf.stale_covered(old, ["Your firm failed to calibrate the balance."]))


if __name__ == "__main__":
    unittest.main()
