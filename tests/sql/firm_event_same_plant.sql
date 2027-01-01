\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 228(같은 시설번호의 실사 모두 싣기)을 202·211 위에 얹어 보고 되돌리기까지 돌린다. 값은 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
end $$;
alter default privileges in schema public grant execute on functions to anon, authenticated;
alter default privileges in schema public grant all on tables to anon, authenticated;

create schema cron;
create table cron.job (jobname text primary key, schedule text, command text);
create function cron.schedule(p_name text, p_when text, p_cmd text) returns bigint language sql as $$
  insert into cron.job values (p_name, p_when, p_cmd) returning 1::bigint $$;
create function cron.unschedule(p_name text) returns boolean language sql as $$
  delete from cron.job where jobname = p_name returning true $$;

create table public.findings (
  finding_id bigserial, raw_signal_id text, firm_name text, firm_key text, finding_text_ko text default '지적',
  finding_language text default 'EN', scope_status text default 'ok', review_status text default 'ok');
create table public.raw_signals (raw_signal_id text primary key, raw_json text);
create table public.fda_inspections (inspection_id bigint, firm_key text, fei_number text, legal_name text, city text,
  state text, country_name text, inspection_end_date date, country_key text default '');
create table public.import_alert_listing (alert_no text, firm_key text, active boolean, last_seen date);
create table public.firm_event (
  event_id text primary key, event_kind text not null, event_date date not null, occurred_on date, date_basis text not null default 'x',
  entity_key text not null default 'x', fei text, firm_key text, firm_name text, country_key text not null default '',
  match_basis text not null, source_ref text not null, doc_id text, verdict text, center_group text, related_event_id text,
  detail jsonb not null default '{}'::jsonb, refreshed_at timestamptz not null default now());
create function public.grm_firm_group_keys(p_key text) returns text[] language sql stable as $$ select array[p_key] $$;


create function public.t_insp(p_id bigint, p_name text, p_key text, p_fei text, p_end date, p_verdict text, p_country text default 'US') returns void language sql as $$
  insert into public.fda_inspections values (p_id, p_key, p_fei, p_name, 'City', '', 'Country', p_end, p_country);
  insert into public.firm_event (event_id, event_kind, event_date, occurred_on, fei, firm_key, firm_name, match_basis, source_ref, verdict, country_key)
  values ('fdainsp|' || p_id, 'fda_inspection', p_end, p_end, p_fei, p_key, p_name, 'fei', p_id::text, p_verdict, p_country);
$$;
create function public.t_483(p_ref text, p_firm text, p_key text, p_fei text, p_end date, p_country text default 'US') returns void language sql as $$
  insert into public.firm_event (event_id, event_kind, event_date, occurred_on, fei, firm_key, firm_name, match_basis, source_ref, country_key)
  values ('fda483|' || p_ref, 'fda_483', p_end + 30, p_end, p_fei, p_key, p_firm, 'fei', p_ref, p_country);
  insert into public.findings (raw_signal_id, firm_name, firm_key) values (p_ref, p_firm, p_key);
$$;

-- 철자가 다른 같은 공장: 문서는 Pharma, 실사 자료는 Pharm.
select public.t_483('a1', 'Demo Pharma Co.', 'demo pharma', '3100000001', '2026-05-19');
select public.t_insp(11, 'Demo Pharm Co.', 'demo pharm', '3100000001', '2026-05-19', 'OAI');
select public.t_insp(12, 'Demo Pharm Co.', 'demo pharm', '3100000001', '2019-10-25', 'OAI');
-- 주인이 바뀐 공장: 이름이 같은 실사 하나 + 다른 이름 실사 하나 + 다른 이름의 483.
select public.t_483('b1', 'Old Owner', 'old owner', '3100000002', '2020-01-10');
select public.t_insp(21, 'Old Owner', 'old owner', '3100000002', '2020-01-10', 'VAI');
select public.t_insp(22, 'New Owner', 'new owner', '3100000002', '2024-01-10', 'NAI');
select public.t_483('b2', 'New Owner', 'new owner', '3100000002', '2024-01-10');
-- 다른 공장(같은 이름)의 실사는 끌려오지 않는다.
select public.t_insp(23, 'New Owner', 'new owner', '3100000099', '2025-01-10', 'OAI');
-- 근거가 없는 다른 이름의 공장 → 넓히지 않는다. 나라 표기만 다르고 첫 낱말이 같으면 넓힌다.
select public.t_483('c1', 'Univ Lab', 'univ lab', '3100000003', '2025-02-04', 'CN');
select public.t_insp(31, 'Food Lab Inc', 'food lab', '3100000003', '2024-05-17', 'OAI', 'US');
select public.t_483('d1', 'Pliva Demo c/o Parent', 'pliva demo c/o parent', '3100000004', '2018-05-31', 'US');
select public.t_insp(41, 'PLIVA Local d.o.o.', 'pliva local', '3100000004', '2020-11-27', 'VAI', 'HR');
-- 같은 나라라도 이름이 다르고 근거가 없으면 빠진다(번호가 잘못 적힌 문서).
select public.t_483('w1', 'Wrong Number', 'wrong number', '3100000005', '2016-12-23');
select public.t_483('w2', 'Wrong Number Two', 'wrong number two', '3100000005', '2015-07-28');
select public.t_insp(51, 'Right Plant', 'right plant', '3100000005', '2024-11-15', 'OAI');
-- 확인 목록에 있는 곳은 이름·날짜가 달라도 넓힌다. 같은 번호라도 목록에 없는 이름은 빠진다.
select public.t_483('s1', 'The Tranzonic Demo', 'tranzonic demo', '3010034070', '2016-01-10');
select public.t_483('s2', 'Someone Else', 'someone else', '3010034070', '2016-02-10');
select public.t_insp(61, 'Innocore Demo', 'innocore demo', '3010034070', '2024-03-10', 'OAI');

