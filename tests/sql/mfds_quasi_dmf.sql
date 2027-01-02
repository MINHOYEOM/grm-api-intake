\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 222(허가 자료) 위에 253(의약외품·DMF 저장층)을 얹는다. 업체·제품·원료는 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
-- 운영과 같은 기본 권한(새 표·함수를 모두에게 연다) — 253 이 스스로 거두는지 본다
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
\ir ../../web/migrations/222_mfds_permit_store.sql

create schema t;
create function t.ok(p boolean, p_what text) returns void language plpgsql as $$
begin
  if p is not true then raise exception '실패: %', p_what; end if;
end $$;
create function t.refuses(p_sql text, p_why text) returns void language plpgsql as $$
begin
  execute p_sql;
  raise exception '멈추지 않음: %', p_why;
exception when others then
  if sqlerrm like '멈추지 않음:%' then raise; end if;
  if position(p_why in sqlerrm) = 0 then raise exception '다른 까닭으로 멈춤: % (기대 %)', sqlerrm, p_why; end if;
end $$;
create function t.sha(p jsonb) returns text language sql immutable as $$ select encode(sha256(convert_to(p::text, 'UTF8')), 'hex') $$;
create function t.q(p_seq text, p_name text, p_firm text, p_no text, p_cancel text default '정상') returns jsonb language sql as $$
  select c || jsonb_build_object('item_seq', p_seq, 'content_sha', t.sha(c))
    from (select jsonb_build_object('item_name', p_name, 'entp_name', p_firm, 'entp_no', p_no, 'cancel_name', p_cancel,
                                    'item_permit_date', '2020-01-02', 'class_no', '32100', 'class_name', '치약제') as c) x $$;
create function t.d(p_no text, p_applicant text, p_ingr text, p_reg text) returns jsonb language sql as $$
  select c || jsonb_build_object('dmf_no', p_no, 'content_sha', t.sha(c))
    from (select jsonb_build_object('applicant_raw', p_applicant, 'ingr_name', p_ingr, 'maker_name', 'Fictional Plant', 'maker_country', '인도',
                                    'reg_date', p_reg, 'reg_date_raw', replace(p_reg, '-', '')) as c) x $$;

\ir ../../web/migrations/253_mfds_quasi_dmf.sql

-- 의약품 허가 표는 그대로다(253 은 새 표·새 함수만. 목록 함수가 없는 이 DB 에서 ⑤ 는 건너뛴다)
select t.ok(not exists (select 1 from public.mfds_permit_item), '의약품 표에 섞지 않는다');

-- 판을 닫기 전에는 화면이 쓰지 않는다(빈 목록 = 지금 화면 그대로)
select t.ok(public.mfds_quasi_item_upsert(jsonb_build_array(
  t.q('900000001', '가상치약', '(주)가상생활', '0001'), t.q('900000002', '가상가글', '(주)가상생활', '0001'),
  t.q('900000003', '가상마스크', '(주)가상생활', '0001', '취하'), t.q('900000004', '남의치약', '남의회사', '0009'),
  jsonb_build_object('item_seq', '900000005', 'item_name', '', 'entp_name', '빈이름', 'content_sha', repeat('c', 64)),
  jsonb_build_object('item_seq', 'ABC', 'item_name', '이상', 'entp_name', '이상', 'content_sha', repeat('c', 64)),
  t.q('900000001', '가상치약', '(주)가상생활', '0001'),                                            -- 내용까지 같은 줄은 하나로
  t.q('900000006', '갈린치약', '(주)가상생활', '0001'), t.q('900000006', '갈린치약2', '(주)가상생활', '0001')), current_date)   -- 내용이 다른 같은 코드
  = '{"new": 4, "same": 0, "failed": ["900000005", "ABC", "900000006"], "changed": 0, "n_failed": 3, "duplicates": ["900000006"]}', '의약외품 넣기: 이상한 줄만 뺀다, 내용이 다른 중복은 고르지 않고 알린다');
