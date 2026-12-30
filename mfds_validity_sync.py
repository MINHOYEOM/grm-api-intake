#!/usr/bin/env python3
"""식약처 의약품 품목 유효기간 정보 받기 → 245 저장층(mfds_permit_validity).

원천: 공공데이터포털 15111775 DrugPrdlstVldPrdInfoService01 / getDrugPrdlstVldPrdInfoService01.
  포털 명세(12-31)에 요청 칸은 serviceKey·pageNo·numOfRows·type·ENTP_NAME·ITEM_NAME·BIZRNO 뿐이고, 응답 칸 이름은 적혀 있지 않다.
  변경일로 거르는 칸이 없어 날마다 전체를 받는다. 품목기준코드로 허가 자료(222)에 잇는다.

모드:
  survey  저장 없이 전체를 받아 센다: 건수·쪽·서로 다른 품목코드 수, 응답 칸마다 채운 줄 수와 꼴(8자리 날짜·하이픈 날짜·숫자·글자),
          날짜 꼴 칸의 연도 분포, 허가 자료(읽기만)에 있는 품목 수. 칸 이름과 숫자만 찍는다 — 값(회사·제품·번호)은 찍지 않는다.
  full    전체를 받아 --apply 일 때만 저장한다. 끝까지 받고 줄 수가 맞을 때만 판을 닫는다(mfds_permit_validity_finish).

칸 이름(FIELDS): 응답 칸 이름이 명세에 없어 survey 결과로 정한다. 정하지 않은 칸이 있으면 full --apply 는 아무것도 쓰지 않고 멈춘다.
  날짜는 자료에 적힌 값 그대로 읽는다(8자리·하이픈). 허가일로 셈하지 않는다. 날짜로 읽히지 않는 글자는 원문 칸에만 둔다.

조용히 빠지지 않게: 응답 이상·빈 쪽·받은 줄 수 부족이면 exit 2 이고 판을 닫지 않는다(화면은 앞 판 그대로, 2일이 지나면 '확인하지 못함').

지키는 것:
  - BIZRNO(사업자번호) 칸은 읽지 않는다. survey 에도 이름만 남는다(dropped_keys).
  - 서비스 키는 로그·결과 어디에도 남기지 않는다(mask_service_key).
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
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from grm_common import http_get_json, log, mask_service_key

API = "https://apis.data.go.kr/1471000/DrugPrdlstVldPrdInfoService01/getDrugPrdlstVldPrdInfoService01"
PAGE = "https://www.data.go.kr/data/15111775/openapi.do"
PAGE_SIZE = 500
RPC_BATCH = 500
KST = timezone(timedelta(hours=9))
OK_RESULT_CODES = {"00", "0", "000", "INFO-000"}

# 저장 칸 → 응답 칸 이름. None = 아직 survey 로 확인하지 않음(저장 불가).
FIELDS: dict[str, str | None] = {
    "item_seq": None,       # 품목기준코드
    "valid_until": None,    # 품목 유효기간(만료일)
    "renew_due": None,      # 갱신 신청 기한
}
NEVER_READ = {"BIZRNO"}

_DATE8 = re.compile(r"(\d{4})(\d{2})(\d{2})")
_DATE_ISO = re.compile(r"(\d{4})[-./](\d{2})[-./](\d{2})(?:[ T].*)?")


class ApiError(RuntimeError):
    """응답이 정상 꼴이 아니다. 판을 닫지 않는다."""


class Incomplete(RuntimeError):
    """다 받지 못했다. 판을 닫지 않는다."""


def kst_today() -> date:
    return datetime.now(KST).date()


def read_date(v: Any) -> str | None:
    """자료에 적힌 날짜 그대로. '20270331'·'2027-03-31' 만 날짜로 읽는다. 그 밖은 None."""
    s = str(v if v is not None else "").strip()
    m = _DATE8.fullmatch(s) or _DATE_ISO.fullmatch(s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def shape(v: Any) -> str:
    s = str(v if v is not None else "").strip()
    if not s:
        return "empty"
    if _DATE8.fullmatch(s) and read_date(s):
        return "date8"
    if _DATE_ISO.fullmatch(s) and read_date(s):
        return "date_iso"
    if s.isdigit():
        return "digits"
    return "text"


def _text(v: Any) -> str | None:
    s = str(v).strip() if v is not None else ""
    return s or None


def missing_fields() -> list[str]:
    return [k for k, v in FIELDS.items() if not v]


def to_row(item: dict[str, Any]) -> dict[str, Any] | None:
    """응답 한 줄 → 저장 한 줄. 품목코드가 없으면 None. BIZRNO 는 보지 않는다."""
    seq = _text(item.get(FIELDS["item_seq"] or ""))
    if not seq or not re.fullmatch(r"\d{6,12}", seq):
        return None
    vr = _text(item.get(FIELDS["valid_until"] or ""))
    rr = _text(item.get(FIELDS["renew_due"] or ""))
    row = {"item_seq": seq, "valid_until": read_date(vr), "valid_until_raw": vr, "renew_due": read_date(rr), "renew_due_raw": rr}
    row["content_sha"] = hashlib.sha256(json.dumps({k: v for k, v in row.items() if k != "item_seq"}, ensure_ascii=False,
                                                   sort_keys=True).encode("utf-8")).hexdigest()
    return row


def parse_response(data: Any) -> tuple[list[dict[str, Any]], int]:
    """응답 → (줄, totalCount). data.go.kr 은 오류도 HTTP 200 으로 준다 — header.resultCode 와 body 를 본다."""
    if not isinstance(data, dict):
        raise ApiError("응답이 JSON 객체가 아니다")
    root = data.get("response") if isinstance(data.get("response"), dict) else data
    header = root.get("header") if isinstance(root.get("header"), dict) else {}
    code = str(header.get("resultCode") if header.get("resultCode") is not None else "").strip()
    msg = str(header.get("resultMsg") or "")
    if code and code not in OK_RESULT_CODES:
        if code == "03" and "NODATA" in msg.upper():
            return [], 0
        raise ApiError(f"resultCode={code} {mask_service_key(msg)[:80]}")
    body = root.get("body")
    if not isinstance(body, dict):
        raise ApiError("body 없음")
    try:
        total = int(body.get("totalCount"))
    except (TypeError, ValueError):
        raise ApiError("totalCount 없음") from None
    items = body.get("items") or []
    if isinstance(items, dict):
        items = items.get("item") or [items]
        if isinstance(items, dict):
            items = [items]
    if not isinstance(items, list):
        raise ApiError("items 꼴이 아니다")
    # 줄이 {"item": {...}} 로 한 번 더 싸여 오기도 한다
    rows = [i.get("item") if isinstance(i, dict) and isinstance(i.get("item"), dict) and len(i) == 1 else i for i in items]
    return [r for r in rows if isinstance(r, dict)], total


def fetch_all(key: str, on_page: Callable[[list[dict[str, Any]]], None], *, get_json: Callable[..., Any] = http_get_json,
              sleep: Callable[[float], None] = time.sleep, delay: float = 0.5, max_pages: int = 0) -> dict[str, int]:
    """1쪽부터 마지막 쪽까지. 빈 쪽·응답 이상은 예외. 반환 {total, received, pages, total_drift}."""
    page, received, drift = 1, 0, 0
    total: int | None = None
    while True:
        params = {"serviceKey": key, "type": "json", "numOfRows": PAGE_SIZE, "pageNo": page}
        try:
            data = get_json(API, params=params, timeout=90, retries=2)
        except Exception as e:  # noqa: BLE001
            raise ApiError(mask_service_key(str(e))[:200]) from None
        items, t = parse_response(data)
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
        log("INFO", f"유효기간 자료 {page}/{last}쪽: {len(items)}줄 (전체 {total})")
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
    """칸 이름과 숫자만 센다. 값은 쌓지 않는다."""

    def __init__(self) -> None:
        self.rows = 0
        self.filled: Counter[str] = Counter()
        self.shapes: dict[str, Counter[str]] = defaultdict(Counter)
        self.years: dict[str, Counter[str]] = defaultdict(Counter)
        self.dropped: Counter[str] = Counter()
        self.seqs: set[str] = set()

    def add(self, items: list[dict[str, Any]]) -> None:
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
            seq_key = FIELDS["item_seq"] or "ITEM_SEQ"
            seq = _text(it.get(seq_key))
            if seq and re.fullmatch(r"\d{6,12}", seq):
                self.seqs.add(seq)

    def report(self, permits: dict[str, bool] | None) -> dict[str, Any]:
        keys = {k: {"filled": self.filled[k], "fill_rate": round(self.filled[k] / self.rows, 4) if self.rows else 0,
                    "shape": dict(self.shapes[k]), **({"years": dict(sorted(self.years[k].items()))} if self.years[k] else {})}
                for k in sorted(self.shapes)}
        out: dict[str, Any] = {"rows": self.rows, "keys": keys, "dropped_keys": sorted(self.dropped),
                               "fields": dict(FIELDS), "fields_missing": missing_fields(),
                               "distinct_item_seq": len(self.seqs), "item_seq_key": FIELDS["item_seq"] or "ITEM_SEQ"}
        if permits is not None:
            out["permits"] = {"permit_items": len(permits), "in_permits": sum(1 for s in self.seqs if s in permits),
                              "in_permits_active": sum(1 for s in self.seqs if permits.get(s)),
                              "active_without_validity": sum(1 for s, a in permits.items() if a and s not in self.seqs)}
        return out


class Store:
    """PostgREST. 읽기(허가 품목 목록)와 245 함수 호출."""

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

    def permits(self) -> dict[str, bool]:
        """{품목코드: 정상 여부} — 읽기만."""
        out: dict[str, bool] = {}
        step = 1000
        start = 0
        while True:
            h = dict(self._h, Range=f"{start}-{start + step - 1}")
            resp = self._s.get(f"{self._base}/rest/v1/mfds_permit_item", headers=h,
                               params={"select": "item_seq,cancel_name", "order": "item_seq"}, timeout=60)
            if resp.status_code >= 300:
                raise RuntimeError(f"허가 자료 읽기 HTTP {resp.status_code}")
            rows = resp.json()
            for r in rows:
                out[str(r.get("item_seq"))] = (r.get("cancel_name") or "").strip() == "정상"
            if len(rows) < step:
                return out
            start += step


def run(args: argparse.Namespace, *, get_json: Callable[..., Any] = http_get_json, store: Store | None = None,
        sleep: Callable[[float], None] = time.sleep, today: date | None = None) -> tuple[int, dict[str, Any]]:
    key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
    out: dict[str, Any] = {"mode": args.mode, "apply": bool(args.apply), "ok": False, "source": PAGE}
    if not key:
        out["error"] = "DATA_GO_KR_SERVICE_KEY 없음"
        return 2, out
    if args.mode == "survey" and args.apply:
        out["error"] = "survey 는 저장하지 않는다"
        return 2, out
    if args.mode == "full" and args.apply:
        if missing_fields():
            out["error"] = "칸 이름을 아직 정하지 않았다(survey 먼저): " + ", ".join(missing_fields())
            return 2, out
        if store is None:
            out["error"] = "저장하려면 SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 필요하다"
            return 2, out
    today = today or kst_today()
    survey = Survey()
    rows: dict[str, dict[str, Any]] = {}
    no_seq = 0

    def on_page(items: list[dict[str, Any]]) -> None:
        nonlocal no_seq
        survey.add(items)
        if args.mode == "full" and not missing_fields():
            for it in items:
                r = to_row(it)
                if r is None:
                    no_seq += 1
                else:
                    rows[r["item_seq"]] = r

    try:
        got = fetch_all(key, on_page, get_json=get_json, sleep=sleep, delay=args.delay, max_pages=args.max_pages)
    except (ApiError, Incomplete) as e:
        out["error"] = f"{type(e).__name__}: {mask_service_key(str(e))[:200]}"
        return 2, out
    out.update(got)
    permits = None
    if store is not None:
        try:
            permits = store.permits()
        except Exception as e:  # noqa: BLE001
            out["permits_error"] = str(e)[:120]
    out["survey"] = survey.report(permits)
    if args.mode == "full" and not missing_fields():
        vals = list(rows.values())
        out["rows"] = {"distinct": len(vals), "no_item_seq": no_seq,
                       "valid_until_date": sum(1 for r in vals if r["valid_until"]),
                       "valid_until_text_only": sum(1 for r in vals if r["valid_until_raw"] and not r["valid_until"]),
                       "renew_due_date": sum(1 for r in vals if r["renew_due"]),
                       "renew_due_text_only": sum(1 for r in vals if r["renew_due_raw"] and not r["renew_due"]),
                       "renew_due_past": sum(1 for r in vals if r["renew_due"] and r["renew_due"] < today.isoformat()),
                       "renew_after_valid": sum(1 for r in vals if r["renew_due"] and r["valid_until"] and r["renew_due"] > r["valid_until"])}
        if args.apply:
            if args.max_pages:
                out["error"] = "--max-pages 로 끊은 판은 저장하지 않는다"
                return 2, out
            saved = {"new": 0, "changed": 0, "same": 0, "n_failed": 0}
            try:
                for i in range(0, len(vals), RPC_BATCH):
                    r = store.rpc("mfds_permit_validity_upsert", {"p_rows": vals[i:i + RPC_BATCH], "p_today": today.isoformat()}) or {}
                    for k in saved:
                        saved[k] += int(r.get(k, 0))
                out["saved"] = saved
                if saved["n_failed"]:
                    out["error"] = f"저장 실패 {saved['n_failed']}줄"
                    return 2, out
                out["finish"] = store.rpc("mfds_permit_validity_finish", {"p_today": today.isoformat(), "p_total": got["total"],
                                                                         "p_distinct": len(vals)})
            except Exception as e:  # noqa: BLE001
                out["error"] = f"저장 실패: {mask_service_key(str(e))[:200]}"
                return 2, out
    out["ok"] = True
    return 0, out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--mode", choices=("survey", "full"), default="survey")
    p.add_argument("--apply", action="store_true", help="full 일 때만: Supabase 에 저장")
    p.add_argument("--delay", type=float, default=0.5, help="쪽 사이 쉬는 초")
    p.add_argument("--max-pages", type=int, default=0, help="시험용: 이만큼만 받는다(저장 불가)")
    p.add_argument("--out", default="", help="결과 JSON 파일(숫자와 칸 이름만)")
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
