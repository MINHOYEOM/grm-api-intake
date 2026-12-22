"""[483 회신 점검 2026-12-23] `/findings/reply/` 화면 — 질문 자료·회신 사례를 화면 값으로(순수 함수).

질문·인용의 정본은 `web/data/reply_checklist.json` 하나다. 구독자에게 주는 PDF(`reply_checklist_pdf.py`)도
같은 파일을 읽는다. 질문 아래의 회사 회신·FDA 판단은 `response_cases.json`(사람이 서한과 대조한 사례)에서 온다.
인용이 저장된 지적 원문에 없거나 사례·영문 질문이 비면 빌드가 실패한다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DATA_FILE = Path(__file__).resolve().parent / "data" / "reply_checklist.json"
ROUTE = "findings/reply/"


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def items(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [q for g in data["groups"] for q in g["items"]]


def published(docs_data: "dict[str, Any] | None") -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """지적 id → (문서, 지적). 문서 페이지가 있는 것만."""
    return {f["finding_id"]: (d, f) for d in (docs_data or {}).get("documents") or []
            for f in d.get("findings") or [] if f.get("finding_id")}


def problems(data: dict[str, Any], docs_data: "dict[str, Any] | None",
             cases: "dict[str, Any] | None") -> list[str]:
    errs: list[str] = []
    pub = published(docs_data)
    ids = [q.get("id") for q in items(data)]
    if len(set(ids)) != len(ids):
        errs.append("질문 id 중복")
    known = {c["id"] for c in (cases or {}).get("cases") or []}
    for g in data["groups"]:
        if not g.get("name_en"):
            errs.append(f"묶음 '{g['name']}': 영문 이름 없음")
    for q in items(data):
        qid = str(q.get("id") or "")
        if not re.fullmatch(r"[a-z][a-z0-9-]+", qid):
            errs.append(f"질문 id 형식: {qid!r}")
        en = str(q.get("question_en") or "")
        if not en.endswith("?") or re.search(r"[가-힣]", en):
            errs.append(f"{qid}: 영문 질문이 없거나 한글이 섞임")
        # 문서 페이지가 없어진 지적은 견줄 원문이 없다 — 링크만 빠진다(PDF 와 같은 규칙).
        hit = pub.get(q["finding_id"])
        if hit and _norm(q["quote_en"]) not in _norm(hit[1].get("text_orig")):
            errs.append(f"{qid}: 인용문이 저장된 원문에 없음")
        if cases:
            errs += [f"{qid}: 모르는 사례 {c}" for c in q.get("cases") or [] if c not in known]
    return errs


def load_checked(docs_data: "dict[str, Any] | None", cases: "dict[str, Any] | None",
                 path: "Path | None" = None) -> "dict[str, Any]":
    data = json.loads((path or DATA_FILE).read_text(encoding="utf-8"))
    errs = problems(data, docs_data, cases)
    if errs:
        raise SystemExit("회신 점검 질문 검사 실패:\n  " + "\n  ".join(errs))
    return data


def question(q: dict[str, Any], lang: str) -> str:
    return q["question"] if lang == "ko" else q["question_en"]


def _up(s: str) -> str:
    return s[:1].upper() + s[1:]


def page_view(data: dict[str, Any], docs_data: "dict[str, Any] | None", cases: "dict[str, Any] | None",
              lang: str) -> list[dict[str, Any]]:
    """묶음 목록. 첫 질문과 그 첫 사례만 펼친 채로 시작한다."""
    pub = published(docs_data)
    by_id = {c["id"]: c for c in (cases or {}).get("cases") or []}
    out, first = [], True
    for g in data["groups"]:
        rows = []
        for q in g["items"]:
            hit = pub.get(q["finding_id"])
            picked = sorted((by_id[c] for c in q.get("cases") or [] if c in by_id),
                            key=lambda c: c["letter_date"], reverse=True)
            en = q["quote_en"]
            rows.append({
                "id": q["id"], "text": question(q, lang), "open": first,
                "quote": q["quote_ko"] if lang == "ko" else "",
                # 문장 중간부터 옮긴 인용은 앞을 줄였다고 표시한다.
                "quote_orig": ("… " if en[:1].islower() else "") + en,
                "firm": hit[0]["firm_name"] if hit else "",
                "doc_href": f"findings/doc/{hit[0]['slug']}/#{q['finding_id']}" if hit else "",
                "letter_date": q["letter_date"], "cfr": [f"21 CFR {c}" for c in q["cfr"]],
                "source_url": q["source_url"],
                "cases": [{"firm": c["firm"], "letter_date": c["letter_date"], "clause": f"21 CFR {c['clause']}",
                           "observation": _up(c["observation"][lang]), "response": c["response"][lang],
                           "judgment": c["judgment"][lang],
                           "doc_href": f"findings/doc/{c['doc_slug']}/#{c['finding_id']}",
                           "open": first and i == 0} for i, c in enumerate(picked)],
            })
            first = False
        out.append({"name": g["name"] if lang == "ko" else g["name_en"], "items": rows})
    return out


def finding_links(data: dict[str, Any], cases: "dict[str, Any] | None") -> dict[str, str]:
    """지적 id → 같은 점을 묻는 질문 id. 지적 문서의 FDA 판단 아래 링크에 쓴다."""
    out = {q["finding_id"]: q["id"] for q in items(data)}
    fid = {c["id"]: c["finding_id"] for c in (cases or {}).get("cases") or []}
    for q in items(data):
        for c in q.get("cases") or []:
            if c in fid:
                out.setdefault(fid[c], q["id"])
    return out
