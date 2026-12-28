#!/usr/bin/env python3
"""[2026-12-23] 새로 들어온 경고서한 지적이 문장 첫머리에서 시작하고 문장 끝에서 끝나는지 본다 — 읽기 전용.

왜: 공개 지적 259건의 영문이 'violation of sections 505(a) …' 처럼 문장 중간에서 시작했다. 어떤 제품이 무엇을
어겼는지가 앞에 있었는데 옛 추출이 버렸고, 국문도 조각을 옮긴 것이었다. 추출은 고쳐졌지만 다시 생겨도 알 길이 없었다.

판정은 첫 글자가 아니라 **저장 본문에서 그 지적이 시작하는 자리의 바로 앞**이다. 바로 앞이 문장 끝·항목 번호·
'… Violations' 소제목이면 정상이라, 소문자로 시작하는 제품명도 문장 첫머리면 걸리지 않는다. 판정 구간 맨 앞이라 앞이
없는 글만 첫 낱말로 본다.
끝도 같은 방법으로 본다: 문장부호 없이 끝난 글의 **바로 다음 글자**가 본문에서 이어지는 낱말이면 잘린 것이다
(옛 저장 상한 20,000·30,000자, 발췌 1,500자에서 끊긴 8건이 실제로 있었다). '…' 는 추출기가 문장부호 없는 덩어리에
붙이는 표시라 그것만으로는 잘린 글이 아니다. findings_backlog_monitor 가 매일 부른다.

[2026-12-24] 빠지거나 앞 항목에 붙은 위반 항목도 본다(item_gaps): 서한 **전문**에서 1부터 이어지는 'N. Your firm …'·
'N) Failure to …' 를 세고, 그 문장으로 시작하는 공개 지적이 없으면 알린다. 추출기와 일부러 다른 규칙이다 — 같은
정규식을 쓰면 추출기가 못 보는 항목은 점검도 못 본다(85통이 그렇게 덜 나뉘어 있었다).
다른 업체의 글이 잘못 붙은 지적도 본다(is_foreign): 두 건이 남의 서한 아래 공개돼 있었다.

[2026-12-26] 사람이 원문과 대조해 '빠진 글 없음'으로 판정한 항목은 docs/wl_item_gap_reviewed.json 에 적고 따로 센다
(item_gap_reviewed). 판정 규칙은 그대로다. 서한·항목 번호·그 항목이 든 글(md5)이 모두 같을 때만 접으므로, 글이 바뀌거나
사라지거나 같은 서한의 다른 항목이 빠지면 다시 알린다.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import requests

from grm_common import SOURCE_FDA_WL
from wl_body_text import stored_body

START_MID = "mid_sentence"
START_OK = "ok"
START_NOT_IN_BODY = "not_in_body"
END_CUT = "end_cut"
ITEM_GAP = "item_gap"
ITEM_GAP_REVIEWED = "item_gap_reviewed"
REVIEWED_PATH = Path(__file__).resolve().parent / "docs" / "wl_item_gap_reviewed.json"
REVIEWED_SCHEMA = "grm-wl-item-gap-reviewed/v1"
FOREIGN = "foreign"

_PROBE_CHARS = 120
_BATCH = 20                  # 본문이 커서(행당 ~15KB) 작게 받는다
# 문장 끝(뒤에 각주 번호가 붙기도 한다) 또는 마침표 없이 붙어 온 소제목·서한 머리.
_BREAK_RE = re.compile(r"(?:[.!?:][”\"’)\]]*(?:\s+\d{1,2})?|\bViolations|\bCharges|\bWARNING LETTER|\bFDA (?:Review|Inspection)|^\d{1,2})\s+$")
# [2026-12-28] 소제목은 마침표 없이 붙어 온다('… FDCA. Misbranded Drug Products The strength of …').
_HEADING_RE = re.compile(r"\b(?:(?:Unapproved|Misbranded|Adulterated)(?: New)? Drugs?(?: Products?| Violation)?"
                         r"|Misbranding Violation|Insanitary Conditions)\s+$")
# 문장 중간이면 소문자로 적는 낱말 — 대문자면 앞이 무엇이든 새 문장이다.
_OPENER_RE = re.compile(r"(?:A|As|Based|During|Further|In|It|Statements|The|These|This|Under|We|You|Your)\s"
                        r"|(?:Additionally|Finally|Furthermore|Lastly|Moreover),\s")
_QUOTED_NAME_RE = re.compile(r"[“\"]([^”\"]{3,120})[”\"]")
_NUMBER_RE = re.compile(r"(?:^|\s)\(?\d{1,2}[.)]\s*$")     # '1.Your firm' 처럼 붙여 쓴 서한도 있다
_ABBREV_RE = re.compile(r"(?:\bU\.S|\bInc|\bLtd|\bCo|\bCorp|\bNo|\bDr|\bMr|\bMs|\bi\.e|\be\.g)\.[)\]”\"]*\s+$")
_ENDED_RE = re.compile(r"[.?!:;][”\"’)\]]*(?:\s+\d{1,2})?$")
_CONTINUES_RE = re.compile(r"[A-Za-z0-9]|\s*,|\s+[a-z]")   # 낱말 중간이거나 소문자 낱말로 이어진다
# '21 CFR 211.22 Your firm'·'COVID-19. Your firm' 의 숫자는 앞이 마침표·붙임표다. 'see item 1.' 은 가리키는 말이다.
_ITEM_RE = re.compile(r"(?<![\w(§.\-])(?<!\b[Ii]tem )(?<!\b[Oo]bservation )(\d{1,2})[.)]\s?"
                      r"(?=(?:Your (?:firm|facility|company)|You firm|You failed|Failure (?:to|of)|Failed to)\b)")
_ITEM_PROBE_CHARS = 60
_LEAD_MAX_CHARS = 400        # 'During our inspection … the following: Finished Drug Violations 1.' 길이. 더 길면 다른 위반이 섞였다
_LOWER_WORD_RE = re.compile(r"[a-z]+(?=[\s,;:])")     # 'iKids-Growth'·'www.x.com' 은 아니다


def _compact(text: Any) -> str:
    return " ".join(str(text or "").split()).replace("’", "'")


def start_kind(body: str, finding_text: str) -> str:
    """지적의 시작이 문장 첫머리인가(순수 함수)."""
    body, text = _compact(body), _compact(finding_text)
    at = body.find(text) if text else -1       # 같은 제품 나열이 앞 문장에도 나온다 — 글 전체로 먼저 찾는다
    if at < 0 and text:
        at = body.find(text[:_PROBE_CHARS])
    if at < 0:
        return START_NOT_IN_BODY
    if at == 0:
        return START_MID if _LOWER_WORD_RE.match(text) else START_OK
    before = body[:at]
    if _NUMBER_RE.search(before):
        return START_OK
    if _ABBREV_RE.search(before):
        return START_MID
    if _BREAK_RE.search(before) or _HEADING_RE.search(before) or _OPENER_RE.match(text):
        return START_OK
    name = _QUOTED_NAME_RE.match(text)         # 제품명이 그대로 소제목인 서한
    if name and before.rstrip().endswith(name.group(1)):
        above = before.rstrip()[:-len(name.group(1))]
        if re.search(r"[.!?]\s+$", above) or _BREAK_RE.search(above) or _HEADING_RE.search(above):
            return START_OK
    return START_MID


def end_is_cut(body: str, finding_text: str) -> bool:
    """지적이 문장 중간에서 끝났는가(순수 함수). 본문에서 못 찾으면 판정하지 않는다(False)."""
    body, text = _compact(body), _compact(finding_text).rstrip("… ")
    if not text or _ENDED_RE.search(text):
        return False
    start = max(body.find(text[:_PROBE_CHARS]), 0)
    tail = text[-_PROBE_CHARS:]
    at = body.find(tail, start)
    return at >= 0 and bool(_CONTINUES_RE.match(body[at + len(tail):]))


def is_foreign(full_body: str, finding_text: str) -> bool:
    """첫머리도 끝도 이 서한의 전문에 없는 글인가 — 다른 업체의 지적이 잘못 붙은 것이다(순수 함수)."""
    body, text = _compact(full_body), _compact(finding_text).rstrip("… ")
    return bool(body and text) and text[:_PROBE_CHARS] not in body and text[-_ITEM_PROBE_CHARS:] not in body


def _items(body: str) -> list[tuple[int, str]]:
    """서한 전문의 위반 항목 [(번호, 첫 글자들)] — 1부터 이어지는 것만."""
    out: list[tuple[int, str]] = []
    for match in _ITEM_RE.finditer(body):
        number = int(match.group(1))
        if number in (1, (out[-1][0] if out else 0) + 1):
            out.append((number, body[match.end():match.end() + _ITEM_PROBE_CHARS]))
    return out


def item_gaps(full_body: str, finding_texts: list[str]) -> list[int]:
    """서한에 있는데 어느 지적의 첫머리도 아닌 위반 항목 번호(순수 함수)."""
    starts = [_compact(t) for t in finding_texts]
    gaps: list[int] = []
    first = ""
    for number, probe in _items(_compact(full_body)):
        first = first or probe
        if not any(s.startswith(probe) for s in starts):
            gaps.append(number)
    # 첫 항목은 짧은 도입 문장과 한 지적이어도 빠진 것이 없다. 앞이 길면 다른 위반이 함께 묶인 글이다.
    if gaps[:1] == [1] and any(0 <= s.find(first) <= _LEAD_MAX_CHARS for s in starts):
        gaps = gaps[1:]
    return gaps


def load_reviewed(path: Path = REVIEWED_PATH) -> dict[tuple[str, int], str]:
    """{(서한 번호, 항목 번호): 그 항목이 든 글의 md5}. 파일이 없거나 모양이 틀리면 ValueError."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["schema_version"] != REVIEWED_SCHEMA:
            raise ValueError("schema")
        out: dict[tuple[str, int], str] = {}
        for it in data["items"]:
            key = (it["raw_signal_id"], it["item"])
            if (not re.fullmatch(r"rawsig-[0-9a-f]{24}", key[0]) or type(key[1]) is not int or key[1] < 1 or key in out
                    or not re.fullmatch(r"[0-9a-f]{32}", it["held_in_md5"]) or not it["reason"] or not it["reviewed_on"]):
                raise ValueError("item")
            out[key] = it["held_in_md5"]
        return out
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{path.name}: {type(exc).__name__}") from None


