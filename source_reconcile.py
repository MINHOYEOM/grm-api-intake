#!/usr/bin/env python3
"""Compare source listings against stored raw signals and the exclusion ledger."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

import requests

from eudragmdp_client import LATE_POSTING_WINDOW_DAYS
from grm_http_policy import MFDS_BOARD_LIST_PAGE_DELAY_SECONDS

KST = ZoneInfo("Asia/Seoul")

# ─────────────────────────────────────────────────────────────────────────────
# 상수
# ─────────────────────────────────────────────────────────────────────────────
# 제외 장부가 수집기에 연결된 날(KST). repo 변수 ENABLE_INTAKE_EXCLUSION_LEDGER=true 를 켠 시각
# 2026-11-07T16:27Z = 2026-11-08 01:27 KST. 이 날짜 **이전에 게시된** 문서는 의도적으로 버렸어도 장부에 흔적이
# 없을 수 있다(장부는 그날부터 쌓인다). 그래서 "어디에도 없음"을 곧바로 놓침으로 단정하지 않고 첫 2주는
# `pre_ledger` 칸으로 따로 센다. 수집기는 창 안 문서를 매일 다시 판정하므로 보통 첫 며칠 안에 장부로 흡수된다.
LEDGER_ACTIVE_FROM = date(2026, 11, 8)
# 2026-11 확장에서 **새로 장부를 연결한** 소스(MHRA 경보·ISPE·HC 회수·WHO RSS·식약처 행정처분)의 시작일.
# 연결 PR 이 머지돼 다음 수집이 돈 날부터 장부가 쌓이므로 그 이전 게시분은 위와 같은 유예를 받는다.
# 머지가 늦어지면 이 날짜를 머지 다음 날(KST)로 맞춘다 — 시험은 '기존 날짜 이후'만 잠근다.
LEDGER_EXPANSION_FROM = date(2026, 11, 10)
PRE_LEDGER_GRACE_DAYS = 14           # 이 기간이 지나면 pre_ledger 칸은 쓰지 않는다(모두 놓침으로 센다)
DEFERRED_MAX_DAYS = 3                # 미뤄짐이 이 일수를 넘어 같은 문서에 남으면 놓침으로 승격
DEFAULT_WINDOW_DAYS = 7              # collect_intake --window-days 기본값
DEFAULT_ENF_WINDOW_DAYS = 30         # MFDS_ENFORCEMENT_WINDOW_DAYS 기본값(지연공개 소스의 창)
NOTION_DEDUP_MARGIN_DAYS = 3         # Notion Run Date 조회 창 여유(창 시작 이전 수집분 흡수)
SNAPSHOT_DEDUP_DAYS = 1095           # collect_intake `_SNAPSHOT_DEDUP_WINDOW_DAYS`(ICH·WHO 3년 dedup)와 같은 값
MAX_LISTED_IN_ISSUE = 40
HTTP_TIMEOUT = 30
_UA = "GRM-Intake/1.1 (+github-actions)"   # collect_intake 의 WL·FR 요청과 같은 값

V_OK = "ok"
V_MISSED = "missed"
V_UNREACHABLE = "source_unreachable"
V_QUIET = "source_quiet"
V_DEFERRED_ONLY = "deferred_only"
V_STORE_UNREACHABLE = "store_unreachable"
V_DISABLED = "disabled"
VERDICT_LABEL_KO = {
    V_OK: "정상", V_MISSED: "놓침", V_UNREACHABLE: "원천 접속 불가", V_QUIET: "원천 조용함",
    V_DEFERRED_ONLY: "전부 미뤄짐", V_STORE_UNREACHABLE: "저장소 대조 불가", V_DISABLED: "수집 꺼짐",
}
_CLOSEABLE = frozenset({V_OK, V_QUIET, V_DEFERRED_ONLY, V_DISABLED})   # 이 판정이면 열린 이슈를 닫는다
_COMPLETED_VERDICTS = frozenset({V_OK, V_MISSED, V_QUIET, V_DEFERRED_ONLY})
RECONCILE_MAX_AGE = timedelta(hours=26)

WINDOW_BASE = "base"   # 수집기 기본 창(--window-days, 7)
WINDOW_ENF = "enf"     # 지연공개 창(MFDS_ENFORCEMENT_WINDOW_DAYS, 30)
WINDOW_SNAPSHOT = "snapshot"   # 게시일 창이 아니라 "원천 현재 전체 목록 vs 우리 전체(3년)" (ICH·WHO 실사)

ISSUE_LABEL_FAMILY = "reconciliation"   # 기존 주간 reconciliation 과 같은 라벨 계열
ISSUE_LABEL_PREFIX = "reconcile-"       # + 소스 슬러그 → 라벨에 소스명이 드러난다(담당 팀 자동 배정용)
CRASH_ISSUE_TITLE = "[source-reconcile] 원천 대조 감시 자체가 실패했습니다"
CRASH_ISSUE_LABEL = ISSUE_LABEL_PREFIX + "monitor"


@dataclass(frozen=True)
class SourceSpec:
    key: str            # 내부 키(--sources 토큰)
    source: str         # Notion `Source` select 값 = dedup 키 앞부분 = 장부 source
    label: str          # 사람이 읽는 이름
    slug: str           # 이슈 라벨용
    window_kind: str
    flag: str = ""      # 이 ENABLE_* 가 꺼지면 수집기가 안 도는 소스 → disabled
    flag_default: bool = True
    issue_name: str = ""          # 이슈 제목의 소스 이름 — 같은 Notion source 를 나눠 쓰는 소스(MHRA·MFDS·WHO)만
    url_dedup: bool = False       # 수집기가 정규화 URL 로도 중복을 막는 소스(ECA·ISPE) — URL 키 일치도 수집됨
    ledger_from: date | None = None   # 제외 장부가 이 소스에 연결된 날(없으면 LEDGER_ACTIVE_FROM)
    min_window_days: int = 0      # 수집기가 기본 창보다 길게 되짚는 소스의 최소 창(0 = 기본 창 그대로)

    @property
    def issue_source(self) -> str:
        return self.issue_name or self.source


SPECS: tuple[SourceSpec, ...] = (
    SourceSpec("fda483", "FDA 483", "FDA 483 (OII 리딩룸)", "fda-483", WINDOW_ENF,
               flag="ENABLE_FDA_483"),
    SourceSpec("wl", "FDA Warning Letter", "FDA 경고서한", "fda-wl", WINDOW_BASE),
    SourceSpec("recall", "OpenFDA Recall", "OpenFDA 의약품 회수", "openfda-recall", WINDOW_ENF),
    SourceSpec("mfds_rss", "MFDS", "식약처 RSS 보드", "mfds-rss", WINDOW_BASE, flag="ENABLE_MFDS"),
    SourceSpec("fr", "Federal Register", "Federal Register (FDA)", "federal-register", WINDOW_BASE),
    # ── 2026-11 확장: 유럽·국제 ───────────────────────────────────────────────────
    # 수집기 창·플래그·기본값은 grm-intake.yml / collect_intake.main 과 같게 둔다.
    SourceSpec("ema", "EMA", "EMA RSS(4개 피드)", "ema", WINDOW_BASE),
    SourceSpec("mhra_blog", "MHRA Inspectorate", "MHRA 실사관 블로그", "mhra-blog", WINDOW_BASE,
               issue_name="MHRA Inspectorate 블로그"),
    SourceSpec("mhra_alert", "MHRA Inspectorate", "MHRA 의약품 경보·회수", "mhra-alert", WINDOW_BASE,
               issue_name="MHRA 의약품 경보·회수", ledger_from=LEDGER_EXPANSION_FROM),
    SourceSpec("mhra_ncr", "MHRA GMP NCR", "MHRA GMP 부적합(GMDP)", "mhra-gmp-ncr", WINDOW_ENF,
               flag="ENABLE_MHRA_GMP_NCR", flag_default=False),
    SourceSpec("eu_ncr", "EU GMP NCR (EudraGMDP)", "EU GMP 부적합(EudraGMDP)", "eu-gmp-ncr", WINDOW_ENF,
               flag="ENABLE_EU_GMP_NCR", flag_default=False, min_window_days=LATE_POSTING_WINDOW_DAYS),
    SourceSpec("pics", "PIC/S", "PIC/S RSS", "pics", WINDOW_BASE),
    SourceSpec("eca", "ECA Academy", "ECA Academy RSS", "eca", WINDOW_BASE, url_dedup=True),
    SourceSpec("ispe", "ISPE", "ISPE iSpeak RSS", "ispe", WINDOW_ENF, flag="ENABLE_ISPE",
               flag_default=False, url_dedup=True, ledger_from=LEDGER_EXPANSION_FROM),
    SourceSpec("ich", "ICH", "ICH 가이드라인·의견수렴(스냅샷)", "ich", WINDOW_SNAPSHOT,
               flag="ENABLE_ICH", flag_default=False),
    SourceSpec("who_rss", "WHO", "WHO PQ RSS", "who-rss", WINDOW_BASE, flag="ENABLE_WHO",
               flag_default=False, issue_name="WHO PQ RSS", ledger_from=LEDGER_EXPANSION_FROM),
    SourceSpec("who_insp", "WHO", "WHO 실사 보고서·우려 공지(스냅샷)", "who-inspection", WINDOW_SNAPSHOT,
               flag="ENABLE_WHO", flag_default=False, issue_name="WHO WHOPIR·NOC"),
    # ── 2026-11 확장: 식약처 API·HC 회수 ─────────────────────────────────────────
    # HC 실사(Health Canada Inspection)는 넣지 않았다 — fetch_hc_recall 도크스트링 참조(원천 중단).
    SourceSpec("hc_recall", "Health Canada", "Health Canada 회수·경고", "hc-recall", WINDOW_ENF,
               flag="ENABLE_HC", flag_default=False, ledger_from=LEDGER_EXPANSION_FROM),
    SourceSpec("mfds_recall", "MFDS", "식약처 회수·판매중지(API)", "mfds-recall", WINDOW_ENF,
               flag="ENABLE_MFDS_RECALL", issue_name="MFDS 회수·판매중지"),
    SourceSpec("mfds_admin", "MFDS", "식약처 행정처분(API)", "mfds-admin", WINDOW_ENF,
               flag="ENABLE_MFDS_ADMIN", issue_name="MFDS 행정처분", ledger_from=LEDGER_EXPANSION_FROM),
    # [수집 완전성 N1 2026-11-26] 식약처 GMP 실사(nedrug CCBBD03). 수집기와 같은 등록일 창(base).
    SourceSpec("mfds_gmp", "MFDS", "식약처 GMP 실사(nedrug)", "mfds-gmp-inspection", WINDOW_BASE,
               flag="ENABLE_MFDS_GMP_INSPECTION", issue_name="MFDS GMP 실사"),
)
SPEC_BY_KEY = {s.key: s for s in SPECS}


# ─────────────────────────────────────────────────────────────────────────────
# 자료형
# ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class SourceDoc:
    document_id: str
    url: str = ""
    title: str = ""
    published: str = ""     # YYYY-MM-DD
    # RSS 와 독립된 공식 목록에서만 본 문서(WHO PQ 뉴스 목록 등) — 키가 그 목록의 필드로 만들어져, 예전에 RSS 로
    # 받은 같은 글(게시일이 달라 키가 다름)을 못 알아볼 수 있다. 그래서 정본·장부의 **정규화 주소**가 같아도
    # 수집됨·제외로 센다(헛경보 방지). 수집기 dedup 과는 무관한, 대조기 쪽 판정 규칙이다.
    url_match: bool = False


@dataclass
class FetchOutcome:
    """원천 목록 확보 결과. docs 는 창 안 문서(중복 제거). error 가 있으면 원천 접속 불가."""
    docs: list[SourceDoc] = field(default_factory=list)
    error: str = ""
    partial: bool = False                       # 백본 폴백·보드 일부 실패 등 — 목록이 전수가 아닐 수 있다
    notes: list[str] = field(default_factory=list)
    undated: int = 0                            # 게시일이 없어 창 판정이 불가능했던 항목 수
    # 독립 목록에서만 보였고 수집기 규칙이라면 제외했을 글 — 사유별 건수(문서로 세지 않는다, 장부에 없는 게 정상)
    rule_excluded: dict[str, int] = field(default_factory=dict)
    enabled: bool = True
    # [2026-12-23] 반대 방향(DB → 원천) 대조용 — data.go.kr 페이지 API 만 채운다. 원천이 밝힌 전체 수·실제로 받은
    # 행 수(창 필터 전)·창 필터 전 원천 전체의 document_id → 품목 키. 셋 다 있어야 반대 방향을 판정한다.
    source_total: int | None = None
    source_received: int | None = None
    source_items: dict[str, str] | None = None
    source_firms: dict[str, str] | None = None     # 같은 색인의 document_id → 업체명(업체명 변경 짝 표시용)
    # [2026-12-28] 피드를 실제로 읽었다는 증거: 창과 상관없이 게시일이 있는 글 수(피드가 여럿이면 가장 적은 피드)와
    # 가장 새 글의 게시일. 창 안 0건이 '원천이 조용함'인지 '빈 응답'인지 주간 낙차 점검이 가른다.
    feed_entries: int = 0
    feed_newest: str = ""


@dataclass(frozen=True)
class LedgerRow:
    basis: str
    reason_code: str = ""
    first_seen: str = ""
    last_seen: str = ""


class SourceFetchError(RuntimeError):
    """원천 목록을 받지 못했다(접속·파싱 실패). 놓침으로 세지 않는다."""


class StoreReadError(RuntimeError):
    """우리 저장소(Notion·장부)를 읽지 못했다. 대조 불가 — 놓침으로 세지 않는다."""


@dataclass
class SourceResult:
    key: str
    source: str
    label: str
    slug: str
    verdict: str
    window_start: str
    window_end: str
    counts: dict[str, int]
    missed: list[dict[str, str]] = field(default_factory=list)
    deferred: list[dict[str, str]] = field(default_factory=list)
    pre_ledger: list[dict[str, str]] = field(default_factory=list)
    error: str = ""
    partial: bool = False
    notes: list[str] = field(default_factory=list)
    # 규칙상 일부러 뺀 글 — 사유별 건수(장부 사유 + 독립 목록에서만 본 규칙 제외). 놓침과 따로 센다.
    excluded_reasons: dict[str, int] = field(default_factory=dict)
    feed_entries: int = 0
    feed_newest: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "source": self.source, "label": self.label, "slug": self.slug,
            "verdict": self.verdict, "verdict_ko": VERDICT_LABEL_KO.get(self.verdict, self.verdict),
            "window": {"start": self.window_start, "end": self.window_end},
            "counts": dict(self.counts), "missed": list(self.missed),
            "deferred": list(self.deferred), "pre_ledger": list(self.pre_ledger),
            "error": self.error, "partial": self.partial, "notes": list(self.notes),
            "excluded_reasons": dict(self.excluded_reasons),
            "feed": {"entries": self.feed_entries, "newest": self.feed_newest},
        }


# ─────────────────────────────────────────────────────────────────────────────
# 순수 함수 — 등식·판정
# ─────────────────────────────────────────────────────────────────────────────
def reconcile_staleness_alarm(
    *, now: datetime, sources: Iterable[str], reports: Iterable[dict[str, Any]],
) -> str:
    """보고서의 소스별 대조 완료 시각으로 경보 한 줄을 만든다."""
    cutoff = now - RECONCILE_MAX_AGE
    fresh = set()
    for report in reports:
        generated_at = datetime.fromisoformat(report["generated_at"])
        if generated_at.tzinfo is None or not cutoff <= generated_at <= now:
            continue
        fresh.update(
            row["key"] for row in report.get("sources", ())
            if row["verdict"] in _COMPLETED_VERDICTS
        )

    stale = sorted(set(sources) - fresh)
    if stale:
        return f"최근 26시간 내 완료된 원천 대조 판정 없음 — {', '.join(stale)}"
    return ""


def noid_document_id(official_url: str, title: str, date_iso: str) -> str:
    """문서 키가 비어 있을 때 수집기가 합성하는 키(`collect_intake.insert_items` 의 식 그대로).

    수집기는 이 문서를 장부에 `missing_document_id` 로 남긴다(적재하지 않는다). 식이 갈라지면 같은 문서가
    장부에서 못 찾아져 놓침으로 보이므로 시험(`test_noid_matches_insert_items`)이 잠근다."""
    return "noid-" + hashlib.sha1(
        f"{official_url}|{title}|{date_iso}".encode("utf-8")).hexdigest()[:16]


def window_bounds(spec: SourceSpec, run_date: date, base_days: int, enf_days: int) -> tuple[date, date]:
    """수집기와 같은 창: start = run_date - N일, end = run_date(`date_window`·`enf_start` 와 동일).

    스냅샷 소스는 게시일 창이 없다 — 우리 쪽 조회 범위(수집기 스냅샷 dedup 3년)를 창으로 표시한다."""
    if spec.window_kind == WINDOW_SNAPSHOT:
        return run_date - timedelta(days=SNAPSHOT_DEDUP_DAYS), run_date
    days = enf_days if spec.window_kind == WINDOW_ENF else base_days
    return run_date - timedelta(days=max(days, spec.min_window_days)), run_date


def in_window(published: str, start: date, end: date) -> bool:
    if not published:
        return False
    try:
        return start <= date.fromisoformat(published) <= end
    except ValueError:
        return False


def _days_between(later: date, earlier_iso: str) -> int | None:
    try:
        return (later - date.fromisoformat((earlier_iso or "")[:10])).days
    except ValueError:
        return None


def _is_pre_ledger(published: str, run_date: date, active_from: date = LEDGER_ACTIVE_FROM) -> bool:
    """장부 연결 전 게시분이고 아직 유예 기간(첫 2주) 안인가. `active_from` 은 소스별 장부 연결일."""
    if run_date >= active_from + timedelta(days=PRE_LEDGER_GRACE_DAYS):
        return False
    try:
        return date.fromisoformat(published) < active_from
    except ValueError:
        return False       # 게시일을 모르면 유예하지 않는다(놓침으로 센다)


def _brief(doc: SourceDoc, **extra: str) -> dict[str, str]:
    d = {"document_id": doc.document_id, "url": doc.url, "title": doc.title, "published": doc.published}
    d.update(extra)
    return d


def reconcile_source(
    spec: SourceSpec, outcome: FetchOutcome, *, run_date: date,
    window: tuple[date, date],
    collected: set[str] | None, store_error: str = "",
    ledger: dict[str, LedgerRow] | None = None, ledger_error: str = "",
    collected_urls: set[str] | None = None,
) -> SourceResult:
    """소스 하나의 등식 계산과 판정. `collected` 는 `source::document_id` 집합, `ledger` 는 document_id → 행.

    collected 가 None(저장소 못 읽음)이거나 ledger 가 None(장부 못 읽음)이면 대조 불가 — 놓침 0, 판정은
    store_unreachable. 원천 접속 실패도 놓침 0(source_unreachable)."""
    counts = {"listed": 0, "collected": 0, "excluded": 0, "deferred": 0,
              "deferred_recent": 0, "deferred_overdue": 0, "pre_ledger": 0, "missed": 0}
    res = SourceResult(
        key=spec.key, source=spec.source, label=spec.label, slug=spec.slug, verdict=V_OK,
        window_start=window[0].isoformat(), window_end=window[1].isoformat(), counts=counts,
        partial=outcome.partial, notes=list(outcome.notes),
        excluded_reasons={f"{k}(RSS 밖 목록)": v for k, v in sorted(outcome.rule_excluded.items())},
        feed_entries=outcome.feed_entries, feed_newest=outcome.feed_newest)
    if outcome.undated:
        res.notes.append(f"게시일 없는 항목 {outcome.undated}건은 창 판정이 불가능해 세지 않았다")
    if not outcome.enabled:
        res.verdict = V_DISABLED
        res.notes.append(f"{spec.flag} 가 꺼져 있어 수집기가 이 소스를 수집하지 않는다")
        return res
    if outcome.error:
        res.verdict = V_UNREACHABLE
        res.error = outcome.error
        return res
    counts["listed"] = len(outcome.docs)
    if not outcome.docs:
        res.verdict = V_QUIET
        return res
    if collected is None or ledger is None:
        res.verdict = V_STORE_UNREACHABLE
        res.error = store_error or ledger_error or "저장소 조회 실패"
        return res

    for doc in outcome.docs:
        if f"{spec.source}::{doc.document_id}" in collected:
            counts["collected"] += 1
            continue
        if (spec.url_dedup or doc.url_match) and collected_urls and doc.url:
            # 같은 기사가 날짜만 바꿔 재게시되면 키가 달라진다 — 수집기는 정규화 URL 로 중복을 막는다
            # (`collect_intake._CANONICAL_URL_DEDUP_SOURCES`). 같은 기준으로 '이미 있음'을 센다.
            from grm_common import canonical_url_key
            if canonical_url_key(spec.source, doc.url) in collected_urls:
                counts["collected"] += 1
                continue
        row = ledger.get(doc.document_id)
        if row is None and doc.url_match and doc.url:
            from grm_common import canonical_url_key
            row = ledger.get(LEDGER_URL_PREFIX + canonical_url_key(spec.source, doc.url))
        if row is not None:
            if row.basis == "text_missing":
                age = _days_between(run_date, row.first_seen)
                if age is not None and age > DEFERRED_MAX_DAYS:
                    counts["missed"] += 1
                    counts["deferred_overdue"] += 1
                    res.missed.append(_brief(
                        doc, reason="deferred_overdue",
                        detail=f"본문 미확보로 {age}일째 미뤄짐(상한 {DEFERRED_MAX_DAYS}일) · 장부 사유 {row.reason_code}"))
                else:
                    counts["deferred"] += 1
                    res.deferred.append(_brief(doc, reason=row.reason_code, since=row.first_seen))
            else:
                counts["excluded"] += 1
                reason = row.reason_code or "unknown"
                res.excluded_reasons[reason] = res.excluded_reasons.get(reason, 0) + 1
            continue
        # 게시일이 DEFERRED_MAX_DAYS 이내인 문서가 수집·제외 어디에도 없으면 "아직 시도 전"이다 —
        # 대량 게시일에 하루 한도(excerpt cap)에 걸려 한 번도 시도되지 않은 문서(skipped_no_attempt)는
        # 장부에도 Notion 에도 없어 첫날부터 놓침으로 보이는데, 다음 실행들이 따라잡으면 정상이다.
        # 상한을 넘기면 아래 놓침으로 승격된다. 게시일을 모르면 보수적으로 놓침.
        pub_age = _days_between(run_date, doc.published) if doc.published else None
        if pub_age is not None and pub_age <= DEFERRED_MAX_DAYS:
            counts["deferred"] += 1
            counts["deferred_recent"] += 1
            res.deferred.append(_brief(doc, reason="recent_not_yet_attempted", since=doc.published))
            continue
        if _is_pre_ledger(doc.published, run_date, spec.ledger_from or LEDGER_ACTIVE_FROM):
            counts["pre_ledger"] += 1
            res.pre_ledger.append(_brief(doc))
            continue
        counts["missed"] += 1
        res.missed.append(_brief(doc, reason="not_found", detail="수집·제외·미뤄짐 어디에도 없음"))

    if counts["missed"]:
        res.verdict = V_MISSED
    elif counts["deferred"] and not counts["collected"] and not counts["excluded"]:
        res.verdict = V_DEFERRED_ONLY
    return res


# ─────────────────────────────────────────────────────────────────────────────
# 이슈 계획 — 기존 감시들의 관례(라벨·고정 제목·같은 이슈 재사용·정상 복귀 시 해소 댓글 후 닫기)
# ─────────────────────────────────────────────────────────────────────────────
def issue_title(source: str) -> str:
    return f"[source-reconcile] {source} 원천 대비 수집 누락이 있습니다"


def missed_fingerprint(missed: Iterable[dict[str, str]]) -> str:
    ids = sorted(m.get("document_id", "") for m in missed)
    return hashlib.sha1("\n".join(ids).encode("utf-8")).hexdigest()[:12]


def _md_cell(text: str, limit: int = 90) -> str:
    t = " ".join(str(text or "").split()).replace("|", "/")
    return t if len(t) <= limit else t[: limit - 1] + "…"


def issue_body(res: SourceResult, run_url: str = "") -> str:
    c = res.counts
    lines = [
        f"원천 대조 감시가 **{res.source}** 에서 수집·의도적 제외·미뤄짐 어디에도 없는 문서 **{c['missed']}건**을 찾았다.",
        "",
        f"- 창: {res.window_start} ~ {res.window_end}",
        f"- 원천 {c['listed']}건 = 수집 {c['collected']} + 제외 {c['excluded']} + 미뤄짐 {c['deferred']}"
        f" + 장부 이전 {c['pre_ledger']} + **놓침 {c['missed']}**"
        + (f" (미뤄짐 중 게시 {DEFERRED_MAX_DAYS}일 이내 미시도 {c['deferred_recent']})" if c["deferred_recent"] else "")
        + (f" (그중 미뤄짐 {DEFERRED_MAX_DAYS}일 초과 승격 {c['deferred_overdue']})" if c["deferred_overdue"] else ""),
    ]
    if res.partial:
        lines.append("- 주의: 원천 목록이 전수가 아닐 수 있다(백본 폴백·일부 보드 실패) — " + "; ".join(res.notes))
    lines += ["", "| 게시일 | document_id | 제목 | 원천 URL | 사유 |", "|---|---|---|---|---|"]
    for m in res.missed[:MAX_LISTED_IN_ISSUE]:
        lines.append(f"| {m.get('published', '')} | `{m.get('document_id', '')}` | {_md_cell(m.get('title', ''))}"
                     f" | {m.get('url', '')} | {_md_cell(m.get('detail') or m.get('reason', ''), 70)} |")
    if len(res.missed) > MAX_LISTED_IN_ISSUE:
        lines.append(f"\n…외 {len(res.missed) - MAX_LISTED_IN_ISSUE}건(전체 목록은 실행의 source-reconcile.json 아티팩트)")
    lines += [
        "",
        "**읽는 법**: 수집기는 문서마다 '수집' 아니면 '제외 장부 기록'을 남긴다. 둘 다 없다는 것은 수집기가 그 문서를 "
        "받지 못했거나(목록 절단·예산·HTTP 실패) 적재가 실패했다는 뜻이다. 원천 URL 로 문서가 실제로 존재하는지 확인하고, "
        "존재하면 해당 소스 수집기를 `window_days` 를 넓혀 수동 실행해 회수한다.",
        "",
        f"<!-- missed-fingerprint: {missed_fingerprint(res.missed)} -->",
    ]
    if run_url:
        lines += ["", f"실행: {run_url}"]
    lines += ["", "_놓침이 0이 되면 자동으로 닫힙니다._"]
    return "\n".join(lines)


def plan_issues(results: Iterable[SourceResult], *, run_url: str = "") -> list[dict[str, Any]]:
    """소스별 이슈 동작 계획.

    open  — 놓침 ≥1: 고정 제목의 열린 이슈가 있으면 본문 갱신(지문이 바뀌었을 때만 댓글), 없으면 생성.
    close — 정상·조용함·전부 미뤄짐·수집 꺼짐: 열린 이슈가 있으면 해소 댓글 후 닫는다.
    keep  — 원천 접속 불가·저장소 대조 불가: 판정을 못 한 것이므로 이슈를 열지도 닫지도 않는다
            (크래시를 정상으로 오독해 알람을 스스로 끄는 사고를 막는 기존 관례)."""
    plan: list[dict[str, Any]] = []
    for r in results:
        name = SPEC_BY_KEY[r.key].issue_source if r.key in SPEC_BY_KEY else r.source
        base = {"key": r.key, "source": r.source, "title": issue_title(name),
                "labels": [ISSUE_LABEL_FAMILY, ISSUE_LABEL_PREFIX + r.slug], "verdict": r.verdict}
        if r.verdict == V_MISSED:
            plan.append({**base, "action": "open", "body": issue_body(r, run_url),
                         "fingerprint": missed_fingerprint(r.missed),
                         "comment": f"다시 감지됐습니다 — 놓침 {r.counts['missed']}건"})
        elif r.verdict in _CLOSEABLE:
            plan.append({**base, "action": "close",
                         "comment": f"원천 대조가 정상으로 복귀해 자동으로 닫습니다 "
                                    f"(판정: {VERDICT_LABEL_KO[r.verdict]})."})
        else:
            plan.append({**base, "action": "keep", "reason": VERDICT_LABEL_KO.get(r.verdict, r.verdict)})
    return plan


# ─────────────────────────────────────────────────────────────────────────────
# 원천 목록 확보 — 수집기의 필터를 거치지 않는다. HTTP·파싱 헬퍼와 키 식은 수집기 것을 재사용.
# ─────────────────────────────────────────────────────────────────────────────
_SECRET_RE = re.compile(r"(api_key=|serviceKey=|OC=|apikey=)[^&\s]+", re.I)


def safe_error(exc: BaseException) -> str:
    """예외 요약 — 키가 새지 않게 쿼리의 비밀 값을 지우고 길이를 자른다."""
    text = _SECRET_RE.sub(r"\1***", f"{type(exc).__name__}: {exc}")
    return text[:200]


def _effective_id(document_id: str, url: str, title: str, published: str) -> str:
    return document_id or noid_document_id(url, title, published)


def _dedupe(docs: Iterable[SourceDoc]) -> list[SourceDoc]:
    seen: set[str] = set()
    out: list[SourceDoc] = []
    for d in docs:
        if d.document_id in seen:
            continue
        seen.add(d.document_id)
        out.append(d)
    return out


def fetch_fda483(start: date, end: date) -> FetchOutcome:
    """OII 리딩룸 DataTables(1차) → 전수 JSON(2차) → 정적 10행(3차). `_fetch_html_rows` 를 그대로 쓴다.

    수집기의 PDF·범위 필터는 하나도 거치지 않는다 — 창 안 483 행 전부가 원천 목록이다."""
    import collect_fda_483 as m
    from collect_intake import _within_window
    rows, _total, degraded = m._fetch_html_rows(start)
    if not rows:
        raise SourceFetchError("FDA 483 목록 483 행 0 — 백본 3단 모두 실패 또는 구조 변경")
    docs: list[SourceDoc] = []
    for r in rows:
        pub = m._parse_mdy(r.get("publish_date", ""))
        if not _within_window(pub, start, end) or not r.get("media_id"):
            continue
        docs.append(SourceDoc(document_id=f"fda483-{r['media_id']}", url=m._pdf_url(r["media_id"]),
                              title=r.get("company", ""), published=pub))
    backbone = getattr(m, "_LAST_BACKBONE", "")
    notes = [f"백본={backbone}"] if backbone else []
    partial = bool(degraded) or backbone == getattr(m, "BACKBONE_STATIC_HTML", "static-html")
    if partial:
        notes.append("정적 10행 폴백 또는 JSON 동결 의심 — 원천 목록이 전수가 아닐 수 있다")
    return FetchOutcome(docs=_dedupe(docs), partial=partial, notes=notes)


def wl_docs_from_rows(rows: list[dict[str, Any]], start: date, end: date) -> list[SourceDoc]:
    """WL 목록 행 → 창 안 문서. 열 해석·URL 정규화·문서 키는 `collect_fda_warning_letters` 와 같은 식.

    수집기의 부서 게이트·저가치 키워드 필터는 **적용하지 않는다**(그 필터가 버린 문서는 제외 장부가 설명한다)."""
    import collect_intake as ci
    docs: list[SourceDoc] = []
    for row in rows:
        cols = row.get("_cols", [])
        if len(cols) < 4:
            continue
        posted_raw = cols[0].split("|HREF:")[0].strip()
        if not re.match(r"^\d", posted_raw):
            continue
        letter_date_raw = cols[1].split("|HREF:")[0].strip() if len(cols) > 1 else ""
        recipient_raw = cols[2] if len(cols) > 2 else ""
        wl_href = ""
        if "|HREF:" in recipient_raw:
            parts = recipient_raw.split("|HREF:", 1)
            recipient_raw, wl_href = parts[0].strip(), parts[1].strip()
        subject = cols[4].split("|HREF:")[0].strip() if len(cols) > 4 else ""
        date_iso = ci._parse_wl_date(posted_raw) or ci._parse_wl_date(letter_date_raw)
        if not ci._within_window(date_iso, start, end):
            continue
        if wl_href and wl_href.startswith("/"):
            wl_href = "https://www.fda.gov" + wl_href
        firm = recipient_raw
        headline = subject or firm or "FDA Warning Letter"
        doc_id = ci._stable_doc_id(ci.SOURCE_FDA_WL, firm, wl_href or ci.FDA_WL_URL, date_iso)
        docs.append(SourceDoc(document_id=doc_id, url=wl_href or ci.FDA_WL_URL,
                              title=f"{firm} - {headline}" if firm else headline, published=date_iso))
    return _dedupe(docs)


def fetch_wl(start: date, end: date) -> FetchOutcome:
    """FDA WL: 정적 페이지에서 DataTables 설정을 읽어 전수 뷰(게시일 내림차순)를 창 시작일까지 받는다."""
    import collect_intake as ci
    from grm_common import FdaBotBlockError, fda_checked_request

    try:
        resp = fda_checked_request(requests.get, ci.FDA_WL_URL, timeout=HTTP_TIMEOUT,
                            headers={"User-Agent": _UA, "Accept": "text/html"})
        resp.raise_for_status()
    except (requests.RequestException, FdaBotBlockError) as exc:
        raise SourceFetchError(safe_error(exc)) from None
    notes: list[str] = []
    partial = False
    try:
        rows = ci._fetch_wl_listing_datatables(resp.text, start)
        notes.append("백본=datatables")
    except FdaBotBlockError as exc:
        raise SourceFetchError(str(exc)) from None
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        parser = ci._FDAWLTableParser()
        parser.feed(resp.text)
        rows = parser.rows
        partial = True
        notes.append(f"DataTables 실패({safe_error(exc)}) — 정적 최신 10행 폴백, 목록이 전수가 아니다")
    if not rows:
        raise SourceFetchError("FDA WL 목록 행 0 — 구조 변경 또는 JS 렌더링 가능성")
    return FetchOutcome(docs=wl_docs_from_rows(rows, start, end), partial=partial, notes=notes)


def fetch_recall(start: date, end: date) -> FetchOutcome:
    """openFDA 의약품 회수(report_date 창). 수집기의 200건 상한 없이 전수 — 상한에 걸린 날을 놓침으로 드러낸다."""
    import collect_intake as ci
    search = f"report_date:[{start.strftime('%Y%m%d')}+TO+{end.strftime('%Y%m%d')}]"
    api_key = os.environ.get("OPENFDA_API_KEY", "").strip()
    docs: list[SourceDoc] = []
    skip = 0
    try:
        for _page in range(60):
            params = [("search", search), ("limit", str(ci.OPENFDA_LIMIT)), ("skip", str(skip))]
            if api_key:
                params.append(("api_key", api_key))
            url = ci.OPENFDA_API_BASE + "?" + urllib.parse.urlencode(params, safe=":[]+")
            try:
                data = ci.http_get_json(url)
            except ci.HTTPClientError as exc:
                if exc.status_code == 404:        # openFDA 는 결과 0건이면 404
                    break
                raise
            results = data.get("results", []) or []
            total = ((data.get("meta", {}) or {}).get("results", {}) or {}).get("total", 0)
            for r in results:
                it = ci._recall_to_item(r, "reconcile")
                docs.append(SourceDoc(
                    document_id=_effective_id(it.document_id, it.official_url, it.headline, it.date_iso),
                    url=it.official_url, title=it.headline, published=it.date_iso))
            skip += len(results)
            if not results or skip >= total:
                break
    except Exception as exc:  # noqa: BLE001 — 어떤 실패든 접속 불가로 표면화
        raise SourceFetchError(safe_error(exc)) from None
    return FetchOutcome(docs=_dedupe(d for d in docs if in_window(d.published, start, end)))


def fetch_fr(start: date, end: date) -> FetchOutcome:
    """Federal Register FDA 문서(게시일 창) 전수 — 페이지 상한 없이 next_page_url 을 끝까지 따른다(30쪽 방어)."""
    import collect_intake as ci
    params: dict[str, Any] = {
        "conditions[agencies][]": "food-and-drug-administration",
        "conditions[publication_date][gte]": start.isoformat(),
        "conditions[publication_date][lte]": end.isoformat(),
        "per_page": ci.FR_PER_PAGE, "order": "newest",
    }
    next_url: str | None = ci.FR_API_BASE + "?" + urllib.parse.urlencode(params, doseq=True)
    docs: list[SourceDoc] = []
    try:
        for _page in range(30):
            if not next_url:
                break
            data = ci.http_get_json(next_url)
            for r in data.get("results", []) or []:
                it = ci._fr_to_item(r, "reconcile")
                docs.append(SourceDoc(
                    document_id=_effective_id(it.document_id, it.official_url, it.headline, it.date_iso),
                    url=it.official_url, title=it.headline, published=it.date_iso))
            next_url = data.get("next_page_url")
    except Exception as exc:  # noqa: BLE001
        raise SourceFetchError(safe_error(exc)) from None
    return FetchOutcome(docs=_dedupe(docs))


def fetch_mfds_rss(start: date, end: date) -> FetchOutcome:
    """식약처 RSS 보드(수집기가 실제로 받는 보드 = `_configured_rss_boards()`) 전부. 관련성 필터는 거치지 않는다."""
    import collect_mfds as m
    from collect_intake import _atom_entries_from_root, _rss2_items_from_root
    from grm_common import http_get_xml
    docs: list[SourceDoc] = []
    notes: list[str] = []
    failed: list[str] = []
    undated = 0
    boards = m._configured_rss_boards()
    for brd_id, _type in boards:
        feed_url = f"{m.MFDS_RSS_BASE}?brdId={brd_id}"
        try:
            root = http_get_xml(feed_url)
        except Exception as exc:  # noqa: BLE001
            failed.append(brd_id)
            notes.append(f"{brd_id}: {safe_error(exc)}")
            continue
        rss_items = _rss2_items_from_root(root)
        use_atom = not rss_items
        nodes = _atom_entries_from_root(root) if use_atom else rss_items
        for node in nodes:
            title, link, date_iso, _desc = m._atom_fields(node) if use_atom else m._rss2_fields(node)
            if not date_iso:
                undated += 1
                continue
            if not in_window(date_iso, start, end):
                continue
            docs.append(SourceDoc(document_id=m._doc_id(brd_id, link, title, date_iso),
                                  url=link, title=title, published=date_iso))
    if boards and len(failed) == len(boards):
        raise SourceFetchError("; ".join(notes)[:300] or "MFDS RSS 전 보드 실패")
    partial = bool(failed)
    if partial:
        notes.insert(0, f"보드 {len(failed)}/{len(boards)} 실패({', '.join(failed)}) — 목록이 전수가 아닐 수 있다")
    from grm_common import env_flag
    if env_flag("ENABLE_MFDS_BOARD_LIST_RECONCILE"):
        extra, list_partial, list_notes, list_undated = mfds_board_list_docs(
            [b for b, _t in boards], {d.document_id for d in docs}, start, end)
        docs += extra
        undated += list_undated
        partial = partial or list_partial
        notes += list_notes
    return FetchOutcome(docs=_dedupe(docs), partial=partial, notes=notes, undated=undated)


# 식약처 게시판 목록 — RSS(보드마다 최근 29건)와 독립된 공식 목록. 몰아 올린 날 RSS 에서 밀려난 글도 보인다.
# brdId → 게시판 경로(RSS 항목 주소 `brd/m_N/view.do` 에서 확인, 2026-12-22).
MFDS_BOARD_LIST_PATHS: dict[str, str] = {
    "data0013": "m_218", "data0011": "m_1060", "data0010": "m_1059", "data0009": "m_209",
    "data0008": "m_207", "data0005": "m_211", "seohan001": "m_1067",
    # 공고·공지·보도자료(ENABLE_MFDS_NOTICE_BOARDS 일 때만 수집기·대조기에 들어온다, 2026-12-28)
    "ntc0004": "m_76", "ntc0003": "m_74", "ntc0021": "m_99",
}
MFDS_BOARD_LIST_MAX_PAGES = 8          # 쪽당 10건 — 기본 창(7일)은 보통 1~2쪽, 몰아 올린 주도 80건까지
_MFDS_LIST_ITEM_RE = re.compile(r'<a\s+href="\./view\.do\?seq=(\d+)[^"]*"[^>]*class="title"[^>]*>(.*?)</a>', re.S)
_MFDS_LIST_DATE_RE = re.compile(r"(20\d\d)[-.](\d\d)[-.](\d\d)")


def parse_mfds_board_list(html_text: str) -> list[dict[str, str]]:
    """게시판 목록 HTML → [{seq, title, date_iso, pinned}] (목록 순서, seq 중복 제거).

    날짜: 오른쪽 칸(`right_column`, 등록일)을 먼저, 없으면(고시전문) '고시일 |', 그것도 없으면 그 행의 첫 날짜.
    공지로 고정된 글(`list_notice`)은 pinned=1 — 날짜 순서가 아니므로 쪽 넘김 판정에서 뺀다."""
    import html as _html
    text = re.sub(r"<!--.*?-->", "", html_text or "", flags=re.S)
    notice_end = -1
    nm = re.search(r'<ul class="list_notice">', text)
    if nm:
        close = text.find("</ul>", nm.end())
        # 공지 ul 안에는 첨부 목록 ul 이 없다고 보지 않는다 — 다음 일반 목록 시작(<ul> 단독) 전까지를 공지로 본다
        plain = re.search(r"<ul>\s*<li", text[nm.end():])
        notice_end = nm.end() + plain.start() if plain else close
    matches = list(_MFDS_LIST_ITEM_RE.finditer(text))
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for i, m in enumerate(matches):
        seq = m.group(1)
        if seq in seen:
            continue
        seen.add(seq)
        chunk = text[m.end(): matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        title = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", m.group(2))).split())
        rc = re.search(r'class="right_column"[^>]*>(.*?)</div>', chunk, re.S)
        gs = re.search(r"고시일\s*\|\s*([0-9.\-]+)", chunk)
        dm = _MFDS_LIST_DATE_RE.search(rc.group(1) if rc else (gs.group(1) if gs else chunk))
        date_iso = f"{dm.group(1)}-{dm.group(2)}-{dm.group(3)}" if dm else ""
        out.append({"seq": seq, "title": title, "date_iso": date_iso,
                    "pinned": "1" if 0 <= m.start() < notice_end else ""})
    return out


def mfds_board_list_docs(
    board_ids: Iterable[str], rss_ids: set[str], start: date, end: date,
    *, get_html: Callable[[str], str] | None = None, max_pages: int = MFDS_BOARD_LIST_MAX_PAGES,
) -> tuple[list[SourceDoc], bool, list[str], int]:
    """보드별 게시판 목록을 최신부터 넘겨, RSS 에 없는 창 안 글을 원천 문서로 → (문서, partial, 메모, 날짜 없음).

    키는 수집기 식 그대로(`{brdId}-{seq}`). 목록을 못 받거나 쪽 한도 안에서 창 시작 이전 글까지 못 닿은 보드는
    partial 로 메모한다 — 그 보드의 RSS 밖 구간은 '확인 못 함'이다(0건으로 단정하지 않는다)."""
    import time as _time
    import collect_mfds as m
    if get_html is None:
        from grm_common import http_get_html

        def get_html(url: str) -> str:
            return http_get_html(url, timeout=HTTP_TIMEOUT, retries=2, label="MFDS 목록")
    docs: list[SourceDoc] = []
    notes: list[str] = []
    failed: list[str] = []
    short: list[str] = []
    undated = 0
    added = 0
    for brd_id in board_ids:
        path = MFDS_BOARD_LIST_PATHS.get(brd_id)
        if not path:
            failed.append(brd_id)
            continue
        base = f"{m.MFDS_BOARD_BASE}/{path}/list.do"
        reached = False
        for page in range(1, max_pages + 1):
            try:
                rows = parse_mfds_board_list(get_html(base if page == 1 else f"{base}?page={page}"))
            except Exception as exc:  # noqa: BLE001
                failed.append(brd_id)
                notes.append(f"{brd_id} 목록 {page}쪽: {safe_error(exc)}"[:200])
                break
            listed = [r for r in rows if not r["pinned"]]
            if page == 1 and not rows:
                # 첫 쪽 0건 = 목록 구조가 바뀌었거나 빈 응답 — '빠짐 없음'이 아니라 '확인 못 함'.
                failed.append(brd_id)
                notes.append(f"{brd_id} 목록 첫 쪽에서 글을 하나도 못 읽음(구조 변경 의심)")
                break
            for r in rows:
                if not r["date_iso"]:
                    undated += 1
                    continue
                if not in_window(r["date_iso"], start, end):
                    continue
                doc_id = f"{brd_id}-{r['seq']}"
                if doc_id in rss_ids:
                    continue
                link = f"{m.MFDS_BOARD_BASE}/{path}/view.do?seq={r['seq']}"
                docs.append(SourceDoc(document_id=m._doc_id(brd_id, link, r["title"], r["date_iso"]),
                                      url=link, title=r["title"], published=r["date_iso"]))
                rss_ids = rss_ids | {doc_id}
                added += 1
            dated = [r["date_iso"] for r in listed if r["date_iso"]]
            if not listed or (dated and min(dated) < start.isoformat()):
                reached = True
                break
            _time.sleep(MFDS_BOARD_LIST_PAGE_DELAY_SECONDS)
        else:
            short.append(brd_id)
        if not reached and brd_id not in failed and brd_id not in short:
            short.append(brd_id)
    if failed:
        notes.insert(0, f"게시판 목록 확인 못 함: {', '.join(sorted(set(failed)))} — 그 보드는 RSS 만 대조")
    if short:
        notes.insert(0, f"게시판 목록 {max_pages}쪽 안에서 창 시작까지 못 닿음: {', '.join(short)} — 전수 아님")
    if added:
        notes.append(f"RSS 에 없는 게시판 목록 글 {added}건을 원천에 더함")
    return docs, bool(failed or short), notes, undated


def rss_docs_from_root(feed_spec: Any, root: Any, feed_name: str, feed_url: str,
                       start: date, end: date) -> tuple[list[SourceDoc], int]:
    """RSS/Atom 루트 → 창 안 문서. 반복자·필드 추출·문서 키는 `collect_rss_feed` 와 같은 함수.

    수집기의 `keep_item`(MHRA 의료기기 경보·ISPE 홍보성 글 거르기)은 **적용하지 않는다** — 그 필터가
    버린 항목은 제외 장부(`not_medicines_alert`·`not_gmp_relevant`)가 설명한다."""
    import collect_intake as ci
    docs: list[SourceDoc] = []
    undated = 0
    for el in feed_spec.iter_items(root):
        f = feed_spec.extract(el, feed_name, feed_url)
        if not f.date_iso:
            undated += 1
            continue
        if not ci._within_window(f.date_iso, start, end):
            continue
        docs.append(SourceDoc(document_id=ci._stable_doc_id(feed_spec.source, f.title, f.link, f.date_iso),
                              url=f.link, title=f.title, published=f.date_iso))
    return docs, undated


def fetch_rss_spec(feed_spec: Any, start: date, end: date) -> FetchOutcome:
    """`RssFeedSpec` 하나(EMA·MHRA·PIC/S·ECA·ISPE)의 피드 전부. 피드 일부 실패는 partial, 전부 실패는 접속 불가.

    ECA·ISPE 수집기는 HTTP 4xx 를 조용히 건너뛰지만(Expert Secondary 정책) 대조에서는 접속 불가로 드러낸다."""
    import collect_intake as ci
    docs: list[SourceDoc] = []
    notes: list[str] = []
    failed: list[str] = []
    undated = 0
    dated: list[list[str]] = []
    for feed_name, feed_url in feed_spec.feeds:
        try:
            root = ci.http_get_xml(feed_url)
        except Exception as exc:  # noqa: BLE001
            failed.append(feed_name)
            notes.append(f"{feed_name}: {safe_error(exc)}")
            continue
        got, n_undated = rss_docs_from_root(feed_spec, root, feed_name, feed_url, start, end)
        docs.extend(got)
        undated += n_undated
        dated.append([f.date_iso for el in feed_spec.iter_items(root)
                      if (f := feed_spec.extract(el, feed_name, feed_url)).date_iso])
    if len(failed) == len(feed_spec.feeds):
        raise SourceFetchError("; ".join(notes)[:300] or f"{feed_spec.label} 전 피드 실패")
    partial = bool(failed)
    if partial:
        notes.insert(0, f"피드 {len(failed)}/{len(feed_spec.feeds)} 실패({', '.join(failed)}) — 목록이 전수가 아닐 수 있다")
    return FetchOutcome(docs=_dedupe(docs), partial=partial, notes=notes, undated=undated,
                        feed_entries=min((len(d) for d in dated), default=0),
                        feed_newest=max((d for ds in dated for d in ds), default=""))


def fetch_eca(start: date, end: date) -> FetchOutcome:
    """ECA = RSS ∪ 사이트 뉴스 목록(RSS 에 없는 기사). RSS 가 사이트 기사 일부를 싣지 않아서
    RSS 만 보면 그 누락이 대조에도 안 보였다(2026-12-22). 사이트 목록 실패는 partial 로만 표시."""
    import collect_intake as ci
    out = fetch_rss_spec(ci._ECA_FEED_SPEC, start, end)
    if not ci.env_flag("ENABLE_ECA_SITE_NEWS"):   # 수집기와 같은 플래그 — 끄면 RSS 만 대조
        return out
    # 이미 가진 기사(RSS 전체 + 정본 ECA 기사)와 같은 기사는 원천 목록에 더하지 않는다 —
    # 더하면 RSS 에서 밀려난 옛 기사가 다른 키로 '놓침'이 된다. 판정 재료를 못 읽으면 RSS 만 대조(partial).
    extra, skip_reason = ci.eca_site_supplement(start, end)
    if skip_reason:
        return FetchOutcome(docs=out.docs, partial=True, undated=out.undated,
                            notes=[*out.notes, f"사이트 목록 보충 못 함({skip_reason}) — RSS 만 대조"])
    docs = list(out.docs) + [
        SourceDoc(document_id=ci._stable_doc_id(ci.SOURCE_ECA, f.title, f.link, f.date_iso),
                  url=f.link, title=f.title, published=f.date_iso) for f in extra]
    notes = list(out.notes) + ([f"사이트 목록에만 있는 기사 {len(extra)}건 포함"] if extra else [])
    return FetchOutcome(docs=_dedupe(docs), partial=out.partial, notes=notes, undated=out.undated)


def _rss_fetcher(attr: str) -> Callable[[date, date], FetchOutcome]:
    def _fetch(start: date, end: date) -> FetchOutcome:
        import collect_intake as ci
        return fetch_rss_spec(getattr(ci, attr), start, end)
    _fetch.__name__ = f"fetch_rss_{attr.strip('_').lower()}"
    return _fetch


GOVUK_ALERT_API = "https://www.gov.uk/api/search.json"
GOVUK_ALERT_MAX_PAGES = 5


def _govuk_alert_rows(start: date, *, get_json: Callable[[str, dict], Any] | None = None) -> list[dict[str, Any]]:
    """GOV.UK 검색 API 의 의약품·기기 경보(medical_safety_alert) — atom 피드와 독립된 공식 목록. 창 시작 이후 전부."""
    def _default(url: str, params: dict) -> Any:
        r = requests.get(url, params=params, headers={"User-Agent": _UA}, timeout=60)
        r.raise_for_status()
        return r.json()
    get = get_json or _default
    rows: list[dict[str, Any]] = []
    for page in range(GOVUK_ALERT_MAX_PAGES):
        data = get(GOVUK_ALERT_API, {
            "filter_format": "medical_safety_alert", "order": "-public_timestamp", "count": 100,
            "start": page * 100, "fields": "title,link,public_timestamp,alert_type",
            "filter_public_timestamp": f"from:{start.isoformat()}"})
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise SourceFetchError("GOV.UK 경보 API 응답 형식이 바뀜(results 없음)")
        rows += data["results"]
        if len(rows) >= int(data.get("total") or 0) or not data["results"]:
            return rows
    raise SourceFetchError(f"GOV.UK 경보 API {GOVUK_ALERT_MAX_PAGES}쪽 한도 — 전수 아님")


def mhra_alert_api_docs(rows: list[dict[str, Any]], rss_urls: set[str], rss_titles: set[str],
                        start: date, end: date) -> tuple[list[SourceDoc], dict[str, int]]:
    """API 에만 있는 의약품 회수·결함 경보 → SourceDoc(url_match). 기기·FSN 등은 수집기 규칙 그대로 제외(사유별 건수)."""
    import collect_intake as ci
    from types import SimpleNamespace
    docs: list[SourceDoc] = []
    excluded: dict[str, int] = {}
    for r in rows:
        title = str(r.get("title") or "").strip()
        link = urllib.parse.urljoin("https://www.gov.uk", str(r.get("link") or ""))
        day = str(r.get("public_timestamp") or "")[:10]
        if not title or not day or not (start.isoformat() <= day <= end.isoformat()):
            continue
        if _mhra_url_key(link) in rss_urls or _norm_title(title) in rss_titles:
            continue
        category = " ".join(str(a).replace("-", " ") for a in r.get("alert_type") or [])
        if not ci._is_mhra_medicines_alert(SimpleNamespace(title=title, category=category)):
            excluded["not_medicines_alert"] = excluded.get("not_medicines_alert", 0) + 1
            continue
        docs.append(SourceDoc(document_id=ci._stable_doc_id(ci.SOURCE_MHRA, title, link, day), url=link,
                              title=title, published=day, url_match=True))
    return docs, excluded


def _mhra_url_key(url: str) -> str:
    from grm_common import canonical_url_key
    return canonical_url_key("MHRA Inspectorate", url)


def _norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", t.lower())


def fetch_mhra_alert(start: date, end: date) -> FetchOutcome:
    """MHRA 경보 — atom 피드 + (ENABLE_MHRA_ALERT_API_RECONCILE) GOV.UK 검색 API. API 실패·형식 변경은 확인 못 함."""
    import collect_intake as ci
    from grm_common import env_flag
    out = fetch_rss_spec(ci._MHRA_ALERT_FEED_SPEC, start, end)
    if not env_flag("ENABLE_MHRA_ALERT_API_RECONCILE") or out.error:
        return out
    rss_urls = {_mhra_url_key(d.url) for d in out.docs if d.url}
    rss_titles = {_norm_title(d.title) for d in out.docs if d.title}
    try:
        rows = _govuk_alert_rows(start)
    except Exception as exc:  # noqa: BLE001
        out.partial = True
        out.notes.append(f"GOV.UK 경보 API 확인 못 함(atom 만 대조): {str(exc)[:160]}")
        return out
    in_window = [r for r in rows if start.isoformat() <= str(r.get("public_timestamp") or "")[:10] <= end.isoformat()]
    if not in_window and out.docs:
        out.partial = True
        out.notes.append(f"GOV.UK 경보 API 가 창 안 0건인데 atom 에 {len(out.docs)}건 — 확인 못 함(구조 변경 의심)")
        return out
    extra, excluded = mhra_alert_api_docs(rows, rss_urls, rss_titles, start, end)
    out.docs = _dedupe(out.docs + extra)
    if extra:
        out.notes.append(f"atom 에 없는 GOV.UK 경보 {len(extra)}건을 원천에 더함")
    for reason, n in sorted(excluded.items()):
        out.notes.append(f"atom 밖 GOV.UK 경보 중 수집기 규칙상 제외 대상 {n}건({reason})")
    out.rule_excluded = {**out.rule_excluded, **excluded}
    return out


PICS_NEWS_URL = "https://picscheme.org/en/news"
ISPE_LIST_URL = "https://ispe.org/pharmaceutical-engineering/ispeak"
ISPE_LIST_MAX_PAGES = 8
_EN_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], start=1)}


def _list_html(url: str) -> str:
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; GRM-Intake/1.1)"}, timeout=60)
    r.raise_for_status()
    return r.text


def parse_pics_news(html: str) -> list[dict[str, str]]:
    """PIC/S 뉴스 목록 — 글마다 `span.date_listing`(월 단위)과 `h2` 제목. 글별 주소는 없다."""
    out = []
    for m in re.finditer(r'<span class="date_listing">\s*([A-Za-z]+)\s+(\d{4})\s*</span>\s*<h2[^>]*>(.*?)</h2>',
                         html, re.S):
        mon = _EN_MONTHS.get(m.group(1).lower())
        title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(3))).strip()
        if mon and title:
            out.append({"month": f"{m.group(2)}-{mon:02d}", "title": title})
    return out


def pics_news_docs(rows: list[dict[str, str]], rss_titles: set[str], start: date, end: date) -> list[SourceDoc]:
    """창과 겹치는 달의 글 중 RSS 제목에 없는 것. 주소가 없어 뉴스 목록 주소와 그 달 첫날(창 시작 이전이면 창 시작)을 쓴다."""
    import collect_intake as ci
    docs = []
    for r in rows:
        first = date.fromisoformat(r["month"] + "-01")
        last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        if last < start or first > end or _norm_title(r["title"]) in rss_titles:
            continue
        day = max(first, start).isoformat()
        docs.append(SourceDoc(document_id=ci._stable_doc_id(ci.SOURCE_PICS, r["title"], PICS_NEWS_URL, day),
                              url=PICS_NEWS_URL, title=r["title"], published=day))
    return docs


def fetch_pics(start: date, end: date, *, get_html: Callable[[str], str] | None = None) -> FetchOutcome:
    """PIC/S — RSS + (ENABLE_PICS_NEWS_RECONCILE) 공식 뉴스 목록. 목록 실패·0건은 확인 못 함."""
    import collect_intake as ci
    from grm_common import env_flag
    out = fetch_rss_spec(ci._PICS_FEED_SPEC, start, end)
    if not env_flag("ENABLE_PICS_NEWS_RECONCILE") or out.error:
        return out
    try:
        rows = parse_pics_news((get_html or _list_html)(f"{PICS_NEWS_URL}?dateselect={end.year}"))
        if start.year != end.year:
            rows += parse_pics_news((get_html or _list_html)(f"{PICS_NEWS_URL}?dateselect={start.year}"))
        if not rows:
            raise SourceFetchError("PIC/S 뉴스 목록에서 글을 하나도 못 읽음(구조 변경 의심)")
    except Exception as exc:  # noqa: BLE001
        out.partial = True
        out.notes.append(f"PIC/S 뉴스 목록 확인 못 함(RSS 만 대조): {str(exc)[:160]}")
        return out
    rss_titles = {_norm_title(t) for t in _pics_rss_titles()}
    extra = pics_news_docs(rows, rss_titles, start, end)
    out.docs = _dedupe(out.docs + extra)
    if extra:
        out.notes.append(f"RSS 에 없는 PIC/S 뉴스 목록 글 {len(extra)}건을 원천에 더함")
    return out


def _pics_rss_titles() -> set[str]:
    """RSS 전체(창 무관) 제목 — 창 밖 날짜로 실린 같은 글을 RSS 밖으로 잘못 세지 않게."""
    import collect_intake as ci
    root = ci.http_get_xml(ci.PICS_RSS_URL)
    return {(el.findtext("title") or "").strip() for el in root.iter("item")}


def parse_ispe_list(html: str) -> list[dict[str, str]]:
    """ISPE iSpeak 목록 — 글 주소(/pharmaceutical-engineering/ispeak/<slug>)와 그 뒤 첫 날짜(YYYY-MM-DD)."""
    out, seen = [], set()
    for m in re.finditer(r'href="(/pharmaceutical-engineering/ispeak/[a-z0-9-]+)"', html):
        href = m.group(1)
        if href in seen:
            continue
        seen.add(href)
        d = re.search(r"(20\d\d-\d\d-\d\d)", html[m.end():m.end() + 2500])
        out.append({"url": "https://ispe.org" + href, "date": d.group(1) if d else ""})
    return out


def ispe_list_docs(start: date, rss_urls: set[str], *, get_html: Callable[[str], str] | None = None,
                   max_pages: int = ISPE_LIST_MAX_PAGES) -> tuple[list[SourceDoc], bool, list[str]]:
    """창 시작 전 글이 나올 때까지 목록을 넘긴다. 반환 (RSS 밖 글, partial, 메모)."""
    import collect_intake as ci
    from grm_common import canonical_url_key
    get = get_html or _list_html
    docs: list[SourceDoc] = []
    for page in range(max_pages):
        rows = parse_ispe_list(get(f"{ISPE_LIST_URL}?page={page}"))
        if page == 0 and not rows:
            raise SourceFetchError("ISPE 목록 첫 쪽에서 글을 하나도 못 읽음(구조 변경 의심)")
        for r in rows:
            if not r["date"] or r["date"] < start.isoformat():
                continue
            if canonical_url_key("ISPE", r["url"]) in rss_urls:
                continue
            title = r["url"].rsplit("/", 1)[-1].replace("-", " ")
            docs.append(SourceDoc(document_id=ci._stable_doc_id(ci.SOURCE_ISPE, title, r["url"], r["date"]),
                                  url=r["url"], title=title, published=r["date"], url_match=True))
        dated = [r["date"] for r in rows if r["date"]]
        if not rows or (dated and min(dated) < start.isoformat()):
            return docs, False, []
    return docs, True, [f"ISPE 목록 {max_pages}쪽 안에 창 시작까지 못 닿음 — 전수 아님"]


def fetch_ispe(start: date, end: date) -> FetchOutcome:
    """ISPE — RSS + (ENABLE_ISPE_LIST_RECONCILE) iSpeak 목록. 목록 실패·0건·쪽 한도는 확인 못 함.

    목록 글에는 본문이 없어 수집기 관련성 규칙을 다시 돌리지 않는다 — 예전에 본 글은 장부 주소로 알아본다."""
    import collect_intake as ci
    from grm_common import canonical_url_key, env_flag
    out = fetch_rss_spec(ci._ISPE_FEED_SPEC, start, end)
    if not env_flag("ENABLE_ISPE_LIST_RECONCILE") or out.error:
        return out
    rss_urls = {canonical_url_key("ISPE", d.url) for d in out.docs if d.url}
    try:
        extra, partial, notes = ispe_list_docs(start, rss_urls)
    except Exception as exc:  # noqa: BLE001
        out.partial = True
        out.notes.append(f"ISPE 목록 확인 못 함(RSS 만 대조): {str(exc)[:160]}")
        return out
    extra = [d for d in extra if d.published <= end.isoformat()]
    out.docs = _dedupe(out.docs + extra)
    out.partial = out.partial or partial
    out.notes += notes
    if extra:
        out.notes.append(f"RSS 에 없는 ISPE 목록 글 {len(extra)}건을 원천에 더함")
    return out


def fetch_mhra_gmp_ncr(start: date, end: date) -> FetchOutcome:
    """MHRA GMDP 비준수 성명서 전체 목록 → 상세(발행일) → 창. 클라이언트·키 식(`report_no or slug`)은 수집기 것.

    수집기에는 관련성 필터가 없다(비준수 성명서는 전건 수집). 상세 실패는 수집기가 조용히 건너뛰는 지점이라
    여기서는 점검일로 창을 판정해 목록에 남긴다 — 수집되지 않았으면 놓침으로 드러난다."""
    from mhra_gmdp_client import MHRAGmpError, MHRAGmpNCRClient
    client = MHRAGmpNCRClient()
    try:
        records = client.list_noncompliant()
    except MHRAGmpError as exc:
        raise SourceFetchError(safe_error(exc)) from None
    docs: list[SourceDoc] = []
    notes: list[str] = []
    detail_failed = 0
    for rec in records:
        key = rec.report_no or rec.slug
        if not key:
            continue
        try:
            client.fetch_detail(rec)
        except Exception:  # noqa: BLE001 — 상세 실패는 점검일로 창 판정
            detail_failed += 1
        date_iso = rec.issue_date or rec.inspection_date or ""
        if not in_window(date_iso, start, end):
            continue
        docs.append(SourceDoc(document_id=key, url=rec.detail_url,
                              title=getattr(rec, "manufacturer", "") or key, published=date_iso))
    notes.append(f"비준수 목록 전체 {len(records)}건")
    if detail_failed:
        notes.append(f"상세 실패 {detail_failed}건은 점검일로 창 판정")
    return FetchOutcome(docs=_dedupe(docs), notes=notes)


def fetch_eu_gmp_ncr(start: date, end: date) -> FetchOutcome:
    """EudraGMDP 비준수 보고서 — 서버 측 발행일 창 검색(`list_window`) 결과 전부. 키 = doc_ref(수집기와 같다)."""
    from eudragmdp_client import EudraGMDPClient, EudraGMDPError
    try:
        records = EudraGMDPClient().list_window(start.isoformat(), end.isoformat())
    except EudraGMDPError as exc:
        raise SourceFetchError(safe_error(exc)) from None
    docs = [SourceDoc(document_id=r.doc_ref, url="", title=r.site_name or r.report_no,
                      published=r.issue_date or "")
            for r in records if r.doc_ref]
    return FetchOutcome(docs=_dedupe(docs))


# HC 피드는 의약품과 무관한 부처 공지도 함께 싣는다. 그중 **명백히 비의약품인 기관**만 대조 목록에서 뺀다.
# 왜: 피드에 '며칠 전 날짜'로 소급 게시된 레코드가 수집기 조회와 대조 조회 사이(수 분)에 올라오면, 수집기가
# 아직 제외 장부에 못 남긴 상태라 '놓침'으로 세진다(12-07 Transport Canada 차량 리콜 6건 오경보, #2126).
# 범위를 좁히지 않도록: 수집기의 허용 목록(`_record_in_scope`)을 쓰지 않고 **거부 목록**만 쓴다 — 모르는
# 기관·빈 기관·Medical devices·HC 등은 그대로 센다. 거부 기관이라도 Category 에 의약품/건강제품 낌새가
# 있으면(CFIA 'Drugs', 소비재 'Chemicals - Drugs'·'Natural health products' 등) 센다(애매하면 포함).
HC_NON_DRUG_ORGS = frozenset({"tc", "cfia", "consumer product safety"})
_HC_HEALTH_CATEGORY_HINTS = ("drug", "health", "vaccin", "biolog", "radiopharm", "pharm", "medic")


def hc_record_is_non_drug(rec: dict[str, Any]) -> bool:
    """대조에서 빼도 되는 명백한 비의약품 레코드인가(차량·식품·일반 소비재). 애매하면 False(센다)."""
    import collect_hc as hc
    if hc._text(rec, "Organization").strip().lower() not in HC_NON_DRUG_ORGS:
        return False
    category = hc._text(rec, "Category").lower()
    return not any(h in category for h in _HC_HEALTH_CATEGORY_HINTS)


def hc_docs_from_records(records: Iterable[Any], start: date,
                         end: date) -> tuple[list[SourceDoc], int, int]:
    """HC 회수 오픈데이터 레코드 → 창 안 문서(피드 'Last updated' 기준 — 수집기 창과 같다).

    수집기의 기관·Category 범위 규칙과 정정 건너뛰기는 **적용하지 않는다**(제외 장부가 설명한다).
    예외는 `hc_record_is_non_drug`(차량·식품·소비재 기관의 비의약품 레코드)뿐 — 개수만 돌려준다.
    NID 가 없는 레코드는 키가 없어 세지 않는다(수집기도 장부에 못 남긴다) — 개수만 돌려준다.
    돌려주는 값: (문서, NID 없음 건수, 비의약품 제외 건수)."""
    import collect_hc as hc
    docs: list[SourceDoc] = []
    no_nid = 0
    non_drug = 0
    for rec in records:
        if not isinstance(rec, dict):
            continue
        feed_date = hc._feed_date(rec)
        if not in_window(feed_date, start, end):
            continue
        if hc_record_is_non_drug(rec):
            non_drug += 1
            continue
        nid = hc._text(rec, "NID")
        if not nid:
            no_nid += 1
            continue
        rel = hc._text(rec, "URL")
        url = urllib.parse.urljoin(hc.HC_BASE, rel) if rel else hc.HC_BASE
        docs.append(SourceDoc(document_id=f"hc-{nid}", url=url, title=hc._text(rec, "Title"),
                              published=feed_date))
    return _dedupe(docs), no_nid, non_drug


def fetch_hc_recall(start: date, end: date) -> FetchOutcome:
    """Health Canada 회수·안전 경고 오픈데이터(JSON 배열 한 벌) 전체 → 창.

    ★HC **실사**(drug-inspections.canada.ca, `Health Canada Inspection`)는 대상이 아니다 — Health Canada 가
    사이버보안 우려로 실사 DB(DHPID)를 내려 2026-10-31 부터 누구에게도 응답하지 않는다(공식 안내 페이지
    공지, 복구 예정일 없음 — "새 도메인 이전 중"이라던 예전 판정은 오판이었다). 중단·복구 감시는
    hc_inspection_migration_check.py 가 맡는다. 원천 목록 자체를 못 받는 동안은 대조할 수 없어 넣지 않았다.
    복구되면 추가한다."""
    import collect_hc as hc
    from grm_common import http_get_json
    try:
        data = http_get_json(hc.HC_OPENDATA_URL, timeout=60, retries=2)
    except Exception as exc:  # noqa: BLE001
        raise SourceFetchError(safe_error(exc)) from None
    if not isinstance(data, list) or not data:
        raise SourceFetchError("HC 오픈데이터 형식 이상(배열 아님/0레코드)")
    docs, no_nid, non_drug = hc_docs_from_records(data, start, end)
    notes = [f"피드 전체 {len(data)}레코드"]
    if non_drug:
        notes.append(f"창 안 비의약품 기관(차량·식품·소비재) {non_drug}건은 대조에서 뺐다")
    if no_nid:
        notes.append(f"NID 없는 창 안 레코드 {no_nid}건은 키가 없어 세지 않았다")
    return FetchOutcome(docs=docs, notes=notes)


def fetch_ich(start: date, end: date) -> FetchOutcome:
    """ICH 가이드라인·의견수렴 페이지 3개의 **현재 전체 목록**(스냅샷). 창은 쓰지 않는다.

    ICH 는 게시일이 없는 정적 카탈로그라 '창 안 문서'가 없다. 수집기의 섹션 제목 추출
    (`_candidate_titles`)은 관련성 필터가 아니라 목록 파서 자체라 그대로 쓴다(파서를 따로 만들면 키가
    갈라진다). 우리 쪽은 수집기의 스냅샷 dedup 과 같은 3년 창으로 읽는다."""
    import collect_ich as ich
    docs: list[SourceDoc] = []
    notes: list[str] = []
    failed_required: list[str] = []
    for slug, type_or_class, required in ich.ICH_PAGES:
        try:
            html_text = ich._get_html(ich.ADMIN_BASE + slug)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{slug}: {safe_error(exc)}")
            if required:
                failed_required.append(slug)
            continue
        titles = ich._candidate_titles(ich._text_blocks(html_text))
        if required and not titles:
            failed_required.append(slug)
            notes.append(f"{slug}: 섹션 0건 — 구조 변경 의심")
        for title in titles:
            headline = title if type_or_class == ich.TYPE_ICH_GUIDELINE else f"[Public Consultation] {title}"
            docs.append(SourceDoc(document_id=ich._document_id(slug, title), url=ich.PUBLIC_BASE + slug,
                                  title=headline, published=""))
    if len(failed_required) == sum(1 for _s, _t, r in ich.ICH_PAGES if r):
        raise SourceFetchError("; ".join(notes)[:300] or "ICH 핵심 페이지 전부 실패")
    return FetchOutcome(docs=_dedupe(docs), partial=bool(failed_required), notes=notes)


def who_rss_docs_from_root(root: Any, start: date, end: date) -> tuple[list[SourceDoc], int]:
    """WHO PQ RSS 루트 → 창 안 문서. 필드 해석·키(`_stable_doc_id(WHO, 제목, 링크, 날짜)`)는 `_collect_rss` 와 같다.

    수집기의 범위 밖 프로그램 제외(`_excluded`)는 적용하지 않는다 — 제외 장부(`out_of_scope_program`)가 설명한다."""
    import collect_intake as ci
    import collect_who as who
    rss_items = ci._rss2_items_from_root(root)
    use_atom = not rss_items
    nodes = ci._atom_entries_from_root(root) if use_atom else rss_items
    docs: list[SourceDoc] = []
    undated = 0
    for node in nodes:
        if use_atom:
            title = ci._atom_text(node, "title")
            link = ci._atom_link(node)
            pub = ci._atom_text(node, "updated") or ci._atom_text(node, "published")
            date_iso = ci._parse_atom_date(pub) if pub else ""
        else:
            title = ci._rss_text(node.find("title"))
            link = ci._rss_text(node.find("link"))
            pub = ci._rss_text(node.find("pubDate")) or ci._rss_text(node.find("pubdate"))
            date_iso = ci._parse_rss2_date(pub) if pub else ""
        title = who._clean(title)
        if not title:
            continue
        if not date_iso:
            undated += 1
            continue
        if not in_window(date_iso, start, end):
            continue
        docs.append(SourceDoc(document_id=ci._stable_doc_id(ci.SOURCE_WHO, title, link, date_iso),
                              url=link, title=title, published=date_iso))
    return _dedupe(docs), undated


def _who_rss_keys(root: Any) -> tuple[set[str], set[str]]:
    """RSS 피드 **전체**(창 무관)의 (주소 키, 제목 키) — 뉴스 목록 항목이 이미 RSS 에 있는지 볼 때 쓴다.
    날짜가 달라도 같은 글이면 RSS 쪽 문서 하나로만 센다(목록 게시일과 RSS pubDate 가 어긋나는 헛경보 방지)."""
    import collect_intake as ci
    import collect_who as who
    rss_items = ci._rss2_items_from_root(root)
    use_atom = not rss_items
    nodes = ci._atom_entries_from_root(root) if use_atom else rss_items
    urls: set[str] = set()
    titles: set[str] = set()
    for node in nodes:
        if use_atom:
            title, link = ci._atom_text(node, "title"), ci._atom_link(node)
        else:
            title, link = ci._rss_text(node.find("title")), ci._rss_text(node.find("link"))
        if link:
            urls.add(_who_url_key(link))
        t = _who_title_key(who._clean(title))
        if t:
            titles.add(t)
    return urls, titles


def _who_url_key(url: str) -> str:
    return urllib.parse.urlsplit(url.strip()).path.rstrip("/").lower()


def _who_title_key(title: str) -> str:
    return " ".join(re.sub(r"[^0-9a-z]+", " ", (title or "").lower()).split())


def who_news_page_docs(
    rows: Iterable[dict[str, str]], rss_urls: set[str], rss_titles: set[str], start: date, end: date,
) -> tuple[list[SourceDoc], dict[str, int], int]:
    """PQ 뉴스 목록 항목 중 **RSS 에 없는** 창 안 글 → (원천 문서, 규칙상 제외 사유별 건수, 게시일 없음 건수).

    수집기가 RSS 로 봤다면 했을 판정을 그대로 한다: 범위 밖 프로그램(`collect_who._excluded`)이면 문서로
    세지 않고 사유(`out_of_scope_program`)로 따로 센다 — 장부에 없는 게 당연하므로 놓침이 아니다. 키는
    수집기 식(`_stable_doc_id(WHO, 제목, 주소, 날짜)`) 그대로라, 수집기가 같은 글을 받게 되면 그대로 맞는다.
    게시일을 못 읽은 글은 창 판정이 불가능해 놓침으로 세지 않는다(undated)."""
    import collect_intake as ci
    import collect_who as who
    docs: list[SourceDoc] = []
    rule_excluded: dict[str, int] = {}
    undated = 0
    for r in rows:
        if _who_url_key(r["url"]) in rss_urls or _who_title_key(r["title"]) in rss_titles:
            continue
        if not r.get("date_iso"):
            undated += 1
            continue
        if not in_window(r["date_iso"], start, end):
            continue
        if who._excluded(r.get("blob") or r["title"], r["title"]):
            rule_excluded["out_of_scope_program"] = rule_excluded.get("out_of_scope_program", 0) + 1
            continue
        docs.append(SourceDoc(document_id=ci._stable_doc_id(ci.SOURCE_WHO, r["title"], r["url"], r["date_iso"]),
                              url=r["url"], title=r["title"], published=r["date_iso"], url_match=True))
    return _dedupe(docs), rule_excluded, undated


def fetch_who_rss(start: date, end: date) -> FetchOutcome:
    """WHO 사전적격심사(PQ) — RSS 창 안 전부 + (ENABLE_WHO_PQ_NEWS_RECONCILE) RSS 밖 뉴스 목록 글.

    RSS 는 최근 10건만 싣고 그 10건이 몇 달에 걸쳐 있어, 수집기와 같은 RSS 만 원천으로 보면 피드가 싣지 않은
    공지(제품·API 사전적격 등)를 놓침으로 못 본다. 뉴스 목록은 RSS 와 독립된 공식 목록이다. 목록을 못 받거나
    쪽 한도 안에서 창 시작까지 못 닿으면 partial — 그 창은 '확인 못 함'이다(0건으로 단정하지 않는다)."""
    import collect_who as who
    from grm_common import env_flag, http_get_xml
    try:
        root = http_get_xml(who.WHO_RSS_URL)
    except Exception as exc:  # noqa: BLE001
        raise SourceFetchError(safe_error(exc)) from None
    docs, undated = who_rss_docs_from_root(root, start, end)
    if not env_flag("ENABLE_WHO_PQ_NEWS_RECONCILE"):
        return FetchOutcome(docs=docs, undated=undated)
    notes: list[str] = []
    try:
        rows, complete = who.fetch_pq_news(start)
    except Exception as exc:  # noqa: BLE001
        return FetchOutcome(docs=docs, undated=undated, partial=True,
                            notes=[f"PQ 뉴스 목록 확인 못 함(RSS 만 대조): {safe_error(exc)}"[:300]])
    rss_urls, rss_titles = _who_rss_keys(root)
    extra, rule_excluded, page_undated = who_news_page_docs(rows, rss_urls, rss_titles, start, end)
    partial = not complete
    if partial:
        notes.append(f"PQ 뉴스 목록 {who.WHO_PQ_NEWS_MAX_PAGES}쪽 안에서 창 시작까지 못 닿음 — 이 창은 전수 아님")
    if extra:
        notes.append(f"RSS 에 없는 뉴스 목록 글 {len(extra)}건을 원천에 더함")
    for reason, n in sorted(rule_excluded.items()):
        notes.append(f"RSS 밖 뉴스 목록 글 중 수집기 규칙상 제외 대상 {n}건({reason})")
    return FetchOutcome(docs=_dedupe(docs + extra), undated=undated + page_undated,
                        partial=partial, notes=notes, rule_excluded=rule_excluded)


# EMA 공식 데이터 내보내기(JSON, 하루 여러 번 갱신) — RSS 4개와 독립된 원천.
# https://www.ema.europa.eu/en/about-us/about-website/download-website-data-json-data-format
EMA_NEWS_JSON_URL = "https://www.ema.europa.eu/en/documents/report/news-json-report_en.json"
EMA_DOCS_JSON_URL = ("https://www.ema.europa.eu/en/documents/report/"
                     "documents-output-non_epar_documents_json-report_en.json")
# RSS 피드(scientific-guidelines·regulatory-and-procedural-guideline)와 1:1 로 맞는 문서 유형만 본다.
# inspections 피드는 페이지 갱신·여러 유형이 섞여 1:1 목록이 없다 → 대조 메모에 '확인 못 함'으로 남긴다.
EMA_DOC_TYPES = frozenset({"scientific-guideline", "regulatory-procedural-guideline"})


def _ema_json_rows(url: str, *, timeout: int = 120) -> list[dict[str, Any]]:
    resp = requests.get(url, timeout=timeout, headers={"User-Agent": _UA, "Accept": "application/json"})
    resp.raise_for_status()
    data = json.loads(resp.content.decode("utf-8-sig"))
    rows = data.get("data") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows:
        raise SourceFetchError("EMA JSON 형식이 바뀌었다(행 배열 없음)")
    return [r for r in rows if isinstance(r, dict)]


def _ema_date(value: Any) -> str:
    """'11/12/2026' 또는 '2026-12-11T…Z' → '2026-12-11'. 못 읽으면 ''."""
    v = str(value or "").strip()
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", v)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.match(r"(\d{4}-\d{2}-\d{2})", v)
    return m.group(1) if m else ""


def ema_json_docs(news: Iterable[dict[str, Any]], documents: Iterable[dict[str, Any]],
                  rss_urls: set[str], start: date, end: date) -> tuple[list[SourceDoc], int]:
    """EMA JSON 행 중 **RSS 피드에 없는** 창 안(최초 게시일) 뉴스·지침 문서 → (원천 문서, 날짜 없음).

    키는 수집기 식(`_stable_doc_id(EMA, 제목, 주소, 날짜)`). 같은 글을 예전에 RSS 로 받았다면 게시일·제목 표기가
    달라 키가 어긋날 수 있어 url_match 로 둔다(정본·장부의 정규화 주소가 같으면 수집됨·제외)."""
    import collect_intake as ci
    docs: list[SourceDoc] = []
    undated = 0
    rows = [(r.get("title"), r.get("news_url"), r.get("first_published_date")) for r in news]
    rows += [(r.get("name"), r.get("document_url"), r.get("first_published_date"))
             for r in documents if str(r.get("type") or "") in EMA_DOC_TYPES]
    for title, url, published in rows:
        title, url = " ".join(str(title or "").split()), str(url or "").strip()
        if not title or not url:
            continue
        date_iso = _ema_date(published)
        if not date_iso:
            undated += 1
            continue
        if not in_window(date_iso, start, end) or _ema_url_key(url) in rss_urls:
            continue
        docs.append(SourceDoc(document_id=ci._stable_doc_id(ci.SOURCE_EMA, title, url, date_iso),
                              url=url, title=title, published=date_iso, url_match=True))
    return _dedupe(docs), undated


def _ema_url_key(url: str) -> str:
    """RSS 는 같은 문서를 `/system/files/documents/<유형>/<이름>-en.pdf` 로도 준다 — 두 표기를 한 키로."""
    path = urllib.parse.urlsplit(url.strip()).path.lower().rstrip("/")
    path = path.replace("/system/files/documents/", "/en/documents/")
    return re.sub(r"[-_]en\.pdf$", "_en.pdf", path)


def fetch_ema(start: date, end: date) -> FetchOutcome:
    """EMA RSS 4개 + (ENABLE_EMA_JSON_RECONCILE) RSS 에 없는 공식 JSON 뉴스·지침 문서.

    EMA news RSS 는 게시된 뉴스 일부를 싣지 않는다(12-22 실측: 28일 뉴스 18건 중 2건 미게재). JSON 을 못 받으면
    partial — 그 날은 RSS 만 대조한 것이다(확인 못 함). inspections 피드는 1:1 목록이 없어 늘 RSS 만 본다."""
    import collect_intake as ci
    from grm_common import env_flag
    rss = fetch_rss_spec(ci._EMA_FEED_SPEC, start, end)
    if not env_flag("ENABLE_EMA_JSON_RECONCILE"):
        return rss
    notes = list(rss.notes)
    try:
        news = _ema_json_rows(EMA_NEWS_JSON_URL)
        documents = _ema_json_rows(EMA_DOCS_JSON_URL)
        for name, rows, fld in (("뉴스", news, "news_url"), ("문서", documents, "document_url")):
            if not any(r.get(fld) and _ema_date(r.get("first_published_date")) for r in rows):
                # 행은 있는데 주소·게시일 칸을 하나도 못 읽음 = 형식 변경 — 0건을 '빠짐 없음'으로 읽지 않는다.
                raise SourceFetchError(f"EMA {name} JSON 의 {fld}·first_published_date 를 못 읽음(형식 변경 의심)")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"EMA 공식 JSON 확인 못 함(RSS 만 대조): {safe_error(exc)}"[:300])
        return FetchOutcome(docs=rss.docs, partial=True, notes=notes, undated=rss.undated)
    rss_urls = {_ema_url_key(d.url) for d in rss.docs if d.url} | _ema_rss_all_urls()
    extra, undated = ema_json_docs(news, documents, rss_urls, start, end)
    if extra:
        notes.append(f"RSS 에 없는 EMA 공식 JSON 뉴스·지침 {len(extra)}건을 원천에 더함")
    notes.append("EMA inspections 피드는 1:1 공식 목록이 없어 RSS 만 대조")
    return FetchOutcome(docs=_dedupe(list(rss.docs) + extra), partial=rss.partial, notes=notes,
                        undated=rss.undated + undated)


def _ema_rss_all_urls() -> set[str]:
    """EMA RSS 4개 피드의 **전체** 항목 주소(창 무관). 창 밖 날짜로 RSS 에 있는 글을 JSON 쪽에서 다시 세지 않게."""
    import collect_intake as ci
    from grm_common import http_get_xml
    out: set[str] = set()
    for _name, url in ci.EMA_RSS_FEEDS.items():
        try:
            root = http_get_xml(url)
        except Exception:  # noqa: BLE001 — fetch_rss_spec 가 이미 실패를 partial 로 적었다
            continue
        for el in ci._rss2_items_from_root(root):
            link = ci._rss_text(el.find("link"))
            if link:
                out.add(_ema_url_key(link))
    return out


def fetch_who_inspections(start: date, end: date) -> FetchOutcome:
    """WHO 공개 실사 보고서(WHOPIR)·우려 공지(NOC)의 **현재 전체 목록**(스냅샷) — 창은 쓰지 않는다.

    두 채널은 수집기에도 창·관련성 필터가 없다(매 실행 전체 목록을 받아 3년 dedup 으로 거른다). 그래서
    수집기의 목록 함수(`_collect_whopir`·`_collect_noc`)를 그대로 부른다 — 키 식이 갈라질 여지가 없다.
    WHOPIR PDF 본문(ENABLE_WHOPIR_EXCERPT)은 이 잡에서 켜지 않으므로 목록 페이지만 받는다."""
    import collect_who as who
    docs: list[SourceDoc] = []
    notes: list[str] = []
    errors: list[str] = []
    for label, fn in (("WHOPIR", who._collect_whopir), ("NOC", who._collect_noc)):
        try:
            items, err = fn(end)
        except Exception as exc:  # noqa: BLE001
            items, err = [], safe_error(exc)
        if err:
            errors.append(label)
            notes.append(f"{label}: {str(err)[:150]}")
        for it in items:
            docs.append(SourceDoc(document_id=it.document_id, url=it.official_url,
                                  title=it.headline, published=it.date_iso or ""))
        notes.append(f"{label} 목록 {len(items)}건")
    if len(errors) == 2:
        raise SourceFetchError("; ".join(notes)[:300])
    return FetchOutcome(docs=_dedupe(docs), partial=bool(errors), notes=notes)


def _datago_docs(module: Any, endpoint: str, start: date, end: date, *,
                 extra_params: dict[str, str] | None, title_fields: tuple[str, ...],
                 item_key_field: str = "", firm_field: str = "") -> FetchOutcome:
    """data.go.kr 페이지 API(식약처 회수·행정처분) 전 페이지 → 창. 페이지 반복기·키·날짜 식은 수집기 모듈 것."""
    from grm_common import DatagoPageError, datago_paginate, http_get_json
    key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
    if not key:
        raise SourceFetchError("DATA_GO_KR_SERVICE_KEY 미설정")
    paginator = datago_paginate(endpoint, service_key=key, extract=module._extract_items,
                                http_get=http_get_json, max_pages=module.MAX_PAGES,
                                page_size=module.PAGE_SIZE, extra_params=extra_params)
    docs: list[SourceDoc] = []
    notes: list[str] = []
    partial = False
    undated = 0
    received = 0
    items_index: dict[str, str] = {}
    firms_index: dict[str, str] = {}
    try:
        for raw_items, _masked in paginator:
            received += len(raw_items)
            for raw in raw_items:
                if item_key_field:   # 창·날짜 필터 **전** — 반대 방향은 원천 전체와 맞춘다
                    items_index[module._document_id(raw)] = module._text(raw, item_key_field)
                    if firm_field:
                        firms_index[module._document_id(raw)] = module._text(raw, firm_field)
                date_iso = module._item_date(raw)
                if not date_iso:
                    undated += 1
                    continue
                if not in_window(date_iso, start, end):
                    continue
                title = next((module._text(raw, f) for f in title_fields if module._text(raw, f)), "")
                docs.append(SourceDoc(document_id=module._document_id(raw), url=module.DATASET_URL,
                                      title=title, published=date_iso))
    except DatagoPageError as exc:
        if not docs:
            raise SourceFetchError(safe_error(exc)) from None
        partial = True
        notes.append(f"페이지 {getattr(exc, 'page_no', '?')} 실패 — 목록이 전수가 아니다")
    except Exception as exc:  # noqa: BLE001
        raise SourceFetchError(safe_error(exc)) from None
    if getattr(paginator, "truncated", False):
        partial = True
        notes.append(f"페이지 상한({module.MAX_PAGES}) 도달 — 전체 {getattr(paginator, 'total_count', '?')}건 중 일부만 봤다")
    total = getattr(paginator, "total_count", None)
    return FetchOutcome(docs=_dedupe(docs), partial=partial, notes=notes, undated=undated,
                        source_total=total if isinstance(total, int) else None, source_received=received,
                        source_items=items_index if item_key_field else None,
                        source_firms=firms_index if (item_key_field and firm_field) else None)


def fetch_mfds_recall(start: date, end: date) -> FetchOutcome:
    """식약처 의약품 회수·판매중지(data.go.kr). 수집기에는 관련성 필터가 없다(품명 결측만 장부에 남긴다)."""
    import collect_mfds_recall as m
    return _datago_docs(m, m.RECALL_API_ENDPOINT, start, end, extra_params=None,
                        title_fields=("PRDUCT", "ENTRPS"), item_key_field="ITEM_SEQ",
                        firm_field="ENTRPS")


def fetch_mfds_admin(start: date, end: date) -> FetchOutcome:
    """식약처 행정처분(data.go.kr, order=Y 는 수집기와 같다). `_is_collectable` 거부분은 제외 장부가 설명한다."""
    import collect_mfds_admin_action as m
    return _datago_docs(m, m.ADMIN_API_ENDPOINT, start, end, extra_params={"order": "Y"},
                        title_fields=("ITEM_NAME", "ADM_DISPS_NAME", "ENTP_NAME"))


GMP_LIST_DELAY_SECONDS = 1.0   # nedrug 쪽 사이 간격 — 수집기·재수집 CLI 와 같은 원천 예의


def fetch_mfds_gmp_inspection(start: date, end: date, *, sleep: Callable[[float], None] | None = None
                              ) -> FetchOutcome:
    """식약처 GMP 실사 목록(nedrug CCBBD03) → 등록일 창 안 문서. **첨부는 받지 않는다**(목록 쪽만).

    목록 요청·행 해석·창 판정·문서 키는 수집기 `collect_mfds_gmp_inspection` 의 함수 그대로다(키가 갈라지지
    않게). 수집기의 의료용 가스 제외 규칙(`_is_medical_gas_gmp_noise`)은 제외 장부에 연결돼 있지 않아
    여기서도 같은 함수로 뺀다 — 빼지 않으면 의도적 제외가 매일 놓침으로 찍힌다. nedrug 는 해외 IP 를
    막으므로 `MFDS_HTTP_PROXY`(KR egress)가 있어야 한다(수집기 `_get_bytes` 가 그대로 태운다)."""
    import time as _time

    import collect_mfds_gmp_inspection as g
    sleep = sleep or _time.sleep
    docs: list[SourceDoc] = []
    notes: list[str] = []
    excluded = 0
    page_no = 1
    partial = False
    while page_no <= g.MAX_PAGES:
        if page_no > 1:
            sleep(GMP_LIST_DELAY_SECONDS)
        try:
            html_text = g._get_bytes(g._request_url(page_no), timeout=30,
                                     accept="text/html,application/xhtml+xml").decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            if not docs and page_no == 1:
                raise SourceFetchError(safe_error(exc)) from None
            partial = True
            notes.append(f"쪽 {page_no} 실패 — 목록이 전수가 아니다: {safe_error(exc)}")
            break
        rows = g._parse_rows(html_text)
        if not rows:
            if page_no == 1:
                raise SourceFetchError("GMP 실사 목록 행 0건 — 구조 변경 의심")
            break
        page_dates: list[str] = []
        for raw in rows:
            date_iso = g._parse_date(raw.get("registered_date", ""))
            if date_iso:
                page_dates.append(date_iso)
            if not in_window(date_iso, start, end):
                continue
            if g._is_medical_gas_gmp_noise(raw):
                excluded += 1
                continue
            doc_id = raw.get("doc_id", "").strip()
            if not doc_id:
                continue
            docs.append(SourceDoc(document_id=f"gmpinspect-{doc_id}", url=g._download_url(doc_id),
                                  title=f"[GMP실사] {raw.get('manufacturer', '').strip()}",
                                  published=date_iso))
        if page_dates and max(page_dates) < start.isoformat():
            break
        page_no += 1
    else:
        partial = True
        notes.append(f"쪽 상한({g.MAX_PAGES}) 도달 — 창 시작일까지 못 내려갔다")
    if excluded:
        notes.append(f"의료용 가스 제외 규칙 {excluded}건(수집기와 같은 함수)")
    return FetchOutcome(docs=_dedupe(docs), partial=partial, notes=notes)


FETCHERS: dict[str, Callable[[date, date], FetchOutcome]] = {
    "fda483": fetch_fda483, "wl": fetch_wl, "recall": fetch_recall,
    "mfds_rss": fetch_mfds_rss, "fr": fetch_fr,
    "ema": _rss_fetcher("_EMA_FEED_SPEC"), "mhra_blog": _rss_fetcher("_MHRA_FEED_SPEC"),
    "mhra_alert": _rss_fetcher("_MHRA_ALERT_FEED_SPEC"), "pics": _rss_fetcher("_PICS_FEED_SPEC"),
    "eca": fetch_eca, "ispe": _rss_fetcher("_ISPE_FEED_SPEC"),
    "mhra_ncr": fetch_mhra_gmp_ncr, "eu_ncr": fetch_eu_gmp_ncr,
    "ich": fetch_ich, "who_rss": fetch_who_rss, "who_insp": fetch_who_inspections,
    "hc_recall": fetch_hc_recall, "mfds_recall": fetch_mfds_recall, "mfds_admin": fetch_mfds_admin,
    "mfds_gmp": fetch_mfds_gmp_inspection,
}
# MHRA 경보는 atom + GOV.UK 검색 API(독립 목록) — 표의 RSS 전용 항목을 여기서 덮어쓴다.
FETCHERS["mhra_alert"] = fetch_mhra_alert
# EMA 는 RSS + 공식 JSON(fetch_ema). 위 표의 RSS 전용 항목을 덮어쓴다 — 표 줄은 다른 소스 PR 과 겹치지 않게 그대로 둔다.
FETCHERS["ema"] = fetch_ema
# PIC/S·ISPE 는 RSS + 공식 목록(뉴스 목록·iSpeak 목록).
FETCHERS["pics"] = fetch_pics
FETCHERS["ispe"] = fetch_ispe


def fetch_all(specs: Iterable[SourceSpec], windows: dict[str, tuple[date, date]],
              fetchers: dict[str, Callable[[date, date], FetchOutcome]] | None = None,
              env: dict[str, str] | None = None) -> dict[str, FetchOutcome]:
    """소스별로 목록을 받는다. 한 소스의 실패가 다른 소스를 막지 않는다(graceful)."""
    fetchers = fetchers or FETCHERS
    env = os.environ if env is None else env
    out: dict[str, FetchOutcome] = {}
    for spec in specs:
        if spec.flag and not _flag(env, spec.flag, spec.flag_default):
            out[spec.key] = FetchOutcome(enabled=False)
            continue
        start, end = windows[spec.key]
        try:
            out[spec.key] = fetchers[spec.key](start, end)
        except SourceFetchError as exc:
            out[spec.key] = FetchOutcome(error=str(exc)[:200])
        except Exception as exc:  # noqa: BLE001
            out[spec.key] = FetchOutcome(error=safe_error(exc))
    return out


def _flag(env: Any, name: str, default: bool) -> bool:
    val = str(env.get(name) or "").strip().lower()
    return default if not val else val in ("1", "true", "yes", "on")


# ─────────────────────────────────────────────────────────────────────────────
# 저장소 읽기 — 수집됨(Notion, 수집기 dedup 과 같은 조회) · 제외 장부(Supabase, 읽기 전용)
# ─────────────────────────────────────────────────────────────────────────────


def load_collected_keys_supabase(base_url: str, service_key: str, sources: Iterable[str],
                                 session: Any = None) -> tuple[set[str], set[str]]:
    """[노션 은퇴 준비] '수집됨'을 정본(Supabase raw_signals)에서 읽는다 — 그림자 판정용.

    반환은 `load_collected_keys` 와 같은 모양: (`source::document_id` 집합, `source::정규화URL` 집합).
    Notion 조회와 달리 **수집일 창이 없다** — 그 소스의 정본 전체다. 창 밖(오래전)에 받은 문서도
    '수집됨'으로 세므로, Notion 기준에서 놓침으로 보이던 것이 여기서는 수집됨일 수 있다(그쪽이 맞다).
    실패하면 StoreReadError(키·예외 문구는 싣지 않는다).
    """
    from grm_common import canonical_url_key
    http = session or requests
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    url = f"{base_url.rstrip('/')}/rest/v1/raw_signals"
    ids: set[str] = set()
    urls: set[str] = set()
    for source in sources:
        offset = 0
        for _page in range(100):
            params = {"select": "document_id,official_url", "source": f"eq.{source}",
                      "order": "raw_signal_id.asc", "limit": "1000", "offset": str(offset)}
            try:
                resp = http.get(url, params=params, headers=headers, timeout=HTTP_TIMEOUT)
            except requests.exceptions.RequestException as exc:
                raise StoreReadError(f"정본(raw_signals) 조회 실패: {type(exc).__name__}") from None
            if resp.status_code >= 400:
                raise StoreReadError(f"정본(raw_signals) 조회 HTTP {resp.status_code}")
            try:
                page = resp.json()
            except ValueError:
                raise StoreReadError("정본(raw_signals) 응답 JSON 아님") from None
            page = page if isinstance(page, list) else []
            for r in page:
                if not isinstance(r, dict) or not r.get("document_id"):
                    continue
                ids.add(f"{source}::{r['document_id']}")
                key = canonical_url_key(source, str(r.get("official_url") or ""))
                if key:
                    urls.add(key)
            if len(page) < 1000:
                break
            offset += 1000
        else:
            raise StoreReadError("정본(raw_signals)이 상한(100,000행)을 넘어 절단됐다")
    return ids, urls


LEDGER_URL_PREFIX = "url::"   # 장부 dict 의 가산 키 — document_id 와 섞이지 않게 접두어를 붙인다


def load_ledger(base_url: str, service_key: str, sources: Iterable[str],
                session: Any = None) -> dict[str, dict[str, LedgerRow]]:
    """제외 장부 읽기(소스 → document_id → 행). 실패하면 StoreReadError(키·예외 문구는 싣지 않는다).

    `url_match` 문서를 위해 같은 dict 에 `url::<source::정규화URL>` 가산 키도 넣는다(document_id 조회는 그대로)."""
    from grm_common import canonical_url_key
    http = session or requests
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    url = f"{base_url.rstrip('/')}/rest/v1/intake_exclusion"
    out: dict[str, dict[str, LedgerRow]] = {}
    for source in sources:
        rows_by_id: dict[str, LedgerRow] = {}
        offset = 0
        for _page in range(60):
            params = {"select": "document_id,basis,reason_code,first_seen,last_seen,official_url",
                      "source": f"eq.{source}", "order": "document_id.asc",
                      "limit": "1000", "offset": str(offset)}
            try:
                resp = http.get(url, params=params, headers=headers, timeout=HTTP_TIMEOUT)
            except requests.exceptions.RequestException as exc:
                raise StoreReadError(f"제외 장부 조회 실패: {type(exc).__name__}") from None
            if resp.status_code >= 400:
                raise StoreReadError(f"제외 장부 조회 HTTP {resp.status_code}")
            try:
                page = resp.json()
            except ValueError:
                raise StoreReadError("제외 장부 응답 JSON 아님") from None
            page = page if isinstance(page, list) else []
            for r in page:
                if not isinstance(r, dict) or not r.get("document_id"):
                    continue
                row = LedgerRow(
                    basis=str(r.get("basis") or "text"), reason_code=str(r.get("reason_code") or ""),
                    first_seen=str(r.get("first_seen") or ""), last_seen=str(r.get("last_seen") or ""))
                rows_by_id[str(r["document_id"])] = row
                ukey = canonical_url_key(source, str(r.get("official_url") or ""))
                if ukey:
                    rows_by_id.setdefault(LEDGER_URL_PREFIX + ukey, row)   # url_match 문서용(가산 키)
            if len(page) < 1000:
                break
            offset += 1000
        else:
            raise StoreReadError("제외 장부가 상한(60,000행)을 넘어 절단됐다")
        out[source] = rows_by_id
    return out


def load_recall_db_rows(base_url: str, service_key: str, start: date, end: date,
                        session: Any = None) -> list[dict[str, str]]:
    """반대 방향 대조용 — 정본의 식약처 회수 문서 중 창 안(published_date) 행(document_id·게시일·품목기준코드).

    읽기 전용. 실패하면 StoreReadError(키·예외 문구는 싣지 않는다)."""
    http = session or requests
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    url = f"{base_url.rstrip('/')}/rest/v1/raw_signals"
    rows: list[dict[str, str]] = []
    offset = 0
    for _page in range(50):
        params = [("select", "document_id,raw_signal_id,published_date,raw_json"), ("source", "eq.MFDS"),
                  ("document_id", "like.recall-*"), ("published_date", f"gte.{start.isoformat()}"),
                  ("published_date", f"lte.{end.isoformat()}"), ("order", "raw_signal_id.asc"),
                  ("limit", "1000"), ("offset", str(offset))]
        try:
            resp = http.get(url, params=params, headers=headers, timeout=HTTP_TIMEOUT)
        except requests.exceptions.RequestException as exc:
            raise StoreReadError(f"정본(식약처 회수) 조회 실패: {type(exc).__name__}") from None
        if resp.status_code >= 400:
            raise StoreReadError(f"정본(식약처 회수) 조회 HTTP {resp.status_code}")
        try:
            page = resp.json()
        except ValueError:
            raise StoreReadError("정본(식약처 회수) 응답 JSON 아님") from None
        page = page if isinstance(page, list) else []
        for r in page:
            if not isinstance(r, dict) or not r.get("document_id"):
                continue
            raw = r.get("raw_json")
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except ValueError:
                    raw = {}
            raw = raw if isinstance(raw, dict) else {}
            rows.append({"document_id": str(r["document_id"]), "published": str(r.get("published_date") or ""),
                         "item_seq": str(raw.get("ITEM_SEQ") or "").strip(),
                         "title": str(raw.get("PRDUCT") or ""),
                         "firm": str(raw.get("ENTRPS") or "").strip(),
                         "raw_signal_id": str(r.get("raw_signal_id") or "")})
        if len(page) < 1000:
            return rows
        offset += 1000
    raise StoreReadError("정본(식약처 회수) 창 조회가 상한(50,000행)을 넘어 절단됐다")


HIDDEN_OLD_VERSION_REASON_PREFIX = "recall_old_version:"   # 201 grm_findings_supersede_recall 이 남기는 사유 머리


def load_recall_hidden_raw_ids(base_url: str, service_key: str, session: Any = None) -> set[str]:
    """이미 숨긴 회수 옛 판(201 로 superseded) 의 raw_signal_id. 읽기 전용, 실패하면 StoreReadError."""
    http = session or requests
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    url = f"{base_url.rstrip('/')}/rest/v1/findings_supersessions"
    out: set[str] = set()
    offset = 0
    for _page in range(50):
        params = [("select", "raw_signal_id"), ("reason", f"like.{HIDDEN_OLD_VERSION_REASON_PREFIX}*"),
                  ("order", "finding_id.asc"), ("limit", "1000"), ("offset", str(offset))]
        try:
            resp = http.get(url, params=params, headers=headers, timeout=HTTP_TIMEOUT)
        except requests.exceptions.RequestException as exc:
            raise StoreReadError(f"숨김 목록 조회 실패: {type(exc).__name__}") from None
        if resp.status_code >= 400:
            raise StoreReadError(f"숨김 목록 조회 HTTP {resp.status_code}")
        try:
            page = resp.json()
        except ValueError:
            raise StoreReadError("숨김 목록 응답 JSON 아님") from None
        page = page if isinstance(page, list) else []
        out.update(str(r["raw_signal_id"]) for r in page if isinstance(r, dict) and r.get("raw_signal_id"))
        if len(page) < 1000:
            return out
        offset += 1000
    raise StoreReadError("숨김 목록이 상한(50,000행)을 넘어 절단됐다")


# ─────────────────────────────────────────────────────────────────────────────
# 반대 방향 — 원천에는 없는데 DB 에 남은 문서(식약처 회수). 읽기만 하고 숨기지 않는다.
# ─────────────────────────────────────────────────────────────────────────────
DB_ONLY_SPEC_KEY = "mfds_recall"
DB_ONLY_NOTICE_WEEKDAY = 0          # 월요일(KST run_date) 실행에서만 이슈 계획을 낸다 — 매일 판정, 주 1회 알림
DB_ONLY_ISSUE_TITLE = "[source-reconcile] 식약처 회수 — 원천에 없는데 DB 에 남은 문서가 있습니다(주간)"
DB_ONLY_ISSUE_LABEL = ISSUE_LABEL_PREFIX + "mfds-recall-db-only"
DB_ONLY_KIND_KO = {"old_version": "옛 판 후보(같은 품목이 원천에 있음)",
                   "firm_changed": "업체명 변경(같은 품목기준코드, 원천은 다른 업체명)",
                   "removed": "원천에서 내려감(같은 품목 없음)"}


def reconcile_db_only(outcome: FetchOutcome, db_rows: list[dict[str, str]] | None, *,
                      window: tuple[date, date], store_error: str = "",
                      hidden_raw_ids: set[str] | None = None, hidden_error: str = "") -> dict[str, Any]:
    """창 안 DB 문서 중 원천 전체(창 필터 전)에 없는 것을 갈라낸다.

    ★원천 목록이 완전할 때만 판정한다 — 전체 수 = 받은 수, 일부(partial)·접속 실패가 아닐 때. 아니면
    '건너뜀'과 그 까닭을 남긴다(12-23: 받은 200/957 로 판정했다면 757건을 '내려감'으로 오독했다)."""
    base: dict[str, Any] = {"window": {"start": window[0].isoformat(), "end": window[1].isoformat()},
                            "source_total": outcome.source_total, "source_received": outcome.source_received}

    def skipped(reason: str) -> dict[str, Any]:
        return {**base, "status": "skipped", "reason": reason}

    if not outcome.enabled:
        return skipped("수집 꺼짐")
    if outcome.error:
        return skipped(f"원천 접속 실패: {outcome.error}")
    if outcome.source_items is None or outcome.source_total is None or outcome.source_received is None:
        return skipped("원천 전체 목록 없음")
    if outcome.partial:
        return skipped("원천 목록이 일부(partial)")
    if not outcome.source_total or outcome.source_total != outcome.source_received:
        return skipped(f"전체 수 {outcome.source_total} ≠ 받은 수 {outcome.source_received}")
    if db_rows is None:
        return skipped(f"정본 조회 불가: {store_error}" if store_error else "정본 조회 불가")
    by_item: dict[str, list[str]] = {}
    for doc_id, item in outcome.source_items.items():
        if item:
            by_item.setdefault(item, []).append(doc_id)
    rows: list[dict[str, Any]] = []
    for r in sorted(db_rows, key=lambda x: (x.get("published", ""), x.get("document_id", ""))):
        if r["document_id"] in outcome.source_items:
            continue
        current = sorted(by_item.get(r.get("item_seq", ""), [])) if r.get("item_seq") else []
        kind = "old_version" if current else "removed"
        firms = outcome.source_firms
        if current and firms is not None and r.get("firm") \
                and all(_norm_ws(firms.get(d, "")) != _norm_ws(r["firm"]) for d in current):
            kind = "firm_changed"   # 품목기준코드는 같은데 원천의 같은 품목 문서가 전부 다른 업체명 — 허가 이전 등
        hidden = hidden_raw_ids is not None and bool(r.get("raw_signal_id")) and r["raw_signal_id"] in hidden_raw_ids
        rows.append({**r, "kind": kind, "source_same_item": current, "hidden": hidden})
    alert = [r for r in rows if not r["hidden"]]
    return {**base, "status": "checked", "db_in_window": len(db_rows), "db_only": len(rows),
            "hidden_old_version": len(rows) - len(alert), "hidden_error": hidden_error,
            "alerting": len(alert),
            "old_version": sum(1 for r in alert if r["kind"] == "old_version"),
            "firm_changed": sum(1 for r in alert if r["kind"] == "firm_changed"),
            "removed": sum(1 for r in alert if r["kind"] == "removed"), "rows": rows}


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _alert_rows(res: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in res.get("rows", []) if not r.get("hidden")]


def db_only_fingerprint(rows: Iterable[dict[str, Any]]) -> str:
    return hashlib.sha1("\n".join(sorted(r.get("document_id", "") for r in rows)).encode("utf-8")).hexdigest()[:12]


def db_only_issue_body(res: dict[str, Any], run_url: str = "") -> str:
    w = res["window"]
    alert = _alert_rows(res)
    lines = [f"원천 대조 감시가 **식약처 회수** 에서 원천 전체에 없는데 DB 에 공개로 남은 문서 **{len(alert)}건**을 찾았다.",
             "",
             f"- 창(게시일): {w['start']} ~ {w['end']} · 원천 전체 {res['source_total']} = 받은 수 {res['source_received']}",
             f"- 창 안 DB {res['db_in_window']}건 중 원천에 없는 것 {res['db_only']}건 — "
             f"이미 숨긴 옛 판 {res['hidden_old_version']}(목록 생략) · 옛 판 후보 {res['old_version']} · "
             f"업체명 변경 {res['firm_changed']} · 원천에서 내려감 {res['removed']}",
             "", "| 게시일 | document_id | 품목 | 구분 | 원천의 같은 품목 문서 |", "|---|---|---|---|---|"]
    if res.get("hidden_error"):
        lines.insert(4, f"- ⚠ 숨김 목록을 못 읽어 숨김 여부를 반영하지 못했다: {res['hidden_error']}")
    for r in alert[:MAX_LISTED_IN_ISSUE]:
        lines.append(f"| {r.get('published', '')} | `{r['document_id']}` | {_md_cell(r.get('title', ''), 60)} "
                     f"| {DB_ONLY_KIND_KO[r['kind']]} | {', '.join(r['source_same_item']) or '-'} |")
    if len(alert) > MAX_LISTED_IN_ISSUE:
        lines.append(f"\n…외 {len(alert) - MAX_LISTED_IN_ISSUE}건(전체 목록은 실행의 source-reconcile.json 아티팩트)")
    lines += ["", "**읽는 법**: 읽기 전용 알림이다 — 아무것도 숨기거나 고치지 않는다. 옛 판 후보는 같은 품목의 원천 문서와 "
                  "짝지어 `grm_findings_supersede_recall` 미리보기(p_apply=false)로 확인하고, 적용은 승인 뒤에 한다. "
                  "'업체명 변경'은 새 업체명의 원천 문서가 따로 있다 — 새 판 수집·옛 판 처리는 승인 뒤에 정한다. "
                  "'원천에서 내려감'은 다음 주에 다시 보고 그때도 없을 때 처리를 정한다.",
              "", f"<!-- db-only-fingerprint: {db_only_fingerprint(alert)} -->"]
    if run_url:
        lines += ["", f"실행: {run_url}"]
    lines += ["", "_원천에 없는 DB 문서가 0 이 된 주간 실행에서 자동으로 닫힙니다._"]
    return "\n".join(lines)


def plan_db_only_issue(res: dict[str, Any], *, run_date: date, run_url: str = "") -> dict[str, Any] | None:
    """주 1회(월요일 KST)만 이슈 계획을 낸다. 건너뛴 주는 열지도 닫지도 않는다(keep)."""
    if run_date.weekday() != DB_ONLY_NOTICE_WEEKDAY:
        return None
    base = {"key": DB_ONLY_SPEC_KEY + "_db_only", "source": "MFDS", "title": DB_ONLY_ISSUE_TITLE,
            "labels": [ISSUE_LABEL_FAMILY, DB_ONLY_ISSUE_LABEL], "verdict": "db_only_" + res["status"]}
    if res["status"] != "checked":
        return {**base, "action": "keep", "reason": f"반대 방향 건너뜀 — {res.get('reason', '')}"}
    alert = _alert_rows(res)
    if alert:
        return {**base, "action": "open", "body": db_only_issue_body(res, run_url),
                "fingerprint": db_only_fingerprint(alert),
                "comment": f"주간 확인 — 원천에 없는데 공개로 남은 DB 문서 {len(alert)}건"
                           f"(이미 숨긴 옛 판 {res['hidden_old_version']}건 제외)"}
    return {**base, "action": "close",
            "comment": f"주간 확인 — 원천에 없는데 공개로 남은 DB 문서가 0 이라 자동으로 닫습니다"
                       f"(이미 숨긴 옛 판 {res['hidden_old_version']}건)."}


# ─────────────────────────────────────────────────────────────────────────────
# 보고서
# ─────────────────────────────────────────────────────────────────────────────
def build_report(
    *, run_date: date, specs: Iterable[SourceSpec], outcomes: dict[str, FetchOutcome],
    windows: dict[str, tuple[date, date]], collected: set[str] | None, store_error: str,
    ledger: dict[str, dict[str, LedgerRow]] | None, ledger_error: str,
    run_url: str = "", collected_urls: set[str] | None = None,
) -> dict[str, Any]:
    results: list[SourceResult] = []
    for spec in specs:
        results.append(reconcile_source(
            spec, outcomes[spec.key], run_date=run_date, window=windows[spec.key],
            collected=collected, store_error=store_error,
            ledger=None if ledger is None else ledger.get(spec.source, {}),
            ledger_error=ledger_error, collected_urls=collected_urls))
    return {
        "schema": "grm-source-reconcile/v1",
        "run_date": run_date.isoformat(),
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "ledger_active_from": LEDGER_ACTIVE_FROM.isoformat(),
        "pre_ledger_until": (LEDGER_ACTIVE_FROM + timedelta(days=PRE_LEDGER_GRACE_DAYS)).isoformat(),
        "deferred_max_days": DEFERRED_MAX_DAYS,
        "store": {"collected_ok": collected is not None, "collected_error": store_error,
                  "ledger_ok": ledger is not None, "ledger_error": ledger_error,
                  "collected_keys": None if collected is None else len(collected)},
        "sources": [r.as_dict() for r in results],
        "totals": {"missed": sum(r.counts["missed"] for r in results),
                   "sources_missed": sum(1 for r in results if r.verdict == V_MISSED),
                   "verdicts": {r.key: r.verdict for r in results}},
        "issues": plan_issues(results, run_url=run_url),
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [f"# 원천 대조 감시 ({report['run_date']} 기준)", "",
             "원천 목록 = 수집 + 의도적 제외(제외 장부) + 미뤄짐. 어디에도 없으면 놓침.", "",
             "| 소스 | 판정 | 창 | 원천 | 수집 | 제외 | 미뤄짐 | 장부 이전 | 놓침 |",
             "|---|---|---|---:|---:|---:|---:|---:|---:|"]
    for s in report["sources"]:
        c = s["counts"]
        lines.append(f"| {s['label']} | {s['verdict_ko']} | {s['window']['start']}~{s['window']['end']} "
                     f"| {c['listed']} | {c['collected']} | {c['excluded']} | {c['deferred']} "
                     f"| {c['pre_ledger']} | {c['missed']} |")
    st = report["store"]
    if not st["collected_ok"]:
        lines += ["", f"- 수집됨 조회 불가: {st['collected_error']}"]
    if not st["ledger_ok"]:
        lines += ["", f"- 제외 장부 조회 불가: {st['ledger_error']}"]
    sh = report.get("shadow_supabase")
    if sh is not None:
        lines += ["", "## 그림자 — 정본(Supabase) 기준으로 다시 판정 (판정·이슈는 Notion 기준 그대로)"]
        if not sh["ok"]:
            lines += [f"- 비교 못 함: {sh['error']}"]
        elif sh["same"]:
            lines += [f"- 차이 없음 (정본 키 {sh['collected_keys']}건 · 놓침 {sh['missed_total_supabase']}건 동일)"]
        else:
            lines += [f"- 차이 나는 소스 {sh['sources_differ']}개 · 놓침 합계 Notion {sh['missed_total_notion']} / "
                      f"정본 {sh['missed_total_supabase']}", "",
                      "| 소스 | 판정 Notion → 정본 | 수집 Notion / 정본 | 놓침 Notion / 정본 | Notion 에서만 놓침 | 정본에서만 놓침 |",
                      "|---|---|---:|---:|---|---|"]
            for d in sh["differences"]:
                lines.append(
                    f"| {d['label']} | {d['verdict_notion']} → {d['verdict_supabase']} "
                    f"| {d['collected_notion']} / {d['collected_supabase']} "
                    f"| {d['missed_notion']} / {d['missed_supabase']} "
                    f"| {_md_cell(', '.join(d['missed_only_notion']), 60)} "
                    f"| {_md_cell(', '.join(d['missed_only_supabase']), 60)} |")
    for s in report["sources"]:
        extra: list[str] = []
        if s["error"]:
            extra.append(f"사유: {s['error']}")
        extra += s["notes"]
        if s.get("partial"):
            extra.append("**확인 못 함(일부)**: 원천 목록이 전수가 아니다 — 이 소스의 놓침 0 은 '빠짐 없음'이 아니다")
        if s.get("excluded_reasons"):
            extra.append("규칙상 제외(사유별): " + ", ".join(f"{k} {v}" for k, v in sorted(s["excluded_reasons"].items())))
        if s["counts"]["deferred_recent"]:
            extra.append(f"미뤄짐 {s['counts']['deferred']}건 중 {s['counts']['deferred_recent']}건은 게시 {report['deferred_max_days']}일 이내 "
                         "미시도(recent_not_yet_attempted) — 기한을 넘기면 놓침으로 승격")
        if s["pre_ledger"]:
            extra.append(f"장부 이전 게시분 {len(s['pre_ledger'])}건은 {report['pre_ledger_until']} 까지 놓침으로 세지 않는다")
        if extra:
            lines += ["", f"### {s['label']}"] + [f"- {e}" for e in extra]
        if s["missed"]:
            lines += ["", f"**놓침 {len(s['missed'])}건** — {s['label']}", "",
                      "| 게시일 | document_id | 제목 | 원천 URL | 사유 |", "|---|---|---|---|---|"]
            for m in s["missed"][:MAX_LISTED_IN_ISSUE]:
                lines.append(f"| {m['published']} | `{m['document_id']}` | {_md_cell(m['title'])} | {m['url']} "
                             f"| {_md_cell(m.get('detail') or m.get('reason', ''), 70)} |")
    dbo = (report.get("db_only") or {}).get(DB_ONLY_SPEC_KEY)
    if dbo is not None:
        w = dbo["window"]
        lines += ["", "## 반대 방향 — 원천에 없는데 DB 에 남은 문서 (식약처 회수, 읽기 전용)"]
        if dbo["status"] != "checked":
            lines += [f"- **건너뜀**: {dbo.get('reason', '')} (창 {w['start']}~{w['end']}) — 이 실행은 반대 방향을 판정하지 않았다"]
        else:
            lines += [f"- 창 {w['start']}~{w['end']} · 원천 전체 {dbo['source_total']} = 받은 수 {dbo['source_received']} · "
                      f"창 안 DB {dbo['db_in_window']}건 중 원천에 없음 {dbo['db_only']}건 "
                      f"(이미 숨긴 옛 판 {dbo['hidden_old_version']} · 옛 판 후보 {dbo['old_version']} · "
                      f"업체명 변경 {dbo['firm_changed']} · 원천에서 내려감 {dbo['removed']})"]
            if dbo.get("hidden_error"):
                lines += [f"- ⚠ 숨김 목록 조회 실패 — 숨김 여부 미반영: {dbo['hidden_error']}"]
            alert = _alert_rows(dbo)
            if alert:
                lines += ["", "| 게시일 | document_id | 품목 | 구분 | 원천의 같은 품목 문서 |", "|---|---|---|---|---|"]
                for r in alert[:MAX_LISTED_IN_ISSUE]:
                    lines.append(f"| {r.get('published', '')} | `{r['document_id']}` | {_md_cell(r.get('title', ''), 60)} "
                                 f"| {DB_ONLY_KIND_KO[r['kind']]} | {', '.join(r['source_same_item']) or '-'} |")
    return "\n".join(lines) + "\n"


# ─────────────────────────────────────────────────────────────────────────────
# 실행
# ─────────────────────────────────────────────────────────────────────────────
def kst_today() -> date:
    return datetime.now(KST).date()


def _int_env(env: Any, name: str, default: int) -> int:
    try:
        return int(str(env.get(name) or "").strip() or default)
    except ValueError:
        return default


def compute_windows(specs: Iterable[SourceSpec], run_date: date, base_days: int,
                    enf_days: int) -> dict[str, tuple[date, date]]:
    return {s.key: window_bounds(s, run_date, base_days, enf_days) for s in specs}


def run(*, run_date: date, base_days: int, enf_days: int, specs: Iterable[SourceSpec] = SPECS,
        fetchers: dict[str, Callable[[date, date], FetchOutcome]] | None = None,
        env: dict[str, str] | None = None, use_store: bool = True,
        run_url: str = "") -> dict[str, Any]:
    env = dict(os.environ) if env is None else env
    specs = tuple(specs)
    windows = compute_windows(specs, run_date, base_days, enf_days)
    outcomes = fetch_all(specs, windows, fetchers, env)

    collected: set[str] | None = None
    collected_urls: set[str] | None = None
    ledger: dict[str, dict[str, LedgerRow]] | None = None
    store_error = ledger_error = ""
    sb_url = str(env.get("SUPABASE_URL") or "").strip()
    sb_key = str(env.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    names = {s.source for s in specs}
    if not use_store:
        store_error = ledger_error = "저장소 대조 생략(--no-store)"
    else:
        if not sb_url.lower().startswith("https://") or not sb_key:
            store_error = "SUPABASE_URL(https)/SUPABASE_SERVICE_ROLE_KEY 미설정"
        else:
            try:
                collected, collected_urls = load_collected_keys_supabase(sb_url, sb_key, sorted(names))
            except StoreReadError as exc:
                collected = collected_urls = None
                store_error = str(exc)
        if not sb_url.lower().startswith("https://") or not sb_key:
            ledger_error = "SUPABASE_URL(https)/SUPABASE_SERVICE_ROLE_KEY 미설정"
        else:
            try:
                ledger = load_ledger(sb_url, sb_key, names)
            except StoreReadError as exc:
                ledger_error = str(exc)
    report = build_report(run_date=run_date, specs=specs, outcomes=outcomes, windows=windows,
                          collected=collected, store_error=store_error, ledger=ledger,
                          ledger_error=ledger_error, run_url=run_url, collected_urls=collected_urls)
    report["collected_basis"] = "supabase"      # 가산 키 — 이 보고서의 '수집됨' 근거가 정본이다
    if DB_ONLY_SPEC_KEY in {s.key for s in specs}:
        outcome = outcomes[DB_ONLY_SPEC_KEY]
        window = windows[DB_ONLY_SPEC_KEY]
        db_rows: list[dict[str, str]] | None = None
        db_error = store_error or "저장소 대조 생략"
        complete = (outcome.enabled and not outcome.error and not outcome.partial
                    and outcome.source_items is not None and bool(outcome.source_total)
                    and outcome.source_total == outcome.source_received)
        if complete and use_store and sb_url.lower().startswith("https://") and sb_key:
            try:     # 원천이 완전할 때만 읽는다 — 건너뛸 실행에서 정본을 괜히 읽지 않는다
                db_rows, db_error = load_recall_db_rows(sb_url, sb_key, window[0], window[1]), ""
            except StoreReadError as exc:
                db_error = str(exc)
        hidden_ids: set[str] | None = None
        hidden_error = ""
        if db_rows is not None:
            try:
                hidden_ids = load_recall_hidden_raw_ids(sb_url, sb_key)
            except StoreReadError as exc:
                hidden_error = str(exc)
        res = reconcile_db_only(outcome, db_rows, window=window, store_error=db_error,
                                hidden_raw_ids=hidden_ids, hidden_error=hidden_error)
        report["db_only"] = {DB_ONLY_SPEC_KEY: res}
        plan = plan_db_only_issue(res, run_date=run_date, run_url=run_url)
        if plan is not None:
            report["issues"].append(plan)
    return report


def _emit(line: str) -> None:
    print(line, flush=True)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="GRM 원천 대조 감시(원천 = 수집 + 제외 + 미뤄짐)")
    ap.add_argument("--window-days", type=int, default=None, choices=range(1, 91), metavar="N(1-90)",
                    help="기본 창 일수(기본 7). 지연공개 소스(483·회수)는 max(N, MFDS_ENFORCEMENT_WINDOW_DAYS=30)")
    ap.add_argument("--sources", nargs="+", choices=sorted(SPEC_BY_KEY), default=None)
    ap.add_argument("--json", default="source-reconcile.json")
    ap.add_argument("--report", default="source-reconcile.md")
    ap.add_argument("--no-store", action="store_true", help="Notion·제외 장부를 읽지 않고 원천 건수만 센다")
    ap.add_argument("--run-url", default="")
    ap.add_argument("--check-freshness", type=Path, metavar="REPORT_DIR",
                    help="저장된 대조 보고서로 경보 한 줄만 출력(읽기 전용)")
    args = ap.parse_args(argv)

    env = dict(os.environ)
    specs = tuple(SPEC_BY_KEY[k] for k in args.sources) if args.sources else SPECS
    if args.check_freshness is not None:
        if not args.check_freshness.is_dir():
            ap.error("--check-freshness: 대조 보고서 디렉터리가 필요합니다")
        enabled = [s.key for s in specs if not s.flag or _flag(env, s.flag, s.flag_default)]
        reports = (json.loads(path.read_text(encoding="utf-8"))
                   for path in args.check_freshness.glob("*/source-reconcile.json"))
        alarm = reconcile_staleness_alarm(now=datetime.now(KST), sources=enabled, reports=reports)
        if alarm:
            _emit(alarm)
        return 0

    base = args.window_days or _int_env(env, "GRM_WINDOW_DAYS", DEFAULT_WINDOW_DAYS)
    enf = max(base, _int_env(env, "MFDS_ENFORCEMENT_WINDOW_DAYS", DEFAULT_ENF_WINDOW_DAYS))
    run_date = kst_today()
    _emit(f"원천 대조 시작 run_date(KST)={run_date} 기본창={base}일 지연공개창={enf}일 소스={[s.key for s in specs]}")
    report = run(run_date=run_date, base_days=base, enf_days=enf, specs=specs, env=env,
                 use_store=not args.no_store, run_url=args.run_url)
    md = render_markdown(report)
    with open(args.json, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    with open(args.report, "w", encoding="utf-8") as fh:
        fh.write(md)
    _emit(md)
    for s in report["sources"]:
        if s["verdict"] == V_MISSED:
            _emit(f"::warning title=source-reconcile {s['key']}::{s['source']} 원천 대비 놓침 {s['counts']['missed']}건")
        elif s["verdict"] in (V_UNREACHABLE, V_STORE_UNREACHABLE):
            _emit(f"::notice title=source-reconcile {s['key']}::{s['source']} {s['verdict_ko']}: {s['error']}")
    return 0     # 비차단 — 판정은 JSON 과 이슈 계획이 말한다


if __name__ == "__main__":
    sys.exit(main())
