#!/usr/bin/env python3
"""구글 색인 표본 점검 — 얇은 문서 vs 두꺼운 문서가 구글에 실제로 색인됐는가 (2026-11-09).

왜: 11-09 Search Console 에서 "크롤링됨/발견됨 - 현재 색인 안 됨" 2,793장이 대부분 얇은 문서·업체
페이지였다. #1429 가 얇은 페이지에 googlebot 전용 noindex 를 걸었고, 2단계(해설 보강)가 뒤따른다.
그 효과를 "느낌"이 아니라 매주 같은 방식의 표본으로 본다.

무엇을: `web/data/findings_docs.json` 문서 페이지를 render.is_thin_doc_page 로 얇음/두꺼움으로 나누고,
각 묶음에서 주차 고정(결정론) 표본 N 개를 골라 **URL Inspection API**
(POST searchconsole.googleapis.com/v1/urlInspection/index:inspect)로 색인 상태를 묻는다.
하루 쿼터는 속성당 2,000건 — 기본 표본 ko·en × 얇음·두꺼움 × 15 = 60건.

용어·핵심 페이지 버킷(2026-12-09): 구글 유입이 바닥이라, 사이트에서 가장 가치 큰 페이지(용어사전·홈·
브리프 최신호)가 색인되는지도 같은 표본에 싣는다. `glossary` = sitemap.xml 에 실린 /glossary/<slug>/ ·
/en/glossary/<slug>/ 중 주차 고정 결정론 표본(언어별 N건), `core` = 고정 목록(홈·용어사전 색인·지적사항·
아카이브·최신 브리프 1호 = ko 5 + en 3 = 8건). 추가 호출은 15×2 + 8 = 38건 → 총 98건(쿼터의 약 5%).
URL 검사는 호출당 1~3초라 순차 실행해도 약 5분 안쪽 — 워크플로 20분 제한에 넉넉히 든다.

결과: GitHub Job Summary 표 + `gsc_index_sample.json`(아티팩트). DB 에는 쓰지 않는다(마이그레이션 없음).
읽는 법: 두꺼운 묶음의 PASS(색인됨) 비율이 오르는지, 얇은 묶음은 "noindex 태그로 제외"로 바뀌는지.

인증·속성 선택은 collect_search_console.py 를 그대로 쓴다(서비스 계정 `GSC_SERVICE_ACCOUNT_JSON`).
미설정이면 클린 skip(exit 0).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys
from collections import Counter
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))

INSPECT_URL = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
SITE = "https://grm-solutions.com"
DEFAULT_PER_BUCKET = 15
KST = dt.timezone(dt.timedelta(hours=9), "KST")
SITEMAP_URL = SITE + "/sitemap.xml"

#: 핵심 페이지 고정 목록(사이트 경로 — 최신 브리프 1호는 따로 붙인다). 언어별로 센다.
CORE_PATHS: dict[str, tuple[str, ...]] = {
    "ko": ("", "glossary/", "findings/", "archive/"),
    "en": ("en/", "en/glossary/", "en/findings/"),
}
_SITEMAP_GLOSSARY = re.compile(re.escape(SITE) + r"/(en/)?glossary/([^/<>\s]+)/")
_SITEMAP_BRIEF = re.compile(re.escape(SITE) + r"/briefs/(\d{4}-\d{2}-\d{2})/")


def week_key(today: dt.date) -> str:
    y, w, _ = today.isocalendar()
    return f"{y}-W{w:02d}"


def pick_sample(doc_ids: list[str], n: int, salt: str) -> list[str]:
    """주차 고정 결정론 표본 — 같은 주에 다시 돌려도 같은 표본(순수 함수)."""
    keyed = sorted(doc_ids, key=lambda d: hashlib.sha256((salt + d).encode()).hexdigest())
    return keyed[:n]


def doc_url(doc_id: str, lang: str) -> str:
    return f"{SITE}/{'en/' if lang == 'en' else ''}findings/doc/{doc_id}/"


def buckets(docs: list[dict[str, Any]], lang: str) -> dict[str, list[str]]:
    import render
    out: dict[str, list[str]] = {"thin": [], "thick": []}
    for d in docs:
        did = str(d.get("document_id") or "")
        if not did:
            continue
        out["thin" if render.is_thin_doc_page(d, lang) else "thick"].append(did)
    return out


def sitemap_glossary_slugs(xml: str) -> dict[str, list[str]]:
    """sitemap.xml 본문에서 용어 낱말 slug 를 언어별로 뽑는다(색인 페이지 /glossary/ 자체는 제외 — 순수 함수)."""
    out: dict[str, list[str]] = {"ko": [], "en": []}
    for loc in re.findall(r"<loc>([^<]+)</loc>", xml):
        m = _SITEMAP_GLOSSARY.fullmatch(loc.strip())
        if m:
            out["en" if m.group(1) else "ko"].append(m.group(2))
    return {k: sorted(set(v)) for k, v in out.items()}


def sitemap_latest_brief(xml: str) -> str:
    """sitemap.xml 의 /briefs/YYYY-MM-DD/ 중 가장 늦은 발행일(없으면 빈 문자열)."""
    pubs = [m.group(1) for loc in re.findall(r"<loc>([^<]+)</loc>", xml)
            if (m := _SITEMAP_BRIEF.fullmatch(loc.strip()))]
    return max(pubs, default="")


def local_glossary_slugs() -> dict[str, list[str]]:
    """sitemap 을 못 읽을 때의 대체 — sitemap 이 쓰는 것과 같은 원천(정본 용어 id)에서 파생한다."""
    import render
    ids = sorted({str(t["id"]) for t in (render.load_glossary() or []) if t.get("id")})
    return {"ko": ids, "en": ids}


def local_latest_brief(briefs_dir: pathlib.Path | None = None) -> str:
    d = briefs_dir or ROOT / "web" / "data" / "briefs"
    pubs = [m.group(1).replace("_", "-") for f in d.glob("brief_web_*.json")
            if (m := re.fullmatch(r"brief_web_(\d{4}_\d{2}_\d{2})\.json", f.name))]
    return max(pubs, default="")


def core_urls(latest_pub: str) -> dict[str, list[str]]:
    """핵심 페이지 고정 목록(언어별 URL). 최신 브리프 1호는 한국어 쪽에만 붙는다(영어 브리프는 sitemap 비등록)."""
    out = {lang: [f"{SITE}/{p}" for p in paths] for lang, paths in CORE_PATHS.items()}
    if latest_pub:
        out["ko"].append(f"{SITE}/briefs/{latest_pub}/")
    return out


def extra_url_plan(week: str, per_bucket: int, slugs: dict[str, list[str]],
                   latest_pub: str) -> list[tuple[str, str, str]]:
    """용어·핵심 버킷의 (lang, bucket, url) 목록 — 입력이 같으면 항상 같은 결과(순수 함수)."""
    plan: list[tuple[str, str, str]] = []
    for lang in ("ko", "en"):
        pre = "en/" if lang == "en" else ""
        for slug in pick_sample(slugs.get(lang, []), per_bucket, f"{week}:{lang}:glossary:"):
            plan.append((lang, "glossary", f"{SITE}/{pre}glossary/{slug}/"))
    for lang, urls in core_urls(latest_pub).items():
        plan.extend((lang, "core", u) for u in urls)
    return plan


def fetch_sitemap() -> str:
    """구글이 읽는 실제 sitemap.xml. 실패하면 빈 문자열(호출부가 로컬 원천으로 대체)."""
    import requests
    try:
        r = requests.get(SITEMAP_URL, timeout=30)
    except requests.RequestException:
        return ""
    return r.text if r.status_code == 200 else ""


def summarize(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """묶음별 coverageState 개수(순수 함수)."""
    agg: dict[str, Counter] = {}
    for r in rows:
        agg.setdefault(f"{r['lang']}·{r['bucket']}", Counter())[r.get("coverage") or r.get("error") or "?"] += 1
    return {k: dict(v.most_common()) for k, v in agg.items()}


def inspect(token: str, site_url: str, url: str) -> dict[str, Any]:
    import requests
    r = requests.post(INSPECT_URL, timeout=30,
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                      json={"inspectionUrl": url, "siteUrl": site_url, "languageCode": "ko"})
    if r.status_code >= 300:
        return {"error": f"HTTP {r.status_code}"}
    res = ((r.json() or {}).get("inspectionResult") or {}).get("indexStatusResult") or {}
    return {"verdict": res.get("verdict"), "coverage": res.get("coverageState"),
            "indexing": res.get("indexingState"), "last_crawl": res.get("lastCrawlTime")}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-bucket", type=int, default=DEFAULT_PER_BUCKET)
    ap.add_argument("--docs", default=str(ROOT / "web" / "data" / "findings_docs.json"))
    ap.add_argument("--out", default="gsc_index_sample.json")
    a = ap.parse_args(argv)

    raw = os.environ.get("GSC_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        print("GSC_SERVICE_ACCOUNT_JSON 미설정 - skip")
        return 0
    import collect_search_console as csc
    token = csc.access_token(raw)
    site_url = os.environ.get("GSC_SITE_URL", "").strip() or csc.pick_site(
        csc.list_sites(token), "grm-solutions.com")

    docs = (json.load(open(a.docs, encoding="utf-8")) or {}).get("documents") or []
    observed_on = dt.datetime.now(KST).date()
    wk = week_key(observed_on)
    rows: list[dict[str, Any]] = []
    for lang in ("ko", "en"):
        for bucket, ids in buckets(docs, lang).items():
            for did in pick_sample(ids, a.per_bucket, f"{wk}:{lang}:{bucket}:"):
                url = doc_url(did, lang)
                rows.append({"lang": lang, "bucket": bucket, "url": url, **inspect(token, site_url, url)})

    xml = fetch_sitemap()
    slugs = sitemap_glossary_slugs(xml)
    if not (slugs["ko"] or slugs["en"]):
        slugs = local_glossary_slugs()
    latest_pub = sitemap_latest_brief(xml) or local_latest_brief()
    for lang, bucket, url in extra_url_plan(wk, a.per_bucket, slugs, latest_pub):
        rows.append({"lang": lang, "bucket": bucket, "url": url, **inspect(token, site_url, url)})

    summary = summarize(rows)
    payload = {"week": wk, "observed_on": observed_on.isoformat(), "summary": summary, "rows": rows}
    pathlib.Path(a.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"## 구글 색인 표본 {wk} (문서·용어 묶음당 최대 {a.per_bucket}건, 핵심 페이지 고정 목록)", "", "| 묶음 | 상태별 개수 |", "|---|---|"]
    for k, v in sorted(summary.items()):
        lines.append(f"| {k} | " + " · ".join(f"{s} {n}" for s, n in v.items()) + " |")
    text = "\n".join(lines) + "\n"
    print(text)
    gs = os.environ.get("GITHUB_STEP_SUMMARY")
    if gs:
        with open(gs, "a", encoding="utf-8") as f:
            f.write(text)
    errors = sum(1 for r in rows if r.get("error"))
    return 1 if rows and errors == len(rows) else 0


if __name__ == "__main__":
    raise SystemExit(main())
