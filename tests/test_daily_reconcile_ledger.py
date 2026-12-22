import io
import json
import re
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import collect_mfds_admin_action
import collect_mfds_recall
import daily_reconcile_ledger as ledger
import grm_common
from tests.test_migration_function_grants import _statements, _violations


DAY = date(2026, 11, 25)
DB_ENV = {"SUPABASE_URL": "https://db.example", "SUPABASE_SERVICE_ROLE_KEY": "test"}
MIGRATION = Path(__file__).resolve().parents[1] / "web/migrations/171_coverage_daily.sql"


def _health(**changes):
    return {
        "total_count": 10,
        "raw_count": 10,
        "window_count": 6,
        "collected": 3,
        "excluded_count": 2,
        "duplicate_count": 1,
        "window_start": "2026-10-26",
        "window_end": DAY.isoformat(),
        "pages_seen": 1,
        "truncated": False,
        "page_warnings": [],
        **changes,
    }


class DailyReconcileLedgerTest(unittest.TestCase):
    def test_counts_only_source_window_and_separates_exclusions_and_duplicates(self):
        admin, recall = ledger.build_daily_rows(
            DAY, {"mfds_admin": _health(), "mfds_recall": _health()},
            {"mfds_admin": 3, "mfds_recall": 4},
        )
        self.assertEqual(admin["source_total"], 10)
        self.assertEqual(admin["source_count"], 6)
        self.assertEqual(admin["excluded_count"], 2)
        self.assertEqual(admin["duplicate_count"], 1)
        self.assertEqual(admin["difference"], 3)
        self.assertEqual(admin["unexplained_difference"], 0)
        self.assertEqual(admin["measurement_status"], "measured")
        self.assertEqual(recall["unexplained_difference"], -1)

    def test_missing_or_failed_collection_is_unavailable_even_if_counts_match(self):
        rows = ledger.build_daily_rows(
            DAY, {"mfds_admin": _health(failed=True)}, {"mfds_admin": 3, "mfds_recall": 0},
        )
        for row in rows:
            with self.subTest(source=row["source"]):
                self.assertEqual(row["measurement_status"], "unavailable")
                self.assertIsNone(row["difference"])
                self.assertIsNone(row["unexplained_difference"])

    def test_unverified_source_total_or_missing_db_count_is_unavailable(self):
        for total in (None, 0, True, -1, "10"):
            with self.subTest(total=total):
                row, _ = ledger.build_daily_rows(
                    DAY, {"mfds_admin": _health(total_count=total)}, {"mfds_admin": 3},
                )
                self.assertIsNone(row["difference"])
                self.assertEqual(row["measurement_status"], "unavailable")

        row, _ = ledger.build_daily_rows(DAY, {"mfds_admin": _health()}, {})
        self.assertEqual(row["measurement_status"], "unavailable")

    def test_partial_collection_cannot_raise_a_mismatch(self):
        for change in ({"truncated": True}, {"page_warnings": ["page=2 실패"]}, {"raw_count": 9}):
            with self.subTest(change=change):
                row, _ = ledger.build_daily_rows(
                    DAY, {"mfds_admin": _health(**change)}, {"mfds_admin": 3},
                )
                self.assertIsNone(row["unexplained_difference"])
                self.assertEqual(row["measurement_status"], "incomplete")

    def test_collectors_count_rows_after_date_filter_and_before_dedup(self):
        for module, collect in (
            (collect_mfds_admin_action, collect_mfds_admin_action.collect_mfds_admin_actions),
            (collect_mfds_recall, collect_mfds_recall.collect_mfds_recall),
        ):
            with self.subTest(module=module.__name__):
                outside = {"date": "2026-10-25"}
                inside = {"date": "2026-10-26"}
                paginator = Mock(total_count=4, truncated=False)
                paginator.__iter__ = Mock(return_value=iter([([outside, inside, inside, inside], "")]))
                # 실제 _DatagoPaginator 처럼 상한 건강값(dict)을 돌려준다(N4-1 cap_health).
                paginator.health = Mock(
                    side_effect=lambda label: grm_common.cap_health(label, 4, 1),
                )
                item = SimpleNamespace(document_id="same", signal_tier="Tier 3")
                with (
                    patch.object(module, "LAST_HEALTH", {}),
                    patch.object(module, "datago_paginate", return_value=paginator),
                    patch.object(module, "_item_date", side_effect=lambda raw: raw["date"]),
                    patch.object(module, "_to_item", side_effect=[None, item, item]),
                    patch.object(module, "log"),
                ):
                    items, error = collect(date(2026, 10, 26), DAY, "test")
                    self.assertIsNone(error)
                    self.assertEqual(items, [item])
                    self.assertEqual(module.LAST_HEALTH["raw_count"], 4)
                    self.assertEqual(module.LAST_HEALTH["window_count"], 3)
                    self.assertEqual(module.LAST_HEALTH["excluded_count"], 1)
                    self.assertEqual(module.LAST_HEALTH["duplicate_count"], 1)

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(dir=Path.cwd()))
        self.health_path = Path(directory) / "grm-health.json"
        self.health = {
            "run_date_kst": DAY.isoformat(),
            "mfds_reconcile_health": {"mfds_admin": _health(), "mfds_recall": _health()},
        }
        self.enterContext(patch.dict(ledger.os.environ, DB_ENV, clear=True))
        self.head = self.enterContext(patch.object(ledger.requests, "head"))
        self.head.return_value.headers = {"Content-Range": "0-2/3"}
        self.post = self.enterContext(patch.object(ledger.requests, "post"))
        # 저장 전 그날 행 읽기(protect_measured) — 기본은 '그날 행 없음'.
        self.get = self.enterContext(patch.object(ledger.requests, "get"))
        self.get.return_value.json.return_value = []
        self.alert = self.enterContext(patch.object(ledger, "_alert"))

    def _run(self, *args):
        self.health_path.write_text(json.dumps(self.health), encoding="utf-8")
        with io.TextIOWrapper(io.BytesIO(), encoding="ascii") as output:
            with redirect_stdout(output):
                self.assertEqual(ledger.main(["--health", str(self.health_path), *args]), 0)
            self.assertEqual(output.encoding, "utf-8")
            output.flush()
            return json.loads(output.buffer.getvalue())

    def test_default_dry_run_reads_windowed_counts_without_writing_or_alerting(self):
        self.head.return_value.headers = {"Content-Range": "0-1/2"}
        result = self._run()
        self.assertEqual(self.head.call_count, 2)
        for source, call in zip(ledger.SUPPORTED_SOURCES, self.head.call_args_list):
            self.assertEqual(call.args, ("https://db.example/rest/v1/raw_signals",))
            self.assertEqual(call.kwargs["params"], {
                "select": "raw_signal_id",
                "source": "eq.MFDS",
                "official_url": f"eq.{ledger.DATASET_URLS[source]}",
                "and": "(published_date.gte.2026-10-26,published_date.lte.2026-11-25)",
            })
            self.assertEqual(call.kwargs["headers"]["Prefer"], "count=exact")
        self.assertEqual(result["mfds_admin"]["unexplained_difference"], 1)
        self.post.assert_not_called()
        self.alert.assert_not_called()

    def test_apply_saves_one_row_and_alerts_only_unexplained_difference(self):
        self.head.side_effect = [
            Mock(headers={"Content-Range": "0-2/3"}),
            Mock(headers={"Content-Range": "*/0"}),
        ]
        result = self._run("--apply")
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.post.call_args.args, ("https://db.example/rest/v1/coverage_daily",))
        self.assertEqual(self.post.call_args.kwargs["params"], {"on_conflict": "day"})
        self.assertEqual(self.post.call_args.kwargs["json"], result)
        self.assertEqual(set(result), {"day", "mfds_admin", "mfds_recall"})
        self.alert.assert_called_once_with(DAY, [result["mfds_recall"]])

    def test_collection_failure_still_saves_daily_unavailable_row(self):
        result = self._run("--apply", "--collection-failed")
        self.head.assert_not_called()
        self.alert.assert_not_called()
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.kwargs["json"], result)
        self.assertEqual(result["day"], DAY.isoformat())
        for source in ledger.SUPPORTED_SOURCES:
            self.assertEqual(result[source]["measurement_status"], "unavailable")

    def test_intake_dry_run_never_writes_even_with_apply(self):
        self.health["dry_run"] = True
        self._run("--apply")
        self.post.assert_not_called()
        self.alert.assert_not_called()

    def test_sql_enables_rls_and_grants_no_client_access(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        statements = [" ".join(statement.lower().split()) for statement, _ in _statements(sql)]
        self.assertIn("alter table public.coverage_daily enable row level security", statements)
        self.assertIn(
            "revoke all on table public.coverage_daily from public, anon, authenticated",
            statements,
        )
        self.assertEqual(
            [statement for statement in statements if re.match(r"^grant\b", statement)],
            ["grant select, insert, update on table public.coverage_daily to service_role"],
        )
        self.assertFalse(_violations([(MIGRATION.name, sql)]))


class DailyReconcileAlertTest(unittest.TestCase):
    def test_alert_reuses_issue_route_and_skips_existing_daily_issue(self):
        row, _ = ledger.build_daily_rows(DAY, {"mfds_admin": _health()}, {"mfds_admin": 2})
        with patch.object(ledger.subprocess, "run") as gh:
            gh.return_value.stdout = "[]"
            ledger._alert(DAY, [row])

            command = gh.call_args.args[0]
            self.assertEqual(command[:3], ["gh", "issue", "create"])
            title = command[command.index("--title") + 1]
            self.assertTrue(title.startswith("[GRM 문제]"))
            self.assertIn("grm-intake,automation-warning", command)
            self.assertIn("설명되지 않은 차이 1건", command[command.index("--body") + 1])

            gh.reset_mock()
            gh.return_value.stdout = json.dumps([{"title": title}])
            ledger._alert(DAY, [row])
            gh.assert_called_once()
            self.assertEqual(gh.call_args.args[0][:3], ["gh", "issue", "list"])


def _id_health(ids=("a", "b", "c"), **changes):
    return _health(collected=len(ids), collected_ids=list(ids), window_count=len(ids) + 3,
                   total_count=len(ids) + 10, raw_count=len(ids) + 10, **changes)


class IdSetReconcileTest(unittest.TestCase):
    """건수가 아니라 id 집합으로 비교한다 — DB 에만 있는 행은 경보하지 않는다."""

    def _row(self, db_ids, health=None):
        row, _ = ledger.build_daily_rows(
            DAY, {"mfds_admin": health or _id_health()}, {}, {"mfds_admin": db_ids})
        return row

    def test_extra_rows_only_in_db_do_not_alarm(self):
        # 건수 비교였다면 규칙 변경으로 제외된 행·사유 수정 고아 행 때문에 매일 차이가 났다.
        row = self._row({"a", "b", "c", "orphan1", "orphan2"})
        self.assertEqual(row["unexplained_difference"], 0)
        self.assertEqual(row["missing_count"], 0)
        self.assertEqual(row["extra_in_db_count"], 2)
        self.assertEqual(row["extra_in_db_ids"], ["orphan1", "orphan2"])
        self.assertEqual(row["measurement_status"], "measured")

    def test_missing_from_db_alarms_with_ids(self):
        row = self._row({"a", "b"})
        self.assertEqual(row["unexplained_difference"], 1)
        self.assertEqual(row["missing_ids"], ["c"])

    def test_same_count_but_different_ids_is_still_a_miss(self):
        row = self._row({"a", "b", "x"})
        self.assertEqual(row["missing_ids"], ["c"])
        self.assertEqual(row["extra_in_db_ids"], ["x"])
        self.assertEqual(row["unexplained_difference"], 1)

    def test_id_lists_are_capped_but_counts_are_exact(self):
        ids = [f"id{n:04d}" for n in range(ledger.ID_LIST_CAP + 7)]
        row = self._row(set(), _id_health(ids))
        self.assertEqual(row["missing_count"], len(ids))
        self.assertEqual(len(row["missing_ids"]), ledger.ID_LIST_CAP)

    def test_inconsistent_id_list_falls_back_to_count_comparison(self):
        health = _health(collected_ids=["a", "b"])  # collected=3 과 안 맞는다
        row, _ = ledger.build_daily_rows(DAY, {"mfds_admin": health}, {"mfds_admin": 3},
                                         {"mfds_admin": {"a"}})
        self.assertNotIn("reconcile_mode", row)
        self.assertEqual(row["unexplained_difference"], 0)

    def test_alert_body_names_missing_and_marks_extras_as_non_alarm(self):
        row = self._row({"a", "b", "orphan"})
        with patch.object(ledger.subprocess, "run") as gh:
            gh.return_value.stdout = "[]"
            ledger._alert(DAY, [row])
            body = gh.call_args.args[0][gh.call_args.args[0].index("--body") + 1]
        self.assertIn("DB에 없는 문서 1건", body)
        self.assertIn("경보 대상 아님", body)
        self.assertNotIn("c", row["extra_in_db_ids"])


class IdSetMainTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(dir=Path.cwd()))
        self.path = Path(directory) / "grm-health.json"
        self.enterContext(patch.dict(ledger.os.environ, DB_ENV, clear=True))
        self.get = self.enterContext(patch.object(ledger.requests, "get"))
        self.head = self.enterContext(patch.object(ledger.requests, "head"))
        self.post = self.enterContext(patch.object(ledger.requests, "post"))
        self.alert = self.enterContext(patch.object(ledger, "_alert"))

    def _run(self, db_rows):
        self.get.return_value.json.return_value = [{"document_id": d} for d in db_rows]
        payload = {"run_date_kst": DAY.isoformat(),
                   "mfds_reconcile_health": {"mfds_admin": _id_health(), "mfds_recall": _id_health()}}
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        with io.TextIOWrapper(io.BytesIO(), encoding="ascii") as out:
            with redirect_stdout(out):
                code = ledger.main(["--health", str(self.path), "--apply"])
            out.flush()
            printed = out.buffer.getvalue().decode("utf-8")
        return code, printed

    def test_extras_do_not_alert_and_ids_stay_out_of_public_log(self):
        code, printed = self._run(["a", "b", "c", "orphan-secret"])
        self.assertEqual(code, 0)
        self.head.assert_not_called()
        self.alert.assert_not_called()
        saved = self.post.call_args.kwargs["json"]
        self.assertEqual(saved["mfds_admin"]["extra_in_db_ids"], ["orphan-secret"])
        self.assertNotIn("orphan-secret", printed)
        self.assertEqual(json.loads(printed)["mfds_admin"]["extra_in_db_count"], 1)

    def test_true_miss_alerts(self):
        self._run(["a", "b"])
        self.alert.assert_called_once()
        self.assertEqual(self.alert.call_args.args[1][0]["missing_ids"], ["c"])


