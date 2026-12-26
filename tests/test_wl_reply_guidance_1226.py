"""서한 끝의 회신 안내(기한·보낼 곳·문의처)가 지적 글에 붙지 않는다 (2026-12-26).

문장은 공개 서한 그대로이고 사람 이름·이메일·전화·사건번호는 모두 지어낸 것이다."""
import json
import unittest

import collect_intake as ci
import findings_extractors as fe
import findings_store
import raw_body_followup as rbf
import wl_reextract as wr

ITEMS = ("1. Your firm failed to test each batch of drug product (21 CFR 211.165(a)). You released product untested. "
         "2. Your firm failed to establish a stability program (21 CFR 211.166(a)). Your response is inadequate because you "
         "did not provide supporting data. In response to this letter, provide a CAPA plan and a summary of all results. "
         "Include an explanation of each step of your investigation. ")

# 문서 번호 → (회신 안내 앞 문장, [(문장, 남는가)])
LETTERS = {
    "11af3c07e610": [
        ("Failure to promptly correct these violations may result in regulatory action being initiated by FDA without further notice.", True),
        ("We request that you respond in writing within fifteen (15) working days from your receipt of this letter, outlining the specific steps you have taken or plan to take to correct the noted violations.", False),
        ("If you believe that your products are not in violation of the law, include your reasoning and any supporting information for our consideration.", False),
        ("Additionally, include any documentation necessary to show that correction has been achieved.", False),
        ("If you cannot complete all corrective actions within fifteen (15) working days, please explain the reason for your delay and the timeframe within which the remaining corrections will be completed.", False),
        ("Your response should be sent to the following address:", False),
        ("Jane Q. Doe, Compliance Officer, U.S. Food & Drug Administration, Office of Biological Products Operations – Division 2, 1 Example Avenue, #1, Room 1, Anytown, AK 00000 or emailed to jane.doe@example.gov.", False),
        ("If you should have any questions, please contact Jane Q. Doe, Compliance Officer at (555) 555-0100 x 100 or via e-mail.", False),
    ],
    "4c288b683fe5": [
        ("We request that you respond in writing within fifteen (15) working days from your receipt of this letter.", False),
        ("Your response should be sent to the following email addresses:", False),
        ("Jane Doe-Roe, Compliance Officer; email address: jane.doe-roe@example.gov and John Doe, Compliance Officer; email address: john.doe@example.gov.", False),
    ],
    # 회의 참석 요구는 남고 담당자 연락처만 빠진다
    "7cde59c58e18": [
        ("If you cannot complete all corrections within fifteen (15) working days, please explain the reason for your delay and the time frame within which the remaining corrections will be completed.", False),
        ("Given the seriousness of these violations, we also request your attendance at a Regulatory Meeting, within 30 calendar days of receipt of this letter, to discuss the status of the specific steps you have taken.", True),
        ("Please contact Jane Doe, Compliance Officer, at (555) 555-0100, ext. 100 or by email at jane.doe@example.gov for confirmation of the meeting date and time.", False),
        ("Your response should be emailed to jane.doe@example.gov.", False),
    ],
    # 내용을 묻는 말이 섞인 문장은 남는다
    "cf12e48937b0": [
        ("We request that you respond in writing within fifteen (15) working days from your receipt of this letter.", False),
        ("Include any documentation necessary to show that the matters have been addressed and explain your rationale for your continued manufacture and distribution of products.", True),
        ("Please contact Jane Doe, Compliance Officer, using the information below, date preference by Tuesday, November 15, 2022.", False),
    ],
    "d1dccc0cbf10": [
        ("Regulatory Meeting", True),
        ("Upon submission of your response to this letter, email Jane Doe, Director, Compliance Branch, at jane.doe@example.gov to schedule a meeting to discuss the adequacy of your proposed corrective actions.", False),
        ("Topics of the regulatory meeting will also include supply chain controls and compliance with CGMP.", True),
    ],
    # 회신 안내 뒤에 다른 법 위반 경고가 이어진다 — 뒤를 통째로 자르면 안 된다
    "covid_ftc": [
        ("You should take immediate action to address the violations cited in this letter.", True),
        ("Within 48 hours, please send an email to task-force@example.gov describing the specific steps you have taken to address these violations.", False),
        ("If you are not located in the United States, please note that products that appear to be misbranded or unapproved new drugs may be detained or refused admission.", True),
        ("Please direct any inquiries to FDA at task-force@example.gov", False),
        ("In addition, it is unlawful under the FTC Act, 15 U.S.C. § 41 et seq., to advertise that a product can prevent, treat, or cure human disease.", True),
    ],
    "compounding": [
        ("Within fifteen (15) working days of receipt of this letter, please provide a written response to the Office of Compounding Quality and Compliance.", False),
        ("All correspondence should include a subject line that clearly identifies the submission as a Response to Warning Letter.", False),
        ("If you have questions regarding the contents of this letter, please contact compounding@example.gov.", False),
    ],
    "such steps": [
        ("Within fifteen (15) working days of receipt of this letter, please provide a written response to the Office of Compounding Quality and Compliance.", False),
        ("Please include an explanation of each step being taken to prevent the recurrence of any violations, as well as copies of related documentation.", True),
        ("Such steps may include: 1) Identifying the entities that produce the compounded drug products.", True),
        ("If you have questions regarding the contents of this letter, please contact desk@example.gov.", False),
    ],
    "named step": [
        ("Please notify this office in writing within 15 working days of the steps you have taken.", False),
        ("Include an explanation of each step being taken to prevent the recurrence of violations, including steps you will take to ensure that the marketplace will no longer deliver unapproved new drugs.", True),
        ("Please direct any inquiries to FDA at desk@example.gov.", False),
    ],
    "dea": [
        ("Please notify DEA and FDA, in writing, within 15 working days of receipt of this letter describing the specific steps you have taken.", False),
        ("After 15 days, DEA and FDA may take any additional actions that they determine to be necessary.", True),
        ("Your response to DEA should be sent to the following e-mail address:", False),
        ("Pharmacy.Request@example.gov.", False),
        ("Please direct any inquiries regarding this letter to DEA and FDA at the e-mail addresses provided.", False),
    ],
    "unresponsive": [
        ("After you receive this letter, respond to this office in writing within 15 working days.", False),
        ("Send your electronic reply to desk@example.gov.", False),
        ("Identify your written response with FEI 1234567890 and ATTN:", False),
        ("Jane Doe.", False),
    ],
    "cber": [
        ("For further information about IND requirements, please contact the Center for Biologics Evaluation and Research at (555) 555-0100.", True),
        ("Please notify this office in writing within 15 working days describing the specific steps you have taken to address any violations.", False),
        ("If you have questions regarding this letter, contact the Division of Case Management, CBER at 555-555-0100.", False),
    ],
}

