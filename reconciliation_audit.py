#!/usr/bin/env python3
"""주간 커버리지 reconciliation 러너 — Supabase raw_signals 에서 소스별 주간 수집량을
집계해 reconciliation_service 로 이상 낙차를 판정하고 리포트한다(비차단).

[신뢰성 게이트 2026-07-12] 발행 파이프라인과 완전히 분리된 관측 전용 잡. 이상치가
있어도 exit 0(비차단) — GitHub Actions 주석(::warning::)과 STEP_SUMMARY 로만 표면화한다.
서비스키는 로그·예외 메시지에 절대 싣지 않는다(findings_supabase_append 관례 계승).

집계 기준 = ingested_at(우리가 실제로 수집한 시각). published_date 는 지연공개 때문에
"이번 주에 받았나"를 못 나타낸다. 주(週) 버킷은 실행 시각 기준 7일 롤링 윈도우.

낙차가 나온 소스는 매일 원천 대조(source_reconcile) 보고서로 한 번 더 본다. 공식 목록을 읽었고 놓침이
0건이면 원천이 조용한 것이라 안내 줄로 남기고, 보고서가 없거나 조금이라도 모자라면 그대로 경보한다.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from grm_handoff import COVERAGE_SOURCE_LABELS
from reconciliation_service import (
    KNOWN_OUTAGE_ISSUE_TITLES,
    confirmed_by_source_compare,
    detect_coverage_anomalies,
    split_anomalies,
    summarize_url_contamination,
)

_TIMEOUT = 30
_PAGE = 1000
_LOOKBACK_WEEKS = 8


def _fetch_recent_rows(base_url: str, service_key: str, since_iso: str) -> list[dict[str, Any]]:
    """raw_signals 에서 since 이후 (source, ingested_at) 만 페이지네이션으로 전량 취득."""
    url = f"{base_url}/rest/v1/raw_signals"
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        params = {
            "select": "source,ingested_at",
            "ingested_at": f"gte.{since_iso}",
            "order": "ingested_at.asc",
            "limit": str(_PAGE),
            "offset": str(offset),
        }
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=_TIMEOUT)
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"raw_signals 조회 실패: {type(exc).__name__}") from None
        if resp.status_code >= 400:
            raise RuntimeError(f"raw_signals 조회 HTTP {resp.status_code}")
        batch = resp.json() or []
        rows.extend(batch)
        if len(batch) < _PAGE:
            break
        offset += _PAGE
    return rows


def _fetch_all_findings_evidence(base_url: str, service_key: str) -> list[dict[str, Any]]:
    """findings 테이블에서 (source, document_type, evidence_url) 전량 페이지네이션 취득.

    [Fix B — evidence_url 오염 주간 스캔] 주간 잡이라 전량 스캔 허용(2026-07 기준
    ~9.2k 행, 30초 내 — _fetch_recent_rows 와 같은 페이지네이션 골격/_PAGE 재사용).
    주의: findings 행수가 10만 단위로 커지면 여기를 전량 스캔에서 서버측 필터(예:
    updated_at/created_at 기준 최근 N일 증분)로 전환할 것 — raw_signals reconciliation
    이 이미 시간 윈도우로 하는 것과 같은 방식.
    """
    url = f"{base_url}/rest/v1/findings"
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        params = {
            "select": "source,document_type,evidence_url",
            "order": "finding_id.asc",
            "limit": str(_PAGE),
            "offset": str(offset),
        }
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=_TIMEOUT)
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"findings 조회 실패: {type(exc).__name__}") from None
        if resp.status_code >= 400:
            raise RuntimeError(f"findings 조회 HTTP {resp.status_code}")
        batch = resp.json() or []
        rows.extend(batch)
        if len(batch) < _PAGE:
            break
        offset += _PAGE
    return rows


def _fetch_wl_permanent_403(base_url: str, service_key: str) -> list[dict[str, Any]]:
    """회수를 포기한 FDA WL 행(`wl_body_status` = `fetch-403:permanent …`)의 document_id.

    표식은 `backfill_wl_body_recovery.py` 의 영구 403 정책이 남긴다(주 한 줌 — 전량 1쪽)."""
    url = f"{base_url}/rest/v1/raw_signals"
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    params = {
        "select": "document_id",
        "source": "eq.FDA Warning Letter",
        "raw_json": "like.*fetch-403:permanent*",
        "order": "document_id.asc",
        "limit": str(_PAGE),
    }
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=_TIMEOUT)
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"WL 영구 403 조회 실패: {type(exc).__name__}") from None
    if resp.status_code >= 400:
        raise RuntimeError(f"WL 영구 403 조회 HTTP {resp.status_code}")
    return resp.json() or []


def wl_permanent_403_line(rows: list[dict[str, Any]]) -> str:
    """주간 요약 한 줄 — FDA 가 러너 IP 를 계속 막아 본문 회수를 포기한 WL 서한."""
    ids = [str(r.get("document_id") or "") for r in rows if r.get("document_id")]
    if not ids:
        return "- FDA WL 본문 회수 포기(영구 403): 0건"
    shown = ", ".join(ids[:10]) + (" …" if len(ids) > 10 else "")
    return (f"- FDA WL 본문 회수 포기(영구 403): {len(ids)}건 — {shown} "
            "(원문은 fda.gov 에서 직접 확인 · 재시도는 recover-wl 을 doc_ids 로 실행)")


def _bucket_by_week(rows: list[dict[str, Any]], now: datetime
                    ) -> tuple[dict[str, int], dict[str, list[int]]]:
    """(current, history) 반환. current=최근 7일, history[source]=[직전주, 그전주, ...]."""
    # week_index 0 = 최근 7일, 1 = 그 전 7일 ...
    current: dict[str, int] = {}
    per_week: dict[str, dict[int, int]] = {}
    for r in rows:
        source = (r.get("source") or "").strip()
        ts_raw = (r.get("ingested_at") or "").strip()
        if not source or not ts_raw:
            continue
        ts = _parse_iso(ts_raw)
        if ts is None:
            continue
        days_ago = (now - ts).days
        if days_ago < 0:
            days_ago = 0
        week_index = days_ago // 7
        if week_index == 0:
            current[source] = current.get(source, 0) + 1
        elif 1 <= week_index <= _LOOKBACK_WEEKS:
            weeks = per_week.setdefault(source, {})
            weeks[week_index] = weeks.get(week_index, 0) + 1
    # ★[침묵의 0 2026-08-12] 종전엔 `[weeks[i] for i in sorted(weeks)]` 였다 — 수집이 0건인
    # 주는 애초에 행이 없으니 dict 에 키가 없고, 그래서 **무음 주가 이력에서 통째로 빠졌다**.
    # 결과는 두 방향으로 나쁘다: ①중앙값이 "활동한 주들"만의 중앙값이라 기대치가 부풀고
    # ②관측 주 수가 모자라 `_MIN_HISTORY_WEEKS` 미만으로 떨어지면 floor 폴백/skip 으로
    # 새 나간다. 2026-07-13 ISPE '침묵의 0'이 바로 이 모양이었다.
    # 관측이 시작된 주(max)까지만 0 으로 메운다 — 수집 시작 **전**을 0 으로 세면 거꾸로
    # 신생 소스가 매주 발화한다.
    history: dict[str, list[int]] = {}
    for source, weeks in per_week.items():
        first_observed = max(weeks)
        history[source] = [weeks.get(i, 0) for i in range(1, first_observed + 1)]
    return current, history


def _parse_iso(value: str) -> datetime | None:
    v = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        # 날짜만 있는 경우 등 방어
        try:
            dt = datetime.fromisoformat(v[:19])
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def coverage_report_lines(current: dict[str, int],
                          history: dict[str, list[int]]) -> list[str]:
    """소스별 주간 카운트 표 — 사람이 STEP_SUMMARY 에서 읽는 줄들.

    ★[행이 사라지는 사각지대 2026-08-12] 종전엔 `set(current) | set(history)` 만 돌았다.
    #727 이 감시 대상과 0-메움을 고쳤지만 그건 **행이 하나라도 있는** 소스 이야기다.
    창(9주) **전체가 0건**인 소스는 raw 행이 하나도 없어 두 dict 어디에도 키가 안 생기고,
    그래서 **표에서 행 자체가 사라졌다** — 사람이 봐도 "원래 없던 소스인지, 죽어서
    사라졌는지" 구별할 수 없다. 가장 오래 사는 침묵이 정확히 이 모양이다.

    기대 소스는 손으로 적지 않고 **수집 토큰 레지스트리 파생**인 COVERAGE_SOURCE_LABELS
    에서 가져온다(`CoverageSourceLabelCoverageTest` 가 `_SOURCE_TOKEN_TO_NOTION` 과의
    양방향 일치를 잠근다 — 소스를 추가하면 여기까지 자동으로 따라온다).

    ※ 자동 경보(`detect_coverage_anomalies`)의 판정 집합은 건드리지 않는다 — 이건 **사람이
      보는 표**의 문제이고, 창 전체 0건은 baseline 산정 자체가 불가능해 경보 대상이 아니다.
    ※ main() 이 인라인으로 돌던 루프를 순수 함수로 뽑았다 — 인라인이면 네트워크 없이
      검사할 수 없어 테스트가 같은 로직을 복제하게 되고, 그러면 **호출부는 미검사**로 남는다.
    """
    expected = {source for source, _ in COVERAGE_SOURCE_LABELS}
    lines: list[str] = []
    for src in sorted(expected | set(current) | set(history)):
        base = history.get(src, [])
        observed = src in current or src in history
        note = "" if observed else "  ← 창 전체 0건(수집 경로 점검)"
        lines.append(f"- {src}: 이번주 {current.get(src, 0)}건 (과거주 {base}){note}")
    return lines


def find_open_outages(issues: list[dict[str, Any]], now: datetime
                      ) -> dict[str, tuple[int, int]]:
    """열린 이슈 목록에서 알려진 장애 소스 → (이슈 번호, 열린 지 N일). 순수 함수.

    PR 은 issues API 에 섞여 오므로 `pull_request` 키가 있는 항목은 버린다."""
    by_title = {t: src for src, t in KNOWN_OUTAGE_ISSUE_TITLES.items()}
    out: dict[str, tuple[int, int]] = {}
    for it in issues:
        if "pull_request" in it:
            continue
        src = by_title.get(str(it.get("title") or "").strip())
        opened = _parse_iso(str(it.get("created_at") or ""))
        if src is None or opened is None or not it.get("number"):
            continue
        days = max(0, (now - opened).days)
        prev = out.get(src)
        if prev is None or days > prev[1]:  # 여러 건이면 가장 오래된 것 기준(승격이 먼저)
            out[src] = (int(it["number"]), days)
    return out


def _fetch_open_outages(now: datetime) -> dict[str, tuple[int, int]]:
    """GitHub 열린 이슈에서 알려진 장애를 조회. **fail-open**: 토큰 없음·조회 실패는 빈 dict
    (= 면제 없이 그대로 ⚠️) 로 돌려 장애를 가리지 않는다."""
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        return {}
    try:
        resp = requests.get(
            f"https://api.github.com/repos/{repo}/issues",
            params={"state": "open", "labels": "automation-failure", "per_page": "100"},
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json"},
            timeout=_TIMEOUT,
        )
        if resp.status_code >= 400:
            _emit(f"::warning title=reconciliation::알려진 장애 이슈 조회 HTTP {resp.status_code} — 면제 없이 판정")
            return {}
        return find_open_outages(resp.json() or [], now)
    except (requests.exceptions.RequestException, ValueError) as exc:
        _emit(f"::warning title=reconciliation::알려진 장애 이슈 조회 실패({type(exc).__name__}) — 면제 없이 판정")
        return {}


def _source_compare_confirmed(now: datetime) -> dict[str, str]:
    """내려받은 매일 원천 대조 보고서(RECONCILE_REPORTS_DIR)로 '원천이 조용함'을 확인한다.
    **fail-open**: 폴더·보고서가 없거나 못 읽으면 빈 dict — 낙차를 그대로 경보한다."""
    root = os.environ.get("RECONCILE_REPORTS_DIR", "").strip()
    if not root:
        return {}
    from source_reconcile import SPECS
    keys: dict[str, set[str]] = {}
    for spec in SPECS:
        keys.setdefault(spec.source, set()).add(spec.key)
    reports: list[dict[str, Any]] = []
    for path in sorted(Path(root).glob("**/source-reconcile.json")):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            _emit(f"::warning title=reconciliation::원천 대조 보고서 읽기 실패({type(exc).__name__}) — 확인에 쓰지 않음")
            continue
        if isinstance(report, dict):
            reports.append(report)
    return confirmed_by_source_compare(reports, keys, now)


def _emit(line: str) -> None:
    print(line, flush=True)


def main() -> int:
    # 좁은 콘솔 인코딩(Windows cp949 등)에서 출력이 죽지 않게 한다 — cp949 는 한글은
    # 찍어도 em-dash/불릿 같은 글자를 못 찍어 UnicodeEncodeError 로 죽는다. ubuntu CI 는
    # UTF-8 이라 이 결함이 초록으로 숨는다. brief_lint.py 등과 동형.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass

    base_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not base_url or not service_key:
        _emit("::warning title=reconciliation::SUPABASE_URL/KEY 미설정 — reconciliation 건너뜀")
        return 0  # 비차단

    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=7 * (_LOOKBACK_WEEKS + 1))).isoformat()

    try:
        rows = _fetch_recent_rows(base_url, service_key, since)
    except RuntimeError as exc:
        # 조회 실패 자체도 비차단(관측 잡이 파이프라인을 막으면 안 됨) — 단, 표면화.
        _emit(f"::warning title=reconciliation::{exc}")
        return 0

    current, history = _bucket_by_week(rows, now)
    anomalies, known_notes = split_anomalies(
        detect_coverage_anomalies(current, history), _fetch_open_outages(now),
        _source_compare_confirmed(now))

    _emit(f"# 수집 reconciliation ({now.date()} 기준, 최근 7일 vs 과거 {_LOOKBACK_WEEKS}주)")
    _emit(f"- raw_signals 조회 행수: {len(rows)}")
    for line in coverage_report_lines(current, history):
        _emit(line)

    if not anomalies:
        _emit("\n✅ 이상 낙차 없음 — 감시 대상 소스 정상 수집.")
    else:
        _emit(f"\n⚠️ 이상 낙차 {len(anomalies)}건:")
        for a in anomalies:
            _emit(f"::warning title=coverage-{a.severity}::{a.message}")
            _emit(f"  - [{a.severity}] {a.message}")
    for note in known_notes:
        _emit(f"- {note}")
    # 비차단: 이상치가 있어도 exit 0. 경보는 위 ::warning:: 주석으로 Actions UI 에 노출.

    _emit("\n## FDA WL 본문 회수 포기")
    try:
        given_up = _fetch_wl_permanent_403(base_url, service_key)
    except RuntimeError as exc:
        _emit(f"::warning title=wl-permanent-403::{exc}")
    else:
        line = wl_permanent_403_line(given_up)
        _emit(line)
        if given_up:
            _emit(f"::warning title=wl-permanent-403::{line[2:]}")

    _emit("\n## evidence_url 오염 스캔")
    try:
        finding_rows = _fetch_all_findings_evidence(base_url, service_key)
    except RuntimeError as exc:
        # 조회 실패도 비차단(관측 잡이 파이프라인을 막으면 안 됨) — 단, 표면화.
        _emit(f"::warning title=evidence-url-contamination::{exc}")
        return 0

    contamination = summarize_url_contamination(finding_rows)
    if not contamination:
        _emit(f"✅ evidence_url 오염 없음 ({len(finding_rows)}행 스캔)")
        return 0

    _emit(f"⚠️ evidence_url 오염 {len(contamination)}건 (사유·소스별 집계):")
    for c in contamination:
        _emit(
            f"  - [{c['reason']}] {c['source']} / {c['document_type']}: "
            f"{c['n']}건 — 예: {c['sample_url']}"
        )
        _emit(
            f"::warning title=evidence-url-contamination::"
            f"[{c['reason']}] {c['source']}/{c['document_type']} {c['n']}건 — {c['sample_url']}"
        )
    # 비차단 유지: 오염이 있어도 exit 0(생성층 Fix A 가 1차 방어, 이 스캔은 감시 전용).
    return 0


if __name__ == "__main__":
    sys.exit(main())
