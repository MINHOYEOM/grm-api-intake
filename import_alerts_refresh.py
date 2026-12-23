#!/usr/bin/env python3
"""[수입경보 1단계] 업체 페이지 "FDA 수입경보 대상" 표시의 정본 스냅샷을 다시 만든다.

원천: `public.import_alert_listing`(web/migrations/132_fda_import_alert.sql). 표는 RLS 를 켜고
anon·authenticated 를 회수해 두었다(service_role 전용) — 표를 anon 에 열지 않고, **공개해도 되는
필드만** 뽑아 `web/data/import_alerts.json` 으로 커밋한다(fda_citations.json 과 같은 경로).
렌더(web/render.py)는 이 파일만 읽는다. 파일이 없으면 표시가 조용히 꺼진다.

싣는 필드(화이트리스트, 그 밖은 버린다):
  alert_no · firm_name · name_norm · firm_key · country · city · firm_published ·
  product_codes · active · first_seen
  sites([{city, published}]) — 공장이 둘 이상인 업체만. 주소 글은 싣지 않는다.
  ★주소(address·addresses)·품목 설명(products)·해제일 추정값은 싣지 않는다.
  name_norm·firm_key 는 업체 이름에서 파생한 정규화 키라(새 정보 없음) 매칭용으로 싣는다.

게이트(위반이면 파일을 건드리지 않고 exit 2):
  · 0행 · 필드 형식 위반 · active 행이 직전 파일 대비 --max-drop-pct(기본 20%) 이상 감소.
  · 내용이 직전 파일과 같으면(measured_on 만 다름) 쓰지 않고 exit 10.

기준일(measured_on) = 원장 마지막 확인일. 실행한 날이 아니다 — 적재가 멈춘 날 돌려도 확인한 척하지 않는다.

실행(워크플로 `grm-import-alerts-refresh.yml` — 원장 적재 성공 뒤 자동, 또는 로컬):
    SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... python import_alerts_refresh.py
exit: 0 = 썼다 · 10 = 변경 없음 · 2 = 읽기 실패/게이트 위반(파일 무변경)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
import collect_fda_import_alert as ia

SCHEMA_VERSION = "grm-import-alerts/v1"
DEFAULT_OUT = Path(__file__).resolve().parent / "web" / "data" / "import_alerts.json"
TABLE = "import_alert_listing"
FIELDS = ("alert_no", "firm_name", "name_norm", "firm_key", "country", "city",
          "firm_published", "product_codes", "active", "first_seen")
# 원장에서 읽기만 하고 파일에는 싣지 않는 열 — 기준일(measured_on)·뒤처짐 점검
# (import_alerts_freshness.py)·공장 도시 목록용. 주소 글은 도시만 뽑고 버린다.
LEDGER_ONLY_FIELDS = ("last_seen", "delisted_on", "addresses")
PAGE_SIZE = 1000
DEFAULT_MAX_DROP_PCT = 20
EXIT_NO_CHANGE = 10

_ALERT_RE = re.compile(r"^\d{2}-\d{2}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class SnapshotError(ValueError):
    """스냅샷을 만들 수 없는 입력(형식 위반·0행)."""


def fetch_table(base_url: str, key: str, table: str, query: dict[str, str], *, http: Any = None,
                page_size: int = PAGE_SIZE) -> list[dict[str, Any]]:
    """PostgREST 표를 끝까지 나눠 읽는다."""
    if http is None:
        import requests  # 지연 import — 테스트는 http 를 주입한다
        http = requests
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        r = http.get(f"{base_url}/rest/v1/{table}",
                     params={**query, "limit": str(page_size), "offset": str(offset)},
                     headers=headers, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"{table} read HTTP {r.status_code}")
        page = r.json()
        if not isinstance(page, list):
            raise RuntimeError(f"{table} read: 배열이 아닌 응답")
        rows.extend(page)
        if len(page) < page_size:
            return rows
        offset += page_size


def fetch_rows(base_url: str, key: str, *, http: Any = None,
               page_size: int = PAGE_SIZE) -> list[dict[str, Any]]:
    """service_role 로 공개 열 + 원장 전용 열만 읽는다. 파일에는 _clean_row 의 공개 열만 실린다."""
    return fetch_table(base_url, key, TABLE, {"select": ",".join(FIELDS + LEDGER_ONLY_FIELDS),
                                              "order": "alert_no.asc,firm_key.asc"},
                       http=http, page_size=page_size)


def ledger_confirmed_on(rows: list[dict[str, Any]]) -> str:
    """원장 마지막 확인일 — 경보별 최근 last_seen 가운데 가장 이른 날(한 경보만 확인된 날은 세지 않는다)."""
    latest: dict[str, str] = {}
    for r in rows:
        seen = str(r.get("last_seen") or "")[:10]
        if _DATE_RE.match(seen):
            alert = str(r.get("alert_no"))
            latest[alert] = max(latest.get(alert, ""), seen)
    if not latest:
        raise SnapshotError("last_seen 이 있는 행이 없다 — 원장 확인일을 알 수 없다")
    return min(latest.values())


def _sites(r: dict[str, Any]) -> list[dict[str, str]]:
    """공장별 도시·등재일, 최근 등재 먼저. 등재일을 모르면 빈 글자."""
    out = [{"city": ia.city_of(s["address"]), "published": s["published"] or ""}
           for _, s in sorted(ia.listed_sites(r).items())]
    out.sort(key=lambda s: (s["city"].casefold(), s["city"]))
    out.sort(key=lambda s: s["published"], reverse=True)
    return out


def _still_listed_elsewhere(rows: list[dict[str, Any]]) -> set[tuple[str, str]]:
    """목록에서 빠졌지만 같은 경보·국가·주소·등재일이 다른 이름으로 등재 중인 행 — 해제로 싣지 않는다."""
    def places(r: dict[str, Any]) -> set[tuple[str, ...]]:
        return {(str(r.get("alert_no")), ia.normalize_country(str(r.get("country") or "")), k, s["published"] or "")
                for k, s in ia.listed_sites(r).items()}

    listed = {p for r in rows if r.get("active") is True for p in places(r) if p[3]}
    return {(str(r.get("alert_no")), str(r.get("firm_key"))) for r in rows
            if r.get("active") is False and places(r) and places(r) <= listed}


def site_cities(r: dict[str, Any]) -> str:
    """같은 업체로 묶인 공장들의 도시 전부(겹침 제거·이름순). 하나만 고르면 FDA 문서의 블록 순서가
    바뀔 때마다 도시가 흔들리고 나머지 공장이 화면에서 사라진다."""
    cities: dict[str, str] = {}
    for _, s in sorted(ia.listed_sites(r).items()):
        c = ia.city_of(s["address"])
        if c:
            cities.setdefault(c.casefold(), c)
    return ", ".join(cities[k] for k in sorted(cities)) or str(r.get("city") or "").strip()


def _clean_row(r: dict[str, Any]) -> dict[str, Any]:
    def text(k: str, *, required: bool = True) -> str:
        v = r.get(k)
        v = "" if v is None else str(v).strip()
        if required and not v:
            raise SnapshotError(f"{k} 비어 있음: {r.get('firm_key')!r}")
        return v

    alert = text("alert_no")
    if not _ALERT_RE.match(alert):
        raise SnapshotError(f"alert_no 형식: {alert!r}")
    published = text("firm_published", required=False)
    if published and not _DATE_RE.match(published[:10]):
        raise SnapshotError(f"firm_published 형식: {published!r}")
    first_seen = text("first_seen")
    if not _DATE_RE.match(first_seen[:10]):
        raise SnapshotError(f"first_seen 형식: {first_seen!r}")
    codes = r.get("product_codes") or []
    if not isinstance(codes, list):
        raise SnapshotError("product_codes 가 배열이 아님")
    if not isinstance(r.get("active"), bool):
        raise SnapshotError("active 가 bool 이 아님")
    sites = _sites(r)
    row = {
        "alert_no": alert,
        "firm_key": text("firm_key"),
        "firm_name": text("firm_name"),
        "name_norm": text("name_norm"),
        "country": text("country"),
        "city": site_cities(r),
        "firm_published": published[:10],
        "product_codes": sorted({str(c).strip() for c in codes if str(c).strip()}),
        "active": r["active"],
        "first_seen": first_seen[:10],
    }
    if len(sites) > 1:
        row["sites"] = sites
    return row


def build_snapshot(rows: list[dict[str, Any]], *, measured_on: str) -> dict[str, Any]:
    """원장 행 → 스냅샷(화이트리스트·정렬·집계). 순수 함수."""
    if not rows:
        raise SnapshotError("0행 — 원장이 비었거나 읽기가 잘못됐다")
    renamed = _still_listed_elsewhere(rows)
    listings = sorted((_clean_row(r) for r in rows
                       if (str(r.get("alert_no")), str(r.get("firm_key"))) not in renamed), key=lambda x: (x["alert_no"], x["firm_key"]))
    active = [x for x in listings if x["active"]]
    by_alert: dict[str, int] = {}
    for x in active:
        by_alert[x["alert_no"]] = by_alert.get(x["alert_no"], 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "measured_on": measured_on,
        "totals": {
            "listings": len(listings),
            "active": len(active),
            "active_korea": sum(1 for x in active if ia.is_korea(x["country"])),
            "active_by_alert": [{"alert_no": a, "n": n} for a, n in sorted(by_alert.items())],
        },
        "listings": listings,
    }


def serialize(snapshot: dict[str, Any]) -> str:
    """머리 + 한 행 = 한 줄(주기 재생성의 diff 가 실제 변경분만 보이게)."""
    head = {k: v for k, v in snapshot.items() if k != "listings"}
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + ', "listings": [']
    rows = snapshot["listings"]
    for i, r in enumerate(rows):
        lines.append(json.dumps(r, ensure_ascii=False, separators=(",", ":"))
                     + ("," if i < len(rows) - 1 else ""))
    lines.append("]}")
    return "\n".join(lines) + "\n"


def guard(old: "dict[str, Any] | None", new: dict[str, Any], *,
          max_drop_pct: int = DEFAULT_MAX_DROP_PCT) -> "str | None":
    """쓰면 안 되는 이유(문장) 또는 None. 변경 없음은 'unchanged'."""
    if old and old.get("schema_version") == SCHEMA_VERSION:
        if old.get("listings") == new["listings"]:
            return "unchanged"
        before = sum(1 for x in old.get("listings") or [] if x.get("active"))
        after = new["totals"]["active"]
        if before and (before - after) * 100 >= before * max_drop_pct:
            return f"active {before} → {after} (감소 {max_drop_pct}% 이상)"
    return None


def _load_old(path: Path) -> "dict[str, Any] | None":
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None


def main(argv: "list[str] | None" = None, *,
         fetch: "Callable[[str, str], list[dict[str, Any]]] | None" = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="FDA 수입경보 공개 스냅샷 재생성")
    ap.add_argument("--supabase-url", default="")
    ap.add_argument("--service-role-key", default="")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--measured-on", default="")
    ap.add_argument("--max-drop-pct", type=int, default=DEFAULT_MAX_DROP_PCT)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    creds = resolve_supabase_service_credentials(args)
    if creds is None:
        print("SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY 가 필요합니다.", file=sys.stderr)
        return 2
    base = normalize_supabase_url(creds[0]) or ""
    try:
        rows = (fetch or fetch_rows)(base, creds[1])
        snap = build_snapshot(rows, measured_on=args.measured_on or ledger_confirmed_on(rows))
    except (RuntimeError, SnapshotError) as exc:
        print(f"스냅샷 실패(파일 무변경): {exc}", file=sys.stderr)
        return 2

    t = snap["totals"]
    print(f"행 {t['listings']:,} · 현재 등재 {t['active']:,} · 한국 {t['active_korea']:,} · "
          + ", ".join(f"{a['alert_no']} {a['n']:,}" for a in t["active_by_alert"]))
    reason = guard(_load_old(args.out), snap, max_drop_pct=args.max_drop_pct)
    if reason == "unchanged":
        print("변경 없음 — 쓰지 않습니다.")
        return EXIT_NO_CHANGE
    if reason:
        print(f"게이트 위반(파일 무변경): {reason}", file=sys.stderr)
        return 2
    if args.dry_run:
        print("dry-run — 쓰지 않습니다.")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(serialize(snap), encoding="utf-8", newline="\n")
    print(f"기록: {args.out}")
    return 0


if __name__ == "__main__":                                       # pragma: no cover
    sys.exit(main())
