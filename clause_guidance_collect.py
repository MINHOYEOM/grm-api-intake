#!/usr/bin/env python3
"""가이던스 문서 4건 → 조항 단위 정적 데이터(`web/data/clauses/{fda_guidance,mhra_guidance}.json`).

대상(2026-12-19 · 대표 결정 12-18: 공식 국문본이 없는 개방 라이선스 문서에 국문 참고 번역을 붙인다):
  · FDA «Data Integrity and Compliance With Drug CGMP: Questions and Answers» (2018-12)
  · FDA «Process Validation: General Principles and Practices» (2011-01)
  · FDA «Investigating Out-of-Specification (OOS) Test Results for Pharmaceutical Production» (Rev. 1, 2022-05)
  · MHRA «'GXP' Data Integrity Guidance and Definitions» (Rev 1, 2018-03)
FDA 가이던스는 미국 연방정부 저작물(공중 영역), MHRA 는 Open Government Licence v3.0 이다(web/data/clauses/SOURCES.md).

원문은 공식 PDF 이고, 이 PC 는 보안 프로그램이 PDF 저장을 암호화하므로 **PDF 는 CI 러너에서만** 받는다.
러너가 PDF 에서 줄 단위 행(`pdf_rows`)만 뽑아 올리면, 그 행 JSON(텍스트)으로 조항을 만든다(`build_*` 는 순수 함수).

사용:
    python clause_guidance_collect.py dump  --pdf <pdf> --out <rows.json>          # 러너·PDF 가 있는 곳(PyMuPDF)
    python clause_guidance_collect.py build --rows-dir <폴더> --retrieved YYYY-MM-DD [--only fda_guidance,mhra_guidance]
        (폴더에 di.json·pv.json·oos.json·mhra.json — `dump` 결과)
★파일 이름을 `library_collect_*` 로 짓지 않는다(자료실 플러그인 자동 발견 규약).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "web" / "data" / "clauses"
SCHEMA = "grm-clause-text/v1"
UA = "GRM-Clause-Text/1.0 (+https://github.com/MINHOYEOM/grm-api-intake)"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ── 원천 메타(출처·이용 조건) ────────────────────────────────────────────────
SOURCES: dict[str, dict[str, Any]] = {
    "fda_guidance": {
        "title": "FDA guidance — Data Integrity Q&A (2018) · Process Validation (2011) · OOS Test Results (Rev. 1, 2022)",
        "publisher": "U.S. Food and Drug Administration (FDA)",
        "url": "https://www.fda.gov/regulatory-information/search-fda-guidance-documents",
        "license": "U.S. federal government work — public domain (17 U.S.C. §105). "
                   "FDA guidance documents contain nonbinding recommendations; the Korean text is a GRM reference "
                   "translation, not an official FDA translation.",
        "license_url": "https://www.fda.gov/about-fda/about-website/website-policies#linking",
        "full_text": True,
    },
    "mhra_guidance": {
        "title": "MHRA — 'GXP' Data Integrity Guidance and Definitions (Revision 1, March 2018)",
        "publisher": "Medicines and Healthcare products Regulatory Agency (MHRA), UK",
        "url": "https://www.gov.uk/government/publications/guidance-on-gxp-data-integrity",
        "license": "Contains public sector information licensed under the Open Government Licence v3.0. "
                   "© Crown copyright. The Korean text is a GRM reference translation, not an official MHRA "
                   "translation, and is not endorsed by MHRA.",
        "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
        "full_text": True,
    },
}

# 문서 정의: (원천, 키, 코드, 제목, 공식 주소, 판 표기, 행 파일 이름, 파서 키)
DOCS: list[dict[str, Any]] = [
    {"source": "fda_guidance", "key": "data-integrity-qa", "code": "FDA Data Integrity Q&A",
     "title": "Data Integrity and Compliance With Drug CGMP: Questions and Answers",
     "url": "https://www.fda.gov/media/119267/download",
     "version": "Final guidance — December 2018", "rows": "di", "parser": "fda_di", "start_page": 5},
    {"source": "fda_guidance", "key": "process-validation", "code": "FDA Process Validation",
     "title": "Process Validation: General Principles and Practices",
     "url": "https://www.fda.gov/media/71021/download",
     "version": "Final guidance — January 2011 (Revision 1)", "rows": "pv", "parser": "fda_outline", "start_page": 4,
     "merge_into": {"II": "I"}},
    {"source": "fda_guidance", "key": "oos-investigation", "code": "FDA OOS Guidance",
     "title": "Investigating Out-of-Specification (OOS) Test Results for Pharmaceutical Production",
     "url": "https://www.fda.gov/media/158416/download",
     "version": "Final guidance — Revision 1, May 2022", "rows": "oos", "parser": "fda_outline", "start_page": 4,
     "merge_into": {"III.A": "III", "IV.A": "IV"}},
    {"source": "mhra_guidance", "key": "gxp-data-integrity", "code": "MHRA GXP Data Integrity",
     "title": "'GXP' Data Integrity Guidance and Definitions",
     "url": "https://assets.publishing.service.gov.uk/media/5aa2b9ede5274a3e391e37f3/MHRA_GxP_data_integrity_guide_March_edited_Final.pdf",
     "version": "Rev 1, March 2018; GOV.UK page updated 2021-09-27", "rows": "mhra", "parser": "mhra",
     "start_page": 3, "table_from": 20, "merge_into": {"6.12": "6.13"},
     # PDF 에는 없고 GOV.UK 게시 페이지 본문에만 있는 절(2021-09-27 추가) — 페이지 원문 그대로 한 조항으로 싣는다.
     "extra_clauses": [{
         "number": "GLP", "title": "Good Laboratory Practice (GLP)", "path": [],
         "url": "https://www.gov.uk/government/publications/guidance-on-gxp-data-integrity",
         "text": ("Since the release of the MHRA Guidance on GxP Data Integrity in March 2018 the OECD has issued an "
                  "Advisory Document on Data Integrity (released 20 September 2021) which takes precedence over the "
                  "MHRA GXP Data Integrity Guidance due to the UK\u2019s membership of the OECD Mutual Acceptance of "
                  "Data System.\n\n"
                  "The MHRA GXP Data Integrity Guidance was always intended to sit alongside additional regulatory "
                  "guidance and should also continue to be used to supplement and support UK GLP facilities as it "
                  "provides additional guidance primarily associated with the importance of a supportive organisational "
                  "culture in order to embed and foster a strong data integrity culture within organisations."),
         "notes": ["Source: GOV.UK publication page \u201cGuidance on GxP data integrity\u201d, section "
                   "\u201cGood Laboratory Practice (GLP)\u201d, added 2021-09-27 "
                   "(https://www.gov.uk/government/publications/guidance-on-gxp-data-integrity). Not part of the PDF."]}]},
]


# ── 1. PDF → 줄 행(러너에서만) ───────────────────────────────────────────────
def pdf_rows(path: Path) -> list[dict[str, Any]]:
    """PyMuPDF 로 줄 단위 행을 뽑는다. 위첨자 각주 번호는 `[n]` 으로 남긴다(원문 보존)."""
    import fitz  # PyMuPDF — 수집 때만 필요

    rows: list[dict[str, Any]] = []
    doc = fitz.open(str(path))
    for pno, page in enumerate(doc, 1):
        h = float(page.rect.height)
        for b in page.get_text("dict")["blocks"]:
            if b.get("type"):
                continue
            for ln in b["lines"]:
                spans = [s for s in ln["spans"] if s["text"]]
                if not any(s["text"].strip() for s in spans):
                    continue
                main = max(spans, key=lambda s: len(s["text"].strip()))
                parts, nb, ni, nt = [], 0, 0, 0
                for s in spans:
                    t = s["text"]
                    if (s["flags"] & 1) and s["size"] < main["size"] * 0.85 and t.strip().isdigit():
                        lead = t[: len(t) - len(t.lstrip())]
                        trail = t[len(t.rstrip()):]
                        t = f"{lead}[{t.strip()}]{trail}"
                    parts.append(t)
                    n = len(s["text"].strip())
                    nt += n
                    nb += n if (s["flags"] & 16 or "Bold" in s["font"]) else 0
                    ni += n if (s["flags"] & 2 or "Italic" in s["font"]) else 0
                rows.append({"p": pno, "h": round(h, 1), "y": round(ln["bbox"][1], 1), "x": round(ln["bbox"][0], 1),
                             "x1": round(ln["bbox"][2], 1), "sz": round(main["size"], 1),
                             "b": nb * 2 > nt, "i": ni * 2 > nt, "t": "".join(parts)})
    return rows


# ── 2. 행 → 논리 줄 ─────────────────────────────────────────────────────────
@dataclass
class L:
    p: int
    y: float
    x: float          # 첫 조각의 왼쪽
    xt: float         # 마지막 조각(본문)의 왼쪽 — 번호 칸 오른쪽의 글자 시작
    x1: float
    sz: float
    b: bool
    i: bool
    t: str
    h: float = 792.0


def merge_rows(rows: list[dict[str, Any]], tol: float = 1.6, max_gap: float = 70.0,
               no_merge_from: int = 10**6) -> list[L]:
    """같은 쪽·같은 기준선(±tol)의 행을 x 순서로 합친다(번호 칸과 본문 칸이 다른 블록인 문서)."""
    out: list[L] = []
    for r in rows:
        cur = L(r["p"], r["y"], r["x"], r["x"], r["x1"], r["sz"], r["b"], r["i"], r["t"], r.get("h", 792.0))
        prev = out[-1] if out else None
        if prev is not None and prev.p == cur.p and cur.p < no_merge_from and abs(prev.y - cur.y) <= tol and prev.x1 - 1 <= cur.x <= prev.x1 + max_gap:
            glue = "" if prev.t.endswith(" ") or cur.t.startswith(" ") else " "
            prev.t = prev.t + glue + cur.t
            prev.xt = cur.x
            prev.x1 = max(prev.x1, cur.x1)
            prev.b = prev.b and cur.b
            prev.i = prev.i and cur.i
            continue
        out.append(cur)
    return out


def _clean(s: str) -> str:
    s = s.replace("\u00a0", " ").replace("\u00ad", "")
    return re.sub(r"[ \t]+", " ", s).strip()


# ── 3. 문단 만들기 ───────────────────────────────────────────────────────────
_BULLET = re.compile(r"^(?:[•▪◦·]\s|\(?[a-z]{1,4}\)\s|\(?[ivx]{1,5}[.)]\s|\d{1,2}\)\s)")
_NUM_ITEM = re.compile(r"^\d{1,2}\.\s+\S")


def to_paragraphs(lines: list[L], lh: float, base_x: float | None = None, short_break: float = 0.0) -> list[str]:
    """줄 → 문단. 쪽 안: 줄 사이가 줄높이의 1.35배 넘으면 문단 끝. 글머리·항목 번호는 새 문단.
    쪽 넘김: 앞 쪽 마지막 줄이 짧으면(오른쪽 여백까지 못 미치면) 문단이 끝난 것, 아니면 잇는다."""
    if not lines:
        return []
    right = short_break or max(l.x1 for l in lines)
    paras: list[list[str]] = []
    prev: L | None = None
    base = base_x if base_x is not None else min(l.x for l in lines)
    for l in lines:
        t = _clean(l.t)
        if not t:
            continue
        new = prev is None
        if prev is not None:
            if l.p != prev.p:
                new = (prev.x1 < right - 28 and (bool(re.search(r'[.:;?!)\]"”’]\s*$', prev.t)) or (t[:1].isupper() and not re.search(r'\b(?:and|or|of|the|to|in|for|a|an|with|by|on)\s*$', prev.t)))) or bool(_BULLET.match(t))
            else:
                new = (l.y - prev.y) > lh * 1.35 or bool(_BULLET.match(t)) or \
                    (bool(short_break) and prev.x1 < right - 40 and (bool(re.search(r'[.:;?!)\]"”’]\s*$', prev.t)) or (t[:1].isupper() and not re.search(r'\b(?:and|or|of|the|to|in|for|a|an|with|by|on)\s*$', prev.t)))) or \
                    bool(_NUM_ITEM.match(t) and l.x > base + 6)
        if new:
            paras.append([t])
        else:
            paras[-1].append(t)
        prev = l
    return [_join(p) for p in paras]


def _join(parts: list[str]) -> str:
    out = parts[0]
    for t in parts[1:]:
        last = out.rsplit(" ", 1)[-1]
        if "://" in last and not last.endswith((".", ",", ";")) or (last.startswith("(http") and not last.endswith(")")) \
                or ("/" in last and "http" in last and not last.endswith((".", ")"))):
            out += t       # 줄이 끝나며 끊긴 주소(URL) — 공백을 넣지 않는다
        elif out.endswith("-") and t[:1].isalpha() and (len(out) < 2 or out[-2].isalpha()):
            out += t       # 줄 끝 하이픈 — 복합어든 음절 나눔이든 하이픈을 지키고 붙인다("open-" + "ended")
        else:
            out += " " + t
    return re.sub(r"\s+([,.;:?)])", r"\1", re.sub(r"\s{2,}", " ", out)).strip()


def modal_line_height(lines: list[L]) -> float:
    from collections import Counter
    c: Counter = Counter()
    for a, b in zip(lines, lines[1:]):
        if a.p == b.p and a.sz == b.sz and 0 < b.y - a.y < 20:
            c[round(b.y - a.y, 1)] += 1
    return c.most_common(1)[0][0] if c else 13.0


# ── 4. 절 구조 ───────────────────────────────────────────────────────────────
@dataclass
class Sec:
    number: str
    title: str
    level: int
    lines: list[L] = field(default_factory=list)
    paras: list[str] | None = None      # 직접 만든 문단(표 등)
    notes: list[str] = field(default_factory=list)
    path: list[str] = field(default_factory=list)


def _roman(s: str) -> bool:
    return bool(re.fullmatch(r"[IVX]{1,5}", s))


_FOOT_START = re.compile(r"^(\d{1,2})\s+(?=\S)")


def split_footnotes(lines: list[L], body_sz: float) -> tuple[list[L], list[tuple[int, str]]]:
    """본문보다 작은 글씨 줄(쪽 아래 각주)을 떼어 [(번호, 문장)] 로. 각주 한 개는 번호로 시작하고 다음 줄들이 이어진다."""
    body: list[L] = []
    notes: list[list[Any]] = []
    for l in lines:
        if l.sz <= 10.5 < body_sz:
            m = _FOOT_START.match(_clean(l.t))
            if m:
                notes.append([int(m.group(1)), [_clean(l.t)[m.end():]]])
            elif notes:
                notes[-1][1].append(_clean(l.t))
            continue
        body.append(l)
    return body, [(n, _join(parts)) for n, parts in notes]


def attach_notes(secs: list[Sec], notes: list[tuple[int, str]]) -> list[int]:
    """각주 번호 n 을 `[n]` 표지가 처음 나오는 절의 notes 에 단다. 표지가 없는 각주 번호를 돌려준다(검증용)."""
    orphans = []
    for n, txt in notes:
        tag = f"[{n}]"
        hit = None
        for s in secs:
            texts = s.paras if s.paras is not None else [_clean(l.t) for l in s.lines]
            if any(tag in t for t in texts) or tag in s.title:
                hit = s
                break
        if hit is None:
            orphans.append(n)
        else:
            hit.notes.append(f"{n}. {txt}")
    return orphans


# 4a. FDA — 로마 숫자 장·알파벳 절·숫자 항(PV·OOS), 질의응답(DI)
_H1 = re.compile(r"^([IVX]{1,5})\.\s+(\S.*)$")
_H2 = re.compile(r"^([A-Z])\.\s+(\S.*)$")
_H3 = re.compile(r"^(\d{1,2})\.\s+(\S.*)$")
_HQ = re.compile(r"^(\d{1,2})\.\s+(\S.*)$")
_HQS = re.compile(r"^([a-z])\.\s+(\S.*)$")
_BARE = re.compile(r"^(GLOSSARY|REFERENCES|ATTACHMENT[A-Z ]*)$")


def _absorb_title(lines: list[L], i: int, same: Callable[[L], bool]) -> tuple[str, int]:
    """머리글 줄 i 의 제목 + 같은 서식으로 이어지는 줄들."""
    parts = [_clean(lines[i].t)]
    j = i + 1
    while j < len(lines) and lines[j].p == lines[i].p and same(lines[j]) and \
            0 < lines[j].y - lines[j - 1].y < 20 and not _marker_start(lines[j]):
        parts.append(_clean(lines[j].t))
        j += 1
    return " ".join(parts), j


def _marker_start(l: L) -> bool:
    t = _clean(l.t)
    return bool(_H1.match(t) or _H2.match(t) or _H3.match(t))


def parse_fda_outline(lines: list[L]) -> tuple[list[Sec], list[str]]:
    """PV·OOS — 굵은 로마 숫자(장)·굵은 대문자 알파벳(절)·기울임 숫자(항) 머리글."""
    secs: list[Sec] = []
    pre: list[L] = []
    stack: dict[int, str] = {}
    cur: Sec | None = None
    i = 0
    while i < len(lines):
        l = lines[i]
        t = _clean(l.t)
        head = None
        if l.b and (m := _H1.match(t)) and _roman(m.group(1)):
            head = (1, m.group(1), t, lambda x: x.b)
        elif l.b and (m := _H2.match(t)):
            head = (2, m.group(1), t, lambda x: x.b)
        elif l.i and not l.b and (m := _H3.match(t)):
            head = (3, m.group(1), t, lambda x: x.i and not x.b)
        elif l.b and _BARE.match(t):
            head = (1, t.title(), t, lambda x: x.b and not _marker_start(x))
        if head:
            lvl, num, _, same = head
            full, j = _absorb_title(lines, i, same)
            m = re.match(r"^(?:[IVX]{1,5}|[A-Z]|\d{1,2})\.\s+(.*)$", full)
            title = m.group(1) if m else full
            if lvl == 1 and num.endswith("."):
                num = num[:-1]
            stack = {k: v for k, v in stack.items() if k < lvl}
            stack[lvl] = num
            number = ".".join(stack[k] for k in sorted(stack))
            path = [stack_title for stack_title in _path_titles(secs, stack, lvl)]
            cur = Sec(number, title.strip(), lvl, path=path)
            secs.append(cur)
            i = j
            continue
        (cur.lines if cur else pre).append(l)
        i += 1
    return secs, [_clean(l.t) for l in pre]


def _path_titles(secs: list[Sec], stack: dict[int, str], lvl: int) -> list[str]:
    """상위 머리글의 '번호. 제목' 문자열 목록(ich.json 의 path 와 같은 꼴)."""
    out = []
    for k in sorted(stack):
        if k >= lvl:
            break
        num = ".".join(stack[kk] for kk in sorted(stack) if kk <= k)
        s = next((s for s in reversed(secs) if s.number == num and s.level == k), None)
        if s is not None:
            label = stack[k] if k else num
            out.append(f"{label}. {s.title}")
    return out


def parse_fda_di(lines: list[L]) -> tuple[list[Sec], list[str]]:
    """데이터 완전성 Q&A — 굵은 로마 장 + 굵은 숫자 질문(Q1…Q18) + 굵지 않은 소질문(a.…f.)."""
    secs: list[Sec] = []
    pre: list[L] = []
    cur: Sec | None = None
    roman_now = ""
    qnum = ""
    i = 0
    while i < len(lines):
        l = lines[i]
        t = _clean(l.t)
        if l.b and (m := _H1.match(t)) and _roman(m.group(1)):
            full, j = _absorb_title(lines, i, lambda x: x.b)
            roman_now, qnum = m.group(1), ""
            cur = Sec(m.group(1), re.sub(r"^[IVX]+\.\s+", "", full), 1)
            secs.append(cur)
            i = j
            continue
        if roman_now == "III" and l.b and (m := _HQ.match(t)):
            full, j = _absorb_title(lines, i, lambda x: x.b)
            qnum = m.group(1)
            cur = Sec(f"Q{qnum}", re.sub(r"^\d{1,2}\.\s+", "", full), 2,
                      path=["III. QUESTIONS AND ANSWERS"])
            secs.append(cur)
            i = j
            continue
        if roman_now == "III" and qnum and not l.b and (m := _HQS.match(t)) and l.x < 80:
            parts = [m.group(2)]
            j = i + 1
            while not parts[-1].rstrip().endswith("?") and j < len(lines) and lines[j].x > 100 and not lines[j].b:
                parts.append(_clean(lines[j].t))
                j += 1
            cur = Sec(f"Q{qnum}.{m.group(1)}", _join(parts), 3,
                      path=["III. QUESTIONS AND ANSWERS", f"{qnum}. " + next(s.title for s in secs if s.number == f"Q{qnum}")])
            secs.append(cur)
            i = j
            continue
        (cur.lines if cur else pre).append(l)
        i += 1
    return secs, [_clean(l.t) for l in pre]


# 4b. MHRA
_M_H1 = re.compile(r"^(\d{1,2})\.\s+(\S.*)$")
_M_H2 = re.compile(r"^(\d{1,2})\.\s*(\d{1,2})(?:\.\s*(\d{1,2}))?\.?\s+(\S.*)$")
_M_PARA = re.compile(r"^(\d{1,2}\.\d{1,2})\s*(?:\s(.*))?$")


def parse_mhra(lines: list[L]) -> tuple[list[Sec], list[str]]:
    secs: list[Sec] = []
    pre: list[L] = []
    cur: Sec | None = None
    top: Sec | None = None
    i = 0
    while i < len(lines):
        l = lines[i]
        t = _clean(l.t)
        if l.sz >= 13.5 and (m := _M_H1.match(t)):
            parts = [m.group(2)]
            j = i + 1
            while j < len(lines) and lines[j].sz >= 13.5 and lines[j].p == l.p and not _M_H1.match(_clean(lines[j].t)):
                parts.append(_clean(lines[j].t))
                j += 1
            top = cur = Sec(m.group(1), _join(parts), 1)
            secs.append(cur)
            i = j
            continue
        if l.b and l.sz < 13.5 and (m := _M_H2.match(t)):
            num = ".".join(g for g in m.group(1, 2, 3) if g)
            parts = [m.group(4)]
            j = i + 1
            while j < len(lines) and lines[j].b and lines[j].p == l.p and lines[j].x >= 70 and \
                    not _M_H2.match(_clean(lines[j].t)) and 0 < lines[j].y - lines[j - 1].y < 20:
                parts.append(_clean(lines[j].t))
                j += 1
            lvl = 2 if num.count(".") == 1 else 3
            cur = Sec(num, _join(parts), lvl, path=[f"{top.number}. {top.title}"] if top else [])
            secs.append(cur)
            i = j
            continue
        if not l.b and l.sz < 13.5 and (m := _M_PARA.match(t)) and l.x < 70 and top is not None and \
                top.number in {"2", "3", "4", "5"}:
            cur = Sec(m.group(1), "", 2, path=[f"{top.number}. {top.title}"])
            secs.append(cur)
            if m.group(2):
                l2 = L(l.p, l.y, l.xt, l.xt, l.x1, l.sz, l.b, l.i, m.group(2), l.h)
                cur.lines.append(l2)
            i += 1
            continue
        if l.sz < 13.5 and t == "Revision History":
            top = cur = Sec("Revision History", "Revision History", 1)
            secs.append(cur)
            i += 1
            continue
        (cur.lines if cur else pre).append(l)
        i += 1
    return secs, [_clean(l.t) for l in pre]


def mhra_table_paras(lines: list[L], header_terms: tuple[str, ...]) -> list[str]:
    """용어집 표(2열) → '용어: 정의' 문단. 행 경계 = 첫 열 줄이 직전 첫 열 줄보다 13.0pt 이상 아래(같은 용어의 둘째 줄은 12.7pt)."""
    col1 = [l for l in lines if l.x < 100]
    col2 = [l for l in lines if l.x >= 100]
    starts: list[float] = []
    prev = None
    for l in col1:
        if prev is None or l.p != prev.p or l.y - prev.y >= 12.95:
            starts.append((l.p, l.y))   # type: ignore[arg-type]
        prev = l
    rows: list[dict[str, list[str]]] = [{"t": [], "d": []} for _ in starts]

    def idx(p: int, y: float) -> int:
        k = 0
        for n, (sp, sy) in enumerate(starts):    # type: ignore[misc]
            if (sp, sy - 0.8) <= (p, y):
                k = n
        return k
    for l in col1:
        rows[idx(l.p, l.y)]["t"].append(_clean(l.t))
    for l in col2:
        rows[idx(l.p, l.y)]["d"].append(_clean(l.t))
    out = []
    for r in rows:
        term, dfn = " ".join(r["t"]), _join(r["d"]) if r["d"] else ""
        if term in header_terms:
            out.append(f"{term}: {dfn}" if dfn else term)
            continue
        out.append(f"{term}: {dfn}" if dfn else term)
    return out


def mhra_history_paras(lines: list[L]) -> list[str]:
    """개정 이력 표(3열) → 행마다 ' | ' 로 이은 문단."""
    rows: dict[tuple[int, float], list[L]] = {}
    for l in lines:
        rows.setdefault((l.p, round(l.y, 0)), []).append(l)
    return [" | ".join(_clean(c.t) for c in sorted(v, key=lambda c: c.x)) for _, v in sorted(rows.items())]


# ── 5. 문서 조립 ─────────────────────────────────────────────────────────────
def _split_cover(lines: list[L], start_page: int) -> tuple[list[L], list[L]]:
    return [l for l in lines if l.p < start_page], [l for l in lines if l.p >= start_page]


def build_doc(spec: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """한 문서 → {"doc": 문서 메타, "clauses": [...] , "report": 문자열, "orphans": [...]}."""
    all_lines = merge_rows(rows, no_merge_from=spec.get("table_from", 10**6))
    parser = spec["parser"]
    h = max((l.h for l in all_lines), default=792.0)
    noise = _noise_fn(parser, h)
    cover, body_all = _split_cover([l for l in all_lines if not noise(l)], spec["start_page"])
    body_sz = 11.0 if parser == "mhra" else 12.0
    notes: list[tuple[int, str]] = []
    if parser != "mhra":
        body_all, notes = split_footnotes(body_all, body_sz)
    lh = modal_line_height([l for l in body_all if abs(l.sz - body_sz) < 0.5])
    if parser == "fda_di":
        secs, pre = parse_fda_di(body_all)
    elif parser == "fda_outline":
        secs, pre = parse_fda_outline(body_all)
    else:
        secs, pre = parse_mhra(body_all)
    base_x = 72.0 if parser != "mhra" else None
    for s in secs:
        if parser == "mhra" and s.number == "7":
            s.paras = mhra_table_paras([l for l in s.lines if not (l.y < 200 and l.p == min(x.p for x in s.lines)
                                                                   and _clean(l.t) in ("Acronym or word or phrase", "Definition"))],
                                       ())
            hdr = [l for l in s.lines if _clean(l.t) in ("Acronym or word or phrase", "Definition")]
            if hdr:
                s.paras = [f"{_clean(sorted(hdr, key=lambda c: c.x)[0].t)}: {_clean(sorted(hdr, key=lambda c: c.x)[1].t)}"] + s.paras \
                    if len(hdr) == 2 else s.paras
        elif parser == "mhra" and s.number == "Revision History":
            s.paras = mhra_history_paras(s.lines)
        else:
            s.paras = to_paragraphs(s.lines, lh, base_x if parser != "mhra" else (min(l.x for l in s.lines) if s.lines else 0),
                                    short_break=(max(l.x1 for l in body_all) if parser == "mhra" else 0.0))
    orphans = attach_notes(secs, notes)
    cover_orphans = [n for n in orphans if n == 1]      # 표지 제목의 각주 — 지위 안내 조항에 단다
    front = _front_matter(cover, lh)
    clauses: list[dict[str, Any]] = []
    # 머리말(첫 머리글 앞 본문) — 이 문서의 '지위 안내'(FDA: 구속력 없음 안내문)를 첫 조항으로 둔다.
    pre_text = [t for t in to_paragraphs([l for l in body_all if _clean(l.t) in set(pre)
                                          and l.sz < 14], lh, 72.0)] if parser != "mhra" and pre else []
    if parser != "mhra":
        pre_lines = _pre_lines(body_all, secs)
        pre_text = to_paragraphs([l for l in pre_lines if l.sz < 14], lh, 72.0)
        if pre_text:
            first = Sec("Notice", "Status of this guidance", 0, paras=pre_text)
            secs.insert(0, first)
            # 각주가 이 안내문 안 표지에 걸리면 위 attach 가 이미 다른 절에 달았을 수 있다 — 아래에서 다시 단다.
            _reattach(secs, notes)
            cover_note = [f"{n}. {t}" for n, t in notes if n in cover_orphans]
            first.notes = cover_note + first.notes
            orphans = [n for n in orphans if n not in cover_orphans]
    for s in secs:
        text = "\n\n".join(p for p in (s.paras or []) if p)
        clauses.append({"number": s.number, "title": s.title, "path": s.path, "text": text, "notes": s.notes})
    clauses.extend(dict(c) for c in spec.get("extra_clauses", ()))
    clauses = merge_clauses(clauses, spec.get("merge_into", {}))
    return {"doc": {"key": spec["key"], "code": spec["code"], "title": spec["title"], "url": spec["url"],
                    "version": spec["version"], "front_matter": front},
            "clauses": clauses, "orphans": orphans,
            "report": f"{spec['code']}: {len(clauses)} clauses · {sum(len(c['text']) for c in clauses)} chars"}


def merge_clauses(clauses: list[dict[str, Any]], merge_into: dict[str, str]) -> list[dict[str, Any]]:
    """`merge_into` = {하위 번호: 상위 번호}. 하위 절은 따로 조항 페이지를 두지 않고 상위 조항 끝에
    '번호 제목' 한 줄과 본문 전체(각주 포함)로 실린다 — 원문은 자르지 않는다."""
    by = {c["number"]: c for c in clauses}
    for child, parent in merge_into.items():
        ch, pa = by[child], by[parent]
        pa["text"] = "\n\n".join(x for x in (pa["text"], f"{ch['number']} {ch['title']}", ch["text"]) if x)
        pa["notes"] = list(pa["notes"]) + list(ch["notes"])
    return [c for c in clauses if c["number"] not in merge_into]


def _reattach(secs: list[Sec], notes: list[tuple[int, str]]) -> None:
    for s in secs:
        s.notes = []
    attach_notes(secs, notes)


def _pre_lines(body_all: list[L], secs: list[Sec]) -> list[L]:
    """첫 머리글 앞에 있는 본문 줄(제목 블록 제외)."""
    if not secs:
        return []
    first = secs[0]
    if not first.lines and first.paras is None:
        first_line = None
    firsts = [s for s in secs if s.level >= 1]
    if not firsts:
        return []
    used = {id(l) for s in secs for l in s.lines}
    out = []
    for l in body_all:
        if id(l) in used:
            continue
        out.append(l)
    # 머리글 줄 자체(secs 에 흡수된 제목)는 used 에 없지만 굵거나 기울임이라 걸러진다.
    return [l for l in out if not l.b and not l.i and l.sz < 12.5 and l.sz >= 10.5]


def _front_matter(cover: list[L], lh: float) -> str:
    keep = [l for l in cover if l.p == 1]
    return "\n\n".join(to_paragraphs(keep, 13.0, None)) if keep else ""


def _noise_fn(parser: str, page_h: float) -> Callable[[L], bool]:
    def noise(l: L) -> bool:
        t = _clean(l.t)
        if parser == "mhra":
            return l.y > page_h - 70 or t.startswith("MHRA GXP Data Integrity Guidance and Definitions; Revision")
        if t.startswith("Contains Nonbinding Recommendations"):
            return True
        return bool(re.fullmatch(r"\d{1,2}", t)) and l.y > page_h * 0.9
    return noise


def finish(spec: dict[str, Any], built: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    seen: set[str] = set()
    for c in built["clauses"]:
        num = c["number"]
        slug = re.sub(r"[^a-z0-9]+", "-", num.lower()).strip("-") or "x"
        if slug in seen:
            raise ValueError(f"조항 번호 중복: {spec['key']} {num}")
        seen.add(slug)
        text = c["text"]
        out.append({
            "id": f"{spec['source']}/{spec['key']}/{slug}", "source": spec["source"], "doc": spec["key"],
            "number": num, "slug": slug, "code": f"{spec['code']} {num}" if num not in ("Notice",) else f"{spec['code']}, Notice",
            "title": c["title"], "path": c["path"], "text": text, "notes": c["notes"],
            "chars": len(text), "sha": _sha(text), "url": c.get("url") or spec["url"],
        })
    return out


def build_source(source: str, rows_dir: Path, retrieved: str, only_docs: set[str] | None = None) -> dict[str, Any]:
    docs, clauses, report, orphans = [], [], [], []
    for spec in [d for d in DOCS if d["source"] == source and (not only_docs or d["key"] in only_docs)]:
        rows = json.loads((rows_dir / f"{spec['rows']}.json").read_text(encoding="utf-8"))
        b = build_doc(spec, rows)
        docs.append(b["doc"])
        clauses.extend(finish(spec, b))
        report.append(b["report"])
        orphans += [f"{spec['key']}:{n}" for n in b["orphans"]]
    meta = {k: v for k, v in SOURCES[source].items()}
    return {"schema": SCHEMA, "source": {"key": source, **meta, "retrieved": retrieved},
            "docs": docs, "clauses": clauses, "_report": report, "_orphans": orphans}


def write_source(obj: dict[str, Any]) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = {k: v for k, v in obj.items() if not k.startswith("_")}
    p = OUT_DIR / f"{obj['source']['key']}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return p


def main(argv: Iterable[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dump")
    d.add_argument("--pdf", required=True, type=Path)
    d.add_argument("--out", required=True, type=Path)
    b = sub.add_parser("build")
    b.add_argument("--rows-dir", required=True, type=Path)
    b.add_argument("--retrieved", required=True)
    b.add_argument("--only", default="fda_guidance,mhra_guidance")
    b.add_argument("--docs", default="", help="이 문서 키만 싣는다(문서별 PR). 기본은 전부")
    a = ap.parse_args(list(argv) if argv is not None else None)
    if a.cmd == "dump":
        a.out.write_text(json.dumps(pdf_rows(a.pdf), ensure_ascii=False), encoding="utf-8", newline="\n")
        return 0
    for key in a.only.split(","):
        obj = build_source(key, a.rows_dir, a.retrieved, set(filter(None, a.docs.split(","))))
        if not obj["docs"]:
            continue
        p = write_source(obj)
        print(key, len(obj["clauses"]), "; ".join(obj["_report"]), "orphan footnotes:", obj["_orphans"], p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
