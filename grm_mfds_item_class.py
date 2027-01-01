#!/usr/bin/env python3
"""MFDS 품목기준코드(ITEM_SEQ) → 제품군 근거(ATC·주성분) 조회.

왜 있는가
---------
2026-09-21 제품군 분류기를 증거 기반으로 고친 뒤, 국내 회수·행정처분 카드 114장 중
70장(61%)이 배지를 잃었다. 원문이 제형만 말하기 때문이다 — `트리암시놀론주사`는
주사제라는 사실만 알려 주고, 주사제는 항체도 저분자도 쓴다.

MFDS 데이터에는 이미 `ITEM_SEQ`(품목기준코드)가 있다(회수 100%·행정처분 66%).
그 코드로 허가정보 API 를 한 번 더 부르면 **ATC 코드**가 온다. ATC 는 WHO 가 관리하는
국제 분류이고 **제형이 아니라 물질 성격**으로 묶이므로, 이번 수리가 경계한 축 혼동이
없다. 실측(발행 카드 실 품목코드 120건): ATC 보유 85건(70%), 전량 판정 도달.

★설계 원칙 — 수집 시점에 **근거만** 실어 보낸다.
  판정은 `grm_taxonomy.compute_modality` 가 한다. 여기서 제품군을 결론지어 넣으면
  판정 로직이 두 군데로 갈라진다(이번 사건의 교훈: 그룹핑과 배지가 갈려 있었다).

★조회 0건을 '의약외품' 으로 단정하지 않는다.
  허가정보 API 는 **의약품만** 담는다. 실측 실패 3건이 전부 치약·미백제(의약외품)였다.
  그렇다고 0건 = 의약외품은 아니다 — API 누락·신규 등록 지연도 0건을 낸다. 둘을 구분할
  수 없으면 판정하지 않는다(`MFDS_ITEM_CLASS_UNRESOLVED`). 근거 없이 판정하지 않는다는
  원칙은 여기서도 같다.

★저장해 둔 허가 자료(`mfds_permit_item`, 222)를 먼저 본다(2026-12-29).
  그날 수집에서 허가정보 API 가 시간 초과로 답하지 않아 4품목이 근거 없이 들어왔다.
  전체 받기가 한 번이라도 성공한 뒤에만 저장분을 쓰고, 줄이 없거나 표를 읽지 못하면
  지금까지처럼 API 로 묻는다. **저장분에 없다는 것은 '허가정보에 없음'이 아니다.**
  전체 받기가 최근 35일 안에 성공했으면, 없는 품목은 허가 API 를 건너뛰고 의약품안전나라
  품목구분을 먼저 본다(대부분 의약외품·한약). 구분이 그 둘이 아니면 그때 API 로 묻는다 —
  받기 뒤에 새로 허가된 의약품을 놓치지 않게.
"""
from __future__ import annotations

import os
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

from html.parser import HTMLParser

import requests

from grm_common import http_get_html, http_get_json, log, mask_service_key, proxies_for

PERMIT_API = ("https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08"
              "/getDrugPrdtPrmsnDtlInq08")

# raw_payload 에 싣는 키 — `grm_taxonomy.compute_modality` 가 읽는 계약.
KEY_ATC = "mfds_atc_code"
KEY_INGREDIENT = "mfds_main_ingredient"
KEY_LOOKUP = "mfds_item_lookup"          # ok | not_found | error | no_key | no_seq
KEY_GUBUN = "mfds_item_gubun"            # 의약품 | 생물의약품 | 첨단바이오 | 한약(생약)제제등 | 의약외품 | 마약류
KEY_GUBUN_LOOKUP = "mfds_gubun_lookup"   # ok | not_found | parse_failed | error

LOOKUP_OK = "ok"
LOOKUP_NOT_FOUND = "not_found"           # ★'의약외품'이 아니라 '허가정보에 없음'
LOOKUP_ERROR = "error"
LOOKUP_NO_KEY = "no_key"
LOOKUP_NO_SEQ = "no_seq"
LOOKUP_NOT_STORED = "not_stored"         # 최근에 다 받은 저장분에 없어 허가 API 를 건너뜀
LOOKUP_BUDGET_EXHAUSTED = "budget_exhausted"
LOOKUP_PARSE_FAILED = "parse_failed"

# 의약품안전나라 `품목구분` 의 값 집합. ★파싱이 깨지면 이 어휘 밖의 값이 나오므로,
# 이 집합이 **구조 가드**를 겸한다 — 화면이 바뀌면 쓰레기를 싣는 대신 parse_failed 가 된다.
GUBUN_VOCAB = frozenset({
    "의약품", "생물의약품", "첨단바이오", "한약(생약)제제등", "의약외품", "마약류",
})

