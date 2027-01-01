"""방치 배치 PR 워치독 — 초록이면 머지하고, 막히면 까닭을 알리고, 풀리면 이슈를 닫는다. 워크플로 안 스크립트를 node 로 그대로 돌린다."""
import json
import shutil
import subprocess
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TITLE = "일일 번역 배치 PR 방치 — 검사 실패 또는 충돌"

HARNESS = r"""
const { script, sc } = JSON.parse(require("fs").readFileSync(0, "utf8"));
const calls = [], log = [];
const rec = (name, data = {}) => async (a) => { calls.push([name, a]); return { data }; };
const rest = {
  pulls: { list: async () => ({ data: sc.prs }),
    get: async ({ pull_number }) => ({ data: { mergeable: sc.prs.find(p => p.number === pull_number).mergeable } }),
    listFiles: "files", merge: rec("merge") },
  checks: { listForRef: "checks" },
  actions: { listWorkflowRunsForRepo: "runs" },
  issues: { listForRepo: async () => ({ data: sc.issues }), listComments: async () => ({ data: [] }),
    createComment: rec("comment"), update: rec("update"), create: rec("create", { number: 9 }),
    getLabel: async () => ({}), createLabel: rec("label") },
};
const github = { rest, paginate: async (m, a) => m === "runs" ? sc.workflows : m === "checks" ? sc.prs.find(p => p.head.sha === a.ref).checks : (sc.files || []).map(filename => ({ filename })) };
const context = { repo: { owner: "o", repo: "r" }, serverUrl: "https://x", runId: 1, eventName: sc.event,
  payload: { inputs: { dry_run: "true" } } };
const F = Object.getPrototypeOf(async function () {}).constructor;
new F("github", "context", "core", "console", "setTimeout", script)(github, context, {}, { log: m => log.push(m) }, f => f())
  .then(() => process.stdout.write(JSON.stringify({ calls, log })));
"""


def ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def checks(hours=1, **change):
    """PR 2946 의 실제 검사 목록(2026-12-30). change 로 한 검사의 결론을 바꾼다 — None 이면 진행 중, "없음" 이면 뺀다."""
    names = {"가벼운 검사": "success", "build-deploy": "success", "member-company-build": "skipped",
             "main 이어받기 판정": "skipped", **{f"unittest (shard {i})": "success" for i in range(6)},
             "test": "success", "automerge-kick": "success", **change}
    return [{"id": i, "name": n, "conclusion": c, "status": "completed" if c else "in_progress",
             "started_at": ago(hours), "completed_at": ago(hours) if c else None, "check_suite": {"id": 1}}
            for i, (n, c) in enumerate(names.items(), 1) if c != "없음"]


def pr(number=1, title="quiz(weekly): 202653", hours=5, runs=None, mergeable=True, draft=False):
    return {"number": number, "title": title, "html_url": "u", "draft": draft, "mergeable": mergeable,
            "created_at": ago(hours), "head": {"sha": f"s{number}"}, "checks": checks() if runs is None else runs}


