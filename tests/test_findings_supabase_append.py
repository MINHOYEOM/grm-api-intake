#!/usr/bin/env python3
"""FIND-1 M4a Supabase(PostgREST) direct append boundary tests.

All HTTP is mocked via `findings_supabase_append.requests.post` — no real
network access. These tests cover the transport/status contract only; record
construction itself is covered by test_findings_store.py and
test_findings_extractors.py.
"""

from __future__ import annotations

import unittest
from unittest import mock

import collect_intake as ci
import findings_supabase_append as fsa
import grm_findings as gf


_BASE_URL = "https://example.supabase.co"
_SERVICE_KEY = "service-role-secret-token"


def _item(**overrides) -> ci.IntakeItem:
    base = dict(
        source="FDA 483",
        document_id="fda483-192439",
        date_iso="2026-05-27",
        headline="[FDA 483] BPI Labs, LLC",
        official_url="https://www.fda.gov/media/192439/download",
        type_or_class="483",
        firm="BPI Labs, LLC",
        body="There is a failure to review unexplained discrepancies.",
        qa_relevance="Likely",
        osd_relevance="Direct",
        signal_tier="Tier 3",
        raw_payload={
            "firm": "BPI Labs, LLC",
            "media_id": "192439",
            "fda_483_observations": [
                {"number": "1", "deficiency": "Failure to investigate discrepancies one."},
                {"number": "2", "deficiency": "Failure to investigate discrepancies two."},
            ],
        },
    )
    base.update(overrides)
    return ci.IntakeItem(**base)


class _FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = [] if payload is None else payload

    def json(self):
        return self._payload


class AppendRawSignalTest(unittest.TestCase):
    def test_inserted_when_response_array_nonempty(self) -> None:
        with mock.patch("findings_supabase_append.requests.post",
                         return_value=_FakeResponse(201, [{"raw_signal_id": "x"}])) as post:
            result = fsa.append_intake_item_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        self.assertEqual(result.status, "inserted")
        self.assertTrue(result.inserted)
        post.assert_called_once()
        _, kwargs = post.call_args
        self.assertEqual(kwargs["params"], {"on_conflict": "raw_signal_id"})

    def test_duplicate_when_response_array_empty(self) -> None:
        with mock.patch("findings_supabase_append.requests.post",
                         return_value=_FakeResponse(200, [])):
            result = fsa.append_intake_item_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        self.assertEqual(result.status, "duplicate")

    def test_invalid_local_validation_never_posts(self) -> None:
        with mock.patch("findings_supabase_append.requests.post") as post:
            result = fsa.append_intake_item_to_supabase(
                _BASE_URL, _SERVICE_KEY, _item(raw_payload=["not", "an", "object"]),
            )

        self.assertEqual(result.status, "invalid")
        post.assert_not_called()

    def test_https_guard_rejects_non_https_base_url(self) -> None:
        with mock.patch("findings_supabase_append.requests.post") as post:
            result = fsa.append_intake_item_to_supabase("http://example.supabase.co", _SERVICE_KEY, _item())

        self.assertEqual(result.status, "invalid")
        post.assert_not_called()

    def test_5xx_retries_once_then_succeeds(self) -> None:
        responses = [_FakeResponse(503), _FakeResponse(201, [{"raw_signal_id": "x"}])]
        with mock.patch("findings_supabase_append.requests.post", side_effect=responses) as post:
            result = fsa.append_intake_item_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        self.assertEqual(result.status, "inserted")
        self.assertEqual(post.call_count, 2)

    def test_5xx_exhausted_retry_returns_error(self) -> None:
        responses = [_FakeResponse(503), _FakeResponse(503)]
        with mock.patch("findings_supabase_append.requests.post", side_effect=responses) as post:
            result = fsa.append_intake_item_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        self.assertEqual(result.status, "error")
        self.assertEqual(post.call_count, 2)

    def test_raw_signal_payload_keeps_raw_json_row_json_as_text(self) -> None:
        with mock.patch("findings_supabase_append.requests.post",
                         return_value=_FakeResponse(201, [{"raw_signal_id": "x"}])) as post:
            fsa.append_intake_item_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        _, kwargs = post.call_args
        body = kwargs["json"]
        self.assertEqual(len(body), 1)
        self.assertIsInstance(body[0]["raw_json"], str)
        self.assertIsInstance(body[0]["row_json"], str)


