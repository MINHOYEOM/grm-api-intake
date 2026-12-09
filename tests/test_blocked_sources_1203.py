# -*- coding: utf-8 -*-
"""2026-12-03 수집 막힘 3건 수리 회귀(네트워크 없음).

- EU GMP NCR: EMA 가 11-30 에 인증서를 갱신하며 중간 CA 를 보내지 않는다 → 저장소 동봉 CA 를 로드.
- MFDS 회수: data.go.kr 게이트웨이 403 한 번에 0건 → egress 호스트 403 만 재시도.
- FDA 수입경보: 러너 직접 fetch 는 Akamai 에 막혀 있으므로 dispatch 기본 source 는 ops.
"""
import os
import re
import ssl
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import eudragmdp_client as eu
import grm_common as gc


class _Resp:
    def __init__(self, status, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        return self._body

    def raise_for_status(self):
        pass


class EuCaBundleTest(unittest.TestCase):
    def test_extra_ca_files_exist_and_load(self):
        self.assertTrue(eu.EXTRA_CA_FILES, "0건 가드: 동봉 CA 목록이 비었다")
        for path in eu.EXTRA_CA_FILES:
            self.assertTrue(os.path.isfile(path), path)
        ctx = eu.build_ssl_context()
        names = repr(ctx.get_ca_certs())
        self.assertIn("DigiCert G5 TLS RSA4096 SHA384 2021 CA1", names)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)  # 검증을 끄지 않았다
        self.assertTrue(ctx.check_hostname)

    def test_bundled_ca_not_near_expiry(self):
        # 만료가 임박하면 이 시험이 먼저 빨개진다(2031-04 만료) — 조용히 다시 막히기 전에 교체.
        for path in eu.EXTRA_CA_FILES:
            with open(path, encoding="ascii") as f:
                pem = f.read()
            der_ctx = ssl.create_default_context()
            der_ctx.load_verify_locations(cafile=path)
            cert = der_ctx.get_ca_certs()[-1]
            left = ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()
            self.assertGreater(left, 90 * 86400, f"{path} 만료 90일 이내")
            self.assertIn("BEGIN CERTIFICATE", pem)

    def test_client_opener_uses_context(self):
        c = eu.EudraGMDPClient()
        handlers = [h for h in c._opener.handlers if h.__class__.__name__ == "HTTPSHandler"]
        self.assertTrue(handlers)
        self.assertIsNotNone(getattr(handlers[0], "_context", None))


class Gateway403RetryTest(unittest.TestCase):
    URL = "https://apis.data.go.kr/1471000/Svc/list?serviceKey=SECRET"

    def _run(self, url, responses):
        with mock.patch.object(gc, "kr_egress_get", side_effect=responses) as g, \
             mock.patch.object(gc.time, "sleep") as sl:
            try:
                out = gc.http_get_json(url)
            except gc.HTTPClientError as e:
                out = e
        return out, g.call_count, sl

    def test_egress_host_403_then_ok(self):
        out, calls, sl = self._run(self.URL, [_Resp(403), _Resp(403), _Resp(200, {"ok": 1})])
        self.assertEqual(out, {"ok": 1})
        self.assertEqual(calls, 3)
        self.assertEqual(sl.call_count, 2)

    def test_egress_host_persistent_403_fails_after_retries(self):
        out, calls, _ = self._run(self.URL, [_Resp(403)] * 3)
        self.assertIsInstance(out, gc.HTTPClientError)
        self.assertEqual(calls, 3)

    def test_other_host_403_is_immediate(self):
        out, calls, _ = self._run("https://example.com/x", [_Resp(403)])
        self.assertIsInstance(out, gc.HTTPClientError)
        self.assertEqual(calls, 1)

    def test_body_logged_without_key(self):
        logs = []
        with mock.patch.object(gc, "log", side_effect=lambda lv, m: logs.append(m)):
            self._run(self.URL, [_Resp(403, text="denied serviceKey=SECRET"), _Resp(200, {})])
        joined = " ".join(logs)
        self.assertIn("403 gateway", joined)
        self.assertNotIn("=SECRET", joined)


class FdaWorkflowDefaultTest(unittest.TestCase):
    def test_dispatch_default_source_is_ops(self):
        p = os.path.join(ROOT, ".github", "workflows", "grm-fda-import-alert.yml")
        with open(p, encoding="utf-8") as f:
            y = f.read()
        m = re.search(r"\n      source:\n(?:        .*\n)*?        default: (\w+)", y)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "ops")


if __name__ == "__main__":
    unittest.main()
