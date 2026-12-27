#!/usr/bin/env python3
"""지적 조항칸(cfr_refs) 정정 계획 — 읽기 전용(migration 218 의 입력을 만든다).

## 왜 (2026-12-27)

경고서한 지적 조항칸이 틀린 꼴이 1,103건이었다(편지 전수 대조) — 권고 문장의 211.34, 목록 뒤 항목 누락,
"211.100 (a)" 절단, 503A·503B 뒤 글자 절단, 절차서 절 번호. 추출 규칙은 PR #2750 이 고쳤고, 이 스크립트는
이미 적재된 지적에 같은 수리를 옮길 계획을 만든다. **DB·git 에 아무것도 쓰지 않는다.**

## 규칙(결정론)

같은 본문(경고서한 finding_text · 483 finding_text + detail_text)을 옛 추출기(이 파일의 `_legacy_extract`,
수리 전 findings_extractors 그대로)와 새 추출기(`findings_extractors._extract_us_legal_refs`)로 돌린다.
  · 둘이 같으면 그 지적은 계획에 없다.
  · 지금 저장값 == 옛 결과면 → 새 결과로.
  · 다르면(본문이 나중에 고쳐졌거나 사람이 손본 행) → 저장값에서 옛만의 항목을 빼고 새만의 항목을 더한다.
finding_id·본문·다른 열은 계획에 없다. 적용은 `grm_cfr_refs_fix_apply`(218)가 저장값이 계획의 old 와
글자 그대로 같을 때만 한다.

산출: --output 계획 JSON(`grm-cfr-refs-fix-plan/v1`), --sql-output 적용 SQL(300건씩 함수 호출).
exit code: 자격증명/조회 실패 → 2 · 그 외 0.
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path
from typing import Any

import findings_extractors as fe

PLAN_SCHEMA = "grm-cfr-refs-fix-plan/v1"
SOURCES = ("FDA Warning Letter", "FDA 483")
SQL_BATCH = 300
_PAGE_SIZE = 500

# ── 수리 전 추출기(origin/main e5c92cf7 의 findings_extractors 그대로 — 바꾸지 말 것) ──────────
_L_CFR_RE = re.compile(r"\b21\s*CFR\s*(?:Part\s*)?\d+(?:\.\d+)?(?:\([a-z0-9]+\))*", re.I)
_L_LIST_SEP = r"(?:,\s*and\s+|,\s*|and\s+)"
_L_CFR_PARTS_LIST_RE = re.compile(r"21\s*CFR\s*parts\s+(\d+(?:\s*" + _L_LIST_SEP + r"\d+)*)", re.I)
_L_USC_PREFIX_RE = re.compile(r"21\s*U\.S\.C\.\s*§?\s*", re.I)
_L_USC_RE = re.compile(
    r"21\s*U\.S\.C\.\s*§?\s*\d++(?:\([a-zA-Z0-9]+\))*+(?!\s*CFR)"
    r"(?:\s*" + _L_LIST_SEP + r"§?\s*\d++(?:\([a-zA-Z0-9]+\))*+(?!\s*CFR))*",
    re.I,
)
_L_SECTION_RE = re.compile(
    r"sections?\s+\d++(?:\([a-zA-Z0-9]+\))*+(?!\s*CFR)"
    r"(?:\s*" + _L_LIST_SEP + r"\d++(?:\([a-zA-Z0-9]+\))*+(?!\s*CFR))*",
    re.I,
)


def _legacy_extract(text: str) -> list[str]:
    haystack = text or ""
    seen: set[str] = set()
    refs: list[str] = []
    consumed: list[tuple[int, int]] = []

    def _add(ref: str) -> None:
        key = ref.lower()
        if key not in seen:
            seen.add(key)
            refs.append(ref)

    def _overlaps(span: tuple[int, int]) -> bool:
        start, end = span
        return any(not (end <= s or start >= e) for s, e in consumed)

    for match in _L_CFR_PARTS_LIST_RE.finditer(haystack):
        consumed.append(match.span())
        for number in re.findall(r"\d+", match.group(1)):
            _add(f"21 CFR {number}")
    for match in _L_CFR_RE.finditer(haystack):
        if _overlaps(match.span()):
            continue
        ref = re.sub(r"\s+", " ", match.group(0)).strip()
        ref = re.sub(r"(?i)\bcfr\b", "CFR", ref)
        ref = re.sub(r"(?i)\bpart\b", "Part", ref)
        _add(ref)
    for match in _L_USC_RE.finditer(haystack):
        consumed.append(match.span())
        prefix = _L_USC_PREFIX_RE.match(match.group(0))
        body = match.group(0)[prefix.end():] if prefix else match.group(0)
        for number in re.findall(r"\d+(?:\([a-zA-Z0-9]+\))*", body):
            _add(f"21 U.S.C. § {number}")
    for match in _L_SECTION_RE.finditer(haystack):
        if _overlaps(match.span()):
            continue
        consumed.append(match.span())
        for number in re.findall(r"\d+(?:\([a-zA-Z0-9]+\))*", match.group(0)):
            _add(f"section {number}")
    return refs


def source_text(row: dict[str, Any]) -> str:
    """추출기가 본 본문 — 483 은 표제 + 상세(findings_extractors 483 경로와 같은 이음)."""
    if row.get("source") == "FDA 483":
        return " ".join(p for p in (row.get("finding_text"), row.get("detail_text")) if p)
    return row.get("finding_text") or ""


def kinds(removed: list[str], added: list[str]) -> list[str]:
    out = set()
    for r in removed:
        if r.startswith("21 CFR 211.34"):
            out.add("advice_211_34_removed")
        elif r.startswith("section ") or r.startswith("21 U.S.C."):
            out.add("section_number_fixed")
        else:
            out.add("other_removed")
    for r in added:
        if re.search(r"(?:§ |section )\d+[A-Za-z]", r):
            out.add("trailing_letter_kept")
        elif r.startswith("21 CFR"):
            out.add("cfr_added")
        else:
            out.add("other_added")
    return sorted(out)


def plan_row(row: dict[str, Any]) -> dict[str, Any] | None:
    text = source_text(row)
    old = _legacy_extract(text)
    new = fe._extract_us_legal_refs(text)
    if old == new:
        return None
    stored = row.get("cfr_refs")
    stored = list(stored) if isinstance(stored, list) else []
    removed = [r for r in old if r not in new]
    added = [r for r in new if r not in old]
    if stored == old:
        target = list(new)
    else:
        target = [r for r in stored if r not in removed] + [r for r in added if r not in stored]
    if target == stored:
        return None
    return {"finding_id": row["finding_id"], "source": row.get("source"), "old": stored, "new": target,
            "stored_was_legacy": stored == old, "kinds": kinds(removed, added)}


def build_plan(rows: list[dict[str, Any]]) -> dict[str, Any]:
    items = [p for p in (plan_row(r) for r in rows) if p]
    items.sort(key=lambda p: p["finding_id"])
    by = collections.Counter()
    for p in items:
        by[(p["source"], "findings")] += 1
        for k in p["kinds"]:
            by[(p["source"], k)] += 1
    summary = {f"{s} · {k}": n for (s, k), n in sorted(by.items())}
    return {"schema": PLAN_SCHEMA, "scanned": len(rows), "changes": len(items), "summary": summary, "items": items}


def to_sql(plan: dict[str, Any]) -> str:
    out = ["-- 218 조항칸 정정 적용 — cfr_refs_fix_plan.py 가 만들었다. 결과 줄(plan/updated/skipped/edges_*)을 읽어라."]
    items = plan["items"]
    for i in range(0, len(items), SQL_BATCH):
        chunk = [{"finding_id": p["finding_id"], "old": p["old"], "new": p["new"]} for p in items[i:i + SQL_BATCH]]
        lit = json.dumps(chunk, ensure_ascii=False).replace("'", "''")
        out.append(f"select public.grm_cfr_refs_fix_apply('{lit}'::jsonb);")
    return "\n".join(out) + "\n"


def fetch_rows(base: str, key: str) -> list[dict[str, Any]]:
    import findings_supabase_backfill as fsb
    rows: list[dict[str, Any]] = []
    for src in SOURCES:
        rows += fsb._fetch_all_pages(
            base, key, "findings", select="finding_id,source,finding_text,detail_text,cfr_refs",
            page_size=_PAGE_SIZE, order="finding_id.asc", extra_params={"source": f"eq.{src}"})
    return rows


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="지적 조항칸(cfr_refs) 정정 계획 생성(읽기 전용, migration 218).")
    p.add_argument("--output", required=True, help="계획 JSON 경로")
    p.add_argument("--sql-output", help="적용 SQL 경로(grm_cfr_refs_fix_apply 호출)")
    p.add_argument("--input", help="DB 대신 이 JSON 행 목록을 읽는다(시험·재현용)")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    args = p.parse_args(argv)
    if args.input:
        rows = json.loads(Path(args.input).read_text(encoding="utf-8"))
    else:
        from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
        creds = resolve_supabase_service_credentials(args)
        if creds is None:
            print("cfr_refs_fix_plan: --supabase-url/--service-role-key 또는 $SUPABASE_URL/$SUPABASE_SERVICE_ROLE_KEY 필요.",
                  file=sys.stderr)
            return 2
        base = normalize_supabase_url(creds[0])
        if base is None:
            print("cfr_refs_fix_plan: SUPABASE_URL must start with https://", file=sys.stderr)
            return 2
        try:
            rows = fetch_rows(base, creds[1])
        except (RuntimeError, ValueError) as exc:
            print(f"cfr_refs_fix_plan: {exc}", file=sys.stderr)
            return 2
    plan = build_plan(rows)
    Path(args.output).write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.sql_output:
        Path(args.sql_output).write_text(to_sql(plan), encoding="utf-8")
    print(json.dumps({"scanned": plan["scanned"], "changes": plan["changes"], "summary": plan["summary"]},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
