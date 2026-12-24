"""[조항 읽기 블록 2026-12-16] 조항별 지적사례 페이지(`/findings/clause/`)의 '조항 내용' — 순수 함수.

왜: 지적사례 페이지에 조항 원문이 한 줄도 없어, 처음 온 독자는 그 조항이 무엇을 요구하는지 몰랐다.
화면은 항목((a)·(b)…) 단위로 국문 참고 번역과 원문을 나란히 두고, 문장 짝 강조(A)·항목별 FDA 인용
건수(B)·다른 조항 링크(C)·항목 주소 복사(E)·용어 툴팁을 붙인다.

이 모듈은 문자열만 다룬다(이스케이프·링크 HTML 은 render.py 가 만든다 — 툴팁 표면 선택이 거기 있다).
  · `sentence_spans`  — 문장 경계(나란히 보기 짝 강조용). 짝은 국문·원문 문장 수가 같을 때만 단다.
  · `cfr_xref_spans`  — 본문의 `§ 211.68`·`§§ 211.180 및 211.182` 같은 21 CFR 조항 언급.
  · `group_items`     — 문단(라벨·깊이) → 최상위 항목 + 하위 항목, 항목 주소(#b·#b-3).
  · `cfr_item_counts` — FDA 실사 인용 집계(clause_citations 스냅샷)의 항목 코드 → 항목 주소별 건수.
  · `mfds_rows`       — 식약처 별표 원문(HWP 문단 단위 줄)을 번호 모양으로 호·절·목·세목으로 나눈다.

규율: 본문은 자르지 않는다. 나눈 조각을 이으면 원래 문자열과 같다(시험이 지킨다). 판단은 글자 모양으로만 한다.
"""
from __future__ import annotations

import re
from typing import Any

# ── 문장 경계 ─────────────────────────────────────────────────────────────

#: 문장 끝 뒤 공백. 영어는 다음 글자가 대문자·여는 괄호·따옴표일 때만(소수점·약어 오분할 방지).
_EN_BREAK = re.compile(r"(?<=[.;:])\s+(?=[A-Z(\"“‘§])")
#: 이 꼬리로 끝나는 '.' 는 문장 끝이 아니다(약어).
_EN_ABBR = ("e.g.", "i.e.", "U.S.", "No.", "Nos.", "etc.", "Inc.", "vs.", "Co.", "Ltd.", "Dr.", "Mr.", "St.")
#: 국문은 마침표·쌍점·쌍반점 뒤 공백이면 끊는다(법령 문장은 '…한다.'·'…같다:' 로 끝난다).
_KO_BREAK = re.compile(r"(?<=[.;:])\s+")
#: 마침표 바로 앞이 숫자나 로마자 한 글자면 끊지 않는다(예: '1.' 목록·'U.S.').
_KO_NOBREAK_TAIL = re.compile(r"(?:\d|[A-Za-z])[.]$")


def sentence_spans(text: str, lang: str) -> list[tuple[int, int]]:
    """[(시작, 끝)] — 이으면(공백 포함) 원문 전체를 덮는다. 빈 문자열이면 []."""
    if not text:
        return []
    rx = _KO_BREAK if lang == "ko" else _EN_BREAK
    spans: list[tuple[int, int]] = []
    start = 0
    for m in rx.finditer(text):
        head = text[start:m.start()]
        if lang == "ko":
            if _KO_NOBREAK_TAIL.search(head):
                continue
        elif head.endswith(_EN_ABBR):
            continue
        if head.strip():
            spans.append((start, m.start()))
            start = m.end()
    if text[start:].strip() or not spans:
        spans.append((start, len(text)))
    return spans


# ── 21 CFR 조항 언급 ──────────────────────────────────────────────────────

_SEC = r"(\d{1,4}\.\d+)((?:\([a-z0-9]{1,4}\))*)"
_CFR_HEAD = re.compile(r"§§?\s*" + _SEC)
#: 앞 언급에 이어지는 번호 — 쉼표·and·or·through·및·또는·부터·까지 뒤. 괄호만 오는 항목 언급('(d)')은 건너뛴다.
_CFR_CONT = re.compile(r"(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or|through|및|또는|부터|내지)\s+|\s*~\s*)"
                       r"(?:\([a-z0-9]{1,4}\)\s*(?:,\s*)?(?:(?:and|or|또는|및)\s+)?)*" + _SEC)


def cfr_xref_spans(text: str) -> list[tuple[int, int, str]]:
    """[(시작, 끝, '211.180')] — 번호 글자만 덮는다(§ 기호는 링크 밖). 겹치지 않고 위치순."""
    out: list[tuple[int, int, str]] = []
    for m in _CFR_HEAD.finditer(text):
        out.append((m.start(1), m.end(2) if m.group(2) else m.end(1), m.group(1)))
        pos = m.end()
        while True:
            c = _CFR_CONT.match(text, pos)
            if not c:
                break
            out.append((c.start(1), c.end(2) if c.group(2) else c.end(1), c.group(1)))
            pos = c.end()
    out.sort()
    keep: list[tuple[int, int, str]] = []
    for s in out:
        if not keep or s[0] >= keep[-1][1]:
            keep.append(s)
    return keep


# ── 항목 묶기 ─────────────────────────────────────────────────────────────


