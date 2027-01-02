#!/usr/bin/env python3
"""FIND-1 M9b unattended CI apply service tests.

All HTTP is mocked via `findings_translate_apply_service.requests.get` and
`...requests.patch` -- no real network access, no real Supabase project.
These tests only exercise the pure orchestration/transport contract: outbox
file discovery/parsing, the read-before-write request shape (GET the live
finding_text by primary key, compare it in-process, PATCH by primary key),
matched-0/1/N accounting, retry-on-5xx, service-key secrecy, dry-run (no HTTP
calls), missing outbox dir, missing credentials, and idempotent re-processing
of the same file.

Regression note (2026-07-23): finding_text is NEVER placed in a request URL
(it can be 30k chars and blew past the Supabase edge's ~32 KB URL limit ->
HTTP 400 -> red run + untranslated findings). test_single_item_success and
test_no_request_url_carries_finding_text pin that contract.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import findings_translate_apply_service as svc


_BASE_URL = "https://example.supabase.co"
_SERVICE_KEY = "service-role-secret-token"


class _FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = [] if payload is None else payload

    def json(self):
        return self._payload


def _outbox_item(i: int, *, finding_text_ko: str | None = None) -> dict:
    return {
        "finding_id": f"f-{i:03d}",
        "finding_text": f"Observation number {i}: batch record.",
        "finding_text_ko": finding_text_ko or f"관찰사항 {i} 국문 번역.",
        "translation_method": "llm_assisted",
    }


def _live_text_for(finding_id_param: str) -> str:
    """Reconstruct the outbox finding_text for an "eq.f-00N" finding_id param,
    so a fake GET can return a row that byte-matches the outbox item."""
    i = int(finding_id_param.rsplit("-", 1)[1])
    return f"Observation number {i}: batch record."


def _fake_get_matching(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
    """Default fake GET: the live row exists and still matches the outbox text,
    so the subsequent PATCH proceeds."""
    return _FakeResponse(200, [{"finding_text": _live_text_for(params["finding_id"])}])


def _patch_get(**kwargs):
    return mock.patch("findings_translate_apply_service.requests.get", **kwargs)


def _patch_patch(**kwargs):
    return mock.patch("findings_translate_apply_service.requests.patch", **kwargs)


def _write_outbox_file(directory: str, name: str, items: list[dict]) -> str:
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False)
    return path


class OutboxDiscoveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_missing_outbox_dir_is_zero_files_not_an_error(self) -> None:
        missing_dir = os.path.join(self._tmp.name, "does-not-exist")
        with _patch_get() as get, _patch_patch() as patch:
            report = svc.apply_outbox(missing_dir, _BASE_URL, _SERVICE_KEY)
        get.assert_not_called()
        patch.assert_not_called()
        self.assertEqual(report["files_scanned"], 0)
        self.assertEqual(report["items_total"], 0)
        self.assertEqual(report["items_errored"], 0)

    def test_files_processed_newest_first(self) -> None:
        # Date-prefixed names sort lexicographically by date; the newest batch
        # must be applied first so it beats the CI timeout even if stale
        # already-applied batches accumulate (2026-07-13 starvation incident).
        _write_outbox_file(self._tmp.name, "2026-07-14-batch.json", [_outbox_item(1)])
        _write_outbox_file(self._tmp.name, "2026-07-15-batch.json", [_outbox_item(2)])

        patched_ids: list[str] = []

        def _fake_patch(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
            patched_ids.append(params["finding_id"])
            return _FakeResponse(200, [{"finding_id": params["finding_id"]}])

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(side_effect=_fake_patch):
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(report["files_scanned"], 2)
        self.assertEqual(patched_ids, ["eq.f-002", "eq.f-001"])  # 07-15 before 07-14


class ApplySuccessTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_single_item_success(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(side_effect=_fake_get_matching) as get, _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        # 1) The live row is fetched by primary key with a minimal projection.
        self.assertEqual(get.call_count, 1)
        _, gkwargs = get.call_args
        self.assertEqual(gkwargs["params"]["finding_id"], "eq.f-001")
        self.assertEqual(gkwargs["params"]["select"], "finding_text,finding_text_ko,translation_method")
        self.assertNotIn("finding_text", gkwargs["params"])  # never a URL predicate
        self.assertEqual(gkwargs["headers"]["apikey"], _SERVICE_KEY)
        self.assertEqual(gkwargs["headers"]["Authorization"], f"Bearer {_SERVICE_KEY}")

        # 2) The write is keyed on primary key only -- finding_text is compared
        #    in-process, never sent in the PATCH URL.
        self.assertEqual(patch.call_count, 1)
        _, kwargs = patch.call_args
        # 11-26: 응답은 id 만 돌려받는다(행 전체의 최대 3만 자 원문을 되받지 않게).
        self.assertEqual(kwargs["params"], {"finding_id": "eq.f-001", "select": "finding_id"})
        self.assertNotIn("finding_text", kwargs["params"])
        self.assertEqual(kwargs["json"]["finding_text_ko"], "관찰사항 1 국문 번역.")
        self.assertEqual(kwargs["json"]["translation_method"], "llm_assisted")
        self.assertEqual(kwargs["headers"]["apikey"], _SERVICE_KEY)
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {_SERVICE_KEY}")
        self.assertEqual(kwargs["headers"]["Prefer"], "return=representation")
        self.assertEqual(kwargs["timeout"], 15)

        self.assertEqual(report["mode"], "apply")
        self.assertEqual(report["files_scanned"], 1)
        self.assertEqual(report["items_total"], 1)
        self.assertEqual(report["items_succeeded"], 1)
        self.assertEqual(report["items_matched_zero"], 0)
        self.assertEqual(report["items_errored"], 0)
        self.assertEqual(report["errors"], [])

        # No file mutation: the outbox file is left exactly in place.
        self.assertTrue(os.path.exists(os.path.join(self._tmp.name, "batch1.json")))

    def test_no_request_url_carries_finding_text(self) -> None:
        """Regression guard for the 2026-07-23 URL-length failure: even a
        30k-char finding_text must never appear in any GET or PATCH `params`
        (it would blow past the ~32 KB edge URL limit -> HTTP 400)."""
        huge = "x" * 30000
        item = {
            "finding_id": "f-huge",
            "finding_text": huge,
            "finding_text_ko": "국문",
            "translation_method": "llm_assisted",
        }
        _write_outbox_file(self._tmp.name, "batch1.json", [item])

        def _fake_get(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
            return _FakeResponse(200, [{"finding_text": huge}])

        with _patch_get(side_effect=_fake_get) as get, _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-huge"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        for call in list(get.call_args_list) + list(patch.call_args_list):
            params_blob = json.dumps(call.kwargs.get("params", {}))
            self.assertNotIn(huge, params_blob)
            self.assertLess(len(params_blob), 200)  # only short finding_id/select keys
        self.assertEqual(report["items_succeeded"], 1)
        self.assertEqual(report["items_errored"], 0)

    def test_multiple_files_multiple_items(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1), _outbox_item(2)])
        _write_outbox_file(self._tmp.name, "batch2.json", [_outbox_item(3)])

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "any"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(patch.call_count, 3)
        self.assertEqual(report["files_scanned"], 2)
        self.assertEqual(report["items_total"], 3)
        self.assertEqual(report["items_succeeded"], 3)


class MatchedZeroTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_absent_row_is_matched_zero_and_no_patch(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(return_value=_FakeResponse(200, [])) as get, _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        get.assert_called_once()
        patch.assert_not_called()  # nothing to write -- no live row
        self.assertEqual(report["items_matched_zero"], 1)
        self.assertEqual(report["items_succeeded"], 0)
        self.assertEqual(report["items_errored"], 0)
        self.assertEqual(report["errors"], [])

    def test_source_text_changed_is_matched_zero_and_no_patch(self) -> None:
        """The live row exists but its finding_text no longer byte-matches the
        outbox item (source changed since the batch was built) -- a TOCTOU-safe
        no-op, counted as matched_zero, with no PATCH issued."""
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(
            return_value=_FakeResponse(200, [{"finding_text": "totally different live text"}])
        ), _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        patch.assert_not_called()
        self.assertEqual(report["items_matched_zero"], 1)
        self.assertEqual(report["items_errored"], 0)

    def test_patch_matches_zero_after_toctou_delete_is_matched_zero(self) -> None:
        """The GET saw a matching row, but between GET and PATCH the row was
        removed/changed so the PATCH updates zero rows -- still a no-op, not an
        error."""
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(200, [])
        ):
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(report["items_matched_zero"], 1)
        self.assertEqual(report["items_errored"], 0)

    def test_multiple_live_rows_matched_is_an_error(self) -> None:
        """finding_id is the primary key so this cannot happen in production,
        but the anomaly guard must still flag >1 matching live rows rather than
        over-write."""
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        text = "Observation number 1: batch record."

        with _patch_get(
            return_value=_FakeResponse(200, [{"finding_text": text}, {"finding_text": text}])
        ), _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        patch.assert_not_called()  # never write when the key is ambiguous
        self.assertEqual(report["items_errored"], 1)
        self.assertEqual(report["items_succeeded"], 0)
        self.assertTrue(any("matched 2" in e for e in report["errors"]))


class HttpErrorTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_get_http_error_counted_and_file_left_in_place(self) -> None:
        path = _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        before = Path(path).read_bytes()

        with _patch_get(return_value=_FakeResponse(403)), _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        patch.assert_not_called()  # a failed GET short-circuits before any write
        self.assertEqual(report["items_errored"], 1)
        self.assertEqual(report["items_succeeded"], 0)
        self.assertTrue(any("GET failed (http_403)" in e for e in report["errors"]))
        self.assertEqual(Path(path).read_bytes(), before)

    def test_patch_http_error_counted_and_file_left_in_place(self) -> None:
        path = _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        before = Path(path).read_bytes()

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(403)
        ):
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(report["items_errored"], 1)
        self.assertTrue(any("PATCH failed (http_403)" in e for e in report["errors"]))
        self.assertEqual(Path(path).read_bytes(), before)

    def test_get_5xx_retries_once_then_succeeds(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(
            side_effect=[_FakeResponse(503), _FakeResponse(200, [{"finding_text": _live_text_for("eq.f-001")}])]
        ) as get, _patch_patch(return_value=_FakeResponse(200, [{"finding_id": "f-001"}])):
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(get.call_count, 2)
        self.assertEqual(report["items_succeeded"], 1)
        self.assertEqual(report["items_errored"], 0)

    def test_patch_5xx_retries_once_then_succeeds(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            side_effect=[_FakeResponse(503), _FakeResponse(200, [{"finding_id": "f-001"}])]
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(patch.call_count, 2)
        self.assertEqual(report["items_succeeded"], 1)
        self.assertEqual(report["items_errored"], 0)

    def test_patch_5xx_exhausted_is_an_error(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            side_effect=[_FakeResponse(503), _FakeResponse(503)]
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(patch.call_count, 2)
        self.assertEqual(report["items_errored"], 1)
        self.assertTrue(any("http_503" in e for e in report["errors"]))

    def test_invalid_json_file_counted_as_error_and_left_in_place(self) -> None:
        path = os.path.join(self._tmp.name, "broken.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{not valid json")

        with _patch_get() as get, _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        get.assert_not_called()
        patch.assert_not_called()
        self.assertEqual(report["files_scanned"], 1)
        self.assertEqual(report["items_errored"], 1)
        self.assertTrue(os.path.exists(path))


class ServiceKeySecrecyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_service_key_never_appears_in_report_on_error(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(500)
        ):
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        report_text = json.dumps(report)
        self.assertNotIn(_SERVICE_KEY, report_text)

    def test_service_key_never_appears_in_exception_path(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        import requests as _requests

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            side_effect=_requests.exceptions.ConnectionError(f"key={_SERVICE_KEY} leaked")
        ):
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        report_text = json.dumps(report)
        self.assertNotIn(_SERVICE_KEY, report_text)
        self.assertTrue(any("ConnectionError" in e for e in report["errors"]))

    def test_service_key_never_leaks_from_get_exception(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        import requests as _requests

        with _patch_get(
            side_effect=_requests.exceptions.ConnectionError(f"key={_SERVICE_KEY} leaked")
        ), _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        patch.assert_not_called()
        self.assertNotIn(_SERVICE_KEY, json.dumps(report))
        self.assertTrue(any("GET failed (ConnectionError)" in e for e in report["errors"]))


class DryRunTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_dry_run_reads_files_but_issues_no_http_calls(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1), _outbox_item(2)])

        with _patch_get() as get, _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY, dry_run=True)

        get.assert_not_called()
        patch.assert_not_called()
        self.assertEqual(report["mode"], "dry_run")
        self.assertEqual(report["files_scanned"], 1)
        self.assertEqual(report["items_total"], 2)
        self.assertEqual(report["items_succeeded"], 2)


class IdempotentReplayTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_processing_the_same_file_twice_is_safe(self) -> None:
        """Files are never moved/deleted, so a second CI run over an unchanged
        outbox directory must behave the same way as the first -- this is the
        whole idempotency argument for leaving outbox files in place. The live
        finding_text is untouched by the PATCH (only finding_text_ko changes),
        so the GET still matches and the row is simply re-PATCHed to the same
        value on the second run."""
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ):
            first = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(first["items_succeeded"], 1)
        self.assertTrue(os.path.exists(os.path.join(self._tmp.name, "batch1.json")))

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            second = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        self.assertEqual(patch.call_count, 1)
        self.assertEqual(second["items_succeeded"], 1)
        self.assertEqual(second["items_errored"], 0)

    def test_processing_the_same_file_twice_after_source_row_removed(self) -> None:
        """Models the other steady state: the underlying finding_text no longer
        matches live data (row content changed upstream) -- the in-process
        comparison then fails on every subsequent run, reported as matched_zero,
        not an error, forever (until the outbox file eventually rolls off, which
        this module deliberately does not manage)."""
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(return_value=_FakeResponse(200, [])), _patch_patch() as patch:
            first = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
            second = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)

        patch.assert_not_called()
        self.assertEqual(first["items_matched_zero"], 1)
        self.assertEqual(second["items_matched_zero"], 1)
        self.assertEqual(first["items_errored"], 0)
        self.assertEqual(second["items_errored"], 0)


class SkipUnchangedTest(unittest.TestCase):
    """[DB 용량 3단계 · 2026-11-20] 라이브가 이미 같은 국문·방식이면 PATCH 를 보내지 않는다.

    뮤테이션: _apply_one_finding 의 unchanged 분기를 지우면 test_same_values_send_no_patch 가 깨진다.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _get_live(self, ko: str, method: str = "llm_assisted"):
        def _fake(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
            return _FakeResponse(200, [{"finding_text": _live_text_for(params["finding_id"]),
                                        "finding_text_ko": ko, "translation_method": method}])
        return _fake

    def test_same_values_send_no_patch(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        with _patch_get(side_effect=self._get_live("관찰사항 1 국문 번역.")), _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        patch.assert_not_called()
        self.assertEqual(report["items_unchanged"], 1)
        self.assertEqual(report["items_succeeded"], 0)
        self.assertEqual(report["items_errored"], 0)

    def test_different_ko_still_patches(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        with _patch_get(side_effect=self._get_live("옛 번역")), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        self.assertEqual(patch.call_count, 1)
        self.assertEqual(report["items_succeeded"], 1)
        self.assertEqual(report["items_unchanged"], 0)

    def test_different_method_still_patches(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        with _patch_get(side_effect=self._get_live("관찰사항 1 국문 번역.", "machine")), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        self.assertEqual(patch.call_count, 1)
        self.assertEqual(report["items_succeeded"], 1)

    def test_null_live_ko_vs_item_patches(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        def _fake(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
            return _FakeResponse(200, [{"finding_text": _live_text_for(params["finding_id"]),
                                        "finding_text_ko": None, "translation_method": None}])
        with _patch_get(side_effect=_fake), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        self.assertEqual(patch.call_count, 1)
        self.assertEqual(report["items_succeeded"], 1)


class ExpectedKoMd5Test(unittest.TestCase):
    """[국문 대조 · 2026-12-23] outbox 행의 선택 칸 expected_ko_md5 — 라이브 국문이 준비 때와 다르면 그 행을 쓰지 않는다.

    뮤테이션: _apply_one_finding 의 expected_ko_md5 비교를 지우면 test_mismatch_skips_and_fails 가 깨진다.
    칸이 없으면 종전 동작(test_without_field_is_unchanged_behavior)이고 일일 번역은 영향이 없다.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _get_live(self, ko):
        def _fake(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
            return _FakeResponse(200, [{"finding_text": _live_text_for(params["finding_id"]),
                                        "finding_text_ko": ko, "translation_method": "llm_assisted"}])
        return _fake

    def _item(self, md5):
        it = _outbox_item(1)
        if md5 is not None:
            it["expected_ko_md5"] = md5
        return it

    def test_match_applies(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [self._item(svc._md5_text("옛 국문"))])
        with _patch_get(side_effect=self._get_live("옛 국문")), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        self.assertEqual(patch.call_count, 1)
        self.assertEqual(report["items_succeeded"], 1)
        self.assertEqual(report["items_ko_changed"], 0)
        self.assertEqual(report["errors"], [])

    def test_mismatch_skips_and_fails(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [self._item(svc._md5_text("준비 때 국문"))])
        with _patch_get(side_effect=self._get_live("그 사이 바뀐 국문")), _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        patch.assert_not_called()
        self.assertEqual(report["items_ko_changed"], 1)
        self.assertEqual(report["items_succeeded"], 0)
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("f-001", report["errors"][0])
        self.assertIn("changed since the batch was prepared", report["errors"][0])

    def test_without_field_is_unchanged_behavior(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [self._item(None)])
        with _patch_get(side_effect=self._get_live("아무 국문")), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        self.assertEqual(patch.call_count, 1)
        self.assertEqual(report["items_succeeded"], 1)
        self.assertEqual(report["items_ko_changed"], 0)

    def test_empty_live_ko_first_translation_with_empty_md5(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [self._item(svc._md5_text(""))])
        with _patch_get(side_effect=self._get_live(None)), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        self.assertEqual(patch.call_count, 1)
        self.assertEqual(report["items_succeeded"], 1)

    def test_already_applied_rerun_is_unchanged_not_false_alarm(self) -> None:
        # 이미 이 묶음이 반영된 라이브(국문=새 국문)는 expected(옛 국문 md5)와 달라도 unchanged 로 끝난다.
        _write_outbox_file(self._tmp.name, "b.json", [self._item(svc._md5_text("옛 국문"))])
        with _patch_get(side_effect=self._get_live("관찰사항 1 국문 번역.")), _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        patch.assert_not_called()
        self.assertEqual(report["items_unchanged"], 1)
        self.assertEqual(report["items_ko_changed"], 0)
        self.assertEqual(report["errors"], [])

    def test_malformed_md5_is_error_and_sends_nothing(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [self._item("not-a-md5")])
        with _patch_get(side_effect=self._get_live("x")) as get, _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY)
        patch.assert_not_called()
        get.assert_not_called()
        self.assertEqual(report["items_errored"], 1)

    def test_batch_lookup_path_also_checks(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [self._item(svc._md5_text("준비 때 국문"))])
        def _bget(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
            return _FakeResponse(200, [{"finding_id": "f-001", "finding_text": _live_text_for("eq.f-001"),
                                        "finding_text_ko": "바뀐 국문", "translation_method": "llm_assisted"}])
        with _patch_get(side_effect=_bget), _patch_patch() as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY, batch_size=50)
        patch.assert_not_called()
        self.assertEqual(report["items_ko_changed"], 1)
        self.assertEqual(len(report["errors"]), 1)


class SupersededByNewerFileTest(unittest.TestCase):
    """[옛 파일이 새 국문을 되돌리는 일 막기 · 2026-12-23] 같은 finding_id 가 더 새 파일(이름 역순으로 먼저 처리)에
    이미 나왔으면 옛 파일의 그 행은 쓰지 않는다. 새 행의 결과가 무엇이든 마찬가지.

    뮤테이션: apply_outbox 의 seen_in_newer 판정을 지우면 test_old_file_never_overwrites_newer 가 깨진다.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = {"f-001": "라이브 국문 1", "f-002": "라이브 국문 2"}
        self.writes: list[tuple[str, str]] = []

    def _get(self, url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
        fid = params["finding_id"]
        if fid.startswith("in.("):
            ids = [x.strip('"') for x in fid[4:-1].split(",")]
            rows = [{"finding_id": i, "finding_text": _live_text_for(f"eq.{i}"), "finding_text_ko": self.store[i],
                     "translation_method": "llm_assisted"} for i in ids if i in self.store]
            return _FakeResponse(200, rows)
        i = fid[3:]
        if i not in self.store:
            return _FakeResponse(200, [])
        return _FakeResponse(200, [{"finding_text": _live_text_for(fid), "finding_text_ko": self.store[i],
                                    "translation_method": "llm_assisted"}])

    def _patch(self, url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
        i = params["finding_id"][3:]
        self.store[i] = json["finding_text_ko"]
        self.writes.append((i, json["finding_text_ko"]))
        return _FakeResponse(200, [{"finding_id": i}])

    def _run(self, **kw):
        with _patch_get(side_effect=self._get), _patch_patch(side_effect=self._patch):
            return svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY, **kw)

    def _item(self, i, ko, md5=None):
        it = _outbox_item(i, finding_text_ko=ko)
        if md5:
            it["expected_ko_md5"] = md5
        return it

    def test_old_file_never_overwrites_newer(self) -> None:
        _write_outbox_file(self._tmp.name, "2026-12-23-a-old.json", [self._item(1, "옛 묶음 국문 1"), self._item(2, "옛 묶음 국문 2")])
        _write_outbox_file(self._tmp.name, "2026-12-23-b-new.json", [self._item(1, "새 묶음 국문 1")])
        report = self._run()
        self.assertEqual(self.store["f-001"], "새 묶음 국문 1")          # 되돌리지 않음
        self.assertEqual(self.store["f-002"], "옛 묶음 국문 2")          # 겹치지 않는 옛 행은 종전대로
        self.assertEqual([w for w in self.writes if w[0] == "f-001"], [("f-001", "새 묶음 국문 1")])  # 한 번만 씀
        self.assertEqual(report["items_superseded_by_newer"], 1)
        self.assertEqual(report["items_errored"], 0)
        self.assertEqual(report["errors"], [])

    def test_old_row_skipped_even_when_newer_row_is_ko_changed(self) -> None:
        wrong = svc._md5_text("준비 때와 다른 국문")
        _write_outbox_file(self._tmp.name, "2026-12-23-a-old.json", [self._item(1, "옛 묶음 국문 1")])
        _write_outbox_file(self._tmp.name, "2026-12-23-b-new.json", [self._item(1, "새 묶음 국문 1", wrong)])
        report = self._run()
        self.assertEqual(self.store["f-001"], "라이브 국문 1")          # 새 행은 ko_changed 로 안 쓰고, 옛 행도 안 씀
        self.assertEqual(self.writes, [])
        self.assertEqual(report["items_ko_changed"], 1)
        self.assertEqual(report["items_superseded_by_newer"], 1)

    def test_old_row_skipped_when_newer_row_is_unchanged_or_matched_zero(self) -> None:
        self.store["f-001"] = "새 묶음 국문 1"                          # 새 행은 이미 반영(unchanged)
        _write_outbox_file(self._tmp.name, "2026-12-23-a-old.json", [self._item(1, "옛 묶음 국문 1"), self._item(3, "없는 행")])
        _write_outbox_file(self._tmp.name, "2026-12-23-b-new.json", [self._item(1, "새 묶음 국문 1"), self._item(3, "없는 행 새")])
        report = self._run()
        self.assertEqual(self.store["f-001"], "새 묶음 국문 1")
        self.assertEqual(self.writes, [])
        self.assertEqual(report["items_unchanged"], 1)
        self.assertEqual(report["items_matched_zero"], 1)               # f-003 은 라이브에 없음
        self.assertEqual(report["items_superseded_by_newer"], 2)

    def test_batch_lookup_path_same(self) -> None:
        _write_outbox_file(self._tmp.name, "2026-12-23-a-old.json", [self._item(1, "옛 묶음 국문 1"), self._item(2, "옛 묶음 국문 2")])
        _write_outbox_file(self._tmp.name, "2026-12-23-b-new.json", [self._item(1, "새 묶음 국문 1")])
        report = self._run(batch_size=50)
        self.assertEqual(self.store["f-001"], "새 묶음 국문 1")
        self.assertEqual(self.store["f-002"], "옛 묶음 국문 2")
        self.assertEqual(report["items_superseded_by_newer"], 1)

    def test_time_budget_stop_never_lets_old_file_run_first(self) -> None:
        _write_outbox_file(self._tmp.name, "2026-12-23-a-old.json", [self._item(1, "옛 묶음 국문 1")])
        _write_outbox_file(self._tmp.name, "2026-12-23-b-new.json", [self._item(1, "새 묶음 국문 1"), self._item(2, "새 묶음 국문 2")])
        ticks = iter([0, 0, 0, 999, 999, 999, 999, 999])
        report = self._run(time_budget_seconds=10, clock=lambda: next(ticks, 999))
        self.assertTrue(report["incomplete"])
        self.assertNotIn(("f-001", "옛 묶음 국문 1"), self.writes)       # 옛 파일은 새 파일 뒤에만 처리
        self.assertEqual(self.store["f-001"], "새 묶음 국문 1")

    def test_same_id_twice_in_one_file_with_different_content_is_error_and_unwritten(self) -> None:
        _write_outbox_file(self._tmp.name, "2026-12-23-a.json", [self._item(1, "첫째"), self._item(1, "둘째"), self._item(2, "정상 2")])
        report = self._run()
        self.assertEqual(self.store["f-001"], "라이브 국문 1")
        self.assertEqual(self.store["f-002"], "정상 2")
        self.assertEqual(report["items_errored"], 2)
        self.assertEqual(len(report["errors"]), 2)
        self.assertIn("more than once", report["errors"][0])

    def test_same_id_twice_with_identical_content_is_not_a_conflict(self) -> None:
        _write_outbox_file(self._tmp.name, "2026-12-23-a.json", [self._item(1, "같은 값 1"), self._item(1, "같은 값 1")])
        report = self._run()
        self.assertEqual(self.store["f-001"], "같은 값 1")
        self.assertEqual(report["items_errored"], 0)
        self.assertEqual(report["items_succeeded"], 1)
        self.assertEqual(report["items_unchanged"], 1)

    def test_restore_item_alone_is_not_flagged(self) -> None:
        self.assertEqual(svc._in_file_conflicting_ids([
            {"finding_id": "f-001", "finding_text": "a", "finding_text_ko": "b", "translation_method": "m",
             "kind": "restore", "finding_text_old_md5": "0" * 32}]), set())


class LogLinesTest(unittest.TestCase):
    def test_summary_carries_ids_and_rule_names_only(self):
        report = {"items_succeeded": 2, "items_unchanged": 1, "items_ko_wording_held": 2, "items_ko_changed": 1,
                  "incomplete": False, "errors": [
                      "a.json: finding_id=f1 ko wording held (ko_source_check: paren (SECRET WORD); "
                      "term:capa (본문조각)) — skipped, not written",
                      f"a.json: finding_id=f2 ko wording held ({svc.ko_wording_guard.DEMAND_LOST}) — skipped, not written",
                      "a.json: finding_id=f3 live finding_text_ko changed since the batch was prepared (x) — skipped, not written"]}
        lines = svc.log_lines(report)
        self.assertEqual(lines[0], "합계: 적용 2 · 그대로 1 · held 3 · errors 3 · incomplete False")
        self.assertEqual(lines[1], "f1 paren term:capa")
        self.assertEqual(lines[2], f"f2 {svc.ko_wording_guard.DEMAND_LOST}")
        self.assertEqual(lines[3], "f3 ko_changed")
        self.assertNotIn("SECRET", "".join(lines))


class CredentialsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_missing_credentials_cli_exits_2(self) -> None:
        with _patch_get() as get, _patch_patch() as patch:
            with mock.patch.dict(os.environ):
                os.environ.pop("SUPABASE_URL", None)
                os.environ.pop("SUPABASE_SERVICE_ROLE_KEY", None)
                rc = svc.main(["--outbox-dir", self._tmp.name])
        self.assertEqual(rc, 2)
        get.assert_not_called()
        patch.assert_not_called()

    def test_non_https_url_yields_error_in_report_not_exception(self) -> None:
        report = svc.apply_outbox(self._tmp.name, "http://example.supabase.co", _SERVICE_KEY)
        self.assertTrue(any("https://" in e for e in report["errors"]))

    def test_cli_missing_outbox_dir_exits_0(self) -> None:
        missing_dir = os.path.join(self._tmp.name, "does-not-exist")
        out = os.path.join(self._tmp.name, "report.json")
        with _patch_get() as get, _patch_patch() as patch:
            rc = svc.main(
                [
                    "--outbox-dir", missing_dir,
                    "--supabase-url", _BASE_URL,
                    "--service-role-key", _SERVICE_KEY,
                    "--output", out,
                ]
            )
        self.assertEqual(rc, 0)
        get.assert_not_called()
        patch.assert_not_called()
        with open(out, encoding="utf-8") as f:
            report = json.load(f)
        self.assertEqual(report["files_scanned"], 0)

    def test_cli_items_errored_exits_1(self) -> None:
        """FIND-1 M13b: items_errored>0 must surface as a red (exit 1) CI run --
        retry semantics are unchanged (the outbox file is left in place either
        way), but a silently-green run on partial failure is no longer
        acceptable."""
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        out = os.path.join(self._tmp.name, "report.json")

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(500)
        ):
            rc = svc.main(
                [
                    "--outbox-dir", self._tmp.name,
                    "--supabase-url", _BASE_URL,
                    "--service-role-key", _SERVICE_KEY,
                    "--output", out,
                ]
            )

        self.assertEqual(rc, 1)
        with open(out, encoding="utf-8") as f:
            report = json.load(f)
        self.assertEqual(report["items_errored"], 1)

    def test_cli_items_succeeded_exits_0(self) -> None:
        """items_errored == 0 (all applies succeeded) must still exit 0."""
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        out = os.path.join(self._tmp.name, "report.json")

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ):
            rc = svc.main(
                [
                    "--outbox-dir", self._tmp.name,
                    "--supabase-url", _BASE_URL,
                    "--service-role-key", _SERVICE_KEY,
                    "--output", out,
                ]
            )

        self.assertEqual(rc, 0)
        with open(out, encoding="utf-8") as f:
            report = json.load(f)
        self.assertEqual(report["items_errored"], 0)

    def test_cli_empty_outbox_exits_0_not_an_error(self) -> None:
        """An outbox directory with zero items (nothing queued this week) is a
        normal steady state, not an error -- it must keep exiting 0 even though
        the M13b policy change gates on report["errors"]."""
        empty_dir = os.path.join(self._tmp.name, "empty-outbox")
        os.makedirs(empty_dir, exist_ok=True)
        out = os.path.join(self._tmp.name, "report.json")

        with _patch_get() as get, _patch_patch() as patch:
            rc = svc.main(
                [
                    "--outbox-dir", empty_dir,
                    "--supabase-url", _BASE_URL,
                    "--service-role-key", _SERVICE_KEY,
                    "--output", out,
                ]
            )

        self.assertEqual(rc, 0)
        get.assert_not_called()
        patch.assert_not_called()
        with open(out, encoding="utf-8") as f:
            report = json.load(f)
        self.assertEqual(report["items_total"], 0)
        self.assertEqual(report["errors"], [])

    def test_cli_items_errored_report_printed_to_stdout_on_exit_1(self) -> None:
        """report JSON must still be printed to stdout (no --output given) on
        the exit-1 (red) path, so CI logs / step summaries can capture it even
        though the run is failing."""
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(500)
        ):
            with mock.patch("builtins.print") as mock_print:
                rc = svc.main(
                    [
                        "--outbox-dir", self._tmp.name,
                        "--supabase-url", _BASE_URL,
                        "--service-role-key", _SERVICE_KEY,
                    ]
                )

        self.assertEqual(rc, 1)
        printed_text = "\n".join(str(call.args[0]) for call in mock_print.call_args_list)
        printed_report = json.loads(printed_text)
        self.assertEqual(printed_report["items_errored"], 1)

    def test_cli_env_fallback_credentials(self) -> None:
        _write_outbox_file(self._tmp.name, "batch1.json", [_outbox_item(1)])
        out = os.path.join(self._tmp.name, "report.json")

        with _patch_get(side_effect=_fake_get_matching), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])
        ) as patch:
            with mock.patch.dict(
                os.environ,
                {"SUPABASE_URL": _BASE_URL, "SUPABASE_SERVICE_ROLE_KEY": _SERVICE_KEY},
            ):
                rc = svc.main(["--outbox-dir", self._tmp.name, "--output", out])

        self.assertEqual(rc, 0)
        self.assertEqual(patch.call_args.kwargs["headers"]["apikey"], _SERVICE_KEY)


def _fake_batch_get(already_ko: set[str] | None = None):
    """묶음 GET 가짜 — `in.("f-001","f-002",…)` 를 풀어 각 id 의 라이브 행을 돌려준다.
    already_ko 에 든 id 는 이미 같은 번역이 들어간 행(→ PATCH 안 보냄)."""
    already_ko = already_ko or set()

    def _get(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
        raw = params["finding_id"]
        assert raw.startswith("in.("), raw
        ids = [v.strip('"') for v in raw[4:-1].split(",")]
        rows = []
        for fid in ids:
            i = int(fid.rsplit("-", 1)[1])
            row = {"finding_id": fid, "finding_text": f"Observation number {i}: batch record."}
            if fid in already_ko:
                row.update({"finding_text_ko": f"관찰사항 {i} 국문 번역.", "translation_method": "llm_assisted"})
            rows.append(row)
        return _FakeResponse(200, rows)
    return _get


class BatchLookupAndBudget1126Test(unittest.TestCase):
    """★11-26: M9b 가 outbox 1,624항목을 항목마다 GET 해 timeout-minutes 10 에 잘렸다(cancelled, 보고서 없음).
    묶음 조회로 GET 수를 줄이고, 시간 예산을 넘기 전에 멈춰 적색으로 남은 수를 알린다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_batch_lookup_sends_one_get_per_chunk_and_patches_only_new(self) -> None:
        items = [_outbox_item(i) for i in range(1, 121)]          # 120 → 50·50·20 = GET 3번
        _write_outbox_file(self._tmp.name, "2026-11-26-batch.json", items)
        already = {f"f-{i:03d}" for i in range(1, 101)}            # 100건은 이미 반영
        with _patch_get(side_effect=_fake_batch_get(already)) as get, _patch_patch(
            side_effect=lambda url, params=None, json=None, headers=None, timeout=None:  # noqa: A002
                _FakeResponse(200, [{"finding_id": params["finding_id"][3:]}])
        ) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY, batch_size=50)
        self.assertEqual(get.call_count, 3)
        self.assertEqual(report["lookup_requests"], 3)
        self.assertEqual(patch.call_count, 20)
        self.assertEqual((report["items_unchanged"], report["items_succeeded"]), (100, 20))
        self.assertEqual(report["errors"], [])
        self.assertFalse(report["incomplete"])
        for call in get.call_args_list:
            self.assertNotIn("finding_text", call.kwargs["params"])    # 원문은 URL 에 싣지 않는다

    def test_batch_lookup_missing_row_is_matched_zero(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [_outbox_item(1), _outbox_item(2)])

        def _get(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
            return _FakeResponse(200, [{"finding_id": "f-001",
                                        "finding_text": "Observation number 1: batch record."}])
        with _patch_get(side_effect=_get), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])) as patch:
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY, batch_size=50)
        self.assertEqual(patch.call_count, 1)
        self.assertEqual((report["items_succeeded"], report["items_matched_zero"]), (1, 1))

    def test_batch_get_failure_falls_back_to_per_item_and_is_reported(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [_outbox_item(1)])
        calls = {"n": 0}

        def _get(url, params=None, json=None, headers=None, timeout=None):  # noqa: A002
            calls["n"] += 1
            if params["finding_id"].startswith("in."):
                return _FakeResponse(500)
            return _fake_get_matching(url, params=params)
        with _patch_get(side_effect=_get), _patch_patch(
            return_value=_FakeResponse(200, [{"finding_id": "f-001"}])):
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY, batch_size=50)
        self.assertEqual(report["items_succeeded"], 1)
        self.assertTrue(any("fell back to per-item GET" in e for e in report["errors"]))

    def test_time_budget_stops_early_and_counts_remaining(self) -> None:
        _write_outbox_file(self._tmp.name, "2026-11-26-new.json", [_outbox_item(i) for i in range(1, 6)])
        _write_outbox_file(self._tmp.name, "2026-11-01-old.json", [_outbox_item(i) for i in range(6, 9)])
        ticks = iter([0.0, 1.0, 2.0, 999.0, 999.0, 999.0, 999.0, 999.0, 999.0, 999.0])
        with _patch_get(side_effect=_fake_batch_get()), _patch_patch(
            side_effect=lambda url, params=None, json=None, headers=None, timeout=None:  # noqa: A002
                _FakeResponse(200, [{"finding_id": params["finding_id"][3:]}])):
            report = svc.apply_outbox(self._tmp.name, _BASE_URL, _SERVICE_KEY, batch_size=50,
                                      time_budget_seconds=100, clock=lambda: next(ticks))
        self.assertTrue(report["incomplete"])
        self.assertEqual(report["items_succeeded"], 2)              # 최신 파일 앞 2건만
        self.assertEqual(report["items_remaining"], 3 + 3)
        self.assertTrue(any("time budget" in e for e in report["errors"]))

    def test_cli_incomplete_exits_1_and_writes_report(self) -> None:
        _write_outbox_file(self._tmp.name, "b.json", [_outbox_item(1), _outbox_item(2)])
        out = os.path.join(self._tmp.name, "report.json")
        env = dict(os.environ, SUPABASE_URL=_BASE_URL, SUPABASE_SERVICE_ROLE_KEY=_SERVICE_KEY)
        with mock.patch.dict(os.environ, env, clear=True), \
                _patch_get(side_effect=_fake_batch_get()), \
                _patch_patch(return_value=_FakeResponse(200, [{"finding_id": "f-001"}])), \
                mock.patch.object(svc.time, "monotonic", side_effect=[0.0] + [10_000.0] * 20):
            code = svc.main(["--outbox-dir", self._tmp.name, "--output", out,
                             "--batch-size", "50", "--time-budget-seconds", "60"])
        self.assertEqual(code, 1)
        with open(out, encoding="utf-8") as fh:
            rep = json.load(fh)
        self.assertTrue(rep["incomplete"])
        self.assertEqual(rep["items_remaining"], 2)


if __name__ == "__main__":
    unittest.main()
