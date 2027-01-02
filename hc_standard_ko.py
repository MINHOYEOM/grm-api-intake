#!/usr/bin/env python3
"""캐나다 실사(Health Canada Inspection) 국문 표준표 — 같은 영문 문장은 같은 국문.

캐나다 지적 글은 정해진 문장 몇백 개를 이어 붙인 것이다. 2027-01-02 실측: 공개 9,581글의 국문이 3,760가지였는데
낱문장은 327개뿐이었다. 그래서 문장 단위 표(translations/standard/hc_inspection_ko.json)를 두고,

- 일일 선택기(findings_translate_pick.py)가 쓴다: 문장이 모두 표에 있는 글은 국문을 미리 채우고(번역하지 않음),
  일부만 있으면 그 문장의 국문을 `standard_sentences` 로 함께 넘긴다.
- 적용된 뒤 새 문장을 표에 더한다: `python3 hc_standard_ko.py --learn <적용된 묶음.json> …`
  (라이브에 반영된 국문을 읽는다. 이미 있는 문장의 국문은 바꾸지 않는다.)

표준 라이브러리와 findings_translate 의 읽기 도구만 쓴다. DB 에 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SOURCE = "Health Canada Inspection"
TABLE_PATH = Path(__file__).resolve().parent / "translations" / "standard" / "hc_inspection_ko.json"
HINT_KEY = "standard_sentences"

_EN_SPLIT = re.compile(r"(?<=[a-z)\]][.!?])\s+(?=[A-Z(\"])")
_KO_SPLIT = re.compile(r"(?<=[가-힣)\]]\.)\s+(?=\S)")


def split_en(text: str) -> list[str]:
    return [s.strip() for s in _EN_SPLIT.split((text or "").strip()) if s.strip()]


def split_ko(text: str) -> list[str]:
    return [s.strip() for s in _KO_SPLIT.split((text or "").strip()) if s.strip()]


def load(path: str | Path = TABLE_PATH) -> dict[str, str]:
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8"))["sentences"] if p.is_file() else {}


def compose(en: str, table: dict[str, str]) -> str | None:
    """모든 문장이 표에 있으면 이어 붙인 국문, 아니면 None."""
    parts = split_en(en)
    if not parts or any(s not in table for s in parts):
        return None
    return " ".join(table[s] for s in parts)


def prefill(items: list[dict[str, Any]], table: dict[str, str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(국문을 표로 채운 캐나다 글, 나머지). 나머지 캐나다 글에는 표에 있는 문장의 국문을 함께 싣는다."""
    done: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    for item in items:
        if item.get("source") != SOURCE or item.get("kind"):
            rest.append(item)
            continue
        ko = compose(item.get("finding_text") or "", table)
        if ko:
            done.append({**item, "finding_text_ko": ko, "translation_method": "llm_assisted"})
            continue
        known = {s: table[s] for s in split_en(item.get("finding_text") or "") if s in table}
        rest.append({**item, HINT_KEY: known} if known else item)
    return done, rest


def add(table: dict[str, str], en: str, ko: str) -> int:
    """영문·국문의 문장 수가 같을 때만 새 문장을 더한다. 이미 있는 문장은 두고, 더한 수를 돌려준다."""
    es, ks = split_en(en), split_ko(ko)
    if not es or len(es) != len(ks):
        return 0
    added = 0
    for e, k in zip(es, ks):
        if e not in table:
            table[e] = k
            added += 1
    return added


def save(table: dict[str, str], path: str | Path = TABLE_PATH) -> None:
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["sentences"] = table
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8",
                 newline="\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--learn", nargs="+", required=True, metavar="BATCH_JSON", help="반영이 끝난 outbox 묶음")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    import findings_translate as ft

    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_ANON_KEY")
    if not url or not key:
        print("hc_standard_ko: SUPABASE_URL·SUPABASE_ANON_KEY 가 필요합니다", file=sys.stderr)
        return 2
    ids = list(dict.fromkeys(
        i["finding_id"] for f in args.learn for i in json.loads(Path(f).read_text(encoding="utf-8"))))
    table, added = load(), 0
    for start in range(0, len(ids), 50):
        _status, rows, _headers, err = ft._supabase_get(url.rstrip("/"), key, "findings", params={
            "select": "finding_text,finding_text_ko", "source": f"eq.{SOURCE}",
            "finding_id": "in.(" + ",".join(ids[start:start + 50]) + ")"})
        if err:
            print(f"hc_standard_ko: 읽기 실패({err}) — 표를 고치지 않았습니다", file=sys.stderr)
            return 2
        for r in rows or []:
            if r.get("finding_text_ko"):
                added += add(table, r["finding_text"], r["finding_text_ko"])
    if added:
        save(table)
    print(json.dumps({"checked_ids": len(ids), "added_sentences": added, "table_size": len(table)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
