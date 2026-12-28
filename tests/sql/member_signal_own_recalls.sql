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
  scope_status text, review_status text);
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
                     'entp_no', '99', 'cancel_name', '정상', 'content_sha', repeat('c', 64))
), false, '2026-12-28'));

insert into auth.users values ('00000000-0000-0000-0000-000000000001'), ('00000000-0000-0000-0000-000000000002');
insert into public.member_item (user_id, kind, item_key, label, mark) values
  ('00000000-0000-0000-0000-000000000001', 'company', '가상제약|11', '가상제약', null),
  ('00000000-0000-0000-0000-000000000002', 'company', '남의제약|99', '남의제약', null);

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
  ('mfds-action-4', 'MFDS', 'admin-action', '2026-12-27', '가상제약 원료 업무정지', '가상제약(주)', 'https://example.test/a4', '{}');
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
  ('mfds-action-4', 'admin-action', '가상제약(주)', '{narcotic}', '{}', repeat('1', 64), 't');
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
  ('mfds-action-4', 1, '300000009', 'check', 'holder', '남의원료', '가상제약(주)');
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status) values
  ('f-r1', 'mfds-recall-1', '원문 사유', '표시기재 오류로 회수', 'KO', 'ok', 'accepted'),
  ('f-r2', 'mfds-recall-2', '원문', '함량 부적합', 'KO', 'ok', 'accepted'),
  ('f-a1', 'mfds-action-1', '원문', '정제 제조업무정지 1개월', 'KO', 'ok', 'accepted'),
  ('f-a2a', 'mfds-action-2', '원문', '첫째 사유', 'KO', 'ok', 'accepted'),
  ('f-a2b', 'mfds-action-2', '원문', '둘째 사유', 'KO', 'ok', 'accepted'),
  ('f-a2c', 'mfds-action-2', '원문', '거절한 글', 'KO', 'ok', 'rejected'),
  ('f-a3', 'mfds-action-3', '원문', '제조업무 전체 정지 3개월', 'KO', 'ok', 'accepted'),
  ('f-r3', 'mfds-recall-3', '원문', '표시기재 오류로 회수', 'KO', 'superseded', 'accepted'),
  ('f-r4', 'mfds-recall-4', '원문', '이물 혼입', 'KO', 'ok', 'accepted'),
  ('f-r5', 'mfds-recall-5', '원문', '안정성 부적합', 'KO', 'ok', 'accepted'),
  ('f-r6', 'mfds-recall-6', '원문', '남의 회수', 'KO', 'ok', 'accepted'),
  ('f-r7', 'mfds-recall-7', '원문', '업체 없는 회수', 'KO', 'ok', 'accepted'),
  ('f-a4', 'mfds-action-4', '원문', '원료 업무정지', 'KO', 'ok', 'accepted');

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
  if (select s->>'ok_at' from jsonb_array_elements(r->'sources') s where s->>'name' = '식약처 회수·행정처분') is not null then
    raise exception '연결 기록 없이 ok_at 이 있다'; end if;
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
  -- 다른제약은 허가 제품이 없어 회사로 잡히지 않는다(허가 표에 없는 회사는 등록·미리 보기 대상이 아니다)
  if exists (select 1 from jsonb_array_elements(public.member_signal_list('다른제약')->'items') i where i->>'id' like 'mfds-raw:%') then
    raise exception '허가 제품 없는 회사에 회수가 나왔다'; end if;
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
  if to_regprocedure('public.mfds_member_signal_own_ready()') is not null then raise exception '되돌린 뒤 표지가 남았다'; end if;
end $$;
\ir ../../web/migrations/227_member_signal_own_recalls.sql
select 'ok';
