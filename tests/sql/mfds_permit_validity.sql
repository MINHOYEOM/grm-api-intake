-- 별도 빈 테스트 DB 에서만 실행한다. 245(품목허가 유효기간·갱신 신청 기한)를 244 까지 시험한 자리에 얹는다. 업체·제품과 날짜는 지어낸 것이다.
\set ON_ERROR_STOP on
\ir member_signal_gmp_notice.sql

insert into t.snap select 'v0', public.member_signal_list_for(null, '영국제약'), null;
insert into t.snap select 'v0d', public.mfds_permit_item_detail('800000001'), null;
\ir ../../web/migrations/245_mfds_permit_validity.sql

create function t.vsrc() returns jsonb language sql as $$
  select i from jsonb_array_elements(public.member_signal_list_for(null, '영국제약') -> 'sources') i where i ->> 'name' = '식약처 품목 유효기간' $$;
-- 지문은 받기 도구처럼 내용(품목코드 밖의 칸)에서 만든다. 내용이 바뀌면 지문도 바뀐다
create function t.vrow(p_seq text, p_valid integer, p_renew integer, p_vraw text default null, p_rraw text default null) returns jsonb language sql as $$
  select c || jsonb_build_object('item_seq', p_seq, 'content_sha', encode(sha256(convert_to(c::text, 'UTF8')), 'hex'))
    from (select jsonb_build_object('valid_until', t.day(p_valid), 'valid_until_raw', coalesce(p_vraw, t.day(p_valid)),
                                    'renew_due', t.day(p_renew), 'renew_due_raw', coalesce(p_rraw, t.day(p_renew))) as c) x $$;
select t.ok((t.vsrc() ->> 'late')::boolean and t.items('영국제약') = (select list -> 'items' from t.snap where label = 'v0'), '받기 전에는 줄이 그대로, 확인 시각은 밀림');
select t.ok(public.mfds_permit_item_detail('800000001') - 'validity' = (select list from t.snap where label = 'v0d')
            and public.mfds_permit_item_detail('800000001') -> 'validity' = 'null', '상세는 가산');

-- 01 정상 60일 뒤 · 04 정상 30일 지남 · 06 정상 500일 뒤(창 밖) · 05 날짜로 읽히지 않는 글자 · 10 취하 · 11 다른 회사 · 02 01 과 같은 날
create temp table vr (j jsonb);
insert into vr values (t.vrow('800000001', 120, 60)), (t.vrow('800000002', 120, 60)), (t.vrow('800000004', 30, -30)), (t.vrow('800000006', 560, 500)),
  (t.vrow('800000010', 120, 60)), (t.vrow('800000011', 120, 60)),
  (jsonb_build_object('item_seq', '800000005', 'valid_until', null, 'valid_until_raw', '허가일로부터 5년', 'renew_due', null, 'renew_due_raw', ' ', 'content_sha', repeat('b', 64))),
  ('{"item_seq": "가나", "content_sha": "x"}'),
  (t.vrow('800000091', 120, 60)), (t.vrow('800000092', 120, 60)), (t.vrow('800000093', 120, 60));   -- 허가 자료에 없는 품목
select t.ok(public.mfds_permit_validity_upsert((select jsonb_agg(j) from vr), t.day(0)::date) = '{"new": 10, "same": 0, "failed": ["가나"], "changed": 0, "n_failed": 1}', '넣기: 이상한 줄만 뺀다');
select t.ok(not exists (select 1 from public.member_signal_renewals(array['800000001'])), '판을 닫기 전에는 쓰지 않는다');
select t.refuses($q$select public.mfds_permit_validity_finish(t.day(0)::date, 11, 9)$q$, '저장된 품목 10');
select t.refuses($q$select public.mfds_permit_validity_finish(t.day(0)::date, 5, 10)$q$, '받은 수가 이상하다');
select t.ok((public.mfds_permit_validity_finish(t.day(0)::date, 11, 10) ->> 'gone')::int = 0, '판을 닫는다');

select t.ok(t.item('mfds-renew:' || t.day(60), '영국제약') -> 'match' -> 'seqs' = '["800000001", "800000002"]'
            and t.item('mfds-renew:' || t.day(60), '영국제약') -> 'stages' = jsonb_build_array(jsonb_build_object('key', 'renewal', 'due', t.day(60), 'label', '갱신 신청 기한', 'label_en', 'Renewal application deadline'))
            and t.item('mfds-renew:' || t.day(60), '영국제약') -> 'published' = 'null', '같은 날 기한은 한 줄, 정상 제품만');
