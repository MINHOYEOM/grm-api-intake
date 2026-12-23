# -*- coding: utf-8 -*-
"""collect_mfds_backfill 회귀.

data.go.kr 수집기(실네트워크)와 append(PostgREST)는 둘 다 대역으로 치환한다 — 이
스크립트의 책임은 '수집 결과를 멱등 적재하고 정확히 집계/종료코드화' + '페이지 상한을
런타임에 덮어쓰기' + '상한 도달을 수집 실패와 구분' 뿐이라 배관 자체는 각 모듈 테스트가
이미 커버한다.
"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collect_mfds_admin_action
import collect_mfds_gmp_inspection
import collect_mfds_recall
import collect_mfds_backfill as mod

START, END = date(2025, 2, 1), date(2026, 8, 5)
COLLECTED_AT = "2026-08-05T00:00:00+00:00"


class _Item:
    def __init__(self, doc_ref, date_iso="2026-01-15"):
        self.document_id = doc_ref
        self.date_iso = date_iso


class _Res:
    def __init__(self, status, errors=(), findings_inserted=0, findings_duplicate=0,
                 findings_invalid=0):
        self.status = status
        self.errors = tuple(errors)
        self.findings_inserted = findings_inserted
        self.findings_duplicate = findings_duplicate
        self.findings_invalid = findings_invalid


def _collector(items, err=None):
    """수집기 대역. ★data.go.kr collector 는 인자 3개(start, end, service_key)다."""
    return lambda s, e, k: (list(items), err)


def _collector2(items, err=None):
    """nedrug 게시판 collector 대역 — 인자 **2개**(start, end)."""
    return lambda s, e: (list(items), err)


def _run(**kw):
    base = dict(
        source="admin-action", start=START, end=END, dry_run=False,
        base_url="https://x", service_key="k", datago_key="dk",
        collected_at=COLLECTED_AT,
    )
    base.update(kw)
    return mod.run(**base)


def _gmp_argv(*extra):
    return ["--source", "gmp-inspection", "--dry-run", "--from-date", "2022-01-01", *extra]


class TestDryRun(unittest.TestCase):
    def test_dry_run_never_appends(self):
        items = [_Item("admin-1", "2025-03-04"), _Item("admin-2", "2026-01-15")]
        appender = mock.Mock()
        report, code = _run(dry_run=True, collector=_collector(items), appender=appender)
        self.assertEqual(code, 0)
        self.assertEqual(report.collected, 2)
        self.assertEqual(report.appended, 0)
        self.assertEqual(report.would_append, ["admin-1", "admin-2"])
        appender.assert_not_called()

    def test_dry_run_reports_window_coverage(self):
        """건수만으로는 '창을 실제로 덮었는지'를 못 본다 — 실측 날짜 범위/월별 분포를 낸다."""
        items = [_Item("a", "2025-03-04"), _Item("b", "2025-03-20"), _Item("c", "2026-01-15")]
        report, _ = _run(dry_run=True, collector=_collector(items), appender=mock.Mock())
        self.assertEqual(report.date_min, "2025-03-04")
        self.assertEqual(report.date_max, "2026-01-15")
        self.assertEqual(report.by_month, {"2025-03": 2, "2026-01": 1})


class TestSourceSelection(unittest.TestCase):
    def test_admin_action_uses_admin_collector(self):
        with mock.patch.object(collect_mfds_admin_action, "collect_mfds_admin_actions",
                               _collector([_Item("admin-1")])) as _:
            report, code = _run(source="admin-action", dry_run=True, appender=mock.Mock())
        self.assertEqual(code, 0)
        self.assertEqual(report.would_append, ["admin-1"])

    def test_recall_uses_recall_collector(self):
        with mock.patch.object(collect_mfds_recall, "collect_mfds_recall",
                               _collector([_Item("recall-1")])):
            report, code = _run(source="recall", dry_run=True, appender=mock.Mock())
        self.assertEqual(code, 0)
        self.assertEqual(report.source, "recall")
        self.assertEqual(report.would_append, ["recall-1"])

    def test_unknown_source_exits_2(self):
        appender = mock.Mock()
        report, code = _run(source="nope", collector=_collector([_Item("x")]), appender=appender)
        self.assertEqual(code, 2)
        self.assertTrue(any("bad_source" in e for e in report.errors))
        appender.assert_not_called()

    def test_collector_receives_service_key(self):
        seen = {}

        def _spy(s, e, k):
            seen.update(start=s, end=e, key=k)
            return [], None

        _run(dry_run=True, collector=_spy, appender=mock.Mock(), datago_key="SVCKEY")
        self.assertEqual(seen, {"start": START, "end": END, "key": "SVCKEY"})


class TestPageCap(unittest.TestCase):
    def test_override_applies_during_collect_and_restores_after(self):
        original = collect_mfds_admin_action.MAX_PAGES
        seen = {}

        def _spy(s, e, k):
            seen["cap"] = collect_mfds_admin_action.MAX_PAGES
            return [], None

        report, _ = _run(dry_run=True, collector=_spy, appender=mock.Mock(), max_pages=120)
        self.assertEqual(seen["cap"], 120)
        self.assertEqual(report.max_pages, 120)
        self.assertEqual(collect_mfds_admin_action.MAX_PAGES, original)

    def test_no_override_keeps_collector_default(self):
        original = collect_mfds_admin_action.MAX_PAGES
        report, _ = _run(dry_run=True, collector=_collector([]), appender=mock.Mock())
        self.assertEqual(report.max_pages, original)
        self.assertEqual(collect_mfds_admin_action.MAX_PAGES, original)

    def test_cap_restored_even_if_collector_raises(self):
        original = collect_mfds_recall.MAX_PAGES

        def _boom(s, e, k):
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            _run(source="recall", dry_run=True, collector=_boom,
                 appender=mock.Mock(), max_pages=99)
        self.assertEqual(collect_mfds_recall.MAX_PAGES, original)


class TestTruncationIsNotCollectFailure(unittest.TestCase):
    """★상한 도달은 (items, err) 로 **둘 다** 돌아온다. err 만 보고 버리면 수집물을 통째로
    잃는다(EU NCR 템플릿을 그대로 복제하면 여기서 걸린다)."""

    def test_truncated_still_appends_and_exits_3(self):
        items = [_Item("A"), _Item("B")]
        err = "MFDS admin-action API max_pages=20 도달 — truncated (수집 2건, totalCount=9999)"
        appender = mock.Mock(side_effect=[_Res("inserted"), _Res("inserted")])
        report, code = _run(collector=_collector(items, err=err), appender=appender)
        self.assertEqual(code, 3)
        self.assertTrue(report.truncated)
        self.assertEqual(report.appended, 2)
        self.assertTrue(any("collect_truncated" in e for e in report.errors))

    def test_truncated_dry_run_also_exits_3(self):
        err = "MFDS recall API max_pages=25 도달 — truncated (수집 1건, totalCount=500)"
        report, code = _run(source="recall", dry_run=True,
                            collector=_collector([_Item("A")], err=err), appender=mock.Mock())
        self.assertEqual(code, 3)
        self.assertTrue(report.truncated)

    def test_append_failure_outranks_truncation(self):
        err = "MFDS admin-action API max_pages=20 도달 — truncated (수집 1건)"
        appender = mock.Mock(return_value=_Res("error", errors=("http_500",)))
        report, code = _run(collector=_collector([_Item("A")], err=err), appender=appender)
        self.assertEqual(code, 1)
        self.assertTrue(report.truncated)
        self.assertEqual(report.failed, 1)


class TestGmpInspectionSource(unittest.TestCase):
    """nedrug 게시판 계열 — collector 인자 2개 + 상한 도달을 모듈 전역으로만 알린다."""

    def setUp(self):
        # 수율 가드가 켜져 있어야 통과하므로 기본으로 플래그를 켜 둔다.
        p = mock.patch.dict(os.environ, {"ENABLE_GMP_DEFICIENCY_TABLE": "true"})
        p.start()
        self.addCleanup(p.stop)
        self._health = dict(collect_mfds_gmp_inspection.LAST_HEALTH)
        self.addCleanup(
            setattr, collect_mfds_gmp_inspection, "LAST_HEALTH", self._health)

    def test_two_arg_collector_is_called_without_service_key(self):
        seen = {}

        def _spy(s, e):
            seen.update(start=s, end=e)
            return [], None

        with mock.patch.object(collect_mfds_gmp_inspection,
                               "collect_mfds_gmp_inspections", _spy):
            report, code = _run(source="gmp-inspection", dry_run=True, appender=mock.Mock())
        self.assertEqual(code, 0)
        self.assertEqual(seen, {"start": START, "end": END})

    def test_health_max_pages_reached_is_truncation_even_though_err_is_none(self):
        """★이 수집기는 상한 도달 시 err=None 을 돌려준다 — health 를 안 읽으면 침묵한다."""
        collect_mfds_gmp_inspection.LAST_HEALTH = {
            "max_pages_reached": True, "parsed_rows": 1000, "pages_seen": 10,
            "parse_status_counts": {"pdf-ok": 5}, "page_warnings": [],
        }
        appender = mock.Mock(return_value=_Res("inserted", findings_inserted=3))
        report, code = _run(source="gmp-inspection",
                            collector=_collector2([_Item("gmpinspect-a")]), appender=appender)
        self.assertEqual(code, 3)
        self.assertTrue(report.truncated)
        self.assertEqual(report.appended, 1)
        self.assertEqual(report.source_health.get("parsed_rows"), 1000)
        self.assertTrue(any("collect_truncated" in e for e in report.errors))

    def test_page_warnings_are_surfaced_not_swallowed(self):
        """부분 페이지 실패도 err=None 으로 돌아온다 — 리포트에 남기고 exit 4 로 표면화."""
        collect_mfds_gmp_inspection.LAST_HEALTH = {
            "max_pages_reached": False,
            "page_warnings": ["page=3: HTML 실패"],
        }
        report, code = _run(source="gmp-inspection", dry_run=True,
                            collector=_collector2([_Item("a")]), appender=mock.Mock())
        self.assertEqual(code, 4)
        self.assertFalse(report.truncated)
        self.assertTrue(report.partial_collect)
        self.assertTrue(any("collect_page_warning" in e for e in report.errors))

    def test_health_is_carried_into_report(self):
        collect_mfds_gmp_inspection.LAST_HEALTH = {
            "max_pages_reached": False, "parse_status_counts": {"pdf-ok": 3},
            "deficiency_counts": {"present": 2, "none": 1}, "manual_review_count": 0,
            "page_warnings": [],
        }
        report, _ = _run(source="gmp-inspection", dry_run=True,
                         collector=_collector2([_Item("a")]), appender=mock.Mock())
        self.assertEqual(report.source_health["deficiency_counts"], {"present": 2, "none": 1})

    def test_missing_yield_flag_aborts_before_collect(self):
        """★건수는 정상으로 보이면서 문서당 findings 만 6→1 로 떨어지는 결함이라 정지로 막는다."""
        collector = mock.Mock()
        env = {k: v for k, v in os.environ.items()
               if k != "ENABLE_GMP_DEFICIENCY_TABLE"}
        with mock.patch.dict(os.environ, env, clear=True):
            report, code = _run(source="gmp-inspection", collector=collector,
                                appender=mock.Mock())
        self.assertEqual(code, 2)
        self.assertTrue(any("guard_violation" in e for e in report.errors))
        collector.assert_not_called()

    def test_degraded_yield_can_be_opted_into(self):
        env = {k: v for k, v in os.environ.items()
               if k != "ENABLE_GMP_DEFICIENCY_TABLE"}
        with mock.patch.dict(os.environ, env, clear=True):
            report, code = _run(source="gmp-inspection", dry_run=True,
                                allow_degraded_yield=True,
                                collector=_collector2([_Item("a")]), appender=mock.Mock())
        self.assertEqual(code, 0)
        self.assertEqual(report.collected, 1)

    def test_datago_sources_have_no_yield_flag_requirement(self):
        env = {k: v for k, v in os.environ.items()
               if k != "ENABLE_GMP_DEFICIENCY_TABLE"}
        with mock.patch.dict(os.environ, env, clear=True):
            _, code = _run(dry_run=True, collector=_collector([_Item("a")]),
                           appender=mock.Mock())
        self.assertEqual(code, 0)


class TestPartialCollectIsNotSilent(unittest.TestCase):
    """★data.go.kr 계열도 페이지 실패를 `(items, None)` 으로 성공처럼 돌려준다.

    1회성 백필에서 조용한 부분 수집은 가장 위험한 실패다 — 다시 안 돌리면 그 페이지는
    영영 비어 있는데, 리포트는 초록이고 건수도 그럴듯하다.
    """

    def setUp(self):
        self._orig = dict(collect_mfds_recall.LAST_HEALTH)
        self.addCleanup(setattr, collect_mfds_recall, "LAST_HEALTH", self._orig)

    def test_page_warning_exits_4_and_still_appends(self):
        collect_mfds_recall.LAST_HEALTH = {
            "collected": 1, "total_count": 500, "pages_seen": 1, "truncated": False,
            "page_warnings": ["MFDS recall API page=2 실패: timeout"],
        }
        appender = mock.Mock(return_value=_Res("inserted", findings_inserted=1))
        report, code = _run(source="recall", collector=_collector([_Item("r1")]),
                            appender=appender)
        self.assertEqual(code, 4)
        self.assertTrue(report.partial_collect)
        self.assertEqual(report.appended, 1)  # 수집물은 버리지 않는다
        self.assertTrue(any("collect_page_warning" in e for e in report.errors))

    def test_health_total_count_reaches_report(self):
        collect_mfds_recall.LAST_HEALTH = {
            "collected": 3, "total_count": 1234, "pages_seen": 13, "truncated": False,
            "page_warnings": [],
        }
        report, code = _run(source="recall", dry_run=True,
                            collector=_collector([_Item("a")]), appender=mock.Mock())
        self.assertEqual(code, 0)
        self.assertEqual(report.source_health["total_count"], 1234)
        self.assertFalse(report.partial_collect)

    def test_health_truncated_flag_exits_3(self):
        collect_mfds_recall.LAST_HEALTH = {
            "collected": 2500, "total_count": 9999, "pages_seen": 25, "truncated": True,
            "page_warnings": [],
        }
        report, code = _run(source="recall", dry_run=True,
                            collector=_collector([_Item("a")]), appender=mock.Mock())
        self.assertEqual(code, 3)
        self.assertTrue(report.truncated)

    def test_truncation_outranks_partial_collect(self):
        collect_mfds_recall.LAST_HEALTH = {
            "collected": 1, "total_count": 9999, "pages_seen": 25, "truncated": True,
            "page_warnings": ["page=7 실패"],
        }
        report, code = _run(source="recall", dry_run=True,
                            collector=_collector([_Item("a")]), appender=mock.Mock())
        self.assertEqual(code, 3)
        self.assertTrue(report.truncated)
        self.assertTrue(report.partial_collect)


class TestFindingsCounters(unittest.TestCase):
    def test_findings_counts_are_aggregated(self):
        appender = mock.Mock(side_effect=[
            _Res("inserted", findings_inserted=6, findings_duplicate=1),
            _Res("partial", errors=("finding row POST failed",), findings_inserted=2,
                 findings_invalid=1),
        ])
        report, code = _run(collector=_collector([_Item("A"), _Item("B")]), appender=appender)
        self.assertEqual(code, 0)
        self.assertEqual(report.findings_inserted, 8)
        self.assertEqual(report.findings_duplicate, 1)
        self.assertEqual(report.findings_invalid, 1)


class TestAppendClassification(unittest.TestCase):
    def test_all_inserted(self):
        items = [_Item("A"), _Item("B"), _Item("C")]
        appender = mock.Mock(side_effect=[_Res("inserted"), _Res("inserted"),
                                          _Res("raw_signal_inserted")])
        report, code = _run(collector=_collector(items), appender=appender)
        self.assertEqual(code, 0)
        self.assertEqual(report.appended, 3)
        self.assertEqual(report.failed, 0)
        _, kwargs = appender.call_args
        self.assertEqual(kwargs["collected_at"], COLLECTED_AT)

    def test_duplicate_is_idempotent_success(self):
        appender = mock.Mock(side_effect=[_Res("duplicate"), _Res("duplicate")])
        report, code = _run(collector=_collector([_Item("A"), _Item("B")]), appender=appender)
        self.assertEqual(code, 0)
        self.assertEqual(report.duplicate, 2)
        self.assertEqual(report.appended, 0)
        self.assertEqual(report.failed, 0)

    def test_partial_counts_as_appended_with_warning(self):
        appender = mock.Mock(return_value=_Res("partial", errors=("finding row POST failed",)))
        report, code = _run(collector=_collector([_Item("A")]), appender=appender)
        self.assertEqual(code, 0)
        self.assertEqual(report.partial, 1)
        self.assertEqual(report.appended, 1)
        self.assertTrue(any("append_partial" in e for e in report.errors))

    def test_error_status_fails_run(self):
        appender = mock.Mock(side_effect=[_Res("inserted"),
                                          _Res("error", errors=("raw_signals POST failed",))])
        report, code = _run(collector=_collector([_Item("A"), _Item("B")]), appender=appender)
        self.assertEqual(code, 1)
        self.assertEqual(report.appended, 1)
        self.assertEqual(report.failed, 1)
        self.assertTrue(any("append_failed(B)" in e for e in report.errors))

    def test_append_exception_is_caught_and_counted(self):
        appender = mock.Mock(side_effect=RuntimeError("boom"))
        report, code = _run(collector=_collector([_Item("A")]), appender=appender)
        self.assertEqual(code, 1)
        self.assertEqual(report.failed, 1)
        self.assertTrue(any("append_raised(A)" in e for e in report.errors))


class TestCollectorFailureNotSilent(unittest.TestCase):
    def test_collect_error_exits_2(self):
        appender = mock.Mock()
        report, code = _run(collector=_collector([], err="DATA_GO_KR_SERVICE_KEY 환경변수 필요"),
                            appender=appender)
        self.assertEqual(code, 2)
        self.assertEqual(report.collected, 0)
        self.assertTrue(any("collect_failed" in e for e in report.errors))
        appender.assert_not_called()


class TestUrlVerifyGuard(unittest.TestCase):
    """nedrug 은 해외 IP 차단 — 러너에서 건별 verify 가 켜지면 전건이 느리게 실패한다."""

    def test_flag_on_aborts_before_collect(self):
        collector = mock.Mock()
        appender = mock.Mock()
        with mock.patch.dict(os.environ, {"ENABLE_MFDS_URL_VERIFY": "true"}):
            report, code = _run(collector=collector, appender=appender)
        self.assertEqual(code, 2)
        self.assertTrue(any("guard_violation" in e for e in report.errors))
        collector.assert_not_called()
        appender.assert_not_called()


class TestMainCli(unittest.TestCase):
    def test_real_load_requires_supabase_creds(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")}
        with mock.patch.dict(os.environ, env, clear=True):
            code = mod.main(["--from-date", "2025-02-01"])
        self.assertEqual(code, 2)

    def test_dry_run_needs_no_supabase_creds(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(collect_mfds_admin_action, "collect_mfds_admin_actions",
                                  _collector([_Item("A")])):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = mod.main(["--dry-run", "--from-date", "2025-02-01"])
        self.assertEqual(code, 0)
        self.assertIn("would_append", buf.getvalue())

    def test_max_pages_from_env(self):
        seen = {}

        def _spy(s, e, k):
            seen["cap"] = collect_mfds_admin_action.MAX_PAGES
            return [], None

        with mock.patch.dict(os.environ, {"GRM_MFDS_BACKFILL_MAX_PAGES": "77"}), \
                mock.patch.object(collect_mfds_admin_action, "collect_mfds_admin_actions", _spy):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = mod.main(["--dry-run", "--from-date", "2025-02-01"])
        self.assertEqual(code, 0)
        self.assertEqual(seen["cap"], 77)

    def test_allow_degraded_yield_flag_reaches_run(self):
        env = {k: v for k, v in os.environ.items()
               if k != "ENABLE_GMP_DEFICIENCY_TABLE"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(collect_mfds_gmp_inspection,
                                  "collect_mfds_gmp_inspections", _collector2([_Item("a")])):
            buf = io.StringIO()
            with redirect_stdout(buf):
                blocked = mod.main(_gmp_argv())
                allowed = mod.main(_gmp_argv("--allow-degraded-yield"))
        self.assertEqual(blocked, 2)
        self.assertEqual(allowed, 0)

    def test_reversed_window_exits_2(self):
        code = mod.main(["--dry-run", "--from-date", "2026-08-05", "--to-date", "2025-01-01"])
        self.assertEqual(code, 2)

    def test_service_key_falls_back_to_env(self):
        seen = {}

        def _spy(s, e, k):
            seen["key"] = k
            return [], None

        with mock.patch.dict(os.environ, {"DATA_GO_KR_SERVICE_KEY": "ENVKEY"}), \
                mock.patch.object(collect_mfds_admin_action, "collect_mfds_admin_actions", _spy):
            buf = io.StringIO()
            with redirect_stdout(buf):
                mod.main(["--dry-run", "--from-date", "2025-02-01"])
        self.assertEqual(seen["key"], "ENVKEY")


if __name__ == "__main__":
    unittest.main()


class _RecallItem(_Item):
    def __init__(self, doc_ref, date_iso, **raw):
        super().__init__(doc_ref, date_iso)
        self.raw_payload = raw


class TestItemsOutput(unittest.TestCase):
    """dry-run 이 원천 문서 목록을 별도 파일로 남긴다 — 옛 판(사유·날짜만 고친 회수)을 원천과 맞춰 보는 용도.
    보고서(단계 요약에 그대로 찍힘)와 표준출력에는 싣지 않는다."""

    ITEMS = [_RecallItem("recall-b", "2026-12-08", ENTRPS="업체", PRDUCT="제품", ITEM_SEQ="1",
                         STD_CD="8800", RECALL_COMMAND_DATE="20261208", RTRVL_RESN="품질부적합 우려",
                         EXTRA="빼야 할 칸"),
             _RecallItem("recall-a", "2026-10-21", ENTRPS="업체2", PRDUCT="제품2",
                         RECALL_COMMAND_DATE="20261021", RTRVL_RESN="자진회수")]

    def test_item_rows_keep_only_identifying_fields_sorted(self):
        rows = mod.item_rows("recall", self.ITEMS)
        self.assertEqual([r["document_id"] for r in rows], ["recall-a", "recall-b"])
        self.assertEqual(rows[1]["RTRVL_RESN"], "품질부적합 우려")
        self.assertEqual(rows[0]["ITEM_SEQ"], "")
        self.assertNotIn("EXTRA", rows[1])

    def test_every_source_has_a_field_list(self):
        self.assertEqual(set(mod.ITEM_FIELDS), set(mod.SOURCE_SPECS))

    def test_main_writes_items_file_but_not_into_report_or_stdout(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as d:
            items_path, report_path = Path(d) / "items.json", Path(d) / "report.json"
            with mock.patch.object(collect_mfds_recall, "collect_mfds_recall", _collector(self.ITEMS)):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = mod.main(["--source", "recall", "--dry-run", "--from-date", "2026-10-01",
                                     "--to-date", "2026-12-23", "--output", str(report_path),
                                     "--items-output", str(items_path)])
            self.assertEqual(code, 0)
            written = json.loads(items_path.read_text(encoding="utf-8"))
            self.assertEqual(written["schema_version"], mod.ITEMS_SCHEMA_VERSION)
            self.assertEqual(written["count"], 2)
            self.assertEqual(written["items"][1]["PRDUCT"], "제품")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertNotIn("items", report)
            self.assertNotIn("품질부적합 우려", buf.getvalue())
            self.assertNotIn("품질부적합 우려", report_path.read_text(encoding="utf-8"))


class TestWorkflowUploadsItems(unittest.TestCase):
    def test_workflow_writes_and_uploads_items_list(self):
        wf = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               ".github", "workflows", "grm-mfds-backfill.yml"), encoding="utf-8").read()
        self.assertIn("--items-output backfill_items.json", wf)
        self.assertIn("path: backfill_items.json", wf)
        self.assertNotIn("cat backfill_items.json", wf)


class TestHealthCarriesReceivedCount(unittest.TestCase):
    """원천 전체 건수(total_count)와 받은 행 수(raw_count)가 둘 다 보고서에 있어야 '다 받았다'를 판정한다."""

    def test_recall_raw_count_reaches_report(self):
        health = {"collected": 2, "total_count": 957, "raw_count": 957, "window_count": 3,
                  "excluded_count": 1, "duplicate_count": 0, "pages_seen": 10, "truncated": False,
                  "page_warnings": []}
        with mock.patch.object(collect_mfds_recall, "LAST_HEALTH", health):
            report, code = _run(source="recall", dry_run=True,
                                collector=_collector([_Item("r1"), _Item("r2")]), appender=mock.Mock())
        self.assertEqual(code, 0)
        for key in ("total_count", "raw_count", "window_count", "excluded_count", "duplicate_count"):
            self.assertEqual(report.source_health[key], health[key])


class TestDryRunTurnsOffItemLookups(unittest.TestCase):
    """dry-run 에서만 품목별 허가정보 조회를 끈다(판정에 안 쓰이는 보강이 실행 시간 대부분이었다)."""

    def setUp(self):
        import grm_mfds_item_class as ic
        self.ic = ic
        self.original = ic.LOOKUP_BUDGET

    def _spy(self, seen):
        def collector(s, e, k):
            seen.append(self.ic.LOOKUP_BUDGET)
            return [_Item("recall-x")], None
        return collector

    def test_dry_run_budget_is_zero_during_collect_and_restored(self):
        seen = []
        _run(source="recall", dry_run=True, collector=self._spy(seen), appender=mock.Mock())
        self.assertEqual(seen, [0])
        self.assertEqual(self.ic.LOOKUP_BUDGET, self.original)

    def test_real_backfill_keeps_lookups(self):
        seen = []
        appender = mock.Mock(return_value=_Res("inserted"))
        _run(source="recall", dry_run=False, collector=self._spy(seen), appender=appender)
        self.assertEqual(seen, [self.original])
        self.assertGreater(self.original, 0)

    def test_budget_restored_even_if_collector_raises(self):
        def boom(s, e, k):
            raise RuntimeError("x")
        with self.assertRaises(RuntimeError):
            _run(source="recall", dry_run=True, collector=boom, appender=mock.Mock())
        self.assertEqual(self.ic.LOOKUP_BUDGET, self.original)

    def test_lookup_returns_budget_exhausted_without_network_when_off(self):
        with mod.item_lookups_off(True), \
                mock.patch.object(self.ic, "http_get_json", side_effect=AssertionError("network")):
            out = self.ic.fetch_item_class("200402427", service_key="k")
        self.assertEqual(out[self.ic.KEY_LOOKUP], self.ic.LOOKUP_BUDGET_EXHAUSTED)


class _FakePaginator:
    def __init__(self, pages, total):
        self.pages, self.total_count, self.truncated = pages, total, False

    def __iter__(self):
        for p in self.pages:
            yield p, "https://apis.data.go.kr/masked"

    def health(self, label):
        return {}


def _raw(product, date_, reason, **kw):
    return {"PRDUCT": product, "ENTRPS": "업체", "ITEM_SEQ": "200000001", "STD_CD": "",
            "RECALL_COMMAND_DATE": date_, "RTRVL_RESN": reason, "BIZRNO": "1234567890", **kw}


class TestRecallKeepsEveryRawRow(unittest.TestCase):
    """수집기는 창 필터 **전** 원천 행을 공개 칸으로 남긴다 — 다음 대조가 API 를 다시 부르지 않게."""

    LONG = "사유 " * 300

    def _collect(self, pages, total):
        with mock.patch.object(collect_mfds_recall, "datago_paginate",
                               return_value=_FakePaginator(pages, total)), \
                mock.patch.object(collect_mfds_recall, "enrich_raw_payload", lambda *a, **k: None):
            return collect_mfds_recall.collect_mfds_recall(date(2026, 10, 1), date(2026, 10, 31), "k")

    def test_rows_outside_window_are_kept_with_public_fields_only(self):
        pages = [[_raw("창안", "20261015", "자진회수"), _raw("창밖", "20250101", self.LONG)]]
        items, err = self._collect(pages, 2)
        self.assertIsNone(err)
        self.assertEqual([i.raw_payload["PRDUCT"] for i in items], ["창안"])
        rows = collect_mfds_recall.LAST_SOURCE_ROWS
        self.assertEqual(sorted(r["PRDUCT"] for r in rows), ["창밖", "창안"])
        far = next(r for r in rows if r["PRDUCT"] == "창밖")
        self.assertEqual(far["RTRVL_RESN"], self.LONG.strip())  # 자르지 않는다
        self.assertEqual(far["date"], "2025-01-01")
        self.assertTrue(far["document_id"].startswith("recall-"))
        self.assertTrue(far["stable_key"].startswith("recallkey-"))
        self.assertNotIn("BIZRNO", far)
        self.assertEqual(set(far), {"document_id", "stable_key", "date",
                                    *collect_mfds_recall.SOURCE_ROW_FIELDS})

    def test_rows_reset_on_each_call(self):
        self._collect([[_raw("첫째", "20261015", "a")]], 1)
        self._collect([[_raw("둘째", "20261016", "b")]], 1)
        self.assertEqual([r["PRDUCT"] for r in collect_mfds_recall.LAST_SOURCE_ROWS], ["둘째"])


class TestSourceRowsFile(unittest.TestCase):
    ROWS = [{"document_id": "recall-b", "date": "2026-12-08", "PRDUCT": "제품"},
            {"document_id": "recall-a", "date": "2025-01-01", "PRDUCT": "옛 제품"}]

    def _main(self, health, d):
        import json
        from pathlib import Path
        path = Path(d) / "rows.json"
        with mock.patch.object(collect_mfds_recall, "collect_mfds_recall", _collector([_Item("recall-b")])), \
                mock.patch.object(collect_mfds_recall, "LAST_HEALTH", health), \
                mock.patch.object(collect_mfds_recall, "LAST_SOURCE_ROWS", list(self.ROWS)):
            with redirect_stdout(io.StringIO()) as buf:
                code = mod.main(["--source", "recall", "--dry-run", "--from-date", "2026-12-01",
                                 "--to-date", "2026-12-23", "--source-rows-output", str(path)])
        return code, json.loads(path.read_text(encoding="utf-8")), buf.getvalue()

    def test_complete_only_when_total_equals_received(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as d:
            code, doc, out = self._main({"total_count": 2, "raw_count": 2, "page_warnings": []}, d)
        self.assertEqual(code, 0)
        self.assertEqual(doc["schema_version"], mod.SOURCE_ROWS_SCHEMA_VERSION)
        self.assertTrue(doc["complete"])
        self.assertEqual((doc["total_count"], doc["raw_count"], doc["count"]), (2, 2, 2))
        self.assertEqual([r["document_id"] for r in doc["rows"]], ["recall-a", "recall-b"])
        self.assertNotIn("옛 제품", out)  # 표준출력·보고서에는 싣지 않는다

    def test_incomplete_when_counts_differ(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as d:
            _, doc, _ = self._main({"total_count": 957, "raw_count": 200, "page_warnings": []}, d)
        self.assertFalse(doc["complete"])

    def test_incomplete_on_page_warning(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as d:
            _, doc, _ = self._main({"total_count": 2, "raw_count": 2,
                                    "page_warnings": ["page=3 실패"]}, d)
        self.assertFalse(doc["complete"])

    def test_incomplete_when_total_is_zero(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as d:
            _, doc, _ = self._main({"total_count": 0, "raw_count": 0, "page_warnings": []}, d)
        self.assertFalse(doc["complete"])


class TestWorkflowUploadsSourceRows(unittest.TestCase):
    def test_workflow_writes_and_uploads_source_rows(self):
        wf = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               ".github", "workflows", "grm-mfds-backfill.yml"), encoding="utf-8").read()
        self.assertIn("--source-rows-output backfill_source_rows.json", wf)
        self.assertIn("name: mfds-backfill-source-rows", wf)
        self.assertIn("path: backfill_source_rows.json", wf)
        self.assertNotIn("cat backfill_source_rows.json", wf)
