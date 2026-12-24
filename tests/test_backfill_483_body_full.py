"""FDA 483 전문 소급(backfill_483_body_full) — 네트워크 없이 판정·쓰기 경로를 확인한다."""
from __future__ import annotations

import json
import unittest
from unittest import mock

import backfill_483_body_full as bb
import raw_versioning as rv


def _row(doc: str, raw: dict, rid: str | None = None) -> dict:
    text, sha = rv.canonical_raw(raw)
    return {"raw_signal_id": rid or f"rid-{doc}", "document_id": doc, "published_date": "2026-10-20",
            "raw_json": text, "row_json": json.dumps({"headline": doc}), "raw_sha256": sha}


_BASE_RAW = {"media_id": "1", "firm": "Acme", "fda_483_observations": [{"number": "1"}],
             "fda483_excerpt": "x"}


def _run(rows, *, apply=False, probe_pdf=False, pdf=None, ledger=()):
    calls: list[dict] = []

    def applier(**kw):
        calls.append(kw)
        return {"status": "applied"}

    rep = bb.run(rows, set(ledger), apply=apply, probe_pdf=probe_pdf,
                 since="2026-06-01",
                 pdf_body=pdf or (lambda _raw, _doc: ("", "fetch-fail")),
                 applier=applier if apply else None, sleeper=lambda _s: None)
    return rep, calls


class SelectTargetsTest(unittest.TestCase):
    def test_skips_filled_out_of_scope_and_ledger(self) -> None:
        rows = [_row("fda483-1", dict(_BASE_RAW)),
                _row("fda483-2", dict(_BASE_RAW, fda483_body_full="already")),
                _row("fda483-3", dict(_BASE_RAW, fda483_text_status="out-of-scope")),
                _row("fda483-4", dict(_BASE_RAW))]
        rep, _ = _run(rows, ledger={"fda483-4"})
        self.assertEqual((rep.scanned, rep.targets), (4, 1))
        self.assertEqual((rep.skipped_out_of_scope, rep.skipped_ledger), (1, 1))


class DryRunTest(unittest.TestCase):
    def test_dry_counts_paths_without_writing_or_pdf(self) -> None:
        pdf_calls = []
        rows = [_row("fda483-1", dict(_BASE_RAW)), _row("fda483-2", dict(_BASE_RAW))]
        rep, calls = _run(rows, pdf=lambda raw, doc: pdf_calls.append(doc) or ("", "x"))
        self.assertEqual((rep.via_pdf, rep.pdf_not_probed), (0, 2))
        self.assertEqual(calls, [])
        self.assertEqual(pdf_calls, [])

    def test_probe_pdf_reads_but_does_not_write(self) -> None:
        rep, calls = _run([_row("fda483-2", dict(_BASE_RAW))], probe_pdf=True,
                          pdf=lambda raw, doc: ("PDF TEXT", "ok"))
        self.assertEqual(rep.via_pdf, 1)
        self.assertEqual(calls, [])


