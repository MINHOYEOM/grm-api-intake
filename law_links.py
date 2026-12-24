# -*- coding: utf-8 -*-
"""국가법령정보센터 API 주소 → 공개 주소. 표준 라이브러리만 쓴다(웹 빌드도 import 한다)."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_LAW_API_LINK_RE = re.compile(r"(?:https?://(?:www\.)?law\.go\.kr)?/DRF/[^\s\"'<>()]+", re.I)


def _public_law_link(match: "re.Match[str]") -> str:
    parts = urlsplit(match.group(0).replace("&amp;", "&"))
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.upper() != "OC"]
    q = {k.lower(): v for k, v in query}
    target, base = q.get("target", ""), "https://www.law.go.kr/LSW/"
    if target == "admrul" and re.fullmatch(r"[0-9]+", q.get("id", "")):
        return f"{base}admRulLsInfoP.do?admRulSeq={q['id']}"
    if target == "law" and re.fullmatch(r"[0-9]+", q.get("mst", "")):
        ef = q.get("efyd", "")
        return f"{base}lsInfoP.do?lsiSeq={q['mst']}" + (f"&efYd={ef}" if re.fullmatch(r"[0-9]{8}", ef) else "")
    # 모르는 형식 — 공개 주소를 지어내지 않고 이용자 ID 만 뺀다.
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def public_law_links(text: str) -> str:
    """글(또는 주소) 안의 국가법령정보센터 API 주소를 누구나 여는 공개 주소로 바꾼다.

    API 응답의 상세링크에는 우리 이용자 ID(`OC=`)가 붙어 온다. 그 값만 빼면 "사용자인증에
    실패" 화면이 나오므로(2026-12-24 확인) 같은 문서의 공개 주소로 바꾼다. 다른 글은 그대로다.
    """
    if not text or "/drf/" not in text.lower():
        return text
    return _LAW_API_LINK_RE.sub(_public_law_link, text)


def public_law_links_deep(value: Any) -> Any:
    """dict·list 안의 모든 문자열에 `public_law_links` 를 적용한 새 값."""
    if isinstance(value, str):
        return public_law_links(value)
    if isinstance(value, dict):
        return {k: public_law_links_deep(v) for k, v in value.items()}
    if isinstance(value, list):
        return [public_law_links_deep(v) for v in value]
    return value
