#!/usr/bin/env python3
"""grm-finding-taxonomy -- unattended CI reclassification service for the live
findings table.

Background: the 2026-07-12 classification audit (archive/findings_classification_
audit_2026-07-12.md) found `classify_finding_category()` (v2) had a real-world
accuracy of 71% (25/100 wrong in a stratified sample). grm_findings.py v3 fixed
the identified structural bugs, and the v3 sochu 재감사(archive/findings_
classification_audit_v3_2026-07-12.md, 실질 정확도 89%) drove a v4 revision
addressing the remaining wrong 9 cases (see grm_findings.TAXONOMY_VERSION change
log for both). This module is intentionally version-agnostic -- it always calls
whatever `gf.classify_finding_category()`/`gf.TAXONOMY_VERSION` currently is, so
the v3->v4 upgrade required no code change here, only a re-dispatch of the
existing workflow.

Rows already live in Supabase were classified under an older taxonomy version and
never get revisited by the normal ingestion path (findings are written once, at
collection time) -- something has to walk the live table and re-run the current
classifier against each row's already-stored `finding_text` to bring
`category_code`/`category_label_ko`/`taxonomy_version` up to date.

This module is that "something". It follows the M9/M12 security model this
repo already established for unattended reclassification-style jobs
(findings_translate_apply_service.py, findings_supabase_backfill.py):

  - No LLM, no judgment calls -- classify_finding_category() is pure,
    deterministic Python. This script is pure transport + composition around
    it.
  - Reads findings via PostgREST with the service-role key (RLS bypass, same
    mechanism the nightly M4 ingestion and M12 backfill already use safely),
    paginated via findings_supabase_backfill's Range-header helper.
  - PATCHes only rows whose category_code would change OR whose
    taxonomy_version is not yet the current gf.TAXONOMY_VERSION -- a rerun
    with nothing pending issues zero PATCH calls (idempotent by construction,
    not by chance).
  - finding_text, finding_text_ko, and scope_status are never read for
    mutation and never appear in a PATCH body -- only category_code,
    category_label_ko, and taxonomy_version are ever written.
  - This module performs no git operations whatsoever.

The service-role key is never included in any log line, exception message, or
report field -- only exception type names and HTTP status codes are surfaced,
mirroring findings_supabase_append.py's convention.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from typing import Any

import requests

import findings_extractors
import findings_supabase_backfill as fsb
import grm_findings as gf
from grm_cli import resolve_supabase_service_credentials as _resolve_credentials


DEFAULT_TIMEOUT_SECONDS = fsb.DEFAULT_TIMEOUT_SECONDS
_MAX_ATTEMPTS = 2  # initial try + 1 retry, for 5xx/timeout only
_DEFAULT_PAGE_SIZE = 1000

_SELECT_COLUMNS = "finding_id,raw_signal_id,source,document_type,finding_text,category_code,category_label_ko,taxonomy_version"

# ★적재 시 분류 입력이 finding_text 가 아닌 소스(2026-10-12 #1015 오경보의 진범).
#   · FDA Warning Letter: 표시문은 6000자인데 분류는 옛 480자 절단본으로 한다 — 뒷부분 FDA
#     표준 시정권고 정형문이 분류를 뒤집기 때문(findings_extractors._legacy_cap_for_classify).
#   · MFDS: 실사표 요약/EXPOSE_CONT 로 분류하고 '오염' 어휘를 우선한다(_classify_gmp_summary).
# 이 둘을 finding_text 로 다시 분류하면 "표류"가 아니라 적재 계약을 덮어쓰는 것이다 — 실측:
# 표류로 보고된 46행이 전부 이 두 소스였고, 전부 적재 계약대로 분류돼 있었다. 그래서 여기선
# 손대지 않고 세기만 한다. 이 소스들의 taxonomy 갱신은 raw_signals 재추출로 해야 한다.
_INGEST_OWNED_SOURCES = frozenset({"FDA Warning Letter", "MFDS"})


def _ingest_owned(row: dict[str, Any]) -> bool:
    """식약처 회수(recall-quality)는 적재 때도 finding_text 로 분류하므로 여기서 다시 분류해도 같은 계약이다."""
    return (str(row.get("source") or "") in _INGEST_OWNED_SOURCES
            and str(row.get("document_type") or "") != "recall-quality")

# 식약처 실사·행정처분에서 '기타'로 남은 행만 마지막 단계 규칙으로 옮긴다. 이미 분류된 행은 적재 계약 그대로 둔다.
_MFDS_LAST_STEP_DOCUMENTS = frozenset({"gmp-inspection", "admin-action"})


def _new_category(row: dict[str, Any]) -> str | None:
    """이 행의 새 분류. 여기서 다시 분류하지 않는 행이면 None."""
    text, document_type = str(row.get("finding_text") or ""), str(row.get("document_type") or "")
    if not _ingest_owned(row):
        regulation = str(row.get("regulation") or "")
        if not regulation and gf.clause_dependent_categories(text, document_type):
            return None  # 조항에 따라 갈리는 글인데 조항을 못 찾았다. 짐작으로 옮기지 않는다
        return gf.classify_finding_category(text, document_type, regulation)
    if (row.get("source") != "MFDS" or document_type not in _MFDS_LAST_STEP_DOCUMENTS
            or row.get("category_code") != "other_quality_system"):
        return None
    moved = gf.last_step_category(text, document_type)
    return None if moved == "other_quality_system" else moved


# ★사람이 원문과 대조해 **지금 분류가 맞다**고 판정한 행(finding_id → 지켜야 할 category_code).
#   분류기는 키워드 규칙이라 본문에 스치듯 나온 단어('sterile', 'recall')에 끌려 더 나쁜 답을
#   낼 때가 있다. 그런 행은 표류가 아니다 — 재분류하면 오히려 망가진다(10-12·10-26 정리 교훈).
#   저장된 분류가 여기 적힌 값과 **같을 때만** 건너뛴다. 값이 달라지면(누가 바꿨으면) 다시 센다.
#   분류기를 고쳐 같은 답이 나오게 되면 이 항목은 지워도 된다.
_REVIEWED_KEEP: dict[str, str] = {
    # 2026-11-15 #1515 — 3행 모두 원문 대조 결과 현행 유지.
    # EU NCR 162107: 결함 15건 목록, 첫 항목이 일탈 관리 실패. 분류기는 complaint_recall.
    "finding-31d6b43131bfa546a9e533a2": "deviation_capa",
    # 483 95605: 장기 보관 원료 재시험·재검사 미실시(QC unit 승인). 'sterile drug products' 는
    # 사용처 설명일 뿐. 분류기는 aseptic_sterility_assurance.
    "finding-ae29f126d46391a28ce4bb61": "quality_unit_oversight",
    # 483 87315: 공급자 성적서(CoA) 검증 안 함 — 공급자 관리. 'sterile and endotoxin free' 는
    # 성적서 항목. 분류기는 aseptic_sterility_assurance.
    "finding-e5eefc76a97ad321aeae8a68": "material_supplier_control",
    # 2026-12-30 — 483: 상세가 무균 제조실과 갱의실이 비닐 커튼으로만 나뉜 문제다. 분류기는 표제의
    # 'contamination' 만 보고 contamination_control. 표제가 같은 다른 글(공개 19건)은 페니실린류 분리 같은
    # 교차오염 지적이 대부분이라, 규칙을 바꾸지 않고 이 행만 적는다.
    "finding-9a79899391d4c69cbabf0b8c": "aseptic_sterility_assurance",
    # 2027-01-01 #2927 — MHRA NCR 52165: 중대 결함에 신뢰할 수 없는 GMP 기록(data integrity 훼손)이 있다.
    # 회수 3건은 실사를 하게 된 계기다. 분류기는 'recalls' 를 보고 complaint_recall.
    "finding-70d914b50ff3f97c73c9206e": "data_integrity",
    # 2027-01-01 #2927 — MHRA NCR 322/14798-0032[H]: 중대 결함은 품질시스템·배치 관리·QP 의 배치 확인이다. 분류기는
    # 'Qualified Persons' 를 보고 validation_qualification. 저장된 값을 바꾼 뒤부터 지킨다(그 전엔 아무 일도 하지 않는다).
    "finding-4c43d318d20e6adba9adb592": "other_quality_system",
}


def _normalize_base_url(base_url: str) -> str | None:
    return fsb._normalize_base_url(base_url)


def fetch_applied_category_keep(base_url: str, service_key: str) -> dict[str, str]:
    """finding_id -> 지켜야 할 category_code. 181 의 grm_apply_category_candidates 로 후보 유형이
    실제 반영된 행(applied_at 있고 reverted_at 없음)이다. 분류기는 이 행을 다시 'other_quality_system'
    으로 되돌리려 하므로(조항 근거는 분류기가 모른다) 저장된 유형이 반영값과 같을 때는 건너뛴다.
    표가 아직 없으면(181 미적용, HTTP 404) 빈 사전. 그 밖의 실패는 올려 보낸다 — 못 읽은 채 진행하면
    반영분을 되돌릴 수 있다."""
    base = _normalize_base_url(base_url)
    if base is None:
        raise ValueError("findings_reclassify_service: SUPABASE_URL must start with https://")
    try:
        rows = fsb._fetch_all_pages(
            base, service_key, "finding_category_candidate",
            select="finding_id,candidate_category_code", page_size=_DEFAULT_PAGE_SIZE,
            order="finding_id.asc",
            extra_params={"applied_at": "not.is.null", "reverted_at": "is.null"},
        )
    except RuntimeError as exc:
        if "http_404" in str(exc):
            return {}
        raise
    return {
        str(r["finding_id"]): str(r["candidate_category_code"])
        for r in rows
        if isinstance(r, dict) and r.get("finding_id") and r.get("candidate_category_code")
    }


def fetch_findings_for_reclassification(
    base_url: str,
    service_key: str,
    *,
    page_size: int = _DEFAULT_PAGE_SIZE,
) -> list[dict[str, Any]]:
    """Fetch every findings row's finding_id/finding_text/category_code/
    category_label_ko/taxonomy_version, fully paginated. finding_text is read
    only to feed classify_finding_category() -- it is never included in a
    PATCH body and never mutated.
    """
    base = _normalize_base_url(base_url)
    if base is None:
        raise ValueError("findings_reclassify_service: SUPABASE_URL must start with https://")
    return fsb._fetch_all_pages(
        base, service_key, "findings",
        select=_SELECT_COLUMNS, page_size=page_size, order="finding_id.asc",
    )


_REGULATION_BATCH = 40


def attach_hc_regulations(base_url: str, service_key: str, rows: list[dict[str, Any]]) -> None:
    """원문 조항에 따라 분류가 갈리는 캐나다 지적에만 raw_signals 의 조항을 row["regulation"] 으로 붙인다.
    읽기에 실패하면 올려 보낸다(못 읽은 채 진행하지 않는다)."""
    base = _normalize_base_url(base_url)
    if base is None:
        raise ValueError("findings_reclassify_service: SUPABASE_URL must start with https://")
    pending = [row for row in rows if row.get("raw_signal_id") and gf.clause_dependent_categories(
        str(row.get("finding_text") or ""), str(row.get("document_type") or ""))]
    signal_ids = sorted({str(row["raw_signal_id"]) for row in pending})
    found: dict[str, str] = {}
    for start in range(0, len(signal_ids), _REGULATION_BATCH):
        batch = signal_ids[start:start + _REGULATION_BATCH]
        for raw_signal in fsb._fetch_all_pages(
            base, service_key, "raw_signals", select="raw_signal_id,raw_json",
            page_size=_REGULATION_BATCH, order="raw_signal_id.asc",
            extra_params={"raw_signal_id": f"in.({','.join(batch)})"},
        ):
            found.update(findings_extractors.hc_regulations_by_finding_id(raw_signal))
    for row in pending:
        row["regulation"] = found.get(str(row.get("finding_id") or ""), "")


def plan_reclassification(
    rows: list[dict[str, Any]],
    applied_keep: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Return the subset of rows whose category_code would change under the
    current classifier, or whose taxonomy_version is not yet current --
    each entry carries the (finding_id, old/new category, old taxonomy_version)
    needed to build the PATCH request and the report's migration matrix.

    Rows already at (current category_code, gf.TAXONOMY_VERSION) are excluded
    entirely -- this is what makes a rerun with nothing pending a true no-op
    (0 PATCH calls issued), not merely a report that says "nothing changed".
    """
    plan: list[dict[str, Any]] = []
    for row in rows:
        new_category = _new_category(row)
        if new_category is None:
            continue
        finding_id = str(row.get("finding_id") or "")
        old_category = str(row.get("category_code") or "")
        old_taxonomy_version = str(row.get("taxonomy_version") or "")
        if _REVIEWED_KEEP.get(finding_id) == old_category:
            continue
        if applied_keep and applied_keep.get(finding_id) == old_category:
            continue
        if new_category == old_category and old_taxonomy_version == gf.TAXONOMY_VERSION:
            continue

        plan.append({
            "finding_id": finding_id,
            "source": str(row.get("source") or ""),
            "old_category": old_category,
            "new_category": new_category,
            "old_taxonomy_version": old_taxonomy_version,
        })
    return plan