class ApplyTest(unittest.TestCase):
    def test_write_guard_rejects_shrink_if_a_filled_row_reaches_backfill(self) -> None:
        row = _row("fda483-1", dict(_BASE_RAW, fda483_body_full="The full inspection text"))
        with mock.patch.object(bb, "select_targets", return_value=[row]):
            rep, calls = _run([row], apply=True, pdf=lambda raw, doc: ("The full inspection", "ok"))
        self.assertEqual((rep.shrunk, rep.applied), (1, 0))
        self.assertEqual(rep.examples["shrunk"], ["fda483-1"])
        self.assertEqual(calls, [])

    def test_adds_only_body_key_and_uses_expected_sha(self) -> None:
        row = _row("fda483-1", dict(_BASE_RAW))
        rep, calls = _run([row], apply=True, pdf=lambda raw, doc: ("FULL", "ok"))
        self.assertEqual(rep.applied, 1)
        (call,) = calls
        self.assertEqual(call["expected_raw_sha256"], row["raw_sha256"])
        self.assertEqual(call["change_kind"], "repair")
        new_raw = json.loads(call["record"]["raw_json"])
        self.assertEqual(new_raw, dict(_BASE_RAW, fda483_body_full="FULL"))
        self.assertEqual(call["record"]["raw_sha256"], rv.canonical_raw(new_raw)[1])
        self.assertEqual(call["record"]["row_json"], row["row_json"])
        self.assertEqual(call["diff_summary"]["via"], "pdf")

    def test_pdf_fallback_and_no_observation_is_not_written(self) -> None:
        rows = [_row("fda483-1", dict(_BASE_RAW)), _row("fda483-2", dict(_BASE_RAW))]
        results = {"fda483-1": ("PDF", "ok"), "fda483-2": ("", "no-observations")}
        rep, calls = _run(rows, apply=True, pdf=lambda raw, doc: results[doc])
        self.assertEqual((rep.via_pdf, rep.pdf_no_observations, rep.applied), (1, 1, 1))
        self.assertEqual([c["raw_signal_id"] for c in calls], ["rid-fda483-1", "rid-fda483-2"])
        self.assertEqual(calls[0]["diff_summary"]["via"], "pdf")
        # 관찰이 안 나온 문서에는 전문을 쓰지 않고 '읽어 봤다' 기록만 남긴다.
        checked = json.loads(calls[1]["record"]["raw_json"])
        self.assertNotIn(bb.BODY_KEY, checked)
        self.assertEqual({k: v for k, v in checked.items() if k != bb.BODY_CHECK_KEY}, _BASE_RAW)
        self.assertEqual((checked[bb.BODY_CHECK_KEY]["result"], checked[bb.BODY_CHECK_KEY]["method"]),
                         ("no-observations", "auto"))
        self.assertEqual(rep.checks_recorded, 1)

    def _read(self, pages, *, budget=100, cap=30, cli="ok", ocr_on=True):
        """진짜 PDF 를 만들어 실제 판독 고리를 돌린다. pages: 쪽마다 (글자층, OCR 결과). CLI 만 가짜."""
        import subprocess
        import fitz
        import collect_fda_483 as f
        doc = fitz.open()
        for native, _ocr in pages:
            page = doc.new_page()
            if native:
                page.insert_textbox(fitz.Rect(40, 40, 560, 800), native)
            else:
                pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8))
                pix.clear_with(200)
                page.insert_image(page.rect, pixmap=pix)
        data = doc.tobytes()
        outs = iter([o for _n, o in pages])

        def cli_run(*_a, **_k):
            if cli == "timeout":
                raise subprocess.TimeoutExpired("tesseract", 1)
            return mock.Mock(stdout=next(outs).encode(), returncode=1 if cli == "error" else 0)

        def engine_missing(*_a, **_k):
            raise RuntimeError("no tessdata")

        with mock.patch.object(f, "http_get_bytes", return_value=data), \
                mock.patch.object(f, "_ocr_enabled", return_value=ocr_on), \
                mock.patch.object(f, "_force_ocr_enabled", return_value=False), \
                mock.patch.object(f, "FDA483_OCR_MAX_PAGES", cap), \
                mock.patch.object(f.shutil, "which", return_value=None if cli == "missing" else "tesseract"), \
                mock.patch.object(f.subprocess, "run", side_effect=cli_run), \
                mock.patch.object(fitz.Page, "get_textpage_ocr", engine_missing), \
                mock.patch.dict(f._OCR_BUDGET, {"remaining": budget, "used": 0}):
            return bb.body_from_pdf(dict(_BASE_RAW, media_id="1"), "fda483-1")

    LAYER = "The firm representative received this document and signed the receipt for the inspection. " * 8
    OBS = ("DURING AN INSPECTION OF YOUR FIRM WE OBSERVED: OBSERVATION 1 Written procedures are not established "
           "for the cleaning of equipment used in the manufacture of drug products. Specifically, no record. ")

    def test_no_observation_only_when_every_page_was_read(self) -> None:
        two = [(self.LAYER, self.LAYER)] * 2
        self.assertEqual(self._read(two), ("", "no-observations"))
        self.assertEqual(self._read(two, budget=2), ("", "no-observations"))      # 마지막 쪽에서 딱 떨어짐
        for kw, why in (({"budget": 0}, "budget"), ({"budget": 1}, "budget"),     # 시작 전 · 문서 중간
                        ({"cli": "missing"}, "scan-ocr-unavailable"),
                        ({"cli": "timeout"}, "pdf-parse-fail"), ({"cli": "error"}, "page-error"),
                        ({"cap": 1}, "page-cap"), ({"ocr_on": False}, "ocr-off")):
            with self.subTest(**kw):
                self.assertEqual(self._read(two, **kw), ("", f"ocr-incomplete:{why}"))

    def test_partial_read_with_observations_is_not_stored_as_full_body(self) -> None:
        """글자층 첫 쪽에 관찰이 있고 둘째 쪽이 스캔이면, 스캔 쪽을 못 읽은 글은 전문이 아니다."""
        mixed = [(self.OBS * 4, ""), ("", "")]
        self.assertEqual(self._read(mixed, budget=0), ("", "ocr-incomplete:budget"))
        self.assertEqual(self._read(mixed), ("", "ocr-incomplete:scan-ocr-unavailable"))   # 내장 엔진 없음
        # 전면 재판독이 중간에 끊긴 경우
        cut = [(self.LAYER, self.OBS), (self.LAYER, self.LAYER)]
        self.assertEqual(self._read(cut, budget=1), ("", "ocr-incomplete:budget"))
        self.assertEqual(self._read(cut)[1], "ok")

    def test_incomplete_read_leaves_no_record_and_is_counted_apart(self) -> None:
        rows = [_row("fda483-1", dict(_BASE_RAW)), _row("fda483-2", dict(_BASE_RAW))]
        rep, calls = _run(rows, apply=True, pdf=lambda raw, doc: (
            ("", "ocr-incomplete:budget") if doc == "fda483-1" else ("", "no-observations")))
        self.assertEqual([c["raw_signal_id"] for c in calls], ["rid-fda483-2"])
        self.assertEqual((rep.ocr_incomplete, rep.checks_recorded, rep.pdf_failed), (1, 1, 0))
        self.assertEqual(rep.targets, 2)

    def test_conflict_and_errors_are_counted(self) -> None:
        rows = [_row("fda483-1", dict(_BASE_RAW)), _row("fda483-2", dict(_BASE_RAW))]
        answers = iter([{"status": "conflict"}, {"status": "error", "error": "http_500"}])
        rep = bb.run(rows, set(), apply=True, probe_pdf=False,
                     since="2026-06-01",
                     pdf_body=lambda raw, doc: ("PDF", "ok"),
                     applier=lambda **kw: next(answers), sleeper=lambda _s: None)
        self.assertEqual(rep.conflict, 1)
        self.assertEqual(rep.errors, ["apply(fda483-2):http_500"])



