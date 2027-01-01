"""배포 뒤 확인 도구 — 덜 받은 것을 성공으로 보지 않고, 열쇠를 찍지 않는다. 통신 없음."""
import base64
import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import check_kr_egress as chk  # noqa: E402


def page(n, total, body=None):
    r = requests.Response()
    r.status_code = 200
    r._content = body if body is not None else json.dumps(
        {"header": {"resultCode": "00"}, "body": {"totalCount": total, "items": [{}] * n}}).encode()
    return r


class PermitPagesTest(unittest.TestCase):
    def run_pages(self, *responses):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"DATA_GO_KR_SERVICE_KEY": "DUMMYSERVICEKEY"}), \
                mock.patch.object(chk.gc, "kr_relay_get", side_effect=list(responses)), \
                contextlib.redirect_stdout(out):
            code = chk.check_permit_pages(sleep=lambda _: None)
        self.assertNotIn("DUMMYSERVICEKEY", out.getvalue())
        return code, out.getvalue()

    def test_all_pages(self):
        code, out = self.run_pages(page(500, 501), page(1, 501))
        self.assertEqual(code, 0)
        self.assertIn("rows=501/501", out)

    def test_cut_body_fails(self):
        self.assertEqual(self.run_pages(page(500, 501), page(0, 0, b'{"header":{"resultCode":"00"},"bo'))[0], 1)

    def test_short_page_fails(self):
        self.assertEqual(self.run_pages(page(400, 900), page(500, 900))[0], 1)

    def test_error_text_is_not_printed(self):
        boom = requests.exceptions.ConnectionError("url?serviceKey=DUMMYSERVICEKEY")
        self.assertEqual(self.run_pages(boom)[0], 1)


class RelayAuthTest(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def test_gateway_checks_the_signature(self):
        cfg = (self.ROOT / "supabase" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("[functions.kr-egress]\nverify_jwt = true", cfg, "함수는 역할만 본다 — 끄면 꾸민 열쇠가 통과한다")
        for wf in (self.ROOT / ".github" / "workflows").glob("*.yml"):
            for line in wf.read_text(encoding="utf-8").splitlines():
                if "functions deploy" in line:
                    self.assertNotIn("--no-verify-jwt", line, wf.name)

    def test_forged_key_says_service_role(self):
        head, body, sig = chk.forged_service_role().split(".")
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        self.assertEqual((claims["role"], bool(head and sig)), ("service_role", True))

    def test_auth_fails_when_a_forged_key_gets_in(self):
        def relay(payload, token, **kw):
            r = requests.Response()
            forged = bool(token) and token.count(".") == 2
            r.status_code = 200 if forged or token == "real" else 401
            if r.status_code == 200:
                r.headers["x-kr-relay"] = "1"
            r._content = b'{"region": "ap-northeast-2"}'
            return r
        out = io.StringIO()
        env = {"GRM_KR_RELAY_URL": "https://example.supabase.co", "GRM_KR_RELAY_KEY": "real", "SUPABASE_ANON_KEY": "anon"}
        with mock.patch.dict(os.environ, env), mock.patch.object(chk.gc, "kr_relay_call", side_effect=relay), \
                contextlib.redirect_stdout(out):
            self.assertEqual(chk.check_auth(), 1)
        self.assertIn("FAIL 서명을 꾸민 service_role 거절", out.getvalue())


if __name__ == "__main__":
    unittest.main()
