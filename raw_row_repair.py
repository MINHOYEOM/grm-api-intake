#!/usr/bin/env python3
"""승인된 정정표대로 raw_signals.row_json 의 칸 하나씩을 고친다. 기본은 미리보기다.

## 왜 SQL 이 아니라 이 도구인가

raw_signals 의 원문 칸(raw_json·row_json·raw_sha256)은 트리거(150)가 막아 DB 함수
`raw_signal_apply_version` 으로만 바뀐다. 그 함수가 바꾸기 전 판을 raw_signal_versions 에 남긴다.
DB 안의 백업은 그 판이다. 이 함수는 raw_json 이 그대로면 'unchanged' 로 아무것도 하지 않는다.
그래서 정정 기록(`row_repairs`)을 raw_json 에 덧붙여 함께 보낸다. ema_relevance_apply.py 와 같은 방식이다.
이 키는 raw_update.CONTENT_FIELDS 밖이라 원문 지문(내용 비교)은 바뀌지 않는다. 도구가 매 행 확인한다.

## 안전장치

- 대상마다 지금 값이 정정표의 before 와 다르면 **한 행도 쓰지 않고** 멈춘다(이미 after 인 행은 건너뜀).
- 바꾼 칸 말고 row_json 의 다른 칸이 전후 같은지 행마다 확인한다. 쓴 뒤 다시 읽어 한 번 더 확인한다.
- raw_set(원문에 더할 칸)은 내용 지문 칸이면 거부한다.
- --apply 는 --backup 파일이 있어야 돈다(대상 행의 쓰기 전 raw_json·row_json·지문).
- --rollback: 이 정정표 이름(label)으로 남은 옛 판을 raw_signal_versions 에서 찾아 그대로 되쓴다.
  되쓰기도 같은 함수를 지나므로 판이 하나 더 쌓인다.

## 정정표 형식(JSON)

    {"label": "data-fix-2026-12-24",
     "items": [{"source": "...", "document_id": "...", "evidence": "...",
                "changes": [{"field": "signal_tier", "before": "Tier 1", "after": "Tier 2"}],
                "raw_set": {"comments_close_on": "2026-08-31"}}]}

한 문서는 한 번만 나온다. 한 문서의 여러 칸은 changes 에 함께 적는다(한 판으로 쓴다).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import findings_supabase_backfill as fsb
import raw_update
import raw_versioning as rv
from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
from grm_findings import canonical_json

REPAIR_KEY = "row_repairs"
SELECT = "source,document_id,raw_signal_id,raw_sha256,raw_json,row_json"
ITEM_KEYS = ("source", "document_id", "evidence")
CHANGE_KEYS = ("field", "before", "after")
_CHUNK = 80


class PlanError(ValueError):
    pass


def load_plan(path: Path) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(plan, dict) or not str(plan.get("label") or "").strip():
        raise PlanError("정정표에 label 이 필요합니다")
    items = plan.get("items")
    if not isinstance(items, list) or not items:
        raise PlanError("정정표에 items 가 필요합니다")
    seen: set[tuple[str, str]] = set()
    for n, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise PlanError(f"{n}행: 객체가 아닙니다")
        for k in ITEM_KEYS:
            if not isinstance(it.get(k), str):
                raise PlanError(f"{n}행: {k} 는 문자열이어야 합니다")
            if not it[k].strip():
                raise PlanError(f"{n}행: {k} 가 비었습니다")
        changes = it.get("changes")
        if not isinstance(changes, list) or not changes:
            raise PlanError(f"{n}행: changes 가 필요합니다")
        fields = set()
        for c in changes:
            if not isinstance(c, dict) or any(not isinstance(c.get(k), str) for k in CHANGE_KEYS):
                raise PlanError(f"{n}행: changes 는 field·before·after 문자열")
            if not c["field"].strip() or c["field"] == REPAIR_KEY or c["field"] in fields:
                raise PlanError(f"{n}행: field {c['field']!r} 를 쓸 수 없습니다(빈 값·중복·{REPAIR_KEY})")
            if c["before"] == c["after"]:
                raise PlanError(f"{n}행: {c['field']} 의 before 와 after 가 같습니다")
            fields.add(c["field"])
        raw_set = it.get("raw_set", {})
        if not isinstance(raw_set, dict):
            raise PlanError(f"{n}행: raw_set 은 객체여야 합니다")
        blocked = set(raw_update.CONTENT_FIELDS.get(it["source"], ())) | {REPAIR_KEY}
        if blocked & set(raw_set):
            raise PlanError(f"{n}행: raw_set 에 내용 지문 칸 {sorted(blocked & set(raw_set))}")
        key = (it["source"], it["document_id"])
        if key in seen:   # 한 행은 한 판으로 — 여러 칸은 changes 에
            raise PlanError(f"{n}행: 같은 문서가 두 번 나옵니다 {key}")
        seen.add(key)
    return plan


def _obj(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("JSON 객체가 아닙니다")
    return value


def others_equal(old: dict[str, Any], new: dict[str, Any], fields: set[str]) -> bool:
    """fields 말고 모든 칸이 같은가(키 집합까지)."""
    strip = lambda d: {k: v for k, v in d.items() if k not in fields}  # noqa: E731
    return canonical_json(strip(old)) == canonical_json(strip(new))


def check(plan: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """쓰기 전 전수 판정(순수). 반환: (행별 결과, 전부 쓸 수 있나)."""
    by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        by_key.setdefault((str(r.get("source")), str(r.get("document_id"))), []).append(r)
    out: list[dict[str, Any]] = []
    ok = True
    for it in plan["items"]:
        res: dict[str, Any] = {"source": it["source"], "document_id": it["document_id"],
                               "changes": it["changes"]}
        out.append(res)
        found = by_key.get((it["source"], it["document_id"]), [])
        if len(found) != 1:
            res["status"] = "not_found" if not found else "ambiguous"
            ok = False
            continue
        row = found[0]
        res["raw_signal_id"] = row.get("raw_signal_id")
        try:
            meta = _obj(row.get("row_json"))
            raw = _obj(row.get("raw_json"))
        except (ValueError, TypeError):
            res["status"] = "invalid_stored_json"
            ok = False
            continue
        if not row.get("raw_sha256"):
            res["status"] = "missing_raw_sha256"
            ok = False
            continue
        current = {c["field"]: meta.get(c["field"]) for c in it["changes"]}
        res["current"] = current
        if all(current[c["field"]] == c["after"] for c in it["changes"]):
            res["status"] = "already"
            continue
        if any(current[c["field"]] != c["before"] for c in it["changes"]):
            res["status"] = "unexpected_current"   # 일부만 바뀐 행도 여기 — 사람이 본다
            ok = False
            continue
        fields = {c["field"] for c in it["changes"]}
        new_meta = {**meta, **{c["field"]: c["after"] for c in it["changes"]}}
        new_raw = build_raw(raw, it, plan["label"], str(row["raw_sha256"]))
        if not others_equal(meta, new_meta, fields):
            res["status"] = "other_fields_changed"
            ok = False
            continue
        if raw_update.CONTENT_FIELDS.get(it["source"]) and (
                raw_update.content_sha256(it["source"], raw)
                != raw_update.content_sha256(it["source"], new_raw)):
            res["status"] = "content_fingerprint_changed"
            ok = False
            continue
        res["status"] = "would_apply"
        res["_row"], res["_new_meta"], res["_new_raw"] = row, new_meta, new_raw
    return out, ok


def build_raw(raw: dict[str, Any], it: dict[str, Any], label: str, prev_sha: str) -> dict[str, Any]:
    log = list(raw.get(REPAIR_KEY) or []) if isinstance(raw.get(REPAIR_KEY), list) else []
    log.append({"label": label, "changes": it["changes"], "evidence": it["evidence"],
                "previous_raw_sha256": prev_sha})
    return {**raw, **(it.get("raw_set") or {}), REPAIR_KEY: log}


def apply(results: list[dict[str, Any]], *, label: str, base: str, key: str,
          post: Callable[..., Any] | None = None) -> bool:
    """check() 가 전부 통과한 뒤에만 부른다. 한 건이라도 실패하면 거기서 멈춘다."""
    for res in results:
        if res["status"] != "would_apply":
            continue
        try:
            saved = rv.replace_raw(
                base, key, res["_row"], res["_new_raw"], change_kind="repair",
                changed_by=f"raw_row_repair:{label}",
                record_extra={"row_json": canonical_json(res["_new_meta"])},
                diff_summary={**{c["field"]: {"before": c["before"], "after": c["after"]}
                                 for c in res["changes"]}, "plan": label}, post=post)
        except rv.ApplyVersionError as exc:
            res["status"] = exc.status
            return False
        res["status"] = "applied" if saved["status"] == "applied" else saved["status"]
        if res["status"] != "applied":
            return False
    return True


def verify_after(plan: dict[str, Any], before_rows: list[dict[str, Any]],
                 after_rows: list[dict[str, Any]]) -> list[str]:
    """쓴 뒤 다시 읽은 행이 after 이고 다른 칸이 그대로인지. 문제 목록을 돌려준다."""
    old = {(r["source"], r["document_id"]): _obj(r["row_json"]) for r in before_rows}
    new = {(r["source"], r["document_id"]): _obj(r["row_json"]) for r in after_rows}
    problems = []
    for it in plan["items"]:
        k = (it["source"], it["document_id"])
        if k not in new:
            problems.append(f"{k}: 다시 읽지 못함")
        elif any(new[k].get(c["field"]) != c["after"] for c in it["changes"]):
            problems.append(f"{k}: after 가 아닌 칸이 있음")
        elif k in old and not others_equal(old[k], new[k], {c["field"] for c in it["changes"]}):
            problems.append(f"{k}: 다른 칸이 바뀜")
    return problems


def rollback(plan: dict[str, Any], rows: list[dict[str, Any]], versions: list[dict[str, Any]], *,
             do_write: bool, base: str, key: str,
             post: Callable[..., Any] | None = None) -> tuple[list[dict[str, Any]], bool]:
    """이 label 로 남긴 옛 판(쓰기 직전 판)을 되쓴다. 지금 값이 after 가 아니면 그 행은 멈춤."""
    changed_by = f"raw_row_repair:{plan['label']}"
    latest: dict[str, dict[str, Any]] = {}
    for v in versions:
        if v.get("changed_by") != changed_by:
            continue
        rid = str(v.get("raw_signal_id"))
        if rid not in latest or int(v["version_no"]) > int(latest[rid]["version_no"]):
            latest[rid] = v
    by_key = {(str(r["source"]), str(r["document_id"])): r for r in rows}
    out, ok = [], True
    for it in plan["items"]:
        res = {"source": it["source"], "document_id": it["document_id"]}
        out.append(res)
        row = by_key.get((it["source"], it["document_id"]))
        if row is None:
            res["status"] = "not_found"
            ok = False
            continue
        meta = _obj(row["row_json"])
        at_before = all(meta.get(c["field"]) == c["before"] for c in it["changes"])
        at_after = all(meta.get(c["field"]) == c["after"] for c in it["changes"])
        v = latest.get(str(row["raw_signal_id"]))
        if v is None:
            res["status"] = "never_applied" if at_before else "no_version"
            ok = ok and at_before
            continue
        if not at_after:
            res["status"] = "changed_since"   # 정정 뒤 다른 도구가 바꿨다 — 덮지 않는다
            ok = False
            continue
        res["status"] = "would_restore"
        res["_row"], res["_v"] = row, v
    if not ok or not do_write:
        return out, ok
    for res in out:
        if res["status"] != "would_restore":
            continue
        try:
            rv.replace_raw(base, key, res["_row"], _obj(res["_v"]["raw_json"]),
                           change_kind="repair", changed_by=f"{changed_by}:rollback",
                           record_extra={"row_json": str(res["_v"]["row_json"])},
                           diff_summary={"rollback_of": plan["label"]}, post=post)
        except rv.ApplyVersionError as exc:
            res["status"] = exc.status
            return out, False
        res["status"] = "restored"
    return out, True


def fetch_rows(base: str, key: str, plan: dict[str, Any]) -> list[dict[str, Any]]:
    by_source: dict[str, list[str]] = {}
    for it in plan["items"]:
        by_source.setdefault(it["source"], []).append(it["document_id"])
    rows: list[dict[str, Any]] = []
    for source, ids in by_source.items():
        for i in range(0, len(ids), _CHUNK):
            quoted = ",".join('"' + d.replace('"', "") + '"' for d in ids[i:i + _CHUNK])
            rows += fsb._fetch_all_pages(base, key, "raw_signals", select=SELECT, page_size=500,
                                         order="raw_signal_id.asc",
                                         extra_params={"source": f"eq.{source}",
                                                       "document_id": f"in.({quoted})"})
    return rows


def fetch_versions(base: str, key: str, rows: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
    ids = [str(r["raw_signal_id"]) for r in rows]
    out: list[dict[str, Any]] = []
    for i in range(0, len(ids), _CHUNK):
        quoted = ",".join('"' + d + '"' for d in ids[i:i + _CHUNK])
        out += fsb._fetch_all_pages(
            base, key, "raw_signal_versions",
            select="raw_signal_id,version_no,changed_by,raw_json,row_json", page_size=500,
            order="raw_signal_id.asc",
            extra_params={"raw_signal_id": f"in.({quoted})",
                          "changed_by": f"eq.raw_row_repair:{label}"})
    return out


def emit_check_sql(plan: dict[str, Any]) -> str:
    """읽기 전용 대조 SQL — 정정표의 행마다 지금 값이 before/after 중 어느 쪽인지 센다."""
    def q(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"
    values = ",\n  ".join(f"({q(i['source'])}, {q(i['document_id'])}, {q(c['field'])}, "
                          f"{q(c['before'])}, {q(c['after'])})"
                          for i in plan["items"] for c in i["changes"])
    return ("-- " + plan["label"] + " 대조(읽기 전용). before=쓰기 전, after=쓴 뒤 기대.\n"
            "with plan(source, document_id, field, before, after) as (values\n  " + values + "\n)\n"
            "select case when r.raw_signal_id is null then 'not_found'\n"
            "            when coalesce(r.row_json::jsonb ->> p.field, '') = p.before then 'before'\n"
            "            when coalesce(r.row_json::jsonb ->> p.field, '') = p.after then 'after'\n"
            "            else 'unexpected' end as state, count(*)\n"
            "from plan p left join public.raw_signals r\n"
            "  on r.source = p.source and r.document_id = p.document_id\n"
            "group by 1 order by 1;\n")


def _public(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in results]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("plan", type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="승인된 정정표만")
    mode.add_argument("--rollback", action="store_true", help="이 label 로 고친 행을 옛 판으로")
    mode.add_argument("--emit-check-sql", action="store_true", help="읽기 전용 대조 SQL 만 출력")
    p.add_argument("--backup", type=Path, help="--apply 때 필수: 쓰기 전 행 저장 위치")
    p.set_defaults(supabase_url="", service_role_key="")
    args = p.parse_args(argv)
    try:
        plan = load_plan(args.plan)
    except (OSError, ValueError) as exc:
        print(f"정정표 오류: {exc}", file=sys.stderr)
        return 2
    if args.emit_check_sql:
        print(emit_check_sql(plan))
        return 0
    if args.apply and not args.backup:
        p.error("--apply 에는 --backup 이 필요합니다")
    creds = resolve_supabase_service_credentials(args)
    base = normalize_supabase_url(creds[0]) if creds else None
    if base is None:
        p.error("SUPABASE_URL(https)과 SUPABASE_SERVICE_ROLE_KEY가 필요합니다")
    key = creds[1]
    try:
        rows = fetch_rows(base, key, plan)
    except RuntimeError:
        print("raw_signals 조회 실패", file=sys.stderr)
        return 2

    if args.rollback:
        try:
            versions = fetch_versions(base, key, rows, plan["label"])
        except RuntimeError:
            print("raw_signal_versions 조회 실패", file=sys.stderr)
            return 2
        results, ok = rollback(plan, rows, versions, do_write=True, base=base, key=key)
        print(json.dumps({"mode": "rollback", "ok": ok,
                          "counts": Counter(r["status"] for r in results),
                          "rows": _public(results)}, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    results, ok = check(plan, rows)
    counts = Counter(r["status"] for r in results)
    if not args.apply or not ok:
        print(json.dumps({"mode": "preview", "ok": ok, "counts": counts,
                          "rows": _public(results)}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    args.backup.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    done = apply(results, label=plan["label"], base=base, key=key)
    problems = verify_after(plan, rows, fetch_rows(base, key, plan)) if done else ["쓰기 중단"]
    print(json.dumps({"mode": "apply", "ok": done and not problems,
                      "counts": Counter(r["status"] for r in results), "problems": problems,
                      "rows": _public(results)}, ensure_ascii=False, indent=2))
    return 0 if done and not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
