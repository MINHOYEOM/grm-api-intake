#!/usr/bin/env python3
"""FDA 483 지적 → 조항 연결(가까운 문장) — 표준 관찰문과 낱말 몇 개만 다른 지적을 같은 조항에 잇는다. LLM 없음.

kg_fda_std_clause.py(177)는 표준 관찰문이 본문에 글자 그대로 들어 있을 때만 잇는다. 실사관이 관찰문에서 "and" 를 빼거나
해당 없는 품목을 지운 글("... of components, drug product containers, closures, pending sampling ...")은 빠진다.

규칙(결정적)
  1) 177 과 같이 영숫자만 남긴 소문자로 바꾼 뒤, 세 글자 조각이 겹치는 정도로 관찰문과 본문의 한 구간을 견준다
     (pg_trgm word_similarity 와 같은 생각 — 본문에 다른 글이 더 있어도 깎이지 않는다).
  2) LINK_SIM 이상인 관찰문들이 가리키는 조항이 정확히 하나일 때만 잇는다. 항은 한 가지로 일치할 때만 채운다.
     낱말 하나로 조항이 달라지는 글은 잇지 않는다(other_rule): 원료의약품 글(211 은 완제의약품 조항이다),
     "not required to be sterile" 에서 not 이 빠진 글(211.113(a) 는 멸균이 필요 없는 제품이다).
  3) 관문: 같은 실사(FEI+종료일)의 FDA 공식 인용과 조항이 맞는 비율이 MIN_RATE 이상일 때만 쓴다.
     0.90 은 2027-01-01 전체 이력으로 골랐다: 공식 인용이 있는 실사 152건 중 152건 일치(0.88 은 179/180, 0.85 는 206/208).
  4) 이미 'fda_std_citation' 이 붙은 지적은 건드리지 않는다. basis='fda_std_citation_near', confidence 0.90(조항 화면이 읽는 문턱 189).
원복: delete from public.finding_clause where basis = 'fda_std_citation_near';

사용:
  python kg_fda_std_near.py --days 7             # 미리보기(쓰기 0)
  python kg_fda_std_near.py --all                # 전체 이력 미리보기
  python kg_fda_std_near.py --all --apply        # 전체 이력 적재(관문 통과 시)
"""

from __future__ import annotations

import argparse
import re
import sys
from typing import Any, Iterable

import requests

from grm_cli import BulkWriteRun, normalize_supabase_url, resolve_supabase_service_credentials
from kg_fda_std_clause import ALL_SINCE, MIN_RATE, MIN_SAMPLE, GateFailed, since_iso

LINK_SIM = 0.90   # 이 이상이면 같은 관찰문으로 보고 잇는다
LIKE_SIM = 0.75   # 이 이상이면 "표준 관찰문을 쓴 글"로 센다(점검 분모, 잇지는 않는다)
BASIS_EXACT = "fda_std_citation"
BASIS_NEAR = "fda_std_citation_near"
CONFIDENCE = 0.90   # findings_clause_edges(189) 가 0.90 이상만 화면에 낸다. 전체 이력의 낱말 차이를 모두 읽고 정했다(2027-01-01)
PAGE = 1000
_NOT_ALNUM = re.compile(r"[^a-z0-9]")
_API = re.compile(r"\bAP[IT]s?\b")   # APT: 글자 인식이 API 를 잘못 읽은 꼴

Phrase = tuple[frozenset[str], tuple[tuple[str, str, str], ...]]  # (세 글자 조각, ((조항, 항, 공식 번호), ...))


def norm(text: str | None) -> str:
    return _NOT_ALNUM.sub("", (text or "").lower())


def trigrams(normed: str) -> list[str]:
    s = f"  {normed} "
    return [s[i:i + 3] for i in range(len(s) - 2)]


def build_phrases(rows: Iterable[dict[str, Any]]) -> list[Phrase]:
    by: dict[str, set[tuple[str, str, str]]] = {}
    for r in rows:
        by.setdefault(r["pn"], set()).add((r["citation_key"], r.get("citation_paragraph") or "", r.get("act") or ""))
    return [(frozenset(trigrams(pn)), tuple(sorted(v))) for pn, v in sorted(by.items())]


def similarity(phrase: frozenset[str], text: list[str]) -> float:
    """관찰문 조각과, 본문의 이어진 구간 가운데 가장 잘 겹치는 곳의 겹침 비율(0~1)."""
    hits = [i for i, t in enumerate(text) if t in phrase]
    best, size = 0.0, len(phrase)
    for start in hits:
        seen: set[str] = set()
        common = 0
        for t in text[start:start + size * 2 + 5]:
            if t in seen:
                continue
            seen.add(t)
            if t in phrase:
                common += 1
                best = max(best, common / (size + len(seen) - common))
    return best


def other_rule(text: str | None, clause: str, paragraph: str) -> bool:
    """관찰문과 닮았어도 그 조항이 아닌 글인가. 2027-01-01 전체 이력 1,490건을 낱말까지 견주어 찾은 두 가지."""
    t = norm(text)
    if clause.startswith("21 CFR 211.") and ("drugsubstance" in t or "activepharmaceuticalingredient" in t or _API.search(text or "")):
        return True
    return (clause, paragraph) == ("21 CFR 211.113", "(a)") and "requiredtobesterile" in t and "notrequiredtobesterile" not in t


