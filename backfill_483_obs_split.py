#!/usr/bin/env python3
"""[483 관찰 분할 소급 2026-11-13] 앞 관찰 상세가 다음 관찰(들)을 삼킨 저장 raw 를 PDF 없이 나눈다.

근거: _ops/reports/GRM_483관찰분할결함_dry_2026-11-13.md.
옛 수집기(#1618 이전)는 `OBSERVATION 7.⏎Out-of-specification…` 처럼 표제 번호 뒤가 마침표 조각이면
앵커를 상호참조로 보고 기각해, 그 관찰 전문을 **앞 관찰 상세 끝에 합쳤다**. 수집기는 이미 고쳐졌지만
이미 저장된 raw 는 그대로라, 앞 관찰 카드 상세에 다음 관찰이 통째로 들어 있고(번역도 합쳐진 채)
삼켜진 관찰은 행이 없거나(정보 손실) 조각 표제 행으로만 남아 있다.

이 도구는 저장된 `fda_483_observations[].detail` 안에서 **현행 수집기와 같은 앵커 규칙**
(`collect_fda_483._select_observation_anchors` ①~③ + 조각 표제 구제 · `_observations_from_anchors` 의
표제 게이트)을 통과하는 `OBSERVATION N` 표지만 찾아 그 자리에서 나눈다. 원문 전문이 없어도 된다.

덧붙인 조건(저장 배열 단위 — 상세 한 칸만 보는 앵커 규칙이 모르는 것):
  · 번호가 그 상세를 가진 관찰 번호보다 커야 한다(앞 관찰이 뒤 관찰을 삼킨다).
  · 그 번호에 **정상 표제**(30자 이상 또는 영단어 3개 이상) 관찰이 배열에 없어야 한다(고아 번호).
    상호참조는 참조 대상이 정상 표제로 따로 있으므로 여기서도 한 번 더 걸러진다.
  · 상세에 남는 줄이 같은 줄 산문 낱말로 끝나면(`…endotoxins OBSERVATION 7.`) 앵커 규칙이 문장 중간
    참조로 보고 버린다 — 저장 상세는 줄바꿈이 접혀 있어 원문 줄 머리 여부를 알 수 없으므로 **나누지 않는다**
    (덜 나눈다). 그런 문서는 원문 재추출 대상으로 남긴다.

바꾸는 것: 앞 관찰 상세는 표지 앞까지로 **옮겨 낸다**. 같은 번호의 조각 표제 관찰('.'·'A.')은
  전문을 비교해 중복이면 유지하고, 잘린 사본이면 실질 본문만 상세 끝에 보강한다. 저장 직전 문서 전체
  본문 손실이 남으면 그 문서는 막는다.
바꾸지 않는 것: 표제·번호·다른 관찰·원문 전문·실사관. findings 행은 이 도구가 쓰지 않는다 —
  새 관찰 행은 추출기 재실행(finding_id = raw_signal_id + 관찰 번호 + 표제 해시)으로, 앞 관찰 행의
  detail_text·국문은 `findings_detail_export.py --mode stale` 경로로 다시 맞춘다.
기본은 dry-run.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from backfill_483_ocr_recovery import NAMED_TEXT_LOSS_MIN_CHARS, text_loss

_OBS_KEY = "fda_483_observations"
_TITLED_MIN_LEN = 30          # findings_extractors._FDA483_FRAGMENT_MAX_LEN 과 같은 문턱
_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_DUP_PROBE = 40               # 조각 관찰 상세 첫머리와 새 표제를 견줄 앞 글자 수(공백 접음)
_OBS_MARK_RE = re.compile(r"\bO\s?B\s?S\s?E\s?R\s?V\s?A\s?T\s?I\s?O\s?N\s+(\d+)\b", re.I)


def _collector():
    import collect_fda_483 as c   # 지연 import — 테스트가 모듈 함수를 바꿔 끼울 수 있게
    return c


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _is_titled(deficiency: Any) -> bool:
    """정상 표제인가 — 추출기의 조각 표제 판정(30자 미만·영단어 3개 미만)의 반대."""
    d = _norm(deficiency)
    return len(d) >= _TITLED_MIN_LEN or len(_WORD_RE.findall(d)) >= 3


def _num(value: Any) -> int | None:
    s = str(value or "").strip()
    return int(s) if s.isdigit() else None


@dataclass
class SplitPlan:
    host_index: int
    host_number: str
    cut_at: int                      # 원 상세에서 첫 표지가 시작하는 글자 위치
    moved_chars: int                 # 앞 관찰 상세에서 옮겨 나간 글자 수
    added: list[dict[str, str]] = field(default_factory=list)       # 새로 더한 관찰
    deduped: list[dict[str, str]] = field(default_factory=list)     # 조각 관찰이 이미 가진 것(더하지 않음)
    extended: list[dict[str, Any]] = field(default_factory=list)    # 잘린 조각 관찰에 실질 본문 보강


def _fragment_text(observation: dict[str, Any]) -> str:
    """조각 표제 관찰의 상세에서 조각 머리를 걷은 전문."""
    c = _collector()
    head, rest, _ = c._split_past_fragment_head(str(observation.get("detail") or ""))
    return _norm(f"{head} {rest}")


def _fragment_holder(observations: list[dict[str, Any]], number: str, heading: str,
                     excluded: set[int] | None = None) -> int | None:
    """같은 번호의 조각 표제 관찰 중 상세 첫머리(조각 머리를 걷은 뒤)가 heading 으로 시작하는 것의 위치."""
    probe = _norm(heading)[:_DUP_PROBE]
    if not probe:
        return None
    for j, o in enumerate(observations):
        if excluded and j in excluded:
            continue
        if str(o.get("number") or "").strip() != number or _is_titled(o.get("deficiency")):
            continue
        if _fragment_text(o).startswith(probe):
            return j
    return None


def _common_prefix_len(left: str, right: str) -> int:
    limit = min(len(left), len(right))
    i = 0
    while i < limit and left[i] == right[i]:
        i += 1
    return i


def _loss_raw(raw: dict[str, Any]) -> dict[str, Any]:
    """[11-13] OCR 띄어쓰기 표지는 본문이 아니라 평문 표지와 같은 양식 낱말로 센다."""
    out = dict(raw)
    observations: list[Any] = []
    for observation in raw.get(_OBS_KEY) or []:
        if not isinstance(observation, dict):
            observations.append(observation)
            continue
        item = dict(observation)
        for key in ("deficiency", "detail"):
            if key in item:
                item[key] = _OBS_MARK_RE.sub(lambda m: f"OBSERVATION {m.group(1)}", str(item[key] or ""))
        observations.append(item)
    out[_OBS_KEY] = observations
    return out


def _substantial_gap(gap: str, observations: list[dict[str, Any]]) -> bool:
    """[11-13] 다른 관찰에 없는 세 낱말 이상 실질 본문인가."""
    loss = text_loss({_OBS_KEY: [{"detail": gap}]}, {_OBS_KEY: observations})
    return loss["lost_chars"] > 0


def _append_gap(holder: dict[str, Any], holder_text: str, gap: str, *, full_prefix: bool) -> int:
    """[11-13] 잘린 단어는 붙이고, 나머지 실질 틈은 공백 하나로 잇는다."""
    addition = gap.strip()
    if not addition:
        return 0
    raw_detail = str(holder.get("detail") or "").rstrip()
    joiner = " "
    if full_prefix and gap[0].isalnum() and holder_text[-1:].isalnum():
        joiner = ""
    holder["detail"] = raw_detail + joiner + addition
    return len(joiner + addition)


def _record_extension(plan: SplitPlan, holder: dict[str, Any], holder_index: int,
                      appended_chars: int) -> None:
    number = str(holder.get("number") or "")
    for item in plan.extended:
        if item["number"] == number and item["holder_index"] == holder_index:
            item["appended_chars"] += appended_chars
            return
    plan.extended.append({"number": number, "holder_index": holder_index,
                          "appended_chars": appended_chars})


def _extend_or_dedupe(plan: SplitPlan, item: dict[str, Any], holder: dict[str, Any],
                      holder_index: int, observations: list[dict[str, Any]],
                      host_indexes: set[int], coverage: list[dict[str, Any]]) -> tuple[bool, int]:
    """[11-13] 전체 사본과 조각 사슬의 실질 틈을 보강하고 마지막 원 배열 위치를 돌려준다."""
    moved = _norm(f"{item.get('deficiency')} {item.get('detail')}")
    holder_text = (_fragment_text(holder) if holder_index >= 0
                   else _norm(f"{holder.get('deficiency')} {holder.get('detail')}"))
    common = _common_prefix_len(holder_text, moved)
    copies: list[dict[str, Any]] = [{
        "holder": holder, "holder_index": holder_index, "text": holder_text,
        "start": 0, "end": common,
    }]
    used = {holder_index} if holder_index >= 0 else set()
    cursor = common
    while cursor < len(moved):
        best: tuple[int, int, str] | None = None
        for j, candidate in enumerate(observations):
            if j in host_indexes or j in used or _is_titled(candidate.get("deficiency")):
                continue
            candidate_text = _fragment_text(candidate)
            probe = candidate_text[:_DUP_PROBE]
            if not probe:
                continue
            pos = moved.find(probe, cursor)
            if pos < 0:
                continue
            if best is None or (pos, j) < (best[0], best[1]):
                best = (pos, j, candidate_text)
        if best is None:
            break
        pos, j, candidate_text = best
        common = _common_prefix_len(candidate_text, moved[pos:])
        copies.append({
            "holder": observations[j], "holder_index": j, "text": candidate_text,
            "start": pos, "end": pos + common,
        })
        used.add(j)
        cursor = pos + common

    extended = False
    for i, copy in enumerate(copies):
        next_start = copies[i + 1]["start"] if i + 1 < len(copies) else len(moved)
        gap = moved[copy["end"]:next_start]
        if not _substantial_gap(gap, coverage):
            continue
        appended = _append_gap(copy["holder"], copy["text"], gap,
                               full_prefix=(copy["end"] - copy["start"] == len(copy["text"])))
        if appended:
            _record_extension(plan, copy["holder"], copy["holder_index"], appended)
            extended = True
    indexes = [copy["holder_index"] for copy in copies if copy["holder_index"] >= 0]
    return extended, max(indexes, default=holder_index)


def plan_host_split(observations: list[dict[str, Any]], index: int,
                    hints: dict[str, str] | None = None) -> tuple[SplitPlan | None, list[dict[str, str]]]:
    """관찰 하나(index)의 상세에서 삼켜진 관찰을 찾는다(순수 함수). (계획, 새 관찰 행) 또는 (None, [])."""
    c = _collector()
    host = observations[index]
    host_num = _num(host.get("number"))
    detail = str(host.get("detail") or "")
    if host_num is None or not _OBS_MARK_RE.search(detail):
        return None, []
    titled = {str(o.get("number") or "").strip() for o in observations if _is_titled(o.get("deficiency"))}
    header = f"OBSERVATION {host_num}\n{_norm(host.get('deficiency'))}\n"
    synth = header + detail
    selected = c._select_observation_anchors(synth, list(_OBS_MARK_RE.finditer(synth)))
    cands = [m for m in selected
             if m.start() >= len(header) and int(m.group(1)) > host_num and m.group(1) not in titled]
    if not cands:
        return None, []
    rows = c._observations_from_anchors(synth, lambda s: cands, c._header_hint_kwargs(hints),
                                        gate=c._is_publishable_deficiency, fragment_heads=True)
    # 표지마다 행이 정확히 하나씩 나와야 나눈다 — 게이트에 걸린 표지가 섞이면 그 구간 글자가
    # 어디로도 가지 않게 되므로 통째로 두고 원문 재추출 대상으로 남긴다.
    if [r["number"] for r in rows] != [m.group(1) for m in cands]:
        return None, []
    cut_at = cands[0].start() - len(header)
    plan = SplitPlan(host_index=index, host_number=str(host.get("number")), cut_at=cut_at,
                     moved_chars=len(detail) - len(detail[:cut_at].rstrip()))
    return plan, rows


def split_swallowed(observations: list[dict[str, Any]], hints: dict[str, str] | None = None
                    ) -> tuple[list[dict[str, Any]], list[SplitPlan]]:
    """저장된 관찰 배열 → (나눈 새 배열, 계획 목록). 바뀔 것이 없으면 원 배열 그대로(순수 함수)."""
    obs = [dict(o) for o in observations if isinstance(o, dict)]
    plans: list[SplitPlan] = []
    staged: list[tuple[SplitPlan, list[dict[str, str]]]] = []
    for i in range(len(obs)):
        plan, rows = plan_host_split(obs, i, hints)
        if plan is None:
            continue
        plans.append(plan)
        staged.append((plan, rows))
    if not plans:
        return list(observations), []

    # [11-13] 옮긴 글이 host 에 남은 채면 text_loss 가 덮인 본문으로 오판한다 — 전부 먼저 자른다.
    for p in plans:
        host = obs[p.host_index]
        host["detail"] = str(host.get("detail") or "")[:p.cut_at].rstrip()
    coverage = [dict(o) for o in obs]
    host_indexes = {p.host_index for p in plans}
    added_holders: dict[tuple[str, str], tuple[dict[str, Any], int]] = {}
    inserts: dict[int, list[dict[str, Any]]] = {}
    for plan, rows in staged:
        insert_after = plan.host_index
        for r in rows:
            item: dict[str, Any] = {
                "number": r["number"], "deficiency": r["deficiency"], "detail": r["detail"],
            }
            key = (r["number"], _norm(r["deficiency"])[:_DUP_PROBE])
            added_holder = added_holders.get(key)
            holder = added_holder[0] if added_holder else None
            holder_index = -1
            if added_holder:
                insert_after = added_holder[1]
            if holder is None:
                holder_index = _fragment_holder(obs, r["number"], r["deficiency"], host_indexes)
                holder = obs[holder_index] if holder_index is not None else None
            if holder is None:
                plan.added.append(item)
                inserts.setdefault(insert_after, []).append(item)
                added_holders[key] = (item, insert_after)
                continue
            extended, last_holder_index = _extend_or_dedupe(
                plan, item, holder, holder_index, obs, host_indexes, coverage,
            )
            if last_holder_index >= 0:
                insert_after = max(insert_after, last_holder_index)
            if not extended:
                plan.deduped.append({"number": r["number"], "deficiency": r["deficiency"]})
    out: list[dict[str, Any]] = []
    for i, o in enumerate(obs):
        out.append(o)
        out.extend(dict(x) for x in inserts.get(i, []))
    return out, plans


# ── 사람 확정 경계(2026-12-16 #2241·#2242) ────────────────────────────────────
# OCR 로 표지가 깨진 문서(`OBSERV.\fl.ON 7`·`54.` 번호만)는 위 앵커 규칙이 못 잡는다. 사람이 FDA 원본
# PDF 로 정한 경계를 `docs/specs/483_obs_split_manual.json` 에 적고, 그 문서만 이 경로로 나눈다.
# 경계 글(context)은 앞 관찰 상세 안에서 정확히 한 번 나와야 하고, 그 안의 표지(label)만 버린다.
# 표지 앞 꼬리표(context 머리, 예: `REPEAT OBSERVATION`)는 새 관찰 상세 맨 앞으로 옮긴다 —
# 새 관찰의 표제·상세는 수집기와 **같은 조립 함수**(`_observations_from_anchors`)가 낸다(지어내지 않는다).
# 같은 파일에 PDF 실사일을 적으면 raw 에 `inspection_date_verified` 를 남긴다
# (`grm_findings.inspection_date_from_raw` 가 record_date 보다 먼저 읽는다).

MANUAL_SPEC_PATH = Path(__file__).resolve().parent / "docs" / "specs" / "483_obs_split_manual.json"
_MANUAL_ANCHOR_RE = re.compile(r"OBSERVATION (\d+)\n")
VERIFIED_DATE_KEY = "inspection_date_verified"


class ManualSplitError(ValueError):
    """사람 확정 경계가 저장 상세와 맞지 않는다 — 그 문서는 쓰지 않는다."""


def load_manual_spec(path: Path | str | None = None) -> dict[str, dict[str, Any]]:
    """document_id → 항목. 파일이 없으면 빈 dict."""
    p = Path(path) if path else MANUAL_SPEC_PATH
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for entry in data.get("documents") or []:
        doc = str(entry.get("document_id") or "").strip()
        if not doc or doc in out:
            raise ManualSplitError(f"manual spec: document_id 비었거나 중복 — {doc!r}")
        if not str(entry.get("confirmed_by") or "").strip() or not str(entry.get("source") or "").strip():
            raise ManualSplitError(f"manual spec: {doc} confirmed_by·source 필요")
        out[doc] = entry
    return out


def split_manual(observations: list[dict[str, Any]], entry: dict[str, Any],
                 hints: dict[str, str] | None = None) -> tuple[list[dict[str, Any]], list[SplitPlan]]:
    """사람 확정 경계로 앞 관찰 상세를 나눈다(순수 함수). 이미 나뉘었으면 원 배열 그대로."""
    obs = [dict(o) for o in observations if isinstance(o, dict)]
    cuts = list(entry.get("cuts") or [])
    if not cuts:
        return list(observations), []
    numbers = [str(c.get("number") or "").strip() for c in cuts]
    present = {str(o.get("number") or "").strip() for o in obs}
    if all(n in present for n in numbers):
        return list(observations), []            # 멱등 — 이미 나뉜 판
    if any(n in present for n in numbers):
        raise ManualSplitError(f"일부 번호만 이미 있음 {sorted(present & set(numbers))}")
    host_no = str(entry.get("host_number") or "").strip()
    hosts = [i for i, o in enumerate(obs) if str(o.get("number") or "").strip() == host_no]
    if len(hosts) != 1:
        raise ManualSplitError(f"앞 관찰 {host_no} 가 {len(hosts)}개")
    index = hosts[0]
    detail = str(obs[index].get("detail") or "")
    positions: list[int] = []
    for cut in cuts:
        context, label = str(cut.get("context") or ""), str(cut.get("label") or "")
        if not context or not label or context.count(label) != 1:
            raise ManualSplitError(f"관찰 {cut.get('number')}: context 안에 label 이 정확히 한 번 있어야 함")
        if detail.count(context) != 1:
            raise ManualSplitError(f"관찰 {cut.get('number')}: 경계 글이 {detail.count(context)}번 나옴")
        positions.append(detail.index(context))
    if positions != sorted(positions):
        raise ManualSplitError("경계 순서가 상세 안 순서와 다름")
    synth, starts, carried = "", [], []
    for i, cut in enumerate(cuts):
        label_at = str(cut["context"]).index(str(cut["label"]))
        carried.append(str(cut["context"])[:label_at].strip())   # 표지 앞 꼬리표(예: REPEAT OBSERVATION)
        seg_start = positions[i] + label_at + len(str(cut["label"]))
        seg_end = positions[i + 1] if i + 1 < len(cuts) else len(detail)
        if synth:
            synth += "\n"
        starts.append(len(synth))
        synth += f"OBSERVATION {numbers[i]}\n" + detail[seg_start:seg_end].strip()
    anchors = [_MANUAL_ANCHOR_RE.match(synth, s) for s in starts]
    if any(a is None for a in anchors):
        raise ManualSplitError("앵커 조립 실패")
    c = _collector()
    rows = c._observations_from_anchors(synth, lambda s: anchors, c._header_hint_kwargs(hints),
                                        gate=c._is_publishable_deficiency, fragment_heads=True)
    if [r["number"] for r in rows] != numbers:
        raise ManualSplitError(f"관찰 행이 경계와 다름: {[r['number'] for r in rows]} != {numbers}")
    cut_at = positions[0]
    plan = SplitPlan(host_index=index, host_number=host_no, cut_at=cut_at,
                     moved_chars=len(detail) - len(detail[:cut_at].rstrip()))
    obs[index]["detail"] = detail[:cut_at].rstrip()
    added = [{"number": r["number"], "deficiency": r["deficiency"],
              "detail": (f"{carried[i]} {r['detail']}".strip() if carried[i] else r["detail"])}
             for i, r in enumerate(rows)]
    plan.added = [dict(a) for a in added]
    return obs[:index + 1] + added + obs[index + 1:], [plan]


def verified_inspection_date(entry: dict[str, Any]) -> dict[str, Any] | None:
    """manual spec 의 inspection_date → raw 에 남길 값(출처·확인자 포함). 없으면 None."""
    spec = entry.get("inspection_date")
    if not isinstance(spec, dict):
        return None
    date = str(spec.get("date") or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise ManualSplitError(f"{entry.get('document_id')}: inspection_date.date 는 YYYY-MM-DD")
    return {"date": date, "period": str(spec.get("period") or ""),
            "source": str(entry.get("source") or ""), "pdf_pages": str(spec.get("pdf_pages") or ""),
            "by": str(entry.get("confirmed_by") or ""), "at": str(entry.get("confirmed_at") or ""),
            "basis": str(entry.get("basis") or "")}


# ── 실행 층(기본 dry-run) ─────────────────────────────────────────────────────

@dataclass
class ObsSplitReport:
    dry_run: bool = True
    candidates: int = 0
    docs_changed: int = 0
    hosts_cut: int = 0
    observations_added: int = 0
    observations_deduped: int = 0
    moved_chars: int = 0
    docs_blocked: int = 0
    patched: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    blocked_text_loss: list[dict[str, Any]] = field(default_factory=list)
    docs: list[dict[str, Any]] = field(default_factory=list)
    # [12-16] 사람 확정 경계·실사일(manual spec) 문서
    manual_docs: int = 0
    inspection_dates_set: int = 0
    findings_dates_to_fix: int = 0
    findings_dates_patched: int = 0


def _hints(raw: dict[str, Any]) -> dict[str, str]:
    return {
        "establishment_type": str(raw.get("establishment_type") or ""),
        "fei_number": str(raw.get("fei_number") or ""),
        "firm_name": str(raw.get("firm") or ""),
    }


def run(rows: list[dict[str, Any]], *, dry_run: bool = True, doc_ids: set[str] | None = None,
        patch_fn: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
        manual: dict[str, dict[str, Any]] | None = None,
        findings_dates_fn: Callable[[str], list[dict[str, Any]]] | None = None,
        patch_dates_fn: Callable[[str, str], int] | None = None) -> ObsSplitReport:
    """manual: document_id → 사람 확정 경계·실사일(load_manual_spec). 그 문서는 앵커 규칙 대신 그 경계로만 나눈다.
    findings_dates_fn(raw_signal_id) → [{finding_id, inspection_date}] · patch_dates_fn(raw_signal_id, date) → 고친 행 수."""
    report = ObsSplitReport(dry_run=dry_run)
    manual = manual or {}
    for r in rows:
        rid = str(r.get("raw_signal_id") or "")
        doc = str(r.get("document_id") or "")
        if doc_ids and doc not in doc_ids and rid not in doc_ids:
            continue
        raw = r.get("raw_json")
        raw = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
        old = raw.get(_OBS_KEY)
        if not isinstance(old, list) or not old:
            continue
        report.candidates += 1
        entry = manual.get(doc)
        verified = None
        try:
            if entry is not None:
                report.manual_docs += 1
                new, plans = split_manual(old, entry, _hints(raw))
                verified = verified_inspection_date(entry)
            else:
                new, plans = split_swallowed(old, _hints(raw))
        except Exception as exc:  # noqa: BLE001 — 건별 실패는 넘긴다(멱등 재실행)
            report.failed += 1
            detail = f":{exc}" if isinstance(exc, ManualSplitError) else ""
            report.errors.append(f"{doc}: split_raised:{type(exc).__name__}{detail}")
            continue
        date_changed = bool(verified) and raw.get(VERIFIED_DATE_KEY) != verified
        if verified:
            _date_step(report, doc, rid, verified["date"], dry_run=dry_run,
                       findings_dates_fn=findings_dates_fn, patch_dates_fn=None)
        if not plans and not date_changed:
            if verified and not dry_run:
                _date_step(report, doc, rid, verified["date"], dry_run=False,
                           findings_dates_fn=None, patch_dates_fn=patch_dates_fn)
            continue
        if not plans:
            report.docs.append({"document_id": doc, "raw_signal_id": rid, "plans": [],
                                "inspection_date_verified": verified})
            if dry_run or patch_fn is None:
                report.inspection_dates_set += 1
                continue
            try:
                patch_fn(r, {**raw, VERIFIED_DATE_KEY: verified})
            except Exception as exc:  # noqa: BLE001
                report.failed += 1
                report.errors.append(f"{doc}: patch_failed:{type(exc).__name__}")
                continue
            report.patched += 1
            report.inspection_dates_set += 1
            _date_step(report, doc, rid, verified["date"], dry_run=False,
                       findings_dates_fn=None, patch_dates_fn=patch_dates_fn)
            continue
        loss = text_loss(_loss_raw(raw), _loss_raw({**raw, _OBS_KEY: new}))
        holder_cut = any(p.deduped or p.extended for p in plans)
        reason = ("threshold" if loss["lost_chars"] >= NAMED_TEXT_LOSS_MIN_CHARS
                  else "holder_cut" if holder_cut and loss["lost_chars"] > 0 else "")
        doc_report = {"document_id": doc, "raw_signal_id": rid,
                      "observations_before": len(old), "observations_after": len(new),
                      "plans": [asdict(p) for p in plans], "text_loss": loss["lost_chars"]}
        if reason:
            report.docs_blocked += 1
            report.blocked_text_loss.append({
                "document_id": doc, "raw_signal_id": rid, "lost_chars": loss["lost_chars"],
                "runs": loss["runs"], "sample": loss["sample"], "reason": reason,
            })
            report.docs.append({**doc_report, "blocked_text_loss": True})
            continue
        new_raw = {**raw, _OBS_KEY: new}
        if verified:
            new_raw[VERIFIED_DATE_KEY] = verified
            doc_report["inspection_date_verified"] = verified
            if date_changed:
                report.inspection_dates_set += 1
        report.docs_changed += 1
        report.hosts_cut += len(plans)
        report.observations_added += sum(len(p.added) for p in plans)
        report.observations_deduped += sum(len(p.deduped) for p in plans)
        report.moved_chars += sum(p.moved_chars for p in plans)
        report.docs.append(doc_report)
        if dry_run or patch_fn is None:
            continue
        try:
            patch_fn(r, new_raw)
        except Exception as exc:  # noqa: BLE001
            report.failed += 1
            report.errors.append(f"{doc}: patch_failed:{type(exc).__name__}")
            continue
        report.patched += 1
        if verified:
            _date_step(report, doc, rid, verified["date"], dry_run=False,
                       findings_dates_fn=None, patch_dates_fn=patch_dates_fn)
    return report


def _date_step(report: ObsSplitReport, doc: str, rid: str, date: str, *, dry_run: bool,
               findings_dates_fn: Callable[[str], list[dict[str, Any]]] | None,
               patch_dates_fn: Callable[[str, str], int] | None) -> None:
    """findings.inspection_date 를 사람 확정 실사일로 맞춘다. 세기(findings_dates_fn)·쓰기(patch_dates_fn) 분리.
    raw 가 먼저 바뀐 뒤에만 쓴다(호출 순서) — 이후 추출기가 새로 넣는 행도 같은 값을 낸다."""
    if findings_dates_fn is not None:
        try:
            rows = findings_dates_fn(rid)
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"{doc}: findings_dates_fetch_failed:{type(exc).__name__}")
            return
        wrong = [x for x in rows if str(x.get("inspection_date") or "") != date]
        report.findings_dates_to_fix += len(wrong)
        before = sorted({str(x.get("inspection_date") or "") for x in wrong})
        report.docs.append({"document_id": doc, "raw_signal_id": rid, "inspection_date_after": date,
                            "findings_rows": len(rows), "findings_to_fix": len(wrong),
                            "inspection_date_before": before})
    if not dry_run and patch_dates_fn is not None:
        try:
            report.findings_dates_patched += patch_dates_fn(rid, date)
        except Exception as exc:  # noqa: BLE001
            report.failed += 1
            report.errors.append(f"{doc}: findings_dates_patch_failed:{type(exc).__name__}")


def _fetch_rows(base_url: str, service_key: str) -> list[dict[str, Any]]:
    import findings_supabase_backfill as fsb
    from grm_common import SOURCE_FDA_483
    return fsb._fetch_all_pages(
        base_url, service_key, "raw_signals",
        select="raw_signal_id,document_id,raw_sha256,raw_json,row_json", page_size=500,   # row_json 유지(R3)
        order="raw_signal_id.asc",
        extra_params={"source": f"eq.{SOURCE_FDA_483}", "raw_json": "like.*OBSERVATION*"},
    )


def _fetch_manual_rows(base_url: str, service_key: str, doc_ids: list[str]) -> list[dict[str, Any]]:
    """manual spec 문서는 'OBSERVATION' 글이 없어도 가져온다(70798 처럼 `54.` 번호만 있는 문서)."""
    if not doc_ids:
        return []
    import findings_supabase_backfill as fsb
    from grm_common import SOURCE_FDA_483
    return fsb._fetch_all_pages(
        base_url, service_key, "raw_signals",
        select="raw_signal_id,document_id,raw_sha256,raw_json,row_json", page_size=50,
        order="raw_signal_id.asc",
        extra_params={"source": f"eq.{SOURCE_FDA_483}",
                      "document_id": "in.(" + ",".join(doc_ids) + ")"},
    )


def _headers(service_key: str) -> dict[str, str]:
    return {"apikey": service_key, "Authorization": f"Bearer {service_key}",
            "Content-Type": "application/json"}


def _findings_dates(base_url: str, service_key: str, raw_signal_id: str) -> list[dict[str, Any]]:
    import findings_supabase_backfill as fsb
    return fsb._fetch_all_pages(
        base_url, service_key, "findings", select="finding_id,inspection_date", page_size=500,
        order="finding_id.asc", extra_params={"raw_signal_id": f"eq.{raw_signal_id}"},
    )


def _patch_findings_dates(base_url: str, service_key: str, raw_signal_id: str, date: str) -> int:
    """그 문서 findings 중 실사일이 다른 행만 고친다(멱등). 서비스키는 오류 메시지에 싣지 않는다."""
    import requests
    resp = requests.patch(
        f"{base_url}/rest/v1/findings",
        params={"raw_signal_id": f"eq.{raw_signal_id}", "inspection_date": f"neq.{date}",
                "select": "finding_id"},
        headers={**_headers(service_key), "Prefer": "return=representation"},
        json={"inspection_date": date}, timeout=60,
    )
    if resp.status_code >= 300:
        raise RuntimeError(f"findings inspection_date PATCH HTTP {resp.status_code}")
    return len(resp.json() or [])


def _patch(base_url: str, service_key: str, row: dict[str, Any], raw: dict[str, Any]) -> None:
    """[원문 갱신 규칙 R3] raw_json PATCH 대신 raw_signal_apply_version(148) 경유 — 지문·옛 판 보관."""
    import raw_versioning as rv
    rv.replace_raw(base_url, service_key, row, raw, change_kind="reextract",
                   changed_by=rv.run_label("backfill_483_obs_split"),
                   diff_summary={"reason": "483_obs_split"})


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="앞 관찰 상세가 삼킨 483 관찰을 저장 raw 에서 나눈다(기본 dry-run).")
    p.add_argument("--apply", action="store_true", default=False, help="실제 반영(raw 판 교체). 기본 dry-run.")
    p.add_argument("--doc-ids", default="", help="선택: document_id/raw_signal_id 목록(공백·쉼표).")
    p.add_argument("--report-path", help="JSON 리포트를 이 경로에도 기록.")
    p.add_argument("--manual-spec", default=str(MANUAL_SPEC_PATH),
                   help="사람 확정 경계·실사일 파일(기본 docs/specs/483_obs_split_manual.json). 그 문서는 이 경계로만 나눈다.")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_arg_parser().parse_args(argv)
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    if creds is None:
        print("backfill_483_obs_split: Supabase 자격 증명 필요", file=sys.stderr)
        return 2
    base_url, service_key = creds
    base_url = normalize_supabase_url(base_url)
    manual = load_manual_spec(args.manual_spec)
    rows = _fetch_rows(base_url, service_key)
    have = {str(r.get("raw_signal_id") or "") for r in rows}
    rows += [r for r in _fetch_manual_rows(base_url, service_key, sorted(manual))
             if str(r.get("raw_signal_id") or "") not in have]
    ids = {x for x in re.split(r"[\s,]+", args.doc_ids or "") if x}
    report = run(rows, dry_run=not args.apply, doc_ids=ids or None,
                 patch_fn=lambda row, raw: _patch(base_url, service_key, row, raw),
                 manual=manual,
                 findings_dates_fn=lambda rid: _findings_dates(base_url, service_key, rid),
                 patch_dates_fn=lambda rid, date: _patch_findings_dates(base_url, service_key, rid, date))
    payload = json.dumps(asdict(report), ensure_ascii=False, indent=2)
    print(payload)
    if args.report_path:
        Path(args.report_path).write_text(payload + "\n", encoding="utf-8")
    return 1 if report.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
