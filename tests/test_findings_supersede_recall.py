#!/usr/bin/env python3
"""[201 2026-12-23] 식약처 회수 옛 판 '대체됨' migration 의 정적 계약 — 네트워크·DB 없음.

동작 시험은 tests/sql/findings_supersede_recall.sql(격리 PostgreSQL, grm-raw-signal-versions-check.yml)이 한다.
여기서는 그 시험이 못 보는 계약만 본다:
  · 가산 전용 — 166 의 표·함수·제약을 다시 만들거나 바꾸지 않는다.
  · 기본은 미리보기(p_apply default false), 쓰기는 p_apply 분기 안에서만.
  · 공개 조건이 034 공개 게이트·166 과 같다. 사람 결정 칸은 쓰지 않는다.
  · anon·authenticated 를 명시해 revoke(Supabase 기본 권한) — 166 과 같은 모양.
  · CI 가 이 SQL 시험을 실제로 돌린다. 번호가 겹치지 않는다.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIG = ROOT / "web" / "migrations" / "201_findings_supersede_recall.sql"
SIG = "grm_findings_supersede_recall(jsonb, text, boolean)"


def _code(sql: str) -> str:
    """주석 줄을 뺀 본문."""
    return "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))


class SupersedeRecallMigrationTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.sql = MIG.read_text(encoding="utf-8")
        cls.code = _code(cls.sql)
        cls.body = cls.code.split("create or replace function public.grm_findings_supersede_recall", 1)[1].split("$$;", 1)[0]

    def test_number_is_unique(self):
        same = [p.name for p in (ROOT / "web" / "migrations").glob("201_*.sql")]
        self.assertEqual(same, [MIG.name])

    def test_additive_only(self):
        lowered = self.code.lower()
        for forbidden in ("alter table", "drop table", "drop function", "create table",
                          "drop constraint", "drop policy", "create policy",
                          "function public.grm_findings_supersede(", "function public.grm_findings_unsupersede("):
            self.assertNotIn(forbidden, lowered)

    def test_preview_is_default_and_writes_only_when_applied(self):
        self.assertIn("p_apply boolean default false", self.code)
        writes = [m.start() for m in re.finditer(r"insert into public\.findings_supersessions|update public\.findings set", self.body)]
        self.assertEqual(len(writes), 2)
        guard = self.body.rfind("if p_apply then", 0, writes[0])
        self.assertGreater(guard, 0)
        self.assertNotIn("end if;", self.body[guard:writes[0]])

    def test_public_condition_matches_034_gate(self):
        gate = (ROOT / "web" / "migrations" / "034_findings_hide_rejected.sql").read_text(encoding="utf-8")
        for frag in ("finding_text_ko <> ''", "finding_language = 'KO'", "scope_status = 'ok'", "review_status <> 'rejected'"):
            self.assertIn(frag, gate)
        for frag in ("f.scope_status = 'ok'", "f.review_status <> 'rejected'", "f.finding_text_ko <> ''", "f.finding_language = 'KO'"):
            self.assertIn(frag, self.body)

    def test_same_item_and_same_recall_checks_present(self):
        for col in ("ENTRPS", "PRDUCT", "ITEM_SEQ", "STD_CD", "RECALL_COMMAND_DATE"):
            self.assertIn(f"v_old_raw->>'{col}'", self.body)
            self.assertIn(f"v_new_raw->>'{col}'", self.body)
        self.assertIn("v_days > 3", self.body)
        self.assertIn("'recall-quality'", self.body)

    def test_lot_number_limit_is_surfaced_for_humans(self):
        """원천에 제조번호 칸이 없다 — 판정 결과에 두 판의 사유·날짜를 실어 사람이 같은 회수인지 본다."""
        self.assertIn("'lot_check', 'no_lot_field'", self.body)
        for col in ("RTRVL_RESN", "RECALL_COMMAND_DATE", "RTRVL_CMMND_DT"):
            self.assertIn(f"v_old_raw->>'{col}'", self.body)
            self.assertIn(f"v_new_raw->>'{col}'", self.body)

    def test_mutual_list_is_rejected_up_front(self):
        self.assertIn("v_by && v_targets", self.body)

    def test_never_writes_human_decision_columns(self):
        for col in ("review_status", "finding_text_ko", "translation_method"):
            self.assertNotRegex(self.body, rf"set\s+{col}\s*=")
        self.assertIn("update public.findings set scope_status = 'superseded'", self.body)

    def test_security_invoker_and_explicit_revokes(self):
        self.assertIn("security invoker", self.body)
        for role in ("public", "anon", "authenticated"):
            self.assertIn(f"revoke all on function public.{SIG} from {role};", self.code)
        self.assertIn(f"grant execute on function public.{SIG} to service_role;", self.code)
        self.assertNotRegex(self.code, rf"grant execute on function public\.{re.escape(SIG)} to [^;]*(anon|authenticated)")

    def test_undo_and_check_documented(self):
        self.assertIn("grm_findings_unsupersede", self.sql)
        self.assertIn(f"drop function public.{SIG.replace(', ', ', ')}", self.sql)
        self.assertIn("has_function_privilege('anon'", self.sql)

    def test_ci_runs_sql_contract(self):
        wf = (ROOT / ".github" / "workflows" / "grm-raw-signal-versions-check.yml").read_text(encoding="utf-8")
        self.assertIn("-f tests/sql/findings_supersede_recall.sql", wf)
        self.assertIn("'web/migrations/*findings_supersede_recall*'", wf)
        self.assertIn("'tests/sql/findings_supersede_recall.sql'", wf)
        sql_test = _code((ROOT / "tests" / "sql" / "findings_supersede_recall.sql").read_text(encoding="utf-8"))
        self.assertIn(r"\ir ../../web/migrations/201_findings_supersede_recall.sql", sql_test)
        self.assertIn("alter default privileges in schema public grant execute on functions to anon, authenticated", sql_test)


if __name__ == "__main__":
    unittest.main()