select t.ok(not exists (select 1 from public.mfds_quasi_item where item_seq = '900000006'), '갈린 중복은 저장하지 않는다');
select t.ok((public.mfds_quasi_items_for_firm(public.mfds_entp_key('(주)가상생활')) ->> 'total')::int = 0, '판을 닫기 전에는 쓰지 않는다');
select t.refuses($q$select public.mfds_quasi_dmf_finish('quasi', current_date, 4, 5)$q$, '받은 수가 이상하다');
select t.refuses($q$select public.mfds_quasi_dmf_finish('quasi', current_date, 5, 5)$q$, '저장된 줄 4');
select t.refuses($q$select public.mfds_quasi_dmf_finish('nope', current_date, 5, 5)$q$, '알 수 없는 판');
select t.ok((public.mfds_quasi_dmf_finish('quasi', current_date, 6, 4) ->> 'gone')::int = 0, '판을 닫는다');

-- 한 회사의 의약외품: 업체 키가 같은 것만, 정상이 앞, 줄마다 kind 'quasi', 의약품 목록과 같은 칸 이름
select t.ok(public.mfds_quasi_items_for_firm(public.mfds_entp_key('가상생활')) -> 'items' @> '[{"kind": "quasi", "item_seq": "900000002", "cancel_name": "정상"}]'
            and (public.mfds_quasi_items_for_firm(public.mfds_entp_key('가상생활')) ->> 'total')::int = 3
            and public.mfds_quasi_items_for_firm(public.mfds_entp_key('가상생활')) -> 'items' -> 2 ->> 'item_seq' = '900000003', '회사의 의약외품');
select t.ok((public.mfds_quasi_items_for_firm(public.mfds_entp_key('가상생활'), null, 1, 0) ->> 'active')::int = 2
            and jsonb_array_length(public.mfds_quasi_items_for_firm(public.mfds_entp_key('가상생활'), null, 1, 0) -> 'items') = 1, '나눠 받아도 정상 수는 전체');
select t.ok((public.mfds_quasi_items_for_firm(public.mfds_entp_key('가상생활'), '0002') ->> 'total')::int = 0, '업체번호가 다르면 빠진다');
select t.ok((public.mfds_quasi_items_for_firm(null, '0009') ->> 'total')::int = 1, '업체번호만으로도 찾는다');
select t.ok((public.mfds_quasi_items_for_firm('없는회사') ->> 'total')::int = 0 and public.mfds_quasi_items_for_firm('없는회사') -> 'items' = '[]', '의약외품이 없는 회사는 빈 목록');
select t.ok(public.mfds_quasi_item_detail('900000001') ->> 'class_name' = '치약제' and public.mfds_quasi_item_detail('900000001') ->> 'kind' = 'quasi', '상세');
select t.ok(public.mfds_quasi_item_detail('999999999') is null, '없는 품목');

-- 다음 판: 02 이름이 바뀌고 04 가 빠진다 — 04 는 화면에서 빠지고 지우지는 않는다. 너무 적으면 닫지 않는다
select t.ok(public.mfds_quasi_item_upsert(jsonb_build_array(t.q('900000001', '가상치약', '(주)가상생활', '0001'),
  t.q('900000002', '가상가글액', '(주)가상생활', '0001'), t.q('900000003', '가상마스크', '(주)가상생활', '0001', '취하')), current_date + 1)
  = '{"new": 0, "same": 2, "failed": [], "changed": 1, "n_failed": 0, "duplicates": []}', '다음 판 넣기');
select t.refuses($q$select public.mfds_quasi_dmf_finish('quasi', current_date + 1, 3, 3)$q$, '앞 판(4)보다 너무 적다');
select t.ok((select item_name from public.mfds_quasi_item where item_seq = '900000002') = '가상가글액', '바뀐 줄은 새 값');