def _category_migration_matrix(plan: list[dict[str, Any]]) -> dict[str, int]:
    """old_category -> new_category counts, only for rows whose category
    actually changes (excludes pure taxonomy_version version-stamp bumps where
    the category itself was already correct)."""
    counter: Counter[str] = Counter()
    for item in plan:
        if item["old_category"] != item["new_category"]:
            counter[f"{item['old_category']}->{item['new_category']}"] += 1
    return dict(sorted(counter.items()))


def _patch_finding(
    base_url: str,
    service_key: str,
    item: dict[str, Any],
    *,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[int, list[dict[str, Any]] | None, str]:
    """PATCH one findings row's category_code/category_label_ko/taxonomy_version,
    filtered by finding_id + the category_code we just read (race-safety: if a
    concurrent process already reclassified this row, the filter matches zero
    rows rather than clobbering an already-current value).

    Returns (status_code, returned_rows_or_None, error_summary), mirroring
    findings_translate_apply_service._send_findings_request's contract exactly:
    error_summary is "" on 2xx, else "timeout", an exception type name, or
    "http_{status}" -- never exception text, so the service-role key embedded
    in a lower-level transport error can never leak through it. Retries once
    (total 2 attempts) for 5xx responses or a request timeout.
    """
    finding_id = str(item.get("finding_id") or "")
    old_category = str(item.get("old_category") or "")
    new_category = str(item.get("new_category") or "")
    label = gf.CATEGORY_BY_CODE.get(new_category, gf.CATEGORY_BY_CODE["other_quality_system"]).label_ko

    url = f"{base_url}/rest/v1/findings"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    params = {
        "finding_id": f"eq.{finding_id}",
        "category_code": f"eq.{old_category}",
    }
    body = {
        "category_code": new_category,
        "category_label_ko": label,
        "taxonomy_version": gf.TAXONOMY_VERSION,
    }

    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            resp = requests.patch(url, params=params, json=body, headers=headers, timeout=timeout)
        except requests.exceptions.Timeout:
            if attempt < _MAX_ATTEMPTS:
                continue
            return 0, None, "timeout"
        except requests.exceptions.RequestException as exc:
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


def run_reclassify(
    base_url: str,
    service_key: str,
    *,
    dry_run: bool,
    limit: int | None = None,
    changes_only: bool = False,
) -> dict[str, Any]:
    """Fetch every findings row, plan the reclassification, and (unless
    dry_run) PATCH each changed row. Idempotent: a second run against an
    already-reclassified table plans (and PATCHes) 0 rows.
    """
    base = _normalize_base_url(base_url)
    report: dict[str, Any] = {
        "mode": "dry_run" if dry_run else "apply",
        "taxonomy_version": gf.TAXONOMY_VERSION,
        "rows_scanned": 0,
        "ingest_owned_skipped": 0,
        "clause_missing_skipped": 0,
        "reviewed_keep_skipped": 0,
        "applied_candidate_keep_skipped": 0,
        "changes_planned": 0,
        "category_changes": 0,
        "version_only_stamps": 0,
        "category_migration_matrix": {},
        # [2026-11-15 #1515] 바뀌는 행 목록. 예전 보고서는 건수·이동 매트릭스만 남겨
        # apply 뒤 "어느 행이 어디서 왔는지"를 알 수 없었다(되돌릴 수 없었다).
        # dry-run 에서 대상을 사람이 검토하고, apply 뒤엔 이 목록이 되돌림 원장이다.
        # version-only 스탬프는 category 가 그대로라 되돌릴 것이 없어 뺀다.
        "category_change_rows": [],
        "patched": 0,
        "matched_zero": 0,
        "errors": [],
    }
    if base is None:
        report["errors"].append("SUPABASE_URL must start with https://")
        return report

    try:
        rows = fetch_findings_for_reclassification(base, service_key)
        attach_hc_regulations(base, service_key, rows)
    except (RuntimeError, ValueError) as exc:
        report["errors"].append(str(exc))
        return report

    try:
        applied_keep = fetch_applied_category_keep(base, service_key)
    except (RuntimeError, ValueError) as exc:
        report["errors"].append(str(exc))
        return report

    report["rows_scanned"] = len(rows)
    report["ingest_owned_skipped"] = sum(
        1 for row in rows if _ingest_owned(row) and _new_category(row) is None)
    report["clause_missing_skipped"] = sum(
        1 for row in rows if not _ingest_owned(row) and _new_category(row) is None)
    report["reviewed_keep_skipped"] = sum(
        1 for row in rows
        if _REVIEWED_KEEP.get(str(row.get("finding_id") or "")) == str(row.get("category_code") or ""))

    report["applied_candidate_keep_skipped"] = sum(
        1 for row in rows
        if applied_keep.get(str(row.get("finding_id") or "")) == str(row.get("category_code") or "")
        and _REVIEWED_KEEP.get(str(row.get("finding_id") or "")) != str(row.get("category_code") or ""))

    plan = plan_reclassification(rows, applied_keep)
    if changes_only:  # 분류가 그대로인 행의 버전 도장은 옛 버전으로 둔다(전건 PATCH 약 2시간을 피한다)
        plan = [item for item in plan if item["old_category"] != item["new_category"]]
    if limit is not None and limit >= 0:
        plan = plan[:limit]

    report["changes_planned"] = len(plan)
    report["category_changes"] = sum(1 for item in plan if item["old_category"] != item["new_category"])
    report["version_only_stamps"] = report["changes_planned"] - report["category_changes"]
    report["category_migration_matrix"] = _category_migration_matrix(plan)
    report["category_change_rows"] = [
        {"finding_id": item["finding_id"], "source": item.get("source", ""),
         "old_category": item["old_category"], "new_category": item["new_category"],
         "old_taxonomy_version": item["old_taxonomy_version"]}
        for item in plan if item["old_category"] != item["new_category"]
    ]

    if dry_run:
        return report

    for item in plan:
        status, patched_rows, err = _patch_finding(base, service_key, item)
        finding_id = item["finding_id"]
        if err:
            report["errors"].append(f"finding_id={finding_id} PATCH failed ({err})")
            continue

        matched = len(patched_rows or [])
        if matched == 0:
            # 0 rows matched -- either already reclassified by a prior/concurrent
            # run (category_code no longer equals old_category), or the row was
            # deleted since the scan. Both are TOCTOU-safe no-ops, not errors.
            report["matched_zero"] += 1
        elif matched == 1:
            report["patched"] += 1
        else:
            # >1 rows matched: finding_id should be unique -- a data-integrity
            # anomaly, not the expected idempotent no-op/success cases above.
            report["errors"].append(
                f"finding_id={finding_id} PATCH matched {matched} rows (expected 0 or 1)"
            )

    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _write_report(path: str | None, report: dict[str, Any]) -> None:
    """Write the report JSON to `path` if given, and always print it to stdout
    too -- CI step summaries can't be queried via `gh` CLI, so the run log
    (stdout) must carry the planned/patched counts and category migration
    matrix even when --output is also set. The service-role key is never a
    key or value in `report` (see run_reclassify/_patch_finding contracts),
    so this print can never leak it."""
    text = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="grm-finding-taxonomy/v3 -- unattended CI reclassification service "
        "for the live findings table (no LLM, no git writes; READ + findings category "
        "PATCH only)."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Read and plan only -- report the change count and category migration "
        "matrix, but never PATCH anything.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Only PATCH the first N planned changes (default: all).",
    )
    parser.add_argument("--changes-only", action="store_true",
                        help="분류가 실제로 바뀌는 행만 쓴다(버전 도장만 바뀌는 행은 건너뜀).")
    parser.add_argument(
        "--fail-on-category-drift",
        type=int,
        default=None,
        metavar="N",
        help="Exit 1 when category_changes exceeds N (default: off). 표류 감시용 -- "
        "--dry-run 과 함께 쓴다. 임계를 category_changes 에 거는 이유는 "
        "changes_planned 가 taxonomy 버전 스탬프만 바뀌는 행까지 세기 때문이다: "
        "버전을 올린 직후에는 그게 전건이라 알람이 영원히 켜져 있게 된다.",
    )
    parser.add_argument(
        "--supabase-url",
        help="Supabase project URL (falls back to $SUPABASE_URL)",
    )
    parser.add_argument(
        "--service-role-key",
        help="Supabase service-role key (falls back to $SUPABASE_SERVICE_ROLE_KEY)",
    )
    parser.add_argument("--output", help="Report JSON output path (default: stdout)")
    args = parser.parse_args(argv)

    creds = _resolve_credentials(args)
    if creds is None:
        print(
            "findings_reclassify_service: --supabase-url/--service-role-key or "
            "$SUPABASE_URL/$SUPABASE_SERVICE_ROLE_KEY are required",
            file=sys.stderr,
        )
        return 2
    base_url, service_key = creds

    report = run_reclassify(base_url, service_key, dry_run=args.dry_run, limit=args.limit,
                            changes_only=args.changes_only)
    _write_report(args.output, report)

    if report["errors"]:
        return 1
    # ★표류 감시: 임계는 명시적으로 준 경우에만 적용한다(기본은 off -- 기존 dispatch
    #   운용의 종료코드를 바꾸지 않는다). 자격증명 부재는 위에서 이미 2 로 갈라져 나가므로
    #   여기 도달했다는 것은 "실제로 재어 봤다"는 뜻이다 -- 못 재고 조용히 0을 돌려주는
    #   경로가 없어야 감시가 자기 알람을 끄지 않는다.
    threshold = args.fail_on_category_drift
    if threshold is not None and report["category_changes"] > threshold:
        print(
            "findings_reclassify_service: category drift %d > %d -- 라이브 분류가 현행 "
            "분류기와 어긋나 있습니다" % (report["category_changes"], threshold),
            file=sys.stderr,
        )
        return 1
    return 0


__all__ = [
    "fetch_findings_for_reclassification",
    "plan_reclassification",
    "run_reclassify",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
