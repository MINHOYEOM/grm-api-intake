#!/usr/bin/env python3
"""MHRA GMP 비준수 성명서(SoNC)의 원문 문장을 공개 화면·검색·저장에 내보내지 않는 정책. [2026-12-29]

MHRA 등록부(cms.mhra.gov.uk)의 이용 조건은 자료를 복사해 다른 웹사이트에 싣는 것을 금지 목록에 둔다
(§3.1.3). 같은 조건이 공개 부적합 목록에도 걸리는지는 전문가 판단 대기라서, 판단이 나기 전까지
**원문 문장과 그 번역을 공개 자리에서 걷고**, 우리 말로 쓴 요약과 공식 문서 링크만 남긴다.
(GOV.UK 에 올린 MHRA 자료는 Open Government Licence 라 이 정책과 관계없다.)

이 모듈이 하는 일
  · `is_withheld_source(source)` — 어떤 출처가 이 정책 대상인가(지금은 "MHRA GMP NCR" 하나).
  · `summary(document_id, lang)` — 우리가 쓴 요약(`web/data/mhra_ncr_summaries.json`). 없으면 None.
  · `fallback_summary(...)` — 요약이 아직 없는 새 성명서의 사실만 모은 한두 문장(원문을 옮기지 않는다).
  · `sanitize_search_response(resp)` — `findings_search` RPC 응답의 MHRA 문서 지적 글을 요약으로 바꾼다.
  · `leaks(text)` — 걷은 원문이 이 글에 그대로 들어 있나(`web/data/mhra_withheld_fingerprints.json` 의
    해시와 대조. 원문은 어디에도 두지 않는다 — 비공개 보관은 DB `findings_withheld_original`).

요약은 사람이 읽고 쓴 글이다. 새 성명서가 들어오면 `fallback_summary` 가 사실(날짜·조치)만으로 한두 문장을
만들고, 사람이 `mhra_ncr_summaries.json` 에 더 나은 요약을 추가하면 그쪽이 우선한다.
"""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
SUMMARIES_FILE = _HERE / "web" / "data" / "mhra_ncr_summaries.json"
FINGERPRINT_FILE = _HERE / "web" / "data" / "mhra_withheld_fingerprints.json"
SCHEMA_SUMMARIES = "grm-mhra-ncr-summaries/v1"
SCHEMA_FINGERPRINTS = "grm-mhra-withheld-fingerprints/v1"

WITHHELD_SOURCES = frozenset({"MHRA GMP NCR"})
TERMS_URL = "https://cms.mhra.gov.uk/terms-and-conditions"

# 원문 판별용 해시: 영문 8단어·국문 24자(공백 제외)를 겹치지 않게(stride=window) 끊어 해시한다.
# 겹치지 않아야 해시만으로 원문을 이어 맞출 수 없다. 그 대가로 16단어(국문 47자) 이상 이어진 복사만 잡는다.
EN_WINDOW = 8
KO_WINDOW = 24
HASH_HEX = 20

_WORD_RE = re.compile(r"[a-z0-9]+")
_KO_STRIP_RE = re.compile(r"\s+")


def is_withheld_source(source: Any) -> bool:
    return str(source or "").strip() in WITHHELD_SOURCES


@lru_cache(maxsize=1)
def _summaries() -> dict[str, dict[str, str]]:
    data = json.loads(SUMMARIES_FILE.read_text(encoding="utf-8"))
    if data.get("schema_version") != SCHEMA_SUMMARIES:
        raise ValueError(f"{SUMMARIES_FILE.name} 스키마 불일치: {data.get('schema_version')!r}")
    return {str(k): {"ko": str(v["ko"]).strip(), "en": str(v["en"]).strip()}
            for k, v in (data.get("documents") or {}).items()}


def summary(document_id: str, lang: str) -> "str | None":
    """우리가 쓴 요약. lang = "ko" | "en". 없으면 None."""
    row = _summaries().get(str(document_id or "").strip())
    if not row:
        return None
    return row.get("ko" if lang == "ko" else "en") or None


def has_summary(document_id: str) -> bool:
    return str(document_id or "").strip() in _summaries()