-- DMF: 신청인의 업체 키가 정확히 같은 것만. 부분 일치·대리인 표기는 잇지 않는다
select t.ok(public.mfds_dmf_upsert(jsonb_build_array(
  t.d('DMF-1', '(주)가상생활', '가상성분가', '2024-05-01'), t.d('DMF-2', '가상생활 주식회사', '가상성분나', '2025-03-01'),
  t.d('DMF-3', '가상생활바이오(주)', '가상성분다', '2025-06-01'), t.d('DMF-4', '(주)대리상사 (가상생활 대리)', '가상성분라', '2025-07-01'),
  jsonb_build_object('dmf_no', ' ', 'applicant_raw', '빈번호', 'content_sha', repeat('d', 64)),
  t.d('DMF-5', '(주)가상생활', '가상성분마', '2025-08-01'), t.d('DMF-5', '(주)가상생활', '가상성분마', '2025-08-02')), current_date)   -- 한 번호에 두 줄
  = '{"new": 4, "same": 0, "failed": ["", "DMF-5"], "changed": 0, "n_failed": 2, "duplicates": ["DMF-5"]}', 'DMF 넣기: 한 번호에 내용이 다른 줄은 알린다');
select t.ok((public.mfds_dmf_for_firm(public.mfds_entp_key('가상생활')) ->> 'total')::int = 0, 'DMF 판을 닫기 전에는 쓰지 않는다');
select t.ok((public.mfds_quasi_dmf_finish('dmf', current_date, 4, 4) ->> 'distinct')::int = 4, 'DMF 판 닫기');
select t.ok(public.mfds_entp_key('(주)가상생활') = public.mfds_entp_key('가상생활 주식회사'), '법인 표기만 다른 신청인은 같은 회사');
select t.ok((select jsonb_agg(e ->> 'dmf_no') from jsonb_array_elements(public.mfds_dmf_for_firm(public.mfds_entp_key('가상생활')) -> 'items') e) = '["DMF-2", "DMF-1"]',
            '같은 회사만, 등록일 최근 순 — 이름이 비슷한 회사·대리인은 빠진다');
select t.ok((select jsonb_agg(e ->> 'dmf_no') from jsonb_array_elements(public.mfds_dmf_for_firm(public.mfds_entp_key('가상생활'), 1, 1) -> 'items') e) = '["DMF-1"]'
            and (public.mfds_dmf_for_firm(public.mfds_entp_key('가상생활'), 1, 1) ->> 'total')::int = 2, 'DMF 도 나눠 받는다');
select t.ok(public.mfds_dmf_for_firm(public.mfds_entp_key('가상생활')) -> 'items' -> 0 ?& array['dmf_no', 'ingr_name', 'maker_name', 'maker_country', 'reg_date']
            and not (public.mfds_dmf_for_firm(public.mfds_entp_key('가상생활')) -> 'items' -> 0 ? 'applicant_raw'), '칸 다섯');

-- 권한: 표는 회원이 못 읽고, 넣기·닫기는 service_role 만. 화면 읽기는 로그인한 회원
select t.ok(not has_table_privilege('anon', 'public.mfds_quasi_item', 'select') and not has_table_privilege('authenticated', 'public.mfds_dmf', 'select')
            and not has_function_privilege('authenticated', 'public.mfds_quasi_item_upsert(jsonb, date)', 'execute')
            and not has_function_privilege('anon', 'public.mfds_quasi_dmf_finish(text, date, integer, integer)', 'execute')
            and not has_function_privilege('anon', 'public.mfds_quasi_items_for_firm(text, text, integer, integer)', 'execute')
            and has_function_privilege('authenticated', 'public.mfds_quasi_items_for_firm(text, text, integer, integer)', 'execute')
            and has_function_privilege('authenticated', 'public.mfds_dmf_for_firm(text, integer, integer)', 'execute'), '권한');

