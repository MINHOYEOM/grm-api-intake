#!/usr/bin/env python3
"""[식약처 처분 이름 줄 숨기기 2026-12-29] 위반 내용 자리에 처분 이름('처분명: …')이 실린 행정처분 줄을 숨긴다. 기본은 미리보기(쓰기 0).

12-08~12-20 수집분은 위반내용이 빈 채 들어와 추출기가 본문 첫 줄(처분 이름)을 지적으로 냈다. 뒤에 위반내용이 채워지며
올바른 지적이 같은 문서에 따로 들어갔으므로 새로 넣을 글은 없다. `docs/specs/mfds_admin_name_hide_1229.json` 의 줄만 다룬다.

문서마다 쓰기 전에 확인한다(하나라도 아니면 건너뛰고 사유를 적는다):
  · 숨길 줄의 글·국문이 표와 같다(md5) · 숨긴 뒤에도 그 문서의 위반 내용이 공개로 남는다 — 표의 옳은 줄이거나, 그 줄을
    backfill_mfds_row_split 이 나눈 새 줄 전부
숨기기는 166 의 grm_findings_supersede(지우지 않음), `--mode rollback` 은 다시 보인다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import backfill_mfds_row_split as split

SPEC_PATH = Path(__file__).resolve().parent / "docs" / "specs" / "mfds_admin_name_hide_1229.json"
SPEC_SCHEMA = "grm-mfds-admin-name-hide/v1"
REASON = "mfds_admin_name_hide_1229"


def load_spec(path: Path = SPEC_PATH) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != SPEC_SCHEMA:
        raise ValueError(f"{path.name}: schema_version")
    return data["documents"]


def remaining(entry: dict[str, Any], have: dict[str, dict[str, Any]], pieces: dict[str, list[str]]) -> list[str]:
    """숨긴 뒤 공개로 남는 위반 내용 줄. 없으면 빈 목록."""
    if split.is_public(have.get(entry["keep_id"])):
        return [entry["keep_id"]]
    new = pieces.get(entry["keep_id"]) or []
    return new if new and all(split.is_public(have.get(i)) for i in new) else []


def check(entry: dict[str, Any], have: dict[str, dict[str, Any]], keep: list[str]) -> list[str]:
    row = have.get(entry["finding_id"])
    if row is None:
        return ["숨길 줄이 없음"]
    why = []
    if row.get("document_id") != entry["document_id"]:
        why.append("문서가 다름")
    if (split.md5(row.get("finding_text")), split.md5(row.get("finding_text_ko"))) != (
            entry["finding_text_md5"], entry["finding_text_ko_md5"]):
        why.append("글이 표를 만든 뒤 바뀜")
    if not split.is_public(row):
        why.append(f"공개 상태가 아님({row.get('scope_status')}·{row.get('review_status')})")
    if not keep:
        why.append("위반 내용 줄이 공개돼 있지 않음 — 숨기면 문서가 빈다")
    return why


def run(spec: list[dict[str, Any]], store: Any, *, mode: str, pieces: dict[str, list[str]],
        doc_ids: "set[str] | None" = None) -> dict[str, Any]:
    """mode: preview | apply | rollback. store = findings·supersede·unsupersede. pieces = 나눈 옛 줄 → 새 줄 번호."""
    report: dict[str, Any] = {"mode": mode, "documents": 0, "planned": 0, "written": 0, "done": 0, "blocked": 0,
                              "failed": 0, "items": []}
    for entry in spec:
        if doc_ids and entry["document_id"] not in doc_ids:
            continue
        report["documents"] += 1
        item: dict[str, Any] = {"document_id": entry["document_id"], "finding_id": entry["finding_id"]}
        report["items"].append(item)
        have = {f["finding_id"]: f for f in store.findings(entry["raw_signal_id"])}
        scope = (have.get(entry["finding_id"]) or {}).get("scope_status")
        if scope == ("ok" if mode == "rollback" else "superseded"):
            item["outcome"] = "이미 됨"
            report["done"] += 1
            continue
        keep = remaining(entry, have, pieces)
        why = ([] if scope == "superseded" else [f"이 도구가 숨긴 줄이 아님({scope})"]) if mode == "rollback" \
            else check(entry, have, keep)
        if why:
            item.update(outcome="막음", why=why)
            report["blocked"] += 1
            continue
        report["planned"] += 1
        if mode == "preview":
            item["outcome"] = "숨길 예정"
            continue
        try:
            if mode == "apply":
                store.supersede([{"finding_id": entry["finding_id"], "raw_signal_id": entry["raw_signal_id"],
                                  "superseded_by": keep, "reason": REASON}])
            else:
                store.unsupersede([entry["finding_id"]])
            now = {f["finding_id"]: f.get("scope_status") for f in store.findings(entry["raw_signal_id"])}
            if now.get(entry["finding_id"]) != ("ok" if mode == "rollback" else "superseded"):
                raise RuntimeError(f"다시 읽은 상태가 다름: {now.get(entry['finding_id'])}")
        except Exception as exc:  # noqa: BLE001 — 문서별 격리. 다음 문서로 가되 실패로 끝낸다
            item.update(outcome="실패", why=[f"{type(exc).__name__}: {exc}"])
            report["failed"] += 1
            continue
        item["outcome"] = "숨김" if mode == "apply" else "되돌림"
        report["written"] += 1
    return report


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="위반 내용 자리에 처분 이름이 실린 행정처분 줄 숨기기(기본 미리보기).")
    p.add_argument("--mode", choices=("preview", "apply", "rollback"), default="preview")
    p.add_argument("--doc-ids", default="", help="선택: 문서 id 목록(쉼표). 비우면 표 전부.")
    p.add_argument("--report-path", help="JSON 결과를 이 경로에도 쓴다.")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    args = p.parse_args(argv)
    spec = load_spec()
    ids = {x.strip() for x in args.doc_ids.split(",") if x.strip()}
    unknown = ids - {e["document_id"] for e in spec}
    if unknown:
        print(f"backfill_mfds_admin_name_hide: 표에 없는 문서 — {sorted(unknown)}", file=sys.stderr)
        return 2
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    base = normalize_supabase_url(creds[0]) if creds else None
    if not creds or not base:
        print("backfill_mfds_admin_name_hide: Supabase 자격 증명 필요", file=sys.stderr)
        return 2
    report = run(spec, split.Store(base, creds[1]), mode=args.mode, doc_ids=ids or None, pieces=split_pieces())
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    print(payload)
    if args.report_path:
        Path(args.report_path).write_text(payload + "\n", encoding="utf-8")
    return 1 if report["failed"] or (report["blocked"] and args.mode != "preview") else 0


def split_pieces() -> dict[str, list[str]]:
    return {e["finding_id"]: [p["finding_id"] for p in e["pieces"]] for e in split.load_spec()}


if __name__ == "__main__":
    raise SystemExit(main())
