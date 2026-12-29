#!/usr/bin/env python3
"""[WL 재추출 2026-12-10] 본문은 그대로인데 **추출기가 바뀐** FDA WL 문서를 새 추출기로 다시 쪼갠다.

## 왜

12-10 추출기 수리(#2184) — ① 마침표 없이 이어지는 다음 위반 항목(Exela, "… remediations 2. Your firm failed")
② 인용문 속 "Conclusion:" 을 맺음말로 오인한 본문 절단(Iotech) ③ "Examples of this failure …: 1. Subject …"
하위 항목 탈락(BIMO). 새로 들어오는 서한과 본문이 바뀐 문서(raw_body_followup)에는 새 추출기가 쓰이지만,
본문이 안 바뀐 기존 문서는 다시 뽑힐 길이 없다. 이 도구가 그 길이다.

## 대상 — 정규식 근사가 아니라 실제 추출 결과 차이

저장된 본문(raw_signals.raw_json.wl_body_full/excerpt, 외부 요청 0)마다 **수리 전 추출기**(이 파일의 `legacy_1210`
— 세 수리를 되돌린 같은 코드)와 **지금 추출기**를 함께 돌려 finding_text 목록이 다른 문서만 고른다.
수리별 원인(numbered·footer·example)도 하나씩 켜 보며 센다.

## 쓰기 — raw_body_followup 그대로

고른 문서를 `raw_body_followup.followup` 에 (빈 옛 판, 지금 정본) 쌍으로 넘긴다. 따라서 가드가 같다:
  · 새 추출 글 중 DB 에 없는 글만 넣는다(일일 적재와 같은 삽입 함수 · needs_review · 미번역 → 공개 게이트가 숨김,
    자동 승격·번역 루프가 이어받음). 기존 행은 어떤 칸도 PATCH 하지 않는다.
  · `--supersede` 는 새 글이 **모두 들어가 정리·공개된 문서에서만**, 문장이 모두 새 글에 든 옛 공개 행을 후보로
    센다. 숨기는 것은 `--supersede-ids` 로 준 명단뿐이다('대체됨', 166). 덮이지 않은 옛 행은 숨기지 않고 `supersede_uncovered` 로 보고만 한다.
  · 그래서 보통 두 번 돈다: 1회차 apply(삽입) → 번역 공개 뒤 2회차 --supersede(후보) → 명단을 정해 apply --supersede-ids(숨김).
저장 단계에서 자르지 않는다. 기본은 dry-run(세기만).

exit: 자격증명·조회 실패 2 · 쓰기 실패 1 · 그 외 0.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterator

import collect_intake as ci
import findings_extractors as fe
import raw_body_followup as rbf
from grm_common import SOURCE_FDA_WL
from wl_body_text import MAIN_SKIP_KEY, MAIN_START_KEY, stored_body

SCHEMA_VERSION = "grm-wl-reextract/v1"
CAUSES = ("numbered", "footer", "example", "single_item",
          "first_after_heading", "paren", "procedures", "glued", "heading_quote", "heading_bracket", "drug_section",
          "points_above", "product_obtained", "insanitary", "page_header", "quoted_list", "reply_guidance",
          "unnumbered", "unlicensed", "condition_503", "refusal", "charge", "spans", "spans_only", "leads", "other_section",
          "reference_number", "next_title", "mid_title", "section_number")
_PAGE_SIZE = 100            # 본문이 커서(행당 ~15KB) 작게 받는다

# ---------------------------------------------------------------------------
# 수리 전(#2184 이전) 동작 — 비교용으로만 쓴다. 운영 추출은 언제나 findings_extractors 그대로다.
# ---------------------------------------------------------------------------

_LEGACY_FOOTER_RE = re.compile(
    r"\bConclusion\b"
    r"|Send your written response"
    r"|\bSincerely\b"
    r"|/S/"
    r"|Content current as of"
    r"|Regulated Product\(s\)"
    r"|Please note FDA posts warning letters"
)


def _legacy_numbered_anchors(text: str) -> list[tuple[int, int]]:
    anchors: list[tuple[int, int]] = []
    for match in fe._WL_NUMBERED_ITEM_RE.finditer(text):
        start = match.start()
        if start == 0 or text[max(0, start - 2):start] in fe._WL_NUMBERED_BOUNDARY_OK:
            anchors.append((start, match.end()))
    return anchors


def _no_example_flags(_text: str) -> list[bool]:
    return []


_NEVER_RE = re.compile(r"(?!)")

_LEGACY = {
    "numbered": ("_wl_numbered_anchors", _legacy_numbered_anchors),
    "footer": ("_WL_FOOTER_MARKERS_RE", _LEGACY_FOOTER_RE),
    "example": ("_wl_example_list_flags", _no_example_flags),
    # [2026-12-24] 덜 나뉜 서한 116통 조사에서 나온 수리들
    "first_after_heading": ("_WL_FIRST_ITEM_PREV_RE", _NEVER_RE),
    "paren": ("_WL_PAREN_ITEM_RE", _NEVER_RE),
    "procedures": ("_WL_NUMBERED_NEXT_HEAD_RE", _NEVER_RE),
    "glued": ("_WL_NUMBERED_ITEM_RE", re.compile(r"(\d{1,2})\.\s+(?=[A-Z\"“])")),
    "heading_quote": ("_WL_HEADING_RE", re.compile(r"((?:[A-Z][A-Za-z]*\s+){2,5}Violations)(?=\s+[A-Z])")),
    "heading_bracket": ("_WL_HEADING_BOUNDARY_OK", (". ", "! ", "? ")),
    "drug_section": ("_WL_DRUG_SECTION_RE", _NEVER_RE),      # [2026-12-25] 번호 항목 뒤의 미승인 신약·허위표시 절
    "points_above": ("_WL_POINTS_ABOVE_RE", _NEVER_RE),      # [2026-12-26] 첫 절이 가리키는 '위 근거'
    "product_obtained": ("_WL_PRODUCT_OBTAINED_RE", _NEVER_RE),   # [2026-12-26] 첫 소제목 앞의 시료 확보 사실
    "insanitary": ("_WL_INSANITARY_RE", _NEVER_RE),          # [2026-12-26] 번호 항목 앞의 비위생 환경 절
    "page_header": ("_WL_PAGE_HEADER_TAIL_RE", _NEVER_RE),   # [2026-12-26] 본문에 낀 서한 쪽머리 떼기
    "unnumbered": ("_WL_CORRECTIVE_SECTION_RE", _NEVER_RE),  # [2026-12-27] 회신 평가에만 번호가 있는 서한의 위반
    "unlicensed": ("_WL_UNLICENSED_RE", _NEVER_RE),         # [2026-12-27] 첫 번호 앞의 무허가 생물의약품 판정
    "condition_503": ("_WL_CONDITION_RE", _NEVER_RE),       # [2026-12-27] 첫 번호 앞의 503A·503B 조건 불충족
    "refusal": ("_WL_REFUSAL_RE", _NEVER_RE),               # [2026-12-27] 첫 번호 앞의 실사 제한·거부
    "charge": ("_WL_CHARGE_MARK_RE", _NEVER_RE),            # [2026-12-27] 사례 번호 앞의 임상·비임상 위반 문단
    "spans": ("WL_SPANS", {}),                              # [2026-12-27] 한 통에만 있는 모양의 자리표(wl_manual_spans)
    "spans_only": ("WL_SPANS_ONLY", frozenset()),
    "leads": ("WL_LEADS", {}),
    "other_section": ("_WL_OTHER_SECTION_RE", _NEVER_RE),  # [2026-12-27] Violations 로 끝나지 않는 절 제목
    "reference_number": ("_WL_REFERENCE_NUMBER_PREV_RE", _NEVER_RE),   # [2026-12-29] 'No. 14.' 의 수를 항목 번호로 읽던 것
    "next_title": ("_WL_NEXT_LIST_TITLE_RE", _NEVER_RE),   # [2026-12-29] 다시 1 부터 시작하는 목록의 제목이 앞 글에 붙던 것
    "mid_title": ("_WL_MID_LIST_TITLE_RE", _NEVER_RE),   # [2026-12-29] 이어지는 번호 사이의 절 제목
    "section_number": ("_WL_TRAILING_SECTION_NUMBER_RE", _NEVER_RE),   # [2026-12-29] 끝에 남은 "III."
    "quoted_list": ("_wl_numbers_all_quoted", lambda _text, _anchors: False),   # [2026-12-26] 인용문 속 번호
    "reply_guidance": ("_drop_wl_reply_guidance", lambda text: text),   # [2026-12-26] 서한 끝 회신 안내 떼기
    "single_item": ("_WL_SINGLE_ITEM_LEAD_RE", _NEVER_RE),   # [2026-12-24] 항목 하나인 서한의 '1. ' 떼기
}


@contextlib.contextmanager
def legacy_1210(*causes: str) -> Iterator[None]:
    """주어진 수리(기본: 셋 다)를 잠시 되돌린다. 단일 스레드 비교 전용."""
    saved = {}
    try:
        for cause in causes or CAUSES:
            name, value = _LEGACY[cause]
            saved[name] = getattr(fe, name)
            setattr(fe, name, value)
        yield
    finally:
        for name, value in saved.items():
            setattr(fe, name, value)


def _texts(signal: dict[str, Any]) -> list[str]:
    return [str(f.get("finding_text") or "") for f in fe.findings_from_raw_signal(signal)]


def diff_causes(signal: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """(지금 글들, 수리 전 글들, 차이를 만든 수리 목록). 수리 하나만 되돌려 달라지면 그 수리가 원인이다."""
    current = _texts(signal)
    with legacy_1210():
        legacy = _texts(signal)
    causes: list[str] = []
    if current != legacy:
        for cause in CAUSES:
            with legacy_1210(cause):
                if _texts(signal) != current:
                    causes.append(cause)
        causes = causes or ["combined"]
    return current, legacy, causes


# 저장 본문은 인사말 바로 뒤부터라, 판정 구간을 다시 정할 때만 이 인사말을 앞에 붙인다.
_REGION_GREETING = "Dear Sir: "


def region_shifts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """[2026-12-24] 머리말까지 저장된 서한의 판정 구간 시작을 지금 규칙으로 다시 정하면 지적이 어떻게 바뀌는가.

    읽기만 한다(저장 위치를 고치지 않는다). 시작 위치가 저장되지 않은 서한은 본문 전체가 판정 구간이라 대상이 아니다.
    """
    per_doc, with_start, unchanged = [], 0, 0
    for row in rows:
        raw = row.get("raw_json")
        raw = raw if isinstance(raw, dict) else json.loads(raw or "{}")
        body = stored_body(raw)
        if not body.main_start:
            continue
        with_start += 1
        region = ci._wl_body_region(_REGION_GREETING + str(body))
        if region is None:
            continue
        head, cut, resume = (max(0, x - len(_REGION_GREETING)) for x in region)
        start, skip = (head, [cut, resume]) if str(body)[head:cut].strip() and cut != resume else (resume, None)
        moved = {k: v for k, v in raw.items() if k not in (MAIN_START_KEY, MAIN_SKIP_KEY)} | {MAIN_START_KEY: start}
        if skip:
            moved[MAIN_SKIP_KEY] = skip
        old, new = _texts(row), _texts(dict(row, raw_json=json.dumps(moved, ensure_ascii=False)))
        if old == new:
            unchanged += 1
            continue
        gained, lost = [t for t in new if t not in old], [t for t in old if t not in new]
        per_doc.append({"document_id": str(row.get("document_id") or ""), "start": [body.main_start, start],
                        "old": len(old), "new": len(new), "gained": len(gained), "lost": len(lost),
                        # 사라진 글이 늘어난 글 안에 그대로 들어 있으면 앞이 붙어 길어진 것이다.
                        "extended": sum(any(t.rstrip("…") in g for g in gained) for t in lost)})
    return {"with_start": with_start, "unchanged": unchanged, "changed": len(per_doc), "per_doc": per_doc}


# ---------------------------------------------------------------------------
# 대상 고르기 · 후속(raw_body_followup) 넘기기
# ---------------------------------------------------------------------------

def select_targets(rows: list[dict[str, Any]], *, force: bool = False,
                   ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """저장 행들 → (달라진 행, 집계). 순수(네트워크 없음).

    force=True 는 지정 문서(--doc-ids) 전용: #2184 전후 차이가 없어도 그대로 대상으로 삼는다(원인 'forced').
    옛 적재가 더 오래된 추출(발췌·옛 경계)로 조각만 남긴 서한을 지금 추출기로 다시 쪼갤 때 쓴다.
    """
    targets, per_doc, by_cause = [], [], Counter()
    errors: list[str] = []
    for row in rows:
        rid = str(row.get("raw_signal_id") or "")
        try:
            current, legacy, causes = diff_causes(row)
        except Exception as exc:  # noqa: BLE001 — 건별 실패는 세고 넘긴다
            errors.append(f"{rid}: extract_raised:{type(exc).__name__}")
            continue
        if not causes:
            if not force:
                continue
            causes = ["forced"]
        by_cause.update(causes)
        targets.append(row)
        per_doc.append({"raw_signal_id": rid, "document_id": str(row.get("document_id") or ""),
                        "causes": causes, "legacy": len(legacy), "current": len(current),
                        "legacy_max_chars": max((len(t) for t in legacy), default=0),
                        "current_max_chars": max((len(t) for t in current), default=0)})
    return targets, {"scanned": len(rows), "changed": len(targets), "by_cause": dict(by_cause),
                     "per_doc": per_doc, "errors": errors}


def run(rows: list[dict[str, Any]], *, base_url: str, service_key: str, dry_run: bool, supersede: bool,
        changed_by: str, supersede_ids: list[str] | None = None, followup_fn: Callable[..., tuple[dict[str, Any], dict[str, Any]]] | None = None,
        force: bool = False, insert_ids: list[str] | None = None) -> dict[str, Any]:
    targets, scan = select_targets(rows, force=force)
    pairs = [(dict(row, raw_json="{}"), row) for row in targets]   # 빈 옛 판 → 지금 글 전부가 '새 글'
    followup_fn = followup_fn or rbf.followup
    options = {"supersede": supersede, "supersede_ids": supersede_ids or [], "changed_by": changed_by}
    refused: list[str] = []
    if insert_ids:   # 승인 명단 — 쓰기 전에 읽기만으로 대조하고, 하나라도 넣을 글이 아니면 아무것도 쓰지 않는다
        options["insert_ids"] = insert_ids
        summary, _plan = followup_fn(base_url, service_key, pairs, dry_run=True, **options)
        found = {f["finding_id"] for rec in summary.get("per_row") or [] for f in rec.get("insert_preview") or []}
        refused = sorted(set(insert_ids) - found)
        dry_run = dry_run or bool(refused) or bool(summary.get("errors"))
    if not insert_ids or not dry_run:
        summary, _plan = followup_fn(base_url, service_key, pairs, dry_run=dry_run, **options)
    causes_by_rid = {d["raw_signal_id"]: d for d in scan["per_doc"]}
    for rec in summary.get("per_row") or []:
        d = causes_by_rid.get(rec.get("raw_signal_id"))
        if d:
            rec.update({"causes": d["causes"], "legacy": d["legacy"], "current": d["current"]})
    return {"schema_version": SCHEMA_VERSION, "dry_run": dry_run, "supersede": supersede,
            "scan": {k: v for k, v in scan.items() if k != "per_doc"},
            "region": region_shifts(rows),
            "pending_insert": summary.get("pending_insert", 0), "inserted": summary.get("inserted", 0),
            "duplicate": summary.get("duplicate", 0), "insert_refused": refused,
            "stale": (summary.get("findings") or {}).get("stale", 0),
            "supersede_due": summary.get("supersede_due", 0), "superseded": summary.get("superseded", 0),
            "supersede_waiting": summary.get("supersede_waiting", {}),
            "supersede_uncovered": summary.get("supersede_uncovered", []),
            "supersede_review": summary.get("supersede_review", []),
            "supersede_refused": summary.get("supersede_refused", []),
            "supersede_skipped": summary.get("supersede_skipped", []),
            "supersede_unavailable": summary.get("supersede_unavailable", False),
            "write_errors": summary.get("write_errors", 0),
            "errors": scan["errors"] + list(summary.get("errors") or []),
            "per_doc": summary.get("per_row") or []}


def fetch_wl_rows(base_url: str, service_key: str, doc_ids: list[str]) -> list[dict[str, Any]]:
    import findings_supabase_backfill as fsb
    params = {"source": f"eq.{SOURCE_FDA_WL}"}
    rows = fsb._fetch_all_pages(base_url, service_key, "raw_signals", select="*", page_size=_PAGE_SIZE,
                                order="raw_signal_id.asc", extra_params=params)
    wanted = set(doc_ids)
    if wanted:
        rows = [r for r in rows if str(r.get("raw_signal_id") or "") in wanted
                or str(r.get("document_id") or "") in wanted]
    return rows


def _markdown(report: dict[str, Any]) -> str:
    scan = report["scan"]
    lines = [f"### WL 재추출 ({'미리보기' if report['dry_run'] else '적용'}{' · 숨김' if report['supersede'] else ''})", "",
             f"- 본문 있는 WL 문서 {scan['scanned']} 중 추출 결과가 달라진 문서 **{scan['changed']}** "
             f"(원인 {json.dumps(scan['by_cause'], ensure_ascii=False)})",
             f"- 새로 넣을 행 **{report['pending_insert']}** (넣음 {report['inserted']} · 이미 있음 {report['duplicate']})",
             f"- 승인 명단에 있으나 넣을 글이 아닌 것(하나라도 있으면 아무것도 쓰지 않음): {', '.join(report['insert_refused']) or '없음'}",
             f"- 새 추출에 없는 옛 행 {report['stale']} → 숨길 수 있는 행 **{report['supersede_due']}** "
             f"(숨김 {report['superseded']}) · 덮이지 않아 남길 행 **{len(report['supersede_uncovered'])}**",
             f"- 숨길 수 있는 finding_id: {', '.join(t['finding_id'] for t in report['supersede_review'] if rbf.supersede_ready(t)) or '없음'}",
             f"- 명단에 있으나 숨길 수 없는 행(하나라도 있으면 아무것도 숨기지 않음): {', '.join(report['supersede_refused']) or '없음'}",
             f"- 숨김 대기 사유 {json.dumps(report['supersede_waiting'], ensure_ascii=False)} · 쓰기 오류 {report['write_errors']}",
             "", "| document_id | 원인 | 수리 전→지금 글 수 | 넣을 | 옛 행(새 추출에 없음) |", "|---|---|---|---|---|"]
    for d in report["per_doc"]:
        lines.append(f"| {d.get('document_id')} | {','.join(d.get('causes') or [])} | "
                     f"{d.get('legacy')}→{d.get('current')} | {d.get('insert', 0)} | {len(d.get('stale_ids') or [])} |")
    region = report["region"]
    lines += ["", f"- 판정 구간을 지금 규칙으로 다시 정하면(읽기만): 시작 위치가 저장된 서한 {region['with_start']} 중 지적이 "
              f"달라지는 서한 **{region['changed']}** · 같은 서한 {region['unchanged']}",
              "", "| document_id | 시작 위치 | 지적 수 | 늘어남 | 사라짐 | 사라진 것 중 앞이 붙은 것 |", "|---|---|---|---|---|---|"]
    for d in region["per_doc"]:
        lines.append(f"| {d['document_id']} | {d['start'][0]}→{d['start'][1]} | {d['old']}→{d['new']} | {d['gained']} | "
                     f"{d['lost']} | {d['extended']} |")
    return "\n".join(lines) + "\n"


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="추출기 수리(12-10)로 결과가 달라지는 WL 문서를 다시 쪼갠다(기본 dry-run).")
    p.add_argument("--doc-ids", default="", help="raw_signal_id·document_id 목록(공백/쉼표). 비우면 WL 전체를 훑는다.")
    p.add_argument("--apply", action="store_true", help="새 추출에만 있는 글을 넣는다. 기본은 세기만.")
    p.add_argument("--force", action="store_true",
                   help="--doc-ids 로 지정한 문서를 #2184 전후 차이 없이도 다시 쪼갠다(지정 문서 전용).")
    p.add_argument("--supersede", action="store_true", help="새 글이 모두 정리·공개된 문서에서 덮인 옛 행의 숨김 후보를 잰다(쓰지 않는다).")
    p.add_argument("--supersede-ids", default="", help="이 finding_id 명단만 '대체됨'으로 숨긴다(166, 사람이 정한 것).")
    p.add_argument("--insert-ids", default="", help="새 글 중 이 finding_id 명단만 넣는다(승인받은 것).")
    p.add_argument("--report-path", default="wl_reextract_report.json")
    p.add_argument("--summary-md", default="")
    p.add_argument("--supabase-url", default="")
    p.add_argument("--service-role-key", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    base, key = (normalize_supabase_url(creds[0]), creds[1]) if creds else (None, "")
    if not base or not key:
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 필요", file=sys.stderr)
        return 2
    doc_ids = [x for x in args.doc_ids.replace(",", " ").split() if x]
    if args.force and not doc_ids:
        print("--force 는 --doc-ids 와 함께만 쓴다(WL 전체 강제 재추출 금지)", file=sys.stderr)
        return 2
    try:
        hide_ids = rbf.parse_finding_ids(args.supersede_ids)
        insert_ids = rbf.parse_finding_ids(args.insert_ids)
        rows = fetch_wl_rows(base, key, doc_ids)
    except (RuntimeError, ValueError) as exc:
        print(f"조회 실패: {type(exc).__name__}", file=sys.stderr)
        return 2
    import raw_versioning as rv
    report = run(rows, base_url=base, service_key=key, dry_run=not args.apply, supersede=args.supersede or bool(hide_ids),
                 supersede_ids=hide_ids, changed_by=rv.run_label("wl_reextract"), force=args.force,
                 insert_ids=insert_ids)
    Path(args.report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.summary_md:
        Path(args.summary_md).write_text(_markdown(report), encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "per_doc"}, ensure_ascii=False))
    return 1 if report["write_errors"] or report["supersede_refused"] or report["insert_refused"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
