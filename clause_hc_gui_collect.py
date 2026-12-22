"""캐나다 Health Canada 「Good manufacturing practices guide for drug products (GUI-0001)」 수집기.

GUI-0001 은 Food and Drug Regulations Part C Division 2 조문(C.02.002~C.02.030)마다 Rationale(근거)와
Interpretation(해석, 번호 항목)을 붙인 공식 해설서다. 이 스크립트는 canada.ca 공식 HTML 한 장을 받아
조문별 근거·해석을 `web/data/clauses/hc_gui0001.json` 으로 저장한다. 지적사례 조항 페이지(캐나다 C.02)의
'조항 내용' 아래 '해석' 블록이 이 파일만 읽는다(/clauses/ 원문 트리가 아니다).

원칙
- 원문은 자르지 않는다. 문장·번호·순서를 바꾸지 않는다. 원문 번호의 빈 곳·겹침(예: C.02.011 의 33 없음,
  34 두 번)도 원문 그대로 둔다 — 번호는 HTML `<ol start>` 와 `<li>` 순서에서 온다.
- 표(table)는 행·칸 글자를 그대로 보존한다(화면에는 원문 링크를 같이 둔다).
- 네트워크는 수집 때 한 번뿐이다. 렌더·시험은 커밋된 JSON 만 읽는다.

이용 조건: Canada.ca 이용 약관(https://www.canada.ca/en/transparency/terms.html) — 비상업적 복제는 허락 없이
가능하되 정확성 확인·제목과 저자 표시·원문 URL 판의 사본이라는 표시를 한다. 문서 자체가 "법령의 일부가
아니다"라고 밝힌다(화면에 비공식판 표시).

    python clause_hc_gui_collect.py                 # 받아서 저장
    python clause_hc_gui_collect.py --html FILE     # 이미 받은 HTML 로 저장(네트워크 없음)
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

URL = ("https://www.canada.ca/en/health-canada/services/drugs-health-products/compliance-enforcement/"
       "good-manufacturing-practices/guidance-documents/gmp-guidelines-0001/document.html")
SUMMARY_URL = ("https://www.canada.ca/en/health-canada/services/drugs-health-products/compliance-enforcement/"
               "good-manufacturing-practices/guidance-documents/gmp-guidelines-0001.html")
PDF_URL = ("https://www.canada.ca/content/dam/hc-sc/documents/services/drugs-health-products/compliance-enforcement/"
           "good-manufacturing-practices/guidance-documents/gmp-guidelines-0001/gui-0001-eng.pdf")
TERMS_URL = "https://www.canada.ca/en/transparency/terms.html"
OUT = Path(__file__).resolve().parent / "web" / "data" / "clauses" / "hc_gui0001.json"
SCHEMA = "grm-hc-gui0001/v1"

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_SEC_RE = re.compile(r"^C\.02\.\d{3}(?:\.\d)?$")


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "Node | None"):
        self.tag, self.attrs, self.children, self.parent = tag, attrs, [], parent

    def text(self) -> str:
        cls = self.attrs.get("class", "")
        if "glyphicon" in cls:
            # 표의 체크 표시(`<span class="glyphicon glyphicon-ok" title="check">&nbsp;</span>`) — 글자가 nbsp 뿐이라
            # 그대로 두면 표에서 표시가 사라진다. 원문 의미(체크)를 ✓ 로 옮긴다(다른 아이콘은 title 그대로).
            return "✓" if "glyphicon-ok" in cls else (self.attrs.get("title") or "")
        out: list[str] = []
        for c in self.children:
            out.append(c if isinstance(c, str) else c.text())
        return "".join(out)

    def elems(self) -> "list[Node]":
        return [c for c in self.children if isinstance(c, Node)]


class _Tree(HTMLParser):
    """관대한 DOM: 빈 요소는 닫지 않고, 닫는 태그는 열린 같은 태그까지 되감는다(없으면 무시)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.cur = self.root

    def handle_starttag(self, tag: str, attrs: list[tuple[str, "str | None"]]) -> None:
        n = Node(tag, {k: (v or "") for k, v in attrs}, self.cur)
        self.cur.children.append(n)
        if tag not in _VOID:
            self.cur = n

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, "str | None"]]) -> None:
        self.cur.children.append(Node(tag, {k: (v or "") for k, v in attrs}, self.cur))

    def handle_endtag(self, tag: str) -> None:
        n: "Node | None" = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data: str) -> None:
        self.cur.children.append(data)


