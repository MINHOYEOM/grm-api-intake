#!/usr/bin/env python3
"""mfds_validity_sync.py(245 품목 유효기간 받기) — 오프라인. 응답·업체·제품은 지어낸 것이다."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mfds_validity_sync as v  # noqa: E402

MAPPED = {"item_seq": "SEQ_X", "valid_until": "VALID_X", "renew_due": "RENEW_X"}
UNNAMED = {"item_seq": None, "valid_until": None, "renew_due": None}
TODAY = date(2026, 12, 31)


def page(items, total):
    return {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."}, "body": {"totalCount": total, "items": items}}


def item(seq, valid="20270930", renew="20270331", **k):
    return {"SEQ_X": seq, "VALID_X": valid, "RENEW_X": renew, "ENTP_NAME": "가상제약(주)", "BIZRNO": "1234567890", **k}


class FakeStore:
    def __init__(self, permits=None, fail=None):
        self.calls = []
        self._permits = permits or {}
        self.fail = fail

    def permits(self):
        return dict(self._permits)

    def rpc(self, fn, body):
        self.calls.append((fn, body))
        if fn == self.fail:
            raise RuntimeError("HTTP 500")
        if fn == "mfds_permit_validity_upsert":
            return {"new": len(body["p_rows"]), "changed": 0, "same": 0, "n_failed": 0}
        return {"full_on": body["p_today"], "distinct": body["p_distinct"]}


def args(**k):
    return argparse.Namespace(**{"mode": "survey", "apply": False, "delay": 0, "max_pages": 0, **k})


def getter(pages):
    it = iter(pages)
    return lambda url, **kw: next(it)


class Parse(unittest.TestCase):
    def test_dates_are_read_as_written_only(self):
        self.assertEqual([v.read_date(x) for x in ("20270331", "2027-03-31", "2027.03.31", "20270231", "허가일로부터 5년", "", None, "202703")],
                         ["2027-03-31", "2027-03-31", "2027-03-31", None, None, None, None, None])
        self.assertEqual([v.shape(x) for x in ("20270331", "2027-03-31", "200000001", "가나", " ", None)],
                         ["date8", "date_iso", "digits", "text", "empty", "empty"])

    def test_error_answers_are_not_empty_pages(self):
        with self.assertRaises(v.ApiError):
            v.parse_response({"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}})
        with self.assertRaises(v.ApiError):
            v.parse_response({"header": {"resultCode": "00"}})
        self.assertEqual(v.parse_response({"header": {"resultCode": "03", "resultMsg": "NODATA_ERROR"}}), ([], 0))
        rows, total = v.parse_response({"body": {"totalCount": 2, "items": [{"item": {"A": 1}}, {"A": 2}]}})
        self.assertEqual((rows, total), ([{"A": 1}, {"A": 2}], 2))

    def test_row_keeps_raw_text_and_never_bizrno(self):
        with mock.patch.dict(v.FIELDS, MAPPED):
            r = v.to_row(item("200000001", valid="허가일로부터 5년"))
            self.assertEqual({k: r[k] for k in ("item_seq", "valid_until", "valid_until_raw", "renew_due", "renew_due_raw")},
                             {"item_seq": "200000001", "valid_until": None, "valid_until_raw": "허가일로부터 5년",
                              "renew_due": "2027-03-31", "renew_due_raw": "20270331"})
            self.assertNotIn("1234567890", json.dumps(r, ensure_ascii=False))
            self.assertRegex(r["content_sha"], r"^[0-9a-f]{64}$")
            self.assertIsNone(v.to_row(item("ABC")))


class Run(unittest.TestCase):
    def setUp(self):
        os.environ.pop("DATA_GO_KR_SERVICE_KEY_2", None)
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "SECRETKEY123"
        self.addCleanup(os.environ.pop, "DATA_GO_KR_SERVICE_KEY", None)

    def go(self, pages, store=None, **k):
        with mock.patch.object(v, "PAGE_SIZE", 2):
            return v.run(args(**k), get_json=getter(pages), store=store, sleep=lambda s: None, today=TODAY)

    def test_survey_counts_keys_without_values(self):
        pages = [page([item("200000001"), item("200000002", renew="")], 3), page([item("200000009", valid="")], 3)]
        with mock.patch.dict(v.FIELDS, UNNAMED):
            code, out = self.go(pages, store=FakeStore({"200000001": True, "200000002": False, "200000003": True}))
        self.assertEqual(code, 0)
        s = out["survey"]
        self.assertEqual((out["total"], out["received"], out["pages"], s["rows"]), (3, 3, 2, 3))
        self.assertEqual(s["keys"]["RENEW_X"]["filled"], 2)
        self.assertEqual(s["keys"]["VALID_X"]["years"], {"2027": 2})
        self.assertEqual(s["dropped_keys"], ["BIZRNO"])
        self.assertNotIn("BIZRNO", s["keys"])
        self.assertEqual(s["fields_missing"], ["item_seq", "valid_until", "renew_due"])
        text = json.dumps(out, ensure_ascii=False)
        for secret in ("가상제약", "1234567890", "200000001", "SECRETKEY123"):
            self.assertNotIn(secret, text)

    def test_survey_with_known_seq_key_matches_permits(self):
        with mock.patch.dict(v.FIELDS, MAPPED):
            code, out = self.go([page([item("200000001"), item("200000002")], 2)],
                                store=FakeStore({"200000001": True, "200000002": False, "200000003": True}))
        self.assertEqual(out["survey"]["permits"], {"permit_items": 3, "permit_items_active": 2, "in_permits": 2, "in_permits_active": 1,
                                                    "active_without_validity": 1})

    def test_survey_measures_deadlines_for_active_items(self):
        permits = {"200000001": (True, "가상"), "200000002": (True, "가상"), "200000003": (True, "다른"), "200000004": (True, "다른"),
                   "200000005": (False, "가상"), "200000006": (True, "셋")}
        items = [item("200000001", valid="20270930", renew="20270301"),          # 60일 안
                 item("200000002", valid="20280101", renew="20270801"),          # 180일 밖·1년 안
                 item("200000003", valid="20270101", renew="20261201"),          # 지난 기한, 만료일은 앞
                 item("200000003", valid="20320101", renew="20311201"),          # 같은 품목의 다음 줄
                 item("200000004", valid="", renew=""),                          # 비었음
                 item("200000005", renew="20270301")]                            # 취하 — 세지 않는다
        with mock.patch.dict(v.FIELDS, MAPPED):
            code, out = self.go([page(items[i:i + 2], 6) for i in (0, 2, 4)], store=FakeStore(permits))
        m = out["survey"]["measure"]
        self.assertEqual((m["active_items_matched"], m["active_firms_matched"], m["active_items_without_row"], m["items_more_than_one_row"]), (4, 2, 1, 1))
        self.assertEqual((m["valid_until_empty"], m["renew_due_empty"]), (1, 1))
        self.assertEqual((m["renew_within_90d"], m["renew_within_180d"], m["renew_within_365d"]),
                         ({"items": 1, "firms": 1}, {"items": 1, "firms": 1}, {"items": 2, "firms": 1}))
        # 같은 품목의 늦은 줄이 있으면 그 줄의 기한으로 본다 — 지난 기한으로 세지 않는다
        self.assertEqual(m["renew_past"]["items"], 0)
        self.assertEqual(m["days_from_renew_to_valid"]["n"], 3)

    def test_fields_are_the_survey_names(self):
        self.assertEqual(v.FIELDS, {"item_seq": "ITEM_SEQ", "valid_until": "VALID_TERM_DATE", "renew_due": "VALID_TERM_DATE_CUTLINE"})
        self.assertEqual(v.missing_fields(), [])

    def test_survey_measures_date_gaps_split_and_firm_lines(self):
        """간격(정확히 6달 앞인지), 허가 자료에 없는 줄의 갈래, 회사 크기별 기한 줄(같은 날짜는 한 줄) — 숫자·분류 이름만."""
        def row(seq, valid="", cut="", name="가상정", kind="허가", induty="의약품제조업"):
            return {"ITEM_SEQ": seq, "ITEM_NAME": name, "ENTP_NAME": "가상제약(주)", "BIZRNO": "1234567890", "ITEM_PERMIT_DATE": "2015-03-02",
                    "VALID_TERM_DATE": valid, "VALID_TERM_DATE_CUTLINE": cut, "PERMIT_KIND_CODE_NAME": kind, "INDUTY_CODE_NAME": induty,
                    "ETC_OTC_CODE_NAME": "전문의약품"}
        permits = {f"30000000{i}": (True, "큰회사") for i in range(1, 9)}
        permits["300000009"] = (True, "작은회사")
        rows = [row("300000001", "2027-03-31", "2026-09-30"),            # 말일 → 말일, 6달
                row("300000002", "2027-08-31", "2027-02-28"),            # 8/31 의 6달 앞 = 2/28
                row("300000003", "2027-08-31", "2027-02-28"),            # 같은 날짜 → 같은 줄
                row("300000004", "2027-07-15", "2027-01-15"),
                row("300000005", "2027-07-20", "2027-01-19"),            # 6달이 아니다
                row("300000006"), row("300000007"), row("300000008"),
                row("300000009", "2030-01-10", "2029-07-10"),
                row("400000001", name="가상정(수출용)", kind="신고", induty="의약품수입업"),   # 허가 자료에 없다
                row("400000002", "2028-01-05", "2027-07-05", kind="신고")]
        with mock.patch.object(v, "PAGE_SIZE", 20):
            code, out = v.run(args(), get_json=getter([page(rows, len(rows))]), store=FakeStore(permits), sleep=lambda s: None, today=date(2027, 1, 1))
        self.assertEqual(code, 0, out)
        s = out["survey"]
        pair = s["date_pairs"]["VALID_TERM_DATE-VALID_TERM_DATE_CUTLINE"]
        self.assertEqual((pair["both"], pair["exact_months"], pair["exact_months_none"], pair["days"]["negative"]), (7, {6: 6}, 1, 0))
        self.assertEqual(pair["only_VALID_TERM_DATE"], 0)
        sp = s["split"]
        self.assertEqual((sp["in_permits"]["items"], sp["in_permits"]["dates_filled"], sp["not_in_permits"]["items"]), (9, 6, 2))
        self.assertEqual((sp["not_in_permits"]["export_in_name"], sp["not_in_permits"]["PERMIT_KIND_CODE_NAME"], sp["not_in_permits"]["INDUTY_CODE_NAME"]),
                         (1, {"신고": 2}, {"의약품수입업": 1, "의약품제조업": 1}))
        self.assertEqual(sp["in_permits"]["permit_decade_items_filled"], {"2010s": [9, 6]})
        m = s["measure"]
        self.assertEqual(m["largest_firms"][0], {"items": 8, "items_90d": 4, "lines_90d": 3, "items_window": 5, "lines_window": 4})
        self.assertEqual(m["firm_bands"]["8-15"]["firms"], 1)
        text = json.dumps(out, ensure_ascii=False)
        for secret in ("큰회사", "작은회사", "가상제약", "1234567890", "300000001", "2027-03-31"):
            self.assertNotIn(secret, text)

    def test_apply_refuses_until_fields_are_named(self):
        with mock.patch.dict(v.FIELDS, UNNAMED):
            code, out = self.go([], store=FakeStore(), mode="full", apply=True)
        self.assertEqual(code, 2)
        self.assertIn("칸 이름", out["error"])
        self.assertEqual(self.go([], mode="survey", apply=True)[0], 2)

    def test_full_apply_saves_then_closes(self):
        store = FakeStore()
        with mock.patch.dict(v.FIELDS, MAPPED):
            code, out = self.go([page([item("200000001"), item("200000002", renew="미정")], 3), page([item("200000003", renew="20260101")], 3)],
                                store=store, mode="full", apply=True)
        self.assertEqual(code, 0, out)
        self.assertEqual([c[0] for c in store.calls], ["mfds_permit_validity_upsert", "mfds_permit_validity_finish"])
        self.assertEqual(store.calls[1][1], {"p_today": "2026-12-31", "p_total": 3, "p_distinct": 3, "p_seqs": ["200000001", "200000002", "200000003"]})
        self.assertEqual(out["rows"]["renew_due_text_only"], 1)
        self.assertEqual(out["rows"]["renew_due_past"], 1)
        self.assertNotIn("1234567890", json.dumps(store.calls, ensure_ascii=False))

    def test_short_or_broken_runs_do_not_close(self):
        with mock.patch.dict(v.FIELDS, MAPPED):
            store = FakeStore()
            code, out = self.go([page([item("200000001"), item("200000002")], 5), page([], 5)], store=store, mode="full", apply=True)
            self.assertEqual((code, store.calls), (2, []))
            self.assertIn("Incomplete", out["error"])
            store = FakeStore(fail="mfds_permit_validity_finish")
            code, out = self.go([page([item("200000001")], 1)], store=store, mode="full", apply=True)
            self.assertEqual(code, 2)
            store = FakeStore()
            code, out = self.go([page([item("200000001"), item("200000002")], 9)], store=store, mode="full", apply=True, max_pages=1)
            self.assertEqual((code, store.calls), (2, []))

    def test_survey_measures_duplicate_numbers(self):
        """번호 중복: 같은 줄 둘(쪽을 건너감)·다른 줄 둘(한 쪽 안) — 숫자만."""
        it = lambda seq, **k: item(seq, ITEM_SEQ=seq, **k)   # noqa: E731 — 칸 이름을 정하기 전은 ITEM_SEQ 로 센다
        pages = [page([it("200000001"), it("200000002")], 5), page([it("200000002", renew="20280331"), it("200000001")], 5),
                 page([it("200000003")], 5)]
        code, out = self.go(pages)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["survey"]["dup"], {"item_seq": 2, "extra_rows": 2, "same_rows": 1, "different_rows": 1, "across_pages": 2})
        self.assertEqual(out["survey"]["distinct_item_seq"], 3)
        with mock.patch.dict(v.FIELDS, MAPPED):
            code, out = self.go([page([item("200000001"), item("200000002")], 4), page([item("200000002", renew="20280331"), item("200000001")], 4)])
        self.assertEqual((out["survey"]["distinct_item_seq"], out["survey"]["dup"]["different_rows"], out["survey"]["dup"]["same_rows"]), (2, 1, 1))
        self.assertNotIn("200000001", json.dumps(out["survey"]["dup"]))

    def test_full_apply_stops_before_saving_when_one_number_has_different_rows(self):
        with mock.patch.dict(v.FIELDS, MAPPED):
            store = FakeStore()
            code, out = self.go([page([item("200000001"), item("200000002")], 4), page([item("200000003"), item("200000001", renew="20280331")], 4)],
                                store=store, mode="full", apply=True)
            self.assertEqual((code, store.calls), (2, []))
            self.assertIn("넣기 전에 멈춤", out["error"])
            self.assertEqual(out["rows"]["conflicting_item_seq"], 1)
            store = FakeStore()                                       # 같은 줄이 두 번이면 넣는다
            code, out = self.go([page([item("200000001"), item("200000002")], 4), page([item("200000003"), item("200000001")], 4)],
                                store=store, mode="full", apply=True)
            self.assertEqual(code, 0, out)
            self.assertEqual(store.calls[1][1]["p_distinct"], 3)
            self.assertEqual(out["rows"]["conflicting_item_seq"], 0)
            code, out = self.go([page([item("200000001"), item("200000001", renew="20280331")], 2)], store=FakeStore(), mode="full")
            self.assertEqual((code, out["rows"]["conflicting_item_seq"]), (0, 1))   # 저장 없는 full 은 세기만

    def test_key_never_leaks_in_errors(self):
        def boom(url, **kw):
            raise RuntimeError(f"timeout {url}?serviceKey={kw['params']['serviceKey']}")
        code, out = v.run(args(), get_json=boom, sleep=lambda s: None, today=TODAY)
        self.assertEqual(code, 2)
        self.assertNotIn("SECRETKEY123", json.dumps(out))

    def test_no_key_is_a_failure(self):
        os.environ.pop("DATA_GO_KR_SERVICE_KEY")
        self.assertEqual(v.run(args(), get_json=getter([]), today=TODAY)[0], 2)


class KeyAndAuth(unittest.TestCase):
    def setUp(self):
        for n in v.KEY_ENVS:
            self.addCleanup(os.environ.pop, n, None)
            os.environ.pop(n, None)

    def test_second_key_first_then_old_key(self):
        self.assertEqual(v.service_key(), ("", ""))
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "OLDKEY"
        self.assertEqual(v.service_key(), ("OLDKEY", "DATA_GO_KR_SERVICE_KEY"))
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = "NEWKEY"
        self.assertEqual(v.service_key(), ("NEWKEY", "DATA_GO_KR_SERVICE_KEY_2"))
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = " "
        self.assertEqual(v.service_key()[1], "DATA_GO_KR_SERVICE_KEY")
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = "NEWKEY"
        with mock.patch.dict(os.environ, {"GRM_KEY_ENVS": "DATA_GO_KR_SERVICE_KEY"}):
            self.assertEqual(v.service_key(), ("OLDKEY", "DATA_GO_KR_SERVICE_KEY"))
        with mock.patch.dict(os.environ, {"GRM_KEY_ENVS": "SOMETHING_ELSE"}):
            self.assertEqual(v.service_key()[1], "DATA_GO_KR_SERVICE_KEY_2")
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = "ab%2Bcd%3D%3D"          # Encoding 꼴은 풀어서 쓴다
        self.assertEqual(v.service_key(), ("ab+cd==", "DATA_GO_KR_SERVICE_KEY_2"))

    def test_key_shape_names_only(self):
        self.assertEqual(v.key_shape("a" * 64), {"shape": "hex64", "maybe_cut": False})
        self.assertEqual(v.key_shape("a" * 63), {"shape": "hex", "maybe_cut": True})
        self.assertEqual(v.key_shape("Ab+/" * 10 + "Abc="), {"shape": "base64_padded", "maybe_cut": False})
        self.assertEqual(v.key_shape("Ab+/" * 10 + "Ab="), {"shape": "base64_padded", "maybe_cut": True})
        self.assertEqual(v.key_shape("Ab%2B%3D")["shape"], "encoded")
        self.assertEqual(v.key_shape("키-값"), {"shape": "none"})

    def test_key_check_says_same_or_different_only(self):
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "Abc123+/=="
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = " Xyz789+/==\n"
        c = v.key_check("DATA_GO_KR_SERVICE_KEY_2")
        self.assertEqual((c.pop("shape"), c.pop("old_shape")), ({"shape": "base64_padded", "maybe_cut": True}, {"shape": "base64_padded", "maybe_cut": True}))
        self.assertEqual(c, {"had_outer_whitespace": True, "has_inner_whitespace": False, "same_length_as_old": True,
                             "same_char_kinds_as_old": True, "same_value_as_old": False})
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = "abc"
        c = v.key_check("DATA_GO_KR_SERVICE_KEY_2")
        self.assertEqual((c["same_length_as_old"], c["same_char_kinds_as_old"]), (False, False))
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = "Abc123%2B%2F%3D%3D"
        self.assertTrue(v.key_check("DATA_GO_KR_SERVICE_KEY_2")["same_value_as_old"])
        text = json.dumps(v.key_check("DATA_GO_KR_SERVICE_KEY_2"))
        for bit in ("Abc", "123", "18", "10"):
            self.assertNotIn(bit, text)

    def test_refused_key_is_a_failure_not_zero(self):
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = "NEWKEY"
        for answer in ({"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}},
                       {"header": {"resultCode": "20", "resultMsg": "SERVICE ACCESS DENIED ERROR."}}):
            code, out = v.run(args(), get_json=lambda url, **kw: answer, sleep=lambda s: None, today=TODAY)
            self.assertEqual(code, 2)
            self.assertTrue(out["error"].startswith("AuthError"), out)

        def http_error(url, **kw):
            raise RuntimeError(f"HTTP 401 for {url}?serviceKey=NEWKEY (SERVICE_KEY_IS_NOT_REGISTERED_ERROR)")
        code, out = v.run(args(), get_json=http_error, sleep=lambda s: None, today=TODAY)
        self.assertEqual((code, out["error"]), (2, "AuthError: 등록되지 않은 키"))
        self.assertEqual(out["key_secret"], "DATA_GO_KR_SERVICE_KEY_2")

    def test_probe_codes_and_auth_come_from_header_or_error_only(self):
        """정상 응답의 제품 글에 든 영문 낱말·'SERVICE ACCESS DENIED' 같은 글은 코드·거절로 읽지 않는다."""
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = "NEWKEY"

        class R:
            def __init__(self, text, status=200):
                self.text, self.status_code = text, status

            def json(self):
                return json.loads(self.text)

        normal = R(json.dumps(page([item("200000001", ITEM_ENG_NAME="ACETAMINOPHEN_TABLETS", NOTE="SERVICE ACCESS DENIED")], 1)))
        xml_ok = R("<response><header><resultCode>00</resultCode><resultMsg>NORMAL SERVICE.</resultMsg></header><body><items><item>"
                   "<DMF_NO>1</DMF_NO><INGR_ENG>MAGNESIUM_STEARATE SERVICE_KEY_IS_NOT_REGISTERED_ERROR</INGR_ENG></item></items>"
                   "<totalCount>1</totalCount></body></response>")
        refused = R('{"header": {"resultCode": "30", "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}')
        http500 = R("<html>INTERNAL_SERVER_ERROR</html>", 500)
        g = lambda ans: (lambda url, **kw: ans)   # noqa: E731
        for ans in (normal, xml_ok):
            r = v.probe_one("dmf", v.PROBES["dmf"][1], "NEWKEY", http_get=g(ans))
            self.assertEqual((r["ok"], r["codes"], r.get("auth"), r.get("error")), (True, [], None, None), r)
            self.assertNotIn("ACETAMINOPHEN", json.dumps(r)); self.assertNotIn("MAGNESIUM", json.dumps(r))
        r = v.probe_one("dmf", v.PROBES["dmf"][1], "NEWKEY", http_get=g(refused))
        self.assertEqual((r["ok"], r["auth"], r["codes"]), (False, True, ["SERVICE_KEY_IS_NOT_REGISTERED_ERROR"]))
        r = v.probe_one("dmf", v.PROBES["dmf"][1], "NEWKEY", http_get=g(http500))
        self.assertEqual((r["ok"], r["error"], r["codes"], r.get("auth")), (False, "HTTP 500", ["INTERNAL_SERVER_ERROR"], None))

    def test_probe_reports_names_numbers_and_dates_only(self):
        os.environ["DATA_GO_KR_SERVICE_KEY_2"] = "NEWKEY"

        class R:
            def __init__(self, text, status=200):
                self.text, self.status_code = text, status

            def json(self):
                return json.loads(self.text)

        answers = {
            "validity": R(json.dumps(page([item("200000001"), item("200000002", renew="")], 40000))),
            "dmf": R("<response><header><resultCode>00</resultCode></header><body><items><item><DMF_NO>1</DMF_NO><REG_DT>20200101</REG_DT>"
                     "<APPLICANT>가상제약(주)</APPLICANT></item></items><totalCount>9</totalCount></body></response>"),
            "quasi": R("<OpenAPI_ServiceResponse><cmmMsgHeader><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
                       "</cmmMsgHeader></OpenAPI_ServiceResponse>"),
        }
        by_url = {u: answers[n] for n, (_d, u) in v.PROBES.items()}
        by_url[v.CONTROL[1]] = answers["validity"]
        code, out = v.run(args(mode="probe"), http_get=lambda url, **kw: by_url[url], today=TODAY)
        self.assertEqual(code, 2)
        pv, pd, pq = (out["probes"][n] for n in ("validity", "dmf", "quasi"))
        self.assertEqual((pv["ok"], pv["total"], pv["keys"]["RENEW_X"]["filled"], pv["date_samples"][0]), (True, 40000, 1, {"VALID_X": "20270930", "RENEW_X": "20270331"}))
        self.assertEqual((pd["ok"], pd["format"], pd["total"], sorted(pd["keys"])), (True, "xml", 9, ["APPLICANT", "DMF_NO", "REG_DT"]))
        self.assertEqual((pq["ok"], pq["error"], pq["auth"]), (False, "등록되지 않은 키", True))
        self.assertEqual((out["controls"]["permit_with_this_key"]["ok"], out["controls"]["permit_with_this_key"]["dataset"]), (True, "15095677"))
        self.assertNotIn("date_samples", out["controls"]["permit_with_this_key"])
        text = json.dumps(out, ensure_ascii=False)
        for secret in ("NEWKEY", "가상제약", "1234567890", "200000001"):
            self.assertNotIn(secret, text)
        self.assertEqual(v.run(args(mode="probe", apply=True), http_get=lambda url, **kw: by_url[url], today=TODAY)[0], 2)


class Contract(unittest.TestCase):
    SQL = (ROOT / "web/migrations/245_mfds_permit_validity.sql").read_text(encoding="utf-8")
    DOWN = (ROOT / "web/migrations/rollback/245_mfds_permit_validity_down.sql").read_text(encoding="utf-8")
    WF = (ROOT / ".github/workflows/grm-mfds-validity-sync.yml").read_text(encoding="utf-8")

    def test_rpc_names_match(self):
        for fn in ("mfds_permit_validity_upsert", "mfds_permit_validity_finish"):
            self.assertIn(f"function public.{fn}(", self.SQL)
            self.assertIn(f"grant execute on function public.mfds_permit_validity_upsert(jsonb, date), public.mfds_permit_validity_finish(date, integer, integer) to service_role", self.SQL)
        for col in ("item_seq", "valid_until", "valid_until_raw", "renew_due", "renew_due_raw", "content_sha"):
            self.assertIn(col + " ", self.SQL)

    def test_256_finish_takes_item_seqs(self):
        sql = (ROOT / "web/migrations/256_mfds_permit_validity_no_rewrite.sql").read_text(encoding="utf-8")
        self.assertIn("function public.mfds_permit_validity_finish(p_today date, p_total integer, p_distinct integer, p_seqs text[])", sql)
        self.assertIn("drop function if exists public.mfds_permit_validity_finish(date, integer, integer);", sql)
        self.assertIn("where v.item_seq = x.item_seq and (v.content_sha <> x.content_sha or v.gone_on is not null);", sql)   # 같은 줄은 쓰지 않는다
        self.assertNotIn("do update set", sql.split("function public.mfds_permit_validity_upsert", 1)[1].split("$$;", 1)[0])   # 잠금도 남기지 않는다
        self.assertIn('"p_seqs": sorted(r["item_seq"] for r in vals)', (ROOT / "mfds_validity_sync.py").read_text(encoding="utf-8"))

    def test_no_guessing_from_permit_date(self):
        code = re.sub(r"--[^\n]*", "", self.SQL)
        self.assertNotIn("item_permit_date", code)
        self.assertNotIn("interval '5 year", code)

    def test_rollback_undoes_both_patches(self):
        for s in ("-- 245 품목허가 갱신 신청 기한", "-- 245: 의약품 품목 유효기간 정보를 끝까지 받은 시각"):
            self.assertIn(s, self.SQL)
            self.assertIn(s, self.DOWN)
        self.assertIn("drop table if exists public.mfds_permit_validity", self.DOWN)

    def test_schedule_is_off_by_default_and_survey_by_hand(self):
        self.assertIn("vars.ENABLE_MFDS_VALIDITY_SYNC == 'true'", self.WF)
        self.assertIn("default: 'survey'", self.WF)
        self.assertNotIn("echo \"$DATA_GO_KR", self.WF)


if __name__ == "__main__":
    unittest.main()
