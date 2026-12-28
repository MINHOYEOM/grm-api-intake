#!/usr/bin/env python3
"""[본문 교체 후속 2026-11-24] 원문 본문이 바뀐 행의 분류(row_json)·지적사항(findings)을 다시 맞춘다.

## 왜 (2026-11-24)

WL 본문 재수집(`backfill_wl_body_recovery --rebuild-body-start`)이 247행의 본문을 더 긴 정확한 본문으로
바꿨다. 그 도구는 행 전체를 `build_wl_item` 으로 다시 만들어 row_json(관련도·tier)은 함께 바뀌었지만
(Tier 1→Tier 3 34행 저장 확인), findings 는 M12 가 "findings 없는 행"만 보므로 **옛 본문 기준 그대로**
남았다. 매일 원문 갱신(R4 `raw_update`)은 반대로 row_json 을 옛 값 그대로 두었다(본문은 바뀌는데 tier 는
옛 본문 판정). 본문을 바꾸는 길마다 후속 처리가 제각각이었다.

## 규칙 — 본문을 바꾸는 모든 길은 이 모듈을 부른다

1. **분류** `reclassified_row_json` — 일일 수집과 **같은 함수**(`collect_intake.build_wl_item` →
   `findings_store.raw_signal_from_intake_item`)로 새 원문의 분류를 다시 낸다. 바꾸는 칸은 분류 칸
   (`CLASSIFICATION_KEYS`)뿐이고 row_json 의 다른 칸은 그대로 둔다. 재구성 함수가 없는 소스는 None(그대로).
   row_json 은 원문과 **같은 호출**(raw_signal_apply_version)로 바뀌어야 한다 — DB 함수는 원문이 같으면
   'unchanged' 로 돌아와 row_json 만 따로 고칠 길이 없다. 그래서 쓰는 쪽이 쓰기 전에 이 함수를 부른다.
2. **지적사항** `plan_findings` — 옛 판·새 판을 같은 추출기(`findings_extractors.findings_from_raw_signal`,
   일일 적재·M12 와 같은 함수)로 뽑는다.
     · 본문만 바뀐 짝(같은 순번, 새 글이 옛 글로 시작하거나 첫 줄이 같음) → restore 계획
       (`raw_update.pair_findings`, grm-wl-truncation-restore-plan/v1). finding_id·국문·검수 결정은 번역 경로가
       옛 md5 를 대조한 뒤 영문·국문을 한 PATCH 로 바꾼다 — 여기서는 쓰지 않는다.
     · 새 글이 라이브 글로 **끝나는** 짝(앞에 문장이 붙음, `raw_update.pair_prepended`) → 같은 restore 계획에
       `pairing="prepended"` 로 싣는다. `findings_translate --export-restore` 가 새로 옮길 앞부분만 내보내고
       나머지 국문은 그대로 쓴다.
     · 새 본문에만 있는 글 → 일일 적재와 같은 삽입 함수(`findings_supabase_append._append_findings_batch`)로
       넣는다. needs_review·미번역으로 들어가 공개 게이트가 숨기고, 자동 승격·번역 루프가 이어받는다.
     · 옛 본문에만 있는 행(stale) → **건드리지 않는다**(검수·번역은 사람·LLM 결정일 수 있다). 목록만 남긴다.
   기존 findings 행은 어떤 칸도 PATCH 하지 않는다 — 사람이 정한 review_status·finding_text_ko·scope_status 보존.
3. **옛 덩어리 숨김** `plan_supersede` (166, `--supersede`) — 옛 본문에만 남은 행(stale)은 지우지 않고, 같은
   문서의 새 글이 **모두 들어가 정리(번역·반려·범위 밖 판정)됐고 하나 이상 공개된** 경우에만 되돌릴 수 있는
   '대체됨'(scope_status='superseded')으로 숨길 **후보**가 된다. 예약 실행은 후보만 재고, 숨기는 것은 사람이
   `--supersede-ids` 로 준 명단뿐이다(2026-12-25). 새 글에 빠진 문장·칸이 있으면 명단에 있어도 숨기지 않는다. 지금 공개 중(scope ok)인 행만 대상이고, 숨기기 전 값은
   findings_supersessions 에 남는다. DB 함수(grm_findings_supersede)가 같은 조건을 다시 확인한다 — 둘이 어긋나면
   (DB 가 건너뜀) `--check` 가 막는다. migration 166 적용 전에는 'supersede_unavailable' 경고만 낸다.
4. **따라잡기·검사** `main --since-days N` — 모든 원문 교체는 raw_signal_versions 에 옛 판을 남긴다(R3 ·
   migration 150 이 다른 길을 막는다). 그 기록으로 본문이 바뀐 행을 찾아 2를 다시 돌린다(멱등: 넣은 행은
   다음에 '있음'). `--check` 는 할 일이 남으면(분류가 새 본문 판정과 다름 · 넣어야 할 findings 가 남음) exit 1.

저장 단계에서 자르지 않는다: 본문·지적 글은 추출기가 낸 그대로 넣는다. 보고에는 길이·개수·id 만 싣는다.
exit: 자격증명·조회 실패 2 · `--check` 미해소 또는 쓰기 실패 1 · 그 외 0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import findings_extractors as fe
import findings_hand_worded
import findings_store
from grm_cli import BulkWriteError, BulkWriteRun
import grm_findings as gf
from grm_common import SOURCE_FDA_WL, log
from wl_body_text import stored_body

SCHEMA_VERSION = "grm-raw-body-followup/v1"
# 분류 칸 — 본문이 바뀌면 다시 계산한다. 그 밖의 row_json 칸(제목·URL·국가 보강 등)은 그대로 둔다.
CLASSIFICATION_KEYS = ("qa_relevance", "osd_relevance", "signal_tier", "modality")
# 소스별 본문 칸 — 이 칸이 바뀐 판만 후속 대상이다.
BODY_FIELDS: dict[str, tuple[str, ...]] = {
    SOURCE_FDA_WL: ("wl_body_full", "wl_body_excerpt"),
}
_FETCH_CHUNK = 40
_TIMEOUT_S = 30
_PAGE_SIZE = 200          # WL 원문이 커서(행당 ~15KB) 작게 받는다


# ---------------------------------------------------------------------------
# 분류 — 일일 수집과 같은 함수
# ---------------------------------------------------------------------------

def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def rebuild_wl_item(raw: dict[str, Any], *, excerpt: tuple[str, str] | None = None,
                    full: tuple[str, str] | None = None, record_tier: bool = True) -> Any:
    """저장 raw (+ 새 본문) → 라이브 수집과 **같은 함수**(`build_wl_item`)로 IntakeItem.

    excerpt/full 을 주지 않으면 저장 raw 의 본문·사유를 그대로 넣는다(분류 재계산용).
    """
    from collect_intake import build_wl_item

    def _s(key: str) -> str:
        return str(raw.get(key) or "")

    if excerpt is None:
        excerpt = (_s("wl_body_excerpt"), _s("wl_body_status"))
    if full is None:
        full = (stored_body(raw), _s("wl_body_status"))
    return build_wl_item(
        firm=_s("firm"), posted_raw=_s("posted_date"), letter_date_raw=_s("letter_date"),
        issuing_office=_s("issuing_office"), subject=_s("subject"), wl_href=_s("url"),
        office_verdict=_s("office_gate_verdict"), excerpt=excerpt, full=full,
        record_tier=record_tier, recipient_country=_s("recipient_country"),
        facility_country=_s("facility_country") if "facility_country" in raw else None,
    )


def _wl_classification(raw: dict[str, Any]) -> dict[str, Any]:
    item = rebuild_wl_item(raw, record_tier=False)
    row = _json_object(findings_store.raw_signal_from_intake_item(item).get("row_json"))
    return {k: row.get(k, "") for k in CLASSIFICATION_KEYS}


# 소스 → 새 원문의 분류 칸(일일 수집 함수 경유). 여기 없는 소스는 분류를 다시 내지 않는다.
CLASSIFIERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    SOURCE_FDA_WL: _wl_classification,
}


def classification_of(row_json: Any) -> dict[str, Any]:
    row = _json_object(row_json)
    return {k: row.get(k, "") for k in CLASSIFICATION_KEYS}


def reclassified_row_json(source: str, raw: dict[str, Any], row_json: Any) -> str | None:
    """새 원문 기준 row_json(분류 칸만 교체, 나머지 그대로). 재구성 함수가 없으면 None."""
    fn = CLASSIFIERS.get(source)
    if fn is None:
        return None
    row = dict(_json_object(row_json))
    row.update(fn(raw))
    return gf.canonical_json(row)


def body_changed(source: str, old_raw: dict[str, Any], new_raw: dict[str, Any]) -> bool:
    """본문 칸이 바뀌었나. BODY_FIELDS 에 없는 소스는 R4 의 소스별 본문 칸(`raw_update.CONTENT_FIELDS`)으로 본다."""
    fields = BODY_FIELDS.get(source)
    if fields:
        # 글자가 같아도 판정 구간의 시작 위치가 바뀌면 뽑히는 지적이 달라진다.
        return (any(str(old_raw.get(k) or "") != str(new_raw.get(k) or "") for k in fields)
                or (source == SOURCE_FDA_WL and stored_body(old_raw).positions() != stored_body(new_raw).positions()))
    import raw_update
    if source not in raw_update.CONTENT_FIELDS:
        return False
    return raw_update.content_sha256(source, old_raw) != raw_update.content_sha256(source, new_raw)


# ---------------------------------------------------------------------------
# 지적사항 — 같은 추출기, 기존 행은 쓰지 않는다
# ---------------------------------------------------------------------------

def _same_key(text: str) -> str:
    """따옴표 모양(' ↔ ’, " ↔ “”)이나 맨 끝 부호만 다른 글을 같은 글로 보는 열쇠. 저장 글은 바꾸지 않는다.

    [2026-12-26] 추출기가 끝에 '…' 를 붙이던 때 저장한 글은 지금 추출한 글과 끝부호만 다르다 — 다시 넣으면 두 건이 된다.
    서한 끝 회신 안내가 붙은 채 저장된 글도 안내를 뺀 글과 같은 지적이다(공개 글 교체는 승인받은 명단으로만 한다)."""
    return fe._drop_wl_reply_guidance(str(text or "")).translate(_QUOTE_FOLD).rstrip(_TAIL_MARKS)


def _md5(text: str) -> str:
    return hashlib.md5(str(text or "").encode("utf-8")).hexdigest()


def _use_stored_ids(extracted: list[dict[str, Any]], live_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """옛 판을 지금 추출기로 뽑은 글이 저장된 행과 끝부호·따옴표만 다르면 그 행의 번호를 쓴다(짝이 하나일 때만).

    번호는 글에서 나오므로, 안 맞추면 본문이 길어진 서한에서 같은 지적을 고치지 못하고 새로 넣게 된다."""
    texts = {str(r.get("finding_text") or "") for r in live_rows}      # 글자까지 같은 행이 있으면 종전 판정 그대로
    by_key: dict[str, list[str]] = {}
    for r in live_rows:
        by_key.setdefault(_same_key(r.get("finding_text")), []).append(str(r.get("finding_id") or ""))
    out = []
    for f in extracted:
        ids = by_key.get(_same_key(f.get("finding_text")), [])
        out.append(dict(f, finding_id=ids[0]) if len(ids) == 1 and str(f.get("finding_text") or "") not in texts else f)
    return out


def plan_findings(old_signal: dict[str, Any], new_signal: dict[str, Any],
                  live_rows: list[dict[str, Any]], *,
                  extract: Callable[[dict[str, Any]], list[dict[str, Any]]] | None = None,
                  ) -> dict[str, Any]:
    """한 raw_signal 의 옛 판·새 판 → {restore, insert, stale, counts}. 순수(네트워크 없음).

    live_rows = 그 raw_signal 의 현재 findings 행(finding_id·finding_text·published_date·raw_signal_id).
    """
    import raw_update   # 순환 import 방지(raw_update 가 이 모듈을 부른다)

    extract = extract or fe.findings_from_raw_signal
    old_ex = extract(old_signal) if old_signal else []
    new_ex = extract(new_signal)
    live_by_id = {str(r.get("finding_id") or ""): r for r in live_rows}
    old_ex = _use_stored_ids(old_ex, live_rows)
    pairs = raw_update.pair_findings(old_ex, new_ex, live_by_id)
    # 맨 끝 부호만 다른 행은 고칠 것이 아니다 — 이미 공개된 글을 승인 없이 바꾸지 않는다.
    # 회신 안내만 다른 행도 마찬가지다.
    bare = lambda text: fe._drop_wl_reply_guidance(str(text or "")).rstrip(_TAIL_MARKS)  # noqa: E731
    restore = [it for it in pairs.pop("restore")
               if bare(it["finding_text"]) != bare(live_by_id[it["finding_id"]].get("finding_text"))]
    new_texts = {str(f.get("finding_text") or "") for f in new_ex}
    same_ids = {str(r.get("finding_id") or "") for r in live_rows if str(r.get("finding_text") or "") in new_texts}
    live_texts = {str(r.get("finding_text") or "") for r in live_rows}
    prepended = raw_update.pair_prepended(
        live_rows, new_ex,
        same_ids | {it["finding_id"] for it in restore},
        live_texts | {it["finding_text"] for it in restore})
    restore = restore + prepended
    restore_src = {it["finding_id"] for it in restore}
    restore_dst = {_md5(it["finding_text"]) for it in restore}
    live_md5 = {_md5(str(r.get("finding_text") or "")) for r in live_rows}
    # [2026-12-24] 따옴표 모양만 다른 글은 이미 있는 지적이다 — 다시 넣으면 같은 지적이 두 건이 된다.
    live_keys = {_same_key(r.get("finding_text")) for r in live_rows}
    # [2026-12-26] 회신 안내가 붙은 채 공개된 글은 '앞에 문장이 붙은 새 글'의 끝과 글자가 달라 짝을 못 맺는다. 그대로 두면
    # 같은 지적을 새로 넣는다. 안내를 뺀 글이 새 글의 끝이면 넣지 않고 둔다 — 공개 글에서 안내를 떼면 위 짝짓기가 잇는다.
    waiting = {str(r.get("finding_id") or ""): tail for r in live_rows
               if str(r.get("scope_status") or "ok") == "ok" and str(r.get("review_status") or "") != "rejected"
               and (tail := fe._drop_wl_reply_guidance(str(r.get("finding_text") or ""))) != str(r.get("finding_text") or "")
               and len(tail) >= raw_update.PREPENDED_MIN_CHARS}
    is_waiting = lambda text: any(text.endswith(t) for t in waiting.values())  # noqa: E731
    guidance_held = [f for f in new_ex if is_waiting(str(f.get("finding_text") or ""))
                     and str(f.get("finding_text") or "") not in live_texts
                     and _same_key(f.get("finding_text")) not in live_keys
                     and _md5(str(f.get("finding_text") or "")) not in restore_dst]
    held_md5 = {_md5(str(f["finding_text"])) for f in guidance_held}
    held_src = {fid for fid, t in waiting.items() if any(str(f["finding_text"]).endswith(t) for f in guidance_held)}
    insert, seen = [], set()
    for f in new_ex:
        digest = _md5(str(f.get("finding_text") or ""))
        if (digest in held_md5 or digest in live_md5 or digest in restore_dst or digest in seen
                or _same_key(f.get("finding_text")) in live_keys):
            continue
        seen.add(digest)
        insert.append(f)
    old_keys = {_same_key(f.get("finding_text")) for f in old_ex}
    new_md5 = {_md5(str(f.get("finding_text") or "")) for f in new_ex}
    new_keys = {_same_key(f.get("finding_text")) for f in new_ex}
    # 새 글과 글자까지 같은 행이 따로 있으면 따옴표만 다른 옛 행은 겹친 것이므로 그대로 stale 이다.
    exact_keys = {_same_key(r.get("finding_text")) for r in live_rows
                  if _md5(str(r.get("finding_text") or "")) in new_md5}
    stale = sorted(str(r.get("finding_id") or "") for r in live_rows
                   if _md5(str(r.get("finding_text") or "")) not in new_md5
                   and (_same_key(r.get("finding_text")) not in new_keys
                        or _same_key(r.get("finding_text")) in exact_keys)
                   and str(r.get("finding_id") or "") not in restore_src | held_src)
    return {"restore": restore, "insert": insert, "stale": stale, "new_extracted": new_ex,
            # 옛 본문에서도 뽑히는데 DB 에 없는 글 — 본문이 아니라 추출 규칙이 바뀌어 새로 생긴 것이다.
            "rule_made_ids": {str(f.get("finding_id") or "") for f in insert if _same_key(f.get("finding_text")) in old_keys},
            "ambiguous_ids": list(pairs.get("ambiguous_ids") or []),
            "counts": {"live": len(live_rows), "extracted_new": len(new_ex),
                       "same_text": sum(1 for r in live_rows
                                        if _md5(str(r.get("finding_text") or "")) in new_md5),
                       "restore": len(restore), "prepended": len(prepended), "insert": len(insert), "stale": len(stale),
                       "guidance_held": len(guidance_held),
                       "ambiguous": int(pairs.get("ambiguous", 0))}}


# ---------------------------------------------------------------------------
# 옛 덩어리 숨김 판정(166) — 순수
# ---------------------------------------------------------------------------

SUPERSEDE_RPC = "grm_findings_supersede"
LIVE_SELECT = "finding_id,raw_signal_id,finding_text,published_date,review_status,scope_status,finding_text_ko,finding_language"


def is_public(row: dict[str, Any]) -> bool:
    """034 공개 게이트와 같은 조건 — scope ok · 반려 아님 · 국문 있음(또는 원문 국문)."""
    return (str(row.get("scope_status") or "") == "ok"
            and str(row.get("review_status") or "") != "rejected"
            and (str(row.get("finding_text_ko") or "") != ""
                 or str(row.get("finding_language") or "") == "KO"))


def _settled(row: dict[str, Any]) -> bool:
    """더 기다릴 일이 없는 새 글 — 공개됐거나, 반려됐거나, 범위 밖으로 판정됐다(번역 대기 아님)."""
    return (is_public(row) or str(row.get("review_status") or "") == "rejected"
            or str(row.get("scope_status") or "") != "ok")


# [2026-12-10] 옛 행을 숨겨도 되는지 — 옛 글의 모든 문장이 새 글 어딘가에 그대로 있어야 한다.
# 11-24 재추출 실측: 옛 공개 행 191건 중 185건은 문장이 전부 새 글에 있었지만(제목 없는 'Specifically…'
# 조각 → 새 글은 제목+본문), 6건은 새 글에 없는 위반 항목·문단을 품고 있었다(예: GLP 장비 위반 한 항목).
# 그 6건까지 숨기면 사이트에서 내용이 사라진다 — 누락 0 원칙상 덮이지 않은 옛 행은 숨기지 않고 공개로 둔다.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.;:])\s+")
_SENTENCE_MIN_CHARS = 25   # 이보다 짧은 조각(머리 번호·"See:" 등)은 문장 대조에서 뺀다


# [2026-12-10 21행 점검] 본문 재수집 전후로 따옴표 모양만 바뀐 경우("…" ↔ “…”, Regenerative Processing Plant)와
# 옛 덩어리가 절 제목을 문장 앞에 달고 있는 경우("Misbranded Drug Violations Further, …" — 새 추출은 제목을
# 떼고 "Further, …" 로 시작, Dermal Source)를 '새 글에 없음'으로 잘못 셌다. 대조할 때만 맞춘다(저장 글은 그대로).
_TAIL_MARKS = " .,;:…"
_QUOTE_FOLD = str.maketrans({"\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2018": "'", "\u2019": "'"})
# [2026-12-26] 비위생적 조건 절의 제목("Insanitary Conditions Your firm …")도 새 추출은 떼고 시작한다(Healwell).
# 제목 두 낱말만 떼고 뒤 문장은 그대로 대조한다.
_LEADING_HEADING_RE = re.compile(r"^(?:(?:[A-Z][A-Za-z]*\s+){2,5}Violations|Insanitary Conditions)\s+(?=[A-Z])")
# [2026-12-23] 두 항목을 한 덩어리로 담은 옛 행에서 앞 항목이 마침표 없이 끝나면("… CAPA were sufficient 2. Your firm …")
# 다음 항목 번호가 앞 문장 끝에 붙어, 새 글에 문장이 다 있는데도 '없음'으로 셌다(54문서가 겹친 채 공개). 번호만 떼고 본다.
_TRAILING_ITEM_NO_RE = re.compile(r"\s+\d{1,2}\.$")
# 지적 목록을 여는 정형 안내 문장. 지적 내용이 없고 새 추출은 이 문장을 버리므로, 이것만 새 글에 없다고 옛 행을 남기지 않는다.
# 실제로 확인한 문장만 그대로 적는다 — 패턴으로 넓히지 않는다(내용이 섞인 문장까지 빼면 내용이 숨는다).
_LIST_LEAD_INS = frozenset((
    "During our inspection, our investigator observed specific violations including, but not limited to, the following:",
    "During our inspection, our investigator observed specific violations including, but not limited to, the following.",
    "During our inspection, our investigators observed specific violations including, but not limited to, the following:",
    "During our inspection, our investigators observed specific violations including, but not limited to, the following.",
    "significant violations were observed including, but not limited to, the following:",
    "During our inspection, our investigator observed specific violations and deviations including, but not limited to, the following:",
    "During our inspection, our investigators observed specific violations and deviations including, but not limited to, the following:",
    "CGMP Violations",
    "Finished Drug Violations",
    "Active Pharmaceutical Ingredient CGMP Deviations",
))


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _norm_cmp(text: str) -> str:
    return _norm_ws(text).translate(_QUOTE_FOLD)


def _cut_section_titles(text: str) -> list[str]:
    """문장으로 가르되, 추출기가 떼는 의약품 위반 절 제목('… Misbranding Violations')에서도 끊고 제목은 뺀다.

    [2026-12-26] 제목이 앞뒤 문장에 붙은 채로 견주면 내용이 새 글에 다 있어도 '없음'이 된다(89통 중 다수).
    제목 규칙은 추출기의 것을 그대로 쓴다 — 따로 적으면 추출기만 바뀔 때 다시 어긋난다."""
    pieces = fe._WL_DRUG_SECTION_RE.split(text.rstrip("… "))     # 끝의 '…' 는 옛 추출기가 붙인 표시다
    return [s.strip() for piece in pieces for s in _SENTENCE_SPLIT_RE.split(piece.strip()) if s.strip()]


def stale_covered(old_text: str, new_texts: Iterable[str]) -> bool:
    """옛 글의 문장(25자 이상)이 모두 새 글 중 하나에 그대로 들어 있나. 문장이 없으면 글 전체로 본다.

    따옴표 모양은 같게 보고, 문장 앞에 붙은 절 제목("… Violations ")은 떼고 본다(추출기가 제목을 떼므로).
    문장 끝에 붙은 다음 항목 번호와 목록을 여는 정형 안내 문장도 빼고 본다(내용은 그대로 대조한다)."""
    news = [_norm_cmp(t) for t in new_texts if _norm_ws(t)]
    old = _norm_cmp(old_text)
    if not old or not news:
        return False
    parts = _cut_section_titles(old)
    parts = [_TRAILING_ITEM_NO_RE.sub("", s) for s in parts[:-1]] + parts[-1:]   # 뒤에 다음 항목이 이어질 때만
    sentences = [_LEADING_HEADING_RE.sub("", s) for s in parts
                 if len(s) >= _SENTENCE_MIN_CHARS and s not in _LIST_LEAD_INS]
    return all(any(s in n for n in news) for s in (sentences or [old]))


# 항목 번호·기호만 남은 조각 — 빠져도 내용이 아니다.
_NOT_CONTENT_RE = re.compile(r"^(?:\W*\d{0,2}\W*)$")


def missing_sentences(old_text: str, new_texts: Iterable[str]) -> list[str]:
    """[2026-12-25] 새 글에 없는 옛 글의 문장 전부 — 숨기기 직전 마지막 대조. 비어야 숨길 수 있다.

    stale_covered 는 25자 미만 조각을 빼고 보지만 여기서는 길이로 빼지 않는다("Lot 1234 failed." 도 내용이다).
    항목 번호와 _LIST_LEAD_INS 만 뺀다."""
    news = [_norm_cmp(t) for t in new_texts if _norm_ws(t)]
    parts = _cut_section_titles(_norm_cmp(old_text))
    parts = [_TRAILING_ITEM_NO_RE.sub("", s) for s in parts[:-1]] + parts[-1:]
    sentences = [_LEADING_HEADING_RE.sub("", s) for s in parts
                 if not _NOT_CONTENT_RE.match(s) and s not in _LIST_LEAD_INS]

    def held(s: str) -> bool:
        if len(s) >= _SENTENCE_MIN_CHARS:
            return any(s in n for n in news)
        return any(re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", n) for n in news)   # 짧은 조각은 낱말 경계까지
    return [s for s in (sentences or [_norm_cmp(old_text)]) if not held(s)]


def _supersede_targets(plan: dict[str, Any], live_rows: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """(덮인 대상, 덮이지 않은 대상). 대상 = stale 중 scope ok·반려 아닌 행."""
    live_by_id = {str(r.get("finding_id") or ""): r for r in live_rows}
    new_texts = [str(f.get("finding_text") or "") for f in plan.get("new_extracted") or []]
    covered, uncovered = [], []
    for fid in plan["stale"]:
        row = live_by_id.get(fid, {})
        if str(row.get("scope_status") or "") != "ok" or str(row.get("review_status") or "") == "rejected":
            continue
        (covered if stale_covered(str(row.get("finding_text") or ""), new_texts) else uncovered).append(fid)
    return covered, uncovered


def plan_supersede(raw_signal_id: str, plan: dict[str, Any], live_rows: list[dict[str, Any]],
                   ) -> tuple[list[dict[str, Any]], str]:
    """(숨길 항목, 대기 사유). 항목 = grm_findings_supersede 입력. 사유가 비면 판정 완료.

    숨기는 조건: 새 본문의 글이 **모두** DB 에 있고 · 본문만 바뀐 짝(restore)이 남아 있지 않고 ·
    새 글이 모두 정리됐고(번역 대기 없음) · 하나 이상 공개 중. 대상 = stale 중 scope ok·반려 아닌 행
    가운데 **문장이 모두 새 글에 들어 있는 행**(stale_covered). 덮이지 않은 행은 숨기지 않는다(내용 보존).
    """
    targets, uncovered = _supersede_targets(plan, live_rows)
    if not targets:
        return [], ("stale_not_covered" if uncovered else "")
    new_rows, why = _replacement_rows(plan, live_rows)
    if why:
        return [], why
    by = sorted({str(r.get("finding_id") or "") for r in new_rows} - set(targets))
    if not by:
        return [], "no_public_replacement"
    return [{"finding_id": fid, "raw_signal_id": raw_signal_id, "superseded_by": by,
             "reason": "body_recollected"} for fid in targets], ""


def _replacement_rows(plan: dict[str, Any], live_rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """(새 본문 글의 DB 행, 대기 사유). 새 글이 모두 정리됐고 하나 이상 공개일 때만 사유가 빈다."""
    if plan["restore"]:
        return [], "restore_pending"
    live_by_md5 = {_md5(str(r.get("finding_text") or "")): r for r in live_rows}
    live_by_key = {_same_key(r.get("finding_text")): r for r in live_rows}
    new_rows = [live_by_md5.get(_md5(str(f.get("finding_text") or "")))
                or live_by_key.get(_same_key(f.get("finding_text"))) for f in plan["new_extracted"]]
    if not new_rows or any(r is None for r in new_rows):
        return [], "new_not_inserted"
    if not all(_settled(r) for r in new_rows):
        return [], "new_untranslated"
    if not any(is_public(r) for r in new_rows):
        return [], "no_public_replacement"
    return new_rows, ""


# 숨기기 전에 새 글로 따라왔는지 보는 칸·연결. 옛 글 하나가 여러 새 글로 나뉘므로 새 글 전체를 합쳐서 견준다.
_REVIEW_CELLS = "finding_id,category_code,detail_text,detail_text_ko,fei,inspector_names"
_REVIEW_EDGES = {"finding_clause": ("citation_key", "citation_paragraph"), "finding_product": ("axis", "value")}


def _missing_fields(old: dict[str, Any], news: list[dict[str, Any]], old_edges: dict[str, set],
                    new_edges: dict[str, set]) -> list[str]:
    """옛 글에 있던 값 가운데 새 글 어디에도 없는 칸 이름. 순수."""
    gaps = []
    if _has_value(old.get("detail_text")) and missing_sentences(
            str(old["detail_text"]), [str(n.get("detail_text") or "") for n in news]):
        gaps.append("detail_text")
    if _has_value(old.get("detail_text_ko")) and not any(_has_value(n.get("detail_text_ko")) for n in news):
        gaps.append("detail_text_ko")
    if _has_value(old.get("fei")) and old["fei"] not in [n.get("fei") for n in news]:
        gaps.append("fei")
    if set(old.get("inspector_names") or []) - {x for n in news for x in n.get("inspector_names") or []}:
        gaps.append("inspector_names")
    gaps += [f"{t}({len(old_edges.get(t, set()) - new_edges.get(t, set()))})" for t in _REVIEW_EDGES
             if old_edges.get(t, set()) - new_edges.get(t, set())]
    return gaps


def review_supersede(base_url: str, service_key: str, targets: list[dict[str, Any]],
                     get_rows: Callable[..., list[dict[str, Any]] | None]) -> bool:
    """후보마다 빠진 문장·칸을 재서 채운다(읽기만). 조회에 실패하면 False — 못 쟀으면 숨기지 않는다.

    targets 원소: {finding_id, old_text, news:[공개 중인 새 글 행], …} → missing_sentences·missing_chars·missing_fields
    ·category_note 를 더하고 old_text·news 는 뗀다."""
    ids = sorted({i for t in targets for i in [t["finding_id"], *(str(n["finding_id"]) for n in t["news"])]})
    cells = get_rows(base_url, service_key, "findings", _REVIEW_CELLS, "finding_id", ids)
    edges: dict[str, dict[str, set]] = {}
    ok = cells is not None
    for table, cols in _REVIEW_EDGES.items():
        rows = get_rows(base_url, service_key, table, "finding_id," + ",".join(cols), "finding_id", ids)
        ok = ok and rows is not None
        for r in rows or []:
            edges.setdefault(str(r.get("finding_id") or ""), {}).setdefault(table, set()).add(
                tuple(str(r.get(c) or "") for c in cols))
    by_id = {str(r.get("finding_id") or ""): r for r in cells or []}
    for t in targets:
        new_ids = [str(n["finding_id"]) for n in t["news"]]
        lost = missing_sentences(t.pop("old_text"), [str(n.get("finding_text") or "") for n in t.pop("news")])
        t.update(missing_sentences=len(lost), missing_chars=sum(map(len, lost)), missing_text=lost)
        old, news = by_id.get(t["finding_id"]), [by_id[i] for i in new_ids if i in by_id]
        if not ok or old is None or len(news) != len(new_ids):
            t["missing_fields"] = ["조회 실패"]
            ok = False
            continue
        merged = {tb: set().union(*(edges.get(i, {}).get(tb, set()) for i in new_ids)) for tb in _REVIEW_EDGES}
        t["missing_fields"] = _missing_fields(old, news, edges.get(t["finding_id"], {}), merged)
        category = str(old.get("category_code") or "")
        if category and category not in {str(n.get("category_code") or "") for n in news}:
            t["category_note"] = category     # 막지는 않는다 — 이 분류로 찾던 사람에게 안 보이게 된다는 표시
    return ok


def supersede_ready(target: dict[str, Any]) -> bool:
    return not target["missing_sentences"] and not target["missing_fields"]


def _default_supersede(base_url: str, service_key: str, items: list[dict[str, Any]], changed_by: str
                       ) -> dict[str, Any]:
    """RPC 호출. 반환: {'superseded', 'skipped'} 또는 {'unavailable': True} (166 미적용) 또는 {'error'}."""
    import requests
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}",
               "Content-Type": "application/json"}
    url = f"{base_url.rstrip('/')}/rest/v1/rpc/{SUPERSEDE_RPC}"
    try:
        resp = requests.post(url, headers=headers, json={"p_items": items, "p_changed_by": changed_by},
                             timeout=_TIMEOUT_S)
    except requests.exceptions.RequestException as exc:
        return {"error": type(exc).__name__}
    if resp.status_code == 404:
        return {"unavailable": True}
    if resp.status_code >= 400:
        return {"error": f"http_{resp.status_code}"}
    try:
        data = resp.json()
    except ValueError:
        return {"error": "invalid_rpc_response"}
    return data if isinstance(data, dict) else {"error": "invalid_rpc_response"}


# ---------------------------------------------------------------------------
# 한 묶음 후속 — 쓰는 쪽(재수집 도구·R4·따라잡기)이 모두 이 함수를 부른다
# ---------------------------------------------------------------------------

def _default_get_rows(base_url: str, service_key: str, table: str, select: str, key: str,
                      ids: list[str]) -> list[dict[str, Any]] | None:
    import raw_update
    import requests
    return raw_update._get_rows(base_url, service_key, table, select, key, ids, get=requests.get)


def _default_append(base_url: str, service_key: str, findings: list[dict[str, Any]],
                    *, bulk: BulkWriteRun, approved_ids: Iterable[str] = (),
                    ) -> tuple[int, int, bool, list[str]]:
    import findings_supabase_append as fsa
    return fsa._append_findings_batch(base_url, service_key, findings, bulk=bulk, approved_ids=approved_ids)


_PREVIEW_KEYS = ("finding_id", "category_code", "modality")
_PREVIEW_HEAD_CHARS = 200   # 보고서 표시용 — 저장하는 글은 자르지 않는다


def hand_categories(root: Path = Path(__file__).resolve().parent) -> dict[str, str]:
    """사람이 원문을 읽고 정한 분류 {finding_id: category_code} — docs/findings_category_fix_*.json 전부."""
    import findings_category_fix as fcf
    return {it["finding_id"]: it["to"] for f in sorted((root / "docs").glob("findings_category_fix_*.json"))
            for it in fcf.load_list(str(f))}


def hand_category_conflicts(live_rows: list[dict[str, Any]], insert: list[dict[str, Any]], hand: dict[str, str],
                            ) -> list[dict[str, str]]:
    """새로 넣을 지적의 규칙 분류가 이 서한에서 사람이 정한 분류에 없는 것. 순수.

    사람이 정한 행은 규칙으로 재현되지 않는 것이 있다. 본문을 다시 받아 새 행이 들어가면 그 판단이 조용히 사라진다."""
    chosen = sorted({hand[fid] for r in live_rows if (fid := str(r.get("finding_id") or "")) in hand})
    return [{"finding_id": str(f.get("finding_id") or ""), "rule": str(f.get("category_code") or ""),
             "chosen_by_hand": ",".join(chosen)}
            for f in insert if chosen and f.get("category_code") not in chosen]


def followup(base_url: str, service_key: str,
             changes: Iterable[tuple[dict[str, Any], dict[str, Any]]], *,
             dry_run: bool,
             get_rows: Callable[..., list[dict[str, Any]] | None] | None = None,
             append_fn: Callable[..., tuple[int, int, bool, list[str]]] | None = None,
             extract: Callable[[dict[str, Any]], list[dict[str, Any]]] | None = None,
             supersede: bool = False,
             supersede_ids: Iterable[str] = (),
             supersede_fn: Callable[..., dict[str, Any]] | None = None,
             changed_by: str = "",
             insert_ids: Iterable[str] = (),
             hold_rule_made: bool = False,
             hold_inserts: Iterable[str] = (),
             ) -> tuple[dict[str, Any], dict[str, Any]]:
    """(옛 행, 새 행) 쌍들 → 지적사항 맞추기 + 분류 일치 점검. 반환: (요약, restore 계획).

    행 = raw_signals 행 모양(raw_signal_id·source·raw_json·row_json …). 새 행은 **지금 정본**이다.
    findings 는 새 본문에만 있는 글만 넣는다(dry_run 이면 세기만). 기존 findings 는 쓰지 않는다.
    insert_ids 를 주면 새 글 중 그 finding_id 만 넣는다(사람이 승인한 명단).
    hold_rule_made=True(예약 실행)는 이미 공개 글이 있는 서한에서, 옛 본문에서도 똑같이 뽑히는 글을 넣지 않고 rule_made_held 로
    알리기만 한다. [2026-12-26] 추출 규칙을 고칠 때마다 최근 본문이 바뀐 서한에 새 글이 저절로 들어가 번역·공개까지 갔다.
    그런 글은 전체 미리보기(wl_reextract)로 읽고 승인받은 명단으로 넣는다.
    hold_inserts = 새 글을 넣지 않고 stored_doc_held 로 알리기만 할 문서(raw_signal_id). 매일 수집이 저장된 식약처 실사에 쓴다.
    supersede=True 는 옛 글의 숨김 **후보를 재기만** 한다(supersede_review). 실제로 숨기는 것은 사람이 준
    supersede_ids 뿐이고, 그중 하나라도 후보가 아니거나 빠진 문장·칸이 있으면 하나도 숨기지 않는다(supersede_refused).
    """
    import raw_update

    get_rows = get_rows or _default_get_rows
    bulk = BulkWriteRun()
    if append_fn is None:
        def append_fn(base, key, rows):
            return _default_append(base, key, rows, bulk=bulk, approved_ids=only)
    pairs = [(o, n) for o, n in changes
             if body_changed(str(n.get("source") or ""), _json_object(o.get("raw_json")),
                             _json_object(n.get("raw_json")))]
    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "dry_run": dry_run, "rows": len(pairs),
        "lookup_failed": 0, "row_json_stale": 0, "row_json_unsupported": 0,
        "tier_transitions": {}, "relevance_transitions": {},
        "findings": Counter(), "inserted": 0, "duplicate": 0, "write_errors": 0,
        "pending_insert": 0, "per_row": [], "errors": [],
        "supersede_due": 0, "superseded": 0, "supersede_skipped": [], "supersede_unavailable": False,
        "supersede_waiting": Counter(), "supersede_uncovered": [], "hand_category_review": 0,
        "supersede_review": [], "supersede_check_failed": False, "supersede_refused": [],
        "rule_made_held": [], "hand_worded_held": [], "stored_doc_held": [],
    }
    hand = hand_categories()
    only = {str(i) for i in insert_ids}
    no_insert = {str(i) for i in hold_inserts}
    sup_items: list[dict[str, Any]] = []
    review: list[dict[str, Any]] = summary["supersede_review"]
    plan_items: list[dict[str, Any]] = []
    plan = {"schema_version": raw_update.RESTORE_PLAN_SCHEMA_VERSION, "report": {}, "items": plan_items}
    if not pairs:
        return _finish(summary, plan)

    ids = [str(n.get("raw_signal_id") or "") for _o, n in pairs]
    live_rows = get_rows(base_url, service_key, "findings", LIVE_SELECT, "raw_signal_id", ids)
    if live_rows is None:
        summary["lookup_failed"] = 1
        summary["errors"].append("findings 조회 실패")
        return _finish(summary, plan)
    live_by_raw: dict[str, list[dict[str, Any]]] = {}
    for r in live_rows:
        live_by_raw.setdefault(str(r.get("raw_signal_id") or ""), []).append(r)

    tiers: Counter[str] = Counter()
    rels: Counter[str] = Counter()
    for old, new in pairs:
        rid = str(new.get("raw_signal_id") or "")
        source = str(new.get("source") or "")
        new_raw = _json_object(new.get("raw_json"))
        before = classification_of(old.get("row_json"))
        stored = classification_of(new.get("row_json"))
        rec: dict[str, Any] = {"raw_signal_id": rid, "document_id": str(new.get("document_id") or "")}
        expected_text = None
        try:
            expected_text = reclassified_row_json(source, new_raw, new.get("row_json"))
        except Exception as exc:  # noqa: BLE001 — 건별 실패는 세고 넘긴다
            summary["errors"].append(f"{rid}: reclassify_raised:{type(exc).__name__}")
        if expected_text is None:
            summary["row_json_unsupported"] += 1
        else:
            expected = classification_of(expected_text)
            if expected != stored:
                summary["row_json_stale"] += 1
                rec["row_json_stale"] = {k: [stored.get(k), expected.get(k)]
                                         for k in CLASSIFICATION_KEYS if stored.get(k) != expected.get(k)}
        tiers[f"{before.get('signal_tier') or '-'}→{stored.get('signal_tier') or '-'}"] += 1
        rels[f"{before.get('qa_relevance') or '-'}→{stored.get('qa_relevance') or '-'}"] += 1
        try:
            p = plan_findings(old, new, live_by_raw.get(rid, []), extract=extract)
        except Exception as exc:  # noqa: BLE001
            summary["errors"].append(f"{rid}: extract_raised:{type(exc).__name__}")
            continue
        if only:
            p["insert"] = [f for f in p["insert"] if str(f.get("finding_id") or "") in only]
            p["counts"]["insert"] = len(p["insert"])
        # 표기를 사람이 정한 서한은 원문 표기의 글을 넣지도, 복원 계획에 싣지도 않는다. 본문이 바뀐 것은 사람이 읽고 반영한다.
        p["insert"], kept_out = findings_hand_worded.split_held(
            p["insert"], (r.get("finding_id") for r in live_by_raw.get(rid, [])), only)
        worded = findings_hand_worded.hand_worded().get(rid, frozenset())
        kept_out += [{"raw_signal_id": rid, "finding_id": it["finding_id"]} for it in p["restore"] if it["finding_id"] in worded]
        p["restore"] = [it for it in p["restore"] if it["finding_id"] not in worded]
        if kept_out:
            p["counts"].update(insert=len(p["insert"]), restore=len(p["restore"]))
            summary["hand_worded_held"].extend(kept_out)
            log("WARN", findings_hand_worded.held_message(kept_out))
        if hold_rule_made and p["rule_made_ids"] and any(is_public(r) for r in live_by_raw.get(rid, [])):
            held = [f for f in p["insert"] if str(f.get("finding_id") or "") in p["rule_made_ids"]]
            p["insert"] = [f for f in p["insert"] if str(f.get("finding_id") or "") not in p["rule_made_ids"]]
            p["counts"]["insert"] = len(p["insert"])
            summary["rule_made_held"].extend({"document_id": rec["document_id"], "finding_id": str(f.get("finding_id") or ""),
                                              "head": _norm_ws(f.get("finding_text") or "")[:_PREVIEW_HEAD_CHARS]} for f in held)
            log("WARN", f"추출 규칙이 바뀌어 생긴 새 글 {len(held)}건은 넣지 않음(승인 필요): {rec['document_id'] or rid}")
        if rid in no_insert and p["insert"]:
            summary["stored_doc_held"].append({"document_id": rec["document_id"], "insert": len(p["insert"])})
            log("WARN", f"이미 저장된 문서에 새 지적 {len(p['insert'])}건은 넣지 않음(미리보기·승인 필요): {rec['document_id'] or rid}")
            p["insert"] = []
            p["counts"]["insert"] = 0
        summary["findings"].update({k: v for k, v in p["counts"].items() if v})
        plan_items.extend(p["restore"])
        rec.update({"tier": [before.get("signal_tier"), stored.get("signal_tier")],
                    "relevance": [before.get("qa_relevance"), stored.get("qa_relevance")],
                    **{k: p["counts"][k] for k in ("live", "extracted_new", "same_text", "restore",
                                                   "insert", "stale")},
                    "stale_ids": p["stale"],
                    "ambiguous_ids": p["ambiguous_ids"]})
        if supersede:
            live = live_by_raw.get(rid, [])
            items, waiting = plan_supersede(rid, p, live)
            covered, uncovered = _supersede_targets(p, live)
            new_rows, not_ready = _replacement_rows(p, live)
            if not not_ready:   # 새 글이 공개됐으니 옛 글과 겹쳐 보인다 — 빠짐을 재서 사람에게 보인다
                texts = {str(r.get("finding_id") or ""): str(r.get("finding_text") or "") for r in live}
                shown = [r for r in new_rows if is_public(r)]
                review.extend({"finding_id": fid, "raw_signal_id": rid, "document_id": rec["document_id"],
                               "superseded_by": [str(r["finding_id"]) for r in shown], "old_text": texts[fid],
                               "news": shown} for fid in covered + uncovered)
            if uncovered:   # 숨기지 않고 공개로 남긴 옛 행 — 사람 검토 몫(새 글에 없는 내용이 있다)
                summary["supersede_uncovered"].extend(uncovered)
                rec["supersede_uncovered"] = uncovered
            if waiting:
                summary["supersede_waiting"][waiting] += 1
                rec["supersede_waiting"] = waiting
            sup_items.extend(items)
            rec["supersede"] = len(items)
            if items:   # 미리보기에서 사람이 '옛 행 → 같은 내용을 담은 새 행'을 바로 대조한다
                rec["supersede_items"] = [{"finding_id": i["finding_id"], "superseded_by": i["superseded_by"]}
                                          for i in items]
        if p["insert"]:
            conflicts = hand_category_conflicts(live_by_raw.get(rid, []), p["insert"], hand)
            if conflicts:   # 막지는 않는다 — 미리보기에서 사람이 보고, 넣은 뒤에는 명단으로 고친다
                rec["hand_category_review"] = conflicts
                summary["hand_category_review"] += len(conflicts)
                log("WARN", f"사람이 분류를 정한 서한 {rec['document_id'] or rid}: 새 지적 {len(conflicts)}건의 규칙 분류가 다름 — 확인 필요")
            rec["insert_preview"] = [{k: str(f.get(k) or "") for k in _PREVIEW_KEYS}
                                     | {"length": len(str(f.get("finding_text") or "")),
                                        "head": _norm_ws(f.get("finding_text") or "")[:_PREVIEW_HEAD_CHARS]}
                                     for f in p["insert"]]
            if dry_run:
                summary["pending_insert"] += len(p["insert"])
            else:
                try:
                    ins, dup, had_err, errs = append_fn(base_url, service_key, p["insert"])
                except Exception as exc:  # noqa: BLE001
                    ins, dup, had_err, errs = 0, 0, True, [f"append_raised:{type(exc).__name__}"]
                summary["inserted"] += ins
                summary["duplicate"] += dup
                if had_err:
                    summary["write_errors"] += 1
                    summary["pending_insert"] += max(0, len(p["insert"]) - ins - dup)
                    summary["errors"].extend(f"{rid}: {e}" for e in errs[:3])
        summary["per_row"].append(rec)
    if review and not review_supersede(base_url, service_key, review, get_rows):
        summary["supersede_check_failed"] = True
        summary["errors"].append("숨김 후보의 빠짐 대조 조회 실패")
    ready = {t["finding_id"] for t in review if supersede_ready(t)}
    sup_items = [i for i in sup_items if i["finding_id"] in ready]
    summary["supersede_due"] = len(sup_items)
    wanted = {str(i) for i in supersede_ids}
    if wanted:
        summary["supersede_refused"] = sorted(wanted - {i["finding_id"] for i in sup_items})
        sup_items = [i for i in sup_items if i["finding_id"] in wanted]
        if sup_items and not dry_run and not summary["supersede_refused"]:
            supersede = supersede_fn or _default_supersede

            def send(batch, _offset):
                res = supersede(base_url, service_key, batch, changed_by or "raw_body_followup")
                if res.get("unavailable"):
                    summary["supersede_unavailable"] = True
                    log("WARN", f"옛 덩어리 숨김 대상 {len(sup_items)}건 — migration 166 미적용이라 이번엔 숨기지 않음")
                    raise BulkWriteError("supersede RPC unavailable")
                elif res.get("error"):
                    raise BulkWriteError(str(res["error"]))
                else:
                    summary["superseded"] += int(res.get("superseded") or 0)
                    summary["supersede_skipped"].extend(res.get("skipped") or [])

            try:
                bulk.write(sup_items, send)
            except BulkWriteError as exc:
                if not summary["supersede_unavailable"]:
                    summary["write_errors"] += 1
                    summary["errors"].append(f"supersede: {exc}")
    summary["tier_transitions"] = dict(sorted(tiers.items()))
    summary["relevance_transitions"] = dict(sorted(rels.items()))
    log("INFO", f"본문 교체 후속{' [DRY]' if dry_run else ''}: 숨김 후보 {len(review)} · 행 {len(pairs)} · 분류 어긋남 "
                f"{summary['row_json_stale']} · findings 넣기 {summary['inserted'] or summary['pending_insert']} "
                f"· restore {len(plan_items)} · 옛 본문에만 남은 행 {summary['findings'].get('stale', 0)}")
    return _finish(summary, plan)


def _finish(summary: dict[str, Any], plan: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    summary["findings"] = dict(summary["findings"])
    summary["supersede_waiting"] = dict(summary["supersede_waiting"])
    items = plan["items"]
    items.sort(key=lambda it: (it.get("published_date") or "", it.get("finding_id") or ""), reverse=True)
    plan["report"] = {
        "schema_version": plan["schema_version"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "origin": "raw_body_followup",
        "mapped": len(items),
        "new_chars_total": sum(int(it.get("new_chars") or 0) for it in items),
        "old_chars_total": sum(int(it.get("old_chars") or 0) for it in items),
    }
    return summary, plan


def unresolved(summary: dict[str, Any]) -> list[str]:
    """`--check` 가 막는 사유 — 자동으로 해야 했는데 남은 것만(사람 검토 몫인 stale·모호는 제외)."""
    reasons = []
    if summary.get("lookup_failed"):
        reasons.append("lookup_failed")
    if summary.get("row_json_stale"):
        reasons.append(f"row_json_stale:{summary['row_json_stale']}")
    if summary.get("pending_insert"):
        reasons.append(f"pending_insert:{summary['pending_insert']}")
    if summary.get("write_errors"):
        reasons.append(f"write_errors:{summary['write_errors']}")
    if summary.get("supersede_check_failed"):
        reasons.append("supersede_check_failed")
    if summary.get("supersede_refused"):
        reasons.append(f"supersede_refused:{len(summary['supersede_refused'])}")
    if summary.get("supersede_skipped"):
        # 코드 판정과 DB 함수 재확인이 어긋났다(166) — 조건 중 하나가 표류했다는 뜻이라 막는다.
        reasons.append(f"supersede_skipped:{len(summary['supersede_skipped'])}")
    return reasons


# ---------------------------------------------------------------------------
# 따라잡기 — raw_signal_versions 로 본문이 바뀐 행을 찾는다
# ---------------------------------------------------------------------------

def fetch_changed_pairs(base_url: str, service_key: str, *, since: str = "",
                        changed_by_like: str = "", source: str = SOURCE_FDA_WL,
                        doc_ids: list[str] | None = None, raw_ids: list[str] | None = None,
                        ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """기간·도구로 고른 옛 판 중 raw_signal 마다 **가장 이른 판**(= 바뀌기 전) ↔ 지금 정본."""
    import findings_supabase_backfill as fsb

    params: dict[str, str] = {}
    if since:
        params["valid_to"] = f"gte.{since}"
    if changed_by_like:
        params["changed_by"] = f"like.{changed_by_like}"
    if raw_ids is not None:
        params["raw_signal_id"] = "in.(" + ",".join(raw_ids) + ")"
    versions = fsb._fetch_all_pages(base_url, service_key, "raw_signal_versions",
                                    select="raw_signal_id,version_no,raw_json,row_json,changed_by",
                                    page_size=_PAGE_SIZE, order="raw_signal_id.asc,version_no.asc",
                                    extra_params=params)
    oldest: dict[str, dict[str, Any]] = {}
    for v in versions:
        rid = str(v.get("raw_signal_id") or "")
        if rid and v.get("raw_json") and rid not in oldest:
            oldest[rid] = v
    ids = sorted(oldest)
    rows: list[dict[str, Any]] = []
    for start in range(0, len(ids), _FETCH_CHUNK):
        chunk = ids[start:start + _FETCH_CHUNK]
        rows.extend(fsb._fetch_all_pages(base_url, service_key, "raw_signals", select="*",
                                         page_size=_PAGE_SIZE, order="raw_signal_id.asc",
                                         extra_params={"raw_signal_id": "in.(" + ",".join(chunk) + ")",
                                                       "source": f"eq.{source}"}))
    wanted = set(doc_ids or [])
    out = []
    for row in rows:
        rid = str(row.get("raw_signal_id") or "")
        if wanted and rid not in wanted and str(row.get("document_id") or "") not in wanted:
            continue
        v = oldest[rid]
        out.append((dict(row, raw_json=v.get("raw_json"), row_json=v.get("row_json") or row.get("row_json")),
                    row))
    return out


# ---------------------------------------------------------------------------
# 한 대 한 교체 점검 — 옛 행을 숨기기 **전에** 새 행에 칸이 따라왔는지 (읽기만, DB 함수는 그대로)
# ---------------------------------------------------------------------------
# [12-24] 머리말 3건(104643·136631·98283)을 새 행으로 바꿀 때 문장·국문만 봤고, 상세 설명(detail_text·_ko)·fei·
# 실사관 이름·조항 연결이 새 행에 비어 있었다(숨기기 전에 발견해 옛 값을 옮김). 같은 지적을 한 행에서 다른 행으로
# 바꿀 때마다 이 점검을 먼저 돌려 **옛 행에는 있고 새 행에는 빈 칸이 하나라도 있으면 멈춘다**.
CARRYOVER_COLUMNS = ("detail_text", "detail_text_ko", "fei", "inspector_names")
CARRYOVER_EDGE_TABLES = ("finding_clause", "finding_product")
CARRYOVER_SELECT = "finding_id,document_id," + ",".join(CARRYOVER_COLUMNS)


def _has_value(value: Any) -> bool:
    if isinstance(value, (list, dict, tuple)):
        return bool(value)
    return bool(str(value or "").strip())


def carryover_gaps(old: dict[str, Any], new: dict[str, Any], old_edges: dict[str, int],
                   new_edges: dict[str, int]) -> list[str]:
    """옛 행에는 값이 있고 새 행에는 비어 있는 칸 목록(비면 따라온 것). 연결 표는 행 수로 비교한다."""
    gaps = [c for c in CARRYOVER_COLUMNS if _has_value(old.get(c)) and not _has_value(new.get(c))]
    gaps += [f"{t}({old_edges.get(t, 0)}→{new_edges.get(t, 0)})" for t in CARRYOVER_EDGE_TABLES
             if old_edges.get(t, 0) > 0 and new_edges.get(t, 0) == 0]
    return gaps


def carryover_report(base_url: str, service_key: str, pairs: list[tuple[str, str]],
                     get_rows: Callable[..., list[dict[str, Any]] | None] | None = None
                     ) -> tuple[list[dict[str, Any]], str]:
    """(짝별 표 행, 마크다운). 조회에 실패하면 RuntimeError — 못 읽었는데 통과시키지 않는다."""
    fetch = get_rows or _default_get_rows
    ids = sorted({i for pair in pairs for i in pair})
    rows = fetch(base_url, service_key, "findings", CARRYOVER_SELECT, "finding_id", ids)
    if rows is None:
        raise RuntimeError("findings 조회 실패")
    by_id = {str(r.get("finding_id") or ""): r for r in rows}
    counts: dict[str, dict[str, int]] = {}
    for table in CARRYOVER_EDGE_TABLES:
        edge = fetch(base_url, service_key, table, "finding_id", "finding_id", ids)
        if edge is None:
            raise RuntimeError(f"{table} 조회 실패")
        for r in edge:
            fid = str(r.get("finding_id") or "")
            counts.setdefault(fid, {}).setdefault(table, 0)
            counts[fid][table] += 1
    out: list[dict[str, Any]] = []
    for old_id, new_id in pairs:
        old, new = by_id.get(old_id), by_id.get(new_id)
        if old is None or new is None:
            out.append({"old": old_id, "new": new_id, "gaps": ["행 없음"], "missing": True})
            continue
        gaps = carryover_gaps(old, new, counts.get(old_id, {}), counts.get(new_id, {}))
        out.append({"old": old_id, "new": new_id, "gaps": gaps, "missing": False,
                    "cells": {c: (_has_value(old.get(c)), _has_value(new.get(c))) for c in CARRYOVER_COLUMNS},
                    "edges": {t: (counts.get(old_id, {}).get(t, 0), counts.get(new_id, {}).get(t, 0))
                              for t in CARRYOVER_EDGE_TABLES}})
    head = ["옛 행", "새 행", *CARRYOVER_COLUMNS, *CARRYOVER_EDGE_TABLES, "판정"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in out:
        if r["missing"]:
            lines.append(f"| {r['old']} | {r['new']} |" + " — |" * (len(head) - 3) + " **행 없음 — 멈춤** |")
            continue
        cells = [f"{'있음' if o else '없음'}→{'있음' if n else '없음'}" for o, n in r["cells"].values()]
        edges = [f"{o}→{n}" for o, n in r["edges"].values()]
        verdict = "따라옴" if not r["gaps"] else "**비어 있음 — 멈춤: " + ", ".join(r["gaps"]) + "**"
        lines.append(f"| {r['old']} | {r['new']} | " + " | ".join(cells + edges) + f" | {verdict} |")
    return out, "\n".join(lines) + "\n"


def parse_finding_ids(text: str) -> list[str]:
    ids = [t for t in re.split(r"[,\s]+", text.strip()) if t]
    bad = [t for t in ids if not re.fullmatch(r"finding-[0-9a-f]{24}", t)]
    if bad:
        raise ValueError(f"finding_id 형식 오류: {bad[0]!r}")
    return sorted(set(ids))


def parse_carryover_pairs(text: str) -> list[tuple[str, str]]:
    pairs = []
    for token in re.split(r"[,\s]+", text.strip()):
        if not token:
            continue
        old, sep, new = token.partition("=")
        if not sep or not old.startswith("finding-") or not new.startswith("finding-"):
            raise ValueError(f"짝 형식 오류: {token!r} (옛=새, finding- 로 시작)")
        pairs.append((old, new))
    return pairs


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="본문이 바뀐 raw_signals 의 분류·findings 후속(따라잡기·검사).")
    p.add_argument("--apply", action="store_true", help="새 본문에만 있는 findings 를 넣는다. 기본은 dry-run.")
    p.add_argument("--since-days", type=int, default=0, help="이 기간(일) 안에 바뀐 판만. 0 = 기간 제한 없음.")
    p.add_argument("--changed-by-like", default="", help="raw_signal_versions.changed_by LIKE 패턴(예: 'backfill_wl_body_recovery:%%').")
    p.add_argument("--doc-ids", default="", help="raw_signal_id·document_id 목록(공백/쉼표).")
    p.add_argument("--supersede", action="store_true",
                   help="옛 본문에만 남은 공개 행의 숨김 후보와 빠진 문장·칸을 잰다(쓰지 않는다).")
    p.add_argument("--supersede-ids", default="", metavar="finding-…",
                   help="이 명단만 '대체됨'으로 숨긴다(166, 사람이 정한 것). 그 문서만 본다. --apply 가 없으면 미리보기.")
    p.add_argument("--carryover-check", default="", metavar="옛=새[,옛=새…]",
                   help="옛 행을 숨기기 전 점검(읽기만) — 상세 설명·fei·실사관 이름·조항·제품 연결이 새 행에 있나. 비면 exit 1.")
    p.add_argument("--check", action="store_true", help="할 일이 남으면 exit 1(분류 어긋남·넣을 findings).")
    p.add_argument("--report-path", default="raw_body_followup_report.json")
    p.add_argument("--plan-path", default="", help="restore 계획 JSON 경로(항목이 있을 때만 쓴다).")
    p.add_argument("--supabase-url", default="")
    p.add_argument("--service-role-key", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    base, key = (normalize_supabase_url(creds[0]), creds[1]) if creds else (None, "")
    if not base or not key:
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 필요", file=sys.stderr)
        return 2
    if args.carryover_check:
        try:
            report, md = carryover_report(base, key, parse_carryover_pairs(args.carryover_check))
        except (RuntimeError, ValueError) as exc:
            print(f"점검 실패: {exc}", file=sys.stderr)
            return 2
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(md)
        return 1 if any(r["gaps"] for r in report) else 0
    since = ""
    if args.since_days > 0:
        since = (datetime.now(timezone.utc) - timedelta(days=args.since_days)).isoformat()
    doc_ids = [x for x in args.doc_ids.replace(",", " ").split() if x]
    try:
        hide_ids = parse_finding_ids(args.supersede_ids)
        raw_ids = None
        if hide_ids:
            found = _default_get_rows(base, key, "findings", "finding_id,raw_signal_id", "finding_id", hide_ids)
            if not found:
                raise RuntimeError("명단의 지적을 찾지 못함")
            raw_ids = sorted({str(r["raw_signal_id"]) for r in found})
        pairs = fetch_changed_pairs(base, key, since=since, changed_by_like=args.changed_by_like,
                                    doc_ids=doc_ids, raw_ids=raw_ids)
    except (RuntimeError, ValueError) as exc:
        print(f"조회 실패: {type(exc).__name__}", file=sys.stderr)
        return 2
    import raw_versioning as rv
    summary, plan = followup(base, key, pairs, dry_run=not args.apply,
                             supersede=args.supersede or bool(hide_ids), supersede_ids=hide_ids,
                             changed_by=rv.run_label("raw_body_followup"), hold_rule_made=args.since_days > 0)
    summary["selected"] = len(pairs)
    reasons = unresolved(summary)
    summary["unresolved"] = reasons
    Path(args.report_path).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.plan_path and plan["items"]:
        Path(args.plan_path).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    brief = {k: summary[k] for k in ("dry_run", "selected", "rows", "row_json_stale", "row_json_unsupported",
                                     "tier_transitions", "relevance_transitions", "findings",
                                     "inserted", "pending_insert", "supersede_due", "superseded",
                                     "supersede_waiting", "supersede_uncovered", "supersede_unavailable", "supersede_refused",
                                     "rule_made_held", "hand_worded_held",
                                     "write_errors", "unresolved")}
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(brief, ensure_ascii=False))
    if summary["write_errors"] or summary["supersede_refused"] or (args.check and reasons):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
