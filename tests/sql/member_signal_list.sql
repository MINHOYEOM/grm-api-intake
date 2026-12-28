\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 221(회원 표)·222(허가 자료) 위에 224(회원 시그널 목록)를 얹고, 회원 둘로 결과·권한·되돌리기를 본다.
-- 준비는 221 의 자체 시험(tests/sql/member_items.sql)과 같다: private 스키마, 운영과 같은 기본 권한.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
-- 운영과 같은 기본 권한(새 표·함수를 모두에게 연다) — 222·224 가 스스로 거두는지 본다
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
create schema private;
grant usage on schema private to authenticated;
create schema auth;
grant usage on schema auth to anon, authenticated, service_role;
create table auth.users (id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/224_member_signal_list.sql
create function pg_temp.upsert_ok(r jsonb) returns jsonb language plpgsql as $$
begin
  if coalesce((r->>'n_failed')::int, -1) <> 0 then raise exception 'mfds_permit_upsert 실패 줄: %', r; end if;
  return r;
end $$;

-- 공고 자료는 운영과 같은 길로 넣는다: 정본 JSON → mfds_reeval.payload()(워크플로가 이 파일로 쓴다) → mfds_member_signal_load.
\set payload `cat tests/sql/_member_signals_payload.json`
create table pg_temp.payload as select :'payload'::jsonb as p;
do $$
declare r jsonb := public.mfds_member_signal_load((select p from pg_temp.payload));
begin
  if (r->>'targets_changed')::int <> 5 or (r->>'targets_same')::int <> 1 then raise exception '첫 넣기: %', r - 'signals'; end if;
  if exists (select 1 from jsonb_array_elements(r->'signals') x
              where x->>'fingerprint' is distinct from x->>'computed') then raise exception '넣은 뒤 지문이 다르다'; end if;
end $$;

insert into auth.users values ('00000000-0000-0000-0000-000000000001'), ('00000000-0000-0000-0000-000000000002');
-- 221 규칙: label not null(1~300자), product 는 mark 'added'|'hidden' 필수, company 는 mark null, 회사 키 '업체 키|번호'
insert into public.member_item (user_id, kind, item_key, label, mark) values
  ('00000000-0000-0000-0000-000000000001', 'company', '가상제약|11', '가상제약', null),
  ('00000000-0000-0000-0000-000000000001', 'company', '구주제약|22', '구주제약', null),
  -- 한 회사의 허가번호 여럿(줄 6개): 줄 수로 자르면 '가상제약|11' 품목이 빠진다
  ('00000000-0000-0000-0000-000000000001', 'company', '가상제약|01', '가상제약', null),
  ('00000000-0000-0000-0000-000000000001', 'company', '가상제약|02', '가상제약', null),
  ('00000000-0000-0000-0000-000000000001', 'company', '가상제약|03', '가상제약', null),
  ('00000000-0000-0000-0000-000000000001', 'company', '가상제약|04', '가상제약', null),
  ('00000000-0000-0000-0000-000000000001', 'product', '198500227', '가상주', 'added'),
  -- 허가번호가 빈 회사: 222 는 null 로 두고, 회사 키는 '업체 키|-'
  ('00000000-0000-0000-0000-000000000001', 'company', '무번호제약|-', '무번호제약', null);

-- 198500227 = 527호 목록 1번 품목코드(업체는 지어낸 것). 199900001 = 취하 품목, 527호 2번 코드.
select pg_temp.upsert_ok(public.mfds_permit_upsert(jsonb_build_array(
  jsonb_build_object('item_seq', '198500227', 'item_name', '가상주', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '정상', 'content_sha', repeat('a', 64),
                     'ingr_raw', '[M000001]카보머 940|[M000002]정제수'),
  jsonb_build_object('item_seq', '198200139', 'item_name', '무번호주', 'entp_name', '무번호제약(주)', 'entp_key', '무번호제약',
                     'cancel_name', '정상', 'content_sha', repeat('e', 64)),
  jsonb_build_object('item_seq', '201602393', 'item_name', '가상주2', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '취하', 'content_sha', repeat('b', 64)),
  jsonb_build_object('item_seq', '201000001', 'item_name', '쎄레브로민주(돼지뇌펩티드)', 'entp_name', '구주제약(주)',
                     'entp_key', '구주제약', 'entp_no', '22', 'cancel_name', '정상', 'content_sha', repeat('c', 64)),
  -- 이름은 같지만 등록하지 않은 번호(33) → 걸리면 안 된다
  jsonb_build_object('item_seq', '201000002', 'item_name', '쎄레브로민주(돼지뇌펩티드)', 'entp_name', '구주제약(주)',
                     'entp_key', '구주제약', 'entp_no', '33', 'cancel_name', '정상', 'content_sha', repeat('d', 64))
), false, '2026-12-28'));
insert into public.mfds_permit_sync_state (job, state) values ('delta', '{"last_ok": {"until": "2026-12-28", "at": "2026-12-28T09:40:00+00:00"}}');

-- 회원 1
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000001';
do $$
declare r jsonb := public.member_signal_list(); ids text;
begin
  if (select entp_no from public.mfds_permit_item where item_seq = '198200139') is not null then
    raise exception '빈 허가번호가 null 로 저장되지 않았다'; end if;
  if (select x->>'unlinked' from jsonb_array_elements(r->'items') x where x->>'id' = 'mfds-notice:ntc0004:16397') is not null then
    raise exception '527 에 이어지지 않는 줄이 있다고 나왔다'; end if;
  select string_agg(x->>'id', ',' order by x->>'id') into ids from jsonb_array_elements(r->'items') x;
  if ids <> 'mfds-notice:ntc0004:16395,mfds-notice:ntc0004:16397,usp-carbomer-omission' then
    raise exception '시그널 목록이 다르다: %', ids; end if;
  if (select x->'match' from jsonb_array_elements(r->'items') x where x->>'id' = 'mfds-notice:ntc0004:16397')
     <> '{"seqs": ["198200139", "198500227", "201602393"]}'::jsonb then
    raise exception '527호 seqs(취하 포함)가 다르다: %', r; end if;
  if (select x->'match' from jsonb_array_elements(r->'items') x where x->>'id' = 'mfds-notice:ntc0004:16395')
     <> '{"check_seqs": ["201000001"]}'::jsonb then
    raise exception '526호 check_seqs(등록 번호만)가 다르다: %', r; end if;
  if (select x->'asks'->0->>'id' from jsonb_array_elements(r->'items') x where x->>'id' = 'mfds-notice:ntc0004:16395') <> 'target' then
    raise exception '526호 asks target 없음'; end if;
  if (select jsonb_array_length(x->'stages') from jsonb_array_elements(r->'items') x where x->>'id' = 'mfds-notice:ntc0004:16397') <> 4 then
    raise exception '527호 stages 는 4단계 모두'; end if;
  -- 품목별 시험 종류는 공고에 없다: 기한 하나(due)를 주지 않고, 갈래(track)마다 단계와 'track' 질문을 준다.
  if (select (x ? 'due') or x->'asks'->0->>'id' <> 'track'
             or (select count(distinct st->>'track') from jsonb_array_elements(x->'stages') st) <> 3
        from jsonb_array_elements(r->'items') x where x->>'id' = 'mfds-notice:ntc0004:16397') then
    raise exception '527호 track 질문·갈래'; end if;
  -- 526: 자료 제출·계획서 제출 두 갈래, 계획서 제출 품목의 결과 단계는 날짜 없이 글만
  if (select (x ? 'due') or x->'asks'->1->>'id' <> 'track'
             or (select string_agg(coalesce(st->>'due', '-') || ':' || (st->>'track'), ',') from jsonb_array_elements(x->'stages') st)
                <> '2027-02-01:data,2027-02-01:plan,-:plan'
             or (select st->>'due_text' from jsonb_array_elements(x->'stages') st where st->'due' = 'null'::jsonb)
                <> '제출기한은 계획서 검토 결과 통보 때 정해짐'
        from jsonb_array_elements(r->'items') x where x->>'id' = 'mfds-notice:ntc0004:16395') then
    raise exception '526호 갈래·단계'; end if;
  if (select count(*) from jsonb_array_elements(r->'items') x where x ? 'summary' and x->>'summary' <> ''
        and x->>'kind_code' = 'reevaluation') <> 0 then raise exception '재평가 summary 는 빈 글'; end if;
  if (r->'sources'->0->>'ok_at') <> '2026-12-28T09:40:00+00:00' or (r->'sources'->1->'ok_at') <> 'null'::jsonb then
    raise exception 'sources ok_at: %', r->'sources'; end if;
end $$;

-- 회원 2 — 등록 회사가 없으면 빈 목록
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000002';
do $$ begin
  if jsonb_array_length(public.member_signal_list()->'items') <> 0 then raise exception '회원 2 에게 남의 시그널'; end if;
end $$;
-- 등록 전 미리 보기: 등록 회사 대신 후보 업체 키의 제품 전부(허가번호 모두)
do $$
declare ids text; r jsonb := public.member_signal_list('구주제약');
begin
  select string_agg(x->>'id', ',' order by x->>'id') into ids from jsonb_array_elements(r->'items') x;
  if ids <> 'mfds-notice:ntc0004:16395' then raise exception '미리 보기(구주제약) 목록이 다르다: %', ids; end if;
  if (r->'items'->0->'match') <> '{"check_seqs": ["201000001", "201000002"]}'::jsonb then
    raise exception '미리 보기는 허가번호를 가리지 않는다: %', r; end if;
  select string_agg(x->>'id', ',' order by x->>'id') into ids
    from jsonb_array_elements(public.member_signal_list('가상제약')->'items') x;
  if ids <> 'mfds-notice:ntc0004:16397,usp-carbomer-omission' then raise exception '미리 보기(가상제약) 목록이 다르다: %', ids; end if;
  if jsonb_array_length(public.member_signal_list('없는제약')->'items') <> 0 then raise exception '없는 업체에 시그널'; end if;
  if (select count(*) from public.member_item where user_id = '00000000-0000-0000-0000-000000000002') <> 0 then
    raise exception '미리 보기가 회원 항목을 썼다'; end if;
end $$;
-- 품목이 많은 업체 미리 보기: 600 품목(절반은 카보머) + 다른 업체 2만 품목. 1초 안, 색인을 탄다.
select pg_temp.upsert_ok(public.mfds_permit_upsert((
  select jsonb_agg(jsonb_build_object(
           'item_seq', (300000000 + g)::text, 'item_name', '대형주' || g, 'entp_name', '대형제약(주)', 'entp_key', '대형제약',
           'entp_no', (g % 7)::text, 'cancel_name', '정상', 'content_sha', md5(g::text) || md5(g::text),
           'ingr_raw', case when g % 2 = 0 then '[M000001]카보머 940|[M000002]정제수' else '[M000002]정제수' end))
    from generate_series(1, 600) g), false, '2026-12-28'));
select pg_temp.upsert_ok(public.mfds_permit_upsert((
  select jsonb_agg(jsonb_build_object(
           'item_seq', (400000000 + g)::text, 'item_name', '기타주' || g, 'entp_name', '기타' || (g % 2000) || '(주)',
           'entp_key', '기타' || (g % 2000), 'entp_no', '1', 'cancel_name', '정상', 'content_sha', md5(g::text) || md5(g::text)))
    from generate_series(1, 20000) g), false, '2026-12-28'));
analyze public.mfds_permit_item;
do $$
declare t0 timestamptz; ms numeric; r jsonb; plan text;
begin
  t0 := clock_timestamp();
  r := public.member_signal_list('대형제약');
  ms := extract(epoch from clock_timestamp() - t0) * 1000;
  raise notice '미리 보기(600 품목) % ms, 시그널 %건', round(ms), jsonb_array_length(r->'items');
  if ms > 1000 then raise exception '미리 보기가 1초를 넘었다: % ms', round(ms); end if;
  if not exists (select 1 from jsonb_array_elements(r->'items') x where x->>'id' = 'usp-carbomer-omission') then
    raise exception '600 품목 미리 보기에 카보머가 없다'; end if;
  execute 'explain (format text) select i.item_seq from public.mfds_permit_item i where i.entp_key = ''대형제약''' into plan;
  raise notice '허가 표 계획: %', plan;
  if plan !~ 'Index|Bitmap' then raise exception '업체 키로 색인을 타지 않는다: %', plan; end if;
end $$;
-- 회원 1 이 미리 보기를 부르면 등록 회사가 아니라 그 업체만
set request.jwt.claim.sub = '00000000-0000-0000-0000-000000000001';
do $$
declare ids text;
begin
  select string_agg(x->>'id', ',' order by x->>'id') into ids
    from jsonb_array_elements(public.member_signal_list('구주제약')->'items') x;
  if ids <> 'mfds-notice:ntc0004:16395' then raise exception '회원 1 미리 보기에 등록 회사가 섞였다: %', ids; end if;
end $$;
reset request.jwt.claim.sub;
do $$ begin
  if jsonb_array_length(public.member_signal_list()->'items') <> 0 then raise exception '로그인 없이 시그널'; end if;
  if jsonb_array_length(public.member_signal_list('가상제약')->'items') <> 0 then raise exception '로그인 없이 미리 보기'; end if;
end $$;

-- 소유자 권한(member_alert_inputs 자리)으로 안쪽 함수에 회원을 넘기면 화면과 같은 답
do $$
declare a jsonb; b jsonb;
begin
  a := public.member_signal_list_for('00000000-0000-0000-0000-000000000001');
  perform set_config('request.jwt.claim.sub', '00000000-0000-0000-0000-000000000001', true);
  b := public.member_signal_list();
  if a <> b then raise exception '메일과 화면의 시그널이 다르다'; end if;
  if jsonb_array_length(public.member_signal_list_for('00000000-0000-0000-0000-000000000002')->'items') <> 0 then
    raise exception '회원 2 에게 남의 시그널(안쪽)'; end if;
  if (select count(*) from public.mfds_member_signal where created_at is null) <> 0 then raise exception 'created_at 비어 있음'; end if;
  -- 회원 1 로 로그인한 채로도 회원 2 의 회사·남의 회사 제품이 섞이지 않는다
  if exists (select 1 from jsonb_array_elements(b->'items') x, jsonb_array_elements_text(coalesce(x->'match'->'check_seqs', '[]')) q
              where q = '201000002') then raise exception '등록하지 않은 번호 제품이 섞였다'; end if;
end $$;
-- 역할별로 직접 부르면 모두 거부
do $$
declare r text;
begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    begin
      execute format('set local role %I', r);
      perform public.member_signal_list_for('00000000-0000-0000-0000-000000000001');
      reset role;
      raise exception '% 가 안쪽 함수를 불렀다', r;
    exception when insufficient_privilege then
      reset role;
    end;
  end loop;
end $$;

-- 권한: anon 은 실행 못 한다. 표는 클라이언트 역할이 못 본다.
do $$ begin
  if has_function_privilege('anon', 'public.member_signal_list(text)', 'execute') then raise exception 'anon 실행 가능'; end if;
  if not has_function_privilege('authenticated', 'public.member_signal_list(text)', 'execute') then raise exception 'authenticated 실행 불가'; end if;
  if has_function_privilege('anon', 'public.member_signal_list_for(uuid, text)', 'execute') then raise exception '안쪽 함수 anon 실행 가능'; end if;
  if has_function_privilege('authenticated', 'public.member_signal_list_for(uuid, text)', 'execute') then raise exception '안쪽 함수가 회원에게 열려 있다'; end if;
  if has_function_privilege('service_role', 'public.member_signal_list_for(uuid, text)', 'execute') then raise exception '서버 열쇠로 안쪽 함수를 부를 수 있다'; end if;
  if has_table_privilege('authenticated', 'public.mfds_member_signal', 'select') then raise exception '시그널 표가 열려 있다'; end if;
  if has_table_privilege('anon', 'public.mfds_permit_item', 'select') then raise exception '허가 표가 열려 있다'; end if;
end $$;

-- 넣은 수: 공고 5 + 카보머 1, 대상 품목 455
do $$ begin
  if (select count(*) from public.mfds_member_signal) <> 6 then raise exception '넣은 시그널 수'; end if;
  if (select count(*) from public.mfds_member_signal_target) <> 455 then raise exception '넣은 대상 품목 수: %', (select count(*) from public.mfds_member_signal_target); end if;
end $$;

-- 222 변경 번호: 같은 변경을 다른 날 다시 받아도 한 줄
select pg_temp.upsert_ok(public.mfds_permit_upsert(jsonb_build_array(
  jsonb_build_object('item_seq', '198500227', 'item_name', '가상주', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '취하', 'content_sha', repeat('e', 64), 'change_date', '2026-12-20')), true, '2026-12-29'));
delete from public.mfds_permit_item_change;
update public.mfds_permit_item set content_sha = repeat('a', 64), cancel_name = '정상' where item_seq = '198500227';
select pg_temp.upsert_ok(public.mfds_permit_upsert(jsonb_build_array(
  jsonb_build_object('item_seq', '198500227', 'item_name', '가상주', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '취하', 'content_sha', repeat('e', 64), 'change_date', '2026-12-20')), true, '2027-01-05'));
do $$ begin
  if (select change_key from public.mfds_permit_item_change) <> '198500227:changed:2026-12-20:aaaaaaaaaaaa:eeeeeeeeeeee' then
    raise exception 'change_key: %', (select change_key from public.mfds_permit_item_change); end if;
end $$;

-- 다시 넣기: 같은 자료면 대상은 그대로, created_at 도 그대로(migration 을 다시 돌려도 자료는 남는다)
create temp table _ca as select id, created_at from public.mfds_member_signal;
select pg_sleep(0.01);
\ir ../../web/migrations/224_member_signal_list.sql
do $$
declare r jsonb := public.mfds_member_signal_load((select p from pg_temp.payload));
begin
  if (r->>'targets_changed')::int <> 0 or (r->>'targets_same')::int <> 6 then raise exception '다시 넣기가 같지 않다: %', r - 'signals'; end if;
  if exists (select 1 from _ca c join public.mfds_member_signal s using (id) where s.created_at <> c.created_at) then
    raise exception '다시 넣었더니 created_at 이 바뀌었다'; end if;
  if (select count(*) from public.mfds_member_signal_target) <> 455 then raise exception '다시 넣었더니 대상이 겹쳤다'; end if;
  -- 같은 내용이면 두 표 모두 쓰기 0(넣기 자동 실행이 mfds_reeval.py 만 바뀌어도 돈다)
  if (select coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0) from pg_stat_xact_user_tables
       where relname in ('mfds_member_signal', 'mfds_member_signal_target')) <> 0 then
    raise exception '같은 자료를 다시 넣었더니 줄을 썼다'; end if;
