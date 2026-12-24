"""204 firm_mfds_timeline — 유효 GMP 적합판정을 업체 키로도 잇는다(이름 일치 OR 키 일치).

정적 계약만 본다(운영 적용 전 초안): certs 조건 한 곳만 바뀌고 나머지 본문은 되돌리기(= 적용 직전 운영 본문)와 같다.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UP = ROOT / "web" / "migrations" / "204_firm_mfds_cert_by_firm_key.sql"
DOWN = ROOT / "web" / "migrations" / "rollback" / "204_firm_mfds_cert_by_firm_key_down.sql"

OLD = """      from public.mfds_gmp_cert c
     where c.valid_until >= current_date
       and public.grm_firm_event_key(c.firm_name) in (select ek from names)
  )"""
NEW = """      from public.mfds_gmp_cert c, k
     where c.valid_until >= current_date
       and (public.grm_firm_event_key(c.firm_name) in (select ek from names)
            or (k.key <> '' and c.firm_key = any(public.grm_firm_group_keys(k.key))))
  )"""


def _fn(sql: str) -> str:
    return sql[sql.index("create or replace function public.firm_mfds_timeline"):sql.index("$$;") + 3]


class FirmMfdsCertByKey204Test(unittest.TestCase):
    def setUp(self):
        self.up = UP.read_text(encoding="utf-8")
        self.down = DOWN.read_text(encoding="utf-8")

    def test_only_cert_condition_widened(self):
        self.assertEqual(_fn(self.up).count(NEW), 1)
        self.assertEqual(_fn(self.down).count(OLD), 1)
        self.assertEqual(_fn(self.up).replace(NEW, OLD), _fn(self.down))

    def test_or_keeps_name_match(self):
        # 이름 일치가 OR 의 한쪽으로 남아야 지금 나오는 적합판정이 빠지지 않는다.
        self.assertIn("public.grm_firm_event_key(c.firm_name) in (select ek from names)\n            or", self.up)
        self.assertIn("c.valid_until >= current_date", _fn(self.up))

    def test_contract_and_grants_unchanged(self):
        fn = _fn(self.up)
        for s in ("returns jsonb", "security definer", "set search_path = public", "'certs'", "'events'",
                  "'address', nullif(btrim(c.factory_addr), '')", "order by c.valid_until desc"):
            self.assertIn(s, fn)
        self.assertNotIn("bizrno", fn.lower())
        self.assertNotRegex(self.up.lower(), r"\b(revoke|grant)\b")

    def test_rollback_one_transaction(self):
        self.assertIn("begin;", self.down)
        self.assertTrue(self.down.rstrip().endswith("commit;"))


if __name__ == "__main__":
    unittest.main()
