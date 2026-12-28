"""업체명·제목에 HTML 기호가 남지 않는다 — 저장 레코드를 만드는 한 곳에서 푼다."""
import json
import unittest

import grm_findings as gf


def _record(firm, headline=None):
    row = {"source": "FDA 483", "document_id": "fda483-1", "date": "2024-01-17",
           "firm": firm, "headline": headline or f"[FDA 483] {firm}"}
    return gf.raw_signal_from_row(row, {"firm": firm})


class FirmNameEntities(unittest.TestCase):
    def test_entities_are_decoded_in_name_site_and_title(self):
        for raw, want in (
            ("Dr. Reddy&#039;s Laboratories", "Dr. Reddy's Laboratories"),
            ("Dr. Reddy&#39;s Laboratories", "Dr. Reddy's Laboratories"),
            ("H &amp; P Industries, Inc.", "H & P Industries, Inc."),
            ("&quot;&quot;ImprimisRx Pharmacy", "ImprimisRx Pharmacy"),
        ):
            rec = _record(raw)
            self.assertEqual(rec["firm_name"], want)
            self.assertEqual(rec["site_name"], want)
            self.assertEqual(rec["title"], f"[FDA 483] {want}")

    def test_only_one_level_is_decoded(self):
        self.assertEqual(gf.clean_label("A &amp;amp; B"), "A &amp; B")

    def test_plain_text_is_untouched(self):
        for text in ("AT&T Labs", "R&D; Co", 'The "Best"  Pharmacy', "한국콜마(주)", ""):
            self.assertEqual(gf.clean_label(text), text)

    def test_source_json_and_ids_do_not_change(self):
        rec = _record("Divi&#039;s Laboratories")
        self.assertEqual(json.loads(rec["raw_json"])["firm"], "Divi&#039;s Laboratories")
        self.assertEqual(rec["raw_signal_id"], _record("Divi's Laboratories")["raw_signal_id"])

    def test_name_key_is_the_same_as_the_clean_name(self):
        rec = _record("&quot;&quot;ImprimisRx Pharmacy")
        self.assertEqual(gf.normalize_firm_name(rec["firm_name"]), "imprimisrx pharmacy")


if __name__ == "__main__":
    unittest.main()
