"""174 DB 디스크·WAL 보관 감시 — db_io_health.evaluate·migration 174·워크플로·알림 배선 고정.

뮤테이션(각각 아래 시험이 깨져야 한다): DISK_WARN_RATIO 0.70→0.99 · ARCHIVER_LAG_WARN_SEGMENTS 16→9999 ·
WAL_DIR_WARN_BYTES 512MB→1TB · CKPT_SYNC_WARN_MS 1000→1e12 · migration 의 같은-답 건너뛰기(`is not distinct from`) 삭제 ·
cron 스케줄을 `*/5` 로 되돌리기 · 워크플로 cron 삭제.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import db_io_health as h  # noqa: E402
import ops_alarm_sync as al  # noqa: E402

MB = 1024 * 1024
GB = 1024 * MB
T0 = dt.datetime(2026, 12, 3, 5, 0, tzinfo=dt.timezone.utc)
NOW = T0 + dt.timedelta(hours=1, minutes=5)
MIG = (ROOT / "web" / "migrations" / "174_db_incident_prevention.sql").read_text(encoding="utf-8")
CODE = "\n".join(l for l in MIG.splitlines() if not l.strip().startswith("--"))
WF = (ROOT / ".github" / "workflows" / "grm-db-io-health.yml").read_text(encoding="utf-8")


def sample(at: dt.datetime, *, lsn_segments: float = 0, written_mb: float = 0, wal_dir_mb: float = 128,
           lag: int = 0, failed: int = 0, ckpt_n: int = 0, ckpt_ms: float = 0, sync_ms: float = 0,
           db_mb: float = 440,
           reset: str = "2026-12-03T03:45:25Z") -> dict:
    return {"sampled_at": at.isoformat(), "wal_lsn_bytes": 800_000_000_000 + lsn_segments * 16 * MB,
            "wal_written_bytes": int(written_mb * MB), "wal_dir_bytes": int(wal_dir_mb * MB), "wal_dir_files": 9,
            "archived_count": 60, "failed_count": failed, "archiver_lag_segments": lag, "db_bytes": int(db_mb * MB),
            "ckpt_count": ckpt_n, "ckpt_write_ms": ckpt_ms, "ckpt_sync_ms": sync_ms, "stats_reset": reset}


def health(cur_kw: dict | None = None, prev_kw: dict | None = None) -> dict:
    prev = sample(T0, **{"ckpt_n": 10, "ckpt_ms": 10_000, **(prev_kw or {})})
    cur = sample(T0 + dt.timedelta(hours=1),
                 **{"lsn_segments": 30, "written_mb": 3, "ckpt_n": 22, "ckpt_ms": 40_000, **(cur_kw or {})})
    return {"samples": 48, "cur": cur, "prev": prev}


class EvaluateTest(unittest.TestCase):
    def test_normal_night_is_ok(self):
        # 12-03 재시작 후 실측 모양: 시간당 30세그먼트(archive_timeout 상한)·실제 기록 3MB·pg_wal 128MB
        problems, m = h.evaluate(health(), now=NOW)
        self.assertEqual(problems, [])
        self.assertEqual(m["segments_per_hour"], 30.0)
        self.assertEqual(m["ckpt_avg_write_ms"], 2500)  # (40000-10000)/(22-10)
        self.assertEqual(m["disk"]["source"], "estimate")

    def test_wal_dir_growth(self):
        problems, _ = h.evaluate(health({"wal_dir_mb": 600}), now=NOW)
        self.assertTrue(any("pg_wal" in p for p in problems))
        self.assertEqual(h.evaluate(health({"wal_dir_mb": 400}), now=NOW)[0], [])

    def test_archiver_lag_and_failures(self):
        self.assertTrue(any("보관 지연" in p for p in h.evaluate(health({"lag": 16}), now=NOW)[0]))
        self.assertEqual(h.evaluate(health({"lag": 15}), now=NOW)[0], [])
        self.assertTrue(any("보관 실패" in p for p in h.evaluate(health({"failed": 3}), now=NOW)[0]))

    def test_checkpoint_sync_time(self):
        # 디스크가 실제로 느려지면 sync 가 늘어난다: +12회에 +24초 = 회당 2초
        problems, m = h.evaluate(health({"sync_ms": 24_000}), now=NOW)
        self.assertTrue(any("동기화" in p for p in problems))
        self.assertEqual(m["ckpt_avg_sync_ms"], 2000.0)
        self.assertEqual(h.evaluate(health({"sync_ms": 6_000}), now=NOW)[0], [])  # 회당 0.5초

    def test_paced_checkpoint_write_is_not_alarm(self):
        # #2235(12-14): 2,974 버퍼를 270초에 나눠 쓴 정상 체크포인트 — 쓰기 평균 39초여도 sync 0.006초면 정상.
        problems, m = h.evaluate(health({"ckpt_ms": 10_000 + 12 * 39_000, "sync_ms": 12 * 6}), now=NOW)
        self.assertEqual(problems, [])
        self.assertEqual(m["ckpt_avg_write_ms"], 39_000)

    def test_wal_surge(self):
        self.assertTrue(any("세그먼트" in p for p in h.evaluate(health({"lsn_segments": 45}), now=NOW)[0]))
        self.assertTrue(any("실제 기록" in p for p in h.evaluate(health({"written_mb": 300}), now=NOW)[0]))

    def test_disk_ratio_estimate_and_measured(self):
        # 추정: 440MB + 128MB + 1.5GB = 2.1GB / 8GB = 26% → 정상. 디스크를 2.5GB 로 보면 70% 초과.
        self.assertEqual(h.evaluate(health(), now=NOW, disk_bytes=8 * GB)[0], [])
        problems, m = h.evaluate(health(), now=NOW, disk_bytes=int(2.5 * GB))
        self.assertTrue(any("디스크 사용률" in p for p in problems))
        self.assertEqual(m["disk"]["source"], "estimate")
        problems, m = h.evaluate(health(), now=NOW, measured_disk=(2 * GB, 0.5 * GB))  # 75% 사용
        self.assertTrue(any("디스크 사용률" in p and "metrics" in p for p in problems))
        self.assertEqual(m["disk"]["source"], "metrics")

    def test_counter_reset_is_not_compared(self):
        # 재시작으로 stats_reset 이 바뀌면 누적 카운터(체크포인트·실제 기록·실패)는 비교하지 않는다.
        hh = health({"reset": "2026-12-03T04:30:00Z", "ckpt_ms": 10**9, "failed": 99})
        problems, m = h.evaluate(hh, now=NOW)
        self.assertEqual(problems, [])
        self.assertIsNone(m["ckpt_avg_write_ms"])

    def test_no_prev_sample_only_absolute_checks(self):
        hh = health()
        hh["prev"] = None
        self.assertEqual(h.evaluate(hh, now=NOW)[0], [])
        hh["cur"]["wal_dir_bytes"] = 700 * MB
        self.assertTrue(h.evaluate(hh, now=NOW)[0])

    def test_stale_and_missing(self):
        problems, _ = h.evaluate(health(), now=NOW + dt.timedelta(hours=3))
        self.assertTrue(any("멈춤" in p for p in problems))
        self.assertTrue(h.evaluate({"samples": 0, "cur": None, "prev": None}, now=NOW)[0])

    def test_thresholds_pinned(self):
        self.assertEqual(h.DISK_WARN_RATIO, 0.70)
        self.assertEqual(h.ARCHIVER_LAG_WARN_SEGMENTS, 16)
        self.assertEqual(h.WAL_DIR_WARN_BYTES, 512 * MB)
        self.assertEqual(h.CKPT_SYNC_WARN_MS, 1_000.0)

    def test_filesystem_metrics_parse(self):
        text = ('node_filesystem_size_bytes{device="/dev/nvme1n1",mountpoint="/data"} 8.589934592e+09\n'
                'node_filesystem_avail_bytes{device="/dev/nvme1n1",mountpoint="/data"} 5.0e+09\n'
                'node_filesystem_size_bytes{device="x",mountpoint="/"} 1.0e+10\n')
        self.assertEqual(h.parse_filesystem_metrics(text), (8589934592.0, 5.0e9))
        self.assertIsNone(h.parse_filesystem_metrics("nothing"))

    MEM = ('# HELP node_memory_MemTotal_bytes x\n'
           'node_memory_MemTotal_bytes{supabase_project_ref="r"} 1.0e+09\n'
           'node_memory_MemAvailable_bytes{supabase_project_ref="r"} %s\n'
           'node_memory_SwapTotal_bytes 1.0e+09\nnode_memory_SwapFree_bytes %s\n'
           'node_memory_Committed_AS_bytes{supabase_project_ref="r"} 3.145728e+09\n')

    def test_memory_metrics_parse(self):
        m = h.parse_memory_metrics(self.MEM % ("4.0e+08", "7.0e+08"))
        self.assertEqual((m["used_ratio"], m["swap_used_ratio"], m["committed_mb"]), (0.6, 0.3, 3000))
        self.assertIsNone(h.parse_memory_metrics("node_memory_MemTotal_bytes 1.0e+09\n"))
        self.assertIsNone(h.parse_memory_metrics(""))

    def test_memory_alarm_needs_both(self):
        def ev(avail, swap_free):
            return h.evaluate(health(), now=NOW, memory=h.parse_memory_metrics(self.MEM % (avail, swap_free)))
        problems, m = ev("1.0e+08", "5.0e+07")
        self.assertTrue(any("메모리 90%·스왑 95%" in p for p in problems))
        self.assertEqual(m["memory"]["swap_used_ratio"], 0.95)
        self.assertEqual(ev("1.0e+08", "5.0e+08")[0], [])   # 스왑 여유
        self.assertEqual(ev("5.0e+08", "5.0e+07")[0], [])   # 메모리 여유
        self.assertEqual((h.MEM_WARN_RATIO, h.SWAP_WARN_RATIO), (0.85, 0.90))

    def test_dead_db_still_reports_memory(self):
        # 12-26: DB 가 답하지 않으면 보고서 파일조차 없어 이슈에 까닭이 남지 않았다.
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(h, "fetch_metrics_text", return_value=self.MEM % ("5.0e+07", "0")), \
             mock.patch.object(h, "fetch_status", side_effect=RuntimeError("RPC HTTP 522")):
            out = Path(d) / "r.json"
            rc = h.main(["--supabase-url", "https://x.supabase.co", "--service-role-key", "SECRETKEY", "--output", str(out)])
            body = out.read_text(encoding="utf-8")
        self.assertEqual(rc, 2)
        self.assertIn("답하지 않음", body)
        self.assertIn("스왑 100%", body)
        self.assertNotIn("SECRETKEY", body)

    def test_cli_status_json(self):
        with tempfile.TemporaryDirectory() as d:
            now = dt.datetime.now(dt.timezone.utc)
            hh = {"samples": 2, "cur": sample(now), "prev": sample(now - dt.timedelta(hours=1))}
            p = Path(d) / "s.json"
            p.write_text(json.dumps(hh), encoding="utf-8")
            out = Path(d) / "r.json"
            self.assertEqual(h.main(["--status-json", str(p), "--output", str(out)]), 0)
            self.assertTrue(json.loads(out.read_text(encoding="utf-8"))["ok"])
            hh["cur"]["wal_dir_bytes"] = 900 * MB
            p.write_text(json.dumps(hh), encoding="utf-8")
            self.assertEqual(h.main(["--status-json", str(p), "--output", str(out)]), 1)


class MigrationTest(unittest.TestCase):
    def test_permissions(self):
        for fn in ("grm_db_health_record()", "grm_db_health_status()"):
            self.assertIn(f"revoke execute on function public.{fn} from public, anon, authenticated;", CODE)
        self.assertIn("grant execute on function public.grm_db_health_status() to service_role;", CODE)
        self.assertIn("revoke all on table public.ops_db_health_sample from public, anon, authenticated;", CODE)
        self.assertIn("alter table public.ops_db_health_sample enable row level security;", CODE)
        self.assertNotIn("to anon", CODE)

    def test_skip_unchanged_writes(self):
        # 같은 바이트면 payload 를 SET 에서 뺀다 — text 비교(jsonb 비교 아님, 156 머리)
        self.assertEqual(CODE.count("payload::text is not distinct from v::text"), 2)
        self.assertNotIn("payload is not distinct from v", CODE)

    def test_cache_functions_keep_their_contract(self):
        # 085/152 의 갱신 함수 본문이 유지돼야 한다(권한 회수·security 속성 포함)
        self.assertIn("create or replace function public.rpc_snapshot_refresh() returns jsonb\nlanguage plpgsql security definer set search_path to 'public'", CODE)
        self.assertIn("revoke execute on function public.rpc_snapshot_refresh() from public, anon, authenticated;", CODE)
        self.assertIn("revoke execute on function public.findings_inspector_profile_cache_refresh(integer) from public, anon, authenticated;", CODE)
        self.assertIn("refusing to touch findings_inspector_profile_cache", CODE)
        for rpc in ("findings_stats", "findings_inspector_index", "findings_zone_category", "findings_category_matrix",
                    "fda_inspection_stats", "findings_cfr_ranking", "findings_recent_window"):
            self.assertIn(f"'{rpc}'", CODE)

    def test_unlogged_not_adopted(self):
        self.assertNotRegex(CODE.lower(), r"set\s+unlogged|create\s+unlogged")

    def test_schedule_cluster(self):
        # 갱신 4잡이 0~4분(및 30~32분)에 몰려 있다 — 5분마다 하나씩 흩어진 종전 모양으로 되돌리면 깨진다.
        found = dict(re.findall(r"\('(grm-[a-z-]+)',\s+'([^']+)'\)", CODE))
        self.assertEqual(found["grm-rpc-snapshot-refresh"], "0,30 * * * *")
        self.assertEqual(found["grm-findings-search-cache-hot"], "1,31 * * * *")
        self.assertEqual(found["grm-findings-similar-cache"], "2 * * * *")
        self.assertEqual(found["grm-findings-inspector-profile-cache"], "3 * * * *")
        self.assertIn("'grm-db-health-sample', '4,32 * * * *'", CODE)

    def test_schedule_respects_reader_freshness(self):
        # hot 읽기 한도 75분(086) — 주기는 그 절반 이하여야 한 번 놓쳐도 폴백이 안 난다. profile·snapshot 24h, similar 8일.
        hot = re.search(r"findings-search-cache-hot',\s+'([^']+)'", CODE).group(1)
        minutes = [int(x) for x in hot.split()[0].split(",")]
        gap = 60 - minutes[-1] + minutes[0] if len(minutes) == 1 else max(b - a for a, b in zip(minutes, minutes[1:] + [minutes[0] + 60]))
        self.assertLessEqual(gap, 37)  # 75분의 절반

    def test_lag_expression_matches_live_check(self):
        self.assertIn("floor(v_lsn / 16777216)::bigint - 1", CODE)
        self.assertIn("'^[0-9A-F]{24}$'", CODE)

    def test_migration_file_is_lf_and_additive(self):
        self.assertNotIn(b"\r\n", (ROOT / "web" / "migrations" / "174_db_incident_prevention.sql").read_bytes())
        self.assertNotIn("drop table", CODE.lower())
        self.assertNotIn("truncate", CODE.lower())


class WiringTest(unittest.TestCase):
    def test_alarm_team(self):
        self.assertEqual(al.team_for(["db-io-health"]), "infra")

    def test_workflow(self):
        self.assertIn("python db_io_health.py --output db_io_report.json", WF)
        self.assertIn("const label = 'db-io-health';", WF)
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}", WF)
        self.assertIn("- cron: '17,47 * * * *'", WF)
        self.assertIn("issues: write", WF)
        self.assertNotIn("contents: write", WF)

    def test_workflow_avoids_cache_cluster_minutes(self):
        self.assertTrue({17, 47}.isdisjoint({0, 1, 2, 3, 4, 30, 31, 32, 33, 34}))


if __name__ == "__main__":
    unittest.main()
