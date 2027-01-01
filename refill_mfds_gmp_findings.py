#!/usr/bin/env python3
"""[식약처 실사 다시 채우기 2026-12-28] 수집기가 놓쳤던 지적을 이미 저장된 실사 문서에 넣는다. 기본은 미리보기(쓰기 0).

표를 더 잘 읽게 된 수집기로 결과서를 다시 읽으면 (1) 뒤쪽 쪽의 줄이 붙거나 (2) 빠졌던 첫 쪽 줄이 앞에 끼거나
(3) 뭉친 글 1건뿐이던 문서에서 표가 처음 나온다. 자리대로 번호를 매기면 공개된 지적의 번호가 바뀌므로 이 도구는

  · 이미 있는 지적은 **지적 문장이 같은 줄을 찾아 번호·국문·상태를 그대로 둔다**(숨기거나 반려한 줄도 되살리지 않는다).
    분야·중대도·띄어쓰기는 보지 않는다. 같은 문장이 둘 이상이면 근거 조항, 그다음 차례로 가르고 `same_sentence` 에 센다.
  · 빈칸만 다르면 저장된 글을 그대로 둔다.
  · 다시 읽었을 때 나오지 않는 옛 지적은 지우지도 숨기지도 않는다. 원문의 줄도 두고 `absent` 에 번호만 적는다.
  · 새 줄에만 옛 순번 다음 번호를 주고, 순번을 원문의 줄(`ordinal`)에 적어 다시 돌려도 같은 번호가 나오게 한다.
  · 쪽 경계에서 갈렸거나 빈 분야·중대도가 채워진 지적은 새로 넣지 않고 저장된 글을 둔다(`text_kept` 에 번호만 적는다).
    묶음의 `text` 에 적힌 지적(또는 `--fill-text`)만 옛 글을 새 글로 바꿀 목록에 올리고, 번역 세션이
    `findings_translate.py --export-restore` 로 원문과 국문을 함께 바꾼다(번호 유지).
  · 뭉친 글 1건은 새 줄이 모두 공개된 것을 다시 읽어 확인한 뒤에 숨긴다(지우지 않는다).

하나라도 어긋나면 그 문서는 쓰지 않고 사유를 적는다: 승인받은 묶음과 다름 · 이미 보이는 지적과 겹치는 새 줄 · 나오지 않는 옛 지적과 닮은 새 줄 · 뭉친 글에만 있는 내용이 남음 · 사람이 숨긴 뭉친 글 ·
`docs/specs` 의 나누기·되살리기 표가 맡은 문서 · 관심 업체로 등록한 회원이 있고 알림 창 안인 문서(새 지적이 메일로 나간다).
업체명·지적 글은 화면에 내지 않는다(문서 번호와 수만).

    python refill_mfds_gmp_findings.py --ids 1PoI0V7xIU6                      # 미리보기
    python refill_mfds_gmp_findings.py --ids … --files-dir 받아_둔_결과서      # 식약처에 요청하지 않고 저장해 둔 파일로
    python refill_mfds_gmp_findings.py --ids … --mode apply --expect-path 묶음.json --report-path r.json --restore-plan-path p.json   # 승인 뒤에만
    python refill_mfds_gmp_findings.py --ids … --mode rollback --expect-path 묶음.json   # 묶음에 적힌 그 문서의 줄만 되돌린다

운영에서는 `.github/workflows/grm-mfds-refill.yml` 로만 돌린다. 승인받은 묶음 = docs/specs/mfds_gmp_refill_1228.json.
끊긴 문장의 새 글은 docs/specs/mfds_gmp_refill_text_1228.json — translations/outbox/ 로 옮기면 번호를 지키며 바뀐다(순서는 어느 쪽이 먼저여도 된다).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

import backfill_mfds_masked_restore as restore
import backfill_mfds_row_split as split
import findings_extractors as fe
import grm_findings as gf
import raw_update
import recollect_mfds_gmp_attachment as recollect
import watchlist_notify_service as watchlist

REASON = "mfds_gmp_refill_1228"
ROLLBACK_REASON = "mfds_gmp_refill_1228_rollback"
MAX_LEFTOVER = 6           # 뭉친 글에서 새 줄·서식 글을 뺀 뒤 남아도 되는 글자 수(제품 유형 낱말 등)
_ORDINAL_SEARCH = 200
SIMILAR = 0.6              # 나오지 않는 옛 지적과 새 줄이 이만큼 닮으면 같은 지적을 다르게 읽은 것일 수 있다
# 뭉친 글에 섞인 결과서 서식 글(공백·기호를 뺀 모양). 각주는 지적 칸 한가운데 끼기도 해서 칸보다 먼저 뺀다.
_FOOTNOTE = re.compile("|".join((
    r"1?(?:GMP)?감시분야(?:6?개)?품질(?:경영)?시설장비제조시험실원자재포장표시(?:2?(?:지적사항은)?(?:PICS)?정의에따라중대중요기타로(?:작성|구분됨))?",
    r"2?(?:지적사항은)?(?:PICS)?정의에따라중대중요기타로(?:작성|구분됨)",
    r"3?지적사항중중대중요건은행정처분부과기타건은시정보완토록함",
    r"행정처분부과가확정되면의약품안전나라행정처분정보를통해공개됨",
    r"중대중요지적사항은보완완료후기타지적사항은이행계획(?:확인후|의)타당성이인정되는경우(?:GMP)?적합판정서를?발급함")))
_FORM = ("평가결과지적보완사항Deficiencies있음", "평가결과지적보완사항있음", "평가결과지적보완사항Deficiencies", "평가결과지적보완사항",
         "지적보완사항분류", "지적보완사항요약", "분야1구분2근거법령", "분야구분근거법령", "지적사항에대한후속조치현황등참고사항",
         "수입업체의지적보완사항을포함하고있어구분생략", "비고", "보완완료", "제조방법", "비무균", "무균", "일반제제", "추출원료",
         "내용고형제", "외용액제", "완제", "제형",
         "의약품안전관리과", "의료제품안전과", "한약정책과", "의약품관리과", "의약품품질과")
_LABELS = ("품질경영", "시설장비", "포장표시", "원자재", "시험실", "제조", "품질", "중대", "중요", "기타", "Other")
# 분야 칸에 적히는 다른 이름 — 남은 조각이 통째로 이 말일 때만 뺀다(지적 문장 안의 같은 낱말은 두고 센다).
_AREAS = frozenset(("허가관리", "문서관리", "공정관리", "시험관리", "위험관리", "보관관리", "시설관리", "시설및환경", "건물및시설",
                    "밸리데이션", "위생", "조직", "시험", "부서", "조직관리", "공급자관리", "교육관리", "일탈관리", "환경관리",
                    "기준서", "공정설비", "공정밸리데이션", "시험방법밸리데이션", "세척밸리데이션", "재가공", "안정성시험", "설비세척",
                    "불만처리", "교육및훈련", "관리", "공급업체평가", "Major", "합성원료", "연고제"))
_CITATION = re.compile(r"(?:별표의?|제|호|의|[가-하]목)+")      # 내용이 가려지고 조항만 남은 자리


def _bare(text: Any) -> str:
    """쪽 번호(- 2 -)와 공백·기호를 뺀 글."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", re.sub(r"-\s*\d{1,2}\s*-", " ", unicodedata.normalize("NFKC", str(text or ""))))


