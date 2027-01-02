#!/usr/bin/env python3
"""식약처 의약외품 허가 품목·원료의약품 등록(DMF) 받기 → 253 저장층(mfds_quasi_item·mfds_dmf).

원천(공공데이터포털, 두 번째 키):
  quasi  15095679 QdrgPrdtPrmsnInfoService03 / getQdrgPrdtPrmsnInfoInq03  (키 칸 ITEM_SEQ)
  dmf    15057075 MdcDmfInfoService02 / getMdcDmfList02                   (키 칸 DMF_PERMIT_NO)
  변경일로 거르는 칸이 없어 전체를 받는다. 키 확인(probe)은 mfds_validity_sync.py --mode probe 가 세 자료를 함께 본다.

모드:
  survey  저장 없이 전체를 받아 센다: 건수·쪽·서로 다른 키 수, 칸마다 채운 줄 수와 꼴, 날짜 꼴 칸의 연도 분포,
          키 중복(줄이 모두 같은지, 저장할 글이 다른지, 쪽을 건너갔는지), 저장 꼴로 옮겨지지 않는 줄,
          포털 분류 이름(취하 구분·품목 분류·제조국)의 줄 수, 허가 자료(읽기만)의 회사와 업체 키가 같은 회사 수.
          칸 이름·숫자·포털 분류 이름만 찍는다 — 업체·제품·번호 값은 찍지 않는다.
  full    전체를 받아 --apply 일 때만 저장한다. 번호가 없는 줄과 한 번호에 저장할 글이 다른 줄은 모두 빼고(하나를 고르지 않는다)
          나머지를 넣는다. 뺀 줄이 20줄 또는 받은 수의 0.5% 를 넘으면 아무것도 넣지 않고 멈춘다.
          뺀 줄은 결과의 held 에 번호·성분·등록일·제조국(의약외품은 품목코드)과 다른 칸의 이름만 적는다(회사 이름은 적지 않는다).
          저장 뒤 mfds_quasi_dmf_finish 로 판을 닫는다(받은 수와 저장된 수가 맞고 앞 판의 90% 이상일 때만).
          뺀 번호 가운데 이미 저장돼 판에 있는 것은 판 닫기의 키에 함께 넣어 저장된 값 그대로 둔다.

조용히 빠지지 않게: 응답 이상·빈 쪽·받은 줄 수 부족·권한 거절이면 exit 2 이고 판을 닫지 않는다.

지키는 것:
  - BIZRNO(사업자번호) 칸은 읽지 않는다. 효능·용법·주의 문서 칸(EE/UD/NB_DOC_DATA)은 세기만 하고 저장·지문에 넣지 않는다.
  - 서비스 키는 로그·결과 어디에도 남기지 않는다.
  - 식약처가 멈추면 아무것도 지우지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from typing import Any, Callable

from grm_common import http_get_json, log, mask_service_key
from mfds_permit_sync import entp_key
from mfds_validity_sync import (ApiError, AuthError, Incomplete, auth_reason, hide, kst_today, parse_response, read_date,
                                service_key, shape)

PAGE_SIZE = 500
RPC_BATCH = 500
NEVER_READ = {"BIZRNO"}
DOC_KEYS = {"EE_DOC_DATA", "UD_DOC_DATA", "NB_DOC_DATA"}      # 효능·용법·주의 문서(XML 글) — 세기만
TOP = 12                                                     # 분류 이름은 줄이 많은 것부터 이만큼
# 번호가 없는 줄·한 번호에 저장할 글이 다른 줄은 고르지 않고 뺀다. 뺀 줄이 이보다 많으면(둘 중 하나라도 넘으면) 전체를 멈춘다
HOLD_MAX_ROWS = 20
HOLD_MAX_SHARE = 0.005

# 저장 칸 → 응답 칸. 2027-01-01 probe(실행 53122735372)의 칸 이름. survey 로 채움률·중복을 확인한 뒤 저장한다.
DATASETS: dict[str, dict[str, Any]] = {
    "quasi": {
        "dataset": "15095679",
        "url": "https://apis.data.go.kr/1471000/QdrgPrdtPrmsnInfoService03/getQdrgPrdtPrmsnInfoInq03",
        "key": "item_seq",
        "fields": {"item_seq": "ITEM_SEQ", "item_name": "ITEM_NAME", "entp_name": "ENTP_NAME", "entp_no": "ENTP_NO",
                   "cancel_name": "CANCEL_CODE_NAME", "cancel_date": "CANCEL_DATE", "item_permit_date": "ITEM_PERMIT_DATE",
                   "class_no": "CLASS_NO", "class_name": "CLASS_NO_NAME"},
        "dates": ("cancel_date", "item_permit_date"),
        "labels": ("CANCEL_CODE_NAME", "CLASS_NO_NAME", "PERMIT_KIND_CODE_NM"),
        "firms": {"entp": "ENTP_NAME"},
        "rpc": "mfds_quasi_item_upsert",
        "table": "mfds_quasi_item",
        "show": ("item_seq",),                                   # 뺀 줄 보고에 적는 칸(회사 이름은 적지 않는다)
    },
    "dmf": {
        "dataset": "15057075",
        "url": "https://apis.data.go.kr/1471000/MdcDmfInfoService02/getMdcDmfList02",
        "key": "dmf_no",
        "fields": {"dmf_no": "DMF_PERMIT_NO", "applicant_raw": "ENTP_NAME", "ingr_name": "INGR_KOR_NAME",
                   "maker_name": "MNFCTR_NAME", "maker_country": "MANUF_COUNTRY_CODE_NM", "reg_date_raw": "DMF_PERMIT_DATE"},
        "dates": (),
        "labels": ("MANUF_COUNTRY_CODE_NM", "NOTICE_CODE"),
        # 신청인(ENTP_NAME)이 국내 회사인지: 허가 자료 회사와 업체 키가 같은 수를 제조소(MNFCTR_NAME)와 견준다
        "firms": {"applicant": "ENTP_NAME", "maker": "MNFCTR_NAME"},
        "rpc": "mfds_dmf_upsert",
        "table": "mfds_dmf",
        "show": ("dmf_no", "ingr_name", "reg_date", "maker_country"),   # 신청인·제조소 이름은 적지 않는다
    },
}


def _text(v: Any) -> str | None:
    s = str(v).strip() if v is not None else ""
    return s or None


def _sha(obj: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def to_row(name: str, item: dict[str, Any]) -> dict[str, Any] | None:
    """응답 한 줄 → 저장 한 줄(253 넣기 함수의 칸). 키가 없거나 꼴이 아니면 None."""
    cfg = DATASETS[name]
    row = {k: _text(item.get(src)) for k, src in cfg["fields"].items()}
    for k in cfg["dates"]:
        row[k] = read_date(row[k])
    if name == "quasi":
        if not row["item_seq"] or not re.fullmatch(r"\d{6,12}", row["item_seq"]):
            return None
        row["item_eng_name"] = None
    else:
        if not row["dmf_no"]:
            return None
        row["reg_date"] = read_date(row["reg_date_raw"])
    row["content_sha"] = _sha({k: v for k, v in row.items() if k != cfg["key"]})
    return row


def shown(name: str, item: dict[str, Any]) -> dict[str, Any]:
    """뺀 줄 보고용 — 정해 둔 칸만(회사 이름 없이)."""
    cfg = DATASETS[name]
    src = dict(cfg["fields"], reg_date=cfg["fields"].get("reg_date_raw", ""))
    out = {k: _text(item.get(src[k])) if k in src else None for k in cfg["show"]}
    if "reg_date" in out:
        out["reg_date"] = read_date(out["reg_date"]) or out["reg_date"]
    return out


def fetch_all(name: str, key: str, on_page: Callable[[list[dict[str, Any]]], None], *, get_json: Callable[..., Any] = http_get_json,
              sleep: Callable[[float], None] = time.sleep, delay: float = 0.5, max_pages: int = 0) -> dict[str, int]:
    """1쪽부터 마지막 쪽까지. 빈 쪽·응답 이상은 예외. 반환 {total, received, pages, total_drift}."""
    url = DATASETS[name]["url"]
    page, received, drift = 1, 0, 0
    total: int | None = None
    while True:
        params = {"serviceKey": key, "type": "json", "numOfRows": PAGE_SIZE, "pageNo": page}
        try:
            data = get_json(url, params=params, timeout=90, retries=2)
        except Exception as e:  # noqa: BLE001
            why = auth_reason(str(e))
            if why:
                raise AuthError(why) from None
            raise ApiError(hide(str(e), key)[:200]) from None
        items, t = parse_response(data)        # 코드·거절 까닭은 header(resultCode·resultMsg)에서만 본다
        if total is None:
            total = t
        elif t != total:
            drift += 1
            total = t
        last = max(1, math.ceil(total / PAGE_SIZE)) if total else 1
        if not items and total and page <= last:
            raise Incomplete(f"{page}쪽이 비었다(전체 {total}, 마지막 {last}쪽)")
        received += len(items)
        on_page(items)
        log("INFO", f"{name} {page}/{last}쪽: {len(items)}줄 (전체 {total})")
        if page >= last or (max_pages and page >= max_pages):
            break
        page += 1
        sleep(delay)
    if not total:
        raise Incomplete("전체 0건")
    if received < total and not max_pages:
        raise Incomplete(f"{total}건 가운데 {received}건만 받았다")
    return {"total": total, "received": received, "pages": page, "total_drift": drift}


class Survey:
    """칸 이름과 숫자, 포털 분류 이름만 센다."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.cfg = DATASETS[name]
        self.rows = 0
        self.page = 0
        self.filled: Counter[str] = Counter()
        self.shapes: dict[str, Counter[str]] = defaultdict(Counter)
        self.years: dict[str, Counter[str]] = defaultdict(Counter)
        self.dropped: Counter[str] = Counter()
        self.labels: dict[str, Counter[str]] = defaultdict(Counter)
        self.key_rows: Counter[str] = Counter()
        self.key_pages: dict[str, set[int]] = defaultdict(set)
        self.key_full: dict[str, set[str]] = defaultdict(set)      # 줄 전체 지문(문서 칸 포함)
        self.key_store: dict[str, set[str]] = defaultdict(set)     # 저장 지문(content_sha)
        self.no_key = 0
        self.firm_keys: dict[str, set[str]] = defaultdict(set)
        self.item_seqs: set[str] = set()

    def add(self, items: list[dict[str, Any]]) -> None:
        self.page += 1
        for it in items:
            self.rows += 1
            for k, v in it.items():
                if k in NEVER_READ:
                    self.dropped[k] += 1
                    continue
                s = shape(v)
                self.shapes[k][s] += 1
                if s != "empty":
                    self.filled[k] += 1
                if s in ("date8", "date_iso"):
                    self.years[k][read_date(v)[:4]] += 1
            for k in self.cfg["labels"]:
                self.labels[k][_text(it.get(k)) or "(빈 값)"] += 1
            for role, src in self.cfg["firms"].items():
                fk = entp_key(_text(it.get(src)) or "")
                if fk:
                    self.firm_keys[role].add(fk)
            r = to_row(self.name, it)
            if r is None:
                self.no_key += 1
                continue
            k = r[self.cfg["key"]]
            self.key_rows[k] += 1
            self.key_pages[k].add(self.page)
            self.key_full[k].add(_sha({x: y for x, y in it.items() if x not in NEVER_READ})[:16])
            self.key_store[k].add(r["content_sha"])
            if self.name == "quasi":
                self.item_seqs.add(k)

    def dup(self) -> dict[str, int]:
        many = [k for k, n in self.key_rows.items() if n > 1]
        return {"keys": len(many), "extra_rows": sum(self.key_rows[k] - 1 for k in many),
                "same_rows": sum(1 for k in many if len(self.key_full[k]) == 1),
                "same_stored": sum(1 for k in many if len(self.key_store[k]) == 1),
                "different_stored": sum(1 for k in many if len(self.key_store[k]) > 1),
                "across_pages": sum(1 for k in many if len(self.key_pages[k]) > 1)}

    def report(self, permits: dict[str, tuple[bool, str]] | None) -> dict[str, Any]:
        keys = {}
        for k in sorted(self.shapes):
            keys[k] = {"filled": self.filled[k], "fill_rate": round(self.filled[k] / self.rows, 4) if self.rows else 0,
                       "shape": dict(self.shapes[k])}
            if self.years.get(k):
                keys[k]["years"] = dict(sorted(self.years[k].items()))
        out: dict[str, Any] = {
            "rows": self.rows, "distinct_keys": len(self.key_rows), "no_key": self.no_key, "keys": keys,
            "dropped_keys": sorted(self.dropped), "dup": self.dup(),
            "labels": {k: dict(c.most_common(TOP)) | ({"(그 밖)": sum(c.values()) - sum(n for _x, n in c.most_common(TOP))}
                                                     if len(c) > TOP else {}) for k, c in self.labels.items()},
            "label_kinds": {k: len(c) for k, c in self.labels.items()},
        }
        if permits is not None:
            drug_firms = {fk for _a, fk in permits.values() if fk}
            active_firms = {fk for a, fk in permits.values() if a and fk}
            out["firms"] = {role: {"firms": len(s), "same_key_as_drug_firm": len(s & drug_firms),
                                   "same_key_as_active_drug_firm": len(s & active_firms)} for role, s in self.firm_keys.items()}
            if self.name == "quasi":
                out["item_seq_also_drug_permit"] = len(self.item_seqs & set(permits))
        return out


