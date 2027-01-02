#!/usr/bin/env python3
"""FIND-1 M6b/M8a findings translation export/apply tool.

Operational status (M8a): the SQLite sidecar is a July backfill snapshot plus
a local-dev convenience copy -- the system of record for newly ingested
findings is the live Supabase database (see --source below).

This module never generates translations itself -- an LLM-driven session does
that offline against the plan JSON this tool exports. This tool only performs
deterministic, guarded work:

  --export  read-only extraction of untranslated findings (finding_text_ko ==
            '') into a translation-plan JSON that a translator/LLM session
            fills in (finding_text_ko + translation_method per item).

  --apply   guarded, all-or-nothing validation and application of a completed
            plan back onto the SQLite sidecar, plus an optional one-shot
            Postgres UPDATE SQL file for the live database.

Validation is intentionally strict and all-or-nothing: if any item in the
plan fails validation, nothing is written -- not to the sidecar, not to
--sql-output, and not to --outbox-output -- and the process exits 3. Sidecar
writes additionally require the explicit --write-file guard (mirroring the
other guarded writers in this repo); without it, --apply is always a dry-run
that still fully validates and still reports what would change.

[FIND-1 M9b] --outbox-output writes a queued translation batch JSON
(grm-findings-translation-outbox/v1 item shape: finding_id/finding_text/
finding_text_ko/translation_method) that a separate, LLM-free CI script --
findings_translate_apply_service.py -- later PATCHes onto the live Supabase
database with the service-role key. This module never performs that PATCH
itself; it only ever produces the file.

--source {sqlite,supabase} (default: sqlite) selects where findings are read
from. supabase mode talks to the live database anon-key, read-only (RLS) via
PostgREST: --export and --apply both call the RPC bridge in
web/migrations/009_findings_translation_bridge.sql (findings_translation_queue /
findings_translation_rows), which deliberately bypasses the 006 public-read RLS
gate -- that gate hides every untranslated row from a plain anon GET, which would
otherwise make this tool blind to the very rows it exists to translate. Falls
back to the legacy gate-limited REST GET path only if the RPC is unreachable
(HTTP 404, i.e. 009 hasn't been applied to that environment yet). There is no
live write path -- --apply --source supabase requires --sql-output (the
resulting SQL is applied by a human via the Supabase SQL Editor) and rejects
--write-file with exit 2.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

import findings_views as views
import grm_findings as gf
import ko_source_check
import ko_wording_guard
from findings_supabase import pg_quote_text
from grm_cli import header_ci as _header_ci
from grm_cli import load_json_object as _load_json
from grm_cli import normalize_supabase_url as _normalize_supabase_url
from grm_cli import write_json as _write_json


TRANSLATION_PLAN_SCHEMA_VERSION = "grm-findings-translation-plan/v1"
TRANSLATION_APPLY_SCHEMA_VERSION = "grm-findings-translation-apply/v1"

# gf.TRANSLATION_METHODS includes '' (the "not yet translated" sentinel); a
# submitted translation must pick one of the two real methods.
_ALLOWED_TRANSLATION_METHODS = tuple(m for m in gf.TRANSLATION_METHODS if m)

_HANGUL_RE = re.compile(r"[가-힣]")

# [WL 절단 복원 · 2026-10-31] plan/outbox 항목 종류. `kind` 키가 없으면 기존 번역 항목(동작 불변).
# restore = 옛 480자 상한으로 잘린 WL 행의 영문을 새 본문으로 바꾸고 국문을 같은 PATCH 로 채우는
# 항목. 계획은 backfill_wl_truncation_restore.py(Actions 아티팩트)가 만들고, --export-restore 가
# 라이브에서 아직 옛 본문인 것만 고른다.
RESTORE_KIND = "restore"
RESTORE_PLAN_SCHEMA_VERSION = "grm-wl-truncation-restore-plan/v1"
_MD5_RE = re.compile(r"[0-9a-f]{32}")


def _md5_text(text: str) -> str:
    """Postgres md5(finding_text) 와 같은 값(UTF-8 바이트의 md5 hex)."""
    return hashlib.md5(str(text).encode("utf-8")).hexdigest()

_EXPORT_COLUMNS = (
    "finding_id",
    "source",
    "agency",
    "category_code",
    "category_label_ko",
    "published_date",
    "firm_name",
    "finding_text",
)

# Supabase(PostgREST) export selects finding_text_ko/translation_method directly
# (the eq.'' filter guarantees both are empty strings on every returned row),
# instead of the SQLite path's local `_fetch_untranslated`, which stamps them
# onto each item in Python after a plain SELECT.
_EXPORT_COLUMNS_SUPABASE = _EXPORT_COLUMNS + ("finding_text_ko", "translation_method")

_SUPABASE_HTTP_TIMEOUT_SECONDS = 15
_SUPABASE_MAX_ATTEMPTS = 2  # initial try + 1 retry, for 5xx/timeout only
_SUPABASE_EXPORT_LIMIT = 1000
_SUPABASE_VALIDATE_BATCH_SIZE = 20  # finding_id=in.(...) batch size (URL length defense)

# [RLS bridge] RPC names from web/migrations/009_findings_translation_bridge.sql. Both
# are SECURITY DEFINER and bypass the 006_findings_publish_gate.sql public-read RLS
# policy on purpose -- that gate hides every untranslated row from the anon key this
# module uses, which otherwise makes --export/--apply --source supabase blind to the
# very rows they exist to find (see 009's header comment for the full rationale).
_RPC_TRANSLATION_QUEUE = "findings_translation_queue"
_RPC_TRANSLATION_ROWS = "findings_translation_rows"


# ---------------------------------------------------------------------------
# Mode A: --export (read-only)
# ---------------------------------------------------------------------------


def _fetch_untranslated(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    columns_sql = ", ".join(_EXPORT_COLUMNS)
    sql = (
        f"SELECT {columns_sql} FROM findings WHERE finding_text_ko = '' "
        "ORDER BY published_date DESC, finding_id ASC"
    )
    rows = conn.execute(sql).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        record = dict(row)
        record["finding_text_ko"] = ""
        record["translation_method"] = ""
        items.append(record)
    return items


def build_translation_plan(db_path: str | Path) -> dict[str, Any]:
    """Extract untranslated findings into a translation-plan JSON (read-only)."""
    conn = views.open_findings_db_readonly(db_path)
    try:
        findings_total = int(conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0])
        items = _fetch_untranslated(conn)
    finally:
        conn.close()

    return {
        "schema_version": TRANSLATION_PLAN_SCHEMA_VERSION,
        "source_db": {
            "file_name": Path(db_path).name,
            "findings_total": findings_total,
            "untranslated": len(items),
        },
        "items": items,
    }


# ---------------------------------------------------------------------------
# Mode A2: --source supabase (read-only, live PostgREST via anon key)
# ---------------------------------------------------------------------------


def _supabase_get(
    base_url: str,
    anon_key: str,
    path: str,
    params: dict[str, str],
    *,
    extra_headers: dict[str, str] | None = None,
    timeout: int = _SUPABASE_HTTP_TIMEOUT_SECONDS,
) -> tuple[int, Any, dict[str, Any], str]:
    """GET one PostgREST resource with the (public) anon key.

    Returns (status_code, parsed_json_or_None, response_headers, error_summary).
    error_summary is "" on 2xx, else "timeout", an exception type name, or
    "http_{status}". Retries once for 5xx responses or a request timeout
    (mirrors findings_supabase_append._post_rows' retry contract). The anon
    key is a public value by design but is still never included in
    error_summary or any exception text, by convention with the rest of this
    module's Supabase transport code.
    """
    url = f"{base_url}/rest/v1/{path}"
    headers = {"apikey": anon_key, "Authorization": f"Bearer {anon_key}"}
    if extra_headers:
        headers.update(extra_headers)

    for attempt in range(1, _SUPABASE_MAX_ATTEMPTS + 1):
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=timeout)
        except requests.exceptions.Timeout:
            if attempt < _SUPABASE_MAX_ATTEMPTS:
                continue
            return 0, None, {}, "timeout"
        except requests.exceptions.RequestException as exc:
            return 0, None, {}, type(exc).__name__

        if resp.status_code >= 500:
            if attempt < _SUPABASE_MAX_ATTEMPTS:
                continue
            return resp.status_code, None, dict(resp.headers), f"http_{resp.status_code}"
        if resp.status_code >= 400:
            return resp.status_code, None, dict(resp.headers), f"http_{resp.status_code}"

        try:
            data = resp.json()
        except ValueError:
            data = None
        return resp.status_code, data, dict(resp.headers), ""

    return 0, None, {}, "retry_exhausted"  # unreachable safety net


# ★RPC 시간 계측(2026-11-26). 번역 루틴은 **anon 키**로 RPC 를 부른다 — anon 의 statement_timeout 은
#   3초다. findings_translation_queue 가 조건 글자 차이로 부분 인덱스를 못 타고 전 행을 훑다가 11-26 에
#   두 번 3초를 넘었다(170 이 고침). 넘고 나서야 아는 구조였다 → 호출마다 걸린 ms 를 RPC_MS 에 남기고,
#   3초의 절반을 넘으면 GitHub Actions 경고(::warning)로 **넘기 전에** 띄운다. 5xx 면 PostgREST 오류 코드
#   (57014 = 시간 초과)를 오류 문자열에 붙인다 — 시간 초과인지 고장인지 바로 갈린다.
ANON_STATEMENT_TIMEOUT_MS = 3000
RPC_SLOW_WARN_MS = ANON_STATEMENT_TIMEOUT_MS // 2
RPC_MS: dict[str, int] = {}


def _note_rpc_ms(function_name: str, ms: int) -> None:
    RPC_MS[function_name] = ms
    if ms > RPC_SLOW_WARN_MS:
        print(f"::warning title=RPC 지연 {function_name}::{ms}ms — anon statement_timeout "
              f"{ANON_STATEMENT_TIMEOUT_MS}ms 의 절반({RPC_SLOW_WARN_MS}ms)을 넘었다. 넘으면 500 이 난다.",
              file=sys.stderr)


def _postgrest_error_code(resp: Any) -> str:
    """PostgREST 오류 본문의 `code`(예: '57014')만. 형식이 다르면 ''. message 는 싣지 않는다."""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        return ""
    code = body.get("code") if isinstance(body, dict) else None
    if isinstance(code, str) and code.isascii() and code.isalnum() and len(code) <= 8:
        return code
    return ""


def _supabase_post_rpc(
    base_url: str,
    anon_key: str,
    function_name: str,
    body: dict[str, Any],
    *,
    timeout: int = _SUPABASE_HTTP_TIMEOUT_SECONDS,
) -> tuple[int, Any, dict[str, Any], str]:
    """POST one PostgREST RPC resource (rpc/<function_name>) with the (public) anon key.

    Mirrors _supabase_get's contract exactly (same retry-once-on-5xx/timeout rule, same
    (status_code, parsed_json_or_None, response_headers, error_summary) return shape,
    same anon-key-never-in-error-text convention) -- just POST + a JSON body instead of
    GET + query params, which is PostgREST's calling convention for functions (RPC).
    """
    url = f"{base_url}/rest/v1/rpc/{function_name}"
    headers = {
        "apikey": anon_key,
        "Authorization": f"Bearer {anon_key}",
        "Content-Type": "application/json",
    }

    for attempt in range(1, _SUPABASE_MAX_ATTEMPTS + 1):
        started = time.monotonic()
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=timeout)
        except requests.exceptions.Timeout:
            if attempt < _SUPABASE_MAX_ATTEMPTS:
                continue
            return 0, None, {}, "timeout"
        except requests.exceptions.RequestException as exc:
            return 0, None, {}, type(exc).__name__

        elapsed_ms = int(round((time.monotonic() - started) * 1000))
        if resp.status_code >= 500:
            if attempt < _SUPABASE_MAX_ATTEMPTS:
                continue
            code = _postgrest_error_code(resp)
            suffix = f" code={code}" if code else ""
            if code == "57014":
                suffix += f" statement_timeout {ANON_STATEMENT_TIMEOUT_MS // 1000}s 초과"
            return resp.status_code, None, dict(resp.headers), f"http_{resp.status_code}{suffix}"
        if resp.status_code >= 400:
            return resp.status_code, None, dict(resp.headers), f"http_{resp.status_code}"

        try:
            data = resp.json()
        except ValueError:
            data = None
        _note_rpc_ms(function_name, elapsed_ms)
        return resp.status_code, data, dict(resp.headers), ""

    return 0, None, {}, "retry_exhausted"  # unreachable safety net


def _fetch_untranslated_supabase_legacy(
    base_url: str, anon_key: str,
) -> tuple[list[dict[str, Any]], str]:
    """Pre-009 REST GET export path -- gate-limited (006 hides untranslated rows from
    anon), kept only as a fallback for environments where 009's RPC isn't deployed yet
    (PostgREST answers 404/PGRST202 for an unknown function). Returns (items, error)."""
    status, data, _headers, err = _supabase_get(
        base_url,
        anon_key,
        "findings",
        params={
            "select": ",".join(_EXPORT_COLUMNS_SUPABASE),
            "finding_text_ko": "eq.",
            "order": "published_date.desc,finding_id.asc",
            "limit": str(_SUPABASE_EXPORT_LIMIT),
        },
    )
    if err:
        return [], err
    if not isinstance(data, list):
        return [], "invalid_response_shape"
    return [dict(row) for row in data], ""


def _fetch_untranslated_supabase(
    base_url: str, anon_key: str,
) -> tuple[list[dict[str, Any]], int | None, str, str]:
    """Read-only export of untranslated findings. Returns (items, untranslated_total,
    error, queue_source).

    Primary path: POST rpc/findings_translation_queue (009_findings_translation_bridge.sql)
    -- a SECURITY DEFINER RPC that bypasses the 006 public-read RLS gate, which otherwise
    hides every untranslated row from the anon key this module uses (see 009's header
    comment for the full rationale -- the 006 gate is a web-display-quality gate, not a
    confidentiality gate, and this RPC's only consumer is this translation tool).

    Falls back to the legacy REST GET (gate-limited, pre-009 behavior) only when the RPC
    itself is missing (HTTP 404, PostgREST's PGRST202 "function not found") -- e.g. an
    environment 009 hasn't been applied to yet. Any other error is returned as-is.

    queue_source is "rpc" (untranslated_total is the exact live count from the RPC
    envelope) or "legacy_rest_gate_limited" (fallback -- untranslated_total is None, the
    caller falls back to len(items), and that count is known to undercount due to the
    006 gate).
    """
    status, data, _headers, err = _supabase_post_rpc(
        base_url,
        anon_key,
        _RPC_TRANSLATION_QUEUE,
        {"p_limit": _SUPABASE_EXPORT_LIMIT},
    )
    if err == "http_404":
        items, legacy_err = _fetch_untranslated_supabase_legacy(base_url, anon_key)
        return items, None, legacy_err, "legacy_rest_gate_limited"
    if err:
        return [], None, err, "rpc"
    if not isinstance(data, dict):
        return [], None, "invalid_response_shape", "rpc"
    items = data.get("items")
    total = data.get("untranslated_total")
    if not isinstance(items, list) or not isinstance(total, int):
        return [], None, "invalid_response_shape", "rpc"
    return [dict(row) for row in items], total, "", "rpc"


def _fetch_findings_total_supabase(base_url: str, anon_key: str) -> int:
    """Total row count of public.findings via Content-Range (Prefer: count=exact).

    Returns -1 (never raises) if the count cannot be determined -- the report
    surfaces this explicitly rather than failing the whole export over a
    count-only signal.
    """
    _status, _data, headers, err = _supabase_get(
        base_url,
        anon_key,
        "findings",
        params={"select": "finding_id", "limit": "1"},
        extra_headers={"Prefer": "count=exact"},
    )
    if err:
        return -1
    content_range = _header_ci(headers, "Content-Range")
    if "/" not in content_range:
        return -1
    total_part = content_range.rsplit("/", 1)[-1]
    try:
        return int(total_part)
    except ValueError:
        return -1


def build_translation_plan_supabase(base_url: str, anon_key: str) -> dict[str, Any]:
    """Extract untranslated findings from the live Supabase database (read-only).

    Raises ValueError on a malformed base_url or a network/HTTP failure -- callers
    (the CLI) turn that into an exit 2 with the error summary, never a stack trace
    that could echo the anon key.
    """
    base = _normalize_supabase_url(base_url)
    if base is None:
        raise ValueError("findings_translate: --supabase-url must start with https://")

    items, untranslated_total, err, queue_source = _fetch_untranslated_supabase(base, anon_key)
    if err:
        raise ValueError(f"findings_translate: supabase export failed: {err}")

    findings_total = _fetch_findings_total_supabase(base, anon_key)
    host = urlsplit(base).netloc or base

    # RPC mode reports the exact live untranslated count in the envelope even when the
    # page of items is capped -- prefer it. Legacy fallback has no such count (it never
    # did), so len(items) remains the only signal, same as before 009 existed.
    untranslated_count = untranslated_total if untranslated_total is not None else len(items)

    plan: dict[str, Any] = {
        "schema_version": TRANSLATION_PLAN_SCHEMA_VERSION,
        "source_db": {
            "file_name": f"supabase:{host}",
            "findings_total": findings_total,
            "untranslated": untranslated_count,
        },
        "items": items,
        # [RLS bridge] "rpc" (009's findings_translation_queue served this export) or
        # "legacy_rest_gate_limited" (009 wasn't reachable -- fell back to the pre-009
        # REST GET path, which the 006 gate silently truncates to near-zero rows).
        "queue_source": queue_source,
    }
    if findings_total == -1:
        # Additive field: the exact-count probe failed; the export itself is intact.
        plan["count_unavailable"] = True
    if queue_source == "rpc":
        if untranslated_total is not None and len(items) < untranslated_total:
            plan["truncated_possible"] = True
    elif len(items) == _SUPABASE_EXPORT_LIMIT:
        plan["truncated_possible"] = True
    return plan


# ---------------------------------------------------------------------------
# Mode B: --apply (guarded)
# ---------------------------------------------------------------------------


# [앞에 문장이 붙은 글 · 2026-12-23] 새 영문 = 새 앞부분 + 라이브 영문 전체. 라이브 국문을 버리지 않고
# 새로 필요한 앞부분만 번역한다. 나누는 자리는 코드가 정하고, 적용할 때 라이브에서 **다시 계산해** 대조한다.
KEEP_KO_KEY = "finding_text_ko_keep"       # 그대로 둘 라이브 국문
HEAD_EN_KEY = "translate_text"             # 번역할 영문(새 앞부분 + 필요하면 옛 첫 문장)
HEAD_KO_KEY = "finding_text_ko_head"       # 번역자가 채울 칸
_EN_SENT_END_RE = re.compile(r"(?<=[a-z0-9)\]”\"])\.\s+(?=[A-Z0-9“\"•(\[])")
_KO_SENT_END_RE = re.compile(r"(?<=[가-힣)\]])\.\s+(?=\S)")
_SENT_DONE_RE = re.compile(r"[.?!:][”\")\]]?(?:\s+\d{1,2})?$")
_LONG_NUMBER_RE = re.compile(r"\d{3,}")
# 실행기 출력이 잘린 흔적이 그대로 저장된 국문('…9468 tokens truncated…', 2026-12-23 실측 공개 10행). 가운데가 비었고
# 뒤에 다른 서한의 글이 붙은 것도 있어 한 글자도 살리지 않는다.
_KO_CUT_MARK_RE = re.compile(r"\d[\d,]*\s+(?:tokens|chars|characters|lines)\s+truncated")
# [2026-12-23] 국문 어미 깨짐 꼴 — 483 공개 행 2024년분에서 "않았다" 대신 "않했다"가 저장된 일(517행)·"없었다" 대신 "없했다"·
# "부족하다" 대신 "부족한다"가 나온 일이 있었다. 이 꼴이 든 국문은 그 항목만 적용에서 뺀다(보류) — 한 행 때문에 하루치 배치가 서면 안 된다.
# 정상 낱말을 건드리지 않게 각 꼴을 좁게 잡았다(시험: 지적했다·시작했다·낮추었다·부족하다고 한다는 통과).
_KO_BROKEN_ENDING_RE = re.compile(
    r"않았?했"                                    # 않했다·않았했다
    r"|(?:되었|았|었|였|됐|했)했(?:다|고|며|으며|던|습니다)"  # 했했다·되었했다·었했다
    r"|(?:있|없|낮|높|많)했(?:다|고|며|으며|던|습니다)"        # 없했다·있했다·낮했다
    r"|부족한다"                                   # 부족하다/부족했다 여야 함
)


def ko_broken_ending(ko: str) -> list[str]:
    """국문에 어미가 깨진 꼴이 있으면 걸린 조각 목록(중복 제거, 최대 5개), 없으면 빈 목록."""
    seen: list[str] = []
    for m in _KO_BROKEN_ENDING_RE.finditer(ko or ""):
        if m.group(0) not in seen:
            seen.append(m.group(0))
    return seen[:5]
# 정상 국문은 영문 길이의 0.38배 이상(110건 실측). 이보다 훨씬 짧으면 흔적이 없어도 빠진 글로 본다.
_KO_MIN_RATIO = 0.3
# 비율 하한은 영문이 이 길이 이상일 때만 본다(짧은 글은 한국어가 더 짧아도 정상). 원문이 한국어인 행(MFDS 등)은
# 영·한 길이 비교가 성립하지 않아 건너뛴다. 2026-12-23 실측: 지금까지 적용된 31,805건 중 하한에 걸린 것은 5건뿐이고
# 모두 영문 쪽이 깨진 행(OCR 중복·목록 요약)이었다 — 그래서 **오류가 아니라 보류**(그 항목만 빼고 이유를 남김)로 둔다.
KO_MIN_RATIO_EN_CHARS = 400
KO_SHORT_OK_KEY = "short_ko_ok"            # 번역자가 '영문이 깨져 있어 국문이 짧은 게 맞다'고 표시할 때(True)
_KO_SOURCE_HANGUL_SHARE = 0.3


def ko_cut_mark(ko: str) -> bool:
    """실행기 출력 잘림 흔적('…6179 tokens truncated…')이 국문에 있는가 — 있으면 무조건 차단(오류)."""
    return bool(_KO_CUT_MARK_RE.search(ko or ""))


def ko_too_short(en: str, ko: str) -> float | None:
    """영문 400자 이상인데 국문이 영문의 0.3배 미만이면 그 비율, 아니면 None(원문이 한국어인 행은 None)."""
    en, ko = en or "", ko or ""
    if len(en) < KO_MIN_RATIO_EN_CHARS or len(_HANGUL_RE.findall(en)) > _KO_SOURCE_HANGUL_SHARE * len(en):
        return None
    ratio = len(ko) / len(en)
    return round(ratio, 3) if ratio < _KO_MIN_RATIO else None


def _held_short_ko(item: dict[str, Any]) -> dict[str, Any] | None:
    """보류 사유(그 항목만 적용에서 뺀다) — 번역자가 short_ko_ok 로 표시한 항목은 통과."""
    if item.get(KO_SHORT_OK_KEY) is True:
        return None
    ratio = ko_too_short(str(item.get("finding_text") or ""), str(item.get("finding_text_ko") or ""))
    if ratio is None:
        return None
    return {"finding_id": str(item.get("finding_id") or ""), "reason": "ko_too_short", "ratio": ratio,
            "en_chars": len(str(item.get("finding_text") or "")),
            "ko_chars": len(str(item.get("finding_text_ko") or ""))}


def _held_broken_ending(item: dict[str, Any]) -> dict[str, Any] | None:
    """보류 사유(그 항목만 적용에서 뺀다) — 국문 어미가 깨진 꼴이 든 항목. 나머지 항목은 그대로 적용된다."""
    forms = ko_broken_ending(str(item.get("finding_text_ko") or ""))
    if not forms:
        return None
    return {"finding_id": str(item.get("finding_id") or ""), "reason": "ko_broken_ending", "forms": forms}


# [2026-12-29] 식약처 실사 원문은 '~할 것'이라는 보완 요구인데 국문이 '~하지 않았다'로 단정했다(공개 식약처 108건, 그중 104건 확인).
# 식약처가 하지 않은 말이 되므로 그 항목만 보류한다. 두 번째로 국문에 '원문 말미에…·미확인이다' 같은 문서에 대한 말이 든 항목도 보류한다.
# 규칙은 ko_wording_guard.py 한 곳에 있고 적용 서비스(findings_translate_apply_service)도 같은 판정을 쓴다.
def ko_demand_lost(source: str, ko: str) -> bool:
    """한국어 원문의 요구('~할 것')가 국문 어디에도 요구로 남아 있지 않은가."""
    return ko_wording_guard.demand_lost(source, ko)


def _held_demand_lost(item: dict[str, Any]) -> dict[str, Any] | None:
    if not ko_demand_lost(str(item.get("finding_text") or ""), str(item.get("finding_text_ko") or "")):
        return None
    return {"finding_id": str(item.get("finding_id") or ""), "reason": "ko_demand_lost"}


def _held_remark(item: dict[str, Any]) -> dict[str, Any] | None:
    if not ko_wording_guard.is_korean_source(str(item.get("finding_text") or "")):
        return None
    if not ko_wording_guard.remark_about_document(str(item.get("finding_text") or ""), str(item.get("finding_text_ko") or "")):
        return None
    return {"finding_id": str(item.get("finding_id") or ""), "reason": ko_wording_guard.REMARK_ABOUT_DOCUMENT}


def _is_ko_same_as_source(item: dict[str, Any]) -> bool:
    """[2026-12-29] 한국어 원문을 글자까지 그대로 국문에 둔 항목인가 — 식약처 글은 원문이 이미 우리말이라 이렇게 될 수 있다.

    이 항목은 쓰지 않고 건너뛰며(건너뛴 수와 번호는 결과의 skipped_ko_same_as_source·ko_same_as_source_ids) 나머지는 그대로 적용한다. 원문이 영문이면 옮기지 않은 것이므로
    전처럼 오류로 묶음을 막는다."""
    source = str(item.get("finding_text") or "")
    return ko_wording_guard.is_korean_source(source) and str(item.get("finding_text_ko") or "") == source


# [2027-01-01] 영문 원문과 국문의 숫자·확정 용어·부정문·괄호 영어 대조(ko_source_check). 걸린 항목만 보류한다.
def _held_source_check(item: dict[str, Any], live_ko: str) -> dict[str, Any] | None:
    found = ko_source_check.held(
        str(item.get("finding_text") or ""), str(item.get("finding_text_ko") or ""),
        live_ko=str(item.get(KEEP_KO_KEY) or live_ko or ""), ok=item.get(ko_source_check.OK_KEY))
    if not found:
        return None
    return {"finding_id": str(item.get("finding_id") or ""), "reason": ko_source_check.HELD_REASON, "found": found}


def _held_item(item: dict[str, Any]) -> dict[str, Any] | None:
    return _held_short_ko(item) or _held_broken_ending(item) or _held_demand_lost(item) or _held_remark(item)


def _numbers(text: str) -> set[str]:
    return set(_LONG_NUMBER_RE.findall(text))


def _first_two(text: str, end_re: re.Pattern[str]) -> tuple[str, str, int] | None:
    """(첫 문장, 둘째 문장, 둘째 문장 시작 위치). 첫 문장 끝을 못 찾으면 None."""
    first = end_re.search(text)
    if first is None:
        return None
    second = end_re.search(text, first.end())
    return (text[:first.start() + 1], text[first.end():second.start() + 1 if second else len(text)], first.end())


def split_prepended_ko(live_en: str, live_ko: str, new_en: str) -> tuple[str, str] | None:
    """(번역할 영문, 그대로 둘 국문). 앞에 문장이 붙은 짝이 아니거나 안전하게 나눌 수 없으면 None(= 전부 다시 번역).

    · 라이브 글이 문장 첫머리에서 시작하면 → 붙은 앞부분만 번역, 국문은 전부 둔다.
    · 문장 중간에서 시작하면('violation of section 301(a) …') → 그 문장이 끝나는 데까지 번역하고 국문은 둘째 문장부터
      둔다. 영문·국문의 첫 두 문장이 같은 문장인지는 조항·연도 같은 세 자리 이상 숫자가 서로 같은지로 확인한다."""
    if not live_en or not live_ko.strip() or len(new_en) <= len(live_en) or not new_en.endswith(live_en):
        return None
    if _KO_CUT_MARK_RE.search(live_ko) or len(live_ko) < _KO_MIN_RATIO * len(live_en):
        return None
    added = new_en[:len(new_en) - len(live_en)]
    if not live_en[:1].islower() and _SENT_DONE_RE.search(added.rstrip()):
        return added.rstrip(), live_ko
    en, ko = _first_two(live_en, _EN_SENT_END_RE), _first_two(live_ko, _KO_SENT_END_RE)
    if en is None or ko is None or not _numbers(en[0]):
        return None
    if _numbers(en[0]) != _numbers(ko[0]) or _numbers(en[1]) != _numbers(ko[1]):
        return None
    return (added + en[0]).strip(), live_ko[ko[2]:]


def _assemble_prepended(item: dict[str, Any], db_rows: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """앞부분만 번역한 항목 → 국문 전체를 채운 일반 restore 항목. (항목, 오류)."""
    if KEEP_KO_KEY not in item:
        return item, []
    fid = str(item.get("finding_id") or "")
    row = db_rows.get(fid)
    if row is None:
        return item, []                      # '없는 행' 오류는 _validate_item 이 낸다
    head = str(item.get(HEAD_KO_KEY) or "").strip()
    expected = split_prepended_ko(str(row.get("finding_text") or ""), str(row.get("finding_text_ko") or ""),
                                  str(item.get("finding_text") or ""))
    errors: list[str] = []
    if str(item.get("kind") or "") != RESTORE_KIND:
        errors.append(f"{fid}: {KEEP_KO_KEY} is only valid on restore items")
    if expected != (str(item.get(HEAD_EN_KEY) or ""), str(item.get(KEEP_KO_KEY) or "")):
        errors.append(f"{fid}: {HEAD_EN_KEY}/{KEEP_KO_KEY} do not match the live row (altered, or the row changed)")
    if not _HANGUL_RE.search(head):
        errors.append(f"{fid}: {HEAD_KO_KEY} is empty or contains no Hangul characters")
    elif missing := sorted(_numbers(str(item.get(HEAD_EN_KEY) or "")) - _numbers(head)):
        errors.append(f"{fid}: {HEAD_KO_KEY} is missing numbers from the source: {', '.join(missing)}")
    if str(item.get("finding_text_ko") or "").strip():
        errors.append(f"{fid}: fill {HEAD_KO_KEY}, not finding_text_ko")
    if errors:
        return item, errors
    return {**item, "finding_text_ko": f"{head} {item[KEEP_KO_KEY]}"}, []


def _validate_item(item: dict[str, Any], db_rows: dict[str, dict[str, Any]]) -> list[str]:
    """Validate one plan item against the live DB snapshot. Returns error strings."""
    finding_id = str(item.get("finding_id") or "")
    if not finding_id:
        return ["item missing finding_id"]

    db_row = db_rows.get(finding_id)
    if db_row is None:
        return [f"{finding_id}: finding_id not found in database"]

    errors: list[str] = []

    finding_text = str(item.get("finding_text") or "")
    db_finding_text = str(db_row.get("finding_text") or "")
    kind = str(item.get("kind") or "")
    if kind == RESTORE_KIND:
        # [WL 절단 복원] finding_text 는 **새** 영문 본문이다 — 라이브 대조는 옛 본문 md5 로 한다.
        old_md5 = str(item.get("finding_text_old_md5") or "")
        if not _MD5_RE.fullmatch(old_md5):
            errors.append(f"{finding_id}: restore item needs a 32-hex finding_text_old_md5")
        elif _md5_text(db_finding_text) != old_md5:
            errors.append(
                f"{finding_id}: restore old md5 does not match the database "
                "(already restored or source text changed)"
            )
        if not finding_text.strip() or finding_text == db_finding_text:
            errors.append(f"{finding_id}: restore finding_text is empty or unchanged")
    elif kind:
        errors.append(f"{finding_id}: unknown item kind {kind!r}")
    elif finding_text != db_finding_text:
        errors.append(
            f"{finding_id}: finding_text does not byte-match the database "
            "(source text was altered)"
        )

    finding_text_ko = str(item.get("finding_text_ko") or "")
    translation_method = str(item.get("translation_method") or "")

    if not finding_text_ko.strip():
        errors.append(f"{finding_id}: finding_text_ko is empty")
    if translation_method not in _ALLOWED_TRANSLATION_METHODS:
        errors.append(
            f"{finding_id}: translation_method must be one of "
            f"{_ALLOWED_TRANSLATION_METHODS} (got {translation_method!r})"
        )
    if finding_text_ko.strip() and not _HANGUL_RE.search(finding_text_ko):
        errors.append(f"{finding_id}: finding_text_ko contains no Hangul characters")
    if finding_text_ko and finding_text_ko == finding_text and not _is_ko_same_as_source(item):
        errors.append(
            f"{finding_id}: finding_text_ko is identical to finding_text (not translated)"
        )
    # 신규·교정·restore 모두 — 실행기 출력 잘림 흔적이 든 국문은 한 글자도 저장하지 않는다(배치 전체 거부).
    if ko_cut_mark(finding_text_ko):
        errors.append(f"{finding_id}: finding_text_ko contains a tool-output truncation mark (e.g. '…N tokens truncated…')")

    return errors


def _build_sql_text(items: list[dict[str, Any]]) -> str:
    lines = [
        "-- FIND-1 M6b live Postgres UPDATE plan for public.findings translation columns.",
        "-- Idempotent: each UPDATE's WHERE clause pins both finding_id and the original",
        "-- finding_text, so re-running this file after it has already applied matches zero",
        "-- rows per statement (safe no-op). Apply through the Supabase MCP or psql against",
        "-- the live database; this file makes no network connection on its own.",
    ]
    for item in items:
        if str(item.get("kind") or "") == RESTORE_KIND:
            # 영문·국문을 한 문장으로 교체 — 옛 본문 md5 가 맞을 때만(재실행 = 0행).
            lines.append(
                "update public.findings set finding_text = {text}, finding_text_ko = {ko}, "
                "translation_method = {method} where finding_id = {fid} "
                "and md5(finding_text) = {md5};".format(
                    text=pg_quote_text(str(item["finding_text"])),
                    ko=pg_quote_text(str(item["finding_text_ko"])),
                    method=pg_quote_text(str(item["translation_method"])),
                    fid=pg_quote_text(str(item["finding_id"])),
                    md5=pg_quote_text(str(item["finding_text_old_md5"])),
                )
            )
            continue
        lines.append(
            "update public.findings set finding_text_ko = {ko}, translation_method = {method} "
            "where finding_id = {fid} and finding_text = {text};".format(
                ko=pg_quote_text(str(item["finding_text_ko"])),
                method=pg_quote_text(str(item["translation_method"])),
                fid=pg_quote_text(str(item["finding_id"])),
                text=pg_quote_text(str(item["finding_text"])),
            )
        )
    lines.append("")
    lines.append("-- Verification (run after apply):")
    lines.append(
        "-- select count(*) as translated_count from public.findings "
        "where finding_text_ko != '';"
    )
    return "\n".join(lines) + "\n"


def _write_sql_file(path: str | Path, items: list[dict[str, Any]]) -> None:
    Path(path).write_text(_build_sql_text(items), encoding="utf-8")


# ---------------------------------------------------------------------------
# FIND-1 M9b: --outbox-output (queued batch for the unattended CI apply
# service, findings_translate_apply_service.py). This is additive to the
# existing --sql-output path -- both may be requested from the same --apply
# invocation, and neither is required by the other. Written only when the
# plan is fully validated (ready=True), same all-or-nothing rule as
# --sql-output. finding_text (the original, untranslated source text) is
# included so the CI service can PATCH with a WHERE-clause-equivalent
# byte-match filter (finding_id + finding_text), mirroring the SQL path's
# idempotent UPDATE guard without needing a second live read.
# ---------------------------------------------------------------------------

_OUTBOX_ITEM_KEYS = ("finding_id", "finding_text", "finding_text_ko", "translation_method")


# [WL 절단 복원] restore 항목만 두 키를 더 싣는다 — 일반 번역 항목의 모양은 그대로(키 4개).
_OUTBOX_RESTORE_EXTRA_KEYS = ("kind", "finding_text_old_md5")


def _build_outbox_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items:
        keys = _OUTBOX_ITEM_KEYS
        if str(item.get("kind") or "") == RESTORE_KIND:
            keys = _OUTBOX_ITEM_KEYS + _OUTBOX_RESTORE_EXTRA_KEYS
        row: dict[str, Any] = {key: str(item.get(key) or "") for key in keys}
        # 대조한 실행이 적은 예외는 적용 서비스도 봐야 하므로 함께 싣는다.
        if isinstance(item.get(ko_source_check.OK_KEY), dict) and item[ko_source_check.OK_KEY]:
            row[ko_source_check.OK_KEY] = {str(k): str(v) for k, v in item[ko_source_check.OK_KEY].items()}
        out.append(row)
    return out


def _write_outbox_file(path: str | Path, items: list[dict[str, Any]]) -> None:
    text = json.dumps(_build_outbox_items(items), ensure_ascii=False, sort_keys=True, indent=2)
    Path(path).write_text(text + "\n", encoding="utf-8")


def _write_updates(db_path: Path, items: list[dict[str, Any]]) -> int:
    """Commit UPDATEs to the live sidecar file inside one transaction (all or rollback)."""
    if not items:
        return 0
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("BEGIN")
        updated = 0
        for item in items:
            cursor = conn.execute(
                "UPDATE findings SET finding_text_ko = ?, translation_method = ? "
                "WHERE finding_id = ? AND finding_text = ?",
                (
                    str(item["finding_text_ko"]),
                    str(item["translation_method"]),
                    str(item["finding_id"]),
                    str(item["finding_text"]),
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    f"{item.get('finding_id')}: update matched {cursor.rowcount} row(s) "
                    "(expected 1); rolling back all updates"
                )
            updated += 1
        conn.commit()
        return updated
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def apply_translations(
    plan: dict[str, Any],
    db_path: str | Path,
    *,
    write_file: bool = False,
    overwrite: bool = False,
    sql_output: str | Path | None = None,
    outbox_output: str | Path | None = None,
) -> dict[str, Any]:
    """Validate then (optionally) apply a completed translation plan to the sidecar.

    Validation is all-or-nothing across every item in the plan: if any item
    fails, nothing is written anywhere (not the sidecar, not --sql-output, not
    --outbox-output) and the returned report has ready=False. Rows that
    already carry a non-empty finding_text_ko are skipped unless
    overwrite=True (translation overwrite is opt-in). Without write_file=True
    the sidecar is never touched -- the report still reflects what a real
    apply would do (validated/updated/skipped counts), and --sql-output /
    --outbox-output (if given) are still written, since neither touches the
    sidecar file.
    """
    path = Path(db_path)
    if not path.is_file():
        raise ValueError(f"findings_translate: database file not found: {path}")

    items = plan.get("items")
    if not isinstance(items, list):
        raise ValueError("plan.items must be a list")

    errors: list[str] = []
    schema_version = plan.get("schema_version")
    if schema_version != TRANSLATION_PLAN_SCHEMA_VERSION:
        errors.append(
            "schema_version mismatch: expected "
            f"{TRANSLATION_PLAN_SCHEMA_VERSION!r}, got {schema_version!r}"
        )

    if any(isinstance(it, dict) and it.get("kind") for it in items):
        errors.append("restore items are supported only with --source supabase")

    conn = views.open_findings_db_readonly(path)
    try:
        db_rows = {
            str(row["finding_id"]): dict(row)
            for row in conn.execute(
                "SELECT finding_id, finding_text, finding_text_ko FROM findings"
            ).fetchall()
        }
    finally:
        conn.close()

    seen_ids: set[str] = set()
    valid_items: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            errors.append("item is not an object")
            continue
        finding_id = str(item.get("finding_id") or "")
        item_errors = _validate_item(item, db_rows)
        if finding_id and finding_id in seen_ids:
            item_errors.append(f"{finding_id}: duplicate finding_id in plan")
        if finding_id:
            seen_ids.add(finding_id)
        if item_errors:
            errors.extend(item_errors)
        else:
            valid_items.append(item)

    validated = len(items)

    if errors:
        return {
            "schema_version": TRANSLATION_APPLY_SCHEMA_VERSION,
            "mode": "dry_run",
            "validated": validated,
            "updated": 0,
            "skipped_already_translated": 0,
            "errors": errors,
            "sql_output_path": "",
            "outbox_output_path": "",
            "ready": False,
        }

    to_update: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    skipped = 0
    same_as_source: list[str] = []
    for item in valid_items:
        if _is_ko_same_as_source(item):
            same_as_source.append(str(item["finding_id"]))
            continue
        hold = _held_item(item)
        if hold is not None:
            held.append(hold)
            continue
        finding_id = str(item["finding_id"])
        db_row = db_rows[finding_id]
        already_translated = bool(str(db_row.get("finding_text_ko") or "").strip())
        if already_translated and not overwrite:
            skipped += 1
            continue
        hold = _held_source_check(item, str(db_row.get("finding_text_ko") or ""))
        if hold is not None:
            held.append(hold)
            continue
        to_update.append(item)

    sql_output_path = ""
    if sql_output:
        sql_output_path = str(Path(sql_output))
        _write_sql_file(sql_output_path, to_update)

    outbox_output_path = ""
    if outbox_output:
        outbox_output_path = str(Path(outbox_output))
        _write_outbox_file(outbox_output_path, to_update)

    if not write_file:
        return {
            "schema_version": TRANSLATION_APPLY_SCHEMA_VERSION,
            "mode": "dry_run",
            "validated": validated,
            "updated": len(to_update),
            "skipped_already_translated": skipped,
            "held": held,
            "skipped_ko_same_as_source": len(same_as_source),
            "ko_same_as_source_ids": same_as_source,
            "errors": [],
            "sql_output_path": sql_output_path,
            "outbox_output_path": outbox_output_path,
            "ready": True,
        }

    updated = _write_updates(path, to_update)

    return {
        "schema_version": TRANSLATION_APPLY_SCHEMA_VERSION,
        "mode": "file_write",
        "validated": validated,
        "updated": updated,
        "skipped_already_translated": skipped,
        "held": held,
        "skipped_ko_same_as_source": len(same_as_source),
        "ko_same_as_source_ids": same_as_source,
        "errors": [],
        "sql_output_path": sql_output_path,
        "outbox_output_path": outbox_output_path,
        "ready": True,
    }


def _fetch_live_rows_batch_legacy(
    base_url: str, anon_key: str, batch: list[str],
) -> tuple[dict[str, dict[str, Any]], str]:
    """Pre-009 REST GET path for one batch -- gate-limited (006 hides untranslated rows
    from anon, so this cannot actually validate a plan full of untranslated items).
    Kept only as a fallback for environments where 009's RPC isn't deployed yet."""
    status, data, _headers, err = _supabase_get(
        base_url,
        anon_key,
        "findings",
        params={
            "select": "finding_id,finding_text,finding_text_ko",
            "finding_id": "in.(" + ",".join(batch) + ")",
        },
    )
    if err:
        return {}, err
    if not isinstance(data, list):
        return {}, "invalid_response_shape"
    return {str(row.get("finding_id") or ""): dict(row) for row in data}, ""


def _fetch_live_rows_for_ids_supabase(
    base_url: str, anon_key: str, finding_ids: list[str],
) -> tuple[dict[str, dict[str, Any]], str]:
    """Fetch finding_id/finding_text/finding_text_ko for a set of ids, batched.

    Primary path: POST rpc/findings_translation_rows (009_findings_translation_bridge.sql)
    per batch -- a SECURITY DEFINER RPC that bypasses the 006 public-read RLS gate, so
    the live byte-match validation this feeds can actually see untranslated rows (the
    very rows a translation-apply plan is about). Falls back to the legacy REST GET path
    per-batch only when the RPC is missing (HTTP 404); any other error aborts immediately.

    Batches at _SUPABASE_VALIDATE_BATCH_SIZE ids per call as a URL-length/payload-size
    defense (unchanged from the pre-009 batching). Returns (rows_by_finding_id,
    error_summary); on error the dict is always empty so a caller can't accidentally
    validate against a partial snapshot.
    """
    rows: dict[str, dict[str, Any]] = {}
    for start in range(0, len(finding_ids), _SUPABASE_VALIDATE_BATCH_SIZE):
        batch = finding_ids[start : start + _SUPABASE_VALIDATE_BATCH_SIZE]
        if not batch:
            continue
        status, data, _headers, err = _supabase_post_rpc(
            base_url,
            anon_key,
            _RPC_TRANSLATION_ROWS,
            {"p_finding_ids": batch},
        )
        if err == "http_404":
            batch_rows, legacy_err = _fetch_live_rows_batch_legacy(base_url, anon_key, batch)
            if legacy_err:
                return {}, legacy_err
            rows.update(batch_rows)
            continue
        if err:
            return {}, err
        if not isinstance(data, list):
            return {}, "invalid_response_shape"
        for row in data:
            rows[str(row.get("finding_id") or "")] = dict(row)
    return rows, ""


def apply_translations_supabase(
    plan: dict[str, Any],
    base_url: str,
    anon_key: str,
    *,
    sql_output: str | Path,
    overwrite: bool = False,
    outbox_output: str | Path | None = None,
) -> dict[str, Any]:
    """Validate a completed translation plan against the live Supabase database.

    There is no live write path in supabase mode -- RLS grants anon read-only.
    Validation reuses the exact same all-or-nothing rules as the sqlite --apply
    path (`_validate_item`), just sourced from a live GET snapshot instead of a
    local SQLite read. On success this writes --sql-output (mode "sql_only";
    a human applies that SQL through the Supabase SQL Editor) and, if
    requested, --outbox-output -- a queued batch JSON that the unattended
    FIND-1 M9b CI apply service (findings_translate_apply_service.py) later
    PATCHes onto the live database with the service-role key, no human or LLM
    involved in that step.
    """
    base = _normalize_supabase_url(base_url)
    if base is None:
        raise ValueError("findings_translate: --supabase-url must start with https://")

    items = plan.get("items")
    if not isinstance(items, list):
        raise ValueError("plan.items must be a list")

    errors: list[str] = []
    schema_version = plan.get("schema_version")
    if schema_version != TRANSLATION_PLAN_SCHEMA_VERSION:
        errors.append(
            "schema_version mismatch: expected "
            f"{TRANSLATION_PLAN_SCHEMA_VERSION!r}, got {schema_version!r}"
        )

    finding_ids = sorted({
        str(item.get("finding_id") or "")
        for item in items
        if isinstance(item, dict) and item.get("finding_id")
    })
    db_rows, fetch_err = _fetch_live_rows_for_ids_supabase(base, anon_key, finding_ids)
    if fetch_err:
        raise ValueError(f"findings_translate: supabase validation fetch failed: {fetch_err}")
    head_errors: dict[int, list[str]] = {}
    items = list(items)
    for i, item in enumerate(items):
        if isinstance(item, dict):
            items[i], head_errors[i] = _assemble_prepended(item, db_rows)

    seen_ids: set[str] = set()
    valid_items: list[dict[str, Any]] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append("item is not an object")
            continue
        finding_id = str(item.get("finding_id") or "")
        item_errors = head_errors[i] or _validate_item(item, db_rows)
        if finding_id and finding_id in seen_ids:
            item_errors.append(f"{finding_id}: duplicate finding_id in plan")
        if finding_id:
            seen_ids.add(finding_id)
        if item_errors:
            errors.extend(item_errors)
        else:
            valid_items.append(item)

    validated = len(items)

    if errors:
        return {
            "schema_version": TRANSLATION_APPLY_SCHEMA_VERSION,
            "mode": "sql_only",
            "validated": validated,
            "updated": 0,
            "skipped_already_translated": 0,
            "errors": errors,
            "sql_output_path": "",
            "outbox_output_path": "",
            "ready": False,
        }

    to_update: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    skipped = 0
    same_as_source: list[str] = []
    for item in valid_items:
        if _is_ko_same_as_source(item):
            same_as_source.append(str(item["finding_id"]))
            continue
        hold = _held_item(item)
        if hold is not None:
            held.append(hold)
            continue
        finding_id = str(item["finding_id"])
        db_row = db_rows.get(finding_id, {})
        already_translated = bool(str(db_row.get("finding_text_ko") or "").strip())
        # restore 항목은 잘린 본문의 국문을 새 본문의 국문으로 **바꾸는** 것이 목적이다.
        is_restore = str(item.get("kind") or "") == RESTORE_KIND
        if already_translated and not overwrite and not is_restore:
            skipped += 1
            continue
        hold = _held_source_check(item, str(db_row.get("finding_text_ko") or ""))
        if hold is not None:
            held.append(hold)
            continue
        to_update.append(item)

    sql_output_path = str(Path(sql_output))
    _write_sql_file(sql_output_path, to_update)

    outbox_output_path = ""
    if outbox_output:
        outbox_output_path = str(Path(outbox_output))
        _write_outbox_file(outbox_output_path, to_update)

    return {
        "schema_version": TRANSLATION_APPLY_SCHEMA_VERSION,
        "mode": "sql_only",
        "validated": validated,
        "updated": len(to_update),
        "skipped_already_translated": skipped,
        "held": held,
        "skipped_ko_same_as_source": len(same_as_source),
        "ko_same_as_source_ids": same_as_source,
        "errors": [],
        "sql_output_path": sql_output_path,
        "outbox_output_path": outbox_output_path,
        "ready": True,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_restore_queue_supabase(
    restore_plan: dict[str, Any], base_url: str, anon_key: str,
) -> dict[str, Any]:
    """[WL 절단 복원] 복원 계획(Actions 아티팩트) → 아직 남은 restore 항목만 담은 번역 plan.

    라이브 finding_text 의 md5 가 계획의 옛 md5 와 같은 항목만 남긴다 — 이미 복원됐거나
    (라이브 = 새 본문) 다른 경로로 본문이 바뀐 항목은 빠진다. 결과는 --export 와 같은 plan
    모양(schema·items)이라 번역 세션이 국문만 채워 일반 항목과 한 filled.json 에 합친다.
    정렬은 published_date 최신순(계획 순서와 같다). 읽기 전용(anon RPC 009).
    """
    base = _normalize_supabase_url(base_url)
    if base is None:
        raise ValueError("findings_translate: --supabase-url must start with https://")
    if restore_plan.get("schema_version") != RESTORE_PLAN_SCHEMA_VERSION:
        raise ValueError(
            "restore plan schema_version mismatch: expected "
            f"{RESTORE_PLAN_SCHEMA_VERSION!r}, got {restore_plan.get('schema_version')!r}"
        )
    plan_items = [it for it in (restore_plan.get("items") or []) if isinstance(it, dict)]
    ids = sorted({str(it.get("finding_id") or "") for it in plan_items if it.get("finding_id")})
    live, err = _fetch_live_rows_for_ids_supabase(base, anon_key, ids)
    if err:
        raise ValueError(f"findings_translate: restore live fetch failed: {err}")

    pending: list[dict[str, Any]] = []
    already_restored = drifted = missing = partial = 0
    for it in plan_items:
        fid = str(it.get("finding_id") or "")
        row = live.get(fid)
        if row is None:
            missing += 1
            continue
        live_text = str(row.get("finding_text") or "")
        new_text = str(it.get("finding_text") or "")
        if live_text == new_text:
            already_restored += 1
            continue
        if _md5_text(live_text) != str(it.get("finding_text_old_md5") or ""):
            drifted += 1
            continue
        split = split_prepended_ko(live_text, str(row.get("finding_text_ko") or ""), new_text)
        partial += split is not None
        pending.append({
            "kind": RESTORE_KIND,
            "finding_id": fid,
            "published_date": str(it.get("published_date") or ""),
            "finding_text_old_md5": str(it.get("finding_text_old_md5") or ""),
            "finding_text": new_text,
            "finding_text_ko": "",
            "translation_method": "",
            # 앞에 문장이 붙은 글: translate_text 만 옮겨 finding_text_ko_head 를 채운다(finding_text_ko 는 비워 둔다).
            **({HEAD_EN_KEY: split[0], HEAD_KO_KEY: "", KEEP_KO_KEY: split[1]} if split else {}),
        })
    pending.sort(key=lambda x: (x["published_date"], x["finding_id"]), reverse=True)
    return {
        "schema_version": TRANSLATION_PLAN_SCHEMA_VERSION,
        "kind": RESTORE_KIND,
        "restore_plan_generated_at": str((restore_plan.get("report") or {}).get("generated_at") or ""),
        "restore_pending": len(pending),
        "restore_already_applied": already_restored,
        "restore_drifted": drifted,
        "restore_missing": missing,
        "restore_head_only": partial,
        "items": pending,
    }


def _resolve_supabase_credentials(args: argparse.Namespace) -> tuple[str, str] | None:
    url = (args.supabase_url or os.environ.get("SUPABASE_URL") or "").strip()
    key = (args.supabase_anon_key or os.environ.get("SUPABASE_ANON_KEY") or "").strip()
    if not url or not key:
        return None
    return url, key


def _emit(result: dict[str, Any], *, output: str | None, pretty: bool) -> None:
    if output:
        _write_json(output, result, pretty=pretty)
    else:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2 if pretty else None))


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="FIND-1 M6b/M8a findings translation export/apply tool"
    )
    parser.add_argument(
        "--source",
        choices=("sqlite", "supabase"),
        default="sqlite",
        help="Findings source: local SQLite sidecar (default) or live Supabase via PostgREST "
        "(anon key, read-only)",
    )
    parser.add_argument(
        "--db-path", help="Path to the findings SQLite sidecar (--source sqlite only)"
    )
    parser.add_argument(
        "--supabase-url",
        help="Supabase project URL (--source supabase only; falls back to $SUPABASE_URL)",
    )
    parser.add_argument(
        "--supabase-anon-key",
        help="Supabase anon key (--source supabase only; falls back to $SUPABASE_ANON_KEY)",
    )
    parser.add_argument(
        "--export",
        action="store_true",
        help="Export untranslated findings to a translation plan JSON (read-only)",
    )
    parser.add_argument(
        "--apply",
        metavar="TRANSLATIONS_JSON",
        help="Apply a completed translation plan JSON (guarded)",
    )
    parser.add_argument("--output", help="Plan/report JSON output path")
    parser.add_argument(
        "--write-file",
        action="store_true",
        help="Guard: commit UPDATEs to --db-path (omit for a dry-run; --apply --source sqlite "
        "only; always rejected for --source supabase)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow re-translating rows that already have a non-empty finding_text_ko",
    )
    parser.add_argument(
        "--sql-output",
        help="Path to write a one-shot live Postgres UPDATE SQL file (--apply only; required "
        "for --source supabase)",
    )
    parser.add_argument(
        "--outbox-output",
        help="[FIND-1 M9b] Path to write a translation outbox batch JSON for the unattended CI "
        "apply service findings_translate_apply_service.py (--apply only; may be combined with "
        "--sql-output; --source sqlite and supabase both supported)",
    )
    parser.add_argument(
        "--export-restore",
        metavar="RESTORE_PLAN_JSON",
        help="[WL 절단 복원] 복원 계획(grm-wl-truncation-restore-plan.yml 아티팩트)에서 라이브가 "
        "아직 옛 본문인 restore 항목만 plan JSON 으로 내보낸다(--source supabase, 읽기 전용)",
    )
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    args = parser.parse_args(argv)

    if args.export_restore:
        if args.export or args.apply or args.source != "supabase":
            print(
                "findings_translate: --export-restore is standalone and requires --source supabase",
                file=sys.stderr,
            )
            return 2
        creds = _resolve_supabase_credentials(args)
        if creds is None:
            print(
                "findings_translate: --export-restore requires --supabase-url/--supabase-anon-key "
                "or $SUPABASE_URL/$SUPABASE_ANON_KEY",
                file=sys.stderr,
            )
            return 2
        try:
            restore_plan = _load_json(args.export_restore)
            result = build_restore_queue_supabase(restore_plan, *creds)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"findings_translate: {exc}", file=sys.stderr)
            return 2
        _emit(result, output=args.output, pretty=args.pretty)
        return 0

    if args.export and args.apply:
        print("findings_translate: use exactly one of --export or --apply", file=sys.stderr)
        return 2
    if not args.export and not args.apply:
        print("findings_translate: one of --export or --apply is required", file=sys.stderr)
        return 2

    if args.source == "supabase":
        creds = _resolve_supabase_credentials(args)
        if creds is None:
            print(
                "findings_translate: --source supabase requires --supabase-url/"
                "--supabase-anon-key or $SUPABASE_URL/$SUPABASE_ANON_KEY",
                file=sys.stderr,
            )
            return 2
        base_url, anon_key = creds

        if args.write_file:
            print(
                "findings_translate: --write-file is not supported for --source supabase "
                "(no live write path -- use --sql-output and apply it via the Supabase SQL "
                "Editor)",
                file=sys.stderr,
            )
            return 2

        if args.export:
            try:
                result = build_translation_plan_supabase(base_url, anon_key)
            except ValueError as exc:
                print(f"findings_translate: {exc}", file=sys.stderr)
                return 2
            _emit(result, output=args.output, pretty=args.pretty)
            return 0

        if not args.sql_output:
            print(
                "findings_translate: --sql-output is required for --apply --source supabase",
                file=sys.stderr,
            )
            return 2

        try:
            plan = _load_json(args.apply)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"findings_translate: {exc}", file=sys.stderr)
            return 2

        try:
            result = apply_translations_supabase(
                plan,
                base_url,
                anon_key,
                sql_output=args.sql_output,
                overwrite=args.overwrite,
                outbox_output=args.outbox_output,
            )
        except ValueError as exc:
            print(f"findings_translate: {exc}", file=sys.stderr)
            return 2

        _emit(result, output=args.output, pretty=args.pretty)
        if not result["ready"]:
            return 3
        return 0

    # --source sqlite (default) -- unchanged behavior.
    if not args.db_path:
        print("findings_translate: --db-path is required for --source sqlite", file=sys.stderr)
        return 2

    if args.export:
        try:
            result = build_translation_plan(args.db_path)
        except (OSError, ValueError, sqlite3.Error) as exc:
            print(f"findings_translate: {exc}", file=sys.stderr)
            return 2

        _emit(result, output=args.output, pretty=args.pretty)
        return 0

    try:
        plan = _load_json(args.apply)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"findings_translate: {exc}", file=sys.stderr)
        return 2

    try:
        result = apply_translations(
            plan,
            args.db_path,
            write_file=args.write_file,
            overwrite=args.overwrite,
            sql_output=args.sql_output,
            outbox_output=args.outbox_output,
        )
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"findings_translate: {exc}", file=sys.stderr)
        return 2

    _emit(result, output=args.output, pretty=args.pretty)

    if not result["ready"]:
        return 3
    return 0


__all__ = [
    "TRANSLATION_PLAN_SCHEMA_VERSION",
    "TRANSLATION_APPLY_SCHEMA_VERSION",
    "build_translation_plan",
    "apply_translations",
    "build_translation_plan_supabase",
    "apply_translations_supabase",
    "build_restore_queue_supabase",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
