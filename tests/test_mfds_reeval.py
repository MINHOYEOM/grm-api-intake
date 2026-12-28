"""재평가 공고 5건 시그널 자료(web/data/mfds_reevaluation_notices.json)와 mfds_reeval 표적 시험."""
from __future__ import annotations

import argparse
import os
import re
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mfds_permit_sync as ps  # noqa: E402
import mfds_reeval as rv  # noqa: E402

DOC = rv.load()
BY_ID = {n["id"]: n for n in DOC["notices"]}
TODAY = date(2026, 12, 28)


class Data(unittest.TestCase):
    def test_five_notices_with_official_urls(self):
        self.assertEqual(sorted(BY_ID), ["2026-164", "2026-491", "2026-494", "2026-526", "2026-527"])
        for n in DOC["notices"]:
            with self.subTest(n["id"]):
                self.assertEqual(n["url"], f"https://www.mfds.go.kr/brd/m_76/view.do?seq={n['seq']}")
                self.assertTrue(n["notice_no"].startswith("제2026-") and n["notice_no"].endswith("호"))
                self.assertRegex(n["published"], r"^2026-\d{2}-\d{2}$")

    def test_item_counts_match_scope_text(self):
        # 공고문에 적힌 품목 수 그대로(목록에서 빠지거나 더해진 줄이 없다).
        self.assertEqual({k: len(v["items"]) for k, v in BY_ID.items()},
                         {"2026-164": 232, "2026-491": 25, "2026-494": 40, "2026-526": 3, "2026-527": 155})
        for n in DOC["notices"]:
            nums = [int(x) for x in re.findall(r"(\d+)\s*품목", n["scope"])]
            self.assertEqual(sum(nums), len(n["items"]), n["id"])
            for grp in {it.get("group") for it in n["items"]}:
                nos = [it["no"] for it in n["items"] if it.get("group") == grp]
                self.assertEqual(nos, list(range(1, len(nos) + 1)), (n["id"], grp))   # 연번 빠짐 없음

    def test_coded_notices_have_nine_digit_unique_codes(self):
        codes = []
        for nid in ("2026-164", "2026-527"):
            n = BY_ID[nid]
            self.assertEqual(n["match"], "item_seq")
            for it in n["items"]:
                self.assertRegex(it["item_seq"], r"^\d{9}$")
                self.assertTrue(it["entp_name"])
            codes += [it["item_seq"] for it in n["items"]]
        self.assertEqual(len(codes), 387)
        self.assertEqual(len(set(codes)), 387)
        self.assertEqual(len(rv.watch_codes(DOC)), 387)

    def test_named_notices_have_no_codes(self):
        for nid in ("2026-491", "2026-494", "2026-526"):
            n = BY_ID[nid]
            self.assertEqual(n["match"], "name_and_firm")
            for it in n["items"]:
                self.assertNotIn("item_seq", it)
        missing = [it for it in BY_ID["2026-491"]["items"] if not it.get("entp_name")]
        self.assertEqual(len(missing), 1)                       # 원문 업체명 칸이 빈 줄 1개
        self.assertEqual(missing[0]["entp_note"], "원문 업체명 칸 비어 있음")

    def test_stage_dates_are_the_raw_dates(self):
        for n in DOC["notices"]:
            for s in n["stages"]:
                y, m, d = (int(x) for x in s["due"].split("-"))
                m_raw = re.search(r"(\d{2})\.(\d{1,2})\.(\d{1,2})\.", s["due_raw"])
                self.assertIsNotNone(m_raw, s["due_raw"])
                self.assertEqual((2000 + int(m_raw.group(1)), int(m_raw.group(2)), int(m_raw.group(3))), (y, m, d))

    def test_no_company_story_words(self):
        text = rv.DATA.read_text(encoding="utf-8")
        for w in ("우리 회사", "BIZRNO", "사업자"):
            self.assertNotIn(w, text)


class Stages(unittest.TestCase):
    def test_past_stages_marked_and_next_first(self):
        v = rv.stage_view(BY_ID["2026-164"], TODAY)
        self.assertEqual([(s["key"], s["state"]) for s in v],
                         [("bioequivalence", "next"), ("in_vitro", "past"), ("application", "past")])
        self.assertEqual(v[1]["state_label"], "지난 기한")

    def test_same_day_stages_are_both_next(self):
        v = rv.stage_view(BY_ID["2026-527"], TODAY)
        self.assertEqual([s["state"] for s in v], ["next", "next", "later", "later"])

    def test_all_past(self):
        v = rv.stage_view(BY_ID["2026-164"], date(2027, 1, 1))
        self.assertTrue(all(s["state"] == "past" for s in v))


