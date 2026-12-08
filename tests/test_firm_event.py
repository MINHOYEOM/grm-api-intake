#!/usr/bin/env python3
"""업체 사건 표 firm_event(178 · firm_event_link.py · grm-kg-link.yml) tests. 오프라인."""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

import firm_event_link

_ROOT = Path(__file__).resolve().parent.parent
_SQL = (_ROOT / "web" / "migrations" / "178_firm_event.sql").read_text(encoding="utf-8")
_WF = (_ROOT / ".github" / "workflows" / "grm-kg-link.yml").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))


def _center_rules() -> list[tuple[str, str]]:
    """SQL grm_wl_center_group 의 `when t ~ '...' then '...'` 규칙을 그대로 읽는다(파이썬 복제 없음)."""
    body = _code(_SQL)
    body = body[body.index("function public.grm_wl_center_group"):]
    body = body[:body.index("$$;", body.index("$$") + 2)]
    return re.findall(r"when t ~ '([^']+)'\s+then '([a-z_]+)'", body)


def center_group(document_type: str) -> str:
    t = document_type.lower()
    for pat, grp in _center_rules():
        if re.search(pat.replace(r"\y", r"\b"), t):
            return grp
    return "unclassified"


class WlCenterGroup(unittest.TestCase):
    def test_rules_loaded(self):
        self.assertGreaterEqual(len(_center_rules()), 6)

    def test_known_values(self):
        cases = {
            "Center for Drug Evaluation and Research (CDER)": "drug_cder",
            "Center for Drug Evaluation and Research | CDER": "drug_cder",
            "Division of Pharmaceutical Quality Operations IV": "drug_cder",
            "Office of Pharmaceutical Quality Operations, Division II": "drug_cder",
            "Office of Unapproved Drugs and Labeling Compliance": "drug_cder",
            "Drug": "drug_cder",
            "Center for Biologics Evaluation and Research (CBER)": "biologics_cber",
            "Division of Biological Products Operations I": "biologics_cber",
            "Office of Compliance and Biologics Quality": "biologics_cber",
            "Division of Medical Device and Radiological Health Operations West": "device",
            "OHT4: Office of Surgical and Infection Control Devices, Office of Product Evaluation and Quality": "device",
            "\"ORP: Office of Regulatory Programs, Office of Product Evaluation and Quality\"": "device",
            "Human Foods Program": "food",
            "Center for Tobacco ProductsVIA UPS": "tobacco",
            "The Office of Prescription Drug Promotion (OPDP)": "promotion_opdp",
            "Office of Regulatory Affairs": "unclassified",
            "Warning Letter": "unclassified",
            "": "unclassified",
        }
        for doc_type, want in cases.items():
            with self.subTest(doc_type=doc_type):
                self.assertEqual(center_group(doc_type), want)

    def test_device_and_food_never_drug(self):
        for t in ("Division of Medical Device and Radiological Health Operations East", "Human Foods Program"):
            self.assertNotIn(center_group(t), ("drug_cder", "biologics_cber"))

    def test_findings_untouched(self):
        code = _code(_SQL).lower()
        self.assertNotRegex(code, r"alter\s+table\s+public\.findings")
        self.assertNotRegex(code, r"update\s+public\.findings")
        self.assertNotRegex(code, r"(^|\s)drop\s+(table|function|view|column|index|schema)\s")


