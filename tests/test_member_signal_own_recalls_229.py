"""229 정적 검사 — 직접 해당하는 회수·처분과 sources[].kinds. 실행 검사는 tests/sql/member_signal_own_recalls.sql."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIG = ROOT / "web" / "migrations"
UP = (MIG / "229_member_signal_own_recalls.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "229_member_signal_own_recalls_down.sql").read_text(encoding="utf-8")
M224 = (MIG / "224_member_signal_list.sql").read_text(encoding="utf-8")


def body(sql: str) -> str:
    a = sql.index("create or replace function public.member_signal_list_for(")
    return sql[a:sql.index("$$;", a) + 3]


class Migration229(unittest.TestCase):
    def test_rollback_is_224_body_verbatim(self) -> None:
        self.assertEqual(body(DOWN), body(M224))

    def test_same_signature_and_closed_inner_function(self) -> None:
        self.assertIn("member_signal_list_for(p_user uuid, p_entp_key text default null)", UP)
        for sql in (UP, DOWN):
            self.assertIn("revoke all on function public.member_signal_list_for(uuid, text) "
                          "from public, anon, authenticated, service_role;", sql)
            self.assertNotRegex(sql, r"grant\s+execute")
        self.assertIn("security definer", body(UP))
        self.assertIn("set search_path = public", body(UP))

    def test_kinds_and_only_own_link_sources(self) -> None:
        b = body(UP)
        self.assertIn("'kinds', '[\"term\"]'::jsonb", b)
        self.assertIn("'kinds', '[\"own\"]'::jsonb", b)
        self.assertIn("where st.job = 'signal_link'", b)
        # 원문 본문(raw_json·row_json)은 옮기지 않는다
        self.assertNotIn("raw_json", b)
        self.assertNotIn("row_json", b)
        self.assertIn("r.source = 'MFDS' and r.source_kind in ('recall-quality', 'admin-action')", b)

    def test_no_other_company_or_same_ingredient_yet(self) -> None:
        b = body(UP)
        self.assertNotIn("mfds_signals_same_ingredient", b)
        self.assertIn("'ref', false", b)

    def test_https_only_url(self) -> None:
        self.assertIn("case when o.official_url ~ '^https://' then o.official_url end", body(UP))

    def test_sql_check_runs_229(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "grm-member-signal-sql-check.yml").read_text(encoding="utf-8")
        self.assertIn("tests/sql/member_signal_own_recalls.sql", wf)
        self.assertIn("web/migrations/229_member_signal_own_recalls.sql", wf)


if __name__ == "__main__":
    unittest.main()
