#!/usr/bin/env python3
"""식약처 의약품 품목 유효기간 정보 받기 → 245 저장층(mfds_permit_validity).

원천: 공공데이터포털 15111775 DrugPrdlstVldPrdInfoService01 / getDrugPrdlstVldPrdInfoService01.
  포털 명세(12-31)에 요청 칸은 serviceKey·pageNo·numOfRows·type·ENTP_NAME·ITEM_NAME·BIZRNO 뿐이고, 응답 칸 이름은 적혀 있지 않다.
  변경일로 거르는 칸이 없어 날마다 전체를 받는다. 품목기준코드로 허가 자료(222)에 잇는다.

모드:
  survey  저장 없이 전체를 받아 센다: 건수·쪽·서로 다른 품목코드 수, 응답 칸마다 채운 줄 수와 꼴(8자리 날짜·하이픈 날짜·숫자·글자),
          날짜 꼴 칸의 연도 분포, 허가 자료(읽기만)에 있는 품목 수. 칸 이름과 숫자만 찍는다 — 값(회사·제품·번호)은 찍지 않는다.
  full    전체를 받아 --apply 일 때만 저장한다. 끝까지 받고 줄 수가 맞을 때만 판을 닫는다(mfds_permit_validity_finish).
  probe   세 자료(15111775 유효기간·15057075 DMF·15095679 의약외품)를 한 쪽씩만 불러 키가 통하는지, 전체 건수, 칸 이름과 채움률을 본다.
          날짜 꼴 칸은 앞 몇 줄의 날짜 값만 남긴다(어느 칸이 만료일이고 어느 칸이 신청 기한인지 가르는 근거). 다른 값은 남기지 않는다.

열쇠: DATA_GO_KR_SERVICE_KEY_2 를 먼저 읽고, 비어 있으면 DATA_GO_KR_SERVICE_KEY. 이 세 자료만 그렇다(다른 수집은 그대로).
  포털이 권한 없음·등록되지 않은 키·호출 한도라고 답하면 0건으로 적지 않고 실패(exit 2)로 끝내며 까닭만 남긴다.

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
PROBES = {
    "validity": ("15111775", API),
    "dmf": ("15057075", "https://apis.data.go.kr/1471000/MdcDmfInfoService02/getMdcDmfList02"),
    "quasi": ("15095679", "https://apis.data.go.kr/1471000/QdrgPrdtPrmsnInfoService03/getQdrgPrdtPrmsnInfoInq03"),
}
# 대조: 기존에 쓰던 허가정보(15095677). 새 키가 여기서도 '등록되지 않은 키'면 키 자체, 다른 답이면 서비스 신청 쪽이다
CONTROL = ("15095677", "https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08/getDrugPrdtPrmsnDtlInq08")
PROBE_ROWS = 20
DATE_SAMPLES = 8
KEY_ENVS = ("DATA_GO_KR_SERVICE_KEY_2", "DATA_GO_KR_SERVICE_KEY")
# 포털이 키·권한을 거절할 때의 말 → 까닭. 이것이 오면 0건이 아니라 실패다.
AUTH_ERRORS = (
    ("SERVICE_KEY_IS_NOT_REGISTERED", "등록되지 않은 키"),
    ("UNREGISTERED_IP", "등록되지 않은 IP"),
    ("SERVICE_ACCESS_DENIED", "권한 없음"),
    ("SERVICE ACCESS DENIED", "권한 없음"),
    ("LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS", "호출 한도 넘음"),
    ("DEADLINE_HAS_EXPIRED", "활용 기간 끝남"),
    ("UNAUTHORIZED", "권한 없음"),
    ("FORBIDDEN", "권한 없음"),
)
AUTH_CODES = {"20": "권한 없음", "22": "호출 한도 넘음", "30": "등록되지 않은 키", "31": "활용 기간 끝남", "32": "등록되지 않은 IP"}
PAGE = "https://www.data.go.kr/data/15111775/openapi.do"
PAGE_SIZE = 500
RPC_BATCH = 500
KST = timezone(timedelta(hours=9))
OK_RESULT_CODES = {"00", "0", "000", "INFO-000"}

# 저장 칸 → 응답 칸 이름. None = 아직 survey 로 확인하지 않음(저장 불가).
# 2027-01-01 survey(실행 53123428991, 61,945줄): 두 날짜 칸은 같은 31,764줄에 함께 차 있고 나머지 30,181줄은 둘 다 비어 있다.
# 어느 칸이 신청 기한인지는 칸 이름이 아니라 두 날짜의 간격(survey 의 date_pairs)으로 확인한다.
FIELDS: dict[str, str | None] = {
    "item_seq": "ITEM_SEQ",                     # 품목기준코드(61,945줄 모두 숫자)
    "valid_until": "VALID_TERM_DATE",           # 품목 유효기간(만료일)
    "renew_due": "VALID_TERM_DATE_CUTLINE",     # 갱신 신청 기한
}
# 허가 자료에 없는 줄을 가를 때 보는 갈래 칸(값은 포털의 분류 이름 — 업체·제품 글이 아니다)
SPLIT_KEYS = ("PERMIT_KIND_CODE_NAME", "INDUTY_CODE_NAME", "ETC_OTC_CODE_NAME")
NEVER_READ = {"BIZRNO"}

_DATE8 = re.compile(r"(\d{4})(\d{2})(\d{2})")
_DATE_ISO = re.compile(r"(\d{4})[-./](\d{2})[-./](\d{2})(?:[ T].*)?")


class ApiError(RuntimeError):
    """응답이 정상 꼴이 아니다. 판을 닫지 않는다."""


class AuthError(ApiError):
    """포털이 키나 권한을 거절했다. 까닭만 담는다."""


def _char_kinds(s: str) -> list[str]:
    kinds = {"upper": str.isupper, "lower": str.islower, "digit": str.isdigit}
    out = {k for ch in s for k, f in kinds.items() if ch.isascii() and f(ch)}
    out |= {"symbol:" + ch for ch in s if ch.isascii() and not ch.isalnum()}   # 기호 종류만(+ / = % 등)
    if any(not ch.isascii() for ch in s):
        out.add("non_ascii")
    return sorted(out)


def key_shape(k: str) -> dict[str, Any]:
    """포털 일반 인증키의 알려진 꼴 가운데 어느 것인지. 꼴 이름과 '잘렸을 수 있음'만 — 글자 수·글자는 남기지 않는다."""
    k = k.strip()
    if not k:
        return {"shape": "empty"}
    if "%" in k:
        return {"shape": "encoded", "maybe_cut": bool(re.search(r"%[0-9A-Fa-f]?$", k))}
    if re.fullmatch(r"[0-9a-fA-F]+", k):
        return {"shape": "hex64" if len(k) == 64 else "hex", "maybe_cut": len(k) != 64}
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", k):
        return {"shape": "base64" + ("_padded" if k.endswith("=") else ""), "maybe_cut": len(k) % 4 != 0}
    return {"shape": "none"}


def key_check(key_name: str) -> dict[str, Any]:
    """붙여넣기 점검 — 같음/다름·있음/없음만. 값·글자 수·일부 글자는 남기지 않는다."""
    from urllib.parse import unquote
    raw = os.environ.get(key_name, "")
    old_raw = os.environ.get("DATA_GO_KR_SERVICE_KEY", "")
    k = raw.strip()
    k = unquote(k) if "%" in k else k
    old = old_raw.strip()
    old = unquote(old) if "%" in old else old
    res: dict[str, Any] = {"shape": key_shape(raw), "old_shape": key_shape(old_raw) if old_raw else None,
                           "had_outer_whitespace": raw != raw.strip(),
                           "has_inner_whitespace": any(ch.isspace() for ch in k)}
    if key_name != "DATA_GO_KR_SERVICE_KEY" and old:
        res.update({"same_length_as_old": len(k) == len(old),
                    "same_char_kinds_as_old": _char_kinds(k) == _char_kinds(old),
                    "same_value_as_old": k == old})
    return res


def service_key() -> tuple[str, str]:
    """(키, 쓴 비밀값 이름). 이름만 결과에 남긴다.

    포털은 같은 키를 Encoding·Decoding 두 꼴로 준다. requests 가 한 번 더 인코딩하므로 Decoding 꼴이어야 한다.
    Encoding 꼴(%2B·%3D 등)이 들어 있으면 풀어서 쓴다 — 두 번 인코딩되면 포털은 '등록되지 않은 키'라고 답한다.
    """
    from urllib.parse import unquote
    # GRM_KEY_ENVS 로 읽을 비밀값 이름(쉼표)을 고를 수 있다 — 키 확인 때 기존 키만 써 보려고
    names = tuple(n.strip() for n in os.environ.get("GRM_KEY_ENVS", "").split(",") if n.strip() in KEY_ENVS) or KEY_ENVS
    for name in names:
        k = os.environ.get(name, "").strip()
        if k:
            return (unquote(k) if "%" in k else k), name
    return "", ""


def hide(s: str, key: str) -> str:
    """오류 글에서 키를 가린다(주소 칸·본문 어디에 있든)."""
    s = mask_service_key(str(s))
    return s.replace(key, "***") if key else s


def _months_apart(later: date, earlier: date) -> int | None:
    """later 가 earlier 의 정확히 N달 뒤(같은 날, 말일은 말일)면 N. 아니면 None."""
    import calendar
    n = (later.year - earlier.year) * 12 + later.month - earlier.month
    if earlier.day == later.day:
        return n
    if earlier.day == calendar.monthrange(earlier.year, earlier.month)[1] and later.day == calendar.monthrange(later.year, later.month)[1]:
        return n
    if later.day == calendar.monthrange(later.year, later.month)[1] and earlier.day > later.day:
        return n                     # 8/31 의 6달 앞 = 2/28(29)
    return None


def auth_reason(text: str) -> str:
    up = (text or "").upper().replace("-", "_")
    for mark, why in AUTH_ERRORS:
        if mark.upper().replace(" ", "_") in up.replace(" ", "_"):
            return why
    return ""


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
        why = AUTH_CODES.get(code.lstrip("0") if code.lstrip("0") else code) or auth_reason(msg)
        if why:
            raise AuthError(f"{why} (resultCode={code})")
        raise ApiError(f"resultCode={code}")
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
            why = auth_reason(str(e))
            if why:
                raise AuthError(why) from None
            raise ApiError(hide(str(e), key)[:200]) from None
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


_CODE_WORD = re.compile(r"\b[A-Z][A-Z_]{5,}[A-Z]\b")     # 포털 오류 코드 낱말(예: INVALID_REQUEST_PARAMETER_ERROR). 값이 아니라 코드만
_NOT_CODES = {"NORMAL", "SERVICE"}


def _xml_to_dict(text: str) -> dict[str, Any]:
    """data.go.kr XML 응답 → JSON 과 같은 꼴({header, body{totalCount, items[]}})."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(text)
    hdr = root.find("header")
    body = root.find("body")
    out: dict[str, Any] = {"header": {c.tag: (c.text or "") for c in hdr} if hdr is not None else {}}
    if body is not None:
        items = body.find("items")
        rows = [{c.tag: (c.text or "") for c in it} for it in (items.findall("item") if items is not None else [])]
        out["body"] = {"totalCount": (body.findtext("totalCount") or "").strip(), "items": rows}
    return out


