"""ci_gate — 자동 PR 의 CI 는 한 커밋에 한 번만 돈다. Web Deploy 도 같은 커밋을 한 번만 빌드한다."""
import json
import re
import subprocess
import unittest
from pathlib import Path

import ci_gate

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows"


class FakeGh:
    """event 별 실행 목록을 돌려주고 dispatch 를 기록한다."""

    def __init__(self, pr_runs=(), dispatch_runs=(), appear_after=0, fail_lists=0):
        self.pr_runs, self.dispatch_runs = list(pr_runs), list(dispatch_runs)
        self.appear_after, self.fail_lists = appear_after, fail_lists
        self.dispatched, self.lists = 0, 0

    def __call__(self, args):
        if args[:2] == ["workflow", "run"]:
            self.dispatched += 1
            self.dispatch_runs.append(_run(900, conclusion=""))
            return ""
        self.lists += 1
        if self.lists <= self.fail_lists:
            raise subprocess.CalledProcessError(1, "gh")
        event = args[args.index("--event") + 1]
        if event == "workflow_dispatch":
            return json.dumps(self.dispatch_runs)
        return json.dumps(self.pr_runs if self.lists > self.appear_after else [])


def _run(i, sha="S", conclusion=""):
    return {"databaseId": i, "headSha": sha, "conclusion": conclusion}


def _ensure(gh):
    return ci_gate.ensure_run("b", "S", gh=gh, sleep=lambda s: None)


class EnsureRunTest(unittest.TestCase):
    def test_pull_request_run_is_reused_without_dispatch(self):
        gh = FakeGh(pr_runs=[_run(5)], appear_after=3)
        self.assertEqual(_ensure(gh), (5, "pull_request"))
        self.assertEqual(gh.dispatched, 0)

    def test_dispatches_once_when_no_pull_request_run(self):
        gh = FakeGh()
        self.assertEqual(_ensure(gh), (900, "workflow_dispatch"))
        self.assertEqual(gh.dispatched, 1)

    def test_other_commit_is_not_reused(self):
        gh = FakeGh(pr_runs=[_run(5, sha="OLD")])
        self.assertEqual(_ensure(gh), (900, "workflow_dispatch"))

    def test_run_that_never_tested_is_not_reused(self):
        for c in sorted(ci_gate.UNUSABLE):
            with self.subTest(c):
                self.assertEqual(_ensure(FakeGh(pr_runs=[_run(5, conclusion=c)])),
                                 (900, "workflow_dispatch"))

    def test_failed_run_is_kept_so_the_gate_stays_red(self):
        self.assertEqual(_ensure(FakeGh(pr_runs=[_run(5, conclusion="failure")])), (5, "pull_request"))

    def test_old_dispatch_run_is_not_mistaken_for_the_new_one(self):
        gh = FakeGh(dispatch_runs=[_run(100, conclusion="success")])
        self.assertEqual(_ensure(gh), (900, "workflow_dispatch"))

    def test_list_error_is_retried(self):
        self.assertEqual(_ensure(FakeGh(pr_runs=[_run(5)], fail_lists=2)), (5, "pull_request"))


class WorkflowWiringTest(unittest.TestCase):
    def test_no_workflow_dispatches_ci_directly(self):
        """직접 dispatch 하면 PAT 가 연 PR 의 CI 가 두 번 돈다 — ci_gate.py 를 거친다."""
        users = 0
        for p in sorted(WF.glob("*.yml")):
            src = p.read_text(encoding="utf-8")
            with self.subTest(p.name):
                self.assertNotIn("gh workflow run grm-ci.yml", src)
                merges = "Merge only after green CI" in src
                calls = re.findall(r"python3 ci_gate\.py .*", src)
                users += bool(calls)
                if merges:
                    # 머지하는 워크플로는 CI 가 끝날 때까지 기다려야 한다.
                    self.assertTrue(calls)
                    self.assertTrue(all("--watch" in c for c in calls), calls)
                    self.assertLess(src.index("python3 ci_gate.py"), src.index("Merge only after green CI"))
        self.assertGreaterEqual(users, 13)

    def test_web_deploy_builds_a_commit_once(self):
        src = (WF / "grm-web-deploy.yml").read_text(encoding="utf-8")
        push = re.search(r"\n  push:\n((?:    .*\n)+)", src).group(1)
        self.assertIn("branches: [main]", push)
        self.assertIn("'web/**'", push)
        pr = re.search(r"\n  pull_request:\n((?:    .*\n)+)", src).group(1)
        self.assertNotIn("branches", pr)
        self.assertIn("'web/**'", pr)

    def test_link_check_runs_on_main_and_publish_prs(self):
        src = (WF / "grm-web-deploy.yml").read_text(encoding="utf-8")
        step = src.split("- name: Link check (non-blocking enrich)")[1].split("- name:")[0]
        self.assertIn("if: github.event_name != 'pull_request' || startsWith(github.head_ref, 'publish/')", step)


if __name__ == "__main__":
    unittest.main()
