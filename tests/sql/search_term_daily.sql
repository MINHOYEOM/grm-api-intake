\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 212(사이트 안 검색어)를 실제로 얹어 쓰기·거르기·상한·권한·보관·되돌리기를 돌린다. 값은 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
end $$;
grant usage on schema public to anon, authenticated;
alter default privileges in schema public grant execute on functions to anon, authenticated;
alter default privileges in schema public grant all on tables to anon, authenticated;

create schema cron;
create table cron.job (jobname text primary key, schedule text, command text);
create function cron.schedule(p_name text, p_when text, p_cmd text) returns bigint language sql as $$
  insert into cron.job values (p_name, p_when, p_cmd) returning 1::bigint $$;
create function cron.unschedule(p_name text) returns boolean language sql as $$
  delete from cron.job where jobname = p_name returning true $$;
create schema private;
create table private.who (admin boolean);
insert into private.who values (null);
create function private.is_admin() returns boolean language sql stable as $$ select admin from private.who $$;
create table public.bad_days (snap_date date);
create view public.rum_anomaly_days as select snap_date from public.bad_days;

\ir ../../web/migrations/212_search_term_daily.sql

-- 1. 방문자 권한으로 쓴다
set role anon;
select public.search_term_bump('  청정실   Airlock ', 'ko', 12, 'search');
select public.search_term_bump('청정실 airlock', 'ko', 9, 'both');
select public.search_term_bump('청정실 airlock', 'ko', null, 'click');
select public.search_term_bump('청정실 airlock', 'ko', null, 'click');      -- 찾은 횟수(2)를 넘지 못한다
select public.search_term_bump('없는 말', 'ko', null, 'click');              -- 줄이 없으면 만들지 않는다
select public.search_term_bump('21 CFR 211.192', 'en', 0, 'search');
select public.search_term_bump('ㅊㅈㅅ', 'xx', -5, 'search');                 -- 모르는 언어는 ko, 틀린 건수는 비움
-- 버려야 하는 말
select public.search_term_bump(x, 'ko', 1, 'search') from unnest(array[
  'hong@example.com', '010-1234-5678', '01012345678', '010 1234 5678', '+82 10 1234 5678', '02)123-4567',
  '900101-1234567', '900101-1', '123-45-67890', '1588-1234', '김철수 010.1234.5678 연락', '1234 5678 9012 3456',
  'www.example.com', 'https://a.b/c', 'example.co.kr', 'a', '', '日本語', '０１０１２３４５６７８',
  repeat('가', 101), repeat('a', 5000)]) x;
select public.search_term_bump(null, null, null, 'search');
do $$ begin
  begin perform public.search_term_bump('abc', 'ko', 1, 'open'); raise exception 'unknown kind accepted';
  exception when others then if sqlerrm not like '%unknown kind%' then raise; end if; end;
  begin perform 1 from public.search_term_daily; raise exception 'anon can read the table';
  exception when insufficient_privilege then null; end;
  begin perform public.search_term_report(30); raise exception 'anon can run the report';
  exception when insufficient_privilege then null; end;
  begin perform public.search_term_purge(); raise exception 'anon can purge';
  exception when insufficient_privilege then null; end;
end $$;
reset role;

do $$
declare r record;
begin
  if (select count(*) from public.search_term_daily) <> 3 then
    raise exception 'expected 3 rows, got %', (select string_agg(term, ' | ') from public.search_term_daily);
  end if;
  select * into r from public.search_term_daily where term = '청정실 airlock';
  if (r.searches, r.clicks, r.results) is distinct from (2, 2, 9) then raise exception 'bad counts %', r; end if;
  select * into r from public.search_term_daily where term = 'ㅊㅈㅅ';
  if r.lang <> 'ko' or r.results is not null then raise exception 'bad fallback %', r; end if;
end $$;

-- 2. 읽기: 로그인만 한 사람은 거절(검사 값이 null 이어도), 관리자만
set role authenticated;
do $$ begin
  begin perform public.search_term_report(30); raise exception 'non-admin can read';
  exception when insufficient_privilege then null; end;
  begin perform 1 from public.search_term_daily; raise exception 'signed-in can read the table';
  exception when insufficient_privilege then null; end;
end $$;
reset role;
update private.who set admin = true;
insert into public.search_term_daily values
  ((now() at time zone 'Asia/Seoul')::date - 1, 'ko', '봇이 넣은 말', 50, 0, 0),
  ((now() at time zone 'Asia/Seoul')::date - 2, 'en', '21 cfr 211.192', 4, 1, 7),
  ((now() at time zone 'Asia/Seoul')::date - 40, 'ko', '오래된 말', 9, 0, 0);
insert into public.bad_days values ((now() at time zone 'Asia/Seoul')::date - 1);
set role authenticated;
do $$
declare j jsonb := public.search_term_report(30);
begin
  if (j->>'searches')::int <> 8 or (j->>'terms')::int <> 3 then raise exception 'report %', j; end if;
  if j->'top'->0->>'term' <> '21 cfr 211.192' or (j->'top'->0->>'searches')::int <> 5
     or (j->'top'->0->>'results')::int <> 0 then raise exception 'latest result count %', j; end if;
  if jsonb_array_length(j->'zero') <> 1 then raise exception 'zero list %', j; end if;
  if (public.search_term_report(9999)->>'terms')::int <> 4 then raise exception 'range clamp'; end if;
end $$;
reset role;

-- 3. 하루 상한
truncate public.search_term_daily;
insert into public.search_term_daily select (now() at time zone 'Asia/Seoul')::date, 'ko', 'term ' || g, 1, 0, 1 from generate_series(1, 1000) g;
set role anon;
select public.search_term_bump('one more', 'ko', 1, 'search');
select public.search_term_bump('term 1', 'ko', 1, 'search');
reset role;
do $$ begin
  if exists (select 1 from public.search_term_daily where term = 'one more') then raise exception 'term cap'; end if;
  if (select searches from public.search_term_daily where term = 'term 1') <> 2 then raise exception 'existing term must still count'; end if;
end $$;
update public.search_term_daily set searches = 200 where term = 'term 1';
set role anon;
select public.search_term_bump('term 1', 'ko', 1, 'both');
reset role;
do $$ begin
  if (select (searches, clicks) from public.search_term_daily where term = 'term 1') is distinct from (200, 0) then raise exception 'per-term cap'; end if;
end $$;
update public.search_term_daily set searches = 5000 where term = 'term 2';
set role anon;
select public.search_term_bump('term 3', 'ko', 1, 'search');
reset role;
do $$ begin
  if (select searches from public.search_term_daily where term = 'term 3') <> 1 then raise exception 'day total cap'; end if;
end $$;

-- 4. 보관 90일 — 오늘 포함 90번째 날은 남고 91번째 날은 지운다
truncate public.search_term_daily;
insert into public.search_term_daily select (now() at time zone 'Asia/Seoul')::date - g, 'ko', 'day', 1, 0, 1 from unnest(array[0, 89, 90, 200]) g;
do $$ begin
  if public.search_term_purge() <> 2 then raise exception 'purge count'; end if;
  if (select command from cron.job where jobname = 'grm-search-term-purge') is null then raise exception 'cron missing'; end if;
end $$;

-- 5. 되돌리기
\ir ../../web/migrations/rollback/212_search_term_daily_down.sql
do $$ begin
  if to_regclass('public.search_term_daily') is not null
     or exists (select 1 from pg_proc where proname like 'search_term_%')
     or exists (select 1 from cron.job) then raise exception 'rollback left something'; end if;
end $$;
\echo search_term_daily ok
