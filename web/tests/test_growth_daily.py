"""성장 일보 v2 · 주간 검색 개선 리포트(135) — 판독 규칙과 마이그레이션 계약.

규칙을 고정하는 이유: 보고는 매일 사람이 아닌 Routine 이 만든다. 아래 규칙이 조용히 풀리면
같은 오보가 돌아온다 — 급증일을 성장으로 읽기, Brevo globalStats 클릭을 사람 수로 읽기,
추정값 표시 누락, 구글 노출 급락을 놓치기.
"""
from __future__ import annotations

import io
import json
import pathlib
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
ROOT = WEB_DIR.parent
sys.path.insert(0, str(WEB_DIR))
import growth_daily as gd  # noqa: E402  (web/growth_daily.py)

MIG = WEB_DIR / "migrations" / "135_growth_daily_v2.sql"


def _trend(values, start="2026-10-25", si=1.0):
    import datetime as dt
    d0 = dt.date.fromisoformat(start)
    return [{"date": (d0 + dt.timedelta(days=i)).isoformat(), "visits": v, "page_views": v,
             "sample_interval": si} for i, v in enumerate(values)]


TREND = _trend([23, 72, 78, 86, 47, 64, 12, 4085, 98, 190, 71, 99, 50, 55])


def _payload(**over):
    p = {
        "version": 2, "report_date": "2026-11-07",
        "growth": {
            "report_date": "2026-11-07",
            "day": {"best_visits": 55, "best_visits_sample_interval": 1.0},
            "trend_14d": TREND,
            "funnel": {"day": {"submits": 1}, "this_week_submits": 7},
            "referrers": {"day": [{"group": "direct", "visits": 44}, {"group": "naver", "visits": 11}],
                          "this_week": [{"group": "naver", "visits": 173}, {"group": "google", "visits": 8}]},
            "newsletter": {"latest": {"total": 31, "snap_date": "2026-11-08", "blacklisted": 0},
                           "delta_since_previous": 0, "delta_7d": 4},
            "countries": {"day": [{"country": "KR", "label": "한국", "visits": 40},
                                  {"country": "US", "label": "미국", "visits": 15}]},
            "data_quality": {"rum_latest_date": "2026-11-07", "rum_present_on_date": True},
            "week_compare": {"this_week": {"visits": 4648}, "prev_week": {"visits": 382}},
        },
        "search": {"connected": True, "report_date": "2026-11-04",
                   "day": {"clicks": 0, "impressions": 4},
                   "week_compare": {"this_week": {"clicks": 6, "impressions": 26}},
                   "top_queries": [], "data_quality": {"latest_date": "2026-11-04", "lag_days": 4}},
        "pages": {"day": [{"path": "/", "zone": "홈", "visits": 2}], "week": []},
        "mail": {"latest_weekly": {"name": "GRM Weekly Brief — 2026-11-02 (No.20)", "delivered": 29,
                                   "list_unique_clicks": None, "link_clicks": 8,
                                   "global_unique_clicks": 913, "links_top": [{"url": "/briefs/2026-11-02/", "clicks": 7}],
                                   "fb_up": 0, "fb_down": 0, "sent_at_kst": "2026-11-02 17:46"},
                 "recent": [], "unsubscriptions_14d": 0, "latest_capture_kst": "2026-11-08 05:21"},
    }
    p.update(over)
    return p


class SpikeRuleTest(unittest.TestCase):
    def test_bot_burst_day_is_a_spike_and_normal_days_are_not(self):
        self.assertEqual(gd.spike_dates(TREND), {"2026-11-01"})

    def test_monday_publish_bump_is_not_a_spike(self):
        # 11-03 의 190 은 평소의 2.7배 — 발행 효과일 수 있으니 빼지 않는다.
        self.assertNotIn("2026-11-03", gd.spike_dates(TREND))

    def test_small_sites_need_absolute_floor(self):
        # 중앙값 2인 날들에서 12 는 6배지만 100 미만 — 급증으로 치지 않는다.
        self.assertEqual(gd.spike_dates(_trend([2, 2, 2, 2, 12, 2, 2])), set())

    def test_week_excludes_spike_but_reports_raw_total(self):
        wk = gd.week_visits(TREND, "2026-11-07", gd.spike_dates(TREND))
        self.assertEqual(wk["total"], 4648)
        self.assertEqual(wk["clean"], 4648 - 4085)
        self.assertEqual(wk["excluded"], ["2026-11-01"])
        self.assertEqual(wk["days"], 7)


