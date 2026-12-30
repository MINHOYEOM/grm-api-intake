\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 235(다른 회사 사례 + 마약류·임상시험 회사 단위)를 233 위에 얹고 앞뒤를 견준다. 값은 모두 지어낸 것이다.
-- 확인: 제형 읽기 쌍 · 성분 조합+제형이 같은 다른 회사 회수만 한 줄로 · 자기 회수·12개월 밖·공개 전·다른 제형·성분 하나만 같음은 빠짐 · 임상·마약류 처분은 회사 단위 · 나머지 그대로 · 되돌리기.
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

\ir ../../web/migrations/233_mfds_ko_original_text.sql

-- 제형 읽기 — 갈려야 하는 쌍과 이름 뒤 함량·포장·괄호
do $$ begin
  assert public.mfds_item_form('가상정10밀리그램(가상성분)') = 'tab', 'tab';
  assert public.mfds_item_form('가상서방정10밀리그램') = 'sr-tab', 'sr-tab';
  assert public.mfds_item_form('가상정', '흰색 장용 필름코팅정') = 'ec-tab', 'ec by chart';
  assert public.mfds_item_form('가상정', '흰색 원형 정제') = 'tab', 'plain chart';
  assert public.mfds_item_form('가상주1그램(수출용)') = 'inj', 'inj';
  assert public.mfds_item_form('가상점안액0.5%') = 'eye', 'eye';
  assert public.mfds_item_form('가상점이액') = 'ear', 'ear';
  assert public.mfds_item_form('가상연질캡슐') = 'softcap' and public.mfds_item_form('가상캡슐') = 'cap', 'caps';
  assert public.mfds_item_form('가상시럽') = 'liq' and public.mfds_item_form('가상건조시럽') = 'drysyr', 'syrups';
  assert public.mfds_item_form('가상구강붕해정') = 'odt' and public.mfds_item_form('가상츄어블정') = 'chew', 'odt chew';
  assert public.mfds_item_form('가상정밀') is null, 'word inside a name';
  assert public.mfds_item_form('가상혈장') is null and public.mfds_item_form(null) is null, 'unknown';
end $$;

-- 등록 회사 가상제약(정 {M1}·서방정 {M1}·주사 {M1,M2}·점안 {M2}) · 다른 회사 남의제약·셋째제약
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, entp_no, cancel_name, main_codes, chart, content_sha)
  select v.seq, v.nm, v.firm || '(주)', v.firm, v.no, v.st, v.codes::text[], v.chart, repeat('a', 64)
    from (values
      ('400000001', '가상정10밀리그램(가)', '가상제약', '11', '정상', '{M1}', '흰색 원형 정제'),
      ('400000002', '가상서방정', '가상제약', '11', '정상', '{M1}', ''),
      ('400000003', '가상주', '가상제약', '11', '정상', '{M1,M2}', ''),
      ('400000004', '가상점안액', '가상제약', '11', '정상', '{M2}', ''),
      ('400000005', '가상옛정', '가상제약', '11', '취하', '{M3}', ''),
      ('400000011', '남의정5밀리그램', '남의제약', '99', '정상', '{M1}', ''),
      ('400000012', '남의주', '남의제약', '99', '정상', '{M2}', ''),
      ('400000013', '남의점안액', '남의제약', '99', '정상', '{M1,M2}', ''),
      ('400000014', '남의서방정', '남의제약', '99', '정상', '{M1}', ''),
      ('400000015', '남의옛정', '남의제약', '99', '정상', '{M3}', ''),
      ('400000021', '셋째정', '셋째제약', '77', '정상', '{M1}', '')) v(seq, nm, firm, no, st, codes, chart);
insert into auth.users values ('00000000-0000-0000-0000-000000000001');
insert into public.member_item (user_id, kind, item_key, label, mark) values
  ('00000000-0000-0000-0000-000000000001', 'company', '가상제약|11', '가상제약', null);

