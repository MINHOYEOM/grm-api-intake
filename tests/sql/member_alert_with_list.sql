\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 운영 순서대로 올린 실제 목록 함수(227)와 알림 메일의 입력(225)을 함께 돌린다.
-- 켠 지 30일 된 회원이 회사를 하나 더한 날: 기존 회사의 보내지 않은 시그널은 남고, 새 회사의 지난 시그널은 나가지 않는다.
-- 회원·회사·제품·시그널은 지어낸 것이다. 공고 자료만 저장소의 정본이다. 부르는 쪽이 -v up=<225 파일> 을 준다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
  alter role service_role bypassrls;
end $$;
grant usage on schema public to anon, authenticated, service_role;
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
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/223_mfds_signal_product.sql
\ir ../../web/migrations/224_member_signal_list.sql
\set payload `cat tests/sql/_member_signals_payload.json`
select (public.mfds_member_signal_load(:'payload'::jsonb)) ->> 'targets_changed';
\ir ../../web/migrations/227_member_signal_own_recalls.sql
\i :up

create schema t;
create function t.eq(p_got anyelement, p_want anyelement, p_what text) returns void language plpgsql as $$
begin if p_got is distinct from p_want then raise exception '%: got %, want %', p_what, p_got, p_want; end if; end $$;
create function t.day(p_ago integer) returns text language sql stable as $$
  select ((now() at time zone 'Asia/Seoul')::date - p_ago)::text $$;

-- 198500227 은 재평가 공고에 실린 번호, 카보머는 원료 규제에 걸리는 첨가제(업체는 가상)
select t.eq((public.mfds_permit_upsert(jsonb_build_array(
  jsonb_build_object('item_seq', '198500227', 'item_name', '가상주', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '정상', 'ingr_raw', '[M000001]카보머940', 'content_sha', repeat('a', 64)),
  jsonb_build_object('item_seq', '300000002', 'item_name', '둘째정', 'entp_name', '둘째제약(주)', 'entp_key', '둘째제약',
                     'entp_no', '12', 'cancel_name', '정상', 'ingr_raw', '[M000001]카보머940', 'content_sha', repeat('b', 64))),
  false, '2026-12-28') ->> 'n_failed')::int, 0, 'permits loaded');

-- id | 갈래 | 공개 며칠 전 | 들어온 때 | 원문 업체
create temp table src (id text, kind text, ago integer, came interval, firm text);
insert into src values
  ('a-recall', 'recall-quality', 1, '-1 day', '가상제약(주)'),
  ('a-firm', 'admin-action', 1, '-1 day', '가상제약(주)'),
  ('a-unlisted', 'recall-quality', 1, '-1 day', '가상제약(주)'),
  ('a-insp', 'gmp-inspection', 1, '-1 day', '가상제약(주)'),
  ('a-insp-past', 'gmp-inspection', 40, '-1 day', '가상제약(주)'),      -- 켜기 전에 공개된 실사가 뒤늦게 들어옴
  ('a-past', 'recall-quality', 40, '-40 days', '가상제약(주)'),
  ('ab-recall', 'recall-quality', 1, '-1 day', '가상제약(주)'),          -- 두 회사 제품이 함께 든 회수
  ('b-recall', 'recall-quality', 1, '-1 day', '둘째제약(주)'),
  ('b-firm', 'admin-action', 1, '-1 day', '둘째제약(주)'),
  ('b-insp', 'gmp-inspection', 1, '1 minute', '둘째제약(주)'),           -- 회사를 더하기 전날 공개된 실사
  ('b-after', 'recall-quality', 0, '1 minute', '둘째제약(주)'),
  ('b-insp-after', 'gmp-inspection', 0, '1 minute', '둘째제약(주)');
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json, ingested_at)
  select id, 'MFDS', kind, t.day(ago), id, firm, 'https://example.test/' || id, '{}', now() + came from src;
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status,
                             source, document_type, firm_name, inspection_date, document_id)
  select 'f-' || id, id, '원문', '지적', 'KO', 'ok', 'accepted', 'MFDS', kind, firm, t.day(ago + 60), 'd-' || id from src;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version)
  select id, kind, firm, case when kind = 'admin-action' then '{firm}' else '{items}' end::text[], '{}', repeat('1', 64), 't'
    from src where kind <> 'gmp-inspection';
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name) values
  ('a-recall', 1, '198500227', 'code', 'holder', '가상주', '가상제약(주)'),
  ('a-unlisted', 1, null, 'none', 'holder', '가상환', '가상제약(주)'),
  ('a-past', 1, '198500227', 'code', 'holder', '가상주', '가상제약(주)'),
  ('ab-recall', 1, '198500227', 'code', 'holder', '가상주', '가상제약(주)'),
  ('ab-recall', 2, '300000002', 'code', 'holder', '둘째정', '둘째제약(주)'),
  ('b-recall', 1, '300000002', 'code', 'holder', '둘째정', '둘째제약(주)'),
  ('b-after', 1, '300000002', 'code', 'holder', '둘째정', '둘째제약(주)');