NEDRUG_SEARCH = "https://nedrug.mfds.go.kr/searchDrug"


# ★프로세스당 조회 상한. 일일 수집은 수십 건이라 닿지 않지만, 과거분 딥백필
#   (collect_mfds_backfill.py 는 MAX_PAGES 를 올려 수천 건을 돈다)이 그대로 돌면
#   data.go.kr 개발계정 일일 한도(10,000)를 태운다. 플래그로 끄게 하지 않는 이유:
#   env 게이트 뒤는 가드가 못 보고 조용히 꺼진 채 굳는다. 상한은 **소리를 낸다**.
LOOKUP_BUDGET = int(os.environ.get("MFDS_ITEM_CLASS_BUDGET", "1500"))
_lookups_used = 0
_budget_warned = False


def _service_key() -> str:
    return (os.environ.get("DATA_GO_KR_SERVICE_KEY")
            or os.environ.get("DATA_GO_KR_KEY") or "").strip()


def lookups_used() -> int:
    """이 프로세스가 쓴 조회 수 — 수집기 요약에 싣기 위한 관측 창구."""
    return _lookups_used


# 저장분을 믿을 수 있는가 — None 아직 안 봄 · True 쓴다 · False 이 프로세스에서는 API 로만.
#   한 번 못 읽으면 다시 시도하지 않는다(품목마다 기다리지 않게).
_store_ready: bool | None = None
_store_fresh = False      # 전체 받기가 STORE_FRESH_DAYS 안에 성공했는가 — '없음'까지 믿는 조건
STORE_FRESH_DAYS = 35
# 허가정보 API 가 원래 담지 않는 품목구분(link_mfds_signal_products.OUTSIDE_PERMIT_API 와 같은 값)
GUBUN_OUTSIDE_PERMIT_API = frozenset({"한약(생약)제제등", "의약외품"})
_STORE_TIMEOUT = 10