class Store:
    """PostgREST. 읽기(허가 품목 목록)와 253 함수 호출."""

    def __init__(self, url: str, key: str) -> None:
        import requests
        self._s = requests.Session()
        self._base = url.rstrip("/")
        self._h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def rpc(self, fn: str, body: dict[str, Any]) -> Any:
        resp = self._s.post(f"{self._base}/rest/v1/rpc/{fn}", json=body, headers=self._h, timeout=120)
        if resp.status_code >= 300:
            raise RuntimeError(f"{fn} HTTP {resp.status_code}: {resp.text[:200]}")
        return resp.json() if resp.text else None

    def alive(self, table: str, col: str, keys: list[str]) -> set[str]:
        """저장된 줄 가운데 판에 있는(gone_on 이 빈) 키 — 읽기만."""
        out: set[str] = set()
        for i in range(0, len(keys), 100):
            part = ",".join('"' + k.replace('"', "") + '"' for k in keys[i:i + 100])
            resp = self._s.get(f"{self._base}/rest/v1/{table}", headers=self._h,
                               params={"select": col, col: f"in.({part})", "gone_on": "is.null"}, timeout=60)
            if resp.status_code >= 300:
                raise RuntimeError(f"{table} 읽기 HTTP {resp.status_code}")
            out |= {str(r.get(col)) for r in resp.json()}
        return out

    def permits(self) -> dict[str, tuple[bool, str]]:
        """{품목코드: (정상 여부, 업체 키)} — 읽기만."""
        out: dict[str, tuple[bool, str]] = {}
        step, start = 1000, 0
        while True:
            h = dict(self._h, Range=f"{start}-{start + step - 1}")
            resp = self._s.get(f"{self._base}/rest/v1/mfds_permit_item", headers=h,
                               params={"select": "item_seq,cancel_name,entp_key", "order": "item_seq"}, timeout=60)
            if resp.status_code >= 300:
                raise RuntimeError(f"허가 자료 읽기 HTTP {resp.status_code}")
            rows = resp.json()
            for r in rows:
                out[str(r.get("item_seq"))] = ((r.get("cancel_name") or "").strip() == "정상", str(r.get("entp_key") or ""))
            if len(rows) < step:
                return out
            start += step


