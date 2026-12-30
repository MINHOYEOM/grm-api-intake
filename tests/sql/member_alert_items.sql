\set ON_ERROR_STOP on
-- 235: 알림 메일 입력(member_alert_inputs)의 signals 줄에 제목·종류·기관·공개일·기한 칸을 더한다. 별도 빈 테스트 DB 에서만 실행한다.
-- 225 + 실제 목록 함수(227)로 쌓은 member_alert_with_list.sql 을 그대로 돌린 뒤 235 을 얹고, 되돌리기까지 본다.
-- 부르는 쪽이 -v up=<225 파일> 을 준다. 회원·회사·시그널은 지어낸 것이다.
\ir member_alert_with_list.sql

select t.fresh() as before235 \gset
select row_to_json(m)::jsonb - 'signals' as rest225 from public.member_alert_inputs() m \gset
-- 225 에서는 '확인함'(done) 을 누른 시그널이 confirmed 로 나온다
insert into public.member_note (user_id, signal_id, status) values (:'u', 'mfds-raw:a-recall', 'done');
select t.eq((select jsonb_array_length(m.confirmed) from public.member_alert_inputs() m), 1, '225 reads the reviewed mark');

\ir ../../web/migrations/235_member_alert_mail_items.sql

-- 값이 없는 칸은 jsonb_strip_nulls 로 빠진다. 목록과 견줄 때 빠진 칸은 null 로 본다.
create function t.v(j jsonb, k text) returns jsonb language sql immutable as $$ select coalesce(j -> k, 'null'::jsonb) $$;
select t.eq((select count(*) from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s where s ? 'title'),
  (select count(*) from jsonb_array_elements(public.member_signal_list_for(:'u') -> 'items') i where t.v(i, 'title') <> 'null'::jsonb),
  'every listed title reaches the mail input');
select t.eq((select count(*) from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s
  join jsonb_array_elements(public.member_signal_list_for(:'u') -> 'items') i on i ->> 'id' = s ->> 'id'
  where (select bool_or(t.v(s, k) is distinct from t.v(i, k)) from unnest(array['title', 'title_en', 'kind', 'kind_en', 'src', 'src_en', 'published', 'due']) k)),
  0::bigint, 'the added fields are the list values as they are');
-- 해당 제품: 코드로 이은 회수에는 그 회사 제품 이름과 수, 회사 단위 처분·이름 없는 회수에는 없다
select t.eq((select s -> 'products' from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s where s ->> 'id' = 'mfds-raw:a-recall'),
  jsonb_build_object('name', '가상주', 'n', 1), 'the product line of a recall linked by code');
select t.eq((select count(*) from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s
  where s ->> 'id' in ('mfds-raw:a-firm', 'mfds-raw:a-unlisted', 'mfds-raw:a-insp') and s ? 'products'), 0::bigint, 'no product line without a linked product');
-- 원료 규제의 해당 제품: 화면 judge 와 같은 답(공용 시험 자료 — web/tests/test_member_company.py 가 화면 쪽을 같은 자료로 본다)
\set cases `cat tests/member_ingr_match_cases.json`
select t.eq((select string_agg(c ->> 'why', ', ') from jsonb_array_elements((:'cases')::jsonb -> 'cases') c
  where public.member_ingr_hit(case when jsonb_typeof(c -> 'match') = 'string' then (:'cases')::jsonb -> (c ->> 'match') else c -> 'match' end,
                               c ->> 'main', c ->> 'ingr') is distinct from (c -> 'hit')::boolean), null::text, 'ingredient rule agrees with the screen');
-- 카보머 규칙은 등급을 묻는다 → 해당 원료를 쓰는 제품(uses), 이름 하나와 수
select t.eq((select (s -> 'products') || jsonb_build_object('uses', s -> 'uses') from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s
  where s -> 'match' ? 'families'), jsonb_build_object('name', '가상주', 'n', 1, 'uses', true), 'the product line of an ingredient rule');
-- 줄기 글자는 들었지만 판정은 해당이 아닌 원료(카보머코폴리머 — 삭제 공지 각조가 아님)면 소식 줄은 있고 n 0
--   — 발송 작업이 보내지 않는다(tests/test_member_alert_service.py)
reset role;
update public.mfds_permit_item set ingr_raw = '[M000009]카보머코폴리머' where item_seq = '198500227';
select t.eq((select s -> 'products' from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s where s -> 'match' ? 'families'),
  jsonb_build_object('n', 0), 'no product uses the ingredient');
-- 줄기 글자조차 없는 원료(정제수)면 목록(member_signal_list_for)에서 이미 빠져 소식 줄이 없다
update public.mfds_permit_item set ingr_raw = '[M000009]정제수' where item_seq = '198500227';
select t.eq((select count(*) from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s where s -> 'match' ? 'families'),
  0::bigint, 'no line when no stem is in the ingredients');
update public.mfds_permit_item set ingr_raw = '[M000001]카보머940' where item_seq = '198500227';
select t.eq(t.fresh(), :'before235', 'what counts as new is unchanged');
select t.eq((select (row_to_json(m)::jsonb - 'signals' - 'confirmed') from public.member_alert_inputs() m), (:'rest225'::jsonb - 'confirmed'), 'other columns unchanged');
select t.eq((select m.confirmed from public.member_alert_inputs() m), '[]'::jsonb, 'the reviewed mark is no longer read');
select t.eq((select count(*) from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s where s ? 'stages'),
  (select count(*) from jsonb_array_elements(public.member_signal_list_for(:'u') -> 'items') i where i ? 'stages'), 'deadlines stay');
select t.eq(has_function_privilege('authenticated', 'public.member_alert_inputs(uuid, integer)', 'execute'), false, 'members cannot call it');
select t.eq(has_function_privilege('anon', 'public.member_alert_inputs(uuid, integer)', 'execute'), false, 'anon cannot call it');
select t.eq(has_function_privilege('service_role', 'public.member_alert_inputs(uuid, integer)', 'execute'), true, 'the mail job can');

\ir ../../web/migrations/rollback/235_member_alert_mail_items_down.sql
select t.eq((select count(*) from public.member_alert_inputs() m, jsonb_array_elements(m.signals) s where s ? 'title' or s ? 'src'), 0::bigint, 'rollback drops the added fields');
select t.eq((select jsonb_array_length(m.confirmed) from public.member_alert_inputs() m), 1, 'rollback reads the mark again');
select t.eq(has_function_privilege('authenticated', 'public.member_alert_inputs(uuid, integer)', 'execute'), false, 'rollback keeps members out');
\echo member_alert_items ok