create function pg_temp.d(n int) returns text language sql as $$ select (((now() at time zone 'Asia/Seoul')::date) - n)::text $$;
insert into public.raw_signals (raw_signal_id, document_id, source, source_kind, published_date, title, firm_name, official_url, raw_json)
  select v.id, v.id, 'MFDS', v.kind, pg_temp.d(v.ago), v.title, v.firm, 'https://example.test/' || v.id, '{}'
    from (values
      ('c1', 'recall-quality', 10,  '남의정 회수 1', '남의제약(주)'),    -- 정 {M1} — 사례(가장 최근)
      ('c2', 'recall-quality', 40,  '남의정 회수 2', '남의제약(주)'),    -- 정 {M1} — 같은 줄
      ('c3', 'recall-quality', 200, '셋째정 회수',   '셋째제약(주)'),    -- 정 {M1}, 다른 업체 — 같은 줄
      ('c4', 'recall-quality', 400, '남의정 옛 회수', '남의제약(주)'),   -- 12개월 밖
      ('c5', 'recall-quality', 20,  '남의주 회수',   '남의제약(주)'),    -- 주사 {M2} — 등록 회사 주사는 {M1,M2}: 성분 하나만 같음
      ('c6', 'recall-quality', 20,  '남의점안 회수', '남의제약(주)'),    -- 점안 {M1,M2} — 성분은 같고 제형이 다름
      ('c7', 'recall-quality', 15,  '남의서방정 회수', '남의제약(주)'),  -- 서방정 {M1} — 사례, 정과 다른 줄. 공개 글 없음 → 빠짐
      ('c8', 'recall-quality', 5,   '가상정 회수',   '가상제약(주)'),    -- 자기 회수 — 회수·처분에만
      ('c9', 'admin-action',   30,  '남의정 처분',   '남의제약(주)'),    -- 행정처분은 사례가 아니다
      ('k1', 'admin-action',   8,   '가상제약 임상시험 처분', '가상제약(주)'),
      ('k2', 'admin-action',   9,   '가상제약 마약류 처분',   '가상제약(주)'),
      ('k3', 'admin-action',   9,   '남의제약 마약류 처분',   '남의제약(주)')) v(id, kind, ago, title, firm);
insert into public.findings (finding_id, raw_signal_id, document_id, document_type, source, firm_name, published_date,
                             finding_text, finding_text_ko, finding_language, scope_status, review_status)
  select 'f-' || r.raw_signal_id, r.raw_signal_id, r.document_id, r.source_kind, 'MFDS', r.firm_name, r.published_date,
         '사유 ' || r.raw_signal_id, '', 'KO', 'ok', 'accepted'
    from public.raw_signals r where r.raw_signal_id <> 'c7';
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version)
  select r.raw_signal_id, r.source_kind, r.firm_name,
         case r.raw_signal_id when 'k1' then '{clinical}' when 'k2' then '{narcotic}' when 'k3' then '{narcotic}' else '{items}' end::text[],
         '{}', repeat('b', 64), 't'
    from public.raw_signals r;
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name) values
  ('c1', 1, '400000011', 'code', 'holder', '남의정', '남의제약(주)'),
  ('c2', 1, '400000011', 'name', 'holder', '남의정', '남의제약(주)'),
  ('c3', 1, '400000021', 'code', 'holder', '셋째정', '셋째제약(주)'),
  ('c4', 1, '400000011', 'code', 'holder', '남의정', '남의제약(주)'),
  ('c5', 1, '400000012', 'code', 'holder', '남의주', '남의제약(주)'),
  ('c6', 1, '400000013', 'code', 'holder', '남의점안액', '남의제약(주)'),
  ('c7', 1, '400000014', 'code', 'holder', '남의서방정', '남의제약(주)'),
  ('c8', 1, '400000001', 'code', 'holder', '가상정', '가상제약(주)'),
  ('c9', 1, '400000011', 'code', 'holder', '남의정', '남의제약(주)');

create schema t;
create table t.snap (label text primary key, member jsonb, meta jsonb);
create function t.take(p_label text) returns void language sql as $$
  insert into t.snap
  select p_label, public.member_signal_list_for('00000000-0000-0000-0000-000000000001'),
         (select jsonb_object_agg(p.proname, jsonb_build_array(pg_get_function_arguments(p.oid), pg_get_function_result(p.oid),
                                                               p.proacl::text, p.prosecdef, p.provolatile::text, p.proconfig::text))
            from pg_proc p where p.pronamespace = 'public'::regnamespace and p.proname = 'member_signal_list_for')
$$;
create function t.items(p_label text) returns setof jsonb language sql as $$
  select i from t.snap s, jsonb_array_elements(s.member -> 'items') i where s.label = p_label $$;
