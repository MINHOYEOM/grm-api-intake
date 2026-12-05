"""구독 폭탄 경보 — 최근 신규 구독 중 '가입 경로(SIGNUP_PATH) 빈칸' 비율을 매일 잰다.

배경(2026-12-04): 사이트 양식을 거치지 않고 Brevo 구독 주소로 직접 보내는 가짜 가입이 11-30 부터 쌓였다.
양식의 허니팟 칸은 직접 요청에는 소용없다. 사이트 양식으로 들어온 가입은 항상 경로 칸이 차므로,
'경로 빈칸 신규 가입'이 늘면 곧 직접 요청이다. 발송 단계 가드(newsletter.find_suspect_emails)는 이미 있다 —
이 경보는 발송 전에 **쌓이는 중임을 매일 알리는** 장치다(읽기 전용, Brevo GET 만).

판정: 최근 window_hours 안 신규 N명 중 빈칸 B명. N >= MIN_NEW 이고 B/N >= RATIO 이면 경보(exit 1).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import newsletter as nl  # noqa: E402

MIN_NEW = 3        # 이보다 적으면 비율이 의미 없다
RATIO = 0.5        # 빈칸 비율 경보선


def evaluate(contacts: list[dict[str, Any]], *, now: datetime, window_hours: int = 24,
             min_new: int = MIN_NEW, ratio: float = RATIO) -> dict[str, Any]:
    cutoff = now - timedelta(hours=window_hours)
    recent = []
    for c in contacts:
        created = nl._parse_utc(c.get("createdAt"))
        if created and created >= cutoff:
            recent.append(c)
    blank = [c for c in recent if nl.is_suspect_contact(c)]
    n, b = len(recent), len(blank)
    r = (b / n) if n else 0.0
    alarm = n >= min_new and r >= ratio
    return {
        "window_hours": window_hours, "new": n, "blank_path": b, "blank_ratio": round(r, 3),
        "alarm": alarm,
        "verdict": "alarm" if alarm else "ok",
        "sample": [nl.mask_email(str(c.get("email") or "")) for c in blank[:5]],
    }


def fetch_recent(sender: "nl.BrevoSender", since: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    offset = 0
    for _ in range(20):
        r = sender.s.get(sender._url("/contacts"),
                         params={"limit": 500, "offset": offset, "sort": "desc",
                                 "createdSince": since.strftime("%Y-%m-%dT%H:%M:%S.000Z")},
                         timeout=sender.timeout)
        sender._check(r)
        rows = (r.json() or {}).get("contacts") or []
        out.extend(rows)
        if len(rows) < 500:
            break
        offset += 500
    return out


def main(argv: "list[str] | None" = None) -> int:
    for _stream in (sys.stdout, sys.stderr):          # Windows cp949 콘솔서도 한글·— 출력
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--window-hours", type=int, default=24)
    ap.add_argument("--output", default="signup_path_alarm.json")
    args = ap.parse_args(argv)
    key = os.environ.get("NEWSLETTER_API_KEY", "")
    if not key:
        print("NEWSLETTER_API_KEY 없음 — 판정 못 함", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    sender = nl.BrevoSender(key)
    rows = fetch_recent(sender, now - timedelta(hours=args.window_hours))
    rep = evaluate(rows, now=now, window_hours=args.window_hours)
    Path(args.output).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False))
    return 1 if rep["alarm"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