def leftover(blob: str, rows: list[dict[str, Any]]) -> str:
    """뭉친 글에 있는데 새 줄에도 서식 글에도 없는 글. 비어야 숨겨도 잃는 것이 없다.

    칸 글이 뭉친 글에서 토막 나 있으면(쪽·칸 경계) 5자 넘게 이어진 토막끼리 하나씩 지운다. 한 번 쓴 글은 다시 쓰지 않으므로
    같은 문장이 뭉친 글에 두 번, 새 줄에 한 번 있으면 한 번은 남는다.
    """
    rest = _FOOTNOTE.sub("", _bare(blob))
    broken = []
    cells = [_bare(row.get(k)) for row in rows for k in ("legal_basis", "summary", "followup")]
    for cell in sorted((c for c in cells if len(c) > 3), key=len, reverse=True):
        if cell in rest:
            rest = rest.replace(cell, "|", 1)
        else:
            broken.append(cell)
    for form in sorted(_FORM, key=len, reverse=True):
        rest = rest.replace(form, "|")
    for cell in broken:
        while True:
            m = SequenceMatcher(None, rest, cell, autojunk=False).find_longest_match(0, len(rest), 0, len(cell))
            if m.size < 5:
                break
            rest = rest[:m.a] + "|" + rest[m.a + m.size:]
            cell = cell[:m.b] + "/" + cell[m.b + m.size:]
    rest = re.sub(r"(?:%s)|\d+건?" % "|".join(_LABELS), "|", rest)
    return "|".join(p for p in rest.split("|") if len(p) > 1 and p.removeprefix("호") not in _AREAS and not _CITATION.fullmatch(p))


def _plain(value: Any) -> str:
    """빈칸·기호를 뺀 글."""
    return re.sub(r"[\W_]+", "", str(value or ""))


