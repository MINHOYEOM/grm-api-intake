"""ci_shard.py 회귀 가드 - 4개 조의 합이 전체 discover 와 정확히 같아야 한다(누락·중복 0)."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ci_shard  # noqa: E402


class PartitionTest(unittest.TestCase):
    WEIGHTS = {f"m{i}.C": float((i * 7) % 13 + 1) for i in range(40)}

    def test_union_equals_all_without_overlap(self):
        for total in (1, 2, 4, 7):
            bins = ci_shard.partition(self.WEIGHTS, total)
            flat = [k for b in bins for k in b]
            self.assertEqual(len(flat), len(set(flat)))
            self.assertEqual(set(flat), set(self.WEIGHTS))

    def test_deterministic(self):
        a = ci_shard.partition(self.WEIGHTS, 4)
        b = ci_shard.partition(dict(reversed(list(self.WEIGHTS.items()))), 4)
        self.assertEqual(a, b)

    def test_balanced(self):
        bins = ci_shard.partition(self.WEIGHTS, 4)
        loads = [sum(self.WEIGHTS[k] for k in b) for b in bins]
        self.assertLessEqual(max(loads) - min(loads), max(self.WEIGHTS.values()))

    def test_one_heavy_unit_gets_own_shard(self):
        bins = ci_shard.partition({"big": 100.0, "a": 1.0, "b": 1.0, "c": 1.0}, 2)
        self.assertIn(["big"], bins)

    def test_unknown_unit_uses_default(self):
        self.assertEqual(ci_shard.weight_of("new", 10, {"old": 3.0}),
                         10 * ci_shard.DEFAULT_SECONDS_PER_TEST)
        self.assertEqual(ci_shard.weight_of("old", 10, {"old": 3.0}), 3.0)

    def test_bad_index_rejected(self):
        with self.assertRaises(ValueError):
            ci_shard.select_shard({}, 4, 4, {})


class TimingRefreshTest(unittest.TestCase):
    """시간표 갱신 — 여러 실행은 중앙값으로 합치고, 낡은 기록의 손해를 숫자로 낸다."""

    def test_merge_uses_median_across_runs(self):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for i, rec in enumerate(({"a": 10, "b": 1}, {"a": 12}, {"a": 90})):
                paths.append(Path(d) / f"{i}.json")
                paths[-1].write_text(json.dumps(rec), encoding="utf-8")
            into = Path(d) / "out.json"
            ci_shard.merge_timings(paths, into)
            self.assertEqual(ci_shard.load_timings(into), {"a": 12.0, "b": 1.0})

    def test_stale_plan_is_longer_than_fresh_plan(self):
        actual = {"a": 100.0, "b": 100.0, "c": 1.0, "d": 1.0}
        stale = {"a": 1.0, "b": 1.0, "c": 100.0, "d": 100.0}
        stale_plan = {"a": 2.0, "b": 1.0, "c": 3.0, "d": 1.0}
        self.assertEqual(ci_shard.longest_shard(actual, actual, 2), 101.0)
        self.assertGreaterEqual(ci_shard.longest_shard(stale, actual, 2), 101.0)
        self.assertEqual(ci_shard.longest_shard(stale_plan, actual, 2), 200.0)

    def test_weekly_refresh_matches_ci_shard_count(self):
        """주간 갱신이 재는 조 수가 실제 CI 조 수와 같아야 한다."""
        wf = ROOT / ".github" / "workflows"
        ci = (wf / "grm-ci.yml").read_text(encoding="utf-8")
        refresh = (wf / "grm-ci-shard-timings.yml").read_text(encoding="utf-8")
        total, procs = re.search(
            r"ci_shard\.py --index \S+ \S+ \S+ --total (\d+) --procs (\d+)", ci).groups()
        self.assertIn(f"SHARDS: '{total}'", refresh)
        self.assertIn(f"PROCS: '{procs}'", refresh)

    def test_weekly_refresh_installs_requirements_before_ci_shard(self):
        # ci_shard.py 는 ci_network_guard 를 거쳐 requests 를 불러온다.
        refresh = (ROOT / ".github" / "workflows" / "grm-ci-shard-timings.yml").read_text(encoding="utf-8")
        install = refresh.find("run: pip install -r requirements.txt")
        self.assertGreater(install, 0)
        self.assertLess(install, refresh.index("python ci_shard.py"))

    def test_every_shard_index_is_in_the_matrix(self):
        """`--total N` 이면 matrix 에 0..N-1 이 빠짐없이 있어야 한다 — 하나라도 빠지면 그 시험들이 조용히 안 돈다."""
        ci = (ROOT / ".github" / "workflows" / "grm-ci.yml").read_text(encoding="utf-8")
        total = int(re.search(r"--total (\d+) --procs", ci).group(1))
        shards = re.search(r"shard: \[([\d, ]+)\]", ci).group(1)
        self.assertEqual([int(x) for x in shards.split(",")], list(range(total)))


class SharedBuildPartitionTest(unittest.TestCase):
    """같은 시험 사이트를 쓰는 단위는 모으되, 빠지거나 겹치는 단위는 없어야 한다."""

    WEIGHTS = {f"u{i}": 1.0 for i in range(12)}
    USES = {f"u{i}": ["A" if i % 2 else "B"] for i in range(12)}
    BUILDS = {"A": 50.0, "B": 50.0}

    def test_units_sharing_a_build_are_grouped(self):
        bins = ci_shard.partition(self.WEIGHTS, 2, self.USES, self.BUILDS)
        self.assertEqual(sorted(len({self.USES[k][0] for k in b}) for b in bins), [1, 1])

    def test_every_unit_once_whatever_the_builds(self):
        for total in (1, 2, 5, 16):
            flat = [k for b in ci_shard.partition(self.WEIGHTS, total, self.USES, self.BUILDS) for k in b]
            self.assertEqual(sorted(flat), sorted(self.WEIGHTS))

    def test_without_build_records_nothing_changes(self):
        self.assertEqual(ci_shard.partition(PartitionTest.WEIGHTS, 4),
                         ci_shard.partition(PartitionTest.WEIGHTS, 4, {}, {}))

    def test_longest_shard_counts_a_build_once_per_shard(self):
        rec = {"a": 1.0, "b": 1.0, "@build:A": 10.0}
        self.assertEqual(ci_shard.longest_shard(rec, rec, 1, {"a": ["A"], "b": ["A"]},
                                                {"a": ["A"], "b": ["A"]}), 12.0)

    def test_record_moves_build_time_out_of_the_unit(self):
        class Result:
            unit_seconds, unit_builds, build_seconds = {"m.C": 2.0}, {"m.C": {"A"}}, {"A": [10.0, 30.0]}
        rec = ci_shard.record_of(Result)
        self.assertEqual(rec, {"m.C": 2.0, "@build:A": 20.0, "@uses": {"m.C": ["A"]}})

    def test_merge_keeps_uses(self):
        merged = ci_shard.merge_records([{"a": 1, "@uses": {"a": ["A"]}}, {"a": 3, "@uses": {"a": ["B"]}}])
        self.assertEqual(merged, {"a": 2.0, "@uses": {"a": ["A", "B"]}})


class RunProcsTest(unittest.TestCase):
    """한 조를 여러 프로세스로 — 실패를 삼키지 않고, 기록 없이 끝난 프로세스는 실패로 본다."""

    SCRIPT = """
