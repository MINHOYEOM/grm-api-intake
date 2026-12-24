#!/usr/bin/env python3
"""수집 완전성 N6 — 사람이 보는 지점. 하루 한 번(23:07 KST), 한 곳.

대표 기준: "놓치는 것은 없고, 놓친 것은 그날 안에 반드시 메워진다." 그날 마감에 남은 것만 사람에게 보인다.

입력(모두 그날 이미 만들어진 판정 — 원천은 다시 부르지 않는다)
  ① 문서 대조   source_reconcile.py 결과(그날 grm-source-reconcile 아티팩트 `source-reconcile.json`). 없으면 "대조 안 돎".
  ② 매일 장부   coverage_daily(171) 의 식약처 행정처분·회수 칸 — 원천 총건수 대비 설명되지 않은 차이.
  ③ 칸 대조     coverage_daily.incomplete(172, field_contract.py) — 오늘과 어제의 소스별 결손 수.
  ④ 자동 메움   completeness_refill.py 의 그날 마지막 회차(`completeness-refill.json`, N3). 아침 대조의 놓침을
                그날 다시 받아 재대조로 닫았으면 그 줄은 정상으로 바꾸고, 못 닫았으면 사람 필요에 이유를 붙인다.
                결과가 없으면(고리가 안 돎) 사람 필요 한 줄.

소스별 한 줄 = 정상 / 메우는 중(n) / **사람 필요(n)**
  · 사람 필요: 놓침(missed)·원천 불가·저장소 불가·대조 안 돎·장부 차이·측정 불가, 어제 없던 결손, 근거 없이 줄지 않는 결손.
    근거가 적힌 확정 빈칸(원본 읽기 불가·404·이름 가림 등)은 여기 넣지 않고 '확정된 빈칸(총수)' 한 줄로 적는다.
  · 확인 못 함: 원천 목록 일부만 받은 소스(partial). 경보는 아니지만 "정상"과 따로 적는다 — 놓침 0 ≠ 빠짐 없음.
  · 규칙상 제외: 소스별 사유 합계를 따로 적는다(놓침이 아님).
  · 메우는 중: 결손이 있지만 어제보다 줄었다(또는 첫 측정일).
  · Health Canada 실사: 원천 중단(보건부 공지 — 사이버보안 우려로 실사 DB 를 내림, 복구 예정일 없음). 대조 대상이 아니라 **월요일마다 한 줄**로 올린다.

알림: `[GRM 문제] 수집 완전성 일보` 이슈 하나를 돌려쓴다(라벨 completeness-daily → 운영 경보 표 131 은 ops_alarm_sync
가 옮긴다). 사람 필요 항목이 다음 날에도 남아 있으면 제목에 "n일째"를 붙인다 — 항목별 처음 본 날을 이슈 본문의
숨은 표식에 적어 둔다. 정상인 날은 한 줄("전 소스 정상")만 남기고, 열린 이슈가 있으면 그 한 줄을 댓글로 달고 닫는다.
기존 성장 일보에는 붙이지 않는다.

⑤ 구독 확인(2026-12-17) newsletter_signup_challenge 최근 48시간만 읽는다(created_at 색인 · 행 수 상한).
  · 막힘: 신청 뒤 24시간이 지났는데 끝나지 않은 확인이 SIGNUP_STALL_MIN 건 이상이고, 24시간이 지난 신청 중
    SIGNUP_STALL_SHARE 이상이면 사람 필요 — 확인 단계에서 사람이 빠져나가고 있다는 뜻.
  · 되풀이: 같은 주소(해시)가 48시간 안에 코드를 두 번 이상 받고도 끝내지 못했으면 사람 필요 — 코드가 안 오거나
    칸이 사라져 다시 받는 사람이다(12-12 실측 양상). 끝낸 사람은 세지 않는다.
  · 기준 근거: 봇은 확인을 끝내지 못하므로 미완료에 섞인다. 그래서 막힘은 '건수 하한 + 비율'을 함께 본다 —
    한두 건의 이탈은 사람이 그냥 떠난 것일 수 있어 하한 2, 정상이면 사람 대부분이 끝내므로 비율 50%.
    봇 폭주로 넘어도 그것은 사람이 볼 일이다(구독 폭탄). 되풀이는 끝내지 못한 같은 주소 1건부터 — 봇이 같은 주소를
    거듭 넣는 것도 구독 폭탄이라 사람 필요가 맞다.
  · 이메일 해시도 이슈에 적지 않는다(건수만).

보고 날짜: 실행 시각이 아니라 **예약 날짜**다. 23:07 예약이 지각해 다음 날 새벽에 돌아도(11-29 06:39 실측 7.5h)
그 일보는 전날 몫이다 — KST 정오(12:00) 전 실행은 전날로 본다(`report_day`). 워크플로도 같은 날짜로
그날 마감(다음 날 00:00 KST) 전에 만들어진 대조·자동 메움 아티팩트만 고른다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

KST = timezone(timedelta(hours=9))
LABEL = "completeness-daily"
TITLE = "[GRM 문제] 수집 완전성 일보"
STATE_RE = re.compile(r"<!-- completeness-daily (\{.*?\}) -->", re.S)
MAX_IDS = 10                 # 줄마다 보여 줄 번호(전체 수는 따로)
HC_WEEKDAY = 0               # 월요일
HTTP_TIMEOUT = 30
REPORT_DAY_ROLLOVER_HOUR = 12   # 이 시각(KST) 전 실행은 전날 일보(지각한 23:07 예약)

OK, FILLING, HUMAN = "ok", "filling", "human"
STATE_KO = {OK: "정상", FILLING: "메우는 중", HUMAN: "사람 필요"}

# source_reconcile 판정 → (상태, 이유). ok·조용함·미뤄짐만은 정상이다.
RECONCILE_VERDICT = {
    "ok": (OK, ""), "source_quiet": (OK, ""), "deferred_only": (OK, ""),
    "missed": (HUMAN, "놓침"), "source_unreachable": (HUMAN, "원천 불가"),
    "store_unreachable": (HUMAN, "저장소 조회 불가"),
}
LEDGER_SOURCES = {"mfds_admin": "식약처 행정처분(장부)", "mfds_recall": "식약처 회수(장부)"}
# 국가 빈칸 게이트(192, 2026-12-16). 공개 문서 중 country_key 가 빈 문서 수가 이 기준선보다 늘면 사람 필요.
# 기준선 = 192 적용 뒤 남은 빈칸(근거 없음·근거 갈림). 줄면 이 숫자를 내려 적는다(올리지 않는다).
COUNTRY_BLANK_BASELINE = 109  # 2026-12-16 192 채움 직후 실측(공개 문서 기준). 줄면 낮춰라.
# 구독 확인 감시(⑤). 근거는 모듈 머리말.
SIGNUP_TABLE = "newsletter_signup_challenge"
SIGNUP_WINDOW_H = 48          # 읽는 범위(최근 48시간)
SIGNUP_MATURE_H = 24          # 코드·링크 유효 시간 — 이만큼 지난 신청만 '막힘' 판정
SIGNUP_STALL_MIN = 2          # 막힘 건수 하한
SIGNUP_STALL_SHARE = 0.5      # 24시간 지난 신청 중 막힘 비율 하한
SIGNUP_REPEAT_MIN = 1         # 끝내지 못한 되풀이 주소 수 하한
SIGNUP_ROW_CAP = 1000         # 한 번에 읽는 행 상한(가벼운 읽기)


@dataclass
class Line:
    key: str
    label: str
    state: str
    reason: str = ""
    count: int = 0
    items: list[str] = field(default_factory=list)
    url: str = ""
    # 원천 목록이 전수가 아니었다(독립 목록 실패·쪽 한도·보드 일부 실패) — 정상이어도 '빠짐 없음'으로 적지 않는다.
    unverified: str = ""
    # 규칙상 일부러 뺀 글 — 사유 → 건수(놓침과 따로 센다)
    excluded: dict[str, int] = field(default_factory=dict)
    # 근거가 적힌 확정 빈칸 — 사유 → 건수. 더 할 일이 없으므로 사람 필요로 세지 않되 총수는 늘 적는다.
    confirmed: dict[str, int] = field(default_factory=dict)

    def text(self) -> str:
        head = f"{self.label} — {STATE_KO[self.state]}"
        if self.state != OK and self.count:
            head += f"({self.count})"
        if self.reason:
            head += f" · {self.reason}"
        if self.items:
            more = f" 외 {self.count - len(self.items)}건" if self.count > len(self.items) else ""
            head += " · " + ", ".join(self.items) + more
        if self.url:
            head += f" · 원천 {self.url}"
        return head


def report_day(now: datetime | None = None) -> date:
    """일보가 맡은 날짜. 23:07 예약이 지각해 자정을 넘겨도 전날 몫으로 읽는다(정오 전 = 전날)."""
    now = (now or datetime.now(KST)).astimezone(KST)
    return (now - timedelta(hours=REPORT_DAY_ROLLOVER_HOUR)).date()


def reconcile_lines(report: Mapping[str, Any] | None, day: date) -> list[Line]:
    """문서 대조 결과 → 줄. 그날 결과가 없으면 사람 필요 한 줄(대조가 안 돈 날을 조용히 넘기지 않는다)."""
    if not report or str(report.get("run_date") or "") != day.isoformat():
        return [Line("reconcile", "문서 대조(전 소스)", HUMAN, "오늘 대조 결과 없음(안 돎·실패)")]
    lines = []
    for s in report.get("sources") or []:
        verdict = str(s.get("verdict") or "")
        if verdict == "disabled":
            continue
        state, reason = RECONCILE_VERDICT.get(verdict, (HUMAN, f"알 수 없는 판정({verdict})"))
        missed = [m for m in s.get("missed") or [] if isinstance(m, dict)]
        if state == HUMAN and s.get("error"):
            reason = f"{reason} — {str(s['error'])[:120]}"
        notes = [str(n) for n in s.get("notes") or [] if n]
        reasons = s.get("excluded_reasons") if isinstance(s.get("excluded_reasons"), Mapping) else {}
        lines.append(Line(
            f"reconcile:{s.get('key')}", str(s.get("label") or s.get("key")), state, reason,
            count=len(missed) if missed else (1 if state == HUMAN else 0),
            items=[str(m.get("document_id") or "") for m in missed[:MAX_IDS]],
            url=str(missed[0].get("url") or "") if missed else "",
            unverified=("; ".join(notes)[:200] or "원천 목록 일부만 받음") if s.get("partial") else "",
            excluded={str(k): int(v) for k, v in reasons.items() if int(v or 0) > 0}))
    return lines


def ledger_lines(today: Mapping[str, Any] | None) -> list[Line]:
    """매일 장부(식약처 행정처분·회수). 장부가 꺼져 있으면(행 없음·not_measured) 참고 한 줄만 — 경보 아님."""
    lines = []
    for key, label in LEDGER_SOURCES.items():
        row = (today or {}).get(key)
        status = str((row or {}).get("measurement_status") or "")
        if not row or status == "not_measured":
            lines.append(Line(f"ledger:{key}", label, OK, "장부 미측정(GRM_RECONCILE_LEDGER 꺼짐)"))
        elif status != "measured":
            lines.append(Line(f"ledger:{key}", label, HUMAN, f"측정 불가({status})", count=1))
        elif row.get("unexplained_difference") not in (None, 0):
            diff = int(row["unexplained_difference"])
            lines.append(Line(f"ledger:{key}", label, HUMAN,
                              f"원천 {row.get('source_count')} / DB {row.get('db_count')} · 설명되지 않은 차이",
                              count=abs(diff)))
        else:
            # 같은 날 재실행이 측정하지 못해 앞선 측정을 남긴 칸(daily_reconcile_ledger.protect_measured) —
            # 정상이지만 '재실행 실패'는 따로 적는다(근거를 잃지 않되 사실은 숨기지 않는다).
            rerun = row.get("rerun_unmeasured")
            lines.append(Line(f"ledger:{key}", label, OK, unverified=(
                f"같은 날 재실행 측정 불가({(rerun or {}).get('measurement_status') or '?'}) — 앞선 측정 유지"
                if isinstance(rerun, Mapping) else "")))
    return lines


def field_lines(today: Mapping[str, Any] | None, yesterday: Mapping[str, Any] | None) -> list[Line]:
    """칸 대조(N2). 확정된 빈칸(근거 있음)은 총수로만 싣는다. 어제 없던 결손이 하나라도 생기면 총수가 줄었어도
    그 번호만 사람 필요. 새 결손이 없으면 총수가 줄었을 때 메우는 중, 근거 없는 채로 안 줄었으면 사람 필요(숨기지 않는다)."""
    if not isinstance(today, Mapping) or not isinstance(today.get("sources"), Mapping):
        return [Line("field", "칸 대조(N2)", HUMAN, "오늘 칸 대조 결과 없음", count=1)]
    prev = (yesterday or {}).get("sources") if isinstance(yesterday, Mapping) else None
    lines = []
    for key, s in today["sources"].items():
        n = int(s.get("incomplete") or 0)
        label = f"{s.get('label') or key} 칸"
        reasons = s.get("reasons") if isinstance(s.get("reasons"), Mapping) else {}
        confirmed = {str(k): int(v) for k, v in reasons.items() if int(v or 0) > 0}
        if n == 0:
            lines.append(Line(f"field:{key}", label, OK, confirmed=confirmed))
            continue
        before = (prev or {}).get(key, {}).get("incomplete") if isinstance(prev, Mapping) else None
        fields = ", ".join(f"{k} {v}" for k, v in (s.get("by_field") or {}).items())
        ids = [str(i) for i in (s.get("incomplete_ids") or [])[:MAX_IDS]]
        # 번호 목록은 양쪽 날 모두 있어야 비교한다(2026-12-23 전 기록에는 없다 → 총수 비교만).
        now_ids, old_ids = s.get("all_ids"), ((prev or {}).get(key) or {}).get("all_ids")
        new = sorted(set(map(str, now_ids)) - set(map(str, old_ids))) \
            if isinstance(now_ids, list) and isinstance(old_ids, list) else []
        if before is None:
            line = Line(f"field:{key}", label, FILLING, f"첫 측정 · {fields}", n, ids)
        elif new:
            line = Line(f"field:{key}", label, HUMAN, f"새 결손 {len(new)} · 미확정 총수 어제 {before} → {n} · {fields}",
                        len(new), new[:MAX_IDS])
        elif n < int(before):
            line = Line(f"field:{key}", label, FILLING, f"어제 {before} → {n} · {fields}", n, ids)
        else:
            line = Line(f"field:{key}", label, HUMAN, f"어제 {before} → {n}, 줄지 않음 · {fields}", n, ids)
        line.confirmed = confirmed
        lines.append(line)
    return lines


def country_blank_line(report: Mapping[str, Any] | None,
                       baseline: int = COUNTRY_BLANK_BASELINE) -> list[Line]:
    """국가 빈칸 게이트. grm_country_blank_docs()(192) 결과 → 한 줄. 기준선보다 늘면 사람 필요."""
    label = "국가 빈칸(공개 문서)"
    if not isinstance(report, Mapping) or report.get("blank_docs") is None:
        return [Line("country_blank", label, HUMAN, "국가 빈칸 측정 결과 없음", count=1)]
    n = int(report["blank_docs"])
    by_type = report.get("blank_by_type") or {}
    detail = ", ".join(f"{k} {v}" for k, v in sorted(by_type.items(), key=lambda kv: -int(kv[1])))
    if n > baseline:
        return [Line("country_blank", label, HUMAN,
                     f"기준선 {baseline} → 오늘 {n}, 늘었음 · {detail}", count=n - baseline)]
    return [Line("country_blank", label, OK, f"기준선 {baseline} · 오늘 {n}")]


def _ts(v: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def signup_lines(rows: Any, now: datetime) -> list[Line]:
    """구독 확인 감시. rows = 최근 48시간 신청(email_hash·created_at·consumed_at). 순수 함수."""
    label = "구독 확인(코드·링크)"
    if not isinstance(rows, list):
        return [Line("signup", label, HUMAN, "구독 확인 측정 결과 없음", count=1)]
    since = now - timedelta(hours=SIGNUP_WINDOW_H)
    mature_before = now - timedelta(hours=SIGNUP_MATURE_H)
    mature = stalled = 0
    by_addr: dict[str, list[bool]] = {}
    for r in rows:
        if not isinstance(r, Mapping):
            continue
        t = _ts(r.get("created_at"))
        if t is None or t < since or t > now:
            continue
        done = bool(r.get("consumed_at"))
        by_addr.setdefault(str(r.get("email_hash") or ""), []).append(done)
        if t <= mature_before:
            mature += 1
            stalled += 0 if done else 1
    repeat = sum(1 for k, ds in by_addr.items() if k and len(ds) >= 2 and not any(ds))
    share = stalled / mature if mature else 0.0
    out: list[Line] = []
    if stalled >= SIGNUP_STALL_MIN and share >= SIGNUP_STALL_SHARE:
        out.append(Line("signup_stall", label, HUMAN,
                        f"24시간 지나도 확인 안 끝남 {stalled}/{mature}건 — 확인 단계 이탈 점검", count=stalled))
    if repeat >= SIGNUP_REPEAT_MIN:
        out.append(Line("signup_repeat", label, HUMAN,
                        f"같은 주소가 코드를 2번 이상 받고도 못 끝냄 {repeat}곳 — 코드 미도착·칸 사라짐 점검", count=repeat))
    if not out:
        out.append(Line("signup", label, OK, f"최근 {SIGNUP_WINDOW_H}시간 신청 {sum(len(v) for v in by_addr.values())}건"))
    return out


def hc_line(day: date) -> list[Line]:
    if day.weekday() != HC_WEEKDAY:
        return []
    return [Line("hc_inspection", "Health Canada 실사", HUMAN,
                 "원천 중단 — 보건부가 실사 DB 를 내림(10-31~, 공식 공지·복구 예정일 없음). 대체 원천 없음, 복구 대기(주 1회 알림)", count=1)]


FIELD_KEY_OF_REFILL = {"wl": "fda_wl"}      # 자동 메움 키 → 칸 대조 키(다른 것만)
REFILL_STATE_KO = {"unfillable": "요청 안 함", "pending": "메우는 중", "wait": "원천 대기", "human": "사람 필요"}


def refill_overlay(lines: list[Line], refill: Mapping[str, Any] | None, day: date) -> list[Line]:
    """자동 메움(N3) 결과를 문서 대조 줄에 겹친다. 마감(23:00) 뒤라 남은 것은 메우는 중이 아니라 사람 필요다."""
    if not isinstance(refill, Mapping) or str(refill.get("day") or "") != day.isoformat():
        return lines + [Line("refill", "자동 메움(N3)", HUMAN, "오늘 자동 메움 결과 없음(안 돎·실패)", count=1)]
    by_key: dict[str, list[Mapping[str, Any]]] = {}
    for r in refill.get("lines") or []:
        if isinstance(r, Mapping) and r.get("key"):
            by_key.setdefault(str(r["key"]), []).append(r)
    out = []
    for line in lines:
        rs = by_key.pop(line.key.removeprefix("reconcile:"), None) if line.key.startswith("reconcile:") else None
        if rs and line.state == HUMAN:
            if all(r.get("state") == "done" for r in rs):
                line = Line(line.key, line.label, OK, "아침 놓침 → 자동 메움·재대조 정상")
            else:
                notes = "; ".join(f"{REFILL_STATE_KO.get(str(r.get('state')), r.get('state'))} {r.get('reason')}"
                                  for r in rs if r.get("state") != "done")
                line = Line(line.key, line.label, HUMAN, f"{line.reason} · 자동 메움: {notes}"[:300],
                            line.count, line.items, line.url)
        elif rs:                                       # 문서 대조는 정상이어도 칸 재수집은 사람이 필요할 수 있다
            by_key[line.key.removeprefix("reconcile:")] = rs
        out.append(line)
    for key, rs in sorted(by_key.items()):             # 대조 줄에 안 실린 것(칸 결손 재수집 등) — 사람 필요만 올린다
        human = [r for r in rs if r.get("state") == "human"]
        for n, r in enumerate(human):
            ids = [str(i) for i in (r.get("ids") or [])[:MAX_IDS]]
            out.append(Line(f"refill:{key}" + (f":{n + 1}" if n else ""), f"{key} 자동 메움", HUMAN,
                            str(r.get("reason") or ""), int(r.get("count") or len(ids)), ids))
        # 결손 수에는 그대로 들어 있고, 자동으로는 줄지 않는 몫이다 — 칸 대조 줄에 수를 붙인다.
        note = ", ".join(f"{r.get('reason')} {r.get('count')}" for r in rs if r.get("state") == "unfillable")
        field_key = FIELD_KEY_OF_REFILL.get(key, key)
        for line in out if note else ():
            if line.key == f"field:{field_key}":
                line.reason += f" · 그중 {note}"
    if not refill.get("apply"):
        out.append(Line("refill", "자동 메움(N3)", OK, "쓰기 꺼짐(GRM_REFILL_APPLY) — 계획·dry 만"))
    return out + backlog_lines(refill)


def backlog_lines(refill: Mapping[str, Any]) -> list[Line]:
    """상한 이월 대기열(N4-2). 어제보다 줄었거나 오늘 처음 생겼으면 메우는 중, 안 줄었으면 사람 필요."""
    out = []
    for key, b in sorted((refill.get("backlog") or {}).items()):
        if not isinstance(b, Mapping) or not int(b.get("open") or 0):
            continue
        n, before = int(b["open"]), b.get("yesterday")
        since = f" · 가장 오래된 첫 관측 {b['oldest']}" if b.get("oldest") else ""
        if before is None or n < int(before):
            trend = "오늘 생김" if before is None else f"어제 {int(before)} → 오늘 {n}"
            out.append(Line(f"backlog:{key}", f"{key} 상한 이월", FILLING, f"대기열 {n} · {trend}{since}", n))
        else:
            out.append(Line(f"backlog:{key}", f"{key} 상한 이월", HUMAN,
                            f"대기열이 줄지 않음(어제 {int(before)} → 오늘 {n}){since}", n))
    return out


def build_lines(day: date, reconcile: Mapping[str, Any] | None,
                ledger_today: Mapping[str, Any] | None, ledger_yesterday: Mapping[str, Any] | None,
                refill: Mapping[str, Any] | None = None,
                country_blank: Mapping[str, Any] | None = None,
                signup: Any = None, now: datetime | None = None) -> list[Line]:
    incomplete_today = (ledger_today or {}).get("incomplete")
    incomplete_yesterday = (ledger_yesterday or {}).get("incomplete")
    lines = (reconcile_lines(reconcile, day) + ledger_lines(ledger_today)
             + field_lines(incomplete_today, incomplete_yesterday) + hc_line(day))
    # country_blank 을 주지 않은 호출(오프라인 검사)은 이 줄이 없다. main 은 읽기 실패도 dict 로 넘긴다.
    extra = country_blank_line(country_blank) if country_blank is not None else []
    # signup 도 같다 — 주지 않으면 줄이 없고, main 은 읽기 실패를 {"error":…}(=측정 결과 없음)로 넘긴다.
    if signup is not None:
        extra += signup_lines(signup, now or datetime.now(timezone.utc))
    return refill_overlay(lines, refill, day) + extra


def _unverified_tail(lines: list[Line]) -> str:
    if not lines:
        return ""
    return f" · 확인 못 함 {len(lines)}곳(" + "; ".join(f"{l.label}: {l.unverified[:80]}" for l in lines) + ")"


def _excluded_tail(lines: list[Line]) -> str:
    """규칙상 제외 — 소스별 사유 합계. 놓침이 아니므로 사람 필요로 올리지 않되, 0 과 구별되게 적는다."""
    parts = []
    for l in lines:
        if l.excluded:
            parts.append(f"{l.label} " + ", ".join(f"{k} {v}" for k, v in sorted(l.excluded.items())))
    return (" · 규칙상 제외: " + "; ".join(parts)) if parts else ""


def _confirmed_tail(lines: list[Line]) -> str:
    """확정된 빈칸(근거 있음) — 소스별 총수. 매일 다시 사람 필요로 세지 않되 숨기지 않는다."""
    parts = [f"{l.label} {sum(l.confirmed.values())}("
             + ", ".join(f"{k} {v}" for k, v in sorted(l.confirmed.items())) + ")"
             for l in lines if l.confirmed]
    return (" · 확정된 빈칸(총수): " + "; ".join(parts)) if parts else ""


def parse_state(body: str) -> dict[str, str]:
    m = STATE_RE.search(body or "")
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return {}
    since = data.get("since") if isinstance(data, dict) else None
    return {str(k): str(v) for k, v in since.items()} if isinstance(since, dict) else {}


def plan(day: date, lines: list[Line], prev_state: Mapping[str, str]) -> dict[str, Any]:
    """줄 → 이슈 계획. 사람 필요 항목별 처음 본 날을 이어 받아 'n일째'를 센다. 순수 함수."""
    human = [l for l in lines if l.state == HUMAN]
    unverified = [l for l in lines if l.unverified and l.state != HUMAN]
    tail = _unverified_tail(unverified) + _excluded_tail(lines) + _confirmed_tail(lines)
    if not human:
        return {"normal": True, "title": TITLE, "summary": f"{day.isoformat()} 전 소스 정상" + tail, "since": {}}
    since = {l.key: prev_state.get(l.key, day.isoformat()) for l in human}
    oldest = min(date.fromisoformat(v) for v in since.values())
    days = (day - oldest).days + 1
    title = f"{TITLE} — 사람 필요 {len(human)}곳" + (f" ({days}일째)" if days >= 2 else "")
    filling = [l for l in lines if l.state == FILLING]
    body = [f"## {day.isoformat()} 수집 완전성 일보", "", "### 사람 필요"]
    for l in human:
        age = (day - date.fromisoformat(since[l.key])).days + 1
        body.append(f"- {l.text()}" + (f" — **{age}일째**" if age >= 2 else ""))
    if filling:
        body += ["", "### 메우는 중"] + [f"- {l.text()}" for l in filling]
    if unverified:
        body += ["", "### 확인 못 함(일부 원천) — 놓침 0 이 '빠짐 없음'이 아니다"]
        body += [f"- {l.label} · {l.unverified}" for l in unverified]
    excluded_line = _excluded_tail(lines).lstrip(" ·")
    if excluded_line:
        body += ["", excluded_line]
    confirmed_line = _confirmed_tail(lines).lstrip(" ·")
    if confirmed_line:
        body += ["", confirmed_line]
    ok = [l.label for l in lines if l.state == OK and not l.unverified]
    body += ["", f"정상 {len(ok)}곳: " + (", ".join(ok) if ok else "—"),
             "", "사람이 하는 일: ① 원천 불가 복구(프록시·키·차단) ② 가드에 걸린 행 판독 ③ 근거 칸 확정.",
             "", f"<!-- completeness-daily {json.dumps({'since': since}, ensure_ascii=False)} -->"]
    return {"normal": False, "title": title, "body": "\n".join(body), "since": since,
            "summary": f"{day.isoformat()} 사람 필요 {len(human)}곳 · 메우는 중 {len(filling)}곳"}


# ── 읽기·알림 ─────────────────────────────────────────────────────────────────

def read_ledger(base: str, key: str, day: date) -> tuple[dict | None, dict | None]:
    prev = day - timedelta(days=1)
    resp = requests.get(f"{base.rstrip('/')}/rest/v1/coverage_daily",
                        headers={"apikey": key, "Authorization": f"Bearer {key}"},
                        params={"select": "*", "day": f"in.({prev.isoformat()},{day.isoformat()})"},
                        timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    rows = {str(r.get("day")): r for r in resp.json() if isinstance(r, dict)}
    return rows.get(day.isoformat()), rows.get(prev.isoformat())


def read_country_blank(base: str, key: str) -> dict | None:
    """grm_country_blank_docs()(192) — 공개 문서 중 국가 빈칸 수."""
    resp = requests.post(f"{base.rstrip('/')}/rest/v1/rpc/grm_country_blank_docs",
                         headers={"apikey": key, "Authorization": f"Bearer {key}",
                                  "Content-Type": "application/json"},
                         json={}, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, dict) else None


def read_signups(base: str, key: str, now: datetime) -> list | dict:
    """구독 확인 장부의 최근 48시간 — 세 칸만, 행 수 상한(created_at 색인 범위 읽기)."""
    since = (now - timedelta(hours=SIGNUP_WINDOW_H)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    resp = requests.get(f"{base.rstrip('/')}/rest/v1/{SIGNUP_TABLE}",
                        headers={"apikey": key, "Authorization": f"Bearer {key}"},
                        params={"select": "email_hash,created_at,consumed_at", "created_at": f"gte.{since}",
                                "order": "created_at.asc", "limit": str(SIGNUP_ROW_CAP)},
                        timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else {"error": "shape"}


def _gh(args: list[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True,
                          encoding="utf-8", timeout=30).stdout


def open_issue() -> dict[str, Any] | None:
    issues = json.loads(_gh(["issue", "list", "--label", LABEL, "--state", "open",
                             "--json", "number,title,body", "--limit", "5"]) or "[]")
    return min(issues, key=lambda i: i["number"]) if issues else None


def publish(result: Mapping[str, Any], existing: Mapping[str, Any] | None, run_url: str) -> str:
    suffix = f"\n\n실행: {run_url}" if run_url else ""
    if result["normal"]:
        if existing:
            _gh(["issue", "comment", str(existing["number"]), "--body", result["summary"] + suffix])
            _gh(["issue", "close", str(existing["number"])])
            return f"closed #{existing['number']}"
        return "normal"
    body = result["body"] + suffix
    if existing:
        _gh(["issue", "edit", str(existing["number"]), "--title", result["title"], "--body", body])
        _gh(["issue", "comment", str(existing["number"]), "--body", result["summary"]])
        return f"updated #{existing['number']}"
    _gh(["label", "create", LABEL, "--color", "B60205", "--force",
         "--description", "수집 완전성 일보(N6) — completeness_daily.py"])
    _gh(["issue", "create", "--title", result["title"], "--body", body,
         "--label", f"{LABEL},automation-warning"])
    return "created"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="수집 완전성 N6 일보")
    ap.add_argument("--reconcile", type=Path, default=Path("source-reconcile.json"),
                    help="그날 source_reconcile 결과(없으면 '대조 안 돎')")
    ap.add_argument("--refill", type=Path, default=Path("completeness-refill.json"),
                    help="그날 마지막 자동 메움 회차 결과(N3, 없으면 '자동 메움 안 돎')")
    ap.add_argument("--day", default="", help="KST 날짜(기본: 정오 전이면 전날, 아니면 오늘)")
    ap.add_argument("--json", default="completeness-daily.json")
    ap.add_argument("--apply", action="store_true", help="이슈 생성·갱신·닫기")
    ap.add_argument("--run-url", default="")
    args = ap.parse_args(argv)
    day = date.fromisoformat(args.day) if args.day else report_day()
    try:
        reconcile = json.loads(args.reconcile.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        reconcile = None
    try:
        refill = json.loads(args.refill.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        refill = None
    base = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    ledger_today = ledger_yesterday = country_blank = None
    signup: Any = None
    now = datetime.now(timezone.utc)
    read_error = ""
    if base.startswith("https://") and key:
        try:
            ledger_today, ledger_yesterday = read_ledger(base, key, day)
        except (requests.RequestException, ValueError) as exc:
            read_error = type(exc).__name__
        try:
            country_blank = read_country_blank(base, key)
        except (requests.RequestException, ValueError) as exc:
            country_blank = {"error": type(exc).__name__}   # '측정 결과 없음' → 사람 필요
        try:
            signup = read_signups(base, key, now)
        except (requests.RequestException, ValueError) as exc:
            signup = {"error": type(exc).__name__}         # '측정 결과 없음' → 사람 필요
    else:
        read_error = "SUPABASE 미설정"
    lines = build_lines(day, reconcile, ledger_today, ledger_yesterday, refill, country_blank, signup, now)
    if read_error:
        lines.append(Line("store", "일보 저장소 읽기", HUMAN, f"coverage_daily 읽기 실패({read_error})", count=1))
    existing = open_issue() if args.apply else None
    result = plan(day, lines, parse_state(str((existing or {}).get("body") or "")))
    Path(args.json).write_text(json.dumps({"day": day.isoformat(), **result,
                                            "lines": [l.__dict__ for l in lines]},
                                           ensure_ascii=False, indent=2), encoding="utf-8")
    print(result["summary"])
    if not result["normal"]:
        print(result["body"])
    if args.apply:
        print(publish(result, existing, args.run_url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
