-- 197 similar_cache_split — 유사 사례 캐시 갱신을 짧은 회차로 쪼개고, DB 가 느리면 스스로 멈춘다.
-- Max web/migrations prefix was 195 on main, 196 on PR #2396(이 파일은 그 위에 쌓는다). 함수 1개 추가·1개 교체·cron 1개 변경.
-- ★적용은 사람이 한다(머지만으로는 적용되지 않는다). 196 뒤에, DB 가 정상일 때.
--
-- ★왜(2026-12-23 00:05 KST 장애, 로그만으로 확인한 사실):
--   · 00:02 에 시작한 300초 회차가 00:05~ 의 전면 지연과 겹쳤고 420초 제한에 걸려 00:09:42 에 취소됐다.
--     이 갱신이 장애를 일으켰다는 증거는 없다(12-20·21·22 같은 회차는 301~302초에 정상 종료). 다만 DB 가 밀린 뒤에도
--     계속 돌아 부담을 더했다.
--   · 한 회차가 한 트랜잭션이라 취소되면 그 회차에 계산한 답을 전부 잃는다.
--   · 예산은 행과 행 사이에서만 본다. 한 행이 늦어지면 예산을 넘겨도 멈추지 못한다.
--
-- ★무엇을
--   1) grm_db_slow_sessions(초): 그 시간 넘게 실행 중인 다른 접속 수(자기 제외).
--   2) refresh: 5초 넘게 실행 중인 다른 요청이 3개 이상이면 시작하지 않고, 행마다 다시 봐서 멈춘다.
--      방금 계산한 행이 지난번의 3배·15초를 모두 넘으면 멈춘다. 반환에 'stopped'(done·budget·busy·slow_row)만 더한다.
--      일찍 멈추면 postgres_logs 에 한 줄 남긴다. 대상·순서·저장·정리 규칙은 162 그대로다.
--   3) cron: 300초 × 하루 3회 → 23초 × 하루 40회. 하루 예산은 900초 → 920초로 거의 같다.
--      UTC 15·16·20·21·22시(KST 00·01·05·06·07시)의 6·14·18·24·36·42·48·54분.
--      수집 창(UTC 17:17~19:17), hot 캐시(:01·:31), 상태 표본(:04·:32), 실사관 프로필(15·22시 :10, ~72초),
--      22:20·22:30·21:10 작업의 시작 분을 피한다.
--
-- ★행 하나만 끊는 시간 제한은 넣지 않았다: statement_timeout 은 함수 안에서 바꿔도 이미 시작한 문장에 걸리지 않는다.
--   대신 회차 전체를 90초에 끊는다(23초 예산 + 평소 최대 한 행 35초 + 대상 계산 ~3초). 끊기면 잃는 것은 그 회차뿐이다.
-- ★한계: 밀린 양은 줄지 않는다. 하루 ~900초는 약 190행이고 대상은 약 2,034행이라 한 바퀴 약 11일 —
--   읽기 한도 8일을 넘긴 행은 지금처럼 원 계산으로 답한다. 주기·예산을 바꾸는 일은 이 파일 밖이다.
--
-- ★검증법(적용 뒤):
--   select jobname, schedule, command from cron.job where jobname = 'grm-findings-similar-cache';
--   select public.grm_db_slow_sessions();                         -- 평소 0~2
--   select usename, state, count(*) from pg_stat_activity where backend_type = 'client backend' group by 1, 2;
--                                                                 -- state 가 비어 있으면 남의 접속을 못 보는 것(판정이 안 걸린다)
--   select start_time, status, end_time - start_time as took from cron.job_run_details
--    where jobid = (select jobid from cron.job where jobname = 'grm-findings-similar-cache')
--    order by start_time desc limit 10;                            -- 60초 안팎 이하, status = succeeded
--   일찍 멈춘 회차: postgres_logs 에서 'findings_similar_cache_refresh:' 검색.
--
-- ★되돌리기: 162 파일의 함수 정의(create or replace … $$; + revoke)를 다시 실행하고 아래 두 줄.
--   select cron.alter_job((select jobid from cron.job where jobname='grm-findings-similar-cache'), schedule := '2 15,16,22 * * *',
--          command := $c$set statement_timeout = '420s'; select public.findings_similar_cache_refresh(300000, 2000)$c$);
--   drop function public.grm_db_slow_sessions(integer);

-- ── 1. 지금 오래 걸리는 접속 수 ───────────────────────────────────────────────────────────
-- pg_stat_activity 는 트랜잭션 안에서 첫 값이 그대로 남으므로, 매번 새로 읽게 비운다.
create or replace function public.grm_db_slow_sessions(p_seconds integer default 5)
returns integer
language plpgsql volatile security invoker set search_path to 'public' as $$
begin
  perform pg_stat_clear_snapshot();
  return (select count(*)::integer
            from pg_stat_activity a
           where a.backend_type = 'client backend'
             and a.pid <> pg_backend_pid()
             and a.state = 'active'
             and a.query_start < clock_timestamp() - make_interval(secs => greatest(1, p_seconds)));
end;
$$;
revoke execute on function public.grm_db_slow_sessions(integer) from public, anon, authenticated;

comment on function public.grm_db_slow_sessions(integer) is
  '지정한 초보다 오래 실행 중인 다른 접속 수(자기 제외). 캐시 갱신이 바쁠 때 스스로 멈추는 데 쓴다. (197)';

