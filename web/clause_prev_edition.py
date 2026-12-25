"""[개정 전후 비교 2026-12-25] 조항 화면의 '바뀐 내용' 한 줄과 '이전 판 보기'.

데이터: web/data/clause_prev_editions.json — 뜻이 바뀐 조항만 담는다. 이전 판 본문은 공식 원문 그대로(무절단),
문단 짝(pairs)과 한 줄 설명은 사람이 두 판을 읽고 맞춘 값이다. 별표 11 처럼 번호가 다시 매겨진 문서는
번호끼리 맞추면 틀리므로 짝을 여기서 계산하지 않는다.
현재 본문의 지문(sha)이 자료와 다르면 그 조항은 그리지 않는다 — 다시 개정된 조항에 옛 비교를 보이지 않는다.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from markupsafe import Markup, escape

DATA_FILE = Path(__file__).resolve().parent / "data" / "clause_prev_editions.json"
SCHEMA = "grm-clause-prev-editions/v1"
#: 두 문단이 이보다 덜 겹치면 낱말 표시를 하지 않는다(새로 쓴 문단은 표시가 본문을 가린다).
MARK_MIN_RATIO = 0.35
_cache: dict[str, Any] = {}


def load(path: "Path | None" = None) -> dict[tuple[str, str, str], dict[str, Any]]:
    path = path or DATA_FILE
    if not path.is_file():
        return {}
    obj = json.loads(path.read_text(encoding="utf-8"))
    if obj.get("schema") != SCHEMA:
        return {}
    return {(i["source"], i["doc"], i["number"]): i for i in obj["items"]}


def paras(text: str) -> list[str]:
    return [p for p in (text or "").split("\n\n") if p.strip()]


def text_sha(text: str) -> str:
    """조항 데이터(web/data/clauses/*.json)의 sha 와 같은 지문."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def same_wording(a: str, b: str) -> bool:
    """맨 앞 항 번호, 띄어쓰기·문장부호·대소문자와 '하여야/해야' 만 다르면 같은 문장으로 본다."""
    def n(s: str) -> str:
        return re.sub(r"[\W_]+", "", s[len(_LABEL.match(s).group()):]).lower().replace("하여야", "해야")
    return n(a) == n(b)


_LABEL = re.compile(r"(?:(?:[가-힣]\.|\d{1,2}\)|\([A-Za-z0-9]{1,5}\))\s+)?")


def _key(token: str) -> str:
    return token.strip().replace("하여야", "해야")


def mark(before: str, after: str) -> tuple[Markup, Markup]:
    """이전 문단의 빠진 말은 <del>, 현재 문단의 들어온 말은 <ins>. 글자는 원문 그대로다.
    맨 앞 항 번호(가.·1)·(a))와 '하여야/해야' 차이는 표시하지 않는다."""
    lx, ly = _LABEL.match(before).group(), _LABEL.match(after).group()
    x, y = re.findall(r"\S+\s*", before[len(lx):]), re.findall(r"\S+\s*", after[len(ly):])
    sm = difflib.SequenceMatcher(None, [_key(t) for t in x], [_key(t) for t in y], autojunk=False)
    if not x or not y or sm.ratio() < MARK_MIN_RATIO:
        return escape(before), escape(after)

    def wrap(tokens: list[str], tag: str) -> Markup:
        s = "".join(tokens)
        core = s.rstrip()
        return Markup(f"<{tag}>{{}}</{tag}>{{}}").format(core, s[len(core):]) if core else escape(s)

    left, right = escape(lx), escape(ly)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            left += escape("".join(x[i1:i2]))
            right += escape("".join(y[j1:j2]))
        else:
            left += wrap(x[i1:i2], "del")
            right += wrap(y[j1:j2], "ins")
    return left, right


def view(item: "dict[str, Any] | None", sha: str, text: str, lang: str) -> "dict[str, Any] | None":
    """템플릿이 그릴 값. 자료가 없거나 현재 본문이 자료와 다르면 None."""
    if not item or item["sha"] != sha:
        return None
    summary = item["summary_en"] if lang == "en" else item["summary_ko"]
    if not summary:
        return None
    out = {"kind": item["kind"], "effective": item["effective"], "summary": summary, "prior": None, "pairs": [], "full": []}
    prior = item.get("prior")
    if not prior:
        return out
    now = paras(text)
    own = paras(prior["text"])
    also = prior.get("also") or {}
    old = own + paras(also.get("text", ""))
    shown: set[int] = set()
    times = Counter(i for bi, _ in item["pairs"] for i in bi)
    for bi, ai in item["pairs"]:
        b, a = "\n\n".join(old[i] for i in bi), "\n\n".join(now[i] for i in ai)
        if b and a and same_wording(b, a):
            continue
        shown |= set(bi)
        left, right = mark(b, a) if b and a else (escape(b), escape(a))
        if any(times[i] > 1 for i in bi):
            left = escape(b)        # 두 문단으로 나뉜 이전 문단 — 다른 쪽으로 간 문장을 지워진 말로 보이지 않는다
        last = out["pairs"][-1] if out["pairs"] else None
        if last and (not b and not last["before"] or not a and not last["after"]):
            side, text_ = ("before", left) if b else ("after", right)   # 한쪽만 있는 문단이 이어지면 한 칸에 모은다
            last[side] = last[side] + "\n\n" + text_
            continue
        out["pairs"].append({"before": left, "after": right})
    out["prior"] = {k: prior[k] for k in ("number", "title", "edition", "url")}
    out["prior"]["also"] = {k: also[k] for k in ("number", "title")} if also else None
    # 대조에 이미 다 나온 이전 판 본문은 되풀이하지 않는다.
    out["full"] = [] if shown >= set(range(len(own))) else own
    return out


def lookup(source_key: str, clause: dict[str, Any], doc_key: str, lang: str) -> "dict[str, Any] | None":
    """템플릿 전역(`clause_prev_edition`) — 자료 파일은 빌드당 한 번만 읽는다."""
    if "items" not in _cache:
        _cache["items"] = load()
    text = "\n\n".join(clause.get("paras") or [])
    return view(_cache["items"].get((source_key, doc_key, clause["number"])),
                text_sha(text), text, lang)
