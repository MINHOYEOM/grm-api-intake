"""findings_detail_stale_monitor — 483 상세 재번역(stale) 대기 정체 경보(2026-11-26).

재번역 대기열(`findings_detail_export --mode stale`)은 예약 실행에 연결돼 있지 않다. 소급으로 원문이 바뀐 뒤
아무도 대기열을 만들지 않으면 재번역이 조용히 멈춘다. 이 감시는 매일 대기 행 수를 세고, 0 보다 큰 상태가
3일 넘게 줄지 않으면 경보한다. 경보 규칙을 여기서 고정한다.
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import findings_detail_stale_monitor as m  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF = os.path.join(REPO, ".github", "workflows", "grm-findings-detail-stale-monitor.yml")
D = date(2026, 12, 10)


def _hist(*pairs):
    return [{"date": d, "stale": n} for d, n in pairs]


class TrendTest(unittest.TestCase):
    def test_not_decreasing_for_three_days_alarms(self):
        h = _hist(("2026-12-06", 700), ("2026-12-07", 700), ("2026-12-08", 700), ("2026-12-09", 700),
                  ("2026-12-10", 700))
        r = m.evaluate_trend(h, D)
        self.assertEqual(r["status"], "failure")
        self.assertEqual(r["breaches"][0]["code"], "detail-stale-not-decreasing")
        self.assertEqual(r["baseline"], {"date": "2026-12-07", "stale": 700})

    def test_growing_also_alarms(self):
        r = m.evaluate_trend(_hist(("2026-12-07", 10), ("2026-12-10", 40)), D)
        self.assertEqual(r["status"], "failure")

    def test_decreasing_is_ok(self):
        r = m.evaluate_trend(_hist(("2026-12-07", 700), ("2026-12-10", 650)), D)
        self.assertEqual((r["status"], r["breaches"]), ("ok", []))

    def test_zero_today_is_ok(self):
        r = m.evaluate_trend(_hist(("2026-12-07", 700), ("2026-12-10", 0)), D)
        self.assertEqual(r["status"], "ok")

    def test_short_history_is_warming_up_not_silent_ok(self):
        r = m.evaluate_trend(_hist(("2026-12-08", 700), ("2026-12-09", 700), ("2026-12-10", 700)), D)
        self.assertEqual(r["status"], "warming_up")
        self.assertEqual(r["breaches"], [])

    def test_baseline_is_latest_entry_at_least_three_days_old(self):
        # 3일 전 기록이 비어도(크론 지각·실패) 그보다 이전 기록을 기준으로 본다
        r = m.evaluate_trend(_hist(("2026-12-01", 900), ("2026-12-05", 500), ("2026-12-09", 300),
                                   ("2026-12-10", 500)), D)
        self.assertEqual(r["baseline"]["date"], "2026-12-05")
        self.assertEqual(r["status"], "failure")

    def test_missing_today_entry_is_error(self):
        self.assertEqual(m.evaluate_trend(_hist(("2026-12-07", 1)), D)["status"], "error")


class HistoryTest(unittest.TestCase):
    def test_same_day_rerun_replaces_entry_and_keeps_order(self):
        h = m.merge_history(_hist(("2026-12-09", 5), ("2026-12-10", 9)), D, {"stale": 7, "junk_only_skipped": 2})
        self.assertEqual([(x["date"], x["stale"]) for x in h], [("2026-12-09", 5), ("2026-12-10", 7)])
        self.assertEqual(h[-1]["junk_only_skipped"], 2)

    def test_history_is_capped(self):
        h = [{"date": f"2026-10-{d:02d}", "stale": 1} for d in range(1, 32)]
        self.assertEqual(len(m.merge_history(h, D, {"stale": 1})), m.HISTORY_KEEP)


class SameQueueFunctionTest(unittest.TestCase):
    """감시는 export 의 stale 대기열과 같은 함수로 센다 — 산문 증가 조건까지 같다."""

    TEXT = "Procedures designed to prevent microbiological contamination are not established."
    OLD = "Specifically, A. The operator handled unprotected sterile parts with gloved hands during setup."

    def test_counts_match_export_queue(self):
        import findings_detail_export as fde
        grown = self.OLD + " B. Containers with foreign matter are not classified as critical defects at all."
        findings = [
            {"finding_id": "f1", "raw_signal_id": "r1", "published_date": "2025-11-05",
             "finding_text": self.TEXT, "detail_text": self.OLD},
            {"finding_id": "f2", "raw_signal_id": "r2", "published_date": "2025-11-05",
             "finding_text": self.TEXT, "detail_text": self.OLD + " EMPlOVEE{S) SEE REVERSE"}]
        raws = [{"raw_signal_id": "r1", "raw_json": {"fda_483_observations": [
                    {"number": "1", "deficiency": self.TEXT, "detail": grown}]}},
                {"raw_signal_id": "r2", "raw_json": {"fda_483_observations": [
                    {"number": "1", "deficiency": self.TEXT, "detail": self.OLD}]}}]
        counts = m.count_stale(findings, raws)
        queue, stats = fde.build_queue(findings, raws, stale_only=True)
        self.assertEqual((counts["stale"], counts["junk_only_skipped"]), (len(queue), stats["junk_only_skipped"]))
        self.assertEqual((counts["stale"], counts["junk_only_skipped"]), (1, 1))


class ExportArtifactTest(unittest.TestCase):
    """[2026-11-26] 감시가 stale 원문 묶음을 아티팩트용 폴더에 쓴다 — 서비스 키 없는 번역 세션이 이걸 받는다.

    ① CLI(`findings_detail_export --mode stale`)와 같은 파일 ② 원문 말고 비밀값 없음 ③ stale 0 이면 안 씀."""

    KEY = "sb_secret_TEST_ONLY_do_not_leak_0123456789"
    URL = "https://example-test-project.supabase.co"

    def _inputs(self, grown=True):
        t, old = SameQueueFunctionTest.TEXT, SameQueueFunctionTest.OLD
        new = old + (" B. Containers with foreign matter are not classified as critical defects at all." if grown else "")
        findings = [{"finding_id": "f1", "raw_signal_id": "r1", "published_date": "2025-11-05",
                     "finding_text": t, "detail_text": old}]
        raws = [{"raw_signal_id": "r1", "raw_json": {"fda_483_observations": [
            {"number": "1", "deficiency": t, "detail": new}]}}]
        return findings, raws

    def _run_monitor(self, inputs, out):
        import tempfile
        from unittest.mock import patch
        import findings_detail_export as fde
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        tmp = temp_dir.name
        with patch.object(fde, "fetch_inputs", lambda base, key, mode: inputs), \
                patch.object(fde, "fetch_findings", lambda base, key, mode: []):
            m.main(["--supabase-url", self.URL, "--service-role-key", self.KEY, "--today", "2026-11-26",
                    "--output", os.path.join(tmp, "r.json"), "--export-dir", out])
        return tmp

    def test_artifact_matches_cli_export_and_holds_no_secret(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import findings_detail_export as fde
        inputs = self._inputs()
        a_dir = tempfile.TemporaryDirectory()
        self.addCleanup(a_dir.cleanup)
        b_dir = tempfile.TemporaryDirectory()
        self.addCleanup(b_dir.cleanup)
        a, b = a_dir.name, b_dir.name
        self._run_monitor(inputs, a)
        with patch.object(fde, "fetch_inputs", lambda base, key, mode: inputs):
            fde.main(["--mode", "stale", "--out", b, "--supabase-url", self.URL, "--service-role-key", self.KEY])
        files = lambda d: {str(p.relative_to(d)): p.read_text(encoding="utf-8") for p in Path(d).rglob("*.json")}  # noqa: E731
        self.assertEqual(files(a), files(b))
        self.assertIn(os.path.join("R", "R-0001.json"), files(a))
        import json
        rows = json.loads(files(a)[os.path.join("R", "R-0001.json")])
        self.assertEqual(sorted(rows[0]), ["detail_text", "finding_id", "finding_text_md5", "published_date"])
        for name, text in files(a).items():
            self.assertNotIn(self.KEY, text, name)
            self.assertNotIn("example-test-project", text, name)
            self.assertNotIn("service", text.lower(), name)

    def test_no_stale_rows_writes_nothing(self):
        import tempfile
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        out = os.path.join(temp_dir.name, "x")
        self._run_monitor(self._inputs(grown=False), out)
        self.assertFalse(os.path.exists(out))

    def test_export_and_monitor_stay_read_only(self):
        """두 파일 어디에도 쓰기 요청(PATCH·POST·DELETE·upsert)이 없다 — 감시 워크플로는 읽기 전용."""
        for name in ("findings_detail_export.py", "findings_detail_stale_monitor.py"):
            with open(os.path.join(REPO, name), encoding="utf-8") as fh:
                src = fh.read()
            self.assertIsNone(re.search(r"""["'](PATCH|POST|DELETE|PUT)["']|upsert|_patch_rows|_post_rows""", src), name)


class PendingTest(unittest.TestCase):
    """[2026-12-25] 국문 상세가 아예 없는 행 — 11-12 이후 공개분이 한 건도 채워지지 않았는데 경보가 없던 구멍."""

    TITLE = "Procedures designed to prevent microbiological contamination are not established."
    TODAY = date(2026, 12, 25)

    def _data(self, *rows):
        findings = [{"finding_id": i, "raw_signal_id": "r" + i, "published_date": "2026-12-01", "ingested_at": came,
                     "finding_text": self.TITLE, "detail_text": None} for i, came, _ in rows]
        raws = [{"raw_signal_id": "r" + i, "raw_json": {"fda_483_observations": [
            {"number": "1", "deficiency": self.TITLE, "detail": det}]}} for i, _, det in rows]
        return findings, raws

    def test_overdue_rows_alarm_and_new_rows_do_not(self):
        f, r = self._data(("a", "2026-12-02T19:00:00+00:00", "Specifically, A."),
                          ("b", "2026-12-22T19:00:00+00:00", "Specifically, B."))
        out, todo = m.evaluate_pending(f, r, self.TODAY, {})
        self.assertEqual((out["pending"], out["overdue"], out["oldest_ingested"]), (2, 1, "2026-12-02"))
        self.assertEqual([b["code"] for b in out["breaches"]], ["detail-pending-overdue"])
        out, _ = m.evaluate_pending(f[1:], r, self.TODAY, {})
        self.assertEqual((out["pending"], out["breaches"]), (1, []))

    def test_seven_days_is_not_yet_overdue(self):
        f, r = self._data(("a", "2026-12-18T00:00:00+00:00", "Specifically, A."))
        self.assertEqual(m.evaluate_pending(f, r, self.TODAY, {})[0]["overdue"], 0)

    def test_unknown_ingest_date_counts_as_overdue(self):
        f, r = self._data(("a", None, "Specifically, A."))
        self.assertEqual(m.evaluate_pending(f, r, self.TODAY, {})[0]["overdue"], 1)

    def test_title_only_observation_is_counted_apart(self):
        f, r = self._data(("a", "2026-12-02", ""))
        out, todo = m.evaluate_pending(f, r, self.TODAY, {})
        self.assertEqual((out["pending"], out["no_stored_detail"], out["breaches"], todo), (0, 1, [], []))

    def test_hold_applies_only_while_source_is_unchanged(self):
        import hashlib
        f, r = self._data(("a", "2026-12-02", "Sp3c|f1cally ~~"))
        md5 = hashlib.md5("Sp3c|f1cally ~~".encode()).hexdigest()
        out, todo = m.evaluate_pending(f, r, self.TODAY, {"a": md5})
        self.assertEqual((out["pending"], out["held"], out["breaches"], todo), (0, 1, [], []))
        f, r = self._data(("a", "2026-12-02", "Specifically, readable now."))
        self.assertEqual(m.evaluate_pending(f, r, self.TODAY, {"a": md5})[0]["overdue"], 1)

    def test_main_reports_and_writes_pending_bundle_without_changing_exit_code(self):
        import json
        import tempfile
        from unittest.mock import patch
        import findings_detail_export as fde
        f, r = self._data(("a", "2026-12-02", "Specifically, A."))
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(fde, "fetch_inputs", lambda b, k, mode: ([], r)), \
                patch.object(fde, "fetch_findings", lambda b, k, mode: f if mode == "pending" else []):
            rep, out = os.path.join(tmp, "r.json"), os.path.join(tmp, "p")
            code = m.main(["--supabase-url", ExportArtifactTest.URL, "--service-role-key", ExportArtifactTest.KEY,
                           "--today", "2026-12-25", "--output", rep, "--pending-export-dir", out])
            with open(rep, encoding="utf-8") as fh:
                report = json.load(fh)
            with open(os.path.join(out, "A", "A-0001.json"), encoding="utf-8") as fh:
                rows = json.load(fh)
        self.assertEqual((code, report["pending"]["overdue"]), (0, 1))
        self.assertEqual(sorted(rows[0]), ["detail_text", "finding_id", "finding_text_md5", "published_date"])

    def test_repo_hold_file_is_well_formed(self):
        for fid, md5 in m.load_holds(os.path.join(REPO, m.HOLD_PATH)).items():
            self.assertTrue(fid)
            self.assertRegex(md5, r"^[0-9a-f]{32}$")

    def test_workflow_uploads_bundle_and_has_its_own_issue(self):
        with open(WF, encoding="utf-8") as fh:
            wf = fh.read()
        self.assertIn("--pending-export-dir detail_pending_export", wf)
        self.assertIn("name: findings-detail-pending-${{ steps.stamp.outputs.date }}", wf)
        self.assertIn("const label = 'findings-detail-pending';", wf)
        self.assertIn("if (!p) {", wf)


class WorkflowContractTest(unittest.TestCase):
    def test_stale_source_artifact_step(self):
        wf = open(WF, encoding="utf-8").read()
        self.assertIn("--export-dir detail_stale_export", wf)
        m_ = re.search(r"- name: Upload stale re-translation source.*?(?=\n      - name:|\Z)", wf, re.S)
        self.assertIsNotNone(m_)
        step = m_.group(0)
        self.assertIn("name: findings-detail-stale-${{ steps.stamp.outputs.date }}", step)
        self.assertIn("path: detail_stale_export/", step)
        self.assertIn("retention-days: 7", step)
        self.assertIn("hashFiles('detail_stale_export/R/*.json') != ''", step)
        self.assertNotIn("secrets.", step)

    def setUp(self):
        with open(WF, encoding="utf-8") as fh:
            self.wf = fh.read()

    def test_runs_daily_and_calls_monitor_with_history(self):
        self.assertRegex(self.wf, r"cron:\s*'\d+ \d+ \* \* \*'")
        self.assertIn("python findings_detail_stale_monitor.py --history detail_stale_history.json", self.wf)
        self.assertIn("path: detail_stale_history.json", self.wf)
        self.assertIn("restore-keys: detail-stale-history-", self.wf)

    def test_breach_opens_issue_and_never_turns_job_red(self):
        # cache 는 job 성공 시에만 저장된다 — red 로 끝내면 그날 기록이 사라져 추세를 못 본다
        self.assertIn("continue-on-error: true", self.wf)
        self.assertIn("if: steps.monitor.outcome == 'failure'", self.wf)
        self.assertIn("if: steps.monitor.outcome == 'success'", self.wf)
        self.assertIsNone(re.search(r"^\s*exit 1\s*$", self.wf, re.M))

    def test_read_only_permissions(self):
        self.assertIn("contents: read", self.wf)
        self.assertNotIn("contents: write", self.wf)


if __name__ == "__main__":
    unittest.main()