def _id_row(missing, count=None, **changes):
    return {"reconcile_mode": "id_set", "missing_ids": list(missing),
            "missing_count": len(missing) if count is None else count,
            "unexplained_difference": len(missing) if count is None else count,
            "measurement_status": "measured",
            "window_start": "2026-10-26", "window_end": DAY.isoformat(), **changes}


class CloseEvidenceTest(unittest.TestCase):
    """지난 날짜 이슈는 id 근거가 완전할 때만 닫는다 — 목록이 잘렸거나 건수 비교 시절이면 그대로 둔다."""

    def test_closes_when_every_missing_id_is_now_present(self):
        lines = ledger.close_evidence({"mfds_admin": _id_row(["secret-a", "secret-b"]),
                                       "mfds_recall": _id_row([])}, {"secret-a", "secret-b"})
        self.assertEqual(len(lines), 2)
        self.assertIn("2건이 모두 지금 DB 또는 제외 장부에 있음", lines[0])
        self.assertNotIn("secret", "".join(lines))

    def test_keeps_open_when_an_id_is_still_absent(self):
        self.assertIsNone(ledger.close_evidence({"mfds_admin": _id_row(["a", "b"]),
                                                 "mfds_recall": _id_row([])}, {"a"}))

    def test_rerun_that_overwrote_a_miss_with_unavailable_keeps_issue_open(self):
        # 첫 실행: 회수 놓침 → 이슈. 같은 날 재실행: 회수 API 시간 초과로 그 칸이 측정 불가로 덮였다.
        overwritten = {"measurement_status": "unavailable", "unexplained_difference": None,
                       "window_start": "2026-10-26", "window_end": DAY.isoformat()}
        self.assertIsNone(ledger.close_evidence({"mfds_admin": _id_row([]),
                                                 "mfds_recall": overwritten}, set()))

    def test_missing_source_row_keeps_issue_open(self):
        self.assertIsNone(ledger.close_evidence({"mfds_admin": _id_row([])}, set()))

    def test_keeps_open_when_list_was_capped(self):
        row = _id_row(["a"], count=51)
        self.assertIsNone(ledger.close_evidence({"mfds_admin": row, "mfds_recall": _id_row([])}, {"a"}))

    def test_keeps_open_when_list_is_missing(self):
        row = _id_row(["a"])
        del row["missing_ids"]
        self.assertIsNone(ledger.close_evidence({"mfds_admin": row, "mfds_recall": _id_row([])}, {"a"}))

    def test_keeps_open_for_count_mode_alerts(self):
        count_row = {"unexplained_difference": -6, "window_start": "2026-11-08", "window_end": "2026-12-08"}
        self.assertIsNone(ledger.close_evidence({"mfds_admin": count_row}, set()))
        self.assertIsNone(ledger.close_evidence({"mfds_admin": count_row,
                                                 "mfds_recall": _id_row([])}, set()))

    def test_unmeasured_day_has_no_evidence(self):
        self.assertIsNone(ledger.close_evidence({"mfds_admin": {"measurement_status": "unavailable",
                                                                "unexplained_difference": None}}, set()))


