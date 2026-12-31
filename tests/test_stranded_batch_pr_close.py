"""방치 배치 PR 이슈가 풀리면 닫히고, 풀리지 않았으면 남는다 — 워크플로 안 스크립트를 node 로 그대로 돌린다."""
import json
import shutil
import subprocess
import textwrap
import unittest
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
  issues: { listForRepo: async () => ({ data: sc.issues }), listComments: async () => ({ data: [] }),
    createComment: rec("comment"), update: rec("update"), create: rec("create", { number: 9 }),
    getLabel: async () => ({}), createLabel: rec("label") },
};
const github = { rest, paginate: async (m, a) => m === "checks" ? sc.prs.find(p => p.head.sha === a.ref).checks : [] };
const context = { repo: { owner: "o", repo: "r" }, serverUrl: "https://x", runId: 1, eventName: sc.event,
  payload: { inputs: { dry_run: "true" } } };
const F = Object.getPrototypeOf(async function () {}).constructor;
new F("github", "context", "core", "console", "setTimeout", script)(github, context, {}, { log: m => log.push(m) }, f => f())
  .then(() => process.stdout.write(JSON.stringify({ calls, log })));
"""


def pr(number=1, conclusion="failure", status="completed", mergeable=True, draft=False):
    return {"number": number, "title": "quiz(weekly): 202653", "html_url": "u", "draft": draft, "mergeable": mergeable,
            "created_at": "2099-01-01T00:00:00Z", "head": {"sha": f"s{number}"},
            "checks": [{"name": "test", "conclusion": conclusion, "status": status}]}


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

    def _closed(self, prs, issues=None, event="schedule"):
        issues = [{"number": 7, "title": TITLE}] if issues is None else issues
        out = subprocess.run([NODE, "-e", HARNESS], capture_output=True, text=True, encoding="utf-8", timeout=60,
                             input=json.dumps({"script": self.script, "sc": {"prs": prs, "issues": issues, "event": event}}))
        self.assertEqual(out.returncode, 0, out.stderr[-800:])
        calls = json.loads(out.stdout)["calls"]
        return [a["issue_number"] for name, a in calls if name == "update" and a.get("state") == "closed"]

    def test_closes_when_no_batch_pr_is_left(self):
        self.assertEqual(self._closed([]), [7])

    def test_closes_when_remaining_batch_pr_is_green(self):
        self.assertEqual(self._closed([pr(conclusion="success")]), [7])

    def test_stays_open_while_a_batch_pr_is_failing_or_conflicting(self):
        self.assertEqual(self._closed([pr()]), [])
        self.assertEqual(self._closed([pr(conclusion="success", mergeable=False)]), [])

    def test_stays_open_while_a_batch_pr_is_undecided(self):
        self.assertEqual(self._closed([pr(conclusion=None, status="in_progress")]), [])
        self.assertEqual(self._closed([pr(conclusion="success", mergeable=None)]), [])
        self.assertEqual(self._closed([pr(draft=True)]), [])

    def test_other_issues_and_dry_run_are_left_alone(self):
        self.assertEqual(self._closed([], issues=[{"number": 8, "title": "다른 이슈"}]), [])
        self.assertEqual(self._closed([], event="workflow_dispatch"), [])


if __name__ == "__main__":
    unittest.main()
