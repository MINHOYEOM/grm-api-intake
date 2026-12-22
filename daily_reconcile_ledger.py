"""수집기 health와 정본 DB를 대조해 날짜별 장부를 만든다."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

from collect_mfds_admin_action import DATASET_URL as ADMIN_DATASET_URL
from collect_mfds_admin_action import GRM_PROBLEM_PREFIX
from collect_mfds_recall import DATASET_URL as RECALL_DATASET_URL
from grm_common import SOURCE_MFDS


DATASET_URLS = {"mfds_admin": ADMIN_DATASET_URL, "mfds_recall": RECALL_DATASET_URL}
SUPPORTED_SOURCES = tuple(DATASET_URLS)


def _count(value: object) -> int | None:
    if type(value) is int and value >= 0:
        return value
    return None


def _date(value: object) -> date | None:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def _window(health: Mapping[str, object]) -> tuple[date, date] | None:
    start = _date(health.get("window_start"))
    end = _date(health.get("window_end"))
    return (start, end) if start and end and start <= end else None


def _source_status(health: Mapping[str, object]) -> str:
    if health.get("failed") is True or not _window(health) or not _count(health.get("pages_seen")):
        return "unavailable"
    warnings = health.get("page_warnings")
    if health.get("truncated") is not False or not isinstance(warnings, (list, tuple)) or warnings:
        return "incomplete"
    total = _count(health.get("total_count"))
    raw = _count(health.get("raw_count"))
    window = _count(health.get("window_count"))
    excluded = _count(health.get("excluded_count"))
    duplicates = _count(health.get("duplicate_count"))
    collected = _count(health.get("collected"))
    # data.go.kr 파서는 totalCount 누락도 0으로 기록한다.
    if not total or None in (raw, window, excluded, duplicates, collected):
        return "unavailable"
    if total != raw or window > raw or window != excluded + duplicates + collected:
        return "incomplete"
    return "measured"


ID_LIST_CAP = 50  # 장부에 남기는 id 목록 상한(전체 건수는 *_count 에 따로 남는다)


def _collected_ids(health: Mapping[str, object]) -> set[str] | None:
    """수집기가 이번 창에서 실제로 모은 document_id 집합. 없거나 건수가 안 맞으면 None(건수 비교로 후퇴)."""
    ids = health.get("collected_ids")
    if not isinstance(ids, (list, tuple)) or not all(isinstance(i, str) and i for i in ids):
        return None
    unique = set(ids)
    return unique if len(unique) == len(ids) == _count(health.get("collected")) else None


def build_daily_rows(
    day: date,
    source_health: Mapping[str, Mapping[str, object] | None],
    db_counts: Mapping[str, int | None],
    db_ids: Mapping[str, set[str] | None] | None = None,
) -> list[dict[str, str | int | bool | None]]:
    """같은 수집 기간의 원천과 DB 를 비교한다.

    수집기가 id 목록(collected_ids)을 남기고 DB id 집합이 있으면 **id 집합으로** 비교한다:
    경보 대상은 `원천에는 있는데 DB 에는 없는 id`(진짜 누락)뿐이다. DB 에만 있는 id(규칙 변경으로
    제외된 행·원천이 사유 문구를 고쳐 id 가 바뀐 고아 행)는 사람이 볼 수 있게 남기되 경보하지 않는다.
    건수 비교는 그런 행이 하나만 있어도 매일 차이를 만들어 가짜 경보를 냈다.
    id 목록이 없으면 종전 건수 비교를 쓴다.
    """
    rows = []
    for source in SUPPORTED_SOURCES:
        health = source_health.get(source) or {}
        window = _window(health)
        window_count = _count(health.get("window_count"))
        excluded_count = _count(health.get("excluded_count"))
        duplicate_count = _count(health.get("duplicate_count"))
        db_count = _count(db_counts.get(source))
        status = _source_status(health)
        difference = unexplained_difference = None
        collected_ids = _collected_ids(health)
        db_id_set = (db_ids or {}).get(source)
        id_mode = collected_ids is not None and db_id_set is not None
        missing = extra = None
        if status == "measured":
            if id_mode:
                missing = sorted(collected_ids - db_id_set)
                extra = sorted(db_id_set - collected_ids)
                difference = window_count - len(db_id_set)
                unexplained_difference = len(missing)
            elif db_count is None:
                status = "unavailable"
            else:
                difference = window_count - db_count
                unexplained_difference = difference - excluded_count - duplicate_count
        warnings = health.get("page_warnings")
        truncated = health.get("truncated")
        rows.append({
            "day": day.isoformat(),
            "source": source,
            "window_start": window[0].isoformat() if window else None,
            "window_end": window[1].isoformat() if window else None,
            "source_total": _count(health.get("total_count")),
            "source_count": window_count,
            "db_count": db_count,
            "excluded_count": excluded_count,
            "duplicate_count": duplicate_count,
            "difference": difference,
            "unexplained_difference": unexplained_difference,
            "measurement_status": status,
            "pages_seen": _count(health.get("pages_seen")),
            "truncated": truncated if isinstance(truncated, bool) else None,
            "page_warning_count": len(warnings) if isinstance(warnings, (list, tuple)) else None,
            **({
                "reconcile_mode": "id_set",
                "missing_count": len(missing),
                "extra_in_db_count": len(extra),
                "missing_ids": missing[:ID_LIST_CAP],
                "extra_in_db_ids": extra[:ID_LIST_CAP],
            } if missing is not None else {}),
        })
    return rows


def _db_count(base_url: str, headers: dict[str, str], source: str, window: tuple[date, date]) -> int | None:
    start, end = window
    response = requests.head(
        f"{base_url}/rest/v1/raw_signals",
        headers={**headers, "Prefer": "count=exact"},
        params={
            "select": "raw_signal_id",
            "source": f"eq.{SOURCE_MFDS}",
            "official_url": f"eq.{DATASET_URLS[source]}",
            "and": f"(published_date.gte.{start},published_date.lte.{end})",
        },
        timeout=15,
    )
    response.raise_for_status()
    total = response.headers.get("Content-Range", "").rpartition("/")[2]
    return int(total) if total.isascii() and total.isdecimal() else None


def _db_ids(base_url: str, headers: dict[str, str], source: str, window: tuple[date, date]) -> set[str] | None:
    """창 안 DB document_id 집합. 읽기 실패·형식 이상이면 None(측정 불가로 후퇴)."""
    start, end = window
    found: set[str] = set()
    offset = 0
    while True:
        response = requests.get(
            f"{base_url}/rest/v1/raw_signals",
            headers=headers,
            params={
                "select": "document_id",
                "source": f"eq.{SOURCE_MFDS}",
                "official_url": f"eq.{DATASET_URLS[source]}",
                "and": f"(published_date.gte.{start},published_date.lte.{end})",
                "order": "document_id.asc",
                "limit": "1000",
                "offset": str(offset),
            },
            timeout=15,
        )
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list):
            return None
        for row in rows:
            doc = row.get("document_id") if isinstance(row, dict) else None
            if not isinstance(doc, str) or not doc:
                return None
            found.add(doc)
        if len(rows) < 1000:
            return found
        offset += 1000



# 회수 '옛 판 의심': DB 에만 있는 회수 행 가운데 같은 업체·제품(품목코드) 행이 원천에 지금 있는 것.
# 식약처가 사유·회수명령일을 고쳐 올리면 새 id 가 생기고 옛 행이 고아로 남는다(안정 키는 날짜가
# 바뀌면 못 잇는다). 사람이 보도록 건수만 드러낸다 — 자동 병합·자동 숨김은 하지 않는다.
def _item_key(raw_json: object) -> tuple[str, str, str] | None:
    try:
        data = json.loads(raw_json) if isinstance(raw_json, str) else None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    firm, product = str(data.get("ENTRPS") or "").strip(), str(data.get("PRDUCT") or "").strip()
    return (firm, product, str(data.get("ITEM_SEQ") or "").strip()) if firm and product else None


def stale_version_suspects(extra_ids: list[str], collected_ids: set[str],
                           raw_by_id: Mapping[str, object]) -> list[str]:
    """DB 에만 있는 id 중 같은 업체·제품 행이 원천(collected)에 있는 것."""
    live = {k for i in collected_ids if (k := _item_key(raw_by_id.get(i))) is not None}
    return sorted(i for i in extra_ids if (k := _item_key(raw_by_id.get(i))) is not None and k in live)


def _raw_json_by_id(base_url: str, headers: dict[str, str], ids: set[str]) -> dict[str, object]:
    out: dict[str, object] = {}
    ordered = sorted(ids)
    for start in range(0, len(ordered), 50):
        response = requests.get(
            f"{base_url}/rest/v1/raw_signals", headers=headers,
            params={"select": "document_id,raw_json", "source": f"eq.{SOURCE_MFDS}",
                    "document_id": f"in.({','.join(ordered[start:start + 50])})"},
            timeout=15)
        response.raise_for_status()
        out.update({r["document_id"]: r.get("raw_json") for r in response.json()
                    if isinstance(r, dict) and isinstance(r.get("document_id"), str)})
    return out


# 같은 날 재실행이 앞선 측정을 지우지 않게 — 장부는 하루 1행(day 키)이고 upsert 는 보낸 칸만 덮는다.
# 새 값이 measured 면 새 값이 이긴다. 새 값이 측정 불가인데 그날 칸이 이미 measured 면 그 칸을 남기고,
# 이번 실행이 측정하지 못했다는 사실만 그 칸 안(rerun_unmeasured)에 붙인다(스키마 변경 없음 — jsonb 칸).
# 그날 행을 읽지 못하면 측정 불가 칸만 빼고 저장한다(있을지 모를 앞선 측정을 덮지 않는다).
RERUN_NOTE_KEY = "rerun_unmeasured"


def _read_day(base_url: str, headers: dict[str, str], day: date) -> dict | None:
    """그날 장부 행. 행이 없으면 {} · 읽기 실패면 None."""
    try:
        response = requests.get(
            f"{base_url}/rest/v1/coverage_daily", headers=headers,
            params={"select": ",".join(("day", *SUPPORTED_SOURCES)), "day": f"eq.{day}"}, timeout=15)
        response.raise_for_status()
        rows = response.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(rows, list):
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def protect_measured(ledger: dict, existing: dict | None, run_id: str = "") -> tuple[dict, list[str]]:
    """저장할 payload 와 로그 줄. existing: 그날 저장된 행({} = 없음, None = 읽기 실패)."""
    payload = dict(ledger)
    notes: list[str] = []
    for source in SUPPORTED_SOURCES:
        new = ledger.get(source)
        status = new.get("measurement_status") if isinstance(new, dict) else None
        if status == "measured":
            continue
        if existing is None:
            payload.pop(source, None)
            notes.append(f"{source}: 그날 장부 행을 읽지 못해 이번 측정 불가({status}) 칸은 저장하지 않음")
            continue
        old = existing.get(source)
        if isinstance(old, dict) and old.get("measurement_status") == "measured":
            payload[source] = {**old, RERUN_NOTE_KEY: {"measurement_status": status, "run_id": run_id}}
            notes.append(f"{source}: 같은 날 앞선 측정을 남김 — 이번 실행은 측정 불가({status})")
    return payload, notes

def _save(base_url: str, headers: dict[str, str], ledger: dict) -> None:
    response = requests.post(
        f"{base_url}/rest/v1/coverage_daily",
        headers={**headers, "Prefer": "resolution=merge-duplicates,return=minimal"},
        params={"on_conflict": "day"},
        json=ledger,
        timeout=15,
    )
    response.raise_for_status()


def _alert(day: date, mismatches: list[dict]) -> None:
    title = _alert_title(day)
    issues = subprocess.run(
        ["gh", "issue", "list", "--state", "all", "--search", f'"{title}" in:title',
         "--json", "title"],
        check=True, capture_output=True, text=True, encoding="utf-8", timeout=15,
    )
    if any(issue["title"] == title for issue in json.loads(issues.stdout)):
        return
    body = [
        f"- {row['source']} ({row['window_start']} ~ {row['window_end']}) "
        + (f"원천에는 있고 DB에 없는 문서 {row['missing_count']}건 "
           f"(DB에만 있는 문서 {row['extra_in_db_count']}건은 경보 대상 아님) / "
           f"설명되지 않은 차이 {row['unexplained_difference']}건"
           if row.get("reconcile_mode") == "id_set" else
           f"원천 {row['source_count']}건 / DB {row['db_count']}건 / "
           f"제외 {row['excluded_count']}건 / 중복 {row['duplicate_count']}건 / "
           f"설명되지 않은 차이 {row['unexplained_difference']}건")
        for row in mismatches
    ]
    run_id = os.environ.get("GITHUB_RUN_ID")
    server = os.environ.get("GITHUB_SERVER_URL")
    repository = os.environ.get("GITHUB_REPOSITORY")
    if run_id and server and repository:
        body.append(f"\n수집 실행: {server}/{repository}/actions/runs/{run_id}")
    subprocess.run(
        ["gh", "issue", "create", "--title", title, "--body", "\n".join(body),
         "--label", "grm-intake,automation-warning"],
        check=True, timeout=15,
    )


# --------------------------------------------------------------------------- 해소된 날짜 이슈 닫기
# 날짜별 이슈는 제목이 날마다 달라 다음 날 정상이어도 그대로 남는다. 그날 장부 행이 id 대조이고
# 놓친 id 목록이 **완전**(missing_count == len(missing_ids))하며 그 id 가 **모두** 지금 DB 또는
# 제외 장부에 있을 때만 근거 댓글을 달고 닫는다. 건수 비교 시절 행·목록이 잘린 행·측정 불가 행은
# 판정하지 않고 그대로 둔다(닫지 않는다). 공개 저장소이므로 댓글에는 id 를 싣지 않는다.
ALERT_TITLE_STEM = "식약처 일별 수집 대조 — "
CLOSE_SCAN_LIMIT = 30


def _alert_title(day: date) -> str:
    return f"{GRM_PROBLEM_PREFIX} {ALERT_TITLE_STEM}{day}"


def close_evidence(ledger_row: Mapping[str, object], present: set[str]) -> list[str] | None:
    """그날 장부 행으로 이슈를 닫을 근거 줄들. 닫을 수 없으면 None.

    **모든** 대조 소스가 그날 id 대조로 측정되어야 한다. 한 소스라도 행이 없거나(꺼진 날 포함)
    측정 불가·건수 비교면 닫지 않는다 — 같은 날 재실행이 앞선 측정(놓침)을 측정 불가로 덮으면
    놓침 근거가 장부에서 사라진 뒤라, 나머지 소스만 보고 닫으면 잘못 닫는다.
    """
    lines: list[str] = []
    for source in SUPPORTED_SOURCES:
        row = ledger_row.get(source)
        if not isinstance(row, dict) or row.get("measurement_status") != "measured" \
                or row.get("reconcile_mode") != "id_set":
            return None
        ids = row.get("missing_ids")
        count = _count(row.get("missing_count"))
        if count is None or not isinstance(ids, list) or len(ids) != count \
                or not all(isinstance(i, str) and i for i in ids):
            return None              # 목록이 잘렸거나 없다
        if any(i not in present for i in ids):
            return None              # 아직 DB 에도 제외 장부에도 없는 id 가 있다
        lines.append(
            f"- {source} ({row.get('window_start')} ~ {row.get('window_end')}): id 대조, "
            f"원천에는 있고 DB 에 없던 문서 {count}건이 모두 지금 DB 또는 제외 장부에 있음")
    return lines


def _ledger_row(base_url: str, headers: dict[str, str], day: date) -> dict | None:
    response = requests.get(
        f"{base_url}/rest/v1/coverage_daily", headers=headers,
        params={"select": "*", "day": f"eq.{day}"}, timeout=15)
    response.raise_for_status()
    rows = response.json()
    return rows[0] if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict) else None


def _present_ids(base_url: str, headers: dict[str, str], ids: set[str]) -> set[str]:
    found: set[str] = set()
    for table in ("raw_signals", "intake_exclusion"):
        ordered = sorted(ids)
        for start in range(0, len(ordered), 50):
            chunk = ordered[start:start + 50]
            response = requests.get(
                f"{base_url}/rest/v1/{table}", headers=headers,
                params={"select": "document_id", "source": f"eq.{SOURCE_MFDS}",
                        "document_id": f"in.({','.join(chunk)})"},
                timeout=15)
            response.raise_for_status()
            found |= {r["document_id"] for r in response.json()
                      if isinstance(r, dict) and isinstance(r.get("document_id"), str)}
    return found


def close_resolved(base_url: str, headers: dict[str, str], today: date) -> int:
    """열린 날짜 이슈 중 근거가 선 것만 닫는다. 닫은 수를 돌려준다(실패는 호출자가 경고로만 남긴다)."""
    listed = subprocess.run(
        ["gh", "issue", "list", "--state", "open", "--limit", "100",
         "--search", f'"{ALERT_TITLE_STEM.strip(" —")}" in:title', "--json", "number,title"],
        check=True, capture_output=True, text=True, encoding="utf-8", timeout=15)
    issues = []
    for issue in json.loads(listed.stdout):
        title = issue.get("title", "")
        prefix = f"{GRM_PROBLEM_PREFIX} {ALERT_TITLE_STEM}"
        day = _date(title[len(prefix):]) if title.startswith(prefix) else None
        if day and day <= today and title == _alert_title(day):
            issues.append((day, issue["number"]))
    closed = 0
    for day, number in sorted(issues, reverse=True)[:CLOSE_SCAN_LIMIT]:   # 최신부터(오래 남은 건수 비교 이슈가 앞을 막지 않게)
        row = _ledger_row(base_url, headers, day)
        if row is None:
            continue
        wanted = {i for s in SUPPORTED_SOURCES if isinstance(row.get(s), dict)
                  for i in (row[s].get("missing_ids") or []) if isinstance(i, str) and i}
        lines = close_evidence(row, _present_ids(base_url, headers, wanted) if wanted else set())
        if not lines:
            continue
        body = "\n".join([f"{day} 장부 행 기준으로 놓침이 해소되어 닫습니다.", *lines])
        subprocess.run(["gh", "issue", "close", str(number), "--comment", body], check=True, timeout=15)
        closed += 1
    return closed


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--health", type=Path, default=os.environ.get("GRM_HEALTH_JSON", "grm-health.json"))
    parser.add_argument("--collection-failed", action="store_true")
    parser.add_argument("--apply", action="store_true", help="장부 저장 및 차이 경보")
    args = parser.parse_args(argv)
    try:
        payload = json.loads(args.health.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"수집 health를 읽을 수 없어 측정 불가로 기록합니다 ({type(error).__name__}).", file=sys.stderr)
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    day = _date(payload.get("run_date_kst")) or datetime.now(timezone(timedelta(hours=9))).date()
    source_health = payload.get("mfds_reconcile_health")
    if not isinstance(source_health, dict):
        source_health = {}
    run_health = payload.get("health")
    collection_failed = args.collection_failed or (
        isinstance(run_health, dict) and run_health.get("status") == "failure"
    )
    source_health = {
        source: {**health, **({"failed": True} if collection_failed else {})}
        for source, health in source_health.items() if isinstance(health, dict)
    }
    base_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    configured = base_url.startswith("https://") and bool(key)
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    db_counts = {}
    db_ids = {}
    lookup_failed = False
    for source in SUPPORTED_SOURCES:
        health = source_health.get(source, {})
        window = _window(health)
        if configured and window and _source_status(health) == "measured":
            try:
                if _collected_ids(health) is not None:
                    db_ids[source] = _db_ids(base_url, headers, source, window)
                    ok = db_ids[source] is not None
                else:
                    db_counts[source] = _db_count(base_url, headers, source, window)
                    ok = db_counts[source] is not None
            except (requests.RequestException, ValueError):
                ok = False
            if not ok:
                lookup_failed = True
                print(f"{source}: DB 건수를 확인할 수 없어 측정 불가로 기록합니다.", file=sys.stderr)

    rows = build_daily_rows(day, source_health, db_counts, db_ids)
    for row in rows:
        extra = row.get("extra_in_db_ids")
        collected = _collected_ids(source_health.get(row["source"], {}))
        if row["source"] != "mfds_recall" or not extra or collected is None or not configured:
            continue
        try:
            raw = _raw_json_by_id(base_url, headers, set(extra) | collected)
        except (requests.RequestException, ValueError):
            continue
        suspects = stale_version_suspects(extra, collected, raw)
        row["stale_version_suspect_count"] = len(suspects)
        row["stale_version_suspect_ids"] = suspects
        if suspects:
            print(f"{row['source']}: 원천에서 사라졌고 같은 업체·제품 행이 원천에 있는 DB 행 "
                  f"{len(suspects)}건(옛 판 의심, 사람 확인 필요 — 자동 처리 없음)", file=sys.stderr)
    ledger = {"day": day.isoformat(), **{row["source"]: row for row in rows}}
    # 공개 저장소의 Actions 로그에는 id 목록 없이 건수만 찍는다(목록은 장부 행에만 남는다).
    print(json.dumps({
        key: ({k: v for k, v in value.items() if not k.endswith("_ids")} if isinstance(value, dict) else value)
        for key, value in ledger.items()
    }, ensure_ascii=False))
    if not args.apply or payload.get("dry_run") is True:
        return 0
    if not configured:
        parser.error("--apply에는 SUPABASE_URL(HTTPS)과 SUPABASE_SERVICE_ROLE_KEY가 필요합니다.")
    payload, notes = protect_measured(ledger, _read_day(base_url, headers, day),
                                      os.environ.get("GITHUB_RUN_ID", ""))
    for note in notes:
        print(note, file=sys.stderr)
    try:
        _save(base_url, headers, payload)
    except requests.RequestException as error:
        print(f"대조 장부 저장 실패 ({type(error).__name__}).", file=sys.stderr)
        return 1
    mismatches = [row for row in rows if row["unexplained_difference"] not in (None, 0)]
    if mismatches:
        _alert(day, mismatches)
    if not os.environ.get("GH_TOKEN"):
        return int(lookup_failed)    # gh 인증이 없으면(로컬·시험) 이슈 닫기는 하지 않는다
    try:
        closed = close_resolved(base_url, headers, day)
    except (requests.RequestException, subprocess.SubprocessError, OSError, ValueError, KeyError) as error:
        print(f"해소된 날짜 이슈 닫기 건너뜀 ({type(error).__name__}).", file=sys.stderr)
    else:
        if closed:
            print(f"해소된 날짜 이슈 {closed}건을 근거와 함께 닫았습니다.", file=sys.stderr)
    return int(lookup_failed)


if __name__ == "__main__":
    sys.exit(main())
