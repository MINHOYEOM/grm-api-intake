#!/usr/bin/env python3
"""217 경고서한 FEI 읽기 규칙 — 정적 계약. 동작 시험은 tests/sql/wl_fei_recipient_rule.sql(격리 PostgreSQL)이 한다."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIG = ROOT / "web" / "migrations"
UP = (MIG / "217_wl_fei_recipient_rule.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "217_wl_fei_recipient_rule_down.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return re.sub(r"\s+", " ", "\n".join(line.split("--")[0] for line in sql.splitlines()))


class Migration217(unittest.TestCase):
    def test_daily_entry_is_the_same_function(self):
        """매일 연결이 부르는 이름·인자·반환형을 그대로 둔다 — 진입점은 다시 만들지 않는다."""
        code = _code(UP)
        self.assertIn("create or replace function public.grm_backfill_wl_fei_since(p_since timestamptz) returns integer", code)
        self.assertNotIn("function public.grm_link_new_findings", code)

    def test_letters_whose_body_changed_are_read_again(self):
        self.assertIn("public.raw_signal_versions v where v.raw_signal_id = t.raw_signal_id and v.valid_to >= p_since", _code(UP))

    def test_only_empty_warning_letter_rows_are_written(self):
        code = _code(UP)
        self.assertEqual(code.count("update public.findings"), 1)
        self.assertIn("and f.source = 'FDA Warning Letter' and f.fei is null returning", code)

    def test_applying_the_file_does_not_fill_rows(self):
        """채우기는 승인 뒤 따로 1회 — 파일 적용만으로 행이 바뀌지 않는다."""
        self.assertNotRegex(_code(UP), r"(select|perform) public\.grm_backfill_wl_fei(_since)?\(")

    def test_rollback_restores_112(self):
        s112 = _code((MIG / "112_wl_fei_backfill_narrow.sql").read_text(encoding="utf-8")).strip()
        self.assertIn(s112, _code(DOWN))
        made = set(re.findall(r"create or replace function public\.(\w+)\(", _code(UP))) - {"grm_backfill_wl_fei_since"}
        self.assertEqual(made, set(re.findall(r"drop function if exists public\.(\w+)\(", _code(DOWN))))

    def test_sql_test_runs_in_ci(self):
        wf = (ROOT / ".github" / "workflows" / "grm-raw-signal-versions-check.yml").read_text(encoding="utf-8")
        for needle in ("-f tests/sql/wl_fei_recipient_rule.sql", "'web/migrations/*wl_fei*'",
                       "'web/migrations/rollback/*wl_fei*'", "'tests/sql/wl_fei_recipient_rule.sql'"):
            self.assertIn(needle, wf)


if __name__ == "__main__":
    unittest.main()