class WeekCompareFairnessTest(unittest.TestCase):
    """[12-14] '영문 지적사항 91→40' 오경보 — 7일치와 4일치를 견주고, 직접 방문 급증이 빠진 것을
    검색 유입 감소로 읽었다. 같은 요일 쌍만 비교·유입 성격 분리·미집계일 표시를 고정한다."""

    def test_missing_days_are_listed_not_zero(self):
        trend = [r for r in TREND if r["date"] not in ("2026-11-06", "2026-11-07")]
        self.assertEqual(gd.missing_dates(trend, "2026-11-07"), ["2026-11-06", "2026-11-07"])

    def test_same_weekday_pairs_drop_missing_and_spike_days(self):
        trend = [r for r in TREND if r["date"] != "2026-11-07"]
        sw = gd.same_weekday_compare(trend, "2026-11-07", gd.spike_dates(TREND))
        # 11-07(토) 미집계 · 11-01(일) 급증 → 두 요일 쌍을 뺀 5쌍
        self.assertEqual(sw["pairs"], 5)
        self.assertEqual(sw["this"], 98 + 190 + 71 + 99 + 50)
        self.assertEqual(sw["prev"], 72 + 78 + 86 + 47 + 64)
        self.assertEqual(sorted(sw["dropped"]), sorted(["토", "일"]))

    def test_source_split_separates_search_from_direct(self):
        s = gd.source_split([{"group": "direct", "visits": 187}, {"group": "other_search", "visits": 35},
                             {"group": "google", "visits": 1}, {"group": "teams", "visits": 5}])
        self.assertEqual(s, {"search": 36, "direct": 187, "other": 5})

    def test_rendered_daily_shows_all_three(self):
        p = _payload()
        p["growth"]["trend_14d"] = [r for r in TREND if r["date"] != "2026-11-07"]
        p["growth"]["referrers"]["prev_week"] = [{"group": "naver", "visits": 100}, {"group": "direct", "visits": 50}]
        p["growth"]["week_compare"]["this_week"]["days_with_data"] = 6
        p["growth"]["week_compare"]["prev_week"]["days_with_data"] = 7
        md = gd.render_daily(p)
        self.assertIn("| 11-07(토) | 미집계 | — |", md)
        self.assertIn("같은 요일끼리(5쌍)", md)
        self.assertIn("| 검색 유입(구글·네이버·빙 등) | 181 | 100 | +81% |", md)
        self.assertIn("집계일 수가 다르다(이번 6일 · 직전 7일)", md)


class BotExcludedIsNotMissingTest(unittest.TestCase):
    """139 _clean 보기가 지운 급증일은 '미집계'가 아니라 '급증 제외'로 적는다(#2217 리뷰)."""

    def test_bot_excluded_day_is_labelled_not_missing(self):
        p = _payload()
        p["growth"]["trend_14d"] = [r for r in TREND if r["date"] not in ("2026-11-05", "2026-11-07")]
        p["rum_anomalies"] = {"excluded_days": [{"date": "2026-11-05", "visits": 900, "baseline": 60}]}
        md = gd.render_daily(p)
        self.assertIn("| 11-05(목) | 급증 제외(원래 900) | — |", md)
        self.assertIn("| 11-07(토) | 미집계 | — |", md)
        self.assertIn("미집계일: 11-07 —", md)
        self.assertNotIn("미집계일: 11-05", md)


