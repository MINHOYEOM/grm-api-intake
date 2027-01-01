-- 별도 빈 테스트 DB 에서만 실행한다. 239(EMA 니트로사민 허용량 표)를 238 까지 올린 자리에 얹는다. 업체·제품은 지어낸 것이다.
-- 앞부분(표 준비와 221~238)은 238 의 시험을 그대로 쓴다. 그 시험이 끝난 DB 에서 이어 간다.
\set ON_ERROR_STOP on
\ir member_signal_consign_cert_reexam.sql

create temp table q (seq text, name text, firm text, eng text, raw text, codes text[], status text default '정상');
insert into q values
  ('400000001', '단일정', '이엠제약(주)', 'Donepezil Hydrochloride Hydrate', '[M000001]도네페질염산염수화물', '{M000001}', '정상'),
  ('400000002', '복합정', '이엠제약(주)', 'Memantine Hydrochloride/Donepezil Hydrochloride', '[M000001]도네페질염산염수화물|[M000009]메만틴염산염', '{M000001,M000009}', '정상'),
  ('400000003', '취하정', '이엠제약(주)', 'Donepezil Hydrochloride', '[M000001]도네페질염산염수화물', '{M000001}', '취하'),
  ('400000004', '다른성분정', '이엠제약(주)', 'Escitalopram Oxalate', '[M000002]에스시탈로프람옥살산염', '{M000002}', '정상'),
  ('400000005', '주사', '이엠제약(주)', 'Epinephrine Tartrate', '[M000003]에피네프린타르타르산염', '{M000003}', '정상'),
  ('400000006', '모르는말정', '이엠제약(주)', 'Citalopram Newsalt', '[M000004]시탈로프람새염', '{M000004}', '정상'),
  ('400000007', '비오틴정', '이엠제약(주)', 'd-Biotin 1%', '[M000005]비오틴', '{M000005}', '정상'),
  ('400000008', '남의정', '남의이엠(주)', 'Valsartan', '[M000006]발사르탄', '{M000006}', '정상'),
  ('400000009', '복합만정', '이엠제약(주)', 'Sacubitril·Valsartan Sodium Hydrate', '[M000007]사쿠비트릴발사르탄나트륨염수화물', '{M000007}', '정상'),
  ('400000010', '비고정', '이엠제약(주)', 'Diltiazem Hydrochloride', '[M000008]딜티아젬염산염', '{M000008}', '정상');
