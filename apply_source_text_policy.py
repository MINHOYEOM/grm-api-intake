#!/usr/bin/env python3
"""커밋된 화면 자료에서 MHRA 성명서 원문 문장·번역을 걷고 우리 요약으로 바꾼다. [2026-12-29]

정책: source_text_policy.py. 대상 파일
  · web/data/findings_docs.json      — 문서 지적 글(국문 text_ko·영문 text_orig)
  · web/data/findings_facets(.en).json — 모음 페이지 사례 글
  · web/data/briefs/brief_web_*.json — MHRA 비준수 카드의 quotes·deterministic_detail 의 위반내용·조치·제한사항

  python apply_source_text_policy.py            # 점검만(걷을 것이 있으면 종료코드 1)
  python apply_source_text_policy.py --write    # 제자리 수정

운영 DB 는 건드리지 않는다. 파일 바이트는 기존 직렬화(들여쓰기·키 순서)를 그대로 따른다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import source_text_policy as pol

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "web" / "data"
DOCS = DATA / "findings_docs.json"
FACETS = (DATA / "findings_facets.json", DATA / "findings_facets_en.json")
BRIEF_DIR = DATA / "briefs"


def _dump(path: Path, obj: Any, like: str) -> None:
    """원본과 같은 모양(들여쓰기 칸 수·끝 줄바꿈)으로 쓴다 — 바뀐 곳만 diff 에 남는다."""
    second = like.split("\n", 2)[1] if "\n" in like else ""
    indent = len(second) - len(second.lstrip(" ")) or None
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=indent) + ("\n" if like.endswith("\n") else ""),
                    encoding="utf-8", newline="\n")


def fix_docs(obj: dict[str, Any]) -> tuple[int, dict[str, str]]:
    n = 0
    fid_doc: dict[str, str] = {}
    for d in obj.get("documents") or []:
        if not pol.is_withheld_source(d.get("source")):
            continue
        did = d.get("document_id", "")
        for f in d.get("findings") or []:
            fid_doc[f["finding_id"]] = did
            facts = {"issue_date": d.get("published_date", ""), "country": ""}
            ko, en = pol.public_text(did, "ko", **facts), pol.public_text(did, "en", **facts)
            if f.get("text_ko") != ko or f.get("text_orig") != en:
                f["text_ko"], f["text_orig"] = ko, en
                n += 1
    return n, fid_doc


def fix_facets(obj: dict[str, Any], fid_doc: dict[str, str]) -> int:
    n = 0

    def walk(o: Any) -> None:
        nonlocal n
        if isinstance(o, dict):
            if o.get("finding_id") in fid_doc and ("text_ko" in o or "text_orig" in o):
                did = fid_doc[o["finding_id"]]
                facts = {"issue_date": o.get("published_date", ""), "country": ""}
                ko, en = pol.public_text(did, "ko", **facts), pol.public_text(did, "en", **facts)
                if o.get("text_ko") != ko or ("text_orig" in o and o["text_orig"] != en):
                    o["text_ko"] = ko
                    if "text_orig" in o:
                        o["text_orig"] = en
                    n += 1
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return n


def fix_brief(obj: dict[str, Any]) -> int:
    brief = obj.get("brief") if isinstance(obj.get("brief"), dict) else obj
    return sum(pol.strip_withheld_card(c) for c in (brief.get("cards") or obj.get("cards") or []))


def main(argv: "list[str] | None" = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    todo = 0

    raw = DOCS.read_text(encoding="utf-8")
    docs = json.loads(raw)
    n, fid_doc = fix_docs(docs)
    todo += n
    print(f"findings_docs.json: 바꿀 지적 {n}건 (대상 {len(fid_doc)}건)")
    if n and args.write:
        _dump(DOCS, docs, raw)

    for fp in FACETS:
        raw = fp.read_text(encoding="utf-8")
        obj = json.loads(raw)
        n = fix_facets(obj, fid_doc)
        todo += n
        print(f"{fp.name}: 바꿀 사례 {n}건")
        if n and args.write:
            _dump(fp, obj, raw)

    for bp in sorted(BRIEF_DIR.glob("brief_web_*.json")):
        raw = bp.read_text(encoding="utf-8")
        if pol.NCR_DETAIL_TYPE not in raw:
            continue
        obj = json.loads(raw)
        n = fix_brief(obj)
        if n:
            todo += n
            print(f"{bp.name}: 걷을 칸 {n}개")
            if args.write:
                _dump(bp, obj, raw)
    print("끝" if args.write else ("걷을 것 없음" if not todo else f"걷을 것 {todo}곳 — --write 로 수정"))
    return 0 if (args.write or not todo) else 1


if __name__ == "__main__":
    sys.exit(main())
