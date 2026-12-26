#!/usr/bin/env python3
"""본문 없이 적재된 FDA Warning Letter 행을 다시 받아 제자리 교체 — Supabase 직행.

## 왜 필요한가 (2026-10-28)

WL 편지 본문(`wl_body_full`)은 일일 수집(`collect_intake.collect_fda_warning_letters`)과
백필 페치(`collect_fda_backfill.run_wl`)가 편지 페이지 GET 으로 받는다. 그 GET 이 403·5xx·
타임아웃이면 행은 **본문 없이** 적재되고(`raw_payload.wl_body_status` 에 사유), 이후 수집은
이미 저장된 document_id 를 다시 받지 않으므로 **영구 결손**이다. #1218 이 실패를 health
경고(`wl-body-full-degraded`)로 보이게 했지만 되찾는 경로는 없었다. 수집기에 일시 장애
재시도를 넣었어도 403(같은 IP 봇 차단)과 재시도를 넘긴 장애는 남는다 — 이 스크립트가
다음 날 다른 러너에서 그 행들을 다시 읽는다.

## 설계 — `backfill_483_ocr_recovery.py` 와 같은 원칙

  · **행 전체 재구성.** raw_json 을 손으로 기우지 않고 라이브 수집과 **같은 함수**로 만든다:
        저장 raw → collect_intake.build_wl_item(...) → findings_store.raw_signal_from_intake_item
    `raw_signal_id` 는 document_id 에만 의존하므로 DELETE 없이 제자리 교체된다(findings CASCADE
    위험 없음). `collected_at` 은 원본 보존. 교체는 raw_signal_apply_version(148) 경유다(R3 11-12 —
    옛 판 보관·지문 검증·읽은 뒤 바뀌었으면 conflict).
  · **본문을 못 얻으면 쓰지 않는다**(빈손을 빈손으로 덮지 않는다). 예외: 다시 읽어 본 결과가
    **확정 사유**(404·no-anchor)면 그 사유만 표식으로 남겨 매일 같은 편지를 다시 받는 일을 끊는다.
  · 재구성한 document_id/raw_signal_id 가 기존과 다르면 건너뛴다(떠돌이 행 금지).
  · 저장 raw 에 이 재구성이 모르는 키가 있으면 건너뛴다 — 다른 경로가 덧붙인 값을 지우지 않는다.

후보: source='FDA Warning Letter' 이고 `wl_body_full` 이 비었으며 `wl_body_status` 가 확정
사유가 아닌 행(403·fetch-fail(404 제외)·사유 없음 — 사유 없음은 전문 플래그 도입 전 적재분과
백필 페치의 예외 경로다).

## 영구 403 — 언제 포기하고 누구에게 알리나 (2026-10-28)

fda.gov 의 403 은 러너 IP 봇 차단이다. GitHub 러너 IP 는 날마다 바뀌므로 하루 403 은 포기
사유가 아니다 — 그러나 같은 편지가 몇 주째 403 이면 매일 GET 은 차단만 길게 만든다.
  · 첫 403 관측일을 표식에 남긴다: 라이브 수집이 남긴 `fetch-403`(첫 관측 = 적재일)은 그대로,
    사유가 없거나 다른 사유였던 행은 처음 403 을 본 날 `fetch-403:since=YYYY-MM-DD` 로 한 번 쓴다.
  · 첫 관측일부터 `PERMANENT_403_AFTER_DAYS`(14일 = 매일 회수 14회) 동안 본문을 한 번도 못 받았고
    오늘도 403 이면 `fetch-403:permanent since=YYYY-MM-DD` 로 바꿔 **확정 사유**로 만든다 —
    이후 매일 회수 대상에서 빠진다. `:` 앞 토큰이 `fetch-403` 그대로라 하류 사유 매핑
    (`card_scaffold._ABSENT_REASON_LABELS`)은 바뀌지 않는다.
  · 사람에게는 주간 reconciliation 요약(`reconciliation_audit.py`, 월 06:00 KST)이 포기 건수와
    문서 id 를 한 줄로 알린다. 다시 시도하려면 `--doc-ids` 로 그 문서를 지정한다(지정하면 영구
    표식도 후보가 된다).

## 본문 시작점 재구성 `--rebuild-body-start` (2026-10-28, 수동 전용)

본문 시작 앵커가 문장 안 낱말에서 잘라 `wl_body_full` 이 문장 중간(소문자)에서 시작하는 행이
있었다(수리: `collect_intake._wl_sentence_start`·`_wl_letter_opening`). 이 모드는 **본문이 이미
있는** 행 중 소문자로 시작하는 행(+ `--doc-ids` 로 지정한 행)을 다시 받아 같은 `build_wl_item`
으로 재구성한다. 다시 받은 본문이 없거나(403 등) 기존과 같으면 쓰지 않는다 — 있는 본문을 표식으로
덮지 않는다. 예약 실행은 이 모드를 쓰지 않는다. findings 는 M12 가 "findings 없는 행"만 보므로
## 본문 교체 후속 (2026-11-24)

본문을 바꾼 행은 쓰기 직후 `raw_body_followup.followup` 을 부른다(본문을 바꾸는 모든 길의 공용 함수).
분류(row_json)는 같은 `build_wl_item` 레코드로 원문과 한 번에 바뀌고, findings 는 같은 추출기로 다시 뽑아
새 본문에만 있는 글을 일일 적재와 같은 삽입 함수로 넣는다. 본문만 바뀐 짝은 restore 계획(`--plan-path`),
옛 본문에만 남은 행은 건드리지 않고 리포트 `followup.per_row[].stale_ids` 에 남긴다(사람 검토).
본문이 처음 채워진 행(findings 0건)은 종전대로 M12 체인도 돈다 — 둘 다 멱등이라 겹쳐도 중복이 없다.

exit code: 자격증명/URL/조회 실패 → 2 · 건별 실패가 광범위(시도의 절반 이상)면 → 1 · 그 외 0.
dry-run(기본)은 fetch·재구성까지 하고 쓰기만 건너뛴다.
--ids / --ids-json 은 대조에서 발견한 놓침·결손만 처리한다. 남은 번호는 unresolved_ids 로
보고하고 1 로 종료한다. 같은 입력으로 재실행하면 완료 행은 건너뛰고 남은 행만 다시 받는다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

import findings_store
import findings_supabase_backfill as fsb
import raw_body_followup as rbf
import raw_versioning as rv
from grm_cli import normalize_supabase_url as _normalize_base_url
from grm_cli import resolve_supabase_service_credentials as _resolve_credentials
from grm_common import FDA_BOT_BLOCK, FdaBotBlockError, SOURCE_FDA_WL, body_shrunk, log, normalize_whitespace
from grm_http_policy import FDA_WL_RECOVERY_DELAY_SECONDS
from wl_body_text import POSITION_KEYS, stored_body

SCHEMA_VERSION = "grm-wl-body-recovery/v1"

DEFAULT_TIMEOUT_SECONDS = fsb.DEFAULT_TIMEOUT_SECONDS
_DEFAULT_PAGE_SIZE = 1000
# fda.gov robots Crawl-Delay 는 백필 페치가 30초로 지킨다. 회수 대상은 하루 한 줌이라
# 그 정도 간격도 부담이 없다 — 기본값을 같은 예의 수준으로 둔다.
_DEFAULT_DELAY_SECONDS = FDA_WL_RECOVERY_DELAY_SECONDS
DEFAULT_TIME_BUDGET_SECONDS = 1200.0   # 워크플로 timeout-minutes 30 에서 10분 여유(마지막 fetch·재시도·리포트)
_MAX_SAMPLES = 20
_BROAD_FAILURE_MIN_ATTEMPTS = 3
_BROAD_FAILURE_RATIO = 0.5

# build_wl_item 이 만드는 raw 키 전부. 저장 raw 에 이 밖의 키가 있으면 재구성이 그 값을 잃는다.
KNOWN_RAW_KEYS = frozenset({
    "firm", "posted_date", "letter_date", "issuing_office", "subject", "url",
    "office_gate_verdict", "wl_body_excerpt", "wl_body_full", "wl_violations",
    "wl_body_status", "wl_violations_status",
    *POSITION_KEYS,  # 판정 구간 위치(wl_body_text) — 앞은 머리말
    "recipient_country",   # 192 국가 축: 편지 머리 수신인 주소의 나라(collect_intake.wl_recipient_country)
    "facility_country",    # 편지 첫 문단의 실사 제조소 주소의 나라(collect_intake.wl_facility_country)
})
# 다시 읽어도 결과가 같을 사유. 이 표식이 붙은 행은 후보가 아니다(재시도가 끊긴다).
DEFINITIVE_STATUSES = ("no-anchor",)
BOT_BLOCK_STATUS = FDA_BOT_BLOCK

# 영구 403 정책(모듈 docstring). 표식은 모두 `fetch-403` 토큰으로 시작한다 — 하류 사유 매핑 계약.
STATUS_403 = "fetch-403"
PERMANENT_403_AFTER_DAYS = 14
_403_PERMANENT_PREFIX = "fetch-403:permanent"
_403_SINCE_RE = re.compile(r"since=(\d{4}-\d{2}-\d{2})$")

Sleeper = Callable[[float], None]


@dataclass
class WlBodyRecoveryReport:
    schema_version: str = SCHEMA_VERSION
    mode: str = ""                      # "dry_run" | "apply"
    limit: int | None = None
    delay_seconds: float = _DEFAULT_DELAY_SECONDS
    scanned: int = 0                    # 서버에서 좁힌 WL 행(wl_body_full 문자열 없음)
    candidates: int = 0                 # 그중 회수 대상(doc-ids/limit 반영 후)
    skipped_definitive: int = 0         # 확정 사유 표식 — 대상 아님
    attempted: int = 0                  # 편지 페이지 fetch 시도
    recovered: int = 0                  # 본문 확보(dry-run=교체 예정, apply=upsert 성공)
    violations_recovered: int = 0       # 되찾은 위반 표제 수
    still_empty: int = 0                # 이번에도 못 받음(403·5xx 등) — 본문은 손대지 않음, 다음 실행 재시도
    blocked_403_marked: int = 0         # 첫 403 관측일 표식(fetch-403:since=)을 새로 남김
    permanent_403: int = 0              # 영구 403 으로 확정 — 이후 매일 회수에서 빠진다
    permanent_403_docs: list[str] = field(default_factory=list)
    rebuild_body_start: bool = False    # --rebuild-body-start 모드
    body_start_unchanged: int = 0       # 그 모드에서 다시 받은 본문이 기존과 같음 — 쓰지 않음
    body_shrunk: int = 0                # 그 모드에서 새 본문이 옛 본문보다 짧음 — 쓰지 않음(대표 원칙: 줄어드는 행 금지)
    body_diverged: int = 0              # 그 모드에서 옛 본문 앞부분이 새 본문에 없음 — 다른 글 — 쓰지 않음
    bot_blocked: bool = False           # fda.gov 봇 차단(abuse-detection-apology) 감지 — 즉시 중단(남은 행은 다음 실행)
    stopped_at: str = ""                # 중단한 document_id
    # [시간 예산 2026-11-24] 워크플로 제한(30분) 안에 리포트가 반드시 남게 한다 — 첫 dry-run 이 시간 초과로 취소되면서
    # 결과가 통째로 사라졌다. 예산을 넘기면 남은 행은 '다음 회차 대상'으로 적고 정상 종료한다(멱등 — 쓴 행은 후보에서 빠진다).
    candidates_total: int = 0           # 상한(limit·예산) 적용 전 후보 수
    time_budget_seconds: float = 0.0    # 0 = 무제한
    elapsed_seconds: float = 0.0
    budget_exhausted: bool = False
    deferred_next: int = 0              # 상한·예산으로 이번에 못 본 행 수(다음 회차)
    deferred_docs: list[str] = field(default_factory=list)   # 그 document_id 전부(자르지 않는다)
    avg_seconds_per_attempt: float = 0.0
    head_rebuild: dict[str, int] = field(default_factory=dict)   # 쓸 행의 새 위반항목 결과(형식 F*/사유별 행 수)
    status_resolved: int = 0            # 확정 사유(404·no-anchor)로 표식만 교체
    unknown_keys: int = 0               # 저장 raw 에 모르는 키 — 손대지 않음
    id_mismatch: int = 0                # 재구성 id ≠ 기존 — 손대지 않음(0 이어야 정상)
    failed: int = 0                     # 재구성·upsert 예외
    failure_reasons: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    samples: list[dict[str, Any]] = field(default_factory=list)
    # --rebuild-body-start 에서 본문이 바뀐 행 전부의 길이 변화(apply 전 짧아지는 행을 가려낸다).
    body_changes: list[dict[str, Any]] = field(default_factory=list)
    # [본문 교체 후속 2026-11-24] raw_body_followup.followup 요약(분류 전→후·findings 넣기·restore·stale).
    followup: dict[str, Any] = field(default_factory=dict)
    restore_plan_items: int = 0
    skipped_complete: int = 0
    unresolved_ids: list[str] = field(default_factory=list)


def _default_sleep(seconds: float) -> None:
    if seconds:
        time.sleep(seconds)


def _bump(report: WlBodyRecoveryReport, reason: str) -> None:
    report.failure_reasons[reason] = report.failure_reasons.get(reason, 0) + 1


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_doc_ids(value: str) -> list[str]:
    if not value:
        return []
    return [p for p in re.split(r"[,\s]+", value.strip()) if p]


def _read_reconcile_ids(path: Path) -> list[str]:
    """Read a list, a WL result, or the WL entry in a source-reconcile artifact."""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict) and "sources" in data:
        sources = data["sources"]
        if not isinstance(sources, list) or any(not isinstance(s, dict) for s in sources):
            raise ValueError("sources must be a list of source results")
        data = next((s for s in sources if s.get("key") == "wl"), None)
        if data is None:
            raise ValueError("source-reconcile report has no WL result")
    if isinstance(data, dict):
        if data.get("key", "wl") != "wl" or data.get("source", SOURCE_FDA_WL) != SOURCE_FDA_WL:
            raise ValueError("expected an FDA WL result")
        groups = [data[key] for key in ("missed", "incomplete") if key in data]
    else:
        groups = [data]
    if not groups or any(not isinstance(group, list) for group in groups):
        raise ValueError("expected an ID list or missed/incomplete lists")
    ids: list[str] = []
    for group in groups:
        for entry in group:
            values = [entry]
            if isinstance(entry, dict):
                values = [entry[key] for key in ("raw_signal_id", "document_id") if key in entry]
            if not values or any(not isinstance(value, str) or not value.strip() for value in values):
                raise ValueError("each entry must contain a non-empty raw_signal_id or document_id")
            ids.extend(value.strip() for value in values)
    return ids


def _row_ids(row: dict[str, Any]) -> set[str]:
    return {str(row[key]) for key in ("raw_signal_id", "document_id") if row.get(key)}


def _named_complete(raw: dict[str, Any]) -> bool:
    from collect_intake import WL_VIOLATIONS_SCOPE_STATUSES, wl_violations_gap_kind

    status = str(raw.get("wl_body_status") or "")
    if not str(raw.get("wl_body_full") or "").strip():
        return status.startswith("fetch-fail") and "404" in status
    return wl_violations_gap_kind(raw) in ("filled", *WL_VIOLATIONS_SCOPE_STATUSES)


def is_permanent_403(status: str) -> bool:
    return str(status or "").startswith(_403_PERMANENT_PREFIX)


def is_definitive_status(status: str) -> bool:
    """다시 읽어도 본문이 나오지 않을 사유인가 — 404·no-anchor(페이지는 받았는데 앵커 없음)·영구 403."""
    status = str(status or "")
    if status in DEFINITIVE_STATUSES or is_permanent_403(status):
        return True
    return status.startswith("fetch-fail") and "404" in status


def is_recovery_candidate(raw: dict[str, Any], *, include_permanent_403: bool = False) -> bool:
    """본문 전문이 없고, 다시 읽으면 나올 수 있는 행인가(순수 함수).

    `include_permanent_403` 은 사람이 `--doc-ids` 로 문서를 지정했을 때만 켠다(수동 재시도)."""
    if raw.get("wl_body_full"):
        return False
    status = str(raw.get("wl_body_status") or "")
    if include_permanent_403 and is_permanent_403(status):
        return True
    return not is_definitive_status(status)


def starts_mid_sentence(body: str) -> bool:
    """본문이 문장 중간(소문자)에서 시작하는가 — 시작 앵커 절단의 흔적."""
    return bool(re.match(r"[a-z]", str(body or "")))


def starts_after_cut_head(body: str) -> bool:
    """본문이 'Specifically,'·각주 번호('1 As described')로 시작하는가 — 앞부분이 잘린 흔적.

    [2026-11-24] 본문 시작 앵커 'specifically,' 가 회신 부적절 단락에서 처음 걸리는 서한(임상시험자·GLP·허위광고 등)은
    대문자로 시작해 `starts_mid_sentence` 에 안 걸렸지만 위반 서술을 통째로 잃었다(저장 88행). 수집기의 판정
    (`collect_intake._WL_BODY_HEAD_TRUNCATED_RE` → 사유 `body_head_truncated`)과 같은 모양이다.

    [2026-12-23 정정] 각주 번호 머리('1 As described …')를 '서한 자체가 그렇게 시작한다 — 다시 받아도 같다'며 뺐던 것은
    사실이 아니다. 12-22 원문 86건 대조: 전부 `Curex: This letter is to advise you … tirzepatide.¹ As described below, …`
    이고, 앞의 '1' 은 **빠진 첫 문장 끝에 붙은 각주 번호**다. 수집기가 'Dear' 없는 인사말을 몰라 첫 문장을 잃었다."""
    return bool(re.match(r"\s*(?:Specifically,|\d{1,2}\s+As described|Conclusion\b)", str(body or "")))


def is_body_start_candidate(raw: dict[str, Any], *, explicit: bool = False) -> bool:
    """`--rebuild-body-start` 대상: 본문이 있고, 소문자·'Specifically,'·각주 번호로 시작하거나 사람이 지정한 행."""
    full = str(raw.get("wl_body_full") or "")
    return bool(full) and (explicit or starts_mid_sentence(full) or starts_after_cut_head(full)
                           or str(raw.get("wl_violations_status") or "") == "body_head_truncated")


def old_body_inside_new(old_full: str, new_full: str, probe_chars: int = 200) -> bool:
    """옛(잘린) 본문의 앞 `probe_chars` 자가 새 본문 안에 그대로 있는가 — 같은 편지를 다시 받았다는 대조.
    새 본문이 옛 본문의 **앞쪽을 더한** 것일 때만 참이다(다른 글이 오면 거짓 → 쓰지 않는다)."""
    probe = normalize_whitespace(old_full)[:probe_chars]
    return bool(probe) and probe in normalize_whitespace(new_full)


def first_403_date(raw: dict[str, Any], collected_at: str) -> date | None:
    """이 행에서 403 을 처음 본 날. 모르면 None(→ 오늘을 첫 관측일로 표식한다).

    `fetch-403:since=D`·`fetch-403:permanent since=D` → D · 라이브 수집이 남긴 맨 `fetch-403`
    → 적재일(그때 403 이었다) · 사유가 없거나 다른 사유면 None."""
    status = str(raw.get("wl_body_status") or "")
    text = ""
    if status.startswith(STATUS_403 + ":"):
        m = _403_SINCE_RE.search(status)
        text = m.group(1) if m else ""
    elif status == STATUS_403:
        text = str(collected_at or "")[:10]
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def next_403_status(raw: dict[str, Any], collected_at: str, today: date) -> str:
    """오늘 또 403 을 받은 행의 새 표식(순수 함수). 저장 표식과 같으면 쓸 필요가 없다."""
    since = first_403_date(raw, collected_at)
    if since is None:
        return f"{STATUS_403}:since={today.isoformat()}"
    if (today - since).days >= PERMANENT_403_AFTER_DAYS:
        return f"{_403_PERMANENT_PREFIX} since={since.isoformat()}"
    return str(raw.get("wl_body_status") or "")


# ---------------------------------------------------------------------------
# 지연 import 간접층 — collect_intake 는 무겁고 import 시 환경을 읽으므로, 테스트가 이 모듈
# 속성만 패치해 net-free 로 돌 수 있게 얇게 감싼다(backfill_483_ocr_recovery 와 동일 관례).
# ---------------------------------------------------------------------------


def _fetch_letter(url: str) -> tuple[str, str, str]:
    """편지 페이지 1회 GET(수집기의 재시도 포함) → (excerpt, full, status).

    excerpt·전문 추출기는 같은 HTML 에서 돌린다 — 라이브 수집은 플래그별로 GET 을 두 번
    하지만, 회수에서 같은 페이지를 두 번 받을 이유는 없다(추출 함수는 동일).
    """
    import collect_intake as ci
    html_text, status = ci._fetch_wl_letter_html(url, "(회수)")
    if not html_text:
        return "", "", status
    excerpt = ci._extract_wl_body_excerpt(html_text)
    full = ci._extract_wl_body_full(html_text)
    if not full:
        return excerpt, "", ci.WL_BODY_STATUS_NO_ANCHOR
    return excerpt, full, ci.WL_BODY_STATUS_OK


def _rebuild_item(raw: dict[str, Any], excerpt: tuple[str, str], full: tuple[str, str]) -> Any:
    """저장 raw + 새 본문 → 라이브 수집과 **같은 함수**(`build_wl_item`)로 IntakeItem(공용 `raw_body_followup`)."""
    return rbf.rebuild_wl_item(raw, excerpt=excerpt, full=full)


# ---------------------------------------------------------------------------
# Supabase
# ---------------------------------------------------------------------------


def _fetch_raw_signals(base_url: str, service_key: str, *, with_body: bool = False,
                       page_size: int = _DEFAULT_PAGE_SIZE,
                       ids: list[str] | None = None) -> list[dict[str, Any]]:
    """source='FDA Warning Letter' 중 raw_json 에 `wl_body_full` 문자열이 없는 행(서버 좁히기).

    `with_body` 면 반대로 본문이 있는 행(`--rebuild-body-start`)."""
    def fetch(filters: dict[str, str]) -> list[dict[str, Any]]:
        return fsb._fetch_all_pages(
            base_url, service_key, "raw_signals",
            select="raw_signal_id,document_id,collected_at,raw_sha256,raw_json,row_json",
            page_size=page_size, order="raw_signal_id.asc",
            extra_params={"source": f"eq.{SOURCE_FDA_WL}", **filters},
        )

    if ids is None:
        return fetch({"raw_json": ("like" if with_body else "not.like") + ".*wl_body_full*"})
    rows: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), 50):
        values = ",".join(json.dumps(value, ensure_ascii=False) for value in ids[start:start + 50])
        for row in fetch({"or": f"(raw_signal_id.in.({values}),document_id.in.({values}))"}):
            rows[row["raw_signal_id"]] = row
    return list(rows.values())


def _find_missing_wl_rows(
    ids: set[str], *, sleeper: Sleeper, delay_seconds: float, deadline_reached: Callable[[], bool],
) -> Iterator[dict[str, Any]]:
    """Yield metadata for requested IDs only, using the window backfill's FDA listing."""
    import collect_fda_backfill as backfill

    if deadline_reached():
        return
    remaining = set(ids)
    sleeper(delay_seconds)
    config = backfill._wl_listing_config()
    offset, size, draw = 0, 100, 1
    previous_page = None
    while remaining and not deadline_reached():
        sleeper(delay_seconds)
        data = backfill._wl_listing_page(config, offset, size, draw=draw)
        rows = data.get("data")
        if not isinstance(rows, list) or (rows and rows == previous_page):
            raise RuntimeError("wl-datatables-invalid-page")
        for entry in rows:
            nrow = backfill._wl_row_from_ajax(entry)
            if not nrow or not nrow["wl_href"]:
                continue
            doc_id = backfill._wl_document_id(nrow)
            if doc_id not in remaining and not any(value.startswith("rawsig-") for value in remaining):
                continue
            verdict, gated = backfill._wl_gate(nrow)
            if gated:
                continue
            item = backfill._wl_item_from_row(nrow, verdict, None, None)
            row = findings_store.raw_signal_from_intake_item(
                item, collected_at=datetime.now(timezone.utc).isoformat(),
            )
            matched = remaining & _row_ids(row)
            if matched:
                remaining.difference_update(matched)
                yield row
        offset += len(rows)
        total = data.get("recordsFiltered", data.get("recordsTotal"))
        if not rows or (isinstance(total, int) and offset >= total) or (total is None and len(rows) < size):
            break
        previous_page = rows
        draw += 1