def run_one(name: str, args: argparse.Namespace, key: str, *, get_json: Callable[..., Any], store: Store | None,
            permits: dict[str, tuple[bool, str]] | None, sleep: Callable[[float], None], today: date) -> tuple[int, dict[str, Any]]:
    cfg = DATASETS[name]
    out: dict[str, Any] = {"dataset": cfg["dataset"], "ok": False}
    survey = Survey(name)
    rows: dict[str, dict[str, Any]] = {}
    alt: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)   # 한 키에 저장할 글이 다른 줄들(지문 → 줄)
    blank: list[dict[str, Any]] = []                                # 번호가 없는 줄(보고할 칸만)

    def on_page(items: list[dict[str, Any]]) -> None:
        survey.add(items)
        if args.mode == "full":
            for it in items:
                r = to_row(name, it)
                if r is None:
                    blank.append(shown(name, it))
                    continue
                k = r[cfg["key"]]
                first = rows.setdefault(k, r)      # 같은 글이면 어느 줄이든 같다
                if first["content_sha"] != r["content_sha"]:
                    alt[k].setdefault(first["content_sha"], first)
                    alt[k].setdefault(r["content_sha"], r)

    try:
        got = fetch_all(name, key, on_page, get_json=get_json, sleep=sleep, delay=args.delay, max_pages=args.max_pages)
    except (ApiError, Incomplete) as e:
        out["error"] = f"{type(e).__name__}: {hide(str(e), key)[:200]}"
        return 2, out
    out.update(got)
    out["survey"] = survey.report(permits)
    if args.mode == "full":
        # 번호가 없는 줄과, 한 키에 저장할 글이 다른 줄은 모두 뺀다(하나를 고르지 않는다). 나머지만 넣는다.
        held = sorted(alt)
        key_rows = Counter()
        for k in held:
            key_rows[k] = survey.key_rows[k]
        vals = [r for k, r in rows.items() if k not in alt]
        n_held = len(blank) + sum(key_rows.values())
        out["rows"] = {"distinct": len(vals), "no_key": survey.no_key, "conflicting_keys": len(held)}
        if name == "dmf":
            out["rows"]["reg_date_text_only"] = sum(1 for r in vals if r["reg_date_raw"] and not r["reg_date"])
        # 뺀 줄: 키마다 줄 수와 다른 칸의 이름(값은 적지 않는다), 보고 칸은 줄마다
        skip = {"content_sha"}
        out["held"] = {
            "rows": n_held, "no_key_rows": len(blank), "keys": len(held),
            "limit": {"rows": HOLD_MAX_ROWS, "share": HOLD_MAX_SHARE},
            "by_key": [{"key": k, "rows": key_rows[k],
                        "differs": sorted({c for r in alt[k].values() for c in r
                                           if c not in skip and len({str(x.get(c)) for x in alt[k].values()}) > 1}),
                        "shown": [{c: r.get(c) for c in cfg["show"]} for _sha, r in sorted(alt[k].items())]}
                       for k in held],
            "no_key": blank,
        }
        if args.apply:
            if args.max_pages:
                out["error"] = "--max-pages 로 끊은 판은 저장하지 않는다"
                return 2, out
            if n_held > HOLD_MAX_ROWS or n_held > got["received"] * HOLD_MAX_SHARE:
                out["error"] = f"뺄 줄 {n_held}줄 — {HOLD_MAX_ROWS}줄 또는 받은 수의 {HOLD_MAX_SHARE:.1%} 를 넘어 넣기 전에 멈춤"
                return 2, out
            try:
                # 뺀 키 가운데 이미 저장돼 판에 있는 것은 그대로 둔다 — 빠진 것으로 적지 않게 판 닫기의 키에 함께 넣는다
                keep = sorted(store.alive(cfg["table"], cfg["key"], held)) if held else []
            except Exception as e:  # noqa: BLE001
                out["error"] = f"저장된 키 읽기 실패: {mask_service_key(str(e))[:200]}"
                return 2, out
            out["held"]["kept_stored"] = len(keep)
            saved = {"new": 0, "changed": 0, "same": 0, "back": 0, "n_failed": 0}
            try:
                for i in range(0, len(vals), RPC_BATCH):
                    r = store.rpc(cfg["rpc"], {"p_rows": vals[i:i + RPC_BATCH], "p_today": today.isoformat()}) or {}
                    for k in saved:
                        saved[k] += int(r.get(k, 0))
                out["saved"] = saved
                if saved["n_failed"]:
                    out["error"] = f"저장 실패 {saved['n_failed']}줄"
                    return 2, out
                # 받은 키를 함께 보낸다 — 그 밖의 줄만 빠진 것으로 적는다(같은 줄은 다시 쓰지 않는다)
                keys = sorted({r[cfg["key"]] for r in vals} | set(keep))
                out["finish"] = store.rpc("mfds_quasi_dmf_finish", {"p_job": name, "p_today": today.isoformat(),
                                                                    "p_total": got["received"], "p_distinct": len(keys),
                                                                    "p_keys": keys})
            except Exception as e:  # noqa: BLE001
                out["error"] = f"저장 실패: {mask_service_key(str(e))[:200]}"
                return 2, out
    out["ok"] = True
    return 0, out


