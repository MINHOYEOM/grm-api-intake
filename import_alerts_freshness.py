#!/usr/bin/env python3
"""[수입경보] 화면용 자료(web/data/import_alerts.json)가 원장보다 뒤처졌는지 본다. 읽기 전용.

왜: 원장(import_alert_listing)은 매일 맞는데 화면용 자료를 뽑는 갱신이 돌지 않아 11-09 에 멈춘 채
풀린 업체가 등재로 남았다(2026-12-23 발견). 일어나지 않은 실행은 스스로 경보를 울리지 않는다.

판정 — 날짜만 비교하지 않는다. 내용이 같으면 측정일이 며칠 묵어도 정상이다(변경이 없으면 파일을 쓰지 않는다).
  1) 원장과 화면용 자료의 행을 비교한다. 같으면 정상.
  2) 다르면 **반영되지 않은 가장 이른 변화일**을 찾는다: 새 등재=first_seen, 해제=delisted_on,
     재등재·품목 변경=이력(import_alert_event)의 날짜. 원장 마지막 확인일이 그날보다
     --max-lag-days(기본 3)일 넘게 앞서면 경보. 방금 생긴 변화는 갱신 PR 이 도는 중이므로 울리지 않는다.
     날짜를 알 수 없는 차이(도시·등재일 표기 정정)는 건수만 출력한다.
  3) 원장 확인 자체가 오늘(KST)보다 --max-lag-days 일 넘게 멈췄으면 경보. PC 중계가 아예 돌지 않으면
     실패한 실행도 없어 적재 워크플로의 이슈가 열리지 않는다.

exit: 0 = 정상 · 3 = 뒤처짐(경보) · 2 = 읽기 실패
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
import import_alerts_refresh as refresh

EVENT_TABLE = "import_alert_event"
DEFAULT_MAX_LAG_DAYS = 3
EXIT_STALE = 3
KST = timezone(timedelta(hours=9))


def _key(r: dict[str, Any]) -> tuple[str, str]:
    return str(r.get("alert_no")), str(r.get("firm_key"))


def judge(snapshot: dict[str, Any], rows: list[dict[str, Any]], events: list[dict[str, Any]], *,
          today: str, max_lag_days: int = DEFAULT_MAX_LAG_DAYS) -> dict[str, Any]:
    """순수 판정. rows 는 원장 행(last_seen·delisted_on 포함), events 는 {alert_no, firm_key, event_date}."""
    confirmed = refresh.ledger_confirmed_on(rows)
    ledger = {_key(r): r for r in refresh.build_snapshot(rows, measured_on=confirmed)["listings"]}
    raw = {_key(r): r for r in rows}
    shown = {_key(r): r for r in snapshot.get("listings") or []}
    measured = str(snapshot.get("measured_on") or "")

    first_event: dict[tuple[str, str], str] = {}
    for e in events:
        k, d = _key(e), str(e.get("event_date") or "")[:10]
        if d > measured and (k not in first_event or d < first_event[k]):
            first_event[k] = d

    listed, delisted, changed, undated, onsets = [], [], [], 0, []
    for k in sorted(set(ledger) | set(shown)):
        new, old = ledger.get(k), shown.get(k)
        if new == old:
            continue
        name = str((new or old or {}).get("firm_name") or "")
        if new and old is None:
            listed.append(name)
            onset = new["first_seen"]
        elif new and old and old.get("active") and not new["active"]:
            delisted.append(name)
            onset = str(raw[k].get("delisted_on") or "")[:10] or first_event.get(k, "")
        else:
            changed.append(name)
            onset = first_event.get(k, "")
        if onset:
            onsets.append(onset)
        else:
            undated += 1

    oldest = min(onsets, default="")
    lag = (date.fromisoformat(confirmed) - date.fromisoformat(oldest)).days if oldest else 0
    ledger_age = (date.fromisoformat(today) - date.fromisoformat(confirmed)).days
    reasons = []
    if lag > max_lag_days:
        reasons.append(f"화면용 자료 기준일 {measured}, 원장 마지막 확인일 {confirmed} — "
                       f"{oldest} 변화부터 {lag}일째 화면에 반영되지 않았다")
    if ledger_age > max_lag_days:
        reasons.append(f"원장 확인이 {confirmed} 에서 {ledger_age}일째 멈췄다 — PC 중계와 적재 실행을 확인한다")
    return {"measured_on": measured, "confirmed_on": confirmed, "oldest_unreflected": oldest,
            "lag_days": lag, "ledger_age_days": ledger_age, "listed": listed, "delisted": delisted,
            "changed": changed, "undated": undated, "reasons": reasons}


def render_report(v: dict[str, Any]) -> str:
    lines = [f"- {r}" for r in v["reasons"]] or ["정상 — 화면용 자료가 원장을 따라가고 있다."]
    lines += ["", f"화면용 자료 기준일 {v['measured_on']} · 원장 마지막 확인일 {v['confirmed_on']}",
              f"화면에 없는 새 등재 {len(v['listed'])}곳 · 아직 등재로 보이는 해제 {len(v['delisted'])}곳 · "
              f"내용이 바뀐 곳 {len(v['changed'])}곳(날짜 모름 {v['undated']}건)"]
    if v["delisted"]:
        more = f" 외 {len(v['delisted']) - 10}곳" if len(v["delisted"]) > 10 else ""
        lines.append("해제됐는데 등재로 보이는 곳: " + ", ".join(v["delisted"][:10]) + more)
    return "\n".join(lines) + "\n"


def fetch_events(base_url: str, key: str, since: str, *, http: Any = None) -> list[dict[str, Any]]:
    """화면용 자료 기준일보다 뒤에 생긴 변화 이력(처음 적재 표시 seed 는 뺀다)."""
    return refresh.fetch_table(base_url, key, EVENT_TABLE, {
        "select": "alert_no,firm_key,event,event_date", "event": "neq.seed",
        "event_date": f"gt.{since}", "order": "id.asc"}, http=http)


def main(argv: "list[str] | None" = None, *, fetch_rows=refresh.fetch_rows, fetch_events=fetch_events,
         today: str = "") -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="FDA 수입경보 화면용 자료 뒤처짐 점검(읽기 전용)")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--data", type=Path, default=refresh.DEFAULT_OUT)
    ap.add_argument("--max-lag-days", type=int, default=DEFAULT_MAX_LAG_DAYS)
    ap.add_argument("--report", type=Path, default=None, help="판정문을 쓸 파일(이슈 본문)")
    args = ap.parse_args(argv)

    creds = resolve_supabase_service_credentials(args)
    if creds is None:
        print("SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 필요합니다.", file=sys.stderr)
        return 2
    base = normalize_supabase_url(creds[0]) or ""
    snapshot = refresh._load_old(args.data)
    if not snapshot or not refresh._DATE_RE.match(str(snapshot.get("measured_on") or "")):
        print(f"화면용 자료를 읽을 수 없습니다: {args.data}", file=sys.stderr)
        return 2
    try:
        rows = fetch_rows(base, creds[1])
        events = fetch_events(base, creds[1], snapshot["measured_on"])
        verdict = judge(snapshot, rows, events, max_lag_days=args.max_lag_days,
                        today=today or datetime.now(KST).date().isoformat())
    except (RuntimeError, OSError, refresh.SnapshotError) as exc:
        print(f"읽기 실패: {exc}", file=sys.stderr)
        return 2
    text = render_report(verdict)
    print(text, end="")
    if args.report:
        args.report.write_text(text, encoding="utf-8", newline="\n")
    return EXIT_STALE if verdict["reasons"] else 0


if __name__ == "__main__":                                       # pragma: no cover
    sys.exit(main())
