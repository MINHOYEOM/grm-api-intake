#!/usr/bin/env python3
"""사람이 원본 PDF 를 읽고 옮긴 FDA 483 관찰을 원천 칸(`raw_json.fda_483_observations`)에 넣는다.

자동 판독·추출이 못 잡는 문서(손글씨·표제 없는 관찰·표제 오타)만 다룬다. 실사관 이름·판독 불가 표시는
`apply_483_human_verdicts.py`, 앞 관찰이 삼킨 관찰을 나누는 일은 `backfill_483_obs_split.py` 의 몫이다.

지키는 것
  · **원본 확인**: 입력에 적힌 PDF sha256 과 실제 원본이 다르면 거부한다. 원본을 확인하지 않으면 쓰지 않는다.
  · **공개된 관찰을 덮지 않는다**: findings 행이 있거나 원천에 관찰이 있으면 관찰은 건드리지 않는다.
  · **손글씨·읽기 어려운 문서**: 옮긴 사람과 다른 사람이 대조했다고 적혀 있어야 한다(`verified_by`).
    안 읽힌 글자는 `[illegible]` 로 적는다. 이 표시가 남은 문서도 대조한 사람이 있어야 한다.
  · **옮긴 방법을 그대로 적는다**: AI 가 옮긴 글은 `read_method: ai-pdf-image`, 사람이면 `human-pdf-image`.
    입력에 없으면 거부한다. AI 끼리의 대조는 `cross_checked_by` 이고 `verified_by`(사람 대조)로 치지 않는다.
  · **범위 판정은 수집기와 같다**: 지금 규칙으로 버려질 문서는 넣지 않는다.
  · **추출 확인**: 넣은 관찰이 추출기에서 같은 수·같은 문장으로 나오지 않으면 거부한다.
  · **옛 판 보관**: `raw_versioning.replace_raw`(148) 한 길로만 쓴다. 기본은 미리보기다.
실사일은 `inspection_date_verified` 에 남긴다(findings 추출이 FDA 목록 날짜보다 먼저 읽는다, #2242).
findings 행 자체는 쓰지 않는다 — 원천을 넣은 뒤 추출기를 다시 돌려 생긴다(이미 있는 행의 실사일 칸만 맞춘다).

입력(JSON, schema `grm-483-human-observations/v1`)
  {"schema": "...", "documents": [{
     "document_id": "fda483-1", "source": "https://www.fda.gov/media/1/download", "pdf_sha256": "…64자",
     "handwritten": false, "needs_verification": false,
     "read_method": "ai-pdf-image | human-pdf-image", "read_by": "옮긴 이", "read_at": "YYYY-MM-DD",
     "cross_checked_by": "(선택) AI 대조", "cross_checked_at": "YYYY-MM-DD", "verified_by": "대조한 사람", "verified_at": "YYYY-MM-DD",
     "inspection_date": {"date": "YYYY-MM-DD", "period": "원본 표기", "pdf_pages": "1"},
     "observations": [{"number": "1", "pages": "1", "context": "(선택) 이 관찰에 걸리는 앞 문장",
                       "deficiency": "지적 문장", "detail": "나머지 원문"}]}]}
가림은 원본 표기대로 `(b)(4)` 로 적는다(저장할 때 `[redacted]` 로 통일). 초안의 국문은 `*_ko_draft` 칸에 두며 이 도구는 읽지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

SCHEMA = "grm-483-human-observations/v1"
METHODS = ("human-pdf-image", "ai-pdf-image")   # 사람이 읽음 / AI 가 읽음 — 저장 기록에 그대로 남는다
CHANGED_BY = "apply_483_human_observations"
OBS_KEY = "fda_483_observations"
NOTE_KEY = "fda483_observations_check"
DATE_KEY = "inspection_date_verified"
STATUS_KEY = "fda483_text_status"
EXCERPT_KEY = "fda483_excerpt"
BODY_CHECK_KEY = "fda483_body_check"
OUT_OF_SCOPE = "out-of-scope"
ILLEGIBLE = "[illegible]"
MAX_FETCH = 30
SELECT = "*"
_DOC_RE = re.compile(r"^fda483-(\d{4,9})$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REDACTION_RE = re.compile(r"\(b\)\s*\(\d\)(?:\s*,\s*\(b\)\s*\((?:6|7)\))*(?:(?<=\(6\)),\s*\(b\)\s*\(4\))?", re.I)
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class InputError(ValueError):
    pass


@dataclass
class Report:
    mode: str = "dry-run"
    planned: int = 0
    applied: int = 0
    unchanged: int = 0
    skipped: int = 0
    conflict: int = 0
    observations: int = 0
    dates_set: int = 0
    findings_dates_patched: int = 0
    pdf_fetched: int = 0
    rows: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _loads(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        data = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_input(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise InputError(f"schema 는 {SCHEMA}")
    docs = data.get("documents")
    if not isinstance(docs, list) or not docs or not all(isinstance(d, dict) for d in docs):
        raise InputError("documents 가 비었다")
    ids = [_text(d.get("document_id")) for d in docs]
    if len(set(ids)) != len(ids):
        raise InputError("같은 문서가 두 번 있다")
    return docs


def _valid_date(value: str) -> bool:
    if not _DATE_RE.match(value):
        return False
    from datetime import date
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def check_entry(entry: dict[str, Any]) -> str:
    """입력만 보고 거부할 사유(없으면 '')."""
    doc = _DOC_RE.match(_text(entry.get("document_id")))
    if not doc:
        return "bad-doc-id"
    if _text(entry.get("source")) != f"https://www.fda.gov/media/{doc.group(1)}/download":
        return "bad-source"
    if not _SHA_RE.match(_text(entry.get("pdf_sha256"))):
        return "no-pdf-hash"
    if not _text(entry.get("read_by")) or not _valid_date(_text(entry.get("read_at"))):
        return "no-reader"
    if _text(entry.get("read_method")) not in METHODS:
        return "no-read-method"               # AI 가 옮긴 글을 사람 것으로 적지 않게, 기본값을 두지 않는다
    spec = entry.get("inspection_date")
    if not isinstance(spec, dict) or not _valid_date(_text(spec.get("date"))):
        return "no-inspection-date"
    if not _text(spec.get("pdf_pages")):
        return "no-inspection-date-page"
    obs = entry.get("observations")
    if not isinstance(obs, list):
        return "no-observations"
    numbers: list[str] = []
    for o in obs:
        if not isinstance(o, dict) or not _text(o.get("deficiency")):
            return "empty-observation"
        if not _text(o.get("pages")):
            return "no-page"
        if not re.fullmatch(r"[1-9]\d{0,2}", _text(o.get("number"))):
            return "bad-number"
        numbers.append(_text(o.get("number")))
    if len(set(numbers)) != len(numbers):
        return "duplicate-number"
    for flag in ("handwritten", "needs_verification"):
        if not isinstance(entry.get(flag), bool):
            return f"no-{flag}-flag"          # 빠뜨린 것을 '아니다'로 읽지 않는다
    verified = _text(entry.get("verified_by"))
    if verified and (verified.casefold() == _text(entry.get("read_by")).casefold()
                     or not _valid_date(_text(entry.get("verified_at")))):
        return "bad-verifier"                 # 옮긴 사람이 스스로 대조한 것은 대조가 아니다
    joined = " ".join(_text(o.get(k)) for o in obs for k in ("context", "deficiency", "detail"))
    if (entry["handwritten"] or entry["needs_verification"] or ILLEGIBLE in joined) and not verified:
        return "not-verified"
    return ""


def unify_redactions(text: str) -> str:
    """`(b)(4)`·`(b) (6), (b) (4)` → `[redacted]` 하나. 수집기의 `normalize_483_redactions` 는 판독 찌꺼기도
    지우므로(혼자 선 `>` 가 사라져 `TAMC > (b)(4) CFU` 의 뜻이 바뀐다) 사람이 옮긴 글에는 쓰지 않는다."""
    out = _REDACTION_RE.sub("[redacted]", text)
    return re.sub(r"\[redacted\](?:[ \t]+\[redacted\])+", "[redacted]", out)


def build_observations(entry: dict[str, Any]) -> list[dict[str, str]]:
    """입력 관찰 → 저장 꼴. 자르지 않는다. 바꾸는 것은 가림 표시뿐이다."""
    norm = unify_redactions
    out = []
    for o in entry["observations"]:
        detail = " ".join(p for p in (_text(o.get("context")), _text(o.get("detail"))) if p)
        out.append({"number": _text(o.get("number")), "deficiency": norm(_text(o.get("deficiency"))).strip(),
                    "detail": norm(detail).strip()})
    return out


def scope_ok(raw: dict[str, Any], text: str) -> bool:
    """수집기 판정(`_to_item`)을 그대로 쓴다 — 지금 규칙이 버리는 문서면 False."""
    import collect_fda_483 as f
    nrow = {"record_type": f.RECORD_TYPE_483, "media_id": _text(raw.get("media_id")), "company": _text(raw.get("firm")),
            "fei": _text(raw.get("fei_number")), "state": _text(raw.get("site_state")),
            "country": _text(raw.get("country")), "establishment_type": _text(raw.get("establishment_type")),
            "record_date": _text(raw.get("record_date")), "publish_date": _text(raw.get("publish_date"))}
    return f._to_item(nrow, text, [], "", "ok") is not None


def _excerpt(observations: list[dict[str, str]]) -> str:
    return " ".join(f"OBSERVATION {o['number']} {o['deficiency']} {o['detail']}".strip() for o in observations)


def plan_doc(row: dict[str, Any], entry: dict[str, Any], *, published: int
             ) -> tuple[dict[str, Any] | None, int, str]:
    """(새 raw 또는 None, 넣을 관찰 수, 사유). 관찰을 못 넣어도 실사일 정정은 따로 살린다."""
    raw = _loads(row.get("raw_json"))
    spec = entry["inspection_date"]
    new = dict(raw)
    new[DATE_KEY] = {"date": _text(spec.get("date")), "period": _text(spec.get("period")),
                     "source": _text(entry.get("source")), "pdf_pages": _text(spec.get("pdf_pages")),
                     "by": _text(entry.get("verified_by")) or _text(entry.get("read_by")),
                     "at": _text(entry.get("verified_at")) or _text(entry.get("read_at")),
                     "basis": f"원본 PDF sha256 {_text(entry.get('pdf_sha256'))}"}
    old_date = raw.get(DATE_KEY)
    if isinstance(old_date, dict) and old_date.get("date") and old_date["date"] != new[DATE_KEY]["date"]:
        return None, 0, "verified-date-differs"   # 앞서 사람이 확정한 날짜와 다르면 사람이 다시 본다
    if isinstance(old_date, dict) and old_date.get("date"):
        new[DATE_KEY] = old_date

    observations = build_observations(entry)
    reason = ("no-observations-given" if not observations else "already-published" if published
              else "raw-has-observations" if raw.get(OBS_KEY) else "")
    if not reason:
        excerpt = _excerpt(observations)
        if not scope_ok(raw, excerpt):
            return None, 0, "out-of-scope-by-rule"
        new[OBS_KEY] = observations
        new[NOTE_KEY] = {
            "method": _text(entry.get("read_method")), "pdf_sha256": _text(entry.get("pdf_sha256")), "source": _text(entry.get("source")),
            "read_by": _text(entry.get("read_by")), "read_at": _text(entry.get("read_at")),
            "verified_by": _text(entry.get("verified_by")), "verified_at": _text(entry.get("verified_at")),
            "cross_checked_by": _text(entry.get("cross_checked_by")),
            "cross_checked_at": _text(entry.get("cross_checked_at")),
            "handwritten": entry["handwritten"],
            "pages": {_text(o.get("number")): _text(o.get("pages")) for o in entry["observations"]}}
        new.pop(STATUS_KEY, None)
        new.pop(BODY_CHECK_KEY, None)        # 관찰을 넣었으니 '관찰 없음' 기록은 사실이 아니다(전문 채우기와 같은 규칙)
        if not _text(raw.get(EXCERPT_KEY)):
            new[EXCERPT_KEY] = excerpt
        problem = extraction_problem(row, new, observations)
        if problem:
            return None, 0, problem
    if new == raw:
        return None, 0, reason or "unchanged"
    return new, 0 if reason else len(observations), reason


def extraction_problem(row: dict[str, Any], new_raw: dict[str, Any], observations: list[dict[str, str]]) -> str:
    """추출기가 이 원천에서 낼 행이 넣은 관찰과 1:1 인지 확인한다."""
    import findings_extractors as fe
    import raw_versioning as rv
    text, sha = rv.canonical_raw(new_raw)
    found = fe.findings_from_raw_signal({**row, "raw_json": text, "raw_sha256": sha})
    want = [re.sub(r"\s+", " ", o["deficiency"]).strip() for o in observations]
    got = [re.sub(r"\s+", " ", _text(f.get("finding_text"))).strip() for f in found]
    return "" if got == want else f"extractor-mismatch:{len(got)}/{len(want)}"


def pdf_from_dir(folder: str | Path) -> Callable[[dict[str, Any]], bytes | None]:
    def load(entry: dict[str, Any]) -> bytes | None:
        p = Path(folder) / f"{_text(entry['document_id']).removeprefix('fda483-')}.pdf"
        return p.read_bytes() if p.is_file() else None
    return load


def pdf_from_fda(report: Report) -> Callable[[dict[str, Any]], bytes | None]:
    """원본을 FDA 에서 한 번씩 받는다. FDA 가 막으면 그 실행에서는 더 요청하지 않는다."""
    state = {"stop": False}

    def load(entry: dict[str, Any]) -> bytes | None:
        from collect_fda_483 import FDA483_EXCERPT_FETCH_TIMEOUT, FdaBotBlockError, http_get_bytes
        if state["stop"] or report.pdf_fetched >= MAX_FETCH:
            return None
        report.pdf_fetched += 1
        try:
            return http_get_bytes(_text(entry["source"]), timeout=FDA483_EXCERPT_FETCH_TIMEOUT, retries=1,
                                  headers={"Accept": "application/pdf"}, label="FDA 483 PDF")
        except FdaBotBlockError:
            state["stop"] = True
            report.errors.append("FDA 가 요청을 막았다 — 남은 문서는 받지 않는다")
        except RuntimeError:
            pass
        return None
    return load


def run(entries: list[dict[str, Any]], rows: list[dict[str, Any]], *, published: dict[str, int],
        pdf_loader: Callable[[dict[str, Any]], bytes | None] | None = None, fetch_pdf: bool = False,
        apply: bool = False,
        replacer: Callable[..., Any] | None = None,
        patch_dates: Callable[[str, str], int] | None = None) -> Report:
    """rows·published(raw_signal_id → findings 행 수)를 받아 미리보기 또는 적용한다."""
    if apply and (replacer is None or (pdf_loader is None and not fetch_pdf)):
        raise ValueError("apply 에는 replacer 와 pdf_loader 가 필요하다")
    rep = Report(mode="apply" if apply else "dry-run")
    if fetch_pdf:
        pdf_loader = pdf_from_fda(rep)
    by_doc = {_text(r.get("document_id")): r for r in rows}
    for entry in entries:
        doc = _text(entry.get("document_id"))
        line: dict[str, Any] = {"doc": doc, "observations": 0, "date": "", "pdf": "미확인", "reason": ""}
        rep.rows.append(line)
        why = check_entry(entry) or ("" if doc in by_doc else "not-found")
        if not why and pdf_loader is not None:
            data = pdf_loader(entry)
            if data is None:
                why = "pdf-unavailable"
            elif hashlib.sha256(data).hexdigest() != _text(entry.get("pdf_sha256")):
                why = "pdf-hash-mismatch"
            else:
                line["pdf"] = "일치"
        if why:
            line["reason"] = why
            rep.skipped += 1
            continue
        row = by_doc[doc]
        rid = _text(row.get("raw_signal_id"))
        if rid not in published:              # 공개 여부를 모르면 '안 됐다'로 보지 않는다
            line["reason"] = "published-unknown"
            rep.skipped += 1
            continue
        new, n_obs, reason = plan_doc(row, entry, published=published[rid])
        line["reason"] = reason
        if new is None:
            rep.unchanged += reason == "unchanged"
            rep.skipped += reason != "unchanged"
            continue
        raw = _loads(row.get("raw_json"))
        line["observations"] = n_obs
        line["date"] = f"{_text(raw.get('record_date')) or '-'} → {new[DATE_KEY]['date']}"
        rep.planned += 1
        rep.observations += n_obs
        rep.dates_set += raw.get(DATE_KEY) != new[DATE_KEY]
        if not apply:
            continue
        import raw_versioning as rv
        try:
            res = replacer(row, new, change_kind="repair", changed_by=rv.run_label(CHANGED_BY),
                           diff_summary={"source": _text(entry.get("read_method")), "observations": n_obs, "inspection_date": True})
        except rv.ApplyVersionError as exc:
            line["reason"] = exc.status
            rep.conflict += exc.status == "conflict"
            rep.errors.append(f"{doc}: apply_version {exc.status}")
            continue
        status = _text(res.get("status"))
        line["result"] = status
        rep.unchanged += status == "unchanged"
        rep.applied += status != "unchanged"
        if published[rid] and patch_dates is not None:
            try:
                rep.findings_dates_patched += patch_dates(rid, new[DATE_KEY]["date"])
            except Exception as exc:  # noqa: BLE001 — 원천은 이미 바뀌었다. 재실행하면 이어진다
                rep.errors.append(f"{doc}: findings 실사일 {type(exc).__name__}")
    return rep


def markdown(rep: Report) -> str:
    out = [f"# 483 사람 관찰 넣기 {rep.mode}", "",
           f"- 쓸 문서 {rep.planned} · 관찰 {rep.observations} · 실사일 {rep.dates_set} · 적용 {rep.applied} · "
           f"같음 {rep.unchanged} · 건너뜀 {rep.skipped} · 충돌 {rep.conflict} · FDA 요청 {rep.pdf_fetched}", "",
           "| 문서 | 관찰 | 날짜(목록 → 원본) | 원본 해시 | 사유/결과 |", "|---|---:|---|---|---|"]
    for r in rep.rows:
        out.append(f"| {r['doc']} | {r['observations']} | {r['date'] or '-'} | {r['pdf']} | "
                   f"{r.get('result') or r['reason'] or '-'} |")
    if rep.errors:
        out += ["", "## 오류", *[f"- {e}" for e in rep.errors]]
    return "\n".join(out) + "\n"


def _published_counts(base: str, key: str, raw_ids: list[str]) -> dict[str, int]:
    import findings_supabase_backfill as fsb
    rows = fsb._fetch_all_pages(base, key, "findings", select="finding_id,raw_signal_id", page_size=500,
                                order="finding_id.asc", extra_params={"raw_signal_id": "in.(" + ",".join(raw_ids) + ")"})
    out = {rid: 0 for rid in raw_ids}
    for r in rows:
        out[_text(r.get("raw_signal_id"))] = out.get(_text(r.get("raw_signal_id")), 0) + 1
    return out


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--input", required=True, help=f"입력 JSON({SCHEMA})")
    ap.add_argument("--doc-ids", default="", help="이 문서만(쉼표·공백)")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--pdf-dir", default="", help="받아 둔 원본 폴더(<번호>.pdf)")
    src.add_argument("--fetch-pdf", action="store_true", help=f"원본을 FDA 에서 받아 확인(최대 {MAX_FETCH}건)")
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(기본 미리보기)")
    ap.add_argument("--report", default="")
    ap.add_argument("--markdown", default="")
    args = ap.parse_args(argv)
    if args.apply and not (args.pdf_dir or args.fetch_pdf):
        print("--apply 에는 --pdf-dir 또는 --fetch-pdf 가 필요하다(원본 해시 확인)", file=sys.stderr)
        return 2
    try:
        entries = load_input(args.input)
    except (OSError, ValueError) as exc:
        print(f"입력 오류: {type(exc).__name__}", file=sys.stderr)
        return 2
    wanted = [x for x in re.split(r"[,\s]+", args.doc_ids) if x]
    if wanted:
        entries = [e for e in entries if _text(e.get("document_id")) in wanted]
        if {_text(e.get("document_id")) for e in entries} != set(wanted):
            print("--doc-ids 에 입력에 없는 문서가 있다", file=sys.stderr)
            return 2
    ids = [_text(e.get("document_id")) for e in entries]
    if not all(_DOC_RE.match(i) for i in ids):
        print("document_id 형식 오류", file=sys.stderr)
        return 2
    import os
    base = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or ""
    if not base.startswith("https://") or not key:
        print("SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY 필요", file=sys.stderr)
        return 2
    import findings_supabase_backfill as fsb
    from grm_common import SOURCE_FDA_483
    rows = fsb._fetch_all_pages(base, key, "raw_signals", select=SELECT, page_size=100, order="raw_signal_id.asc",
                                extra_params={"source": f"eq.{SOURCE_FDA_483}",
                                              "document_id": "in.(" + ",".join(ids) + ")"})
    published = _published_counts(base, key, [_text(r["raw_signal_id"]) for r in rows]) if rows else {}
    loader = pdf_from_dir(args.pdf_dir) if args.pdf_dir else None
    replacer = patch_dates = None
    if args.apply:
        from functools import partial

        import backfill_483_obs_split as split
        import raw_versioning as rv
        replacer = partial(rv.replace_raw, base, key)
        patch_dates = partial(split._patch_findings_dates, base, key)
    rep = run(entries, rows, published=published, pdf_loader=loader, fetch_pdf=args.fetch_pdf, apply=args.apply, replacer=replacer,
              patch_dates=patch_dates)
    if args.report:
        Path(args.report).write_text(json.dumps(asdict(rep), ensure_ascii=False, indent=2), encoding="utf-8")
    md = markdown(rep)
    if args.markdown:
        Path(args.markdown).write_text(md, encoding="utf-8")
    print(md)
    return 1 if (rep.errors or rep.conflict) else 0


if __name__ == "__main__":
    raise SystemExit(main())
