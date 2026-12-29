\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 221·222·223·224 위에 227 을 얹어, 등록 회사에 직접 해당하는 회수·처분만 나오는지 본다.
-- 업체·제품·시그널 번호는 지어낸 것이다. 준비는 tests/sql/member_signal_list.sql 과 같다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
create schema private;
grant usage on schema private to authenticated;
create schema auth;
grant usage on schema auth to anon, authenticated, service_role;
create table auth.users (id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
-- 수집 정본 raw_signals 는 이 시험에 필요한 칸만(운영 표의 칸 이름·형 그대로)
create table public.raw_signals (
  raw_signal_id text primary key, source text, source_kind text, published_date text, title text, firm_name text,
  official_url text, raw_json text, row_json text, ingested_at timestamptz not null default now());
-- 공개 지적사항 findings 도 227 이 읽는 칸만(운영 칸 이름·형 그대로)
create table public.findings (
  finding_id text primary key, raw_signal_id text, finding_text text, finding_text_ko text, finding_language text,
  scope_status text, review_status text, source text, document_type text, firm_name text, inspection_date text,
  document_id text);
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/223_mfds_signal_product.sql
\ir ../../web/migrations/224_member_signal_list.sql
\set payload `cat tests/sql/_member_signals_payload.json`
select (public.mfds_member_signal_load(:'payload'::jsonb))->>'targets_changed';
\ir ../../web/migrations/227_member_signal_own_recalls.sql

create function pg_temp.upsert_ok(r jsonb) returns jsonb language plpgsql as $$
begin
  if coalesce((r->>'n_failed')::int, -1) <> 0 then raise exception 'mfds_permit_upsert 실패 줄: %', r; end if;
  return r;
end $$;
select pg_temp.upsert_ok(public.mfds_permit_upsert(jsonb_build_array(
  jsonb_build_object('item_seq', '300000001', 'item_name', '가상정', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '정상', 'content_sha', repeat('a', 64)),
  jsonb_build_object('item_seq', '300000002', 'item_name', '가상주', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '정상', 'content_sha', repeat('b', 64)),
  jsonb_build_object('item_seq', '300000009', 'item_name', '남의정', 'entp_name', '남의제약(주)', 'entp_key', '남의제약',
                     'entp_no', '99', 'cancel_name', '정상', 'content_sha', repeat('c', 64)),
  -- 같은 업체 키에 허가번호 둘(이름만 같은 다른 회사일 수 있다)
  jsonb_build_object('item_seq', '300000061', 'item_name', '번호둘정', 'entp_name', '번호둘제약(주)', 'entp_key', '번호둘제약',
                     'entp_no', '21', 'cancel_name', '정상', 'content_sha', repeat('d', 64)),
  jsonb_build_object('item_seq', '300000062', 'item_name', '번호둘주', 'entp_name', '번호둘제약(주)', 'entp_key', '번호둘제약',
                     'entp_no', '22', 'cancel_name', '정상', 'content_sha', repeat('e', 64)),
  -- 허가번호 하나뿐인 키
  jsonb_build_object('item_seq', '300000071', 'item_name', '번호하나정', 'entp_name', '번호하나제약(주)', 'entp_key', '번호하나제약',
                     'entp_no', '31', 'cancel_name', '정상', 'content_sha', repeat('f', 64)),
  -- 유효 품목이 없는 회사(모두 취하)
  jsonb_build_object('item_seq', '300000081', 'item_name', '취하정', 'entp_name', '취하제약(주)', 'entp_key', '취하제약',
                     'entp_no', '41', 'cancel_name', '취하', 'content_sha', repeat('0', 64))
), false, '2026-12-28'));

insert into auth.users values ('00000000-0000-0000-0000-000000000001'), ('00000000-0000-0000-0000-000000000002'),
  ('00000000-0000-0000-0000-000000000003'), ('00000000-0000-0000-0000-000000000004'),
  ('00000000-0000-0000-0000-000000000005'), ('00000000-0000-0000-0000-000000000006');
insert into public.member_item (user_id, kind, item_key, label, mark) values
  ('00000000-0000-0000-0000-000000000001', 'company', '가상제약|11', '가상제약', null),
  ('00000000-0000-0000-0000-000000000002', 'company', '남의제약|99', '남의제약', null),
  ('00000000-0000-0000-0000-000000000003', 'company', '번호둘제약|-', '번호둘제약', null),
  ('00000000-0000-0000-0000-000000000004', 'company', '번호하나제약|-', '번호하나제약', null),
  ('00000000-0000-0000-0000-000000000005', 'company', '취하제약|41', '취하제약', null),
  -- 허가 자료에 없는 회사(찾기 후보로 등록)
  ('00000000-0000-0000-0000-000000000006', 'company', '다른제약|-', '다른제약', null);

insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json) values
  ('mfds-recall-1', 'MFDS', 'recall-quality', '2026-12-20', '가상정 회수', '가상제약(주)', 'https://example.test/r1', '{"PRDUCT":"비밀 사유"}'),
  ('mfds-recall-2', 'MFDS', 'recall-quality', '2026-12-21', '남의정 회수', '남의제약(주)', 'https://example.test/r2', '{}'),
  ('mfds-action-1', 'MFDS', 'admin-action', '2026-12-22', '가상제약 해당제형 제조업무정지', '가상제약(주)', 'https://example.test/a1', '{}'),
  ('mfds-action-2', 'MFDS', 'admin-action', '2026-12-23', '가상 후보 둘', '가상제약(주)', 'http://example.test/a2', '{}'),
  ('mfds-action-3', 'MFDS', 'admin-action', '2026-12-25', '가상제약 제조업무 전체 정지', '가상제약(주)', 'https://example.test/a3', '{}'),
  -- 겹친 글로 묶여 숨긴 회수(운영 16건과 같은 모양): 같은 제목·업체의 공개된 쪽(recall-1)만 남아야 한다
  ('mfds-recall-3', 'MFDS', 'recall-quality', '2026-12-20', '가상정 회수', '가상제약(주)', 'https://example.test/r3', '{}'),
  ('mfds-guide-1', 'MFDS', 'guidance-industry', '2026-12-24', '안내서', '', 'https://example.test/g1', '{}'),
  -- 허가 자료(222)에 없는 품목: 자기 회사 한약제제 회수(코드가 허가 표에 없음)·허가 제품과 못 찾은 제품이 함께 든 회수
  ('mfds-recall-4', 'MFDS', 'recall-quality', '2026-12-26', '가상환 회수', '가상제약(주)', 'https://example.test/r4', '{}'),
  ('mfds-recall-5', 'MFDS', 'recall-quality', '2026-12-27', '가상주·가상크림 회수', '가상제약(주)', 'https://example.test/r5', '{}'),
  -- 다른 회사의 허가 표 밖 품목, 업체명이 빈 줄, 업체 키가 비는 업체명: 누구에게도 나오면 안 된다
  ('mfds-recall-6', 'MFDS', 'recall-quality', '2026-12-26', '다른환 회수', '다른제약(주)', 'https://example.test/r6', '{}'),
  ('mfds-recall-7', 'MFDS', 'recall-quality', '2026-12-26', '이름없는 회수', '', 'https://example.test/r7', '{}'),
  -- 가상제약이 받은 처분인데 원천 품목코드가 남의제약 허가 품목(223 이 check 로 둔다)
  ('mfds-action-4', 'MFDS', 'admin-action', '2026-12-27', '가상제약 원료 업무정지', '가상제약(주)', 'https://example.test/a4', '{}'),
  ('mfds-recall-8', 'MFDS', 'recall-quality', '2026-12-26', '번호둘정 회수', '번호둘제약(주)', 'https://example.test/r8', '{}'),
  ('mfds-recall-9', 'MFDS', 'recall-quality', '2026-12-26', '번호하나정 회수', '번호하나제약(주)', 'https://example.test/r9', '{}'),
  ('mfds-action-5', 'MFDS', 'admin-action', '2026-12-26', '취하제약 업무정지', '취하제약(주)', 'https://example.test/a5', '{}'),
  -- 허가 회사와 이름이 비슷한 다른 업체 키(찾기에서 두 줄)
  ('mfds-recall-10', 'MFDS', 'recall-quality', '2026-12-25', '가상제약판매 회수', '가상제약판매(주)', 'https://example.test/r10', '{}'),
  -- 가상제약에 이어졌으나 공개된 글이 아직 없음(held)
  ('mfds-recall-11', 'MFDS', 'recall-quality', '2026-12-28', '가상정 회수 2', '가상제약(주)', 'https://example.test/r11', '{}');
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version) values
  ('mfds-recall-1', 'recall-quality', '가상제약(주)', '{items}', '{}', repeat('1', 64), 't'),
  ('mfds-recall-2', 'recall-quality', '남의제약(주)', '{items}', '{}', repeat('2', 64), 't'),
  ('mfds-action-1', 'admin-action', '가상제약(주)', '{dosage_form}', '{정제}', repeat('3', 64), 't'),
  ('mfds-action-2', 'admin-action', '가상제약(주)', '{items}', '{}', repeat('4', 64), 't'),
  ('mfds-action-3', 'admin-action', '가상제약(주)', '{firm}', '{}', repeat('5', 64), 't'),
  ('mfds-recall-3', 'recall-quality', '가상제약(주)', '{items}', '{}', repeat('6', 64), 't'),
  ('mfds-recall-4', 'recall-quality', '가상제약(주)', '{items}', '{}', repeat('7', 64), 't'),
  ('mfds-recall-5', 'recall-quality', '가상제약(주)', '{items}', '{}', repeat('8', 64), 't'),
  ('mfds-recall-6', 'recall-quality', '다른제약(주)', '{items}', '{}', repeat('9', 64), 't'),
  ('mfds-recall-7', 'recall-quality', '', '{items}', '{}', repeat('0', 64), 't'),
  ('mfds-action-4', 'admin-action', '가상제약(주)', '{narcotic}', '{}', repeat('1', 64), 't'),
  ('mfds-recall-8', 'recall-quality', '번호둘제약(주)', '{items}', '{}', repeat('2', 64), 't'),
  ('mfds-recall-9', 'recall-quality', '번호하나제약(주)', '{items}', '{}', repeat('3', 64), 't'),
  ('mfds-action-5', 'admin-action', '취하제약(주)', '{firm}', '{}', repeat('4', 64), 't'),
  ('mfds-recall-10', 'recall-quality', '가상제약판매(주)', '{items}', '{}', repeat('5', 64), 't'),
  ('mfds-recall-11', 'recall-quality', '가상제약(주)', '{items}', '{}', repeat('6', 64), 't');
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name) values
  ('mfds-recall-1', 1, '300000001', 'code', 'holder', '가상정', '가상제약(주)'),
  ('mfds-recall-2', 1, '300000009', 'code', 'holder', '남의정', '남의제약(주)'),
  ('mfds-action-2', 1, '300000001', 'check', 'holder', '가상', '가상제약(주)'),
  ('mfds-action-2', 2, '300000002', 'check', 'holder', '가상', '가상제약(주)'),
  ('mfds-recall-3', 1, '300000001', 'code', 'holder', '가상정', '가상제약(주)'),
  ('mfds-recall-4', 1, '300000050', 'code', 'holder', '가상환', '가상제약(주)'),
  ('mfds-recall-5', 1, '300000002', 'code', 'holder', '가상주', '가상제약(주)'),
  ('mfds-recall-5', 2, null, 'none', 'holder', '가상크림', '가상제약(주)'),
  ('mfds-recall-6', 1, '300000051', 'code', 'holder', '다른환', '다른제약(주)'),
  ('mfds-recall-7', 1, null, 'none', 'holder', '가상환', ''),
  ('mfds-recall-7', 2, null, 'none', 'holder', '가상환', '(주)'),
  ('mfds-action-4', 1, '300000009', 'check', 'holder', '남의원료', '가상제약(주)'),
  ('mfds-recall-8', 1, '300000061', 'code', 'holder', '번호둘정', '번호둘제약(주)'),
  ('mfds-recall-9', 1, '300000071', 'code', 'holder', '번호하나정', '번호하나제약(주)'),
  ('mfds-recall-10', 1, null, 'none', 'holder', '가상판매환', '가상제약판매(주)'),
  ('mfds-recall-11', 1, '300000001', 'code', 'holder', '가상정', '가상제약(주)');
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status) values
  ('f-r1', 'mfds-recall-1', '원문 사유', '표시기재 오류로 회수', 'KO', 'ok', 'accepted'),
  ('f-r2', 'mfds-recall-2', '원문', '함량 부적합', 'KO', 'ok', 'accepted'),
  ('f-a1', 'mfds-action-1', '원문', '정제 제조업무정지 1개월', 'KO', 'ok', 'accepted'),
  ('f-a2a', 'mfds-action-2', '원문 1', '첫째 사유', 'KO', 'ok', 'accepted'),
  ('f-a2b', 'mfds-action-2', '원문 2', '둘째 사유', 'KO', 'ok', 'accepted'),
  ('f-a2c', 'mfds-action-2', '원문 3', '거절한 글', 'KO', 'ok', 'rejected'),
  ('f-a3', 'mfds-action-3', '원문', '제조업무 전체 정지 3개월', 'KO', 'ok', 'accepted'),
  ('f-r3', 'mfds-recall-3', '원문', '표시기재 오류로 회수', 'KO', 'superseded', 'accepted'),
  ('f-r4', 'mfds-recall-4', '원문', '이물 혼입', 'KO', 'ok', 'accepted'),
  ('f-r5', 'mfds-recall-5', '원문', '안정성 부적합', 'KO', 'ok', 'accepted'),
  ('f-r6', 'mfds-recall-6', '원문', '남의 회수', 'KO', 'ok', 'accepted'),
  ('f-r7', 'mfds-recall-7', '원문', '업체 없는 회수', 'KO', 'ok', 'accepted'),
  ('f-a4', 'mfds-action-4', '원문', '원료 업무정지', 'KO', 'ok', 'accepted'),
  ('f-r8', 'mfds-recall-8', '원문', '번호둘 회수', 'KO', 'ok', 'accepted'),
  ('f-r9', 'mfds-recall-9', '원문', '번호하나 회수', 'KO', 'ok', 'accepted'),
  ('f-a5', 'mfds-action-5', '원문', '취하제약 업무정지', 'KO', 'ok', 'accepted'),
  ('f-r10', 'mfds-recall-10', '원문', '판매 회수', 'KO', 'ok', 'accepted'),
  -- recall-11: 번역 전(공개 조건 밖)
  ('f-r11', 'mfds-recall-11', '원문', '', 'EN', 'ok', 'pending');