class ExcludedDaysAreVisibleTest(unittest.TestCase):
    """[12-26] 제외일이 조용히 빠지거나 0 으로 보이지 않고, 같은 봇을 두 번 빼지 않는다."""

    ANOM = {"excluded_days": [{"date": "2026-11-05", "visits": 3000, "baseline": 60}],
            "capped_paths": [{"date": "2026-11-06", "path": "/en/findings/firm/", "visits": 254,
                              "baseline": 4, "excess": 250}],
            "capped_countries": [{"date": "2026-11-06", "country": "SG", "visits": 502, "baseline": 1.5, "excess": 500},
                                 {"date": "2026-11-06", "country": "MY", "visits": 100, "baseline": 0, "excess": 100}]}

    def _p(self, report_date="2026-11-07", anom=None):
        p = _payload(report_date=report_date, rum_anomalies=anom or self.ANOM)
        p["growth"]["trend_14d"] = [dict(r, visits=150, page_views=220) if r["date"] == "2026-11-06" else r
                                    for r in TREND if r["date"] not in ("2026-11-01", "2026-11-05")]
        p["growth"]["week_compare"] = {"this_week": {"start": "2026-11-01", "end": "2026-11-07", "visits": 544},
                                       "prev_week": {"start": "2026-10-25", "end": "2026-10-31", "visits": 382}}
        return p

    def test_overlap_adds_back_only_the_smaller_excess(self):
        p = self._p()
        fixed = gd.fix_overlap(p)
        row = [r for r in fixed["growth"]["trend_14d"] if r["date"] == "2026-11-06"][0]
        self.assertEqual((row["visits"], row["page_views"]), (400, 470))     # 1000 − 600
        self.assertEqual(fixed["growth"]["week_compare"]["this_week"]["visits"], 544 + 250)
        self.assertEqual(fixed["growth"]["week_compare"]["prev_week"]["visits"], 382)
        self.assertEqual(fixed["growth"]["day"]["best_visits"], 55, "겹친 날이 아니면 그대로")
        self.assertEqual([r["visits"] for r in p["growth"]["trend_14d"] if r["date"] == "2026-11-06"], [150],
                         "입력은 바꾸지 않는다")

    def test_overlap_on_report_day_follows_the_measured_source(self):
        p = self._p("2026-11-06")
        p["growth"]["day"] = {"best_visits": 150, "best_visits_source": "totals"}
        self.assertEqual(gd.fix_overlap(p)["growth"]["day"]["best_visits"], 400)
        p["growth"]["day"] = {"best_visits": 400, "best_visits_source": "devices"}
        self.assertEqual(gd.fix_overlap(p)["growth"]["day"]["best_visits"], 400)

    def test_no_correction_when_db_already_merges_or_only_one_rule_hit(self):
        for anom in (dict(self.ANOM, excess_merge="max"), dict(self.ANOM, capped_countries=[]),
                     dict(self.ANOM, capped_paths=[])):
            p = self._p(anom=anom)
            self.assertIs(gd.fix_overlap(p), p)

    def test_week_cell_says_how_many_days_are_out(self):
        md = gd.render_daily(self._p())
        self.assertIn("(자동 접속으로 1일 제외)", md)
        self.assertIn("이번 7일은 자동 접속으로 1일 제외", md)
        self.assertIn("| 11-05(목) | 급증 제외(원래 3,000) | — |", md)
        self.assertIn("제외일 신청은 분자에 남아 있어", md)

    def test_excluded_report_day_is_unknown_not_zero(self):
        p = self._p("2026-11-05")
        p["growth"]["day"] = {"best_visits": None}
        p["growth"]["referrers"]["day"] = []
        md = gd.render_daily(p)
        self.assertIn("방문 자동 접속으로 제외(원래 3,000) · 검색 유입 — ·", md)
        self.assertIn("| 방문 | 자동 접속으로 제외(원래 3,000) |", md)
        self.assertIn("| 네이버 | — | 173 |", md)


class ForeignSkewTest(unittest.TestCase):
    def test_flags_single_foreign_country_over_30pct(self):
        c = gd.foreign_skew([{"country": "US", "visits": 37}, {"country": "KR", "visits": 13}], 55)
        self.assertEqual(c["country"], "US")

    def test_korea_majority_is_not_flagged(self):
        self.assertIsNone(gd.foreign_skew([{"country": "KR", "visits": 40}, {"country": "US", "visits": 15}], 55))

    def test_tiny_days_are_not_judged(self):
        self.assertIsNone(gd.foreign_skew([{"country": "US", "visits": 5}], 6))


