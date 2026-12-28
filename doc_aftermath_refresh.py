#!/usr/bin/env python3
"""483 문서 페이지 '이 실사 뒤'의 정본(`web/data/doc_aftermath.json`)을 DB 에서 다시 만든다(읽기만).

    python doc_aftermath_refresh.py            # SUPABASE_URL · SUPABASE_SERVICE_ROLE_KEY 필요
    python doc_aftermath_refresh.py --dry-run

대상은 `findings_docs.json`(anon 으로 뽑은 공개 문서 정본)에 있는 FDA 483 문서뿐이다 — 공개되지 않은 483 에는
쓰지 않는다. 연결 조건은 web/doc_aftermath.py 머리말과 같다.
  · FEI 로 이은 서한: 브리프 '이 회사의 그 뒤'(firm_aftermath_refresh.build)와 같은 규칙 — 서한 본문에서 FEI·실사
    종료일을 직접 읽어 483 과 견준다. 사람이 확인한 값은 `firm_aftermath.json` 의 `confirmed` 를 그대로 쓴다.
  · 211 연결표(`firm_event_wl_link`): 표가 있을 때만 읽는다(없으면 FEI 로 이은 서한만). 날짜·이름으로 이은 쌍은
    우리 공개 문서의 업체 키가 483 과 같을 때만 싣는다.
  · 공개된 서한만: 지적 가운데 scope_status=ok · review_status<>rejected · 국문이 있는(또는 KO) 것이 하나라도 있는
    서한만 싣는다(211 표에는 비공개 서한 쌍도 들어 있다). 같은 서한은 FDA 주소 끝으로 한 번만.
service-role 키를 쓰는 까닭: 서한 본문(raw_signals)과 211 표는 anon 에 열려 있지 않다. 위 두 거르기(공개 483 ·
공개 서한)로 비공개 행이 화면에 오르지 않게 한다.

종료 코드: 0 기록 · 10 변경 없음 · 3 읽기 실패(파일 그대로) · 4 문서 수 20% 이상 감소 또는 검사 위반(파일 그대로 · 알림).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))
import doc_aftermath as page  # noqa: E402
import firm_aftermath  # noqa: E402
import firm_aftermath_refresh as fa  # noqa: E402

EXIT_NO_CHANGE = 10
EXIT_READ_FAIL = 3
EXIT_GATE = 4
MAX_DROP_PCT = 20
DOCS_FILE = ROOT / "web" / "data" / "findings_docs.json"
LINK_TABLE = "firm_event_wl_link"
_KEEP = ("fei", "inspection_end", "date", "url", "import_alerts", "link")


def _letter(raw: dict[str, Any], fei483: str, end: str, link: str) -> dict[str, Any]:
    f = fa.letter_facts(raw, fei483)
    alerts = [{"no": n, "date": d} for n, d in f["import_alerts"] if d and end <= d <= f["date"]]
    return {"fei": f["fei"] if link == "fei" else "", "inspection_end": end, "date": f["date"], "url": f["url"],
            "import_alerts": alerts, "link": link}


def build(docs483: dict[str, dict[str, Any]], rows483: list[dict[str, Any]], letters: list[dict[str, Any]],
          confirmed: dict[str, dict[str, str]], pairs: list[dict[str, Any]], public_tails: set[str],
          wl_firm_key: dict[str, str]) -> "tuple[dict[str, Any], list[str]]":
    """(문서별 자료, 사람이 대조할 것).

    `rows483`·`letters` 는 firm_aftermath_refresh.fetch 와 같은 모양. `pairs` 는 211 표 한 줄마다
    {doc_id, fei, occurred_on, verdict(483 쪽), basis, inspected_on, letter_date, wl_fei, raw(서한 원자료)}.
    `public_tails` 는 공개 지적이 있는 서한의 주소 끝, `wl_firm_key` 는 주소 끝 → 우리 공개 문서의 업체 키.
    """
    base, todo = fa.build(set(docs483), rows483, letters, confirmed)
    out: dict[str, Any] = {}
    for did, e in base.items():
        ls = [{**{k: w[k] for k in _KEEP if k in w}, "link": "fei"} for w in e["letters"]
              if firm_aftermath.tail(w["url"]) in public_tails]
        out[did] = {"fei": e["fei"], "inspection_end": e["inspection_end"], "verdict": e["verdict"], "letters": ls}
    for p in pairs:
        did, end, fei = p["doc_id"], str(p.get("occurred_on") or ""), str(p.get("fei") or "")
        if did not in docs483 or not end or not fei:
            continue
        if str(p.get("inspected_on") or "") != end:
            todo.append(f"{did}: 211 표의 실사일 {p.get('inspected_on')} ≠ 483 실사 종료일 {end}")
            continue
        w = _letter(p["raw"], fei, end, "fei" if p["basis"] == "fei_date" else "name")
        key = firm_aftermath.tail(w["url"])
        if not w["date"] or key not in public_tails:
            continue
        if str(p.get("letter_date") or "") and str(p["letter_date"]) != w["date"]:
            todo.append(f"{did}: 211 표의 서한 날짜 {p['letter_date']} ≠ 서한 원자료 {w['date']}")
            continue
        if w["date"] < end:           # 경과가 거꾸로(서한이 실사보다 앞)인 쌍은 싣지 않는다
            todo.append(f"{did}: 서한 날짜 {w['date']} 가 실사 종료일 {end} 보다 앞섬 — {w['url']}")
            continue
        if w["link"] == "fei":
            if str(p.get("wl_fei") or "") != fei:
                todo.append(f"{did}: 211 표 fei_date 쌍인데 FEI 가 다름 — {w['url']}")
                continue
            w["fei"] = fei
        elif not page.firm_key_match(wl_firm_key.get(key), docs483[did].get("firm_key")):
            continue                  # 이름으로만 이은 쌍은 같은 업체 키일 때만(다른 법인을 잇지 않는다)
        e = out.setdefault(did, {"fei": fei, "inspection_end": end,
                                 "verdict": p.get("verdict") if p.get("verdict") in firm_aftermath.VERDICTS else "",
                                 "letters": []})
        if e["fei"] != fei or e["inspection_end"] != end:
            continue
        if key not in {firm_aftermath.tail(x["url"]) for x in e["letters"]}:
            e["letters"].append(w)
    for e in out.values():
        e["letters"].sort(key=lambda w: (w["date"], w["url"]))
    return dict(sorted((k, v) for k, v in out.items() if v["verdict"] or v["letters"])), todo


def public_483(path: Path = DOCS_FILE) -> "tuple[dict[str, dict[str, Any]], dict[str, str]]":
    """(공개 483 문서 id → 문서, 서한 주소 끝 → 업체 키). 원천은 anon 으로 뽑은 문서 정본이다."""
    docs = json.loads(path.read_text(encoding="utf-8"))["documents"]
    d483 = {d["document_id"]: d for d in docs if d.get("source") == "FDA 483"}
    wl = {firm_aftermath.tail(d.get("evidence_url")): d.get("firm_key") or ""
          for d in docs if d.get("source") == "FDA Warning Letter"}
    return d483, wl


def _link_rows(http: Any, base: str, key: str) -> list[dict[str, Any]]:
    """211 표. 표가 없으면(마이그레이션 전) 빈 목록 — 화면은 FEI 로 이은 서한만으로 그대로다."""
    r = http.get(f"{base}/rest/v1/{LINK_TABLE}", params={
        "select": "wl_event_id,event_483_id,basis,inspected_on,letter_date", "order": "wl_event_id.asc,event_483_id.asc",
        "limit": "1"}, headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=60)
    if r.status_code == 404:
        return []
    if r.status_code != 200:
        raise RuntimeError(f"{LINK_TABLE} HTTP {r.status_code}")
    return fa._get(http, base, key, LINK_TABLE, {
        "select": "wl_event_id,event_483_id,basis,inspected_on,letter_date",
        "order": "wl_event_id.asc,event_483_id.asc"})


def fetch(base: str, key: str, docs483: set[str], http: Any) -> dict[str, Any]:
    """공개 483 의 firm_event 줄, 그 FEI 의 서한 후보, 211 표 쌍, 서한 주소 끝 → 서한 문서 id 를 묶어서 조금씩 읽는다."""
    rows: list[dict[str, Any]] = []
    ids = sorted(docs483)
    for i in range(0, len(ids), 80):
        rows += fa._get(http, base, key, "firm_event", {
            "select": "doc_id,fei,occurred_on,event_date,verdict", "event_kind": "eq.fda_483",
            "match_basis": "eq.fei", "doc_id": f"in.({','.join(ids[i:i + 80])})", "order": "event_id.asc"})
    feis = sorted({r["fei"] for r in rows if r.get("fei")})
    refs: list[dict[str, Any]] = []
    for i in range(0, len(feis), 80):
        refs += fa._get(http, base, key, "firm_event", {
            "select": "fei,source_ref,doc_id", "event_kind": "eq.fda_warning_letter",
            "fei": f"in.({','.join(feis[i:i + 80])})", "order": "event_id.asc"})
    links = _link_rows(http, base, key)
    ev_ids = sorted({str(x) for r in links for x in (r["wl_event_id"], r["event_483_id"])})
    events: dict[str, dict[str, Any]] = {}
    for i in range(0, len(ev_ids), 80):
        for r in fa._get(http, base, key, "firm_event", {
                "select": "event_id,doc_id,source_ref,fei,occurred_on,verdict",
                "event_id": f"in.({','.join(ev_ids[i:i + 80])})", "order": "event_id.asc"}):
            events[str(r["event_id"])] = r
    ref_doc = {r["source_ref"]: r["doc_id"] for r in refs}
    ref_doc.update({events[str(r["wl_event_id"])]["source_ref"]: events[str(r["wl_event_id"])]["doc_id"]
                    for r in links if str(r["wl_event_id"]) in events})
    raws: dict[str, dict[str, Any]] = {}
    want = sorted(ref_doc)
    for i in range(0, len(want), 20):
        for r in fa._get(http, base, key, "raw_signals", {"select": "raw_signal_id,raw_json", "order": "raw_signal_id.asc",
                                                          "raw_signal_id": f"in.({','.join(want[i:i + 20])})"}):
            raws[r["raw_signal_id"]] = json.loads(r["raw_json"] or "{}")
    pairs = []
    for r in links:
        w, i = events.get(str(r["wl_event_id"])), events.get(str(r["event_483_id"]))
        if not w or not i or w["source_ref"] not in raws:
            continue
        pairs.append({"doc_id": i["doc_id"], "fei": i.get("fei") or "", "occurred_on": i.get("occurred_on") or "",
                      "verdict": i.get("verdict") or "", "basis": r["basis"], "inspected_on": r["inspected_on"],
                      "letter_date": r["letter_date"], "wl_fei": w.get("fei") or "", "raw": raws[w["source_ref"]]})
    return {"rows": rows, "letters": [{"fei": r["fei"], "raw": raws[r["source_ref"]]} for r in refs if r["source_ref"] in raws],
            "pairs": pairs,
            "wl_docs": {firm_aftermath.tail(raws[ref].get("url")): doc for ref, doc in ref_doc.items() if ref in raws}}


def public_letter_tails(http: Any, base: str, key: str, tail_to_doc: dict[str, str]) -> set[str]:
    docs = sorted({d for d in tail_to_doc.values() if d})
    ok: set[str] = set()
    for i in range(0, len(docs), 60):
        for r in fa._get(http, base, key, "findings", {
                "select": "document_id", "document_id": f"in.({','.join(docs[i:i + 60])})",
                "scope_status": "eq.ok", "review_status": "neq.rejected",
                "or": '(finding_text_ko.neq."",finding_language.eq.KO)', "order": "document_id.asc"}):
            ok.add(r["document_id"])
    return {t for t, d in tail_to_doc.items() if d in ok}


def serialize(data: dict[str, Any]) -> str:
    """문서 하나 = 한 줄(주간 갱신의 차이가 바뀐 문서만 보이게)."""
    docs = data.get("docs") or {}
    body = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False, sort_keys=True)}"
                      for k, v in sorted(docs.items()))
    return f'{{\n "schema_version": {page.SCHEMA_VERSION},\n "docs": {{\n{body}\n }}\n}}\n'


def main(argv: "list[str] | None" = None, *, http: Any = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="'이 실사 뒤' 정본 다시 만들기")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--docs", type=Path, default=DOCS_FILE)
    ap.add_argument("--confirmed", type=Path, default=firm_aftermath.DATA_FILE)
    ap.add_argument("--out", type=Path, default=page.DATA_FILE)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    old = page.load(a.out)
    creds = resolve_supabase_service_credentials(a)
    if creds is None:
        print("SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 없어 지난 파일을 그대로 둡니다.", file=sys.stderr)
        return EXIT_READ_FAIL
    if http is None:
        import requests as http
    try:
        docs483, wl_key = public_483(a.docs)
        base = normalize_supabase_url(creds[0]) or ""
        got = fetch(base, creds[1], set(docs483), http)
        tails = public_letter_tails(http, base, creds[1], got["wl_docs"])
        confirmed = firm_aftermath.load(a.confirmed).get("confirmed") or {}
        docs, todo = build(docs483, got["rows"], got["letters"], confirmed, got["pairs"], tails, wl_key)
    except Exception as exc:  # noqa: BLE001 — 어떤 실패든 파일을 건드리지 않고 끝낸다
        print(f"읽기 실패(지난 파일 그대로): {type(exc).__name__}: {str(exc)[:160]}", file=sys.stderr)
        return EXIT_READ_FAIL
    new = {"schema_version": page.SCHEMA_VERSION, "docs": docs}
    print(f"문서 {len(docs)}건 · 판정 {sum(bool(e['verdict']) for e in docs.values())} · "
          f"경고서한 {sum(bool(e['letters']) for e in docs.values())} · 211 쌍 {len(got['pairs'])}")
    for t in todo:
        print(f"- 대조 필요: {t}")
    before = len(old.get("docs") or {})
    errs = page.problems(new)
    if errs or (before and (before - len(docs)) * 100 >= before * MAX_DROP_PCT):
        print(f"게이트 위반(지난 파일 그대로): {errs[:5] or f'문서 {before} → {len(docs)}'}", file=sys.stderr)
        return EXIT_GATE
    if docs == (old.get("docs") or {}):
        print("변경 없음")
        return EXIT_NO_CHANGE
    if not a.dry_run:
        a.out.write_text(serialize(new), encoding="utf-8", newline="\n")
        print(f"기록: {a.out.name}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
