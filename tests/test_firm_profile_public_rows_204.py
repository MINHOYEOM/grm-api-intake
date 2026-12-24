"""204 업체 건수 함수 넷(profile·counts·search·stats) — 검토에서 뺀 지적(rejected)을 세지 않는다.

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
FUNCS = ("findings_firm_profile", "findings_firm_counts", "findings_firm_search", "findings_firm_stats")
SCOPE = re.compile(r"\b((?:\w+\.)?)scope_status = 'ok'")


def _bodies(sql: str) -> dict[str, str]:
    return {m.group(1): m.group(0) for m in
            re.finditer(r"CREATE OR REPLACE FUNCTION public\.(\w+)\(.*?\$function\$;", sql, re.S)}


def _strip(body: str) -> str:
    return re.sub(r" and (?:\w+\.)?review_status <> 'rejected'", "", body)


class FirmProfilePublicRows204Test(unittest.TestCase):
    def setUp(self):
        self.up = UP.read_text(encoding="utf-8")
        self.down = DOWN.read_text(encoding="utf-8")

    def test_same_four_functions_both_ways(self):
        self.assertEqual(sorted(_bodies(self.up)), sorted(FUNCS))
        self.assertEqual(sorted(_bodies(self.down)), sorted(FUNCS))

    def test_every_block_filters_rejected(self):
        want = {"findings_firm_profile": 11, "findings_firm_counts": 1, "findings_firm_search": 4,
                "findings_firm_stats": 7}
        for name, body in _bodies(self.up).items():
            hits = SCOPE.findall(body)
            self.assertEqual(len(hits), want[name], name)
            for alias in hits:
                self.assertIn(f"{alias}scope_status = 'ok' and {alias}review_status <> 'rejected'", body, name)
            self.assertEqual(body.count("review_status <> 'rejected'"), want[name], name)

    def test_only_the_filter_differs_from_rollback(self):
        up, down = _bodies(self.up), _bodies(self.down)
        for name in FUNCS:
            self.assertEqual(_strip(up[name]), down[name], name)
            self.assertNotIn("review_status", down[name], name)

    def test_contract_unchanged(self):
        body = _bodies(self.up)["findings_firm_profile"]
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
