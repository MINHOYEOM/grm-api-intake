-- 별도 테스트 DB 에서만 실행한다. member_signal_own_unplaced.sql 을 끝낸 그 DB(248 까지 올린 자리)에 이어서 부른다 — 사슬을 다시 쌓지 않는다(작업 10분 상한).
-- 251 ⑤: 원료의약품 등록번호 정리 함수와, 248 의 원료 처분 판정이 그 함수를 쓰는지. 다른 줄은 한 글자도 바뀌지 않는다. 업체·문서는 지어낸 것이다.
\set ON_ERROR_STOP on
select t.ok(position('own_unplaced as (' in pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure)) > 0, '248 까지 올린 자리');
create temp table f8 as select unnest(array['홀로제약', '맡김제약', '이웃제약', '영국제약', '가상제약', '예시제조', '무균제약']) as f;

-- 원료 처분 판정: 영문 두 글자 번호만 있는 처분을 하나 더 둔다(248 은 '원료의약품' 이라는 말이 없으면 놓친다)
create temp table d9 (id text, kind text, firm text, scopes text[], title text);
insert into d9 values ('u-api-hp', 'admin-action', '홀로제약(주)', '{other}', '해당 품목 판매업무정지 1개월: 예시추출물[등록번호 제20070504-01-HP-12-10호]');
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json, ingested_at)
  select id, 'MFDS', kind, t.day(-2), '[행정처분] ' || title || ' — ' || firm, firm, 'https://example.test/' || id, '{}', now() - interval '2 days' from d9;
insert into public.findings (finding_id, raw_signal_id, document_id, finding_text, finding_text_ko, finding_language, scope_status, review_status, source, document_type, firm_name)
  select 'f-' || id, id, 'admin-' || id, '원문', '사유', 'KO', 'ok', 'accepted', 'MFDS', kind, firm from d9;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version) select id, kind, firm, scopes, '{}', repeat('1', 64), 't' from d9;

select t.ok(t.reach('u-api-hp') = '["unplaced"]', '251 앞: 영문 두 글자 번호는 원료 처분으로 보지 않는다 ' || t.reach('u-api-hp')::text);
create temp table s9 as select f, public.member_signal_list_for(null, f) as list from f8;
create temp table b9 as select pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure) as d;

\ir ../../web/migrations/251_mfds_quasi_dmf.sql
-- 번호 정리 — 12-31 운영 처분에 실제로 나온 둘레 표기(번호는 지어낸 것)
select t.ok(public.mfds_api_reg_nos(x) = y::text[], '번호 ' || x || ' → ' || public.mfds_api_reg_nos(x)::text) from (values
  ('세파제돈나트륨(제20200825-210-J-723호)', '{20200825-210-J-723}'),
  ('이오파미돌(등록번호: 제20230222-164-I-655-09호)', '{20230222-164-I-655-09}'),
  ('‘프란루카스트’<제20121128-171-I-280-01호>', '{20121128-171-I-280-01}'),
  ('히알루로니다제[원료의약품등록 제20230704-210-J-1516호]', '{20230704-210-J-1516}'),
  ('자하거추출물[등록번호 제20070504-01-HP-12-10호]', '{20070504-01-HP-12-10}'),        -- 영문 두 글자: 248 의 판정이 놓친 꼴
  ('소마토스타틴아세테이트(20171030-90-E-135-03(A))', '{20171030-90-E-135-03}'),        -- (A) 는 번호가 아니다
  ('A(제20151126-117-G-132-08호), B(제20140912-117-G-124-07호), A 다시(제20151126-117-G-132-08호)', '{20140912-117-G-124-07,20151126-117-G-132-08}'),
  ('‘삼화알렌드론산나트륨(원료)’<제47호>, 보노프라잔푸마르산염(수21-26-ND(1))', '{}'),      -- 옛 짧은 번호·수입 번호는 잇지 않는다
  ('120200825-210-J-723', '{}'),                                                          -- 앞에 숫자가 더 붙으면 번호가 아니다
  ('20200825-210-J-723-123호', '{}'),                                                     -- 가지번호가 세 자리면 번호로 보지 않는다(본체만 떼지 않는다)
  ('20100101-1-A-12-345', '{}'),
  ('20100101-1-A-12-34-5', '{}'),                                                         -- 가지번호 뒤에 '-숫자'가 더 남는다
  ('20100101-1-A-12-', '{20100101-1-A-12}'),                                              -- 뒤가 숫자가 아니면 본체
  ('', '{}')) v(x, y);
select t.ok(public.mfds_api_reg_nos(null) = '{}', '빈 글');

select t.ok(position('mfds_api_reg_nos(r.title)' in pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure)) > 0, '판정이 함수를 쓴다');
select t.ok(t.reach('u-api-hp') = '["unplaced", "api"]', '251 뒤: 원료 처분 ' || t.reach('u-api-hp')::text);
select t.ok(t.reach('u-api') = '["unplaced", "api"]' and t.reach('u-api2') = '["unlisted_item", "api"]' and t.reach('u-attach') = '["unplaced"]', '앞의 판정은 그대로');
-- 바뀐 것은 u-api-hp 의 reach 하나뿐이다
select t.ok((select jsonb_agg(i order by n) from jsonb_array_elements(public.member_signal_list_for(null, s9.f) -> 'items') with ordinality x(i, n)
               where i ->> 'id' <> 'mfds-raw:u-api-hp')
            is not distinct from (select jsonb_agg(i order by n) from jsonb_array_elements(s9.list -> 'items') with ordinality x(i, n) where i ->> 'id' <> 'mfds-raw:u-api-hp'),
            '다른 줄은 같다 ' || s9.f) from s9;

-- 두 번 올리기, 되돌리기(248 의 글자 그대로), 다시 올리기
create temp table b10 as select pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure) as d;
\ir ../../web/migrations/251_mfds_quasi_dmf.sql
select t.ok(d = pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure), '두 번 올려도 같다') from b10;
\ir ../../web/migrations/rollback/251_mfds_quasi_dmf_down.sql
select t.ok(d = pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure), '되돌리면 248 의 본문') from b9;
select t.ok(to_regprocedure('public.mfds_api_reg_nos(text)') is null and to_regclass('public.mfds_dmf') is null, '남는 것이 없다');
select t.ok(t.reach('u-api-hp') = '["unplaced"]', '되돌리면 앞의 판정');
\ir ../../web/migrations/251_mfds_quasi_dmf.sql
select t.ok(d = pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure), '다시 올리면 같은 본문') from b10;
\echo '251 ⑤ 확인 끝'
