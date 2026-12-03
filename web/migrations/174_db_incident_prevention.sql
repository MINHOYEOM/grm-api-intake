-- 174 db_incident_prevention — 2026-12-03 디스크 가득(읽기 전용) 장애 재발 방지. Additive only.
-- Max web/migrations prefix on main 80f85358 was 173. ※운영 DB 적용은 대표 확인 뒤 해밀턴이(PR 본문 '적용 순서').
--
-- ★2026-12-03 05:4x UTC 읽기 전용 SELECT 로 확인한 사실(적용 전 근거):
--   · archive_mode=on, archive_timeout=120(초), wal_segment_size=16MB, max_wal_size=1GB, min_wal_size=128MB,
--     max_slot_wal_keep_size=512MB, wal_level=logical. 장애 로그의 "checkpoint distance 32,768/49,152 kB" 는 정확히
--     16MB 의 2·3배 — 데이터가 아니라 **세그먼트 단위**다.
--   · pg_stat_wal.wal_bytes(실제 WAL 기록량) = 재시작(03:45Z) 뒤 약 2시간 동안 6,340,999 B(≈ 3MB/시간).
--     같은 시간 pg_stat_archiver.archived_count = 64 개(= 64 × 16MB ≈ 1GB ≈ 500MB/시간).
--     05:43:17→05:45:09 사이 실제 기록 4,894 B 인데 세그먼트는 2분마다 새로 닫혔다.
--     ⇒ "시간당 400~600MB WAL" 의 **99% 이상은 archive_timeout 이 2분마다 16MB 로 채워 닫는 빈 공간**이고,
--        캐시 갱신이 만든 실제 WAL 은 시간당 수 MB 다. 캐시 표를 UNLOGGED 로 바꿔도 이 세그먼트 수는 줄지 않는다
--        (창마다 쓰기가 1건이라도 있으면 16MB 가 닫힌다). 줄일 수 있는 것은 "쓰기가 있는 2분 창의 수" 뿐이다.
--   · 보관(아카이브) 실패는 12-02 20:07:16Z(05:07 KST, 읽기 전용 시각)에 처음 나타났다(283건, 그 전 0건) — 원인이
--     아니라 디스크가 가득 찬 결과다. 1.4GB "시스템 영역" 은 pg_wal(max_wal_size 1GB 는 연성 한도 + 슬롯 보존 512MB)
--     이 체크포인트 지연(15:39Z 70초) 동안 부푼 것으로 추정되나 **미확인**(장애 시점 pg_ls_waldir 기록이 없다).
--     이 migration 은 그 확인을 가능하게 하는 표본(1)·감시(2)를 심는다.
--
-- ★무엇을
--   1) ops_db_health_sample + grm_db_health_record()/grm_db_health_status() — pg_wal 크기·보관 지연(세그먼트)·
--      실패 수·체크포인트 누적 쓰기 시간·DB 크기를 30분마다 한 줄 기록(8일 보관). 읽는 쪽은 db_io_health.py.
--   2) 쓰기 줄이기(가산): inspector_profile_cache_refresh · rpc_snapshot_refresh 를 "바이트까지 같은 답이면
--      payload 를 다시 쓰지 않는다"(156·158 과 같은 방식)로. 신선도(refreshed_at) 계약은 그대로.
--   3) pg_cron 4잡을 20분 → 30~60분 주기로 늘리고 **연속 분에 몰아 돌려** 쓰기가 있는 2분 창 수를 줄인다.
--      읽는 쪽 신선도 한도(hot 75분·profile/snapshot 24시간·similar 8일)와 맞춘다 — 아래 표.
--
-- ★UNLOGGED 판단 — 채택하지 않음(근거)
--   표(2026-12-03 실측 pg_total_relation_size): findings_search_cache 25.2MB · findings_similar_cache 15.1MB ·
--   findings_inspector_profile_cache 0.88MB · rpc_snapshot 0.25MB. 재시작 후 2시간 갱신 수: search_cache upd 10(전부 HOT),
--   similar_cache upd 54, profile_cache upd 247(HOT 219), rpc_snapshot upd 42 — 156·158 이후 이미 쓰기가 적다.
--   UNLOGGED 는 비정상 종료(충돌) 시 표를 비운다. 이 캐시들은 "공개 RPC 가 3초 벽(anon statement_timeout) 때문에
--   만든 것" 이라(085·086·092·152 머리) 비면 방문자가 원 계산 폴백으로 떨어져 타임아웃을 본다 — 장애 복구 직후
--   (가장 약한 때)에 화면이 더 깨지는 구조다. 얻는 것은 시간당 수 MB(실제 WAL)이고 세그먼트 수는 그대로다.
--   가진 것 < 잃는 것이라 어느 표도 바꾸지 않는다. finding_similar* 4표(KG 유사 지적, 28.8·22.6·9.0·4.9MB)는 이 기간
--   쓰기 0 이라 대상 아님.
--
-- ★주기 변경표(UTC cron · pg_cron 1.6.4 cron.alter_job — 명령은 그대로, 스케줄만)
--   jobid 3  grm-rpc-snapshot-refresh            */20          → 0,30     (읽기 신선도 24h)
--   jobid 4  grm-findings-search-cache-hot       5,25,45       → 1,31     (읽기 한도 hot 75분: 30분 주기면 한 번 놓쳐도 안전)
--   jobid 6  grm-findings-similar-cache          10,30,50      → 2        (읽기 한도 8일·3일 지난 행만 갱신 — 시간당 200행)
--   jobid 9  grm-findings-inspector-profile-cache 15,35,55     → 3        (읽기 한도 24h)
--   jobid 11 grm-cron-history-retention          17 0          → 7 0      (db-size-daily 00:05 바로 뒤로 합침)
--   (신규) grm-db-health-sample                  4,32          (위 묶음 바로 뒤)
--   쓰기가 있는 2분 창: 종전 시간당 최대 12(잡이 5분마다 하나씩) → 약 5(0~4분 묶음 3 + 30~32분 묶음 2).
--   세그먼트로는 최대 (12-5) × 16MB ≈ 112MB/시간 — **다른 쓰기(방문 기록·수집)가 없는 가장 조용한 시간 기준 상한**이다.
--   낮에는 방문 기록(rum_*) 쓰기가 창을 채워 효과가 더 작다.
--   신선도 영향: 수집 배치가 하루 1~2번이라 방문자 화면 갱신 지연이 최대 20분 → 30분(스냅샷·hot)·60분(프로필·유사)이 된다.
--
-- ★되돌리기: 이 파일 맨 아래 '되돌리기' 블록. 표 1개·함수 3개 추가와 함수 2개 교체뿐이라 데이터는 그대로다.

