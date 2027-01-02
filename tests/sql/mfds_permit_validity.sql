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
-- 운영 크기(유효기간 6만 줄, 한 회사 600품목): 기한 줄과 품목 상세가 표 전체를 훑지 않는다(2027-01-01 운영 적용 때 current() 를 거쳐 목록이 9초를 넘겼다)
-- 닫힌 판 하나(판 날짜 = 어제)를 둔다
insert into public.mfds_permit_sync_state (job, state, updated_at) values ('validity', jsonb_build_object('full_on', t.day(1), 'last_ok', now(), 'distinct', 60000), now())
on conflict (job) do update set state = excluded.state, updated_at = excluded.updated_at;
insert into public.mfds_permit_item
select (jsonb_populate_record(null::public.mfds_permit_item, to_jsonb(i) || jsonb_build_object('item_seq', (950000000 + g)::text, 'entp_name', '크기제약', 'entp_key', '크기제약'))).*
  from public.mfds_permit_item i, generate_series(1, 600) g where i.item_seq = '800000001';
insert into public.mfds_permit_validity (item_seq, valid_until, valid_until_raw, renew_due, renew_due_raw, first_seen_on, last_seen_on, content_sha)
select (950000000 + g)::text, t.day(-180 + g % 765)::date + 183, null, t.day(-365 + g % 765)::date, null,
       (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity'),
       (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity'), repeat('c', 64)
  from generate_series(1, 60000) g;
analyze public.mfds_permit_item; analyze public.mfds_permit_validity;
create temp table big_seqs as select (950000000 + g)::text as s from generate_series(1, 600) g;
-- 함수 본문을 그대로 실행 계획으로 본다(인자만 값으로 바꾼다). 옛 본문(current() 를 거침)은 Function Scan 이 나와야 시험이 뜻이 있다
create function t.plan(p_src text) returns text language plpgsql as $$
declare r text; out text := '';
begin
  for r in execute 'explain ' || p_src loop out := out || r || E'\n'; end loop;
  return out;
end $$;
create function t.src(p_fn text, p_arg text, p_val text) returns text language sql as $$
  select replace(prosrc, p_arg, p_val) from pg_proc where oid = p_fn::regprocedure $$;
do $$
declare
  arr text := 'array(select s from big_seqs)';   -- any(array(...)) — '(select array_agg…)' 로 넣으면 any(부분질의)로 읽혀 text = text[] 가 된다
  now_r text := t.src('public.member_signal_renewals(text[])', 'p_seqs', arr);
  old_r text := replace(replace(now_r, 'from public.mfds_permit_validity v', 'from public.mfds_permit_validity_current() v'),
                        $q$and v.last_seen_on >= (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity')$q$, '');
  now_d text := rtrim(btrim(t.src('public.mfds_permit_item_detail(text)', 'p_item_seq', quote_literal('950000300'))), ';');
  t0 timestamptz; ms numeric; n integer;
begin
  if old_r = now_r then raise exception '실패: 옛 본문을 만들지 못했다'; end if;
  if t.plan(old_r) !~ 'Function Scan' then raise exception '실패: 옛 본문에 Function Scan 이 없다 — 시험이 잡지 못한다'; end if;
  if t.plan(now_r) ~ 'Function Scan' then raise exception '실패: 기한 줄이 표 전체를 훑는다%', E'\n' || t.plan(now_r); end if;
  if t.plan(now_d) ~ 'Function Scan' then raise exception '실패: 품목 상세가 표 전체를 훑는다%', E'\n' || t.plan(now_d); end if;
  t0 := clock_timestamp();
  select count(*) into n from public.member_signal_renewals((select array_agg(s) from big_seqs));
  ms := round(extract(epoch from clock_timestamp() - t0) * 1000, 1);
  raise notice '기한 줄(600품목, 유효기간 60,000줄): %ms, 줄 %', ms, n;
  if n < 100 then raise exception '실패: 기한 줄이 너무 적다 %', n; end if;
  if ms > 500 then raise exception '실패: 기한 줄 %ms', ms; end if;
end $$;
select t.ok(public.mfds_permit_item_detail('950000300') -> 'validity' ->> 'renew_due' is not null, '운영 크기에서 상세의 기한');
-- 판 도중: 다음 판이 600품목 중 300품목만 넣고 아직 닫지 않았다 — 기한 줄·품목 상세가 그대로
create temp table mid_before as select oid, obj -> 'match' -> 'seqs' as seqs from public.member_signal_renewals((select array_agg(s) from big_seqs));
select t.ok(public.mfds_permit_validity_upsert((select jsonb_agg(jsonb_build_object('item_seq', v.item_seq, 'valid_until', v.valid_until, 'renew_due', v.renew_due, 'content_sha', v.content_sha))
                                                  from public.mfds_permit_validity v where v.item_seq between '950000001' and '950000300'), t.day(2)::date) ->> 'same' = '300', '판 도중 넣기');
select t.ok((select count(*) from mid_before) > 100
            and not exists (select oid, seqs from mid_before except select oid, obj -> 'match' -> 'seqs' from public.member_signal_renewals((select array_agg(s) from big_seqs)))
            and not exists (select oid, obj -> 'match' -> 'seqs' from public.member_signal_renewals((select array_agg(s) from big_seqs)) except select oid, seqs from mid_before)
            and public.mfds_permit_item_detail('950000100') -> 'validity' is not null and public.mfds_permit_item_detail('950000500') -> 'validity' is not null,
            '판 도중(일부만 오늘 날짜)에도 줄이 그대로');
\echo '245 확인 끝'
