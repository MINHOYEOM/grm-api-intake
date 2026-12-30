"""233 정적 검사 — 국문 칸이 빈 식약처 공개 글. 실행 검사는 tests/sql/mfds_ko_original_text.sql."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

MIG = Path(__file__).resolve().parents[1] / "web" / "migrations"
UP = (MIG / "233_mfds_ko_original_text.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "233_mfds_ko_original_text_down.sql").read_text(encoding="utf-8")
SOURCES = {
    "firm_mfds_timeline": (MIG / "205_firm_mfds_cert_by_firm_key.sql").read_text(encoding="utf-8"),
    "member_signal_list_for": (MIG / "227_member_signal_own_recalls.sql").read_text(encoding="utf-8"),
}


def fn(sql: str, name: str) -> str:
    a = sql.index(f"create or replace function public.{name}(")
    return sql[a:sql.index("$$;", a) + 3]


class Migration233(unittest.TestCase):
    def test_rollback_is_the_previous_text_verbatim(self) -> None:
        for name, src in SOURCES.items():
            self.assertEqual(fn(DOWN, name), fn(src, name), name)

    def test_only_create_or_replace(self) -> None:
        for sql in (UP, DOWN):
            code = re.sub(r"--[^\n]*", "", sql)
            self.assertEqual(re.findall(r"create or replace function public\.(\w+)", code), list(SOURCES))
            self.assertNotRegex(code.lower(), r"\b(drop|delete|truncate|insert|update|alter|grant|revoke)\b")

    def test_only_the_text_expression_changes(self) -> None:
        changed = {}
        for name, src in SOURCES.items():
            old, new = fn(src, name).splitlines(), fn(UP, name).splitlines()
            changed[name] = [x.strip() for x in old if x not in new]
            self.assertEqual(fn(UP, name).count("when f.finding_language = 'KO' then nullif(f.finding_text, '') end"), 1, name)
        self.assertEqual({k: len(v) for k, v in changed.items()}, {"firm_mfds_timeline": 1, "member_signal_list_for": 2})
        self.assertTrue(all("finding_text_ko" in x for v in changed.values() for x in v))


if __name__ == "__main__":
    unittest.main()
