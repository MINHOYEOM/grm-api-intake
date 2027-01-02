#!/usr/bin/env python3
"""공개 전 검사에 걸려 미룬 국문의 명단(translations/ko_held.json) — 잃지 않고, 오래 남으면 알린다.

일일 번역이 적용 결과(apply_report.json)와 그날 대기열(plan.json)로 갱신해 PR 에 함께 싣는다. 미룬 글은 국문이 비어 있어
다음 날 대기열에 다시 잡힌다. 대기열에서 빠진 글(이미 공개됨·대상 아님)과 이번에 통과한 글은 명단에서 지운다.
findings_backlog_monitor 가 MAX_AGE_DAYS 일을 넘긴 수를 기존 이슈로 알린다.
명단에는 번호·날짜·규칙 이름만 쓴다(원문·국문 글은 싣지 않는다).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_PATH = "translations/ko_held.json"
MAX_AGE_DAYS = 3
KST = timezone(timedelta(hours=9))


def load(path: str | Path) -> list[dict[str, Any]]:
    """명단. 파일이 없으면 빈 명단, 모양이 어긋나면 ValueError."""
    p = Path(path)
    if not p.is_file():
        return []
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
        for r in rows:
            date.fromisoformat(r["first_held"])
            r["finding_id"], r["rules"]
    except (OSError, json.JSONDecodeError, TypeError, KeyError) as exc:
        raise ValueError(type(exc).__name__) from exc
    return rows


def _rules(hold: dict[str, Any]) -> list[str]:
    return sorted({str(f["rule"]) for f in hold.get("found") or []} or {str(hold.get("reason") or "?")})


def update(rows: list[dict[str, Any]], *, held: list[dict[str, Any]], waiting: set[str], applied: set[str],
           today: date) -> list[dict[str, Any]]:
    """새 명단. held=이번에 미룬 항목, waiting=오늘 대기열 번호, applied=이번에 통과한 번호. 처음 미룬 날은 지킨다."""
    now = {str(h["finding_id"]): _rules(h) for h in held if h.get("finding_id")}
    keep = {r["finding_id"]: dict(r) for r in rows
            if r["finding_id"] in now or (r["finding_id"] in waiting and r["finding_id"] not in applied)}
    for fid, rules in now.items():
        keep[fid] = {"finding_id": fid, "first_held": keep.get(fid, {}).get("first_held") or today.isoformat(),
                     "rules": rules}
    return sorted(keep.values(), key=lambda r: (r["first_held"], r["finding_id"]))


def overdue(rows: list[dict[str, Any]], *, now: datetime, max_age_days: int = MAX_AGE_DAYS) -> list[dict[str, Any]]:
    today = now.astimezone(KST).date()
    return sorted((r for r in rows if (today - date.fromisoformat(r["first_held"])).days > max_age_days),
                  key=lambda r: r["first_held"])


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan", required=True, help="findings_translate.py --export 결과(그날 대기열 전부)")
    ap.add_argument("--report", required=True, help="findings_translate.py --apply 결과(apply_report.json)")
    ap.add_argument("--batch", required=True, help="이번에 만든 translations/outbox/<날짜>-batch.json")
    ap.add_argument("--review-held", nargs="*", default=[], help="대조하는 실행이 미룬 finding_id(적용 결과에 없는 것)")
    ap.add_argument("--path", default=DEFAULT_PATH)
    args = ap.parse_args(argv)
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    if report.get("ready") is not True:
        print("ko_held_ledger: 적용 결과가 ready 가 아니라 명단을 고치지 않는다", file=sys.stderr)
        return 1
    batch = json.loads(Path(args.batch).read_text(encoding="utf-8"))
    held = list(report.get("held") or []) + [{"finding_id": f, "reason": "review"} for f in args.review_held]
    rows = update(load(args.path), held=held,
                  waiting={str(i["finding_id"]) for i in plan.get("items") or []},
                  applied={str(i["finding_id"]) for i in batch}, today=datetime.now(KST).date())
    Path(args.path).write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"held": len(rows), "overdue": len(overdue(rows, now=datetime.now(timezone.utc)))}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
