#!/usr/bin/env python3
"""483 회신 점검 질문지 PDF — reply_checklist.json → A4 4쪽 HTML → 헤드리스 Chrome PDF (2026-12-22).

구독을 확인한 사람이 받는 자료다(용어집 PDF 와 함께). 받는 곳은 확정 화면(/subscribe/confirm/)과 도착 페이지
(/welcome/)뿐이고 주소를 사이트 다른 곳에 걸지 않는다. `/files/*` 는 _headers 가 noindex 를 건다.

질문마다 FDA 가 경고서한에서 회사 회신을 두고 적은 문장을 붙인다. 영문은 서한 그대로(무변형), 국문은 참고 번역.
질문·인용은 사람이 서한 전문과 견줘 고른 것이라 `data/reply_checklist.json` 에 두고 자동으로 늘리지 않는다.
인용이 우리 지적 원문(findings_docs.json)에 있는지는 만들 때마다 다시 본다 — 어긋나면 만들지 않는다.
'사례 보기'는 문서 페이지가 있을 때만 단다(명단에서 빠진 문서로 가는 죽은 링크 방지). FDA 원문 링크는 늘 단다.

실행: `python web/reply_checklist_pdf.py --out web/dist` (배포 워크플로 비차단 스텝).
Chrome 이 없으면 종료 코드 2, 자료나 결과가 어긋나면 1.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linkedin_cards as lc  # noqa: E402
import render  # noqa: E402
from utm import channel_url  # noqa: E402

SITE = "https://grm-solutions.com"      # 프리뷰 배포에서 만들어도 운영 주소(glossary_pdf.py 와 같은 이유)
DATA_FILE = render.WEB_DIR / "data" / "reply_checklist.json"
DOCS_FILE = render.WEB_DIR / "data" / "findings_docs.json"
CASE_LINK = "사례 보기"
PAGES = 4
PAGE_ENDS = (6, 13, 20, 23)     # 쪽마다 마지막 질문 번호. 넘치면 verify_pdf 가 막는다

CSS = """
@page{size:A4;margin:0}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:var(--sans);color:var(--body);word-break:keep-all;-webkit-print-color-adjust:exact;print-color-adjust:exact;background:#fff}
.p{width:210mm;height:297mm;padding:14mm 17mm 12mm;position:relative;overflow:hidden;break-after:page}
.p:last-child{break-after:auto}
.br{font-size:9pt;font-weight:600;color:var(--coral-2)}
h1{font-size:21pt;letter-spacing:-.03em;color:var(--ink);margin:1.5mm 0 2mm}
.ld{font-size:9.6pt;line-height:1.6}
h2{font-size:10.5pt;color:var(--coral-2);margin:7mm 0 0;padding-bottom:1.4mm;border-bottom:1px solid var(--line-2)}
h2+.ld{margin-top:2.5mm}
.q{display:flex;gap:3.2mm;padding-top:5.2mm}
.bx{flex:none;width:4mm;height:4mm;border:1.2px solid var(--muted);border-radius:1px;margin-top:.7mm}
.t{font-size:11.6pt;font-weight:700;line-height:1.45;color:var(--ink)}
.t span{color:var(--coral-2);margin-right:1.6mm}
.en{font-family:var(--serif);font-size:9.6pt;line-height:1.5;margin-top:.8mm;word-break:normal}
.ko{font-size:9.2pt;line-height:1.45;color:var(--muted)}
.src{font-size:8.3pt;color:var(--muted);margin-top:.6mm}
.src a{color:var(--coral-2);margin-left:3mm;text-decoration:underline}
.ft{position:absolute;left:17mm;right:17mm;bottom:9mm;font-size:7.6pt;line-height:1.55;color:var(--muted);border-top:1px solid var(--line);padding-top:2mm}
"""


def _e(s: Any) -> str:
    return html.escape(str(s or ""), quote=True)


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def load_checklist(path: Path = DATA_FILE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def items(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [q for g in data["groups"] for q in g["items"]]


def published_findings(docs: "dict[str, Any] | None" = None) -> dict[str, tuple[str, dict[str, Any]]]:
    """지적 id → (문서 페이지 주소 조각, 지적). 문서 페이지가 있는 것만."""
    if docs is None:
        docs = json.loads(DOCS_FILE.read_text(encoding="utf-8"))
    out: dict[str, tuple[str, dict[str, Any]]] = {}
    for d in docs.get("documents") or []:
        for f in d.get("findings") or []:
            if f.get("finding_id"):
                out[f["finding_id"]] = (str(d.get("slug") or ""), f)
    return out


def quote_problems(data: dict[str, Any], published: dict[str, tuple[str, dict[str, Any]]]) -> list[str]:
    """인용이 그 지적의 원문에 글자 그대로 있는지. 문서 페이지가 없어진 지적은 견줄 원문이 없어 건너뛴다."""
    bad = []
    for i, q in enumerate(items(data), 1):
        hit = published.get(q["finding_id"])
        if hit and not any(_norm(q["quote_en"]) in _norm(v) for v in hit[1].values() if isinstance(v, str)):
            bad.append(f"{i}번 인용이 원문에 없다: {q['finding_id']}")
    return bad


def _date(s: str) -> str:
    y, m, d = s.split("-")
    return f"{y}.{int(m)}.{int(d)}"


def _quote(s: str) -> str:
    """문장 일부만 옮겼으면 줄임표를 단다."""
    return ("… " if s[0].islower() else "") + s + ("" if s.endswith(".") else " …")


def item(i: int, q: dict[str, Any], published: dict[str, tuple[str, dict[str, Any]]]) -> str:
    m = re.search(r"-(\d{6})(?:-|$)", q["source_url"])
    letter = f"FDA 경고서한 {m.group(1)}" if m else "FDA 경고서한"
    links = f'<a href="{_e(q["source_url"])}">FDA 원문</a>'
    hit = published.get(q["finding_id"])
    if hit and hit[0] == q["slug"]:
        url = channel_url(f'{SITE}/findings/doc/{q["slug"]}/', "reply_checklist") + "#" + q["finding_id"]
        links += f'<a href="{_e(url)}">{CASE_LINK}</a>'
    cfr = f' · 21 CFR {_e(" · ".join(q["cfr"]))}' if q["cfr"] else ""     # 조항을 인용하지 않은 서한도 있다
    return (f'<div class="q"><i class="bx"></i><div><div class="t"><span>{i}</span>{_e(q["question"])}</div>'
            f'<p class="en">“{_e(_quote(q["quote_en"]))}”</p><p class="ko">{_e(q["quote_ko"])}</p>'
            f'<p class="src">{letter} · {_date(q["letter_date"])} (공개 {_date(q["posted_date"])})'
            f'{cfr}{links}</p></div></div>')


def build_html(data: dict[str, Any], published: dict[str, tuple[str, dict[str, Any]]], *, font_links: bool = True) -> str:
    root = re.search(r":root\{.*?\n\}", (render.WEB_DIR / "assets" / "grm.css").read_text(encoding="utf-8"), re.S)
    # 묶음은 다음 쪽으로 이어질 수 있다. 제목은 첫 질문에 붙여 같이 움직인다.
    rows = []
    for g in data["groups"]:
        for k, q in enumerate(g["items"]):
            rows.append((f'<h2>{_e(g["name"])}</h2>' if k == 0 else "") + item(len(rows) + 1, q, published))
    if PAGE_ENDS[-1] != len(rows):
        raise ValueError(f"PAGE_ENDS 는 질문 {PAGE_ENDS[-1]}개 기준인데 질문이 {len(rows)}개다 — 쪽 배분을 고친다")
    note = ('<h2>함께 볼 점</h2><p class="ld">해당하는 질문만 고르세요. 지적과 제품에 따라 FDA가 보는 자료는 달라집니다. '
            '이 질문지는 회신에 넣을 자료의 전체 목록이 아니며, 회신이 받아들여질지를 판단하는 기준도 아닙니다.</p>')
    head = ('<div class="br">GRM</div><h1>483 회신 점검 질문지</h1><p class="ld">회신을 내기 전에 팀이 함께 읽는 질문입니다. '
            '질문마다 FDA가 경고서한에서 회사 회신을 두고 적은 문장을 붙였습니다.</p>')
    last = ('질문과 국문 번역은 생성형 AI로 작성했고, 영문 문장은 FDA 경고서한에서 그대로 옮겼습니다. '
            '법률 자문이 아닙니다. 의사결정 전 FDA 원문을 확인해 주세요.<br>'
            f'grm-solutions.com · {_e(data["edition"])}판')
    pages = []
    for no, (lo, hi) in enumerate(zip((0, *PAGE_ENDS), PAGE_ENDS), 1):
        foot = last if no == PAGES else "국문은 참고 번역입니다. 판단은 FDA 원문으로 확인해 주세요."
        pages.append(f'<div class="p">{head if no == 1 else ""}{"".join(rows[lo:hi])}{note if no == PAGES else ""}'
                     f'<div class="ft">{no} / {PAGES} · {foot}</div></div>')
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>483 회신 점검 질문지</title>'
        f'{lc.FONT_LINKS if font_links else ""}<style>{root.group(0) if root else ""}{CSS}</style></head><body>'
        f'{"".join(pages)}</body></html>')


def verify_pdf(pdf: Path, data: dict[str, Any]) -> list[str]:
    """만든 PDF 를 다시 읽는다 — 쪽 수, 질문 전부, 본문이 아래 안내문을 덮지 않는지."""
    import fitz
    problems: list[str] = []
    squeeze = lambda s: re.sub(r"\s+", "", s)  # noqa: E731 — 줄바꿈 위치와 무관하게 견준다
    with fitz.open(pdf) as doc:
        if doc.page_count != PAGES:
            problems.append(f"쪽 수 {doc.page_count} ≠ {PAGES}")
        text = squeeze("".join(p.get_text() for p in doc))
        for no, page in enumerate(doc, 1):
            foot = page.search_for(f"{no} / {PAGES}")
            if not foot:
                problems.append(f"{no}쪽 안내문이 없다")
                continue
            top = foot[-1].y0
            low = [b[4].strip()[:20] for b in page.get_text("blocks") if b[1] < top - 1 and b[3] > top]
            if low:
                problems.append(f"{no}쪽 본문이 안내문과 겹친다: {low}")
    for i, q in enumerate(items(data), 1):
        if squeeze(q["question"]) not in text:
            problems.append(f"{i}번 질문이 PDF 에 없다")
    return problems


def main(argv: "list[str] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="483 회신 점검 질문지 PDF (구독자 자료)")
    ap.add_argument("--out", type=Path, default=render.WEB_DIR / "dist",
                    help="사이트 dist 루트. PDF 는 그 아래 render.REPLY_CHECKLIST_PDF_PATH 에 쓴다")
    args = ap.parse_args(argv)

    data, published = load_checklist(), published_findings()
    problems = quote_problems(data, published)
    if problems:
        print("::warning::회신 질문지 자료 확인 실패 — " + " / ".join(problems), file=sys.stderr)
        return 1
    chrome = lc.find_chrome()
    if not chrome:
        print("::warning::Chrome 없음 — 회신 질문지 PDF 를 만들지 못했다", file=sys.stderr)
        return 2
    pdf = args.out / render.REPLY_CHECKLIST_PDF_PATH
    pdf.parent.mkdir(parents=True, exist_ok=True)
    html_path = pdf.with_suffix(".html")
    html_path.write_text(build_html(data, published), encoding="utf-8")
    try:
        lc.render_pdf(html_path, pdf, chrome, timeout=120)
        problems = verify_pdf(pdf, data)
    except Exception:
        pdf.unlink(missing_ok=True)
        raise
    finally:
        html_path.unlink(missing_ok=True)
    if problems:
        # 이 단계는 비차단이라 실패해도 배포는 계속된다 — 확인을 통과하지 못한 PDF 를 남기면 그대로 나간다.
        pdf.unlink(missing_ok=True)
        print("::warning::회신 질문지 PDF 확인 실패 — " + " / ".join(problems), file=sys.stderr)
        return 1
    print(f"회신 질문지 PDF: 질문 {len(items(data))}개 · {pdf.stat().st_size:,} bytes → {pdf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
