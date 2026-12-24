"""자료실 가이드라인 최신성 주간 점검.

지난 판이 최신판처럼 열리지 않게 하는 장치다. 매주 공식 출처와 카탈로그를 대조해서
항목마다 '마지막 확인일'(`checked`)을 갱신하고, 달라진 점을 리포트로 남긴다.
메타는 `web/data/library_guideline_meta.json` 에 있다.

출처별 대조 방법:
  ich           항목의 공식 안내 페이지(`page_url`)에서 판 번호·Step 4 채택일·대체 표시를 읽는다.
  fda_guidance  FDA 가이던스 데이터셋(전체 행)에서 같은 id 의 발행일·최종/초안·주소를 비교한다.
                목록에서 빠지면 폐지일 수 있다.
  eu_gmp, pics  기존 수집기(`library_collect_*.collect_library_items`)로 공식 목록을 다시 읽어
                같은 id 의 발행일·주소를 비교한다.
  mfds          게시판 전체 목록 대조 수단이 없다. 개별 게시물 링크 상태로만 확인한다.
                새 판은 매주 자료실 수집이 새 항목으로 올린다. 같은 제목의 현행 항목이
                둘이 되면 '대체 관계 확인' 으로 알린다.

공통으로 링크 점검(`library_health.json`, 주 1회)이 살아 있다고 본 항목만 확인 처리한다.
링크 점검은 이 점검보다 뒤에 돌므로, 이번에 새로 들어온 항목은 점검 기록이 없다. 그런 링크는
같은 판정(`library_linkcheck.probe_url`)으로 그 자리에서 확인한다. 기록 파일은 바꾸지 않는다.
확인하지 못한 항목은 `checked` 를 그대로 둔다. 확인일이 45일을 넘으면 CI 시험
(tests/test_library_guideline_meta.py)이 실패한다. 점검이 멈춰도 조용히 지나가지 않는다.

`--register-new` 는 네트워크 없이 메타가 없는 항목에 상태를 매긴다. 주간 수집이 공식 목록에서
막 가져온 새 항목이 대상이고, 확인일은 실행일이다.
"""

from __future__ import annotations

import argparse
import html as html_lib
import importlib
import json
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
LIBRARY_DIR = ROOT / "web" / "data" / "library"
META_FILE = ROOT / "web" / "data" / "library_guideline_meta.json"
HEALTH_FILE = ROOT / "web" / "data" / "library_health.json"
REPORT_FILE = ROOT / "web" / "data" / "library_currency_report.json"

GUIDELINE_SOURCES = ("ich", "fda_guidance", "eu_gmp", "pics", "mfds")
STATUSES = ("current", "draft", "superseded", "withdrawn")
LIVE_STATUSES = ("current", "draft")
STALE_DAYS = 45
HEALTH_MAX_AGE_DAYS = 10
NEW_LINK_BUDGET_SECONDS = 300.0   # 기록 없는 새 링크 확인에 쓰는 총 시간. 넘으면 남은 링크는 '기록 없음' 그대로
REPORT_SCHEMA = "grm-library-currency/v1"
USER_AGENT = "GRM-Library-Currency/1.0 (+https://github.com/MINHOYEOM/grm-api-intake)"

