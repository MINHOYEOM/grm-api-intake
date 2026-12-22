"""FDA 경고서한 저장 본문에서 '판정 구간'을 읽는 공용 함수(순수 · 의존 없음).

[머리말 보존 2026-12-23] `wl_body_full` 은 서한 첫 단락(인사말 바로 뒤)부터 담는다 — 저장 단계에서는 자르지 않는다.
위반항목·등급·지적 추출은 종전처럼 위반 서술이 시작되는 곳부터 읽어야 하므로, 그 위치를 추출할 때 정해
`wl_body_main_start` 로 함께 저장한다. 저장 본문에서 앵커를 다시 찾지 않는다(1,446건 중 277건이 다른 곳을 가리킨다).
이 칸이 없는 행(12-23 이전 저장분 · 머리말이 없는 서한)은 본문 전체가 판정 구간이다.
"""
from __future__ import annotations

from typing import Any

MAIN_START_KEY = "wl_body_main_start"


class WlBody(str):
    """서한 전문 + 판정 구간 시작 위치. (본문, status) 튜플 계약을 바꾸지 않고 위치를 함께 나른다."""

    main_start: int

    def __new__(cls, text: str, main_start: int = 0) -> "WlBody":
        obj = super().__new__(cls, text)
        obj.main_start = main_start if valid_main_start(text, main_start) else 0
        return obj

    @property
    def main(self) -> str:
        return str(self)[self.main_start:]


def valid_main_start(text: str, start: Any) -> bool:
    return isinstance(start, int) and not isinstance(start, bool) and 0 < start < len(text)


def stored_body(raw: dict[str, Any]) -> WlBody:
    """저장 raw → 위치를 단 전문. 위치가 없거나 범위를 벗어나면 0(전체가 판정 구간)."""
    return WlBody(str(raw.get("wl_body_full") or ""), raw.get(MAIN_START_KEY) or 0)


def main_body(raw: dict[str, Any]) -> str:
    """위반항목·등급·지적 추출이 읽는 구간."""
    return stored_body(raw).main
