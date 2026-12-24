"""[211 2026-12-24] 483 뒤의 경고서한 — 받는 회사 이름이 달라도 같은 실사면 업체 화면에 잇는다.

SQL 동작은 tests/sql/firm_event_wl_link.sql 이 빈 PostgreSQL 에서 돌려 본다. 여기서는 firm.js 를 node 로 돌리고 migration 경계를 본다.
"""
from __future__ import annotations

import json
import re
import shutil
import unittest

from tests import test_firm_history_1223 as hist

MIG = hist.WEB / "migrations"
SQL = (MIG / "211_firm_event_wl_link.sql").read_text(encoding="utf-8")
DOWN = (MIG / "rollback" / "211_firm_event_wl_link_down.sql").read_text(encoding="utf-8")
OLD = (MIG / "202_firm_event_timeline.sql").read_text(encoding="utf-8")


def timeline(sql):
    body = sql[sql.index("create or replace function public.firm_event_timeline("):]
    return body[:body.index("\n$$;")]


def code(sql):
    return re.sub(r"--[^\n]*", "", sql)


def linked(doc=True):
    ev = json.loads(json.dumps(hist.EVENTS))
    e = next(x for x in ev["events"] if x["kind"] == "fda_warning_letter")
    e.update(source_ref="rawsig-new", event_id="fdawl|rawsig-new", site={"name": "Viatris, Inc."})
    if doc:
        e["doc"] = {"raw_signal_id": "rawsig-new", "published_date": "2026-06-23", "source": "FDA Warning Letter",
                    "obs_cnt": 3, "public_obs_cnt": 3}
    return ev


@unittest.skipUnless(shutil.which("node"), "Node.js is required to run firm.js")
class LinkedLetterScreenTest(hist.FirmHistoryRenderTest):
    # 물려받은 시험은 원래 파일에서 돈다 — 여기서는 도구만 쓴다.
    for _n in [n for n in dir(hist.FirmHistoryRenderTest) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    def docs_in(self, res):
        return [n for n in res["tree"] if "fp-doc-row" in (n.get("cls") or "").split()]

    def test_linked_letter_shows_recipient_and_its_document(self):
        res = self.run_case(events=linked(), docs=(hist.DOC_483,))
        self.assertIn("FDA 경고서한", res["text"])
        self.assertIn("Viatris, Inc.", res["text"])
        self.assertEqual(len(self.docs_in(res)), 2)          # 483 + 이어진 서한
        without = self.run_case(events=linked(doc=False), docs=(hist.DOC_483,))
        self.assertEqual(len(self.docs_in(without)), 1)

    def test_english(self):
        res = self.run_case(lang="en", events=linked(), docs=(hist.DOC_483,))
        self.assertIn("Viatris, Inc.", res["text"])
        self.assertIsNone(re.search(r"[가-힣]", res["text"]), res["text"])

    def test_page_document_is_not_doubled(self):
        ev = json.loads(json.dumps(hist.EVENTS))
        for e in ev["events"]:
            e["doc"] = None
        self.assertEqual(self.run_case(events=ev)["text"], self.run_case()["text"])


class MigrationContractTest(unittest.TestCase):
    def test_timeline_only_adds_to_202(self):
        """202 의 줄은 하나도 빠지지 않는다 — 경고서한 조건과 site 두 곳만 넓힌다."""
        new = timeline(SQL)
        lost = [l.strip() for l in timeline(OLD).splitlines() if l.strip() and l.strip() not in new]
        self.assertEqual(lost, [
            "where e.event_kind = 'fda_warning_letter' and e.source_ref in (select ref from page_docs)", "'site', ("], lost)

    def test_rollback_restores_202_body(self):
        self.assertEqual(timeline(DOWN), timeline(OLD))
        for name in re.findall(r"create or replace function public\.(grm_\w+)", SQL):
            self.assertIn(f"drop function if exists public.{name}(", DOWN)
        self.assertIn("drop table if exists public.firm_event_wl_link;", DOWN)
        self.assertIn("cron.unschedule('grm-firm-event-wl-link-daily')", DOWN)

    def test_grants_and_preview_default(self):
        c = code(SQL)
        for sig in re.findall(r"create or replace function public\.(grm_\w+)", c):
            self.assertRegex(c, rf"revoke all on function public\.{sig}\([^)]*\) from public, anon, authenticated;")
            self.assertNotRegex(c, rf"grant [^;]*{sig}")
        self.assertIn("revoke all on table public.firm_event_wl_link from public, anon, authenticated;", c)
        self.assertIn("p_dry_run boolean default true", c)

    def test_sources_are_not_written(self):
        c = code(SQL)
        for t in ("findings", "firm_event", "firm_alias", "raw_signals", "fda_inspections"):
            self.assertNotRegex(c, rf"(?i)(insert into|update|delete from|alter table|drop table)\s+public\.{t}\b(?!_)")

    def test_every_link_needs_a_stated_inspection_date(self):
        c = code(SQL)
        body = c[c.index("by_fei as ("):c.index("select wl_id, f_id, basis, f_d, w_d from by_fei")]
        self.assertEqual(body.count("grm_wl_states_inspection(w.body, f.d)"), 2)

    def test_never_links_on_a_similar_name(self):
        c = code(SQL)
        self.assertNotRegex(c, r"(?i)similarity\(|levenshtein|\bilike\b|<->")
        by_name = c[c.index("by_name as ("):c.index("select wl_id, f_id, basis, f_d, w_d from by_fei")]
        self.assertIn("f.parts && w.parts", by_name)
        self.assertIn("grm_wl_states_inspection(w.body, f.d)", by_name)


if __name__ == "__main__":
    unittest.main()
