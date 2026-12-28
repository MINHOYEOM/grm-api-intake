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

산출(미리보기, 읽기만): --output 계획 JSON(`grm-cfr-refs-fix-plan/v1` — 글 번호·지금 값·바꿀 값·까닭(kinds)),
  --gate-check 블록 게이트 대조, --advice-output 211.34 가 든 문장 전부, --summary-md 표, --sql-output 적용 SQL.
적용: --apply <계획 JSON> --expect-sha <그 파일의 sha256> — sha 가 같을 때만 300건씩 grm_cfr_refs_fix_apply 를 부른다.
  계획과 적용 사이에 값이 바뀐 행은 함수가 건너뛰고 skipped_ids 로 돌려준다.
실행은 워크플로 `.github/workflows/grm-cfr-refs-fix.yml` 에서만(로컬 PC 에 service-role 키를 두지 않는다).
exit code: 자격증명/조회 실패·sha 불일치·적용 실패 → 2 · 그 외 0.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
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


def kinds(removed: list[str], added: list[str], rule_added: list[str] | None = None) -> list[str]:
    """실제로 빠진·더해진 항목의 꼴. rule_added 밖의 더한 항목은 규칙 수리가 아니라 낡은 저장값을 본문으로 채운 것."""
    out = set()
    for r in removed:
        if r.startswith("21 CFR 211.34"):
            out.add("advice_211_34_removed")
        elif r.startswith("section ") or r.startswith("21 U.S.C."):
            out.add("section_number_fixed")
        else:
            out.add("other_removed")
    for r in added:
        if rule_added is not None and r not in rule_added:
            out.add("stale_value_filled")
        elif re.search(r"(?:§ |section )\d+[A-Za-z]", r):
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
    stored = row.get("cfr_refs")
    stored = list(stored) if isinstance(stored, list) else []
    wl = row.get("source") == "FDA Warning Letter"
    if old == new and not (wl and stored != new):
        return None
    removed = [r for r in old if r not in new]
    added = [r for r in new if r not in old]
    if wl:
        # 경고서한은 본문을 나중에 다시 받은 편지가 있어(옛 480자 절단 복원) 저장값이 본문보다 낡은 행이 있다.
        # 지금 규칙으로 본문에서 읽히는 조항은 모두 더하고, 권고 문장의 211.34 는 저장값에 남아 있어도 뺀다
        # (운영 DB 본문의 211.34 563건은 전부 권고 문장이었다). 그 밖의 저장 항목은 규칙이 뺀 것만 뺀다.
        removed += [r for r in stored if r.startswith("21 CFR 211.34") and r not in new and r not in removed]
        added = [r for r in new if r not in stored]
    if stored == old:
        target = list(new)
    else:
        target = [r for r in stored if r not in removed] + [r for r in added if r not in stored]
    if target == stored:
        return None
    return {"finding_id": row["finding_id"], "source": row.get("source"), "old": stored, "new": target,
            "stored_was_legacy": stored == old,
            "kinds": kinds([r for r in stored if r not in target], [r for r in target if r not in stored],
                           [r for r in new if r not in old])}


def build_plan(rows: list[dict[str, Any]]) -> dict[str, Any]:
    items = [p for p in (plan_row(r) for r in rows) if p]
    items.sort(key=lambda p: p["finding_id"])
    by = collections.Counter()
    for p in items:
        by[(p["source"], "findings")] += 1
        for k in p["kinds"]:
            by[(p["source"], k)] += 1
    summary = {f"{s} · {k}": n for (s, k), n in sorted(by.items())}
    # 조항이 하나도 남지 않게 되는 글(따로 본다)
    emptied = [{"finding_id": p["finding_id"], "source": p["source"], "old": p["old"]}
               for p in items if p["old"] and not p["new"]]
    return {"schema": PLAN_SCHEMA, "scanned": len(rows), "changes": len(items), "summary": summary,
            "emptied": emptied, "items": items}


