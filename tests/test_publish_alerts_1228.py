"""2026-12-28 — 월요일 발행 단계가 멈추면 알림이 실제로 나가는가.

워크플로의 셸을 그대로 잘라 가짜 gh 로 돌린다. 가짜 gh 는 받은 인자와 본문만 적고 네트워크를 쓰지 않는다.
"""
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")
FAKE_GH = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$GH_LOG"
if [ "$1 $2" = "issue list" ]; then printf '%s' "$GH_FOUND"; exit 0; fi
while [ $# -gt 0 ]; do if [ "$1" = "--body-file" ]; then cat "$2" >> "$GH_BODY"; fi; shift; done
exit "${GH_RC:-0}"
"""
REPLY_LINES = ("회신 칸: 채운 카드 1장 · 못 채운 카드 1장 · 실을 것이 없는 카드 1장\n"
               "- 못 채움 · Acme \"Q\" $HOME Inc. (`abc123`): 쓰지 않음(회사 회신)\n"
               "- 실을 것 없음 · Other (`def456`): 서한에 없음\n")


def step(workflow: str, name: str) -> str:
    text = (ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8")
    body = text.split(f"      - name: {name}\n", 1)[1]
    return re.split(r"\n      - ", body, maxsplit=1)[0] + "\n"


@unittest.skipUnless(BASH, "bash 없음")
class AlertScripts(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "bin").mkdir()
        gh = self.d / "bin" / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8", newline="\n")
        gh.chmod(0o755)

    def run_step(self, workflow, name, found="", rc=0, **env):
        script = textwrap.dedent(step(workflow, name).split("        run: |\n", 1)[1])
        for k, v in {"steps.r.outputs.pub": "2026-12-28", "github.repository_owner": "o",
                     "github.repository": "o/r"}.items():
            script = script.replace("${{ " + k + " }}", v)
        self.assertNotIn("${{", script)
        for f in ("log", "body"):
            (self.d / f).write_text("", encoding="utf-8")
        e = dict(os.environ, GH_LOG="log", GH_BODY="body", GH_FOUND=found, GH_RC=str(rc), RUNNER_TEMP=".",
                 GITHUB_SERVER_URL="https://github.com", GITHUB_REPOSITORY="o/r", GITHUB_REPOSITORY_OWNER="o",
                 GITHUB_RUN_ID="77", **env)
        r = subprocess.run([BASH, "-e", "-s"], input=('export PATH="$PWD/bin:$PATH"\n' + script).encode("utf-8"),
                           cwd=self.d, env=e, capture_output=True)
        return (r.returncode, (self.d / "log").read_text(encoding="utf-8").splitlines(),
                (self.d / "body").read_text(encoding="utf-8"), r.stderr.decode("utf-8", "replace"))

    def test_blank_card_issue_is_opened_with_only_the_blank_cards(self):
        (self.d / "reply_lines.md").write_text(REPLY_LINES, encoding="utf-8", newline="\n")
        rc, log, body, err = self.run_step("grm-web-publish.yml", "회신 칸이 빈 카드 알림")
        self.assertEqual((rc, len(log)), (0, 2), err)
        self.assertTrue(log[1].startswith("issue create -R o/r --title [회신 칸] 2026-12-28 호에 빈 카드가 있습니다 "), log)
        self.assertIn("--label automation-warning --assignee o ", log[1])
        self.assertIn('- 못 채움 · Acme "Q" $HOME Inc. (`abc123`)', body)
        self.assertNotIn("실을 것 없음", body)
        self.assertIn("승인하기 전에", body)

    def test_blank_card_issue_already_open_gets_a_comment(self):
        (self.d / "reply_lines.md").write_text(REPLY_LINES, encoding="utf-8", newline="\n")
        rc, log, _, err = self.run_step("grm-web-publish.yml", "회신 칸이 빈 카드 알림", found="41")
        self.assertEqual(rc, 0, err)
        self.assertTrue(log[1].startswith("issue comment 41 -R o/r "), log)

    def test_assemble_failure_opens_an_issue_with_the_run_link(self):
        for pub, shown in (("2026-12-28", "2026-12-28"), ("", "날짜 미확인")):
            rc, log, body, err = self.run_step("grm-web-publish.yml", "발행 조립 실패 알림", PUB=pub)
            self.assertEqual(rc, 0, err)
            self.assertIn(f"issue create -R o/r --title [발행 조립] {shown} 호가 멈췄습니다 --label automation-failure", log[1])
            self.assertIn("https://github.com/o/r/actions/runs/77", body)

    def test_bridge_failure_alerts_only_for_todays_issue(self):
        today = (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")
        name = "브릿지 실패 알림"
        rc, log, body, err = self.run_step("grm-delta-bridge.yml", name, EVENT="push", IN_DATE="",
                                           GITHUB_REF_NAME=f"claude/company-{today}")
        self.assertEqual(rc, 0, err)
        self.assertIn(f"issue create -R o/r --title [발행 브릿지] {today} 호를 가져오지 못했습니다", log[1])
        self.assertIn("/actions/runs/77", body)
        rc, log, _, err = self.run_step("grm-delta-bridge.yml", name, EVENT="push", IN_DATE="",
                                        GITHUB_REF_NAME="claude/company-2026-01-02")
        self.assertEqual((rc, log), (0, []), err)
        rc, log, _, err = self.run_step("grm-delta-bridge.yml", name, EVENT="schedule", IN_DATE="", GITHUB_REF_NAME="main")
        self.assertEqual((rc, len(log)), (0, 2), err)


class AlertWiring(unittest.TestCase):
    def test_failure_steps_run_on_failure_and_not_in_rehearsals(self):
        self.assertIn("if: failure() && github.event.inputs.rehearsal_branch == ''",
                      step("grm-web-publish.yml", "발행 조립 실패 알림"))
        self.assertIn("if: failure() && github.event.inputs.compare_only != 'true'",
                      step("grm-delta-bridge.yml", "브릿지 실패 알림"))
        for wf in ("grm-web-publish.yml", "grm-delta-bridge.yml"):
            self.assertRegex((ROOT / ".github/workflows" / wf).read_text(encoding="utf-8"), r"\n  issues: write ")

    def test_watchdog_does_not_close_the_alarm_it_just_opened(self):
        wf = "grm-publish-watchdog.yml"
        text = (ROOT / ".github/workflows" / wf).read_text(encoding="utf-8")
        close = text.split("      - name: 이슈 해소 처리", 1)[1]
        self.assertIn("&& steps.alarm.outputs.escalate != 'true'", close.split("uses:", 1)[0])
        opened = step(wf, "운영 경고 이슈 생성/갱신(자가 복구까지 실패했을 때만)")
        self.assertIn("steps.alarm.outputs.escalate_reason", opened)
        self.assertNotIn("없음.`", opened)


if __name__ == "__main__":
    unittest.main()
