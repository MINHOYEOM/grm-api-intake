"""식약처 허가 자료 저장층(migration 221)과 받기 도구(mfds_permit_sync) 표적 시험."""
from __future__ import annotations

import argparse
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mfds_permit_sync as ps  # noqa: E402

MIG = ROOT / "web" / "migrations"
UP = (MIG / "221_mfds_permit_store.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "221_mfds_permit_store_down.sql").read_text(encoding="utf-8")
TABLES = ("mfds_permit_item", "mfds_ingredient_code", "mfds_permit_item_change", "mfds_permit_sync_state")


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
    "STORAGE_METHOD": "기밀용기, 실온보관", "VALID_TERM": "제조일로부터 36 개월", "CNSGN_MANUF": "",
    "BIZRNO": "0000000000",
    "EE_DOC_DATA": "<DOC title=\"효능효과\" type=\"EE\">…</DOC>", "NB_DOC_DATA": "<DOC>…</DOC>",
}


class Parse(unittest.TestCase):
    def test_coded_list_dedupes_and_keeps_order(self):
        self.assertEqual(ps.parse_coded_list(SAMPLE["INGR_NAME"]),
                         [("M040531", "젤라틴"), ("M204045", "포비돈K30"), ("M223556", "스테아르산마그네슘")])
        self.assertEqual(ps.parse_coded_list("[M218411]폴리에칠렌글리콜 4000|[M284425]에탄올(95)"),
                         [("M218411", "폴리에칠렌글리콜 4000"), ("M284425", "에탄올(95)")])
        self.assertEqual(ps.parse_coded_list(""), [])

    def test_entp_key(self):
        for raw, key in (("안국약품(주)", "안국약품"), ("(주)현진제약", "현진제약"), ("주식회사더유제약", "더유제약"),
                         ("(유)옥시레킷벤키저", "옥시레킷벤키저"), ("한국 코와 ㈜", "한국코와")):
            with self.subTest(raw):
                self.assertEqual(ps.entp_key(raw), key)

    def test_ingr_norm_matches_sql_rule(self):
        # SQL: lower(regexp_replace(p, '\s+', '', 'g'))
        self.assertIn(r"lower(regexp_replace(coalesce(p, ''), '\s+', '', 'g'))", UP)
        self.assertEqual(ps.ingr_norm("폴리에칠렌글리콜 4000"), "폴리에칠렌글리콜4000")
        self.assertEqual(ps.ingr_norm(" Carbomer 940 "), "carbomer940")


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
        self.assertIsNone(row["cancel_date"])          # 빈 문자열은 null(날짜 칸에 '' 를 보내지 않는다)
        self.assertIsNone(row["cnsgn_manuf"])
        self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", row["content_sha"]))

    def test_sha_changes_only_with_content(self):
        a = ps.to_row(SAMPLE)
        self.assertEqual(a["content_sha"], ps.to_row(dict(SAMPLE, BIZRNO="1111111111", NB_DOC_DATA="x"))["content_sha"])
        self.assertNotEqual(a["content_sha"], ps.to_row(dict(SAMPLE, CANCEL_NAME="취하"))["content_sha"])
        self.assertNotEqual(a["content_sha"], ps.to_row(dict(SAMPLE, INGR_NAME="[M040531]젤라틴"))["content_sha"])

    def test_rows_without_key_fields_are_not_stored(self):
        self.assertIsNone(ps.to_row(dict(SAMPLE, ITEM_SEQ="")))
        self.assertIsNone(ps.to_row(dict(SAMPLE, ITEM_SEQ="12a")))
        self.assertIsNone(ps.to_row(dict(SAMPLE, ENTP_NAME="")))

    def test_code_rows(self):
        rows = [ps.to_row(SAMPLE)]
        self.assertEqual([c["m_code"] for c in ps.code_rows(rows)], ["M040262", "M040531", "M204045", "M223556"])


class _Stub:
    def __init__(self, pages, total):
        self.pages, self.total, self.calls = pages, total, []

    def __call__(self, url, params, timeout, retries):
        self.calls.append(dict(params))
        items = self.pages[params["pageNo"] - 1] if params["pageNo"] <= len(self.pages) else []
        return {"body": {"items": items, "totalCount": self.total}}


class _Store:
    def __init__(self):
        self.saved, self.state = [], {}

    def save(self, rows, *, record_new):
        self.saved.append((len(rows), record_new))
        return {"new": len(rows), "changed": 0, "same": 0, "codes": 0}

    def get_state(self, job):
        return self.state.get(job, {})

    def set_state(self, job, state):
        self.state[job] = state


def _args(**kw):
    base = dict(mode="firm", entp_name="가상제약(주)", since="", until="", max_pages=0, delay=0,
                restart=False, no_record_new=False)
    base.update(kw)
    return argparse.Namespace(**base)