class AppendRawSignalWithFindingsTest(unittest.TestCase):
    def test_findings_batch_409_falls_back_to_row_level(self) -> None:
        raw_resp = _FakeResponse(201, [{"raw_signal_id": "x"}])
        batch_conflict_resp = _FakeResponse(409)
        row_inserted_resp = _FakeResponse(201, [{"finding_id": "f1"}])
        row_duplicate_resp = _FakeResponse(409)

        with mock.patch(
            "findings_supabase_append.requests.post",
            side_effect=[raw_resp, batch_conflict_resp, row_inserted_resp, row_duplicate_resp],
        ) as post:
            result = fsa.append_intake_item_with_findings_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        self.assertEqual(post.call_count, 4)
        self.assertEqual(result.raw_signal_status, "inserted")
        self.assertEqual(result.findings_inserted, 1)
        self.assertEqual(result.findings_duplicate, 1)
        self.assertEqual(result.findings_invalid, 0)
        self.assertEqual(result.status, "inserted")

    def test_findings_jsonb_columns_stay_python_lists_in_request_body(self) -> None:
        raw_resp = _FakeResponse(201, [{"raw_signal_id": "x"}])
        findings_resp = _FakeResponse(201, [{"finding_id": "f1"}, {"finding_id": "f2"}])

        with mock.patch(
            "findings_supabase_append.requests.post", side_effect=[raw_resp, findings_resp],
        ) as post:
            fsa.append_intake_item_with_findings_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        findings_call = post.call_args_list[1]
        _, kwargs = findings_call
        body = kwargs["json"]
        self.assertEqual(kwargs["params"], {"on_conflict": "finding_id"})
        for row in body:
            self.assertIsInstance(row["cfr_refs"], list)
            self.assertIsInstance(row["inspector_names"], list)
            self.assertIsInstance(row["mfds_refs"], list)
            self.assertIsInstance(row["confidence"], float)
            # FIND-1 M6a: optional translation fields propagate automatically because
            # _finding_payload iterates findings_store.FINDING_SQLITE_COLUMNS, and
            # finding_from_raw_signal always sets them (default "").
            self.assertEqual(row["finding_text_ko"], "")
            self.assertEqual(row["translation_method"], "")

    def test_raw_signal_invalid_skips_findings_entirely(self) -> None:
        with mock.patch("findings_supabase_append.requests.post") as post:
            result = fsa.append_intake_item_with_findings_to_supabase(
                _BASE_URL, _SERVICE_KEY, _item(raw_payload=["not", "an", "object"]),
            )

        self.assertEqual(result.status, "invalid")
        post.assert_not_called()

    def test_raw_signal_error_skips_findings_entirely(self) -> None:
        responses = [_FakeResponse(503), _FakeResponse(503)]
        with mock.patch("findings_supabase_append.requests.post", side_effect=responses) as post:
            result = fsa.append_intake_item_with_findings_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        self.assertEqual(result.status, "error")
        self.assertEqual(result.raw_signal_status, "error")
        self.assertEqual(post.call_count, 2)  # only the raw_signal attempts, no findings POST

    def test_https_guard_rejects_non_https_base_url(self) -> None:
        with mock.patch("findings_supabase_append.requests.post") as post:
            result = fsa.append_intake_item_with_findings_to_supabase(
                "http://example.supabase.co", _SERVICE_KEY, _item(),
            )

        self.assertEqual(result.status, "invalid")
        post.assert_not_called()