def _insert_missing_wl(base: str, service_key: str, record: dict[str, Any], *,
                       row: dict[str, Any]) -> tuple[int, list[dict[str, Any]] | None, str]:
    from collect_fda_backfill import _post_raw_signals
    from grm_findings import validate_raw_signal

    if validate_raw_signal(record):
        return 0, None, "invalid_record"
    errors: list[str] = []
    inserted = _post_raw_signals(base, service_key, [record], errors)
    if errors or not inserted:
        return 0, None, "insert_failed" if errors else "insert_conflict"
    return 201, None, ""


def _upsert_raw_signal(base_url: str, service_key: str, record: dict[str, Any], *,
                       row: dict[str, Any] | None = None,
                       timeout: int = DEFAULT_TIMEOUT_SECONDS,
                       ) -> tuple[int, list[dict[str, Any]] | None, str]:
    """제자리 교체 — [원문 갱신 규칙 R3 2026-11-12] raw_signal_apply_version 경유(옛 판 보관·지문 검증).

    예전 merge-duplicates upsert 는 옛 판을 남기지 않았다. 반환 모양은 그대로다.
    """
    del timeout
    return rv.apply_record(base_url, service_key, record, row, change_kind="reextract",
                           changed_by=rv.run_label("backfill_wl_body_recovery"),
                           reason="wl_body_recovery")


