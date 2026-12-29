\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 회원 기능을 운영에 켜는 순서표 그대로 올리고(221→222→223→224→227→225),
-- 거꾸로 내린 뒤(225→227→224→223→222→221) 처음과 같은지, 한 번 더 올리고 내려도 되는지 본다. 자료는 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
  alter role service_role bypassrls;
end $$;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
create schema private;
grant usage on schema private to authenticated;
create schema auth;
grant usage on schema auth to anon, authenticated, service_role;
create table auth.users (id uuid primary key, email_confirmed_at timestamptz);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
-- 227 이 읽는 운영 표(칸 이름·형 그대로, 필요한 칸만)
create table public.raw_signals (
  raw_signal_id text primary key, source text, source_kind text, published_date text, title text, firm_name text,
  official_url text, raw_json text, row_json text, ingested_at timestamptz not null default now());
create table public.findings (
  finding_id text primary key, raw_signal_id text, finding_text text, finding_text_ko text, finding_language text,
  scope_status text, review_status text, source text, document_type text, firm_name text, inspection_date text,
  document_id text);

-- 시험 밖 스키마에 처음 상태를 적어 둔다(public·private 의 표·보기·순번·함수·트리거·정책)
create schema t;
-- 회원 역할로 부르는 확인 함수(t.must) — 표/함수 비교(t.objects)에는 t 가 들어가지 않는다
grant usage on schema t to authenticated;
create view t.objects as
  select 'rel:' || n.nspname || '.' || c.relname || ':' || c.relkind::text as o
    from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname in ('public', 'private')
  union all
  select 'fn:' || p.oid::regprocedure::text from pg_proc p where p.pronamespace in ('public'::regnamespace, 'private'::regnamespace)
  union all
  select 'trg:' || tgrelid::regclass::text || '.' || tgname from pg_trigger
   where not tgisinternal and tgrelid in (select oid from pg_class where relnamespace in ('public'::regnamespace, 'private'::regnamespace))
  union all
  select 'pol:' || schemaname || '.' || tablename || '.' || policyname from pg_policies where schemaname in ('public', 'private');
create table t.before as select o from t.objects;
create function t.must(ok boolean, label text) returns void language plpgsql as $$
begin
  if ok is not true then raise exception '실패: %', label; end if;
  raise notice 'ok: %', label;
end $$;
grant execute on function t.must(boolean, text) to authenticated;

\set payload `cat tests/sql/_member_signals_payload.json`

-- ── 1회차: 올리기
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/223_mfds_signal_product.sql
\ir ../../web/migrations/224_member_signal_list.sql
select (public.mfds_member_signal_load(:'payload'::jsonb))->>'targets_changed';
\ir ../../web/migrations/227_member_signal_own_recalls.sql
\ir ../../web/migrations/225_member_alert.sql
select t.must((select count(*) from t.objects where o not in (select o from t.before)) > 0, 'up 1: new objects');
select t.must(to_regclass('public.member_answer') is null, 'up 1: no per-product answer table');
select t.must((select count(*) from public.mfds_member_signal) > 0, 'up 1: notices loaded');
-- anon 은 새 함수·표 어느 것도 못 쓴다
select t.must(not exists (select 1 from information_schema.routine_privileges
                           where grantee = 'anon' and routine_schema in ('public', 'private')
                             and (routine_name like 'member\_%' or routine_name like 'mfds\_%')), 'up 1: anon has no function');
select t.must(not exists (select 1 from information_schema.role_table_grants
                           where grantee = 'anon' and table_schema = 'public'
                             and (table_name like 'member\_%' or table_name like 'mfds\_%')), 'up 1: anon has no table');
-- 회원 쪽 모양: 시험 회원 하나로 목록이 나온다
insert into auth.users values ('00000000-0000-0000-0000-0000000000a1', now());
set role authenticated;
select set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-0000000000a1', false);
select t.must(jsonb_typeof(public.member_signal_list()) = 'object', 'up 1: member list answers');
select t.must(jsonb_typeof(public.member_firm_search('가상')) = 'object', 'up 1: firm search answers');
select t.must((public.member_alert_set(true)) ->> 'enabled' = 'true', 'up 1: alert on');
select t.must(public.member_data_clear() >= 0, 'up 1: clear');
reset role;
delete from auth.users;

-- ── 1회차: 내리기(거꾸로)
\ir ../../web/migrations/rollback/225_member_alert_down.sql
\ir ../../web/migrations/rollback/227_member_signal_own_recalls_down.sql
\ir ../../web/migrations/rollback/224_member_signal_list_down.sql
\ir ../../web/migrations/rollback/223_mfds_signal_product_down.sql
\ir ../../web/migrations/rollback/222_mfds_permit_store_down.sql
\ir ../../web/migrations/rollback/221_member_items_down.sql
select string_agg(o, ', ' order by o) as left_over from t.objects where o not in (select o from t.before);
select string_agg(o, ', ' order by o) as missing from t.before where o not in (select o from t.objects);
select t.must(not exists (select o from t.objects except select o from t.before), 'down 1: nothing left over');
select t.must(not exists (select o from t.before except select o from t.objects), 'down 1: nothing extra removed');

-- ── 2회차: 다시 올리고 다시 내린다(첫 적용이 실패해 내렸다가 다시 하는 날)
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/223_mfds_signal_product.sql
\ir ../../web/migrations/224_member_signal_list.sql
select (public.mfds_member_signal_load(:'payload'::jsonb))->>'targets_changed';
\ir ../../web/migrations/227_member_signal_own_recalls.sql
\ir ../../web/migrations/225_member_alert.sql
select t.must((select count(*) from public.mfds_member_signal) > 0, 'up 2: notices loaded');
\ir ../../web/migrations/rollback/225_member_alert_down.sql
\ir ../../web/migrations/rollback/227_member_signal_own_recalls_down.sql
\ir ../../web/migrations/rollback/224_member_signal_list_down.sql
\ir ../../web/migrations/rollback/223_mfds_signal_product_down.sql
\ir ../../web/migrations/rollback/222_mfds_permit_store_down.sql
\ir ../../web/migrations/rollback/221_member_items_down.sql
select t.must(not exists (select o from t.objects except select o from t.before), 'down 2: nothing left over');
select t.must(not exists (select o from t.before except select o from t.objects), 'down 2: nothing extra removed');
\echo member_stack_up_down ok