class DocIdsScopeTest(unittest.TestCase):
    """[11-25 #7] 완전성 점검 26건처럼 정해진 문서만 dry/apply 할 수 있어야 한다."""

    def test_parse_doc_ids_accepts_numbers_and_full_ids_dedups(self) -> None:
        self.assertEqual(bb.parse_doc_ids("192058, fda483-190492 192058,80738"),
                         ["fda483-192058", "fda483-190492", "fda483-80738"])
        self.assertEqual(bb.parse_doc_ids(""), [])

    def test_parse_doc_ids_rejects_other_shapes(self) -> None:
        for bad in ("who-whopir-1", "fda483-12a", "1);drop"):
            with self.assertRaises(ValueError):
                bb.parse_doc_ids(bad)

    def test_fetch_candidates_uses_doc_ids_instead_of_since(self) -> None:
        with mock.patch.object(bb.fsb, "_fetch_all_pages", return_value=[]) as fetch:
            bb.fetch_candidates("https://x", "k", "2026-06-01", ["fda483-1", "fda483-2"])
            params = fetch.call_args.kwargs["extra_params"]
        self.assertEqual(params["document_id"], "in.(fda483-1,fda483-2)")
        self.assertNotIn("published_date", params)
        with mock.patch.object(bb.fsb, "_fetch_all_pages", return_value=[]) as fetch:
            bb.fetch_candidates("https://x", "k", "2026-06-01")
            params = fetch.call_args.kwargs["extra_params"]
        self.assertEqual(params["published_date"], "gte.2026-06-01")
        self.assertNotIn("document_id", params)

    def test_report_rows_record_each_outcome_with_lengths(self) -> None:
        rows = [_row("fda483-1", dict(_BASE_RAW)), _row("fda483-2", dict(_BASE_RAW)),
                _row("fda483-3", dict(_BASE_RAW))]

        def pdf(_raw, doc):
            return ("PDF TEXT", "ok") if doc == "fda483-1" else ("", "no-observations")

        rep, calls = _run(rows, probe_pdf=True, pdf=pdf, ledger=("fda483-3",))
        self.assertEqual(calls, [])
        by_doc = {r["document_id"]: r for r in rep.rows}
        self.assertEqual(by_doc["fda483-1"]["outcome"], "would_apply")
        self.assertEqual((by_doc["fda483-1"]["old_chars"], by_doc["fda483-1"]["new_chars"]), (0, 8))
        self.assertEqual(by_doc["fda483-2"]["outcome"], "pdf_no_observations")
        self.assertEqual(by_doc["fda483-3"]["outcome"], "skipped_ledger")