@unittest.skipIf(NODE is None, "node 없음")
class StrandedIssueCloseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # CI 에는 PyYAML 이 없다 — `script: |` 블록을 들여쓰기로 잘라 낸다.
        lines = (ROOT / ".github/workflows/grm-stranded-batch-pr.yml").read_text(encoding="utf-8").splitlines()
        start = next(i for i, ln in enumerate(lines) if ln.strip() == "id: stranded_pr")
        start = next(i for i in range(start, len(lines)) if lines[i].strip() == "script: |") + 1
        end = next((i for i in range(start, len(lines)) if lines[i].strip() and not lines[i].startswith(" " * 12)), len(lines))
        cls.script = textwrap.dedent("\n".join(lines[start:end]))

    WORKFLOWS = [{"check_suite_id": 1, "path": "grm-ci.yml"}, {"check_suite_id": 2, "path": "a-sql-check.yml"},
                 {"check_suite_id": 3, "path": "b-sql-check.yml"}, {"check_suite_id": 4, "path": "a-sql-check.yml"}]

    def _run(self, prs, issues=(), event="schedule", files=()):
        out = subprocess.run([NODE, "-e", HARNESS], capture_output=True, text=True, encoding="utf-8", timeout=60,
                             input=json.dumps({"script": self.script, "sc": {"prs": prs, "issues": list(issues),
                                                                             "event": event, "files": list(files),
                                                                             "workflows": self.WORKFLOWS}}))
        self.assertEqual(out.returncode, 0, out.stderr[-800:])
        got = json.loads(out.stdout)
        got["merged"] = [a["pull_number"] for name, a in got["calls"] if name == "merge"]
        got["opened"] = [a["body"] for name, a in got["calls"] if name == "create"]
        got["closed"] = [a["issue_number"] for name, a in got["calls"] if name == "update" and a.get("state") == "closed"]
        got["log"] = "\n".join(got["log"])
        return got

    # ── 머지 판정 ────────────────────────────────────────────────────────────
    def test_merges_green_pr_whose_list_has_skipped_checks(self):
        got = self._run([pr()])
        self.assertEqual((got["merged"], got["opened"]), ([1], []))

    def test_waits_for_the_grace_period(self):
        self.assertEqual(self._run([pr(hours=2)])["merged"], [])

    def test_full_test_must_exist_and_succeed(self):
        for runs, why in ((checks(test="없음"), "필수 검사 'test' 가 없음"), (checks(test="skipped"), "필수 검사 'test' 가 skipped"),
                          ([], "필수 검사 'test' 가 없음"), (checks(test=None), "검사 진행 중: test"),
                          (checks(test="neutral"), "결론이 success 아님: test=neutral"),
                          (checks(**{"build-deploy": "neutral"}), "결론이 success 아님: build-deploy=neutral"),
                          (checks(**{"build-deploy": "action_required"}), "결론이 success 아님: build-deploy=action_required")):
            got = self._run([pr(runs=runs)])
            self.assertEqual((got["merged"], got["opened"]), ([], []), why)
            self.assertIn(f"#1 넘김 — {why}", got["log"])

    def test_unknown_mergeable_is_named_separately(self):
        got = self._run([pr(mergeable=None)])
        self.assertEqual(got["merged"], [])
        self.assertIn("#1 넘김 — mergeable 미확정.", got["log"])

    def test_only_the_latest_run_of_the_same_name_counts(self):
        old = {"id": 0, "name": "test", "status": "completed", "check_suite": {"id": 1}, "started_at": ago(2), "completed_at": ago(2)}
        self.assertEqual(self._run([pr(runs=[*checks(), {**old, "conclusion": "failure"}])])["merged"], [1])
        got = self._run([pr(runs=[*checks(test="failure"), {**old, "conclusion": "success"}])])
        self.assertEqual((got["merged"], len(got["opened"])), ([], 1))

    def test_failure_is_not_hidden_by_same_name_in_another_workflow(self):
        def sql(suite, conclusion):
            return {"id": 100 + suite, "name": "sql", "status": "completed", "conclusion": conclusion,
                    "started_at": ago(1), "completed_at": ago(1), "check_suite": {"id": suite}}
        for runs, merged in (([sql(2, "failure"), sql(3, "success")], []),                        # 다른 워크플로
                             ([sql(2, "failure"), sql(3, "success"), sql(4, "success")], [1]),    # 같은 워크플로가 새로 돎
                             ([sql(8, "failure"), sql(9, "success")], [])):                       # 워크플로를 모름
            got = self._run([pr(runs=[*checks(), *runs])])
            self.assertEqual((got["merged"], len(got["opened"])), (merged, 0 if merged else 1))

    # ── 오래 막히면 알린다 ───────────────────────────────────────────────────
    def test_reports_a_pr_that_stays_unmerged_past_twice_the_grace(self):
        for change in ({"mergeable": None}, {"runs": checks(7, test="없음")}, {"runs": checks(7, **{"build-deploy": "neutral"})},
                       {"runs": checks(7, **{"build-deploy": None})}):
            got = self._run([pr(hours=8, **{"runs": checks(7), **change})])
            self.assertEqual((got["merged"], len(got["opened"])), ([], 1), change)
            self.assertIn("머지하지 못한 까닭: ", got["opened"][0])
        # 방금 다시 돈 검사가 있으면 아직 기다린다.
        self.assertEqual(self._run([pr(hours=30, runs=checks(1), mergeable=None)])["opened"], [])

    def test_slot_pr_with_files_outside_its_folder_is_reported_not_merged(self):
        slot = pr(title="naver-blog(why): 2026-12-28", hours=3, runs=checks(2))
        self.assertEqual(self._run([slot], files=["web/data/naver_blog/a.json"])["merged"], [1])
        got = self._run([slot], files=["web/data/naver_blog/a.json", "x.py"])
        self.assertEqual(got["merged"], [])
        self.assertIn("밖 파일이 있다(x.py)", got["opened"][0])

    # ── 이슈 닫기 ────────────────────────────────────────────────────────────
    ISSUE = {"number": 7, "title": TITLE}

    def _closed(self, prs, issues=(ISSUE,), **kw):
        return self._run(prs, issues, **kw)["closed"]

    def test_closes_when_nothing_is_stranded(self):
        self.assertEqual(self._closed([]), [7])
        self.assertEqual(self._closed([pr()]), [7])
        self.assertEqual(self._closed([pr(draft=True)]), [7])           # 초안은 사람이 세워 둔 것

    def test_stays_open_while_a_batch_pr_is_failing_or_conflicting(self):
        self.assertEqual(self._closed([pr(runs=checks(test="failure"))]), [])
        self.assertEqual(self._closed([pr(mergeable=False)]), [])

    def test_stays_open_while_a_batch_pr_is_undecided(self):
        self.assertEqual(self._closed([pr(runs=checks(test=None))]), [])
        self.assertEqual(self._closed([pr(mergeable=None)]), [])

    def test_other_issues_and_dry_run_are_left_alone(self):
        self.assertEqual(self._closed([], issues=({"number": 8, "title": "다른 이슈"},)), [])
        got = self._run([pr(), pr(2, runs=checks(test="failure"))], (self.ISSUE,), event="workflow_dispatch")
        self.assertEqual(got["calls"], [])


if __name__ == "__main__":
    unittest.main()