import json, os, sys
a = dict(zip(sys.argv[1::2], sys.argv[2::2]))
print("hello", a["--index"], a["--total"], os.environ["TMPDIR"])
if a["--index"] not in {silent}:
    json.dump({{"u" + a["--index"]: 1.0}}, open(a["--record"], "w"))
sys.exit(1 if a["--index"] in {bad} else 0)
"""

    def _run(self, *, bad=(), silent=()):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "fake.py"
            fake.write_text(self.SCRIPT.format(bad=set(bad) or "()", silent=set(silent) or "()"), encoding="utf-8")
            out, rec = io.StringIO(), Path(d) / "rec.json"
            with mock.patch.object(ci_shard, "__file__", str(fake)), contextlib.redirect_stdout(out):
                code = ci_shard.run_procs(2, 8, 3, str(rec))
            return code, out.getvalue(), json.loads(rec.read_text(encoding="utf-8"))

    def test_all_green(self):
        code, out, rec = self._run()
        self.assertEqual(code, 0)
        # 8 조 x 3 프로세스 = 24 조각 가운데 6·7·8 번.
        self.assertEqual(rec, {"u6": 1.0, "u7": 1.0, "u8": 1.0})
        self.assertEqual(len({line.split()[-1] for line in out.splitlines() if "hello" in line}), 3)

    def test_one_red_process_fails_the_shard(self):
        self.assertEqual(self._run(bad=("7",))[0], 1)

    def test_process_without_record_fails_the_shard(self):
        self.assertEqual(self._run(silent=("8",))[0], 1)


class PeakMemoryTest(unittest.TestCase):
    def test_reports_the_highest_use(self):
        with tempfile.TemporaryDirectory() as d:
            f, out = Path(d) / "meminfo", io.StringIO()
            meter = ci_shard.PeakMemory(str(f), every=60)
            for free in (12, 4, 10):
                f.write_text(f"MemTotal: {16 * 1048576} kB\nMemFree: 1 kB\nMemAvailable: {free * 1048576} kB\n")
                meter.sample()
            with contextlib.redirect_stdout(out), meter:
                pass
        self.assertIn("peak memory: 12.0 / 16.0 GB (시작 때 4.0 GB)", out.getvalue())

    def test_silent_without_proc(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), ci_shard.PeakMemory("no/such/file"):
            pass
        self.assertEqual(out.getvalue(), "")


class SharedWriteLogTest(unittest.TestCase):
    """함께 쓰는 폴더에 쓰는 시험을 로그로 짚는다."""

    def test_reports_writes_with_the_test_name_and_ignores_reads(self):
        code = """
