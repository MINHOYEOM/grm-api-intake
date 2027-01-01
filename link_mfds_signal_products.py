#!/usr/bin/env python3
"""식약처 회수·행정처분을 허가 제품에 잇는다 → 223(mfds_signal_scope·mfds_signal_product·mfds_ingredient_key).

앞서 있어야 하는 것: 222 허가 자료(mfds_permit_sync.py 의 전체 받기). 이 도구는 거기에 **없는 품목코드만** 따로 조회한다.

하는 일
  1. raw_signals 의 회수·처분에서 품목코드 전부·본문의 제품·처분 범위를 꺼낸다(grm_mfds_signal_products).
  2. 코드가 없는 제품은 같은 업체의 허가 제품 이름과 전체가 같을 때만 잇는다.
  3. 허가 자료에 없는 코드는 --max-lookups 만큼 허가정보 API → 의약품안전나라 품목구분 순으로 확인한다.
  4. 성분코드마다 견줄 키를 계산한다(grm_ingredient_match).
  5. 행정처분에서 제조가 멈추는 범위와 기간을 읽어 표 mfds_signal_stop 을 바꾼다(mfds_consign_stop, 238). 238 이 운영에 없으면 건너뛴다.

  6. 허가 회사의 회원 목록을 불러, 그 회사가 받은 회수·처분 가운데 목록에 없는 것을 센다(248 member_signal_own_missing).
     하루에 지난번 빠졌던 회사·새 문서의 회사·요일 몫만 1곳씩 쉬며 보고, 느리면 바로 멈춘다(2027-01-01 운영 DB 멈춤).
     문서 번호만 남긴다. 1건이라도 있으면 실행 기록에 오류로 적고 워크플로가 이슈를 연다. 연결은 끝난 것이라 끝 상태는 바꾸지 않는다.

기본은 미리보기다. --apply 일 때만 쓴다. 허가정보·의약품안전나라 호출은 --max-lookups 를 줄 때만 한다(기본 0).
이어하기: 원문과 규칙이 그대로이고 다 이어진 시그널, 이미 확인한 코드, 그대로인 키는 건너뛴다.
          중간에 멈추면 같은 명령을 다시 돌리면 된다.
끝 상태: 0 = 다 했음(남은 것은 보고의 remaining), 1 = 이번 조회가 오류를 냄(다시 돌릴 것), 2 = 설정·선행 자료가 없음.
확인했으나 찾지 못함: 허가정보 API 에 없고 의약품안전나라가 의약품이라 하거나(원료의약품 — 허가정보 API 가 담지 않는다)
          의약품안전나라에서도 찾지 못하는 코드(허가가 정리된 제품)는 두 번 물어 같은 답이면 날짜와 함께 남기고
          30일 뒤에 다시 묻는다. 이것은 오류가 아니다.
환경변수: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, (조회할 때) DATA_GO_KR_SERVICE_KEY, MFDS_HTTP_PROXY. 값은 로그에 남기지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import zlib
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable

import findings_supabase_append as fsa
import findings_supabase_backfill as fsb
import grm_ingredient_match as gim
import grm_mfds_signal_products as gsp
import mfds_consign_stop
from grm_cli import BulkWriteRun
from grm_common import log

KST = timezone(timedelta(hours=9))
KINDS = ("recall-quality", "admin-action")
INPUT_FIELDS = ("ITEM_SEQ", "PRDUCT", "ENTRPS", "ITEM_NAME", "ENTP_NAME", "ADM_DISPS_NAME", "EXPOSE_CONT")
# 키를 만드는 규칙이 바뀌면 올린다 — 저장된 키를 모두 다시 계산한다.
KEY_RULE_VERSION = "ingredient-match/v1"
# 허가정보 API 가 원래 담지 않는 품목구분. 이 밖의 구분인데 0건이면 API 쪽 문제일 수 있어 '없음'으로 굳히지 않는다.
OUTSIDE_PERMIT_API = frozenset({"한약(생약)제제등", "의약외품"})
# 두 번 물어 같은 답이면 '확인했으나 찾지 못함'으로 남기고 이만큼 지나 다시 묻는다
RECHECK_DAYS = 30
SIGNAL_BATCH = 100
KEY_BATCH = 500
IN_CHUNK = 100
FIRM_CHUNK = 20      # 한글 이름은 주소에서 글자당 9자로 늘어난다 — 주소가 너무 길어지지 않게


class Db:
    """PostgREST 읽기·쓰기. 시험에서는 같은 모양의 가짜로 바꾼다."""

    def __init__(self, url: str, key: str) -> None:
        self.url, self._key = url, key

    def rows(self, table: str, select: str, order: str, **filters: str) -> list[dict[str, Any]]:
        return fsb._fetch_all_pages(self.url, self._key, table, select=select, page_size=500,
                                    order=order, extra_params=filters or None)

    def _post(self, path: str, body: Any, prefer: str) -> None:
        import requests
        resp = requests.post(f"{self.url}/rest/v1/{path}", json=body, timeout=120, headers={
            "apikey": self._key, "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json", "Prefer": prefer})
        if resp.status_code >= 300:
            raise RuntimeError(f"{path} HTTP {resp.status_code}: {resp.text[:200]}")

    def rpc(self, name: str, body: dict[str, Any]) -> None:
        self._post(f"rpc/{name}", body, "return=minimal")

    def present(self) -> dict[str, bool]:
        """운영에 223 표(signal_product)와 227 표지 함수(own_recalls)가 있는지. 없으면 404(PostgREST 가 모르는 이름) — 그 밖의 오류는 그대로 올린다."""
        import requests
        head = {"apikey": self._key, "Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        got = {}
        for name, call in (("signal_product", lambda: requests.get(f"{self.url}/rest/v1/mfds_signal_scope",
                                                        params={"select": "raw_signal_id", "limit": "0"},
                                                        headers=head, timeout=30)),
                           ("own_recalls", lambda: requests.post(f"{self.url}/rest/v1/rpc/mfds_member_signal_own_ready",
                                                         json={}, headers=head, timeout=30))):
            resp = call()
            if resp.status_code == 404:
                got[name] = False
            elif resp.status_code < 300:
                got[name] = True
            else:
                raise RuntimeError(f"{name} 확인 HTTP {resp.status_code}")
        return got

    def _call(self, name: str, body: dict[str, Any], timeout: float = 120) -> Any:
        """값을 돌려받는 함수 호출. 운영에 없는 함수(404)면 None."""
        import requests
        resp = requests.post(f"{self.url}/rest/v1/rpc/{name}", json=body, timeout=timeout, headers={
            "apikey": self._key, "Authorization": f"Bearer {self._key}", "Content-Type": "application/json"})
        if resp.status_code == 404:
            return None
        if resp.status_code >= 300:
            raise RuntimeError(f"{name} HTTP {resp.status_code}: {resp.text[:200]}")
        return resp.json()

    def save_stops(self, rows: list[dict[str, Any]], seen: int) -> dict[str, Any] | None:
        """238 위탁 제조소 처분. 표를 바꾸고 이은 수·빼고 센 수를 돌려준다(제목·업체 이름은 싣지 않는다 — 공개 실행 기록)."""
        got = self._call("mfds_signal_stop_replace", {"p_rows": rows, "p_seen": seen})
        if got is None:
            return None
        seen_by = self._call("mfds_consign_report", {}) or {}
        unread = seen_by.pop("unread", None) or []
        return {**got, **seen_by, "unread": [u["id"] for u in unread]}

    def own_missing(self, after: str, limit: int) -> dict[str, Any] | None:
        """248 허가 회사 몇 곳의 회원 목록에 없는 회수·처분. 운영에 없으면 None."""
        return self._call("member_signal_own_missing", {"p_after": after, "p_limit": limit}, OWN_TIMEOUT_S)

    def upsert(self, table: str, rows: list[dict[str, Any]]) -> None:
        self._post(table, rows, "resolution=merge-duplicates,return=minimal")

    def save_permits(self, rows: list[dict[str, Any]]) -> None:
        import mfds_permit_sync
        got = mfds_permit_sync.Store(self.url, self._key).save(
            rows, record_new=False, today=datetime.now(KST).date().isoformat())
        if got.get("n_failed"):    # 222 는 걸린 줄을 건너뛰고 세어 준다 — 저장된 것으로 넘기지 않는다
            raise RuntimeError(f"허가 품목 {got['n_failed']}건을 저장하지 못했다")


def _in(values: Iterable[str]) -> str:
    """PostgREST in 조건. 업체 이름에 쉼표·괄호가 있어도 값 하나로 남게 따옴표로 싼다."""
    quoted = ('"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"' for v in values)
    return "in.(" + ",".join(quoted) + ")"


def _chunks(values: Iterable[str], size: int = IN_CHUNK) -> Iterable[list[str]]:
    ordered = sorted(set(values))
    for i in range(0, len(ordered), size):
        yield ordered[i:i + size]


def _utc(value: Any) -> str:
    """저장된 checked_at → 견줄 수 있는 UTC ISO 문자열. 못 읽으면 '' (= 오래된 것으로 보아 다시 묻는다)."""
    try:
        got = datetime.fromisoformat(str(value).replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return ""
    if got.tzinfo is None:
        got = got.replace(tzinfo=timezone.utc)
    return got.astimezone(timezone.utc).isoformat()


def _raw(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("raw_json")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def input_sha(raw: dict[str, Any]) -> str:
    body = {k: str(raw.get(k) or "") for k in INPUT_FIELDS}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def permit_firm_key(name: str) -> str:
    """222 의 entp_key 와 같은 규칙. 표에서 업체를 찾을 때만 쓴다."""
    import mfds_permit_sync
    return mfds_permit_sync.entp_key(name)


def to_payload(row: dict[str, Any], raw: dict[str, Any], linked: gsp.SignalProducts) -> dict[str, Any]:
    return {
        "raw_signal_id": row["raw_signal_id"], "source_kind": row["source_kind"],
        "firm_name": str(raw.get("ENTRPS") or raw.get("ENTP_NAME") or "").strip(),
        "scopes": linked.scopes, "forms": linked.forms, "incomplete": linked.incomplete,
        "input_sha": input_sha(raw), "rule_version": gsp.RULE_VERSION,
        "products": [{"item_seq": x.item_seq or None, "basis": x.basis, "role": x.mention.role,
                      "mention": x.mention.text, "firm_name": x.mention.firm} for x in linked.links],
    }


def key_rows(codes: list[dict[str, Any]], stored: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """성분코드 → 견줄 키. 저장된 것과 같으면 뺀다."""
    out = []
    for c in codes:
        ing = gim.make(c.get("name_raw") or "", c["m_code"])
        if not ing.key or not ing.base:
            continue
        row = {"m_code": c["m_code"], "name_key": ing.key, "base_key": ing.base, "rule_version": KEY_RULE_VERSION}
        old = stored.get(c["m_code"]) or {}
        if any(old.get(k) != v for k, v in row.items()):
            out.append(row)
    return out


def lookup_code(code: str, *, sleep: Callable[[float], None], delay: float) -> tuple[str, Any]:
    """허가 자료에 없는 코드 하나 → ('permit', 행) | ('unlisted', 품목구분) | ('missing', (까닭, 품목구분|None)) | ('error', 까닭).
    missing: 허가정보 API 가 0건인데 품목구분이 의약품·마약류 등(drug_but_not_returned — 12-30 실측 5건 모두 원료의약품)
             이거나, 의약품안전나라에서도 찾지 못함(gubun_not_found — 12-30 실측 3건 모두 2023년 회수 뒤 정리된 완제품)."""
    import grm_mfds_item_class as mic
    import mfds_permit_sync
    key = mic._service_key()
    if not key:
        return "error", "no_key"
    try:
        items = mfds_permit_sync.fetch_page(key, 1, extra={"item_seq": code}, timeout=60)[0]
    except RuntimeError as e:
        log("WARN", f"허가정보 조회 실패 item_seq={code}: {e}")
        return "error", "permit_api"
    for item in items:
        row = mfds_permit_sync.to_row(item)
        if row and row["item_seq"] == code:
            return "permit", row
    if items:                      # 조건이 무시되면 엉뚱한 제품이 온다 — 없다고 단정하지 않는다
        return "error", "other_item_returned"
    sleep(delay)
    got = mic.fetch_item_gubun(code)
    if got.get(mic.KEY_GUBUN_LOOKUP) == mic.LOOKUP_OK:
        gubun = got[mic.KEY_GUBUN]
        return ("unlisted", gubun) if gubun in OUTSIDE_PERMIT_API else ("missing", ("drug_but_not_returned", gubun))
    if got.get(mic.KEY_GUBUN_LOOKUP) == mic.LOOKUP_NOT_FOUND:
        return "missing", ("gubun_not_found", None)
    return "error", f"gubun_{got.get(mic.KEY_GUBUN_LOOKUP)}"


def run(db: Any, *, apply: bool, max_lookups: int = 0, delay: float = 1.5, limit: int = 0,
        lookup: Callable[..., tuple[str, Any]] = lookup_code,
        sleep: Callable[[float], None] = time.sleep,
        lookups_only: bool = False, budget_s: float = 0,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        save_stops: Callable[[list[dict[str, Any]], int], dict[str, Any] | None] | None = None) -> dict[str, Any]:
    """lookups_only: 연결·성분 키는 쓰지 않고 허가 자료에 없는 코드만 조회한다(DB 큰 일 자리를 잡지 않는 잡).
    budget_s: 조회에 쓸 초(0 = 제한 없음). 넘으면 멈추고 나머지는 다음 실행으로 남긴다."""
    report: dict[str, Any] = {"mode": "apply" if apply else "dry-run", "rule_version": gsp.RULE_VERSION}
    if lookups_only:
        report["lookups_only"] = True
    signals = db.rows("raw_signals", "raw_signal_id,source_kind,raw_json", "raw_signal_id.asc",
                      source="eq.MFDS", source_kind=f"in.({','.join(KINDS)})")
    if limit:
        signals = signals[:limit]
    raws = {r["raw_signal_id"]: _raw(r) for r in signals}
    found = {r["raw_signal_id"]: gsp.extract(r["source_kind"], raws[r["raw_signal_id"]]) for r in signals}

    # ── 허가 자료에서 필요한 만큼만 읽는다: 이름으로 찾을 업체의 제품 + 코드가 있는지 ──
    firms = {permit_firm_key(m.firm) for f in found.values() for m in f.mentions if not m.item_seq and m.firm}
    codes = {m.item_seq for f in found.values() for m in f.mentions if m.item_seq}
    permits: list[gsp.Permit] = []
    for part in _chunks((k for k in firms if k), FIRM_CHUNK):
        permits += [gsp.Permit(p["item_seq"], p["item_name"], p["entp_name"], p.get("item_permit_date") or "")
                    for p in db.rows("mfds_permit_item", "item_seq,item_name,entp_name,item_permit_date",
                                     "item_seq.asc", entp_key=_in(part))]
    present: set[str] = set()
    for part in _chunks(codes):     # 코드의 허가 업체도 읽는다 — 다른 업체 코드는 check 로 둔다
        rows = db.rows("mfds_permit_item", "item_seq,item_name,entp_name,item_permit_date", "item_seq.asc",
                       item_seq=_in(part))
        present |= {p["item_seq"] for p in rows}
        permits += [gsp.Permit(p["item_seq"], p["item_name"], p["entp_name"], p.get("item_permit_date") or "")
                    for p in rows]
    if codes and not present:
        report["error"] = "허가 자료(222)가 비어 있다 — mfds_permit_sync.py 전체 받기가 먼저다"
        return report

    unlisted_rows = db.rows("mfds_item_unlisted", "item_seq,gubun,checked_at", "item_seq.asc")
    unlisted_known = {u["item_seq"] for u in unlisted_rows}
    # 확인했으나 찾지 못한 것(품목구분이 허가정보 API 밖의 두 구분이 아님) — RECHECK_DAYS 가 지난 것만 다시 묻는다
    not_found_rows = {u["item_seq"]: u for u in unlisted_rows if u.get("gubun") not in OUTSIDE_PERMIT_API}
    stamp = now()
    due_before = (stamp - timedelta(days=RECHECK_DAYS)).isoformat()
    scope_known = {s["raw_signal_id"]: s for s in db.rows(
        "mfds_signal_scope", "raw_signal_id,input_sha,rule_version", "raw_signal_id.asc")}
    unsettled = {p["raw_signal_id"] for p in db.rows(
        "mfds_signal_product", "raw_signal_id", "raw_signal_id.asc,ordinal.asc", basis="in.(none,check)")}

    index = gsp.PermitIndex(permits)
    payloads: list[dict[str, Any]] = []
    counts: dict[str, Counter] = {k: Counter() for k in ("signals", "scopes", "links", "holder_basis", "consignor_basis")}
    for row in signals:
        rid, raw = row["raw_signal_id"], raws[row["raw_signal_id"]]
        linked = gsp.link(found[rid], index)
        counts["signals"][row["source_kind"]] += 1
        if not linked.mentions:
            counts["signals"][f"{row['source_kind']}:no_product"] += 1
        if linked.incomplete:
            counts["signals"]["incomplete_list"] += 1
        for s in linked.scopes:
            counts["scopes"][s] += 1
        for x in linked.links:
            counts["links"][x.basis] += 1
            counts[f"{x.mention.role}_basis"][x.basis] += 1
        old = scope_known.get(rid) or {}
        settled = (old.get("input_sha") == input_sha(raw) and old.get("rule_version") == gsp.RULE_VERSION
                   and rid not in unsettled)
        if not settled:
            payloads.append(to_payload(row, raw, linked))
    report["counts"] = {k: dict(sorted(v.items())) for k, v in counts.items()}
    report["signals_to_write"] = len(payloads)

    # ── 허가 자료에 없는 코드: 수집 때 확인한 품목구분을 먼저 쓰고, 나머지만 조회한다 ──
    missing = sorted(codes - present - unlisted_known)
    known_gubun = {}
    for row in signals:
        raw = raws[row["raw_signal_id"]]
        seqs = gsp.split_item_seqs(str(raw.get("ITEM_SEQ") or ""))
        if raw.get("mfds_gubun_lookup") == "ok" and raw.get("mfds_item_gubun") in OUTSIDE_PERMIT_API and seqs:
            known_gubun[seqs[0]] = raw["mfds_item_gubun"]   # 수집기는 첫 코드만 조회했다
    unlisted = [{"item_seq": c, "gubun": known_gubun[c]} for c in missing if c in known_gubun]
    recheck = sorted(c for c in (codes - present) & set(not_found_rows)
                     if _utc(not_found_rows[c].get("checked_at")) < due_before)
    to_ask = [c for c in missing if c not in known_gubun] + recheck      # 처음 묻는 코드가 먼저
    report["codes"] = {"distinct": len(codes), "in_permit_data": len(present), "unlisted_before": len(codes & unlisted_known),
                       "not_found_before": len((codes - present) & set(not_found_rows)), "recheck_due": len(recheck),
                       "unlisted_from_collected": len(unlisted), "to_lookup": len(to_ask)}

    bulk = BulkWriteRun()
    deferred: Counter = Counter()

    def write(name: str, rows: list[Any], send: Callable[[list[Any]], None], batch: int) -> int:
        chosen = rows[:bulk.remaining]
        bulk.write(chosen, lambda part, _offset: send(part), batch_size=batch)
        if len(rows) > len(chosen):
            deferred[name] += len(rows) - len(chosen)
        return len(chosen)

    written: dict[str, int] = {}
    if apply and not lookups_only:
        written["signals"] = write("signals", payloads,
                                   lambda p: db.rpc("mfds_signal_product_replace", {"p_rows": p}), SIGNAL_BATCH)
        written["unlisted"] = write("unlisted", unlisted, lambda p: db.upsert("mfds_item_unlisted", p), KEY_BATCH)

    # 238 위탁 제조소 처분 — 늘 통째로 바꾼다. 일부만 읽은 실행(--limit)이나 조회만 하는 잡에서는 건드리지 않는다.
    if not limit and not lookups_only:
        acts = [r["raw_signal_id"] for r in signals if r["source_kind"] == "admin-action"]
        stops = [x for rid in acts for x in mfds_consign_stop.rows(rid, raws[rid], found[rid].scopes)]
        report["stops"] = {"dispositions": len({x["raw_signal_id"] for x in stops}), "unread_all": sum(bool(x["unread"]) for x in stops)}
        if apply and save_stops and acts:
            report["stops"]["saved"] = save_stops(stops, len(acts)) or "238 없음"

    # 성분 키는 조회보다 먼저 쓴다 — 조회가 길어져 잡이 끊겨도 키는 들어가 있다.
    code_table = db.rows("mfds_ingredient_code", "m_code,name_raw", "m_code.asc")
    stored = {k["m_code"]: k for k in db.rows("mfds_ingredient_key", "m_code,name_key,base_key,rule_version", "m_code.asc")}
    keys = key_rows(code_table, stored)
    report["ingredient_keys"] = {"codes": len(code_table), "to_write": len(keys)}
    if apply and not lookups_only:
        written["ingredient_keys"] = write("ingredient_keys", keys, lambda p: db.upsert("mfds_ingredient_key", p), KEY_BATCH)

    asked: Counter = Counter()
    started = clock()
    stopped = False
    for i, code in enumerate(to_ask[:max_lookups]):
        if budget_s and clock() - started >= budget_s:
            stopped = True
            break
        if i:
            sleep(delay)
        kind, value = lookup(code, sleep=sleep, delay=delay)
        if kind == "missing":
            sleep(delay)
            again = lookup(code, sleep=sleep, delay=delay)        # 다시 물어 같은 답일 때만 남긴다
            kind, value = ("not_found", value) if again == (kind, value) else again
            if kind == "missing":                                  # 두 번 답이 달랐다 — 굳히지 않는다
                kind, value = "error", "answer_changed"
        asked[f"{kind}:{value[0]}" if kind == "not_found" else kind if kind != "error" else f"error:{value}"] += 1
        # 한 건마다 저장한다 — 중간에 끊겨도 다음 실행이 그 다음 코드부터 잇는다.
        if apply and kind == "permit":
            write("permits", [value], db.save_permits, 1)
        elif apply and kind in ("unlisted", "not_found"):
            gubun = value if kind == "unlisted" else value[1]
            write("unlisted", [{"item_seq": code, "gubun": gubun, "checked_at": now().isoformat()}],
                  lambda p: db.upsert("mfds_item_unlisted", p), 1)
    report["lookups"] = dict(sorted(asked.items()))
    done = sum(asked.values())
    report["lookups_left"] = len(to_ask) - done + sum(n for k, n in asked.items() if k.startswith("error"))
    if stopped:
        report["lookups_stopped"] = "시간 상한"
    if apply:
        report["written"] = written
        report["deferred"] = dict(deferred)
    # 한 실행 쓰기 상한(2,000줄)이나 조회 상한으로 남긴 것은 실패가 아니다 — 다음 실행이 잇는다.
    left = {k: v for k, v in dict(deferred).items() if v}
    if report["lookups_left"]:
        left["lookups"] = report["lookups_left"]
    report["remaining"] = left
    return report


# 227 화면의 '식약처 회수·행정처분' 확인 시각을 올리려면 앞선 수집이 이 원천들을 오류 없이 읽었어야 한다.
INTAKE_SOURCES = ("mfds_recall", "mfds_admin")
# 227 화면의 '식약처 GMP 실사' 확인 시각. 연결과 무관하게 수집이 그 원천을 오류 없이 읽었으면 올린다.
INSPECTION_SOURCES = ("mfds_gmp_inspection",)


def intake_ok(rec: Any, sources: tuple[str, ...] = INTAKE_SOURCES) -> tuple[bool, str]:
    """수집 실행의 소스별 건수 기록(grm-intake-counts/v1) → (확인 시각을 올려도 되는가, 까닭).
    새 회수가 0건인 날도 원천을 오류 없이 읽었으면 올린다. 기록이 없거나 원천 하나라도 실패·빠짐이면 올리지 않는다."""
    if not isinstance(rec, dict) or rec.get("schema") != "grm-intake-counts/v1":
        return False, "수집 기록 없음"
    if rec.get("dry_run"):
        return False, "수집이 미리보기"
    if not rec.get("created_at"):
        return False, "수집 시각 없음"
    active = set(rec.get("active") or [])
    ran = rec.get("ran")   # 실제로 돈 원천(12-30 에 더한 칸). active 는 --sources 토큰뿐이라 ENABLE_* 로 켠 식약처 원천이 없다
    rows = {r.get("key"): r for r in rec.get("sources") or [] if isinstance(r, dict)}
    for key in sources:
        if key not in rows:
            return False, f"{key} 를 읽지 않음"
        if rows[key].get("error"):
            return False, f"{key} 오류"
        if key in active or (isinstance(ran, list) and key in ran):
            continue
        # 'ran' 칸이 없는 옛 기록: 오류 없이 1건 이상 받았으면 읽은 것이다. 0건은 읽었다고 하지 않는다(안 돈 것과 가를 수 없다).
        if not isinstance(ran, list) and int(rows[key].get("fetched") or 0) >= 1:
            continue
        return False, f"{key} 를 읽지 않음"
    return True, "ok"


def record_ok(db: Any, report: dict[str, Any], intake: dict[str, Any]) -> None:
    """시각은 연결이 끝난 때가 아니라 수집이 원천을 읽고 끝난 때다(수집이 멈춘 날 '오늘 확인'으로 보이지 않게)."""
    now = datetime.now(timezone.utc).isoformat()
    db.upsert("mfds_permit_sync_state", [{"job": "signal_link", "updated_at": now, "state": {"last_ok": {
        "at": intake["created_at"], "intake_run": intake.get("run_id"), "intake_date": intake.get("run_date_kst"),
        "linked_at": now,
        "signals": sum(v for k, v in (report.get("counts") or {}).get("signals", {}).items() if ":" not in k),
        "rule_version": report.get("rule_version")}}}])


def record_inspection_ok(db: Any, intake: dict[str, Any]) -> None:
    """실사 확인 시각 = 수집이 실사 원천을 읽고 끝난 때(연결·번역 시각이 아니다)."""
    now = datetime.now(timezone.utc).isoformat()
    db.upsert("mfds_permit_sync_state", [{"job": "gmp_inspection", "updated_at": now, "state": {"last_ok": {
        "at": intake["created_at"], "intake_run": intake.get("run_id"), "intake_date": intake.get("run_date_kst")}}}])


# [2027-01-01 운영 DB 멈춤] 전수 200곳을 5곳씩 쉬지 않고 부르던 것이 다른 큰 읽기와 겹쳤다(1회 2초 → 11초, 시간 초과 7번, 그래도 계속 불렀다).
# 이제 한 번에 1곳, 사이에 쉬고, 하루에는 지난번에 빠졌던 회사·새로 들어온 문서의 회사·그 요일 몫만 본다. 전수는 한 주에 한 바퀴다.
OWN_REST_S = 2.0         # 부르기 사이에 쉬는 초
OWN_SLOW_S = 3.0         # 한 번이 이보다 오래 걸리면 그 자리에서 멈춘다(평소 1곳에 0.3초 안팎)
OWN_TIMEOUT_S = 10       # 답을 기다리는 초(DB 의 제한은 8초)
OWN_MAX = 80             # 하루에 부르는 수의 상한(운영 01-01: 업체 키 377개, 요일 몫 48~61번)
OWN_WAIT_DAYS = 3        # 공개 전(번역·검수 중)인 글은 이 날수까지 기다린다
OWN_RECENT_DAYS = OWN_WAIT_DAYS + 1     # 새로 들어온 문서의 회사는 이 날수 동안 날마다 본다


def own_plan(firm_of: dict[str, str], *, prior: Iterable[str], recent: Iterable[str], day: date) -> list[tuple[str, str]]:
    """오늘 볼 자리 [(이어 부를 자리, 바라는 회사 키 | '')]. firm_of = raw_signal_id → 업체 키, prior·recent = raw_signal_id.

    DB 함수는 '이 키 다음 허가 회사'를 본다. 요일 몫은 키마다 정해진 요일에 그 다음 회사를 보므로, 글자 순서가 DB 와 달라도
    일곱 요일이면 모든 허가 회사를 지난다. 콕 집어 보는 회사는 바로 앞 키로 부르고, 온 답(next)이 그 회사인지 부른 쪽이 확인한다.
    요일 몫은 주마다 다른 차례로 늘어놓는다 — 상한에 걸려도 같은 회사가 매주 빠지지 않는다.
    """
    order = sorted({k for k in firm_of.values() if k})
    before = dict(zip(order, ["", *order]))
    out: dict[str, str] = {}
    for ids in (prior, recent):
        for key in sorted({firm_of.get(i, "") for i in ids} - {""}):
            out.setdefault(before[key], key)
    week = day.toordinal() // 7
    for key in sorted(["", *order], key=lambda k: zlib.crc32(f"{week}|{k}".encode("utf-8"))):
        if zlib.crc32(key.encode("utf-8")) % 7 == day.weekday():
            out.setdefault(key, "")
    return list(out.items())


def own_missing(call: Callable[[str, int], dict[str, Any] | None], plan: list[tuple[str, str]], *,
                prior: dict[str, str] | None = None, sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.monotonic) -> dict[str, Any] | str:
    """plan 의 회사를 1곳씩 본다 → {firms, documents, missing[문서 번호], waiting, left, unmatched, error?}. 248 이 없으면 '248 없음'.

    prior = 지난번에 빠졌던 문서 번호 → 그 업체 키. 그 회사를 다시 보지 못했으면 아직 빠진 것으로 둔다.
    느리거나 실패하면 다시 부르지 않고 바로 멈춘다. 멈추면 0건이라고 하지 않고 error 를 남긴다.
    회사 이름은 어디에도 남기지 않는다(공개 실행 기록).
    """
    out: dict[str, Any] = {"firms": 0, "documents": 0, "missing": [], "waiting": 0, "left": max(0, len(plan) - OWN_MAX), "unmatched": 0}
    todo, seen = plan[:OWN_MAX], set()
    for i, (after, want) in enumerate(todo):
        if i:
            sleep(OWN_REST_S)
        began = clock()
        try:
            got = call(after, 1)
        except Exception as exc:                 # noqa: BLE001 — 점검이 연결을 멈추지 않는다. 글에는 종류만 적는다
            out["error"] = f"{out['firms']}곳까지 보고 멈춤({type(exc).__name__})"
            out["left"] += len(todo) - i
            break
        took = clock() - began
        if got is None:
            return "248 없음"
        firm = got.get("next") if got.get("firms") else ""
        if want and firm != want:                # 허가 회사가 아니거나 글자 순서가 달랐다 — 요일 몫이 지나간다
            out["unmatched"] += 1
        if firm and firm not in seen:
            seen.add(firm)
            out["firms"] += got["firms"]
            out["documents"] += got["documents"]
            for m in got["missing"]:
                if m["why"] == "unpublished" and (m.get("days") or 0) < OWN_WAIT_DAYS:
                    out["waiting"] += 1
                elif m["doc"] not in out["missing"]:
                    out["missing"].append(m["doc"])
        if took > OWN_SLOW_S and i + 1 < len(todo):
            out["error"] = f"{out['firms']}곳까지 보고 멈춤(한 곳에 {took:.1f}초)"
            out["left"] += len(todo) - i - 1
            break
    out["missing"] = sorted({*out["missing"], *(d for d, k in (prior or {}).items() if k not in seen)})
    return out


def prior_docs(text: str) -> list[str]:
    """지난 점검 이슈의 글에서 '문서 번호:' 줄의 번호들."""
    return sorted({d for line in re.findall(r"(?m)^문서 번호: (.+)$", text) for d in re.findall(r"[\w-]{6,80}", line)})


def check_own(db: Any, docs: list[str], *, now: datetime, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any] | str:
    """오늘 볼 회사를 정해 own_missing 을 돌린다. 여기서 읽는 것은 회수·처분의 업체 이름과 새로 들어온 줄 번호뿐이다."""
    try:
        firm_of = {r["raw_signal_id"]: permit_firm_key(r.get("firm_name") or "")
                   for r in db.rows("mfds_signal_scope", "raw_signal_id,firm_name", "raw_signal_id.asc")}
        since = (now - timedelta(days=OWN_RECENT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        recent = [r["raw_signal_id"] for r in db.rows("raw_signals", "raw_signal_id", "raw_signal_id.asc", source="eq.MFDS",
                                                      source_kind=f"in.({','.join(KINDS)})", ingested_at=f"gte.{since}")]
        raw_of = {d: d for d in docs}
        if docs:
            raw_of.update({r["document_id"]: r["raw_signal_id"] for r in
                           db.rows("findings", "document_id,raw_signal_id", "finding_id.asc", document_id=_in(docs))})
    except Exception as exc:                     # noqa: BLE001 — 점검이 연결을 멈추지 않는다
        return {"firms": 0, "documents": 0, "missing": sorted(docs), "waiting": 0, "left": 0, "unmatched": 0,
                "error": f"볼 회사를 읽지 못했다({type(exc).__name__})"}
    plan = own_plan(firm_of, prior=raw_of.values(), recent=recent, day=now.astimezone(KST).date())
    return own_missing(db.own_missing, plan, prior={d: firm_of.get(r, "") for d, r in raw_of.items()}, sleep=sleep)


def exit_code(report: dict[str, Any]) -> int:
    """2 = 멈춤(허가 자료 없음 등). 1 = 이번 실행의 조회가 오류를 냈다(식약처 API·프록시를 볼 것).
    남은 것(쓰기 상한으로 미룬 줄·아직 조회하지 않은 코드)은 0 — 보고의 remaining 에 '남은 것 있음'으로 적는다."""
    if report.get("error"):
        return 2
    if report["mode"] == "apply" and any(k.startswith("error") for k in (report.get("lookups") or {})):
        return 1
    return 0


def link_complete(report: dict[str, Any]) -> bool:
    """회원 화면 확인 시각을 올려도 되는가: 연결을 쓰는 실행이고, 시그널 연결을 하나도 미루지 않았다.
    조회할 코드가 남은 것은 화면에 영향이 없다(227 은 품목구분을 읽지 않는다) — 막지 않는다."""
    return (report["mode"] == "apply" and not report.get("error") and not report.get("lookups_only")
            and not (report.get("deferred") or {}).get("signals"))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):   # Windows cp949 콘솔에서 한글·기호 출력 보호
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(기본은 미리보기)")
    ap.add_argument("--max-lookups", type=int, default=0, help="허가 자료에 없는 코드를 몇 개까지 조회할지(기본 0)")
    ap.add_argument("--delay", type=float, default=1.5, help="조회 사이 쉬는 초")
    ap.add_argument("--limit", type=int, default=0, help="시그널을 앞에서 몇 건만(0=전부)")
    ap.add_argument("--report", default="mfds_signal_product_report.json")
    ap.add_argument("--intake-counts", default="", help="앞선 수집의 grm-intake-counts JSON — 원천을 오류 없이 읽었을 때만 확인 시각을 올린다")
    ap.add_argument("--own-prior", default="", help="열린 점검 이슈의 글 — 거기 적힌 문서의 회사를 먼저 다시 본다")
    ap.add_argument("--lookups-only", action="store_true",
                    help="연결·성분 키는 쓰지 않고 조회만(DB 큰 일 자리를 잡지 않는 잡에서)")
    ap.add_argument("--lookup-minutes", type=float, default=0, help="조회에 쓸 분(0 = 제한 없음). 넘으면 멈추고 남긴다")
    ap.add_argument("--auto", action="store_true", help="매일 수집 뒤 자동 실행: 223·227 이 운영에 없으면 아무것도 하지 않고 0 으로 끝낸다")
    args = ap.parse_args(argv)
    if args.max_lookups < 0 or args.limit < 0 or args.delay < 1.0 or args.lookup_minutes < 0:
        ap.error("--max-lookups·--limit 는 0 이상, --delay 는 1초 이상")

    url = fsa._normalize_base_url(os.environ.get("SUPABASE_URL", "").strip())
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not key:
        log("ERROR", "SUPABASE_URL(https)·SUPABASE_SERVICE_ROLE_KEY 가 필요하다")
        return 2
    try:
        import mfds_permit_sync  # noqa: F401
    except ImportError:
        log("ERROR", "mfds_permit_sync.py 가 없다 — 허가 자료 저장(222)이 먼저 들어와야 한다")
        return 2

    db = Db(url, key)
    if args.auto:
        got = db.present()
        if not all(got.values()):
            log("INFO", "운영에 " + "·".join(k for k, v in got.items() if not v) + " 없음 — 아무것도 하지 않는다")
            return 0
    report = run(db, apply=args.apply, max_lookups=args.max_lookups, delay=args.delay, limit=args.limit,
                 lookups_only=args.lookups_only, budget_s=args.lookup_minutes * 60, save_stops=db.save_stops)
    if args.apply and not args.limit and not args.lookups_only and not report.get("error"):
        docs: list[str] | None = None
        if args.own_prior:
            try:
                with open(args.own_prior, encoding="utf-8") as fh:
                    docs = prior_docs(fh.read())
            except OSError:
                docs = None
        seen = report["own_missing"] = check_own(db, docs or [], now=datetime.now(timezone.utc))
        if isinstance(seen, dict):
            seen["prior_read"] = docs is not None
        if isinstance(seen, dict) and seen["missing"]:
            log("ERROR", "회원 회사 화면에 나오지 않는 회수·처분: " + ", ".join(seen["missing"]))
        if isinstance(seen, dict) and seen.get("error"):
            log("ERROR", "회원 회사 화면 점검을 끝내지 못했다: " + seen["error"])
    if report.get("remaining"):
        log("INFO", "남은 것 있음 — 다음 실행이 잇는다: " + json.dumps(report["remaining"], ensure_ascii=False))
    intake: Any = None
    if args.intake_counts:
        try:
            with open(args.intake_counts, encoding="utf-8") as fh:
                intake = json.load(fh)
        except (OSError, ValueError):
            intake = None
    ok, why = intake_ok(intake)
    report["checked_at"] = "올림" if ok else f"그대로({why})"
    if ok and args.apply and not args.limit and link_complete(report):
        record_ok(db, report, intake)
    ok_i, why_i = intake_ok(intake, INSPECTION_SOURCES)
    report["inspection_checked_at"] = "올림" if ok_i else f"그대로({why_i})"
    if ok_i and args.apply and not args.lookups_only:
        record_inspection_ok(db, intake)
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    log("ERROR" if report.get("error") else "INFO", json.dumps(report, ensure_ascii=False))
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