-- 회원 1: 자기 회사 회수·처분만, 남의 회수는 없다
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000001';
do $$
declare r jsonb := public.member_signal_list(); x jsonb; ids text;
begin
  select string_agg(i->>'id', ',' order by i->>'id') into ids
    from jsonb_array_elements(r->'items') i where i->>'id' like 'mfds-raw:%';
  -- 숨긴 회수(recall-3)는 없고, 같은 회수는 공개된 쪽(recall-1)으로 남는다. 회사 전체 처분(action-3)은 제품 없이도 나온다.
  if ids is distinct from 'mfds-raw:mfds-action-1,mfds-raw:mfds-action-2,mfds-raw:mfds-action-3,mfds-raw:mfds-action-4,mfds-raw:mfds-recall-1,mfds-raw:mfds-recall-4,mfds-raw:mfds-recall-5' then
    raise exception '직접 해당: %', ids; end if;
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-action-3';
  if x->'reach' <> '["firm"]' or x ? 'scope' or x->'match' <> '{}' or x->>'summary' <> '제조업무 전체 정지 3개월' then raise exception '회사 전체 처분: %', x; end if;
  -- 사유 = 공개된 국문 지적 그대로, 여럿이면 줄로 잇고 거절한 글은 뺀다. 영문 공개본은 없어 null.
  if (select i->>'summary' from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-action-2') <> E'첫째 사유\n둘째 사유' then
    raise exception '사유 여럿'; end if;
  if exists (select 1 from jsonb_array_elements(r->'items') i where i->>'id' like 'mfds-raw:%' and coalesce(i->>'summary', '') = '') then
    raise exception '사유가 빈 회수·처분'; end if;
  if exists (select 1 from jsonb_array_elements(r->'items') i where i->>'id' like 'mfds-raw:%' and coalesce(i->>'added_at', '') = '') then
    raise exception 'added_at 이 빈 회수·처분(알림이 조용히 빠진다)'; end if;
  if exists (select 1 from jsonb_array_elements(r->'items') i where i->>'id' like 'mfds-raw:%' and i->>'summary_en' is not null) then
    raise exception '영문 사유를 지어냈다'; end if;
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-recall-1';
  if x->>'kind_code' <> 'recall' or x->'match'->'seqs' <> '["300000001"]' or x->'match' ? 'check_seqs' then raise exception '회수 한 건: %', x; end if;
  if x->>'url' <> 'https://example.test/r1' or x->>'published' <> '2026-12-20' or x->>'ref' <> 'false' then raise exception '회수 칸: %', x; end if;
  if x::text like '%비밀 사유%' or x::text like '%원문 사유%' then raise exception '원문 본문을 옮겼다'; end if;
  if x->>'summary' <> '표시기재 오류로 회수' then raise exception '회수 사유: %', x->>'summary'; end if;
  -- 허가 자료에 없는 자기 회사 제품: 회사 단위로 직접, 제품명은 원문 그대로
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-recall-4';
  if x->'reach' <> '["unlisted_item"]' or x->'unlisted_items' <> '["가상환"]' or x->'match' <> '{}' or x->>'kind_code' <> 'recall' then
    raise exception '허가 목록에 없는 제품 회수: %', x; end if;
  -- 허가 제품과 못 찾은 제품이 함께: 한 줄로, match 와 reach 가 함께
  if (select count(*) from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-recall-5') <> 1 then
    raise exception '같은 회수가 두 번 나왔다'; end if;
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-recall-5';
  if x->'match'->'seqs' <> '["300000002"]' or x->'reach' <> '["unlisted_item"]' or x->'unlisted_items' <> '["가상크림"]' then
    raise exception '허가 제품+없는 제품: %', x; end if;
  if exists (select 1 from jsonb_array_elements(r->'items') i
              where i->>'id' in ('mfds-raw:mfds-recall-1', 'mfds-raw:mfds-action-1', 'mfds-raw:mfds-action-2', 'mfds-raw:mfds-action-3')
                and (i ? 'unlisted_items' or coalesce(i->'reach', '[]') ? 'unlisted_item')) then
    raise exception '허가 제품만 든 줄에 unlisted_item 이 붙었다'; end if;
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-action-1';
  if x->>'kind_code' <> 'action' or x->'reach' <> '["dosage_form"]' or x->'forms' <> '["정제"]' or x->'match' <> '{}' then
    raise exception '제형 범위 처분: %', x; end if;
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-action-2';
  if x->'match'->'check_seqs' <> '["300000001", "300000002"]' or x->'match' ? 'seqs' then raise exception '후보 둘: %', x; end if;
  if x ? 'url' and x->>'url' is not null then raise exception 'https 가 아닌 주소를 실었다'; end if;
  -- 갈래: 재평가 term, 회수·처분 own. 회수·처분 연결 기록이 없으면 ok_at 은 null(지어내지 않는다)
  if (select s->'kinds' from jsonb_array_elements(r->'sources') s where s->>'name' = '식약처 회수·행정처분') <> '["own"]' then
    raise exception 'kinds: %', r->'sources'; end if;
  if (select s->'kinds' from jsonb_array_elements(r->'sources') s where s->>'name' = '식약처 재평가 공고') <> '["term"]' then
    raise exception '재평가 kinds'; end if;
  if (select s->'kinds' from jsonb_array_elements(r->'sources') s where s->>'name' = '식약처 GMP 실사') <> '["inspection"]' then
    raise exception '실사 kinds'; end if;
  if (select s->>'ok_at' from jsonb_array_elements(r->'sources') s where s->>'name' = '식약처 회수·행정처분') is not null then
    raise exception '연결 기록 없이 ok_at 이 있다'; end if;
  -- 공개된 글이 없어 싣지 않은 원문 수: recall-11 하나(겹친 글로 묶인 recall-3 은 공개된 쪽이 있어 세지 않는다)
  if (select (s->>'held')::int from jsonb_array_elements(r->'sources') s where s->>'name' = '식약처 회수·행정처분') <> 1 then
    raise exception 'held: %', r->'sources'; end if;
end $$;

-- 연결 기록이 생기면 그 시각을 보인다
insert into public.mfds_permit_sync_state (job, state) values ('signal_link', '{"last_ok": {"at": "2026-12-29T00:10:00+00:00"}}');
do $$ begin
  if (select s->>'ok_at' from jsonb_array_elements(public.member_signal_list()->'sources') s
       where s->>'name' = '식약처 회수·행정처분') <> '2026-12-29T00:10:00+00:00' then raise exception 'ok_at'; end if;
end $$;

-- 회원 2: 남의제약 회수 하나만
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000002';
do $$
declare ids text;
begin
  select string_agg(i->>'id', ',' order by i->>'id') into ids
    from jsonb_array_elements(public.member_signal_list()->'items') i where i->>'id' like 'mfds-raw:%';
  if ids is distinct from 'mfds-raw:mfds-action-4,mfds-raw:mfds-recall-2' then raise exception '회원 2: %', ids; end if;
  if (select (s->>'held')::int from jsonb_array_elements(public.member_signal_list()->'sources') s
       where s->>'name' = '식약처 회수·행정처분') <> 0 then raise exception '회원 2 held'; end if;
end $$;

-- 회원 3: '번호둘제약|-' — 그 키에 허가번호가 둘이라 제품을 잇지 않는다(이름만 같은 다른 회사 제품이 붙지 않게)
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000003';
do $$ begin
  if exists (select 1 from jsonb_array_elements(public.member_signal_list()->'items') i
              where i->>'id' = 'mfds-raw:mfds-recall-8' and i->'match' ? 'seqs') then
    raise exception '허가번호 둘인 키에 번호 없이 제품을 이었다'; end if;
end $$;

-- 회원 4: '번호하나제약|-' — 허가번호 하나뿐이면 그 제품을 잇는다
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000004';
do $$
declare x jsonb;
begin
  select i into x from jsonb_array_elements(public.member_signal_list()->'items') i where i->>'id' = 'mfds-raw:mfds-recall-9';
  if x is null or x->'match'->'seqs' <> '["300000071"]' then raise exception '번호 하나인 키: %', x; end if;
end $$;

-- 회원 5: 유효 품목이 없는 회사도 회사 전체 처분이 나온다
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000005';
do $$
declare x jsonb;
begin
  select i into x from jsonb_array_elements(public.member_signal_list()->'items') i where i->>'id' = 'mfds-raw:mfds-action-5';
  if x is null or x->'reach' <> '["firm"]' then raise exception '유효 품목 없는 회사: %', x; end if;
end $$;

-- 회원 6: 허가 자료에 없는 회사 — 허가 제품 0개여도 자기 회사 회수가 '허가 목록에서 찾지 못한 제품'으로 나온다
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000006';
do $$
declare r jsonb := public.member_signal_list(); ids text; x jsonb;
begin
  select string_agg(i->>'id', ',' order by i->>'id') into ids
    from jsonb_array_elements(r->'items') i where i->>'id' like 'mfds-raw:%';
  if ids is distinct from 'mfds-raw:mfds-recall-6' then raise exception '허가 없는 회사: %', ids; end if;
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-recall-6';
  if x->'reach' <> '["unlisted_item"]' or x->'unlisted_items' <> '["다른환"]' or x->'match' <> '{}' then
    raise exception '허가 없는 회사 회수: %', x; end if;
end $$;

-- 다른 회사 코드(check): 허가 회사 쪽은 확인 필요+원문 업체명, 처분 받은 회사 쪽은 허가 목록에서 찾지 못한 제품
do $$
declare x jsonb;
begin
  select i into x from jsonb_array_elements(public.member_signal_list('남의제약')->'items') i
   where i->>'id' = 'mfds-raw:mfds-action-4';
  if x->'match' <> '{"check_seqs": ["300000009"]}' or x->'other_firms' <> '["가상제약(주)"]'
     or x ? 'reach' or x ? 'unlisted_items' then
    raise exception '허가 회사 쪽 다른 회사 코드: %', x; end if;
  select i into x from jsonb_array_elements(public.member_signal_list('가상제약')->'items') i
   where i->>'id' = 'mfds-raw:mfds-action-4';
  if x->'match' <> '{}' or x->'reach' <> '["unlisted_item"]' or x->'unlisted_items' <> '["남의원료"]'
     or x ? 'other_firms' then
    raise exception '처분 받은 회사 쪽 다른 회사 코드: %', x; end if;
  -- 이 회사 제품끼리의 연결에는 other_firms 가 붙지 않는다
  if exists (select 1 from jsonb_array_elements(public.member_signal_list('가상제약')->'items') i where i ? 'other_firms') then
    raise exception '같은 회사 연결에 other_firms'; end if;
end $$;

-- 다른 회사(업체 키가 다름)·업체 키가 빈 줄의 허가 표 밖 품목은 어떤 회사로 봐도 나오지 않는다
do $$
declare k text;
begin
  foreach k in array array['가상제약', '남의제약', '다른제약'] loop
    if k <> '다른제약' and exists (select 1 from jsonb_array_elements(public.member_signal_list(k)->'items') i
                where i->>'id' in ('mfds-raw:mfds-recall-6', 'mfds-raw:mfds-recall-7')) then
      raise exception '남의·업체 없는 회수가 % 에 나왔다', k; end if;
  end loop;
  -- 허가 제품이 없는 다른제약도 미리 보기에서 자기 회수만 나온다
  if (select string_agg(i->>'id', ',') from jsonb_array_elements(public.member_signal_list('다른제약')->'items') i
       where i->>'id' like 'mfds-raw:%') is distinct from 'mfds-raw:mfds-recall-6' then
    raise exception '허가 제품 없는 회사 미리 보기'; end if;
  if exists (select 1 from jsonb_array_elements(public.member_signal_list('')->'items') i where i->>'id' like 'mfds-raw:%') then
    raise exception '빈 업체 키로 회수가 나왔다'; end if;
end $$;

-- 미리 보기(등록 전 후보 업체 키)도 같은 규칙
do $$
declare ids text;
begin
  select string_agg(i->>'id', ',' order by i->>'id') into ids
    from jsonb_array_elements(public.member_signal_list('가상제약')->'items') i where i->>'id' like 'mfds-raw:%';
  if ids is distinct from 'mfds-raw:mfds-action-1,mfds-raw:mfds-action-2,mfds-raw:mfds-action-3,mfds-raw:mfds-action-4,mfds-raw:mfds-recall-1,mfds-raw:mfds-recall-4,mfds-raw:mfds-recall-5' then raise exception '미리 보기: %', ids; end if;
end $$;

-- 식약처 GMP 실사: 등록 회사 이름의 제조소만, 한 문서 한 줄, 지적 수는 모두 공개일 때만
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json) values
  ('mfds-insp-1', 'MFDS', 'gmp-inspection', '2026-12-20', '번호하나제약 실사', '번호하나제약(주)', 'https://example.test/i1', '{}'),
  -- 번호하나제약 제품을 만드는 수탁 제조소라도 다른 회사 이름이면 그 회사 실사
  ('mfds-insp-2', 'MFDS', 'gmp-inspection', '2026-12-21', '수탁공장 실사', '수탁공장(주)', 'https://example.test/i2', '{}'),
  ('mfds-insp-3', 'MFDS', 'gmp-inspection', '2026-12-22', '번호하나제약 실사 2', '번호하나제약(주)', 'http://example.test/i3', '{}'),
  ('mfds-insp-4', 'MFDS', 'gmp-inspection', '2026-12-23', '번호하나제약 실사 3', '번호하나제약(주)', 'https://example.test/i4', '{}'),
  ('mfds-insp-5', 'MFDS', 'gmp-inspection', '2026-12-24', 'Overseas inspection', 'Bunhohana Pharm Co., Ltd.', 'https://example.test/i5', '{}');
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status,
                             source, document_type, firm_name, inspection_date) values
  ('f-i1a', 'mfds-insp-1', '실사 원문 1', '교정 기록 미흡', 'KO', 'ok', 'accepted', 'MFDS', 'gmp-inspection', '번호하나제약(주)', '2026-12-01'),
  ('f-i1b', 'mfds-insp-1', '실사 원문 2', '일탈 조사 미흡', 'KO', 'ok', 'accepted', 'MFDS', 'gmp-inspection', '번호하나제약(주)', '2026-12-01'),
  ('f-i1c', 'mfds-insp-1', '실사 원문 3', '거절한 줄', 'KO', 'ok', 'rejected', 'MFDS', 'gmp-inspection', '번호하나제약(주)', '2026-12-01'),
  ('f-i2', 'mfds-insp-2', '실사 원문', '수탁 제조소 지적', 'KO', 'ok', 'accepted', 'MFDS', 'gmp-inspection', '수탁공장(주)', '2026-12-02'),
  -- 일부만 공개: 지적 수는 null
  ('f-i3a', 'mfds-insp-3', '실사 원문 1', '청소 기록 미흡', 'KO', 'ok', 'accepted', 'MFDS', 'gmp-inspection', '번호하나제약(주)', '2026-12-03'),
  ('f-i3b', 'mfds-insp-3', '실사 원문 2', '', 'EN', 'ok', 'pending', 'MFDS', 'gmp-inspection', '번호하나제약(주)', '2026-12-03'),
  -- 공개 글이 아직 없음: held
  ('f-i4', 'mfds-insp-4', '실사 원문', '', 'EN', 'ok', 'pending', 'MFDS', 'gmp-inspection', '번호하나제약(주)', '2026-12-04'),
  ('f-i5', 'mfds-insp-5', 'Overseas finding', '해외 지적', 'KO', 'ok', 'accepted', 'MFDS', 'gmp-inspection', 'Bunhohana Pharm Co., Ltd.', '2026-12-05');
