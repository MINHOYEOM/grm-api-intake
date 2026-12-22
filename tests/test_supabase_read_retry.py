#!/usr/bin/env python3
"""supabase_read_retry — 일시 오류만 정한 횟수 다시 읽고, 끝까지 실패하면 실패로 남긴다(HTTP 전부 목킹)."""
from __future__ import annotations

import contextlib
import io
import pathlib
import sys
import unittest
from unittest import mock

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import brief_glance_refresh as glance  # noqa: E402
import findings_review_queue as queue  # noqa: E402
import monthly_topics_refresh as monthly  # noqa: E402
import supabase_read_retry as rr  # noqa: E402

KEY = "service-role-secret-token"
BASE = "https://x.supabase.co"


class Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(str(self.status_code))


def timeout_500():
    return Resp(500, {"code": "57014", "message": "canceling statement due to statement timeout"})


class RetryCase(unittest.TestCase):
    def setUp(self):
        self.slept: list[float] = []
        p = mock.patch.object(rr.time, "sleep", self.slept.append)
        p.start()
        self.addCleanup(p.stop)
        self.err = io.StringIO()
        c = contextlib.redirect_stderr(self.err)
        c.__enter__()
        self.addCleanup(c.__exit__, None, None, None)

    def replies(self, *seq):
        p = mock.patch.object(requests, "get", side_effect=list(seq))
        m = p.start()
        self.addCleanup(p.stop)
        return m


class Policy(RetryCase):
    def test_statement_timeout_then_ok(self):
        g = self.replies(timeout_500(), Resp(200, []))
        self.assertEqual(rr.get(BASE).status_code, 200)
        self.assertEqual((g.call_count, self.slept), (2, [rr.DEFAULT_WAITS[0]]))
        self.assertIn("http_500/57014", self.err.getvalue())

    def test_gives_up_after_fixed_attempts_and_returns_the_failure(self):
        g = self.replies(*[timeout_500()] * 10)
        self.assertEqual(rr.get(BASE).status_code, 500)
        self.assertEqual(g.call_count, len(rr.DEFAULT_WAITS) + 1)

    def test_permanent_errors_are_not_retried(self):
        for resp in (Resp(500, {"code": "42P01"}), Resp(500), Resp(500, []), Resp(401, {"code": "57014"}),
                     Resp(400, {"code": "PGRST100"}), Resp(404)):
            with self.subTest(status=resp.status_code):
                g = self.replies(resp, Resp(200, []))
                self.assertIs(rr.get(BASE), resp)
                self.assertEqual(g.call_count, 1)
        self.assertEqual(self.slept, [])

    def test_gateway_and_connection_errors_are_retried(self):
        g = self.replies(Resp(503), requests.exceptions.ReadTimeout(), requests.exceptions.ConnectionError(), Resp(200, []))
        self.assertEqual(rr.get(BASE).status_code, 200)
        self.assertEqual(g.call_count, 4)

    def test_last_connection_error_is_raised(self):
        self.replies(*[requests.exceptions.ReadTimeout()] * 10)
        with self.assertRaises(requests.exceptions.ReadTimeout):
            rr.get(BASE)

    def test_error_label_never_echoes_body_text(self):
        self.assertEqual(rr.error_label(Resp(500, {"code": KEY, "message": KEY})), "http_500")


class Callers(RetryCase):
    """세 실패(12-18·12-21·12-22)의 읽기가 실제로 이 정책을 쓴다."""

    def test_monthly(self):
        self.replies(timeout_500(), Resp(200, [{"finding_id": "a"}]))
        self.assertEqual(monthly.fetch_rows(BASE, KEY, ("c",), "2025-12-01", "2026-12-01"), [{"finding_id": "a"}])

    def test_monthly_stays_red(self):
        self.replies(*[timeout_500()] * 10)
        with mock.patch.dict("os.environ", {"SUPABASE_URL": BASE, "SUPABASE_SERVICE_ROLE_KEY": KEY}):
            self.assertEqual(monthly.main(["--today", "2026-12-18"]), 2)
        self.assertIn("http_500/57014", self.err.getvalue())
        self.assertNotIn(KEY, self.err.getvalue())

    def test_brief_glance(self):
        row = {"evidence_url": "https://a", "country_key": "India", "category_code": "c"}
        self.replies(timeout_500(), Resp(200, [row]))
        self.assertEqual(glance.fetch_rows(BASE, KEY, ["https://a"]), [row])

    def test_brief_glance_stays_red(self):
        self.replies(*[timeout_500()] * 10)
        with self.assertRaises(requests.exceptions.HTTPError):
            glance.fetch_rows(BASE, KEY, ["https://a"])

    def test_review_queue(self):
        g = self.replies(timeout_500(), timeout_500(), Resp(200, []))
        self.assertEqual(queue.run_measure(BASE, KEY, max_age_days=3)["status"], "ok")
        self.assertNotIn("Prefer", g.call_args.kwargs["headers"])     # count=exact = 전체 스캔 한 번 더

    def test_review_queue_stays_red(self):
        self.replies(*[timeout_500()] * 10)
        report = queue.run_measure(BASE, KEY, max_age_days=3)
        self.assertEqual(report["status"], "error")
        self.assertIn("http_500/57014", report["errors"][0])
        self.assertNotIn(KEY, repr(report))

    def test_review_queue_pages_until_short_page(self):
        full = [{"finding_id": f"finding-{i}", "scope_status": "superseded"} for i in range(queue._PAGE_SIZE)]
        g = self.replies(Resp(200, full), Resp(200, full[:1]))
        self.assertEqual(len(queue.fetch_needs_review_all(BASE, KEY)), queue._PAGE_SIZE + 1)
        self.assertEqual(g.call_args.kwargs["params"]["offset"], str(queue._PAGE_SIZE))


if __name__ == "__main__":
    unittest.main()
