#!/usr/bin/env python3
"""주간 메일 코너 '회신이 왜 통하지 않았나' (2026-12-22).

그 주 사례는 `data/newsletter_cases/{발행일}.json` 한 장이다. 사람이 지적 전문과 견줘 쓴다 — 자동으로 뽑지 않는다.
파일이 없는 주에는 코너만 빠지고 메일은 그대로 나간다. 파일이 있어도 아래 검사에 걸리면 코너를 빼고 경고만 남긴다
(코너 때문에 주간 발송이 멈추지 않게). 같은 검사를 CI(tests/test_newsletter_case.py)가 PR 에서 먼저 막는다.

검사: 칸이 다 있는지 · 영문 인용이 그 지적의 원문(findings_docs.json)에 글자 그대로 있는지 · 링크할 문서 페이지가 있는지.
이름표(회사 회신·FDA 판단·FDA가 요구한 자료·내 회신 점검)는 사이트의 회신 화면과 같은 말을 쓴다.
메일에는 우리 페이지 링크만 넣는다(gate_provenance) — FDA 원문은 문서 페이지에서 이어진다.
"""
from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path
from typing import Any

import utm

DATA_DIR = Path(__file__).resolve().parent / "data"
CASES_DIR = DATA_DIR / "newsletter_cases"
DOCS_FILE = DATA_DIR / "findings_docs.json"
CORNER = "회신이 왜 통하지 않았나"
_TEXT_KEYS = ("publish_date", "slug", "finding_id", "source_url", "letter_date", "posted_date", "title",
              "firm_kind", "observation", "response", "judgment", "quote_en", "self_check")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def load_case(publish_date: str, cases_dir: Path = CASES_DIR) -> "dict[str, Any] | None":
    path = cases_dir / f"{publish_date}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def find_finding(slug: str, finding_id: str, docs: "dict[str, Any] | None" = None) -> "dict[str, Any] | None":
    if docs is None:
        docs = json.loads(DOCS_FILE.read_text(encoding="utf-8"))
    for d in docs.get("documents") or []:
        if d.get("slug") == slug:
            return next((f for f in d.get("findings") or [] if f.get("finding_id") == finding_id), None)
    return None


def problems(case: dict[str, Any], publish_date: str, docs: "dict[str, Any] | None" = None) -> list[str]:
    bad = [f"빈 칸: {k}" for k in _TEXT_KEYS if not (isinstance(case.get(k), str) and case[k].strip())]
    req = case.get("requested")
    if not (isinstance(req, list) and req and all(isinstance(r, str) and r.strip() for r in req)):
        bad.append("빈 칸: requested")
    if bad:
        return bad
    if case["publish_date"] != publish_date:
        bad.append(f"발행일이 파일 이름과 다르다: {case['publish_date']}")
    if not (_DATE_RE.match(case["letter_date"]) and _DATE_RE.match(case["posted_date"])):
        bad.append("날짜 형식(YYYY-MM-DD)")
    if not case["source_url"].startswith("https://www.fda.gov/"):
        bad.append("원문 주소가 FDA 가 아니다")
    finding = find_finding(case["slug"], case["finding_id"], docs)
    if finding is None:
        bad.append(f"문서 페이지에 없는 지적이다: {case['slug']}#{case['finding_id']}")
    elif not any(_norm(case["quote_en"]) in _norm(v) for v in finding.values() if isinstance(v, str)):
        bad.append("영문 인용이 지적 원문에 없다")
    return bad


