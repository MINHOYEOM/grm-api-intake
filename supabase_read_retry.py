#!/usr/bin/env python3
"""Supabase(PostgREST) 읽기 — 일시 오류에만, 정한 횟수만 다시 읽는다.

[2026-12-22] 지적사항 읽기 세 곳(월간 주제 모음·브리프 주간 현황·검토 대기 큐)이 HTTP 500 으로 죽었다. DB 로그의
세 건 모두 SQLSTATE 57014(statement timeout)였다. 같은 스캔이 평소 15~50ms, 어떤 순간에는 3초를 넘고, 바로 다시
읽으면 15ms 로 돌아온다(12-22 실측). 그래서 잠깐 기다렸다 다시 읽는 것이 맞는 수리다.

다시 읽는 경우: 연결 실패·응답 시간 초과, HTTP 502·503·504, HTTP 500 이면서 본문 code 가 일시 SQLSTATE 인 것.
다시 읽지 않는 경우: 4xx(권한·요청 오류)와 그 밖의 500(함수·스키마 결함). 다시 읽어도 같으므로 바로 실패한다.
횟수를 다 쓰면 마지막 응답(또는 예외)을 그대로 돌려준다 — 실패를 감추지 않는다. 판정은 부르는 쪽이 한다.
로그에는 HTTP 상태와 SQLSTATE 만 남긴다(URL·키·예외 본문 금지).
"""
from __future__ import annotations

import re
import sys
import time
from typing import Any, Callable

import requests

#: 재시도 전 대기(초). 길이 = 재시도 횟수(첫 시도 별도) → 최대 4회 읽고 끝낸다.
DEFAULT_WAITS: tuple[float, ...] = (5.0, 20.0, 45.0)
TRANSIENT_HTTP = frozenset({502, 503, 504})
#: 57014 문장 시간 초과 · 53300 연결 수 초과 · 57P03 기동 중 · 40001 직렬화 실패 · 40P01 교착 · 55P03 잠금 대기 초과
TRANSIENT_SQLSTATE = frozenset({"57014", "53300", "57P03", "40001", "40P01", "55P03"})
_SQLSTATE_RE = re.compile(r"[0-9A-Z]{5}")


def error_label(resp: Any) -> str:
    """'http_500/57014' 꼴. 본문에 SQLSTATE 가 없으면 'http_500'."""
    code = _sqlstate(resp)
    return f"http_{resp.status_code}" + (f"/{code}" if code else "")


def _sqlstate(resp: Any) -> str:
    try:
        body = resp.json()
    except ValueError:
        return ""
    code = str(body.get("code") or "") if isinstance(body, dict) else ""
    return code if _SQLSTATE_RE.fullmatch(code) else ""


def is_transient(resp: Any) -> bool:
    if resp.status_code in TRANSIENT_HTTP:
        return True
    return resp.status_code == 500 and _sqlstate(resp) in TRANSIENT_SQLSTATE


def get(url: str, *, http: Any = None, waits: "tuple[float, ...]" = DEFAULT_WAITS,
        sleeper: "Callable[[float], None] | None" = None, **kwargs: Any) -> Any:
    """`requests.get` 과 같은 인자. 일시 오류면 waits 만큼 쉬며 다시 읽고, 끝까지 실패하면 마지막 결과를 돌려준다."""
    http = http or requests
    sleeper = sleeper or time.sleep
    for i in range(len(waits) + 1):
        last = i == len(waits)
        try:
            resp = http.get(url, **kwargs)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            if last:
                raise
            why = type(exc).__name__
        else:
            if last or not is_transient(resp):
                return resp
            why = error_label(resp)
        print(f"일시 오류({why}) — {waits[i]:g}초 뒤 다시 읽는다({i + 1}/{len(waits)})", file=sys.stderr)
        sleeper(waits[i])
    raise AssertionError("unreachable")
