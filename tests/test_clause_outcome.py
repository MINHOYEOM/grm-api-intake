"""조항별 결과 통계(180 clause_outcome_stat · clause_outcome_refresh.py · web/clause_outcome_page.py). 오프라인.

계산 SQL 은 DB 에서만 돈다 — 여기서는 마이그레이션 텍스트의 구조(창·결합 키·게이트·RLS·cron)를 검사하고,
스냅샷 생성·게이트·뷰·반올림은 가짜 숫자로 검사한다.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))
import clause_outcome_page as pg  # noqa: E402
import clause_outcome_refresh as rf  # noqa: E402

_SQL_PATH = ROOT / "web" / "migrations" / "180_clause_outcome_stat.sql"
_SQL = _SQL_PATH.read_text(encoding="utf-8")
_CODE = "\n".join(l for l in _SQL.splitlines() if not l.strip().startswith("--"))


def _db_row(level="section", key="21 CFR 211.100", n=100, k=20, **kw):
    r = {"level": level, "clause_key": key, "n_insp": n, "n_wl": k, "wilson_lo": 0.13, "wilson_hi": 0.29,
         "base_n": 1000, "base_wl": 100, "window_end": "2025-01-02", "observed_through": "2026-01-02",
         "refreshed_at": "2026-12-01T00:00:00+00:00"}
    r.update(kw)
    return r


class MigrationStructureTest(unittest.TestCase):
    def test_table_closed_to_public_roles(self):
        self.assertIn("create table if not exists public.clause_outcome_stat", _CODE)
        self.assertIn("alter table public.clause_outcome_stat enable row level security", _CODE)
        self.assertIn("revoke all on table public.clause_outcome_stat from public, anon, authenticated", _CODE)
        self.assertNotRegex(_CODE, r"(?i)grant\s+select")
        self.assertNotRegex(_CODE, r"(?i)create\s+policy")

    def test_window_and_join_keys(self):
        # 표본: 최신 실사일 - 365 이하, 실사 = (inspection_id, fei, 종료일) distinct
        self.assertIn("v_end := v_obs - 365", _CODE)
        self.assertIn("c.inspection_end_date <= v_end", _CODE)
        self.assertRegex(_CODE, r"select distinct c\.inspection_id, c\.fei_number as fei, c\.inspection_end_date as ed")
        # 결과: 같은 FEI 의 WL, (종료일, 종료일+365]
        self.assertIn("e.event_kind = 'fda_warning_letter'", _CODE)
        self.assertIn("e.fei is not null", _CODE)
        self.assertIn("wl.event_date > i.ed and wl.event_date <= i.ed + 365", _CODE)
        # 조항: 코드 그대로 + 섹션 두 층, 21 CFR 만
        self.assertIn("'code'::text as level, c.act_cfr_number as clause_key", _CODE)
        self.assertIn("'^21 CFR (\\d+\\.\\d+)'", _CODE)
        self.assertGreaterEqual(_CODE.count("like '21 CFR %'") + _CODE.count("~ '^21 CFR"), 2)

    def test_stats_columns_and_min_sample(self):
        for col in ("rate", "base_rate", "lift", "wilson_lo", "wilson_hi", "window_end", "refreshed_at"):
            self.assertRegex(_CODE, rf"\b{col}\b")
        self.assertIn("1.96", _CODE)
        self.assertIn("(p.n >= 30) as sufficient", _CODE)

    def test_empty_source_does_not_replace(self):
        i_delete = _CODE.index("delete from public.clause_outcome_stat")
        for reason in ("'source_empty'", "'sample_empty'", "'no_clause_rows'"):
            self.assertIn(reason, _CODE)
            self.assertLess(_CODE.index(reason), i_delete, reason)

    def test_function_is_not_exposed_and_cron_weekly(self):
        self.assertIn("revoke all on function public.grm_refresh_clause_outcome() from public, anon, authenticated", _CODE)
        self.assertIn("security invoker", _CODE)
        m = re.search(r"cron\.schedule\('grm-clause-outcome-weekly',\s*'([^']+)',\s*\$c\$(.*?)\$c\$", _CODE, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "10 21 * * 1")
        self.assertIn("set statement_timeout = '120s'", m.group(2))
        self.assertIn("select public.grm_refresh_clause_outcome()", m.group(2))
        self.assertIn("cron.unschedule('grm-clause-outcome-weekly')", _CODE)

    def test_number_is_next_after_179(self):
        nums = sorted(int(p.name[:3]) for p in (ROOT / "web" / "migrations").glob("[0-9][0-9][0-9]_*.sql"))
        self.assertEqual(nums.count(180), 1)


class RoundingTest(unittest.TestCase):
    def test_pct_half_up(self):
        self.assertEqual(pg.pct1(49, 124), "39.5")
        self.assertEqual(pg.pct1(1, 16), "6.3")      # 6.25 → half-up (파이썬 round 는 6.2)
        self.assertEqual(pg.pct1(0, 50), "0.0")
        self.assertEqual(pg.pct1(50, 50), "100.0")
        self.assertEqual(pg.pct1(1, 0), "0.0")

    def test_lift(self):
        self.assertEqual(pg.lift1(40, 100, 10, 100), "4.0")
        self.assertEqual(pg.lift1(5, 100, 0, 100), "")


class SnapshotTest(unittest.TestCase):
    def _rows(self):
        return [_db_row("section", "21 CFR 211.100", 100, 20),
                _db_row("code", "21 CFR 211.100(a)", 80, 18),
                _db_row("code", "21 CFR 211.100(b)", 40, 4),
                _db_row("code", "21 CFR 211.100(c)", 10, 9)]        # 표본 부족 → 빠진다

    def test_build_filters_small_sample_and_validates(self):
        snap = rf.build_snapshot(self._rows())
        self.assertEqual(pg.validate(snap), [])
        self.assertEqual([e["key"] for e in snap["codes"]], ["21 CFR 211.100(a)", "21 CFR 211.100(b)"])
        self.assertEqual(snap["base"], {"n": 1000, "k": 100})
        self.assertEqual((snap["as_of"], snap["window_end"]), ("2026-01-02", "2025-01-02"))

    def test_serialize_roundtrip_and_determinism(self):
        snap = rf.build_snapshot(self._rows())
        text = rf.serialize(snap)
        self.assertEqual(json.loads(text), snap)
        self.assertEqual(text, rf.serialize(rf.build_snapshot(list(reversed(self._rows())))))

    def test_empty_or_mixed_base_rejected(self):
        with self.assertRaises(rf.SnapshotError):
            rf.build_snapshot([_db_row(n=5, k=1)])
        with self.assertRaises(rf.SnapshotError):
            rf.build_snapshot([_db_row(), _db_row("code", "21 CFR 211.100(a)", base_n=999)])

    def test_guard(self):
        new = rf.build_snapshot(self._rows())
        self.assertEqual(rf.guard(new, new), "unchanged")
        self.assertIsNone(rf.guard(None, new))
        big = json.loads(json.dumps(new))
        big["codes"] = big["codes"] * 10
        self.assertIn("감소", rf.guard(big, new))

    def test_fetch_pages_and_filter(self):
        class R:
            def __init__(self, body):
                self.status_code, self._b = 200, body

            def json(self):
                return self._b

        class H:
            def __init__(self):
                self.calls = []
                self.pages = [[_db_row()] * 2, [_db_row()]]

            def get(self, url, params=None, headers=None, timeout=None):
                self.calls.append(params)
                return R(self.pages.pop(0))

        h = H()
        rows = rf.fetch_rows("https://x.supabase.co", "k", http=h, page_size=2)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(c["sufficient"] == "eq.true" for c in h.calls))
        self.assertEqual([c["offset"] for c in h.calls], ["0", "2"])

    def test_main_writes_then_reports_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "co.json"
            args = ["--supabase-url", "https://x.supabase.co", "--service-role-key", "k", "--out", str(out)]
            fetch = lambda b, k: self._rows()  # noqa: E731
            self.assertEqual(rf.main(args, fetch=fetch), 0)
            self.assertIsNotNone(pg.load_snapshot(out))
            self.assertEqual(rf.main(args, fetch=fetch), rf.EXIT_NO_CHANGE)
            self.assertEqual(rf.main(args, fetch=lambda b, k: []), 2)


def _snap():
    def e(key, n, k):
        return {"key": key, "n": n, "k": k, "lo": 0.1, "hi": 0.5}
    return {"schema_version": pg.SCHEMA_VERSION, "source": "S", "as_of": "2026-01-02", "window_end": "2025-01-02",
            "base": {"n": 1000, "k": 100},
            "sections": [e("21 CFR 211.84", 200, 60), e("21 CFR 211.8", 100, 99)],
            "codes": [e("21 CFR 211.84(d)(1)", 100, 40), e("21 CFR 211.84(d)(2)", 40, 8),
                      e("21 CFR 211.84(a)", 29, 20), e("21 CFR 211.84(b)", 60, 30),
                      e("21 CFR 211.840(a)", 80, 70), e("21 CFR 211.8(a)", 90, 80)]}


class ViewTest(unittest.TestCase):
    def test_head_and_subs(self):
        v = pg.clause_view(_snap(), "211.84")
        self.assertEqual((v["head"]["n"], v["head"]["k"], v["head"]["pct"]), (200, 60, "30.0"))
        self.assertEqual(v["base_pct"], "10.0")
        # 비율 내림: (b)=50%, (d)(1)=40%, (d)(2)=20%. (a) 는 표본 29 라 빠지고 211.840·211.8 은 다른 섹션.
        self.assertEqual([r["code"] for r in v["subs"]],
                         ["21 CFR 211.84(b)", "21 CFR 211.84(d)(1)", "21 CFR 211.84(d)(2)"])
        self.assertEqual(v["subs"][1]["lift"], "4.0")

    def test_none_cases(self):
        self.assertIsNone(pg.clause_view(None, "211.84"))
        self.assertIsNone(pg.clause_view(_snap(), "211.99"))
        s = _snap()
        s["sections"] = [{"key": "21 CFR 211.84", "n": 29, "k": 10}]
        s["codes"] = [{"key": "21 CFR 211.84(a)", "n": 29, "k": 10}]
        self.assertIsNone(pg.clause_view(s, "211.84"))
        bad = _snap()
        bad["schema_version"] = "x"
        self.assertIsNone(pg.clause_view(bad, "211.84"))

    def test_subs_only_when_head_missing(self):
        s = _snap()
        s["sections"] = []
        v = pg.clause_view(s, "211.84")
        self.assertIsNone(v["head"])
        self.assertTrue(v["subs"])

    def test_loader_missing_or_broken(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(pg.load_snapshot(Path(d) / "none.json"))
            p = Path(d) / "bad.json"
            p.write_text("{", encoding="utf-8")
            self.assertIsNone(pg.load_snapshot(p))
            p.write_text(json.dumps(_snap()), encoding="utf-8")
            self.assertIsNotNone(pg.load_snapshot(p))

    def test_shipped_snapshot_valid_if_present(self):
        if pg.DATA_FILE.is_file():
            self.assertIsNotNone(pg.load_snapshot())


if __name__ == "__main__":
    unittest.main()
