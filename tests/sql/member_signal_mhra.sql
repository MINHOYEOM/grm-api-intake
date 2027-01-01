-- 별도 빈 테스트 DB 에서만 실행한다. 243(영국 MHRA 안전성 안내)을 242 까지 시험한 자리에 얹는다. 업체·제품과 안내 내용은 지어낸 것이다.
\set ON_ERROR_STOP on
\ir member_signal_ema_signal.sql

create temp table q6 (seq text, name text, eng text, atc text, firm text default '영국제약(주)', status text default '정상');
insert into q6 (seq, name, eng, atc) values
  ('800000001', '코정', 'Nosedrug Hydrochloride', 'R01AA07'),
  ('800000002', '코나잘스프레이', 'Dexpanthenol/Nosedrug Hydrochloride', null),
  ('800000003', '눈점안액', 'Nosedrug Hydrochloride', 'S01GA01'),
  ('800000004', '넓은정', 'Widedrug Maleate', 'A03FA03'),
  ('800000005', '넓은복합정', 'Acetaminophen/Widedrug Maleate', null),
  ('800000006', '단일정', 'Onlydrug', 'G04CB02'),
  ('800000007', '허용복합캡슐', 'Onlydrug/Tamsulosin Hydrochloride', 'G04CA52'),
  ('800000008', '다른복합정', 'Onlydrug/Tadalafil', null),
  ('800000009', '단일스프레이', 'Onlydrug', 'D11AX10');
