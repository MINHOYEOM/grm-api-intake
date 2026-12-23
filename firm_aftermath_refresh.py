#!/usr/bin/env python3
"""브리프 483 카드의 '이 회사의 그 뒤' 정본(`web/data/firm_aftermath.json`)을 DB 에서 다시 만든다(읽기만).

    python firm_aftermath_refresh.py            # SUPABASE_URL · SUPABASE_SERVICE_ROLE_KEY 필요
    python firm_aftermath_refresh.py --dry-run

발행된 호의 483 카드만 본다. 연결 조건은 web/firm_aftermath.py 머리말과 같다.
  · 판정: `firm_event`(178)가 FEI·실사 종료일이 둘 다 같을 때만 채운 값.
  · 경고서한: `firm_event` 는 이름으로 맞춘 서한도 담으므로 후보로만 쓰고, 서한 본문에서 FEI 와 실사 종료일을
    직접 읽어 483 과 견준다. 저장된 본문에 첫머리가 없어 읽지 못하면 싣지 않고 '대조 필요'로 알린다.
    공식 서한을 보고 확인한 값(이을 수 없으면 `skip` 이유)은 파일의 `confirmed` 에 남기며, 다시 만들어도 지워지지 않는다.
게이트: 실을 카드가 직전보다 20% 이상 줄면 쓰지 않는다(exit 2). 변경이 없으면 exit 10.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))
import firm_aftermath as page  # noqa: E402

EXIT_NO_CHANGE = 10
MAX_DROP_PCT = 20
_MONTHS = {m: i for i, m in enumerate(("January February March April May June July August September October "
                                       "November December").split(), 1)}
_M = "(" + "|".join(_MONTHS) + ")"
# from August 26 to September 6, 2024 · from October 6 to 14, 2025 · between June 6, 2025, and June 13, 2025
_RANGE = re.compile(rf"\b(?:from|between)\s+{_M}\s+\d{{1,2}}(?:,\s*\d{{4}})?,?\s+(?:to|through|and|[-–])\s+"
                    rf"(?:{_M}\s+)?(\d{{1,2}}),?\s+(\d{{4}})")
_ALERT = re.compile(rf"\bplaced\b[^.;]{{0,160}}\byour firm\b[^.;]{{0,40}}\bImport Alert (\d{{2}}-\d{{2,3}}) on "
                    rf"{_M} (\d{{1,2}}), (\d{{4}})")


def _iso(month: str, day: str, year: str) -> str:
    try:
        return date(int(year), _MONTHS[month], int(day)).isoformat()
    except ValueError:
        return ""


def letter_facts(raw: dict[str, Any], fei: str) -> dict[str, Any]:
    """서한 본문에서 FEI·실사 종료일·수입경보를 읽는다. 읽지 못한 것은 빈 값이다(추측하지 않는다)."""
    body = re.sub(r"\s+", " ", str(raw.get("wl_body_full") or ""))
    # 실사 기간은 서한 첫머리(위반 목록 앞)에만 적힌다 — 뒤쪽의 시험·회신 기간을 집지 않는다.
    head = body[:1600]
    end = basis = ""
    m = _RANGE.search(head)
    if m and re.search(r"\binspect", head[:m.start()], re.I):
        end, basis = _iso(m.group(2) or m.group(1), m.group(3), m.group(4)), m.group(0)
    d = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", str(raw.get("letter_date") or ""))
    return {"fei": fei if re.search(rf"\b{fei}\b", body) else "", "inspection_end": end, "basis": basis,
            "date": f"{d.group(3)}-{d.group(1)}-{d.group(2)}" if d else "", "url": str(raw.get("url") or ""),
            "import_alerts": sorted({(a.group(1), _iso(a.group(2), a.group(3), a.group(4)))
                                     for a in _ALERT.finditer(body)})}


def build(cards: "set[str]", rows483: list[dict[str, Any]], letters: list[dict[str, Any]],
          confirmed: "dict[str, dict[str, str]]") -> "tuple[dict[str, Any], list[str]]":
    """(카드별 자료, 사람이 대조할 것). `letters` 는 {fei, raw} — firm_event 가 그 FEI 로 이은 서한 후보."""
    out: dict[str, Any] = {}
    todo: list[str] = []
    by_fei: dict[str, list[dict[str, Any]]] = {}
    for w in letters:
        by_fei.setdefault(w["fei"], []).append(w["raw"])
    for r in rows483:
        cid, fei, end = r["doc_id"], r["fei"], r["occurred_on"]
        if cid not in cards or not fei or not end:
            continue
        entry = {"fei": fei, "inspection_end": end, "published": r["event_date"], "verdict": r.get("verdict") or "",
                 "letters": []}
        if entry["verdict"] not in ("", *page.VERDICTS):
            todo.append(f"{cid}: 483 이 있는 실사에 판정 {entry['verdict']} — 원자료 확인")
            entry["verdict"] = ""
        for raw in by_fei.get(fei, []):
            f = letter_facts(raw, fei)
            c = confirmed.get(page.tail(f["url"])) or {}
            if c.get("skip"):       # 원문을 보고 이을 수 없다고 확인한 서한
                continue
            f["fei"] = f["fei"] or c.get("fei", "")
            if not f["inspection_end"]:
                f["inspection_end"], f["basis"] = c.get("inspection_end", ""), c.get("basis", "")
            if not f["date"] or f["date"] < end:
                continue
            if not f["fei"] or not f["inspection_end"]:
                todo.append(f"{cid}: 서한에서 {'FEI' if not f['fei'] else '실사 날짜'}를 읽지 못함 — {f['url']}")
                continue
            if f["fei"] != fei or f["inspection_end"] != end:
                continue
            alerts = [{"no": n, "date": d} for n, d in f["import_alerts"] if d and end <= d <= f["date"]]
            entry["letters"].append({**f, "import_alerts": alerts})
        entry["letters"].sort(key=lambda w: (w["date"], w["url"]))
        if entry["verdict"] or entry["letters"]:
            out[cid] = entry
    return dict(sorted(out.items())), todo


def brief_cards(folder: Path) -> set[str]:
    ids: set[str] = set()
    for p in folder.glob("brief_web_*.json"):
        ids |= {str(c.get("id")) for c in json.loads(p.read_text(encoding="utf-8")).get("cards") or []
                if str(c.get("id")).startswith("fda483-")}
    return ids


def serialize(data: dict[str, Any]) -> str:
    """카드 하나 = 한 줄(주간 갱신의 차이가 바뀐 카드만 보이게)."""
    def block(d: dict[str, Any]) -> str:
        return "{\n" + ",\n".join(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in sorted(d.items())) + "\n }"
    return (f'{{\n "schema_version": {page.SCHEMA_VERSION},\n "confirmed": {block(data.get("confirmed") or {})},\n'
            f' "cards": {block(data.get("cards") or {})}\n}}\n')


def _get(http: Any, base: str, key: str, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    while True:
        r = http.get(f"{base}/rest/v1/{table}", params={**params, "limit": "500", "offset": str(len(rows))},
                     headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"{table} HTTP {r.status_code}")      # 본문은 찍지 않는다(키 유출 방지)
        chunk = r.json()
        rows += chunk
        if len(chunk) < 500:
            return rows


def fetch(base: str, key: str, cards: set[str], http: Any) -> "tuple[list[dict[str, Any]], list[dict[str, Any]]]":
    """카드가 있는 483 과, 그 FEI 의 경고서한 본문만 읽는다(묶어서 조금씩)."""
    rows: list[dict[str, Any]] = []
    ids = sorted(cards)
    for i in range(0, len(ids), 80):
        rows += _get(http, base, key, "firm_event", {
            "select": "doc_id,fei,occurred_on,event_date,verdict", "event_kind": "eq.fda_483",
            "match_basis": "eq.fei", "doc_id": f"in.({','.join(ids[i:i + 80])})", "order": "event_id.asc"})
    feis = sorted({r["fei"] for r in rows if r.get("fei")})
    refs: list[dict[str, Any]] = []
    for i in range(0, len(feis), 80):
        refs += _get(http, base, key, "firm_event", {
            "select": "fei,source_ref", "event_kind": "eq.fda_warning_letter",
            "fei": f"in.({','.join(feis[i:i + 80])})", "order": "event_id.asc"})
    raws: dict[str, dict[str, Any]] = {}
    want = sorted({r["source_ref"] for r in refs})
    for i in range(0, len(want), 20):
        for r in _get(http, base, key, "raw_signals", {"select": "raw_signal_id,raw_json", "order": "raw_signal_id.asc",
                                                       "raw_signal_id": f"in.({','.join(want[i:i + 20])})"}):
            raws[r["raw_signal_id"]] = json.loads(r["raw_json"] or "{}")
    return rows, [{"fei": r["fei"], "raw": raws[r["source_ref"]]} for r in refs if r["source_ref"] in raws]


def main(argv: "list[str] | None" = None, *, http: Any = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="'이 회사의 그 뒤' 정본 다시 만들기")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--briefs", type=Path, default=ROOT / "web" / "data" / "briefs")
    ap.add_argument("--out", type=Path, default=page.DATA_FILE)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    creds = resolve_supabase_service_credentials(a)
    if creds is None:
        print("SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 필요합니다.", file=sys.stderr)
        return 2
    if http is None:
        import requests as http
    old = page.load(a.out)
    try:
        cards = brief_cards(a.briefs)
        rows, letters = fetch(normalize_supabase_url(creds[0]) or "", creds[1], cards, http)
        got, todo = build(cards, rows, letters, old.get("confirmed") or {})
    except Exception as exc:  # noqa: BLE001 — 어떤 실패든 파일을 건드리지 않고 끝낸다
        print(f"실패(파일 그대로): {type(exc).__name__}: {str(exc)[:160]}", file=sys.stderr)
        return 2
    new = {"schema_version": page.SCHEMA_VERSION, "confirmed": old.get("confirmed") or {}, "cards": got}
    print(f"카드 {len(got)}장 · 판정 {sum(bool(e['verdict']) for e in got.values())} · "
          f"경고서한 {sum(bool(e['letters']) for e in got.values())}")
    for t in todo:
        print(f"- 대조 필요: {t}")
    before = len(old.get("cards") or {})
    errs = page.problems(new)
    if errs or (before and (before - len(got)) * 100 >= before * MAX_DROP_PCT):
        print(f"게이트 위반(파일 그대로): {errs[:5] or f'카드 {before} → {len(got)}'}", file=sys.stderr)
        return 2
    if new["cards"] == (old.get("cards") or {}):
        print("변경 없음")
        return EXIT_NO_CHANGE
    if not a.dry_run:
        a.out.write_text(serialize(new), encoding="utf-8", newline="\n")
        print(f"기록: {a.out.name}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