def _cells(text: str, row: dict[str, Any]) -> dict[str, Any]:
    """원문 줄이 없는 저장된 글을 새 줄의 칸대로 잘라 줄로 만든다(글은 한 자도 바꾸지 않는다). 새 줄에서 나중에 채워진
    분야·중대도는 비운다. 빈칸·기호 말고도 다르거나, 이어 붙여 저장된 글이 그대로 나오지 않으면 빈 것."""
    keys = ("area", "severity", "legal_basis", "summary")
    for blank in ((), ("area",), ("severity",), ("area", "severity")):
        want = {k: "" if k in blank else _plain(row.get(k)) for k in keys}
        if not want["summary"] or _plain(text) != "".join(want.values()):
            continue
        out, rest = {}, text
        for k in keys[:-1]:
            # 칸의 글자를 다 센 뒤, 새 줄의 그 칸이 끝나는 기호까지 앞 칸에 붙인다
            tail = re.search(r"[^\w\s]*$", str(row.get(k) or "").strip()).group() if want[k] else ""
            cut = re.match(r"(?:[\W_]*[^\W_]){%d}" % len(want[k]), rest).end() if want[k] else 0
            more = re.match(r"[^\w\s]{0,%d}(?=\s)" % len(tail), rest[cut:]) if tail else None
            cut += more.end() if more else 0
            out[k], rest = rest[:cut].strip(), rest[cut:]
        out["summary"] = rest.strip()
        if fe._gmp_table_text(out) == text:
            return out
    return {}


