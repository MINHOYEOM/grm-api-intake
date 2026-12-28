#!/usr/bin/env python3
"""식약처 의약품 허가 자료 받기 → 221 저장층(mfds_permit_item·mfds_ingredient_code).

원천: data.go.kr DrugPrdtPrmsnInfoService08 / getDrugPrdtPrmsnDtlInq08 (상세 — 목록 칸 + 첨가제·분량·저장·위탁제조).
실측(2026-12-28, 실행 52248135514):
  - numOfRows=500 한 쪽이 약 7.9MB·4.6초, 전체 42,664품목 → 약 86쪽. 응답 시간 1~40초로 들쭉날쭉 → 쪽마다 이어하기 지점 저장.
  - 변경분: start_change_date/end_change_date 는 **상세에서만** 먹힌다(목록 조회는 무시하고 전체를 돌려준다).
    돌아온 줄이 그 기간 변경분인지 CHANGE_DATE 로 한 번 더 세어 기록한다(창 밖 줄도 저장은 한다 — 지문이 같으면 그대로).
  - entp_name 으로 업체 단위 조회가 된다(정확한 회사 표기로. 앞에 '(주)' 를 붙이면 0건, 줄이면 다른 회사가 섞인다).

모드:
  full   전체 쪽을 차례로(이어하기: mfds_permit_sync_state job='full' 의 next_page). 첫 적재는 --no-record-new.
  delta  --since ~ --until(기본: 지난 성공 끝날-3일 ~ 오늘) 변경분.
  firm   --entp-name 한 회사.
기본은 받기만(dry-run) — 저장은 --apply 와 SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 있을 때만.

지키는 것:
  - BIZRNO(사업자번호)는 행을 만들 때 버린다. 저장·기록·로그 어디에도 남기지 않는다.
  - 효능·용법·주의 문서(EE/UD/NB/PN_DOC_DATA)는 저장하지 않는다(원문 PDF 주소는 DB 함수가 품목코드로 만든다).
  - 서비스 키는 로그에 남기지 않는다(mask_service_key).
  - 식약처가 멈추면 아무것도 지우지 않는다. 화면은 저장된 값과 '기준 시각'(sync_state)을 보여 준다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from grm_common import http_get_json, log, mask_service_key

PERMIT_DTL_API = ("https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08"
                  "/getDrugPrdtPrmsnDtlInq08")
PAGE_SIZE = 500
RPC_BATCH = 250
KST = timezone(timedelta(hours=9))

# 원천 칸 → 저장 칸. 여기 없는 칸(BIZRNO·*_DOC_DATA·CHART·BAR_CODE·TOTAL_CONTENT·INSERT_FILE 등)은 버린다.
FIELD_MAP: dict[str, str] = {
    "ITEM_SEQ": "item_seq", "ITEM_NAME": "item_name", "ITEM_ENG_NAME": "item_eng_name",
    "ENTP_NAME": "entp_name", "ENTP_NO": "entp_no", "ENTP_ENG_NAME": "entp_eng_name",
    "CANCEL_NAME": "cancel_name", "CANCEL_DATE": "cancel_date", "ITEM_PERMIT_DATE": "item_permit_date",
    "CHANGE_DATE": "change_date", "ETC_OTC_CODE": "etc_otc", "PERMIT_KIND_NAME": "permit_kind",
    "INDUTY_TYPE": "induty_type", "MAIN_ITEM_INGR": "main_ingr_raw", "INGR_NAME": "ingr_raw",
    "MATERIAL_NAME": "material_raw", "STORAGE_METHOD": "storage_method", "VALID_TERM": "valid_term",
    "PACK_UNIT": "pack_unit", "CNSGN_MANUF": "cnsgn_manuf", "REEXAM_TARGET": "reexam_target",
    "REEXAM_DATE": "reexam_date", "ATC_CODE": "atc_code", "EDI_CODE": "edi_code",
    "RARE_DRUG_YN": "rare_drug_yn", "MAKE_MATERIAL_FLAG": "make_material_flag",
    "GBN_NAME": "change_history_raw",
}
DATE_FIELDS = {"cancel_date", "item_permit_date", "change_date"}
NEVER_STORE = {"BIZRNO"}

_CODED_RE = re.compile(r"\[(M\d{5,8})\]\s*([^|]*)")
_ENTP_STRIP_RE = re.compile(r"\(주\)|㈜|\(유\)|\(재\)|\(사\)|주식회사|유한회사|유한책임회사|\s+")


def ingr_norm(name: str) -> str:
    """DB 의 mfds_ingr_norm 과 같은 규칙(공백 제거 + 소문자)."""
    return re.sub(r"\s+", "", name or "").lower()


def entp_key(name: str) -> str:
    """업체 키: 법인 표기·공백을 뺀다. '안국약품(주)' → '안국약품'."""
    return _ENTP_STRIP_RE.sub("", name or "")


def parse_coded_list(raw: str) -> list[tuple[str, str]]:
    """'[M040531]젤라틴|[M204045]포비돈K30' → [(M코드, 이름)…]. 같은 코드가 두 번 나오면 첫 것만."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in _CODED_RE.finditer(raw or ""):
        code, name = m.group(1), m.group(2).strip()
        if code in seen:
            continue
        seen.add(code)
        out.append((code, name))
    return out