-- ── 1. 표본 표 ────────────────────────────────────────────────────────────────────────────
create table if not exists public.ops_db_health_sample (
  sampled_at           timestamptz primary key default now(),
  wal_lsn_bytes        numeric     not null,            -- pg_current_wal_lsn() 를 0/0 기준 바이트로 — 차이가 "닫힌 세그먼트 포함 WAL 진행량"
  wal_written_bytes    bigint,                          -- pg_stat_wal.wal_bytes(실제 기록량, 재시작·reset 때 0 부터)
  wal_dir_bytes        bigint      not null,            -- pg_ls_waldir() 합 — 디스크를 먹는 pg_wal 크기
  wal_dir_files        integer     not null,
  archived_count       bigint,
  failed_count         bigint,
  last_archived_wal    text,
  last_failed_time     timestamptz,
  archiver_lag_segments integer,                        -- 닫혔지만 아직 보관 안 된 세그먼트 수(정상 0)
  db_bytes             bigint      not null,
  ckpt_count           bigint,                          -- num_timed + num_requested
  ckpt_write_ms        double precision,                -- 누적 — 두 표본의 차 ÷ 체크포인트 수 = 체크포인트당 쓰기 시간
  ckpt_sync_ms         double precision,
  stats_reset          timestamptz                      -- 이 값이 바뀌면 누적 카운터가 0 으로 돌아간 것(비교 금지)
);
comment on table public.ops_db_health_sample is
  '174: 2026-12-03 디스크 가득 장애 재발 방지 표본. grm_db_health_record()(pg_cron 30분) 가 쓰고 grm_db_health_status()(service_role) 가 읽는다. 8일 보관.';