def advice_sentences(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """본문에 211.34 가 든 지적 전부와 그 문장. advice = 매일 연결(kg_clause_text·218 grm_without_advice)이
    권고 문장으로 보고 읽지 않는 문장인가."""
    import kg_clause_text as kct
    out = []
    for r in rows:
        t = source_text(r)
        if "211.34" not in t:
            continue
        for sent in kct._SENT_SPLIT.split(t):
            if "211.34" in sent:
                out.append({"finding_id": r["finding_id"], "source": r.get("source"),
                            "advice": bool(kct._ADVICE.search(sent)), "sentence": sent.strip()})
    ids = {x["finding_id"] for x in out}
    not_adv = sorted({x["finding_id"] for x in out if not x["advice"]})
    return {"findings": len(ids), "sentences": len(out), "findings_with_non_advice_sentence": not_adv, "items": out}


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def summary_md(plan: dict[str, Any] | None = None, gate: dict[str, Any] | None = None,
               advice: dict[str, Any] | None = None, sha: str = "", applied: dict[str, Any] | None = None) -> str:
    out = ["## 지적 조항칸 정정 (218)", ""]
    if plan is not None:
        out += [f"- 훑은 지적 {plan['scanned']:,} · 바꿀 지적 {plan['changes']:,} · 조항이 모두 빠지는 지적 {len(plan['emptied'])}",
                f"- 계획 파일 sha256 `{sha}`", "", "| 출처 · 종류 | 건수 |", "|---|---:|"]
        out += [f"| {k} | {n:,} |" for k, n in plan["summary"].items()]
        out.append("")
    if gate is not None:
        out += [f"- 게이트 대조: 편지 {gate['letters']:,} · 블록 {gate['blocks']:,} · 옛 판정과 다른 블록 **{gate['mismatches']}**"
                f" · 나누기 실패 편지 {gate['letters_failed']}", ""]
    if advice is not None:
        out += [f"- 본문에 211.34 가 든 지적 {advice['findings']:,} · 문장 {advice['sentences']:,}"
                f" · 권고 문장이 아닌 문장이 있는 지적 {len(advice['findings_with_non_advice_sentence'])}", ""]
    if applied is not None:
        out += [f"- 적용(sha `{sha}`): 계획 {applied['plan']:,} · 바꿈 {applied['updated']:,} · 건너뜀(그 사이 값이 바뀜) "
                f"{applied['skipped']:,} · 지운 엣지 {applied['edges_deleted']:,} · 더한 엣지 {applied['edges_inserted']:,}"
                f" · 묶음 {applied['batches_done']}/{applied['batches']}", ""]
        if applied.get("error"):
            out += [f"- **멈춤**: {applied['error']} — 끝난 묶음은 반영됐다. 같은 계획으로 다시 적용하면 이미 바뀐 행은 건너뛴다.", ""]
    return "\n".join(out) + "\n"


def _rpc(base: str, key: str, fn: str, payload: dict[str, Any]) -> Any:
    import requests
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    try:
        resp = requests.post(f"{base}/rest/v1/rpc/{fn}", headers=headers, json=payload, timeout=120)
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"rpc {fn} failed ({type(exc).__name__})") from None
    if resp.status_code >= 400:
        raise RuntimeError(f"rpc {fn} failed (http_{resp.status_code})")
    return resp.json()


def apply_plan(plan: dict[str, Any], call) -> dict[str, Any]:
    """계획을 SQL_BATCH 씩 적용 함수에 넘긴다. call(chunk) -> 함수 결과(jsonb). 실패하면 거기서 멈추고 그때까지를 돌려준다."""
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"계획 schema 가 {PLAN_SCHEMA} 가 아니다")
    items = plan["items"]
    batches = (len(items) + SQL_BATCH - 1) // SQL_BATCH
    tot = {"plan": 0, "updated": 0, "skipped": 0, "edges_deleted": 0, "edges_inserted": 0, "skipped_ids": [],
           "batches": batches, "batches_done": 0, "error": ""}
    for i in range(0, len(items), SQL_BATCH):
        chunk = [{"finding_id": p["finding_id"], "old": p["old"], "new": p["new"]} for p in items[i:i + SQL_BATCH]]
        try:
            got = call(chunk)
        except RuntimeError as exc:
            tot["error"] = str(exc)
            break
        for k in ("plan", "updated", "skipped", "edges_deleted", "edges_inserted"):
            tot[k] += int(got.get(k) or 0)
        tot["skipped_ids"] += list(got.get("skipped_ids") or [])
        tot["batches_done"] += 1
    return tot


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


def gate_check(raw_signals: list[dict[str, Any]]) -> dict[str, Any]:
    """편지 전문마다 지적 나누기를 돌리며, 블록 게이트의 조항 판정(_legacy_has_legal_ref)이 옛 추출(이 파일의
    _legacy_extract)이 비었는가와 한 번이라도 다른지 센다. 다르면 서한 나누기·finding_id 가 바뀔 수 있다."""
    calls, mismatches, failed = 0, [], 0
    real = fe._legacy_has_legal_ref

    def spy(text: str) -> bool:
        nonlocal calls
        calls += 1
        got = real(text)
        if got != bool(_legacy_extract(text)):
            mismatches.append((text or "")[:160])
        return got

    fe._legacy_has_legal_ref = spy
    try:
        for rs in raw_signals:
            try:
                fe.findings_from_raw_signal(rs)
            except Exception:  # 나누기 실패는 이 비교 밖 — 세기만 한다
                failed += 1
    finally:
        fe._legacy_has_legal_ref = real
    return {"letters": len(raw_signals), "blocks": calls, "mismatches": len(mismatches),
            "mismatch_samples": mismatches[:20], "letters_failed": failed}


