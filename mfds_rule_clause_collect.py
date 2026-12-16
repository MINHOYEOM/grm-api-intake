"""식약처 GMP 조항 원문 수집 — 「의약품 등의 안전에 관한 규칙」(총리령) [별표 1]·[별표 1의2].

조항 페이지(/findings/clause/mfds-…/)의 제목·원문 정본 `web/data/mfds_rule_gmp.json` 을 만든다.
식약처 실사 지적은 "[별표 1] 제7.1호" 처럼 **규칙의 별표 번호·호**로 인용한다. 사이트의 기존 식약처 원문
(`web/data/clauses/mfds_gmp.json`)은 고시 「의약품 제조 및 품질관리에 관한 규정」이라 번호 체계가 다르다 —
그래서 규칙 별표를 따로 싣는다.

원천: 국가법령정보센터 별표 화면(`lsBylInfoPLinkR.do`)의 다운로드 파일(`flDownload.do?flSeq=…`).
  · **정본 = 한글(HWP) 원본 파일**(화면의 `hanFlSeq`). 문단 단위 글자와 띄어쓰기가 그대로 있다.
  · **대조 = 같은 화면의 PDF**(`pdfFlSeq`). PDF 는 HWP 변환본이라 줄 끝 띄어쓰기가 빠지고(예: "정한시설기준")
    가운뎃점 'ㆍ'(U+318D)이 'ᆞ'(U+119E)로 뽑힌다. 호마다 **공백을 뺀 글자열이 HWP 와 PDF 에서 같은지**(가운뎃점 표기만
    맞춰서) 확인하고, 다르면 멈춘다. 그 지문(`pdf_nows_sha`)을 함께 저장해 테스트가 다시 확인한다 — 띄어쓰기 외 차이 0.
법령은 저작권법 제7조의 비보호 저작물. 공식 효력은 관보·국가법령정보센터 원문.

★파일을 디스크에 쓰지 않는다 — 회사PC 보안 프로그램(MIP)이 내려받은 문서를 암호화해 읽을 수 없게 된다.
  응답 바이트를 메모리에서 바로 연다. 자르지 않는다(무절단). 파서(`parse_byl_text`)는 순수 함수라 테스트는 파일 없이 돈다.
수집 때만 필요한 패키지: PyMuPDF(requirements.txt), olefile==0.47(HWP 읽기 — `pip install olefile==0.47`).

규칙이 개정되면 별표 화면의 flSeq 가 바뀐다 → 화면에서 새 번호(hanFlSeq·pdfFlSeq)를 확인해 인자로 다시 돌린다.

사용: python mfds_rule_clause_collect.py --retrieved 2026-12-16
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "web" / "data" / "mfds_rule_gmp.json"
SCHEMA = "grm-mfds-rule-gmp/v1"
LAW = "의약품 등의 안전에 관한 규칙"
LSI_SEQ = "292313"
VERSION = "총리령 제2174호, 2026. 11. 26., 일부개정 · 시행 2026. 11. 27."
PAGE_URL = "https://www.law.go.kr/법령/의약품등의안전에관한규칙"
BYL_URL = ("https://www.law.go.kr/LSW/lsBylInfoPLinkR.do?lsiSeq={lsi}&bylNo=0001&bylBrNo={br}"
           "&bylCls=BE&bylEfYdYn=Y")
DOWNLOAD_URL = "https://www.law.go.kr/LSW/flDownload.do?flSeq={seq}&bylClsCd=110201"
# (별표 표기, bylBrNo, HWP flSeq, PDF flSeq — 2026-12-16 화면 기준)
TABLES = (("1", "00", "171848043", "171848045"), ("1의2", "02", "171848549", "171848551"))
# PDF 추출이 다른 코드로 뽑는 글자 → 원본(HWP) 글자. 대조 때만 쓴다(정본 글자는 HWP 그대로).
PDF_GLYPH_FIX = {"ᆞ": "ㆍ"}
HWPTAG_PARA_TEXT = 67

_HEAD_RE = re.compile(r"^■\s*.*?\[별표\s*(\d+(?:의\d+)?)\]\s*(<[^>]*>)?")
_CHAPTER_RE = re.compile(r"^\s?(\d+)(의\d+)?\.\s+(\S.*?)\s*$")
_SUB_RE = re.compile(r"^\s?(\d+)\.(\d+)\s+(\S.*?)\s*$")
# 줄을 이을 때 줄바꿈을 남기는 목록 머리(가. 나. … 거. / 1) / (1) / ①)
_LIST_HEAD_RE = re.compile(r"^\s*(?:[가-힣]\.|\d+\)|\(\d+\)|[①-⑳])\s")


def join_lines(lines: list[str]) -> str:
    """PDF 줄을 문단으로 — 목록 머리 앞에서만 줄을 바꾸고, 나머지 줄 끝은 그대로 잇는다.
    (HWP 변환 PDF 는 낱말 가운데서 줄이 끊긴다: "부여\\n한 번호" → "부여한 번호". 줄 끝 공백은 원문의 띄어쓰기다.)"""
    out = ""
    for ln in lines:
        if not ln.strip():
            continue
        if out and _LIST_HEAD_RE.match(ln):
            out = out.rstrip() + "\n" + ln.strip()
        else:
            out += ln.lstrip() if out and not out.endswith("\n") else ln.strip()
    return re.sub(r"[ \t]+", " ", out).strip()


def nows(text: str, glyph_fix: bool = False) -> str:
    """공백을 모두 뺀 글자열 — 띄어쓰기 외 차이를 재는 기준."""
    t = re.sub(r"\s+", "", text or "")
    if glyph_fix:
        for a, b in PDF_GLYPH_FIX.items():
            t = t.replace(a, b)
    return t


def nows_sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(nows(text).encode("utf-8")).hexdigest()[:16]


def parse_byl_text(text: str, paragraphs: bool = False) -> dict[str, Any]:
    """별표 PDF 텍스트 → {table, amended, title, items:[{num, title, text}]}. 장(7.)과 절(7.1)을 각각 항목으로.
    장 항목의 text 는 첫 절 앞까지의 머리글(없으면 빈 문자열). 번호는 앞 번호보다 커질 때만 받는다(본문 오인 방지)."""
    lines = text.splitlines()
    table, amended, title = "", "", ""
    i = 0
    while i < len(lines) and not table:
        m = _HEAD_RE.match(lines[i].strip())
        if m:
            table, amended = m.group(1), (m.group(2) or "").strip("<>")
            title = next((ln.strip() for ln in lines[i + 1:] if ln.strip()), "")     # 머리글 다음 첫 글줄(빈 문단 건너뜀)
        i += 1
    items: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    last_ch: tuple[int, int] = (0, 0)
    last_sub = 0
    for ln in lines[i:]:
        ms = _SUB_RE.match(ln)
        mc = None if ms else _CHAPTER_RE.match(ln)
        if ms and int(ms.group(1)) == last_ch[0] and last_ch[1] == 0 and int(ms.group(2)) == last_sub + 1:
            cur = {"num": f"{ms.group(1)}.{ms.group(2)}", "title": ms.group(3), "lines": []}
            items.append(cur)
            last_sub = int(ms.group(2))
            continue
        if mc:
            ch = (int(mc.group(1)), int(mc.group(2)[1:]) if mc.group(2) else 0)
            if ch > last_ch and ch[0] <= last_ch[0] + 1:
                cur = {"num": f"{mc.group(1)}{mc.group(2) or ''}", "title": mc.group(3), "lines": []}
                items.append(cur)
                last_ch, last_sub = ch, 0
                continue
        if cur is not None:
            cur["lines"].append(ln)
    def body(lines: list[str]) -> str:
        if not paragraphs:
            return join_lines(lines)
        # HWP: 한 줄 = 한 문단(원문 그대로). 문단 사이만 줄바꿈, 문단 안 공백은 원문대로(앞 들여쓰기만 걷는다).
        return "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in lines if ln.strip())
    return {"table": table, "amended": amended, "title": title,
            "items": [{"num": it["num"], "title": it["title"], "text": body(it["lines"])} for it in items]}


def hwp_paragraphs(data: bytes) -> list[str]:
    """HWP 5 (OLE) 본문의 문단 글자 — BodyText/Section* 의 PARA_TEXT 레코드. 제어 문자는 뺀다(줄바꿈 10 은 문단 안 줄바꿈)."""
    import io
    import struct
    import zlib
    import olefile  # 수집 때만 필요
    ole = olefile.OleFileIO(io.BytesIO(data))
    compressed = struct.unpack("<I", ole.openstream("FileHeader").read()[36:40])[0] & 1
    sections = sorted((e for e in ole.listdir() if e[0] == "BodyText"), key=lambda e: int(e[1][7:]))
    out: list[str] = []
    for e in sections:
        d = ole.openstream(e).read()
        if compressed:
            d = zlib.decompress(d, -15)
        i = 0
        while i < len(d):
            h = struct.unpack("<I", d[i:i + 4])[0]
            i += 4
            tag, size = h & 0x3FF, (h >> 20) & 0xFFF
            if size == 0xFFF:
                size = struct.unpack("<I", d[i:i + 4])[0]
                i += 4
            rec, i = d[i:i + size], i + size
            if tag != HWPTAG_PARA_TEXT:
                continue
            chars, j = [], 0
            while j < len(rec):
                c = struct.unpack("<H", rec[j:j + 2])[0]
                if c >= 32:
                    chars.append(chr(c))
                    j += 2
                elif c in (0, 10, 13) or 24 <= c <= 31:      # 글자 하나 크기 제어
                    if c == 10:
                        chars.append("\n")
                    j += 2
                else:                                          # 확장·인라인 제어(8 글자 크기)
                    if c == 9:
                        chars.append(" ")
                    j += 16
            out.extend("".join(chars).split("\n"))
    return out


def _download(seq: str) -> bytes:
    import requests
    from grm_common import proxies_for       # law.go.kr 는 해외 IP 를 막을 수 있다 — KR egress 프록시(설정 시)
    url = DOWNLOAD_URL.format(seq=seq)
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60, proxies=proxies_for(url))
    r.raise_for_status()
    return r.content                                    # 디스크에 쓰지 않는다(MIP 회피)


def _pdf_text(seq: str) -> str:
    import fitz  # PyMuPDF — 수집 때만 필요
    b = _download(seq)
    if not b.startswith(b"%PDF"):
        raise RuntimeError(f"flSeq {seq}: PDF 가 아니다")
    return "\n".join(p.get_text() for p in fitz.open(stream=b, filetype="pdf"))


def cross_check(hwp: dict[str, Any], pdf: dict[str, Any]) -> None:
    """HWP 정본과 PDF 가 띄어쓰기 외에는 같아야 한다(가운뎃점 표기만 맞춤). 다르면 멈춘다."""
    a = [(i["num"], i["title"]) for i in hwp["items"]]
    b = [(i["num"], i["title"]) for i in pdf["items"]]
    if [n for n, _ in a] != [n for n, _ in b] or [nows(t) for _, t in a] != [nows(t, True) for _, t in b]:
        raise RuntimeError(f"별표 {hwp['table']}: 항목 목록이 HWP 와 PDF 에서 다르다")
    for x, y in zip(hwp["items"], pdf["items"]):
        if nows(x["text"]) != nows(y["text"], True):
            raise RuntimeError(f"별표 {hwp['table']} {x['num']}: 띄어쓰기 외 차이가 있다")


def build(seqs: dict[str, tuple[str, str]], retrieved: str) -> dict[str, Any]:
    tables = []
    for tbl, br, hwp_seq, pdf_seq in TABLES:
        hs, ps = seqs.get(tbl) or (hwp_seq, pdf_seq)
        parsed = parse_byl_text("\n".join(hwp_paragraphs(_download(hs))), paragraphs=True)
        if parsed["table"] != tbl:
            raise RuntimeError(f"별표 {tbl}: 머리글이 {parsed['table']!r}")
        cross_check(parsed, parse_byl_text(_pdf_text(ps)))
        for it in parsed["items"]:
            it["pdf_nows_sha"] = nows_sha(it["text"])     # = PDF 쪽 공백 뺀 글자열(가운뎃점 맞춤)의 지문
        parsed["url"] = BYL_URL.format(lsi=LSI_SEQ, br=br)
        parsed["hwp_flseq"], parsed["pdf_flseq"] = hs, ps
        tables.append(parsed)
    return {"schema": SCHEMA,
            "source": {"law": LAW, "version": VERSION, "page_url": PAGE_URL, "retrieved": retrieved,
                       "license": "법령은 저작권법 제7조의 비보호 저작물. 공식 효력은 관보·국가법령정보센터 원문."},
            "tables": tables}


def main(argv: "list[str] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--retrieved", required=True)
    ap.add_argument("--hwp-1", default=TABLES[0][2])
    ap.add_argument("--pdf-1", default=TABLES[0][3])
    ap.add_argument("--hwp-1-2", default=TABLES[1][2])
    ap.add_argument("--pdf-1-2", default=TABLES[1][3])
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    built = build({"1": (a.hwp_1, a.pdf_1), "1의2": (a.hwp_1_2, a.pdf_1_2)}, a.retrieved)
    a.out.write_text(json.dumps(built, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(a.out, [(t["table"], len(t["items"])) for t in built["tables"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