-- ── 2. 갱신 — 162 본문 + 멈춤 조건 ────────────────────────────────────────────────────────
create or replace function public.findings_similar_cache_refresh(
  p_budget_ms integer default 20000,
  p_max_rows  integer default 200
) returns jsonb
language plpgsql security invoker set search_path to 'public', 'extensions' as $$
declare
  r        record;
  t_start  timestamptz := clock_timestamp();
  t0       timestamptz;
  v        jsonb;
  v_targets text[];
  n_target integer;
  n_ok     integer := 0;
  n_err    integer := 0;
  n_pruned integer;
  n_off    integer := 0;
  v_ms     integer;
  v_stop   text := 'done';
  budget   interval := make_interval(secs => greatest(1000, least(coalesce(p_budget_ms, 20000), 600000)) / 1000.0);
begin
  -- 197: DB 가 이미 밀려 있으면 대상 계산(~2.3초)도 하지 않고 이번 회차를 넘긴다.
  if public.grm_db_slow_sessions() >= 3 then
    raise log 'findings_similar_cache_refresh: skipped (busy)';
    return jsonb_build_object('target', null, 'computed', 0, 'error', 0, 'pruned', 0, 'pruned_off_target', 0,
      'stopped', 'busy', 'elapsed_ms', (extract(epoch from (clock_timestamp() - t_start)) * 1000)::integer);
  end if;

  -- 162: targets 는 한 번만 계산한다(호출당 ~2.3초). 종전 count + 루프 두 번 호출과 같은 집합.
  select coalesce(array_agg(t.finding_id), '{}'::text[]) into v_targets
    from public.findings_similar_cache_targets() as t(finding_id);
  n_target := cardinality(v_targets);

  for r in
    select t.finding_id, s.computed_ms as prev_ms
      from unnest(v_targets) as t(finding_id)
      left join public.findings_similar_cache s using (finding_id)
     where s.finding_id is null or s.refreshed_at < now() - interval '3 days'
     order by s.refreshed_at nulls first, t.finding_id
     limit greatest(1, least(coalesce(p_max_rows, 200), 2000))
  loop
    if clock_timestamp() - t_start > budget then
      v_stop := 'budget';
      exit;
    end if;
    if public.grm_db_slow_sessions() >= 3 then
      v_stop := 'busy';
      exit;
    end if;
    begin
      t0 := clock_timestamp();
      v := public.findings_similar_to_compute(r.finding_id, 5);
      -- 158: 바이트까지 같은 답이면 payload 는 SET 에서 뺀다(TOAST 를 다시 쓰지 않는다). 신선도는 종전대로 갱신.
      update public.findings_similar_cache
         set computed_ms = (extract(epoch from (clock_timestamp() - t0)) * 1000)::integer, refreshed_at = clock_timestamp()
       where finding_id = r.finding_id
         and payload::text is not distinct from v::text;
      if not found then
        insert into public.findings_similar_cache (finding_id, payload, computed_ms, refreshed_at)
        values (r.finding_id, v, (extract(epoch from (clock_timestamp() - t0)) * 1000)::integer, clock_timestamp())
        on conflict (finding_id) do update
          set payload = excluded.payload, computed_ms = excluded.computed_ms, refreshed_at = excluded.refreshed_at;
      end if;
      n_ok := n_ok + 1;
    exception when others then
      n_err := n_err + 1;
    end;
    -- 197: 이 행이 지난번보다 3배 넘게(그리고 15초 넘게) 걸렸으면 DB 가 느려진 것으로 보고 멈춘다.
    -- 지난 기록이 없는 행은 36초(평소 최대 35초)를 기준으로 한다. 방금 계산한 답은 저장된 채로 남는다.
    v_ms := (extract(epoch from (clock_timestamp() - t0)) * 1000)::integer;
    if v_ms > greatest(15000, 3 * coalesce(r.prev_ms, 12000)) then
      v_stop := 'slow_row';
      exit;
    end if;
  end loop;

  with del as (
    delete from public.findings_similar_cache s
     where s.refreshed_at < now() - interval '14 days'
    returning 1
  )
  select count(*) into n_pruned from del;

  -- 162: 대상 밖 행은 1일 유예 뒤 지운다. targets 가 비면(검색 캐시 비었음·읽기 실패) 건너뛴다.
  if n_target > 0 then
    with off_del as (
      delete from public.findings_similar_cache s
       where s.refreshed_at < now() - interval '1 day'
         and not exists (select 1 from unnest(v_targets) as u(finding_id) where u.finding_id = s.finding_id)
      returning 1
    )
    select count(*) into n_off from off_del;
  end if;

  if v_stop in ('busy', 'slow_row') then
    raise log 'findings_similar_cache_refresh: stopped early (%), computed %', v_stop, n_ok;
  end if;

  return jsonb_build_object(
    'target', n_target, 'computed', n_ok, 'error', n_err, 'pruned', n_pruned,
    'pruned_off_target', n_off, 'stopped', v_stop,
    'elapsed_ms', (extract(epoch from (clock_timestamp() - t_start)) * 1000)::integer);
end;
$$;
revoke execute on function public.findings_similar_cache_refresh(integer, integer) from public, anon, authenticated;

-- ── 3. 짧은 회차로 ────────────────────────────────────────────────────────────────────────
do $$
begin
  if exists (select 1 from cron.job j where j.jobname = 'grm-findings-similar-cache') then
    perform cron.alter_job((select j.jobid from cron.job j where j.jobname = 'grm-findings-similar-cache'),
      schedule := '6,14,18,24,36,42,48,54 15,16,20,21,22 * * *',
      command  := $c$set statement_timeout = '90s'; select public.findings_similar_cache_refresh(23000, 200)$c$);
  end if;
end;
$$;
