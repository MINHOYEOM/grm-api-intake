"""204 findings_firm_profile — 검토에서 뺀 지적(rejected)을 세지 않는다.

정적 계약만 본다(운영 적용 전 초안): 모든 블록이 공개 조건의 review_status 를 거르고, 그 밖의 본문은
되돌리기 파일(= 적용 직전 운영 정의)과 한 글자도 다르지 않다.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UP = ROOT / "web" / "migrations" / "204_firm_profile_public_rows_only.sql"
DOWN = ROOT / "web" / "migrations" / "rollback" / "204_firm_profile_public_rows_only_down.sql"
CLAUSE = " and review_status <> 'rejected'"


def _body(sql: str) -> str:
    return sql[sql.index("CREATE OR REPLACE FUNCTION"):sql.index("$function$;") + len("$function$;")]


class FirmProfilePublicRows204Test(unittest.TestCase):
    def setUp(self):
        self.up = UP.read_text(encoding="utf-8")
        self.down = DOWN.read_text(encoding="utf-8")

    def test_every_block_filters_rejected(self):
        body = _body(self.up)
        n_scope = len(re.findall(r"scope_status = 'ok'", body))
        self.assertEqual(n_scope, 11)
        self.assertEqual(body.count("scope_status = 'ok'" + CLAUSE), n_scope)

    def test_only_the_filter_differs_from_rollback(self):
        self.assertEqual(_body(self.up).replace(CLAUSE, ""), _body(self.down))
        self.assertNotIn("review_status", _body(self.down))

    def test_contract_unchanged(self):
        body = _body(self.up)
        self.assertIn("public.findings_firm_profile(p_firm_key text)", body)
        self.assertIn("RETURNS jsonb", body)
        self.assertIn("SECURITY DEFINER", body)
        self.assertIn("SET search_path TO 'public'", body)
        for key in ("'display_name'", "'totals'", "'by_category'", "'repeats'", "'by_year'", "'by_source'",
                    "'documents'", "'public_obs_cnt'", "limit 100"):
            self.assertIn(key, body)
        # create or replace 는 권한을 그대로 둔다 — revoke/grant 를 새로 걸지 않는다.
        self.assertNotRegex(self.up.lower(), r"\b(revoke|grant)\b")

    def test_rollback_is_one_transaction(self):
        self.assertIn("begin;", self.down)
        self.assertTrue(self.down.rstrip().endswith("commit;"))


if __name__ == "__main__":
    unittest.main()
