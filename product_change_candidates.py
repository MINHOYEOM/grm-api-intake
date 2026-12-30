#!/usr/bin/env python3
"""품목을 바꿔야 할 수 있는 규제 글을 매일 수집 자료에서 골라 '확인 필요' 목록으로 낸다.

두 갈래를 고른다.
  ingredient    원료·첨가제의 금지·삭제·한도·시험 변경, 약전·규격집·기준 개정
  reevaluation  의약품 재평가·동등성 재평가의 실시·변경·결과 공고(제출 기한이 붙는 것)

자료: raw_signals(이미 받은 글, 읽기만) + `--notice-rss` 면 식약처 공고 게시판(ntc0004) 목록 1회.
공고 게시판은 ENABLE_MFDS_NOTICE_BOARDS 가 꺼져 있으면 raw_signals 에 없으므로 목록만 따로 읽는다(저장하지 않는다).

★여기서 고른 것은 회원 화면으로 가지 않는다. 회원 시그널은 사람이 원문을 읽고 적은 두 파일
  (web/data/mfds_member_signal_ingredients.json · mfds_reevaluation_notices.json)만 읽는다.
  이 도구는 두 파일도, DB 도 쓰지 않는다.
★사람이 본 글은 product_change_reviews.json 에 결정과 함께 적는다. 거기 있는 문서는 다시 내지 않는다.
★날짜는 글에 적힌 그대로 옮긴 참고 값이다. 기한으로 쓰려면 원문을 확인한다.

종료: 0 = 정상(새 후보 유무는 보고서의 n_new) · 2 = 읽기 실패(목록을 빈 것으로 읽지 않는다).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
REVIEWS = ROOT / "product_change_reviews.json"
STATUSES = ("live", "ready", "hold", "dismissed")
LOOKBACK_DAYS = 14
PAGE = 500

# 글 종류. 회수·처분·실사·경고서한은 다른 회원 시그널이 맡는다.
KINDS: dict[str, tuple[str, ...]] = {
    "Federal Register": ("Rule", "Proposed Rule", "Notice"),
    "MFDS": ("notice-final", "regulation-final", "legislative-notice", "guidance-industry", "safety-letter",
             "public-notice", "announcement"),
    "EMA": ("scientific-guidelines", "regulatory-guidelines", "EMA Guideline", "news", "EMA News"),
    "WHO": ("who-news",),
    "ECA Academy": ("GMP News",),
    "ISPE": ("GMP News",),
}
FINAL_KINDS = ("notice-final", "regulation-final")
# 초록까지 보는 원천. 나머지는 본문에 메뉴·행사 안내가 섞이거나 문서가 길어 제목만 본다.
ABSTRACT_SOURCES = ("Federal Register",)

_I = re.I
INGREDIENTS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("colour", "색소", re.compile(r"\b(?:FD&C|D&C)\s+(?:Red|Yellow|Blue|Green|Orange|Violet)\b|\bcolou?r additives?\b"
                                r"|타르\s?색소|착색제", _I)),
    ("glycol", "DEG·EG 시험 대상", re.compile(r"\b(?:di)?ethylene glycol\b|\bpropylene glycol\b|\bglycerin\b|\bglycerol\b"
                                         r"|에틸렌글리콜|프로필렌글리콜|글리세린", _I)),
    ("nitrosamine", "니트로사민", re.compile(r"\bnitrosamines?\b|\bNDSRIs?\b|니트로사민", _I)),
    ("talc", "탤크·석면", re.compile(r"\btalc\b|\basbestos\b|탤크|탈크|석면", _I)),
    ("benzene", "벤젠·카보머", re.compile(r"\bbenzene\b|\bcarbomers?\b|벤젠|카보머|카르보머", _I)),
    ("titanium", "산화티탄", re.compile(r"\btitanium dioxide\b|산화티탄|산화티타늄|이산화티타늄", _I)),
    ("solvent", "잔류용매", re.compile(r"\bresidual solvents?\b|\bQ3C\b|잔류\s?용매", _I)),
    ("element", "금속불순물", re.compile(r"\belemental impurit|\bQ3D\b|금속\s?불순물", _I)),
    ("leachable", "침출물", re.compile(r"\b(?:extractables?|leachables?)\b|\bQ3E\b|침출물", _I)),
    ("pah", "벤조피렌", re.compile(r"\bbenzo\(?a\)?pyrene\b|\bPAHs\b|벤조피렌", _I)),
    ("excipient", "첨가제", re.compile(r"\b(?:inactive ingredients?|excipients?)\b|첨가제|부형제|(?<!비)보존제|파라벤", _I)),
    ("otc", "OTC 모노그래프 성분", re.compile(r"\bOTC monographs?\b|\bover-the-counter monographs?\b"
                                      r"|\badministrative orders?\b.{0,120}\bnonprescription\b|\bsunscreen active", _I)),
    ("pharmacopoeia", "약전·규격", re.compile(r"\bmonographs?\b.{0,60}\b(?:USP|Ph\.? ?Eur|pharmacop)"
                                          r"|\b(?:USP|Ph\.? ?Eur\.?|pharmacop\w+)\b.{0,60}\bmonographs?\b"
                                          r"|약전(?!외한약.{0,20}작성)|규격집|표준제조기준|의약품.{0,12}제제 기준 및 시험방법"
                                          r"|생물학적제제 기준 및 시험방법", _I)),
)
# 무엇이 바뀐다는 말. 원료 낱말만 있는 소개 글·행사 안내를 거른다.
ACTION = re.compile(
    r"\b(?:revok\w+|repeal\w*|delist\w*|remov\w+|omi(?:t\w*|ssion)|prohibit\w*|ban(?:ned|s)?|withdraw\w*|no longer"
    r"|effective date|implementation|transition|limits?|acceptable intakes?|requirements?|revis\w+|amend\w*"
    r"|updat\w+|polic(?:y|ies)|testing|replac\w+|reformulat\w+|compliance date|PDEs?|step (?:2b|4|5)|availability|acceptance criteria)\b"
    r"|개정|제정|삭제|금지|제한|변경|시행|강화|한도|평가", _I)
# 청원 접수·서류작업 공고·연수·의견 모음은 아직 아무것도 바꾸지 않는다.
NOT_YET = re.compile(r"\bfiling of (?:a |an )?(?:food|colou?r) additive petition|\bagency information collection"
                     r"|\bpublic (?:meeting|workshop)\b|\bwebinar\b|\bworkshop\b|\bwarning letters?\b"
                     r"|\bcomments received\b|\bprospectus\b|\bstimuli article\b"
                     r"|\bformal meetings\b|\buser fees?\b|\bformat and content\b|\brequest for information\b"
                     r"|작성\s?지침|공무원\s?지침서|검토서|교육|설명회|\bchange of address\b", _I)
# 다른 분야. 같은 글에 의약품 말이 있으면 살린다.
OTHER_FIELD = re.compile(r"\bmedical devices?\b|\btobacco\b|\bcosmetics?\b|\bfoods?\b|\bfeed\b|\banimal\b|\bsausages?\b"
                         r"|\boranges\b|\binfant formula\b|\bdietary\b|\bveterinary\b"
                         r"|의료기기|화장품|식품|의약외품|위생용품|축산", _I)
DRUG = re.compile(r"\b(?:drugs?|medicines?|medicinal|pharmaceuticals?|pharmacop\w+|APIs?)\b"
                  r"|의약품(?!안전처)|약전|제제|원료약", _I)
_COSMETIC_ACT = re.compile(r"Federal Food, Drug, and Cosmetic Act|Food and Drug Administration|FD&C Act"
                           r"|식품의약품안전처|식품ㆍ의약품|식품·의약품", _I)
REEVAL = re.compile(r"재평가")
REEVAL_ACT = re.compile(r"공고|공시|실시|변경|결과|대상")
_DATE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}"
    r"|\b\d{4}-\d{2}-\d{2}\b|20\d{2}\s?[.년]\s?\d{1,2}\s?[.월]\s?\d{1,2}\s?[.일]?", _I)


def lead(source: str, raw: dict[str, Any]) -> str:
    """제목과 함께 볼 글. 연방관보는 초록에만 원료 이름이 있는 규칙이 있다(2026-15920, 제목은 회사 이름뿐)."""
    return str(raw.get("abstract") or "") if source in ABSTRACT_SOURCES else ""


def judge(source: str, kind: str, title: str, text: str = "") -> dict[str, Any] | None:
    """후보면 {branch, topics, matched, dates}, 아니면 None. 확정이 아니라 사람이 읽을 까닭만 적는다."""
    if kind not in KINDS.get(source, ()) or not (title or "").strip():
        return None
    if source == "MFDS" and REEVAL.search(title) and REEVAL_ACT.search(title):
        if OTHER_FIELD.search(_COSMETIC_ACT.sub(" ", title)) and not DRUG.search(title):
            return None
        return {"branch": "reevaluation", "topics": ["재평가 변경 공고" if "변경" in title else "재평가 공고"],
                "matched": ["재평가"], "dates": _dates(title)}
    both = f"{title}\n{text}"
    if NOT_YET.search(title):
        return None
    topics, words = [], []
    for _key, label, rx in INGREDIENTS:
        found = list(dict.fromkeys(m.group(0)[:60] for m in rx.finditer(both)))
        if found:
            topics.append(label)
            words += found[:3]
    # 고시·법령 확정본은 제목에 '개정'이 없어도(법령정보센터 본문 이름 그대로) 바뀐 글이다.
    if not topics or not (kind in FINAL_KINDS or ACTION.search(both)):
        return None
    plain = _COSMETIC_ACT.sub(" ", both)
    if OTHER_FIELD.search(plain) and not DRUG.search(plain):
        return None
    return {"branch": "ingredient", "topics": topics, "matched": words, "dates": _dates(both)}


def _dates(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0).strip() for m in _DATE.finditer(text)))[:6]


def load_reviews(path: Path = REVIEWS) -> dict[str, Any]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    ids: set[str] = set()
    for it in doc["items"]:
        if it["id"] in ids:
            raise ValueError(f"겹친 id: {it['id']}")
        ids.add(it["id"])
        if it["status"] not in STATUSES:
            raise ValueError(f"{it['id']}: 모르는 상태 {it['status']}")
        if it["status"] in ("live", "ready") and not any(r.get("read") for r in it["refs"]):
            raise ValueError(f"{it['id']}: 원문을 읽은 근거 없이 {it['status']} 로 둘 수 없다")
        if it.get("due") and not it.get("due_source"):
            raise ValueError(f"{it['id']}: 기한에는 근거 문서가 있어야 한다")
    return doc


def reviewed_docs(doc: dict[str, Any]) -> set[str]:
    return {d for it in doc["items"] for d in it.get("docs", [])}


def known_notices() -> set[str]:
    """이미 정본에 있는 재평가 공고(ntc0004-<seq>)."""
    import mfds_reeval
    return {f"ntc0004-{n['seq']}" for n in mfds_reeval.load()["notices"]}


def pick(rows: Iterable[dict[str, Any]], skip: set[str]) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        doc = str(r.get("document_id") or "")
        if not doc or doc in skip or doc in out:
            continue
        raw = r.get("raw_json")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                raw = {}
        src, kind, title = r.get("source") or "", r.get("source_kind") or "", r.get("title") or ""
        hit = judge(src, kind, title, lead(src, raw if isinstance(raw, dict) else {}))
        if hit:
            out[doc] = {"document_id": doc, "source": src, "kind": kind, "published": r.get("published_date") or "",
                        "title": title, "url": r.get("official_url") or r.get("source_url") or "", **hit}
    return sorted(out.values(), key=lambda x: (x["branch"] != "reevaluation", x["published"], x["document_id"]))


def fetch_signals(base: str, key: str, since: str, *, http: Any = None) -> list[dict[str, Any]]:
    """raw_signals 를 GET 으로만 읽는다. 원천마다 따로, 정해진 종류만."""
    if http is None:
        import requests as http  # type: ignore[no-redef]
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    rows: list[dict[str, Any]] = []
    for source, kinds in KINDS.items():
        # 긴 첨부 전문을 받지 않는다. 초록은 초록이 있는 원천에서만.
        cols = "document_id,source,source_kind,published_date,title,official_url,source_url"
        if source in ABSTRACT_SOURCES:
            cols += ",raw_json"
        offset = 0
        while True:
            resp = http.get(f"{base.rstrip('/')}/rest/v1/raw_signals", headers=headers, timeout=30, params={
                "select": cols, "source": f"eq.{source}",
                "source_kind": "in.(" + ",".join(f'"{k}"' for k in kinds) + ")",
                "published_date": f"gte.{since}", "order": "document_id.asc",
                "limit": str(PAGE), "offset": str(offset)})
            resp.raise_for_status()
            page = resp.json()
            if not isinstance(page, list):
                raise ValueError("raw_signals 응답이 목록이 아니다")
            rows += page
            if len(page) < PAGE:
                break
            offset += PAGE
    return rows


def fetch_notices(start: dt.date, end: dt.date) -> list[dict[str, Any]]:
    """식약처 공고 게시판 목록 한 번. 저장하지 않는다."""
    import collect_mfds as cm
    items = cm._collect_rss_feed(cm.TYPE_PUBLIC_NOTICE, "ntc0004", start, end)
    return [{"document_id": i.document_id, "source": "MFDS", "source_kind": cm.TYPE_PUBLIC_NOTICE,
             "published_date": i.date_iso, "title": i.headline, "official_url": i.official_url} for i in items]


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "/").replace("@", "@\u200b").strip()


def markdown(items: list[dict[str, Any]], since: str) -> str:
    """이슈·요약에 쓰는 글. 글마다 문서 번호를 적어, 다음 실행이 이미 알린 글을 알아본다."""
    lines = [f"{since} 뒤에 올라온 글 가운데 원문 확인이 필요한 것 {len(items)}건입니다. 회원 화면에는 나가지 않았습니다.", "",
             "| 문서 | 날짜 | 갈래 | 제목 |", "|---|---|---|---|"]
    for i in items:
        title = _cell(i["title"])
        link = f"[{title}]({i['url']})" if str(i["url"]).startswith("https://") else title
        lines.append(f"| `{i['document_id']}` | {i['published']} | {', '.join(i['topics'])} | {link} |")
    lines += ["", "원문을 읽은 뒤 `product_change_reviews.json` 에 결정을 적으면 다시 나오지 않습니다."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=LOOKBACK_DAYS)
    ap.add_argument("--notice-rss", action="store_true", help="식약처 공고 게시판 목록도 한 번 읽는다")
    ap.add_argument("--told", help="이미 알린 글(이슈 본문·댓글)을 담은 파일. 여기 문서 번호가 있으면 새 것으로 세지 않는다")
    ap.add_argument("--out", default="product_change_candidates.json")
    ap.add_argument("--markdown", default="")
    a = ap.parse_args(argv)
    if not 1 <= a.days <= 400:
        ap.error("--days 는 1~400")
    base, key = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not base or not key:
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 가 없다", file=sys.stderr)
        return 2
    today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).date()
    since = today - dt.timedelta(days=a.days)
    skip = reviewed_docs(load_reviews()) | known_notices()
    try:
        rows = fetch_signals(base, key, since.isoformat())
        if a.notice_rss:
            rows += fetch_notices(since, today)
    except Exception as e:  # noqa: BLE001 — 읽기 실패를 '후보 없음'으로 보이지 않게 한다. 주소·키는 찍지 않는다.
        print(f"읽기 실패: {type(e).__name__}", file=sys.stderr)
        return 2
    found = pick(rows, skip)
    told = Path(a.told).read_text(encoding="utf-8") if a.told else ""
    new = [i for i in found if f"`{i['document_id']}`" not in told]
    Path(a.out).write_text(json.dumps({"since": since.isoformat(), "n_read": len(rows), "n_found": len(found),
                                       "n_new": len(new), "items": new}, ensure_ascii=False, indent=1) + "\n",
                           encoding="utf-8")
    if a.markdown:
        Path(a.markdown).write_text(markdown(new, since.isoformat()), encoding="utf-8")
    print(f"읽은 글 {len(rows)} · 확인 필요 {len(found)} · 새로 알릴 것 {len(new)}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