_ACTION_WORDS = (
    # (조건, 국문, 영문) — 칸 제목이 아니라 **실제로 내려진** 조치만(inspection_card.ncr_actions 가 판정한다).
    ("certificate_withdrawal", "GMP 인증서 철회", "GMP certificate withdrawn"),
    ("prohibition_of_supply", "공급 금지", "supply prohibited"),
    ("recall", "출하 배치 회수", "batch recall"),
    ("ma_suspension", "판매허가 정지", "marketing authorisation suspended"),
    ("ma_revocation", "판매허가 취소", "marketing authorisation revoked"),
    ("cep_suspension", "CEP 정지", "CEP suspended"),
    ("clinical_trial_suspension", "임상시험 중지", "clinical trials suspended"),
)


def fallback_summary(*, issue_date: str = "", country: str = "", action: str = "", lang: str = "ko") -> str:
    """요약이 아직 없는 새 성명서의 사실만으로 쓴 한두 문장. 위반 내용은 옮기지 않는다."""
    import inspection_card  # 늦은 import — 이 모듈은 수집 경로 어디서든 불린다

    codes = inspection_card.ncr_actions(action or "")
    labels = {c: (ko, en) for c, ko, en in _ACTION_WORDS}
    picked = [labels[c] for c in codes if c in labels]
    where = str(country or "").strip()
    when = str(issue_date or "").strip()
    if lang == "ko":
        head = "영국 MHRA 가 " + (f"{when} " if when else "") + "이 제조소" + (f"({where})" if where else "") \
            + "에 GMP 비준수 성명서를 발행했다."
        tail = (" 조치: " + ", ".join(k for k, _ in picked) + ".") if picked else ""
        return head + tail + " 결함의 구체적인 내용은 공식 문서에서 확인한다."
    head = "MHRA issued a GMP non-compliance statement for this site" + (f" ({where})" if where else "") \
        + (f" on {when}" if when else "") + "."
    tail = (" Action: " + ", ".join(e for _, e in picked) + ".") if picked else ""
    return head + tail + " The specific deficiencies are set out in the official MHRA document."


def public_text(document_id: str, lang: str, **facts: Any) -> str:
    """공개 자리에 쓸 글 — 사람이 쓴 요약이 있으면 그것, 없으면 사실만의 한두 문장."""
    return summary(document_id, lang) or fallback_summary(lang=lang, **facts)


# ── 원문 판별 해시 ───────────────────────────────────────────────────────────────
def _en_windows(text: str) -> "list[list[str]]":
    words = _WORD_RE.findall(str(text or "").lower())
    return [words[i:i + EN_WINDOW] for i in range(0, len(words) - EN_WINDOW + 1, EN_WINDOW)]


_HANGUL_RE = re.compile(r"[가-힣]")
KO_MIN_HANGUL = 12          # 영문·숫자가 대부분인 창(번호·약어)은 국문 판별에 쓰지 않는다


def _ko_ok(window: str) -> bool:
    return len(_HANGUL_RE.findall(window)) >= KO_MIN_HANGUL


def _ko_windows(text: str) -> "list[str]":
    s = _KO_STRIP_RE.sub("", str(text or ""))
    return [w for w in (s[i:i + KO_WINDOW] for i in range(0, len(s) - KO_WINDOW + 1, KO_WINDOW)) if _ko_ok(w)]


def _h(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:HASH_HEX]


def fingerprints_of(text_en: str = "", text_ko: str = "") -> "dict[str, list[str]]":
    """원문 한 벌 → 겹치지 않는 창의 해시 목록(저장용). 원문은 돌려주지 않는다."""
    return {"en": sorted({_h(" ".join(w)) for w in _en_windows(text_en)}),
            "ko": sorted({_h(w) for w in _ko_windows(text_ko)})}


@lru_cache(maxsize=1)
def _fingerprint_sets() -> "tuple[frozenset[str], frozenset[str]]":
    data = json.loads(FINGERPRINT_FILE.read_text(encoding="utf-8"))
    if data.get("schema_version") != SCHEMA_FINGERPRINTS:
        raise ValueError(f"{FINGERPRINT_FILE.name} 스키마 불일치")
    return frozenset(data.get("en") or ()), frozenset(data.get("ko") or ())


