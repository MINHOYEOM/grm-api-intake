#!/usr/bin/env python3
"""편집팀 보류·실패 경보 — 데스크·교열 산출물이 `보류`/`실패` 로 push 되면 대표에게 즉시 알린다(2026-12-07).

왜: 12-07 월요일 호가 08:46 교열에서 멈췄는데(데스크 계획에 스캐폴드에 없는 카드) 두 시간이 넘도록 대표에게 아무 알림도 가지
않았다. 종합상황실 10:45 확인까지 기다리는 구조라서다. 멈춘 호는 월요일 오전 안에 대표가 알아야 한다.

동작(코드가 한다 — AI 아님·토큰 0):
  - 대상 = 브랜치 `claude/company-YYYY-MM-DD` 의 `company/run/YYYY-MM-DD/{desk,copyedit}.json` 중 status 가 `보류`·`실패` 인 것.
    (리허설 브랜치 `claude/company-rehearsal-*` 는 날짜 형식이 아니라 건너뛴다. 데스크가 "이미 발행 길에 들어간 호" 로 일부러
    보류한 것도 정상 종료라 알리지 않는다.)
  - 두 길로 알린다: ① GitHub 이슈(날짜별 1개 `[편집팀 경보] YYYY-MM-DD`)의 코멘트 ② 대표 메일(`approval_mail.send_email` ·
    수신자 `approval_mail.resolve_recipient` — 변수 `GRM_APPROVAL_MAIL_TO` 한 곳).
  - 같은 **날짜·단계·사유**는 길마다 한 번만 보낸다 — 숨김 표식 `<!-- grm-editorial-hold:KEY -->`(이슈 코멘트 길) ·
    `<!-- grm-editorial-hold-mail:KEY -->`(메일 길)이 이슈에 있으면 다시 보내지 않는다. 사유가 달라지면 새 경보다.
  - 본문 3줄: 무엇이 멈췄나 · 사유 한 줄 · 브랜치 링크. 로그에는 건수·키만 남긴다(수신자·API 키는 쓰지 않는다).
  - 메일 실발송 스위치 `GRM_EDITORIAL_HOLD_MAIL_ENABLED` — **기본 켜짐**(`false` 일 때만 끈다). 대표가 직접 요청한 경보라서다.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import approval_mail  # noqa: E402  같은 폴더 — GH·발송·수신자 검사 재사용
from approval_mail import resolve_recipient, send_email  # noqa: E402

import requests  # noqa: E402

BRANCH_RE = re.compile(r"^claude/company-(\d{4}-\d{2}-\d{2})$")
STAGES = (("desk.json", "데스크"), ("copyedit.json", "교열"))
ALERT_STATUSES = ("보류", "실패")
# 정상 종료인 보류 — desk.md "이미 발행 길에 들어간 호". 알리면 소음이다.
BENIGN_REASONS = ("이미 발행 길에 들어간 호",)
REASON_MAX = 240
KEY_MARK = "<!-- grm-editorial-hold:{key} -->"
MAIL_MARK = "<!-- grm-editorial-hold-mail:{key} -->"


def date_of_branch(branch: str) -> str | None:
    m = BRANCH_RE.match(branch or "")
    return m[1] if m else None


def _one_line(text: Any) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= REASON_MAX else s[:REASON_MAX - 1] + "…"


def _reason(doc: dict[str, Any]) -> str:
    gate = doc.get("code_gate") if isinstance(doc.get("code_gate"), dict) else {}
    return _one_line(doc.get("reason") or doc.get("note") or gate.get("message") or "사유 미기재")


def find_holds(root: str | os.PathLike, date: str) -> list[dict[str, str]]:
    """`company/run/<date>/` 의 단계 산출물 중 보류·실패인 것. 파일이 없거나 깨졌으면 건너뛴다."""
    out = []
    for fname, label in STAGES:
        path = Path(root) / "company" / "run" / date / fname
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict) or doc.get("status") not in ALERT_STATUSES:
            continue
        reason = _reason(doc)
        if any(b in reason for b in BENIGN_REASONS):
            continue
        out.append({"stage": label, "file": fname, "status": doc["status"], "reason": reason})
    return out


def alert_key(date: str, stage: str, reason: str) -> str:
    """같은 날짜·단계·사유 = 같은 키."""
    digest = hashlib.sha1(f"{date}|{stage}|{reason}".encode("utf-8")).hexdigest()[:12]
    return f"{date}:{stage}:{digest}"


def branch_url(repo: str, branch: str, date: str) -> str:
    return f"https://github.com/{repo}/tree/{branch}/company/run/{date}"


def lines_of(date: str, hold: dict[str, str], url: str) -> list[str]:
    return [
        f"무엇이 멈췄나 · {date} 주간 브리프가 {hold['stage']} 단계에서 {hold['status']} 상태입니다.",
        f"사유 · {hold['reason']}",
        f"브랜치 · {url}",
    ]


def build_mail(date: str, hold: dict[str, str], url: str) -> tuple[str, str]:
    subject = f"[GRM 경보] {date} 브리프 {hold['stage']} {hold['status']}"
    parts = []
    for i, line in enumerate(lines_of(date, hold, url)):
        head, _, tail = line.partition(" · ")
        tail = (f'<a href="{html.escape(url, quote=True)}">{html.escape(url)}</a>' if i == 2 else html.escape(tail))
        parts.append(f'<p style="margin:0 0 10px;font-size:15px;line-height:1.6"><b>{html.escape(head)}</b> · {tail}</p>')
    return subject, f'<div style="font-family:system-ui,sans-serif;max-width:560px">{"".join(parts)}</div>'


def build_comment(date: str, hold: dict[str, str], url: str, key: str) -> str:
    return KEY_MARK.format(key=key) + "\n" + "\n".join(f"- {x}" for x in lines_of(date, hold, url))


class IssueGH(approval_mail.GH):
    def create_issue(self, title: str, body: str) -> int:
        r = requests.post(f"{self.base}/issues", headers=self.h, json={"title": title, "body": body}, timeout=20)
        r.raise_for_status()
        return int(r.json()["number"])


def find_or_create_issue(gh: Any, date: str) -> int:
    title = f"[편집팀 경보] {date}"
    for it in gh.get("/issues", state="all", sort="created", direction="desc", per_page=100):
        if it.get("title") == title and "pull_request" not in it:
            return int(it["number"])
    return gh.create_issue(title, f"{date} 편집팀 산출물(데스크·교열)이 보류·실패로 올라오면 이 이슈에 경보를 남긴다. 같은 날짜·단계·사유는 한 번만.")


def process(root, branch: str, repo: str, gh: Any, mail_enabled: bool,
            mailer: Callable[..., None] = send_email, env: Callable[[str], str] | None = None) -> int:
    """경보를 처리한다. 반환 = 종료 코드(메일을 못 보냈으면 1, 이슈 길은 이미 끝난 뒤다)."""
    env = env or (lambda n: os.environ.get(n, "").strip())
    date = date_of_branch(branch)
    if not date:
        print(f"::notice::편집팀 브랜치가 아니어서 건너뜀: {branch}")
        return 0
    holds = find_holds(root, date)
    if not holds:
        print("::notice::보류·실패 산출물 없음 - 경보 0")
        return 0
    number = find_or_create_issue(gh, date)
    seen = "\n".join((c.get("body") or "") for c in gh.paged(f"/issues/{number}/comments"))
    url_base = branch_url(repo, branch, date)
    rc = 0
    for h in holds:
        key = alert_key(date, h["stage"], h["reason"])
        if KEY_MARK.format(key=key) in seen:
            print(f"이슈 경보 이미 있음(중복 0) - {key}")
        else:
            gh.comment(number, build_comment(date, h, url_base, key))
            print(f"이슈 경보 기록 - #{number} {key}")
        if MAIL_MARK.format(key=key) in seen:
            print(f"메일 이미 발송함(중복 0) - {key}")
            continue
        if not mail_enabled:
            print("::notice::메일 스위치 꺼짐(GRM_EDITORIAL_HOLD_MAIL_ENABLED=false) - 메일 생략")
            continue
        try:
            to = resolve_recipient(env("GRM_APPROVAL_MAIL_TO"))
            api_key, sender = env("NEWSLETTER_API_KEY"), env("GRM_NEWSLETTER_SENDER_EMAIL")
            if not api_key or not sender:
                raise ValueError("NEWSLETTER_API_KEY/GRM_NEWSLETTER_SENDER_EMAIL 미설정")
            subject, body = build_mail(date, h, url_base)
            mailer(api_key, env("GRM_NEWSLETTER_SENDER_NAME") or "Global Regulatory Monitor", sender, to, subject, body)
        except Exception as exc:  # 수신자·키 값이 메시지에 섞이지 않게 종류만 남긴다
            print(f"::error::경보 메일 발송 실패({type(exc).__name__}) - 이슈 #{number} 에는 기록됨", file=sys.stderr)
            rc = 1
            continue
        gh.comment(number, MAIL_MARK.format(key=key) + "\n대표 메일함으로 경보 메일을 보냈습니다. 같은 사유의 재알림은 없습니다.")
        print(f"경보 메일 발송 완료 - {key}")
    return rc


def main(argv: list[str] | None = None) -> int:
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--branch", required=True, help="편집팀 브랜치(claude/company-YYYY-MM-DD)")
    ap.add_argument("--root", default=".", help="브랜치를 체크아웃한 저장소 루트")
    ap.add_argument("--dry-run", action="store_true", help="보류 판정·본문 출력만(이슈·메일 0)")
    a = ap.parse_args(argv)
    date = date_of_branch(a.branch)
    if not date:
        print(f"::notice::편집팀 브랜치가 아니어서 건너뜀: {a.branch}")
        return 0
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if a.dry_run:
        for h in find_holds(a.root, date):
            subject, _ = build_mail(date, h, branch_url(repo, a.branch, date))
            print(f"[dry-run] {alert_key(date, h['stage'], h['reason'])}\n  제목: {subject}")
            print("\n".join("  " + x for x in lines_of(date, h, branch_url(repo, a.branch, date))))
        return 0
    enabled = os.environ.get("GRM_EDITORIAL_HOLD_MAIL_ENABLED", "").strip().lower() != "false"
    gh = IssueGH(repo, os.environ.get("GITHUB_TOKEN", "").strip())
    return process(a.root, a.branch, repo, gh, enabled)


if __name__ == "__main__":
    sys.exit(main())