def run(args: argparse.Namespace, *, get_json: Callable[..., Any] = http_get_json, store: Store | None = None,
        sleep: Callable[[float], None] = time.sleep, today: date | None = None) -> tuple[int, dict[str, Any]]:
    key, key_name = service_key()
    names = list(DATASETS) if args.dataset == "both" else [args.dataset]
    out: dict[str, Any] = {"mode": args.mode, "apply": bool(args.apply), "ok": False, "key_secret": key_name, "datasets": {}}
    if not key:
        out["error"] = "DATA_GO_KR_SERVICE_KEY_2·DATA_GO_KR_SERVICE_KEY 없음"
        return 2, out
    if args.mode == "survey" and args.apply:
        out["error"] = "survey 는 저장하지 않는다"
        return 2, out
    if args.apply and store is None:
        out["error"] = "저장하려면 SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 필요하다"
        return 2, out
    permits = None
    if store is not None:
        try:
            permits = store.permits()
        except Exception as e:  # noqa: BLE001
            out["permits_error"] = str(e)[:120]
    today = today or kst_today()
    code = 0
    for n in names:
        c, o = run_one(n, args, key, get_json=get_json, store=store, permits=permits, sleep=sleep, today=today)
        out["datasets"][n] = o
        code = max(code, c)
    out["ok"] = code == 0
    return code, out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--mode", choices=("survey", "full"), default="survey")
    p.add_argument("--dataset", choices=("both", *DATASETS), default="both")
    p.add_argument("--apply", action="store_true", help="full 일 때만: Supabase 에 저장")
    p.add_argument("--delay", type=float, default=0.5, help="쪽 사이 쉬는 초")
    p.add_argument("--max-pages", type=int, default=0, help="시험용: 이만큼만 받는다(저장 불가)")
    p.add_argument("--out", default="", help="결과 JSON 파일(숫자·칸 이름·분류 이름만)")
    args = p.parse_args(argv)
    url, skey = os.environ.get("SUPABASE_URL", "").strip(), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    store = Store(url, skey) if url and skey else None
    code, out = run(args, store=store)
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
