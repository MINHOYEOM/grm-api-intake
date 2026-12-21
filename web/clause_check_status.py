"""조항 원문 대조일 — 조항 페이지·문서 목차에 "공식 원문과 대조: YYYY-MM-DD" 한 줄을 그릴 값.

원천: `web/data/clause_revision_status.json` — 주간 감시(clause_revision_watch.py --status-file)가 쓰고,
`clause(check):` PR 로 main 에 들어온다. 파일이 없으면(첫 실행 전) 아무것도 그리지 않는다.

★날짜는 지어내지 않는다.
  ok      공식 원천과 일치를 확인한 날(`matched`)을 그린다.
  drift   개정·변경 신호. 마지막으로 일치를 확인한 날을 그대로 두고(앞당기지 않는다) "변경 확인·검토 중"을 붙인다.
  manual  자동 확인 불가 문서 — 그리지 않는다.
  받아오기 실패 주  감시가 이전 기록을 그대로 둔다(새 날짜 없음).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

STATUS_FILE = Path(__file__).resolve().parent / "data" / "clause_revision_status.json"
STATUS_SCHEMA = "grm-clause-revision-status/v1"
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_cache: dict[str, dict[str, Any]] = {}


def load(path: "Path | None" = None) -> dict[str, Any]:
    """문서 키(`<원천>/<문서>`) → 기록. 없거나 깨졌거나 스키마가 다르면 빈 dict(빌드 계속, 줄 없음)."""
    p = STATUS_FILE if path is None else path
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(obj, dict) or obj.get("schema") != STATUS_SCHEMA:
        return {}
    docs = obj.get("docs")
    return docs if isinstance(docs, dict) else {}


def line(docs: dict[str, Any], source_key: str, doc_key: str) -> "dict[str, Any] | None":
    """화면 한 줄의 값 `{"date": "YYYY-MM-DD" 또는 "", "changed": bool}` — 그릴 게 없으면 None."""
    e = docs.get(f"{source_key}/{doc_key}")
    if not isinstance(e, dict):
        return None
    state = e.get("state")
    matched = str(e.get("matched") or "")
    matched = matched if _ISO.match(matched) else ""
    if state == "ok":
        return {"date": matched, "changed": False} if matched else None
    if state == "drift":
        return {"date": matched, "changed": True}
    return None


def lookup(source_key: str, doc_key: str) -> "dict[str, Any] | None":
    """템플릿 전역(`clause_checked`) — 정본 파일을 빌드당 한 번만 읽는다."""
    if "docs" not in _cache:
        _cache["docs"] = load()
    return line(_cache["docs"], source_key, doc_key)
