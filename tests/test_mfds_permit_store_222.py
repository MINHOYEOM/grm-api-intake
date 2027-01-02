"""식약처 허가 자료 저장층(migration 222)과 받기 도구(mfds_permit_sync)·워크플로 표적 시험.

조용히 빠지는 곳(①오류 응답 ②끊김·빈 쪽 ③받는 동안 밀림)은 일부러 깨뜨려서 잡히는지 본다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import textwrap
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mfds_permit_sync as ps  # noqa: E402

MIG = ROOT / "web" / "migrations"
UP = (MIG / "222_mfds_permit_store.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "222_mfds_permit_store_down.sql").read_text(encoding="utf-8")
WF = (ROOT / ".github" / "workflows" / "grm-mfds-permit-sync.yml").read_text(encoding="utf-8")
TABLES = ("mfds_permit_item", "mfds_ingredient_code", "mfds_permit_item_change", "mfds_permit_sync_state")
TODAY = date(2026, 12, 28)


def _norm(sql: str) -> str:
    return " ".join("\n".join(x.split("--", 1)[0] for x in sql.splitlines()).split()).lower()


# 실측 응답(실행 52248135514) 모양 그대로. BIZRNO 는 가짜 값.
SAMPLE = {
    "ITEM_SEQ": "198700641", "ITEM_NAME": "가상정250밀리그램(산화마그네슘)", "ENTP_NAME": "가상제약(주)",
    "ENTP_NO": "1335", "CANCEL_NAME": "정상", "CANCEL_DATE": "", "ITEM_PERMIT_DATE": "19870101",
    "CHANGE_DATE": "20161215", "ETC_OTC_CODE": "일반의약품",
    "MATERIAL_NAME": "총량 : 1정(290밀리그램) 중|성분명 : 산화마그네슘|분량 : 250|단위 : 밀리그램|규격 : USP|성분정보 :",
    "MAIN_ITEM_INGR": "[M040262]산화마그네슘",
    "INGR_NAME": "[M040531]젤라틴|[M204045]포비돈K30|[M223556]스테아르산마그네슘|[M223556]스테아르산마그네슘",
    "GBN_NAME": "용법용량변경, 2016-03-15/사용상주의사항변경(부작용포함), 2016-03-15",
    "CHART": "흰색의 원형 정제", "MAIN_INGR_ENG": "Magnesium Oxide",
    "STORAGE_METHOD": "기밀용기, 실온보관", "VALID_TERM": "제조일로부터 36 개월", "CNSGN_MANUF": "",
    "BIZRNO": "0000000000",
    "EE_DOC_DATA": "<DOC title=\"효능효과\" type=\"EE\">…</DOC>", "NB_DOC_DATA": "<DOC>…</DOC>",
}
OK_HEADER = {"resultCode": "00", "resultMsg": "NORMAL SERVICE."}


def _items(n, start=198700000, **kw):
    return [dict(SAMPLE, ITEM_SEQ=str(start + i), **kw) for i in range(n)]


def _ok(items, total):
    return {"header": OK_HEADER, "body": {"items": items, "totalCount": total, "pageNo": 1}}


class Parse(unittest.TestCase):
    def test_coded_list_dedupes_and_keeps_order(self):
        self.assertEqual(ps.parse_coded_list(SAMPLE["INGR_NAME"]),
                         [("M040531", "젤라틴"), ("M204045", "포비돈K30"), ("M223556", "스테아르산마그네슘")])
        self.assertEqual(ps.parse_coded_list("[M218411]폴리에칠렌글리콜 4000|[M284425]에탄올(95)"),
                         [("M218411", "폴리에칠렌글리콜 4000"), ("M284425", "에탄올(95)")])
        self.assertEqual(ps.parse_coded_list(""), [])

    def test_uncoded_excipients_are_kept(self):
        raw = "[M040531]젤라틴|카보머 940|정제수|[M040531]젤라틴|정제수"
        self.assertEqual(ps.parse_uncoded(raw), ["카보머940", "정제수"])
        row = ps.to_row(dict(SAMPLE, INGR_NAME=raw))
        self.assertEqual(row["ingr_codes"], ["M040531"])
        self.assertEqual(row["ingr_uncoded"], ["카보머940", "정제수"])

    def test_entp_key(self):
        for raw, key in (("안국약품(주)", "안국약품"), ("(주)현진제약", "현진제약"), ("주식회사더유제약", "더유제약"),
                         ("(유)옥시레킷벤키저", "옥시레킷벤키저"), ("한국 코와 ㈜", "한국코와")):
            with self.subTest(raw):
                self.assertEqual(ps.entp_key(raw), key)

    def test_norm_rules_are_the_same_text_as_sql(self):
        self.assertIn(r"lower(regexp_replace(coalesce(p, ''), '\s+', '', 'g'))", UP)
        self.assertIn(f"regexp_replace(coalesce(p, ''), '{ps._ENTP_STRIP_RE.pattern}', '', 'g')", UP)
        self.assertEqual(ps.ingr_norm("폴리에칠렌글리콜 4000"), "폴리에칠렌글리콜4000")
        self.assertEqual(ps.ingr_norm(" Carbomer 940 "), "carbomer940")


class Response(unittest.TestCase):
    """① 식약처가 오류를 정상 응답 꼴로 줄 때."""

    def test_error_code_without_body_is_an_error_not_zero_rows(self):
        for bad in ({"header": {"resultCode": "30", "resultMsg": "SERVICE KEY IS NOT REGISTERED ERROR."}},
                    {"response": {"header": {"resultCode": "22", "resultMsg": "LIMITED NUMBER OF SERVICE REQUESTS"}}},
                    # 오류 코드인데 body 는 정상 꼴(0건) — resultCode 를 안 보면 '0건 성공'으로 읽힌다
                    {"header": {"resultCode": "99", "resultMsg": "UNKNOWN ERROR"},
                     "body": {"items": [], "totalCount": 0}},
                    {"header": OK_HEADER},                                       # body 없음
                    {"header": OK_HEADER, "body": {"items": []}},               # totalCount 없음
                    {"header": OK_HEADER, "body": {"items": [], "totalCount": "x"}},
                    ["not", "a", "dict"]):
            with self.subTest(bad), self.assertRaises(ps.PermitApiError):
                ps.parse_response(bad)

    def test_nodata_and_normal(self):
        self.assertEqual(ps.parse_response({"header": {"resultCode": "03", "resultMsg": "NODATA_ERROR"}}), ([], 0))
        items, total = ps.parse_response(_ok({"item": dict(SAMPLE)}, 1))
        self.assertEqual((len(items), total), (1, 1))

    def test_masks_key_in_transport_errors(self):
        def boom(url, params, timeout, retries):
            raise RuntimeError(f"timeout {url}?serviceKey={params['serviceKey']}")
        with self.assertRaises(ps.PermitApiError) as cm:
            ps.fetch_page("SECRETKEY123", 1, get_json=boom)
        self.assertNotIn("SECRETKEY123", str(cm.exception))


class Row(unittest.TestCase):
    def test_row_never_holds_bizrno_or_documents(self):
        row = ps.to_row(SAMPLE)
        dumped = json.dumps(row, ensure_ascii=False)
        self.assertNotIn("0000000000", dumped)
        self.assertNotIn("DOC", dumped)
        self.assertNotIn("bizrno", {k.lower() for k in row})

    def test_row_fields(self):
        row = ps.to_row(SAMPLE)
        self.assertEqual(row["entp_key"], "가상제약")
        self.assertEqual(row["main_codes"], ["M040262"])
        self.assertEqual(row["ingr_codes"], ["M040531", "M204045", "M223556"])
        self.assertEqual(row["item_permit_date"], "1987-01-01")
        self.assertIsNone(row["cancel_date"])
        self.assertIsNone(row["cnsgn_manuf"])
        self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", row["content_sha"]))

    def test_long_values_are_kept_whole(self):
        long_name = "가" * 900
        row = ps.to_row(dict(SAMPLE, ITEM_NAME=long_name, INGR_NAME="[M040531]" + "나" * 400))
        self.assertEqual(row["item_name"], long_name)
        self.assertNotRegex(_norm(UP), r"check \(char_length\(")      # 저장층에 길이 제한을 두지 않는다

    def test_sha_changes_only_with_content(self):
        a = ps.to_row(SAMPLE)
        self.assertEqual(a["content_sha"], ps.to_row(dict(SAMPLE, BIZRNO="1111111111", NB_DOC_DATA="x"))["content_sha"])
        self.assertNotEqual(a["content_sha"], ps.to_row(dict(SAMPLE, CANCEL_NAME="취하"))["content_sha"])
        self.assertNotEqual(a["content_sha"], ps.to_row(dict(SAMPLE, INGR_NAME="[M040531]젤라틴"))["content_sha"])

    def test_rows_without_key_fields_are_not_stored(self):
        self.assertIsNone(ps.to_row(dict(SAMPLE, ITEM_SEQ="")))
        self.assertIsNone(ps.to_row(dict(SAMPLE, ITEM_SEQ="12a")))
        self.assertIsNone(ps.to_row(dict(SAMPLE, ENTP_NAME="")))


class _Stub:
    """pages[i] = i+1쪽의 줄. total 은 고정값 또는 쪽 번호 → 값 함수."""

    def __init__(self, pages, total, broken=None):
        self.pages, self.total, self.calls, self.broken = pages, total, [], broken or {}

    def __call__(self, url, params, timeout, retries):
        self.calls.append(dict(params))
        p = params["pageNo"]
        if p in self.broken:
            return self.broken[p]
        items = self.pages[p - 1] if p <= len(self.pages) else []
        total = self.total(p) if callable(self.total) else self.total
        return _ok(items, total)


class _Store:
    def __init__(self, fail_every=None):
        self.saved, self.state, self.db = [], {}, {}
        self.fail_every = fail_every

    def save(self, rows, *, record_new, today):
        self.saved.append((len(rows), record_new, today))
        failed = [r["item_seq"] for r in rows if self.fail_every and r["item_seq"] in self.fail_every]
        for r in rows:
            if r["item_seq"] not in failed:
                self.db[r["item_seq"]] = today
        return {"new": len(rows) - len(failed), "changed": 0, "same": 0, "codes": 0,
                "n_failed": len(failed), "failed": failed,
                "failed_why": [{"item_seq": s, "sqlstate": "23514", "constraint": "mfds_permit_item_item_seq_check",
                                "column": None} for s in failed]}

    def seen_since(self, since):
        return sum(1 for d in self.db.values() if d >= since)

    def get_state(self, job):
        return json.loads(json.dumps(self.state.get(job, {})))

    def set_state(self, job, state):
        self.state[job] = json.loads(json.dumps(state))


def _args(**kw):
    base = dict(mode="firm", entp_name="가상제약(주)", since="", until="", max_pages=0, delay=0,
                restart=False, no_record_new=False)
    base.update(kw)
    return argparse.Namespace(**base)


def _run(args, stub, store=None):
    return ps.run(args, get_json=stub, store=store, sleep=lambda s: None, today=TODAY)


class Run(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("DATA_GO_KR_SERVICE_KEY")
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "SECRETKEY123"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("DATA_GO_KR_SERVICE_KEY", None)
        else:
            os.environ["DATA_GO_KR_SERVICE_KEY"] = self._old

    def test_firm_mode_pages_and_never_prints_key_or_bizrno(self):
        stub = _Stub([_items(ps.PAGE_SIZE), _items(1, 199900001, CANCEL_NAME="취하")], ps.PAGE_SIZE + 1)
        res = _run(_args(), stub)
        self.assertTrue(res["ok"])
        self.assertEqual(res["pages"], 2)
        self.assertEqual(res["summary"]["status"], {"정상": ps.PAGE_SIZE, "취하": 1})
        self.assertEqual(stub.calls[0]["entp_name"], "가상제약(주)")
        dumped = json.dumps(res, ensure_ascii=False)
        self.assertNotIn("SECRETKEY123", dumped)
        self.assertNotIn("0000000000", dumped)

    def test_delta_window_and_kst_date_to_store(self):
        stub = _Stub([[dict(SAMPLE, ITEM_SEQ="198700001", CHANGE_DATE="20261210"),
                       dict(SAMPLE, ITEM_SEQ="198700002", CHANGE_DATE="20250101")]], 2)
        store = _Store()
        res = _run(_args(mode="delta", since="2026-12-01", until="2026-12-28"), stub, store)
        self.assertEqual(stub.calls[0]["start_change_date"], "20261201")
        self.assertEqual(stub.calls[0]["end_change_date"], "20261228")
        self.assertEqual(res["summary"]["change_date_in_window"], 1)
        self.assertEqual(res["summary"]["change_date_out_of_window"], 1)
        self.assertEqual(store.saved[0][2], "2026-12-28")
        self.assertEqual(store.state["delta"]["last_ok"]["until"], "2026-12-28")

    # ---- ① 오류 응답을 성공으로 기록하지 않는다 ----
    def test_break1_error_response_does_not_move_delta(self):
        store = _Store()
        store.state["delta"] = {"last_ok": {"until": "2026-12-20"}}
        stub = _Stub([], 0, broken={1: {"header": {"resultCode": "30", "resultMsg": "KEY ERROR"}}})
        res = _run(_args(mode="delta"), stub, store)
        self.assertFalse(res["ok"])
        self.assertIn("PermitApiError", res["error"])
        self.assertEqual(store.state["delta"]["last_ok"]["until"], "2026-12-20")   # 그대로
        self.assertFalse(store.state["delta"]["last_run"]["ok"])
        self.assertEqual(stub.calls[0]["start_change_date"], "20261217")           # 지난 끝날-3일

    def test_break1_error_response_does_not_reset_full(self):
        store = _Store()
        store.state["full"] = {"next_page": 3, "started_on": "2026-12-27"}
        stub = _Stub([], 0, broken={3: {"header": {"resultCode": "22", "resultMsg": "LIMITED"}}})
        res = _run(_args(mode="full"), stub, store)
        self.assertFalse(res["ok"])
        self.assertEqual(store.state["full"]["next_page"], 3)
        self.assertEqual(store.state["full"]["started_on"], "2026-12-27")

    # ---- ② 끊김·빈 쪽 ----
    def test_break2_short_delta_does_not_move(self):
        # 1,200줄인데 첫 쪽 500줄 뒤 2쪽이 비었다.
        store = _Store()
        store.state["delta"] = {"last_ok": {"until": "2026-12-20"}}
        stub = _Stub([_items(ps.PAGE_SIZE), []], 1200)
        res = _run(_args(mode="delta"), stub, store)
        self.assertFalse(res["ok"])
        self.assertIn("2쪽이 비었다", res["error"])
        self.assertEqual(store.state["delta"]["last_ok"]["until"], "2026-12-20")

    def test_break2_max_pages_cut_delta_does_not_move(self):
        store = _Store()
        store.state["delta"] = {"last_ok": {"until": "2026-12-20"}}
        stub = _Stub([_items(ps.PAGE_SIZE), _items(ps.PAGE_SIZE, 198800000)], ps.PAGE_SIZE * 2)
        res = _run(_args(mode="delta", max_pages=1), stub, store)
        self.assertFalse(res["ok"])
        self.assertIn("끊김", res["error"])
        self.assertEqual(store.state["delta"]["last_ok"]["until"], "2026-12-20")

    def test_break2_rows_fewer_than_total_on_last_page(self):
        stub = _Stub([_items(3)], 5)          # 마지막(유일한) 쪽에 5줄 중 3줄만
        res = _run(_args(mode="delta", since="2026-12-01", until="2026-12-28"), stub, _Store())
        self.assertFalse(res["ok"])
        self.assertIn("받은 줄 3 < 전체 5", res["error"])

    def test_break2_empty_middle_page_keeps_full_point(self):
        store = _Store()
        stub = _Stub([_items(ps.PAGE_SIZE), []], ps.PAGE_SIZE * 3)
        res = _run(_args(mode="full", restart=True, no_record_new=True), stub, store)
        self.assertFalse(res["ok"])
        self.assertEqual(store.state["full"]["next_page"], 2)          # 1로 돌아가지 않는다

    def test_saved_row_failures_fail_the_run(self):
        store = _Store(fail_every={"198700001"})
        res = _run(_args(mode="delta", since="2026-12-01", until="2026-12-28"), _Stub([_items(3)], 3), store)
        self.assertFalse(res["ok"])
        self.assertEqual(res["saved"]["failed"], ["198700001"])
        self.assertNotIn("last_ok", store.state["delta"])
        # 실패 줄은 품목코드와 까닭으로 남는다. 성공한 줄은 그대로 저장된다.
        self.assertEqual(store.state["delta"]["last_run"]["failed"],
                         [{"item_seq": "198700001", "sqlstate": "23514",
                           "constraint": "mfds_permit_item_item_seq_check", "column": None}])
        self.assertEqual(res["saved"]["new"], 2)

    def test_failed_rows_are_fetched_again_next_delta(self):
        store = _Store(fail_every={"198700001"})
        store.state["delta"] = {"last_ok": {"until": "2026-12-25"}}
        first = _Stub([_items(3)], 3)
        _run(_args(mode="delta", until="2026-12-28"), first, store)
        self.assertEqual(store.state["delta"]["last_ok"]["until"], "2026-12-25")   # 실패면 옮기지 않는다
        store.fail_every = set()
        again = _Stub([_items(3)], 3)
        res = _run(_args(mode="delta", until="2026-12-29"), again, store)
        self.assertTrue(res["ok"])
        # 다음 판은 같은 지난 성공 끝날에서 다시 시작 → 실패한 줄을 다시 받는다
        self.assertEqual(again.calls[0]["start_change_date"], first.calls[0]["start_change_date"])
        self.assertIn("198700001", store.db)
        self.assertEqual(store.state["delta"]["last_ok"]["until"], "2026-12-29")

    def test_full_with_failed_rows_records_them_and_not_success(self):
        store = _Store(fail_every={"198700002"})
        res = _run(_args(mode="full", restart=True, no_record_new=True), _Stub([_items(3)], 3), store)
        self.assertFalse(res["ok"])
        self.assertNotIn("last_ok", store.state["full"])
        self.assertEqual(store.state["full"]["last_run"]["failed"][0]["item_seq"], "198700002")
        self.assertNotIn("last_ok", store.state.get("delta", {}))

    # ---- ③ 받는 동안 밀림 ----
    def test_break3_shifted_pages_caught_by_distinct_count(self):
        # 받는 동안 한 품목이 앞에 끼어 2쪽 첫 줄이 1쪽 끝 줄과 같아졌다 → 서로 다른 품목코드가 total 보다 적다.
        p1 = _items(ps.PAGE_SIZE)
        p2 = [p1[-1]] + _items(ps.PAGE_SIZE - 1, 198800000)
        store = _Store()
        res = _run(_args(mode="full", restart=True, no_record_new=True), _Stub([p1, p2], ps.PAGE_SIZE * 2), store)
        self.assertFalse(res["ok"])
        self.assertIn("서로 다른 품목코드", res["error"])
        self.assertFalse(store.state["full"]["last_run"]["ok"])
        self.assertNotIn("last_ok", store.state["full"])
        self.assertEqual(store.state["full"]["next_page"], 1)          # 다음 판은 처음부터 새로
        self.assertEqual(store.state.get("delta", {}), {})              # delta 씨앗도 심지 않는다

    def test_full_success_seeds_first_delta_from_start_day(self):
        store = _Store()
        stub = _Stub([_items(ps.PAGE_SIZE), _items(10, 198800000)], ps.PAGE_SIZE + 10)
        res = _run(_args(mode="full", restart=True, no_record_new=True), stub, store)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(store.state["full"]["last_ok"]["distinct"], ps.PAGE_SIZE + 10)
        self.assertIsNone(store.state["full"]["last_ok"]["missed_by_delta"])   # 첫 적재는 대조값 없음
        self.assertEqual(store.state["delta"]["last_ok"]["until"], "2026-12-28")
        # 다음 delta 는 full 시작일-3일부터
        stub2 = _Stub([[]], 0)
        _run(_args(mode="delta"), stub2, store)
        self.assertEqual(stub2.calls[0]["start_change_date"], "20261225")

    def test_full_resume_counts_distinct_in_db(self):
        store = _Store()
        store.state["full"] = {"next_page": 2, "started_on": "2026-12-27"}
        for s in range(198700000, 198700000 + ps.PAGE_SIZE):     # 어제 받은 1쪽
            store.db[str(s)] = "2026-12-27"
        stub = _Stub([_items(ps.PAGE_SIZE), _items(5, 198800000)], ps.PAGE_SIZE + 5)
        res = _run(_args(mode="full"), stub, store)
        self.assertEqual([c["pageNo"] for c in stub.calls], [2])
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["distinct_item_seq"], ps.PAGE_SIZE + 5)

    def test_monthly_full_records_what_delta_missed(self):
        store = _Store()
        store.state["delta"] = {"last_ok": {"until": "2026-12-27"}}
        res = _run(_args(mode="full", restart=True), _Stub([_items(4)], 4), store)
        self.assertTrue(res["ok"])
        self.assertEqual(store.state["full"]["last_ok"]["missed_by_delta"], 4)
        self.assertEqual(store.state["delta"]["last_ok"]["until"], "2026-12-27")   # 기존 delta 는 건드리지 않는다


class SurveyMode(unittest.TestCase):
    def setUp(self):
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "SECRETKEY123"

    def test_counts_without_storing_and_never_reads_bizrno(self):
        p = [dict(SAMPLE, ITEM_SEQ="1", ENTP_NAME="가상제약(주)", ENTP_NO="11"),     # 품목코드 형식 불량 → dropped
             dict(SAMPLE, ITEM_SEQ="198700001", ENTP_NAME="가상제약(주)", ENTP_NO="11",
                  INGR_NAME="[M999001]카보머940|카보머 934P|[X12]이상코드"),
             dict(SAMPLE, ITEM_SEQ="198700002", ENTP_NAME="가상제약 주식회사", ENTP_NO="22"),
             dict(SAMPLE, ITEM_SEQ="198700003", ENTP_NAME="빈번호약품", ENTP_NO=""),
             dict(SAMPLE, ITEM_SEQ="198700003", ENTP_NAME="빈번호약품", ENTP_NO="", ITEM_PERMIT_DATE="2026-13-40")]
        res = _run(_args(mode="survey"), _Stub([p], 5))
        s = res["survey"]
        self.assertEqual((s["received"], s["dropped_no_key_fields"], s["distinct_item_seq"], s["dup_item_seq"]),
                         (5, 1, 3, 1))
        self.assertEqual(s["firms_multi_entp_no"], 1)
        self.assertEqual((s["items_empty_entp_no"], s["firms_with_empty_entp_no"], s["firms_only_empty_entp_no"]),
                         (2, 1, 1))
        self.assertEqual(s["bad_date"]["item_permit_date"], 1)
        self.assertEqual(s["ingredient_pieces"]["ingr"]["bad_code"], 1)
        self.assertEqual(s["carbomer_codes"], 1)
        rep = res["_report"]
        self.assertEqual(rep["carbomer"]["M999001"]["names"], ["카보머940"])
        self.assertEqual(rep["carbomer"]["(코드 없음)"]["names"], ["카보머934p"])
        self.assertEqual(rep["examples_multi_entp_no"][0]["entp_key"], "가상제약")
        dumped = json.dumps(res, ensure_ascii=False)
        self.assertNotIn("0000000000", dumped)
        self.assertNotIn("SECRETKEY123", dumped)
        self.assertNotIn("가상제약", json.dumps(s, ensure_ascii=False))      # 로그용 숫자에는 이름이 없다

    def test_survey_refuses_store(self):
        with self.assertRaises(SystemExit):
            _run(_args(mode="survey"), _Stub([[]], 0), _Store())


class Migration(unittest.TestCase):
    def test_tables_rls_on_and_client_roles_revoked(self):
        n = _norm(UP)
        for t in TABLES:
            with self.subTest(t):
                self.assertIn(f"alter table public.{t} enable row level security", n)
        self.assertRegex(n, r"revoke all on public\.mfds_permit_item, .*from public, anon, authenticated;")
        self.assertNotIn("create policy", n)

    def test_no_grant_to_anon(self):
        self.assertNotRegex(_norm(UP), r"grant [^;]*\banon\b")

    def test_write_functions_service_role_only(self):
        n = _norm(UP)
        for sig in ("mfds_permit_upsert(jsonb, boolean, date)", "mfds_ingredient_code_upsert(jsonb, date)",
                    "mfds_permit_seen_since(date)"):
            with self.subTest(sig):
                self.assertIn(f"grant execute on function public.{sig} to service_role;", n)
                self.assertIn(f"revoke all on function public.{sig} from public, anon, authenticated;", n)
                self.assertNotRegex(n, rf"grant execute on function public\.{re.escape(sig)} to [^;]*authenticated")

    def test_read_functions_definer_jsonb_with_search_path(self):
        n = _norm(UP)
        for fn in ("mfds_permit_firm_search", "mfds_permit_items_for_firm", "mfds_permit_item_detail",
                   "mfds_permit_items_by_ingredient"):
            with self.subTest(fn):
                body = n[n.index(f"create or replace function public.{fn}("):]
                body = body[:body.index("$$;")]
                self.assertIn("returns jsonb", body)            # 한 값 → PostgREST 1000줄 자르기를 받지 않는다
                self.assertIn("security definer", body)
                self.assertIn("set search_path = public", body)
                self.assertIn("statement_timeout", body)

    def test_for_firm_requires_both_when_both_given(self):
        n = _norm(UP)
        body = n[n.index("create or replace function public.mfds_permit_items_for_firm("):]
        body = body[:body.index("$$;")]
        self.assertIn("and (nullif(p_entp_key, '') is null or i.entp_key = p_entp_key)", body)
        self.assertIn("i.entp_no = p_entp_no", body)
        self.assertNotRegex(body, r"\) or \(nullif\(p_entp_no")    # 이전의 '이름 또는 번호'가 남지 않게
        self.assertIn("'total'", body)
        self.assertIn("'entp_no', x.entp_no", body)
        self.assertIn("least(greatest(coalesce(p_limit, 200), 1), 500)", body)

    def test_change_key_is_content_based(self):
        n = _norm(UP)
        self.assertIn("change_key text not null unique", n)
        self.assertEqual(n.count("on conflict (change_key) do nothing"), 2)
        self.assertIn("concat_ws(':', r->>'item_seq', 'changed', coalesce(new_row->>'change_date', '-'), left(old_row->>'content_sha', 12), left(r->>'content_sha', 12))", n)
        self.assertNotIn("to_char(d", n)                       # 본 날은 번호에 넣지 않는다(다시 채워도 같은 번호)
        self.assertIn("'change_key', ch.change_key", n)

    def test_firm_search_by_number_groups_whole_firm_and_samples(self):
        n = _norm(UP)
        body = n[n.index("create or replace function public.mfds_permit_firm_search("):]
        body = body[:body.index("$$;")]
        self.assertIn("(q.k ~ '^[0-9]+$' and i.entp_no = q.k)", body)
        self.assertIn("join keys using (entp_key)", body)        # 번호로 찾아도 그 회사의 다른 번호까지
        self.assertIn("as sample_items", body)

    def test_for_firm_returns_screen_fields(self):
        n = _norm(UP)
        body = n[n.index("create or replace function public.mfds_permit_items_for_firm("):]
        body = body[:body.index("$$;")]
        for col in ("item_eng_name", "main_ingr_eng", "ingr_raw", "permit_kind", "make_material_flag", "chart"):
            self.assertIn(f"'{col}', x.{col}", body, col)

    def test_no_insert_file_link(self):
        self.assertNotIn("INSERT_FILE", ps.FIELD_MAP)
        self.assertNotIn("'ii'", _norm(UP))

    def test_kst_dates(self):
        n = _norm(UP)
        self.assertIn("(now() at time zone 'asia/seoul')::date", n)
        self.assertNotIn("current_date", n)

    def test_row_failure_does_not_abort_batch(self):
        n = _norm(UP)
        body = n[n.index("create or replace function public.mfds_permit_upsert("):]
        body = body[:body.index("$$;")]
        self.assertIn("exception when others then", body)
        self.assertIn("'n_failed'", body)
        # 까닭은 SQLSTATE·제약·칸 이름만(값 없음)
        self.assertIn("get stacked diagnostics e_state = returned_sqlstate, e_cons = constraint_name, e_col = column_name", body)
        self.assertNotIn("message_text", body)

    def test_no_bizrno_or_documents_in_schema(self):
        n = _norm(UP)
        for word in ("bizrno", "doc_data", "ee_doc"):
            self.assertNotIn(word, n)

    def test_store_fields_match_tool_map(self):
        n = _norm(UP)
        create = n[n.index("create table if not exists public.mfds_permit_item ("):]
        create = create[:create.index(");")]
        for col in list(ps.FIELD_MAP.values()) + list(ps.DERIVED_FIELDS) + ["content_sha"]:
            self.assertRegex(create, rf"\b{col}\b", col)
        tracked = n[n.index("tracked constant text[] := array["):]
        tracked = tracked[:tracked.index("];")]
        for col in list(ps.FIELD_MAP.values()) + list(ps.DERIVED_FIELDS):
            if col != "item_seq":
                self.assertIn(f"'{col}'", tracked, col)

    def test_rollback_drops_everything(self):
        d = _norm(DOWN)
        for t in TABLES:
            self.assertIn(f"drop table if exists public.{t}", d)
        for m in re.finditer(r"create or replace function public\.(\w+)\(", _norm(UP)):
            self.assertIn(f"drop function if exists public.{m.group(1)}(", d)


class Seen254(unittest.TestCase):
    """254: 바뀌지 않은 품목은 좁은 표(mfds_permit_seen)만 고친다. 크기·시간·뜻은 tests/sql/mfds_permit_seen.sql(CI)."""

    UP = _norm((MIG / "254_mfds_permit_seen.sql").read_text(encoding="utf-8"))
    DOWN = _norm((MIG / "rollback" / "254_mfds_permit_seen_down.sql").read_text(encoding="utf-8"))
    PREV = _norm((MIG / "230_member_signal_pub_cache.sql").read_text(encoding="utf-8"))

    @staticmethod
    def _fn(n: str, name: str) -> str:
        body = n[n.index(f"create or replace function public.{name}("):]
        return body[:body.index("$$;")]

    def test_same_row_touches_only_the_narrow_table(self):
        body = self._fn(self.UP, "mfds_permit_upsert")
        same = body[body.index("if old_sha is not null and old_sha = r->>'content_sha' then"):body.index("continue;")]
        self.assertIn("insert into public.mfds_permit_seen", same)
        self.assertNotIn("update public.mfds_permit_item", same)
        self.assertIn("where s.last_seen < excluded.last_seen", same)        # 같은 날·옛 날짜는 쓰지 않는다
        self.assertEqual(body.count("insert into public.mfds_permit_seen"), 2)  # 같은 품목·새/바뀐 품목 두 길

    def test_rest_of_upsert_is_230(self):
        """같은 품목의 길 말고는 230 본문 그대로(결과 모양·바뀐 칸 기록·회사 요약)."""
        new, old = self._fn(self.UP, "mfds_permit_upsert"), self._fn(self.PREV, "mfds_permit_upsert")
        self.assertEqual(new[new.index("insert into public.mfds_permit_item as t ("):new.index("insert into public.mfds_permit_seen as s (item_seq, last_seen) values (r->>'item_seq', d) on conflict (item_seq) do update set last_seen = excluded.last_seen where s.last_seen < excluded.last_seen; select to_jsonb(t) into new_row")],
                         old[old.index("insert into public.mfds_permit_item as t ("):old.index("select to_jsonb(t) into new_row")])
        self.assertEqual(new[new.index("select to_jsonb(t) into new_row"):], old[old.index("select to_jsonb(t) into new_row"):])
        self.assertNotIn("security definer", new)

    def test_seen_since_counts_the_narrow_table_and_no_delete(self):
        self.assertIn("select count(*)::integer from public.mfds_permit_seen where last_seen >= p_since", self._fn(self.UP, "mfds_permit_seen_since"))
        self.assertNotRegex(self.UP, r"\bdelete from\b")                      # 사라진 품목을 지우지 않는다
        self.assertIn("drop index if exists public.mfds_permit_item_last_seen_idx", self.UP)
        self.assertNotRegex(self.UP, r"create index[^;]*mfds_permit_seen")     # 날짜 색인은 HOT 을 막는다

    def test_grants(self):
        self.assertIn("alter table public.mfds_permit_seen enable row level security", self.UP)
        self.assertIn("revoke all on public.mfds_permit_seen from public, anon, authenticated", self.UP)
        self.assertIn("grant all on public.mfds_permit_seen to service_role", self.UP)
        for n in (self.UP, self.DOWN):
            for sig in ("mfds_permit_upsert(jsonb, boolean, date)", "mfds_permit_seen_since(date)"):
                self.assertIn(f"revoke all on function public.{sig} from public, anon, authenticated;", n)
                self.assertIn(f"grant execute on function public.{sig} to service_role;", n)

    def test_down_restores_230_body_and_dates_first(self):
        self.assertEqual(self._fn(self.DOWN, "mfds_permit_upsert"), self._fn(self.PREV, "mfds_permit_upsert"))
        self.assertLess(self.DOWN.index("update public.mfds_permit_item i set last_seen = s.last_seen"),
                        self.DOWN.index("drop table if exists public.mfds_permit_seen"))
        self.assertIn("create index if not exists mfds_permit_item_last_seen_idx", self.DOWN)


class Workflow(unittest.TestCase):
    def test_schedule_is_off_by_default_and_serialized(self):
        self.assertIn("vars.ENABLE_MFDS_PERMIT_SYNC == 'true'", WF)
        self.assertIn("group: mfds-backfill", WF)
        self.assertIn("cancel-in-progress: false", WF)

    def test_monthly_full_stays_out_of_the_intake_hours(self):
        """예약 전체 대조는 오전 칸(늦게 와도 수집 시간 밖), 그래도 KST 01:17~09:41 에 오면 변경분만 받고 빨갛게 끝난다."""
        import shutil
        import subprocess
        import tempfile

        # CI 에는 PyYAML 이 없다 — 글자로 잘라 낸다. 덩어리를 못 찾으면 index·assert 가 실패한다.
        crons = re.findall(r"^    - cron: '([^']+)'", WF[WF.index("\non:\n"):WF.index("\njobs:\n")], re.M)
        self.assertEqual(crons, ["37 9 * * *", "37 1 3 * *"])
        step = WF[WF.index("\n      - name: Run\n") + 1:]
        step = step[:step.index("\n      - name: ", 1)]
        env_part, body = step.split("\n        run: |\n")
        mode = re.findall(r"^          GRM_MODE: (.+)$", env_part, re.M)
        self.assertEqual(len(mode), 1)
        self.assertIn("github.event.schedule == '37 1 3 * *' && 'full'", mode[0])   # 칸 이름과 고르는 식이 같은 글
        body = textwrap.dedent(body)
        self.assertIn('if [ -n "$DEFERRED" ]; then echo "$DEFERRED" >> "$GITHUB_STEP_SUMMARY"; echo "::error::$DEFERRED"; exit 3; fi', body)
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash 없음")
        guard = body[body.index('DEFERRED=""'):body.index('case "$GRM_PAGE_DELAY"')]
        got = {}
        with tempfile.TemporaryDirectory() as d:
            shim = Path(d) / "date"
            shim.write_text('#!/bin/sh\ncase "$1" in +%H%M) echo "$FAKE" ;; *) echo "${FAKE%??}:${FAKE#??}" ;; esac\n', encoding="utf-8")
            shim.chmod(0o755)
            for event, mode, now in (("schedule", "full", "0316"), ("schedule", "full", "0117"), ("schedule", "full", "0941"),
                                     ("schedule", "full", "0942"), ("schedule", "full", "1037"), ("schedule", "full", "0116"),
                                     ("schedule", "delta", "0230"), ("workflow_dispatch", "full", "0316")):
                env = dict(os.environ, EVENT=event, GRM_MODE=mode, FAKE=now, PATH=d + os.pathsep + os.environ.get("PATH", ""))
                r = subprocess.run([bash, "-c", guard + 'echo "$GRM_MODE|${DEFERRED:+deferred}"'], env=env, capture_output=True, text=True, timeout=30)
                got[(event, mode, now)] = r.stdout.strip().splitlines()[-1]
        self.assertEqual(got, {
            ("schedule", "full", "0316"): "delta|deferred", ("schedule", "full", "0117"): "delta|deferred",
            ("schedule", "full", "0941"): "delta|deferred", ("schedule", "full", "0942"): "full|",
            ("schedule", "full", "1037"): "full|", ("schedule", "full", "0116"): "full|",
            ("schedule", "delta", "0230"): "delta|",                 # 변경분은 그대로
            ("workflow_dispatch", "full", "0316"): "full|"})         # 손으로 돌린 것은 막지 않는다

    def test_survey_never_applies_and_bizrno_not_logged(self):
        self.assertRegex(WF, r"survey\)\s+ARGS\+=\(--out")
        self.assertNotIn("BIZRNO", WF.upper().replace("# ", ""))

    def test_dispatch_default_is_no_store(self):
        self.assertRegex(WF, r"apply:\s*\n\s*description:[^\n]*\n\s*type: boolean\s*\n\s*default: false")


if __name__ == "__main__":
    unittest.main()
