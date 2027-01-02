#!/usr/bin/env python3
"""[2026-12-27] findings 상세 칸(detail_text·detail_text_ko)의 좁은 고침 두 가지 — 이름만 가리기 · 상세 칸 비우기.

왜 `findings_detail_apply.py` 와 따로 두나: 그 도구는 새 번역을 통째로 쓰는 길이라 번역 검사(strict)를 통과해야 한다.
옛 번역에 남은 양식 글자 때문에 그 검사에 걸리는 글에서도 개인 이름은 빼야 한다. 검사를 느슨하게 하지 않고, 아래 두
가지만 할 수 있는 더 좁은 길을 따로 둔다. 기존 도구와 검사는 바꾸지 않는다.

항목(translations/detail_edit/*.json 배열의 각 원소). **이름도 원문도 적지 않는다** — 글 번호·지문·글자 위치만. 모르는 칸이
있으면 거부한다.
  이름만 가리기: {"op": "mask_names", "finding_id", "finding_text_md5", "old_detail_md5", "old_detail_ko_md5",
                 "new_detail_md5", "new_detail_ko_md5", "spans": [[시작, 끝], …], "spans_ko": [[시작, 끝], …]}
    새 글은 도구가 라이브 옛 글에서 직접 만든다: 위치의 글자를 [name omitted]/[이름 생략] 으로 바꾸고 나머지는 그대로다.
    그래서 표시 말고 다른 곳이 달라질 수 없다. 만든 글의 지문이 new_*_md5 와 다르면 쓰지 않는다.
  상세 칸 비우기: {"op": "clear_detail", "finding_id", "finding_text_md5", "old_detail_md5", "old_detail_ko_md5"}
    두 칸을 함께 null 로. 승인 명단(translations/detail_hold.json)에 있는 글만 된다. 명단에 없으면 거부한다 — 명단에
    없는 채로 비우면 번역 대기열이 그 글을 다시 집어 원문(이름 포함)을 되살리기 때문이기도 하다.

비움 예외(translations/detail_clear_exceptions.json): 짧아서 낱말 비율로는 본문처럼 보이지만 사람이 읽고 날짜·서명란·이름 표시뿐임을
확인한 글만 적는다 — {finding_id, detail_text_md5, detail_text_ko_md5, reason}. **라이브 두 칸의 지문이 모두 같을 때만** 본문 판정
거부를 넘긴다. 승인 명단·옛 지문 검사는 그대로다. reason 에는 이름·원문을 적지 않는다.

옮겨진 본문 비우기: 상세가 통째로 다른 글(따로 넣은 관찰)의 본문일 때는 예외 항목에 "moved_to": [옮겨 간 글 번호, …] 를
더한다. 이때는 ① 지금 영문·국문 지문이 적힌 값과 같고 ② moved_to 글이 모두 공개(scope ok · rejected 아님) 상태이며
표제나 상세가 있고 ③ 비울 영문의 낱말이 그 글들의 표제·상세에 거의 다(MOVED_MIN_COVERAGE) 있을 때만 비운다. 하나라도
어긋나면 그 글만 쓰지 않고 거부(실패)로 알린다 — 짧은 글 판정으로 되돌아가지 않는다.

거부: 옛 지문이 하나라도 다름 · 위치가 겹치거나 범위 밖 · 한 자리/한 칸의 길이나 자리 수 상한 초과 · 바뀔 자리에 조항·날짜·
두 자리 이상 숫자·가림 표시·본문 문장이 들어 있음 · 비울 글에 지적 본문으로 보이는 문장이 있음.

되돌리기: PATCH 전에 옛 값을 비공개 표 axis_fix_backup(192, anon·authenticated 권한 없음)에 남기고 다시 읽어 확인한다.
확인되지 않으면 쓰지 않는다. 되돌릴 때:
  update public.findings f set detail_text = b.old_value from public.axis_fix_backup b
   where b.table_name = 'findings' and b.row_key = f.finding_id and b.column_name = 'detail_text'
     and b.reason = '483 detail mask_names';        -- detail_text_ko · '483 detail clear_detail' 도 같은 꼴

멱등: 이미 새 값이면 unchanged. detail_outbox 전체 재적용은 옛 글을 다시 쓰므로 워크플로는 그 뒤에 이 도구를 늘 돌린다.
보고서에는 글 번호와 사유만 적는다(글 내용 없음). exit code: 자격 증명·항목 오류·거부 → 1, 그 외 0.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import requests

import grm_findings as gf
from findings_detail_apply import GET_SELECT, RECHECK_WAIT_SECONDS, TIMEOUT_ERRORS, load_items, md5_text
from findings_translate_apply_service import _send_findings_request
from grm_cli import normalize_supabase_url as _normalize_base_url
from grm_cli import resolve_supabase_service_credentials as _resolve_credentials

DEFAULT_DIR = "translations/detail_edit"
APPROVED_PATH = "translations/detail_hold.json"
EXCEPTIONS_PATH = "translations/detail_clear_exceptions.json"
EXCEPTION_KEYS = {"finding_id", "detail_text_md5", "detail_text_ko_md5", "reason"}
MOVED_KEY = "moved_to"
MOVED_SELECT = "finding_id,finding_text,detail_text,scope_status,review_status"
# 판독 머리글(번호 등)은 숫자라 세지 않는다. 2027-01-02 실측 3건(99772·82039)은 1.0 이었다.
MOVED_MIN_COVERAGE = 0.98
_WORD_RE = re.compile(r"[a-z]{2,}")
OUTBOX_DIR = "translations/detail_outbox"
MASK, CLEAR = "mask_names", "clear_detail"
MARKERS = {"detail_text": "[name omitted]", "detail_text_ko": "[이름 생략]"}
_OLD = {"detail_text": "old_detail_md5", "detail_text_ko": "old_detail_ko_md5"}
_NEW = {"detail_text": "new_detail_md5", "detail_text_ko": "new_detail_ko_md5"}
_SPANS = {"detail_text": "spans", "detail_text_ko": "spans_ko"}
_BASE_KEYS = {"op", "finding_id", "finding_text_md5", *_OLD.values()}
KEYS = {MASK: _BASE_KEYS | set(_NEW.values()) | set(_SPANS.values()), CLEAR: _BASE_KEYS}

# 상한 — 2026-12-27 실측 37글(가장 긴 자리 31자, 한 칸 최대 6자리)에 조금만 얹었다.
MAX_SPAN = 40
MAX_SPANS = 8
# 비울 수 있는 글: 양식 칸뿐인 글 20건 실측은 길이 628자 이하, 산문 낱말 9개 이하, 100자에 3개 미만이었다.
CLEAR_MAX_CHARS = 800
CLEAR_MAX_PROSE = 12
CLEAR_MAX_PROSE_PER_100 = 3.0

_MD5_RE = re.compile(r"[0-9a-f]{32}")
_MONTH = r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_PROTECTED_RE = re.compile(
    # 소문자 사이에 낀 11(= 깨진 ll) 말고는 두 자리 이상 숫자를 이름으로 보지 않는다.
    r"(?-i:(?<![a-z])\d{2,}|\d{2,}(?![a-z]))|\d\s*[/.\-]\s*\d|§|\bC\.?F\.?R\b|\bU\.?S\.?C\b|\bsections?\b|조항|제\s*\d+\s*[조항호]|\d\s*[년월일]"
    rf"|\b(?:{_MONTH})[a-z]*\.?\s*\d|\d\s*(?:{_MONTH})|\[|\]|\(b\)|redacted", re.IGNORECASE)
# 판독이 깨진 이름은 소문자 토막으로 갈라져 있기도 하다(실측 한 자리에 두 토막까지). 그래서 토막 수와 별도로, 지적
# 문장에 늘 나오는 낱말은 하나만 있어도 막는다.
MAX_NAME_FRAGMENTS = 2
_BODY_WORD_RE = re.compile(
    r"\b(?:the|and|was|were|are|not|for|with|from|did|does|has|have|had|that|this|which|your|firm|firm's|no|without|"
    r"lots?|batch(?:es)?|drugs?|products?|tests?|testing|tested|records?|procedures?|observed|released|failed|"
    r"equipment|sterile|sterility|aseptic|cleaning|samples?|results?|investigations?|complaints?|on|in|of|to|is|by)\b")
_KO_SENTENCE_RE = re.compile(r"[가-힣]다(?:[.\s]|$)|(?:않|없|했|있|되)[가-힣]")

Row = dict[str, Any]
Sender = Callable[..., tuple[int, "list[Row] | None", str]]


def _spans_problem(spans: Any) -> str:
    if not isinstance(spans, list) or len(spans) > MAX_SPANS:
        return "spans_not_a_list_or_too_many"
    prev = -1
    for s in spans:
        if not (isinstance(s, list) and len(s) == 2 and all(type(n) is int for n in s)):
            return "span_not_two_integers"
        a, b = s
        if a < 0 or b <= a or a < prev:
            return "span_order_or_overlap"
        if b - a > MAX_SPAN:
            return "span_too_long"
        prev = b
    return ""


def validate_item(item: Any, approved: set[str]) -> str:
    """형식·승인 명단 거부 사유(없으면 ""). 순수 함수 — 요청 전에 거른다."""
    if not isinstance(item, dict) or item.get("op") not in KEYS:
        return "unknown_op"
    if set(item) != KEYS[item["op"]]:
        return "keys_mismatch"
    if not (isinstance(item["finding_id"], str) and re.fullmatch(r"[\w-]+", item["finding_id"])):
        return "invalid_finding_id"
    if any(not (isinstance(v, str) and _MD5_RE.fullmatch(v)) for k, v in item.items() if k.endswith("_md5")):
        return "invalid_md5"
    if item["op"] == CLEAR:
        return "" if item["finding_id"] in approved else "not_in_approved_list"
    for key in _SPANS.values():
        why = _spans_problem(item[key])
        if why:
            return f"{key}: {why}"
    return "" if item["spans"] or item["spans_ko"] else "no_spans"


def mask(text: str, spans: list[list[int]], marker: str) -> str:
    out, pos = [], 0
    for a, b in spans:
        out += [text[pos:a], marker]
        pos = b
    return "".join(out) + text[pos:]


def removed_problem(piece: str) -> str:
    """이름 자리로 볼 수 없는 글자인가 — 조항·날짜·숫자·가림 표시·본문 문장."""
    if _PROTECTED_RE.search(piece):
        return "protected_text"
    if (gf.fda483_prose_words(piece) > MAX_NAME_FRAGMENTS or _BODY_WORD_RE.search(piece)
            or _KO_SENTENCE_RE.search(piece)):
        return "looks_like_prose"
    return "" if re.search(r"[A-Za-z가-힣]", piece) else "no_letters"


def diff_spans(old: str, new: str, marker: str) -> list[list[int]] | None:
    """새 글이 옛 글의 몇 자리를 표시로 바꾼 것뿐이면 그 자리들, 다른 차이가 있으면 None(순수 함수). 옛 글에 표시가
    이미 있으면 자리를 가를 수 없어 None."""
    if marker in old:
        return None
    if old == new:
        return []
    parts = new.split(marker)
    if len(parts) < 2 or not old.startswith(parts[0]) or not old.endswith(parts[-1]):
        return None
    pos, end, spans = len(parts[0]), len(old) - len(parts[-1]), []
    for part in parts[1:-1]:
        at = old.find(part, pos + 1) if part else -1
        if at < 0:
            return None
        spans.append([pos, at])
        pos = at + len(part)
    if end <= pos:
        return None
    spans.append([pos, end])
    return spans if mask(old, spans, marker) == new else None


def load_exceptions(path: str = EXCEPTIONS_PATH) -> dict[str, tuple[str, str]]:
    """비움 예외 → {finding_id: (영문 지문, 국문 지문)}. 파일이 없으면 예외 없음, 모양이 틀리면 ValueError."""
    p = Path(path)
    if not p.is_file():
        return {}
    out: dict[str, tuple[str, str]] = {}
    for x in json.loads(p.read_text(encoding="utf-8")):
        if set(x) - {MOVED_KEY} != EXCEPTION_KEYS or x["finding_id"] in out:
            raise ValueError(f"{p.name}: 모양이 틀리거나 겹친 항목")
        out[x["finding_id"]] = (x["detail_text_md5"], x["detail_text_ko_md5"])
    return out


def load_moved(path: str = EXCEPTIONS_PATH) -> dict[str, list[str]]:
    """{비울 글: [본문이 옮겨 간 글]}. moved_to 모양이 틀리면 ValueError."""
    p = Path(path)
    out: dict[str, list[str]] = {}
    for x in json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []:
        if MOVED_KEY not in x:
            continue
        ids = x[MOVED_KEY]
        if not (isinstance(ids, list) and ids and len(set(map(str, ids))) == len(ids) and x["finding_id"] not in ids
                and all(isinstance(i, str) and re.fullmatch(r"[\w-]+", i) for i in ids)):
            raise ValueError(f"{p.name}: {MOVED_KEY} 모양이 틀린 항목")
        out[x["finding_id"]] = ids
    return out


def moved_problem(body: str, ids: list[str], rows: list[Row]) -> str:
    """옮겨 간 글들이 비울 본문을 대신하지 못하는 까닭(없으면 ""). 순수 함수."""
    by_id = {str(r.get("finding_id")): r for r in rows}
    have: Counter[str] = Counter()
    for fid in ids:
        r = by_id.get(fid)
        if r is None:
            return f"moved_to_missing:{fid}"
        if r.get("scope_status") != "ok" or r.get("review_status") == "rejected":
            return f"moved_to_not_public:{fid}"
        text = f"{r.get('finding_text') or ''} {r.get('detail_text') or ''}".strip()
        if not text:
            return f"moved_to_empty:{fid}"
        have.update(_WORD_RE.findall(text.lower()))
    old = Counter(_WORD_RE.findall(body.lower()))
    total = sum(old.values())
    if not total or sum((old - have).values()) > total * (1 - MOVED_MIN_COVERAGE):
        return "body_not_found_in_moved_to"
    return ""


def plan(item: dict[str, Any], live: Row, exceptions: dict[str, tuple[str, str]] | None = None,
         moved: tuple[list[str], list[Row]] | None = None) -> tuple[Row, str]:
    """(PATCH 본문, 거부 사유). 라이브 옛 지문이 맞은 뒤에 부른다. 순수 함수."""
    old = {c: str(live.get(c) or "") for c in MARKERS}
    if item["op"] == CLEAR:
        en = old["detail_text"]
        words = gf.fda483_prose_words(en)
        confirmed = (exceptions or {}).get(item["finding_id"]) == (md5_text(en), md5_text(old["detail_text_ko"]))
        if moved is not None:
            why = "moved_pins_differ" if not confirmed else moved_problem(en, *moved)
            if why:
                return {}, why
        elif not confirmed and (len(en) > CLEAR_MAX_CHARS or words > CLEAR_MAX_PROSE
                              or words * 100 > CLEAR_MAX_PROSE_PER_100 * len(en)):
            return {}, "has_finding_body"
        return {"detail_text": None, "detail_text_ko": None}, ""
    body: Row = {}
    for col, marker in MARKERS.items():
        spans = item[_SPANS[col]]
        if spans and spans[-1][1] > len(old[col]):
            return {}, f"{col}: span_out_of_range"
        for a, b in spans:
            why = removed_problem(old[col][a:b])
            if why:
                return {}, f"{col}: {why}"
        new = mask(old[col], spans, marker)
        if md5_text(new) != item[_NEW[col]]:
            return {}, f"{col}: new_md5_mismatch"
        if spans:
            body[col] = new
    return body, ""


def _same(live: Row, body: Row) -> bool:
    return all((live.get(k) or None) == (v or None) for k, v in body.items())


def _done(item: dict[str, Any], live: Row) -> bool:
    if item["op"] == CLEAR:
        return not live.get("detail_text") and not live.get("detail_text_ko")
    return all(md5_text(str(live.get(c) or "")) == item[_NEW[c]] for c in MARKERS)


def _send_backup_request(verb: str, base: str, key: str, *, params: dict[str, str] | None = None,
                         json_body: Any = None, timeout: int = 30) -> tuple[int, list[Row] | None, str]:
    """axis_fix_backup GET/POST. 오류는 종류만 돌려준다(키·본문이 새지 않게)."""
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    if json_body is not None:
        headers.update({"Content-Type": "application/json", "Prefer": "return=minimal"})
    try:
        r = (requests.get if verb == "get" else requests.post)(
            f"{base}/rest/v1/axis_fix_backup", params=params, json=json_body, headers=headers, timeout=timeout)
    except requests.exceptions.Timeout:
        return 0, None, "timeout"
    except requests.exceptions.RequestException as exc:
        return 0, None, type(exc).__name__
    if not 200 <= r.status_code < 300:
        return r.status_code, None, f"http_{r.status_code}"
    try:
        data = r.json() if verb == "get" else []
    except ValueError:
        return r.status_code, None, "bad_json"
    return r.status_code, data if isinstance(data, list) else [], ""


def ensure_backup(base: str, key: str, item: dict[str, Any], live: Row, body: Row, *, send: Sender) -> str:
    """바뀔 칸마다 옛 값이 백업 표에 있게 하고 다시 읽어 확인한다. 문제 사유(없으면 "")."""
    reason = f"483 detail {item['op']}"
    params = {"table_name": "eq.findings", "row_key": f"eq.{item['finding_id']}", "reason": f"eq.{reason}",
              "select": "column_name,old_value"}

    def missing() -> tuple[list[str], str]:
        _s, rows, err = send("get", base, key, params=params)
        have = {(r.get("column_name"), r.get("old_value")) for r in rows or []}
        return [c for c in body if live.get(c) and (c, live[c]) not in have], err

    todo, err = missing()
    if err:
        return f"backup GET {err}"
    if not todo:
        return ""
    _s, _rows, err = send("post", base, key, json_body=[
        {"table_name": "findings", "row_key": item["finding_id"], "column_name": c, "old_value": live[c],
         "new_value": body[c], "reason": reason} for c in todo])
    if err and err not in TIMEOUT_ERRORS:
        return f"backup POST {err}"
    todo, err = missing()
    return f"backup recheck {err}" if err else ("backup_not_saved" if todo else "")


def apply_item(base: str, key: str, item: dict[str, Any], *, dry_run: bool = False,
               exceptions: dict[str, tuple[str, str]] | None = None,
               moved_to: dict[str, list[str]] | None = None,
               send: Sender = _send_findings_request, send_backup: Sender = _send_backup_request) -> tuple[str, str]:
    """(결과, 사유) — 결과 ∈ succeeded·unchanged·planned·matched_zero·changed·refused·errored."""
    fid = item["finding_id"]
    where = {"finding_id": f"eq.{fid}"}

    def read() -> tuple[Row | None, str]:
        _s, rows, err = send("get", base, key, params={**where, "select": GET_SELECT})
        return (rows[0] if not err and rows and len(rows) == 1 else None), err

    live, err = read()
    if err:
        return "errored", f"{fid}: GET {err}"
    if live is None or md5_text(str(live.get("finding_text") or "")) != item["finding_text_md5"]:
        return "matched_zero", f"{fid}: heading_changed_or_missing"
    if _done(item, live):
        return "unchanged", ""
    for col, k in _OLD.items():
        if md5_text(str(live.get(col) or "")) != item[k]:
            return "changed", f"{fid}: live {col} changed since the item was prepared — not written"
    moved = None
    ids = (moved_to or {}).get(fid) if item["op"] == CLEAR else None
    if ids:
        _s, rows, err = send("get", base, key, params={"finding_id": f"in.({','.join(ids)})", "select": MOVED_SELECT})
        if err:
            return "errored", f"{fid}: GET moved_to {err}"
        moved = (ids, rows or [])
    body, why = plan(item, live, exceptions, moved)
    if why:
        return "refused", f"{fid}: {why}"
    if dry_run:
        return "planned", ""
    why = ensure_backup(base, key, item, live, body, send=send_backup)
    if why:
        return "errored", f"{fid}: {why} — not written"
    for last in (False, True):
        _s, rows, err = send("patch", base, key, params=where, json_body=body)
        if not err:
            if len(rows or []) == 1 and _same(rows[0], body):
                return "succeeded", ""
            return "errored", f"{fid}: PATCH matched {len(rows or [])} rows or saved a different value"
        if err not in TIMEOUT_ERRORS:
            return "errored", f"{fid}: PATCH {err}"
        time.sleep(RECHECK_WAIT_SECONDS)   # 응답만 늦고 저장됐을 수 있다 — 다시 읽어 확인한다
        now, gerr = read()
        if gerr or now is None:
            return "errored", f"{fid}: PATCH {err}, recheck {gerr or 'missing'}"
        if _same(now, body):
            return "succeeded", ""
        if last or any(now.get(c) != live.get(c) for c in GET_SELECT.split(",")):
            return "errored", f"{fid}: PATCH {err}, recheck not_saved_or_changed"
    raise AssertionError("unreachable")


def load_approved(path: str = APPROVED_PATH) -> set[str]:
    p = Path(path)
    return {str(x["finding_id"]) for x in json.loads(p.read_text(encoding="utf-8"))} if p.is_file() else set()


def superseded(items: list[dict[str, Any]], outbox: list[dict[str, Any]]) -> list[str]:
    """새 번역 배치가 들어와 낡은 항목의 글 번호. outbox 는 적용 순서(파일 이름순)대로. 새 배치를 낼 때 그 글의 항목을
    detail_edit 에서 지우라는 신호다 — 남겨 두면 워크플로가 매번 changed 로 실패한다."""
    last = {str(x.get("finding_id")): x for x in outbox}
    return [i["finding_id"] for i in items if (x := last.get(i["finding_id"])) is not None
            and any(md5_text(str(x.get(c) or "")) != i[k] for c, k in _OLD.items())]


def run(paths: list[Path], base: str, key: str, approved: set[str], *, dry_run: bool = False,
        exceptions: dict[str, tuple[str, str]] | None = None, moved_to: dict[str, list[str]] | None = None,
        **senders: Sender) -> dict[str, Any]:
    items, errors = load_items(paths)
    report: dict[str, Any] = {"mode": "dry_run" if dry_run else "apply", "files": [p.name for p in paths],
                              "items_total": len(items), "invalid": 0, "succeeded": 0, "unchanged": 0, "planned": 0,
                              "matched_zero": 0, "changed": 0, "refused": 0, "errored": len(errors), "errors": errors}
    seen: set[str] = set()
    for item in items:
        why = validate_item(item, approved)
        if not why and item["finding_id"] in seen:
            why = "duplicate_finding_id"
        if why:
            report["invalid"] += 1
            report["errors"].append(f"{str(item.get('finding_id', '?'))[:40]}: {why}")
            continue
        seen.add(item["finding_id"])
        outcome, detail = apply_item(base, key, item, dry_run=dry_run, exceptions=exceptions,
                                     moved_to=moved_to, **senders)
        report[outcome] += 1
        if detail:
            report["errors"].append(detail)
    return report


def failed(report: dict[str, Any]) -> bool:
    return any(report[k] for k in ("errored", "invalid", "changed", "refused", "matched_zero"))


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="findings 상세 칸 좁은 고침 — 이름만 가리기 · 상세 칸 비우기.")
    p.add_argument("--dir", default=DEFAULT_DIR)
    p.add_argument("--approved", default=APPROVED_PATH, help="비워도 되는 글의 승인 명단")
    p.add_argument("--exceptions", default=EXCEPTIONS_PATH, help="지문을 고정한 비움 예외 목록")
    p.add_argument("--dry-run", action="store_true", help="읽고 판정만 한다(백업·PATCH 없음)")
    p.add_argument("--output", help="보고서 JSON 경로")
    p.add_argument("--supabase-url")
    p.add_argument("--service-role-key")
    args = p.parse_args(argv)
    paths = sorted(Path(args.dir).glob("*.json"))
    if not paths:
        print("findings_detail_edit: 적용할 항목 없음")
        return 0
    creds = _resolve_credentials(args)
    base = _normalize_base_url(creds[0]) if creds else None
    if creds is None or base is None:
        print("findings_detail_edit: Supabase 자격 증명(https URL) 필요", file=sys.stderr)
        return 1
    report = run(paths, base, creds[1], load_approved(args.approved), dry_run=args.dry_run,
                 exceptions=load_exceptions(args.exceptions), moved_to=load_moved(args.exceptions))
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    print(payload)
    if args.output:
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
    return 1 if failed(report) else 0


if __name__ == "__main__":
    raise SystemExit(main())
