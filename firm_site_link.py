#!/usr/bin/env python3
"""같은 공장의 다른 기관 기록 잇기 — 매일 실행(219 · grm-kg-link.yml 의 한 단계, 멱등).

식약처 해외 실사·EU/영국 부적합·수입경보를 FDA 공장(FEI)과 견주어 firm_site_link 에 넣는다. 후보는 넣지 않는다.
근거(basis)를 둘로 나눠 적는다: 번지·우편번호까지 맞은 것(*_address, name_zip)과 이름+도시까지만 맞은 것(*_city).
화면 함수는 앞의 것만 돌려준다.
규칙은 firm_site_match.py(이름만 같은 것은 잇지 않는다). 기본은 미리보기(쓰기 0), --apply 를 줘야 쓴다.
219 가 아직 적용되지 않았으면(404) 건너뛰고 0 으로 끝난다. 서비스 키는 출력하지 않는다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

import requests

import firm_site_match as fsm
from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials
from supabase_read_retry import error_label, is_transient

COUNTRY = {   # 원천에 적힌 나라 이름 → 두 글자. 없는 이름은 잇지 않고 보고에 적는다.
    "china": "CN", "india": "IN", "germany": "DE", "japan": "JP", "italy": "IT",
    "united states": "US", "france": "FR", "spain": "ES", "united kingdom": "GB", "uk": "GB",
    "ireland": "IE", "canada": "CA", "belgium": "BE", "sweden": "SE", "taiwan": "TW",
    "netherlands": "NL", "puerto rico": "PR", "austria": "AT", "israel": "IL", "vietnam": "VN",
    "denmark": "DK", "portugal": "PT", "greece": "GR", "norway": "NO", "finland": "FI",
    "australia": "AU", "cyprus": "CY", "romania": "RO", "slovenia": "SI", "belarus": "BY",
    "indonesia": "ID", "mexico": "MX", "south africa": "ZA", "brazil": "BR", "bangladesh": "BD",
    "korea (the republic of)": "KR", "korea, republic of (south)": "KR", "south korea": "KR",
    "korea, republic of": "KR", "poland": "PL", "czechia": "CZ", "czech republic": "CZ",
    "switzerland": "CH", "turkey": "TR", "hong kong sar": "HK", "hong kong": "HK",
    "thailand": "TH", "malaysia": "MY", "singapore": "SG", "bulgaria": "BG", "hungary": "HU",
    "nigeria": "NG", "philippines": "PH", "pakistan": "PK", "dominican republic (the)": "DO",
    "new zealand": "NZ", "united arab emirates": "AE", "colombia": "CO", "jordan": "JO",
    "russia": "RU", "ukraine": "UA", "saudi arabia": "SA", "argentina": "AR", "iceland": "IS",
    "slovakia": "SK", "malta": "MT", "lithuania": "LT", "chile": "CL", "republic of korea": "KR",
    "the republic of korea": "KR", "korea": "KR", "united states of america (usa)": "US",
    "peru": "PE", "ghana": "GH", "el salvador": "SV", "egypt": "EG", "croatia": "HR",
    "latvia": "LV", "estonia": "EE", "ivory coast": "CI", "중국": "CN", "인도": "IN", "독일": "DE",
    "일본": "JP", "이탈리아": "IT", "미국": "US", "프랑스": "FR", "스페인": "ES", "영국": "GB", "아일랜드": "IE",
    "캐나다": "CA", "벨기에": "BE", "스웨덴": "SE", "대만": "TW", "네덜란드": "NL", "푸에르토리코": "PR",
    "오스트리아": "AT", "이스라엘": "IL", "베트남": "VN", "덴마크": "DK", "포르투갈": "PT", "그리스": "GR",
    "노르웨이": "NO", "핀란드": "FI", "호주": "AU", "사이프러스": "CY", "루마니아": "RO", "슬로베니아": "SI",
    "벨라루스": "BY", "인도네시아": "ID", "멕시코": "MX", "남아프리카 공화국": "ZA", "브라질": "BR", "방글라데시": "BD",
    "대한민국": "KR",
}
# 국내 공장은 두 기관의 이름 글자(한글·영문)가 달라 규칙으로 못 잇는다. 사람이 주소를 하나씩 맞춰 본 정본만 쓴다.
KO_EN_FILE = Path(__file__).resolve().parent / "web" / "data" / "firm_ko_en.json"
# 표(firm_site_link)의 check 규칙과 같은 값. FDA 실사 자료에는 '405'처럼 짧은 번호가 몇 곳 있어 잇지 않고 보류한다.
FEI_RE = re.compile(r"[0-9]{7}|[0-9]{10}")
ROW_KINDS = frozenset({"mfds_gmp_inspection", "eu_ncr", "uk_ncr", "fda_import_alert"})
ROW_BASES = frozenset({"name_address", "name_zip", "by_hand_address", "name_city", "by_hand_city"})
KINDS = {"mfds": "mfds_gmp_inspection", "alert": "fda_import_alert"}


def country_key(name: str | None) -> str:
    s = (name or "").strip()
    return s if re.fullmatch(r"[A-Z]{2}", s) else COUNTRY.get(s.lower(), "")


def build_sites(inspection: Iterable[dict], f483: Iterable[dict], letter: Iterable[dict]) -> dict[tuple[str, str], list[fsm.Site]]:
    """FDA 자료 → (나라, 이름 키) 별 공장 목록. 한 FEI 에 나라가 둘 적혀 있으면 쓰지 않는다."""
    acc: dict[str, dict[str, Any]] = defaultdict(lambda: {"n": set(), "city": set(), "c": set(), "a": [], "z": set()})
    for r in inspection:
        x = acc[r["id"]]
        x["n"] |= set(filter(None, r["n"]))
        x["city"] |= set(filter(None, r["city"]))
        x["c"] |= {country_key(c) for c in r["c"] if c}
        x["z"] |= set(filter(None, r.get("z") or []))
    for rows, addresses in ((f483, lambda b: [fsm.fda483_address(b)]), (letter, fsm.letter_addresses)):
        for r in rows:
            if not FEI_RE.fullmatch(r.get("fei") or ""):
                continue
            x = acc[r["fei"]]
            x["n"].add(r["n"] or "")
            if not x["c"]:
                x["c"].add(country_key(r["c"]))
            x["a"] += [a for a in addresses(r.get("b") or "") if a]
    index: dict[tuple[str, str], list[fsm.Site]] = defaultdict(list)
    for fei, x in acc.items():
        countries = {"US" if c == "PR" else c for c in x["c"] if c}
        if len(countries) != 1:
            continue
        site = fsm.Site(fei, countries.pop(), x["n"], x["city"], x["a"], x["z"])
        for key in {fsm.name_key(n) for n in site.names} - {""}:
            index[(site.country, key)].append(site)
    return index


def alert_addresses(raw: str | None) -> list[str]:
    """import_alert_listing.addresses(jsonb 글자) → 주소 목록. 옛 행은 주소 한 줄."""
    try:
        rows = json.loads(raw or "[]")
    except ValueError:
        rows = [raw]
    if not isinstance(rows, list):
        rows = [rows]
    out = [(r.get("address") or "") if isinstance(r, dict) else str(r) for r in rows]
    return list(dict.fromkeys(a.strip() for a in out if a.strip()))


def load_domestic(path: Path = KO_EN_FILE) -> list[tuple[str, str, str, str]]:
    """→ (국문 이름, 빈칸 뺀 주소, FEI, 근거 address|city)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "grm-firm-ko-en/v1":
        raise ValueError(f"{path}: schema {data.get('schema')!r}")
    return [(f["ko"], re.sub(r"\s", "", p["ko_address"]), p["fei"], p["evidence"])
            for f in data["firms"] for p in f["plants"] if p["fei"]]


