#!/usr/bin/env python3
"""[2026-12-16 EU GMP 조항팀] EU GMP 조항 ↔ 지적 연결 정적 데이터(`web/data/clauses/eu_gmp_findings.json`).

왜: EU GMP 조항 페이지(원문·국문 참고 번역·지적)를 세울 때, "이 조항이 실사에서 얼마나·어떻게 지적되나"를
조항 단위로 보여 줄 데이터가 없었다. 원재료는 이미 레포에 있다 — 새 수집·DB 쓰기·네트워크 없음(비용 0).

입력(전부 커밋된 정본):
  · web/data/clauses/eu_gmp.json      — 조항 원문(clause_text_collect.py). 연결은 여기 있는 조항 id 에만 건다.
  · web/data/deficiency_cases.json    — MHRA 2018·2019 원자료 집계(장·문단·등급) + MHRA 2015·2016 예시 문장(국문 있음).
  · web/data/findings_docs.json       — 사이트 공개 지적 문서. EMA NCR(EudraGMDP)·MHRA NCR 본문의 장·부속서 표기.

연결 규칙(확실할 때만 — 틀린 연결이 무연결보다 나쁘다):
  · MHRA 원자료 문단('4.8', '1.4(xiv)', 'Principle') → 그 조항 id. 꼬리 '(xiv)' 는 조항 안 항목(items).
    구간('1.10(i-xii)'·'12(1-4)')은 조항 전체로. 원문에 없는 문단은 장 단위 `unmapped` 로 남긴다(버리지 않는다).
  · ★Annex 1 은 문단에 잇지 않는다 — 2018·2019 자료의 문단 번호는 2008년판이고 eu_gmp.json 은 2022년 개정판이다.
    번호가 같아도 내용이 다르다. 장 단위 건수만 둔다.
  · MHRA 2015·2016 예시 문장은 장 표기뿐이다 — 조항 id 를 지어내지 않고 장 키(`eu_gmp/ch4`)에만 둔다.
  · EMA·MHRA NCR 본문은 'Annex 1'·'Chapter 4' 처럼 문서 단위로만 인용한다(12-16 실측: 문단 번호 0건) → 장 키에만.
    조항 문서 묶음(eu_gmp.json docs)에 없는 부속서(Annex 16 등)는 잇지 않고 보고서 `outside` 에만 센다.

형식(조항 가독성 팀과 12-16 합의, schema grm-clause-findings/v1):
  {"schema", "as_of", "sources": {키: {name, agency, years, url, note}},
   "clauses": {"eu_gmp/ch4/4-8": {"counts": [{"source": "mhra_xlsx", "years": "2018-2019",
                                               "critical", "major", "other", "inspections"}],
                                  "items": {"(xiv)": [같은 꼴]}},
               "eu_gmp/ch4": {"counts": [...], "cases": [{id, source, year, text, text_ko, doc_slug, url}],
                              "unmapped": [{"para", "critical", "major", "other"}]}},
   "report": {...}}
  합계는 화면이 계산한다(넣지 않는다). text 는 자르지 않는다.

사용:  py -3.12 -X utf8 clause_eu_findings.py [--check]   (--check: 파일과 다시 만든 결과가 다르면 종료 코드 1)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "web" / "data"
CLAUSES = DATA / "clauses" / "eu_gmp.json"
CASES = DATA / "deficiency_cases.json"
DOCS = DATA / "findings_docs.json"
OUT = DATA / "clauses" / "eu_gmp_findings.json"
SCHEMA = "grm-clause-findings/v1"

#: 문단 번호를 잇지 않는 문서 — 자료 연도의 판과 원문 판이 다르다(Annex 1: 2008년판 번호 ↔ 2022년 개정판).
NO_PARA_DOCS = {"annex1": "MHRA 2018·2019 자료의 Annex 1 문단 번호는 2008년판이라 2022년 개정판 조항에 잇지 않는다.",
                "annex13": "MHRA 2018·2019 자료의 문단 번호는 옛 Annex 13 기준 — 지금 원문(2022 시행 IMP 세부 지침)과 맞지 않아 문서 단위로만 센다."}
NCR_SOURCES = {"EU GMP NCR (EudraGMDP)": "ema_ncr", "MHRA GMP NCR": "mhra_ncr"}

_KEY_RE = re.compile(r"^EU GMP (Chapter|Annex) (\d{1,2})$")
_PARA_RE = re.compile(r"^\s*(Principle|\d{1,2}(?:\.\d{1,3}){0,2})\s*(\([^)]*\))?\s*$", re.I)
_RANGE_ITEM = re.compile(r"^\([^)]*-[^)]*\)$")
# 본문 인용: 'Annex 1'·'Annex1'·'Annex 11 of EU GMP'·'EU GMP Chapter 4'. 'Part II section 5' 는 범위 밖.
_TEXT_REF = re.compile(r"\b(Chapter|Annex)\s?(\d{1,2})\b(?!\s*(?:of\s+the\s+)?(?:manufactur\w+|marketing)\s+authori[sz]ation)")


def doc_key(kind: str, num: str) -> str:
    return ("ch" if kind == "Chapter" else "annex") + str(int(num))


def para_target(para: str) -> "tuple[str, str] | None":
    """MHRA 문단 표기 → (조항 slug, 항목 꼬리). 못 읽으면 None."""
    m = _PARA_RE.match(para or "")
    if not m:
        return None
    num, item = m.group(1), (m.group(2) or "").replace(" ", "")
    slug = "principle" if num.lower() == "principle" else num.replace(".", "-")
    if item and _RANGE_ITEM.match(item):
        item = ""                       # 구간 표기는 조항 전체 인용으로 본다
    return slug, item


def item_marker(text: str, item: str) -> str:
    """MHRA 항목 꼬리('(xiv)') → 원문 문단 머리에 실제로 적힌 표기('(xiv)'·'xiv)'·'xiv.'). 없으면 "".
    나란히 보기가 문단 머리 번호로 맞추므로 키는 원문 표기 그대로여야 한다."""
    core = item.strip("()").strip()
    if not core:
        return ""
    for para in (text or "").split("\n\n"):
        m = re.match(r"^(\(?" + re.escape(core) + r"[).])\s", para.strip())
        if m:
            return m.group(1)
    return ""


def _grade(r: dict[str, Any]) -> dict[str, int]:
    return {"critical": int(r.get("critical") or 0), "major": int(r.get("major") or 0),
            "other": int(r.get("other") or 0)}


def _add_count(bucket: dict[str, Any], row: dict[str, Any], with_insp: bool) -> None:
    g = _grade(row)
    if bucket:
        for k, v in g.items():
            bucket[k] += v
        if with_insp:
            bucket["inspections"] += int(row.get("insp") or 0)
    else:
        bucket.update({"source": "mhra_xlsx", "years": "2018-2019", **g})
        if with_insp:
            bucket["inspections"] = int(row.get("insp") or 0)


def build(clauses_obj: dict[str, Any], cases_obj: dict[str, Any], docs_obj: dict[str, Any]) -> dict[str, Any]:
    """순수 함수 — 같은 입력이면 같은 출력(now()·난수 0)."""
    ids = {c["id"] for c in clauses_obj["clauses"]}
    texts = {c["id"]: c.get("text") or "" for c in clauses_obj["clauses"]}
    doc_keys = [d["key"] for d in clauses_obj["docs"]]
    out: dict[str, dict[str, Any]] = {}
    outside: dict[str, int] = {}
    rep = {"mhra_xlsx_rows": 0, "mapped_rows": 0, "unmapped_rows": 0, "doc_only_rows": 0, "item_folded_rows": 0}

    def node(key: str) -> dict[str, Any]:
        return out.setdefault(key, {})

    # 1) MHRA 2018·2019 원자료 집계(장·문단·등급).
    doc_tot: dict[str, dict[str, Any]] = {}
    for r in cases_obj.get("clause_counts") or []:
        m = _KEY_RE.match(r.get("key") or "")
        if not m:
            continue
        dk = doc_key(m.group(1), m.group(2))
        n = sum(_grade(r).values())
        if dk not in doc_keys:
            outside[f"mhra_xlsx:{r['key']}"] = outside.get(f"mhra_xlsx:{r['key']}", 0) + n
            continue
        rep["mhra_xlsx_rows"] += n
        _add_count(doc_tot.setdefault(dk, {}), r, with_insp=False)
        tgt = para_target(r.get("para") or "") if dk not in NO_PARA_DOCS else None
        cid = f"eu_gmp/{dk}/{tgt[0]}" if tgt else ""
        if cid and cid in ids:
            rep["mapped_rows"] += n
            nd = node(cid)
            mark = item_marker(texts[cid], tgt[1]) if tgt[1] else ""
            if tgt[1] and not mark:
                rep["item_folded_rows"] += n     # 원문에 없는 항목 표기('(xiiii)' 등) — 조항 전체 인용으로 센다
            if mark:
                lst = nd.setdefault("items", {}).setdefault(mark, [{}])
                _add_count(lst[0], r, with_insp=False)
            else:
                cnt = nd.setdefault("counts", [{}])
                _add_count(cnt[0], r, with_insp=False)
        else:
            rep["doc_only_rows" if (dk in NO_PARA_DOCS or not r.get("para")) else "unmapped_rows"] += n
            if dk not in NO_PARA_DOCS and r.get("para"):
                node(f"eu_gmp/{dk}").setdefault("unmapped", []).append({"para": r["para"], **_grade(r)})
    # 항목만 있고 조항 전체 행이 없는 조항도 조항 합계를 갖게 — 화면이 합계를 계산하므로 여기선 그대로 둔다.
    for dk, tot in doc_tot.items():
        node(f"eu_gmp/{dk}").setdefault("counts", []).append(tot)

    # 2) MHRA 2015·2016 예시 문장 — 장 단위.
    src_meta = cases_obj.get("sources") or {}
    for c in cases_obj.get("cases") or []:
        if not str(c.get("src") or "").startswith("mhra:trend_"):
            continue
        for k in c.get("keys") or []:
            m = _KEY_RE.match(k)
            if not m:
                continue
            dk = doc_key(m.group(1), m.group(2))
            if dk not in doc_keys:
                outside[f"mhra_examples:{k}"] = outside.get(f"mhra_examples:{k}", 0) + 1
                continue
            node(f"eu_gmp/{dk}").setdefault("cases", []).append({
                "id": c["id"], "source": "mhra_examples", "year": c.get("year"),
                "text": c.get("text") or "", "text_ko": c.get("text_ko") or "", "doc_slug": "",
                "url": (src_meta.get(c["src"]) or {}).get("url") or "", "locator": c.get("loc") or ""})

    # 3) EMA·MHRA NCR 공개 문서 — 본문의 장·부속서 표기(문서 단위).
    ncr_n: dict[str, dict[str, int]] = {}
    for d in docs_obj.get("documents") or []:
        src = NCR_SOURCES.get(d.get("source") or "")
        if not src:
            continue
        for f in d.get("findings") or []:
            text = (f.get("text_orig") or "").strip()
            hit = sorted({doc_key(m.group(1).title(), m.group(2)) for m in _TEXT_REF.finditer(text)})
            for dk in hit:
                if dk not in doc_keys:
                    outside[f"{src}:{dk}"] = outside.get(f"{src}:{dk}", 0) + 1
                    continue
                key = f"eu_gmp/{dk}"
                ncr_n.setdefault(key, {}).setdefault(src, 0)
                ncr_n[key][src] += 1
                node(key).setdefault("cases", []).append({
                    "id": f.get("finding_id") or "", "source": src, "year": int((d.get("published_date") or "0")[:4] or 0),
                    "date": d.get("published_date") or "", "firm": d.get("firm_name") or "",
                    "text": text, "text_ko": (f.get("text_ko") or "").strip(),
                    "doc_slug": d.get("slug") or "", "url": d.get("evidence_url") or ""})
    for key, by in ncr_n.items():
        for src, n in sorted(by.items()):
            node(key).setdefault("counts", []).append({"source": src, "n": n})

    # 정렬 — 결정론. 사례: 최신 연도 먼저 → id. 키: eu_gmp.json 순서(문서 → 조항), 문서 키는 그 문서 조항들 앞.
    order = {cid: i for i, cid in enumerate(c["id"] for c in clauses_obj["clauses"])}
    dpos = {dk: i for i, dk in enumerate(doc_keys)}

    def okey(k: str) -> tuple:
        parts = k.split("/")
        return (dpos.get(parts[1], 99), 0 if len(parts) == 2 else 1, order.get(k, 10 ** 6))
    for v in out.values():
        if "cases" in v:
            v["cases"].sort(key=lambda c: (-(c.get("year") or 0), c.get("date") or "", c["id"]))
        if "unmapped" in v:
            v["unmapped"].sort(key=lambda u: u["para"])
        if "items" in v:
            v["items"] = dict(sorted(v["items"].items()))
    clauses_out = {k: out[k] for k in sorted(out, key=okey)}

    by_doc = {}
    for dk in doc_keys:
        v = clauses_out.get(f"eu_gmp/{dk}") or {}
        cs = v.get("cases") or []
        by_doc[dk] = {
            "findings": len(cs),        # 지적 문장(사례) 수 — 노출 기준(10건)은 이 수로 본다
            "mhra_examples": sum(1 for c in cs if c["source"] == "mhra_examples"),
            "ema_ncr": sum(1 for c in cs if c["source"] == "ema_ncr"),
            "mhra_ncr": sum(1 for c in cs if c["source"] == "mhra_ncr"),
            "mhra_xlsx": sum(sum(x.get(g, 0) for g in ("critical", "major", "other"))
                             for x in v.get("counts") or [] if x.get("source") == "mhra_xlsx"),
            "clauses_with_counts": sum(1 for k in clauses_out if k.startswith(f"eu_gmp/{dk}/")),
        }
    return {
        "schema": SCHEMA,
        "as_of": max(str((cases_obj.get("measured_on") or "")), str(docs_obj.get("measured_on") or "")[:10]),
        "sources": {
            "mhra_xlsx": {"name": "MHRA GMP inspection deficiency data 2018·2019", "agency": "MHRA",
                          "years": "2018-2019",
                          "url": [(src_meta.get(k) or {}).get("url") for k in
                                  ("mhra:2018_deficiency_data", "mhra:2019_deficiency_data")],
                          "note": "장·문단별 인용 행 수(Critical·Major·Other). 조항 안 항목(items) 키는 원문 문단 머리 표기 그대로. "
                                  "Annex 1 은 2008년판 번호라 문단에 잇지 않음."},
            "mhra_examples": {"name": "MHRA GMP inspection deficiency data trending 2015·2016 (예시 문장)",
                              "agency": "MHRA", "years": "2015-2016",
                              "url": [(src_meta.get(k) or {}).get("url") for k in ("mhra:trend_2015", "mhra:trend_2016")],
                              "note": "장 단위 표기만 있음 — 장 키에만 둔다."},
            "ema_ncr": {"name": "EudraGMDP GMP non-compliance reports", "agency": "EMA", "years": "공개일 기준",
                        "url": "https://eudragmdp.ema.europa.eu/", "note": "본문의 장·부속서 표기(문서 단위)."},
            "mhra_ncr": {"name": "MHRA GMP non-compliance reports", "agency": "MHRA", "years": "공개일 기준",
                         "url": "https://cms.mhra.gov.uk/mhra/gmdp", "note": "12-16 실측: 장·부속서 표기 0건."},
        },
        "clauses": clauses_out,
        "report": {**rep, "by_doc": by_doc, "outside": dict(sorted(outside.items())),
                   "no_para_docs": NO_PARA_DOCS},
    }


def _load(p: Path) -> dict[str, Any]:
    return json.loads(p.read_text(encoding="utf-8"))


def render() -> str:
    return json.dumps(build(_load(CLAUSES), _load(CASES), _load(DOCS)), ensure_ascii=False, indent=1) + "\n"


def main(argv: "list[str] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    text = render()
    if a.check:
        same = OUT.is_file() and OUT.read_text(encoding="utf-8") == text
        print("eu_gmp_findings.json:", "최신" if same else "다시 만들어야 함")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8", newline="\n")
    rep = json.loads(text)["report"]
    print(json.dumps({k: v for k, v in rep.items() if k != "no_para_docs"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