def leaks(text: Any) -> bool:
    """걷은 원문(영문 16단어·국문 47자 이상 이어진 복사)이 이 글에 들어 있는가."""
    s = str(text or "")
    if not s.strip():
        return False
    en_set, ko_set = _fingerprint_sets()
    words = _WORD_RE.findall(s.lower())
    if en_set and len(words) >= EN_WINDOW:
        # 모든 시작점을 본다 — 복사가 창 경계에 맞춰 시작하지 않으므로.
        for i in range(0, len(words) - EN_WINDOW + 1):
            if _h(" ".join(words[i:i + EN_WINDOW])) in en_set:
                return True
    flat = _KO_STRIP_RE.sub("", s)
    if ko_set and len(flat) >= KO_WINDOW:
        for i in range(0, len(flat) - KO_WINDOW + 1):
            w = flat[i:i + KO_WINDOW]
            if _ko_ok(w) and _h(w) in ko_set:
                return True
    return False


# ── findings_search RPC 응답 정리(스냅샷 갱신 스크립트가 쓴다) ────────────────────
def sanitize_search_response(resp: Any) -> Any:
    """`documents[].findings[]` 의 MHRA 비준수 글을 요약으로 바꾼다(제자리). 다른 출처는 건드리지 않는다.

    DB 가 아직 바뀌기 전(옛 원문이 내려오는 동안)에도 커밋되는 스냅샷에 원문이 실리지 않게 하는 안전망이다.
    """
    if not isinstance(resp, dict):
        return resp
    for doc in resp.get("documents") or []:
        if not isinstance(doc, dict):
            continue
        for f in doc.get("findings") or []:
            if not isinstance(f, dict):
                continue
            src = f.get("source") or doc.get("source")
            if is_withheld_source(src):
                apply_to_finding(f, doc)
    return resp


def apply_to_finding(f: "dict[str, Any]", doc: "dict[str, Any] | None" = None) -> "dict[str, Any]":
    """지적 한 건의 finding_text(영문)·finding_text_ko(국문)를 공개용 요약으로 바꾼다(제자리)."""
    doc = doc or {}
    did = str(f.get("document_id") or doc.get("document_id") or "")
    facts = {"issue_date": str(f.get("published_date") or doc.get("published_date") or ""),
             "country": str(f.get("site_country") or doc.get("site_country") or "")}
    f["finding_text"] = public_text(did, "en", **facts)
    f["finding_text_ko"] = public_text(did, "ko", **facts)
    return f


# ── 브리프 카드 ──────────────────────────────────────────────────────────────────
NCR_DETAIL_TYPE = "mhra_gmp_ncr_statement"
# 카드 상세에서 걷는 원문 칸. operations(등록부의 제조 범위 코드 목록)·product_scope 는 사실 자료라 남긴다.
DETAIL_TEXT_KEYS = ("nature", "nature_ko", "action", "action_ko", "additional", "additional_ko", "findings_ko")


def is_withheld_card(card: Any) -> bool:
    dd = card.get("deterministic_detail") if isinstance(card, dict) else None
    return isinstance(dd, dict) and dd.get("type") == NCR_DETAIL_TYPE


def strip_withheld_card(card: "dict[str, Any]") -> int:
    """MHRA 비준수 카드의 원문 인용(quotes)과 상세의 원문 칸을 걷는다(제자리). 걷은 칸 수를 돌려준다.

    카드의 요약·핵심 사실·시사점은 우리가 쓴 글이라 남는다. 조립 단계의 검사가 모두 끝난 **뒤**에 부른다
    (검사가 위반내용 원문의 숫자·구조를 근거로 쓰기 때문).
    """
    if not is_withheld_card(card):
        return 0
    n = 0
    if card.get("quotes"):
        card["quotes"] = []
        n += 1
    dd = card["deterministic_detail"]
    for k in DETAIL_TEXT_KEYS:
        if k in dd:
            del dd[k]
            n += 1
    return n