def domestic_match(name: str, address: str, plants: list[tuple[str, str, str, str]]) -> tuple[str, str] | None:
    """식약처 업체명(법인 표기를 뺀 글자 전체)과 번지까지 같을 때만 → (FEI, 근거)."""
    bare = re.sub(r"\(주\)|㈜|주식회사|\s", "", name or "")
    where = re.sub(r"\s", "", address or "")
    hit = {(fei, ev) for ko, a, fei, ev in plants if ko == bare and re.search(re.escape(a) + r"(?![0-9-])", where)}
    return hit.pop() if len(hit) == 1 else None


def link(records: dict[str, list[dict]], index: dict) -> tuple[list[dict], Counter, Counter]:
    """→ (확정 줄, 기관·판정별 수, 모르는 나라)."""
    rows: list[dict] = []
    tally: Counter = Counter()
    unknown: Counter = Counter()
    domestic = load_domestic()
    for part, items in records.items():
        for r in items:
            c = country_key(r["c"])
            kind = KINDS.get(part) or ("uk_ncr" if "MHRA" in r["source"] or "UK" in r["source"] else "eu_ncr")
            if not c:
                unknown[r["c"] or "(빈칸)"] += 1
                continue
            if c == "KR" and part == "mfds":
                hit = domestic_match(r["n"], r["a"], domestic)
                basis = f"by_hand_{hit[1]}" if hit else ""
                tally[(kind, basis or "domestic")] += 1
                if hit:
                    rows.append(dict(source_ref=r["id"], fei=hit[0], kind=kind, basis=basis, evidence="", only_site=True))
                continue
            sites = index.get(("US" if c == "PR" else c, fsm.name_key(r["n"])), [])
            addresses = alert_addresses(r["a"]) if part == "alert" else [r["a"] or ""]
            found: dict[str, fsm.Decision] = {}
            for a in addresses:
                d = fsm.match(r["n"], a, c, sites, city_only_ok=part != "alert")
                if d.status == "confirmed" and d.fei and not FEI_RE.fullmatch(d.fei):
                    # 견줄 목록에서 미리 빼면 같은 도시의 다른 공장이 '하나뿐'이 되어 잘못 확정된다. 견준 뒤에 보류한다.
                    tally[(kind, "held_fei_format")] += 1
                    continue
                tally[(kind, d.basis if d.status == "confirmed" else d.status)] += 1
                if d.status == "confirmed" and d.fei:
                    found.setdefault(d.fei, d)
            for fei, d in found.items():
                rows.append(dict(source_ref=r["id"], fei=fei, kind=kind, basis=d.basis, evidence=d.evidence, only_site=len(addresses) == 1))
    return rows, tally, unknown


