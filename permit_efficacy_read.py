"""한 회사의 정상 품목 가운데 주성분이 맞는 것의 허가 효능·효과에서, 찾는 말이 든 줄을 꺼낸다. 저장·DB 쓰기 없음.

- 손으로만 돌린다: grm-mfds-permit-sync.yml 의 mode=efficacy (entp_name, ingredient, find).
- 규정이 '비만치료용 ○○ 함유제제'처럼 쓰임새로 제품을 가리킬 때, 허가받은 효능·효과로 품목을 가르려고 쓴다.
- 판정은 하지 않는다. 결과를 사람이 읽고 product_change_reviews.json 의 link 에 적은 품목만 회원에게 나간다.
- 로그에는 수만 찍고, 줄은 --out 파일에만 적는다. exit 2 = 끝까지 읽지 못했거나 맞는 품목이 없음.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import mfds_permit_sync as permit
from otc_standard_check import plain

words = lambda s: [w.strip() for w in s.split(",") if w.strip()]  # noqa: E731


def main_names(raw: Any) -> set[str]:
    """'[M283794]터제파타이드|…' → 이름. 이름 전체가 같을 때만 같은 성분이다."""
    return {re.sub(r"^\[[^\]]*\]", "", x.strip()).strip() for x in str(raw or "").split("|")} - {""}


def read(item: dict[str, Any], find: list[str]) -> dict[str, Any]:
    lines = plain(item.get("EE_DOC_DATA")).split("\n")
    lines = [x for x in lines if x]
    return {"name": item.get("ITEM_NAME"), "main": sorted(main_names(item.get("MAIN_ITEM_INGR"))), "lines": len(lines), "head": [x[:60] for x in lines[:3]],
            "found": {w: [x[:300] for x in lines if w in x] for w in find}}


def run(firm: str, ingredient: list[str], find: list[str], key: str, *, fetch=permit.fetch_all, get_json=None, sleep=time.sleep, delay: float = 2) -> dict[str, Any]:
    out: dict[str, Any] = {"firm": firm, "ingredient": ingredient, "failed": "", "items": {}}

    def page(_no: int, items: list[dict[str, Any]], _total: int) -> None:
        for it in items:
            if str(it.get("CANCEL_NAME") or "").strip() == "정상" and main_names(it.get("MAIN_ITEM_INGR")) & set(ingredient):
                out["items"][str(it.get("ITEM_SEQ"))] = read(it, find)
    try:
        got = fetch(key, extra={"entp_name": firm}, start_page=1, max_pages=20, on_page=page, sleep=sleep, delay=delay, get_json=get_json or permit.http_get_json)
        if not got["complete"]:
            out["failed"] = "끝까지 읽지 못했다"
    except (permit.PermitApiError, permit.SyncIncomplete) as e:
        out["failed"] = str(e)[:120]
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--entp-name", required=True)
    ap.add_argument("--ingredient", required=True, help="주성분 이름(쉼표로 여럿)")
    ap.add_argument("--find", required=True, help="효능·효과에서 찾을 말(쉼표로 여럿)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
    if not key or not a.entp_name.strip() or not words(a.ingredient) or not words(a.find):
        print("DATA_GO_KR_SERVICE_KEY, 업체명, 주성분, 찾을 말이 모두 있어야 한다", file=sys.stderr)
        return 2
    res = run(a.entp_name.strip(), words(a.ingredient), words(a.find), key)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    items = res["items"].values()
    ok = bool(items) and not res["failed"]
    print(json.dumps({"mode": "efficacy", "ok": ok, "received": len(items), "buckets": {
        "효능·효과가 빈 품목": sum(not x["lines"] for x in items), **{w: sum(bool(x["found"][w]) for x in items) for w in words(a.find)}}}, ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
