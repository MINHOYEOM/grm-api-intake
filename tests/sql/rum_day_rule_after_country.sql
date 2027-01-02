\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 257 을 실제로 얹고 되돌린다. 값은 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
end $$;

create table public.rum_daily (snap_date date, metric text, value integer, sample_interval numeric);
create table public.rum_referrer_daily (snap_date date, referer_host text, visits integer, sample_interval numeric);
create table public.rum_country_daily (snap_date date, country text, visits integer, sample_interval numeric);
create table public.rum_anomaly_overrides (snap_date date, excluded boolean, note text);

-- 30일 평소(방문 100) · 02-01 한 나라 봇(빼면 평소) · 02-02 흩어진 봇(나라 규칙에 안 걸림)
insert into public.rum_daily select date '2030-01-01' + g, 'visits', 100, 1 from generate_series(0, 29) g;
insert into public.rum_referrer_daily select date '2030-01-01' + g, '(direct)', 50, 1 from generate_series(0, 29) g;
insert into public.rum_country_daily select date '2030-01-01' + g, 'AA', 2, 1 from generate_series(0, 29) g;
insert into public.rum_daily values ('2030-02-01', 'visits', 1000, 1), ('2030-02-02', 'visits', 1000, 1);
insert into public.rum_referrer_daily values ('2030-02-01', '(direct)', 950, 1), ('2030-02-02', '(direct)', 950, 1);
insert into public.rum_country_daily values ('2030-02-01', 'AA', 900, 1);

-- 257 전(되돌리기 파일 = 188·139 본문)
\i web/migrations/rollback/257_rum_day_rule_after_country_down.sql
do $$ begin
  assert (select count(*) from public.rum_anomaly_days) = 2, '257 전에는 두 날 모두 빠진다';
end $$;

\i web/migrations/257_rum_day_rule_after_country.sql
do $$ begin
  assert (select array_agg(snap_date order by snap_date) from public.rum_anomaly_days) = array[date '2030-02-02'],
         '나라 하나가 원인인 날은 남는다';
  assert (select excess from public.rum_anomaly_countries where snap_date = '2030-02-01' and tier = 'cut') = 898,
         '남은 날의 그 나라는 깎인다';
end $$;

\i web/migrations/rollback/257_rum_day_rule_after_country_down.sql
do $$ begin
  assert (select count(*) from public.rum_anomaly_days) = 2, '되돌리면 원래대로';
end $$;