class CloseResolvedTest(unittest.TestCase):
    def setUp(self):
        self.get = self.enterContext(patch.object(ledger.requests, "get"))
        self.gh = self.enterContext(patch.object(ledger.subprocess, "run"))

    def _issues(self, *pairs):
        return json.dumps([{"number": n, "title": ledger._alert_title(d)} for n, d in pairs])

    def _route(self, ledger_rows, present):
        def get(url, headers=None, params=None, timeout=None):
            response = Mock()
            if url.endswith("/coverage_daily"):
                day = params["day"].removeprefix("eq.")
                response.json.return_value = [ledger_rows[day]] if day in ledger_rows else []
            else:
                asked = params["document_id"].removeprefix("in.(").removesuffix(")").split(",")
                table = url.rsplit("/", 1)[-1]
                response.json.return_value = [{"document_id": i} for i in asked if i in present.get(table, ())]
            return response
        self.get.side_effect = get

    def test_closes_only_resolved_id_set_days_with_comment_and_without_ids(self):
        old, resolved, open_ = date(2026, 11, 20), date(2026, 11, 22), date(2026, 11, 23)
        self.gh.return_value.stdout = self._issues((1, old), (2, resolved), (3, open_),
                                                   (4, date(2026, 11, 30)))
        self._route({old.isoformat(): {"mfds_admin": {"unexplained_difference": -6}},
                     resolved.isoformat(): {"mfds_admin": _id_row(["admin-secret-1"]),
                                            "mfds_recall": _id_row(["recall-secret-2"])},
                     open_.isoformat(): {"mfds_admin": _id_row(["admin-gone"])}},
                    {"raw_signals": {"admin-secret-1"}, "intake_exclusion": {"recall-secret-2"}})
        self.assertEqual(ledger.close_resolved("https://db.example", {}, DAY), 1)
        close_calls = [c.args[0] for c in self.gh.call_args_list if c.args[0][:3] == ["gh", "issue", "close"]]
        self.assertEqual(len(close_calls), 1)
        self.assertEqual(close_calls[0][3], "2")
        comment = close_calls[0][close_calls[0].index("--comment") + 1]
        self.assertIn("id 대조", comment)
        self.assertNotIn("secret", comment)

    def test_ignores_titles_that_are_not_exact_daily_alerts(self):
        self.gh.return_value.stdout = json.dumps([
            {"number": 9, "title": ledger._alert_title(date(2026, 11, 22)) + " (재발)"}])
        self.assertEqual(ledger.close_resolved("https://db.example", {}, DAY), 0)
        self.get.assert_not_called()