def _permit(seq, name, firm, status="정상"):
    return {"item_seq": seq, "item_name": name, "entp_name": firm, "cancel_name": status}


class Match(unittest.TestCase):
    def test_coded_match_and_inactive_gets_no_deadline(self):
        a = BY_ID["2026-527"]["items"][0]
        b = BY_ID["2026-527"]["items"][1]
        rows = [_permit(a["item_seq"], a["item_name"], a["entp_name"]),
                _permit(b["item_seq"], b["item_name"], b["entp_name"], "취하")]
        out = {s["item_seq"]: s for s in rv.match_firm_items(DOC, rows, TODAY)}
        self.assertEqual(out[a["item_seq"]]["due"], "2027-03-31")
        self.assertFalse(out[a["item_seq"]]["check_needed"])
        self.assertEqual(out[a["item_seq"]]["id"], f"mfds-notice:ntc0004:16397:{a['item_seq']}")
        self.assertEqual(out[b["item_seq"]]["stages"], [])
        self.assertIsNone(out[b["item_seq"]]["due"])
        self.assertEqual(out[b["item_seq"]]["status"], "취하")

    def test_named_match_needs_both_name_and_firm(self):
        it = BY_ID["2026-526"]["items"][0]
        ok = rv.match_firm_items(DOC, [_permit("201000001", it["item_name"], it["entp_name"])], TODAY)
        self.assertEqual(len(ok), 1)
        self.assertTrue(ok[0]["check_needed"])
        self.assertEqual(ok[0]["match"], "name_and_firm")
        self.assertEqual(rv.match_firm_items(DOC, [_permit("201000001", it["item_name"], "다른제약(주)")], TODAY), [])
        self.assertEqual(rv.match_firm_items(DOC, [_permit("201000001", it["item_name"] + "2", it["entp_name"])], TODAY), [])

    def test_row_without_firm_never_matches_by_name(self):
        it = [x for x in BY_ID["2026-491"]["items"] if not x.get("entp_name")][0]
        self.assertEqual(rv.match_firm_items(DOC, [_permit("201000002", it["item_name"], "비오신코리아(주)")], TODAY), [])

    def test_fingerprint_changes_when_target_dropped(self):
        n = BY_ID["2026-164"]
        fp = rv.item_fingerprint(n)
        self.assertNotEqual(fp, rv.item_fingerprint(dict(n, items=n["items"][1:])))


class SurveyWatch(unittest.TestCase):
    def test_survey_counts_targets_found_and_inactive(self):
        os.environ["DATA_GO_KR_SERVICE_KEY"] = "SECRETKEY123"
        watch = rv.watch_codes(DOC)
        seqs = sorted(watch)[:3]
        sample = {"ITEM_NAME": "가상정", "ENTP_NAME": "가상제약(주)", "ENTP_NO": "1", "ITEM_PERMIT_DATE": "20200101"}
        items = [dict(sample, ITEM_SEQ=seqs[0], CANCEL_NAME="정상"), dict(sample, ITEM_SEQ=seqs[1], CANCEL_NAME="취하"),
                 dict(sample, ITEM_SEQ="199900001", CANCEL_NAME="정상")]

        def stub(url, params, timeout, retries):
            return {"header": {"resultCode": "00"}, "body": {"items": items if params["pageNo"] == 1 else [],
                                                              "totalCount": 3}}
        args = argparse.Namespace(mode="survey", entp_name="", since="", until="", max_pages=0, delay=0,
                                  restart=False, no_record_new=False)
        res = ps.run(args, get_json=stub, store=None, sleep=lambda s: None, today=TODAY)
        w = res["survey"]["watch"]
        self.assertEqual(sum(v["targets"] for v in w.values()), 387)
        self.assertEqual(sum(v["found"] for v in w.values()), 2)
        self.assertEqual(sum(v["missing"] for v in w.values()), 385)
        self.assertEqual(sum(v["status"].get("취하", 0) for v in w.values()), 1)
        self.assertEqual(res["_report"]["watch_not_active"], [seqs[1]])


if __name__ == "__main__":
    unittest.main()