def _date(v: Any) -> str | None:
    s = re.sub(r"\D", "", str(v or ""))
    if len(s) != 8:
        return None
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:])).isoformat()
    except ValueError:
        return None


def _text(v: Any) -> str | None:
    s = str(v).strip() if v is not None else ""
    return s or None


def to_row(item: dict[str, Any]) -> dict[str, Any] | None:
    """원천 한 줄 → 저장 한 줄. 품목코드·제품명·업체명이 없으면 None(저장하지 않는다)."""
    row: dict[str, Any] = {}
    for src, dst in FIELD_MAP.items():
        v = item.get(src)
        row[dst] = _date(v) if dst in DATE_FIELDS else _text(v)
    if not row["item_seq"] or not re.fullmatch(r"\d{6,12}", row["item_seq"]) \
            or not row["item_name"] or not row["entp_name"]:
        return None
    row["entp_key"] = entp_key(row["entp_name"]) or row["entp_name"]
    row["main_codes"] = [c for c, _n in parse_coded_list(row["main_ingr_raw"] or "")]
    row["ingr_codes"] = [c for c, _n in parse_coded_list(row["ingr_raw"] or "")]
    row["content_sha"] = content_sha(row)
    return row


def content_sha(row: dict[str, Any]) -> str:
    body = {k: row.get(k) for k in sorted(FIELD_MAP.values()) if k != "item_seq"}
    body["entp_key"] = row.get("entp_key")
    body["main_codes"] = row.get("main_codes")
    body["ingr_codes"] = row.get("ingr_codes")
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def code_rows(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    seen: dict[str, str] = {}
    for r in rows:
        for raw in (r.get("main_ingr_raw"), r.get("ingr_raw")):
            for code, name in parse_coded_list(raw or ""):
                if name and code not in seen:
                    seen[code] = name
    return [{"m_code": c, "name_raw": n} for c, n in sorted(seen.items())]


def _items(data: Any) -> tuple[list[dict[str, Any]], int | None]:
    body = (data.get("body") or {}) if isinstance(data, dict) else {}
    items = body.get("items") or []
    if isinstance(items, dict):
        items = items.get("item") or [items]
        if isinstance(items, dict):
            items = [items]
    total = body.get("totalCount")
    try:
        total = int(total) if total is not None else None
    except (TypeError, ValueError):
        total = None
    return [i for i in items if isinstance(i, dict)], total


def fetch_page(key: str, page: int, *, extra: dict[str, str] | None = None,
               get_json: Callable[..., Any] = http_get_json, timeout: int = 90) -> tuple[list[dict], int | None]:
    params = {"serviceKey": key, "type": "json", "numOfRows": PAGE_SIZE, "pageNo": page}
    params.update(extra or {})
    try:
        data = get_json(PERMIT_DTL_API, params=params, timeout=timeout, retries=2)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(mask_service_key(str(e))) from None
    return _items(data)


class Store:
    """PostgREST RPC 로 221 함수 호출. --apply 가 아니면 만들지 않는다."""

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

    def get_state(self, job: str) -> dict[str, Any]:
        resp = self._s.get(f"{self._base}/rest/v1/mfds_permit_sync_state", headers=self._h,
                           params={"job": f"eq.{job}", "select": "state"}, timeout=30)
        rows = resp.json() if resp.status_code < 300 else []
        return (rows[0].get("state") or {}) if rows else {}

    def set_state(self, job: str, state: dict[str, Any]) -> None:
        h = dict(self._h, Prefer="resolution=merge-duplicates")
        resp = self._s.post(f"{self._base}/rest/v1/mfds_permit_sync_state", headers=h,
                            json=[{"job": job, "state": state,
                                   "updated_at": datetime.now(timezone.utc).isoformat()}], timeout=30)
        if resp.status_code >= 300:
            raise RuntimeError(f"sync_state HTTP {resp.status_code}")

    def save(self, rows: list[dict[str, Any]], *, record_new: bool) -> dict[str, int]:
        tot = {"new": 0, "changed": 0, "same": 0, "codes": 0}
        codes = code_rows(rows)
        for i in range(0, len(codes), RPC_BATCH * 4):
            tot["codes"] += int(self.rpc("mfds_ingredient_code_upsert", {"p_rows": codes[i:i + RPC_BATCH * 4]}) or 0)
        for i in range(0, len(rows), RPC_BATCH):
            got = self.rpc("mfds_permit_upsert", {"p_rows": rows[i:i + RPC_BATCH], "p_record_new": record_new}) or {}
            for k in ("new", "changed", "same"):
                tot[k] += int(got.get(k, 0))
        return tot


def summarize(rows: list[dict[str, Any]], window: tuple[str, str] | None = None) -> dict[str, Any]:
    s: dict[str, Any] = {"rows": len(rows)}
    s["status"] = {}
    for r in rows:
        s["status"][r.get("cancel_name") or "(빈 값)"] = s["status"].get(r.get("cancel_name") or "(빈 값)", 0) + 1
    s["with_excipients"] = sum(1 for r in rows if r["ingr_codes"])
    s["with_cnsgn_manuf"] = sum(1 for r in rows if r.get("cnsgn_manuf"))
    s["dup_item_seq"] = len(rows) - len({r["item_seq"] for r in rows})
    if window:
        lo, hi = window
        s["change_date_in_window"] = sum(1 for r in rows if r.get("change_date") and lo <= r["change_date"] <= hi)
        s["change_date_out_of_window"] = s["rows"] - s["change_date_in_window"]
    return s


def run(args: argparse.Namespace, *, get_json: Callable[..., Any] = http_get_json,
        store: Store | None = None, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    key = (os.environ.get("DATA_GO_KR_SERVICE_KEY") or os.environ.get("DATA_GO_KR_KEY") or "").strip()
    if not key:
        raise SystemExit("DATA_GO_KR_SERVICE_KEY 없음")
    today = datetime.now(KST).date()
    extra: dict[str, str] = {}
    window: tuple[str, str] | None = None
    job = args.mode
    start_page = 1
    if args.mode == "firm":
        if not args.entp_name:
            raise SystemExit("--entp-name 필요")
        extra["entp_name"] = args.entp_name
    elif args.mode == "delta":
        until = date.fromisoformat(args.until) if args.until else today
        if args.since:
            since = date.fromisoformat(args.since)
        else:
            last = (store.get_state("delta").get("until") if store else None)
            since = (date.fromisoformat(last) - timedelta(days=3)) if last else until - timedelta(days=7)
        extra["start_change_date"] = since.strftime("%Y%m%d")
        extra["end_change_date"] = until.strftime("%Y%m%d")
        window = (since.isoformat(), until.isoformat())
    elif args.mode == "full" and store and not args.restart:
        start_page = int(store.get_state("full").get("next_page") or 1)

    page = start_page
    total: int | None = None
    all_rows: list[dict[str, Any]] = []
    saved = {"new": 0, "changed": 0, "same": 0, "codes": 0}
    dropped = 0
    pages_done = 0
    while True:
        items, t = fetch_page(key, page, extra=extra, get_json=get_json)
        total = t if t is not None else total
        rows = []
        for it in items:
            r = to_row(it)
            if r is None:
                dropped += 1
            else:
                rows.append(r)
        all_rows.extend(rows)
        if store and rows:
            got = store.save(rows, record_new=not args.no_record_new)
            for k in saved:
                saved[k] += got[k]
        pages_done += 1
        log("INFO", f"허가 자료 {args.mode} {page}쪽: {len(items)}줄 (전체 {total})")
        last_page = (not items) or (total is not None and page * PAGE_SIZE >= total)
        if store and args.mode == "full":
            store.set_state("full", {"next_page": 1 if last_page else page + 1, "total": total,
                                     "at": datetime.now(timezone.utc).isoformat()})
        if last_page or (args.max_pages and pages_done >= args.max_pages):
            break
        page += 1
        sleep(args.delay)
    out = {"mode": args.mode, "pages": pages_done, "total": total, "dropped_no_key_fields": dropped,
           "summary": summarize(all_rows, window), "saved": saved if store else None,
           "complete": (total is not None and page * PAGE_SIZE >= total) or not total}
    if store and args.mode == "delta" and window:
        store.set_state("delta", {"since": window[0], "until": window[1], "rows": len(all_rows),
                                  "at": datetime.now(timezone.utc).isoformat()})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mode", choices=("full", "delta", "firm"), required=True)
    ap.add_argument("--entp-name", default="")
    ap.add_argument("--since", default="")
    ap.add_argument("--until", default="")
    ap.add_argument("--max-pages", type=int, default=0)
    ap.add_argument("--delay", type=float, default=2.0)
    ap.add_argument("--restart", action="store_true", help="full: 이어하기 지점을 무시하고 1쪽부터")
    ap.add_argument("--no-record-new", action="store_true", help="첫 전체 적재: 새 품목을 change 에 남기지 않는다")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    store = None
    if args.apply:
        from grm_cli import resolve_supabase_service_credentials
        cred = resolve_supabase_service_credentials(args)
        if not cred:
            raise SystemExit("--apply 인데 SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY 없음")
        store = Store(*cred)
    res = run(args, store=store)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
