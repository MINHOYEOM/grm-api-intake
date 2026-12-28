"""지적을 원문 차례로 놓고, 원문 번호를 아는 지적에만 그 번호를 붙인다(2026-12-29).

종전 문서 화면은 지적 고유 id(해시) 순서로 1·2·3 을 매겨 원문 483 의 'Observation 3' 과 우리 3번이 달랐다.

차례 자료 `data/finding_order.json` 은 findings_docs_refresh.py 가 매일 다시 쓴다. DB 에 차례 칸은 없지만 finding_id 가
(raw_signal_id, 순번, 문장)의 해시라 순번을 1부터 넣어 보면 되찾을 수 있다(`solve`). 나중에 문장을 고친 지적은 되찾지
못하므로 지난 파일의 값을 이어 쓰고(`build`), 그래도 없는 것은 사람이 확인한 `data/finding_order_fixed.json` 이 채운다.

  {"documents": {문서 id: {finding_id: [자리, 원문 번호 또는 null]}}}

순번이 원문 번호인 자료는 FDA 483(관찰 번호)과 캐나다 실사(no) 둘뿐이다. 식약처 표와 경고서한의 순번은 자리일 뿐이라
차례에만 쓴다. 한 문서에 같은 번호가 둘 이상이면 어느 것이 그 번호인지 알 수 없어 번호를 비운다.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import grm_findings as gf  # noqa: E402

ORDER_FILE = ROOT / "web" / "data" / "finding_order.json"
FIXED_FILE = ROOT / "web" / "data" / "finding_order_fixed.json"
SCHEMA_VERSION = "grm-finding-order/v1"
NUMBERED_SOURCES = frozenset({"FDA 483", "Health Canada Inspection"})
MAX_ORDINAL = 120

Order = dict[str, dict[str, list[Any]]]


def solve(finding_id: str, raw_signal_id: str, text: str, limit: int = MAX_ORDINAL) -> "int | None":
    """finding_id 를 만들 때 쓴 순번. 문장이 그 뒤 바뀌었으면 None."""
    for n in range(1, limit + 1):
        if gf.finding_from_raw_signal({"raw_signal_id": raw_signal_id}, finding_text=text, ordinal=n,
                                      category_code="-")["finding_id"] == finding_id:
            return n
    return None


def build(docs: list[dict[str, Any]], raw_ids: dict[str, str], previous: "Order | None" = None) -> Order:
    """문서마다 {finding_id: [자리, 번호]}. 되찾지 못한 지적은 지난 값, 그것도 없으면 싣지 않는다."""
    out: Order = {}
    for doc in docs:
        old = (previous or {}).get(doc["document_id"]) or {}
        numbered = doc.get("source") in NUMBERED_SOURCES
        rows: dict[str, list[Any]] = {}
        for f in doc["findings"]:
            fid = f["finding_id"]
            if fid in old:                       # 고유 id 가 같으면 순번도 같다
                rows[fid] = [old[fid][0], None]
                continue
            text = (f.get("text_orig") or f["text_ko"]).strip()
            n = solve(fid, raw_ids[fid], text) if raw_ids.get(fid) else None
            if n:
                rows[fid] = [n, None]
        # 번호가 없는 자료는 일부만 알면 나머지를 어디에 놓을지 알 수 없다 — 전부 알 때만 차례를 바꾼다.
        if not rows or (not numbered and len(rows) < len(doc["findings"])):
            continue
        if numbered:
            seen = Counter(p for p, _ in rows.values())
            rows = {k: [p, p if seen[p] == 1 else None] for k, (p, _) in rows.items()}
        out[doc["document_id"]] = dict(sorted(rows.items(), key=lambda kv: (kv[1][0], kv[0])))
    return out


def load(path: Path = ORDER_FILE) -> Order:
    if not path.is_file():
        return {}
    obj = json.loads(path.read_text(encoding="utf-8"))
    if obj.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"{path.name} 스키마 불일치: {obj.get('schema_version')!r}")
    return obj["documents"]


def write(path: Path, orders: Order, measured_on: str) -> int:
    head = json.dumps({"schema_version": SCHEMA_VERSION, "measured_on": measured_on})[:-1]
    lines = [json.dumps(k) + ": " + json.dumps(v, separators=(",", ":")) for k, v in sorted(orders.items())]
    path.write_text(head + ', "documents": {\n' + ",\n".join(lines) + "\n}}\n", encoding="utf-8", newline="\n")
    return sum(map(len, orders.values()))


def attach(docs_data: "dict[str, Any] | None", orders: "Order | None" = None, fixed: "Order | None" = None) -> None:
    """문서에 `finding_order` 를 붙인다. findings 자체의 순서는 그대로 둔다 — GRM 요지의 해시가 그 순서에 기댄다."""
    orders = load() if orders is None else orders
    fixed = load(FIXED_FILE) if fixed is None else fixed
    for doc in (docs_data or {}).get("documents") or []:
        got = {**orders.get(doc["document_id"], {}), **fixed.get(doc["document_id"], {})}
        if got:
            doc["finding_order"] = got


def in_order(doc: dict[str, Any], findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """원문 차례. 자리를 모르는 지적은 뒤에, 있던 순서대로."""
    order = doc.get("finding_order")
    if not order:
        return findings
    return sorted(findings, key=lambda f: order.get(f.get("finding_id"), [float("inf")])[0])


def numbers(doc: dict[str, Any]) -> dict[str, int]:
    """화면에 붙일 원문 번호 — 아는 지적만."""
    return {k: n for k, (_, n) in (doc.get("finding_order") or {}).items() if n}
