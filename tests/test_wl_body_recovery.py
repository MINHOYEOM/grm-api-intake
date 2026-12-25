"""backfill_wl_body_recovery — 본문 없이 적재된 FDA WL 행의 예약 회수(2026-10-28).

핵심 불변식: 회수가 만든 행은 **같은 본문을 처음부터 받았을 때 라이브 수집이 만들었을 행과
바이트 동일**하다(raw_signal_id·raw_sha256·raw_json). 회수가 raw 를 손으로 기우지 않고 라이브와
같은 `build_wl_item` 을 쓰기 때문에 성립하며, 이 테스트가 그 전제를 고정한다.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backfill_wl_body_recovery as rec  # noqa: E402
import collect_fda_backfill as backfill  # noqa: E402
import collect_intake as ci  # noqa: E402
import findings_store  # noqa: E402
import source_reconcile as sr  # noqa: E402
from grm_http_policy import FDA_WL_RECOVERY_DELAY_SECONDS  # noqa: E402
from tests.test_collect_fda_backfill import _WL_AJAX_ROW  # noqa: E402
from tests.test_wl_body import _WIN_END, _WIN_START, _WL_LIST_HTML, _Resp  # noqa: E402

# 위반 표제가 뽑히는 본문(번호 + 21 CFR 인용).
_LETTER_HTML = (
    "<html><body><div class='letter'><p>WARNING LETTER</p>"
    "<p>During our inspection of your drug manufacturing facility, our investigators observed "
    "specific violations including, but not limited to, the following.</p>"
    "<p>1. Your firm failed to establish adequate written procedures for production and "
    "process control (21 CFR 211.100(a)).</p>"
    "<p>2. Your firm failed to thoroughly investigate unexplained discrepancies "
    "(21 CFR 211.192).</p></div></body></html>"
)
_BODY_KEYS = ("wl_body_excerpt", "wl_body_full", "wl_violations", "wl_body_status")


def _live_record(letter: _Resp) -> dict:
    """라이브 수집(두 플래그 on — 프로덕션 설정) → raw_signals 레코드."""
    def _get(url, *a, **k):
        return _Resp(_WL_LIST_HTML) if url == ci.FDA_WL_URL else letter

    with patch.dict(os.environ, {"ENABLE_WL_BODY": "true", "ENABLE_WL_BODY_FULL": "true"}), \
            patch.object(ci.requests, "get", side_effect=_get), \
            patch.object(ci, "_wl_retry_sleep", lambda _s: None):
        items, err = ci.collect_fda_warning_letters(_WIN_START, _WIN_END)
    assert err is None and len(items) == 1
    return findings_store.raw_signal_from_intake_item(items[0], collected_at="2026-06-10T21:00:00Z")


def _letter_from_html(html: str):
    def _fetch(url):
        ex = ci._extract_wl_body_excerpt(html)
        full = ci._extract_wl_body_full(html)
        return ex, full, ("ok" if full else "no-anchor")
    return _fetch


def _run(rows, *, fetch_letter, dry_run=False, upsert=None, **kw):
    upsert = upsert or mock.MagicMock(return_value=(201, [], ""))
    report, code = rec.run(
        base_url="https://x.supabase.co", service_key="k", dry_run=dry_run, delay_seconds=0,
        fetch_raw_signals=lambda base, key: list(rows), fetch_letter=fetch_letter,
        upsert_raw_signal=upsert, sleeper=lambda _s: None, **kw)
    return report, code, upsert



# [본문 교체 후속 2026-11-24] 이 파일의 시험은 회수 경로만 본다 — 후속(raw_body_followup.followup)은 네트워크
# (findings 조회·삽입)를 쓰므로 대역으로 바꾼다. 후속 호출 계약은 tests/test_raw_body_followup.py 가 본다.
_FOLLOWUP_PATCH = mock.patch.object(rec.rbf, "followup",
                                    lambda base, key, pairs, dry_run: ({"rows": len(pairs)}, {"items": []}))


def setUpModule():  # noqa: N802
    _FOLLOWUP_PATCH.start()


def tearDownModule():  # noqa: N802
    _FOLLOWUP_PATCH.stop()

class CandidateTest(unittest.TestCase):

    def test_selection(self):
        cases = [
            ({"wl_body_full": "x"}, False),
            ({"wl_body_status": "no-anchor"}, False),
            ({"wl_body_status": "fetch-fail:404 Client Error"}, False),
            ({"wl_body_status": "fetch-403"}, True),
            ({"wl_body_status": "fetch-fail:503 Server Error"}, True),
            ({"wl_body_status": "fetch-fail:Read timed out"}, True),
            ({"wl_body_excerpt": "x"}, True),     # 전문 플래그 도입 전 적재분(사유 없음)
            ({}, True),                            # 백필 페치 예외 경로(사유 없음)
            ({"wl_body_status": "fetch-403:since=2026-10-01"}, True),
            ({"wl_body_status": "fetch-403:permanent since=2026-10-01"}, False),
        ]
        for raw, want in cases:
            with self.subTest(raw=raw):
                self.assertIs(rec.is_recovery_candidate(raw), want)

    def test_known_keys_cover_every_key_the_live_builder_writes(self):
        rec_live = _live_record(_Resp(_LETTER_HTML))
        raw = json.loads(rec_live["raw_json"])
        self.assertEqual(sorted(set(raw) - rec.KNOWN_RAW_KEYS), [])


class RecoveryRoundTripTest(unittest.TestCase):

    def test_recovered_row_equals_live_row_byte_for_byte(self):
        """403 으로 본문 없이 적재된 행 → 회수 → 처음부터 본문을 받은 라이브 행과 동일."""
        good = _live_record(_Resp(_LETTER_HTML))
        failed = _live_record(_Resp("", 403))
        self.assertEqual(failed["raw_signal_id"], good["raw_signal_id"])
        self.assertEqual(json.loads(failed["raw_json"])["wl_body_status"], "fetch-403")
        row = {"raw_signal_id": failed["raw_signal_id"], "document_id": failed["document_id"],
               "collected_at": "2026-06-10T21:00:00Z", "raw_json": failed["raw_json"]}

        report, code, upsert = _run([row], fetch_letter=_letter_from_html(_LETTER_HTML))
        self.assertEqual(code, 0)
        self.assertEqual((report.candidates, report.recovered, report.id_mismatch), (1, 1, 0))
        self.assertEqual(report.violations_recovered, 2)
        written = upsert.call_args.args[2]
        for key in ("raw_signal_id", "document_id", "raw_sha256", "raw_json", "row_json",
                    "collected_at"):
            with self.subTest(key=key):
                self.assertEqual(written[key], good[key])

    def test_retry_layer_is_the_live_fetch(self):
        """기본 fetch 경로는 수집기의 재시도 GET 을 쓴다 — 503 한 번은 회수 안에서 넘긴다."""
        seq = [_Resp("", 503), _Resp(_LETTER_HTML)]
        with patch.object(ci.requests, "get", side_effect=lambda *a, **k: seq.pop(0)), \
                patch.object(ci, "_wl_retry_sleep", lambda _s: None):
            ex, full, status = rec._fetch_letter("https://www.fda.gov/x")
        self.assertEqual(status, "ok")
        self.assertTrue(full and ex)


class RecoveryGuardTest(unittest.TestCase):

    def _failed_row(self):
        failed = _live_record(_Resp("", 403))
        return {"raw_signal_id": failed["raw_signal_id"], "document_id": failed["document_id"],
                "collected_at": "2026-06-10T21:00:00Z", "raw_json": failed["raw_json"]}

    def test_still_blocked_writes_nothing(self):
        # 적재(06-10) 후 14일 안의 403 — 표식은 이미 맨 fetch-403(첫 관측 = 적재일)이라 쓸 것이 없다.
        report, code, upsert = _run([self._failed_row()], today=date(2026, 6, 20),
                                    fetch_letter=lambda url: ("", "", "fetch-403"))
        self.assertEqual((report.still_empty, report.recovered), (1, 0))
        upsert.assert_not_called()
        # 소표본(3건 미만)의 still_empty 는 경보하지 않는다 — 끈질긴 403 편지 한 통이 매일
        # 예약 실패 이슈를 울리지 않게. 다음 실행에서 다시 후보가 된다.
        self.assertEqual(code, 0)

    def test_definitive_404_replaces_marker_only(self):
        row = self._failed_row()
        report, code, upsert = _run(
            [row], fetch_letter=lambda url: ("", "", "fetch-fail:404 Client Error"))
        self.assertEqual((report.status_resolved, report.recovered), (1, 0))
        written = json.loads(upsert.call_args.args[2]["raw_json"])
        self.assertEqual(written["wl_body_status"], "fetch-fail:404 Client Error")
        self.assertFalse(any(written.get(k) for k in ("wl_body_full", "wl_body_excerpt")))
        # 다음 실행에서는 후보가 아니다(재시도가 끊긴다).
        self.assertFalse(rec.is_recovery_candidate(written))

    def test_definitive_status_keeps_existing_excerpt(self):
        row = self._failed_row()
        raw = json.loads(row["raw_json"])
        raw.pop("wl_body_status")
        raw["wl_body_excerpt"] = "During our inspection, earlier excerpt."
        row["raw_json"] = json.dumps(raw)
        report, _code, upsert = _run([row], fetch_letter=lambda url: ("", "", "no-anchor"))
        written = json.loads(upsert.call_args.args[2]["raw_json"])
        self.assertEqual(written["wl_body_excerpt"], "During our inspection, earlier excerpt.")
        self.assertEqual(written["wl_body_status"], "no-anchor")

    def test_unknown_raw_key_is_left_alone(self):
        row = self._failed_row()
        raw = json.loads(row["raw_json"])
        raw["translated_by_someone_else"] = "keep me"
        row["raw_json"] = json.dumps(raw)
        report, _code, upsert = _run([row], fetch_letter=_letter_from_html(_LETTER_HTML))
        self.assertEqual((report.unknown_keys, report.attempted), (1, 0))
        upsert.assert_not_called()

    def test_id_mismatch_is_left_alone(self):
        row = self._failed_row()
        row["raw_signal_id"] = "rawsig-something-else"
        report, _code, upsert = _run([row], fetch_letter=_letter_from_html(_LETTER_HTML))
        self.assertEqual((report.id_mismatch, report.recovered), (1, 0))
        upsert.assert_not_called()

    def test_dry_run_counts_but_does_not_write(self):
        report, code, upsert = _run([self._failed_row()], dry_run=True,
                                    fetch_letter=_letter_from_html(_LETTER_HTML))
        self.assertEqual((report.recovered, code), (1, 0))
        upsert.assert_not_called()

    def test_rows_with_full_body_or_definitive_marker_are_not_fetched(self):
        good = _live_record(_Resp(_LETTER_HTML))
        no_anchor = _live_record(_Resp("<html><body><p>nothing</p></body></html>"))
        rows = [{"raw_signal_id": r["raw_signal_id"], "document_id": r["document_id"],
                 "collected_at": "", "raw_json": r["raw_json"]} for r in (good, no_anchor)]
        fetch = mock.MagicMock()
        report, _code, upsert = _run(rows, fetch_letter=fetch)
        self.assertEqual((report.candidates, report.skipped_definitive), (0, 1))
        fetch.assert_not_called()

    def test_broad_block_exits_nonzero(self):
        rows = []
        for i in range(4):
            row = self._failed_row()
            rows.append({**row, "raw_signal_id": f"{row['raw_signal_id']}-{i}"})
        report, code, _u = _run(rows, today=date(2026, 6, 20),
                                fetch_letter=lambda url: ("", "", "fetch-403"))
        self.assertEqual((report.attempted, report.still_empty, code), (4, 4, 1))


class RebuildBodyStartTest(unittest.TestCase):
    """--rebuild-body-start: 본문이 문장 중간에서 시작하는 행을 같은 build_wl_item 으로 다시 만든다."""

    def _row(self, full_text):
        good = _live_record(_Resp(_LETTER_HTML))
        raw = json.loads(good["raw_json"])
        raw["wl_body_full"] = full_text
        return {"raw_signal_id": good["raw_signal_id"], "document_id": good["document_id"],
                "collected_at": good["collected_at"], "raw_json": json.dumps(raw)}, good

    def _run_rebuild(self, rows, fetch_letter, **kw):
        calls = []

        def fetch(base, key, **k):
            calls.append(k)
            return list(rows)
        upsert = mock.MagicMock(return_value=(201, [], ""))
        report, code = rec.run(base_url="https://x.supabase.co", service_key="k", dry_run=False,
                               delay_seconds=0, fetch_raw_signals=fetch, fetch_letter=fetch_letter,
                               upsert_raw_signal=upsert, sleeper=lambda _s: None,
                               rebuild_body_start=True, **kw)
        self.assertEqual(calls, [{"with_body": True}])
        return report, code, upsert

    def test_mid_sentence_row_is_rebuilt_to_live_bytes(self):
        row, good = self._row("violations including, but not limited to, the following.")
        report, code, upsert = self._run_rebuild([row], _letter_from_html(_LETTER_HTML))
        self.assertEqual((report.candidates, report.recovered, code), (1, 1, 0))
        written = upsert.call_args.args[2]
        self.assertEqual(written["raw_json"], good["raw_json"])
        self.assertEqual(written["raw_signal_id"], good["raw_signal_id"])
        self.assertEqual(report.samples[0]["old_head"][:10], "violations")
        self.assertEqual(report.body_changes, [{
            "raw_signal_id": good["raw_signal_id"],
            "old_chars": len("violations including, but not limited to, the following."),
            "new_chars": len(json.loads(good["raw_json"])["wl_body_full"])}])

    def test_capitalised_row_is_not_a_candidate_unless_named(self):
        row, _good = self._row("During our inspection, something.")
        report, _c, upsert = self._run_rebuild([row], _letter_from_html(_LETTER_HTML))
        self.assertEqual(report.candidates, 0)
        report, _c, upsert = self._run_rebuild([row], _letter_from_html(_LETTER_HTML),
                                               doc_ids=[row["document_id"]])
        self.assertEqual((report.candidates, report.recovered), (1, 1))

    def test_blocked_refetch_never_overwrites_existing_body(self):
        row, _good = self._row("violation of section 505(a).")
        report, _c, upsert = self._run_rebuild([row], lambda url: ("", "", "fetch-403"))
        upsert.assert_not_called()
        self.assertEqual((report.still_empty, report.blocked_403_marked), (1, 0))

    def test_same_body_is_not_rewritten(self):
        full = ci._extract_wl_body_full(_LETTER_HTML)
        row, _good = self._row(full)
        report, _c, upsert = self._run_rebuild([row], _letter_from_html(_LETTER_HTML),
                                               doc_ids=[row["document_id"]])
        upsert.assert_not_called()
        self.assertEqual(report.body_start_unchanged, 1)

    def test_same_body_with_an_old_start_position_is_rewritten(self):
        """본문은 같고 판정 구간 시작 위치만 옛 값인 행 — 앞쪽 지적이 빠진 채 남지 않게 다시 저장한다."""
        full = ci._extract_wl_body_full(_LETTER_HTML)
        row, good = self._row(full)
        raw = json.loads(row["raw_json"])
        raw["wl_body_main_start"] = len(full) // 2
        row["raw_json"] = json.dumps(raw)
        report, _c, upsert = self._run_rebuild([row], _letter_from_html(_LETTER_HTML),
                                               doc_ids=[row["document_id"]])
        self.assertEqual((report.body_start_unchanged, report.recovered), (0, 1))
        self.assertEqual(upsert.call_args.args[2]["raw_json"], good["raw_json"])


class NamedWlRecoveryTest(unittest.TestCase):
    def test_cli_fetches_only_named_incomplete_row_and_defaults_to_dry_run(self):
        good = _live_record(_Resp(_LETTER_HTML))
        raw = json.loads(good["raw_json"])
        del raw["wl_violations"]
        gap = dict(good, raw_json=json.dumps(raw))
        unrelated = dict(gap, raw_signal_id="rawsig-other", document_id="other")
        complete = dict(good, raw_signal_id="rawsig-complete", document_id="complete")
        letter = mock.Mock(side_effect=_letter_from_html(_LETTER_HTML))
        with (
            patch.object(rec, "_resolve_credentials", return_value=("https://x.supabase.co", "k")),
            patch.object(rec, "_fetch_raw_signals", return_value=[unrelated, complete, gap]) as lookup,
            patch.object(rec, "_fetch_letter", letter),
            patch.object(rec, "_upsert_raw_signal") as update,
            patch.object(rec, "_find_missing_wl_rows") as listing,
            patch.object(rec, "_default_sleep") as sleep,
            redirect_stdout(io.StringIO()),
        ):
            code = rec.main(["--ids", f"{gap['raw_signal_id']},{gap['document_id']}", "complete"])
        self.assertEqual(code, 0)
        lookup.assert_called_once_with("https://x.supabase.co", "k",
                                       ids=sorted([gap["raw_signal_id"], gap["document_id"], "complete"]))
        letter.assert_called_once_with(raw["url"])
        sleep.assert_called_once_with(FDA_WL_RECOVERY_DELAY_SECONDS)
        update.assert_not_called()
        listing.assert_not_called()

    def test_equal_body_is_written_when_violations_are_recovered(self):
        good = _live_record(_Resp(_LETTER_HTML))
        raw = json.loads(good["raw_json"])
        del raw["wl_violations"]
        gap = dict(good, raw_json=json.dumps(raw))
        update = mock.Mock(return_value=(200, [], ""))
        report, code = rec.run(
            base_url="https://x.supabase.co", service_key="k", dry_run=False,
            ids=[good["raw_signal_id"]], fetch_raw_signals=lambda *a, **k: [gap],
            fetch_letter=_letter_from_html(_LETTER_HTML), upsert_raw_signal=update, sleeper=mock.Mock(),
        )
        self.assertEqual((code, report.recovered, report.unresolved_ids), (0, 1, []))
        update.assert_called_once_with("https://x.supabase.co", "k", good, row=gap)

    def test_shrunk_body_is_not_written_and_remains_unresolved(self):
        good = _live_record(_Resp(_LETTER_HTML))
        raw = json.loads(good["raw_json"])
        del raw["wl_violations"]
        raw["wl_body_full"] += " A stored paragraph."
        gap = dict(good, raw_json=json.dumps(raw))
        update = mock.Mock(return_value=(200, [], ""))
        with redirect_stderr(io.StringIO()) as stderr:
            report, code = rec.run(
                base_url="https://x.supabase.co", service_key="k", dry_run=False,
                ids=[good["document_id"]], fetch_raw_signals=lambda *a, **k: [gap],
                fetch_letter=_letter_from_html(_LETTER_HTML), upsert_raw_signal=update, sleeper=mock.Mock(),
            )
        update.assert_not_called()
        self.assertEqual((code, report.body_shrunk, report.unresolved_ids), (1, 1, [good["document_id"]]))
        self.assertIn("::warning", stderr.getvalue())

    def test_bot_block_stops_letter_requests_and_reports_all_pending_ids(self):
        row = _live_record(_Resp(_LETTER_HTML))
        raw = json.loads(row["raw_json"])
        for key in _BODY_KEYS:
            raw.pop(key, None)
        first = dict(row, raw_json=json.dumps(raw))
        second = dict(first, raw_signal_id="rawsig-z", document_id="second")
        for blocked_at in ("listing", "letter"):
            with self.subTest(blocked_at=blocked_at), redirect_stderr(io.StringIO()):
                ids = [first["document_id"], "second"]
                if blocked_at == "listing":
                    ids.append("missing")
                letter = mock.Mock(return_value=("", "", rec.BOT_BLOCK_STATUS))
                finder = mock.Mock(side_effect=rec.FdaBotBlockError())
                update = mock.Mock()
                report, code = rec.run(
                    base_url="https://x.supabase.co", service_key="k", dry_run=False, ids=ids,
                    fetch_raw_signals=lambda *a, **k: [first, second], find_missing=finder,
                    fetch_letter=letter, upsert_raw_signal=update, sleeper=mock.Mock(),
                )
                self.assertEqual((code, report.bot_blocked, report.unresolved_ids), (1, True, sorted(ids)))
                if blocked_at == "listing":
                    letter.assert_not_called()
                else:
                    letter.assert_called_once()
                update.assert_not_called()

    def test_reconcile_alert_and_retry_of_a_missing_document(self):
        listed = backfill._wl_row_from_ajax(_WL_AJAX_ROW)
        doc_id = backfill._wl_document_id(listed)
        doc = sr.SourceDoc(doc_id, listed["wl_href"], listed["subject"], listed["date_iso"])
        outcome = sr.FetchOutcome(docs=[doc])
        store = {}

        def reconcile():
            return sr.reconcile_source(
                sr.SPEC_BY_KEY["wl"], outcome, run_date=date(2026, 11, 26),
                window=(date.fromisoformat(doc.published), date(2026, 11, 26)),
                collected={f"{ci.SOURCE_FDA_WL}::{i}" for i in store}, ledger={},
            )

        def insert(_base, _key, records, _errors):
            for record in records:
                store[record["document_id"]] = record
            return len(records)

        result = reconcile()
        self.assertEqual(sr.plan_issues([result])[0]["action"], "open")
        self.assertEqual([row["document_id"] for row in result.missed], [doc_id])
        recovered_letter = _letter_from_html(_LETTER_HTML)(doc.url)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(rec, "_resolve_credentials", return_value=("https://x.supabase.co", "k")),
            patch.object(rec, "_fetch_raw_signals", side_effect=lambda *a, **k: list(store.values())),
            patch.object(backfill, "_wl_listing_config", return_value={}),
            patch.object(backfill, "_wl_listing_page",
                         return_value={"data": [_WL_AJAX_ROW], "recordsFiltered": 1}) as page,
            patch.object(backfill, "_post_raw_signals", side_effect=insert) as post,
            patch.object(rec, "_fetch_letter", side_effect=[("", "", "fetch-fail:HTTP 503"),
                                                           recovered_letter]) as letter,
            patch.object(rec, "_default_sleep"),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()) as stderr,
        ):
            report = Path(tmp) / "reconcile.json"
            report.write_text(json.dumps({"sources": [{"key": "ema", "missed": ["unrelated"]},
                                                       result.as_dict()]}), encoding="utf-8")
            output = Path(tmp) / "recovery.json"
            args = ["--ids-json", str(report), "--report-path", str(output), "--apply"]
            self.assertEqual(rec.main(args), 1)
            self.assertIn("::warning", stderr.getvalue())
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["unresolved_ids"], [doc_id])
            self.assertEqual(store, {})
            self.assertEqual(rec.main(args), 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["unresolved_ids"], [])
            self.assertEqual(rec.main(args), 0)
        post.assert_called_once()
        self.assertEqual(page.call_count, 2)
        self.assertEqual(letter.call_args_list, [mock.call(doc.url)] * 2)
        raw = json.loads(store[doc_id]["raw_json"])
        self.assertEqual(raw["wl_body_full"], recovered_letter[1])
        self.assertGreater(len(raw["wl_violations"]), 0)
        self.assertEqual(sr.plan_issues([reconcile()])[0]["action"], "close")

    def test_json_incomplete_ids_and_empty_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ids.json"
            path.write_text(json.dumps({"missed": ["missing"], "incomplete": [
                {"document_id": "gap", "raw_signal_id": "rawsig-gap"},
            ]}), encoding="utf-8")
            self.assertEqual(rec._read_reconcile_ids(path), ["missing", "rawsig-gap", "gap"])
        lookup = mock.Mock()
        report, code = rec.run(
            base_url="https://x.supabase.co", service_key="k", dry_run=False,
            ids=[], fetch_raw_signals=lookup,
        )
        self.assertEqual((code, report.candidates, report.unresolved_ids), (0, 0, []))
        lookup.assert_not_called()


class Permanent403Test(unittest.TestCase):
    """영구 403 정책: 첫 403 관측일부터 14일 동안 본문을 못 받고 오늘도 403 이면 포기 표식."""

    _BLOCKED = staticmethod(lambda url: ("", "", "fetch-403"))

    def _row(self, status=None, collected_at="2026-10-01T21:00:00Z"):
        failed = _live_record(_Resp("", 403))
        raw = json.loads(failed["raw_json"])
        if status is None:
            raw.pop("wl_body_status")
        else:
            raw["wl_body_status"] = status
        return {"raw_signal_id": failed["raw_signal_id"], "document_id": failed["document_id"],
                "collected_at": collected_at, "raw_json": json.dumps(raw)}

    def _written_status(self, upsert):
        return json.loads(upsert.call_args.args[2]["raw_json"])["wl_body_status"]

    def test_first_403_without_marker_records_since_once(self):
        report, code, upsert = _run([self._row(None)], today=date(2026, 10, 28),
                                    fetch_letter=self._BLOCKED)
        self.assertEqual(self._written_status(upsert), "fetch-403:since=2026-10-28")
        self.assertEqual((report.blocked_403_marked, report.permanent_403, report.still_empty),
                         (1, 0, 1))
        self.assertEqual(code, 0)
        # 다음 날: 표식이 이미 같으니 쓰지 않는다.
        written = upsert.call_args.args[2]
        row = {"raw_signal_id": written["raw_signal_id"], "document_id": written["document_id"],
               "collected_at": written["collected_at"], "raw_json": written["raw_json"]}
        report2, _c, upsert2 = _run([row], today=date(2026, 10, 29), fetch_letter=self._BLOCKED)
        upsert2.assert_not_called()
        self.assertEqual(report2.still_empty, 1)

    def test_other_failure_reason_is_replaced_by_since_on_first_403(self):
        report, _code, upsert = _run([self._row("fetch-fail:503 Server Error")],
                                     today=date(2026, 10, 28), fetch_letter=self._BLOCKED)
        self.assertEqual(self._written_status(upsert), "fetch-403:since=2026-10-28")

    def test_day_13_keeps_retrying_day_14_gives_up(self):
        row = self._row("fetch-403:since=2026-10-01")
        report, _c, upsert = _run([row], today=date(2026, 10, 14), fetch_letter=self._BLOCKED)
        upsert.assert_not_called()
        self.assertEqual(report.permanent_403, 0)
        report, code, upsert = _run([row], today=date(2026, 10, 15), fetch_letter=self._BLOCKED)
        self.assertEqual(self._written_status(upsert), "fetch-403:permanent since=2026-10-01")
        self.assertEqual((report.permanent_403, report.permanent_403_docs),
                         (1, [row["document_id"]]))
        self.assertEqual(code, 0)

    def test_bare_live_403_counts_from_collected_at(self):
        row = self._row("fetch-403", collected_at="2026-10-01T21:00:00Z")
        _r, _c, upsert = _run([row], today=date(2026, 10, 15), fetch_letter=self._BLOCKED)
        self.assertEqual(self._written_status(upsert), "fetch-403:permanent since=2026-10-01")

    def test_transient_failure_never_advances_to_permanent(self):
        row = self._row("fetch-403:since=2026-09-01")
        report, _c, upsert = _run([row], today=date(2026, 10, 28),
                                  fetch_letter=lambda url: ("", "", "fetch-fail:503 Server Error"))
        upsert.assert_not_called()
        self.assertEqual((report.still_empty, report.permanent_403), (1, 0))

    def test_permanent_row_is_skipped_daily_but_retried_by_doc_id(self):
        row = self._row("fetch-403:permanent since=2026-09-01")
        fetch = mock.MagicMock(return_value=("", "", "fetch-403"))
        report, _c, _u = _run([row], today=date(2026, 10, 28), fetch_letter=fetch)
        fetch.assert_not_called()
        self.assertEqual(report.skipped_definitive, 1)
        report, _c, upsert = _run([row], today=date(2026, 10, 28),
                                  fetch_letter=_letter_from_html(_LETTER_HTML),
                                  doc_ids=[row["document_id"]])
        self.assertEqual(report.recovered, 1)
        self.assertNotIn("wl_body_status", json.loads(upsert.call_args.args[2]["raw_json"]))

    def test_marker_keeps_fetch_403_reason_label_downstream(self):
        import card_scaffold
        for status in ("fetch-403:since=2026-10-01", "fetch-403:permanent since=2026-10-01"):
            with self.subTest(status=status):
                self.assertEqual(card_scaffold._absent_reason({"wl_body_status": status}),
                                 card_scaffold._ABSENT_REASON_LABELS["fetch-403"])


if __name__ == "__main__":
    unittest.main()