def bad_rows(rows: Iterable[dict]) -> list[str]:
    """표의 규칙에 어긋나는 줄 → 까닭. 하나라도 있으면 DB 가 전부 되돌리므로 보내기 전에 찾는다."""
    out: list[str] = []
    seen: set[tuple[str, str]] = set()
    for r in rows:
        why = [f"{k}={r.get(k)!r}" for k, ok in (
            ("fei", bool(FEI_RE.fullmatch(r.get("fei") or ""))), ("kind", r.get("kind") in ROW_KINDS),
            ("basis", r.get("basis") in ROW_BASES)) if not ok]
        key = (r.get("source_ref") or "", r.get("fei") or "")
        if not key[0] or key in seen:
            why.append("source_ref 가 비었거나 같은 줄이 둘")
        seen.add(key)
        if why:
            out.append(f"{key[0]}: {', '.join(why)}")
    return out


def _rpc(base: str, key: str, name: str, body: dict, timeout: float = 60.0) -> Any | None:
    """RPC 호출. 함수가 없으면(404) None. 일시 오류는 두 번 더."""
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    for last in (False, False, True):
        try:
            resp = requests.post(f"{base}/rest/v1/rpc/{name}", headers=headers, json=body, timeout=timeout)
        except requests.RequestException as exc:
            if last:
                raise RuntimeError(f"{name} 요청 실패: {type(exc).__name__}") from None
            continue
        if resp.status_code == 404:
            return None
        if resp.status_code == 200:
            return resp.json()
        if last or not is_transient(resp):
            raise RuntimeError(f"{name} {error_label(resp)}")
    raise AssertionError("unreachable")


def read_part(call: Callable[[str, dict], Any | None], part: str) -> list[dict] | None:
    size = 150 if part == "letter" else 300   # 편지 본문을 푸는 쪽이 무겁다(300통 2.3초, REST 제한 8초)
    out: list[dict] = []
    after = ""
    while True:
        rows = call("grm_firm_site_inputs", {"p_part": part, "p_after": after, "p_limit": size})
        if rows is None:
            return None
        out += rows
        if len(rows) < size:
            return out
        after = rows[-1]["id"]


def run(call: Callable[[str, dict], Any | None], *, apply: bool) -> tuple[list[str], int]:
    """→ (보고 줄, 종료 코드)."""
    data: dict[str, list[dict]] = {}
    for part in ("inspection", "f483", "letter", "mfds", "ncr", "alert"):
        rows = read_part(call, part)
        if rows is None:
            return ["[firm-site] SKIP(219 미적용)"], 0
        data[part] = rows
    empty = [p for p in data if not data[p]]
    if empty:
        return [f"[firm-site] 멈춤 · 자료가 비었다: {', '.join(empty)}"], 1
    index = build_sites(data["inspection"], data["f483"], data["letter"])
    rows, tally, unknown = link({p: data[p] for p in ("mfds", "ncr", "alert")}, index)
    bad = bad_rows(rows)
    if bad:
        return ["[firm-site] 멈춤 · 표의 규칙에 어긋나는 줄(아무것도 쓰지 않음)", *(f"[firm-site]   {b}" for b in bad[:20])], 1
    rep = call("grm_apply_firm_site_links", {"p_rows": rows, "p_dry_run": not apply}) or {}
    lines = [f"[firm-site] {'적용' if apply else '미리보기'} · 이은 기록 {rep.get('rows', len(rows))} (이전 {rep.get('rows_before', 0)})"]
    for (kind, status), n in sorted(tally.items()):
        lines.append(f"[firm-site]   {kind} {status}: {n}")
    short = sorted({r["id"] for r in data["inspection"] if not FEI_RE.fullmatch(r["id"] or "")})
    if short:
        lines.append(f"[firm-site] 형식이 다른 번호라 보류: 실사 자료 {len(short)}곳 ({', '.join(short[:20])})")
    if unknown:
        lines.append("[firm-site] 모르는 나라 이름: " + ", ".join(f"{k} {n}" for k, n in unknown.most_common(20)))
    if rep.get("skipped"):
        return lines + ["[firm-site] 쓰지 않음 · 확정 수가 직전의 절반 아래다"], 1
    return lines, 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(기본은 미리보기 — DB 쓰기 0)")
    ap.add_argument("--supabase-url", default=None)
    ap.add_argument("--service-role-key", default=None)
    a = ap.parse_args(argv)
    creds = resolve_supabase_service_credentials(a)
    base = normalize_supabase_url(creds[0]) if creds else None
    if base is None:
        print("[firm-site] SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 를 확인하세요", file=sys.stderr)
        return 2
    try:
        lines, code = run(lambda name, body: _rpc(base, creds[1], name, body), apply=a.apply)
    except RuntimeError as exc:
        print(f"[firm-site] 실패: {exc}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
