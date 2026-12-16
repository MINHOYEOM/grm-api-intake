"""EU GMP 조항별 지적사례 — `/findings/clause/eu-gmp-<문서>/` (장·부속서 1장씩, 한국어 트리).

정본: `web/data/clauses/eu_gmp_findings.json`(clause_eu_findings.py 가 만든다) + `/clauses/` 원문 트리 뷰
(clause_text_page.build — 국문 참고 번역이 덧씌워진 것). 입력은 전부 커밋 정본, 네트워크·난수·now() 0.

21 CFR·캐나다 조항 페이지(render.build_clause_views)와 데이터 모양이 다르다 — 지적이 공개 문서 단위가 아니라
MHRA 원자료의 장·문단별 인용 행 수와 예시 문장, EMA 비준수 보고서의 문서 단위 인용이다. 그래서 뷰를 따로 짓고
템플릿도 따로 둔다(`findings_clause_eu.html`). 구글 제외 판정만은 공용 술어(render.clause_google_noindex)가
이 뷰의 `findings` 를 본다.

[2026-12-16 대표 결정] EU GMP 의 지적 수 = 지적 문장(MHRA 2015·2016 예시 + EMA 인용) + MHRA 2018·2019 인용 행 수.
기준선(10건)은 공용 값 그대로. 21 CFR·캐나다·식약처의 셈은 이 모듈과 무관하다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

FINDINGS_FILE = Path(__file__).resolve().parent / "data" / "clauses" / "eu_gmp_findings.json"
SCHEMA = "grm-clause-findings/v1"
SOURCE_KEY = "eu_gmp"
SLUG_PREFIX = "eu-gmp-"
TOP_CLAUSES = 10
MAX_CASES = 6
GRADES = ("critical", "major", "other")

#: 문서 키 → (국문 번호, 국문 제목). 국문 트리에서만 쓴다(영문 트리에는 EU GMP 지적사례 페이지가 없다).
DOC_KO: dict[str, tuple[str, str]] = {
    "ch1": ("제1장", "의약품 품질시스템"), "ch2": ("제2장", "인력"), "ch3": ("제3장", "건물 및 설비"),
    "ch4": ("제4장", "문서화"), "ch5": ("제5장", "생산"), "ch6": ("제6장", "품질관리"),
    "ch7": ("제7장", "위탁활동"), "ch8": ("제8장", "불만, 품질 결함 및 제품 회수"), "ch9": ("제9장", "자율점검"),
    "annex1": ("Annex 1", "무균의약품 제조"),
    "annex2": ("Annex 2", "인체용 생물학적 원료의약품 및 의약품 제조"), "annex3": ("Annex 3", "방사성의약품 제조"),
    "annex6": ("Annex 6", "의료용 가스 제조"), "annex8": ("Annex 8", "출발물질 및 포장재의 검체채취"),
    "annex9": ("Annex 9", "액제, 크림제 및 연고제 제조"),
    "annex11": ("Annex 11", "컴퓨터화 시스템"), "annex13": ("Annex 13", "임상시험용 의약품 GMP 세부 지침"), "annex15": ("Annex 15", "적격성평가 및 밸리데이션"),
    "annex16": ("Annex 16", "QP(Qualified Person) 인증 및 배치 출하"), "annex19": ("Annex 19", "참고품 및 보존품"),
}
#: 문단에 잇지 않는 문서 — MHRA 원자료의 문단 번호가 지금 원문과 맞지 않는다. 값은 화면에 그대로 싣는 사실 문장.
NO_PARA_NOTE = {
    "annex1": "MHRA 2018·2019 원자료는 Annex 1 의 2008년판 문단 번호를 씁니다. 지금 원문은 2022년 개정판이라 번호가 맞지 않아, 인용은 문서 단위로만 셉니다.",
    "annex13": "MHRA 2018·2019 원자료의 문단 번호는 옛 Annex 13 기준입니다. 지금 원문은 Annex 13 을 대신한 임상시험용 의약품 GMP 세부 지침이라, 인용은 문서 단위로만 셉니다.",
}
NO_PARA_DOCS = frozenset(NO_PARA_NOTE)
SOURCE_LABEL = {"mhra_examples": "MHRA 실사 지적 예시", "ema_ncr": "EMA 비준수 보고서"}

_KO_LEAD = re.compile(r"^(.*?다)\.(?:\s|$)", re.S)


def load(path: "Path | None" = None) -> "dict[str, Any] | None":
    """정본. 없거나 깨졌거나 스키마가 다르면 None(페이지 0장 — 빌드는 계속)."""
    p = FINDINGS_FILE if path is None else path
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return obj if obj.get("schema") == SCHEMA and obj.get("clauses") else None


def _xlsx(entry: "dict[str, Any] | None") -> dict[str, int]:
    out = {g: 0 for g in GRADES}
    for c in (entry or {}).get("counts") or []:
        if c.get("source") == "mhra_xlsx":
            for g in GRADES:
                out[g] += int(c.get(g) or 0)
    return out


def _clause_counts(entry: "dict[str, Any] | None") -> dict[str, int]:
    """조항 하나의 MHRA 2018·2019 인용 행 — 조항 자체 + 조항 안 항목(items)."""
    out = _xlsx(entry)
    for lst in ((entry or {}).get("items") or {}).values():
        for c in lst:
            if c.get("source") == "mhra_xlsx":
                for g in GRADES:
                    out[g] += int(c.get(g) or 0)
    return out


def _ko_lead(text: str) -> str:
    """국문 첫 문장(첫 문단 안에서 '…다.' 까지). 없으면 첫 문단 전체(자르지 않는다)."""
    p = (text or "").strip().split("\n\n", 1)[0].strip()
    m = _KO_LEAD.match(p)
    return m.group(1) + "." if m and "\n" not in m.group(1) else p


_NUMBER_KO = {"Principle": "원칙", "Glossary": "용어 정의", "Scope": "적용 범위", "General principles": "일반 원칙"}


def _number_label(number: str) -> str:
    if number.startswith("Appendix "):
        return "부록 " + number.split(" ", 1)[1]
    return _NUMBER_KO.get(number, number)


def _cases(entry: dict[str, Any], max_cases: int) -> list[dict[str, Any]]:
    """EMA 인용(공개일 최근순) → MHRA 예시(연도 최근순, 원자료 순서). 본문은 자르지 않는다."""
    ema = sorted((c for c in entry.get("cases") or [] if c.get("source") == "ema_ncr"),
                 key=lambda c: (c.get("date") or "", c.get("id") or ""), reverse=True)
    mhra = sorted((c for c in entry.get("cases") or [] if c.get("source") == "mhra_examples"),
                  key=lambda c: -int(c.get("year") or 0))
    out = []
    for c in (ema + mhra)[:max_cases]:
        out.append({
            "source": c.get("source") or "", "label": SOURCE_LABEL.get(c.get("source") or "", ""),
            "year": str(c.get("year") or ""), "date": c.get("date") or "",
            "firm": c.get("firm") or "", "locator": c.get("locator") or "",
            "text": c.get("text") or "", "text_ko": c.get("text_ko") or "",
            "url": c.get("url") or "", "doc_slug": c.get("doc_slug") or "",
        })
    return out


def build_views(findings: "dict[str, Any] | None", text_view: "dict[str, Any] | None",
                *, top_n: int = TOP_CLAUSES, max_cases: int = MAX_CASES) -> list[dict[str, Any]]:
    """문서(장·부속서)별 뷰 목록 — 정본 문서 순서. 원문 트리에 없는 문서는 세우지 않는다."""
    if not findings or not text_view:
        return []
    fc = findings.get("clauses") or {}
    by_doc = (findings.get("report") or {}).get("by_doc") or {}
    views = []
    for (src, dk), d in (text_view.get("index") or {}).items():
        if src != SOURCE_KEY or dk not in by_doc:
            continue
        b = by_doc[dk]
        doc_entry = fc.get(f"{SOURCE_KEY}/{dk}") or {}
        doc_x = _xlsx(doc_entry)
        sentences = int(b.get("findings") or 0)
        xlsx_total = int(b.get("mhra_xlsx") or 0)
        rows = []
        if dk not in NO_PARA_DOCS:
            for c in d["clauses"]:
                n = _clause_counts(fc.get(c["id"]))
                tot = sum(n.values())
                if tot:
                    rows.append({"number": _number_label(c["number"]), "href": c["href"],
                                 "lead": _ko_lead(c.get("text_ko") or ""), "total": tot, **n})
            rows.sort(key=lambda r: -r["total"])          # 같은 수면 원문 순서(안정 정렬)
        top = rows[:top_n]
        mx = max((r["total"] for r in top), default=0)
        for r in top:
            r["w"] = max(2, round(100.0 * r["total"] / mx)) if mx else 0
        num_ko, title_ko = DOC_KO.get(dk, (d["code"], d["title"]))
        with_text = [c for c in d["clauses"] if c["href"]]
        views.append({
            "family": "eu", "section": dk, "slug": f"{SLUG_PREFIX}{dk}",
            "code": d["code"].replace("Part I, ", ""), "display": f"{num_ko} {title_ko}",
            "title_en": d["title"], "title_ko": title_ko, "num_ko": num_ko,
            # [대표 결정 12-16] 구글 제외 판정이 보는 수 — 지적 문장 + MHRA 2018·2019 인용 행.
            "findings": sentences + xlsx_total,
            "sentences": sentences,
            "mhra_examples": int(b.get("mhra_examples") or 0),
            "ema_ncr": int(b.get("ema_ncr") or 0),
            # 문서 키의 counts 는 그 문서 전체 합(조항·항목·문단 미상 행 포함) — 조항 행을 다시 더하지 않는다.
            "xlsx": {**doc_x, "total": xlsx_total},
            "clauses_with_counts": int(b.get("clauses_with_counts") or 0),
            "n_clauses": len(with_text),
            "n_ko": sum(1 for c in with_text if c.get("text_ko")),
            "para_linked": dk not in NO_PARA_DOCS,
            "para_note": NO_PARA_NOTE.get(dk, ""),
            "top": top,
            "cases": _cases(doc_entry, max_cases),
            "text_href": d["path"],
            "official_url": d["url"],
            "as_of": findings.get("as_of") or "",
        })
    return views


def description(view: dict[str, Any]) -> str:
    """meta description — 숫자는 뷰에서 파생."""
    return (f"EU GMP {view['num_ko']} {view['title_ko']}({view['title_en']}) 지적사례. "
            f"지적 문장 {view['sentences']:,}건 · MHRA 2018·2019 집계 {view['xlsx']['total']:,}행을 "
            f"조항 원문·국문 참고 번역과 함께 정리했습니다.")
