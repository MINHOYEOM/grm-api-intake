\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 238(위탁 제조소 처분·적합판정서 만료 예정·재심사 종료)을 운영에 올릴 순서 그대로 221~237 위에 얹는다.
-- 업체·제품·처분은 지어낸 것이다. 확인: 잇는 규칙 · 줄 묶기 · 만료와 종료 · 알림 메일 입력 · 권한 · 되돌리기.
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
create table auth.users (id uuid primary key, email_confirmed_at timestamptz);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
create table public.raw_signals (
  raw_signal_id text primary key, document_id text, source text, source_kind text, published_date text, title text,
  firm_name text, official_url text, raw_json text, row_json text, ingested_at timestamptz not null default now());
create table public.findings (
  finding_id text primary key, raw_signal_id text, document_id text, document_type text, source text,
  firm_name text, firm_key text, published_date text, inspection_date text,
  finding_text text, finding_text_ko text not null default '', finding_language text, scope_status text, review_status text);
create table public.firm_alias (alias_key text primary key, canonical_key text not null);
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
\ir ../../web/migrations/225_member_alert.sql
\ir ../../web/migrations/233_mfds_ko_original_text.sql
\ir ../../web/migrations/235_member_alert_mail_items.sql
\ir ../../web/migrations/236_member_signal_other_firm_cases.sql
\ir ../../web/migrations/237_member_signal_auto.sql

create schema t;
create function t.ok(p boolean, p_what text) returns void language plpgsql as $$
begin if p is not true then raise exception '실패: %', p_what; end if; end $$;
create function t.refuses(p_sql text, p_what text) returns void language plpgsql as $$
begin
  begin execute p_sql; exception when others then
    if sqlerrm like '%' || p_what || '%' then return; end if;
    raise exception '다른 까닭으로 멈춤: % (기대 %)', sqlerrm, p_what;
  end;
  raise exception '막지 않았다: %', p_what;
end $$;
create function t.day(p_after integer) returns text language sql stable as $$
  select ((now() at time zone 'Asia/Seoul')::date + p_after)::text $$;
create function t.items(p_firm text default '가상제약') returns jsonb language sql as $$
  select public.member_signal_list_for(null, p_firm) -> 'items' $$;
create function t.item(p_id text, p_firm text default '가상제약') returns jsonb language sql as $$
  select i from jsonb_array_elements(t.items(p_firm)) i where i ->> 'id' = p_id $$;

-- 품목: 번호 | 이름 | 업체 | 위탁제조업체 | 허가일(며칠 전) | 재심사 기간 | 성상
create temp table p (seq text, name text, firm text, maker text, ago integer, reexam text, chart text, status text default '정상');
insert into p values
  ('300000001', '가상정', '가상제약(주)', '예시제조(주)', 900, null, null),
  ('300000002', '가상큰정(수출명:VS)', '가상제약(주)', '[수출용]예시제조(주)(수출1), [내수용]다른제조(주)', 900, null, null),
  ('300000003', '가상서방정', '가상제약(주)', '예시제조(주)', 900, null, null),
  ('300000004', '가상CR정', '가상제약(주)', '예시제조(주)', 900, null, null),
  ('300000005', '가상엑스', '가상제약(주)', '예시제조(주)', 900, null, null),
  ('300000006', '가상캡슐', '가상제약(주)', '예시제조(주)', 900, null, null),
  ('300000007', '새가상정', '가상제약(주)', '예시제조(주)', -100, null, null),            -- 처분이 끝난 뒤 허가
  ('300000008', '가상둘정', '가상제약(주)', '두번제조(주)', 900, null, null),
  ('300000009', '가상셋캡슐', '가상제약(주)', '두번제조(주)', 900, null, null),
  ('300000010', '가상코팅정', '가상제약(주)', '코팅제조(주)', 900, null, '흰색의 장용성필름코팅정'),
  ('300000011', '가상당의정', '가상제약(주)', '코팅제조(주)', 900, null, '장용피를 한 흰색의 당의정'),
  ('300000012', '이름비슷정', '가상제약(주)', '예시제조바이오(주)', 900, null, null),      -- 이름이 앞부분만 같은 제조소
  ('300000013', '가상취하정', '가상제약(주)', '예시제조(주)', 900, null, null),
  ('300000014', '재심사하나정', '가상제약(주)', null, 900, '2021-01-05~' || t.day(40) || ',2022-02-01~' || t.day(50), null),
  ('300000015', '재심사둘정', '가상제약(주)', null, 900, '2021-01-05~' || t.day(50), null),
  ('300000016', '재심사새정', '가상제약(주)', null, 900, '2025-03-05~' || t.day(50), null),
  ('300000017', '재심사먼정', '가상제약(주)', null, 900, '2021-01-05~' || t.day(400), null),
  ('300000018', '재심사지난정', '가상제약(주)', null, 900, '2015-01-05~' || t.day(-3), null),
  ('300000020', '예시정', '예시제조(주)', '예시제조(주)', 900, null, null),
  ('300000021', '남의정', '남의제약(주)', '남의제조(주)', 900, null, null);
