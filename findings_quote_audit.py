"""[12-24] 문서 정본이 바뀐 뒤 인용문이 어긋난 자리를 **화면·몇 번째 인용·지적·문장**까지 적는다.

왜: 국문 640건을 적용한 뒤 문서 화면 갱신(grm-findings-docs.yml, 실행 51475407675)이 골든 동결
단계에서 `회신 사례 인용문 검사 실패 … requests[0].ko 인용문이 저장된 원문에 없음` 만 남기고 멈췄다.
- 빌드는 처음 어긋난 화면(회신 사례)에서 멈춰서 그 뒤 화면(회신 점검·실사 노트)은 보이지 않았다.
- 실사 노트 인용은 빌드가 아니라 시험이 견주므로, 갱신 PR 의 CI 에 가서야 드러났다.
- 메시지에 새 국문의 어느 문장과 다른지가 없어 고칠 사람이 원문을 다시 찾아야 했다.

이 검사는 고치지 않는다. 검사 규칙도 바꾸지 않는다 — 각 화면의 검사(빌드의 `problems()` · 실사 노트 시험)가
쓰는 대조를 **그대로** 따라 하고, 어긋나면 새 원문에서 가장 가까운 문장과 낱말 단위 차이를 붙인다.
진짜 검사의 메시지도 함께 돌려, 여기서 설명하지 못한 실패가 있으면 그대로 '기타' 로 싣는다(숨기지 않는다).

쓰는 곳: grm-findings-docs.yml 의 정본 갱신 직후(골든 동결 전). 어긋나면 exit 1, 보고서는 --report 파일로.
  python -X utf8 findings_quote_audit.py --report "$RUNNER_TEMP/quote-audit.md"
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
for _p in (str(ROOT / "web"), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import inspection_notes_page as inp  # noqa: E402
import reply_cards  # noqa: E402
import reply_page  # noqa: E402
import response_cases_page as rcp  # noqa: E402

DOCS_FILE = ROOT / "web" / "data" / "findings_docs.json"
FIELD = {"en": "text_orig", "ko": "text_ko"}
_SENT = re.compile(r"(?<=[.?!。])\s+")


def _ws(s: Any) -> str:
    """reply_page 의 대조처럼 공백만 접는다."""
    return re.sub(r"\s+", " ", str(s or "")).strip()


def closest(quote: str, text: str) -> str:
    """새 원문에서 인용과 가장 가까운 연속 문장(인용의 문장 수만큼). 원문이 비면 ''."""
    sents = [s for s in _SENT.split(_ws(text)) if s]
    if not sents:
        return ""
    n = max(1, len([s for s in _SENT.split(_ws(quote)) if s]))
    best, best_r = "", -1.0
    for i in range(max(1, len(sents) - n + 1)):
        span = " ".join(sents[i:i + n])
        r = difflib.SequenceMatcher(None, _ws(quote), span, autojunk=False).ratio()
        if r > best_r:
            best, best_r = span, r
    return best


def word_diff(old: str, new: str) -> str:
    """낱말 단위 차이 — `[-옛-]{+새+}`. 같은 낱말은 그대로 둔다."""
    a, b = _ws(old).split(" "), _ws(new).split(" ")
    out: list[str] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(" ".join(a[i1:i2]))
            continue
        if i2 > i1:
            out.append("[-" + " ".join(a[i1:i2]) + "-]")
        if j2 > j1:
            out.append("{+" + " ".join(b[j1:j2]) + "+}")
    return " ".join(out)


def _miss(screen: str, where: str, finding_id: str, doc: str, lang: str,
          quote: str, text: str, reason: str = "") -> dict[str, Any]:
    near = closest(quote, text) if text else ""
    return {"screen": screen, "where": where, "finding_id": finding_id, "document": doc, "lang": lang,
            "reason": reason or ("인용문이 비었음" if not quote.strip() else "인용문이 새 원문에 없음"),
            "quote": quote, "closest": near, "diff": word_diff(quote, near) if near else ""}


def _findings(docs: dict[str, Any]) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    return {f["finding_id"]: (d, f) for d in docs.get("documents") or []
            for f in d.get("findings") or [] if f.get("finding_id")}


# ── 화면별 대조 — 각 화면의 진짜 검사와 같은 규칙(엄격 일치·공백 접기·건너뛰는 경계까지) ─────────

def audit_inspection_notes(notes: list[dict[str, Any]], docs: dict[str, Any]) -> list[dict[str, Any]]:
    """web/tests/test_inspection_notes_page.py CommittedNotesTest 의 두 대조(패턴·조항 칸)."""
    out: list[dict[str, Any]] = []
    by_doc = {d.get("document_id"): d for d in docs.get("documents") or []}
    fmap = _findings(docs)
    for n in notes:
        screen = "/" + inp.note_route(n["id"])
        k = 0
        for pi, p in enumerate(n["patterns"]):
            for qi, q in enumerate(p["quotes"]):
                k += 1
                doc = by_doc.get(q["document_id"])
                if not doc:
                    continue          # 시험과 같은 경계 — 정본에 아직 없는 문서는 대조하지 않는다
                where = f"{k}번째 인용 (patterns[{pi}].quotes[{qi}])"
                for field, key in (("firm", "firm_name"), ("date", "published_date"), ("source", "source")):
                    if doc.get(key) != q.get(field):
                        out.append(_miss(screen, where, q.get("finding_id", ""), q["document_id"], "",
                                         "", "", f"{field} 가 문서 정본과 다름: {q.get(field)!r} ≠ {doc.get(key)!r}"))
                if q.get("source") != "FDA Warning Letter":
                    continue
                own = next((f for f in doc.get("findings") or [] if f.get("finding_id") == q.get("finding_id")), None)
                for lang in ("ko", "en"):
                    whole = "\n".join(f.get(FIELD[lang]) or "" for f in doc.get("findings") or [])
                    quote = q[f"quote_{lang}"]
                    if quote not in whole:
                        # 가까운 문장은 인용이 가리킨 지적에서 찾는다(없으면 문서 전체).
                        near_src = (own or {}).get(FIELD[lang]) or whole
                        out.append(_miss(screen, f"{where}.quote_{lang}", q.get("finding_id", ""),
                                         q["document_id"], lang, quote, near_src))
        for ci, c in enumerate(n.get("clauses") or []):
            hit = fmap.get(c.get("finding_id"))
            if not hit or "quote_ko" not in c or hit[0].get("source") != "FDA Warning Letter":
                continue
            d, f = hit
            where = f"조항 칸 {ci + 1}번째 ({c.get('key')}, clauses[{ci}])"
            if d.get("firm_name") != c.get("firm"):
                out.append(_miss(screen, where, c["finding_id"], d.get("document_id", ""), "", "", "",
                                 f"firm 이 문서 정본과 다름: {c.get('firm')!r} ≠ {d.get('firm_name')!r}"))
            for lang in ("ko", "en"):
                quote = c[f"quote_{lang}"]
                text = f.get(FIELD[lang]) or ""
                if quote not in text:
                    out.append(_miss(screen, f"{where}.quote_{lang}", c["finding_id"], d.get("document_id", ""),
                                     lang, quote, text))
    return out


def audit_response_cases(data: dict[str, Any], docs: dict[str, Any]) -> list[dict[str, Any]]:
    """web/response_cases_page.py problems() 의 인용 대조(엄격 일치, 빈 인용도 실패)."""
    out: list[dict[str, Any]] = []
    by_slug = {d.get("slug"): d for d in docs.get("documents") or []}
    for i, c in enumerate(data["cases"]):
        screen = f"회신 사례 {i + 1}번째 ({c['id']}) — 21 CFR {c['clause']} 조항 페이지·/findings/reply/"
        doc = by_slug.get(c["doc_slug"])
        f = next((x for x in (doc or {}).get("findings") or [] if x.get("finding_id") == c["finding_id"]), None)
        if f is None:
            out.append(_miss(screen, "-", c["finding_id"], c["doc_slug"], "", "", "",
                             "지적이 새 문서 정본에 없음(지적 id 가 바뀌었거나 문서가 빠짐)"))
            continue
        for name, q in rcp.quotes(c):
            for lang in rcp.LANGS:
                quote = str(q.get(lang) or "")
                text = f.get(rcp.TEXT_FIELD[lang]) or ""
                if not quote.strip() or quote not in text:
                    out.append(_miss(screen, f"{name}.{lang}", c["finding_id"], c["doc_slug"], lang, quote, text))
    return out


def audit_reply_checklist(data: dict[str, Any], docs: dict[str, Any],
                          cases: "dict[str, Any] | None") -> list[dict[str, Any]]:
    """web/reply_page.py problems() 의 인용 대조(공백 접기, 문서 페이지가 없어진 지적은 건너뜀)."""
    out: list[dict[str, Any]] = []
    pub = reply_page.published(docs)
    by_id = {c["id"]: c for c in (cases or {}).get("cases") or []}
    screen = "/" + reply_page.ROUTE
    for gi, g in enumerate(data["groups"]):
        for ii, q in enumerate(g["items"]):
            loc = f"질문 {q.get('id')} (groups[{gi}].items[{ii}])"
            hit = pub.get(q["finding_id"])
            if hit and _ws(q["quote_en"]) not in _ws(hit[1].get("text_orig")):
                out.append(_miss(screen, f"{loc}.quote_en", q["finding_id"], hit[0].get("slug", ""), "en",
                                 q["quote_en"], hit[1].get("text_orig") or ""))
            for ri, r in enumerate(q.get("requests") or []):
                req = reply_page.request_of(r, by_id)
                if req is None:
                    continue      # 근거 없음은 '기타'(진짜 검사 메시지)로 실린다
                src = f"사례 {r['case']}.requests[{r['request']}]" if "case" in r else "직접 옮긴 문장"
                h = pub.get(req["finding_id"])
                for lang in ("en", "ko"):
                    quote = str(req.get(lang) or "")
                    text = (h[1].get(FIELD[lang]) if h else "") or ""
                    if not _ws(quote) or (h and _ws(quote) not in _ws(text)):
                        out.append(_miss(screen, f"{loc}.requests[{ri}].{lang} ← {src}", req["finding_id"],
                                         (h[0].get("slug", "") if h else ""), lang, quote, text))
    return out


def audit_reply_topics(topics: dict[str, Any], docs: dict[str, Any]) -> list[dict[str, Any]]:
    """web/reply_page.py topic_problems() 의 근거 문장 대조(공백 접기, 문서 페이지가 없어진 지적은 건너뜀)."""
    out: list[dict[str, Any]] = []
    pub = reply_page.published(docs)
    for c in reply_page.topic_cases(topics):
        hit = pub.get(c.get("finding_id"))
        if not hit:
            continue
        text = hit[1].get("text_orig") or ""
        for key, rows in c["evidence"].items():
            for i, quote in enumerate(rows):
                if not reply_page.quoted_in(quote, text):
                    out.append(_miss(f"/{reply_page.ROUTE} 주제별 사례 {c['id']}", f"evidence.{key}[{i}]",
                                     c["finding_id"], hit[0].get("slug", ""), "en", quote, text))
    return out


def real_problems(docs: dict[str, Any]) -> list[str]:
    """빌드가 실제로 쓰는 검사들의 메시지 전부(render.render_site 와 같은 순서·입력)."""
    errs: list[str] = []
    cases = rcp.load()
    if cases is not None:
        errs += [f"[회신 사례] {e}" for e in rcp.problems(cases, docs)]
    checklist = json.loads(reply_page.DATA_FILE.read_text(encoding="utf-8"))
    errs += [f"[회신 점검] {e}" for e in reply_page.problems(checklist, docs, cases)]
    topics = json.loads(reply_page.TOPICS_FILE.read_text(encoding="utf-8"))
    errs += [f"[회신 점검] {e}" for e in reply_page.topic_problems(topics, checklist, docs, cases)]
    try:
        card_data = reply_cards.load(None)
        import firm_aftermath
        pool = reply_cards.question_pool(checklist, cases)
        errs += [f"[브리프 회신 칸] {e}" for e in
                 reply_cards.problems(card_data, docs, pool, firm_aftermath.load_checked())]
    except Exception as exc:  # noqa: BLE001 — 진단 도구가 다른 검사의 실패로 죽지 않게 메시지로 남긴다
        errs.append(f"[브리프 회신 칸] 검사를 돌리지 못함: {exc!r}")
    return errs


def run(docs: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """(자세히 설명한 어긋남, 그 밖의 진짜 검사 메시지)."""
    cases = rcp.load()
    checklist = json.loads(reply_page.DATA_FILE.read_text(encoding="utf-8"))
    misses = (audit_response_cases(cases, docs) if cases else []) \
        + audit_reply_checklist(checklist, docs, cases) \
        + audit_reply_topics(json.loads(reply_page.TOPICS_FILE.read_text(encoding="utf-8")), docs) \
        + audit_inspection_notes(inp.load_notes(), docs)
    # 진짜 검사의 메시지 가운데 위에서 설명한 인용 실패(…원문에 없음)는 빼고 나머지를 싣는다.
    explained = re.compile(r"인용문이 저장된 원문에 없음|이 저장된 원문에 없음|지적이 문서 정본에 없음|가 문서 정본과 다름")
    other = [e for e in real_problems(docs) if not (e.startswith(("[회신 사례]", "[회신 점검]")) and explained.search(e))]
    return misses, other


def report(misses: list[dict[str, Any]], other: list[str]) -> str:
    if not misses and not other:
        return "인용문 대조: 어긋난 곳 없음\n"
    lines = [f"## 인용문이 새 문서 정본과 어긋남 — {len(misses)}곳" + (f" · 기타 검사 실패 {len(other)}건" if other else ""),
             "", "인용을 새 문장으로 고친 가지를 만든 뒤, 그 가지를 `start_ref` 로 넣어 이 워크플로를 다시 돌리면 한 PR 로 끝난다.", ""]
    by_screen: dict[str, list[dict[str, Any]]] = {}
    for m in misses:
        by_screen.setdefault(m["screen"], []).append(m)
    for screen, ms in by_screen.items():
        lines.append(f"### {screen}")
        for m in ms:
            lines.append(f"- **{m['where']}** · 지적 `{m['finding_id']}` · 문서 `{m['document']}` — {m['reason']}")
            if m["quote"]:
                lines.append(f"  - 인용(지금): {m['quote']}")
            if m["closest"]:
                lines.append(f"  - 새 원문의 가장 가까운 문장: {m['closest']}")
                lines.append(f"  - 차이: {m['diff']}")
            elif m["quote"]:
                lines.append("  - 새 원문이 비어 있음")
        lines.append("")
    if other:
        lines.append("### 기타 검사 실패(진짜 검사의 메시지 그대로)")
        lines += [f"- {e}" for e in other]
        lines.append("")
    return "\n".join(lines)


def clause_picks_report(docs: dict[str, Any]) -> str:
    """[2026-12-25] 조항 화면의 '같은 요구를 다룬 지적'(사람이 고른 사례) 가운데 본문이 고른 때와 달라진 것.

    이 갱신을 멈추지 않는다(종료 코드와 무관) — 화면은 구절을 못 찾는 긴 글을 싣지 않아 안전하고, 한꺼번에 많이 빠질
    때만 시험(test_clause_case_picks.PicksDriftTest)이 막는다. 여기서는 사람이 근거 구절을 고칠 수 있게 목록을 남긴다."""
    import clause_text_page as ctp
    drift = ctp.picks_drift(docs.get("documents") or [])
    if not drift:
        return "조항 사례 대조: 본문이 바뀐 고른 사례 없음\n"
    lost = [d for d in drift if not d["shown"]]
    lines = [f"## 조항 사례 — 본문이 바뀐 고른 사례 {len(drift)}건 · 화면에서 빠짐 {len(lost)}건", ""]
    if lost:
        lines += ["`web/data/clause_case_picks.json` 의 근거 구절(quote·quote_ko)을 새 본문의 같은 뜻 구절로 고치고 fp·fp_ko 를 새로 적는다.", ""]
        for d in lost:
            what = "지적이 공개 정본에 없음" if d["reason"] == "missing" else f"{d['lang']} 본문에 구절이 없음"
            lines.append(f"- **{d['clause']}** · 지적 `{d['finding_id']}` — {what}")
            if d["quote"]:
                lines.append(f"  - 구절(지금): {d['quote']}")
        lines.append("")
    gone = [d for d in drift if d["shown"] and not d["kept"]]
    if gone:
        lines += [f"화면에는 글 전체가 보이지만 근거 구절이 새 본문에 없는 사례 {len(gone)}건 — 구절을 새 본문에서 다시 고른다.", ""]
        lines += [f"- **{d['clause']}** · 지적 `{d['finding_id']}` — 구절(지금): {d['quote']}" for d in gone] + [""]
    kept = len(drift) - len(lost) - len(gone)
    if kept:
        lines += [f"본문은 바뀌었지만 구절이 그대로 있어 화면에 남은 사례 {kept}건 — `--restamp-picks` 가 지문(fp·fp_ko)을 새로 적는다.", ""]
    return "\n".join(lines)


def main(argv: "Iterable[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--docs", type=Path, default=DOCS_FILE)
    ap.add_argument("--report", type=Path, help="보고서(markdown)를 쓸 곳")
    ap.add_argument("--json", type=Path, help="어긋남 목록(JSON)을 쓸 곳")
    ap.add_argument("--clause-report", type=Path, help="조항 사례(고른 지적) 보고서를 쓸 곳 — 종료 코드와 무관")
    ap.add_argument("--restamp-picks", action="store_true",
                    help="구절이 그대로인 고른 사례의 지문을 새로 적는다(구절이 사라진 사례는 그대로 두고 보고서에 남긴다)")
    args = ap.parse_args(list(argv) if argv is not None else None)
    docs = json.loads(args.docs.read_text(encoding="utf-8"))
    misses, other = run(docs)
    text = report(misses, other)
    print(text)
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    note = ""
    if args.restamp_picks:
        import clause_text_page as ctp
        n = ctp.restamp_picks(docs.get("documents") or [])
        note = f"조항 사례 지문 갱신: 구절이 그대로인 {n}건\n\n"
    if args.clause_report:
        ctext = note + clause_picks_report(docs)
        print(ctext)
        args.clause_report.write_text(ctext, encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps({"misses": misses, "other": other}, ensure_ascii=False, indent=1),
                             encoding="utf-8")
    return 1 if misses or other else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