def _is_broad_failure(report: WlBodyRecoveryReport) -> bool:
    """fda.gov 전면 차단 같은 인프라성 실패를 조용히 넘기지 않는다(483 회수와 같은 규약).

    표본이 충분하면(3건+) '본문을 못 받음(still_empty)'도 실패로 센다 — 절반 이상이 403·5xx 면
    러너가 막힌 것이다. 표본이 작을 때는 재구성·쓰기 실패(failed)만 본다: 끈질긴 403 편지
    한 통이 매일 경보를 울리게 두지 않는다(그 편지는 리포트의 still_empty 에 남는다)."""
    if report.attempted == 0:
        return False
    if report.attempted < _BROAD_FAILURE_MIN_ATTEMPTS:
        return report.failed == report.attempted
    bad = report.failed + report.still_empty
    return (bad / report.attempted) >= _BROAD_FAILURE_RATIO


def _write(report: WlBodyRecoveryReport, *, label: str, row: dict[str, Any], item: Any,
           base: str, service_key: str, dry_run: bool,
           upsert_fn: Callable[..., tuple[int, list[dict[str, Any]] | None, str]],
           written: list[tuple[dict[str, Any], dict[str, Any]]] | None = None) -> bool:
    """재구성 item → 레코드 → id 검증 → (apply 면) upsert. 성공 여부.

    성공하면 (옛 행, 새 행) 을 `written` 에 더한다 — 끝에서 본문 교체 후속(`raw_body_followup`)이 받는다."""
    record = findings_store.raw_signal_from_intake_item(
        item, collected_at=str(row.get("collected_at") or ""),   # ★원본 시점 보존
    )
    if (str(record.get("raw_signal_id") or "") != str(row.get("raw_signal_id") or "")
            or str(record.get("document_id") or "") != str(row.get("document_id") or "")):
        report.id_mismatch += 1
        _bump(report, "raw_signal_id_mismatch")
        report.errors.append(f"{label}: raw_signal_id_mismatch")
        return False
    # 후속(raw_body_followup)이 받는 옛·새 행 — 조회는 칸을 좁혀 source·schema_version 이 없으므로 레코드
    # 칸을 바탕에 깔고, 옛 행은 읽은 원문·분류·지문으로 덮는다(추출기 검증에 필요한 칸이 둘 다 갖춰진다).
    new_row = dict(record)
    old_row = dict(record, raw_json=row.get("raw_json"),
                   row_json=row.get("row_json") or record.get("row_json"),
                   raw_sha256=row.get("raw_sha256") or record.get("raw_sha256"))
    if dry_run:
        if written is not None:
            written.append((old_row, new_row))
        return True
    try:
        _status, _returned, err = upsert_fn(base, service_key, record, row=row)
    except Exception as exc:  # noqa: BLE001
        err = f"raised:{type(exc).__name__}"
    if err:
        report.failed += 1
        _bump(report, f"upsert_failed:{err}")
        report.errors.append(f"{label}: upsert_failed:{err}")
        log("WARN", f"WL raw_signals upsert 실패 {label}: {err}")
        return False
    if written is not None:
        written.append((old_row, new_row))
    return True


