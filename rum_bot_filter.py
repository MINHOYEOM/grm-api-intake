"""Read-only evaluation of a potential KR direct-traffic anomaly."""

import math
from collections.abc import Mapping
from datetime import date, timedelta
from statistics import median


def kr_direct_candidate(
    *,
    snap_date: date,
    visits: int,
    sample_interval: float | None,
    previous_visits: Mapping[date, int],
    countries: Mapping[str, tuple[int, float | None]],
    referrers: Mapping[str, tuple[int, float | None]],
) -> int | None:
    """Return the minimum KR direct count for a review candidate, if any.

    Each dimension maps a stored key to its (visits, sample_interval) on the
    same UTC day. History contains raw daily visit totals keyed by UTC date.
    """
    if visits < 500 or sample_interval != 1:
        return None

    for dimension in (countries, referrers):
        if any(interval != 1 for _, interval in dimension.values()):
            return None
        if sum(count for count, _ in dimension.values()) != visits:
            return None

    kr_visits, _ = countries.get("KR", (0, None))
    direct_visits, _ = referrers.get("(direct)", (0, None))
    # At most `visits` members can be in the union of these two groups.
    overlap = max(kr_visits + direct_visits - visits, 0)
    if overlap < 500 or 10 * overlap < 9 * visits:
        return None

    start = snap_date - timedelta(days=28)
    history = [count for day, count in previous_visits.items() if start <= day < snap_date]
    if len(history) < 7 or visits < 4 * median(history):
        return None

    return overlap


# 188 나라 규칙 — web/migrations/188_rum_country_spike_filter.sql 의 rum_anomaly_countries 와 같은 규칙.
# SQL 이 운영 판정이고, 이 함수는 같은 규칙을 단위 시험으로 고정하는 거울이다(상수를 바꾸면 둘 다 바꾼다).
COUNTRY_EXEMPT = frozenset({"KR"})
COUNTRY_MIN_VISITS = 20
COUNTRY_CUT_RATIO = 10
COUNTRY_WATCH_RATIO = 3
COUNTRY_BASELINE_FLOOR = 2
COUNTRY_MIN_BASELINE_DAYS = 14
DIRECT_CORROBORATION = 0.6


def country_spike_tiers(
    *,
    snap_date: date,
    countries: Mapping[str, tuple[int, float | None]],
    country_history: Mapping[str, Mapping[date, int]],
    history_days: set[date],
    direct_visits: int,
    direct_history: Mapping[date, int],
) -> dict[str, tuple[str, int]]:
    """Return {country: (tier, excess)} for countries that spiked on snap_date.

    countries: country -> (visits, sample_interval) for the day.
    country_history: country -> {date: visits}; days with no row count as 0.
    history_days: every date that has a daily visit total (the 28-day window
    denominator). direct_history: date -> (direct) visits, absent = 0.
    tier 'cut' = remove the excess; 'watch' = audit only.
    """
    start = snap_date - timedelta(days=28)
    window = sorted(d for d in history_days if start <= d < snap_date)
    if len(window) < COUNTRY_MIN_BASELINE_DAYS:
        return {}
    spikes: dict[str, tuple[int, float, bool]] = {}
    for country, (visits, interval) in countries.items():
        if country in COUNTRY_EXEMPT or visits < COUNTRY_MIN_VISITS:
            continue
        if interval is not None and interval >= 2:
            continue
        hist = country_history.get(country, {})
        base = median(hist.get(d, 0) for d in window)
        floor = max(base, COUNTRY_BASELINE_FLOOR)
        if visits < COUNTRY_WATCH_RATIO * floor:
            continue
        excess = visits - math.ceil(base)
        spikes[country] = (excess, base, visits >= COUNTRY_CUT_RATIO * floor)
    if not spikes:
        return {}
    e_day = sum(e for e, _, hit in spikes.values() if hit)
    direct_excess = direct_visits - median(direct_history.get(d, 0) for d in window)
    corroborated = direct_excess >= DIRECT_CORROBORATION * e_day
    return {c: ("cut" if hit and corroborated else "watch", e)
            for c, (e, _, hit) in spikes.items()}