def classify(text: str | None, phrases: list[Phrase]) -> tuple[float, tuple[str, str, str] | None]:
    """(가장 가까운 관찰문과의 겹침, 이을 조항 또는 None). LIKE_SIM 아래는 0 으로 낸다."""
    tri = trigrams(norm(text))
    have = set(tri)
    best = 0.0
    hit: list[tuple[float, tuple[tuple[str, str, str], ...]]] = []
    for phrase, acts in phrases:
        if len(phrase & have) < LIKE_SIM * len(phrase):
            continue
        sim = similarity(phrase, tri)
        if sim < LIKE_SIM:
            continue
        best = max(best, sim)
        if sim >= LINK_SIM:
            hit.append((sim, acts))
    keys = {a[0] for _, acts in hit for a in acts}
    if len(keys) != 1:
        return best, None
    paras = {a[1] for _, acts in hit for a in acts}
    top = max(hit, key=lambda h: h[0])[1][0]
    if other_rule(text, top[0], top[1]):
        return best, None
    return best, (top[0], paras.pop() if len(paras) == 1 else "", top[2])


def gate(pairs: Iterable[tuple[str | None, str | None, str]], official: dict[tuple[str, str], set[str]]) -> tuple[int, int]:
    """(같은 실사의 공식 인용이 있는 수, 그중 조항이 맞는 수)."""
    sample = agree = 0
    for fei, day, key in pairs:
        keys = official.get((fei or "", day or ""))
        if keys:
            sample += 1
            agree += key in keys
    return sample, agree


# ── 읽기·쓰기 ────────────────────────────────────────────────────────────────

def _headers(key: str, **extra: str) -> dict[str, str]:
    return {"apikey": key, "Authorization": f"Bearer {key}", **extra}


def _get_all(base: str, key: str, table: str, params: dict[str, str], timeout: float = 60.0) -> list[dict[str, Any]] | None:
    rows: list[dict[str, Any]] = []
    while True:
        try:
            resp = requests.get(f"{base}/rest/v1/{table}", params=params, timeout=timeout,
                                headers=_headers(key, Range=f"{len(rows)}-{len(rows) + PAGE - 1}"))
        except requests.RequestException as exc:  # 키가 담길 수 있는 메시지는 쓰지 않는다
            raise RuntimeError(f"{table} 요청 실패: {type(exc).__name__}") from None
        if resp.status_code == 404:
            return None
        if resp.status_code not in (200, 206):
            raise RuntimeError(f"{table} HTTP {resp.status_code}")
        page = resp.json()
        rows += page
        if len(page) < PAGE:
            return rows


def fetch_phrases(base: str, key: str) -> list[Phrase] | None:
    """관찰문 사전(179). 표가 없거나 비었으면 None."""
    rows = _get_all(base, key, "fda_std_phrase_dict",
                    {"select": "pn,citation_key,citation_paragraph,act", "order": "pn,citation_key,citation_paragraph,act"})
    return build_phrases(rows) if rows else None


def fetch_findings(base: str, key: str, since: str, until: str | None = None) -> list[dict[str, Any]]:
    """483 지적과 이미 붙은 연결의 근거(basis)·조항(citation_key)."""
    params = {"select": "finding_id,fei,inspection_date,finding_text,finding_clause(basis,citation_key)",
              "source": "eq.FDA 483", "order": "finding_id"}
    bounds = [f"ingested_at.gte.{since}"] if since != ALL_SINCE else []
    if until:
        bounds.append(f"ingested_at.lt.{until}")
    if bounds:
        params["and"] = f"({','.join(bounds)})"
    rows = _get_all(base, key, "findings", params)
    if rows is None:
        raise RuntimeError("findings 표 없음")
    return [{**r, "bases": {c.get("basis") for c in r.get("finding_clause") or []},
             "keys": {c.get("citation_key") for c in r.get("finding_clause") or []}} for r in rows]


def _official(base: str, key: str) -> dict[tuple[str, str], set[str]]:
    out: dict[tuple[str, str], set[str]] = {}
    for r in _get_all(base, key, "fda_std_inspection_key",
                      {"select": "fei,ed,citation_key", "order": "fei,ed,citation_key"}) or []:
        out.setdefault((r["fei"], r["ed"]), set()).add(r["citation_key"])
    return out


def _candidates(rows: list[dict[str, Any]], phrases: list[Phrase]) -> list[tuple[dict[str, Any], tuple[str, str, str]]]:
    out = []
    for r in rows:
        if BASIS_EXACT in r["bases"]:
            continue
        _, clause = classify(r.get("finding_text"), phrases)
        if clause:
            out.append((r, clause))
    return out


