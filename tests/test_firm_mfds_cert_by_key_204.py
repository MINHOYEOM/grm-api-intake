"""204 firm_mfds_timeline — 적합판정(certs): 업체 키로도 잇기 · 최신 완전 스냅샷에서 본 것만 · 같은 줄은 하나로 · firm_name.

정적 계약(운영 적용 전 초안). 바뀌는 곳은 certs 묶음과 반환 객체의 'firm_name' 한 줄뿐이고, 그 앞(k·docs·ev·names)과
events 는 되돌리기(= 적용 직전 운영 본문)와 글자까지 같다. 거름 논리(안전판 포함)는 같은 식을 VALUES 표본에 돌려
확인했다(2026-12-24: 스냅샷 없음 → 전부, 스냅샷 날 이후 본 행 0 → 전부, 정상 → 그날 이후 본 행만).
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UP = ROOT / "web" / "migrations" / "204_firm_mfds_cert_by_firm_key.sql"
DOWN = ROOT / "web" / "migrations" / "rollback" / "204_firm_mfds_cert_by_firm_key_down.sql"

OLD_CERTS = """  certs as (
    select c.valid_until, c.product_kind, c.dosage_group, c.factory_addr
      from public.mfds_gmp_cert c
     where c.valid_until >= current_date
       and public.grm_firm_event_key(c.firm_name) in (select ek from names)
  )
"""
FIRM_NAME_LINE = ",\n               'firm_name', nullif(btrim(c.firm_name), '')"


def _fn(sql: str) -> str:
    return sql[sql.index("create or replace function public.firm_mfds_timeline"):sql.index("$$;") + 3]


def _certs_block(fn: str) -> str:
    return fn[fn.index("  snap as ("):fn.index("  select jsonb_build_object(")]


class FirmMfdsCertByKey204Test(unittest.TestCase):
    def setUp(self):
        self.up = _fn(UP.read_text(encoding="utf-8"))
        self.down = _fn(DOWN.read_text(encoding="utf-8"))

    def test_everything_but_certs_and_firm_name_is_unchanged(self):
        self.assertEqual(self.down.count(OLD_CERTS), 1)
        self.assertEqual(self.up.count(FIRM_NAME_LINE), 1)
        rebuilt = self.up.replace(_certs_block(self.up), OLD_CERTS).replace(FIRM_NAME_LINE, "")
        self.assertEqual(rebuilt, self.down)

    def test_link_by_name_or_firm_key(self):
        b = _certs_block(self.up)
        self.assertIn("  gkeys as materialized (", b)
        self.assertIn("select case when k.key <> '' then public.grm_firm_group_keys(k.key) else '{}'::text[] end as g", b)
        self.assertIn("public.grm_firm_event_key(c.firm_name) in (select ek from names)\n"
                      "            or c.firm_key = any(gkeys.g))", b)
        self.assertIn("c.valid_until >= current_date", b)

    def test_latest_complete_snapshot_with_safety_valve(self):
        b = _certs_block(self.up)
        self.assertIn("select max(s.snapshot_on) as d from public.mfds_gmp_cert_snapshot s where s.complete", b)
        # 안전판: 완전한 스냅샷이 없거나, 그날 이후 본 행이 표 전체에 0 → 거름을 끈다(통째로 사라지지 않게).
        self.assertIn("(snap.d is not null and exists (\n"
                      "              select 1 from public.mfds_gmp_cert c2 where c2.last_seen_on >= snap.d)) as ok", b)
        self.assertIn("and (not fresh.ok or c.last_seen_on >= fresh.d)", b)

    def test_same_visible_line_collapses_with_identity(self):
        b = _certs_block(self.up)
        self.assertIn("coalesce(nullif(btrim(c.bizrno), ''), 'n:' || public.grm_firm_event_key(c.firm_name)) as ident",
                      b)
        self.assertIn("select distinct on (h.ident, h.valid_until, h.product_kind, h.dosage_group, h.factory_addr)", b)
        # 대표 행 = 가장 최근에 본 행(이름 변경 뒤 이름이 남는다).
        self.assertIn("h.last_seen_on desc, h.first_seen_on desc, h.cert_id", b)

    def test_business_number_never_returned(self):
        out = self.up[self.up.index("  select jsonb_build_object("):]
        self.assertNotIn("bizrno", out)
        self.assertNotIn("ident", out)
        cols = re.search(r"select distinct on \([^)]*\)\n\s+(.*?)\n", self.up).group(1)
        self.assertNotIn("bizrno", cols)
        self.assertNotIn("ident", cols)

    def test_contract_and_grants_unchanged(self):
        for s in ("returns jsonb", "security definer", "set search_path = public", "'certs'", "'events'",
                  "'address', nullif(btrim(c.factory_addr), '')", "order by c.valid_until desc"):
            self.assertIn(s, self.up)
        sql = UP.read_text(encoding="utf-8").lower()
        self.assertIsNone(re.search(r"(^|\n)\s*(revoke|grant)\s", sql))

    def test_rollback_one_transaction(self):
        down = DOWN.read_text(encoding="utf-8")
        self.assertIn("begin;", down)
        self.assertTrue(down.rstrip().endswith("commit;"))


if __name__ == "__main__":
    unittest.main()