class Run(unittest.TestCase):
    def setUp(self):
        import os
        self._old = os.environ.get("DATA_GO_KR_SERVICE_KEY")
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "SECRETKEY123"

    def tearDown(self):
        import os
        if self._old is None:
            os.environ.pop("DATA_GO_KR_SERVICE_KEY", None)
        else:
            os.environ["DATA_GO_KR_SERVICE_KEY"] = self._old

    def test_firm_mode_pages_and_never_prints_key_or_bizrno(self):
        p1 = [dict(SAMPLE, ITEM_SEQ=str(198700000 + i)) for i in range(ps.PAGE_SIZE)]
        p2 = [dict(SAMPLE, ITEM_SEQ="199900001", CANCEL_NAME="취하")]
        stub = _Stub([p1, p2], ps.PAGE_SIZE + 1)
        res = ps.run(_args(), get_json=stub, sleep=lambda s: None)
        self.assertEqual(res["pages"], 2)
        self.assertEqual(res["summary"]["rows"], ps.PAGE_SIZE + 1)
        self.assertEqual(res["summary"]["status"], {"정상": ps.PAGE_SIZE, "취하": 1})
        self.assertEqual(stub.calls[0]["entp_name"], "가상제약(주)")
        dumped = json.dumps(res, ensure_ascii=False)
        self.assertNotIn("SECRETKEY123", dumped)
        self.assertNotIn("0000000000", dumped)

    def test_delta_uses_change_window_on_detail_and_counts_out_of_window(self):
        rows = [dict(SAMPLE, ITEM_SEQ="198700001", CHANGE_DATE="20261210"),
                dict(SAMPLE, ITEM_SEQ="198700002", CHANGE_DATE="20250101")]
        stub = _Stub([rows], 2)
        res = ps.run(_args(mode="delta", since="2026-12-01", until="2026-12-28"), get_json=stub, sleep=lambda s: None)
        self.assertEqual(stub.calls[0]["start_change_date"], "20261201")
        self.assertEqual(stub.calls[0]["end_change_date"], "20261228")
        self.assertEqual(res["summary"]["change_date_in_window"], 1)
        self.assertEqual(res["summary"]["change_date_out_of_window"], 1)

    def test_full_mode_resumes_from_saved_page(self):
        store = _Store()
        store.state["full"] = {"next_page": 2}
        p = [[dict(SAMPLE, ITEM_SEQ=str(198700000 + i)) for i in range(ps.PAGE_SIZE)]] * 3
        stub = _Stub(p, ps.PAGE_SIZE * 3)
        res = ps.run(_args(mode="full", no_record_new=True), get_json=stub, store=store, sleep=lambda s: None)
        self.assertEqual([c["pageNo"] for c in stub.calls], [2, 3])
        self.assertEqual(store.state["full"]["next_page"], 1)       # 끝까지 갔으면 다음은 처음부터
        self.assertTrue(all(rn is False for _n, rn in store.saved))
        self.assertEqual(res["pages"], 2)

    def test_full_failure_keeps_resume_point(self):
        store = _Store()
        p1 = [dict(SAMPLE, ITEM_SEQ=str(198700000 + i)) for i in range(ps.PAGE_SIZE)]

        def flaky(url, params, timeout, retries):
            if params["pageNo"] == 2:
                raise RuntimeError(f"timeout {url}?serviceKey={params['serviceKey']}")
            return {"body": {"items": p1, "totalCount": ps.PAGE_SIZE * 3}}
        with self.assertRaises(RuntimeError) as cm:
            ps.run(_args(mode="full", restart=True), get_json=flaky, store=store, sleep=lambda s: None)
        self.assertNotIn("SECRETKEY123", str(cm.exception))
        self.assertEqual(store.state["full"]["next_page"], 2)


class Migration(unittest.TestCase):
    def test_tables_rls_on_and_client_roles_revoked(self):
        n = _norm(UP)
        for t in TABLES:
            with self.subTest(t):
                self.assertIn(f"alter table public.{t} enable row level security", n)
                self.assertIn(f"public.{t}", n.split("revoke all on public.mfds_permit_item")[1].split(";")[0]
                              if t != "mfds_permit_item" else n)
        self.assertRegex(n, r"revoke all on public\.mfds_permit_item, .*from public, anon, authenticated;")
        self.assertNotIn("create policy", n)

    def test_no_grant_to_anon(self):
        self.assertNotRegex(_norm(UP), r"grant [^;]*\banon\b")

    def test_write_functions_service_role_only(self):
        n = _norm(UP)
        for sig in ("mfds_permit_upsert(jsonb, boolean)", "mfds_ingredient_code_upsert(jsonb)"):
            with self.subTest(sig):
                self.assertIn(f"grant execute on function public.{sig} to service_role;", n)
                self.assertIn(f"revoke all on function public.{sig} from public, anon, authenticated;", n)

    def test_read_functions_definer_with_search_path(self):
        n = _norm(UP)
        for fn in ("mfds_permit_items_for_firm", "mfds_permit_item_detail", "mfds_permit_items_by_ingredient"):
            with self.subTest(fn):
                body = n[n.index(f"create or replace function public.{fn}("):]
                body = body[:body.index("$$;")]
                self.assertIn("security definer", body)
                self.assertIn("set search_path = public", body)
                self.assertIn("statement_timeout", body)

    def test_no_bizrno_or_documents_in_schema(self):
        n = _norm(UP)
        for word in ("bizrno text", "doc_data", "ee_doc"):
            self.assertNotIn(word, n)

    def test_store_fields_match_tool_map(self):
        n = _norm(UP)
        create = n[n.index("create table if not exists public.mfds_permit_item ("):]
        create = create[:create.index(");")]
        for col in list(ps.FIELD_MAP.values()) + ["entp_key", "main_codes", "ingr_codes", "content_sha"]:
            self.assertRegex(create, rf"\b{col}\b", col)
        tracked = n[n.index("tracked constant text[] := array["):]
        tracked = tracked[:tracked.index("];")]
        for col in ps.FIELD_MAP.values():
            if col != "item_seq":
                self.assertIn(f"'{col}'", tracked, col)

    def test_rollback_drops_everything(self):
        d = _norm(DOWN)
        for t in TABLES:
            self.assertIn(f"drop table if exists public.{t}", d)
        for fn in ("mfds_permit_upsert", "mfds_ingredient_code_upsert", "mfds_permit_items_for_firm",
                   "mfds_permit_item_detail", "mfds_permit_items_by_ingredient", "mfds_ingr_norm"):
            self.assertIn(f"drop function if exists public.{fn}(", d)


if __name__ == "__main__":
    unittest.main()