_TOKEN_RE = re.compile(r"^([QM]\d+[A-Z]?(?:\(R\d+\))?)(?![A-Za-z0-9])")
_REV_RE = re.compile(r"\(R\d+\)")
_MONTHS = {m: i for i, m in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"), start=1)}


# ── 공통 ────────────────────────────────────────────────────────────────────
def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def load_catalogs(library_dir: Path = LIBRARY_DIR) -> dict[str, list[dict]]:
    return {src: load_json(library_dir / f"{src}.json")["items"] for src in GUIDELINE_SOURCES}


def meta_key(source: str, item_id: str) -> str:
    return f"{source}:{item_id}"


def default_status(item: dict) -> str:
    return "draft" if "draft" in str(item.get("doc_type") or "").lower() else "current"


def register_new(catalogs: dict[str, list[dict]], meta: dict[str, dict], run_date: date) -> list[str]:
    """메타 상태가 없는 항목에 상태·확인일을 매긴다(주간 수집이 막 가져온 새 항목)."""
    added = []
    for source, items in catalogs.items():
        for item in items:
            entry = meta.setdefault(meta_key(source, item["id"]), {})
            if entry.get("status"):
                continue
            entry["status"] = default_status(item)
            entry.setdefault("checked", run_date.isoformat())
            added.append(meta_key(source, item["id"]))
    return added


def _clean_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw or "")
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def _iso_from_words(text: str) -> str:
    m = re.match(r"\s*(\d{1,2}) ([A-Za-z]+) (\d{4})", text or "")
    if not m or m.group(2).lower() not in _MONTHS:
        return ""
    return f"{int(m.group(3)):04d}-{_MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"


def version_token(item: dict) -> str:
    m = _TOKEN_RE.match(str(item.get("title_en") or "").strip())
    return m.group(1) if m else ""


def _base(token: str) -> str:
    return _REV_RE.sub("", token or "").upper()


def _norm_title(item: dict) -> str:
    title = str(item.get("title_ko") or item.get("title_en") or "")
    title = _REV_RE.sub("", title)
    title = re.sub(r"\[[^\]]*\]|\([^)]*개정[^)]*\)", "", title)
    return re.sub(r"[\s\-–·:,.()]+", "", title).lower()


# ── ICH: 가이드라인 안내 페이지 ────────────────────────────────────────────
_SUPERSEDES_RE = re.compile(
    r"\b(?:supersedes|replaces)\s+(?:the\s+)?(?:previous\s+)?(.{1,120}?)\s+[Gg]uidelines?\b")
_CODE_RE = re.compile(r"\b(Q\d+[A-Z]?|[EMS]\d+[A-Z]?)(\(R\d+\))?(?:\s*[-–]\s*(?:Q\d+)?([A-Z]))?")


def superseded_codes(text: str) -> list[str]:
    """새 판 본문의 '…supersedes the previous ICH Q1A-Q1F and ICH Q5C guidelines' 문장 → 대체된 코드.
    범위(Q1A-Q1F·Q1A-F)는 펼친다. 개정 번호가 붙은 코드(Q3D(R1))는 그 판만 가리킨다."""
    out: list[str] = []
    for m in _SUPERSEDES_RE.finditer(text or ""):
        for code, rev, last in _CODE_RE.findall(m.group(1)):
            if last and code[-1].isalpha() and code[-1] <= last:
                stem = code[:-1]
                out += [stem + chr(c) for c in range(ord(code[-1]), ord(last) + 1)]
            else:
                out.append(code + rev)
    return list(dict.fromkeys(out))


def parse_ich_page(page_html: str) -> dict[str, Any]:
    """ICH 가이드라인 페이지 → 판 번호·상태·Step 4 채택일·대체 표시."""
    text = _clean_text(page_html)
    head_start = text.find("Guidelines & Products /")
    number_at = text.find("Guideline number:")
    head = text[head_start:number_at] if 0 <= head_start < number_at else ""
    out: dict[str, Any] = {"superseded": bool(re.search(r"\bSuperseded\b", head))}
    m = re.search(r"Guideline number:\s*(\S+)", text)
    if m:
        out["number"] = m.group(1).strip()
    m = re.search(r"Status:\s*(Withdrawn|[^:]{0,60}?\(Step \d\))", text)
    if m:
        out["status"] = m.group(1).strip()
    m = re.search(r"Adopted \(Step 4\):\s*(\d{1,2} [A-Za-z]+ \d{4})", text)
    if m:
        out["step4_date"] = _iso_from_words(m.group(1))
    codes = superseded_codes(text)
    if codes:
        out["supersedes"] = codes
    if not out.get("number") and not out.get("status"):
        out["error"] = "판 정보를 읽지 못함(페이지 구조 변경 의심)"
    return out


