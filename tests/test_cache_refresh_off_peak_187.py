"""187 매시 캐시 갱신 밤 이전 — pg_cron 스케줄·예산만 바꾸고 다른 것은 건드리지 않는다.

깨지는 모양: 낮 시간(KST 08~23시)에 무거운 갱신을 다시 매시로 돌림 · 수집 창(UTC 17:17~19:17)에 넣음 ·
hot 캐시(읽기 한도 75분) 주기를 건드림 · 예산이 함수 상한(600초)을 넘거나 statement_timeout 보다 큼 ·
표·함수·색인을 만들거나 바꿈.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "web" / "migrations" / "187_cache_refresh_off_peak.sql"
RAW = PATH.read_text(encoding="utf-8")
CODE = "\n".join(l for l in RAW.splitlines() if not l.lstrip().startswith("--"))

ROWS = re.findall(r"\('(grm-[a-z-]+)',\s*'([^']+)',\s*(\$c\$.*?\$c\$|'[^']*')\)", CODE, re.S)
JOBS = {name: (sched, cmd) for name, sched, cmd in ROWS}


def _hours(sched: str) -> list[int]:
    return [int(h) for h in sched.split()[1].split(",")]


def _minute(sched: str) -> int:
    return int(sched.split()[0])


class CacheRefreshOffPeak187(unittest.TestCase):
    def test_exactly_three_jobs_hot_untouched(self) -> None:
        self.assertEqual(set(JOBS), {"grm-rpc-snapshot-refresh", "grm-findings-similar-cache",
                                     "grm-findings-inspector-profile-cache"})
        self.assertNotIn("grm-findings-search-cache-hot", CODE)

    def test_only_alter_job_no_ddl(self) -> None:
        low = CODE.lower()
        self.assertIn("cron.alter_job(", low)
        for bad in ("create table", "alter table", "create index", "create or replace function", "drop ",
                    "truncate", "cron.schedule(", "cron.unschedule(", "insert into", "update public.", "delete from"):
            self.assertNotIn(bad, low, bad)

    def test_skips_missing_jobs(self) -> None:
        self.assertRegex(CODE, r"if exists \(select 1 from cron\.job j where j\.jobname = r\.jobname\)")

    def test_avoid_intake_window_and_daytime(self) -> None:
        # UTC 17:17~19:17 금지(수집). 무거운 둘은 KST 08~23시(UTC 23~14시)에 돌지 않는다.
        for name, (sched, _) in JOBS.items():
            for h in _hours(sched):
                self.assertFalse(17 <= h <= 19, f"{name} {sched}")
        for name in ("grm-findings-similar-cache", "grm-findings-inspector-profile-cache"):
            for h in _hours(JOBS[name][0]):
                self.assertTrue(15 <= h <= 22, f"{name} hour {h} is daytime KST")

    def test_snapshot_fewer_runs_and_fresh_within_24h(self) -> None:
        hours = sorted(_hours(JOBS["grm-rpc-snapshot-refresh"][0]))
        self.assertLessEqual(len(hours), 8)
        gaps = [b - a for a, b in zip(hours, hours[1:] + [hours[0] + 24])]
        self.assertLess(max(gaps), 24)

    def test_profile_full_pass_each_run_within_24h(self) -> None:
        hours = sorted(_hours(JOBS["grm-findings-inspector-profile-cache"][0]))
        gaps = [b - a for a, b in zip(hours, hours[1:] + [hours[0] + 24])]
        self.assertLess(max(gaps), 24)
        # 172키 한 바퀴 ~66초(12-14 실측) — 예산은 그보다 넉넉해야 회차마다 전부 돈다.
        budget = int(re.search(r"profile_cache_refresh\((\d+)\)", JOBS["grm-findings-inspector-profile-cache"][1]).group(1))
        self.assertGreaterEqual(budget, 90000)

    def test_similar_daily_budget_not_lower(self) -> None:
        sched, cmd = JOBS["grm-findings-similar-cache"]
        budget = int(re.search(r"similar_cache_refresh\((\d+),\s*(\d+)\)", cmd).group(1))
        self.assertGreaterEqual(budget * len(_hours(sched)), 24 * 20000)  # 종전 하루 480초 이상

    def test_budget_under_cap_and_timeout(self) -> None:
        for name in ("grm-findings-similar-cache", "grm-findings-inspector-profile-cache"):
            cmd = JOBS[name][1]
            budget = int(re.search(r"_refresh\((\d+)", cmd).group(1))
            timeout = int(re.search(r"statement_timeout = '(\d+)s'", cmd).group(1))
            self.assertLessEqual(budget, 600000)
            self.assertGreaterEqual(timeout * 1000, budget + 60000, name)  # 한 행 최대 35초 + 대상 계산 여유

    def test_night_jobs_do_not_start_together(self) -> None:
        sim, prof = JOBS["grm-findings-similar-cache"][0], JOBS["grm-findings-inspector-profile-cache"][0]
        budget_s = int(re.search(r"similar_cache_refresh\((\d+)", JOBS["grm-findings-similar-cache"][1]).group(1)) // 1000
        for h in set(_hours(sim)) & set(_hours(prof)):
            self.assertGreaterEqual((_minute(prof) - _minute(sim)) * 60, budget_s, h)

    def test_revert_block_present(self) -> None:
        for s in ("schedule := '0,30 * * * *'", "schedule := '2 * * * *'", "schedule := '3 * * * *'",
                  "findings_similar_cache_refresh(20000, 200)", "findings_inspector_profile_cache_refresh(20000)"):
            self.assertIn(s, RAW)

    def test_lf(self) -> None:
        self.assertNotIn(b"\r\n", PATH.read_bytes())


if __name__ == "__main__":
    unittest.main()
