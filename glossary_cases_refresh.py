#!/usr/bin/env python3
"""용어사전 "사례 건수" 주간 재측정.

기본 경로는 사람이 검수한 `web/data/glossary_cases.json`의 findings/documents **숫자만**
다시 센다. `--orig-lang en` 경로는 별도 영문 정본(`glossary_cases_en.json`)을 만든다.

배경: 용어사전 각 용어 카드 아래 "본문에 이 용어가 있는 지적사례 N건 보기 →" 링크가 달린다
(C1/C2). 그 숫자는 `public.findings_search` RPC(030, `/findings/?q=...` 화면이 쓰는 것과
**동일 함수**)를 호출해 얻는다. 지적사례는 매일 늘어나므로 화면 숫자가 몇 달 전 것이면
거짓말이 된다 — 자료실(`library_staging_build.py` + `grm-library-staging.yml`)은 이미 주 1회
자동 갱신되는데 용어사전에는 그런 장치가 없었다. 이 모듈이 그 격차를 메운다.

**[#804 본문 전용 검색]** `findings_search` 는 본문뿐 아니라 분류 코드·라벨·document_id·
source 까지 이어붙인 문자열에 매치해, 이 스크립트가 세는 N 에 본문에 그 용어가 한 번도
안 나오는 지적이 최대 91%(`CAPA`) 섞여 있었다. 이 모듈은 082 마이그레이션의 `p_text_only`를
**항상 True 로** 호출해 매치 대상을 본문(finding_text/finding_text_ko)만으로 좁힌다.
"화면과 같은 함수로 센다" 계약은 여전히 참이다 — 카드 링크(`web/render.py` case_href)도
같은 검색 모드(`&text=1`)로 이동하도록 함께 고쳤기 때문이다(한쪽만 고치면 다시 "숫자와
클릭 결과가 다른" 결함으로 돌아간다).

**불가침 계약**:
  · `q`(검색어)는 **절대 바꾸지 않는다** — 사람이 실제 지적 문장을 읽고 판정한 값이다.
  · `alts`(함께 찾는 표기)도 사람이 정한 값이다. 국문을 다듬으며 괄호 속 영문이 빠진 글을 `q` 하나로는
    놓치는 용어에만 있다. 그 항목은 `findings_search_ranked(p_alts)` 로 세고, 링크의 `&alt=` 로 같은 검색을 연다.
  · `excluded` 배열도 건드리지 않는다 — 링크를 안 다는 이유가 이미 데이터에 적혀 있다.
  · 기본 경로에서 이 스크립트가 고치는 건 `items[].findings` / `items[].documents` / 최상위 `measured_on`
    뿐이다. 그 외 키(`schema`·`source`·`note`·`curated_on`·`corpus_note`·항목별 `note`)는
    무변형 통과.

**안전 게이트(자료실 갱신기 `library_staging_build.py` 와 같은 사상 — 부분 실패는 그 항목만
격리, 전면 중단은 실행 환경 문제일 때만)**:
  · 재측정값이 **0건**이 되면 → 그 항목은 **종전 값을 그대로 유지**한다(0건 링크를 만들지
    않는다는 화면 규칙 때문). 리포트에 표시하고 종료코드는 성공(0) — "그 소스만 격리, 나머지는
    정상 진행"과 동형이다.
  · **±50%(기본) 초과 변동**은 리포트에 표시만 하고 **값은 반영한다** — 저N 항목(예: 사례 1건
    짜리)은 정수 하나 차이로도 퍼센트가 커지므로 이건 "이상 신호"가 아니라 "봐 두라"는 표시다.
  · 호출 실패(타임아웃·5xx·형태 불량)는 **항목별로 격리**한다 — 하나 실패했다고 전체를 버리지
    않는다. 실패 항목은 종전 값을 유지한다.
  · 그러나 **전체 항목의 20%(기본) 이상이 실패**하면 이건 개별 검색어 문제가 아니라 실행
    환경(네트워크·RPC 자체) 문제로 보고 **아무것도 쓰지 않고 실패(exit 1)로 끝낸다**
    (`library_staging_build.py` 의 "과반 실패 시 전면 중단"과 동형, 다만 임계는 지시서대로 20%).

**접속 방법**: `findings_search` 는 030 마이그레이션에서 `security invoker` + RLS(010)로
`anon`·`authenticated` 에게 execute 가 부여돼 있다 — service-role 키가 필요 없다(오히려
service-role 은 RLS 를 우회해 비공개 행까지 셀 위험이 있어 쓰면 안 된다). 그래서 이 모듈은
`grm_cli.resolve_supabase_service_credentials`(service-role 전용) 대신 `findings_translate.py`
의 `--source supabase` 경로가 쓰는 것과 같은 **anon 키 자격증명 해석**을 따른다(패턴 재사용 —
새 방식 발명 금지). PostgREST POST 계약(재시도 1회·에러 요약에 키 미포함)은
`findings_backlog_monitor._post_stats_rpc` / `findings_translate._supabase_post_rpc` 와 동형.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable

import requests

from grm_cli import normalize_supabase_url as _normalize_supabase_url

SCHEMA_VERSION = "grm-glossary-cases/v1"
REPORT_SCHEMA_VERSION = "grm-glossary-cases-refresh-report/v1"
RPC_NAME = "findings_search"
RANKED_RPC_NAME = "findings_search_ranked"   # alts 가 있는 항목 — 화면(findings.js caseAlts)이 부르는 것과 같은 함수

#: 괄호·슬래시로 시작하는 부수 표기를 떼는 자리 — "Batch (or Lot)"·"Drug Product /
#: Medicinal Product"·"Quality Unit(s)" 처럼 **표제어에만** 붙는 꼬리다(지적 원문에는
#: 이 꼴로 적히지 않는다 — english_query_candidates 의 실측 참조).
_EN_QUERY_TAIL = re.compile(r"[(/]")


def english_query_candidates(term_en: str) -> "list[str]":
    """영문 검색어 후보 — ① 괄호·슬래시 앞의 **주 표현** ② 표제어 그대로.

    ★지어내지 않는다. 후보는 표제어에서 **기계적으로 잘라낸 것**뿐이고, 실제로 쓴 질의는
      `q` 에 남는다 — 그래서 화면의 링크와 그 옆 건수가 언제나 같은 검색을 가리킨다.
    ★순서: **주 표현이 먼저다.** 처음엔 반대로 뒀다("좁은 질의가 이긴다"). 라이브에서
      `capa` 가 1건으로 떴고, 전수 재측정(2026-09-05, 프로덕션 anon RPC)에서 괄호형
      16건이 **예외 없이** 다듬은 쪽이 많았다 — 줄어드는 항목은 0이었다:
        procedure 2 → 5,054 · quality-control 4 → 1,407 · sop 17 → 639 ·
        oos 33 → 366 · capa 1 → 52
      괄호는 **표제어의 주석**이지 지적 원문에 적히는 표현이 아니다. "Corrective and
      Preventive Action (CAPA)" 가 통째로 적힌 문장은 우연히 1건 있을 뿐이고, 그 1건을
      "이 용어의 사례"라고 내놓는 것은 좁은 게 아니라 **틀린** 것이다.
      다듬은 값이 한국어 정본과도 맞는다(OOS 366=366 · QA 85=85 · PQS 22=22) — 한국어의
      수동 큐레이션이 고른 것이 바로 이 주 표현이었다.
    """
    term_en = (term_en or "").strip()
    if not term_en:
        return []
    head = _EN_QUERY_TAIL.split(term_en)[0].strip().rstrip(",").strip()
    return [head, term_en] if head and head != term_en else [term_en]
DEFAULT_PATH = Path("web/data/glossary_cases.json")
DEFAULT_GLOSSARY_PATH = Path("web/data/glossary.json")

_HTTP_TIMEOUT_SECONDS = 15
_MAX_ATTEMPTS = 2  # initial try + 1 retry, for 5xx/timeout only
# [2027-01-01 운영 DB 멈춤] 1초짜리 검색 700여 번을 쉬지 않고 불렀고, DB 가 멈춘 뒤에도 40분을 더 두드렸다.
_RETRY_WAIT_SECONDS = 5.0    # 다시 부르기 전에 쉬는 초
_PAUSE_SECONDS = 0.5         # 검색어 사이에 쉬는 초
_STOP_AFTER_FAILURES = 3     # 잇달아 이만큼 실패하면 나머지는 부르지 않는다
STOPPED = "stopped_after_failures"

DEFAULT_LARGE_CHANGE_PCT = 50.0
DEFAULT_FAIL_ABORT_PCT = 20.0

FetchFn = Callable[..., "tuple[int | None, int | None, str]"]   # fetch(q) · alts 가 있는 항목은 fetch(q, alts)


# ---------------------------------------------------------------------------
# PostgREST 호출(anon 키) — findings_backlog_monitor._post_stats_rpc 동형
# ---------------------------------------------------------------------------


def _post_findings_search(
    base_url: str,
    anon_key: str,
    q: str,
    *,
    alts: "list[str] | None" = None,
    orig_lang: str = "",
    timeout: int = _HTTP_TIMEOUT_SECONDS,
) -> tuple[int, Any, str]:
    """POST rpc/findings_search(p_q=q, p_page=1, p_docs_per_page=1) — anon 키.

    `/findings/?q=...` 화면이 호출하는 것과 **같은 함수·같은 게이트**(030: security invoker
    + RLS 010)를 쓴다. p_docs_per_page=1 은 응답을 작게 유지하려는 것뿐이고 totals 는 문서/
    페이지 크기와 무관하게 필터링된 전체 모집단 기준이라 정확하다.

    반환: (status_code, parsed_json_or_None, error_summary). error_summary 는 2xx+정상
    shape 에서 "". 키는 공개값(030 계약)이지만 그래도 에러 문자열에는 절대 넣지 않는다(레포
    관례 — findings_backlog_monitor/findings_translate 와 동형).
    """
    url = f"{base_url}/rest/v1/rpc/{RANKED_RPC_NAME if alts else RPC_NAME}"
    headers = {
        "apikey": anon_key,
        "Authorization": f"Bearer {anon_key}",
        "Content-Type": "application/json",
    }
    # [#804 본문 전용 검색] p_text_only=True 는 082 마이그레이션이 추가한 축 — ilike 매치
    # 대상을 finding_text/finding_text_ko 로만 좁힌다(분류 코드·라벨·document_id 등은
    # 뺀다). 언제나 True 로 보낸다 — "화면과 같은 함수로 센다" 계약을 지키려면 이 스크립트가
    # 세는 방식과 화면 링크(web/render.py case_href 의 `&text=1`)가 같은 모드여야 한다.
    body = {"p_q": q, "p_page": 1, "p_docs_per_page": 1,
            "p_orig_lang": orig_lang, "p_text_only": True}
    if alts:
        body["p_alts"] = list(alts)
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=timeout)
        except requests.exceptions.Timeout:
            if attempt < _MAX_ATTEMPTS:
                time.sleep(_RETRY_WAIT_SECONDS)
                continue
            return 0, None, "timeout"
        except requests.exceptions.RequestException as exc:
            return 0, None, type(exc).__name__

        if resp.status_code >= 500:
            if attempt < _MAX_ATTEMPTS:
                time.sleep(_RETRY_WAIT_SECONDS)
                continue
            return resp.status_code, None, f"http_{resp.status_code}"
        if resp.status_code >= 400:
            return resp.status_code, None, f"http_{resp.status_code}"

        try:
            data = resp.json()
        except ValueError:
            return resp.status_code, None, "invalid_response_shape"
        return resp.status_code, data, ""

    return 0, None, "retry_exhausted"  # unreachable safety net


def gentle(fetch: FetchFn, *, sleep: Callable[[float], None] = time.sleep) -> FetchFn:
    """검색 사이에 쉬고, 잇달아 실패하면 더 부르지 않는 fetch. 부르지 않은 항목은 실패(STOPPED)로 세어 중단 게이트가 본다."""
    state = {"called": False, "bad": 0}

    def call(*args: Any) -> tuple[int | None, int | None, str]:
        if state["bad"] >= _STOP_AFTER_FAILURES:
            return None, None, STOPPED
        if state["called"]:
            sleep(_PAUSE_SECONDS)
        state["called"] = True
        got = fetch(*args)
        state["bad"] = state["bad"] + 1 if got[2] else 0
        return got
    return call


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def fetch_counts(
    base_url: str, anon_key: str, q: str, alts: "list[str] | None" = None, *, orig_lang: str = "",
    timeout: int = _HTTP_TIMEOUT_SECONDS,
) -> tuple[int | None, int | None, str]:
    """findings_search(q) 호출 → (findings, documents, error). error 는 정상 시 ""."""
    _status, data, err = _post_findings_search(
        base_url, anon_key, q, alts=alts, orig_lang=orig_lang, timeout=timeout)
    if err:
        return None, None, err
    if not isinstance(data, dict):
        return None, None, "invalid_response_shape"
    totals = data.get("totals")
    if not isinstance(totals, dict):
        return None, None, "invalid_response_shape"
    findings = _int(totals.get("findings"))
    documents = _int(totals.get("documents"))
    if findings is None or documents is None:
        return None, None, "invalid_response_shape"
    return findings, documents, ""


# ---------------------------------------------------------------------------
# 순수 함수 — 항목 1건 판정 / 리포트 집계(네트워크 0, 단위테스트 대상)
# ---------------------------------------------------------------------------


def evaluate_item(
    item: dict[str, Any],
    findings: int | None,
    documents: int | None,
    error: str,
    *,
    large_change_pct: float = DEFAULT_LARGE_CHANGE_PCT,
) -> dict[str, Any]:
    """항목 1건의 재측정 결과 → 적용값·플래그. 순수 함수(네트워크 0).

    변동률은 화면에 실제로 노출되는 숫자인 findings(지적사례 건수) 기준으로만 계산한다 —
    documents 는 참고로 같이 반영하되 게이트 판정에는 쓰지 않는다.
    """
    prev_findings = int(item.get("findings") or 0)
    prev_documents = int(item.get("documents") or 0)

    record: dict[str, Any] = {
        "id": item.get("id"),
        "q": item.get("q"),
        "previous_findings": prev_findings,
        "previous_documents": prev_documents,
        "fetched_findings": findings,
        "fetched_documents": documents,
        "error": error,
        "zero": False,
        "large_change": False,
        "failed": False,
        "change_pct": None,
    }

    if error:
        record["failed"] = True
        record["applied_findings"] = prev_findings
        record["applied_documents"] = prev_documents
        record["updated"] = False
        return record

    if findings == 0:
        # 0건 링크를 만들지 않는다는 화면 규칙 — 종전 값을 유지한다(실패가 아니라 정상 응답).
        record["zero"] = True
        record["applied_findings"] = prev_findings
        record["applied_documents"] = prev_documents
        record["updated"] = False
        return record

    if prev_findings > 0:
        pct = abs(findings - prev_findings) / prev_findings * 100.0
        record["change_pct"] = round(pct, 2)
        if pct > large_change_pct:
            record["large_change"] = True
    elif findings != prev_findings:
        # 종전 값이 0(정상적으로는 드묾)이었는데 새 값이 생기면 %는 정의 불가 — 표시만 한다.
        record["large_change"] = True

    record["applied_findings"] = findings
    record["applied_documents"] = documents if documents is not None else prev_documents
    record["updated"] = (
        record["applied_findings"] != prev_findings
        or record["applied_documents"] != prev_documents
    )
    return record


def build_report(
    results: list[dict[str, Any]],
    *,
    large_change_pct: float,
    fail_abort_pct: float,
    run_date: str,
) -> dict[str, Any]:
    """항목별 판정을 모아 리포트+게이트 판정. 순수 함수(네트워크 0).

    updated/zero_kept/failed 는 evaluate_item 의 세 반환 경로에 정확히 대응해 상호배타적으로
    전체를 분할한다(large_change 는 updated 의 부분집합인 플래그일 뿐 별도 파티션이 아니다) —
    따라서 unchanged = total - updated - zero_kept - failed 로 이중 차감 없이 계산된다.
    """
    total = len(results)
    failed = [r for r in results if r["failed"]]
    zero_kept = [r for r in results if r["zero"]]
    large_change = [r for r in results if r["large_change"]]
    updated = [r for r in results if r["updated"]]

    fail_rate_pct = (len(failed) / total * 100.0) if total else 0.0
    aborted = total > 0 and fail_rate_pct >= fail_abort_pct

    warnings: list[str] = []
    for r in failed:
        warnings.append(f"[실패] {r['id']} ({r['q']}): {r['error']} — 종전 값 유지")
    for r in zero_kept:
        warnings.append(
            f"[0건] {r['id']} ({r['q']}): 재측정 0건 — 종전 값({r['previous_findings']}) 유지"
        )
    for r in large_change:
        warnings.append(
            f"[변동 큼] {r['id']} ({r['q']}): {r['previous_findings']} → "
            f"{r['fetched_findings']} ({r['change_pct']}%)"
        )

    review_reasons: list[str] = []
    if aborted:
        review_reasons.append(
            f"실패율 {fail_rate_pct:.1f}% >= {fail_abort_pct}% — 전체 중단, 파일 미기록"
        )
    else:
        if failed:
            review_reasons.append(f"항목 {len(failed)}건 재측정 실패(종전 값 유지)")
        if zero_kept:
            review_reasons.append(f"항목 {len(zero_kept)}건 0건 전환(종전 값 유지)")
        if large_change:
            review_reasons.append(f"항목 {len(large_change)}건 ±{large_change_pct}% 초과 변동")

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "run_at": run_date,
        "total_items": total,
        "counts": {
            "updated": len(updated),
            "unchanged": total - len(updated) - len(zero_kept) - len(failed),
            "zero_kept": len(zero_kept),
            "large_change": len(large_change),
            "failed": len(failed),
        },
        "thresholds": {
            "large_change_pct": large_change_pct,
            "fail_abort_pct": fail_abort_pct,
        },
        "fail_rate_pct": round(fail_rate_pct, 2),
        "aborted": aborted,
        # gate 구조는 library_staging_build.evaluate_gates 와 같은 모양(automatic_merge_allowed
        # + review_reasons) — 워크플로가 같은 방식으로 소비한다(자동 머지 여부 판정).
        "gate": {
            "automatic_merge_allowed": (
                not aborted and not failed and not zero_kept and not large_change
            ),
            "review_reasons": review_reasons,
        },
        "warnings": warnings,
        "results": results,
    }


def run_refresh(
    payload: dict[str, Any],
    fetch: FetchFn,
    *,
    large_change_pct: float = DEFAULT_LARGE_CHANGE_PCT,
    fail_abort_pct: float = DEFAULT_FAIL_ABORT_PCT,
    run_date: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """payload(파일 그대로 로드한 dict)를 재측정한다.

    반환 (new_payload, report). aborted 이면 new_payload 는 None(쓸 것이 없다는 뜻 — 파일 write
    여부는 호출자가 aborted 를 보고 결정한다). q·excluded·기타 최상위 키는 전부 무변형 통과.
    """
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("payload.items must be a list")

    results: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not str(item.get("q") or "").strip():
            raise ValueError(f"malformed item (missing q): {item!r}")
        findings, documents, error = fetch(item["q"], item["alts"]) if item.get("alts") else fetch(item["q"])
        results.append(
            evaluate_item(item, findings, documents, error, large_change_pct=large_change_pct)
        )

    report = build_report(
        results,
        large_change_pct=large_change_pct,
        fail_abort_pct=fail_abort_pct,
        run_date=run_date or date.today().isoformat(),
    )

    if report["aborted"]:
        return None, report

    new_items = []
    for item, result in zip(items, results):
        new_item = dict(item)  # 항목별 note 등 다른 필드는 무변형 통과
        new_item["findings"] = result["applied_findings"]
        new_item["documents"] = result["applied_documents"]
        new_items.append(new_item)

    new_payload = dict(payload)  # schema/source/note/curated_on/corpus_note/excluded 무변형
    new_payload["items"] = new_items
    new_payload["measured_on"] = report["run_at"]
    return new_payload, report


def run_english_refresh(
    terms: list[dict[str, Any]],
    previous_payload: dict[str, Any] | None,
    fetch: FetchFn,
    *,
    large_change_pct: float = DEFAULT_LARGE_CHANGE_PCT,
    fail_abort_pct: float = DEFAULT_FAIL_ABORT_PCT,
    run_date: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """영문 사례 정본을 glossary 전체 후보에서 다시 만든다.

    후보 목록도 `p_orig_lang='en'`으로 RPC에 묻는 호출부가 이 함수를 위해 각 항목을
    순회한다. 한국어 정본의 items/excluded를 필터링하는 사후 처리로는, 영어에서 0건인
    항목이 "기존 한국어 제외 사유"로 남아 거짓 설명이 된다. `term_en`만을 q 후보로 쓰고
    RPC가 0을 돌려주면 제외한다. 다른 검색어를 추측해 보완하지 않는다.

    개별 조회 실패는 기존 영문 items만 유지한다. 새 후보는 '조회 실패' excluded로 남긴다.
    실패율 게이트를 넘으면 기본 경로와 마찬가지로 아무것도 쓰지 않는다.
    """
    old_items = {
        it.get("id"): it for it in ((previous_payload or {}).get("items") or [])
        if isinstance(it, dict) and isinstance(it.get("id"), str)
    }
    results: list[dict[str, Any]] = []
    decisions: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []

    def probe(candidates: "list[str]") -> "tuple[str, int, int, str]":
        """후보를 순서대로 물어 **처음으로 결과가 있는 질의**를 쓴다.

        표제어가 먼저다 — 더 좁은 질의가 이긴다. 조회가 실패하면 거기서 멈춘다(다음
        후보로 넘어가면 장애를 '0건'으로 덮어 쓰게 된다). 실제로 쓴 질의를 함께 돌려주어
        화면의 링크(`?q=`)와 그 옆의 건수가 **같은 검색**을 가리키게 한다.
        """
        first = ("", 0, 0, "")
        for i, cand in enumerate(candidates):
            f, d, err = fetch(cand)
            if err:
                return cand, f, d, err
            if i == 0:
                first = (cand, f, d, err)
            if f > 0:
                return cand, f, d, err
        return first

    for term in terms:
        if not isinstance(term, dict):
            raise ValueError(f"malformed glossary term: {term!r}")
        term_id = str(term.get("id") or "").strip()
        q = str(term.get("term_en") or "").strip()
        if not term_id or not q:
            raise ValueError(f"malformed glossary term (missing id/term_en): {term!r}")
        had_previous = term_id in old_items
        previous = dict(old_items.get(term_id) or {
            "id": term_id, "q": q, "findings": 0, "documents": 0,
        })
        # English is the candidate's canonical query, even while preserving counts after
        # an isolated failure. An old q must never silently leak back into this population.
        previous["q"] = q
        q, findings, documents, error = probe(english_query_candidates(q))
        previous["q"] = q
        result = evaluate_item(
            previous, findings, documents, error, large_change_pct=large_change_pct)
        # 최초 영문 정본에는 비교 기준선이 없다. '0 → N'을 ±50% 변동으로 부르면 모든
        # 실제 hit가 경고가 되어 첫 파일을 자동화가 절대 커밋하지 못한다. 기준선이 생긴
        # 다음 주부터는 evaluate_item의 기존 변동 가드가 그대로 적용된다.
        if not had_previous and not result["failed"]:
            result["large_change"] = False
        results.append(result)
        decisions.append((term_id, q, previous, result))

    report = build_report(
        results,
        large_change_pct=large_change_pct,
        fail_abort_pct=fail_abort_pct,
        run_date=run_date or date.today().isoformat(),
    )
    report["orig_lang"] = "en"
    # 영문 후보의 0건은 오류가 아니라 링크를 만들지 않는다는 정상 판정이다. 기본(한국어)
    # 경로처럼 '종전 링크 유지' 경고로 자동 병합을 막으면 첫 생산부터 0건 후보 때문에
    # 영문 정본이 영원히 커밋되지 않는다. 급격한 총 링크 감소는 워크플로의 두 언어 합산
    # shrink guard가 별도로 사람 검토로 올린다.
    report["gate"]["automatic_merge_allowed"] = (
        not report["aborted"]
        and not any(r["failed"] for r in results)
        and not any(r["large_change"] for r in results)
    )
    report["gate"]["review_reasons"] = [
        reason for reason in report["gate"]["review_reasons"]
        if "0건 전환" not in reason
    ]
    # `evaluate_item`'s default wording says 'previous kept' because the Korean file's
    # historical contract does that. English 0 means no public English link, so make the
    # diagnostic say precisely what the generated payload does.
    warnings: list[str] = []
    for result in results:
        if result["failed"]:
            warnings.append(
                f"[실패] {result['id']} ({result['q']}): {result['error']} — "
                "종전 영문 값 유지")
        elif result["zero"]:
            warnings.append(
                f"[0건] {result['id']} ({result['q']}): 영문 원문 검색 결과 0건 — "
                "사례를 싣지 않음")
        elif result["large_change"]:
            warnings.append(
                f"[변동 큼] {result['id']} ({result['q']}): {result['previous_findings']} → "
                f"{result['fetched_findings']} ({result['change_pct']}%)")
    report["warnings"] = warnings
    # The compact replacement above deliberately preserves report order. It is easier to
    # audit than accepting an English report that says a zero-result link was retained.
    if report["aborted"]:
        return None, report

    items: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for term_id, q, previous, result in decisions:
        if result["failed"]:
            if int(previous.get("findings") or 0) > 0:
                items.append({
                    "id": term_id, "q": q,
                    "findings": int(previous["findings"]),
                    "documents": int(previous.get("documents") or 0),
                })
            else:
                excluded.append({"id": term_id, "q": q, "reason": "조회 실패"})
        elif result["zero"]:
            excluded.append({"id": term_id, "q": q,
                             "reason": "영문 원문 검색 결과 0건"})
        else:
            items.append({
                "id": term_id, "q": q,
                "findings": int(result["applied_findings"]),
                "documents": int(result["applied_documents"]),
            })

    return {
        "schema": SCHEMA_VERSION,
        "source": ("public.findings_search RPC (p_q=q, p_orig_lang=en, p_text_only=true) "
                   "totals — /en/findings/?q=q&text=1 결과와 동일 함수"),
        "orig_lang": "en",
        "measured_on": report["run_at"],
        "note": ("glossary.json의 term_en(0건이면 괄호·슬래시를 뗀 주 표현)을 "
                 "검색어로 삼고, 원문이 영어인 공개 "
                 "지적에서 실제 결과가 있는 용어만 사례를 싣는다."),
        "items": items,
        "excluded": excluded,
    }, report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _resolve_credentials(args: argparse.Namespace) -> tuple[str, str] | None:
    """anon 키 자격증명 해석 — findings_translate.py `--source supabase` 경로와 동형.

    (grm_cli.resolve_supabase_service_credentials 는 **service-role** 전용이라 여기 쓰지
    않는다 — findings_search 는 anon 실행 권한이 이미 있고 RLS 로 게이트되므로 service-role
    은 오히려 과잉권한이다.)
    """
    url = (args.supabase_url or os.environ.get("SUPABASE_URL") or "").strip()
    key = (args.supabase_anon_key or os.environ.get("SUPABASE_ANON_KEY") or "").strip()
    if not url or not key:
        return None
    return url, key


def _load_payload(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: JSON root must be an object")
    if data.get("schema") != SCHEMA_VERSION:
        raise ValueError(
            f"{path}: unexpected schema {data.get('schema')!r} (expected {SCHEMA_VERSION!r})"
        )
    return data


def _load_glossary_terms(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"{path}: glossary root must be a list")
    return data


def _load_optional_english_payload(path: Path) -> dict[str, Any]:
    """기존 영문 파일은 실패 격리용 기준선일 뿐, 없으면 첫 생산을 허용한다."""
    if not path.is_file():
        return {}
    data = _load_payload(path)
    if data.get("orig_lang") != "en":
        raise ValueError(f"{path}: expected orig_lang='en'")
    return data


def _write_payload(path: Path, payload: dict[str, Any]) -> None:
    # 원본 파일 스타일 그대로(indent=2·ensure_ascii=False·키 순서 보존) — grm_cli.write_json
    # 은 sort_keys=True 라 최상위 키(schema/source/measured_on/...) 순서가 매번 재배열돼
    # 실제 변경과 무관한 거대 diff 를 만든다. 여기선 dict 삽입 순서를 그대로 직렬화한다.
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def _print_summary(report: dict[str, Any]) -> None:
    counts = report["counts"]
    print(
        # [#804] p_text_only=True 로 얻은 값이라는 것을 리포트 문구에도 밝힌다 —
        # "센 방식이 화면과 같다"만으론 부족하다, 그 방식 자체가 본문 일치 기준으로
        # 바뀌었다는 사실을 사람이 리포트만 보고도 알 수 있어야 한다.
        f"glossary_cases_refresh: 본문 일치 기준 총 {report['total_items']}건 — "
        f"갱신 {counts['updated']} · 무변동 {counts['unchanged']} · "
        f"0건유지 {counts['zero_kept']} · 변동큼(>±{report['thresholds']['large_change_pct']}%) "
        f"{counts['large_change']} · 실패 {counts['failed']}"
    )
    for line in report["warnings"]:
        print(f"  - {line}")
    if report["aborted"]:
        print(
            f"glossary_cases_refresh: 실패율 {report['fail_rate_pct']}%가 임계"
            f"({report['thresholds']['fail_abort_pct']}%) 이상 — 파일 미기록, 실패 종료",
            file=sys.stderr,
        )


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--path", type=Path, default=DEFAULT_PATH,
        help=f"glossary_cases.json 경로(읽고 씀, 기본 {DEFAULT_PATH})",
    )
    parser.add_argument(
        "--orig-lang", default="", choices=["", "en"],
        help="'en'이면 term_en 후보와 영어 원문 모집단으로 별도 정본을 만듭니다.",
    )
    parser.add_argument(
        "--glossary", type=Path, default=DEFAULT_GLOSSARY_PATH,
        help=f"영문 후보를 읽을 glossary.json 경로(기본 {DEFAULT_GLOSSARY_PATH})",
    )
    parser.add_argument("--supabase-url", help="Supabase project URL (falls back to $SUPABASE_URL)")
    parser.add_argument(
        "--supabase-anon-key",
        help="Supabase anon key (falls back to $SUPABASE_ANON_KEY) — findings_search 는 anon "
        "실행 권한이 있어 service-role 불필요(030)",
    )
    parser.add_argument("--large-change-pct", type=float, default=DEFAULT_LARGE_CHANGE_PCT)
    parser.add_argument("--fail-abort-pct", type=float, default=DEFAULT_FAIL_ABORT_PCT)
    parser.add_argument("--timeout", type=int, default=_HTTP_TIMEOUT_SECONDS)
    parser.add_argument(
        "--report", type=Path, help="진단 리포트 JSON 출력 경로(옵션 — stdout 에는 항상 요약)"
    )
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만 출력")
    args = parser.parse_args(argv)

    creds = _resolve_credentials(args)
    if creds is None:
        print(
            "glossary_cases_refresh: --supabase-url/--supabase-anon-key or "
            "$SUPABASE_URL/$SUPABASE_ANON_KEY are required",
            file=sys.stderr,
        )
        return 2
    raw_base_url, anon_key = creds
    base_url = _normalize_supabase_url(raw_base_url)
    if base_url is None:
        print("glossary_cases_refresh: --supabase-url must start with https://", file=sys.stderr)
        return 2

    try:
        payload = (_load_optional_english_payload(args.path) if args.orig_lang == "en"
                   else _load_payload(args.path))
        terms = _load_glossary_terms(args.glossary) if args.orig_lang == "en" else []
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"glossary_cases_refresh: {exc}", file=sys.stderr)
        return 2

    def _fetch(q: str, alts: "list[str] | None" = None) -> tuple[int | None, int | None, str]:
        return fetch_counts(base_url, anon_key, q, alts, orig_lang=args.orig_lang, timeout=args.timeout)

    try:
        if args.orig_lang == "en":
            new_payload, report = run_english_refresh(
                terms, payload, gentle(_fetch),
                large_change_pct=args.large_change_pct,
                fail_abort_pct=args.fail_abort_pct,
            )
        else:
            new_payload, report = run_refresh(
                payload, gentle(_fetch),
                large_change_pct=args.large_change_pct,
                fail_abort_pct=args.fail_abort_pct,
            )
    except ValueError as exc:
        print(f"glossary_cases_refresh: {exc}", file=sys.stderr)
        return 2

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    _print_summary(report)

    if report["aborted"]:
        return 1

    if args.dry_run:
        print("glossary_cases_refresh: --dry-run — 파일 미기록")
        return 0

    assert new_payload is not None  # aborted=False 이면 run_refresh 계약상 항상 있음
    _write_payload(args.path, new_payload)
    print(f"glossary_cases_refresh: {args.path} 갱신 완료(measured_on={new_payload['measured_on']})")
    return 0


__all__ = [
    "evaluate_item",
    "build_report",
    "run_refresh",
    "run_english_refresh",
    "fetch_counts",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
