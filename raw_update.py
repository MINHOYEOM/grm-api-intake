#!/usr/bin/env python3
"""[원문 갱신 규칙 R4 2026-11-12] 매일 수집에서 원문이 고쳐졌는지 감지하고, 규칙대로 반영한다.

설계안 `GRM_원문갱신규칙_설계안_2026-11-12.md` 2절·4-1절. R0(raw_drift.py)이 "보고만" 하던 비교를
실제 갱신으로 잇는다.

대상: 수집기가 "이미 있음"으로 건너뛴 항목(heal_candidates) — 원천이 오늘 준 판을 메모리에 들고 있다.

판정(문서 하나):
  1) 오늘 판을 정본 위에 **얹는다**(merge): 오늘 판에서 값이 비지 않은 칸만 덮는다. 기보유 문서는 PDF·OCR·
     보강을 건너뛰어 덜 채운 판이 오므로, 오늘 비어 있는 칸이 좋은 값을 지우지 못하게 한다.
  2) 소스별 **본문 칸**(CONTENT_FIELDS)만 정규화해 지문(content_sha256)을 비교한다. 같으면 아무것도 안 쓴다
     — 수집 시각·보강 표식처럼 매일 흔들리는 칸으로는 판이 쌓이지 않는다.
  3) 오늘 판 본문 칸이 모두 비었으면 `no_body_today`(비교 불가 — 나빠짐이 아니다).
  4) "나빠짐"이면 갱신하지 않고 `rejected_worse` 로만 센다(설계안 2-2):
       본문 길이 합이 90% 미만 · 목록(관찰·위반·지적) 원소 수 감소 · 실패 표식 새로 생김 · 끝이 '…' 로 잘린
       관찰이 새로 생김.
  4-1) [2026-12-25] 483 은 전문이 그대로인데 관찰만 달라지면(추출기가 바뀐 것) 관찰을 옛 판으로 두고 새 지적도 넣지
     않는다. 문서 번호와 앞뒤 관찰 수를 로그·요약(`observations_held`)에 남긴다.
  4-2) [2026-12-28] 식약처 실사는 이미 저장된 문서의 지적 표를 바꾸지 않고 새 지적도 넣지 않는다(글이 달라졌어도).
     넣지 않은 지적은 `stored_doc_held` 에 센다. 채우는 일은 사람이 미리보기를 보고 따로 한다.
  5) 그 밖이면 raw_signal_apply_version(148) 으로 바꾼다(change_kind=source_update, 옛 판 보관).
     row_json·제목·업체 등 열 값은 그대로 둔다(오늘 판이 덜 채운 판일 수 있다). 단 [2026-11-24] 본문이 바뀐
     행은 row_json 의 **분류 칸**(관련도·tier·제품군)만 새 본문으로 다시 낸다 — `raw_body_followup.
     reclassified_row_json`(일일 수집과 같은 build 함수). 재구성 함수가 없는 소스는 종전대로 그대로.
     MFDS 실사 문서는 실사자 표를 새 지문으로 다시 맞춘다.

지적사항(findings) — 4-1절: 지우고 다시 넣지 않는다. [2026-11-24] 아래 짝짓기와 새 본문에만 있는 글 넣기는
`raw_body_followup.followup`(본문을 바꾸는 모든 길의 공용 함수)이 한다. 옛 판·새 판을 같은 추출기로 뽑아 **같은 ordinal** 끼리
짝짓는다. 본문만 바뀐 짝(새 본문이 옛 본문으로 시작하거나 첫 줄=표제가 같음)은 WL 복원과 **같은 형식**의
restore 계획(grm-wl-truncation-restore-plan/v1)에 싣는다 → 번역 세션이 `findings_translate.py
--export-restore` 로 영문·국문을 한 PATCH 로 교체한다(옛 본문 md5 대조, finding_id 유지).
짝이 모호하거나, 새 블록에만 있거나, 옛 블록에만 있는 것은 **쓰지 않고** 사람 검토 목록에 센다.

저장 단계에서 자르지 않는다: 원문은 받은 그대로 정규화만 해서 넣는다. 보고에는 값 대신 칸 이름·길이만 싣는다.
실패는 수집을 막지 않는다(부가 장치). 끄려면 RAW_UPDATE_APPLY=false(측정 R0 은 그대로 돈다).
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

import requests

import findings_extractors as fe
import findings_store
import grm_findings as gf
import mfds_inspection_attendees_store as mas
import raw_body_followup as rbf
import raw_versioning as rv
from grm_common import (
    SOURCE_BRAVE, SOURCE_ECA, SOURCE_EMA, SOURCE_EPR, SOURCE_EU_GMP_NCR, SOURCE_FDA_483, SOURCE_FDA_IMPORT_ALERT,
    SOURCE_FDA_WL, SOURCE_FR, SOURCE_HANDOFF, SOURCE_HC, SOURCE_ICH, SOURCE_ISPE, SOURCE_MFDS,
    SOURCE_MHRA, SOURCE_MHRA_GMP_NCR, SOURCE_PICS, SOURCE_RAPS, SOURCE_RECALL, SOURCE_WHO, log,
)
from collect_mfds_gmp_inspection import keep_stored_wording
from wl_body_text import POSITION_KEYS, main_body

SOURCE_HC_INSPECTION = "Health Canada Inspection"

# 소스별 본문 칸(설계안 2-1 초안 + 11-12 운영 DB 키 실측). 여기 없는 칸은 비교하지 않는다.
# 모든 소스를 빠짐없이 둔다 — 새 소스를 더하면 tests/test_raw_update.py 가 여기 정의를 요구한다.
_NEWS = ("title", "description", "article_excerpt", "link", "pubDate")
CONTENT_FIELDS: dict[str, tuple[str, ...]] = {
    SOURCE_FDA_483: ("fda_483_observations", "fda483_body_full", "fda483_excerpt", "firm",
                     "fei_number", "record_date", "publish_date"),
    SOURCE_FDA_WL: ("wl_body_full", "wl_body_excerpt", "wl_violations", "subject", "firm",
                    "letter_date", "posted_date", "issuing_office"),
    SOURCE_MFDS: ("attachment_text", "gmp_deficiencies", "admin_body_full", "description",
                  "EXPOSE_CONT", "RTRVL_RESN", "ADM_DISPS_NAME", "inspection_start",
                  "inspection_end", "manufacturer", "ENTP_NAME", "ITEM_NAME", "PRDUCT", "title"),
    SOURCE_FDA_IMPORT_ALERT: ("alert_no", "alert_name", "import_alert_charge", "firm", "country",
                              "listed_on", "sites", "product_scope", "listing_notes"),
    SOURCE_HC_INSPECTION: ("hc_inspection_observations", "observation_count", "rating",
                           "ratingDesc", "measure_taken_list", "ins_outcome_list",
                           "establishment_name", "inspection_start_date"),
    SOURCE_EU_GMP_NCR: ("ncr_nature", "ncr_action", "ncr_additional", "ncr_operations",
                        "site_name", "site_address", "product_scope", "inspection_end_date",
                        "issue_date"),
    SOURCE_MHRA_GMP_NCR: ("ncr_nature", "ncr_action", "ncr_additional", "ncr_operations",
                          "site_name", "site_address", "product_scope", "inspection_end_date",
                          "issue_date"),
    SOURCE_WHO: ("whopir_report", "whopir_excerpt", "title", "inspection_dates", "pdf_url",
                 "pubDate"),
    SOURCE_FR: ("title", "abstract", "excerpts", "html_url", "publication_date", "type"),
    SOURCE_RECALL: ("reason_for_recall", "product_description", "classification", "status",
                    "recalling_firm", "code_info", "distribution_pattern", "product_quantity",
                    "recall_initiation_date", "report_date"),
    SOURCE_HC: ("Title", "Issue", "What you should do", "Product", "Category", "Recall class",
                "company", "first_published", "Last updated"),
    SOURCE_MHRA: ("title", "summary", "mhra_alert_body", "link", "published"),
    SOURCE_EMA: _NEWS,
    SOURCE_ECA: ("title", "description", "eca_article_excerpt", "link", "pubDate"),
    SOURCE_ISPE: _NEWS,
    SOURCE_PICS: _NEWS,
    SOURCE_RAPS: _NEWS,
    SOURCE_EPR: _NEWS,
    SOURCE_ICH: ("section_title", "public_page", "source_page", "page_slug", "detection"),
    SOURCE_BRAVE: ("brave_title", "brave_description", "brave_url"),
    SOURCE_HANDOFF: ("title", "description", "body"),
}

# 목록 칸: 원소 수가 줄면 나빠짐.
LIST_FIELDS = ("fda_483_observations", "wl_violations", "gmp_deficiencies",
               "hc_inspection_observations", "measure_taken_list", "excerpts")
# 실패·가림 표식 칸: 옛 판에 없던 값이 새로 생기면 나빠짐.
OBSERVATIONS_KEY = "fda_483_observations"
MARKER_FIELDS = ("fda483_text_status", "wl_body_status", "attachment_parse_error")
_SHRINK_RATIO = 0.9
ELLIPSIS_ENDINGS = ("…", "...")

RESTORE_PLAN_SCHEMA_VERSION = "grm-wl-truncation-restore-plan/v1"   # 번역 경로가 그대로 받는 형식
_FETCH_CHUNK = 40
_TIMEOUT_S = 20
MAX_APPLY_DEFAULT = 50
HOLD_REASONS = {"same_body": "전문은 그대로", "body_changed": "전문도 달라짐 — 원문 확인 필요",
                "no_stored_body": "저장된 전문이 없어 견줄 수 없음"}


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _normalize(value: Any) -> Any:
    """앞뒤 공백·줄바꿈만 통일한다. 대소문자·구두점은 바꾸지 않는다(실제 정정일 수 있다)."""
    if isinstance(value, str):
        return value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    return value


def content_fields(source: str, raw: dict[str, Any]) -> dict[str, Any]:
    fields = CONTENT_FIELDS.get(source)
    if fields is None:
        return {}
    return {k: _normalize(raw.get(k)) for k in fields if not _empty(raw.get(k))}


def content_sha256(source: str, raw: dict[str, Any]) -> str:
    return hashlib.sha256(gf.canonical_json(content_fields(source, raw)).encode("utf-8")).hexdigest()


def merge_today(stored: dict[str, Any], today: dict[str, Any]) -> dict[str, Any]:
    """정본 위에 오늘 판의 비지 않은 칸만 얹는다."""
    merged = dict(stored)
    for k, v in today.items():
        if not _empty(v):
            merged[k] = v
    if today.get("wl_body_full"):
        for k in POSITION_KEYS:               # 위치는 본문과 한 쌍 — 옛 위치를 새 본문에 붙여 두지 않는다
            if k not in today:
                merged.pop(k, None)
    return merged


ADMIN_CODE_LABEL = "품목기준코드: "


def keep_admin_item_code(stored: dict[str, Any], today: dict[str, Any]) -> dict[str, Any]:
    """[2026-12-30] 식약처가 품목코드를 보내지 않은 날, 저장된 처분 본문의 코드 줄을 지우지 않는다.

    `ITEM_SEQ`·`ITEM_NAME` 칸은 merge_today 가 지키지만 `admin_body_full` 은 오늘 받은 칸으로 새로 조립한 글이라 코드
    줄이 빠진 채 들어온다. 저장된 본문에 있던 줄만 되돌린다(코드가 오늘 왔으면 오늘 값 그대로)."""
    body = today.get("admin_body_full")
    if _empty(body) or not _empty(_normalize(today.get("ITEM_SEQ"))):
        return today
    kept = [ln for ln in str(stored.get("admin_body_full") or "").splitlines() if ln.startswith(ADMIN_CODE_LABEL)]
    if not kept or ADMIN_CODE_LABEL in str(body):
        return today
    return {**today, "admin_body_full": f"{body}\n{kept[-1]}"}


def hold_lead_backfill(source: str, stored: dict[str, Any], today: dict[str, Any]) -> dict[str, Any]:
    """[2026-12-23] FDA 가 고친 것이 아니라 **우리 추출기가 머리말을 더 담게 된 것**뿐이면 본문은 옛 판으로 본다.

    저장본은 판정 구간부터 담겨 있고(위치 칸 없음) 오늘 판의 판정 구간이 그와 같으면 바뀐 것은 머리말뿐이다.
    저장분의 머리말 채우기는 `backfill_wl_body_recovery.py --doc-ids` 로만 한다(대표 승인 사항 — 매일 수집이 앞질러
    쓰지 않는다). 판정 구간까지 달라졌으면 실제 정정이므로 머리말과 함께 그대로 갱신한다."""
    if (source != SOURCE_FDA_WL or any(k in stored for k in POSITION_KEYS)
            or not any(k in today for k in POSITION_KEYS)):
        return today
    if _normalize(main_body(today)) != _normalize(str(stored.get("wl_body_full") or "")):
        return today
    return {k: v for k, v in today.items() if k not in ("wl_body_full", *POSITION_KEYS)}


def hold_reparsed_gmp_table(source: str, stored: dict[str, Any], today: dict[str, Any]
                            ) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """[2026-12-28] 저장된 식약처 실사의 지적 표는 매일 수집이 바꾸지 않는다.

    결과서는 한 번 올라오면 거의 고쳐지지 않는다. 표만 달라졌다면 우리 수집기가 표를 더 잘 읽게 된 것이다. 그대로 갱신하면 한
    줄로 뭉친 옛 글이 공개된 채 새 줄이 나란히 들어가고, 관심 업체 알림까지 나간다. 글이 달라졌으면 글은 새로 저장하되 표는 두고
    알린다."""
    key = "gmp_deficiencies"
    if source != SOURCE_MFDS or _empty(today.get(key)):
        return today, None
    old, new = _normalize(stored.get(key)) or [], _normalize(today[key])
    if gf.canonical_json(old) == gf.canonical_json(new):
        return today, None
    body = _normalize(stored.get("attachment_text") or "")
    reason = ("no_stored_body" if not body
              else "same_body" if body == _normalize(today.get("attachment_text") or "") else "body_changed")
    return ({k: v for k, v in today.items() if k not in (key, "gmp_deficiency_table_status")},
            {"observations": [len(old), len(new)], "reason": reason})


def hold_reparsed_483(source: str, stored: dict[str, Any], today: dict[str, Any]
                      ) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """[2026-12-25] 저장된 483 의 전문은 그대로인데 관찰만 달라졌으면 FDA 가 고친 것이 아니라 **우리 추출기가
    바뀐 것**이다 — 관찰은 옛 판으로 두고 (관찰을 뺀 오늘 판, 보류 기록)을 돌려준다.

    저장분의 관찰을 고치는 일은 대표 승인을 받아 입력 파일로만 한다(매일 수집이 앞질러 쓰지 않는다). 저장된 전문이
    없으면 바뀌었는지 견줄 수 없으므로 역시 관찰은 둔다. 전문이 바뀐 문서는 실제 정정일 수 있어 종전 규칙 그대로다."""
    if source != SOURCE_FDA_483 or _empty(today.get(OBSERVATIONS_KEY)):
        return today, None
    old, new = _normalize(stored.get(OBSERVATIONS_KEY)) or [], _normalize(today[OBSERVATIONS_KEY])
    if gf.canonical_json(old) == gf.canonical_json(new):
        return today, None
    old_body = _normalize(stored.get("fda483_body_full") or "")
    new_body = _normalize(today.get("fda483_body_full") or "")
    if old_body and new_body and old_body != new_body:
        return today, None
    hold = {"observations": [len(old), len(new)], "reason": "same_body" if old_body else "no_stored_body"}
    return {k: v for k, v in today.items() if k != OBSERVATIONS_KEY}, hold


def _body_len(fields: dict[str, Any]) -> int:
    return len(gf.canonical_json(fields)) if fields else 0


def _truncated_items(value: Any) -> int:
    if not isinstance(value, list):
        return 0
    n = 0
    for o in value:
        text = o if isinstance(o, str) else (
            " ".join(str(o.get(k) or "") for k in ("deficiency", "detail", "text"))
            if isinstance(o, dict) else "")
        if text.rstrip().endswith(ELLIPSIS_ENDINGS):
            n += 1
    return n


def worse_reasons(source: str, old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """새 판이 옛 판보다 나빠진 이유(비면 나빠지지 않음). 설계안 2-2."""
    reasons = []
    of, nf = content_fields(source, old), content_fields(source, new)
    if not nf:
        reasons.append("empty_body")
    elif _body_len(nf) < _body_len(of) * _SHRINK_RATIO:
        reasons.append("body_shrunk")
    for k in LIST_FIELDS:
        if isinstance(old.get(k), list) and len(new.get(k) or []) < len(old.get(k) or []):
            reasons.append(f"list_shrunk:{k}")
        if _truncated_items(new.get(k)) > _truncated_items(old.get(k)):
            reasons.append(f"truncated:{k}")
    for k in MARKER_FIELDS:
        if _empty(old.get(k)) and not _empty(new.get(k)):
            reasons.append(f"marker:{k}")
    return reasons


def decide(source: str, stored: dict[str, Any], today: dict[str, Any]) -> dict[str, Any]:
    """문서 하나의 판정(순수). kind: same|no_body_today|rejected_worse|update|unknown_source.

    고칠 판정(update)인데 483 관찰(식약처 실사는 지적 표)만 우리 쪽에서 달라진 것이면 관찰을 옛 판으로 두고 다시 판정하고
    `observations_held` 를 붙인다(hold_reparsed_483·hold_reparsed_gmp_table). 나머지 판정은 어차피 쓰지 않는다."""
    d = _decide(source, stored, today)
    if d["kind"] != "update":
        return d
    kept, hold = (hold_reparsed_gmp_table if source == SOURCE_MFDS else hold_reparsed_483)(source, stored, today)
    return d if hold is None else {**_decide(source, stored, kept), "observations_held": hold}


def _decide(source: str, stored: dict[str, Any], today: dict[str, Any]) -> dict[str, Any]:
    if source not in CONTENT_FIELDS:
        return {"kind": "unknown_source"}
    if not content_fields(source, today):
        return {"kind": "no_body_today"}
    today = hold_lead_backfill(source, stored, today)
    if source == SOURCE_MFDS:
        today = keep_admin_item_code(stored, today)
    if source == SOURCE_MFDS and today.get("gmp_deficiencies"):
        # 빈칸만 다른 줄은 저장된 글 그대로 — 우리 쪽 빈칸 처리가 바뀐 것이지 원문이 고쳐진 게 아니다.
        today = {**today, "gmp_deficiencies": keep_stored_wording(
            stored.get("gmp_deficiencies"), today["gmp_deficiencies"])}
    merged = merge_today(stored, today)
    old_sha, new_sha = content_sha256(source, stored), content_sha256(source, merged)
    if old_sha == new_sha:
        return {"kind": "same"}
    reasons = worse_reasons(source, stored, merged)
    of, nf = content_fields(source, stored), content_fields(source, merged)
    changed = sorted(k for k in set(of) | set(nf) if gf.canonical_json(of.get(k)) != gf.canonical_json(nf.get(k)))
    summary = {"changed_fields": changed, "body_len_old": _body_len(of), "body_len_new": _body_len(nf),
               "old_content_sha256": old_sha}
    for k in LIST_FIELDS:
        if isinstance(stored.get(k), list) or isinstance(merged.get(k), list):
            summary[f"{k}_count"] = [len(stored.get(k) or []), len(merged.get(k) or [])]
    if reasons:
        return {"kind": "rejected_worse", "reasons": reasons, "diff_summary": summary}
    return {"kind": "update", "merged": merged, "content_sha256": new_sha, "diff_summary": summary}


# ---------------------------------------------------------------------------
# 지적사항 짝짓기(순수)
# ---------------------------------------------------------------------------

def _head(text: str) -> str:
    return text.strip().split("\n", 1)[0].strip()


def _strip_ellipsis(text: str) -> str:
    t = text.rstrip()
    for e in ELLIPSIS_ENDINGS:
        if t.endswith(e):
            return t[:-len(e)].rstrip()
    return t


def pair_findings(old_extracted: list[dict[str, Any]], new_extracted: list[dict[str, Any]],
                  live: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """같은 ordinal(추출 순서) 끼리 짝짓는다. live = DB 에 있는 finding_id → 행.

    반환: restore(본문만 바뀐 짝, 계획 항목) · same · ambiguous(+ambiguous_ids) · new_only · old_only · not_live 건수.
    """
    out: dict[str, Any] = {"restore": [], "same": 0, "ambiguous": 0, "ambiguous_ids": [], "new_only": 0,
                           "old_only": 0, "not_live": 0}
    targets: Counter[str] = Counter()
    proposals = []
    for i, old in enumerate(old_extracted):
        fid = str(old.get("finding_id") or "")
        row = live.get(fid)
        if row is None:
            out["not_live"] += 1          # 범위 밖·숨김 등으로 DB 에 없는 블록 — 건드리지 않는다
            continue
        if i >= len(new_extracted):
            out["old_only"] += 1
            continue
        old_text = str(row.get("finding_text") or "")
        new_text = str(new_extracted[i].get("finding_text") or "")
        if old_text == new_text:
            out["same"] += 1
            continue
        prefix = _strip_ellipsis(old_text)
        if (prefix and new_text.startswith(prefix)) or (_head(old_text) and _head(old_text) == _head(new_text)):
            proposals.append((row, i, old_text, new_text))
            targets[new_text] += 1
        else:
            out["ambiguous"] += 1
            out["ambiguous_ids"].append(fid)
    for row, _i, old_text, new_text in proposals:
        if targets[new_text] > 1:
            out["ambiguous"] += 1
            out["ambiguous_ids"].append(str(row.get("finding_id") or ""))
            continue
        out["restore"].append({
            "finding_id": str(row.get("finding_id") or ""),
            "raw_signal_id": str(row.get("raw_signal_id") or ""),
            "published_date": str(row.get("published_date") or ""),
            "finding_text_old_md5": hashlib.md5(old_text.encode("utf-8")).hexdigest(),
            "finding_text": new_text,
            "old_chars": len(old_text),
            "new_chars": len(new_text),
            "legacy_match": False,
        })
    out["new_only"] = max(0, len(new_extracted) - len(old_extracted))
    return out


# 앞에 문장이 붙은 짝의 최소 겹침 — 짧은 글이 다른 글의 끝과 우연히 같은 경우를 막는다.
PREPENDED_MIN_CHARS = 200
PAIRING_PREPENDED = "prepended"


def pair_prepended(live_rows: list[dict[str, Any]], new_extracted: list[dict[str, Any]],
                   taken_ids: set[str], taken_texts: set[str]) -> list[dict[str, Any]]:
    """[2026-12-23] 새 글이 라이브 글로 **끝나는**(앞에만 문장이 붙은) 짝 → restore 항목.

    왜 라이브 행과 직접 맺나: 경고서한 80행은 저장 본문보다 **더 옛** 본문에서 뽑힌 글('violation of section
    301(a) …')로 공개 중이라, 저장 본문을 다시 뽑아도 finding_id 가 맞지 않는다(`pair_findings` 는 not_live 로 센다).
    글자 단위로 끝이 같고 짝이 양쪽 모두 하나뿐일 때만 맺는다. 숨긴 행(대체됨·범위 밖)과 반려 행은 맺지 않는다 —
    맺으면 새 글이 숨긴 행 안으로 들어가 공개되지 않는다."""
    news = [str(f.get("finding_text") or "") for f in new_extracted]
    news = [t for t in dict.fromkeys(news) if t and t not in taken_texts]
    hits: list[tuple[dict[str, Any], str]] = []
    per_new: Counter[str] = Counter()        # 짝이 여럿이라 빠지는 행도 새 글의 후보로 센다
    for row in live_rows:
        old = str(row.get("finding_text") or "")
        if (str(row.get("finding_id") or "") in taken_ids or len(old) < PREPENDED_MIN_CHARS
                or str(row.get("scope_status") or "ok") != "ok"
                or str(row.get("review_status") or "") == "rejected"):
            continue
        mine = [t for t in news if len(t) > len(old) and t.endswith(old)]
        per_new.update(mine)
        if len(mine) == 1:
            hits.append((row, mine[0]))
    return [{
        "finding_id": str(row.get("finding_id") or ""),
        "raw_signal_id": str(row.get("raw_signal_id") or ""),
        "published_date": str(row.get("published_date") or ""),
        "finding_text_old_md5": hashlib.md5(str(row["finding_text"]).encode("utf-8")).hexdigest(),
        "finding_text": new_text,
        "old_chars": len(str(row["finding_text"])),
        "new_chars": len(new_text),
        "legacy_match": False,
        "pairing": PAIRING_PREPENDED,
    } for row, new_text in hits if per_new[new_text] == 1]


# ---------------------------------------------------------------------------
# Supabase
# ---------------------------------------------------------------------------

def _get_rows(base_url: str, service_key: str, table: str, select: str, key: str, ids: list[str],
              *, get: Callable[..., Any]) -> list[dict[str, Any]] | None:
    base = (base_url or "").rstrip("/")
    if not base.startswith("https://"):
        return None
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    out: list[dict[str, Any]] = []
    uniq = sorted({i for i in ids if i})
    for start in range(0, len(uniq), _FETCH_CHUNK):
        chunk = uniq[start:start + _FETCH_CHUNK]
        params = {"select": select, key: "in.(" + ",".join(chunk) + ")"}
        try:
            resp = get(f"{base}/rest/v1/{table}", params=params, headers=headers, timeout=_TIMEOUT_S)
        except requests.exceptions.RequestException:
            return None
        if getattr(resp, "status_code", 500) >= 400:
            return None
        try:
            rows = resp.json()
        except ValueError:
            return None
        out.extend(r for r in (rows or []) if isinstance(r, dict))
    return out


def _json_obj(text: Any) -> dict[str, Any] | None:
    try:
        v = json.loads(text) if isinstance(text, str) else None
    except (TypeError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def apply_updates(base_url: str, service_key: str, items: Iterable[Any], *,
                  collected_at: Any = "", max_apply: int = MAX_APPLY_DEFAULT, dry_run: bool = False,
                  changed_by: str = "", get: Callable[..., Any] | None = None,
                  apply_fn: Callable[..., dict[str, Any]] | None = None,
                  sync_fn: Callable[[str, str, dict[str, Any]], None] | None = None,
                  extract: Callable[[dict[str, Any]], list[dict[str, Any]]] | None = None,
                  append_fn: Callable[..., tuple[int, int, bool, list[str]]] | None = None,
                  now: datetime | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """건너뛴 항목의 오늘 판으로 정본을 갱신한다. 반환: (요약, restore 계획)."""
    get = get or requests.get
    apply_fn = apply_fn or rv.apply_version
    sync_fn = sync_fn or mas.sync_attendees
    extract = extract or fe.findings_from_raw_signal
    changed_by = changed_by or rv.run_label("raw_update")
    summary: dict[str, Any] = {"dry_run": dry_run, "candidates": 0, "lookup_failed": 0,
                               "missing_in_db": 0, "applied": 0, "would_apply": 0, "capped": 0,
                               "conflict": 0, "errors": 0, "attendees_resynced": 0,
                               "reclassified": 0, "reclassify_errors": 0, "findings_inserted": 0,
                               "by_source": {}, "findings": Counter(), "rejected_examples": [], "observations_held": [],
                               "stored_doc_held": []}
    plan_items: list[dict[str, Any]] = []
    plan = {"schema_version": RESTORE_PLAN_SCHEMA_VERSION, "report": {}, "items": plan_items}

    today_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
    for item in items:
        raw = getattr(item, "raw_payload", None)
        if not isinstance(raw, dict) or not getattr(item, "document_id", ""):
            continue
        rid = str(findings_store.raw_signal_from_intake_item(
            item, collected_at=collected_at).get("raw_signal_id") or "")
        if rid and rid not in today_by_id:
            today_by_id[rid] = (str(item.source), raw)
    summary["candidates"] = len(today_by_id)
    if not today_by_id:
        return _finish(summary, plan, now)
    stored_rows = _get_rows(base_url, service_key, "raw_signals", "*", "raw_signal_id",
                            list(today_by_id), get=get)
    if stored_rows is None:
        summary["lookup_failed"] = 1
        log("WARN", f"원문 갱신(R4): 정본 조회 실패 — 이번 실행은 갱신 생략(후보 {len(today_by_id)}건)")
        return _finish(summary, plan, now)
    stored_by_id = {str(r.get("raw_signal_id")): r for r in stored_rows}

    per: dict[str, Counter[str]] = defaultdict(Counter)
    updates: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for rid, (source, today) in sorted(today_by_id.items()):
        row = stored_by_id.get(rid)
        stored = _json_obj((row or {}).get("raw_json"))
        if row is None or stored is None:
            summary["missing_in_db"] += 1
            continue
        d = decide(source, stored, today)
        per[source][d["kind"]] += 1
        if hold := d.get("observations_held"):
            doc = str(row.get("document_id") or "")
            per[source]["observations_held"] += 1
            summary["observations_held"].append({"document_id": doc, **hold})
            log("WARN", f"원문 갱신(R4) 관찰 보류 {doc}: 관찰 {hold['observations'][0]}건 → 오늘 {hold['observations'][1]}건 "
                        f"({HOLD_REASONS.get(hold['reason'], HOLD_REASONS['no_stored_body'])}) "
                        "— 저장된 관찰·지적은 고치지 않음")
        if d["kind"] == "rejected_worse":
            for reason in d["reasons"]:
                per[source][f"worse:{reason.split(':')[0]}"] += 1
            if len(summary["rejected_examples"]) < 5:
                summary["rejected_examples"].append({
                    "source": source, "document_id": str(row.get("document_id") or ""),
                    "reasons": d["reasons"], "changed_fields": d["diff_summary"]["changed_fields"][:8]})
        elif d["kind"] == "update":
            updates.append((rid, row, d))

    if len(updates) > max_apply:
        summary["capped"] = len(updates) - max_apply
        updates = updates[:max_apply]

    applied_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for rid, row, d in updates:
        text, sha = rv.canonical_raw(d["merged"])
        row_json = str(row.get("row_json") or "") or "{}"
        source = str(row.get("source") or "")
        if rbf.body_changed(source, _json_obj(row.get("raw_json")) or {}, d["merged"]):
            # [2026-11-24] 본문이 바뀌면 분류 칸을 새 본문으로 — 원문과 **같은 호출**로 바꿔야 한다
            # (DB 함수는 원문이 같으면 unchanged 라 row_json 만 나중에 고칠 길이 없다).
            try:
                new_row_json = rbf.reclassified_row_json(source, d["merged"], row_json)
            except Exception as exc:  # noqa: BLE001 — 분류 실패는 세고 종전 row_json 으로 간다
                new_row_json = None
                summary["reclassify_errors"] += 1
                log("WARN", f"원문 갱신(R4) 분류 재계산 실패 {row.get('document_id')}: {type(exc).__name__}")
            if new_row_json is not None:
                summary["reclassified"] += int(new_row_json != row_json)
                row_json = new_row_json
        if dry_run:
            summary["would_apply"] += 1
            applied_pairs.append((row, dict(row, raw_json=text, raw_sha256=sha, row_json=row_json)))
            continue
        try:
            res = apply_fn(base_url, service_key, raw_signal_id=rid,
                           expected_raw_sha256=str(row.get("raw_sha256") or ""),
                           record={"raw_json": text, "raw_sha256": sha, "row_json": row_json},
                           change_kind="source_update", changed_by=changed_by,
                           content_sha256=d["content_sha256"], diff_summary=d["diff_summary"])
        except Exception as exc:  # noqa: BLE001 — 건별 실패는 넘긴다
            res = {"status": "error", "error": type(exc).__name__}
        status = str(res.get("status") or "error")
        if status == "conflict":
            summary["conflict"] += 1
            continue
        if status not in ("applied", "unchanged"):
            summary["errors"] += 1
            continue
        summary["applied"] += 1
        new_row = dict(row, raw_json=text, raw_sha256=sha, row_json=row_json)
        if (row.get("source"), row.get("source_kind")) == (SOURCE_MFDS, "gmp-inspection"):
            try:
                sync_fn(base_url, service_key, new_row)
                summary["attendees_resynced"] += 1
            except Exception as exc:  # noqa: BLE001
                log("WARN", f"원문 갱신(R4) 실사자 재동기화 실패 {row.get('document_id')}: {type(exc).__name__}")
        applied_pairs.append((row, new_row))

    # 지적사항: 공용 후속(raw_body_followup) — 같은 추출기로 옛 판·새 판, 본문만 바뀐 짝은 restore 계획,
    # 새 본문에만 있는 글은 일일 적재와 같은 삽입 함수로 넣는다. 기존 findings 행은 쓰지 않는다.
    if applied_pairs:
        fu, fu_plan = rbf.followup(
            base_url, service_key, applied_pairs, dry_run=dry_run,
            get_rows=lambda b, k, t, sel, key, ids: _get_rows(b, k, t, sel, key, ids, get=get),
            append_fn=append_fn, extract=extract,
            hold_inserts={str(n.get("raw_signal_id") or "") for _o, n in applied_pairs
                          if (n.get("source"), n.get("source_kind")) == (SOURCE_MFDS, "gmp-inspection")})
        summary["stored_doc_held"] = fu.get("stored_doc_held") or []
        if fu.get("lookup_failed"):
            summary["findings"]["lookup_failed"] += 1
        for err in fu.get("errors") or []:
            if "extract_raised" in err:
                summary["findings"][f"extract_raised:{err.rsplit(':', 1)[-1]}"] += 1
        summary["findings"].update({k: v for k, v in (fu.get("findings") or {}).items()
                                    if v and k != "restore"})
        summary["findings_inserted"] = int(fu.get("inserted") or 0)
        summary["findings_pending_insert"] = int(fu.get("pending_insert") or 0)
        plan_items.extend(fu_plan.get("items") or [])
    summary["findings"]["restore"] = len(plan_items)
    summary["by_source"] = {s: dict(c) for s, c in sorted(per.items())}
    for s, c in summary["by_source"].items():
        log("INFO", f"원문 갱신(R4) {s}: " + " · ".join(f"{k} {v}" for k, v in sorted(c.items())))
    log("INFO", f"원문 갱신(R4){' [DRY]' if dry_run else ''}: 반영 {summary['applied'] or summary['would_apply']} · "
                f"상한 초과 {summary['capped']} · 충돌 {summary['conflict']} · 오류 {summary['errors']} · "
                f"분류 재계산 {summary['reclassified']} · 지적 restore {len(plan_items)} · 지적 넣기 "
                f"{summary['findings_inserted']} · 검토 필요 "
                f"{sum(summary['findings'].get(k, 0) for k in ('ambiguous', 'stale'))}")
    return _finish(summary, plan, now)


def _finish(summary: dict[str, Any], plan: dict[str, Any], now: datetime | None
            ) -> tuple[dict[str, Any], dict[str, Any]]:
    summary["findings"] = dict(summary["findings"])
    items = plan["items"]
    items.sort(key=lambda it: (it["published_date"], it["finding_id"]), reverse=True)
    plan["report"] = {
        "schema_version": RESTORE_PLAN_SCHEMA_VERSION,
        "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
        "origin": "raw_update_r4",
        "mapped": len(items),
        "new_chars_total": sum(it["new_chars"] for it in items),
        "old_chars_total": sum(it["old_chars"] for it in items),
    }
    return summary, plan