-- 문서 id: findings.document_id 그대로(insp-3 은 비어 있어 null)
update public.findings set document_id = 'gmpinspect-' || substr(raw_signal_id, 11) where raw_signal_id like 'mfds-insp-%';
update public.findings set document_id = '' where raw_signal_id = 'mfds-insp-3';
-- 지적 줄이 하나도 없는 실사(지적 없음인지 추출 전인지 모른다)는 나오지도, held 로 세지도 않는다
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json) values
  ('mfds-insp-6', 'MFDS', 'gmp-inspection', '2026-12-25', '번호하나제약 실사 4', '번호하나제약(주)', 'https://example.test/i6', '{}');
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000004';
do $$
declare r jsonb := public.member_signal_list(); ids text; x jsonb;
begin
  select string_agg(i->>'id', ',' order by i->>'id') into ids
    from jsonb_array_elements(r->'items') i where i->>'kind_code' = 'inspection';
  -- insp-2(다른 회사 이름의 수탁 제조소)·insp-4(공개 글 없음)·insp-5(영문 제조소명)는 나오지 않는다
  if ids is distinct from 'mfds-raw:mfds-insp-1,mfds-raw:mfds-insp-3' then raise exception '실사 줄: %', ids; end if;
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-insp-1';
  if x->>'kind' <> '실사' or x->>'inspected_on' <> '2026-12-01' or x->>'site' <> '번호하나제약(주)'
     or (x->>'observations')::int <> 2 or x->>'url' <> 'https://example.test/i1' or x->'match' <> '{}'
     or x->>'summary' <> '' or x->>'document_id' <> 'gmpinspect-1'
     or x->>'published' <> '2026-12-20' or coalesce(x->>'added_at', '') = '' then
    raise exception '실사 한 줄: %', x; end if;
  -- 지적 글은 싣지 않는다(원문 차례가 DB 에 없다) — 공개 국문 지적도, 원문도, 거절 글도
  if x::text like '%실사 원문%' or x::text like '%거절한 줄%' or x::text like '%교정 기록%' then raise exception '실사 지적 글을 옮겼다'; end if;
  select i into x from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-insp-3';
  if x ? 'observations' and x->>'observations' is not null then raise exception '일부만 공개인데 지적 수: %', x; end if;
  if x->>'url' is not null then raise exception 'https 가 아닌 실사 주소'; end if;
  if x->>'document_id' is not null then raise exception '빈 문서 id: %', x; end if;
  -- held 1 = insp-4(지적 줄은 있으나 공개 글 없음). insp-6(지적 줄 없음)은 세지 않는다.
  if exists (select 1 from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-insp-6') then
    raise exception '지적 줄 없는 실사가 나왔다'; end if;
  if (select (s->>'held')::int from jsonb_array_elements(r->'sources') s where s->>'name' = '식약처 GMP 실사') <> 1
     or (select s->>'ok_at' from jsonb_array_elements(r->'sources') s where s->>'name' = '식약처 GMP 실사') is not null then
    raise exception '실사 출처: %', r->'sources'; end if;
end $$;
-- 실사 확인 시각: 수집이 실사 원천을 오류 없이 읽은 기록(job gmp_inspection)이 있으면 그 시각. 회수·처분 시각과 섞지 않는다.
insert into public.mfds_permit_sync_state (job, state) values
  ('gmp_inspection', '{"last_ok": {"at": "2026-12-29T00:20:00+00:00", "intake_run": 1}}');
do $$
declare r jsonb := public.member_signal_list(); s jsonb;
begin
  select e into s from jsonb_array_elements(r->'sources') e where e->>'name' = '식약처 GMP 실사';
  if s->>'ok_at' is distinct from '2026-12-29T00:20:00+00:00' then raise exception '실사 확인 시각: %', s; end if;
  select e into s from jsonb_array_elements(r->'sources') e where e->>'name' = '식약처 회수·행정처분';
  if s->>'ok_at' is not distinct from '2026-12-29T00:20:00+00:00' then raise exception '회수·처분 시각에 실사 기록이 섞였다: %', s; end if;
end $$;
delete from public.mfds_permit_sync_state where job = 'gmp_inspection';
-- 다른 회원에게는 번호하나제약·수탁공장 실사가 나오지 않는다. 수탁공장 쪽에서는 자기 실사로 나온다.
do $$
declare u text;
begin
  foreach u in array array['00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002',
                           '00000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-000000000005',
                           '00000000-0000-0000-0000-000000000006'] loop
    perform set_config('request.jwt.claim.sub', u, false);
    if exists (select 1 from jsonb_array_elements(public.member_signal_list()->'items') i where i->>'kind_code' = 'inspection') then
      raise exception '다른 회사 실사가 % 에게 나왔다', u; end if;
  end loop;
  if (select string_agg(i->>'id', ',') from jsonb_array_elements(public.member_signal_list('수탁공장')->'items') i
       where i->>'kind_code' = 'inspection') is distinct from 'mfds-raw:mfds-insp-2' then
    raise exception '수탁 제조소 자기 실사'; end if;
end $$;
reset request.jwt.claim.sub;

-- firm_keys: 줄마다 그 줄이 걸린 등록 회사 키(정렬·중복 없음, 등록한 키 안에서만). 회사 둘을 등록한 회원 7.
update public.mfds_permit_item set main_ingr_raw = '[M000009]가상성분' where item_seq in ('300000001', '300000009');
insert into public.mfds_member_signal (id, kind_code, kind, src, title, published, match_by, match_rule, source_name) values
  ('fk-fam-1', 'ingredient', '원료 규제', '식약처', '가상성분 규제', '2026-12-27', 'families',
   '{"families": [{"name": "가상성분", "stems": ["가상성분"]}]}', 'test');
insert into auth.users values ('00000000-0000-0000-0000-000000000007');
insert into public.member_item (user_id, kind, item_key, label, mark) values
  ('00000000-0000-0000-0000-000000000007', 'company', '가상제약|11', '가상제약', null),
  ('00000000-0000-0000-0000-000000000007', 'company', '남의제약|99', '남의제약', null);
do $$
declare u text; r jsonb; reg jsonb; x jsonb; fk jsonb;
begin
  -- 모든 회원·모든 줄: 배열, 비지 않음, 정렬·중복 없음, 등록한 키 안에서만
  foreach u in array array['1', '2', '3', '4', '5', '6', '7'] loop
    u := '00000000-0000-0000-0000-00000000000' || u;
    perform set_config('request.jwt.claim.sub', u, false);
    r := public.member_signal_list();
    select coalesce(jsonb_agg(distinct split_part(m.item_key, '|', 1)), '[]') into reg
      from public.member_item m where m.user_id = u::uuid and m.kind = 'company';
    for x in select i from jsonb_array_elements(r->'items') i loop
      fk := x->'firm_keys';
      if jsonb_typeof(fk) is distinct from 'array' or jsonb_array_length(fk) = 0 then
        raise exception 'firm_keys 빠짐 (%): %', u, x->>'id'; end if;
      if fk <> (select jsonb_agg(distinct e order by e) from jsonb_array_elements_text(fk) e) then
        raise exception 'firm_keys 정렬·중복 (%): %', u, fk; end if;
      if not (reg @> fk) then raise exception '등록하지 않은 키 (%): % / %', u, fk, reg; end if;
    end loop;
  end loop;
  perform set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000007', false);
  r := public.member_signal_list();
  if (select i->'firm_keys' from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-recall-1') <> '["가상제약"]'
     or (select i->'firm_keys' from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-recall-2') <> '["남의제약"]'
     or (select i->'firm_keys' from jsonb_array_elements(r->'items') i where i->>'id' = 'mfds-raw:mfds-action-1') <> '["가상제약"]' then
    raise exception '회수·처분 firm_keys: %', r->'items'; end if;
  -- 원료 규제: 두 회사 제품 모두 성분이 맞으면 둘 다
  if (select i->'firm_keys' from jsonb_array_elements(r->'items') i where i->>'id' = 'fk-fam-1') <> '["가상제약", "남의제약"]' then
    raise exception '원료 규제 firm_keys: %', r->'items'; end if;
  -- 회사 하나만 등록한 회원은 그 회사만
  perform set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000001', false);
  if (select i->'firm_keys' from jsonb_array_elements(public.member_signal_list()->'items') i where i->>'id' = 'fk-fam-1') <> '["가상제약"]' then
    raise exception '원료 규제 firm_keys(회사 하나)'; end if;
  -- 원문의 다른 회사(other_firms)는 넣지 않는다
  if exists (select 1 from jsonb_array_elements(public.member_signal_list()->'items') i
              where i ? 'other_firms' and i->'firm_keys' @> (i->'other_firms')) then
    raise exception 'other_firms 가 firm_keys 에 섞였다'; end if;
  -- 미리 보기는 [그 키]
  if exists (select 1 from jsonb_array_elements(public.member_signal_list('남의제약')->'items') i where i->'firm_keys' <> '["남의제약"]') then
    raise exception '미리 보기 firm_keys'; end if;
  -- 실사(회원 4 = 번호하나제약)
  perform set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000004', false);
  if (select i->'firm_keys' from jsonb_array_elements(public.member_signal_list()->'items') i where i->>'id' = 'mfds-raw:mfds-insp-1') <> '["번호하나제약"]' then
    raise exception '실사 firm_keys'; end if;
end $$;
reset request.jwt.claim.sub;
delete from public.member_item where user_id = '00000000-0000-0000-0000-000000000007';
delete from public.mfds_member_signal where id = 'fk-fam-1';
update public.mfds_permit_item set main_ingr_raw = null where item_seq in ('300000001', '300000009');

-- 회사 찾기: 허가 회사 + 허가 자료에 없는 회수·처분 업체
do $$
declare r jsonb; x jsonb;
begin
  -- 같은 업체 키는 한 줄: 남의제약은 허가 회사 한 줄만(회수가 있어도 후보로 또 나오지 않는다)
  r := public.member_firm_search('남의');
  if jsonb_array_length(r->'items') <> 1 or (r->'items'->0->>'permits')::boolean is not true then
    raise exception '허가 회사가 두 줄: %', r; end if;
  -- 허가 없는 업체: permits false, 번호 없음 하나, 회수·처분 수
  r := public.member_firm_search('다른');
  x := r->'items'->0;
  if jsonb_array_length(r->'items') <> 1 or (x->>'permits')::boolean or x->>'entp_key' <> '다른제약'
     or (x->>'recalls')::int <> 1 or (x->>'actions')::int <> 0 or x->'numbers' <> '[{"total": 0, "active": 0, "entp_no": null, "entp_name": "다른제약(주)"}]'
     or x->>'last_published' <> '2026-12-26' then
    raise exception '후보 줄: %', x; end if;
  -- 이름이 비슷한 다른 업체 키는 따로 한 줄(허가 회사 먼저)
  r := public.member_firm_search('가상');
  if (select string_agg((i->>'entp_key') || ':' || (i->>'permits'), ',' order by n)
        from jsonb_array_elements(r->'items') with ordinality as t(i, n)) <> '가상제약:true,가상제약판매:false' then
    raise exception '비슷한 이름: %', r; end if;
  -- 공개된 글이 없는 원문만 있는 업체·업체명이 빈 줄은 후보가 아니다. 숫자(허가번호)는 222 만.
  if jsonb_array_length(public.member_firm_search('99')->'items') <> 1 then raise exception '허가번호 찾기'; end if;
  if jsonb_array_length(public.member_firm_search('없는회사')->'items') <> 0 then raise exception '없는 회사'; end if;
  if jsonb_array_length(public.member_firm_search('가')->'items') <> 0 then raise exception '한 글자 찾기'; end if;
  if (public.member_firm_search('남의')->>'more')::boolean then raise exception 'more'; end if;
end $$;
do $$ begin
  if not has_function_privilege('authenticated', 'public.member_firm_search(text, integer)', 'execute') then raise exception '찾기 회원 불가'; end if;
  if has_function_privilege('anon', 'public.member_firm_search(text, integer)', 'execute') then raise exception '찾기가 방문자에게 열렸다'; end if;
end $$;

-- 권한은 224 그대로: 안쪽 함수는 아무 역할에도 열지 않는다
do $$ begin
  if has_function_privilege('service_role', 'public.member_signal_list_for(uuid, text)', 'execute') then raise exception '안쪽 함수가 서버 열쇠에 열렸다'; end if;
  if has_function_privilege('authenticated', 'public.member_signal_list_for(uuid, text)', 'execute') then raise exception '안쪽 함수가 회원에게 열렸다'; end if;
  if not has_function_privilege('authenticated', 'public.member_signal_list(text)', 'execute') then raise exception '바깥 함수 회원 불가'; end if;
  if not has_function_privilege('service_role', 'public.mfds_member_signal_own_ready()', 'execute') then raise exception '표지 서버 불가'; end if;
  if has_function_privilege('authenticated', 'public.mfds_member_signal_own_ready()', 'execute')
     or has_function_privilege('anon', 'public.mfds_member_signal_own_ready()', 'execute') then raise exception '표지가 방문자에게 열렸다'; end if;
end $$;

-- 되돌리기: 224 본문으로 — 회수·처분이 빠지고 공고는 남는다
reset request.jwt.claim.sub;
\ir ../../web/migrations/rollback/227_member_signal_own_recalls_down.sql
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000001';
do $$
declare r jsonb := public.member_signal_list();
begin
  if exists (select 1 from jsonb_array_elements(r->'items') i where i->>'id' like 'mfds-raw:%') then raise exception '되돌린 뒤 회수가 남았다'; end if;
  if exists (select 1 from jsonb_array_elements(r->'sources') s where s ? 'kinds') then raise exception '되돌린 뒤 kinds 가 남았다'; end if;
  if exists (select 1 from jsonb_array_elements(r->'items') i where i ? 'firm_keys') then raise exception '되돌린 뒤 firm_keys 가 남았다'; end if;
  if exists (select 1 from jsonb_array_elements(r->'items') i where i->>'kind_code' = 'inspection') then raise exception '되돌린 뒤 실사가 남았다'; end if;
  if to_regprocedure('public.mfds_member_signal_own_ready()') is not null then raise exception '되돌린 뒤 표지가 남았다'; end if;
  if to_regprocedure('public.member_firm_search(text, integer)') is not null then raise exception '되돌린 뒤 찾기가 남았다'; end if;
end $$;
\ir ../../web/migrations/227_member_signal_own_recalls.sql

-- 운영 크기로 잰 응답 시간: 허가 42,664품목(회사 3,000곳), 회수·처분 1,326건(허가 없는 업체 110곳 몫 포함), 지적 2만 줄,
-- 실사 1,000건·지적 4,500줄(운영 12-29 261건·1,172줄의 약 4배). 회원 5곳 가운데 크기제약1~5 는 실사가 이어진다.
-- 운영 findings 처럼 (raw_signal_id, md5(finding_text)) 색인. 잰 값은 notice 로 남기고, 함수 상한(5초)의 절반을 넘으면 실패.
reset request.jwt.claim.sub;
create unique index on public.findings (raw_signal_id, md5(finding_text));
create index on public.findings (source, document_type, finding_id);
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, entp_no, cancel_name, main_ingr_raw, content_sha)
select (400000000 + g)::text, '크기정' || g,
       case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000) || '(주)',
       case when g % 3000 >= 2700 then '크기바이오' else '크기제약' end || (g % 3000),
       (5000 + g % 3000)::text, case when g % 5 = 0 then '취하' else '정상' end, '[M000001]크기성분' || (g % 400), repeat('a', 64)
  from generate_series(1, 42664) g;
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json)
select 'size-' || g, 'MFDS', case when g % 5 = 0 then 'admin-action' else 'recall-quality' end, '2026-11-01', '크기 회수',
       case when g % 12 = 0 then '크기없음' || (g % 110) || '(주)' else '크기제약' || (g % 3000) || '(주)' end, 'https://example.test/s', '{}'
  from generate_series(1, 1326) g;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version)
