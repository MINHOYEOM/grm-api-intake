#!/usr/bin/env python3
"""FDA 483 실사관(`fda483_inspectors`) 재추출 — **저장된 전문**(`fda483_body_full`)만 읽는다(외부 요청 0).

배경(GRM 수집완전성 점검 2026-11-22, 9-3 '483 실사관 176'):
  실사관 빈칸 176행 중 서명란이 있는데 못 뽑은 130행의 원인은 셋이었다.
    R3 OCR 복구(`backfill_483_ocr_recovery._rebuild_item`)가 실사관을 넘기지 않음 · R5 전문 백필
    (`backfill_483_body_full`)이 전문만 쓰고 실사관을 다시 뽑지 않음 · R4 파서가 서명란 형식을 못 읽음.
  R3·R5 는 그 경로가 공통 함수 `collect_fda_483._extract_483_inspectors` 를 부르게 고쳤고, R4 는 그 함수를
  고쳤다. 이 도구는 이미 굳은 행을 같은 함수로 다시 채운다.

대상: source='FDA 483' ∧ 전문 있음 ∧ `fda483_inspectors` 없음/빈 배열 ∧ 범위 밖 표식(`out-of-scope`) 아님.
  `--since`(collected_at 하한)·`--doc-ids` 로 좁힐 수 있다.

안전장치(대표 결정 11-22 — 이름 지어내기·추측·다른 문서에서 빌려오기 금지):
  · 이름은 그 행의 전문 안에 **글자 그대로** 있어야 한다. 공통 함수가 이미 보장하지만 쓰기 직전에
    `_inspector_name_in_text` 로 한 번 더 확인하고, 하나라도 어긋나면 그 행은 쓰지 않는다(`not_verbatim`).
  · 다른 문서·실사관 프로파일·같은 FEI 의 다른 483 을 보는 경로가 없다. `(b)(6)` 가림은 이름이 되지 않는다.
  · 못 뽑은 행은 사유만 남긴다(`no-signature-block`·`redacted`·`ocr-spelling-conflict`·`parser-limit`).
    `absent-in-source` 표식은 사람이 원문 PDF 를 본 행에만 단다 — 이 도구는 달지 않는다.

쓰기(--apply 일 때만):
  ① raw_signals: 새 판 = 지금 raw 그대로 + `fda483_inspectors` 키 하나. `raw_versioning.apply_version`
     (change_kind='repair', expected = 읽을 때의 raw_sha256 — 그사이 바뀌었으면 conflict 로 건너뜀, 옛 판 보관).
  ② findings: 그 raw_signal_id 의 findings 행 중 `inspector_names` 가 빈 배열인 행만 같은 이름으로 PATCH
     (적재 때 raw 에서 복사되는 칸이라 raw 만 고치면 검색·문서 페이지에 안 나온다). 이미 이름이 있는 행은 건드리지 않는다.
  무료 Nano DB — 한 번에 하나, 회차 상한 `--limit`(기본 2,000).

감사 모드(`--audit-filled`, 2026-11-23 비서실 요청):
  이미 실사관이 **채워진** 행도 본다. 저장된 이름 중 하나라도 ① 그 행 전문에 글자 그대로 없거나 ② 이름 문법
  (`_valid_inspector_name` — 직함 낱말 `Team Lead`·`Compliance Officer …` 거부)에 어긋나면 그 행을 **덮어쓰기**
  대상으로 표시하고, 공통 함수 결과로 바꾼다. 결과가 비면 실사관 키를 지우고(빈칸) 사유를 남긴다.
  findings 는 그 문서 행 중 **옛 저장 이름과 같은 값**을 가진 행만 새 값으로 바꾼다. 문제없는 행은 건드리지 않는다.

기본은 dry-run: 행별 전·후 표(문서 id·뽑은 이름·전문 속 위치 발췌)와 남는 행 사유를 JSON·Markdown 으로 쓴다.
`--rows-json` 은 DB 대신 미리 받아 둔 행(raw_signal_id·document_id·body·…)으로 dry-run 한다(자격증명 불필요).
`--names-json PATH` 는 검증한 이름 목록({"fill": {"문서 id": ["이름", ...]}})을 사용한다.
모든 입력 행의 전문에서 이름을 문자 그대로 확인한 뒤에만 적용한다. `--overwrite` 는 채워진 행도 교체한다.
환경변수: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY (값은 로그에 남기지 않는다).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import collect_fda_483 as fda483

SOURCE_FDA_483 = "FDA 483"
BODY_KEY = "fda483_body_full"
INSPECTORS_KEY = "fda483_inspectors"
OUT_OF_SCOPE = "out-of-scope"
CHANGED_BY = "backfill_483_inspectors_from_body"
SELECT_COLUMNS = "raw_signal_id,document_id,collected_at,raw_json,row_json,raw_sha256"
DEFAULT_LIMIT = 2000
_EXCERPT_PAD = 60
_SIGNATURE_RE = re.compile(r"EMPLOYEE\(S\) SIGNATURE|Investigator")   # 보고서 9-3 의 서명란 정의


@dataclass
class Report:
    mode: str = "dry-run"
    scanned: int = 0
    targets: int = 0
    with_signature_block: int = 0
    extracted: int = 0
    extracted_with_signature_block: int = 0
    not_verbatim: int = 0           # 안전장치에 걸린 행(0 이어야 한다)
    reasons: dict[str, int] = field(default_factory=dict)
    reasons_with_signature_block: dict[str, int] = field(default_factory=dict)
    applied: int = 0
    unchanged: int = 0
    conflict: int = 0
    findings_rows_patched: int = 0
    # 감사 모드 — 이미 채워진 행
    audited: int = 0                # 점검한 채워진 행
    audit_ok: int = 0               # 저장 이름이 전부 전문에 글자 그대로 있고 문법도 맞음
    overwrite: int = 0              # 덮어쓰기 대상(틀린 저장 이름 있음)
    overwrite_to_empty: int = 0     # 그중 공통 함수도 못 뽑아 빈칸이 되는 행
    errors: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    audit_rows: list[dict[str, Any]] = field(default_factory=list)   # 덮어쓰기 대상만
    extend: int = 0                 # 감사 모드 — 저장 이름은 맞고, 지금 규칙이 같은 전문에서 이름을 더 뽑는 행
    extend_rows: list[dict[str, Any]] = field(default_factory=list)
    rule_diff_rows: list[dict[str, Any]] = field(default_factory=list)  # 옛 직함 규칙 대 새 규칙 결과가 다른 행
    findings_stale: list[dict[str, Any]] = field(default_factory=list)   # raw 를 바꾼 뒤에도 옛 이름이 남은 findings 행(문서·행·종류)
    extend_needs_eye: list[dict[str, Any]] = field(default_factory=list)  # 덧붙이려다 규칙을 못 넘어 채우지 않은 이름
    stored_needs_eye: list[dict[str, Any]] = field(default_factory=list)  # 감사 — 저장 이름 중 '1번만·다른 문서에 없음'(영향 측정)


def _loads(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def row_body(row: dict[str, Any]) -> str:
    """행의 저장 전문 — DB 행이면 raw_json 안, 미리 받은 행이면 body 칸."""
    if "body" in row:
        return str(row.get("body") or "")
    return str(_loads(row.get("raw_json")).get(BODY_KEY) or "")


def stored_names(row: dict[str, Any]) -> list[str]:
    """지금 저장된 실사관 이름 — DB 행이면 raw_json 안, 미리 받은 행이면 insp 칸."""
    value = row.get("insp") if "body" in row else _loads(row.get("raw_json")).get(INSPECTORS_KEY)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = []
    if not isinstance(value, list):
        return []
    return [str(n).strip() for n in value if n is not None and str(n).strip()]


def _status(row: dict[str, Any]) -> str:
    return str(row.get("st") or "") if "body" in row \
        else str(_loads(row.get("raw_json")).get("fda483_text_status") or "")


def human_locked(row: dict[str, Any]) -> bool:
    """[11-26] 사람이 원본 PDF 이미지로 확인한 행 — `apply_483_human_verdicts` 가 단 기록·표식.
    이 행은 채우기·감사 어느 쪽 대상도 아니다: 사람 판독 이름은 글자층(OCR)과 철자가 달라(실측: 글자층이 'm' 을 'nn' 으로 읽은 이름)
    감사가 '전문에 글자 그대로 없음' 으로 OCR 결과로 덮어쓰고, 서명 가림 행(`absent-in-source`)은 영원히 빈칸이다."""
    if "body" in row:
        return bool(row.get("lock"))
    raw = _loads(row.get("raw_json"))
    check = raw.get("fda483_inspectors_check")
    return (raw.get("fda483_inspectors_status") == "absent-in-source"
            or (isinstance(check, dict) and check.get("method") in ("human-pdf-image", "ocr-signature-crosscheck")))


def is_target(row: dict[str, Any]) -> bool:
    """채우기 대상 — 전문 있음 ∧ 실사관 없음 ∧ 범위 밖 아님 ∧ 사람 확인 행 아님."""
    return (bool(row_body(row)) and not stored_names(row) and _status(row) != OUT_OF_SCOPE
            and not human_locked(row))


def is_audit_target(row: dict[str, Any]) -> bool:
    """감사 대상 — 전문 있음 ∧ 실사관 **있음** ∧ 범위 밖 아님 ∧ 사람 확인 행 아님."""
    return (bool(row_body(row)) and bool(stored_names(row)) and _status(row) != OUT_OF_SCOPE
            and not human_locked(row))


def bad_stored_names(names: list[str], body: str) -> list[dict[str, str]]:
    """저장 이름 중 틀린 것 — 전문에 글자 그대로 없음(`not-in-body`) 또는 이름 문법 위반(`not-a-name`)."""
    bad = []
    for n in names:
        if not fda483._inspector_name_in_text(n, body):
            bad.append({"name": n, "why": "not-in-body"})
        elif not fda483._valid_inspector_name(n, allow_caps=True, max_tokens=5):
            bad.append({"name": n, "why": "not-a-name"})
    return bad


def name_excerpt(body: str, name: str) -> str:
    """이름이 전문 어디에 있는지 — 첫 등장 위치 앞뒤 발췌(개행은 ⏎). 사람이 대조할 근거."""
    toks = name.split(" ")
    m = re.search(r"(?<![A-Za-z])" + r"\s+".join(re.escape(t) for t in toks) + r"(?![A-Za-z])", body)
    if not m:
        return ""
    s, e = max(0, m.start() - _EXCERPT_PAD), min(len(body), m.end() + _EXCERPT_PAD)
    return f"@{m.start()}: " + body[s:e].replace("\r", "").replace("\n", "⏎")


def signature_excerpt(body: str) -> str:
    """이름을 못 뽑은 행 — 첫 서명란 뒤 발췌(사람 확인용)."""
    m = re.search(r"EMPLOYEE\(S\) SIGNATURE|SEE REVERSE|Investigator", body)
    if not m:
        return ""
    return f"@{m.start()}: " + body[m.start():m.start() + 2 * _EXCERPT_PAD + 40].replace("\n", "⏎")


def evaluate(row: dict[str, Any]) -> dict[str, Any]:
    """한 행 → 표 한 줄. 이름은 공통 함수로만 뽑고, 쓰기 전 글자 그대로 검사를 다시 한다."""
    body = row_body(row)
    names, reason = fda483._extract_483_inspectors_detail(body)
    verbatim = all(fda483._inspector_name_in_text(n, body) for n in names)
    out = {
        "raw_signal_id": str(row.get("raw_signal_id") or ""),
        "document_id": str(row.get("document_id") or ""),
        "signature_block": bool(_SIGNATURE_RE.search(body)),
        "before": [],
        "after": names if verbatim else [],
        "reason": reason if verbatim else "not-verbatim",
        "evidence": [name_excerpt(body, n) for n in names] if verbatim else [],
    }
    if not out["after"]:
        out["evidence"] = [signature_excerpt(body)]
    return out


def audit(row: dict[str, Any]) -> dict[str, Any] | None:
    """채워진 행 감사 → 덮어쓰기 대상이면 표 한 줄, 문제없으면 None."""
    body = row_body(row)
    before = stored_names(row)
    bad = bad_stored_names(before, body)
    if not bad:
        return None
    line = evaluate(row)
    line.update(before=before, bad=bad, action="overwrite")
    return line


# ── 새로 채울 이름 점검(needs-eye) ────────────────────────────────────────────
# [12-24] 전문 소급이 채운 이름 중 'Rachael A Molliver'(원문 서명란은 Moliver)가 틀렸다. 틀린 이름은 전부
# '전문에서 1번만 나오고 다른 문서 명단에도 없는' 이름이었다(맞는 새 이름은 4~14번 나옴). 그런 이름은 채우지 않고
# 사람이 원문을 보게 남긴다. 한 쪽짜리 문서도 같다(1번만 나오면 채우지 않는다). 명단을 못 읽었으면 아무것도 채우지 않는다.
NEEDS_EYE = "needs-eye"


def norm_name(name: str) -> str:
    """마침표·대소문자·공백을 무시한 비교 키."""
    return " ".join(re.sub(r"[^a-z\- ]", "", str(name).lower().replace(".", "")).split())


def name_occurrences(name: str, body: str) -> int:
    """전문에 이 이름이 **같은 표기**(마침표·대소문자 무시, 토큰 사이 공백·개행 허용)로 몇 번 나오나."""
    toks = [t.rstrip(".") for t in str(name).split() if t.rstrip(".")]
    if not toks:
        return 0
    rx = r"(?<![A-Za-z])" + r"\.?\s+".join(re.escape(t) for t in toks) + r"\.?(?![A-Za-z])"
    return len(re.findall(rx, body or "", flags=re.I))


def build_roster(entries: Any) -> dict[str, set[str]]:
    """(문서 id, 이름 목록) 들 → {비교 키: 그 이름이 있는 문서 id 집합}."""
    roster: dict[str, set[str]] = {}
    for doc, names in entries:
        for n in names or []:
            if str(n).strip():
                roster.setdefault(norm_name(str(n)), set()).add(str(doc))
    return roster


def vet_new_names(names: list[str], body: str, doc_id: str, roster: dict[str, set[str]] | None
                  ) -> tuple[list[str], list[dict[str, Any]]]:
    """(채울 이름, needs-eye 항목). 채우는 조건: 전문에 같은 표기로 2번 이상 ∨ 다른 문서 명단에 이미 있음.
    roster 가 None(명단 조회 실패)이면 아무것도 채우지 않는다."""
    ok: list[str] = []
    eye: list[dict[str, Any]] = []
    for n in names:
        count = name_occurrences(n, body)
        others = (roster or {}).get(norm_name(n), set()) - {doc_id}
        if roster is None:
            eye.append({"document_id": doc_id, "name": n, "count": count, "reason": "roster-unavailable"})
        elif count >= 2 or others:
            ok.append(n)
        else:
            eye.append({"document_id": doc_id, "name": n, "count": count, "reason": "single-mention-not-in-roster"})
    return ok, eye


def extension(row: dict[str, Any], roster: dict[str, set[str]] | None = None) -> dict[str, Any] | None:
    """채워진 행 확장 — 저장 이름은 전부 맞는데 지금 규칙이 같은 전문에서 **다른 사람 이름**을 더 뽑으면 표 한 줄.

    저장 이름은 그대로 두고(순서·철자 불변) 뒤에 덧붙일 이름만 낸다. 덧붙일 이름은 전문에 글자 그대로 있어야 하고,
    저장 이름 중 하나와 같은 사람의 다른 철자(근사 중복)로 보이면 버린다 — 철자를 고쳐 쓰지 않는다."""
    body = row_body(row)
    before = stored_names(row)
    if bad_stored_names(before, body):
        return None                                     # 틀린 저장 이름이 있으면 덮어쓰기 쪽 일
    names, reason = fda483._extract_483_inspectors_detail(body)
    if reason != fda483.INSPECTORS_OK:
        return None
    have = {fda483._inspector_key(n) for n in before}
    extras = []
    for n in names:
        if fda483._inspector_key(n) in have or not fda483._inspector_name_in_text(n, body):
            continue
        if not fda483._inspector_names_are_consistent(before + extras + [n]):
            continue                                    # 같은 사람의 다른 철자 — 덧붙이지 않는다
        extras.append(n)
    if not extras:
        return None
    doc = str(row.get("document_id") or "")
    vetted = []
    for n in extras:       # 새 이름 점검 규칙(전문 2번 이상 ∨ 다른 문서 명단에 있음)을 덧붙일 이름마다 대 본다
        ok, _eye = vet_new_names([n], body, doc, roster if roster is not None else {})
        vetted.append({"name": n, "count": name_occurrences(n, body), "ok": bool(ok)})
    return {"raw_signal_id": str(row.get("raw_signal_id") or ""), "document_id": doc,
            "signature_block": bool(_SIGNATURE_RE.search(body)), "before": before, "after": before + extras,
            "added": extras, "vetted": vetted, "reason": "extend", "action": "extend", "bad": [],
            "evidence": [name_excerpt(body, n) for n in extras]}


@contextlib.contextmanager
def old_title_rules():
    """직함 규칙을 `Generic Drug User Fee` 추가 **이전** 모양으로 잠시 되돌린다(옛 대 새 비교 전용)."""
    keep = (fda483._INSPECTOR_EXT_CANDIDATE_RE, fda483._INSPECTOR_EFORM_RE)
    fda483._INSPECTOR_EXT_CANDIDATE_RE, fda483._INSPECTOR_EFORM_RE = \
        fda483._build_inspector_title_regexes(fda483._INSPECTOR_TITLE_EXT_BASE_RX)
    try:
        yield
    finally:
        fda483._INSPECTOR_EXT_CANDIDATE_RE, fda483._INSPECTOR_EFORM_RE = keep


def rule_diff(row: dict[str, Any]) -> dict[str, Any] | None:
    """같은 전문에 옛 규칙·새 규칙을 대 보고 이름이 늘거나 바뀌거나 사라진 행만 표 한 줄(저장값과 무관)."""
    body = row_body(row)
    new_names, new_reason = fda483._extract_483_inspectors_detail(body)
    with old_title_rules():
        old_names, old_reason = fda483._extract_483_inspectors_detail(body)
    if old_names == new_names and old_reason == new_reason:
        return None
    return {"document_id": str(row.get("document_id") or ""), "stored": stored_names(row),
            "old": old_names, "old_reason": old_reason, "new": new_names, "new_reason": new_reason,
            "gained": [n for n in new_names if n not in old_names],
            "lost": [n for n in old_names if n not in new_names]}


def _apply_one(row: dict[str, Any], line: dict[str, Any], rep: Report, *, overwrite: bool,
               applier: Callable[..., dict[str, Any]],
               findings_patcher: Callable[..., tuple[int, str]] | None,
               stale_probe: Callable[[str, list[str]], tuple[list[dict[str, Any]], str]] | None = None) -> None:
    raw = _loads(row.get("raw_json")).copy()
    now = raw.get(INSPECTORS_KEY) or []
    if overwrite:
        if list(now) != list(line["before"]):          # 그사이 바뀌었으면 손대지 않는다
            rep.unchanged += 1
            return
        if line["after"]:
            raw[INSPECTORS_KEY] = list(line["after"])
        else:
            raw.pop(INSPECTORS_KEY, None)               # 빈칸 — 키를 달지 않는 수집기 관례(_to_item)
        diff = {"replaced": INSPECTORS_KEY, "names": len(line["after"]), "source": BODY_KEY}
        if "bad" in line:
            diff.update(removed=[b["name"] for b in line["bad"]],
                        why=sorted({b["why"] for b in line["bad"]}), audit=True)
    else:
        if now:                                         # 그사이 채워졌으면 덮지 않는다
            rep.unchanged += 1
            return
        raw[INSPECTORS_KEY] = list(line["after"])
        diff = {"added": [INSPECTORS_KEY], "names": len(line["after"]), "source": BODY_KEY}
    import raw_versioning as rv
    raw_text, sha = rv.canonical_raw(raw)
    record = {"raw_json": raw_text, "raw_sha256": sha, "row_json": str(row.get("row_json") or "")}
    result = applier(raw_signal_id=line["raw_signal_id"],
                     expected_raw_sha256=str(row.get("raw_sha256") or ""),
                     record=record, change_kind="repair", changed_by=CHANGED_BY, diff_summary=diff)
    status = str(result.get("status") or "error")
    if status == "applied":
        rep.applied += 1
        if findings_patcher is not None:
            if overwrite:
                n, err = findings_patcher(line["raw_signal_id"], list(line["after"]),
                                          only_value=list(line["before"]))
            else:
                n, err = findings_patcher(line["raw_signal_id"], list(line["after"]))
            rep.findings_rows_patched += n
            if err:
                rep.errors.append(f"findings({line['document_id']}):{err}")
            if stale_probe is not None:
                # [12-24] raw 가 바뀐 뒤에도 옛 이름이 남은 findings 행 — 조용히 넘기지 않고 세어 보고서에 드러낸다.
                # 자동 교체는 '옛 값이 직전 raw 값과 같은 행'(only_value)·빈 행에만 걸리고, 그 밖의 행은 사람 확인 몫이다.
                stale, serr = stale_probe(line["raw_signal_id"], list(line["after"]))
                if serr:
                    rep.errors.append(f"findings_stale({line['document_id']}):{serr}")
                if stale:
                    rep.findings_stale.append({"document_id": line["document_id"],
                                               "raw_signal_id": line["raw_signal_id"],
                                               "raw_names": list(line["after"]), "rows": stale})
    elif status == "unchanged":
        rep.unchanged += 1
    elif status == "conflict":
        rep.conflict += 1
    else:
        rep.errors.append(f"apply({line['document_id']}):{result.get('error') or status}")


def run(rows: list[dict[str, Any]], *, apply: bool, limit: int = DEFAULT_LIMIT,
        applier: Callable[..., dict[str, Any]] | None = None,
        findings_patcher: Callable[..., tuple[int, str]] | None = None,
        audit_filled: bool = False,
        stale_probe: Callable[[str, list[str]], tuple[list[dict[str, Any]], str]] | None = None) -> Report:
    rep = Report(mode="apply" if apply else "dry-run")
    targets, filled = [], []
    roster = build_roster((r.get("document_id"), stored_names(r)) for r in rows) if audit_filled else None
    for row in rows:
        rep.scanned += 1
        if audit_filled and row_body(row) and _status(row) != OUT_OF_SCOPE and not human_locked(row):
            diff = rule_diff(row)
            if diff:
                rep.rule_diff_rows.append(diff)
        if is_target(row):
            targets.append(row)
        elif audit_filled and is_audit_target(row):
            filled.append(row)
    targets = targets[:limit] if limit else targets
    rep.targets = len(targets)
    for row in filled:
        eye = vet_new_names(stored_names(row), row_body(row), str(row.get("document_id") or ""), roster)[1]
        rep.stored_needs_eye.extend(eye)
    for row in filled:
        rep.audited += 1
        line = audit(row)
        if line is None:
            ext = extension(row, roster)
            if ext is None:
                rep.audit_ok += 1
                continue
            rep.extend += 1
            rep.extend_rows.append(ext)
            held = [v for v in ext["vetted"] if not v["ok"]]
            for v in held:      # 덧붙이기 실행에도 새 이름 점검 규칙 — 못 넘는 이름은 채우지 않고 needs-eye 로 남긴다
                rep.extend_needs_eye.append({"document_id": ext["document_id"], "name": v["name"],
                                             "count": v["count"], "reason": "single-mention-not-in-roster"})
            if apply:
                passed = [v["name"] for v in ext["vetted"] if v["ok"]]
                if passed:
                    to_write = dict(ext, added=passed, after=ext["before"] + passed)
                    _apply_one(row, to_write, rep, overwrite=True, applier=applier,
                               findings_patcher=findings_patcher, stale_probe=stale_probe)
            continue
        rep.overwrite += 1
        rep.overwrite_to_empty += not line["after"]
        if line["reason"] == "not-verbatim":
            rep.not_verbatim += 1
        rep.audit_rows.append(line)
        if apply and line["reason"] != "not-verbatim":
            _apply_one(row, line, rep, overwrite=True, applier=applier,
                       findings_patcher=findings_patcher, stale_probe=stale_probe)
    for row in targets:
        line = evaluate(row)
        rep.rows.append(line)
        sig = line["signature_block"]
        rep.with_signature_block += sig
        if line["reason"] == "not-verbatim":
            rep.not_verbatim += 1
        if line["after"]:
            rep.extracted += 1
            rep.extracted_with_signature_block += sig
        else:
            rep.reasons[line["reason"]] = rep.reasons.get(line["reason"], 0) + 1
            if sig:
                rep.reasons_with_signature_block[line["reason"]] = \
                    rep.reasons_with_signature_block.get(line["reason"], 0) + 1
        if not apply or not line["after"]:
            continue
        _apply_one(row, line, rep, overwrite=False, applier=applier,
                   findings_patcher=findings_patcher, stale_probe=stale_probe)
    return rep


def run_names(rows: list[dict[str, Any]], fill: dict[str, list[str]], *, apply: bool,
              overwrite: bool = False, limit: int = DEFAULT_LIMIT,
              applier: Callable[..., dict[str, Any]] | None = None,
              findings_patcher: Callable[..., tuple[int, str]] | None = None,
              stale_probe: Callable[[str, list[str]], tuple[list[dict[str, Any]], str]] | None = None) -> Report:
    """입력 전체를 검증한 뒤 기존 버전 저장 경로로 반영한다."""
    rep = Report(mode="apply" if apply else "dry-run", scanned=len(rows), targets=len(fill))
    by_doc: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_doc.setdefault(row.get("document_id"), []).append(row)

    changes = []
    for doc, names in fill.items():
        if not isinstance(names, list) or not names or any(
                not isinstance(name, str) or not name.strip() for name in names):
            rep.errors.append(f"{doc}: invalid-names (비어 있지 않은 문자열 배열 필요)")
            continue
        matches = by_doc.get(doc, [])
        if len(matches) != 1:
            reason = "missing-document" if not matches else "ambiguous-document"
            rep.errors.append(f"{doc}: {reason}")
            continue
        row = matches[0]
        raw = _loads(row.get("raw_json"))
        body = raw.get(BODY_KEY) if "raw_json" in row else row.get("body")
        if not isinstance(body, str) or not body.strip():
            rep.errors.append(f"{doc}: missing-body")
            continue
        missing = [n for n in names if not fda483._inspector_name_in_text(n, body, exact=True)]
        if missing:
            rep.not_verbatim += 1
            rep.errors.append(f"{doc}: not-verbatim {json.dumps(missing, ensure_ascii=False)}")
            continue

        stored = (raw.get(INSPECTORS_KEY) or []) if "raw_json" in row else stored_names(row)
        before = stored if isinstance(stored, list) else [stored]
        reason = "names-json"
        if _status(row) == OUT_OF_SCOPE:
            reason = OUT_OF_SCOPE
        elif before and not overwrite:
            reason = "already-filled"
        elif not isinstance(stored, list):
            rep.errors.append(f"{doc}: invalid-stored-names")
            continue
        elif before == names:
            reason = "unchanged"
        changed = reason == "names-json"
        sig = bool(_SIGNATURE_RE.search(body))
        line = {"raw_signal_id": str(row.get("raw_signal_id") or ""), "document_id": doc,
                "signature_block": sig, "before": before, "after": names if changed else before,
                "reason": reason, "evidence": [f"@{body.index(n)}" for n in names] if changed else []}
        rep.rows.append(line)
        rep.with_signature_block += sig
        if changed:
            rep.extracted += 1
            rep.extracted_with_signature_block += sig
            changes.append((row, line))
        else:
            rep.unchanged += 1
            rep.reasons[reason] = rep.reasons.get(reason, 0) + 1
            if sig:
                rep.reasons_with_signature_block[reason] = rep.reasons_with_signature_block.get(reason, 0) + 1

    if limit and len(changes) > limit:
        rep.errors.append(f"limit-exceeded: {len(changes)} > {limit}")
    if apply and not rep.errors:
        for row, line in changes:
            _apply_one(row, line, rep, overwrite=bool(line["before"]), applier=applier,
                       findings_patcher=findings_patcher, stale_probe=stale_probe)
    return rep


# ── Supabase ─────────────────────────────────────────────────────────────────

def fetch_rows(base_url: str, service_key: str, *, since: str = "",
               doc_ids: list[str] | None = None, include_bodyless: bool = False) -> list[dict[str, Any]]:
    import findings_supabase_backfill as fsb
    extra: dict[str, str] = {"source": f"eq.{SOURCE_FDA_483}"}
    if not include_bodyless:
        extra["raw_json"] = f"like.*{BODY_KEY}*"
    if since:
        extra["collected_at"] = f"gte.{since}"
    if doc_ids:
        extra["document_id"] = "in.(" + ",".join(doc_ids) + ")"
    return fsb._fetch_all_pages(base_url, service_key, "raw_signals", select=SELECT_COLUMNS,
                                page_size=200, order="raw_signal_id.asc", extra_params=extra)


def patch_empty_findings(base_url: str, service_key: str, raw_signal_id: str,
                         names: list[str], *, only_value: list[str] | None = None) -> tuple[int, str]:
    """그 문서의 findings 행 중 inspector_names 가 빈 배열인 행만 채운다. (갱신 행 수, 오류 요약).

    `only_value`(감사 덮어쓰기) — 빈 배열 대신 **옛 저장 이름과 같은 값**인 행만 바꾼다."""
    import requests
    import findings_supabase_backfill as fsb
    match = json.dumps(only_value if only_value is not None else [], ensure_ascii=False,
                       separators=(",", ":"))
    try:
        resp = requests.patch(
            f"{base_url}/rest/v1/findings",
            params={"raw_signal_id": f"eq.{raw_signal_id}", "inspector_names": f"eq.{match}"},
            json={"inspector_names": names},
            headers={"apikey": service_key, "Authorization": f"Bearer {service_key}",
                     "Content-Type": "application/json", "Prefer": "return=representation"},
            timeout=fsb.DEFAULT_TIMEOUT_SECONDS)
    except requests.exceptions.RequestException as exc:
        return 0, type(exc).__name__
    if resp.status_code >= 400:
        return 0, f"http_{resp.status_code}"
    try:
        data = resp.json()
    except ValueError:
        return 0, ""
    return (len(data) if isinstance(data, list) else 0), ""


# ── 보고 ─────────────────────────────────────────────────────────────────────

# ── findings 를 raw 이름에 맞춘다(--sync-findings-from-raw) ───────────────────────

def fetch_findings_names(base_url: str, service_key: str, raw_signal_id: str) -> tuple[list[dict[str, Any]], str]:
    import requests
    import findings_supabase_backfill as fsb
    try:
        resp = requests.get(
            f"{base_url}/rest/v1/findings",
            params={"raw_signal_id": f"eq.{raw_signal_id}", "select": "finding_id,inspector_names", "limit": "1000"},
            headers={"apikey": service_key, "Authorization": f"Bearer {service_key}"},
            timeout=fsb.DEFAULT_TIMEOUT_SECONDS)
    except requests.exceptions.RequestException as exc:
        return [], type(exc).__name__
    if resp.status_code >= 400:
        return [], f"http_{resp.status_code}"
    try:
        data = resp.json()
    except ValueError:
        return [], "bad_json"
    return (data if isinstance(data, list) else []), ""


def patch_findings_exact(base_url: str, service_key: str, finding_ids: list[str], old: list[str],
                         new: list[str]) -> tuple[int, str]:
    """`finding_ids` 중 inspector_names 가 **옛 값과 정확히 같은** 행만 새 값으로 바꾼다. (갱신 행 수, 오류 요약)."""
    import requests
    import findings_supabase_backfill as fsb
    match = json.dumps(old, ensure_ascii=False, separators=(",", ":"))
    try:
        resp = requests.patch(
            f"{base_url}/rest/v1/findings",
            params={"finding_id": "in.(" + ",".join(finding_ids) + ")", "inspector_names": f"eq.{match}"},
            json={"inspector_names": new},
            headers={"apikey": service_key, "Authorization": f"Bearer {service_key}",
                     "Content-Type": "application/json", "Prefer": "return=representation"},
            timeout=fsb.DEFAULT_TIMEOUT_SECONDS)
    except requests.exceptions.RequestException as exc:
        return 0, type(exc).__name__
    if resp.status_code >= 400:
        return 0, f"http_{resp.status_code}"
    try:
        data = resp.json()
    except ValueError:
        return 0, ""
    return (len(data) if isinstance(data, list) else 0), ""


def names_sha256(names: Any) -> str:
    """이름 목록의 지문 — 공개 실행 기록에 회사 사람 이름이 남지 않게 보관본·보고서는 이 값으로만 옛 이름을 가리킨다."""
    import hashlib
    return hashlib.sha256(json.dumps(names, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def sync_findings_from_raw(rows: list[dict[str, Any]], backup: list[dict[str, Any]], doc_ids: list[str], *,
                           apply: bool,
                           fetch_findings: Callable[[str], tuple[list[dict[str, Any]], str]],
                           patcher: Callable[[list[str], list[str], list[str]], tuple[int, str]] | None) -> dict[str, Any]:
    """보관본대로 findings 를 raw 이름에 맞춘다. 기본은 미리보기. **보고서·오류에는 이름을 싣지 않는다**(문서 번호·행 수·지문 앞 8자만).

    보관본 항목 = {doc, fids, rnames(새 raw 이름), old_sha256 | fnames(옛 이름 — 있으면 지문으로 바꿔 쓴다)}.
    ① 문서 목록(`doc_ids`)에 든 문서만 ② raw 이름이 보관본의 rnames 와 같을 때만 ③ findings 행은 id 가 보관본에 있고
    **현재 이름의 지문이 old_sha256 과 같을 때만** 바꾼다(바꿀 때 조건엔 방금 읽은 현재 값을 그대로 쓴다).
    적용 뒤 같은 행을 다시 읽어 raw 와 다른 행 수를 센다."""
    by_doc = {r.get("document_id"): r for r in rows}
    entries: dict[str, list[dict[str, Any]]] = {}
    for e in backup:                        # 한 문서에 옛 이름 목록이 둘 이상이면 그룹마다 한 항목
        entries.setdefault(e["doc"], []).append(e)
    out: dict[str, Any] = {"mode": "apply" if apply else "preview", "docs": [], "errors": [],
                           "expected_rows": 0, "matching_rows": 0, "patched_rows": 0, "remaining_mismatch": 0}
    pairs = []
    for doc in doc_ids:
        if doc not in entries:
            out["errors"].append(f"{doc}: not-in-backup"); continue
        pairs.extend((doc, e) for e in entries[doc])
    for doc, e in pairs:
        row = by_doc.get(doc)
        if row is None:
            out["errors"].append(f"{doc}: missing-document"); continue
        old_sha = str(e.get("old_sha256") or names_sha256(e.get("fnames")))
        raw_now = stored_names(row)
        line: dict[str, Any] = {"document_id": doc, "old_sha8": old_sha[:8], "expected": len(e["fids"])}
        out["docs"].append(line)
        out["expected_rows"] += len(e["fids"])
        if list(raw_now) != list(e["rnames"]):
            line["skip"] = "raw-changed"; out["errors"].append(f"{doc}: raw-changed"); continue
        found, err = fetch_findings(str(row.get("raw_signal_id") or e.get("rsid") or ""))
        if err:
            line["skip"] = err; out["errors"].append(f"{doc}: findings-read {err}"); continue
        cur = {str(f.get("finding_id")): f.get("inspector_names") for f in found}
        match = [i for i in e["fids"] if i in cur and names_sha256(cur[i]) == old_sha]
        synced = [i for i in e["fids"] if cur.get(i) == raw_now]
        drift = [i for i in e["fids"] if i not in match and i not in synced]
        line.update(matching=len(match), already_synced=len(synced), drifted=len(drift))
        out["matching_rows"] += len(match)
        if drift:
            out["errors"].append(f"{doc}: drifted {len(drift)}행(옛 값도 raw 값도 아님 — 건드리지 않음)")
        if apply and match and patcher is not None:
            n, perr = patcher(match, list(cur[match[0]]), list(raw_now))
            line["patched"] = n; out["patched_rows"] += n
            if perr:
                out["errors"].append(f"{doc}: patch {perr}")
            after, aerr = fetch_findings(str(row.get("raw_signal_id") or e.get("rsid") or ""))
            left = [f for f in after if str(f.get("finding_id")) in set(e["fids"]) and f.get("inspector_names") != list(raw_now)]
            line["remaining_mismatch"] = len(left); out["remaining_mismatch"] += len(left)
            if aerr:
                out["errors"].append(f"{doc}: findings-reread {aerr}")
    return out


def stale_kind(findings_names: list[str], raw_names: list[str]) -> str:
    """raw 이름과 다른 findings 행의 종류 — subset(일부만: 120705 형) · other(철자·직함 차이 등)."""
    have = {fda483._inspector_key(n) for n in raw_names}
    return "subset" if findings_names and all(fda483._inspector_key(n) in have for n in findings_names) else "other"


def stale_rows(rows: list[dict[str, Any]], names: list[str]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        cur = r.get("inspector_names")
        if not isinstance(cur, list) or not cur or list(cur) == list(names):
            continue
        out.append({"finding_id": str(r.get("finding_id") or ""), "names": list(cur), "kind": stale_kind(list(cur), names)})
    return out


def probe_stale_findings(base_url: str, service_key: str, raw_signal_id: str,
                         names: list[str]) -> tuple[list[dict[str, Any]], str]:
    """raw 를 `names` 로 바꾼 뒤에도 그 raw 의 공개(ok) findings 중 **이름이 있는데 raw 와 다른** 행. 읽기 전용.

    (행 목록 [{finding_id, names, kind}], 오류 요약). 이름이 빈 행은 patch_empty_findings 몫이라 세지 않는다."""
    import requests
    import findings_supabase_backfill as fsb
    try:
        resp = requests.get(
            f"{base_url}/rest/v1/findings",
            params={"raw_signal_id": f"eq.{raw_signal_id}", "scope_status": "eq.ok",
                    "select": "finding_id,inspector_names", "limit": "1000"},
            headers={"apikey": service_key, "Authorization": f"Bearer {service_key}"},
            timeout=fsb.DEFAULT_TIMEOUT_SECONDS)
    except requests.exceptions.RequestException as exc:
        return [], type(exc).__name__
    if resp.status_code >= 400:
        return [], f"http_{resp.status_code}"
    try:
        data = resp.json()
    except ValueError:
        return [], "bad_json"
    return stale_rows(data if isinstance(data, list) else [], names), ""


def markdown(rep: Report) -> str:
    lines = [f"# 483 실사관 재추출 {rep.mode} — 저장 전문 {rep.targets}행", "",
             f"- 서명란 있음 {rep.with_signature_block}행 → 채움 {rep.extracted_with_signature_block} · "
             f"남음 {rep.with_signature_block - rep.extracted_with_signature_block} "
             f"{rep.reasons_with_signature_block}",
             f"- 전체 채움 {rep.extracted}/{rep.targets} · 남음 사유 {rep.reasons}",
             f"- 안전장치(전문에 글자 그대로 없는 이름) 걸린 행: {rep.not_verbatim}", "",
             "| 문서 | 서명란 | 전 | 후(뽑은 이름) | 사유 | 전문 속 위치 발췌 |",
             "|---|---|---|---|---|---|"]
    for r in rep.rows:
        ev = " / ".join(e for e in r["evidence"] if e).replace("|", "¦")
        before, after = (", ".join(map(str, r[key])).replace("|", "¦").replace("\r", "␍").replace("\n", "⏎")
                         for key in ("before", "after"))
        lines.append(f"| {r['document_id']} | {'있음' if r['signature_block'] else '없음'} | {before or '(빈칸)'} | "
                     f"{after or '—'} | {r['reason']} | {ev} |")
    if rep.audited:
        lines += ["", f"## ⚠ 덮어쓰기 대상 — 이미 채워진 행 감사 {rep.audited}행 중 {rep.overwrite}행",
                  f"(문제없음 {rep.audit_ok} · 덮어쓰면 빈칸이 되는 행 {rep.overwrite_to_empty})", "",
                  "| 문서 | 지금 저장된 이름 | 틀린 이름(왜) | 바꿀 값 | 사유 | 전문 속 위치 발췌 |",
                  "|---|---|---|---|---|---|"]
        for r in rep.audit_rows:
            ev = " / ".join(e for e in r["evidence"] if e).replace("|", "¦")
            bad = ", ".join(f"{b['name']}({b['why']})" for b in r["bad"])
            lines.append(f"| **{r['document_id']}** | {', '.join(r['before'])} | {bad} | "
                         f"{', '.join(r['after']) or '(빈칸)'} | {r['reason']} | {ev} |")
    if rep.extend_rows:
        lines += ["", f"## 이름이 일부만 채워진 행 — 저장 이름은 그대로 두고 뒤에 덧붙일 이름 {rep.extend}행", "",
                  "| 문서 | 지금 저장된 이름 | 덧붙일 이름 | 전문 속 횟수 | 판정 | 전문 속 위치 발췌 |", "|---|---|---|---|---|---|"]
        for r in rep.extend_rows:
            ev = " / ".join(e for e in r["evidence"] if e).replace("|", "¦")
            v = r.get("vetted") or []
            lines.append(f"| **{r['document_id']}** | {', '.join(r['before'])} | {', '.join(r['added'])} | "
                         f"{', '.join(str(x['count']) for x in v)} | "
                         f"{', '.join('덧붙여도 됨' if x['ok'] else '원문 확인 필요' for x in v)} | {ev} |")
    if rep.rule_diff_rows:
        lines += ["", f"## 옛 직함 규칙 대 새 규칙 — 같은 전문에서 결과가 다른 행 {len(rep.rule_diff_rows)}행 "
                      f"(늘어난 이름 {sum(len(r['gained']) for r in rep.rule_diff_rows)} · "
                      f"사라진 이름 {sum(len(r['lost']) for r in rep.rule_diff_rows)})", "",
                  "| 문서 | 저장 | 옛 규칙 결과(사유) | 새 규칙 결과(사유) | 늘어남 | 사라짐 |", "|---|---|---|---|---|---|"]
        for r in rep.rule_diff_rows:
            lines.append(f"| {r['document_id']} | {', '.join(r['stored']) or '(빈칸)'} | "
                         f"{', '.join(r['old']) or '—'} ({r['old_reason']}) | "
                         f"{', '.join(r['new']) or '—'} ({r['new_reason']}) | "
                         f"{', '.join(r['gained']) or '—'} | {', '.join(r['lost']) or '—'} |")
    if rep.extend_needs_eye:
        lines += ["", f"## 덧붙이지 않은 이름(needs-eye) {len(rep.extend_needs_eye)}개 — 전문에 1번만 · 다른 문서에 없음, 원문 확인 뒤에", "",
                  "| 문서 | 이름 | 전문 속 횟수 |", "|---|---|---|"]
        for r in rep.extend_needs_eye:
            lines.append(f"| {r['document_id']} | {r['name']} | {r['count']} |")
    if rep.stored_needs_eye:
        lines += ["", f"## 저장된 이름 중 '전문에 1번만 · 다른 문서에 없음' {len(rep.stored_needs_eye)}개 "
                      "(일일 수집에 같은 규칙을 넣으면 needs-eye 가 될 이름 — 영향 측정)", "",
                  "| 문서 | 이름 | 전문 속 횟수 |", "|---|---|---|"]
        for r in rep.stored_needs_eye:
            lines.append(f"| {r['document_id']} | {r['name']} | {r['count']} |")
    if rep.findings_stale:
        total = sum(len(x["rows"]) for x in rep.findings_stale)
        lines += ["", f"## raw 를 바꿨는데 옛 이름이 남은 findings 행 {total}행 / {len(rep.findings_stale)}문서 (자동 교체 안 함 — 사람 확인)", "",
                  "| 문서 | raw 이름(방금 저장) | 남은 행 수 | 종류 | 남은 이름 |", "|---|---|---|---|---|"]
        for x in rep.findings_stale:
            kinds = sorted({r["kind"] for r in x["rows"]})
            sample = " / ".join(sorted({"; ".join(r["names"]) for r in x["rows"]}))
            lines.append(f"| {x['document_id']} | {'; '.join(x['raw_names'])} | {len(x['rows'])} | {','.join(kinds)} | {sample} |")
    if rep.errors:
        lines += ["", "## 오류", *(f"- {error}" for error in rep.errors)]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):   # Windows cp949 콘솔에서 한글·기호 출력 보호
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(기본 dry-run)")
    ap.add_argument("--rows-json", default="", help="DB 대신 미리 받은 행 JSON 으로 dry-run")
    ap.add_argument("--names-json", type=Path, help="검증된 문서별 실사관 이름 JSON 경로")
    ap.add_argument("--overwrite", action="store_true", help="--names-json 입력으로 이미 채워진 이름도 교체")
    ap.add_argument("--since", default="", help="collected_at 하한(YYYY-MM-DD)")
    ap.add_argument("--doc-ids", default="", help="document_id 목록(쉼표·공백 구분)")
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="회차 상한(무료 Nano — 2,000 이하)")
    ap.add_argument("--report", default="fda483_inspectors_from_body_report.json")
    ap.add_argument("--markdown", default="", help="행별 전·후 표 Markdown 경로")
    ap.add_argument("--audit-filled", action="store_true",
                    help="이미 채워진 행도 감사 — 전문에 없거나 이름이 아닌 저장 이름이 있으면 공통 함수 결과로 덮어씀")
    ap.add_argument("--sync-findings-from-raw", type=Path, metavar="BACKUP_JSON",
                    help="findings 이름을 raw 이름에 맞춘다 — 옛 값 보관본 JSON 경로. --doc-ids 필수, 기본 미리보기(--apply 로 적용)")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    args = ap.parse_args(argv)
    doc_ids = [d for d in re.split(r"[,\s]+", args.doc_ids.strip()) if d]
    if args.sync_findings_from_raw:
        if not doc_ids or args.names_json or args.audit_filled or args.overwrite or args.since or args.rows_json:
            ap.error("--sync-findings-from-raw 는 --doc-ids 와만 쓴다(--names-json·--audit-filled·--overwrite·--since·--rows-json 불가)")
        from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
        creds = resolve_supabase_service_credentials(args)
        base = normalize_supabase_url(creds[0]) if creds else None
        if not creds or base is None:
            print("ERROR: SUPABASE_URL(https)·SUPABASE_SERVICE_ROLE_KEY 가 필요하다", file=sys.stderr)
            return 2
        key = creds[1]
        backup = json.loads(args.sync_findings_from_raw.read_text(encoding="utf-8-sig"))
        rows = fetch_rows(base, key, doc_ids=doc_ids, include_bodyless=True)
        result = sync_findings_from_raw(
            rows, backup, doc_ids, apply=args.apply,
            fetch_findings=lambda rid: fetch_findings_names(base, key, rid),
            patcher=(lambda ids, old, new: patch_findings_exact(base, key, ids, old, new)) if args.apply else None)
        Path(args.report).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"findings 이름 동기화 {result['mode']}: 문서 {len(result['docs'])} · 보관본 행 {result['expected_rows']} · "
              f"옛 값 그대로인 행 {result['matching_rows']} · 적용 {result['patched_rows']} · "
              f"적용 뒤 남은 불일치 {result['remaining_mismatch']} · 오류 {len(result['errors'])}")
        for err in result["errors"]:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1 if result["errors"] else 0
    fill = None
    if args.overwrite and not args.names_json:
        ap.error("--overwrite 에는 --names-json 이 필요하다")
    if args.names_json:
        if args.audit_filled or doc_ids or args.since:
            ap.error("--names-json 은 --audit-filled, --doc-ids, --since 와 함께 쓸 수 없다")
        try:
            data = json.loads(args.names_json.read_text(encoding="utf-8-sig"))
            fill = data.get("fill") if isinstance(data, dict) else None
            if not isinstance(fill, dict) or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", doc) for doc in fill):
                raise ValueError("fill 에 document_id 별 이름 목록이 필요하다")
        except (OSError, ValueError) as exc:
            print(f"ERROR: --names-json: {exc}", file=sys.stderr)
            return 2

    applier = findings_patcher = stale_probe = None
    if args.rows_json:
        if args.apply:
            print("ERROR: --rows-json 은 dry-run 전용이다", file=sys.stderr)
            return 2
        rows = json.loads(Path(args.rows_json).read_text(encoding="utf-8"))
        if doc_ids:
            rows = [r for r in rows if r.get("document_id") in set(doc_ids)]
    else:
        from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
        creds = resolve_supabase_service_credentials(args)
        base = normalize_supabase_url(creds[0]) if creds else None
        if not creds or base is None:
            print("ERROR: SUPABASE_URL(https)·SUPABASE_SERVICE_ROLE_KEY 가 필요하다", file=sys.stderr)
            return 2
        key = creds[1]
        if fill is None:
            rows = fetch_rows(base, key, since=args.since, doc_ids=doc_ids)
        else:
            ids = list(fill)
            rows = []
            for start in range(0, len(ids), 200):
                rows.extend(fetch_rows(base, key, doc_ids=ids[start:start + 200], include_bodyless=True))
        if args.apply:
            import raw_versioning as rv
            applier = lambda **kw: rv.apply_version(base, key, **kw)
            findings_patcher = lambda rid, names, **kw: patch_empty_findings(base, key, rid, names, **kw)
            stale_probe = lambda rid, names: probe_stale_findings(base, key, rid, names)

    if fill is None:
        rep = run(rows, apply=args.apply, limit=args.limit,
                  applier=applier, findings_patcher=findings_patcher, audit_filled=args.audit_filled,
                  stale_probe=stale_probe)
    else:
        rep = run_names(rows, fill, apply=args.apply, overwrite=args.overwrite, limit=args.limit,
                        applier=applier, findings_patcher=findings_patcher, stale_probe=stale_probe)
        if not args.apply:
            print(markdown(rep), end="")
        for error in rep.errors:
            print(f"ERROR: {error}", file=sys.stderr)
    Path(args.report).write_text(json.dumps(asdict(rep), ensure_ascii=False, indent=1), encoding="utf-8")
    if args.markdown:
        Path(args.markdown).write_text(markdown(rep), encoding="utf-8")
    print(f"483 실사관 재추출 {rep.mode}: 대상 {rep.targets} · 서명란 있음 {rep.with_signature_block} "
          f"(채움 {rep.extracted_with_signature_block}) · 전체 채움 {rep.extracted} · 남음 {rep.reasons} "
          f"· 안전장치 {rep.not_verbatim} · 적용 {rep.applied} · 같음 {rep.unchanged} · 충돌 {rep.conflict} "
          f"· findings {rep.findings_rows_patched}행 · 옛 이름 남은 findings {sum(len(x['rows']) for x in rep.findings_stale)}행"
          f"({len(rep.findings_stale)}문서) · 오류 {len(rep.errors)}"
          + (f" · 감사 {rep.audited}(문제없음 {rep.audit_ok} · 덮어쓰기 {rep.overwrite}"
             f" · 그중 빈칸 {rep.overwrite_to_empty})" if args.audit_filled else ""))
    return 1 if rep.errors or rep.not_verbatim else 0


if __name__ == "__main__":
    sys.exit(main())
