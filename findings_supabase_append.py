#!/usr/bin/env python3
"""FIND-1 M4a Supabase(PostgREST) direct append helpers for raw_signals and findings.

This module is side-effectful by design, but only when the caller explicitly
passes a Supabase base URL and a service-role key. It calls PostgREST over
HTTPS; it does not read/write SQLite and does not query Notion.

Record construction is fully delegated to the existing FIND-1 layers —
``findings_store.raw_signal_from_intake_item`` for raw_signals and
``findings_extractors.findings_from_raw_signal`` for findings — so this module
only adds the HTTP transport and the status/result vocabulary needed by
``collect_intake``. Records are validated locally with
``grm_findings.validate_raw_signal``/``validate_finding`` before any network
call; invalid records are never POSTed.

Status vocabulary (superset of findings_store's SQLite vocabulary, adding
"error" for HTTP/network failures that survive the retry budget):
  - RawSignalAppendResult (SQLite):              inserted | duplicate | invalid
  - SupabaseRawSignalAppendResult (this module):  inserted | duplicate | invalid | error
  - RawSignalWithFindingsAppendResult (SQLite):  inserted | duplicate | invalid | partial | raw_signal_inserted
  - SupabaseRawSignalWithFindingsAppendResult:    inserted | duplicate | invalid | partial | raw_signal_inserted | error

The service-role key is never included in any log line, exception message, or
result object — only exception types and HTTP status codes are summarized.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import requests

import findings_extractors
import findings_hand_worded
import findings_store
import grm_findings as gf
import mfds_person_names
from grm_cli import BULK_BATCH_MAX, BulkWriteError, BulkWriteRun
from grm_cli import normalize_supabase_url as _normalize_base_url
from grm_common import SOURCE_EU_GMP_NCR, SOURCE_FDA_WL, SOURCE_MHRA_GMP_NCR, log


DEFAULT_TIMEOUT_SECONDS = 15
_MAX_ATTEMPTS = 2  # initial try + 1 retry, for 5xx/timeout only

_FINDING_JSONB_COLUMNS = ("inspector_names", "cfr_refs", "mfds_refs")


@dataclass(frozen=True)
class SupabaseRawSignalAppendResult:
    status: str
    raw_signal_id: str = ""
    errors: tuple[str, ...] = ()

    @property
    def inserted(self) -> bool:
        return self.status == "inserted"


@dataclass(frozen=True)
class SupabaseRawSignalWithFindingsAppendResult:
    status: str
    raw_signal_id: str = ""
    raw_signal_status: str = ""
    findings_inserted: int = 0
    findings_duplicate: int = 0
    findings_invalid: int = 0
    errors: tuple[str, ...] = ()


def _raw_signal_payload(record: dict[str, Any]) -> dict[str, Any]:
    """raw_signals row for PostgREST. raw_json/row_json stay as text; no jsonb here."""
    return {
        key: record.get(key)
        for key in findings_store.RAW_SIGNAL_SQLITE_COLUMNS
        if key in record
    }


def _finding_payload(record: dict[str, Any]) -> dict[str, Any]:
    """findings row for PostgREST. inspector_names/cfr_refs/mfds_refs stay Python
    lists (jsonb columns) — never JSON-serialized to text, unlike the SQLite path.
    """
    payload: dict[str, Any] = {}
    for key in findings_store.FINDING_SQLITE_COLUMNS:
        if key not in record:
            continue
        value = record.get(key)
        if key in _FINDING_JSONB_COLUMNS:
            payload[key] = list(value) if isinstance(value, list) else []
        elif key == "confidence":
            payload[key] = float(value) if value is not None else 0.0
        else:
            payload[key] = value
    return payload


def _changed_rows(
    base_url: str, service_key: str, table: str, rows: list[dict[str, Any]], on_conflict: str,
) -> list[dict[str, Any]]:
    """Resume large FDA fiscal-year loads from the values already in the target.

    대상에 없는 줄이 먼저, 값이 바뀐 줄이 뒤다 — 한 실행의 쓰기 한도에 걸려도 새 줄부터 들어간다."""
    from findings_supabase_backfill import _fetch_all_pages

    keys = on_conflict.split(",")
    years = sorted({row["fiscal_year"] for row in rows})
    existing = _fetch_all_pages(
        base_url, service_key, table, select=",".join(rows[0]), page_size=500,
        order=",".join(f"{key}.asc" for key in keys),
        extra_params={"fiscal_year": f"in.({','.join(map(str, years))})"},
    )

    def row_key(row):
        return tuple(row[key] for key in keys)

    stored = {row_key(row): row for row in existing}
    return sorted((row for row in rows if stored.get(row_key(row)) != row),
                  key=lambda row: row_key(row) in stored)


def _post_rows(
    base_url: str,
    service_key: str,
    table: str,
    rows: list[dict[str, Any]],
    on_conflict: str,
    *,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    resolution: str = "ignore-duplicates",
) -> tuple[int, list[dict[str, Any]] | None, str]:
    """POST rows to PostgREST.

    Returns (status_code, returned_rows_or_None, error_summary). error_summary
    is "" on success (2xx). On failure it is either "timeout", an exception
    type name, or "http_{status}" — never exception text, so a service-role
    key embedded in a lower-level transport error can never leak through it.

    Retries once (total 2 attempts) for 5xx responses or a request timeout.
    Any other exception or 4xx status fails immediately without retry.

    `resolution` picks the PostgREST conflict policy and **defaults to the
    append-only behaviour every collector relies on** (`ignore-duplicates`: an
    existing row is left untouched and simply not returned). Repairing an existing
    raw_signals row never goes through here: since R3 (2026-11-12) it goes through
    `raw_versioning.apply_record` / `replace_raw` → `raw_signal_apply_version`
    (migration 148), and migration 150's trigger rejects raw_json/row_json/raw_sha256
    changes made any other way (including `merge-duplicates`). Do not flip the
    default: silently overwriting on re-collection would let a degraded run clobber
    good data.
    """
    if len(rows) > BULK_BATCH_MAX:
        return 0, None, "bulk_batch_limit"
    url = f"{base_url}/rest/v1/{table}"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Prefer": f"resolution={resolution},return=representation",
    }
    params = {"on_conflict": on_conflict} if on_conflict else None

    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            resp = requests.post(url, params=params, json=rows, headers=headers, timeout=timeout)
        except requests.exceptions.Timeout:
            if attempt < _MAX_ATTEMPTS:
                continue
            return 0, None, "timeout"
        except requests.exceptions.RequestException as exc:
            # Non-timeout transport errors fail immediately — no retry.
            return 0, None, type(exc).__name__

        if resp.status_code >= 500:
            if attempt < _MAX_ATTEMPTS:
                continue
            return resp.status_code, None, f"http_{resp.status_code}"
        if resp.status_code >= 400:
            return resp.status_code, None, f"http_{resp.status_code}"

        try:
            data = resp.json()
        except ValueError:
            return resp.status_code, [], ""
        return resp.status_code, (data if isinstance(data, list) else []), ""

    return 0, None, "retry_exhausted"  # unreachable safety net


def _append_raw_signal(
    base_url: str,
    service_key: str,
    record: dict[str, Any],
) -> SupabaseRawSignalAppendResult:
    errors = tuple(gf.validate_raw_signal(record))
    raw_signal_id = str(record.get("raw_signal_id") or "")
    if errors:
        return SupabaseRawSignalAppendResult("invalid", raw_signal_id=raw_signal_id, errors=errors)

    status, rows, err = _post_rows(
        base_url, service_key, "raw_signals", [_raw_signal_payload(record)], "raw_signal_id",
    )
    if err:
        return SupabaseRawSignalAppendResult(
            "error", raw_signal_id=raw_signal_id, errors=(f"raw_signals POST failed: {err}",),
        )
    if (record.get("source"), record.get("source_kind")) == ("MFDS", "gmp-inspection"):
        # 파생 표의 오류가 원문·findings 적재를 중단시키지 않게 격리한다.
        # 중복 수집 때 입력이 저장 원문과 다르면 RPC의 원문 해시 검사가 거부한다.
        from grm_common import log
        try:
            from mfds_inspection_attendees_store import sync_attendees
            sync_attendees(base_url, service_key, record)
        except Exception as exc:
            log("WARN", f"MFDS 실사자 경로: {type(exc).__name__}")
    if rows:
        return SupabaseRawSignalAppendResult("inserted", raw_signal_id=raw_signal_id)
    return SupabaseRawSignalAppendResult("duplicate", raw_signal_id=raw_signal_id)


def _append_findings_row_by_row(
    base_url: str,
    service_key: str,
    findings: list[dict[str, Any]],
) -> tuple[int, int, bool, list[str]]:
    inserted = 0
    duplicate = 0
    errors: list[str] = []

    def send(batch, _offset):
        nonlocal inserted, duplicate
        finding = batch[0]
        status, rows, err = _post_rows(
            base_url, service_key, "findings", [_finding_payload(finding)], "finding_id",
        )
        if status == 409:
            # Row-level conflict on the md5(finding_text) unique index that the
            # batch on_conflict target (finding_id) cannot express — treat as
            # a content-level duplicate, matching the SQLite dedupe semantics.
            duplicate += 1
            return True
        if err:
            errors.append(f"findings row POST failed finding_id={finding.get('finding_id', '')}: {err}")
            return False
        if rows:
            inserted += 1
        else:
            duplicate += 1
        return True

    try:
        BulkWriteRun().write(findings, send, batch_size=1)
    except BulkWriteError as exc:
        errors.append(str(exc))
    return inserted, duplicate, bool(errors), errors


def _is_admin_action(finding: dict[str, Any]) -> bool:
    return (finding.get("source"), finding.get("document_type")) == ("MFDS", "admin-action")


def _without_stored_twins(
    base_url: str, service_key: str, findings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], set[str]]:
    """(저장된 경고서한 지적과 끝부호·따옴표만 다른 글을 뺀 목록, 저장된 번호들). 조회 실패는 RuntimeError.

    [2026-12-26] finding_id 도 유니크 인덱스도 글에서 나온다. 추출기가 끝에 '…' 를 붙이던 때 저장한 글을 지금 다시
    뽑으면 번호가 달라, 같은 지적이 두 건이 된다. 수집·보강·재추출이 모두 이 함수로 넣으므로 여기서 막는다.
    [2026-12-29] 식약처 행정처분도 같다 — 표기가 달라지면 번호도 달라진다. 양쪽을 같은 표기로 맞춰 견준다."""
    raw_ids = sorted({str(f.get("raw_signal_id") or "") for f in findings
                      if f.get("source") == SOURCE_FDA_WL or _is_admin_action(f)} - {""})
    if not raw_ids:
        return findings, set()
    from findings_supabase_backfill import _fetch_all_pages
    from raw_body_followup import _same_key

    admin_ids = {str(f.get("raw_signal_id") or "") for f in findings if _is_admin_action(f)}
    stored: dict[tuple[str, str], set[str]] = {}
    for start in range(0, len(raw_ids), _EXISTING_IDS_CHUNK):
        for row in _fetch_all_pages(
            base_url, service_key, "findings", select="finding_id,raw_signal_id,finding_text",
            page_size=500, order="finding_id.asc",
            extra_params={"raw_signal_id": f"in.({','.join(raw_ids[start:start + _EXISTING_IDS_CHUNK])})"},
        ):
            key = (str(row.get("raw_signal_id") or ""), _same_key(mfds_person_names.mask_admin_text(str(row.get("finding_text") or ""))
                                                                  if str(row.get("raw_signal_id") or "") in admin_ids
                                                                  else row.get("finding_text")))
            stored.setdefault(key, set()).add(str(row.get("finding_id") or ""))
    kept = []
    for f in findings:
        ids = stored.get((str(f.get("raw_signal_id") or ""), _same_key(f.get("finding_text"))), set())
        if not ids or str(f.get("finding_id") or "") in ids:
            kept.append(f)
    return kept, {i for ids in stored.values() for i in ids}


def _append_findings_batch(
    base_url: str,
    service_key: str,
    findings: list[dict[str, Any]],
    *,
    bulk: BulkWriteRun | None = None,
    new_document: bool = False,
    approved_ids: Iterable[str] = (),
) -> tuple[int, int, bool, list[str]]:
    """findings 를 넣는다. new_document=True 는 방금 처음 저장한 문서(견줄 옛 글이 없다)일 때만 준다.

    표기를 사람이 정한 서한(`findings_hand_worded`)의 새 글은 넣지 않고 번호를 errors 에 담아 알린다(실패로 세지 않는다).
    approved_ids = 사람이 승인한 글 번호."""
    if not findings:
        return 0, 0, False, []

    inserted = 0
    duplicate = 0
    notices: list[str] = []
    stored_ids: set[str] = set()
    if not new_document:
        try:
            kept, stored_ids = _without_stored_twins(base_url, service_key, findings)
        except RuntimeError as exc:     # 견줄 수 없으면 넣지 않는다 — 두 건이 되는 것보다 다음 실행이 낫다
            return 0, 0, True, [str(exc)]
        duplicate = len(findings) - len(kept)
        findings = kept
    findings, held = findings_hand_worded.split_held(findings, stored_ids, approved_ids)
    if held:
        notices.append(findings_hand_worded.held_message(held))
        log("WARN", notices[0])
    if not findings:
        return 0, duplicate, False, notices
    if ids := mfds_person_names.note(findings):     # 공개 로그 — 건수만
        log("WARN", f"식약처 문서 {len(ids)}건은 사람이 읽어 봐야 함")
    errors: list[str] = []

    def send(batch, _offset):
        nonlocal inserted, duplicate
        status, rows, err = _post_rows(
            base_url, service_key, "findings", [_finding_payload(f) for f in batch], "finding_id",
        )
        if status == 409:
            added, duplicates, had_error, row_errors = _append_findings_row_by_row(
                base_url, service_key, batch,
            )
            inserted += added
            duplicate += duplicates
            errors.extend(row_errors)
            return not had_error
        if err:
            errors.append(f"findings batch POST failed: {err}")
            return False
        added = len(rows or [])
        inserted += added
        duplicate += len(batch) - added
        return True

    try:
        (bulk or BulkWriteRun()).write(findings, send)
    except BulkWriteError as exc:
        errors.append(str(exc))
    return inserted, duplicate, bool(errors), notices + errors


def _append_raw_signal_with_findings(
    base_url: str,
    service_key: str,
    raw_signal: dict[str, Any],
    findings: list[dict[str, Any]],
) -> SupabaseRawSignalWithFindingsAppendResult:
    raw_result = _append_raw_signal(base_url, service_key, raw_signal)
    raw_signal_id = raw_result.raw_signal_id or str(raw_signal.get("raw_signal_id") or "")
    if raw_result.status in ("invalid", "error"):
        return SupabaseRawSignalWithFindingsAppendResult(
            raw_result.status,
            raw_signal_id=raw_signal_id,
            raw_signal_status=raw_result.status,
            errors=raw_result.errors,
        )

    # [NCR 나누기 2026-12-25] 이미 저장된 부적합 문서를 되짚어 다시 받으면 새 규칙이 결함별 줄을 내는데, 저장된 옛
    # 통째 1건과 나란히 들어가면 같은 글이 두 번 보인다. 저장된 문서는 여기서 새로 나누지 않는다(지적이 하나도
    # 없는 문서는 findings_supabase_backfill 이 채운다).
    if (raw_result.status == "duplicate" and len(findings) > 1
            and str(raw_signal.get("source") or "") in (SOURCE_EU_GMP_NCR, SOURCE_MHRA_GMP_NCR)):
        findings = []

    # [2026-12-28] 저장된 식약처 실사도 같다 — 표를 더 잘 읽게 되면 뭉친 옛 1건 옆에 줄마다 새 지적이 들어간다.
    if (raw_result.status == "duplicate" and findings
            and (raw_signal.get("source"), raw_signal.get("source_kind")) == ("MFDS", "gmp-inspection")):
        log("WARN", f"이미 저장된 식약처 실사 {raw_signal.get('document_id')}: 읽은 지적 {len(findings)}건은 여기서 넣지 않음")
        findings = []

    invalid = 0
    errors: list[str] = []
    valid_findings: list[dict[str, Any]] = []
    for finding in findings:
        if str(finding.get("raw_signal_id") or "") != raw_signal_id:
            invalid += 1
            errors.append("findings.raw_signal_id must match raw_signals.raw_signal_id")
            continue
        finding_errors = gf.validate_finding(finding)
        if finding_errors:
            invalid += 1
            errors.extend(finding_errors)
            continue
        valid_findings.append(finding)

    inserted, duplicate, had_error, batch_errors = _append_findings_batch(
        base_url, service_key, valid_findings, new_document=raw_result.status == "inserted",
    )
    errors.extend(batch_errors)

    if had_error and not inserted and not duplicate:
        status = "error"
    elif invalid and not (inserted or duplicate or raw_result.status == "inserted"):
        status = "invalid"
    elif invalid or had_error:
        status = "partial"
    elif inserted:
        status = "inserted"
    elif raw_result.status == "inserted":
        status = "raw_signal_inserted"
    else:
        status = "duplicate"

    return SupabaseRawSignalWithFindingsAppendResult(
        status,
        raw_signal_id=raw_signal_id,
        raw_signal_status=raw_result.status,
        findings_inserted=inserted,
        findings_duplicate=duplicate,
        findings_invalid=invalid,
        errors=tuple(errors),
    )


def append_intake_item_to_supabase(
    base_url: str,
    service_key: str,
    item: Any,
    *,
    collected_at: Any = "",
) -> SupabaseRawSignalAppendResult:
    """Append one Intake item's raw_signal only, via PostgREST."""
    base = _normalize_base_url(base_url)
    if base is None:
        return SupabaseRawSignalAppendResult(
            "invalid", errors=("SUPABASE_URL must start with https://",),
        )
    record = findings_store.raw_signal_from_intake_item(item, collected_at=collected_at)
    return _append_raw_signal(base, service_key, record)


