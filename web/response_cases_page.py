"""[회신 사례 2026-12-22] 조항 원문 페이지의 '회신이 왜 통하지 않았나' 묶음 — 로더·검사·뷰(순수 함수).

정본: `web/data/response_cases.json`. FDA 공식 서한과 사람이 대조한 사례만 싣는다(자동 추출 아님).
인용문은 저장된 지적 원문(`findings_docs.json` 의 `text_orig`·`text_ko`)에 **글자 그대로** 있어야 하고,
하나라도 어긋나면 빌드가 실패한다. 화면은 `partials/clause_response_cases.html`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "grm-response-cases/v1"
DATA_FILE = Path(__file__).resolve().parent / "data" / "response_cases.json"
LANGS = ("en", "ko")
#: 저장 원문 필드 — 언어별 인용문이 있어야 할 곳.
TEXT_FIELD = {"en": "text_orig", "ko": "text_ko"}


def load(path: "Path | None" = None) -> "dict[str, Any] | None":
    """파일이 없으면 None(블록 없음). 형식이 다르면 실패한다."""
    path = path or DATA_FILE
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"response_cases 스키마 불일치: {data.get('schema_version')!r}")
    return data


def quotes(case: dict[str, Any]):
    """(이름, {en, ko}) — 원문에서 옮긴 인용문 전부."""
    for key in ("observation", "response", "also", "judgment"):
        if case.get(key):
            yield key, case[key]
    for i, req in enumerate(case["requests"]):
        yield f"requests[{i}]", req


def letter_date(url: str) -> str:
    """FDA 서한 주소 끝의 MMDDYYYY → YYYY-MM-DD. 게시일(`published_date`)이 아니라 서한에 적힌 날짜다."""
    m = re.search(r"-(\d{2})(\d{2})(\d{4})/?$", url)
    return f"{m[3]}-{m[1]}-{m[2]}" if m else ""


def problems(data: dict[str, Any], docs_data: "dict[str, Any] | None") -> list[str]:
    """어긋난 것 전부. 비어 있으면 정상."""
    errs: list[str] = []
    docs = {d.get("slug"): d for d in (docs_data or {}).get("documents") or []}
    by_id = {c["id"]: c for c in data["cases"]}
    if len(by_id) != len(data["cases"]):
        errs.append("사례 id 중복")
    for c in data["cases"]:
        cid = c["id"]
        doc = docs.get(c["doc_slug"])
        finding = next((f for f in (doc or {}).get("findings") or []
                        if f.get("finding_id") == c["finding_id"]), None)
        if finding is None:
            errs.append(f"{cid}: 지적이 문서 정본에 없음")
            continue
        for field, key in (("firm", "firm_name"), ("source_url", "evidence_url")):
            if c[field] != doc.get(key):
                errs.append(f"{cid}: {field} 가 문서 정본과 다름")
        if c["letter_date"] != letter_date(c["source_url"]):
            errs.append(f"{cid}: 서한 날짜가 FDA 주소의 날짜와 다름")
        cited = f"21 CFR {c['clause']}"
        if not any(r == cited or r.startswith(cited + "(") for r in finding.get("cfr_refs") or []):
            errs.append(f"{cid}: 이 지적은 {cited} 를 인용하지 않음")
        # 회신 점검 화면은 업체명 대신 주제로 사례를 부른다.
        for lang in LANGS:
            topic = str((c.get("topic") or {}).get(lang) or "")
            if not topic.strip() or c["firm"].lower() in topic.lower() or (lang == "en" and re.search(r"[가-힣]", topic)):
                errs.append(f"{cid}: topic.{lang} 이 없거나 업체명·한글이 섞임")
        for r in c["reasons"]:
            if r not in data["reasons"]:
                errs.append(f"{cid}: 모르는 유형 {r}")
        if not c["reasons"] or not c["requests"]:
            errs.append(f"{cid}: 유형 또는 요구 자료가 비어 있음")
        for name, q in quotes(c):
            for lang in LANGS:
                text = q.get(lang) or ""
                if not text.strip() or text not in (finding.get(TEXT_FIELD[lang]) or ""):
                    errs.append(f"{cid}: {name}.{lang} 인용문이 저장된 원문에 없음")
    for clause, checks in data["checks"].items():
        for i, q in enumerate(checks):
            c = by_id.get(q["case"])
            if c is None or c["clause"] != clause or not 0 <= q["request"] < len(c["requests"]):
                errs.append(f"점검 질문 {clause}[{i}]: 근거를 찾을 수 없음")
    return errs


def load_checked(docs_data: "dict[str, Any] | None", path: "Path | None" = None) -> "dict[str, Any] | None":
    """빌드 진입점 — 인용문이 하나라도 어긋나면 빌드를 멈춘다. 문서 정본이 없으면 블록도 없다."""
    data = load(path)
    if data is None or not docs_data:
        return None
    errs = problems(data, docs_data)
    if errs:
        raise ValueError("회신 사례 인용문 검사 실패:\n  " + "\n  ".join(errs))
    return data


def clause_view(data: "dict[str, Any] | None", number: str, lang: str) -> "dict[str, Any] | None":
    """조항 번호(예: '211.192') 하나의 화면 값. 사례가 없으면 None."""
    if not data or not number:
        return None
    # clause_page=false 는 회신 점검 화면(/findings/reply/)에서만 쓰는 사례다.
    picked = sorted((c for c in data["cases"] if c["clause"] == number and c.get("clause_page", True)), key=lambda c: c["letter_date"], reverse=True)
    if not picked:
        return None
    label = {k: v[lang] for k, v in data["reasons"].items()}

    def q(pair):
        # 국문 화면은 원문을 함께 싣고, 영문 화면은 원문만 싣는다.
        return {"text": pair[lang], "orig": pair["en"] if lang != "en" else ""} if pair else None

    def title(pair):
        # 앞의 접속어("For example,")를 뺀 구간이면 소문자로 시작한다 — 화면에서만 첫 글자를 대문자로.
        return {k: v[:1].upper() + v[1:] for k, v in q(pair).items()}

    def view(c):
        return {"id": c["id"], "firm": c["firm"], "letter_date": c["letter_date"], "source_url": c["source_url"],
                "doc_href": f"findings/doc/{c['doc_slug']}/#{c['finding_id']}",
                "reason_keys": c["reasons"], "reasons": [label[r] for r in c["reasons"]],
                "observation": title(c["observation"]), "response": q(c["response"]), "also": q(c.get("also")),
                "judgment": q(c["judgment"]), "requests": [q(r) for r in c["requests"]]}

    cases = [view(c) for c in picked]
    by_id = {c["id"]: c for c in cases}
    used = {r for c in picked for r in c["reasons"]}
    return {
        "number": number, "cases": cases,
        "reasons": [(k, label[k]) for k in data["reasons"] if k in used],
        "checks": [{"text": k[lang], "case": by_id[k["case"]],
                    "request": by_id[k["case"]]["requests"][k["request"]]}
                   for k in data["checks"].get(number) or []],
    }
