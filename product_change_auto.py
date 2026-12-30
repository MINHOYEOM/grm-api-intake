#!/usr/bin/env python3
"""새 규제 글을 날마다 읽어 해당 제품에 잇고, 조건을 모두 지킨 것만 회원 시그널 표에 넣는다(사람 손·LLM 없음).

흐름: 원천 읽기 → product_change_rules.judge → auto 는 표(237 mfds_member_signal_auto_load) → 회원 화면·알림 메일이 같은 표를 읽는다.
                                               hold 는 이슈 하나. 새 글은 댓글(--markdown), 본문(--issue)은 지금 남은 글만. 회원에게 나가지 않는다.
      약전·약전외한약 고시는 늘 hold 다. 사람이 붙임을 읽고 표 kp_monograph_change(241)에 넣는다.

원천(각각 따로 성공·실패를 적는다)
  board    식약처 공고·고시·행정예고 게시판의 새 글 목록과, 규칙이 읽을 글의 본문·붙임
  fr       연방관보 API 의 FDA 글(제목·초록·시행일·21 CFR 번호)
  stored   raw_signals 에 이미 받은 글(식약처 지침·EMA·WHO·ECA·ISPE). 그날 수집이 그 원천을 오류 없이 읽었어야 성공이다
  renewal  의약품 품목 유효기간 정보(공공데이터포털 15111775)의 갱신신청기한. 활용신청 전이면 '신청 전'으로 적고 넘어간다

확인 밀림: 앞의 셋 가운데 하나라도 못 읽으면 화면의 확인 시각(product_change.last_ok)을 올리지 않는다. 0건으로 보이지 않는다.
  다음 실행은 그 원천이 마지막으로 성공한 날의 3일 전부터 다시 읽는다. 읽은 글은 못 읽은 원천과 상관없이 넣는다.

이슈에 이미 적은 게시판 글은 붙임을 날마다 다시 받지 않는다. --backfill 과, 규칙 파일이 바뀐 뒤 첫 --apply 실행은 다시 읽는다.
  날마다 도는 실행은 최근 글(--days)만 보므로, 그보다 오래된 글까지 새 규칙으로 보려면 --backfill 로 돌린다.

막는 것
  --apply 가 없으면 아무것도 쓰지 않는다.
  화면(web/member/member-company-data.js)이 auto 표시를 읽기 전에는 넣지 않는다(회수·처분 묶음에 잘못 보인다).
  한 번에 MAX_AUTO 건이 넘으면 원천 모양이 바뀐 것으로 보고 모두 이슈로 돌린다(--backfill 은 빼고).

출력에는 문서 번호와 수만 적는다. 종료: 0 정상 · 1 못 읽은 원천이 있다 · 2 설정·허가 자료·적재 실패.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
from collections import defaultdict
from html import unescape
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote

import product_change_candidates as pcc
import product_change_rules as rules
from grm_common import kr_egress_get
from product_change_rules import Doc, Result

ROOT = Path(__file__).resolve().parent
RULE_VERSION = "product-change/v1"
JOB = "product_change"
NEEDED = ("board", "fr", "stored")
LOOKBACK, OVERLAP, MAX_BACK = 14, 3, 60
MAX_AUTO = 10
ISSUE_MAX = 60000               # GitHub 이슈 본문은 65,536자까지
GIVE_UP_DAYS = 7                # 붙임을 이만큼 못 받으면 밀림을 풀고 이슈로 보낸다
CHUNK_TARGETS = 4000
SCREEN = ROOT / "web" / "member" / "member-company-data.js"
BOARDS = (("ntc0004", "public-notice", "m_76"), ("data0008", "notice-final", "m_207"), ("data0009", "legislative-notice", "m_209"))
BOARD_PAGES = 40
INTAKE_KEYS = ("mfds", "ema", "who", "eca", "ispe")
FR_API = "https://www.federalregister.gov/api/v1/documents.json"
FR_FIELDS = ("document_number", "title", "type", "abstract", "publication_date", "effective_on", "dates", "cfr_references", "html_url")
RENEWAL_API = "https://apis.data.go.kr/1471000/DrugPrdlstVldPrdInfoService01/getDrugPrdlstVldPrdInfoService01"
RENEWAL_PAGE = "https://www.data.go.kr/data/15111775/openapi.do"
RENEWAL_AHEAD = 400


class ReadFail(Exception):
    """까닭(짧은 말)만 담는다. 주소·키·서버 글은 담지 않는다."""


def today_kst() -> dt.date:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).date()


def why(e: Exception) -> str:
    return str(e) if isinstance(e, ReadFail) else type(e).__name__


# ── 원천 ────────────────────────────────────────────────────────────────────────────────────────────────
def board_list(board: str) -> list[tuple[str, str, str]]:
    """게시판 새 글 목록 [(제목, 주소, 날짜)]. 수집기의 분류 필터를 거치지 않은 원래 목록이다."""
    import collect_mfds as cm
    root = cm.http_get_xml(f"{cm.MFDS_RSS_BASE}?brdId={board}")
    nodes = cm._rss2_items_from_root(root)
    read = cm._rss2_fields if nodes else cm._atom_fields
    return [read(n)[:3] for n in nodes or cm._atom_entries_from_root(root)]


def list_rows(page_dir: str, page: bytes) -> list[tuple[str, str, str]]:
    """목록 화면 한 쪽 [(제목, 주소, 날짜)]."""
    out = []
    for seq, title, rest in re.findall(r'view\.do\?seq=(\d+)[^"]*"[^>]*>(.*?)</a>(.*?)(?=view\.do\?seq=|</body)', page.decode("utf-8", "replace"), re.S):
        day = re.search(r"20\d\d-\d\d-\d\d", rest)
        title = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", title))).strip()
        if day and title:
            out.append((title, f"https://www.mfds.go.kr/brd/{page_dir}/view.do?seq={seq}", day.group(0)))
    return out


def board_pages(page_dir: str, since: dt.date, get: Callable[[str], bytes]) -> list[tuple[str, str, str]]:
    """목록 화면을 since 까지 넘겨 읽는다. 새 글 목록(약 두 달치)이 닿지 않을 때(오래 밀림·옛 글 채우기)만 쓴다."""
    out: dict[str, tuple[str, str, str]] = {}
    for n in range(1, BOARD_PAGES + 1):
        page = get(f"https://www.mfds.go.kr/brd/{page_dir}/list.do?page={n}")
        new = []
        for row in list_rows(page_dir, page):
            if row[1] not in out:
                out[row[1]] = row
                new.append(row[2])
        if not new:
            raise ReadFail(f"{page_dir} 목록 {n}쪽이 비었다")
        if new[-1] < since.isoformat():      # 맨 위에 고정된 옛 글이 있어도 멈추지 않게 마지막 줄로 본다
            return list(out.values())
    raise ReadFail(f"{page_dir} 목록 {BOARD_PAGES}쪽 안에 {since} 까지 닿지 않는다")


def needs_text(title: str) -> bool:
    """본문·붙임까지 읽어야 판정되는 글(품목 목록·성분 고시)."""
    return bool(rules.REFERENCE_DRUG.search(title) or rules.DUR_RULE.search(title) or rules.DUR_INFO.search(title)
                or rules.ESSENTIAL.search(title) or rules.MEASURE.search(title) or rules.BIO_STANDARD.search(title) or rules.OTC_STANDARD.search(title)
                or rules.ABUSE.search(title)
                or rules.NOTICE_LIST.search(title) and "공고" in title)


def read_board_doc(doc: Doc, get: Callable[[str], bytes]) -> bool:
    """본문·붙임을 채운다. 받지 못한 것이 있으면 False(다음 실행이 다시 받는다)."""
    import mfds_attachment as ma
    try:
        html = get(doc.url).decode("utf-8", "replace")
        page, files = ma.parse_board_page(html, doc.url)
        raw = {**(ma.read_files(files, get) if files else {}), ma.PAGE_KEY: page}
    except ma.Blocked:
        raise ReadFail("식약처가 요청을 막음") from None
    except ma.FetchError:
        doc.complete = False
        return False
    if raw.pop("_blocked", False):
        raise ReadFail("식약처가 요청을 막음")
    status = str(raw.get(ma.STATUS_KEY) or "")
    doc.page, doc.text = page, ma.fulltext(raw)
    doc.complete = bool(page) and (not files or status == ma.STATUS_OK)
    return "fetch-fail" not in status


def board_search(page_dir: str, word: str, get: Callable[[str], bytes]) -> list[tuple[str, str, str]]:
    return list_rows(page_dir, get(f"https://www.mfds.go.kr/brd/{page_dir}/list.do?srchWord={quote(word)}&srchTp=0&page=1"))


def find_basis(doc: Doc, get: Callable[[str], bytes]) -> bool:
    """예고가 고치는 현행 규정을 고시 게시판에서 찾아 염 포함 문장을 확인하고 doc.basis 에 남긴다. 받지 못하면 False(다음 실행이 다시)."""
    rule = rules.amended_rule(doc)
    if not rule:
        return True
    import mfds_attachment as ma
    try:
        rows = [x for x in board_search("m_207", rule["name"], get) if x[2] == rule["date"]]
    except ma.Blocked:
        raise ReadFail("식약처가 요청을 막음") from None
    except ma.FetchError:
        return False
    hits = []
    for title, url, day in rows:
        base = Doc("data0008-" + url.rsplit("=", 1)[1], "MFDS", "notice-final", day, title, url)
        if not read_board_doc(base, get):
            return False
        if rules.is_basis(rule, base):
            hits.append(base)
    if len(hits) == 1:
        doc.basis = {"title": hits[0].title, "date": hits[0].date, "url": hits[0].url}
    return True


def find_draft(doc: Doc, get: Callable[[str], bytes]) -> list[Doc] | None:
    """고시문에 적힌 '행정예고(시작∼끝)'의 예고 글. 몇 주 전 글이라 오늘 목록에 없다. 받지 못하면 None(다음 실행이 다시)."""
    c = rules.consultation(doc)
    name = re.search(r"「([^」]+)」", doc.title)
    if not c or not name:
        return []
    import mfds_attachment as ma
    try:
        rows = [x for x in board_search("m_209", name.group(1), get) if x[2] == c["from"]]
    except ma.Blocked:
        raise ReadFail("식약처가 요청을 막음") from None
    except ma.FetchError:
        return None
    hits = []
    for title, url, day in rows:
        draft = Doc("data0009-" + url.rsplit("=", 1)[1], "MFDS", rules.DRAFT_KIND, day, title, url)
        if not read_board_doc(draft, get):
            return None
        if rules.consultation(draft) == c:
            hits.append(draft)
    return hits


def board_get() -> Callable[[str], bytes]:
    """식약처 화면·붙임 받기. 연결 끊김은 mfds_attachment.fetch 가 이미 다시 하므로 여기서는 5xx 만 다시 한다.
    한 주소가 끝내 5xx 면 서버가 내려간 것으로 보고, 그 뒤 주소는 기다리지 않는다."""
    import mfds_attachment as ma
    down = False

    def get(url: str) -> bytes:
        nonlocal down
        for wait in (*(() if down else pcc.WAITS), None):
            try:
                return ma.fetch(url)
            except ma.FetchError as e:
                if not str(e).startswith("http-5"):
                    raise
                if wait is None:
                    down = True
                    raise
            time.sleep(wait)
        raise AssertionError
    return get


def read_boards(since: dt.date, today: dt.date, skip: Callable[[Doc], bool], *, lister: Callable[[str], list] = board_list,
                get: Callable[[str], bytes] | None = None) -> tuple[list[Doc], list[str]]:
    """(글들, 다 읽지 못한 까닭들). 목록을 못 읽으면 ReadFail."""
    get = get or board_get()
    docs, late = [], []
    for board, kind, page_dir in BOARDS:
        rows = lister(board)
        days = [d for _t, _u, d in rows if d]
        if not days:
            raise ReadFail(f"{board} 목록이 비었다")
        if min(days) > since.isoformat():
            rows = board_pages(page_dir, since, get)
        for title, url, day in rows:
            seq = re.search(r"[?&]seq=(\d+)", url or "")
            if not seq or not since.isoformat() <= (day or "") <= today.isoformat():
                continue
            doc = Doc(f"{board}-{seq.group(1)}", "MFDS", kind, day, title, re.sub(r"^http:", "https:", url))
            if skip(doc):
                continue
            if needs_text(title) and not (read_board_doc(doc, get) and (not rules.DUR_RULE.search(title) or find_basis(doc, get))):
                if (today - dt.date.fromisoformat(day)).days <= GIVE_UP_DAYS:
                    late.append(f"{doc.id} 붙임을 받지 못했다")
                    continue
            if kind == "notice-final" and rules.MEASURE.search(title):       # 이 예고는 싣지 않으므로 표(Db.drafts)에 없다
                drafts = find_draft(doc, get)
                if drafts is None and (today - dt.date.fromisoformat(day)).days <= GIVE_UP_DAYS:
                    late.append(f"{doc.id} 의 예고를 받지 못했다")
                    continue
                docs += drafts or []
            docs.append(doc)
    return docs, late


def read_fr(since: dt.date, today: dt.date, *, http: Any = None) -> list[Doc]:
    if http is None:
        import requests as http  # type: ignore[no-redef]
    out, page = [], 1
    while True:
        r = pcc.again(lambda: http.get(FR_API, timeout=60, params={
            "conditions[agencies][]": "food-and-drug-administration", "conditions[publication_date][gte]": since.isoformat(),
            "conditions[publication_date][lte]": today.isoformat(), "per_page": "100", "page": str(page),
            "order": "oldest", "fields[]": list(FR_FIELDS)}))
        r.raise_for_status()
        body = r.json()
        if "count" not in body:
            raise ReadFail("연방관보 답의 모양이 다르다")
        rows = body.get("results") or []
        out += [fr_doc(x) for x in rows]
        if page >= int(body.get("total_pages") or 1):
            break
        page += 1
    if len(out) < int(body["count"]):
        raise ReadFail(f"연방관보 {body['count']}건 가운데 {len(out)}건만 받았다")
    return out


def fr_doc(x: dict[str, Any]) -> Doc:
    cfr = tuple((int(c["title"]), int(c["part"])) for c in x.get("cfr_references") or []
                if str(c.get("title")).isdigit() and str(c.get("part")).isdigit())
    return Doc(x["document_number"], "Federal Register", x["type"], x["publication_date"], x["title"], x["html_url"],
               abstract=x.get("abstract") or "", cfr=cfr, effective=x.get("effective_on") or "", dates=x.get("dates") or "")


def stored_docs(rows: Iterable[dict[str, Any]]) -> list[Doc]:
    """raw_signals 줄. 게시판 셋과 연방관보는 원천에서 바로 읽으므로 뺀다."""
    out = {}
    for r in rows:
        if r["source"] == "Federal Register" or str(r.get("document_id") or "").startswith(tuple(b[0] + "-" for b in BOARDS)):
            continue
        if r.get("document_id"):
            out[r["document_id"]] = Doc(r["document_id"], r["source"], r.get("source_kind") or "", r.get("published_date") or "",
                                        r.get("title") or "", r.get("official_url") or r.get("source_url") or "")
    return list(out.values())


def intake_read(rec: Any, today: dt.date) -> str:
    """오늘 수집이 stored 의 원천들을 오류 없이 읽었으면 '', 아니면 까닭."""
    from link_mfds_signal_products import intake_ok
    ok, reason = intake_ok(rec, INTAKE_KEYS)
    if not ok:
        return reason
    return "" if rec.get("run_date_kst") == today.isoformat() else f"오늘 수집이 아직 없다(마지막 {rec.get('run_date_kst')})"


# ── 갱신 기한 ───────────────────────────────────────────────────────────────────────────────────────────
class NotApplied(Exception):
    """활용신청이 안 된 인증키."""


def _ymd(v: Any) -> str:
    m = re.fullmatch(r"(\d{4})[-./]?(\d{2})[-./]?(\d{2})(?:[ T].*)?", str(v or "").strip())
    try:
        return dt.date(*map(int, m.groups())).isoformat() if m else ""
    except ValueError:
        return ""


def read_renewals(key: str, *, http: Any = None, sleep: Callable[[float], None] = time.sleep) -> dict[str, str]:
    """{품목기준코드: 갱신신청기한}. 업체 사업자등록번호 칸은 읽지 않는다. 덜 받으면 ReadFail."""
    if not key:
        raise NotApplied
    get = http.get if http is not None else kr_egress_get       # 공공데이터포털은 해외 실행기를 막아 국내 경유로 부른다
    out: dict[str, str] = {}
    got = total = 0
    page = 1
    while True:
        r = pcc.again(lambda: get(RENEWAL_API, params={"serviceKey": key, "type": "json", "numOfRows": 500, "pageNo": page}, timeout=60))
        if "SERVICE_KEY_IS_NOT_REGISTERED" in r.text[:600] or "SERVICE ACCESS DENIED" in r.text[:600].upper():
            raise NotApplied
        if r.status_code != 200:
            raise ReadFail(f"HTTP {r.status_code}")
        try:
            data = r.json()
        except ValueError:
            raise ReadFail("JSON 이 아니다") from None
        body = data.get("body") or (data.get("response") or {}).get("body") or {}
        items = body.get("items") or []
        items = items.get("item") if isinstance(items, dict) and "item" in items else items
        rows = [x.get("item", x) for x in (items if isinstance(items, list) else [items] if items else [])]
        total = int(body.get("totalCount") or 0)
        for x in rows:
            if "ITEM_SEQ" not in x or "VALID_TERM_DATE_CUTLINE" not in x:
                raise ReadFail("칸 이름이 명세와 다르다")
            day = _ymd(x["VALID_TERM_DATE_CUTLINE"])
            if day:
                out[str(x["ITEM_SEQ"]).strip()] = day
        got += len(rows)
        if not rows or got >= total:
            break
        page += 1
        sleep(0.3)
    if not total or got < total or not out:
        raise ReadFail(f"{total}건 가운데 {got}건만 받았다")
    return out


def renewal_signals(due: dict[str, str], permits: rules.Permits, today: dt.date) -> list[dict[str, Any]]:
    """기한 날짜마다 시그널 하나. 오늘부터 RENEWAL_AHEAD 일 안, 허가 자료에 정상으로 있는 품목만."""
    by: dict[str, list[str]] = defaultdict(list)
    last = (today + dt.timedelta(days=RENEWAL_AHEAD)).isoformat()
    for seq, day in due.items():
        if today.isoformat() <= day <= last and seq in permits.items and permits.items[seq].active:
            by[day].append(seq)
    return [envelope({"id": f"auto:renewal:{day}", "kind_code": "renewal", "kind": "품목허가 갱신", "kind_en": "Licence renewal",
                      "src": "식약처", "src_en": "MFDS", "title": f"의약품 품목 유효기간 정보, 갱신신청기한 {day}",
                      "title_en": f"Licence renewal application due {day}", "published": today.isoformat(), "url": RENEWAL_PAGE,
                      "stages": [{"key": "renewal", "due": day, "label": "갱신신청기한", "label_en": "Renewal application due"}],
                      "match_rule": {"rule": "renewal", "version": RULE_VERSION}, "source_name": "의약품 품목 유효기간 정보"},
                     [(s, ()) for s in sorted(seqs)]) for day, seqs in sorted(by.items())]


# ── 시그널 모양 ─────────────────────────────────────────────────────────────────────────────────────────
def fingerprint(seqs: Iterable[str]) -> str:
    """mfds_member_signal_fingerprint(SQL)·mfds_reeval.item_fingerprint 와 같은 규칙."""
    return hashlib.sha256("\n".join(sorted(seqs)).encode("utf-8")).hexdigest()[:16]


def envelope(signal: dict[str, Any], targets: list[tuple[str, Iterable[str]]]) -> dict[str, Any]:
    return {"signal": {**signal, "fingerprint": fingerprint(s for s, _v in targets)},
            "targets": [{"s": s, **({"v": list(v)} if v else {})} for s, v in targets]}


_ORG = {"MFDS": ("식약처", "MFDS"), "EMA": ("EMA", "EMA"), "Federal Register": ("FDA", "FDA")}


def ref_of(doc: Doc) -> dict[str, Any]:
    return {"org": _ORG[doc.source][0], "org_en": _ORG[doc.source][1], "text": re.sub(r"\s+", " ", doc.title).strip(), "date": doc.date, "url": doc.url}


def pair_drafts(finals: Iterable[Doc], drafts: Iterable[tuple[dict[str, str], dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """{고시 번호: 그 예고의 refs 줄}. 규정 이름, 예고한 날, 의견 마감일이 고시문에 적힌 것과 모두 같고 서로 하나뿐일 때만."""
    by: dict[tuple, dict[str, dict[str, Any]]] = defaultdict(dict)
    for c, ref in drafts:
        if c:
            by[(c["law"], c["from"], c["until"])][ref["id"]] = ref
    out, used = {}, defaultdict(list)
    for d in finals:
        c = rules.consultation(d) if d.kind != rules.DRAFT_KIND else {}
        hit = by.get((c["law"], c["from"], c["until"]), {}) if c else {}
        if len(hit) == 1:
            ref = next(iter(hit.values()))
            out[d.id] = ref
            used[ref["id"]].append(d.id)
    return {k: v for k, v in out.items() if len(used[v["id"]]) == 1}


def pair_guides(auto: Iterable[tuple[Doc, Result]], loaded: Iterable[tuple[dict[str, str], dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """{EMA 확정 지침 번호: 그 초안의 refs 줄}. 성분과 제형이 같고, 확정본이 의견 마감 뒤에 나왔고, 확정본에 의견 받은 날짜가 적혔으면 그것도 같아야 한다."""
    guides = [(d, g) for d, r in auto if (g := r.checks.get("guide"))]
    drafts = [(g, draft_ref(d)) for d, g in guides if g["draft"]] + [(c, ref) for c, ref in loaded if c]
    out, used = {}, defaultdict(set)
    for d, g in guides:
        if g["draft"]:
            continue
        hit = {ref["id"]: ref for c, ref in drafts if c["law"] == g["law"] and c["until"] < d.date and all(not g[k] or g[k] == c[k] for k in ("from", "until"))}
        if len(hit) == 1:
            i, out[d.id] = next(iter(hit.items()))
            used[i].add(d.id)
    return {k: v for k, v in out.items() if len(used[v["id"]]) == 1}


def draft_ref(doc: Doc) -> dict[str, Any]:
    return {**ref_of(doc), "id": f"auto:{doc.id}", "draft": True}


def to_signal(doc: Doc, res: Result, draft: dict[str, Any] | None = None) -> dict[str, Any]:
    """제목·날짜·주소·요약은 원문 그대로. 새 문장을 만들지 않는다. draft: 이 고시의 예고(따로 세지 않고 근거 줄에 붙는다)."""
    english = doc.source != "MFDS"
    title = re.sub(r"\s+", " ", doc.title).strip()
    sig: dict[str, Any] = {
        "id": f"auto:{doc.id}", "kind_code": res.kind_code, "kind": res.label[0], "kind_en": res.label[1],
        "src": _ORG[doc.source][0], "src_en": _ORG[doc.source][1], "title": title, "title_en": title if english else None,
        "summary": res.summary, "summary_en": res.summary if english and res.summary else None,
        "published": doc.date, "url": doc.url, "source_name": "규제 공고 자동 연결",
        "match_rule": {"rule": res.rule, "version": RULE_VERSION, **({"role": role(res)} if role(res) else {})}}
    if doc.kind == rules.DRAFT_KIND:
        sig["kind"], sig["kind_en"] = f"행정예고, {res.label[0]}", f"Draft notice, {res.label[1][:1].lower()}{res.label[1][1:]}"
        sig["match_rule"]["draft"] = rules.consultation(doc)
        if doc.basis and res.checks.get("salts"):
            b = doc.basis               # 염·수화물까지 이은 근거: 예고가 고치는 현행 규정
            sig["refs"] = [ref_of(doc), {"org": "식약처", "org_en": "MFDS", "text": b["title"], "date": b["date"], "url": b["url"], "basis": True}]
    elif (guide := res.checks.get("guide") or {}).get("draft"):
        # 의견 마감일은 회사의 기한이 아니다. due·stages 에 넣지 않고 근거 줄에 실어 화면이 표로 적는다
        sig["match_rule"]["draft"] = {k: guide[k] for k in ("law", "from", "until")}
        sig["refs"] = [{**ref_of(doc), "consult": {"from": guide["from"], "until": guide["until"]}}]
    elif notice := rules.notice_no(doc):
        sig["match_rule"]["notice"] = notice        # 며칠 뒤에 올라오는 같은 고시의 사본을 접을 때 견준다
    if draft or res.refs:
        sig["refs"] = [ref_of(doc), *([draft] if draft else []), *res.refs]
    if res.kind_code == "reevaluation":
        sig["stages"] = res.stages                      # 제출 기한만 stages 로(화면의 '제출 기한' 묶음·기한 알림)
    elif res.stages and res.stages[0].get("due"):
        st = res.stages[0]
        sig.update(due=st["due"], due_label=st["label"], due_label_en=st.get("label_en"))
    return envelope(sig, [(t.seq, t.via) for t in res.targets])


def role(res: Result) -> str:
    """via 가 무엇인가: 주성분, 첨가제, 공고 표의 비고(대조약 취소 등)."""
    names = {"main": "active", "excipient": "excipient", "note": "note"}
    return next((names[t.role] for t in res.targets if t.role in names), "")


def screen_ready(path: Path = SCREEN) -> bool:
    """화면이 저절로 이은 시그널을 회수·처분과 가르는가(judge 의 own 조건에 sig.auto)."""
    return "!sig.auto" in path.read_text(encoding="utf-8")


# ── 저장소 ──────────────────────────────────────────────────────────────────────────────────────────────
class Db:
    def __init__(self, url: str, key: str, http: Any = None) -> None:
        if http is None:
            import requests
            http = requests.Session()
        self.http, self.base = http, url.rstrip("/") + "/rest/v1/"
        self.h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def get(self, table: str, **params: str) -> list[dict[str, Any]]:
        r = pcc.again(lambda: self.http.get(self.base + table, headers=self.h, params=params, timeout=60))
        if r.status_code >= 300:
            raise ReadFail(f"{table} HTTP {r.status_code}")
        return r.json()

    def all(self, table: str, key: str, select: str, **params: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        last = ""
        while True:
            page = self.get(table, select=select, order=f"{key}.asc", limit="1000", **params, **({key: f"gt.{last}"} if last else {}))
            out += page
            if len(page) < 1000:
                return out
            last = page[-1][key]

    # 쓰기(rpc·set_state)는 다시 하지 않는다. 답만 끊기고 이미 들어갔을 수 있다. 다음 실행이 이어서 한다.
    def rpc(self, fn: str, body: dict[str, Any]) -> Any:
        r = self.http.post(self.base + "rpc/" + fn, headers=self.h, json=body, timeout=120)
        if r.status_code >= 300:
            msg = re.sub(r"\s+", " ", str((r.json() or {}).get("message") or "")) if "json" in r.headers.get("content-type", "") else ""
            raise ReadFail(f"{fn} HTTP {r.status_code} {msg[:160]}")
        return r.json() if r.text else None

    def consign_unread(self) -> list[tuple[Doc, Result]]:
        """범위나 기간을 읽지 못한 위탁 제조소 처분(238). 238 이 아직 없으면 빈 목록."""
        r = self.http.post(self.base + "rpc/mfds_consign_report", headers=self.h, json={}, timeout=120)
        if r.status_code == 404:
            return []
        if r.status_code >= 300:
            raise ReadFail(f"mfds_consign_report HTTP {r.status_code}")
        return [(Doc(id=u["id"], source="stored", kind="admin-action", date=u["date"], title=u["title"], url=u.get("url") or ""),
                 Result("hold", why="위탁 제조소 처분: " + u["why"])) for u in (r.json() or {}).get("unread") or []]

    def ema_unread(self) -> list[tuple[Doc, Result]]:
        """EMA 니트로사민 표에서 규칙이 모르는 이름이나 말(239). 239 가 아직 없거나 표를 넣은 적이 없으면 빈 목록."""
        r = self.http.post(self.base + "rpc/ema_nitrosamine_report", headers=self.h, json={}, timeout=120)
        if r.status_code == 404:
            return []
        if r.status_code >= 300:
            raise ReadFail(f"ema_nitrosamine_report HTTP {r.status_code}")
        body = r.json() or {}
        doc = body.get("doc") or {}
        return [(Doc(id="ema-nitrosamine:" + u["id"], source="stored", kind="ema-nitrosamine", date=doc.get("date") or "", title="EMA 니트로사민 허용량 표", url=doc.get("url") or ""),
                 Result("hold", why=u["why"])) for u in body.get("unread") or []]

    def state(self) -> dict[str, Any]:
        rows = self.get("mfds_permit_sync_state", job=f"eq.{JOB}", select="state")
        return (rows[0].get("state") or {}) if rows else {}

    def set_state(self, state: dict[str, Any]) -> None:
        r = self.http.post(self.base + "mfds_permit_sync_state", headers=dict(self.h, Prefer="resolution=merge-duplicates"), timeout=30,
                           json=[{"job": JOB, "state": state, "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}])
        if r.status_code >= 300:
            raise ReadFail(f"상태 쓰기 HTTP {r.status_code}")

    def permits(self) -> rules.Permits:
        rows = self.all("mfds_permit_item", "item_seq", "item_seq,item_name,entp_key,cancel_name,main_codes,ingr_codes,main_ingr_eng,chart")
        codes = {r["m_code"]: r["name_raw"] for r in self.all("mfds_ingredient_code", "m_code", "m_code,name_raw")}
        return build_permits(rows, codes)

    def loaded(self) -> set[str]:
        """지금 규칙으로 이미 넣은 글(끈 것, 고시에 붙은 예고 포함). 다시 받지 않는다."""
        rows = self.all("mfds_member_signal", "id", "id,match_rule,refs", origin="eq.auto")
        rows = [r for r in rows if (r.get("match_rule") or {}).get("version") == RULE_VERSION]
        return {i[5:] for r in rows for i in [r["id"], *(x["id"] for x in r.get("refs") or [] if x.get("draft"))]}

    def drafts(self) -> list[tuple[dict[str, str], dict[str, Any]]]:
        """앞서 넣은 행정예고. 고시는 예고보다 몇 주 뒤에 나와 같은 날 읽히지 않는다."""
        rows = self.all("mfds_member_signal", "id", "id,src,src_en,title,published,url,match_rule", origin="eq.auto", **{"match_rule->draft": "not.is.null"})
        return [(r["match_rule"]["draft"], {"org": r["src"], "org_en": r["src_en"], "text": r["title"], "date": r["published"],
                                            "url": rules.public_url(r["url"]), "id": r["id"], "draft": True}) for r in rows]

    def notices(self) -> list[dict[str, str]]:
        """앞서 넣은 고시의 규정 이름·고시번호·날짜."""
        rows = self.all("mfds_member_signal", "id", "id,match_rule", origin="eq.auto", **{"match_rule->notice": "not.is.null"})
        return [{**r["match_rule"]["notice"], "id": r["id"]} for r in rows]

    def issued(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        """법령정보센터 글의 발령번호·발령일, 본문을 받았는지. 수집 원본에는 우리 이용자 값이 든 주소도 있어 이 셋만 꺼낸다."""
        out = {}
        for r in self.get("raw_signals", document_id="in.(" + ",".join(ids) + ")", select="document_id,raw_json") if ids else []:
            raw = r.get("raw_json") or {}
            raw = json.loads(raw) if isinstance(raw, str) else raw
            if raw.get("발령번호") and _ymd(raw.get("발령일자")):
                out[r["document_id"]] = {"no": raw["발령번호"], "date": _ymd(raw["발령일자"]), "body": raw.get("law_go_kr_body_fetch_ok") is True}
        return out

    def texts(self, ids: list[str]) -> dict[str, str]:
        """수집해 둔 원문 글. 몇 건뿐인 EMA 동등성 지침에만 쓴다."""
        out = {}
        for r in self.get("raw_signals", document_id="in.(" + ",".join(ids) + ")", source="eq.EMA", select="document_id,raw_json") if ids else []:
            raw = r.get("raw_json") or {}
            raw = json.loads(raw) if isinstance(raw, str) else raw
            out[r["document_id"]] = str(raw.get("article_excerpt") or "")
        return out

    def load(self, signals: list[dict[str, Any]], backfill: bool) -> dict[str, int]:
        tot = {"new": 0, "changed": 0, "same": 0}
        batch: list[dict[str, Any]] = []
        n = 0
        for i, s in enumerate(signals):
            batch.append(s)
            n += len(s["targets"])
            if n >= CHUNK_TARGETS or i == len(signals) - 1:
                got = self.rpc("mfds_member_signal_auto_load", {"p_signals": batch, "p_backfill": backfill}) or {}
                tot = {k: v + int(got.get(k) or 0) for k, v in tot.items()}
                batch, n = [], 0
        return tot


def build_permits(rows: Iterable[dict[str, Any]], codes: dict[str, str]) -> rules.Permits:
    """영문 이름은 주성분이 하나인 품목에서만 얻는다(여럿이면 어느 이름이 어느 코드인지 모른다)."""
    items, english = [], defaultdict(int)
    for r in rows:
        main = tuple(r.get("main_codes") or ())
        items.append(rules.Item(r["item_seq"], r["item_name"], r.get("entp_key") or "", (r.get("cancel_name") or "").strip() == "정상",
                                main, tuple(c for c in r.get("ingr_codes") or () if c not in main), r.get("chart") or ""))
        name = rules.en_key(r.get("main_ingr_eng") or "")
        if len(main) == 1 and name and "/" not in name:
            english[(main[0], name)] += 1
    if not items or not codes:
        raise ReadFail("허가 자료가 비었다")
    return rules.Permits(items, codes, [(c, n, name) for (c, name), n in english.items()])


# ── 이슈 ────────────────────────────────────────────────────────────────────────────────────────────────
def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "/").replace("@", "@\u200b").strip()


def _linked(d: Doc) -> str:
    return f"[{_cell(d.title)}]({d.url})" if d.url.startswith("https://") else _cell(d.title)


def _row(d: Doc, r: Result) -> str:
    return f"| `{d.id}` | {d.date} | {_linked(d)} | {_cell(r.why)} |"


def _unmatched_line(d: Doc, r: Result) -> str:
    return f"- {_linked(d)} {d.date}: " + ", ".join(map(_cell, r.unlinked[:30])) + (f" 외 {len(r.unlinked) - 30}줄" if len(r.unlinked) > 30 else "")


HELD_HEAD = ["| 문서 | 날짜 | 제목 | 까닭 |", "|---|---|---|---|"]
HELD_FOOT = "규칙을 고치거나, 볼 필요가 없으면 `product_change_reviews.json` 에 적습니다."
UNMATCHED_HEAD = "회원 화면에 넣은 공고 가운데, 허가 품목과 맞는지 확인하지 못해 뺀 줄입니다."


def told_rows(told: str) -> dict[str, str]:
    """이슈 본문·댓글에 적힌 표의 줄 {문서 번호: 줄}. 본문에서 이미 지운 글은 뺀다.
    같은 글이 여럿이면 맨 앞, 곧 본문의 것을 쓴다. 댓글에는 처음 알릴 때의 까닭이 남아 있다."""
    rows = {m.group(1): m.group(0) for m in reversed(list(re.finditer(r"^\| `([^`]+)` \|.*\|(?=\r?$)", told, re.M)))}
    done = told_done(told)
    return {k: v for k, v in reversed(rows.items()) if k not in done}


def told_done(told: str) -> set[str]:
    return {x for block in re.findall(r"<!-- 처리한 글: (.*?) -->", told) for x in re.findall(r"`([^`]+)`", block)}


def told_doc(doc_id: str, row: str) -> Doc:
    """이슈의 줄에서 되살린 문서(제목·게시판). 약전 고시번호를 읽을 때만 쓴다."""
    title = re.search(r"\| \[(.*)\]\(https://", row)
    return Doc(doc_id, "MFDS", next((kind for b, kind, _p in BOARDS if doc_id.startswith(b + "-")), "notice-final"), "", title.group(1) if title else "", "")


def kp_finished(doc_id: str, row: str, read_no: set[str]) -> bool:
    """이슈에 적힌 약전 줄이 끝났나: 고시번호로 읽었다고 적은 고시이거나 행정예고. 제목만으로 알 수 있어 오래된 글도 다시 받지 않는다."""
    d = told_doc(doc_id, row)
    name, no = rules.kp_notice(d)
    return bool(name) and (d.kind == rules.DRAFT_KIND or no in read_no)


def issue_body(told: str, held: list[tuple[Doc, Result]], finished: Callable[[str, str], bool],
               unmatched: list[tuple[Doc, Result]], reread: Iterable[Doc]) -> str:
    """이슈 본문을 지금 남은 글만으로 새로 쓴다. 이번에 읽지 않은 앞 글은 그대로 옮기고, 끝난 글(finished)만 뺀다.
    뺀 글의 번호는 보이지 않는 줄에 남긴다. 다음 실행이 다시 새 글로 알리지 않게 하고, 댓글에 남은 줄을 되살리지 않게 한다."""
    now = {d.id: _row(d, r) for d, r in held}
    before = told_rows(told)
    gone = {k: v for k, v in before.items() if k not in now and finished(k, v)}
    rows = {**{k: v for k, v in before.items() if k not in gone}, **now}
    done = (told_done(told) | {x for v in gone.values() for x in re.findall(r"`([^`]+)`", v)}) - set(rows)
    # 뺀 줄: 주소로 알아본다. 이번에 다시 읽은 공고는 새 결과로 바꾼다
    lines_by_url = {m.group(1): m.group(0) for m in reversed(list(re.finditer(r"^- \[.*?\]\((https://[^)\s]+)\) \d{4}-\d\d-\d\d: .*?(?=\r?$)", told, re.M)))}
    again = {d.url for d in reread}
    lines_by_url = {**{u: v for u, v in lines_by_url.items() if u not in again}, **{d.url: _unmatched_line(d, r) for d, r in unmatched}}
    if not rows and not done and not lines_by_url:
        return ""
    lines = [f"회원에게 내보내지 않은 글 가운데 지금 남은 {len(rows)}건입니다. 원문과 까닭을 확인해 주세요. 이 본문은 실행할 때마다 새로 쓰고, 새로 찾은 글은 댓글로 알립니다."]
    if rows:
        lines += ["", *HELD_HEAD, *rows.values(), "", HELD_FOOT]
    if lines_by_url:
        lines += ["", UNMATCHED_HEAD, "", *(lines_by_url[u] for u in sorted(lines_by_url))]
    if done:
        lines += ["", "<!-- 처리한 글: " + " ".join(f"`{x}`" for x in sorted(done)) + " -->"]
    text = "\n".join(lines) + "\n"
    return text if len(text) <= ISSUE_MAX else ""          # 넘치면 본문을 그대로 둔다. 새 글은 댓글로 나간다


def markdown(held: list[tuple[Doc, Result]], late: dict[str, str], unmatched: list[tuple[Doc, Result]] = [],
             copies: Iterable[tuple[Doc, dict[str, str], str]] = ()) -> str:
    """문서 번호를 백틱으로 적는다. 다음 실행이 이미 알린 글을 알아보는 열쇠다."""
    lines = []
    if held:
        lines += [f"회원에게 내보내지 않은 글 {len(held)}건입니다. 원문과 까닭을 확인해 주세요.", "", *HELD_HEAD]
        lines += [_row(d, r) for d, r in held]
        lines += ["", HELD_FOOT]
    if unmatched:                    # 백틱을 쓰지 않는다: 이미 알린 글로 읽혀 다음 실행이 건너뛰면 안 된다
        lines += ([""] if lines else []) + [UNMATCHED_HEAD, ""]
        lines += [_unmatched_line(d, r) for d, r in unmatched]
    copies = list(copies)
    if copies:
        lines += ([""] if lines else []) + ["이미 이은 고시의 사본이라 따로 넣지 않은 글입니다.", ""]
        lines += [f"- {_linked(d)} {d.date}: {_cell(of['id'][5:])} 의 사본. {_cell(reason)}." for d, of, reason in copies]
    if late:
        lines += ([""] if lines else []) + ["확인이 밀린 원천: " + ", ".join(f"{k}({_cell(v)})" for k, v in sorted(late.items()))]
    return "\n".join(lines) + ("\n" if lines else "")


# ── 실행 ────────────────────────────────────────────────────────────────────────────────────────────────
def since_for(state: dict[str, Any], source: str, today: dt.date, days: int) -> dt.date:
    """마지막으로 성공한 날의 OVERLAP 일 전부터. 밀린 날이 길어도 MAX_BACK 까지는 거슬러 읽는다."""
    base = today - dt.timedelta(days=days)
    until = ((state.get("sources") or {}).get(source) or {}).get("until")
    if until:
        base = min(base, dt.date.fromisoformat(until) - dt.timedelta(days=OVERLAP))
    return max(base, today - dt.timedelta(days=max(MAX_BACK, days)))


def rules_print() -> str:
    """규칙 파일의 지문. RULE_VERSION 은 넣은 시그널을 모두 다시 읽을 때만 올리므로, 규칙이 바뀐 것은 이것으로 안다."""
    return hashlib.sha256(Path(rules.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]


def run(db: Db, *, apply: bool, backfill: bool = False, days: int = LOOKBACK, told: str = "", intake: Any = None,
        service_key: str = "", today: dt.date | None = None, readers: dict[str, Callable] | None = None) -> dict[str, Any]:
    today = today or today_kst()
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    rd = {"board": read_boards, "fr": read_fr, "stored": lambda since: db_stored(db, since), "renewal": read_renewals, **(readers or {})}
    state = db.state()
    src: dict[str, dict[str, Any]] = {k: dict(v) for k, v in (state.get("sources") or {}).items()}
    late: dict[str, str] = {}
    out: dict[str, Any] = {"apply": apply, "rule_version": RULE_VERSION, "late": late, "error": ""}

    reviews = pcc.load_reviews()
    links = pcc.confirmed_links(reviews)            # 품목까지 확인한 글. 이어지지 않으면 이슈로 알려야 하므로 '확인을 끝낸 글'에서 뺀다
    reviewed, read_no = pcc.reviewed_docs(reviews) - set(links), pcc.reviewed_notices(reviews)
    seen_no = set(read_no)
    known = pcc.known_notices()
    loaded = db.loaded()
    done = lambda d: d.id in known or not backfill and d.id in loaded     # noqa: E731
    reread = backfill or apply and state.get("rules") != rules_print()      # 이슈에 적은 글도 다시 읽는다. 지문은 --apply 만 적는다
    docs: list[Doc] = []

    def attempt(name: str, read: Callable[[dt.date], tuple[list[Doc], str]]) -> None:
        try:
            got, reason = read(since_for(state, name, today, days))
        except Exception as e:  # noqa: BLE001 — 한 원천의 실패가 다른 원천을 막지 않는다. 까닭은 종류만.
            got, reason = [], why(e)
        docs.extend(d for d in got if not done(d))
        if reason:
            late[name] = reason
            src[name] = {**src.get(name, {}), "late": reason}
        else:
            src[name] = {"ok_at": now, "until": today.isoformat()}

    def board(since: dt.date) -> tuple[list[Doc], str]:
        got, missing = rd["board"](since, today, lambda d: done(d) or not reread and d.id not in links and f"`{d.id}`" in told)
        return got, "; ".join(missing)

    attempt("board", board)
    attempt("fr", lambda since: (rd["fr"](since, today), ""))
    attempt("stored", lambda since: (rd["stored"](since), intake_read(intake, today)))

    permits = db.permits()
    auto, held = [], []
    skipped: set[str] = set()
    kp_drafts = 0
    before = told_rows(told)
    told_no = {n for i, x in before.items() if (n := rules.kp_notice(told_doc(i, x))[1])}
    for d in {d.id: d for d in docs}.values():
        r = rules.confirmed(d, permits, links[d.id]) if d.id in links else rules.judge(d, permits)
        if r.verdict == "auto":
            auto.append((d, r))
        elif r.verdict == "hold" and d.id not in reviewed:
            no = rules.kp_notice(d)[1]
            if no and no in seen_no:                             # 이미 읽은 약전 고시, 또는 이번에 본 같은 고시의 다른 게시판 글
                skipped.add(d.id)
                continue
            if no and (no in told_no or f"`{no}`" in told) and d.id not in before:   # 다른 게시판 글로 이미 알렸다. 이슈에 자기 줄이 있으면 그 줄을 새로 쓴다
                continue
            seen_no |= {no} - {""}
            held.append((d, r))
        elif r.verdict == "skip":
            skipped.add(d.id)
        kp_drafts += r.verdict == "skip" and r.rule == "pharmacopoeia"
    paired = pair_drafts([d for d, _r in auto], [(rules.consultation(d), draft_ref(d)) for d in docs if d.kind == rules.DRAFT_KIND] + (old_drafts := db.drafts()))
    paired |= pair_guides(auto, old_drafts)
    folded = {ref["id"][5:] for ref in paired.values()}
    auto, held = [x for x in auto if x[0].id not in folded], [x for x in held if x[0].id not in folded]
    if len(auto) > MAX_AUTO and not backfill:
        for d, r in auto:
            r.why = f"하루에 {len(auto)}건이 걸렸다. 원천이나 규칙을 먼저 본다"
        held, auto = held + auto, []
    copies: list[tuple[Doc, dict[str, str], str]] = []
    try:
        notices = [{**n, "id": f"auto:{d.id}"} for d, _r in auto if (n := rules.notice_no(d))] + db.notices()
        issued = db.issued([d.id for d, _r in held if d.id.startswith("admrul-")]) if notices else {}
        for d, _r in held:
            of, reason = rules.copy_of(d, notices, issued.get(d.id))
            if of:
                copies.append((d, of, reason))
        held = [x for x in held if x[0].id not in {d.id for d, _of, _w in copies}]
    except Exception as e:  # noqa: BLE001 — 견주지 못하면 접지 않고 이슈에 둔다
        late["copies"] = why(e)
    listed = []                 # 남은 것을 늘 통째로 주는 목록 가운데 이번에 읽은 것. 여기 없으면 끝난 줄이다
    for name, unread, mark in (("consign", db.consign_unread, "| 위탁 제조소 처분: "), ("ema-nitrosamine", db.ema_unread, "| `ema-nitrosamine:")):
        try:
            held += [x for x in unread() if x[0].id not in reviewed]
            listed.append(mark)
        except Exception as e:  # noqa: BLE001
            late[name] = why(e)
    if auto and not screen_ready():
        out["error"] = "회원 화면이 auto 표시를 아직 읽지 않는다"
    signals = [to_signal(d, r, paired.get(d.id)) for d, r in auto]

    due: list[dict[str, Any]] = []
    try:
        due = renewal_signals(rd["renewal"](service_key), permits, today)
        src["renewal"] = {"ok_at": now, "until": today.isoformat(), "days": len(due)}
    except NotApplied:
        src["renewal"] = {"late": "활용신청 전"}
    except Exception as e:  # noqa: BLE001
        src["renewal"] = {**src.get("renewal", {}), "late": why(e)}

    out.update(read=len(docs), auto=[{"id": d.id, "rule": r.rule, "items": len(r.targets), "unlinked": len(r.unlinked)} for d, r in auto],
               drafts_folded=len(folded) + kp_drafts, copies=[{"id": d.id, "of": of["id"][5:], "why": reason} for d, of, reason in copies], held=[d.id for d, _r in held], renewal={"signals": len(due), "items": sum(len(s["targets"]) for s in due),
                                                        "late": src["renewal"].get("late", "")})
    if apply and not out["error"]:
        out["loaded"] = db.load(signals, backfill)
        if due:
            out["renewal"]["loaded"] = db.load(due, False)
            out["renewal"]["off"] = db.rpc("mfds_member_signal_auto_off", {"p_prefix": "auto:renewal:", "p_keep": [s["signal"]["id"] for s in due]})
        # 확인 시각: 못 읽은 원천이 있으면 앞 시각 그대로 둔다. 화면은 오래된 시각을 '확인하지 못함'으로 적는다.
        last = dict(state.get("last_ok") or {})
        if "board" not in late:
            last["board"] = now
        if not any(k in late for k in NEEDED):
            last["at"] = now
        db.set_state({"sources": src, "last_ok": last, "rules": state.get("rules", "") if "board" in late else rules_print()})
    new = [(d, r) for d, r in held if f"`{d.id}`" not in told]
    out["new_held"] = [d.id for d, _r in new]
    unmatched = [(d, r) for d, r in auto if r.rule in ("name", "code", "essential", "measure", "title", "monograph", "confirmed") and r.unlinked]
    fresh = [(d, r) for d, r in unmatched if _unmatched_line(d, r) not in told]
    out["markdown"] = markdown(new, late, fresh) if new or fresh else ""
    finished = reviewed | known | loaded | skipped
    if "loaded" in out:         # 넣은 뒤에만 끝난 글이다
        finished |= {d.id for d, _r in auto} | folded | {d.id for d, _of, _w in copies}
    out["issue"] = issue_body(told, held, lambda i, line: i in finished or any(m in line for m in listed) or kp_finished(i, line, read_no), unmatched, [d for d, _r in auto])
    out["issue_rows"] = len(told_rows(out["issue"]))
    out["summary"] = markdown(held, late, unmatched, copies)
    return out


def db_stored(db: Db, since: dt.date) -> list[Doc]:
    docs = stored_docs(pcc.fetch_signals(db.base.split("/rest/v1/")[0], db.h["apikey"], since.isoformat(), http=db.http))
    guides = {d.id: d for d in docs if d.source == "EMA" and rules.EMA_PSBG.search(d.title)}
    for i, text in db.texts(list(guides)).items():       # 초안인지 확정본인지는 원문 첫 장에만 있다
        guides[i].text = text
    return docs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="표에 넣고 확인 시각을 적는다(기본은 읽기만)")
    ap.add_argument("--backfill", action="store_true", help="옛 글을 채운다: 메일로 '새 시그널'이 나가지 않는다")
    ap.add_argument("--days", type=int, default=LOOKBACK)
    ap.add_argument("--told", help="이미 알린 글이 담긴 파일(이슈 본문·댓글)")
    ap.add_argument("--intake-counts", help="오늘 수집의 grm-intake-counts 파일")
    ap.add_argument("--report", default="product_change_report.json")
    ap.add_argument("--markdown", default="")
    ap.add_argument("--issue", default="", help="이슈 본문을 새로 쓸 글(지금 남은 것만)")
    ap.add_argument("--summary", default="")
    a = ap.parse_args(argv)
    if not 1 <= a.days <= 400:
        ap.error("--days 는 1~400")
    url, key = os.environ.get("SUPABASE_URL", "").strip(), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not key:
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 가 없다", file=sys.stderr)
        return 2
    intake = None
    if a.intake_counts and Path(a.intake_counts).is_file():
        intake = json.loads(Path(a.intake_counts).read_text(encoding="utf-8"))
    try:
        out = run(Db(url, key), apply=a.apply, backfill=a.backfill, days=a.days, intake=intake,
                  told=Path(a.told).read_text(encoding="utf-8") if a.told else "",
                  service_key=os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip())
    except Exception as e:  # noqa: BLE001 — 주소·키가 든 글을 찍지 않는다
        print(f"멈춤: {why(e)}", file=sys.stderr)
        return 2
    for name, path in (("markdown", a.markdown), ("issue", a.issue), ("summary", a.summary)):
        text = out.pop(name)
        if path:
            Path(path).write_text(text, encoding="utf-8")
    text = json.dumps(out, ensure_ascii=False, indent=1)
    Path(a.report).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 2 if out["error"] else 1 if out["late"] else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