select r.raw_signal_id, r.source_kind, r.firm_name, case when r.source_kind = 'admin-action' then '{firm}' else '{items}' end::text[],
       '{}', repeat('9', 64), 't'
  from public.raw_signals r where r.raw_signal_id like 'size-%';
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name)
select r.raw_signal_id, 1, (400000000 + (substr(r.raw_signal_id, 6)::int * 7) % 42664 + 1)::text, 'code', 'holder', '크기정', r.firm_name
  from public.raw_signals r where r.raw_signal_id like 'size-%' and r.source_kind = 'recall-quality';
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status)
select 'size-f' || g, case when g <= 1326 then 'size-' || g else 'other-' || g end, '원문' || g, '크기 지적', 'KO', 'ok', 'accepted'
  from generate_series(1, 20000) g;
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json)
select 'size-i' || g, 'MFDS', 'gmp-inspection', '2026-10-01', '크기 실사', '크기제약' || (g % 3000) || '(주)', 'https://example.test/i', '{}'
  from generate_series(1, 1000) g;
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status,
                             source, document_type, firm_name, inspection_date)
select 'size-if' || g, 'size-i' || (g % 1000 + 1), '실사원문' || g, '크기 실사 지적', 'KO', 'ok', 'accepted',
       'MFDS', 'gmp-inspection', '크기제약' || ((g % 1000 + 1) % 3000) || '(주)', '2026-09-01'
  from generate_series(1, 4500) g;
