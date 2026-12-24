#!/usr/bin/env python3
"""FDA 483 전문(fda483_body_full) 소급 — 정본 raw_signals 에 전문 없이 굳은 최근 483 을 채운다.

배경(2026-11-12 재생 대조, `GRM_재생대조_결과_2026-11-12.md`):
  과거분 백필(collect_fda_backfill --auto)이 새 483 을 전문 없이 먼저 raw_signals 에 넣었고,
  몇 시간 뒤 일일 수집이 가져온 전문 판은 document_id dedup 으로 버려졌다(#1590 이 앞으로를 막음).
  그래서 DB 로 handoff 를 만들면 심층분석 입력이 빠진다(10-26 호 70장·11-02 호 17장·11-09 호 13장).
  11-12 조회: 게시 06-01 이후·범위 안·전문 없음 281행(관찰사항은 있는데 전문만 없음 270).

PDF recovery uses the same observation parser as the daily collector.

쓰기(--apply 일 때만):
  새 판 = **지금 DB raw 그대로 + `fda483_body_full` 키 하나 추가**. 다른 키(관찰사항·실사관 등)는
  덮지 않는다. 원문 갱신 함수 `raw_signal_apply_version`(148, `raw_versioning.apply_version`)으로만 쓴다
  — change_kind='repair', expected = 읽을 때의 raw_sha256. 그사이 바뀌었으면 'conflict' 로 건너뛴다.
  row_json 은 그대로다. findings 는 바뀌지 않는다(관찰사항 불변) — 심층분석 대상만 늘어난다.

대상에서 빼는 것: 이미 전문 있음 · 483 범위 밖(`fda483_text_status=out-of-scope`, 또는 칸 대조와 같은 판정 함수로
본 시설·관찰) · 수집 제외 장부(`intake_exclusion`)에 있는 문서 · 이미 한 번 읽어 관찰이 안 나온 문서(`fda483_body_check`).
이름으로 지목하면(--doc-ids) 뒤의 두 판정(시설·관찰, 읽어 본 기록)은 건너뛰고 다시 읽는다. 옛 상한(20만 자)에서 잘린
전문도 지목했을 때만 온전한 판으로 바꾼다.

[2026-12-23] --limit 은 **대상을 고른 뒤** 자른다. 종전엔 고르기 전에 앞줄을 잘라, 범위 밖·판독 실패 행이 앞을 다 차지하면
새로 시도하는 문서가 0건이 됐다(12-02 마지막 회차 limit 25 = 범위 밖 18 + 판독 실패 7). 572건이 그 뒤에 한 번도 시도되지 않은 채
'읽기 불가'처럼 남아 있었다.

Dry-run counts eligible rows. Use --probe-pdf to inspect PDFs without writing.
환경변수: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY (값은 로그에 남기지 않는다).
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import findings_supabase_append as fsa
import findings_supabase_backfill as fsb
import raw_versioning as rv
import backfill_483_inspectors_from_body as inspectors_from_body
from grm_common import FDA_BOT_BLOCK, SOURCE_FDA_483, body_shrunk, log
from grm_http_policy import FDA_BACKFILL_DELAY_SECONDS
from grm_taxonomy import is_out_of_scope_483

BODY_KEY = "fda483_body_full"
INSPECTORS_KEY = "fda483_inspectors"
OUT_OF_SCOPE = "out-of-scope"
# 원본을 읽었지만 관찰이 안 나온 기록. {"result": "no-observations", "at": 날짜, "method": "auto"} — 같은 PDF 를 매 회차
# 다시 받지 않게 할 뿐, '읽기 불가 확정'은 아니다(칸 대조는 계속 결손으로 센다). 확정은 사람 판독만 한다
# (apply_483_human_verdicts --body-json → method=human-pdf-image).
BODY_CHECK_KEY = "fda483_body_check"
LEGACY_BODY_CAP = 200_000      # 2026-12-23 전 저장 상한 — 이 길이로 딱 끝난 전문은 잘린 판이다
SELECT_COLUMNS = "raw_signal_id,document_id,published_date,raw_json,row_json,raw_sha256"
CHANGED_BY = "backfill_483_body_full"
_PDF_DELAY_S = float(FDA_BACKFILL_DELAY_SECONDS)


@dataclass
class Report:
    mode: str = "dry-run"
    since: str = ""
    scanned: int = 0
    skipped_out_of_scope: int = 0
    skipped_ledger: int = 0
    skipped_scope_rule: int = 0      # 표식은 없지만 시설·관찰이 범위 밖(칸 대조와 같은 판정)
    skipped_checked: int = 0         # 이미 읽어 관찰이 안 나온 문서
    targets: int = 0
    deferred: int = 0                # limit 때문에 다음 회차로 넘긴 대상 수
    checks_recorded: int = 0         # '읽었지만 관찰 없음' 기록을 새로 남긴 행
    via_pdf: int = 0
    pdf_no_observations: int = 0     # 받았지만 관찰사항이 파싱되지 않음 → 일일 규칙상 전문 아님
    pdf_failed: int = 0
    ocr_incomplete: int = 0          # 이번 회차에 끝까지 못 읽음(예산·엔진·시간) → 다음 회차에 다시
    pdf_not_probed: int = 0          # dry-run 에서 PDF 를 받지 않은 수
    shrunk: int = 0                  # 기존 전문보다 짧아 건너뛴 행
    applied: int = 0
    inspectors_added: int = 0        # 전문과 함께 실사관(fda483_inspectors)도 새로 채운 행
    needs_eye: list[dict[str, Any]] = field(default_factory=list)   # 채우지 않고 사람이 원문을 볼 이름(문서·이름·전문 속 횟수·사유)
    unchanged: int = 0
    conflict: int = 0
    fda_bot_block: bool = False      # FDA 차단 감지 → 이후 FDA 요청 없이 즉시 멈춤
    aborted_remaining: int = 0       # 차단으로 시도하지 못한 대상 수
    pdf_delay_s: float = 0.0
    errors: list[str] = field(default_factory=list)
    examples: dict[str, list[str]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)   # 행별 결과(문서·결과·옛→새 전문 길이)
    in_progress: str = ""            # 지금 PDF 를 읽는 중인 문서 — 실행이 중간에 끊기면 이 칸이 멈춘 문서를 가리킨다
    doc_timeout_s: float = 0.0       # 문서 하나에 허용한 시간(초)
    skipped_docs: list[dict[str, str]] = field(default_factory=list)   # 시간·메모리 상한을 넘어 건너뛴 문서와 까닭

    def row(self, doc: str, outcome: str, old_chars: int = 0, new_chars: int = 0, via: str = "") -> None:
        self.rows.append({"document_id": doc, "outcome": outcome, "old_chars": old_chars,
                          "new_chars": new_chars, "via": via})

    def note(self, key: str, doc_id: str) -> None:
        bucket = self.examples.setdefault(key, [])
        if len(bucket) < 5:
            bucket.append(doc_id)


def _loads(text: Any) -> dict[str, Any]:
    if isinstance(text, dict):
        return text
    try:
        value = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# ── 대상 ─────────────────────────────────────────────────────────────────────

def fetch_candidates(base_url: str, service_key: str, since: str,
                     doc_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """doc_ids 가 있으면 그 문서만 본다(게시일 하한 무시) — 완전성 점검 목록처럼 정해진 행만 다시 돌릴 때."""
    params = {"source": f"eq.{SOURCE_FDA_483}"}
    if doc_ids:
        # 전문이 있는 행도 읽는다 — 옛 상한에서 잘린 판을 고치려면 봐야 한다(온전한 판은 select_targets 가 뺀다).
        params["document_id"] = "in.(" + ",".join(doc_ids) + ")"
    else:
        params["raw_json"] = f"not.like.*{BODY_KEY}*"
        params["published_date"] = f"gte.{since}"
    return fsb._fetch_all_pages(
        base_url, service_key, "raw_signals", select=SELECT_COLUMNS, page_size=200,
        order="raw_signal_id.asc", extra_params=params)


_DOC_ID_RE = re.compile(r"^fda483-[0-9]+$")


def parse_doc_ids(value: str) -> list[str]:
    """쉼표·공백 구분 목록 → document_id 목록. 숫자만 주면 `fda483-` 를 붙인다. 형식이 틀리면 ValueError."""
    out: list[str] = []
    for token in re.split(r"[\s,]+", value or ""):
        if not token:
            continue
        doc = token if token.startswith("fda483-") else f"fda483-{token}"
        if not _DOC_ID_RE.match(doc):
            raise ValueError(f"document_id 형식이 아니다: {token!r}")
        if doc not in out:
            out.append(doc)
    return out


def fetch_ledger_ids(base_url: str, service_key: str) -> set[str]:
    rows = fsb._fetch_all_pages(
        base_url, service_key, "intake_exclusion", select="document_id", page_size=1000,
        order="document_id.asc", extra_params={"source": f"eq.{SOURCE_FDA_483}"})
    return {str(r.get("document_id") or "") for r in rows} - {""}


def is_capped_body(body: Any) -> bool:
    return isinstance(body, str) and len(body) == LEGACY_BODY_CAP


def out_of_scope_by_rule(raw: dict[str, Any]) -> bool:
    """칸 대조(field_contract)가 쓰는 것과 같은 판정 — 저장된 시설 유형·관찰로 범위 밖인가."""
    obs = " ".join(f"{o.get('deficiency', '')} {o.get('detail', '')}"
                   for o in raw.get("fda_483_observations") or [] if isinstance(o, dict))
    return is_out_of_scope_483(str(raw.get("establishment_type") or ""), obs)


def select_targets(rows: list[dict[str, Any]], ledger: set[str], rep: Report,
                   named: bool = False) -> list[dict[str, Any]]:
    """전문 없음 ∧ 범위 안 ∧ 제외 장부 밖. (서버 like 필터가 놓친 행도 여기서 다시 거른다.)"""
    out = []
    for row in rows:
        rep.scanned += 1
        raw = _loads(row.get("raw_json"))
        if raw.get(BODY_KEY) and not (named and is_capped_body(raw[BODY_KEY])):
            continue
        doc = str(row.get("document_id") or "")
        if str(raw.get("fda483_text_status") or "") == OUT_OF_SCOPE:
            rep.skipped_out_of_scope += 1
            rep.row(doc, "skipped_out_of_scope")
            continue
        if doc in ledger:
            rep.skipped_ledger += 1
            rep.row(doc, "skipped_ledger")
            continue
        if not named and out_of_scope_by_rule(raw):
            rep.skipped_scope_rule += 1
            rep.row(doc, "skipped_scope_rule")
            continue
        if not named and raw.get(BODY_CHECK_KEY):
            rep.skipped_checked += 1
            rep.row(doc, "skipped_checked")
            continue
        out.append(row)
    rep.targets = len(out)
    return out


# ── 전문 얻기 ────────────────────────────────────────────────────────────────

UNREAD = "ocr-incomplete"      # 덜 읽음 — 기록 없이 다음 회차 대상으로 남긴다


DOC_TIMEOUT_S = float(os.environ.get("GRM_BF483_DOC_TIMEOUT_S") or 600)   # 문서 하나(내려받기·OCR 포함)에 허용하는 시간
DOC_MEM_MB = int(os.environ.get("GRM_BF483_DOC_MEM_MB") or 4096)            # 문서 하나를 읽는 프로세스의 메모리 상한(MB)
DOC_TIMEOUT_STATUS, DOC_MEMORY_STATUS, DOC_CRASH_STATUS = "doc-timeout", "doc-memory", "doc-crash"


def _pdf_worker(conn: Any, raw: dict[str, Any], doc_id: str, mem_mb: int, budget_left: int = -1) -> None:
    """자식 프로세스 본체 — 메모리 상한을 걸고 한 문서만 읽어 (전문, 상태, 쓴 OCR 쪽 수) 를 돌려준다."""
    try:
        try:
            os.setsid()     # 자식과 그 아래 tesseract 를 한 프로세스 그룹으로 묶어, 시간 초과 때 통째로 죽인다
        except (AttributeError, OSError):
            pass
        try:
            import resource
            limit = int(mem_mb) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))   # 리눅스 러너에서만 — 윈도에는 모듈이 없다
        except (ImportError, ValueError, OSError):
            pass
        import collect_fda_483 as fda483
        if budget_left >= 0:
            fda483._OCR_BUDGET["remaining"] = int(budget_left)     # 부모가 남긴 쪽 예산만 쓴다
        body, status = body_from_pdf(raw, doc_id)
        conn.send(("ok", body, status, int(fda483._OCR_BUDGET.get("used", 0))))
    except MemoryError:
        conn.send(("memory", "", DOC_MEMORY_STATUS, 0))
    except Exception as exc:  # noqa: BLE001
        conn.send(("error", "", f"pdf-worker-fail:{type(exc).__name__}", 0))
    finally:
        conn.close()


def measure_group_rss_mb(pgid: int) -> float:
    """프로세스 그룹(자식 + 그 아래 tesseract)의 RSS 합계(MB). /proc 이 없으면(윈도 등) 0 — 감시하지 않는다."""
    try:
        page = os.sysconf("SC_PAGE_SIZE")
        names = os.listdir("/proc")
    except (AttributeError, ValueError, OSError):
        return 0.0
    total = 0
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as fh:
                rest = fh.read().rsplit(b")", 1)[1].split()      # comm 에 공백·괄호가 있어도 마지막 ')' 뒤로 자른다
            if int(rest[2]) != pgid:                              # state ppid pgrp …
                continue
            with open(f"/proc/{name}/statm", "rb") as fh:
                total += int(fh.read().split()[1]) * page
        except (OSError, ValueError, IndexError):
            continue
    return total / (1024 * 1024)


def default_group_rss_mb() -> int:
    """실행기 메모리의 65%(못 읽으면 4096)."""
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return max(512, int(int(line.split()[1]) / 1024 * 0.65))
    except (OSError, ValueError, IndexError):
        pass
    return 4096


_RSS_POLL_S = 1.0


def guarded_pdf_body(raw: dict[str, Any], doc_id: str, *, timeout_s: float = DOC_TIMEOUT_S,
                     mem_mb: int = DOC_MEM_MB, worker: Callable[..., None] = _pdf_worker,
                     group_rss_mb: int = 0, rss_probe: Callable[[int], float] = measure_group_rss_mb,
                     poll_s: float = _RSS_POLL_S) -> tuple[str, str]:
    """문서 하나를 별도 프로세스에서 읽는다 — 시간·메모리 상한을 넘으면 그 문서만 (\"\", 까닭) 으로 건너뛴다.

    넘긴 문서의 글자는 하나도 저장하지 않는다(덜 읽은 글을 '완료'로 쓰지 않는다). 쪽 예산은 자식이 쓴 만큼 부모에 반영한다."""
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    import collect_fda_483 as _fda483
    proc = ctx.Process(target=worker, args=(child, raw, doc_id, mem_mb, int(_fda483._OCR_BUDGET.get("remaining", -1))),
                       daemon=True)
    proc.start()
    child.close()
    deadline = time.monotonic() + timeout_s
    try:
        while True:       # 1초마다 깨어 그룹 RSS 합계를 잰다 — 실행기 전체가 죽기 전에 그 문서만 그룹째 죽인다
            left = deadline - time.monotonic()
            if left <= 0:
                return "", DOC_TIMEOUT_STATUS
            if parent.poll(min(poll_s, left)):
                break
            if group_rss_mb and rss_probe(proc.pid) > group_rss_mb:
                return "", DOC_MEMORY_STATUS
        try:
            kind, body, status, used = parent.recv()
        except EOFError:
            proc.join(5)
            return "", f"{DOC_CRASH_STATUS}:exit{proc.exitcode}"       # 메모리 부족 종료(OOM)·신호 종료
        if used:
            import collect_fda_483 as fda483
            gained = max(0, int(used) - int(fda483._OCR_BUDGET.get("used", 0)))
            fda483._OCR_BUDGET["used"] = int(fda483._OCR_BUDGET.get("used", 0)) + gained
            fda483._OCR_BUDGET["remaining"] = max(0, int(fda483._OCR_BUDGET.get("remaining", 0)) - gained)
        return (body, status) if kind == "ok" else ("", status)
    finally:
        if proc.is_alive():
            try:
                import signal
                os.killpg(proc.pid, signal.SIGKILL)       # tesseract 같은 손자까지
            except (AttributeError, ProcessLookupError, PermissionError, OSError):
                proc.kill()
        proc.join(5)
        parent.close()


def body_from_pdf(raw: dict[str, Any], doc_id: str) -> tuple[str, str]:
    """일일 수집 deep 경로와 같은 규칙: (전문, 상태). 관찰사항이 파싱될 때만 원문 그대로를 전문으로."""
    import collect_fda_483 as fda483
    media_id = str(raw.get("media_id") or doc_id.removeprefix("fda483-"))
    text, status = fda483._fetch_fda483_pdf_text(fda483._pdf_url(media_id))
    if not text:
        return "", status or "no-text"
    hints = {"establishment_type": str(raw.get("establishment_type") or ""),
             "fei_number": str(raw.get("fei_number") or ""),
             "firm_name": str(raw.get("firm") or "")}
    unread = fda483.unread_reasons()
    if not fda483._extract_483_observations_from_text(text, hints):
        # '관찰 없음'은 다시 읽지 않게 하는 기록이다 — 끝까지 읽은 문서에만 붙인다.
        return "", f"{UNREAD}:{'+'.join(unread)}" if unread else "no-observations"
    # 관찰이 나왔어도 쪽이 빠졌으면 전문이 아니다(한 번 넣으면 다시 안 읽는다). 문서당 상한·쪽 오류는
    # 다음 회차에도 같으므로 종전대로 읽은 만큼 담는다.
    if set(unread) - {"page-cap", "page-error"}:
        return "", f"{UNREAD}:{'+'.join(unread)}"
    return text, "ok"


def check_record(row: dict[str, Any], at: str) -> dict[str, Any]:
    """'읽었지만 관찰 없음' 기록만 더한 새 판. 사람 판독 기록이 이미 있으면 부르지 않는다."""
    raw = _loads(row.get("raw_json"))
    raw[BODY_CHECK_KEY] = {"result": "no-observations", "at": at, "method": "auto"}
    raw_text, sha = rv.canonical_raw(raw)
    return {"raw_json": raw_text, "raw_sha256": sha, "row_json": str(row.get("row_json") or "")}


_NO_VET = object()    # roster 인자를 안 주면 종전 동작(점검 없이 채움) — 기존 호출·시험 보호


def new_record(row: dict[str, Any], body: str, roster: Any = _NO_VET,
               needs_eye: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], str]:
    raw = _loads(row.get("raw_json"))
    raw[BODY_KEY] = body
    raw.pop(BODY_CHECK_KEY, None)        # 전문을 얻었으니 '관찰 없음' 기록은 사실이 아니다
    # [2026-11-23] 전문을 채우면서 실사관도 같은 공통 함수로 뽑는다(R5 — 종전엔 전문만 쓰고 실사관 칸은
    # 빈 채로 남았다, 수집완전성 점검 11-22 9-3). 이미 이름이 있으면 덮지 않는다. 못 뽑으면 키를 달지 않는다.
    if not raw.get(INSPECTORS_KEY):
        import collect_fda_483 as fda483
        names = fda483._extract_483_inspectors(body)
        if roster is not _NO_VET:
            # [12-24] 전문에서 1번만 나오고 다른 문서 명단에도 없는 이름은 채우지 않는다(needs-eye 로 남김).
            names, eye = inspectors_from_body.vet_new_names(names, body, str(row.get("document_id") or ""), roster)
            if needs_eye is not None:
                needs_eye.extend(eye)
        if names:
            raw[INSPECTORS_KEY] = names
    raw_text, sha = rv.canonical_raw(raw)
    return {"raw_json": raw_text, "raw_sha256": sha, "row_json": str(row.get("row_json") or "")}, sha


# ── 실행 ─────────────────────────────────────────────────────────────────────

def run(rows: list[dict[str, Any]], ledger: set[str], *, apply: bool, probe_pdf: bool, since: str,
        pdf_body: Callable[[dict[str, Any], str], tuple[str, str]],
        applier: Callable[..., dict[str, Any]] | None,
        sleeper: Callable[[float], None] = time.sleep,
        findings_patcher: Callable[[str, list[str]], str] | None = None,
        pdf_delay_s: float = _PDF_DELAY_S, limit: int = 0, named: bool = False,
        today: str = "", roster: Any = _NO_VET,
        progress: Callable[[Report], None] | None = None, doc_timeout_s: float = 0.0,
        run_budget_s: float = 0.0, clock: Callable[[], float] = time.monotonic) -> Report:
    rep = Report(mode="apply" if apply else "dry-run", since=since, pdf_delay_s=pdf_delay_s,
                 doc_timeout_s=doc_timeout_s)
    targets = select_targets(rows, ledger, rep, named=named)
    if limit and len(targets) > limit:       # 고른 뒤에 자른다 — 건너뛸 행이 몫을 먹지 않게
        rep.deferred = len(targets) - limit
        targets = targets[:limit]
    started = clock()
    for pos, row in enumerate(targets):
        doc = str(row.get("document_id") or "")
        raw = _loads(row.get("raw_json"))
        if run_budget_s and pos and clock() - started >= run_budget_s:
            rep.aborted_remaining = len(targets) - pos      # 회차 전체 시간 상한 — 남은 문서는 다음 회차 몫(건너뛴 문서 수와 무관)
            break
        rep.in_progress = doc
        if progress is not None:
            progress(rep)                    # 한 건 끝날 때마다·시작 때마다 보고서를 남긴다(중간에 끊겨도 결과가 남는다)
        body, via = "", ""
        old_chars = len(str(raw.get(BODY_KEY) or ""))
        if not (apply or probe_pdf):
            rep.pdf_not_probed += 1
            rep.row(doc, "pdf_not_probed", old_chars)
            continue
        sleeper(pdf_delay_s)
        try:
            body, status = pdf_body(raw, doc)
        except Exception as exc:  # noqa: BLE001
            rep.pdf_failed += 1
            rep.errors.append(f"pdf({doc}):{type(exc).__name__}")
            rep.row(doc, f"pdf_failed:{type(exc).__name__}", old_chars)
            continue
        if status == FDA_BOT_BLOCK:
            rep.pdf_failed += 1
            rep.errors.append(f"pdf({doc}):{FDA_BOT_BLOCK}")
            rep.row(doc, FDA_BOT_BLOCK, old_chars)
            rep.fda_bot_block = True          # 자동 재개 판정이 읽는다(bf483_autoresume)
            rep.aborted_remaining = len(targets) - pos
            break
        if not body:
            if status == "no-observations":
                rep.pdf_no_observations += 1
                rep.note("pdf_no_observations", doc)
                rep.row(doc, "pdf_no_observations", old_chars)
                if apply and applier is not None and not raw.get(BODY_CHECK_KEY) and not old_chars:
                    at = today or datetime.now(timezone(timedelta(hours=9))).date().isoformat()
                    res = applier(raw_signal_id=str(row["raw_signal_id"]),
                                  expected_raw_sha256=str(row.get("raw_sha256") or ""),
                                  record=check_record(row, at), change_kind="repair", changed_by=CHANGED_BY,
                                  diff_summary={"added": [BODY_CHECK_KEY], "via": "pdf"})
                    status = str(res.get("status") or "error")
                    if status == "applied":
                        rep.checks_recorded += 1
                    elif status not in ("unchanged", "conflict"):
                        rep.errors.append(f"check({doc}):{res.get('error') or status}")
            elif status.startswith(UNREAD):
                rep.ocr_incomplete += 1
                rep.note(status, doc)
                rep.row(doc, status, old_chars)
            else:
                rep.pdf_failed += 1
                rep.note(f"pdf_failed:{status}", doc)
                rep.row(doc, f"pdf_failed:{status}", old_chars)
                if status.split(":")[0] in (DOC_TIMEOUT_STATUS, DOC_MEMORY_STATUS, DOC_CRASH_STATUS):
                    rep.skipped_docs.append({"document_id": doc, "reason": status})
            continue
        via = "pdf"
        rep.via_pdf += 1
        if body_shrunk(raw.get(BODY_KEY), body):
            rep.shrunk += 1
            rep.note("shrunk", doc)
            rep.row(doc, "shrunk", old_chars, len(body), via)
            continue
        if not apply:
            rep.row(doc, "would_apply", old_chars, len(body), via)
            if roster is not _NO_VET and not raw.get(INSPECTORS_KEY):   # dry-run 도 needs-eye 를 미리 보인다
                _ok, eye = inspectors_from_body.vet_new_names(
                    fda483._extract_483_inspectors(body), body, doc, roster)
                rep.needs_eye.extend(eye)
            continue
        record, _sha = new_record(row, body, roster, rep.needs_eye)
        new_names = (_loads(record["raw_json"]).get(INSPECTORS_KEY) or []) \
            if not raw.get(INSPECTORS_KEY) else []
        added = [BODY_KEY] + ([INSPECTORS_KEY] if new_names else [])
        result = applier(raw_signal_id=str(row["raw_signal_id"]),
                         expected_raw_sha256=str(row.get("raw_sha256") or ""),
                         record=record, change_kind="repair", changed_by=CHANGED_BY,
                         diff_summary={"added": added, "via": "pdf", "chars": len(body)})
        status = str(result.get("status") or "error")
        rep.row(doc, status, old_chars, len(body), via)
        if status == "applied":
            rep.applied += 1
            if new_names:
                rep.inspectors_added += 1
                if findings_patcher is not None:
                    # findings 행의 inspector_names 는 적재 때 raw 에서 복사된다 — 빈 행만 같은 이름으로.
                    err = findings_patcher(str(row["raw_signal_id"]), list(new_names))
                    if err:
                        rep.errors.append(f"findings({doc}):{err}")
        elif status == "unchanged":
            rep.unchanged += 1
        elif status == "conflict":
            rep.conflict += 1
            rep.note("conflict", doc)
        else:
            rep.errors.append(f"apply({doc}):{result.get('error') or status}")
    rep.in_progress = ""
    if progress is not None:
        progress(rep)
    return rep


def fetch_name_roster(base_url: str, service_key: str) -> dict[str, set[str]] | None:
    """다른 문서에 이미 있는 실사관 이름 명단({비교 키: 문서 id 집합}). 못 읽으면 None — 호출쪽이 이름을 채우지 않는다."""
    try:
        rows = fsb._fetch_all_pages(
            base_url, service_key, "findings", select="document_id,inspector_names", page_size=1000,
            order="finding_id.asc",
            extra_params={"source": f"eq.{SOURCE_FDA_483}", "scope_status": "eq.ok", "inspector_names": "neq.[]"})
    except Exception:  # noqa: BLE001 — 어떤 실패도 '명단 없음' 으로 취급해 채우지 않는 쪽으로
        return None
    return inspectors_from_body.build_roster(
        (r.get("document_id"), r.get("inspector_names") if isinstance(r.get("inspector_names"), list) else [])
        for r in rows)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):   # Windows cp949 콘솔에서 한글·기호 출력 보호
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(기본 dry-run)")
    ap.add_argument("--probe-pdf", action="store_true",
                    help="dry-run 에서도 Notion 에 없는 행의 PDF 를 받아 판정만 해 본다(쓰지 않음)")
    ap.add_argument("--since", default="2026-06-01", help="게시일 하한(YYYY-MM-DD)")
    ap.add_argument("--limit", type=int, default=0, help="처리할 최대 대상 수(0=전부)")
    ap.add_argument("--pdf-delay", type=float, default=_PDF_DELAY_S,
                    help="PDF 요청 사이 대기(초). 기본 30 = robots Crawl-Delay. 차단이 잦으면 60~90 으로 올린다")
    ap.add_argument("--report", default="fda483_body_full_report.json")
    ap.add_argument("--doc-timeout", type=float, default=DOC_TIMEOUT_S,
                    help="문서 하나에 허용하는 시간(초). 넘으면 그 문서만 까닭과 함께 건너뛴다")
    ap.add_argument("--run-budget-s", type=float, default=0.0,
                    help="회차 전체 시간 상한(초, 0=없음). 넘으면 남은 문서는 다음 회차로 — 문제 문서 수와 무관하게 앞에서부터 계속 진행한다")
    ap.add_argument("--group-rss-mb", type=int, default=0,
                    help="문서 하나를 읽는 프로세스 그룹(tesseract 포함)의 RSS 합계 상한(MB). 0=실행기 메모리의 65 퍼센트")
    ap.add_argument("--doc-mem-mb", type=int, default=DOC_MEM_MB, help="문서 하나를 읽는 프로세스의 메모리 상한(MB)")
    ap.add_argument("--doc-ids", default="",
                    help="이 document_id 들만 처리(쉼표 구분, 숫자만 써도 됨). 주면 --since 는 무시")
    args = ap.parse_args(argv)
    try:
        doc_ids = parse_doc_ids(args.doc_ids)
    except ValueError as exc:
        ap.error(str(exc))

    base_url = fsa._normalize_base_url(os.environ.get("SUPABASE_URL", "").strip())
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not (base_url and service_key):
        log("ERROR", "SUPABASE_URL (https) and SUPABASE_SERVICE_ROLE_KEY are required")
        return 2

    rows = fetch_candidates(base_url, service_key, args.since, doc_ids)
    ledger = fetch_ledger_ids(base_url, service_key)

    def _apply(**kw: Any) -> dict[str, Any]:
        return rv.apply_version(base_url, service_key, **kw)

    roster = fetch_name_roster(base_url, service_key)
    if roster is None:
        log("WARN", "실사관 명단을 읽지 못했다 — 이번 회차는 새 이름을 채우지 않는다(전문만 저장)")
    def _write_report(r: Report) -> None:
        tmp = args.report + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(asdict(r), fh, ensure_ascii=False, indent=1)
        os.replace(tmp, args.report)

    rep = run(rows, ledger, apply=args.apply, probe_pdf=args.probe_pdf, since=args.since, roster=roster,
              progress=_write_report, doc_timeout_s=args.doc_timeout, run_budget_s=args.run_budget_s,
              pdf_body=lambda raw, doc: guarded_pdf_body(raw, doc, timeout_s=args.doc_timeout,
                                                         mem_mb=args.doc_mem_mb,
                                                         group_rss_mb=args.group_rss_mb or default_group_rss_mb()),
              applier=_apply if args.apply else None,
              pdf_delay_s=max(args.pdf_delay, _PDF_DELAY_S), limit=args.limit, named=bool(doc_ids),
              findings_patcher=(lambda rid, names: inspectors_from_body.patch_empty_findings(
                  base_url, service_key, rid, names)[1]) if args.apply else None)
    _write_report(rep)
    log("INFO", f"483 전문 소급 {rep.mode}: 대상 {rep.targets}(다음 회차 {rep.deferred}) · PDF {rep.via_pdf} "
                f"· PDF 미확인 {rep.pdf_not_probed} "
                f"· 관찰 파싱 안 됨 {rep.pdf_no_observations} · 이번 회차에 못 읽음 {rep.ocr_incomplete} · PDF 실패 {rep.pdf_failed} "
                f"· 적용 {rep.applied}(실사관도 채움 {rep.inspectors_added} · needs-eye {len(rep.needs_eye)}) · 같음 {rep.unchanged} · 충돌 {rep.conflict} · 오류 {len(rep.errors)}")
    return 1 if rep.errors and args.apply else 0


if __name__ == "__main__":
    sys.exit(main())