def render_case_block(case: dict[str, Any], *, site_base_url: str) -> str:
    e = html.escape
    href = utm.channel_url(f"{site_base_url.rstrip('/')}/findings/doc/{case['slug']}/#{case['finding_id']}",
                           "newsletter_body", date=case["publish_date"])
    y, m, d = case["posted_date"].split("-")
    quote = case["quote_en"]
    quote = ("… " if quote[0].islower() else "") + quote + ("" if quote.endswith(".") else " …")

    def label(t: str, color: str) -> str:
        return f'<div style="font-size:13px;font-weight:600;color:{color};margin:0 0 4px">{t}</div>'

    def para(t: str) -> str:
        return f'<div style="font-size:15px;line-height:1.7;color:#3D3D3A;word-break:keep-all">{e(t)}</div>'

    rows = "".join(
        '<tr><td style="vertical-align:top;padding:3px 9px 3px 0;color:#A14B30;font-size:15px;line-height:1.6">·</td>'
        f'<td style="padding:3px 0;font-size:15px;line-height:1.6;color:#3D3D3A;word-break:keep-all">{e(r)}</td></tr>'
        for r in case["requested"])
    return "".join((
        '<div style="border-top:2px solid #C2603F;padding:22px 0 6px;margin:8px 0 34px">',
        f'<div style="font-size:13px;font-weight:600;color:#A14B30;margin-bottom:8px">{CORNER}</div>',
        '<div style="font-size:19px;line-height:1.4;font-weight:700;color:#141413;word-break:keep-all">'
        f'{e(case["title"])}</div>',
        '<div style="font-size:13px;line-height:1.6;color:#6C6A64;margin:6px 0 16px;word-break:keep-all">'
        f'{e(case["firm_kind"])} · FDA 경고서한 · {y}년 {int(m)}월 {int(d)}일 공개</div>',
        para(case["observation"]),
        '<div style="border-left:3px solid #DCD3C7;padding:0 0 0 14px;margin:20px 0 0">',
        label("회사 회신", "#6C6A64"), para(case["response"]), "</div>",
        '<div style="border-left:3px solid #C2603F;padding:0 0 0 14px;margin:18px 0 0">',
        label("FDA 판단", "#A14B30"), para(case["judgment"]),
        f'<div style="font-size:13px;line-height:1.6;color:#6C6A64;margin-top:8px">“{e(quote)}”</div></div>',
        '<div style="margin:20px 0 0">', label("FDA가 요구한 자료 일부", "#141413"),
        f'<table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:collapse">{rows}</table></div>',
        '<div style="background:#F5EFE8;border-radius:8px;padding:14px 16px;margin:20px 0 16px">',
        label("내 회신 점검", "#6C6A64"),
        '<div style="font-size:15px;line-height:1.6;font-weight:600;color:#141413;word-break:keep-all">'
        f'{e(case["self_check"])}</div></div>',
        # href 는 e() 로 감싸지 않는다 — newsletter.gate_provenance 의 href 파서와 어긋난다(newsletter.py 와 같은 이유).
        f'<a href="{href}" style="color:#A14B30;text-decoration:none;font-size:14px;font-weight:600">'
        "이 서한의 지적·회신·요구사항 전체 보기 →</a>",
        '<div style="font-size:12px;line-height:1.6;color:#6C6A64;margin-top:10px;word-break:keep-all">'
        "회사 회신은 FDA가 서한에 적은 내용입니다. 국문은 참고 번역입니다. 판단은 FDA 원문으로 확인해 주세요.</div></div>",
    ))


def case_block_for_issue(publish_date: str, *, site_base_url: str, cases_dir: Path = CASES_DIR,
                         docs: "dict[str, Any] | None" = None) -> str:
    """그 호의 코너 HTML. 사례가 없거나 쓸 수 없으면 빈 문자열 — 어떤 경우에도 예외를 내지 않는다(발송은 계속)."""
    try:
        case = load_case(publish_date, cases_dir)
        if case is None:
            print(f"회신 코너: {publish_date} 사례 없음 — 코너 없이 진행")
            return ""
        bad = problems(case, publish_date, docs)
        if bad:
            print(f"::warning::회신 코너를 뺐다({publish_date}) — " + " / ".join(bad), file=sys.stderr)
            return ""
        block = render_case_block(case, site_base_url=site_base_url)
    except Exception as exc:  # noqa: BLE001 — 코너 하나 때문에 주간 메일이 멈추면 안 된다
        print(f"::warning::회신 코너를 뺐다({publish_date}) — {type(exc).__name__}: {exc}", file=sys.stderr)
        return ""
    print(f"회신 코너 삽입: {case['slug']} ({case['title']})")
    return block
