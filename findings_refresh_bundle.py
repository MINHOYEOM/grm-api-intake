#!/usr/bin/env python3
"""문서·집계·월간 화면 묶음 갱신의 판정과 PR 본문 — grm-findings-refresh-bundle.yml 전용. 네트워크·DB 없음.

세 자료를 PR 하나로 내므로 결과도 하나다.
- 자료 하나라도 읽기·검사에 실패하면 이 스크립트까지 오지 않는다(잡이 멈춰 PR 이 없다).
- 문지기(수 감소, '이 실사 뒤' 급증)에 하나라도 걸리면 PR 은 열되 자동으로 합치지 않는다.
- 판정 값이 비었거나 모르는 값이면 넘겨짚지 않는다: 변경 여부는 실패, 문지기는 '검토 필요'.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

DATA = Path("web/data")


def decide(env: dict) -> tuple[bool, list[str]]:
    """(바뀐 것이 있나, 사람이 봐야 할 이유). 이유가 하나라도 있으면 자동으로 합치지 않는다."""
    changed = {}
    for name in ("DOCS", "FACETS", "MONTHLY"):
        value = env.get(f"{name}_CHANGED", "")
        if value not in ("true", "false"):
            raise ValueError(f"{name}_CHANGED 값을 알 수 없습니다: {value!r}")
        changed[name] = value == "true"
    reasons = []
    if changed["DOCS"] and env.get("DOCS_ALLOWED") != "true":
        reasons.append("문서 수 감소 문지기")
    if changed["DOCS"] and env.get("AFTERMATH_REVIEW", "") != "":
        reasons.append("'이 실사 뒤' 문서 수 급증")
    if changed["FACETS"] and env.get("FACETS_ALLOWED") != "true":
        reasons.append("모음 페이지 수 감소 문지기")
    return any(changed.values()), reasons


def _load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def body(env: dict, reasons: list[str], clause_picks: str) -> str:
    """기존 세 PR 본문에 있던 실측·제외·문지기 내용을 한 본문에 싣는다."""
    docs, facets, facets_en, monthly = (_load(n) for n in (
        "findings_docs.json", "findings_facets.json", "findings_facets_en.json", "monthly_topics.json"))
    ref = env.get("START_REF") or "main"
    start = "main 에서 시작" if ref == "main" else (
        f"시작 가지 `{ref}` 위에 갱신을 얹음 — 이 PR 에 그 가지의 커밋도 들어 있습니다")

    def state(name: str) -> str:
        return "바뀜" if env.get(f"{name}_CHANGED") == "true" else "변경 없음"

    out = [f"문서·모음·월간 화면 자료를 차례로 다시 받아 한 번에 갱신합니다. {start}.", ""]
    if reasons:
        out += ["## 사람 검토 필요 (자동으로 합치지 않음)", *(f"- {r}" for r in reasons), ""]
    out += [f"## 문서 페이지 ({state('DOCS')})",
            f"문서 {docs['totals']['documents']}건 · 지적 {docs['totals']['findings']}건", "",
            *(f"- {a['v']}: {a['c']}건" for a in docs["by_agency"]), "", "제외:",
            *([f"- {e['reason']}: {e['documents']}건" for e in docs["excluded"]] or ["- 없음"]), "",
            "### 조항 사례 대조 (고른 지적의 본문이 바뀐 것 — 사람이 근거 구절을 고친다)",
            clause_picks.strip() or "보고서 없음", "",
            f"## 모음 페이지 ({state('FACETS')})"]
    for label, data in (("한국어", facets), ("영어", facets_en)):
        excluded = [e for axis in data["axes"] for e in axis["excluded"]]
        out += [f"### {label}", f"공개 지적 {data['totals']['findings']}건 · 문서 {data['totals']['documents']}건", "",
                *(f"- {a['axis']}: 페이지 {len(a['items'])}개 · 제외 {len(a['excluded'])}개" for a in data["axes"]),
                "", "제외:",
                *([f"- {e.get('key') or '(빈 값)'} {e['findings']}건 — {e['reason']}" for e in excluded] or ["- 없음"]), ""]
    out += [f"## 월간 주제 모음 ({state('MONTHLY')})", f"마지막 완성 달: {monthly['through']}", "", "## 게이트",
            f"- 문서: 0건 · 발행일/원문 링크 필수 · 지적 {env.get('MIN_FINDINGS')}건 미만 제외 · 페이지 조회 실패 시 중단 · "
            f"인용문 대조 · 문서 수 {env.get('SHRINK_PCT')}% 이상 감소 시 사람 검토",
            f"- 모음: 0건 · {env.get('FACETS_MIN_FINDINGS')}건 미만 제외 · 모르는 기관 코드 = 실패 · 항목 실패율 20% 초과 시 중단 · "
            f"언어별 페이지 수 {env.get('FACETS_SHRINK_PCT')}% 이상 감소 시 사람 검토",
            f"- 월간: 0행 · 형식 위반 · 어떤 달이 {env.get('MAX_DROP_PCT')}% 넘게 줄면 실패",
            "- 자료 하나라도 실패하면 이 PR 은 만들어지지 않는다. 문지기에 하나라도 걸리면 자동으로 합치지 않는다.", "",
            "정본과 골든을 함께 커밋합니다. 자동 머지는 GRM CI 가 green 일 때만."]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--body", required=True, help="PR 본문을 쓸 파일")
    ap.add_argument("--clause-report", required=True)
    args = ap.parse_args(argv)
    env = dict(os.environ)
    try:
        changed, reasons = decide(env)
    except ValueError as e:
        print(f"::error::{e}")
        return 1
    if changed:
        picks = Path(args.clause_report)
        Path(args.body).write_text(
            body(env, reasons, picks.read_text(encoding="utf-8") if picks.exists() else ""), encoding="utf-8")
    auto = changed and not reasons
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        f.write(f"changed={str(changed).lower()}\nauto={str(auto).lower()}\n")
    print(f"변경 {'있음' if changed else '없음'} · 자동 합치기 {'가능' if auto else '안 함'}"
          + (f" · 사유: {', '.join(reasons)}" if reasons else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