alter table public.ops_db_health_sample enable row level security;
revoke all on table public.ops_db_health_sample from public, anon, authenticated;

create or replace function public.grm_db_health_record()
returns jsonb
language plpgsql security definer set search_path to 'public', 'pg_catalog' as $$
declare
  a      record;
  c      record;
  w      record;
  d      record;
  v_lsn  numeric := pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0');
  v_lag  integer;
begin
  select * into a from pg_stat_archiver;
  select num_timed + num_requested as n, write_time, sync_time, stats_reset into c from pg_stat_checkpointer;
  select wal_bytes, stats_reset into w from pg_stat_wal;
  select coalesce(sum(size), 0)::bigint as bytes, count(*)::integer as files into d from pg_ls_waldir();
  -- 보관 지연 = 현재 세그먼트(아직 열려 있음)보다 앞서 닫혔는데 보관 안 된 개수. 세그먼트 번호 = xlogid*256 + seg(16MB 기준).
  if a.last_archived_wal ~ '^[0-9A-F]{24}$' then
    v_lag := greatest(0, floor(v_lsn / 16777216)::bigint - 1
                         - ((('x' || substr(a.last_archived_wal, 9, 8))::bit(32)::bigint) * 256
                            + ('x' || substr(a.last_archived_wal, 17, 8))::bit(32)::bigint))::integer;
  end if;
  insert into public.ops_db_health_sample
    (sampled_at, wal_lsn_bytes, wal_written_bytes, wal_dir_bytes, wal_dir_files, archived_count, failed_count,
     last_archived_wal, last_failed_time, archiver_lag_segments, db_bytes, ckpt_count, ckpt_write_ms, ckpt_sync_ms, stats_reset)
  values
    (now(), v_lsn, w.wal_bytes, d.bytes, d.files, a.archived_count, a.failed_count,
     a.last_archived_wal, a.last_failed_time, v_lag, pg_database_size(current_database()),
     c.n, c.write_time, c.sync_time, w.stats_reset);
  delete from public.ops_db_health_sample where sampled_at < now() - interval '8 days';
  return jsonb_build_object('wal_dir_bytes', d.bytes, 'archiver_lag_segments', v_lag);
end;
$$;
revoke execute on function public.grm_db_health_record() from public, anon, authenticated;

-- 최신 표본 + 비교용 이전 표본(55분 이상 전 중 가장 가까운 것, 없으면 가장 오래된 것). 비율 계산은 db_io_health.py.
create or replace function public.grm_db_health_status()
returns jsonb
language sql stable security definer set search_path to 'public' as $$
  with cur as (select * from public.ops_db_health_sample order by sampled_at desc limit 1),
  prev as (
    select p.* from public.ops_db_health_sample p, cur
     where p.sampled_at < cur.sampled_at
     order by (p.sampled_at <= cur.sampled_at - interval '55 minutes') desc, p.sampled_at desc
     limit 1)
  select jsonb_build_object(
    'samples', (select count(*) from public.ops_db_health_sample),
    'cur',     (select to_jsonb(cur) from cur),
    'prev',    (select to_jsonb(prev) from prev));
$$;
revoke execute on function public.grm_db_health_status() from public, anon, authenticated;
grant execute on function public.grm_db_health_status() to service_role;

