\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 233(국문 칸이 빈 식약처 공개 글)을 205·227 위에 얹어 앞뒤를 견준다. 값은 모두 지어낸 것이다.
-- 확인: 빈 칸 + KO 는 원문 · 채워진 칸은 그대로 · 번역 전 영문·거절·겹친 글은 나가지 않음 · 권한과 받는 값 그대로 · 되돌리기.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
create schema private;
create schema auth;
create table auth.users (id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
create table public.raw_signals (
  raw_signal_id text primary key, document_id text, source text, source_kind text, published_date text, title text,
  firm_name text, official_url text, raw_json text, row_json text, ingested_at timestamptz not null default now());
-- 국문 칸은 운영처럼 not null default ''
create table public.findings (
  finding_id text primary key, raw_signal_id text, document_id text, document_type text, source text,
  firm_name text, firm_key text, published_date text, inspection_date text,
  finding_text text, finding_text_ko text not null default '', finding_language text, scope_status text, review_status text);
create table public.firm_alias (alias_key text primary key, canonical_key text not null);
-- 운영과 같은 정의(105·178) — tests/sql/firm_mfds_cert_timeline.sql 과 같다.
create or replace function public.grm_firm_group_keys(p_key text)
returns text[] language sql stable security definer set search_path = public as $$
  with c as (select coalesce((select a.canonical_key from public.firm_alias a where a.alias_key = p_key), p_key) as ck)
  select array(select ck from c union select a.alias_key from public.firm_alias a, c where a.canonical_key = c.ck);
$$;
create or replace function public.grm_firm_event_key(p_name text)
returns text language sql stable set search_path = public as $$
  select coalesce((select a.canonical_key from public.firm_alias a where a.alias_key = z.v), z.v)
    from (select nullif(regexp_replace(regexp_replace(coalesce(p_name, ''), '\(\s*[주유사]\s*\)|㈜|주식회사|유한회사', '', 'g'),
                                       '[\s.,]+', '', 'g'), '') as v) z;
$$;
\ir ../../web/migrations/142_mfds_gmp_cert.sql
\ir ../../web/migrations/143_mfds_gmp_cert_link_rules.sql
\ir ../../web/migrations/144_mfds_gmp_cert_new_firm_nodes.sql
\ir ../../web/migrations/204_mfds_gmp_cert_lineage.sql
\ir ../../web/migrations/205_firm_mfds_cert_by_firm_key.sql
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/223_mfds_signal_product.sql
\ir ../../web/migrations/224_member_signal_list.sql
\ir ../../web/migrations/227_member_signal_own_recalls.sql

insert into public.raw_signals (raw_signal_id, document_id, source, source_kind, published_date, title, firm_name, official_url, raw_json) values
  ('insp', 'd1', 'MFDS', 'gmp-inspection', '2026-01-01', '실사',   '가제약', 'https://example.test/1', '{}'),
  ('act1', 'd2', 'MFDS', 'admin-action',   '2026-01-02', '처분 1', '가제약', 'https://example.test/2', '{}'),
  ('act2', 'd3', 'MFDS', 'admin-action',   '2026-01-03', '처분 2', '가제약', 'https://example.test/3', '{}'),
  ('act3', 'd4', 'MFDS', 'admin-action',   '2026-01-04', '처분 3', '가제약', 'https://example.test/4', '{}');
insert into public.findings (finding_id, raw_signal_id, document_id, document_type, source, firm_name, firm_key, published_date,
                             finding_text, finding_text_ko, finding_language, scope_status, review_status)
  select v.id, v.raw, r.document_id, r.source_kind, 'MFDS', '가제약', '가제약', r.published_date, v.orig, v.ko, v.lang, v.scope, v.review
    from (values
      ('f1', 'insp', '실사 원문 1', '',         'KO', 'ok', 'accepted'),
      ('f2', 'insp', '실사 원문 2', '다듬은 2', 'KO', 'ok', 'accepted'),
      ('f3', 'insp', '실사 원문 3', '',         'KO', 'ok', 'accepted'),
      ('f4', 'insp', 'English original', '',    'EN', 'ok', 'accepted'),
      ('f5', 'insp', '거절한 글',   '',         'KO', 'ok', 'rejected'),
      ('g1', 'act1', '처분 원문',   '',         'KO', 'ok', 'accepted'),
      ('g2', 'act1', 'Not translated', '',      'EN', 'ok', 'accepted'),
      ('g3', 'act1', '겹친 글',     '',         'KO', 'superseded', 'accepted'),
      ('h1', 'act2', '처분 원문 가', '첫째',    'KO', 'ok', 'accepted'),
      ('h2', 'act2', '처분 원문 나', '둘째',    'KO', 'ok', 'accepted'),
      ('i1', 'act3', 'Only English', '',        'EN', 'ok', 'accepted')) v(id, raw, orig, ko, lang, scope, review)
    join public.raw_signals r on r.raw_signal_id = v.raw;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version)
  select raw_signal_id, 'admin-action', '가제약', '{firm}', '{}', repeat('a', 64), 't'
    from public.raw_signals where source_kind = 'admin-action';