class StoredEndingMarkTest(unittest.TestCase):
    """[2026-12-26] 끝에 '…' 가 붙어 저장된 경고서한 지적은 다시 뽑아도 한 건이다 — 수집·보강·재추출 공통."""

    BODY = ("During our inspection, our investigators observed specific violations including, but not limited to, the following. "
            "1. Your firm failed to maintain complete batch production records for lot review before release (21 CFR 211.188) "
            "2. Your firm failed to validate the sterilization cycle for critical components (21 CFR 211.113(b)).")

    def _run(self, stored, *, raw_new=False, get_error=""):
        item = _item(source="FDA Warning Letter", document_id="abc123abc123", type_or_class="Warning Letter",
                     raw_payload={"firm": "X", "wl_body_full": self.BODY})
        posted = []

        def post(url, json=None, **_kw):
            if url.endswith("/raw_signals"):
                return _FakeResponse(201, [{"raw_signal_id": "x"}] if raw_new else [])
            posted.extend(json)
            return _FakeResponse(201, [{"finding_id": r["finding_id"]} for r in json])

        def page(_b, _k, table, **kw):
            self.assertEqual(table, "findings")
            rid = kw["extra_params"]["raw_signal_id"][4:-1]
            rows = [dict(r, raw_signal_id=rid) for r in stored]
            return (0, None, {}, get_error) if get_error else (200, rows, {"Content-Range": f"0-{len(rows)}/{len(rows)}"}, "")

        with mock.patch("findings_supabase_append.requests.post", side_effect=post), \
                mock.patch("findings_supabase_backfill._get_page", side_effect=page) as get:
            result = fsa.append_intake_item_with_findings_to_supabase(_BASE_URL, _SERVICE_KEY, item)
        return result, [r["finding_text"] for r in posted], get

    def test_only_the_text_that_is_not_stored_goes_in(self):
        _r, texts, get = self._run([], raw_new=True)
        self.assertEqual(len(texts), 2)
        get.assert_not_called()                                     # 처음 저장한 서한은 견줄 옛 글이 없다
        self.assertFalse(texts[0].endswith((".", "…")), texts[0])
        stored = [{"finding_id": "finding-old", "finding_text": texts[0].rstrip(" .,;:") + "…"}]
        result, again, _ = self._run(stored)
        self.assertEqual(again, texts[1:])
        self.assertEqual((result.findings_inserted, result.findings_duplicate), (1, 1))

    def test_nothing_goes_in_when_stored_rows_cannot_be_read(self):
        result, texts, _ = self._run([], get_error="http_503")
        self.assertEqual((texts, result.status), ([], "error"))


class ServiceKeySecrecyTest(unittest.TestCase):
    """The service-role key must never surface in a result or an exception summary."""

    def test_service_key_absent_from_error_result_on_request_exception(self) -> None:
        import requests as _requests

        def _boom(*_args, **_kwargs):
            raise _requests.exceptions.RequestException(f"connection reset apikey={_SERVICE_KEY}")

        with mock.patch("findings_supabase_append.requests.post", side_effect=_boom):
            result = fsa.append_intake_item_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        self.assertEqual(result.status, "error")
        self.assertNotIn(_SERVICE_KEY, str(result))
        for err in result.errors:
            self.assertNotIn(_SERVICE_KEY, err)

    def test_service_key_absent_from_result_on_success(self) -> None:
        with mock.patch("findings_supabase_append.requests.post",
                         return_value=_FakeResponse(201, [{"raw_signal_id": "x"}])):
            result = fsa.append_intake_item_to_supabase(_BASE_URL, _SERVICE_KEY, _item())

        self.assertNotIn(_SERVICE_KEY, str(result))


class ValidateFindingSanityTest(unittest.TestCase):
    """Sanity check that the extractor output used by this module stays schema-valid."""

    def test_findings_from_item_are_schema_valid(self) -> None:
        import findings_extractors
        import findings_store as store

        record = store.raw_signal_from_intake_item(_item())
        findings = findings_extractors.findings_from_raw_signal(record)
        self.assertEqual(len(findings), 2)
        for finding in findings:
            self.assertEqual(gf.validate_finding(finding), [])


if __name__ == "__main__":
    unittest.main()
