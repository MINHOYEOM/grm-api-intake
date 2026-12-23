"""수입경보 화면용 자료의 자동 갱신·뒤처짐 경보 계약(네트워크 없음)."""
import json
import pathlib
import re
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import automerge_gate  # noqa: E402
import import_alerts_freshness as f  # noqa: E402
import import_alerts_refresh as r  # noqa: E402

WF = ROOT / ".github" / "workflows"


def _row(key="A", **kw):
    row = {"alert_no": "66-40", "firm_key": f"66-40|INDIA|{key}", "firm_name": f"Firm {key}",
           "name_norm": f"FIRM {key}", "country": "INDIA", "city": "Pune", "firm_published": "2024-04-10",
           "product_codes": ["53LD99"], "active": True, "first_seen": "2026-11-09",
           "last_seen": "2026-12-23", "delisted_on": None}
    row.update(kw)
    return row


def _event(key, day, kind="products_changed"):
    return {"alert_no": "66-40", "firm_key": f"66-40|INDIA|{key}", "event": kind, "event_date": day}


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.base = [_row("A"), _row("B")]
        self.snap = r.build_snapshot(self.base, measured_on="2026-11-09")

    def judge(self, rows, events=(), today="2026-12-23"):
        return f.judge(self.snap, rows, list(events), today=today)

    def test_same_content_never_alarms_however_old(self):
        v = self.judge(self.base)
        self.assertEqual((v["reasons"], v["lag_days"], v["measured_on"]), ([], 0, "2026-11-09"))

    def test_fresh_change_after_long_quiet_does_not_alarm(self):
        """44일 조용하다가 오늘 새로 등재됐다 — 기준일 차이는 44일이지만 갱신 PR 이 도는 중이다."""
        v = self.judge(self.base + [_row("C", first_seen="2026-12-23")])
        self.assertEqual((v["reasons"], v["listed"]), ([], ["Firm C"]))

    def test_boundary_is_more_than_three_days(self):
        self.assertEqual(self.judge(self.base + [_row("C", first_seen="2026-12-20")])["reasons"], [])
        v = self.judge(self.base + [_row("C", first_seen="2026-12-19")])
        self.assertEqual((v["lag_days"], len(v["reasons"])), (4, 1))

    def test_unreflected_delisting_alarms_and_is_named(self):
        rows = [_row("A"), _row("B", active=False, last_seen="2026-11-13", delisted_on="2026-11-14")]
        v = self.judge(rows)
        self.assertEqual((v["delisted"], v["oldest_unreflected"]), (["Firm B"], "2026-11-14"))
        self.assertIn("해제됐는데 등재로 보이는 곳: Firm B", f.render_report(v))
        self.assertEqual(len(v["reasons"]), 1)

    def test_product_change_uses_event_date(self):
        rows = [_row("A", product_codes=["X1"]), _row("B")]
        self.assertEqual(self.judge(rows, [_event("A", "2026-12-22")])["reasons"], [])
        self.assertEqual(len(self.judge(rows, [_event("A", "2026-12-01")])["reasons"]), 1)
        # 기준일 이전에 이미 반영된 이력은 쓰지 않는다. 날짜를 모르면 세기만 한다.
        v = self.judge(rows, [_event("A", "2026-11-09")])
        self.assertEqual((v["reasons"], v["undated"]), ([], 1))

    def test_change_already_undone_is_not_a_lag(self):
        """바뀌었다가 되돌아와 지금 내용이 같으면 정상이다."""
        self.assertEqual(self.judge(self.base, [_event("A", "2026-12-01")])["reasons"], [])

    def test_stopped_ledger_alarms(self):
        self.assertEqual(self.judge(self.base, today="2026-12-26")["reasons"], [])
        v = self.judge(self.base, today="2026-12-27")
        self.assertEqual((v["ledger_age_days"], len(v["reasons"])), (4, 1))


class MainTest(unittest.TestCase):
    def run_main(self, rows, today="2026-12-23", fail=False):
        def fetch(u, k):
            if fail:
                raise RuntimeError("HTTP 500")
            return rows
        with tempfile.TemporaryDirectory() as td:
            data, report = pathlib.Path(td) / "a.json", pathlib.Path(td) / "r.txt"
            data.write_text(r.serialize(r.build_snapshot([_row("A")], measured_on="2026-11-09")), encoding="utf-8")
            before = data.read_bytes()
            rc = f.main(["--supabase-url", "https://x.supabase.co", "--service-role-key", "k",
                         "--data", str(data), "--report", str(report)],
                        fetch_rows=fetch, fetch_events=lambda u, k, since: [], today=today)
            self.assertEqual(data.read_bytes(), before)
            return rc, report.read_text(encoding="utf-8") if report.exists() else None

    def test_exit_codes(self):
        self.assertEqual(self.run_main([_row("A")])[0], 0)
        rc, report = self.run_main([_row("A"), _row("B", first_seen="2026-11-14")])
        self.assertEqual(rc, f.EXIT_STALE)
        self.assertIn("2026-11-14", report)
        self.assertEqual(self.run_main([], fail=True), (2, None))
        self.assertEqual(self.run_main([]), (2, None))

    def test_event_query_is_read_only_and_paged(self):
        calls = []

        class Http:
            def get(self, url, params=None, headers=None, timeout=None):
                calls.append((url, params))
                return type("R", (), {"status_code": 200, "json": lambda s: []})()
        self.assertEqual(f.fetch_events("https://x", "k", "2026-11-09", http=Http()), [])
        self.assertTrue(calls[0][0].endswith("/import_alert_event"))
        self.assertEqual(calls[0][1]["event_date"], "gt.2026-11-09")


class WorkflowWiringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refresh = (WF / "grm-import-alerts-refresh.yml").read_text(encoding="utf-8")
        cls.fresh = (WF / "grm-import-alerts-freshness.yml").read_text(encoding="utf-8")

    def test_refresh_follows_the_ledger_workflow(self):
        ledger = (WF / "grm-fda-import-alert.yml").read_text(encoding="utf-8")
        name = re.search(r"(?m)^name: (.+)$", ledger).group(1).strip()
        self.assertIn(f'workflows: ["{name}"]', self.refresh)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", self.refresh)

    def test_candidate_carries_goldens_and_automerge_label(self):
        self.assertIn("python web/tests/test_render.py --freeze", self.refresh)
        self.assertIn('git add -- "$DATA_PATH" web/tests/golden', self.refresh)
        self.assertIn(f"--label {automerge_gate.LABEL}", self.refresh)
        self.assertNotIn("gh pr merge", self.refresh)
        pr = {"headRefName": "automation/import-alerts-snapshot-1",
              "title": "chore: refresh FDA import alerts snapshot"}
        self.assertFalse(automerge_gate.is_publish_pr(pr, ["web/data/import_alerts.json"])[0])

    def test_gate_and_night_window_kept(self):
        self.assertIn("MAX_DROP_PCT: ${{ inputs.max_drop_pct || '20' }}", self.refresh)
        self.assertIn('--max-drop-pct "$MAX_DROP_PCT"', self.refresh)
        lo, hi = map(int, re.search(r'-ge (\d+) \] && \[ "\$NOW" -le (\d+)', self.refresh).groups())
        self.assertLessEqual(lo, 217)
        self.assertGreaterEqual(hi, 417)

    def test_alarm_is_a_separate_read_only_workflow(self):
        self.assertIn("schedule:", self.fresh)
        self.assertIn("contents: read", self.fresh)
        self.assertNotIn("contents: write", self.fresh)
        self.assertIn("python import_alerts_freshness.py", self.fresh)


if __name__ == "__main__":
    unittest.main()
