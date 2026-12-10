#!/usr/bin/env python3
"""유사 지적 엣지(114 · kg_link_new.link_similar · grm-kg-link.yml) tests. 오프라인."""
from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

import kg_link_new

_ROOT = Path(__file__).resolve().parent.parent
_SQL = (_ROOT / "web" / "migrations" / "114_finding_similar.sql").read_text(encoding="utf-8")
_WF = (_ROOT / ".github" / "workflows" / "grm-kg-link.yml").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))


class Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body or {}

    def json(self):
        return self._body


class MigrationContract(unittest.TestCase):
    def test_additive_only(self):
        code = _code(_SQL).lower()
        self.assertNotRegex(code, r"drop\s+(table|column|function|index)")
        self.assertEqual(re.findall(r"alter table public\.(\w+) (\w+)", code), [("finding_similar", "enable"), ("finding_similar_done", "enable")])
        self.assertNotIn("create or replace function public.findings_similar", code)
        self.assertNotRegex(code, r"update public\.findings\b")

    def test_tables_locked_down_and_rls(self):
        code = _code(_SQL)
        for t in ("finding_similar", "finding_similar_done"):
            self.assertIn(f"alter table public.{t} enable row level security", code)
            self.assertIn(f"revoke all on table public.{t} from public, anon, authenticated", code)

    def test_every_function_revoked_explicitly(self):
        code = _code(_SQL)
        fns = re.findall(r"create or replace function public\.(\w+)\(([^)]*)\)", code)
        self.assertEqual(len(fns), 4)
        for name, args in fns:
            types = ", ".join(a.strip().split()[1] for a in args.split(",") if a.strip())
            self.assertRegex(code, rf"revoke all on function public\.{name}\({re.escape(types)}\) from public, anon, authenticated")

    def test_every_edge_has_score_and_basis_and_floor(self):
        code = _code(_SQL)
        self.assertIn("score      numeric(5,4) not null check (score >= 0.35", code)
        self.assertIn("basis      text not null", code)
        self.assertIn("p_min_score numeric default 0.40", code)
        self.assertIn("check (finding_id <> similar_id)", code)
        self.assertIn("rank       smallint not null check (rank between 1 and 5)", code)

    def test_same_document_and_self_excluded_and_same_type_only(self):
        code = " ".join(_code(_SQL).split())
        self.assertIn("c.crid is distinct from b.rid and c.cid <> b.fid", code)
        self.assertIn("= bg.ftype", code)
        self.assertIn("c.bftype = b.ftype", code)

    def test_score_formula_matches_findings_similar_to(self):
        code = " ".join(_code(_SQL).split())
        self.assertIn("0.6 * c.sim + 0.4 * c.fr", code)
        self.assertIn("left(btrim(b.txt), 500)", code)

    def test_ftype_scope(self):
        code = " ".join(_code(_SQL).split())
        self.assertIn("'FDA 483', 'Health Canada Inspection', 'FDA Warning Letter'", code)
        self.assertIn("p_document_type = 'recall-quality'", code)
        self.assertNotIn("gmp-inspection'", code.split("grm_similar_ftype", 1)[1].split("revoke", 1)[0])

    def test_next_migration_number(self):
        nums = sorted(int(p.name[:3]) for p in (_ROOT / "web" / "migrations").glob("[0-9][0-9][0-9]_*.sql"))
        self.assertEqual(nums.count(114), 1)


_S116 = (_ROOT / "web" / "migrations" / "116_finding_similar_speed.sql").read_text(encoding="utf-8")


class SpeedMigration(unittest.TestCase):
    def test_same_signatures_and_locked_down(self):
        code = _code(_S116)
        for sig in ("grm_finding_similar_compute(text[], numeric, integer)",
                    "grm_link_finding_similar(timestamptz, integer, integer)",
                    "grm_finding_similar_sync_texts()"):
            self.assertIn(f"revoke all on function public.{sig} from public, anon, authenticated", code)
        self.assertIn("revoke all on table public.finding_similar_text from public, anon, authenticated", code)
        self.assertNotRegex(code.lower(), r"drop\s+(table|column|function|index)")

    def test_threshold_derived_from_min_score_with_margin(self):
        code = " ".join(_code(_S116).split())
        self.assertIn("(coalesce(p_min_score, 0.40) - 0.064) / 0.6", code)  # fts 상한 0.16(실측 0.076)의 2배 마진

    def test_score_exclusions_and_basis_unchanged_from_114(self):
        a, b = " ".join(_code(_SQL).split()), " ".join(_code(_S116).split())
        for frag in ("0.6 * s.sim + 0.4 * s.fr", "'lexical_v1' || case when r.same_text then ';same_text' else '' end",
                     "';sim=' || to_char(r.sim::numeric, 'FM0.00') || ';fts=' || to_char(r.fr::numeric, 'FM0.00')",
                     "g.crid is distinct from b.rid and g.cid <> b.fid"):
            self.assertIn(frag, b)
        self.assertIn("'lexical_v1'", a)

    def test_sync_runs_first_in_link_function(self):
        body = " ".join(_code(_S116).split()).split("create or replace function public.grm_link_finding_similar", 1)[1]
        self.assertLess(body.index("grm_finding_similar_sync_texts()"), body.index("select array_agg(q.finding_id)"))


_S117 = (_ROOT / "web" / "migrations" / "117_finding_similar_member.sql").read_text(encoding="utf-8")


