"""가벼운 검사를 앞에 둔 CI — 앞 검사가 통과하지 않은 PR 이 초록으로 보이면 안 되고, 전체 시험은 하나도 줄지 않아야 한다."""
import itertools
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import ci_quick

ROOT = Path(__file__).resolve().parent.parent
WF = (ROOT / ".github/workflows/grm-ci.yml").read_text(encoding="utf-8")
RESULTS = ("success", "failure", "cancelled", "skipped")


def job(name):
    return re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", WF, re.M | re.S).group(1)


def evaluate(expression, values, cancelled):
    """워크플로에 적힌 조건을 그대로 옮겨 셈한다. 모르는 이름이 남으면 KeyError 로 실패한다."""
    text = expression.replace("!cancelled()", str(not cancelled)).replace("&&", " and ").replace("||", " or ")
    text = re.sub(r"\b(?:github|needs)\.[\w.]+", lambda m: repr(values[m[0]]), text)
    return eval(text, {"__builtins__": {}})  # noqa: S307 — 저장소 안의 워크플로 문장뿐이다


class GateTest(unittest.TestCase):
    CONDITION = re.search(r"^    if: \$\{\{ (.+) \}\}$", job("unittest"), re.M).group(1)

    def shards_open(self, event, quick, inherit="", cancelled=False):
        return evaluate(self.CONDITION, {"github.event_name": event, "needs.quick.result": quick,
                                         "needs.inherit.outputs.inherit": inherit}, cancelled)

    def test_pull_request_opens_shards_only_after_success(self):
        self.assertEqual([q for q in RESULTS if self.shards_open("pull_request", q)], ["success"])
        self.assertFalse(self.shards_open("pull_request", "success", cancelled=True))

    def test_main_and_manual_runs_are_not_held_back(self):
        for event in ("push", "workflow_dispatch"):
            for quick in RESULTS:
                self.assertTrue(self.shards_open(event, quick), (event, quick))
        self.assertFalse(self.shards_open("push", "skipped", inherit="true"))

    @unittest.skipUnless(shutil.which("bash"), "bash 없음")
    def test_test_job_is_green_only_when_everything_ran(self):
        """PR 의 모든 조합(앞 검사 x 샤드 x 판정 x 이어받기) 가운데 초록은 앞 검사와 샤드가 둘 다 success 일 때뿐이다."""
        t = job("test")
        self.assertIn("    needs: [inherit, quick, unittest]\n    if: always()\n", t)
        for line in ("EVENT: ${{ github.event_name }}", "QUICK: ${{ needs.quick.result }}", "SHARDS: ${{ needs.unittest.result }}"):
            self.assertIn(f"          {line}\n", t)
        body = re.search(r"        run: \|\n(.*)", t, re.S).group(1)
        script = "\n".join(l[10:] for l in body.splitlines() if l.startswith(" " * 10))
        cases = [("pull_request", *c) for c in itertools.product((*RESULTS, ""), (*RESULTS, ""), ("skipped", "success"), ("", "true"))]
        cases += [("push", "skipped", "success", "success", "false"), ("workflow_dispatch", "skipped", "success", "skipped", ""),
                  ("push", "skipped", "skipped", "success", "true"), ("push", "skipped", "failure", "success", "false"),
                  ("push", "skipped", "skipped", "success", "false")]
        # 경우마다 bash 를 띄우지 않고 한 번에 돌린다.
        lines = []
        for event, quick, shards, decided, inherit in cases:
            basis = "500" if inherit == "true" else ""
            lines.append(f"(EVENT='{event}' QUICK='{quick}' SHARDS='{shards}' DECIDED='{decided}' INHERIT='{inherit}' BASIS='{basis}'\n"
                         f"set -e\n{script}\n) >/dev/null; echo $?")
        out = subprocess.run(["bash"], input="\n".join(lines).encode(), capture_output=True, timeout=120).stdout.split()
        self.assertEqual(len(out), len(cases))
        green = {c for c, code in zip(cases, out) if code == b"0"}
        want = {c for c in cases if c[0] == "pull_request" and c[1] == c[2] == "success"}
        want |= {("push", "skipped", "success", "success", "false"), ("workflow_dispatch", "skipped", "success", "skipped", ""),
                 ("push", "skipped", "skipped", "success", "true")}
        self.assertEqual(green, want)

    def test_quick_job_cannot_pass_quietly(self):
        q = job("quick")
        self.assertIn("    if: github.event_name == 'pull_request'\n", q)
        self.assertNotIn("continue-on-error", q)
        self.assertNotIn("|| true", q)
        self.assertIn("        timeout-minutes: 2\n        run: python ci_quick.py\n", q)

    def test_full_suite_does_not_know_about_the_quick_list(self):
        """샤드는 종전처럼 discover 한 전부를 나눠 돈다 — 앞에서 본 것도 다시 돈다."""
        self.assertNotIn("ci_quick", (ROOT / "ci_shard.py").read_text(encoding="utf-8"))
        self.assertIn("run: python ci_shard.py --index ${{ matrix.shard }} --total 6 --procs 3 --record", job("unittest"))
        self.assertIn("py_compile all root modules", job("unittest"))


class QuickCheckTest(unittest.TestCase):
    def test_every_named_check_exists(self):
        loader = unittest.TestLoader()
        for name in ci_quick.CHECKS:
            self.assertGreater(loader.loadTestsFromName(name).countTestCases(), 0, name)
        self.assertEqual(loader.errors, [])

    def test_missing_name_or_nothing_to_run_fails(self):
        self.assertFalse(ci_quick.run_checks(["test_ci_quick.NoSuchTest"]))
        self.assertFalse(ci_quick.run_checks(["test_ci_quick.EmptyTest"]))

    def test_syntax_error_is_found_and_empty_folder_fails(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(len(ci_quick.syntax_errors(Path(td))), 1)
            (Path(td) / "good.py").write_text("x = 1\n", encoding="utf-8")
            self.assertEqual(ci_quick.syntax_errors(Path(td)), [])
            (Path(td) / "sub").mkdir()
            (Path(td) / "sub" / "bad.py").write_text("def f(:\n", encoding="utf-8")
            self.assertIn("sub/bad.py:1", ci_quick.syntax_errors(Path(td))[0])

    def test_stale_asset_hash_is_found(self):
        with tempfile.TemporaryDirectory() as td:
            golden, assets = Path(td) / "g", Path(td) / "a"
            golden.mkdir()
            assets.mkdir()
            check = lambda: ci_quick.stale_golden_hashes(golden, assets, {"made.js": b"made"})  # noqa: E731
            self.assertEqual(len(check()), 1)                       # 해시가 하나도 없으면 실패
            (assets / "x.js").write_bytes(b"one")
            page = golden / "p.expected.html"
            page.write_text("/assets/x.js?v=fe05bcdc /assets/made.js?v=a2ebb7a2", encoding="utf-8")
            first = check()
            page.write_text(re.sub("a2ebb7a2", ci_quick.hashlib.sha1(b"made").hexdigest()[:8], page.read_text(encoding="utf-8")), encoding="utf-8")
            self.assertEqual(len(first) - len(check()), 1)          # 만들어 내는 자산도 본다
            self.assertEqual(check(), [])
            (assets / "x.js").write_bytes(b"two")
            self.assertIn("p.expected.html", check()[0])
            (assets / "x.js").unlink()
            self.assertIn("파일이 없다", check()[0])

    def test_goldens_match_right_now(self):
        self.assertEqual(ci_quick.stale_golden_hashes(), [])


class EmptyTest(unittest.TestCase):
    pass


if __name__ == "__main__":
    unittest.main()