create function t.ids(p_label text) returns text language sql as $$
  select string_agg(i ->> 'id', ',' order by i ->> 'id') from t.items(p_label) i $$;

select t.take('before');
\ir ../../web/migrations/235_member_signal_other_firm_cases.sql
select t.take('after');
\ir ../../web/migrations/rollback/235_member_signal_other_firm_cases_down.sql
select t.take('down');
\ir ../../web/migrations/235_member_signal_other_firm_cases.sql
select t.take('again');

do $$
declare c jsonb; k jsonb;
begin
  -- 고치기 전: 사례도, 임상·마약류 처분도 없다(이 시험이 바뀐 곳을 재현하는지)
  assert t.ids('before') = 'mfds-raw:c8', 'before: ' || coalesce(t.ids('before'), 'null');
  -- 고친 뒤: 자기 회수 + 임상·마약류(자기 것만) + 사례 한 줄(정 {M1})
  assert t.ids('after') = 'mfds-case:tab:M1,mfds-raw:c8,mfds-raw:k1,mfds-raw:k2', 'after: ' || coalesce(t.ids('after'), 'null');
  select i into c from t.items('after') i where i ->> 'id' = 'mfds-case:tab:M1';
  assert c ->> 'kind_code' = 'case' and (c -> 'ref')::boolean and c ->> 'kind' = '다른 회사 회수', 'case kind';
  assert c -> 'match' = '{"case_seqs": ["400000001"]}'::jsonb, 'case products: ' || (c -> 'match')::text;
  assert (c ->> 'case_count')::int = 3 and (c ->> 'case_firms')::int = 2, 'counts: ' || c::text;
  assert c ->> 'title' = '남의정 회수 1' and c ->> 'summary' = '사유 c1' and c ->> 'url' = 'https://example.test/c1', 'latest recall';
  assert c ->> 'published' = pg_temp.d(10), 'published';
  assert (select string_agg(d ->> 'url', ',' order by n) from jsonb_array_elements(c -> 'cases') with ordinality x(d, n))
         = 'https://example.test/c1,https://example.test/c2,https://example.test/c3', 'sources newest first';
  assert c::text !~ '남의제약|셋째제약', 'other firm names in the case line';
  select i into k from t.items('after') i where i ->> 'id' = 'mfds-raw:k1';
  assert k -> 'reach' = '["clinical"]'::jsonb and k -> 'match' = '{}'::jsonb, 'clinical: ' || k::text;
  select i into k from t.items('after') i where i ->> 'id' = 'mfds-raw:k2';
  assert k -> 'reach' = '["narcotic"]'::jsonb, 'narcotic';
  -- 회수 수집 확인 시각이 사례 갈래도 덮는다
  assert exists (select 1 from t.snap s, jsonb_array_elements(s.member -> 'sources') x
                  where s.label = 'after' and x -> 'kinds' = '["own", "cases"]'::jsonb), 'cases kind';
  -- 자기 회수 줄은 그대로, 권한·받는 값·돌려주는 형도 그대로
  assert (select i from t.items('after') i where i ->> 'id' = 'mfds-raw:c8') = (select i from t.items('before') i where i ->> 'id' = 'mfds-raw:c8'), 'own row changed';
  assert (select meta from t.snap where label = 'after') = (select meta from t.snap where label = 'before'), 'signature or grants';
  -- 미리 보기(등록 전)도 같은 사례
  assert (select count(*) from jsonb_array_elements(public.member_signal_list_for(null, '가상제약') -> 'items') i
           where i ->> 'kind_code' = 'case') = 1, 'preview';
  -- 되돌리면 앞과 같고, 다시 올려도 같다
  assert (select (member, meta) from t.snap where label = 'down') = (select (member, meta) from t.snap where label = 'before'), 'rollback';
  assert (select (member, meta) from t.snap where label = 'again') = (select (member, meta) from t.snap where label = 'after'), 'reapply';
end $$;
-- 되돌리기는 제형 함수를 지운다(위 'again' 에서 다시 만들었으므로 여기서 한 번 더 내려 본다)
\ir ../../web/migrations/rollback/235_member_signal_other_firm_cases_down.sql
do $$ begin assert not exists (select 1 from pg_proc where proname = 'mfds_item_form'), 'form function left'; end $$;
select 'member_signal_cases ok';
