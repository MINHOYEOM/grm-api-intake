"""원료·첨가제·재평가 이야기가 있는 글인지 제목(연방관보는 초록까지)으로 가른다. product_change_rules 가 쓴다.

여기 걸렸지만 규칙이 제품까지 잇지 못한 글(약전 개정, 불순물 한도 등)은 회원에게 나가지 않고 이슈에 모인다.
product_change_reviews.json 은 원문을 읽고 확인을 끝낸 글이다. 이슈에 다시 올리지 않고, 규칙이 바뀔 때 시험 자료로 쓴다.
raw_signals 는 읽기만 한다.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
REVIEWS = ROOT / "product_change_reviews.json"
STATUSES = ("live", "table", "ready", "hold", "dismissed")
PAGE = 500
WAITS = (3, 10)          # 읽기 요청을 다시 하기 전에 쉬는 초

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
# 초록까지 보는 원천(2026-15920 은 제목이 회사 이름뿐이고 초록에만 원료가 있다). 나머지는 본문에 메뉴·행사 안내가 섞이거나 문서가 길어 제목만 본다.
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


def judge(source: str, kind: str, title: str, text: str = "") -> dict[str, Any] | None:
    """걸리면 {branch, topics, matched, dates}, 아니면 None."""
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
        if it["status"] in ("live", "table", "ready") and not any(r.get("read") for r in it["refs"]):
            raise ValueError(f"{it['id']}: 원문을 읽은 근거 없이 {it['status']} 로 둘 수 없다")
        if it.get("due") and not it.get("due_source"):
            raise ValueError(f"{it['id']}: 기한에는 근거 문서가 있어야 한다")
        if link := it.get("link"):
            seqs = [t["seq"] for t in link["targets"]]          # link.rows = 규칙이 읽은 결과에 더할 줄의 이름. 없으면 확인한 품목이 전부다
            if bool(link.get("notice")) == bool(link.get("title")):
                raise ValueError(f"{it['id']}: 고시번호와 제목 가운데 하나로 글을 확인한다")
            if link["doc"] not in it["docs"] or it["status"] != "ready" or not link["quotes"] or not all(q["at"] and q["text"] for q in link["quotes"]) or not seqs or len(set(seqs)) != len(seqs) \
                    or not all(re.fullmatch(r"\d{9}", t["seq"]) and t["name"] and t["ingredient"] and t["notes"] for t in link["targets"]):
                raise ValueError(f"{it['id']}: 품목을 이으려면 읽은 글, 원문 문장, 겹치지 않는 품목기준코드와 까닭이 있어야 한다")
    return doc


def reviewed_docs(doc: dict[str, Any]) -> set[str]:
    return {d for it in doc["items"] for d in it.get("docs", [])}


def confirmed_links(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{글: 확인한 문장과 품목}. product_change_auto 가 이 품목만 잇는다."""
    return {it["link"]["doc"]: it["link"] for it in doc["items"] if it.get("link")}


def reviewed_notices(doc: dict[str, Any]) -> set[str]:
    """고시번호로 적은 것('대한민국약전 제2026-44호'). 같은 고시의 다른 게시판 글도 다시 올리지 않는다."""
    return {n for it in doc["items"] for n in it.get("notices", [])}


def known_notices() -> set[str]:
    """이미 정본에 있는 재평가 공고(ntc0004-<seq>)."""
    import mfds_reeval
    return {f"ntc0004-{n['seq']}" for n in mfds_reeval.load()["notices"]}


def again(get: Callable[[], Any]) -> Any:
    """읽기 요청 한 번. 시간 초과·연결 끊김·5xx 만 두 번까지 다시 한다. 4xx 는 바로 돌려준다. 쓰기에는 쓰지 않는다."""
    import requests
    for wait in (*WAITS, None):
        try:
            resp = get()
        except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError):
            if wait is None:
                raise
        else:
            if wait is None or resp.status_code < 500:
                return resp
        time.sleep(wait)


def fetch_signals(base: str, key: str, since: str, *, http: Any = None) -> list[dict[str, Any]]:
    """raw_signals 를 GET 으로만 읽는다. 원천마다 따로, 정해진 종류만."""
    if http is None:
        import requests as http  # type: ignore[no-redef]
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    rows: list[dict[str, Any]] = []
    for source, kinds in KINDS.items():
        # 긴 첨부 전문을 받지 않는다.
        cols = "document_id,source,source_kind,published_date,title,official_url,source_url"
        offset = 0
        while True:
            resp = again(lambda: http.get(f"{base.rstrip('/')}/rest/v1/raw_signals", headers=headers, timeout=30, params={
                "select": cols, "source": f"eq.{source}",
                "source_kind": "in.(" + ",".join(f'"{k}"' for k in kinds) + ")",
                "published_date": f"gte.{since}", "order": "document_id.asc",
                "limit": str(PAGE), "offset": str(offset)}))
            resp.raise_for_status()
            page = resp.json()
            if not isinstance(page, list):
                raise ValueError("raw_signals 응답이 목록이 아니다")
            rows += page
            if len(page) < PAGE:
                break
            offset += PAGE
    return rows