def repeats(insert: list[dict[str, Any]], rows: dict[str, dict[str, Any]], shown: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """새로 넣을 글이 같은 문서에 이미 보이는 글과 같거나 한쪽이 다른 쪽을 품는 짝(빈칸·기호를 빼고). 두 번 싣는 것을 막는 마지막 확인."""
    out = []
    for f in insert:
        whole, said = _plain(f["finding_text"]), _plain(fe._gmp_summary_text(rows.get(f["finding_text"]) or {}))
        for g in shown:
            old = _plain(g.get("finding_text"))
            if old and (whole in old or old in whole or (said and said in old)):
                out.append((f["finding_id"], g["finding_id"]))
    return out


def keep_wording(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """새 줄에서 빈칸·기호만 다른 칸을 저장된 표기로 되돌린다."""
    same = {k for k in new if isinstance(new[k], str) and isinstance(old.get(k), str) and _plain(new[k]) == _plain(old[k])}
    return {k: old[k] if k in same else v for k, v in new.items()}


def _alike(old: str, new: str) -> bool:
    a, b = _bare(old), _bare(new)
    return a in b or b in a or SequenceMatcher(None, a, b, autojunk=False).ratio() >= SIMILAR


def _repeated(rows: list[dict[str, Any]]) -> int:
    """한 문서에 같은 지적 문장이 둘 이상인 줄 수(순서로 가른 줄)."""
    said = [fe._gmp_summary_text(r) for r in rows if not masked_only(r)]
    return sum(said.count(t) > 1 for t in said)


def masked_only(row: dict[str, Any]) -> bool:
    """내용 칸이 '****' 처럼 가린 표시뿐인 줄. 넣어도 읽을 것이 없다."""
    return not re.search(r"[A-Za-z가-힣]", str(row.get("summary") or ""))


def stored_ordinal(raw_signal: dict[str, Any], row: dict[str, Any]) -> int | None:
    """저장된 지적 번호를 만든 순번. 번호는 순번과 글에서 나오므로 거꾸로 찾는다. 글을 고친 적이 있으면 None."""
    for n in range(1, _ORDINAL_SEARCH + 1):
        made = gf.finding_from_raw_signal(raw_signal, finding_text=str(row.get("finding_text") or ""), ordinal=n)
        if made["finding_id"] == row["finding_id"]:
            return n
    return None


def spec_documents() -> set[str]:
    return {e["document_id"] for e in split.load_spec() + restore.load_spec()}


def plan_document(row: dict[str, Any], new_raw: dict[str, Any], live: list[dict[str, Any]], *, today: date,
                  spec_ids: "set[str] | frozenset[str]" = frozenset(), fill: "bool | set[str]" = False,
                  watched: bool = True) -> dict[str, Any]:
    """저장된 문서·다시 읽은 원문·저장된 지적 → 할 일(순수). `why` 가 비어야 쓴다.

    raw = 순번을 적은 새 원문, insert = 넣을 지적, grown = 글만 바꿀 지적(번호 유지, `fill` 이 참이거나 그 번호가 든 집합일 때),
    text_kept = 새로 읽은 글이 다르지만 저장된 글을 둔 지적, hide = 숨길 뭉친 글.
    watched = 이 업체를 관심 업체로 등록한 회원이 있는가(모르면 참). 참일 때만 알림 창 안의 문서를 막는다.
    """
    old_raw = recollect._payload(row.get("raw_json"))
    rows = [{k: v for k, v in r.items() if k != "ordinal"} for r in new_raw.get("gmp_deficiencies") or []]
    texts = [fe._gmp_table_text(r) for r in rows]
    why: list[str] = []
    # 1) 옛 순번: 저장된 줄 + 지적 번호에서 거꾸로 찾은 순번(이쪽이 우선 — 공개된 번호가 기준이다)
    anchors: list[tuple[int, str, dict[str, Any]]] = [
        (fe.gmp_row_ordinal(r, i), fe._gmp_table_text(r), r)
        for i, r in enumerate(old_raw.get("gmp_deficiencies") or [], start=1)]
    blobs: list[dict[str, Any]] = []
    saved, waiting = {str(f.get("finding_text") or "") for f in live}, {}
    chosen = {f["finding_id"] for f in live} if fill is True else set(fill or ())
    for f in live:
        text, known = str(f.get("finding_text") or ""), None
        # 발췌에서 온 뭉친 글(근거 등급 B)은 표의 줄이 아니라 순번을 물려줄 것이 없다.
        if f.get("evidence_level") == "B" and text not in texts and not any(a[1] == text for a in anchors):
            blobs.append(f)
            continue
        n = stored_ordinal(row, f)
        known = next((i for i, a in enumerate(anchors) if a[1] == text), None)
        if known is None and n is None:         # 지적의 글만 먼저 바뀐 문서: 저장된 줄이 아직 옛 글이면 번호로 짝을 찾는다
            if any(gf.finding_from_raw_signal(row, finding_text=a[1], ordinal=a[0])["finding_id"] == f["finding_id"] for a in anchors):
                continue
        elif known is None:                     # 원문만 먼저 바뀐 문서: 글 바꾸기가 아직 남았다
            known = next((i for i, a in enumerate(anchors) if a[0] == n and a[1] not in saved and f["finding_id"] in chosen and split.is_public(f)), None)
            if known is not None:
                waiting[anchors[known][1]] = f
                continue
        if known is None and n is None:
            why.append(f"옛 순번을 찾지 못함: {f['finding_id']}")
        elif known is None:
            anchors.append((n, text, {}))
        elif n is not None:
            anchors[known] = (n, text, anchors[known][2])
    if len({a[0] for a in anchors}) != len(anchors):
        why.append("옛 순번이 겹침")
    numbered, grown, lost = fe.carry_gmp_ordinals(anchors, rows)
    # 저장된 줄이 비고 글만 있는 문서는 공개된 글 그대로 줄을 만들어 먼저 채운다. 못 만들면 멈춘다(다시 뽑을 때 새 번호가 생긴다).
    for i, j in grown:
        if not anchors[i][2]:
            anchors[i] = (*anchors[i][:2], _cells(anchors[i][1], numbered[j]))
            if not anchors[i][2]:
                why.append("저장된 글을 줄로 되살리지 못함")
    # 빈칸만 다른 칸은 저장된 표기를 쓴다 — 갈린 낱말을 붙였다고 이미 공개된 글을 바꾸지 않는다.
    for i, j in grown:
        numbered[j] = keep_wording(anchors[i][2], numbered[j])
        rows[j], texts[j] = numbered[j], fe._gmp_table_text(numbered[j])
    grown = [(i, j) for i, j in grown if anchors[i][1] != texts[j]]
    # 글이 달라져도 옛 줄을 둔다(`fill` 이면 공개된 지적만 새 글로 바꿀 목록에 올린다). 숨기거나 반려한 지적은 언제나 옛 줄이다 — 새 글을 적으면 다시 뽑을 때 새 지적으로 되살아난다.
    by_text = {str(f.get("finding_text") or ""): f for f in live} | waiting
    held = [(i, j) for i, j in grown if anchors[i][2] and anchors[i][1] in by_text
            and not (by_text[anchors[i][1]]["finding_id"] in chosen and split.is_public(by_text[anchors[i][1]]))]
    grown = [g for g in grown if g not in held]
    for i, j in held:
        numbered[j] = {**anchors[i][2], "ordinal": anchors[i][0]}
        rows[j], texts[j] = anchors[i][2], anchors[i][1]
    # 새 표에 없는 옛 줄은 순번과 함께 뒤에 남긴다 — 공개된 지적의 근거 줄이 원문에서 사라지지 않는다.
    # 지적으로 실린 적 없는 옛 줄은 남기지 않는다(남기면 다시 뽑을 때 새 지적이 된다. 옛 원문은 보관본에 있다).
    stay = [{**anchors[i][2], "ordinal": anchors[i][0]} for i in lost if anchors[i][2] and anchors[i][1] in by_text]
    raw = {**new_raw, "gmp_deficiencies": numbered + stay} if rows or stay else dict(new_raw)

    # 2) 지금 추출기로 뽑은 것과 저장된 지적을 글로 견준다
    signal = {**row, "raw_json": gf.canonical_json(raw)}
    bad_signal = gf.validate_raw_signal(signal)        # 검사에 걸리면 추출기는 조용히 0건을 낸다
    made = {f["finding_text"]: f for f in fe.findings_from_raw_signal(signal)}
    grown_items, grown_texts = [], set()
    for i, j in grown:
        f = by_text.get(anchors[i][1])
        if f is None:
            continue
        grown_texts.add(texts[j])
        if not split.is_public(f):
            why.append(f"숨긴 줄의 글이 늘어남: {f['finding_id']}")
        grown_items.append({"finding_id": f["finding_id"], "raw_signal_id": f["raw_signal_id"],
                            "published_date": str(f.get("published_date") or ""),
                            "finding_text_old_md5": split.md5(f["finding_text"]), "finding_text": texts[j],
                            "old_chars": len(f["finding_text"]), "new_chars": len(texts[j]), "legacy_match": False})
    grown_items += [{"finding_id": f["finding_id"], "raw_signal_id": f["raw_signal_id"], "published_date": str(f.get("published_date") or ""),
                     "finding_text_old_md5": split.md5(f["finding_text"]), "finding_text": t, "old_chars": len(f["finding_text"]),
                     "new_chars": len(t), "legacy_match": False} for t, f in waiting.items()]
    still = {f["finding_id"] for f in waiting.values()}
    covered = {t for t, r in zip(texts, rows) if masked_only(r)}
    insert = [f for t, f in made.items() if rows and t not in by_text and t not in grown_texts and t not in covered]
    dropped = sorted({t for t in texts if t and t not in made and t not in by_text} - covered)

    # 3) 잃는 것이 없는가
    absent = [by_text[anchors[i][1]] for i in lost if anchors[i][1] in by_text]
    alike = [f["finding_id"] for f in absent if re.search("[A-Za-z가-힣]", f["finding_text"]) and any(
        _alike(f["finding_text"], n["finding_text"]) for n in insert)]
    if alike:
        why.append(f"나오지 않는 옛 지적과 닮은 새 줄 {len(alike)}개: " + ", ".join(alike[:3]))
    hide = []
    # 뭉친 글을 대신하는 것은 새로 넣는 줄과 이미 보이는 줄뿐이다(짧아서 빠진 줄·가린 줄은 대신하지 못한다).
    seen = {f["finding_text"] for f in insert} | {t for t, f in by_text.items() if split.is_public(f)}
    standing = [r for r, t in zip(rows, texts) if t in seen]
    for f in blobs if standing else []:
        state = (f.get("scope_status"), f.get("review_status"))
        if state[0] == "ok" and state[1] != "rejected":
            hide.append(f["finding_id"])
            rest = leftover(f["finding_text"], standing)
            if len(rest.replace("|", "")) > MAX_LEFTOVER:
                why.append(f"뭉친 글에만 있는 내용 {len(rest.replace('|', ''))}자")
        elif state[0] not in ("ok", "superseded"):
            why.append(f"사람이 숨긴 뭉친 글: {f['finding_id']}({state[0]})")
    twice = repeats(insert, dict(zip(texts, rows)), [f for f in live if split.is_public(f) and f["finding_id"] not in hide])
    if twice:
        why.append(f"이미 보이는 지적과 겹치는 새 줄 {len(twice)}개: " + ", ".join(f"{a}={b}" for a, b in twice[:3]))
    if str(row.get("document_id")) in spec_ids:
        why.append("나누기·되살리기 표가 맡은 문서")
    if insert:
        why += split.window_reasons(row, today) if watched else []
        why += sorted({e for f in insert for e in gf.validate_finding(f)})
        if {f["finding_id"] for f in insert} & {f["finding_id"] for f in live}:
            why.append("새 번호가 옛 번호와 겹침")
    # 4) 원문에 순번을 적은 뒤 다시 뽑아도 옛 번호가 나오는가
    for text, f in by_text.items():
        if text in made and text not in waiting and made[text]["finding_id"] != f["finding_id"] and stored_ordinal(row, f) is not None:
            why.append(f"번호가 바뀜: {f['finding_id']}")
    why += bad_signal
    # 넣을 것이 없어도, 줄 없이 글만 저장된 문서는 공개된 글 그대로 줄을 적어 둔다(다시 뽑을 때 다른 번호로 또 들어가지 않게).
    seed = bool(rows and any(f.get("evidence_level") != "B" for f in live) and not old_raw.get("gmp_deficiencies"))
    todo = bool(insert or hide or bad_signal or seed or any(g["finding_id"] not in still for g in grown_items))
    return {"document_id": row.get("document_id"), "raw": raw, "insert": insert, "grown": grown_items, "hide": hide,
            "text_kept": [by_text[anchors[i][1]]["finding_id"] for i, _ in held],
            "kept": len(live) - len(hide) - len(grown_items), "masked": len(covered - set(by_text)),
            "too_short": len(dropped), "absent": [f["finding_id"] for f in absent],
            "same_sentence": _repeated(rows), "seed": seed, "text_waiting": sorted(still), "todo": todo, "why": why if todo else []}


def _write(plan: dict[str, Any], row: dict[str, Any], store: Any, item: dict[str, Any]) -> None:
    """원문 → 새 줄 → 다시 읽기 → 뭉친 글 숨기기 → 다시 읽기. 새 줄이 다 보이지 않으면 뭉친 글을 숨기지 않는다."""
    rid = row["raw_signal_id"]
    before = {f["finding_id"]: f for f in store.findings(rid)}
    store.replace_raw(row, plan["raw"])
    ids = [f["finding_id"] for f in plan["insert"]]
    item["inserted"] = ids                      # 넣다가 멈춰도 되돌릴 수 있게 먼저 적는다
    store.insert(plan["insert"])
    after = {f["finding_id"]: f for f in store.findings(rid)}
    unseen = [i for i in ids if not split.is_public(after.get(i))]
    if unseen:
        if plan["hide"]:
            _hide(store, rid, [i for i in ids if split.is_public(after.get(i))], plan["hide"], ROLLBACK_REASON)
        raise RuntimeError(f"새 줄 {len(unseen)}개가 공개되지 않음: {unseen[:3]}")
    if plan["hide"]:
        try:
            _hide(store, rid, plan["hide"], ids, REASON)
        except Exception:
            _hide(store, rid, ids, plan["hide"], ROLLBACK_REASON)
            raise
        item["hidden"] = plan["hide"]
        after = {f["finding_id"]: f for f in store.findings(rid)}
    keys = ("finding_text", "finding_text_ko", "scope_status", "review_status", "category_code")
    moved = [i for i, f in before.items() if i not in plan["hide"]
             and (i not in after or any(after[i].get(k) != f.get(k) for k in keys))]
    if moved or any(after[i].get("scope_status") != "superseded" for i in plan["hide"]):
        raise RuntimeError(f"다시 읽은 옛 줄이 다름: {(moved or plan['hide'])[:3]}")


def _show_again(want: dict[str, Any], live: list[dict[str, Any]], store: Any, rid: str, item: dict[str, Any], write: bool) -> bool:
    """이 도구가 되돌리며 숨긴 줄이면 다시 보이고 뭉친 글을 숨긴다. 사람이 숨긴 줄이 하나라도 섞이면 하지 않는다."""
    ids, now = want.get("insert") or [], {f["finding_id"]: f for f in live}
    if not ids or any(i not in now or now[i].get("scope_status") != "not_finding" for i in ids) or (
            set(ids) - store.excluded_by(rid, ROLLBACK_REASON)):
        return False
    if write:
        item["inserted"] = ids
        store.unexclude(ids)
        after = {f["finding_id"]: f for f in store.findings(rid)}
        if not all(split.is_public(after.get(i)) for i in ids):
            raise RuntimeError("다시 보인 줄이 공개되지 않음")
        blobs = [i for i in want.get("hide") or [] if split.is_public(after.get(i))]
        if blobs:
            _hide(store, rid, blobs, ids, REASON)
        item["hidden"] = blobs
    return True


def _hide(store: Any, rid: str, ids: list[str], by: list[str], reason: str) -> None:
    store.supersede([{"finding_id": i, "raw_signal_id": rid, "superseded_by": by, "reason": reason} for i in ids])


def run(doc_ids: list[str], store: Any, parse: Callable[[str], Any], *, mode: str, today: date,
        fill: bool = False, expect: "dict[str, Any] | None" = None) -> dict[str, Any]:
    """mode: preview | apply. store = rows·findings·replace_raw·insert·supersede. 문서 하나씩 끝낸다.

    expect = {문서: {"insert": [번호], "hide": [번호], "text": {번호: 새 글의 md5}}}(승인받은 묶음). 주면 한 건이라도 다른 문서는
    쓰지 않고, 글도 `text` 에 적힌 지적만 바꿀 목록에 올린다."""
    report: dict[str, Any] = {"mode": mode, "documents": len(doc_ids), "new_rows": 0, "hidden_rows": 0, "grown_rows": 0,
                              "written": 0, "blocked": 0, "failed": 0, "items": [], "restore_items": []}
    stored, spec_ids = store.rows(doc_ids), spec_documents()
    for doc in doc_ids:
        item: dict[str, Any] = {"document_id": f"gmpinspect-{doc}"}
        report["items"].append(item)
        row = stored.get(doc)
        if row is None:
            item["outcome"] = "저장된 문서 없음"
            report["blocked"] += 1
            continue
        fresh = recollect.plan_recollect(row, parse(doc))
        if fresh["kind"] not in ("update", "unchanged"):
            item.update(outcome="막음", why=[f"다시 읽은 원문이 옛 원문보다 나쁨: {fresh['kind']}"])
            report["blocked"] += 1
            continue
        want = (expect or {}).get(doc) or {}
        plan = plan_document(row, fresh.get("raw_json") or recollect._payload(row.get("raw_json")),
                             store.findings(row["raw_signal_id"]), today=today, spec_ids=spec_ids,
                             fill=fill if expect is None else set(want.get("text") or ()),
                             watched=not split.window_reasons(row, today) or store.watched(row))
        item.update({k: plan[k] for k in ("kept", "masked", "too_short", "absent", "same_sentence", "text_kept", "seed", "text_waiting")}, new=len(plan["insert"]),
                    grown=len(plan["grown"]), hide=len(plan["hide"]))
        live = store.findings(row["raw_signal_id"])
        try:
            again = expect is not None and _show_again(want, live, store, row["raw_signal_id"], item, mode == "apply")
        except Exception as exc:  # noqa: BLE001 — 문서별 격리
            item.update(outcome="실패", why=[f"{type(exc).__name__}: {exc}"])
            report["failed"] += 1
            continue
        if again:
            item["outcome"] = "다시 보임" if mode == "apply" else "다시 보일 예정"
            report["written"] += mode == "apply"
            continue
        if expect is not None and plan["todo"]:
            swapped = {f["finding_id"]: split.md5(str(f.get("finding_text") or "")) for f in live}       # 이미 새 글로 바뀐 지적은 끝난 것
            text = {i: m for i, m in (want.get("text") or {}).items() if swapped.get(i) != m}
            if doc not in expect or text != {g["finding_id"]: split.md5(g["finding_text"]) for g in plan["grown"]} or any(sorted(want.get(k) or []) != sorted(got) for k, got in (
                    ("insert", [f["finding_id"] for f in plan["insert"]]), ("hide", plan["hide"]))):
                plan["why"].append("승인받은 묶음과 다름")
        if not plan["todo"] or plan["why"]:
            item["outcome"] = "막음" if plan["why"] else "글 바꾸기 남음" if plan["text_waiting"] else "그대로"
            report["restore_items"] += [] if plan["why"] else plan["grown"]
            item.update({"why": plan["why"]} if plan["why"] else {})
            report["blocked"] += bool(plan["why"])
            continue
        report["new_rows"] += len(plan["insert"])
        report["hidden_rows"] += len(plan["hide"])
        report["grown_rows"] += len(plan["grown"])
        item["outcome"] = "넣을 예정"
        if mode == "apply":
            try:
                _write(plan, row, store, item)
            except Exception as exc:  # noqa: BLE001 — 문서별 격리. 다음 문서로 가되 실패로 끝낸다
                item.update(outcome="실패", why=[f"{type(exc).__name__}: {exc}"])
                report["failed"] += 1
                continue
            item["outcome"] = "넣음"
            report["written"] += 1
        report["restore_items"] += plan["grown"]
    return report


def rollback(report: dict[str, Any], store: Any) -> dict[str, Any]:
    """적용 기록에 적힌 줄만 되돌린다. 뭉친 글을 다시 보이고 새 줄을 숨긴다. 원문은 새 판 그대로 둔다(옛 판은 보관돼 있다)."""
    out = {"mode": "rollback", "documents": 0, "restored": 0, "hidden": 0}
    for item in report["items"]:
        ids, blobs = item.get("inserted") or [], item.get("hidden") or []
        if not ids:
            continue
        out["documents"] += 1
        now = store.by_id(ids + blobs)
        shown = [i for i in ids if (now.get(i) or {}).get("scope_status") == "ok"]
        back = [i for i in blobs if (now.get(i) or {}).get("scope_status") == "superseded"]
        if back:
            store.unsupersede(back)
        if shown:
            store.exclude([{"finding_id": i, "reason": ROLLBACK_REASON, "expected_raw_signal_id": now[i]["raw_signal_id"],
                            "allow_last_public_row": True} for i in shown])
        out["restored"] += len(back)
        out["hidden"] += len(shown)
    return out


class Store(restore.Store):
    def rows(self, doc_ids: list[str]) -> dict[str, dict[str, Any]]:
        ids = ",".join(f'"gmpinspect-{d}"' for d in doc_ids)
        got = self._get("raw_signals", {"source": "eq.MFDS", "source_kind": "eq.gmp-inspection", "document_id": f"in.({ids})"})
        return {str(r["document_id"])[len("gmpinspect-"):]: r for r in got}

    def by_id(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        return {r["finding_id"]: r for r in self._get("findings", {"finding_id": f"in.({','.join(ids)})"})}

    def replace_raw(self, row: dict[str, Any], raw: dict[str, Any]) -> None:
        if raw != recollect._payload(row.get("raw_json")):
            recollect._apply(self.base, self.key, row, raw)

    def watched(self, row: dict[str, Any]) -> bool:
        """이 업체를 관심 업체로 등록한 회원이 있는가 — 알림 메일(watchlist_notify_service)과 같은 짝짓기로 본다. 못 읽으면 참."""
        people, err = watchlist.fetch_all_watchlist(self.base, self.key)
        aliases, bad = watchlist.fetch_firm_aliases(self.base, self.key)
        keys = {str(f.get("firm_key") or "") for f in self.findings(row["raw_signal_id"])}
        if err or bad or not keys or "" in keys:
            return True
        return bool(watchlist.build_user_firm_matches(people, [{"firm_key": k} for k in keys], aliases))

    supersede = split.Store.supersede


def file_parser(folder: Path) -> Callable[[str], Any]:
    """저장해 둔 결과서로 읽는다 — 수집기의 내려받기 한 곳만 바꾸고 나머지는 수집기 코드 그대로."""
    g = recollect.g

    def parse(doc: str) -> Any:
        path = folder / f"{doc}.bin"
        fetch, wait = g._get_bytes, g.ATTACHMENT_REQUEST_DELAY_SECONDS

        def read(*_a: Any, **_k: Any) -> bytes:
            if not path.is_file():
                raise RuntimeError("저장해 둔 파일 없음")
            return path.read_bytes()
        g._get_bytes, g.ATTACHMENT_REQUEST_DELAY_SECONDS = read, 0
        try:
            return g._parse_attachment(doc)
        finally:
            g._get_bytes, g.ATTACHMENT_REQUEST_DELAY_SECONDS = fetch, wait
    return parse


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="다시 읽은 식약처 실사 지적을 옛 번호·국문을 지키며 넣기(기본 미리보기).")
    p.add_argument("--mode", choices=("preview", "apply", "rollback"), default="preview")
    p.add_argument("--ids", default="", help="문서번호(쉼표, 최대 50).")
    p.add_argument("--files-dir", help="받아 둔 결과서 폴더(<문서번호>.bin). 주면 식약처에 요청하지 않는다.")
    p.add_argument("--report-path", help="결과 JSON. apply 는 필수.")
    p.add_argument("--restore-plan-path", help="글만 바꿀 지적 목록(findings_translate.py --export-restore 입력).")
    p.add_argument("--expect-path", help="승인받은 묶음 JSON({문서: {insert, hide}}). apply·rollback 은 필수 — 다르면 그 문서는 쓰지 않는다.")
    p.add_argument("--fill-text", action="store_true", help="빈 분야·중대도가 채워졌거나 잘린 뒷부분이 이어진 공개 지적도 글 바꿀 목록에 올린다(기본은 저장된 글 유지).")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    args = p.parse_args(argv)
    ids = recollect.normalize_ids(args.ids)
    if not ids or len(ids) > recollect._MAX_IDS or (args.mode == "apply" and not args.report_path) or (
            args.mode != "preview" and not args.expect_path):
        print("refill_mfds_gmp_findings: --ids(최대 50)·--expect-path(apply·rollback)·--report-path(apply)를 확인하세요", file=sys.stderr)
        return 2
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    creds = resolve_supabase_service_credentials(args)
    base = normalize_supabase_url(creds[0]) if creds else None
    if not creds or not base:
        print("refill_mfds_gmp_findings: Supabase 자격 증명 필요", file=sys.stderr)
        return 2
    store = Store(base, creds[1])
    if args.mode == "rollback":
        bundle = json.loads(Path(args.expect_path).read_text(encoding="utf-8"))
        if set(ids) - set(bundle):
            print("refill_mfds_gmp_findings: 묶음에 없는 문서", file=sys.stderr)
            return 2
        out = rollback({"items": [{"inserted": bundle[d]["insert"], "hidden": bundle[d]["hide"]} for d in ids]}, store)
        text = json.dumps(out, ensure_ascii=False)
        print(text)
        if args.report_path:
            Path(args.report_path).write_text(text + "\n", encoding="utf-8")
        return 0
    os.environ.setdefault("ENABLE_GMP_DEFICIENCY_TABLE", "true")
    if args.mode == "apply" and Path(args.report_path).exists():
        print("refill_mfds_gmp_findings: 적용 기록을 덮어쓰지 않습니다 — 다른 --report-path 를 주세요", file=sys.stderr)
        return 2
    parse = file_parser(Path(args.files_dir)) if args.files_dir else recollect.g._parse_attachment
    report = run(ids, store, parse, mode=args.mode, today=date.today(), fill=args.fill_text,
                 expect=json.loads(Path(args.expect_path).read_text(encoding="utf-8")) if args.expect_path else None)
    if args.restore_plan_path:
        Path(args.restore_plan_path).write_text(json.dumps({
            "schema_version": raw_update.RESTORE_PLAN_SCHEMA_VERSION,
            "report": {"generated_at": datetime.now(timezone.utc).isoformat()}, "items": report["restore_items"],
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report["restore_items"] = len(report["restore_items"])
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    print(payload)
    if args.report_path:
        Path(args.report_path).write_text(payload + "\n", encoding="utf-8")
    return 1 if report["failed"] or (report["blocked"] and args.mode == "apply") else 0


if __name__ == "__main__":
    raise SystemExit(main())
