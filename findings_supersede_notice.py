#!/usr/bin/env python3
"""[2026-12-25] 옛 경고서한 지적의 숨김 후보 → 이슈 본문. 읽기만 한다.

예약 실행은 옛 글을 숨기지 않는다. 숨길지는 사람이 정하므로, 후보와 '빠진 것이 있어 못 숨기는 글'을 이슈 하나에
모아 보인다. 후보 판정은 raw_body_followup(최근 14일 안에 본문이 바뀐 문서)이 하고 여기서는 옮겨 적는다.
14일이 지나 판정 대상에서 빠진 글도 아직 공개 중이면 이슈에 남긴다 — 조용히 사라지면 겹친 채 잊힌다.

사용: python findings_supersede_notice.py --report wl_body_followup_report.json --previous 이전본문.md --out 본문.md
적을 것이 없으면 빈 파일을 쓴다(워크플로가 이슈를 닫는다). 조회에 실패하면 exit 2(이슈를 그대로 둔다).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

import raw_body_followup as rbf

_MARK_RE = re.compile(r"<!-- supersede-ids:([^>]*)-->")
_SELECT = "finding_id,raw_signal_id,document_id,scope_status,review_status,finding_text_ko,finding_language"


def ids_in(body: str) -> set[str]:
    """이슈 본문에 숨겨 둔 finding_id 명단."""
    return {i for m in _MARK_RE.findall(body or "") for i in m.split()}


def still_open(previous: set[str], report: dict[str, Any], rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """전에 적었지만 이번 판정에는 없는 글 가운데 계속 보여야 할 것. 순수.

    이번에 그 문서를 다시 보고 후보가 아니라고 정했으면 뺀다. 새 글을 기다리는 중이면 남긴다."""
    listed = {t["finding_id"] for t in report.get("supersede_review") or []}
    settled = {r["raw_signal_id"] for r in report.get("per_row") or [] if not r.get("supersede_waiting")}
    return [r for r in rows if r["finding_id"] in previous - listed and rbf.is_public(r)
            and r.get("raw_signal_id") not in settled]


def render(report: dict[str, Any], carried: list[dict[str, str]]) -> str:
    review = sorted(report.get("supersede_review") or [], key=lambda t: (t["document_id"], t["finding_id"]))
    if not review and not carried:
        return ""
    ready = [t for t in review if rbf.supersede_ready(t)]
    kept = [t for t in review if not rbf.supersede_ready(t)]
    lines = [f"경고서한 본문을 다시 받아 새로 나눈 뒤, 옛 글과 새 글이 함께 공개된 지적입니다. "
             f"숨길 수 있는 글 {len(ready)}건, 빠진 것이 있어 못 숨기는 글 {len(kept)}건, 전에 적은 글 {len(carried)}건.", ""]
    if ready:
        lines += ["### 숨길 수 있는 글", "", "| 문서 | 옛 글 | 새 글 | 새 글에 없는 분류 |", "|---|---|---|---|"]
        lines += [f"| {t['document_id']} | {t['finding_id']} | {len(t['superseded_by'])}건 | {t.get('category_note', '')} |"
                  for t in ready]
        ids = " ".join(t["finding_id"] for t in ready)
        lines += ["", "숨기려면 명단을 정해 수동 실행합니다. 먼저 `apply=false` 로 미리 봅니다.", "", "```",
                  f'gh workflow run grm-fda483-ocr-recovery.yml -f target=wl -f apply=false -f wl_supersede_ids="{ids}"',
                  "```", ""]
    if kept:
        lines += ["### 빠진 것이 있어 못 숨기는 글", "", "| 문서 | 옛 글 | 새 글에 없는 문장 | 새 글에 없는 칸 |", "|---|---|---|---|"]
        lines += [f"| {t['document_id']} | {t['finding_id']} | {t['missing_sentences']}문장 {t['missing_chars']:,}자 | "
                  f"{', '.join(t['missing_fields'])} |" for t in kept]
        lines.append("")
    if carried:
        lines += ["### 전에 적었고 아직 공개 중인 글", "", "이번에는 다시 재지 않았습니다.", ""]
        lines += [f"- {r.get('document_id') or ''} {r['finding_id']}" for r in sorted(carried, key=lambda r: r["finding_id"])]
        lines.append("")
    every = sorted({t["finding_id"] for t in review} | {r["finding_id"] for r in carried})
    return "\n".join(lines + [f"<!-- supersede-ids: {' '.join(every)} -->"]) + "\n"


def main(argv: list[str] | None = None,
         get_rows: Callable[..., list[dict[str, Any]] | None] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="옛 경고서한 지적의 숨김 후보를 이슈 본문으로 쓴다(읽기만).")
    p.add_argument("--report", required=True)
    p.add_argument("--previous", required=True, help="지금 열린 이슈의 본문 파일(없으면 빈 파일)")
    p.add_argument("--out", required=True)
    p.add_argument("--supabase-url", default="")
    p.add_argument("--service-role-key", default="")
    args = p.parse_args(argv)
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    if report.get("lookup_failed"):
        print("후보 판정이 findings 조회에 실패했다 — 이슈를 그대로 둔다", file=sys.stderr)
        return 2
    previous = ids_in(Path(args.previous).read_text(encoding="utf-8"))
    gone = sorted(previous - {t["finding_id"] for t in report.get("supersede_review") or []})
    rows: list[dict[str, Any]] | None = []
    if gone:
        from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
        creds = resolve_supabase_service_credentials(args)
        base = normalize_supabase_url(creds[0]) if creds else None
        rows = (get_rows or rbf._default_get_rows)(base, creds[1], "findings", _SELECT, "finding_id", gone) if base else None
    if rows is None:
        print("전에 적은 글을 조회하지 못했다 — 이슈를 그대로 둔다", file=sys.stderr)
        return 2
    Path(args.out).write_text(render(report, still_open(previous, report, rows)), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
