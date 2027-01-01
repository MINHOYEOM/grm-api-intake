#!/usr/bin/env python3
"""일일 지식그래프 연결(108 · kg_link_new.py · kg_link_health.py · grm-kg-link.yml) tests. 오프라인."""

from __future__ import annotations

import io
import json
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import findings_store
import grm_cli
import kg_edges
import kg_link_health
import kg_link_new

_ROOT = Path(__file__).resolve().parent.parent
_MIG = _ROOT / "web" / "migrations"
_S101 = (_MIG / "101_findings_fei.sql").read_text(encoding="utf-8")
_S106 = (_MIG / "106_finding_clause_edges.sql").read_text(encoding="utf-8")
_S108 = (_MIG / "108_kg_link_new_findings.sql").read_text(encoding="utf-8")
_WF = (_ROOT / ".github" / "workflows" / "grm-kg-link.yml").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _stmt(sql: str, start: str, end: str) -> str:
    i = _code(sql).index(start)
    j = _code(sql).index(end, i)
    return _norm(_code(sql)[i:j])


class SameCodeAsBackfill(unittest.TestCase):
    """백필(101·106)과 일일 연결(108 *_since)이 같은 SQL 이라는 것을 고정한다."""

    def test_fei_core_identical_except_window(self):
        old = _stmt(_S101, "update public.findings f", "get diagnostics")
        new = _stmt(_S108, "update public.findings f", "get diagnostics")
        self.assertEqual(new.replace(" and f.ingested_at >= p_since", ""), old)
        self.assertIn("f.ingested_at >= p_since", new)

    def test_clause_core_identical_except_window(self):
        old = _stmt(_S106, "insert into public.finding_clause", "get diagnostics")
        new = _stmt(_S108, "insert into public.finding_clause", "get diagnostics")
        self.assertEqual(new.replace(" where f.ingested_at >= p_since", ""), old)
        self.assertIn("where f.ingested_at >= p_since", new)

    def test_zero_arg_functions_are_thin_shells(self):
        code = _norm(_code(_S108))
        self.assertIn("grm_backfill_findings_fei() returns integer language sql", code)
        self.assertIn("select public.grm_backfill_findings_fei_since('-infinity'::timestamptz)", code)
        self.assertIn("select public.grm_backfill_finding_clause_since('-infinity'::timestamptz)", code)

    def test_signatures_unchanged(self):
        for sql, name in ((_S101, "grm_backfill_findings_fei()"), (_S106, "grm_backfill_finding_clause()")):
            self.assertIn(f"function public.{name}", _code(sql))
            self.assertIn(f"function public.{name}", _code(_S108))


class MigrationContract(unittest.TestCase):
    def test_additive_only_no_writes(self):
        code = _code(_S108).lower()
        self.assertNotRegex(code, r"drop\s+(table|column|function)|alter table")
        self.assertNotRegex(code, r"\binsert into public\.(findings|raw_signals)\b")
        self.assertNotIn("delete from", code)

    def test_every_function_locked_down(self):
        code = _code(_S108)
        fns = re.findall(r"create or replace function public\.(\w+)\(([^)]*)\)", code)
        self.assertEqual(len(fns), 6)
        for name, args in fns:
            types = ", ".join(a.strip().split()[1] for a in args.split(",") if a.strip())
            self.assertRegex(code, rf"revoke all on function public\.{name}\({re.escape(types)}\) from public, anon, authenticated")

    def test_health_has_no_hardcoded_thresholds(self):
        body = _code(_S108).split("create or replace function public.kg_link_health", 1)[1]
        self.assertNotRegex(body, r"0\.99|99\s*%")
        self.assertIn("p_grace_hours", body)  # 방금 들어온 행을 미연결로 세지 않는다

    def test_ingest_path_not_touched(self):
        # 적재 payload 에 fei 를 넣으면 101 미적용 DB 에서 모든 INSERT 가 거부된다(적재 장애).
        self.assertNotIn("fei", findings_store.FINDING_SQLITE_COLUMNS)
        self.assertNotIn("fei", (_ROOT / "findings_supabase_append.py").read_text(encoding="utf-8"))


