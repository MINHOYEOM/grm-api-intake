#!/usr/bin/env python3
"""기본 축 수리(192, 2026-12-16): 문서 유형 어휘와 국가 근거.

  · 문서 유형은 정해진 어휘(grm_findings.DOCUMENT_TYPES)만 쓴다. 어휘 밖 값은 validate_finding 이 거부한다.
  · 경고서한은 원천 분류(source_kind)가 발행 부서라도 유형은 'warning-letter' 다.
  · 경고서한 편지 머리 수신인 주소에서 나라를 읽는다(collect_intake.wl_recipient_country).
  · 마이그레이션 192 의 어휘 주석·지역 표가 파이썬 정의와 맞는다.
네트워크·DB 없음.
"""

from __future__ import annotations

import pathlib
import re
import unittest

import collect_intake as ci
import grm_findings as gf

ROOT = pathlib.Path(__file__).resolve().parents[1]
MIG_192 = ROOT / "web" / "migrations" / "192_country_doctype_axes.sql"


def _raw(source: str, source_kind: str) -> dict:
    return {
        "raw_signal_id": "rawsig-test", "source": source, "source_kind": source_kind,
        "document_id": "doc-1", "published_date": "2026-12-01", "firm_name": "Acme",
        "site_name": "Acme", "site_country": "", "modality": "",
        "official_url": "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/acme-1",
        "source_url": "", "raw_json": "{}",
    }


def _finding(source: str, source_kind: str) -> dict:
    return gf.finding_from_raw_signal(_raw(source, source_kind), finding_text="Failure to test each batch.")


class DocumentTypeVocabTest(unittest.TestCase):

    def test_warning_letter_office_becomes_type(self):
        for office in ("Center for Drug Evaluation and Research (CDER)",
                       "Division of Pharmaceutical Quality Operations IV", "Warning Letter", ""):
            self.assertEqual(gf.normalize_document_type("FDA Warning Letter", office), "warning-letter")

    def test_every_extracting_source_lands_in_vocab(self):
        cases = [("FDA 483", "483"), ("FDA 483", "EIR"), ("Health Canada Inspection", "hc-inspection"),
                 ("MFDS", "gmp-inspection"), ("MFDS", "recall-quality"), ("MFDS", "admin-action"),
                 ("EU GMP NCR (EudraGMDP)", "gmp-non-compliance"), ("MHRA GMP NCR", "gmp-non-compliance"),
                 ("WHO", "who-inspection")]
        for source, kind in cases:
            self.assertIn(gf.normalize_document_type(source, kind), gf.DOCUMENT_TYPES, (source, kind))

    def test_finding_record_carries_vocab_type(self):
        rec = _finding("FDA Warning Letter", "Center for Drug Evaluation and Research | CDER")
        self.assertEqual(rec["document_type"], "warning-letter")
        self.assertNotIn("findings.document_type", " ".join(gf.validate_finding(rec)))

    def test_out_of_vocab_type_is_rejected(self):
        rec = _finding("FDA 483", "483")
        self.assertEqual(gf.validate_finding(rec), [])
        rec["document_type"] = "Center for Drug Evaluation and Research (CDER)"
        self.assertTrue(any(e.startswith("findings.document_type must be one of")
                            for e in gf.validate_finding(rec)))

    def test_unknown_source_kind_is_rejected_not_passed_through(self):
        rec = _finding("OpenFDA Recall", "Class II")
        self.assertEqual(rec["document_type"], "")
        self.assertTrue(gf.validate_finding(rec))

    def test_every_type_has_korean_label(self):
        self.assertEqual(set(gf.DOCUMENT_TYPE_LABELS_KO), set(gf.DOCUMENT_TYPES))

    def test_migration_vocab_comment_matches_python(self):
        sql = MIG_192.read_text(encoding="utf-8")
        m = re.search(r"-- 어휘\(.*?\):\n--\s+(.+?)\n--\s+·\s*(.+?)\n", sql)
        self.assertIsNotNone(m)
        words = [w.strip() for w in (m.group(1) + " · " + m.group(2)).split("·") if w.strip()]
        self.assertEqual(sorted(words), sorted(gf.DOCUMENT_TYPES))