-- 첫 호출이 느린 까닭 재기(12-29 시험 첫 호출 454ms·3,255ms·564ms, 그 뒤 80ms 안팎). explain (analyze, buffers) 로 남긴다.
-- 12-29 결과: analyze 만 한 첫 호출도 dirtied 0·written 0 이고 읽은 쪽 수가 두 번째와 같았다 — 새 줄 표시(힌트 비트) 몫이 아니다.
-- 그래서 같은 접속의 두 번째 호출과, 새 접속(\connect)의 첫 호출을 견준다. 새 접속 첫 호출이 다시 느리면 접속마다 함수 계획을
-- 처음 세우는 몫이다(운영은 PostgREST 접속을 돌려 써서 접속당 한 번). 기준 판정은 아래 크기 시험(두 번 불러 큰 쪽)으로 한다.
create function pg_temp.probe(q text) returns text language plpgsql as $f$
declare j json; t json;
begin
  execute 'explain (analyze, buffers, format json) ' || q into j;
  t := j -> 0 -> 'Plan';
  return format('%s ms (plan %s ms, jit %s ms, hit %s read %s dirtied %s written %s)', round((j -> 0 ->> 'Execution Time')::numeric),
                round((j -> 0 ->> 'Planning Time')::numeric), coalesce(round((j -> 0 -> 'JIT' -> 'Timing' ->> 'Total')::numeric)::text, '-'),
                t ->> 'Shared Hit Blocks', t ->> 'Shared Read Blocks', t ->> 'Shared Dirtied Blocks', t ->> 'Shared Written Blocks');
