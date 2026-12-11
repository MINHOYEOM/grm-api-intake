"""[월간 주제 모음 2026-12-11] 영어 전용 월간 주제 모음 페이지 — /en/topics/<topic>/<YYYY-MM>/.

한 주제(분류 코드 묶음)에 대해, 한 달 동안 공개된 지적을 인용 조항별로 묶어 보여 주는 정적 페이지.
순수 함수만 둔다 — 네트워크·DB·now() 0(render.py 순수성 가드). 데이터는 커밋된 스냅샷
`web/data/monthly_topics.json`(스키마 grm-monthly-topics/v1)이고, 그것을 만드는 쪽은 루트의
`monthly_topics_refresh.py` 다(finding_clause 가 service-role 전용이라 anon 으로는 못 읽는다).

## 영어 전용인 이유
스냅샷의 본문은 규제기관이 쓴 **원문(영어)** 이다. 한국어 층(번역)은 일부러 싣지 않는다. 한국어 트리에
이 페이지를 두려면 국문 번역·한국어 문안 전량이 따로 필요하고 hreflang 짝도 맞춰야 한다 — v1 범위 밖.
그래서 한국어 트리·en_paths(= 양 트리 짝 선언)에는 넣지 않고 영어 트리에만 낸다(sitemap 은 facet_paths).

## 주제 설정 표 (TOPICS)
주제를 더하려면 이 표에 한 줄을 더한다(슬러그·분류 코드·문안). 스냅샷은 refresh 가 표의 분류 코드로 뽑는다.

## 선택 규칙 (결정론)
스냅샷 행 = findings.category_code ∈ 주제 분류 · scope_status='ok' · review_status='accepted' · 원문이 영어.
그 위에 **무균 맥락 필터**(`has_sterile_context`)를 렌더가 한 번 더 건다 — 분류가 `contamination_control`
로 들어온 비무균 미생물·원료의약품·교차오염 지적(예: "drug substances 의 미생물 오염 방지 절차")은 이 주제가
아니므로 뺀다. 규칙: 지적 본문이 무균·청정구역 어휘를 하나라도 담아야 한다(SC_TERMS). "non-sterile" 은
먼저 지우고 본다(비무균이라는 말이 무균 어휘로 잡히지 않게). 절단·번역·요약 없이 본문 그대로를 대상으로 한다.

## 임계
필터 뒤 지적이 MIN_FINDINGS(10) 미만인 달은 페이지를 만들지 않는다(색인에도 안 나온다).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable

DATA_FILE = Path(__file__).resolve().parent / "data" / "monthly_topics.json"
SCHEMA = "grm-monthly-topics/v1"
ROUTE = "topics/"

#: 달 페이지를 만들 최소 지적 수(필터 뒤). 근거: 12개월 실측(필터 뒤 월별 20~110건)에서 가장 얇은 달도 20건 안팎이다 —
#: 10 미만이면 인용 조항별 표 3~4개와 '한눈에' 숫자 4칸이 한두 줄짜리가 되어 월간 모음이 아니라 목록 조각이 된다.
#: 더 높이면(예: 30) 실제 공개분이 있는 달이 빠지고, 더 낮추면 얇은 자동 생성 페이지가 늘어난다(구글 품질 대응 맥락).
MIN_FINDINGS = 10
#: 롤링 창 — 마지막 완성 달(through)부터 거슬러 이 개월 수만 싣는다(refresh 의 스냅샷 · 렌더 · 색인 모두 이 한 상수).
#: 창을 벗어난 달은 그냥 사라진다(스냅샷에 남은 옛 행도 렌더하지 않는다). 구글 회복 국면에서 자동 생성 페이지가
#: 한꺼번에 늘지 않게 하는 상한이다 — 사이트맵 상한(web/tests/test_google_sitemap_guard.py)은 이 값 + 색인 1장.
WINDOW_MONTHS = 12
#: 인용 조항 묶음의 최대 개수와 묶음이 되는 최소 지적 수.
MAX_GROUPS = 4
MIN_GROUP_FINDINGS = 3
#: 화면에 싣는 지적 한 줄의 최대 길이(저장은 무절단 — 화면에서만 줄인다).
DISPLAY_MAX = 260
#: 인용 조항으로 인정하는 finding_clause 신뢰도 하한(106 마이그레이션 주석의 소비자 권장 0.8).
MIN_CLAUSE_CONFIDENCE = 0.8

MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December")

_HANGUL = re.compile(r"[ㄱ-ㆎ가-힣]")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

#: 주제 설정 표. 더하려면 한 줄 — refresh 와 렌더가 같은 표를 읽는다.
TOPICS: tuple[dict[str, Any], ...] = (
    {
        "slug": "aseptic-processing",
        "title": "Aseptic processing and contamination control",
        "categories": ("aseptic_sterility_assurance", "contamination_control"),
        "category_names": "aseptic processing / sterility assurance and contamination control",
        "blurb": "Findings on sterile manufacturing: aseptic technique, cleanroom and environmental "
                 "control, sterilization and contamination control, as published by inspectors.",
        # 지적 본문에 이 낱말이 하나라도 있어야 주제에 든다(has_sterile_context).
        "context_terms": (
            r"steril\w*", r"aseptic\w*", r"parenteral\w*", r"injectable\w*", r"ophthalmic",
            r"endotoxin\w*", r"pyrogen\w*", r"depyrogen\w*", r"clean ?rooms?",
            r"classified (?:area|areas|room|rooms|manufacturing|space|spaces|environment)\w*",
            r"grade [a-d]", r"iso ?(?:class )?[5-8]", r"isolators?",
            r"restricted access barrier", r"rabs", r"laminar", r"unidirectional",
            r"media fills?", r"process simulation", r"lyophili\w*", r"freeze[- ]dr\w*",
            r"smoke stud\w*", r"autoclav\w*", r"container[- ]closure", r"hepa",
        ),
        # 인용 조항 묶음 아래의 한 줄 설명(있는 키만). 없으면 설명 없이 조항 이름만.
        "clause_notes": {
            "21 CFR 211.113": "Control of microbiological contamination: written procedures to prevent "
                              "contamination of sterile products, including validation of aseptic and "
                              "sterilization processes.",
            "21 CFR 211.42": "Design and construction features of facilities, including separate or "
                             "defined areas and control systems.",
            "21 USC 351": "FD&C Act section 501: adulterated drugs.",
        },
        # 함께 읽을 기준 조항(라벨은 clause_text_page.ref_href 가 읽는 형태). 그 트리에 페이지가 있을 때만 건다.
        "related": (
            ("EU GMP Annex 1", "Manufacture of sterile medicinal products"),
            ("EU GMP Part I, Chapter 5", "Production, including prevention of cross-contamination"),
        ),
        # [조항 원문 → 월간 모음 링크 2026-12-11] 영어 조항 원문 페이지 하단에 이 주제 색인으로 가는 '함께 읽을 거리' 한 줄을
        # 거는 조항 목록 — 라벨은 ref_href 가 읽는 형태. 라벨이 조항 1개로 풀리면 그 페이지만, 문서 목차로 풀리면(예: Annex 1)
        # 그 문서 아래 영어 조항 페이지 전부(접두). 영어 트리에 페이지가 없는 라벨은 조용히 빠진다(링크 대상이 있을 때만 건다).
        "clause_links": ("EU GMP Annex 1", "EU GMP Part I, Chapter 5", "21 CFR 211.113", "21 CFR 211.42"),
        "link_label": "Monthly roundup: aseptic processing and contamination control findings",
    },
)


class SnapshotError(ValueError):
    """스냅샷 형식 위반 — 깨진 정본이 조용히 나가지 않게 빌드를 멈춘다."""


def topic_by_slug(slug: str) -> "dict[str, Any] | None":
    return next((t for t in TOPICS if t["slug"] == slug), None)


def month_route(topic_slug: str, month: str) -> str:
    return f"{ROUTE}{topic_slug}/{month}/"


def topic_route(topic_slug: str) -> str:
    return f"{ROUTE}{topic_slug}/"


def month_label(month: str) -> str:
    return f"{MONTH_NAMES[int(month[5:7]) - 1]} {month[:4]}"


def long_date(iso: str) -> str:
    return f"{int(iso[8:10])} {MONTH_NAMES[int(iso[5:7]) - 1]} {iso[:4]}"


def next_month_key(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return f"{y + 1}-01" if m == 12 else f"{y}-{m + 1:02d}"


def window_floor(through: str) -> str:
    """창의 가장 이른 달(포함) — through 에서 WINDOW_MONTHS-1 개월 전."""
    idx = int(through[:4]) * 12 + int(through[5:7]) - 1 - (WINDOW_MONTHS - 1)
    return f"{idx // 12}-{idx % 12 + 1:02d}"


def in_window(month: str, through: str) -> bool:
    return window_floor(through) <= month <= through


# ── 로드·검증 ──────────────────────────────────────────────────────────────────────────

def validate(snap: dict[str, Any]) -> None:
    if snap.get("schema_version") != SCHEMA:
        raise SnapshotError(f"monthly_topics 스키마 불일치: {snap.get('schema_version')!r}")
    through = snap.get("through")
    if not isinstance(through, str) or not _MONTH.match(through):
        raise SnapshotError(f"through 형식 오류: {through!r}")
    topics = snap.get("topics")
    if not isinstance(topics, dict):
        raise SnapshotError("topics 없음")
    for slug, t in topics.items():
        cfg = topic_by_slug(slug)
        if cfg is None or not _SLUG.match(slug):
            raise SnapshotError(f"설정 표에 없는 주제: {slug!r}")
        if tuple(t.get("categories") or ()) != tuple(cfg["categories"]):
            raise SnapshotError(f"{slug}: 분류 코드가 설정 표와 다르다(스냅샷을 다시 만들어야 한다)")
        for month, m in (t.get("months") or {}).items():
            if not _MONTH.match(month):
                raise SnapshotError(f"{slug}: 달 키 형식 오류 {month!r}")
            if month > through:
                raise SnapshotError(f"{slug}: through({through}) 이후의 달 {month} — 미완성 달은 싣지 않는다")
            if not isinstance(m.get("non_english"), int):
                raise SnapshotError(f"{slug} {month}: non_english 없음")
            for r in m.get("rows") or []:
                for k in ("id", "doc", "ag", "src", "firm", "date", "text", "url", "cl"):
                    if k not in r:
                        raise SnapshotError(f"{slug} {month}: 행에 {k} 없음")
                if not _DATE.match(r["date"]) or r["date"][:7] != month:
                    raise SnapshotError(f"{slug} {month}: 날짜-달 불일치 {r['date']!r}")
                if not r["url"].startswith(("http://", "https://")):
                    raise SnapshotError(f"{slug} {month}: 원문 링크 형식 오류")


def load_snapshot(path: Path = DATA_FILE) -> "dict[str, Any] | None":
    """정본 로드. 파일이 없으면 None(페이지·진입 링크가 전부 조용히 빠진다). 형식 위반은 SnapshotError."""
    if not path.is_file():
        return None
    snap = json.loads(path.read_text(encoding="utf-8"))
    validate(snap)
    return snap


# ── 선택 규칙 ──────────────────────────────────────────────────────────────────────────

_NON_STERILE = re.compile(r"\bnon[-\s]?steril\w*|\bnot (?:be )?steril\w*|\bunsteril\w*", re.I)
_CONTEXT_CACHE: dict[str, "re.Pattern[str]"] = {}


def _context_re(topic: dict[str, Any]) -> "re.Pattern[str]":
    key = topic["slug"]
    if key not in _CONTEXT_CACHE:
        _CONTEXT_CACHE[key] = re.compile(r"\b(?:" + "|".join(topic["context_terms"]) + r")\b", re.I)
    return _CONTEXT_CACHE[key]


def has_sterile_context(text: str, topic: "dict[str, Any] | None" = None) -> bool:
    """지적 본문이 무균·청정구역 맥락을 담았는가. 비무균("non-sterile")을 먼저 지우고 본다."""
    topic = topic or TOPICS[0]
    return bool(_context_re(topic).search(_NON_STERILE.sub(" ", text or "")))


def select_rows(rows: Iterable[dict[str, Any]], topic: dict[str, Any]
                ) -> "tuple[list[dict[str, Any]], int]":
    """(남은 행, 맥락 필터로 뺀 수). 순서는 입력 그대로가 아니라 (날짜, id) 로 고정한다."""
    kept, dropped = [], 0
    for r in sorted(rows, key=lambda r: (r["date"], r["id"])):
        if has_sterile_context(r["text"], topic):
            kept.append(r)
        else:
            dropped += 1
    return kept, dropped


def display_text(text: str) -> str:
    """화면용 한 줄 — 공백만 접고 길면 낱말 경계에서 줄인다(저장 본문은 무절단)."""
    t = " ".join(text.split())
    if len(t) <= DISPLAY_MAX:
        return t
    cut = t[:DISPLAY_MAX].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut + " …"


# ── 뷰 ────────────────────────────────────────────────────────────────────────────────

SOURCE_LABELS = {
    "FDA 483": "FDA Form 483",
    "FDA Warning Letter": "FDA warning letter",
    "Health Canada Inspection": "Health Canada inspection report",
    "EU GMP NCR (EudraGMDP)": "EU GMP non-compliance report",
    "MHRA GMP NCR": "MHRA GMP non-compliance statement",
}
_EU_UK = {"EMA", "MHRA"}


def _clauses_of(row: dict[str, Any]) -> list[str]:
    return [c for c in row["cl"] if c and not _HANGUL.search(c)]


def _firm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.casefold()).strip()


def _join_and(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def build_groups(rows: list[dict[str, Any]], notes: dict[str, str]) -> list[dict[str, Any]]:
    """인용 조항 묶음. 조항을 인용한 지적 수 순(동수는 이름순)으로 순위를 매기고, 지적은 자기가 인용한
    조항 중 **순위가 가장 높은 묶음 하나**에 들어간다(분할이라 묶음 합계 = 전체). 남은 것은 '조항 없음'."""
    cite: dict[str, int] = {}
    for r in rows:
        for c in set(_clauses_of(r)):
            cite[c] = cite.get(c, 0) + 1
    ranked = [c for c, n in sorted(cite.items(), key=lambda kv: (-kv[1], kv[0]))
              if n >= MIN_GROUP_FINDINGS][:MAX_GROUPS]
    buckets: dict[str, list[dict[str, Any]]] = {c: [] for c in ranked}
    rest: list[dict[str, Any]] = []
    for r in rows:
        cs = set(_clauses_of(r))
        home = next((c for c in ranked if c in cs), None)
        (buckets[home] if home else rest).append(r)
    out = []
    for c in ranked:
        out.append({"key": c, "title": c, "note": notes.get(c, ""), "rows": buckets[c], "other": False})
    if rest:
        out.append({"key": "", "title": "No clause linked" if ranked else "Findings",
                    "note": "Classified under the topic from the wording of the finding; no clause "
                            "from the groups above is linked to these findings in GRM's records.",
                    "rows": rest, "other": True})
    return out


def _doc_rows(rows: list[dict[str, Any]], doc_slugs: dict[str, str]) -> list[dict[str, Any]]:
    by_doc: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_doc.setdefault(r["doc"], []).append(r)
    out = []
    for doc, rs in by_doc.items():
        first = rs[0]
        slug = doc_slugs.get(doc)
        out.append({
            "doc": doc, "date": first["date"], "firm": first["firm"], "country": first.get("ctry", ""),
            "text": display_text(first["text"]), "n": len(rs),
            "doc_path": f"findings/doc/{slug}/" if slug else "",
            "source_url": first["url"],
        })
    out.sort(key=lambda d: (-d["n"], d["date"], d["doc"]))
    return out


def build_month_view(topic: dict[str, Any], month: str, rows: list[dict[str, Any]],
                     non_english: int, dropped: int, *, doc_slugs: dict[str, str],
                     clause_href: Callable[[str], str], related_href: Callable[[str], str],
                     about_href: str, abs_url: Callable[[str], str],
                     prev_month: str, next_month: str) -> dict[str, Any]:
    """달 페이지 1장의 뷰. 입력 rows 는 select_rows 를 통과한 것."""
    docs = sorted({r["doc"] for r in rows})
    firms = {_firm_key(r["firm"]) for r in rows if r["firm"]}
    countries = {r["ctry"] for r in rows if r.get("ctry")}
    agencies = sorted({r["ag"] for r in rows})
    sources = sorted({SOURCE_LABELS.get(r["src"], r["src"]) for r in rows
                      if r["src"] in SOURCE_LABELS or r["src"].isascii()})
    groups = build_groups(rows, topic["clause_notes"])
    for g in groups:
        g["docs"] = _doc_rows(g["rows"], doc_slugs)
        g["n_findings"] = len(g["rows"])
        g["href"] = clause_href(g["key"]) if g["key"] else ""
        del g["rows"]

    # 한눈에 — 조항 두 칸은 순위 1·2 조항(겹침 허용), 모자라면 업체·국가 칸으로 채운다.
    cite_stats = []
    for g in groups:
        if g["other"]:
            continue
        n = sum(1 for r in rows if g["key"] in _clauses_of(r))
        d = len({r["doc"] for r in rows if g["key"] in _clauses_of(r)})
        cite_stats.append({"num": n, "label": f"findings citing {g['key']} ({d} document{'s' if d != 1 else ''})"})
    stats = [{"num": len(rows), "label": "findings"},
             {"num": len(docs), "label": "documents"}] + cite_stats[:2]
    for extra in ({"num": len(firms), "label": "firms"}, {"num": len(countries), "label": "site countries"}):
        if len(stats) < 4 and extra["num"]:
            stats.append(extra)

    dates = [r["date"] for r in rows]
    span = f"from {long_date(min(dates))} to {long_date(max(dates))}"
    eu_uk = sorted(a for a in agencies if a in _EU_UK)
    notes_have_hc = "HC" in agencies
    src_phrase = _join_and(sources) if sources else "public inspection records"
    top_clauses = [g for g in groups if not g["other"]][:2]
    month_text = month_label(month)
    title = topic["title"]
    related = []
    for label, desc in topic["related"]:
        href = related_href(label)
        if href:
            related.append({"label": label, "desc": desc, "path": href})

    view = {
        "topic_slug": topic["slug"], "month": month, "month_label": month_text,
        "path": month_route(topic["slug"], month), "topic_path": topic_route(topic["slug"]),
        "topic_title": title,
        "h1": f"{title}: public inspection findings, {month_text}",
        "n_findings": len(rows), "n_docs": len(docs), "stats": stats, "groups": groups,
        "span": span, "sources": src_phrase, "category_names": topic["category_names"],
        "eu_uk_present": bool(eu_uk), "has_hc": notes_have_hc,
        "non_english": non_english, "dropped": dropped,
        "top_clauses": [{"title": g["title"], "href": g["href"], "note": g["note"]} for g in top_clauses],
        "related": related, "about_href": about_href,
        "prev": {"month": prev_month, "label": month_label(prev_month),
                 "path": month_route(topic["slug"], prev_month)} if prev_month else None,
        "next": {"month": next_month, "label": month_label(next_month),
                 "path": month_route(topic["slug"], next_month)} if next_month else None,
        "next_label": month_label(next_month_key(month)),
    }
    view["description"] = (
        f"{len(rows)} findings from {len(docs)} public inspection documents published in {month_text}, "
        f"on aseptic processing and contamination control, grouped by the regulation they cite.")
    view["title_tag"] = f"{title}: inspection findings, {month_text} · GRM"
    view["json_ld"] = _json_ld(view, abs_url, doc_slugs)
    view["lastmod"] = max(dates)
    return view


def _flat_docs(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for g in groups:
        for d in g["docs"]:
            seen.setdefault(d["doc"], d)
    return sorted(seen.values(), key=lambda d: (d["date"], d["doc"]))


def _json_ld(view: dict[str, Any], abs_url: Callable[[str], str], doc_slugs: dict[str, str]) -> str:
    """CollectionPage + ItemList(문서마다 1항목) + 빵부스러기. 화면에 보이는 것만 담는다."""
    items = []
    for i, d in enumerate(_flat_docs(view["groups"]), start=1):
        url = abs_url(d["doc_path"]) if d["doc_path"] else d["source_url"]
        items.append({"@type": "ListItem", "position": i, "url": url,
                      "name": f"{d['firm']} ({d['date']})"})
    crumbs = [("Home", ""), ("Browse", "browse/"), (view["topic_title"], view["topic_path"]),
              (view["month_label"], "")]
    graph = [
        {"@type": "CollectionPage", "name": view["h1"], "description": view["description"],
         "url": abs_url(view["path"]), "inLanguage": "en",
         "isPartOf": {"@type": "WebSite", "name": "GRM", "url": abs_url("")},
         "mainEntity": {"@type": "ItemList", "numberOfItems": len(items), "itemListElement": items}},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": i, "name": n, **({"item": abs_url(p)} if p else {})}
            for i, (n, p) in enumerate(crumbs, start=1)]},
    ]
    return json.dumps({"@context": "https://schema.org", "@graph": graph},
                      ensure_ascii=False, indent=1).replace("<", "\\u003c")


def build_index_view(topic: dict[str, Any], months: list[dict[str, Any]], *,
                     abs_url: Callable[[str], str], about_href: str) -> dict[str, Any]:
    """주제 색인 — 만들어진 달만, 최신순."""
    items = [{"label": m["month_label"], "path": m["path"], "n_findings": m["n_findings"],
              "n_docs": m["n_docs"]} for m in sorted(months, key=lambda m: m["month"], reverse=True)]
    h1 = f"{topic['title']}: monthly roundups"
    desc = (f"Monthly roundups of public inspection findings on {topic['category_names']}, "
            f"grouped by the regulation they cite. Covers the last {WINDOW_MONTHS} complete months.")
    graph = [
        {"@type": "CollectionPage", "name": h1, "description": desc,
         "url": abs_url(topic_route(topic["slug"])), "inLanguage": "en",
         "mainEntity": {"@type": "ItemList", "numberOfItems": len(items), "itemListElement": [
             {"@type": "ListItem", "position": i, "name": it["label"], "url": abs_url(it["path"])}
             for i, it in enumerate(items, start=1)]}},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": abs_url("")},
            {"@type": "ListItem", "position": 2, "name": "Browse", "item": abs_url("browse/")},
            {"@type": "ListItem", "position": 3, "name": topic["title"]}]},
    ]
    return {"topic_slug": topic["slug"], "path": topic_route(topic["slug"]), "h1": h1,
            "title_tag": f"{h1} · GRM", "description": desc, "blurb": topic["blurb"],
            "category_names": topic["category_names"], "months": items,
            "window_months": WINDOW_MONTHS, "about_href": about_href,
            "json_ld": json.dumps({"@context": "https://schema.org", "@graph": graph},
                                  ensure_ascii=False, indent=1).replace("<", "\\u003c")}


def build_views(snap: "dict[str, Any] | None", *, doc_slugs: dict[str, str],
                clause_href: Callable[[str], str], related_href: Callable[[str], str],
                about_href: str, abs_url: Callable[[str], str]) -> "list[dict[str, Any]]":
    """주제마다 {topic, index, months[]}. 임계 미만 달은 만들지 않는다. 스냅샷이 없으면 빈 목록."""
    if not snap:
        return []
    out = []
    for slug in sorted(snap["topics"]):
        topic = topic_by_slug(slug)
        made: list[tuple[str, list[dict[str, Any]], int, int]] = []
        for month in sorted(snap["topics"][slug]["months"]):
            if not in_window(month, snap["through"]):
                continue
            m = snap["topics"][slug]["months"][month]
            kept, dropped = select_rows(m["rows"], topic)
            if len(kept) >= MIN_FINDINGS:
                made.append((month, kept, m["non_english"], dropped))
        if not made:
            continue
        months = []
        keys = [x[0] for x in made]
        for i, (month, kept, non_en, dropped) in enumerate(made):
            # 이웃 달 링크는 **만들어진 달**만 가리킨다(임계로 빠진 달로 보내지 않는다).
            prev_m = keys[i - 1] if i > 0 and keys[i - 1] == _prev_month(month) else ""
            next_m = keys[i + 1] if i + 1 < len(keys) and keys[i + 1] == next_month_key(month) else ""
            months.append(build_month_view(
                topic, month, kept, non_en, dropped, doc_slugs=doc_slugs, clause_href=clause_href,
                related_href=related_href, about_href=about_href, abs_url=abs_url,
                prev_month=prev_m, next_month=next_m))
        out.append({"topic": topic, "months": months,
                    "index": build_index_view(topic, months, abs_url=abs_url, about_href=about_href)})
    return out


def clause_links(views: "list[dict[str, Any]]", *, ref_href: Callable[[str], str],
                 page_hrefs: Iterable[str]) -> "dict[str, list[dict[str, str]]]":
    """영어 조항 원문 페이지 주소 → [{label, path}] — 주제 설정 표(clause_links)가 선언한 조항에만, 주제 색인으로.

    색인 페이지가 실제로 만들어진 주제(views)만 본다 — 스냅샷이 없거나 임계로 달이 하나도 없으면 링크도 없다.
    라벨이 조항 1개 주소면 그 페이지, 문서 목차 주소('/' 끝)면 그 아래 조항 페이지 전부. 페이지 집합에 없는 주소는 버린다."""
    pages = sorted(set(page_hrefs))
    out: dict[str, list[dict[str, str]]] = {}
    for v in views:
        topic = v["topic"]
        for label in topic.get("clause_links", ()):
            href = ref_href(label)
            if not href:
                continue
            hit = [href] if href in pages else ([h for h in pages if h.startswith(href)]
                                                if href.endswith("/") else [])
            for h in hit:
                links = out.setdefault(h, [])
                if all(x["path"] != v["index"]["path"] for x in links):
                    links.append({"label": topic["link_label"], "path": v["index"]["path"]})
    return out


def _prev_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"


def routes_present(views: "list[dict[str, Any]]") -> "set[str]":
    out: set[str] = set()
    for v in views:
        out.add(v["index"]["path"])
        out |= {m["path"] for m in v["months"]}
    return out


def browse_links(views: "list[dict[str, Any]]") -> "list[dict[str, str]]":
    """찾아보기(영어)에 거는 진입 줄 — 주제마다 1줄(색인 + 최신 달)."""
    out = []
    for v in views:
        latest = max(v["months"], key=lambda m: m["month"])
        out.append({"title": v["topic"]["title"], "path": v["index"]["path"],
                    "desc": f"Monthly roundups of public inspection findings. Latest: {latest['month_label']}."})
    return out