-- 저장 계정(service_role)으로 실제로 넣고·고치고·판을 닫는다. 색인·제약이 부르는 함수나 표 권한이 빠지면 여기서 42501 로 멈춘다(247 색인, 2027-01-01 38품목)
select jsonb_build_array(t.q('900000001', '가상치약 새이름', '(주)가상생활', '0001'), t.q('900000009', '새치약', '(주)가상생활', '0001'))::text as q_rows,
       jsonb_build_array(t.d('DMF-9', '(주)가상생활', '새성분', '2025-01-01'))::text as d_rows \gset
begin;
set local role service_role;
select public.mfds_quasi_item_upsert(:'q_rows'::jsonb, current_date) ->> 'n_failed' as q_failed,
       public.mfds_dmf_upsert(:'d_rows'::jsonb, current_date) ->> 'n_failed' as d_failed \gset
update public.mfds_quasi_item set item_name = item_name || ' ', content_sha = repeat('d', 64) where item_seq = '900000002';
update public.mfds_dmf set ingr_name = ingr_name || ' ' where dmf_no = 'DMF-9';
update public.mfds_quasi_item set last_seen_on = current_date; update public.mfds_dmf set last_seen_on = current_date;   -- 판 전체를 오늘 본 것으로(앞 판보다 적다고 멈추지 않게)
select (select count(*) from public.mfds_quasi_item where last_seen_on = current_date) as q_seen,
       (select count(*) from public.mfds_dmf where last_seen_on = current_date) as d_seen \gset
select public.mfds_quasi_dmf_finish('quasi', current_date, :q_seen, :q_seen) ->> 'distinct' as q_fin,
       public.mfds_quasi_dmf_finish('dmf', current_date, :d_seen, :d_seen) ->> 'distinct' as d_fin \gset
select length(public.mfds_quasi_items_for_firm(public.mfds_entp_key('가상생활'))::text) > 0 and length(public.mfds_dmf_for_firm(public.mfds_entp_key('가상생활'))::text) > 0 as s_read \gset
rollback;
select t.ok(:'q_failed' = '0' and :'d_failed' = '0' and :'q_fin' = :'q_seen' and :'d_fin' = :'d_seen' and :'s_read', '저장 계정으로 넣기·고치기·판 닫기·읽기');
-- 253 표의 색인·제약이 부르는 함수는 모두 저장 계정이 실행할 수 있다(지금은 열 색인·정규식 검사뿐이라 부르는 함수가 없다. 뒤에 함수 색인을 더해도 걸리게)
select t.ok(not exists (select 1 from pg_depend d
  join pg_class c on d.classid = 'pg_class'::regclass and c.oid = d.objid
  join pg_index i on i.indexrelid = c.oid
  where i.indrelid in ('public.mfds_quasi_item'::regclass, 'public.mfds_dmf'::regclass) and d.refclassid = 'pg_proc'::regclass
    and not has_function_privilege('service_role', d.refobjid, 'execute'))
  and not exists (select 1 from pg_depend d join pg_constraint k on d.classid = 'pg_constraint'::regclass and k.oid = d.objid
  where k.conrelid in ('public.mfds_quasi_item'::regclass, 'public.mfds_dmf'::regclass) and d.refclassid = 'pg_proc'::regclass
    and not has_function_privilege('service_role', d.refobjid, 'execute')), '색인·제약이 부르는 함수는 저장 계정이 실행할 수 있다');

-- 두 번 올려도 같다, 되돌리면 표·함수·판 상태가 사라진다
\ir ../../web/migrations/253_mfds_quasi_dmf.sql
select t.ok((select count(*) from public.mfds_quasi_item) = 4 and (select count(*) from public.mfds_dmf) = 4, '두 번 올려도 자료가 남는다');
\ir ../../web/migrations/rollback/253_mfds_quasi_dmf_down.sql
select t.ok(to_regclass('public.mfds_quasi_item') is null and to_regclass('public.mfds_dmf') is null
            and to_regprocedure('public.mfds_quasi_items_for_firm(text, text, integer, integer)') is null
            and not exists (select 1 from public.mfds_permit_sync_state where job in ('quasi', 'dmf')), '되돌리기');
\echo '253 확인 끝'