class MemberMigration(unittest.TestCase):
    def test_locked_down_and_additive(self):
        code = _code(_S117)
        self.assertIn("revoke all on table public.finding_similar_member from public, anon, authenticated", code)
        self.assertIn("alter table public.finding_similar_member enable row level security", code)
        for sig in ("grm_finding_similar_sync_members(interval)", "grm_finding_similar_sync_texts()",
                    "grm_finding_similar_compute(text[], numeric, integer)",
                    "grm_link_finding_similar(timestamptz, integer, integer)"):
            self.assertIn(f"revoke all on function public.{sig} from public, anon, authenticated", code)
        self.assertNotRegex(code.lower(), r"drop\s+(table|column|function|index)")

    def test_no_full_findings_scan_in_hot_path(self):
        code = " ".join(_code(_S117).split())
        compute = code.split("create or replace function public.grm_finding_similar_compute", 1)[1].split("create or replace function public.grm_link", 1)[0]
        self.assertIn("join public.finding_similar_member m on m.grp = c.cgrp and m.ftype = c.bftype", compute)
        self.assertNotIn("select count(*) from gm x", compute)  # 쌍마다 gm 재스캔 제거
        link = code.split("create or replace function public.grm_link_finding_similar", 1)[1]
        self.assertNotIn("md5(coalesce(nullif(e.finding_text_ko", link)
        self.assertLess(link.index("sync_members()"), link.index("sync_texts()"))

    def test_scoring_unchanged_from_116(self):
        a, b = " ".join(_code(_S116).split()), " ".join(_code(_S117).split())
        for frag in ("0.6 * s.sim + 0.4 * s.fr", "(coalesce(p_min_score, 0.40) - 0.064) / 0.6",
                     "'lexical_v1' || case when r.same_text then ';same_text' else '' end",
                     "g.crid is distinct from b.rid and g.cid <> b.fid and g.rk <= 2"):
            self.assertIn(frag, a)
            self.assertIn(frag, b)


class LinkSimilar(unittest.TestCase):
    def test_sporadic_500s_do_not_exhaust_retries(self):
        # 12-07: 성공 사이사이 띄엄띄엄 난 500 이 누적 3회를 넘어 실행 전체가 실패했다. 연속이 아니면 계속 간다.
        ok = lambda p: Resp(200, {"processed": 5, "edges": 1, "pending": p})
        bad = Resp(500, {})
        seq = []
        for i in range(5):
            seq += [bad] * 2 + [ok(10)]   # 실패 2번 뒤 성공 × 5 = 누적 10번(옛 코드는 4번째에 예외)
        seq += [ok(0)]
        with mock.patch("kg_link_new.requests.post", side_effect=seq),              mock.patch("kg_link_new.time.sleep"):
            r = kg_link_new.link_similar("https://x.supabase.co", "k", 7, budget_s=1e9)
        self.assertEqual(r["pending"], 0)

    def test_consecutive_500s_still_fail(self):
        with mock.patch("kg_link_new.requests.post", return_value=Resp(500, {})),              mock.patch("kg_link_new.time.sleep"):
            with self.assertRaises(RuntimeError):
                kg_link_new.link_similar("https://x.supabase.co", "k", 7)

    def test_loops_until_pending_zero(self):
        seq = [Resp(200, {"processed": 40, "edges": 90, "pending": 30}),
               Resp(200, {"processed": 30, "edges": 50, "pending": 0})]
        with mock.patch("kg_link_new.requests.post", side_effect=seq) as post:
            r = kg_link_new.link_similar("https://x.supabase.co", "k", 7)
        self.assertEqual(r, {"calls": 2, "processed": 70, "edges": 140, "pending": 0})
        self.assertEqual(post.call_count, 2)
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["p_limit"], 20)
        self.assertEqual(sent["p_stale_days"], 30)
        self.assertIn("p_since", sent)

    def test_not_applied_returns_none(self):
        with mock.patch("kg_link_new.requests.post", return_value=Resp(404)):
            self.assertIsNone(kg_link_new.link_similar("https://x.supabase.co", "k", 7))

    def test_failure_halves_batch_then_raises(self):
        # 최소 배치(5)에서도 5xx 면 대기 후 최대 RETRY_5XX(5)회 재시도(pg_cron 캐시 갱신과 겹친 일시 타임아웃 대응) — 그래도 실패면 예외.
        with mock.patch("kg_link_new.requests.post", return_value=Resp(500)) as post,              mock.patch("kg_link_new.time.sleep") as sl:
            with self.assertRaises(RuntimeError) as cm:
                kg_link_new.link_similar("https://x.supabase.co", "SECRETKEY", 7, limit=40)
        self.assertEqual([c.kwargs["json"]["p_limit"] for c in post.call_args_list], [40, 20, 10] + [5] * (1 + kg_link_new.RETRY_5XX))
        self.assertEqual(sl.call_count, kg_link_new.RETRY_5XX)
        self.assertNotIn("SECRETKEY", str(cm.exception))

    def test_stops_when_nothing_processed(self):
        with mock.patch("kg_link_new.requests.post", return_value=Resp(200, {"processed": 0, "edges": 0, "pending": 12})) as post:
            r = kg_link_new.link_similar("https://x.supabase.co", "k", 7)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(r["pending"], 12)


class Workflow(unittest.TestCase):
    def test_only_similar_input_is_wired(self):
        self.assertIn("only_similar:", _WF)
        self.assertIn("--only-similar", _WF)


if __name__ == "__main__":
    unittest.main()