class LimitStarvationTest(unittest.TestCase):
    """[2026-12-23] limit 이 건너뛸 행을 세면 새 문서를 영원히 못 만난다(12-02 회차 25행 = 전부 건너뛸 행·판독 실패)."""

    def _rows(self):
        oos = [_row(f"fda483-{i}", dict(_BASE_RAW, fda483_text_status="out-of-scope")) for i in range(1, 19)]
        read = [_row(f"fda483-{i}", dict(_BASE_RAW, fda483_body_check={"result": "no-observations"}))
                for i in range(19, 26)]
        egg = [_row("fda483-26", dict(_BASE_RAW, establishment_type="Shell Egg Producer"))]
        return oos + read + egg + [_row(f"fda483-{i}", dict(_BASE_RAW)) for i in range(27, 30)]

    def test_limit_counts_only_real_targets(self):
        calls: list[dict] = []
        rep = bb.run(self._rows(), set(), apply=True, probe_pdf=False, since="2016-01-01", limit=2,
                     pdf_body=lambda r, d: ("PDF", "ok"), sleeper=lambda _s: None,
                     applier=lambda **kw: calls.append(kw) or {"status": "applied"})
        self.assertEqual([c["raw_signal_id"] for c in calls], ["rid-fda483-27", "rid-fda483-28"])
        self.assertEqual((rep.targets, rep.deferred, rep.skipped_checked, rep.skipped_scope_rule), (3, 1, 7, 1))

    def test_main_limits_after_selection_and_passes_delay(self):
        with mock.patch.dict("os.environ", {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}), \
                mock.patch.object(bb, "fetch_candidates", return_value=self._rows()), \
                mock.patch.object(bb, "fetch_ledger_ids", return_value=set()), \
                mock.patch.object(bb, "fetch_name_roster", return_value={}), \
                mock.patch.object(bb, "run", return_value=bb.Report()) as run, \
                mock.patch("os.replace"), \
                mock.patch("builtins.open", mock.mock_open()):
            bb.main(["--limit", "2", "--pdf-delay", "90"])
            self.assertEqual(run.call_args.kwargs["roster"], {})
            self.assertEqual((len(run.call_args.args[0]), run.call_args.kwargs["limit"],
                              run.call_args.kwargs["pdf_delay_s"]), (29, 2, 90.0))
            bb.main(["--pdf-delay", "5"])
            self.assertEqual(run.call_args.kwargs["pdf_delay_s"], bb._PDF_DELAY_S)   # 하한은 못 낮춘다

    def test_named_documents_are_read_again(self):
        rows = [_row("fda483-1", dict(_BASE_RAW, fda483_body_check={"result": "no-observations"}))]
        rep = bb.Report()
        self.assertEqual(bb.select_targets(rows, set(), rep), [])
        self.assertEqual(len(bb.select_targets(rows, set(), rep, named=True)), 1)
        record, _ = bb.new_record(rows[0], "FULL")
        self.assertNotIn(bb.BODY_CHECK_KEY, json.loads(record["raw_json"]))

    def test_capped_body_is_replaced_only_when_named(self):
        cut = _row("fda483-1", dict(_BASE_RAW, fda483_body_full="a" * bb.LEGACY_BODY_CAP))
        whole = _row("fda483-2", dict(_BASE_RAW, fda483_body_full="a" * (bb.LEGACY_BODY_CAP + 1)))
        rep = bb.Report()
        self.assertEqual(bb.select_targets([cut, whole], set(), rep), [])
        self.assertEqual([r["document_id"] for r in bb.select_targets([cut, whole], set(), rep, named=True)],
                         ["fda483-1"])


class BotBlockFlagTest(unittest.TestCase):
    def test_block_sets_flag_stops_and_delay_is_passed(self) -> None:
        rows = [_row(f"fda483-{i}", dict(_BASE_RAW, media_id=str(i))) for i in range(1, 4)]
        sleeps: list[float] = []
        rep = bb.run(rows, set(), apply=True, probe_pdf=False, since="2026-06-01",
                     pdf_body=lambda _r, _d: ("", "fda-bot-block"),
                     applier=lambda **kw: {"status": "applied"}, sleeper=sleeps.append, pdf_delay_s=77.0)
        self.assertTrue(rep.fda_bot_block)
        self.assertEqual((rep.aborted_remaining, sleeps), (3, [77.0]))

if __name__ == "__main__":
    unittest.main()
