"""2026-12-06 식약처 회수 API 서비스 폐기 회귀 시험.

12-04~06 일일 수집이 `HTTP 400` 으로 사흘 멈췄다. 원인은 data.go.kr 가
`MdcinRtrvlSleStpgeInfoService04/getMdcinRtrvlSleStpgelList03` 을 폐기한 것
(응답 errMsg=NO_OPENAPI_SERVICE_ERROR, 코드 12). 같은 키로 행정처분 API 는 정상이었다.
"""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import collect_mfds_recall as recall
import grm_common as gc


class _Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text

    def json(self):
        return {}

    def raise_for_status(self):
        pass


DISCARDED_JSON = (
    '{\n  "OpenAPI_ServiceResponse": {\n    "cmmMsgHeader": {\n'
    '      "errMsg": "NO_OPENAPI_SERVICE_ERROR",\n'
    '      "returnAuthMsg": "해당 오픈API 서비스가 없거나 폐기됨",\n'
    '      "returnReasonCode": "12"\n    }\n  }\n}'
)
DISCARDED_XML = (
    "<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>NO_OPENAPI_SERVICE_ERROR</errMsg>"
    "<returnReasonCode>12</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>"
)


class RecallEndpointTest(unittest.TestCase):
    def test_endpoint_is_service05_list05(self):
        self.assertIn("/MdcinRtrvlSleStpgeInfoService05/", recall.RECALL_API_ENDPOINT)
        self.assertTrue(recall.RECALL_API_ENDPOINT.endswith("/getMdcinRtrvlSleStpgelList05"))

    def test_discarded_service04_not_used(self):
        self.assertNotIn("Service04", recall.RECALL_API_ENDPOINT)


class DatagoErrorCodeSurfacedTest(unittest.TestCase):
    URL = "https://apis.data.go.kr/1471000/Svc/list?serviceKey=SECRET"

    def _err(self, resp):
        with mock.patch.object(gc, "kr_egress_get", return_value=resp):
            with self.assertRaises(gc.HTTPClientError) as cm:
                gc.http_get_json(self.URL)
        return str(cm.exception)

    def test_json_errmsg_appended(self):
        msg = self._err(_Resp(400, DISCARDED_JSON))
        self.assertTrue(msg.startswith("HTTP 400 for "))  # 기존 접두 규약 유지
        self.assertIn("(NO_OPENAPI_SERVICE_ERROR)", msg)
        self.assertNotIn("SECRET", msg)

    def test_xml_errmsg_appended(self):
        self.assertIn("(NO_OPENAPI_SERVICE_ERROR)", self._err(_Resp(400, DISCARDED_XML)))

    def test_plain_body_no_suffix(self):
        msg = self._err(_Resp(404, "not found"))
        self.assertTrue(msg.endswith("/list?serviceKey=***") or "(" not in msg.split(" for ", 1)[1])

    def test_body_text_not_leaked(self):
        msg = self._err(_Resp(400, DISCARDED_JSON))
        self.assertNotIn("returnAuthMsg", msg)


if __name__ == "__main__":
    unittest.main()