end $f$;
analyze public.mfds_permit_item; analyze public.raw_signals; analyze public.findings;
analyze public.mfds_signal_scope; analyze public.mfds_signal_product;
show jit; show jit_above_cost;
select 'first call, analyze only: 222 ' || pg_temp.probe($q$select public.mfds_permit_firm_search('크기', 20)$q$) as probe_1;
select 'second call, analyze only: 222 ' || pg_temp.probe($q$select public.mfds_permit_firm_search('크기', 20)$q$) as probe_1b;
-- 같은 허가 줄을 새로 넣는다(운영 첫 받기와 같은 '막 넣은' 상태)
create temp table size_permit as select * from public.mfds_permit_item where item_seq like '4%';
delete from public.mfds_permit_item where item_seq like '4%';
insert into public.mfds_permit_item select * from size_permit;
-- 운영 첫 받기 뒤와 같게 vacuum analyze(순서표 3·5번)
vacuum analyze public.mfds_permit_item; vacuum analyze public.raw_signals; vacuum analyze public.findings;
vacuum analyze public.mfds_signal_scope; vacuum analyze public.mfds_signal_product;
select 'first call, after vacuum: 222 ' || pg_temp.probe($q$select public.mfds_permit_firm_search('크기', 20)$q$) as probe_2;
-- 227 찾기(222 + 후보: 회수·처분·실사 원문이 든 표를 읽는다) — 222 와의 차이가 후보·실사 몫
select 'after vacuum: 227 firm search ' || pg_temp.probe($q$select public.member_firm_search('크기', 20)$q$) as probe_3;
\connect
create function pg_temp.probe(q text) returns text language plpgsql as $f$
declare j json; t json;
begin
  execute 'explain (analyze, buffers, format json) ' || q into j;
  t := j -> 0 -> 'Plan';
  return format('%s ms (plan %s ms, jit %s ms, hit %s read %s dirtied %s written %s)', round((j -> 0 ->> 'Execution Time')::numeric),
                round((j -> 0 ->> 'Planning Time')::numeric), coalesce(round((j -> 0 -> 'JIT' -> 'Timing' ->> 'Total')::numeric)::text, '-'),
                t ->> 'Shared Hit Blocks', t ->> 'Shared Read Blocks', t ->> 'Shared Dirtied Blocks', t ->> 'Shared Written Blocks');
