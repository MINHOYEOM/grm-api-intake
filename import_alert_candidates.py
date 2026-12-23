#!/usr/bin/env python3
"""FDA 수입경보의 새 등재를 주간 브리프 후보로 보낸다(정본 raw_signals + 대기열 intake_queue).

수입경보 수집은 일일 intake 와 떨어진 독립 경로라 원장(import_alert_*)에만 쌓이고 편집팀이 읽는 handoff 에는
한 번도 실리지 않았다(2026-11-09~12-23, 등재 17건 모두). 원장 적재가 끝난 뒤 이 모듈이 후보를 만든다.

- 대상 사건: `listed`(새 업체 · 등재 중 업체의 새 공장) · `relisted`. 해제·품목 변경은 보내지 않는다.
- 국내 업체 = Tier 3(반드시 카드), 해외 업체 = Tier 2(후보 — 카드로 낼지는 편집이 정하고, 고르지 않으면
  `grm_queue.compute_states` 가 닫는다. desk.md 1항).
- 최근 `LOOKBACK_DAYS` 의 사건을 원장에서 다시 읽는다. 어느 날 후보 쓰기가 실패해도 다음 실행이 메우고,
  이미 있는 문서는 그대로 둔다(source+document_id 고유).
- 담는 사실은 그날의 FDA 원문에 적힌 것뿐이다. 우리 자료의 같은 이름 기록은 `related_records` 에 날짜와 함께
  따로 싣는다 — 같은 공장인지, 이번 등재의 원인인지는 말하지 않는다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import unicodedata
from typing import Any, Iterable

from collect_fda_import_alert import (ALERTS, URL_TMPL, _FIRM_ADDR, _FIRM_NAME, _text, address_key, is_korea,
                                      listed_sites, normalize_firm_name)
from grm_common import SOURCE_FDA_IMPORT_ALERT

CANDIDATE_EVENTS = ("listed", "relisted")
LOOKBACK_DAYS = 14
TYPE_OR_CLASS = "import-alert"

_HEAD_FIELD = r"<h3>\s*{name}\s*:?\s*</h3>\s*<div>((?:(?!</div>).)*)</div>"
_SCOPE = re.compile(r"<div>\s*(Desc|Notes)\s*:\s*((?:(?!</div>).)*)</div>", re.S | re.I)
_BLOCK = re.compile(r'<div class="div-info">', re.I)


def document_id(alert_no: str, firm_key: str, published: str) -> str:
    """경보 번호 + 업체 키 + 등재일. 업체 키가 경보 번호로 시작한다.

    카드 id 는 화면 앵커와 공유 주소에 그대로 쓰이므로 구분 글자를 하이픈으로 바꾼다.
    """
    key = firm_key if firm_key.startswith(alert_no) else f"{alert_no}|{firm_key}"
    plain = unicodedata.normalize("NFKD", key).encode("ascii", "ignore").decode()
    return "ia-" + re.sub(r"[^A-Za-z0-9]+", "-", plain).strip("-") + f"-{published}"


def alert_header(page: str) -> dict[str, str]:
    """경보 이름과 적용 조항(Charge). 원문 글자를 자르지 않는다. OASIS 코드 줄은 뺀다."""
    out = {}
    for field, name in (("alert_name", "Import Alert Name"), ("charge", "Charge")):
        m = re.search(_HEAD_FIELD.format(name=name), page, re.S | re.I)
        text = _text(re.sub(r"OASIS charge code.*", "", m.group(1), flags=re.S | re.I)) if m else ""
        out[field] = text.strip().strip('"').strip()
    return out


def _add(texts: list[str], new: Iterable[str]) -> None:
    for t in new:
        if t and t.casefold() not in {x.casefold() for x in texts}:
            texts.append(t)


def scope_by_site(page: str) -> dict[tuple[str, str], tuple[list[str], list[str]]]:
    """(정규화한 업체 이름, 주소 키) → (제품 범위, FDA 메모). 원문 순서, 같은 글은 한 번.

    Desc 는 제품 범위다. Notes 는 Desc 가 있는 블록에선 그 업체에 붙은 FDA 메모(등재 사유가 적히기도 한다),
    Desc 가 없는 블록에선 제품 범위를 적는 칸으로 쓰인다("Notes: All Drug and Drug Products").
    """
    out: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
    starts = [m.end() for m in _BLOCK.finditer(page)]
    for start, end in zip(starts, starts[1:] + [len(page)]):
        block = page[start:end]
        head = re.split(r"</div>\s*</div>", block, maxsplit=1)[0]
        name, addr = _FIRM_NAME.search(head), _FIRM_ADDR.search(head)
        if not name or not addr:
            continue
        firm = normalize_firm_name(_text(name.group(1))).replace(" ", "")
        scope, notes = out.setdefault((firm, address_key(_text(addr.group(1)))), ([], []))
        found = [(m.group(1).lower(), html.unescape(_text(m.group(2))).strip()) for m in _SCOPE.finditer(block)]
        desc = [t for k, t in found if k == "desc"]
        _add(scope, desc or [t for _k, t in found])
        _add(notes, [t for k, t in found if k == "notes"] if desc else [])
    return out


def _clean_address(address: str) -> str:
    return re.sub(r"\s+,", ",", address).strip()


def build_items(alert_no: str, page: str, current: dict[str, dict[str, Any]],
                events: Iterable[dict[str, Any]], *,
                related: "dict[str, list[dict[str, Any]]] | None" = None) -> list[Any]:
    """새 등재 사건 → 수집 항목(IntakeItem). 지금 목록에 없는 업체(그 뒤 해제)는 만들지 않는다."""
    from collect_intake import SRC_TYPE_OFFICIAL_PAGE, IntakeItem   # 무거운 모듈이라 쓸 때만 읽는다

    header = alert_header(page)
    scopes = scope_by_site(page)
    url = URL_TMPL.format(page_id=ALERTS[alert_no]["page_id"])
    items: dict[str, Any] = {}
    for ev in events:
        row = current.get(ev.get("firm_key") or "")
        published = str(ev.get("firm_published") or "")[:10]
        if ev.get("event") not in CANDIDATE_EVENTS or ev.get("alert_no") != alert_no or row is None or not published:
            continue
        sites = listed_sites(row)
        added = {address_key(s.get("address") or "") for s in (ev.get("detail") or {}).get("new_sites") or []}
        chosen = [k for k in sites if k in added] if added else list(sites)
        if not chosen:
            continue
        firm, country = row["firm_name"], row["country"]
        korea = is_korea(country)
        scope: list[str] = []
        notes: list[str] = []
        for (name, key), (s, n) in scopes.items():
            if name == row["name_norm"].replace(" ", "") and key in chosen:
                _add(scope, s)
                _add(notes, n)
        as_site = lambda k: {"address": _clean_address(sites[k]["address"]), "listed_on": sites[k]["published"]}
        raw = {
            "alert_no": alert_no, "alert_name": header["alert_name"], "import_alert_charge": header["charge"],
            "event": ev["event"], "new_site_of_listed_firm": bool(added),
            "firm": firm, "country": country, "listed_on": published,
            "sites": [as_site(k) for k in chosen],
            "other_listed_sites": [as_site(k) for k in sites if k not in chosen],
            "product_scope": scope, "listing_notes": notes,
            "product_codes": [] if added else list(row.get("product_codes") or []),
            "related_records": list((related or {}).get(ev["firm_key"]) or []),
            "url": url,
        }
        doc = document_id(alert_no, ev["firm_key"], published)
        items[doc] = IntakeItem(
            source=SOURCE_FDA_IMPORT_ALERT, document_id=doc, date_iso=published,
            headline=f"{firm} — FDA Import Alert {alert_no}", official_url=url, source_url=url,
            type_or_class=TYPE_OR_CLASS, firm=firm, body=header["charge"],
            qa_relevance="Likely", source_type=SRC_TYPE_OFFICIAL_PAGE,
            signal_tier="Tier 3" if korea else "Tier 2", raw_payload=raw,
            evidence_candidate="A" if header["charge"] else "B", language="EN",
            region_jurisdiction="United States", site_country="South Korea" if korea else country,
        )
    return list(items.values())


class CandidateStore:
    """원장의 최근 사건과 업체 이력을 읽는다. 쓰기는 기존 저장 함수(raw_signals)와 `grm_queue` 를 그대로 쓴다."""

    def __init__(self, base_url: str, key: str, *, http: Any = None) -> None:
        import requests

        self.base, self.key, self.http = base_url.rstrip("/"), key, http or requests

    def _get(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        r = self.http.get(f"{self.base}/rest/v1/{table}", params=params, timeout=60,
                          headers={"apikey": self.key, "Authorization": f"Bearer {self.key}"})
        if r.status_code != 200:
            raise RuntimeError(f"{table} read HTTP {r.status_code}")
        return r.json()

    def recent_events(self, alert_no: str, since: str) -> list[dict[str, Any]]:
        return self._get("import_alert_event", {
            "select": "alert_no,firm_key,event,event_date,firm_name,country,firm_published,detail",
            "alert_no": f"eq.{alert_no}", "event": f"in.({','.join(CANDIDATE_EVENTS)})",
            "event_date": f"gte.{since}", "order": "event_date.asc,firm_key.asc", "limit": "1000"})

    def related_records(self, firm_name: str, country: str) -> list[dict[str, Any]]:
        """같은 이름 키·같은 나라의 경고서한·483·실사 기록(최근 순). 이름으로만 이은 것이다."""
        from grm_findings import canonical_firm_key, match_country_term, normalize_firm_name_v2

        key, country_key = canonical_firm_key(normalize_firm_name_v2(firm_name)), match_country_term(country)
        if not key or not country_key:
            return []
        rows = self._get("firm_event", {
            "select": "event_kind,event_date,date_basis,occurred_on,verdict,doc_id,fei",
            "firm_key": f"eq.{key}", "country_key": f"eq.{country_key}",
            "event_kind": "in.(fda_warning_letter,fda_483,fda_inspection)",
            "order": "event_date.desc", "limit": "20"})
        return [{k: v for k, v in r.items() if v} for r in rows]


def publish(items: list[Any], supabase: tuple[str, str], now: dt.datetime) -> dict[str, int]:
    """정본에 저장하고 대기열에 넣는다. 이미 있는 문서는 두 표 모두 그대로 둔다."""
    import grm_queue
    from findings_supabase_append import append_intake_item_to_supabase

    out = {"candidates": len(items), "saved": 0, "duplicate": 0, "failed": 0, "queued": 0}
    stored = []
    for item in items:
        status = append_intake_item_to_supabase(*supabase, item, collected_at=now).status
        key = {"inserted": "saved", "duplicate": "duplicate"}.get(status, "failed")
        out[key] += 1
        if key != "failed":
            stored.append(item)
    if stored:
        run_date = (grm_queue.to_kst(now) or now).date()
        res = grm_queue.enqueue_items(grm_queue.QueueStore(*supabase), stored, run_date, now,
                                      enqueued_by="import-alert")
        out["queued"] = res["inserted"]
        out["failed"] += res["failed"]
    return out


def send_candidates(alert_no: str, page: str, current: dict[str, dict[str, Any]], *, run_date: str,
                    supabase: tuple[str, str], now: "dt.datetime | None" = None,
                    store: "CandidateStore | None" = None) -> dict[str, Any]:
    """원장 적재 뒤 한 번. 반환 = 집계와 경고(업체 이력을 못 읽으면 이력 없이 보내고 경고로 남긴다)."""
    store = store or CandidateStore(*supabase)
    since = (dt.date.fromisoformat(run_date) - dt.timedelta(days=LOOKBACK_DAYS)).isoformat()
    events = store.recent_events(alert_no, since)
    related: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []
    for ev in events:
        try:
            related[ev["firm_key"]] = store.related_records(ev["firm_name"], ev["country"])
        except Exception as exc:  # noqa: BLE001 — 이력은 덧붙이는 정보다. 후보까지 막지 않는다
            warnings.append(f"related_records:{ev['firm_key']}:{type(exc).__name__}")
    items = build_items(alert_no, page, current, events, related=related)
    return {**publish(items, supabase, now or dt.datetime.now(dt.timezone.utc)), "warnings": warnings}


def load_approved(path: str) -> list[Any]:
    """대표가 승인한 파일(`company/editorial/approved/*.json`)의 `items`. 글이 승인된 카드와 짝이 맞아야 한다."""
    from collect_intake import IntakeItem

    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    items = [IntakeItem(**row) for row in data["items"]]
    ids = [i.document_id for i in items]
    if not ids or len(set(ids)) != len(ids) or set(ids) != set(data["cards"]):
        raise ValueError(f"items 와 cards 의 id 가 다르다: {ids} / {sorted(data['cards'])}")
    if any(i.source != SOURCE_FDA_IMPORT_ALERT for i in items):
        raise ValueError("FDA Import Alert 이 아닌 항목이 있다")
    return items


def stored_state(items: list[Any], store: CandidateStore) -> dict[str, dict[str, Any]]:
    """이 항목들의 정본·대기열 행 {id: {raw, queue}}. 읽기만 한다."""
    ids = ",".join(f'"{i.document_id}"' for i in items)
    where = {"source": f"eq.{SOURCE_FDA_IMPORT_ALERT}", "document_id": f"in.({ids})"}
    out = {i.document_id: {"raw": None, "queue": None} for i in items}
    for table, slot, cols in (("raw_signals", "raw", "document_id,published_date,raw_json"),
                              ("intake_queue", "queue", "document_id,state,first_seen_run_date,enqueued_by")):
        for row in store._get(table, {**where, "select": cols}):
            out[row["document_id"]][slot] = row
    return out


def state_table(items: list[Any], state: dict[str, dict[str, Any]]) -> list[str]:
    lines = ["| 업체 | 문서 id | 등재일 | 공장 | 정본 | 대기열 |", "|---|---|---|---|---|---|"]
    for i in items:
        raw, queue = state[i.document_id]["raw"], state[i.document_id]["queue"]
        # 정본에 있으면 정본에 적힌 공장을, 없으면 넣으려는 공장을 보여 준다.
        payload = json.loads(raw["raw_json"]) if raw else i.raw_payload
        site = " / ".join(s["address"] for s in payload["sites"])
        lines.append(f"| {i.firm} | `{i.document_id}` | {raw['published_date'] if raw else i.date_iso} | {site} | "
                     f"{'있음' if raw else '없음'} | "
                     f"{queue['state'] + ' · ' + queue['first_seen_run_date'] if queue else '없음'} |")
    return lines


def seed(path: str, supabase: tuple[str, str], *, apply: bool, now: "dt.datetime | None" = None,
         store: "CandidateStore | None" = None) -> tuple[list[str], int]:
    """승인 파일의 항목만 넣는다. 이미 있는 행은 두 표 모두 그대로 둔다. 반환 = (요약 줄, 종료 코드)."""
    items = load_approved(path)
    store = store or CandidateStore(*supabase)
    lines = ["### 승인된 수입경보를 브리프 후보로 — " + ("적용" if apply else "미리보기(쓰지 않음)"), "", "**실행 전**", ""]
    lines += state_table(items, stored_state(items, store))
    if not apply:
        return lines, 0
    res = publish(items, supabase, now or dt.datetime.now(dt.timezone.utc))
    after = stored_state(items, store)
    missing = [d for d, s in after.items() if not s["raw"] or not s["queue"]]
    lines += ["", f"새로 저장 {res['saved']} · 이미 있어 건너뜀 {res['duplicate']} · 대기열에 새로 {res['queued']} · 실패 {res['failed']}",
              "", "**실행 뒤**", "", *state_table(items, after), "",
              f"빠진 행: {', '.join(missing)}" if missing else f"정본·대기열에 {len(items)}건 모두 있음"]
    return lines, 1 if missing or res["failed"] else 0


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description="대표가 승인한 수입경보 항목을 주간 브리프 후보로 넣는다")
    ap.add_argument("--seed", required=True, help="company/editorial/approved/*.json")
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(없으면 미리보기)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    url, key = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        print("SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY 가 없다", file=sys.stderr)
        return 2
    lines, code = seed(args.seed, (url, key), apply=args.apply)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
