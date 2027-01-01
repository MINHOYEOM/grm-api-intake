"""배포 뒤 확인 도구 — 덜 받은 것을 성공으로 보지 않고, 열쇠를 찍지 않는다. 통신 없음."""
import contextlib
import io
import json
import os
import sys
import unittest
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


if __name__ == "__main__":
    unittest.main()
