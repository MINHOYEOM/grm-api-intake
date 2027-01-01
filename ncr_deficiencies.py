#!/usr/bin/env python3
"""EU·MHRA GMP 부적합 문서(NCR)의 '위반 내용' 글에서 기관이 적은 결함 개수와 결함별 나눌 자리를 찾는다(순수 함수).

두 가지를 따로 낸다. 확실하지 않으면 둘 다 비운다 — 숫자를 짓지도, 문장을 짐작으로 끊지도 않는다.
  · stated_counts(nature)  기관이 적은 개수 {"total","critical","major","other"} + 근거 문장. 등급 하나에 서로 다른 수가
                           둘 이상 나오면(지난 실사 개수를 함께 적은 문서) None.
  · split_items(nature)    원문이 1·2·3… 번호로 끊어 적었고, **그 줄 수가 기관이 적은 중대·주요 개수와 같을 때만** 나눈다.

사람이 원문을 읽고 정한 문서(docs/specs/ncr_split_1225.json)는 이 규칙보다 앞선다(backfill_ncr_split.py).
조각은 언제나 compact(nature)[start:end] 그대로다. 조각 밖의 글은 remainder() 가 하나도 빠짐없이 돌려준다.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import source_text_policy

GRADES = ("critical", "major", "other")
_WORDS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split(), 1)}
_NUM = r"(?<![\w.\-/\[#])(\d{1,2}|" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")(?![\d.\-/%])"
_PAREN = r"(?:\s*\(\s*(?:n\s*=\s*)?\w+\s*\))?"
_GRADE = r"[\"“”'‘’]*(critical|majors?|others?|minor)\b"
_NOUN = r"(?:deficienc(?:y|ies)|findings?|observations?|deviations?|non-?\s?conformit(?:y|ies))"
# 숫자 바로 뒤의 등급("3 (three) Critical", "a total of 14 other") — 사이에는 결함을 가리키는 낱말만 온다.
_COUNT_RE = re.compile(
    _NUM + _PAREN + r"\s+(?:of\s+(?:them|these|which|those)\s+)?(?:" + _NOUN + r"\s+)?"
    r"(?:(?:has|have|was|were|are|is)\s+(?:been\s+)?)?(?:(?:classified|categorized|categorised|graded|rated)\s+)?(?:as\s+)?" + _GRADE, re.I)
_TOTAL_RE = re.compile(_NUM + _PAREN + r"\s+(?:GMP\s+)?(?:deficiencies|deviations)\b(?!\s+(?:has|have|was|were|are)?\s*"
                       r"(?:been\s+)?(?:classified\s+)?(?:as\s+)?[\"“]?(?:critical|major|other|minor))", re.I)
# 지난 실사를 말하는 구절 — 이 문장의 개수는 세지 않는다.
_PAST_RE = re.compile(r"\b(?:previous|prior|earlier|last|former|preceding)\s+(?:\w+\s+){0,2}inspections?\b|"
                      r"\bre-?inspection\b|\bfollow-?up inspection\b", re.I)
_SENT_RE = re.compile(r"(?<=[.;:])\s+(?=[A-Z0-9\"“(\[-])")
_MARKERS = (
    re.compile(r"(?<![\w.(\-])(\d{1,2})\)\s*(?=\S)"),
    re.compile(r"\((\d{1,2})\)\s+(?=[A-Z])"),
    re.compile(r"(?<![\w.\-/(])(\d{1,2})[.:]\s+(?=[A-Z•])"),
    re.compile(r"\[(?:Major|Critical)\s+(\d{1,2})\]\s*", re.I),
)
_MIN_ITEM_CHARS = 25


def compact(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _num(token: str) -> int:
    return int(token) if token.isdigit() else _WORDS[token.lower()]


def _grade(token: str) -> str:
    t = token.lower().rstrip("s")
    return "other" if t == "minor" else t


def stated_counts(nature: Any) -> dict[str, Any] | None:
    text = compact(nature)
    if _PAST_RE.search(text):
        return None                              # 지난 실사 개수와 섞일 수 있다 — 사람이 읽는다
    found: dict[str, set[int]] = {}
    spans: list[tuple[int, int]] = []
    for m in _COUNT_RE.finditer(text):
        found.setdefault(_grade(m.group(2)), set()).add(_num(m.group(1)))
        spans.append(m.span())
    if not found or any(len(v) > 1 for v in found.values()) or not ({"critical", "major"} & set(found)):
        return None
    # 글이 어떤 등급의 결함을 말하는데 그 수를 못 읽었으면(예: "A critical deficiency …") 나머지 수만 보이지 않는다.
    if any(g not in found and re.search(rf"\b{g}\b", text, re.I) for g in ("critical", "major")):
        return None
    out: dict[str, Any] = {g: (next(iter(found[g])) if g in found else None) for g in GRADES}
    totals = {_num(m.group(1)) for m in _TOTAL_RE.finditer(text)}
    known = sum(out[g] or 0 for g in GRADES)
    big = {t for t in totals if t >= known and t > max(out[g] or 0 for g in GRADES)}
    if len(big) > 1:
        return None
    out["total"] = next(iter(big)) if big else None
    if out["other"] and re.search(r"\bminor\b", text, re.I) and not re.search(r"\bothers?\b", " ".join(text[a:b] for a, b in spans), re.I):
        out["other_name"] = "minor"
    start = min(s for s, _ in spans)
    out["quote"] = text[start:max(e for s, e in spans if s - start < 200)]
    return out


def _runs(text: str, pattern: re.Pattern[str]) -> list[list[re.Match[str]]]:
    """1부터 하나씩 커지는 번호 묶음들. 중간에 어긋난 번호가 끼면 그 양식은 통째로 믿지 않는다([])."""
    runs: list[list[re.Match[str]]] = []
    for m in pattern.finditer(text):
        n = int(m.group(1))
        if n == 1:
            runs.append([m])
        elif runs and n == int(runs[-1][-1].group(1)) + 1:
            runs[-1].append(m)
        else:
            return []
    return [r for r in runs if len(r) > 1 or len(runs) > 1]


def split_items(nature: Any, stated: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    text = compact(nature)
    stated = stated if stated is not None else stated_counts(text)
    if not stated:
        return []
    for pattern in _MARKERS:
        runs = _runs(text, pattern)
        if not runs:
            continue
        # 묶음 수만큼 등급이 정해져야 한다: 묶음 줄 수 == 기관이 적은 그 등급 개수, 중대→주요 차례.
        want = [(g, stated.get(g)) for g in ("critical", "major") if stated.get(g)]
        grades: list[str] = []
        k = 0
        for r in runs:
            while k < len(want) and want[k][1] != len(r):
                k += 1
            if k == len(want):
                break
            grades.append(want[k][0])
            k += 1
        if len(runs) != len(want) or len(grades) != len(want):
            continue                             # 중대·주요를 모두 풀어 쓴 문서만 — 일부만 풀어 썼으면 사람이 읽는다
        items: list[dict[str, Any]] = []
        ok = True
        for ri, (run, grade) in enumerate(zip(runs, grades)):
            limit = len(text)
            if ri + 1 < len(runs):               # 다음 묶음을 여는 문장은 앞 줄에 붙이지 않는다
                limit = runs[ri + 1][0].start()
            for i, m in enumerate(run):
                end = run[i + 1].start() if i + 1 < len(run) else limit
                if i + 1 == len(run):
                    end = _trim_last(text, m.start(), end)
                piece = text[m.start():end].rstrip(" ;/,")
                if len(piece) < _MIN_ITEM_CHARS:
                    ok = False
                items.append({"no": len(items) + 1, "start": m.start(), "end": m.start() + len(piece),
                              "text": piece, "grade": grade})
        if ok and len(items) > 1:
            return items
    return []


_CLOSER_RE = re.compile(
    r"(?<=[.;])\s+(?=(?:The\s+)?(?:(?:other|remaining|major|critical)\b|(?:\w+\s+){0,2}(?:major|critical)\s+" + _NOUN + r"|"
    r"In\s+conclusion|For\s+further|All\s+(?:of\s+the\s+)?deficienc))", re.I)


def _trim_last(text: str, start: int, end: int) -> int:
    """마지막 줄 뒤에 이어진 맺음·다음 등급 안내 문장은 그 줄이 아니다(remainder 로 간다)."""
    m = _CLOSER_RE.search(text, start, end)
    return m.start() if m else end


def remainder(text: Any, spans: list[tuple[int, int]]) -> list[str]:
    """조각에 들어가지 않은 글을 차례대로. 글자·숫자가 하나라도 있으면 버리지 않는다."""
    t = compact(text)
    out, pos = [], 0
    for s, e in sorted(spans) + [(len(t), len(t))]:
        gap = t[pos:s].strip()
        if re.search(r"\w", gap):
            out.append(gap)
        pos = max(pos, e)
    return out


def valid_items(nature: Any, items: Any) -> list[dict[str, Any]]:
    """저장된 나눌 자리가 저장된 원문과 글자까지 맞는지. 하나라도 어긋나면 전부 버린다(통째 1건으로 돌아간다)."""
    text = compact(nature)
    if not isinstance(items, list) or len(items) < 2:
        return []
    pos = 0
    for it in items:
        if not isinstance(it, dict):
            return []
        s, e = it.get("start"), it.get("end")
        if not (isinstance(s, int) and isinstance(e, int) and pos <= s < e <= len(text)
                and it.get("text") == text[s:e]):
            return []
        pos = e
    return items


def raw_fields(nature: Any) -> dict[str, Any]:
    """수집기가 raw 에 더하는 칸. 확실할 때만 있고, 없으면 종전 raw 와 같다."""
    items = split_items(nature)
    return {"ncr_items": items} if items else {}


def count_label(stated: dict[str, Any] | None, lang: str = "ko") -> str:
    """화면 글. 기관이 적지 않은 등급은 쓰지 않는다."""
    if not stated:
        return ""
    names = (("critical", "중대", "critical"), ("major", "주요", "major"),
             ("other", "경미" if stated.get("other_name") == "minor" else "기타",
              "minor" if stated.get("other_name") == "minor" else "other"))
    total = stated.get("total")
    if lang == "ko":
        body = " · ".join(f"{ko} {stated[k]}" for k, ko, _ in names if stated.get(k))
        return (f"결함 {total}건" + (f"({body})" if body else "")) if total else body
    body = ", ".join(f"{stated[k]} {en}" for k, _, en in names if stated.get(k))
    return (f"{total} deficiencies" + (f" ({body})" if body else "")) if total else body


# ── 사람이 원문을 읽고 정한 문서 ─────────────────────────────────────────────
SPEC_PATH = Path(__file__).resolve().parent / "docs" / "specs" / "ncr_split_1225.json"
EU_SOURCE = "EU GMP NCR (EudraGMDP)"       # grm_common.SOURCE_EU_GMP_NCR 와 같은 값(시험이 대조)
NOTES_SCHEMA_VERSION = "grm-ncr-doc-notes/v1"


def md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def load_spec(path: Path | str = SPEC_PATH) -> dict[str, dict[str, Any]]:
    """raw_signal_id → 항목."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {e["raw_signal_id"]: e for e in data["documents"]}
    if len(out) != len(data["documents"]):
        raise ValueError("ncr split spec: raw_signal_id 중복")
    return out