def superseded_by_text(pages: dict[str, dict]) -> dict[str, str]:
    """현행 ICH 페이지들이 본문에서 대체를 밝힌 코드 → 그 페이지의 판 번호.
    ICH 가 옛 판 페이지에 Superseded 표시를 늦게 달거나 빠뜨려도(예: Q5C) 대체를 잡는다."""
    out: dict[str, str] = {}
    for page in pages.values():
        if not page or page.get("error") or page.get("superseded"):
            continue
        if not re.search(r"Step [45]", str(page.get("status") or "")):
            continue
        for code in page.get("supersedes") or []:
            out.setdefault(code.upper(), str(page.get("number") or ""))
    return out


def text_supersession(item: dict, entry: dict, by_text: dict[str, str]) -> list[str]:
    if entry.get("status") not in LIVE_STATUSES or item.get("doc_type") == "questions-and-answers":
        return []
    token = version_token(item).upper()
    if not token:
        return []
    for key in (token, _base(token)):
        newer = by_text.get(key)
        if newer and _base(newer) != _base(token):
            return [f"ICH {newer} 본문이 이 문서를 대체한다고 밝힘 — 현행으로 표시됨"]
        if newer and key == token and newer.upper() != token:
            return [f"ICH {newer} 본문이 이 판을 대체한다고 밝힘 — 현행으로 표시됨"]
    return []


def fetch_ich_page(url: str, *, timeout: int = 45) -> dict[str, Any]:
    import requests

    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - 리포트로 표면화
        return {"error": f"요청 실패: {exc.__class__.__name__}"}
    if resp.status_code != 200:
        return {"error": f"HTTP {resp.status_code}"}
    return parse_ich_page(resp.text)


def check_ich(item: dict, entry: dict, page: dict | None) -> list[str]:
    if not entry.get("page_url"):
        return ["공식 안내 페이지(page_url) 미지정"]
    if not page or page.get("error"):
        return [f"공식 안내 페이지 확인 실패: {(page or {}).get('error', '미수집')}"]
    status = entry.get("status")
    token, number = version_token(item), str(page.get("number") or "")
    problems: list[str] = []
    official_status = str(page.get("status") or "")
    if status == "draft" and re.search(r"Step [45]", official_status):
        problems.append(f"초안으로 표시했는데 공식 상태는 '{official_status}'")
    if status in LIVE_STATUSES and official_status.startswith("Withdrawn"):
        problems.append("공식 페이지가 폐지(Withdrawn)로 표시")
    # Q&A·부속 문서는 토픽 페이지를 함께 쓴다 — 판 번호·채택일은 본 가이드라인의 것이다.
    if item.get("doc_type") == "questions-and-answers":
        return problems
    if not token or not number or _base(token) != _base(number):
        return problems
    same_edition = token.upper() == number.upper()
    if status == "current":
        if not same_edition:
            problems.append(f"공식 현행판 {number} ≠ 카탈로그 {token}")
        if page.get("superseded"):
            problems.append("공식 페이지가 대체됨(Superseded)으로 표시")
        if same_edition and page.get("step4_date") and item.get("published_date") \
                and page["step4_date"] != item["published_date"]:
            problems.append(f"Step 4 채택일 {page['step4_date']} ≠ 카탈로그 {item['published_date']}")
    # basis = 대체를 밝힌 공식 문장(예: 새 가이드라인 본문). 기관 페이지 표시가 늦을 때 쓴다.
    if status == "superseded" and same_edition and not page.get("superseded") \
            and not entry.get("basis"):
        problems.append("대체됨으로 표시했는데 공식 페이지는 현행")
    return problems