end $f$;
select 'new connection, first call: 222 ' || pg_temp.probe($q$select public.mfds_permit_firm_search('크기', 20)$q$) as probe_4;
select 'new connection, second call: 222 ' || pg_temp.probe($q$select public.mfds_permit_firm_search('크기', 20)$q$) as probe_4b;
select 'new connection, first call: 227 firm search ' || pg_temp.probe($q$select public.member_firm_search('바이오', 20)$q$) as probe_5;
insert into public.mfds_member_signal (id, kind_code, kind, src, title, published, match_by, match_rule, source_name) values
  ('size-fam-1', 'ingredient', '원료 규제', '식약처', '크기성분7 규제', '2026-12-27', 'families',
   '{"families": [{"name": "크기성분7", "stems": ["크기성분7"]}]}', 'test'),
  ('size-fam-2', 'ingredient', '원료 규제', '식약처', '없는 성분 규제', '2026-12-27', 'families',
   '{"families": [{"name": "없는성분", "stems": ["없는성분", "또없는성분"]}]}', 'test');
insert into auth.users values ('00000000-0000-0000-0000-0000000000f1');
insert into public.member_item (user_id, kind, item_key, label, mark)
select '00000000-0000-0000-0000-0000000000f1', 'company', '크기제약' || g || '|' || (5000 + g), '크기제약' || g, null
  from generate_series(1, 5) g;
