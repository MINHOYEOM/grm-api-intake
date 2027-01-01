#!/usr/bin/env python3
"""FDA 483 표준 관찰문 조항 연결(177 · kg_fda_std_clause.py · kg_link_new.py · kg_link_health.py) tests. 오프라인."""

from __future__ import annotations

import io
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import kg_fda_std_clause as sc
import kg_link_health
import kg_link_new

_ROOT = Path(__file__).resolve().parent.parent
_MIG = _ROOT / "web" / "migrations"
_SQL = (_MIG / "177_fda_std_clause_link.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))


class _Resp:
    def __init__(self, status: int, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


def _gate(passed=True, rate=0.9993, sample=1499, agree=1498, mode="window"):
    return {"mode": mode, "sample": sample, "agree": agree, "rate": rate, "min_rate": 0.98, "passed": passed}


def _out(passed=True, applied=True, **kw):
    base = {"unique_findings": 120, "multi_candidate_findings": 1, "would_insert": 100,
            "coexisting_other_clause": 7, "inserted": 100 if applied else 0, "applied": applied, "gate": _gate(passed)}
    base.update(kw)
    return base


class MigrationShape(unittest.TestCase):
    def test_number_is_unique(self):
        same = sorted(p.name for p in _MIG.glob("177_*.sql"))
        self.assertEqual(same, ["177_fda_std_clause_link.sql"])

    def test_additive_and_locked_down(self):
        code = _code(_SQL).lower()
        self.assertNotRegex(code, r"\bdrop\s+(table|function)\b")
        self.assertNotRegex(code, r"\bupdate\s+public\.findings\b")
        self.assertNotRegex(code, r"\bdelete\s+from\b")
        # 기존 category_code 를 바꾸지 않는다.
        self.assertNotIn("set category_code", code)
        for fn in re.findall(r"create or replace function public\.(\w+)\(", code):
            self.assertRegex(code, rf"revoke all on function public\.{fn}\(", fn)
        for tbl in ("clause_category_map", "finding_category_candidate"):
            self.assertIn(f"alter table public.{tbl} enable row level security", code)
            self.assertIn(f"revoke all on table public.{tbl} from public, anon, authenticated", code)

    def test_rules_are_in_sql(self):
        code = _code(_SQL)
        self.assertIn("count(distinct m.k)", code)          # 조항 키 하나일 때만 확정
        self.assertIn("n_keys = 1", code)
        self.assertIn("'fda_std_citation'", code)           # 원복용 basis
        self.assertIn("on conflict do nothing", code)       # 기존 행을 덮어쓰지 않는다
        self.assertIn("p_apply and v_ok", code)             # 드라이런·게이트
        self.assertIn("p_min_rate numeric default 0.98", code)
        self.assertIn("'other_quality_system'", code)       # 유형 후보는 기타만
        self.assertIn("section ", code)                     # FDCA → section 파서 재사용

    def test_map_codes_are_known_categories(self):
        known = {"quality_unit_oversight", "training_personnel", "equipment_facility", "computer_system_validation",
                 "material_supplier_control", "process_validation", "contamination_control",
                 "aseptic_sterility_assurance", "labeling_packaging", "stability_storage", "qc_lab_controls",
                 "documentation_records", "deviation_capa", "complaint_recall", "regulatory_reporting"}
        rows = re.findall(r"\('(21 CFR [\d.]+)',\s*'([^']*)',\s*'(\w+)'", _SQL)
        self.assertGreater(len(rows), 40)
        self.assertTrue({c for _, _, c in rows} <= known)
        self.assertEqual(len({(k, p) for k, p, _ in rows}), len(rows))  # PK 중복 없음


class NormalizationMirror(unittest.TestCase):
    """SQL 정규화(영숫자만·소문자)와 같은 규칙이 줄바꿈 하이픈·구두점 차이를 흡수하는지."""

    @staticmethod
    def norm(t: str) -> str:
        return re.sub(r"[^a-z0-9]", "", t.lower())

    def test_hyphen_break_and_punct(self):
        phrase = "Appropriate controls are not exercised over computers or related systems."
        text = "Appropriate controls are not exercised over com- puters or related systems."
        self.assertIn(self.norm(phrase), self.norm(text))

    def test_different_sentence_does_not_match(self):
        self.assertNotIn(self.norm("Equipment and utensils are not cleaned at appropriate intervals."),
                         self.norm("Equipment is not qualified before use."))


class RpcCalls(unittest.TestCase):
    def test_dry_run_passes_apply_false(self):
        with mock.patch.object(sc.requests, "post", return_value=_Resp(200, _out(applied=False))) as post:
            out = sc.link_std_clause("https://x.supabase.co", "k", sc.ALL_SINCE, apply=False)
        self.assertEqual(post.call_args.kwargs["json"]["p_apply"], False)
        self.assertEqual(post.call_args.kwargs["json"]["p_since"], "-infinity")
        self.assertEqual(out["inserted"], 0)

    def test_gate_failure_raises(self):
        bad = _out(passed=False, applied=False, gate=_gate(False, rate=0.9, sample=100, agree=90))
        with mock.patch.object(sc.requests, "post", return_value=_Resp(200, bad)):
            with self.assertRaises(sc.GateFailed) as cm:
                sc.link_std_clause("https://x.supabase.co", "k", "2026-01-01T00:00:00Z", apply=True)
        self.assertIn("적재 안 함", str(cm.exception))

    def test_missing_rpc_is_skip(self):
        with mock.patch.object(sc.requests, "post", return_value=_Resp(404, {})):
            text, out = sc.run("https://x.supabase.co", "k", "-infinity", apply=True)
        self.assertIsNone(out)
        self.assertIn("SKIP", text)

    def test_http_error_hides_key(self):
        with mock.patch.object(sc.requests, "post", return_value=_Resp(500, {})):
            with self.assertRaises(RuntimeError) as cm:
                sc.link_std_clause("https://x.supabase.co", "SECRETKEY", "-infinity", apply=True)
        self.assertNotIn("SECRETKEY", str(cm.exception))

    def test_format_has_counts(self):
        line = sc.format_result(_out(applied=False), dry_run=True)
        for part in ("드라이런", "여러 후보", "공존", "게이트(window)", "99.93%"):
            self.assertIn(part, line)


class DailyStep(unittest.TestCase):
    def _run(self, post, argv):
        out, err = io.StringIO(), io.StringIO()
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with mock.patch.dict("os.environ", env), \
                mock.patch.object(kg_link_new, "link_db", return_value={}), \
                mock.patch.object(kg_link_new, "link_text_clauses", return_value=0), \
                mock.patch.object(kg_link_new, "link_gmp_cert", return_value=None), \
                mock.patch.object(kg_link_new, "fetch_recent_texts", return_value=[]), \
                mock.patch.object(kg_link_new, "write_term_edges", return_value=0), \
                mock.patch.object(kg_link_new.kg_product, "link_recent", return_value=(0, 0)), \
                mock.patch.object(kg_link_new, "link_similar", return_value=None), \
                mock.patch.object(kg_link_new.kg_fda_std_near, "run", return_value="") as self.near, \
                mock.patch.object(sc.requests, "post", side_effect=post), \
                redirect_stdout(out), redirect_stderr(err):
            rc = kg_link_new.main(argv)
        return rc, out.getvalue(), err.getvalue()

    @staticmethod
    def _ok(url, **kw):
        if url.endswith("grm_link_fda_std_clause_since"):
            return _Resp(200, _out())
        return _Resp(200, {"candidates": 5, "conflicting_types": 0, "inserted": 5, "applied": True})

    def test_step_runs_daily(self):
        rc, out, _ = self._run(self._ok, ["--days", "3"])
        self.assertEqual(rc, 0)
        self.assertIn("483 표준 관찰문 조항", out)
        self.assertIn("유형 후보", out)

    def test_gate_failure_fails_run_but_other_steps_continue(self):
        def post(url, **kw):
            if url.endswith("grm_link_fda_std_clause_since"):
                return _Resp(200, _out(passed=False, applied=False, gate=_gate(False, 0.5, 100, 50)))
            return _Resp(200, {})
        rc, out, err = self._run(post, ["--days", "3"])
        self.assertEqual(rc, 1)
        self.assertIn("게이트 미달", err)
        self.assertIn("용어:", out)  # 이후 단계는 돌았다

    def test_skip_flag(self):
        def post(url, **kw):
            raise AssertionError("호출되면 안 됨")
        rc, out, _ = self._run(post, ["--days", "3", "--skip-std-clause"])
        self.assertEqual(rc, 0)
        self.assertNotIn("표준 관찰문", out)
        self.near.assert_not_called()

    def test_std_dry_run_sends_apply_false(self):
        seen = []

        def post(url, **kw):
            seen.append(kw["json"].get("p_apply"))
            return _Resp(200, _out(applied=False) if url.endswith("clause_since") else {"candidates": 1})
        rc, _, _ = self._run(post, ["--days", "3", "--std-clause-dry-run"])
        self.assertEqual(rc, 0)
        self.assertEqual(set(seen), {False})
        self.assertIs(self.near.call_args.kwargs["apply"], False)

    def test_workflow_unchanged_args_still_valid(self):
        # 기본 인자만으로 새 단계가 돈다 — 워크플로 수정 없이 매일 적용된다.
        wf = (_ROOT / ".github" / "workflows" / "grm-kg-link.yml").read_text(encoding="utf-8")
        self.assertIn("python kg_link_new.py $ARGS", wf)


class HealthGuard(unittest.TestCase):
    BASE = {"window_days": 7, "fei": {"fillable": 100, "filled": 100}, "clause": [], "term": []}

    def test_ok_when_linked(self):
        p = {**self.BASE, "std483": {"findings": 200, "expected": 90, "linked": 90, "any_std": 90}}
        line, br = kg_link_health.summarize(p)
        self.assertEqual(br, [])
        self.assertIn("clause483-std 100.0%", line)

    def test_warn_when_step_silently_stops(self):
        p = {**self.BASE, "std483": {"findings": 200, "expected": 90, "linked": 0, "any_std": 0}}
        line, br = kg_link_health.summarize(p)
        self.assertEqual(len(br), 2)  # 연결 누락 + 전체 연결률 바닥
        self.assertIn("WARN", line)

    def test_warn_when_coverage_collapses(self):
        p = {**self.BASE, "std483": {"findings": 200, "expected": 5, "linked": 5, "any_std": 10}}
        _, br = kg_link_health.summarize(p)
        self.assertTrue(any("cover" in b for b in br))

    def test_absent_payload_keeps_old_behaviour(self):
        line, br = kg_link_health.summarize(self.BASE)
        self.assertNotIn("clause483", line)
        self.assertEqual(br, [])

    def test_missing_rpc_is_none(self):
        with mock.patch.object(kg_link_health.requests, "post", return_value=_Resp(404, {})):
            self.assertIsNone(kg_link_health.fetch_std("https://x.supabase.co", "k", 7, 36))


class FastPathShape(unittest.TestCase):
    """179: 운영 호출(PostgREST statement_timeout 8초) 안에 들어오는 형태를 지킨다(12-08 첫 일일 실행 HTTP 500)."""

    SQL179 = (_MIG / "179_fda_std_clause_fast.sql").read_text(encoding="utf-8")

    def _fn(self, name: str) -> str:
        m = re.search(r"create or replace function public\." + name + r"\(.*?\n\$\$;", self.SQL179, re.S)
        self.assertIsNotNone(m, name)
        return m.group(0)

    def test_dictionary_read_from_table_not_rebuilt_per_call(self):
        body = self._fn("grm_fda_std_phrase")
        self.assertIn("fda_std_phrase_dict", body)
        self.assertNotIn("fda_inspection_citations", body)

    def test_entry_never_scans_citations_or_full_history(self):
        body = self._fn("grm_link_fda_std_clause_since")
        self.assertNotIn("fda_inspection_citations", body)
        self.assertNotIn("grm_refresh_fda_std_dict", body)
        self.assertNotIn("grm_fda_std_gate('-infinity'", body)
        self.assertIn("grm_fda_std_gate_history()", body)
        # 후보는 한 번만 계산한다
        self.assertEqual(body.count("grm_fda_std_candidates("), 1)

    def test_dictionary_refreshed_daily_before_link_run(self):
        self.assertIn("cron.schedule('grm-fda-std-dict-daily', '50 20 * * *'", self.SQL179)
        self.assertIn("statement_timeout = '120s'", self.SQL179)


if __name__ == "__main__":
    unittest.main()
