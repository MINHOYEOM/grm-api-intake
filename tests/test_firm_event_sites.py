#!/usr/bin/env python3
"""204 — 수입경보 공장별 등재 줄. 다른 갈래는 192 와 같아야 한다. 오프라인."""

from __future__ import annotations

import unittest
from pathlib import Path

_MIG = Path(__file__).resolve().parent.parent / "web" / "migrations"


def _view(name: str) -> list[str]:
    sql = (_MIG / name).read_text(encoding="utf-8")
    start = sql.index("create or replace view public.firm_event_source_v as")
    return sql[start:sql.index(";\n", start)].split("UNION ALL\n SELECT (")


class FirmEventSites(unittest.TestCase):
    def setUp(self):
        self.old = _view("192_country_doctype_axes.sql")
        self.new = _view("204_firm_event_import_alert_sites.sql")

    def test_only_the_import_alert_branch_changed(self):
        self.assertEqual(len(self.old), len(self.new))
        changed = [i for i, (a, b) in enumerate(zip(self.old, self.new)) if a != b]
        self.assertEqual(len(changed), 1)
        self.assertIn("import_alert_listing", self.old[changed[0]])

    def test_first_listing_keeps_its_id_and_later_dates_get_their_own(self):
        branch = next(b for b in self.new if "import_alert_listing" in b)
        self.assertIn("SELECT ''::text AS id_suffix, COALESCE(a.firm_published, a.first_seen) AS event_date", branch)
        self.assertIn("SELECT ('|'::text || (e.v ->> 'published'))", branch)
        self.assertIn("jsonb_typeof(e.v) = 'object'", branch)


if __name__ == "__main__":
    unittest.main()
