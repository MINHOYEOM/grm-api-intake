#!/usr/bin/env python3
"""회신 칸이 볼 경고서한 본문을 공개 지적(findings)에서 직접 읽는다(anon 키, 읽기만).

    python reply_letters.py --brief 발행본.json [--after firm_aftermath.json] --out reply_letters.json
    python reply_letters.py --cases --out 파일      # 조항이 붙은 공개 서한 전부(새 사례 찾기: reply_candidates.py --new --letters 파일)

`web/data/findings_docs.json` 은 문서 페이지용이라 지적 3건 미만 서한이 없다. 최근 서한은 본문이 한두 덩어리로
저장돼 대부분 여기에 걸리므로, 회신 칸은 이번 호의 서한만 DB 에서 따로 읽는다.
  · 경고서한 카드: 카드의 공식 주소와 문서 번호
  · 483 카드: 같은 실사로 이어진 경고서한의 주소(firm_aftermath.json)
DB 를 못 읽거나(세 번 시도), 일부만 받았거나, 옮길 서한이 있는데 한 통도 없으면 파일을 쓰지 않고 실패한다(exit 1).
찾지 못한 주소는 `missing` 에 남긴다. 공개되지 않은 지적(번역 전·범위 밖)은 RLS 가 막아 '못 찾음'으로 남는다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests

from grm_cli import normalize_supabase_url, parse_content_range

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))
import firm_aftermath  # noqa: E402

FIELDS = "finding_id,document_id,firm_name,source,evidence_url,finding_text,cfr_refs"
SOURCE = "FDA Warning Letter"
TRIES = 3


def wanted(brief: dict[str, Any], after: dict[str, Any]) -> dict[str, str]:
    """{공식 주소: 문서 번호(경고서한 카드만)}."""
    out: dict[str, str] = {}
    for c in brief.get("cards") or []:
        if c.get("card_weight") == "row":
            continue
        if c.get("card_type") == "Warning Letter":
            url = str((c.get("sources") or {}).get("official_url") or "").strip()
            if url:
                out[url] = str(c["id"])
        elif "483" in str(c.get("card_type")):
            for w in ((after.get("cards") or {}).get(c["id"]) or {}).get("letters") or []:
                out.setdefault(str(w["url"]).strip(), "")
    return out


def _in(values: list[str]) -> str:
    return "in.(" + ",".join('"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"' for v in values) + ")"


def _get(base: str, key: str, where: dict[str, str]) -> list[dict[str, Any]]:
    """세 번까지 읽는다. 서버가 센 행 수보다 적게 받으면 실패로 본다."""
    for i in range(TRIES):
        try:
            r = requests.get(f"{base}/rest/v1/findings", timeout=60,
                             headers={"apikey": key, "Authorization": f"Bearer {key}", "Prefer": "count=exact"},
                             params={"select": FIELDS, "source": f"eq.{SOURCE}", "order": "finding_id", **where})
            r.raise_for_status()
            rows = r.json()
            if not isinstance(rows, list):
                raise ValueError("지적 응답의 꼴이 다름")
            total = parse_content_range(r.headers.get("Content-Range", ""))
            if total is None or len(rows) != min(total, int(where.get("limit", total))):
                raise ValueError(f"일부만 받음: {len(rows)}행 / 전체 {total}행")
            return rows
        except (requests.RequestException, ValueError):
            if i == TRIES - 1:
                raise
            time.sleep(3 * (i + 1))
    return []


def collect(want: dict[str, str], get: Any) -> dict[str, Any]:
    """`get(칸 이름, 값들)` 으로 읽어 서한별로 묶는다."""
    urls = sorted({v for u in want for v in (u.rstrip("/"), u.rstrip("/") + "/")})
    ids = sorted({d for d in want.values() if d})
    rows = {r["finding_id"]: r for r in [*(get("evidence_url", urls) if urls else []),
                                         *(get("document_id", ids) if ids else [])]}
    docs = group(rows.values())
    have = {firm_aftermath.tail(d["evidence_url"]) for d in docs}
    return {"documents": docs, "missing": sorted(u for u in want if firm_aftermath.tail(u) not in have)}


def every_case(get: Any, page: int = 500) -> dict[str, Any]:
    """조항이 붙은 공개 서한 전부. `get(마지막 지적 번호, 개수)` 를 빈 쪽이 나올 때까지 부른다."""
    rows: list[dict[str, Any]] = []
    while got := get(rows[-1]["finding_id"] if rows else "", page):
        rows += got
    return {"documents": group(rows), "missing": []}


def group(rows: Any) -> list[dict[str, Any]]:
    docs: dict[str, dict[str, Any]] = {}
    for r in sorted(rows, key=lambda x: x["finding_id"]):
        if not str(r.get("finding_text") or "").strip():
            continue
        d = docs.setdefault(r["document_id"], {
            "document_id": r["document_id"], "slug": r["document_id"], "source": r["source"],
            "firm_name": r.get("firm_name") or "", "evidence_url": r.get("evidence_url") or "", "findings": []})
        d["findings"].append({"finding_id": r["finding_id"], "text_orig": r["finding_text"],
                              "cfr_refs": [str(x) for x in r.get("cfr_refs") or []]})
    return [docs[k] for k in sorted(docs)]


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="회신 칸이 볼 경고서한 본문")
    ap.add_argument("--brief", type=Path)
    ap.add_argument("--cases", action="store_true")
    ap.add_argument("--after", type=Path, default=firm_aftermath.DATA_FILE)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    base, key = normalize_supabase_url(os.environ.get("SUPABASE_URL", "")), os.environ.get("SUPABASE_ANON_KEY", "")
    if not base or not key:
        print("SUPABASE_URL · SUPABASE_ANON_KEY 가 필요합니다", file=sys.stderr)
        return 1
    if a.cases:
        out = every_case(lambda last, n: _get(base, key, {"cfr_refs": "neq.[]", "finding_id": f"gt.{last}", "limit": str(n)}))
        a.out.write_text(json.dumps(out, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"조항이 붙은 경고서한 {len(out['documents'])}통")
        return 0
    if not a.brief:
        ap.error("--brief 나 --cases 가 필요합니다")
    after = json.loads(a.after.read_text(encoding="utf-8")) if a.after.is_file() else {}
    want = wanted(json.loads(a.brief.read_text(encoding="utf-8")), after)
    try:
        out = collect(want, lambda column, values: _get(base, key, {column: _in(values)}))
    except (requests.RequestException, ValueError) as ex:
        print(f"실패: DB 에서 {TRIES}번 읽지 못함 — {type(ex).__name__}: {ex}", file=sys.stderr)
        return 1
    if want and not out["documents"]:
        print(f"실패: 옮길 경고서한 {len(want)}통 가운데 한 통도 찾지 못함 — 자료를 쓰지 않는다", file=sys.stderr)
        return 1
    a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"경고서한 {len(want)}통 가운데 본문 {len(want) - len(out['missing'])}통 · 못 찾음 {len(out['missing'])}통")
    for u in out["missing"]:
        print(f"- 못 찾음 {u}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
