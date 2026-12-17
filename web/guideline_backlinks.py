"""가이드라인 → 용어·조항 링크의 역방향 (2026-12-17, 4축 연결 — 가이드라인↔용어·조항).

근거는 자료실 항목이 이미 건 연결뿐이다(`library_guideline_meta.json` 의 glossary·clauses → 카탈로그 뷰의
`glossary_links`·`clause_links`). 그 뷰를 거꾸로 뒤집어 용어 카드와 조항 문서 페이지에 "관련 가이드라인"으로 싣는다.
추측은 없다. 대체됨·초안·폐지 판은 상태 칩을 그대로 달고, 대체된 판에는 현행판 링크가 있으면 함께 싣는다.
"""
from __future__ import annotations

from typing import Any


def item_anchor(item_id: str) -> str:
    """자료실 항목 `<li>` 의 앵커 id (library_catalog.html 과 같은 규칙)."""
    return f"lib-{item_id}"


def invert(catalogs: "list[dict[str, Any]]") -> "tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]":
    """(용어 id → 항목들, 조항 문서 경로 → 항목들). 항목 = {href, label, title, status, status_label, current}.
    href 는 그 언어 트리 안의 자료실 주소(`library/<카탈로그>/#lib-<id>`). 입력 순서(카탈로그·항목)를 지킨다."""
    by_term: dict[str, list[dict[str, Any]]] = {}
    by_doc: dict[str, list[dict[str, Any]]] = {}
    for cat in catalogs:
        for grp in cat["groups"]:
            for it in grp["items"]:
                row = {
                    "href": f"library/{cat['slug']}/#{item_anchor(it['id'])}",
                    "label": it.get("code") or "",
                    "title": it["title"],
                    "status": it.get("status") or "",
                    "status_label": it.get("status_label") or "",
                    "current": it.get("superseded_by"),
                }
                for g in it.get("glossary_links") or []:
                    by_term.setdefault(g["href"].split("/")[1], []).append(row)
                for c in it.get("clause_links") or []:
                    by_doc.setdefault(c["href"], []).append(row)
    return by_term, by_doc