# ── 공식 목록 대조(FDA·EU·PIC/S) ───────────────────────────────────────────
def fda_listing(rows: list[dict]) -> dict[str, dict]:
    """FDA 데이터셋 전체 행(선별 없이) → id 별 {발행일·최종/초안·주소}."""
    fda = importlib.import_module("library_collect_fda_guidance")
    out: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        url, title = fda._link(row)
        if not url.startswith(fda.SITE_BASE + fda.GUIDANCE_PATH) or not title:
            continue
        entry = {"official_url": url, "doc_type": fda._doc_type(row)}
        published = fda._iso_date(row.get("field_issue_datetime") or "")
        if published:
            entry["published_date"] = published
        out.setdefault(fda._item_id(fda._slug(url)), entry)
    return out


def _url_key(url: str) -> str:
    return re.sub(r"^https?://", "", str(url or "")).rstrip("/").lower()


def check_listed(item: dict, entry: dict, listing: dict[str, dict], *, compare_doc_type: bool,
                 compare_url: bool = False) -> list[str]:
    """같은 id 의 공식 목록 값과 대조. id 가 주소에서 나오는 출처(FDA 슬러그·EU 문서 주소)는
    주소 비교가 무의미하다(같은 문서의 표기 차이만 잡는다) — 코드로 id 를 만드는 PIC/S 만 비교."""
    if entry.get("status") not in LIVE_STATUSES:
        return []
    official = listing.get(item["id"])
    if official is None:
        return ["공식 목록에서 빠짐(폐지·이동 가능)"]
    problems = []
    mine, theirs = item.get("published_date"), official.get("published_date")
    if mine and theirs and mine != theirs:
        problems.append(f"공식 발행일 {theirs} ≠ 카탈로그 {mine}")
    if compare_url and official.get("official_url") and item.get("official_url") \
            and _url_key(official["official_url"]) != _url_key(item["official_url"]):
        problems.append("공식 주소가 바뀜")
    # 최종/초안 구분만 본다("Final revised guidance" 같은 표기 차이는 같은 최종본이다).
    if compare_doc_type and official.get("doc_type") and item.get("doc_type") \
            and ("draft" in official["doc_type"].lower()) != ("draft" in item["doc_type"].lower()):
        problems.append(f"공식 구분 {official['doc_type']} ≠ 카탈로그 {item['doc_type']}")
    return problems


# ── 링크 상태 ──────────────────────────────────────────────────────────────
def health_is_fresh(health: dict, run_date: date) -> bool:
    try:
        checked = datetime.fromisoformat(str(health.get("checked_at"))).date()
    except ValueError:
        return False
    return 0 <= (run_date - checked).days <= HEALTH_MAX_AGE_DAYS


def links_ok(item: dict, health: dict, *, listing_confirmed: bool) -> list[str]:
    """공식 목록·안내 페이지로 이번 주 현행이 확인된 항목은 일시 오류(needs_review)·봇 차단
    (blocked)으로 확인을 미루지 않는다 — 기관 사이트의 429·5xx 는 링크가 죽었다는 증거가 아니다.
    죽은 링크(broken)는 언제나 막는다. 목록 대조가 없는 항목(식약처·대체된 판)은 ok 만 인정한다."""
    urls = health.get("urls") or {}
    accepted = {"ok", "blocked", "needs_review"} if listing_confirmed else {"ok"}
    problems = []
    for field in ("official_url", "pdf_url"):
        url = item.get(field)
        if not url:
            continue
        state = (urls.get(url) or {}).get("status")
        if state is None:
            problems.append(f"{field} 링크 점검 기록 없음")
        elif state not in accepted:
            problems.append(f"{field} 링크 상태 {state}")
    return problems


def missing_links(catalogs: dict[str, list[dict]], health: dict) -> list[str]:
    """링크 점검 기록이 없는 주소 — 지난 점검 뒤에 새로 들어온 항목."""
    known = health.get("urls") or {}
    return sorted({item[field] for items in catalogs.values() for item in items
                   for field in ("official_url", "pdf_url") if item.get(field)} - set(known))