def probe_one(name: str, url: str, key: str, *, http_get: Callable[..., Any]) -> dict[str, Any]:
    """한 쪽(PROBE_ROWS 줄)만. 결과에는 칸 이름·숫자·날짜 꼴 칸의 날짜 값만."""
    res: dict[str, Any] = {"dataset": PROBES.get(name, CONTROL)[0], "ok": False}
    try:
        resp = http_get(url, params={"serviceKey": key, "type": "json", "numOfRows": PROBE_ROWS, "pageNo": 1}, timeout=60)
    except Exception as e:  # noqa: BLE001
        res["error"] = auth_reason(str(e)) or hide(type(e).__name__ + ": " + str(e), key)[:160]
        return res
    text = resp.text or ""
    res["http"] = resp.status_code

    def codes(t: str) -> list[str]:
        return sorted(set(_CODE_WORD.findall(t)) - _NOT_CODES)   # 오류 코드 낱말만

    def refused(t: str) -> dict[str, Any]:
        """오류 응답(HTTP 오류·header 없는 포털 오류 XML·읽지 못한 글): 이때만 본문 글자에서 코드·까닭을 찾는다."""
        res["codes"] = codes(t)
        why = auth_reason(t)
        res["error"] = why or (f"HTTP {resp.status_code}" if resp.status_code >= 400 else res.get("error") or "응답을 읽지 못했다")
        if why or resp.status_code in (401, 403):
            res["auth"] = True
        return res

    if resp.status_code >= 400:
        return refused(text)
    try:
        data = _xml_to_dict(text) if text.lstrip().startswith("<") else resp.json()
        res["format"] = "xml" if text.lstrip().startswith("<") else "json"
        root = data.get("response") if isinstance(data, dict) and isinstance(data.get("response"), dict) else data
        header = root.get("header") if isinstance(root, dict) and isinstance(root.get("header"), dict) else None
    except Exception as e:  # noqa: BLE001
        res["error"] = hide(type(e).__name__ + ": " + str(e), key)[:160]
        return refused(text)
    if not header or str(header.get("resultCode") if header.get("resultCode") is not None else "").strip() == "":
        return refused(text)                                          # 포털 오류(cmmMsgHeader) 꼴 — resultCode 가 없다
    # 정상 꼴 응답: 코드·까닭은 header 의 resultCode·resultMsg 에서만(제품 글에 든 영문 낱말이 걸리지 않게)
    res["codes"] = codes(f"{header.get('resultCode') or ''} {header.get('resultMsg') or ''}")
    try:
        rows, total = parse_response(data)
    except AuthError as e:
        res["error"], res["auth"] = str(e), True
        return res
    except Exception as e:  # noqa: BLE001
        res["error"] = hide(type(e).__name__ + ": " + str(e), key)[:160]
        return res
    s = Survey()
    s.add(rows)
    rep = s.report(None)
    res.update(ok=True, total=total, rows=len(rows), keys=rep["keys"], dropped_keys=rep["dropped_keys"])
    dkeys = [k for k, v in rep["keys"].items() if set(v["shape"]) & {"date8", "date_iso"}]
    res["date_samples"] = [{k: r.get(k) for k in dkeys} for r in rows[:DATE_SAMPLES]]
    return res


