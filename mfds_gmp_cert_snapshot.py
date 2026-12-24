#!/usr/bin/env python3
"""식약처 의약품 GMP 적합판정서 발급 현황 — 월 1회 전체 목록 스냅샷(Notion·브리프 무접촉).

원천: 공공데이터포털 15097207 `DrugGmpStbltJgmtIssuStusService/getDrugGmpStbltJgmtIssuStusInq`.
현황표라 게시일·변경일이 없어 날짜로 나눌 수 없다 → 매달 **전체 목록**을 받아 표
`mfds_gmp_cert`(migration 142)에 멱등 적재한다.

★브리프에 올리지 않는다(대표 결정 11-11). 그래서 기존 `collect_mfds_gmp_cert.py`(Notion→핸드오프
경로, 30일 중복 창)는 쓰지 않고 이 스크립트가 Supabase 로 직행한다.
★저장 단계에서 자르지 않는다 — 원천이 준 칸 전부를 `raw` jsonb 에 그대로 담고, 주요 칸은 컬럼으로
복사만 한다(tests/test_no_storage_truncation.py).
★상한: 페이지 수를 totalCount 에서 계산하고, 다 못 받으면 **아무것도 적재하지 않고** exit 3.
  공개 함수(142)는 last_seen_on = 최근 스냅샷 날짜인 행만 '현재 목록에 있음'으로 본다. 일부만 받은 날의
  날짜를 찍거나 스냅샷을 남기면 못 받은 행이 사라진 것으로 보인다. 멱등이니 다시 돌리면 된다.
★기존 행은 last_seen_on 만 고친다(PATCH). cert_id 가 원천 전체 칸의 해시라 나머지 칸은 같고,
  first_seen_on 은 보내지도 않는다. 종전엔 first_seen_on 을 뺀 upsert 였는데 INSERT 단계의
  NOT NULL 검사(23502)에 걸려 2026-12-03 부터 갱신이 멈췄다.
<<<<<<< HEAD
★원천이 글자만 고친 같은 판정서는 이어 간다(206, settle_lineage). 새 표기를 새 행으로 넣되 first_seen_on 과
  lineage_id 를 옛 행에서 물려받고, 옛 행에는 superseded_by 만 적는다. 옛 행의 원본·날짜는 고치지 않는다.
  쓰는 순서는 새 행 → 기존 행 last_seen_on → 옛 표기 표시 → 업체 연결 → 스냅샷. 어디서 끊겨도 다시 돌리면
  같은 결과가 된다(짝은 DB 에 이미 넣었는지와 상관없이 목록 전체로 정한다).
★짝을 못 찾은 새 행이 목록의 MAX_NEW_SHARE 를 넘으면 적재하지 않고 exit 4 — 짝짓기 열쇠(사업자번호·완제/원료·
  유효기한)의 형식까지 바뀐 것으로 본다. 2026-12-24 실측은 565행이 글자만 바뀌었고 짝 없는 행은 약 5% 였다.
=======
★처음 보는 행이 목록의 MAX_NEW_SHARE 를 넘으면 적재하지 않고 exit 4. cert_id 가 전체 칸의 해시라
  원천이 칸 하나를 새로 채우기만 해도 전 행이 '새 행 + 사라진 행'이 된다(2026-12-24 실측: 제형군 칸을
  채우면서 567행 중 565행). 리포트의 identity_check 가 글자만 바뀐 같은 판정서와 진짜 증감을 가른다.
>>>>>>> origin/main
★이번 목록에 없는 행은 cert_id 를 --not-listed-output 에 남기고 로그·리포트에는 건수만 쓴다.
  사업자번호는 로그·산출물 어디에도 쓰지 않는다(DB 오류의 'Failing row' 내용도 뺀다).

행 정체성(cert_id): 원천 행 **전체 칸**의 정렬 JSON 해시. 같은 판정서가 갱신돼 유효기한이 바뀌면 새
행이 생기고 옛 행은 `last_seen_on` 이 멈춘다 — 그게 이력이다(지우지 않는다).

업체 연결: 적재 뒤 DB 함수 `grm_link_mfds_gmp_cert()`(142)를 부른다 — 사업자등록번호(BIZRNO) 우선,
없으면 업체명 원문 일치 → 법인격 표기만 접은 이름 일치. 모호하거나 번호가 어긋나면 연결하지 않고
`link_note` 에 사유를 남긴다(이 스크립트가 그 목록을 --unlinked-output 으로 쓴다).

모드:
  --probe    : 조회만. totalCount·원천 칸 합집합·칸별 채움 수·표본 3행을 출력(적재·연결 없음)
  --dry-run  : 전량 수집 + 기존 표와 비교(신규·갱신·사라진 행 수), 적재·연결 없음
  (기본)     : 전량 수집 → upsert → 연결 갱신 → 스냅샷 기록

exit: 0 정상 · 2 자격증명/수집 실패 · 3 전량 미수집(상한·부분 실패, 적재 없음) · 1 적재 실패 · 4 원천 형식 변경 의심(적재 없음)
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from grm_cli import BulkWriteError, BulkWriteRun

SCHEMA_VERSION = "grm-mfds-gmp-cert/v1"
ENDPOINT = (
    "https://apis.data.go.kr/1471000/DrugGmpStbltJgmtIssuStusService"
    "/getDrugGmpStbltJgmtIssuStusInq"
)
DATASET_URL = "https://www.data.go.kr/data/15097207/openapi.do"
PAGE_SIZE = 100
# 원천이 아무리 커져도 이 이상은 비정상(무한 루프 방지). totalCount 로 실제 필요 페이지를 계산한다.
HARD_MAX_PAGES = 400
# last_seen_on 갱신은 cert_id 목록을 주소에 싣는다(1건 49자) — 주소 길이 때문에 작게 나눈다.
TOUCH_BATCH = 100
<<<<<<< HEAD
# 짝을 못 찾은 새 행의 몫. 평소 한 달에 1~2%, 원천이 전 행을 고친 2026-12-24 에도 약 5% 였다.
=======
# 평소 한 달에 처음 보는 행은 1~2% 다(2026-12-03 실측 8/568).
>>>>>>> origin/main
MAX_NEW_SHARE = 0.2
_BIZRNO_RE = re.compile(r"(?<![0-9A-Za-z])\d{3}-?\d{2}-?\d{5}(?![0-9A-Za-z])")


def mask_bizrno(text: str) -> str:
    return _BIZRNO_RE.sub("<사업자번호 가림>", text)


def db_error(what: str, resp: Any) -> RuntimeError:
    """PostgREST 오류를 코드·메시지만으로. details('Failing row contains …')엔 행 내용이 통째로 있어 뺀다."""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 — JSON 이 아니면 본문은 쓰지 않는다
        body = None
    body = body if isinstance(body, dict) else {}
    return RuntimeError(mask_bizrno(
        f"{what} {resp.status_code}: code={body.get('code')} message={body.get('message')}"))

# ── 원천 행 → 저장 행 ─────────────────────────────────────────────────────────────

def _text(raw: dict[str, Any], key: str) -> str:
    v = raw.get(key)
    return "" if v is None else str(v).strip()


def parse_ymd(raw: str) -> str | None:
    raw = (raw or "").strip()
    m = re.fullmatch(r"(\d{4})-?(\d{2})-?(\d{2})", raw)
    if not m:
        return None
    try:
        return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
    except ValueError:
        return None


def cert_id(raw: dict[str, Any]) -> str:
    canon = json.dumps({k: raw[k] for k in sorted(raw)}, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"))
    return "gmpcert-" + hashlib.sha1(canon.encode("utf-8")).hexdigest()


def to_row(raw: dict[str, Any], snapshot_on: str) -> dict[str, Any]:
    return {
        "cert_id": cert_id(raw),
        "firm_name": _text(raw, "BSSH_NM"),
        "factory_addr": _text(raw, "FCTR_ADDR"),
        "product_kind": _text(raw, "KGMP_BGMP_NAME"),
        "dosage_group": _text(raw, "GMP_INGR_MM_GROUP_NAME"),
        "valid_until_raw": _text(raw, "VLD_PRD_YMD"),
        "valid_until": parse_ymd(_text(raw, "VLD_PRD_YMD")),
        "bizrno": _text(raw, "BIZRNO"),
        "raw": raw,
        "lineage_id": cert_id(raw),
        "first_seen_on": snapshot_on,
        "last_seen_on": snapshot_on,
    }


<<<<<<< HEAD
def _lineage(r: dict[str, Any]) -> str:
    return r.get("lineage_id") or r["cert_id"]


def _identity(r: dict[str, Any]) -> tuple:
    return (r.get("bizrno") or r.get("firm_name"), r.get("product_kind"), r.get("valid_until_raw"))


def _group(rows, key) -> dict[Any, list[dict[str, Any]]]:
    out: dict[Any, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(key(r), []).append(r)
    return out


def settle_lineage(have: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """새 행이 이미 아는 판정서의 새 표기인지 정한다. 이어진 새 행의 first_seen_on·lineage_id 를 바꿔 놓는다.

    짝: 업체(사업자번호, 없으면 이름)·완제/원료·유효기한이 같은 행이 양쪽에 하나씩일 때. 여럿이면 제조소 주소까지
    같은 하나끼리만. 그래도 못 정하면 잇지 않고 review 에 cert_id 를 남긴다.
    ★목록 쪽은 **목록 전체**로 센다. 새 행만 세면 일부만 넣고 끊긴 뒤 다시 돌릴 때 남은 행이 1:1 로 보여
      다른 짝이 된다.
    반환값에 업체명·사업자번호는 넣지 않는다."""
    listed = {r["cert_id"] for r in rows}
    new = [r for r in rows if r["cert_id"] not in have]
    gone = [r for c, r in sorted(have.items()) if c not in listed and not r.get("superseded_by")]
    settled = {_lineage(have[c]) for c in listed if c in have}     # 이미 새 표기가 들어가 있는 묶음
    heads = [max(g, key=lambda r: (r["last_seen_on"], r["first_seen_on"], r["cert_id"]))
             for lin, g in _group(gone, _lineage).items() if lin not in settled]
    by_gone, by_listed = _group(heads, _identity), _group(rows, _identity)

    def place(r):
        return " ".join((r.get("factory_addr") or "").split())

    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    review: list[dict[str, list[str]]] = []
    for k in sorted(by_gone.keys() & by_listed.keys(), key=str):
        gs, ls = by_gone[k], by_listed[k]
        if len(gs) == len(ls) == 1:
            found = [(gs[0], ls[0])]
        else:
            ga, la = _group(gs, place), _group(ls, place)
            found = [(ga[a][0], la[a][0]) for a in sorted(ga.keys() & la.keys())
                     if a and len(ga[a]) == len(la[a]) == 1]
        found = [(g, n) for g, n in found if n["cert_id"] not in have]
        pairs += found
        done = {r["cert_id"] for p in found for r in p}
        left = [r["cert_id"] for r in ls if r["cert_id"] not in done and r["cert_id"] not in have]
        if left:
            review.append({"gone": [r["cert_id"] for r in gs if r["cert_id"] not in done], "new": left})

    first_seen: dict[str, str] = {}
    for r in have.values():
        lin = _lineage(r)
        first_seen[lin] = min(first_seen.get(lin, r["first_seen_on"]), r["first_seen_on"])
    changed: Counter[str] = Counter()
    for g, n in pairs:
        n["lineage_id"], n["first_seen_on"] = _lineage(g), first_seen[_lineage(g)]
        for f in ("firm_name", "factory_addr", "dosage_group"):
            a, b = g.get(f) or "", n.get(f) or ""
            if a != b:
                changed[f + ("_filled" if not a else "_emptied" if not b else "_changed")] += 1

    # 짝 없는 것 가운데 업체명·완제/원료·유효기한은 같고 사업자번호만 다른 것도 사람이 본다.
    paired = {r["cert_id"] for p in pairs for r in p} | {c for v in review for c in v["gone"] + v["new"]}
    def by_name(r):
        return (r.get("firm_name"), r.get("product_kind"), r.get("valid_until_raw"))
    rest_gone = _group([r for r in heads if r["cert_id"] not in paired], by_name)
    rest_new = _group([r for r in new if r["cert_id"] not in paired], by_name)
    review += [{"gone": [r["cert_id"] for r in rest_gone[k]], "new": [r["cert_id"] for r in rest_new[k]]}
               for k in sorted(rest_gone.keys() & rest_new.keys(), key=str)]

    # 옛 표기 표시는 짝이 아니라 묶음으로 정한다 — 새 행만 넣고 끊긴 실행을 이어받을 수 있다.
    current: dict[str, str] = {}
    for r in sorted(rows, key=lambda r: r["cert_id"]):
        current.setdefault(_lineage(have.get(r["cert_id"], r)), r["cert_id"])
    supersede = {r["cert_id"]: current[_lineage(r)] for r in gone if _lineage(r) in current}
    return {"new": new, "gone": gone, "supersede": supersede, "review": review,
            "new_unpaired": len(new) - len(pairs), "changed_fields": dict(sorted(changed.items()))}
=======
def compare_identity(gone: list[dict[str, Any]], new: list[dict[str, Any]]) -> dict[str, Any]:
    """사라진 행과 새 행을 업체(사업자번호, 없으면 이름)·완제/원료·유효기한으로 짝짓는다.

    짝이 맞으면 같은 판정서의 글자만 바뀐 것으로 본다. 한 열쇠에 1:1 일 때만 pairs 에 넣고 바뀐 칸을 센다.
    반환값에 사업자번호는 들어가지 않는다."""
    def key(r):
        return (r.get("bizrno") or r.get("firm_name"), r.get("product_kind"), r.get("valid_until_raw"))
    g: dict[Any, list] = {}
    n: dict[Any, list] = {}
    for rows, by in ((gone, g), (new, n)):
        for r in rows:
            by.setdefault(key(r), []).append(r)
    matched = sum(min(len(g[k]), len(n[k])) for k in g.keys() & n.keys())
    pairs = {g[k][0]["cert_id"]: n[k][0]["cert_id"] for k in g.keys() & n.keys()
             if len(g[k]) == len(n[k]) == 1}
    changed: Counter[str] = Counter()
    for k in g.keys() & n.keys():
        if len(g[k]) == len(n[k]) == 1:
            for f in ("firm_name", "factory_addr", "dosage_group"):
                a, b = g[k][0].get(f) or "", n[k][0].get(f) or ""
                if a != b:
                    changed[f + ("_filled" if not a else "_emptied" if not b else "_changed")] += 1
    return {"same_cert_text_changed": matched, "one_to_one": len(pairs),
            "changed_fields": dict(sorted(changed.items())),
            "gone_unmatched": len(gone) - matched, "new_unmatched": len(new) - matched,
            "pairs": pairs}
>>>>>>> origin/main


# ── 수집 ─────────────────────────────────────────────────────────────────────────

def fetch_all(service_key: str, *, http_get=None, page_size: int = PAGE_SIZE,
              hard_max: int = HARD_MAX_PAGES) -> dict[str, Any]:
    """전 페이지를 받는다. 반환: items·total_count·pages·complete·errors."""
    if http_get is None:
        from grm_common import http_get_json as http_get  # 지연 import(테스트 무의존)
    from grm_common import datago_extract_items

    items: list[dict[str, Any]] = []
    errors: list[str] = []
    total = None
    page = 1
    while page <= hard_max:
        params = {"serviceKey": service_key, "pageNo": page, "numOfRows": page_size,
                  "type": "json"}
        try:
            data = http_get(ENDPOINT, params=params)
            raw_items, _resp_page, _num_rows, total_count, status = datago_extract_items(data)
            if not status.startswith("00:"):
                raise RuntimeError(f"API status {status}")
        except Exception as e:  # noqa: BLE001 — 페이지 단위 실패는 기록하고 다음으로
            msg = str(e).replace(service_key, "***") if service_key else str(e)
            errors.append(f"page={page}: {msg}")
            page += 1
            if total is not None and (page - 1) * page_size >= total:
                break
            if total is None and len(errors) >= 3:
                break
            continue
        if total is None:
            total = int(total_count or 0)
        if not raw_items:
            break
        items.extend(r for r in raw_items if isinstance(r, dict))
        if page * page_size >= (total or 0):
            break
        page += 1
    complete = (total is not None and not errors and len(items) >= total)
    return {"items": items, "total_count": total, "pages": page, "complete": complete,
            "errors": errors}


def probe_report(items: list[dict[str, Any]], total: int | None) -> dict[str, Any]:
    keys: Counter[str] = Counter()
    filled: Counter[str] = Counter()
    for r in items:
        for k, v in r.items():
            keys[k] += 1
            if v not in (None, ""):
                filled[k] += 1
    return {"total_count": total, "fetched": len(items),
            "keys": {k: {"present": keys[k], "filled": filled[k]} for k in sorted(keys)},
            "samples": [{k: ("<가림>" if k == "BIZRNO" and v else v) for k, v in r.items()}
                        for r in items[:3]]}


# ── Supabase(PostgREST) ──────────────────────────────────────────────────────────

class Rest:
    def __init__(self, url: str, key: str):
        import requests
        self.r = requests
        self.base = url.rstrip("/") + "/rest/v1"
        self.h = {"apikey": key, "Authorization": f"Bearer {key}",
                  "Content-Type": "application/json"}

    def get_all(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        step = 1000
        offset = 0
        while True:
            h = {**self.h, "Range-Unit": "items", "Range": f"{offset}-{offset + step - 1}"}
            resp = self.r.get(f"{self.base}/{path}", params=params, headers=h, timeout=60)
            resp.raise_for_status()
            batch = resp.json()
            out.extend(batch)
            if len(batch) < step:
                return out
            offset += step

    def has_lineage(self) -> bool:
        """migration 206 이 적용됐는가."""
        resp = self.r.get(f"{self.base}/mfds_gmp_cert", params={"select": "lineage_id,superseded_by", "limit": "1"},
                          headers={**self.h, "Range-Unit": "items", "Range": "0-0"}, timeout=60)
        if resp.status_code < 300:
            return True
        err = db_error("select mfds_gmp_cert", resp)
        if "code=42703" in str(err):                       # undefined_column
            return False
        raise err

    def rpc(self, name: str, body: dict[str, Any] | None = None) -> Any:
        resp = self.r.post(f"{self.base}/rpc/{name}", headers=self.h, json=body or {}, timeout=120)
        if resp.status_code >= 300:
            raise db_error(f"rpc {name}", resp)
        return resp.json()

    def touch_last_seen(self, cert_ids: list[str], seen_on: str, *, bulk: BulkWriteRun) -> None:
<<<<<<< HEAD
        """기존 행의 last_seen_on 만 고친다. 고친 행 수가 보낸 수와 다르면 멈춘다.

        목록에 있는 행은 옛 표기일 수 없으므로 superseded_by 를 비운다(원천이 옛 표기로 되돌린 경우)."""
=======
        """기존 행의 last_seen_on 만 고친다. 고친 행 수가 보낸 수와 다르면 멈춘다."""
>>>>>>> origin/main
        h = {**self.h, "Prefer": "return=representation"}

        def send(batch, _offset):
            resp = self.r.patch(f"{self.base}/mfds_gmp_cert",
                                params={"cert_id": f"in.({','.join(batch)})", "select": "cert_id"},
<<<<<<< HEAD
                                headers=h, json={"last_seen_on": seen_on, "superseded_by": None},
                                timeout=120)
=======
                                headers=h, json={"last_seen_on": seen_on}, timeout=120)
>>>>>>> origin/main
            if resp.status_code >= 300:
                raise db_error("update mfds_gmp_cert", resp)
            touched = len(resp.json())
            if touched != len(batch):
                raise RuntimeError(f"update mfds_gmp_cert: {len(batch)}행 중 {touched}행만 갱신됨")

        bulk.write(cert_ids, send, batch_size=TOUCH_BATCH)

<<<<<<< HEAD
    def supersede(self, pairs: list[tuple[str, str]], *, bulk: BulkWriteRun) -> None:
        """옛 표기 행에 새 표기 행을 적는다(206). 고친 행 수가 보낸 수와 다르면 멈춘다."""
        def send(batch, _offset):
            done = self.rpc("grm_mfds_gmp_cert_supersede", {"p_pairs": dict(batch)})
            if done != len(batch):
                raise RuntimeError(f"supersede mfds_gmp_cert: {len(batch)}행 중 {done}행만 표시됨")

        bulk.write(pairs, send)

=======
>>>>>>> origin/main
    def upsert(self, table: str, rows: list[dict[str, Any]], on_conflict: str,
               *, bulk: BulkWriteRun | None = None, keep_existing: bool = False) -> None:
        """keep_existing=True 면 이미 있는 행은 건드리지 않는다(새 행 넣기 전용)."""
        how = "ignore" if keep_existing else "merge"
        h = {**self.h, "Prefer": f"resolution={how}-duplicates,return=minimal"}

        def send(batch, _offset):
            resp = self.r.post(f"{self.base}/{table}", params={"on_conflict": on_conflict},
                               headers=h, data=json.dumps(batch, ensure_ascii=False)
                               .encode("utf-8"), timeout=120)
            if resp.status_code >= 300:
                raise db_error(f"upsert {table}", resp)

        (bulk or BulkWriteRun()).write(rows, send)


# ── main ─────────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    # 좁은 콘솔 인코딩(Windows cp949 등)에서도 한글·기호 출력이 죽지 않게(test_cli_stdout_encoding).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--output", default="mfds_gmp_cert_report.json")
    ap.add_argument("--unlinked-output", default="mfds_gmp_cert_unlinked.json")
    ap.add_argument("--not-listed-output", default="mfds_gmp_cert_not_listed.json")
    a = ap.parse_args(argv)

    key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "")
    if not key:
        print("DATA_GO_KR_SERVICE_KEY 필요", file=sys.stderr)
        return 2
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    got = fetch_all(key)
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "snapshot_on": today,
        "total_count": got["total_count"], "fetched": len(got["items"]),
        "complete": got["complete"], "errors": got["errors"],
    }
    if a.probe:
        report.update(probe_report(got["items"], got["total_count"]))
        Path(a.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
        print(json.dumps({k: report[k] for k in ("total_count", "fetched", "complete", "errors",
                                                 "keys")}, ensure_ascii=False, indent=2))
        return 0 if got["items"] else 2
    if not got["items"]:
        Path(a.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        return 2

    rows_by_id: dict[str, dict[str, Any]] = {}
    for raw in got["items"]:
        row = to_row(raw, today)
        rows_by_id.setdefault(row["cert_id"], row)
    rows = list(rows_by_id.values())
    report["distinct_rows"] = len(rows)
    report["exact_duplicate_source_rows"] = len(got["items"]) - len(rows)

    url, skey = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not (url and skey):
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 필요", file=sys.stderr)
        return 2
    rest = Rest(url, skey)
    lineage_ready = rest.has_lineage()
    have = {r["cert_id"]: r for r in rest.get_all(
        # 정렬이 없으면 1000행을 넘을 때 페이지 사이에서 행이 빠져 기존 행을 새 행으로 볼 수 있다.
        "mfds_gmp_cert", {"select": "cert_id,first_seen_on,last_seen_on,firm_name,bizrno,factory_addr,"
<<<<<<< HEAD
                                    "product_kind,dosage_group,valid_until_raw"
                                    + (",lineage_id,superseded_by" if lineage_ready else ""),
                          "order": "cert_id"},
    )}
    plan = settle_lineage(have, rows)
    new = plan["new"]
    # 오늘 이미 찍은 행은 다시 보내지 않는다(같은 KST 날짜 재실행).
    old = [r["cert_id"] for r in rows if r["cert_id"] in have
           and (have[r["cert_id"]]["last_seen_on"] != today or have[r["cert_id"]].get("superseded_by"))]
    # 처음 보는 판정서 — 표기만 바뀐 행은 처음 본 날을 물려받아 여기 들지 않는다.
    first_seen_today = sum(have.get(r["cert_id"], r)["first_seen_on"] == today for r in rows)
    report.update({"existing_rows": len(have), "rows_to_insert": len(new), "new_rows": first_seen_today,
                   "rows_to_update": len(old), "lineage_ready": lineage_ready,
=======
                                    "product_kind,dosage_group,valid_until_raw",
                          "order": "cert_id"},
    )}
    new = [r for r in rows if r["cert_id"] not in have]
    new_today = len(new) + sum(have.get(r["cert_id"], {}).get("first_seen_on") == today for r in rows)
    # 오늘 이미 찍은 행은 다시 보내지 않는다(같은 KST 날짜 재실행).
    old = [r["cert_id"] for r in rows
           if r["cert_id"] in have and have[r["cert_id"]]["last_seen_on"] != today]
    report.update({"existing_rows": len(have), "new_rows": new_today, "rows_to_update": len(old),
>>>>>>> origin/main
                   "source_firms": len({r["firm_name"] for r in rows}),
                   "source_bizrnos": len({r["bizrno"] for r in rows if r["bizrno"]})})

    if got["complete"]:
<<<<<<< HEAD
        supersede = plan["supersede"]
        missing = [r for r in plan["gone"] if r["cert_id"] not in supersede]
        report["rows_to_supersede"] = len(supersede)
        report["not_in_this_listing"] = len(missing)
        # 마지막으로 목록에서 본 날짜별 건수 — 이번에 빠진 것과 전부터 빠져 있던 것을 가른다.
        report["not_in_this_listing_by_last_seen"] = dict(sorted(
            Counter(r["last_seen_on"] for r in missing).items()))
        report["identity_check"] = {"new_unpaired": plan["new_unpaired"],
                                    "changed_fields": plan["changed_fields"],
                                    "review_groups": len(plan["review"])}
        Path(a.not_listed_output).write_text(json.dumps(
            {"snapshot_on": today, "count": len(missing),
             "rows": [{k: r[k] for k in ("cert_id", "first_seen_on", "last_seen_on")} for r in missing],
             "superseded": supersede, "review": plan["review"]},
=======
        gone = sorted(set(have) - set(rows_by_id))
        report["not_in_this_listing"] = len(gone)
        check = compare_identity([have[c] for c in gone], new)
        pairs = check.pop("pairs")
        report["identity_check"] = check
        # 마지막으로 목록에서 본 날짜별 건수 — 이번에 빠진 것과 전부터 빠져 있던 것을 가른다.
        report["not_in_this_listing_by_last_seen"] = dict(sorted(
            Counter(have[c]["last_seen_on"] for c in gone).items()))
        Path(a.not_listed_output).write_text(json.dumps(
            {"snapshot_on": today, "count": len(gone),
             "rows": [{"cert_id": c, "first_seen_on": have[c]["first_seen_on"],
                       "last_seen_on": have[c]["last_seen_on"],
                       "same_cert_new_id": pairs.get(c)} for c in gone]},
>>>>>>> origin/main
            ensure_ascii=False, indent=2), "utf-8")
    else:
        report["not_in_this_listing"] = None      # 다 받지 못한 날은 판정하지 않는다

    # 같은 날 이어 돌리는 경우(오늘 넣은 행만 있음)는 첫 적재로 본다.
    had_before = any(r["first_seen_on"] < today for r in have.values())
<<<<<<< HEAD
    report["blocked"] = bool(had_before and plan["new_unpaired"] > MAX_NEW_SHARE * len(rows))

    rc = 0
    if report["blocked"] and not a.dry_run and got["complete"]:
        report["append_error"] = (f"짝을 못 찾은 새 행이 {plan['new_unpaired']}/{len(rows)} — 원천 형식이 바뀐 것으로 보여 "
                                  "적재하지 않았다. identity_check 를 본다")
        rc = 4
    elif not lineage_ready and not a.dry_run and got["complete"]:
        report["append_error"] = "migration 206(lineage_id·superseded_by)이 적용되지 않아 적재하지 않았다"
        rc = 1
    elif not a.dry_run and got["complete"]:
        try:
            bulk = BulkWriteRun()
            marks = sorted(supersede.items())
=======
    report["blocked"] = bool(had_before and len(new) > MAX_NEW_SHARE * len(rows))

    rc = 0
    if report["blocked"] and not a.dry_run and got["complete"]:
        report["append_error"] = (f"처음 보는 행이 {len(new)}/{len(rows)} — 원천 형식이 바뀐 것으로 보여 "
                                  "적재하지 않았다. identity_check 를 본다")
        rc = 4
    elif not a.dry_run and got["complete"]:
        try:
            bulk = BulkWriteRun()
>>>>>>> origin/main
            pending = len(new) + len(old)
            rest.upsert("mfds_gmp_cert", new[:bulk.remaining - 1], "cert_id", bulk=bulk,
                        keep_existing=True)
            if old:
                rest.touch_last_seen(old[:bulk.remaining - 1], today, bulk=bulk)
            if pending > bulk.attempted:
                raise BulkWriteError(
                    f"snapshot deferred: {pending - bulk.attempted} rows remain; rerun on the same KST date"
                )
            # 새 표기 행이 모두 들어간 뒤에만 옛 행을 표시한다 — 화면에서 판정서가 빠지는 틈이 없게.
            sent = marks[:bulk.remaining - 1]
            rest.supersede(sent, bulk=bulk)
            if len(sent) < len(marks):
                raise BulkWriteError(
                    f"snapshot deferred: {len(marks) - len(sent)} rows remain; rerun on the same KST date"
                )
            link = rest.rpc("grm_link_mfds_gmp_cert")
            report["link"] = link
            unlinked = rest.get_all("mfds_gmp_cert", {
                "select": "cert_id,firm_name,factory_addr,link_note,"
                          "candidate_firm_key,candidate_method,candidate_confidence,candidate_evidence",
                "firm_key": "is.null", "superseded_by": "is.null", "order": "link_note,firm_name"})
            Path(a.unlinked_output).write_text(
                mask_bizrno(json.dumps(unlinked, ensure_ascii=False, indent=2)), "utf-8")
            rest.upsert("mfds_gmp_cert_snapshot", [{
                "snapshot_on": today, "total_count": got["total_count"],
                "fetched": len(got["items"]), "distinct_rows": len(rows),
                "new_rows": first_seen_today, "complete": got["complete"],
                "linked_rows": link.get("linked_rows"), "unlinked_rows": link.get("unlinked_rows"),
                "report": report}], "snapshot_on", bulk=bulk)
        except Exception as e:  # noqa: BLE001
            report["append_error"] = mask_bizrno(str(e))
            rc = 1
    if rc == 0 and not got["complete"]:
        rc = 3
    Path(a.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())
