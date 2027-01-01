"""서울 중계 통로(supabase/functions/kr-egress) — 순서·폴백·회로차단·비밀값. 통신 없음."""
import os
import sys
import unittest
from unittest import mock

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import grm_common as gc  # noqa: E402

URL = "https://apis.data.go.kr/1471000/x?serviceKey=DUMMYSERVICEKEY"
ON = {"GRM_KR_RELAY": "1", "GRM_KR_RELAY_URL": "https://example.supabase.co",
      "GRM_KR_RELAY_KEY": "dummy-role-key", "MFDS_HTTP_PROXY": "http://proxy.invalid:3128"}


def resp(status=200, headers=None, body=b"{}"):
    r = requests.Response()
    r.status_code, r._content, r._content_consumed = status, body, True
    r.headers.update(headers if headers is not None else {"x-kr-relay": "1"})
    return r


class KrRelayTest(unittest.TestCase):
    def setUp(self):
        gc.kr_relay_circuit_reset()
        gc.kr_proxy_circuit_reset()
        self.addCleanup(gc.kr_relay_circuit_reset)
        self.addCleanup(gc.kr_proxy_circuit_reset)
        self.logs = []
        for p in (mock.patch.dict(os.environ, ON),
                  mock.patch.object(gc, "log", lambda *a: self.logs.append(" ".join(a))),
                  mock.patch.object(gc.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def test_off_by_default(self):
        with mock.patch.dict(os.environ, {"GRM_KR_RELAY": ""}), \
                mock.patch.object(gc.requests, "post") as post, \
                mock.patch.object(gc.requests, "get", return_value=resp()) as get:
            gc.kr_egress_get(URL, timeout=5)
        post.assert_not_called()
        self.assertEqual(get.call_args.kwargs["proxies"]["https"], ON["MFDS_HTTP_PROXY"])

    def test_target_goes_in_body_only(self):
        with mock.patch.object(gc.requests, "post", return_value=resp()) as post, \
                mock.patch.object(gc.requests, "get") as get:
            out = gc.kr_egress_get("https://apis.data.go.kr/a", params={"serviceKey": "DUMMYSERVICEKEY"}, timeout=7)
        get.assert_not_called()
        self.assertEqual(post.call_args.args[0], "https://example.supabase.co/functions/v1/kr-egress")
        sent = post.call_args.kwargs
        self.assertNotIn("DUMMYSERVICEKEY", str(sent["headers"]))
        self.assertEqual(sent["headers"]["x-region"], "ap-northeast-2")
        self.assertEqual(sent["json"]["url"], "https://apis.data.go.kr/a?serviceKey=DUMMYSERVICEKEY")
        self.assertEqual(out.url, sent["json"]["url"])

    def test_origin_status_is_not_a_relay_failure(self):
        with mock.patch.object(gc.requests, "post", return_value=resp(500)), \
                mock.patch.object(gc.requests, "get") as get:
            self.assertEqual(gc.kr_egress_get(URL).status_code, 500)
        get.assert_not_called()

    def test_relay_down_then_proxy_then_direct(self):
        seen = []

        def get(url, proxies=None, **kw):
            seen.append(proxies)
            if proxies:
                raise requests.exceptions.ProxyError("proxy down")
            return resp()

        with mock.patch.object(gc.requests, "post", return_value=resp(404, {})) as post, \
                mock.patch.object(gc.requests, "get", side_effect=get):
            gc.kr_egress_get(URL)
            gc.kr_egress_get(URL)
        self.assertEqual(post.call_count, 2)           # 한 번 더 부른 뒤 회로가 열렸다
        self.assertEqual([bool(p) for p in seen], [True, False, False])
        self.assertNotIn("DUMMYSERVICEKEY", " ".join(self.logs))
        self.assertNotIn("dummy-role-key", " ".join(self.logs))

    def test_brief_outage_is_retried_once(self):
        for first in (resp(502, {}), resp(503, {}), requests.exceptions.ConnectionError("x")):
            with mock.patch.object(gc.requests, "post", side_effect=[first, resp()]) as post, \
                    mock.patch.object(gc.requests, "get") as get:
                gc.kr_egress_get(URL)
            self.assertEqual(post.call_count, 2)
            get.assert_not_called()
            self.assertFalse(gc.kr_relay_circuit_open())

    def test_refusal_opens_the_circuit_without_retry(self):
        for headers, status in (({"x-kr-relay-error": "unauthorized"}, 401),
                                ({"x-kr-relay-error": "not_configured"}, 500)):
            gc.kr_relay_circuit_reset()
            with mock.patch.object(gc.requests, "post", return_value=resp(status, headers)) as post, \
                    mock.patch.object(gc.requests, "get", return_value=resp()):
                gc.kr_egress_get(URL)
            self.assertEqual(post.call_count, 1)
            self.assertTrue(gc.kr_relay_circuit_open())

    def test_cooldown_is_short_without_a_proxy(self):
        gc.kr_relay_circuit_trip("x")
        now = gc._kr_relay_tripped_at
        self.assertTrue(gc.kr_relay_circuit_open(now + 599))
        with mock.patch.dict(os.environ, {"MFDS_HTTP_PROXY": ""}):
            self.assertTrue(gc.kr_relay_circuit_open(now + 59))
            self.assertFalse(gc.kr_relay_circuit_open(now + 61))

    def test_preflight_retries_once(self):
        ok = resp(body=b'{"region":"ap-northeast-2"}')
        with mock.patch.object(gc.requests, "post", side_effect=[resp(503, {}), ok]):
            self.assertEqual(gc.probe_kr_egress_proxy()[0], gc.KR_EGRESS_PROXY_REACHABLE)
        self.assertFalse(gc.kr_relay_circuit_open())

    def test_one_slow_origin_does_not_open_the_circuit(self):
        slow = resp(502, {"x-kr-relay-error": "upstream_timeout"})
        with mock.patch.object(gc.requests, "post", return_value=slow), \
                mock.patch.object(gc.requests, "get", return_value=resp()):
            gc.kr_egress_get(URL)
        self.assertFalse(gc.kr_relay_circuit_open())

    def test_failure_text_has_no_secret(self):
        boom = requests.exceptions.ConnectionError(f"failed {URL} dummy-role-key")
        with mock.patch.object(gc.requests, "post", side_effect=boom), \
                mock.patch.object(gc.requests, "get", side_effect=requests.exceptions.ConnectionError("x")):
            with self.assertRaises(RuntimeError) as ctx:
                gc.http_get_json(URL, retries=0)
        for text in [str(ctx.exception), *self.logs]:
            self.assertNotIn("DUMMYSERVICEKEY", text)
            self.assertNotIn("dummy-role-key", text)

    def test_short_body_is_not_success(self):
        short = resp(headers={"x-kr-relay": "1", "x-kr-content-length": "100"}, body=b"{}")
        with mock.patch.object(gc.requests, "post", return_value=short), \
                mock.patch.object(gc.requests, "get", return_value=resp(body=b"full")) as get:
            self.assertEqual(gc.kr_egress_get(URL).content, b"full")
        get.assert_called_once()
        self.assertFalse(gc.kr_relay_circuit_open())

    def test_other_hosts_never_use_the_relay(self):
        with mock.patch.object(gc.requests, "post") as post, \
                mock.patch.object(gc.requests, "get", return_value=resp()):
            gc.kr_egress_get("https://www.ema.europa.eu/x")
        post.assert_not_called()

    def test_preflight_checks_region(self):
        ok = resp(body=b'{"region":"ap-northeast-2"}')
        with mock.patch.object(gc.requests, "post", return_value=ok):
            self.assertEqual(gc.probe_kr_egress_proxy()[0], gc.KR_EGRESS_PROXY_REACHABLE)
        with mock.patch.object(gc.requests, "post", return_value=resp(body=b'{"region":"us-east-1"}')):
            self.assertEqual(gc.probe_kr_egress_proxy()[0], gc.KR_EGRESS_PROXY_UNREACHABLE)
        self.assertTrue(gc.kr_relay_circuit_open())


if __name__ == "__main__":
    unittest.main()