def _store_credentials() -> tuple[str, str]:
    return ((os.environ.get("SUPABASE_URL") or "").strip().rstrip("/"),
            (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip())


def _store_get(table: str, params: dict[str, str]) -> list[dict[str, Any]]:
    url, key = _store_credentials()
    target = f"{url}/rest/v1/{table}"
    # 식약처 주소만 프록시를 탄다(proxies_for) — 저장소 주소는 직접 간다.
    resp = requests.get(target, params=params, timeout=_STORE_TIMEOUT, proxies=proxies_for(target),
                        headers={"apikey": key, "Authorization": f"Bearer {key}"})
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    rows = resp.json()
    if not isinstance(rows, list):
        raise RuntimeError("응답이 목록이 아니다")
    return rows


def _evidence(atc: Any, main_ingr: Any, ingr: Any) -> dict[str, Any]:
    """품목 한 줄 → 근거 칸. 저장분과 API 가 같은 규칙을 쓴다."""
    out: dict[str, Any] = {KEY_LOOKUP: LOOKUP_OK}
    atc = str(atc or "").strip().upper()
    if atc:
        out[KEY_ATC] = atc
    text = str(main_ingr or ingr or "").strip()
    if text:
        out[KEY_INGREDIENT] = text
    return out


def _is_fresh(finished_at: Any) -> bool:
    try:
        done = datetime.fromisoformat(str(finished_at).replace("Z", "+00:00"))
    except ValueError:
        return False
    if done.tzinfo is None:
        return False
    return datetime.now(timezone.utc) - done <= timedelta(days=STORE_FRESH_DAYS)


def _stored_item_class(seq: str) -> dict[str, Any] | None:
    """저장된 허가 자료에서 찾은 근거. 쓸 수 없으면 None(부르는 쪽이 API 로 묻는다).

    최근에 다 받은 저장분에 줄이 없으면 {KEY_LOOKUP: LOOKUP_NOT_STORED}."""
    global _store_ready, _store_fresh
    if _store_ready is False:
        return None
    if not all(_store_credentials()):
        return None
    try:
        if _store_ready is None:
            rows = _store_get("mfds_permit_sync_state", {"job": "eq.full", "select": "state"})
            last_ok = ((rows[0].get("state") or {}).get("last_ok") or {}) if rows else {}
            _store_ready = bool(last_ok.get("finished_at"))
            _store_fresh = _store_ready and _is_fresh(last_ok["finished_at"])
            log("INFO", f"MFDS 허가 자료: 저장분 먼저 봄(전체 받기 {last_ok['finished_at']})"
                if _store_ready else "MFDS 허가 자료: 전체 받기가 끝난 적이 없어 API 로 묻는다")
            if not _store_ready:
                return None
        rows = _store_get("mfds_permit_item", {
            "item_seq": f"eq.{seq}", "select": "atc_code,main_ingr_raw,ingr_raw", "limit": "1"})
        if not rows:
            return {KEY_LOOKUP: LOOKUP_NOT_STORED} if _store_fresh else None
        row = rows[0]
        return _evidence(row["atc_code"], row["main_ingr_raw"], row["ingr_raw"])
    except Exception as e:                                    # noqa: BLE001
        _store_ready = False
        # 예외 글에는 주소가 섞일 수 있어 종류만 남긴다(상태 코드는 우리가 만든 글).
        why = str(e) if type(e) is RuntimeError else type(e).__name__
        log("WARN", f"저장된 MFDS 허가 자료를 읽지 못함({why}) — 이 실행은 API 로 묻는다")
        return None


def _first_item_seq(value: str) -> str:
    """`ITEM_SEQ` 는 쉼표 다중값일 수 있다(행정처분 다품목). 첫 코드만 쓴다.

    ★여러 품목이 한 건에 묶인 처분에서 제품군이 갈릴 수 있다. 그때는 대표 하나로
      단정하기보다 판정을 보류하는 편이 맞지만, 실측상 다중값은 대부분 같은 제조소의
      동일 계열이라 첫 코드를 쓰되 **다중이면 표식을 남긴다**(아래 multi 플래그).
    """
    return (value or "").split(",")[0].strip()


def fetch_item_class(item_seq_raw: str, *, service_key: str | None = None,
                     timeout: int = 20, use_store: bool = True) -> dict[str, Any]:
    """품목기준코드 → {mfds_atc_code, mfds_main_ingredient, mfds_item_lookup}.

    실패는 조용히 삼키되 **사유를 남긴다** — 조회를 못 한 것과 값이 없는 것은 다르다.
    """
    seq = _first_item_seq(item_seq_raw)
    if not seq:
        return {KEY_LOOKUP: LOOKUP_NO_SEQ}
    if use_store:
        stored = _stored_item_class(seq)
        if stored is not None:
            return stored
    key = service_key if service_key is not None else _service_key()
    if not key:
        return {KEY_LOOKUP: LOOKUP_NO_KEY}

    global _lookups_used, _budget_warned
    if _lookups_used >= LOOKUP_BUDGET:
        if not _budget_warned:
            _budget_warned = True
            log("WARN", f"MFDS 허가정보 조회 상한 {LOOKUP_BUDGET} 도달 — 이후 품목은 "
                        f"제품군 근거 없이 수집된다(배지 미표시). 딥백필이면 "
                        f"MFDS_ITEM_CLASS_BUDGET 를 올려 재실행할 것.")
        return {KEY_LOOKUP: LOOKUP_BUDGET_EXHAUSTED}
    _lookups_used += 1

    params = {"serviceKey": key, "type": "json", "numOfRows": 1,
              "pageNo": 1, "item_seq": seq}
    try:
        data = http_get_json(PERMIT_API, params=params, timeout=timeout, retries=1)
    except Exception as e:                                    # noqa: BLE001
        log("WARN", f"MFDS 허가정보 조회 실패 item_seq={seq}: "
                    f"{mask_service_key(str(e))}")
        return {KEY_LOOKUP: LOOKUP_ERROR}

    body = (data.get("body") or {}) if isinstance(data, dict) else {}
    items = body.get("items") or []
    if isinstance(items, dict):
        items = [items]
    if not items:
        # ★여기서 '의약외품' 이라고 단정하지 않는다 — 허가정보 API 는 의약품만 담지만
        #   API 누락·신규 지연도 같은 0건을 낸다. 구분할 수 없으면 판정하지 않는다.
        return {KEY_LOOKUP: LOOKUP_NOT_FOUND}

    row = items[0] or {}
    return _evidence(row.get("ATC_CODE"), row.get("MAIN_ITEM_INGR"), row.get("INGR_NAME"))


class _GubunParser(HTMLParser):
    """검색 결과 첫 행에서 `품목구분` 값을 뽑는다.

    ★열 위치(`td[8]`)로 잡지 않는다 — 화면에 열이 하나만 늘어도 조용히 어긋난다.
      nedrug 는 각 `td` 안에 반응형 라벨을 함께 넣어 텍스트가 "품목구분생물의약품"
      꼴이 된다. **라벨을 앵커로** 잡으면 열 순서가 바뀌어도 성립한다
      (이 저장소의 '고정폭 슬라이스 금지'·'정렬 기준은 비교 대상 그 자체'와 같은 결).
    """

    _LABEL = "품목구분"

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_cell = 0
        self._buf: list[str] = []
        self.value: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "td":
            self._in_cell += 1
            self._buf = []

    def handle_endtag(self, tag):
        if tag == "td" and self._in_cell:
            self._in_cell -= 1
            text = " ".join("".join(self._buf).split())
            if self.value is None and text.startswith(self._LABEL):
                self.value = text[len(self._LABEL):].strip()
            self._buf = []

    def handle_data(self, data):
        if self._in_cell:
            self._buf.append(data)


def fetch_item_gubun(item_seq_raw: str, *, timeout: int = 20) -> dict[str, Any]:
    """품목기준코드 → {mfds_item_gubun, mfds_gubun_lookup}.

    허가정보 API 가 **의약품만** 담아 한약(생약)제제·의약외품이 통째로 빠진다
    (발행 카드 실 품목코드 120건 실측: 한약 20 + 의약외품 19 = 39건, 즉 33%).
    의약품안전나라의 `품목구분` 은 그 셋을 모두 가르는 규제기관 확정 값이라 여기서 받는다.

    ★API 가 아니라 화면이라 깨질 수 있다. 값이 GUBUN_VOCAB 밖이면 `parse_failed` 로
      돌려 **판정에 쓰지 않는다** — 화면이 바뀌었는데 조용히 엉뚱한 값을 싣는 쪽이
      훨씬 나쁘다.
    """
    seq = _first_item_seq(item_seq_raw)
    if not seq:
        return {KEY_GUBUN_LOOKUP: LOOKUP_NO_SEQ}

    global _lookups_used, _budget_warned
    if _lookups_used >= LOOKUP_BUDGET:
        if not _budget_warned:
            _budget_warned = True
            log("WARN", f"MFDS 조회 상한 {LOOKUP_BUDGET} 도달 — 이후 품목은 제품군 "
                        f"근거 없이 수집된다(배지 미표시).")
        return {KEY_GUBUN_LOOKUP: LOOKUP_BUDGET_EXHAUSTED}
    _lookups_used += 1

    url = f"{NEDRUG_SEARCH}?searchYn=true&itemSeq={urllib.parse.quote(seq, safe='')}"
    try:
        html = http_get_html(url, timeout=timeout, retries=1, label="nedrug 품목구분")
    except Exception as e:                                    # noqa: BLE001
        log("WARN", f"nedrug 품목구분 조회 실패 item_seq={seq}: {e}")
        return {KEY_GUBUN_LOOKUP: LOOKUP_ERROR}

    parser = _GubunParser()
    try:
        parser.feed(html)
    except Exception:                                         # noqa: BLE001
        return {KEY_GUBUN_LOOKUP: LOOKUP_PARSE_FAILED}
    value = (parser.value or "").strip()
    if not value:
        return {KEY_GUBUN_LOOKUP: LOOKUP_NOT_FOUND}
    if value not in GUBUN_VOCAB:
        log("WARN", f"nedrug 품목구분 어휘 밖 값 '{value[:30]}' — 화면 구조 변경 의심. "
                    f"판정에 쓰지 않는다.")
        return {KEY_GUBUN_LOOKUP: LOOKUP_PARSE_FAILED}
    return {KEY_GUBUN: value, KEY_GUBUN_LOOKUP: LOOKUP_OK}


def enrich_raw_payload(raw_payload: dict[str, Any], item_seq_raw: str, *,
                       service_key: str | None = None) -> dict[str, Any]:
    """수집기용 헬퍼 — raw_payload 에 제품군 **근거**만 얹는다(판정은 분류기 몫).

    반환은 같은 dict(제자리 갱신). 조회를 못 해도 raw_payload 는 그대로 쓸 수 있다.
    """
    info = fetch_item_class(item_seq_raw, service_key=service_key)
    gubun: dict[str, Any] | None = None
    if info.get(KEY_LOOKUP) == LOOKUP_NOT_STORED:
        gubun = fetch_item_gubun(item_seq_raw)
        if gubun.get(KEY_GUBUN) not in GUBUN_OUTSIDE_PERMIT_API:
            info = fetch_item_class(item_seq_raw, service_key=service_key, use_store=False)
    raw_payload.update(info)
    # ★허가정보 API 가 못 담는 한약(생약)제제·의약외품을 품목구분으로 받는다.
    #   API 가 이미 의약품으로 답했으면(ok) 추가 호출하지 않는다 — 같은 답을 두 번
    #   묻지 않고, 외부 요청도 아낀다.
    if info.get(KEY_LOOKUP) != LOOKUP_OK:
        raw_payload.update(fetch_item_gubun(item_seq_raw) if gubun is None else gubun)
    if "," in (item_seq_raw or ""):
        raw_payload["mfds_item_seq_multi"] = True
    return raw_payload
