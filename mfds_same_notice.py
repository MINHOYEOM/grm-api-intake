#!/usr/bin/env python3
"""식약처 '같은 고시' 판정 — 통로마다 다른 번호로 들어온 한 고시를 한 묶음으로 본다.

같은 고시가 세 통로로 들어온다: 국가법령정보센터 목록(`admrul-…`·`law-…`), 고시전문 게시판
(`data0005-…`), 최근 개정 법령 게시판(`data0008-…`). 문서번호가 서로 달라 카드가 여러 장이 되고,
지난 호에 실린 고시가 며칠 늦게 법령센터 번호로 다시 올라온다(2026-12-24 실측).

**확실할 때만 묶는다.** 다른 고시를 묶으면 소식 하나가 사라지고, 못 묶으면 카드가 한 장 더 나올 뿐이다.
두 행이 같은 고시이려면 아래가 모두 맞아야 한다.
  · 둘 다 확정 문서다. 행정예고·입법예고·공고·(안)·정정·폐지, 여러 규정을 한 글에 담은 제목은 읽지 않는다.
  · 서로 다른 통로에서 왔다. 같은 게시판의 두 글은 다른 소식으로 본다.
  · 규정 이름이 같다(띄어쓰기·가운뎃점·괄호 모양 차이만 무시).
  · 종류(고시·예규·훈령·법률·대통령령·총리령)와 제정·일부개정·전부개정이 어긋나지 않는다.
  · 번호가 둘 다 있으면 번호가 같고 날짜 차이가 31일 이내다. 한쪽이라도 번호가 없으면 날짜가 같다.
한 묶음 안의 **모든 쌍**이 이 조건을 채워야 한다. 하나라도 어긋나면 그 묶음 전체를 따로 둔다.

순수 함수만 있다(네트워크·DB 없음). 쓰는 곳: grm_handoff(카드 묶기)·grm_queue(지난 호 재등장 닫기).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable

from grm_common import SOURCE_MFDS

#: 묶기 대상 통로 → 대표를 고를 때의 순서(앞이 우선). 최근 개정 법령 게시판에는 개정 이유·신구 대비가
#: 첨부로 있고, 고시전문 게시판에는 고시 전체가, 법령센터 목록에는 번호·날짜만 있다.
CHANNELS = ("data0008", "data0005", "admrul", "law")
_BOARDS = frozenset({"data0008", "data0005"})

MAX_NUMBERED_GAP_DAYS = 31

_TIER_ORDER = {"Tier 3": 0, "Tier 2": 1, "Tier 1": 2}

# 확정 문서가 아니거나 한 글에 한 규정이라고 볼 수 없는 제목 — 읽지 않는다(= 묶지 않는다).
_NOT_FINAL_RE = re.compile(r"예고|공고|정정|폐지|철회|취소|재검토|\(\s*안\s*\)|(?:고시|규정|개정|제정|령)\s*안(?![가-힣])")
_NUMBER_RE = re.compile(r"제\s*(\d{1,6}(?:\s*-\s*\d{1,5})?)\s*호")
_DATE_RE = re.compile(r"\d{4}\s*[.\-]\s*\d{1,2}\s*[.\-]\s*\d{1,2}\s*\.?")
_KINDS = ("고시", "예규", "훈령", "법률", "대통령령", "총리령")
_QUOTED_RE = re.compile(r"[「『'\"]([^「」『』'\"]+)[」』'\"]")
# 규정 이름을 뺀 나머지에 이 낱말만 남아야 제목을 다 읽은 것이다.
_TITLE_WORDS_RE = re.compile(
    r"식품의약품안전처|식약처|일부|전부|개정|제정|고시|전문|알림|예규|훈령|법률|대통령령|총리령")
_TAIL_RE = re.compile(
    r"(?:\s*(?:(?:일부|전부)\s*개정|개정|제정|고시|전문|알림|\([^()]*\)))+\s*$")


@dataclass(frozen=True)
class Notice:
    """한 행이 가리키는 고시. `number`·`kind`·`revision` 은 모르면 빈 값이다."""
    key: str          # source::document_id
    channel: str
    name: str         # 비교용으로 다듬은 규정 이름
    number: str       # "2026-92" · "227"
    kind: str
    revision: str     # 제정 · 일부개정 · 전부개정
    day: str          # YYYY-MM-DD


def _nfkc(text: Any) -> str:
    # 'ㆍ'(U+318D)는 NFKC 가 옛한글 모음으로 바꿔 글자처럼 남는다 — 먼저 가운뎃점으로 맞춘다.
    s = unicodedata.normalize("NFKC", str(text or "").replace("\u318d", "·"))
    return s.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')


def normalize_name(text: Any) -> str:
    """규정 이름 비교 키 — 한글·영문·숫자만 남긴다(`시험·검사` = `시험ㆍ검사` = `시험 검사`)."""
    return "".join(ch for ch in _nfkc(text).lower() if ch.isalnum())


def normalize_number(text: Any) -> str:
    """`2026-92` · `02175` → `2175` · `2026 - 92` → `2026-92`. 번호 모양이 아니면 빈 값."""
    s = re.sub(r"\s+", "", _nfkc(text))
    s = re.sub(r"^제(.*)호$", r"\1", s)
    if not re.fullmatch(r"\d{1,6}(?:-\d{1,5})?", s):
        return ""
    return "-".join(p.lstrip("0") or "0" for p in s.split("-"))


def _revision(text: str) -> str:
    s = re.sub(r"\s+", "", text)
    found = {w for w in ("일부개정", "전부개정", "제정") if w in s}
    return found.pop() if len(found) == 1 else ""


def parse_board_title(title: Any) -> "tuple[str, str, str, str] | None":
    """게시판 제목 → (이름, 번호, 종류, 제개정). 끝까지 읽지 못하면 None(= 묶지 않는다)."""
    t = _nfkc(title).strip()
    if not t or _NOT_FINAL_RE.search(t):
        return None
    quoted = _QUOTED_RE.findall(t)
    if len(quoted) > 1:
        return None
    if quoted:
        name = quoted[0]
        rest = _QUOTED_RE.sub(" ", t, count=1)
    else:
        m = _TAIL_RE.search(t)
        if m is None or not m.start():
            return None
        name, rest = t[:m.start()], m.group(0)
    numbers = _NUMBER_RE.findall(rest)
    if len(numbers) > 1 or _NUMBER_RE.search(name):
        return None
    left = _TITLE_WORDS_RE.sub("", _DATE_RE.sub("", _NUMBER_RE.sub("", rest)))
    if re.sub(r"[\s(),.\[\]]", "", left):
        return None                        # 모르는 말이 남았다 — '외 2건'·'시행규칙'·'신구대비' 등
    kinds = {k for k in _KINDS if k in rest}
    number = normalize_number(numbers[0]) if numbers else ""
    normalized = normalize_name(name)
    if len(normalized) < 4:
        return None
    return normalized, number, kinds.pop() if len(kinds) == 1 else "", _revision(rest)


def _api_kind(text: str) -> str:
    found = [k for k in _KINDS if k in text]
    return found[0] if len(found) == 1 else ""


def _iso_day(value: Any) -> str:
    s = str(value or "")[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def notice_of(row: dict[str, Any], raw: "dict[str, Any] | None") -> "Notice | None":
    """handoff 행 + 원문 raw → 고시. 대상 통로가 아니거나 확실히 읽지 못하면 None."""
    if row.get("source") != SOURCE_MFDS:
        return None
    doc = str(row.get("document_id") or "")
    channel = doc.split("-", 1)[0]
    if channel not in CHANNELS:
        return None
    raw = raw or {}
    title = row.get("headline") or raw.get("title") or ""
    day = _iso_day(row.get("date"))
    if not day:
        return None
    if channel in _BOARDS:
        parsed = parse_board_title(title)
        if parsed is None:
            return None
        name, number, kind, revision = parsed
    else:
        if _NOT_FINAL_RE.search(_nfkc(title)) or "폐지" in str(raw.get("제개정구분명") or ""):
            return None
        name = normalize_name(title)
        number = normalize_number(raw.get("발령번호") or raw.get("공포번호"))
        kind = _api_kind(str(raw.get("행정규칙종류") or raw.get("법령구분명") or ""))
        revision = _revision(str(raw.get("제개정구분명") or ""))
        if len(name) < 4:
            return None
    return Notice(f"{SOURCE_MFDS}::{doc}", channel, name, number, kind, revision, day)


def same_notice(a: Notice, b: Notice) -> bool:
    """두 행이 **확실히** 같은 고시인가."""
    if a.channel == b.channel or a.name != b.name:
        return False
    if a.kind and b.kind and a.kind != b.kind:
        return False
    if a.revision and b.revision and a.revision != b.revision:
        return False
    if a.number and b.number:
        gap = abs((date.fromisoformat(a.day) - date.fromisoformat(b.day)).days)
        return a.number == b.number and gap <= MAX_NUMBERED_GAP_DAYS
    return a.day == b.day


def group_notices(notices: Iterable[Notice]) -> tuple[list[list[Notice]], list[list[Notice]]]:
    """(묶음들, 애매해서 따로 둔 묶음들). 묶음은 2건 이상이고 안의 모든 쌍이 `same_notice` 다."""
    by_name: dict[str, list[Notice]] = {}
    for n in sorted(set(notices), key=lambda x: x.key):
        by_name.setdefault(n.name, []).append(n)
    groups: list[list[Notice]] = []
    unsure: list[list[Notice]] = []
    for name in sorted(by_name):
        left = by_name[name]
        while left:
            comp, frontier = [left[0]], [left[0]]
            left = left[1:]
            while frontier:                 # 이어지는 행을 모두 모은다
                cur = frontier.pop()
                linked = [n for n in left if same_notice(cur, n)]
                left = [n for n in left if n not in linked]
                comp.extend(linked)
                frontier.extend(linked)
            if len(comp) < 2:
                continue
            comp.sort(key=lambda x: x.key)
            clique = all(same_notice(a, b) for i, a in enumerate(comp) for b in comp[i + 1:])
            (groups if clique else unsure).append(comp)
    return groups, unsure


def has_text(raw: "dict[str, Any] | None") -> bool:
    """이 행에 고시 글(안내 글·전문)이 있는가 — 번호·날짜 목록만 있는 행과 가른다."""
    raw = raw or {}
    return any(str(raw.get(k) or "").strip()
               for k in ("description", "law_go_kr_body_excerpt", "mfds_attachment_text"))


def representative_key(row: dict[str, Any], raw: "dict[str, Any] | None",
                       section: str = "") -> tuple[Any, ...]:
    """대표를 고르는 순서(작을수록 우선): 본문 구역 → 등급 → 글 있음 → 통로 → 문서번호.

    등급을 글보다 앞에 두어 묶기 때문에 등급이 낮아지는 일이 없게 한다.
    """
    doc = str(row.get("document_id") or "")
    channel = doc.split("-", 1)[0]
    return (section == "watch", _TIER_ORDER.get(str(row.get("signal_tier") or ""), 9),
            not has_text(raw), CHANNELS.index(channel) if channel in CHANNELS else 9, doc)
