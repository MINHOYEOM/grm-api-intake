"""LLM 슬롯 주입 헬퍼 — v16 프롬프트 델타를 scaffold 빈슬롯 브리프에 결정론 주입.

운영 콘텐츠 트랙의 브리지: v16 프롬프트가 산출하는 **LLM 슬롯 델타 JSON**
(`{cards:{card.id:{슬롯}}, tldr:[]}`)을 `card_scaffold.assemble_web_brief` 가 만든
**빈 슬롯 grm-web-card/v1 브리프**에 `card.id` 로 주입해 **산문 채운 완성 브리프 JSON**을
만든다(수기 병합 제거).

설계 가드(추가만):
  - **순수·결정론**: 같은 (brief, delta) → 바이트 동일 출력. 네트워크·현재시각·LLM 호출 0.
  - **코드 verbatim 필드 불가침**: `facts`·`quotes[].original`·`sources`·`headline_target`·
    배지(agency·card_type·category·modality·evidence_*·signal_*·type_tag)·render_order/
    group/group_label·id·merged_* 는 절대 변경 안 함. 주입은 LLM 슬롯에만:
    title_issue·summary·key_facts·implication·checks·비KO quotes[].translation + brief.tldr
    (+ 선택 hook_line·en.hook_line).
  - **평문 가드**: 주입 값에 표현 틀 마크업(`{{`·`<callout`·`<table`·`###`·`> `·선행 `- `·`**`)
    이 있으면 거부(LLM 마크업 유출 방어 — 값은 평문이어야 렌더 안전).
  - **positional 번역**: `quotes_translation[j]` ↔ `card.quotes[j]`. 비KO("") 자리만 채우고
    KO(null) 자리는 그대로 둔다. 길이 어긋나면 실패.
  - **길이(§13.1-12)**: title_issue ≤25자 · key_facts ≤4 · checks 2~3 · tldr 3 — 위반 시 실패.

`card_scaffold.py`·`web/render.py`·골든·워크플로는 불변(이 모듈은 신규 추가).
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# 입력 A scaffold 가 LLM 채울 자리로 둔 빈 placeholder(card_scaffold.to_web_card §3):
#   문자열 슬롯="" · 리스트 슬롯=[] · 비KO quote translation="" · KO quote translation=None.
# 주입 대상 슬롯(코드 필드 아님) — 이 키만 델타에서 카드로 옮긴다.
_STR_SLOTS = ("title_issue", "summary", "implication")
_LIST_SLOTS = ("key_facts", "checks")
# [11-09] 선택 슬롯 `hook_line` — 카드 제목 아래 핵심 한 줄(STYLE.md §12). 없어도 통과한다.
# 한국어는 카드 최상위 `hook_line`, 영문은 `en.hook_line`. 길이 상한은 web/render.py 의
# HOOK_LINE_MAX_CHARS 와 같은 값(tests 가 일치를 확인). 금칙어·숫자 근거 대조는 렌더가
# 박스를 숨기는 방식으로 판정하므로 여기서는 형식(문자열·평문·길이)만 막는다.
_OPTIONAL_STR_SLOTS = ("hook_line",)
_HOOK_LINE_MAX = {"ko": 40, "en": 90}

# 평문 가드(§3·불변식 #6) — 슬롯 값에 들어가면 안 되는 표현 틀 마크업 부분문자열.
# `> `(인용)·`- `(불릿)은 선행/줄머리 형태만 마크업으로 본다(문장 중간의 하이픈/부등호 허용).
_MARKUP_SUBSTRINGS = ("{{", "<callout", "<table", "<tr", "<td", "###", "**")

# 길이 한도(§13.1-12). title_issue 는 문자 수(한글 1자=1), 리스트는 항목 수.
_MAX_TITLE_ISSUE = 25
_MAX_KEY_FACTS = 4
_CHECKS_RANGE = (2, 3)      # 포함 범위
_TLDR_LEN = 3


class SlotInjectionError(ValueError):
    """주입 검증 실패(코드 가드 위반) — 메시지에 사유 목록."""


@dataclass
class InjectionReport:
    """주입 검증 결과. errors 가 비어야 주입 가능(strict)."""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _markup_violation(value: str) -> str | None:
    """평문 슬롯 값의 마크업 토큰(없으면 None). 선행/줄머리 `> `·`- ` 포함."""
    for tok in _MARKUP_SUBSTRINGS:
        if tok in value:
            return tok
    if value.startswith("> ") or "\n> " in value:
        return "> "
    if value.startswith("- ") or "\n- " in value:
        return "- "
    return None


def _check_str_slot(report: InjectionReport, cid: str, key: str, value: Any) -> None:
    if not isinstance(value, str):
        report.errors.append(f"{cid}.{key}: 문자열이어야 함 (got {type(value).__name__})")
        return
    tok = _markup_violation(value)
    if tok is not None:
        report.errors.append(f"{cid}.{key}: 마크업 토큰 {tok!r} — 평문만 허용")


def _check_list_slot(report: InjectionReport, cid: str, key: str, value: Any) -> None:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        report.errors.append(f"{cid}.{key}: 문자열 리스트여야 함")
        return
    for i, item in enumerate(value):
        tok = _markup_violation(item)
        if tok is not None:
            report.errors.append(f"{cid}.{key}[{i}]: 마크업 토큰 {tok!r} — 평문만 허용")


def validate_injection(brief: dict[str, Any], delta: dict[str, Any]) -> InjectionReport:
    """주입 전 검증(순수). errors=코드 가드 위반(주입 차단), warnings=비차단 보고.

    검사: card.id 정합(누락/유령) · positional 번역 길이·KO null 보존 · 평문 가드 ·
    길이(§13.1-12) · 슬롯 타입. 네트워크·현재시각 0.
    """
    report = InjectionReport()
    cards = brief.get("cards") or []
    delta_cards = delta.get("cards") or {}
    if not isinstance(delta_cards, dict):
        report.errors.append("delta.cards 는 {card.id: {슬롯}} 객체여야 함")
        delta_cards = {}

    brief_ids = {c.get("id") for c in cards}

    # 유령 키: 델타에 있으나 브리프에 없는 card.id (산문이 어느 카드에도 안 붙음) — 경고.
    for did in delta_cards:
        if did not in brief_ids:
            report.warnings.append(f"delta.cards[{did!r}]: 브리프에 없는 카드 id (무시됨)")

    for card in cards:
        cid = card.get("id", "")
        d = delta_cards.get(cid)
        if d is None:
            report.warnings.append(f"카드 {cid!r}: 델타에 산문 없음 — 슬롯 빈 채로 유지")
            continue
        if not isinstance(d, dict):
            report.errors.append(f"delta.cards[{cid!r}]: 객체여야 함")
            continue

        for key in _STR_SLOTS:
            if key in d:
                _check_str_slot(report, cid, key, d[key])
        if "hook_line" in d:
            _check_hook_line(report, cid, d["hook_line"], "ko")
        if "title_issue" in d and isinstance(d["title_issue"], str):
            if len(d["title_issue"]) > _MAX_TITLE_ISSUE:
                report.errors.append(
                    f"{cid}.title_issue: {len(d['title_issue'])}자 — ≤{_MAX_TITLE_ISSUE} 초과")

        for key in _LIST_SLOTS:
            if key in d:
                _check_list_slot(report, cid, key, d[key])
        if "key_facts" in d and isinstance(d["key_facts"], list):
            if len(d["key_facts"]) > _MAX_KEY_FACTS:
                report.errors.append(
                    f"{cid}.key_facts: {len(d['key_facts'])}개 — ≤{_MAX_KEY_FACTS} 초과")
        if "checks" in d and isinstance(d["checks"], list) and d["checks"]:
            lo, hi = _CHECKS_RANGE
            if not (lo <= len(d["checks"]) <= hi):
                report.errors.append(
                    f"{cid}.checks: {len(d['checks'])}개 — {lo}~{hi} 범위 벗어남")

        _validate_quotes(report, cid, card.get("quotes") or [], d.get("quotes_translation"))

        # [다국어 5단계 2026-09-04] 영문 갈래 — 웹 `/en/` 판이 쓰는 슬롯.
        # ★전부 채우거나 전부 비운다. 하나라도 빠지면 영어 화면에 한국어 한 문단이
        #   섞이므로, 부분 제공은 **경고가 아니라 오류**로 막는다(반쪽 영어 금지).
        if "en" in d:
            _validate_en_block(report, cid, d["en"], ko=d, card_type=card.get("card_type"))

    # [다국어 5단계] brief 영문 tldr — 제공되면 한국어와 같은 규약(정확히 3개·평문).
    if "tldr_en" in delta:
        tldr_en = delta["tldr_en"]
        if not isinstance(tldr_en, list) or not all(isinstance(x, str) for x in tldr_en):
            report.errors.append("delta.tldr_en: 문자열 리스트여야 함")
        elif tldr_en and len(tldr_en) != _TLDR_LEN:
            report.errors.append(
                f"delta.tldr_en: {len(tldr_en)}개 — 정확히 {_TLDR_LEN}개여야 함")
        else:
            for i, item in enumerate(tldr_en):
                tok = _markup_violation(item)
                if tok is not None:
                    report.errors.append(
                        f"delta.tldr_en[{i}]: 마크업 토큰 {tok!r} — 평문만 허용")

    # brief tldr — 제공·비어있지 않으면 정확히 3개(§13.1) + 평문.
    if "tldr" in delta:
        tldr = delta["tldr"]
        if not isinstance(tldr, list) or not all(isinstance(x, str) for x in tldr):
            report.errors.append("delta.tldr: 문자열 리스트여야 함")
        else:
            if tldr and len(tldr) != _TLDR_LEN:
                report.errors.append(f"delta.tldr: {len(tldr)}개 — 정확히 {_TLDR_LEN}개여야 함")
            elif not tldr:
                report.warnings.append("delta.tldr 비어있음 — 브리프 제목이 날짜 파생됨")
            for i, item in enumerate(tldr):
                tok = _markup_violation(item)
                if tok is not None:
                    report.errors.append(f"delta.tldr[{i}]: 마크업 토큰 {tok!r} — 평문만 허용")

    return report


# 영문 갈래의 필수 다섯(전부 채우거나 전부 비운다) — web/render.py CARD_NARRATIVE_FIELDS 와 같다.
_EN_REQUIRED = ("title_issue", "summary", "implication", "key_facts", "checks")
# `en` 이 받는 모든 필드 = 필수 다섯 + 선택 `hook_line`. 여기 없는 키는 "모르는 필드" 로 거부된다.
_EN_FIELDS = _EN_REQUIRED + ("hook_line",)
# 한국어 칸이 비었으면 영문도 비어도 되는 둘 — web/render.py CARD_NARRATIVE_OPTIONAL 과 같다.
_EN_OPTIONAL_IF_KO_EMPTY = ("implication", "checks")
# [2026-11-16 브리프 품질 ③] 소식·지침·고시 카드는 원문에 머리말 사실이 없으면 `key_facts` 도 비운다
# (v16). 이 세 유형에서만 한국어가 비운 `key_facts` 는 영문도 비어도 된다 — web/render.py ·
# company/editorial/merge_parts.py 의 KEY_FACTS_OPTIONAL_CARD_TYPES 와 같다(tests 가 일치를 확인).
KEY_FACTS_OPTIONAL_CARD_TYPES = ("규제 소식", "지침·안내서", "고시·개정법령")


def _en_optional_for(card_type: Any) -> tuple[str, ...]:
    """한국어가 비었으면 영문도 비어도 되는 칸 — 카드 유형에 따라 `key_facts` 가 더해진다."""
    if card_type in KEY_FACTS_OPTIONAL_CARD_TYPES:
        return _EN_OPTIONAL_IF_KO_EMPTY + ("key_facts",)
    return _EN_OPTIONAL_IF_KO_EMPTY


def _slot_filled(value: Any) -> bool:
    if isinstance(value, list):
        return bool([v for v in value if isinstance(v, str) and v.strip()])
    return isinstance(value, str) and bool(value.strip())


def _check_hook_line(report: InjectionReport, cid: str, value: Any, lang: str) -> None:
    """선택 필드 hook_line 형식 검사 — 문자열·평문·길이. 빈 문자열은 '없음' 으로 통과."""
    label = f"{cid}.hook_line" if lang == "ko" else f"{cid}.en.hook_line"
    if not isinstance(value, str):
        report.errors.append(f"{label}: 문자열이어야 함 (got {type(value).__name__})")
        return
    text = " ".join(value.split())
    if not text:
        return
    tok = _markup_violation(value)
    if tok is not None:
        report.errors.append(f"{label}: 마크업 토큰 {tok!r} — 평문만 허용")
    if len(text) > _HOOK_LINE_MAX[lang]:
        report.errors.append(f"{label}: {len(text)}자 — ≤{_HOOK_LINE_MAX[lang]} 초과")


def _validate_en_block(report: InjectionReport, cid: str, en: Any,
                       ko: dict[str, Any] | None = None, card_type: Any = None) -> None:
    """[다국어 5단계] 카드 영문 갈래 검증 — 한국어 슬롯과 **같은 규약**.

    ★부분 제공을 오류로 막는 이유: 다섯 중 넷만 영어면 그 카드가 영어 화면에서 한국어
      한 문단을 달고 나온다. 웹 렌더러도 같은 판정을 하지만(`card_has_english`), 거기서는
      **조용히 그 호 전체를 안 내는 것**으로 끝난다 — 왜 안 나갔는지는 여기서만 드러난다.
    """
    if not isinstance(en, dict):
        report.errors.append(f"delta.cards[{cid!r}].en: 객체여야 함")
        return
    unknown = sorted(set(en) - set(_EN_FIELDS))
    if unknown:
        report.errors.append(f"{cid}.en: 모르는 필드 {unknown}")
    if "hook_line" in en:
        _check_hook_line(report, cid, en["hook_line"], "en")
    ko = ko if isinstance(ko, dict) else {}
    filled = [key for key in _EN_REQUIRED if _slot_filled(en.get(key))]
    # [2026-11-10] implication·checks 는 한국어가 비었으면 영어도 비어도 된다(쓸 원문 정보가
    # 없는 카드). 한국어가 채운 칸은 영어도 채워야 한다 — 짝이 어긋나면 반쪽 영어다.
    optional = _en_optional_for(card_type)
    needed = [key for key in _EN_REQUIRED
              if key not in optional or _slot_filled(ko.get(key))]
    if filled and any(k not in filled for k in needed):
        missing = [k for k in needed if k not in filled]
        report.errors.append(
            f"{cid}.en: 부분 제공 — 빠진 슬롯 {missing}. 한국어가 채운 칸은 영문도 전부 채우거나 "
            "en 을 생략하라")
        return
    if not filled:
        report.warnings.append(f"카드 {cid!r}: en 비어있음 — 이 호는 영어로 발행되지 않는다")
        return
    for key in ("title_issue", "summary", "implication"):
        if key in en:
            _check_str_slot(report, f"{cid}.en", key, en[key])
    if len(en["title_issue"]) > _MAX_TITLE_ISSUE * 2:
        # 영어는 같은 뜻에 글자가 더 든다 — 한도를 두 배로 두되 무한정은 아니다.
        report.errors.append(
            f"{cid}.en.title_issue: {len(en['title_issue'])}자 — 너무 김")
    for key in ("key_facts", "checks"):
        if key in en:
            _check_list_slot(report, f"{cid}.en", key, en[key])
    if len(en.get("key_facts") or []) > _MAX_KEY_FACTS:
        report.errors.append(
            f"{cid}.en.key_facts: {len(en['key_facts'])}개 — ≤{_MAX_KEY_FACTS} 초과")
    lo, hi = _CHECKS_RANGE
    en_checks = en.get("checks") or []
    if en_checks and not (lo <= len(en_checks) <= hi):
        report.errors.append(
            f"{cid}.en.checks: {len(en_checks)}개 — {lo}~{hi} 범위 벗어남")


def _validate_quotes(report: InjectionReport, cid: str, quotes: list[dict[str, Any]],
                     qt: Any) -> None:
    """positional 번역(§2·§3) 검증. qt 없으면 번역 미제공(비차단)."""
    if qt is None:
        if any(q.get("translation") == "" for q in quotes):
            report.warnings.append(
                f"카드 {cid!r}: 비KO 인용 번역 자리({sum(q.get('translation') == '' for q in quotes)}개) "
                "있으나 quotes_translation 미제공 — 번역 빈 채로 유지")
        return
    if not isinstance(qt, list):
        report.errors.append(f"{cid}.quotes_translation: 리스트여야 함")
        return
    if len(qt) != len(quotes):
        report.errors.append(
            f"{cid}.quotes_translation: 길이 {len(qt)} ≠ quotes {len(quotes)} (positional 어긋남)")
        return
    for j, (q, t) in enumerate(zip(quotes, qt)):
        slot = q.get("translation")
        if slot is None:                       # KO 세그먼트 — 번역 주입 금지
            if isinstance(t, str) and t:
                report.errors.append(
                    f"{cid}.quotes_translation[{j}]: KO 세그먼트(null) 자리에 번역 주입 시도")
        elif slot == "":                       # 비KO 빈 자리 — 채울 수 있음
            if isinstance(t, str) and t:
                tok = _markup_violation(t)
                if tok is not None:
                    report.errors.append(
                        f"{cid}.quotes_translation[{j}]: 마크업 토큰 {tok!r} — 평문만 허용")
        else:                                  # 이미 채워진 자리(scaffold 엔 없음) — 방어
            report.warnings.append(
                f"카드 {cid!r}: quotes[{j}] 이미 번역 있음 — quotes_translation[{j}] 무시")


def inject_llm_slots(brief: dict[str, Any], delta: dict[str, Any], *,
                     strict: bool = True) -> dict[str, Any]:
    """델타의 LLM 슬롯을 scaffold 브리프에 주입한 **새 브리프**를 반환(입력 불변, 순수).

    strict=True(기본): 코드 가드 위반(errors) 시 SlotInjectionError. False 면 검증 보고만 하고
    가능한 슬롯을 best-effort 주입(운영 기본은 strict — 잘못된 산문 발행 차단).
    `delta` 에 없는 키는 건드리지 않음(§2). 코드 verbatim 필드는 절대 변경 안 함.
    """
    report = validate_injection(brief, delta)
    if strict and report.errors:
        raise SlotInjectionError("LLM 슬롯 주입 검증 실패:\n  - " + "\n  - ".join(report.errors))

    out = copy.deepcopy(brief)
    delta_cards = delta.get("cards") or {}
    if not isinstance(delta_cards, dict):
        delta_cards = {}

    for card in out.get("cards") or []:
        d = delta_cards.get(card.get("id"))
        if not isinstance(d, dict):
            continue
        for key in _STR_SLOTS:
            if key in d and isinstance(d[key], str):
                card[key] = d[key]
        for key in _LIST_SLOTS:
            if key in d and isinstance(d[key], list):
                card[key] = list(d[key])
        hook = d.get("hook_line")
        if isinstance(hook, str) and hook.strip():
            card["hook_line"] = " ".join(hook.split())
        _inject_quotes(card, d.get("quotes_translation"))
        # [다국어 5단계] 영문 갈래 — **다섯이 전부 있을 때만** 싣는다(validate 가 부분
        # 제공을 이미 막지만, 주입도 같은 판정을 해야 검증을 건너뛴 경로에서도 안전하다).
        en = d.get("en")
        if isinstance(en, dict):
            # [2026-11-10] 한국어가 비운 implication·checks 는 영문도 비어도 완결로 친다.
            optional = _en_optional_for(card.get("card_type"))
            complete = all(
                _slot_filled(en.get(k))
                or (k in optional and not _slot_filled(card.get(k)))
                for k in _EN_REQUIRED)
            if complete:
                card["en"] = {k: (list(en.get(k) or []) if k in _LIST_SLOTS
                                  else (en.get(k) or ""))
                              for k in _EN_REQUIRED}
                en_hook = en.get("hook_line")
                if isinstance(en_hook, str) and en_hook.strip():
                    card["en"]["hook_line"] = " ".join(en_hook.split())

    if "tldr" in delta and isinstance(delta["tldr"], list):
        out.setdefault("brief", {})["tldr"] = list(delta["tldr"])
    if "tldr_en" in delta and isinstance(delta["tldr_en"], list):
        tldr_en = [t for t in delta["tldr_en"] if isinstance(t, str) and t.strip()]
        if tldr_en:
            out.setdefault("brief", {})["en"] = {"tldr": tldr_en}

    return out


def _inject_quotes(card: dict[str, Any], qt: Any) -> None:
    """positional 번역 주입 — 비KO("") 자리에만 채우고 KO(null)는 그대로(§2)."""
    quotes = card.get("quotes") or []
    if not isinstance(qt, list) or len(qt) != len(quotes):
        return                                 # 미제공/어긋남 — validate 가 이미 처리
    for q, t in zip(quotes, qt):
        if q.get("translation") == "" and isinstance(t, str) and t:
            q["translation"] = t


# ─────────────────────────────────────────────────────────────────────────────
# [WL 심층분석 fan-out 2026-07-01] deep_analysis(7번째·선택 슬롯) 주입 — 6종 동결 슬롯
# inject_llm_slots 와 완전 별개 함수(서로 호출 안 함, additive). 카드별 fan-out(카드 1건 =
# 호출 1건, 독립 컨텍스트) 결과를 verify_deep_analysis 게이트로 검증한 뒤에만 주입한다.
# ─────────────────────────────────────────────────────────────────────────────
def inject_deep_analysis(brief: dict[str, Any],
                         deltas: dict[str, dict[str, Any]]) -> InjectionReport:
    """카드별 deep_analysis 델타를 검증 후 주입(in-place — 호출 전 필요시 별도 deepcopy).

    `deltas` = {document_id(=card.id): {"deep_analysis": {5섹션 dict}, "source_text": str}}.
    `source_text` 는 그 카드의 fan-out 입력 원문(handoff `deep_analysis_input.body_full`)이며
    verify_deep_analysis 가 인용 근거 대조에 쓴다.

    카드마다 `verify_deep_analysis.run_deep_analysis_gate`를 통과해야 주입된다. FAIL 카드는
    `card["deep_analysis"]`를 placeholder(None) 그대로 두고 report.errors 에 사유만 남긴다 —
    이 실패가 전체 브리프 발행을 막지 않는다(그 카드는 기존 6슬롯만으로 발행 — graceful
    degrade. 6종 동결 슬롯 트랙과 이 트랙은 서로 독립이라 한쪽 실패가 다른 쪽에 번지지 않는다).
    """
    import verify_deep_analysis as vda
    report = InjectionReport()
    cards_by_id = {c.get("id"): c for c in (brief.get("cards") or []) if isinstance(c, dict)}
    for doc_id, payload in (deltas or {}).items():
        card = cards_by_id.get(doc_id)
        if card is None:
            report.warnings.append(f"deep_analysis[{doc_id!r}]: 브리프에 없는 카드 id (무시됨)")
            continue
        if not isinstance(payload, dict):
            report.errors.append(f"deep_analysis[{doc_id!r}]: 델타는 객체여야 함")
            continue
        # [순서 분리 2026-07-20] 관찰 국문 번역은 **심층분석과 독립**이다 — deterministic_detail
        # 에 붙는 값이라 deep-ready 여부와 무관하다. 종전엔 deep-ready 게이트 뒤에 있어, 결정론
        # 관찰만 되살린 카드(fan-out 없이 `source_text`+`observations_ko` 만 실은 항목)의 번역이
        # 통째로 버려졌고 그대로 두면 `render.validate_483_observations` 가 발행을 막았다.
        _merge_observation_translations(card, payload.get("observations_ko"), report, doc_id)
        _merge_ncr_translations(card, payload.get("ncr_ko"), report, doc_id)
        _merge_wl_violation_translations(card, payload.get("violations_ko"), report, doc_id)
        if "deep_analysis" not in payload:
            continue          # 결정론 재추출·번역 전용 항목(정상) — 심층분석 없음
        if "deep_analysis" not in card:
            report.warnings.append(
                f"deep_analysis[{doc_id!r}]: 이 카드는 대상이 아님"
                "(deep_analysis_ready=False, 무시됨)")
            continue
        da = payload.get("deep_analysis")
        source_text = payload.get("source_text", "")
        if not isinstance(da, dict):
            report.errors.append(f"deep_analysis[{doc_id!r}]: 'deep_analysis' 키가 dict 아님")
            continue
        # [D5c 배선 2026-08-24] WL 카드의 결정론 위반 표제문을 게이트에 넘긴다 — deep 의
        # original 이 표제문 안에 머무는 발췌(=본문 근거 0)를 FAIL 로 차단(병기쌍 파손 사고
        # 재발 방지). wl_violations 블록이 없는 카드는 None → 게이트 동작 기존과 동일.
        dd = card.get("deterministic_detail")
        wl_statements = None
        if isinstance(dd, dict) and dd.get("type") == "wl_violations":
            wl_statements = [str(r.get("statement") or "")
                             for r in (dd.get("violations") or []) if isinstance(r, dict)]
        # [D5b 결정론 수리 2026-08-25] 잘린 483 원문 병기는 **버리지 말고 이어붙인다.**
        # D5b(FAIL) 판정 자체는 옳지만 그 결과가 entry 통째 보류라, 절단 하나 때문에 카드가
        # 심층분석 4섹션을 통째로 잃는다(실측: 07-12 발행분 3장이 이 경로로 죽었고 델타에는
        # 멀쩡한 분석이 그대로 있었다). 잘려나간 부분은 이미 `source_text` 안에 verbatim 으로
        # 있으므로 LLM 재호출 없이 원문 slice 를 붙이면 된다(생성 0 → 환각 0). 경계를 확정
        # 못 하는 항목은 수리하지 않고 남겨 게이트가 그대로 FAIL 시킨다 — 조용한 통과 없음.
        obs_rows = None
        if isinstance(dd, dict) and dd.get("type") == "fda_483_observations":
            obs_rows = [r for r in (dd.get("observations") or []) if isinstance(r, dict)]
        da_repaired, n_repaired, _unrepaired = vda.repair_fda483_original_truncation(
            da, source_text, obs_rows)
        if n_repaired:
            da = da_repaired
            report.warnings.append(
                f"deep_analysis[{doc_id!r}]: 원문 병기 절단 {n_repaired}건을 원문에서 "
                "결정론 복원(생성 0 — source_text verbatim)")
        # [2026-11-16 브리프 품질 ①] 483 은 ②·④ 칸을 비울 수 있다. 키까지 빠뜨려 유형 자동판별이
        # WL 로 떨어지지 않게, 결정론 상세가 483 관찰이고 ② 자리 키가 하나도 없을 때만 유형을 알려 준다
        # (키가 있는 종전 산출물은 자동판별 그대로 — 동작 불변).
        hint = None
        if (isinstance(dd, dict) and dd.get("type") == "fda_483_observations"
                and not any(k in da for k in ("fda_evaluation", "disposition_basis",
                                              "inspectional_significance"))):
            hint = "fda-483"
        gate = vda.run_deep_analysis_gate(da, source_text, card_type=hint,
                                          wl_statements=wl_statements)
        if not gate.ok:
            report.errors.append(
                f"deep_analysis[{doc_id!r}]: 게이트 FAIL {gate.fail_count}건(병합 보류) — "
                f"{gate.report}")
            continue
        card["deep_analysis"] = da
        if gate.warn_count:
            report.warnings.append(
                f"deep_analysis[{doc_id!r}]: 게이트 WARN {gate.warn_count}건(병합은 진행)")
        _merge_observation_translations(card, payload.get("observations_ko"), report, doc_id)
    return report


def _merge_observation_translations(card: dict[str, Any], obs_ko: Any,
                                    report: InjectionReport, doc_id: str) -> None:
    """[원문·국문 병기 2026-07-09] fan-out 이 낸 관찰 statement 국문 번역을 이 카드의
    deterministic_detail.observations 에 **번호(number)로 매칭** 병합(deficiency_ko/detail_ko).

    결정론 English 관찰(수집기 산출)은 그대로 두고 국문만 additive 로 얹는다 → 웹 렌더가
    원문(영문)+국문 병기. 번호가 안 맞거나 관찰 블록이 없으면 조용히 건너뛴다(비차단). 값은
    문자열 강제·평문(렌더러가 이스케이프). deep_analysis 와 독립이라 실패해도 카드는 발행된다.

    [번호 중복 2026-11-20 리허설 1120i] 원문(OCR)이 같은 번호를 두 번 쓰는 483 이 있다 —
    fda483-196399 `1,2,3,5,5,6,7,8`(4 가 5 로 읽힘), fda483-196254 `1,1,2,3,4,1,2,2`(이전 실사 관찰 인용).
    번호 하나에 관찰 하나만 남기던 매칭은 앞선 같은 번호 관찰에 국문을 못 붙여, 기자가 번역을 다 넣어도
    배포 게이트(`render.validate_483_observations`)가 호 전체를 막았다. 그래서 **같은 번호 안에서는
    나온 순서로** 짝짓는다(번호 N 의 k 번째 번역 → 번호 N 의 k 번째 관찰). 같은 번호의 관찰 수와 번역 수가
    다르면 순서를 믿을 수 없으므로 종전대로(그 번호의 마지막 관찰에 마지막 번역) 붙인다 — 번호가 유일한
    정상 카드는 결과가 종전과 같다."""
    if not isinstance(obs_ko, list) or not obs_ko:
        return
    dd = card.get("deterministic_detail")
    if not (isinstance(dd, dict) and dd.get("type") == "fda_483_observations"):
        return
    obs_by_num: dict[str, list[dict[str, Any]]] = {}
    for o in dd.get("observations", []):
        if isinstance(o, dict):
            obs_by_num.setdefault(str(o.get("number")), []).append(o)
    ko_by_num: dict[str, list[dict[str, Any]]] = {}
    for t in obs_ko:
        if isinstance(t, dict):
            ko_by_num.setdefault(str(t.get("number")), []).append(t)
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    seen: dict[str, int] = {}
    for t in obs_ko:
        if not isinstance(t, dict):
            continue
        num = str(t.get("number"))
        k = seen.get(num, 0)
        seen[num] = k + 1
        group = obs_by_num.get(num)
        if not group:
            continue
        if len(group) > 1 and len(group) == len(ko_by_num[num]):
            # 같은 번호 여럿 — 나온 순서로 1:1.
            pairs.append((group[k], t))
        else:
            pairs.append((group[-1], t))
    merged = 0
    for obs, t in pairs:
        if t.get("deficiency_ko"):
            obs["deficiency_ko"] = str(t["deficiency_ko"])
            merged += 1
        if t.get("detail_ko"):
            obs["detail_ko"] = str(t["detail_ko"])
    if merged:
        report.warnings.append(
            f"observations_ko[{doc_id!r}]: 관찰 국문 번역 {merged}건 병합(원문+국문 병기)")


def _merge_wl_violation_translations(card: dict[str, Any], viol_ko: Any,
                                     report: InjectionReport, doc_id: str) -> None:
    """[WL 위반항목 국문 병기 2026-08-10] Warning Letter 조항별 위반 표제의 국문 번역을
    deterministic_detail.violations 에 **번호(number)로 매칭** 병합(statement_ko).

    왜 이제야 생겼나 — `statement_ko` 는 2026-07-20 블록 신설 때부터 스캐폴드
    (`card_scaffold._detail_wl_violations`: "있을 때만 보존")와 렌더 템플릿
    (`web/partials/card.html`: 있으면 원문→국문 병기)에 **양쪽 다 준비돼 있었는데, 그 값을
    채워 넣는 층이 어디에도 없었다.** 그래서 WL 위반항목 상세는 도입 이래 줄곧 영문 단독으로
    나갔다(07-20·07-27·08-10 발행본 전부 키 `{number, statement, citation}` 뿐 — 2026-08-10
    사용자가 프리뷰에서 지적). 483 은 `render.validate_483_observations` 가 fail-closed 라
    누락이 곧 발행 실패로 시끄럽게 드러나지만, WL 은 템플릿이 영문으로 **조용히 degrade** 해서
    아무도 못 봤다 — 같은 결손인데 한쪽만 소리가 났다([[grm-absence-vocabulary-root-cause]] 계열).

    `_merge_observation_translations` 와 **동형**이다: 결정론 English 표제(수집기 산출)는 그대로
    두고 국문만 additive 로 얹는다. 번호가 안 맞거나 위반 블록이 없으면 조용히 건너뛴다(비차단).
    조립 순서상 `_refresh_wl_violations`(원문 재추출로 블록을 통째 재생성) **뒤**에 이 병합이
    돌아야 한다 — 앞이면 재생성이 국문을 지운다. 현재 assemble 호출 순서가 그 조건을 만족한다.
    """
    if not isinstance(viol_ko, list) or not viol_ko:
        return
    dd = card.get("deterministic_detail")
    if not (isinstance(dd, dict) and dd.get("type") == "wl_violations"):
        return
    by_num = {str(v.get("number")): v for v in dd.get("violations", [])
              if isinstance(v, dict)}
    merged = 0
    for t in viol_ko:
        if not isinstance(t, dict):
            continue
        viol = by_num.get(str(t.get("number")))
        if viol is None:
            continue
        if t.get("statement_ko"):
            viol["statement_ko"] = str(t["statement_ko"])
            merged += 1
    if merged:
        report.warnings.append(
            f"violations_ko[{doc_id!r}]: WL 위반항목 국문 번역 {merged}건 병합(원문+국문 병기)")


# EU/MHRA GMP NCR 상세 블록에서 국문 병기 대상이 되는 필드(원문 키 → 국문 키).
_NCR_KO_FIELDS = ("nature", "action", "operations", "additional")
_NCR_DETAIL_TYPES = ("eu_gmp_ncr_statement", "mhra_gmp_ncr_statement")


def _merge_ncr_translations(card: dict[str, Any], ncr_ko: Any,
                            report: InjectionReport, doc_id: str) -> None:
    """[NCR 국문 병기 2026-07-27] EU/MHRA GMP 비준수(NCR) 상세 전문의 국문 번역 병합.

    왜 필요한가 — 이 블록은 도입 이래 EudraGMDP/MHRA **원문 영문만** 렌더했다. 483 에는
    `deficiency_ko` 병기가 있는데 NCR 만 빠져 있어서, 한국어 이용자가 정작 비준수의
    **내용**(Nature)과 **당국 조치**(Action)를 읽을 수 없었다(2026-07-27 사용자 지적).

    ⚠️ 종전 이 주석은 "483·WL 에는 병기가 있는데"라고 적었으나 **WL 은 사실이 아니었다** —
    `statement_ko` 는 슬롯만 있고 채우는 층이 없었다(2026-08-10 확인). 준비된 슬롯을 보고
    "배선돼 있다"고 읽은 착각이라 기록해 둔다. 지금은 `_merge_wl_violation_translations` 가 있다.

    `ncr_ko` = {"nature_ko": str, "action_ko": str, "operations_ko": str, "additional_ko": str}
    (전부 선택 — 있는 키만 병합). 결정론 영문 원문은 그대로 두고 국문만 additive 로 얹는다.
    원문 필드가 없는데 번역만 온 경우는 붙이지 않는다(짝 없는 국문 = 근거 없는 문장).
    관찰 번역과 마찬가지로 비차단 — 실패해도 카드는 영문 단독으로 발행된다.
    """
    if not isinstance(ncr_ko, dict) or not ncr_ko:
        return
    dd = card.get("deterministic_detail")
    if not isinstance(dd, dict):
        return
    if dd.get("type") == "whopir_report":            # 같은 채널, 다른 상세 타입
        _merge_whopir_translations(dd, ncr_ko, report, doc_id)
        return
    if dd.get("type") not in _NCR_DETAIL_TYPES:
        return
    merged = 0
    for field in _NCR_KO_FIELDS:
        value = ncr_ko.get(f"{field}_ko")
        if not (isinstance(value, str) and value.strip()):
            continue
        if not str(dd.get(field) or "").strip():
            report.warnings.append(
                f"ncr_ko[{doc_id!r}]: 원문 {field!r} 이 비어 있어 국문만 붙이지 않음")
            continue
        dd[f"{field}_ko"] = value.strip()
        merged += 1
    if merged:
        report.warnings.append(
            f"ncr_ko[{doc_id!r}]: NCR 상세 국문 번역 {merged}필드 병합(원문+국문 병기)")
    _merge_ncr_findings(dd, ncr_ko.get("findings_ko"), report, doc_id)


# [실사 결과 카드 2026-11-08] Routine 이 산문형 판정서를 항목으로 나눈 한 줄 요약.
_FINDING_SEVS = ("critical", "major", "other")
_FINDING_KO_MAX = 90


def _merge_ncr_findings(dd: dict[str, Any], findings: Any,
                        report: InjectionReport, doc_id: str) -> None:
    """`ncr_ko.findings_ko` = [{"sev": critical|major|other, "ko": 한 줄, "span": 원문 구절}].

    받아들이는 조건(하나라도 어기면 **목록 전체**를 버린다 — 일부만 남기면 지적이 빠진 목록이
    완전한 목록처럼 보인다):
      · sev 가 세 값 중 하나, ko 가 비지 않고 90자 이하, 한글이 들어 있다.
      · span(영문 원문 구절, 12자 이상)이 그 카드 `nature` 원문에 **글자 그대로** 있다
        (공백만 접어서 비교) — 원문에 없는 지적을 지어낼 수 없게 하는 근거 대조.
    등급별 개수가 원문 개수와 맞는지는 조립 단계(`inspection_card`)가 한 번 더 본다.
    비차단 — 실패하면 카드는 개수·조치 칩과 접힌 원문으로 발행된다.
    """
    if findings is None:
        return
    nature = " ".join(str(dd.get("nature") or "").split())
    ok: list[dict[str, str]] = []
    reason = ""
    if not isinstance(findings, list) or not findings:
        reason = "목록이 아님"
    else:
        for i, f in enumerate(findings):
            if not isinstance(f, dict):
                reason = f"{i}번 항목이 객체가 아님"
                break
            sev = str(f.get("sev") or "").strip().lower()
            ko = " ".join(str(f.get("ko") or "").split())
            span = " ".join(str(f.get("span") or "").split())
            if sev not in _FINDING_SEVS:
                reason = f"{i}번 sev {sev!r}"
                break
            if not ko or len(ko) > _FINDING_KO_MAX or not re.search(r"[가-힣]", ko):
                reason = f"{i}번 ko 길이·언어"
                break
            if len(span) < 12 or span not in nature:
                reason = f"{i}번 span 이 원문에 없음"
                break
            ok.append({"sev": sev, "ko": ko, "span": span})
    if reason:
        report.warnings.append(f"ncr_ko[{doc_id!r}]: findings_ko 버림 — {reason}")
        return
    dd["findings_ko"] = ok
    report.warnings.append(f"ncr_ko[{doc_id!r}]: 지적 한 줄 {len(ok)}건 병합")


def _merge_whopir_translations(dd: dict[str, Any], ko: dict[str, Any],
                               report: InjectionReport, doc_id: str) -> None:
    """[WHOPIR 국문 병기 2026-07-27] WHO 공개 실사보고서 결론·항목요약의 국문 병합.

    필드명 계약은 `card_scaffold.whopir_translation_input` 이 단독으로 정한다(방출·병합이
    같은 함수를 부른다). 짝 맞춤 규칙은 NCR 형제와 동일 — **원문이 있는 자리에만** 국문을
    얹는다. 섹션은 위치가 아니라 **원문 섹션 번호**로 맞춘다(항목 증감에 안전).
    """
    from card_scaffold import whopir_translation_input

    expected = whopir_translation_input(dd)
    if not expected:
        return
    merged = 0
    outcome_ko = ko.get("outcome_ko")
    if isinstance(outcome_ko, str) and outcome_ko.strip() and expected.get("outcome"):
        dd["outcome_ko"] = outcome_ko.strip()
        merged += 1
    for sec in dd.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        no = sec.get("no")
        if not isinstance(no, int):
            continue
        for src, dst in ((f"s{no}", "text_ko"), (f"s{no}_title", "title_ko")):
            value = ko.get(f"{src}_ko")
            if not (isinstance(value, str) and value.strip() and expected.get(src)):
                continue
            sec[dst] = value.strip()
            merged += 1
    if merged:
        report.warnings.append(
            f"ncr_ko[{doc_id!r}]: WHOPIR 상세 국문 번역 {merged}필드 병합(원문+국문 병기)")


# ─────────────────────────────────────────────────────────────────────────────
# [2026-11-10 브리프 재정비 — 결정 4] 산문 표현 검사 — **경고만**(발행을 막지 않는다).
# 근거: `GRM_브리프구조표현_심층분석_2026-11-10.md` §5-2 ②. 11개 호에서 시사점의 맺음이 호마다
# 통째로 바뀌었다("필요가 있다"→"볼 만하다"→"신호다"→"차례다"). 금지어를 넣을 때마다 새 상투어가
# 그 자리를 채웠으므로, 금지어 목록과 별개로 **같은 맺음의 비율**을 센다(새 상투어도 잡힌다).
# 대표 결정: 11-16·11-23 두 호는 경고로 실측 → 기준을 맞춘 뒤 차단으로 바꾼다(STYLE_LINT_BLOCKING).
# 검사 대상 = LLM 산문(한국어 슬롯 + tldr). 원문 인용(quotes)·코드 facts 는 보지 않는다.
# ─────────────────────────────────────────────────────────────────────────────
STYLE_LINT_BLOCKING = False      # True 로 바꾸는 것은 2개 호 실측 뒤 사람 결정
_ENDING_CHARS = 6
_ENDING_RATIO = 0.30
_ENDING_MIN_CARDS = 5            # 시사점이 이보다 적은 호는 비율이 흔들려 세지 않는다

# 맺음·해석·추정·원자료 금지어(심층분석 4-1 가·나·마). (라벨, 정규식)
_BANNED_PHRASES: tuple[tuple[str, str], ...] = (
    ("~신호다", r"신호(다|로 읽|로 볼|이다)"),
    ("~필요가 있다", r"필요가 있다"),
    ("~볼 만하다", r"볼 만하다"),
    ("~확인할 차례다", r"차례다"),
    ("~지점·쟁점·관건이 된다", r"(지점|쟁점|관건)이 된다"),
    ("~를 보여 준다", r"보여\s?준다"),
    ("~로 읽힌다·해석된다", r"(읽힌다|해석된다)"),
    ("시사·주목·우려", r"(시사한다|주목된다|우려된다)"),
    ("일반적으로 …연관", r"일반적으로[^.]{0,40}연관"),
    ("~될 수 있다·가능성", r"(될 수 있다|가능성이 있다)"),
    ("원문 확인이 필요", r"원문\s?확인이?\s?필요"),
    ("최고 위해 등급 설명", r"(최고|가장 높은)\s?(위해|위험)"),
    ("8자리 날짜", r"(?<!\d)20\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)"),
    ("미국식 날짜", r"(?<!\d)\d{2}/\d{2}/20\d{2}(?!\d)"),
    ("강제여부 Y/N", r"강제\s?여부"),
    ("작업 표시 '(검색 확인)'", r"검색\s?확인\s?\)"),   # 출처 이름을 문장에 적는다
)

# 용어 표기(심층분석 4-1 라 — 왼쪽 표기). (쓴 표기 정규식, 맞출 표기)
_TERM_VARIANTS: tuple[tuple[str, str], ...] = (
    (r"규격\s?이탈|규격\s?외 결과", "기준일탈(OOS)"),
    (r"데이터 무결성", "데이터 완전성"),
    (r"배지충진|media fill|미디어필", "배지충전(무균공정 모의시험)"),
    (r"완결성\s?시험", "필터 완전성시험"),
    (r"용기\s?밀폐\s?완전성|CCIT", "용기밀봉 완전성"),
    (r"세균 내독소", "엔도톡신"),
    (r"환경모니터링", "환경 모니터링"),
    (r"클린룸", "청정실"),
    (r"Quality Unit|(?<![A-Za-z0-9_-])QU(?![A-Za-z0-9_-])", "품질부서"),   # QU-SOP-… 같은 문서 번호는 아니다
    (r"공급처", "공급업체"),
    (r"세척 검증|공정 검증|(?<!재)재검증", "밸리데이션"),
    (r"배치\s?기록|제조기록(?!서)", "제조기록서"),   # [리허설 1120b] v16 표 줄 — 식약처 '제조지시 및 기록서'는 안 걸린다
    (r"Audit trail|Alert Limit", "감사추적기록·경고한계"),
    (r"Warning Letter|경고장", "경고서한"),
    (r"조사관", "실사관"),
    (r"캐나다 보건부", "Health Canada"),
    (r"(FDA|CAPA|OOS|EMA|MHRA) (가|는|를|은|이)(?![가-힣])", "조사는 붙여 쓴다(FDA가)"),
)
# 약어 첫 등장 — 같은 카드 안에 한글 표기가 함께 없으면 경고.
_ABBR_NEEDS_KO: tuple[tuple[str, str], ...] = (
    ("OOS", "기준일탈"), ("CAPA", "시정 및 예방조치"), ("COA", "시험성적서"),
)
# [리허설 1120b] v16 '목록에 없는 약어는 한글로 푼다'(QU·RCA·OOT·CMO·CCIT 등). 교열이 실제로 반려한 약어
# (QA·QC·HPLC·EM·AQL·OOT)와 같은 부류의 시험·조직 약어. 한글 풀이가 옆에 있어도(경향이탈(OOT)) 약어 자체를 쓰지 않는다.
# 문서·시료 번호의 일부(QC-001·OOT/22)는 약어가 아니다 — 앞뒤에 영숫자·하이픈·슬래시가 붙으면 세지 않는다.
_ABBR_OFF_LIST: tuple[tuple[str, str], ...] = (
    ("QA", "품질보증"), ("QC", "품질관리"), ("HPLC", "고성능 액체크로마토그래피"),
    ("UPLC", "초고성능 액체크로마토그래피"), ("GC", "가스크로마토그래피"), ("EM", "환경 모니터링"),
    ("AQL", "합격 품질 수준"), ("OOT", "경향이탈 결과"), ("RCA", "근본원인 조사"), ("CMO", "위탁제조업체"),
)
# v16 표 줄 '기준일탈(OOS) — 처음 한 번, **이후 기준일탈**'(CAPA 는 '이후 CAPA' 라 다르다). 괄호 안이 아닌 맨 'OOS' 는
# 같은 덩어리에 기준일탈(OOS)이 있어도 막는다(1120b 교열 반려 '회사의 모든 OOS 조사'). 조사 번호(OOS-24006·OOS/22/002)는 원문 그대로.
_ABBR_KO_AFTER: tuple[tuple[str, str], ...] = (("OOS", "기준일탈"),)
_ABBR_KO_AFTER_RE = tuple((re.compile(rf"(?<![A-Za-z])(?<!{ko}\(){a}(?![A-Za-z0-9_/-])"), a, ko)
                          for a, ko in _ABBR_KO_AFTER)
_ABBR_OFF_RE = tuple((re.compile(rf"(?<![A-Za-z0-9_/-]){a}(?![A-Za-z0-9_/-])"), a, ko) for a, ko in _ABBR_OFF_LIST)

_BANNED_RE = tuple((lab, re.compile(p)) for lab, p in _BANNED_PHRASES)
_TERM_RE = tuple((re.compile(p), fix) for p, fix in _TERM_VARIANTS)

# ─────────────────────────────────────────────────────────────────────────────
# [리허설 1121a] v16 [용어·표기] 절을 **문서에서 읽는다**(단일 원천 — 위 손 베낌 표가 표류한 자리를 메운다).
# 교열 반려 '외관 검사'(표 줄 `외관검사` 가 위 손 베낌에 빠져 있었다)·'다수'(군말 줄은 코드에 0줄) 를 막는다.
# 읽는 것: ① 표 왼쪽 표기 중 **한글만으로 된 것**(괄호·숫자·로마자·'단독' 이 든 표기는 조건부라 손 베낌·별도 검사 몫)
#   — 위 손 베낌·경고 표·금지 표현이 이미 잡는 표기는 건너뛴다(11-16 줄은 계속 경고만).
#   네 글자 이상 한 낱말은 띄어 쓴 변형('외관 검사')도 잡고, 오른쪽 표기 안에 든 경우('시험성적서' 속 '성적서')·
#   다른 낱말에 붙은 경우(법령 용어 '의약품공급자' 속 '공급자' — 1120h 통과 카드)는 세지 않는다.
# ② 군말 줄("다수·반복적으로·장기간" → …) — 낱말 경계로만 센다('대다수'·'다수결' 은 아니다).
# ③ 영문 약어 목록·목록 밖 약어 예·기관·제도 이름·단위 — `hook_line` 약어 검사(precheck)가 쓴다.
# 문서가 없으면(배포 환경 등) 빈 규칙 — 손 베낌 검사는 그대로 돈다.
# ★①②는 **기자 사전 점검 전용**(`term_hits(..., v16_rules=True)`) — 발행 조립의 표현 검사는 종전 규칙 그대로다(백업 Routine 보호).
# ─────────────────────────────────────────────────────────────────────────────
_V16_PROMPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "prompts", "GRM_Prompt_v16.md")
_JOSA_AFTER = r"(?=$|[^가-힣]|(?:이|가|을|를|은|는|의|에|로|으로|와|과|도|만)(?![가-힣]))"
_CAPS_RE = re.compile(r"[A-Z][A-Z0-9/]*[A-Z]")


def _v16_section(text: str) -> str:
    start = text.find("[용어·표기 —")
    if start < 0:
        return ""
    end = text.find("\n[", start + 1)
    return text[start:end if end > 0 else len(text)]


def _plain_ko_item(item: str) -> bool:
    return (bool(re.search(r"[가-힣]", item)) and not re.search(r"[()A-Za-z0-9~]|단독", item))


def _term_item_regex(item: str) -> str:
    """표기 → 정규식. 네 글자 이상 한 낱말은 글자 사이 띄어쓰기 변형도, 낱말 사이는 붙여 쓴 변형도 잡는다.
    마지막 낱말이 한 글자('규격 외')면 뒤에 조사만 허용한다('규격 외관' 은 아니다)."""
    ws = item.split()
    words = [r"\s?".join(map(re.escape, w)) if len(w) >= 4 else re.escape(w) for w in ws]
    return r"\s?".join(words) + (_JOSA_AFTER if len(ws[-1]) == 1 else "")


def _right_terms(cell: str) -> tuple[str, list[str]]:
    head = re.split(r"\s+—\s+|\*\*", cell, maxsplit=1)[0].strip()
    terms = [re.sub(r"\([^)]*\)|\"[^\"]*\"", "", t).strip() for t in head.split(" · ")]
    return head, [t for t in terms if t]


def _covered_by_old_rules(item: str) -> bool:
    return (any(rx.search(item) for rx, _ in _TERM_RE) or any(rx.search(item) for rx, _ in _WARN_TERM_RE)
            or any(rx.search(item) for _, rx in _BANNED_RE))


def parse_v16_terms(text: str) -> dict[str, Any]:
    """v16 문서 글 → {"table": [(정규식, 맞출 표기, 오른쪽 표기들)], "filler": [(정규식, 맞출 표기)],
    "listed"·"off_list"·"institutions"·"units": 약어 집합}(순수). 절이 없으면 빈 규칙."""
    sec = _v16_section(text)
    out: dict[str, Any] = {"table": [], "filler": [], "listed": set(), "off_list": set(),
                           "institutions": set(), "units": set()}
    if not sec:
        return out
    for line in sec.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
        if len(cells) != 2 or cells[0] in ("쓰지 말 것",) or set(cells[0]) <= set("-"):
            continue
        fix, rights = _right_terms(cells[1])
        for item in (x.strip() for x in cells[0].split(" · ")):
            if _plain_ko_item(item) and not _covered_by_old_rules(item):
                out["table"].append((re.compile(r"(?<![가-힣])" + _term_item_regex(item)), fix, tuple(rights)))
    flat = " ".join(sec.split())
    m = re.search(r"군말:(.*?)문장 규칙:", flat)
    for left, right in re.findall(r'"([^"]+)"\s*→\s*(.+?)(?=\s*·\s*"|\.\s|$)', m.group(1) if m else ""):
        for item in (x.strip() for x in left.split("·")):
            if not _plain_ko_item(item):
                continue
            tail = "" if item.endswith("다") or len(item.split()[-1]) == 1 else _JOSA_AFTER
            out["filler"].append((re.compile(r"(?<![가-힣])" + _term_item_regex(item) + tail),
                                  right.strip()))
    m = re.search(r"영문 약어:(.*?)기관·제도 이름", flat)
    out["listed"] = set(_CAPS_RE.findall(m.group(1))) if m else set()
    m = re.search(r"기관·제도 이름\((.*?)\)은 그대로", flat)
    out["institutions"] = set(_CAPS_RE.findall(m.group(1))) if m else set()
    m = re.search(r"목록에 없는 약어\((.*?)\)", flat)
    out["off_list"] = set(_CAPS_RE.findall(m.group(1))) if m else set()
    m = re.search(r"단위\(([^()]*)\)는 약어가 아니다", flat)
    out["units"] = set(_CAPS_RE.findall(m.group(1))) if m else set()
    return out


_V16_CACHE: dict[str, dict[str, Any]] = {}


def v16_terms(path: str = _V16_PROMPT) -> dict[str, Any]:
    """`parse_v16_terms` 를 v16 문서에 돌린 결과(경로마다 한 번). 문서를 못 읽으면 빈 규칙."""
    if path not in _V16_CACHE:
        try:
            with open(path, encoding="utf-8") as f:
                _V16_CACHE[path] = parse_v16_terms(f.read())
        except OSError:
            _V16_CACHE[path] = parse_v16_terms("")
    return _V16_CACHE[path]


def v16_table_hits(blob: str, rules: dict[str, Any] | None = None) -> list[str]:
    """v16 문서에서 읽은 표 왼쪽 표기·군말 위반 라벨(순수 — `rules` 를 주면 그것으로). `term_hits` 가 부른다."""
    rules = v16_terms() if rules is None else rules
    out: list[str] = []
    for rx, fix, rights in rules["table"]:
        spans = [(r.start(), r.end()) for t in rights for r in re.finditer(re.escape(t), blob)]
        for m in rx.finditer(blob):
            if not any(a <= m.start() and m.end() <= b for a, b in spans):
                out.append(f"'{m.group(0)}'→{fix}")
                break
    for rx, fix in rules["filler"]:
        m = rx.search(blob)
        if m:
            out.append(f"군말 '{m.group(0)}'→{fix}")
    return out


def term_hits(blob: str, context: str | None = None, v16_rules: bool = False) -> list[str]:
    """[용어·표기] 막는 검사의 **단일 원천**(순수) — 걸린 라벨 목록. 델타 카드 산문과 심층 칸 산문이 이 함수를 같이 부른다.

    ★리허설 1120b: 델타는 이 규칙으로 막고 심층은 경고만 해서, 교열이 심층 산문 용어로 19장을 반려했다.
    규칙을 두 벌 두지 않는다 — 표에 줄을 더하면 델타·심층 사전 점검이 같이 는다.
    ① 표 왼쪽 표기 ② 허용 약어 단독(`context`(없으면 `blob`)에 한글 표기 없음 — '처음 한 번'은 카드 단위)
    ③ OOS 는 처음 한 번 뒤에도 맨 약어 금지 ④ 목록 밖 약어 ⑤ v16 문서에서 읽은 표 한글 표기·군말(`v16_table_hits`).
    ⑤ 는 `v16_rules=True` 일 때만 — 기자 사전 점검 전용. 발행 조립(`assemble_publish_brief`)은 끈 채 부른다:
    월요일 백업 Routine 은 옛 v16(붙여넣은 사본)으로 쓰므로, 조립 규칙이 늘면 STYLE_LINT_BLOCKING 을 켜는 날 백업까지 막힌다(2026-11-21 대표 결정)."""
    context = blob if context is None else context
    out: list[str] = []
    for rx, fix in _TERM_RE:
        m = rx.search(blob)
        if m:
            out.append(f"'{m.group(0)}'→{fix}")
    alone = set()
    for abbr, ko in _ABBR_NEEDS_KO:
        if re.search(rf"(?<![A-Za-z]){abbr}(?![A-Za-z])", blob) and ko not in context:
            out.append(f"'{abbr}' 단독→{ko}({abbr})")
            alone.add(abbr)
    for rx, abbr, ko in _ABBR_KO_AFTER_RE:
        if abbr not in alone and rx.search(blob):
            out.append(f"'{abbr}' 단독→처음 한 번 {ko}({abbr}), 이후 {ko}")
    for rx, abbr, ko in _ABBR_OFF_RE:
        if rx.search(blob):
            out.append(f"목록 밖 약어 '{abbr}'→{ko}")
    if v16_rules:   # [리허설 1121a] ⑤ v16 문서에서 읽은 표 한글 표기·군말 — 기자 사전 점검(precheck)만 켠다
        out.extend(v16_table_hits(blob))
    return out

# [2026-11-16 재측정] v16 [용어·표기] 에 11-16 에 더한 줄(docs/prompts/GRM_Prompt_v16.md) 중 코드로 셀 수 있는 것.
# **경고만** — 11-16호(개선 전)에 집락형성단위·15평일·시험 마스터 파일·class I 이 실제로 남아 있었다.
# 경향이탈은 사전 표제어라 뺐다(v16 변경 이력). 카드 산문·심층 칸 산문 둘 다 본다.
_WARN_TERM_VARIANTS: tuple[tuple[str, str], ...] = (
    (r"집락\s?형성\s?단위|(?<![A-Za-z])cfu(?![A-Za-z])", "CFU"),
    (r"\d\s?평일", "영업일"),
    (r"스폰서", "의뢰자"),
    (r"시험 기본 문서철|(?<!임상)시험 마스터 파일", "임상시험 마스터 파일"),
    (r"귀사", "회사(또는 주어 생략)"),
    (r"\d\s?(?:MG|ML|MCG)\b|\d(?:mg|mcg|mL)\b", "숫자와 단위 사이 한 칸(20 mcg)·소문자 mg·mL"),
    (r"(?<![A-Za-z])class (?:I{1,3}|IV)(?![A-Za-z])", "Class II"),
    (r"시판 전 신고\(premarket notification\)|시판 전 승인", "510(k)·PMA"),
    (r"적격성 평가", "적격성평가"),
)
_WARN_TERM_RE = tuple((re.compile(p), fix) for p, fix in _WARN_TERM_VARIANTS)
# 483 심층 마감기한 고정 문장의 표지 — 정본: docs/prompts/GRM_Prompt_DeepFda483_v1.md ③ deadline
_DEEP_483_DEADLINE_MARK = "의무가 아니다"
_DEEP_483_PROMISE_PREFIX = "회사 약속"

# [2026-11-16 브리프 품질 ④] 심층 칸(상세 분석 보기) 산문 — 카드 금지어에 더해 심층 지시문 '3-1. 문체'의
# 금지어를 본다. **경고만**(처음 2개 호 실측 뒤 사람이 차단 여부를 정한다 — STYLE_LINT_BLOCKING 과 같은 결의).
# 원문 인용 칸(`original`)·조항(`citation`)은 보지 않는다.
_DEEP_EXTRA_BANNED: tuple[tuple[str, str], ...] = (
    ("귀사", r"귀사"),
    ("~로 해석될", r"해석될"),
    ("소지가 있다", r"소지가"),
    ("승격", r"승격"),
    ("가능성이 크다·높다", r"가능성이\s?(크|높)"),
    ("체계적", r"체계적"),
    ("전반", r"전반"),
    ("흔들릴 수 있다", r"흔들릴 수 있다"),
    ("~로 이어질 수 있다", r"이어질 수 있다"),
)
_DEEP_BANNED_RE = _BANNED_RE + tuple((lab, re.compile(p)) for lab, p in _DEEP_EXTRA_BANNED)
_DEEP_TEXT_KEYS = ("inspectional_significance", "fda_evaluation", "disposition_basis",
                   "administrative_risks")
_DEEP_VIOLATION_KEYS = ("observation", "description", "summary", "risk")
_DEEP_REPEAT_CARDS = 3        # 같은 문장이 이만큼의 카드 심층 칸에 나오면 경고(틀 문장)
_DEEP_REPEAT_MIN_CHARS = 15   # 이보다 짧은 문장은 세지 않는다(짧은 조각)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.。])\s+|\n+")

# [2026-11-16 브리프 품질 ⑤] 행정처분 요약 첫 문장의 처분 대상을 일반명사로 쓴 꼴 — 경고만.
# 공고의 업체명을 그대로 쓴다(v16). 예: "식약처가 제약사에" · "식약처가 의약품 수입·판매 업체에".
_GENERIC_SUBJECT_RE = re.compile(
    r"^\s*식약처가\s+(?:\S+\s+){0,3}?(제약사|업체|의료기관)에(?![가-힣])")


def _deep_prose_slots(entry: Any) -> list[tuple[str, str]]:
    """심층 델타 항목 → (슬롯 경로, 산문) 목록(원문 인용 `original`·조항 `citation` 제외)."""
    if not isinstance(entry, dict):
        return []
    da = entry.get("deep_analysis") if isinstance(entry.get("deep_analysis"), dict) else entry
    out: list[tuple[str, str]] = []
    for i, v in enumerate(da.get("key_violations") or []):
        if isinstance(v, dict):
            out.extend((f"key_violations[{i}].{k}", v[k]) for k in _DEEP_VIOLATION_KEYS
                       if isinstance(v.get(k), str) and v[k].strip())
        elif isinstance(v, str) and v.strip():
            out.append((f"key_violations[{i}]", v))
    for k in _DEEP_TEXT_KEYS:
        if isinstance(da.get(k), str) and da[k].strip():
            out.append((k, da[k]))
    rem = da.get("required_remediation")
    if isinstance(rem, dict):
        out.extend((f"required_remediation.items[{i}]", t) for i, t in enumerate(rem.get("items") or [])
                   if isinstance(t, str) and t.strip())
    elif isinstance(rem, str) and rem.strip():
        out.append(("required_remediation", rem))
    return out


def _deep_prose_texts(entry: Any) -> list[str]:
    """심층 델타 항목(`{deep_analysis: {...}}` 또는 4섹션 dict) → 검사할 산문 목록(원문 인용 제외)."""
    return [t for _, t in _deep_prose_slots(entry)]


def deep_term_hits(deep: Any, v16_rules: bool = False) -> list[tuple[str, str, str]]:
    """심층 칸 산문의 [용어·표기] 위반 (카드 id, 슬롯, 라벨) 목록(순수) — `term_hits` 를 **슬롯마다** 부른다.

    슬롯 단위인 까닭: 화면은 위반 항목을 따로따로 보여 주고, 교열도 슬롯마다 '처음 한 번은 한글 뒤 괄호'를 본다
    (1120b 반려 — 앞 항목에 기준일탈(OOS)이 있어도 다음 항목의 'OOS 결과' 를 반려했다).
    단 '처음 한 번은 한글 뒤 괄호'(CAPA·COA)는 카드 단위다 — 같은 카드 다른 칸에 한글 표기가 있으면 통과(v16 '이후 CAPA')."""
    if isinstance(deep, dict) and isinstance(deep.get("items"), dict):
        deep = deep["items"]
    if not isinstance(deep, dict):
        return []
    out: list[tuple[str, str, str]] = []
    for cid, entry in deep.items():
        slots = _deep_prose_slots(entry)
        card = "\n".join(t for _, t in slots)
        out.extend((str(cid), slot, lab) for slot, text in slots for lab in term_hits(text, card, v16_rules))
    return out


def _lint_deep_483_shape(rep: "StyleReport", cid: Any, entry: Any) -> None:
    """483 심층의 마감기한·시정 항목이 지시문 꼴인지 본다 — 경고만(코드가 문구를 덮어쓰지는 않는다).

    483 판별은 화면(card.html)과 같다: `inspectional_significance` 키가 있으면 483.
    마감기한은 고정 문장("회신은 의무가 아니다. …")이어야 하고, items 는 '회사 약속: …'뿐이어야 한다."""
    if not isinstance(entry, dict):
        return
    da = entry.get("deep_analysis") if isinstance(entry.get("deep_analysis"), dict) else entry
    if "inspectional_significance" not in da:
        return
    rem = da.get("required_remediation")
    if not isinstance(rem, dict):
        return
    dl = rem.get("deadline")
    if isinstance(dl, str) and dl.strip() and _DEEP_483_DEADLINE_MARK not in dl:
        rep.warns.setdefault("심층 483 마감기한이 고정 문장('회신은 의무가 아니다…')이 아님", []).append(str(cid))
    items = rem.get("items")
    if isinstance(items, list) and any(
            isinstance(i, str) and i.strip() and not i.strip().startswith(_DEEP_483_PROMISE_PREFIX)
            for i in items):
        rep.warns.setdefault("심층 483 요구 시정 조치가 '회사 약속:' 아님(483 은 시정 요구 문서가 아니다)",
                             []).append(str(cid))


_DEEP_483_BASIS_END_RE = re.compile(r"\((?:관찰|위반)\s?\d[^)]*\)\s*[.。]?\s*$")


def deep_483_basis_hits(deep: Any) -> list[tuple[str, str]]:
    """483 심층 `key_violations[i].observation` 끝에 근거 번호 '(관찰 N)' 이 없는 (카드 id, 슬롯) 목록(순수).

    정본 `GRM_Prompt_DeepFda483_v1.md` 3-1 '끝에 근거 번호 (관찰 N)을 단다'. 리허설 1120c 교열 반려 1장 —
    4개 회차 실측에서 코드 판정과 교열 판정이 같다(1118·1120·1120b 0/594, 1120c 1/175). 483 판별은 화면과 같다."""
    if isinstance(deep, dict) and isinstance(deep.get("items"), dict):
        deep = deep["items"]
    if not isinstance(deep, dict):
        return []
    out: list[tuple[str, str]] = []
    for cid, entry in deep.items():
        if not isinstance(entry, dict):
            continue
        da = entry.get("deep_analysis") if isinstance(entry.get("deep_analysis"), dict) else entry
        if "inspectional_significance" not in da:
            continue
        for i, v in enumerate(da.get("key_violations") or []):
            t = v.get("observation") if isinstance(v, dict) else None
            if isinstance(t, str) and t.strip() and not _DEEP_483_BASIS_END_RE.search(t):
                out.append((str(cid), f"key_violations[{i}].observation"))
    return out


def lint_deep_prose_style(deep: Any) -> "StyleReport":
    """심층 델타 산문의 표현 검사(순수). `deep` = {card_id: 항목} 또는 샤드 `{items: {...}}`.

    [용어·표기] 막는 검사(`term_hits`, 델타와 같은 함수)는 `StyleReport.terms` 에 싣는다 → `lines()`.
    (★리허설 1120b — 전에는 경고만이라 심층 기자가 고치지 않고 넘겼고 교열이 19장을 반려했다.)
    금지 표현·11-16 신규 표기·483 꼴·반복 문장은 여전히 `warns`(경고만)."""
    rep = StyleReport()
    if isinstance(deep, dict) and isinstance(deep.get("items"), dict):
        deep = deep["items"]
    if not isinstance(deep, dict):
        return rep
    seen: dict[str, set[str]] = {}
    for cid, entry in deep.items():
        _lint_deep_483_shape(rep, cid, entry)
        texts = _deep_prose_texts(entry)
        if not texts:
            continue
        blob = "\n".join(texts)
        for rx, fix in _WARN_TERM_RE:
            m = rx.search(blob)
            if m:
                rep.warns.setdefault(f"심층 용어 표기 '{m.group(0)}'→{fix}", []).append(str(cid))
        for lab, rx in _DEEP_BANNED_RE:
            if rx.search(blob):
                rep.warns.setdefault(f"심층 금지 표현 '{lab}'", []).append(str(cid))
        for text in texts:
            for sent in _SENTENCE_SPLIT_RE.split(text):
                key = " ".join(sent.split())
                if len(key) >= _DEEP_REPEAT_MIN_CHARS:
                    seen.setdefault(key, set()).add(str(cid))
    for cid, _slot, lab in deep_term_hits(deep):
        ids = rep.terms.setdefault(f"(심층) {lab}", [])
        if cid not in ids:
            ids.append(cid)
    for sent, ids in seen.items():
        if len(ids) >= _DEEP_REPEAT_CARDS:
            short = sent if len(sent) <= 40 else sent[:40] + "…"
            rep.warns.setdefault(f"심층 같은 문장 반복 '{short}'", []).extend(sorted(ids))
    return rep


@dataclass
class StyleReport:
    """표현 검사 결과 — 숫자 네 개(평가 지표)와 사람이 읽을 줄."""
    ending_top: str = ""
    ending_ratio: float = 0.0
    ending_cards: int = 0
    banned: dict[str, list[str]] = field(default_factory=dict)     # 라벨 → 카드 id
    terms: dict[str, list[str]] = field(default_factory=dict)      # "쓴→맞출" → 카드 id
    # [2026-11-16] 경고만 내는 검사(심층 산문·행정처분 요약 주어) — `lines()` 에 넣지 않는다.
    # 사전 점검(precheck terms)은 `lines()` 가 있으면 exit 1 이라, 여기 것은 따로 `warn_lines()` 로 낸다.
    warns: dict[str, list[str]] = field(default_factory=dict)      # 라벨 → 카드 id

    @property
    def ending_over(self) -> bool:
        return self.ending_cards >= _ENDING_MIN_CARDS and self.ending_ratio > _ENDING_RATIO

    @property
    def counts(self) -> dict[str, Any]:
        return {"ending_ratio": round(self.ending_ratio, 3),
                "banned": sum(len(v) for v in self.banned.values()),
                "terms": sum(len(v) for v in self.terms.values())}

    def lines(self) -> list[str]:
        out: list[str] = []
        if self.ending_over:
            out.append(f"시사점 맺음 반복 {self.ending_ratio:.0%} — 끝 {_ENDING_CHARS}글자 "
                       f"'{self.ending_top}' (기준 {_ENDING_RATIO:.0%} 이하, 시사점 {self.ending_cards}장)")
        for lab, ids in sorted(self.banned.items(), key=lambda kv: -len(kv[1])):
            out.append(f"금지 표현 '{lab}' {len(ids)}장 (예: {', '.join(ids[:3])})")
        for lab, ids in sorted(self.terms.items(), key=lambda kv: -len(kv[1])):
            out.append(f"용어 표기 {lab} {len(ids)}장 (예: {', '.join(ids[:3])})")
        return out

    def warn_lines(self) -> list[str]:
        """경고만 내는 검사의 줄 — 발행·사전 점검을 막지 않는다."""
        return [f"{lab} {len(ids)}장 (예: {', '.join(ids[:3])})"
                for lab, ids in sorted(self.warns.items(), key=lambda kv: -len(kv[1]))]


def _ko_prose_texts(d: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in ("title_issue", "hook_line", "summary", "implication"):
        v = d.get(key)
        if isinstance(v, str) and v.strip():
            out.append(v)
    for key in _LIST_SLOTS:
        v = d.get(key)
        if isinstance(v, list):
            out.extend(x for x in v if isinstance(x, str))
    return out


def _ending(text: str) -> str:
    t = re.sub(r"[\s.。!?…\"'”’)]+$", "", text)
    t = re.sub(r"\s+", "", t)
    return t[-_ENDING_CHARS:] if len(t) >= _ENDING_CHARS else ""


def lint_prose_style(delta: dict[str, Any], v16_rules: bool = False) -> StyleReport:
    """델타 한국어 산문의 표현 검사(순수). 경고 재료만 만든다 — 차단 판단은 호출자 몫."""
    rep = StyleReport()
    cards = delta.get("cards") or {}
    if not isinstance(cards, dict):
        return rep
    endings: list[str] = []
    for cid, d in cards.items():
        if not isinstance(d, dict):
            continue
        impl = d.get("implication")
        if isinstance(impl, str) and impl.strip():
            e = _ending(impl)
            if e:
                endings.append(e)
        summary = d.get("summary")
        if isinstance(summary, str) and _GENERIC_SUBJECT_RE.search(summary):
            rep.warns.setdefault("행정처분 요약 주어 '식약처가 제약사·업체·의료기관에'→공고의 업체명",
                                 []).append(str(cid))
        texts = _ko_prose_texts(d)
        blob = "\n".join(texts)
        for lab, rx in _BANNED_RE:
            if rx.search(blob):
                rep.banned.setdefault(lab, []).append(str(cid))
        for lab in term_hits(blob, v16_rules=v16_rules):
            rep.terms.setdefault(lab, []).append(str(cid))
        for rx, fix in _WARN_TERM_RE:
            m = rx.search(blob)
            if m:
                rep.warns.setdefault(f"용어 표기 '{m.group(0)}'→{fix}", []).append(str(cid))
    tldr = delta.get("tldr")
    if isinstance(tldr, list):
        blob = "\n".join(t for t in tldr if isinstance(t, str))
        for lab, rx in _BANNED_RE:
            if rx.search(blob):
                rep.banned.setdefault(lab, []).append("tldr")
    if endings:
        top, n = Counter(endings).most_common(1)[0]
        rep.ending_top, rep.ending_cards = top, len(endings)
        rep.ending_ratio = n / len(endings)
    return rep


# ─────────────────────────────────────────────────────────────────────────────
# CLI — python inject_slots.py --brief <scaffold.json> --delta <delta.json> --out <out.json>
# ─────────────────────────────────────────────────────────────────────────────
def _load_json(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv: list[str] | None = None) -> int:
    # 좁은 콘솔 인코딩(Windows cp949 등)에서 출력이 죽지 않게 한다 — cp949 는 한글은
    # 찍어도 em-dash/불릿 같은 글자를 못 찍어 UnicodeEncodeError 로 죽는다. ubuntu CI 는
    # UTF-8 이라 이 결함이 초록으로 숨는다. brief_lint.py 등과 동형.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(
        description="v16 LLM 슬롯 델타를 scaffold 브리프에 주입(grm-web-card/v1, 순수·결정론).")
    ap.add_argument("--brief", required=True, help="scaffold 브리프 JSON(빈 슬롯, assemble_web_brief 산출)")
    ap.add_argument("--delta", required=True, help="v16 LLM 델타 JSON({cards:{id:{슬롯}}, tldr:[]})")
    ap.add_argument("--out", required=True, help="완성 브리프 출력 경로(web/data/briefs/brief_web_{date}.json)")
    ap.add_argument("--deep-analysis-deltas", default=None,
                   help="[WL 심층분석 fan-out, 선택] {document_id:{deep_analysis,source_text}} "
                        "JSON 경로. 미지정 시 기존 동작과 완전 동일(additive).")
    args = ap.parse_args(argv)

    brief = _load_json(args.brief)
    delta = _load_json(args.delta)

    report = validate_injection(brief, delta)
    for w in report.warnings:
        print(f"WARN {w}", file=sys.stderr)
    if not report.ok:
        for e in report.errors:
            print(f"ERROR {e}", file=sys.stderr)
        print(f"주입 거부 — 코드 가드 위반 {len(report.errors)}건", file=sys.stderr)
        return 2

    out = inject_llm_slots(brief, delta, strict=True)

    if args.deep_analysis_deltas:
        deltas = _load_json(args.deep_analysis_deltas)
        da_report = inject_deep_analysis(out, deltas)
        for w in da_report.warnings:
            print(f"WARN {w}", file=sys.stderr)
        for e in da_report.errors:
            print(f"WARN(심층분석 병합 보류) {e}", file=sys.stderr)  # 비차단 — 6슬롯 발행은 계속

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"주입 완료: {len(out.get('cards') or [])}개 카드 → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