def probe_links(urls: list[str], *, budget: float = NEW_LINK_BUDGET_SECONDS,
                monotonic: Callable[[], float] = time.monotonic) -> dict[str, dict]:
    """주간 링크 점검과 같은 판정으로 새 링크를 확인한다. 시간 상한을 넘긴 링크는 결과에 넣지 않는다."""
    import requests

    import library_linkcheck as linkcheck
    out: dict[str, dict] = {}
    deadline = monotonic() + budget
    with requests.Session() as session:
        session.headers.update({"User-Agent": linkcheck.DEFAULT_USER_AGENT, "Accept": "*/*"})
        for url in urls:
            if monotonic() >= deadline:
                print(f"새 링크 확인 시간 상한 {budget:.0f}초 — {len(urls) - len(out)}건은 확인하지 못함")
                break
            probe = linkcheck.probe_url(url, session=session, delay=1.0, timeout=20.0)
            out[url] = {"status": probe.status, "http_status": probe.http_status}
    return out


# ── 같은 제목의 현행 항목(새 판 등록 후 대체 미표시) ──────────────────────
def duplicate_current_titles(items: list[dict], meta: dict[str, dict], source: str) -> list[list[str]]:
    groups: dict[str, list[str]] = {}
    for item in items:
        if meta.get(meta_key(source, item["id"]), {}).get("status") != "current":
            continue
        # 같은 제목이라도 문서 구분이 다르면 별개 문서다(예: 식약처 공무원지침서·민원인안내서).
        key = _norm_title(item) + "|" + str(item.get("doc_type") or "")
        if key != "|" and not key.startswith("|"):
            groups.setdefault(key, []).append(item["id"])
    return [ids for ids in groups.values() if len(ids) > 1]


# ── 실행 ───────────────────────────────────────────────────────────────────
Fetchers = dict[str, Callable[..., Any]]


def default_fetchers(run_date: date) -> Fetchers:
    def fda_rows() -> list[dict]:
        fda = importlib.import_module("library_collect_fda_guidance")
        return fda.http_get_json(fda.DATASET_URL, timeout=fda.HTTP_TIMEOUT_SECONDS,
                                 retries=fda.HTTP_RETRIES)

    def collector(source: str) -> Callable[[], dict[str, dict]]:
        def run() -> dict[str, dict]:
            module = importlib.import_module(f"library_collect_{source}")
            items, error = module.collect_library_items(run_date)
            if error:
                raise RuntimeError(error)
            return {it["id"]: it for it in items}
        return run

    def ich_pages(urls: list[str]) -> dict[str, dict]:
        out = {}
        for url in urls:
            out[url] = fetch_ich_page(url)
            time.sleep(0.5)
        return out

    return {"fda_rows": fda_rows, "eu_gmp": collector("eu_gmp"),
            "pics": collector("pics"), "ich_pages": ich_pages, "probe_links": probe_links}