-- ── 2. 같은 답이면 payload 를 다시 쓰지 않는다 ───────────────────────────────────────────────
-- 비교는 jsonb 가 아니라 text 다(156 머리: jsonb 는 1.0 과 1.00 을 같다고 본다 — 공개 응답은 text 바이트).
-- 프로필 캐시(152 의 본문 + update 두 갈래). 나머지는 152 와 같다.
create or replace function public.findings_inspector_profile_cache_refresh(p_budget_ms integer default 20000)
returns jsonb
language plpgsql security invoker set search_path to 'public' as $$
declare
  r        record;
  t_start  timestamptz := clock_timestamp();
  t0       timestamptz;
  v        jsonb;
  v_keys   text[];
  n_ok     integer := 0;
  n_err    integer := 0;
  n_pruned integer;
  budget   interval := make_interval(secs => greatest(1000, least(coalesce(p_budget_ms, 20000), 600000)) / 1000.0);
begin
  select coalesce(array_agg(distinct e->>'inspector_key'), '{}'::text[])
    into v_keys
    from jsonb_array_elements(coalesce(public.findings_inspector_index(), '[]'::jsonb)) e
   where coalesce(e->>'inspector_key', '') <> '';
  if cardinality(v_keys) = 0 then
    raise exception 'findings_inspector_index() empty — refusing to touch findings_inspector_profile_cache';
  end if;

  insert into public.findings_inspector_profile_cache (inspector_key)
  select k from unnest(v_keys) as u(k)
  on conflict (inspector_key) do nothing;

  with del as (
    delete from public.findings_inspector_profile_cache c
     where not (c.inspector_key = any(v_keys))
       and coalesce(c.refreshed_at, '-infinity'::timestamptz) < now() - interval '14 days'
    returning 1
  )
  select count(*) into n_pruned from del;

  for r in
    select c.inspector_key
      from public.findings_inspector_profile_cache c
     where c.inspector_key = any(v_keys)
     order by c.refreshed_at asc nulls first, c.inspector_key
  loop
    exit when clock_timestamp() - t_start > budget;
    begin
      t0 := clock_timestamp();
      v  := public.findings_inspector_profile_compute(r.inspector_key);
      -- 174: 기존 payload 가 있고 바이트까지 같으면 payload 를 SET 에서 뺀다(TOAST 를 다시 쓰지 않는다).
      update public.findings_inspector_profile_cache
         set computed_ms  = (extract(epoch from (clock_timestamp() - t0)) * 1000)::integer,
             refreshed_at = clock_timestamp(),
             last_error   = null
       where inspector_key = r.inspector_key
         and payload is not null
         and payload::text is not distinct from v::text;
      if not found then
        update public.findings_inspector_profile_cache
           set payload      = v,
               computed_ms  = (extract(epoch from (clock_timestamp() - t0)) * 1000)::integer,
               refreshed_at = clock_timestamp(),
               last_error   = null
         where inspector_key = r.inspector_key;
      end if;
      n_ok := n_ok + 1;
    exception when others then
      update public.findings_inspector_profile_cache
         set last_error = sqlerrm
       where inspector_key = r.inspector_key;
      n_err := n_err + 1;
    end;
  end loop;

  return jsonb_build_object(
    'target', cardinality(v_keys), 'computed', n_ok, 'error', n_err, 'pruned', n_pruned,
    'elapsed_ms', (extract(epoch from (clock_timestamp() - t_start)) * 1000)::integer);
end;
$$;
revoke execute on function public.findings_inspector_profile_cache_refresh(integer) from public, anon, authenticated;

-- 스냅샷 갱신(085 의 본문 + upsert 앞에 "같으면 시각만"). 7종 목록·계산 호출은 085 와 같다.
create or replace function public.rpc_snapshot_refresh() returns jsonb
language plpgsql security definer set search_path to 'public' as $$
declare
  r    record;
  t0   timestamptz;
  v    jsonb;
  ms   integer;
  done jsonb := '[]'::jsonb;
