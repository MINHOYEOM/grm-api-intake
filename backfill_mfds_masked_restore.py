#!/usr/bin/env python3
"""[식약처 가린 글 되살리기 2026-12-28] 가린 글이 섞여 통째로 숨긴 실사 지적에서 **가려지지 않은 지적만** 새 줄로 넣는다.

숨긴 옛 줄(scope_status=not_finding)은 그대로 숨겨 둔다 — 이 도구는 옛 줄을 다시 보이지 않는다.
넣을 글은 원본 PDF 에서 막대 밖에 보이는 글만 옮긴 `docs/specs/mfds_masked_restore_1228.json` 만 쓴다. 기본은 미리보기(쓰기 0).

문서마다 쓰기 전에 확인한다(하나라도 아니면 건너뛰고 사유를 적는다):
  · 그 문서에서 숨긴 옛 줄이 **지금도 모두 숨겨져 있다** — 하나라도 공개면 가린 글이 나란히 보인다
  · 새 줄 번호가 표와 같다 · 공개일이 관심 업체 알림 창(21일)보다 오래됐다 · 표에 없는 행이 그 문서에 없다
  · 새 줄을 사람이 따로 숨기지 않았다(이 도구의 되돌리기로 숨긴 것만 다시 보인다)
`--mode rollback` 은 새 줄을 숨긴다(183 grm_findings_exclude). 지우는 행은 없다.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import backfill_mfds_row_split as split
import grm_findings as gf
from backfill_ncr_split import SupabaseStore

SPEC_PATH = Path(__file__).resolve().parent / "docs" / "specs" / "mfds_masked_restore_1228.json"
SPEC_SCHEMA = "grm-mfds-masked-restore/v1"
ROLLBACK_REASON = "mfds_masked_restore_1228_rollback"


def load_spec(path: Path = SPEC_PATH) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != SPEC_SCHEMA:
        raise ValueError(f"{path.name}: schema_version")
    return data["documents"]


def build_rows(entry: dict[str, Any], have: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """업체·날짜·주소 칸은 같은 자리의 숨긴 옛 줄(piece.from)에서 잇는다. 글은 표의 것만 쓴다."""
    return [split.build_rows({**entry, "pieces": [p]}, have[p["from"]])[0] for p in entry["pieces"]]


def check(entry: dict[str, Any], have: dict[str, dict[str, Any]], today: date, rolled_back: set[str]) -> list[str]:
    why = [f"옛 줄이 숨겨져 있지 않음: {i}({(have.get(i) or {}).get('scope_status')})"
           for i in entry["hidden"] if (have.get(i) or {}).get("scope_status") != "not_finding"]
    ids = [p["finding_id"] for p in entry["pieces"]]
    for i in ids:
        row = have.get(i)
        if row and not split.is_public(row) and i not in rolled_back:
            why.append(f"따로 숨긴 새 줄: {i}({row.get('scope_status')}·{row.get('review_status')})")
    strangers = sorted(set(have) - set(ids) - set(entry["hidden"]) - set(entry.get("siblings") or []))
    if strangers:
        why.append("예상하지 않은 지적 행: " + ", ".join(strangers))
    if why:
        return why
    rows = build_rows(entry, have)
    if any(r["raw_signal_id"] != entry["raw_signal_id"] or r["document_id"] != entry["document_id"] for r in rows):
        why.append("문서가 다름")
    if len(set(ids)) != len(ids) or [r["finding_id"] for r in rows] != ids:
        why.append("새 줄 번호가 표와 다름")
    why += sorted({e for r in rows for e in gf.validate_finding(r)})
    return why + split.window_reasons(rows[0], today)


def run(spec: list[dict[str, Any]], store: Any, *, mode: str, today: date) -> dict[str, Any]:
    """mode: preview | apply | rollback. store = findings·insert·exclude·unexclude·excluded_by."""
    report: dict[str, Any] = {"mode": mode, "documents": len(spec), "new_rows": 0, "written": 0, "done": 0,
                              "blocked": 0, "failed": 0, "items": []}
    for entry in spec:
        rid, ids = entry["raw_signal_id"], [p["finding_id"] for p in entry["pieces"]]
        item: dict[str, Any] = {"document_id": entry["document_id"], "rows": len(ids)}
        report["items"].append(item)
        have = {f["finding_id"]: f for f in store.findings(rid)}
        shown = [i for i in ids if split.is_public(have.get(i))]
        still = all((have.get(i) or {}).get("scope_status") == "not_finding" for i in entry["hidden"])
        if (mode == "rollback" and not shown) or (mode != "rollback" and still and len(shown) == len(ids)):
            item["outcome"] = "이미 됨"
            report["done"] += 1
            continue
        rolled_back = store.excluded_by(rid, ROLLBACK_REASON)
        why = [] if mode == "rollback" else check(entry, have, today, rolled_back)
        if why:
            item.update(outcome="막음", why=why)
            report["blocked"] += 1
            continue
        report["new_rows"] += len(ids)
        if mode == "preview":
            item["outcome"] = "넣을 예정"
            continue
        try:
            if mode == "apply":
                rows = build_rows(entry, have)
                store.insert([r for r in rows if r["finding_id"] not in have])
                back = [i for i in ids if i in have and i not in shown]
                if back:
                    store.unexclude(back)
            else:
                store.exclude([{"finding_id": i, "reason": ROLLBACK_REASON, "expected_raw_signal_id": rid,
                                "allow_last_public_row": True} for i in shown])
            after = {f["finding_id"]: f for f in store.findings(rid)}
            wrong = [i for i in ids if split.is_public(after.get(i)) != (mode == "apply")]
            if mode == "apply":
                wrong += [r["finding_id"] for r in rows if any(
                    (after.get(r["finding_id"]) or {}).get(k) != r[k] for k in ("finding_text", "finding_text_ko", "category_code"))]
            wrong += [i for i in entry["hidden"] if (after.get(i) or {}).get("scope_status") != "not_finding"]
            if wrong:
                raise RuntimeError(f"다시 읽은 상태가 다름: {wrong[:3]}")
        except Exception as exc:  # noqa: BLE001 — 문서별 격리. 다음 문서로 가되 실패로 끝낸다
            item.update(outcome="실패", why=[f"{type(exc).__name__}: {exc}"])
            report["failed"] += 1
            continue
        item["outcome"] = "넣음" if mode == "apply" else "되돌림"
        report["written"] += 1
    return report


class Store(SupabaseStore):
    def excluded_by(self, rid: str, reason: str) -> set[str]:
        rows = self._get("findings_exclusions", {"raw_signal_id": f"eq.{rid}", "reason": f"eq.{reason}"})
        return {r["finding_id"] for r in rows}

    def exclude(self, items: list[dict[str, Any]]) -> None:
        got = self._rpc("grm_findings_exclude", {"p_items": items, "p_changed_by": "backfill_mfds_masked_restore"})
        if got.get("excluded") != len(items):
            raise RuntimeError(f"숨기기 건너뜀: {[s.get('why') for s in got.get('skipped') or []][:3]}")

    def unexclude(self, ids: list[str]) -> None:
        self._rpc("grm_findings_unexclude", {"p_finding_ids": ids})


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="가린 글이 섞여 숨긴 식약처 실사 지적에서 보이는 지적만 새 줄로(기본 미리보기).")
    p.add_argument("--mode", choices=("preview", "apply", "rollback"), default="preview")
    p.add_argument("--report-path", help="JSON 결과를 이 경로에도 쓴다.")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    args = p.parse_args(argv)
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    base = normalize_supabase_url(creds[0]) if creds else None
    if not creds or not base:
        print("backfill_mfds_masked_restore: Supabase 자격 증명 필요", file=sys.stderr)
        return 2
    report = run(load_spec(), Store(base, creds[1]), mode=args.mode, today=date.today())
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    print(payload)
    if args.report_path:
        Path(args.report_path).write_text(payload + "\n", encoding="utf-8")
    return 1 if report["failed"] or (report["blocked"] and args.mode != "preview") else 0


if __name__ == "__main__":
    raise SystemExit(main())
