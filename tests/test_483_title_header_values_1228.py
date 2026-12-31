#!/usr/bin/env python3
"""[12-28] 양식 머리글의 **값**(주소·실사일·시설 유형)만 관찰 표제 앞에 남던 꼴을 걷어낸다.

실측 문서: 196262·79291·93052·95216·195391·195803·93276(표제) · 134892·172773·88289·104909(줄).
문장은 글자를 고치지 않는다 — 결과는 언제나 원문의 꼬리다."""
from __future__ import annotations

import unittest

import collect_fda_483 as c
import findings_extractors as fe
import grm_findings as gf

STERILE = ("Procedures designed to prevent microbiological contamination of drug products purporting to be sterile "
           "do not include adequate validation of the sterilization process.")

TITLES = [
    ("fda483-196262", "Jecheon, Chungcheonbuk, 27159, Korea (The Republic of) | Sterile Drug Manufacturer ", STERILE),
    ("fda483-93052", "Producer of Ster ile and Non- Steri l e Dr uq Products ", STERILE),
    ("fda483-95216", "Producer of Sterile and non-sterile drug products ", STERILE),
    ("fda483-79291", "Medical Device and Pharmaceutical Manufacturer ",
     "Adequate quality requirements that must be met by suppliers were not established."),
    ("fda483-195391", "Licensed Antigen Component Manufacturer for IVDs ",
     "Your firm has not appropriately ruled out process validation for manufacturing of licensed antigen."),
    ("fda483-195803", "Pr o d uce r o f St e r i l e a n d Non- s t e r i l e Dr u g Pr o d ucts ",
     "Failure to appropriately and regularly clean and disinfect or sterilize equipment located in the ISO 5 area."),
    ("fda483-93276", "4625 N Uni versity St Producer of sterile drugs ",
     "The separate or defined areas necessary to prevent contamination or mix-ups are deficient."),
]

NORMAL = [
    STERILE,
    "Contract Manufacturer Quality agreements are not established for each contract facility used by your firm.",
    "Finished Pharmaceutical Manufacturer responsibilities are not defined in the written quality agreement.",
    "Drug product containers and closures were not sterilized and processed to remove pyrogenic properties.",
    "Active pharmaceutical ingredients received on 03/06/2023 were not tested before use in drug products.",
    "The outsourcing facility did not submit a report to the FDA upon initial registration.",
    "Sterile drug products are not tested. The manufacturer did not reject lots failing to meet standards.",
]

BLOCKS = [
    ("fda483-134892", "Active Pharmaceutical Ingredient Manufacturer", "API Manufacturer\n",
     "Secondaiy reference standards should be appropriately prepared, identified, tested, approved, and stored."),
    ("fda483-172773", "Repacker/Relabeler",
     "DATE{S) OF INSPECTION\n02/08-02/10/23, 02/13, 02/15-02/17/23\nFEINUMBER\n2246824\n755,769 and 777 Jersey ~venue\n"
     "Repacker/Relabeler\n",
     "Batch Production and Control Records are not dated and signed when issued."),
    ("fda483-88289", "Outsourcing Facility",
     "ADDRESS\n1270 Don' s Lane\nESTA8USHMEHT IHSPl<C eo\noutsourcin facility\n",
     "Container closure systems do not provide adequate protection against foreseeable external factors in storage and use."),
    ("fda483-104909", "Producer of Sterile Drug Products", "DATE($) OF INSPECTION\n13Mar2017- 23Mar2017\n",
     "Drug product containers and closures were not sterilized and processed to remove pyrogenic properties."),
]


class TitleValueHeadTest(unittest.TestCase):
    def test_value_head_is_removed_and_sentence_is_untouched(self):
        for doc, head, want in TITLES:
            with self.subTest(doc=doc):
                self.assertEqual(fe.strip_leaked_header_prefix(head + want), want)
                self.assertEqual(c.strip_leaked_header_prefix(head + want), want)

    def test_normal_titles_are_byte_identical(self):
        for t in NORMAL:
            with self.subTest(t=t[:40]):
                self.assertEqual(fe.strip_leaked_header_prefix(t), t)

    def test_stored_observation_yields_clean_finding(self):
        doc, head, want = TITLES[0]
        row = {"date": "2026-05-27", "document_id": doc, "firm": "Example Firm", "headline": "[FDA 483] Example Firm",
               "language": "EN", "modality": "Chemical", "official_url": "https://www.fda.gov/media/000000/download",
               "source": "FDA 483", "type_or_class": "483"}
        raw = {"channel": "fda-483", "firm": "Example Firm", "establishment_type": "Sterile Drug Manufacturer",
               "fda_483_observations": [{"number": "4", "deficiency": head + want, "detail": ""}]}
        got = [f["finding_text"] for f in fe.findings_from_raw_signal(gf.raw_signal_from_row(row, raw))]
        self.assertEqual(got, [want])


class LeadingValueLinesTest(unittest.TestCase):
    def test_value_lines_after_heading_are_skipped(self):
        for doc, est, block, want in BLOCKS:
            with self.subTest(doc=doc):
                self.assertEqual(c._skip_leading_value_lines(block + want + "\nSpecifically,", est), want + "\nSpecifically,")
                body = ("DURING AN INSPECTION OF YOUR FIRM WE OBSERVED:\nOBSERVATION 1\n" + block + want
                        + "\nSpecifically, the firm did not follow the written procedure for three lots.\n")
                rows = c._extract_483_observations_from_text(body, {"establishment_type": est})
                self.assertEqual([r["deficiency"] for r in rows], [want])

    def test_body_without_header_lines_is_byte_identical(self):
        for chunk in (
            "\n" + STERILE + "\nSpecifically, lots 1 and 2 were released.\n",
            "\n03/06/2023\n12345678\nLots listed above were released without testing for potency.\n",   # 날짜·번호 표
            "\nSpecifically,\nAPI Manufacturer\nis named on the label of each lot.\n",
            "\nThe firm did not verify the address\nof each supplier.\nAPI Manufacturer\nrecords are missing.\n",
            "STREET ADDRESS\n300 River Pl\nTYPE ESTABLISHMENT INSPECTED\nFood Manufacturer\nSmithville\nRecords are not kept.\n",  # 값이 더 남으면 그대로
            "API Manufacturer\n",                                                                          # 문장이 없으면 그대로
        ):
            with self.subTest(chunk=chunk[:40]):
                self.assertEqual(c._skip_leading_value_lines(chunk, "Outsourcing Facility"), chunk)


if __name__ == "__main__":
    unittest.main()
