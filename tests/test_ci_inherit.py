"""ci_inherit — 조건을 하나라도 깨면 main CI 는 전부 돈다."""
import datetime as dt
import re
import shutil
import subprocess
import unittest.mock
import tempfile
import unittest
from pathlib import Path

import ci_inherit as ci

ROOT = Path(__file__).resolve().parent.parent
WF = (ROOT / ci.WORKFLOW_PATH).read_text(encoding="utf-8")
SHARDS = ci.shard_numbers(WF)
REPO, SHA, HEAD, MERGE, FULL = "o/r", "a" * 40, "b" * 40, "c" * 40, "d" * 40
NOW = dt.datetime(2026, 12, 23, 12, 0, tzinfo=dt.timezone.utc)
SELF, PR_RUN, FULL_RUN = 900, 500, 400


def ago(hours):
    return (NOW - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(i, **over):
    return {"id": i, "event": "pull_request", "status": "completed", "conclusion": "success", "run_attempt": 1,
            "head_sha": HEAD, "path": ci.WORKFLOW_PATH, "created_at": ago(2), "repository": {"full_name": REPO},
            "head_repository": {"full_name": REPO}, **over}


def jobs(base):
    out = [{"id": base * 10 + n, "name": f"unittest (shard {n})", "conclusion": "success", "runner_name": "R",
            "steps": [{"name": f"unittest (shard {n}/{len(SHARDS)})", "conclusion": "success"}]} for n in SHARDS]
    return out + [{"id": base * 10 + 9, "name": "test", "conclusion": "success", "runner_name": "R", "steps": []}]


def fetch_line(sha=MERGE, pr=7):
    return (f"2026-12-23T00:00:00.0Z [command]/usr/bin/git -c protocol.version=2 fetch --no-tags --depth=1 "
            f"origin +{sha}:refs/remotes/pull/{pr}/merge\n")


class World:
    """GitHub 기록 흉내. 기본값은 모든 조건을 만족한다."""

    def __init__(self):
        self.commit = {"sha": SHA, "tree": {"sha": "T"}, "parents": [{"sha": "p" * 40}]}
        self.merge = {"sha": MERGE, "tree": {"sha": "T"}, "parents": [{"sha": "p" * 40}, {"sha": HEAD}],
                      "committer": {"name": "GitHub"}, "verification": {"verified": True}}
        self.pulls = [{"number": 7, "merge_commit_sha": SHA, "merged_at": ago(0), "base": {"ref": "main"},
                       "head": {"sha": HEAD, "repo": {"full_name": REPO}}}]
        self.pr_runs = [run(PR_RUN)]
        self.main_runs = [run(SELF, event="push", head_sha=SHA, status="in_progress", conclusion=None),
                          run(FULL_RUN, event="push", head_sha=FULL, created_at=ago(5))]
        self.jobs = {PR_RUN: jobs(PR_RUN), FULL_RUN: jobs(FULL_RUN)}
        self.logs = {j["id"]: fetch_line() + "시험 출력\n" for j in self.jobs[PR_RUN]}
        self.blobs = {}
        self.fail = None      # 이 문자열이 든 경로는 API 오류
        self.calls = []
        self.env = dict(sha=SHA, run_id=SELF, attempt=1, event="push", ref="refs/heads/main")

    def __call__(self, path, raw=False):
        self.calls.append(path)
        if self.fail and self.fail in path:
            raise subprocess.CalledProcessError(1, "gh")
        p = path.removeprefix(f"repos/{REPO}/")
        if m := re.fullmatch(r"actions/jobs/(\d+)/logs", p):
            return self.logs[int(m[1])]
        if m := re.match(r"actions/runs/(\d+)/jobs", p):
            js = self.jobs.get(int(m[1]), [])
            return {"total_count": len(js), "jobs": js}
        if m := re.match(r"contents/([^?]+)\?ref=(\w+)", p):
            return {"type": "file", "path": m[1], "sha": self.blobs.get((m[1], m[2]), "same")}
        if p.startswith("actions/workflows/grm-ci.yml/runs"):
            return {"workflow_runs": self.main_runs if "branch=main" in p else self.pr_runs}
        return {f"git/commits/{SHA}": self.commit, f"git/commits/{MERGE}": self.merge,
                f"commits/{SHA}/pulls": self.pulls}[p]

    def decide(self):
        return ci.decide(self, repo=REPO, workflow_text=WF, now=NOW, **self.env)


def shard0(w, i=PR_RUN):
    return w.jobs[i][0]


# (이름, 깨는 법, 까닭에 있어야 할 말)
BREAKS = [
    # 1. main push 의 첫 시도, 저장소 안의 PR
    ("PR 이벤트", lambda w: w.env.update(event="pull_request"), "main push"),
    ("수동 실행", lambda w: w.env.update(event="workflow_dispatch"), "main push"),
    ("다른 브랜치", lambda w: w.env.update(ref="refs/heads/x"), "main push"),
    ("사람이 다시 돌림", lambda w: w.env.update(attempt=2), "다시 돌린"),
    ("머지 커밋(부모 둘)", lambda w: w.commit["parents"].append({"sha": "q"}), "squash"),
    ("PR 없이 직접 push", lambda w: w.pulls.clear(), "PR 을 하나로"),
    ("커밋을 언급만 한 PR", lambda w: w.pulls[0].update(merge_commit_sha="z"), "PR 을 하나로"),
    ("머지되지 않은 PR", lambda w: w.pulls[0].update(merged_at=None), "PR 을 하나로"),
    ("base 가 main 아님", lambda w: w.pulls[0]["base"].update(ref="dev"), "PR 을 하나로"),
    ("포크 PR", lambda w: w.pulls[0]["head"].update(repo={"full_name": "x/r"}), "포크"),
    ("지워진 포크", lambda w: w.pulls[0]["head"].update(repo=None), "포크"),
    # 2. 가장 최근 pull_request 실행
    ("PR 실행 없음", lambda w: w.pr_runs.clear(), "실행이 없다"),
    ("수동 실행만 있음", lambda w: w.pr_runs[0].update(event="workflow_dispatch"), "실행이 없다"),
    ("옛 커밋의 실행", lambda w: w.pr_runs[0].update(head_sha="e" * 40), "실행이 없다"),
    ("다른 워크플로", lambda w: w.pr_runs[0].update(path=".github/workflows/x.yml"), "다른 워크플로"),
    ("포크 실행", lambda w: w.pr_runs[0].update(head_repository={"full_name": "x/r"}), "포크"),
    ("24시간 넘은 초록", lambda w: w.pr_runs[0].update(created_at=ago(24.01)), "24시간"),
    ("미래 시각", lambda w: w.pr_runs[0].update(created_at=ago(-1)), "24시간"),
    ("PR 실행 실패", lambda w: w.pr_runs[0].update(conclusion="failure"), "success 가 아니다"),
    ("PR 실행 취소", lambda w: w.pr_runs[0].update(conclusion="cancelled"), "success 가 아니다"),
    ("PR 실행 진행 중", lambda w: w.pr_runs[0].update(status="in_progress", conclusion=None), "success 가 아니다"),
    ("일부 재실행으로 초록", lambda w: w.pr_runs[0].update(run_attempt=2), "2번째"),
    ("더 최근 실행이 실패", lambda w: w.pr_runs.append(run(PR_RUN + 1, conclusion="failure")), "success 가 아니다"),
    # 3. 모든 샤드와 집계
    ("샤드 실패", lambda w: shard0(w).update(conclusion="failure"), "shard 0"),
    ("샤드 건너뜀", lambda w: shard0(w).update(conclusion="skipped"), "shard 0"),
    ("샤드 취소", lambda w: shard0(w).update(conclusion="cancelled"), "shard 0"),
    ("샤드 하나 없음", lambda w: w.jobs[PR_RUN].pop(0), "샤드 구성"),
    ("모르는 샤드 더 있음", lambda w: w.jobs[PR_RUN].append({**shard0(w), "name": "unittest (shard 99)"}), "샤드 구성"),
    ("같은 샤드 둘", lambda w: w.jobs[PR_RUN].append(dict(shard0(w))), "shard 0"),
    ("시험 스텝 건너뜀", lambda w: shard0(w)["steps"][0].update(conclusion="skipped"), "시험 스텝"),
    ("시험 스텝 없음", lambda w: shard0(w)["steps"].clear(), "시험 스텝"),
    ("test 집계 실패", lambda w: w.jobs[PR_RUN][-1].update(conclusion="failure"), "test"),
    ("test 집계 없음", lambda w: w.jobs[PR_RUN].pop(), "test"),
    # 4. 실제로 체크아웃한 내용
    ("tree 다름", lambda w: w.merge["tree"].update(sha="U"), "tree"),
    ("로그에 fetch 없음", lambda w: w.logs.update({shard0(w)["id"]: "아무 말\n"}), "로그에서"),
    ("샤드 하나만 다른 커밋", lambda w: w.logs.update({shard0(w)["id"]: fetch_line("f" * 40)}), "샤드마다"),
    ("다른 PR 의 merge", lambda w: w.logs.update({k: fetch_line(pr=8) for k in w.logs}), "다른 PR"),
    ("서명 없는 커밋", lambda w: w.merge["verification"].update(verified=False), "GitHub 이 만든"),
    ("GitHub 이 만들지 않은 커밋", lambda w: w.merge["committer"].update(name="someone"), "GitHub 이 만든"),
    ("merge 의 PR 쪽 부모 다름", lambda w: w.merge["parents"][1].update(sha="e" * 40), "부모"),
    # 5. main 의 마지막 전체 실행
    ("전체 실행 24시간 넘음", lambda w: w.main_runs[1].update(created_at=ago(24.01)), "마지막 전체 실행"),
    ("전체 실행 실패", lambda w: w.main_runs[1].update(conclusion="failure"), "초록이 아니다"),
    ("전체 실행 샤드 실패", lambda w: shard0(w, FULL_RUN).update(conclusion="failure"), "초록이 아니다"),
    ("전체 실행 없음", lambda w: w.main_runs.pop(), "전체 실행이 없다"),
    # 6. CI 파일
    *[(f"{p} 바뀜", lambda w, p=p: w.blobs.update({(p, SHA): "new"}), p) for p in ci.GUARDED],
]


class DecideTest(unittest.TestCase):
    def test_everything_matches_inherits(self):
        self.assertEqual(World().decide(), {"run_id": PR_RUN, "pr": 7, "tree": "T", "merge": MERGE, "full_run_id": FULL_RUN})

    def test_breaking_any_one_condition_runs_everything(self):
        for name, broken, why in BREAKS:
            with self.subTest(name):
                w = World()
                broken(w)
                with self.assertRaises(ci.RunAll) as cm:
                    w.decide()
                self.assertIn(why, str(cm.exception))

    def test_any_api_error_runs_everything(self):
        """성공할 때 부르는 API 를 하나씩 실패시켜도 모두 '전부 돌림'이다."""
        w = World()
        w.decide()
        paths = list(dict.fromkeys(w.calls))
        self.assertGreater(len(paths), 15)
        for path in paths:
            with self.subTest(path):
                w = World()
                w.fail = path
                self.assertEqual(self.outputs(w)["inherit"], "false")

    def test_truncated_job_list_runs_everything(self):
        w = World()
        with self.assertRaises(ci.RunAll):
            ci.jobs_of(lambda p: {"total_count": 101, "jobs": []}, REPO, 1)
        self.assertTrue(w.decide())

    def test_unreadable_workflow_or_file_is_a_reason_to_run_everything(self):
        for text in ("", "  shard: [0]\n  shard: [0, 1]\n"):
            with self.assertRaises(ci.RunAll):
                ci.shard_numbers(text)
        for d in ({"type": "dir", "path": "x", "sha": "s"}, {"type": "file", "path": "y", "sha": "s"}):
            with self.assertRaises(ci.RunAll):
                ci.blob(lambda path: d, REPO, "x", SHA)

    def test_text_printed_by_the_pr_is_not_evidence(self):
        """PR 코드가 나중에 그럴듯한 줄을 찍어도 체크아웃 스텝의 첫 줄만 본다."""
        w = World()
        w.logs = {k: fetch_line("f" * 40) + fetch_line(MERGE) for k in w.logs}
        with self.assertRaises(Exception):
            w.decide()
        self.assertIn(f"repos/{REPO}/git/commits/{'f' * 40}", w.calls)

    def test_runs_that_tested_nothing_are_passed_over_not_counted(self):
        """이어받은 실행·대기 중 밀려난 실행은 '마지막 전체 실행'이 아니다 — 24시간을 늘려 주지 않는다."""
        for old, ok in ((5, True), (25, False)):
            w = World()
            w.main_runs[1]["created_at"] = ago(old)
            w.main_runs += [run(450, event="push", created_at=ago(1)),
                            run(451, event="push", created_at=ago(1), conclusion="cancelled")]
            w.jobs[450] = [{"id": 1, "name": "unittest (shard ${{ matrix.shard }})", "conclusion": "skipped", "steps": []},
                           {"id": 2, "name": "test", "conclusion": "success", "runner_name": "R", "steps": []}]
            with self.subTest(old):
                if ok:
                    self.assertEqual(w.decide()["full_run_id"], FULL_RUN)
                else:
                    self.assertRaises(ci.RunAll, w.decide)

    def test_newer_unfinished_full_run_beats_older_green(self):
        """상한에 걸려 취소된 전체 실행 뒤에는 그 앞의 초록을 근거로 쓰지 않는다."""
        w = World()
        w.main_runs.append(run(450, event="push", conclusion="cancelled", created_at=ago(1)))
        w.jobs[450] = jobs(450)
        w.jobs[450][0]["conclusion"] = "cancelled"
        self.assertRaises(ci.RunAll, w.decide)

    def outputs(self, w, **env):
        with tempfile.TemporaryDirectory() as d:
            e = {"GITHUB_REPOSITORY": REPO, "GITHUB_SHA": SHA, "GITHUB_RUN_ID": str(SELF), "GITHUB_RUN_ATTEMPT": "1",
                 "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main",
                 "GITHUB_OUTPUT": f"{d}/o", "GITHUB_STEP_SUMMARY": f"{d}/s", **env}
            self.assertEqual(ci.main(w, e, NOW), 0)
            self.summary = Path(d, "s").read_text(encoding="utf-8")
            return dict(x.split("=", 1) for x in Path(d, "o").read_text(encoding="utf-8").splitlines())

    def test_summary_names_the_run_and_tree(self):
        self.assertEqual(self.outputs(World()), {"inherit": "true", "basis": str(PR_RUN)})
        for s in (f"/actions/runs/{PR_RUN}", "`T`", MERGE, f"/actions/runs/{FULL_RUN}"):
            self.assertIn(s, self.summary)
        w = World()
        w.merge["tree"]["sha"] = "U"
        self.assertEqual(self.outputs(w), {"inherit": "false", "basis": ""})
        self.assertIn("전부 돌림", self.summary)

    def test_unknown_shape_runs_everything(self):
        self.assertEqual(self.outputs(lambda *a, **k: {})["inherit"], "false")
        self.assertEqual(self.outputs(World(), GITHUB_RUN_ID="")["inherit"], "false")


class GhTest(unittest.TestCase):
    """gh 판마다 다른 동작 — 새 판은 제어 문자가 든 로그를 플래그 없이 거부하고, 옛 판은 그 플래그를 모른다."""

    def call(self, gh, path="p?x=1", raw=True):
        self.args = []

        def fake(args, **kw):
            self.args.append(args)
            code, out, err = gh(args)
            return subprocess.CompletedProcess(args, code, out, err)
        with unittest.mock.patch.object(ci.subprocess, "run", fake):
            return ci.gh_api(path, raw=raw)

    def test_log_is_read_with_new_and_old_gh(self):
        flag = "--allow-escape-sequences"
        new = lambda a: (0, b"\x1b[0mlog", b"") if flag in a else (1, b"", b"the response contains terminal escape sequences")
        old = lambda a: (1, b"", b"unknown flag: " + flag.encode()) if flag in a else (0, b"\x1b[0mlog", b"")
        for gh in (new, old):
            self.assertEqual(self.call(gh), "\x1b[0mlog")

    def test_json_is_read_without_the_flag(self):
        self.assertEqual(self.call(lambda a: (0, b'{"a": 1}', b""), raw=False), {"a": 1})
        self.assertEqual(self.args, [["gh", "api", "p?x=1"]])

    def test_failure_names_the_lookup(self):
        with self.assertRaisesRegex(ci.RunAll, r"GitHub 조회 실패: `p` — HTTP 404"):
            self.call(lambda a: (1, b"", b"HTTP 404\nmore"))


class WorkflowTest(unittest.TestCase):
    """판정이 '이어받기'라고 또렷이 말할 때만 샤드를 건너뛴다."""

    def job(self, name):
        return re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", WF, re.M | re.S).group(1)

    def test_guarded_files_exist_and_cover_what_ci_runs(self):
        for p in ci.GUARDED:
            self.assertTrue((ROOT / p).is_file(), p)
        used = {f"{m}/action.yml" for m in re.findall(r"uses: \./(\S+)", WF)} | set(re.findall(r"run: python3? (\w+\.py)", WF))
        self.assertLessEqual(used, set(ci.GUARDED))

    def test_shards_run_unless_decision_is_exactly_true(self):
        j = self.job("unittest")
        self.assertIn("    needs: [inherit, quick]\n    if: ${{ !cancelled() && needs.inherit.outputs.inherit != 'true' && "
                      "(github.event_name != 'pull_request' || needs.quick.result == 'success') }}\n", j)
        self.assertIn("    if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n", self.job("inherit"))
        self.assertNotIn("write", self.job("inherit"))
        self.assertIn("needs: [inherit, quick, unittest]\n    if: always()", self.job("test"))

    def test_every_later_job_survives_a_skipped_decision(self):
        """PR 에서는 판정 잡이 건너뛰어진다. 상태 함수가 없는 뒤 잡은 GitHub 이 함께 건너뛴다(automerge-kick 이 멈춘다)."""
        names = re.findall(r"^  ([\w-]+):\n    \S", WF[WF.index("\njobs:"):], re.M)
        self.assertIn("automerge-kick", names)
        for name in names:
            j = self.job(name)
            if "    needs:" in j:
                cond = re.search(r"^    if: (.*?)(?=^    \S)", j, re.M | re.S).group(1)
                self.assertRegex(cond, r"always\(\)|!cancelled\(\)", name)

    @unittest.skipUnless(shutil.which("bash"), "bash 없음")
    def test_aggregate_step(self):
        body = re.search(r"        run: \|\n(.*)", self.job("test"), re.S).group(1)
        script = "\n".join(line[10:] for line in body.splitlines() if line.startswith(" " * 10))
        cases = [("success", "skipped", "", "", 0), ("success", "success", "false", "", 0),
                 ("success", "failure", "", "", 0), ("skipped", "success", "true", "500", 0),
                 ("failure", "success", "false", "", 1), ("cancelled", "success", "false", "", 1),
                 ("failure", "success", "true", "500", 1), ("skipped", "skipped", "", "", 1),
                 ("skipped", "failure", "true", "500", 1), ("skipped", "success", "false", "", 1),
                 ("skipped", "success", "true", "", 1),
                 ("skipped", "success", "false", "500", 1), ("skipped", "success", "", "500", 1), ("skipped", "cancelled", "", "", 1)]
        for shards, decided, inherit, basis, want in cases:
            with self.subTest(shards=shards, decided=decided, inherit=inherit, basis=basis):
                env = "".join(f"{k}='{v}'; " for k, v in dict(EVENT="push", QUICK="skipped", SHARDS=shards, DECIDED=decided, INHERIT=inherit, BASIS=basis).items())
                p = subprocess.run(["bash", "-e", "-c", env + "\n" + script], stdin=subprocess.DEVNULL, capture_output=True)
                self.assertEqual(p.returncode != 0, bool(want), p.stderr)


if __name__ == "__main__":
    unittest.main()
