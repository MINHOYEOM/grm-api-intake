"""run_artifact: 빈 채로 success 인 최근 실행을 지나 아티팩트가 실제로 있는 실행에서 받는다(12-31 실행 52882590243)."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import product_change_auto as auto
import run_artifact as ra

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github/workflows"
NAME = "grm-intake-counts"
TODAY = dt.date(2026, 12, 31)
FULL = "GRM API Intake (Daily)"


def counts(day: str) -> dict:
    return {"schema": "grm-intake-counts/v1", "created_at": "x", "run_date_kst": day, "ran": list(auto.INTAKE_KEYS),
            "sources": [{"key": k} for k in auto.INTAKE_KEYS]}


class Fake:
    """runs: (번호, 만든 시각, 기록 | None, 만료, 이름)"""

    def __init__(self, *runs, fail=(), fail_times=99):
        self.runs, self.fail, self.left, self.calls = runs, fail, fail_times, []

    def __call__(self, args):
        what = {"list": "list", "download": "download"}.get(args[1], "artifacts")
        self.calls.append(args)
        if what in self.fail and self.left > 0:
            self.left -= 1
            raise subprocess.CalledProcessError(1, "gh", stderr="HTTP 502")
        if what == "list":
            return json.dumps([{"databaseId": i, "createdAt": at, "displayTitle": t} for i, at, _, _, t in self.runs])
        rid = int(args[2] if what == "download" else args[1].split("/runs/")[1].split("/")[0])
        _, _, rec, expired, _ = next(r for r in self.runs if r[0] == rid)
        if what == "artifacts":
            return json.dumps({"artifacts": [] if rec is None else [{"name": NAME, "expired": expired}]})
        dest = Path(args[args.index("-D") + 1])
        dest.mkdir()
        (dest / "intake_counts.json").write_text(json.dumps(rec), encoding="utf-8")
        return ""


SKIPPED = (3, "2026-12-30T23:39:58Z", None, False, FULL)
FRESH = (2, "2026-12-30T22:29:55Z", counts("2026-12-31"), False, FULL)
OLD = (1, "2026-12-29T23:42:58Z", counts("2026-12-30"), False, FULL)


class Pick(unittest.TestCase):
    def go(self, fake, **kw):
        log: list[str] = []
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "intake"
            rc = ra.fetch("o/r", "grm-intake.yml", NAME, str(dest), run=fake, sleep=lambda s: None, say=log.append, **kw)
            f = dest / "intake_counts.json"
            rec = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None
        return rc, rec, "\n".join(log)

    def test_skipped_run_in_front_does_not_hide_todays_intake(self):
        for runs in ((SKIPPED, FRESH, OLD), (OLD, FRESH, SKIPPED)):                      # 목록 차례와 무관하다
            rc, rec, log = self.go(Fake(*runs))
            self.assertEqual((rc, auto.intake_read(rec, TODAY)), (0, ""))
            self.assertIn("실행 3(2026-12-30T23:39:58Z): grm-intake-counts 없음", log)

    def test_yesterdays_record_is_never_read_as_today(self):
        rc, rec, _ = self.go(Fake(SKIPPED, OLD))
        self.assertEqual((rc, rec["run_date_kst"]), (0, "2026-12-30"))
        self.assertEqual(auto.intake_read(rec, TODAY), "오늘 수집이 아직 없다(마지막 2026-12-30)")

    def test_expired_is_passed_over(self):
        rc, rec, log = self.go(Fake((*FRESH[:3], True, FULL), OLD))
        self.assertEqual((rc, rec["run_date_kst"]), (0, "2026-12-30"))
        self.assertIn("만료", log)

    def test_nothing_there_is_not_an_error(self):
        rc, rec, log = self.go(Fake(SKIPPED))
        self.assertEqual((rc, rec), (0, None))
        self.assertIn("::warning::", log)
        self.assertNotIn("::error::", log)
        self.assertEqual(auto.intake_read(rec, TODAY), "수집 기록 없음")

    def test_api_error_says_so_and_never_falls_back_to_an_older_run(self):
        for what, step in (("list", "목록 조회 실패"), ("artifacts", "아티팩트 조회 실패"), ("download", "내려받기 실패")):
            rc, rec, log = self.go(Fake(FRESH, OLD, fail=(what,)))
            self.assertEqual((rc, rec), (1, None), what)
            self.assertIn(step, log)
            self.assertIn("HTTP 502", log)
            self.assertNotIn("없음", log)
            self.assertEqual(self.go(Fake(FRESH, OLD, fail=(what,), fail_times=2))[1], FRESH[2], what)   # 잠깐 끊긴 것은 다시 해 본다

    def test_partial_and_dry_runs_do_not_stand_for_the_day(self):
        for mark in ("[partial] who", "[dry-run]"):
            newer = (9, "2026-12-31T00:10:00Z", {"part": 1}, False, f"{FULL} {mark}")
            self.assertEqual(self.go(Fake(newer, FRESH), full_only=True)[1], FRESH[2])
            self.assertEqual(self.go(Fake(newer, FRESH))[1], {"part": 1})

    def test_cutoff_and_filters(self):
        self.assertEqual(self.go(Fake(FRESH, OLD), before="2026-12-30T15:00:00Z")[1], OLD[2])
        f = Fake(FRESH)
        self.go(f, success=True, branch="main", limit=7)
        self.assertEqual(f.calls[0][-4:], ["--branch", "main", "--status", "success"])
        self.assertEqual(f.calls[0][f.calls[0].index("--limit") + 1], "7")


class Wired(unittest.TestCase):
    def test_both_readers_use_it(self):
        change = (WF / "grm-product-change-candidates.yml").read_text(encoding="utf-8")
        self.assertIn("python run_artifact.py --workflow grm-intake.yml --branch main --success --full-only --limit 10", change)
        self.assertIn("--artifact grm-intake-counts --dir intake ||", change)
        self.assertIn("--intake-counts intake/intake_counts.json", change)
        daily = (WF / "grm-completeness-daily.yml").read_text(encoding="utf-8")
        self.assertIn('python run_artifact.py --workflow grm-source-reconcile.yml --limit 30 --before "$CUTOFF"', daily)
        self.assertIn("--artifact source-reconcile --dir reconcile ||", daily)
        self.assertIn("--reconcile reconcile/source-reconcile.json", daily)

    def test_nobody_takes_the_single_latest_intake_run(self):
        for f in WF.glob("*.yml"):
            text = f.read_text(encoding="utf-8").replace("\\\n", " ")
            for line in text.splitlines():
                if "gh run list" in line and "grm-intake.yml" in line:
                    self.assertNotRegex(line, r"(--limit|-L) 1\b", f.name)


if __name__ == "__main__":
    unittest.main()