# 지적 안의 정상 문장 — 하나도 바뀌지 않는다
UNTOUCHED = (
    "Your response is inadequate because it did not address the root cause within 15 working days.",
    "In your response, you committed to retest retained samples within 30 days and to notify customers.",
    "In response to this letter, provide test results for all retained lots within 30 calendar days of receipt of this letter.",
    # 기한이 있어도 자료 제출·등록 확인 요구는 회신 안내가 아니다
    "Provide a written summary of all batches distributed within 30 days of receipt of this letter.",
    "Within 30 working days, submit a written protocol for your retrospective review.",
    "Within fifteen (15) working days, please provide the requested records and a written explanation for the delay.",
    "You should submit a list of all drug products, in writing, within 15 working days.",
    "Respond to this letter within 48 hours to confirm or update your registration and/or drug listing status and indicate whether you will respond to the request for records and other information.",
    "Provide a detailed CAPA plan, including timelines, and an explanation of each step of the investigation.",
    "Field alert reports must be submitted within three working days of becoming aware of the problem.",
    "Your response should address your capability to detect a wide array of impurities.",
    "Your website lists info@example.com and invites customers to send your questions to the clinic.",
    "If you plan to resume manufacturing drugs, notify this office before resuming your operations.",
)


def signal(body):
    full = ci._extract_wl_body_full(
        "<p>WARNING LETTER Dear Ms. Doe: The FDA inspected your drug manufacturing facility from May 1 to 14, 2026. "
        "This warning letter summarizes significant violations of CGMP regulations for finished pharmaceuticals. "
        f"{body} Sincerely, /S/</p><footer>Content current as of: 12/15/2026</footer>")
    raw = {"firm": "Example Pharma, Inc.", "posted_date": "12/15/2026", "letter_date": "12/11/2026", "url": "https://www.fda.gov/x",
           "issuing_office": "Center for Drug Evaluation and Research (CDER)", "subject": "CGMP/Finished Pharmaceuticals/Adulterated"}
    item = rbf.rebuild_wl_item(raw, excerpt=(full.main[:1500], "ok"), full=(full, "ok"), record_tier=False)
    return findings_store.raw_signal_from_intake_item(item) | {"raw_json": json.dumps(item.raw_payload)}


class ReplyGuidanceTest(unittest.TestCase):
    def test_only_the_guidance_is_dropped(self):
        for name, rows in LETTERS.items():
            with self.subTest(name):
                tail = " ".join(text for text, _ in rows)
                kept = " ".join(text for text, keep in rows if keep)
                sig = signal(ITEMS + tail)
                new = fe.findings_from_raw_signal(sig)
                self.assertEqual(len(new), 2)
                self.assertEqual(new[1]["finding_text"], f"{ITEMS[ITEMS.index('2. ') + 3:].strip()} {kept}".strip())
                self.assertNotRegex(new[1]["finding_text"], r"@|Doe")
                with wr.legacy_1210("reply_guidance"):
                    old = fe.findings_from_raw_signal(sig)
                self.assertTrue(old[1]["finding_text"].endswith(rows[-1][0]))
                for before, after in zip(old, new):                # 글 말고는 그대로
                    self.assertEqual(before["category_code"], after["category_code"])
                    self.assertEqual(before["cfr_refs"], after["cfr_refs"])

    def test_normal_sentences_stay(self):
        for text in UNTOUCHED:
            with self.subTest(text[:40]):
                self.assertEqual(fe._drop_wl_reply_guidance(text), text)
        body = " ".join(UNTOUCHED)
        self.assertEqual(fe._drop_wl_reply_guidance(body), body)

    def test_numbered_item_after_contact_is_not_swallowed(self):
        text = ("Please direct any inquiries to FDA at desk@example.gov. 3. Your firm failed to clean equipment. "
                "You did not validate cleaning.")
        self.assertEqual(fe._drop_wl_reply_guidance(text),
                         "3. Your firm failed to clean equipment. You did not validate cleaning.")

    def test_heading_glued_after_contact_stays(self):
        rest = "503B Registration Under section 503B(b) of the FD&C Act, a compounder can register as an outsourcing facility with FDA."
        text = "We encourage you to contact FDA’s Office of New Drugs at desk@example.gov for assistance with your application. " + rest
        self.assertEqual(fe._drop_wl_reply_guidance(text), rest)

    def test_pieces_join_back_to_the_original(self):
        text = ITEMS + " ".join(t for rows in LETTERS.values() for t, _ in rows)
        self.assertEqual("".join(fe._wl_reply_sentences(text)), text)


if __name__ == "__main__":
    unittest.main()