def _gate_for(base: str, key: str, found: list, phrases: list[Phrase]) -> dict[str, Any]:
    """이번 창 → 이미 이은 것 → 전체 이력 차례로, 표본이 MIN_SAMPLE 이상인 첫 자료로 잰다."""
    official = _official(base, key)
    mode = "window"
    sample, agree = gate(((r.get("fei"), r.get("inspection_date"), c[0]) for r, c in found), official)
    if sample < MIN_SAMPLE:
        mode = "stored"
        stored = _get_all(base, key, "finding_clause",
                          {"select": "finding_id,citation_key,findings(fei,inspection_date)", "basis": f"eq.{BASIS_NEAR}",
                           "order": "finding_id,citation_key"}) or []
        sample, agree = gate((((s.get("findings") or {}).get("fei"), (s.get("findings") or {}).get("inspection_date"),
                               s["citation_key"]) for s in stored), official)
    if sample < MIN_SAMPLE:
        mode = "history"
        rows = [r for r in fetch_findings(base, key, ALL_SINCE)
                if (r.get("fei") or "", r.get("inspection_date") or "") in official]
        sample, agree = gate(((r.get("fei"), r.get("inspection_date"), c[0]) for r, c in _candidates(rows, phrases)), official)
    rate = agree / sample if sample else None
    return {"mode": mode, "sample": sample, "agree": agree, "rate": rate,
            "passed": sample >= MIN_SAMPLE and agree >= MIN_RATE * sample}


def _write(base: str, key: str, rows: list[dict[str, Any]], bulk: BulkWriteRun) -> None:
    def send(batch: list[dict[str, Any]], _offset: int) -> None:
        try:
            resp = requests.post(f"{base}/rest/v1/finding_clause", json=batch, timeout=60,
                                 params={"on_conflict": "finding_id,citation_key,citation_paragraph"},
                                 headers=_headers(key, **{"Content-Type": "application/json",
                                                          "Prefer": "resolution=ignore-duplicates,return=minimal"}))
        except requests.RequestException as exc:
            raise RuntimeError(f"finding_clause 쓰기 실패: {type(exc).__name__}") from None
        if resp.status_code not in (200, 201, 204):
            raise RuntimeError(f"finding_clause HTTP {resp.status_code}")
    bulk.write(rows, send)


def run(base: str, key: str, since: str, *, apply: bool, bulk: BulkWriteRun | None = None) -> str:
    """한 번 돌리고 결과 한 줄. 관문 미달이면 쓰지 않고 GateFailed."""
    phrases = fetch_phrases(base, key)
    if phrases is None:
        return "SKIP(관찰문 사전 없음 — 179)"
    rows = fetch_findings(base, key, since)
    found = _candidates(rows, phrases)
    new = [(r, c) for r, c in found if c[0] not in r["keys"]]  # 본문 인용 등으로 이미 같은 조항이면 더하지 않는다
    head = f"대상 {len(rows):,} · 가까운 문장 {len(found):,} · 새로 이을 것 {len(new):,}"
    if not new:
        return head
    g = _gate_for(base, key, found, phrases)
    line = f"{head} · 공식 인용 일치({g['mode']}) {g['agree']:,}/{g['sample']:,} 기준 {MIN_RATE * 100:g}%"
    if not g["passed"]:
        raise GateFailed(f"가까운 문장 연결 관문 미달 — 적재 안 함 · {line}")
    if not apply:
        return "미리보기(쓰기 0) · " + line
    _write(base, key, [{"finding_id": r["finding_id"], "citation_key": c[0], "citation_paragraph": c[1],
                        "confidence": CONFIDENCE, "basis": BASIS_NEAR, "raw_ref": c[2]} for r, c in new],
           bulk or BulkWriteRun())
    return "적재 · " + line


def health_counts(rows: list[dict[str, Any]], phrases: list[Phrase]) -> dict[str, int]:
    """점검 재료. like = 표준 관찰문을 쓴 글(이미 이어졌거나 LIKE_SIM 이상), linked = 그중 이어진 글."""
    out = {"findings": len(rows), "like": 0, "linked": 0, "near_expected": 0, "near_linked": 0}
    for r in rows:
        if BASIS_EXACT in r["bases"]:
            out["like"] += 1
            out["linked"] += 1
            continue
        sim, clause = classify(r.get("finding_text"), phrases)
        done = BASIS_NEAR in r["bases"] or (clause is not None and clause[0] in r["keys"])
        out["like"] += sim >= LIKE_SIM or done
        out["linked"] += done
        if clause:
            out["near_expected"] += 1
            out["near_linked"] += done
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--all", action="store_true", help="전체 이력")
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(기본은 미리보기)")
    ap.add_argument("--supabase-url", default=None)
    ap.add_argument("--service-role-key", default=None)
    a = ap.parse_args(argv)
    creds = resolve_supabase_service_credentials(a)
    base = normalize_supabase_url(creds[0]) if creds else None
    if creds is None or base is None:
        print("[std-near] SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 미설정 또는 형식 오류", file=sys.stderr)
        return 2
    try:
        print("[std-near] " + run(base, creds[1], ALL_SINCE if a.all else since_iso(a.days), apply=a.apply))
    except RuntimeError as exc:  # GateFailed 포함
        print(f"[std-near] 실패: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