do $$ begin
  if (public.mfds_permit_upsert((select jsonb_agg(jsonb_build_object('item_seq', seq, 'item_name', name, 'entp_name', firm, 'entp_key', public.mfds_entp_key(firm), 'entp_no', '12',
        'cancel_name', status, 'main_ingr_eng', eng, 'main_ingr_raw', raw, 'main_codes', codes, 'item_permit_date', '2020-01-01', 'content_sha', repeat('b', 64))) from q), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;
insert into public.mfds_ingredient_code (m_code, name_raw, name_norm, group_key)
  select 'M00000' || n, x, x, x from (values (1, '도네페질염산염수화물'), (3, '에피네프린타르타르산염'), (5, '비오틴'), (6, '발사르탄')) v(n, x) on conflict do nothing;
insert into public.mfds_ingredient_key (m_code, name_key, base_key, rule_version) values
  ('M000001', '도네페질염산염수화물', '도네페질', 't'), ('M000003', '에피네프린타르타르산염', '에피네프린', 't'),
  ('M000005', '비오틴', '비오틴', 't'), ('M000006', '발사르탄', '발사르탄', 't') on conflict (m_code) do update set base_key = excluded.base_key;

create or replace function t.items(p_firm text default '이엠제약') returns jsonb language sql as $$ select public.member_signal_list_for(null, p_firm) -> 'items' $$;
create or replace function t.item(p_id text, p_firm text default '이엠제약') returns jsonb language sql as $$
  select i from jsonb_array_elements(t.items(p_firm)) i where i ->> 'id' = p_id $$;
insert into t.snap select 'ema0', public.member_signal_list_for(null, '이엠제약'), null;
\ir ../../web/migrations/239_member_signal_ema_nitrosamine.sql

select t.ok((select array_agg(part) from public.ema_ingr_parts('Anhydrous Paroxetine Hydrochloride/Apixaban Monohydrate(micronized)')) = array['paroxetine hydrochloride', 'apixaban monohydrate micronized'], '성분 나누기');
select t.ok(public.ema_ingr_same('donepezil hydrochloride hydrate', 'donepezil') and public.ema_ingr_same('cyanocobalamin powder 0.1%', 'cyanocobalamin')
        and not public.ema_ingr_same('escitalopram oxalate', 'citalopram') and not public.ema_ingr_same('d-chlorpheniramine maleate', 'chlorpheniramine')
        and not public.ema_ingr_same('citalopram newsalt', 'citalopram') and not public.ema_ingr_same('nicotineX', 'nicotine'), '이름 전체와 염만');
create function t.ema() returns jsonb language sql as $$
  select i from jsonb_array_elements(public.member_signal_list_for(null, '이엠제약') -> 'sources') i where i ->> 'name' like '%EMA%' $$;
select t.ok(t.ema() -> 'ok_at' = 'null' and t.ema() -> 'late' = 'true' and t.items() = (select list -> 'items' from t.snap where label = 'ema0'), '넣기 전에는 줄이 없다');

create function t.doc() returns jsonb language sql as $$ select '{"ref":"EMA/CHMP/1/2026/Rev. 14","date":"2026-10-01","url":"https://www.ema.europa.eu/en/documents/other/x_en.xlsx"}'::jsonb $$;
create function t.row(p_imp text, p_src text, p_names text[], p_ai text, p_ago integer, p_change text default 'listed', p_known boolean default false) returns jsonb language sql as $$
  select jsonb_build_object('sheet', 'nitrosamine', 'impurity', p_imp, 'source', p_src, 'names', p_names, 'known', p_known, 'intake', p_ai, 'note', 'n', 'listed_on', t.day(-p_ago), 'change', p_change, 'listed_raw', 'x') $$;
create temp table e (j jsonb);
insert into e values (t.row('N-imp-a', 'Donepezil', '{donepezil}', '400', 30)), (t.row('N-imp-b', 'Donepezil', '{donepezil}', 'NMI', 30)), (t.row('N-imp-c', 'Adrenaline', '{epinephrine}', '', 30)),
  (t.row('N-imp-d', 'Citalopram', '{citalopram}', '100', 60)), (t.row('N-imp-e', 'D-biotin', '{biotin}', '1500', 90)), (t.row('N-imp-old', 'Donepezil', '{donepezil}', '100', 400)),
  (t.row('N-imp-v', 'Valsartan', '{valsartan}', '100', 120, 'updated') || '{"note":""}'), (t.row('N-imp-note', 'Diltiazem', '{diltiazem}', '100', 45, 'note')), (t.row('N-imp-o', 'Diltiazem', '{diltiazem}', '100', 45, 'other')),
  (t.row('NDMA', '', '{}', '96', 30, p_known => true)), (t.row('N-imp-x', 'Newname', '{newname}', '96', 30)), (t.row('N-imp-y', 'Urapidil', '{urapidil}', '96', 30, p_known => true));
insert into e select t.row('N-fill-' || n, 'Filler', '{filler}', '100', 500, p_known => true) from generate_series(1, 200) n;
create function t.put() returns jsonb language sql as $$ select public.ema_nitrosamine_replace((select jsonb_agg(j order by j ->> 'impurity') from e), t.doc()) $$;

select t.refuses($q$select public.ema_nitrosamine_replace('[]', t.doc())$q$, '줄이 모자란다');
select t.refuses($q$select public.ema_nitrosamine_replace(null, t.doc())$q$, '자료나 문서 번호가 없다');
select t.refuses($q$select public.ema_nitrosamine_replace((select jsonb_agg(j) from e), t.doc() || '{"url":"https://example.com/x"}')$q$, '자료나 문서 번호가 없다');
select t.ok(t.put() = '{"new":212,"rows":212,"changed":0,"removed":0}', '처음 넣음');
select t.ok(t.put() = '{"new":0,"rows":212,"changed":0,"removed":0}', '같으면 쓰지 않는다');
update e set j = j || '{"intake":"1600"}' where j ->> 'impurity' = 'N-imp-e';
delete from e where j ->> 'impurity' = 'N-fill-1';
select t.ok(t.put() = '{"new":0,"rows":211,"changed":1,"removed":1}', '바뀐 줄만');
update public.mfds_permit_sync_state set state = jsonb_set(state, '{last_ok,at}', to_jsonb(now() - interval '10 days')) where job = 'ema_nitrosamine';
select t.refuses($q$select public.ema_nitrosamine_replace((select jsonb_agg(j) from (select j from e order by j ->> 'impurity' desc limit 150) z), t.doc())$q$, '줄이 모자란다');
select t.ok((select count(*) from public.ema_nitrosamine_limit) = 211 and t.ema() -> 'late' = 'true' and t.ema() -> 'ok_at' <> 'null'
        and t.item('ema-nitrosamine:' || t.day(-30)) is not null, '덜 읽은 날은 앞 자료가 남고 확인이 밀린다');
select t.ok(t.put() is not null and t.ema() -> 'late' = 'false' and t.ema() -> 'kinds' = '["limit"]', '다시 읽으면 풀린다');

select t.ok((select jsonb_agg(i ->> 'id' order by i ->> 'id' desc) from jsonb_array_elements(t.items()) i where i ->> 'kind_code' = 'limit')
          = jsonb_build_array('ema-nitrosamine:' || t.day(-30), 'ema-nitrosamine:' || t.day(-90), 'ema-nitrosamine:' || t.day(-120)), '올린 날마다 한 줄. 모르는 염·비고만 고친 줄·12개월 밖은 없다');
select t.ok(t.item('ema-nitrosamine:' || t.day(-30)) #> '{match}' = '{"limit_seqs":["400000001","400000002","400000005"]}', '정상 제품만, 복합제는 성분 하나하나');
select t.ok(t.item('ema-nitrosamine:' || t.day(-30)) @> '{"src":"유럽의약품청(EMA)","ref":false,"title":"유럽 EMA 니트로사민 허용량 표에 오른 성분: 도네페질, 에피네프린","title_en":"Listed in the EMA nitrosamine intake table: donepezil, epinephrine"}', '제목');
select t.ok(jsonb_path_query_array(t.item('ema-nitrosamine:' || t.day(-30)), '$.tables[0].rows[*][*].text') = '["도네페질","N-imp-a","400","n","도네페질","N-imp-b","NMI","n","에피네프린","N-imp-c","값 없음","n"]', '값은 EMA 글 그대로');
select t.ok(jsonb_array_length(t.item('ema-nitrosamine:' || t.day(-30)) #> '{tables,0,head}') = 4 and jsonb_array_length(t.item('ema-nitrosamine:' || t.day(-120)) #> '{tables,0,head}') = 3
        and t.item('ema-nitrosamine:' || t.day(-120)) #> '{tables,0,rows}' = '[[{"text":"발사르탄","text_en":"valsartan"},{"text":"N-imp-v","sub":"허용량을 고침","sub_en":"Intake updated"},{"text":"100"}]]', '비고 칸은 있을 때만, 고친 줄은 고쳤다고');
select t.ok(t.item('ema-nitrosamine:' || t.day(-30)) #>> '{tables,0,rows,2,0,sub}' = 'EMA 표기 Adrenaline' and not (t.item('ema-nitrosamine:' || t.day(-30)) #> '{tables,0,rows,0,0}' ? 'sub'), '표기가 다르면 EMA 표기를 함께');
select t.ok(t.item('ema-nitrosamine:' || t.day(-30)) #> '{via,400000002}' = '["Donepezil Hydrochloride"]', '허가 표기');
select t.ok(t.item('ema-nitrosamine:' || t.day(-30)) #>> '{refs,0,text}' like E'출처: European Medicines Agency\n%Rev. 14' and t.item('ema-nitrosamine:' || t.day(-30)) ->> 'url' like 'https://www.ema.europa.eu/%', '출처 표기');
select t.ok(t.item('ema-nitrosamine:' || t.day(-90)) ->> 'title' like '%: 비오틴' and t.item('ema-nitrosamine:' || t.day(-120)) #> '{match,limit_seqs}' = '["400000009"]', '비오틴과 가운뎃점 복합제');
select t.ok(t.item('ema-nitrosamine:' || t.day(-30), '남의이엠') is null and t.item('ema-nitrosamine:' || t.day(-120), '남의이엠') is not null, '회사마다 자기 제품');
select t.ok((select count(*) from regexp_matches((select string_agg(i::text, '') from jsonb_array_elements(t.items()) i where i ->> 'kind_code' = 'limit'), '해당|초과|조치', 'g')) = 0, '쓰지 않는 말');
select t.ok(jsonb_path_query_array(public.ema_nitrosamine_report(), '$.unread[*].id') = '["date:N-imp-o","source:citalopram","source:newname","word:citalopram newsalt"]', '모르는 것은 이슈로 ' || (public.ema_nitrosamine_report() -> 'unread')::text);

-- 메일: 이어진 제품이 있어도 새 소식이 되지 않는다. 발송 작업의 규칙은 check_member_todos.py 가 본다
insert into public.member_item (user_id, kind, item_key, label, created_at) values ('00000000-0000-0000-0000-0000000000a1', 'company', '이엠제약|12', '이엠제약(주)', now() - interval '7 days');
create temp table mail2 as select * from public.member_alert_inputs();
select t.ok((select count(*) from mail2, jsonb_array_elements(mail2.signals) s where s ->> 'kind_code' = 'limit' and (s -> 'match' ? 'seqs' or s ? 'stages')) = 0, '메일 입력에 제품도 기한도 없다');
drop table t.mail;
create table t.mail as select to_jsonb(mail2) as j from mail2;

select t.ok(not has_table_privilege(r, 'public.ema_nitrosamine_limit', 'select') and not has_table_privilege(r, 'public.ema_nitrosamine_name', 'select'), '표') from unnest(array['anon', 'authenticated']) r;
select t.ok(not has_function_privilege(r, f, 'execute'), '함수') from unnest(array['anon', 'authenticated']) r,
  unnest(array['public.ema_nitrosamine_replace(jsonb, jsonb)', 'public.ema_nitrosamine_report()', 'public.member_signal_ema(text[])', 'public.ema_ingr_parts(text)', 'public.ema_ingr_same(text, text)']) f;
select t.ok(has_function_privilege('service_role', 'public.ema_nitrosamine_replace(jsonb, jsonb)', 'execute') and has_function_privilege('service_role', 'public.ema_nitrosamine_report()', 'execute'), '작업은 부른다');

\ir ../../web/migrations/rollback/239_member_signal_ema_nitrosamine_down.sql
select t.ok((select s.list = public.member_signal_list_for(null, '이엠제약') from t.snap s where label = 'ema0'), '되돌리면 처음과 같다');
select t.ok(to_regclass('public.ema_nitrosamine_limit') is null and to_regprocedure('public.ema_ingr_parts(text)') is null, '남는 것이 없다');
\ir ../../web/migrations/239_member_signal_ema_nitrosamine.sql
select t.ok(t.put() is not null and t.item('ema-nitrosamine:' || t.day(-30)) is not null, '다시 올려도 같다');
\echo '239 확인 끝'
