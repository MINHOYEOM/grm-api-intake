import unittest
from datetime import date, timedelta
from pathlib import Path

from rum_bot_filter import country_spike_tiers, kr_direct_candidate


class KrDirectCandidateTests(unittest.TestCase):
    def setUp(self):
        day = date(2026, 11, 21)
        self.inputs = {
            "snap_date": day,
            "visits": 600,
            "sample_interval": 1,
            "previous_visits": {day - timedelta(days=i): 150 for i in range(1, 8)},
            "countries": {"KR": (560, 1), "US": (40, 1)},
            "referrers": {"(direct)": (580, 1), "example.com": (20, 1)},
        }

    def candidate(self, **changes):
        return kr_direct_candidate(**(self.inputs | changes))

    def test_580_direct_visits_at_exact_share_and_baseline_thresholds(self):
        self.assertEqual(self.candidate(), 540)

    def test_rejects_marginals_whose_overlap_misses_share_by_one(self):
        self.assertIsNone(self.candidate(countries={"KR": (559, 1), "US": (41, 1)}))

    def test_500_overlap_floor_is_inclusive(self):
        history = dict.fromkeys(self.inputs["previous_visits"], 125)
        self.assertEqual(self.candidate(visits=500, previous_visits=history,
                                        countries={"KR": (500, 1)},
                                        referrers={"(direct)": (500, 1)}), 500)
        self.assertIsNone(self.candidate(visits=500, previous_visits=history,
                                         countries={"KR": (499, 1), "US": (1, 1)},
                                         referrers={"(direct)": (500, 1)}))

    def test_keeps_non_kr_direct_and_kr_referred_traffic(self):
        self.assertIsNone(self.candidate(countries={"US": (600, 1)}))
        self.assertIsNone(self.candidate(referrers={"example.com": (600, 1)}))

    def test_keeps_incomplete_or_unreconciled_groups(self):
        self.assertIsNone(self.candidate(countries={"KR": (560, 1)}))
        self.assertIsNone(self.candidate(referrers={"(direct)": (601, 1)}))
        self.assertIsNone(self.candidate(referrers={}))

    def test_keeps_sampled_or_unknown_precision_days(self):
        for interval in (None, 2):
            with self.subTest(interval=interval):
                self.assertIsNone(self.candidate(sample_interval=interval))
                self.assertIsNone(self.candidate(countries={"KR": (560, 1), "US": (40, interval)}))
                self.assertIsNone(self.candidate(referrers={"(direct)": (580, interval),
                                                             "example.com": (20, 1)}))

    def test_requires_seven_days_and_ignores_current_future_and_old_rows(self):
        day = self.inputs["snap_date"]
        history = {day - timedelta(days=i): 150 for i in range(1, 7)}
        history.update({day - timedelta(days=29): 0, day: 0, day + timedelta(days=1): 0})
        self.assertIsNone(self.candidate(previous_visits=history))
        history[day - timedelta(days=28)] = 150
        self.assertEqual(self.candidate(previous_visits=history), 540)

    def test_uses_continuous_median_and_keeps_days_below_four_times_baseline(self):
        history = dict.fromkeys(self.inputs["previous_visits"], 151)
        day = self.inputs["snap_date"]
        for offset in range(1, 5):
            history[day - timedelta(days=offset)] = 150
        self.assertEqual(self.candidate(previous_visits=history), 540)
        history[day - timedelta(days=8)] = 151  # median = 150.5
        self.assertIsNone(self.candidate(previous_visits=history))