class Survey:
    """칸 이름과 숫자만 센다. 값은 쌓지 않는다."""

    def __init__(self) -> None:
        self.rows = 0
        self.filled: Counter[str] = Counter()
        self.shapes: dict[str, Counter[str]] = defaultdict(Counter)
        self.years: dict[str, Counter[str]] = defaultdict(Counter)
        self.dropped: Counter[str] = Counter()
        self.seqs: set[str] = set()
        self.page = 0
        self.seq_shas: dict[str, set[str]] = defaultdict(set)      # 품목코드 → 줄 지문(앞 16자)
        self.seq_rows: Counter[str] = Counter()
        self.seq_pages: dict[str, set[int]] = defaultdict(set)
        self.seq_info: dict[str, tuple[Any, ...]] = {}              # 품목코드 → (갈래…, 수출용, 날짜 찼음, 허가 연도)
        self.date_rows: list[dict[str, str]] = []                  # 날짜 꼴 칸만(값은 날짜 — 보고는 간격 숫자만)
        self.mapped: list[tuple[str, str | None, str | None, bool, bool]] = []   # (코드, 만료일, 신청 기한, 만료 글자 있음, 기한 글자 있음)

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
            if not missing_fields():
                r = to_row(it)
                if r:
                    self.mapped.append((r["item_seq"], r["valid_until"], r["renew_due"], bool(r["valid_until_raw"]), bool(r["renew_due_raw"])))
            seq_key = FIELDS["item_seq"] or "ITEM_SEQ"
            seq = _text(it.get(seq_key))
            if seq and re.fullmatch(r"\d{6,12}", seq):
                self.seqs.add(seq)
                self.seq_rows[seq] += 1
                dates = {k: read_date(x) for k, x in it.items() if k not in NEVER_READ and shape(x) in ("date8", "date_iso")}
                vk, rk = FIELDS["valid_until"] or "VALID_TERM_DATE", FIELDS["renew_due"] or "VALID_TERM_DATE_CUTLINE"
                self.seq_info[seq] = (*(_text(it.get(k)) or "(빈 값)" for k in SPLIT_KEYS), "수출" in (_text(it.get("ITEM_NAME")) or ""),
                                      bool(dates.get(vk) or dates.get(rk)), (dates.get("ITEM_PERMIT_DATE") or "")[:4])
                self.date_rows.append(dates)
                self.seq_pages[seq].add(self.page)
                self.seq_shas[seq].add(hashlib.sha256(json.dumps({k: x for k, x in it.items() if k not in NEVER_READ}, ensure_ascii=False,
                                                                 sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16])

    def measure(self, permits: dict[str, tuple[bool, str]], today: date) -> dict[str, Any]:
        """정상 품목만. 회사 = 허가 자료의 업체 키. 숫자만."""
        rows = defaultdict(list)
        for m in self.mapped:
            rows[m[0]].append(m)
        act = {s: rs for s, rs in rows.items() if permits.get(s, (False, ""))[0]}
        firm = {s: permits[s][1] for s in act}
        t0 = today.isoformat()

        def latest(rs, i):
            ds = [r[i] for r in rs if r[i]]
            return max(ds) if ds else None
        renew = {s: latest(rs, 2) for s, rs in act.items()}
        valid = {s: latest(rs, 1) for s, rs in act.items()}
        out: dict[str, Any] = {
            "rows": len(self.mapped), "distinct_items": len(rows), "items_more_than_one_row": sum(1 for rs in rows.values() if len(rs) > 1),
            "active_items_matched": len(act), "active_firms_matched": len(set(firm.values())),
            "active_items_without_row": sum(1 for s, (a, _k) in permits.items() if a and s not in rows),
            "valid_until_empty": sum(1 for rs in act.values() if not any(r[3] for r in rs)),
            "valid_until_not_a_date": sum(1 for rs in act.values() if any(r[3] for r in rs) and not latest(rs, 1)),
            "renew_due_empty": sum(1 for rs in act.values() if not any(r[4] for r in rs)),
            "renew_due_not_a_date": sum(1 for rs in act.values() if any(r[4] for r in rs) and not latest(rs, 2)),
        }
        for days in (90, 180, 365, 400):
            end = (today + timedelta(days=days)).isoformat()
            hit = [s for s, d in renew.items() if d and t0 <= d <= end]
            out[f"renew_within_{days}d"] = {"items": len(hit), "firms": len({firm[s] for s in hit})}
        past = [s for s, d in renew.items() if d and d < t0]
        past1y = [s for s in past if renew[s] >= (today - timedelta(days=365)).isoformat()]
        out["renew_past"] = {"items": len(past), "firms": len({firm[s] for s in past}), "within_1y_items": len(past1y),
                             # 이미 갱신된 것인지 자료로 가를 수 있는가: 지난 기한인데 만료일은 앞으로인 품목, 지난 기한과 앞 기한 줄이 함께 있는 품목
                             "valid_until_still_ahead": sum(1 for s in past if valid[s] and valid[s] >= t0),
                             "also_has_future_row": sum(1 for s in past if any(r[2] and r[2] >= t0 for r in act[s])),
                             "valid_until_also_past": sum(1 for s in past if valid[s] and valid[s] < t0)}
        size = Counter(k for a, k in permits.values() if a)               # 회사 크기 = 정상 품목 수
        lo, hi = (today - timedelta(days=365)).isoformat(), (today + timedelta(days=400)).isoformat()   # 245 의 기한 줄 창
        e90 = (today + timedelta(days=90)).isoformat()
        by_firm: dict[str, list[str]] = defaultdict(list)
        for s_, d in renew.items():
            if d:
                by_firm[firm[s_]].append(d)

        def firm_nums(k: str) -> dict[str, int]:
            ds = by_firm.get(k, [])
            d90 = [d for d in ds if t0 <= d <= e90]
            win = [d for d in ds if lo <= d <= hi]
            return {"items": size[k], "items_90d": len(d90), "lines_90d": len(set(d90)), "items_window": len(win), "lines_window": len(set(win))}

        def band(a: int, b: int) -> dict[str, Any]:
            ks = [k for k, n in size.items() if a <= n <= b]
            if not ks:
                return {"firms": 0}
            nums = [firm_nums(k) for k in ks]

            def med(f):
                v = sorted(x[f] for x in nums)
                return v[len(v) // 2]
            return {"firms": len(ks), **{f"{f}_median": med(f) for f in ("items_90d", "lines_90d", "items_window", "lines_window")},
                    **{f"{f}_max": max(x[f] for x in nums) for f in ("items_90d", "lines_90d", "items_window", "lines_window")}}
        out["firm_bands"] = {"400+": band(400, 10 ** 6), "80-150": band(80, 150), "8-15": band(8, 15)}
        out["largest_firms"] = [firm_nums(k) for k, _n in size.most_common(5)]   # 숫자만(업체 키는 싣지 않는다)
        gaps = sorted((date.fromisoformat(valid[s]) - date.fromisoformat(renew[s])).days for s in act if valid[s] and renew[s])
        out["days_from_renew_to_valid"] = ({"n": len(gaps), "min": gaps[0], "median": gaps[len(gaps) // 2], "max": gaps[-1],
                                            "negative": sum(1 for g in gaps if g < 0)} if gaps else {"n": 0})
        return out

    def date_pairs(self) -> dict[str, Any]:
        """날짜 칸 둘씩: 함께 찬 줄, 한쪽만 찬 줄, 간격(앞 칸 − 뒤 칸, 날) 분포와 '정확히 N달 앞'인 줄 수."""
        keys = sorted({k for r in self.date_rows for k in r})
        out: dict[str, Any] = {}
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                both = [(date.fromisoformat(r[a]), date.fromisoformat(r[b])) for r in self.date_rows if r.get(a) and r.get(b)]
                gaps = sorted((x - y).days for x, y in both)
                res: dict[str, Any] = {"both": len(both), "only_" + a: sum(1 for r in self.date_rows if r.get(a) and not r.get(b)),
                                       "only_" + b: sum(1 for r in self.date_rows if r.get(b) and not r.get(a))}
                if gaps:
                    res["days"] = {"min": gaps[0], "p01": gaps[len(gaps) // 100], "median": gaps[len(gaps) // 2],
                                   "p99": gaps[len(gaps) * 99 // 100], "max": gaps[-1], "negative": sum(1 for g in gaps if g < 0),
                                   "zero": sum(1 for g in gaps if g == 0)}
                    res["exact_months"] = dict(sorted(Counter(m for m in (_months_apart(x, y) for x, y in both) if m is not None).most_common(8)))
                    res["exact_months_none"] = sum(1 for x, y in both if _months_apart(x, y) is None)
                out[f"{a}-{b}"] = res
        return out

    def split(self, permits: dict[str, Any]) -> dict[str, Any]:
        """허가 자료에 있는 줄과 없는 줄을 갈래 칸·수출용·날짜 찼음·허가 연대로 센다."""
        out: dict[str, Any] = {}
        for side, pick in (("in_permits", True), ("not_in_permits", False)):
            info = [x for q, x in self.seq_info.items() if (q in permits) == pick]
            part: dict[str, Any] = {"items": len(info), "export_in_name": sum(1 for x in info if x[3]),
                                    "dates_filled": sum(1 for x in info if x[4])}
            for j, k in enumerate(SPLIT_KEYS):
                part[k] = dict(Counter(x[j] for x in info).most_common(8))
            dec = defaultdict(lambda: [0, 0])
            for x in info:
                d = (x[5][:3] + "0s") if x[5] else "(빈 값)"
                dec[d][0] += 1
                dec[d][1] += int(x[4])
            part["permit_decade_items_filled"] = {d: dec[d] for d in sorted(dec)}
            out[side] = part
        return out

    def dups(self) -> dict[str, int]:
        """번호 중복(숫자만): 줄이 둘 이상인 번호, 남는 줄, 그 가운데 줄이 모두 같은 번호·다른 줄이 섞인 번호, 쪽을 건너간 번호."""
        d = [s for s, n in self.seq_rows.items() if n > 1]
        return {"item_seq": len(d), "extra_rows": sum(self.seq_rows[s] - 1 for s in d),
                "same_rows": sum(1 for s in d if len(self.seq_shas[s]) == 1),
                "different_rows": sum(1 for s in d if len(self.seq_shas[s]) > 1),
                "across_pages": sum(1 for s in d if len(self.seq_pages[s]) > 1)}

    def report(self, permits: dict[str, Any] | None, today: date | None = None) -> dict[str, Any]:
        keys = {k: {"filled": self.filled[k], "fill_rate": round(self.filled[k] / self.rows, 4) if self.rows else 0,
                    "shape": dict(self.shapes[k]), **({"years": dict(sorted(self.years[k].items()))} if self.years[k] else {})}
                for k in sorted(self.shapes)}
        out: dict[str, Any] = {"rows": self.rows, "keys": keys, "dropped_keys": sorted(self.dropped),
                               "fields": dict(FIELDS), "fields_missing": missing_fields(),
                               "distinct_item_seq": len(self.seqs), "item_seq_key": FIELDS["item_seq"] or "ITEM_SEQ",
                               "dup": self.dups(), "date_pairs": self.date_pairs()}
        if permits is not None:
            act = {s for s, v in permits.items() if (v[0] if isinstance(v, tuple) else v)}
            out["split"] = self.split(permits)
            out["permits"] = {"permit_items": len(permits), "permit_items_active": sum(1 for v in permits.values() if (v[0] if isinstance(v, tuple) else v)),
                              "in_permits": sum(1 for s in self.seqs if s in permits),
                              "in_permits_active": sum(1 for s in self.seqs if s in act),
                              "active_without_validity": sum(1 for s in act if s not in self.seqs)}
            if self.mapped and today and all(isinstance(v, tuple) for v in permits.values()):
                out["measure"] = self.measure(permits, today)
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

    def permits(self) -> dict[str, tuple[bool, str]]:
        """{품목코드: (정상 여부, 업체 키)} — 읽기만."""
        out: dict[str, tuple[bool, str]] = {}
        step = 1000
        start = 0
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


def run(args: argparse.Namespace, *, get_json: Callable[..., Any] = http_get_json, store: Store | None = None,
        sleep: Callable[[float], None] = time.sleep, today: date | None = None,
        http_get: Callable[..., Any] | None = None) -> tuple[int, dict[str, Any]]:
    key, key_name = service_key()
    out: dict[str, Any] = {"mode": args.mode, "apply": bool(args.apply), "ok": False, "source": PAGE, "key_secret": key_name,
                           "key_form": "encoded" if "%" in os.environ.get(key_name, "") else "plain",
                           "key_check": key_check(key_name) if key_name else {}}
    if not key:
        out["error"] = "DATA_GO_KR_SERVICE_KEY_2·DATA_GO_KR_SERVICE_KEY 없음"
        return 2, out
    if args.mode == "probe":
        if args.apply:
            out["error"] = "probe 는 저장하지 않는다"
            return 2, out
        from grm_common import kr_egress_get
        g = http_get or kr_egress_get
        out["probes"] = {n: probe_one(n, u, key, http_get=g) for n, (_d, u) in PROBES.items()}
        out["ok"] = all(p["ok"] for p in out["probes"].values())
        # 대조(ok 에는 넣지 않는다): 같은 키로 기존 허가정보, 그리고 기존 키로 기존 허가정보(길이 성한지)
        ctrl = {"permit_with_this_key": probe_one("control", CONTROL[1], key, http_get=g)}
        from urllib.parse import unquote
        for other in KEY_ENVS:
            ov = os.environ.get(other, "").strip()
            if ov and other != key_name:
                ctrl["permit_with_" + other] = probe_one("control", CONTROL[1], unquote(ov) if "%" in ov else ov, http_get=g)
                out["other_key_shape"] = {other: key_shape(ov)}
        for c in ctrl.values():
            c.pop("date_samples", None); c.pop("keys", None); c.pop("dropped_keys", None)
        out["controls"] = ctrl
        return (0 if out["ok"] else 2), out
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
    shas: dict[str, set[str]] = defaultdict(set)      # 품목코드 → 저장 지문(content_sha)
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
                    shas[r["item_seq"]].add(r["content_sha"])
                    # 한 품목에 줄이 여럿이면(갱신 뒤 새 줄) 신청 기한·만료일이 늦은 줄을 쓴다
                    old = rows.get(r["item_seq"])
                    if old is None or (r["renew_due"] or "", r["valid_until"] or "") > (old["renew_due"] or "", old["valid_until"] or ""):
                        rows[r["item_seq"]] = r

    try:
        got = fetch_all(key, on_page, get_json=get_json, sleep=sleep, delay=args.delay, max_pages=args.max_pages)
    except (ApiError, Incomplete) as e:
        out["error"] = f"{type(e).__name__}: {hide(str(e), key)[:200]}"
        return 2, out
    out.update(got)
    permits = None
    if store is not None:
        try:
            permits = store.permits()
        except Exception as e:  # noqa: BLE001
            out["permits_error"] = str(e)[:120]
    out["survey"] = survey.report(permits, today)
    if args.mode == "full" and not missing_fields():
        vals = list(rows.values())
        out["rows"] = {"distinct": len(vals), "no_item_seq": no_seq,
                       "valid_until_date": sum(1 for r in vals if r["valid_until"]),
                       "valid_until_text_only": sum(1 for r in vals if r["valid_until_raw"] and not r["valid_until"]),
                       "renew_due_date": sum(1 for r in vals if r["renew_due"]),
                       "renew_due_text_only": sum(1 for r in vals if r["renew_due_raw"] and not r["renew_due"]),
                       "renew_due_past": sum(1 for r in vals if r["renew_due"] and r["renew_due"] < today.isoformat()),
                       "renew_after_valid": sum(1 for r in vals if r["renew_due"] and r["valid_until"] and r["renew_due"] > r["valid_until"]),
                       "conflicting_item_seq": sum(1 for x in shas.values() if len(x) > 1)}
        if args.apply:
            if args.max_pages:
                out["error"] = "--max-pages 로 끊은 판은 저장하지 않는다"
                return 2, out
            if out["rows"]["conflicting_item_seq"]:
                # 한 번호에 저장할 글이 다른 줄이 둘 이상 — 어느 줄이 맞는지 정하지 않았으니 아무것도 넣지 않는다(survey 의 dup 으로 본다)
                out["error"] = f"한 품목코드에 다른 줄이 있다 {out['rows']['conflicting_item_seq']}개 — 넣기 전에 멈춤"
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
                # 256: 받은 품목코드를 함께 보낸다 — 그 밖의 줄만 빠진 것으로 적는다(같은 줄은 다시 쓰지 않는다)
                out["finish"] = store.rpc("mfds_permit_validity_finish", {"p_today": today.isoformat(), "p_total": got["total"],
                                                                         "p_distinct": len(vals), "p_seqs": sorted(r["item_seq"] for r in vals)})
            except Exception as e:  # noqa: BLE001
                out["error"] = f"저장 실패: {mask_service_key(str(e))[:200]}"
                return 2, out
    out["ok"] = True
    return 0, out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--mode", choices=("probe", "survey", "full"), default="survey")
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