def run(*, run_date: date, catalogs: dict[str, list[dict]], meta: dict[str, dict],
        health: dict, fetchers: Fetchers) -> dict[str, Any]:
    register_new(catalogs, meta, run_date)
    source_errors: dict[str, str | None] = {src: None for src in GUIDELINE_SOURCES}
    listings: dict[str, dict[str, dict]] = {}
    for source, loader in (("fda_guidance", lambda: fda_listing(fetchers["fda_rows"]())),
                           ("eu_gmp", fetchers["eu_gmp"]), ("pics", fetchers["pics"])):
        try:
            listings[source] = loader()
        except Exception as exc:  # noqa: BLE001 - 소스 단위 격리
            source_errors[source] = f"공식 목록 수집 실패: {exc}"
    page_urls = sorted({meta.get(meta_key("ich", it["id"]), {}).get("page_url")
                        for it in catalogs["ich"]} - {None, ""})
    try:
        pages = fetchers["ich_pages"](page_urls)
    except Exception as exc:  # noqa: BLE001
        pages, source_errors["ich"] = {}, f"공식 안내 페이지 수집 실패: {exc}"
    fresh = health_is_fresh(health, run_date)
    new_links = missing_links(catalogs, health) if fresh else []
    if new_links and "probe_links" in fetchers:
        try:
            probed = fetchers["probe_links"](new_links)
        except Exception as exc:  # noqa: BLE001 - 확인 못 한 링크는 '기록 없음' 으로 그대로 알린다
            print(f"새 링크 확인 실패: {exc}")
            probed = {}
        health = {**health, "urls": {**(health.get("urls") or {}), **probed}}
    by_text = superseded_by_text(pages)

    findings: list[dict[str, str]] = []
    confirmed = 0
    for source, items in catalogs.items():
        for item in items:
            key = meta_key(source, item["id"])
            entry = meta[key]
            if source == "ich":
                problems = check_ich(item, entry, pages.get(entry.get("page_url", "")))
                problems += text_supersession(item, entry, by_text)
            elif source in listings:
                problems = check_listed(item, entry, listings[source],
                                        compare_doc_type=source == "fda_guidance",
                                        compare_url=source == "pics")
            elif source_errors.get(source):
                problems = [source_errors[source]]
            else:
                problems = []
            listing_checked = source in listings or source == "ich"
            if not fresh:
                problems.append("링크 점검 기록이 오래됨")
            else:
                live = entry.get("status") in LIVE_STATUSES
                problems += links_ok(item, health,
                                     listing_confirmed=listing_checked and live and not problems)
            if problems:
                findings.append({"source": source, "id": item["id"],
                                 "title": item.get("title_ko") or item.get("title_en") or "",
                                 "problems": "; ".join(problems)})
            else:
                entry["checked"] = run_date.isoformat()
                confirmed += 1
        for ids in duplicate_current_titles(items, meta, source):
            findings.append({"source": source, "id": ", ".join(ids), "title": "",
                             "problems": "같은 제목의 현행 항목이 여러 건 — 대체 관계 확인 필요"})
    return {"schema": REPORT_SCHEMA, "run_date": run_date.isoformat(),
            "source_errors": source_errors, "findings": findings,
            **clause_impact_section(findings, meta)}


def clause_impact_section(findings: list[dict[str, str]], meta: dict[str, dict]) -> dict[str, Any]:
    """받치는 자료실 항목이 새 판·대체로 걸린 **조항 문서**를 이름으로 적는다(이슈 본문용).
    조항 원문은 정적 데이터라 자료실만 고쳐서는 조항 페이지가 낡은 판으로 남는다."""
    try:
        import clause_revision_watch as crw
        flagged = {meta_key(f["source"], f["id"]): f["problems"] for f in findings}
        impacts = crw.library_impacts(crw.load_registry(), crw.load_clause_docs(), meta, flagged,
                                      crw.translation_overlay())
    except Exception as exc:  # noqa: BLE001 - 점검 본 흐름을 막지 않되 침묵하지 않는다
        return {"clause_impacts": [], "clause_impact_error": f"{exc.__class__.__name__}: {exc}"}
    return {"clause_impacts": impacts, "clause_impact_lines": crw.format_library_impacts(impacts)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--register-new", action="store_true",
                        help="네트워크 없이 메타 없는 항목에 상태만 매긴다")
    parser.add_argument("--run-date", default="")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    run_date = date.fromisoformat(args.run_date) if args.run_date else date.today()
    meta_doc = load_json(META_FILE)
    catalogs = load_catalogs()
    if args.register_new:
        added = register_new(catalogs, meta_doc["items"], run_date)
        meta_doc["items"] = dict(sorted(meta_doc["items"].items()))
        write_json(META_FILE, meta_doc)
        print(f"registered {len(added)}")
        return 0
    report = run(run_date=run_date, catalogs=catalogs, meta=meta_doc["items"],
                 health=load_json(HEALTH_FILE), fetchers=default_fetchers(run_date))
    meta_doc["items"] = dict(sorted(meta_doc["items"].items()))
    write_json(META_FILE, meta_doc)
    write_json(REPORT_FILE, report)
    print(f"findings {len(report['findings'])}")
    for f in report["findings"]:
        print(f"  [{f['source']}] {f['id']} {f['title'][:40]} — {f['problems']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
