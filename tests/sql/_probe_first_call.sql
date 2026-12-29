\set ON_ERROR_STOP on
-- 시험용 빈 DB 에서만(운영 DB 에는 auto_explain 을 켜지 않는다). 합치지 않는 확인용 PR 의 파일.
-- 회사 찾기(222 mfds_permit_firm_search) 첫 호출이 몇 초 걸리는 까닭을 함수 안 질의 단위로 본다.
--   ① 처음 전체 넣기(42,664품목) + analyze → 첫 호출·둘째 호출
--   ② vacuum analyze 뒤 매일 갱신만큼(500품목 고침, mfds_permit_upsert) + analyze → 새 접속 첫 호출·둘째 호출
--   ③ ② 와 같되 analyze 없이(매일 작업이 analyze 를 안 할 때) → 새 접속 첫 호출
-- 업체·제품 이름은 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
create schema private;
create schema auth;
create table auth.users (id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
select version();
show jit;

insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, entp_no, cancel_name, main_ingr_raw, content_sha)
select (400000000 + g)::text, '크기정' || g,
       case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000) || '(주)',
       case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000),
       (5000 + g % 3000)::text, case when g % 5 = 0 then '취하' else '정상' end, '[M000001]크기성분' || (g % 400), repeat('a', 64)
  from generate_series(1, 42664) g;

create function pg_temp.timed(q text) returns numeric language plpgsql as $f$
declare t0 timestamptz := clock_timestamp();
begin
  execute q;
  return round((extract(epoch from clock_timestamp() - t0) * 1000)::numeric, 1);
end $f$;

-- ① 처음 전체 넣기 + analyze
analyze public.mfds_permit_item;
\connect
load 'auto_explain';
set auto_explain.log_level = 'notice';
set auto_explain.log_min_duration = 0;
set auto_explain.log_analyze = on;
set auto_explain.log_buffers = on;
set auto_explain.log_timing = on;
set auto_explain.log_nested_statements = on;
set auto_explain.log_format = 'text';
create function pg_temp.timed(q text) returns numeric language plpgsql as $f$
declare t0 timestamptz := clock_timestamp();
begin
  execute q;
  return round((extract(epoch from clock_timestamp() - t0) * 1000)::numeric, 1);
end $f$;
\echo '=== case1 first call (full load + analyze) ==='
select 'case1 first ms' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;
\echo '=== case1 second call ==='
select 'case1 second ms' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;
reset auto_explain.log_min_duration;

-- ② vacuum analyze 뒤 매일 갱신만큼 고치기(500품목: 상태·지문 바뀜) + analyze
vacuum analyze public.mfds_permit_item;
select (public.mfds_permit_upsert((
  select jsonb_agg(jsonb_build_object(
           'item_seq', (400000000 + g)::text, 'item_name', '크기정' || g || ' 바뀜',
           'entp_name', case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000) || '(주)',
           'entp_key', case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000),
           'entp_no', (5000 + g % 3000)::text, 'cancel_name', '정상', 'main_ingr_raw', '[M000001]크기성분' || (g % 400),
           'content_sha', repeat('b', 64)))
    from generate_series(1, 42664, 85) g), false, '2026-12-29'))->>'n_failed' as case2_upsert_failed;
analyze public.mfds_permit_item;
\connect
load 'auto_explain';
set auto_explain.log_level = 'notice';
set auto_explain.log_min_duration = 0;
set auto_explain.log_analyze = on;
set auto_explain.log_buffers = on;
set auto_explain.log_nested_statements = on;
create function pg_temp.timed(q text) returns numeric language plpgsql as $f$
declare t0 timestamptz := clock_timestamp();
begin
  execute q;
  return round((extract(epoch from clock_timestamp() - t0) * 1000)::numeric, 1);
end $f$;
\echo '=== case2 first call (vacuum, then daily 500 changes + analyze, new connection) ==='
select 'case2 first ms' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;
\echo '=== case2 second call ==='
select 'case2 second ms' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;

-- ③ 다시 500품목 고치되 analyze 없이
\connect
select (public.mfds_permit_upsert((
  select jsonb_agg(jsonb_build_object(
           'item_seq', (400000000 + g)::text, 'item_name', '크기정' || g || ' 또 바뀜',
           'entp_name', case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000) || '(주)',
           'entp_key', case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000),
           'entp_no', (5000 + g % 3000)::text, 'cancel_name', '정상', 'main_ingr_raw', '[M000001]크기성분' || (g % 400),
           'content_sha', repeat('c', 64)))
    from generate_series(7, 42664, 85) g), false, '2026-12-30'))->>'n_failed' as case3_upsert_failed;
\connect
create function pg_temp.timed(q text) returns numeric language plpgsql as $f$
declare t0 timestamptz := clock_timestamp();
begin
  execute q;
  return round((extract(epoch from clock_timestamp() - t0) * 1000)::numeric, 1);
end $f$;
select 'case3 first ms' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;
select 'case3 second ms' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;

-- ④ ① 을 auto_explain 없이 다시(관측 장치 몫을 빼고 시간만): 표를 비우고 다시 넣기 + analyze
\connect
truncate public.mfds_permit_item cascade;
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, entp_no, cancel_name, main_ingr_raw, content_sha)
select (400000000 + g)::text, '크기정' || g,
       case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000) || '(주)',
       case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000),
       (5000 + g % 3000)::text, case when g % 5 = 0 then '취하' else '정상' end, '[M000001]크기성분' || (g % 400), repeat('a', 64)
  from generate_series(1, 42664) g;
analyze public.mfds_permit_item;
\connect
create function pg_temp.timed(q text) returns numeric language plpgsql as $f$
declare t0 timestamptz := clock_timestamp();
begin
  execute q;
  return round((extract(epoch from clock_timestamp() - t0) * 1000)::numeric, 1);
end $f$;
select 'case4 first ms (no auto_explain)' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;
select 'case4 second ms' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;
-- 첫 호출 뒤 한 번 더 새 접속(첫 호출이 고쳐 놓은 것이 접속을 넘어 남는지)
\connect
create function pg_temp.timed(q text) returns numeric language plpgsql as $f$
declare t0 timestamptz := clock_timestamp();
begin
  execute q;
  return round((extract(epoch from clock_timestamp() - t0) * 1000)::numeric, 1);
end $f$;
select 'case4 new connection first ms' as k, pg_temp.timed($q$select public.mfds_permit_firm_search('크기', 20)$q$) as v;
