"""용어 카드 → 조항 페이지 링크 (2026-12-17, 4축 연결 — 용어→조항).

근거는 **조항 페이지가 실제로 건 용어 링크**다. 조항 페이지(`/clauses/…`·`/findings/clause/…`)가 용어 카드로
링크하면(본문 툴팁·핵심 용어·그 조항을 근거로 든 용어) 그 용어 카드는 같은 조항 페이지로 되돌아 링크한다.
추측은 없다 — 조항 페이지가 만든 연결의 역방향일 뿐이고, 조항 페이지가 링크하지 않은 용어는 빈칸이다.

읽는 자리는 **빌드 산출물 HTML**이다(렌더 시점의 두 번째 사본이 아니라 실제로 쓴 파일). 그래서 조항 페이지의
링크 규칙이 바뀌어도 용어 카드가 저절로 따라가고, 둘이 갈라질 수 없다. 용어 카드는 그래서 조항 페이지를
다 쓴 뒤에 쓴다(render.py).

[2026-12-23] render.py 는 페이지를 쓰는 순간 **그 파일에 쓴 글자**에서 용어 id 를 뽑아 둔다(`page_term_ids`).
다 쓴 뒤 파일 수천 장을 다시 열면, 새 파일을 열 때마다 백신이 검사하는 Windows PC 에서 빌드가 몇십 분씩 멈췄다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

#: 조항 페이지로 치는 사이트 경로(언어 접두사 `en/` 는 떼고 비교한다).
CLAUSE_TREES = ("clauses/", "findings/clause/")
_TERM_HREF = re.compile(r'href="(?:\.\./)*glossary/([a-z0-9][a-z0-9-]*)/"')
_INDEX = "index.html"


def site_href(out_file: str, lang_prefix: str) -> str:
    """`en/clauses/a/b/index.html` → `clauses/a/b/` (그 언어 트리 안의 주소). 그 트리가 아니면 ''."""
    f = out_file.replace("\\", "/")
    if lang_prefix:
        if not f.startswith(lang_prefix):
            return ""
        f = f[len(lang_prefix):]
    elif f.startswith("en/"):
        return ""
    if not f.endswith("/" + _INDEX) or not f.startswith(CLAUSE_TREES):
        return ""
    return f[: -len(_INDEX)]


def page_term_ids(out_file: str, html: str) -> "set[str] | None":
    """조항 페이지로 쓸 HTML 이 링크한 용어 id 집합. 조항 트리의 페이지가 아니면 None."""
    if not (site_href(out_file, "") or site_href(out_file, "en/")):
        return None
    return set(_TERM_HREF.findall(html))


def scan_clause_pages(out_dir: Path, written: Iterable[str], lang_prefix: str,
                      known_hrefs: "set[str]",
                      seen: "dict[str, set[str]] | None" = None) -> "dict[str, set[str]]":
    """{조항 페이지 주소: 그 페이지가 링크한 용어 id 집합}. 용어 링크가 없는 페이지는 뺀다.
    `seen` 은 쓸 때 뽑아 둔 {파일: 용어 id}(page_term_ids) — 거기 없는 파일만 다시 읽는다.
    `known_hrefs` 에 없는 주소(색인·문서 목차)는 조항 페이지가 아니다."""
    seen = seen or {}
    out: dict[str, set[str]] = {}
    for f in written:
        href = site_href(f, lang_prefix)
        if not href or href not in known_hrefs:
            continue
        ids = seen.get(f)
        if ids is None:
            ids = set(_TERM_HREF.findall((Path(out_dir) / f).read_text(encoding="utf-8")))
        if ids:
            out[href] = ids
    return out


def invert(page_terms: "dict[str, set[str]]") -> "dict[str, list[str]]":
    """{용어 id: [조항 페이지 주소 …]} — 주소 순(결정론)."""
    inv: dict[str, set[str]] = {}
    for href, ids in page_terms.items():
        for tid in ids:
            inv.setdefault(tid, set()).add(href)
    return {tid: sorted(h) for tid, h in inv.items()}


def groups_for_term(hrefs: "list[str]", labels: "dict[str, dict[str, str]]") -> "list[dict[str, Any]]":
    """용어 하나의 조항 주소들 → 묶음 [{label, n, items:[{href, label, title}]}] — 묶음은 라벨의 group 기준,
    묶음·항목 모두 입력 순서(= 주소 순)를 지킨다."""
    order: list[str] = []
    by: dict[str, list[dict[str, str]]] = {}
    for h in hrefs:
        lab = labels.get(h)
        if not lab:
            continue
        g = lab["group"]
        if g not in by:
            order.append(g)
            by[g] = []
        by[g].append({"href": h, "label": lab["code"], "title": lab.get("title") or ""})
    return [{"label": g, "n": len(by[g]), "items": by[g]} for g in order]
