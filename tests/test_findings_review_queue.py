#!/usr/bin/env python3
"""findings_review_queue — 검토 대기 큐 나이 측정·사람 판정 적용 테스트(HTTP 전부 목킹)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import findings_review_queue as q


_BASE = "https://example.supabase.co"
_KEY = "service-role-secret-token"
_NOW = datetime(2026, 11, 8, 0, 0, tzinfo=timezone.utc)
_REPO = Path(__file__).resolve().parents[1]


def _row(fid: str, days_ago: float | None, scope: str = "ok", source: str = "FDA Warning Letter") -> dict:
    ts = None if days_ago is None else (_NOW - timedelta(days=days_ago)).isoformat()
    return {"finding_id": fid, "source": source, "scope_status": scope,
            "document_id": "doc", "firm_name": "Firm | Inc", "ingested_at": ts}


class _Resp:
    def __init__(self, status: int, payload=None, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class SummarizeTest(unittest.TestCase):
    def test_empty_queue_is_ok(self):
        r = q.summarize([], now=_NOW, max_age_days=3)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["needs_review"], 0)
        self.assertIsNone(r["oldest_age_days"])

    def test_young_rows_are_not_overdue(self):
        r = q.summarize([_row("finding-a", 0.5), _row("finding-b", 3.0)], now=_NOW, max_age_days=3)
        self.assertEqual(r["status"], "ok")      # 3.0 은 초과가 아니다(경계 포함 허용)
        self.assertEqual(r["needs_review"], 2)
        self.assertEqual(r["oldest_age_days"], 3.0)

    def test_overdue_row_breaches_and_is_listed_oldest_first(self):
        rows = [_row("finding-a", 4), _row("finding-b", 111, scope="non_pharma"), _row("finding-c", 1)]
        r = q.summarize(rows, now=_NOW, max_age_days=3)
        self.assertEqual(r["status"], "overdue")
        self.assertEqual(r["overdue"], 2)
        self.assertEqual([x["finding_id"] for x in r["overdue_rows"]], ["finding-b", "finding-a"])
        self.assertEqual(r["needs_review_visible"], 2)
        self.assertEqual(r["by_scope"], {"non_pharma": 1, "ok": 2})

    def test_missing_timestamp_counts_as_overdue_not_zero_days(self):
        r = q.summarize([_row("finding-x", None)], now=_NOW, max_age_days=3)
        self.assertEqual(r["status"], "overdue")
        self.assertEqual(r["unknown_age"], 1)

    def test_out_of_scope_rows_get_longer_deadline(self):
        # #1759: 식품 업체 non_pharma WL 26건이 6.9일 → 경보. 범위 밖은 14일 기한.
        rows = [_row(f"finding-n{i}", 6.9, scope="non_pharma") for i in range(26)]
        r = q.summarize(rows, now=_NOW, max_age_days=3)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["overdue"], 0)
        self.assertEqual(r["out_of_scope_waiting"], 26)
        self.assertEqual(r["out_of_scope_max_age_days"], 14)

    def test_out_of_scope_past_deadline_still_alerts_and_ok_scope_keeps_short_deadline(self):
        rows = [_row("finding-old", 15, scope="non_pharma"), _row("finding-ok", 4, scope="ok"),
                _row("finding-new", 6.9, scope="non_pharma")]
        r = q.summarize(rows, now=_NOW, max_age_days=3)
        self.assertEqual([x["finding_id"] for x in r["overdue_rows"]], ["finding-old", "finding-ok"])
        self.assertEqual(r["out_of_scope_waiting"], 1)

    def test_out_of_scope_unknown_age_still_overdue(self):
        r = q.summarize([_row("finding-x", None, scope="non_pharma")], now=_NOW, max_age_days=3)
        self.assertEqual(r["status"], "overdue")

    def test_listing_is_capped_and_truncation_is_reported(self):
        rows = [_row(f"finding-{i:03d}", 10 + i) for i in range(q._MAX_LISTED + 5)]
        r = q.summarize(rows, now=_NOW, max_age_days=3)
        self.assertEqual(len(r["overdue_rows"]), q._MAX_LISTED)
        self.assertEqual(r["overdue_rows_truncated"], 5)


class MeasureFetchTest(unittest.TestCase):
    def test_fetch_filters_needs_review_only_and_never_reads_text(self):
        resp = _Resp(200, [], headers={"Content-Range": "*/0"})
        with mock.patch("findings_supabase_backfill.requests.get", return_value=resp) as g:
            report = q.run_measure(_BASE, _KEY, max_age_days=3, now=_NOW)
        params = g.call_args.kwargs["params"]
        self.assertEqual(params["review_status"], "eq.needs_review")
        self.assertNotIn("scope_status", params)            # 모든 scope 를 본다
        self.assertNotIn("finding_text", params["select"])
        self.assertEqual(report["status"], "ok")

    def test_http_error_is_error_status_without_key(self):
        resp = _Resp(500, None)
        with mock.patch("findings_supabase_backfill.requests.get", return_value=resp):
            report = q.run_measure(_BASE, _KEY, max_age_days=3, now=_NOW)
        self.assertEqual(report["status"], "error")
        self.assertTrue(report["errors"])
        self.assertNotIn(_KEY, repr(report))

    def test_main_exit_codes(self):
        rows = [_row("finding-a", 10)]
        # main() 은 진짜 현재 시각을 쓴다. 고정 _NOW 기준 10일 전 행은 달력이 가면 30일을 넘어 시험이 저절로 깨진다(11-28).
        rows[0]["ingested_at"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        resp = _Resp(200, rows, headers={"Content-Range": "0-0/1"})
        env = {"SUPABASE_URL": _BASE, "SUPABASE_SERVICE_ROLE_KEY": _KEY}
        with mock.patch.dict(os.environ, env), \
             mock.patch("findings_supabase_backfill.requests.get", return_value=resp), \
             mock.patch("builtins.print"):
            self.assertEqual(q.main(["measure"]), 1)
            self.assertEqual(q.main(["measure", "--max-age-days", "30"]), 0)


class DecisionsTest(unittest.TestCase):
    def _write(self, data) -> str:
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        self.addCleanup(os.remove, path)
        return path

    def test_committed_decision_file_is_valid(self):
        items = q.load_decisions(str(_REPO / "docs" / "findings_review_decisions_2026-11-08.json"))
        self.assertEqual(len(items), 7)

    def test_rejects_bad_decision_missing_reason_and_duplicates(self):
        for bad in (
            [{"finding_id": "finding-a", "decision": "maybe", "reason": "x"}],
            [{"finding_id": "finding-a", "decision": "accepted", "reason": ""}],
            [{"finding_id": "finding-a", "decision": "accepted", "reason": "x"},
             {"finding_id": "finding-a", "decision": "rejected", "reason": "y"}],
            [{"finding_id": "abc", "decision": "accepted", "reason": "x"}],
        ):
            with self.assertRaises(ValueError):
                q.load_decisions(self._write(bad))

    def test_committed_decision_file_2026_12_10_is_valid(self):
        items = q.load_decisions(str(_REPO / "docs" / "findings_review_decisions_2026-12-10.json"))
        self.assertEqual(len(items), 10)
        self.assertEqual(sum(1 for d in items if d["decision"] == "accepted"), 3)

    def test_rejects_finding_id_that_would_break_in_filter(self):
        for fid in ("finding-a,finding-b", "finding-a)", 'finding-"x"', "finding-"):
            with self.assertRaises(ValueError):
                q.load_decisions(self._write([{"finding_id": fid, "decision": "accepted", "reason": "x"}]))

    def test_dry_run_is_default_and_sends_nothing(self):
        items = [{"finding_id": "finding-a", "decision": "rejected", "reason": "x"}]
        get = _Resp(200, [{"finding_id": "finding-a", "review_status": "needs_review", "scope_status": "ok"}],
                    headers={"Content-Range": "0-0/1"})
        with mock.patch.object(q.requests, "patch") as p, \
             mock.patch("findings_supabase_backfill.requests.get", return_value=get):
            r = q.run_decide(_BASE, _KEY, items, apply=False)
        p.assert_not_called()
        self.assertEqual(r["mode"], "dry_run")
        self.assertEqual(r["planned_rejected"], 1)

    def test_dry_run_lists_each_row_with_current_status_and_never_reads_text(self):
        items = [{"finding_id": "finding-a", "decision": "accepted", "reason": "x"},
                 {"finding_id": "finding-b", "decision": "rejected", "reason": "y"},
                 {"finding_id": "finding-c", "decision": "rejected", "reason": "z"}]
        get = _Resp(200, [{"finding_id": "finding-a", "review_status": "needs_review", "scope_status": "ok"},
                          {"finding_id": "finding-b", "review_status": "rejected", "scope_status": "ok"}],
                    headers={"Content-Range": "0-1/2"})
        with mock.patch.object(q.requests, "patch") as p, \
             mock.patch("findings_supabase_backfill.requests.get", return_value=get) as g:
            r = q.run_decide(_BASE, _KEY, items, apply=False)
        p.assert_not_called()
        params = g.call_args.kwargs["params"]
        self.assertEqual(params["finding_id"], "in.(finding-a,finding-b,finding-c)")
        self.assertNotIn("finding_text", params["select"])
        self.assertEqual([x["outcome"] for x in r["rows"]], ["would_patch", "already_decided", "missing"])
        self.assertEqual(r["would_patch"], 1)
        self.assertEqual(r["errors"], [])

    def test_dry_run_lookup_error_is_reported_without_key(self):
        items = [{"finding_id": "finding-a", "decision": "accepted", "reason": "x"}]
        with mock.patch("findings_supabase_backfill.requests.get", return_value=_Resp(500, None)):
            r = q.run_decide(_BASE, _KEY, items, apply=False)
        self.assertTrue(r["errors"])
        self.assertNotIn(_KEY, repr(r))

    def test_markdown_summary_has_one_line_per_row_and_escapes_pipes(self):
        report = {"mode": "dry_run", "planned": 1, "planned_accepted": 1, "planned_rejected": 0,
                  "would_patch": 1, "errors": [],
                  "rows": [{"finding_id": "finding-a", "decision": "accepted", "reason": "a | b",
                            "current_status": "needs_review", "outcome": "would_patch"}]}
        md = q.render_decide_markdown(report, "docs/findings_review_decisions_x.json")
        self.assertIn("미리보기", md)
        self.assertIn("| 1 | `finding-a` | accepted | needs_review | 적용 시 변경 | a / b |", md)

    def test_main_decide_writes_summary_md(self):
        path = self._write([{"finding_id": "finding-a", "decision": "accepted", "reason": "x"}])
        fd, md = tempfile.mkstemp(suffix=".md")
        os.close(fd)
        self.addCleanup(os.remove, md)
        get = _Resp(200, [{"finding_id": "finding-a", "review_status": "needs_review", "scope_status": "ok"}],
                    headers={"Content-Range": "0-0/1"})
        env = {"SUPABASE_URL": _BASE, "SUPABASE_SERVICE_ROLE_KEY": _KEY}
        with mock.patch.dict(os.environ, env), mock.patch.object(q.requests, "patch") as p, \
             mock.patch("findings_supabase_backfill.requests.get", return_value=get), \
             mock.patch("builtins.print"):
            self.assertEqual(q.main(["decide", "--decisions", path, "--summary-md", md]), 0)
        p.assert_not_called()
        text = Path(md).read_text(encoding="utf-8")
        self.assertIn("`finding-a`", text)
        self.assertNotIn(_KEY, text)

    def test_apply_patches_with_needs_review_guard(self):
        items = [{"finding_id": "finding-a", "decision": "accepted", "reason": "x"},
                 {"finding_id": "finding-b", "decision": "rejected", "reason": "y"}]
        responses = [_Resp(200, [{"finding_id": "finding-a"}]), _Resp(200, [])]
        with mock.patch.object(q.requests, "patch", side_effect=responses) as p:
            r = q.run_decide(_BASE, _KEY, items, apply=True)
        self.assertEqual(r["patched"], 1)
        self.assertEqual(r["matched_zero"], 1)      # 이미 판정됨 — 멱등
        self.assertEqual([x["outcome"] for x in r["rows"]], ["patched", "matched_zero"])
        for call in p.call_args_list:
            self.assertEqual(call.kwargs["params"]["review_status"], "eq.needs_review")
        self.assertEqual(p.call_args_list[0].kwargs["json"], {"review_status": "accepted"})

    def test_apply_error_surfaces_status_not_key(self):
        items = [{"finding_id": "finding-a", "decision": "accepted", "reason": "x"}]
        with mock.patch.object(q.requests, "patch", return_value=_Resp(403, None)):
            r = q.run_decide(_BASE, _KEY, items, apply=True)
        self.assertIn("http_403", repr(r))
        self.assertNotIn(_KEY, repr(r))


class WorkflowContractTest(unittest.TestCase):
    def test_workflow_uses_label_reuses_issue_and_closes_on_recovery(self):
        text = (_REPO / ".github" / "workflows" / "grm-findings-review-queue.yml").read_text(encoding="utf-8")
        self.assertIn("const label = 'findings-review-queue';", text)
        self.assertIn("open.find(i => i.title === title)", text)       # 같은 이슈 재사용
        self.assertIn("steps.measure.outcome == 'success'", text)      # 정상 복귀 시 닫기
        self.assertIn("python findings_review_queue.py", text)
        # 입력은 env 로만 넘긴다(run 스크립트에 표현식 직접 삽입 금지)
        self.assertIn("MAX_AGE_DAYS: ${{ inputs.max_age_days }}", text)
        self.assertEqual(text.count("${{ inputs.max_age_days }}"), 1)


class DecideWorkflowContractTest(unittest.TestCase):
    """grm-findings-review-decide.yml 배선 — 수동 전용·apply 기본 false·입력은 env 로만·실패를 삼키지 않음."""

    def setUp(self):
        self.text = (_REPO / ".github" / "workflows" / "grm-findings-review-decide.yml").read_text(encoding="utf-8")

    def test_dispatch_only(self):
        self.assertIn("workflow_dispatch:", self.text)
        for trigger in ("schedule:", "push:", "pull_request:", "workflow_run:"):
            self.assertNotIn("\n  " + trigger, self.text)

    def test_inputs_decisions_required_and_apply_defaults_false(self):
        self.assertRegex(self.text, r"decisions:\n\s+description: [^\n]+\n\s+required: true")
        self.assertRegex(self.text, r"apply:\n(\s+[^\n]+\n)*?\s+type: boolean\n\s+default: false")

    def test_inputs_pass_through_env_only(self):
        self.assertEqual(self.text.count("${{ inputs.decisions }}"), 1)
        self.assertEqual(self.text.count("${{ inputs.apply }}"), 1)
        self.assertIn("DECISIONS: ${{ inputs.decisions }}", self.text)
        self.assertIn("APPLY: ${{ inputs.apply }}", self.text)

    def test_apply_flag_only_when_true_and_path_is_restricted(self):
        self.assertIn('if [[ "$APPLY" == "true" ]]; then', self.text)
        self.assertEqual(self.text.count("--apply"), 1)
        self.assertIn("^docs/findings_review_decisions_[0-9A-Za-z_-]+\\.json$", self.text)

    def test_calls_decide_and_writes_summary(self):
        self.assertIn("python findings_review_queue.py \"${args[@]}\"", self.text)
        self.assertIn("args=(decide --decisions \"$DECISIONS\"", self.text)
        self.assertIn("--summary-md review_decide_summary.md", self.text)
        self.assertIn("$GITHUB_STEP_SUMMARY", self.text)

    def test_secrets_masked_read_only_token_and_no_swallowed_failure(self):
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}", self.text)
        self.assertIn('echo "::add-mask::$SUPABASE_SERVICE_ROLE_KEY"', self.text)
        self.assertIn("permissions:\n  contents: read\n", self.text)
        self.assertIn("persist-credentials: false", self.text)
        self.assertNotIn("continue-on-error", self.text)
        self.assertNotIn("|| true", self.text)


if __name__ == "__main__":
    unittest.main()