def append_intake_item_with_findings_to_supabase(
    base_url: str,
    service_key: str,
    item: Any,
    *,
    collected_at: Any = "",
) -> SupabaseRawSignalWithFindingsAppendResult:
    """Append one Intake item's raw_signal and derived findings, via PostgREST.

    collect_intake calls this helper only behind explicit FIND-1 feature flags.
    If the raw_signal is invalid or the raw_signal POST errors out, findings
    are never attempted.
    """
    base = _normalize_base_url(base_url)
    if base is None:
        return SupabaseRawSignalWithFindingsAppendResult(
            "invalid", errors=("SUPABASE_URL must start with https://",),
        )
    record = findings_store.raw_signal_from_intake_item(item, collected_at=collected_at)
    findings = findings_extractors.findings_from_raw_signal(record)
    return _append_raw_signal_with_findings(base, service_key, record, findings)


_EXISTING_IDS_CHUNK = 80  # in.(...) 필터 URL 길이 상한(raw_signal_id 31자 x 80 ≈ 2.6KB)


def existing_raw_signal_ids(
    base_url: str,
    service_key: str,
    raw_signal_ids: list[str],
    *,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> set[str] | None:
    """Return which of ``raw_signal_ids`` already exist in Supabase raw_signals.

    Returns None if any lookup fails (after one retry for 5xx/timeout), so the
    caller can skip work instead of guessing -- never a partial set. Like
    _post_rows, failures never surface exception text (service-role key safety).
    """
    base = _normalize_base_url(base_url)
    if base is None:
        return None
    ids = sorted({i for i in raw_signal_ids if i})
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    found: set[str] = set()
    for start in range(0, len(ids), _EXISTING_IDS_CHUNK):
        chunk = ids[start:start + _EXISTING_IDS_CHUNK]
        params = {"select": "raw_signal_id",
                  "raw_signal_id": "in.(" + ",".join(chunk) + ")"}
        rows = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                resp = requests.get(f"{base}/rest/v1/raw_signals", params=params,
                                    headers=headers, timeout=timeout)
            except requests.exceptions.Timeout:
                if attempt < _MAX_ATTEMPTS:
                    continue
                return None
            except requests.exceptions.RequestException:
                return None
            if resp.status_code >= 500 and attempt < _MAX_ATTEMPTS:
                continue
            if resp.status_code >= 400:
                return None
            try:
                data = resp.json()
            except ValueError:
                return None
            rows = data if isinstance(data, list) else None
            break
        if rows is None:
            return None
        found.update(str(r.get("raw_signal_id") or "") for r in rows if isinstance(r, dict))
    found.discard("")
    return found