class MigrationContract(unittest.TestCase):
    def test_every_object_closed_to_clients(self):
        code = _code(_SQL)
        for fn in ("grm_firm_event_key(text)", "grm_wl_center_group(text)",
                   "grm_firm_event_name_gate(numeric, integer)", "grm_firm_event_resolve(jsonb)",
                   "grm_refresh_firm_event(boolean, numeric, integer)", "firm_event_483_wl_pairs(integer)"):
            self.assertIn(f"revoke all on function public.{fn} from public, anon, authenticated", code, fn)
        for obj in ("public.warning_letter_center_v", "public.firm_event_source_v", "public.firm_event_timeline_v"):
            self.assertIn(f"revoke all on {obj} from public, anon, authenticated", code, obj)
        self.assertIn("alter table public.firm_event enable row level security", code)
        self.assertIn("revoke all on table public.firm_event from public, anon, authenticated", code)

    def test_views_are_security_invoker(self):
        self.assertEqual(len(re.findall(r"create or replace view \S+ with \(security_invoker = true\)", _SQL)), 3)

    def test_gate_is_leave_one_out_and_strict_by_default(self):
        code = _code(_SQL)
        self.assertGreaterEqual(code.count("b.event_id <> a.event_id"), 3)  # 자기 자신을 뺀다 — 3방식 모두
        self.assertIn("p_min_rate numeric default 0.98", code)
        # 게이트 결과가 비면(기본 '{}') 어떤 이름 매칭도 허용하지 않는다.
        self.assertEqual(code.count("'false')::boolean as ok_"), 3)
        self.assertIn("p_gate jsonb default '{}'::jsonb", code)

    def test_name_match_requires_unique_candidate(self):
        code = _code(_SQL)
        for n in ("n_ncc = 1", "n_nc  = 1", "n_n   = 1"):
            self.assertIn(n, code)

    def test_verdict_link_needs_fei_and_end_date(self):
        code = _code(_SQL)
        self.assertIn("i.own_fei = r.fei and i.event_date = r.occurred_on", code)
        self.assertIn("having count(*) = 1", code)

    def test_deletion_guard_for_empty_source(self):
        self.assertIn("v_total >= v_old * 0.5", _SQL)

    def test_event_kinds_cover_sources(self):
        for kind in ("fda_483", "fda_inspection", "fda_warning_letter", "fda_import_alert",
                     "mfds_gmp_inspection", "mfds_admin_action", "mfds_recall", "mfds_gmp_cert"):
            self.assertIn(f"'{kind}'", _SQL)

    def test_no_dependency_on_unapplied_v2(self):
        self.assertNotIn("public.grm_normalize_firm_name_v2(", _code(_SQL))

    def test_migration_number_sequence(self):
        names = sorted(p.name for p in (_ROOT / "web" / "migrations").glob("17[5-9]_*.sql"))
        self.assertIn("178_firm_event.sql", names)


class Runner(unittest.TestCase):
    class Resp:
        def __init__(self, status, body=None):
            self.status_code = status
            self._body = body or {}

        def json(self):
            return self._body

    def test_dry_run_is_default(self):
        with mock.patch("firm_event_link.requests.post", return_value=self.Resp(200, {"rows": 1})) as post:
            firm_event_link.refresh("https://x.supabase.co", "k", apply=False)
        self.assertTrue(post.call_args.kwargs["json"]["p_dry_run"])
        self.assertTrue(post.call_args.args[0].endswith("/rpc/grm_refresh_firm_event"))

    def test_apply_writes(self):
        with mock.patch("firm_event_link.requests.post", return_value=self.Resp(200, {})) as post:
            firm_event_link.refresh("https://x.supabase.co", "k", apply=True, min_rate=0.97, min_eval=50)
        body = post.call_args.kwargs["json"]
        self.assertFalse(body["p_dry_run"])
        self.assertEqual((body["p_min_rate"], body["p_min_eval"]), (0.97, 50))

    def test_not_applied_is_skip(self):
        with mock.patch("firm_event_link.requests.post", return_value=self.Resp(404)):
            self.assertIsNone(firm_event_link.refresh("https://x.supabase.co", "k", apply=False))

    def test_error_hides_key(self):
        with mock.patch("firm_event_link.requests.post", return_value=self.Resp(500)):
            with self.assertRaises(RuntimeError) as cm:
                firm_event_link.refresh("https://x.supabase.co", "SECRETKEY", apply=False)
        self.assertNotIn("SECRETKEY", str(cm.exception))

    def test_summary_reports_gate_per_class(self):
        rep = {"dry_run": True, "rows": 10, "rows_before": 0, "upserted": 0, "deleted": 0,
               "by_kind": {"fda_483": 10}, "by_kind_match_basis": {"fda_483/fei": 10},
               "gate": {"classes": {"name_only": {"eval": 200, "agree": 190, "rate": 0.95, "ambiguous": 3,
                                                  "pass": False, "by_kind": {}}}}}
        text = "\n".join(firm_event_link.summarize(rep))
        self.assertIn("게이트 name_only: 일치 190/200", text)
        self.assertIn("미달", text)
        self.assertIn("게이트 name_country: 표본 없음", text)

    def test_offline(self):
        self.assertEqual(firm_event_link.main(["--offline"]), 0)


class Workflow(unittest.TestCase):
    def test_daily_refresh_runs_in_pg_cron_not_rest(self):
        # 179: 매일 갱신은 REST(8초) 가 아니라 pg_cron(120초)이 한다.
        self.assertNotIn("firm_event_link.py $ARGS", _WF)
        self.assertNotIn("firm_event_link.py --apply", _WF)
        mig = (_ROOT / "web" / "migrations" / "179_fda_std_clause_fast.sql").read_text(encoding="utf-8")
        self.assertIn("cron.schedule('grm-firm-event-daily'", mig)
        self.assertIn("select public.grm_refresh_firm_event(false)", mig)
        self.assertNotIn("continue-on-error", _WF)  # 실패를 숨기지 않는다


if __name__ == "__main__":
    unittest.main()