class KoreanOriginalTests(unittest.TestCase):
    """국문 칸이 비어도 원문이 국문인 식약처 글은 용어로 잇고, 점검도 같은 글을 센다."""

    def test_original_is_read_only_when_it_is_korean(self):
        base = {"ingested_at": "2026-12-29T00:00:00Z"}
        page = [dict(base, finding_id="ko-empty", finding_language="KO", finding_text_ko="", finding_text="세척 밸리데이션을 할 것"),
                dict(base, finding_id="ko-null", finding_language="KO", finding_text_ko=None, finding_text="세척 기록을 남길 것"),
                dict(base, finding_id="ko-latin", finding_language="KO", finding_text_ko="", finding_text="N/A"),
                dict(base, finding_id="filled", finding_language="KO", finding_text_ko="다듬은 글", finding_text="원문"),
                dict(base, finding_id="en", finding_language="EN", finding_text_ko="옮긴 글", finding_text="Original")]
        resp = mock.Mock(status_code=200, json=lambda: page)
        with mock.patch("kg_link_new.requests.get", return_value=resp) as get:
            rows = kg_link_new.fetch_recent_texts("https://x.supabase.co", "k", "2026-12-01T00:00:00Z")
        self.assertEqual({r["finding_id"]: r["text_ko"] for r in rows},
                         {"ko-empty": "세척 밸리데이션을 할 것", "ko-null": "세척 기록을 남길 것", "filled": "다듬은 글", "en": "옮긴 글"})
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["or"], "(finding_text_ko.neq.,finding_language.eq.KO)")
        self.assertIn("finding_language", params["select"])

    def test_health_differs_from_108_only_in_the_counted_rows(self):
        def body(path):
            return _code((_MIG / path).read_text(encoding="utf-8")).split("create or replace function public.kg_link_health", 1)[1]
        old, new = body("108_kg_link_new_findings.sql"), body("234_kg_link_health_korean_original.sql")
        extra = "or (w.finding_language = 'KO' and w.finding_text ~ '[가-힣]')"
        self.assertEqual(new.count(extra), 1)
        self.assertEqual(new.replace(extra, "").split(), old.split())
        self.assertEqual(body("rollback/234_kg_link_health_korean_original_down.sql").split(), old.split())