_IN = ("WARNING LETTER Aspen Biopharma Labs Private Limited Delivery Method: VIA UPS Product: Drugs "
       "Recipient: Recipient Name Mr. K. Dravesh Kavrin Recipient Title CEO Aspen Biopharma Labs Private Limited "
       "Plot 10, Phase - II; Lalgadi Malakpet Village, Rangareddy Hyderabad 500078 Telangana India "
       "Issuing Office: Center for Drug Evaluation and Research (CDER) United States Warning Letter 320-25-50 "
       "Dear Mr. Kavrin: During our inspection")
_US_EMAIL = ("Recipient: Keta Med Lab / www.ketamedlab.com United States info@ketamedlab.com "
             "Issuing Office: Center for Drug Evaluation and Research (CDER) United States June 23, 2026")
_KR = ("Recipient: Recipient Name Mr. Hadrin Doe, Recipient Title CEO Foo Co., Ltd. 12, Bar-ro, Seoul "
       "Republic of Korea Issuing Office: Center for Drug Evaluation and Research (CDER) United States")


class WlRecipientCountryTest(unittest.TestCase):

    def test_country_is_last_words_before_issuing_office(self):
        self.assertEqual(ci.wl_recipient_country(_IN), "India")
        self.assertEqual(gf.normalize_country(ci.wl_recipient_country(_IN)), "IN")

    def test_email_and_web_address_are_skipped(self):
        self.assertEqual(ci.wl_recipient_country(_US_EMAIL), "United States")

    def test_redaction_and_bare_domain_are_skipped(self):
        self.assertEqual(ci.wl_recipient_country(
            "Recipient: Rohto Co., Ltd. 1-8-1 Tatsuminishi Ikuno-Ku , Osaka 544-8666 Japan (b)(4) Issuing Office: CDER"),
            "Japan")
        self.assertEqual(ci.wl_recipient_country(
            "Recipient: Latin Foods 1 Main St. San Jose , CA 95112 United States Logistics@x.com latinfoods.com "
            "Issuing Office: Human Foods Program"), "United States")
        self.assertEqual(ci.wl_recipient_country(
            "Recipient: SemaBio United States ttps://sema.bio info@sema.bio Issuing Office: CDER"), "United States")

    def test_longest_country_name_wins(self):
        self.assertEqual(ci.wl_recipient_country(_KR), "Republic of Korea")

    def test_no_block_or_unknown_country_gives_empty(self):
        self.assertEqual(ci.wl_recipient_country("Dear Mr. X: During our inspection"), "")
        self.assertEqual(ci.wl_recipient_country(
            "Recipient: Foo Ltd. 1 Road Atlantis Issuing Office: CDER"), "")

    def test_build_wl_item_carries_recipient_country(self):
        href = "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/x-1"
        ci._WL_RECIPIENT_COUNTRY[href] = "India"
        try:
            item = ci.build_wl_item(
                firm="Aspen", posted_raw="03/05/2025", letter_date_raw="03/05/2025",
                issuing_office="Center for Drug Evaluation and Research (CDER)", subject="CGMP/API",
                wl_href=href, office_verdict="keep", excerpt=None, full=None, record_tier=False)
        finally:
            ci._WL_RECIPIENT_COUNTRY.pop(href, None)
        self.assertEqual(item.site_country, "India")
        self.assertEqual(item.raw_payload.get("recipient_country"), "India")
        rebuilt = ci.build_wl_item(
            firm="Aspen", posted_raw="03/05/2025", letter_date_raw="03/05/2025",
            issuing_office="CDER", subject="CGMP/API", wl_href=href, office_verdict="keep",
            excerpt=None, full=None, record_tier=False, recipient_country="India")
        self.assertEqual(rebuilt.site_country, "India")


class RegionMapParityTest(unittest.TestCase):
    """마이그레이션 192 의 지역 표: 나라 이름이 파이썬 정규화로도 같은 코드가 된다(SQL 은 check 제약으로 같은 규칙)."""

    def test_region_rows_normalize_to_their_code(self):
        sql = MIG_192.read_text(encoding="utf-8")
        block = sql[sql.index("insert into public.country_region_map"):sql.index("on conflict (region)")]
        rows = re.findall(r"\('([^']+)','([A-Z]{2})','([^']+)'\)", block)
        self.assertGreater(len(rows), 40)
        for region, code, name in rows:
            self.assertEqual(gf.normalize_country(name), code, region)

    def test_ambiguous_regions_are_not_mapped(self):
        sql = MIG_192.read_text(encoding="utf-8")
        for region in ("Punjab", "Hyderabad", "N/A"):
            self.assertNotIn(f"('{region}',", sql)


if __name__ == "__main__":
    unittest.main()
