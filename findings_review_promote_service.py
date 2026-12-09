#!/usr/bin/env python3
"""grm-finding-review-promote -- unattended CI 검수 자동승격 서비스(라이브 findings 테이블).

배경(2026-07-21 RCA 원인 C): FDA Warning Letter finding 은 태생부터 review_status=
'needs_review'(confidence 0.72)로 만들어지는데, needs_review→accepted 승격 파이프라인이
없어 영구히 needs_review 로 남았다(findings_reclassify_service 는 category 만 PATCH). 이
모듈이 그 승격 경로다 — **결정론·LLM 0**. findings_translate_apply_service /
findings_reclassify_service 와 동일 보안 모델을 따른다:

  - No LLM, no judgment calls. 승격 판정은 소스별 순수 결정론 신호다:
      FDA WL/483: 저장 cfr_refs(조항 인용) AND finding_text 위반/조건 신호
      (findings_extractors.wl_violation_signal_present — A-S1 드랍 게이트와 동일 신호 원천)
      AND 길이 ≥ _PROMOTE_MIN_LEN. FDA Warning Letter에는 조항 없이도 문두의 강한 위반
      표제(P-B)를 만족하면 승격한다. MFDS는 mfds_refs AND 한국어 지적 문형(P-C) AND 길이
      ≥ _PROMOTE_MIN_LEN을 별도 적용한다. 애매하면 needs_review로 유지한다.
      FDA WL P-D(2026-11-08): 조항이 상위 항목에만 있는 하위 관찰 항목(503B·GLP WL)은
      **같은 서한에 조항 인용 accepted 형제가 있고** 결함 문형(wl_deficiency_signal_present)
      AND 길이 ≥ _PROMOTE_MIN_LEN 이면 승격한다(회신 인정 문단 제외).
      그 외는 needs_review 그대로 둔다(사람/LLM 검수 몫 — 과잉 승격 금지).
  - service-role 키로 PostgREST 읽기(RLS 우회, M4 야간 적재·M12 백필과 동일 안전 메커니즘),
    Range 헤더 페이지네이션. 서버측 필터로 needs_review WL/483/MFDS 만 가져온다.
  - review_status='needs_review' 행만, review_status **만** PATCH 한다. 가드
    review_status=eq.needs_review 로 멱등·경합 안전(이미 바뀐 행은 매칭 0). finding_text/
    finding_text_ko/scope_status/category 는 읽지도 쓰지도 않는다.
  - git 작업 전무.
  - (opt-in) --enable-reject: 명백한 오추출(조항·신호 전무 + 초단문)만 rejected. 기본 OFF —
    steady-state 에선 A-S1 파서 게이트가 신규 오추출을 애초에 방출하지 않으므로 자동 반려의
    정당 대상이 거의 없고, 저장 백로그의 미묘한 반려는 LLM/사람 몫으로 남긴다.

service-role 키는 어떤 로그·예외 메시지·report 필드에도 넣지 않는다 — 예외 타입명·HTTP
status 코드만 표면화한다(findings_reclassify_service 관례).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import requests

import findings_extractors as fx
import findings_supabase_backfill as fsb
from grm_cli import resolve_supabase_service_credentials as _resolve_credentials


DEFAULT_TIMEOUT_SECONDS = fsb.DEFAULT_TIMEOUT_SECONDS
_MAX_ATTEMPTS = 2  # initial try + 1 retry, for 5xx/timeout only
_DEFAULT_PAGE_SIZE = 1000

_TARGET_SOURCES = ("FDA Warning Letter", "FDA 483", "MFDS")
_PROMOTE_MIN_LEN = 60   # 조항+신호가 있어도 초단문은 승격하지 않는다(파편 방어)
_REJECT_MAX_LEN = 60    # opt-in 반려는 초단문에만(조항·신호 전무 + 이 길이 미만)

_SELECT_COLUMNS = "finding_id,finding_text,cfr_refs,mfds_refs,source,review_status,document_id"
# P-D 형제 조회 — 본문은 읽지 않는다(조항 유무만 본다).
_SIBLING_SELECT_COLUMNS = "document_id,cfr_refs,review_status"
_SIBLING_DOC_CHUNK = 50  # in.(…) 목록이 URL 길이 상한을 넘지 않게 나눠 묻는다


def _normalize_base_url(base_url: str) -> str | None:
    return fsb._normalize_base_url(base_url)


def _source_filter() -> str:
    # PostgREST in.("a","b") — 공백·특수문자 포함 값은 큰따옴표로 감싼다.
    quoted = ",".join(f'"{s}"' for s in _TARGET_SOURCES)
    return f"in.({quoted})"


def fetch_needs_review(
    base_url: str,
    service_key: str,
    *,
    page_size: int = _DEFAULT_PAGE_SIZE,
) -> list[dict[str, Any]]:
    """scope_status='ok' AND review_status='needs_review' AND source∈타깃 행만 서버측 필터로
    가져온다(finding_id/finding_text/cfr_refs/mfds_refs/source/review_status). finding_text/법령
    근거 열은 승격 판정 입력일 뿐 PATCH body 에는 절대 넣지 않는다."""
    base = _normalize_base_url(base_url)
    if base is None:
        raise ValueError("findings_review_promote_service: SUPABASE_URL must start with https://")
    return fsb._fetch_all_pages(
        base, service_key, "findings",
        select=_SELECT_COLUMNS, page_size=page_size, order="finding_id.asc",
        extra_params={
            "scope_status": "eq.ok",
            "review_status": "eq.needs_review",
            "source": _source_filter(),
        },
    )


def _has_legal_ref(row: dict[str, Any], column: str) -> bool:
    """저장 법령 근거 jsonb 열에 인용이 하나라도 있는지.

    PostgREST는 list를 반환하지만 방어적으로 JSON 문자열도 처리한다. FDA의 cfr_refs와
    MFDS의 mfds_refs는 같은 형식이되, 소스별 판정 경로에서는 서로 대체하지 않는다.
    """
    refs = row.get(column)
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except (ValueError, TypeError):
            return False
    return isinstance(refs, list) and len(refs) > 0


def _pd_candidate(row: dict[str, Any]) -> bool:
    """P-D 후보 — 형제 조회가 필요한 WL 행(조항 없음 + 결함 문형 + 길이 + document_id)."""
    return (
        str(row.get("source") or "") == "FDA Warning Letter"
        and bool(str(row.get("document_id") or ""))
        and not _has_legal_ref(row, "cfr_refs")
        and len(str(row.get("finding_text") or "")) >= _PROMOTE_MIN_LEN
        and fx.wl_deficiency_signal_present(str(row.get("finding_text") or ""))
    )


def fetch_cited_sibling_docs(
    base_url: str,
    service_key: str,
    document_ids: list[str],
) -> set[str]:
    """document_ids 중 '조항 인용이 있는 accepted WL 행'을 하나 이상 가진 문서 id 집합.

    PostgREST 필터는 review_status·source·document_id 로 좁히고, 조항 유무와 상태는 파이썬에서
    다시 확인한다(목 응답·필터 오작동에도 needs_review 행이 형제로 세지지 않게)."""
    base = _normalize_base_url(base_url)
    if base is None or not document_ids:
        return set()
    found: set[str] = set()
    ids = sorted(set(document_ids))
    for i in range(0, len(ids), _SIBLING_DOC_CHUNK):
        chunk = ids[i:i + _SIBLING_DOC_CHUNK]
        quoted = ",".join(f'"{d}"' for d in chunk)
        rows = fsb._fetch_all_pages(
            base, service_key, "findings",
            select=_SIBLING_SELECT_COLUMNS, page_size=_DEFAULT_PAGE_SIZE, order="document_id.asc",
            extra_params={
                "review_status": "eq.accepted",
                "source": 'eq.FDA Warning Letter',
                "document_id": f"in.({quoted})",
            },
        )
        for r in rows:
            doc = str(r.get("document_id") or "")
            if doc in chunk and r.get("review_status") == "accepted" and _has_legal_ref(r, "cfr_refs"):
                found.add(doc)
    return found


def review_verdict(
    row: dict[str, Any],
    *,
    enable_reject: bool,
    cited_sibling_docs: set[str] | frozenset[str] = frozenset(),
) -> str | None:
    """행 하나 → 'accepted'(승격)/'rejected'(opt-in 반려)/None(유지). 결정론·순수.

    FDA WL/483 승격: cfr_refs AND 영문 위반/조건 신호 AND 길이≥_PROMOTE_MIN_LEN.
    FDA WL P-B: cfr_refs 없이도 문두 강한 위반 표제 AND 길이≥_PROMOTE_MIN_LEN.
    MFDS P-C: mfds_refs AND 한국어 지적 문형 AND 길이≥_PROMOTE_MIN_LEN.
    FDA WL P-E: 조항 없음 AND 시험계획서(protocol) 문맥 + 결함 문형 AND 길이≥_PROMOTE_MIN_LEN.
    FDA WL P-D: document_id ∈ cited_sibling_docs AND 결함 문형 AND 길이≥_PROMOTE_MIN_LEN.
    반려(opt-in): 조항·신호 전무 AND 길이<_REJECT_MAX_LEN (명백한 파편/라벨 인용).
    그 외: None(needs_review 유지 — 애매하면 유지).
    """
    text = str(row.get("finding_text") or "")
    source = str(row.get("source") or "")
    has_cfr_ref = _has_legal_ref(row, "cfr_refs")
    has_wl_signal = fx.wl_violation_signal_present(text)

    if source == "MFDS":
        if (
            _has_legal_ref(row, "mfds_refs")
            and fx.mfds_finding_signal_present(text)
            and len(text) >= _PROMOTE_MIN_LEN
        ):
            return "accepted"
        # --enable-reject은 기존 FDA 경로의 초단문 오추출에만 적용한다. MFDS 지적은
        # 한국어 문맥을 읽는 Phase 2 대상으로 남긴다.
        return None

    if source == "FDA Warning Letter" and (
        (has_cfr_ref and has_wl_signal)
        or fx.wl_strong_violation_heading_present(text)
    ) and len(text) >= _PROMOTE_MIN_LEN:
        return "accepted"
    if (
        source == "FDA Warning Letter"
        and str(row.get("document_id") or "") in cited_sibling_docs
        and _pd_candidate(row)
    ):
        return "accepted"
    if (
        source == "FDA Warning Letter"
        and not has_cfr_ref
        and len(text) >= _PROMOTE_MIN_LEN
        and fx.wl_investigator_protocol_deficiency_present(text)
    ):
        return "accepted"  # P-E 임상시험 연구자 서한(조항은 서한 머리에만)
    if source == "FDA 483" and has_cfr_ref and has_wl_signal and len(text) >= _PROMOTE_MIN_LEN:
        return "accepted"
    if enable_reject and not has_cfr_ref and not has_wl_signal and len(text) < _REJECT_MAX_LEN:
        return "rejected"
    return None


def plan_review(
    rows: list[dict[str, Any]],
    *,
    enable_reject: bool,
    cited_sibling_docs: set[str] | frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """승격/반려 대상만 (finding_id, new_status) 로 계획한다. 유지(None)는 제외 —
    대기 중 아무것도 없으면 0건 PATCH(구성상 멱등)."""
    plan: list[dict[str, Any]] = []
    for row in rows:
        finding_id = str(row.get("finding_id") or "")
        if not finding_id:
            continue
        new_status = review_verdict(
            row, enable_reject=enable_reject, cited_sibling_docs=cited_sibling_docs,
        )
        if new_status is None:
            continue
        plan.append({"finding_id": finding_id, "new_status": new_status})
    return plan


def _patch_review_status(
    base_url: str,
    service_key: str,
    item: dict[str, Any],
    *,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[int, list[dict[str, Any]] | None, str]:
    """review_status 한 행 PATCH. 가드 review_status=eq.needs_review (경합·멱등: 이미 바뀐
    행은 매칭 0). Returns (status_code, returned_rows_or_None, error_summary) —
    error_summary 는 2xx 에서 "", 그 외 'timeout'/예외타입명/'http_{status}'(키 비노출).
    5xx/timeout 은 1회 재시도(총 2회)."""
    finding_id = str(item.get("finding_id") or "")
    new_status = str(item.get("new_status") or "")

    url = f"{base_url}/rest/v1/findings"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    params = {
        "finding_id": f"eq.{finding_id}",
        "review_status": "eq.needs_review",   # ← 가드. 절대 제거 금지
    }
    body = {"review_status": new_status}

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


def run_promote(
    base_url: str,
    service_key: str,
    *,
    dry_run: bool,
    enable_reject: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """needs_review WL/483 을 가져와 결정론 판정하고, (dry_run 아니면) review_status 를
    PATCH 한다. 멱등: 이미 승격/반려된 테이블에 재실행하면 0건 PATCH."""
    base = _normalize_base_url(base_url)
    report: dict[str, Any] = {
        "mode": "dry_run" if dry_run else "apply",
        "enable_reject": bool(enable_reject),
        "rows_scanned": 0,
        "promotions_planned": 0,
        "rejections_planned": 0,
        "kept_needs_review": 0,
        "patched": 0,
        "matched_zero": 0,
        "sibling_rule_promotions": 0,
        "errors": [],
    }
    if base is None:
        report["errors"].append("SUPABASE_URL must start with https://")
        return report

    try:
        rows = fetch_needs_review(base, service_key)
    except (RuntimeError, ValueError) as exc:
        report["errors"].append(str(exc))
        return report

    report["rows_scanned"] = len(rows)
    candidates = [str(r.get("document_id")) for r in rows if _pd_candidate(r)]
    try:
        cited = fetch_cited_sibling_docs(base, service_key, candidates) if candidates else set()
    except (RuntimeError, ValueError) as exc:
        report["errors"].append(str(exc))
        cited = set()
    plan = plan_review(rows, enable_reject=enable_reject, cited_sibling_docs=cited)
    if limit is not None and limit >= 0:
        plan = plan[:limit]

    report["promotions_planned"] = sum(1 for item in plan if item["new_status"] == "accepted")
    report["rejections_planned"] = sum(1 for item in plan if item["new_status"] == "rejected")
    report["kept_needs_review"] = len(rows) - len(plan)
    by_id = {str(r.get("finding_id") or ""): r for r in rows}
    report["sibling_rule_promotions"] = sum(
        1 for item in plan
        if item["new_status"] == "accepted"
        and review_verdict(by_id[item["finding_id"]], enable_reject=False) is None
    )

    if dry_run:
        return report

    for item in plan:
        status, patched_rows, err = _patch_review_status(base, service_key, item)
        finding_id = item["finding_id"]
        if err:
            report["errors"].append(f"finding_id={finding_id} PATCH failed ({err})")
            continue
        matched = len(patched_rows or [])
        if matched == 0:
            # 이미 다른 실행/동시성으로 승격됐거나(review_status 가 더 이상 needs_review 아님)
            # 삭제됨 — 둘 다 TOCTOU 안전 no-op.
            report["matched_zero"] += 1
        elif matched == 1:
            report["patched"] += 1
        else:
            report["errors"].append(
                f"finding_id={finding_id} PATCH matched {matched} rows (expected 0 or 1)"
            )

    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _write_report(path: str | None, report: dict[str, Any]) -> None:
    """report JSON 을 path 에 쓰고(있으면) 항상 stdout 에도 출력한다. service-role 키는
    report 의 키·값 어디에도 없다(run_promote/_patch_review_status 계약)."""
    text = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="grm-finding-review-promote -- unattended CI 검수 자동승격 서비스"
        "(no LLM, no git writes; READ + review_status PATCH only). 고신뢰 needs_review 를"
        " accepted 로 승격한다(애매하면 유지)."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="읽기·판정만 — 승격/반려 예정 건수만 출력하고 PATCH 안 함.",
    )
    parser.add_argument(
        "--enable-reject",
        action="store_true",
        default=False,
        help="명백한 오추출(조항·신호 전무 + 초단문)을 rejected 로도 반려(기본 OFF — 보수적).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="PATCH 를 적용할 최대 건수(기본 전체).",
    )
    parser.add_argument("--supabase-url", help="Supabase project URL (falls back to $SUPABASE_URL)")
    parser.add_argument(
        "--service-role-key",
        help="Supabase service-role key (falls back to $SUPABASE_SERVICE_ROLE_KEY)",
    )
    parser.add_argument("--output", help="Report JSON output path (default: stdout only)")
    args = parser.parse_args(argv)

    creds = _resolve_credentials(args)
    if creds is None:
        print(
            "findings_review_promote_service: --supabase-url/--service-role-key or "
            "$SUPABASE_URL/$SUPABASE_SERVICE_ROLE_KEY are required",
            file=sys.stderr,
        )
        return 2
    base_url, service_key = creds

    report = run_promote(
        base_url, service_key,
        dry_run=args.dry_run, enable_reject=args.enable_reject, limit=args.limit,
    )
    _write_report(args.output, report)

    if report["errors"]:
        return 1
    return 0


__all__ = [
    "fetch_needs_review",
    "fetch_cited_sibling_docs",
    "review_verdict",
    "plan_review",
    "run_promote",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