class CloseWiringTest(IdSetMainTest):
    def test_main_closes_only_with_gh_token_and_failure_never_changes_exit_code(self):
        closer = self.enterContext(patch.object(ledger, "close_resolved", side_effect=ledger.requests.ConnectionError))
        code, _ = self._run(["a", "b", "c"])
        self.assertEqual(code, 0)
        closer.assert_not_called()
        with patch.dict(ledger.os.environ, {"GH_TOKEN": "t"}):
            code, _ = self._run(["a", "b", "c"])
        self.assertEqual(code, 0)
        closer.assert_called_once()


def _raw(firm, product, item="1", reason="r"):
    return json.dumps({"ENTRPS": firm, "PRDUCT": product, "ITEM_SEQ": item, "RTRVL_RESN": reason},
                      ensure_ascii=False)


class StaleVersionSuspectTest(unittest.TestCase):
    """같은 업체·제품 행이 원천에 있는데 DB 에만 남은 회수 행을 '옛 판 의심'으로 센다(처리는 하지 않음)."""

    def test_counts_orphans_whose_item_is_still_listed(self):
        raw = {"old": _raw("업체", "제품", reason="자진회수"), "new": _raw("업체", "제품"),
               "gone": _raw("다른업체", "제품")}
        self.assertEqual(ledger.stale_version_suspects(["old", "gone"], {"new"}, raw), ["old"])

    def test_unreadable_rows_are_not_suspects(self):
        raw = {"old": "{not json", "new": _raw("업체", "제품")}
        self.assertEqual(ledger.stale_version_suspects(["old"], {"new"}, raw), [])

    def test_main_saves_suspects_but_prints_only_counts(self):
        class Main(IdSetMainTest):
            pass
        case = Main("test_true_miss_alerts")
        case.setUp()
        try:
            rows = {"a": _raw("업체", "제품"), "b": _raw("x", "y"), "c": _raw("z", "w"),
                    "old-secret": _raw("업체", "제품", reason="old")}

            def get(url, headers=None, params=None, timeout=None):
                response = Mock()
                if params.get("select") == "document_id,raw_json":
                    asked = params["document_id"].removeprefix("in.(").removesuffix(")").split(",")
                    response.json.return_value = [{"document_id": i, "raw_json": rows[i]} for i in asked if i in rows]
                else:
                    response.json.return_value = [{"document_id": d} for d in ("a", "b", "c", "old-secret")]
                return response
            case.get.side_effect = get
            err = io.StringIO()
            with patch.object(ledger.sys, "stderr", err):
                code, printed = case._run([])
            self.assertEqual(code, 0)
            saved = case.post.call_args.kwargs["json"]
            self.assertEqual(saved["mfds_recall"]["stale_version_suspect_ids"], ["old-secret"])
            self.assertEqual(saved["mfds_recall"]["stale_version_suspect_count"], 1)
            self.assertNotIn("stale_version_suspect_count", saved["mfds_admin"])
            self.assertNotIn("old-secret", printed + err.getvalue())
            self.assertIn("옛 판 의심", err.getvalue())
        finally:
            case.doCleanups()