def norm(s: str) -> str:
    """공백만 정리한다(글자는 그대로). nbsp 는 보통 공백으로."""
    return " ".join(s.replace("\u00a0", " ").split())


def _find(node: Node, pred) -> "Node | None":
    for c in node.elems():
        if pred(c):
            return c
        r = _find(c, pred)
        if r is not None:
            return r
    return None


def _list_marker(ol: Node, i: int) -> str:
    """`<ol>` 의 i 번째(0부터) 항목 표지 — start 와 class(lst-lwr-alph·lst-lwr-rmn)를 따른다. `<ul>` 은 '•'."""
    if ol.tag == "ul":
        return "•"
    cls = ol.attrs.get("class", "")
    try:
        start = int(ol.attrs.get("start") or 1)
    except ValueError:
        start = 1
    k = start + i
    if "alph" in cls:
        s = ""
        while k > 0:
            k, r = divmod(k - 1, 26)
            s = chr(97 + r) + s
        return s
    if "rmn" in cls:
        vals = [(10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
        s = ""
        for v, sym in vals:
            while k >= v:
                s, k = s + sym, k - v
        return s
    return str(k)


def _table_rows(t: Node) -> list[list[str]]:
    rows: list[list[str]] = []

    def walk(n: Node) -> None:
        for c in n.elems():
            if c.tag == "tr":
                rows.append([norm(x.text()) for x in c.elems() if x.tag in ("td", "th")])
            else:
                walk(c)
    walk(t)
    return rows


def _flow(nodes: list, depth: int, rows: list[dict[str, Any]], label: str = "") -> None:
    """한 덩어리(li 안 또는 섹션 본문)를 행으로 편다. 행 = {label, depth, text} 또는 {table, depth}.

    li 의 바로 아래 글자(하위 목록 앞)가 그 항목의 본문이고, 하위 ol/ul 은 depth+1, li 안의 p 는 같은 깊이의
    이어지는 문단(label 없음)이다."""
    inline: list[str] = []
    first = [True]

    def flush() -> None:
        t = norm("".join(inline))
        inline.clear()
        if t:
            rows.append({"label": label if first[0] else "", "depth": depth, "text": t})
            first[0] = False

    for c in nodes:
        if isinstance(c, str):
            inline.append(c)
            continue
        if c.tag in ("ol", "ul"):
            flush()
            if first[0] and label:     # 본문 없이 바로 하위 목록 — 표지만 있는 행을 남겨 번호를 잃지 않는다
                rows.append({"label": label, "depth": depth, "text": ""})
                first[0] = False
            # 원문 HTML 에는 `<ol>` 이 `<li>` 밖, 목록 바로 아래에 오는 곳이 있다(C.02.007 해석 2 의 a~f 등).
            # 브라우저는 앞 항목 아래로 들여 보여 준다 — 같은 뜻으로 앞 항목의 하위(depth+2)로 편다. 번호는 li 만 센다.
            i = 0
            for x in c.elems():
                if x.tag == "li":
                    _flow(x.children, depth + 1, rows, _list_marker(c, i))
                    i += 1
                elif x.tag in ("ol", "ul"):
                    _flow([x], depth + 1, rows, "")
                else:
                    _flow([x], depth + 1, rows, "")
        elif c.tag in ("p", "div", "section", "blockquote", "figure", "figcaption", "details", "summary"):
            flush()
            if first[0] and label:
                rows.append({"label": label, "depth": depth, "text": ""})
                first[0] = False
            _flow(c.children, depth, rows, "")
        elif c.tag == "table":
            flush()
            cap = _find(c, lambda n: n.tag == "caption")
            rows.append({"label": "", "depth": depth, "table": _table_rows(c),
                         "caption": norm(cap.text()) if cap is not None else ""})
            first[0] = False
        elif c.tag in ("h5", "h6"):
            flush()
            rows.append({"label": "", "depth": depth, "heading": norm(c.text())})
        else:   # 인라인(a, strong, em, abbr, sup, span, br …)
            if c.tag == "br":
                inline.append(" ")
            else:
                inline.append(c.text())
    flush()


def parse(html: str) -> dict[str, Any]:
    """HTML → {meta, sections}. sections: 조문 번호 순서 그대로."""
    t = _Tree()
    t.feed(html)
    root = t.root
    main = _find(root, lambda n: n.tag == "main") or root
    meta = {}
    for n in _iter(root):
        if n.tag == "meta" and n.attrs.get("name", "").startswith("dcterms."):
            meta[n.attrs["name"][8:]] = n.attrs.get("content", "")
    title = norm((_find(main, lambda n: n.tag == "h1") or Node("h1", {}, None)).text())

    # main 의 블록들을 평평하게 늘어놓고 h2~h5 로 가른다(canada.ca 본문은 h 태그가 형제로 이어진다).
    #  - 조문(h4 C.02.xxx) 앞의 본문(1~4장: 목적·범위·소개·품질경영) → front_matter
    #  - 조문마다 regulation(조문 원문 상자)·rationale·interpretation
    #  - 'Appendices' h2 뒤 → appendices(부록 A 용어·B 질의응답·C 참고문헌). B 의 h4 는 다루는 조문 번호를 단다.
    #  - 'Page details' h2 에서 멈춘다(사이트 공통 꼬리).
    blocks = _flat_blocks(main)
    sections: list[dict[str, Any]] = []
    front: list[dict[str, Any]] = []
    appendices: list[dict[str, Any]] = []
    group = ""
    cur: "dict[str, Any] | None" = None
    part = None
    in_app = False
    for b in blocks:
        if b.tag == "h1":
            continue
        txt_b = norm(b.text()) if b.tag[:1] == "h" else ""
        if b.tag == "h2" and txt_b.lower().startswith("page details"):
            break
        if in_app:
            if b.tag == "h3":
                appendices.append({"title": txt_b, "anchor": b.attrs.get("id", ""), "rows": [], "parts": []})
            elif b.tag == "h4" and appendices:
                appendices[-1]["parts"].append({"title": txt_b, "anchor": b.attrs.get("id", ""),
                                                "sections": _sections_in(txt_b), "rows": []})
            elif appendices:
                tgt = appendices[-1]["parts"][-1] if appendices[-1]["parts"] else appendices[-1]
                if b.tag in ("h5", "h6"):
                    tgt["rows"].append({"label": "", "depth": 0, "heading": txt_b})
                else:
                    _flow([b], 0, tgt["rows"])
            continue
        if b.tag == "h2":
            if cur:
                sections.append(cur)
            cur, part = None, None
            if txt_b.lower().startswith("appendices"):
                in_app = True
            elif not sections:
                front.append({"label": "", "depth": 0, "heading": txt_b, "level": 2})
            continue
        if b.tag == "h3":
            if cur is not None and txt_b.lower().startswith("checklists"):
                # 'Checklists – Stability'(안정성 점검표)는 C.02.027 해석 바로 뒤, C.02.028 앞에 끼어 있다 —
                # 앞 조문의 해석 끝에 제목 행과 함께 붙인다(버리지 않는다).
                cur[part or "interpretation"].append({"label": "", "depth": 0, "heading": txt_b})
                continue
            if cur:
                sections.append(cur)
            cur, part = None, None
            group = txt_b
            if not sections:
                front.append({"label": "", "depth": 0, "heading": txt_b, "level": 3})
            continue
        if cur is None and not sections and not (b.tag == "h4" and _SEC_RE.match(txt_b)):
            if b.tag in ("h4", "h5", "h6"):
                front.append({"label": "", "depth": 0, "heading": txt_b, "level": int(b.tag[1])})
            else:
                _flow([b], 0, front)
            continue
        if b.tag == "h4":
            txt = norm(b.text())
            if _SEC_RE.match(txt):
                if cur:
                    sections.append(cur)
                cur = {"number": txt, "anchor": b.attrs.get("id", ""), "group": group,
                       "regulation": [], "rationale": [], "interpretation": []}
                part = "regulation"
                continue
            if cur is not None and part:
                cur[part].append({"label": "", "depth": 0, "heading": txt})
            continue
        if cur is None:
            continue
        if b.tag == "h5":
            txt = norm(b.text())
            low = txt.lower()
            if low.startswith("rationale"):
                part = "rationale"
                continue
            if low.startswith("interpretation"):
                part = "interpretation"
                cur["interpretation_anchor"] = b.attrs.get("id", "")
                continue
            cur[part].append({"label": "", "depth": 0, "heading": txt})
            continue
        if part == "regulation" and b.tag == "div" and "alert" in b.attrs.get("class", ""):
            _flow(b.children, 0, cur["regulation"])
            continue
        _flow([b], 0, cur[part])
    if cur:
        sections.append(cur)
    for s in sections:
        s["items"] = sum(1 for r in s["interpretation"] if r.get("depth") == 1 and r.get("label", "").isdigit())
        s["sha"] = hashlib.sha256(json.dumps([s["rationale"], s["interpretation"]], ensure_ascii=False,
                                             sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return {"title": title, "meta": meta, "sections": sections, "front_matter": front, "appendices": appendices}


_SEC_IN_RE = re.compile(r"C\.02\.?(\d{3}(?:\.\d)?)")


def _sections_in(title: str) -> list[str]:
    """부록 B 소제목('Records – C.02.020, … C.02.024.1')이 다루는 조문 번호. 원문 제목의 오타
    ('C.02015')도 같은 번호로 읽는다 — 제목 글자는 그대로 두고 이 파생 목록만 정규화한다."""
    return [f"C.02.{m}" for m in _SEC_IN_RE.findall(title)]


def _iter(n: Node):
    for c in n.elems():
        yield c
        yield from _iter(c)


def _flat_blocks(main: Node) -> list[Node]:
    """본문 블록 목록 — h2~h5 와 그 사이 블록을 문서 순서로. 감싸는 div/section 은 풀어 헤친다
    (단, 조문 원문 상자 div.alert 와 표는 통째로 둔다)."""
    out: list[Node] = []

    def walk(n: Node) -> None:
        for c in n.elems():
            if c.tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "ol", "ul", "table", "dl", "figure"):
                out.append(c)
            elif c.tag == "div" and "alert" in c.attrs.get("class", ""):
                out.append(c)
            elif c.tag in ("div", "section", "details", "article"):
                walk(c)
            elif c.tag in ("nav", "aside", "script", "style", "footer", "header"):
                continue
    walk(main)
    return out


def fetch(url: str) -> bytes:
    """canada.ca 한 장. IPv4 고정(이 PC 는 IPv6 경로가 시간 초과된다 — 차단이 아니다). 우회 장치 없음."""
    r = subprocess.run(["curl", "-4", "-sS", "-f", "-m", "90", "-A", "GRM clause collector (non-commercial)", url],
                       capture_output=True, check=True)
    return r.stdout


def build(html_bytes: bytes, retrieved: str) -> dict[str, Any]:
    html = html_bytes.decode("utf-8")
    doc = parse(html)
    meta = doc["meta"]
    return {
        "schema": SCHEMA,
        "source": {
            "title": doc["title"] or "Good manufacturing practices guide for drug products (GUI-0001)",
            "id": "GUI-0001",
            "author": "Health Canada",
            "url": URL,
            "summary_url": SUMMARY_URL,
            "pdf_url": PDF_URL,
            "published": "2020-07",
            "implemented": "2020-07-01",
            "issued": meta.get("issued", ""),
            "modified": meta.get("modified", ""),
            "retrieved": retrieved,
            "html_sha256": hashlib.sha256(html_bytes).hexdigest(),
            "terms_url": TERMS_URL,
            "terms": "Canada.ca terms: non-commercial reproduction without charge or further permission; "
                     "indicate complete title and author; indicate the reproduction is a copy of the version "
                     "available at the source URL. GUI-0001 states it does not constitute part of the Food and "
                     "Drugs Act or its regulations.",
        },
        "sections": doc["sections"],
        "front_matter": doc["front_matter"],
        "appendices": doc["appendices"],
    }


def main(argv: "list[str] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):   # CLI 출력은 UTF-8(Windows cp949·ascii 콘솔에서 도움말·완료 문구가 깨지거나 죽지 않게)
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--html", help="이미 받은 GUI-0001 HTML 파일(네트워크 없음)")
    ap.add_argument("--retrieved", default=_dt.date.today().isoformat())
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    raw = Path(a.html).read_bytes() if a.html else fetch(URL)
    data = build(raw, a.retrieved)
    secs = data["sections"]
    if not secs:
        print("조문을 하나도 못 찾았다 — 저장하지 않는다", file=sys.stderr)
        return 1
    Path(a.out).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"조문 {len(secs)}개 · 해석 최상위 항목 {sum(s['items'] for s in secs)}개 → {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
