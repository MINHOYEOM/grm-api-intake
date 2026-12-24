#!/usr/bin/env python3
"""[12-24] 한 대 한 교체 점검 — 옛 행에 있고 새 행에 빈 칸이 있으면 멈춘다."""
from __future__ import annotations

import unittest

import raw_body_followup as rbf

OLD = {"finding_id": "finding-old", "detail_text": "d", "detail_text_ko": "디", "fei": "300", "inspector_names": ["A B"]}
NEW_EMPTY = {"finding_id": "finding-new", "detail_text": "", "detail_text_ko": None, "fei": "", "inspector_names": []}
NEW_FULL = dict(OLD, finding_id="finding-new")


def fake(tables):
    def get(base, key, table, select, col, ids):
        return [r for r in tables.get(table, []) if r.get(col) in ids]
    return get


class CarryoverTest(unittest.TestCase):
    def test_empty_new_row_is_all_gaps(self):
        g = rbf.carryover_gaps(OLD, NEW_EMPTY, {"finding_clause": 2, "finding_product": 1}, {})
        self.assertEqual(g, ["detail_text", "detail_text_ko", "fei", "inspector_names",
                             "finding_clause(2→0)", "finding_product(1→0)"])

    def test_full_new_row_has_no_gap_and_old_empty_cells_are_ignored(self):
        self.assertEqual(rbf.carryover_gaps(OLD, NEW_FULL, {"finding_clause": 2}, {"finding_clause": 1}), [])
        old_blank = dict(OLD, fei="", detail_text="")
        self.assertEqual(rbf.carryover_gaps(old_blank, NEW_FULL, {}, {}), [])

    def test_report_stops_on_gap_and_fails_closed_on_read_error(self):
        t = {"findings": [OLD, NEW_EMPTY], "finding_clause": [{"finding_id": "finding-old"}]}
        rep, md = rbf.carryover_report("https://x", "k", [("finding-old", "finding-new")], get_rows=fake(t))
        self.assertTrue(rep[0]["gaps"])
        self.assertIn("멈춤", md)
        t2 = {"findings": [OLD, NEW_FULL], "finding_clause": [{"finding_id": "finding-old"}, {"finding_id": "finding-new"}]}
        rep2, md2 = rbf.carryover_report("https://x", "k", [("finding-old", "finding-new")], get_rows=fake(t2))
        self.assertEqual(rep2[0]["gaps"], [])
        self.assertIn("따라옴", md2)
        with self.assertRaises(RuntimeError):
            rbf.carryover_report("https://x", "k", [("finding-old", "finding-new")], get_rows=lambda *a: None)

    def test_missing_row_stops(self):
        rep, _ = rbf.carryover_report("https://x", "k", [("finding-old", "finding-new")],
                                      get_rows=fake({"findings": [OLD]}))
        self.assertTrue(rep[0]["missing"])

    def test_pair_parsing(self):
        self.assertEqual(rbf.parse_carryover_pairs("finding-a=finding-b, finding-c=finding-d"),
                         [("finding-a", "finding-b"), ("finding-c", "finding-d")])
        with self.assertRaises(ValueError):
            rbf.parse_carryover_pairs("finding-a")


if __name__ == "__main__":
    unittest.main()
