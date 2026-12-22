"""197 유사 사례 캐시 갱신 쪼개기 — 회차 시각·예산·제한 시간과 '162 본문 + 멈춤 조건' 계약.

깨지는 모양: 수집 창이나 다른 예약 작업과 같은 분에 시작 · 제한 시간이 예산보다 짧음 · 하루 예산이 줄어 캐시가 더 낡음 ·
멈춤 조건이 빠짐 · 162 의 정리·저장 규칙이 바뀜. 실제 동작은 tests/sql/similar_cache_split.sql 이 CI 에서 확인한다.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIG = ROOT / "web" / "migrations"
RAW = (MIG / "197_similar_cache_split.sql").read_text(encoding="utf-8")
SIG = "create or replace function public.findings_similar_cache_refresh("


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.lstrip().startswith("--"))


def _fn(sql: str) -> list[str]:
    code = _code(sql)
    start = code.index(SIG)
    return [l.strip() for l in code[start:code.index("$$;", start)].splitlines() if l.strip()]


CODE = _code(RAW)
MINUTES, HOURS = ([int(x) for x in part.split(",")]
                  for part in re.search(r"schedule := '([\d,]+) ([\d,]+) \* \* \*'", CODE).groups())
TIMEOUT_S = int(re.search(r"statement_timeout = '(\d+)s'", CODE).group(1))
BUDGET_MS = int(re.search(r"similar_cache_refresh\((\d+), 200\)", CODE).group(1))


class SimilarCacheSplit197(unittest.TestCase):
    def test_short_runs_same_daily_budget(self) -> None:
        self.assertLessEqual(BUDGET_MS, 30000)
        self.assertGreaterEqual(BUDGET_MS * len(MINUTES) * len(HOURS), 900000)  # 187 의 하루 900초 이상
        self.assertGreaterEqual(TIMEOUT_S * 1000, BUDGET_MS + 60000)  # 한 행 최대 35초 + 대상 계산
        gaps = [b - a for a, b in zip(MINUTES, MINUTES[1:] + [MINUTES[0] + 60])]
        self.assertGreater(min(gaps) * 60, TIMEOUT_S)  # 회차가 겹치지 않는다

    def test_night_only_and_off_the_intake_window(self) -> None:
        for h in HOURS:
            self.assertTrue(15 <= h <= 22 and h not in (17, 18, 19), h)

    def test_does_not_start_with_other_jobs(self) -> None:
        for m in (1, 31, 4, 32, 10, 11, 20, 30, 50):  # hot·상태 표본·프로필(10~11분)·업체 이벤트·국가·표준 사전
            self.assertNotIn(m, MINUTES)

    def test_body_is_162_plus_stops(self) -> None:
        old = _fn((MIG / "162_findings_similar_cache_prune_off_target.sql").read_text(encoding="utf-8"))
        new = _fn(RAW)
        changed = {"exit when clock_timestamp() - t_start > budget;",  # 멈춘 이유를 남기도록 if 로 풀었다
                   "select t.finding_id",                              # 지난 계산 시간을 함께 읽는다
                   "'pruned_off_target', n_off,"}                      # 반환 키 하나 추가
        it = iter(new)
        for line in old:
            if line not in changed:
                self.assertTrue(any(line == n for n in it), line)
        self.assertEqual(sum("grm_db_slow_sessions() >= 3" in l for l in new), 2)
        self.assertIn("if v_ms > greatest(15000, 3 * coalesce(r.prev_ms, 12000)) then", new)

    def test_snapshot_is_cleared_and_clients_revoked(self) -> None:
        self.assertIn("perform pg_stat_clear_snapshot();", CODE)
        for sig in ("grm_db_slow_sessions(integer)", "findings_similar_cache_refresh(integer, integer)"):
            self.assertIn(f"revoke execute on function public.{sig} from public, anon, authenticated;", CODE)
        self.assertNotIn("grant ", CODE.lower())


if __name__ == "__main__":
    unittest.main()
