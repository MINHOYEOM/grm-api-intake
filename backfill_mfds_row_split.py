#!/usr/bin/env python3
"""[식약처 글 나누기 2026-12-28] 여러 지적이 한 줄에 뭉친 식약처 실사·행정처분을 지적별 줄로 바꾼다. 기본은 미리보기(쓰기 0).

나눌 자리·분류·국문은 원문 표와 처분 글을 읽고 정한 `docs/specs/mfds_row_split_1228.json` 만 쓴다(짐작으로 끊지 않는다).

문서 하나씩 끝낸다: 새 줄 넣기 → **새 줄이 모두 공개됐는지 다시 읽기** → 166 의 `grm_findings_supersede` 로 옛 줄 숨기기
→ 다시 읽어 확인. 지우는 행은 없다. 새 줄이 하나라도 공개되지 않으면 옛 줄을 그대로 두고, 이번에 넣은 새 줄을 숨긴다.
`--mode rollback` 은 옛 줄을 다시 보이고 새 줄을 숨긴다.

문서마다 쓰기 전에 확인한다(하나라도 아니면 그 문서는 건너뛰고 사유를 적는다):
  · 옛 글·국문이 표를 만들 때와 같다(md5) · 새 줄 번호가 표에 적힌 번호와 같다 · 원문에서 사라지는 글자 0
  · 공개일이 관심 업체 알림 창(21일)보다 오래됐다 — 새 줄이 메일로 나가지 않는다
  · 표에 없는 지적 행이 그 문서에 없다(처분명만 든 행처럼 알고 있는 행은 표의 siblings 에 적는다)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import grm_findings as gf
from backfill_ncr_split import SupabaseStore, lost_letters
from watchlist_notify_service import PUBLISHED_WINDOW_DAYS

SPEC_PATH = Path(__file__).resolve().parent / "docs" / "specs" / "mfds_row_split_1228.json"
SPEC_SCHEMA = "grm-mfds-row-split/v1"
REASON = "mfds_row_split_1228"
ROLLBACK_REASON = "mfds_row_split_1228_rollback"
# 표에서 온 실사 행과 같은 값(findings_extractors._from_mfds_gmp_table). 처분은 옛 행 값을 잇는다.
_TABLE_ROW = {"gmp-inspection": ("A", 0.90)}
# 같은 문서라 새 줄이 옛 행에서 그대로 물려받는 칸.
_INHERIT = ("source", "agency", "document_type", "document_id", "published_date", "inspection_date", "firm_name",
            "site_name", "site_country", "product_family", "modality", "finding_language", "evidence_url",
            "extraction_method", "review_status", "translation_method")


def md5(text: Any) -> str:
    return hashlib.md5(str(text or "").encode("utf-8")).hexdigest()


def load_spec(path: Path = SPEC_PATH) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != SPEC_SCHEMA:
        raise ValueError(f"{path.name}: schema_version")
    return data["documents"]


def build_rows(entry: dict[str, Any], old: dict[str, Any]) -> list[dict[str, Any]]:
    level, confidence = _TABLE_ROW.get(str(old.get("document_type")), (old.get("evidence_level"), old.get("confidence")))
    rows = []
    for p in entry["pieces"]:
        row = gf.finding_from_raw_signal(
            old, finding_text=p["text"], ordinal=p["no"], category_code=p["category_code"], evidence_level=level,
            evidence_url=str(old.get("evidence_url") or ""), mfds_refs=p["mfds_refs"], confidence=float(confidence or 0),
            finding_text_ko=p["text_ko"])
        row.update({k: old[k] for k in _INHERIT if old.get(k) is not None})
        row["translation_method"] = row.get("translation_method") or "llm_assisted"    # 옛 줄에 국문이 아직 없던 글
        rows.append(row)
    return rows


def hidden_by_hand(entry: dict[str, Any], have: dict[str, dict[str, Any]]) -> list[str]:
    """이 도구가 아니라 사람·다른 작업이 숨긴 줄(not_finding 등). 나누면 새 줄로, 되돌리면 옛 줄로 숨긴 글이 되살아난다."""
    why = []
    for name, ids in (("옛 줄", _old_ids(entry)),
                      ("새 줄", [p["finding_id"] for p in entry["pieces"]])):
        for i in ids:
            row = have.get(i)
            if row and (row.get("scope_status") not in ("ok", "superseded") or row.get("review_status") != "accepted"):
                why.append(f"따로 숨긴 {name}: {i}({row.get('scope_status')}·{row.get('review_status')})")
    return why


def window_reasons(row: dict[str, Any], today: date) -> list[str]:
    """새 줄이 관심 업체 알림 메일로 나갈 수 있으면 사유."""
    try:
        age = (today - date.fromisoformat(str(row.get("published_date") or "")[:10])).days
    except ValueError:
        return ["공개일 없음"]
    return [f"공개 {age}일 — 관심 업체 알림 창 안"] if age <= PUBLISHED_WINDOW_DAYS else []


def check(entry: dict[str, Any], have: dict[str, dict[str, Any]], today: date) -> list[str]:
    old = have.get(entry["finding_id"])
    if old is None:
        return ["옛 지적 행 없음"]
    why = []
    if md5(old.get("finding_text")) != entry["finding_text_md5"]:
        why.append("지적 글이 표를 만든 뒤 바뀜")
    # None = 표를 만들 때 국문이 아직 없던 줄. 그 뒤 매일 번역이 채워도 옛 줄은 숨길 줄이라 보지 않는다.
    if entry["finding_text_ko_md5"] is not None and md5(old.get("finding_text_ko")) != entry["finding_text_ko_md5"]:
        why.append("국문이 표를 만든 뒤 바뀜")
    if old.get("raw_signal_id") != entry["raw_signal_id"] or old.get("document_id") != entry["document_id"]:
        why.append("문서가 다름")
    if old.get("review_status") != "accepted":
        why.append(f"검토 상태 {old.get('review_status')}")
    if old.get("scope_status") != "ok":
        why.append(f"옛 줄이 공개 상태가 아님({old.get('scope_status')})")
    why += hidden_by_hand(entry, have)
    lost = lost_letters(str(old.get("finding_text") or ""), [p["text"] for p in entry["pieces"]] + entry["rest"])
    if lost:
        why.append(f"사라지는 글자 {lost}")
    ids = [p["finding_id"] for p in entry["pieces"]]
    missing = [i for i in _old_ids(entry) if i not in have]
    if missing:
        why.append("함께 숨길 줄이 없음: " + ", ".join(missing))
    strangers = sorted(set(have) - set(ids) - set(_old_ids(entry)) - set(entry.get("siblings") or []))
    if strangers:
        why.append("예상하지 않은 지적 행: " + ", ".join(strangers))
    rows = build_rows(entry, old)
    if len(set(ids)) != len(ids) or [r["finding_id"] for r in rows] != ids:
        why.append("새 줄 번호가 표와 다름")
    why += sorted({e for r in rows for e in gf.validate_finding(r)})
    return why + window_reasons(old, today)


def is_public(row: "dict[str, Any] | None") -> bool:
    """034 공개 조건과 같다."""
    return bool(row) and row.get("scope_status") == "ok" and row.get("review_status") != "rejected" and (
        bool(row.get("finding_text_ko")) or row.get("finding_language") == "KO")


def _apply(entry: dict[str, Any], rows: list[dict[str, Any]], have: dict[str, dict[str, Any]], store: Any) -> None:
    rid, ids = entry["raw_signal_id"], [r["finding_id"] for r in rows]
    store.insert([r for r in rows if r["finding_id"] not in have])
    hidden = [i for i in ids if (have.get(i) or {}).get("scope_status") == "superseded"]
    if hidden:
        store.unsupersede(hidden)
    after = {f["finding_id"]: f for f in store.findings(rid)}
    bad = [r["finding_id"] for r in rows if not is_public(after.get(r["finding_id"]))
           or any(after[r["finding_id"]].get(k) != r[k] for k in ("finding_text", "finding_text_ko", "category_code"))]
    if bad:
        # 옛 줄은 아직 그대로 보인다. 절반만 들어간 새 줄이 나란히 보이지 않게 숨긴다.
        _hide_new(entry, after, store)
        raise RuntimeError(f"새 줄 {len(bad)}개가 공개되지 않아 옛 줄을 그대로 둠: {bad[:3]}")
    try:
        store.supersede([{"finding_id": i, "raw_signal_id": rid, "superseded_by": ids, "reason": REASON}
                         for i in _old_ids(entry) if (after.get(i) or {}).get("scope_status") == "ok"])
    except Exception:
        _hide_new(entry, after, store)
        raise


def _old_ids(entry: dict[str, Any]) -> list[str]:
    """나눈 뒤 숨길 옛 줄. also_hide = 같은 처분 글이 두 번 공개된 겹친 줄."""
    return [entry["finding_id"], *(entry.get("also_hide") or [])]


def _hide_new(entry: dict[str, Any], now: dict[str, dict[str, Any]], store: Any) -> None:
    store.supersede([{"finding_id": p["finding_id"], "raw_signal_id": entry["raw_signal_id"],
                      "superseded_by": [entry["finding_id"]], "reason": ROLLBACK_REASON}
                     for p in entry["pieces"] if (now.get(p["finding_id"]) or {}).get("scope_status") == "ok"])


def run(spec: list[dict[str, Any]], store: Any, *, mode: str, today: date,
        doc_ids: "set[str] | None" = None) -> dict[str, Any]:
    """mode: preview | apply | rollback. store = findings·insert·supersede·unsupersede."""
    report: dict[str, Any] = {"mode": mode, "documents": 0, "new_rows": 0, "hidden_rows": 0, "written": 0, "done": 0,
                              "blocked": 0, "failed": 0, "items": []}
    for entry in spec:
        if doc_ids and entry["document_id"] not in doc_ids:
            continue
        report["documents"] += 1
        item: dict[str, Any] = {"document_id": entry["document_id"], "rows": len(entry["pieces"])}
        report["items"].append(item)
        have = {f["finding_id"]: f for f in store.findings(entry["raw_signal_id"])}
        old, ids = have.get(entry["finding_id"]) or {}, [p["finding_id"] for p in entry["pieces"]]
        olds = _old_ids(entry)
        shown = [i for i in ids if (have.get(i) or {}).get("scope_status") == "ok"]
        split_now = all((have.get(i) or {}).get("scope_status") == "superseded" for i in olds) and len(shown) == len(ids)
        whole_now = all((have.get(i) or {}).get("scope_status") == "ok" for i in olds) and not shown
        if (mode == "rollback" and whole_now) or (mode != "rollback" and split_now):
            item["outcome"] = "이미 됨"
            report["done"] += 1
            continue
        # 되돌리기는 옛 줄을 다시 보이는 일이라 글이 바뀌었는지·알림 창을 따지지 않는다.
        if mode == "rollback":
            why = hidden_by_hand(entry, have) if old else ["옛 지적 행 없음"]
        else:
            why = check(entry, have, today)
        if why:
            item.update(outcome="막음", why=why)
            report["blocked"] += 1
            continue
        report["new_rows"] += len(ids)
        report["hidden_rows"] += len(olds)
        if mode == "preview":
            item["outcome"] = "나눌 예정"
            continue
        try:
            if mode == "apply":
                _apply(entry, build_rows(entry, old), have, store)
                want = {**{i: "ok" for i in ids}, **{i: "superseded" for i in olds}}
            else:
                back = [i for i in olds if (have.get(i) or {}).get("scope_status") == "superseded"]
                if back:
                    store.unsupersede(back)
                _hide_new(entry, have, store)
                want = {**{i: "superseded" for i in ids if i in have}, **{i: "ok" for i in olds}}
            after = {f["finding_id"]: f for f in store.findings(entry["raw_signal_id"])}
            wrong = [i for i, s in want.items() if (after.get(i) or {}).get("scope_status") != s]
            if wrong:
                raise RuntimeError(f"다시 읽은 상태가 다름: {wrong[:3]}")
        except Exception as exc:  # noqa: BLE001 — 문서별 격리. 다음 문서로 가되 실패로 끝낸다
            item.update(outcome="실패", why=[f"{type(exc).__name__}: {exc}"])
            report["failed"] += 1
            continue
        item["outcome"] = "나눔" if mode == "apply" else "되돌림"
        report["written"] += 1
    return report


class Store(SupabaseStore):
    def supersede(self, items: list[dict[str, Any]]) -> None:
        if not items:
            return
        got = self._rpc("grm_findings_supersede", {"p_items": items, "p_changed_by": "backfill_mfds_row_split"})
        if got.get("superseded") != len(items):
            raise RuntimeError(f"숨기기 건너뜀: {[s.get('why') for s in got.get('skipped') or []][:3]}")


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="식약처 실사·행정처분의 뭉친 글을 지적별 줄로(기본 미리보기).")
    p.add_argument("--mode", choices=("preview", "apply", "rollback"), default="preview")
    p.add_argument("--doc-ids", default="", help="선택: 문서 id 목록(쉼표). 비우면 표 전부.")
    p.add_argument("--report-path", help="JSON 결과를 이 경로에도 쓴다.")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    args = p.parse_args(argv)
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    base = normalize_supabase_url(creds[0]) if creds else None
    if not creds or not base:
        print("backfill_mfds_row_split: Supabase 자격 증명 필요", file=sys.stderr)
        return 2
    spec = load_spec()
    ids = {x.strip() for x in args.doc_ids.split(",") if x.strip()}
    unknown = ids - {e["document_id"] for e in spec}
    if unknown:
        print(f"backfill_mfds_row_split: 표에 없는 문서 — {sorted(unknown)}", file=sys.stderr)
        return 2
    report = run(spec, Store(base, creds[1]), mode=args.mode, today=date.today(), doc_ids=ids or None)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    print(payload)
    if args.report_path:
        Path(args.report_path).write_text(payload + "\n", encoding="utf-8")
    return 1 if report["failed"] or (report["blocked"] and args.mode != "preview") else 0


if __name__ == "__main__":
    raise SystemExit(main())
