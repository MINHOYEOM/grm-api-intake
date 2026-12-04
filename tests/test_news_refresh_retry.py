#!/usr/bin/env python3
"""news_refresh.fetch_rows 5xx 재시도(12-03 22:19Z 한 번의 500 으로 일일 갱신 전체 실패). 오프라인."""

from __future__ import annotations

import unittest
from unittest import mock

import requests

import news_refresh


def _resp(code, body=None):
    r = mock.Mock()
    r.status_code = code
    r.json.return_value = body if body is not None else []
    if code >= 400:
        r.raise_for_status.side_effect = requests.HTTPError(f"{code}")
    else:
        r.raise_for_status.return_value = None
    return r


class FetchRowsRetry(unittest.TestCase):
    def test_500_then_200_succeeds(self):
        with mock.patch("news_refresh.requests.post", side_effect=[_resp(500), _resp(200, [{"title": "a"}])]),              mock.patch("news_refresh.time.sleep") as sl:
            rows = news_refresh.fetch_rows("https://x", "k", 7)
        self.assertEqual(rows, [{"title": "a"}])
        sl.assert_called_once()

    def test_persistent_500_raises_after_attempts(self):
        with mock.patch("news_refresh.requests.post", side_effect=lambda *a, **k: _resp(500)) as p,              mock.patch("news_refresh.time.sleep"):
            with self.assertRaises(requests.HTTPError):
                news_refresh.fetch_rows("https://x", "k", 7, attempts=3)
        self.assertEqual(p.call_count, 3)

    def test_4xx_is_not_retried(self):
        with mock.patch("news_refresh.requests.post", return_value=_resp(401)) as p,              mock.patch("news_refresh.time.sleep") as sl:
            with self.assertRaises(requests.HTTPError):
                news_refresh.fetch_rows("https://x", "k", 7)
        self.assertEqual(p.call_count, 1)
        sl.assert_not_called()


if __name__ == "__main__":
    unittest.main()
