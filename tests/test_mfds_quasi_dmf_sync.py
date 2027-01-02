"""253 의약외품·DMF 받기 도구 — 가짜 포털로. 저장 없는 survey, 키 중복, 다른 줄이면 넣기 전에 멈춤, 값이 결과에 남지 않음."""
import argparse
import json
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mfds_quasi_dmf_sync as q  # noqa: E402


def quasi(seq, name="가짜치약", entp="(주)가짜제약", cancel="정상", doc="<DOC/>"):
    return {"ITEM_SEQ": seq, "ITEM_NAME": name, "ENTP_NAME": entp, "ENTP_NO": "1234", "CANCEL_CODE_NAME": cancel,
            "CANCEL_DATE": "", "ITEM_PERMIT_DATE": "2010-03-04", "CLASS_NO": "32100", "CLASS_NO_NAME": "치약제",
            "PERMIT_KIND_CODE_NM": "신고", "EE_DOC_DATA": doc, "BIZRNO": "9999999999"}


def dmf(no, ingr="가짜성분", app="가짜제약(주)", maker="FAKE CHEM", country="인도"):
    return {"DMF_PERMIT_NO": no, "DMF_PERMIT_DATE": "2005-01-02", "ENTP_NAME": app, "INGR_KOR_NAME": ingr,
            "MNFCTR_NAME": maker, "MNFCTR_PLACE": "어딘가", "MANUF_COUNTRY_CODE_NM": country, "NOTICE_CODE": "A"}


def portal(pages, total=None):
    """pages: [[줄…], …] → get_json 가짜. 주소별로 같은 쪽들."""
    t = total if total is not None else sum(len(p) for p in pages)

    def get(url, params, **_kw):
        i = params["pageNo"] - 1
        return {"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
                             "body": {"totalCount": t, "items": pages[i] if i < len(pages) else []}}}
    return get


class FakeStore:
    def __init__(self, alive=()):
        self.calls = []
        self._alive = set(alive)

    def alive(self, table, col, keys):
        self.calls.append(("alive", {"table": table, "col": col, "keys": list(keys)}))
        return self._alive & set(keys)

    def permits(self):
        return {"200000001": (True, "가짜제약"), "200000002": (False, "다른제약")}

    def rpc(self, fn, body):
        self.calls.append((fn, body))
        if fn == "mfds_quasi_dmf_finish":
            return {"distinct": body["p_distinct"]}
        return {"new": len(body["p_rows"]), "changed": 0, "same": 0, "n_failed": 0}


def args(**kw):
    a = dict(mode="survey", dataset="quasi", apply=False, delay=0, max_pages=0, out="")
    a.update(kw)
    return argparse.Namespace(**a)


