#!/usr/bin/env python3
"""[부적합 문서 나누기 2026-12-25] EU·MHRA 문서에 한 줄로 담긴 지적을 결함별 줄로 바꾼다. 기본은 미리보기(쓰기 0).

나눌 자리·분류·번역은 사람이 원문을 읽고 정한 `docs/specs/ncr_split_1225.json` 만 쓴다(짐작으로 끊지 않는다).

옛 행은 **지우지 않는다**. 새 줄을 넣은 뒤 166 의 `grm_findings_supersede` 로 숨기고 기록을 남긴다. `--rollback` 은 옛 행을
다시 보이게 하고 새 줄을 같은 방법으로 숨긴다 — 되돌릴 때도 지우는 행은 없다.

문서마다 쓰기 전에 확인한다(하나라도 아니면 그 문서는 건너뛰고 사유를 적는다):
  · 저장된 원문·지적 글·번역이 표를 만들 때와 같은 글이다(md5) — 그 뒤 번역이 고쳐졌으면 멈춘다
  · 사라지는 글 0 — 옛 글과 옛 번역의 모든 글자가 새 줄들과 나머지(rest)에 있다
  · 공개일이 관심 업체 알림 창(21일)보다 오래됐다 — 새 줄이 메일로 나가지 않는다
기관 조치·추가 정보(rest)는 줄마다 되풀이하지 않고 문서 화면이 한 번 보인다. 그래서 `--apply` 는 화면 자료
(web/data/ncr_doc_notes.json)에 그 문서의 나머지 글이 이미 실려 있을 때만 쓴다.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Callable

import findings_extractors as fe
import grm_findings as gf
import ncr_deficiencies as nd

REASON = "ncr_split_1225"
ROLLBACK_REASON = "ncr_split_1225_rollback"
ALERT_WINDOW_DAYS = 21
NOTES_PATH = Path(__file__).resolve().parent / "web" / "data" / "ncr_doc_notes.json"
# 새 줄이 옛 행에서 그대로 물려받는 칸 — 같은 문서라 업체·날짜·원문 링크가 달라질 까닭이 없다.
_INHERIT = ("source", "agency", "document_type", "document_id", "published_date", "inspection_date", "firm_name",
            "site_name", "site_country", "product_family", "modality", "finding_language", "evidence_level",
            "evidence_url", "review_status", "translation_method")


def _letters(text: str) -> Counter:
    return Counter(ch for ch in text if ch.isalnum())


def lost_letters(whole: str, parts: list[str]) -> int:
    """옛 글에 있는데 새 줄·나머지 어디에도 없는 글자 수."""
    return sum((_letters(whole) - _letters("".join(parts))).values())


def build_rows(entry: dict[str, Any], raw_signal: dict[str, Any], old: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for p in entry["pieces"]:
        row = gf.finding_from_raw_signal(
            raw_signal, finding_text=p["text"], ordinal=p["no"], category_code=p["category_code"],
            evidence_url=str(old.get("evidence_url") or ""), confidence=0.9,
            finding_text_ko=p["text_ko"], translation_method=str(old.get("translation_method") or ""))
        row.update({k: old[k] for k in _INHERIT if old.get(k) is not None})
        rows.append(row)
    return rows


def check(entry: dict[str, Any], raw_signal: "dict[str, Any] | None", old: "dict[str, Any] | None",
          today: date) -> list[str]:
    if raw_signal is None:
        return ["원문 행 없음"]
    if old is None:
        return ["옛 지적 행 없음"]
    why = []
    nature = nd.compact(fe._json_object(raw_signal.get("raw_json")).get("ncr_nature"))
    text, ko = str(old.get("finding_text") or ""), str(old.get("finding_text_ko") or "")
    if nd.md5(nature) != entry["nature_md5"]:
        why.append("원문이 표를 만든 뒤 바뀜")
    if nd.md5(text) != entry["finding_text_md5"]:
        why.append("지적 글이 표를 만든 뒤 바뀜")
    if nd.md5(ko) != entry["finding_text_ko_md5"]:
        why.append("번역이 표를 만든 뒤 바뀜")
    if old.get("raw_signal_id") != entry["raw_signal_id"]:
        why.append("문서가 다름")
    if old.get("review_status") != "accepted":
        why.append(f"검토 상태 {old.get('review_status')}")
    if len(nd.valid_items(nature, entry["pieces"])) != len(entry["pieces"]):
        why.append("나눌 자리가 원문과 다름")
    pieces = entry["pieces"]
    lost = lost_letters(text, [p["text"] for p in pieces] + entry["rest"])
    lost_ko = lost_letters(ko, [p["text_ko"] for p in pieces] + entry["rest_ko"])
    if lost or lost_ko:
        why.append(f"사라지는 글자 원문 {lost}·번역 {lost_ko}")
    try:
        age = (today - date.fromisoformat(str(old.get("published_date") or "")[:10])).days
    except ValueError:
        why.append("공개일 없음")
    else:
        if age <= ALERT_WINDOW_DAYS:
            why.append(f"공개 {age}일 — 관심 업체 알림 창 안")
    return why


def run(spec: list[dict[str, Any]], store: Any, *, mode: str, today: date,
        noted: Callable[[str], bool], doc_ids: "set[str] | None" = None) -> dict[str, Any]:
    """mode: preview | apply | rollback. store = raw_signal·findings·insert·supersede·unsupersede."""
    report: dict[str, Any] = {"mode": mode, "documents": 0, "new_rows": 0, "written_rows": 0, "done": 0,
                              "blocked": 0, "failed": 0, "lost_letters": 0, "items": []}
    for entry in spec:
        if entry["action"] != "split" or (doc_ids and entry["document_id"] not in doc_ids):
            continue
        report["documents"] += 1
        item: dict[str, Any] = {"document_id": entry["document_id"], "rows": len(entry["pieces"])}
        report["items"].append(item)
        raw_signal = store.raw_signal(entry["raw_signal_id"])
        have = {f["finding_id"]: f for f in store.findings(entry["raw_signal_id"])}
        old = have.get(entry["finding_id"])
        why = check(entry, raw_signal, old, today)
        if why:
            item.update(outcome="막음", why=why)
            report["blocked"] += 1
            continue
        rows = build_rows(entry, raw_signal, old)
        invalid = [e for r in rows for e in gf.validate_finding(r)]
        ids = [r["finding_id"] for r in rows]
        strangers = sorted(set(have) - set(ids) - {entry["finding_id"]})
        if invalid or len(set(ids)) != len(ids) or strangers:
            item.update(outcome="막음", why=sorted(set(invalid)) or ["예상하지 않은 지적 행: " + ", ".join(strangers)
                                                              if strangers else "같은 줄이 둘"])
            report["blocked"] += 1
            continue
        shown = [i for i in ids if (have.get(i) or {}).get("scope_status") == "ok"]
        split_now = old.get("scope_status") == "superseded" and len(shown) == len(ids)
        whole_now = old.get("scope_status") == "ok" and not shown
        if (mode == "rollback" and whole_now) or (mode != "rollback" and split_now):
            item["outcome"] = "이미 됨"
            report["done"] += 1
            continue
        report["new_rows"] += len(rows)
        if mode == "preview":
            item.update(outcome="나눌 예정", categories=[r["category_code"] for r in rows])
            continue
        if mode == "apply" and not noted(entry["document_id"]):
            item.update(outcome="막음", why=["나머지 글이 아직 화면 자료에 없음(ncr_doc_notes.json)"])
            report["blocked"] += 1
            continue
        try:
            if mode == "apply":
                store.insert([r for r in rows if r["finding_id"] not in have])
                hidden = [i for i in ids if (have.get(i) or {}).get("scope_status") == "superseded"]
                if hidden:
                    store.unsupersede(hidden)
                store.supersede([{"finding_id": entry["finding_id"], "raw_signal_id": entry["raw_signal_id"],
                                  "superseded_by": ids, "reason": REASON}])
                want = {**{i: "ok" for i in ids}, entry["finding_id"]: "superseded"}
            else:
                present = [i for i in ids if i in have]
                if old.get("scope_status") == "superseded":
                    store.unsupersede([entry["finding_id"]])
                store.supersede([{"finding_id": i, "raw_signal_id": entry["raw_signal_id"],
                                  "superseded_by": [entry["finding_id"]], "reason": ROLLBACK_REASON}
                                 for i in present if have[i].get("scope_status") == "ok"])
                want = {**{i: "superseded" for i in present}, entry["finding_id"]: "ok"}
            after = {f["finding_id"]: f for f in store.findings(entry["raw_signal_id"])}
            wrong = [i for i, s in want.items() if (after.get(i) or {}).get("scope_status") != s]
            changed = [r["finding_id"] for r in rows if mode == "apply" and (
                after.get(r["finding_id"], {}).get("finding_text") != r["finding_text"]
                or after.get(r["finding_id"], {}).get("finding_text_ko") != r["finding_text_ko"])]
            if wrong or changed:
                raise RuntimeError(f"다시 읽은 상태가 다름: {(wrong or changed)[:3]}")
        except Exception as exc:  # noqa: BLE001 — 문서별 격리. 다음 문서로 가되 실패로 끝낸다
            item.update(outcome="실패", why=[f"{type(exc).__name__}: {exc}"])
            report["failed"] += 1
            continue
        item["outcome"] = "나눔" if mode == "apply" else "되돌림"
        report["written_rows"] += len(rows)
    return report


class SupabaseStore:
    """service-role 읽기·쓰기. 오류 글에 키를 싣지 않는다."""

    def __init__(self, base_url: str, service_key: str) -> None:
        self.base, self.key = base_url, service_key

    def _get(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        import findings_supabase_backfill as fsb
        order = "raw_signal_id.asc" if table == "raw_signals" else "finding_id.asc"
        return fsb._fetch_all_pages(self.base, self.key, table, select="*", page_size=500, order=order,
                                    extra_params=params)

    def raw_signal(self, rid: str) -> "dict[str, Any] | None":
        rows = self._get("raw_signals", {"raw_signal_id": f"eq.{rid}"})
        return rows[0] if rows else None

    def findings(self, rid: str) -> list[dict[str, Any]]:
        return self._get("findings", {"raw_signal_id": f"eq.{rid}"})

    def insert(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        import findings_supabase_append as fsa
        inserted, duplicate, _had_error, errors = fsa._append_findings_batch(self.base, self.key, rows)
        if errors or inserted + duplicate != len(rows):
            raise RuntimeError(f"새 줄 넣기 {inserted + duplicate}/{len(rows)}")

    def _rpc(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        import requests
        resp = requests.post(f"{self.base}/rest/v1/rpc/{name}", json=payload, timeout=60, headers={
            "apikey": self.key, "Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        if resp.status_code >= 300:
            raise RuntimeError(f"{name} HTTP {resp.status_code}")
        return resp.json()

    def supersede(self, items: list[dict[str, Any]]) -> None:
        if not items:
            return
        got = self._rpc("grm_findings_supersede", {"p_items": items, "p_changed_by": "backfill_ncr_split"})
        if got.get("superseded") != len(items):
            raise RuntimeError(f"숨기기 건너뜀: {[s.get('why') for s in got.get('skipped') or []][:3]}")

    def unsupersede(self, ids: list[str]) -> None:
        self._rpc("grm_findings_unsupersede", {"p_finding_ids": ids})


def load_noted(path: Path = NOTES_PATH) -> set[str]:
    """나머지 글이 화면 자료에 실린 문서 id."""
    if not path.is_file():
        return set()
    docs = json.loads(path.read_text(encoding="utf-8")).get("documents") or {}
    return {k for k, v in docs.items() if v.get("rest")}


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="EU·MHRA 부적합 문서의 지적 한 줄을 결함별 줄로(기본 미리보기).")
    p.add_argument("--mode", choices=("preview", "apply", "rollback"), default="preview")
    p.add_argument("--doc-ids", default="", help="선택: 문서 id 목록(쉼표). 비우면 표의 나눌 문서 전부.")
    p.add_argument("--report-path", help="JSON 결과를 이 경로에도 쓴다.")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    args = p.parse_args(argv)
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    base = normalize_supabase_url(creds[0]) if creds else None
    if not creds or not base:
        print("backfill_ncr_split: Supabase 자격 증명 필요", file=sys.stderr)
        return 2
    spec = list(nd.load_spec().values())
    ids = {x.strip() for x in args.doc_ids.split(",") if x.strip()}
    unknown = ids - {e["document_id"] for e in spec if e["action"] == "split"}
    if unknown:
        print(f"backfill_ncr_split: 나눌 문서가 아님 — {sorted(unknown)}", file=sys.stderr)
        return 2
    noted = load_noted()
    report = run(spec, SupabaseStore(base, creds[1]), mode=args.mode, today=date.today(),
                 noted=noted.__contains__, doc_ids=ids or None)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    print(payload)
    if args.report_path:
        Path(args.report_path).write_text(payload + "\n", encoding="utf-8")
    return 1 if report["failed"] or (report["blocked"] and args.mode != "preview") else 0


if __name__ == "__main__":
    raise SystemExit(main())