-- 화면에서 치는 동안 부르는 함수: 두 글자·흔한 말·회사 이름 전체·없는 이름·후보(허가 없는 업체)를 222 단독과 227 찾기로 각각 잰다.
-- 계획을 한 번 만든 뒤의 값도 보려고 두 번씩 부르고 큰 쪽을 남긴다.
do $$
declare q text; t0 timestamptz; a numeric; b numeric; worst numeric := 0; n int; line text := '';
begin
  foreach q in array array['크기', '제약', '바이오', '크기제약1234', '크기없음1', '찾을수없는이름'] loop
    a := 0; b := 0;
    for i in 1..2 loop
      t0 := clock_timestamp(); perform public.mfds_permit_firm_search(q, 20);
      a := greatest(a, extract(epoch from clock_timestamp() - t0) * 1000);
      t0 := clock_timestamp(); n := jsonb_array_length(public.member_firm_search(q, 20)->'items');
      b := greatest(b, extract(epoch from clock_timestamp() - t0) * 1000);
    end loop;
    line := line || format(' %s[%s줄] 222=%s 227=%s;', q, n, round(a), round(b));
    worst := greatest(worst, a, b);
  end loop;
  t0 := clock_timestamp();
  perform public.member_signal_list_for('00000000-0000-0000-0000-0000000000f1'::uuid, null);
  a := extract(epoch from clock_timestamp() - t0) * 1000;
  raise notice 'size timing ms:% signal_list(5 firms, inspections %)=%', line,
    (select count(*) from jsonb_array_elements(public.member_signal_list_for('00000000-0000-0000-0000-0000000000f1'::uuid, null)->'items') i
      where i->>'kind_code' = 'inspection'), round(a);
  if greatest(worst, a) > 2500 then raise exception '응답 시간이 함수 상한의 절반을 넘었다'; end if;
end $$;
-- firm_keys 전후: 원료 규제 판정을 예전 꼴(exists 하나)과 지금 꼴(등록 회사마다 exists)로 같은 자료에서 각 3번, 큰 쪽.
-- 회원 f1 의 회사 5곳 제품 × 원료 규제 2건(하나는 일부와 맞고, 하나는 아무와도 안 맞아 끝까지 본다).
do $$
declare t0 timestamptz; o numeric := 0; n numeric := 0; ko text; kn text;
begin
  create temp table fk_prods on commit drop as
    select i.entp_key, public.mfds_ingr_norm(coalesce(i.main_ingr_raw, '') || '|' || coalesce(i.ingr_raw, '')) as ingr
      from public.mfds_permit_item i
      join public.member_item m on m.user_id = '00000000-0000-0000-0000-0000000000f1' and m.kind = 'company'
                               and i.entp_key = split_part(m.item_key, '|', 1)
                               and coalesce(i.entp_no, '-') = split_part(m.item_key, '|', 2);
  for r in 1..3 loop
    t0 := clock_timestamp();
    select string_agg(s.id, ',' order by s.id) into ko
      from public.mfds_member_signal s
     where s.active and s.match_by = 'families'
       and exists (select 1 from fk_prods p, jsonb_array_elements(s.match_rule -> 'families') f,
                          jsonb_array_elements_text(f -> 'stems') st
                    where char_length(public.mfds_ingr_norm(st)) >= 2 and strpos(p.ingr, public.mfds_ingr_norm(st)) > 0);
    o := greatest(o, extract(epoch from clock_timestamp() - t0) * 1000);
    t0 := clock_timestamp();
    select string_agg(s.id || ':' || pk.k, ',' order by s.id, pk.k) into kn
      from public.mfds_member_signal s
     cross join (select distinct p.entp_key as k from fk_prods p) pk
     where s.active and s.match_by = 'families'
       and exists (select 1 from fk_prods p, jsonb_array_elements(s.match_rule -> 'families') f,
                          jsonb_array_elements_text(f -> 'stems') st
                    where p.entp_key = pk.k
                      and char_length(public.mfds_ingr_norm(st)) >= 2 and strpos(p.ingr, public.mfds_ingr_norm(st)) > 0);
    n := greatest(n, extract(epoch from clock_timestamp() - t0) * 1000);
  end loop;
  raise notice 'firm_keys families ms: products % before(one exists)=% after(exists per firm)=% / signals before % after %',
    (select count(*) from fk_prods), round(o, 1), round(n, 1), ko, kn;
end $$;
select 'ok';