class QuasiDmfSync(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"DATA_GO_KR_SERVICE_KEY_2": "k" * 64}, clear=False)
        p.start()
        self.addCleanup(p.stop)
        q.PAGE_SIZE = 2
        self.addCleanup(setattr, q, "PAGE_SIZE", 500)

    def go(self, pages, store=None, **kw):
        return q.run(args(**kw), get_json=portal(pages), store=store, sleep=lambda s: None, today=date(2027, 1, 1))

    def test_survey_counts_duplicates_and_keeps_no_values(self):
        pages = [[quasi("200000001"), quasi("300000001")], [quasi("300000001"), quasi("300000002", doc="<OTHER/>")],
                 [quasi("300000002"), quasi("300000003", cancel="취하")]]
        code, out = self.go(pages, store=FakeStore())
        self.assertEqual(code, 0, out)
        s = out["datasets"]["quasi"]["survey"]
        self.assertEqual((s["rows"], s["distinct_keys"]), (6, 4))
        # 300000001 은 줄이 같고, 300000002 는 문서 칸만 달라 저장할 글은 같다. 두 번호 모두 쪽을 건너갔다
        self.assertEqual(s["dup"], {"keys": 2, "extra_rows": 2, "same_rows": 1, "same_stored": 2, "different_stored": 0, "across_pages": 2})
        self.assertEqual(s["labels"]["CANCEL_CODE_NAME"], {"정상": 5, "취하": 1})
        self.assertEqual(s["dropped_keys"], ["BIZRNO"])
        self.assertEqual(s["firms"]["entp"], {"firms": 1, "same_key_as_drug_firm": 1, "same_key_as_active_drug_firm": 1})
        self.assertEqual(s["item_seq_also_drug_permit"], 1)
        text = json.dumps(out, ensure_ascii=False)
        for v in ("가짜치약", "가짜제약", "300000001", "9999999999", "1234", "k" * 20):
            self.assertNotIn(v, text)

    def test_full_apply_stops_before_saving_when_one_key_has_different_rows(self):
        st = FakeStore()
        pages = [[quasi("300000001"), quasi("300000002")], [quasi("300000001", name="바뀐이름")]]
        code, out = self.go(pages, store=st, mode="full", apply=True)
        self.assertEqual(code, 2)
        self.assertIn("넣기 전에 멈춤", out["datasets"]["quasi"]["error"])
        self.assertEqual(st.calls, [])

    def pages_of(self, rows):
        q.PAGE_SIZE = 500
        return [rows[i:i + 500] for i in range(0, len(rows), 500)]

    def test_dmf_holds_blank_and_conflicting_numbers_and_keeps_stored_ones(self):
        good = [dmf(f"20200101-{i}-A-1") for i in range(600)]
        bad = [dmf("", ingr="빈번호성분", app="신청인비밀", maker="제조소비밀"),
               dmf("20190101-9-B-9", maker="제조소가"), dmf("20190101-9-B-9", maker="제조소나")]
        st = FakeStore(alive=["20190101-9-B-9"])
        code, out = self.go(self.pages_of(good + bad), store=st, mode="full", apply=True, dataset="dmf")
        self.assertEqual(code, 0, out)
        up = [b for f, b in st.calls if f == "mfds_dmf_upsert"]
        sent = [r["dmf_no"] for b in up for r in b["p_rows"]]
        self.assertEqual(len(sent), 600)
        self.assertNotIn("20190101-9-B-9", sent)                     # 하나를 고르지 않는다
        fin = st.calls[-1][1]
        self.assertEqual((fin["p_total"], fin["p_distinct"]), (603, 601))
        self.assertIn("20190101-9-B-9", fin["p_keys"])              # 이미 저장된 번호는 빠진 것으로 적지 않는다
        self.assertEqual(len(fin["p_keys"]), 601)
        h = out["datasets"]["dmf"]["held"]
        self.assertEqual((h["rows"], h["no_key_rows"], h["keys"], h["kept_stored"]), (3, 1, 1, 1))
        self.assertEqual(h["by_key"][0]["differs"], ["maker_name"])
        self.assertEqual(h["by_key"][0]["rows"], 2)
        self.assertEqual(h["no_key"], [{"dmf_no": None, "ingr_name": "빈번호성분", "reg_date": "2005-01-02", "maker_country": "인도"}])
        text = json.dumps(out, ensure_ascii=False)
        for v in ("신청인비밀", "제조소비밀", "제조소가", "제조소나", "가짜제약"):
            self.assertNotIn(v, text)

    def test_held_key_not_stored_is_not_sent_to_finish(self):
        good = [dmf(f"20200101-{i}-A-1") for i in range(600)]
        st = FakeStore(alive=[])
        code, out = self.go(self.pages_of(good + [dmf("20190101-9-B-9", ingr="가"), dmf("20190101-9-B-9", ingr="나")]),
                            store=st, mode="full", apply=True, dataset="dmf")
        self.assertEqual(code, 0, out)
        fin = st.calls[-1][1]
        self.assertEqual((fin["p_total"], fin["p_distinct"]), (602, 600))
        self.assertNotIn("20190101-9-B-9", fin["p_keys"])
        self.assertEqual(out["datasets"]["dmf"]["held"]["by_key"][0]["differs"], ["ingr_name"])

    def test_too_many_held_rows_stops_before_saving(self):
        # 21줄 — 0.5% 안이어도 20줄을 넘는다
        good = [dmf(f"20200101-{i}-A-1") for i in range(5000)]
        st = FakeStore()
        code, out = self.go(self.pages_of(good + [dmf("") for _ in range(21)]), store=st, mode="full", apply=True, dataset="dmf")
        self.assertEqual(code, 2)
        self.assertIn("넣기 전에 멈춤", out["datasets"]["dmf"]["error"])
        self.assertEqual(st.calls, [])
        # 3줄 — 20줄 안이어도 받은 수(103)의 0.5% 를 넘는다
        st = FakeStore()
        code, out = self.go(self.pages_of([dmf(f"20200101-{i}-A-1") for i in range(100)] + [dmf("") for _ in range(3)]),
                            store=st, mode="full", apply=True, dataset="dmf")
        self.assertEqual(code, 2)
        self.assertEqual(st.calls, [])

    def test_preview_reports_held_rows_without_saving(self):
        code, out = self.go(self.pages_of([dmf("20200101-1-A-1"), dmf("")]), store=FakeStore(), mode="full", dataset="dmf")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["datasets"]["dmf"]["held"]["no_key_rows"], 1)

    def test_full_apply_saves_each_key_once_then_finishes(self):
        st = FakeStore()
        pages = [[dmf("20050101-1-A-1"), dmf("20050101-1-A-1")], [dmf("20050101-2-B-2", maker="OTHER")]]
        code, out = self.go(pages, store=st, mode="full", apply=True, dataset="dmf")
        self.assertEqual(code, 0, out)
        up = [b for f, b in st.calls if f == "mfds_dmf_upsert"]
        self.assertEqual([len(b["p_rows"]) for b in up], [2])
        row = up[0]["p_rows"][0]
        self.assertEqual(set(row) - {"content_sha"}, {"dmf_no", "applicant_raw", "ingr_name", "maker_name", "maker_country", "reg_date", "reg_date_raw"})
        self.assertEqual(row["reg_date"], "2005-01-02")
        self.assertEqual(st.calls[-1], ("mfds_quasi_dmf_finish", {"p_job": "dmf", "p_today": "2027-01-01", "p_total": 3, "p_distinct": 2,
                                                         "p_keys": ["20050101-1-A-1", "20050101-2-B-2"]}))
        f = out["datasets"]["dmf"]["survey"]["firms"]
        self.assertEqual((f["applicant"]["same_key_as_drug_firm"], f["maker"]["same_key_as_drug_firm"]), (1, 0))

    def test_253_same_rows_are_not_rewritten_and_finish_takes_keys(self):
        mig = (Path(__file__).resolve().parent.parent / "web/migrations/253_mfds_quasi_dmf.sql").read_text(encoding="utf-8")
        for fn in ("mfds_quasi_item_upsert", "mfds_dmf_upsert"):
            body = mig.split(f"function public.{fn}(", 1)[1].split("$$;", 1)[0]
            self.assertNotIn("do update set", body)          # 거짓 조건이어도 줄마다 잠금을 남긴다(252)
            self.assertIn("gone_on is not null)", body)      # 지문이 같고 판에 있는 줄은 고치지 않는다
        self.assertIn("mfds_quasi_dmf_finish(p_job text, p_today date, p_total integer, p_distinct integer, p_keys text[])", mig)
        self.assertNotIn("last_seen_on = st.full_on", mig)

    def test_quasi_rows_match_the_253_upsert_columns(self):
        r = q.to_row("quasi", quasi("300000009"))
        mig = (Path(__file__).resolve().parent.parent / "web/migrations/253_mfds_quasi_dmf.sql").read_text(encoding="utf-8")
        cols = mig.split("from jsonb_to_recordset(p_rows) x(", 1)[1].split(");", 1)[0]
        want = {c.strip().split()[0] for c in cols.split(",")}
        self.assertEqual(set(r), want)
        self.assertNotIn("<DOC/>", json.dumps(r, ensure_ascii=False))   # 문서 칸은 저장·지문에 넣지 않는다
        self.assertEqual(q.to_row("quasi", quasi("300000009", doc="<X/>"))["content_sha"], r["content_sha"])

    def test_short_read_and_empty_page_are_failures_not_zero(self):
        code, out = q.run(args(), get_json=portal([[quasi("300000001"), quasi("300000002")]], total=5),
                          sleep=lambda s: None, today=date(2027, 1, 1))
        self.assertEqual(code, 2)
        self.assertIn("Incomplete", out["datasets"]["quasi"]["error"])

    def test_refused_key_is_a_failure(self):
        def get(url, params, **_kw):
            return {"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}}
        code, out = q.run(args(), get_json=get, sleep=lambda s: None, today=date(2027, 1, 1))
        self.assertEqual(code, 2)
        self.assertIn("등록되지 않은 키", out["datasets"]["quasi"]["error"])

    def test_survey_never_saves(self):
        code, out = self.go([[quasi("300000001")]], store=FakeStore(), mode="survey", apply=True)
        self.assertEqual((code, out["error"]), (2, "survey 는 저장하지 않는다"))


if __name__ == "__main__":
    unittest.main()