end $$;

-- 멈춤: 대상 줄이 줄거나, 정본에 없는 시그널이 표에 있거나, 지문이 안 맞으면 아무것도 바꾸지 않는다
do $$
declare
  p jsonb := (select p from pg_temp.payload);
  cut jsonb;
  bad text[] := '{}';
begin
  -- 527 대상 한 줄 빼기
  select jsonb_agg(case when e->'signal'->>'id' = 'mfds-notice:ntc0004:16397'
                        then jsonb_set(e, '{targets}', (e->'targets') - 0) else e end) into cut
    from jsonb_array_elements(p) e;
  begin perform public.mfds_member_signal_load(cut); bad := bad || 'shrink';
  exception when others then if sqlerrm not like '%대상 줄이 준다%' then raise; end if; end;
  -- 카보머 빼기
  select jsonb_agg(e) into cut from jsonb_array_elements(p) e where e->'signal'->>'id' <> 'usp-carbomer-omission';
  begin perform public.mfds_member_signal_load(cut); bad := bad || 'missing';
  exception when others then if sqlerrm not like '%정본에 없는 시그널%' then raise; end if; end;
  -- 지문만 바꾸기(줄 수 같음): 넣은 뒤 다시 센 지문과 달라 멈춘다
  select jsonb_agg(case when e->'signal'->>'id' = 'mfds-notice:ntc0004:16395'
                        then jsonb_set(e, '{signal,fingerprint}', '"0000000000000000"') else e end) into cut
    from jsonb_array_elements(p) e;
  begin perform public.mfds_member_signal_load(cut); bad := bad || 'fingerprint';
  exception when others then if sqlerrm not like '%지문이 정본과 다르다%' then raise; end if; end;
  -- 같은 id 두 번
  begin perform public.mfds_member_signal_load(p || jsonb_build_array(p->0)); bad := bad || 'dup';
  exception when others then if sqlerrm not like '%같은 id%' then raise; end if; end;
  if cardinality(bad) > 0 then raise exception '멈추지 않았다: %', bad; end if;
  if (select count(*) from public.mfds_member_signal_target) <> 455 then raise exception '멈춘 뒤 대상 수가 바뀌었다'; end if;
  if (select fingerprint from public.mfds_member_signal where id = 'mfds-notice:ntc0004:16395') = '0000000000000000' then
    raise exception '멈춘 넣기의 지문이 남았다'; end if;
