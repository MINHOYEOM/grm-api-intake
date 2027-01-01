#!/usr/bin/env python3
"""site_probe.py(라이브 사이트 합성 점검) 테스트 — 실 네트워크 접촉 없음.

모든 HTTP 는 `site_probe.requests.get`/`.post` 를 모킹해 대체한다(tests/
test_watchlist_notify_service.py 의 `_FakeResponse` 관용구와 동형). 덮는 것:
  · 전부 ok → main() exit 0 · 표에 fail 행 없음
  · /findings/ 500 → 그 점검만 fail(전체도 fail)
  · RPC 지연 2.5s → warn · 3.5s → fail(anon statement_timeout 3s 경계)
  · 월요일 계산 — PROBE_TODAY 가 월/화/일요일(KST)일 때 기대 날짜
  · 영문 브리프 부재 → warn(fail 아님, 전체도 ok 유지)
  · 보안 헤더 부재 → warn(fail 아님)
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

import site_probe
site_probe.RETRY_SLEEP_S = 0.0

BASE = "https://grm-solutions.com"
SUPABASE = "https://example.supabase.co"
CACHE_URL = f"{SUPABASE}/rest/v1/findings_similar_cache"
SVC_KEY = "svc-secret-key-123"
LOGIN_SETTINGS = f"{SUPABASE}/auth/v1/settings"
LOGIN_TOKEN = f"{SUPABASE}/auth/v1/token?grant_type=refresh_token"


class FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "", headers=None,
                elapsed_s: float = 0.05):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self.elapsed = dt.timedelta(seconds=elapsed_s)


def _dispatch(mapping: dict[str, FakeResponse]):
    def _side_effect(url, **_kwargs):
        if url not in mapping:
            raise AssertionError(f"stub 에 없는 URL 호출: {url}")
        return mapping[url]
    return _side_effect


def _ok_get_map(today: dt.date, *, base: str = BASE) -> dict[str, FakeResponse]:
    monday = site_probe.most_recent_published_monday(today)
    date_str = monday.isoformat()
    return {
        f"{base}/": FakeResponse(
            200, text='<html lang="ko"><body>home</body></html>',
            headers={"strict-transport-security": "max-age=63072000",
                     "x-frame-options": "DENY"}),
        f"{base}/en/": FakeResponse(200, text='<html lang="en"><body>home</body></html>'),
        f"{base}/findings/": FakeResponse(200, text="findings app shell"),
        f"{base}/rss.xml": FakeResponse(200, text="<rss></rss>"),
        f"{base}/welcome/": FakeResponse(
            200, text='<a href="../files/grm-gmp-glossary.pdf" download>'),
        f"{base}/files/grm-gmp-glossary.pdf": FakeResponse(200, text="%PDF-1.7"),
        f"{base}/files/grm-gmp-glossary-cover.png": FakeResponse(200, text="PNG"),
        f"{base}/files/grm-483-reply-checklist.pdf": FakeResponse(200, text="%PDF-1.7"),
        f"{base}/sitemap.xml": FakeResponse(
            200, text=f"<urlset><url><loc>{base}/briefs/2020-01-01/</loc></url></urlset>"),
        f"{base}/briefs/{date_str}/": FakeResponse(200, text="brief"),
        f"{base}/en/briefs/{date_str}/": FakeResponse(200, text="brief-en"),
        LOGIN_SETTINGS: FakeResponse(200, text='{"external":{"email":true}}'),
    }


def _snapshot_status_text(*, rows: int = 7, oldest_age_s: int = 300,
                          computed_ms: int = 200) -> str:
    """[085] rpc_snapshot_status() 응답 모양 — 항목 배열. 최고령 하나만 oldest_age_s."""
    names = ["findings_stats", "findings_inspector_index", "findings_zone_category",
             "findings_category_matrix", "fda_inspection_stats", "findings_cfr_ranking",
             "findings_recent_window"][:rows]
    items = []
    for i, n in enumerate(names):
        age = oldest_age_s if i == 0 else min(oldest_age_s, 120)
        items.append({"rpc": n, "args": {}, "computed_ms": computed_ms, "age_s": age,
                      "refreshed_at": "2026-09-23T00:00:00+00:00"})
    return json.dumps(items)


def _cache_status_text(*, rows: int = 194, fresh: int = 194, hot_age_s: int = 300,
                       errors: int = 0, table_bytes: int = 20_000_000) -> str:
    """[086] findings_search_cache_status() 응답 모양 — 단일 객체."""
    return json.dumps({"rows": rows, "fresh": fresh, "hot_rows": 2, "hot_oldest_age_s": hot_age_s,
                       "daily_rows": rows - 2, "daily_oldest_age_s": 3600, "errors": errors,
                       "max_computed_ms": 900, "table_bytes": table_bytes})


def _similar_status_text(*, target: int = 2192, fresh: int = 2192) -> str:
    """[092] findings_similar_cache_status() 응답 모양 — 단일 객체."""
    return json.dumps({"target": target, "fresh_target": fresh, "rows": fresh,
                       "oldest_age_s": 3600, "max_computed_ms": 2500, "table_bytes": 6_000_000})


def _ok_post_map(*, supabase: str = SUPABASE) -> dict[str, FakeResponse]:
    return {
        f"{supabase}/rest/v1/rpc/fda_inspection_stats": FakeResponse(200, elapsed_s=0.2),
        f"{supabase}/rest/v1/rpc/findings_stats": FakeResponse(200, elapsed_s=0.3),
        f"{supabase}/rest/v1/rpc/findings_similar_to": FakeResponse(200, elapsed_s=0.4),
        f"{supabase}/rest/v1/rpc/rpc_snapshot_status": FakeResponse(
            200, text=_snapshot_status_text(), elapsed_s=0.1),
        f"{supabase}/rest/v1/rpc/findings_search": FakeResponse(200, elapsed_s=0.3),
        f"{supabase}/rest/v1/rpc/findings_search_cache_status": FakeResponse(
            200, text=_cache_status_text(), elapsed_s=0.1),
        f"{supabase}/rest/v1/rpc/findings_similar_cache_status": FakeResponse(
            200, text=_similar_status_text(), elapsed_s=0.1),
        f"{supabase}/auth/v1/token?grant_type=refresh_token": FakeResponse(
            400, text='{"code":400,"error_code":"refresh_token_not_found"}', elapsed_s=0.1),
    }


class RpcSnapshotFreshnessTest(unittest.TestCase):
    """[085] 스냅샷 신선도 — 폴백이 가리는 cron 사망을 probe 가 밖으로 내는가.

    [187] 갱신이 하루 6회 고정 시각(UTC 2·5·8·11·14·23시)이라 나이는 일정 기준으로 본다 — 마지막 예정
    회차 결손 warn, 2회 연속 결손 fail. 기본 시각 NOW=12:00 UTC: 직전 회차 11시(1h+여유), 그 앞 8시(4h+여유).
    뮤테이션: 검사가 최고령 대신 최연소를 보거나 항목 수를 안 세면 아래가 각각 초록으로 돌아선다.
    """

    NOW = dt.datetime(2026, 12, 15, 12, 0, tzinfo=dt.timezone.utc)

    def _run(self, resp: FakeResponse, now: dt.datetime | None = None):
        with mock.patch("site_probe.requests.post", return_value=resp):
            return site_probe.check_rpc_snapshot_fresh("snap", SUPABASE, "anon-key", 5.0,
                                                       now=now or self.NOW)

    def test_fresh_seven_rows_is_ok(self):
        r = self._run(FakeResponse(200, text=_snapshot_status_text(oldest_age_s=600)))
        self.assertEqual(r.status, "ok")
        self.assertIn("최고령 600s", r.detail)

    def test_missed_latest_slot_is_warn(self):
        r = self._run(FakeResponse(200, text=_snapshot_status_text(oldest_age_s=2 * 3600)))
        self.assertEqual(r.status, "warn")
        self.assertIn("결손", r.detail)

    def test_two_missed_slots_is_fail_even_if_others_fresh(self):
        # 최고령 하나만 낡고 나머지 여섯은 신선 — 최연소를 보면 초록이 되는 함정.
        r = self._run(FakeResponse(200, text=_snapshot_status_text(oldest_age_s=5 * 3600)))
        self.assertEqual(r.status, "fail")
        self.assertIn("정지 의심", r.detail)

    def test_nine_hour_planned_gap_is_not_false_alarm(self):
        # 12-14 19:40Z 실측(최고령 20471s = 14시 회차 뒤 5.7시간) — 종전 2시간 고정 기준은 fail 이었다.
        now = dt.datetime(2026, 12, 14, 19, 41, tzinfo=dt.timezone.utc)
        r = self._run(FakeResponse(200, text=_snapshot_status_text(oldest_age_s=20471)), now)
        self.assertEqual(r.status, "ok")
        # 같은 공백 끝자락(22:50Z, 14시 회차 뒤 8.8시간)도 정상
        now = dt.datetime(2026, 12, 14, 22, 50, tzinfo=dt.timezone.utc)
        r = self._run(FakeResponse(200, text=_snapshot_status_text(oldest_age_s=8 * 3600 + 50 * 60)), now)
        self.assertEqual(r.status, "ok")

    def test_slot_within_grace_is_not_yet_due(self):
        now = dt.datetime(2026, 12, 14, 23, 5, tzinfo=dt.timezone.utc)   # 23시 회차 직후
        r = self._run(FakeResponse(200, text=_snapshot_status_text(oldest_age_s=9 * 3600 + 5 * 60)), now)
        self.assertEqual(r.status, "ok")
        now = dt.datetime(2026, 12, 14, 23, 30, tzinfo=dt.timezone.utc)  # 여유 지남 — 23시 회차 결손
        r = self._run(FakeResponse(200, text=_snapshot_status_text(oldest_age_s=9 * 3600 + 30 * 60)), now)
        self.assertEqual(r.status, "warn")

    def test_missed_14_and_23_slots_is_fail_across_midnight(self):
        now = dt.datetime(2026, 12, 16, 1, 0, tzinfo=dt.timezone.utc)    # 마지막 갱신 전날 11시
        r = self._run(FakeResponse(200, text=_snapshot_status_text(oldest_age_s=14 * 3600)), now)
        self.assertEqual(r.status, "fail")

    def test_limits_follow_migration_187_schedule(self):
        """프로브의 회차 튜플이 187 이 건 pg_cron 스케줄과 같은지 — 한쪽만 바뀌면 오경보·무경보."""
        import re
        sql = (Path(__file__).resolve().parent.parent / "web" / "migrations"
               / "187_cache_refresh_off_peak.sql").read_text(encoding="utf-8")
        m = re.search(r"\('grm-rpc-snapshot-refresh',\s*'0 ([0-9,]+) \* \* \*'", sql)
        self.assertIsNotNone(m)
        self.assertEqual(tuple(int(h) for h in m.group(1).split(",")),
                         site_probe.SNAPSHOT_REFRESH_HOURS_UTC)

    def _with_slow_item(self, age_s: int):
        items = json.loads(_snapshot_status_text(oldest_age_s=300))
        items.append({"rpc": "extraction_gap_by_source", "args": {}, "computed_ms": 15371,
                      "age_s": age_s, "refreshed_at": "2026-12-04T00:40:15+00:00"})
        return FakeResponse(200, text=json.dumps(items))

    def test_six_hour_cycle_item_at_five_hours_is_not_false_alarm(self):
        # #2084: 6시간 주기 항목(extraction_gap_by_source)이 3~5시간 묵은 것은 정상이다.
        r = self._run(self._with_slow_item(18484))
        self.assertEqual(r.status, "ok")

    def test_six_hour_cycle_item_past_seven_hours_is_fail(self):
        r = self._run(self._with_slow_item(7 * 3600 + 60))
        self.assertEqual(r.status, "fail")
        self.assertIn("6시간 주기", r.detail)

    def test_fast_items_still_judged_by_schedule_rule_with_slow_item_present(self):
        items = json.loads(_snapshot_status_text(oldest_age_s=5 * 3600))
        items.append({"rpc": "extraction_gap_by_source", "args": {}, "computed_ms": 1,
                      "age_s": 100, "refreshed_at": "x"})
        r = self._run(FakeResponse(200, text=json.dumps(items)))
        self.assertEqual(r.status, "fail")

    def test_missing_rows_is_fail(self):
        r = self._run(FakeResponse(200, text=_snapshot_status_text(rows=6)))
        self.assertEqual(r.status, "fail")
        self.assertIn("6/7", r.detail)

    def test_non_json_body_is_fail(self):
        r = self._run(FakeResponse(200, text="<html>cloudflare</html>"))
        self.assertEqual(r.status, "fail")

    def test_http_error_is_fail(self):
        r = self._run(FakeResponse(404, text='{"message":"function not found"}'))
        self.assertEqual(r.status, "fail")
        self.assertIn("HTTP 404", r.detail)

    def test_run_probe_includes_snapshot_check(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        post_map = _ok_post_map()
        post_map[f"{SUPABASE}/rest/v1/rpc/rpc_snapshot_status"] = FakeResponse(
            200, text=_snapshot_status_text(oldest_age_s=30 * 3600))   # 24h 절대 상한 — 시각 무관 fail
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(
                base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                today=today, timeout=5.0)
        rows = [c for c in report["checks"] if c["name"].startswith("RPC 스냅샷 신선도")]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "fail")
        self.assertEqual(report["overall"], "fail")


class LoginProbeTest(unittest.TestCase):
    ON = '{"external":{"email":true}}'
    MISS = '{"code":400,"error_code":"refresh_token_not_found"}'

    def _run(self, settings=None, tokens=None):
        settings = settings or FakeResponse(200, text=self.ON)
        tokens = tokens or [FakeResponse(400, text=self.MISS)]
        with mock.patch("site_probe.requests.get", return_value=settings) as g, \
             mock.patch("site_probe.requests.post", side_effect=tokens * (2 if len(tokens) == 1 else 1)) as p:
            r = site_probe.check_login("로그인", SUPABASE, "anon-key", 5.0)
        return r, g, p

    def test_ok_and_touches_only_two_harmless_addresses(self):
        r, g, p = self._run()
        self.assertEqual(r.status, "ok")
        self.assertEqual([c.args[0] for c in g.call_args_list], [LOGIN_SETTINGS])
        self.assertEqual([c.args[0] for c in p.call_args_list], [LOGIN_TOKEN])
        self.assertEqual(p.call_args.kwargs["json"], {"refresh_token": site_probe.LOGIN_FAKE_TOKEN})

    def test_source_has_no_mail_or_member_calls(self):
        src = Path(site_probe.__file__).read_text(encoding="utf-8")
        for bad in ("/auth/v1/signup", "/auth/v1/recover", "/auth/v1/otp", "/auth/v1/magiclink", "/auth/v1/admin", "/auth/v1/user"):
            self.assertNotIn(bad, src)

    def test_down(self):
        for kw in ({"settings": FakeResponse(503)}, {"settings": FakeResponse(200, text='{"external":{"email":false}}')},
                   {"settings": FakeResponse(200, text="<html>")}, {"tokens": [FakeResponse(500, text="db")]},
                   {"tokens": [FakeResponse(200, text="{}")]}):
            self.assertEqual(self._run(**kw)[0].status, "fail", kw)

    def test_answered_differently_is_not_a_stop(self):
        for code in (400, 429):
            self.assertEqual(self._run(tokens=[FakeResponse(code, text="{}")])[0].status, "warn")

    def test_retry_once(self):
        r, _, _ = self._run(tokens=[FakeResponse(500), FakeResponse(400, text=self.MISS)])
        self.assertEqual(r.status, "ok")
        self.assertIn("재시도 통과", r.detail)

    def test_missing_key_is_not_reported_as_login_down(self):
        self.assertEqual(site_probe.check_login("로그인", SUPABASE, "", 5.0).status, "warn")


class StopAreasTest(unittest.TestCase):
    def _report(self, get=None, post=None):
        today = dt.date(2026, 3, 10)
        with mock.patch("site_probe.requests.get", side_effect=_dispatch({**_ok_get_map(today), **(get or {})})), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch({**_ok_post_map(), **(post or {})})):
            return site_probe.run_probe(base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key", today=today, timeout=5.0)

    def test_each_area(self):
        down = FakeResponse(500)
        rpc = f"{SUPABASE}/rest/v1/rpc/"
        for kw, want in (({}, []), ({"get": {f"{BASE}/": down}}, ["site"]), ({"get": {f"{BASE}/findings/": down}}, ["site"]),
                         ({"get": {f"{BASE}/briefs/2026-03-09/": down}}, ["site"]),
                         ({"post": {rpc + "findings_search": down}}, ["search"]), ({"post": {rpc + "findings_stats": down}}, ["search"]),
                         ({"post": {LOGIN_TOKEN: down}}, ["login"]),
                         # 실패지만 방문자가 겪는 멈춤은 아니다
                         ({"get": {f"{BASE}/files/grm-gmp-glossary.pdf": down}}, []),
                         ({"post": {rpc + "rpc_snapshot_status": down}}, []),
                         ({"post": {rpc + "findings_search_cache_status": down}}, [])):
            report = self._report(**kw)
            self.assertEqual(report["stop_areas"], want, kw)
            self.assertEqual(report["overall"] == "fail", bool(kw), kw)
            self.assertEqual(report["checked_areas"], ["site", "search", "login"], kw)   # 멈췄어도 확인은 했다
        # 로그인 서버가 다르게 답하면 '확인함'에 넣지 않는다
        self.assertEqual(self._report(post={LOGIN_TOKEN: FakeResponse(429, text="{}")})["checked_areas"], ["site", "search"])


class GlossaryWelcomeProbeTest(unittest.TestCase):
    """[마케팅 2026-09-28] 구독 확인 도착 페이지·용어집 PDF — 어디에도 링크되지 않아 probe 만 본다."""

    def _report(self, get_map):
        with (
            mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)),
            mock.patch("site_probe.requests.post", side_effect=_dispatch(_ok_post_map())),
        ):
            return site_probe.run_probe(base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                                        today=dt.date(2026, 3, 10), timeout=5.0)

    def _row(self, report, name):
        rows = [c for c in report["checks"] if c["name"] == name]
        self.assertEqual(len(rows), 1, name)
        return rows[0]

    def test_both_ok_when_live(self):
        report = self._report(_ok_get_map(dt.date(2026, 3, 10)))
        self.assertEqual(self._row(report, "GET /welcome/")["status"], "ok")
        self.assertEqual(self._row(report, "GET 용어집 PDF")["status"], "ok")
        self.assertEqual(self._row(report, "GET 용어집 표지")["status"], "ok")
        self.assertEqual(self._row(report, "GET 회신 질문지 PDF")["status"], "ok")

    def test_missing_pdf_fails(self):
        get_map = _ok_get_map(dt.date(2026, 3, 10))
        get_map[f"{BASE}/files/grm-gmp-glossary.pdf"] = FakeResponse(404)
        report = self._report(get_map)
        row = self._row(report, "GET 용어집 PDF")
        self.assertEqual(row["status"], "fail")
        self.assertIn("HTTP 404", row["detail"])

    def test_missing_reply_checklist_fails(self):
        get_map = _ok_get_map(dt.date(2026, 3, 10))
        get_map[f"{BASE}/files/grm-483-reply-checklist.pdf"] = FakeResponse(404)
        self.assertEqual(self._row(self._report(get_map), "GET 회신 질문지 PDF")["status"], "fail")

    def test_welcome_without_pdf_link_fails(self):
        get_map = _ok_get_map(dt.date(2026, 3, 10))
        get_map[f"{BASE}/welcome/"] = FakeResponse(200, text="<html>no link</html>")
        self.assertEqual(self._row(self._report(get_map), "GET /welcome/")["status"], "fail")


class FindingsSearchCacheFreshnessTest(unittest.TestCase):
    """[086] 검색 캐시 신선도 — 폴백이 가리는 cron 사망을 probe 가 밖으로 내는가.

    경계는 site_probe 상수 그대로(신선 150행 · hot 45분 warn · 3시간 fail). 뮤테이션: 검사가
    fresh 대신 rows 를 보거나 hot 최고령을 안 보면 아래가 각각 초록으로 돌아선다.
    """

    def _run(self, resp: FakeResponse):
        with mock.patch("site_probe.requests.post", return_value=resp):
            return site_probe.check_findings_search_cache_fresh("cache", SUPABASE, "anon-key", 5.0)

    def test_fresh_is_ok(self):
        r = self._run(FakeResponse(200, text=_cache_status_text()))
        self.assertEqual(r.status, "ok")
        self.assertIn("신선 194", r.detail)

    def test_hot_two_missed_refreshes_is_warn(self):
        r = self._run(FakeResponse(200, text=_cache_status_text(hot_age_s=50 * 60)))
        self.assertEqual(r.status, "warn")

    def test_hot_four_hours_stale_is_fail(self):
        r = self._run(FakeResponse(200, text=_cache_status_text(hot_age_s=4 * 3600)))
        self.assertEqual(r.status, "fail")
        self.assertIn("정지 의심", r.detail)

    def test_too_few_fresh_rows_is_fail_even_if_rows_present(self):
        # 행은 194 그대로인데 신선이 100 — rows 를 보면 초록이 되는 함정.
        r = self._run(FakeResponse(200, text=_cache_status_text(fresh=100)))
        self.assertEqual(r.status, "fail")
        self.assertIn("100/150", r.detail)

    def test_non_json_body_is_fail(self):
        r = self._run(FakeResponse(200, text="<html>cloudflare</html>"))
        self.assertEqual(r.status, "fail")

    def test_array_body_is_fail(self):
        r = self._run(FakeResponse(200, text="[]"))
        self.assertEqual(r.status, "fail")

    def test_http_error_is_fail(self):
        r = self._run(FakeResponse(404, text='{"message":"function not found"}'))
        self.assertEqual(r.status, "fail")
        self.assertIn("HTTP 404", r.detail)

    def test_run_probe_includes_cache_and_default_search_checks(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        post_map = _ok_post_map()
        post_map[f"{SUPABASE}/rest/v1/rpc/findings_search_cache_status"] = FakeResponse(
            200, text=_cache_status_text(fresh=10))
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(
                base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                today=today, timeout=5.0)
        cache_rows = [c for c in report["checks"] if c["name"].startswith("RPC 검색 캐시 신선도")]
        self.assertEqual(len(cache_rows), 1)
        self.assertEqual(cache_rows[0]["status"], "fail")
        search_rows = [c for c in report["checks"] if c["name"].startswith("RPC findings_search(")]
        self.assertEqual(len(search_rows), 1)
        self.assertEqual(search_rows[0]["status"], "ok")
        self.assertEqual(report["overall"], "fail")


class FindingsSimilarCacheFreshnessTest(unittest.TestCase):
    """[092] 유사 사례 캐시 — 판정은 행 수가 아니라 대상 중 신선한 비율(90% warn · 50% fail).

    뮤테이션: 검사가 rows 를 보면 test_rows_present_but_stale_is_fail 이, 대상 0 을 통과시키면
    test_zero_target_is_fail 이 초록으로 돌아선다.
    """

    def _run(self, resp: FakeResponse):
        with mock.patch("site_probe.requests.post", return_value=resp):
            return site_probe.check_findings_similar_cache_fresh("sim", SUPABASE, "anon-key", 5.0)

    def test_full_coverage_is_ok(self):
        r = self._run(FakeResponse(200, text=_similar_status_text()))
        self.assertEqual(r.status, "ok")
        self.assertIn("100%", r.detail)

    def test_lagging_is_warn(self):
        r = self._run(FakeResponse(200, text=_similar_status_text(fresh=1800)))
        self.assertEqual(r.status, "warn")

    def test_rows_present_but_stale_is_fail(self):
        r = self._run(FakeResponse(200, text=_similar_status_text(fresh=500)))
        self.assertEqual(r.status, "fail")
        self.assertIn("정지 의심", r.detail)

    def test_zero_target_is_fail(self):
        r = self._run(FakeResponse(200, text=_similar_status_text(target=0, fresh=0)))
        self.assertEqual(r.status, "fail")

    def test_http_error_is_fail(self):
        r = self._run(FakeResponse(404, text='{"message":"function not found"}'))
        self.assertEqual(r.status, "fail")

    def test_service_key_is_used_when_given(self):
        """콜드 2.8초가 anon 3초 벽에 걸려 500(12-14·12-16) — service 키가 있으면 그 키로 부른다."""
        with mock.patch("site_probe.requests.post",
                        return_value=FakeResponse(200, text=_similar_status_text(fresh=500))) as post:
            r = site_probe.check_findings_similar_cache_fresh(
                "sim", SUPABASE, "anon-key", 5.0, service_key="svc-key")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer svc-key")
        self.assertEqual(r.status, "fail")          # 판정 기준(50%)은 그대로
        with mock.patch("site_probe.requests.post",
                        return_value=FakeResponse(200, text=_similar_status_text())) as post:
            site_probe.check_findings_similar_cache_fresh("sim", SUPABASE, "anon-key", 5.0)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer anon-key")

    def test_run_probe_includes_similar_cache_check(self):
        today = dt.date(2026, 3, 10)
        post_map = _ok_post_map()
        post_map[f"{SUPABASE}/rest/v1/rpc/findings_similar_cache_status"] = FakeResponse(
            200, text=_similar_status_text(fresh=100))
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(_ok_get_map(today))), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(
                base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                today=today, timeout=5.0)
        rows = [c for c in report["checks"] if c["name"].startswith("RPC 유사 사례 캐시 신선도")]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "fail")
        self.assertEqual(report["overall"], "fail")


class MostRecentPublishedMondayTest(unittest.TestCase):
    def test_monday_uses_last_week(self):
        # 2026-03-09 는 월요일. 오늘이 월요일이면 이번 주가 아니라 지난주 월요일을 쓴다.
        today = dt.date(2026, 3, 9)
        self.assertEqual(today.weekday(), 0)
        self.assertEqual(site_probe.most_recent_published_monday(today),
                         dt.date(2026, 3, 2))

    def test_tuesday_uses_this_week(self):
        # 2026-03-10 은 화요일. 이번 주 월요일(1일 전)을 쓴다.
        today = dt.date(2026, 3, 10)
        self.assertEqual(today.weekday(), 1)
        self.assertEqual(site_probe.most_recent_published_monday(today),
                         dt.date(2026, 3, 9))

    def test_sunday_uses_this_week(self):
        # 2026-03-15 는 일요일. 이번 주 월요일(6일 전)을 쓴다.
        today = dt.date(2026, 3, 15)
        self.assertEqual(today.weekday(), 6)
        self.assertEqual(site_probe.most_recent_published_monday(today),
                         dt.date(2026, 3, 9))


class ResolveTodayTest(unittest.TestCase):
    def test_probe_today_env_overrides(self):
        today = site_probe.resolve_today({"PROBE_TODAY": "2026-03-10"})
        self.assertEqual(today, dt.date(2026, 3, 10))

    def test_no_override_uses_kst_now(self):
        fixed = dt.datetime(2026, 3, 10, 1, 0, tzinfo=site_probe.KST)
        with mock.patch("site_probe.dt.datetime") as mock_dt:
            mock_dt.now.return_value = fixed
            today = site_probe.resolve_today({})
        self.assertEqual(today, dt.date(2026, 3, 10))


class RpcLatencyThresholdTest(unittest.TestCase):
    """anon statement_timeout 은 3초 — 스펙 문구 그대로 2.5s/3.5s 경계를 못박는다."""

    def test_2_5s_is_warn(self):
        resp = FakeResponse(200, elapsed_s=2.5)
        with mock.patch("site_probe.requests.post", return_value=resp):
            result = site_probe.check_rpc(
                "RPC findings_stats", SUPABASE, "anon-key", "findings_stats", {}, 5.0)
        self.assertEqual(result.status, "warn")

    def test_3_5s_is_fail(self):
        resp = FakeResponse(200, elapsed_s=3.5)
        with mock.patch("site_probe.requests.post", return_value=resp):
            result = site_probe.check_rpc(
                "RPC findings_stats", SUPABASE, "anon-key", "findings_stats", {}, 5.0)
        self.assertEqual(result.status, "fail")

    def test_below_2s_is_ok(self):
        resp = FakeResponse(200, elapsed_s=0.4)
        with mock.patch("site_probe.requests.post", return_value=resp):
            result = site_probe.check_rpc(
                "RPC findings_stats", SUPABASE, "anon-key", "findings_stats", {}, 5.0)
        self.assertEqual(result.status, "ok")

    def test_non_200_is_fail_regardless_of_latency(self):
        resp = FakeResponse(500, elapsed_s=0.1)
        with mock.patch("site_probe.requests.post", return_value=resp):
            result = site_probe.check_rpc(
                "RPC findings_stats", SUPABASE, "anon-key", "findings_stats", {}, 5.0)
        self.assertEqual(result.status, "fail")

    def test_missing_anon_key_is_fail_without_network_call(self):
        with mock.patch("site_probe.requests.post") as post:
            result = site_probe.check_rpc(
                "RPC findings_stats", SUPABASE, "", "findings_stats", {}, 5.0)
        post.assert_not_called()
        self.assertEqual(result.status, "fail")


class CheckHeaderPresentTest(unittest.TestCase):
    def test_present_is_ok(self):
        resp = FakeResponse(200, headers={"Strict-Transport-Security": "max-age=1"})
        result = site_probe.check_header_present(
            "헤더 strict-transport-security", resp, "strict-transport-security")
        self.assertEqual(result.status, "ok")

    def test_absent_is_warn_not_fail(self):
        resp = FakeResponse(200, headers={})
        result = site_probe.check_header_present(
            "헤더 x-frame-options", resp, "x-frame-options")
        self.assertEqual(result.status, "warn")

    def test_no_response_is_warn(self):
        result = site_probe.check_header_present(
            "헤더 x-frame-options", None, "x-frame-options")
        self.assertEqual(result.status, "warn")


class RunProbeAllOkTest(unittest.TestCase):
    def test_all_ok_no_fail_rows(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        post_map = _ok_post_map()
        get_map[CACHE_URL] = FakeResponse(200, text=json.dumps([{"finding_id": "finding-cached-1"}]))
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(
                base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                service_key=SVC_KEY, today=today, timeout=5.0)

        self.assertEqual(report["overall"], "ok")
        self.assertEqual(report["similar_probe_finding_id"], "finding-cached-1")
        statuses = {c["status"] for c in report["checks"]}
        self.assertNotIn("fail", statuses)
        table = site_probe.render_markdown(report)
        self.assertNotIn("`fail`", table)

    def test_main_exits_zero_when_all_ok(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        post_map = _ok_post_map()
        env = {
            "SITE_BASE_URL": BASE,
            "SUPABASE_URL": SUPABASE,
            "SUPABASE_ANON_KEY": "anon-key",
            "PROBE_TODAY": today.isoformat(),
        }
        out_path = os.path.join(
            os.path.dirname(__file__), "_site_probe_test_report.json")
        self.addCleanup(lambda: os.path.exists(out_path) and os.remove(out_path))
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = site_probe.main(["--output", out_path])
        self.assertEqual(code, 0)
        self.assertNotIn("`fail`", buf.getvalue())
        self.assertTrue(os.path.exists(out_path))


class RunProbeFindingsDownTest(unittest.TestCase):
    def test_findings_500_is_fail(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        get_map[f"{BASE}/findings/"] = FakeResponse(500, text="Internal Server Error")
        post_map = _ok_post_map()
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(
                base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                today=today, timeout=5.0)

        self.assertEqual(report["overall"], "fail")
        findings_rows = [c for c in report["checks"] if c["name"] == "GET /findings/"]
        self.assertEqual(len(findings_rows), 1)
        self.assertEqual(findings_rows[0]["status"], "fail")


class RunProbeEnglishBriefMissingTest(unittest.TestCase):
    def test_missing_english_brief_is_warn_only(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        monday = site_probe.most_recent_published_monday(today)
        en_url = f"{BASE}/en/briefs/{monday.isoformat()}/"
        get_map[en_url] = FakeResponse(404, text="not found")
        post_map = _ok_post_map()
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(
                base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                today=today, timeout=5.0)

        en_rows = [c for c in report["checks"] if c["name"].startswith("최신 브리프(EN)")]
        self.assertEqual(len(en_rows), 1)
        self.assertEqual(en_rows[0]["status"], "warn")
        # warn 만 있으면 fail 은 아니다 — overall 은 "warn" 으로 승격되지만(관측 가능해야
        # 하므로) exit 코드는 0 이다(아래 exit-code 검증). fail 행은 없어야 한다.
        self.assertEqual(report["overall"], "warn")
        statuses = {c["status"] for c in report["checks"]}
        self.assertNotIn("fail", statuses)
        self.assertEqual(1 if report["overall"] == "fail" else 0, 0)


class SitemapAndRootChecksTest(unittest.TestCase):
    def test_sitemap_missing_briefs_loc_is_fail(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        get_map[f"{BASE}/sitemap.xml"] = FakeResponse(
            200, text="<urlset><url><loc>https://grm-solutions.com/findings/</loc></url></urlset>")
        post_map = _ok_post_map()
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(
                base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                today=today, timeout=5.0)
        sitemap_rows = [c for c in report["checks"] if c["name"] == "GET /sitemap.xml"]
        self.assertEqual(sitemap_rows[0]["status"], "fail")

    def test_root_wrong_lang_attr_is_fail(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        get_map[f"{BASE}/"] = FakeResponse(200, text="<html><body>no lang attr</body></html>")
        post_map = _ok_post_map()
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(
                base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                today=today, timeout=5.0)
        home_rows = [c for c in report["checks"] if c["name"] == "GET / (ko)"]
        self.assertEqual(home_rows[0]["status"], "fail")



class RpcRetryTest(unittest.TestCase):
    """[2026-09-10] RPC 검사는 fail 이면 한 번만 다시 잰다 — 콜드 블립은 통과, 연속 실패만 fail."""

    def _resp(self, status, secs):
        r = mock.Mock()
        r.status_code = status
        r.elapsed = dt.timedelta(seconds=secs)
        r.headers = {}
        r.text = ""
        return r

    def test_transient_500_then_ok_is_ok_with_retry_note(self):
        with mock.patch("site_probe.requests.post", side_effect=[self._resp(500, 0.3), self._resp(200, 0.4)]) as post:
            res = site_probe.check_rpc("rpc", SUPABASE, "anon", "findings_stats", {}, 10.0)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(res.status, "ok")
        self.assertIn("재시도 통과", res.detail)
        self.assertIn("HTTP 500", res.detail)

    def test_slow_then_slow_is_fail(self):
        with mock.patch("site_probe.requests.post", side_effect=[self._resp(200, 3.6), self._resp(200, 3.4)]) as post:
            res = site_probe.check_rpc("rpc", SUPABASE, "anon", "findings_stats", {}, 10.0)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(res.status, "fail")
        self.assertIn("재시도도", res.detail)

    def test_warn_does_not_retry(self):
        with mock.patch("site_probe.requests.post", side_effect=[self._resp(200, 2.5), self._resp(200, 0.1)]) as post:
            res = site_probe.check_rpc("rpc", SUPABASE, "anon", "findings_stats", {}, 10.0)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(res.status, "warn")

class SimilarToUncachedIsWarnTest(unittest.TestCase):
    """[#1365] 캐시 밖 findings_similar_to 지연은 warn 이다(fail 아님) — 다른 RPC 는 그대로 fail."""

    def test_similar_to_500_twice_is_warn_not_fail(self):
        bad = FakeResponse(500, elapsed_s=3.4)
        with mock.patch.object(site_probe, "RETRY_SLEEP_S", 0), \
             mock.patch("site_probe.requests.post", return_value=bad):
            r = site_probe._downgrade_fail_to_warn(site_probe.check_rpc(
                "RPC findings_similar_to", SUPABASE, "anon-key", "findings_similar_to",
                {"p_finding_id": "x", "p_limit": 5}, 5.0), "캐시 밖")
        self.assertEqual(r.status, "warn")
        self.assertIn("HTTP 500", r.detail)

    def test_run_probe_wraps_only_similar_to(self):
        with open(site_probe.__file__, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn('_downgrade_fail_to_warn(check_rpc(\n            "RPC findings_similar_to"', src)
        self.assertNotIn('_downgrade_fail_to_warn(check_rpc(\n        "RPC findings_stats"', src)


class SimilarProbeTargetTest(unittest.TestCase):
    """[⑤] 감시 대상 id 는 092 캐시(신선한 행) 안에서 고른다. 키·조회가 없으면 고정 id + 명시 경고."""

    FALLBACK = "finding-fixed"

    def _pick(self, resp=None, *, key=SVC_KEY, exc=None, base=SUPABASE):
        getter = mock.Mock(return_value=resp, side_effect=exc)
        with mock.patch("site_probe.requests.get", getter):
            return site_probe.pick_similar_probe_target(base, key, self.FALLBACK, 5.0), getter

    def test_picks_id_from_cache_and_queries_fresh_rows_with_service_key(self):
        now = dt.datetime(2026, 11, 13, 0, 0, tzinfo=dt.timezone.utc)
        getter = mock.Mock(return_value=FakeResponse(200, text='[{"finding_id": "finding-cached-9"}]'))
        with mock.patch("site_probe.requests.get", getter):
            got = site_probe.pick_similar_probe_target(SUPABASE, SVC_KEY, self.FALLBACK, 5.0, now=now)
        self.assertEqual(got, ("finding-cached-9", None))
        args, kwargs = getter.call_args
        self.assertEqual(args[0], CACHE_URL)
        self.assertEqual(kwargs["headers"]["apikey"], SVC_KEY)
        self.assertEqual(kwargs["params"]["refreshed_at"], "gt.2026-11-05T00:00:00Z")
        self.assertEqual(kwargs["params"]["select"], "finding_id")

    def test_no_service_key_falls_back_with_explicit_reason_and_no_request(self):
        (fid, why), getter = self._pick(key="")
        self.assertEqual(fid, self.FALLBACK)
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY 미설정", why)
        getter.assert_not_called()

    def test_http_error_and_empty_and_bad_json_fall_back_with_reason(self):
        for resp, frag in ((FakeResponse(401), "HTTP 401"),
                           (FakeResponse(200, text="[]"), "캐시 행 없음"),
                           (FakeResponse(200, text="<html>"), "JSON 이 아님")):
            (fid, why), _ = self._pick(resp)
            self.assertEqual(fid, self.FALLBACK)
            self.assertIn(frag, why)

    def test_network_exception_falls_back_and_never_leaks_key(self):
        import requests
        (fid, why), _ = self._pick(exc=requests.exceptions.ConnectionError(f"boom {SVC_KEY}"))
        self.assertEqual(fid, self.FALLBACK)
        self.assertIn("ConnectionError", why)
        self.assertNotIn(SVC_KEY, why)

    def test_fallback_run_probe_emits_warn_row_and_keeps_similar_warn_only(self):
        today = dt.date(2026, 3, 10)
        post_map = _ok_post_map()
        post_map[f"{SUPABASE}/rest/v1/rpc/findings_similar_to"] = FakeResponse(500, elapsed_s=3.4)
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(_ok_get_map(today))), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                                          today=today, timeout=5.0)
        rows = {c["name"]: c for c in report["checks"]}
        self.assertEqual(rows["유사 사례 감시 대상 선택"]["status"], "warn")
        self.assertEqual(rows["RPC findings_similar_to"]["status"], "warn")
        self.assertEqual(report["similar_probe_finding_id"], site_probe.FIXED_FINDING_ID)

    def test_cached_target_failure_is_real_fail_and_report_has_no_key(self):
        today = dt.date(2026, 3, 10)
        get_map = _ok_get_map(today)
        get_map[CACHE_URL] = FakeResponse(200, text='[{"finding_id": "finding-cached-1"}]')
        post_map = _ok_post_map()
        post_map[f"{SUPABASE}/rest/v1/rpc/findings_similar_to"] = FakeResponse(500, elapsed_s=3.4)
        with mock.patch("site_probe.requests.get", side_effect=_dispatch(get_map)), \
             mock.patch("site_probe.requests.post", side_effect=_dispatch(post_map)):
            report = site_probe.run_probe(base_url=BASE, supabase_url=SUPABASE, anon_key="anon-key",
                                          service_key=SVC_KEY, today=today, timeout=5.0)
        rows = {c["name"]: c for c in report["checks"]}
        self.assertEqual(rows["RPC findings_similar_to"]["status"], "fail")
        self.assertNotIn("유사 사례 감시 대상 선택", rows)
        self.assertNotIn(SVC_KEY, json.dumps(report) + site_probe.render_markdown(report))

    def test_workflow_passes_service_secret(self):
        with open(os.path.join(os.path.dirname(__file__), "..", ".github", "workflows",
                               "grm-site-probe.yml"), encoding="utf-8") as fh:
            self.assertIn("SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}", fh.read())


if __name__ == "__main__":
    unittest.main()
