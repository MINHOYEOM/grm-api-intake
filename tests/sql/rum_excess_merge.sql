\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 216(두 번 빼지 않기)을 188 상태 위에 실제로 얹고 되돌린다. 값은 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;

create table public.rum_daily (snap_date date, metric text, value integer, sample_interval numeric);
create table public.rum_referrer_daily (snap_date date, referer_host text, visits integer, sample_interval numeric);
create table public.rum_device_daily (snap_date date, device_type text, visits integer, sample_interval numeric);
-- 판정 보기 셋은 216 이 바꾸지 않는다 — 결과만 표로 흉내 낸다.
create table public.rum_anomaly_days (snap_date date, visits integer, baseline numeric, ratio numeric, source text, reason text);
create table public.rum_anomaly_paths (snap_date date, request_path text, visits integer, baseline integer, excess integer);
create table public.rum_anomaly_countries (snap_date date, country text, visits integer, baseline numeric, excess integer, tier text);

-- 01 평범 · 02 경로+나라 겹침(나라가 큼) · 03 경로만 · 04 나라만 · 05 제외일 · 06 겹침(경로가 큼) · 07 watch 만
insert into public.rum_daily select ('2030-01-0' || d)::date, m, v, 1 from (values
  (1,100),(2,1000),(3,400),(4,500),(5,9000),(6,700),(7,150)) x(d, v), (values ('visits'),('page_views')) y(m);
insert into public.rum_referrer_daily select ('2030-01-0' || d)::date, h, v, 1 from (values
  (1,'(direct)',60),(1,'a.example',40),(2,'(direct)',950),(2,'a.example',50),(3,'(direct)',360),(3,'a.example',40),
  (4,'(direct)',450),(4,'a.example',50),(5,'(direct)',8990),(5,'a.example',10),(6,'(direct)',660),(6,'a.example',40),
  (7,'(direct)',100),(7,'a.example',50)) x(d, h, v);
insert into public.rum_device_daily select snap_date, k, case k when 'mobile' then 10 else value - 10 end, 1
  from public.rum_daily, (values ('desktop'),('mobile')) y(k) where metric = 'visits';
insert into public.rum_anomaly_days values ('2030-01-05', 9000, 100, 90, 'auto', 'x');
insert into public.rum_anomaly_paths values ('2030-01-02','/p/',252,2,250), ('2030-01-03','/p/',302,2,300), ('2030-01-06','/p/',502,2,500);
insert into public.rum_anomaly_countries values ('2030-01-02','AA',500,0,500,'cut'), ('2030-01-02','BB',100,0,100,'cut'),
  ('2030-01-04','AA',400,0,400,'cut'), ('2030-01-06','AA',200,0,200,'cut'), ('2030-01-07','CC',60,10,50,'watch');

-- 188 상태(= 216 의 되돌리기 본문)에서 시작한다.
\ir ../../web/migrations/rollback/216_rum_excess_merge_down.sql
do $$ begin
  if (select value from rum_daily_clean where snap_date = '2030-01-02' and metric = 'visits') <> 150 then
    raise exception '188 상태가 재현되지 않음(1000 − 600 − 250 = 150)'; end if;
end $$;

\ir ../../web/migrations/216_rum_excess_merge.sql
\ir ../../web/migrations/216_rum_excess_merge.sql
do $$
declare got text;
begin
  select string_agg(value::text, ',' order by snap_date) into got from rum_daily_clean where metric = 'visits';
  if got is distinct from '100,400,100,100,200,150' then raise exception '방문 %', got; end if;
  select string_agg(value::text, ',' order by snap_date) into got from rum_daily_clean where metric = 'page_views';
  if got is distinct from '100,400,100,100,200,150' then raise exception '페이지뷰 %', got; end if;
  if exists (select 1 from rum_daily_clean d
              join (select snap_date, sum(visits) v from rum_referrer_daily_clean group by 1) r using (snap_date)
              join (select snap_date, sum(visits) v from rum_device_daily_clean group by 1) k using (snap_date)
             where d.metric = 'visits' and (d.value <> r.v or d.value <> k.v)) then
    raise exception '방문·유입·기기 합계가 어긋남'; end if;
  if rum_anomaly_summary('2030-01-01', '2030-01-07') ->> 'excess_merge' is distinct from 'max' then raise exception '표지 없음'; end if;
  if jsonb_array_length(rum_anomaly_summary('2030-01-01', '2030-01-07') -> 'excluded_days') <> 1 then raise exception '제외일 목록'; end if;
  if has_table_privilege('anon', 'public.rum_anomaly_excess', 'select')
     or has_function_privilege('anon', 'public.rum_anomaly_summary(date, date)', 'execute') then raise exception 'anon 에 열림'; end if;
  if has_table_privilege('authenticated', 'public.rum_anomaly_excess', 'insert')
     or not has_table_privilege('authenticated', 'public.rum_anomaly_excess', 'select') then raise exception 'authenticated 권한'; end if;
  if (select count(*) from pg_class where relname in ('rum_anomaly_excess', 'rum_daily_clean', 'rum_referrer_daily_clean', 'rum_device_daily_clean')
        and 'security_invoker=true' = any(reloptions)) <> 4 then raise exception 'security_invoker 빠짐'; end if;
end $$;

\ir ../../web/migrations/rollback/216_rum_excess_merge_down.sql
do $$ begin
  if to_regclass('public.rum_anomaly_excess') is not null then raise exception '되돌리기 뒤 보기가 남음'; end if;
  if (select value from rum_daily_clean where snap_date = '2030-01-02' and metric = 'visits') <> 150
     or rum_anomaly_summary('2030-01-01', '2030-01-07') ? 'excess_merge' then raise exception '되돌리기 실패'; end if;
end $$;
\echo '216 OK'