\ir ../../web/migrations/202_firm_event_timeline.sql
\ir ../../web/migrations/211_firm_event_wl_link.sql
create table public.t_before as
  select k, public.firm_event_timeline(k) as j from (select firm_key as k from public.findings union select firm_key from public.fda_inspections) x;

-- 228 에는 220 의 판정 함수도 들어 있다. 그 함수의 표는 여기 없으므로 만들 때 본문을 확인하지 않는다(시험은 wl_fei_inspection_statement.sql).
set check_function_bodies = off;
\ir ../../web/migrations/228_firm_event_same_plant.sql
\ir ../../web/migrations/228_firm_event_same_plant.sql
reset check_function_bodies;

-- 실사 목록: 번호 + 다른 이름이면 *.
create function public.t_list(p_key text) returns text language sql as $$
  select coalesce(string_agg((e ->> 'source_ref') || case when (e ->> 'other_name')::boolean then '*' else '' end, ' ' order by e ->> 'source_ref'), '')
    from jsonb_array_elements(public.firm_event_timeline(p_key) -> 'events') e where e ->> 'kind' = 'fda_inspection' $$;

do $$ begin
  assert public.t_list('demo pharma') = '11* 12*', 'spelling: ' || public.t_list('demo pharma');
  assert public.t_list('old owner') = '21 22*', 'owner: ' || public.t_list('old owner');
  assert public.t_list('new owner') = '21* 22 23', 'new owner: ' || public.t_list('new owner');
  assert public.t_list('univ lab') = '' and public.t_list('wrong number') = '' and public.t_list('wrong number two') = '', 'wrong fei stays out';
  assert public.t_list('tranzonic demo') = '61*' and public.t_list('someone else') = '', 'confirmed list';
  -- 근거가 없는 번호로 찾은 남의 회사 이름은 문서 줄에도 적지 않는다. 확인된 곳은 그대로 적는다.
  assert public.firm_event_timeline('wrong number') #> '{events,0,site}' = 'null', 'no foreign name';
  assert public.firm_event_timeline('demo pharma') #>> '{events,0,site,name}' = 'Demo Pharm Co.', 'site kept';
  assert public.t_list('pliva demo c/o parent') = '41*', 'country label differs, same first word';
  assert public.firm_event_timeline('demo pharma') -> 'names' = '["Demo Pharma Co."]', 'names';
  -- 다른 이름의 483 은 종전대로 싣지 않는다.
  assert not exists (select 1 from jsonb_array_elements(public.firm_event_timeline('old owner') -> 'events') e where e ->> 'source_ref' = 'b2'), '483 unchanged';
  -- 끊기는 것 0: 종전 사건은 그대로이고, 는 것은 모두 다른 이름의 실사다. 제조소 수도 같다.
  assert not exists (
    select 1 from public.t_before b, jsonb_array_elements(b.j -> 'events') o
     where not exists (select 1 from jsonb_array_elements(public.firm_event_timeline(b.k) -> 'events') n where n - 'other_name' - 'site' = o - 'site')), 'nothing lost';
  assert not exists (
    select 1 from public.t_before b, jsonb_array_elements(public.firm_event_timeline(b.k) -> 'events') n
     where not coalesce((n ->> 'other_name')::boolean, false)
       and not exists (select 1 from jsonb_array_elements(b.j -> 'events') o where n - 'other_name' - 'site' = o - 'site')), 'only inspections added';
  assert not exists (select 1 from public.t_before b where b.j -> 'sites' <> public.firm_event_timeline(b.k) -> 'sites'), 'sites unchanged';
  assert public.firm_event_timeline('') -> 'events' = '[]' and public.firm_event_timeline('') -> 'names' = '[]', 'empty key';
  assert has_function_privilege('anon', 'public.firm_event_timeline(text)', 'execute'), 'anon';
end $$;

\ir ../../web/migrations/rollback/228_firm_event_same_plant_down.sql
do $$ begin
  assert not exists (select 1 from public.t_before b where b.j <> public.firm_event_timeline(b.k)), '211 body back';
  assert has_function_privilege('anon', 'public.firm_event_timeline(text)', 'execute'), 'anon after rollback';
end $$;
