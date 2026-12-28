"""제외 장부의 근거 칸(시설 유형·걸린 낱말, migration 214) 표적 시험."""
from __future__ import annotations

import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_fda_483 as f  # noqa: E402
import collect_fda_backfill as bf  # noqa: E402
import grm_taxonomy as tax  # noqa: E402
import intake_exclusion as xl  # noqa: E402

MIG = ROOT / "web" / "migrations"
UP = (MIG / "214_intake_exclusion_evidence.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "214_intake_exclusion_evidence_down.sql").read_text(encoding="utf-8")
BASE = (MIG / "130_intake_exclusion_ledger.sql").read_text(encoding="utf-8")

DEVICE_TEXT = "Design controls were not established. A Medical Device Report was not submitted."


def _norm(sql: str) -> str:
    return " ".join("\n".join(x.split("--", 1)[0] for x in sql.splitlines()).split()).lower()


def _func(sql: str) -> str:
    n = _norm(sql)
    start = n.index("create or replace function public.intake_exclusion_record")
    return n[start:n.index("$$;", start)]


def _ledger(known=None):
    led = xl.ExclusionLedger()
    assert led.configure("https://x.supabase.co", "K", date(2026, 12, 28))
    led._known.update(known or {})
    return led


def _nrow(media="300001", est="Manufacturer", company="Acme", publish="10/26/2026"):
    return {"record_type": "483", "media_id": media, "company": company, "fei": "1", "state": "Ohio",
            "country": "", "establishment_type": est, "record_date": "10/01/2026", "publish_date": publish}


class Migration(unittest.TestCase):
    def test_additive_and_locked_down(self):
        n = _norm(UP)
        for bad in ("drop ", "delete ", "truncate", "security definer", "create policy"):
            self.assertNotIn(bad, n)
        self.assertIn("revoke all on function public.intake_exclusion_record(jsonb) from public, anon, authenticated", n)
        self.assertIsNone(re.search(r"grant [^;]* to [^;]*\b(anon|authenticated|public)\b", n))

    def test_every_key_the_collector_sends_is_read(self):
        led = _ledger()
        led.record(source="s", document_id="d", reason_code="ab", rule_version="vvvv")
        sent = set(next(iter(led._pending.values())))
        declared = re.search(r"as r\((.*?)\)", _func(UP)).group(1)
        self.assertEqual({part.split()[0] for part in declared.split(",")}, sent)

    def test_rollback_restores_the_130_function(self):
        self.assertEqual(_func(DOWN), _func(BASE))


class Terms(unittest.TestCase):
    def test_type_words(self):
        t = tax.out_of_scope_483_terms
        self.assertEqual(t("Human Tissue Establishment"), ["tissue"])
        self.assertEqual(t("Medical Device Manufacturer"), ["device"])
        self.assertEqual(t("Grower"), ["grower"])

    def test_text_words_in_order_without_duplicates(self):
        self.assertEqual(tax.out_of_scope_483_terms("Manufacturer", DEVICE_TEXT + " design  controls"),
                         ["design controls", "medical device", "medical device report"])

    def test_terms_exist_exactly_when_the_gate_drops(self):
        texts = ("", DEVICE_TEXT, "drug product " + DEVICE_TEXT, "food safety plan", "aseptic filling", "820.30")
        types = ("", "Manufacturer", "Drug Manufacturer", "Blood Bank", "Farm", "Beef Ranch",
                 "Drug and Medical Device Manufacturer", "Specification Developer")
        for est in types:
            for text in texts:
                with self.subTest(est=est, text=text):
                    self.assertEqual(bool(tax.out_of_scope_483_terms(est, text)),
                                     tax.is_out_of_scope_483(est, text))

    def test_rule_version_does_not_depend_on_the_new_function(self):
        """지문이 바뀌면 이미 버린 문서를 전부 다시 받아 공개한다."""
        names = {n for n, _d in xl.rule_closure(
            ("is_out_of_scope_483", "is_out_of_scope_483_establishment", "compute_relevance",
             "is_pharma_establishment_483", "strip_483_form_boilerplate", "_kw_any", "QA_HARD_EXCLUDE_TERMS",
             "keeps_483_with_vet_words", "keeps_483_with_cosmetic_words"),
            ("collect_fda_483", "grm_taxonomy"))}
        self.assertIn("_FDA483_DEVICE_TEXT_RE", names)
        self.assertFalse(names & {"out_of_scope_483_terms", "_record_483_exclusion", "_matched_terms"})


class Collector(unittest.TestCase):
    def test_facility_drop_records_type_and_words(self):
        led = _ledger()
        with patch.object(xl, "LEDGER", led):
            self.assertIsNone(f._to_item(_nrow(), DEVICE_TEXT, [], "", "ok"))
        row = led._pending[("FDA 483", "fda483-300001")]
        self.assertEqual((row["reason_code"], row["establishment_type"], row["rule_detail"]),
                         ("out_of_scope_facility", "Manufacturer",
                          "design controls, medical device, medical device report"))

    def test_nightly_backfill_fills_old_rows_without_fetching_pdf(self):
        """수집 창(30일)이 지난 행도 매일 밤 백필이 목록에서 다시 만나 채운다."""
        ver = f.HELD_RULE_VERSIONS[0]
        led = _ledger({
            ("FDA 483", "fda483-1"): xl.KnownEntry("oldoldoldold", "out_of_scope_type", "metadata"),
            ("FDA 483", "fda483-2"): xl.KnownEntry(ver, "out_of_scope_facility", "text")})
        rows = [_nrow("1", "Human Tissue Establishment"), _nrow("2", "Contract Packager")]

        def no_fetch(_url):
            raise AssertionError("PDF 를 받으면 안 된다")
        with patch.object(xl, "LEDGER", led):
            report, _rc = bf._process_483_rows(
                rows, bf.BackfillFetchReport(source="fda483"), existing_ids=set(), today=date(2026, 12, 28),
                recent_days=30, dry_run=False, base_url="", service_key="", bulk=None, delay=0,
                sleeper=lambda _s: None, fetch_pdf=no_fetch)
        self.assertEqual((report.skipped_gated, report.fetched), (2, 0))
        one, two = (led._pending[("FDA 483", d)] for d in ("fda483-1", "fda483-2"))
        self.assertEqual((one["establishment_type"], one["rule_detail"]), ("Human Tissue Establishment", "tissue"))
        # 본문을 읽고 버린 옛 행: 유형만 채우고, 판정(이유·규칙 버전)은 그대로 되돌려 적는다.
        self.assertEqual((two["establishment_type"], two["rule_detail"], two["reason_code"], two["rule_version"]),
                         ("Contract Packager", None, "out_of_scope_facility", ver))


if __name__ == "__main__":
    unittest.main()