begin
  for r in
    select * from (values
      ('findings_stats',            '{}'::jsonb),
      ('findings_inspector_index',  '{}'::jsonb),
      ('findings_zone_category',    '{}'::jsonb),
      ('findings_category_matrix',  '{}'::jsonb),
      ('fda_inspection_stats',      '{}'::jsonb),
      ('findings_cfr_ranking',      '{"p_months": 12}'::jsonb),
      ('findings_recent_window',    '{"p_months": 12}'::jsonb)
    ) as t(rpc, args)
  loop
    t0 := clock_timestamp();
    v := case r.rpc
      when 'findings_stats'           then public.findings_stats_compute()
      when 'findings_inspector_index' then public.findings_inspector_index_compute()
      when 'findings_zone_category'   then public.findings_zone_category_compute()
      when 'findings_category_matrix' then public.findings_category_matrix_compute()
      when 'fda_inspection_stats'     then public.fda_inspection_stats_compute()
      when 'findings_cfr_ranking'     then public.findings_cfr_ranking_compute((r.args->>'p_months')::integer)
      when 'findings_recent_window'   then public.findings_recent_window_compute((r.args->>'p_months')::integer)
    end;
    ms := (extract(epoch from (clock_timestamp() - t0)) * 1000)::integer;
    -- 174: 바이트까지 같은 답이면 payload 는 건드리지 않고 신선도만 갱신한다.
    update public.rpc_snapshot
       set computed_ms = ms, refreshed_at = clock_timestamp()
     where rpc = r.rpc and args = r.args
       and payload::text is not distinct from v::text;
    if not found then
      insert into public.rpc_snapshot (rpc, args, payload, computed_ms, refreshed_at)
      values (r.rpc, r.args, v, ms, clock_timestamp())
      on conflict (rpc, args) do update
        set payload = excluded.payload, computed_ms = excluded.computed_ms, refreshed_at = excluded.refreshed_at;
    end if;
    done := done || jsonb_build_object('rpc', r.rpc, 'ms', ms);
  end loop;
  return done;
end;
$$;
revoke execute on function public.rpc_snapshot_refresh() from public, anon, authenticated;

-- ── 3. 주기 — 명령은 그대로, 스케줄만 바꾼다(잡이 없으면 건너뜀) ─────────────────────────────────
create extension if not exists pg_cron;
do $$
declare
  r record;
begin
  for r in
    select * from (values
      ('grm-rpc-snapshot-refresh',             '0,30 * * * *'),
      ('grm-findings-search-cache-hot',        '1,31 * * * *'),
      ('grm-findings-similar-cache',           '2 * * * *'),
      ('grm-findings-inspector-profile-cache', '3 * * * *'),
      ('grm-cron-history-retention',           '7 0 * * *')
    ) as t(jobname, sched)
  loop
    if exists (select 1 from cron.job j where j.jobname = r.jobname) then
      perform cron.alter_job((select j.jobid from cron.job j where j.jobname = r.jobname), schedule := r.sched);
    end if;
  end loop;
end;
$$;
select cron.schedule('grm-db-health-sample', '4,32 * * * *', $c$select public.grm_db_health_record()$c$);

-- 첫 표본을 지금 채운다 + PostgREST 스키마 캐시 갱신
select public.grm_db_health_record();
notify pgrst, 'reload schema';

-- ── 되돌리기(전문) ────────────────────────────────────────────────────────────────────────────
--   select cron.unschedule('grm-db-health-sample');
--   select cron.alter_job((select jobid from cron.job where jobname='grm-rpc-snapshot-refresh'),             schedule := '*/20 * * * *');
--   select cron.alter_job((select jobid from cron.job where jobname='grm-findings-search-cache-hot'),        schedule := '5,25,45 * * * *');
--   select cron.alter_job((select jobid from cron.job where jobname='grm-findings-similar-cache'),           schedule := '10,30,50 * * * *');
--   select cron.alter_job((select jobid from cron.job where jobname='grm-findings-inspector-profile-cache'), schedule := '15,35,55 * * * *');
--   select cron.alter_job((select jobid from cron.job where jobname='grm-cron-history-retention'),           schedule := '17 0 * * *');
--   (함수 2개는 085·152 파일의 본문으로 다시 create or replace. 표·함수 3개는 필요 없으면
--    drop function public.grm_db_health_status(); drop function public.grm_db_health_record(); drop table public.ops_db_health_sample;)
