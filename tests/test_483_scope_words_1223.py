#!/usr/bin/env python3
"""483 이 본문 낱말 하나로 버려지던 두 규칙의 수정(2026-12-23)과 과거 문서 묶어 두기 시험.

① 의약품 시설은 수의 낱말로, 그냥 Manufacturer 는 cosmetic 낱말만으로 버리지 않는다
② 식품·화장품·기기·동물 전용 문서는 그대로 버린다 · 종전에 남던 문서가 새로 버려지지 않는다
③ 규칙 수정 이전에 버린 장부 문서는 일일 수집·백필 어느 쪽도 다시 받지 않는다(장부를 못 읽은 날 포함)
④ 장부에 시설 유형·걸린 낱말이 남는다(migration 206)
"""
from __future__ import annotations

import itertools
import os
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_fda_483 as f  # noqa: E402
import collect_fda_backfill as backfill  # noqa: E402
import intake_exclusion as xl  # noqa: E402

STERILE = "Producer of Sterile Drug Products"
BOTH = "Producer of Sterile and Non Sterile Drug Products"
VET_AND_DRUG = ("OBSERVATION 1 Procedures designed to prevent microbiological contamination of drug products "
                "purporting to be sterile are not followed. Specifically, an animal drug ophthalmic solution "
                "was filled without gloves.")
VET_DRUGS_PLURAL = "OBSERVATION 1 You prepared human and animal drugs. Media fill was not performed under worst case."
COSMETIC_AND_DRUG = ("OBSERVATION 1 Written procedures are not followed for the cleaning of equipment used in the "
                     "manufacture of a drug product. Specifically, OTC products and cosmetic wipes share the tank.")
COSMETIC_ONLY = "OBSERVATION 1 The cosmetic cream was stored next to waste."


def _nrow(company: str, est: str, media_id: str = "300001") -> dict[str, str]:
    return {"record_type": f.RECORD_TYPE_483, "media_id": media_id, "company": company, "fei": "1",
            "state": "", "country": "", "establishment_type": est,
            "record_date": "12/20/2026", "publish_date": "12/22/2026"}


def _kept(company: str, est: str, text: str) -> bool:
    return f._to_item(_nrow(company, est), text, [], "", "ok") is not None