def is_reviewed(full_body: str, finding_texts: list[str], number: int, held_in_md5: str) -> bool:
    """판정한 글이 그대로 있고, 어느 지적의 첫머리도 아닌 그 번호 항목이 모두 그 글 안에 있는가(순수 함수)."""
    held = next((_compact(t) for t in finding_texts if hashlib.md5(t.encode("utf-8")).hexdigest() == held_in_md5), "")
    starts = [_compact(t) for t in finding_texts]
    missing = [p for n, p in _items(_compact(full_body)) if n == number and not any(s.startswith(p) for s in starts)]
    return bool(held and missing) and all(p in held for p in missing)


def audit(findings: list[dict[str, Any]], bodies: dict[str, Any],
          siblings: dict[str, list[str]] | None = None,
          reviewed: dict[tuple[str, int], str] | None = None) -> dict[str, Any]:
    """findings × {raw_signal_id: 저장 본문} → 집계(순수 함수). siblings = 같은 서한의 공개 지적 글 전부.
    reviewed = load_reviewed() — 사람이 판정한 항목은 gap 에서 빼고 따로 싣는다."""
    counts = {START_OK: 0, START_MID: 0, START_NOT_IN_BODY: 0}
    mid: list[str] = []
    cut: list[str] = []
    foreign: list[str] = []
    for row in findings:
        stored = bodies.get(str(row.get("raw_signal_id") or ""), "")
        body, text = getattr(stored, "main", stored), str(row.get("finding_text") or "")
        kind = start_kind(body, text)
        counts[kind] += 1
        if kind == START_MID:
            mid.append(str(row.get("finding_id") or ""))
        if is_foreign(str(stored), text):
            foreign.append(str(row.get("finding_id") or ""))
        if end_is_cut(body, text):
            cut.append(str(row.get("finding_id") or ""))
    gaps = {rid: found for rid, texts in (siblings or {}).items() if (found := item_gaps(bodies.get(rid, ""), texts))}
    known = {rid: [n for n in found if (md5 := (reviewed or {}).get((rid, n)))
                   and is_reviewed(bodies.get(rid, ""), siblings[rid], n, md5)] for rid, found in gaps.items()}
    gaps = {rid: left for rid, found in gaps.items() if (left := [n for n in found if n not in known[rid]])}
    label = lambda by: [f"{rid} {'·'.join(map(str, by[rid]))}번" for rid in sorted(by) if by[rid]]  # noqa: E731
    return {"checked": len(findings), **counts, "mid_ids": sorted(mid), END_CUT: len(cut), "cut_ids": sorted(cut),
            FOREIGN: len(foreign), "foreign_ids": sorted(foreign),
            ITEM_GAP: len(gaps), "gap_ids": label(gaps),
            ITEM_GAP_REVIEWED: sum(map(bool, known.values())), "gap_reviewed_ids": label(known)}


