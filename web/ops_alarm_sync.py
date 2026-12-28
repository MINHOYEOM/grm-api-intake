#!/usr/bin/env python3
"""경보 이슈 -> 운영 센터 업무 (131). grm-ops-alarm.yml 이 부른다.

자동 감시가 GitHub 이슈로 경보를 열어도 처리하는 사람이 없었다. 경보 라벨이 붙은 이슈 1건을 담당 팀의 업무(ops_task) 1건으로
만들고, 이슈가 닫히면 완료, 다시 열리면 되살린다. 3일 넘게 지시함에서 안 움직이면 이슈에 댓글을 한 번 단다(업무를 새로 만들지 않는다 · 226).
서비스가 멈춘 알림에는 'stop:<영역>' 을 붙여 보낸다 -> 운영 센터 첫 화면의 빨간 띠는 이것만 보여준다. 나머지는 할 일이다.

모드(--mode):
  event    issues 이벤트 한 건(GITHUB_EVENT_PATH) -> 업무 upsert.
           ★GITHUB_TOKEN 으로 열린 이슈(자동 감시 대부분)는 이벤트를 일으키지 않는다 -> 보장은 sync 가 한다.
  sync     열린 경보 이슈 전부 upsert + 업무가 열려 있는데 이슈가 닫힌 건 닫기 + 방치 감시. 매일 1회 + 수동 실행(= 일괄 등록).
  neglect  방치 감시만.

안전: 기본 --dry-run(GitHub 읽기·계획 출력만, 쓰기 0). 메일·외부 발송 없음. 이슈 댓글은 방치 표시 한 가지뿐이고
  dry-run 에서는 달지 않는다. 비밀값은 로그에 쓰지 않는다. AI 호출 0 · 유료 API 0.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any

# ── 라벨 -> 팀 (코드 한 곳의 표 · tests/test_ops_alarm.py 가 고정) ─────────────────────────
# 위에서 아래로 훑어 처음 맞는 규칙의 팀을 쓴다 -> 더 구체적인 라벨이 위에 온다.
#   감시 자체 실패(reconcile-monitor) 는 반드시 reconcile-* 접두 규칙보다 위(개발팀이 고친다).
#   발행·브리프 계열(발행 전 점검 · 발행 감시 · 체크리스트 · 뉴스레터)은 수집 계열 라벨(automation-*)과 함께 붙어도 브리프편집팀.
LABEL_TEAM: tuple[tuple[str, str], ...] = (
    ("reconcile-monitor", "dev"),
    ("site-errors", "dev"),               # 사이트 오류 징후(Cloudflare 실측 · grm-site-error-watch.yml)
    ("grm-fda-coverage", "brief"),
    ("grm-publish-watchdog", "brief"),
    ("newsletter-freshness", "brief"),
    ("quiz-freshness", "education"),
    ("growth-weekly", "growth"),
    ("findings-backlog", "translation"),
    ("findings-review-queue", "quality"),
    ("findings-detail-pending", "translation"),
    ("findings-detail-stale", "translation"),
    ("findings-docs", "quality"),
    ("monthly-topics", "quality"),
    ("newsletter-send-failed", "brief"),
    ("newsletter-rehearsal", "brief"),
    ("taxonomy-drift", "quality"),
    ("classification-audit", "quality"),
    ("findings-facets", "quality"),
    ("findings-search-cache-sync", "quality"),
    ("findings-search-cache-health", "infra"),  # 검색 캐시 daily 갱신 잡 실패·신선 부족(151 · grm-findings-search-cache-health.yml)
    ("db-size-health", "infra"),  # DB 크기 무료 한도 근접(154 · grm-db-size-health.yml)
    ("db-io-health", "infra"),  # DB 디스크·WAL 보관·체크포인트 이상(174 · grm-db-io-health.yml)
    ("grm-findings", "quality"),
    ("content-completeness", "quality"),  # 내용 완전성(잘림·안 쓰이는 칸 · content_completeness.py)
    ("completeness-daily", "quality"),  # 수집 완전성 일보(N6 · completeness_daily.py) — 사람 필요 목록
    ("reconciliation", "infra"),
    ("source-verify", "infra"),
    ("grm-intake", "infra"),
    ("keepalive", "infra"),
    ("automation-failure", "infra"),
    ("automation-warning", "infra"),
)
PREFIX_TEAM: tuple[tuple[str, str], ...] = (("reconcile-", "infra"),)
# 표에 없어도 '경보'로 보는 접두(새 감시가 라벨만 붙이고 표를 안 고쳐도 경보를 놓치지 않는다) -> 종합상황실로 떨어진다.
ALARM_PREFIXES = ("automation-", "grm-", "reconcile-")
FALLBACK_TEAM = "situation-room"
NEGLECT_MARK = "<!-- ops-alarm-neglect -->"
TITLE_MAX = 120

# ── 멈춘 서비스 ─────────────────────────────────────────────────────────────
# 영역 -> (볼 팀, 화면 문장). 화면(web/assets/admin-ops.js STOP_TEXT)과 같은 문장이다(tests/test_ops_alarm.py 가 대조).
STOPS: dict[str, tuple[str, str]] = {
    "site": ("dev", "사이트 일부 화면이 열리지 않습니다"),
    "search": ("dev", "지적사항 검색이 되지 않거나 너무 느립니다"),
    "login": ("dev", "회원이 로그인하지 못합니다"),
    "mail": ("brief", "뉴스레터 발송이 끝나지 않았습니다"),
    "intake": ("infra", "매일 하는 자료 수집이 실패했습니다"),
}
PLAIN_FALLBACK = "자동으로 도는 작업에 확인할 문제가 있습니다"
PROBE_TITLE = "사이트 합성 점검 실패"
STOP_MARK = re.compile(r"<!-- grm-stop:([a-z ]*)-->")   # site_probe.py 의 stop_areas 를 grm-site-probe.yml 이 이슈 본문에 적는다

# ── 서비스마다 '마지막으로 확인한 때' ───────────────────────────────────────────
# 영역 -> (워크플로 파일, 단계 이름, 수동 실행도 세는가). 그 단계가 성공한 실행만 '확인'이다. 점검이 돌다 죽었거나 판정하지 못했으면 세지 않는다.
#   얼마나 지나면 '확인하지 못했습니다'인지는 DB 한곳에서 정한다(226 ops_alarm_summary).
CHECKS: dict[str, tuple[str, str, bool]] = {
    "site": ("grm-site-probe.yml", "확인함: site", True),
    "search": ("grm-site-probe.yml", "확인함: search", True),
    "login": ("grm-site-probe.yml", "확인함: login", True),
    "mail": ("grm-newsletter-freshness.yml", "Close freshness issue on recovery", False),   # 수동 실행은 지난 호 날짜를 넣을 수 있다
    "intake": ("grm-intake.yml", "Close failure issues on recovery", True),                 # 전체 수집이 성공했을 때만 도는 단계
}
CHECK_RUNS = 10   # 워크플로마다 훑는 최근 실행 수(그 안에 없으면 예전 기록이 그대로 남는다)

# ── 할 일 문장 ──────────────────────────────────────────────────────────────
# (라벨 앞부분이나 제목에 들어 있는 말, 화면 문장). 위에서 처음 맞는 것을 쓴다.
# ★순서가 화면 순서다: 방문자에게 영향이 큰 것부터(틀리거나 빈 화면 → 새 자료가 늦음 → 안에서만 보이는 일).
# 건수와 기관은 이슈 본문에서 읽어 넣는다(counted_title). 못 읽으면 여기 문장을 쓴다. 표에 없으면 이슈 제목에서
# [머리표]만 떼고, 그래도 작업 이름 같은 영문이 남으면 PLAIN_FALLBACK 을 쓴다.
PLAIN: tuple[tuple[str, str], ...] = (
    # 방문자가 보는 화면이 틀리거나 비어 있다
    (PROBE_TITLE, "사이트 점검에서 고칠 것이 나왔습니다"),
    ("site-errors", "어제 사이트 오류가 평소보다 많았습니다"),
    ("grm-publish-watchdog", "주간 브리프가 제때 준비되지 않았습니다"),
    ("원천에 없는데 DB 에 남은", "원본에 없는 식약처 회수 문서가 아직 공개돼 있습니다"),
    ("원천 대비 수집 누락", "수집되지 않은 자료가 있습니다"),
    ("source-verify", "발행한 브리프에 원문보다 적게 실린 내용이 있습니다"),
    ("findings-detail-pending", "FDA 483 지적 일부의 상세 번역이 비어 있습니다"),
    ("findings-detail-stale", "FDA 483 지적 일부의 번역을 다시 해야 합니다"),
    ("content-completeness", "본문이 비었거나 잘린 자료가 있습니다"),
    ("completeness-daily", "수집하지 못한 내용이 있습니다"),
    ("findings-search-cache-", "지적사항 검색이 느려질 수 있습니다"),
    ("findings-facets", "지적사항 검색 조건 목록이 갱신되지 않았습니다"),
    ("findings-docs", "지적사항 문서 페이지가 갱신되지 않았습니다"),
    ("quiz-freshness", "이번 주 퀴즈가 만들어지지 않았습니다"),
    ("monthly-topics", "월간 주제 모음이 갱신되지 않았습니다"),
    # 새 자료가 늦거나 확인이 덜 됐다
    ("GRM Intake 운영 경고", "매일 수집에서 확인할 문제가 있습니다"),
    ("HC 실사 주간 재수집 실패", "캐나다 실사 자료를 다시 받는 작업이 실패했습니다"),
    ("조항 원문 개정 감시", "규정 원문이 바뀌었는지 일부 확인하지 못했습니다"),
    ("grm-fda-coverage", "브리프에 실을 FDA 자료 일부에 본문이 없습니다"),
    ("findings-review-queue", "사람이 확인할 지적사항이 기한을 넘겼습니다"),
    ("배치 PR 방치", "자동으로 만든 번역·퀴즈 변경이 반영되지 못하고 있습니다"),
    ("findings-backlog", "지적사항 번역에 확인할 문제가 있습니다"),
    ("grm-findings", "지적사항 수집·번역 작업이 실패했습니다"),
    ("reconcile-staleness", "수집한 자료를 원본과 맞춰 보는 일이 늦어지고 있습니다"),
    ("reconcile-monitor", "수집한 자료를 원본과 맞춰 보지 못했습니다"),
    ("reconciliation", "이번 주에 들어온 자료가 평소보다 적은 기관이 있습니다"),
    ("taxonomy-drift", "지적사항 분류를 다시 맞춰야 합니다"),
    ("classification-audit", "지적사항 분류를 점검하지 못했습니다"),
    # 안에서만 보이는 일
    ("newsletter-rehearsal", "월요일 뉴스레터의 발송 연습이 실패했습니다"),
    ("DB 백업 실패", "주간 자료 백업이 실패했습니다"),
    ("db-size-health", "자료 저장 공간을 확인해야 합니다"),
    ("db-io-health", "자료 저장소 상태를 확인해야 합니다"),
    ("keepalive", "자료 저장소가 응답하지 않은 적이 있습니다"),
    ("예약 지각 보완기", "정해진 시각에 돌지 않은 작업이 있습니다"),
    ("growth-weekly", "주간 성장 보고가 나가지 않았습니다"),
)
SOURCE_KO = {"FDA Warning Letter": "FDA 경고서한", "MFDS": "식약처", "Health Canada": "캐나다 보건부", "Health Canada Inspection": "캐나다 실사",
             "MHRA Inspectorate": "영국 MHRA 소식", "MHRA GMP NCR": "영국 MHRA 부적합", "EU GMP NCR (EudraGMDP)": "유럽 GMP 부적합",
             "OpenFDA Recall": "FDA 회수", "Federal Register": "미국 연방관보", "ECA Academy": "ECA"}
DOC_KO = {"eu_gmp": "EU GMP", "pics": "PIC/S", "ich": "ICH", "cfr": "미국 CFR", "mfds": "식약처", "who": "WHO"}


def is_alarm(labels: list[str]) -> bool:
    known = {k for k, _ in LABEL_TEAM}
    return any(l in known or l.startswith(ALARM_PREFIXES) for l in labels)


def team_for(labels: list[str]) -> str:
    """라벨 모음 -> 팀 slug. 경보 라벨이 하나도 없으면 호출하지 않는다(is_alarm 먼저). 표에 없는 경보는 종합상황실."""
    have = set(labels)
    for label, team in LABEL_TEAM:
        if label in have:
            return team
    for prefix, team in PREFIX_TEAM:
        if any(l.startswith(prefix) for l in labels):
            return team
    return FALLBACK_TEAM


def stop_areas(iss: dict[str, Any]) -> list[str]:
    """이 이슈가 알리는 '지금 멈춘 서비스' 영역. 없으면 빈 목록 = 할 일. 자동 감시가 붙이는 라벨이 있어야 한다."""
    have = set(iss["labels"])
    out: set[str] = set()
    if have & {"newsletter-send-failed", "newsletter-freshness"}:
        out.add("mail")
    if {"grm-intake", "automation-failure"} <= have:
        out.add("intake")
    if iss["title"] == PROBE_TITLE and "automation-failure" in have:
        m = STOP_MARK.search(iss["body"])
        out |= set(m[1].split()) if m else set()
    return [a for a in STOPS if a in out]


def plain_index(iss: dict[str, Any]) -> int | None:
    return next((i for i, (needle, _) in enumerate(PLAIN)
                 if needle in iss["title"] or any(l.startswith(needle) for l in iss["labels"])), None)


def _listed(parts: list[str], most: int = 3) -> str:
    return ", ".join(parts[:most]) + (f" 외 {len(parts) - most}곳" if len(parts) > most else "")


def counted_title(needle: str, iss: dict[str, Any]) -> str:
    """이슈 본문에서 기관과 건수를 읽은 문장. 본문 모양이 바뀌어 못 읽으면 빈 문자열(정해 둔 문장을 쓴다). 지어낸 수는 없다."""
    body, ko = iss["body"], lambda s: SOURCE_KO.get(s.strip(), s.strip())

    def n(pattern: str) -> str:
        m = re.search(pattern, body)
        return f"{int(m[1].replace(',', '')):,}" if m and int(m[1].replace(",", "")) else ""

    if needle == "원천에 없는데 DB 에 남은" and (k := n(r"남은 문서 \*\*([\d,]+)건\*\*")):
        return f"원본에 없는 식약처 회수 문서 {k}건이 아직 공개돼 있습니다"
    if needle == "원천 대비 수집 누락" and (m := re.match(r"\[source-reconcile\] (.+?) 원천 대비 수집 누락", iss["title"])):
        k = n(r"없는 문서 \*\*([\d,]+)건\*\*")
        return f"{ko(m[1])} 자료 {k}건이 수집되지 않았습니다" if k else f"{ko(m[1])} 자료 일부가 수집되지 않았습니다"
    if needle == "findings-detail-pending" and (k := n(r"7일 넘음 \*\*([\d,]+)\*\*행")):
        return f"FDA 483 지적 {k}건의 상세 번역이 일주일 넘게 비어 있습니다"
    if needle == "findings-detail-stale" and (k := n(r"재번역 대기\(stale\): \*\*([\d,]+)\*\*행")):
        return f"FDA 483 지적 {k}건의 번역을 다시 해야 합니다"
    if needle == "content-completeness":
        letters = sum(int(x) for x in re.findall(r"## (?:경고서한|새 경고서한)[^\n]*\n\n\*\*(\d+)[행통]\*\*", body))
        parts = [f"FDA 경고서한 {letters:,}건"] if letters else []
        for name, head in (("EMA 문서", r"## EMA 문서\(PDF\) 본문 빈칸"), ("식약처 문서", r"## 식약처 고시·안내서·법령 본문 빈칸")):
            if k := n(head + r"\n\n\*\*([\d,]+)행\*\*"):
                parts.append(f"{name} {k}건")
        if m := re.search(r"## 잘림 의심\n(.*?)(?=\n## |\n<details|\Z)", body, re.S):
            parts += [f"{s} 일부" for s in dict.fromkeys(ko(x) for x in re.findall(r"(?m)^\| ([^|]+?) \| `", m[1]))]
        return f"{_listed(parts)}의 본문이 비었거나 잘렸습니다" if parts else ""
    if needle == "completeness-daily":
        m = re.search(r"### 사람 필요\n(.*?)(?=\n### |\Z)", body, re.S)
        rows = sorted(((int(k), ko(s)) for s, k in re.findall(r"(?m)^- (.+?) 칸 — 사람 필요\((\d+)\)", m[1])), reverse=True) if m else []
        return f"수집하지 못한 내용이 있습니다: {_listed([f'{s} {k:,}건' for k, s in rows])}" if rows else ""
    if needle == "GRM Intake 운영 경고":
        rows = re.findall(r"(?m)^\| `([\w-]+)` \| ([^|]+?) \| [^|]* \| ([^|\n]*)", body)
        if len(rows) == 1 and rows[0][0] == "fda483-fulltext-gap" and (k := re.search(r"([\d,]+)건", rows[0][2])):
            return f"FDA 483 {int(k[1].replace(',', '')):,}건의 전문이 비어 있습니다"
        names = list(dict.fromkeys(ko(s) for _, s, _ in rows if s.strip(" -—")))
        return f"매일 수집에서 확인할 문제가 있습니다: {_listed(names)}" if names else ""
    if needle == "조항 원문 개정 감시":
        for head, tail in ((r"원문 개정 의심 — 문서 (\d+)개", "의 원문이 바뀐 것으로 보입니다"), (r"자동 확인에 실패한 문서 (\d+)개", "가 바뀌었는지 확인하지 못했습니다")):
            if m := re.search(r"### [^\n]*" + head + r"[^\n]*\n(.*?)(?=\n### |\Z)", body, re.S):
                names = list(dict.fromkeys(DOC_KO.get(d, "") for d in re.findall(r"(?m)^- `(\w+)/", m[2])))
                return f"{'·'.join(names) + ' ' if names and all(names) else ''}규정 문서 {m[1]}개{tail}"
    if needle == "findings-review-queue" and (k := n(r"기한 \d+일 초과: \*\*([\d,]+)\*\*건")):
        m = re.search(r"소스별: ([^\n]+)", body)
        names = [ko(re.sub(r" [\d,]+$", "", x)) for x in m[1].split(" · ")] if m else []
        return f"사람이 확인할 {names[0] + ' ' if len(names) == 1 else ''}지적 {k}건이 기한을 넘겼습니다"
    if needle == "배치 PR 방치" and (rows := re.findall(r"(?m)^- #\d+ https://", body)):
        return f"자동으로 만든 번역·퀴즈 변경 {len(rows)}건이 반영되지 못하고 있습니다"
    if needle == "reconciliation":
        rows = re.findall(r"(?m)^\s+- \[\w+\] (.+?): 이번 주 수집 ([\d,]+)건", body)
        if len(rows) == 1:
            return f"{ko(rows[0][0])} 자료가 이번 주 {rows[0][1]}건으로 평소보다 적습니다"
        return f"이번 주에 들어온 자료가 평소보다 적습니다: {_listed([f'{ko(s)} {k}건' for s, k in rows])}" if rows else ""
    return ""


def plain_title(iss: dict[str, Any]) -> str:
    """운영 센터에 보이는 한 줄: 지금 무엇이 안 되는가."""
    stops = stop_areas(iss)
    if stops:
        return " · ".join(STOPS[a][1] for a in stops)[:TITLE_MAX]
    i = plain_index(iss)
    if i is not None:
        return (counted_title(PLAIN[i][0], iss) or PLAIN[i][1])[:TITLE_MAX]
    rest = re.sub(r"^(\[[^\]]*\]\s*)+", "", iss["title"]).strip()[:TITLE_MAX]
    return rest if rest and not re.search(r"[A-Za-z]{2}", rest) else PLAIN_FALLBACK


def issue_view(raw: dict[str, Any]) -> dict[str, Any]:
    """GitHub 이슈 JSON(API·이벤트 공통) -> 우리가 쓰는 필드."""
    labels = sorted(str(l.get("name") if isinstance(l, dict) else l) for l in raw.get("labels") or [])
    return {"number": int(raw["number"]), "title": str(raw.get("title") or "")[:TITLE_MAX * 2],
            "url": str(raw.get("html_url") or ""), "state": "closed" if raw.get("state") == "closed" else "open",
            "labels": labels, "is_pr": "pull_request" in raw, "body": str(raw.get("body") or "")}


def rpc_args(iss: dict[str, Any]) -> dict[str, Any]:
    stops, rank = stop_areas(iss), plain_index(iss)
    return {"p_issue": iss["number"], "p_title": plain_title(iss), "p_url": iss["url"], "p_state": iss["state"],
            # stop: 과 rank: 는 우리만 붙인다(이슈에 달린 같은 이름의 라벨은 버린다). rank = 할 일 안에서의 순서.
            "p_labels": [l for l in iss["labels"] if not l.startswith(("stop:", "rank:"))] + [f"stop:{a}" for a in stops]
            + ([] if stops or rank is None else [f"rank:{rank}"]),
            "p_team": STOPS[stops[0]][0] if stops else team_for(iss["labels"])}


def plan_sync(open_issues: list[dict[str, Any]], linked_open: set[int]) -> dict[str, list[int]]:
    """열린 경보 이슈 목록 + DB 의 '열림' 연결 -> 할 일. 순수 함수(시험 대상).
    to_upsert: 열린 경보 이슈 전부(멱등이라 기존 것도 다시 보낸다 -> 제목·팀·재오픈 동기화).
    to_close_check: DB 엔 열림인데 지금 열린 목록에 없는 이슈 -> 닫혔는지 확인해 닫는다."""
    nums = [i["number"] for i in open_issues if not i["is_pr"] and is_alarm(i["labels"])]
    return {"to_upsert": sorted(nums), "to_close_check": sorted(n for n in linked_open if n not in set(nums))}


# ── 입출력 ───────────────────────────────────────────────────────────────────
def gh_json(args: list[str]) -> Any:
    out = subprocess.run(["gh", "api", "-H", "X-GitHub-Api-Version: 2022-11-28", *args], check=True,
                         capture_output=True, text=True, encoding="utf-8").stdout
    return json.loads(out) if out.strip() else None


def list_open_issues(repo: str) -> list[dict[str, Any]]:
    out = subprocess.run(["gh", "api", "--paginate", "-H", "X-GitHub-Api-Version: 2022-11-28",
                          f"repos/{repo}/issues?state=open&per_page=100"], check=True,
                         capture_output=True, text=True, encoding="utf-8").stdout
    # --paginate 는 페이지마다 JSON 배열을 이어 붙여 출력한다 -> 배열 경계를 풀어 읽는다.
    dec, i, items = json.JSONDecoder(), 0, []
    while i < len(out):
        while i < len(out) and out[i].isspace():
            i += 1
        if i >= len(out):
            break
        obj, i = dec.raw_decode(out, i)
        items += obj if isinstance(obj, list) else [obj]
    return [issue_view(x) for x in items]


def last_checks(repo: str, get: Any = None) -> list[dict[str, str]]:
    """영역마다 마지막으로 확인한 때. 최근 실행 안에 없으면 그 영역은 빼고 돌려준다(DB 의 예전 시각이 남아 저절로 낡는다)."""
    get = get or gh_json
    found: dict[str, dict[str, str]] = {}
    for wf in dict.fromkeys(w for w, _, _ in CHECKS.values()):
        want = {a: (step, manual) for a, (w, step, manual) in CHECKS.items() if w == wf}
        runs = (get([f"repos/{repo}/actions/workflows/{wf}/runs?status=completed&branch=main&per_page={CHECK_RUNS}"]) or {}).get("workflow_runs") or []
        for run in runs:
            left = {a: s for a, (s, manual) in want.items() if a not in found and (manual or run.get("event") != "workflow_dispatch")}
            if not left:
                if all(a in found for a in want):
                    break
                continue
            jobs = (get([f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100"]) or {}).get("jobs") or []
            done = {s["name"]: s.get("completed_at") for j in jobs for s in j.get("steps") or [] if s.get("conclusion") == "success"}
            for area, step in left.items():
                if done.get(step):
                    found[area] = {"area": area, "checked_at": done[step], "url": run["html_url"]}
    return [found[a] for a in CHECKS if a in found]


class Rest:
    def __init__(self, url: str, key: str):
        import requests  # 지역 import — 순수 함수 시험은 requests 없이 돈다
        self.requests = requests
        self.base = url.rstrip("/") + "/rest/v1"
        self.h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def rpc(self, name: str, body: dict[str, Any]) -> Any:
        r = self.requests.post(f"{self.base}/rpc/{name}", headers=self.h, json=body, timeout=30)
        if not r.ok:
            raise RuntimeError(f"{name} 실패: status={r.status_code}")
        return r.json()

    def linked_open(self) -> set[int]:
        r = self.requests.get(f"{self.base}/ops_alarm", headers=self.h, timeout=30,
                              params={"select": "issue_number", "issue_state": "eq.open", "limit": "1000"})
        if not r.ok:
            raise RuntimeError(f"ops_alarm 읽기 실패: status={r.status_code}")
        return {int(x["issue_number"]) for x in r.json()}


def neglect_comment(days: int) -> str:
    return f"{NEGLECT_MARK}\n이 알림은 운영 센터 할 일에 {days}일째 그대로 남아 있습니다. 담당을 정하거나 이슈를 처리해 주세요."


def comment(repo: str, number: int, body: str) -> None:
    subprocess.run(["gh", "api", f"repos/{repo}/issues/{number}/comments", "-f", f"body={body}"], check=True,
                   capture_output=True, text=True, encoding="utf-8")


def run_checks(repo: str, rest: "Rest | None", log: list[str]) -> None:
    try:
        checks = last_checks(repo)
        log.append("마지막 확인: " + (" · ".join(f"{c['area']} {c['checked_at']}" for c in checks) or "없음"))
        if rest is not None:
            rest.rpc("ops_alarm_checks", {"p_checks": checks})
    except Exception as exc:
        log.append(f"::warning::마지막 확인 시각 반영 실패 {type(exc).__name__} (226 적용 전이면 정상)")


# ── 실행 ─────────────────────────────────────────────────────────────────────
def do_upsert(iss: dict[str, Any], rest: "Rest | None", log: list[str]) -> None:
    a = rpc_args(iss)
    if rest is None:
        log.append(f"[dry-run] #{iss['number']} {iss['state']} -> 팀 {a['p_team']} · {a['p_title']}")
        return
    try:
        r = rest.rpc("ops_alarm_upsert", a)
        log.append(f"#{iss['number']} {r.get('action')} (팀 {a['p_team']})")
    except Exception as exc:  # 키가 담길 수 있는 메시지는 쓰지 않는다
        log.append(f"::warning::#{iss['number']} upsert 실패 {type(exc).__name__}")


def run_neglect(repo: str, rest: "Rest | None", log: list[str]) -> None:
    if rest is None:
        log.append("[dry-run] 방치 감시는 쓰기 모드에서만 돈다(읽기 목록은 DB 접속이 있을 때 아래에 표시)")
        return
    try:
        flagged = rest.rpc("ops_alarm_neglect_scan", {})
    except Exception as exc:
        log.append(f"::warning::방치 감시 실패 {type(exc).__name__}")
        return
    log.append(f"오래 남은 알림 새로 표시 {len(flagged)}건")
    for f in flagged:
        try:
            comment(repo, int(f["issue"]), neglect_comment(int(f["days"])))
        except Exception as exc:
            log.append(f"::warning::#{f.get('issue')} 방치 댓글 실패 {type(exc).__name__}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("event", "sync", "neglect"), required=True)
    ap.add_argument("--dry-run", action="store_true", help="계획 출력만(쓰기 0)")
    a = ap.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "MINHOYEOM/grm-api-intake")
    rest = None
    url, key = os.environ.get("SUPABASE_URL", "").strip(), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if url and key:
        rest = Rest(url, key)
    elif not a.dry_run:
        print("::warning::SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY 미설정 — 쓰기 없이 끝냄")
    write = rest if not a.dry_run else None
    log: list[str] = []

    if a.mode == "event":
        path = os.environ.get("GITHUB_EVENT_PATH", "")
        raw = (json.load(open(path, encoding="utf-8")) if path else {}).get("issue")
        if not raw:
            print("이슈 이벤트가 아님 — 건너뜀")
            return 0
        iss = issue_view(raw)
        if iss["is_pr"] or not is_alarm(iss["labels"]):
            print(f"#{iss['number']} 경보 라벨 없음 — 건너뜀")
            return 0
        do_upsert(iss, write, log)
    elif a.mode == "sync":
        open_issues = list_open_issues(repo)
        linked: set[int] = set()
        if rest is not None:
            try:
                linked = rest.linked_open()
            except Exception as exc:
                log.append(f"::warning::연결 읽기 실패 {type(exc).__name__} (131 적용 전이면 정상) — 닫힘 확인 건너뜀")
        by_num = {i["number"]: i for i in open_issues}
        plan = plan_sync(open_issues, linked)
        log.append(f"열린 경보 이슈 {len(plan['to_upsert'])}건 · 닫힘 확인 대상 {len(plan['to_close_check'])}건")
        for n in plan["to_upsert"]:
            do_upsert(by_num[n], write, log)
        for n in plan["to_close_check"]:
            try:
                iss = issue_view(gh_json([f"repos/{repo}/issues/{n}"]))
            except Exception as exc:
                log.append(f"::warning::#{n} 조회 실패 {type(exc).__name__}")
                continue
            do_upsert(iss, write, log)
        run_checks(repo, write, log)
        run_neglect(repo, write, log)
    else:
        run_neglect(repo, write, log)

    if rest is not None and a.dry_run:
        try:
            for n in rest.rpc("ops_alarm_neglected", {}):
                log.append(f"[dry-run] 방치 중: #{n['issue_number']} {n['days']}일 · 팀 {n['team']}")
        except Exception as exc:
            log.append(f"[dry-run] 방치 목록 읽기 실패 {type(exc).__name__} (131 적용 전이면 정상)")
    text = "\n".join(log) + "\n"
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    print(text)
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("### 경보 -> 업무\n```\n" + text + "```\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