update p set status = '취하' where seq = '300000013';
do $$ begin
  if (public.mfds_permit_upsert((select jsonb_agg(jsonb_strip_nulls(jsonb_build_object('item_seq', seq, 'item_name', name, 'entp_name', firm,
        'entp_key', public.mfds_entp_key(firm), 'entp_no', '11', 'cancel_name', status, 'cnsgn_manuf', maker, 'chart', chart,
        'item_permit_date', t.day(-ago), 'reexam_date', reexam, 'content_sha', repeat('a', 64)))) from p), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;

-- 처분 원문: 번호 | 며칠 전 공개 | 업체 | 범위 | 공개된 글이 있는가
create temp table d (id text, ago integer, firm text, scopes text[], open boolean default true);
insert into d (id, ago, firm, scopes) values
  ('r-form', 5, '예시제조(주)', '{dosage_form}'), ('r-old', 400, '예시제조(주)', '{firm}'), ('r-closed', 5, '예시제조(주)', '{firm}'),
  ('r-two-a', 30, '두번제조(주)', '{gmp_cert}'), ('r-two-b', 9, '두번제조(주)', '{firm}'),
  ('r-coat', 6, '코팅제조(주)', '{dosage_form}'), ('r-unread', 4, '남의제조(주)', '{dosage_form}'), ('r-nobody', 4, '아무도(주)', '{dosage_form}');
update d set open = false where id = 'r-closed';
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json, ingested_at)
  select id, 'MFDS', 'admin-action', t.day(-ago), '[행정처분] ' || id || ' — ' || firm, firm, 'https://example.test/' || id, '{}', now() - make_interval(days => ago) from d;
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status, source, document_type, firm_name)
  select 'f-' || id, id, '원문', case when open then '사유' else '' end, case when open then 'KO' else 'EN' end, 'ok', 'accepted', 'MFDS', 'admin-action', firm from d;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version)
  select id, 'admin-action', firm, scopes, '{}', repeat('1', 64), 't' from d;
-- 처분 사유에 이름이 나온 위탁사 제품: r-form 은 묶음 안의 제품, r-coat 은 묶음에 없는 제품
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name) values
  ('r-form', 1, '300000001', 'name', 'consignor', '가상정', '가상제약(주)'),
  ('r-coat', 1, '300000011', 'name', 'consignor', '가상당의정', '가상제약(주)');

create table t.snap (label text primary key, list jsonb, form text);
insert into t.snap select '237', public.member_signal_list_for(null, '가상제약'), public.mfds_item_form('가상CR정');
select t.ok((select form = 'tab' from t.snap), '236 은 CR정을 정제로 읽었다');
\ir ../../web/migrations/238_member_signal_consign_cert_reexam.sql

select t.ok(public.mfds_item_form('가상CR정') = 'sr-tab' and public.mfds_item_form('가상엑스엘정10밀리그램') = 'sr-tab' and public.mfds_item_form('가상에스알캡슐') = 'sr-cap'
        and public.mfds_item_form('가상정') = 'tab' and public.mfds_item_form('브이알정10밀리그램') = 'tab', '이름에 적힌 서방 표기');
select t.ok(public.mfds_consign_keys('[수출용]예시제조(주)(수출1), 다른제조 주식회사-수출용2,(주)셋째제조') = array['다른제조', '셋째제조', '예시제조'], '꼬리표를 떼고 이름 전체로');
select t.ok(public.mfds_consign_keys(null) = '{}', '빈 칸');

