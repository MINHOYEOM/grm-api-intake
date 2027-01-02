#!/usr/bin/env python3
"""[적체 예방 2026-11-26] 일일 번역 배치의 대상 고르기 — 건수 대신 글자 예산, 긴 행 기아 없음.

실측: 11-24 에 원문 중앙값 7,568자인 WL 263행이 한꺼번에 들어왔다. 일일 지시문은 "최신순 100건, 품질이 어려우면
건수를 줄인다"였고, 번역 세션이 매일 짧은 행만 골라 긴 행을 다음 날로 넘겼다(#1981 '긴 원문 42건 이월').
다음 날도 같은 기준이라 긴 행은 영원히 밀리고, 백로그 모니터가 이틀 연속 319 로 빨갛게 됐다.

규칙(결정론 — 번역 세션의 판단에 맡기지 않는다):
- 예산 = 원문 글자 수(기본 40,000자)와 건수(기본 100건) 중 먼저 닿는 쪽.
- 두 줄에서 번갈아 뽑는다: A = published_date 최신순(새 문서가 빨리 공개되게),
  B = published_date 오래된 순(밀린 행이 언젠가 반드시 뽑히게). 어느 줄도 행을 건너뛰지 않는다.
- 줄의 맨 앞 행이 남은 예산보다 길어도 그날 첫 행이면 넣는다(한 행이 예산보다 커서 영원히 못 뽑히는 일 방지).
- 잔여 글자 수가 예산의 5일치를 넘으면 backlog_alert=true — 일일 배치로는 따라잡을 수 없으니 사람·번역팀이 일괄 처리할 신호.
- [따라잡기 2026-12-20] 경보만 있고 처리량은 고정이라, 12-13 대량 유입(WL 약 100행·38만 자)이 일일 4만 자로 2주 가까이 걸렸고
  경보 이슈는 방치됐다. 잔여가 하루치를 넘으면 그날 예산을 스스로 키운다 — 잔여만큼, 하한 4만·상한 12만 자
  (effective_budget). --catchup-cap 0 이면 끈다.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import hc_standard_ko
import ko_held_ledger

DEFAULT_MAX_CHARS = 40_000
DEFAULT_MAX_ROWS = 100
ALERT_DAYS = 5
DEFAULT_CATCHUP_CAP = 120_000


def _len(item: dict[str, Any]) -> int:
    return len(item.get("finding_text") or "")


def effective_budget(total_chars: int, base: int = DEFAULT_MAX_CHARS,
                     cap: int = DEFAULT_CATCHUP_CAP) -> int:
    """잔여 원문 전체를 그날 비우되 하한 base·상한 cap. 순수 함수.
    3일에 나누는 식은 꼬리가 길어져(매일 남은 것의 1/3) 쓰지 않는다 — 상한만큼 매일 퍼내고 마지막 날 남은 전부를 비운다."""
    if cap <= base:
        return base
    return max(base, min(cap, total_chars))


def pick(items: list[dict[str, Any]], max_chars: int = DEFAULT_MAX_CHARS,
         max_rows: int = DEFAULT_MAX_ROWS, first: set[str] | None = None) -> dict[str, Any]:
    """plan items → {"items": 고른 행, "remaining_rows", "remaining_chars", "backlog_alert"}. 순수 함수.
    first = 전에 공개 전 검사에 걸려 미룬 번호 — 예산 안에서 오래된 것부터 먼저 넣는다(ko_held_ledger)."""
    key = lambda x: (x.get("published_date") or "", x.get("finding_id") or "")  # noqa: E731
    newest = sorted(items, key=key, reverse=True)
    oldest = list(reversed(newest))
    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()
    used = 0
    for item in (x for x in oldest if x["finding_id"] in (first or set())):
        if len(chosen) < max_rows and (not chosen or used + _len(item) <= max_chars):
            chosen.append(item)
            seen.add(item["finding_id"])
            used += _len(item)
    lanes = [newest, oldest]
    pos = [0, 0]
    blocked = [False, False]
    turn = 0
    while len(chosen) < max_rows and not all(blocked):
        lane = turn % 2
        turn += 1
        if blocked[lane]:
            continue
        seq = lanes[lane]
        while pos[lane] < len(seq) and seq[pos[lane]]["finding_id"] in seen:
            pos[lane] += 1
        if pos[lane] >= len(seq):
            blocked[lane] = True
            continue
        item = seq[pos[lane]]
        size = _len(item)
        if chosen and used + size > max_chars:
            blocked[lane] = True  # 건너뛰지 않는다 — 이 줄은 오늘 여기서 멈춘다
            continue
        chosen.append(item)
        seen.add(item["finding_id"])
        used += size
        pos[lane] += 1
    rest = [x for x in items if x["finding_id"] not in seen]
    remaining_chars = sum(_len(x) for x in rest)
    return {
        "items": chosen,
        "picked_chars": used,
        "remaining_rows": len(rest),
        "remaining_chars": remaining_chars,
        "backlog_alert": remaining_chars > max_chars * ALERT_DAYS,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("plan", help="findings_translate.py --export 결과(plan.json) — 고치지 않는다")
    ap.add_argument("--output", required=True, help="고른 행만 담은 JSON(번역할 목록)")
    ap.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    ap.add_argument("--catchup-cap", type=int, default=DEFAULT_CATCHUP_CAP,
                    help="적체(잔여>예산 5일치)일 때 그날 예산 상한. 0 이면 따라잡기 끔")
    ap.add_argument("--held-list", default=ko_held_ledger.DEFAULT_PATH, help="먼저 다시 옮길 보류 명단(없으면 빈 명단)")
    ap.add_argument("--max-rows", type=int, default=DEFAULT_MAX_ROWS)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    with open(args.plan, encoding="utf-8") as fh:
        plan = json.load(fh)
    plan_items = plan.get("items") or []
    # 캐나다 글 중 문장이 모두 표준표에 있는 것은 국문을 채워 싣는다 — 번역하지 않으니 예산에서 뺀다.
    done, plan_items = hc_standard_ko.prefill(plan_items, hc_standard_ko.load())
    budget = effective_budget(sum(_len(x) for x in plan_items), args.max_chars, args.catchup_cap)
    result = pick(plan_items, budget, args.max_rows, {r["finding_id"] for r in ko_held_ledger.load(args.held_list)})
    result["budget_chars"] = budget
    result["items"] += done
    result["standard_rows"] = len(done)
    # 채운 파일을 그대로 --apply 에 넣을 수 있게 — 이 칸이 없으면 적용 도구가 배치 전체를 거부한다.
    result["schema_version"] = plan.get("schema_version")
    result["backlog_alert"] = result["remaining_chars"] > args.max_chars * ALERT_DAYS
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    summary = {k: result[k] for k in ("budget_chars", "picked_chars", "remaining_rows", "remaining_chars", "backlog_alert")}
    summary["picked_rows"] = len(result["items"])
    summary["standard_rows"] = len(done)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
