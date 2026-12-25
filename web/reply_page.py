"""[483 회신 점검 2026-12-23] `/findings/reply/` 화면 — 질문 자료·회신 사례를 화면 값으로(순수 함수).

질문·인용의 정본은 `web/data/reply_checklist.json` 하나다. 구독자에게 주는 PDF(`reply_checklist_pdf.py`)도
같은 파일을 읽는다. 질문 아래의 회사 회신·FDA 판단과 'FDA가 요구한 자료'는 `response_cases.json`(사람이 서한과 대조한 사례)에서 온다.
인용이 저장된 지적 원문에 없거나 사례·영문 질문이 비면 빌드가 실패한다.

[2026-12-25] 사례를 지적 주제로 나눠 질문 위에 둔다(`reply_topics.json`, 국문 12-25·영문 12-26 대표 승인).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import response_cases_page

DATA_FILE = Path(__file__).resolve().parent / "data" / "reply_checklist.json"
TOPICS_FILE = DATA_FILE.with_name("reply_topics.json")
TOPICS_SCHEMA = "grm-reply-topics/v1"
ROUTE = "findings/reply/"
#: 서한 글머리표(o·•)가 문장에 섞여 저장된 자리 — 화면에서만 뺀다.
_ITEM_MARK = re.compile(r"\s+[o•]\s+(?=[A-Z가-힣])")


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def items(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [q for g in data["groups"] for q in g["items"]]


def published(docs_data: "dict[str, Any] | None") -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """지적 id → (문서, 지적). 문서 페이지가 있는 것만."""
    return {f["finding_id"]: (d, f) for d in (docs_data or {}).get("documents") or []
            for f in d.get("findings") or [] if f.get("finding_id")}


def _text(t: dict[str, str], lang: str) -> str:
    """화면 문장. `ko_view` 는 저장된 국문(`ko`, 글자 대조용)의 오역·용어를 이 화면에서만 바로잡은 문장이다."""
    return t.get("ko_view") or t["ko"] if lang == "ko" else t["en"]


def request_of(r: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> "dict[str, Any] | None":
    """질문의 요구 자료 한 건. 사례의 것(`case`·`request`)이거나 다른 지적에서 직접 옮긴 문장이다."""
    if "case" not in r:
        return r
    c, n = by_id.get(r["case"]), r["request"]
    if c is None or not 0 <= n < len(c["requests"]):
        return None
    return {"slug": c["doc_slug"], "finding_id": c["finding_id"], "clause": c["clause"],
            "letter_date": c["letter_date"], **c["requests"][n]}


def problems(data: dict[str, Any], docs_data: "dict[str, Any] | None",
             cases: "dict[str, Any] | None") -> list[str]:
    errs: list[str] = []
    pub = published(docs_data)
    ids = [q.get("id") for q in items(data)]
    if len(set(ids)) != len(ids):
        errs.append("질문 id 중복")
    by_id = {c["id"]: c for c in (cases or {}).get("cases") or []}
    known = set(by_id)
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
        for i, r in enumerate(q.get("requests") or []):
            req = request_of(r, by_id)
            if req is None:
                if cases:
                    errs.append(f"{qid}: 요구 자료 {i} 의 근거를 찾을 수 없음")
                continue
            hit = pub.get(req["finding_id"])
            for lang, field in (("en", "text_orig"), ("ko", "text_ko")):
                if not _norm(req[lang]) or (hit and _norm(req[lang]) not in _norm(hit[1].get(field))):
                    errs.append(f"{qid}: 요구 자료 {i}.{lang} 이 저장된 원문에 없음")
        if cases:
            errs += [f"{qid}: 모르는 사례 {c}" for c in q.get("cases") or [] if c not in known]
    return errs


def load_checked(docs_data: "dict[str, Any] | None", cases: "dict[str, Any] | None",
                 path: "Path | None" = None) -> "dict[str, Any]":
    data = json.loads((path or DATA_FILE).read_text(encoding="utf-8"))
    errs = problems(data, docs_data, cases)
    if errs:
        raise ValueError("회신 점검 질문 검사 실패:\n  " + "\n  ".join(errs))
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
            reqs = [r for r in (request_of(r, by_id) for r in q.get("requests") or []) if r]
            rows.append({
                "id": q["id"], "text": question(q, lang), "open": first,
                "quote": q["quote_ko"] if lang == "ko" else "",
                # 문장 중간부터 옮긴 인용은 앞을 줄였다고 표시한다.
                "quote_orig": ("… " if en[:1].islower() else "") + en,
                "doc_href": f"findings/doc/{hit[0]['slug']}/#{q['finding_id']}" if hit else "",
                "letter_date": q["letter_date"], "cfr": [f"21 CFR {c}" for c in q["cfr"]],
                "source_url": q["source_url"],
                # 앞 인용과 다른 서한에서 온 것이 많아 건마다 서한 날짜와 링크를 붙인다.
                "requests": [{"text": _up(_ITEM_MARK.sub(" ", _text(r, lang))), "orig": _up(_ITEM_MARK.sub(" ", r["en"])) if lang != "en" else "",
                              "letter_date": r["letter_date"], "clause": f"21 CFR {r['clause']}" if r["clause"] else "",
                              "doc_href": f"findings/doc/{r['slug']}/#{r['finding_id']}" if r["finding_id"] in pub else ""}
                             for r in reqs],
                "cases": [{"topic": c["topic"][lang], "letter_date": c["letter_date"], "clause": f"21 CFR {c['clause']}",
                           "observation": _up(_text(c["observation"], lang)), "response": _text(c["response"], lang),
                           "judgment": _text(c["judgment"], lang),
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


# ── 지적 주제로 찾기 ────────────────────────────────────────────

def topic_cases(topics: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for t in topics["topics"] for g in t["groups"] for c in g["cases"]]


def quoted_in(quote: Any, text: str) -> bool:
    """인용이 원문에 그대로 있는가. ' … ' 로 건너뛴 인용은 토막마다 원문에 차례대로 있어야 한다."""
    parts, at, body = [p for p in (_norm(x) for x in str(quote or "").split("…")) if p], 0, _norm(text)
    for p in parts:
        at = body.find(p, at)
        if at < 0:
            return False
        at += len(p)
    return bool(parts)


def topic_problems(topics: dict[str, Any], data: dict[str, Any], docs_data: "dict[str, Any] | None",
                   cases: "dict[str, Any] | None") -> list[str]:
    """사례마다 근거 문장(`evidence`, 영어)이 저장된 원문에 있고 링크가 그 지적의 것인지, 영문 글이 비지 않았는지 본다.

    영문 화면의 회신·판단·요구는 이 근거 문장 그대로이고, 목록 한 줄(`line_en`)도 원문 구절이다(' … ' 는 건너뛴 자리).

    `ref` 는 `response_cases.json` 의 사례를 그대로 쓰는 자리다. 문서 페이지가 없어진 지적은 링크만 빠진다(질문과 같은 규칙).
    """
    errs: list[str] = []
    pub = published(docs_data)
    by_id = {c["id"]: c for c in (cases or {}).get("cases") or []}
    known = {q["id"] for q in items(data)}
    rows = topic_cases(topics)
    ui = topics.get("ui") or {}
    if set(ui.get("ko") or {}) != set(ui.get("en") or {}) or not all(_norm(v) for d in ui.values() for v in d.values()):
        errs.append("화면 문구: 국문·영문 짝이 맞지 않음")
    names = [(x["name"], x.get("name_en")) for t in topics["topics"] for x in (t, *t["groups"])]
    names += [(c.get("ref") or c["id"], c.get(k)) for c in rows for k in ("title_en", "line_en")]
    names += [("화면 문구", v) for v in (ui.get("en") or {}).values()]
    errs += [f"{who}: 영문이 없거나 한글이 섞임" for who, v in names if not _norm(v) or re.search(r"[가-힣]", v)]
    ids = [t["id"] for t in topics["topics"]] + [c.get("ref") or c["id"] for c in rows]
    if len(set(ids)) != len(ids):
        errs.append("주제·사례 id 중복")
    fids = [by_id[c["ref"]]["finding_id"] if c.get("ref") in by_id else c.get("finding_id") for c in rows]
    if len(set(fids)) != len(fids):
        errs.append("같은 지적이 두 번 실림")
    for c in rows:
        fid = by_id.get(c["ref"], {}).get("finding_id") if "ref" in c else c["finding_id"]
        if fid in pub:
            doc, finding = pub[fid]
            if not quoted_in(c.get("line_en"), finding.get("text_orig")):
                errs.append(f"{c.get('ref') or c['id']}: 영문 목록 한 줄이 저장된 원문에 없음")
            firm = str(doc.get("firm_name") or "").lower()
            if firm and firm in f"{c.get('title_en')} {c.get('line_en')}".lower():
                errs.append(f"{c.get('ref') or c['id']}: 영문에 업체명이 섞임")
        if "ref" in c:
            if c["ref"] not in by_id:
                errs.append(f"{c['ref']}: 모르는 사례")
            if not _norm(c.get("line")):
                errs.append(f"{c['ref']}: 목록 한 줄이 없음")
            continue
        cid = c["id"]
        if not all(_norm(c.get(k)) for k in ("title", "response", "judgment")) or not c["requests"]:
            errs.append(f"{cid}: 빈 칸")
        errs += [f"{cid}: 모르는 질문 {q}" for q in c["questions"] if q not in known]
        if c["letter_date"] != response_cases_page.letter_date(c["source_url"]):
            errs.append(f"{cid}: 서한 날짜가 FDA 주소의 날짜와 다름")
        for key in ("response", "judgment", "requests"):
            if not c["evidence"].get(key):
                errs.append(f"{cid}: {key} 근거 문장이 없음")
        hit = pub.get(c["finding_id"])
        if hit is None:
            continue
        doc, finding = hit
        if c["doc_slug"] != doc["slug"] or c["source_url"] != doc.get("evidence_url"):
            errs.append(f"{cid}: 링크가 그 지적의 문서와 다름")
        if not set(f"21 CFR {x}" for x in c["cfr"]) <= set(finding.get("cfr_refs") or []):
            errs.append(f"{cid}: 이 지적이 인용하지 않은 조항")
        firm = str(doc.get("firm_name") or "").lower()
        if firm and any(firm in str(v).lower() for v in (c["title"], c["response"], c["judgment"], *c["requests"])):
            errs.append(f"{cid}: 업체명이 섞임")
        errs += [f"{cid}: {key} 근거 문장이 저장된 원문에 없음" for key, rows_ in c["evidence"].items()
                 for e in rows_ if not quoted_in(e, finding.get("text_orig"))]
    return errs


def load_topics(data: dict[str, Any], docs_data: "dict[str, Any] | None", cases: "dict[str, Any] | None",
                path: "Path | None" = None) -> "dict[str, Any] | None":
    """사례 자료가 없는 빌드(`cases` None)에는 주제 묶음도 없다."""
    if not cases:
        return None
    topics = json.loads((path or TOPICS_FILE).read_text(encoding="utf-8"))
    if topics.get("schema_version") != TOPICS_SCHEMA:
        raise ValueError(f"reply_topics 스키마 불일치: {topics.get('schema_version')!r}")
    errs = topic_problems(topics, data, docs_data, cases)
    if errs:
        raise ValueError("회신 점검 주제별 사례 검사 실패:\n  " + "\n  ".join(errs))
    return topics


def _request_items(rows: list[str]) -> list[dict[str, Any]]:
    """FDA 요구 문장 → 항목과 그 아래 항목. 원문의 둘째 단계 글머리표 'o' 로 나누고 글머리표는 뺀다."""
    out: list[dict[str, Any]] = []
    for row in rows:
        for i, part in enumerate(re.split(r"(?:^|\s)o (?=[A-Z])", row)):
            part = re.sub(r"^[•·]\s*", "", part.strip())
            if part and i and out:
                out[-1]["sub"].append(part)
            elif part:
                out.append({"text": part, "sub": []})
    return out


def topics_view(topics: "dict[str, Any] | None", data: dict[str, Any], docs_data: "dict[str, Any] | None",
                cases: "dict[str, Any] | None", lang: str) -> list[dict[str, Any]]:
    """주제 → 소제목 → 사례(새 서한부터). 영문은 서한 문장 그대로, 국문은 요약·번역. 영문이 비면 국문으로 채우지 않고 멈춘다."""
    if not topics:
        return []
    pub = published(docs_data)
    by_id = {c["id"]: c for c in (cases or {}).get("cases") or []}
    text = {q["id"]: question(q, lang) for q in items(data)}
    ko = lang == "ko"

    def row(c: dict[str, Any]) -> dict[str, Any]:
        r = by_id[c["ref"]] if "ref" in c else c
        if "ref" in c:
            asked = [q["id"] for q in items(data) if c["ref"] in (q.get("cases") or [])]
            v = {"title": r["topic"]["ko"], "line": c["line"], "response": [_text(r["response"], lang)],
                 "judgment": [_text(r["judgment"], lang)], "requests": [_text(q, lang) for q in r["requests"]]}
            cfr = [r["clause"]]
            if ko:
                v["requests"] = [_ITEM_MARK.sub(" ", q) for q in v["requests"]]
        else:
            asked, cfr = c["questions"], c["cfr"]
            v = {"title": c["title"], "line": re.split(r"(?<=다\.) ", c["judgment"])[0], "response": [c["response"]],
                 "judgment": [c["judgment"]], "requests": c["requests"]} if ko else dict(c["evidence"])
        if not ko:
            v |= {"title": c["title_en"], "line": c["line_en"]}
        v["requests"] = [{"text": q, "sub": []} for q in v["requests"]] if ko else _request_items(v["requests"])
        return {**v, "id": f"case-{c.get('ref') or c['id']}", "letter_date": r["letter_date"],
                "cfr": [f"21 CFR {x}" for x in cfr], "source_url": r["source_url"],
                "doc_href": f"findings/doc/{r['doc_slug']}/#{r['finding_id']}" if r["finding_id"] in pub else "",
                "questions": [{"id": q, "text": text[q]} for q in asked]}

    name = "name" if ko else "name_en"
    out = []
    for t in topics["topics"]:
        groups = [{"name": g[name], "cases": sorted((row(c) for c in g["cases"]),
                                                    key=lambda c: c["letter_date"], reverse=True)} for g in t["groups"]]
        out.append({"id": f"topic-{t['id']}", "name": t[name], "groups": groups,
                    "n": sum(len(g["cases"]) for g in groups)})
    return out