class MailClickBasisTest(unittest.TestCase):
    """★globalStats 클릭(11-02 호 72 — 수신 29명)은 어떤 경우에도 헤드라인이 되면 안 된다."""

    def test_list_basis_wins(self):
        v, basis = gd.mail_clicks({"list_unique_clicks": 6, "link_clicks": 8, "global_unique_clicks": 72})
        self.assertEqual(v, 6)
        self.assertIn("목록 기준", basis)

    def test_falls_back_to_link_sum_never_global(self):
        v, basis = gd.mail_clicks({"list_unique_clicks": None, "link_clicks": 8, "global_unique_clicks": 72})
        self.assertEqual(v, 8)
        self.assertIn("링크별", basis)

    def test_global_only_means_no_number(self):
        v, _ = gd.mail_clicks({"global_unique_clicks": 72})
        self.assertIsNone(v)

    def test_rendered_daily_never_shows_global_clicks(self):
        md = gd.render_daily(_payload())
        self.assertNotIn("913", md)
        self.assertIn("8 / 수신 29", md)


class PrecisionTest(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(gd.precision(1.0), "정확")
        self.assertEqual(gd.precision(1.3), "거의 정확")
        self.assertIn("추정", gd.precision(12.5))
        self.assertEqual(gd.precision(None), "추정")

    def test_estimated_days_are_marked_in_trend(self):
        p = _payload()
        p["growth"]["trend_14d"] = _trend([10] * 13 + [80], si=None)
        md = gd.render_daily(p)
        self.assertIn("~80", md)


class RenderDailyTest(unittest.TestCase):
    def test_chain_rows_in_order(self):
        md = gd.render_daily(_payload())
        order = ["| 방문 |", "| 검색으로 들어온 방문 |", "| └ 구글 검색 클릭 |", "| 구독 신청(사이트 폼) |",
                 "| 확정 구독자 |", "| 최근 주간 메일 클릭 |", "| 방문 → 신청 전환 |"]
        pos = [md.index(x) for x in order]
        self.assertEqual(pos, sorted(pos))

    def test_spike_is_excluded_from_week_and_conversion(self):
        md = gd.render_daily(_payload())
        self.assertIn("563 (급증일 2026-11-01 제외 · 포함 시 4,648)", md)
        self.assertIn("1.2%", md)          # 7 ÷ 563
        self.assertIn("⚠급증", md)

    def test_search_visits_count_search_groups_only(self):
        md = gd.render_daily(_payload())
        self.assertIn("| 검색으로 들어온 방문 | 11 | 181 |", md)

    def test_missing_rum_is_not_zero(self):
        p = _payload()
        p["growth"]["data_quality"]["rum_present_on_date"] = False
        self.assertIn("수집되지 않음", gd.render_daily(p))

    def test_card_level_limit_is_stated(self):
        self.assertIn("카드별 클릭은 아직 셀 수 없다", gd.render_daily(_payload()))

    def test_unconnected_search(self):
        p = _payload(search={"connected": False})
        self.assertIn("연동 대기", gd.render_daily(p))


class RenderSearchTest(unittest.TestCase):
    BASE = {"connected": True, "window": {"days": 28, "start": "2026-10-08", "end": "2026-11-04", "min_impressions": 3},
            "totals": {"clicks": 9, "impressions": 217, "pos": 9.2, "prev_clicks": 170, "prev_impressions": 22173},
            "low_ctr_pages": [{"path": "/library/mfds/", "zone": "자료실", "clicks": 0, "impressions": 11, "pos": 6.1}],
            "striking_pages": [], "striking_queries": [],
            "duplicate_paths": [{"path": "/findings/index.html", "impressions": 13, "clicks": 0, "pos": 4.7}],
            "topics": [{"label": "FDA 지적 조항", "query_impressions": 1, "page_impressions": 47, "page_clicks": 1,
                        "queries": [{"query": "21 cfr 211.84"}]}],
            "query_rows": 8, "page_rows": 178, "basis": "b"}

    def test_collapse_alarm_comes_first(self):
        md = gd.render_search(self.BASE)
        self.assertIn("⚠ 구글 노출이 직전 기간의 1.0%", md)
        self.assertLess(md.index("⚠"), md.index("## 1."))

    def test_no_alarm_when_stable(self):
        p = dict(self.BASE, totals=dict(self.BASE["totals"], prev_impressions=250))
        self.assertNotIn("⚠", gd.render_search(p))

    def test_sections(self):
        md = gd.render_search(self.BASE)
        for s in ("`/library/mfds/`", "`/findings/index.html`", "FDA 지적 조항", "21 cfr 211.84"):
            self.assertIn(s, md)

    def test_unconnected(self):
        self.assertIn("연동 대기", gd.render_search({"connected": False}))


class InputShapeTest(unittest.TestCase):
    def test_unwrap_connector_shapes(self):
        p = _payload()
        self.assertEqual(gd.unwrap([{"r": p}])["version"], 2)
        self.assertEqual(gd.unwrap([{"growth_daily_v2": json.dumps(p)}])["version"], 2)
        self.assertEqual(gd.unwrap(p)["version"], 2)

    def test_cli_reads_json_file(self):
        with tempfile.TemporaryDirectory() as td:
            f = pathlib.Path(td) / "g.json"
            f.write_text(json.dumps([{"r": _payload()}], ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = gd.main(["daily", "--json", str(f)])
        self.assertEqual(rc, 0)
        self.assertIn("GRM 성장 일보 — 2026-11-07(토)", buf.getvalue())

    def test_main_guards_stdout_encoding_first(self):
        src = (WEB_DIR / "growth_daily.py").read_text(encoding="utf-8")
        body = src.split("def main(", 1)[1]
        self.assertLess(body.index("reconfigure"), body.index("argparse.ArgumentParser"))


class MigrationContractTest(unittest.TestCase):
    SQL = MIG.read_text(encoding="utf-8")

    def test_additive_only(self):
        low = self.SQL.lower()
        self.assertNotRegex(low, r"\bdrop\s+(table|function|column)")
        for fn in ("growth_daily_report", "gsc_report", "newsletter_campaigns_report"):
            self.assertNotRegex(low, rf"create\s+or\s+replace\s+function\s+public\.{fn}\s*\(")
        self.assertIn("add column if not exists list_unique_clicks", low)

    def test_report_functions_are_service_role_only(self):
        for sig in ("growth_daily_v2(date)", "gsc_search_opportunities(integer, integer)"):
            self.assertIn(f"revoke all on function public.{sig} from public, anon, authenticated", self.SQL)
            self.assertIn(f"grant execute on function public.{sig} to service_role", self.SQL)

    def test_postgres_word_boundary_is_not_backslash_b(self):
        # Postgres ARE 에서 \b 는 백스페이스다 — 단어 경계는 \y.
        code = "\n".join(ln for ln in self.SQL.splitlines() if not ln.lstrip().startswith("--"))
        self.assertNotIn("\\b", code)
        self.assertIn("\\y", code)

    def test_mail_block_reads_list_basis_and_keeps_global_as_reference(self):
        self.assertIn("'list_unique_clicks', w.list_unique_clicks", self.SQL)
        self.assertIn("'global_unique_clicks', w.unique_clicks", self.SQL)


class RoutineInstructionTest(unittest.TestCase):
    """Routine 지시문이 렌더러와 RPC 를 실제로 부르는지 — 지시문만 바뀌고 코드가 안 쓰이는 표류 방지."""

    def test_daily_instruction_uses_v2_and_renderer(self):
        t = (ROOT / "company" / "growth" / "daily-report.md").read_text(encoding="utf-8")
        self.assertIn("select public.growth_daily_v2()", t)
        self.assertIn("web/growth_daily.py daily", t)

    def test_weekly_instruction_is_search_report(self):
        t = (ROOT / "company" / "growth" / "weekly-report.md").read_text(encoding="utf-8")
        self.assertIn("select public.gsc_search_opportunities()", t)
        self.assertIn("web/growth_daily.py search", t)


class RumAnomalyFilter139(unittest.TestCase):
    """139 — 자동 접속 급증 거르기. 11-01 봇 1,312건이 "업체 페이지 1위"를 만든 일이 돌아오지 않게."""

    MIG139 = WEB_DIR / "migrations" / "139_rum_anomaly_filter.sql"
    REPORT_FUNCS = ("growth_daily_report", "growth_weekly_report", "growth_daily_v2", "funnel_zone_report")
    RAW = re.compile(r"\bpublic\.rum_(daily|path_daily|referrer_daily|country_daily|device_daily|referrer_path_daily)\b(?!_)")

    def test_rule_thresholds_are_pinned(self):
        sql = self.MIG139.read_text(encoding="utf-8")
        # 날짜 규칙: ≥200 이고 ≥ 직전 28일 중앙값 × 8 (실측 정상 최대 3.2배 · 11-01 72배)
        self.assertIn("b.visits >= 200 and b.baseline_days >= 7 and b.visits >= 8 * b.baseline", sql)
        # 경로 규칙: ≥100 이고 ≥ 경로 중앙값 × 20
        self.assertIn("p.visits >= 100", sql)
        self.assertIn("c.visits >= 20 * c.baseline", sql)
        for v in ("rum_daily_clean", "rum_path_daily_clean", "rum_referrer_daily_clean",
                  "rum_country_daily_clean", "rum_device_daily_clean", "rum_referrer_path_daily_clean"):
            self.assertIn(f"create or replace view public.{v} with (security_invoker = true)", sql)
        for f in self.REPORT_FUNCS:
            self.assertIn(f, sql)

    def test_later_migrations_keep_reports_on_clean_views(self):
        """139 이후 마이그레이션이 보고 함수를 다시 만들면서 원본 표로 되돌리면 실패한다."""
        for path in sorted((WEB_DIR / "migrations").glob("*.sql")):
            m = re.match(r"(\d+)_", path.name)
            if not m or int(m.group(1)) <= 139:
                continue
            sql = path.read_text(encoding="utf-8")
            for f in self.REPORT_FUNCS:
                for body in re.findall(rf"create\s+or\s+replace\s+function\s+public\.{f}\(.*?\n\$\$;",
                                       sql, flags=re.S | re.I):
                    raw = [x for x in self.RAW.finditer(body)]
                    if f == "growth_daily_report":   # data_quality 블록(적재 사실)만 원본 허용
                        cut = body.find("'rum_present_on_date'")
                        raw = [x for x in raw if cut < 0 or x.start() < cut]
                    self.assertEqual(raw, [], f"{path.name}: {f} 가 원본 RUM 표를 읽는다 — _clean 보기를 써라(139)")

    def test_admin_reads_clean_views(self):
        js = (WEB_DIR / "assets" / "admin.js").read_text(encoding="utf-8")
        for t in ("rum_daily", "rum_referrer_daily", "rum_path_daily"):
            self.assertIn(f'from("{t}_clean")', js)
        self.assertNotIn('from("rum_path_daily")', js)
        # [12-26 대표] 뺀 날도 표에 숫자를 넣는다 — 원본은 그 날들만 읽고, 그 밖의 읽기는 여전히 막는다.
        for t in ("rum_daily", "rum_referrer_daily"):
            reads = [line for line in js.splitlines() if f'from("{t}")' in line]
            self.assertEqual(len(reads), 1, t)
            self.assertIn('.in("snap_date", days)', reads[0])
        self.assertIn('var days = ((res[3].data || {}).excluded_days || [])', js)

    def test_daily_report_says_what_was_excluded(self):
        anom = {"excluded_days": [{"date": "2026-11-01", "visits": 4085, "baseline": 56.5}],
                "capped_paths": [{"date": "2026-11-05", "path": "/findings/firm/", "visits": 300,
                                  "baseline": 2, "excess": 298}]}
        on_day = gd.anomaly_lines(anom, "2026-11-01")
        self.assertTrue(any("자동 접속 급증" in x and "4,085" in x for x in on_day), on_day)
        later = gd.anomaly_lines(anom, "2026-11-07")
        self.assertTrue(any("2026-11-01" in x and "뺐다" in x for x in later), later)
        self.assertTrue(any("/findings/firm/" in x for x in later), later)
        self.assertEqual(gd.anomaly_lines(None, "2026-11-07"), [])
        self.assertEqual(gd.anomaly_lines({"excluded_days": [], "capped_paths": []}, "2026-11-07"), [])
        got = gd.anomaly_lines({"capped_countries": [{"date": "2026-12-10", "country": "SG", "visits": 132,
                                                     "baseline": 0.5, "excess": 131}]}, "2026-12-11")
        self.assertEqual(len(got), 1)
        self.assertIn("SG", got[0])
        self.assertIn("132", got[0])



def _inline(**over):
    q = {"version": 1, "report_date": "2026-11-07", "snapshot_present": True,
         "day": 3, "week": 9, "prev_week": 0,
         "slots": {"top": {"day": 2, "week": 6}, "mid": {"day": 0, "week": 1}, "end": {"day": 1, "week": 2}},
         "zones": [{"zone": "glossary", "slot": "top", "total": 5, "last_at_kst": "2026-11-07 10:12"},
                   {"zone": "clauses", "slot": "end", "total": 0, "last_at_kst": "2026-11-06 09:00"}],
         "paths": []}
    q.update(over)
    return q


class InlineSubscribe161Test(unittest.TestCase):
    """[161] 본문 속 줄형 구독 칸 — 077 band·cta 줄과 합치지 않고 바로 아래 한 줄 + 자리·구역 표."""

    def test_no_inline_input_means_no_inline_row(self):
        md = gd.render_daily(_payload())
        self.assertNotIn("본문 구독 칸", md)

    def test_inline_row_sits_right_under_site_form_row_and_is_not_summed(self):
        md = gd.render_daily(_payload(), _inline())
        lines = md.splitlines()
        i = next(k for k, ln in enumerate(lines) if ln.startswith("| 구독 신청(사이트 폼)"))
        self.assertTrue(lines[i + 1].startswith("| └ 본문 구독 칸(줄형) | 3 | 9 |"), lines[i + 1])
        self.assertIn("### 본문 구독 칸(줄형)", md)
        self.assertIn("| 합계 | 3 | 9 (전주 0) |", md)
        # 누적 0 인 구역은 표에 싣지 않는다
        self.assertIn("| glossary | top | 5 |", md)
        self.assertNotIn("| clauses |", md)

    def test_missing_snapshot_is_flagged_not_read_as_zero(self):
        md = gd.render_daily(_payload(), _inline(snapshot_present=False, day=None, week=None))
        self.assertIn("깔때기 스냅샷이 없다", md)

    def test_cli_inline_file_is_optional_input(self):
        with tempfile.TemporaryDirectory() as td:
            g = pathlib.Path(td) / "g.json"
            q = pathlib.Path(td) / "q.json"
            g.write_text(json.dumps([{"r": _payload()}], ensure_ascii=False), encoding="utf-8")
            q.write_text(json.dumps([{"funnel_inline_report": _inline()}], ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = gd.main(["daily", "--json", str(g), "--inline", str(q)])
        self.assertEqual(rc, 0)
        self.assertIn("└ 본문 구독 칸(줄형)", buf.getvalue())

    def test_migration_161_is_additive_read_only_and_service_role_only(self):
        sql = (WEB_DIR / "migrations" / "161_funnel_inline_report.sql").read_text(encoding="utf-8")
        code = "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--")).lower()
        # 077·135 는 139 가 DB 안에서 본문을 바꿔 썼다 — 파일로 재정의하면 봇 거르기가 풀린다.
        for fn in ("growth_daily_report", "growth_daily_v2", "funnel_bump", "funnel_zone_bump"):
            self.assertNotRegex(code, rf"create\s+or\s+replace\s+function\s+public\.{fn}\s*\(")
        self.assertNotRegex(code, r"\b(insert|update|delete|drop|alter|truncate)\b")
        self.assertIn("stable", code)
        self.assertIn("revoke all on function public.funnel_inline_report(date) from public, anon, authenticated", code)
        self.assertIn("grant execute on function public.funnel_inline_report(date) to service_role", code)
        for key in ("inline_top_submit", "inline_mid_submit", "inline_end_submit"):
            self.assertIn(key, code)

    def test_daily_instruction_passes_inline_report_to_renderer(self):
        t = (ROOT / "company" / "growth" / "daily-report.md").read_text(encoding="utf-8")
        self.assertIn("select public.funnel_inline_report()", t)
        self.assertIn("--inline /tmp/inline.json", t)

if __name__ == "__main__":
    unittest.main()
