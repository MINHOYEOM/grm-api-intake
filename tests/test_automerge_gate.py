"""automerge 판정(automerge_gate.py) + 워크플로 배선 시험.

라벨 PR 을 "모든 검사 초록 + 머지 가능"일 때만 head 커밋을 고정해 머지하는지, 발행 PR·포크·
do-not-merge 는 라벨이 있어도 거부하는지 고정한다.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import automerge_gate as g  # noqa: E402

SHA = "a" * 40
OTHER_SHA = "b" * 40


def pr(**kw):
    base = {
        "number": 100, "state": "OPEN", "isDraft": False,
        "labels": [{"name": "automerge"}], "baseRefName": "main",
        "headRefName": "fix/something-1216", "headRefOid": SHA,
        "isCrossRepository": False, "title": "fix: 무언가 고침",
        "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
    }
    base.update(kw)
    return base


def run(name, status="completed", conclusion="success", id_=1):
    return {"id": id_, "name": name, "status": status, "conclusion": conclusion}


GREEN_CI = [run("unittest (shard 0)", id_=1), run("test", id_=2)]
GREEN_WEB = GREEN_CI + [run("build-deploy", id_=3)]
CODE_FILES = ["automerge_gate.py"]
WEB_FILES = ["web/render.py"]


class GateTest(unittest.TestCase):
    def test_normal_merges(self):
        d = g.evaluate(pr(), CODE_FILES, GREEN_CI, [], expected_sha=SHA)
        self.assertEqual((d.action, d.code), ("merge", "ok"))
        d = g.evaluate(pr(), WEB_FILES, GREEN_WEB, [], expected_sha=SHA)
        self.assertEqual(d.action, "merge")

    def test_no_label_skips(self):
        d = g.evaluate(pr(labels=[{"name": "bug"}]), CODE_FILES, GREEN_CI, [])
        self.assertEqual((d.action, d.code), ("skip", "no_label"))
        self.assertFalse(d.comment)

    def test_checks_in_progress_waits(self):
        runs = [run("unittest (shard 0)", status="in_progress", conclusion=None), run("test", id_=2)]
        d = g.evaluate(pr(), CODE_FILES, runs, [], expected_sha=SHA)
        self.assertEqual((d.action, d.code), ("wait", "checks_pending"))
        # 필수 검사가 아직 안 붙은 경우도 기다린다.
        d = g.evaluate(pr(), CODE_FILES, [run("unittest (shard 0)")], [])
        self.assertEqual((d.action, d.code), ("wait", "checks_pending"))
        # web/ 를 바꾼 PR 은 build-deploy 가 와야 한다.
        d = g.evaluate(pr(), WEB_FILES, GREEN_CI, [])
        self.assertEqual((d.action, d.code), ("wait", "checks_pending"))
        # 커밋 상태(status API)가 pending 이어도 기다린다.
        d = g.evaluate(pr(), CODE_FILES, GREEN_CI, [{"context": "ext", "state": "pending"}])
        self.assertEqual(d.action, "wait")

    def test_checks_failed_rejects_with_comment(self):
        runs = [run("unittest (shard 3)", conclusion="failure", id_=1), run("test", conclusion="failure", id_=2)]
        d = g.evaluate(pr(), CODE_FILES, runs, [], expected_sha=SHA)
        self.assertEqual((d.action, d.code), ("reject", "checks_failed"))
        self.assertTrue(d.comment)
        # 필수 검사 밖의 다른 검사 실패도 막는다.
        d = g.evaluate(pr(), CODE_FILES, GREEN_CI + [run("other gate", conclusion="cancelled", id_=9)], [])
        self.assertEqual(d.code, "checks_failed")
        d = g.evaluate(pr(), CODE_FILES, GREEN_CI, [{"context": "ext", "state": "failure"}])
        self.assertEqual(d.code, "checks_failed")
        # 같은 이름이 다시 돌아 초록이면 최신 것만 본다.
        d = g.evaluate(pr(), CODE_FILES, [run("test", conclusion="failure", id_=1), run("test", id_=5)], [])
        self.assertEqual(d.action, "merge")

    def test_publish_pr_rejected_even_with_label(self):
        cases = [
            (pr(headRefName="publish/brief-2026-12-21"), CODE_FILES),
            (pr(headRefName="publish/manual-fix"), CODE_FILES),
            (pr(title="publish(web): 2026-12-21 주간 브리프"), CODE_FILES),
            (pr(), ["web/data/briefs/brief_web_2026_12_21.json"]),
        ]
        for p, files in cases:
            with self.subTest(p=p["headRefName"], t=p["title"], f=files):
                d = g.evaluate(p, files, GREEN_WEB, [], expected_sha=SHA)
                self.assertEqual((d.action, d.code), ("reject", "publish_pr"))
                self.assertTrue(d.comment)

    def test_do_not_merge_label_rejected(self):
        d = g.evaluate(pr(labels=[{"name": "automerge"}, {"name": "do-not-merge"}]), CODE_FILES, GREEN_CI, [])
        self.assertEqual((d.action, d.code), ("reject", "do_not_merge"))

    def test_fork_rejected(self):
        d = g.evaluate(pr(isCrossRepository=True), CODE_FILES, GREEN_CI, [], expected_sha=SHA)
        self.assertEqual((d.action, d.code), ("reject", "fork"))

    def test_head_moved_waits(self):
        d = g.evaluate(pr(headRefOid=OTHER_SHA), CODE_FILES, GREEN_CI, [], expected_sha=SHA)
        self.assertEqual((d.action, d.code), ("wait", "head_moved"))
        self.assertFalse(d.comment)

    def test_conflict_rejected(self):
        d = g.evaluate(pr(mergeable="CONFLICTING", mergeStateStatus="DIRTY"), CODE_FILES, GREEN_CI, [])
        self.assertEqual((d.action, d.code), ("reject", "conflict"))
        d = g.evaluate(pr(mergeable="UNKNOWN", mergeStateStatus="UNKNOWN"), CODE_FILES, GREEN_CI, [])
        self.assertEqual((d.action, d.code), ("wait", "mergeable_unknown"))

    def test_draft_and_base_and_closed(self):
        self.assertEqual(g.evaluate(pr(isDraft=True), CODE_FILES, GREEN_CI, []).code, "draft")
        self.assertEqual(g.evaluate(pr(baseRefName="dev"), CODE_FILES, GREEN_CI, []).code, "base_not_main")
        self.assertEqual(g.evaluate(pr(state="MERGED"), CODE_FILES, GREEN_CI, []).code, "not_open")

    # ── 이름이 같은 검사(2026-12-31) — SQL 시험 워크플로 15개 안팎이 잡 이름 `sql` 을 함께 쓴다.
    # PR 2852 의 실제 모양: 한 커밋에 `sql` 세 개가 서로 다른 워크플로에서 돌았다.
    def _sql(self, **by_suite):
        paths = {1: "grm-member-alert-sql-check.yml", 2: "grm-ops-center-sql-check.yml", 3: "grm-member-alert-sql-check.yml"}
        rows = [{**run("sql", conclusion=c, id_=10 + int(s[1:])), "suite": int(s[1:])} for s, c in by_suite.items()]
        return g.evaluate(pr(), CODE_FILES, GREEN_CI + g.attach_workflow(rows, paths), [], expected_sha=SHA)

    def test_failure_is_not_hidden_by_same_name_in_another_workflow(self):
        d = self._sql(s1="failure", s2="success")
        self.assertEqual((d.action, d.code), ("reject", "checks_failed"))
        self.assertIn("sql(grm-member-alert-sql-check.yml)=failure", d.message)
        self.assertEqual(self._sql(s1="success", s2="failure").code, "checks_failed")
        self.assertEqual(self._sql(s1="success", s2="success").action, "merge")

    def test_new_run_of_the_same_workflow_replaces_the_old_result(self):
        self.assertEqual(self._sql(s1="failure", s2="success", s3="success").action, "merge")
        self.assertEqual(self._sql(s1="success", s2="success", s3="failure").code, "checks_failed")

    def test_unknown_workflow_is_split_by_suite(self):
        self.assertEqual(self._sql(s8="failure", s9="success").code, "checks_failed")

    def test_every_check_with_a_required_name_must_succeed(self):
        other = g.attach_workflow([{**run("test", conclusion="skipped", id_=9), "suite": 1}], {1: "other.yml"})
        self.assertEqual(g.evaluate(pr(), CODE_FILES, GREEN_CI + other, []).code, "required_not_success")

    def test_own_job_not_counted(self):
        d = g.evaluate(pr(), CODE_FILES, GREEN_CI + [run("automerge (100)", status="in_progress",
                                                         conclusion=None, id_=9)], [])
        self.assertEqual(d.action, "merge")


class RunWiringTest(unittest.TestCase):
    """run() 이 판정대로 gh 를 부르는지 — 머지는 head 고정, 코멘트는 한 번만."""

    def _run(self, p, runs, comments="", workflows=()):
        calls = []

        def fake_gh(args):
            calls.append(args)
            if args[:2] == ["pr", "view"]:
                import json
                return json.dumps(p)
            if args[0] == "api" and args[1].endswith("/files"):
                return '{"filename": "automerge_gate.py"}\n'
            if args[0] == "api" and "/check-runs" in args[1]:
                import json
                return "\n".join(json.dumps(r) for r in runs)
            if args[0] == "api" and "/actions/runs?" in args[1]:
                if workflows is None:
                    raise g.subprocess.CalledProcessError(1, args, stderr="HTTP 403")
                import json
                return "\n".join(json.dumps(w) for w in workflows)
            if args[0] == "api" and args[1].endswith("/status"):
                return ""
            if args[0] == "api" and "/comments" in args[1]:
                return comments
            return ""

        with mock.patch.object(g, "_gh", side_effect=fake_gh), mock.patch("builtins.print"):
            d = g.run("o/r", 100, SHA, dry_run=False, unknown_retries=0)
        return d, calls

    def test_merge_pins_head_commit(self):
        d, calls = self._run(pr(), GREEN_CI)
        self.assertEqual(d.action, "merge")
        merge = [c for c in calls if c[:2] == ["pr", "merge"]]
        self.assertEqual(len(merge), 1)
        self.assertIn("--squash", merge[0])
        self.assertEqual(merge[0][merge[0].index("--match-head-commit") + 1], SHA)

    def test_same_name_failure_from_another_workflow_blocks_the_merge(self):
        runs = [*GREEN_CI, {**run("sql", conclusion="failure", id_=5), "suite": 1}, {**run("sql", id_=6), "suite": 2}]
        for workflows in ([{"suite": 1, "path": "a.yml"}, {"suite": 2, "path": "b.yml"}], None):   # None = 목록 조회 403
            d, calls = self._run(pr(), runs, workflows=workflows)
            self.assertEqual(d.code, "checks_failed")
            self.assertFalse(any(c[:2] == ["pr", "merge"] for c in calls))

    def test_reject_comments_once(self):
        d, calls = self._run(pr(title="publish(web): 2026-12-21 주간 브리프"), GREEN_CI)
        self.assertEqual([c[:2] for c in calls if c[:2] == ["pr", "comment"]], [["pr", "comment"]])
        self.assertFalse(any(c[:2] == ["pr", "merge"] for c in calls))
        marker = g.COMMENT_MARKER.format(code="publish_pr", sha=SHA)
        _, calls = self._run(pr(title="publish(web): 2026-12-21 주간 브리프"), GREEN_CI, comments=marker)
        self.assertFalse(any(c[:2] == ["pr", "comment"] for c in calls))

    def test_wait_does_nothing(self):
        _, calls = self._run(pr(headRefOid=OTHER_SHA), GREEN_CI)
        self.assertFalse(any(c[0] == "pr" and c[1] in ("merge", "comment") for c in calls))


class WorkflowWiringTest(unittest.TestCase):
    WF = (ROOT / ".github" / "workflows" / "grm-automerge.yml").read_text(encoding="utf-8")

    def test_triggers_and_token(self):
        self.assertIn("GRM CI (compile + tests)", self.WF)
        self.assertIn("GRM Web Deploy", self.WF)
        self.assertIn("workflow_dispatch", self.WF)
        self.assertRegex(self.WF, r"schedule:\s*\n\s*-\s*cron:")
        # 공개 저장소에서 pull_request_target 은 기본 정책상 startup_failure — 쓰지 않는다.
        self.assertNotRegex(self.WF, r"(?m)^\s*pull_request_target:")
        # GITHUB_TOKEN 만으로 머지하면 main push 배포가 발화하지 않는다 — PAT 폴백 체인이 먼저.
        self.assertIn("secrets.GRM_PUBLISH_TOKEN || secrets.ADMIN_GITHUB_ACTIONS_TOKEN || github.token", self.WF)

    def test_per_pr_concurrency_and_gate_call(self):
        self.assertRegex(self.WF, r"group:\s*grm-automerge-pr-\$\{\{\s*matrix\.pr\s*\}\}")
        self.assertIn("python automerge_gate.py", self.WF)
        # 이 워크플로의 잡 이름이 자기 검사로 세어지지 않게 automerge 로 시작해야 한다.
        for name in re.findall(r"^\s{4}name:\s*(.+)$", self.WF, flags=re.M):
            self.assertTrue(name.strip().strip("'\"").startswith(g.SELF_CHECK_PREFIX), name)
        # PR 코드를 체크아웃하지 않는다(main 의 판정만 실행).
        self.assertNotIn("head.sha", self.WF.split("actions/checkout")[1][:300])


class CiKickWiringTest(unittest.TestCase):
    """CI 완료는 workflow_run 으로 게이트에 닿지 않는다(실측) — CI 끝 잡이 dispatch 로 부른다."""
    CI = (ROOT / ".github" / "workflows" / "grm-ci.yml").read_text(encoding="utf-8")

    def test_ci_dispatches_gate_on_main_after_green_test(self):
        job = self.CI.split("  automerge-kick:", 1)[1]
        self.assertIn("name: automerge-kick", job)  # 게이트가 자기 검사로 세지 않는 접두사
        self.assertIn("needs: test", job)
        self.assertIn("needs.test.result == 'success'", job)
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", job)
        self.assertIn("gh workflow run grm-automerge.yml", job)
        self.assertIn("--ref main", job)  # 판정은 항상 main 정의로
        self.assertIn("actions: write", job)
        self.assertNotIn("automerge_gate.py", job)  # PR 코드 쪽에서 판정하지 않는다


if __name__ == "__main__":
    unittest.main()
