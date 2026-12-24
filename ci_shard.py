#!/usr/bin/env python3
"""CI unittest 샤딩 러너 — `python ci_shard.py --index i --total N`.

`python -m unittest discover -s tests` 한 줄은 약 29분이 걸린다. 이 러너는 같은 discover
결과를 N 개 조로 **겹침·누락 없이** 나눠 병렬 잡(grm-ci.yml matrix)에서 돌린다.

## 나누는 단위
- 기본 단위는 **TestCase 클래스**다. 시간의 대부분이 한 모듈(`tests/test_web_render.py` shim →
  `web/tests/test_render.py` 의 클래스 100여 개, 클래스마다 setUpClass 가 사이트를 빌드)에
  몰려 있어 모듈 단위로는 균형이 안 맞는다. setUpClass 상태는 클래스 안에 갇히므로 클래스
  단위로 갈라도 안전하다.
- 모듈이 `setUpModule`/`tearDownModule` 을 정의하면 **모듈 전체가 한 단위**다(모듈 상태 보존).
- import 실패(_FailedTest)는 모듈 단위로 취급 — 실패는 어느 조에서든 반드시 빨갛게 나온다.

## 균형
`tests/ci_shard_timings.json`({단위: 초})을 읽어 **탐욕(LPT) 배정**을 한다: 무거운 단위부터
가장 가벼운 조에 넣는다. 동점은 이름·인덱스 순이라 결정론적이다. 기록이 없는 새 단위는
테스트 수 x DEFAULT_SECONDS_PER_TEST 로 어림한다.
같은 시험 사이트를 나눠 쓰는 단위(web/tests/shared_site_build.py)는 한 조에 모일수록 빌드가 준다.
그래서 기록에 `@build:<이름>`(그 사이트를 한 번 짓는 초)과 `@uses`({단위: [이름...]})를 함께 남기고,
배정할 때 '그 조에 이미 있는 사이트면 빌드 시간 0'으로 셈해 가장 덜 늘어나는 조에 넣는다.

## 실행기 하나에서 여러 프로세스
`--procs P` 는 조 하나를 다시 P 개로 나눠 별도 프로세스로 동시에 돌린다. GitHub 실행기는 물리 코어 2개(스레드 4개)인데
종전에는 한 코어만 썼다. 나누기는 `--index i*P+j --total N*P` 와 같아 겹침·누락이 없고, 프로세스마다
임시 폴더가 따로다. 하나라도 실패하면 조 전체가 실패다.

기록 갱신: 각 샤드가 `--record out.json` 으로 단위별 실측을 남기고(CI 가 아티팩트로 업로드),
`--merge a.json b.json ... --into tests/ci_shard_timings.json` 로 합쳐 커밋한다. 여러 실행의
기록을 함께 주면 단위마다 **중앙값**을 쓴다(실행기 속도 차이가 한 실행의 값에 실리지 않게).
매주 `.github/workflows/grm-ci-shard-timings.yml` 이 최근 성공 실행으로 이 갱신을 대신한다.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from ci_network_guard import ExternalNetworkBlocked, run_guarded

ROOT = Path(__file__).resolve().parent
TESTS_DIR = ROOT / "tests"
TIMINGS_PATH = TESTS_DIR / "ci_shard_timings.json"
DEFAULT_SECONDS_PER_TEST = 0.05
BUILD_PREFIX = "@build:"
USES_KEY = "@uses"


def iter_tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_tests(item)
        else:
            yield item


def _module_name(test) -> str:
    if type(test).__name__ == "_FailedTest":
        # id() 가 'unittest.loader._FailedTest.<모듈>' 이다 - 모듈명은 메서드명에 있다.
        return test._testMethodName
    return type(test).__module__


def unit_key(test) -> str:
    """샤딩 단위 키. 모듈이 모듈 수준 fixture 를 쓰면 모듈, 아니면 클래스."""
    mod = _module_name(test)
    if type(test).__name__ == "_FailedTest":
        return mod
    module = sys.modules.get(mod)
    if module is not None and (hasattr(module, "setUpModule")
                               or hasattr(module, "tearDownModule")):
        return mod
    return f"{mod}.{type(test).__qualname__}"


def discover(start_dir: Path = TESTS_DIR) -> list:
    """CI 와 같은 discover(-s tests). 반환: 평탄화한 테스트 인스턴스 리스트(발견 순서)."""
    loader = unittest.TestLoader()
    return list(iter_tests(loader.discover(str(start_dir))))


def group_units(tests: list) -> dict:
    """{단위 키: [테스트...]} - 발견 순서를 유지한다."""
    units: dict = {}
    for t in tests:
        units.setdefault(unit_key(t), []).append(t)
    return units


def load_timings(path: Path = TIMINGS_PATH) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: float(v) for k, v in data.items() if isinstance(v, (int, float))}


def load_uses(path: Path = TIMINGS_PATH) -> dict:
    """{단위: [공유 빌드 이름...]}. 기록이 없으면 빈 dict(종전 배정과 같다)."""
    try:
        uses = json.loads(Path(path).read_text(encoding="utf-8")).get(USES_KEY)
    except (OSError, ValueError, AttributeError):
        return {}
    return uses if isinstance(uses, dict) else {}


def weight_of(key: str, n_tests: int, timings: dict) -> float:
    if key in timings:
        return timings[key]
    return max(n_tests, 1) * DEFAULT_SECONDS_PER_TEST


def partition(weights: dict, total: int, uses: dict | None = None, builds: dict | None = None) -> list:
    """{단위: 무게} -> total 개의 단위 키 리스트. LPT 탐욕, 결정론적.
    `uses`({단위: [공유 빌드]})·`builds`({공유 빌드: 초})가 있으면 조마다 빌드 시간을 한 번만 센다."""
    if total < 1:
        raise ValueError("total >= 1 이어야 한다")
    uses, builds = uses or {}, builds or {}
    needs = {k: sorted(set(uses.get(k, ()))) for k in weights}
    full = {k: weights[k] + sum(builds.get(b, 0.0) for b in needs[k]) for k in weights}
    bins = [[] for _ in range(total)]
    loads = [0.0] * total
    have = [set() for _ in range(total)]
    for key in sorted(weights, key=lambda k: (-full[k], k)):
        after = [loads[j] + weights[key] + sum(builds.get(b, 0.0) for b in needs[key] if b not in have[j])
                 for j in range(total)]
        i = min(range(total), key=lambda j: (after[j], j))
        bins[i].append(key)
        loads[i] = after[i]
        have[i].update(needs[key])
    return bins


def build_costs(timings: dict) -> dict:
    return {k[len(BUILD_PREFIX):]: v for k, v in timings.items() if k.startswith(BUILD_PREFIX)}


def select_shard(units: dict, index: int, total: int, timings: dict, uses: dict | None = None) -> list:
    if not 0 <= index < total:
        raise ValueError(f"index {index} 는 0..{total - 1} 범위여야 한다")
    weights = {k: weight_of(k, len(v), timings) for k, v in units.items()}
    mine = set(partition(weights, total, uses, build_costs(timings))[index])
    return [t for k, v in units.items() if k in mine for t in v]


# 여러 프로세스가 함께 읽는 저장소 폴더. 시험이 여기에 쓰면 다른 프로세스가 반쯤 쓴 파일을 읽거나, 공유 사이트를 헛되이
# 다시 짓는다(2026-12-24 PR #2500 실패의 원인).
SHARED_DIRS = (ROOT / "web" / "data", TESTS_DIR / "fixtures", ROOT / "web" / "tests" / "fixtures")
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_PATH_EVENTS = {"os.remove": 1, "os.rename": 2, "os.mkdir": 1, "os.rmdir": 1, "os.utime": 1, "os.truncate": 1}


def shared_writes(event: str, args: tuple, roots: tuple) -> list:
    """감사 이벤트 하나가 `roots` 아래를 고치면 그 경로들. 읽기는 빈 목록."""
    if event == "open":
        if not (isinstance(args[2], int) and args[2] & _WRITE_FLAGS):
            return []
        paths = args[:1]
    elif event in _PATH_EVENTS:
        paths = args[:_PATH_EVENTS[event]]
    else:
        return []
    found = []
    for p in paths:
        if isinstance(p, (str, bytes, os.PathLike)):
            full = os.path.normcase(os.path.abspath(os.fsdecode(p)))
            if full.startswith(roots):
                found.append(full)
    return found


def report_shared_writes(guard) -> None:
    """시험이 함께 쓰는 폴더에 쓰면 시험 이름과 파일을 로그에 한 줄 남긴다(판정은 바꾸지 않는다).
    자식 프로세스가 쓴 것은 보이지 않는다."""
    roots = tuple(os.path.normcase(str(d)) + os.sep for d in SHARED_DIRS)
    seen = set()

    def hook(event, args):
        if event != "open" and event not in _PATH_EVENTS:
            return
        for path in shared_writes(event, args, roots):
            who = guard.test_id or "(클래스·모듈 준비)"
            if (who, path) not in seen:
                seen.add((who, path))
                print(f"[shared_write] {who} -> {os.path.relpath(path, ROOT)}", file=sys.__stderr__, flush=True)

    sys.addaudithook(hook)


class _TimedResult(unittest.TextTestResult):
    """단위별 소요를 '직전 테스트 종료 -> 이 테스트 종료' 간격으로 합산한다.
    (setUpClass/tearDownClass 시간이 첫/끝 테스트에 귀속된다.)"""

    def startTestRun(self):
        super().startTestRun()
        self.unit_seconds = {}
        self.unit_builds = {}     # 단위 -> 쓴 공유 빌드 이름들
        self.build_seconds = {}   # 공유 빌드 이름 -> 한 번 짓는 초
        self._last = time.perf_counter()

    def startTest(self, test):
        super().startTest(test)
        self.guard.test_id = test.id()
        self._network_start = len(self.guard.violations)

    def addSuccess(self, test):
        violations = self.guard.violations[self._network_start:]
        if violations:
            error = ExternalNetworkBlocked("\n".join(violations))
            self.addFailure(test, (type(error), error, None))
        else:
            super().addSuccess(test)

    def stopTest(self, test):
        super().stopTest(test)
        self.guard.test_id = None
        now = time.perf_counter()
        key = unit_key(test)
        spent = now - self._last
        events = getattr(sys.modules.get("shared_site_build"), "events", [])
        for name, seconds in events:
            self.unit_builds.setdefault(key, set()).add(name)
            if seconds:
                self.build_seconds.setdefault(name, []).append(seconds)
                spent -= seconds   # 빌드 시간은 단위가 아니라 빌드에 단다
        events.clear()
        self.unit_seconds[key] = self.unit_seconds.get(key, 0.0) + max(spent, 0.0)
        self._last = now


def record_of(result) -> dict:
    """한 실행의 기록 — {단위: 초, "@build:이름": 초, "@uses": {단위: [이름...]}}."""
    rec = {k: round(v, 2) for k, v in result.unit_seconds.items()}
    rec.update({BUILD_PREFIX + k: round(statistics.median(v), 2) for k, v in result.build_seconds.items()})
    rec[USES_KEY] = {k: sorted(v) for k, v in sorted(result.unit_builds.items())}
    return rec


def _dump(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, indent=0, sort_keys=True) + "\n"


def merge_records(records: list) -> dict:
    """기록들을 합친다. 같은 단위의 초가 여러 기록에 있으면 중앙값, 쓴 공유 빌드는 합집합."""
    seen: dict = {}
    uses: dict = {}
    for rec in records:
        for k, v in rec.items():
            if k == USES_KEY:
                for unit, names in v.items():
                    uses.setdefault(unit, set()).update(names)
            else:
                seen.setdefault(k, []).append(float(v))
    merged: dict = {k: round(statistics.median(v), 2) for k, v in seen.items()}
    if uses:
        merged[USES_KEY] = {k: sorted(v) for k, v in uses.items()}
    return merged


def merge_timings(paths: list, into: Path) -> dict:
    """기록 파일들을 합쳐 `into` 에 쓴다(merge_records)."""
    merged = merge_records([json.loads(Path(p).read_text(encoding="utf-8")) for p in paths])
    Path(into).write_text(_dump(merged), encoding="utf-8", newline="\n")
    return merged


def longest_shard(plan: dict, actual: dict, total: int, plan_uses: dict | None = None,
                  actual_uses: dict | None = None) -> float:
    """`plan` 기록으로 배정했을 때 가장 긴 조가 `actual` 실측으로 몇 초인가."""
    units = [k for k in actual if not k.startswith("@")]
    weights = {k: weight_of(k, 1, plan) for k in units}
    costs, uses = build_costs(actual), actual_uses or {}
    return max(sum(actual[k] for k in keys)
               + sum(costs.get(b, 0.0) for b in {b for k in keys for b in uses.get(k, ())})
               for keys in partition(weights, total, plan_uses, build_costs(plan)))


class PeakMemory:
    """도는 동안 이 기계가 가장 많이 쓴 메모리(GB)를 1초마다 잰다. /proc/meminfo 가 없으면 아무것도 안 한다."""

    def __init__(self, path: str = "/proc/meminfo", every: float = 1.0):
        self.path, self.every, self.total, self.peak, self.first = Path(path), every, 0.0, 0.0, None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def sample(self) -> None:
        kb = {line.split(":")[0]: int(line.split()[1]) for line in
              self.path.read_text(encoding="utf-8").splitlines() if line.startswith(("MemTotal:", "MemAvailable:"))}
        self.total = kb["MemTotal"] / 1048576
        used = self.total - kb["MemAvailable"] / 1048576
        self.first = used if self.first is None else self.first
        self.peak = max(self.peak, used)

    def _loop(self) -> None:
        try:
            self.sample()
            while not self._stop.wait(self.every):
                self.sample()
        except (OSError, KeyError, ValueError):
            pass

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()
        if self.first is not None:
            print(f"peak memory: {self.peak:.1f} / {self.total:.1f} GB (시작 때 {self.first:.1f} GB)", flush=True)


def run_procs(index: int, total: int, procs: int, record: str | None) -> int:
    """이 조를 `procs` 개로 다시 나눠 별도 프로세스로 동시에 돌린다. 하나라도 실패하면 1."""
    def pump(tag: str, stream) -> None:
        with stream:
            for line in stream:
                print(f"{tag} {line}", end="", flush=True)

    with PeakMemory(), tempfile.TemporaryDirectory(prefix="ci_shard_") as tmp:
        jobs = []
        for j in range(procs):
            home = Path(tmp) / f"p{j}"
            home.mkdir()
            rec = Path(tmp) / f"record-{j}.json"
            env = dict(os.environ, TMPDIR=str(home), TEMP=str(home), TMP=str(home),
                       PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--index", str(index * procs + j),
                 "--total", str(total * procs), "--record", str(rec)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                text=True, encoding="utf-8", errors="replace")
            thread = threading.Thread(target=pump, args=(f"[p{j}]", proc.stdout))
            thread.start()
            jobs.append((proc, thread, rec))
        codes = []
        for proc, thread, _ in jobs:
            thread.join()
            codes.append(proc.wait())
        # 기록이 없는 프로세스는 끝까지 돌지 못한 것이다 — 0 으로 끝났어도 통과로 치지 않는다.
        missing = [j for j, (_, _, rec) in enumerate(jobs) if not rec.is_file()]
        if record:
            Path(record).write_text(_dump(merge_records(
                [json.loads(rec.read_text(encoding="utf-8")) for _, _, rec in jobs if rec.is_file()])),
                encoding="utf-8", newline="\n")
    print(f"procs exit codes: {codes}" + (f", 기록 없음: {missing}" if missing else ""), flush=True)
    return 1 if any(codes) or missing else 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="CI unittest 샤딩 러너")
    ap.add_argument("--index", type=int, help="이 조의 번호(0부터)")
    ap.add_argument("--total", type=int, help="전체 조 수")
    ap.add_argument("--record", help="단위별 실측(초)을 이 JSON 파일에 쓴다")
    ap.add_argument("--procs", type=int, default=1, help="이 조를 몇 프로세스로 동시에 돌릴까(기본 1)")
    ap.add_argument("--list", action="store_true", help="이 조의 테스트 id 만 출력하고 끝낸다")
    ap.add_argument("--merge", nargs="+", help="--record 결과들을 합친다(--into 필수)")
    ap.add_argument("--into", help="--merge 출력 경로")
    ap.add_argument("--compare", help="이 기록으로 나눈 배정을 --into 실측 기준으로 다시 재 비교한다(--total 필수)")
    args = ap.parse_args(argv)

    if args.compare:
        if not args.into or args.total is None:
            ap.error("--compare 에는 --into 와 --total 이 필요하다")
        actual = load_timings(Path(args.into))
        if not actual:
            ap.error(f"실측 기록이 비었다: {args.into}")
        old, uses = Path(args.compare), load_uses(Path(args.into))
        before = longest_shard(load_timings(old), actual, args.total, load_uses(old), uses)
        after = longest_shard(actual, actual, args.total, uses, uses)
        print(json.dumps({"before_min": round(before / 60, 1), "after_min": round(after / 60, 1),
                          "gain_pct": round(100 * (before - after) / before, 1)}))
        return 0
    if args.merge:
        if not args.into:
            ap.error("--merge 에는 --into 가 필요하다")
        merged = merge_timings(args.merge, Path(args.into))
        print(f"merged {len(merged)} units -> {args.into}")
        return 0
    if args.index is None or args.total is None:
        ap.error("--index 와 --total 이 필요하다")
    if args.procs > 1 and not args.list:
        return run_procs(args.index, args.total, args.procs, args.record)

    # `unittest discover -s tests` 와 동일하게 tests/ 를 sys.path 에 둔다(+ 루트 모듈 import).
    sys.path.insert(0, str(TESTS_DIR))
    sys.path.insert(0, str(ROOT))
    return run_guarded(lambda guard: _run_shard(args, guard))


def _run_shard(args, guard):
    units = group_units(discover())
    timings = load_timings()
    tests = select_shard(units, args.index, args.total, timings, load_uses())
    n_units = len({unit_key(t) for t in tests})
    print(f"shard {args.index}/{args.total}: {len(tests)} tests, {n_units} units "
          f"(전체 {sum(len(v) for v in units.values())} tests, 기록 {len(timings)} units)")
    if args.list:
        for t in tests:
            print(t.id())
        return 0

    def make_result(*args):
        result = _TimedResult(*args)
        result.guard = guard
        return result

    report_shared_writes(guard)
    runner = unittest.TextTestRunner(verbosity=2, resultclass=make_result)
    result = runner.run(unittest.TestSuite(tests))
    if args.record:
        Path(args.record).write_text(_dump(record_of(result)), encoding="utf-8", newline="\n")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
