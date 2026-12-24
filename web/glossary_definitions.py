"""용어 카드의 '규정의 정의' — 규정 원문의 용어 조항에 적힌 정의를 그대로 보여 준다(2026-12-24).

어느 용어가 어느 조항의 정의와 같은 뜻인지는 사람이 읽고 정했다(`data/glossary_definitions.json`). 그 파일에는
조항 id 와 정의가 시작하고 끝나는 글귀만 있고, 보여 줄 문장은 조항 원문(`data/clauses/`)에서 잘라 온다. 그래서
사본이 생기지 않는다. 글귀를 원문에서 못 찾으면 그 정의는 싣지 않는다(시험이 잡는다).

한 줄 정의(easy)와 거의 같은 말이면 칸을 만들지 않고 조항 링크만 준다 — 같은 말을 두 번 읽히지 않게.
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from typing import Any

FILE = Path(__file__).resolve().parent / "data" / "glossary_definitions.json"
#: 보여 주는 순서. 식약처 국문이 먼저다.
ORDER = ("mfds_gmp", "eu_gmp", "ich", "fda_guidance", "mhra_guidance")
SHOWN = 2          # 펼치지 않아도 보이는 개수
SAME = 0.6         # 이 이상 닮으면 '거의 같은 말'
#: 한 분야의 의약품에만 쓰는 정의가 든 해외 문서 — 이름을 함께 보여 준다. 식약처 별표는 모두 이름을 붙인다.
SCOPED = {("ich", "q7"), ("eu_gmp", "annex2"), ("eu_gmp", "annex6"), ("eu_gmp", "annex13"), ("eu_gmp", "annex14")}
_MFDS_BYL = re.compile(r"\[별표 [^\]]+\]")
_HEAD = re.compile(r"^[“\"'‘][^”\"'’]{2,90}[”\"'’]\s*(?:이란|란|은|는)\s*")


def load(path: Path = FILE) -> dict[str, list[dict[str, str]]]:
    return json.loads(path.read_text(encoding="utf-8"))["items"]


def excluded(path: Path = FILE) -> list[dict[str, str]]:
    """이름은 같지만 싣지 않은 정의와 그 까닭."""
    return json.loads(path.read_text(encoding="utf-8"))["excluded"]


def cut(text: str, start: str, end: str) -> str:
    """원문에서 start 로 시작해 end 로 끝나는 글귀. 못 찾거나 start 가 두 번 나오면 ''."""
    i = text.find(start)
    if i < 0 or text.find(start, i + 1) >= 0:
        return ""
    j = text.find(end, i)
    return text[i:j + len(end)] if j >= 0 else ""


def _source(source_key: str, doc_code: str) -> "tuple[str, str]":
    """('식약처 GMP 규정', '[별표 1]') · ('EU GMP', 'Annex 1') · ('ICH', 'Q7')"""
    if source_key == "mfds_gmp":
        m = _MFDS_BYL.search(doc_code)
        return "식약처 GMP 규정", m.group(0) if m else ""
    lead = "EU GMP" if source_key == "eu_gmp" else doc_code.split(" ", 1)[0]
    return lead, doc_code[len(lead):].strip()


def _plain(s: str) -> str:
    return re.sub(r"[\s·\-‐–/,.]", "", s).casefold()


def same_words(easy: str, definition: str) -> bool:
    a, b = _plain(easy), _plain(_HEAD.sub("", definition))
    return bool(a and b) and difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= SAME


def build(view: dict[str, Any], easy: dict[str, str],
          items: "dict[str, list[dict[str, str]]] | None" = None) -> dict[str, dict[str, Any]]:
    """{용어 id: {shown, more, links}}. view 는 그 언어 트리의 조항 뷰라, 영문판에는 식약처 국문이 들어가지 않는다."""
    clauses = {c["id"]: (key, d, c) for (key, _), d in view.get("index", {}).items() for c in d["clauses"]}
    out: dict[str, dict[str, Any]] = {}
    for term, rows in (load() if items is None else items).items():
        if term not in easy:
            continue
        defs = []
        for r in rows:
            hit = clauses.get(r["clause"])
            if not hit or not hit[2]["href"]:
                continue
            key, doc_view, c = hit
            text = cut("\n\n".join(c["paras"]), r["start"], r["end"])
            if not text:
                continue
            agency, doc = _source(key, doc_view["code"])
            title = doc_view["title"] if key == "mfds_gmp" or (key, doc_view["key"]) in SCOPED else ""
            defs.append({"rank": ORDER.index(key), "agency": agency, "doc": doc, "title": title, "href": c["href"],
                         "lang": "ko" if key == "mfds_gmp" else "en", "paras": text.split("\n\n")})
        if not defs:
            continue
        defs.sort(key=lambda d: d["rank"])
        if same_words(easy[term], " ".join(defs[0]["paras"])):
            out[term] = {"shown": [], "more": [], "links": defs}
        else:
            out[term] = {"shown": defs[:SHOWN], "more": defs[SHOWN:], "links": []}
    return out