update public.mfds_member_signal set created_at = now() - interval '1 day';

-- 회원: 가상제약을 등록하고 알림을 켠 지 30일
\set u '00000000-0000-0000-0000-00000000000a'
insert into auth.users values (:'u', now());
set role authenticated;
select set_config('request.jwt.claim.sub', :'u', false);
select public.member_item_add('[{"kind":"company","key":"가상제약|11","label":"가상제약"}]');
select public.member_alert_set(true, 'ko');
reset role;
update public.member_item set created_at = now() - interval '30 days';
update public.member_alert_pref set enabled_at = now() - interval '30 days';

-- 새 시그널 = 발송 작업이 받은 시그널에서 이미 본 것(seen)을 뺀 것. 공고는 갈래(kind_code)로 적는다.
create function t.fresh() returns text language sql stable as $$
  select string_agg(distinct case when s ->> 'id' like 'mfds-raw:%' then substr(s ->> 'id', 10) else s ->> 'kind_code' end, ','
                    order by case when s ->> 'id' like 'mfds-raw:%' then substr(s ->> 'id', 10) else s ->> 'kind_code' end)
    from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s where not m.seen ? (s ->> 'id') $$;
select public.member_signal_list_for(:'u') #> '{items}' as items \gset
select t.eq((select count(*) from jsonb_array_elements(:'items'::jsonb) i where i -> 'firm_keys' is distinct from '["가상제약"]'), 0::bigint, 'one company on every row');
select i ->> 'kind_code' as family from jsonb_array_elements(:'items'::jsonb) i where i -> 'match' ? 'families' limit 1 \gset
select t.eq(:'family' <> '' and :'family' <> 'reevaluation', true, 'an ingredient rule is in the list');
select t.fresh() as alone \gset
select t.eq(:'alone', (select string_agg(x, ',' order by x) from unnest(array['a-firm', 'a-insp', 'a-recall', 'a-unlisted', 'ab-recall', 'reevaluation', :'family']) x), 'before adding a company');

-- 둘째제약을 더한다
set role authenticated;
select public.member_item_add('[{"kind":"company","key":"둘째제약|12","label":"둘째제약"}]');
reset role;
select t.eq((select string_agg(substr(i ->> 'id', 10), ',' order by i ->> 'id') from jsonb_array_elements(public.member_signal_list_for(:'u') -> 'items') i
  where i -> 'firm_keys' = '["둘째제약"]'), 'b-after,b-firm,b-insp,b-insp-after,b-recall', 'rows of the added company');
select t.eq((select count(*) from jsonb_array_elements(public.member_signal_list_for(:'u') -> 'items') i
  where jsonb_array_length(i -> 'firm_keys') = 2), 2::bigint, 'the shared recall and the ingredient rule carry both');
select t.eq(t.fresh(), (select string_agg(x, ',' order by x) from unnest(array['a-firm', 'a-insp', 'a-recall', 'a-unlisted', 'ab-recall', 'reevaluation', :'family', 'b-after', 'b-insp-after']) x),
  'the other company keeps its unsent signals, the added one brings nothing from the past');
select t.eq((select m.starts from public.member_alert_inputs() m), jsonb_build_object('198500227', t.day(30), '300000002', t.day(0)),
  'start of each product');
select t.eq((select row_to_json(m)::text ~ '제약|firm_keys|example.test' from public.member_alert_inputs() m), false, 'no company in the input of the mail');
-- 더한 회사를 빼면 처음과 같다
set role authenticated;
select public.member_item_remove('company', array['둘째제약|12']);
reset role;
select t.eq(t.fresh(), :'alone', 'removing it changes nothing for the other');
\echo member_alert_with_list ok