def _get(base_url: str, key: str, table: str, params: dict[str, str], timeout: int) -> tuple[list[dict[str, Any]], str]:
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    try:
        resp = requests.get(f"{base_url}/rest/v1/{table}", headers=headers, params=params, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        return [], type(exc).__name__
    if resp.status_code >= 400:
        return [], f"http_{resp.status_code}"
    try:
        rows = resp.json()
    except ValueError:
        return [], "invalid_json"
    return (rows, "") if isinstance(rows, list) else ([], "invalid_response_shape")


def fetch_recent(base_url: str, key: str, *, since_iso: str, timeout: int = 30,
                 page: int = 500) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[str]], str]:
    """`since_iso` 뒤에 적재된 경고서한 지적(숨김·반려 제외)과 그 본문. (지적, 본문, 같은 서한의 지적 글, 오류)."""
    findings: list[dict[str, Any]] = []
    while True:
        rows, err = _get(base_url, key, "findings", {
            "select": "finding_id,raw_signal_id,finding_text", "source": f"eq.{SOURCE_FDA_WL}",
            "scope_status": "eq.ok", "review_status": "neq.rejected", "ingested_at": f"gte.{since_iso}",
            "order": "finding_id.asc", "limit": str(page), "offset": str(len(findings))}, timeout)
        if err:
            return [], {}, {}, f"findings {err}"
        findings.extend(rows)
        if len(rows) < page:
            break
    ids = sorted({str(r.get("raw_signal_id") or "") for r in findings} - {""})
    bodies: dict[str, Any] = {}
    siblings: dict[str, list[str]] = {rid: [] for rid in ids}
    for i in range(0, len(ids), _BATCH):
        rows, err = _get(base_url, key, "raw_signals", {
            "select": "raw_signal_id,raw_json", "raw_signal_id": f"in.({','.join(ids[i:i + _BATCH])})"}, timeout)
        if err:
            return [], {}, {}, f"raw_signals {err}"
        mates, err = _get(base_url, key, "findings", {
            "select": "raw_signal_id,finding_text", "scope_status": "eq.ok",   # 사람이 반려한 지적도 '빠진 것'은 아니다
            "raw_signal_id": f"in.({','.join(ids[i:i + _BATCH])})", "limit": "1000"}, timeout)
        if err:
            return [], {}, {}, f"sibling findings {err}"
        for m in mates:
            siblings[str(m.get("raw_signal_id") or "")].append(str(m.get("finding_text") or ""))
        for r in rows:
            raw = r.get("raw_json")
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except ValueError:
                    raw = {}
            bodies[str(r.get("raw_signal_id") or "")] = stored_body(raw if isinstance(raw, dict) else {})
    return findings, bodies, siblings, ""


__all__ = ["END_CUT", "FOREIGN", "ITEM_GAP", "ITEM_GAP_REVIEWED", "START_MID", "START_NOT_IN_BODY", "START_OK", "audit", "end_is_cut", "fetch_recent", "is_foreign", "is_reviewed", "item_gaps", "load_reviewed", "start_kind"]
