"""198 유사 사례 계산은 본문을 늦게 붙이고, 199 는 운영 측정의 제한 시간만 바꾼다.

답이 옛 식과 같은지는 tests/sql/similar_compute_late_text.sql 이 CI 에서 확인한다.
"""
from __future__ import annotations

import unittest
from pathlib import Path

MIG = Path(__file__).resolve().parents[1] / "web" / "migrations"


def _code(name: str) -> str:
    raw = (MIG / name).read_text(encoding="utf-8")
    return "\n".join(l for l in raw.splitlines() if not l.lstrip().startswith("--"))


class SimilarCompute198(unittest.TestCase):
    def setUp(self) -> None:
        self.code = _code("198_similar_compute_late_text.sql")

    def test_only_replaces_the_compute_function(self) -> None:
        self.assertEqual(self.code.count("create or replace function"), 1)
        self.assertIn("function public.findings_similar_to_compute(\n  p_finding_id text,\n  p_limit int default 5", self.code)
        self.assertIn("stable\nsecurity definer\nset search_path = public, extensions", self.code)
        for word in ("drop ", "grant ", "revoke ", "alter ", "cron."):
            self.assertNotIn(word, self.code.lower())

    def test_matches_carries_no_long_text(self) -> None:
        body = self.code[self.code.index("matches as ("):self.code.index("groups as (")]
        self.assertNotIn("search_text", body)
        self.assertNotIn("firm_name", body)
        self.assertIn("join public.findings f on f.finding_id = p.finding_id", self.code)


class OpsMeasure199(unittest.TestCase):
    def test_changes_only_one_job_command(self) -> None:
        code = _code("199_ops_measure_timeout.sql")
        self.assertEqual(code.count("cron.alter_job"), 1)
        self.assertIn("set statement_timeout = '20s'; select public.ops_measure_all()", code)
        self.assertNotIn("active", code)
        self.assertNotIn("schedule :=", code)
        self.assertNotIn("grm-findings-similar-cache", code)


if __name__ == "__main__":
    unittest.main()