import os, pathlib, shutil, sys, types
import ci_shard
root = pathlib.Path(sys.argv[1]) / "data"
other = pathlib.Path(sys.argv[1]) / "database"
root.mkdir(); other.mkdir()
(root / "a.json").write_text("1")
ci_shard.ROOT = pathlib.Path(sys.argv[1])
ci_shard.SHARED_DIRS = (root,)
guard = types.SimpleNamespace(test_id="m.C.test_x")
ci_shard.report_shared_writes(guard)
(root / "a.json").read_text(); shutil.copyfile(root / "a.json", other / "out.json")
(root / "w.json").write_text("1")
(root / "w.json").write_text("2")
os.replace(other / "out.json", root / "r.json")
(root / "a.json").unlink()
"""
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-c", code, d], cwd=ci_shard.ROOT, capture_output=True,
                               text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([line.replace("\\", "/") for line in r.stderr.splitlines()],
                         [f"[shared_write] m.C.test_x -> data/{n}.json" for n in "wra"])


class RealDiscoveryTest(unittest.TestCase):
    """실제 tests/ discover 결과를 4조로 나눠 합이 전체와 같은지 본다."""

    @classmethod
    def setUpClass(cls):
        cls.units = ci_shard.group_units(ci_shard.discover())
        cls.timings = ci_shard.load_timings()

    def test_four_shards_cover_everything_exactly_once(self):
        all_ids = sorted(t.id() for v in self.units.values() for t in v)
        got = []
        for i in range(4):
            got += [t.id() for t in ci_shard.select_shard(self.units, i, 4, self.timings)]
        self.assertEqual(sorted(got), all_ids)
        # id 중복은 discover 자체에 있다(shim 재-export) - 다중집합 동등으로 누락·중복을 모두 잡는다.

    def test_modules_with_module_fixtures_stay_whole(self):
        for key, tests in self.units.items():
            mod = ci_shard._module_name(tests[0])
            module = sys.modules.get(mod)
            if module is not None and hasattr(module, "setUpModule"):
                self.assertEqual(key, mod)


if __name__ == "__main__":
    unittest.main()
