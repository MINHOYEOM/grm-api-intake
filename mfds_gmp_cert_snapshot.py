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
★처음 보는 행이 목록의 MAX_NEW_SHARE 를 넘으면 적재하지 않고 exit 4. cert_id 가 전체 칸의 해시라
  원천이 칸 하나를 새로 채우기만 해도 전 행이 '새 행 + 사라진 행'이 된다(2026-12-24 실측: 제형군 칸을
  채우면서 567행 중 565행). 리포트의 identity_check 가 글자만 바뀐 같은 판정서와 진짜 증감을 가른다.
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
# 평소 한 달에 처음 보는 행은 1~2% 다(2026-12-03 실측 8/568).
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
        "first_seen_on": snapshot_on,
        "last_seen_on": snapshot_on,
    }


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


def measure(gone, new, rows):
    """[측정 전용 — 합치지 않는다] 건수와 제형군 표기만. 업체명·사업자번호는 넣지 않는다."""
    from collections import defaultdict
    biz = lambda r: r.get("bizrno") or r.get("firm_name")
    def split(gl, nl, key):
        g, n = defaultdict(list), defaultdict(list)
        for r in gl: g[key(r)].append(r)
        for r in nl: n[key(r)].append(r)
        shapes = Counter(f"{len(g[k])}:{len(n[k])}" for k in set(g) & set(n))
        gu = [r for k in g for r in (g[k] if k not in n else [])]
        nu = [r for k in n for r in (n[k] if k not in g else [])]
        return shapes, gu, nu, [(g[k][0], n[k][0]) for k in set(g) & set(n) if len(g[k]) == len(n[k]) == 1], \
            [(g[k], n[k]) for k in set(g) & set(n) if not len(g[k]) == len(n[k]) == 1]
    k3 = lambda r: (biz(r), r["product_kind"], r["valid_until_raw"])
    s3, gu, nu, pairs, multi = split(gone, new, k3)
    out = {"key3_shapes": dict(s3), "gone_no_key": len(gu), "new_no_key": len(nu),
           "gone_no_key_by_seen": dict(Counter(r["last_seen_on"] for r in gu)),
           "gone_in_key_by_seen": dict(Counter(r["last_seen_on"] for p in pairs for r in p[:1]))}
    out["multi"] = [{"gone": [[r["last_seen_on"], r["dosage_group"], len(r["factory_addr"])] for r in a],
                     "new": [[r["dosage_group"], len(r["factory_addr"])] for r in b],
                     "addr_equal": sorted({" ".join(r["factory_addr"].split()) for r in a}
                                          & {" ".join(r["factory_addr"].split()) for r in b}).__len__()} for a, b in multi]
    s2, gu2, nu2, p2, m2 = split(gu, nu, lambda r: (biz(r), r["product_kind"]))
    out["after_kind_shapes"] = dict(s2)
    out["renewed_later"] = sum(b["valid_until_raw"] > a["valid_until_raw"] for a, b in p2)
    out["date_earlier"] = sum(b["valid_until_raw"] < a["valid_until_raw"] for a, b in p2)
    s1, gu1, nu1, _, _ = split(gu2, nu2, lambda r: (r["firm_name"], r["product_kind"], r["valid_until_raw"]))
    out["same_name_other_biz"] = dict(s1)
    out["gone_left"], out["new_left"] = len(gu1), len(nu1)
    allbiz = {biz(r) for r in rows}
    out["gone_left_firm_still_listed"] = sum(biz(r) in allbiz for r in gu1)
    out["gone_left_expired"] = sum((r["valid_until_raw"] or "9") < dt.date.today().isoformat() for r in gu1)
    out["gone_left_ids"] = [r["cert_id"] for r in gu1]
    norm = lambda t: " ".join((t or "").split())
    ch = Counter((a["dosage_group"], b["dosage_group"]) for a, b in pairs if a["dosage_group"] != b["dosage_group"])
    out["dosage_examples"] = [[a, b, n] for (a, b), n in ch.most_common(45)]
    strip = lambda t: re.sub(r"(비무균|무균)-[^-,()]+-", "", t)
    parts = lambda t: set(re.split(r"\s*,\s*(?![^()]*\))", strip(t))) - {""}
    items = lambda t: set(re.findall(r"[가-힣]+제(?:\([가-힣]+\))?", strip(t)))
    d = Counter()
    for a, b in pairs:
        x, y = a["dosage_group"], b["dosage_group"]
        if not x: d["빈칸→채움" if y else "빈칸 그대로"] += 1
        elif x == y: d["그대로"] += 1
        elif parts(x) == parts(y): d["앞머리만 붙음"] += 1
        elif items(x) <= items(y): d["제형 늘거나 같음"] += 1
        else:
            d["제형 일부 빠짐"] += 1
            out.setdefault("dosage_lost", []).append([a["firm_name"], a["product_kind"], x, y, norm(a["factory_addr"]), norm(b["factory_addr"]), a["valid_until_raw"], a["cert_id"], b["cert_id"]])
    out["dosage_kinds"] = dict(d)
    out["addr"] = dict(Counter("같음" if norm(a["factory_addr"]) == norm(b["factory_addr"]) else
                               "빈칸→채움" if not norm(a["factory_addr"]) else
                               "앞부분 같고 늘어남" if norm(b["factory_addr"]).startswith(norm(a["factory_addr"])) else
                               "줄어듦" if norm(a["factory_addr"]).startswith(norm(b["factory_addr"])) else "표기 바뀜"
                               for a, b in pairs))
    out["addr_odd"] = [[a["firm_name"], a["product_kind"], a["valid_until_raw"], norm(a["factory_addr"]), norm(b["factory_addr"]), a["dosage_group"], b["dosage_group"]] for a, b in pairs if norm(a["factory_addr"]) and not norm(b["factory_addr"]).startswith(norm(a["factory_addr"]))]
    out["name_changed_same_biz"] = sum(a["firm_name"] != b["firm_name"] for a, b in pairs)
    full = Counter(k3(r) for r in rows)
    out["key3_dup_in_listing"] = {"keys": sum(v > 1 for v in full.values()), "rows": sum(v for v in full.values() if v > 1)}
    ka = Counter((*k3(r), norm(r["factory_addr"])) for r in rows)
    out["key3_addr_dup_in_listing"] = {"keys": sum(v > 1 for v in ka.values()), "rows": sum(v for v in ka.values() if v > 1)}
    out["dosage_empty_now"] = sum(not r["dosage_group"] for r in rows)
    out["dosage_max_len"] = max(len(r["dosage_group"]) for r in rows)
    out["dosage_median_len"] = sorted(len(r["dosage_group"]) for r in rows)[len(rows) // 2]
    return out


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

    def rpc(self, name: str, body: dict[str, Any] | None = None) -> Any:
        resp = self.r.post(f"{self.base}/rpc/{name}", headers=self.h, json=body or {}, timeout=120)
        if resp.status_code >= 300:
            raise db_error(f"rpc {name}", resp)
        return resp.json()

    def touch_last_seen(self, cert_ids: list[str], seen_on: str, *, bulk: BulkWriteRun) -> None:
        """기존 행의 last_seen_on 만 고친다. 고친 행 수가 보낸 수와 다르면 멈춘다."""
        h = {**self.h, "Prefer": "return=representation"}

        def send(batch, _offset):
            resp = self.r.patch(f"{self.base}/mfds_gmp_cert",
                                params={"cert_id": f"in.({','.join(batch)})", "select": "cert_id"},
                                headers=h, json={"last_seen_on": seen_on}, timeout=120)
            if resp.status_code >= 300:
                raise db_error("update mfds_gmp_cert", resp)
            touched = len(resp.json())
            if touched != len(batch):
                raise RuntimeError(f"update mfds_gmp_cert: {len(batch)}행 중 {touched}행만 갱신됨")

        bulk.write(cert_ids, send, batch_size=TOUCH_BATCH)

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
    have = {r["cert_id"]: r for r in rest.get_all(
        # 정렬이 없으면 1000행을 넘을 때 페이지 사이에서 행이 빠져 기존 행을 새 행으로 볼 수 있다.
        "mfds_gmp_cert", {"select": "cert_id,first_seen_on,last_seen_on,firm_name,bizrno,factory_addr,"
                                    "product_kind,dosage_group,valid_until_raw",
                          "order": "cert_id"},
    )}
    new = [r for r in rows if r["cert_id"] not in have]
    new_today = len(new) + sum(have.get(r["cert_id"], {}).get("first_seen_on") == today for r in rows)
    # 오늘 이미 찍은 행은 다시 보내지 않는다(같은 KST 날짜 재실행).
    old = [r["cert_id"] for r in rows
           if r["cert_id"] in have and have[r["cert_id"]]["last_seen_on"] != today]
    report.update({"existing_rows": len(have), "new_rows": new_today, "rows_to_update": len(old),
                   "source_firms": len({r["firm_name"] for r in rows}),
                   "source_bizrnos": len({r["bizrno"] for r in rows if r["bizrno"]})})

    if got["complete"]:
        gone = sorted(set(have) - set(rows_by_id))
        report["not_in_this_listing"] = len(gone)
        check = compare_identity([have[c] for c in gone], new)
        pairs = check.pop("pairs")
        report["identity_check"] = check
        report["measure"] = measure([have[c] for c in gone], new, rows)
        # 마지막으로 목록에서 본 날짜별 건수 — 이번에 빠진 것과 전부터 빠져 있던 것을 가른다.
        report["not_in_this_listing_by_last_seen"] = dict(sorted(
            Counter(have[c]["last_seen_on"] for c in gone).items()))
        Path(a.not_listed_output).write_text(json.dumps(
            {"snapshot_on": today, "count": len(gone),
             "rows": [{"cert_id": c, "first_seen_on": have[c]["first_seen_on"],
                       "last_seen_on": have[c]["last_seen_on"],
                       "same_cert_new_id": pairs.get(c)} for c in gone]},
            ensure_ascii=False, indent=2), "utf-8")
    else:
        report["not_in_this_listing"] = None      # 다 받지 못한 날은 판정하지 않는다

    # 같은 날 이어 돌리는 경우(오늘 넣은 행만 있음)는 첫 적재로 본다.
    had_before = any(r["first_seen_on"] < today for r in have.values())
    report["blocked"] = bool(had_before and len(new) > MAX_NEW_SHARE * len(rows))

    rc = 0
    if report["blocked"] and not a.dry_run and got["complete"]:
        report["append_error"] = (f"처음 보는 행이 {len(new)}/{len(rows)} — 원천 형식이 바뀐 것으로 보여 "
                                  "적재하지 않았다. identity_check 를 본다")
        rc = 4
    elif not a.dry_run and got["complete"]:
        try:
            bulk = BulkWriteRun()
            pending = len(new) + len(old)
            rest.upsert("mfds_gmp_cert", new[:bulk.remaining - 1], "cert_id", bulk=bulk,
                        keep_existing=True)
            if old:
                rest.touch_last_seen(old[:bulk.remaining - 1], today, bulk=bulk)
            if pending > bulk.attempted:
                raise BulkWriteError(
                    f"snapshot deferred: {pending - bulk.attempted} rows remain; rerun on the same KST date"
                )
            link = rest.rpc("grm_link_mfds_gmp_cert")
            report["link"] = link
            unlinked = rest.get_all("mfds_gmp_cert", {
                "select": "cert_id,firm_name,factory_addr,link_note,"
                          "candidate_firm_key,candidate_method,candidate_confidence,candidate_evidence",
                "firm_key": "is.null", "order": "link_note,firm_name"})
            Path(a.unlinked_output).write_text(
                mask_bizrno(json.dumps(unlinked, ensure_ascii=False, indent=2)), "utf-8")
            rest.upsert("mfds_gmp_cert_snapshot", [{
                "snapshot_on": today, "total_count": got["total_count"],
                "fetched": len(got["items"]), "distinct_rows": len(rows),
                "new_rows": new_today, "complete": got["complete"],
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
