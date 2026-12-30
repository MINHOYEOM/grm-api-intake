"""235 정적 검사 — 다른 회사 사례 + 마약류·임상시험 회사 단위. 실행 검사는 tests/sql/member_signal_cases.sql."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

MIG = Path(__file__).resolve().parents[1] / "web" / "migrations"
UP = (MIG / "235_member_signal_other_firm_cases.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "235_member_signal_other_firm_cases_down.sql").read_text(encoding="utf-8")
BASE = (MIG / "233_mfds_ko_original_text.sql").read_text(encoding="utf-8")


def fn(sql: str, name: str) -> str:
    a = sql.index(f"create or replace function public.{name}(")
    return sql[a:sql.index("$$;", a) + 3]


class Migration235(unittest.TestCase):
    def test_rollback_is_233_verbatim(self) -> None:
        self.assertEqual(fn(DOWN, "member_signal_list_for"), fn(BASE, "member_signal_list_for"))
        self.assertIn("drop function if exists public.mfds_item_form(text, text);", DOWN)

    def test_only_additive(self) -> None:
        code = re.sub(r"--[^\n]*", "", UP)
        self.assertEqual(re.findall(r"create or replace function public\.(\w+)", code), ["mfds_item_form", "member_signal_list_for"])
        self.assertNotRegex(code.lower(), r"\b(drop|delete|truncate|insert|update|alter)\b")
        # 받는 값·돌려주는 형·보안 설정은 233 그대로
        head = lambda s: s[:s.index("as $$")]
        self.assertEqual(head(fn(UP, "member_signal_list_for")), head(fn(BASE, "member_signal_list_for")))

    def test_form_function_is_private(self) -> None:
        self.assertIn("revoke all on function public.mfds_item_form(text, text) from public, anon, authenticated;", UP)
        self.assertIn("immutable", fn(UP, "mfds_item_form"))

    def test_cases_are_screen_only(self) -> None:
        body = fn(UP, "member_signal_list_for")
        self.assertIn("'kind_code', 'case'", body)
        self.assertIn("'match', jsonb_build_object('case_seqs', g.seqs)", body)
        self.assertNotIn("'seqs', g.seqs", body)   # 225·236 은 match.seqs·check_seqs 만 읽는다
        self.assertIn("sc.source_kind = 'recall-quality'", body)
        self.assertIn("- 365", body)
        self.assertIn("not exists (select 1 from own_all a where a.raw_signal_id = r.raw_signal_id)", body)
        self.assertIn("m.codes @> c.codes and m.codes <@ c.codes", body)

    def test_clinical_and_narcotic_are_company_wide(self) -> None:
        self.assertIn("array['firm', 'gmp_cert', 'dosage_form', 'clinical', 'narcotic']", fn(UP, "member_signal_list_for"))


if __name__ == "__main__":
    unittest.main()
