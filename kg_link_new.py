#!/usr/bin/env python3
"""새로 들어온 지적을 지식그래프에 자동 연결한다(일 1회, 멱등).

1) RPC `grm_link_new_findings(p_days)`(108): 최근 지적의 fei·조항 엣지를 DB 안에서 채운다.
   — 백필과 같은 SQL 한 벌(`*_since`)이라 규칙이 어긋나지 않는다.
2) 용어 엣지: 한국어 본문이 있는 최근 지적을 읽어 `kg_edges.build_term_edges`(카드/문서 용어 링크와 같은
   엔진, 백필과 같은 코드)로 계산하고, 이미 저장된 것을 뺀 **빠진 연결만** `finding_term` 에 넣는다.
   한 실행의 쓰기 한도(grm_cli.BULK_RUN_MAX)를 넘으면 오래된 지적부터 한도까지만 쓰고 나머지는 다음 실행이
   이어받는다(정상 이월). 기존 행은 고치거나 지우지 않는다. `--term-plan` 은 건수만 세고 쓰지 않는다.

2.5) FDA 483 표준 관찰문 조항(177, kg_fda_std_clause.py): FDA 공식 표준 관찰문과 글자 대조해 조항을 잇는다.
   게이트(같은 실사 공식 인용과 일치율)가 기준 미만이면 적재하지 않고 실행을 실패로 끝낸다(나머지 단계는 돈다).

3) 유사 지적 엣지(114): RPC `grm_link_finding_similar` 를 대기열이 빌 때까지(또는 시간 예산까지) 반복 호출한다.
   한 번에 p_limit 건만 계산하므로 호출마다 짧다. 본문이 바뀐 지적·30일 넘은 계산은 다시 잡힌다.

`--only-product` 는 제품군 단계만 돈다(RPC 가 긴 창에서 타임아웃 나는 과거분 백필용).
RPC/표가 아직 없으면(108·107 적용 전) 그 단계만 건너뛰고 0 으로 끝난다. 수집 경로는 건드리지 않는다.
서비스 키는 로그·예외 메시지에 넣지 않는다(예외 타입명·HTTP status 만).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

import kg_edges
import kg_fda_std_clause
import kg_hc_clause
import kg_product
from grm_cli import BulkWriteRun, normalize_supabase_url, resolve_supabase_service_credentials

ROOT = Path(__file__).resolve().parent
PAGE = 1000
BATCH = 500


def _headers(key: str, **extra: str) -> dict[str, str]:
    return {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json", **extra}


def _call(fn):
    try:
        return fn()
    except requests.RequestException as exc:
        raise RuntimeError(f"요청 실패: {type(exc).__name__}") from None


def link_db(base: str, key: str, days: int, timeout: float = 120.0) -> dict[str, Any] | None:
    """fei·조항 단계. 108 미적용이면 None."""
    resp = _call(lambda: requests.post(f"{base}/rest/v1/rpc/grm_link_new_findings", headers=_headers(key),
                                       json={"p_days": days}, timeout=timeout))
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise RuntimeError(f"grm_link_new_findings HTTP {resp.status_code}")
    return resp.json()


def link_text_clauses(base: str, key: str, days: int, timeout: float = 120.0) -> int | None:
    """본문 직접 인용 조항(113, kg_clause_text.py 와 같은 규칙). 113 미적용이면 None."""
    since = (datetime.now(timezone.utc) - timedelta(days=max(days, 1))).strftime("%Y-%m-%dT%H:%M:%SZ")
    resp = _call(lambda: requests.post(f"{base}/rest/v1/rpc/grm_backfill_finding_clause_text_since",
                                       headers=_headers(key), json={"p_since": since}, timeout=timeout))
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise RuntimeError(f"grm_backfill_finding_clause_text_since HTTP {resp.status_code}")
    return int(resp.json())


RETRY_WAIT_S = 25.0  # 최소 배치에서도 5xx 일 때 다시 시도하기 전 대기(pg_cron 캐시 갱신 ~20초 회피)
# 연속 5xx 재시도 횟수. 5회 × (25초 대기 + ~8초 타임아웃) ≈ 2분 45초 — 다른 워크플로의 무거운 읽기(~2분)가
# 겹쳐도 버틴다(12-10 09:55Z: 483 상세 stale 감시와 겹쳐 3회 재시도 75초 안에 못 벗어나 실행 실패).
RETRY_5XX = 5


def link_similar(base: str, key: str, days: int, *, limit: int = 20, budget_s: float = 240.0,
                 stale_days: int | None = 30, timeout: float = 60.0) -> dict[str, Any] | None:
    """유사 지적 엣지(114). 대기열이 빌 때까지 또는 budget_s 초까지 반복. 114 미적용이면 None.

    호출이 실패하면(타임아웃 등) 배치를 절반으로 줄여 다시 시도하고, 5건에서도 실패하면 예외.

    [12-15] **한 번도 계산하지 않은 지적은 나이와 무관하게** 대기열에 넣는다(p_since='-infinity').
    전에는 p_since=최근 `days` 일이라, 실행이 실패한 날(11-27~12-03 7일 연속)이나 번역이 늦게 채워진
    지적은 창을 벗어나는 순간 영영 계산되지 않았다(12-15 실측 922건 — 483 655·경고서한 267).
    RPC 는 미계산(computed_at null)을 먼저 잡으므로 낡은 재계산(p_stale_days)보다 앞선다. `days` 는 호환용.
    """
    since = "-infinity"
    total: dict[str, Any] = {"calls": 0, "processed": 0, "edges": 0, "pending": None}
    t0 = time.monotonic()
    retries_left = RETRY_5XX
    while True:
        payload: dict[str, Any] = {"p_since": since, "p_limit": limit}
        if stale_days is not None:
            payload["p_stale_days"] = stale_days
        resp = _call(lambda: requests.post(f"{base}/rest/v1/rpc/grm_link_finding_similar",
                                           headers=_headers(key), json=payload, timeout=timeout))
        if resp.status_code == 404 and total["calls"] == 0:
            return None
        if resp.status_code != 200:
            if limit > 5:
                limit = max(5, limit // 2)
                continue
            # 5건에서도 실패 = 같은 시각 pg_cron 캐시 갱신(:02·:03, 각 ~20초)과 겹친 일시 타임아웃인 경우가 많다.
            # 곧바로 실패로 끝내지 말고 잠시 기다렸다가 몇 번 더 시도한다(12-03 21:05Z 3회 연속 500 → 실행 통째 실패).
            if resp.status_code >= 500 and retries_left > 0:
                retries_left -= 1
                time.sleep(RETRY_WAIT_S)
                continue
            raise RuntimeError(f"grm_link_finding_similar HTTP {resp.status_code}")
        data = resp.json()
        # 재시도 횟수는 '연속' 실패 기준 — 성공하면 다시 채운다. 실행 전체 누적으로 세면 6분 동안
        # 수십 번 부르는 사이 띄엄띄엄 난 타임아웃 3번에 실행이 통째로 실패했다(12-07 02:51Z 등 6회 중 2회).
        retries_left = RETRY_5XX
        total["calls"] += 1
        total["processed"] += int(data.get("processed", 0))
        total["edges"] += int(data.get("edges", 0))
        total["pending"] = int(data.get("pending", 0))
        if total["pending"] == 0 or int(data.get("processed", 0)) == 0 or time.monotonic() - t0 > budget_s:
            return total


# [12-15] 용어·제품군 단계의 창(일). 일일 연결의 `--days`(7) 와 따로 둔다 — 한국어 본문은 수집 뒤
# 며칠~몇 주 있다가 번역으로 채워지는데(12-07 주 경고서한 159건 중 번역 30건), 7일 창은 그 전에 닫혀
# 번역된 지적이 용어 엣지를 영영 못 받았다(11월 유입 한국어 본문 2,000건 중 1,282건 용어 0 — 7~8월 37%).
# 용어 쓰기는 ignore-duplicates 라 넓게 다시 훑어도 멱등이고, 45일치 본문 읽기는 2~3천 행이다.
TEXT_WINDOW_DAYS = 45


def fetch_recent_texts(base: str, key: str, since_iso: str, timeout: float = 120.0) -> list[dict[str, str]]:
    """창 안에 들어온, 한국어 본문이 있는 지적 [{finding_id, ingested_at, text_ko, text_orig(영문 원문)}]."""
    rows: list[dict[str, str]] = []
    offset = 0
    while True:
        resp = _call(lambda: requests.get(
            f"{base}/rest/v1/findings", headers=_headers(key, Range=f"{offset}-{offset + PAGE - 1}"), timeout=timeout,
            params={"select": "finding_id,ingested_at,finding_text_ko,finding_text", "ingested_at": f"gte.{since_iso}",
                    "finding_text_ko": "neq.", "order": "finding_id.asc"}))
        if resp.status_code not in (200, 206):
            raise RuntimeError(f"findings HTTP {resp.status_code}")
        page = resp.json()
        rows.extend({"finding_id": r["finding_id"], "ingested_at": r.get("ingested_at") or "",
                     "text_ko": r["finding_text_ko"],
                     "text_orig": r.get("finding_text") or ""} for r in page)
        if len(page) < PAGE:
            return rows
        offset += PAGE


TERM_ID_CHUNK = 100  # finding_id in.(...) 한 번에 묻는 지적 수(URL 길이)
TERM_READ_RETRY = 3  # 읽기 요청 하나의 5xx 재시도 횟수 — 한 실행에 20번 넘게 읽어 일시 502 하나에 멈추기 쉽다
TERM_READ_WAIT_S = 10.0


def fetch_term_edges(base: str, key: str, finding_ids: list[str],
                     timeout: float = 120.0) -> dict[tuple[str, str], tuple[str, float]] | None:
    """이미 저장된 용어 엣지 {(finding_id, term_id): (surface, confidence)}. 표 미적용(404)이면 None."""
    out: dict[tuple[str, str], tuple[str, float]] = {}
    for i in range(0, len(finding_ids), TERM_ID_CHUNK):
        ids = ",".join(f'"{f}"' for f in finding_ids[i:i + TERM_ID_CHUNK])
        offset = 0
        retries_left = TERM_READ_RETRY
        while True:
            resp = _call(lambda: requests.get(
                f"{base}/rest/v1/finding_term", headers=_headers(key, Range=f"{offset}-{offset + PAGE - 1}"),
                timeout=timeout, params={"select": "finding_id,term_id,surface,confidence",
                                         "finding_id": f"in.({ids})", "order": "finding_id.asc,term_id.asc"}))
            if resp.status_code == 404:
                return None
            if resp.status_code >= 500 and retries_left > 0:
                retries_left -= 1
                time.sleep(TERM_READ_WAIT_S)
                continue
            if resp.status_code not in (200, 206):
                raise RuntimeError(f"finding_term 읽기 HTTP {resp.status_code}")
            retries_left = TERM_READ_RETRY
            page = resp.json()
            for r in page:
                out[(r["finding_id"], r["term_id"])] = (r["surface"], float(r["confidence"]))
            if len(page) < PAGE:
                break
            offset += PAGE
    return out


def plan_term_edges(rows: list[dict[str, str]], edges: list[dict[str, Any]],
                    existing: dict[tuple[str, str], tuple[str, float]]) -> dict[str, Any]:
    """계산한 엣지와 저장된 엣지의 차이. 쓰는 것은 `missing` 뿐이고 changed·stale 은 세기만 한다.

    missing 은 (적재 시각, finding_id, term_id) 순 — 창(45일)을 곧 벗어날 오래된 지적부터 채운다.
    """
    ingested = {r["finding_id"]: r.get("ingested_at") or "" for r in rows}
    wanted = {(e["finding_id"], e["term_id"]): e for e in edges}
    missing = [e for k, e in wanted.items() if k not in existing]
    missing.sort(key=lambda e: (ingested.get(e["finding_id"], ""), e["finding_id"], e["term_id"]))
    changed = sum(1 for k, e in wanted.items()
                  if k in existing and existing[k] != (e["surface"], float(e["confidence"])))
    return {"missing": missing, "same": len(wanted) - len(missing) - changed, "changed": changed,
            "stale": sum(1 for k in existing if k not in wanted)}


def link_terms(base: str, key: str, since_iso: str, terms: list[dict], *,
               bulk: BulkWriteRun, plan_only: bool = False) -> dict[str, int] | None:
    """용어 단계: 빠진 엣지만 남은 쓰기 예산만큼 넣고 나머지는 이월한다. 107 미적용이면 None.

    다음 실행은 저장된 것을 빼고 다시 계산하므로 이월 상태를 따로 저장하지 않는다.
    한 건도 못 쓰면서 남은 것이 있으면 이월이 아니라 멈춤이므로 예외.
    """
    rows = fetch_recent_texts(base, key, since_iso)
    edges, _stats = compute_edges(rows, terms)
    existing = fetch_term_edges(base, key, [r["finding_id"] for r in rows])
    if existing is None:
        return None
    plan = plan_term_edges(rows, edges, existing)
    missing = plan.pop("missing")
    out = {"findings": len(rows), "edges": len(edges), **plan, "missing": len(missing), "sent": 0,
           "pending": len(missing)}
    if plan_only:
        return out
    batch = missing[:bulk.remaining]
    if missing and not batch:
        raise RuntimeError(f"쓰기 예산이 남지 않아 용어 연결 {len(missing)}건이 한 건도 진행되지 못함")
    sent = write_term_edges(base, key, batch, bulk=bulk)
    if sent is None:
        return None
    out["sent"] = sent
    out["pending"] = len(missing) - sent
    return out


def _term_line(r: dict[str, int] | None, days: int) -> str:
    if r is None:
        return "SKIP(107 미적용)"
    return (f"지적 {r['findings']:,}건 스캔(최근 {days}일) · 엣지 {r['edges']:,} · 이미 있음 {r['same']:,} · "
            f"빠짐 {r['missing']:,} · 표면형 변경(안 고침) {r['changed']:,} · 계산에 없음(안 지움) {r['stale']:,} · "
            f"전송 {r['sent']:,} · 남음 {r['pending']:,}" + ("(다음 실행이 이어받음)" if r["pending"] else ""))


def write_term_edges(base: str, key: str, edges: list[dict[str, Any]], timeout: float = 120.0,
                *, bulk: BulkWriteRun | None = None) -> int | None:
    """finding_term 에 멱등 삽입. 표 미적용(404)이면 None."""
    sent = 0

    def send(batch, _offset):
        nonlocal sent
        chunk = [{"finding_id": e["finding_id"], "term_id": e["term_id"], "surface": e["surface"],
                  "confidence": e["confidence"]} for e in batch]
        resp = _call(lambda: requests.post(
            f"{base}/rest/v1/finding_term",
            headers=_headers(key, Prefer="resolution=ignore-duplicates,return=minimal"),
            params={"on_conflict": "finding_id,term_id"}, json=chunk, timeout=timeout))
        if resp.status_code == 404:
            raise requests.HTTPError(response=resp)
        if resp.status_code not in (200, 201, 204):
            raise RuntimeError(f"finding_term HTTP {resp.status_code}")
        sent += len(chunk)
    try:
        (bulk or BulkWriteRun()).write(edges, send, batch_size=BATCH)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            return None
        raise
    return sent


def compute_edges(rows: list[dict[str, str]], terms: list[dict]) -> tuple[list[dict], dict]:
    """백필(kg_edges terms CLI)과 같은 함수 — 입력만 최근 지적이다."""
    return kg_edges.build_term_edges([{"findings": rows}], terms)


def link_gmp_cert(base: str, key: str, timeout: float = 120.0) -> dict[str, Any] | None:
    """식약처 GMP 적합판정서 ↔ 업체 연결(142·143). 새 지적으로 업체가 생기면 다음 날 이어진다.
    미적용(404)이면 None."""
    resp = _call(lambda: requests.post(f"{base}/rest/v1/rpc/grm_link_mfds_gmp_cert", headers=_headers(key),
                                       json={}, timeout=timeout))
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise RuntimeError(f"grm_link_mfds_gmp_cert HTTP {resp.status_code}")
    return resp.json()


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=7, help="이 창 안에 들어온 지적을 (재)연결한다")
    ap.add_argument("--supabase-url", default=None)
    ap.add_argument("--service-role-key", default=None)
    ap.add_argument("--dry-run", action="store_true", help="네트워크 0")
    ap.add_argument("--skip-rpc", action="store_true",
                    help="DB RPC 단계(fei·조항·본문 조항)만 건너뛰고 용어+제품군은 돈다 — RPC 가 타임아웃 나는 긴 창 백필용")
    ap.add_argument("--only-product", action="store_true",
                    help="RPC(fei·조항·본문 조항)·용어 단계를 건너뛰고 제품군(111) 엣지만 채운다 — 긴 창 백필용")
    ap.add_argument("--only-similar", action="store_true",
                    help="유사 지적 엣지(114)만 채운다 — 긴 창 백필용(--days 5000, 시간 예산 --similar-budget)")
    ap.add_argument("--skip-std-clause", action="store_true", help="483 표준 관찰문 조항 단계를 건너뛴다")
    ap.add_argument("--only-std-clause", action="store_true", help="483 표준 관찰문 조항 단계만 돈다(--days 5000 으로 백필)")
    ap.add_argument("--std-clause-dry-run", action="store_true",
                    help="483 표준 관찰문 조항 단계를 쓰지 않고 연결 예정 수·게이트 결과만 출력(RPC 읽기 호출은 한다)")
    ap.add_argument("--skip-similar", action="store_true", help="유사 지적 엣지 단계를 건너뛴다")
    ap.add_argument("--similar-budget", type=float, default=240.0, help="유사 지적 단계 시간 예산(초)")
    ap.add_argument("--text-days", type=int, default=TEXT_WINDOW_DAYS,
                    help="용어·제품군 단계 창(일). 번역이 늦게 채워져도 잡히도록 --days 보다 넓다(최소 --days)")
    ap.add_argument("--term-plan", action="store_true",
                    help="용어 단계의 추가·변경·잔존 건수만 읽어서 출력하고 끝낸다(쓰기 없음)")
    ap.add_argument("--glossary", default=str(ROOT / "web" / "data" / "glossary.json"))
    a = ap.parse_args(argv)
    if a.dry_run:
        print(f"[kg-link] dry-run · days={a.days} · 네트워크 0")
        return 0
    creds = resolve_supabase_service_credentials(a)
    if creds is None:
        print("[kg-link] SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 미설정", file=sys.stderr)
        return 2
    base = normalize_supabase_url(creds[0])
    if base is None:
        print("[kg-link] SUPABASE_URL 형식 오류", file=sys.stderr)
        return 2
    key = creds[1]
    since = (datetime.now(timezone.utc) - timedelta(days=a.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    text_since = (datetime.now(timezone.utc) - timedelta(days=max(a.days, a.text_days))).strftime("%Y-%m-%dT%H:%M:%SZ")
    bulk = BulkWriteRun()
    std_failed = False
    # [12-15] 한 단계의 실패가 뒤 단계를 막지 않게 한다. 11-27~12-03 은 첫 RPC(grm_link_new_findings)의
    # HTTP 500 하나로 용어·제품군·유사 단계가 7일 내리 통째로 건너뛰어졌다. 실패는 모아 두었다가 끝에 1 로 알린다.
    failed: list[str] = []
    text_days = max(a.days, a.text_days)
    try:
        if a.term_plan:
            terms = json.loads(Path(a.glossary).read_text(encoding="utf-8"))
            print("[kg-link] 용어 계획(쓰기 없음): "
                  + _term_line(link_terms(base, key, text_since, terms, bulk=bulk, plan_only=True), text_days))
            return 0
        if a.only_std_clause:
            text, _ = kg_fda_std_clause.run(base, key, since, apply=not a.std_clause_dry_run)
            print("[kg-link] 483 표준 관찰문 조항(only): " + text)
            return 0
        if a.only_similar:
            r = link_similar(base, key, a.days, budget_s=a.similar_budget)
            print("[kg-link] 유사 지적(only): " + (json.dumps(r, ensure_ascii=False) if r is not None else "SKIP(114 미적용)"))
            return 0
        if a.only_product:
            n_prod, sent_prod = kg_product.link_recent(base, key, text_since, bulk=bulk)
            print(f"[kg-link] 제품군(only): 엣지 {n_prod:,} · "
                  + (f"전송 {sent_prod:,}" if sent_prod is not None else "SKIP(111 미적용)"))
            return 0
        if a.skip_rpc:
            # DB 안에서 도는 RPC 두 단계(fei·조항, 본문 조항)를 모두 건너뛴다. 용어·제품군은 파이썬 쪽이라 돈다.
            print("[kg-link] fei·조항: SKIP(--skip-rpc)")
            print("[kg-link] 본문 조항: SKIP(--skip-rpc)")
        else:
            try:
                db = link_db(base, key, a.days)
                print("[kg-link] fei·조항: " + (json.dumps(db, ensure_ascii=False) if db is not None else "SKIP(108 미적용)"))
            except RuntimeError as exc:
                failed.append(f"fei·조항: {exc}")
                print(f"[kg-link] fei·조항 실패(다음 단계는 계속): {exc}", file=sys.stderr)
            try:
                n_text = link_text_clauses(base, key, a.days)
                print("[kg-link] 본문 조항: " + (f"신규 {n_text:,}" if n_text is not None else "SKIP(113 미적용)"))
            except RuntimeError as exc:
                failed.append(f"본문 조항: {exc}")
                print(f"[kg-link] 본문 조항 실패(다음 단계는 계속): {exc}", file=sys.stderr)
            try:
                g = link_gmp_cert(base, key)
                print("[kg-link] GMP 적합판정 연결: "
                      + (json.dumps({k: g.get(k) for k in ("linked_rows", "linked_firms", "unlinked_rows")},
                                    ensure_ascii=False) if g is not None else "SKIP(142 미적용)"))
            except RuntimeError as exc:  # 부가 단계 — 지적 연결을 실패시키지 않는다
                print(f"[kg-link] GMP 적합판정 연결 건너뜀: {exc}", file=sys.stderr)
        if not a.skip_std_clause and not a.skip_rpc:
            try:
                text, _ = kg_fda_std_clause.run(base, key, since, apply=not a.std_clause_dry_run)
                print("[kg-link] 483 표준 관찰문 조항: " + text)
            except kg_fda_std_clause.GateFailed as exc:  # 적재하지 않았다 — 알리되 나머지 단계는 돈다
                std_failed = True
                print(f"[kg-link] 483 표준 관찰문 조항 실패: {exc}", file=sys.stderr)
            except RuntimeError as exc:  # 부가 단계 — RPC 오류는 지적 연결을 실패시키지 않는다
                print(f"[kg-link] 483 표준 관찰문 조항 건너뜀: {exc}", file=sys.stderr)
        if os.environ.get("GRM_KG_HC_CLAUSE") == "1":  # 기본 꺼짐 — 캐나다 C.02.xxx 조항 연결(원문 regulation 필드)
            try:
                st, n_hc = kg_hc_clause.link_recent(base, key, since, bulk=bulk)
                print(f"[kg-link] 캐나다 조항: {json.dumps(st, ensure_ascii=False)} · "
                      + (f"전송 {n_hc:,}" if n_hc is not None else "SKIP(finding_clause 없음)"))
            except RuntimeError as exc:  # 부가 단계 — 지적 연결을 실패시키지 않는다
                print(f"[kg-link] 캐나다 조항 건너뜀: {exc}", file=sys.stderr)
        # 제품군이 용어보다 먼저다 — 쓰기 예산(bulk)을 함께 쓰는데 용어는 남은 예산을 끝까지 쓴다.
        # 순서를 바꾸면 용어가 밀린 날마다 제품군이 예산 0 으로 실패한다.
        try:
            n_prod, sent_prod = kg_product.link_recent(base, key, text_since, bulk=bulk)
            print(f"[kg-link] 제품군: 엣지 {n_prod:,} · "
                  + (f"전송 {sent_prod:,}" if sent_prod is not None else "SKIP(111 미적용)"))
        except RuntimeError as exc:
            failed.append(f"제품군: {exc}")
            print(f"[kg-link] 제품군 실패(다음 단계는 계속): {exc}", file=sys.stderr)
        try:
            terms = json.loads(Path(a.glossary).read_text(encoding="utf-8"))
            print("[kg-link] 용어: " + _term_line(link_terms(base, key, text_since, terms, bulk=bulk), text_days))
        except (RuntimeError, OSError, ValueError) as exc:
            failed.append(f"용어: {exc}")
            print(f"[kg-link] 용어 실패(다음 단계는 계속): {exc}", file=sys.stderr)
        if not a.skip_similar:
            r = link_similar(base, key, a.days, budget_s=a.similar_budget)
            print("[kg-link] 유사 지적: " + (json.dumps(r, ensure_ascii=False) if r is not None else "SKIP(114 미적용)"))
    except (RuntimeError, OSError, ValueError) as exc:
        failed.append(str(exc))
    if failed:
        for msg in failed:
            print(f"[kg-link] 실패: {msg}", file=sys.stderr)
        return 1
    return 1 if std_failed else 0


if __name__ == "__main__":
    sys.exit(main())
