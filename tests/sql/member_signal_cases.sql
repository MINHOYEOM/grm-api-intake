\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 236(다른 회사 사례 + 마약류·임상시험 회사 단위)를 233 위에 얹고 앞뒤를 견준다. 값은 모두 지어낸 것이다.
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
\ir ../../web/migrations/236_member_signal_other_firm_cases.sql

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
  assert public.mfds_item_form('가상시럽') = 'syrup' and public.mfds_item_form('가상건조시럽') = 'drysyr', 'syrups';
  assert public.mfds_item_form('가상구강붕해정') = 'odt' and public.mfds_item_form('가상츄어블정') = 'chew', 'odt chew';
  assert public.mfds_item_form('가상정밀') is null, 'word inside a name';
  assert public.mfds_item_form('가상혈장') is null and public.mfds_item_form(null) is null, 'unknown';
end $$;

-- 운영 12-30 전수 점검에서 틀렸던 이름 그대로(이름, 성상, ATC, 주성분 → 제형). 못 읽음은 null.
create temp table form_case (nm text, chart text, atc text, main text, want text);
insert into form_case values
  -- 이름이 '질'로 끝나는 성분·상표 + 정 = 먹는 정제. 질에 쓰는 것은 성상·ATC 로 가르고 다시 제형으로 나눈다
  ('아리페질정10밀리그램(도네페질염산염수화물)', '노란색의 원형 필름코팅정', 'N06DA02', '[M1]도네페질염산염수화물', 'tab'),
  ('세프프로질정250밀리그램(세프프로질수화물)', '연주황색의 장방형 필름코팅정', 'J01DC10', '[M1]세프프로질수화물', 'tab'),
  ('프로비질정200밀리그램(모다피닐)', '백색 또는 거의 백색의 장방형 정제', 'N06BA07', '[M1]모다피닐', 'tab'),
  ('마스질정(클레마스틴푸마르산염)', '연한 노란색의 정제', 'R06AA04', '[M1]클레마스틴푸마르산염', 'tab'),
  ('가상질정(클로트리마졸)', '백색 또는 엷은 황색의 장방형 질정', 'G01AF02', '[M1]클로트리마졸', 'vag-tab'),
  ('가상질연질캡슐(니스타틴)', '연질캡슐형 질좌제', '', '[M1]니스타틴', 'vag-cap'),
  ('가상질좌제200밀리그램(프로게스테론)', '포탄형 질좌제', 'G03DA04', '[M1]프로게스테론', 'vag-supp'),
  ('가상질세정액(포비돈요오드)', '', '', '[M1]포비돈요오드', 'vag-sol'),
  ('가상질크림(에스트리올)', '흰색의 크림제', 'G03CA04', '[M1]에스트리올', 'vag-cream'),
  ('가상질정(미분화프로게스테론)', '흰색 내지 회백색의 장방형 정제', 'G03DA04', '[M1]미분화프로게스테론', null),
  ('반질크림(우레아)', '전질균등한 흰색의 크림제', 'D02AE01', '[M1]우레아', 'cream'),
  ('맨질크림(우레아)', '흰색의 크림제', 'D02AE01', '[M1]우레아', 'cream'),
  -- 안연고는 피부 연고·점안과 다르다
  ('가상안연고(오플록사신)', '', '', '[M1]오플록사신', 'eye-oint'),
  ('가상점안겔(카보머)', '', '', '[M1]카보머', 'eye-gel'),
  ('아이엔젤톡톡점안액(트레할로스수화물)(1회용)', '', '', '[M1]트레할로스수화물', 'eye'),
  -- 크림·연고·겔·로션은 서로 다른 제형, 입 안에 쓰는 것은 따로
  ('가상크림', '', '', '', 'cream'), ('가상연고', '', '', '', 'oint'), ('가상겔', '', '', '', 'gel'), ('가상로션', '', '', '', 'lotion'),
  ('가상치과용연고(미노사이클린염산염)', '', '', '', 'oral-semi'),
  ('가상경구용겔(콘드로이틴설페이트나트륨)', '', '', '', 'oral-semi'),
  ('더브루겔액(시메티콘)', '', '', '', null),
  ('가스트로겔현탁액(수출용)', '', '', '', 'susp'),
  ('가상겔패치', '', '', '', 'patch'), ('가상겔카타플라스마', '', '', '', 'cata'), ('가상플라스타', '', '', '', 'plaster'),
  ('가상스프레이(리도카인)', '', '', '', 'spray'), ('가상인후스프레이(포비돈요오드)', '', '', '', 'oral-spray'),
  ('가상에어로솔', '', '', '', 'aerosol'),
  -- 시럽·현탁·건조시럽·현탁용 분말, 산·과립·세립
  ('가상현탁액', '', '', '', 'susp'), ('가상현탁용분말6mg/mL', '', '', '', 'susp-pow'), ('가상현탁정125밀리그람', '', '', '', 'disp-tab'),
  ('가상과립', '', '', '', 'gran'), ('가상세립4밀리그램', '', '', '', 'fgran'), ('가상산', '', '', '', 'pow'),
  -- 코·흡입: 괄호 속 성분(아젤라스틴의 '젤')·상표 속 '나잘'을 제형으로 읽지 않는다
  ('나자플렉스나잘스프레이(모메타손푸로에이트(미분화), 아젤라스틴염산염)', '', 'R01AD59', '', 'nasal-spray'),
  ('가상나잘연고(무피로신칼슘수화물)', '', '', '', 'nasal-semi'),
  ('가상점비액', '', '', '', 'nasal-sol'),
  ('유나잘탄정5/160밀리그램', '', 'C09DB01', '', 'tab'),
  ('나잘렌시럽(케토티펜푸마르산염)', '', 'R06AX17', '', 'syrup'),
  ('가상분무용현탁액(미분화부데소니드)', '', '', '', 'inhal-susp'),
  ('가상흡입용캡슐150마이크로그램', '', '', '', 'inhal-cap'),
  -- 그냥 '액'은 먹는 것·바르는 것이 섞여 못 읽음
  ('가상액', '', '', '', null), ('가상외용액', '', '', '', 'ext-sol'), ('가상내용액', '', '', '', 'oral-sol');
do $$ declare bad text; begin
  select string_agg(nm || '→' || coalesce(public.mfds_item_form(nm, chart, atc, main), 'null'), ', ') into bad
    from form_case where public.mfds_item_form(nm, chart, atc, main) is distinct from want;
  assert bad is null, 'forms of real names: ' || coalesce(bad, '');
end $$;

select t.take('after');
\ir ../../web/migrations/rollback/236_member_signal_other_firm_cases_down.sql
select t.take('down');
\ir ../../web/migrations/236_member_signal_other_firm_cases.sql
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
\ir ../../web/migrations/rollback/236_member_signal_other_firm_cases_down.sql
do $$ begin assert not exists (select 1 from pg_proc where proname = 'mfds_item_form'), 'form function left'; end $$;
select 'member_signal_cases ok';