-- 표가 비어 있을 때는 세 갈래 말고 그대로
select t.ok((select jsonb_agg(i order by i ->> 'id') from jsonb_array_elements(t.items()) i where i ->> 'kind_code' <> 'reexam')
          = (select jsonb_agg(i order by i ->> 'id') from t.snap s, jsonb_array_elements(s.list -> 'items') i), '처분 표가 비면 앞의 줄은 그대로');

-- 넣기: 읽은 것이 없으면 멈추고, 덜 읽었어도 멈춘다. 같은 것은 고쳐 쓰지 않는다
select t.refuses($q$select public.mfds_signal_stop_replace('[]', 0)$q$, '읽은 처분이 없다');
select t.refuses($q$select public.mfds_signal_stop_replace('[]', 3)$q$, '덜 읽었다');
create function t.stops() returns jsonb language sql stable as $$ select jsonb_build_array(
  jsonb_build_object('raw_signal_id', 'r-form', 'ordinal', 1, 'firm_name', '예시제조(주)', 'label', '정제 제조업무정지', 'label_en', 'Manufacturing suspended (tablets)',
                     'stop_from', t.day(-1), 'stop_to', t.day(29), 'forms', '["tab"]'::jsonb, 'near', '["sr-tab"]'::jsonb),
  jsonb_build_object('raw_signal_id', 'r-old', 'ordinal', 1, 'firm_name', '예시제조(주)', 'label', '전 제조업무정지', 'label_en', 'All manufacturing suspended', 'stop_from', t.day(-390), 'stop_to', t.day(-300)),
  jsonb_build_object('raw_signal_id', 'r-closed', 'ordinal', 1, 'firm_name', '예시제조(주)', 'label', '전 제조업무정지', 'label_en', 'All manufacturing suspended', 'stop_from', t.day(-1), 'stop_to', t.day(29)),
  jsonb_build_object('raw_signal_id', 'r-two-a', 'ordinal', 1, 'firm_name', '두번제조(주)', 'label', 'GMP 적합판정(내용고형제) 취소', 'label_en', 'GMP certificate revoked (oral solids)', 'stop_from', t.day(-20), 'forms', '["tab","cap"]'::jsonb, 'near', '[]'::jsonb),
  jsonb_build_object('raw_signal_id', 'r-two-b', 'ordinal', 1, 'firm_name', '두번제조(주)', 'label', '전 제조업무정지', 'label_en', 'All manufacturing suspended', 'stop_from', t.day(-2), 'stop_to', t.day(80)),
  jsonb_build_object('raw_signal_id', 'r-coat', 'ordinal', 1, 'firm_name', '코팅제조(주)', 'label', '장용성필름코팅정 제조업무정지', 'label_en', 'Manufacturing suspended', 'stop_from', t.day(-1), 'stop_to', t.day(13), 'forms', '["ec-tab"]'::jsonb, 'near', '[]'::jsonb),
  jsonb_build_object('raw_signal_id', 'r-unread', 'ordinal', 1, 'firm_name', '남의제조(주)', 'label', '모름 제조업무정지', 'label_en', 'Manufacturing suspended', 'unread', '모르는 제형 이름: 모름'),
  jsonb_build_object('raw_signal_id', 'r-nobody', 'ordinal', 1, 'firm_name', '아무도(주)', 'label', '모름 제조업무정지', 'label_en', 'Manufacturing suspended', 'unread', '모르는 제형 이름: 모름')) $$;
select t.ok(public.mfds_signal_stop_replace(t.stops(), 8) = '{"rows":8,"written":8,"removed":0}', '넣음');
select t.ok(public.mfds_signal_stop_replace(t.stops(), 8) = '{"rows":8,"written":0,"removed":0}', '같으면 쓰지 않는다');

