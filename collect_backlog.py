"""수집 상한 이월 대기열(수집 완전성 N4-2) — 상한에 걸려 그 실행에서 다 못 받은 몫을 남기고 닫는다.

원칙: **상한은 속도 조절이지 버림이 아니다.** 상한 밖 몫은 반드시 `collect_backlog`(migration 173)에
남고, 다 받아졌다는 증거가 생겨야 닫힌다.

기록(수집 실행 끝, collect_intake):
  - 수집기 health 의 상한 기록(`stats.collection_caps`, N4-1)에서 `cap_hit` 인 것만 본다.
  - 상한 밖 문서 번호를 아는 수집기(FDA 483 PDF)는 번호마다 kind='doc' 한 행.
  - 번호를 모르는 페이지 수집기(data.go.kr·WL 목록·OpenFDA 등)는 그 실행이 맡은 날짜 창을
    kind='window' 한 행으로 이월한다(item_key='window:<시작>..<끝>').
닫기(증거가 있는 곳에서만):
  - 'window' — 같은 소스의 **상한에 안 걸린** 뒤 실행이 그 창을 덮었을 때(COVERAGE_SOURCES 만).
    발췌·OCR 처럼 뒤 실행이 이미 받은 문서를 다시 보지 않는 상한은 덮음이 증거가 못 되므로 자동으로
    닫지 않는다 → N3 가 '사람 필요'로 올린다.
  - 'doc'(483) — 칸 대조(N2, field_contract)가 그 행을 '완전'으로 판정했을 때.
  - 원천 대조가 정상인 소스의 창 — N3 자동 메움 재대조(completeness_refill).

끄기·켜기: repo 변수 ENABLE_COLLECT_BACKLOG=true 일 때만 읽고 쓴다(migration 173 적용 뒤).
쓰기 실패는 수집을 막지 않는다(카운터로만 남는다).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping

import requests

TABLE = "collect_backlog"
DEFAULT_TIMEOUT_SECONDS = 15
_MAX_ATTEMPTS = 2
_WRITE_CHUNK = 200
_READ_PAGE = 1000
_READ_MAX_PAGES = 20

KIND_DOC = "doc"
KIND_WINDOW = "window"

# 상한 표시 이름(N4-1 cap_health label) → 대기열 소스 키. N3 자동 메움 경로 키와 같은 이름을 쓴다.
LABEL_TO_SOURCE = {
    "FDA 483 PDF": "fda483",
    "FDA 483 OCR": "fda483_ocr",
    "FDA WL 목록": "wl",
    "OpenFDA 회수": "openfda_recall",
    "EMA 발췌": "ema_excerpt",
    "MHRA 경보 본문": "mhra_alert",
    "ECA 발췌": "eca_excerpt",
    "WHOPIR 발췌": "whopir_excerpt",
    "식약처 행정처분": "mfds_admin",
    "식약처 회수": "mfds_recall",
    "식약처 GMP 적합판정": "mfds_gmp_cert",
    "식약처 안전성서한": "mfds_safety_letter",
    "식약처 GMP 실사": "mfds_gmp_inspection",
}

# 목록을 매번 처음부터 다시 훑는 수집기 — 상한에 안 걸린 뒤 실행이 같은 창을 덮으면 그 창은 다 받은 것이다.
COVERAGE_SOURCES = frozenset({
    "wl", "openfda_recall", "mfds_admin", "mfds_recall", "mfds_gmp_cert",
    "mfds_safety_letter", "mfds_gmp_inspection",
})


def enabled() -> bool:
    return (os.environ.get("ENABLE_COLLECT_BACKLOG") or "").strip().lower() == "true"


def window_key(start: str, end: str) -> str:
    return f"window:{start}..{end}"


@dataclass(frozen=True)
class Entry:
    source: str
    item_key: str
    kind: str
    window_start: str = ""
    window_end: str = ""
    official_url: str = ""
    cap_label: str = ""

    def row(self, seen_on: str) -> dict[str, Any]:
        return {
            "source": self.source, "item_key": self.item_key, "kind": self.kind,
            "window_start": self.window_start or None, "window_end": self.window_end or None,
            "official_url": self.official_url or None,
            "cap_label": self.cap_label or None, "seen_on": seen_on,
        }


def _iso(value: Any) -> str:
    if isinstance(value, date):
        return value.isoformat()
    s = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def entries_from_caps(caps: Mapping[str, Mapping[str, Any]], run_date: date) -> list[Entry]:
    """이번 실행의 상한 기록 → 이월할 행. 상한에 안 걸린 것은 하나도 안 만든다."""
    out: list[Entry] = []
    day = run_date.isoformat()
    for label, cap in caps.items():
        if not isinstance(cap, Mapping) or not cap.get("cap_hit"):
            continue
        source = LABEL_TO_SOURCE.get(label)
        if not source:
            # 표에 없는 새 상한도 버리지 않는다 — 이름만 키 꼴로 바꿔 창으로 남긴다.
            source = "cap_" + "".join(c if c.isalnum() and c.isascii() else "_" for c in label.lower())[:36]
            source = source.strip("_") or "cap_unknown"
        ids = [str(i) for i in cap.get("overflow_ids") or [] if str(i).strip()]
        if ids:
            urls = cap.get("overflow_urls") or {}
            out += [Entry(source, i, KIND_DOC, official_url=str(urls.get(i, "")), cap_label=label)
                    for i in dict.fromkeys(ids)]
            continue
        window = cap.get("window") or ()
        start = _iso(window[0]) if len(window) == 2 else ""
        end = _iso(window[1]) if len(window) == 2 else ""
        if not start or not end or end < start:
            start = end = day
        out.append(Entry(source, window_key(start, end), KIND_WINDOW, start, end, cap_label=label))
    return out


def covered(open_rows: Iterable[Mapping[str, Any]], caps: Mapping[str, Mapping[str, Any]]) -> list[dict[str, str]]:
    """상한에 **안 걸린** 이번 실행이 덮은 열린 창 → 닫을 키(COVERAGE_SOURCES 만)."""
    runs: dict[str, tuple[str, str]] = {}
    for label, cap in caps.items():
        source = LABEL_TO_SOURCE.get(label)
        window = (cap or {}).get("window") or ()
        if (source in COVERAGE_SOURCES and "cap_hit" in (cap or {}) and not cap.get("cap_hit")
                and len(window) == 2 and _iso(window[0]) and _iso(window[1])):
            runs[source] = (_iso(window[0]), _iso(window[1]))
    keys = []
    for r in open_rows:
        src, kind = str(r.get("source") or ""), str(r.get("kind") or "")
        if kind != KIND_WINDOW or src not in runs:
            continue
        a, b = _iso(r.get("window_start")), _iso(r.get("window_end"))
        lo, hi = runs[src]
        if a and b and lo <= a and b <= hi:
            keys.append({"source": src, "item_key": str(r["item_key"]), "resolved_by": "collect_coverage"})
    return keys


class Backlog:
    """PostgREST 얇은 클라이언트. 실패는 예외로 올리지 않고 last_error 로 남긴다."""

    def __init__(self, base_url: str, key: str, session: Any = None) -> None:
        self.base = str(base_url or "").strip().rstrip("/")
        self.key = str(key or "").strip()
        self.http = session or requests
        self.last_error = ""
        self.recorded = 0
        self.resolved = 0
        self.failed = 0

    @classmethod
    def from_env(cls, session: Any = None) -> "Backlog | None":
        if not enabled():
            return None
        url = os.environ.get("SUPABASE_URL") or os.environ.get("FINDINGS_SUPABASE_URL") or ""
        key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or ""
        b = cls(url, key, session)
        return b if b.base.lower().startswith("https://") and b.key else None

    def _headers(self) -> dict[str, str]:
        return {"apikey": self.key, "Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}

    def _send(self, method: str, url: str, **kw: Any) -> Any:
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                resp = getattr(self.http, method)(url, headers=self._headers(),
                                                  timeout=DEFAULT_TIMEOUT_SECONDS, **kw)
            except requests.exceptions.Timeout:
                if attempt < _MAX_ATTEMPTS:
                    continue
                self.last_error = "timeout"
                return None
            except requests.exceptions.RequestException as exc:
                self.last_error = type(exc).__name__
                return None
            if resp.status_code >= 500 and attempt < _MAX_ATTEMPTS:
                continue
            if resp.status_code >= 400:
                self.last_error = f"http_{resp.status_code}"
                return None
            try:
                return resp.json()
            except ValueError:
                return []
        self.last_error = "retry_exhausted"
        return None

    def load_open(self, sources: Iterable[str] | None = None) -> list[dict[str, Any]] | None:
        """열린 행 전부(None = 읽기 실패 — 호출부는 '모름'으로 다룬다, 0건과 다르다)."""
        params = {"select": "source,item_key,kind,window_start,window_end,official_url,first_seen,attempts",
                  "resolved_on": "is.null", "order": "source.asc,first_seen.asc,item_key.asc",
                  "limit": str(_READ_PAGE)}
        srcs = sorted(set(sources or ()))
        if srcs:
            params["source"] = f"in.({','.join(srcs)})"
        rows: list[dict[str, Any]] = []
        for page in range(_READ_MAX_PAGES):
            got = self._send("get", f"{self.base}/rest/v1/{TABLE}",
                             params={**params, "offset": str(page * _READ_PAGE)})
            if got is None:
                return None
            rows += [r for r in got if isinstance(r, dict)]
            if len(got) < _READ_PAGE:
                return rows
        self.last_error = "read_truncated"
        return None

    def _rpc(self, fn: str, arg: str, items: list[dict[str, Any]]) -> int:
        done = 0
        for i in range(0, len(items), _WRITE_CHUNK):
            batch = items[i:i + _WRITE_CHUNK]
            got = self._send("post", f"{self.base}/rest/v1/rpc/{fn}", json={arg: batch})
            if got is None:
                self.failed += len(batch)
                continue
            done += len(batch)
        return done

    def record(self, entries: Iterable[Entry], seen_on: date) -> int:
        rows = [e.row(seen_on.isoformat()) for e in entries]
        n = self._rpc("collect_backlog_record", "p_rows", rows) if rows else 0
        self.recorded += n
        return n

    def resolve(self, keys: Iterable[Mapping[str, str]], on: date | None = None) -> int:
        items = [{"source": k["source"], "item_key": k["item_key"], "resolved_by": k["resolved_by"],
                  "resolved_on": on.isoformat() if on else None} for k in keys]
        n = self._rpc("collect_backlog_resolve", "p_keys", items) if items else 0
        self.resolved += n
        return n

    def summary(self) -> dict[str, Any]:
        return {"recorded": self.recorded, "resolved": self.resolved, "failed": self.failed,
                "last_error": self.last_error}


def counts(open_rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """소스별 열린 수와 가장 오래된 첫 관측일(N6 '메우는 중(대기열 n)')."""
    out: dict[str, dict[str, Any]] = {}
    for r in open_rows:
        s = out.setdefault(str(r.get("source") or ""), {"open": 0, "oldest": ""})
        s["open"] += 1
        first = _iso(r.get("first_seen"))
        if first and (not s["oldest"] or first < s["oldest"]):
            s["oldest"] = first
    return out


def record_run(caps: Mapping[str, Mapping[str, Any]], run_date: date, *, session: Any = None) -> dict[str, Any]:
    """collect_intake 의 실행 끝 진입점. 꺼져 있으면 아무것도 안 한다. 예외를 올리지 않는다."""
    client = Backlog.from_env(session)
    if client is None:
        return {"enabled": False}
    out: dict[str, Any] = {"enabled": True}
    try:
        entries = entries_from_caps(caps, run_date)
        client.record(entries, run_date)
        sources = {LABEL_TO_SOURCE[l] for l in caps if l in LABEL_TO_SOURCE} & COVERAGE_SOURCES
        if sources:
            open_rows = client.load_open(sources)
            if open_rows is not None:
                fresh = {(e.source, e.item_key) for e in entries}
                keys = [k for k in covered(open_rows, caps) if (k["source"], k["item_key"]) not in fresh]
                client.resolve(keys, run_date)
        out["entries"] = len(entries)
    except Exception as exc:  # noqa: BLE001 — 대기열은 부가 장치(수집을 막지 않는다)
        client.last_error = type(exc).__name__
    out.update(client.summary())
    return out
