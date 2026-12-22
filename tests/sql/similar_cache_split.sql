-- 197 유사 사례 캐시 갱신의 멈춤 조건을 격리 PostgreSQL 에서 확인한다. 운영 DB 에는 닿지 않는다.
-- 앞선 migration 이 만드는 것 가운데 이 함수가 쓰는 것만 작은 대역으로 둔다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname='anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname='authenticated') then create role authenticated; end if;
end $$;
create schema if not exists extensions;
create schema cron;
create table cron.job (jobid bigint primary key, jobname text, schedule text, command text);
insert into cron.job values (6, 'grm-findings-similar-cache', '2 15,16,22 * * *', 'old'), (4, 'grm-findings-search-cache-hot', '1,31 * * * *', 'hot');
create function cron.alter_job(p_id bigint, schedule text, command text) returns void language sql as
  $$ update cron.job j set schedule = alter_job.schedule, command = alter_job.command where j.jobid = p_id $$;
create table public.findings_similar_cache (finding_id text primary key, payload jsonb, computed_ms integer, refreshed_at timestamptz);
create function public.findings_similar_cache_targets() returns setof text language sql stable as
  $$ select 'f' || g from generate_series(1, 5) g $$;
create table public.t_delay (finding_id text primary key, secs numeric);
create function public.findings_similar_to_compute(p_id text, p_n integer) returns jsonb language plpgsql as $$
begin
  perform pg_sleep(coalesce((select secs from public.t_delay where finding_id = p_id), 0));
  if p_id = 'f3' then raise exception 'boom'; end if;
  return jsonb_build_object('id', p_id);
end $$;

\ir ../../web/migrations/197_similar_cache_split.sql

-- 예약: 유사 캐시만 바뀐다.
do $$ begin
  assert (select schedule = '6,14,18,24,36,42,48,54 15,16,20,21,22 * * *' and command like '%90s%(23000, 200)' from cron.job where jobid = 6), 'cron';
  assert (select command = 'hot' from cron.job where jobid = 4), 'other job touched';
  assert not has_function_privilege('anon', 'public.grm_db_slow_sessions(integer)', 'execute'), 'anon slow';
  assert not has_function_privilege('authenticated', 'public.findings_similar_cache_refresh(integer, integer)', 'execute'), 'auth refresh';
end $$;

-- 한가할 때: 끝까지 돌고, 한 행의 실패는 나머지를 막지 않는다.
do $$ declare j jsonb; begin
  j := public.findings_similar_cache_refresh(20000, 200);
  assert j->>'stopped' = 'done' and (j->>'computed')::int = 4 and (j->>'error')::int = 1 and (j->>'target')::int = 5, j::text;
end $$;

-- 예산을 넘기면 멈춘다(최소 예산 1초).
truncate public.findings_similar_cache;
insert into public.t_delay values ('f1', 0.7), ('f2', 0.7);
do $$ declare j jsonb; begin
  j := public.findings_similar_cache_refresh(1000, 200);
  assert j->>'stopped' = 'budget' and (j->>'computed')::int = 2, j::text;
end $$;

-- 느려진 행: 지난 0.1초 → 이번 15초 넘김. 답은 저장하고 멈춘다. 평소 느린 행은 멈추지 않는다.
truncate public.findings_similar_cache;
truncate public.t_delay;
insert into public.findings_similar_cache values ('f1', '{}', 100, now() - interval '5 days');
insert into public.findings_similar_cache select 'f' || g, '{}', 100, now() from generate_series(2, 5) g where g <> 2;
insert into public.findings_similar_cache values ('f2', '{}', 100, now() - interval '4 days');
insert into public.t_delay values ('f1', 15.3);
do $$ declare j jsonb; begin
  j := public.findings_similar_cache_refresh(60000, 200);
  assert j->>'stopped' = 'slow_row' and (j->>'computed')::int = 1, j::text;
  assert (select payload->>'id' = 'f1' and refreshed_at > now() - interval '1 minute' from public.findings_similar_cache where finding_id = 'f1'), 'saved';
end $$;
update public.findings_similar_cache set computed_ms = 14000, refreshed_at = now() - interval '5 days' where finding_id = 'f1';
do $$ declare j jsonb; begin
  j := public.findings_similar_cache_refresh(60000, 200);
  assert j->>'stopped' = 'done' and (j->>'computed')::int = 2, j::text;
end $$;
truncate public.t_delay;
