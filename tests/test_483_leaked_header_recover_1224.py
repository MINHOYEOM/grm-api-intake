#!/usr/bin/env python3
"""[12-24] 쪽 머리말이 붙어 통째로 버려지던 483 지적 문장을 되살린다 — 머리말만 떼고 문장은 한 글자도 안 고친다.

픽스처는 운영 findings(scope_status=fragment 로 숨은 행)의 finding_text 실측이다. 문서 id·번호는 실측 그대로.
이 문장들은 11-26 수집기 수리 전에 저장돼, 같은 raw 를 다시 뽑으면 그물이 통째로 버렸다.
"""

from __future__ import annotations

import re
import unittest

import collect_fda_483 as collector
import findings_extractors as extractors
import grm_findings as gf

# (문서, 머리말이 붙은 실측 표제, 시설 유형 힌트, 되살릴 문장)
CASES = [
    ("fda483-120924", "l/10/2019-2/21/2019* 301 E 17th St TYPE ESTABLISHMENT INSPECTED Compounding Pharmacy Personnel donned gowning apparel improperly, in a way that may have caused the gowning apparel to become contaminated.",
     "", "Personnel donned gowning apparel improperly, in a way that may have caused the gowning apparel to become contaminated."),
    ("fda483-155471", "FEINUMBER 3007647000 Font Saint Landry 10 Drug Product Manufacturer Your laboratory analytical methOd for endotoxin has not been adequately validated.",
     "Finished Pharmaceutical Manufacturer", "Your laboratory analytical methOd for endotoxin has not been adequately validated."),
    ("fda483-167493", "OATE(SI OF INSl'ECTION 03/06/2023-03/17/2023 FEINUMBER 3013702557 Procedures designed to prevent microbiological contamination of drug products purporting to be sterile are not established and followed.",
     "", "Procedures designed to prevent microbiological contamination of drug products purporting to be sterile are not established and followed."),
    ("fda483-161553", "10903 New Hampshire Avenue; White Oak Building 51, Room 2269 Silver Spring, MD 20993 E-mail: OPFBLAInspection483Responses@fda.hhs.gov SUED Reem Malki, Chief Quality Officer Hf Sæmundargata 15-19 CITY, STATE, ZIP CODE, COUNTRY Reykjavík, Iceland, 101 TYPE ESTABLISHMENT INSPECTED Drug Substance and Drug Product Manufacturer Written procedures are inadequate or do not provide adequate details to ensure product quality.",
     "", "Written procedures are inadequate or do not provide adequate details to ensure product quality."),
    ("fda483-181914", "TYPE ESTABLISHMENT INSPECTED Drug Product Manuf ac t urer Written procedures are not followed that describe the in-process controls to be conducted on appropriate samples of in-process materials of each batch.",
     "", "Written procedures are not followed that describe the in-process controls to be conducted on appropriate samples of in-process materials of each batch."),
    ("fda483-69958", "08/19/2008 - 08/28/2008* FE/NUMBER 1931484 TYPE ESTABUSHMENT INSPECTED Homeopathic Drug Manufacturing Batch production and control records do not include the results ofany investigation made into any unexplained discrepancy, whether or not the batch of drug product had already been distributed.",
     "Homeopathic Drug Manufacturing", "Batch production and control records do not include the results ofany investigation made into any unexplained discrepancy, whether or not the batch of drug product had already been distributed."),
    ("fda483-99355", "Kimberl y, A Hunter , Vi c e President of Fulfi llment Operations Enclara Pharmacia I nc CITY, STATE, ZIP COOE, COUNTRY Sharon Hi l l, PA 19079-10 14 TYPE ESTABLISHMENT INSPECTED Producer of Ste r ile Drugs Aseptic processing areas are deficient regarding the system for cleaning and disinfecting the room to produce aseptic conditions.",
     "", "Aseptic processing areas are deficient regarding the system for cleaning and disinfecting the room to produce aseptic conditions."),
]


def _signal(document_id: str, est: str, observations: list[dict]) -> dict:
    row = {"date": "2026-05-27", "document_id": document_id, "firm": "Example Firm",
           "headline": "[FDA 483] Example Firm", "language": "EN", "modality": "Chemical",
           "official_url": "https://www.fda.gov/media/000000/download", "source": "FDA 483", "type_or_class": "483"}
    raw = {"channel": "fda-483", "firm": "Example Firm", "establishment_type": est, "fda_483_observations": observations}
    return gf.raw_signal_from_row(row, raw)


class LeakedHeaderRecoverTest(unittest.TestCase):
    def test_sentence_is_recovered_untouched(self):
        for doc, leaked, est, want in CASES:
            with self.subTest(doc=doc):
                self.assertTrue(extractors._fda483_is_form_header_leak(leaked))
                got = extractors.strip_leaked_header_prefix(leaked, est)
                self.assertEqual(got, want)
                self.assertTrue(leaked.endswith(got), "결과는 원문의 꼬리여야 한다(글자를 고치지 않는다)")

    def test_extractor_keeps_the_sentence_instead_of_dropping_it(self):
        for doc, leaked, est, want in CASES:
            with self.subTest(doc=doc):
                sig = _signal(doc, est, [{"number": "5", "deficiency": leaked, "detail": ""}])
                texts = [f["finding_text"] for f in extractors.findings_from_raw_signal(sig)]
                self.assertEqual(texts, [want])

    def test_collector_and_extractor_use_one_rule(self):
        for doc, leaked, est, want in CASES:
            self.assertEqual(collector.strip_leaked_header_prefix(leaked, est), want, doc)

    def test_header_without_sentence_is_still_dropped(self):
        header_only = ("Arona Koganti, Vice President Clinical and Regulatory Affairs TO: CITY, STATE, ZIP CODE, COUNTRY "
                       "TYPE ESTABLISHMENT INSPECTED Lenoir, NC 28645 Outsourcing Facility / Sterile Drug Manufacturing Facility")
        sig = _signal("fda483-185443", "", [{"number": "1", "deficiency": header_only, "detail": ""}])
        self.assertEqual(extractors.findings_from_raw_signal(sig), [])

    def test_clean_titles_are_byte_identical(self):
        # 공개 중인 지적은 머리말이 없다 — 규칙이 건드리지 않아야 한다(결과 변화 0).
        for t in ("Procedures designed to prevent microbiological contamination are not established.",
                  "The firm did not verify the city, state, and zip code of each supplier.",
                  "Records of the type of establishment inspected were incomplete.",
                  "Equipment and utensils are not cleaned and maintained at appropriate intervals."):
            self.assertEqual(extractors.strip_leaked_header_prefix(t, ""), t)
            sig = _signal("fda483-000009", "", [{"number": "1", "deficiency": t, "detail": ""}])
            self.assertEqual([f["finding_text"] for f in extractors.findings_from_raw_signal(sig)], [t])

    def test_finding_id_follows_the_text_and_ordinal(self):
        doc, leaked, est, want = CASES[0]
        sig = _signal(doc, est, [{"number": "5", "deficiency": leaked, "detail": ""}])
        f = extractors.findings_from_raw_signal(sig)[0]
        self.assertEqual(f["finding_id"], gf.finding_from_raw_signal(sig, finding_text=want, ordinal=5)["finding_id"])
        self.assertNotEqual(f["finding_id"], gf.finding_from_raw_signal(sig, finding_text=leaked, ordinal=5)["finding_id"])


if __name__ == "__main__":
    unittest.main()
