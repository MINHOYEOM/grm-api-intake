#!/usr/bin/env python3
"""핵심 기준 조항 원문 → 조항 단위 정적 데이터(`web/data/clauses/*.json`).

왜: 자료실 554건은 제목·링크뿐이고, 지적과 연결된 '근거 조항'도 번호뿐이다. "근거가 뭐냐"에
답하려면 조항 문장이 있어야 한다(GRM_DB빈칸점검_2026-11-15 §3-6·순서 3).

저장 위치는 **DB 가 아니라 레포의 정적 파일**이다 — 무료 Nano DB 는 용량·IO 여유가 작다.
원문은 **자르지 않는다**(줄이는 건 화면의 일). 국문 번역은 이 도구가 하지 않는다 — 번역 대기
목록(`translation_queue.json`)만 남기고, 번역은 구독 경로(Codex 배치)가 나중에 한다.

첫 묶음(원천 · 공개 원문 · 이용 조건은 web/data/clauses/SOURCES.md):
  · cfr21   — 21 CFR Part 210·211·600·601·606·610, eCFR 공개 API(XML). 미국 연방정부 저작물 → 공중 영역.
  · eu_gmp  — EudraLex Vol.4 Part I 1~9장 + Annex 1(PDF). EC 재이용 결정 2011/833/EU → 출처 표시 조건 재이용 허용.
  · ich     — ICH Q7·Q9(R1)·Q10(PDF). ICH 법적 고지 → 저작권 표시 조건 복제 허용, 변경·번역은 표시.

사용:
    py -3.12 -X utf8 clause_text_collect.py --download-dir <임시폴더> [--only cfr21,eu_gmp,ich]
    (네트워크: ecfr.gov · health.ec.europa.eu · database.ich.org. 비용 0.)
★파일 이름을 `library_collect_*` 로 짓지 않는다 — library_staging_build.py 가 그 접두어를 자료실 플러그인으로
자동 발견하고 LIBRARY_SOURCE 계약이 없으면 주간 자료실 갱신 전체가 예외로 멈춘다.
PDF 파싱은 PyMuPDF(requirements.txt 고정판). 파서(순수 함수)는 줄 목록만 받으므로 테스트는 PDF 없이 돈다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "web" / "data" / "clauses"
SCHEMA = "grm-clause-text/v1"
UA = "Mozilla/5.0 (compatible; GRM-clause-text/1.0)"

ECFR_DATE = "2026-11-12"  # eCFR titles.json 의 title 21 up_to_date_as_of (수집 시점에 갱신)

CFR_PARTS = {
    "210": "Current Good Manufacturing Practice in Manufacturing, Processing, Packing, or Holding of Drugs; General",
    "211": "Current Good Manufacturing Practice for Finished Pharmaceuticals",
    # [2026-11-16 Part 600 묶음] 생물의약품 — 총칙·허가·혈액 CGMP·일반 기준.
    "600": "Biological Products: General",
    "601": "Licensing",
    "606": "Current Good Manufacturing Practice for Blood and Blood Components",
    "610": "General Biological Products Standards",
    # [2026-11-16 나머지 묶음] PET 의약품 CGMP · 세포·조직 제품 · 복합제품.
    "212": "Current Good Manufacturing Practice for Positron Emission Tomography Drugs",
    "1271": "Human Cells, Tissues, and Cellular and Tissue-Based Products",
    "4": "Regulation of Combination Products",
}

EU_DOCS = [  # (key, code, chapter_no, title, url) — url 은 자료실 eu_gmp.json 과 같은 공식 PDF
    ("ch1", "EU GMP Part I, Chapter 1", 1, "Pharmaceutical Quality System",
     "https://health.ec.europa.eu/document/download/e458c423-f564-4171-b344-030a461c567f_en?filename=vol4-chap1_2013-01_en.pdf"),
    ("ch2", "EU GMP Part I, Chapter 2", 2, "Personnel",
     "https://health.ec.europa.eu/document/download/11f4f8e6-a6e9-4897-afe3-f21e1dc56cb8_en?filename=2014-03_chapter_2.pdf"),
    ("ch3", "EU GMP Part I, Chapter 3", 3, "Premises and Equipment",
     "https://health.ec.europa.eu/document/download/18d76565-137b-41d2-a602-794527f708c1_en?filename=chapter_3.pdf"),
    ("ch4", "EU GMP Part I, Chapter 4", 4, "Documentation",
     "https://health.ec.europa.eu/document/download/104b3eb8-81a7-4858-9419-cb06562adb66_en?filename=chapter4_01-2011_en.pdf"),
    ("ch5", "EU GMP Part I, Chapter 5", 5, "Production",
     "https://health.ec.europa.eu/document/download/4a1fdb4f-6f6f-49c4-b264-8056e5bbe078_en?filename=chapter_5.pdf"),
    ("ch6", "EU GMP Part I, Chapter 6", 6, "Quality Control",
     "https://health.ec.europa.eu/document/download/c74c8720-27bf-4252-808f-d65a206a90bb_en?filename=2014-11_vol4_chapter_6.pdf"),
    ("ch7", "EU GMP Part I, Chapter 7", 7, "Outsourced Activities",
     "https://health.ec.europa.eu/document/download/58b5106a-cf6f-4352-9dca-1caf5d27d97e_en?filename=vol4-chap7_2012-06_en.pdf"),
    ("ch8", "EU GMP Part I, Chapter 8", 8, "Complaints, Quality Defects and Product Recalls",
     "https://health.ec.europa.eu/document/download/b1eb2292-cb0d-4e3f-aea9-e3fe79faf6e3_en?filename=2014-08_gmp_chap8.pdf"),
    ("ch9", "EU GMP Part I, Chapter 9", 9, "Self Inspection",
     "https://health.ec.europa.eu/document/download/07195808-d02e-4d7a-b8f4-f84a83278b62_en?filename=cap9_en.pdf"),
    ("annex1", "EU GMP Annex 1", None, "Manufacture of Sterile Medicinal Products",
     "https://health.ec.europa.eu/document/download/e05af55b-38e9-42bf-8495-194bbf0b9262_en?filename=20220825_gmp-an1_en_0.pdf"),
    # [2026-12-16 EU GMP 조항팀 3차] Annex 2·3·6 — MHRA 2018·2019 원자료 인용 15·10·24회. 번호 순서대로.
    ("annex2", "EU GMP Annex 2", None, "Manufacture of Biological Active Substances and Medicinal Products for Human Use",
     "https://health.ec.europa.eu/document/download/380fdf24-8a1e-4f65-809b-e08d990d5f9e_en?filename=2018_annex2_en.pdf"),
    ("annex3", "EU GMP Annex 3", None, "Manufacture of Radiopharmaceuticals",
     "https://health.ec.europa.eu/document/download/bf281e1f-4897-469a-ba60-18d867b14a94_en?filename=2008_09_annex3_en.pdf"),
    ("annex6", "EU GMP Annex 6", None, "Manufacture of Medicinal Gases",
     "https://health.ec.europa.eu/document/download/b9dfcd18-73d2-45f8-a3a7-e4558fdc2d58_en?filename=2009_07_annex6.pdf"),
    # [12-18 w4] Annex 7 — 2008-09 판. 수의 부속서 4·5 는 EudraLex 4권 목록에서 빠졌다(수의 GMP 는 (EU) 2025/2091).
    ("annex7", "EU GMP Annex 7", None, "Manufacture of Herbal Medicinal Products",
     "https://health.ec.europa.eu/document/download/fd318dd6-2404-4e67-82b0-2324825e4d90_en?filename=vol4_an7_2008_09_en.pdf"),
    # [2026-12-16 EU GMP 조항팀 2차] Annex 8 — MHRA 2018·2019 원자료 인용 86회. 번호 순서대로 Annex 11 앞.
    ("annex8", "EU GMP Annex 8", None, "Sampling of Starting and Packaging Materials",
     "https://health.ec.europa.eu/document/download/22d03c04-8512-4336-89dd-556771fca388_en?filename=anx08_en.pdf"),
    # [3차] Annex 9 — 인용 9회.
    ("annex9", "EU GMP Annex 9", None, "Manufacture of Liquids, Creams and Ointments",
     "https://health.ec.europa.eu/document/download/3db7d485-61e2-4f61-a16a-82a6dbf0e914_en?filename=anx09_en.pdf"),
    # [12-18 w4] Annex 10.
    ("annex10", "EU GMP Annex 10", None, "Manufacture of Pressurised Metered Dose Aerosol Preparations for Inhalation",
     "https://health.ec.europa.eu/document/download/2a19f8d5-cc25-44ea-9296-d38e3a6c278c_en?filename=anx10_en.pdf"),
    # [2026-12-16 EU GMP 조항팀] Annex 11·15 — 자료실 eu_gmp.json 과 같은 공식 PDF. MHRA 2018·2019 원자료 인용
    # 439·1,083회. 두 문서는 '3 Suppliers…'(점 없음)·'3. QUALIFICATION STAGES … SYSTEMS.'(끝 마침표) 꼴이 섞여
    # top_mode "any" + Principle 절 + 대문자 절 제목 끝 마침표 제거(EU_ANNEX_ANY)로 쪼갠다.
    ("annex11", "EU GMP Annex 11", None, "Computerised Systems",
     "https://health.ec.europa.eu/document/download/8d305550-dd22-4dad-8463-2ddb4a1345f1_en?filename=annex11_01-2011_en.pdf"),
    # [2026-12-17 EU GMP 조항팀 w3] Annex 12·14·17 — 자료실 eu_gmp.json 과 같은 공식 PDF.
    ("annex12", "EU GMP Annex 12", None, "Use of Ionising Radiation in the Manufacture of Medicinal Products",
     "https://health.ec.europa.eu/document/download/363e435b-23cf-4cb3-9c74-322addb81340_en?filename=anx12_en.pdf"),
    # [4차] Annex 13 — MHRA 인용 102회. EudraLex 의 Annex 13 은 2022-01-31 부터 임상시험용 의약품 GMP 세부 지침이
    # 대신한다(아래 문서). MHRA 2018·2019 문단 번호는 옛 Annex 13 기준이라 문서 단위로만 센다(clause_eu_findings NO_PARA_DOCS).
    ("annex13", "EU GMP Annex 13", None, "Detailed Commission Guidelines on GMP for Investigational Medicinal Products",
     "https://health.ec.europa.eu/document/download/a0b206a0-5788-406b-9e20-e0525b16e712_en?filename=guideline_adopted_1_en_act_part1_v3.pdf"),
    ("annex14", "EU GMP Annex 14", None, "Manufacture of Medicinal Products Derived from Human Blood or Plasma",
     "https://health.ec.europa.eu/document/download/a28a88b2-d510-40c6-a40d-c1989819e13e_en?filename=annex14_rev30-03_2011_en.pdf"),
    ("annex15", "EU GMP Annex 15", None, "Qualification and Validation",
     "https://health.ec.europa.eu/document/download/7c6c5b3c-4902-46ea-b7ab-7608682fb68d_en?filename=2015-10_annex15.pdf"),
    # [2026-12-16 EU GMP 조항팀 2차] Annex 16 — MHRA 2018·2019 원자료 인용 276회(범위 밖 1위). 자료실과 같은 PDF.
    ("annex16", "EU GMP Annex 16", None, "Certification by a Qualified Person and Batch Release",
     "https://health.ec.europa.eu/document/download/20c41532-33d5-4635-ae80-8735d3d09fe0_en?filename=v4_an16_201510_en.pdf"),
    ("annex17", "EU GMP Annex 17", None, "Real Time Release Testing and Parametric Release",
     "https://health.ec.europa.eu/document/download/78d31fc9-760f-4fe9-9ccd-95595ef48a71_en?filename=2018_annex17_en.pdf"),
    # [3차] Annex 19 — 인용 16회. [12-18] 개정판 C(2026) 4135(2026-06-23 채택, 2026-09-24 적용)으로 교체.
    # 옛 2005년판: …/b9b0cf46-07a6-4243-b801-446ccfcd2d72_en?filename=2005_12_14_annex19_en.pdf
    ("annex19", "EU GMP Annex 19", None, "Reference and Retention Samples",
     "https://health.ec.europa.eu/document/download/831d392e-bcc4-4552-8011-2b724b8655de_en?filename=c2026-4135_en_act_en.pdf"),
    # [12-18 w4] Annex 21 — 2022-08-21 시행 신설 부속서. EudraLex 4권 쪽의 링크가 ec.europa.eu 호스트다.
    ("annex21", "EU GMP Annex 21", None, "Importation of Medicinal Products",
     "https://ec.europa.eu/health/document/download/e2ddfe65-7b4e-4765-b71b-4681772d2949_en"),
]
#: 번호 꼴이 섞인 부속서 — top_mode "any", 'Principle' 절 사용, 대문자 절 제목의 끝 마침표를 뗀다.
EU_ANNEX_ANY = ("annex11", "annex15", "annex16", "annex8", "annex2", "annex3", "annex6", "annex9", "annex19", "annex13",
               "annex12", "annex14", "annex17", "annex7", "annex10", "annex21")
_GLOSSARY_JOINED = re.compile(r"^Glossary\s+(\S.*)$", re.S)
#: [12-16 3차] 줄바꿈 하이픈을 가르는 새 문서. 'com-\npetent' 처럼 음절 사이에서 끊긴 하이픈은 빼고,
#: 'on-\ngoing' 처럼 원래 붙어 있는 하이픈은 남긴다 — 판정은 커밋된 조항 말뭉치(아래 _resolve_soft).
EU_DEHYPHEN = ("annex2", "annex3", "annex6", "annex9", "annex19", "annex12", "annex14", "annex17",
               "annex7", "annex10", "annex21")
SOFT = "\u00ad"
_MARK_SOFT = [False]
#: [12-16] Annex 16 — 번호 없는 머리 절(적용 범위·일반 원칙)과 'Appendix I·II' 부록. 이 문서에만 켠다.
EU_NAMED_LEAD = {"annex16": ("Scope", "General principles"), "annex2": ("Scope",), "annex13": ("INTRODUCTION",),
                 "annex14": ("Glossary",),
                 "annex12": ("Note", "Introduction")}
EU_APPENDIX_WORD = ("annex16", "annex14")
#: [12-17 w3] 목차가 있는 부속서 — 본문이 시작하는 문단 글자. 그 앞은 front_matter 로 간다.
#: [12-17 w3] 원칙(Principle)을 번호 절 '1. Principle' 로 둔 부속서 — 목차 줄에서 Principle 절을 따로 세우지 않는다.
EU_NO_PRINCIPLE = ("annex17",)
EU_BODY_START = {"annex14": "Glossary", "annex17": "1. Principle"}
APPENDIX_WORD = re.compile(r"^(Appendix [IVX]+|Addendum)$")
#: [12-18 w4] 옛 부속서 PDF 의 쪽 머리 'I Annex 8 Sampling of … ______' — 원문 본문이 아니라 쪽 장식이다.
#: 앞 조항 본문에 붙어 국문 번역에까지 옮겨졌다(annex8/3). 밑줄 5개 이상으로 끝나는 이 꼴만 뺀다.
_EU_RUNNING_HEAD = re.compile(r"^I?\s*Annex \d{1,2} .+ _{5,}$")
# '2. RELYING ON … , E.G. AUDITS In some cases …' — 대문자 절 제목 안에 'E.G.' 처럼 마침표가 있어 _UPPER_HEAD 로 못 뗀다.
_A16_HEAD = re.compile(r"^(\d\.\s+[A-Z][A-Z ,.()\-]+?[A-Z])\s+(?=[A-Z][a-z])(.*)$", re.S)
_UPPER_HEAD_DOT = re.compile(r"^(\d{1,2}\.?\s+[A-Z][A-Z0-9 ,/()\-–&]{3,88}[A-Z)])\.$")

ICH_DOCS = [  # (key, code, title, url)
    ("q7", "ICH Q7", "Good Manufacturing Practice Guide for Active Pharmaceutical Ingredients",
     "https://database.ich.org/sites/default/files/Q7%20Guideline.pdf"),
    ("q9", "ICH Q9(R1)", "Quality Risk Management",
     "https://database.ich.org/sites/default/files/ICH_Q9%28R1%29_Guideline_Step4_2025_0115_0.pdf"),
    ("q10", "ICH Q10", "Pharmaceutical Quality System",
     "https://database.ich.org/sites/default/files/Q10%20Guideline.pdf"),
]

SOURCES: dict[str, dict[str, Any]] = {
    "cfr21": {
        "title": "21 CFR Part 210·211 (CGMP) · Part 600·601·606·610 (Biologics) · Part 212 (PET) · Part 1271 (HCT/Ps) · Part 4 (Combination Products)",
        "publisher": "U.S. Office of the Federal Register / GPO — eCFR",
        "url": "https://www.ecfr.gov/current/title-21/chapter-I/subchapter-C",
        "api": "https://www.ecfr.gov/api/versioner/v1/full/{date}/title-21.xml?part={part}",
        "license": "U.S. federal government work — public domain (17 U.S.C. §105). "
                   "eCFR is an editorial compilation, not an official legal edition of the CFR.",
        "license_url": "https://www.ecfr.gov/reader-aids/understanding-the-ecfr/what-is-the-ecfr",
        "full_text": True,
    },
    "eu_gmp": {
        "title": "EudraLex Volume 4 — EU GMP Part I (Chapters 1–9) and Annexes 1, 11, 15",
        "publisher": "European Commission, DG SANTE",
        "url": "https://health.ec.europa.eu/medicinal-products/eudralex/eudralex-volume-4_en",
        "license": "© European Union. Reuse is authorised provided the source is acknowledged "
                   "(Commission Decision 2011/833/EU on the reuse of Commission documents).",
        "license_url": "https://commission.europa.eu/legal-notice_en",
        "full_text": True,
    },
    "ich": {
        "title": "ICH Q7, Q9(R1), Q10",
        "publisher": "International Council for Harmonisation (ICH)",
        "url": "https://www.ich.org/page/quality-guidelines",
        "license": "© ICH. Per the legal notice in each guideline, the document may be used, reproduced "
                   "and distributed provided ICH's copyright is acknowledged; any adaptation or "
                   "translation must be labelled as such and must not imply ICH endorsement.",
        "license_url": "https://www.ich.org/page/quality-guidelines",
        "full_text": True,
    },
}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


#: Symbol 글꼴 글머리(사용자 정의 영역 코드포인트) → 일반 글머리. 글자는 바꾸지 않고 기호만.
_PUA_BULLETS = str.maketrans({"": "•", "": "▪", "": "•", "": "•",
                              "": "•", "": "-", "": "•"})


def _ws(s: str) -> str:
    return re.sub(r"[ \t ]+", " ", (s or "").translate(_PUA_BULLETS)).strip()


# ── eCFR XML ────────────────────────────────────────────────────────────────


def _itertext(el: ET.Element) -> str:
    return _ws("".join(el.itertext()))


# eCFR 화면이 조문 앞에 붙이는 개정 예고 링크 문구 — 조문이 아니다. 본문에서 빼고 출처 주석에 둔다(버리지 않는다).
_ECFR_AMENDMENT_LINK = re.compile(r"Link to an? (?:amendment|correction|delay)[^\n]* published at \d+ FR \d+, [^\n]+\.")


def ecfr_table(el: ET.Element) -> dict[str, Any]:
    """eCFR TABLE → {"rows": [[칸]], "head": 머리 행 수}. 빈 칸도 자리로 남긴다 — 지우면 뒤 칸이 앞 열로 밀려 읽힌다."""
    rows = []
    for tr in el.iter("TR"):
        row = []
        for td in tr:
            if td.tag not in ("TH", "TD"):
                continue
            cell: dict[str, Any] = {"t": _itertext(td).replace("\n", " ")}
            for key, attr in (("cs", "colspan"), ("rs", "rowspan")):
                if int(td.get(attr) or 1) > 1:
                    cell[key] = int(td.get(attr))
            row.append(cell)
        rows.append(row)
    return {"rows": rows, "head": sum(1 for h in el.iter("THEAD") for _ in h.iter("TR"))}


def parse_ecfr_part(xml_text: str, part: str) -> list[dict[str, Any]]:
    """eCFR versioner XML(DIV5 PART) → 섹션(DIV8) 목록. 문단은 원문 순서·문구 그대로.

    표(TABLE)는 한 문단(table_text)으로 두고 칸은 `tables` 에 — 화면이 같은 자리에 표를 그린다.
    문단 요소(P·FP·NOTE·EXTRACT 안의 P 등)는 '\n\n' 으로, 출처(CITA)는 `source_note` 로 따로 둔다."""
    root = ET.fromstring(xml_text)
    out: list[dict[str, Any]] = []
    for sub in [root] + list(root.iter("DIV6")):
        pass
    subpart_of: dict[int, str] = {}
    for div6 in root.iter("DIV6"):
        head = div6.find("HEAD")
        label = _itertext(head) if head is not None else ""
        for d8 in div6.iter("DIV8"):
            subpart_of[id(d8)] = label
    for d8 in root.iter("DIV8"):
        num = d8.get("N") or ""
        head_el = d8.find("HEAD")
        head = _itertext(head_el) if head_el is not None else ""
        title = re.sub(r"^§\s*" + re.escape(num) + r"\s*", "", head).strip()
        paras: list[str] = []
        notes: list[str] = []
        tables: list[dict[str, Any]] = []
        for child in d8:
            if child.tag == "HEAD":
                continue
            if child.tag == "CITA":
                notes.append(_itertext(child))
                continue
            if child.tag in ("P", "FP", "HD1", "HD2", "HD3"):
                t = _itertext(child)
                if t:
                    paras.append(t)
                continue
            # NOTE·EXTRACT·GPOTABLE·EDNOTE 등: 안쪽 문단 단위로 원문 그대로.
            # 옛 표 행(ROW)은 칸을 줄바꿈으로 잇는다 — 빈 칸이 만든 연속 줄바꿈은 하나로(문단 구분 '\n\n' 과
            # 섞이면 빈 문단이 생긴다). 글자는 바꾸지 않는다.
            in_table = {id(x) for t in child.iter("TABLE") for tr in t.iter("TR") for x in tr.iter()}
            inner = []
            for p in child.iter():
                if p.tag == "TABLE" and next(p.iter("TR"), None) is not None:
                    # 표 제목(CAPTION 의 P)은 표보다 먼저 나와야 한다 — 문서 순서로는 표 안에 있다.
                    cap = [t for c in p.iter("CAPTION") for x in c.iter("P") if (t := _itertext(x))]
                    in_table |= {id(x) for c in p.iter("CAPTION") for x in c.iter()}
                    table = ecfr_table(p)
                    inner += cap
                    tables.append({"at": len(paras) + len(inner), **table})
                    inner.append(table_text(table["rows"]))
                elif p.tag in ("P", "FP", "HED", "ROW") and id(p) not in in_table:
                    t = re.sub(r"\n{2,}", "\n", _itertext(p)).strip()
                    if t:
                        inner.append(t)
            if not inner:
                t = _itertext(child)
                inner = [t] if t else []
            paras.extend(inner)
        notes += [t for t in paras if _ECFR_AMENDMENT_LINK.fullmatch(t)]
        for t in tables:      # 표 앞에서 예고 문구를 빼면 자리도 당긴다
            t["at"] -= sum(1 for p in paras[:t["at"]] if _ECFR_AMENDMENT_LINK.fullmatch(p))
        paras = [t for t in paras if not _ECFR_AMENDMENT_LINK.fullmatch(t)]
        text = "\n\n".join(paras)
        reserved = not text and "[Reserved]" in head
        out.append({
            "doc": part,
            "number": num,
            "code": f"21 CFR {num}",
            "title": title,
            "path": [p for p in (f"21 CFR Part {part}", subpart_of.get(id(d8), "")) if p],
            "text": text,
            "notes": notes,
            "tables": tables,
            "reserved": reserved,
            "url": f"https://www.ecfr.gov/current/title-21/part-{part}/section-{num}",
        })
    return out


# ── PDF → 줄 → 조항 (순수 함수: 줄 목록만 받는다) ─────────────────────────────


@dataclass
class Line:
    page: int
    y0: float
    y1: float
    x0: float
    size: float
    text: str
    small: bool = False  # 본문보다 작은 글씨(각주 영역)
    x1: float = 0.0



def pdf_page_dict(page: Any) -> dict[str, Any]:
    """page.get_text("dict") 와 같되, 밑줄을 그어 만든 부등호('>' 아래 가로선)를 '≥'·'≤' 로 읽는다.
    글자만 뽑으면 선이 사라져 '이상'이 '초과'로 바뀐다(FDA 무균공정 가이던스 표 1 의 0.5 µm)."""
    out = page.get_text("dict")
    spans = [s for b in out["blocks"] for ln in b.get("lines", ()) for s in ln["spans"] if re.search(r"[<>]", s["text"])]
    if not spans:
        return out
    # 글자 하나 너비의 선만 — 문장 밑줄이나 표의 칸 선은 부등호의 일부가 아니다.
    bars = [d["rect"] for d in page.get_drawings() if d["rect"].height < 2 and 2 < d["rect"].width < 14]
    for b in page.get_text("rawdict")["blocks"]:
        for ch in (c for ln in b.get("lines", ()) for s in ln["spans"] for c in s["chars"] if c["c"] in "<>"):
            x0, y0, x1, y1 = ch["bbox"]
            if not any(r.x0 <= x0 + 1.5 and r.x1 >= x1 - 1.5 and r.width < (x1 - x0) * 1.6
                       and (y0 + y1) / 2 < r.y0 < y1 + 1.5 for r in bars):
                continue
            for s in spans:
                sx0, sy0, sx1, sy1 = s["bbox"]
                if sx0 - 0.5 <= x0 and x1 <= sx1 + 0.5 and sy0 - 0.5 <= y0 and y1 <= sy1 + 0.5:
                    s.setdefault("_signs", []).append((x0, ch["c"]))
    for s in spans:
        if "_signs" not in s:
            continue
        marks = s.pop("_signs")
        at = [(c["bbox"][0], c["c"]) for b in page.get_text("rawdict")["blocks"] for ln in b.get("lines", ())
              for t in ln["spans"] if t["bbox"] == s["bbox"] for c in t["chars"] if c["c"] in "<>"]
        it = iter(at)
        s["text"] = re.sub(r"[<>]", lambda m: {"<": "≤", ">": "≥"}[m[0]] if next(it, None) in marks else m[0], s["text"])
    return out


def pdf_lines(path: Path) -> list[Line]:
    """PyMuPDF 로 줄을 읽는다. 같은 페이지·같은 기준선(±2pt)의 줄은 x 순서로 합친다
    (ICH Q7 은 조항 번호와 본문이 다른 텍스트 블록에 같은 높이로 놓여 있다).
    머리말·꼬리말(페이지 위아래 8% 안에서 여러 쪽에 반복되는 줄·쪽번호)은 버린다.
    위첨자 각주 번호는 `[n]` 으로 남긴다(원문 보존)."""
    import fitz  # PyMuPDF — 수집 때만 필요

    doc = fitz.open(str(path))
    raw: list[Line] = []
    for pno, page in enumerate(doc):
        h = page.rect.height
        for b in pdf_page_dict(page)["blocks"]:
            if b.get("type"):
                continue
            for ln in b["lines"]:
                spans = [s for s in ln["spans"] if s["text"]]
                if not spans:
                    continue
                main = max(spans, key=lambda s: len(s["text"].strip()))["size"]
                parts = []
                for s in spans:
                    t = s["text"]
                    if (s["flags"] & 1) and s["size"] < main * 0.85 and t.strip().isdigit():
                        t = f"[{t.strip()}]"
                    elif (s["flags"] & 1) and s["size"] < main * 0.85:
                        t = raised_minus("".join(parts), t)
                    parts.append(t)
                text = "".join(parts)
                if not text.strip():
                    continue
                # [12-16] 줄 번호를 왼쪽 여백에 찍은 문서(EU IMP 지침) — 여백의 숫자만 있는 줄은 본문이 아니다.
                if _MARGIN_LINE_NO[0] and ln["bbox"][2] < _MARGIN_LINE_NO[0] and text.strip().isdigit():
                    continue
                raw.append(Line(pno, ln["bbox"][1], ln["bbox"][3], ln["bbox"][0], main, text,
                                x1=ln["bbox"][2]))
        raw.append(Line(pno, h, h, 0, 0, "\x00PAGE_END"))  # 쪽 높이 표지
    return finalize_lines(raw)


#: [12-18] 개정판으로 원문을 바꾼 문서 — 문서 페이지의 판 표기에 개정 이력(옛 판 → 개정판·적용일)을 남긴다.
#: 적용일은 EudraLex 4권 목록의 표기('revised, applicable as of 24 September 2026')와 문서 머리의 채택일·시행 규정(공표 후 3개월).
EU_VERSION_NOTE = {
    "annex19": "Revised version C(2026) 4135 (adopted 23.6.2026), applicable as of 24 September 2026 — "
               "replaces the 2005 version (14 December 2005)",
}
#: [12-18] 같은 기준선 병합을 x 순서로 하는 문서(절 번호를 왼쪽 칸에 1pt 낮게 찍은 Annex 19 개정판).
_X_ORDER_MERGE = [False]
EU_X_ORDER = ("annex19",)


def finalize_lines(raw: list[Line]) -> list[Line]:
    """머리말·꼬리말 제거 → 같은 기준선 병합 → 각주(작은 글씨·쪽 하단) 표시. 순수 함수."""
    heights = {l.page: l.y0 for l in raw if l.text == "\x00PAGE_END"}
    lines = [l for l in raw if l.text != "\x00PAGE_END"]
    pages = sorted({l.page for l in lines})
    n_pages = max(1, len(pages))

    def edge(l: Line) -> bool:
        h = heights.get(l.page) or 842.0
        return l.y1 < h * 0.10 or l.y0 > h * 0.90

    def norm(t: str) -> str:
        return re.sub(r"\d+", "#", _ws(t)).lower()

    rep = Counter(norm(l.text) for l in lines if edge(l))

    def margin_no(l: Line) -> bool:
        # [12-18 Annex 19 개정판] 절 번호('1.'·'1.1')를 왼쪽 여백 칸에 따로 찍은 문서 — 쪽 위 8% 안이라도 같은
        # 기준선 오른쪽에 본문 줄이 있으면 쪽 머리가 아니라 그 줄의 번호다.
        return bool(re.fullmatch(r"\d{1,2}(\.\d{1,2})*\.?", _ws(l.text))) and any(
            o is not l and o.page == l.page and abs(o.y0 - l.y0) <= 2.0 and o.x0 > l.x0 for o in lines)

    keep = []
    for l in lines:
        t = _ws(l.text)
        if edge(l) and not margin_no(l) and (re.fullmatch(r"(page\s*)?#(\s*(of|/)\s*#)?|-?\s*#\s*-?", norm(t))
                                             or (n_pages >= 3 and rep[norm(t)] >= max(2, n_pages * 0.3))):
            continue
        keep.append(l)

    # 같은 쪽·같은 기준선 병합(x 순).
    keep.sort(key=lambda l: (l.page, round(l.y0), l.x0))
    merged: list[Line] = []
    for l in keep:
        if merged and merged[-1].page == l.page and abs(merged[-1].y0 - l.y0) <= 2.0:
            m = merged[-1]
            # x 순서로 잇는다 — 기준선이 1pt 어긋나 왼쪽 칸(절 번호)이 뒤에 정렬돼도 앞에 붙는다.
            # Annex 1 표·ICH Q9 그림도 이 규칙이면 더 원문 순서에 가깝지만 번역이 낡으므로 지금은 켠 문서에만.
            a, b = (l, m) if _X_ORDER_MERGE[0] and l.x0 < m.x0 else (m, l)
            sep = "" if a.text.endswith(" ") or b.text.startswith(" ") else " "
            merged[-1] = Line(m.page, min(m.y0, l.y0), max(m.y1, l.y1), min(m.x0, l.x0), max(m.size, l.size),
                              a.text + sep + b.text, x1=max(m.x1, l.x1))
        else:
            merged.append(Line(l.page, l.y0, l.y1, l.x0, l.size, l.text, x1=l.x1))
    merged.sort(key=lambda l: (l.page, l.y0, l.x0))

    sizes = Counter(round(l.size, 1) for l in merged if len(l.text.strip()) > 20)
    body = sizes.most_common(1)[0][0] if sizes else 11.0
    for l in merged:
        h = heights.get(l.page) or 842.0
        l.small = l.size < body - 1.2 and l.y0 > h * 0.6
    return merged


_BULLET = re.compile(r"^(?:[•▪◦·\-–—o]\s|\(?[a-z]{1,4}\)\s|\(?[ivx]{1,5}[.)]\s|\d{1,2}\)\s)")


def paragraphs(lines: list[Line]) -> list[tuple[str, Line, bool]]:
    """줄 → 문단(text, 첫 줄, 각주 여부). 줄바꿈은 공백으로 잇고, 세로 간격·글머리·쪽 넘김 후
    문장 끝이면 새 문단. 각주(작은 글씨 하단)는 본문과 섞지 않고 따로 문단을 만든다."""
    out: list[list[Any]] = []
    prev: Line | None = None
    span: dict[int, tuple[float, float]] = {}
    for l in lines:
        if len(_ws(l.text)) > 30:
            lo, hi = span.get(l.page, (l.x0, l.x1))
            span[l.page] = (min(lo, l.x0), max(hi, l.x1))
    closed = False
    for l in lines:
        t = _ws(l.text)
        if not t:
            continue
        new = True
        if prev is not None and out and out[-1][2] == l.small and not closed:
            gap = l.y0 - prev.y1
            same_page = l.page == prev.page
            ends = out[-1][0].rstrip().endswith((".", ":", ";", "?", "!"))
            if same_page and gap < max(prev.size, l.size) * 0.55 and not _BULLET.match(t) \
                    and not NUM_START.match(t):
                new = False
            elif not same_page and not ends and not _BULLET.match(t) and not NUM_START.match(t) \
                    and not l.small and not APPENDIX.match(t):
                new = False
        if new:
            out.append([t, l, l.small])
        else:
            cur = out[-1][0]
            if re.search(r"[A-Za-z]-$", cur) and not re.search(r"\s\S{1,2}-$", cur):
                # [12-16 3차] 새 문서는 줄바꿈 하이픈 자리를 표지(SOFT)로 남겨 뒤에서 가른다(_resolve_soft).
                out[-1][0] = (cur[:-1] + SOFT + t) if _MARK_SOFT[0] else (cur + t)
            elif re.search(r"\s(?:re|co|pre|non|sub|post|anti)-$", cur, re.I) and re.match(r"[a-z]", t):
                # [12-18] 'each re-' / 'packaging operation' — 접두사 하이픈은 원래 하이픈이다. 공백 없이 잇는다.
                out[-1][0] = cur + t
            else:
                out[-1][0] = cur + " " + t
        prev = l
        # 번호 붙은 소제목 줄('4.1 Responsibilities')은 그 줄로 문단을 닫는다 — 본문과 섞이면
        # 제목을 잃는다. 줄 폭이 본문 폭의 60% 미만일 때만(본문 첫 줄의 줄바꿈과 가르려고).
        m = NUM_START.match(t)
        lo, hi = span.get(l.page, (0.0, 0.0))
        closed = bool(m and _rest(m) and _is_heading(_rest(m)) and hi > lo
                      and (l.x1 - l.x0) < 0.6 * (hi - lo) and out and out[-1][0] == t)
    return [(p[0], p[1], p[2]) for p in out]


# 조항 번호 머리. '9.35APS ...'처럼 번호와 본문 사이 공백이 빠진 PDF 도 있다(대문자가 바로 붙을 때만).
NUM_START = re.compile(r"^(\d{1,2}(?:\.\d{1,3}){0,3})(\.?)(?:\s+(.*)|(?<=\d)(?=[A-Z])(.*))?$")
APPENDIX = re.compile(r"^(Glossary|GLOSSARY|ANNEX [IVX]+|Annex [IVX]+|ANNEX \d|Annex \d)\b")


def _num_tuple(s: str) -> tuple[int, ...]:
    return tuple(int(x) for x in s.split("."))


def order_key(num: tuple[int, ...], decimal: bool = False) -> tuple[int, ...]:
    """번호 비교 키. ICH Q7 은 '2.1 소제목' 아래 문단을 '2.10·2.11 … 2.20'으로 매긴다 —
    두 자리 하위 번호는 (소제목, 문단)으로 펴야 '2.22 → 2.3' 이 증가로 읽힌다."""
    if decimal and len(num) == 2 and num[1] >= 10:
        return (num[0], num[1] // 10, num[1] % 10)
    return num


def _rest(m: "re.Match[str]") -> str:
    return (m.group(3) or m.group(4) or "").strip()


_UPPER_HEAD = re.compile(r"^([A-Z0-9][A-Z0-9 ,&/()\-–’']{3,}?[A-Z)])\s+(?=[A-Z][a-z])(.*)$", re.S)


def split_upper_heading(rest: str) -> tuple[str, str]:
    """'CONTINUAL IMPROVEMENT … QUALITY This section describes …' → (대문자 제목, 본문).
    ICH 장 제목은 대문자이고, PDF 에서 바로 아래 본문과 한 문단으로 붙어 나올 때가 있다."""
    m = _UPPER_HEAD.match(rest)
    if m and (len(m.group(1).split()) >= 2 or len(m.group(1)) >= 5):
        return m.group(1).strip(), m.group(2).strip()
    return rest, ""


def accept_number(num: tuple[int, ...], rest: str, last: tuple[int, ...] | None,
                  chapter: int | None, top_mode: str = "any", dotted: bool = False,
                  decimal: bool = False) -> bool:
    """이 문단 머리 번호를 새 조항으로 받을지 — 단조 증가 + 같은/다음 장만(본문 속 목록 번호·
    참고문헌·표 숫자를 조항으로 오인하지 않게). 애매하면 받지 않는다(앞 조항 본문에 남는다)."""
    if chapter is not None and num[0] != chapter:
        return False
    if len(num) == 1:
        # 최상위 장 제목: 다음 장 번호 + 제목. 본문 속 번호 목록('3. Reviewing ...')과 가르려고
        # 문서마다 제목 꼴을 정한다 — ICH 는 대문자 제목('3. PERSONNEL'), Annex 1 은 점 없는 '3 Pharma…'.
        if top_mode == "none" or not rest or not re.match(r"[A-Za-z]", rest):
            return False
        if top_mode == "upper":
            rest = split_upper_heading(rest)[0]
        if top_mode == "upper" and (rest != rest.upper() or not _is_heading(rest)):
            return False
        if top_mode == "nodot" and (dotted or not _is_heading(rest)):
            return False
        return (last is None and num[0] == 1) or (last is not None and (
            num[0] == last[0] + 1 or (num[0] == last[0] + 2 and last[0] + 1 in _NUM_GAPS[0])))
    if rest and not re.match(r"[A-Z(\"'“‘]", rest):
        return False
    if last is None:
        return num[0] in (1, chapter or 1)
    if order_key(num, decimal) <= order_key(last, decimal):
        return False
    if num[0] == last[0]:
        return True
    return num[0] == last[0] + 1 and num[1] in (0, 1)


#: 절 제목으로 볼 최대 길이. [12-18] Annex 19 개정판의 9절 제목('… Parallel Imported/Parallel Distributed/
#: Parallel Traded Products', 99자)만 넘는다 — 그 문서에서만 늘린다(EU_HEAD_MAX).
_HEAD_MAX = [90]
EU_HEAD_MAX = {"annex19": 110}


def _is_heading(text: str) -> bool:
    t = text.strip()
    return 0 < len(t) <= _HEAD_MAX[0] and not t.endswith((".", ",", ";", ":")) and not _BULLET.match(t) \
        and t[0].isupper() and not NUM_START.match(t)


def split_clauses(paras: list[tuple[str, Line, bool]], *, chapter: int | None = None,
                  body_start: int = 0, principle: bool = False,
                  top_mode: str = "any", decimal: bool = False,
                  named_lead: tuple[str, ...] = (), appendix_word: bool = False) -> dict[str, Any]:
    """문단 → {front_matter, clauses}. 조항 = 번호가 붙은 문단부터 다음 번호 직전까지 전부.

    · 번호 문단의 나머지가 짧고 마침표가 없으면 그 조항 제목(ICH 의 '4.4 Risk Review' 꼴).
    · 번호 없는 짧은 단독 문단이 다음 조항 바로 앞에 오면 소제목(path) — 본문에서 빼고 path 로.
    · `principle=True`(EU 장): 첫 번호 전의 'Principle' 절을 조항 'Principle' 로 둔다.
    · 본문 뒤 'Glossary'·'ANNEX I' 같은 번호 없는 부록 제목은 그 이름으로 새 조항을 연다.
    · 각주는 그 쪽에 걸린 조항의 notes 로. 원문 문장은 하나도 버리지 않는다(front_matter 포함)."""
    front: list[str] = []
    clauses: list[dict[str, Any]] = []
    last: tuple[int, ...] | None = None
    heading = ""
    heading_at = -1
    outer = ""
    top_title = ""
    cur: dict[str, Any] | None = None
    seq = list(paras)
    i = 0
    appendix = False
    while i < len(seq):
        text, line, small = seq[i]
        if i < body_start:
            front.append(text)
            i += 1
            continue
        if small:
            (cur["notes"] if cur else front).append(text)
            i += 1
            continue
        m = NUM_START.match(text)
        if m:
            num = _num_tuple(m.group(1))
            rest = _rest(m)
            peeked = False
            if not rest and len(num) == 1 and i + 1 < len(seq) and not seq[i + 1][2] \
                    and _is_heading(seq[i + 1][0]):
                rest, peeked = seq[i + 1][0], True  # '3.' 다음 문단이 장 제목
            if not appendix and accept_number(num, rest, last, chapter, top_mode,
                                              bool(m.group(2)), decimal):
                last = num
                title = ""
                body = rest
                if rest and _is_heading(rest):
                    title, body = rest, ""
                elif len(num) == 1 and top_mode == "upper":
                    head, tail = split_upper_heading(rest)
                    if tail:
                        title, body = head, tail
                if peeked:
                    i += 1
                group = ""
                if len(num) == 1:
                    top_title = title
                    # [12-16] top_mode "any"(Annex 11·15): 장 번호 바로 앞 묶음 제목('Project Phase')을 버리지 않고 path 에.
                    # [12-17 w3] 바로 앞 문단이 그 묶음 제목일 때만 — Annex 17 '5. Glossary' 가 4장 안 소제목을 물려받지 않게.
                    group = heading if (top_mode == "any" and heading_at == i - 1) else ""
                    heading = ""
                cur = {"number": m.group(1), "title": title,
                       "path": [p for p in (f"{num[0]}. {top_title}" if top_title and len(num) > 1 else "",
                                            outer, heading, group) if p],
                       "paras": [body] if body else [], "notes": []}
                clauses.append(cur)
                outer = ""
                i += 1
                continue
        # 번호 없는 문단.
        if named_lead and last is None and text.strip() in named_lead:
            # [12-16] 첫 번호 조항 앞의 이름 붙은 절('Scope'·'General principles') — Principle 과 같은 꼴.
            cur = {"number": text.strip(), "title": text.strip(), "path": [], "paras": [], "notes": []}
            clauses.append(cur)
            i += 1
            continue
        _apx = APPENDIX.match(text.strip()) or (appendix_word and APPENDIX_WORD.match(text.strip()))
        if clauses and len(text) <= 90 and _apx:
            appendix = True
            label = text.strip()
            word, _, ident = _apx.group(1).partition(" ")
            cur = {"number": word.title() + (" " + ident.upper() if ident else ""), "title": label,
                   "path": [],
                   "paras": [], "notes": []}
            clauses.append(cur)
            i += 1
            continue
        nxt = seq[i + 1][0] if i + 1 < len(seq) else ""
        nm = NUM_START.match(nxt)
        if _TWO_HEAD[0] and not appendix and not nm and _is_heading(text) and _is_heading(nxt) \
                and i + 2 < len(seq):
            nm2 = NUM_START.match(seq[i + 2][0])
            if nm2 and accept_number(_num_tuple(nm2.group(1)), _rest(nm2), last, chapter, top_mode,
                                     bool(nm2.group(2)), decimal):
                outer = text   # [12-17 w3] Annex 12 — 바깥 묶음 제목. 바로 다음 조항 path 앞에 둔다.
                i += 1
                continue
        if not appendix and _is_heading(text) and nm and accept_number(
                _num_tuple(nm.group(1)), _rest(nm), last, chapter, top_mode,
                bool(nm.group(2)), decimal):
            heading = text
            heading_at = i
            i += 1
            continue
        if principle and not clauses and text.strip().lower() == "principle":
            cur = {"number": "Principle", "title": "Principle", "path": [], "paras": [], "notes": []}
            clauses.append(cur)
            i += 1
            continue
        if cur is None:
            front.append(text)
        else:
            cur["paras"].append(text)
        i += 1
    if principle and not any(c["number"] == "Principle" for c in clauses):
        # 'Principle' 이 표지·장 제목과 한 문단으로 붙어 나온 경우('… CHAPTER 3 PREMISES … PRINCIPLE
        # Premises and …'): 마지막 표지어 뒤부터 첫 번호 조항 전까지가 Principle 이다.
        hit = max((k for k, t in enumerate(front) if _PRINCIPLE.search(t)), default=None)
        if hit is not None:
            mm = list(_PRINCIPLE.finditer(front[hit]))[-1]
            head, tail = front[hit][:mm.start()].rstrip(), front[hit][mm.end():].strip()
            body = ([tail] if tail else []) + front[hit + 1:]
            while body and _is_heading(body[-1]) and len(body) > 1:
                # 첫 조항 직전 소제목('PREMISES')은 본문이 아니라 첫 조항의 path.
                if clauses and not clauses[0]["path"]:
                    clauses[0]["path"] = [body[-1]]
                body.pop()
            front = front[:hit] + ([head] if head else [])
            clauses.insert(0, {"number": "Principle", "title": "Principle", "path": [],
                               "paras": body, "notes": []})
    for c in clauses:
        c["text"] = "\n\n".join(p for p in c.pop("paras") if p)
    return {"front_matter": "\n\n".join(front), "clauses": clauses}


_PRINCIPLE = re.compile(r"(?:^|\s)(?:PRINCIPLE|Principle)(?:\s|$)")


def find_body_start(paras: list[tuple[str, Line, bool]], first_heading: str) -> int:
    """목차를 건너뛴 본문 시작 — 첫 장 제목(예: '1. INTRODUCTION')이 **마지막으로** 나오는 문단.
    목차·문서 지도에는 같은 제목이 먼저 나온다. 그 앞 문단은 버리지 않고 front_matter 로 간다."""
    pat = re.compile(r"^1\.?\s*" + re.escape(first_heading) + r"\s*$")
    hits = [i for i, (t, _, s) in enumerate(paras) if not s and pat.match(t.strip())]
    return hits[-1] if hits else 0


# ── 조립 ─────────────────────────────────────────────────────────────────────


def _fetch(url: str, dest: Path) -> Path:
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["curl", "-sSL", "--compressed", "-A", UA, "-o", str(dest), url], check=True)
    if dest.stat().st_size == 0:
        raise RuntimeError(f"빈 응답: {url}")
    return dest


def _finish(clauses: list[dict[str, Any]], source: str, doc_key: str, doc_code: str,
            url: str) -> list[dict[str, Any]]:
    out = []
    for c in clauses:
        num = c["number"]
        slug = re.sub(r"[^a-z0-9]+", "-", num.lower()).strip("-")
        code = c.get("code") or (f"{doc_code} {num}" if num != "Principle" else f"{doc_code}, Principle")
        text = c.get("text") or ""
        out.append({
            "id": f"{source}/{doc_key}/{slug}",
            "source": source,
            "doc": doc_key,
            "number": num,
            "slug": slug,
            "code": code,
            "title": c.get("title") or "",
            "path": c.get("path") or [],
            "text": text,
            "notes": c.get("notes") or [],
            "chars": len(text),
            "sha": _sha(text),
            "url": c.get("url") or url,
            **({"reserved": True} if c.get("reserved") else {}),
            **({"tables": c["tables"]} if c.get("tables") else {}),
        })
    return out


def build_cfr(dl: Path) -> dict[str, Any]:
    docs, clauses = [], []
    for part, title in CFR_PARTS.items():
        url = SOURCES["cfr21"]["api"].format(date=ECFR_DATE, part=part)
        xml = _fetch(url, dl / f"cfr{part}.xml").read_text(encoding="utf-8")
        secs = parse_ecfr_part(xml, part)
        root = ET.fromstring(xml)
        auth = root.find("AUTH")
        src = root.find("SOURCE")
        docs.append({"key": part, "code": f"21 CFR Part {part}", "title": title,
                     "url": f"https://www.ecfr.gov/current/title-21/part-{part}",
                     "version": f"eCFR, up to date as of {ECFR_DATE}",
                     "front_matter": "\n\n".join(_itertext(e) for e in (auth, src) if e is not None)})
        for s in secs:
            s["slug_override"] = True
        fin = _finish(secs, "cfr21", part, f"21 CFR Part {part}", "")
        for c, s in zip(fin, secs):
            c["slug"] = s["number"].replace(".", "-")
            c["id"] = f"cfr21/{part}/{c['slug']}"
        clauses.extend(fin)
    return {"docs": docs, "clauses": clauses}


def _corpus_vocab() -> tuple[set[str], set[str]]:
    """커밋된 조항 원문(eu_gmp·ich·cfr21) — (낱말 집합, 하이픈 낱말 집합), 소문자."""
    words: set[str] = set()
    hyph: set[str] = set()
    for key in ("eu_gmp", "ich", "cfr21"):
        f = OUT_DIR / f"{key}.json"
        if not f.is_file():
            continue
        for c in json.loads(f.read_text(encoding="utf-8")).get("clauses") or []:
            t = c.get("text") or ""
            words.update(w.lower() for w in re.findall(r"[A-Za-z]+", t))
            hyph.update(w.lower() for w in re.findall(r"[A-Za-z]+(?:-[A-Za-z]+)+", t))
    return words, hyph


def _resolve_soft(text: str, vocab: tuple[set[str], set[str]]) -> str:
    """줄바꿈 하이픈 표지 → 붙인 낱말이 말뭉치에 있고 하이픈 꼴은 없으면 하이픈을 뺀다. 아니면 '-' 로 되돌린다."""
    words, hyph = vocab

    def one(m: "re.Match[str]") -> str:
        a, b = m.group(1), m.group(2)
        joined, dashed = (a + b).lower(), (a + "-" + b).lower()
        # 붙은 꼴이 말뭉치에 있고 하이픈 꼴은 없거나, 앞 조각이 낱말이 아니면('identi-cally') 음절 끊김이다.
        if (joined in words and dashed not in hyph) or a.lower() not in words:
            return a + b
        return a + "-" + b

    return re.sub(r"([A-Za-z]+)" + SOFT + r"([A-Za-z]+)", one, text).replace(SOFT, "-")


#: 왼쪽 여백 줄 번호의 오른쪽 끝 x(pt) — 이보다 왼쪽에서 끝나는 '숫자만 있는 줄'은 버린다. 문서를 읽는 동안만 채운다.
_MARGIN_LINE_NO: list[float] = [0.0]
EU_MARGIN_LINE_NO = {"annex13": 80.0, "annex17": 50.0}
#: 원문 PDF 자체에 없는 번호(건너뛴 번호). 문서를 읽는 동안만 채운다 — Annex 2 는 37·44 가 없다(본문 글자 대조로 확인).
_NUM_GAPS: list[frozenset[int]] = [frozenset()]
EU_NUM_GAPS = {"annex2": frozenset({37, 44})}
#: [12-17 w3] 제목이 두 단으로 이어지는 문서('Commissioning of the plant' / 'General' / '12.'). 바깥 제목도 path 에.
EU_TWO_HEAD = ("annex12", "annex7")
_TWO_HEAD: list[bool] = [False]
_A2_PART_B = re.compile(r"^(B\d)\.\s+([A-Z][A-Z ]+[A-Z])(\[\d+\])?(?:\s+(.*))?$", re.S)
_A2_ITEM = re.compile(r"^(\d{1,2})\.\s+(.*)$", re.S)


def _annex2_paras(paras: list[tuple[str, Line, bool]]) -> tuple[list[tuple[str, Line, bool]], list[str]]:
    """Annex 2 — PDF 배치 탓에 갈라지거나 밀린 문단을 원문 순서대로 되돌린다. 글자는 하나도 버리지 않는다.
    · 'Deadline … 26 June 2018 Scope' → 표지 + 'Scope' 머리 절
    · Table 1(범위 표)은 칸이 줄 단위로 뒤섞여 읽을 수 없다 → (표 글자 목록, 문서 front_matter 로) 따로 돌려준다
    · 쪽 넘김·각주로 끊긴 문장('… take the' / 'heating, …')은 앞 문단에 잇는다
    · 여백 번호가 본문 속으로 밀린 '… depend on 9. consideration' · 'Primary containment… ensure the' + '14. prevention'"""
    out: list[tuple[str, Line, bool]] = []
    table: list[str] = []
    in_table = False
    for t, ln, sm in paras:
        if not sm and t.endswith(" Scope") and t.startswith("Deadline for coming into operation"):
            out += [(t[:-len(" Scope")], ln, sm), ("Scope", ln, sm)]
            continue
        if not sm and t.startswith("Table 1. Illustrative guide"):
            in_table = True
        if in_table:
            if not sm and t == "Principle":
                in_table = False
            elif not sm or not re.match(r"^\d{1,2}\s", t):   # 표 칸(작은 글씨 포함) — 번호 각주는 각주로 둔다
                table.append(t)
                continue
        if not sm and t.startswith("For finishing (secondary) operations") and " depend on 9. consideration" in t:
            t = "9. " + t.replace(" depend on 9. consideration", " depend on consideration", 1)
        if not sm and t.startswith("14. prevention of escape") and out and not out[-1][2] \
                and out[-1][0].startswith("Primary containment"):
            prev = out.pop()
            t = "14. " + prev[0] + " " + t[len("14. "):]
            ln = prev[1]
        # 끊긴 문장 잇기: 소문자로 시작하고 앞(각주 건너) 본문 문단이 문장 끝이 아니면 그 문단에 붙인다.
        if not sm and t[:1].islower():
            j = len(out) - 1
            while j >= 0 and out[j][2]:
                j -= 1
            if j >= 0 and not out[j][0].rstrip().endswith((".", ":", ";", "?", "!")):
                out[j] = (out[j][0] + " " + t, out[j][1], False)
                continue
        out.append((t, ln, sm))
    return out, table


def _annex2_part_b(paras: list[tuple[str, Line, bool]], split) -> tuple[list[dict[str, Any]], list[tuple[str, Line, bool]]]:
    """Part B(B1~B8)는 절마다 번호가 1 부터 다시 시작한다 → 'B1'(절 머리말)·'B1.1'(항목)로 세운다.
    본문 뒤 'GLOSSARY TO ANNEX 2.' 부터는 Glossary 조항 하나. 돌려주는 것: (Part B·용어 조항, Part A 까지의 문단)."""
    head = next((i for i, (t, _, sm) in enumerate(paras)
                 if not sm and t.startswith("PART B. SPECIFIC GUIDANCE")), None)
    if head is None:
        return [], paras
    part_a, rest = paras[:head], paras[head:]
    part_title = rest[0][0]
    clauses: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    sec = ""
    sec_title = ""
    glossary = False
    for t, _, sm in rest[1:]:
        if sm:
            (cur["notes"] if cur else clauses[-1]["notes"] if clauses else []).append(t)
            continue
        if not glossary and t.startswith("GLOSSARY TO ANNEX 2"):
            glossary = True
            cur = {"number": "Glossary", "title": t.rstrip("."), "path": [], "paras": [], "notes": []}
            clauses.append(cur)
            continue
        if glossary:
            cur["paras"].append(t)
            continue
        mb = _A2_PART_B.match(t)
        if mb:
            sec, sec_title = mb.group(1), mb.group(2)
            cur = {"number": sec, "title": sec_title + (mb.group(3) or ""), "path": [part_title],
                   "paras": [mb.group(4)] if mb.group(4) else [], "notes": []}
            clauses.append(cur)
            continue
        mi = _A2_ITEM.match(t) if sec else None
        if mi:
            cur = {"number": f"{sec}.{mi.group(1)}", "title": "", "path": [part_title, f"{sec}. {sec_title}"],
                   "paras": [mi.group(2)], "notes": []}
            clauses.append(cur)
            continue
        (cur["paras"] if cur else []).append(t)
    for c in clauses:
        c["text"] = "\n\n".join(x for x in c.pop("paras") if x)
    return clauses, part_a


def _annex19_paras(paras: list[tuple[str, Line, bool]]) -> list[tuple[str, Line, bool]]:
    """Annex 19 — 쪽 번호 걸러내기에 같이 빠진 단독 장 번호('1.'·'10.')를 되살린다(PDF 본문에 있는 글자).
    · 표지 꼬리 '… Telephone: … Scope' → 표지 + '1. Scope'
    · 'Reference and Retention Samples in the Case of Closedown of a Manufacturer' → '10. …'"""
    out: list[tuple[str, Line, bool]] = []
    for t, ln, s in paras:
        if not s and t.startswith("Commission européenne") and t.endswith(" Scope"):
            out += [(t[:-len(" Scope")], ln, s), ("1. Scope", ln, s)]
            continue
        if not s and t.startswith("9. Reference and Retention Samples for Parallel") and t.endswith("Products."):
            out.append((t[:-1], ln, s))   # 절 제목 끝 마침표(다른 절 제목엔 없다) — _UPPER_HEAD_DOT 와 같은 처리
            continue
        if not s and t == "Reference and Retention Samples in the Case of Closedown of a Manufacturer":
            out.append(("10. " + t, ln, s))
            continue
        out.append((t, ln, s))
    return out


def _annex14_paras(paras: list[tuple[str, Line, bool]]) -> list[tuple[str, Line, bool]]:
    """[12-17 w3] Annex 14 — 각주·쪽 넘김에 끊긴 문장을 앞 문단에 잇는다. 글자는 하나도 버리지 않는다.
    · 'Annex 1 of the EU-GMP Guide. …' — 쪽 머리의 'Annex 1' 이 부록 제목 규칙에 걸려 5.2 에서 떨어졌다.
    · 'and procedures that assure …'·'2.4.' — 사이에 낀 각주 때문에 6.7·6.8 에서 떨어졌다.
    · '1 2005/62/EC.' — 용어집 'Good Practice guidelines' 정의 끝(위첨자 각주 번호 1 이 앞에 붙어 나온다)."""
    out: list[tuple[str, Line, bool]] = []
    for t, ln, sm in paras:
        st = t.strip()
        j = len(out) - 1
        while j >= 0 and out[j][2] and not sm:   # 사이에 낀 각주는 건너뛴다
            j -= 1
        if not sm and j >= 0:
            pt, pl, ps = out[j]
            if st == "1 2005/62/EC." and pt.endswith("in the Annex of Directive"):
                out[j] = (pt + " 2005/62/EC.[1]", pl, ps)
                continue
            if (st.startswith("Annex 1 of the EU-GMP Guide.") and pt.startswith("5.2 ")) \
                    or (st.startswith("and procedures that assure") and pt.startswith("6.7 ")) \
                    or (st == "2.4." and pt.startswith("6.8 ")):
                out[j] = (pt + " " + st, pl, ps)
                continue
        out.append((t, ln, sm))
    return out


def _annex16_paras(paras: list[tuple[str, Line, bool]]) -> list[tuple[str, Line, bool]]:
    """Annex 16 PDF 의 배치 탓에 붙거나 밀린 문단을 떼고 옮긴다 — 글자는 하나도 바꾸거나 버리지 않는다.
    · 'Scope …' 문단 안의 'General principles' → 머리 절 두 개(제목 문단 + 본문 문단)
    · '… certified[2] by a QP within the EU before 1.1. being released …' → 왼쪽 여백의 '1.1.' 를 문단 머리로
    · '2. RELYING … , E.G. AUDITS In some cases …' → 절 제목 문단 + 본문 문단"""
    out: list[tuple[str, Line, bool]] = []
    for t, ln, s in paras:
        if s:
            out.append((t, ln, s))
            continue
        if t.startswith("Scope ") and " General principles " in t:
            a, b = t[len("Scope "):].split(" General principles ", 1)
            out += [("Scope", ln, s), (a, ln, s), ("General principles", ln, s), (b, ln, s)]
            continue
        mm = re.search(r"\s(1\.1\.)\s", t)
        if t.startswith("Each batch of finished product must be certified") and mm:
            out.append(("1.1. " + t[:mm.start()] + " " + t[mm.end():], ln, s))
            continue
        hm = _A16_HEAD.match(t)
        if hm and len(hm.group(1)) <= 90:
            out += [(hm.group(1), ln, s), (hm.group(2), ln, s)]
            continue
        out.append((t, ln, s))
    return out


#: [12-26] 용어 조항의 항목 머리말 — 공식 PDF 에서 굵은 글씨로 새 문단을 여는 말 그대로, 적힌 순서대로.
#: PDF 글자에는 문단 사이 간격이 줄 간격과 비슷해 여러 용어가 한 문단으로 붙었다(Annex 15 는 가장 긴 문단이 3,397자였다).
EU_ENTRY_HEADS: dict[str, tuple[str, tuple[str, ...]]] = {
    "annex11": ("Glossary", (
        "Application:", "Bespoke/Customized computerised system:", "Commercial of the shelf software:", "IT Infrastructure:",
        "Life cycle:", "Process owner:", "System owner:", "Third Party:")),
    "annex15": ("12", (
        "Bracketing approach.", "Change Control.", "Cleaning Validation.", "Cleaning verification.", "Concurrent Validation.",
        "Continuous process verification.", "Control Strategy.", "Critical process parameter (CPP).",
        "Critical quality attribute (CQA).", "Design qualification (DQ).", "Design Space.", "Installation Qualification (IQ).",
        "Knowledge management.", "Lifecycle.", "Ongoing Process Verification (also known as continued process verification).",
        "Operational Qualification (OQ).", "Performance Qualification (PQ).", "Process Validation.", "Product realisation.",
        "Prospective Validation.", "Quality by design.", "Quality risk management.", "Simulated agents.", "State of control.",
        "Traditional approach.", "Worst Case.", "User requirements Specification (URS).")),
    "annex16": ("5", (
        "Certification of the finished product batch.", "Confirmation (Confirm and confirmed have equivalent meanings).",
        "Finished product batch.", "Importer.", "Qualified Person (QP).")),
}


def split_entries(text: str, heads: tuple[str, ...]) -> str:
    """용어 조항을 항목마다 한 문단으로. 글자는 그대로 두고 문단 나눔만 바꾼다(쪽이 넘어가며 갈라진 한 항목은 잇는다).

    머리말을 적힌 순서대로 못 찾으면 원문이 개정된 것이다 — 짐작으로 자르지 않고 멈춘다."""
    flat = text.replace("\n\n", " ")
    cuts, at = [], 0
    for head in heads:
        found = re.search(r"(?:^|(?<= ))" + re.escape(head) + " ", flat[at:])
        if not found:
            raise ValueError(f"용어 머리말을 못 찾음: {head}")
        cuts.append(at + found.start())
        at += found.end()
    parts = [flat[a:b].strip() for a, b in zip([0, *cuts], [*cuts, len(flat)])]
    return "\n\n".join(p for p in parts if p)


def build_pdf_source(source: str, specs: list[tuple], dl: Path) -> dict[str, Any]:
    docs, clauses, report = [], [], []
    for spec in specs:
        if source == "eu_gmp":
            key, code, chapter, title, url = spec
        else:
            key, code, title, url = spec
            chapter = None
        pdf = _fetch(url, dl / f"{source}_{key}.pdf")
        _MARGIN_LINE_NO[0] = EU_MARGIN_LINE_NO.get(key, 0.0) if source == "eu_gmp" else 0.0
        _X_ORDER_MERGE[0] = source == "eu_gmp" and key in EU_X_ORDER
        try:
            lines = pdf_lines(pdf)
        finally:
            _MARGIN_LINE_NO[0] = 0.0
            _X_ORDER_MERGE[0] = False
        _MARK_SOFT[0] = source == "eu_gmp" and key in EU_DEHYPHEN
        _HEAD_MAX[0] = EU_HEAD_MAX.get(key, 90) if source == "eu_gmp" else 90
        try:
            paras = paragraphs(lines)
        finally:
            _MARK_SOFT[0] = False
        if any(SOFT in t for t, _, _ in paras):
            vocab = _corpus_vocab()
            paras = [(_resolve_soft(t, vocab), ln, s) for t, ln, s in paras]
        if source == "eu_gmp":
            paras = [x for x in paras if not _EU_RUNNING_HEAD.match(x[0].strip())]
        if key == "annex19":
            paras = _annex19_paras(paras)
        if key == "annex13":
            # 쪽 꼬리 'EN EN' 이 첫 절 제목에 붙어 나온다 — 떼어 표지로(용어집 제목은 부록 규칙이 알아서 세운다).
            # 줄 머리에 숫자가 오거나('Article' / '25 of Regulation …') 쪽이 넘어가며 끊긴 문장은 앞 문단에 잇는다.
            fixed = []
            for t, ln, sm in paras:
                if not sm and t == "EN EN INTRODUCTION":
                    fixed += [("EN EN", ln, sm), ("INTRODUCTION", ln, sm)]
                    continue
                j = len(fixed) - 1
                while j >= 0 and fixed[j][2] and not sm:   # 사이에 낀 각주는 건너뛴다
                    j -= 1
                prev = fixed[j] if j >= 0 and not sm else None
                if prev and ((re.search(r"\b(?:Article|Annex)$", prev[0]) and re.match(r"\d", t))
                             or (re.search(r"[a-z]$", prev[0]) and re.match(r"[a-z]", t))):
                    fixed[j] = (prev[0] + " " + t, prev[1], False)
                    continue
                fixed.append((t, ln, sm))
            paras = fixed
        a2_table: list[str] = []
        a2_part_b: list[dict[str, Any]] = []
        if key == "annex2":
            paras, a2_table = _annex2_paras(paras)
            a2_part_b, paras = _annex2_part_b(paras, None)
        if key in EU_ANNEX_ANY:
            paras = [(_UPPER_HEAD_DOT.sub(r"\1", t) if not s else t, ln, s) for t, ln, s in paras]
            # Annex 11 끝 'Glossary Application: …' 처럼 부록 제목이 본문과 한 문단으로 붙어 나오면 떼어
            # 부록 조항(Glossary)으로 세운다 — 붙어 있으면 마지막 조항(17 Archiving) 본문에 섞인다.
            split = []
            for t, ln, s in paras:
                gm = _GLOSSARY_JOINED.match(t) if not s else None
                split.extend([("Glossary", ln, s), (gm.group(1), ln, s)] if gm else [(t, ln, s)])
            paras = split
        if key == "annex16":
            paras = _annex16_paras(paras)
        if key == "annex14":
            paras = _annex14_paras(paras)
        if key == "annex7":
            # [12-18 w4] 'Principle Because of …' — 절 제목이 본문 첫 줄과 한 문단으로 붙어 나온다. 떼어야
            # 쪽 아래 각주(1·2)가 Principle 본문이 아니라 notes 로 간다.
            fixed7: list[tuple[str, Line, bool]] = []
            for t, ln, sm in paras:
                mp = re.match(r"^Principle\s+(\S.*)$", t, re.S)
                if not sm and mp and not any(x[0] == "Principle" for x in fixed7):
                    fixed7 += [("Principle", ln, sm), (mp.group(1), ln, sm)]
                else:
                    fixed7.append((t, ln, sm))
            paras = fixed7
        if key == "annex21":
            # [12-18 w4] '… requirements of Chapter' / '4 of the EU GMP Guide. …' — 쪽 넘김에 끊긴 문장.
            # 줄 머리 '4 of' 가 번호 조항으로 읽히지 않게 앞 문단에 잇는다.
            fixed21: list[tuple[str, Line, bool]] = []
            for t, ln, sm in paras:
                if fixed21 and not sm and re.search(r"\bChapter$", fixed21[-1][0]) and re.match(r"\d+ of the\b", t):
                    fixed21[-1] = (fixed21[-1][0] + " " + t, fixed21[-1][1], fixed21[-1][2])
                    continue
                fixed21.append((t, ln, sm))
            paras = fixed21
        if key in ("annex17", "annex7"):
            # [12-17 w3] 쪽 넘김에 끊긴 문장('… must comply with' / 'the content of …') — 소문자로 끝나고 소문자로 시작하면 잇는다.
            joined: list[tuple[str, Line, bool]] = []
            for t, ln, sm in paras:
                j = len(joined) - 1
                while j >= 0 and joined[j][2] and not sm:
                    j -= 1
                if not sm and j >= 0 and re.search(r"[a-z]$", joined[j][0]) and re.match(r"[a-z]", t):
                    joined[j] = (joined[j][0] + " " + t, joined[j][1], joined[j][2])
                    continue
                joined.append((t, ln, sm))
            paras = joined
        first = {"q7": "INTRODUCTION", "q9": "INTRODUCTION",
                 "q10": "PHARMACEUTICAL QUALITY SYSTEM", "annex1": "Scope"}.get(key)
        body_start = find_body_start(paras, first) if first else 0
        if key in EU_BODY_START:
            # [12-17 w3] 목차 뒤 본문 첫 문단(마지막으로 나오는 같은 글자). Annex 14 는 본문이 용어집으로 시작한다.
            hits = [i for i, (t, _, sm) in enumerate(paras) if not sm and t.strip() == EU_BODY_START[key]]
            body_start = hits[-1] if hits else 0
        top_mode = "upper" if (source == "ich" or key == "annex13") else ("nodot" if key == "annex1" else
                                                    "any" if key in EU_ANNEX_ANY else "none")
        _NUM_GAPS[0] = EU_NUM_GAPS.get(key, frozenset()) if source == "eu_gmp" else frozenset()
        _TWO_HEAD[0] = source == "eu_gmp" and key in EU_TWO_HEAD
        res = split_clauses(paras, chapter=chapter, body_start=body_start,
                            principle=(source == "eu_gmp" and (chapter is not None or key in EU_ANNEX_ANY)
                                       and key not in EU_NO_PRINCIPLE),
                            top_mode=top_mode, decimal=(key == "q7"),
                            named_lead=EU_NAMED_LEAD.get(key, ()) if source == "eu_gmp" else (),
                            appendix_word=(source == "eu_gmp" and key in EU_APPENDIX_WORD))
        if key == "annex7":
            # [12-18 w4] 표 각주(3·4)가 표가 있는 Principle 이 아니라 다음 쪽의 1 조항 notes 로 갔다.
            # 각주 번호 표지 '[n]' 이 본문에 있는 조항으로 옮긴다(글자는 그대로, 붙는 자리만).
            cl = res["clauses"]
            for c in cl:
                keep = []
                for n in c["notes"]:
                    mn = re.match(r"^(\d+)\s", n)
                    own = mn and f"[{mn.group(1)}]" in c["text"]
                    home = None if own or not mn else next(
                        (o for o in cl if f"[{mn.group(1)}]" in o["text"]), None)
                    (home["notes"] if home else keep).append(n)
                c["notes"] = keep
        if a2_part_b:
            res["clauses"] = res["clauses"] + a2_part_b
        if source == "eu_gmp" and key in EU_ENTRY_HEADS:
            number, heads = EU_ENTRY_HEADS[key]
            [entry_clause] = [c for c in res["clauses"] if c["number"] == number]
            entry_clause["text"] = split_entries(entry_clause["text"], heads)
        front_tables: list[dict[str, Any]] = []
        if a2_table:
            import fitz
            head = [p for p in res["front_matter"].split("\n\n") if p.strip()]
            a2_paras, a2_rows = annex2_front_table(list(fitz.open(str(pdf))), a2_table)
            front_tables = [{"at": len(head) + 1, **a2_rows, "foot": len(head) + 2}]
            res["front_matter"] = "\n\n".join(head + a2_paras)
        if key in PDF_TABLE_DOCS:
            place_pdf_tables(key, res["clauses"], pdf_tables(pdf, key))
        _NUM_GAPS[0] = frozenset()
        _TWO_HEAD[0] = False
        _HEAD_MAX[0] = 90
        fin = _finish(res["clauses"], source, key, code, url)
        version = EU_VERSION_NOTE.get(key) if source == "eu_gmp" and key in EU_VERSION_NOTE else \
            _version_hint(res["front_matter"], pdf.name)
        docs.append({"key": key, "code": code, "title": title, "url": url, "version": version,
                     "front_matter": res["front_matter"], **({"front_tables": front_tables} if front_tables else {})})
        clauses.extend(fin)
        report.append(f"{code}: {len(fin)}")
    return {"docs": docs, "clauses": clauses, "report": report}


def _version_hint(front: str, fname: str) -> str:
    for pat in (r"Status of the document:\s*([^\n]+)", r"Deadline for coming into operation:\s*([^\n]+)",
                r"(Current Step \d+ version[^\n]*)", r"(dated \d{1,2} \w+ \d{4})"):
        m = re.search(pat, front)
        if m:
            return _ws(m.group(0))[:160]
    return ""


def write_source(key: str, built: dict[str, Any], retrieved: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    meta = {k: v for k, v in SOURCES[key].items() if k != "api"}
    obj = {"schema": SCHEMA, "source": {"key": key, **meta, "retrieved": retrieved},
           "docs": built["docs"], "clauses": built["clauses"]}
    p = OUT_DIR / f"{key}.json"
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                 newline="\n")
    return p


def write_translation_queue(retrieved: str) -> Path:
    """번역 대기 목록 — 조항 id · 글자 수 · 원문 해시. 번역 배치가 해시로 낡은 번역을 가려낸다.

    [2026-12-22] 이미 있는 대기열을 이어 쓴다. 종전에는 파일을 통째로 새로 써서, 한 원천만 다시 받아도
    번역 키트(clause_translate_kit.py status --write-queue)가 적어 둔 done 1,560건이 전부 pending 으로
    돌아가고 순서도 파일 이름순으로 뒤섞였다(식약처 고시 제2026-89호 재수집 때 발견). 이제
      · 원문 해시가 같은 조항은 종전 status 를 그대로 둔다.
      · 해시가 바뀐 조항은 종전에 pending 이 아니었으면 stale(번역이 낡음)로 적는다.
      · 순서는 종전 순서를 지키고 새 조항은 뒤에 붙인다. 사라진 조항은 뺀다."""
    q = OUT_DIR / "translation_queue.json"
    prev: dict[str, dict[str, Any]] = {}
    if q.is_file():
        prev = {it["id"]: it for it in json.loads(q.read_text(encoding="utf-8")).get("items") or []}
    rows = []
    for p in sorted(OUT_DIR.glob("*.json")):
        if p.name == "translation_queue.json":
            continue
        obj = json.loads(p.read_text(encoding="utf-8"))
        if obj.get("schema") != SCHEMA or obj["source"].get("lang") == "ko":
            continue  # 국문 원문(식약처)은 국문 번역 대상이 아니다
        for c in obj["clauses"]:
            if c.get("text"):
                old = prev.get(c["id"])
                if old is None or old.get("status", "pending") == "pending":
                    status = "pending"
                elif old.get("sha") == c["sha"]:
                    status = old["status"]
                else:
                    status = "stale"
                rows.append({"id": c["id"], "code": c["code"], "chars": c["chars"], "sha": c["sha"],
                             "status": status})
    pos = {cid: i for i, cid in enumerate(prev)}
    rows = [r for _, r in sorted(enumerate(rows), key=lambda ir: (pos.get(ir[1]["id"], len(pos)), ir[0]))]
    q.write_text(json.dumps({"schema": "grm-clause-translation-queue/v1", "as_of": retrieved,
                             "target_lang": "ko", "total": len(rows),
                             "total_chars": sum(r["chars"] for r in rows), "items": rows},
                            ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                 newline="\n")
    return q


# ── 식약처 「의약품 제조 및 품질관리에 관한 규정」(국문 원문) ─────────────────────────
# 국가법령정보센터 행정규칙 화면에서 키 없이 받는다(Open API 는 OC 키가 있어야 한다 — 키가 생기면 개정 감시로).
#   · 조문: admRulLsInfoR.do?admRulSeq=… 의 HTML(조문마다 <div class="pgroup">)
#   · 별표 1~18: 같은 화면의 첨부(flDownload.do) PDF — HWP 에서 만든 PDF 라 글자 사이 공백 문자가 없어
#     글자 상자 간격으로 띄어쓰기를 되살린다(줄 끝 띄어쓰기는 알 수 없어 한글-한글 줄바꿈은 붙인다).

MFDS_RULE = {
    "name": "의약품 제조 및 품질관리에 관한 규정",
    "page": "https://www.law.go.kr/행정규칙/의약품제조및품질관리에관한규정",
    "body": "https://www.law.go.kr/admRulLsInfoR.do?admRulSeq={seq}",
}

SOURCES["mfds_gmp"] = {
    "title": "의약품 제조 및 품질관리에 관한 규정 (식품의약품안전처 고시) — 조문·별표 1~18",
    "publisher": "식품의약품안전처 · 국가법령정보센터(법제처)",
    "url": MFDS_RULE["page"],
    "license": "법령·고시는 저작권법 제7조에 따라 보호받지 않는 저작물입니다. 국가법령정보센터 게시본을 "
               "그대로 싣습니다(공식 효력은 관보·법령정보센터 원문).",
    "license_url": "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=248133#0000",
    "full_text": True,
    "lang": "ko",
}


def _html_text(fragment: str) -> str:
    import html as _h
    return re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def parse_mfds_articles(body_html: str) -> dict[str, Any]:
    """행정규칙 본문 HTML → {meta, articles}. 조문 = `<div class="pgroup">` 하나, 항(①②)은 <p> 하나씩.
    부칙(제·개정 이력)은 조문이 아니라 싣지 않는다 — 공식 화면 링크로 갈음."""
    meta = {}
    m = re.search(r"\[시행\s*([^\]]+)\]\s*\[([^\]]+)\]", _html_text(body_html[:20000]))
    if m:
        meta = {"effective": m.group(1).strip(), "notice": m.group(2).strip()}
    arts = []
    for part in body_html.split('<div class="pgroup">')[1:]:
        lab = re.search(r"<label[^>]*>([^<]*)</label>", part)
        if not lab:
            continue
        label = _ws(lab.group(1))
        lm = re.match(r"^(제\d+조(?:의\d+)?)\s*(?:\((.*)\))?$", label)
        if not lm:
            continue
        paras = []
        for p in re.findall(r"<p[^>]*>(.*?)</p>", part, flags=re.S):
            t = _html_text(p)
            if t.startswith(label):
                t = t[len(label):].strip()
            if t:
                paras.append(t)
        arts.append({"number": lm.group(1), "title": lm.group(2) or "", "text": "\n\n".join(paras)})
    return {"meta": meta, "articles": arts}


_SUPERSCRIPT = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")
_FLAT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")   # 한글 파일의 글자와 견줄 때만


def raised_minus(before: str, text: str) -> str:
    """위첨자로 찍힌 음의 거듭제곱(10⁻⁶)이면 위첨자 글자로, 아니면 그대로. `-6` 은 숫자로만 된 각주 번호가 아니라서
    글자만 이어 붙이면 10⁻⁶ 이 10-6 으로 읽힌다. 부르는 쪽이 위첨자 조각인지 먼저 가린다."""
    m = re.fullmatch(r"(\s*)[-−–](\d{1,2})(\s*)", text)
    if not m or not re.search(r"(?<!\d)10$", before):
        return text
    return m[1] + "⁻" + m[2].translate(_SUPERSCRIPT) + m[3]


def raised_number(before: str, span: dict[str, Any], prev: "dict[str, Any] | None") -> str:
    """위로 올려 쓴 작은 숫자(10⁷·10⁻⁶·cm²)면 위첨자 글자로. 글자만 뽑으면 10⁷ 이 107 로 읽힌다.
    각주 표시('주1)')나 아래첨자(F0)는 건드리지 않는다."""
    t = "".join(c["c"] for c in span["chars"]).strip()
    if prev is None or not re.fullmatch(r"-?\d+", t) or not re.search(r"(?:(?<!\d)10|(?<![A-Za-z])cm)$", before) \
            or span["size"] >= prev["size"] * 0.8 or span["origin_y"] >= prev["origin_y"] - 1:
        return ""
    return t.translate(_SUPERSCRIPT)


def kor_pdf_lines(path: Path | bytes) -> list[Line]:
    """HWP 산 PDF → 줄(글자 상자 간격으로 띄어쓰기 복원). 머리말·쪽번호 정리는 finalize_lines 와 같다."""
    import fitz

    doc = fitz.open(stream=path, filetype="pdf") if isinstance(path, bytes) else fitz.open(str(path))
    raw: list[Line] = []
    for pno, page in enumerate(doc):
        h = page.rect.height
        for b in page.get_text("rawdict")["blocks"]:
            for ln in b.get("lines", []):
                out, prev, size, body = "", None, 0.0, None
                for s in ln["spans"]:
                    size = max(size, s["size"])
                    if not s["chars"]:
                        continue
                    s["origin_y"] = s["chars"][0]["origin"][1]
                    sup = raised_number(out, s, body)
                    if sup:
                        out, prev = out + sup, s["chars"][-1]
                        continue
                    body = s
                    for c in s["chars"]:
                        if prev is not None and c["c"] != " " and prev["c"] != " " \
                                and c["bbox"][0] - prev["bbox"][2] > s["size"] * 0.18:
                            out += " "
                        out += c["c"]
                        prev = c
                if out.strip():
                    raw.append(Line(pno, ln["bbox"][1], ln["bbox"][3], ln["bbox"][0], size, out,
                                    x1=ln["bbox"][2]))
        raw.append(Line(pno, h, h, 0, 0, "\x00PAGE_END"))
    return finalize_lines(raw)


_KO_NUM = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,3})(\.?)\s+(.+)$")
# 목 번호는 가…하, 거…허, 고…호, 구…후 로 이어진다. 허·호·후는 글자 순서가 하 뒤라 범위에 안 들어간다.
_KO_ITEM = re.compile(r"^(?:[가-하허호후]\.|\(\d+\)|\d+\)|[①-⑳]|[-•·○◦▪])\s?")
_HANGUL = re.compile(r"[가-힣]")
_KO_ENDED = re.compile(r"(?:다|함|음|것)$")


def _ko_wrapped(prev: Line | None, right: float) -> bool:
    """앞줄이 낱말 가운데에서 줄바꿈됐는가 — 오른쪽 끝까지 찼고, 한글로 끝나며, 줄 끝 공백이 없다.
    이때 다음 줄 첫머리의 '다.'는 항목 기호가 아니라 '한다.' 의 끝 글자다."""
    return prev is not None and right > 0 and prev.x1 >= right - 12 \
        and bool(_HANGUL.match(prev.text[-1:]))


def _ko_title(rest: str) -> bool:
    t = rest.strip()
    return 0 < len(t) <= 40 and not t.endswith(("다.", "다", ".", ",")) and not _KO_ITEM.match(t)


def split_kor_byl(lines: list[Line]) -> dict[str, Any]:
    """별표 줄 → 조항. 번호 제목 줄('2.1 위험관리'·'1. 원칙')이 조항을 연다(단조 증가·제목 꼴일 때만).
    번호 없는 줄은 이어 붙인다: 한글-한글 줄바꿈은 붙이고(글자 단위 줄바꿈), 그 밖은 공백. 단 원본 줄 끝에
    공백이 있으면(한글 프로그램 PDF 는 낱말 경계에서 바뀐 줄에 공백을 남긴다) 한글끼리도 공백으로 잇는다.
    '가.'·'(1)'·'①' 같은 항목은 새 문단. 첫 조항 전(별표 번호·제목)은 front_matter."""
    front: list[str] = []
    clauses: list[dict[str, Any]] = []
    last: tuple[int, ...] | None = None
    cur: dict[str, Any] | None = None
    top_title = ""
    right = max((x1 for x1, n in Counter(round(l.x1) for l in lines if l.x1 and not l.text[-1:].isspace()).items()
                 if n >= 3), default=0)   # 낱말 가운데서 바뀐 줄들의 오른쪽 끝
    before: Line | None = None   # 바로 앞 본문 줄(원본 공백 그대로)
    for l in lines:
        t = _ws(l.text)
        if not t:
            continue
        prev_line, before = before, l
        if l.small and cur is not None:
            cur["notes"].append(t)
            continue
        m = _KO_NUM.match(t)
        if m and _ko_title(m.group(3)):
            num = _num_tuple(m.group(1))
            ok = (len(num) == 1 and m.group(2) == "." and (
                    (last is None and num[0] == 1) or (last is not None and num[0] == last[0] + 1))) \
                or (len(num) > 1 and last is not None and num > last
                    and (num[0] == last[0] or (num[0] == last[0] + 1 and num[1] == 1)))
            if ok:
                last = num
                if len(num) == 1:
                    top_title = m.group(3).strip()
                cur = {"number": m.group(1), "title": m.group(3).strip(),
                       "path": [f"{num[0]}. {top_title}"] if len(num) > 1 and top_title else [],
                       "paras": [], "notes": []}
                clauses.append(cur)
                continue
        target = cur["paras"] if cur is not None else front
        wrapped = (t.startswith(("다.", "허.", "호.", "후.")) and _ko_wrapped(prev_line, right)) \
            or (t.startswith("호.") and prev_line is not None and prev_line.text[-1:].isdigit())   # '제2⏎호.'
        # '별표⏎17 제3.3호'·'적어도⏎12 log10' — 점 없는 숫자로 시작하고 앞 문장이 안 끝났으면 줄만 바뀐 것이다.
        num_open = _KO_NUM.match(t) and not (target and re.match(r"\d+\s", t) and _HANGUL.match(target[-1][-1:])
                                             and not _KO_ENDED.search(target[-1]))
        if not target or (_KO_ITEM.match(t) and not wrapped) or num_open:
            target.append(t)
        else:
            prev = target[-1]
            spaced = prev_line is not None and prev_line.text[-1:].isspace()
            glue = "" if not spaced and _HANGUL.match(prev[-1:]) and _HANGUL.match(t[:1]) else " "
            target[-1] = prev + glue + t
    for c in clauses:
        c["text"] = "\n\n".join(c.pop("paras"))
    return {"front_matter": "\n\n".join(front), "clauses": clauses}


def hwpx_paragraphs(data: bytes) -> list[str]:
    """공식 한글 파일(HWPX = zip 안의 XML) → 문단 글자열. 줄바꿈이 아니라 원문 문단이라 띄어쓰기가 그대로다."""
    import io
    import zipfile
    out: list[str] = []
    special = {"tab": " ", "lineBreak": " ", "nbSpace": " ", "fwSpace": " ", "hyphen": "-"}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [(int(m.group(1)), n) for n in z.namelist() if (m := re.search(r"section(\d+)\.xml$", n))]
        for _, n in sorted(names):
            for p in ET.fromstring(z.read(n)).iter():
                if not p.tag.endswith("}p"):
                    continue
                buf = ""
                for t in (t for run in p if run.tag.endswith("}run") for t in run if t.tag.endswith("}t")):
                    buf += t.text or ""
                    for e in t:
                        buf += special.get(e.tag.rsplit("}", 1)[-1], "") + (e.tail or "")
                if buf.strip():
                    out.append(buf)
    return out


def _hwpx_ptext(p: ET.Element) -> str:
    """문단 하나의 글자(줄바꿈은 그대로). 표·도형 안의 글자는 넣지 않는다."""
    special = {"tab": " ", "lineBreak": "\n", "nbSpace": " ", "fwSpace": " ", "hyphen": "-"}
    buf = ""
    for t in (t for run in p if _tag(run) == "run" for t in run if _tag(t) == "t"):
        buf += t.text or ""
        for e in t:
            buf += special.get(_tag(e), "") + (e.tail or "")
    return buf


def _tag(e: ET.Element) -> str:
    return e.tag.rsplit("}", 1)[-1]


def hwpx_blocks(data: bytes) -> list[dict[str, Any]]:
    """공식 한글 파일 → 문단과 표를 나온 차례대로. {"p": 글} 또는 {"rows": [[칸]]}, 도형에 적힌 글은 {"foot": 글}.
    칸 = {"t": 글, "cs"·"rs": 합친 칸 수(1이면 생략), "fill": "gray"·"hatch"}. 별표 2·2의2·5·15 는 칸의 색이
    '이 별표를 적용하는 단계'라는 뜻이라 버리지 않는다. 색은 칸에 바로 칠한 것과 영역(cellzone)으로 칠한 것 둘 다 있다."""
    import io
    import zipfile
    out: list[dict[str, Any]] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        fills: dict[str, str] = {}
        for n in z.namelist():
            if not n.endswith("header.xml"):
                continue
            for bf in (e for e in ET.fromstring(z.read(n)).iter() if _tag(e) == "borderFill"):
                for br in (e for e in bf.iter() if _tag(e) == "winBrush"):
                    if br.get("hatchStyle"):
                        fills[bf.get("id") or ""] = "hatch"
                    elif (br.get("faceColor") or "none").upper() not in ("NONE", "#FFFFFF"):
                        fills[bf.get("id") or ""] = "gray"
        names = [(int(m.group(1)), n) for n in z.namelist() if (m := re.search(r"section(\d+)\.xml$", n))]
        for _, n in sorted(names):
            for p in (e for e in ET.fromstring(z.read(n)) if _tag(e) == "p"):
                t = _ws(_hwpx_ptext(p))
                if t:
                    out.append({"p": t})
                for o in (o for run in p if _tag(run) == "run" for o in run if _tag(o) != "t"):
                    rows = _hwpx_rows(o, fills) if _tag(o) == "tbl" else []
                    if len(rows) == 1 and len(rows[0]) == 1:   # 칸 하나짜리 표 = 테두리만 두른 문단
                        out.append({"p": _ws(rows[0][0]["t"])})
                    elif rows:
                        out.append({"rows": rows})
                    foot = "" if _tag(o) == "tbl" else _ws(" ".join(
                        _hwpx_ptext(q) for d in o.iter() if _tag(d) == "drawText" for q in d.iter() if _tag(q) == "p"))
                    if foot:
                        out.append({"foot": foot})
    return out


def _hwpx_rows(tb: ET.Element, fills: dict[str, str]) -> list[list[dict[str, Any]]]:
    zones = [z for z in tb.iter() if _tag(z) == "cellzone" and fills.get(z.get("borderFillIDRef") or "")]
    rows = []
    for tr in (e for e in tb if _tag(e) == "tr"):
        row = []
        for tc in (e for e in tr if _tag(e) == "tc"):
            kid = {_tag(e): e for e in tc}
            span, addr = kid["cellSpan"], kid["cellAddr"]
            lines = [_ws(x) for q in kid["subList"] if _tag(q) == "p" for x in _hwpx_ptext(q).split("\n")]
            cell: dict[str, Any] = {"t": "\n".join(x for x in lines if x)}
            for k, a in (("cs", "colSpan"), ("rs", "rowSpan")):
                if int(span.get(a) or 1) > 1:
                    cell[k] = int(span.get(a) or 1)
            r, c = int(addr.get("rowAddr") or 0), int(addr.get("colAddr") or 0)
            fill = fills.get(tc.get("borderFillIDRef") or "")
            for z in zones:
                if int(z.get("startRowAddr") or 0) <= r <= int(z.get("endRowAddr") or 0) \
                        and int(z.get("startColAddr") or 0) <= c <= int(z.get("endColAddr") or 0):
                    fill = fills[z.get("borderFillIDRef") or ""]
            if fill:
                cell["fill"] = fill
            row.append(cell)
        rows.append(row)
    return rows


def table_text(rows: list[list[dict[str, Any]]]) -> str:
    """표를 본문 글로 — 행은 줄, 칸은 ' | '. 화면은 같은 자리에 표를 그린다(clause["tables"])."""
    return "\n".join(" | ".join(_ws(c["t"]) for c in r) for r in rows)


def place_tables(bno: str, clauses: list[dict[str, Any]], blocks: list[dict[str, Any]]) -> int:
    """표가 든 조항만 공식 한글 파일의 문단·표로 다시 짠다(PDF 는 표의 칸을 줄로 뭉개 본문과 각주에 흩어 놓는다).
    본문에는 표가 있던 자리에 table_text 한 문단이 들어가고, clause["tables"] 가 그 문단 번호와 칸을 갖는다.
    PDF 에서 읽은 글자와 한 자라도 다르면 멈춘다 — 빠진 글이나 다른 판을 조용히 싣지 않는다."""
    def bare(s: str) -> str:
        return re.sub(r"\s+", "", s).translate(_FLAT)
    heads: list[tuple[int, dict[str, Any]]] = []
    at = 0
    for c in clauses:
        want = {bare(f"{c['number']}. {c['title']}"), bare(c["number"] + c["title"])}
        i = next((i for i in range(at, len(blocks)) if bare(blocks[i].get("p", "")) in want), None)
        if i is not None:
            heads.append((i, c))
            at = i + 1
    done = 0
    for (i, c), end in zip(heads, [h[0] for h in heads[1:]] + [len(blocks)]):
        part = blocks[i + 1:end]
        if not any("rows" in b for b in part):
            continue
        paras, tables = [], []
        for b in part:
            if "rows" in b:
                tables.append({"at": len(paras), "rows": b["rows"]})
                paras.append(table_text(b["rows"]))
            else:
                if "foot" in b and tables:
                    tables[-1]["foot"] = len(paras)
                paras.append(b.get("p") or b["foot"])
        cells = "".join(x["t"] for t in tables for r in t["rows"] for x in r)
        text = "".join(b.get("p") or b.get("foot") or "" for b in part)
        got, had = Counter(bare(text + cells)), Counter(bare(c["text"] + "".join(c["notes"])))
        if got != had:
            raise RuntimeError(f"{bno} {c['number']}: 표를 넣은 글자가 PDF 와 달라 멈춤, 기존 원문 유지 "
                               f"(한글 파일에만 {sum((got - had).values())}자, PDF 에만 {sum((had - got).values())}자)")
        c["text"], c["tables"], c["notes"] = "\n\n".join(paras), tables, []
        done += 1
    return done


#: [2026-12-24] PDF 의 표를 칸 그대로 살리는 문서. 줄 읽기는 칸을 섞어 등급과 한도의 짝을 잃는다.
PDF_TABLE_DOCS = ("annex1", "q7", "q10")
_TABLE_CAPTION = re.compile(r"^Table (\d+|[IVX]+): ")
#: 제목 문단 없이 머리 행으로 바로 시작하는 표 — 첫 칸 글(ICH Q10 부속서 1).
PDF_TABLE_NO_CAPTION = ("Scenario",)
#: 칸마다 줄 단위로 색을 칠해 PyMuPDF 가 칸을 잘게 쪼개는 표 — 원본 선의 좌표를 준다. 첫 행은 첫 칸 + 합친 칸.
#: 회색 칸(원문의 뜻: 이 지침을 적용하는 단계)과 표 아래 화살표 글도 같이 읽는다(ICH Q7 표 1).
PDF_TABLE_GRID = {("q7", "1"): ((57, 152, 234, 312, 395, 461, 531), (111, 144, 211, 277, 344, 398, 453, 519, 573))}


def pdf_table_rows(raw: list[list["str | None"]]) -> list[list[dict[str, Any]]]:
    """PyMuPDF 표(합친 칸의 나머지는 None) → 화면용 행. None 은 같은 행 왼쪽 칸에, 왼쪽이 없으면 윗칸에 합친다.
    칸 안에서 줄만 바뀐 글은 잇고 '- '·'• ' 로 시작하는 목록 줄은 줄바꿈을 남긴다. 단위의 위첨자는 본문과 같이 'm[3]'."""
    rows: list[list[dict[str, Any]]] = []
    at: dict[tuple[int, int], dict[str, Any]] = {}
    for r, line in enumerate(raw):
        row: list[dict[str, Any]] = []
        for c, t in enumerate(line):
            if t is not None:
                t = re.sub(r"(?<=[a-z]-)\n(?=[a-z])", "", t.strip().replace("\uf0b7", "•"))      # 줄 끝에서 끊긴 하이픈
                t = re.sub(r"\s*\n(?!- |• )", " ", t)
                cell = {"t": re.sub(r"(/ ?m)3\b", r"\1[3]", t)}
                row.append(cell)
            elif row:
                cell = row[-1]
                cell["cs"] = cell.get("cs", 1) + 1
            else:
                cell = at[(r - 1, c)]
                cell["rs"] = cell.get("rs", 1) + 1
            at[(r, c)] = cell
        rows.append(row)
    return rows


#: EU GMP Annex 2 머리말의 표 1 — 두 쪽에 걸친다. (쪽 순서대로 가로선 좌표) 와 세로선 좌표.
ANNEX2_XS = (65, 137, 215, 293, 371, 473, 539)
ANNEX2_YS = ((559, 594, 661), (71, 106, 194, 270, 334, 397, 447, 524))


def annex2_front_table(pages: list[Any], paras: list[str]) -> tuple[list[str], dict[str, Any]]:
    """Annex 2 표 1 → (제목·표·표 아래 글 문단들, 표). 쪽 넘김으로 갈라진 첫 행은 한 행으로 잇는다.
    칸 글자를 모은 것이 본문에서 뽑은 글자(paras)와 다르면 멈춘다."""
    first = next(i for i, p in enumerate(pages) if "Table 1. Illustrative guide" in p.get_text())
    a = pdf_grid_table(pages[first], ANNEX2_XS, ANNEX2_YS[0], lead=2)["rows"]
    b = pdf_grid_table(pages[first + 1], ANNEX2_XS, ANNEX2_YS[1], lead=0)["rows"]
    for c, more in zip(a[-1], b[0]):
        c["t"] = " ".join(x for x in (c["t"], more["t"]) if x)
    rows = a + b[1:]

    def bare(s: str) -> Counter:
        return Counter(re.sub(r"\s+", "", s))
    tail = next((i for i, p in enumerate(paras) if p.startswith("Increasing GMP requirements")), len(paras))
    if bare("".join(paras[1:tail])) != bare("".join(c["t"] for r in rows for c in r)):
        raise RuntimeError("annex2: 표 1 의 글자가 본문과 달라 멈춤")
    return [paras[0], table_text(rows), *paras[tail:]], {"rows": rows}


def pdf_grid_table(page: Any, xs: tuple[int, ...], ys: tuple[int, ...], lead: int = 1) -> dict[str, Any]:
    """선 좌표로 읽는 표. 줄의 왼쪽 끝과 가운데 높이로 칸을 정하고, 칸과 겹치는 회색 네모를 fill 로 남긴다.
    lead = 첫 행에서 따로 선 칸 수(나머지는 한 칸으로 합쳐져 있다). 0 = 합친 머리가 없는 이어진 쪽.
    위첨자 각주 번호는 본문과 같이 '[n]' 으로 적는다."""
    def cell_text(spans: list[dict[str, Any]]) -> str:
        return "".join(f"[{s['text']}]" if s["flags"] & 1 and s["text"].strip().isdigit() else s["text"] for s in spans).strip()
    raw: list[list[Any]] = [[""] * (len(xs) - 1) for _ in ys[1:]]
    foot = ""
    for b in pdf_page_dict(page)["blocks"]:
        for ln in b.get("lines", ()):
            x, y, t = ln["bbox"][0], (ln["bbox"][1] + ln["bbox"][3]) / 2, cell_text(ln["spans"])
            if t and ys[0] < y < ys[-1]:
                r = max(i for i, v in enumerate(ys) if v < y)
                c = max(i for i, v in enumerate(xs) if v < x)
                if lead and not r:
                    c = min(lead, c)
                raw[r][c] += ("\n" if raw[r][c] else "") + t
            elif t and ys[-1] < y < page.rect.height * 0.92:
                foot += (" " if foot else "") + t
    if lead:
        raw[0][lead + 1:] = [None] * (len(xs) - lead - 2)
    rows = pdf_table_rows(raw)
    for g in page.get_drawings():
        k, q = g.get("fill"), g["rect"]
        if k and max(k) - min(k) < 0.02 and 0.5 < k[0] < 0.95:
            for r in range(1 if lead else 0, len(rows)):
                for c in range(len(xs) - 1):
                    if max(abs(q.x0 - xs[c]), abs(q.x1 - xs[c + 1]), abs(q.y0 - ys[r]), abs(q.y1 - ys[r + 1])) < 2:
                        rows[r][c]["fill"] = "gray"
    return {"rows": rows, "foot_text": foot}


def pdf_tables(path: Path, doc: str = "") -> dict[str, dict[str, Any]]:
    """PDF 의 'Table n:' 제목 바로 아래에 선으로 그린 표 → {n: {"rows": 행}}.
    첫 행 둘째 칸에 굵은 글씨가 없으면 머리 행이 없는 표다("head": 0 — Annex 1 표 3·4)."""
    import fitz
    out: dict[str, dict[str, Any]] = {}
    for page in fitz.open(str(path)):
        caps = sorted((ln["bbox"][1], mt.group(1)) for b in page.get_text("dict")["blocks"]
                      for ln in b.get("lines", ())
                      if (mt := _TABLE_CAPTION.match(_ws("".join(x["text"] for x in ln["spans"])))))
        for n in [n for _, n in caps if (doc, n) in PDF_TABLE_GRID]:
            if page.get_drawings():      # 차례 쪽에는 선이 없다
                out[n] = pdf_grid_table(page, *PDF_TABLE_GRID[(doc, n)])
        bare_head = any(k in page.get_text() for k in PDF_TABLE_NO_CAPTION)
        for t in page.find_tables().tables if caps or bare_head else ():
            above = [n for y, n in caps if y < t.bbox[1]]
            first = (t.extract()[0][0] or "").strip()
            if first in PDF_TABLE_NO_CAPTION:
                above = [first]
            if above and above[-1] not in out:
                spans = [x for b in page.get_text("dict", clip=t.rows[0].cells[1])["blocks"]
                         for ln in b.get("lines", ()) for x in ln["spans"] if x["text"].strip()]
                out[above[-1]] = {"rows": pdf_table_rows(t.extract()),
                                  **({} if any(x["flags"] & 16 for x in spans) else {"head": 0})}
    return out


def place_pdf_tables(doc: str, clauses: list[dict[str, Any]],
                     tables: dict[str, dict[str, Any]]) -> int:
    """'Table n: …' 문단 아래 뭉개진 문단들을 표 한 문단(table_text)으로 바꾸고 clause["tables"] 를 단다.
    바꿀 문단들의 글자가 칸의 글자와 한 자라도 다르면 멈춘다 — 빠진 글을 조용히 싣지 않는다."""
    def bare(s: str) -> Counter:
        return Counter(re.sub(r"\s+", "", s))
    done = 0
    for c in clauses:
        paras = c["text"].split("\n\n")
        placed = []
        for i, p in enumerate(paras):
            if placed and i < placed[-1][1]:
                continue            # 이미 표로 바꿀 문단
            mt = _TABLE_CAPTION.match(p)
            key = mt.group(1) if mt else next((k for k in PDF_TABLE_NO_CAPTION if k in tables and p.startswith(k + " ")), "")
            if not key:
                continue
            at = i + 1 if mt else i
            table = tables.get(key)
            if table is None:
                raise RuntimeError(f"{doc} {c['number']}: PDF 에서 표 {key} 을 찾지 못해 멈춤")
            want = bare("".join(x["t"] for r in table["rows"] for x in r))
            end = next((j for j in range(at + 1, len(paras) + 1) if bare("".join(paras[at:j])) == want), None)
            if end is None:
                raise RuntimeError(f"{doc} {c['number']}: 표 {key} 의 글자가 본문과 달라 멈춤")
            placed.append((at, end, table))
        for a, b, table in reversed(placed):
            paras[a:b] = [table_text(table["rows"])] + ([table["foot_text"]] if table.get("foot_text") else [])
        if placed:
            shift, c["tables"] = 0, []
            for a, b, table in placed:
                foot = 1 if table.get("foot_text") else 0
                c["tables"].append({"at": a - shift, **{k: v for k, v in table.items() if k != "foot_text"},
                                    **({"foot": a - shift + 1} if foot else {})})
                shift += b - a - 1 - foot
            c["text"] = "\n\n".join(paras)
            done += len(placed)
    return done


def respace(text: str, official: list[str]) -> tuple[str, int]:
    """본문의 띄어쓰기만 공식 한글 파일대로 맞춘다. 글자는 한 자도 바꾸지 않는다.
    공백을 뺀 글자가 한글 파일에 그대로 있는 문단만 고치고, 없는 문단(표·그림 글자)은 두고 개수를 돌려준다."""
    chars: list[str] = []
    gaps: list[bool] = []
    for p in official:
        gap = True
        for ch in p:
            if ch.isspace():
                gap = True
            else:
                chars.append(ch)
                gaps.append(gap)
                gap = False
    full, cur, missed = "".join(chars), 0, 0
    out: list[str] = []
    for para in text.split("\n\n"):
        bare = re.sub(r"\s+", "", para)
        flat = bare.translate(_FLAT)
        at = full.find(flat, cur) if bare else -1
        if at < 0 and bare:
            at = full.find(flat)
        if at < 0:
            missed += bool(bare)
            out.append(para)
            continue
        out.append("".join((" " if k and gaps[at + k] else "") + ch for k, ch in enumerate(bare)))
        cur = at + len(bare)
    return "\n\n".join(out), missed


def official_hwpx(bno: str, href: str | None, dest: Path) -> list[str]:
    """별표의 공식 한글 파일 → 문단. 못 받으면 PDF 띄어쓰기로 조용히 넘어가지 않고 까닭을 적어 멈춘다."""
    import zipfile
    why = "한글 파일을 못 받아 멈춤, 기존 원문 유지"
    if not href:
        raise RuntimeError(f"{bno}: {why} (화면에 한글 파일 링크 없음)")
    try:
        paras = hwpx_paragraphs(_fetch("https://www.law.go.kr/LSW/" + href, dest).read_bytes())
    except (subprocess.CalledProcessError, OSError, RuntimeError, zipfile.BadZipFile, ET.ParseError) as exc:
        dest.unlink(missing_ok=True)   # 잘못 받은 파일을 다음 실행이 다시 쓰지 않게
        raise RuntimeError(f"{bno}: {why} ({type(exc).__name__}: {exc})") from exc
    if not paras:
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"{bno}: {why} (본문 문단 0개)")
    return paras


def build_mfds(dl: Path, seq: str) -> dict[str, Any]:
    name = MFDS_RULE["name"]
    body_url = MFDS_RULE["body"].format(seq=seq)
    body = _fetch(body_url, dl / "mfds_body.html").read_text(encoding="utf-8")
    parsed = parse_mfds_articles(body)
    meta = parsed["meta"]
    version = " · ".join(v for v in (meta.get("notice"), f"시행 {meta['effective']}" if meta.get("effective") else "") if v)
    docs, clauses = [], []
    docs.append({"key": "rule", "code": f"{name} 조문", "title": "", "url": MFDS_RULE["page"],
                 "version": version, "front_matter": ""})
    for a in parsed["articles"]:
        slug = a["number"].replace("제", "").replace("조의", "-").replace("조", "")
        clauses.append({"id": f"mfds_gmp/rule/{slug}", "source": "mfds_gmp", "doc": "rule",
                        "number": a["number"], "slug": slug, "code": f"{name} {a['number']}",
                        "title": a["title"], "path": [], "text": a["text"], "notes": [],
                        "chars": len(a["text"]), "sha": _sha(a["text"]), "url": MFDS_RULE["page"]})
    import html as _h
    rows = re.findall(r'href="([^"]*flSeq=\d+&amp;flNm=([^"&]*)&amp;bylClsCd=\d+)">\s*<img alt="PDF', body)
    from urllib.parse import unquote_plus
    # 같은 화면의 한글 파일 — PDF 는 줄이 바뀐 자리의 띄어쓰기를 잃으므로 띄어쓰기의 정본으로 쓴다(2026-12-23).
    hwp = {unquote_plus(nm): href for href, nm in re.findall(
        r'href="([^"]*flSeq=\d+&amp;flNm=([^"&]*)&amp;bylClsCd=\d+)">\s*<img alt="HWP', body)}
    for href, nm in rows:
        label = unquote_plus(nm)
        bm = re.match(r"\[별표 (\d+)(?:의(\d+))?\]\s*(.*)$", label)
        if not bm:
            continue
        key = f"byl{bm.group(1)}" + (f"-{bm.group(2)}" if bm.group(2) else "")
        bno = f"별표 {bm.group(1)}" + (f"의{bm.group(2)}" if bm.group(2) else "")
        url = "https://www.law.go.kr/LSW/" + _h.unescape(href)
        pdf = _fetch(url, dl / f"mfds_{key}.pdf")
        res = split_kor_byl(kor_pdf_lines(pdf))
        official = official_hwpx(bno, _h.unescape(hwp.get(label, "")), dl / f"mfds_{key}.hwpx")
        missed = 0
        for c in res["clauses"]:
            c["text"], n = respace(c["text"], official)
            missed += n
        if missed:
            print(f"  {bno}: 한글 파일에서 찾지 못한 문단 {missed}개(PDF 띄어쓰기 유지)")
        place_tables(bno, res["clauses"], hwpx_blocks((dl / f"mfds_{key}.hwpx").read_bytes()))
        code = f"{name} [{bno}]"
        docs.append({"key": key, "code": code, "title": bm.group(3).strip(), "url": url,
                     "version": version, "front_matter": res["front_matter"]})
        for c in res["clauses"]:
            slug = c["number"].replace(".", "-")
            clauses.append({"id": f"mfds_gmp/{key}/{slug}", "source": "mfds_gmp", "doc": key,
                            "number": c["number"], "slug": slug, "code": f"{code} {c['number']}",
                            "title": c["title"], "path": c["path"], "text": c["text"],
                            "notes": c["notes"], "chars": len(c["text"]), "sha": _sha(c["text"]),
                            "url": url, **({"tables": c["tables"]} if c.get("tables") else {})})
    return {"docs": docs, "clauses": clauses}


def merge_eu_docs(new: dict[str, Any]) -> dict[str, Any]:
    """새로 받은 EU 문서만 기존 eu_gmp.json 에 합친다 — 같은 키는 갈아 끼우고, 순서는 EU_DOCS 순서.
    다른 문서의 조항·해시는 한 글자도 바꾸지 않는다(그 조항의 번역이 낡지 않게)."""
    old = json.loads((OUT_DIR / "eu_gmp.json").read_text(encoding="utf-8"))
    keys = {d["key"] for d in new["docs"]}
    order = [d[0] for d in EU_DOCS]
    docs = [d for d in old["docs"] if d["key"] not in keys] + new["docs"]
    docs.sort(key=lambda d: order.index(d["key"]) if d["key"] in order else 99)
    pos = {k: i for i, k in enumerate(d["key"] for d in docs)}
    clauses = [c for c in old["clauses"] if c.get("doc") not in keys] + new["clauses"]
    clauses = sorted(enumerate(clauses), key=lambda ic: (pos.get(ic[1].get("doc"), 99), ic[0]))
    return {"docs": docs, "clauses": [c for _, c in clauses], "report": new["report"]}


def main(argv: Iterable[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--only", default="cfr21,eu_gmp,ich,mfds_gmp")
    ap.add_argument("--eu-docs", default="",
                    help="eu_gmp 에서 이 문서 키만 새로 받아 기존 eu_gmp.json 에 합친다(예: annex11,annex15). 나머지 문서·조항 해시는 그대로 — 진행 중인 번역이 낡지 않게.")
    ap.add_argument("--mfds-seq", default="2100000289860",
                    help="국가법령정보센터 행정규칙 일련번호(admRulSeq) — 개정되면 바뀐다(2026-12-22 현행: 제2026-89호, 2026-12-18 시행)")
    ap.add_argument("--retrieved", required=True, help="수집일 YYYY-MM-DD(결정론 — now() 를 쓰지 않는다)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    want = set(a.only.split(","))
    if "cfr21" in want:
        b = build_cfr(a.download_dir)
        print("cfr21", len(b["clauses"]), write_source("cfr21", b, a.retrieved))
    if "eu_gmp" in want and a.eu_docs:
        keys = [k for k in a.eu_docs.split(",") if k]
        b = merge_eu_docs(build_pdf_source("eu_gmp", [d for d in EU_DOCS if d[0] in keys], a.download_dir))
        print("eu_gmp(merge)", len(b["clauses"]), "; ".join(b["report"]), write_source("eu_gmp", b, a.retrieved))
    elif "eu_gmp" in want:
        b = build_pdf_source("eu_gmp", EU_DOCS, a.download_dir)
        print("eu_gmp", len(b["clauses"]), "; ".join(b["report"]), write_source("eu_gmp", b, a.retrieved))
    if "ich" in want:
        b = build_pdf_source("ich", ICH_DOCS, a.download_dir)
        print("ich", len(b["clauses"]), "; ".join(b["report"]), write_source("ich", b, a.retrieved))
    if "mfds_gmp" in want:
        b = build_mfds(a.download_dir, a.mfds_seq)
        print("mfds_gmp", len(b["clauses"]), write_source("mfds_gmp", b, a.retrieved))
    print("queue", write_translation_queue(a.retrieved))
    return 0


if __name__ == "__main__":
    sys.exit(main())
