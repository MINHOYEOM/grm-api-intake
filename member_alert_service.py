#!/usr/bin/env python3
"""회원 시그널 알림 메일 — 하루 한 통, 등록 회사에 이어진 소식 줄과 마이페이지 주소(LLM 0, 기본 꺼짐).

언제: 새 시그널이 나온 날, 기한 90·30·7일 전(기한마다 각 한 번). 지난 기한은 보내지 않는다(12-30 — 등록 때 이미 지난 것도).
회원에게 묻지 않는다. 제품이 공고 대상이면 해당할 수 있는 기한 날짜를 모두 센다(mfds_reeval.deadlines 의 tracks.
가장 이른 next_due 하나만 보면 갈래가 다른 뒤 기한의 90일 전 알림이 앞 기한이 지날 때까지 밀린다).

알릴 일의 열쇠 = 시그널|품목|기한 날짜|구간(90·30·7). 옛 기록의 over 열쇠는 더 만들지 않는다. 표 member_alert_mail 에 남고 같은 열쇠는 다시 보내지 않는다.
  - 구간은 '오늘 들어 있는 가장 급한 칸'이다. 30일 전 실행이 빠졌으면 29일 전에 30 칸으로 나간다. 지나간 90 칸은 따로 보내지 않는다.
  - 날짜가 열쇠에 있어 공고 날짜가 바뀌면 새 열쇠가 되어 다시 센다.
  - 반송·막힘으로 닿지 못한 줄의 열쇠는 '알린 것'으로 치지 않는다. 주소가 고쳐지면 그때도 남은 일만 다시 나간다.
메일의 소식 줄: 시그널마다 가장 급한 갈래 하나로, 종류·제목(원문)·기관·공개일·기한·해당 제품(이름 하나와 수)을 적는다
  (member_alert_copy.MAX_ITEMS 건까지). 제목 등은 235 이 member_alert_inputs 의 signals 줄에 더한 칸이다. 칸이 없는 옛 함수면 줄 없이 건수만 나간다.
  해당 제품은 코드·이름이 정확히 맞은 등록 회사 제품(match.seqs)만이다. 'check' 로 남은 것·회사 단위 처분·실사·원료 규제에는 없다.
'확인함'은 12-30 화면에서 뺐다. 처리 상태로 알림을 줄이지 않는다(225 의 confirmed 는 235 부터 늘 빈 배열이고 읽지 않는다).
보내지 않는 것: 정상이 아닌 품목, 지난 기한.

받는 사람: 마이페이지에서 알림 메일을 직접 켠 회원만(표의 기본은 끔). 켜지 않은 회원의 자료는 읽지도 않는다.

하루 한 통: (회원, 날짜) 줄을 먼저 잡고(status sending) 보낸다. 줄을 못 잡으면 보내지 않는다. 발송 요청은 한 번만 하고 되풀이하지
않는다(끊긴 요청을 다시 보내면 두 통이 된다). '보내는 중'에 멈춘 줄은 다음 날 실행이 Brevo 기록으로 가른다.
  기록이 있으면 보낸 것으로, 없으면 못 보낸 것으로 적고 그날 다시 보낸다. 기록을 못 읽으면 그대로 두고 날마다 다시 묻는다(두 번 보내지 않는 쪽).
보관: 1년 지난 기록은 지운다(기한이 남은 줄은 둔다). 지난 기한은 알리지 않으므로 지운 뒤에도 다시 나가지 않는다.
한도: Brevo 무료 하루 300통을 뉴스레터·구독 확인 메일과 함께 쓴다. 하루에 MAX_SENDS 통까지(두 번 돌아도 합쳐서), 급한 순서로 보낸다.
  넘친 회원은 기록을 남기지 않아 다음 날 다시 계산돼 나간다. Brevo 가 한도로 거절하면 그 자리에서 멈춘다.

공개 실행 기록에는 이메일·회원 번호·회사·제품·제목·건수를 적지 않는다. 리포트는 됐는지와 오류 종류뿐이다. 건수는 표에만 있다.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import quote

import requests

import member_alert_copy
from mfds_reeval import deadlines
from watchlist_notify_service import (
    SITE_BASE_URL_DEFAULT, _headers, _request_with_retry, crash_note, fetch_user_emails,
)

KST = timezone(timedelta(hours=9))
BUCKETS = (7, 30, 90)
MAX_SENDS = 100
CHECK_DAYS = 3                 # 도착 여부를 Brevo 기록에서 되짚는 날수
STALE_DAYS = 330               # 보관 1년보다 짧아야 한다
PAGE = 20
TABLE = "member_alert_mail"
_BREVO = "https://api.brevo.com/v3"


# ── 알릴 일(순수) ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Todo:
    kind: str                  # member_alert_copy.KINDS
    keys: tuple[str, ...]      # 이 일로 '알림'이 되는 열쇠
    unit: tuple[str, ...]      # 건수를 세는 단위(화면 위쪽 숫자와 같은 단위)
    signal: str
    due: str = ""              # 기한 알림이면 그 기한 날짜


def bucket(due: str, today: str) -> str:
    """기한마다 90·30·7일 전 각 한 번. 지난 기한은 보내지 않는다(12-30 — '확인함'이 없어져 되풀이를 막을 수 없다).
    늦게 등록·발송해 앞 갈래를 건너뛰면 지금 든 갈래 하나만 간다."""
    left = (date.fromisoformat(due) - date.fromisoformat(today)).days
    if left < 0:
        return ""
    return next((str(b) for b in BUCKETS if left <= b), "")


def item_todos(signal: dict[str, Any], seq: str, today: str, since: str = "") -> list[Todo]:
    sid = signal["id"]
    stages = [x for t in deadlines(signal, today)["tracks"] for x in t["stages"]]
    out = []
    for d in sorted({x["due"] for x in stages if x["due"]}):
        b = bucket(d, today)
        if b:
            out.append(Todo("due" + b, (f"{sid}|{seq}|{d}|{b}",), (sid, d), sid, d))
    return out


def member_todos(m: dict[str, Any], today: str) -> list[Todo]:
    """회원 한 사람의 자료(member_alert_inputs 의 줄) → 오늘 기준 알릴 일 전부(이미 알린 것 포함)."""
    active = set(m.get("active") or [])
    seen = set(m.get("seen") or [])
    starts = m.get("starts") or {}   # 품목 → 그 회사의 시작한 날. 없으면 회원의 시작한 날(since)
    out: list[Todo] = []
    for s in m.get("signals") or []:
        sid, match = s["id"], s.get("match") or {}
        live = [q for q in [*(match.get("seqs") or []), *(match.get("check_seqs") or [])] if q in active]
        # 회수·처분은 만료·취하 제품에도 남고, 회사·적합판정·제형 전체에 내린 처분은 이어진 제품이 없다(match 가 빔).
        # 실사(inspection)는 제조소에 대한 것이라 늘 이어진 제품이 없다. 지난 실사는 표 쪽(225 의 seen)이 거른다.
        # 목록 함수가 이미 이 회원의 회사 것만 주므로 모두 알린다. 원료 규제(families·actives·excipients)는 새 시그널로만 알리고,
        # 해당 제품이 없으면(235 products.n = 0) 보내지 않는다 — 화면도 그 회원에게 보이지 않는다. 칸이 없으면(제형까지 맞추는 것) 예전대로.
        ingr = bool(match.get("families")) or isinstance(match.get("actives"), list) or isinstance(match.get("excipients"), list)
        p = s.get("products")
        shown = live or s.get("kind_code") in ("recall", "action", "inspection") or (
            ingr and (int(p.get("n") or 0) > 0 if isinstance(p, dict) else bool(match.get("families"))))
        if shown and sid not in seen:
            out.append(Todo("new", (f"{sid}|new",), (sid,), sid))
        # 기한은 재평가 공고·품목 갱신·재심사 종료(238)와 자기 적합판정서 만료 예정(238)에만 있다(카보머의 날짜는 USP 삭제 공식일).
        # 적합판정서는 제조소의 것이라 이어진 제품이 없다 — 품목 자리를 비워 한 번만 센다.
        if s.get("kind_code") in ("reevaluation", "renewal", "reexam", "cert"):
            for q in live or ([""] if s["kind_code"] == "cert" else []):
                out += item_todos(s, q, today, starts.get(q, m["since"]))
    return out


def pending(todos: list[Todo], told: set[str]) -> list[Todo]:
    return [t for t in todos if any(k not in told for k in t.keys)]


def tally(todos: list[Todo]) -> dict[str, int]:
    return {k: n for k in member_alert_copy.KINDS if (n := len({t.unit for t in todos if t.kind == k}))}


def by_signal(todos: list[Todo]) -> list[dict[str, Any]]:
    """마이페이지의 '메일로 받지 못한 알림' 줄: 시그널마다 가장 급한 갈래 하나."""
    best: dict[str, str] = {}
    for t in sorted(todos, key=lambda t: member_alert_copy.KINDS.index(t.kind)):
        best.setdefault(t.signal, t.kind)
    return [{"signal": s, "kind": k} for s, k in best.items()]


def screen_title(s: dict[str, Any]) -> str:
    """서버가 만든 제목 셋(238)을 화면과 같은 말로 — member-company-data.js reword. 원문 제목은 그대로."""
    t = str(s.get("title") or "")
    if s.get("consign"):
        return re.sub(r"^위탁 제조소 ", "수탁사 ", t)
    if s.get("kind_code") == "cert":
        return re.sub(r"적합판정서 만료 예정$", "적합판정서 유효기간 만료", t)
    return "재심사기간 만료" if s.get("kind_code") == "reexam" and t == "재심사 종료" else t


def mail_items(todos: list[Todo], signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """메일의 소식 줄 — by_signal 과 같은 규칙(시그널마다 가장 급한 갈래 하나). 기한은 그 갈래의 가장 이른 날짜."""
    meta = {s.get("id"): s for s in signals}
    best: dict[str, Todo] = {}
    for t in sorted(todos, key=lambda t: (member_alert_copy.KINDS.index(t.kind), t.due or "9")):
        best.setdefault(t.signal, t)
    out = []
    for sid, t in best.items():
        s = meta.get(sid) or {}
        if not (s.get("title") or s.get("title_en")):
            continue
        out.append({"kind": t.kind, "title": screen_title(s), "title_en": s.get("title_en") or "",
                    "label": s.get("kind") or "", "label_en": s.get("kind_en") or "",
                    "org": s.get("src") or "", "org_en": s.get("src_en") or "",
                    "date": str(s.get("published") or "")[:10], "due": t.due or str(s.get("due") or "")[:10],
                    "product": (s.get("products") or {}).get("name") or "", "product_en": (s.get("products") or {}).get("name_en") or "",
                    "products": int((s.get("products") or {}).get("n") or 0), "uses": bool(s.get("uses"))})
    return out


def urgency(counts: dict[str, int]) -> int:
    return min(member_alert_copy.KINDS.index(k) for k in counts)


def off_token(uid: str, secret: str) -> str:
    """메일 하단의 한 번에 끄기 열쇠 — supabase/functions/member-alert-off/logic.ts 와 같은 규칙. 비밀값이 없으면 ''.
    열쇠는 서명뿐이다(회원 번호·이메일이 주소에 드러나지 않는다). 함수가 알림 설정 줄마다 서명을 다시 만들어 맞춰 본다."""
    if not secret:
        return ""
    sig = hmac.new(secret.encode(), ("member-alert-off:" + uid).encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).decode().rstrip("=")


# ── 바깥(회원 자료·발송 기록·Brevo) ───────────────────────────────────────────
class Failed(Exception):
    """오류 종류만 담는다. 서버가 돌려준 글은 담지 않는다."""


class Store:
    def __init__(self, url: str, key: str):
        self.url, self.key = url.rstrip("/"), key

    def _call(self, method: str, path: str, what: str, *, params=None, body=None, prefer: str = "") -> Any:
        headers = dict(_headers(self.key))
        if prefer:
            headers["Prefer"] = prefer
        _s, data, err = _request_with_retry(method, f"{self.url}/rest/v1/{path}", headers=headers,
                                            params=params, json_body=body)
        if err:
            raise Failed(f"{what}:{err}")
        return data

    def members(self) -> list[dict[str, Any]]:
        out, after = [], None
        while True:
            rows = self._call("POST", "rpc/member_alert_inputs", "members", body={"p_after": after, "p_limit": PAGE}) or []
            out += rows
            if len(rows) < PAGE:
                return out
            after = rows[-1]["user_id"]

    def prune(self) -> None:
        self._call("POST", "rpc/member_alert_prune", "prune", body={})

    def emails(self, ids: set[str]) -> dict[str, str]:
        out, err = fetch_user_emails(self.url, self.key, ids)
        if err:
            raise Failed(f"emails:{err}")
        return out

    def open_mails(self, since: str) -> list[dict[str, Any]]:
        """도착을 아직 모르는 줄. '보내는 중'에 멈춘 줄은 풀릴 때까지 날마다 본다."""
        return self._call("GET", TABLE, "mails", params={
            "select": "user_id,day,status,message_id", "or": f"(status.eq.sending,and(status.eq.sent,day.gte.{since}))",
            "order": "day,user_id", "limit": 1000}) or []

    def claim(self, row: dict[str, Any]) -> bool:
        """오늘 줄을 잡는다. 이미 있으면 False. 같은 날 확실히 못 보낸 줄(failed)만 다시 잡는다."""
        got = self._call("POST", TABLE, "claim", body=row, prefer="resolution=ignore-duplicates,return=representation")
        if got:
            return True
        return bool(self._call("PATCH", TABLE, "claim", params={
            "user_id": f"eq.{row['user_id']}", "day": f"eq.{row['day']}", "status": "eq.failed"},
            body={k: v for k, v in row.items() if k not in ("user_id", "day")}, prefer="return=representation"))

    def mark(self, user_id: str, day: str, **change: Any) -> None:
        self._call("PATCH", TABLE, "mark", params={"user_id": f"eq.{user_id}", "day": f"eq.{day}"},
                   body=change, prefer="return=minimal")


class Mailer:
    def __init__(self, api_key: str, sender_name: str, sender_email: str):
        self.headers = {"api-key": api_key, "accept": "application/json", "content-type": "application/json"}
        self.sender = {"name": sender_name, "email": sender_email}

    def refused(self, email: str) -> str:
        """이 주소가 막혀 있으면 까닭('bounce'·'unsubscribed'), 아니면 ''. Brevo 의 막힘 목록과 연락처의 수신 거부를 본다."""
        code = self.blocked().get(email.lower())
        if code:
            return "bounce" if code in ("hardBounce", "adminBlocked") else "unsubscribed"
        s, data, err = _request_with_retry("GET", f"{_BREVO}/contacts/{quote(email, safe='')}", headers=self.headers)
        if s == 404:
            return ""
        if err:
            raise Failed(f"contact:{err}")
        return "unsubscribed" if (data or {}).get("emailBlacklisted") is True else ""

    def blocked(self) -> dict[str, str]:
        if not hasattr(self, "_blocked"):
            out: dict[str, str] = {}
            for off in range(0, 100_000, 100):
                _s, data, err = _request_with_retry("GET", f"{_BREVO}/smtp/blockedContacts", headers=self.headers,
                                                    params={"limit": 100, "offset": off})
                if err:
                    raise Failed(f"blocked:{err}")
                rows = (data or {}).get("contacts") or []
                for r in rows:
                    out[str(r.get("email") or "").lower()] = str((r.get("reason") or {}).get("code") or "unknown")
                if len(rows) < 100:
                    break
            self._blocked = out
        return self._blocked

    def events(self, email: str, since: str, until: str) -> list[dict[str, Any]]:
        _s, data, err = _request_with_retry("GET", f"{_BREVO}/smtp/statistics/events", headers=self.headers, params={
            "email": email, "startDate": since, "endDate": until, "tags": "member-alert", "limit": 100})
        if err:
            raise Failed(f"events:{err}")
        return (data or {}).get("events") or []

    def send(self, to: str, mail: dict[str, str], off_url: str = "") -> tuple[str, str]:
        """(결과, 메시지 번호). 결과: sent · limit(한도) · failed(확실히 안 나감) · unknown(나갔는지 모름). 한 번만 요청한다.
        off_url = 메일 앱의 한 번 누르기(RFC 8058)로 끄는 주소. 없으면 종전대로 mailto 만."""
        unsub = f"<mailto:{self.sender['email']}?subject=unsubscribe-member-alert>"
        headers = {"List-Unsubscribe": f"<{off_url}>, {unsub}" if off_url else unsub}
        if off_url:
            headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        body = {"sender": self.sender, "to": [{"email": to}], "replyTo": {"email": self.sender["email"]},
                "subject": mail["subject"], "htmlContent": mail["html"], "textContent": mail["text"],
                "headers": headers, "tags": ["member-alert"]}
        try:
            r = requests.post(f"{_BREVO}/smtp/email", headers=self.headers, json=body, timeout=20)
        except requests.exceptions.RequestException:
            return "unknown", ""
        if r.status_code in (402, 429):
            return "limit", ""
        if r.status_code >= 500:
            return "unknown", ""
        if r.status_code >= 400:
            try:
                code = str((r.json() or {}).get("code") or "")
            except (ValueError, AttributeError):
                code = ""
            return ("limit" if code == "not_enough_credits" else "failed"), ""
        try:
            return "sent", str((r.json() or {}).get("messageId") or "")
        except (ValueError, AttributeError):
            return "sent", ""


def outcome(row: dict[str, Any], events: list[dict[str, Any]]) -> str:
    """Brevo 기록으로 본 이 줄의 상태. 바꿀 것이 없으면 ''. 열어 봤는지는 보지 않는다."""
    mine = [e for e in events if not row.get("message_id") or e.get("messageId") == row["message_id"]]
    names = {str(e.get("event") or "") for e in mine}
    if "delivered" in names:
        return "delivered"
    if names & {"hardBounces", "bounces", "blocked", "invalid", "error"}:
        return "bounced"
    if names:
        return "sent" if row["status"] == "sending" else ""
    return "failed" if row["status"] == "sending" else ""


# ── 실행 ──────────────────────────────────────────────────────────────────────
def settle(store: Store, mailer: Mailer, today: str, note: Callable[[str], None]) -> None:
    """지난 며칠 보낸 줄의 도착·반송을 적는다. 오늘 줄은 건드리지 않는다(아직 기록이 안 왔을 수 있다)."""
    since = (date.fromisoformat(today) - timedelta(days=CHECK_DAYS)).isoformat()
    rows = [r for r in store.open_mails(since) if r["day"] < today]
    emails = store.emails({r["user_id"] for r in rows}) if rows else {}
    for r in rows:
        if not emails.get(r["user_id"]):
            continue
        try:
            new = outcome(r, mailer.events(emails[r["user_id"]], r["day"], today))
            if new:
                store.mark(r["user_id"], r["day"], status=new, reason="bounce" if new == "bounced" else None)
        except Failed as exc:
            note(str(exc))


def mail_hours(now: "datetime | None" = None) -> bool:
    """메일을 보내도 되는 시각인가(07~21시 KST). 월요일은 수집이 새벽에 여러 번 끝난다."""
    return 7 <= (now or datetime.now(timezone.utc)).astimezone(KST).hour < 21


def run(store: Store, mailer: "Mailer | None", *, send: bool, site_base_url: str = SITE_BASE_URL_DEFAULT,
        now: "datetime | None" = None, cap: int = MAX_SENDS, off_secret: str = "", off_base: str = "") -> dict[str, Any]:
    """off_secret·off_base(Supabase 주소): 메일 하단 한 번에 끄기. 둘 다 있을 때만 열쇠를 싣는다."""
    today = (now or datetime.now(timezone.utc)).astimezone(KST).date().isoformat()
    report: dict[str, Any] = {"mode": "send" if send else "dry_run", "day": today, "finished": False,
                              "stopped_at_limit": False, "errors": []}

    def note(what: str) -> None:
        if what not in report["errors"]:
            report["errors"].append(what)

    try:
        if send:
            settle(store, mailer, today, note)
            store.prune()
        queue = []
        for m in store.members():
            left = pending(member_todos(m, today), set(m.get("told") or []))
            if left:
                queue.append((urgency(tally(left)), m["user_id"], m, left))
        queue.sort(key=lambda x: x[:2])
        if not send:
            report["finished"] = True
            return report
        emails = store.emails({q[1] for q in queue}) if queue else {}
        used = sum(r["day"] == today for r in store.open_mails(today)) if queue else 0   # 상한은 하루치다. 오늘 앞선 실행이 보낸 것부터 센다
    except Failed as exc:
        note(str(exc))
        return report

    for _u, uid, m, left in queue:
        email = emails.get(uid)
        if not email:
            note("no_email")
            continue
        row = {"user_id": uid, "day": today, "keys": sorted({k for t in left for k in t.keys}),
               "counts": tally(left), "items": by_signal(left), "message_id": None, "reason": None}
        try:
            why = mailer.refused(email)
            if why:
                # 보내지 않고 '받지 못한 알림'으로만 남긴다. 이미 남긴 일로 날마다 줄을 늘리지 않는다.
                if pending(left, set(m.get("lost") or [])):
                    store.claim(dict(row, status="blocked", reason=why))
                continue
            if used >= cap:
                report["stopped_at_limit"] = True
                break
            if not store.claim(dict(row, status="sending")):
                continue
            used += 1
            token = off_token(uid, off_secret) if off_base else ""
            mail = member_alert_copy.build(row["counts"], lang=m.get("lang") or "ko", site_base_url=site_base_url,
                                           items=mail_items(left, m.get("signals") or []), today=today, off_token=token)
            off_url = f"{off_base.rstrip('/')}/functions/v1/member-alert-off?t={token}" if token else ""
            result, message_id = mailer.send(email, mail, off_url) if off_url else mailer.send(email, mail)
            if result == "sent":
                store.mark(uid, today, status="sent", message_id=message_id or None)
            elif result in ("limit", "failed"):
                store.mark(uid, today, status="failed")
                if result == "limit":
                    report["stopped_at_limit"] = True
                    break
                note("send_failed")
            else:
                note("send_unknown")   # 줄은 sending 으로 남고 다음 실행이 확인한다
        except Failed as exc:
            note(str(exc))
    report["finished"] = True
    return report


def main(argv: "list[str] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="회원 시그널 알림 메일(기본: 읽기만)")
    ap.add_argument("--send", action="store_true", help="실제로 보낸다")
    ap.add_argument("--after-link", action="store_true", help="회수·처분 연결 뒤 실행: 07~21시(KST) 밖이면 예비 실행에 맡긴다")
    ap.add_argument("--output")
    args = ap.parse_args(argv)
    if args.after_link and not mail_hours():
        print("member_alert_service: 보내는 시각이 아님(예비 실행에 맡김)")
        return 0
    env = lambda k, d="": os.environ.get(k, d).strip()  # noqa: E731
    url, key = env("SUPABASE_URL"), env("SUPABASE_SERVICE_ROLE_KEY")
    brevo, sender = env("NEWSLETTER_API_KEY"), env("GRM_NEWSLETTER_SENDER_EMAIL")
    if not (url and key) or (args.send and not (brevo and sender)):
        print("member_alert_service: 설정이 비어 있음", file=sys.stderr)
        return 2
    mailer = Mailer(brevo, env("GRM_NEWSLETTER_SENDER_NAME", "Global Regulatory Monitor"), sender) if args.send else None
    try:
        report = run(Store(url, key), mailer, send=args.send,
                     site_base_url=env("GRM_SITE_BASE_URL") or SITE_BASE_URL_DEFAULT,
                     off_secret=env("MEMBER_ALERT_OFF_SECRET"), off_base=url)
    except Exception as exc:
        report = {"finished": False, "errors": [crash_note(exc)]}
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    if report.get("stopped_at_limit"):
        print("::warning title=회원 알림 메일::하루 한도에 닿아 남은 알림은 다음 실행으로 넘김", file=sys.stderr)
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