select t.ok(t.item('mfds-renew:' || t.day(-30), '영국제약') is not null, '지난 기한도 날짜로 남는다');
select t.ok(t.item('mfds-renew:' || t.day(500), '영국제약') is null, '400일 넘는 것은 아직 싣지 않는다');
select t.ok(t.item('mfds-renew:' || t.day(60), '남의영국') -> 'match' -> 'seqs' = '["800000011"]', '다른 회사는 제 제품만');
select t.ok(not (t.vsrc() ->> 'late')::boolean, '닫으면 확인 시각이 오른다');
select t.ok(public.mfds_permit_item_detail('800000005') -> 'validity' = jsonb_build_object('valid_until', null, 'valid_until_raw', '허가일로부터 5년', 'renew_due', null, 'renew_due_raw', null, 'seen_on', t.day(0)), '날짜로 읽히지 않으면 원문 글자만');
select t.ok(public.mfds_permit_item_detail('800000001') -> 'validity' ->> 'valid_until' = t.day(120), '상세에 만료일');

-- 다음 판: 01 의 기한이 바뀌고 04 가 빠진 채로 닫는다 — 04 는 화면에서 빠지고 지우지는 않는다. 너무 적으면 닫지 않는다
select t.ok(public.mfds_permit_validity_upsert(jsonb_build_array(t.vrow('800000001', 120, 90), t.vrow('800000002', 120, 60), t.vrow('800000006', 560, 500),
  t.vrow('800000010', 120, 60), t.vrow('800000011', 120, 60), jsonb_build_object('item_seq', '800000005', 'valid_until_raw', '허가일로부터 5년', 'content_sha', repeat('b', 64)),
  t.vrow('800000091', 120, 60), t.vrow('800000092', 120, 60), t.vrow('800000093', 120, 60)), t.day(1)::date)
  = '{"new": 0, "same": 8, "failed": [], "changed": 1, "n_failed": 0}', '다음 판 넣기');
select t.ok((select renew_due from public.mfds_permit_validity where item_seq = '800000001') = t.day(90)::date
            and (select renew_due from public.mfds_permit_validity where item_seq = '800000002') = t.day(60)::date, '바뀐 줄은 새 값, 그대로인 줄은 그 값');
-- 받은 수(10)가 이번 판에 저장된 품목(9)과 다르면 닫지 않는다. 앞 판의 90%(9) 이상이라 이 검사까지 온다
select t.refuses($q$select public.mfds_permit_validity_finish(t.day(1)::date, 10, 10)$q$, '저장된 품목 9');
select t.ok((public.mfds_permit_validity_finish(t.day(1)::date, 9, 9) ->> 'gone')::int = 1, '빠진 품목은 센다');
select t.ok(t.item('mfds-renew:' || t.day(-30), '영국제약') is null and t.item('mfds-renew:' || t.day(90), '영국제약') -> 'match' -> 'seqs' = '["800000001"]'
            and (select count(*) from public.mfds_permit_validity) = 10, '이번 판에서 본 품목만 쓴다');
select t.refuses($q$select public.mfds_permit_validity_finish(t.day(2)::date, 3, 3)$q$, '앞 판(9)보다 품목이 너무 적다');
select t.ok(public.mfds_permit_validity_upsert('[]', t.day(0)::date) ->> 'n_failed' = '0', '빈 쪽');

-- 권한: 회원(anon·authenticated)은 표와 넣기 함수를 쓰지 못한다
select t.ok(not has_table_privilege('anon', 'public.mfds_permit_validity', 'select') and not has_table_privilege('authenticated', 'public.mfds_permit_validity', 'select')
            and not has_function_privilege('anon', 'public.mfds_permit_validity_upsert(jsonb, date)', 'execute')
            and not has_function_privilege('authenticated', 'public.member_signal_renewals(text[])', 'execute'), '권한');

-- 되돌리고 다시 올리기
insert into t.snap select 'v1', public.member_signal_list_for(null, '영국제약'), null;
\ir ../../web/migrations/rollback/245_mfds_permit_validity_down.sql
select t.ok(t.items('영국제약') = (select list -> 'items' from t.snap where label = 'v0') and public.mfds_permit_item_detail('800000001') = (select list from t.snap where label = 'v0d')
            and to_regclass('public.mfds_permit_validity') is null, '되돌리면 244 그대로');
\ir ../../web/migrations/245_mfds_permit_validity.sql
\ir ../../web/migrations/245_mfds_permit_validity.sql
select t.ok((select count(*) from jsonb_array_elements(public.member_signal_list_for(null, '영국제약') -> 'sources') i where i ->> 'name' = '식약처 품목 유효기간') = 1
            and (length(pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure)) - length(replace(pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure), 'public.member_signal_renewals(', ''))) = length('public.member_signal_renewals('),
            '다시 올려도 한 번만');
\echo '245 확인 끝'
