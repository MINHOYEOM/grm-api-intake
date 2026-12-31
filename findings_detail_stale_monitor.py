#!/usr/bin/env python3
"""[2026-11-26] 483 상세 재번역(stale) 대기열 일일 감시 — 읽기 전용, 알림만.

왜: 원문 상세를 다시 읽어 고치면(`backfill_483_detail_refresh` — 쪽 끝 절단 소급 #1966 등) 국문이 이미 있는
행의 원문이 바뀌어 재번역이 필요해진다. 그 대기열을 만드는 `findings_detail_export.py --mode stale` 은 예약
실행·일일 번역 Routine 어디에도 연결돼 있지 않아, 사람이 부르지 않으면 **재번역이 아무도 모르게 멈춘다**.
번역 배치를 자동으로 만들지는 않는다 — 매일 stale 행 수를 세고, 줄지 않으면 알린다.

무엇을 세나: `findings_detail_export.fetch_inputs` + `build_queue(stale_only=True)` 를 **그대로** 부른다(같은
모집단·같은 짝 규칙·같은 산문 증가 조건). 규칙을 베끼지 않는다.

경보(`evaluate_trend`, 순수 함수): 오늘 stale > 0 이고, 3일 이상 전 기록(그중 가장 최근) 대비 줄지 않았으면
breach. 기록이 3일치가 안 되면 판정하지 않는다(warming_up — 조용한 초록이 아니라 상태로 남긴다).
기록은 워크플로가 Actions 캐시로 날마다 넘겨준다(`--history`). 캐시를 잃으면 다시 쌓는다(보고서에 표시).

[2026-12-25] **새 상세 대기(pending)** 도 함께 센다. 국문 상세가 아예 없는 행은 stale 이 아니라서 이 감시에 잡히지
않았고, 일일 번역은 표제만 한다 — 11-12 이후 공개된 483 의 상세가 한 건도 채워지지 않았는데 아무 경보도 없었다.
저장된 관찰에 상세가 있는데 국문이 없는 행을 세고(`build_queue` 기본 모드 그대로), 들어온 지(`ingested_at`)
`PENDING_DAYS` 일이 넘은 행이 하나라도 있으면 `pending.breaches` 에 싣는다. 이슈는 stale 과 따로 연다(종료 코드는
stale 판정 그대로). 판독이 깨져 옮길 수 없다고 사람이 정한 행은 `translations/detail_hold.json` 에 적고 `held` 로
따로 센다 — 원문 상세가 바뀌면(md5) 보류가 풀려 다시 대기로 잡힌다.

[2026-12-31] 늘어난 것이 되풀이·양식 칸뿐이라고 **사람이 확인한 행**은 `translations/detail_stale_accepted.json` 의
표식으로 빼고 `accepted` 로 따로 센다(원문이나 저장 영문이 바뀌면 다시 센다 — `findings_detail_export.load_accepted`).

계약: DB 쓰기 0. service-role 키는 보고서·로그에 넣지 않는다. 종료 코드 0 정상·warming_up / 1 breach·오류 /
2 자격 증명 없음.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

STALE_DAYS = 3
HISTORY_KEEP = 30
PENDING_DAYS = 7
HOLD_PATH = "translations/detail_hold.json"


def count_stale(findings: list[dict[str, Any]], raws: list[dict[str, Any]],
                accepted: dict[str, tuple[str, str]] | None = None) -> dict[str, int]:
    """재번역 대기열 크기(순수 함수) — export 의 stale 대기열과 같은 함수."""
    import findings_detail_export as fde
    queue, stats = fde.build_queue(findings, raws, stale_only=True, accepted=accepted)
    return {"stale": len(queue), "junk_only_skipped": int(stats.get("junk_only_skipped", 0)),
            "accepted": int(stats["accepted"]), "accepted_but_unseen": int(stats["accepted_but_unseen"]),
            "stale_chars": int(stats.get("chars", 0)), "with_ko": len(findings)}


def load_holds(path: str = HOLD_PATH) -> dict[str, str]:
    """보류 목록 → {finding_id: 보류할 때의 원문 상세 md5}. 파일이 없으면 보류 없음, 형식이 틀리면 예외."""
    p = Path(path)
    if not p.is_file():
        return {}
    return {str(x["finding_id"]): str(x["detail_text_md5"]) for x in json.loads(p.read_text(encoding="utf-8"))}


def split_held(queue: list[dict[str, Any]], holds: dict[str, str]) -> tuple[list[dict[str, Any]], int]:
    """(번역할 대기열, 보류 행 수) — 보류는 원문 상세 md5 까지 같을 때만(순수 함수)."""
    todo = [x for x in queue if holds.get(x["finding_id"])
            != hashlib.md5(x["detail_text"].encode("utf-8")).hexdigest()]
    return todo, len(queue) - len(todo)


def evaluate_pending(findings: list[dict[str, Any]], raws: list[dict[str, Any]], today: date,
                     holds: dict[str, str], *, days: int = PENDING_DAYS) -> dict[str, Any]:
    """새 상세 대기 판정(개수만, 순수 함수) — 대기열은 export 의 pending 과 같은 함수."""
    import findings_detail_export as fde
    queue, stats = fde.build_queue(findings, raws)
    todo, held = split_held(queue, holds)
    came = {str(f["finding_id"]): str(f.get("ingested_at") or "")[:10] for f in findings}
    cutoff = (today - timedelta(days=days)).isoformat()
    # 들어온 날을 모르는 행("")도 늦은 것으로 센다 — 조용히 빠지지 않게.
    overdue = [came[x["finding_id"]] for x in todo if came[x["finding_id"]] < cutoff]
    out: dict[str, Any] = {"pending": len(todo), "chars": sum(len(x["detail_text"]) for x in todo), "held": held,
                           "no_stored_detail": int(stats["no_detail"]), "ambiguous": int(stats["ambiguous"]),
                           "overdue": len(overdue), "oldest_ingested": min(overdue, default=None), "breaches": []}
    if overdue:
        out["breaches"].append({
            "code": "detail-pending-overdue", "value": len(overdue),
            "message": (f"들어온 지 {days}일이 넘었는데 상세가 비어 있는 483 지적 {len(overdue)}행 — 화면에는 표제만 "
                        "보입니다. `company/translation/findings-daily.md` 의 '483 새 상세' 절차로 번역해 주세요."),
        })
    return out


def merge_history(history: list[dict[str, Any]], today: date, counts: dict[str, int]) -> list[dict[str, Any]]:
    """오늘 기록을 넣은(같은 날이면 바꾼) 날짜순 기록, 최근 `HISTORY_KEEP` 일(순수 함수)."""
    day = today.isoformat()
    rows = [h for h in history if isinstance(h, dict) and str(h.get("date") or "") != day and h.get("date")]
    rows.append({"date": day, "stale": int(counts["stale"]),
                 "junk_only_skipped": int(counts.get("junk_only_skipped", 0))})
    rows.sort(key=lambda h: str(h["date"]))
    return rows[-HISTORY_KEEP:]


def evaluate_trend(history: list[dict[str, Any]], today: date, *, days: int = STALE_DAYS) -> dict[str, Any]:
    """stale 이 `days` 일 넘게 줄지 않았나(순수 함수). history 는 오늘 기록을 포함한 날짜순 목록."""
    by_day = {str(h["date"]): int(h.get("stale") or 0) for h in history if h.get("date")}
    now = by_day.get(today.isoformat())
    if now is None:
        return {"status": "error", "reason": "no-today-entry", "breaches": []}
    cutoff = (today - timedelta(days=days)).isoformat()
    older = sorted(d for d in by_day if d <= cutoff)
    if now == 0:
        return {"status": "ok", "stale": 0, "baseline": None, "breaches": []}
    if not older:
        return {"status": "warming_up", "stale": now, "baseline": None, "breaches": [],
                "reason": f"기록 {len(by_day)}일 — {days}일 전 기록이 아직 없다"}
    base_day = older[-1]
    base = by_day[base_day]
    out = {"stale": now, "baseline": {"date": base_day, "stale": base}, "breaches": []}
    if base > 0 and now >= base:
        out["status"] = "failure"
        out["breaches"].append({
            "code": "detail-stale-not-decreasing", "value": now, "baseline": base, "since": base_day,
            "message": (f"483 상세 재번역 대기(stale) {now}행이 {base_day}({base}행) 이후 {days}일 넘게 줄지 "
                        "않았습니다 — `findings_detail_export.py --mode stale` 로 대기열을 만들어 번역팀에 넘겨 주세요."),
        })
    else:
        out["status"] = "ok"
    return out


def run(findings: list[dict[str, Any]], raws: list[dict[str, Any]], history: list[dict[str, Any]],
        today: date, accepted: dict[str, tuple[str, str]] | None = None
        ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(보고서, 새 기록) — 순수 함수(네트워크 0)."""
    counts = count_stale(findings, raws, accepted)
    new_history = merge_history(history, today, counts)
    trend = evaluate_trend(new_history, today)
    report = {"checked_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "date": today.isoformat(), **counts, **trend, "history_days": len(new_history)}
    return report, new_history


def _load_history(path: str | None) -> tuple[list[dict[str, Any]], bool]:
    if not path or not Path(path).is_file():
        return [], False
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], False
    return (data if isinstance(data, list) else []), True


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="483 상세 재번역(stale) 대기열 일일 감시(읽기 전용, 알림만).")
    p.add_argument("--history", help="일별 기록 JSON(읽고 오늘 기록을 넣어 다시 쓴다).")
    p.add_argument("--output", help="보고서 JSON 경로.")
    p.add_argument("--today", help="기준일 YYYY-MM-DD(기본: 오늘 UTC).")
    p.add_argument("--export-dir", help="stale 행이 있으면 재번역 원문 묶음(R-*.json)을 이 폴더에 쓴다 — "
                                        "findings_detail_export --mode stale 과 같은 함수(로컬 전용 — 이름이 든 원문이라 워크플로에서 쓰지 않는다).")
    p.add_argument("--supabase-url")
    p.add_argument("--service-role-key")
    args = p.parse_args(argv)

    from grm_cli import normalize_supabase_url as _normalize_base_url
    from grm_cli import resolve_supabase_service_credentials as _resolve_credentials
    import findings_detail_export as fde

    creds = _resolve_credentials(args)
    if creds is None:
        print("findings_detail_stale_monitor: Supabase 자격 증명 필요", file=sys.stderr)
        return 2
    today = date.fromisoformat(args.today) if args.today else datetime.now(timezone.utc).date()
    history, had_history = _load_history(args.history)
    try:
        base = _normalize_base_url(creds[0])
        findings, raws = fde.fetch_inputs(base, creds[1], "stale")
        fresh = fde.fetch_findings(base, creds[1], "pending")
        accepted = fde.load_accepted()
        pending = evaluate_pending(fresh, raws, today, load_holds())
    except Exception as exc:  # noqa: BLE001 — 키를 싣지 않게 예외 타입만
        report = {"status": "error", "date": today.isoformat(), "breaches": [],
                  "errors": [f"fetch failed ({type(exc).__name__})"]}
        new_history = history
    else:
        report, new_history = run(findings, raws, history, today, accepted)
        report["errors"] = []
        report["pending"] = pending
        if args.export_dir and int(report.get("stale") or 0) > 0:
            exported = fde.export_queue(findings, raws, Path(args.export_dir), "stale")
            report["export"] = {"dir": args.export_dir, "shards": exported["shards"]}
    report["history_restored"] = had_history
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    if args.history:
        Path(args.history).write_text(json.dumps(new_history, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 1 if report["status"] in ("failure", "error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
