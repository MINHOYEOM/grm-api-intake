"""231 통합 검색 함수(web/migrations/231_search_term_rows.sql) — 공개 조건과 되돌리기 자료를 지킨다."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

MIG = Path(__file__).resolve().parents[1] / "web" / "migrations"
UP = (MIG / "231_search_term_rows.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "231_search_term_rows_down.sql").read_text(encoding="utf-8")


class SearchTermRowsTests(unittest.TestCase):
    def test_same_public_conditions_as_the_table_policy(self) -> None:
        """security definer 라 표의 공개 정책이 걸리지 않는다 — 세 조건이 함수 안에 있어야 한다."""
        self.assertIn("f.scope_status = 'ok' and f.review_status <> 'rejected' and (f.finding_text_ko <> '' or f.finding_language = 'KO')", UP)

    def test_visitor_text_is_quoted(self) -> None:
        """방문자가 보낸 정규식·조항은 모두 %L 로 묶여 들어간다."""
        for line in re.findall(r"format\('[^\n]*", UP):
            self.assertNotRegex(line, r"%s'?, ?(?:ko_|en_|ks)")
        self.assertRegex(UP, r"revoke all on table public\.search_term_cache from public, anon, authenticated")
        self.assertRegex(UP, r"revoke all on table public\.search_data_change from public, anon, authenticated")

    def test_version_is_read_before_the_answer_is_computed(self) -> None:
        """겹치는 접속의 시험은 tests/sql/search_term_rows_two_sessions.sh. 여기서는 순서만 지킨다."""
        body = UP[UP.index("function public.search_term_rows("):]
        self.assertLess(body.index("into ver"), body.index("execute format("))
        self.assertLess(body.index("execute format("), body.index("search_term_cache_put(ck, ver, out_)"))
        self.assertNotIn("delete from public.search_term_cache;", UP)

    def test_rollback_puts_back_every_deleted_link(self) -> None:
        rows = re.findall(r"\('(finding-[0-9a-f]+)', '([a-z-]+)', '([^']+)', ", DOWN)
        self.assertEqual(len(rows), 55)
        for _f, term, surface in rows:
            self.assertIn(f"('{term}', '{surface.lower()}')", UP)


if __name__ == "__main__":
    unittest.main()
