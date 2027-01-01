"""한 회사의 정상 품목 가운데 주성분이 맞는 것의 허가 효능·효과에서, 찾는 말이 든 줄을 꺼낸다. 저장·DB 쓰기 없음.

- 손으로만 돌린다: grm-mfds-permit-sync.yml 의 mode=efficacy (entp_name, ingredient, find).
- 규정이 '비만치료용 ○○ 함유제제'처럼 쓰임새로 제품을 가리킬 때, 허가받은 효능·효과로 품목을 가르려고 쓴다.
- 품목코드(--seqs)로 부르면 그 품목만 하나씩 읽어 효능·효과와 용법·용량을 통째로 적는다. 규정이 1회 용량이나 나이로 제품을 가를 때 쓴다.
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


def by_seq(seqs: list[str], find: list[str], key: str, *, fetch=permit.fetch_page, sleep=time.sleep, delay: float = 2) -> dict[str, Any]:
    """품목코드마다 한 번 묻는다. 답이 바로 그 품목 한 줄이 아니면 읽지 못한 것으로 둔다."""
    out: dict[str, Any] = {"seqs": seqs, "failed": "", "items": {}}
    bad = []
    for n, seq in enumerate(seqs):
        if n:
            sleep(delay)
        try:
            items = fetch(key, 1, extra={"item_seq": seq})[0]
        except permit.PermitApiError as e:
            out["failed"] = f"{seq}: {str(e)[:120]}"      # 막혔을 수 있다. 나머지를 이어 묻지 않는다
            return out
        if [str(it.get("ITEM_SEQ")) for it in items] != [seq]:
            bad.append(seq)
            continue
        it, ud = items[0], plain(items[0].get("UD_DOC_DATA")).split("\n")
        ud = [x for x in ud if x]
        got = read(it, find)
        got["found_dosage"] = {w: [x[:300] for x in ud if w in x] for w in find}
        out["items"][seq] = {**got, "state": str(it.get("CANCEL_NAME") or "").strip(), "firm": it.get("ENTP_NAME"),
                             "efficacy": [x for x in plain(it.get("EE_DOC_DATA")).split("\n") if x], "dosage": ud}
    if bad:
        out["failed"] = "그 품목 한 줄로 오지 않았다: " + ", ".join(bad)
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seqs", default="", help="품목코드(쉼표로 여럿, 30개까지). 있으면 업체명·주성분은 쓰지 않는다")
    ap.add_argument("--entp-name", default="")
    ap.add_argument("--ingredient", default="", help="주성분 이름(쉼표로 여럿)")
    ap.add_argument("--find", default="", help="효능·효과(품목코드로 부르면 용법·용량도)에서 찾을 말(쉼표로 여럿)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
    seqs = list(dict.fromkeys(words(a.seqs)))
    if not key or (len(seqs) > 30 or any(not re.fullmatch(r"\d{6,12}", s) for s in seqs) if seqs
                   else not a.entp_name.strip() or not words(a.ingredient) or not words(a.find)):
        print("DATA_GO_KR_SERVICE_KEY 와, 품목코드(숫자, 30개까지) 또는 업체명·주성분·찾을 말이 있어야 한다", file=sys.stderr)
        return 2
    res = by_seq(seqs, words(a.find), key) if seqs else run(a.entp_name.strip(), words(a.ingredient), words(a.find), key)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    items = res["items"].values()
    ok = bool(items) and not res["failed"]
    print(json.dumps({"mode": "efficacy", "ok": ok, "received": len(items), "buckets": {
        "효능·효과가 빈 품목": sum(not x["lines"] for x in items), **({"용법·용량이 빈 품목": sum(not x["dosage"] for x in items)} if seqs else {}), **{w: sum(bool(x["found"][w]) for x in items) for w in words(a.find)}}}, ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
