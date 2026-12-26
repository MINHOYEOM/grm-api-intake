"""서한 PDF 쪽머리('업체명, 도시 FEI 번호 page N')가 지적 글 문장 사이에 남지 않는다 (2026-12-26)."""
import json
import unittest

import collect_intake as ci
import findings_extractors as fe
import findings_store
import raw_body_followup as rbf
import wl_reextract as wr

ITEMS = ("1. Your firm failed to test each batch of drug product (21 CFR 211.165(a)). You released product untested. "
         "2. Your firm failed to establish a stability program (21 CFR 211.166(a)). ")
END = " Conclusion The violations cited in this letter are not intended to be an all-inclusive list. Sincerely"

# (업체명 칸, 앞 문장, 쪽머리, 뒤 문장) — 공개 서한 5통에서 쪽머리가 낀 자리 그대로
LETTERS = {
    "5be8bc90ad7c": ("FirstCham Co., Ltd.",
                     "of the product include, but may not be limited to, the following:",
                     "First Cham Co., Ltd, Samseong-Myeon, Eumseong-gun, Chungcheongbuk-do FEI: 3010970108 page 8",
                     "“SOO’AE . . . HAND SANITIZING WIPES . . . Drug Facts"),
    "d6ba20c586bf": ("Chromatography Institute of America dba Compounder’s International Analytical Laboratory",
                     "This should include but should not be limited to:",
                     "Compounder’s International Analytical Laboratory, Castle Rock 3012069146 page 5",
                     "o A list of all hardware that includes all equipment, both stand-alone and network, in your laboratory."),
    "f33dd20d4788": ("Aruba Aloe Balm N.V.",
                     "system design and to the program for ongoing control and maintenance.",
                     "Aruba Aloe Balm N.V., Oranjestad FEI 3004117460 page 5",
                     "A procedure for your water system monitoring that specifies routine microbial testing of water."),
    "2dc9a40e5740": ("Superior Glove Works, Ltd.",
                     "original, accurate, contemporaneous records throughout your operation.",
                     "Superior Glove Works, Ltd., Acton FEI 3006217765 page 5",
                     ""),                                     # 바로 뒤가 맺음말
    "59d08c0dcb62": ("Healwell Homeo Private Limited",
                     "Describe your program for process",
                     "Healwell Homeo Private Limited, Ahmedabad FEI 3028192440 page 5",
                     "performance qualification (PPQ), and ongoing monitoring of both intra-batch and inter-batch variation."),
}


def signal(firm, body):
    full = ci._extract_wl_body_full(
        "<p>WARNING LETTER Dear Ms. Doe: The FDA inspected your drug manufacturing facility from May 1 to 14, 2026. "
        "This warning letter summarizes significant violations of CGMP regulations for finished pharmaceuticals. "
        f"{body}</p><footer>Content current as of: 12/15/2026</footer>")
    raw = {"firm": firm, "posted_date": "12/15/2026", "letter_date": "12/11/2026", "url": "https://www.fda.gov/x",
           "issuing_office": "Center for Drug Evaluation and Research (CDER)", "subject": "CGMP/Finished Pharmaceuticals/Adulterated"}
    item = rbf.rebuild_wl_item(raw, excerpt=(full.main[:1500], "ok"), full=(full, "ok"), record_tier=False)
    return findings_store.raw_signal_from_intake_item(item) | {"raw_json": json.dumps(item.raw_payload)}


def texts(firm, body):
    return [f["finding_text"] for f in fe.findings_from_raw_signal(signal(firm, body))]


class PageHeaderTest(unittest.TestCase):
    def test_header_is_gone_and_nothing_else_changes(self):
        for document_id, (firm, before, header, after) in LETTERS.items():
            with self.subTest(document_id):
                clean = " ".join(part for part in (before, after) if part)
                out = texts(firm, ITEMS + f"{before} {header} {after}" + END)
                self.assertEqual(texts(firm, ITEMS + clean + END), out)
                self.assertEqual(2, len(out))
                self.assertTrue(out[1].endswith(clean), out[1])

    def test_stored_body_is_not_touched(self):
        firm, before, header, after = LETTERS["59d08c0dcb62"]
        s = signal(firm, ITEMS + f"{before} {header} {after}" + END)
        fe.findings_from_raw_signal(s)
        self.assertIn(header, json.loads(s["raw_json"])["wl_body_full"])

    def test_several_headers_and_other_number_kinds(self):
        text = ("We saw mold. Acme Pharma Inc., Reno FEI 3001234567 page 2 You did not clean. "
                "Acme Pharma, Inc. CMS 712345 page 3 You did not test. ACME PHARMA 320-26-11 Page 4 You did not train.")
        self.assertEqual("We saw mold. You did not clean. You did not test. You did not train.",
                         fe._strip_wl_page_headers(text, "Acme Pharma, Inc."))

    def test_real_mentions_in_sentences_stay(self):
        firm = "Acme Pharma, Inc."
        for text in (
            "For example, on page 8 of 12, the certification report indicates that tests were static.",
            "Case #2 (page 2) states that you did not screen donors.",
            "Specification 0048-3007) page 7 included with your response states otherwise.",
            "as published on May 21, 1999, beginning on page 27687 of volume 64 of the Federal Register",
            "The same product was made at Beta Labs, Austin FEI 3009876543 page 5 of your response.",      # 다른 공장
            "The same product was made at Beta Labs, Austin FEI 3009876543 page 5 Your firm did not respond.",
            "Acme Pharma, Inc., FEI 3001234567, at 1 Main Street, was inspected in May.",                  # 쪽 번호 없음
            "Acme Pharma, Inc. shipped lots from another site, FEI 3009876543 page 5 shows the record.",   # 사이가 문장
            "Your firm’s report for Acme Pharma, Inc., Reno FEI 3001234567 page 5 of 12 is incomplete.",
        ):
            with self.subTest(text[:50]):
                self.assertEqual(text, fe._strip_wl_page_headers(text, firm))

    def test_unknown_firm_name_leaves_text_alone(self):
        text = "We saw mold. Acme Pharma Inc., Reno FEI 3001234567 page 2 You did not clean."
        for firm in ("", None, "Inc.", "Beta Labs"):
            self.assertEqual(text, fe._strip_wl_page_headers(text, firm))

    def test_rule_takes_part_in_the_preview(self):
        firm, before, header, after = LETTERS["d6ba20c586bf"]
        s = signal(firm, ITEMS + f"{before} {header} {after}" + END)
        self.assertIn("page_header", wr.diff_causes(s)[2])
        with wr.legacy_1210("page_header"):
            self.assertIn(header, fe.findings_from_raw_signal(s)[1]["finding_text"])


if __name__ == "__main__":
    unittest.main()