def full_text(row: dict[str, Any]) -> str:
    """문서 1건일 때의 지적 글과 같은 글(findings_extractors 와 같은 이음말, 공백만 접음)."""
    parts = [compact(row.get("ncr_nature"))]
    if compact(row.get("ncr_action")):
        parts.append("Action taken/proposed by the NCA: " + compact(row["ncr_action"]))
    if row.get("source") == EU_SOURCE and compact(row.get("ncr_additional")):
        parts.append("Additional information: " + compact(row["ncr_additional"]))
    return " ".join(p for p in parts if p)


def document_notes(rows: list[dict[str, Any]], spec: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """문서 화면이 쓰는 칸: 기관이 적은 개수(stated) + 나눈 문서에서 어느 줄에도 들지 않은 글(rest·rest_ko)."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        nature = compact(row.get("ncr_nature"))
        entry = spec.get(str(row.get("raw_signal_id") or ""))
        if entry and entry["nature_md5"] != md5(nature):
            entry = None                         # 원문이 바뀌었다 — 옛 판을 읽고 정한 값은 쓰지 않는다
        stated = dict(entry.get("stated") or {}) if entry else stated_counts(nature)
        note: dict[str, Any] = {"source": str(row.get("source") or "")}
        if stated:
            note["stated"] = {k: stated[k] for k in ("total", *GRADES, "other_name") if stated.get(k)}
        if source_text_policy.is_withheld_source(row.get("source")):
            pass                                 # [2026-12-29] MHRA 는 원문 문장(나머지 글)을 화면 자료에 싣지 않는다
        elif entry and entry["action"] == "split":
            note["rest"], note["rest_ko"] = list(entry["rest"]), list(entry["rest_ko"])
        elif not entry:
            items = valid_items(nature, row.get("ncr_items"))
            if items:
                note["rest"] = remainder(full_text(row), [(i["start"], i["end"]) for i in items])
        if len(note) > 1:
            out[str(row.get("document_id") or "")] = note
    out.pop("", None)
    return out
