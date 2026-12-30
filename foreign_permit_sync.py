#!/usr/bin/env python3
"""해외 허가 제품 받기 → 246 저장층(foreign_permit_item·foreign_permit_firm).

원천(모두 공개·무료, 가입과 열쇠 없음):
  us_ndc       openFDA 묶음 파일 drug/ndc       지금 판매 목록에 올라 있는 제품. 회사 = 라벨 표시 회사(labeler)
  us_drugsfda  openFDA 묶음 파일 drug/drugsfda  허가번호 아래 제품. 회사 = 허가 신청 회사(sponsor)
  eu_ema       EMA 의약품 JSON                  EU 중앙허가. 회사 = 허가권자(MAH)
fda.gov 화면에는 묻지 않는다. api.fda.gov/download.json 이 알려 주는 묶음 파일만 받는다. EMA 는 파일 하나만 받는다.

고르는 기준:
  us_ndc       사람용 처방약·OTC, 완제품(finished), 판매 종료일과 목록 만료일이 지나지 않은 것
  us_drugsfda  marketing_status 가 Prescription·Over-the-counter 인 것.
               그런 허가가 하나도 없는 회사만 판매 중단·잠정승인을 is_active=false 와 원문 상태로 싣는다
  eu_ema       사람용 전부. status 로 유효 여부를 가른다
재포장 라벨: openFDA 가 원 포장 회사 제품에만 is_original_packager 를 준다. 그 칸으로만 가르고 이름으로 짐작하지 않는다.
  True = 원 포장, False = openfda 묶음이 있는데 표시가 없음, None = openfda 묶음이 비어 판단할 근거가 없음.
성분 번호(UNII): openFDA 는 제품마다 UNII 를 순서 없는 묶음으로 준다. 성분이 하나이고 번호도 하나인 제품에서 이름↔번호를 얻고,
  번호가 하나뿐인 이름만 다른 제품의 같은 이름에 붙인다. 못 붙인 성분은 빈 문자열로 둔다.
저장하지 않는 것: 라벨 본문, 적응증 글, 포장 목록, 담당자 연락처.

모드: survey 저장 없이 세기(--out-dir 에 결과) / sync 저장(--apply 가 있어야 쓴다)
다 받지 못했거나(줄 수가 원천이 말한 수와 다름) 지난번보다 10% 넘게 줄면 아무것도 바꾸지 않고 exit 2.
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
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

FDA_INDEX = "https://api.fda.gov/download.json"
FDA_FILE_HOST = "https://download.open.fda.gov/"
EMA_JSON = "https://www.ema.europa.eu/en/documents/report/medicines-output-medicines_json-report_en.json"
SOURCES = ("us_ndc", "us_drugsfda", "eu_ema")
COUNTRY = {"us_ndc": "US", "us_drugsfda": "US", "eu_ema": "EU"}
# 백신·혈장 제제·세포치료제는 NDC 에서 처방약과 다른 종류로 적히지만 사람용 허가 완제품이라 함께 싣는다.
RX_OTC = {"HUMAN PRESCRIPTION DRUG": "rx", "HUMAN OTC DRUG": "otc", "VACCINE": "rx", "PLASMA DERIVATIVE": "rx",
          "CELLULAR THERAPY": "rx"}
HOMEOPATHIC = "UNAPPROVED HOMEOPATHIC"      # 원천의 구분으로만 가른다. 허가 규제 대상이 아니라 싣지 않는다
FDA_LIVE = {"Prescription": "rx", "Over-the-counter": "otc"}
FDA_IDLE = {"Discontinued": None, "None (Tentative Approval)": None}   # 판매 중인 허가가 없는 회사만. 두 상태를 섞지 않는다
BATCH = 1000
MIN_KEEP = 0.9
KST = timezone(timedelta(hours=9))
UA = {"User-Agent": "Mozilla/5.0 (compatible; regulatory-data-sync)"}


class SourceIncomplete(RuntimeError):
    """원천을 다 받지 못했거나 꼴이 바뀌었다. 아무것도 바꾸지 않는다."""


# ── 회사 이름 ──────────────────────────────────────────────────────────────
_LEGAL = {"incorporated": "inc", "corporation": "corp", "limited": "ltd", "company": "co"}


def holder_key(name: str) -> str:
    """대소문자·문장부호·법인 표기의 긴 꼴과 짧은 꼴만 같게 본다. 법인 표기를 지우지 않고 낱말도 줄이지 않는다.

    'Hanmi Pharm. Co.,Ltd.' == 'HANMI PHARM CO., LTD' 이지만 'Hanmi Pharmaceutical Co., Ltd.' 와는 다르다.
    """
    s = (name or "").lower().replace("&", " and ")
    s = re.sub(r"\b((?:[a-z]\.){2,})", lambda m: m.group(1).replace(".", "") + " ", s)   # S.A. → sa
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[^\w]+", " ", s, flags=re.UNICODE)
    return " ".join(_LEGAL.get(w, w) for w in s.split())


# ── 공통 ───────────────────────────────────────────────────────────────────
def _t(v: Any) -> str | None:
    s = re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""
    return s or None


def _date(v: Any) -> str | None:
    s = str(v or "").strip()
    for f in ("%Y%m%d", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:10], f).date().isoformat()
        except ValueError:
            continue
    return None


def ingr_norm(name: str) -> str:
    return re.sub(r"\s+", " ", name or "").strip().lower()


FIELDS = ("source", "product_key", "country", "permit_no", "product_name", "generic_name", "holder_name", "holder_key",
          "dosage_form", "route", "ingr_names", "ingr_strengths", "ingr_ids", "atc_code", "rx_otc", "permit_kind",
          "status_raw", "is_active", "is_original_packager", "permit_date", "source_ref", "packages", "label_ids")


def finish_row(row: dict[str, Any]) -> dict[str, Any]:
    out = {k: row.get(k) for k in FIELDS}
    out["packages"], out["label_ids"] = out["packages"] or [], out["label_ids"] or []
    out["holder_key"] = holder_key(out["holder_name"] or "")
    out["content_sha"] = hashlib.sha256(
        json.dumps(out, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:20]
    return out


# ── 미국 ───────────────────────────────────────────────────────────────────
def unii_names(ndc: Iterable[dict]) -> dict[str, str]:
    """성분 하나·번호 하나인 제품에서 이름→UNII. 한 이름에 번호가 둘 이상 나오면 버린다."""
    seen: dict[str, set[str]] = collections.defaultdict(set)
    for r in ndc:
        ing = r.get("active_ingredients") or []
        ids = (r.get("openfda") or {}).get("unii") or []
        if len(ing) == 1 and len(ids) == 1 and ing[0].get("name"):
            seen[ingr_norm(ing[0]["name"])].add(ids[0])
    return {n: next(iter(s)) for n, s in seen.items() if len(s) == 1}


def _ingr(items: Any, ids: dict[str, str]) -> dict[str, list[str]]:
    got = [(_t(i.get("name")), _t(i.get("strength")) or "") for i in (items or []) if _t(i.get("name"))]
    return {"ingr_names": [n for n, _s in got], "ingr_strengths": [s for _n, s in got],
            "ingr_ids": [ids.get(ingr_norm(n), "") for n, _s in got]}


def original_packager(openfda: dict) -> bool | None:
    if not openfda:
        return None
    return bool((openfda.get("is_original_packager") or [False])[0])


def ndc_skip(r: dict, today: str) -> str | None:
    """싣지 않는 까닭. None 이면 싣는다."""
    if r.get("product_type") not in RX_OTC:
        return "not_human_rx_otc"
    if r.get("marketing_category") == HOMEOPATHIC:
        return "homeopathic"
    if r.get("finished") is not True:
        return "unfinished"
    if (_date(r.get("marketing_end_date")) or "9999") < today:
        return "marketing_ended"
    if (_date(r.get("listing_expiration_date")) or "9999") < today:
        return "listing_expired"
    if (_date(r.get("marketing_start_date")) or "0") > today:
        return "not_started"
    if not r.get("product_ndc") or not _t(r.get("labeler_name")):
        return "no_key_or_firm"
    return None


def ndc_row(r: dict, ids: dict[str, str]) -> dict[str, Any]:
    fda = r.get("openfda") or {}
    return finish_row({
        "source": "us_ndc", "country": "US", "product_key": r["product_ndc"], "permit_no": _t(r.get("application_number")),
        "product_name": _t(r.get("brand_name")) or _t(r.get("generic_name")), "generic_name": _t(r.get("generic_name")),
        "holder_name": _t(r.get("labeler_name")), "dosage_form": _t(r.get("dosage_form")),
        "route": sorted(r.get("route") or []), "rx_otc": RX_OTC[r["product_type"]],
        "permit_kind": _t(r.get("marketing_category")), "status_raw": "listed", "is_active": True,
        "is_original_packager": original_packager(fda), "permit_date": _date(r.get("marketing_start_date")),
        "packages": sorted({x for x in (_t(p.get("description")) for p in r.get("packaging") or []) if x}),
        "source_ref": (fda.get("spl_set_id") or [None])[0], **_ingr(r.get("active_ingredients"), ids)})


def ndc_merge(kept: list[dict], ids: dict[str, str]) -> list[dict[str, Any]]:
    """같은 product_ndc 가 여러 라벨에 실린 줄을 합친다(실측: 거의 모두 포장만 다르다).

    허가번호·회사·성분과 함량이 같으면 한 줄로 합쳐 포장과 라벨 번호를 모두 남기고, 판매 시작일은 가장 이른 날을 적는다.
    그 셋 가운데 하나라도 다르면 다른 제품이므로 따로 둔다. 이때는 열쇠 뒤에 '#' 와 셋에서 나온 표시를 붙인다.
    """
    by: dict[str, dict[tuple, list[dict]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    for r in kept:
        ing = tuple(sorted((ingr_norm(i.get("name") or ""), str(i.get("strength") or "")) for i in r.get("active_ingredients") or []))
        by[r["product_ndc"]][(r.get("application_number") or "", holder_key(r["labeler_name"]), ing)].append(r)
    out = []
    for ndc, groups in by.items():
        for g, rs in groups.items():
            rs = sorted(rs, key=lambda x: (_date(x.get("listing_expiration_date")) or "9999", str(x.get("product_id") or "")))
            parts = [ndc_row(r, ids) for r in rs]
            row = {**parts[-1]}
            flags = {p["is_original_packager"] for p in parts}
            row["is_original_packager"] = True if True in flags else False if False in flags else None
            row["permit_date"] = min((p["permit_date"] for p in parts if p["permit_date"]), default=None)
            row["packages"] = sorted({x for p in parts for x in p["packages"]})
            row["source_ref"] = row["source_ref"] or next((p["source_ref"] for p in parts if p["source_ref"]), None)
            row["label_ids"] = sorted({p["source_ref"] for p in parts if p["source_ref"]} - {row["source_ref"]})
            if len(groups) > 1:
                row["product_key"] = f"{ndc}#{hashlib.sha256(repr(g).encode()).hexdigest()[:6]}"
            out.append(finish_row(row))
    return out


def drugsfda_rows(app: dict, ids: dict[str, str], skipped: collections.Counter, idle: bool = False) -> list[dict[str, Any]]:
    keep = FDA_IDLE if idle else FDA_LIVE
    orig = [_date(s.get("submission_status_date")) for s in app.get("submissions") or []
            if s.get("submission_type") == "ORIG" and s.get("submission_status") == "AP"]
    first = min([d for d in orig if d], default=None)
    out = []
    for p in app.get("products") or []:
        st = _t(p.get("marketing_status"))
        if st not in keep:
            skipped[st or "no_status"] += 1
            continue
        if not app.get("application_number") or not p.get("product_number") or not _t(app.get("sponsor_name")):
            skipped["no_key_or_firm"] += 1
            continue
        out.append(finish_row({
            "source": "us_drugsfda", "country": "US",
            "product_key": f"{app['application_number']}-{p['product_number']}", "permit_no": app["application_number"],
            "product_name": _t(p.get("brand_name")) or app["application_number"], "generic_name": None,
            "holder_name": _t(app["sponsor_name"]), "dosage_form": _t(p.get("dosage_form")),
            "route": sorted(x.strip() for x in str(p.get("route") or "").split(",") if x.strip()),
            "rx_otc": keep[st], "permit_kind": re.match(r"[A-Z]*", app["application_number"]).group(0) or None,
            "status_raw": st, "is_active": not idle, "is_original_packager": None, "permit_date": first,
            "source_ref": app["application_number"], **_ingr(p.get("active_ingredients"), ids)}))
    return out


# ── EU ─────────────────────────────────────────────────────────────────────
def ema_row(r: dict) -> dict[str, Any] | None:
    if r.get("category") != "Human":
        return None
    name, holder = _t(r.get("name_of_medicine")), _t(r.get("marketing_authorisation_developer_applicant_holder"))
    if not r.get("ema_product_number") or not name:
        return None
    subs = [x for x in (_t(s) for s in re.split(r"[;|]", r.get("active_substance") or "")) if x]
    st = _t(r.get("medicine_status"))
    return finish_row({
        "source": "eu_ema", "country": "EU", "product_key": r["ema_product_number"], "permit_no": r["ema_product_number"],
        "product_name": name, "generic_name": _t(r.get("international_non_proprietary_name_common_name")),
        "holder_name": holder, "dosage_form": None, "route": [], "ingr_names": subs,
        "ingr_strengths": ["" for _ in subs], "ingr_ids": ["" for _ in subs], "atc_code": _t(r.get("atc_code_human")),
        "rx_otc": None, "permit_kind": "centralised", "status_raw": st, "is_active": st == "Authorised",
        "is_original_packager": None, "permit_date": _date(r.get("marketing_authorisation_date")),
        "source_ref": _t(r.get("medicine_url"))})


# ── 받기 ───────────────────────────────────────────────────────────────────
def _get(url: str) -> bytes:
    import requests
    r = requests.get(url, headers=UA, timeout=300)
    if r.status_code != 200:
        raise SourceIncomplete(f"HTTP {r.status_code} {url}")
    return r.content


def fda_bulk(name: str, index: dict | None = None) -> tuple[list[dict], str]:
    index = index or json.loads(_get(FDA_INDEX))
    info = index["results"]["drug"][name]
    rows: list[dict] = []
    for part in info["partitions"]:
        if not part["file"].startswith(FDA_FILE_HOST):
            raise SourceIncomplete("묶음 파일 주소가 바뀌었다")
        z = zipfile.ZipFile(io.BytesIO(_get(part["file"])))
        for n in z.namelist():
            rows += json.loads(z.read(n))["results"]
    if len(rows) != int(info["total_records"]):
        raise SourceIncomplete(f"{name}: 받은 {len(rows)}줄, 원천 {info['total_records']}줄")
    return rows, info["export_date"]


def ema_file() -> tuple[list[dict], str]:
    d = json.loads(_get(EMA_JSON))
    if len(d["data"]) != int(d["meta"]["total_records"]):
        raise SourceIncomplete("EMA 줄 수가 머리글과 다르다")
    return d["data"], str(d["meta"]["timestamp"])[:10]


def build(today: str) -> tuple[dict[str, list[dict]], dict[str, Any]]:
    index = json.loads(_get(FDA_INDEX))
    ndc, ndc_on = fda_bulk("ndc", index)
    apps, apps_on = fda_bulk("drugsfda", index)
    ema, ema_on = ema_file()
    ids = unii_names(ndc)
    skip = {s: collections.Counter() for s in SOURCES}
    rows: dict[str, list[dict]] = {s: [] for s in SOURCES}
    kept = []
    for r in ndc:
        why = ndc_skip(r, today)
        if why:
            skip["us_ndc"][f"{why}:{r.get('product_type')}" if why == "not_human_rx_otc" else why] += 1
        else:
            kept.append(r)
    rows["us_ndc"] = ndc_merge(kept, ids)
    for a in apps:
        rows["us_drugsfda"] += drugsfda_rows(a, ids, skip["us_drugsfda"])
    live = {r["holder_key"] for r in rows["us_drugsfda"]}
    for a in apps:
        if holder_key(a.get("sponsor_name") or "") not in live:
            rows["us_drugsfda"] += drugsfda_rows(a, ids, collections.Counter(), idle=True)
    for r in ema:
        row = ema_row(r)
        if row:
            rows["eu_ema"].append(row)
        else:
            skip["eu_ema"][r.get("category") or "?"] += 1
    info: dict[str, Any] = {"unii_names": len(ids), "source_updated": dict(zip(SOURCES, (ndc_on, apps_on, ema_on))),
                            "received": dict(zip(SOURCES, (len(ndc), len(apps), len(ema)))),
                            "skipped": {s: dict(c) for s, c in skip.items()}}
    info["duplicates"] = duplicate_stats(ndc, today)
    info["firm_checks"] = firm_checks(rows, apps)
    info["split_by_permit_firm_or_ingredient"] = sum("#" in r["product_key"] for r in rows["us_ndc"])
    for s in SOURCES:
        by = {}
        dup = 0
        for r in rows[s]:
            dup += r["product_key"] in by
            by[r["product_key"]] = r
        rows[s] = [by[k] for k in sorted(by)]
        info.setdefault("duplicate_keys", {})[s] = dup
        if not rows[s]:
            raise SourceIncomplete(f"{s}: 남은 제품 0")
    return rows, info


# ── 세기 ───────────────────────────────────────────────────────────────────
def firms(rows: list[dict]) -> list[dict]:
    by: dict[tuple, dict] = {}
    for r in rows:
        if not r["holder_name"]:
            continue
        f = by.setdefault((r["source"], r["holder_key"]), {"source": r["source"], "holder_key": r["holder_key"],
                                                          "names": collections.Counter(), "n": 0, "n_active": 0,
                                                          "rx": 0, "not_original": 0, "permits": set()})
        f["names"][r["holder_name"]] += 1
        f["n"] += 1
        f["n_active"] += bool(r["is_active"])
        f["rx"] += r["rx_otc"] == "rx"
        f["not_original"] += r["is_original_packager"] is False
        if r["permit_no"]:
            f["permits"].add(r["permit_no"])
    return [{**f, "names": dict(f["names"]), "permits": len(f["permits"])} for _k, f in sorted(by.items())]


def stats(rows: list[dict]) -> dict[str, Any]:
    n_ing = sum(len(r["ingr_names"]) for r in rows)
    return {"products": len(rows), "active": sum(bool(r["is_active"]) for r in rows),
            "firms_by_key": len({r["holder_key"] for r in rows if r["holder_key"]}),
            "firm_spellings": len({r["holder_name"] for r in rows if r["holder_name"]}),
            "permit_numbers": len({r["permit_no"] for r in rows if r["permit_no"]}),
            "status": dict(collections.Counter(str(r["status_raw"]) for r in rows)),
            "rx_otc": dict(collections.Counter(str(r["rx_otc"]) for r in rows)),
            "original_packager": dict(collections.Counter(str(r["is_original_packager"]) for r in rows)),
            "original_packager_rx": dict(collections.Counter(str(r["is_original_packager"]) for r in rows if r["rx_otc"] == "rx")),
            "permit_kind": dict(collections.Counter(str(r["permit_kind"]) for r in rows).most_common(12)),
            "ingredients": n_ing, "ingredients_with_unii": sum(bool(i) for r in rows for i in r["ingr_ids"]),
            "filled": {k: sum(r[k] not in (None, "", []) for r in rows) for k in FIELDS},
            "json_bytes": sum(len(json.dumps(r, ensure_ascii=False).encode()) for r in rows)}


def permit_base(country: str, permit_no: str | None) -> str | None:
    """246 foreign_permit_base 와 같은 규칙. OTC monograph 의 M012 같은 번호는 허가번호가 아니다."""
    return permit_no if country != "US" or re.match(r"(NDA|ANDA|BLA)[0-9]+$", permit_no or "") else None


def firm_bases(rows: dict[str, list[dict]]) -> list[list]:
    """회사별 허가번호 목록 [나라, holder_key, [허가번호], 허가번호 없는 제품 수, 원 포장 표시가 전혀 없는 줄 수]."""
    by: dict[tuple, dict[tuple, list]] = collections.defaultdict(lambda: collections.defaultdict(list))
    for s in SOURCES:
        for r in rows[s]:
            if r["is_active"] and r["holder_key"]:
                b = permit_base(r["country"], r["permit_no"])
                by[(r["country"], r["holder_key"])][(b, None if b else r["product_key"])].append(r["is_original_packager"])
    out = []
    for (c, h), g in sorted(by.items()):
        own = [k for k, f in g.items() if not all(x is False for x in f)]
        out.append([c, h, sorted(b for b, _k in own if b), sum(not b for b, _k in own), len(g) - len(own)])
    return out


def duplicate_stats(ndc: list[dict], today: str) -> dict[str, Any]:
    """같은 product_ndc 가 여러 줄일 때 어느 칸이 다른지. 하나를 고르거나 합치는 규칙의 근거."""
    by: dict[str, list[dict]] = collections.defaultdict(list)
    for r in ndc:
        if not ndc_skip(r, today):
            by[r["product_ndc"]].append(r)
    diff: collections.Counter = collections.Counter()
    combos: collections.Counter = collections.Counter()
    sample: dict[str, Any] = {}
    dup = {k: v for k, v in by.items() if len(v) > 1}
    for k, v in dup.items():
        cols = {c for r in v for c in r}
        d = tuple(sorted(c for c in cols if len({json.dumps(r.get(c), sort_keys=True) for r in v}) > 1))
        diff.update(d)
        c = "+".join(x for x in d if x not in ("product_id", "spl_id", "openfda", "listing_expiration_date"))
        combos[c] += 1
        if c not in sample and len(sample) < 12:
            sample[c] = {"ndc": k, "values": {x: [str(r.get(x))[:160] for r in v] for x in d if x != "openfda"}}
    return {"keys": len(dup), "rows": sum(map(len, dup.values())), "differing": dict(diff.most_common()),
            "combos": dict(combos.most_common(15)), "sample": sample}


def firm_checks(rows: dict[str, list[dict]], apps: list[dict]) -> dict[str, Any]:
    live = {r["holder_key"] for r in rows["us_drugsfda"] if r["is_active"]}
    ndc = {r["holder_key"] for r in rows["us_ndc"]}
    every = {holder_key(a["sponsor_name"]): a["sponsor_name"] for a in apps if a.get("sponsor_name") and a.get("products")}
    dead = {k: n for k, n in every.items() if k not in live}
    flags: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for r in rows["us_ndc"]:
        flags[r["holder_key"]][str(r["is_original_packager"])] += 1
    owner = {r["permit_no"]: r["holder_key"] for r in rows["us_drugsfda"]}
    same = [r for r in rows["us_ndc"] if owner.get(r["permit_no"]) == r["holder_key"]]
    return {"sponsors": len(every), "all_discontinued": len(dead), "all_discontinued_and_no_ndc": len(set(dead) - ndc),
            "dead_names": {k: n for k, n in dead.items() if k not in ndc},
            "ndc_firms_mixed_flags": sum(c["True"] > 0 and c["False"] > 0 for c in flags.values()),
            "ndc_firms_only_unflagged": sum(c["True"] == 0 and c["False"] > 0 for c in flags.values()),
            "approval_holder_own_labels": dict(collections.Counter(str(r["is_original_packager"]) for r in same))}


def recall_stats(rows: dict[str, list[dict]], recalls: list[dict]) -> dict[str, int]:
    """회수가 싣는 제품에 번호로 정확히 이어지는 수. 이름은 보지 않는다."""
    ndcs = {r["product_key"].split("#")[0] for r in rows["us_ndc"]}
    permits = {r["permit_no"] for s in ("us_ndc", "us_drugsfda") for r in rows[s] if r["permit_no"] and r["is_active"]}
    uniis = {i for s in ("us_ndc", "us_drugsfda") for r in rows[s] for i in r["ingr_ids"] if i}
    firms_us = {r["holder_key"] for s in ("us_ndc", "us_drugsfda") for r in rows[s]}
    out = collections.Counter(total=len(recalls))
    for r in recalls:
        o = r.get("openfda") or {}
        n, p, u = (bool(set(o.get(k) or []) & s) for k, s in
                   (("product_ndc", ndcs), ("application_number", permits), ("unii", uniis)))
        out["by_ndc"] += n
        out["by_permit_no"] += p
        out["by_unii"] += u
        out["by_any"] += n or p or u
        out["by_ndc_or_permit"] += n or p
        out["unii_only"] += u and not (n or p)
        out["no_number_firm_exact"] += not (n or p) and holder_key(r.get("recalling_firm") or "") in firms_us
        out["no_openfda"] += not o
        out["ongoing"] += r.get("status") == "Ongoing"
        out["ongoing_by_ndc_or_permit"] += r.get("status") == "Ongoing" and (n or p)
    return dict(out)


# ── 저장 ───────────────────────────────────────────────────────────────────
class Store:
    def __init__(self, url: str, key: str) -> None:
        import requests
        self._s = requests.Session()
        self._base = url.rstrip("/")
        self._h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def rpc(self, fn: str, body: dict[str, Any]) -> Any:
        r = self._s.post(f"{self._base}/rest/v1/rpc/{fn}", json=body, headers=self._h, timeout=120)
        if r.status_code >= 300:
            raise RuntimeError(f"{fn} HTTP {r.status_code}: {r.text[:200]}")
        return r.json() if r.text else None

    def shas(self, source: str) -> dict[str, str]:
        out: dict[str, str] = {}
        after = ""
        while True:
            got = self.rpc("foreign_permit_shas", {"p_source": source, "p_after": after, "p_limit": 20000}) or {}
            if not got:
                return out
            out.update(got)
            after = max(got)


def plan(new: list[dict], old: dict[str, str]) -> tuple[list[dict], list[str]]:
    """바뀐 줄만 보내고, 원천에서 사라진 제품은 지우지 않고 사라진 날을 적는다."""
    keys = {r["product_key"] for r in new}
    if old and len(new) < MIN_KEEP * len(old):
        raise SourceIncomplete(f"제품이 {len(old)} → {len(new)} 로 줄었다")
    return [r for r in new if old.get(r["product_key"]) != r["content_sha"]], sorted(set(old) - keys)


def save(store: Store, rows: dict[str, list[dict]], info: dict[str, Any], today: str) -> dict[str, Any]:
    plans = {s: plan(rows[s], store.shas(s)) for s in SOURCES}      # 세 원천을 모두 견준 뒤에 쓴다
    out: dict[str, Any] = {}
    for s, (send, gone) in plans.items():
        n = 0
        for i in range(0, len(send), BATCH):
            n += int(store.rpc("foreign_permit_upsert", {"p_rows": send[i:i + BATCH], "p_today": today}) or 0)
        if n != len(send):
            raise RuntimeError(f"{s}: 보낸 {len(send)}줄, 저장 {n}줄")
        for i in range(0, len(gone), BATCH):
            store.rpc("foreign_permit_gone", {"p_source": s, "p_keys": gone[i:i + BATCH], "p_today": today})
        out[s] = {"sent": n, "gone": len(gone)}
    for s in SOURCES:
        out[s]["finish"] = store.rpc("foreign_permit_finish", {
            "p_source": s, "p_today": today, "p_source_updated": info["source_updated"][s], "p_expected": len(rows[s])})
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("survey", "sync"), default="survey")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--out-dir", default="")
    a = ap.parse_args(argv)
    if a.apply and a.mode == "survey":
        ap.error("survey 는 저장하지 않는다")
    now = datetime.now(KST)
    today = now.date().isoformat()
    try:
        rows, info = build(today)
        report: dict[str, Any] = {"mode": a.mode, "today": today, **info, "stats": {s: stats(r) for s, r in rows.items()}}
        if a.mode == "survey":
            report["recalls"] = recall_stats(rows, fda_bulk("enforcement")[0])
            if a.out_dir:
                d = Path(a.out_dir)
                d.mkdir(parents=True, exist_ok=True)
                with open(d / "rows.jsonl", "w", encoding="utf-8") as f:
                    for s in SOURCES:
                        for r in rows[s]:
                            f.write(json.dumps(r, ensure_ascii=False) + "\n")
                (d / "firms.json").write_text(json.dumps([x for s in SOURCES for x in firms(rows[s])], ensure_ascii=False),
                                              encoding="utf-8")
                (d / "firm_bases.json").write_text(json.dumps(firm_bases(rows)), encoding="utf-8")
                (d / "ema_substances.json").write_text(json.dumps(
                    [{k: r[k] for k in ("product_key", "product_name", "generic_name", "ingr_names", "is_active")}
                     for r in rows["eu_ema"]], ensure_ascii=False), encoding="utf-8")
        elif a.apply:
            url, key = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
            if not url or not key:
                raise RuntimeError("SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 없다")
            store = Store(url, key)
            report["saved"] = save(store, rows, info, today)
            import foreign_firm_link
            report["links"] = foreign_firm_link.refresh(store.rpc, today)
        report["ok"] = True
    except (SourceIncomplete, RuntimeError, KeyError, ValueError, zipfile.BadZipFile) as e:
        report = {"mode": a.mode, "ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