class HealthSummary(unittest.TestCase):
    OK = {"window_days": 7, "grace_hours": 36,
          "fei": {"fillable": 1200, "filled": 1198},
          "clause": [{"source": "FDA 483", "expected": 100, "linked": 100},
                     {"source": "MFDS", "expected": 200, "linked": 199}],
          "term": [{"source": "FDA 483", "texts": 1000, "linked": 470}]}

    def test_ok_line(self):
        line, breaches = kg_link_health.summarize(self.OK)
        self.assertEqual(breaches, [])
        self.assertTrue(line.startswith("KG-LINK OK 7d | fei(483) 99.8% (1,198/1,200) | clause 99.7% (299/300) | term 47.0%"), line)

    def test_fei_breach(self):
        p = {**self.OK, "fei": {"fillable": 1200, "filled": 1152}}
        line, breaches = kg_link_health.summarize(p)
        self.assertTrue(line.startswith("KG-LINK WARN"))
        self.assertIn("<99%", line)
        self.assertEqual(len(breaches), 1)

    def test_term_floor_is_not_99(self):
        # 정상 상태(약 48%)는 위반이 아니고, 25% 미만만 위반이다.
        self.assertEqual(kg_link_health.summarize(self.OK)[1], [])
        low = {**self.OK, "term": [{"source": "FDA 483", "texts": 1000, "linked": 100}]}
        self.assertEqual(len(kg_link_health.summarize(low)[1]), 1)

    def test_small_sample_is_skipped_not_failed(self):
        p = {**self.OK, "fei": {"fillable": 5, "filled": 0}}
        line, breaches = kg_link_health.summarize(p)
        self.assertEqual(breaches, [])
        self.assertIn("SKIP(표본 5)", line)

    def test_exit_code(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "input.json"
            with path.open("w", encoding="utf-8") as fh:
                json.dump({**self.OK, "fei": {"fillable": 1000, "filled": 900}}, fh)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = kg_link_health.main(["--from-json", str(path)])
        self.assertEqual(rc, 1)
        self.assertIn("KG-LINK WARN", buf.getvalue())


class Runner(unittest.TestCase):
    def test_dry_run_touches_no_network(self):
        with mock.patch("kg_link_new.requests") as req:
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(kg_link_new.main(["--dry-run"]), 0)
            req.get.assert_not_called()
            req.post.assert_not_called()

    def test_missing_credentials_exit_2(self):
        with mock.patch.dict("os.environ", {}, clear=True), redirect_stderr(io.StringIO()):
            self.assertEqual(kg_link_new.main([]), 2)

    def test_unapplied_rpc_and_table_are_skipped(self):
        resp = mock.Mock(status_code=404)
        with mock.patch("kg_link_new.requests.post", return_value=resp):
            self.assertIsNone(kg_link_new.link_db("https://x.supabase.co", "k", 3))
            self.assertIsNone(kg_link_new.write_term_edges(
                "https://x.supabase.co", "k", [{"finding_id": "f", "term_id": "sop", "surface": "SOP", "confidence": 1.0}]))

    def test_term_write_is_idempotent_upsert(self):
        resp = mock.Mock(status_code=201)
        with mock.patch("kg_link_new.requests.post", return_value=resp) as post:
            n = kg_link_new.write_term_edges(
                "https://x.supabase.co", "k", [{"finding_id": "f", "term_id": "sop", "surface": "SOP", "confidence": 1.0}])
        self.assertEqual(n, 1)
        kw = post.call_args.kwargs
        self.assertIn("ignore-duplicates", kw["headers"]["Prefer"])
        self.assertEqual(kw["params"], {"on_conflict": "finding_id,term_id"})

    def test_only_product_skips_rpc_and_terms(self):
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with mock.patch.dict("os.environ", env, clear=True),                 mock.patch("kg_link_new.link_similar", return_value=None), mock.patch("kg_link_new.link_db") as db,                 mock.patch("kg_link_new.link_text_clauses") as lt,                 mock.patch("kg_link_new.fetch_recent_texts") as ft,                 mock.patch("kg_link_new.kg_product.link_recent", return_value=(3, 3)) as lr:
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(kg_link_new.main(["--only-product", "--days", "5000"]), 0)
        db.assert_not_called()
        lt.assert_not_called()
        ft.assert_not_called()
        lr.assert_called_once()
        self.assertIn("제품군(only)", buf.getvalue())

    def test_default_path_still_runs_all_steps(self):
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with (
            mock.patch.dict("os.environ", env, clear=True),
            mock.patch("kg_link_new.link_similar", return_value=None),
            mock.patch("kg_link_new.link_db", return_value={}) as db,
            mock.patch("kg_link_new.link_text_clauses", return_value=0) as lt,
            mock.patch("kg_link_new.link_gmp_cert", return_value={
                "linked_rows": 0, "linked_firms": 0, "unlinked_rows": 0,
            }) as gmp,
            mock.patch("kg_link_new.kg_fda_std_clause.run", return_value=("SKIP", None)) as std,
            mock.patch("kg_link_new.fetch_recent_texts", return_value=[]) as ft,
            mock.patch("kg_link_new.write_term_edges", return_value=0),
            mock.patch("kg_link_new.kg_product.link_recent", return_value=(0, 0)) as lr,
            mock.patch("kg_link_new.kg_fda_std_clause.run", return_value=("", {})) as sc,
            mock.patch("kg_link_new.kg_fda_std_near.run", return_value="") as near,
        ):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(kg_link_new.main([]), 0)
        sc.assert_called_once()
        near.assert_called_once()
        db.assert_called_once()
        lt.assert_called_once()
        gmp.assert_called_once_with(env["SUPABASE_URL"], env["SUPABASE_SERVICE_ROLE_KEY"])
        ft.assert_called_once()
        lr.assert_called_once()

    def test_workflow_exposes_only_product_input(self):
        wf = (_ROOT / ".github/workflows/grm-kg-link.yml").read_text(encoding="utf-8")
        self.assertIn("only_product:", wf)
        self.assertIn("--only-product", wf)

    def test_skip_rpc_runs_terms_and_product_only(self):
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with mock.patch.dict("os.environ", env, clear=True),                 mock.patch("kg_link_new.link_similar", return_value=None), mock.patch("kg_link_new.link_db") as db,                 mock.patch("kg_link_new.link_text_clauses") as lt,                 mock.patch("kg_link_new.fetch_recent_texts", return_value=[]) as ft,                 mock.patch("kg_link_new.write_term_edges", return_value=0),                 mock.patch("kg_link_new.kg_product.link_recent", return_value=(0, 0)) as lr:
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(kg_link_new.main(["--skip-rpc", "--days", "5000"]), 0)
        db.assert_not_called()
        lt.assert_not_called()
        ft.assert_called_once()
        lr.assert_called_once()
        self.assertIn("SKIP(--skip-rpc)", buf.getvalue())

    def test_workflow_exposes_skip_rpc_input(self):
        wf = (_ROOT / ".github/workflows/grm-kg-link.yml").read_text(encoding="utf-8")
        self.assertIn("skip_rpc:", wf)
        self.assertIn("--skip-rpc", wf)

    def test_same_engine_as_backfill(self):
        import json as _j
        terms = _j.loads((_ROOT / "web/data/glossary.json").read_text(encoding="utf-8"))
        rows = [{"finding_id": "f1", "text_ko": "표준작업지침서(SOP)의 관리가 미흡했다. 밸리데이션 계획이 없다."}]
        a, _ = kg_link_new.compute_edges(rows, terms)
        b, _ = kg_edges.build_term_edges([{"findings": rows}], terms)
        self.assertEqual(a, b)
        self.assertTrue(a)

    def test_error_message_never_contains_key(self):
        import requests
        with mock.patch("kg_link_new.requests.post", side_effect=requests.ConnectionError("boom SECRETKEY")):
            with self.assertRaises(RuntimeError) as cm:
                kg_link_new.link_db("https://x.supabase.co", "SECRETKEY", 3)
        self.assertNotIn("SECRETKEY", str(cm.exception))


class LinkStepsApart(unittest.TestCase):
    """12-29: 네 단계를 한 호출로 묶어 합이 8초 제한에 걸리자 전부 되돌려지고 219 단계도 건너뛰었다."""

    @staticmethod
    def _post(status):
        def post(url, **kw):
            code = status.get(url.rsplit("/", 1)[1], 200)
            return mock.Mock(status_code=code, json=mock.Mock(return_value=3))
        return mock.patch("kg_link_new.requests.post", side_effect=post)

    def test_same_functions_as_the_db_wrapper(self):
        sql = (_ROOT / "web/migrations/110_wl_fei_backfill.sql").read_text(encoding="utf-8")
        body = sql[sql.index("function public.grm_link_new_findings("):]
        called = re.findall(r"public\.(grm_backfill_\w+_since)\(v_since\)", body[:body.index("$$;")])
        self.assertEqual(sorted(called), sorted(fn for _, fn in kg_link_new.LINK_STEPS))

    def test_each_step_is_its_own_call_with_one_window(self):
        with self._post({}) as post:
            out = kg_link_new.link_db("https://x", "k", 7)
        self.assertEqual([c.args[0].rsplit("/", 1)[1] for c in post.call_args_list], [fn for _, fn in kg_link_new.LINK_STEPS])
        self.assertEqual(len({c.kwargs["json"]["p_since"] for c in post.call_args_list}), 1)
        self.assertEqual([out[f] for f, _ in kg_link_new.LINK_STEPS], [3, 3, 3, 3])

    def test_one_failed_step_does_not_stop_the_rest_and_is_reported(self):
        with self._post({"grm_backfill_wl_fei_since": 500}) as post, self.assertRaises(RuntimeError) as cm:
            kg_link_new.link_db("https://x", "k", 7)
        self.assertEqual(post.call_count, 4)
        self.assertIn("grm_backfill_wl_fei_since HTTP 500", str(cm.exception))
        self.assertIn('"clause_edges": 3', str(cm.exception))

    def test_a_missing_function_is_left_empty(self):
        with self._post({"grm_backfill_finding_clause_mfds_rule_since": 404}):
            self.assertIsNone(kg_link_new.link_db("https://x", "k", 7)["clause_mfds_rule"])

    def test_slow_step_warns_before_the_limit(self):
        buf = io.StringIO()
        with self._post({}), mock.patch("kg_link_new.time.monotonic", side_effect=[0, 1, 1, 7, 7, 8, 8, 9]), redirect_stdout(buf):
            kg_link_new.link_db("https://x", "k", 7)
        self.assertEqual(buf.getvalue().count("::warning::"), 1)
        self.assertIn("grm_backfill_wl_fei_since", buf.getvalue())

    def test_plant_step_runs_after_a_failed_link_step(self):
        for name in ("Link other agencies' records to the same plant", "Link quality check (one line)"):
            step = _WF[_WF.index("- name: " + name):]
            self.assertRegex(step[:400], r"if: \$\{\{ !cancelled\(\) && inputs\.dry_run != 'true'")


class WorkflowAndDocs(unittest.TestCase):
    def test_workflow_shape(self):
        self.assertIn("cron:", _WF)
        self.assertIn("python kg_link_new.py", _WF)
        self.assertIn("python kg_link_health.py", _WF)
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}", _WF)
        self.assertRegex(_WF, r"permissions:\s*\n\s*contents: read")
        self.assertNotRegex(_WF, r"git (push|commit)")
        self.assertNotIn("continue-on-error", _WF)

    def test_dispatch_days_input_defaults_to_7_and_is_sanitized(self):
        self.assertRegex(_WF, r'days:\s*\n\s*description:.*\n\s*required: false\n\s*default: "7"')
        self.assertIn('DAYS="${{ inputs.days }}"', _WF)
        self.assertIn("*[!0-9]*) DAYS=7", _WF)       # schedule/비정수 -> 7
        self.assertIn('ARGS="--days $DAYS"', _WF)
        self.assertIn('default: "true"', _WF)         # dry_run 기본 true 유지

    def test_checklist_covers_required_keys(self):
        doc = (_ROOT / "docs" / "kg_new_source_checklist.md").read_text(encoding="utf-8")
        for key in ("firm_key", "fei", "country_key", "category_code", "cfr_refs", "mfds_refs",
                    "finding_clause", "finding_term", "NODE_TYPES"):
            self.assertIn(key, doc, key)


