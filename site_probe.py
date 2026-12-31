#!/usr/bin/env python3
"""GRM 사이트 합성 점검(synthetic probe) — 방문자가 실제로 받는 것을 매일 잰다.

## 왜

이 저장소의 워크플로 43개는 전부 **저장소 자신**(골든·워치독·감사)을 검사한다.
`https://grm-solutions.com`(Cloudflare Pages 정적 사이트 + 브라우저에서 anon 키로
부르는 Supabase PostgREST RPC)에서 방문자가 실제로 무엇을 받는지는 아무것도 재지
않는다. 2026-09-02 감사가 이 축을 지적했고, 2026-09-06에는 "관련 사례" RPC
(`findings_similar_to`)가 며칠째 호출의 56%에서 타임아웃 나고 있었는데 화면은 그걸
그냥 "결과 없음"으로 삼켰다 — 저장소 안 어떤 가드도 이걸 볼 수 없었다.

## 무엇을 재는가

1. 정적 페이지 5종(`/`·`/en/`·`/findings/`·`/rss.xml`·`/sitemap.xml`)이 200 을
   주고 최소한의 본문 계약(`<html lang>`·`<loc>` 브리프 항목)을 지키는가.
2. 신선도 — KST 기준 가장 최근에 발행됐어야 할 월요일 브리프(`/briefs/{date}/`)가
   실제로 떠 있는가. 영문판은 지연될 수 있으므로 별도로 warn 만 한다.
3. RPC 지연 — anon 키로 실제 브라우저가 부르는 것과 같은 호출 형태로
   `fda_inspection_stats`·`findings_stats`·`findings_similar_to` 를 불러 2초 초과는
   warn, 3초 초과(anon `statement_timeout`)는 fail 로 본다.
4. 보안 헤더 존재 여부(`strict-transport-security`·`x-frame-options`) — 별도 PR 이
   `_headers` 로 추가할 예정이라 여기서는 부재를 fail 이 아니라 warn 으로만 남긴다.
5. RPC 스냅샷 신선도(085) — 무인자 집계 RPC 7종은 `rpc_snapshot` 표를 읽고, 표가
   낡으면 **원 계산으로 조용히 폴백**한다. 그래서 pg_cron 갱신이 죽어도 화면은 살아
   있고 3)의 지연 점검도 한동안 초록이다 — 폴백 뒤에 숨는 고장을 여기서 밖으로 낸다.
   `rpc_snapshot_status` 로 항목 수와 최고령을 읽어 40분(20분 주기 2회 결손) 초과는
   warn, 2시간 초과·항목 부족·JSON 아님은 fail.

각 점검은 ok|warn|fail 과 경과 초, 한 줄 상세를 기록한다. warn 은 전체를 fail 로
만들지 않는다 — exit 1 은 fail 이 하나라도 있을 때만.

## 고정 finding_id 선택 근거

`findings_similar_to` 지연 점검에는 실재하는 공개 finding_id 가 필요하다.
`web/data/findings_docs.json` 은 `findings_docs_refresh.py` 가 **anon 키**로
`findings_search` RPC 를 불러 만든 파일이고, 그 RPC 가 기대는 공개 게이트
(006/010 마이그레이션 — RLS 정책에 `scope_status = 'ok'` 가 AND 로 걸려 있다)를 통과한
행만 준다. 즉 이 파일에 실린 모든 finding_id 는 **이미** scope_status='ok' 다(파일
스키마 자체에 별도 scope_status 필드가 없는 이유이기도 하다 — anon RLS 가 그 필터를
이미 대신했으므로). 그래서 이 파일의 `documents[0].findings[0]` 을 그대로 골랐다:
document_id=`009ffad3df01`(FDA 경고서한, Lex Inc.), finding_id 는 아래 상수.

## 환경변수

  SITE_BASE_URL       기본 https://grm-solutions.com (끝 슬래시 없이)
  SUPABASE_URL        PostgREST 베이스(`vars.SUPABASE_URL`)
  SUPABASE_ANON_KEY   공개·RLS 로 보호되는 anon 키(`vars.SUPABASE_ANON_KEY`, 사이트도
                      브라우저 번들에 그대로 심는다 — 시크릿이 아니다)
  PROBE_TODAY         선택. ISO 날짜(YYYY-MM-DD) — 테스트/재현용으로 "오늘(KST)" 을
                      덮어쓴다.

CLI: `python site_probe.py [--output probe_report.json] [--timeout 15]`
종료코드: 0 = fail 없음(warn 은 무관) · 1 = fail 1건 이상.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from dataclasses import dataclass
from typing import Any

import requests

from grm_cli import header_ci, normalize_supabase_url

SCHEMA_VERSION = "grm-site-probe/v1"
DEFAULT_SITE_BASE_URL = "https://grm-solutions.com"
DEFAULT_TIMEOUT = 15.0

KST = dt.timezone(dt.timedelta(hours=9))

# anon statement_timeout 이 3초다(웹 RPC 마이그레이션 이력 — 079 findings_similar_perf 등).
# 2초를 넘으면 그 한도에 근접했다는 조기 경보, 3초를 넘으면 실제로 잘리는 지연이다.
RPC_WARN_S = 2.0
RPC_FAIL_S = 3.0

# web/data/findings_docs.json 의 documents[0].findings[0] — 위 "고정 finding_id 선택
# 근거" 참조. document_id=009ffad3df01, agency=FDA(경고서한), firm=Lex Inc.
FIXED_FINDING_ID = "finding-3234e2d59f2c100dedb30684"

# [085] rpc_snapshot — refresh 가 채우는 항목 수(7종 고정: stats·inspector_index·zone_category·
# category_matrix·fda_inspection_stats·cfr_ranking(12)·recent_window(12)).
# [187, 2026-12-14] 갱신이 고정 시각 하루 6회(pg_cron `0 2,5,8,11,14,23 * * *` UTC)로 바뀌었다(종전 20~30분).
# 고정 나이(40분 warn·2시간 fail)를 그대로 두면 14→23시 9시간 공백마다 매일 fail 이 난다(12-13·14 오경보).
# 그래서 나이를 **일정 기준**으로 본다: 지금 기준 마지막 예정 회차 이후 갱신이 없으면 warn(1회 결손),
# 그 앞 회차 이후로도 없으면 fail(2회 연속 결손 = cron 정지 의심). 공개 RPC 의 폴백 창(24h)보다 앞에서 운다.
# 187 의 스케줄을 바꾸면 이 튜플도 같이 바꾼다(tests/test_site_probe.py 가 187 파일과 대조한다).
SNAPSHOT_EXPECTED_ROWS = 7
SNAPSHOT_REFRESH_HOURS_UTC = (2, 5, 8, 11, 14, 23)
SNAPSHOT_SLOT_GRACE_S = 15 * 60   # 정각 기동 지연·계산 시간(최장 ~35s) 여유 — 이 안의 회차는 아직 '예정 전'
SNAPSHOT_FAIL_AGE_S = 24 * 3600   # 일정과 무관한 절대 상한(공개 RPC 폴백 창)
SNAPSHOT_SLOW_CYCLE_RPCS = frozenset({"extraction_gap_by_source"})  # pg_cron `40 */6 * * *`
SNAPSHOT_SLOW_CYCLE_FAIL_AGE_S = 7 * 3600  # 6시간 주기 + 여유 1시간

# [086] findings_search 결과 캐시(findings_search_cache_status). 시드 194행(hot 2 = 기본 목록 ·
# daily 192 = 용어사전 사례 링크). hot 은 20분 갱신이라 스냅샷과 같은 결로 최고령을 보고,
# daily 는 하루 1회라 "신선한 행 수"로 본다 — 신선이 150 아래면 daily 갱신이 죽었거나 086 미적용.
CACHE_MIN_FRESH_ROWS = 150
CACHE_HOT_WARN_AGE_S = 45 * 60
CACHE_HOT_FAIL_AGE_S = 3 * 60 * 60

# [092] 유사 사례 캐시(findings_similar_cache_status). 대상 = 086 검색 캐시에 실린 지적(약 2,200건).
# 20분마다 20초 예산으로 3일 주기 갱신 — 정상이면 대상 거의 전부가 8일 안에 계산돼 있다.
# 90% 아래는 갱신이 밀리는 중(warn), 50% 아래는 cron 사망·092 미적용(fail).
SIMILAR_WARN_RATIO = 0.9
SIMILAR_FAIL_RATIO = 0.5


@dataclass
class CheckResult:
    name: str
    status: str  # ok | warn | fail
    elapsed_s: float
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "elapsed_s": round(self.elapsed_s, 3),
            "detail": self.detail,
        }


def most_recent_published_monday(today: dt.date) -> dt.date:
    """KST 기준 오늘로부터, 이미 발행됐어야 할 가장 최근 월요일 브리프 날짜.

    월요일 브리프는 오후에 뜨므로 오늘이 월요일이면(이른 시각일 수 있어) 이번 주는
    아직 기준으로 삼지 않고 지난주 월요일을 본다. 그 외 요일은 이번 주 월요일이
    이미 최소 하루 전이므로 그대로 쓴다.
    """
    weekday = today.weekday()  # Mon=0 .. Sun=6
    if weekday == 0:
        return today - dt.timedelta(days=7)
    return today - dt.timedelta(days=weekday)


def resolve_today(env: dict[str, str] | None = None) -> dt.date:
    env = os.environ if env is None else env
    override = (env.get("PROBE_TODAY") or "").strip()
    if override:
        return dt.date.fromisoformat(override)
    return dt.datetime.now(KST).date()


def _get(url: str, timeout: float, headers: dict[str, str] | None = None):
    try:
        return requests.get(url, timeout=timeout, **({"headers": headers} if headers else {})), None
    except requests.exceptions.RequestException as exc:  # pragma: no cover - network edge
        return None, exc


def _post(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float):
    try:
        return requests.post(url, headers=headers, json=payload, timeout=timeout), None
    except requests.exceptions.RequestException as exc:  # pragma: no cover - network edge
        return None, exc


def _resp_elapsed(resp: Any) -> float:
    elapsed = getattr(resp, "elapsed", None)
    if elapsed is None:
        return 0.0
    try:
        return elapsed.total_seconds()
    except AttributeError:  # pragma: no cover - defensive
        return 0.0


def _page_check(name: str, url: str, timeout: float, *, body_contains: str | None = None
                ) -> tuple[CheckResult, Any]:
    resp, err = _get(url, timeout)
    if err is not None:
        return CheckResult(name, "fail", 0.0, f"요청 실패: {err}"), None
    elapsed = _resp_elapsed(resp)
    if resp.status_code != 200:
        return CheckResult(name, "fail", elapsed, f"HTTP {resp.status_code}"), resp
    if body_contains is not None and body_contains not in resp.text:
        return CheckResult(name, "fail", elapsed, f"본문에 {body_contains!r} 없음"), resp
    detail = "HTTP 200" + (f", {body_contains!r} 확인" if body_contains else "")
    return CheckResult(name, "ok", elapsed, detail), resp


def _downgrade_fail_to_warn(result: CheckResult, reason: str) -> CheckResult:
    if result.status != "fail":
        return result
    return CheckResult(result.name, "warn", result.elapsed_s, f"{result.detail} ({reason})")


def check_header_present(name: str, resp: Any, header_name: str) -> CheckResult:
    if resp is None:
        return CheckResult(name, "warn", 0.0, "GET / 실패로 헤더를 확인할 수 없음")
    value = header_ci(dict(resp.headers), header_name)
    if value:
        return CheckResult(name, "ok", 0.0, f"{header_name}: {value}")
    return CheckResult(name, "warn", 0.0, f"{header_name} 헤더 없음(_headers 배선 별도 PR 예정)")


# [2026-09-10 재시도] 첫 실측에서 findings_stats 가 콜드 상태에서 한 번 500, findings_similar_to 가
# 3.58s 로 잡혔다가 30초 뒤엔 정상이었다. 하루 1회 프로브가 그런 블립으로 이슈를 열면 경보가
# 잡음이 되므로, RPC 검사가 fail 이면 RETRY_SLEEP_S 뒤 **한 번만** 다시 재고 두 번째 결과를
# 채택한다(단 상세에 1차 결과를 남겨 콜드 지연이 반복되는지 추적할 수 있게 한다).
# 두 번 연속 fail 이어야 fail 이다. 테스트는 RETRY_SLEEP_S 를 0 으로 패치한다.
RETRY_SLEEP_S = 15.0


def check_rpc(name: str, base_url_norm: str | None, anon_key: str, rpc_name: str,
              payload: dict[str, Any], timeout: float, *,
              warn_s: float = RPC_WARN_S, fail_s: float = RPC_FAIL_S) -> CheckResult:
    first = _check_rpc_once(name, base_url_norm, anon_key, rpc_name, payload, timeout,
                            warn_s=warn_s, fail_s=fail_s)
    if first.status != "fail" or base_url_norm is None or not anon_key:
        return first
    time.sleep(RETRY_SLEEP_S)
    second = _check_rpc_once(name, base_url_norm, anon_key, rpc_name, payload, timeout,
                             warn_s=warn_s, fail_s=fail_s)
    if second.status != "fail":
        return CheckResult(name, second.status, second.elapsed_s,
                           f"재시도 통과({second.detail}) · 1차 {first.detail}")
    return CheckResult(name, "fail", second.elapsed_s,
                       f"{first.detail} · 재시도도 {second.detail}")


def _check_rpc_once(name: str, base_url_norm: str | None, anon_key: str, rpc_name: str,
                    payload: dict[str, Any], timeout: float, *,
                    warn_s: float = RPC_WARN_S, fail_s: float = RPC_FAIL_S) -> CheckResult:
    if base_url_norm is None:
        return CheckResult(name, "fail", 0.0, "SUPABASE_URL 미설정 또는 https:// 형식 아님")
    if not anon_key:
        return CheckResult(name, "fail", 0.0, "SUPABASE_ANON_KEY 미설정")
    url = f"{base_url_norm}/rest/v1/rpc/{rpc_name}"
    headers = {
        "apikey": anon_key,
        "Authorization": f"Bearer {anon_key}",
        "Content-Type": "application/json",
    }
    resp, err = _post(url, headers, payload, timeout)
    if err is not None:
        return CheckResult(name, "fail", 0.0, f"요청 실패: {err}")
    elapsed = _resp_elapsed(resp)
    if resp.status_code != 200:
        return CheckResult(name, "fail", elapsed, f"HTTP {resp.status_code}")
    if elapsed > fail_s:
        return CheckResult(name, "fail", elapsed,
                           f"{elapsed:.2f}s > {fail_s:.1f}s(anon statement_timeout)")
    if elapsed > warn_s:
        return CheckResult(name, "warn", elapsed, f"{elapsed:.2f}s > {warn_s:.1f}s")
    return CheckResult(name, "ok", elapsed, f"HTTP 200, {elapsed:.2f}s")


def snapshot_age_limits(now: dt.datetime,
                        hours_utc: tuple[int, ...] = SNAPSHOT_REFRESH_HOURS_UTC,
                        grace_s: int = SNAPSHOT_SLOT_GRACE_S) -> tuple[int, int]:
    """(warn 한도, fail 한도) 초 — 마지막 예정 회차·그 앞 회차 이후 지난 시간(+여유).

    `now - grace` 이전의 가장 최근 회차를 due1, 그 앞 회차를 due2 로 둔다. 최고령 스냅샷이
    due1 보다 오래되면 1회 결손(warn), due2 보다 오래되면 2회 연속 결손(fail)."""
    now = now.astimezone(dt.timezone.utc)
    ref = now - dt.timedelta(seconds=grace_s)
    slots: list[dt.datetime] = []
    for day_back in range(0, 3):
        day = (ref - dt.timedelta(days=day_back)).date()
        for h in hours_utc:
            t = dt.datetime(day.year, day.month, day.day, h, tzinfo=dt.timezone.utc)
            if t <= ref:
                slots.append(t)
    slots.sort(reverse=True)
    due1, due2 = slots[0], slots[1]
    slack = 120  # refreshed_at 은 회차 정각 뒤에 찍힌다 — 시계 오차만 흡수
    return (int((now - due1).total_seconds()) + slack, int((now - due2).total_seconds()) + slack)


def check_rpc_snapshot_fresh(name: str, base_url_norm: str | None, anon_key: str,
                             timeout: float, *,
                             expected_rows: int = SNAPSHOT_EXPECTED_ROWS,
                             now: dt.datetime | None = None) -> CheckResult:
    """[085] `rpc_snapshot_status()` 를 읽어 스냅샷이 살아 있는지 본다.

    폴백이 있어 화면은 죽지 않으므로, 이 검사가 없으면 cron 사망을 아무도 모른다.
    항목 수 부족 = refresh 가 중간에 죽었거나 085 미적용 · 최고령 초과 = cron 정지.
    """
    if base_url_norm is None:
        return CheckResult(name, "fail", 0.0, "SUPABASE_URL 미설정 또는 https:// 형식 아님")
    if not anon_key:
        return CheckResult(name, "fail", 0.0, "SUPABASE_ANON_KEY 미설정")
    url = f"{base_url_norm}/rest/v1/rpc/rpc_snapshot_status"
    headers = {
        "apikey": anon_key,
        "Authorization": f"Bearer {anon_key}",
        "Content-Type": "application/json",
    }
    resp, err = _post(url, headers, {}, timeout)
    if err is not None:
        return CheckResult(name, "fail", 0.0, f"요청 실패: {err}")
    elapsed = _resp_elapsed(resp)
    if resp.status_code != 200:
        return CheckResult(name, "fail", elapsed, f"HTTP {resp.status_code}")
    try:
        rows = json.loads(resp.text)
    except (TypeError, ValueError):
        return CheckResult(name, "fail", elapsed, "응답이 JSON 이 아님")
    if not isinstance(rows, list):
        return CheckResult(name, "fail", elapsed, "응답이 배열이 아님")
    if len(rows) < expected_rows:
        return CheckResult(name, "fail", elapsed,
                           f"항목 {len(rows)}/{expected_rows} — refresh 가 중간에 죽었거나 085 미적용")
    # 6시간 주기(pg_cron `40 */6`)로 갱신되는 항목은 20분 주기 기준을 그대로 대면 매일 오경보가 난다(#2084: 최고령 14044s).
    # 그 항목은 자기 주기(6h)+여유 1h 로 따로 본다.
    slow_ages = [int(r.get("age_s") or 0) for r in rows
                 if isinstance(r, dict) and r.get("rpc") in SNAPSHOT_SLOW_CYCLE_RPCS]
    if slow_ages and max(slow_ages) > SNAPSHOT_SLOW_CYCLE_FAIL_AGE_S:
        return CheckResult(name, "fail", elapsed,
                           f"6시간 주기 항목 최고령 {max(slow_ages)}s > {SNAPSHOT_SLOW_CYCLE_FAIL_AGE_S}s(갱신 정지 의심)")
    ages = [int(r.get("age_s") or 0) for r in rows
            if isinstance(r, dict) and r.get("rpc") not in SNAPSHOT_SLOW_CYCLE_RPCS]
    computed = [int(r.get("computed_ms") or 0) for r in rows if isinstance(r, dict)]
    oldest = max(ages) if ages else 0
    slowest = max(computed) if computed else 0
    detail = f"항목 {len(rows)} · 최고령 {oldest}s · 최장 계산 {slowest}ms"
    warn_age_s, fail_age_s = snapshot_age_limits(now or dt.datetime.now(dt.timezone.utc))
    fail_age_s = min(fail_age_s, SNAPSHOT_FAIL_AGE_S)
    if oldest > fail_age_s:
        return CheckResult(name, "fail", elapsed,
                           f"{detail} > {fail_age_s}s(예정 회차 2번 연속 결손 — pg_cron 갱신 정지 의심)")
    if oldest > warn_age_s:
        return CheckResult(name, "warn", elapsed, f"{detail} > {warn_age_s}s(최근 예정 회차 결손)")
    return CheckResult(name, "ok", elapsed, f"{detail} ≤ {warn_age_s}s(최근 예정 회차 이후)")


def check_findings_search_cache_fresh(name: str, base_url_norm: str | None, anon_key: str,
                                      timeout: float, *,
                                      min_fresh_rows: int = CACHE_MIN_FRESH_ROWS,
                                      warn_age_s: int = CACHE_HOT_WARN_AGE_S,
                                      fail_age_s: int = CACHE_HOT_FAIL_AGE_S) -> CheckResult:
    """[086] `findings_search_cache_status()` 를 읽어 검색 캐시가 살아 있는지 본다.

    캐시는 폴백이 있어 죽어도 화면은 느려질 뿐이다 — 그래서 이 검사가 없으면 cron 사망을
    아무도 모른다(085 스냅샷과 같은 이유). 신선 행 부족 = daily 갱신 정지·086 미적용,
    hot 최고령 초과 = 20분 갱신 정지.
    """
    if base_url_norm is None:
        return CheckResult(name, "fail", 0.0, "SUPABASE_URL 미설정 또는 https:// 형식 아님")
    if not anon_key:
        return CheckResult(name, "fail", 0.0, "SUPABASE_ANON_KEY 미설정")
    url = f"{base_url_norm}/rest/v1/rpc/findings_search_cache_status"
    headers = {
        "apikey": anon_key,
        "Authorization": f"Bearer {anon_key}",
        "Content-Type": "application/json",
    }
    resp, err = _post(url, headers, {}, timeout)
    if err is not None:
        return CheckResult(name, "fail", 0.0, f"요청 실패: {err}")
    elapsed = _resp_elapsed(resp)
    if resp.status_code != 200:
        return CheckResult(name, "fail", elapsed, f"HTTP {resp.status_code}")
    try:
        st = json.loads(resp.text)
    except (TypeError, ValueError):
        return CheckResult(name, "fail", elapsed, "응답이 JSON 이 아님")
    if not isinstance(st, dict):
        return CheckResult(name, "fail", elapsed, "응답이 객체가 아님")
    rows = int(st.get("rows") or 0)
    fresh = int(st.get("fresh") or 0)
    hot_age = int(st.get("hot_oldest_age_s") or 0)
    errors = int(st.get("errors") or 0)
    table_mb = int(st.get("table_bytes") or 0) / 1_000_000
    detail = f"행 {rows} · 신선 {fresh} · hot 최고령 {hot_age}s · 오류 {errors} · {table_mb:.1f} MB"
    if fresh < min_fresh_rows:
        return CheckResult(name, "fail", elapsed,
                           f"{detail} — 신선 {fresh}/{min_fresh_rows} 미만(daily 갱신 정지 또는 086 미적용)")
    if hot_age > fail_age_s:
        return CheckResult(name, "fail", elapsed, f"{detail} > {fail_age_s}s(hot 갱신 정지 의심)")
    if hot_age > warn_age_s:
        return CheckResult(name, "warn", elapsed, f"{detail} > {warn_age_s}s(hot 갱신 2회 결손)")
    return CheckResult(name, "ok", elapsed, detail)


# [2026-11-13 ⑤ RPC 시간초과 진단] findings_similar_to 500 4건이 전부 이 감시기였다 — 고정 id 가 092 캐시 밖이라
# 늘 원 계산(콜드면 3초 벽)을 밟았다. 감시 대상 id 를 findings_similar_cache 안(신선한 행)에서 고른다.
# 그 표는 anon·authenticated 에 막혀 있어(092 revoke) service 키로만 읽는다 — 키가 없거나 조회가 실패하면
# 기존 고정 id + 명시 경고로 돌아간다(조용한 강등 금지). 키는 요청 헤더에만 쓰고 출력에 싣지 않는다.
SIMILAR_CACHE_FRESH_DAYS = 8  # 092 findings_similar_to 가 캐시를 믿는 기간과 같다


def pick_similar_probe_target(base_url_norm: str | None, service_key: str, fallback_id: str,
                              timeout: float, *, now: dt.datetime | None = None) -> tuple[str, str | None]:
    """(감시 대상 finding_id, 폴백 사유). 사유가 None 이면 id 는 092 캐시 안에서 골랐다."""
    if base_url_norm is None:
        return fallback_id, "SUPABASE_URL 미설정 — 고정 id 로 점검(캐시 밖일 수 있음)"
    if not service_key:
        return fallback_id, ("SUPABASE_SERVICE_ROLE_KEY 미설정 — 캐시를 읽지 못해 고정 id 로 점검"
                             "(캐시 밖이면 콜드 지연이 경보로 보인다)")
    cutoff = ((now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=SIMILAR_CACHE_FRESH_DAYS))
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    params = {"select": "finding_id", "refreshed_at": f"gt.{cutoff.strftime('%Y-%m-%dT%H:%M:%SZ')}",
              "order": "refreshed_at.desc", "limit": "1"}
    try:
        resp = requests.get(f"{base_url_norm}/rest/v1/findings_similar_cache", headers=headers,
                            params=params, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        return fallback_id, f"유사 사례 캐시 조회 실패({type(exc).__name__}) — 고정 id 로 점검"
    if resp.status_code != 200:
        return fallback_id, f"유사 사례 캐시 조회 HTTP {resp.status_code} — 고정 id 로 점검"
    try:
        rows = json.loads(resp.text)
    except (TypeError, ValueError):
        return fallback_id, "유사 사례 캐시 응답이 JSON 이 아님 — 고정 id 로 점검"
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        fid = str(rows[0].get("finding_id") or "").strip()
        if fid:
            return fid, None
    return fallback_id, "신선한 유사 사례 캐시 행 없음 — 고정 id 로 점검"


def check_findings_similar_cache_fresh(name: str, base_url_norm: str | None, anon_key: str,
                                       timeout: float, *,
                                       service_key: str = "",
                                       warn_ratio: float = SIMILAR_WARN_RATIO,
                                       fail_ratio: float = SIMILAR_FAIL_RATIO) -> CheckResult:
    """[092] `findings_similar_cache_status()` — 유사 사례 캐시가 대상을 덮고 있는지 본다.

    캐시는 폴백이 있어 비어도 버튼은 느려질 뿐이다 — 그래서 이 검사가 없으면 cron 사망을 모른다.
    판정은 행 수가 아니라 **대상 중 신선한 비율**이다(행은 남아 있어도 낡을 수 있다).

    [2026-12-16] service 키가 있으면 그 키로 부른다. 이 함수는 방문자 경로가 아닌 운영 관측용인데, 대상
    목록을 검색 캐시(27 MB jsonb)에서 매번 뽑아 **콜드 버퍼일 때 2.8초**가 걸린다(따뜻하면 0.12초). anon 의
    statement_timeout 3초에 걸려 HTTP 500 이 나면(12-14·12-16) 신선도를 아예 못 본다. 판정 기준(50%·90%)은
    그대로다. 키가 없으면 종전처럼 anon 으로 부른다.
    """
    if base_url_norm is None:
        return CheckResult(name, "fail", 0.0, "SUPABASE_URL 미설정 또는 https:// 형식 아님")
    key = service_key or anon_key
    if not key:
        return CheckResult(name, "fail", 0.0, "SUPABASE_ANON_KEY 미설정")
    url = f"{base_url_norm}/rest/v1/rpc/findings_similar_cache_status"
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    resp, err = _post(url, headers, {}, timeout)
    if err is not None:
        return CheckResult(name, "fail", 0.0, f"요청 실패: {err}")
    elapsed = _resp_elapsed(resp)
    if resp.status_code != 200:
        return CheckResult(name, "fail", elapsed, f"HTTP {resp.status_code}")
    try:
        st = json.loads(resp.text)
    except (TypeError, ValueError):
        return CheckResult(name, "fail", elapsed, "응답이 JSON 이 아님")
    if not isinstance(st, dict):
        return CheckResult(name, "fail", elapsed, "응답이 객체가 아님")
    target = int(st.get("target") or 0)
    fresh = int(st.get("fresh_target") or 0)
    table_mb = int(st.get("table_bytes") or 0) / 1_000_000
    if target <= 0:
        return CheckResult(name, "fail", elapsed, "대상 0 — 086 검색 캐시가 비었거나 092 미적용")
    ratio = fresh / target
    detail = f"대상 {target} · 신선 {fresh} ({ratio:.0%}) · {table_mb:.1f} MB"
    if ratio < fail_ratio:
        return CheckResult(name, "fail", elapsed, f"{detail} < {fail_ratio:.0%}(갱신 정지 의심)")
    if ratio < warn_ratio:
        return CheckResult(name, "warn", elapsed, f"{detail} < {warn_ratio:.0%}(갱신 밀림)")
    return CheckResult(name, "ok", elapsed, detail)


# 로그인 점검에 쓰는 가짜 표. 모양은 맞지만 발급된 적이 없다 — 회원 주소·비밀번호·회원 자료를 쓰지 않는다.
LOGIN_FAKE_TOKEN = "grmprobe0000"


def check_login(name: str, base_url_norm: str | None, anon_key: str, timeout: float) -> CheckResult:
    """로그인 서버가 살아 있고 회원 DB 까지 닿는지 본다. 메일이 나가는 길(가입·재설정)은 부르지 않는다.

    ① 공개 설정에서 이메일 로그인이 켜져 있는지 ② 가짜 로그인 표를 내면 '그런 표 없음'(400)이 오는지.
    ②의 답은 DB 를 찾아봐야 나온다. 실제 비밀번호 로그인은 시험하지 않는다.
    """
    first = _check_login_once(name, base_url_norm, anon_key, timeout)
    if first.status != "fail" or base_url_norm is None or not anon_key:
        return first
    time.sleep(RETRY_SLEEP_S)
    second = _check_login_once(name, base_url_norm, anon_key, timeout)
    if second.status != "fail":
        return CheckResult(name, second.status, second.elapsed_s, f"재시도 통과({second.detail}) · 1차 {first.detail}")
    return CheckResult(name, "fail", second.elapsed_s, f"{first.detail} · 재시도도 {second.detail}")


def _check_login_once(name: str, base_url_norm: str | None, anon_key: str, timeout: float) -> CheckResult:
    if base_url_norm is None or not anon_key:
        return CheckResult(name, "warn", 0.0, "SUPABASE_URL 또는 SUPABASE_ANON_KEY 미설정 — 확인하지 못함")
    headers = {"apikey": anon_key, "Content-Type": "application/json"}

    def body(resp: Any) -> dict[str, Any]:
        try:
            data = json.loads(resp.text)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    resp, err = _get(f"{base_url_norm}/auth/v1/settings", timeout, {"apikey": anon_key})
    if err is not None:
        return CheckResult(name, "fail", 0.0, f"설정 요청 실패: {type(err).__name__}")
    if resp.status_code != 200:
        return CheckResult(name, "fail", _resp_elapsed(resp), f"설정 HTTP {resp.status_code}")
    if (body(resp).get("external") or {}).get("email") is not True:
        return CheckResult(name, "fail", _resp_elapsed(resp), "이메일 로그인이 꺼져 있음")
    resp, err = _post(f"{base_url_norm}/auth/v1/token?grant_type=refresh_token", headers,
                      {"refresh_token": LOGIN_FAKE_TOKEN}, timeout)
    if err is not None:
        return CheckResult(name, "fail", 0.0, f"확인 요청 실패: {type(err).__name__}")
    elapsed, code = _resp_elapsed(resp), body(resp).get("error_code")
    if resp.status_code == 400 and code == "refresh_token_not_found":
        return CheckResult(name, "ok", elapsed, "로그인 서버와 회원 DB 응답 확인")
    if resp.status_code in (400, 429):   # 서버는 답했다. 답의 모양이 바뀌었거나 요청이 몰린 것이라 멈춤으로 보지 않는다.
        return CheckResult(name, "warn", elapsed, f"HTTP {resp.status_code} — 회원 DB 응답은 확인하지 못함")
    return CheckResult(name, "fail", elapsed, f"HTTP {resp.status_code}")


# 방문자가 겪는 멈춤으로 보는 점검. 여기 없는 점검(파일·표지·자료 신선도)이 실패하면 할 일로만 남는다.
STOP_CHECKS = {
    "site": ("GET / (ko)", "GET /en/ (en)", "GET /findings/", "최신 브리프 GET "),
    "search": ("RPC findings_search(", "RPC findings_stats"),
    "login": ("로그인",),
}


def stop_areas(checks: list[CheckResult]) -> list[str]:
    failed = [c.name for c in checks if c.status == "fail"]
    return [area for area, names in STOP_CHECKS.items() if any(n.startswith(names) for n in failed)]


def checked_areas(checks: list[CheckResult]) -> list[str]:
    """이번 실행에서 정말 확인한 영역. 로그인은 '확인하지 못함'(warn)이면 넣지 않는다."""
    return [area for area, names in STOP_CHECKS.items()
            if (mine := [c for c in checks if c.name.startswith(names)]) and not (area == "login" and any(c.status == "warn" for c in mine))]


def _overall_status(checks: list[CheckResult]) -> str:
    if any(c.status == "fail" for c in checks):
        return "fail"
    if any(c.status == "warn" for c in checks):
        return "warn"
    return "ok"


def run_probe(*, base_url: str, supabase_url: str, anon_key: str, today: dt.date,
              finding_id: str = FIXED_FINDING_ID,
              service_key: str = "",
              timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    base_url = (base_url or DEFAULT_SITE_BASE_URL).rstrip("/")
    checks: list[CheckResult] = []

    # 1) 정적 페이지 + 홈 응답을 재사용하는 보안 헤더 점검(같은 GET 을 두 번 쏘지 않는다)
    home_check, home_resp = _page_check(
        "GET / (ko)", f"{base_url}/", timeout, body_contains='<html lang="ko"')
    checks.append(home_check)
    checks.append(check_header_present(
        "헤더 strict-transport-security", home_resp, "strict-transport-security"))
    checks.append(check_header_present(
        "헤더 x-frame-options", home_resp, "x-frame-options"))

    en_check, _ = _page_check(
        "GET /en/ (en)", f"{base_url}/en/", timeout, body_contains='<html lang="en"')
    checks.append(en_check)

    findings_check, _ = _page_check("GET /findings/", f"{base_url}/findings/", timeout)
    checks.append(findings_check)

    rss_check, _ = _page_check("GET /rss.xml", f"{base_url}/rss.xml", timeout)
    checks.append(rss_check)

    sitemap_check, _ = _page_check(
        "GET /sitemap.xml", f"{base_url}/sitemap.xml", timeout,
        body_contains=f"<loc>{base_url}/briefs/")
    checks.append(sitemap_check)

    # [마케팅 2026-09-28] 구독 확인 도착 페이지와 GMP 용어집 PDF — 사이트 어디에도 링크되지
    # 않고(구독 확인 메일로만 간다) 배포 스텝도 비차단이라, 끊겨도 화면에서는 아무도 모른다.
    # 확인 메일이 약속한 자료가 살아 있는지 매일 본다.
    welcome_check, _ = _page_check(
        "GET /welcome/", f"{base_url}/welcome/", timeout,
        body_contains="grm-gmp-glossary.pdf")
    checks.append(welcome_check)
    glossary_pdf_check, _ = _page_check(
        "GET 용어집 PDF", f"{base_url}/files/grm-gmp-glossary.pdf", timeout)
    checks.append(glossary_pdf_check)
    # 확인 메일이 싣는 표지 그림 — 끊기면 메일에 깨진 그림이 뜬다.
    glossary_cover_check, _ = _page_check(
        "GET 용어집 표지", f"{base_url}/files/grm-gmp-glossary-cover.png", timeout)
    checks.append(glossary_cover_check)
    # [2026-12-22] 회신 질문지 — 구독 확인을 마친 화면이 받기 버튼으로 약속한 파일.
    checklist_pdf_check, _ = _page_check(
        "GET 회신 질문지 PDF", f"{base_url}/files/grm-483-reply-checklist.pdf", timeout)
    checks.append(checklist_pdf_check)

    # 2) 신선도 — 가장 최근에 발행됐어야 할 월요일 브리프
    monday = most_recent_published_monday(today)
    date_str = monday.isoformat()

    brief_check, _ = _page_check(
        f"최신 브리프 GET /briefs/{date_str}/", f"{base_url}/briefs/{date_str}/", timeout)
    checks.append(brief_check)

    brief_en_check, _ = _page_check(
        f"최신 브리프(EN) GET /en/briefs/{date_str}/",
        f"{base_url}/en/briefs/{date_str}/", timeout)
    checks.append(_downgrade_fail_to_warn(brief_en_check, "영문판은 지연될 수 있음"))

    # 3) RPC 지연(anon 키, 브라우저와 같은 호출 형태)
    base_norm = normalize_supabase_url(supabase_url) if supabase_url else None
    checks.append(check_rpc(
        "RPC fda_inspection_stats", base_norm, anon_key, "fda_inspection_stats", {}, timeout))
    checks.append(check_rpc(
        "RPC findings_stats", base_norm, anon_key, "findings_stats", {}, timeout))
    # [2026-11-09 #1365] 고정 id(FIXED_FINDING_ID)는 092 캐시 대상 밖이라 늘 원 계산(079) 경로를 잰다
    # (콜드 첫 호출만 3s 초과). 그래서 폴백일 때는 fail 이 아니라 warn 으로 남긴다.
    # [2026-11-13 ⑤] service 키가 있으면 대상 id 를 092 캐시 안에서 골라 방문자 경로(캐시 적중)를 잰다 —
    # 이 경우는 정상 판정(fail 가능). 키·조회가 없으면 고정 id + 경고 행(조용한 강등 금지).
    similar_id, similar_fallback = pick_similar_probe_target(
        base_norm, service_key, finding_id, timeout)
    if similar_fallback is None:
        checks.append(check_rpc(
            "RPC findings_similar_to", base_norm, anon_key, "findings_similar_to",
            {"p_finding_id": similar_id, "p_limit": 5}, timeout))
    else:
        checks.append(CheckResult("유사 사례 감시 대상 선택", "warn", 0.0, similar_fallback))
        checks.append(_downgrade_fail_to_warn(check_rpc(
            "RPC findings_similar_to", base_norm, anon_key, "findings_similar_to",
            {"p_finding_id": similar_id, "p_limit": 5}, timeout),
            "캐시 밖 원 계산 경로 — 콜드 첫 호출 지연, 방문자 경로는 캐시 신선도 점검이 본다"))

    # 4) [085] 스냅샷 신선도 — 폴백이 가리는 cron 사망을 밖으로 낸다
    checks.append(check_rpc_snapshot_fresh(
        "RPC 스냅샷 신선도(rpc_snapshot_status)", base_norm, anon_key, timeout))

    # 5) [086] 검색 캐시 — 첫 화면이 매번 쏘는 기본 목록의 가용성·지연 + 캐시 신선도
    checks.append(check_rpc(
        "RPC findings_search(기본 목록)", base_norm, anon_key, "findings_search", {}, timeout))
    checks.append(check_findings_search_cache_fresh(
        "RPC 검색 캐시 신선도(findings_search_cache_status)", base_norm, anon_key, timeout))

    # 6) [092] 유사 사례 캐시 — 대상 중 신선한 비율
    checks.append(check_findings_similar_cache_fresh(
        "RPC 유사 사례 캐시 신선도(findings_similar_cache_status)", base_norm, anon_key, timeout,
        service_key=service_key))

    # 7) 로그인
    checks.append(check_login("로그인", base_norm, anon_key, timeout))

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": dt.datetime.now(KST).isoformat(),
        "site_base_url": base_url,
        "most_recent_monday_kst": date_str,
        "finding_id": finding_id,
        "similar_probe_finding_id": similar_id,
        "overall": _overall_status(checks),
        "stop_areas": stop_areas(checks),
        "checked_areas": checked_areas(checks),
        "checks": [c.to_dict() for c in checks],
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"### GRM Site Probe — {report['generated_at']} (전체: `{report['overall']}`)",
        "",
        "| 점검 | 상태 | 경과(s) | 상세 |",
        "|---|---|---|---|",
    ]
    for c in report["checks"]:
        detail = str(c["detail"]).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {c['name']} | `{c['status']}` | {c['elapsed_s']:.2f} | {detail} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    # 저장소 관례(tests/test_cli_stdout_encoding.py): 좁은 콘솔 인코딩(cp949 등)에서도
    # 한글·특수문자 출력이 죽지 않게 한다.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--output", default="probe_report.json",
                    help="JSON 리포트 저장 경로(비우면 저장하지 않음)")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                    help="요청 1건당 타임아웃(초)")
    args = ap.parse_args(argv)

    base_url = os.environ.get("SITE_BASE_URL") or DEFAULT_SITE_BASE_URL
    supabase_url = os.environ.get("SUPABASE_URL", "")
    anon_key = os.environ.get("SUPABASE_ANON_KEY", "")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    today = resolve_today()

    report = run_probe(
        base_url=base_url, supabase_url=supabase_url, anon_key=anon_key,
        today=today, service_key=service_key, timeout=args.timeout)

    print(render_markdown(report))

    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

    return 1 if report["overall"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
