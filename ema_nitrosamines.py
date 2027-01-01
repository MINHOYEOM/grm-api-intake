#!/usr/bin/env python3
"""EMA 니트로사민 허용량 표(Appendix 1)를 받아 회원 시그널 표(239)에 넣는다. 매주 grm-ema-nitrosamines.yml 이 부른다.

표 전체를 읽고, 239 의 함수가 바뀐 줄만 쓴다. 한 칸이라도 뜻을 모르면(시트·머리글·날짜·허용량) 넣지 않고 멈춘다 —
앞 자료와 앞 확인 시각이 그대로 남고, 화면은 9일이 지나면 '확인하지 못함'으로 적는다.
허용량과 비고는 EMA 글 그대로 둔다. 계산하거나 국내 기준으로 옮기지 않는다. 출처 표기는 239 의 refs 가 붙인다.

성분 잇기: 여기서는 EMA 의 Source 를 견줄 이름으로 바꾸기만 하고, 허가 자료와 견주는 일은 239 의 ema_ingr_same 이 한다.
기본은 읽기만. --apply 일 때만 쓴다. 종료: 0 정상 · 1 표를 끝까지 읽지 못했거나 넣지 못했다 · 2 설정이 없다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError

import requests

from collect_deficiency_examples import read_xlsx
from ema_document import get_with_retry

URL = "https://www.ema.europa.eu/en/documents/other/appendix-1-acceptable-intakes-established-n-nitrosamines_en.xlsx"
HEAD = ("Structure", "Name", "IUPAC name", "SMILES", "CAS RN", "Synonym/ Acronym", "Source")
SHEETS = {
    "N-nitrosamines": ("nitrosamine", HEAD + ("CPCA Category", "AI (ng/day)", "Note", "Publication date"), {"category": "H", "intake": "I", "note": "J", "day": "K"}),
    "Other N-nitroso-structures": ("other", HEAD + ("AI (ng/day)", "Note", "Publication date"), {"intake": "H", "note": "I", "day": "J"}),
}
# EMA 표기 → 허가 자료의 영문 표기. 같은 성분인 것을 눈으로 확인한 것만 적는다.
ALIAS = {"adrenaline": "epinephrine", "chlorphenamine": "chlorpheniramine", "torasemide": "torsemide", "cyanocobalamine": "cyanocobalamin",
         "propafenon": "propafenone", "d-biotin": "biotin", "nortryptyline": "nortriptyline", "ulipristal acetate": "ulipristal",
         "phenoxybenzamine hcl": "phenoxybenzamine"}
# 잇지 않는다: 염으로 쓰인 것까지 걸리거나, 상품명·색소·중간체라 허가 주성분 이름이 아니다.
HOLD = {"meglumine", "benzathine", "melipramin", "brilliant blue fcf", "piperidine", "azacyclonol", "tryptophol", "arpraziquantel", "troriluzole"}
# 2026-12-30 에 정상 허가 제품이 없다고 확인한 이름. 나중에 허가되면 저절로 이어진다. 여기 없는데 제품도 없으면 이슈로 간다.
ABSENT = set("""acebutolol|benazepril|berotralstat|bilastine|brensocatib|bumetanide|celiprolol|chloropyramine|citalopram|cytisine|dalbavancin|daridorexant
dimetindene|eletriptan|ivacaftor|landiolol|maprotiline|masitinib|metamizole|mianserin|mirdametinib|mitapivat|moxonidine|nalmefene|nirogacestat|omecamtiv mecarbil
opipramol|phenoxybenzamine|quinapril|ranolazine|reboxetine|relebactam|rizatriptan|rotigotine|tetracaine|trandolapril|tripelennamine|urapidil|vanzacaftor"""
             .replace("\n", "|").split("|"))


class ReadFail(Exception):
    pass


def text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("\u200b", "")).strip()


def serial(value: str) -> dt.date | None:
    """엑셀 날짜 숫자. EMA 표는 2020년부터 있다."""
    if not re.fullmatch(r"\d{5}", value):
        return None
    day = dt.date(1899, 12, 30) + dt.timedelta(days=int(value))
    return day if dt.date(2019, 1, 1) <= day <= dt.date(2100, 1, 1) else None


def when(value: str) -> tuple[dt.date, str]:
    """날짜 칸 → (날짜, listed 올림 · updated 허용량을 고침 · note 비고만 고침 · other 모르는 말)."""
    if day := serial(value):
        return day, "listed"
    m = re.fullmatch(r"(\d{1,2} [A-Z][a-z]+ 20\d\d)\s*(?:\((.+)\))?", value)
    try:
        day = dt.datetime.strptime(m.group(1), "%d %B %Y").date()  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        raise ReadFail(f"날짜를 읽지 못한다: {value[:40]}") from None
    tail = (m.group(2) or "").lower()  # type: ignore[union-attr]
    if tail in ("", "new"):
        return day, "listed"
    if re.search(r"update", tail):
        return day, "updated" if re.search(r"\bais?\b|intake|limit", tail) else "note" if re.search(r"\bnotes?\b", tail) else "other"
    return day, "other"


def names(source: str) -> list[str]:
    """Source → 견줄 성분 이름. 'Ritonavir/ Cobicistat' 처럼 둘이면 둘 다."""
    out = [ALIAS.get(x, x) for x in (text(p).lower() for p in re.split(r"[/,;]", source)) if x and x not in HOLD]
    return sorted(set(out))


def parse(data: bytes) -> tuple[list[dict[str, Any]], dict[str, str]]:
    try:
        sheets = dict(read_xlsx(data))
    except (zipfile.BadZipFile, KeyError, ParseError, IndexError, ValueError, AttributeError, TypeError) as e:
        raise ReadFail(f"엑셀을 열지 못한다({type(e).__name__})") from None
    if set(sheets) != set(SHEETS):
        raise ReadFail("시트 이름이 달라졌다: " + ", ".join(sorted(sheets))[:120])
    rows: list[dict[str, Any]] = []
    docs = set()
    for title, (sheet, head, cols) in SHEETS.items():
        got = sheets[title]
        at = next((n for n, r in got if text(r.get("B")) == "Name"), 0)
        if not at or tuple(text(dict(got)[at].get(chr(65 + i))) for i in range(len(head))) != head or len(dict(got)[at]) != len(head):
            raise ReadFail(f"{title}: 머리글이 달라졌다")
        above = [text(r.get("A")) for n, r in got if n < at]
        ref = [x for x in above if re.fullmatch(r"EMA/[\w/]+/20\d\d/? ?Rev\. ?\d+", x)]
        day = [d for d in map(serial, above) if d]
        if len(ref) != 1 or len(day) != 1:
            raise ReadFail(f"{title}: 문서 번호나 날짜가 없다")
        docs.add((ref[0], day[0].isoformat()))
        for n, r in got:
            if n <= at:
                continue
            impurity, source = text(r.get("B")), text(r.get("G"))
            intake, note = text(r.get(cols["intake"])), text(r.get(cols["note"]))
            if not impurity:
                raise ReadFail(f"{title} {n}행: 이름이 없다")
            if intake in ("-", "NA"):
                intake = ""
            if not re.fullmatch(r"\d+(\.\d+)?|NMI|", intake) or not intake and not note:
                raise ReadFail(f"{title} {n}행: 허용량을 읽지 못한다: {intake[:40]}")
            on, change = when(text(r.get(cols["day"])))
            keys = names(source)
            rows.append({"sheet": sheet, "impurity": impurity, "source": source, "names": keys,
                         "known": not keys or all(k in ABSENT for k in keys), "intake": intake, "category": text(r.get(cols.get("category", ""))),
                         "cas": text(r.get("E")), "note": note, "listed_on": on.isoformat(), "change": change, "listed_raw": text(r.get(cols["day"]))})
    if len(docs) != 1:
        raise ReadFail("두 시트의 문서 번호가 다르다")
    keys_ = [(r["sheet"], r["impurity"]) for r in rows]
    if len(set(keys_)) != len(keys_):
        raise ReadFail("같은 불순물이 두 번 있다")
    if len(rows) < 200:
        raise ReadFail(f"줄이 {len(rows)}개뿐이다")
    ref, day_ = docs.pop()
    return rows, {"ref": ref, "date": day_, "url": URL}


def fetch() -> bytes:
    try:
        r = get_with_retry(URL, accept="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,*/*;q=0.8")
    except requests.RequestException as e:
        raise ReadFail(f"EMA 연결 실패({type(e).__name__})") from None
    if r.status_code != 200:
        raise ReadFail(f"EMA HTTP {r.status_code}")      # 막혀도 돌아가지 않는다
    return r.content


def rpc(url: str, key: str, fn: str, body: dict[str, Any], http: Any = requests) -> Any:
    r = http.post(f"{url.rstrip('/')}/rest/v1/rpc/{fn}", json=body, timeout=120,
                  headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    if r.status_code >= 300:
        raise ReadFail(f"{fn} HTTP {r.status_code}" + (" (239 가 아직 없다)" if r.status_code == 404 else ""))
    return r.json()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="표에 넣고 확인 시각을 적는다(기본은 읽기만)")
    ap.add_argument("--file", help="받아 둔 엑셀 파일로 읽는다(시험용). --apply 와 함께 쓰지 못한다")
    a = ap.parse_args(argv)
    if a.file and a.apply:
        ap.error("--file 은 읽기만 한다")
    url, key = os.environ.get("SUPABASE_URL", "").strip(), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if a.apply and not (url and key):
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 가 없다", file=sys.stderr)
        return 2
    try:
        rows, doc = parse(Path(a.file).read_bytes() if a.file else fetch())
        out: dict[str, Any] = {"doc": doc, "rows": len(rows), "with_names": sum(bool(r["names"]) for r in rows),
                               "changes": {k: sum(r["change"] == k for r in rows) for k in ("listed", "updated", "note", "other")}}
        if a.apply:
            out["saved"] = rpc(url, key, "ema_nitrosamine_replace", {"p_rows": rows, "p_doc": doc})
            out["report"] = rpc(url, key, "ema_nitrosamine_report", {})
    except (ReadFail, requests.RequestException) as e:
        print(f"멈춤, 앞 자료를 그대로 둔다: {e if isinstance(e, ReadFail) else type(e).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