class SimilarRetryOn5xx(unittest.TestCase):
    """12-03 21:05Z: pg_cron 캐시 갱신과 겹쳐 최소 배치(5건)에서도 500 이 연속 → 실행 통째 실패. 잠시 기다려 재시도한다."""

    @staticmethod
    def _resp(code, body=None):
        r = mock.Mock(); r.status_code = code; r.json.return_value = body or {}
        return r

    def test_transient_500_at_min_batch_recovers_after_wait(self):
        ok = self._resp(200, {"processed": 3, "edges": 2, "pending": 0})
        seq = [self._resp(500), self._resp(500), self._resp(500), ok]  # 30·60·90초 물러난 뒤 성공
        with mock.patch("kg_link_new.requests.post", side_effect=seq),              mock.patch("kg_link_new.time.sleep") as sl:
            out = kg_link_new.link_similar("https://x", "k", 7)
        self.assertEqual(out["processed"], 3)
        sl.assert_called()

    def test_persistent_500_still_raises(self):
        with mock.patch("kg_link_new.requests.post", side_effect=lambda *a, **k: self._resp(500)),              mock.patch("kg_link_new.time.sleep"):
            with self.assertRaises(RuntimeError):
                kg_link_new.link_similar("https://x", "k", 7)


class Gaps1215(unittest.TestCase):
    """12-15 점검: 7일 창 밖으로 밀려난 지적이 영영 연결되지 않던 문제 + 한 단계 실패가 뒤 단계를 막던 문제."""

    ENV = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}

    def test_similar_queue_includes_never_computed_of_any_age(self):
        r = mock.Mock(status_code=200)
        r.json.return_value = {"processed": 0, "edges": 0, "pending": 0}
        with mock.patch("kg_link_new.requests.post", return_value=r) as post:
            kg_link_new.link_similar("https://x", "k", 7)
        self.assertEqual(post.call_args.kwargs["json"]["p_since"], "-infinity")

    def _run(self, argv, **patches):
        base = {
            "link_similar": mock.Mock(return_value=None),
            "link_db": mock.Mock(return_value={}),
            "link_text_clauses": mock.Mock(return_value=0),
            "link_gmp_cert": mock.Mock(return_value=None),
            "fetch_recent_texts": mock.Mock(return_value=[]),
            "write_term_edges": mock.Mock(return_value=0),
        }
        base.update(patches)
        with mock.patch.dict("os.environ", self.ENV, clear=True), \
             mock.patch.multiple("kg_link_new", **base), \
             mock.patch("kg_link_new.kg_fda_std_clause.run", return_value=("", {})), \
             mock.patch("kg_link_new.kg_fda_std_near.run", return_value=""), \
             mock.patch("kg_link_new.kg_product.link_recent", return_value=(0, 0)) as lr, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            rc = kg_link_new.main(argv)
        return rc, base, lr, err.getvalue()

    def test_text_window_is_wider_than_rpc_window(self):
        from datetime import datetime, timedelta, timezone
        rc, m, lr, _ = self._run([])
        self.assertEqual(rc, 0)
        since = datetime.strptime(m["fetch_recent_texts"].call_args.args[2], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - since
        self.assertGreaterEqual(age, timedelta(days=kg_link_new.TEXT_WINDOW_DAYS) - timedelta(minutes=5))
        self.assertEqual(lr.call_args.args[2], m["fetch_recent_texts"].call_args.args[2])

    def test_rpc_failure_does_not_skip_terms_or_similar(self):
        rc, m, lr, err = self._run([], link_db=mock.Mock(side_effect=RuntimeError("grm_link_new_findings HTTP 500")))
        self.assertEqual(rc, 1)                       # 실패는 알린다
        m["fetch_recent_texts"].assert_called_once()  # 그래도 뒤 단계는 돈다
        lr.assert_called_once()
        m["link_similar"].assert_called_once()
        self.assertIn("grm_link_new_findings HTTP 500", err)


class TermCarryover(unittest.TestCase):
    """12-15~22: 45일 창 전량(7,699행)을 매번 다시 보내려다 회차 한도(2,000)에서 한 건도 못 쓰고 매일 실패했다."""

    ENV = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}

    def setUp(self):
        # f0000 이 가장 최근, 번호가 클수록 오래됨 — id 순과 적재 순을 일부러 어긋나게 둔다.
        self.rows = [{"finding_id": f"f{i:04d}", "ingested_at": f"2026-11-{30 - i // 100:02d}T00:00:00+00:00",
                      "text_ko": "본문", "text_orig": ""} for i in range(1500)]
        self.edges = [{"finding_id": r["finding_id"], "term_id": t, "surface": t.upper(), "confidence": 1.0}
                      for r in self.rows for t in ("sop", "gmp", "capa")]  # 4,500
        self.table: dict = {}
        self.posts: list = []
        self.post_status = 201
        self.get_status = 200
        self.get_blips: list = []  # 앞의 요청들이 차례로 받을 상태(일시 오류)
        self.gets = 0

    def _get(self, url, headers=None, params=None, timeout=None):
        assert url.endswith("/finding_term"), url
        ids = set(re.findall(r'"([^"]+)"', params["finding_id"]))
        lo, hi = map(int, headers["Range"].split("-"))
        hit = [{"finding_id": f, "term_id": t, "surface": v[0], "confidence": v[1]}
               for (f, t), v in sorted(self.table.items()) if f in ids]
        self.gets += 1
        r = mock.Mock(status_code=self.get_blips.pop(0) if self.get_blips else self.get_status)
        r.json.return_value = hit[lo:hi + 1]
        return r

    def _post(self, url, headers=None, params=None, json=None, timeout=None):
        assert url.endswith("/finding_term"), url
        assert "ignore-duplicates" in headers["Prefer"]
        self.posts.append(json)
        if self.post_status == 201:
            for e in json:
                self.table.setdefault((e["finding_id"], e["term_id"]), (e["surface"], e["confidence"]))
        return mock.Mock(status_code=self.post_status)

    def _run(self, argv=(), product=None):
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.dict("os.environ", self.ENV, clear=True),
            mock.patch("kg_link_new.requests.get", side_effect=self._get),
            mock.patch("kg_link_new.requests.post", side_effect=self._post),
            mock.patch("grm_cli.time.sleep"),
            mock.patch("kg_link_new.fetch_recent_texts", return_value=self.rows),
            mock.patch("kg_link_new.compute_edges", return_value=(self.edges, {})),
            mock.patch("kg_link_new.kg_product.link_recent", side_effect=product or (lambda *a, **k: (0, 0))),
            redirect_stdout(out), redirect_stderr(err),
        ):
            rc = kg_link_new.main(["--skip-rpc", "--skip-similar", *argv])
        return rc, out.getvalue(), err.getvalue()

    def _sent(self):
        return sum(len(p) for p in self.posts)

    def test_over_limit_carries_over_and_finishes_without_failure(self):
        seen = []
        for want_sent, want_pending in ((2000, 2500), (2000, 500), (500, 0), (0, 0)):
            self.posts = []
            before = dict(self.table)
            rc, out, err = self._run()
            self.assertEqual((rc, err), (0, ""))
            self.assertEqual(self._sent(), want_sent)
            self.assertIn(f"전송 {want_sent:,} · 남음 {want_pending:,}", out)
            self.assertEqual("다음 실행이 이어받음" in out, want_pending > 0)
            self.assertEqual({k: self.table[k] for k in before}, before)  # 앞서 쓴 것은 그대로 남는다
            seen += [(e["finding_id"], e["term_id"]) for p in self.posts for e in p]
        self.assertEqual(len(seen), len(set(seen)))  # 같은 행을 두 번 보내지 않는다
        self.assertEqual(set(seen), {(e["finding_id"], e["term_id"]) for e in self.edges})

    def test_oldest_findings_first_regardless_of_input_order(self):
        self._run()
        first = [(e["finding_id"], e["term_id"]) for p in self.posts for e in p]
        age = {r["finding_id"]: r["ingested_at"] for r in self.rows}
        self.assertEqual(first, sorted(first, key=lambda k: (age[k[0]], *k)))
        self.assertEqual(age[first[0][0]], min(age.values()))
        self.table, self.posts = {}, []
        self.edges.reverse()
        self._run()
        self.assertEqual([(e["finding_id"], e["term_id"]) for p in self.posts for e in p], first)

    def test_changed_and_stale_rows_are_counted_not_touched(self):
        self.edges = self.edges[:3]  # f0000: sop·gmp·capa
        self.table = {("f0000", "sop"): ("표준작업지침서", 1.0), ("f0000", "gmp"): ("GMP", 1.0),
                      ("f0000", "old-term"): ("옛말", 1.0)}
        before = dict(self.table)
        rc, out, _ = self._run()
        self.assertEqual(rc, 0)
        self.assertIn("이미 있음 1 · 빠짐 1 · 표면형 변경(안 고침) 1 · 계산에 없음(안 지움) 1", out)
        self.assertEqual({k: self.table[k] for k in before}, before)
        self.assertEqual([e["term_id"] for p in self.posts for e in p], ["capa"])

    def test_existing_edges_are_read_past_one_page(self):
        # 지적 100건 묶음에 저장된 행이 1,000 을 넘어도 끝까지 읽는다(덜 읽으면 있는 것을 다시 보낸다).
        self.rows = self.rows[:100]
        self.edges = [{"finding_id": r["finding_id"], "term_id": f"t{i}", "surface": "S", "confidence": 1.0}
                      for r in self.rows for i in range(15)]
        self.table = {(e["finding_id"], e["term_id"]): ("S", 1.0) for e in self.edges}
        rc, _, _ = self._run()
        self.assertEqual((rc, self.posts), (0, []))

    def test_write_error_is_still_a_failure(self):
        self.post_status = 500
        rc, _, err = self._run()
        self.assertEqual(rc, 1)
        self.assertIn("finding_term HTTP 500", err)
        self.assertEqual(len(self.posts), 1)  # 첫 실패에서 멈춘다

    def test_read_error_is_still_a_failure_and_writes_nothing(self):
        self.get_status = 500
        rc, _, err = self._run()
        self.assertEqual(rc, 1)
        self.assertIn("finding_term 읽기 HTTP 500", err)
        self.assertEqual(self.posts, [])
        self.assertEqual(self.gets, 1 + kg_link_new.TERM_READ_RETRY)  # 끝없이 되풀이하지 않는다

    def test_transient_read_502_is_retried(self):
        self.get_blips = [502, 502, 200, 503]
        rc, _, err = self._run()
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(self._sent(), grm_cli.BULK_RUN_MAX)

    def test_no_budget_left_is_a_failure_not_a_carryover(self):
        def product(*_a, bulk, **_k):
            bulk.attempted = grm_cli.BULK_RUN_MAX
            return 0, 0
        rc, _, err = self._run(product=product)
        self.assertEqual(rc, 1)
        self.assertIn("한 건도 진행되지 못함", err)

    def test_product_step_keeps_its_share_of_the_budget(self):
        def product(*_a, bulk, **_k):
            bulk.write([{}] * 33, lambda batch, offset: None)
            return 33, 33
        rc, out, _ = self._run(product=product)
        self.assertEqual(rc, 0)
        self.assertEqual(self._sent(), grm_cli.BULK_RUN_MAX - 33)
        self.assertIn("제품군: 엣지 33 · 전송 33", out)

    def test_term_plan_reports_without_writing(self):
        rc, out, _ = self._run(["--term-plan"])
        self.assertEqual((rc, self.posts), (0, []))
        self.assertIn("빠짐 4,500", out)
        self.assertIn("전송 0 · 남음 4,500", out)

    def test_workflow_term_plan_overrides_other_choices(self):
        self.assertIn("term_plan:", _WF)
        self.assertIn('ARGS="--days $DAYS --term-plan"', _WF)
        self.assertLess(_WF.index("--skip-rpc"), _WF.index("--term-plan"))
        self.assertIn("inputs.dry_run != 'true' && inputs.term_plan != 'true'", _WF)


if __name__ == "__main__":
    unittest.main()
