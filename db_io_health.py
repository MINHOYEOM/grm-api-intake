#!/usr/bin/env python3
"""db_io_health — DB 디스크·WAL 보관·체크포인트 지연을 30분마다 본다(2026-12-03 읽기 전용 장애 재발 방지).

왜: 12-03 05:07 KST 디스크 2GB 가득 → 읽기 전용. 크기 감시(db_size_health)는 DB 파일만 봐서(416MB) 못 잡았다.
디스크를 먹은 쪽은 pg_wal(max_wal_size 1GB + 슬롯 보존 512MB)로 추정되고, 앞서 체크포인트가 70초(정상 1~4초)로
늘고 보관(아카이브) 전송이 막혔다. 이 점검이 RPC `grm_db_health_status()`(migration 174, service_role 전용)의
두 표본을 읽어 아래를 판정한다:
  1) pg_wal 크기 ≥ 512MB                          (디스크를 먹는 직접 원인)
  2) 보관 지연 ≥ 16 세그먼트(256MB) · 보관 실패 증가   (WAL 이 못 나가 쌓이는 중)
  3) 체크포인트당 디스크 동기화(sync) 시간 ≥ 1초      (디스크가 실제로 느려진 신호 — 정상 0.002~0.01초)
     쓰기(write) 시간은 판정에 쓰지 않는다: PostgreSQL 은 체크포인트 쓰기를 checkpoint_timeout(300초) ×
     completion_target(0.9) = 최대 270초에 걸쳐 일부러 나눠 쓰고, 앞서가면 버퍼마다 0.1초씩 쉰다. 그래서 쓰기 시간은
     '느려짐'이 아니라 '그 사이 바뀐 페이지 수'(≈ 버퍼 수 × 0.1초)를 잰다. 12-14 경보(#2235, 평균 39초)는 2,974 버퍼를
     270초에 나눠 쓴 정상 체크포인트였고 sync 는 0.006초였다(postgres 로그). 쓰기 시간은 지표로만 남긴다.
  4) WAL 세그먼트 진행 ≥ 40개/시간 · 실제 기록량 ≥ 200MB/시간
     (archive_timeout=120초라 쓰기가 계속 있으면 시간당 최대 30개로 고정된다. 40개 넘음 = 실제 쓰기 폭증)
  5) 디스크 사용률 ≥ 70%                          (아래 한계 참조)
  6) 표본이 90분 넘게 멈춤(pg_cron 정지)
  7) 메모리 사용률 ≥ 85% 이면서 스왑 사용률 ≥ 90%   (Supabase 권고 기준. 메트릭 엔드포인트에서만 읽힌다)
     12-26 13:02 KST 멈춤은 스왑이 가득 차 간 메모리 고갈이었는데 1)~6) 은 30분 전 표본까지 모두 정상이었다.
     SQL 표본(grm_db_health_record)은 서버 메모리를 볼 수 없고, 그날 13:04 표본은 pg_cron 이 시작조차 못 해 빠졌다.

한계(숨기지 않는다):
  · SQL 로는 디스크 볼륨 크기·남은 용량을 못 본다. 사용률은 (1) Supabase 메트릭 엔드포인트가 열려 있으면 그
    node_filesystem 값, 아니면 (2) 추정 = db_bytes + pg_wal + GRM_DB_DISK_RESERVED_BYTES(기본 1.5GB, 장애 때 본
    '시스템 영역' 1.4GB 의 정체가 미확인이라 보수적으로 둔 값) ÷ GRM_DB_DISK_BYTES(기본 8GB, Pro). 추정이면
    report.disk.source = "estimate" 로 표시한다. 메트릭 엔드포인트 가용 여부는 이 PR 에서 확인하지 못했다.
  · 메모리 값을 못 읽으면(엔드포인트 막힘·이름 변경) 판정하지 않고 '메모리 미측정' 으로 적는다. 평소 값의 범위는
    아직 쌓인 기록이 없어 모른다. 몇 분 만에 차오르는 고갈은 이 주기로 놓칠 수 있어, 무거운 작업이 끝날 때마다 한 번 더 돈다.
  · "입출력 예산"(버스트 잔량)은 SQL 로 직접 못 재서 체크포인트 쓰기 시간·WAL 진행으로 대리한다.
  · Supabase 관리 API 토큰(SUPABASE_ACCESS_TOKEN)은 저장소에 있으나 디스크 사용량을 주는 공개 경로를 확인하지
    못해 쓰지 않는다.

문제가 하나라도 있으면 exit 1 → 전용 라벨 이슈(운영 센터 infra). --status-json 으로 네트워크 없이 판정만 한다.
보안: service-role 키는 어떤 로그·report 에도 넣지 않는다(예외 타입명·HTTP status 만).
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import requests

from grm_cli import normalize_supabase_url, resolve_supabase_service_credentials

RPC_NAME = "grm_db_health_status"
SCHEMA_VERSION = "grm-db-io-health/v1"
DEFAULT_TIMEOUT_SECONDS = 30.0
MB = 1024 * 1024
GB = 1024 * MB
SEGMENT = 16 * MB

WAL_DIR_WARN_BYTES = 512 * MB
ARCHIVER_LAG_WARN_SEGMENTS = 16
CKPT_SYNC_WARN_MS = 1_000.0
SEGMENTS_PER_HOUR_WARN = 40.0
WAL_WRITTEN_PER_HOUR_WARN = 200 * MB
DISK_WARN_RATIO = 0.70
STALE_MINUTES = 90
MEM_WARN_RATIO = 0.85
SWAP_WARN_RATIO = 0.90
DEFAULT_DISK_BYTES = 8 * GB
DEFAULT_RESERVED_BYTES = int(1.5 * GB)


def _parse_ts(value: Any) -> dt.datetime | None:
    if not value:
        return None
    try:
        ts = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=dt.timezone.utc)


def _num(row: dict[str, Any] | None, key: str) -> float | None:
    if not row or row.get(key) is None:
        return None
    try:
        return float(row[key])
    except (TypeError, ValueError):
        return None


def rates(cur: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, float | None]:
    """두 표본의 차로 시간당 비율을 낸다. 누적 카운터가 0 으로 돌아간(stats_reset 변경·감소) 값은 None."""
    out: dict[str, float | None] = {"hours": None, "segments_per_hour": None, "wal_written_per_hour": None,
                                    "ckpt_avg_write_ms": None, "ckpt_avg_sync_ms": None,
                                    "failed_delta": None}
    if not prev:
        return out
    t1, t0 = _parse_ts(cur.get("sampled_at")), _parse_ts(prev.get("sampled_at"))
    if t1 is None or t0 is None or t1 <= t0:
        return out
    hours = (t1 - t0).total_seconds() / 3600.0
    out["hours"] = hours
    lsn1, lsn0 = _num(cur, "wal_lsn_bytes"), _num(prev, "wal_lsn_bytes")
    if lsn1 is not None and lsn0 is not None and lsn1 >= lsn0:
        out["segments_per_hour"] = (lsn1 - lsn0) / SEGMENT / hours
    same_stats = cur.get("stats_reset") == prev.get("stats_reset")
    if same_stats:
        w1, w0 = _num(cur, "wal_written_bytes"), _num(prev, "wal_written_bytes")
        if w1 is not None and w0 is not None and w1 >= w0:
            out["wal_written_per_hour"] = (w1 - w0) / hours
        c1, c0 = _num(cur, "ckpt_count"), _num(prev, "ckpt_count")
        m1, m0 = _num(cur, "ckpt_write_ms"), _num(prev, "ckpt_write_ms")
        if None not in (c1, c0, m1, m0) and c1 > c0 and m1 >= m0:
            out["ckpt_avg_write_ms"] = (m1 - m0) / (c1 - c0)
        s1, s0 = _num(cur, "ckpt_sync_ms"), _num(prev, "ckpt_sync_ms")
        if None not in (c1, c0, s1, s0) and c1 > c0 and s1 >= s0:
            out["ckpt_avg_sync_ms"] = (s1 - s0) / (c1 - c0)
        f1, f0 = _num(cur, "failed_count"), _num(prev, "failed_count")
        if f1 is not None and f0 is not None and f1 >= f0:
            out["failed_delta"] = f1 - f0
    return out


def disk_usage(cur: dict[str, Any], *, disk_bytes: float, reserved_bytes: float,
               measured: tuple[float, float] | None = None) -> dict[str, Any]:
    """디스크 사용률. measured=(size, avail) 이 있으면 실측, 없으면 추정(한계는 머리 주석)."""
    if measured and measured[0] > 0:
        size, avail = measured
        return {"source": "metrics", "disk_mb": round(size / MB), "used_ratio": round(1 - avail / size, 4)}
    used = (_num(cur, "db_bytes") or 0.0) + (_num(cur, "wal_dir_bytes") or 0.0) + reserved_bytes
    return {"source": "estimate", "disk_mb": round(disk_bytes / MB), "used_mb": round(used / MB),
            "used_ratio": round(used / disk_bytes, 4) if disk_bytes > 0 else None}


def memory_problems(memory: dict[str, float] | None) -> list[str]:
    """메모리와 스왑이 함께 바닥나 가면 한 문장. 스왑만 차 있는 것은 오래 안 쓴 페이지일 수 있어 단독으로는 알리지 않는다."""
    if not memory or memory["used_ratio"] < MEM_WARN_RATIO or memory["swap_used_ratio"] < SWAP_WARN_RATIO:
        return []
    return [f"메모리 {memory['used_ratio']:.0%}·스왑 {memory['swap_used_ratio']:.0%} 사용 — 기준 {MEM_WARN_RATIO:.0%}·"
            f"{SWAP_WARN_RATIO:.0%} 이상(12-26 멈춤과 같은 길. 도는 중인 무거운 작업부터 확인)"]


def evaluate(health: dict[str, Any], *, now: dt.datetime | None = None,
             disk_bytes: float = DEFAULT_DISK_BYTES, reserved_bytes: float = DEFAULT_RESERVED_BYTES,
             measured_disk: tuple[float, float] | None = None,
             memory: dict[str, float] | None = None) -> tuple[list[str], dict[str, Any]]:
    """상태 JSON → (문제 문장 목록, 지표). 빈 목록 = 정상. 순수 함수."""
    now = now or dt.datetime.now(dt.timezone.utc)
    cur, prev = health.get("cur"), health.get("prev")
    if not cur:
        return (["DB 건강 표본이 없습니다 — migration 174 미적용 또는 pg_cron grm-db-health-sample 정지"]
                + memory_problems(memory)), {"memory": memory}
    problems: list[str] = []
    r = rates(cur, prev)
    disk = disk_usage(cur, disk_bytes=disk_bytes, reserved_bytes=reserved_bytes, measured=measured_disk)

    sampled = _parse_ts(cur.get("sampled_at"))
    if sampled is not None and now - sampled > dt.timedelta(minutes=STALE_MINUTES):
        problems.append(f"마지막 표본 {sampled:%Y-%m-%d %H:%M}Z — {STALE_MINUTES}분 넘게 기록이 멈춤(pg_cron 확인)")
    wal_dir = _num(cur, "wal_dir_bytes") or 0.0
    if wal_dir >= WAL_DIR_WARN_BYTES:
        problems.append(f"pg_wal {wal_dir / MB:.0f}MB — 기준 {WAL_DIR_WARN_BYTES // MB}MB 이상(max_wal_size 1GB 에 근접, 디스크를 먹는 중)")
    lag = _num(cur, "archiver_lag_segments")
    if lag is not None and lag >= ARCHIVER_LAG_WARN_SEGMENTS:
        problems.append(f"WAL 보관 지연 {lag:.0f}세그먼트({lag * 16:.0f}MB) — 기준 {ARCHIVER_LAG_WARN_SEGMENTS}개 이상(보관 전송이 막혔을 수 있음)")
    if r["failed_delta"]:
        problems.append(f"WAL 보관 실패가 직전 표본보다 {r['failed_delta']:.0f}건 늘었음(archive command failed)")
    ckpt = r["ckpt_avg_write_ms"]
    ckpt_sync = r["ckpt_avg_sync_ms"]
    if ckpt_sync is not None and ckpt_sync >= CKPT_SYNC_WARN_MS:
        problems.append(f"체크포인트당 디스크 동기화 {ckpt_sync / 1000:.1f}초 — 기준 {CKPT_SYNC_WARN_MS / 1000:.0f}초 이상(디스크가 느려진 신호, 정상 0.01초 미만)")
    seg = r["segments_per_hour"]
    if seg is not None and seg >= SEGMENTS_PER_HOUR_WARN:
        problems.append(f"WAL 세그먼트 {seg:.0f}개/시간 — 기준 {SEGMENTS_PER_HOUR_WARN:.0f}개 이상(archive_timeout 120초면 최대 30개 — 실제 쓰기 폭증)")
    wph = r["wal_written_per_hour"]
    if wph is not None and wph >= WAL_WRITTEN_PER_HOUR_WARN:
        problems.append(f"WAL 실제 기록 {wph / MB:.0f}MB/시간 — 기준 {WAL_WRITTEN_PER_HOUR_WARN // MB}MB 이상")
    ratio = disk.get("used_ratio")
    if ratio is not None and ratio >= DISK_WARN_RATIO:
        problems.append(f"디스크 사용률 {ratio:.0%}({disk['source']}) — 기준 {DISK_WARN_RATIO:.0%} 이상")
    problems += memory_problems(memory)

    metrics = {"sampled_at": cur.get("sampled_at"), "wal_dir_mb": round(wal_dir / MB, 1),
               "wal_dir_files": cur.get("wal_dir_files"), "archiver_lag_segments": lag,
               "db_mb": round((_num(cur, "db_bytes") or 0.0) / MB, 1), "disk": disk, "memory": memory,
               "segments_per_hour": round(seg, 1) if seg is not None else None,
               "wal_written_mb_per_hour": round(wph / MB, 2) if wph is not None else None,
               "ckpt_avg_write_ms": round(ckpt) if ckpt is not None else None,
               "ckpt_avg_sync_ms": round(ckpt_sync, 1) if ckpt_sync is not None else None,
               "window_hours": round(r["hours"], 2) if r["hours"] is not None else None,
               "samples": health.get("samples")}
    return problems, metrics


def fetch_status(base_url: str, service_key: str, *, timeout: float) -> dict[str, Any]:
    base = normalize_supabase_url(base_url)
    if base is None:
        raise ValueError("SUPABASE_URL 형식 오류(https:// 필요)")
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}", "Content-Type": "application/json"}
    try:
        resp = requests.post(f"{base}/rest/v1/rpc/{RPC_NAME}", headers=headers, json={}, timeout=timeout)
    except requests.RequestException as exc:
        raise RuntimeError(f"RPC 요청 실패: {type(exc).__name__}") from None
    if resp.status_code != 200:
        raise RuntimeError(f"RPC HTTP {resp.status_code}")
    body = resp.json()
    if not isinstance(body, dict):
        raise RuntimeError("RPC 응답이 객체가 아님")
    return body


_FS_LINE = re.compile(r'^(node_filesystem_(?:size|avail)_bytes)\{([^}]*)\}\s+([0-9.eE+-]+)\s*$')


def parse_filesystem_metrics(text: str, mountpoint: str = "/data") -> tuple[float, float] | None:
    """Prometheus 텍스트에서 mountpoint 의 (size, avail). 없으면 None."""
    size = avail = None
    for line in text.splitlines():
        m = _FS_LINE.match(line.strip())
        if not m or f'mountpoint="{mountpoint}"' not in m.group(2):
            continue
        value = float(m.group(3))
        if m.group(1).endswith("size_bytes"):
            size = value
        else:
            avail = value
    return (size, avail) if size and avail is not None else None


_MEM_LINE = re.compile(r'^node_memory_(MemTotal|MemAvailable|SwapTotal|SwapFree|Committed_AS)_bytes(?:\{[^}]*\})?\s+([0-9.eE+-]+)\s*$')


def parse_memory_metrics(text: str) -> dict[str, float] | None:
    """Prometheus 텍스트에서 메모리·스왑 사용률. 필요한 넷 중 하나라도 없으면 None(추측하지 않는다)."""
    v: dict[str, float] = {}
    for line in text.splitlines():
        m = _MEM_LINE.match(line.strip())
        if m:
            v[m.group(1)] = float(m.group(2))
    if any(k not in v for k in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")) or not v["MemTotal"] or not v["SwapTotal"]:
        return None
    out = {"total_mb": round(v["MemTotal"] / MB), "used_ratio": round(1 - v["MemAvailable"] / v["MemTotal"], 4),
           "swap_total_mb": round(v["SwapTotal"] / MB), "swap_used_ratio": round(1 - v["SwapFree"] / v["SwapTotal"], 4)}
    if "Committed_AS" in v:
        out["committed_mb"] = round(v["Committed_AS"] / MB)
    return out


def fetch_metrics_text(base_url: str, service_key: str, *, timeout: float) -> str:
    """Supabase 메트릭 엔드포인트(Pro 이상, 기본 사용자 service_role)의 원문. 실패하면 빈 문자열(디스크는 추정·메모리는 미측정)."""
    base = normalize_supabase_url(base_url)
    if base is None:
        return ""
    token = base64.b64encode(f"service_role:{service_key}".encode()).decode()
    try:
        resp = requests.get(f"{base}/customer/v1/privileged/metrics", headers={"Authorization": f"Basic {token}"},
                            timeout=timeout)
    except requests.RequestException:
        return ""
    return resp.text if resp.status_code == 200 else ""


def _memory_text(memory: dict[str, float] | None) -> str:
    return (f"메모리 {memory['used_ratio']:.0%} · 스왑 {memory['swap_used_ratio']:.0%}" if memory else "메모리 미측정")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--supabase-url", default=None)
    p.add_argument("--service-role-key", default=None)
    p.add_argument("--status-json", default=None, help="상태 JSON 파일(네트워크 없이 판정만)")
    p.add_argument("--output", default=None, help="report JSON 경로")
    p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    p.add_argument("--no-metrics", action="store_true", help="메트릭 엔드포인트를 부르지 않고 추정만")
    return p


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_arg_parser().parse_args(argv)
    measured = memory = None
    try:
        if args.status_json:
            health = json.loads(Path(args.status_json).read_text(encoding="utf-8"))
        else:
            creds = resolve_supabase_service_credentials(args)
            if creds is None:
                print("[db-io] SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 미설정", file=sys.stderr)
                return 2
            if not args.no_metrics:  # DB 가 답하지 않을 때도 서버 상태는 남도록 먼저 읽는다
                text = fetch_metrics_text(creds[0], creds[1], timeout=args.timeout)
                measured, memory = parse_filesystem_metrics(text), parse_memory_metrics(text)
            health = fetch_status(creds[0], creds[1], timeout=args.timeout)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"[db-io] 상태 읽기 실패: {type(exc).__name__}: {exc} · {_memory_text(memory)}", file=sys.stderr)
        if args.output:
            problems = [f"DB 가 상태 조회에 답하지 않음({type(exc).__name__}) · {_memory_text(memory)}"] + memory_problems(memory)
            Path(args.output).write_text(json.dumps({"schema_version": SCHEMA_VERSION, "ok": False, "problems": problems,
                                                     "memory": memory}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 2
    problems, metrics = evaluate(
        health, disk_bytes=_env_int("GRM_DB_DISK_BYTES", DEFAULT_DISK_BYTES),
        reserved_bytes=_env_int("GRM_DB_DISK_RESERVED_BYTES", DEFAULT_RESERVED_BYTES), measured_disk=measured, memory=memory)
    report = {"schema_version": SCHEMA_VERSION, "ok": not problems, "problems": problems, **metrics}
    if args.output:
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if problems:
        for line in problems:
            print(f"[db-io] 문제: {line}")
        return 1
    print(f"[db-io] 정상 · pg_wal {metrics.get('wal_dir_mb')}MB · 보관 지연 {metrics.get('archiver_lag_segments')} · "
          f"디스크 {metrics.get('disk', {}).get('used_ratio')}({metrics.get('disk', {}).get('source')}) · {_memory_text(memory)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