class CountrySpikeTierTests(unittest.TestCase):
    """188 나라 규칙 — 2026-12-10 SG 사례와 같은 모양의 합성 자료."""

    def setUp(self):
        self.day = date(2026, 12, 10)
        self.days = {self.day - timedelta(days=i) for i in range(1, 29)}
        self.hist = {
            "SG": {d: (1 if i % 2 else 0) for i, d in enumerate(sorted(self.days))},
            "KR": {d: 50 for d in self.days},
            "US": {d: 8 for d in self.days},
        }
        self.direct_hist = {d: 70 for d in self.days}

    def tiers(self, **changes):
        args = {
            "snap_date": self.day,
            "countries": {"SG": (132, 1.0), "KR": (44, 1.0), "US": (17, 1.0)},
            "country_history": self.hist,
            "history_days": self.days,
            "direct_visits": 200,
            "direct_history": self.direct_hist,
        }
        return country_spike_tiers(**(args | changes))

    def test_sg_spike_with_direct_spike_is_cut_with_excess_over_baseline(self):
        self.assertEqual(self.tiers(), {"SG": ("cut", 131)})

    def test_spike_without_direct_surge_is_only_watched(self):
        self.assertEqual(self.tiers(direct_visits=80), {"SG": ("watch", 131)})

    def test_corroboration_boundary_is_inclusive_at_60_percent(self):
        need = 70 + 0.6 * 131  # 148.6 -> 149 passes, 148 does not
        self.assertEqual(self.tiers(direct_visits=149)["SG"][0], "cut")
        self.assertEqual(self.tiers(direct_visits=int(need))["SG"][0], "watch")

    def test_kr_is_never_cut_however_large(self):
        self.assertEqual(self.tiers(countries={"KR": (900, 1.0)}), {})

    def test_real_markets_without_a_spike_are_untouched(self):
        self.assertEqual(self.tiers(countries={"US": (17, 1.0), "KR": (44, 1.0)}), {})
        # US 3x baseline is only watched even with a direct surge
        self.assertEqual(self.tiers(countries={"US": (30, 1.0)}), {"US": ("watch", 22)})

    def test_ten_x_boundary_and_minimum_visits(self):
        self.assertEqual(self.tiers(countries={"SG": (20, 1.0)})["SG"][0], "cut")   # 20 >= 10*2
        self.assertEqual(self.tiers(countries={"SG": (19, 1.0)}), {})              # below 20 visits
        self.assertEqual(self.tiers(countries={"US": (80, 1.0)})["US"][0], "cut")   # 80 >= 10*8
        self.assertEqual(self.tiers(countries={"US": (79, 1.0)})["US"][0], "watch")

    def test_sampled_days_and_short_history_are_skipped(self):
        self.assertEqual(self.tiers(countries={"SG": (132, 10.0)}), {})
        short = set(sorted(self.days)[-13:])
        self.assertEqual(self.tiers(history_days=short), {})

    def test_two_spiking_countries_share_one_direct_surge(self):
        out = self.tiers(countries={"SG": (132, 1.0), "CN": (60, 1.0)}, direct_visits=70 + 200)
        self.assertEqual(out["SG"][0], "cut")
        self.assertEqual(out["CN"][0], "cut")
        out = self.tiers(countries={"SG": (132, 1.0), "CN": (60, 1.0)}, direct_visits=70 + 100)
        self.assertEqual({v[0] for v in out.values()}, {"watch"})


class CountrySpikeMigrationTests(unittest.TestCase):
    SQL = (Path(__file__).resolve().parents[1] / "web" / "migrations"
           / "188_rum_country_spike_filter.sql").read_text(encoding="utf-8")

    def test_thresholds_match_python_mirror(self):
        for needle in ("r.country <> 'KR'", "r.visits >= 20", "c.visits >= 3 * greatest(c.baseline, 2)",
                       "c.visits >= 10 * greatest(c.baseline, 2)", "d.direct_excess >= 0.6 * d.e_day",
                       "c.baseline_days >= 14", "coalesce(r.sample_interval, 1) < 2"):
            self.assertIn(needle, self.SQL)

    def test_all_clean_views_apply_the_same_cut_tier(self):
        for view in ("rum_daily_clean", "rum_country_daily_clean", "rum_referrer_daily_clean",
                     "rum_device_daily_clean"):
            body = self.SQL.split(f"create or replace view public.{view} ")[1].split("create or replace")[0]
            self.assertIn("rum_anomaly_countries", body, view)
            self.assertIn("tier = 'cut'", body, view)
            self.assertIn("rum_anomaly_days", body, view)

    def test_summary_reports_capped_countries_and_keeps_old_keys(self):
        body = self.SQL.split("function public.rum_anomaly_summary")[1]
        for key in ("'excluded_days'", "'capped_paths'", "'capped_countries'", "'basis'"):
            self.assertIn(key, body)


class ExcessMergeMigrationTests(unittest.TestCase):
    """216 — 경로·나라 초과분을 더하지 않고 큰 쪽만 뺀다. 실제 실행은 tests/sql/rum_excess_merge.sql."""

    MIG = Path(__file__).resolve().parents[1] / "web" / "migrations"
    SQL = (MIG / "216_rum_excess_merge.sql").read_text(encoding="utf-8")
    DOWN = (MIG / "rollback" / "216_rum_excess_merge_down.sql").read_text(encoding="utf-8")

    @staticmethod
    def _view(sql, name):
        return sql.split(f"create or replace view public.{name} ")[1].split(";\n")[0]

    def test_all_three_views_subtract_the_same_merged_excess(self):
        self.assertIn("greatest(coalesce(p.excess, 0), coalesce(c.excess, 0))", self._view(self.SQL, "rum_anomaly_excess"))
        for view in ("rum_daily_clean", "rum_referrer_daily_clean", "rum_device_daily_clean"):
            body = self._view(self.SQL, view)
            self.assertIn("join public.rum_anomaly_excess k", body, view)
            self.assertNotIn("rum_anomaly_paths", body, view)
            self.assertNotIn("rum_anomaly_countries", body, view)
            self.assertIn("security_invoker = true", body, view)

    def test_rollback_restores_the_188_bodies(self):
        old = CountrySpikeMigrationTests.SQL
        for view in ("rum_daily_clean", "rum_referrer_daily_clean", "rum_device_daily_clean"):
            self.assertEqual(self._view(self.DOWN, view), self._view(old, view), view)
        fn = "create or replace function public.rum_anomaly_summary"
        self.assertEqual(self.DOWN.split(fn)[1].split("$$;")[0], old.split(fn)[1].split("$$;")[0])

    def test_summary_carries_the_marker_readers_look_for(self):
        self.assertIn("'excess_merge', 'max'", self.SQL)
