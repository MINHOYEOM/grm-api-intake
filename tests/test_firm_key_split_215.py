#!/usr/bin/env python3
"""이름만 같은 다른 회사 나누기(215) — SQL·파이썬 규칙 일치, 나누지 않는 곳, 관심 업체 알림."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))

import grm_findings as gf  # noqa: E402
import render  # noqa: E402
from watchlist_notify_service import build_user_firm_matches  # noqa: E402

SQL = (ROOT / "web/migrations/215_firm_key_split.sql").read_text(encoding="utf-8")
DOWN = (ROOT / "web/migrations/rollback/215_firm_key_split_down.sql").read_text(encoding="utf-8")


class FirmKeySplitTest(unittest.TestCase):
    def test_sql_rules_equal_python_rules(self):
        sql = []
        for base, cond, new in re.findall(r"when b\.k = '([^']+)' and (.+?)\n\s+then '([^']+)'", SQL):
            country = re.search(r"b\.country = '([^']+)'", cond)
            sql.append((base, re.search(r"b\.fei = '(\d+)'", cond).group(1), country.group(1) if country else "", new))
        self.assertEqual(sql, [s[:4] for s in gf.FIRM_KEY_SPLITS])
        for s in gf.FIRM_KEY_SPLITS:
            self.assertIn(f"('{s[0]}', '{s[3]}'", re.sub(r"\s+", " ", SQL))   # 관심 업체 이어 주기
            self.assertIn(f"('{s[3]}', '{s[0]}')", DOWN)

    def test_split_only_the_other_company(self):
        f = gf.split_firm_key
        self.assertEqual(f("delta pharma", "3003264747"), "delta pharma (canada)")
        self.assertEqual(f("delta pharma", "", "Canada"), "delta pharma (canada)")
        self.assertEqual(f("delta pharma", "3004034796", "United States"), "delta pharma")
        self.assertEqual(f("delta pharma"), "delta pharma")
        self.assertEqual(f("custom compounding center", "3009855773"), "custom compounding center (los alamitos)")
        self.assertEqual(f("custom compounding center", "3002401385"), "custom compounding center")
        self.assertEqual(f("plz", "3001956890", "Canada"), "plz")   # 같은 그룹의 다른 공장은 나누지 않는다

    def test_new_keys_are_stable_and_not_aliases(self):
        for _base, _fei, _country, new, _place in gf.FIRM_KEY_SPLITS:
            self.assertEqual(gf.normalize_firm_name(new), new)
            self.assertEqual(gf.canonical_firm_key(new), new)
        self.assertEqual(gf.canonical_firm_key("the wellness pharmacy"), "the wellness pharmacy")

    def test_card_and_page(self):
        card = {"facts": [{"label": "제조소/업체", "value": "Delta Pharma Inc. · FEI 3003264747"}]}
        self.assertEqual(render._firm_key_for_card(card), "delta pharma (canada)")
        row = {"published_date": "2024-04-03", "document_id": "x", "slug": "x", "firm_name": "Delta Pharma Inc.", "agency": "HC"}
        self.assertEqual(render.firm_page_view("delta pharma (canada)", "s", [row])["name"], "Delta Pharma Inc. (Dorval, Canada)")
        self.assertEqual(render.firm_page_view("delta pharma", "s", [row])["name"], "Delta Pharma Inc.")

    def test_registered_user_keeps_both_alerts(self):
        found = [{"finding_id": "a", "firm_key": "delta pharma", "published_date": "2026-12-01"},
                 {"finding_id": "b", "firm_key": "delta pharma (canada)", "published_date": "2026-12-02"}]
        old = [{"user_id": "u", "firm_key": "delta pharma"}]
        self.assertEqual(sorted(build_user_firm_matches(old, found)["u"]), ["delta pharma"])
        after = old + [{"user_id": "u", "firm_key": "delta pharma (canada)"}]
        self.assertEqual(sorted(build_user_firm_matches(after, found)["u"]), ["delta pharma", "delta pharma (canada)"])


if __name__ == "__main__":
    unittest.main()
