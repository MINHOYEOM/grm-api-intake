"""회사 크기별 시그널 세기(mfds_signal_volume) — 저장하지 않고, 숫자만 남긴다. 업체·제품은 지어낸 것."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import mfds_permit_sync as ps  # noqa: E402
import mfds_signal_volume as sv  # noqa: E402

TODAY = date(2026, 12, 29)


def _p(seq, name, firm, ingr, status="정상", flag="완제의약품"):
    return {"item_seq": seq, "item_name": name, "entp_name": firm, "cancel_name": status,
            "make_material_flag": flag, "main_ingr_raw": ingr}


PERMITS = (
    # 가상제약: 정제 둘(같은 주성분 A), 주사 하나
    [_p("200000001", "가상아세트정10mg", "가상제약(주)", "[M000001]아세트아미노펜"),
     _p("200000002", "가상로살탄정", "가상제약(주)", "[M000002]로사르탄칼륨"),
     _p("200000003", "가상주사액", "가상제약(주)", "[M000003]세파졸린나트륨")]
    # 구주제약: 같은 주성분 A 의 정제·시럽, 이름으로 제형을 모르는 제품 하나
    + [_p("200000011", "구주아세트정", "구주제약(주)", "[M000001]아세트아미노펜"),
       _p("200000012", "구주아세트시럽", "구주제약(주)", "[M000001]아세트아미노펜"),
       _p("200000013", "구주아세트", "구주제약(주)", "[M000001]아세트아미노펜")]
    # 원료 회사
    + [_p("200000021", "가상원료", "원료화학(주)", "[M000001]아세트아미노펜", flag="원료의약품")]
    # 큰 회사(정제 60개)
    + [_p(f"2000010{i:02d}", f"대형정{i}", "대형제약(주)", "[M000009]메트포르민염산염") for i in range(60)]
)


def _sig(sid, kind, raw, modality="Chemical"):
    return {"raw_signal_id": sid, "source_kind": kind, "firm_name": raw.get("ENTRPS") or raw.get("ENTP_NAME") or "",
            "published_date": "2026-12-01", "raw_json": json.dumps(raw, ensure_ascii=False),
            "row_json": json.dumps({"modality": modality})}


SIGNALS = [
    # 가상제약 정제 회수 → 가상제약 direct, 구주제약 같은 성분(정제=같은 제형·시럽=성분만·이름 모름=제형 모름 → 가장 가까운 하나)
    _sig("r1", "recall-quality", {"ENTRPS": "가상제약(주)", "PRDUCT": "가상아세트정10mg", "ITEM_SEQ": "200000001"}),
    # 구주 시럽 회수(제형 둘 다 앎, 가상제약 정제와 다름 → 가상제약 same_ingr_only)
    _sig("r2", "recall-quality", {"ENTRPS": "구주제약(주)", "PRDUCT": "구주아세트시럽", "ITEM_SEQ": "200000012"}, modality=""),
    # 다른 회사 '해당 제형(정제)' 처분 → 정제를 만드는 가상·구주·대형 제약 case_form_action
    _sig("a1", "admin-action", {"ENTP_NAME": "없는제약(주)", "ADM_DISPS_NAME": "해당제형(정제) 제조업무정지 1개월",
                                "ITEM_NAME": "", "ITEM_SEQ": "", "EXPOSE_CONT": ""}),
    # 실사(지적 있음, 완제) → 완제 회사 모두 case_type_inspect, 제조소 회사는 direct
    _sig("i1", "gmp-inspection", {"manufacturer": "대형제약(주)", "product_type": "완제(단일)",
                                  "attachment_deficiency_assessment": "present"}),
    _sig("i2", "gmp-inspection", {"manufacturer": "원료화학(주)", "product_type": "원료(단일)",
                                  "attachment_deficiency_assessment": "none"}),
]


class Count(unittest.TestCase):
    def setUp(self):
        self.res = sv.count(PERMITS, SIGNALS)
        self.b = self.res["buckets"]

    def test_buckets_by_size_and_material(self):
        self.assertEqual(self.b["≤10"]["firms"], 2)          # 가상·구주
        self.assertEqual(self.b["51–200"]["firms"], 1)       # 대형(60)
        self.assertEqual(self.b["원료"]["firms"], 1)
        self.assertEqual(sv.bucket_of(10, 0), "≤10")
        self.assertEqual(sv.bucket_of(11, 0), "11–50")
        self.assertEqual(sv.bucket_of(499, 0), "201–499")
        self.assertEqual(sv.bucket_of(500, 0), "≥500")
        self.assertEqual(sv.bucket_of(500, 0.6), "원료")

    def test_categories_are_kept_apart(self):
        small = self.b["≤10"]
        self.assertEqual(small["direct"]["max"], 1)            # 가상 r1, 구주 r2
        self.assertEqual(small["same_form"]["max"], 1)         # 구주: r1(정제↔정제)
        self.assertEqual(small["same_ingr_only"]["max"], 1)    # 가상: r2(시럽↔정제)
        self.assertEqual(small["case_form_action"]["max"], 1)  # a1
        self.assertEqual(small["case_type_inspect"]["max"], 1) # i1
        self.assertEqual(self.b["51–200"]["direct"]["max"], 1) # i1 이 대형 제조소
        self.assertEqual(self.b["원료"]["case_type_inspect"]["max"], 0)   # 완제 실사는 원료 회사와 무관

    def test_views(self):
        small = self.b["≤10"]
        # 기본안: direct + same_form + 제형 처분 — 구주 = r2·r1·a1 = 3, 가상 = r1·a1 = 2
        self.assertEqual(small["view_default"]["max"], 3)
        self.assertEqual(small["view_default"]["median"], 2.5)

    def test_skips_are_counted_not_guessed(self):
        self.assertEqual(self.res["skipped"]["modality_blank"], 1)
        self.assertEqual(self.res["skipped"]["inspect_no_finding"], 1)
        self.assertEqual(self.res["signals_read"], {"recall-quality": 2, "admin-action": 1, "gmp-inspection": 2})

    def test_stats(self):
        self.assertEqual(sv._stats([0, 0, 1, 5, 9, 2, 0, 0, 3, 4]),
                         {"median": 1.5, "p90": 5, "max": 9, "zero_ratio": 0.4})
        self.assertEqual(sv._stats([])["median"], None)

    def test_output_has_no_names_or_codes(self):
        text = json.dumps(self.res, ensure_ascii=False)
        for bad in ("제약", "화학", "가상", "2000000", "M00000", "아세트"):
            self.assertNotIn(bad, text)

    def test_dose_rules_match_screen(self):
        self.assertEqual(sv.dose("가상아세트정10mg"), "정제")
        self.assertEqual(sv.dose("구주아세트시럽"), "시럽제")
        self.assertEqual(sv.dose("구주아세트"), "")
        self.assertEqual(sv.form_dose("경질캡슐제"), "캡슐제")
        self.assertEqual(sv.form_dose("주사제"), "주사제")
        js = (ROOT / "web" / "member" / "member-company-data.js")
        t = js.read_text(encoding="utf-8") if js.exists() else ""
        if "var DOSE" in t:                      # 화면 쪽 표가 이 가지에 있을 때만(2838)
            for pat, name in sv._DOSE:
                self.assertIn(f'["{pat}", "{name}"', t)


class NeverWrites(unittest.TestCase):
    SRC = (ROOT / "mfds_signal_volume.py").read_text(encoding="utf-8")

    def test_no_write_calls(self):
        for bad in ("/rpc/", ".post(", ".patch(", ".delete(", ".put(", "open(", "Store(", "set_state", "save("):
            self.assertNotIn(bad, self.SRC, bad)

    def test_reads_with_get_in_small_pages_and_hides_error_body(self):
        calls = []

        class R:
            def __init__(self, code, rows):
                self.status_code, self._rows, self.text = code, rows, "업체 이름이 섞인 오류 글"

            def json(self):
                return self._rows

        pages = [[{"raw_signal_id": str(i)} for i in range(200)], [{"raw_signal_id": "x"}]]

        def get(url, headers, params, timeout):
            calls.append(params)
            return R(200, pages[len(calls) - 1])

        rows = sv.read_signals("https://x.supabase.co", "k", "2026-10-01", get=get)
        self.assertEqual(len(rows), 201)
        self.assertEqual([c["offset"] for c in calls], ["0", "200"])
        self.assertEqual(calls[0]["published_date"], "gte.2026-10-01")
        with self.assertRaises(RuntimeError) as cm:
            sv.read_signals("https://x.supabase.co", "k", "2026-10-01", get=lambda *a, **k: R(500, []))
        self.assertNotIn("업체", str(cm.exception))

    def test_any_error_leaves_only_its_name(self):
        def boom(keep):
            raise ValueError("가상제약(주) 200000001")
        res = sv.run(boom, lambda since: [], today=TODAY)
        self.assertEqual(res, {"mode": "volume", "ok": False, "error": "ValueError"})


class Cli(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("DATA_GO_KR_SERVICE_KEY")
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "SECRETKEY123"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("DATA_GO_KR_SERVICE_KEY", None)
        else:
            os.environ["DATA_GO_KR_SERVICE_KEY"] = self._old

    def test_refuses_apply_and_out(self):
        with self.assertRaises(SystemExit):
            ps.main(["--mode", "volume", "--apply"])
        with self.assertRaises(SystemExit):
            ps.main(["--mode", "volume", "--out", "x.json"])

    def test_runs_without_store_and_counts(self):
        items = [{"ITEM_SEQ": p["item_seq"], "ITEM_NAME": p["item_name"], "ENTP_NAME": p["entp_name"],
                  "ENTP_NO": "1", "CANCEL_NAME": p["cancel_name"], "MAKE_MATERIAL_FLAG": p["make_material_flag"],
                  "MAIN_ITEM_INGR": p["main_ingr_raw"], "BIZRNO": "1234567890"} for p in PERMITS]

        def get_json(url, params, timeout, retries):
            return {"header": {"resultCode": "00"}, "body": {"totalCount": len(items), "items": items}}

        args = argparse.Namespace(mode="volume", max_pages=0, delay=0, days=90)
        res = ps.run_volume(args, get_json=get_json, sleep=lambda s: None, today=TODAY, read=lambda since: SIGNALS)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["permits"], len(PERMITS))
        self.assertEqual(res["since"], "2026-09-30")
        self.assertNotIn("1234567890", json.dumps(res))
        self.assertNotRegex(json.dumps(res, ensure_ascii=False), r"제약|200000")


if __name__ == "__main__":
    unittest.main()