class ProtectMeasuredTest(unittest.TestCase):
    """같은 날 재실행이 측정 불가면 앞선 측정을 남기고, 그 사실은 칸 안에 붙인다."""

    MEASURED = {"measurement_status": "measured", "reconcile_mode": "id_set", "missing_ids": ["m"],
                "missing_count": 1, "unexplained_difference": 1}
    UNAVAILABLE = {"measurement_status": "unavailable", "unexplained_difference": None}

    def _ledger(self, admin, recall):
        return {"day": DAY.isoformat(), "mfds_admin": admin, "mfds_recall": recall}

    def test_new_measured_value_wins(self):
        newer = dict(self.MEASURED, missing_ids=[], missing_count=0, unexplained_difference=0)
        payload, notes = ledger.protect_measured(
            self._ledger(newer, newer), {"mfds_admin": self.MEASURED, "mfds_recall": self.MEASURED})
        self.assertEqual(payload["mfds_recall"], newer)
        self.assertEqual(notes, [])

    def test_unmeasured_rerun_keeps_earlier_measurement_and_marks_it(self):
        payload, notes = ledger.protect_measured(
            self._ledger(self.MEASURED, self.UNAVAILABLE),
            {"mfds_admin": self.MEASURED, "mfds_recall": self.MEASURED}, run_id="77")
        kept = payload["mfds_recall"]
        self.assertEqual(kept["missing_ids"], ["m"])
        self.assertEqual(kept[ledger.RERUN_NOTE_KEY], {"measurement_status": "unavailable", "run_id": "77"})
        self.assertEqual(len(notes), 1)
        self.assertIn("앞선 측정을 남김", notes[0])

    def test_unmeasured_without_earlier_measurement_is_saved_as_is(self):
        payload, notes = ledger.protect_measured(self._ledger(self.MEASURED, self.UNAVAILABLE), {})
        self.assertEqual(payload["mfds_recall"], self.UNAVAILABLE)
        self.assertEqual(notes, [])

    def test_read_failure_drops_only_unmeasured_columns_with_distinct_log(self):
        payload, notes = ledger.protect_measured(self._ledger(self.MEASURED, self.UNAVAILABLE), None)
        self.assertNotIn("mfds_recall", payload)
        self.assertEqual(payload["mfds_admin"], self.MEASURED)
        self.assertEqual(len(notes), 1)
        self.assertIn("읽지 못해", notes[0])
        self.assertNotIn("앞선 측정을 남김", notes[0])

    def test_main_reads_day_row_before_saving(self):
        case = DailyReconcileLedgerTest("test_collection_failure_still_saves_daily_unavailable_row")
        case.setUp()
        try:
            case.get.return_value.json.return_value = [
                {"day": DAY.isoformat(), "mfds_admin": self.MEASURED, "mfds_recall": self.MEASURED}]
            err = io.StringIO()
            with patch.object(ledger.sys, "stderr", err):
                case._run("--apply", "--collection-failed")
            saved = case.post.call_args.kwargs["json"]
            for source in ledger.SUPPORTED_SOURCES:
                self.assertEqual(saved[source]["measurement_status"], "measured")
                self.assertEqual(saved[source][ledger.RERUN_NOTE_KEY]["measurement_status"], "unavailable")
            self.assertEqual(case.get.call_args.kwargs["params"]["day"], f"eq.{DAY.isoformat()}")
        finally:
            case.doCleanups()
