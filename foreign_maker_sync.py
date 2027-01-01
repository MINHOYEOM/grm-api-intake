#!/usr/bin/env python3
"""미국 라벨에 제조소로 적힌 국내 회사 찾기 → 246 foreign_permit_maker·foreign_maker_site.

원천: DailyMed 처방약·OTC 라벨 묶음 전체(공개·무료). 달마다 한 번 모두 읽는다. 라벨 본문은 저장하지 않는다.
제조소로 보는 것:
  label_field  제조소 칸(establishment). 회사 번호(DUNS)와 하는 일이 제품(NDC)마다 적혀 있어 제품마다 따로 읽는다.
               한 라벨에 제품이 여럿이면 일부에만 적혀 있을 수 있으므로 라벨 전체로 넓히지 않는다.
               제품이 적히지 않은 칸은 라벨의 제품이 하나일 때만 그 제품의 것으로 본다.
  label_text   그 라벨에 제조소 칸이 하나도 없을 때만, 본문의 'Manufactured by: 회사 … Korea'.
               칸이 다른 회사를 적고 있으면 본문에 남은 이름은 쓰지 않는다(칸만 고치고 본문은 옛 글인 라벨이 있다).
라벨의 판: 묶음에는 같은 라벨(setId)의 옛 판과 현재 판이 함께 들어 있다. 판 번호가 가장 큰 것 하나만 쓴다.
  새 판에서 빠진 제조소는 저장된 줄에서도 빠진다.
국내 회사와 잇는 것: 번호를 사람이 확인한 것(foreign_maker_site 의 confirmed)과, 법인명이 허가 자료의 영문명과
  완전히 같은 것(auto, foreign_firm_link 와 같은 기준)뿐이다. 이름이 비슷한 것은 잇지 않는다.
  다만 이름이 완전히 같은 라벨에 적힌 회사 번호는, 표기가 조금 다른 다른 라벨에서도 같은 회사로 본다(번호가 같다).
한계: 제조소 칸에는 주소와 나라가 없고, 칸을 채우지 않은 라벨도 많다. 그래서 전부가 아니다. 화면에 전부처럼 적지 않는다.
묶음을 하나라도 다 읽지 못하면 아무것도 바꾸지 않고 exit 2.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from typing import Any, Iterable, Iterator

import foreign_firm_link as fl
from foreign_permit_sync import KST, UA, SourceIncomplete, Store, holder_key

PAGE = "https://dailymed.nlm.nih.gov/dailymed/spl-resources-all-drug-labels.cfm"
BUNDLE = re.compile(r'https://dailymed-data\.nlm\.nih\.gov/[^"\']*human_(?:rx|otc)[^"\']*\.zip')
V = "{urn:hl7-org:v3}"
HEAD = 5
ROLES = {"API MANUFACTURE": "api_manufacture", "MANUFACTURE": "manufacture", "ANALYSIS": "analysis", "PACK": "pack",
         "LABEL": "label", "REPACK": "repack", "RELABEL": "relabel", "STERILIZE": "sterilize"}
MADE_BY = re.compile(r"\b(?:Manufactured|Made)\s+(?:by|at)\s*:?\s*(.{3,200}?\bKorea)\b", re.I)
# 생물의약품 라벨: "Manufactured by: 허가 회사 … License No. 1234 at: 실제로 만드는 회사". at 뒤의 회사만 본다.
LICENSED_AT = re.compile(r"\bLicense\s+(?:No\.?|Number)\s*:?\s*\d+\s+at\s*:\s*", re.I)


def _s(v: Any) -> str:
    return re.sub(r"\s+", " ", v or "").strip()


def _org(o: ET.Element) -> tuple[str, str]:
    n, i = o.find(V + "name"), o.find(V + "id")
    return _s(n.text) if n is not None else "", (i.get("extension") or "") if i is not None else ""


def parse_label(raw: bytes) -> dict[str, Any]:
    root = ET.fromstring(raw)
    sid, eff, ver = root.find(V + "setId"), root.find(V + "effectiveTime"), root.find(V + "versionNumber")
    if sid is None or not sid.get("root") or ver is None or not (ver.get("value") or "").isdigit():
        raise ET.ParseError("라벨 번호나 판 번호가 없다")      # 어느 판인지 모르면 쓰지 않는다
    products: dict[str, dict[str, Any]] = {}
    for sub in root.iter(V + "subject"):
        outer = sub.find(V + "manufacturedProduct")
        if outer is None:
            continue
        inner = outer.find(V + "manufacturedProduct")
        inner = outer if inner is None else inner
        code, name = inner.find(V + "code"), inner.find(V + "name")
        if code is None or not code.get("code"):
            continue
        ap = outer.find(f".//{V}approval/{V}id")
        products[code.get("code")] = {"name": _s(name.text) if name is not None else "",
                                      "permit_no": (ap.get("extension") or None) if ap is not None else None}
    lab = root.find(f"{V}author/{V}assignedEntity/{V}representedOrganization")
    sites, n_sites = [], 0
    for reg in lab.findall(f"{V}assignedEntity/{V}assignedOrganization") if lab is not None else []:
        for ae in reg.findall(V + "assignedEntity"):
            o = ae.find(V + "assignedOrganization")
            if o is None:
                continue
            name, duns = _org(o)
            for ad in ae.findall(f"{V}performance/{V}actDefinition"):
                n_sites += 1
                c = ad.find(V + "code")
                op = _s(c.get("displayName") if c is not None else "").upper()
                listed = [x.get("code") for x in ad.findall(f"{V}product//{V}code") if x.get("code")]
                codes = [x for x in listed if x in products]
                if not listed and len(products) == 1:
                    codes = list(products)
                sites.append((name, duns, ROLES.get(op, op.lower()), codes))
    return {"set_id": sid.get("root").lower(), "version": int(ver.get("value")), "sha": hashlib.sha256(raw).hexdigest(), "date": eff.get("value") if eff is not None else "",
            "firm": _org(lab)[0] if lab is not None else "", "products": products, "sites": sites, "has_sites": n_sites > 0,
            "text": "" if n_sites else _s(" ".join(root.itertext()))}


def rows_of(label: dict[str, Any], kind: str, duns: set[str], names: set[str]) -> list[dict[str, Any]]:
    """duns = 확인한 회사 번호, names = holder_key 꼴의 국내 회사 영문명(auto 기준을 지난 것만).

    첫머리만 같은 이름도 우선 모은다. 끝에 settle 이 회사 번호로 가려 나머지를 버린다."""
    heads = {n[:HEAD] for n in names}
    got: dict[tuple, dict[str, Any]] = {}

    def put(code: str, maker_id: str, maker: str, role: str, basis: str, quote: str | None) -> None:
        p = label["products"][code]
        r = got.setdefault((code, maker_id), {
            "label_id": label["set_id"], "product_code": code, "maker_id": maker_id, "maker_name": maker, "roles": set(),
            "basis": basis, "quote": quote, "product_name": p["name"] or code, "permit_no": p["permit_no"], "rx_otc": kind,
            "label_firm": label["firm"], "label_firm_key": holder_key(label["firm"]), "label_date": label["date"][:8] or None})
        r["roles"].add(role)

    for name, did, role, codes in label["sites"]:
        if did and (did in duns or holder_key(name)[:HEAD] in heads):
            for code in codes:
                put(code, did, name, role, "label_field", None)
    if not label["has_sites"]:
        # 이름이 완전히 같지 않아도 사람이 주소를 확인해 둔 표기('name:…')는 찾는다.
        names = set(names) | {d[5:] for d in duns if d.startswith("name:")}
        for m in MADE_BY.finditer(label["text"]):
            key = holder_key(LICENSED_AT.split(m.group(1))[-1]) + " "
            hit = max((n for n in names if key.startswith(n + " ")), key=len, default=None)
            if hit:
                for code in label["products"]:
                    put(code, "name:" + hit, hit, "manufacture", "label_text", _s(m.group(0))[:240])
    return [{**r, "roles": sorted(r["roles"])} for _k, r in sorted(got.items())]


def latest(found: Iterable[tuple[str, dict[str, Any]]], duns: set[str], names: set[str],
           stats: collections.Counter) -> list[dict[str, Any]]:
    """라벨마다 판 번호가 가장 큰 것의 줄만. 묶음의 순서나 나뉜 모양에 따라 달라지지 않는다."""
    best: dict[str, tuple[tuple, list[dict[str, Any]]]] = {}
    seen: dict[str, list[int]] = collections.defaultdict(list)
    for kind, label in found:
        sid = label["set_id"]
        seen[sid].append(label["version"])
        # 판 번호가 같으면 같은 문서다. 그래도 순서에 기대지 않도록 나머지로 하나를 정한다.
        rank = (label["version"], label["date"], kind, label["sha"])
        if sid not in best or rank > best[sid][0]:
            best[sid] = (rank, rows_of(label, kind, duns, names))
    stats["old_versions"] = sum(v < max(vs) for vs in seen.values() for v in vs)
    stats["same_version_copies"] = sum(vs.count(max(vs)) - 1 for vs in seen.values())
    return [r for sid in sorted(best) for r in best[sid][1]]


def exact_names(domestic: Iterable[tuple[str, str]]) -> dict[str, str]:
    """holder_key(영문명) → entp_key. foreign_firm_link 가 auto 로 인정하는 이름만."""
    dom = [(k, e) for k, e in domestic]
    fake = [("US", holder_key(e), e, 1) for _k, e in dom if e]
    return {r["holder_key"]: r["entp_key"] for r in fl.propose(dom, fake) if r["status"] == "auto"}


def sites_of(rows: list[dict[str, Any]], names: dict[str, str], known: set[str]) -> list[dict[str, Any]]:
    """아직 표에 없는 제조소 가운데 이름이 완전히 같은 것."""
    out = {}
    for r in rows:
        k = r["maker_id"][5:] if r["maker_id"].startswith("name:") else holder_key(r["maker_name"])
        if r["maker_id"] not in known and k in names:
            out[r["maker_id"]] = {"maker_id": r["maker_id"], "maker_name": r["maker_name"], "entp_key": names[k],
                                  "status": "auto", "basis": "exact_name"}
    return [out[k] for k in sorted(out)]


def settle(rows: list[dict[str, Any]], names: dict[str, str], known: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(남길 줄, 새 제조소). 확인한 번호와 이름이 완전히 같은 회사의 번호만 남긴다."""
    sites = sites_of(rows, names, known)
    ok = known | {s["maker_id"] for s in sites}
    return [r for r in rows if r["maker_id"] in ok], sites