class WordRulesTest(unittest.TestCase):
    def test_pharma_facility_with_vet_words_is_kept(self):
        for est in (STERILE, BOTH, "Drug Manufacturer", "Compounding Pharmacy Drug Producer"):
            self.assertTrue(_kept("Colonia Care Pharmacy", est, VET_AND_DRUG), est)
        self.assertTrue(_kept("Essential Pharmacy", STERILE, VET_DRUGS_PLURAL))

    def test_plain_manufacturer_with_cosmetic_and_drug_product_is_kept(self):
        for est in ("Manufacturer", "Contract Manufacturer", " manufacturer "):
            self.assertTrue(_kept("Nice-Pak Products, LLC", est, COSMETIC_AND_DRUG), est)

    def test_animal_only_documents_are_still_dropped(self):
        self.assertFalse(_kept("TEVA Animal Health", "Drug Manufacturer", VET_AND_DRUG), "업체명이 동물용")
        self.assertFalse(_kept("Acme", "Animal Drug Manufacturer", VET_AND_DRUG), "시설 유형이 동물용")
        self.assertFalse(_kept("Acme", "Veterinary Drug Manufacturer", VET_AND_DRUG))
        self.assertFalse(_kept("Acme", STERILE, "OBSERVATION 1 The medicated feed label was missing for the animal drug."),
                         "의약품 제조 지적이라고 볼 표현이 없다")
        for est in ("", "Manufacturer", "Distributor", "Feedlot"):
            self.assertFalse(_kept("Acme", est, VET_AND_DRUG), f"의약품 시설이 아니다: {est!r}")

    def test_cosmetic_food_and_device_documents_are_still_dropped(self):
        cases = [
            ("Glow Beauty", "Manufacturer", COSMETIC_ONLY),
            ("Glow Beauty", "Manufacturer", COSMETIC_AND_DRUG + " The dietary supplement line was dirty."),
            ("Glow Beauty", "Manufacturer", COSMETIC_AND_DRUG + " There is no food safety plan."),
            ("Glow Beauty", "Manufacturer", "OBSERVATION 1 The medical device and the cosmetic line were dirty."),
            ("Glow Beauty", "Manufacturer", COSMETIC_AND_DRUG + " The animal drug line was dirty."),
            ("Glow Beauty", "Rice Noodle Manufacturer", COSMETIC_AND_DRUG),
            ("Glow Beauty", "", COSMETIC_AND_DRUG),
            ("Glow Beauty", "Distributor", COSMETIC_AND_DRUG),
            ("Best Bakery", "Bakery", COSMETIC_AND_DRUG),
        ]
        for company, est, text in cases:
            self.assertFalse(_kept(company, est, text), (company, est, text))

    def test_nothing_that_was_kept_is_now_dropped(self):
        """두 구제 판정을 꺼 둔 것이 종전 규칙이다 — 남던 문서는 전부 그대로 남아야 한다."""
        companies = ("Acme Pharma", "Hankook Cosmetics", "TEVA Animal Health", "Meds for Vets", "Best Foods")
        ests = ("", "Manufacturer", "Contract Manufacturer", STERILE, "Drug Manufacturer", "Outsourcing Facility",
                "OTC Drug Manufacturer", "Medical Device Manufacturer", "Shell Egg Producer", "Animal Drug Manufacturer")
        texts = ("", VET_AND_DRUG, VET_DRUGS_PLURAL, COSMETIC_AND_DRUG, COSMETIC_ONLY,
                 "OBSERVATION 1 Design controls were not established for the medical device.",
                 "OBSERVATION 1 dietary supplement grade APIs were observed in raw material storage.",
                 "OBSERVATION 1 There is no food safety plan.", "OBSERVATION 1 Equipment is not cleaned.")
        newly_kept = 0
        for company, est, text in itertools.product(companies, ests, texts):
            now = _kept(company, est, text)
            with patch.object(f, "keeps_483_with_vet_words", return_value=False), \
                    patch.object(f, "keeps_483_with_cosmetic_words", return_value=False):
                before = _kept(company, est, text)
            self.assertFalse(before and not now, (company, est, text))
            newly_kept += now and not before
        self.assertGreater(newly_kept, 0, "이 조합들이 두 구제 판정을 실제로 지나가야 한다")


def _ledger(known=None) -> xl.ExclusionLedger:
    led = xl.ExclusionLedger()
    assert led.configure("https://x.supabase.co", "k", date(2026, 12, 24))
    led._known.update(known or {})
    return led


