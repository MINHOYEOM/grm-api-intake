#!/usr/bin/env python3
"""식약처 의약품 허가 자료 받기 → 222 저장층(mfds_permit_item·mfds_ingredient_code).

원천: data.go.kr DrugPrdtPrmsnInfoService08 / getDrugPrdtPrmsnDtlInq08 (상세 — 목록 칸 + 첨가제·분량·저장·위탁제조).
실측(2026-12-28, 실행 52248135514):
  - numOfRows=500 한 쪽이 약 7.9MB·4.6초, 전체 42,664품목 → 약 86쪽. 응답 시간 1~40초로 들쭉날쭉 → 쪽마다 이어하기 지점 저장.
  - 변경분: start_change_date/end_change_date 는 **상세에서만** 먹힌다(목록 조회는 무시하고 전체를 돌려준다).
    돌아온 줄이 그 기간 변경분인지 CHANGE_DATE 로 한 번 더 세어 기록한다(창 밖 줄도 저장은 한다 — 지문이 같으면 그대로).
  - entp_name 으로 업체 단위 조회가 된다(정확한 회사 표기로. 앞에 '(주)' 를 붙이면 0건, 줄이면 다른 회사가 섞인다).

모드:
  full    전체 쪽을 차례로(이어하기: sync_state job='full' 의 next_page·started_on). 첫 적재는 --no-record-new.
          끝나면 이번 판에서 본 서로 다른 품목코드 수를 total 과 맞춘다(모자라면 실패, 다음 판은 1쪽부터).
          매달 한 번 돌리면 delta 가 놓친 변경 수(missed_by_delta)가 남는다 — CHANGE_DATE 가 안 바뀌는 변경(취하 등) 대조.
  delta   --since ~ --until(기본: 지난 성공 끝날-3일 ~ 오늘) 변경분. 첫 delta 는 첫 full 을 시작한 날의 3일 전부터.
  firm    --entp-name 한 회사.
  survey  저장 없이 전체를 받아 길이·날짜·코드 형식·중복·업체 수·카보머류 코드를 센다(--out 에 결과, 로그엔 숫자만).
  signals 회원 시그널 정본(web/data/mfds_reevaluation_notices.json·mfds_member_signal_ingredients.json)을
          224 mfds_member_signal_load 로 넣는다. 식약처에 묻지 않는다. 기본은 미리보기(넣을 시그널 id·대상 줄 수·지문).
          --apply 면 넣고 표에서 다시 센 줄 수·지문을 정본과 견줘 한 줄로 찍는다(회원 표는 읽지 않는다).
          정본에 없는 시그널이 표에 있거나 대상 줄이 줄면 DB 함수가 아무것도 바꾸지 않고 멈춘다. 두 번 돌려도 같다.
  volume  저장 없이 허가 자료 전체를 받고 raw_signals 를 GET 으로만 읽어, 회사 크기 칸별 시그널 수를 센다
          (mfds_signal_volume). 숫자만 찍고 파일을 쓰지 않는다. --apply 금지.
기본은 받기만(dry-run) — 저장은 --apply 와 SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 있을 때만(survey 는 저장 불가).

조용히 빠지지 않게(실패면 이어하기 지점·성공 기록을 옮기지 않는다):
  - 응답의 resultCode 가 정상이 아니거나 body·totalCount 가 없으면 실패(PermitApiError).
  - 마지막 쪽 전에 빈 쪽이 오면 실패. 받은 줄 수가 total 보다 적으면 실패. --max-pages 로 끊긴 delta 는 실패.
  - 저장 함수가 줄 단위로 실패를 돌려주면(failed) 그 판은 실패로 끝낸다.

지키는 것:
  - BIZRNO(사업자번호)는 행을 만들 때 버린다. 저장·기록·로그·survey 결과 어디에도 남기지 않는다.
  - 효능·용법·주의 문서(EE/UD/NB/PN_DOC_DATA)는 저장하지 않는다(원문 PDF 주소는 DB 함수가 품목코드로 만든다).
  - 서비스 키는 로그에 남기지 않는다(mask_service_key).
  - 식약처가 멈추면 아무것도 지우지 않는다. 화면은 저장된 값과 '기준 시각'(sync_state delta.last_ok)을 보여 준다.
  - 날짜는 한국 날짜로 DB 함수에 넘긴다(p_today).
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
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from grm_common import http_get_json, log, mask_service_key

PERMIT_DTL_API = ("https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08"
                  "/getDrugPrdtPrmsnDtlInq08")
# 같은 서비스의 목록 조회(volume 대조에만 쓴다). 오퍼레이션 이름은 포털 명세에 영문으로 적혀 있지 않아
# 상세(…DtlInq08)와 같은 짜임으로 부르고, 응답이 정상 꼴이 아니면 'list_error' 로만 센다.
PERMIT_LIST_API = ("https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08"
                   "/getDrugPrdtPrmsnInq08")
PAGE_SIZE = 500
RPC_BATCH = 250
KST = timezone(timedelta(hours=9))
OK_RESULT_CODES = {"00", "0", "000", "INFO-000"}

# 원천 칸 → 저장 칸. 여기 없는 칸(BIZRNO·*_DOC_DATA·BAR_CODE·TOTAL_CONTENT·INSERT_FILE 등)은 버린다.
# INSERT_FILE 은 실제 PDF 유무와 맞지 않아(칸에 주소가 있는데 404, 비었는데 열림) 싣지 않는다.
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
    "GBN_NAME": "change_history_raw", "MAIN_INGR_ENG": "main_ingr_eng", "CHART": "chart",
}
DATE_FIELDS = {"cancel_date", "item_permit_date", "change_date"}
NEVER_STORE = {"BIZRNO"}
DERIVED_FIELDS = ("entp_key", "main_codes", "main_uncoded", "ingr_codes", "ingr_uncoded")

_CODED_RE = re.compile(r"\[(M\d{5,8})\]\s*([^|]*)")
_ANY_BRACKET_RE = re.compile(r"^\s*\[([^\]]*)\]")
_ENTP_STRIP_RE = re.compile(r"\(주\)|㈜|\(유\)|\(재\)|\(사\)|주식회사|유한회사|유한책임회사|\s+")
CARBOMER_RE = re.compile(r"카보머|카르보머|카보폴|카르복시비닐|carbomer|carbopol|carboxyvinyl", re.I)


class PermitApiError(RuntimeError):
    """식약처 응답이 정상 꼴이 아니다(오류 코드·body 없음·totalCount 없음). 지점을 옮기지 않는다."""


class SyncIncomplete(RuntimeError):
    """다 받지 못했다(빈 쪽·줄 수 부족·끊김). 지점을 옮기지 않는다."""


def ingr_norm(name: str) -> str:
    """DB 의 mfds_ingr_norm 과 같은 규칙(공백 제거 + 소문자)."""
    return re.sub(r"\s+", "", name or "").lower()


def entp_key(name: str) -> str:
    """업체 키: 법인 표기·공백을 뺀다. '안국약품(주)' → '안국약품'. DB 의 mfds_entp_key 와 같은 규칙."""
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


def parse_uncoded(raw: str) -> list[str]:
    """코드 없이 이름만 온 조각 → 정규화 이름(중복 제거). 배열에서 성분이 빠지지 않게."""
    out: list[str] = []
    for piece in (raw or "").split("|"):
        if _ANY_BRACKET_RE.match(piece):
            continue
        n = ingr_norm(piece)
        if n and n not in out:
            out.append(n)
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
    row["main_uncoded"] = parse_uncoded(row["main_ingr_raw"] or "")
    row["ingr_codes"] = [c for c, _n in parse_coded_list(row["ingr_raw"] or "")]
    row["ingr_uncoded"] = parse_uncoded(row["ingr_raw"] or "")
    row["content_sha"] = content_sha(row)
    return row


def content_sha(row: dict[str, Any]) -> str:
    body = {k: row.get(k) for k in sorted(FIELD_MAP.values()) if k != "item_seq"}
    for k in DERIVED_FIELDS:
        body[k] = row.get(k)
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def code_rows(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    seen: dict[str, str] = {}
    for r in rows:
        for raw in (r.get("main_ingr_raw"), r.get("ingr_raw")):
            for code, name in parse_coded_list(raw or ""):
                if name and code not in seen:
                    seen[code] = name
    return [{"m_code": c, "name_raw": n} for c, n in sorted(seen.items())]


def parse_response(data: Any) -> tuple[list[dict[str, Any]], int]:
    """응답 → (줄, totalCount). 정상 꼴이 아니면 PermitApiError.

    data.go.kr 은 오류도 HTTP 200 + 정상 꼴 JSON 으로 준다(header.resultCode ≠ 00, body 없음).
    그대로 0줄로 읽으면 '마지막 쪽'으로 끝나고 지점이 앞으로 간다 — 그 기간 변경분을 영영 놓친다.
    """
    if not isinstance(data, dict):
        raise PermitApiError("응답이 JSON 객체가 아니다")
    root = data.get("response") if isinstance(data.get("response"), dict) else data
    header = root.get("header") if isinstance(root.get("header"), dict) else {}
    code = str(header.get("resultCode") if header.get("resultCode") is not None else "").strip()
    msg = str(header.get("resultMsg") or "")
    body = root.get("body")
    if code and code not in OK_RESULT_CODES:
        if code == "03" and "NODATA" in msg.upper():
            return [], 0          # 조회 결과 없음 — 정상 0건
        raise PermitApiError(f"resultCode={code} {mask_service_key(msg)[:80]}")
    if not isinstance(body, dict):
        raise PermitApiError("body 없음")
    total_raw = body.get("totalCount")
    try:
        total = int(total_raw)
    except (TypeError, ValueError):
        raise PermitApiError("totalCount 없음") from None
    items = body.get("items") or []
    if isinstance(items, dict):
        items = items.get("item") or [items]
        if isinstance(items, dict):
            items = [items]
    if not isinstance(items, list):
        raise PermitApiError("items 꼴이 아니다")
    return [i for i in items if isinstance(i, dict)], total


def fetch_page(key: str, page: int, *, extra: dict[str, str] | None = None,
               get_json: Callable[..., Any] = http_get_json, timeout: int = 90) -> tuple[list[dict], int]:
    params = {"serviceKey": key, "type": "json", "numOfRows": PAGE_SIZE, "pageNo": page}
    params.update(extra or {})
    try:
        data = get_json(PERMIT_DTL_API, params=params, timeout=timeout, retries=2)
    except Exception as e:  # noqa: BLE001
        raise PermitApiError(mask_service_key(str(e))) from None
    return parse_response(data)


def fetch_all(key: str, *, extra: dict[str, str] | None, start_page: int, max_pages: int,
              on_page: Callable[[int, list[dict], int], None], get_json: Callable[..., Any],
              sleep: Callable[[float], None], delay: float) -> dict[str, Any]:
    """start_page 부터 마지막 쪽까지. 반환 {complete, pages, received, total, total_drift, last_page}.

    complete=False 는 --max-pages 로 끊긴 경우뿐이다. 빈 쪽·응답 이상은 예외로 끝난다(지점 그대로).
    """
    page, pages, received = start_page, 0, 0
    total: int | None = None
    drift = 0
    while True:
        items, t = fetch_page(key, page, extra=extra, get_json=get_json)
        if total is None:
            total = t
        elif t != total:
            drift += 1             # 받는 동안 품목 수가 바뀌었다 — 쪽이 밀릴 수 있다(끝 대조가 잡는다)
            total = t
        last = max(1, math.ceil(total / PAGE_SIZE)) if total else 1
        if not items and total and page <= last:
            raise SyncIncomplete(f"{page}쪽이 비었다(전체 {total}, 마지막 {last}쪽)")
        received += len(items)
        on_page(page, items, total)
        pages += 1
        log("INFO", f"허가 자료 {page}/{last}쪽: {len(items)}줄 (전체 {total})")
        if page >= last:
            return {"complete": True, "pages": pages, "received": received, "total": total,
                    "total_drift": drift, "last_page": page}
        if max_pages and pages >= max_pages:
            return {"complete": False, "pages": pages, "received": received, "total": total,
                    "total_drift": drift, "last_page": page}
        page += 1
        sleep(delay)


class Store:
    """PostgREST RPC 로 222 함수 호출. --apply 가 아니면 만들지 않는다."""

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
        if resp.status_code >= 300:
            raise RuntimeError(f"sync_state 읽기 HTTP {resp.status_code}")
        rows = resp.json()
        return (rows[0].get("state") or {}) if rows else {}

    def set_state(self, job: str, state: dict[str, Any]) -> None:
        h = dict(self._h, Prefer="resolution=merge-duplicates")
        resp = self._s.post(f"{self._base}/rest/v1/mfds_permit_sync_state", headers=h,
                            json=[{"job": job, "state": state,
                                   "updated_at": datetime.now(timezone.utc).isoformat()}], timeout=30)
        if resp.status_code >= 300:
            raise RuntimeError(f"sync_state HTTP {resp.status_code}")

    def seen_since(self, since: str) -> int:
        return int(self.rpc("mfds_permit_seen_since", {"p_since": since}) or 0)

    def save(self, rows: list[dict[str, Any]], *, record_new: bool, today: str) -> dict[str, Any]:
        tot: dict[str, Any] = {"new": 0, "changed": 0, "same": 0, "codes": 0, "n_failed": 0, "failed": [],
                               "failed_why": []}
        codes = code_rows(rows)
        for i in range(0, len(codes), RPC_BATCH * 4):
            tot["codes"] += int(self.rpc("mfds_ingredient_code_upsert",
                                         {"p_rows": codes[i:i + RPC_BATCH * 4], "p_today": today}) or 0)
        for i in range(0, len(rows), RPC_BATCH):
            got = self.rpc("mfds_permit_upsert", {"p_rows": rows[i:i + RPC_BATCH],
                                                  "p_record_new": record_new, "p_today": today}) or {}
            for k in ("new", "changed", "same", "n_failed"):
                tot[k] += int(got.get(k, 0))
            tot["failed"] = (tot["failed"] + list(got.get("failed") or []))[:50]
            tot["failed_why"] = (tot["failed_why"] + list(got.get("failed_why") or []))[:50]
        return tot


def _add_saved(acc: dict[str, Any], got: dict[str, Any]) -> None:
    for k in ("new", "changed", "same", "codes", "n_failed"):
        acc[k] = acc.get(k, 0) + int(got.get(k, 0))
    acc["failed"] = (acc.get("failed", []) + list(got.get("failed") or []))[:50]
    acc["failed_why"] = (acc.get("failed_why", []) + list(got.get("failed_why") or []))[:50]


def _reeval_watch() -> dict[str, str]:
    """재평가 공고 대상 품목코드(web/data/mfds_reevaluation_notices.json). 파일이 없으면 빈 값."""
    try:
        import mfds_reeval
        return mfds_reeval.watch_codes(mfds_reeval.load())
    except (ImportError, OSError, ValueError, KeyError):
        return {}


class Survey:
    """저장 없이 전체를 받아 센다. 원천 줄은 쪽마다 버린다(문서 칸 때문에 쌓으면 수백 MB). BIZRNO 는 보지 않는다."""

    LEN_FIELDS = ("item_name", "entp_name", "main_ingr_raw", "ingr_raw", "material_raw", "change_history_raw",
                  "storage_method", "pack_unit", "cnsgn_manuf")

    def __init__(self, watch: dict[str, str] | None = None) -> None:
        # watch: 품목코드 → 공고 id(재평가 공고 대상). 허가 전체 자료에 있는지·상태별로 센다.
        self.watch = watch or {}
        self.watch_seen: dict[str, str] = {}             # 품목코드 → cancel_name
        self.received = 0
        self.dropped = 0
        self.seqs: dict[str, int] = {}
        self.max_len: dict[str, int] = {f: 0 for f in self.LEN_FIELDS}
        self.over: dict[str, dict[str, int]] = {f: {"300": 0, "500": 0, "1000": 0} for f in self.LEN_FIELDS}
        self.bad_date: dict[str, int] = {f: 0 for f in sorted(DATE_FIELDS)}
        self.pieces = {"main": {"coded": 0, "uncoded": 0, "bad_code": 0},
                       "ingr": {"coded": 0, "uncoded": 0, "bad_code": 0}}
        self.status: dict[str, int] = {}
        self.firm_nos: dict[str, dict[str, int]] = {}     # entp_key → {entp_no 또는 '' → 품목 수}
        self.no_keys: dict[str, set[str]] = {}            # entp_no → {entp_key}
        self.carbomer: dict[str, dict[str, Any]] = {}     # m_code 또는 '(코드 없음)' → {names, items}

    def add(self, items: list[dict[str, Any]]) -> None:
        src_of = {v: k for k, v in FIELD_MAP.items()}
        for it in items:
            self.received += 1
            row = to_row(it)
            if row is None:
                self.dropped += 1
                continue
            self.seqs[row["item_seq"]] = self.seqs.get(row["item_seq"], 0) + 1
            if row["item_seq"] in self.watch:
                self.watch_seen[row["item_seq"]] = row.get("cancel_name") or "(빈 값)"
            for f in self.LEN_FIELDS:
                n = len(row.get(f) or "")
                self.max_len[f] = max(self.max_len[f], n)
                for lim in (300, 500, 1000):
                    if n > lim:
                        self.over[f][str(lim)] += 1
            for f in DATE_FIELDS:
                if _text(it.get(src_of[f])) and row[f] is None:
                    self.bad_date[f] += 1
            for kind, raw in (("main", row.get("main_ingr_raw")), ("ingr", row.get("ingr_raw"))):
                for piece in (raw or "").split("|"):
                    if not piece.strip():
                        continue
                    m = _ANY_BRACKET_RE.match(piece)
                    if not m:
                        self.pieces[kind]["uncoded"] += 1
                    elif re.fullmatch(r"M\d{5,8}", m.group(1)):
                        self.pieces[kind]["coded"] += 1
                    else:
                        self.pieces[kind]["bad_code"] += 1
            st = row.get("cancel_name") or "(빈 값)"
            self.status[st] = self.status.get(st, 0) + 1
            no = row.get("entp_no") or ""
            fn = self.firm_nos.setdefault(row["entp_key"], {})
            fn[no] = fn.get(no, 0) + 1
            if no:
                self.no_keys.setdefault(no, set()).add(row["entp_key"])
            coded = parse_coded_list(row.get("ingr_raw") or "") + parse_coded_list(row.get("main_ingr_raw") or "")
            for code, name in coded:
                if CARBOMER_RE.search(name):
                    c = self.carbomer.setdefault(code, {"names": [], "items": 0})
                    if name not in c["names"]:
                        c["names"].append(name)
                    c["items"] += 1
            for n in parse_uncoded(row.get("ingr_raw") or ""):
                if CARBOMER_RE.search(n):
                    c = self.carbomer.setdefault("(코드 없음)", {"names": [], "items": 0})
                    if n not in c["names"] and len(c["names"]) < 30:
                        c["names"].append(n)
                    c["items"] += 1

    def numbers(self) -> dict[str, Any]:
        """로그에 남겨도 되는 숫자만."""
        multi = [k for k, v in self.firm_nos.items() if len([n for n in v if n]) >= 2]
        return {
            "received": self.received, "dropped_no_key_fields": self.dropped,
            "distinct_item_seq": len(self.seqs), "dup_item_seq": sum(1 for n in self.seqs.values() if n > 1),
            "firms_entp_key": len(self.firm_nos),
            "firms_key_no_pairs": sum(len(v) for v in self.firm_nos.values()),
            "items_empty_entp_no": sum(v.get("", 0) for v in self.firm_nos.values()),
            "firms_with_empty_entp_no": sum(1 for v in self.firm_nos.values() if "" in v),
            "firms_only_empty_entp_no": sum(1 for v in self.firm_nos.values() if set(v) == {""}),
            "firms_multi_entp_no": len(multi),
            "max_entp_no_per_firm": max((len([n for n in v if n]) for v in self.firm_nos.values()), default=0),
            "entp_no_on_multi_keys": sum(1 for v in self.no_keys.values() if len(v) >= 2),
            "max_len": self.max_len, "over_len": self.over, "bad_date": self.bad_date,
            "ingredient_pieces": self.pieces, "status": self.status,
            "carbomer_codes": len([c for c in self.carbomer if c != "(코드 없음)"]),
            "watch": self._watch_numbers(),
        }

    def _watch_numbers(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for seq, nid in self.watch.items():
            w = out.setdefault(nid, {"targets": 0, "found": 0, "missing": 0, "status": {}})
            w["targets"] += 1
            st = self.watch_seen.get(seq)
            if st is None:
                w["missing"] += 1
            else:
                w["found"] += 1
                w["status"][st] = w["status"].get(st, 0) + 1
        return out

    def report(self) -> dict[str, Any]:
        """--out 파일용: 숫자 + 예시(공개 업체명·성분명). 사업자번호는 애초에 읽지 않는다."""
        multi = sorted(((k, v) for k, v in self.firm_nos.items() if len([n for n in v if n]) >= 2),
                       key=lambda kv: -sum(kv[1].values()))
        empty = sorted(((k, v[""]) for k, v in self.firm_nos.items() if "" in v), key=lambda kv: -kv[1])
        return {
            "numbers": self.numbers(),
            "examples_multi_entp_no": [{"entp_key": k, "numbers": len([n for n in v if n]),
                                        "items_by_no": sorted(v.values(), reverse=True)} for k, v in multi[:30]],
            "examples_empty_entp_no": [{"entp_key": k, "items": n} for k, n in empty[:30]],
            "examples_entp_no_on_multi_keys": [sorted(v) for v in self.no_keys.values() if len(v) >= 2][:30],
            "dup_item_seq_examples": [s for s, n in self.seqs.items() if n > 1][:30],
            "carbomer": {k: v for k, v in sorted(self.carbomer.items())},
            "watch_missing": sorted(s for s in self.watch if s not in self.watch_seen),
            "watch_not_active": sorted(s for s, st in self.watch_seen.items() if st != "정상"),
        }


def summarize(rows: list[dict[str, Any]], window: tuple[str, str] | None = None) -> dict[str, Any]:
    s: dict[str, Any] = {"rows": len(rows)}
    s["status"] = {}
    for r in rows:
        s["status"][r.get("cancel_name") or "(빈 값)"] = s["status"].get(r.get("cancel_name") or "(빈 값)", 0) + 1
    s["with_excipients"] = sum(1 for r in rows if r["ingr_codes"] or r["ingr_uncoded"])
    s["with_uncoded_excipients"] = sum(1 for r in rows if r["ingr_uncoded"])
    s["with_cnsgn_manuf"] = sum(1 for r in rows if r.get("cnsgn_manuf"))
    s["dup_item_seq"] = len(rows) - len({r["item_seq"] for r in rows})
    if window:
        lo, hi = window
        s["change_date_in_window"] = sum(1 for r in rows if r.get("change_date") and lo <= r["change_date"] <= hi)
        s["change_date_out_of_window"] = s["rows"] - s["change_date_in_window"]
    return s


def _failed_list(saved: dict[str, Any]) -> list[dict[str, Any]]:
    """저장 실패 줄: 품목코드와 까닭(SQLSTATE·제약·칸 이름). 222 가 까닭을 주지 않던 판이면 품목코드만."""
    why = {w.get("item_seq"): w for w in saved.get("failed_why") or []}
    return [dict(why.get(s) or {"item_seq": s}) for s in saved.get("failed") or []][:50]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run(args: argparse.Namespace, *, get_json: Callable[..., Any] = http_get_json,
        store: Store | None = None, sleep: Callable[[float], None] = time.sleep,
        today: date | None = None) -> dict[str, Any]:
    key = (os.environ.get("DATA_GO_KR_SERVICE_KEY") or os.environ.get("DATA_GO_KR_KEY") or "").strip()
    if not key:
        raise SystemExit("DATA_GO_KR_SERVICE_KEY 없음")
    if args.mode == "survey" and store:
        raise SystemExit("survey 는 저장하지 않는다(--apply 금지)")
    today = today or datetime.now(KST).date()
    extra: dict[str, str] = {}
    window: tuple[str, str] | None = None
    start_page = 1
    full_state: dict[str, Any] = {}
    started_on = today.isoformat()
    if args.mode == "firm":
        if not args.entp_name:
            raise SystemExit("--entp-name 필요")
        extra["entp_name"] = args.entp_name
    elif args.mode == "delta":
        until = date.fromisoformat(args.until) if args.until else today
        if args.since:
            since = date.fromisoformat(args.since)
        else:
            last = ((store.get_state("delta").get("last_ok") or {}).get("until") if store else None)
            since = (date.fromisoformat(last) - timedelta(days=3)) if last else until - timedelta(days=7)
        extra["start_change_date"] = since.strftime("%Y%m%d")
        extra["end_change_date"] = until.strftime("%Y%m%d")
        window = (since.isoformat(), until.isoformat())
    elif args.mode == "full" and store:
        full_state = store.get_state("full")
        if not args.restart and full_state.get("started_on") and int(full_state.get("next_page") or 1) > 1:
            start_page = int(full_state["next_page"])
            started_on = full_state["started_on"]

    rows_kept: list[dict[str, Any]] = []
    seen: set[str] = set()
    saved: dict[str, Any] = {"new": 0, "changed": 0, "same": 0, "codes": 0, "n_failed": 0, "failed": [],
                             "failed_why": []}
    dropped = 0
    survey = Survey(_reeval_watch()) if args.mode == "survey" else None

    def on_page(page: int, items: list[dict], total: int) -> None:
        nonlocal dropped
        if survey:
            survey.add(items)
            return
        rows = []
        for it in items:
            r = to_row(it)
            if r is None:
                dropped += 1
            else:
                rows.append(r)
                seen.add(r["item_seq"])
        if args.mode != "full":
            rows_kept.extend(rows)
        if store and rows:
            _add_saved(saved, store.save(rows, record_new=not args.no_record_new, today=today.isoformat()))
        if store and args.mode == "full":
            store.set_state("full", dict(full_state, next_page=page + 1, started_on=started_on,
                                         total=total, at=_now()))

    out: dict[str, Any] = {"mode": args.mode, "ok": False, "start_page": start_page}
    try:
        res = fetch_all(key, extra=extra, start_page=start_page, max_pages=args.max_pages, on_page=on_page,
                        get_json=get_json, sleep=sleep, delay=args.delay)
    except (PermitApiError, SyncIncomplete) as e:
        out.update({"error": f"{type(e).__name__}: {e}", "saved": saved if store else None})
        if store and args.mode in ("delta", "full"):
            prev = store.get_state(args.mode)
            store.set_state(args.mode, dict(prev, last_run={"ok": False, "error": out["error"][:200], "at": _now()}))
        return out
    out.update({k: res[k] for k in ("pages", "received", "total", "total_drift", "complete")})
    out["dropped_no_key_fields"] = dropped
    out["saved"] = saved if store else None

    if survey:
        out["survey"] = survey.numbers()
        out["_report"] = survey.report()
        out["ok"] = res["complete"] and survey.received >= res["total"]
        return out

    problems: list[str] = []
    if not res["complete"]:
        problems.append(f"--max-pages 로 끊김({res['pages']}쪽)")
    if args.mode != "full" and res["received"] < res["total"]:
        problems.append(f"받은 줄 {res['received']} < 전체 {res['total']}")
    if saved["n_failed"]:
        problems.append(f"저장 실패 {saved['n_failed']}줄")

    if args.mode == "full" and res["complete"]:
        distinct = store.seen_since(started_on) if (store and start_page > 1) else len(seen)
        out["distinct_item_seq"] = distinct
        if distinct < res["total"]:
            problems.append(f"서로 다른 품목코드 {distinct} < 전체 {res['total']}")
    if args.mode != "full":
        out["summary"] = summarize(rows_kept, window)

    out["ok"] = not problems
    if problems:
        out["error"] = "SyncIncomplete: " + "; ".join(problems)
    if not store:
        return out

    if args.mode == "delta":
        st = store.get_state("delta")
        if out["ok"]:
            st = dict(st, last_ok={"since": window[0], "until": window[1], "rows": res["received"],
                                   "total": res["total"], "at": _now()})
        st["last_run"] = {"ok": out["ok"], "error": out.get("error", "")[:200], "at": _now(),
                          **({"failed": _failed_list(saved)} if saved["n_failed"] else {})}
        store.set_state("delta", st)
    elif args.mode == "full" and res["complete"]:
        # 다 받았으면(성공이든 대조 실패든) 다음 판은 1쪽부터 새로.
        missed = None if args.no_record_new else saved["new"] + saved["changed"]
        result = {"ok": out["ok"], "started_on": started_on, "finished_at": _now(), "total": res["total"],
                  "distinct": out.get("distinct_item_seq"), "total_drift": res["total_drift"],
                  "missed_by_delta": missed, "error": out.get("error", "")[:200],
                  **({"failed": _failed_list(saved)} if saved["n_failed"] else {})}
        st = {k: v for k, v in full_state.items() if k not in ("next_page", "started_on")}
        st.update(next_page=1, started_on=None, last_run=result)
        if out["ok"]:
            st["last_ok"] = result
            delta = store.get_state("delta")
            if not (delta.get("last_ok") or {}).get("until"):
                # 첫 delta 는 full 을 시작한 날의 3일 전부터(since = until-3).
                store.set_state("delta", dict(delta, last_ok={"since": None, "until": started_on,
                                                              "seeded_from_full": True, "at": _now()}))
        store.set_state("full", st)
        out["missed_by_delta"] = missed
    return out


def _short_id(sid: str) -> str:
    return sid.rsplit(":", 1)[-1]


def run_signals(store: Store | None) -> dict[str, Any]:
    """정본 → 224 시그널 표. 출력에는 시그널 id·줄 수·지문만(업체·제품 이름은 싣지 않는다)."""
    import mfds_reeval as rv
    p = rv.payload()
    want = {e["signal"]["id"]: (len(e["targets"]), e["signal"]["fingerprint"]) for e in p}
    rows = " ".join(f"{_short_id(i)}={n}" for i, (n, _) in sorted(want.items()))
    out: dict[str, Any] = {"mode": "signals", "apply": bool(store), "signals": len(want),
                           "rows": sum(n for n, _ in want.values())}
    if not store:
        out["ok"] = True
        out["line"] = f"미리보기 시그널 {len(want)} · {rows}"
        return out
    try:
        got = store.rpc("mfds_member_signal_load", {"p_signals": p}) or {}
    except RuntimeError as e:
        out.update(ok=False, error=str(e)[:300], line=f"멈춤(바꾼 것 없음) · {str(e)[:160]}")
        return out
    back = {r["id"]: (int(r["rows"]), r.get("fingerprint"), r.get("computed")) for r in got.get("signals") or []}
    bad = sorted({i for i, (n, fp) in want.items() if back.get(i) != (n, fp, fp)} | (set(back) - set(want)))
    out.update(ok=not bad, mismatch=[_short_id(i) for i in bad],
               targets_changed=int(got.get("targets_changed") or 0), targets_same=int(got.get("targets_same") or 0))
    ok_n = len(want) - len([i for i in bad if i in want])
    out["line"] = (f"{'일치' if not bad else '불일치'} {ok_n}/{len(want)} · {rows} · "
                   f"대상 바뀜 {out['targets_changed']} 같음 {out['targets_same']}"
                   + (f" · 다른 것 {' '.join(out['mismatch'])}" if bad else ""))
    return out


def run_volume(args: argparse.Namespace, *, get_json: Callable[..., Any] = http_get_json,
               sleep: Callable[[float], None] = time.sleep, today: date | None = None,
               read: Callable[[str], list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """회사 크기별 시그널 수(저장 없음). 허가 줄은 to_row 로 사업자번호·문서를 버린 뒤 필요한 칸만 남긴다."""
    import mfds_signal_volume as sv
    key = (os.environ.get("DATA_GO_KR_SERVICE_KEY") or os.environ.get("DATA_GO_KR_KEY") or "").strip()
    if not key:
        raise SystemExit("DATA_GO_KR_SERVICE_KEY 없음")
    if read is None:
        from grm_cli import resolve_supabase_service_credentials
        cred = resolve_supabase_service_credentials(args)
        if not cred:
            raise SystemExit("SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY 없음(읽기만 한다)")
        read = lambda since: sv.read_signals(cred[0], cred[1], since)   # noqa: E731
    got: dict[str, Any] = {}
    narcotic: dict[str, int] = {}
    induty: dict[str, int] = {}

    def fetch(keep: Callable[[list[dict[str, Any]]], None]) -> None:
        def on_page(page: int, items: list[dict], total: int) -> None:
            for it in items:     # 값의 종류와 수만(업체·제품을 가리키지 않는다)
                for src, box in (("NARCOTIC_KIND_CODE", narcotic), ("INDUTY_TYPE", induty)):
                    v = _text(it.get(src)) or "(빈 칸)"
                    box[v] = box.get(v, 0) + 1
            keep([r for r in (to_row(it) for it in items) if r is not None])
        got.update(fetch_all(key, extra=None, start_page=1, max_pages=args.max_pages, on_page=on_page,
                             get_json=get_json, sleep=sleep, delay=args.delay))
        if not got.get("complete") or got.get("received", 0) < got.get("total", 0):
            raise SyncIncomplete("허가 자료를 다 받지 못했다")

    res = sv.run(fetch, read, today=today or datetime.now(KST).date(), days=args.days)
    res.update({k: got.get(k) for k in ("pages", "received", "total") if k in got})
    codes = res.pop("_missing_codes", None) or {}
    if res.get("ok"):
        res["permit_api_check"] = permit_api_check(key, codes, detail_total=got.get("total"),
                                                   get_json=get_json, sleep=sleep, delay=args.delay)
        res["permit_api_check"]["narcotic_kind"] = dict(sorted(narcotic.items()))
        res["permit_api_check"]["induty_type"] = dict(sorted(induty.items()))
    return res


def _count_query(api: str, key: str, extra: dict[str, str], get_json: Callable[..., Any]) -> int:
    params = {"serviceKey": key, "type": "json", "numOfRows": 1, "pageNo": 1}
    params.update(extra)
    try:
        data = get_json(api, params=params, timeout=60, retries=1)
    except Exception as e:  # noqa: BLE001
        raise PermitApiError(type(e).__name__) from None
    return parse_response(data)[1]


def permit_api_check(key: str, codes: dict[str, str], *, detail_total: int | None,
                     get_json: Callable[..., Any], sleep: Callable[[float], None], delay: float) -> dict[str, Any]:
    """같은 허가 서비스 안에서: 목록 조회 전체 건수 vs 상세 전체 건수, 허가 자료에 없던 코드를 목록·상세에 하나씩.

    순서대로 한 번에 하나, 호출 사이 delay 초. 숫자와 품목구분별 수만 돌려준다(코드·이름·응답 글은 남기지 않는다).
    목록 조회는 품목코드 요청 변수가 prdlst_Stdr_code(포털 명세 '품목일련번호'), 상세는 item_seq.
    """
    out: dict[str, Any] = {"detail_total": detail_total}
    try:
        out["list_total"] = _count_query(PERMIT_LIST_API, key, {}, get_json)
    except PermitApiError:
        out["list_total"] = None
        out["list_error"] = True
    by: dict[str, dict[str, int]] = {}
    for seq, gubun in sorted(codes.items()):
        sleep(delay)
        row = by.setdefault(gubun, {"list_and_detail": 0, "list_only": 0, "detail_only": 0, "neither": 0, "error": 0})
        try:
            in_detail = _count_query(PERMIT_DTL_API, key, {"item_seq": seq}, get_json) > 0
            sleep(delay)
            in_list = None if out.get("list_error") else _count_query(PERMIT_LIST_API, key, {"prdlst_Stdr_code": seq}, get_json) > 0
        except PermitApiError:
            row["error"] += 1
            continue
        if in_list is None:
            row["detail_only" if in_detail else "neither"] += 1     # 목록을 못 부르면 상세만으로
            continue
        row["list_and_detail" if in_list and in_detail else "list_only" if in_list
            else "detail_only" if in_detail else "neither"] += 1
    out["missing_codes"] = len(codes)
    out["missing_lookup"] = dict(sorted(by.items()))
    return out


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mode", choices=("full", "delta", "firm", "survey", "signals", "volume"), required=True)
    ap.add_argument("--entp-name", default="")
    ap.add_argument("--since", default="")
    ap.add_argument("--until", default="")
    ap.add_argument("--max-pages", type=int, default=0)
    ap.add_argument("--delay", type=float, default=2.0)
    ap.add_argument("--restart", action="store_true", help="full: 이어하기 지점을 무시하고 1쪽부터")
    ap.add_argument("--no-record-new", action="store_true", help="첫 전체 적재: 새 품목을 change 에 남기지 않는다")
    ap.add_argument("--days", type=int, default=90, help="volume: 최근 며칠의 시그널을 세나")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    store = None
    if args.apply:
        if args.mode in ("survey", "volume"):
            raise SystemExit(f"{args.mode} 는 저장하지 않는다(--apply 금지)")
        from grm_cli import resolve_supabase_service_credentials
        cred = resolve_supabase_service_credentials(args)
        if not cred:
            raise SystemExit("--apply 인데 SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY 없음")
        store = Store(*cred)
    if args.mode == "volume":
        if args.out:
            raise SystemExit("volume 은 파일을 쓰지 않는다(--out 금지)")
        res = run_volume(args)
    elif args.mode == "signals":
        res = run_signals(store)
        print(res["line"], file=sys.stderr)
    else:
        res = run(args, store=store)
    report = res.pop("_report", None)
    # 로그(표준 출력)에는 숫자만 — 업체명·성분명 예시는 --out 파일에만.
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(dict(res, report=report) if report else res, f, ensure_ascii=False, indent=1)
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