def run(
    *,
    base_url: str,
    service_key: str,
    dry_run: bool,
    limit: int | None = None,
    delay_seconds: float = _DEFAULT_DELAY_SECONDS,
    doc_ids: list[str] | None = None,
    ids: list[str] | None = None,
    fetch_raw_signals: Callable[..., list[dict[str, Any]]] | None = None,
    fetch_letter: Callable[[str], tuple[str, str, str]] | None = None,
    find_missing: Callable[..., Iterator[dict[str, Any]]] | None = None,
    rebuild_item: Callable[..., Any] | None = None,
    upsert_raw_signal: Callable[..., tuple[int, list[dict[str, Any]] | None, str]] | None = None,
    insert_raw_signal: Callable[..., tuple[int, list[dict[str, Any]] | None, str]] | None = None,
    sleeper: Sleeper | None = None,
    today: date | None = None,
    rebuild_body_start: bool = False,
    time_budget_seconds: float | None = None,
    clock: Callable[[], float] | None = None,
    progress_cb: Callable[[WlBodyRecoveryReport], None] | None = None,
    followup_fn: Callable[..., tuple[dict[str, Any], dict[str, Any]]] | None = None,
    plan_sink: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[WlBodyRecoveryReport, int]:
    fetch_raw = fetch_raw_signals or _fetch_raw_signals
    letter_fn = fetch_letter or _fetch_letter
    rebuild_fn = rebuild_item or _rebuild_item
    upsert_fn = upsert_raw_signal or _upsert_raw_signal
    follow_fn = followup_fn or rbf.followup
    written: list[tuple[dict[str, Any], dict[str, Any]]] = []
    sleep_fn = sleeper or _default_sleep
    clock_fn = clock or time.monotonic
    t0 = clock_fn()
    today = today or datetime.now(timezone.utc).date()
    named = ids is not None
    pending = set(ids or [])

    report = WlBodyRecoveryReport(mode="dry_run" if dry_run else "apply", limit=limit,
                                  delay_seconds=delay_seconds,
                                  rebuild_body_start=rebuild_body_start, unresolved_ids=sorted(pending))
    base = _normalize_base_url(base_url)
    if base is None:
        report.errors.append("SUPABASE_URL must start with https://")
        return report, 2

    try:
        if named:
            rows = fetch_raw(base, service_key, ids=sorted(pending)) if pending else []
        else:
            rows = (fetch_raw(base, service_key, with_body=True) if rebuild_body_start
                    else fetch_raw(base, service_key))
    except (RuntimeError, ValueError) as exc:
        report.errors.append(str(exc))
        log("ERROR", f"WL 본문 회수 조회 실패: {exc}")
        return report, 2
    report.scanned = len(rows)

    wanted = pending.copy() if named else set(doc_ids or [])
    missing = wanted.copy()
    new_records: set[str] = set()

    targets: list[dict[str, Any]] = []
    for r in rows:
        matched = wanted & _row_ids(r)
        if named and not matched:
            continue
        raw = _json_object(r.get("raw_json"))
        if named:
            missing.difference_update(matched)
            if _named_complete(raw):
                report.skipped_complete += 1
                pending.difference_update(matched)
            else:
                targets.append(r)
        elif rebuild_body_start:
            if is_body_start_candidate(raw, explicit=bool(matched)):
                targets.append(r)
        elif is_recovery_candidate(raw, include_permanent_403=bool(doc_ids)):
            targets.append(r)
        elif not raw.get("wl_body_full"):
            report.skipped_definitive += 1
    if not named and wanted:
        targets = [r for r in targets if wanted & _row_ids(r)]
    if named and missing:
        finder = find_missing or _find_missing_wl_rows
        try:
            for r in finder(
                missing, sleeper=sleep_fn, delay_seconds=delay_seconds,
                deadline_reached=lambda: bool(time_budget_seconds and clock_fn() - t0 >= time_budget_seconds),
            ):
                matched = missing & _row_ids(r)
                if matched:
                    missing.difference_update(matched)
                    new_records.add(r["raw_signal_id"])
                    targets.append(r)
        except FdaBotBlockError:
            report.bot_blocked = True
            report.errors.append(f"FDA WL listing: {BOT_BLOCK_STATUS}")
            _bump(report, BOT_BLOCK_STATUS)
        except (RuntimeError, ValueError) as exc:
            report.errors.append(f"FDA WL listing failed: {type(exc).__name__}")
        if missing and not report.bot_blocked:
            report.errors.append("FDA WL: requested IDs absent from storage and unresolved in FDA listing")
    targets.sort(key=lambda r: str(r.get("raw_signal_id") or ""))
    report.candidates_total = len(targets)
    if limit is not None and limit > 0:     # 0 이하 = 전건(형제 백필과 같은 규약)
        report.deferred_docs.extend(str(r.get("document_id") or "") for r in targets[limit:])
        targets = targets[:limit]
    report.candidates = len(targets)
    report.time_budget_seconds = float(time_budget_seconds or 0)

    for idx, r in enumerate(targets):
        if report.bot_blocked:
            break
        label = str(r.get("document_id") or r.get("raw_signal_id") or "")
        is_new = r["raw_signal_id"] in new_records if named else False
        elapsed = clock_fn() - t0
        if time_budget_seconds and elapsed >= time_budget_seconds:
            # 예산 소진 — 이 행부터 끝까지는 다음 회차. 리포트는 정상으로 남는다.
            report.budget_exhausted = True
            report.deferred_docs.extend(str(x.get("document_id") or "") for x in targets[idx:])
            log("WARN", f"WL 회수 시간 예산 {time_budget_seconds:g}초 소진 — 남은 {len(targets) - idx}건은 다음 회차")
            break
        if progress_cb is not None and idx:
            report.elapsed_seconds = round(elapsed, 1)
            report.unresolved_ids = sorted(pending)
            progress_cb(report)
        raw = _json_object(r.get("raw_json"))
        unknown = sorted(set(raw) - KNOWN_RAW_KEYS)
        if unknown:
            report.unknown_keys += 1
            _bump(report, "unknown_raw_keys")
            report.errors.append(f"{label}: unknown_raw_keys:{','.join(unknown)}")
            continue
        url = str(raw.get("url") or "").strip()
        if not url:
            # 편지 URL 이 없는 행은 다시 읽을 곳이 없다 — 시도로 세지 않는다.
            _bump(report, "missing_url")
            continue

        report.attempted += 1
        sleep_fn(delay_seconds)
        try:
            excerpt, full, status = letter_fn(url)
        except FdaBotBlockError:
            excerpt, full, status = "", "", BOT_BLOCK_STATUS
        except Exception as exc:  # noqa: BLE001 — 건별 실패는 계속
            report.failed += 1
            _bump(report, f"fetch_raised:{type(exc).__name__}")
            report.errors.append(f"{label}: fetch_raised:{type(exc).__name__}")
            continue

        if status == BOT_BLOCK_STATUS:
            # [2026-11-24] fda.gov 가 막았다 — 같은 IP 로 더 두드리면 차단만 길어진다. 즉시 멈추고 알린다(남은 행은
            # 다음 실행에서 이어진다 — 쓴 행은 후보에서 빠지므로 멱등).
            report.bot_blocked = True
            report.stopped_at = label
            report.still_empty += 1
            _bump(report, BOT_BLOCK_STATUS)
            report.errors.append(f"{label}: {BOT_BLOCK_STATUS} — 이후 요청 중단")
            log("ERROR", f"{BOT_BLOCK_STATUS} ({label}) — 남은 행 요청을 중단합니다")
            break
        old_full = str(raw.get("wl_body_full") or "")
        if not full and (rebuild_body_start or is_new or (named and old_full)):
            # 있는 본문을 표식으로 덮지 않는다 — 이번에 못 받았으면 그대로 둔다.
            report.still_empty += 1
            _bump(report, status.split(":", 1)[0] or "empty")
            continue
        # 본문이 같아도 판정 구간의 시작 위치가 옛 규칙의 값이면 다시 저장한다 — 위치만 틀린 서한은 1·2번 지적이 빠진 채 남았다(4통).
        same_start = getattr(full, "positions", dict)() == stored_body(raw).positions()
        if rebuild_body_start and full == old_full and same_start:
            report.body_start_unchanged += 1
            continue
        if (rebuild_body_start or named) and full and body_shrunk(old_full, full):
            report.body_shrunk += 1               # 줄어드는 행은 쓰지 않는다
            _bump(report, "body_shrunk")
            report.body_changes.append({"raw_signal_id": str(r.get("raw_signal_id") or ""),
                                        "old_chars": len(old_full), "new_chars": len(full),
                                        "skipped": "shrunk"})
            continue
        if ((rebuild_body_start or named) and starts_after_cut_head(old_full)
                and not old_body_inside_new(old_full, full)):
            report.body_diverged += 1             # 다시 받은 글이 옛 본문을 품지 않는다 — 다른 글
            _bump(report, "body_diverged")
            report.body_changes.append({"raw_signal_id": str(r.get("raw_signal_id") or ""),
                                        "old_chars": len(old_full), "new_chars": len(full),
                                        "skipped": "diverged"})
            continue
        if not full:
            new_status = status
            if not is_definitive_status(status):
                # 403·5xx 가 또 났다 — 본문은 손대지 않고 다음 실행에 다시 본다.
                report.still_empty += 1
                _bump(report, status.split(":", 1)[0] or "empty")
                if status != STATUS_403:
                    continue
                # 403 만 표식을 관리한다(영구 403 정책 — 모듈 docstring).
                new_status = next_403_status(raw, str(r.get("collected_at") or ""), today)
                if new_status == str(raw.get("wl_body_status") or ""):
                    continue
            # 확정 사유·403 표식 — 기존 발췌는 살리고 사유 표식만 바꾼다.
            old_excerpt = str(raw.get("wl_body_excerpt") or "")
            excerpt_arg = (old_excerpt or excerpt, new_status)
            try:
                item = rebuild_fn(raw, excerpt_arg, ("", new_status))
            except Exception as exc:  # noqa: BLE001
                report.failed += 1
                _bump(report, f"rebuild_raised:{type(exc).__name__}")
                report.errors.append(f"{label}: rebuild_raised:{type(exc).__name__}")
                continue
            if not _write(report, label=label, row=r, item=item, base=base,
                          service_key=service_key, dry_run=dry_run, upsert_fn=upsert_fn,
                          written=written):
                continue
            if named and _named_complete(item.raw_payload):
                pending.difference_update(_row_ids(r))
            if is_permanent_403(new_status):
                report.permanent_403 += 1
                report.permanent_403_docs.append(label)
                log("WARN", f"WL 본문 영구 403 확정(매일 회수 중단) {label}: {new_status}")
            elif new_status != status:
                report.blocked_403_marked += 1
            else:
                report.status_resolved += 1
            continue

        try:
            # 발췌 앵커만 못 찾은 경우의 사유는 라이브 수집과 같은 no-anchor(전문은 확보).
            item = rebuild_fn(raw, (excerpt, "ok" if excerpt else "no-anchor"), (full, "ok"))
        except Exception as exc:  # noqa: BLE001
            report.failed += 1
            _bump(report, f"rebuild_raised:{type(exc).__name__}")
            report.errors.append(f"{label}: rebuild_raised:{type(exc).__name__}")
            continue
        payload = getattr(item, "raw_payload", {}) or {}
        violations = payload.get("wl_violations") or []
        complete = named and _named_complete(payload)
        if named and len(violations) < len(raw.get("wl_violations") or []):
            _bump(report, "violations_shrunk")
            continue
        if named and not complete and full == old_full:
            _bump(report, "violations_still_missing")
            continue
        write_fn = (insert_raw_signal or _insert_missing_wl) if is_new else upsert_fn
        if not _write(report, label=label, row=r, item=item, base=base,
                      service_key=service_key, dry_run=dry_run, upsert_fn=write_fn,
                          written=written):
            continue
        if complete:
            pending.difference_update(_row_ids(r))
        report.recovered += 1
        if rebuild_body_start:
            _payload = getattr(item, "raw_payload", {}) or {}
            _key = ("filled" if violations else str(_payload.get("wl_violations_status") or "unmarked"))
            report.head_rebuild[_key] = report.head_rebuild.get(_key, 0) + 1
            report.body_changes.append({
                "raw_signal_id": str(r.get("raw_signal_id") or ""),
                "old_chars": len(old_full), "new_chars": len(full)})
        report.violations_recovered += len(violations)
        if len(report.samples) < _MAX_SAMPLES:
            report.samples.append({
                "raw_signal_id": str(r.get("raw_signal_id") or ""), "document_id": label,
                "previous_status": str(raw.get("wl_body_status") or ""),
                "full_chars": len(full), "violations": len(violations),
                **({"old_head": old_full[:60], "new_head": full[:60]} if rebuild_body_start else {}),
            })

    # [본문 교체 후속] 쓴(dry-run 이면 쓸) 행 전부를 공용 함수로 — 분류 점검·findings 넣기·restore 계획.
    followup_failed = False
    if written:
        try:
            fu_summary, fu_plan = follow_fn(base, service_key, written, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 — 후속 실패는 경보로(본문 교체는 이미 끝났다)
            fu_summary, fu_plan = {"errors": [f"followup_raised:{type(exc).__name__}"]}, {"items": []}
            followup_failed = True
        report.followup = fu_summary
        report.restore_plan_items = len(fu_plan.get("items") or [])
        if plan_sink is not None and fu_plan.get("items"):
            plan_sink(fu_plan)
        followup_failed = followup_failed or bool(fu_summary.get("write_errors")) or bool(fu_summary.get("lookup_failed"))
    report.elapsed_seconds = round(clock_fn() - t0, 1)
    report.unresolved_ids = sorted(pending)
    report.deferred_next = len(report.deferred_docs)
    if report.attempted:
        report.avg_seconds_per_attempt = round(report.elapsed_seconds / report.attempted, 1)
    if progress_cb is not None:
        progress_cb(report)
    head = "[DRY] 교체 예정" if dry_run else "회수 upsert"
    log("INFO", f"WL 본문 {head} {report.recovered}건(위반 표제 {report.violations_recovered}건) "
                f"· 대상 {report.candidates}건 · 이번에도 못 받음 {report.still_empty}건 "
                f"· 확정 사유로 표식 교체 {report.status_resolved}건 · 영구 403 확정 "
                f"{report.permanent_403}건 · 실패 {report.failed}건")
    if named and report.unresolved_ids:
        print(f"::warning title=FDA WL named recovery::{len(report.unresolved_ids)} requested IDs unresolved",
              file=sys.stderr)
    return report, (1 if (_is_broad_failure(report) or followup_failed or report.unresolved_ids) else 0)


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="본문 없이 적재된 FDA Warning Letter raw_signals 행을 다시 받아 라이브 수집과 "
                    "같은 함수로 재구성해 제자리 upsert.")
    p.add_argument("--apply", action="store_true", default=False,
                   help="실제 upsert. 기본은 dry-run(조회·fetch·재구성까지, 쓰기 생략).")
    p.add_argument("--limit", type=int, default=None,
                   help="이번 실행의 문서 수 상한. 0 또는 미지정이면 전건.")
    p.add_argument("--delay-seconds", type=float, default=_DEFAULT_DELAY_SECONDS,
                   help=f"편지 요청 간 대기(초) — fda.gov 예의(기본 {_DEFAULT_DELAY_SECONDS:g}).")
    selection = p.add_mutually_exclusive_group()
    selection.add_argument("--doc-ids", default="",
                   help="선택: 처리할 raw_signal_id 또는 document_id 목록(공백/쉼표 구분). "
                        "지정하면 영구 403 표식 행도 다시 시도한다.")
    selection.add_argument("--ids", nargs="+", metavar="ID",
                           help="대조에서 발견한 WL raw_signal_id 또는 document_id 목록(공백/쉼표 구분).")
    selection.add_argument("--ids-json", type=Path, metavar="PATH",
                           help="번호 배열, missed/incomplete 배열, 또는 source-reconcile JSON 파일.")
    p.add_argument("--rebuild-body-start", action="store_true", default=False,
                   help="본문이 있지만 문장 중간(소문자)에서 시작하는 행(+ --doc-ids 지정 행)을 다시 "
                        "받아 재구성한다(수동 전용 — 모듈 docstring).")
    p.add_argument("--time-budget-seconds", type=float, default=DEFAULT_TIME_BUDGET_SECONDS,
                   help=f"이번 실행의 시간 예산(초, 기본 {DEFAULT_TIME_BUDGET_SECONDS:g} — 워크플로 제한 30분 안에 리포트가 "
                        "남게). 넘으면 남은 행은 deferred_docs 로 적고 정상 종료. 0 = 무제한.")
    p.add_argument("--report-path", help="JSON 리포트를 이 경로에도 기록(행마다 갱신 — 중간에 끊겨도 마지막 상태가 남는다).")
    p.add_argument("--plan-path", default="",
                   help="본문만 바뀐 findings 짝의 restore 계획(grm-wl-truncation-restore-plan/v1) 경로 — 항목이 있을 때만 쓴다.")
    p.add_argument("--supabase-url", help="미지정 시 $SUPABASE_URL")
    p.add_argument("--service-role-key", help="미지정 시 $SUPABASE_SERVICE_ROLE_KEY")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    ids = None
    if args.ids is not None or args.ids_json is not None:
        if args.rebuild_body_start:
            parser.error("--ids/--ids-json cannot be combined with --rebuild-body-start")
        try:
            ids = (_read_reconcile_ids(args.ids_json) if args.ids_json is not None
                   else _parse_doc_ids(" ".join(args.ids)))
        except (OSError, ValueError) as exc:
            parser.error(f"--ids-json: {exc}")
        if args.ids is not None and not ids:
            parser.error("--ids requires at least one ID")
    creds = _resolve_credentials(args)
    if creds is None:
        print("backfill_wl_body_recovery: --supabase-url/--service-role-key 또는 "
              "$SUPABASE_URL/$SUPABASE_SERVICE_ROLE_KEY 필요(dry-run 도 조회에 필요).",
              file=sys.stderr)
        return 2
    base_url, service_key = creds
    def _flush(rep: WlBodyRecoveryReport) -> None:
        if args.report_path:
            tmp = Path(args.report_path + ".tmp")
            tmp.write_text(json.dumps(asdict(rep), ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                           encoding="utf-8")
            tmp.replace(args.report_path)

    report, code = run(
        base_url=base_url, service_key=service_key, dry_run=not args.apply,
        limit=args.limit, delay_seconds=args.delay_seconds,
        doc_ids=_parse_doc_ids(args.doc_ids),
        ids=ids,
        rebuild_body_start=args.rebuild_body_start,
        time_budget_seconds=args.time_budget_seconds or None,
        progress_cb=_flush if args.report_path else None,
        plan_sink=(lambda plan: Path(args.plan_path).write_text(
            json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"))
        if args.plan_path else None,
    )
    payload = json.dumps(asdict(report), ensure_ascii=False, sort_keys=True, indent=2)
    print(payload)
    if args.report_path:
        Path(args.report_path).write_text(payload + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