-- 정제 정지: 같은 이름의 제조소·정제·정상 제품만. 서방정·CR정·못 읽은 것·캡슐·뒤에 허가된 것·취하는 없다. 1년 지난 것과 공개 전 글도 없다
select t.ok(t.item('mfds-consign:r-form') @> '{"kind_code":"action","consign":true,"title":"위탁 제조소 예시제조(주) 정제 제조업무정지","ref":false}', '제목');
select t.ok(t.item('mfds-consign:r-form') #> '{match,seqs}' = '["300000001","300000002"]' and t.item('mfds-consign:r-form') -> 'several' = '["300000002"]', '제품과 제조소가 여럿인 제품');
select t.ok(t.item('mfds-consign:r-form') -> 'lines' = jsonb_build_array(jsonb_build_object('text', t.day(-1) || ' ~ ' || t.day(29), 'text_en', t.day(-1) || ' ~ ' || t.day(29))), '기간');
select t.ok(t.item('mfds-consign:r-form') #>> '{refs,0,url}' = 'https://example.test/r-form' and t.item('mfds-consign:r-form') ->> 'published' = t.day(-5), '원문');
select t.ok(t.item('mfds-consign:r-old') is null and t.item('mfds-consign:r-closed') is null, '12개월이 지난 것과 공개된 글이 없는 것');
-- 같은 제품에 두 처분: 제조소 한 줄, 번호는 최근 처분
select t.ok(t.item('mfds-consign:r-two-a') is null and jsonb_array_length(t.item('mfds-consign:r-two-b') -> 'lines') = 2
        and jsonb_array_length(t.item('mfds-consign:r-two-b') -> 'refs') = 2
        and t.item('mfds-consign:r-two-b') #> '{match,seqs}' = '["300000008","300000009"]'
        and t.item('mfds-consign:r-two-b') ->> 'title' = '위탁 제조소 두번제조(주) GMP 적합판정(내용고형제) 취소, 전 제조업무정지', '제조소로 묶는다');
select t.ok(t.item('mfds-consign:r-coat') #> '{match,seqs}' = '["300000010"]', '필름코팅정 처분에 당의정을 잇지 않는다');
-- 사유에 이름이 나온 제품이 묶음에 모두 있으면 한 줄, 묶음에 없는 제품이 있으면 앞의 줄을 남긴다
select t.ok(t.item('mfds-raw:r-form') is null and t.item('mfds-raw:r-coat') #> '{match,seqs}' = '["300000011"]', '같은 처분 두 줄 방지');
-- 처분받은 회사 자신에게는 위탁 줄이 아니라 앞의 회사 단위 줄
select t.ok(t.item('mfds-consign:r-form', '예시제조') is null and t.item('mfds-raw:r-form', '예시제조') is not null, '제조소 자신');
select t.ok(not exists (select 1 from jsonb_array_elements(t.items('남의제약')) i where i ->> 'kind_code' = 'action'), '범위를 못 읽은 처분은 회원에게 없다');
select t.ok(public.mfds_consign_report() - 'unread' = '{"dispositions":4,"products":5,"firms":1,"held":{"near":3,"late":1,"noform":1}}', '실행 기록 ' || (public.mfds_consign_report() - 'unread')::text);
select t.ok(jsonb_path_query_array(public.mfds_consign_report(), '$.unread[*].id') = '["r-unread"]', '맡긴 제품이 있는 제조소의 것만 이슈로');

-- 적합판정서: 끝까지 받은 마지막 목록에 있는 것만
create function t.cert(p_n integer, p_firm text, p_addr text, p_until text, p_seen text, p_kind text default '완제의약품', p_group text default '내용고형제') returns void language sql as $$
  insert into public.mfds_gmp_cert (cert_id, firm_name, factory_addr, product_kind, dosage_group, valid_until_raw, valid_until, raw, first_seen_on, last_seen_on, lineage_id)
  values ('gmpcert-' || lpad(p_n::text, 40, '0'), p_firm, p_addr, p_kind, p_group, p_until, p_until::date, '{}', p_seen::date, p_seen::date, 'gmpcert-' || lpad(p_n::text, 40, '0')) $$;
insert into public.mfds_gmp_cert_snapshot (snapshot_on, total_count, fetched, distinct_rows, complete) values
  (t.day(-40)::date, 9, 9, 9, true), (t.day(-1)::date, 9, 9, 9, true), (t.day(0)::date, 9, 4, 4, false);
select t.cert(1, '가상제약(주)', '가상시 하나로 1', t.day(20), t.day(-1)), t.cert(2, '가상제약(주)', '가상시 하나로 1', t.day(20), t.day(-1), p_group => '주사제'),
       t.cert(3, '주식회사 가상제약', '가상시 둘로 2', t.day(20), t.day(-1)), t.cert(4, '가상제약(주)', '가상시 하나로 1', t.day(20), t.day(-1), '원료의약품'),
       t.cert(5, '가상제약(주)', '가상시 셋로 3', t.day(20), t.day(-40)),        -- 목록에서 사라졌다
       t.cert(6, '가상제약(주)', '가상시 넷로 4', t.day(-2), t.day(-1)), t.cert(7, '가상제약(주)', '가상시 다섯로 5', t.day(500), t.day(-1)),
       t.cert(8, '가상제약(주)', '가상시 여섯로 6', t.day(20), t.day(-1)), t.cert(9, '가상제약(주)', '가상시 여섯로 6', t.day(700), t.day(-1)),   -- 갱신됐다
       t.cert(11, '가상제약(주)', '가상시 하나로 1', t.day(900), t.day(-1), p_group => '연고제'),   -- 제형군이 다르면 갱신이 아니다
       t.cert(10, '가상제약바이오(주)', '가상시 일곱로 7', t.day(20), t.day(-1));
select t.ok((select jsonb_agg(i ->> 'site' order by i ->> 'title', i ->> 'site') from jsonb_array_elements(t.items()) i where i ->> 'kind_code' = 'cert')
          = '["가상제약(주), 가상시 하나로 1","주식회사 가상제약, 가상시 둘로 2","가상제약(주), 가상시 하나로 1"]', '만료 예정인 것만, 제조소·종류·만료일이 같으면 한 줄');
select t.ok(t.item('mfds-cert:gmpcert-' || lpad('1', 40, '0')) @> jsonb_build_object('title', '완제의약품 GMP 적합판정서 만료 예정', 'match', '{}'::jsonb,
          'stages', jsonb_build_array(jsonb_build_object('due', t.day(20), 'label', '만료 예정일'))), '만료 예정일과 종류');
create function t.src() returns jsonb language sql as $$
  select i from jsonb_array_elements(public.member_signal_list_for(null, '가상제약') -> 'sources') i where i ->> 'name' = '식약처 GMP 적합판정서' $$;
-- 이번 달 것을 끝까지 받지 못했으면 밀림. 매달 2일에 받고 하루 여유를 둔다
update public.mfds_gmp_cert_snapshot set snapshot_on = (date_trunc('month', t.day(0)::date - 2) + interval '1 day')::date - 40 where snapshot_on = t.day(-40)::date;
delete from public.mfds_gmp_cert_snapshot where snapshot_on = t.day(-1)::date;
select t.ok(t.src() -> 'late' = 'true' and t.src() -> 'ok_at' <> 'null' and t.src() -> 'kinds' = '["term"]', '덜 받은 날만 있으면 확인 밀림');
insert into public.mfds_gmp_cert_snapshot (snapshot_on, total_count, fetched, distinct_rows, complete)
  values ((date_trunc('month', t.day(0)::date - 2) + interval '1 day')::date, 9, 9, 9, true) on conflict (snapshot_on) do update set complete = true;
select t.ok(t.src() -> 'late' = 'false', '이번 달 것을 끝까지 받았다');
update public.mfds_gmp_cert set last_seen_on = (date_trunc('month', t.day(0)::date - 2) + interval '1 day')::date where cert_id <> 'gmpcert-' || lpad('5', 40, '0');

-- 재심사 종료: 적힌 종료일 가운데 가장 늦은 것, 같은 날짜는 한 줄. '종료 뒤 3개월'은 종전 법이 남는 품목에만
select t.ok((select count(*) from jsonb_array_elements(t.items()) i where i ->> 'kind_code' = 'reexam') = 2, '지난 것과 12개월 밖은 없다');
select t.ok(t.item('mfds-reexam:' || t.day(50) || ':law') #> '{match,seqs}' = '["300000014","300000015"]'
        and t.item('mfds-reexam:' || t.day(50) || ':law') #>> '{stages,1,due_text}' = '종료 뒤 3개월 안(종전 약사법 제32조)'
        and t.item('mfds-reexam:' || t.day(50) || ':law') #> '{stages,1,due}' = 'null'
        and t.item('mfds-reexam:' || t.day(50) || ':law') #>> '{refs,0,url}' like 'https://www.law.go.kr/%', '종전 약사법 대상');
select t.ok(t.item('mfds-reexam:' || t.day(50)) #> '{match,seqs}' = '["300000016"]' and jsonb_array_length(t.item('mfds-reexam:' || t.day(50)) -> 'stages') = 1
        and not (t.item('mfds-reexam:' || t.day(50)) ? 'refs'), '2025-02-21 뒤에 시작한 것에는 적지 않는다');

-- 알림 메일 입력(235): 위탁 줄은 새 소식(들어온 때로), 만료·재심사는 새 소식이 아니고 기한만 싣는다
insert into auth.users values ('00000000-0000-0000-0000-0000000000a1', now());
insert into public.member_item (user_id, kind, item_key, label, created_at) values ('00000000-0000-0000-0000-0000000000a1', 'company', '가상제약|11', '가상제약(주)', now() - interval '7 days');
insert into public.member_alert_pref (user_id, enabled, lang, enabled_at) values ('00000000-0000-0000-0000-0000000000a1', true, 'ko', now() - interval '7 days');
create temp table mail as select * from public.member_alert_inputs();
select t.ok((select count(*) from mail) = 1, '회원 한 사람');
create function t.m(p_id text) returns jsonb language sql as $$ select s from mail, jsonb_array_elements(mail.signals) s where s ->> 'id' = p_id $$;
select t.ok(t.m('mfds-consign:r-form') @> '{"kind_code":"action","title":"위탁 제조소 예시제조(주) 정제 제조업무정지","products":{"n":2}}'
        and not (select seen ? 'mfds-consign:r-form' from mail), '등록 뒤 들어온 위탁 처분은 새 소식');
select t.ok((select seen ? 'mfds-consign:r-two-b' from mail), '등록 전에 들어온 것은 새 소식이 아니다');
select t.ok((select bool_and(seen ? (s ->> 'id')) from mail, jsonb_array_elements(signals) s where s ->> 'kind_code' in ('cert', 'reexam')), '만료·재심사는 새 소식이 아니다');
select t.ok(t.m('mfds-cert:gmpcert-' || lpad('1', 40, '0')) #>> '{stages,0,due}' = t.day(20) and not (t.m('mfds-cert:gmpcert-' || lpad('1', 40, '0')) ? 'products'), '만료일이 메일까지 간다');
select t.ok(t.m('mfds-reexam:' || t.day(50) || ':law') #>> '{stages,0,due}' = t.day(50) and (t.m('mfds-reexam:' || t.day(50) || ':law') #> '{products,n}') = '2', '재심사 종료일이 메일까지 간다');
-- 발송 작업의 규칙으로도 본다: 같은 DB 의 이 표를 .github/workflows/grm-member-signal-sql-check.yml 이 member_alert_service.member_todos 에 넣는다
create table t.mail as select to_jsonb(mail) as j from mail;

-- 권한: 새 표와 함수는 회원·방문자가 부르지 못한다
select t.ok(not has_table_privilege('anon', 'public.mfds_signal_stop', 'select') and not has_table_privilege('authenticated', 'public.mfds_signal_stop', 'select'), '표');
select t.ok(not bool_or(has_function_privilege(r, f, 'execute')), '함수') from unnest(array['anon', 'authenticated']) r,
  unnest(array['public.mfds_signal_stop_replace(jsonb, integer)', 'public.mfds_consign_report()', 'public.member_consign_links(text[])', 'public.member_signal_consign(text[])',
               'public.member_signal_certs(text[])', 'public.member_signal_reexams(text[])', 'public.mfds_consign_keys(text)', 'public.mfds_item_form(text, text, text, text)',
               'public.member_signal_list_for(uuid, text)']) f;
select t.ok(has_function_privilege('service_role', 'public.mfds_signal_stop_replace(jsonb, integer)', 'execute') and has_function_privilege('service_role', 'public.mfds_consign_report()', 'execute'), '작업은 부른다');

insert into t.snap select '238', public.member_signal_list_for(null, '가상제약'), null;
\ir ../../web/migrations/rollback/238_member_signal_consign_cert_reexam_down.sql
select t.ok((select s.list = public.member_signal_list_for(null, '가상제약') and s.form = public.mfds_item_form('가상CR정') from t.snap s where label = '237'), '되돌리면 처음과 같다');
select t.ok(to_regclass('public.mfds_signal_stop') is null and to_regprocedure('public.mfds_consign_report()') is null, '남는 것이 없다');
\ir ../../web/migrations/238_member_signal_consign_cert_reexam.sql
select public.mfds_signal_stop_replace(t.stops(), 8);
select t.ok((select s.list -> 'items' = t.items() from t.snap s where label = '238'), '다시 올려도 같다');
\echo '238 확인 끝'