create schema t;
create table t.snap (label text primary key, firm jsonb, member jsonb, meta jsonb);
create function t.take(p_label text) returns void language sql as $$
  insert into t.snap
  select p_label, public.firm_mfds_timeline('가제약'), public.member_signal_list_for(null, '가제약'),
         (select jsonb_object_agg(p.proname, jsonb_build_array(p.oid::text, pg_get_function_arguments(p.oid), pg_get_function_result(p.oid),
                                                               p.proacl::text, p.prosecdef, p.provolatile::text, p.proconfig::text))
            from pg_proc p where p.pronamespace = 'public'::regnamespace
             and p.proname in ('firm_mfds_timeline', 'member_signal_list_for'))
$$;
create function t.ev(p_label text, p_doc text) returns text language sql as $$
  select e ->> 'text_ko' from t.snap s, jsonb_array_elements(s.firm -> 'events') e where s.label = p_label and e ->> 'doc_id' = p_doc $$;
create function t.sm(p_label text, p_raw text) returns text language sql as $$
  select i ->> 'summary' from t.snap s, jsonb_array_elements(s.member -> 'items') i where s.label = p_label and i ->> 'id' = 'mfds-raw:' || p_raw $$;
-- 고친 칸(text_ko·summary)만 뺀 나머지
create function t.rest(p_label text) returns jsonb language sql as $$
  select jsonb_build_object('fk', firm - 'events', 'mk', member - 'items', 'meta', meta,
    'ev', (select jsonb_agg(e - 'text_ko' order by n) from jsonb_array_elements(firm -> 'events') with ordinality x(e, n)),
    'it', (select jsonb_agg(i - 'summary' order by n) from jsonb_array_elements(member -> 'items') with ordinality x(i, n)))
    from t.snap where label = p_label $$;

select t.take('before');
\ir ../../web/migrations/233_mfds_ko_original_text.sql
select t.take('after');
\ir ../../web/migrations/rollback/233_mfds_ko_original_text_down.sql
select t.take('down');
\ir ../../web/migrations/233_mfds_ko_original_text.sql
select t.take('again');

do $$ begin
  -- 고치기 전: 빈 칸 글이 빠져 있다(이 시험이 실제 흠을 재현하는지)
  assert t.ev('before', 'd1') = '다듬은 2', 'before insp: ' || coalesce(t.ev('before', 'd1'), 'null');
  assert t.ev('before', 'd2') is null and t.sm('before', 'act1') = '', 'before action';
  -- 고친 뒤: 원문이 국문인 것만 들어오고 차례(finding_id)가 맞다
  assert t.ev('after', 'd1') = E'실사 원문 1\n다듬은 2\n실사 원문 3', 'after insp: ' || coalesce(t.ev('after', 'd1'), 'null');
  assert t.ev('after', 'd2') = '처분 원문', 'after action: ' || coalesce(t.ev('after', 'd2'), 'null');
  assert t.sm('after', 'act1') = '처분 원문', 'after summary: ' || coalesce(t.sm('after', 'act1'), 'null');
  -- 채워진 글은 그대로, 번역 전 영문뿐인 문서는 나오지 않는다
  assert t.ev('after', 'd3') = E'첫째\n둘째' and t.sm('after', 'act2') = E'첫째\n둘째', 'filled rows changed';
  assert t.ev('after', 'd4') is null and t.sm('after', 'act3') is null, 'untranslated document shown';
  assert (select firm::text || member::text from t.snap where label = 'after') !~ '거절한 글|겹친 글', 'hidden row shown';
  -- 나머지 칸·권한·받는 값·돌려주는 형은 그대로
  assert t.rest('after') = t.rest('before'), 'other fields changed';
  assert t.rest('before') -> 'ev' is not null and jsonb_array_length(t.rest('before') -> 'it') = 3, 'empty fixture';
  -- 되돌리면 앞과 같고, 다시 올려도 같다
  assert (select (firm, member, meta) from t.snap where label = 'down') = (select (firm, member, meta) from t.snap where label = 'before'), 'rollback';
  assert (select (firm, member, meta) from t.snap where label = 'again') = (select (firm, member, meta) from t.snap where label = 'after'), 'reapply';
end $$;
