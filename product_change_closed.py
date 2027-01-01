#!/usr/bin/env python3
"""새 규제 자동 연결: 사람이 확인을 끝낸 '못 이은 줄'(product_change_closed.json). product_change_auto.py 가 부른다.

줄 하나씩 닫는다. 같은 글의 다른 줄은 이슈에 그대로 남는다. 닫은 까닭은 네 가지다(KINDS).
다시 이슈에 올리는 때(날마다 견준다. 닫은 기록은 사람이 고칠 때까지 그대로 둔다)
  - watch 에 맞는 정상 품목(수출용 제외)이 seen 에 없다: 확인한 뒤에 새로 생겼거나 다시 정상이 되었다
  - seen 의 품목이 제품명·주성분·성상 가운데 하나가 바뀌었다(지문이 다르다)
  - 글의 화면(본문과 붙임 목록)이 확인할 때와 다르다. 이름도 번호도 그대로 둔 채 붙임의 속만 바꾼 것은 알지 못한다
품목이 없어진 것은 올리지 않는다. 다시 확인했으면 이슈에 적힌 새 지문을 seen·page 에 옮기고 checked_on 을 고친다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import product_change_rules as rules

FILE = Path(__file__).resolve().parent / "product_change_closed.json"
KINDS = {"none": "허가 자료에 맞는 정상 품목이 없다", "other": "품목은 있으나 이 줄의 대상이 아니다", "text": "제제를 짚지 않거나 말만 바뀐 개정이다",
         "unsure": "공식 자료의 문구로 정할 수 없어 잇지 않는다"}
WATCH = {"main", "not_main", "name", "generic", "form", "amount"}
PAGE_DAYS = 365             # 확인한 지 이만큼 지난 글은 화면을 다시 받지 않는다. 허가 자료는 계속 견준다
AGAIN = "다시 봄: "


@dataclass
class Row:
    row: str                    # 이슈에 적힌 줄 그대로
    kind: str
    why: str
    checked_on: str
    watch: dict[str, Any] = field(default_factory=dict)
    seen: dict[str, str] = field(default_factory=dict)          # {품목기준코드: 지문}

    def __post_init__(self) -> None:
        # '31품목'의 수는 품목이 없어지기만 해도 바뀐다. 늘어난 것은 watch 가 안다
        self.rx = re.sub(r"\d+품목", r"\\d+품목", re.escape(cell(self.row))) + rf"(?: \({AGAIN}[^()]*\))?"


@dataclass
class Closed:
    doc: str
    title: str
    date: str
    url: str
    page: str                   # 확인할 때 본 화면의 지문
    rows: list[Row]


def cell(text: str) -> str:
    """이슈에 적는 모양. 표와 이름 부르기가 깨지지 않게 한다."""
    return re.sub(r"\s+", " ", text).replace("|", "/").replace("@", "@\u200b").strip()


def load(path: Path = FILE) -> list[Closed]:
    out, ids = [], set()
    for x in json.loads(path.read_text(encoding="utf-8"))["docs"]:
        c = Closed(**{**x, "rows": [Row(**{**r, "seen": dict(s.split(" ") for s in r.get("seen", []))}) for r in x["rows"]]})
        bad = c.doc in ids or not c.title or not rules.OFFICIAL.match(c.url) or not re.fullmatch(r"[0-9a-f]{12}", c.page) or not c.rows or len({r.row for r in c.rows}) != len(c.rows)
        ids.add(c.doc)
        dt.date.fromisoformat(c.date)
        for r in c.rows:
            dt.date.fromisoformat(r.checked_on)
            # 품목 이야기인 줄은 무엇을 지켜볼지 적어야 닫을 수 있다. 품목이 있다고 한 줄은 견준 품목도 적는다
            bad |= r.kind not in KINDS or not r.row or not r.why or bool(set(r.watch) - WATCH) \
                or (bool(r.watch) or bool(r.seen)) == (r.kind == "text") or r.kind != "text" and not set(r.watch) & {"main", "name", "generic"} \
                or r.kind in ("other", "unsure") and not r.seen \
                or not all(re.fullmatch(r"\d{9}", k) and re.fullmatch(r"[0-9a-f]{10}", v) for k, v in r.seen.items())
        if bad:
            raise ValueError(f"{c.doc}: 닫은 줄에는 글의 주소와 지문, 까닭과 날짜, 지켜볼 조건과 견준 품목이 있어야 한다")
        out.append(c)
    return out


def item_print(it: rules.Item) -> str:
    """제품명·주성분 코드·성상의 지문."""
    chart = re.sub(r"[ \t\r\n]", "", it.chart)
    return hashlib.md5("|".join((it.name, ",".join(sorted(it.main)), chart)).encode()).hexdigest()[:10]


def page_print(page: str, files: Iterable[dict[str, str]]) -> str:
    return hashlib.sha256(re.sub(r"\s", "", page + "".join(f["name"] + f["url"] for f in files)).encode()).hexdigest()[:12]


def watched(w: dict[str, Any], permits: rules.Permits) -> list[rules.Item]:
    """지켜볼 조건에 드는 정상 품목. main 은 모두 있어야 하고 not_main 은 하나라도 있으면 뺀다(주성분 이름, 정규식).
    제형(form)과 함량(amount)은 허가 자료에서 읽히고 다를 때만 뺀다. 읽히지 않으면 남겨 사람이 본다."""
    out = []
    for it in permits.items.values():
        if not it.active or rules.export_only(it.name):
            continue
        name = re.sub(r"\s", "", it.name)
        if "name" in w and not re.search(w["name"], name) or "generic" in w and w["generic"] not in rules._generic_names(it.name):
            continue
        mains = [re.sub(r"\s", "", permits.codes.get(c, c)) for c in it.main]
        if not all(any(re.search(m, x) for x in mains) for m in w.get("main", ())) or any(re.search(m, x) for m in w.get("not_main", ()) for x in mains):
            continue
        if "form" in w and (forms := rules.forms_of(it.name) | rules.chart_forms(it.chart)) and w["form"] not in forms:
            continue
        if "amount" in w and (said := rules.amounts(it.name)) and not said & rules.amounts(w["amount"]):
            continue
        out.append(it)
    return out


def reopened(shut: Iterable[Closed], permits: rules.Permits, pages: dict[str, str]) -> dict[str, dict[str, str]]:
    """{글: {줄: 다시 봐야 하는 까닭}}. pages = 이번에 받은 화면의 지문(받지 않은 글은 없다)."""
    out: dict[str, dict[str, str]] = {}
    for c in shut:
        for r in c.rows:
            why = []
            if pages.get(c.doc, c.page) != c.page:
                why.append(f"원문 화면이 바뀌었다 {pages[c.doc]}")
            now = {it.seq: item_print(it) for it in watched(r.watch, permits)} if r.watch else {}
            now.update({s: item_print(permits.items[s]) for s in r.seen if s in permits.items and permits.items[s].active})
            for label, seqs in (("새 품목", [s for s in now if s not in r.seen]), ("품목의 허가 내용이 바뀌었다", [s for s in now if r.seen.get(s, now[s]) != now[s]])):
                if seqs:
                    why.append(f"{label} " + " · ".join(f"{s} {now[s]}" for s in sorted(seqs)[:5]) + (f" 외 {len(seqs) - 5}품목" if len(seqs) > 5 else ""))
            if why:
                out.setdefault(c.doc, {})[r.row] = "; ".join(why)
    return out


def mark(row: str, why: str) -> str:
    return f"{row} ({AGAIN}{why})"


def left(unlinked: Iterable[str], c: Closed | None, again: dict[str, str]) -> list[str]:
    """이번에 다시 읽은 글의 못 이은 줄에서 닫은 줄을 뺀다. 다시 봐야 하는 줄은 까닭을 붙여 남긴다."""
    out = []
    for u in unlinked:
        r = next((r for r in c.rows if re.fullmatch(r.rx, cell(u))), None) if c else None
        if not r:
            out.append(u)
        elif r.row in again:
            out.append(mark(u, again[r.row]))
    return out


def strip(line: str, c: Closed) -> str:
    """이슈 본문에 이미 적힌 '- [제목](주소) 날짜: 줄, 줄'에서 닫은 줄을 뺀다. 남은 줄이 없으면 빈 글."""
    m = re.match(r"(- \[.*?\]\(https://[^)\s]+\) \d{4}-\d\d-\d\d: )(.*)$", line)
    if not m:
        return line
    rest = m.group(2)
    for r in c.rows:
        rest = re.sub(rf"(?:^|, ){r.rx}(?=, |$| 외 \d+줄$)", "", rest)
    rest = re.sub(r"^, ", "", rest)
    return m.group(1) + rest if rest else ""


def summary(shut: Iterable[Closed], again: dict[str, dict[str, str]]) -> str:
    """실행 요약에만 적는다. 이슈에서 뺀 것이 조용히 사라지지 않게 한다."""
    lines = []
    for kind, label in KINDS.items():
        rows = [(c, r) for c in shut for r in c.rows if r.kind == kind and r.row not in again.get(c.doc, {})]
        if rows:
            lines += ["", f"{label} ({len(rows)}줄)", ""]
            lines += [f"- [{cell(c.title)}]({c.url}) {cell(r.row)} → {cell(r.why)} ({r.checked_on})" for c, r in rows]
    return "\n확인을 끝내 이슈에서 뺀 줄입니다.\n" + "\n".join(lines) + "\n" if lines else ""
