#!/usr/bin/env python3
"""원천 대조 반대 방향(DB → 원천) — 식약처 회수. 네트워크는 전부 목.

① data.go.kr 목록이 전체 수·받은 수·창 필터 전 원천 전체(document_id → 품목)를 남긴다
② 원천 목록이 완전할 때만 판정하고, 아니면 건너뛴 까닭을 남긴다
③ 옛 판 후보(같은 품목이 원천에 있음) / 원천에서 내려감(없음) 구분
④ 이슈 계획은 월요일(KST) 실행에서만, 건너뛴 주는 열지도 닫지도 않는다
⑤ 정본은 GET 으로만 읽는다(쓰기·숨김 없음), 원천이 불완전하면 정본을 읽지도 않는다
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import source_reconcile as sr  # noqa: E402

MONDAY = date(2026, 12, 28)
TUESDAY = date(2026, 12, 29)
WIN = (date(2026, 11, 28), MONDAY)


def _raw(product, ymd, reason, seq="200000001"):
    return {"PRDUCT": product, "ENTRPS": "업체", "ITEM_SEQ": seq, "STD_CD": "",
            "RECALL_COMMAND_DATE": ymd, "RTRVL_RESN": reason}


class _FakePaginator:
    truncated = False

    def __init__(self, pages, total):
        self.pages, self.total_count = pages, total

    def __iter__(self):
        for p in self.pages:
            yield p, "u"


def _fetch(pages, total):
    with patch.dict(os.environ, {"DATA_GO_KR_SERVICE_KEY": "k"}), \
            patch("grm_common.datago_paginate", return_value=_FakePaginator(pages, total)):
        return sr.fetch_mfds_recall(date(2026, 12, 1), date(2026, 12, 23))


def _outcome(items, total=None, received=None, **kw):
    n = len(items)
    return sr.FetchOutcome(docs=[], source_items=dict(items),
                           source_total=n if total is None else total,
                           source_received=n if received is None else received, **kw)


def _db(doc_id, seq="", pub="2026-12-10", title="제품", firm="", rid=""):
    return {"document_id": doc_id, "published": pub, "item_seq": seq, "title": title, "firm": firm,
            "raw_signal_id": rid}


class DatagoKeepsWholeSourceTest(unittest.TestCase):
    def test_recall_index_is_taken_before_window_and_date_filters(self):
        import collect_mfds_recall as m
        inside, outside, undated = _raw("창안", "20261210", "a"), _raw("창밖", "20240101", "b", "999"), \
            _raw("날짜없음", "", "c", "777")
        out = _fetch([[inside, outside], [undated]], total=3)
        self.assertEqual([d.document_id for d in out.docs], [m._document_id(inside)])
        self.assertEqual((out.source_total, out.source_received), (3, 3))
        self.assertEqual(out.source_items, {m._document_id(inside): "200000001",
                                            m._document_id(outside): "999", m._document_id(undated): "777"})

    def test_received_counts_rows_not_window_docs(self):
        out = _fetch([[_raw("창밖", "20240101", "b")]], total=957)
        self.assertEqual((out.source_total, out.source_received, len(out.docs)), (957, 1, 0))

    def test_admin_action_does_not_build_an_index(self):
        class P(_FakePaginator):
            pass
        with patch.dict(os.environ, {"DATA_GO_KR_SERVICE_KEY": "k"}), \
                patch("grm_common.datago_paginate", return_value=P([[]], 0)):
            out = sr.fetch_mfds_admin(date(2026, 12, 1), date(2026, 12, 23))
        self.assertIsNone(out.source_items)


class ReconcileDbOnlyTest(unittest.TestCase):
    def test_splits_old_versions_from_removed(self):
        outcome = _outcome({"recall-new": "S1", "recall-keep": "S9"})
        db = [_db("recall-keep", "S9"), _db("recall-old", "S1", "2026-12-08"), _db("recall-gone", "S2", "2026-12-01"),
              _db("recall-noseq", "", "2026-12-02")]
        res = sr.reconcile_db_only(outcome, db, window=WIN)
        self.assertEqual(res["status"], "checked")
        self.assertEqual((res["db_in_window"], res["db_only"], res["old_version"], res["removed"]), (4, 3, 1, 2))
        by_id = {r["document_id"]: r for r in res["rows"]}
        self.assertEqual(by_id["recall-old"]["kind"], "old_version")
        self.assertEqual(by_id["recall-old"]["source_same_item"], ["recall-new"])
        self.assertEqual(by_id["recall-gone"]["kind"], "removed")
        self.assertEqual(by_id["recall-noseq"]["kind"], "removed")   # 품목 키가 없으면 짝짓지 않는다
        self.assertNotIn("recall-keep", by_id)
        self.assertEqual([r["published"] for r in res["rows"]], ["2026-12-01", "2026-12-02", "2026-12-08"])

    def test_all_present_is_zero(self):
        res = sr.reconcile_db_only(_outcome({"recall-a": "S1"}), [_db("recall-a", "S1")], window=WIN)
        self.assertEqual((res["status"], res["db_only"]), ("checked", 0))

    def test_skips_unless_total_equals_received(self):
        res = sr.reconcile_db_only(_outcome({"recall-a": "S1"}, total=957, received=200),
                                   [_db("recall-gone", "S2")], window=WIN)
        self.assertEqual(res["status"], "skipped")
        self.assertIn("957", res["reason"])
        self.assertNotIn("rows", res)

    def test_skip_reasons(self):
        cases = {
            "partial": _outcome({"recall-a": "S1"}, partial=True),
            "error": sr.FetchOutcome(error="down"),
            "disabled": sr.FetchOutcome(enabled=False),
            "no_index": sr.FetchOutcome(source_total=1, source_received=1),
            "zero_total": _outcome({}, total=0, received=0),
        }
        for name, outcome in cases.items():
            with self.subTest(name):
                res = sr.reconcile_db_only(outcome, [_db("recall-gone", "S2")], window=WIN)
                self.assertEqual(res["status"], "skipped")
                self.assertTrue(res["reason"])

    def test_skips_when_store_unreadable(self):
        res = sr.reconcile_db_only(_outcome({"recall-a": "S1"}), None, window=WIN, store_error="HTTP 500")
        self.assertEqual(res["status"], "skipped")
        self.assertIn("HTTP 500", res["reason"])


class FirmChangedAndHiddenTest(unittest.TestCase):
    def _out(self, items, firms):
        return sr.FetchOutcome(docs=[], source_items=dict(items), source_firms=dict(firms),
                               source_total=len(items), source_received=len(items))

    def test_same_item_other_firm_is_firm_changed(self):
        out = self._out({"recall-new": "S1", "recall-v2": "S2"}, {"recall-new": "부광유니파마(주)", "recall-v2": "업체"})
        db = [_db("recall-old", "S1", firm="한국유니온제약(주)"), _db("recall-v1", "S2", firm="업 체")]
        res = sr.reconcile_db_only(out, db, window=WIN)
        kinds = {r["document_id"]: r["kind"] for r in res["rows"]}
        self.assertEqual(kinds, {"recall-old": "firm_changed", "recall-v1": "old_version"})   # 공백 차이는 같은 업체
        self.assertEqual((res["firm_changed"], res["old_version"]), (1, 1))

    def test_one_same_firm_doc_makes_it_an_old_version(self):
        out = self._out({"a": "S1", "b": "S1"}, {"a": "새업체", "b": "옛업체"})
        res = sr.reconcile_db_only(out, [_db("old", "S1", firm="옛업체")], window=WIN)
        self.assertEqual(res["rows"][0]["kind"], "old_version")

    def test_without_firm_index_never_labels_firm_changed(self):
        res = sr.reconcile_db_only(_outcome({"a": "S1"}), [_db("old", "S1", firm="옛업체")], window=WIN)
        self.assertEqual(res["rows"][0]["kind"], "old_version")

    def test_hidden_rows_leave_alert_and_fingerprint(self):
        out = self._out({"new": "S1"}, {"new": "업체"})
        db = [_db("old-hidden", "S1", firm="업체", rid="rs1"), _db("old-open", "S1", firm="업체", rid="rs2")]
        res = sr.reconcile_db_only(out, db, window=WIN, hidden_raw_ids={"rs1"})
        self.assertEqual((res["db_only"], res["hidden_old_version"], res["alerting"], res["old_version"]), (2, 1, 1, 1))
        plan = sr.plan_db_only_issue(res, run_date=MONDAY)
        self.assertEqual(plan["fingerprint"], sr.db_only_fingerprint([{"document_id": "old-open"}]))
        self.assertNotIn("old-hidden", plan["body"])
        self.assertIn("이미 숨긴 옛 판 1", plan["body"])

    def test_hidden_loader_reads_supersessions_with_get_and_reason_prefix(self):
        session = MagicMock()
        session.get.return_value = _Resp([{"raw_signal_id": "rs1"}, {"raw_signal_id": ""}])
        self.assertEqual(sr.load_recall_hidden_raw_ids("https://x.supabase.co", "k", session=session), {"rs1"})
        params = dict(session.get.call_args.kwargs["params"])
        self.assertEqual(params["reason"], "like." + sr.HIDDEN_OLD_VERSION_REASON_PREFIX + "*")
        self.assertTrue(session.get.call_args.args[0].endswith("/findings_supersessions"))
        self.assertFalse(session.post.called or session.patch.called or session.delete.called)

    def test_recall_fetch_indexes_firms(self):
        import collect_mfds_recall as m
        r = _raw("창안", "20261210", "a")
        out = _fetch([[r]], total=1)
        self.assertEqual(out.source_firms, {m._document_id(r): "업체"})


class PlanTest(unittest.TestCase):
    CHECKED = sr.reconcile_db_only(_outcome({"recall-new": "S1"}), [_db("recall-old", "S1")], window=WIN)
    CLEAN = sr.reconcile_db_only(_outcome({"recall-new": "S1"}), [_db("recall-new", "S1")], window=WIN)
    SKIPPED = sr.reconcile_db_only(_outcome({"recall-a": "S1"}, total=9, received=2), [], window=WIN)

    def test_only_monday_plans(self):
        self.assertIsNone(sr.plan_db_only_issue(self.CHECKED, run_date=TUESDAY))
        self.assertEqual(MONDAY.weekday(), sr.DB_ONLY_NOTICE_WEEKDAY)
        plan = sr.plan_db_only_issue(self.CHECKED, run_date=MONDAY, run_url="https://run")
        self.assertEqual(plan["action"], "open")
        self.assertEqual(plan["title"], sr.DB_ONLY_ISSUE_TITLE)
        self.assertEqual(plan["labels"][-1], sr.DB_ONLY_ISSUE_LABEL)
        self.assertIn("recall-old", plan["body"])
        self.assertIn(plan["fingerprint"], plan["body"])
        self.assertIn("p_apply=false", plan["body"])

    def test_clean_week_closes_and_skipped_week_keeps(self):
        self.assertEqual(sr.plan_db_only_issue(self.CLEAN, run_date=MONDAY)["action"], "close")
        keep = sr.plan_db_only_issue(self.SKIPPED, run_date=MONDAY)
        self.assertEqual(keep["action"], "keep")
        self.assertIn("건너뜀", keep["reason"])

    def test_issue_title_differs_from_missed_issue(self):
        self.assertNotEqual(sr.DB_ONLY_ISSUE_TITLE, sr.issue_title(sr.SPEC_BY_KEY["mfds_recall"].issue_source))


class _Resp:
    def __init__(self, rows, status=200):
        self.rows, self.status_code = rows, status

    def json(self):
        return self.rows


class LoaderTest(unittest.TestCase):
    def test_reads_window_with_get_only_and_parses_text_raw_json(self):
        session = MagicMock()
        session.get.return_value = _Resp([
            {"document_id": "recall-a", "raw_signal_id": "rs-a", "published_date": "2026-12-10",
             "raw_json": json.dumps({"ITEM_SEQ": "S1", "PRDUCT": "제품가", "ENTRPS": "업체가 "}, ensure_ascii=False)},
            {"document_id": "recall-b", "published_date": "2026-12-11", "raw_json": "깨진"},
        ])
        rows = sr.load_recall_db_rows("https://x.supabase.co", "k", WIN[0], WIN[1], session=session)
        self.assertEqual(rows, [{"document_id": "recall-a", "published": "2026-12-10", "item_seq": "S1", "title": "제품가",
                                 "firm": "업체가", "raw_signal_id": "rs-a"},
                                {"document_id": "recall-b", "published": "2026-12-11", "item_seq": "", "title": "",
                                 "firm": "", "raw_signal_id": ""}])
        self.assertEqual(session.method_calls[0][0], "get")
        self.assertFalse(session.post.called or session.patch.called or session.delete.called)
        params = dict(session.get.call_args.kwargs["params"][:3])
        self.assertEqual(params["source"], "eq.MFDS")
        filters = [v for k, v in session.get.call_args.kwargs["params"] if k == "published_date"]
        self.assertEqual(filters, [f"gte.{WIN[0].isoformat()}", f"lte.{WIN[1].isoformat()}"])

    def test_http_error_is_store_error(self):
        session = MagicMock()
        session.get.return_value = _Resp([], status=500)
        with self.assertRaises(sr.StoreReadError):
            sr.load_recall_db_rows("https://x.supabase.co", "k", WIN[0], WIN[1], session=session)


class RunWiringTest(unittest.TestCase):
    ENV = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
    SPECS = (sr.SPEC_BY_KEY["mfds_recall"],)

    def _run(self, outcome, run_date, db_rows=(), hidden=()):
        loader = MagicMock(return_value=list(db_rows))
        self.hidden_loader = MagicMock(return_value=set(hidden))
        with patch.object(sr, "load_collected_keys_supabase", return_value=(set(), set())), \
                patch.object(sr, "load_ledger", return_value={}), \
                patch.object(sr, "load_recall_hidden_raw_ids", self.hidden_loader), \
                patch.object(sr, "load_recall_db_rows", loader):
            report = sr.run(run_date=run_date, base_days=7, enf_days=30, specs=self.SPECS,
                            fetchers={"mfds_recall": lambda s, e: outcome}, env=dict(self.ENV))
        return report, loader

    def test_complete_source_reads_db_and_plans_on_monday(self):
        report, loader = self._run(_outcome({"recall-new": "S1"}), MONDAY, [_db("recall-old", "S1")])
        self.assertTrue(loader.called)
        res = report["db_only"]["mfds_recall"]
        self.assertEqual((res["status"], res["db_only"]), ("checked", 1))
        plans = [p for p in report["issues"] if p["title"] == sr.DB_ONLY_ISSUE_TITLE]
        self.assertEqual([p["action"] for p in plans], ["open"])
        md = sr.render_markdown(report)
        self.assertIn("반대 방향", md)
        self.assertIn("recall-old", md)

    def test_hidden_old_versions_are_counted_not_alerted(self):
        report, _ = self._run(_outcome({"recall-new": "S1"}), MONDAY,
                              [_db("recall-old", "S1", rid="rs-old")], hidden={"rs-old"})
        res = report["db_only"]["mfds_recall"]
        self.assertEqual((res["db_only"], res["hidden_old_version"], res["alerting"]), (1, 1, 0))
        plans = [p for p in report["issues"] if p["title"] == sr.DB_ONLY_ISSUE_TITLE]
        self.assertEqual([p["action"] for p in plans], ["close"])
        self.assertIn("이미 숨긴 옛 판 1", plans[0]["comment"])
        md = sr.render_markdown(report)
        self.assertIn("이미 숨긴 옛 판 1", md)
        self.assertNotIn("`recall-old`", md)

    def test_hidden_list_failure_alerts_everything_and_says_so(self):
        loader = MagicMock(return_value=[_db("recall-old", "S1", rid="rs-old")])
        with patch.object(sr, "load_collected_keys_supabase", return_value=(set(), set())), \
                patch.object(sr, "load_ledger", return_value={}), \
                patch.object(sr, "load_recall_hidden_raw_ids", side_effect=sr.StoreReadError("숨김 목록 조회 HTTP 500")), \
                patch.object(sr, "load_recall_db_rows", loader):
            report = sr.run(run_date=MONDAY, base_days=7, enf_days=30, specs=self.SPECS,
                            fetchers={"mfds_recall": lambda s, e: _outcome({"recall-new": "S1"})}, env=dict(self.ENV))
        res = report["db_only"]["mfds_recall"]
        self.assertEqual((res["alerting"], res["hidden_error"]), (1, "숨김 목록 조회 HTTP 500"))
        plan = [p for p in report["issues"] if p["title"] == sr.DB_ONLY_ISSUE_TITLE][0]
        self.assertEqual(plan["action"], "open")
        self.assertIn("숨김 여부를 반영하지 못했다", plan["body"])

    def test_incomplete_source_skips_without_reading_db_and_says_so(self):
        report, loader = self._run(_outcome({"recall-a": "S1"}, total=957, received=200), MONDAY)
        self.assertFalse(loader.called)
        self.assertFalse(self.hidden_loader.called)
        self.assertEqual(report["db_only"]["mfds_recall"]["status"], "skipped")
        self.assertIn("건너뜀", sr.render_markdown(report))
        plans = [p for p in report["issues"] if p["title"] == sr.DB_ONLY_ISSUE_TITLE]
        self.assertEqual([p["action"] for p in plans], ["keep"])

    def test_weekday_reports_but_does_not_plan(self):
        report, _ = self._run(_outcome({"recall-new": "S1"}), TUESDAY, [_db("recall-old", "S1")])
        self.assertEqual(report["db_only"]["mfds_recall"]["db_only"], 1)
        self.assertFalse([p for p in report["issues"] if p["title"] == sr.DB_ONLY_ISSUE_TITLE])

    def test_other_sources_only_do_not_add_section(self):
        report = sr.run(run_date=MONDAY, base_days=7, enf_days=30, specs=(sr.SPEC_BY_KEY["fda483"],),
                        fetchers={"fda483": lambda s, e: sr.FetchOutcome()}, env={}, use_store=False)
        self.assertNotIn("db_only", report)


if __name__ == "__main__":
    unittest.main()
