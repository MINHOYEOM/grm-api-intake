"""지적을 원문 차례로 놓고, 원문 번호를 아는 지적에만 그 번호를 붙인다(2026-12-29).

종전 문서 화면은 지적 고유 id(해시) 순서로 1·2·3 을 매겨 원문 483 의 'Observation 3' 과 우리 3번이 달랐다.

차례 자료 `data/finding_order.json` 은 한 번 적힌 값을 이어 쓴다(2026-12-29 에 저장된 원문과 견줘 채웠다). 새로 들어온
지적만 문서 갱신이 두 걸음으로 붙인다.
  1) `build` (anon): finding_id 가 (raw_signal_id, 순번, 문장)의 해시라 순번을 1부터 넣어 보면 되찾는다. FDA 483 의 관찰
     번호와 캐나다 실사의 no 는 순번이 곧 원문 번호고, 식약처는 표의 줄 순서다.
  2) `fill` (service-role · 이 파일을 직접 실행): 1)로 못 정한 문서만 저장된 원문을 읽는다. 경고서한은 지적이 본문에서
     시작하는 자리로 놓고 바로 앞에 적힌 번호를 읽는다. 한 문서에 483 양식이 여럿이면 원문 목록의 순서로 놓는다.

  {"documents": {문서 id: {finding_id: [자리 또는 null, 원문 번호 또는 null]}}}

원문과 견줘 손으로 바로잡은 문서는 `data/finding_order_pins.json` 에 적는다. 읽을 때(`load`) 그 값이 이겨,
갱신이 문서를 다시 계산해도 남는다.

자리는 정렬에만 쓴다. 번호는 한 문서에서 되풀이될 수 있다(양식이 여럿인 483 · 절마다 1부터 다시 세는 경고서한).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import grm_findings as gf  # noqa: E402

ORDER_FILE = ROOT / "web" / "data" / "finding_order.json"
PINS_FILE = ROOT / "web" / "data" / "finding_order_pins.json"
DOCS_FILE = ROOT / "web" / "data" / "findings_docs.json"
SCHEMA_VERSION = "grm-finding-order/v1"
NUMBERED_SOURCES = frozenset({"FDA 483", "Health Canada Inspection"})
WARNING_LETTER = "FDA Warning Letter"
MAX_ORDINAL = 200
STRAY_GAP = 3
WL_MAX_SKIP = 4                   # 경고서한 545건에서 번호가 이보다 크게 뛴 곳은 문장 끝 숫자 한 곳뿐이었다
_ITEM_NO_RE = re.compile(r"(?<![\w.(])(\d{1,2})[.)]\s+(?=[\"“'‘(]?[A-Z])")
_PRINTED_NO_RE = re.compile(r"(?:^|[^0-9.])(\d{1,2})[.)]\s?$")

Order = dict[str, dict[str, list[Any]]]


def solve(finding_id: str, raw_signal_id: str, text: str, limit: int = MAX_ORDINAL) -> "int | None":
    """finding_id 를 만들 때 쓴 순번. 문장이 그 뒤 바뀌었으면 None."""
    for n in range(1, limit + 1):
        if gf.finding_from_raw_signal({"raw_signal_id": raw_signal_id}, finding_text=text, ordinal=n,
                                      category_code="-")["finding_id"] == finding_id:
            return n
    return None


def _text(f: dict[str, Any]) -> str:
    return (f.get("text_orig") or f["text_ko"]).strip()


def drop_stray_numbers(rows: dict[str, list[Any]]) -> dict[str, list[Any]]:
    """자리 순서로 놓고, 앞뒤 번호와 크게 어긋난 번호는 비운다(8·40·11 의 40, "OOS No. 14." 의 14). 1 부터 다시 세는 것은 둔다."""
    out = {k: list(v) for k, v in sorted(rows.items(), key=lambda kv: (kv[1][0] is None, kv[1][0] or 0, kv[0]))}
    seq = [v for v in out.values() if v[0] and v[1]]
    nos = [v[1] for v in seq]
    before = 0
    for i, n in enumerate(nos):
        if i + 1 < len(nos):
            after = nos[i + 1]
            stray = before < after and (before - n >= STRAY_GAP or n - after >= STRAY_GAP)
        else:
            stray = n != 1 and before - n >= STRAY_GAP
        if stray:
            seq[i][1] = None
        else:
            before = n
    return out


def number_after_lead(rows: dict[str, list[Any]], text_of: dict[str, str]) -> dict[str, list[Any]]:
    """경고서한의 첫 항목은 머리 문장에 붙어 있기도 하다("… More specifically, 1. The compounded …"). 글 안의 항목
    번호가 1 하나뿐이고 바로 다음 지적이 2 일 때만 1 로 적는다."""
    items = list(rows.items())
    for (fid, row), (_, after) in zip(items, items[1:]):
        if row[0] and row[1] is None and after[1] == 2 and _ITEM_NO_RE.findall(text_of.get(fid, "")) == ["1"]:
            row[1] = 1
    return rows


def missing(doc: dict[str, Any], orders: Order) -> bool:
    have = orders.get(doc["document_id"]) or {}
    return len(doc["findings"]) > 1 and any(f["finding_id"] not in have for f in doc["findings"])


def build(docs: list[dict[str, Any]], raw_ids: dict[str, str], previous: "Order | None" = None) -> Order:
    """지난 값은 그대로 잇고, 새 문서는 순번을 모두 되찾아 서로 다를 때만 싣는다. 나머지는 `fill` 의 몫이다."""
    out: Order = {}
    for doc in docs:
        old = (previous or {}).get(doc["document_id"]) or {}
        rows = {f["finding_id"]: old[f["finding_id"]] for f in doc["findings"] if f["finding_id"] in old}
        if missing(doc, {doc["document_id"]: rows}) and doc["source"] != WARNING_LETTER:
            got = {f["finding_id"]: solve(f["finding_id"], raw_ids[f["finding_id"]], _text(f))
                   for f in doc["findings"] if raw_ids.get(f["finding_id"])}
            if len(got) == len(doc["findings"]) and all(got.values()) and len(set(got.values())) == len(got):
                numbered = doc["source"] in NUMBERED_SOURCES
                rows = drop_stray_numbers({k: [n, n if numbered else None] for k, n in got.items()})
        if rows:
            out[doc["document_id"]] = rows
    return out


def rows_from_raw(doc: dict[str, Any], signal: dict[str, Any]) -> dict[str, list[Any]]:
    """저장된 원문 한 건으로 문서의 차례를 정한다. 원문에서 찾지 못한 지적은 [None, None]."""
    rows: dict[str, list[Any]] = {f["finding_id"]: [None, None] for f in doc["findings"]}
    if doc["source"] == WARNING_LETTER:
        body = " ".join(str(json.loads(signal.get("raw_json") or "{}").get("wl_body_full") or "").split())
        spots = []
        for f in doc["findings"]:
            text = " ".join(_text(f).split())
            at = next((p for p in (body.find(text[:n]) for n in (200, 60)) if p >= 0), None)
            if at is not None:
                spots.append((at, -len(text), f["finding_id"]))
        last = 0
        for place, (at, _, fid) in enumerate(sorted(spots), start=1):
            m = _PRINTED_NO_RE.search(body[max(0, at - 6):at])
            no = int(m.group(1)) if m else 0
            if not 0 < no <= last + WL_MAX_SKIP:               # 문장 끝의 숫자("OOS No. 14.")
                rows[fid] = [place, None]
                continue
            rows[fid], last = [place, no], no
        return number_after_lead(drop_stray_numbers(rows), {f["finding_id"]: _text(f) for f in doc["findings"]})
    import findings_extractors as fx                          # 화면 빌드는 추출기를 부르지 않는다
    text_of = {f["finding_id"]: _text(f) for f in doc["findings"]}
    ids = [f["finding_id"] for f in fx.findings_from_raw_signal(signal)]
    for place, fid in enumerate((i for i in ids if i in rows), start=1):
        no = solve(fid, signal["raw_signal_id"], text_of[fid]) if doc["source"] in NUMBERED_SOURCES else None
        rows[fid] = [place, no]
    return drop_stray_numbers(rows)


def fill(docs: list[dict[str, Any]], orders: Order, signals: dict[str, dict[str, Any]]) -> list[str]:
    """차례가 빠진 문서를 채우고 그 id 를 돌려준다. `signals` 는 {문서 id: raw_signals 행}. 아는 자리가 줄어들면 지난 값을 둔다."""
    done = []
    for doc in docs:
        did = doc["document_id"]
        if did not in signals or not missing(doc, orders):
            continue
        old, new = orders.get(did) or {}, rows_from_raw(doc, signals[did])
        if sum(v[0] is not None for v in new.values()) < sum(v[0] is not None for v in old.values()):
            new = {**{k: [None, None] for k in new}, **old}
        orders[did] = drop_stray_numbers(new)
        done.append(did)
    return done


def _read(path: Path, schema: str) -> Order:
    if not path.is_file():
        return {}
    obj = json.loads(path.read_text(encoding="utf-8"))
    if obj.get("schema_version") != schema:
        raise ValueError(f"{path.name} 스키마 불일치: {obj.get('schema_version')!r}")
    return obj["documents"]


def load(path: Path = ORDER_FILE, pins: "Path | None" = None) -> Order:
    """차례 자료에 손으로 정한 값(`pins`)을 덮어 돌려준다."""
    orders = _read(path, SCHEMA_VERSION)
    if pins is None and path.resolve() == ORDER_FILE.resolve():
        pins = PINS_FILE
    for did, rows in (_read(pins, "grm-finding-order-pins/v1") if pins else {}).items():
        orders[did] = {**(orders.get(did) or {}), **rows}
    return orders


def write(path: Path, orders: Order, measured_on: str) -> int:
    head = json.dumps({"schema_version": SCHEMA_VERSION, "measured_on": measured_on})[:-1]
    # 줄 차례도 원문 차례로 고정한다 — `build` 는 문서 자료의 차례(지적 id)로 읽어, 그대로 쓰면 값이 같아도 파일이 통째로 바뀐다.
    lines = [json.dumps(k) + ": " + json.dumps(dict(sorted(v.items(), key=lambda kv: (kv[1][0] is None, kv[1][0] or 0))),
                                               separators=(",", ":")) for k, v in sorted(orders.items())]
    path.write_text(head + ', "documents": {\n' + ",\n".join(lines) + "\n}}\n", encoding="utf-8", newline="\n")
    return sum(map(len, orders.values()))


def attach(docs_data: "dict[str, Any] | None", orders: "Order | None" = None) -> None:
    """문서에 `finding_order` 를 붙인다. findings 자체의 순서는 그대로 둔다 — GRM 요지의 해시가 그 순서에 기댄다."""
    orders = load() if orders is None else orders
    for doc in (docs_data or {}).get("documents") or []:
        if orders.get(doc["document_id"]):
            doc["finding_order"] = orders[doc["document_id"]]


def in_order(doc: dict[str, Any], findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """원문 차례. 자리를 모르는 지적은 뒤에, 있던 순서대로."""
    order = doc.get("finding_order")
    if not order:
        return findings
    return sorted(findings, key=lambda f: (order.get(f.get("finding_id")) or [None])[0] or float("inf"))


def numbers(doc: dict[str, Any]) -> dict[str, int]:
    """화면에 붙일 원문 번호 — 아는 지적만."""
    return {k: n for k, (_, n) in (doc.get("finding_order") or {}).items() if n}


def _fetch_signals(docs: list[dict[str, Any]], base: str, key: str, http: Any) -> dict[str, dict[str, Any]]:
    """공개 문서의 지적 id → 저장된 원문. 화면 자료에는 차례와 번호만 적고 원문은 남기지 않는다."""
    from firm_aftermath_refresh import _get
    raw_of: dict[str, str] = {}
    first = {doc["findings"][0]["finding_id"]: doc["document_id"] for doc in docs}
    ids = sorted(first)
    for i in range(0, len(ids), 80):
        for r in _get(http, base, key, "findings", {"select": "finding_id,raw_signal_id", "order": "finding_id.asc",
                                                    "finding_id": f"in.({','.join(ids[i:i + 80])})"}):
            raw_of[r["raw_signal_id"]] = first[r["finding_id"]]
    out: dict[str, dict[str, Any]] = {}
    want = sorted(raw_of)
    for i in range(0, len(want), 20):
        for r in _get(http, base, key, "raw_signals", {"select": "*", "order": "raw_signal_id.asc",
                                                       "raw_signal_id": f"in.({','.join(want[i:i + 20])})"}):
            out[raw_of[r["raw_signal_id"]]] = r
    return out


def main(argv: "list[str] | None" = None, *, http: Any = None) -> int:
    """`build` 가 못 정한 문서를 저장된 원문으로 채운다. 종료 코드: 0 기록 또는 할 일 없음 · 3 읽기 실패(파일 그대로)."""
    from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="새 문서의 지적 차례를 저장된 원문으로 채운다")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--docs", type=Path, default=DOCS_FILE)
    ap.add_argument("--out", type=Path, default=ORDER_FILE)
    a = ap.parse_args(argv)
    data = json.loads(a.docs.read_text(encoding="utf-8"))
    orders = load(a.out)
    todo = [d for d in data["documents"] if missing(d, orders)]
    if not todo:
        print("차례를 채울 새 문서 없음")
        return 0
    creds = resolve_supabase_service_credentials(a)
    if creds is None:
        print(f"SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 없어 문서 {len(todo)}건을 채우지 못했습니다.", file=sys.stderr)
        return 3
    if http is None:
        import requests as http
    try:
        done = fill(todo, orders, _fetch_signals(todo, normalize_supabase_url(creds[0]) or "", creds[1], http))
    except Exception as exc:  # noqa: BLE001 — 어떤 실패든 파일을 건드리지 않고 끝낸다
        print(f"읽기 실패(지난 파일 그대로): {type(exc).__name__}", file=sys.stderr)     # 원문이 섞일 수 있어 내용은 찍지 않는다
        return 3
    write(a.out, orders, data["measured_on"])
    unknown = sum(v[0] is None for d in done for v in orders[d].values())
    print(f"원문으로 차례를 채운 문서 {len(done)}/{len(todo)}건 · 자리를 못 찾은 지적 {unknown}건")
    return 0


if __name__ == "__main__":
    sys.exit(main())
