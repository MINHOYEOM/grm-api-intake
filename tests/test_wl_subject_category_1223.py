"""첫머리가 밝힌 문제로 정하는 경고서한 분류(FDA 시험 부적합·광고·기록 요청 무응답). 문장은 공개된 서한의 꼴이다."""
import unittest

import findings_extractors as fe

REGISTERED = ("Your firm was registered as a human drug manufacturer. The U.S. Food and Drug Administration (FDA) conducted "
              "testing of a consumer antiseptic hand rub drug product, labeled as X HAND SANITIZER. This drug product was labeled "
              "as manufactured at your facility. Following an attempt to import it, it was detained at the border. ")
TAIL = (" In response to this letter, provide a detailed investigation, copies of all complete batch records, a list of all "
        "raw materials, and a risk assessment including customer notifications and product recalls.")
SUBPOTENT = REGISTERED + ("The results of the FDA laboratory testing of a batch of this product demonstrate that this drug product "
                          "is adulterated within the meaning of section 501(c) of the FD&C Act.") + TAIL
IMPURITY = ("The results of the FDA laboratory testing of batches of these drug products demonstrate that these drug products are "
            "adulterated within the meaning of section 501(a)(2)(B) of the FD&C Act, in that contamination with acetaldehyde at "
            "unacceptable levels demonstrates that the quality assurance is not functioning.") + TAIL
FILTH = ("The results of the FDA laboratory testing of a batch of eye drops demonstrate that this drug product is adulterated "
         "within the meaning of section 501(a)(1) of the FD&C Act, in that it consists of any filthy substance. Your sterile "
         "ophthalmic product was not sterile.")
PROMO = ("The Office of Prescription Drug Promotion (OPDP) of the U.S. Food and Drug Administration (FDA) has reviewed the "
         "promotional communications, two webpages, for X tablets. The webpages make false or misleading claims about the "
         "efficacy of X. Thus, they misbrand X. Submit a list of all promotional materials.")
SPONSORED = ("Thus, the sponsored links misbrand X and make the distribution of the drug in violation of the FD&C Act. The "
             "sponsored links are misleading because they fail to communicate any risk information.")
REFUSED = ("Your firm is registered with FDA as a manufacturer of over-the-counter (OTC) drug products. The FDA sent a request "
           "for records pursuant to section 704(a)(4) to your facility. You failed to respond to these attempted communications "
           "or otherwise provide the requested records or other information.")


class SubjectCategoryTest(unittest.TestCase):
    def test_subject_named_in_the_lead_decides(self):
        for text, want in ((SUBPOTENT, "qc_lab_controls"), (IMPURITY, "qc_lab_controls"), (PROMO, "labeling_packaging"),
                           (SPONSORED, "labeling_packaging"), (REFUSED, "documentation_records")):
            self.assertEqual(fe._wl_subject_category(text), want, text[:60])
        for tail in ("Because your firm failed to respond to the section 704(a)(4) records requests, we have no indication.",
                     "You sent an email acknowledging FDA’s request, but did not respond to the 704(a)(4) request.",
                     "Your firm refused to provide the duly requested records."):
            self.assertEqual(fe._wl_subject_category("Your facility was registered. " + tail), "documentation_records")

    def test_test_result_outranks_poor_answers_to_later_requests(self):
        self.assertEqual(fe._wl_subject_category(SUBPOTENT + " You failed to respond to the section 704(a)(4) request."),
                         "qc_lab_controls")

    def test_filth_and_insanitary_charges_keep_their_own_category(self):
        self.assertEqual(fe._wl_subject_category(FILTH), "")
        self.assertEqual(fe._wl_subject_category(IMPURITY.replace("501(a)(2)(B)", "501(a)(2)(A)")), "")

    def test_violation_that_opens_with_its_regulation_is_left_alone(self):
        for text in ("Your firm failed to establish an adequate quality control unit (21 CFR 211.22(a)). FDA laboratory testing "
                     "found the product adulterated. The results of the FDA laboratory testing are below.",
                     "Your firm failed to prepare batch production and control records (21 CFR 211.188). You failed to respond "
                     "to the section 704(a)(4) request."):
            self.assertEqual(fe._wl_subject_category(text), "")

    def test_asking_for_records_or_missing_records_is_not_a_refusal(self):
        self.assertEqual(fe._wl_subject_category("You lacked executed batch records. FDA requested records under section "
                                                 "704(a)(4) and you provided them." + TAIL), "")

    def test_words_far_below_the_lead_do_not_decide(self):
        self.assertEqual(fe._wl_subject_category("Your firm lacks a stability program. " * 60 + IMPURITY + PROMO), "")

    def test_reading_only_the_lead_never_shortens_the_stored_finding(self):
        filler = " ".join(f"Detail {i} of the test results is described here." for i in range(400))
        for lead in (SUBPOTENT, PROMO, REFUSED, "Your firm lacks a stability program."):
            body = f"{lead} {filler} The last sentence of the letter."
            got = fe._from_warning_letter({"raw_signal_id": "rs-1", "source": "FDA Warning Letter", "document_id": "d1",
                                           "firm_name": "F"}, {"wl_body_full": body}, {})
            self.assertGreater(len(body), 10 * fe._WL_SUBJECT_LEAD_CHARS)
            self.assertEqual([f["finding_text"] for f in got], [body])

    def test_extractor_uses_it_for_whole_and_numbered_letters(self):
        def cats(body):
            return [f["category_code"] for f in fe._from_warning_letter(
                {"raw_signal_id": "rs-1", "source": "FDA Warning Letter", "document_id": "d1", "firm_name": "F"},
                {"wl_body_full": body}, {})]
        self.assertEqual(cats(SUBPOTENT), ["qc_lab_controls"])
        self.assertEqual(cats(REFUSED), ["documentation_records"])
        numbered = ("1. Your firm failed to thoroughly investigate any unexplained discrepancy (21 CFR 211.192). You did not "
                    "investigate failures. 2. " + SUBPOTENT)
        self.assertEqual(cats(numbered), ["deviation_capa", "qc_lab_controls"])


if __name__ == "__main__":
    unittest.main()