insert into q6 values ('800000010', '취하정', 'Widedrug Maleate', null, '영국제약(주)', '취하'), ('800000011', '남의정', 'Widedrug', null, '남의영국(주)', '정상');
do $$ begin
  if (public.mfds_permit_upsert((select jsonb_agg(jsonb_build_object('item_seq', seq, 'item_name', name, 'entp_name', firm, 'entp_key', public.mfds_entp_key(firm), 'entp_no', '16', 'atc_code', atc,
        'cancel_name', status, 'main_ingr_eng', eng, 'main_ingr_raw', '[M0008' || right(seq, 2) || ']' || eng, 'main_codes', array['M0008' || right(seq, 2)],
        'item_permit_date', '2020-01-01', 'content_sha', repeat('e', 64))) from q6), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;
select t.ok((select count(*) from public.mfds_permit_item where item_seq = '800000003' and atc_code = 'S01GA01') = 1, 'ATC 코드가 들어갔다');
select t.puts();
insert into t.snap select 'uk0', public.member_signal_list_for(null, '영국제약'), null;
insert into t.snap select 'uk1', public.member_signal_list_for(null, '신호제약'), null;
\ir ../../web/migrations/243_member_signal_mhra.sql

create function t.uk(p_id text, p_firm text default '영국제약') returns jsonb language sql as $$ select t.item('mhra:' || p_id, p_firm) $$;
create function t.uksrc() returns jsonb language sql as $$
  select i from jsonb_array_elements(public.member_signal_list_for(null, '영국제약') -> 'sources') i where i ->> 'name' = '영국 MHRA 안전성 안내' $$;
select t.ok(t.uksrc() -> 'late' = 'true' and t.items('영국제약') = (select list -> 'items' from t.snap where label = 'uk0') and t.items('신호제약') = (select list -> 'items' from t.snap where label = 'uk1'), '넣기 전에는 그대로');

create function t.dsu(p_id text, p_names text[], p_ago integer, p_facts jsonb default '{}') returns jsonb language sql as $$
  select jsonb_build_object('id', 'mhra:' || p_id, 'published', t.day(-p_ago), 'names', p_names, 'ko', '국문 ' || p_id, 'facts', jsonb_build_object('url', 'https://www.gov.uk/drug-safety-update/' || p_id,
    'title', 'Title ' || p_id, 'substance', 'Name ' || p_id, 'lines', '[["제품","Product","안내","Advice"]]'::jsonb, 'only', null, 'joins', null) || p_facts) $$;
create temp table s6 (j jsonb);
insert into s6 values
  (t.dsu('nose', '{nosedrug}', 30, '{"only":"^R01|나잘|비강|점비"}')),
  (t.dsu('wide', '{widedrug}', 20, '{"lines":[["첫째","First","안내1","Advice 1"],["둘째","Second","안내2","Advice 2"]]}')),
  (t.dsu('only', '{onlydrug}', 20, '{"only":"^(?!.*(스프레이)).*\\|(Onlydrug(/Tamsulosin[^/|]*)?|Tamsulosin[^/|]*/Onlydrug)$"}')),
  (t.dsu('wide-again', '{widedrug}', 10)),
  (t.dsu('old', '{widedrug}', 400)),
  (t.dsu('same', '{cefazolin}', 5, '{"joins":"20001@2026-01","lines":[]}'));
create function t.putu(p_complete boolean default true) returns jsonb language sql as $$ select public.mhra_signal_replace((select jsonb_agg(j) from s6), p_complete) $$;

select t.refuses($q$select public.mhra_signal_replace('[]', true)$q$, '자료가 없거나');
select t.refuses($q$select public.mhra_signal_replace((select jsonb_agg(jsonb_set(j, '{facts,url}', '"https://example.com/x"')) from s6), true)$q$, '자료가 없거나');
select t.refuses($q$select public.mhra_signal_replace((select jsonb_agg(jsonb_set(j, '{facts,lines}', '[]')) from s6), true)$q$, '자료가 없거나');
select t.ok(t.putu() = '{"mhra:nose":[2,1],"mhra:wide":[3,2],"mhra:only":[2,1],"mhra:wide-again":[3,2],"mhra:old":[3,2],"mhra:same":[4,2]}', '이은 수 ' || t.putu()::text);

select t.ok((select jsonb_agg(i ->> 'id' order by i ->> 'id') from jsonb_array_elements(t.items('영국제약')) i where i ->> 'kind_code' = 'limit')
          = '["mhra:nose","mhra:only","mhra:wide","mhra:wide-again"]', '12개월 밖은 없고, 권고가 다르면 줄도 따로');
select t.ok(t.uk('nose') #> '{match,limit_seqs}' = '["800000001","800000002"]', '코에 쓰는 것만. 점안액은 빠지고 코에 쓰는 복합제는 든다');
select t.ok(t.uk('wide') #> '{match,limit_seqs}' = '["800000004","800000005"]' and t.uk('wide', '남의영국') #> '{match,limit_seqs}' = '["800000011"]', '정상 제품만, 회사마다 자기 제품');
select t.ok(t.uk('only') #> '{match,limit_seqs}' = '["800000006","800000007"]', '글에 적힌 복합제만. 뿌리는 제품은 빠진다');
select t.ok(t.uk('wide') @> '{"title":"영국 MHRA 안전성 안내: 국문 wide","title_en":"MHRA safety advice: Name wide","kind":"참고 규제","ref":false}'
        and jsonb_path_query_array(t.uk('wide'), '$.tables[0].rows[*][*].text') = '["첫째","안내1","둘째","안내2"]' and jsonb_path_query_array(t.uk('wide'), '$.tables[0].rows[*][*].text_en') = '["First","Advice 1","Second","Advice 2"]', '제목과 표');
select t.ok(t.uk('wide') #>> '{refs,0,text}' = E'출처: MHRA Drug Safety Update\nTitle wide\nContains public sector information licensed under the Open Government Licence v3.0.'
        and t.uk('wide') #>> '{refs,0,url}' = 'https://www.gov.uk/drug-safety-update/wide' and t.uk('wide') ->> 'published' = t.day(-20)::text, '출처와 이용 조건');
select t.ok(not (t.uk('wide') ?| array['due', 'stages', 'steps', 'asks', 'added_at']) and not (t.uk('wide') -> 'match' ? 'seqs'), '기한 칸도 들어온 날도 없다');

-- 같은 권고는 새 줄이 아니라 EMA 줄의 근거에 더해진다. EMA 줄의 나머지는 그대로다
select t.ok(jsonb_array_length(t.sig('20001@2026-01') -> 'refs') = 2 and t.sig('20001@2026-01') #>> '{refs,1,url}' = 'https://www.gov.uk/drug-safety-update/same'
        and t.sig('20001@2026-01') - 'refs' = (select i - 'refs' from t.snap s, jsonb_array_elements(s.list -> 'items') i where s.label = 'uk1' and i ->> 'id' = 'ema-signal:20001@2026-01')
        and t.uk('same', '신호제약') is null, 'EMA 줄의 근거');
select t.ok((select jsonb_agg(i order by n) from jsonb_array_elements(t.items('신호제약')) with ordinality x(i, n) where i ->> 'id' <> 'ema-signal:20001@2026-01')
          = (select jsonb_agg(i order by n) from t.snap s, jsonb_array_elements(s.list -> 'items') with ordinality x(i, n) where s.label = 'uk1' and i ->> 'id' <> 'ema-signal:20001@2026-01'), '다른 줄은 그대로');

-- EMA 쪽 함수는 영국 줄을 싣지도 지우지도 않는다
select t.ok(t.puts() is not null and (select count(*) from public.ema_signal where id like 'mhra:%') = 6 and not exists (select 1 from jsonb_array_elements(t.items('영국제약')) i where i ->> 'id' like 'ema-signal:mhra%'), 'EMA 자료를 다시 넣어도 그대로');
select t.ok(t.uksrc() -> 'late' = 'false', '확인');
update public.mfds_permit_sync_state set state = jsonb_set(state, '{last_ok,at}', to_jsonb(now() - interval '10 days')) where job = 'mhra_signal';
select t.ok(t.putu(false) is not null and t.uksrc() -> 'late' = 'true' and t.uksrc() -> 'ok_at' <> 'null' and t.uk('wide') is not null, '목록을 못 읽은 날은 확인이 밀리고 줄은 남는다');
delete from s6 where j ->> 'id' = 'mhra:wide-again';
select t.ok(t.putu() is not null and t.uk('wide-again') is null and t.uksrc() -> 'late' = 'false', '뺀 글은 표에서도 빠진다');

-- 메일: 이어진 제품이 있어도 새 소식이 되지 않는다. 발송 작업의 규칙은 check_member_todos.py 가 본다
delete from public.member_item where user_id = '00000000-0000-0000-0000-0000000000a1';
insert into public.member_item (user_id, kind, item_key, label, created_at) values ('00000000-0000-0000-0000-0000000000a1', 'company', '영국제약|16', '영국제약(주)', now() - interval '60 days');
create temp table mail6 as select * from public.member_alert_inputs();
drop table t.mail;
create table t.mail as select to_jsonb(mail6) as j from mail6 where exists (select 1 from jsonb_array_elements(mail6.signals) s where s ->> 'id' = 'mhra:wide');
select t.ok((select count(*) from t.mail) = 1, '메일 입력에 줄이 있다');

select t.ok(not has_function_privilege(r, 'public.mhra_signal_replace(jsonb, boolean)', 'execute') and not has_function_privilege(r, 'public.member_signal_mhra(text[])', 'execute')
        and not has_function_privilege(r, 'public.mhra_signal_joined(text, jsonb)', 'execute'), '권한') from unnest(array['anon', 'authenticated']) r;
select t.ok(has_function_privilege('service_role', 'public.mhra_signal_replace(jsonb, boolean)', 'execute'), '작업은 부른다');

\ir ../../web/migrations/243_member_signal_mhra.sql
select t.ok((select count(*) from jsonb_array_elements(t.items('영국제약')) i where i ->> 'id' = 'mhra:wide') = 1, '두 번 올려도 한 줄');
\ir ../../web/migrations/242_member_signal_ema_signal.sql
select t.ok(t.uk('wide') is not null and jsonb_array_length(t.sig('20001@2026-01') -> 'refs') = 2, '242 만 다시 올려도 그대로');
\ir ../../web/migrations/rollback/243_member_signal_mhra_down.sql
select t.ok((select s.list -> 'items' = t.items('영국제약') from t.snap s where label = 'uk0') and (select s.list -> 'items' = t.items('신호제약') from t.snap s where label = 'uk1') and t.uksrc() is null, '되돌리면 처음과 같다');
select t.ok(to_regprocedure('public.mhra_signal_replace(jsonb, boolean)') is null and to_regprocedure('public.member_signal_mhra(text[])') is null and not exists (select 1 from public.ema_signal where id like 'mhra:%'), '남는 것이 없다');
\ir ../../web/migrations/243_member_signal_mhra.sql
select t.ok(t.putu() is not null and t.uk('wide') is not null, '다시 올려도 같다');

-- 재적용 순서: 236 부터 끝까지 다시 실행하면 화면이 그대로다
insert into t.snap select 'uk:' || f, public.member_signal_list_for(null, f), null from unnest(array['영국제약', '신호제약']) f;
\ir ../../web/migrations/236_member_signal_other_firm_cases.sql
\ir ../../web/migrations/237_member_signal_auto.sql
\ir ../../web/migrations/238_member_signal_consign_cert_reexam.sql
\ir ../../web/migrations/239_member_signal_ema_nitrosamine.sql
\ir ../../web/migrations/240_member_signal_consign_names.sql
\ir ../../web/migrations/241_member_signal_kp_monograph.sql
\ir ../../web/migrations/242_member_signal_ema_signal.sql
\ir ../../web/migrations/243_member_signal_mhra.sql
select t.ok(s.list -> 'items' = t.items(f) and jsonb_array_length(s.list -> 'items') > 0, '끝까지 올리면 그대로 ' || f) from unnest(array['영국제약', '신호제약']) f join t.snap s on s.label = 'uk:' || f;
-- 254 성분 대조를 첫 낱말이 같은 것끼리만: 목록은 글자까지 그대로다
create temp table w254 as select f, public.member_signal_list_for(null, f) as j from unnest(array['영국제약', '신호제약']) f;
create function t.first_word() returns integer language sql as $$
  select count(*)::int from unnest(array['member_signal_ema', 'member_signal_ema_signal', 'member_signal_mhra']) f
   where position('split_part(n.name' in pg_get_functiondef(('public.' || f || '(text[])')::regprocedure)) > 0 $$;
\ir ../../web/migrations/254_member_signal_ingr_first_word.sql
\ir ../../web/migrations/254_member_signal_ingr_first_word.sql
select t.ok(t.first_word() = 3, '254 세 함수에 들어갔다');
select t.ok(w.j = public.member_signal_list_for(null, w.f), '254 목록 그대로 ' || w.f) from w254 w;
select t.ok(exists (select 1 from w254, jsonb_array_elements(j -> 'items') i where i ->> 'id' like 'mhra:%')
        and exists (select 1 from w254, jsonb_array_elements(j -> 'items') i where i ->> 'id' like 'ema-signal:%'), '254 견줄 줄이 있었다');
-- 같다고 보는 짝은 첫 낱말도 같다
select t.ok(not exists (select 1 from (values ('abc hydrochloride', 'abc'), ('abc def sodium hydrate', 'abc def'), ('abc', 'abc'), ('abcdef', 'abc'), ('x abc', 'abc')) v(part, name)
                         where public.ema_ingr_same(part, name) and split_part(part, ' ', 1) <> split_part(name, ' ', 1)), '254 첫 낱말');
select t.ok(not has_function_privilege(r, 'public.' || f || '(text[])', 'execute'), '254 권한 그대로') from unnest(array['anon', 'authenticated']) r, unnest(array['member_signal_ema', 'member_signal_ema_signal', 'member_signal_mhra']) f;
\ir ../../web/migrations/rollback/254_member_signal_ingr_first_word_down.sql
select t.ok(t.first_word() = 0 and not exists (select 1 from w254 w where w.j <> public.member_signal_list_for(null, w.f)), '254 되돌려도 그대로');
\echo '243 확인 끝'
