#!/usr/bin/env python3
"""GRM 조항 알림 시범 — 주 1회, 알림을 신청한 사람에게 "이 조항 주제의 새 지적" 메일 1통(2026-12-22).

조항 상세 페이지의 알림 상자(web/partials/sub_inline.html, 게이트 GRM_CLAUSE_WATCH)로 신청하면
Brevo 연락처 속성 CLAUSE_WATCH 에 조항 키(예: eu-gmp/annex1/9-30)가 남는다(코드 입력 창구
newsletter-subscribe 함수가 slot 'clause-watch' 확정 때 싣는다). 이 스크립트는 그 약속을 실행한다.

무엇을 "새 지적"으로 보나 — 조항 페이지가 보여 주는 것과 같은 연결만 쓴다(커밋 정본 web/data/findings_docs.json):
  ① 이 조항을 직접 인용한 지적(clause_text_page.citing_findings)
  ② 이 조항과 같은 주제로 분류된 지적(clause_text_page.topic_labels 고정 표 → category_label_ko)
  가운데 (a) 공개일이 최근 PUBLISHED_WINDOW_DAYS 일 이내이고 (b) 이 조항으로 이미 보낸 기록
  (clause_watch_notified, 193)이 없는 것. 새 지적이 없으면 아무것도 보내지 않는다.

안전 설계
  1. **dry-run 기본** — `--send` 를 줘야만 실제로 보낸다. 워크플로는 repo var GRM_CLAUSE_WATCH_SEND=1 일 때만
     `--send` 를 붙인다(기본 꺼짐). dry-run 은 읽기만 한다(기록 쓰기 0·발송 0).
  2. **원문 미포함** — 메일에는 업체명·기관·공개일·문서 페이지 링크만. 지적 본문은 싣지 않는다.
  3. **멱등** — 실발송이 1통이라도 성공한 조항만 (조항, 지적) 쌍을 기록한다. 같은 쌍은 다시 보내지 않는다.
  4. **확인된 구독자만** — Brevo 연락처 중 수신거부(emailBlacklisted) 아님 · 뉴스레터 리스트(KO/EN)에 있음 ·
     그 리스트에서 해지하지 않음. 코드 입력 창구는 확정된 사람만 Brevo 에 넣으므로 미확정 연락처는 없다.
  5. **상한** — 1회 실행 최대 MAX_SENDS_PER_RUN 통, 메일 1통에 지적 최대 MAX_ITEMS_PER_MAIL 건(나머지는 건수만).
  6. **키·개인정보 비노출** — 키는 어디에도 찍지 않고, 리포트의 이메일은 마스킹한다.
비용: GitHub Actions 무료분 + Brevo 무료 티어(트랜잭션 메일). 새 비밀값 없음(NEWSLETTER_API_KEY 재사용).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from html import escape as _esc
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))

import clause_text_page  # noqa: E402
from watchlist_notify_service import (  # noqa: E402
    DISCLOSURE_EN, DISCLOSURE_KO, _WRAP, _headers, _request_with_retry, mask_email,
)

PUBLISHED_WINDOW_DAYS = 21
MAX_SENDS_PER_RUN = 300
MAX_ITEMS_PER_MAIL = 5
SITE_BASE_URL_DEFAULT = "https://grm-solutions.com"
PILOT_FILE = ROOT / "web" / "data" / "clause_watch_pilot.json"
FINDINGS_DOCS_FILE = ROOT / "web" / "data" / "findings_docs.json"
LEDGER_TABLE = "clause_watch_notified"
_BREVO = "https://api.brevo.com/v3"
_HANGUL = clause_text_page._HANGUL


# ── 입력(커밋 정본) ───────────────────────────────────────────────────────────
def load_pilot(path: Path = PILOT_FILE) -> list[str]:
    """시범 조항 경로 목록(render.load_clause_watch 와 같은 파일·같은 모양 검사)."""
    sys.path.insert(0, str(ROOT / "web"))
    import render  # 지연 import — 무거운 모듈이라 시험이 필요할 때만
    return sorted(render.load_clause_watch(path))


def clause_key(href: str) -> str:
    return href[len("clauses/"):].rstrip("/")


@dataclass
class Item:
    finding_id: str
    agency: str
    firm_name: str
    published_date: str
    doc_slug: str
    english: bool          # 영어 트리에 문서 페이지가 있는가(영문 메일에 실을 수 있는가)
    cited: bool            # 이 조항을 직접 인용했나(아니면 같은 주제)


def _doc_english(doc: dict[str, Any]) -> bool:
    fs = doc.get("findings") or []
    return bool(fs) and not any(_HANGUL.search((f.get("text_orig") or f.get("text_ko") or "")) for f in fs)


def clause_items(docs: list[dict[str, Any]], view: dict[str, Any],
                 hrefs: list[str]) -> dict[str, list[Item]]:
    """시범 조항 주소 → 조항 페이지와 같은 연결(직접 인용 + 같은 주제)의 지적 전부. 순수 함수."""
    want = set(hrefs)
    by_href: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
        c["href"]: (d, c) for d, c in clause_text_page.pages(view) if c["href"] in want}
    body = lambda f: (f.get("text_ko") or f.get("text_orig") or "").strip()  # noqa: E731
    cites = clause_text_page.citing_findings(docs, view, body, max_samples=10 ** 9)
    labels = {h: set(clause_text_page.topic_labels(d["source_key"], d["key"], c["number"]))
              for h, (d, c) in by_href.items()}
    eng = {id(d): _doc_english(d) for d in docs}
    out: dict[str, dict[str, Item]] = {h: {} for h in by_href}

    def add(h, d, fid, cited):
        if not fid:
            return
        prev = out[h].get(fid)
        if prev and (prev.cited or not cited):
            return
        out[h][fid] = Item(fid, d.get("agency") or "", d.get("firm_name") or "",
                           d.get("published_date") or "", d.get("slug") or "", eng[id(d)], cited)

    doc_by_id = {(d.get("document_id") or d.get("slug") or ""): d for d in docs}
    for h, rec in cites.items():
        if h in out:
            for r in rec["samples"]:
                d = doc_by_id.get(r["document_id"] or r["doc_slug"])
                if d is not None:
                    add(h, d, r["finding_id"], True)
    for d in docs:
        for f in d.get("findings") or []:
            lab = f.get("category_label_ko") or ""
            if not lab or not body(f):
                continue
            for h, labs in labels.items():
                if lab in labs:
                    add(h, d, f.get("finding_id") or "", False)
    return {h: sorted(v.values(), key=lambda i: (i.published_date, i.finding_id), reverse=True)
            for h, v in out.items()}


def new_items(items: list[Item], sent: set[str], *, today: date,
              window_days: int = PUBLISHED_WINDOW_DAYS) -> list[Item]:
    """공개일이 창 안이고 이 조항으로 아직 보내지 않은 지적만."""
    since = (today - timedelta(days=window_days)).isoformat()
    return [i for i in items if i.published_date >= since and i.finding_id not in sent]


# ── 메일(순수·결정론) ─────────────────────────────────────────────────────────
def build_email(code: str, href: str, items: list[Item], *, lang: str,
                site_base_url: str) -> "dict[str, str] | None":
    """조항 1개 · 받는 사람 언어 1개 → {subject, html, text}. 그 언어로 실을 지적이 없으면 None."""
    en = lang == "en"
    rows = [i for i in items if i.english] if en else list(items)
    if not rows:
        return None
    base = site_base_url.rstrip("/") + ("/en/" if en else "/")
    page = base + href
    shown, more = rows[:MAX_ITEMS_PER_MAIL], len(rows) - MAX_ITEMS_PER_MAIL
    e = _esc
    if en:
        subject = f"New findings on {code}"
        head = f"New findings on the topic of {code}"
        lead = (f"{len(rows)} new finding{'s' if len(rows) != 1 else ''} linked to this clause "
                "(citing it or classified under the same topic) were published.")
        more_t = f"and {more} more on the clause page" if more > 0 else ""
        cta, cite_t = "Open the clause page", "cites this clause"
        foot = ("You asked for alerts on this clause. To stop only these alerts, reply to this email. "
                "The unsubscribe link at the bottom of the weekly GRM email stops all GRM emails at once.")
        disclosure = DISCLOSURE_EN
    else:
        subject = f"{code} — 새 지적 알림"
        head = f"{code} 주제의 새 지적"
        lead = f"이 조항을 인용했거나 같은 주제로 분류된 새 지적 {len(rows)}건이 공개됐습니다."
        more_t = f"그 밖의 {more}건은 조항 페이지에서 볼 수 있습니다" if more > 0 else ""
        cta, cite_t = "조항 페이지 보기", "이 조항 인용"
        foot = ("이 조항의 알림을 신청하셔서 보내 드리는 메일입니다. 이 알림만 그만 받으려면 이 메일에 회신해 주세요. "
                "주간 GRM 메일 아래의 수신거부 링크를 누르면 모든 메일이 한 번에 해지됩니다.")
        disclosure = DISCLOSURE_KO
    html_items, text_items = [], []
    for i in shown:
        url = base + f"findings/doc/{i.doc_slug}/"
        tag = f" · {cite_t}" if i.cited else ""
        html_items.append(
            '<li style="margin:10px 0">'
            f'<a href="{e(url)}" style="color:#141413;font-weight:600">{e(i.firm_name or i.agency)}</a>'
            f'<span style="color:#6C6A64"> · {e(i.agency)} · {e(i.published_date)}{e(tag)}</span></li>')
        text_items.append(f"- {i.firm_name or i.agency} · {i.agency} · {i.published_date}{tag} → {url}")
    parts = [
        "<!DOCTYPE html>",
        f'<html lang="{lang}"><head><meta charset="utf-8" />',
        '<meta name="viewport" content="width=device-width,initial-scale=1" />',
        f"<title>{e(subject)}</title></head>",
        f'<body style="margin:0;padding:0;background:#FAF9F5;{_WRAP}">',
        '<div style="max-width:600px;margin:0 auto;padding:32px 24px;color:#3D3D3A;font-size:16px;line-height:1.6">',
        '<div style="font-size:12px;font-weight:600;color:#A14B30">Global Regulatory Monitor</div>',
        f'<h1 style="font-size:20px;line-height:1.3;color:#141413;margin:10px 0 12px">{e(head)}</h1>',
        f'<p style="margin:0 0 14px">{e(lead)}</p>',
        '<ul style="margin:0 0 16px;padding-left:20px">', *html_items, "</ul>",
        (f'<p style="margin:0 0 16px;color:#6C6A64">{e(more_t)}</p>' if more_t else ""),
        f'<p style="margin:0 0 24px"><a href="{e(page)}" style="color:#A14B30;font-weight:600">{e(cta)} →</a></p>',
        '<div style="border-top:1px solid #E6DFD8;padding-top:18px;font-size:12px;line-height:1.7;color:#6C6A64">',
        e(foot),
        f'<div style="margin-top:10px">{e(disclosure)}</div>',
        "</div></div></body></html>",
    ]
    text = "\n".join([head, "", lead, "", *text_items, *([more_t] if more_t else []), "",
                      f"{cta}: {page}", "", foot, "", disclosure])
    return {"subject": subject, "html": "".join(parts), "text": text}


# ── 받는 사람(Brevo) ──────────────────────────────────────────────────────────
@dataclass
class Recipient:
    email: str
    lang: str


def eligible_recipients(contacts: list[dict[str, Any]], list_ids: set[int]) -> list[Recipient]:
    """수신거부 아님 · 뉴스레터 리스트에 있음 · 그 리스트를 해지하지 않음. 순수 함수."""
    out, seen = [], set()
    for c in contacts or []:
        email = str(c.get("email") or "").strip()
        if not email or email.lower() in seen or c.get("emailBlacklisted"):
            continue
        lists = {int(x) for x in c.get("listIds") or [] if str(x).isdigit()}
        unsub = {int(x) for x in c.get("listUnsubscribed") or [] if str(x).isdigit()}
        if not (lists & list_ids) - unsub:
            continue
        attrs = c.get("attributes") or {}
        lang = "en" if str(attrs.get("SIGNUP_LANG") or "").lower() == "en" else "ko"
        seen.add(email.lower())
        out.append(Recipient(email, lang))
    return out


def fetch_watchers(api_key: str, key: str) -> tuple[list[dict[str, Any]], str]:
    headers = {"api-key": api_key, "accept": "application/json"}
    out: list[dict[str, Any]] = []
    for page in range(20):  # 안전망 20×500
        params = {"limit": 500, "offset": page * 500, "filter": f'equals(CLAUSE_WATCH,"{key}")'}
        _s, data, err = _request_with_retry("GET", f"{_BREVO}/contacts", headers=headers, params=params)
        if err:
            return out, err
        rows = (data or {}).get("contacts") or []
        out.extend(rows)
        if len(rows) < 500:
            return out, ""
    return out, ""


def send_mail(api_key: str, sender_name: str, sender_email: str, to: str,
              mail: dict[str, str]) -> str:
    headers = {"api-key": api_key, "accept": "application/json", "content-type": "application/json"}
    body = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to}],
        "replyTo": {"email": sender_email},
        "subject": mail["subject"], "htmlContent": mail["html"], "textContent": mail["text"],
        "headers": {"List-Unsubscribe": f"<mailto:{sender_email}?subject=unsubscribe-clause-alert>"},
        "tags": ["clause-watch"],
    }
    _s, _d, err = _request_with_retry("POST", f"{_BREVO}/smtp/email", headers=headers, json_body=body)
    return err


# ── 기록(Supabase, service-role) ──────────────────────────────────────────────
def fetch_sent(supabase_url: str, service_key: str, keys: list[str]) -> tuple[dict[str, set[str]], str]:
    out: dict[str, set[str]] = {k: set() for k in keys}
    if not keys:
        return out, ""
    url = f"{supabase_url.rstrip('/')}/rest/v1/{LEDGER_TABLE}"
    for off in range(0, 200_000, 1000):
        params = {"select": "clause_key,finding_id",
                  "clause_key": "in.(" + ",".join(f'"{k}"' for k in keys) + ")",
                  "order": "clause_key,finding_id", "offset": off, "limit": 1000}
        _s, data, err = _request_with_retry("GET", url, headers=_headers(service_key), params=params)
        if err:
            return out, err
        rows = data if isinstance(data, list) else []
        for r in rows:
            out.setdefault(str(r.get("clause_key")), set()).add(str(r.get("finding_id")))
        if len(rows) < 1000:
            break
    return out, ""


def record_sent(supabase_url: str, service_key: str, key: str, finding_ids: list[str]) -> str:
    if not finding_ids:
        return ""
    url = f"{supabase_url.rstrip('/')}/rest/v1/{LEDGER_TABLE}"
    headers = dict(_headers(service_key))
    headers["Prefer"] = "resolution=ignore-duplicates,return=minimal"
    body = [{"clause_key": key, "finding_id": f} for f in finding_ids]
    _s, _d, err = _request_with_retry("POST", url, headers=headers, json_body=body)
    return err


# ── 오케스트레이션 ────────────────────────────────────────────────────────────
@dataclass
class Config:
    supabase_url: str = ""
    service_key: str = ""
    brevo_key: str = ""
    sender_name: str = "GRM Solutions Brief"
    sender_email: str = ""
    site_base_url: str = SITE_BASE_URL_DEFAULT
    list_ids: set[int] = field(default_factory=set)


def run(cfg: Config, *, send: bool, today: "date | None" = None,
        docs: "list[dict[str, Any]] | None" = None, view: "dict[str, Any] | None" = None,
        pilot: "list[str] | None" = None) -> dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    report: dict[str, Any] = {"mode": "send" if send else "dry_run", "today": today.isoformat(),
                              "window_days": PUBLISHED_WINDOW_DAYS, "clauses": [], "emails_sent": 0,
                              "emails_failed": 0, "errors": []}
    if pilot is None:
        pilot = load_pilot()
    if docs is None:
        obj = json.loads(FINDINGS_DOCS_FILE.read_text(encoding="utf-8")) if FINDINGS_DOCS_FILE.exists() else {}
        docs = obj.get("documents") or []
    if view is None:
        view = clause_text_page.build(clause_text_page.load_sources())
    items = clause_items(docs, view, pilot)
    keys = [clause_key(h) for h in pilot]
    sent, err = (fetch_sent(cfg.supabase_url, cfg.service_key, keys) if cfg.supabase_url and cfg.service_key
                 else ({k: set() for k in keys}, "no_supabase_credentials"))
    if err:
        report["errors"].append(f"ledger_error:{err}")
        if send:  # 기록을 못 읽으면 중복 발송 위험 — 보내지 않는다
            return report
    if send and not (cfg.brevo_key and cfg.sender_email and cfg.list_ids):
        report["errors"].append("brevo_not_configured")
        return report
    budget = MAX_SENDS_PER_RUN
    for href in pilot:
        key = clause_key(href)
        fresh = new_items(items.get(href, []), sent.get(key, set()), today=today)
        row: dict[str, Any] = {"clause": key, "linked": len(items.get(href, [])), "new": len(fresh),
                               "recipients": 0, "sent": 0, "failed": 0}
        report["clauses"].append(row)
        if not fresh or not cfg.brevo_key:
            continue
        watchers, werr = fetch_watchers(cfg.brevo_key, key)
        if werr:
            report["errors"].append(f"brevo_contacts_error:{key}:{werr}")
            continue
        recips = eligible_recipients(watchers, cfg.list_ids) if cfg.list_ids else []
        row["recipients"] = len(recips)
        code = _code_of(view, href)
        for r in recips:
            mail = build_email(code, href, fresh, lang=r.lang, site_base_url=cfg.site_base_url)
            if mail is None:
                continue
            if not send:
                row.setdefault("would_send", []).append(mask_email(r.email))
                continue
            if budget <= 0:
                report["errors"].append("send_cap_reached")
                break
            budget -= 1
            e = send_mail(cfg.brevo_key, cfg.sender_name, cfg.sender_email, r.email, mail)
            if e:
                row["failed"] += 1
                report["emails_failed"] += 1
            else:
                row["sent"] += 1
                report["emails_sent"] += 1
        if send and row["sent"]:
            rerr = record_sent(cfg.supabase_url, cfg.service_key, key, [i.finding_id for i in fresh])
            if rerr:
                report["errors"].append(f"ledger_write_error:{key}:{rerr}")
    return report


def _code_of(view: dict[str, Any], href: str) -> str:
    for _d, c in clause_text_page.pages(view):
        if c["href"] == href:
            return c.get("code") or clause_key(href)
    return clause_key(href)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def main(argv: "list[str] | None" = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="GRM 조항 알림 시범 — 주간 알림 발송(기본 dry-run)")
    ap.add_argument("--send", action="store_true", help="실제로 보낸다(없으면 dry-run: 읽기만)")
    ap.add_argument("--output", help="리포트 JSON 저장 경로")
    args = ap.parse_args(argv)
    ids = {int(x) for x in (_env("GRM_NEWSLETTER_LIST_ID"), _env("GRM_NEWSLETTER_LIST_ID_EN")) if x.isdigit()}
    cfg = Config(supabase_url=_env("SUPABASE_URL"), service_key=_env("SUPABASE_SERVICE_ROLE_KEY"),
                 brevo_key=_env("NEWSLETTER_API_KEY"),
                 sender_name=_env("GRM_NEWSLETTER_SENDER_NAME", "GRM Solutions Brief"),
                 sender_email=_env("GRM_NEWSLETTER_SENDER_EMAIL"),
                 site_base_url=_env("GRM_SITE_BASE_URL", SITE_BASE_URL_DEFAULT), list_ids=ids)
    report = run(cfg, send=args.send)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    hard = [e for e in report["errors"] if not e.startswith("no_supabase_credentials")]
    return 1 if (args.send and hard) else 0


if __name__ == "__main__":
    raise SystemExit(main())
