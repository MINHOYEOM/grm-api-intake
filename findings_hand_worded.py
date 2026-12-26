#!/usr/bin/env python3
"""표기를 사람이 정한 지적 글을 자동 작업이 원문 표기로 되돌리지 못하게 막는다. [2026-12-26]

개인을 가리키는 말을 역할 표기(`[name omitted]`·`[회장]` 등)로 바꾼 글은 저장된 영문이 원문과 다르다. 그래서
같은 서한을 다시 뽑거나 본문이 바뀌면 원문 표기의 글이 '새 지적'으로 들어가거나 저장된 글을 덮을 수 있다.

명단(`docs/findings_hand_worded.json`)에는 서한 번호와 글 번호만 둔다. 이름도, 이름이나 글의 해시도 적지 않는다
(짧은 이름의 해시는 맞혀 볼 수 있다). 막은 것은 버리지 않고 번호로 알린다. 글 내용은 로그에 남기지 않는다.

  · 넣기: 명단 서한에서 저장된 번호가 아닌 글은 넣지 않는다(사람이 번호로 승인하면 넣는다).
  · 덮기: 저장된 글에 있는 역할 표기가 새 글에서 줄어들면 쓰지 않는다. 아직 표기를 바꾸지 않은 글에는 효과가 없다.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

LEDGER = Path(__file__).resolve().parent / "docs" / "findings_hand_worded.json"
SCHEMA_VERSION = "grm-findings-hand-worded/v1"
_RAW_ID_RE = re.compile(r"rawsig-[0-9a-f]{24}")
_FINDING_ID_RE = re.compile(r"finding-[0-9a-f]{24}")
# 역할 표기 — 원문에 흔한 '[sic]'·'[from your website …]' 과 섞이지 않게 쓰는 말만 적는다. 새 표기는 여기에 더한다.
LABELS = (
    "name omitted", "recipient", "founder", "President", "Executive Chairman", "Consultant A", "Consultant B",
    "Medical Affairs executive", "Diabetes and Obesity executive", "company physician", "clinical investigator",
    "이름 생략", "수신인", "창립자", "대표", "회장", "자문의 A", "자문의 B",
    "메디컬 부문 임원", "당뇨·비만 부문 임원", "임상시험자",
)
_LABEL_RE = re.compile(r"\[(?:" + "|".join(re.escape(x) for x in LABELS) + r")\]")


@lru_cache(maxsize=None)
def hand_worded(path: Path = LEDGER) -> dict[str, frozenset[str]]:
    """{서한 번호: 글 번호들}. 파일이 없거나 모양이 틀리면 ValueError — 모르고 지나가면 막는 장치가 꺼진다."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data["items"]
        if data["schema_version"] != SCHEMA_VERSION or not isinstance(items, list):
            raise ValueError("schema")
        out: dict[str, set[str]] = {}
        for it in items:
            rid, fid = it["raw_signal_id"], it["finding_id"]
            if set(it) != {"raw_signal_id", "finding_id"} or not _RAW_ID_RE.fullmatch(rid) or not _FINDING_ID_RE.fullmatch(fid):
                raise ValueError("item")
            out.setdefault(rid, set()).add(fid)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{path.name} 을 읽을 수 없다: {type(exc).__name__}") from None
    return {rid: frozenset(ids) for rid, ids in out.items()}


def split_held(findings: list[dict[str, Any]], stored_ids: Iterable[str], approved_ids: Iterable[str] = (),
               ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """(넣어도 되는 글, 막은 글의 번호들). 명단 서한의 글은 이미 저장된 번호이거나 사람이 승인한 번호일 때만 지나간다."""
    ledger = hand_worded()
    allowed = {str(i) for i in stored_ids} | {str(i) for i in approved_ids}
    keep, held = [], []
    for f in findings:
        rid, fid = str(f.get("raw_signal_id") or ""), str(f.get("finding_id") or "")
        if rid not in ledger or fid in allowed:
            keep.append(f)
        else:
            held.append({"raw_signal_id": rid, "finding_id": fid})
    return keep, held


def held_message(held: list[dict[str, str]]) -> str:
    """막은 글을 번호로만 알리는 한 줄."""
    return (f"표기를 사람이 정한 서한의 새 글 {len(held)}건은 넣지 않음(확인 필요): "
            + ", ".join(f"{h['raw_signal_id']}/{h['finding_id']}" for h in held))


def loses_wording(finding_id: str, old_text: Any, new_text: Any) -> bool:
    """명단 글의 역할 표기가 새 글에서 하나라도 줄어드는가."""
    if not any(finding_id in ids for ids in hand_worded().values()):
        return False
    old, new = (Counter(_LABEL_RE.findall(str(t or ""))) for t in (old_text, new_text))
    return bool(old - new)
