"""FDA 경고서한 저장 본문에서 '판정 구간'을 읽는 공용 함수(순수 · 의존 없음).

[머리말 보존 2026-12-23] `wl_body_full` 은 서한 첫 단락(인사말 바로 뒤)부터 끝까지 빠짐없이 담는다 — 저장 단계에서는
자르지 않는다. 위반항목·등급·지적·공개 범위 판정은 종전처럼 위반 서술이 시작되는 곳부터 읽어야 하므로, 그 위치를
추출할 때 정해 함께 저장한다. 저장 본문에서 앵커를 다시 찾지 않는다(1,446건 중 277건이 다른 곳을 가리킨다).

  `wl_body_main_start`  판정 구간이 시작되는 글자 위치(0부터, 코드포인트). 0 이면 칸이 없다.
  `wl_body_main_skip`   [시작, 끝) — 판정 구간 안에서 건너뛸 내용 없는 도입구("… including, but not limited to, the
                        following"). 앞에 남길 문장이 있을 때만 생긴다.

공개 범위(scope_status)를 정하는 DB 트리거(migration 200)도 같은 규칙으로 읽는다 — 규칙을 바꾸면 함께 바꾼다
(tests/test_wl_scope_main_body_200.py).

두 칸이 없는 행(12-23 이전 저장분 · 머리말이 없는 서한)은 본문 전체가 판정 구간이다.
"""
from __future__ import annotations

from typing import Any

MAIN_START_KEY = "wl_body_main_start"
MAIN_SKIP_KEY = "wl_body_main_skip"
POSITION_KEYS = (MAIN_START_KEY, MAIN_SKIP_KEY)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class WlBody(str):
    """서한 전문 + 판정 구간 위치. (본문, status) 튜플 계약을 바꾸지 않고 위치를 함께 나른다.

    위치가 없거나 본문 범위를 벗어나면 버린다(전체가 판정 구간)."""

    main_start: int
    main_skip: tuple[int, int] | None

    def __new__(cls, text: str, main_start: Any = 0, main_skip: Any = None) -> "WlBody":
        obj = super().__new__(cls, text)
        n = len(text)
        obj.main_start = main_start if _is_int(main_start) and 0 < main_start < n else 0
        obj.main_skip = None
        if (isinstance(main_skip, (list, tuple)) and len(main_skip) == 2 and all(map(_is_int, main_skip))
                and obj.main_start < main_skip[0] < main_skip[1] < n):
            obj.main_skip = (main_skip[0], main_skip[1])
        return obj

    @property
    def main(self) -> str:
        text = str(self)
        if self.main_skip is None:
            return text[self.main_start:]
        cut, resume = self.main_skip
        return f"{text[self.main_start:cut].strip()} {text[resume:]}"

    def positions(self) -> dict[str, Any]:
        """raw 에 함께 저장할 위치 칸(없으면 빈 dict)."""
        out: dict[str, Any] = {}
        if self.main_start:
            out[MAIN_START_KEY] = self.main_start
        if self.main_skip:
            out[MAIN_SKIP_KEY] = list(self.main_skip)
        return out


def stored_body(raw: dict[str, Any]) -> WlBody:
    """저장 raw → 위치를 단 전문."""
    return WlBody(str(raw.get("wl_body_full") or ""), raw.get(MAIN_START_KEY), raw.get(MAIN_SKIP_KEY))


def main_body(raw: dict[str, Any]) -> str:
    """위반항목·등급·지적 추출과 공개 범위 판정이 읽는 구간."""
    return stored_body(raw).main
