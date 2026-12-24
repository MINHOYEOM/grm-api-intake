#!/usr/bin/env python3
"""수집 완전성 N3 — 자동 메움 공통 고리(같은 날 번호 지정 재수집 → 재대조).

설계: `_ops/reports/GRM_수집완전성_상시장치_설계_2026-11-26.md` §2 N3.

    매일 수집 → ① 문서 대조(source_reconcile) + ② 칸 대조(field_contract)
              → 놓침·결손 번호(소스별)
              → 번호 지정 재수집(기존 행 교체 가드가 그대로 막는다)
              → 재대조(같은 날 2차)
              → 남은 것만 N6 일보로

한 번의 실행 = 한 회차(pass). 워크플로가 원천 대조 직후 한 번, 그 뒤 매시 한 번(23:00 KST 마감까지) 부른다.
회차 사이 상태는 `refill-state.json`(직전 실행 아티팩트)로 넘긴다. 상태에는 소스별 놓침·결손 번호와
첫 관측일이 있다 — 그 회차에 대조나 칸 대조가 없으면 상태의 번호를 그대로 이어 간다(조용히 지우지 않는다).

소스별 재수집 경로(`PATHS`)
  · run      — 이 잡 안에서 바로 돌리고 같은 회차에 재대조한다(WL `backfill_wl_body_recovery.py --ids`, #2009).
  · dispatch — 그 소스 전용 워크플로를 부른다(483 OCR 판독·nedrug KR egress 처럼 환경이 따로 필요).
               결과는 다음 회차 재대조·다음 날 칸 대조가 본다.
               ★GitHub concurrency 는 대기열이 1칸이라 같은 그룹에 두 번 넣으면 앞의 대기 실행이 취소된다.
                 그래서 소스마다 하루 한 번, 한 회차에 그룹당 하나, 그 워크플로가 대기·실행 중이면 부르지 않는다.
  · 경로 없음 — 재수집 수단이 아직 없는 소스. '사람 필요'로 남긴다.

재시도 규칙(설계 §N3)
  · 횟수 상한 없음. run 경로는 그날 남은 것이 0이 될 때까지 회차마다 다시 한다.
  · source_unreachable 이면 그 원천을 짧게 두드리지 않는다: 1h → 2h → 4h … 로 간격을 늘리고 시도마다 기록한다.
  · 가드(본문 축소·판정 후퇴·위반항목 감소)에 걸린 번호는 기계 재시도로 안 풀린다 → 그날 다시 시도하지 않고 사람 필요.
  · 날이 바뀌어도 남은 번호는 이월되고(첫 관측일 유지) 다음 날 첫 회차 대상이 된다.

차례와 되풀이 경보([2026-12-23] — 12-08~12-21 에 같은 483 30건만 14번 요청했고 모두 '나아진 것 없음'인데 초록이었다)
  · 번호마다 요청 횟수(tries)를 센다. 덜 요청한 문서가 먼저다 — 나아지지 않은 문서는 저절로 뒤로 간다.
  · 이 경로로 못 채우는 결손(483 실사관 이름만 빈 문서 등)은 요청하지 않고 '이 경로로 못 채움'으로 따로 센다.
  · 전용 워크플로에 STUCK_TRIES 번 요청해도 그대로면 이유와 함께 사람 필요로 올리고 STUCK_REST_DAYS 쉰 뒤 다시 한다.
  · 최근 STREAK 번이 모두 같은 문서였거나 하나도 나아지지 않았으면 사람 필요(일보 이슈)로 올린다.
  · 요청한 실행의 문서별 결과를 읽어, 차단·중단으로 못 읽은 문서는 요청 횟수에서 뺀다. 차단된 날은 더 부르지 않는다.

상한 이월 대기열(N4-2, collect_backlog · migration 173 · ENABLE_COLLECT_BACKLOG)
  · 회차마다 열린 이월 행을 읽어 소스별 남은 번호에 더한다(첫 관측일은 대기열의 것).
  · 'doc'(483 PDF 상한 밖 문서) → 483 named 재판독 경로(하루 한 번 30건). 닫는 것은 다음 날 칸 대조(N2).
  · 'window'(번호를 모르는 페이지 수집기의 날짜 창)
      식약처 행정처분·회수 → 그 창으로 백필 워크플로.
      원천 대조 소스(WL·483) → 오늘 대조가 정상이고 창이 대조 범위 안이면 여기서 닫는다.
      목록을 처음부터 다시 훑는 수집기 → 상한 없는 다음 수집이 닫는다(첫날은 메우는 중, 하루 넘으면 사람 필요).
      발췌·OCR 상한 → 자동 경로 없음, 사람 필요.

쓰기: `--apply` 일 때만 재수집 도구에 apply 를 넘기고 워크플로를 부른다. 없으면 run 경로는 dry 로 돌고
dispatch 는 계획만 남긴다. 이 스크립트가 DB 에 쓰는 것은 이월 대기열 닫기(원천 대조가 정상인 창)뿐이다 —
그 밖의 쓰기는 각 재수집 도구의 기존 가드 경로가 한다.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

SCHEMA = "grm-completeness-refill/v1"
KST = timezone(timedelta(hours=9))
DAY_CUTOFF_HOUR = 23                       # 그날 마감(23:00 KST)
BACKOFF_BASE = timedelta(hours=1)          # 원천 불가 간격 1h → 2h → 4h …
BACKOFF_MAX = timedelta(hours=8)
ID_LIMIT = 200                             # 출력에 싣는 번호 수(상태에는 전부)

# 재수집 도구 리포트의 실패 사유 중 '기계 재시도로 안 풀리는' 것 — 가드.
GUARD_REASONS = frozenset({
    "violations_shrunk", "body_shrunk", "length_regress_blocked", "assess_regress_blocked",
    "verdict_regressed", "observations_shrunk",
})

# 원천 대조 판정 중 '판정을 못 한' 것 — 볼 수 없는 것은 받을 수도 없다. 간격을 늘려 다시 대조한다.
UNREACHABLE = frozenset({"source_unreachable", "store_unreachable"})

DONE, PENDING, HUMAN, WAIT = "done", "pending", "human", "wait"
UNFILLABLE = "unfillable"                  # 결손이지만 지금 자동 경로로는 채울 수 없음 — 요청하지 않고 수만 남긴다

STUCK_TRIES = 3                            # 이만큼 요청해도 그대로면 사람 필요
STUCK_REST_DAYS = 30                       # 그 뒤 다시 요청하기까지
STREAK = 3                                 # 되풀이·무소득 경보를 내는 연속 요청 수
REQUEST_LOG = 10                           # 상태에 남기는 요청 기록 수
REQUESTER = "completeness-refill"          # 실행 제목 표지 [by:…]
BOT_BLOCK = "fda-bot-block"


@dataclass(frozen=True)
class RefillPath:
    kind: str                          # run | dispatch
    workflow: str = ""                 # dispatch 대상
    group: str = ""                    # 그 워크플로의 concurrency 그룹(같은 회차에 그룹당 하나)
    cap: int = 50                      # 한 번에 넘기는 번호 수(나머지는 다음 회차·다음 날)
    missed_ok: bool = True             # DB 에 행이 없는 놓침도 넣을 수 있나


# 소스 키 → 경로. 키는 source_reconcile.SPECS 의 key 를 쓰고, 칸 대조 계약 키는 CONTRACT_TO_PATH 로 옮긴다.
PATHS: dict[str, RefillPath] = {
    # WL: 놓침(DB 에 없음)은 새로 넣고, 결손(본문·위반항목)은 제자리 교체 — #2009 `--ids`.
    "wl": RefillPath("run", cap=40),
    # 483: 지목 문서를 다시 판독해 관찰이 늘 때만 교체(named). 행 자체가 없는 놓침은 못 넣는다.
    "fda483": RefillPath("dispatch", workflow="grm-fda483-ocr-recovery.yml", group="fda483-ocr-backfill",
                         cap=30, missed_ok=False),
    # 식약처 GMP 실사 첨부: KR egress 가 필요해 전용 워크플로(§4). 있는 행만.
    "mfds_gmp": RefillPath("dispatch", workflow="grm-mfds-recollect-attachment.yml", group="mfds-backfill",
                           cap=50, missed_ok=False),
    # 식약처 행정처분·회수(data.go.kr): 놓친 날짜로 좁힌 창 백필.
    "mfds_admin": RefillPath("dispatch", workflow="grm-mfds-backfill.yml", group="mfds-backfill", cap=500),
    "mfds_recall": RefillPath("dispatch", workflow="grm-mfds-backfill.yml", group="mfds-backfill", cap=500),
}

# 483 은 빈 칸마다 길이 다르다: 관찰이 비면 OCR 재판독(PATHS), 전문만 비면 전문 소급, 실사관만 비면 길이 없다
# (두 도구 모두 그 칸만 채우려고 행을 바꾸지 않는다. 이름은 전문이 채워질 때 함께 들어온다).
FDA483_BODY = RefillPath("dispatch", workflow="grm-fda483-body-full-backfill.yml", group="fda483-body-full-backfill",
                         cap=30, missed_ok=False)
# 전문 소급은 500건 넘는 과거분을 채우는 일이라 켜기 전에는 부르지 않는다(repo 변수 GRM_REFILL_483_BODY).
BODY_SWITCH = "GRM_REFILL_483_BODY"
NO_ROUTE_INSPECTORS = "실사관 이름만 빔 — 이 경로로 못 채움"
NO_ROUTE_BODY = f"전문만 빔 — 전문 소급이 꺼져 있어 요청 안 함({BODY_SWITCH})"

# 다시 읽으면 공개된 적 없는 지적이 새로 나오는 문서 — 대표 승인 전에는 요청하지 않고 수만 남긴다. 승인된 번호는 여기서 뺀다.
# 손글씨·원문 오타 문서는 승인과 별개로 사람이 원본과 대조한 뒤에만 공개한다(자동 판독이 관찰을 빠뜨리거나 잘못 읽는다).
HOLD_APPROVAL = frozenset({
    "fda483-100536", "fda483-99495", "fda483-180072", "fda483-184979", "fda483-196704",
    "fda483-120620", "fda483-86720", "fda483-195357", "fda483-195366",
})
HOLD_HUMAN_READ = frozenset({"fda483-170404", "fda483-105088", "fda483-128378",
                             "fda483-78612"})   # 실사 보고서 22쪽 끝에 붙은 손글씨 483(지적 1건)
WAIT_APPROVAL = "승인 대기 — 새 지적이 공개되는 문서"
WAIT_HUMAN_READ = "승인 대기 — 사람이 원본과 대조해야 하는 문서"
# 원본을 열어 보니 다시 읽어도 나올 지적이 없는 문서([2026-12-24] AI 판독 — DB 에 사람 판정으로 적지 않는다).
NOT_A_483 = frozenset({
    "fda483-115117",                       # FDA 가 약국에 보낸 503A 안내 서한
    "fda483-133108",                       # 실사 보고서 송부 공문
    "fda483-120690",                       # 로메인 상추 E. coli 환경 평가 메모
    "fda483-92095",                        # 텍사스주 보건부의 식품 창고 점검표
})
NOT_PHARMA_483 = frozenset({
    "fda483-70669",                        # 손글씨 — 대학의 동물용 시험 약 연구 관리
    "fda483-74437",                        # 손글씨 — 땅콩 가공 공장
})
WHY_NOT_A_483 = "483 양식이 아님 — 다시 읽어도 지적이 없음"
WHY_NOT_PHARMA = "의약품 제조 실사가 아닌 손글씨 483 — 요청 안 함"

# fda.gov 를 두드리는 dispatch 는 KST 화~일 10~21시에만 보낸다(수집·주간 발행과 겹치지 않게).
FDA_HOURS = range(10, 21)
FDA_REST_WEEKDAY = 0                       # 월요일
OUTSIDE_FDA_HOURS = "요청 시간 밖(KST 화~일 10~21시에만 보냄) — 다음 회차"

# 전용 워크플로의 결과 아티팩트(이름, 파일). 여기 없는 워크플로는 문서별 결과를 읽지 않는다.
RESULT_FILES = {
    "grm-fda483-ocr-recovery.yml": ("fda483-ocr-recovery-report", "ocr_recovery_report.json"),
    "grm-fda483-body-full-backfill.yml": ("fda483-body-full-report", "fda483_body_full_report.json"),
    "grm-mfds-recollect-attachment.yml": ("mfds-recollect", "recollect.json"),
}

CONTRACT_TO_PATH = {"fda483": "fda483", "fda_wl": "wl", "mfds_gmp": "mfds_gmp"}
_MFDS_BACKFILL_SOURCE = {"mfds_admin": "admin-action", "mfds_recall": "recall"}
# 시간 회차에 source_reconcile 로 다시 대조할 소스(대조 키 = 경로 키).
RECONCILE_KEYS = ("fda483", "mfds_admin", "mfds_recall", "wl")
# 이월 창을 원천 대조 정상으로 닫을 때 그 대조가 덮는 날 수(source_reconcile 의 창: WL 기본 7, 식약처 지연공개 30).
# 483 은 넣지 않는다 — 483 대조 정상은 '행이 있다'일 뿐 본문을 받았다는 증거가 아니다(본문은 칸 대조가 닫는다).
RECONCILE_LOOKBACK_DAYS = {"wl": 7, "mfds_admin": 30, "mfds_recall": 30}
WINDOW_PREFIX = "window:"
# 목록을 매번 처음부터 다시 훑는 수집기(collect_backlog.COVERAGE_SOURCES 와 같은 뜻).
COVERAGE_SOURCES = frozenset({
    "wl", "openfda_recall", "mfds_admin", "mfds_recall", "mfds_gmp_cert",
    "mfds_safety_letter", "mfds_gmp_inspection",
})


def now_kst() -> datetime:
    return datetime.now(KST)


def _iso(ts: datetime) -> str:
    return ts.astimezone(KST).isoformat(timespec="minutes")


def _parse(ts: Any) -> datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


def _load_json(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------- 이번 회차 관측

@dataclass
class Observed:
    """한 소스에 대해 이번 회차가 본 것. None 은 '이번에 안 봄'(상태의 값을 잇는다)."""
    key: str
    missed: dict[str, dict[str, str]] | None = None     # 번호 → 원천 요약(published 등)
    incomplete: list[str] | None = None
    missing: dict[str, list[str]] | None = None         # 번호 → 빈 칸(칸 대조가 준 경우만)
    verdict: str = ""
    error: str = ""


def observe(reconcile: dict[str, Any] | None, fields: dict[str, Any] | None) -> dict[str, Observed]:
    out: dict[str, Observed] = {}
    for s in (reconcile or {}).get("sources") or []:
        if not isinstance(s, dict) or not s.get("key"):
            continue
        o = out.setdefault(str(s["key"]), Observed(str(s["key"])))
        o.verdict, o.error = str(s.get("verdict") or ""), str(s.get("error") or "")
        if o.verdict not in UNREACHABLE:
            o.missed = {str(m["document_id"]): {k: str(v) for k, v in m.items() if isinstance(v, str)}
                        for m in s.get("missed") or [] if isinstance(m, dict) and m.get("document_id")}
    for contract, body in ((fields or {}).get("sources") or {}).items():
        key = CONTRACT_TO_PATH.get(contract)
        if key and isinstance(body, dict):
            o = out.setdefault(key, Observed(key))
            if isinstance(body.get("missing"), dict):      # 전부. 옛 판에는 없다 → 상한 걸린 번호 목록
                o.missing = {str(i): [str(f) for f in v or []] for i, v in sorted(body["missing"].items()) if i}
                o.incomplete = list(o.missing)
            else:
                o.incomplete = [str(i) for i in body.get("all_ids") or body.get("incomplete_ids") or [] if i]
    return out


# --------------------------------------------------------------------------- 상태

def fresh_state(day: str) -> dict[str, Any]:
    return {"schema": SCHEMA, "day": day, "sources": {}}


def carry_state(prev: dict[str, Any] | None, day: str) -> dict[str, Any]:
    """직전 상태를 오늘로 넘긴다. 날이 바뀌면 번호·첫 관측일은 이월하고 그날 한정 기록(가드·간격·호출)은 푼다."""
    if not prev or prev.get("schema") != SCHEMA:
        return fresh_state(day)
    state = json.loads(json.dumps(prev))
    if state.get("day") != day:
        # 어제 마감 때 이월 대기열 수 — N6 가 '줄고 있나'를 본다.
        state["backlog_yesterday"] = {k: len(v.get("backlog") or {})
                                      for k, v in state.get("sources", {}).items() if v.get("backlog")}
        for src in state.get("sources", {}).values():
            for k in ("guard_ids", "next_try", "dispatched_day", "attempt_log"):
                src.pop(k, None)
            src["unreachable_attempts"] = 0
        state["day"] = day
    return state


def _src(state: dict[str, Any], key: str) -> dict[str, Any]:
    src = state.setdefault("sources", {}).setdefault(key, {})
    src.setdefault("missed", {})
    src.setdefault("incomplete", [])
    src.setdefault("missing", {})
    src.setdefault("tries", {})
    src.setdefault("requests", [])
    src.setdefault("first_seen", {})
    src.setdefault("unreachable_attempts", 0)
    return src


def pending_ids(src: dict[str, Any]) -> list[str]:
    out = list(src.get("missed", {}))
    out += [i for i in src.get("incomplete", []) if i not in src.get("missed", {})]
    seen = set(out)
    out += [i for i in src.get("backlog", {}) if i not in seen]
    return out


def absorb_backlog(state: dict[str, Any], rows: list[dict[str, Any]] | None) -> None:
    """열린 이월 행(대기열이 정본)으로 소스별 backlog 를 바꾼다. None(읽기 실패)이면 직전 것을 잇는다."""
    if rows is None:
        return
    by_src: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rows:
        key, item = str(r.get("source") or ""), str(r.get("item_key") or "")
        if key and item:
            by_src.setdefault(key, {})[item] = {
                "kind": str(r.get("kind") or ""), "window_start": str(r.get("window_start") or ""),
                "window_end": str(r.get("window_end") or ""), "first_seen": str(r.get("first_seen") or ""),
                "attempts": int(r.get("attempts") or 1)}
    for key in set(state.get("sources", {})) | set(by_src):
        src = _src(state, key)
        src["backlog"] = by_src.get(key, {})
        for item, b in src["backlog"].items():
            if b["first_seen"]:
                src["first_seen"][item] = b["first_seen"]


def reconciled_windows(state: dict[str, Any], seen: dict[str, "Observed"], day: str) -> list[dict[str, str]]:
    """오늘 원천 대조가 정상(놓침 0)인 소스의 이월 창 중 대조 범위 안의 것 → 닫을 키."""
    keys = []
    today = date.fromisoformat(day)
    for key, o in seen.items():
        if o.verdict != "ok" or o.missed or key not in RECONCILE_LOOKBACK_DAYS:
            continue
        floor = (today - timedelta(days=RECONCILE_LOOKBACK_DAYS[key])).isoformat()
        for item, b in (state.get("sources", {}).get(key, {}).get("backlog") or {}).items():
            if b.get("kind") == "window" and b.get("window_start", "") >= floor:
                keys.append({"source": key, "item_key": item, "resolved_by": "source_reconcile"})
    return keys


def absorb(now: datetime, state: dict[str, Any], seen: dict[str, Observed]) -> None:
    """이번 회차 관측을 상태에 반영한다. 본 쪽만 바꾸고 안 본 쪽(놓침/결손)은 잇는다."""
    day = now.astimezone(KST).date().isoformat()
    for key, o in seen.items():
        src = _src(state, key)
        if o.verdict in UNREACHABLE:
            attempts = int(src.get("unreachable_attempts", 0)) + 1
            src["unreachable_attempts"] = attempts
            src["next_try"] = _iso(now + min(BACKOFF_BASE * (2 ** (attempts - 1)), BACKOFF_MAX))
            src.setdefault("attempt_log", []).append({"at": _iso(now), "verdict": o.verdict, "error": o.error[:200]})
            src["unreachable"] = {"verdict": o.verdict, "error": o.error[:200]}
            continue
        if o.verdict:
            src["unreachable_attempts"] = 0
            src.pop("next_try", None)
            src.pop("unreachable", None)
        if o.missed is not None:
            src["missed"] = o.missed
        if o.incomplete is not None:
            settle_gain(src, o, day)
            src["incomplete"] = o.incomplete
            src["missing"] = o.missing if o.missing is not None else {
                i: v for i, v in src["missing"].items() if i in set(o.incomplete)}
        ids = set(pending_ids(src))
        first = src["first_seen"]
        for i in ids:
            first.setdefault(i, day)
        for gone in [i for i in first if i not in ids]:
            first.pop(gone)
        for gone in [i for i in src["tries"] if i not in ids]:
            src["tries"].pop(gone)


# --------------------------------------------------------------------------- 요청 기록(차례·되풀이)

def settle_gain(src: dict[str, Any], o: Observed, day: str) -> None:
    """새 칸 대조로 앞선 날의 요청이 무엇을 바꿨는지 센다. 빈 칸이 줄어든 문서는 요청 횟수를 처음부터 센다."""
    left = set(o.incomplete or [])

    def better(i: str, before: list[str]) -> bool:
        return i not in left or (o.missing is not None and len(o.missing.get(i, [])) < len(before))

    for req in src["requests"]:
        if req.get("gained") is None and req["day"] < day:
            req["gained"] = sum(better(i, before) for i, before in req["missing"].items())
    if o.missing is not None:
        for i, before in src["missing"].items():
            if better(i, before):
                src["tries"].pop(i, None)


def record_request(src: dict[str, Any], a: "Action", now: datetime, day: str) -> None:
    src["requests"] = [*src["requests"], {
        "day": day, "at": _iso(now), "workflow": a.workflow, "gained": None, "outcome": "",
        "missing": {i: src["missing"].get(i, []) for i in a.ids}}][-REQUEST_LOG:]
    count_try(src, a.ids, day)


def count_try(src: dict[str, Any], ids: Iterable[str], day: str) -> None:
    for i in ids:
        t = src["tries"].setdefault(i, {"n": 0})
        t["n"], t["day"] = int(t["n"]) + 1, day


def settle_results(state: dict[str, Any], now: datetime, loader: "ResultLoader") -> None:
    """끝난 요청의 문서별 결과를 읽는다. 결과가 없는 문서(차단·중단 뒤 남은 것)는 요청한 것으로 치지 않는다."""
    for src in state.get("sources", {}).values():
        for req in src.get("requests", []):
            if req.get("outcome") or req["workflow"] not in RESULT_FILES:
                continue
            got = loader(req["workflow"], req["at"])
            if got is None:
                at = _parse(req["at"])
                if at is not None and now - at > timedelta(days=2):
                    req["outcome"] = "결과를 못 읽음"
                continue
            results = got["results"]
            blocked = BOT_BLOCK in results.values()
            req["outcome"] = BOT_BLOCK if blocked else got["conclusion"]
            for i in req["missing"]:
                t = src["tries"].get(i)
                if t is None:
                    continue
                if i in results and results[i] != BOT_BLOCK:
                    t["last"] = results[i]
                else:
                    t["n"] = int(t["n"]) - 1
                    if t["n"] <= 0:
                        src["tries"].pop(i)


def stuck_ids(src: dict[str, Any], ids: Iterable[str], day: str) -> tuple[list[str], list[str]]:
    """(여러 번 요청해도 그대로인 번호, 그중 아직 쉬는 번호). 오늘 요청한 것은 결과 전이라 넣지 않는다."""
    stuck = [i for i in ids if (t := src["tries"].get(i)) and int(t["n"]) >= STUCK_TRIES and t["day"] < day]
    rested = (date.fromisoformat(day) - timedelta(days=STUCK_REST_DAYS)).isoformat()
    return stuck, [i for i in stuck if src["tries"][i]["day"] > rested]


def streak_lines(key: str, src: dict[str, Any], day: str) -> list["Line"]:
    """최근 STREAK 번 요청이 모두 같은 문서였거나 모두 소득이 없었으면 사람 필요. 초록 실행이 헛일을 가리지 못하게 한다."""
    recent = src["requests"][-STREAK:]
    if len(recent) < STREAK or recent[-1]["day"] < (date.fromisoformat(day) - timedelta(days=2)).isoformat():
        return []
    ids = sorted(recent[-1]["missing"])
    same = f"같은 문서만 {STREAK}번 잇달아 요청함({recent[0]['day']}~{recent[-1]['day']})" \
        if all(set(r["missing"]) == set(ids) for r in recent) else ""
    settled = [r for r in src["requests"] if r.get("gained") is not None][-STREAK:]
    if len(settled) == STREAK and not any(r["gained"] for r in settled):
        how = ", ".join(f"{k} {n}회" for k, n in sorted(Counter(r["outcome"] or "결과 모름" for r in settled).items()))
        return [Line(key, HUMAN, f"요청 {STREAK}번이 잇달아 나아진 것 없음({settled[0]['day']}~{settled[-1]['day']} · 실행 결과 {how})"
                                 + (f" · {same}" if same else ""), sorted({i for r in settled for i in r["missing"]}))]
    return [Line(key, HUMAN, same, ids)] if same else []


def route(key: str, doc: str, src: dict[str, Any]) -> tuple[RefillPath | None, str]:
    """이 문서를 맡길 경로. 없으면 (None, 이유). 빈 칸을 모르는 번호(이월 대기열 등)는 소스 기본 경로다."""
    if key == "fda483" and doc in HOLD_HUMAN_READ:
        return None, WAIT_HUMAN_READ
    if key == "fda483" and doc in HOLD_APPROVAL:
        return None, WAIT_APPROVAL
    if key == "fda483" and doc in NOT_A_483:
        return None, WHY_NOT_A_483
    if key == "fda483" and doc in NOT_PHARMA_483:
        return None, WHY_NOT_PHARMA
    gaps = set(src["missing"].get(doc, []))
    if key != "fda483" or not gaps or "observations" in gaps:
        return PATHS[key], ""
    if "fda483_body_full" in gaps:
        return (FDA483_BODY, "") if os.environ.get(BODY_SWITCH, "").lower() == "true" else (None, NO_ROUTE_BODY)
    return None, NO_ROUTE_INSPECTORS


def fda_hours(now: datetime) -> bool:
    local = now.astimezone(KST)
    return local.weekday() != FDA_REST_WEEKDAY and local.hour in FDA_HOURS


# --------------------------------------------------------------------------- 계획

@dataclass
class Action:
    key: str
    kind: str                       # run | dispatch
    ids: list[str]
    workflow: str = ""
    inputs: dict[str, str] = field(default_factory=dict)


@dataclass
class Line:
    key: str
    state: str                      # done | pending | human | wait
    reason: str
    ids: list[str] = field(default_factory=list)


def dispatch_inputs(key: str, ids: list[str], src: dict[str, Any], apply: bool,
                    path: RefillPath | None = None) -> dict[str, str]:
    flag = "true" if apply else "false"
    if path is FDA483_BODY:
        return {"doc_ids": ",".join(ids), "apply": flag, "ocr_page_budget": "1500", "requested_by": REQUESTER}
    if key == "fda483":
        return {"mode": "named", "target": "fda483", "doc_ids": ",".join(ids), "apply": flag,
                "requested_by": REQUESTER}       # 실패가 예약 보완기의 실패로 적히지 않게
    if key == "mfds_gmp":
        return {"ids": ",".join(ids), "apply": flag, "requested_by": REQUESTER}
    if key in _MFDS_BACKFILL_SOURCE:
        dates = sorted(d for i in ids if (d := src["missed"].get(i, {}).get("published")))
        for i in ids:                                   # 상한 이월 창은 그 창 전체를 다시 받는다
            b = src.get("backlog", {}).get(i) or {}
            dates += [d for d in (b.get("window_start"), b.get("window_end")) if d]
        dates.sort()
        if not dates:
            return {}
        return {"source": _MFDS_BACKFILL_SOURCE[key], "from_date": dates[0], "to_date": dates[-1],
                "dry_run": "false" if apply else "true"}
    return {}


def _window_line(key: str, windows: list[str], src: dict[str, Any], day: str) -> Line:
    """백필 경로가 없는 소스의 상한 이월 창 — 누가 닫는지를 줄에 쓴다."""
    if key in RECONCILE_LOOKBACK_DAYS:
        return Line(key, PENDING, "상한 이월 창 — 원천 대조가 놓침 0 으로 이 창을 다시 보면 닫힘", windows)
    if key in COVERAGE_SOURCES:
        stale = [w for w in windows if src.get("first_seen", {}).get(w, day) < day]
        if stale:
            return Line(key, HUMAN, "상한 이월 창이 하루 넘게 안 닫힘 — 다음 수집도 상한에 걸리는지 확인(상한·창 조정)", stale)
        return Line(key, PENDING, "상한 이월 창 — 상한 없는 다음 수집이 이 창을 덮으면 닫힘", windows)
    return Line(key, HUMAN, "상한 이월(발췌·OCR) — 뒤 수집이 이미 받은 문서를 다시 보지 않아 자동으로 못 메움", windows)


def plan(now: datetime, state: dict[str, Any], *, apply: bool) -> tuple[list[Action], list[Line]]:
    """한 회차의 할 일과 소스별 줄(상태만 보고 정한다)."""
    day = now.astimezone(KST).date().isoformat()
    actions: list[Action] = []
    lines: list[Line] = []
    groups_used: set[str] = set()
    for key in sorted(state.get("sources", {})):
        src = state["sources"][key]
        ids = pending_ids(src)
        windows = [i for i in ids if i.startswith(WINDOW_PREFIX)]
        if windows and key not in _MFDS_BACKFILL_SOURCE:
            ids = [i for i in ids if not i.startswith(WINDOW_PREFIX)]
            lines.append(_window_line(key, windows, src, day))
            if not ids:
                continue
        if src.get("unreachable"):
            u = src["unreachable"]
            lines.append(Line(key, WAIT, f"{'원천' if u['verdict'] == 'source_unreachable' else '저장소'} 불가 "
                                         f"{src.get('unreachable_attempts', 0)}회째 — 다음 대조 {src.get('next_try', '')}"
                                         + (f" · {u['error'][:120]}" if u.get("error") else ""), ids))
            continue
        if not ids:
            lines.append(Line(key, DONE, "남은 번호 없음"))
            continue
        path = PATHS.get(key)
        if path is None:
            lines.append(Line(key, HUMAN, "재수집 경로 없음 — 사람이 받아야 함", ids))
            continue
        guard = set(src.get("guard_ids", []))
        if blocked := [i for i in ids if i in guard]:
            lines.append(Line(key, HUMAN, "가드에 걸림(본문 축소·판정 후퇴) — 기계 재시도 안 함", blocked))
        todo = [i for i in ids if i not in guard]
        if not path.missed_ok:
            unfit = [i for i in todo if i in src["missed"] and i not in src["incomplete"]]
            if unfit:
                lines.append(Line(key, HUMAN, "DB 에 행이 없는 놓침 — 이 경로는 있는 행만 다시 받음", unfit))
            todo = [i for i in todo if i not in unfit]
        lines += streak_lines(key, src, day)
        routes = {i: route(key, i, src) for i in todo}
        for why in sorted({w for p, w in routes.values() if p is None}):
            lines.append(Line(key, UNFILLABLE, why, [i for i in todo if routes[i] == (None, why)]))
        todo = [i for i in todo if routes[i][0] is not None]
        if path.kind == "dispatch":
            # 놓침(DB 에 행이 없음)은 쉬지 않는다 — 결손만 쉰다.
            stuck, resting = stuck_ids(src, [i for i in todo if i not in src["missed"]], day)
            if stuck:
                why = Counter(str(src["tries"][i].get("last") or "결과 모름") for i in stuck)
                lines.append(Line(key, HUMAN, f"{STUCK_TRIES}번 넘게 요청해도 그대로 — "
                                              + ", ".join(f"{k} {n}" for k, n in why.most_common())
                                              + f" ({STUCK_REST_DAYS}일 쉰 뒤 다시 요청)", stuck))
            todo = [i for i in todo if i not in set(resting)]
        if not todo:
            continue
        # 덜 요청한 문서 먼저. 같으면 소스 기본 경로(483 은 관찰이 빈 문서) → 오래전에 요청한 것 → 원래 순서.
        # 하루 한 번·한 경로만 부르므로 맨 앞 문서의 경로로 묶는다.
        def turn(i: str) -> tuple[int, bool, str]:
            t = src["tries"].get(i, {})
            return int(t.get("n", 0)), routes[i][0] is not path, str(t.get("day", ""))
        todo.sort(key=turn)
        path = routes[todo[0]][0]
        batch = [i for i in todo if routes[i][0] is path][:path.cap]
        rest = [i for i in todo if i not in set(batch)]
        if path.kind == "dispatch":
            if src.get("dispatched_day") == day:
                lines.append(Line(key, PENDING, f"오늘 {path.workflow} 재수집을 이미 요청함 — 결과는 다음 대조가 봄", todo))
                continue
            if key == "fda483" and not fda_hours(now):
                lines.append(Line(key, PENDING, OUTSIDE_FDA_HOURS, todo))
                continue
            if path.group in groups_used:
                lines.append(Line(key, PENDING, f"같은 실행 그룹({path.group})이 이번 회차에 이미 쓰임 — 다음 회차", todo))
                continue
            inputs = dispatch_inputs(key, batch, src, apply, path)
            if not inputs:
                lines.append(Line(key, HUMAN, "재수집 입력을 만들 수 없음(놓친 날짜 없음)", batch))
                continue
            groups_used.add(path.group)
            actions.append(Action(key, "dispatch", batch, path.workflow, inputs))
        else:
            actions.append(Action(key, "run", batch))
        if rest:
            lines.append(Line(key, PENDING, f"한 번에 {path.cap}건 상한 — 남은 것은 다음 회차", rest))
    return actions, lines


# --------------------------------------------------------------------------- 실행

Runner = Callable[[list[str]], int]
Dispatcher = Callable[[str, dict[str, str]], str]          # "sent" | "busy" | "failed"
ResultLoader = Callable[[str, str], "dict[str, Any] | None"]   # (워크플로, 요청 시각) → {conclusion, results} | None=아직
Reconciler = Callable[[list[str]], "dict[str, Any] | None"]
BacklogLoader = Callable[[], "tuple[bool, list[dict[str, Any]] | None]"]   # (켜짐, 열린 행 | None=읽기 실패)
BacklogResolver = Callable[[list[dict[str, str]]], bool]


def _default_backlog_loader() -> tuple[bool, list[dict[str, Any]] | None]:
    import collect_backlog

    client = collect_backlog.Backlog.from_env()
    if client is None:
        return False, None
    return True, client.load_open()


def _default_backlog_resolver(keys: list[dict[str, str]]) -> bool:
    import collect_backlog

    client = collect_backlog.Backlog.from_env()
    if client is None:
        return False
    client.resolve(keys)
    return client.failed == 0


def child_env() -> dict[str, str]:
    return dict(os.environ)


def _default_runner(argv: list[str]) -> int:
    return subprocess.run([sys.executable, *argv], check=False, env=child_env()).returncode


def _gh(args: list[str]) -> subprocess.CompletedProcess[str]:
    repo = os.environ.get("GITHUB_REPOSITORY")
    return subprocess.run(["gh", *args, *(["-R", repo] if repo else [])], check=False,
                          capture_output=True, text=True, encoding="utf-8")


def _default_dispatcher(workflow: str, inputs: dict[str, str]) -> str:
    busy = _gh(["run", "list", "--workflow", workflow, "--limit", "20", "--json", "status"])
    if busy.returncode != 0:
        return "failed"
    try:
        statuses = {r.get("status") for r in json.loads(busy.stdout or "[]")}
    except ValueError:
        return "failed"
    if statuses & {"queued", "in_progress", "waiting", "pending", "requested"}:
        return "busy"
    args = ["workflow", "run", workflow]
    for k, v in inputs.items():
        args += ["-f", f"{k}={v}"]
    return "sent" if _gh(args).returncode == 0 else "failed"


def parse_results(report: dict[str, Any]) -> dict[str, str]:
    """재수집 도구 리포트 → 문서별 결과. 도구마다 칸 이름이 다르다."""
    if isinstance(report.get("doc_results"), dict):                         # 483 OCR 재판독
        return {str(k): str(v)[:80] for k, v in report["doc_results"].items()}
    out = {}
    for r in report.get("rows") or []:
        if isinstance(r, dict) and r.get("document_id"):                    # 483 전문 소급
            out[str(r["document_id"])] = str(r.get("outcome") or "")[:80]
        elif isinstance(r, dict) and r.get("doc_id"):                       # 식약처 첨부(번호에 접두가 없다)
            out["gmpinspect-" + str(r["doc_id"]).removeprefix("gmpinspect-")] = str(r.get("result") or "")[:80]
    return out


def _default_result_loader(workflow: str, sent_at: str) -> dict[str, Any] | None:
    """요청한 실행(제목 표지 [by:completeness-refill], 요청 뒤 첫 실행)이 끝났으면 그 리포트를 읽는다."""
    listed = _gh(["run", "list", "--workflow", workflow, "--event", "workflow_dispatch", "--limit", "50",
                  "--json", "databaseId,createdAt,status,conclusion,displayTitle"])
    sent = _parse(sent_at)
    if listed.returncode != 0 or sent is None:
        return None
    try:
        runs = [r for r in json.loads(listed.stdout or "[]") if f"[by:{REQUESTER}]" in str(r.get("displayTitle"))
                and datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00")) >= sent - timedelta(minutes=2)]
    except (ValueError, KeyError):
        return None
    if not runs:
        return None
    run = min(runs, key=lambda r: r["createdAt"])
    if run.get("status") != "completed":
        return None
    artifact, name = RESULT_FILES[workflow]
    with tempfile.TemporaryDirectory() as tmp:
        _gh(["run", "download", str(run["databaseId"]), "-n", artifact, "-D", tmp])
        report = _load_json(str(next(Path(tmp).rglob(name), "")))
    return {"conclusion": str(run.get("conclusion") or ""), "results": parse_results(report or {})}


def _default_reconciler(keys: list[str]) -> dict[str, Any] | None:
    out = "refill-recheck.json"
    code = subprocess.run([sys.executable, "source_reconcile.py", "--sources", *keys,
                           "--json", out, "--report", "refill-recheck.md"], check=False,
                          env=child_env()).returncode
    return _load_json(out) if code == 0 else None


def run_action(action: Action, *, apply: bool, workdir: Path, runner: Runner) -> dict[str, Any]:
    """run 경로 하나를 돌리고 도구 리포트를 읽는다."""
    report_path = workdir / f"refill-{action.key}.json"
    if action.key != "wl":
        raise ValueError(f"run 경로 없음: {action.key}")
    argv = ["backfill_wl_body_recovery.py", "--ids", *action.ids, "--report-path", str(report_path)]
    if apply:
        argv.append("--apply")
    code = runner(argv)
    rep = _load_json(str(report_path))
    if rep is None:
        return {"exit": code, "report": False, "unresolved": list(action.ids), "guard": [], "reasons": {}}
    reasons = rep.get("failure_reasons") or {}
    return {"exit": code, "report": True, "unresolved": [str(i) for i in rep.get("unresolved_ids") or []],
            "guard": sorted(r for r in reasons if r in GUARD_REASONS), "reasons": reasons}


def execute(now: datetime, actions: list[Action], state: dict[str, Any], *, apply: bool, workdir: Path,
            runner: Runner = _default_runner, dispatcher: Dispatcher = _default_dispatcher,
            reconciler: Reconciler = _default_reconciler) -> tuple[list[dict[str, Any]], list[Line]]:
    """할 일을 돌리고, run 경로는 같은 회차에 재대조한다. 반환: 실행 기록·결과 줄."""
    day = now.astimezone(KST).date().isoformat()
    log: list[dict[str, Any]] = []
    lines: list[Line] = []
    recheck: dict[str, dict[str, Any]] = {}
    for a in actions:
        src = _src(state, a.key)
        if a.kind == "dispatch":
            outcome = dispatcher(a.workflow, a.inputs) if apply else "planned"
            if outcome == "sent":
                src["dispatched_day"] = day
                record_request(src, a, now, day)
            log.append({"key": a.key, "kind": "dispatch", "workflow": a.workflow, "inputs": a.inputs,
                        "ids": a.ids, "outcome": outcome})
            if outcome == "failed":
                lines.append(Line(a.key, HUMAN, f"재수집 워크플로 호출 실패({a.workflow})", a.ids))
            elif outcome == "busy":
                lines.append(Line(a.key, PENDING, f"{a.workflow} 가 대기·실행 중 — 다음 회차에 요청", a.ids))
            else:
                lines.append(Line(a.key, PENDING, f"{a.workflow} 재수집 "
                                                  + ("요청함" if outcome == "sent" else "계획(쓰기 꺼짐)"), a.ids))
            continue
        result = run_action(a, apply=apply, workdir=workdir, runner=runner)
        log.append({"key": a.key, "kind": "run", "ids": a.ids, "apply": apply, **result})
        if result["guard"]:
            # 도구는 사유를 번호별로 주지 않는다 — 남은 번호 전부를 그날 가드로 묶는다(재시도 안 함·사람 필요).
            src["guard_ids"] = sorted(set(src.get("guard_ids", [])) | set(result["unresolved"]))
            lines.append(Line(a.key, HUMAN, "가드에 걸림: " + ", ".join(result["guard"]), result["unresolved"]))
        if not result["report"]:
            lines.append(Line(a.key, HUMAN, f"재수집 도구가 리포트 없이 끝남(exit {result['exit']})", a.ids))
            continue
        if apply:
            count_try(src, a.ids, day)               # 같은 앞줄이 뒤 번호의 차례를 막지 않게
            recheck[a.key] = {**result, "ids": set(a.ids)}
        else:
            lines.append(Line(a.key, PENDING, "재수집 dry 만 돌림(쓰기 꺼짐)", a.ids))
    if recheck:
        after = reconciler(sorted(recheck))
        by_key = {s.get("key"): s for s in (after or {}).get("sources") or [] if isinstance(s, dict)}
        for key, result in sorted(recheck.items()):
            src = _src(state, key)
            s = by_key.get(key)
            if s is None:
                lines.append(Line(key, HUMAN, "재대조 실패 — 메웠는지 확인 못 함", pending_ids(src)))
                continue
            # 놓침은 재대조가, 결손(있는 행의 빈칸)은 도구가 남은 번호로 알려 준다.
            unresolved = set(result["unresolved"])
            absorb(now, state, {key: Observed(key, verdict=str(s.get("verdict") or ""), error=str(s.get("error") or ""),
                                              missed=None if s.get("verdict") in UNREACHABLE else {
                                                  str(m["document_id"]): {k: str(v) for k, v in m.items()
                                                                          if isinstance(v, str)}
                                                  for m in s.get("missed") or []
                                                  if isinstance(m, dict) and m.get("document_id")},
                                              incomplete=[i for i in src["incomplete"]
                                                          if i in unresolved or i not in result["ids"]])})
            remain = pending_ids(src)
            if src.get("unreachable"):
                lines.append(Line(key, WAIT, "재대조 때 원천 불가 — 간격을 늘려 다시", remain))
            elif remain:
                lines.append(Line(key, PENDING, f"재수집 뒤에도 {len(remain)}건 남음 — 다음 회차에 다시", remain))
            else:
                lines.append(Line(key, DONE, "재수집 → 재대조 정상"))
    return log, lines


# --------------------------------------------------------------------------- 요약

def merge_lines(*groups: Iterable[Line]) -> list[Line]:
    """소스마다 마지막 판정 줄이 앞선 진행 줄을 덮는다. 사람 필요 줄은 늘 남긴다."""
    final: dict[str, list[Line]] = {}
    for group in groups:
        for line in group:
            cur = final.setdefault(line.key, [])
            if line.state in (DONE, WAIT) or (line.state == PENDING and line.reason.startswith("재수집 뒤에도")):
                cur[:] = [l for l in cur if l.state in (HUMAN, UNFILLABLE)]
            cur.append(line)
    return [l for key in sorted(final) for l in final[key]]


_REASON_ORDER = (UNFILLABLE, PENDING, HUMAN, WAIT)


def count_by_reason(ids: list[str], lines: Iterable[Line]) -> list[dict[str, Any]]:
    """남은 번호를 사유별로 한 번씩만 센다 — 합이 늘 전체 건수와 같다. 되풀이 경보처럼 다른 줄과 겹치는 번호는 앞선 사유로 센다."""
    left, out = set(ids), []
    for l in sorted(lines, key=lambda l: _REASON_ORDER.index(l.state) if l.state in _REASON_ORDER else len(_REASON_ORDER)):
        hit = left & set(l.ids)
        if hit:
            left -= hit
            out.append({"state": l.state, "reason": l.reason, "count": len(hit)})
    if left:
        out.append({"state": "", "reason": "사유 줄 없음", "count": len(left)})
    return sorted(out, key=lambda r: -r["count"])


def build_payload(now: datetime, lines: list[Line], log: list[dict[str, Any]], state: dict[str, Any],
                  *, apply: bool) -> dict[str, Any]:
    backlog = {k: {"open": len(v["backlog"]),
                   "oldest": min((v["first_seen"].get(i, "") for i in v["backlog"]), default=""),
                   "yesterday": (state.get("backlog_yesterday") or {}).get(k)}
               for k, v in sorted(state.get("sources", {}).items()) if v.get("backlog")}
    return {
        "schema": SCHEMA, "at": _iso(now), "day": state.get("day"), "apply": apply,
        "backlog": backlog,
        "backlog_enabled": bool(state.get("backlog_enabled")),
        "after_cutoff": now.astimezone(KST).hour >= DAY_CUTOFF_HOUR,
        "lines": [{"key": l.key, "state": l.state, "reason": l.reason, "count": len(l.ids), "ids": l.ids[:ID_LIMIT]}
                  for l in lines],
        "actions": log,
        "remaining": {k: {"count": len(ids), "oldest": min(v["first_seen"].values(), default=""),
                          "by_reason": count_by_reason(ids, [l for l in lines if l.key == k])}
                      for k, v in sorted(state.get("sources", {}).items()) if (ids := pending_ids(v))},
    }


_MARK = {DONE: "정상", PENDING: "메우는 중", WAIT: "원천 대기", HUMAN: "사람 필요",
         UNFILLABLE: "요청 안 함"}


def render_markdown(payload: dict[str, Any]) -> str:
    out = [f"## 수집 완전성 자동 메움 — {payload['at']}" + ("" if payload["apply"] else " (쓰기 꺼짐: 계획·dry 만)"), ""]
    if not payload["lines"]:
        out.append("남은 번호 없음.")
    for l in payload["lines"]:
        ids = ", ".join(l["ids"][:10]) + (" …" if l["count"] > 10 else "")
        out.append(f"- **{l['key']}** — {_MARK.get(l['state'], l['state'])}"
                   + (f"({l['count']})" if l["count"] else "") + f" · {l['reason']}" + (f" · {ids}" if ids else ""))
    if payload["remaining"]:
        out += ["", "| 소스 | 남은 번호(전체) | 사유별 | 가장 오래된 첫 관측 |", "|---|---:|---|---|"]
        out += [f"| {k} | {v['count']} | "
                + "<br>".join(f"{r['count']} · {_MARK.get(r['state'], '확인 필요')} · {r['reason']}".replace("|", "/")
                              for r in v["by_reason"])
                + f" | {v['oldest']} |" for k, v in payload["remaining"].items()]
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- main

def due_keys(now: datetime, state: dict[str, Any]) -> list[str]:
    """시간 회차에서 다시 대조할 소스 — 남은 놓침이 있거나 원천 불가였고, 간격이 지난 것."""
    out = []
    for key in RECONCILE_KEYS:
        src = state.get("sources", {}).get(key)
        if not src or not (src.get("missed") or src.get("unreachable")):
            continue
        nxt = _parse(src.get("next_try"))
        if nxt is None or nxt <= now:
            out.append(key)
    return sorted(out)


def run_pass(now: datetime, *, reconcile: dict[str, Any] | None, fields: dict[str, Any] | None,
             prev_state: dict[str, Any] | None, apply: bool, workdir: Path,
             runner: Runner = _default_runner, dispatcher: Dispatcher = _default_dispatcher,
             reconciler: Reconciler = _default_reconciler,
             backlog_loader: BacklogLoader = _default_backlog_loader,
             backlog_resolver: BacklogResolver = _default_backlog_resolver,
             result_loader: ResultLoader = _default_result_loader,
             ) -> tuple[dict[str, Any], dict[str, Any]]:
    """한 회차 전체. 반환: (출력 payload, 다음 회차 상태)."""
    day = now.astimezone(KST).date().isoformat()
    state = carry_state(prev_state, day)
    if reconcile is not None and reconcile.get("run_date") != day:
        reconcile = None                       # 오늘 대조가 아니면 쓰지 않는다(N6 가 '대조 안 돎'을 따로 알린다)
    if reconcile is None:
        keys = due_keys(now, state)
        reconcile = reconciler(keys) if keys else None
    seen = observe(reconcile, fields)
    absorb(now, state, seen)
    enabled, rows = backlog_loader()
    state["backlog_enabled"] = enabled
    if enabled:
        absorb_backlog(state, rows)
        closing = reconciled_windows(state, seen, day)
        if closing and backlog_resolver(closing):
            for k in closing:
                src = state["sources"][k["source"]]
                src["backlog"].pop(k["item_key"], None)
                src["first_seen"].pop(k["item_key"], None)
    settle_results(state, now, result_loader)
    actions, planned = plan(now, state, apply=apply)
    log, done = execute(now, actions, state, apply=apply, workdir=workdir,
                        runner=runner, dispatcher=dispatcher, reconciler=reconciler)
    return build_payload(now, merge_lines(planned, done), log, state, apply=apply), state


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="수집 완전성 N3 자동 메움 한 회차")
    ap.add_argument("--reconcile", help="원천 대조 결과(source-reconcile.json). 오늘 것이 아니거나 없으면 남은 소스만 다시 대조")
    ap.add_argument("--fields", help="칸 대조 결과(field-contract.json). 없으면 직전 결손 번호를 잇는다")
    ap.add_argument("--state", help="직전 회차 상태(refill-state.json)")
    ap.add_argument("--out-state", default="refill-state.json")
    ap.add_argument("--json", default="completeness-refill.json")
    ap.add_argument("--report", default="completeness-refill.md")
    ap.add_argument("--apply", action="store_true", help="재수집 도구에 apply 를 넘기고 워크플로를 부른다")
    args = ap.parse_args(argv)

    payload, state = run_pass(now_kst(), reconcile=_load_json(args.reconcile), fields=_load_json(args.fields),
                              prev_state=_load_json(args.state), apply=args.apply, workdir=Path("."))
    Path(args.out_state).write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    Path(args.json).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = render_markdown(payload)
    Path(args.report).write_text(md, encoding="utf-8")
    print(md)
    return 0      # 비차단 — 판정은 JSON·N6 일보가 말한다


if __name__ == "__main__":
    sys.exit(main())