def _key(label: str) -> str:
    """'(a)'→'a' · '(3)'→'3' · '가.'→'가' · '1)'→'1' · '7.1'→'7-1'."""
    return label.strip().strip("().").replace(".", "-")


def group_items(rows: list[dict[str, Any]], top_depth: int = 1) -> list[dict[str, Any]]:
    """문단 행([{label, depth, …}]) → 최상위 항목 목록 [{row, anchor, path, subs:[{row, anchor, path}]}].

    depth `top_depth` 이하(또는 라벨 없음)가 새 항목을 연다. 그보다 깊은 행은 바로 앞 최상위 항목 아래로
    들어간다(첫 행이 하위 깊이면 그 행이 최상위가 된다). `top_depth` 는 21 CFR·EU·ICH 가 1(기본),
    식약처 별표 호가 2 다 — 호 원문은 목('가.')부터 시작하므로 가.·나.·다. 가 모두 최상위, 1)·(1) 이 그 아래다
    (2026-12-16 #2268 후속: 종전엔 '가.' 하나만 최상위라 '나.' 의 주소가 '가-나' 였다). 주소: 최상위 '(b)'→'b', 그 아래 '(3)'→'b-3',
    더 아래 '(i)'→'b-3-i'. 라벨 없는 문단은 'p{n}'. 같은 주소가 다시 나오면 '-2'·'-3' 을 붙인다."""
    items: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    stack: list[str] = []

    def uniq(a: str) -> str:
        seen[a] = seen.get(a, 0) + 1
        return a if seen[a] == 1 else f"{a}-{seen[a]}"

    for n, r in enumerate(rows, 1):
        label = r.get("label") or ""
        depth = r.get("depth") or 0
        if not items or depth <= top_depth or not label:
            k = _key(label) if label else f"p{n}"
            stack = [k]
            items.append({"row": r, "anchor": uniq(k), "path": list(stack), "subs": []})
            continue
        lvl = max(1, depth - top_depth)
        stack = stack[:lvl] + [_key(label)]
        items[-1]["subs"].append({"row": r, "anchor": uniq("-".join(stack)), "path": list(stack)})
    return items


# ── 항목별 FDA 인용 건수 ───────────────────────────────────────────────────

_ITEM_CODE = re.compile(r"^21 CFR (\d{1,4}\.\d+)((?:\([a-z0-9]{1,4}\))+)$")


def cfr_item_counts(citations: "dict[str, Any] | None", section: str) -> dict[str, dict[str, Any]]:
    """{'b': {'code': '21 CFR 211.67(b)', 'n': 264}, 'b-3': {...}} — FDA 실사 인용 집계에서 이 섹션의
    항목 코드만. n = 그 코드를 인용한 실사 수(스냅샷의 inspections). 스냅샷이 없으면 {}."""
    out: dict[str, dict[str, Any]] = {}
    for c in (citations or {}).get("codes") or []:
        m = _ITEM_CODE.match(c.get("code") or "")
        if not m or m.group(1) != section:
            continue
        key = "-".join(re.findall(r"\(([a-z0-9]{1,4})\)", m.group(2)))
        out[key] = {"code": c["code"], "n": int(c.get("inspections") or 0)}
    return out


# ── 식약처 별표 원문 ──────────────────────────────────────────────────────

#: 줄 첫머리 번호 모양 → 깊이. 순서가 중요하다('7.1' 을 '7.' 보다 먼저 본다).
_MFDS_SHAPES: tuple[tuple[re.Pattern, int], ...] = (
    (re.compile(r"^(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s+"), 1),   # 7.1 시험관리 — 절
    (re.compile(r"^(\d{1,2}\.)\s*"), 1),                         # 7. — 호
    (re.compile(r"^([가-하허호후]\.)\s*"), 2),                      # 가. — 목(허·호·후는 범위 밖)
    (re.compile(r"^(\d{1,2}\))\s*"), 3),                         # 1) — 세목
    (re.compile(r"^(\(\d{1,2}\)|[①-⑳])\s*"), 4),                 # (1)·① — 그 아래
)


def mfds_rows(text: str) -> list[dict[str, Any]]:
    """식약처 별표 원문(official_text) → [{label, gap, depth, body, raw}].

    한 줄 = HWP 문단 하나. 번호 모양으로 시작하는 줄이 새 행을 연다. 번호 없는 줄은 바로 앞 행에 줄바꿈째
    이어 붙인다(문단이 중간에서 끊겨도 항목이 쪼개지지 않게). 앞 공백은 보지 않는다(정본에 들여쓰기가 없다).
    무손실: '\\n'.join(r['raw'] for r in rows) == text."""
    rows: list[dict[str, Any]] = []
    for line in (text or "").split("\n"):
        probe = line.lstrip()
        hit = None
        for rx, depth in _MFDS_SHAPES:
            m = rx.match(probe)
            if m:
                hit = (m, depth)
                break
        if hit is None and rows:
            rows[-1]["raw"] += "\n" + line
            rows[-1]["body"] += "\n" + line
            continue
        if hit is None:
            rows.append({"label": "", "gap": "", "depth": 0, "body": line, "raw": line})
            continue
        m, depth = hit
        lead = line[:len(line) - len(probe)]
        rows.append({"label": m.group(1), "gap": probe[len(m.group(1)):m.end()], "lead": lead,
                     "depth": depth, "body": probe[m.end():], "raw": line})
    return rows
