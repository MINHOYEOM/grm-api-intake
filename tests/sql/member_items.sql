\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 221(회원의 회사·제품·원료·메모)을 실제로 얹어, 다른 회원과 비로그인으로 접근해 본다.
-- 회원·회사·메모는 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
-- 운영과 같은 기본 권한(새 표·함수를 모두에게 연다) — 221 이 스스로 거두는지 본다
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
create schema private;
grant usage on schema private to authenticated;
create schema auth;
grant usage on schema auth to anon, authenticated, service_role;
create table auth.users (id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
insert into auth.users values
  ('00000000-0000-0000-0000-00000000000a'), ('00000000-0000-0000-0000-00000000000b'), ('00000000-0000-0000-0000-00000000000c');

\ir ../../web/migrations/221_member_items.sql

\set a '00000000-0000-0000-0000-00000000000a'
\set b '00000000-0000-0000-0000-00000000000b'
\set c '00000000-0000-0000-0000-00000000000c'

-- 거절돼야 하는 문장. 어떤 오류로 막혔는지까지 보고, 오류 글에 받은 값이 없는지 본다.
create function public.t_denied(p_sql text, p_state text, p_secret text default 'SECRET') returns void language plpgsql as $$
declare st text; msg text; det text; hin text;
begin
  begin execute p_sql;
  exception when others then
    get stacked diagnostics st = returned_sqlstate, msg = message_text, det = pg_exception_detail, hin = pg_exception_hint;
    if st <> p_state then raise exception 'wrong error % (want %) for: % / %', st, p_state, p_sql, msg; end if;
    if position(p_secret in msg || coalesce(det, '') || coalesce(hin, '')) > 0 then
      raise exception 'error text echoes the value: % / %', msg, det; end if;
    return;
  end;
  raise exception 'was allowed: %', p_sql;
end $$;
create function public.t_is(p_got anyelement, p_want anyelement, p_what text) returns void language plpgsql as $$
begin if p_got is distinct from p_want then raise exception '%: got %, want %', p_what, p_got, p_want; end if; end $$;

-- 1. 회원 A 가 담는다
set role authenticated;
select set_config('request.jwt.claim.sub', :'a', false);
select public.t_is(public.member_item_add('[{"kind":"company","key":"가나|101","label":"SECRET 제약"},
  {"kind":"product","key":"200000001","label":"SECRET 정","mark":"added"},{"kind":"product","key":"200000001","label":"SECRET 정","mark":"hidden"},
  {"kind":"ingredient","key":"i-1","label":"SECRET 원료"}]'), 3, 'add');
select public.t_is(public.member_item_add('[{"kind":"company","key":"가나|101","label":"SECRET 제약"}]'), 0, 'add again');
select public.t_is((select mark from public.member_item where kind = 'product'), 'hidden', 'last one in a batch wins');
select public.t_is(public.member_item_add('[{"kind":"product","key":"200000001","label":"SECRET 정","mark":"added"}]'), 1, 'mark changes');
select public.t_is((select mark from public.member_item where kind = 'product'), 'added', 'mark changed');
-- 이름이 같아도 허가번호가 다르면 다른 회사다
select public.t_is(public.member_item_add('[{"kind":"company","key":"가나|102","label":"SECRET 제약"}]'), 1, 'same name, other number');
select public.t_is(public.member_item_remove('company', array['가나|102']), 1, 'remove one');
select public.member_note_set('sig-1', 'open', 'SECRET 메모');
select public.member_note_set('sig-1', 'doing', 'SECRET 메모');
select public.member_note_set('sig-1', 'done', 'SECRET 메모 고침');
select public.t_is(public.member_answer_set('sig-1', array['200000001', '200000002', '200000002'], 'use_grade', 'SECRET'), 2, 'answer many');
select public.t_is(public.member_answer_set('sig-1', array['200000001', '200000002'], 'use_grade', 'SECRET'), 0, 'same answer');
select public.t_is(public.member_answer_set('sig-1', array['200000002'], 'use_grade', '주사용'), 1, 'answer changes');
select public.t_is(public.member_answer_set('sig-1', array['200000001'], 'mismatch', 'SECRET 까닭'), 1, 'mismatch');
select public.t_is(public.member_answer_set('sig-2', array['200000001'], 'use_grade', '경구용'), 1, 'other signal');
select public.t_is(jsonb_array_length(public.member_answer_list('sig-1')), 3, 'answers of one signal');
select public.t_is(jsonb_array_length(public.member_answer_list()), 4, 'all answers');
select public.t_is(public.member_answer_remove('sig-1', array['200000001'], 'mismatch'), 1, 'mismatch undone');
select public.t_is(jsonb_array_length(public.member_item_list()), 3, 'A list');
select public.t_is(public.member_note_list()->0->>'memo', 'SECRET 메모 고침', 'A note');

-- 2. 회원 B 는 A 의 것을 읽지도 바꾸지도 지우지도 못한다(함수로도, 표로 직접도)
select set_config('request.jwt.claim.sub', :'b', false);
select public.t_is(public.member_item_list(), '[]'::jsonb, 'B items');
select public.t_is(public.member_note_list(), '[]'::jsonb, 'B notes');
select public.t_is((select count(*) from public.member_item), 0::bigint, 'B reads table');
select public.t_is((select count(*) from public.member_note), 0::bigint, 'B reads notes');
select public.t_is(public.member_item_remove('company', array['가나|101']), 0, 'B remove');
select public.t_is(public.member_note_remove(array['sig-1']), 0, 'B note remove');
select public.t_is(public.member_answer_list(), '[]'::jsonb, 'B answers');
select public.t_is((select count(*) from public.member_answer), 0::bigint, 'B reads answers');
select public.t_is(public.member_answer_remove('sig-1', array['200000001', '200000002']), 0, 'B answer remove');
with d as (delete from public.member_answer where user_id = :'a' returning 1) select public.t_is((select count(*) from d), 0::bigint, 'B deletes A answer');
with d as (update public.member_answer set answer = 'x' where user_id = :'a' returning 1) select public.t_is((select count(*) from d), 0::bigint, 'B edits A answer');
select public.t_denied(format('insert into public.member_answer (user_id, signal_id, item_seq, question, answer) values (%L, ''s'', ''200000001'', ''q'', ''SECRET'')', :'a'), '42501');
select public.t_denied(format('update public.member_answer set user_id = %L', :'a'), '42501');
select public.t_denied('truncate public.member_answer', '42501');
select public.t_is(public.member_data_clear(), 0, 'B clear');
with d as (delete from public.member_item where user_id = :'a' returning 1) select public.t_is((select count(*) from d), 0::bigint, 'B deletes A');
with d as (delete from public.member_note where user_id = :'a' returning 1) select public.t_is((select count(*) from d), 0::bigint, 'B deletes A note');
with d as (update public.member_note set memo = 'x' where user_id = :'a' returning 1) select public.t_is((select count(*) from d), 0::bigint, 'B edits A note');
select public.t_denied(format('insert into public.member_item (user_id, kind, item_key, label) values (%L, ''company'', ''SECRET'', ''SECRET'')', :'a'), '42501');
select public.t_denied(format('insert into public.member_note (user_id, signal_id, status, memo) values (%L, ''s'', ''open'', ''SECRET'')', :'a'), '42501');
select public.member_note_set('sig-1', 'open', 'B 메모');   -- 같은 시그널에 적어도 A 의 메모는 그대로다
select public.t_denied(format('update public.member_note set user_id = %L', :'a'), '42501');   -- 내 줄을 남에게 넘기지 못한다
with d as (update public.member_item set label = 'x' where user_id = :'a' returning 1) select public.t_is((select count(*) from d), 0::bigint, 'B edits A item');
select public.t_denied(format('update public.member_item set user_id = %L', :'a'), '42501');
select public.t_denied('update public.member_item set item_key = ''x''', '42501');
select public.t_denied('truncate public.member_item', '42501');
select public.t_denied('truncate public.member_note', '42501');

-- 3. 회원 번호가 없는 세션과 비로그인
select set_config('request.jwt.claim.sub', '', false);
select public.t_is(public.member_item_list(), '[]'::jsonb, 'no sub');
select public.t_denied('select public.member_item_add(''[{"kind":"company","key":"k|1","label":"SECRET"}]'')', '42501');
select public.t_denied('select public.member_data_clear()', '42501');
reset role;
set role anon;
select public.t_denied(q, '42501') from unnest(array[
  'select 1 from public.member_item', 'select 1 from public.member_note',
  'insert into public.member_item (user_id, kind, item_key, label) values (gen_random_uuid(), ''company'', ''SECRET'', ''SECRET'')',
  'delete from public.member_item', 'delete from public.member_note', 'truncate public.member_item',
  'select 1 from public.member_answer', 'delete from public.member_answer', 'select public.member_answer_list()',
  'select public.member_answer_set(''s'', array[''200000001''], ''q'', ''SECRET'')', 'select public.member_answer_remove(''s'', array[''200000001''])',
  'select public.member_item_list()', 'select public.member_note_list()', 'select public.member_data_clear()',
  'select public.member_item_add(''[]'')', 'select public.member_item_remove(''company'', array[''k''])',
  'select public.member_note_set(''s'', ''open'', ''SECRET'')', 'select public.member_note_remove(array[''s''])']) q;
reset role;

-- 4. 운영 작업(service_role)은 읽기만. 회원이 쓴 메모와 답은 읽지 못한다
set role service_role;
select public.t_is((select count(*) from public.member_item), 3::bigint, 'service reads');
select public.t_is((select count(*) from public.member_answer), 3::bigint, 'service counts answers');
select public.t_is((select count(*) > 0 from public.member_note), true, 'service counts notes');
-- 주간 백업은 표의 첫 칸으로 행 수를 센다(db_backup_verify.first_columns)
select public.t_is((select bool_and(has_column_privilege('service_role', attrelid, attnum, 'SELECT')) from pg_attribute where attnum = 1 and attrelid in ('public.member_item'::regclass, 'public.member_note'::regclass, 'public.member_answer'::regclass)), true, 'first column readable');
select public.t_is((select count(*) > 0 from (select user_id, signal_id, status, updated_at from public.member_note) x), true, 'service reads note columns');
select public.t_is((select count(*) from (select user_id, signal_id, item_seq, question, updated_at from public.member_answer) x), 3::bigint, 'service reads answer columns');
select public.t_denied(q, '42501') from unnest(array[
  'select memo from public.member_note', 'select * from public.member_note', 'select 1 from public.member_note where memo like ''S%''',
  'select answer from public.member_answer', 'select * from public.member_answer', 'select 1 from public.member_answer where answer like ''S%''']) q;
select public.t_denied(q, '42501') from unnest(array[
  'delete from public.member_answer', 'update public.member_answer set answer = ''x''',
  'delete from public.member_item', 'delete from public.member_note', 'update public.member_note set memo = ''x''',
  'insert into public.member_item (user_id, kind, item_key, label) values (gen_random_uuid(), ''company'', ''SECRET'', ''SECRET'')']) q;
reset role;

-- 5. 틀린 값 — 거절하고, 받은 값을 오류 글에 되돌려 적지 않는다
set role authenticated;
select set_config('request.jwt.claim.sub', :'b', false);
select public.t_denied(format('select public.member_item_add(%L)', v), '22023') from unnest(array[
  '{"kind":"company"}', '[{"kind":"SECRET","key":"k","label":"l"}]', '[{"kind":"company","key":"","label":"SECRET"}]',
  '[{"kind":"company","key":"SECRET|1"}]', '["SECRET"]',
  '[{"kind":"company","key":"SECRET","label":"SECRET"}]', '[{"kind":"company","key":"SECRET|","label":"SECRET"}]',
  '[{"kind":"company","key":"SECRET|1","label":"SECRET","mark":"added"}]',
  '[{"kind":"product","key":"SECRET","label":"SECRET","mark":"added"}]', '[{"kind":"product","key":"200000001","label":"SECRET"}]',
  '[{"kind":"product","key":"200000001","label":"SECRET","mark":"SECRET"}]',
  '[{"kind":"company","key":"' || repeat('k', 200) || '|1","label":"SECRET"}]',
  '[{"kind":"company","key":"SECRET|1","label":"' || repeat('l', 301) || '"}]']) v;
select public.t_denied('select public.member_item_add(null)', '22023');
select public.t_denied('select public.member_note_set(''s'', ''SECRET'', '''')', '22023');
select public.t_denied(q, '22023') from unnest(array[
  'select public.member_answer_set('''', array[''200000001''], ''q'', ''SECRET'')', 'select public.member_answer_set(''s'', array[''SECRET''], ''q'', ''a'')',
  'select public.member_answer_set(''s'', array[]::text[], ''q'', ''SECRET'')', 'select public.member_answer_set(''s'', null, ''q'', ''SECRET'')',
  'select public.member_answer_set(''s'', array[''200000001'', null], ''q'', ''SECRET'')', 'select public.member_answer_set(''s'', array[''200000001''], ''SECRET'', ''a'')',
  'select public.member_answer_set(''s'', array[''200000001''], ''q'', '' '')', 'select public.member_answer_set(''s'', array[''200000001''], ''q'', ''SECRET' || repeat('a', 300) || ''')']) q;
select public.t_denied(format('select public.member_note_set(''s'', ''open'', %L)', 'SECRET' || repeat('m', 2000)), '22023');
-- 표에 직접 넣어 제약에 걸려도 줄 내용이 오류 글에 실리지 않는다
select public.t_denied(format('insert into public.member_note (user_id, signal_id, status, memo) values (%L, ''s2'', ''bad'', ''SECRET'')', :'b'), '23514');
select public.t_denied(format('insert into public.member_item (user_id, kind, item_key, label) values (%L, ''product'', ''200000009'', ''SECRET'')', :'b'), '23514');

-- 6. 상한 — 딱 맞으면 되고 하나 넘으면 통째로 거절한다. 다른 회원 몫과 섞이지 않는다
select set_config('request.jwt.claim.sub', :'c', false);
create function pg_temp.items(k text, n int, start int default 1) returns jsonb language sql as $$
  select jsonb_agg(jsonb_build_object('kind', k, 'label', 'SECRET', 'mark', case k when 'product' then 'hidden' end,
    'key', case k when 'company' then 'SECRET' || g || '|1' when 'product' then (200000000 + g)::text else 'SECRET' || g end)) from generate_series(start, start + n - 1) g $$;
select public.t_is(public.member_item_add(pg_temp.items('company', 5)), 5, 'company cap');
-- 허가번호가 여럿이어도 업체 키가 같으면 한 회사다. 줄 수는 50까지
select public.t_is(public.member_item_add((select jsonb_agg(jsonb_build_object('kind', 'company', 'key', 'SECRET1|' || g, 'label', 'SECRET')) from generate_series(2, 46) g)), 45, 'one company, many numbers');
select public.t_denied('select public.member_item_add(''[{"kind":"company","key":"SECRET1|47","label":"SECRET"}]'')', '54000');
select public.t_is(public.member_item_remove('company', (select array_agg('SECRET1|' || g) from generate_series(2, 46) g)), 45, 'back to five');
select public.t_is(public.member_item_add(pg_temp.items('product', 500)), 500, 'product cap');
select public.t_is(public.member_item_add(pg_temp.items('ingredient', 500)), 500, 'ingredient cap');
select public.t_is(public.member_item_add(pg_temp.items('product', 500)), 0, 'same again at the cap');
select public.t_denied(format('select public.member_item_add(%L)', pg_temp.items(k, 1, 9000)), '54000') from unnest(array['company', 'product', 'ingredient']) k;
select public.t_denied(format('select public.member_item_add(%L)', pg_temp.items('product', 501)), '22023');
insert into public.member_note (user_id, signal_id, status) select auth.uid(), 's' || g, 'open' from generate_series(1, 2000) g;
select public.member_note_set('s1', 'done', '상한에서도 고치기는 된다');
select public.t_denied('select public.member_note_set(''s2001'', ''open'', ''SECRET'')', '54000');
select public.t_is(jsonb_array_length(public.member_item_list()), 1005, 'C list');
insert into public.member_answer (user_id, signal_id, item_seq, question, answer) select auth.uid(), 's' || (g / 2000), (200000000 + g)::text, 'q', 'a' from generate_series(1, 20000) g;
select public.t_denied('select public.member_answer_set(''s'', array[''200000001''], ''q'', ''SECRET'')', '54000');

-- 7. 지우기 — 한꺼번에 지워도 남의 것은 그대로다
select public.t_is(public.member_data_clear(), 23005, 'C clear');
select public.t_is(public.member_answer_list(), '[]'::jsonb, 'C answers empty');
select public.t_is(public.member_item_list(), '[]'::jsonb, 'C empty');
select set_config('request.jwt.claim.sub', :'a', false);
select public.t_is(public.member_item_remove('product', array['200000001', 'none']), 1, 'A remove');
select public.t_is(public.member_note_list()->0->>'memo', 'SECRET 메모 고침', 'A note untouched');
select public.t_is(jsonb_array_length(public.member_answer_list()), 3, 'A answers untouched');
reset role;
delete from auth.users where id = :'a';
select public.t_is((select count(*) from public.member_item where user_id = :'a') + (select count(*) from public.member_note where user_id = :'a') + (select count(*) from public.member_answer where user_id = :'a'), 0::bigint, 'account delete');
select public.t_is((select count(*) from public.member_note where user_id = :'b'), 1::bigint, 'B stays');
-- 지운 계정의 아직 살아 있는 토큰으로 다시 담지 못한다
set role authenticated;
select set_config('request.jwt.claim.sub', :'a', false);
select public.t_denied('select public.member_item_add(''[{"kind":"company","key":"SECRET|1","label":"SECRET"}]'')', '23503');
reset role;

-- 8. 남이 내 이름으로 부를 틈이 없는지: 회원 번호를 받는 인자가 없고, 모두 security invoker 다
select public.t_is((select count(*) from pg_proc where pronamespace = 'public'::regnamespace and proname like 'member\_%'), 10::bigint, 'function count');
select public.t_is((select count(*) from pg_proc where pronamespace = 'public'::regnamespace and proname like 'member\_%'
  and (prosecdef or 'uuid'::regtype::oid = any (proargtypes::oid[]))), 0::bigint, 'invoker, no user argument');

-- 9. 되돌리기
\ir ../../web/migrations/rollback/221_member_items_down.sql
select public.t_is((select count(*) from pg_class where relnamespace = 'public'::regnamespace and relname like 'member\_%') + (select count(*) from pg_proc where pronamespace in ('public'::regnamespace, 'private'::regnamespace) and proname like '%member\_%'), 0::bigint, 'rollback');
\echo member_items ok