end $$;

-- 넣기·세기 함수는 서버 열쇠만
do $$ begin
  if has_function_privilege('authenticated', 'public.mfds_member_signal_load(jsonb)', 'execute') then raise exception '넣기 함수가 회원에게 열려 있다'; end if;
  if has_function_privilege('anon', 'public.mfds_member_signal_load(jsonb)', 'execute') then raise exception '넣기 함수 anon'; end if;
  if has_function_privilege('authenticated', 'public.mfds_member_signal_counts()', 'execute') then raise exception '세기 함수가 회원에게 열려 있다'; end if;
  if not has_function_privilege('service_role', 'public.mfds_member_signal_load(jsonb)', 'execute') then raise exception '서버 열쇠로 못 넣는다'; end if;
end $$;

-- 되돌리기 → 다시 적용 → 다시 넣기
\ir ../../web/migrations/rollback/224_member_signal_list_down.sql
do $$ begin
  if to_regclass('public.mfds_member_signal') is not null then raise exception '되돌리기 뒤 표가 남았다'; end if;
  if to_regprocedure('public.mfds_member_signal_load(jsonb)') is not null then raise exception '되돌리기 뒤 넣기 함수가 남았다'; end if;
end $$;
\ir ../../web/migrations/224_member_signal_list.sql
do $$
declare r jsonb := public.mfds_member_signal_load((select p from pg_temp.payload));
begin
  if (select count(*) from public.mfds_member_signal) <> 6 or (select count(*) from public.mfds_member_signal_target) <> 455 then
    raise exception '되돌린 뒤 다시 넣기 수'; end if;
end $$;
select 'ok';
