#!/usr/bin/env python3
"""저장된 전문에는 있는데 관찰 칸(`raw_json.fda_483_observations`)에서 빠진 FDA 483 관찰을 넣는다(2026-12-25).

표제가 판독에서 깨져 앞 관찰 상세에 붙었거나 아예 버려진 관찰이 대상이다(#2241, #2591). 전문과 한 건씩 대조해
승인받은 입력 파일(docs/specs/ 아래 JSON)만 받는다. FDA 사이트에는 요청하지 않는다.

한 문서에서 하는 일
  · `add`  — 빠진 관찰을 번호 순서 자리에 넣는다.
  · `cut`  — 앞 관찰 상세 끝에 붙어 있던 그 관찰의 글을 떼어 낸다(앞 관찰의 표제·번호는 그대로).
지키는 것
  · 앞 관찰의 표제·상세가 입력을 만들 때와 다르면(md5) 그 문서는 건너뛴다.
  · 이미 있는 표제는 넣지 않는다. 다른 관찰은 건드리지 않는다.
  · 떼어 낸 글은 새 관찰 어딘가에 있어야 한다(`collect_fda_483.lost_483_text`). 입력의 `dropped`(판독 정정·쪽 머리말로
    사라지는 토막, 사람이 본 것)에 없는 관찰 글이 사라지면 거부한다.
  · 추출기가 옛 지적을 하나도 잃지 않고(`retired` 에 적은 "AMENDMENT 1" 같은 조각 표제만 예외) 새 지적을 입력과 같은 id·문장으로 내지 않으면 거부한다.
  · 옛 판 보관: `raw_versioning.replace_raw` 한 길로만 쓴다. 새 지적 행은 일일 적재와 같은 함수로 넣는다
    (`raw_body_followup.followup`, 입력에 적은 id 만) — 국문·상세는 번역 적용 경로가 채운다.
되돌리기(`--revert`): 넣은 관찰을 빼고 앞 관찰 상세를 입력의 옛 글로 돌린다. 이미 생긴 지적 행은 지우지 않는다 —
  `findings_exclude.py` 명단으로 숨긴다. 기본은 둘 다 미리보기다.

입력(schema `grm-483-missing-observations/v1`)
  {"schema": "...", "documents": [{"document_id": "fda483-1",
     "cut": [{"number": "6", "deficiency_md5": "…", "detail_before": "…", "detail_after": "…"}],
     "add": [{"number": "7", "deficiency": "…", "detail": "…", "finding_id": "finding-…"}],
     "dropped": ["…"], "retired": ["AMENDMENT 1"]}]}
  앞 관찰의 옛 글에 서식 머리글의 개인 이름이 섞여 있으면 `detail_before` 에는 이름을 "[recipient]" 처럼 가려 적고
  `detail_before_md5`(공백 정리한 옛 글 전체의 md5)를 함께 적는다. 대조는 md5 로 하고, 되돌리면 가린 글이 들어간다(옛 판에는 원래 글이 남는다).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

SCHEMA = "grm-483-missing-observations/v1"
CHANGED_BY = "apply_483_missing_observations"
OBS_KEY = "fda_483_observations"
_DOC_RE = re.compile(r"^fda483-\d{4,9}$")


class InputError(ValueError):
    pass


class PlanError(ValueError):
    """이 문서는 넣을 수 없다 — 사유 코드."""


@dataclass
class Report:
    mode: str
    documents: int = 0
    planned: int = 0
    unchanged: int = 0
    skipped: int = 0
    added: int = 0
    cut: int = 0
    applied: int = 0
    findings_inserted: int = 0
    rows: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _loads(value: Any) -> dict[str, Any]:
    data = json.loads(value) if isinstance(value, str) else value
    return dict(data) if isinstance(data, dict) else {}


def load_input(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    docs = data.get("documents") if isinstance(data, dict) and data.get("schema") == SCHEMA else None
    if not isinstance(docs, list) or not docs:
        raise InputError(f"schema {SCHEMA} 와 documents 가 필요하다")
    seen: set[str] = set()
    for d in docs:
        doc = str(d.get("document_id") or "")
        if not _DOC_RE.match(doc) or doc in seen:
            raise InputError(f"document_id 오류 또는 중복: {doc!r}")
        seen.add(doc)
        if not d.get("add"):
            raise InputError(f"{doc}: add 가 비었다")
        for a in d["add"]:
            if not str(a.get("number") or "").isdigit() or not _norm(a.get("deficiency")) or not a.get("finding_id"):
                raise InputError(f"{doc}: add 에 number·deficiency·finding_id 필요")
        if not all(re.fullmatch(r"[0-9a-f]{32}", str(x)) for x in d.get("dropped_md5") or []):
            raise InputError(f"{doc}: dropped_md5 형식 오류")
        for x in d.get("cut") or []:
            if not x.get("number") or not x.get("deficiency_md5") or not {"detail_before", "detail_after"} <= set(x):
                raise InputError(f"{doc}: cut 에 number·deficiency_md5·detail_before·detail_after 필요")
            if "detail_before_md5" in x and not re.fullmatch(r"[0-9a-f]{32}", str(x["detail_before_md5"])):
                raise InputError(f"{doc}: detail_before_md5 형식 오류")
    return docs


def _host_index(observations: list[dict[str, Any]], cut: dict[str, Any], detail_key: str) -> int:
    want = {_md5(_norm(cut[detail_key]))}
    if detail_key == "detail_before" and cut.get("detail_before_md5"):
        want.add(cut["detail_before_md5"])            # 이름을 가려 적은 옛 글 — 원래 글은 md5 로, 되돌린 뒤 재적용은 가린 글로
    hits = [i for i, o in enumerate(observations)
            if str(o.get("number")) == str(cut["number"]) and _md5(_norm(o.get("deficiency"))) == cut["deficiency_md5"]
            and _md5(_norm(o.get("detail"))) in want]
    if len(hits) != 1:
        raise PlanError(f"host-changed:{cut['number']}")
    return hits[0]


def _insert_at(observations: list[dict[str, Any]], number: int) -> int:
    """번호 순서 자리 — 자기보다 작은 번호 가운데 마지막 것의 바로 뒤."""
    at = 0
    for i, o in enumerate(observations):
        n = str(o.get("number") or "")
        if n.isdigit() and int(n) < number:
            at = i + 1
    return at


def plan(observations: list[dict[str, Any]], entry: dict[str, Any], *, revert: bool = False
         ) -> list[dict[str, Any]] | None:
    """새 관찰 목록. 이미 끝난 문서면 None. 넣을 수 없으면 PlanError(순수 함수)."""
    out = [dict(o) for o in observations]
    titles = {_norm(o.get("deficiency")).casefold() for o in out}
    have = [_norm(a["deficiency"]).casefold() in titles for a in entry["add"]]
    if all(have) != revert and (all(have) or not any(have)):
        return None                                   # 넣기: 이미 다 있음 / 되돌리기: 하나도 없음
    if any(have) and not all(have):
        raise PlanError("partly-added")
    before, after = ("detail_after", "detail_before") if revert else ("detail_before", "detail_after")
    for cut in entry.get("cut") or []:
        i = _host_index(out, cut, before)
        out[i]["detail"] = cut[after]
    if revert:
        for a in entry["add"]:
            hits = [i for i, o in enumerate(out) if str(o.get("number")) == str(a["number"])
                    and _norm(o.get("deficiency")) == _norm(a["deficiency"]) and _norm(o.get("detail")) == _norm(a.get("detail"))]
            if len(hits) != 1:
                raise PlanError(f"added-row-changed:{a['number']}")
            out.pop(hits[0])
        return out
    for a in entry["add"]:
        out.insert(_insert_at(out, int(a["number"])),
                   {"number": str(a["number"]), "deficiency": a["deficiency"], "detail": a.get("detail") or ""})
    import collect_fda_483 as c
    dropped = {_norm(x) for x in entry.get("dropped") or []}
    # 버리는 토막에 개인 이름이 있으면 공개 저장소에 글을 적지 않고 `dropped_md5`(공백 정리한 토막의 md5)로 적는다.
    hidden = set(entry.get("dropped_md5") or [])
    lost = [x for x in c.lost_483_text(observations, out) if c._is_lost_prose(x) and _norm(x) not in dropped
            and hashlib.md5(_norm(x).encode("utf-8")).hexdigest() not in hidden]
    if lost:
        raise PlanError(f"text-lost:{lost[0][:60]}")
    return out


def extraction_problem(row: dict[str, Any], old_raw: dict[str, Any], new_raw: dict[str, Any],
                       entry: dict[str, Any]) -> str:
    import findings_extractors as fe
    import raw_versioning as rv

    def ids(raw: dict[str, Any]) -> dict[str, str]:
        text, sha = rv.canonical_raw(raw)
        return {str(f["finding_id"]): _norm(f.get("finding_text"))
                for f in fe.findings_from_raw_signal({**row, "raw_json": text, "raw_sha256": sha})}
    old, new = ids(old_raw), ids(new_raw)
    lost = {old[k] for k in set(old) - set(new)} - {_norm(x) for x in entry.get("retired") or []}
    if lost:
        return f"finding-lost:{sorted(lost)[0][:40]}"
    want = {str(a["finding_id"]): _norm(a["deficiency"]) for a in entry["add"]}
    got = {k: v for k, v in new.items() if k not in old}
    return "" if got == want else f"extractor-mismatch:{len(got)}/{len(want)}"


def run(entries: list[dict[str, Any]], rows: list[dict[str, Any]], *, revert: bool = False,
        replacer: Callable[..., dict[str, Any]] | None = None,
        insert_findings: Callable[[dict[str, Any], dict[str, Any]], int] | None = None) -> Report:
    """replacer 가 없으면 미리보기. insert_findings(옛 행, 새 행) → 넣은 지적 수."""
    rep = Report(mode=("revert-" if revert else "") + ("apply" if replacer else "dry-run"), documents=len(entries))
    by_doc = {str(r.get("document_id") or ""): r for r in rows}
    for entry in entries:
        doc = entry["document_id"]
        line: dict[str, Any] = {"document_id": doc, "add": [str(a["number"]) for a in entry["add"]],
                                "cut": [str(x["number"]) for x in entry.get("cut") or []], "result": ""}
        rep.rows.append(line)
        row = by_doc.get(doc)
        raw = _loads(row.get("raw_json")) if row else {}
        try:
            if not raw:
                raise PlanError("not-found")
            new_obs = plan(raw.get(OBS_KEY) or [], entry, revert=revert)
            if new_obs is None:
                # 원문은 끝났는데 지적 넣기가 끊긴 재실행 — 빠진 지적만 마저 넣는다
                line["result"] = "unchanged"
                rep.unchanged += 1
                if replacer and insert_findings and not revert:
                    old = {**row, "raw_json": json.dumps({**raw, OBS_KEY: plan(raw[OBS_KEY], entry, revert=True)},
                                                         ensure_ascii=False)}
                    try:
                        rep.findings_inserted += insert_findings(old, row)
                    except Exception as exc:  # noqa: BLE001 — 아래 첫 적용과 같다: 한 문서가 전체를 멈추지 않는다
                        rep.errors.append(f"{doc}: {type(exc).__name__}:{str(exc)[:80]}")
                continue
            new_raw = {**raw, OBS_KEY: new_obs}
            problem = "" if revert else extraction_problem(row, raw, new_raw, entry)
            if problem:
                raise PlanError(problem)
        except PlanError as exc:
            line["result"] = f"skip:{exc}"
            rep.skipped += 1
            continue
        rep.planned += 1
        rep.added += len(entry["add"])
        rep.cut += len(line["cut"])
        line["result"] = "planned"
        if replacer is None:
            continue
        try:
            res = replacer(row, new_raw, change_kind="repair", changed_by=CHANGED_BY,
                           diff_summary={"revert": revert, "add": line["add"], "cut": line["cut"]})
            line["result"] = "applied"
            rep.applied += 1
            if insert_findings and not revert:
                new_row = {**row, "raw_json": res["new_raw_json"], "raw_sha256": res["new_raw_sha256"]}
                rep.findings_inserted += insert_findings(row, new_row)
        except Exception as exc:  # noqa: BLE001 — 건별 실패는 적고 넘긴다. 다시 돌리면 이어진다
            rep.errors.append(f"{doc}: {type(exc).__name__}:{str(exc)[:80]}")
    return rep


def insert_added(base_url: str, service_key: str, entries: list[dict[str, Any]], old: dict[str, Any],
                 new: dict[str, Any], *, changed_by: str = "", followup: Callable[..., Any] | None = None,
                 get_rows: Callable[..., list[dict[str, Any]] | None] | None = None) -> int:
    """입력의 `add` 에 적은 지적만 넣는다(2027-01-02).

    · 그 문서의 다른 새 글은 넣지 않는다 — 전에 적재되지 않은 깨진 관찰이 함께 들어온 일이 있다(fda483-179134).
    · 숨김(`scope_status='fragment'`) 옛 행은 짝에서 뺀다 — 새 글의 앞머리와 같으면 '고칠 글'로 짝지어져 새 지적이
      안 생긴다(fda483-106519·85451). 옛 행은 건드리지 않는다.
    """
    import raw_body_followup as rbf

    rows_of = get_rows or rbf._default_get_rows

    def visible(*args: Any, **kwargs: Any) -> list[dict[str, Any]] | None:
        got = rows_of(*args, **kwargs)
        return None if got is None else [r for r in got if r.get("scope_status") != "fragment"]

    ids = {str(a["finding_id"]) for e in entries if e["document_id"] == str(new.get("document_id") or "")
           for a in e["add"]}
    if not ids:
        raise RuntimeError("add list empty for document")
    summary, _plan = (followup or rbf.followup)(base_url, service_key, [(old, new)], dry_run=False,
                                                changed_by=changed_by, insert_ids=ids, get_rows=visible)
    if summary["errors"] or summary["write_errors"]:
        raise RuntimeError(f"findings {summary['errors'][:1]}")
    return int(summary["inserted"])


def markdown(rep: Report) -> str:
    out = [f"### 483 빠진 관찰 넣기 — {rep.mode}", "",
           f"문서 {rep.documents} · 바꿀 문서 {rep.planned} · 관찰 {rep.added} · 앞 관찰 {rep.cut} · 이미 끝남 {rep.unchanged} · "
           f"건너뜀 {rep.skipped} · 적용 {rep.applied} · 새 지적 {rep.findings_inserted}", "",
           "| 문서 | 넣는 관찰 | 떼어 내는 앞 관찰 | 결과 |", "|---|---|---|---|"]
    out += [f"| {r['document_id']} | {', '.join(r['add'])} | {', '.join(r['cut']) or '-'} | {r['result']} |" for r in rep.rows]
    if rep.errors:
        out += ["", "오류", *[f"- {e}" for e in rep.errors]]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--input", required=True)
    ap.add_argument("--doc-ids", default="", help="이 문서만(쉼표·공백)")
    ap.add_argument("--revert", action="store_true", help="넣은 것을 되돌린다")
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(기본 미리보기)")
    ap.add_argument("--report", default="")
    ap.add_argument("--markdown", default="")
    args = ap.parse_args(argv)
    try:
        entries = load_input(args.input)
    except (OSError, ValueError) as exc:
        print(f"입력 오류: {exc}", file=sys.stderr)
        return 2
    wanted = {x for x in re.split(r"[,\s]+", args.doc_ids) if x}
    if wanted - {e["document_id"] for e in entries}:
        print("--doc-ids 에 입력에 없는 문서가 있다", file=sys.stderr)
        return 2
    entries = [e for e in entries if not wanted or e["document_id"] in wanted]
    base = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or ""
    if not base.startswith("https://") or not key:
        print("SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY 필요", file=sys.stderr)
        return 2
    import findings_supabase_backfill as fsb
    from grm_common import SOURCE_FDA_483
    rows: list[dict[str, Any]] = []
    ids = [e["document_id"] for e in entries]
    for i in range(0, len(ids), 40):
        rows += fsb._fetch_all_pages(base, key, "raw_signals", select="*", page_size=40, order="raw_signal_id.asc",
                                     extra_params={"source": f"eq.{SOURCE_FDA_483}",
                                                   "document_id": "in.(" + ",".join(ids[i:i + 40]) + ")"})
    replacer = insert = None
    if args.apply:
        from functools import partial

        import raw_versioning as rv
        replacer = partial(rv.replace_raw, base, key)
        insert = partial(insert_added, base, key, entries, changed_by=rv.run_label(CHANGED_BY))
    rep = run(entries, rows, revert=args.revert, replacer=replacer, insert_findings=insert)
    if args.report:
        Path(args.report).write_text(json.dumps(asdict(rep), ensure_ascii=False, indent=1), encoding="utf-8")
    md = markdown(rep)
    if args.markdown:
        Path(args.markdown).write_text(md, encoding="utf-8")
    print(md)
    return 1 if rep.errors or rep.skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