def labels(stats: collections.Counter) -> Iterator[tuple[str, dict[str, Any]]]:
    import requests
    page = requests.get(PAGE, headers=UA, timeout=60)
    urls = sorted(set(BUNDLE.findall(page.text)))
    if page.status_code != 200 or not all(any(k in u for u in urls) for k in ("human_rx", "human_otc")):
        raise SourceIncomplete("라벨 묶음 주소를 찾지 못했다")
    for u in urls:
        kind = "rx" if "human_rx" in u else "otc"
        with tempfile.TemporaryFile() as f:
            with requests.get(u, headers=UA, timeout=300, stream=True) as r:
                if r.status_code != 200:
                    raise SourceIncomplete(f"HTTP {r.status_code} {u}")
                for b in r.iter_content(1 << 20):
                    f.write(b)
            with zipfile.ZipFile(f) as z:
                for n in z.namelist():
                    if not n.endswith(".zip"):
                        continue
                    stats[kind] += 1
                    try:
                        iz = zipfile.ZipFile(io.BytesIO(z.read(n)))
                        yield kind, parse_label(iz.read(next(m for m in iz.namelist() if m.endswith(".xml"))))
                    except (zipfile.BadZipFile, ET.ParseError, StopIteration):
                        stats["unreadable"] += 1
        stats["bundles"] += 1
        print(u.rsplit("/", 1)[-1], dict(stats), file=sys.stderr, flush=True)
    if stats["unreadable"] > 0.001 * (stats["rx"] + stats["otc"]):
        raise SourceIncomplete(f"읽지 못한 라벨 {stats['unreadable']}개")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    today = datetime.now(KST).date().isoformat()
    stats: collections.Counter = collections.Counter()
    try:
        import requests
        store = Store(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
        names = exact_names([tuple(x) for x in store.rpc("foreign_firm_link_sources", {})["domestic"]])
        known = set(store.rpc("foreign_maker_sites", {}) or [])
        if not names:
            raise RuntimeError("국내 회사 목록이 비어 있다")
        try:
            rows = latest(labels(stats), known, set(names), stats)
        except requests.RequestException as e:
            raise SourceIncomplete(type(e).__name__) from e
        out, sites = settle(rows, names, known)
        # 국내 회사 이름은 로그에 찍지 않는다(공개 저장소의 실행 기록).
        report: dict[str, Any] = {"ok": True, "today": today, "labels": dict(stats), "rows": len(out), "new_sites": len(sites),
                                  "by": dict(collections.Counter(f"{r['rx_otc']}:{r['basis']}" for r in out))}
        if a.apply:
            report["saved"] = store.rpc("foreign_maker_put", {"p_rows": out, "p_sites": sites, "p_today": today})
    except (SourceIncomplete, RuntimeError, KeyError, ValueError) as e:
        report = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300], "labels": dict(stats)}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