def fetch_raw_signals(base: str, key: str) -> list[dict[str, Any]]:
    import findings_supabase_backfill as fsb
    # 행 그대로 넘긴다 — raw_json 글은 추출기가 스스로 읽는다(findings_supabase_backfill 과 같다).
    return fsb._fetch_all_pages(base, key, "raw_signals", select="*", page_size=200, order="raw_signal_id.asc",
                                extra_params={"source": "eq.FDA Warning Letter"})


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="지적 조항칸(cfr_refs) 정정 — 계획(읽기 전용) 또는 sha 를 확인한 적용(migration 218).")
    p.add_argument("--output", help="계획 JSON 경로(미리보기)")
    p.add_argument("--sql-output", help="적용 SQL 경로(grm_cfr_refs_fix_apply 호출)")
    p.add_argument("--input", help="DB 대신 이 JSON 행 목록을 읽는다(시험·재현용)")
    p.add_argument("--gate-check", help="경고서한 편지 전문 전체로 블록 게이트가 옛 판정과 같은지 세어 이 경로에 쓴다")
    p.add_argument("--advice-output", help="본문에 211.34 가 든 지적과 그 문장 전부를 이 경로에 쓴다")
    p.add_argument("--summary-md", help="표(step summary)를 이 경로에 쓴다")
    p.add_argument("--apply", help="이 계획 JSON 을 적용한다(--expect-sha 필수)")
    p.add_argument("--expect-sha", help="--apply 계획 파일의 sha256(미리보기 표에 있는 값)")
    p.add_argument("--report", help="적용 결과 JSON 경로")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    args = p.parse_args(argv)
    if bool(args.apply) == bool(args.output):
        print("cfr_refs_fix_plan: --output(미리보기) 와 --apply(적용) 중 하나만.", file=sys.stderr)
        return 2
    if args.apply:
        sha = file_sha256(args.apply)
        if not args.expect_sha or sha != args.expect_sha.strip().lower():
            print(f"cfr_refs_fix_plan: 계획 파일 sha256 {sha} 가 --expect-sha 와 다르다 — 적용하지 않는다.", file=sys.stderr)
            return 2
    creds = base = None
    if not (args.input and not args.apply and not args.gate_check):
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
    if args.apply:
        plan = json.loads(Path(args.apply).read_text(encoding="utf-8"))
        try:
            res = apply_plan(plan, lambda chunk: _rpc(base, creds[1], "grm_cfr_refs_fix_apply", {"p_plan": chunk}))
        except ValueError as exc:
            print(f"cfr_refs_fix_plan: {exc}", file=sys.stderr)
            return 2
        if args.report:
            Path(args.report).write_text(json.dumps({"plan_sha256": sha, **res}, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
        if args.summary_md:
            Path(args.summary_md).write_text(summary_md(sha=sha, applied=res), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "skipped_ids"}, ensure_ascii=False))
        return 2 if res["error"] else 0
    gate = None
    try:
        if args.input:
            rows = json.loads(Path(args.input).read_text(encoding="utf-8"))
        else:
            rows = fetch_rows(base, creds[1])
        if args.gate_check:
            gate = gate_check(fetch_raw_signals(base, creds[1]))
    except (RuntimeError, ValueError) as exc:
        print(f"cfr_refs_fix_plan: {exc}", file=sys.stderr)
        return 2
    plan = build_plan(rows)
    Path(args.output).write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    sha = file_sha256(args.output)
    if args.sql_output:
        Path(args.sql_output).write_text(to_sql(plan), encoding="utf-8")
    if gate is not None:
        Path(args.gate_check).write_text(json.dumps(gate, ensure_ascii=False, indent=1), encoding="utf-8")
    advice = None
    if args.advice_output:
        advice = advice_sentences(rows)
        Path(args.advice_output).write_text(json.dumps(advice, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.summary_md:
        Path(args.summary_md).write_text(summary_md(plan, gate, advice, sha), encoding="utf-8")
    print(json.dumps({"scanned": plan["scanned"], "changes": plan["changes"], "emptied": len(plan["emptied"]),
                      "plan_sha256": sha, "summary": plan["summary"],
                      "gate_mismatches": gate["mismatches"] if gate else None}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
