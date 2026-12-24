"""예약 작업이 실패하면 이슈가 열리는가 — 알림 없는 예약 작업이 다시 생기지 않게 한다.

2026-12-03 적합판정 월간 수집이 실패하고 3주 동안 아무도 몰랐다. CI 에 yaml 이 없어도 돌게 글자로 읽는다.
"""
import re
import unittest
from pathlib import Path

from schedule_catchup import APPLY_INPUTS

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows"
COMMON = "uses: ./.github/workflows/grm-schedule-failure-issue.yml"
# 감시 내용으로는 이슈를 열지만 자기 고장에 걸린 알림은 확인되지 않은 작업. 새로 넣지 않는다.
OWN_CONTENT_ALARM_ONLY = {
    "grm-automerge.yml", "grm-schedule-catchup.yml", "grm-site-error-watch.yml",
    "grm-findings-backlog-monitor.yml", "grm-linkedin-anatomy-watch.yml", "grm-newsletter-send.yml",
    "grm-ops-alarm.yml", "grm-publish-watchdog.yml",
}

# 이슈를 열지 않기로 정한 작업: 실패한 측정은 쓰지 않아 값이 낡고 운영 센터에 '측정 필요'로 드러난다
# (tests/test_ops_center_measure.py 가 그 결정을 지킨다).
NO_ISSUE_BY_DESIGN = {"grm-ops-measure.yml"}


def scheduled():
    for p in sorted(WF.glob("*.yml")):
        text = p.read_text(encoding="utf-8")
        if re.search(r"^  schedule:", text, re.M):
            yield p.name, text


class ScheduleFailureIssueTests(unittest.TestCase):
    def test_every_scheduled_workflow_reports_its_own_failure(self):
        silent = {name for name, text in scheduled()
                  if COMMON not in text
                  and not (re.search(r"if:.*(failure\(\)|always\(\)|failure)", text)
                           and re.search(r"issues\.create\b|gh issue create|issue", text, re.I))}
        self.assertEqual(silent - OWN_CONTENT_ALARM_ONLY - NO_ISSUE_BY_DESIGN, set())

    def test_callers_pass_the_real_job_result_and_only_on_scheduled_work(self):
        callers = [(n, t) for n, t in scheduled() if COMMON in t]
        self.assertEqual(len(callers), 19)
        for name, text in callers:
            with self.subTest(name):
                self.assertEqual(text.count(COMMON), 1)
                block = text.split("\n  failure-issue:\n")[1]
                job = re.search(r"^    needs: (\S+)$", block, re.M)[1]
                self.assertRegex(text.split("\n  failure-issue:\n")[0], rf"(?m)^  {re.escape(job)}:")
                self.assertIn(f"result: ${{{{ needs.{job}.result }}}}", block)
                # 보완기가 '실제 작업'으로 대신 띄우는 것만 봇 실행도 본다. 점검 실행(CHECK_INPUTS)의 성공은
                # 진짜 실패 이슈를 닫으면 안 되므로 넣지 않는다.
                when = "github.event_name == 'schedule'"
                if name in APPLY_INPUTS:
                    when = f"({when} || github.triggering_actor == 'github-actions[bot]')"
                self.assertIn(f"    if: ${{{{ always() && {when} }}}}\n", block)
                self.assertRegex(block, r"permissions:\n      issues: write\n")

    def test_issue_carries_no_log_content(self):
        text = (WF / "grm-schedule-failure-issue.yml").read_text(encoding="utf-8")
        self.assertNotIn("secrets.", text)
        self.assertNotRegex(text, r"listWorkflowRunLogs|downloadJobLogs|--log")
        self.assertNotRegex(text.split("script: |")[1], r"\$\{\{")     # 입력은 env 로만 — 스크립트 주입 방지


if __name__ == "__main__":
    unittest.main()
