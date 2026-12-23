#!/usr/bin/env python3
"""GRM FIND-1 F2b -- chunked historical backfill fetch (FDA 483 / FDA Warning Letter).

Background: live Supabase `findings` volume is far too small (46 rows) for the F3 trend
intelligence track, which needs thousands of findings spanning ~3 years. Two FDA sources
already expose their full history behind the same server-side DataTables AJAX mechanism
(Drupal `datatables/views/ajax`, backed by Solr):
  - FDA 483 OII FOIA Electronic Reading Room -- 2,002 records since 2016 (`length=500` OK).
  - FDA Warning Letter Solr index (`view_name=warning_letter_solr_index`) -- 3,608 letters
    since 2021-01 (`length=500` OK). This is a *different* endpoint from the daily
    collector's static HTML listing (`collect_intake.collect_fda_warning_letters`, which
    only sees the current/recent page) -- it exists only to reach historical volume.

The CLI lists and triages those two sources in caller-controlled chunks by default.
With `--apply`, it fetches documents and appends new `raw_signals` rows directly to
Supabase. Notion is never touched (the weekly brief queue must not see backfill
noise). MFDS/nedrug is out of scope (robots Disallow: /).

F2c adds an unattended `--auto` mode on top: no --source/--offset needed -- the run
scans list pages from the head (existing/gated rows require no document GET), continues
until a bounded real-document fetch budget, falls through 483 -> WL when 483 is
exhausted, and once both backlogs are
exhausted it exits cleanly after just the list requests with `auto_complete=true` -- so
leaving the daily cron enabled forever is harmless and doubles as a safety net for any
old documents that appear outside the daily collection window. See `run_auto`.

robots.txt for fda.gov specifies `Crawl-Delay: 30`. Both FDA 483 and FDA WL live on the
same host, so a single run only ever touches one --source; the GitHub Actions workflow
enforces this with a `concurrency` group so the two sources can never race the same
per-host rate budget. Every fda.gov request in this module is preceded by a `sleeper`
call (default `time.sleep`, injectable for tests) so the configured --delay (default 30s)
is honoured for the list AJAX call(s) as well as each per-document fetch.

Identity with the daily collector (the whole point of this tool): a raw_signal's
`raw_signal_id` is `sha256({schema_version, source, document_id})[:24]`
(`grm_findings.raw_signal_from_row`) -- it depends on nothing else. So byte-identical
`(source, document_id)` guarantees a byte-identical `raw_signal_id`, which is what makes
this backfill idempotent against (and mergeable with) whatever the daily collector has
already inserted or will insert later for the same document.
  - FDA 483: this module calls `collect_fda_483._to_item(nrow, excerpt, observations, "",
    status, inspectors=inspectors)` directly -- the exact function
    `collect_fda_483.collect_fda_483()` uses per row -- so the resulting `IntakeItem` (and
    therefore its `document_id=f"fda483-{media_id}"`) is byte-for-byte what the daily
    collector would have produced for that row. `inspectors` is
    `collect_fda_483._extract_483_inspectors(text)` run on the same raw (pre-clean) PDF
    text already fetched for excerpt/observations -- zero extra network requests, same
    unconditional (flag-independent) placement as the daily collector's own wiring. The
    only "new" code is the AJAX row source (offset-based instead of page-0-walk) and the
    document fetch/dedup wiring around it.
  - FDA Warning Letter: `_wl_item_from_row` calls `collect_intake.build_wl_item` -- the
    exact function `collect_fda_warning_letters` (and the daily recovery job) uses per row --
    with the letter page run through the same excerpt/full extractors the daily collector
    uses with ENABLE_WL_BODY and ENABLE_WL_BODY_FULL on (one GET, both extractors). So the
    backfilled row carries the same excerpt, `wl_violations`, `wl_body_status` and body cGMP
    tier floor as a live row for the same letter. See tests/test_collect_fda_backfill.py for
    the byte-identity assertions.

Both raw_signal record construction (`findings_store.raw_signal_from_intake_item`) and the
Supabase POST transport (`findings_supabase_append._post_rows` /
`_raw_signal_payload` / `_normalize_base_url`) are reused unmodified from the existing
FIND-1 layers -- this module only adds: chunked historical listing, pre-fetch
skip_existing/skip_gated triage, and CLI/report/exit-code plumbing.

The service-role key is never logged, printed, or included in any report field or
exception message -- only exception type names and HTTP status codes are surfaced,
mirroring findings_supabase_append.py's and findings_supabase_backfill.py's convention.

[2026-09-10] FDA 483 listing now falls back to the full-JSON backbone
(`collect_fda_483._fetch_legacy_json_rows`, the daily collector's own 2nd-tier) when the
reading-room DataTables AJAX is unreachable (Akamai bot-block) or its config is missing --
see `run_483` and `BackfillFetchReport.backbone` for the offset-vs-full-scan tradeoff this
forces.

`--media-ids '12345,67890'` selects FDA 483s by PDF media ID, independent of the
scheduled scan's date window and pagination. By default it only counts matches in
raw_signals. With `--apply` it resolves absent IDs in the full FDA 483 JSON index.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode, urljoin

import requests

import collect_fda_483 as fda483
import collect_intake as ci
import findings_store
import findings_supabase_append as fsa
import grm_findings as gf
import intake_exclusion as _xl
from grm_cli import BulkWriteError, BulkWriteRun
from grm_cli import header_ci as _header_ci
from grm_cli import parse_content_range as _parse_content_range
from grm_common import FDA_BOT_BLOCK, FdaBotBlockError, SOURCE_FDA_483, SOURCE_FDA_WL, env_flag, http_get_html, log
from grm_http_policy import FDA_BACKFILL_DELAY_SECONDS, FDA_HTTP_RETRIES


SCHEMA_VERSION = "grm-findings-backfill-fetch/v1"

# FDA WL history lives behind a *different* DataTables view than the daily static-HTML
# listing (see module docstring). Column order is assumed to mirror the visible WL table
# (Posted Date / Letter Issue Date / Company Name(+href) / Issuing Office / Subject /
# Response Letter) -- the same convention collect_fda_483.py documents for its own
# `_COL_*` constants ("probe 채록 -- 컬럼 인덱스 고정 순서"). This has not been verified
# against a live response in this offline environment; a first --dry-run against the real
# endpoint should be reviewed before scaling up (see final report "한계").
WL_SOLR_VIEW_NAME = "warning_letter_solr_index"
_WL_COL_POSTED = 0
_WL_COL_LETTER_DATE = 1
_WL_COL_COMPANY = 2
_WL_COL_OFFICE = 3
_WL_COL_SUBJECT = 4
_WL_MIN_COLS = 5
_WL_NUM_COLUMNS = 6
_WL_HREF_RE = re.compile(r'href="([^"]+)"', re.I)

_POST_BATCH_SIZE = 10
_EXISTING_ID_PAGE_SIZE = 1000
_MAX_ATTEMPTS = 2  # initial try + 1 retry, for 5xx/timeout -- mirrors fsa._post_rows.
_EXISTING_ID_TIMEOUT = 15


@dataclass
class BackfillFetchReport:
    schema_version: str = SCHEMA_VERSION
    source: str = ""
    offset: int = 0
    max_docs: int = 0
    listed: int = 0
    skipped_existing: int = 0
    skipped_gated: int = 0
    # [OCR 엔진 부재 2026-07-30] 스캔 483 인데 러너에 OCR 엔진이 없어 **적재를 보류한** 건수.
    # raw_signals 는 append-only 이고 dedup 이 document_id 로 걸리므로, 빈 본문으로 한 번
    # 넣으면 그 문서는 영구히 빈손이 된다(실측 31건). 보류하면 다음 실행이 다시 집는다.
    skipped_ocr_unavailable: int = 0
    # [2026-11-12 최근 483 은 일일 수집 몫] 게시일이 일일 수집 창(기본 30일) 안인 483 은 받지 않는다.
    # 이 백필이 먼저 넣으면 전문(fda483_body_full) 없는 판이 DB 에 굳고, 몇 시간 뒤 일일 수집이
    # 가져온 전문 판은 document_id dedup 으로 버려진다(11-12 재생 대조: 10-26 호 심층 입력 70장 누락).
    skipped_recent: int = 0
    fetched: int = 0
    appended: int = 0
    invalid: int = 0
    errors: list[str] = field(default_factory=list)
    next_offset: int = 0
    exhausted: bool = False
    # [2026-09-10 483 JSON 2차 백본] 이번 실행이 실제로 쓴 목록 백본 관측용 -- 기본값
    # "datatables" 는 기존 소비자/테스트가 전부 그대로 통과하도록 하는 no-op 기본값이고,
    # run_483 이 2차(전수 JSON) 로 폴백했을 때만 "legacy-json" 으로 바뀐다(collect_fda_483
    # 의 BACKBONE_* 관용구와 이름을 맞췄다). fda_wl 경로는 손대지 않으므로 계속 기본값이다.
    backbone: str = "datatables"
    source_total: int | None = None
    remaining: int | None = None
    # dry-run only: first 10 document_ids that *would* be fetched (populated only when
    # --dry-run; empty list otherwise so the schema stays stable either way).
    would_fetch: list[str] = field(default_factory=list)


@dataclass
class MediaIdBackfillReport(BackfillFetchReport):
    requested: int = 0
    missing_in_db: int | None = None
    not_found_in_fda_index: list[str] = field(default_factory=list)


def _default_sleep(seconds: float) -> None:
    if seconds:
        time.sleep(seconds)


Sleeper = Callable[[float], None]


# ---------------------------------------------------------------------------
# Supabase: existing document_id set (pre-fetch dedup) -- pagination pattern mirrors
# findings_supabase_backfill._get_page/_fetch_all_pages, reimplemented locally because
# that helper does not accept an extra `source=eq....` filter param alongside `select`.
# ---------------------------------------------------------------------------


def _get_existing_ids_page(
    base_url: str, service_key: str, source: str, *, offset: int, length: int, timeout: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    url = f"{base_url}/rest/v1/raw_signals"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Range-Unit": "items",
        "Range": f"{offset}-{offset + length - 1}",
        "Prefer": "count=exact",
    }
    params = {"select": "document_id", "source": f"eq.{source}"}
    last_err: str = ""
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=timeout)
        except requests.exceptions.RequestException as exc:
            last_err = type(exc).__name__
            if attempt < _MAX_ATTEMPTS:
                continue
            raise RuntimeError(f"existing-ids-get-failed:{last_err}") from None
        if resp.status_code >= 500:
            if attempt < _MAX_ATTEMPTS:
                continue
            raise RuntimeError(f"existing-ids-get-failed:http_{resp.status_code}")
        if resp.status_code >= 400:
            raise RuntimeError(f"existing-ids-get-failed:http_{resp.status_code}")
        try:
            data = resp.json()
        except ValueError:
            raise RuntimeError("existing-ids-get-failed:invalid-json") from None
        if not isinstance(data, list):
            raise RuntimeError("existing-ids-get-failed:invalid-response")
        return data, dict(resp.headers)
    raise RuntimeError("existing-ids-get-failed:retry_exhausted")  # unreachable safety net


def fetch_existing_document_ids(
    base_url: str,
    service_key: str,
    source: str,
    *,
    page_size: int = _EXISTING_ID_PAGE_SIZE,
    timeout: int = _EXISTING_ID_TIMEOUT,
) -> set[str]:
    """Every existing raw_signals.document_id for `source`, fully paginated.

    Raises RuntimeError (never the service key) on any transport/HTTP failure -- callers
    treat that as fatal (exit 2): without this set, skip_existing cannot be evaluated
    before the expensive per-document fetch.
    """
    ids: set[str] = set()
    offset = 0
    total: int | None = None
    while True:
        rows, headers = _get_existing_ids_page(
            base_url, service_key, source, offset=offset, length=page_size, timeout=timeout,
        )
        for row in rows:
            doc_id = str(row.get("document_id") or "")
            if doc_id:
                ids.add(doc_id)
        parsed_total = _parse_content_range(_header_ci(headers, "Content-Range"))
        if parsed_total is not None:
            total = parsed_total
        offset += page_size
        if not rows:
            break
        if total is not None and offset >= total:
            break
        if total is None and len(rows) < page_size:
            break
    return ids


def _post_raw_signals(
    base_url: str, service_key: str, records: list[dict[str, Any]], errors_out: list[str],
    *, bulk: BulkWriteRun | None = None,
) -> int:
    """Batch-POST valid raw_signal records, 10 at a time, on_conflict=raw_signal_id
    (idempotent -- Prefer: resolution=ignore-duplicates is baked into
    findings_supabase_append._post_rows). Returns the count of rows PostgREST reports as
    actually inserted (duplicates already in Supabase simply return no row and are not
    counted or treated as an error).
    """
    appended = 0

    def send(chunk, _offset):
        nonlocal appended
        payload = [fsa._raw_signal_payload(r) for r in chunk]
        _status, rows, err = fsa._post_rows(
            base_url, service_key, "raw_signals", payload, "raw_signal_id",
        )
        if err:
            errors_out.append(f"raw_signals-post-failed:{err}")
            return False
        appended += len(rows or [])
        return True

    try:
        (bulk or BulkWriteRun()).write(records, send, batch_size=_POST_BATCH_SIZE)
    except BulkWriteError as exc:
        errors_out.append(f"bulk-write:{exc}")
    return appended


# ---------------------------------------------------------------------------
# FDA 483 -- reuses collect_fda_483's own DataTables AJAX config/query/parse/build
# functions verbatim (same view: ora_foia_electronic_reading_room_solr).
# ---------------------------------------------------------------------------


def _483_json_sort_key(row: dict[str, str]) -> tuple[str, str]:
    """[2026-09-10] 2차 JSON 백본 정렬 키: publish_date 내림차순, 동률이면 media_id 로
    결정론적 tie-break. JSON 목록은 offset 기반 페이지가 아니라 매번 전수 스냅샷이라
    (see run_483) 안정적인 전역 정렬이 없으면 "새 문서부터"가 실행마다 흔들린다."""
    return (fda483._parse_mdy(row.get("publish_date", "")), row.get("media_id", ""))


# ---------------------------------------------------------------------------
# [2026-11-12] 최근 483 은 일일 수집에 맡긴다.
# ---------------------------------------------------------------------------
def recent_483_skip_days() -> int:
    """백필이 건너뛰는 '최근' 범위(일). 일일 수집의 483 창과 같은 값을 쓴다.

    일일 수집(collect_intake)은 483 을 `MFDS_ENFORCEMENT_WINDOW_DAYS`(기본 30) 창으로 받는다.
    백필 전용 덮어쓰기 `FDA_BACKFILL_SKIP_RECENT_DAYS` 가 있으면 그 값을 쓰고, 0 이면 끈다.
    """
    raw = os.environ.get("FDA_BACKFILL_SKIP_RECENT_DAYS", "").strip()
    if not raw:
        raw = os.environ.get("MFDS_ENFORCEMENT_WINDOW_DAYS", "").strip() or "30"
    try:
        return max(int(raw), 0)
    except ValueError:
        return 30


def is_recent_483_row(nrow: dict[str, Any], today: date, days: int) -> bool:
    """게시일(publish_date, MM/DD/YYYY)이 `today - days` 이후면 True — 일일 수집 창 안.

    게시일을 못 읽으면 False(=백필이 맡는다). 창 판정을 모르는 행을 버리면 아무도 안 받는다.
    """
    if days <= 0:
        return False
    iso = fda483._parse_mdy(str(nrow.get("publish_date", "") or ""))
    if not iso:
        return False
    try:
        published = date.fromisoformat(iso)
    except ValueError:
        return False
    return published >= today - timedelta(days=days)


def run_483(
    *,
    offset: int,
    max_docs: int,
    delay: float,
    dry_run: bool,
    base_url: str,
    service_key: str,
    sleeper: Sleeper | None = None,
    existing_ids: set[str] | None = None,
    bulk: BulkWriteRun | None = None,
    today: date | None = None,
    config_cache: dict[str, Any] | None = None,
) -> tuple[BackfillFetchReport, int]:
    sleeper = sleeper or _default_sleep
    report = BackfillFetchReport(source="fda483", offset=offset, max_docs=max_docs)
    today = today or datetime.now(timezone.utc).date()
    recent_days = recent_483_skip_days()
    fda483.reset_ocr_health()   # 실행별 OCR 관측 리셋(일일 경로의 collect_fda_483 과 동형)

    if existing_ids is None:  # --auto pre-fetches this set (to compute the offset) and passes it in.
        try:
            existing_ids = fetch_existing_document_ids(base_url, service_key, SOURCE_FDA_483)
        except Exception as e:  # noqa: BLE001
            report.errors.append(f"existing-ids-fetch-failed:{type(e).__name__}")
            return report, 2

    primary_error: str | None = None
    # ★2026-12-09 설정 페이지는 실행당 1회(_CONFIG_CACHE_NOTE 참조).
    config: dict[str, Any] | None = (config_cache or {}).get("fda483")
    if config is None:
        try:
            sleeper(delay)
            html = http_get_html(
                fda483.OII_READING_ROOM_URL, timeout=fda483.FDA_483_HTML_TIMEOUT,
                retries=fda483.HTTP_RETRIES, label="FDA483 backfill config",
            )
            config = fda483._datatable_ajax_config(html)
            if config is None:
                raise RuntimeError("fda483-ajax-config-missing")
            if config_cache is not None:
                config_cache["fda483"] = config
        except FdaBotBlockError:
            report.errors.append(FDA_BOT_BLOCK)
            return report, 2
        except Exception as e:  # noqa: BLE001
            primary_error = f"list-config-failed:{type(e).__name__}"

    data: dict[str, Any] = {}
    if primary_error is None:
        try:
            sleeper(delay)
            data = fda483._fetch_datatable_page(config, start=offset, length=max_docs, draw=1)
        except FdaBotBlockError:
            report.errors.append(FDA_BOT_BLOCK)
            return report, 2
        except Exception as e:  # noqa: BLE001
            primary_error = f"list-page-failed:{type(e).__name__}"

    # [2026-09-10 483 백필 JSON 2차 백본] 09-09 04:48 UTC 부터 리딩룸이 Akamai 봇매니저에
    # 막혀 list-config-failed:RuntimeError 로 스케줄 런(--auto)이 4연속 실패했다(연속 실패
    # 표면화는 워크플로 쪽에서 처리). 일일 수집기(collect_fda_483._fetch_html_rows)는 이미
    # 1차 DataTables -> 2차 전수 JSON -> 3차 정적 HTML 10행의 3단 백본을 갖고 있는데, 이
    # 백필 경로는 1차만 구현돼 있어 봇차단에 그대로 무너졌다 -- 여기서 2차(전수 JSON,
    # fda483._fetch_legacy_json_rows)까지만 추가한다(3차 정적 10행은 백필 규모에 맞지
    # 않는 일일 수집 전용 최종 안전망이라 제외).
    # JSON 목록은 offset 기반 서버사이드 페이지가 아니라 매 호출이 전수 스냅샷이므로
    # DataTables 의 offset 의미론과 맞지 않는다 -- 그래서 offset 을 슬라이스에 쓰지 않고,
    # 매 실행이 전수를 publish_date 내림차순으로 정렬해 미수집(existing_ids 에 없는)
    # 후보만 골라내고 exhausted=True 로 표시한다(남는 후보는 remaining 에 실어 다음
    # 스케줄 실행이 이어 집는다 -- 별도 커서 상태가 필요 없다).
    if primary_error is not None:
        log(
            "WARN",
            f"FDA 483 백필: 1차 DataTables 실패({primary_error}) -- "
            f"2차 전수 JSON 백본({fda483.BACKBONE_LEGACY_JSON})으로 폴백 시도",
        )
        sleeper(delay)
        try:
            json_rows, _json_total = fda483._fetch_legacy_json_rows()
        except FdaBotBlockError:
            report.errors.append(FDA_BOT_BLOCK)
            return report, 2
        if not json_rows:
            report.errors.append(primary_error)
            report.errors.append("json-backbone-failed")
            return report, 2

        report.backbone = fda483.BACKBONE_LEGACY_JSON
        rows = sorted(json_rows, key=_483_json_sort_key, reverse=True)
        not_existing = [r for r in rows if f"fda483-{r['media_id']}" not in existing_ids]
        candidates = [r for r in not_existing if not is_recent_483_row(r, today, recent_days)]
        report.listed = len(rows)
        report.skipped_existing += len(rows) - len(not_existing)
        report.skipped_recent += len(not_existing) - len(candidates)
        nrows = candidates[:max_docs]
        report.source_total = len(rows)
        report.remaining = len(candidates) - len(nrows)
        report.next_offset = offset + len(rows)
        report.exhausted = True
    else:
        raw_rows = data.get("data") if isinstance(data.get("data"), list) else []
        total = data.get("recordsFiltered") or data.get("recordsTotal")
        nrows = fda483._datatable_norm_rows(raw_rows)

        report.listed = len(nrows)
        report.next_offset = offset + len(raw_rows)
        if isinstance(total, (int, float)):
            report.source_total = int(total)
            report.remaining = max(int(total) - report.next_offset, 0)
        if len(raw_rows) < max_docs:
            report.exhausted = True
        elif isinstance(total, (int, float)) and offset + len(raw_rows) >= total:
            report.exhausted = True

    return _process_483_rows(
        nrows, report, existing_ids=existing_ids, today=today, recent_days=recent_days,
        dry_run=dry_run, base_url=base_url, service_key=service_key, bulk=bulk,
        delay=delay, sleeper=sleeper, fetch_pdf=fda483._fetch_fda483_pdf_text,
    )


def _process_483_rows(
    nrows: list[dict[str, str]], report: BackfillFetchReport, *, existing_ids: set[str],
    today: date, recent_days: int, dry_run: bool, base_url: str, service_key: str,
    bulk: BulkWriteRun | None, delay: float, sleeper: Sleeper,
    fetch_pdf: Callable[[str], tuple[str, str]], store_full_text: bool = False,
) -> tuple[BackfillFetchReport, int]:
    deep_enabled = store_full_text or fda483._deep_enabled()
    to_post: list[dict[str, Any]] = []
    for nrow in nrows:
        media_id = nrow.get("media_id", "")
        if not media_id:
            continue
        # Mirrors collect_fda_483._to_item's literal document_id formula exactly (verified
        # by tests/test_collect_fda_backfill.py's identity test) -- computed here, before
        # the expensive PDF fetch, purely for the skip_existing pre-check.
        doc_id = f"fda483-{media_id}"
        if doc_id in existing_ids:
            report.skipped_existing += 1
            continue
        # 일일 수집 창 안의 최근 문서는 일일 수집이 전문과 함께 받는다 — 여기서 먼저 넣지 않는다.
        if is_recent_483_row(nrow, today, recent_days):
            report.skipped_recent += 1
            continue

        # ★2026-12-06 일일 수집과 같은 PDF 전 판정 두 개(#2119). 종전 백필은 범위 밖 483 약
        #   218건을 회차마다 내려받았다 버려(하루 3회 × 30초 간격 ≈ 650 요청) FDA 차단을 불렀다.
        #   ① 시설 유형만으로 범위 밖이면 PDF 를 받지 않는다(유형은 FDA 확정값).
        if fda483.is_out_of_scope_483_establishment(nrow.get("establishment_type", "")):
            report.skipped_gated += 1
            fda483._record_483_exclusion(nrow, "out_of_scope_type", _xl.BASIS_METADATA)
            continue
        #   ② 같은 규칙 버전으로 이미 버린 문서(제외 장부)는 다시 받지 않는다. 규칙이 바뀌면 None
        #      (12-23 수정 이전에 버린 행은 묶어 둔다 — `prior_483_exclusion`).
        prior = fda483.prior_483_exclusion(doc_id)
        if prior is not None:
            report.skipped_gated += 1
            fda483._record_483_exclusion(nrow, prior.reason_code, prior.basis, prior.rule_version)   # 마지막 본 날 갱신
            continue

        if dry_run:
            if len(report.would_fetch) < 10:
                report.would_fetch.append(doc_id)
            continue

        report.fetched += 1
        try:
            sleeper(delay)
            pdf_url = fda483._pdf_url(media_id)
            text, text_status = fetch_pdf(pdf_url)
            if text_status == FDA_BOT_BLOCK:
                report.errors.append(FDA_BOT_BLOCK)
                break
            excerpt = fda483._extract_fda483_excerpt(text) if text else ""
            header_hints = {
                "establishment_type": nrow.get("establishment_type", ""),
                "fei_number": nrow.get("fei", ""),
                "firm_name": nrow.get("company", ""),
            }
            obs_seen: list[str] = []
            observations = (
                fda483._extract_483_observations_from_text(text, header_hints, seen=obs_seen)
                if text else []
            )
            observation_count = (
                fda483.fda483_observation_count(observations, obs_seen) if observations else "same"
            )
            body_full = text if deep_enabled and (store_full_text or observations) else ""
            # [실사관 배선 2026-07-31] 일일 수집기(collect_fda_483.collect_fda_483)와 동일한
            # 위치·조건으로 맞춘다 -- ENABLE_FDA_483_OBSERVATIONS/ENABLE_FDA_483_DEEP 과
            # 무관하게 항상 수행하는 순수 결정론 파서다(네트워크 추가 요청 0 -- 위에서 이미
            # 받은 원시 text 를 재사용). 반드시 청소(clean) **이전** 원시 text 에서 호출해야
            # 한다(`_extract_483_inspectors` 자체 계약) -- excerpt/observations 도 이미 그
            # 원시 text 를 그대로 쓰고 있으므로 여기서 별도 처리는 필요 없다. 예외를 던지지
            # 않는 함수지만, 이 블록 전체를 감싸는 기존 try/except 관례(건별 실패가 백필
            # 전체를 죽이지 않음)를 그대로 따른다.
            inspectors = fda483._extract_483_inspectors(text) if text else []
        except Exception as e:  # noqa: BLE001
            report.errors.append(f"483-document-fetch-failed({doc_id}):{type(e).__name__}")
            continue

        # [빈손 적재 차단 2026-07-30] 스캔본인데 OCR 엔진이 없어 본문을 못 얻었다면
        # **적재하지 않는다**. 여기서 넣으면 document_id dedup 때문에 그 문서는 영구히
        # 빈 본문으로 굳는다 — 일일 수집과 달리 이 경로에는 재조립·재추출 기회가 없다.
        # 보류는 결손이 아니라 '아직 안 함'이다: 엔진이 붙은 다음 실행이 같은 문서를
        # 다시 집는다(존재하지 않으므로 skipped_existing 에 걸리지 않는다).
        if fda483.is_ocr_engine_unavailable(text_status) and not text:
            report.skipped_ocr_unavailable += 1
            continue
        if store_full_text and not text.strip():
            report.errors.append(f"483-document-unreadable({doc_id}):{text_status.split(':', 1)[0]}")
            continue

        # Share the daily collector's item builder while preserving backfill observations
        # regardless of the daily observation flag.
        # [결손 사유 전파 2026-07-20] `text_status` 도 넘긴다 — 일일 수집 경로와 raw_payload
        # 가 **바이트 동일**해야 하는 계약(Fda483IdentityTest)이라, 한쪽만 사유를 실으면 깨진다.
        # [실사관 배선 2026-07-31] `inspectors` 도 넘긴다 — 안 넘기면 이 경로로 들어오는 483
        # 문서만 raw_payload 에 `fda483_inspectors` 가 영구히 빠진다(daily 와의 동일성 계약).
        item = fda483._to_item(nrow, excerpt, observations, body_full,
                               text_status if not text else "ok",
                               inspectors=inspectors, observation_count=observation_count)
        if item is None:
            # Domain-excluded by the shared QA gate inside _to_item (veterinary/device/food
            # -- same drop the daily collector performs). Not an error; not appended.
            report.skipped_gated += 1
            continue

        record = findings_store.raw_signal_from_intake_item(
            item, collected_at=datetime.now(timezone.utc).isoformat(),
        )
        errors = gf.validate_raw_signal(record)
        if errors:
            report.invalid += 1
            report.errors.append(f"invalid-raw-signal({doc_id}): {'; '.join(errors)}")
            continue
        to_post.append(record)

    if not dry_run and to_post:
        report.appended = _post_raw_signals(base_url, service_key, to_post, report.errors, bulk=bulk)
        if any(error.startswith("bulk-write:") for error in report.errors):
            report.next_offset = report.offset
            return report, 1

    # [침묵 금지 2026-07-30] 보류가 있었으면 stderr 로 띄운다 — 리포트 JSON 은 잡 요약을
    # 펼쳐야 보이지만 stderr 는 로그 본문에 남는다. 이 워크플로는 무인 스케줄이라 사람이
    # 리포트를 열 계기가 없다(그게 31건이 열흘 넘게 발각되지 않은 이유다).
    if report.skipped_ocr_unavailable:
        print(
            f"WARNING: OCR 엔진 사용 불가 — 스캔 483 {report.skipped_ocr_unavailable}건 적재 보류"
            f"(사유: {fda483.ocr_health()['engine_reason']}). 러너에 tesseract-ocr +"
            " tesseract-ocr-eng 설치 여부를 확인하라(.github/actions/setup-ocr).",
            file=sys.stderr,
        )

    return report, 2 if FDA_BOT_BLOCK in report.errors else 0


def _parse_media_ids(value: str) -> list[str]:
    ids = [part for part in re.split(r"[,\s]+", value) if part]
    if not ids or any(re.fullmatch(r"[1-9][0-9]*", media_id) is None for media_id in ids):
        raise argparse.ArgumentTypeError("--media-ids requires positive decimal IDs separated by commas or spaces")
    return list(dict.fromkeys(ids))


def run_483_media_ids(
    *, media_ids: list[str], delay: float, dry_run: bool, base_url: str, service_key: str,
    sleeper: Sleeper | None = None,
    fetch_index: Callable[[], tuple[list[dict[str, str]], int]] | None = None,
    fetch_pdf: Callable[[str], tuple[str, str]] | None = None,
) -> tuple[MediaIdBackfillReport, int]:
    """Count DB matches, then resolve and fetch only absent IDs on apply."""
    media_ids = list(dict.fromkeys(media_ids))
    report = MediaIdBackfillReport(
        source="fda483", requested=len(media_ids), max_docs=len(media_ids), backbone="",
    )
    try:
        existing_ids = fetch_existing_document_ids(base_url, service_key, SOURCE_FDA_483)
    except Exception as exc:  # noqa: BLE001
        report.errors.append(f"existing-ids-fetch-failed:{type(exc).__name__}")
        return report, 2

    missing = [media_id for media_id in media_ids if f"fda483-{media_id}" not in existing_ids]
    report.skipped_existing = len(media_ids) - len(missing)
    report.missing_in_db = len(missing)
    if dry_run or not missing:
        report.exhausted = True
        return report, 0

    sleeper = sleeper or _default_sleep
    fetch_index = fetch_index or fda483._fetch_legacy_json_rows
    report.backbone = fda483.BACKBONE_LEGACY_JSON
    try:
        sleeper(delay)
        rows, total = fetch_index()
    except FdaBotBlockError:
        report.errors.append(FDA_BOT_BLOCK)
        return report, 2
    except Exception as exc:  # noqa: BLE001
        report.errors.append(f"list-json-failed:{type(exc).__name__}")
        return report, 2
    if not total:
        report.errors.append("list-json-empty-or-unavailable")
        return report, 2

    by_media_id = {row["media_id"]: row for row in rows}
    selected = [by_media_id[media_id] for media_id in missing if media_id in by_media_id]
    report.not_found_in_fda_index = [media_id for media_id in missing if media_id not in by_media_id]
    report.listed = len(selected)
    report.exhausted = True
    fda483.reset_ocr_health()
    _, code = _process_483_rows(
        selected, report, existing_ids=existing_ids, today=datetime.now(timezone.utc).date(),
        recent_days=0, dry_run=False, base_url=base_url, service_key=service_key, bulk=None,
        delay=delay, sleeper=sleeper, store_full_text=True,
        fetch_pdf=fetch_pdf or partial(fda483._fetch_fda483_pdf_text, max_chars=None),
    )
    incomplete = report.not_found_in_fda_index or report.errors or report.skipped_ocr_unavailable
    return report, code or int(bool(incomplete))


# ---------------------------------------------------------------------------
# FDA Warning Letter -- historical Solr-backed DataTables view. No daily-path equivalent
# exists (the daily collector only scrapes the current static HTML listing), so the AJAX
# config/query plumbing here is new, but every judgment/construction rule below is
# imported and called from collect_intake.py, not reimplemented.
# ---------------------------------------------------------------------------


def _extract_datatable_config(html_text: str, view_name: str) -> dict[str, Any] | None:
    """Same Drupal-settings-json parsing collect_fda_483._datatable_ajax_config uses,
    parameterized by view_name (483's version hardcodes its own view name).
    """
    m = fda483._DRUPAL_SETTINGS_RE.search(html_text or "")
    if not m:
        return None
    try:
        settings = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None
    for dt in (settings.get("datatables") or {}).values():
        if not isinstance(dt, dict):
            continue
        ajax = dt.get("ajax") or {}
        params = ajax.get("data") or {}
        if params.get("view_name") == view_name:
            return {
                "url": urljoin(fda483.FDA_MEDIA_BASE, ajax.get("url") or fda483.DATATABLE_AJAX_PATH),
                "params": dict(params),
            }
    return None


def _datatable_query_params(
    base_params: dict[str, Any], *, start: int, length: int, draw: int,
    num_columns: int, order_column: int = 0,
) -> dict[str, Any]:
    """Generic DataTables server-side protocol params -- same shape as
    collect_fda_483._datatable_query, generalized over column count/order/no fixed filter
    (483's version hardcodes 9 columns + a foia_record_type_name filter).
    """
    out = dict(base_params)
    out.update({
        "draw": str(draw), "start": str(start), "length": str(length),
        "search[value]": "", "search[regex]": "false",
        "order[0][column]": str(order_column), "order[0][dir]": "desc",
    })
    for i in range(num_columns):
        out[f"columns[{i}][data]"] = str(i)
        out[f"columns[{i}][name]"] = ""
        out[f"columns[{i}][searchable]"] = "true"
        out[f"columns[{i}][orderable]"] = "true"
        out[f"columns[{i}][search][value]"] = ""
        out[f"columns[{i}][search][regex]"] = "false"
    return out


def _wl_row_from_ajax(raw: Any) -> dict[str, str] | None:
    """One warning_letter_solr_index AJAX data row -> normalized dict, or None if the
    row is not a data row (header/malformed) or has no parseable posted/letter date.
    """
    if not isinstance(raw, list) or len(raw) < _WL_MIN_COLS:
        return None
    posted_raw = fda483._strip(raw[_WL_COL_POSTED])
    if not re.match(r"^\d", posted_raw):
        return None
    letter_date_raw = fda483._strip(raw[_WL_COL_LETTER_DATE])
    company_cell = str(raw[_WL_COL_COMPANY])
    firm = fda483._strip(company_cell)
    href_m = _WL_HREF_RE.search(company_cell)
    wl_href = href_m.group(1) if href_m else ""
    if wl_href.startswith("/"):
        wl_href = "https://www.fda.gov" + wl_href
    issuing_office = fda483._strip(raw[_WL_COL_OFFICE])
    subject = fda483._strip(raw[_WL_COL_SUBJECT])
    date_iso = ci._parse_wl_date(posted_raw) or ci._parse_wl_date(letter_date_raw)
    if not date_iso:
        return None
    return {
        "firm": firm,
        "wl_href": wl_href,
        "issuing_office": issuing_office,
        "subject": subject,
        "posted_date": posted_raw,
        "letter_date": letter_date_raw,
        "date_iso": date_iso,
    }


def _wl_letter_fetch_status(exc: Exception) -> str:
    """Letter GET failure -> the daily collector's fixed status vocabulary.

    `http_get_html` wraps the final `requests` error in RuntimeError; the HTTP status lives on
    `__cause__`. 403 maps to `fetch-403` (the recovery job's bot-block bucket); other HTTP codes
    keep their number in the detail so `backfill_wl_body_recovery.is_definitive_status` can see 404.
    """
    cause = exc.__cause__ if exc.__cause__ is not None else exc
    code = getattr(getattr(cause, "response", None), "status_code", None)
    if code == 403:
        return ci.WL_BODY_STATUS_403
    if code:
        return f"fetch-fail:HTTP {code}"
    return f"fetch-fail:{type(cause).__name__}"


def _wl_body_results(letter_html: str, fetch_status: str
                     ) -> tuple[tuple[str, str], tuple[str, str]]:
    """One letter page -> the (excerpt, status) / (full, status) pair the daily collector gets
    with ENABLE_WL_BODY and ENABLE_WL_BODY_FULL both on. Same extractors on the same HTML."""
    if not letter_html:
        return ("", fetch_status), ("", fetch_status)
    excerpt = ci._extract_wl_body_excerpt(letter_html)
    full = ci._extract_wl_body_full(letter_html)
    return ((excerpt, ci.WL_BODY_STATUS_OK if excerpt else ci.WL_BODY_STATUS_NO_ANCHOR),
            (full, ci.WL_BODY_STATUS_OK if full else ci.WL_BODY_STATUS_NO_ANCHOR))


def _wl_item_from_row(nrow: dict[str, str], office_gate_verdict: str,
                      excerpt: tuple[str, str] | None,
                      full: tuple[str, str] | None) -> Any:
    """Normalized AJAX row + letter fetch results -> IntakeItem via the daily collector's own
    `collect_intake.build_wl_item` (excerpt, wl_violations, body cGMP tier floor included).
    `excerpt`/`full` are None when no letter was fetched (no href) -- same as flag-off live.
    """
    return ci.build_wl_item(
        firm=nrow["firm"], posted_raw=nrow.get("posted_date", ""),
        letter_date_raw=nrow.get("letter_date", ""),
        issuing_office=nrow["issuing_office"], subject=nrow["subject"],
        wl_href=nrow["wl_href"], office_verdict=office_gate_verdict,
        excerpt=excerpt, full=full,
    )


def _wl_listing_config() -> dict[str, Any]:
    html = http_get_html(ci.FDA_WL_URL, timeout=30, retries=FDA_HTTP_RETRIES, label="FDA WL backfill config")
    config = _extract_datatable_config(html, WL_SOLR_VIEW_NAME)
    if config is None:
        raise RuntimeError("fda-wl-ajax-config-missing")
    return config


def _wl_listing_page(config: dict[str, Any], offset: int, size: int, *, draw: int = 1) -> dict[str, Any]:
    params = _datatable_query_params(
        config["params"], start=offset, length=size, draw=draw,
        num_columns=_WL_NUM_COLUMNS, order_column=_WL_COL_POSTED,
    )
    text = http_get_html(
        config["url"] + "?" + urlencode(params), timeout=30, retries=FDA_HTTP_RETRIES,
        headers={
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": ci.FDA_WL_URL,
            "X-Requested-With": "XMLHttpRequest",
        },
        label="FDA WL DataTables",
    )
    data = json.loads(text)
    return data if isinstance(data, dict) else {}


def _wl_document_id(nrow: dict[str, str]) -> str:
    return ci._stable_doc_id(SOURCE_FDA_WL, nrow["firm"], nrow["wl_href"] or ci.FDA_WL_URL, nrow["date_iso"])


def _wl_gate(nrow: dict[str, str]) -> tuple[str, bool]:
    firm, subject, office = nrow["firm"], nrow["subject"], nrow["issuing_office"]
    headline = subject or firm or "FDA Warning Letter"
    verdict = ci._fda_wl_office_gate(office, headline, subject, firm)
    gated = verdict == "exclude" or (
        verdict == "unknown" and ci._is_low_value_fda_warning_letter(headline, subject, office, firm)
    )
    return verdict, gated


def run_wl(
    *,
    offset: int,
    max_docs: int,
    delay: float,
    dry_run: bool,
    base_url: str,
    service_key: str,
    sleeper: Sleeper | None = None,
    existing_ids: set[str] | None = None,
    bulk: BulkWriteRun | None = None,
    config_cache: dict[str, Any] | None = None,
) -> tuple[BackfillFetchReport, int]:
    sleeper = sleeper or _default_sleep
    report = BackfillFetchReport(source="fda_wl", offset=offset, max_docs=max_docs)

    if existing_ids is None:  # --auto pre-fetches this set (to compute the offset) and passes it in.
        try:
            existing_ids = fetch_existing_document_ids(base_url, service_key, SOURCE_FDA_WL)
        except Exception as e:  # noqa: BLE001
            report.errors.append(f"existing-ids-fetch-failed:{type(e).__name__}")
            return report, 2

    # ★2026-12-09 설정 페이지는 실행당 1회(_CONFIG_CACHE_NOTE 참조).
    config = (config_cache or {}).get("fda_wl")
    if config is None:
        try:
            sleeper(delay)
            config = _wl_listing_config()
            if config_cache is not None:
                config_cache["fda_wl"] = config
        except FdaBotBlockError:
            report.errors.append(FDA_BOT_BLOCK)
            return report, 2
        except Exception as e:  # noqa: BLE001
            report.errors.append(f"list-config-failed:{type(e).__name__}")
            return report, 2

    try:
        sleeper(delay)
        data = _wl_listing_page(config, offset, max_docs)
    except FdaBotBlockError:
        report.errors.append(FDA_BOT_BLOCK)
        return report, 2
    except Exception as e:  # noqa: BLE001
        report.errors.append(f"list-page-failed:{type(e).__name__}")
        return report, 2

    raw_rows = data.get("data") if isinstance(data.get("data"), list) else []
    total = data.get("recordsFiltered") or data.get("recordsTotal")
    nrows = [r for r in (_wl_row_from_ajax(x) for x in raw_rows) if r]

    report.listed = len(nrows)
    report.next_offset = offset + len(raw_rows)
    if isinstance(total, (int, float)):
        report.source_total = int(total)
        report.remaining = max(int(total) - report.next_offset, 0)
    if len(raw_rows) < max_docs:
        report.exhausted = True
    elif isinstance(total, (int, float)) and offset + len(raw_rows) >= total:
        report.exhausted = True

    to_post: list[dict[str, Any]] = []
    for nrow in nrows:
        wl_href = nrow["wl_href"]
        doc_id = _wl_document_id(nrow)
        if doc_id in existing_ids:
            report.skipped_existing += 1
            continue

        verdict, gated = _wl_gate(nrow)
        if gated:
            report.skipped_gated += 1
            continue

        if dry_run:
            if len(report.would_fetch) < 10:
                report.would_fetch.append(doc_id)
            continue

        report.fetched += 1
        excerpt: tuple[str, str] | None = None
        full: tuple[str, str] | None = None
        if wl_href:
            letter_html, fetch_status = "", ci.WL_BODY_STATUS_OK
            try:
                sleeper(delay)
                letter_html = http_get_html(
                    wl_href, timeout=20, retries=FDA_HTTP_RETRIES, label="FDA WL backfill body",
                )
            except FdaBotBlockError:
                report.errors.append(FDA_BOT_BLOCK)
                break
            except Exception as e:  # noqa: BLE001
                # Graceful degrade (matches collect_intake's own WL body fetch failure
                # handling) -- item still gets appended, with wl_body_status so the daily
                # recovery job (backfill_wl_body_recovery.py) knows why the body is missing.
                fetch_status = _wl_letter_fetch_status(e)
                report.errors.append(f"wl-document-fetch-failed({doc_id}):{type(e).__name__}")
            excerpt, full = _wl_body_results(letter_html, fetch_status)

        item = _wl_item_from_row(nrow, verdict, excerpt, full)
        record = findings_store.raw_signal_from_intake_item(
            item, collected_at=datetime.now(timezone.utc).isoformat(),
        )
        errors = gf.validate_raw_signal(record)
        if errors:
            report.invalid += 1
            report.errors.append(f"invalid-raw-signal({doc_id}): {'; '.join(errors)}")
            continue
        to_post.append(record)

    if not dry_run and to_post:
        report.appended = _post_raw_signals(base_url, service_key, to_post, report.errors, bulk=bulk)
        if any(error.startswith("bulk-write:") for error in report.errors):
            report.next_offset = offset
            return report, 1

    return report, 2 if FDA_BOT_BLOCK in report.errors else 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


_RUNNERS: dict[str, Callable[..., tuple[BackfillFetchReport, int]]] = {
    "fda483": run_483,
    "fda_wl": run_wl,
}


# ---------------------------------------------------------------------------
# F2c: --auto mode -- unattended daily chunk (cron), no --source/--offset needed.
# ---------------------------------------------------------------------------

# 483 first, then WL -- fixed deterministic order (483 backlog is the smaller one, so it
# finishes first and the cron then spends its daily budget draining WL).
_AUTO_SOURCES: tuple[tuple[str, str], ...] = (
    ("fda483", SOURCE_FDA_483),
    ("fda_wl", SOURCE_FDA_WL),
)
# _CONFIG_CACHE_NOTE [2026-12-09 FDA 봇 차단 간헐 실패] --auto 는 목록을 100행씩 30쪽 넘게
# 넘기는데, 종전에는 쪽마다 DataTables 설정용 HTML 페이지(리딩룸·WL 목록)를 다시 받아
# fda.gov 요청이 쪽당 2회였다(12-08 회차: 약 54분 동안 목록 요청만 ~66회 + PDF 35건 →
# WL 첫 쪽에서 Akamai 차단). 설정(view_name·view_args·dom_id 등)은 한 실행 안에서 바뀌지
# 않으므로 실행당 소스별 1회만 받는다(run_auto 가 만든 dict 를 각 쪽 runner 에 넘긴다).
# 수동 단일 쪽 실행(config_cache=None)은 종전과 같다.
# Defensive cap for malformed/non-advancing listing responses. Normal termination is
# exhaustion or the real-document fetch budget, not this cap.
_AUTO_MAX_PAGES = 100


def _auto_no_new(report: BackfillFetchReport) -> bool:
    """Nothing new found in this window: no real document fetch, nothing appended, and
    (under --dry-run) nothing that would have been fetched."""
    return report.fetched == 0 and report.appended == 0 and not report.would_fetch


def _auto_caught_up(report: BackfillFetchReport) -> bool:
    """The source's listing ran out and nothing new was found -- fully backfilled."""
    return report.exhausted and _auto_no_new(report)


def _auto_offset_overshot(report: BackfillFetchReport) -> bool:
    """listed > 0, every listed row was skip_existing, and the listing has more pages:
    the computed offset landed inside already-collected territory (e.g. today's daily
    collection inflated the existing-id count, pushing the offset past newer uncollected
    rows into old ones we already have). Advancing by max_docs moves toward the
    uncollected tail. Undershoot needs no counterpart -- skip_existing absorbs it.
    """
    return (
        report.listed > 0
        and report.skipped_existing == report.listed
        and not report.exhausted
    )


def run_auto(
    *,
    max_docs: int,
    delay: float,
    dry_run: bool,
    base_url: str,
    service_key: str,
    fetch_budget: int = 300,
    sleeper: Sleeper | None = None,
) -> tuple[dict[str, Any], int]:
    """One unattended backfill chunk (deterministic; designed for a daily cron).

    Per source (483 first, then WL):
      1. Start each source at offset zero and scan forward. Existing/gated rows need
         no document GET, so they are cheap; this avoids confusing stored-row count
         with a durable cursor.
      2. Continue through list pages until source exhaustion or the bounded real-
         document fetch budget. Every list/document request still sleeps `delay` first.
      3. Fall through 483 -> WL only after 483 exhaustion. Dry-run stops at the first
         page that would fetch documents so it remains a cheap probe.
      4. auto_complete=true only when every source was attempted and each ended
         exhausted-with-nothing-new: the whole backlog is done and this run cost only
         a couple of list requests. Leaving the cron enabled in that steady state is
         intentional -- it doubles as a safety net that picks up any newly-appearing
         old documents outside the daily collection window.

    Returns (merged report dict, exit_code). The merged dict keeps every
    BackfillFetchReport field at the top level (counters summed across attempts;
    offset/next_offset/exhausted/source from the last attempt) so existing consumers
    of the single-source schema -- e.g. the workflow's `['appended']` read -- keep
    working unchanged; per-attempt detail is nested under `auto_attempts`.
    """
    attempts: list[BackfillFetchReport] = []
    order: list[str] = []
    transitions: list[str] = []
    existing_counts: dict[str, int] = {}
    exit_code = 0
    caught_up_all = True
    bulk = BulkWriteRun()
    config_cache: dict[str, Any] = {}   # _CONFIG_CACHE_NOTE

    for cli_name, source_const in _AUTO_SOURCES:
        order.append(cli_name)
        try:
            existing_ids = fetch_existing_document_ids(base_url, service_key, source_const)
        except Exception as e:  # noqa: BLE001
            report = BackfillFetchReport(source=cli_name, offset=0, max_docs=max_docs)
            report.errors.append(f"existing-ids-fetch-failed:{type(e).__name__}")
            attempts.append(report)
            exit_code = 2
            caught_up_all = False
            break
        existing_counts[cli_name] = len(existing_ids)

        runner = _RUNNERS[cli_name]
        # Always scan from the head. Existing/gated rows require no document GET, so
        # this costs one politely delayed list request per page and avoids treating
        # raw row count as a cursor (invalid for WL because many rows are gated out).
        offset = 0
        source_fetched = 0
        pages = 0
        while pages < _AUTO_MAX_PAGES:
            report, code = runner(
                offset=offset, max_docs=max_docs, delay=delay, dry_run=dry_run,
                base_url=base_url, service_key=service_key, sleeper=sleeper,
                existing_ids=existing_ids, bulk=bulk, config_cache=config_cache,
            )
            attempts.append(report)
            pages += 1
            if code != 0:
                exit_code = code
                break
            source_fetched += report.fetched
            if report.exhausted or report.next_offset <= offset:
                break
            if dry_run and report.would_fetch:
                break
            if not dry_run and source_fetched >= fetch_budget:
                transitions.append(
                    f"{cli_name}:fetch_budget_reached:{source_fetched}/{fetch_budget}"
                )
                break
            offset = report.next_offset

        if exit_code != 0:
            caught_up_all = False
            break
        last = attempts[-1]
        if not _auto_caught_up(last):
            caught_up_all = False
        if last.exhausted and cli_name != _AUTO_SOURCES[-1][0]:
            transitions.append(f"{cli_name}:exhausted->fda_wl")
        if (dry_run and any(r.would_fetch for r in attempts if r.source == cli_name)) or (
            not dry_run and source_fetched >= fetch_budget
        ):
            break

    auto_complete = caught_up_all and exit_code == 0 and len(order) == len(_AUTO_SOURCES)

    last = attempts[-1]
    merged: dict[str, Any] = {
        # Existing single-source schema, kept intact (additive changes only below).
        "schema_version": SCHEMA_VERSION,
        "source": last.source,
        "offset": last.offset,
        "max_docs": max_docs,
        "listed": sum(r.listed for r in attempts),
        "skipped_existing": sum(r.skipped_existing for r in attempts),
        "skipped_gated": sum(r.skipped_gated for r in attempts),
        # OCR 엔진 부재로 적재를 보류한 건수(2026-07-30) — 단일 소스 리포트와 키 이름을
        # 맞춰 두어야 워크플로가 두 모드를 분기 없이 읽는다.
        "skipped_ocr_unavailable": sum(r.skipped_ocr_unavailable for r in attempts),
        "skipped_recent": sum(r.skipped_recent for r in attempts),
        "fetched": sum(r.fetched for r in attempts),
        "appended": sum(r.appended for r in attempts),
        "invalid": sum(r.invalid for r in attempts),
        "errors": [e for r in attempts for e in r.errors],
        "next_offset": last.next_offset,
        "exhausted": last.exhausted,
        # [2026-09-10] last attempt 의 백본을 그대로 노출 -- 스케줄 런은 --auto 만 쓰므로
        # (워크플로 참조) 연속 실패 이슈가 fetch_report.json 최상위에서 바로 읽을 수 있어야
        # 한다. 다른 "last.X" 필드들과 같은 관례.
        "backbone": last.backbone,
        "would_fetch": [d for r in attempts for d in r.would_fetch][:10],
        "source_total": last.source_total,
        "remaining": last.remaining,
        # F2c additive fields.
        "auto": True,
        "auto_source_order": order,
        "auto_complete": auto_complete,
        "auto_fetch_budget": fetch_budget,
        "auto_transitions": transitions,
        "source_progress": {
            name: {
                "existing_before": existing_counts.get(name, 0),
                "listed_through": max(
                    (r.next_offset for r in attempts if r.source == name), default=0
                ),
                "total": next(
                    (r.source_total for r in reversed(attempts)
                     if r.source == name and r.source_total is not None), None
                ),
                "remaining": next(
                    (r.remaining for r in reversed(attempts)
                     if r.source == name and r.remaining is not None), None
                ),
                "fetched": sum(r.fetched for r in attempts if r.source == name),
                "appended": sum(r.appended for r in attempts if r.source == name),
            }
            for name in order
        },
        "auto_attempts": [asdict(r) for r in attempts],
    }
    return merged, exit_code


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="GRM FIND-1 F2b -- chunked backfill fetch of historical FDA 483 / "
        "Warning Letter documents (--apply writes directly to Supabase raw_signals; "
        "bypasses Notion; robots Crawl-Delay=30 aware; 483/WL share a host).",
        allow_abbrev=False,
    )
    # --source is required unless --auto or --media-ids (checked in main -- explicit exit-2 check,
    # matching the existing credential-validation style).
    parser.add_argument("--source", choices=("fda483", "fda_wl"))
    parser.add_argument(
        "--media-ids", type=_parse_media_ids,
        help="FDA 483 PDF media IDs (one comma/space-separated list). Default: count DB "
        "matches only. --apply fetches all absent IDs without date or page limits. "
        "Incompatible with --auto, --offset, or --source fda_wl.",
    )
    parser.add_argument("--offset", type=int, default=None)  # manual mode default: 0
    parser.add_argument("--max-docs", type=int, default=200)
    parser.add_argument(
        "--auto-fetch-budget", type=int, default=300,
        help="Auto mode only: maximum real document fetches per source/run; list pages "
        "continue until this budget or source exhaustion (default: 300).",
    )
    parser.add_argument(
        "--auto", action="store_true", default=False,
        help="F2c unattended mode (daily cron): computes offset per source from the "
        "already-collected id count, 483 first then WL, at most one source fetches per "
        "run; exits cleanly with auto_complete=true once both backlogs are exhausted. "
        "Mutually exclusive with --source/--offset.",
    )
    parser.add_argument("--delay", type=float, default=FDA_BACKFILL_DELAY_SECONDS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", dest="apply", action="store_false",
        help="List + triage only (default); skip document fetches and writes.",
    )
    mode.add_argument(
        "--apply", action="store_true",
        help="Fetch documents and append new rows to Supabase raw_signals.",
    )
    parser.set_defaults(apply=False)
    parser.add_argument("--supabase-url", help="Falls back to $SUPABASE_URL")
    parser.add_argument("--service-role-key", help="Falls back to $SUPABASE_SERVICE_ROLE_KEY")
    parser.add_argument("--output", help="Optional path to also write the JSON report to.")
    return parser


def _configure_ledger(base_url: str, service_key: str, *, apply: bool) -> bool:
    """제외 장부(483) — 일일 수집과 같은 표·같은 규칙 버전·같은 스위치(ENABLE_INTAKE_EXCLUSION_LEDGER).
    dry-run 에서는 쓰지 않는다.

    읽기 실패는 막지 않는다(장부 없이 종전처럼 전량 판정). 쓰기 실패도 리포트에만 남긴다.
    """
    _xl.LEDGER.reset()
    if not apply or not env_flag("ENABLE_INTAKE_EXCLUSION_LEDGER"):
        return False
    if not _xl.LEDGER.configure(base_url, service_key, datetime.now(timezone.utc).date()):
        return False
    try:
        n = _xl.LEDGER.load_known((SOURCE_FDA_483,))
    except Exception as exc:  # noqa: BLE001
        _xl.LEDGER.load_failed = True
        n = 0
        _xl.LEDGER.last_error = type(exc).__name__
    if _xl.LEDGER.load_failed:
        print(f"WARNING: 제외 장부 읽기 실패({_xl.LEDGER.last_error}) — 장부 없이 진행", file=sys.stderr)
    else:
        print(f"제외 장부 483 {n}건 로드", file=sys.stderr)
    return True


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_arg_parser().parse_args(argv)

    if args.media_ids and (args.auto or args.offset is not None or args.source == "fda_wl"):
        print("collect_fda_backfill: --media-ids cannot be combined with --auto, --offset, "
              "or --source fda_wl", file=sys.stderr)
        return 2
    if args.auto and (args.source is not None or args.offset is not None):
        print(
            "collect_fda_backfill: --auto cannot be combined with --source/--offset "
            "(auto computes both itself)",
            file=sys.stderr,
        )
        return 2
    if not args.auto and args.source is None and args.media_ids is None:
        print("collect_fda_backfill: --source is required (or use --auto or --media-ids)", file=sys.stderr)
        return 2

    url = (args.supabase_url or os.environ.get("SUPABASE_URL") or "").strip()
    key = (args.service_role_key or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print(
            "collect_fda_backfill: --supabase-url/--service-role-key or "
            "$SUPABASE_URL/$SUPABASE_SERVICE_ROLE_KEY are required",
            file=sys.stderr,
        )
        return 2
    base = fsa._normalize_base_url(url)
    if base is None:
        print("collect_fda_backfill: SUPABASE_URL must start with https://", file=sys.stderr)
        return 2

    ledger_on = _configure_ledger(base, key, apply=args.apply)
    if args.media_ids:
        report, exit_code = run_483_media_ids(
            media_ids=args.media_ids, delay=args.delay, dry_run=not args.apply,
            base_url=base, service_key=key,
        )
        report_dict = asdict(report)
    elif args.auto:
        report_dict, exit_code = run_auto(
            max_docs=args.max_docs, delay=args.delay,
            fetch_budget=args.auto_fetch_budget,
            dry_run=not args.apply, base_url=base, service_key=key,
        )
    else:
        runner = _RUNNERS[args.source]
        report, exit_code = runner(
            offset=args.offset if args.offset is not None else 0,
            max_docs=args.max_docs, delay=args.delay,
            dry_run=not args.apply, base_url=base, service_key=key,
        )
        report_dict = asdict(report)

    if ledger_on:
        _xl.LEDGER.flush()
        report_dict["exclusion_ledger"] = _xl.LEDGER.summary()

    payload = json.dumps(report_dict, ensure_ascii=False, sort_keys=True, indent=2)
    print(payload)
    if args.output:
        Path(args.output).write_text(payload, encoding="utf-8")
    return exit_code


__all__ = [
    "BackfillFetchReport",
    "fetch_existing_document_ids",
    "run_483",
    "run_483_media_ids",
    "run_wl",
    "run_auto",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