class HeldPastDocumentsTest(unittest.TestCase):
    """합쳐진 것만으로 과거 문서가 다시 읽혀 공개되면 안 된다."""

    def _daily(self, led, media_ids, fetched):
        rows = [_nrow("Wedgewood Village Pharmacy", STERILE, m) for m in media_ids]

        def _fetch(url):
            fetched.append(url)
            return VET_AND_DRUG, "ok"

        with patch.object(xl, "LEDGER", led), \
                patch.dict(os.environ, {"ENABLE_FDA_483_OBSERVATIONS": "false", "ENABLE_FDA_483_DEEP": "false",
                                        "ENABLE_FDA_483_OCR": "false"}), \
                patch.object(f, "FDA483_EXCERPT_DELAY_SECONDS", 0), \
                patch.object(f, "_fetch_fda483_pdf_text", _fetch), \
                patch.object(f, "_fetch_html_rows", lambda start_date=None: (rows, len(rows), False)):
            items, err = f.collect_fda_483(date(2026, 12, 1), date(2026, 12, 24))
        self.assertIsNone(err)
        return {i.document_id for i in items}

    def test_current_rule_is_not_one_of_the_held_versions(self):
        self.assertNotIn(f.exclusion_rule_version(), f.HELD_RULE_VERSIONS)

    def test_daily_collector_does_not_refetch_held_rows_but_reads_new_documents(self):
        for version in f.HELD_RULE_VERSIONS:
            led = _ledger({("FDA 483", "fda483-300001"):
                           xl.KnownEntry(version, "veterinary_hard_exclude", "text")})
            fetched: list[str] = []
            got = self._daily(led, ["300001", "300002"], fetched)
            self.assertEqual(got, {"fda483-300002"}, "새로 올라온 문서만 새 규칙으로 들어온다")
            self.assertEqual(len(fetched), 1)
            row = led._pending[("FDA 483", "fda483-300001")]
            self.assertEqual((row["rule_version"], row["reason_code"]), (version, "veterinary_hard_exclude"),
                             "새 버전으로 덮으면 어느 규칙이 버렸는지 잃는다")
            self.assertEqual(row["establishment_type"], STERILE, "옛 행에도 시설 유형이 채워진다")

    def test_listed_documents_stay_out_even_when_ledger_is_unreadable_or_off(self):
        self.assertEqual(len(f.HELD_MEDIA_IDS), 28)
        off = xl.ExclusionLedger()
        for led in (_ledger(), off):
            fetched: list[str] = []
            self.assertEqual(self._daily(led, sorted(f.HELD_MEDIA_IDS), fetched), set())
            self.assertEqual(fetched, [])
            self.assertEqual(led._pending, {}, "근거를 모르는 채로 장부에 적지 않는다")

    def test_backfill_does_not_refetch_held_rows(self):
        led = _ledger({("FDA 483", "fda483-300001"):
                       xl.KnownEntry(f.HELD_RULE_VERSIONS[0], "veterinary_hard_exclude", "text")})
        fetched: list[str] = []

        def _fetch(url):
            fetched.append(url)
            return VET_AND_DRUG, "ok"

        rows = [_nrow("Wedgewood", STERILE, m) for m in ("300001", sorted(f.HELD_MEDIA_IDS)[0])]
        report = backfill.BackfillFetchReport(source="fda483", offset=0, max_docs=5)
        with patch.object(xl, "LEDGER", led):
            backfill._process_483_rows(rows, report, existing_ids=set(), today=date(2027, 6, 1), recent_days=0,
                                       dry_run=True, base_url="", service_key="", bulk=None, delay=0,
                                       sleeper=lambda _s: None, fetch_pdf=_fetch)
        self.assertEqual(fetched, [])
        self.assertEqual((report.skipped_gated, report.would_fetch), (2, []))

    def test_other_rule_versions_are_still_rejudged(self):
        led = _ledger({("FDA 483", "fda483-300001"): xl.KnownEntry("someotherver", "unrelated_domain", "text")})
        with patch.object(xl, "LEDGER", led):
            self.assertIsNone(f.prior_483_exclusion("fda483-300001"))


class LedgerDetailTest(unittest.TestCase):
    def _drop(self, company, est, text):
        led = _ledger()
        with patch.object(xl, "LEDGER", led):
            self.assertIsNone(f._to_item(_nrow(company, est), text, [], "", "ok"))
        return led._pending[("FDA 483", "fda483-300001")]

    def test_rule_facility_type_and_matched_words_are_recorded(self):
        row = self._drop("Acme", "Manufacturer", VET_AND_DRUG)
        self.assertEqual((row["reason_code"], row["establishment_type"], row["rule_detail"]),
                         ("veterinary_hard_exclude", "Manufacturer", "animal drug"))
        row = self._drop("Glow Beauty", "Manufacturer", COSMETIC_ONLY)
        self.assertEqual((row["reason_code"], row["rule_detail"]), ("unrelated_domain", "cosmetic"))

    def test_migration_206_adds_two_nullable_columns_and_keeps_the_contract(self):
        sql = (ROOT / "web" / "migrations" / "206_intake_exclusion_detail.sql").read_text(encoding="utf-8")
        code = " ".join("\n".join(ln.split("--", 1)[0] for ln in sql.splitlines()).split()).lower()
        for col in ("establishment_type", "rule_detail"):
            self.assertIn(f"add column if not exists {col} text;", code)
        self.assertIn("coalesce(excluded.establishment_type, t.establishment_type)", code)
        self.assertIn("revoke all on function public.intake_exclusion_record(jsonb) from public, anon, authenticated", code)
        self.assertIn("grant execute on function public.intake_exclusion_record(jsonb) to service_role", code)
        for bad in ("drop ", "delete from", "security definer", "create policy", "to anon"):
            self.assertNotIn(bad, code)
        # 130 의 처음 본 날 보존 계약도 그대로다.
        self.assertNotIn("first_seen", code[code.index("do update"):code.index("returning 1")])
        self.assertIsNone(re.search(r"alter table public\.(?!intake_exclusion)", code))


if __name__ == "__main__":
    unittest.main()
