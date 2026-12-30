-- 별도 빈 테스트 DB 에서만 실행한다. 242(EMA 안전성 신호 권고)를 239 까지 올린 자리에 얹는다. 업체·제품과 권고 내용은 지어낸 것이다.
\set ON_ERROR_STOP on
\ir member_signal_ema_nitrosamine.sql

create temp table q5 (seq text, name text, eng text, firm text default '신호제약(주)', status text default '정상');
insert into q5 (seq, name, eng) values
  ('700000001', '세파주', 'Cefazolin Sodium'),
  ('700000002', '세파주(수출용)', 'Cefazolin Sodium'),
  ('700000003', '복합주', 'Lidocaine Hydrochloride/Cefazolin Sodium Hydrate'),
  ('700000004', '보통독소주', 'Doxorubicin Hydrochloride'),
  ('700000005', '독소주(리포좀화한독소루비신염산염)', 'Doxorubicin Hydrochloride'),
  ('700000006', '발프마그정', 'Magnesium Valproate'),
  ('700000007', '발프나트륨정', 'Sodium Valproate/Valproic Acid'),
  ('700000008', '디발정', 'Divalproex Sodium'),
  ('700000009', '소화정', 'Pancreatin Enteric Coated Granules/Simethicone'),
  ('700000010', '다른소화정', 'Pancreatin TA'),
  ('700000011', '자동정', 'Autodrug Hydrochloride'),
  ('700000012', '비슷정', 'Neardrug Hydrochloride'),
  ('700000013', '비슷새염정', 'Neardrug Oddsalt'),
  ('700000014', '회사정', 'Branddrug'),
  ('700000015', '옛정', 'Olddrug');
insert into q5 values ('700000016', '취하주', 'Cefazolin Sodium', '신호제약(주)', '취하'), ('700000017', '남의주', 'Cefazolin Sodium', '남의신호(주)', '정상'), ('700000018', '무관정', 'Metformin', '무관신호(주)', '정상');
do $$ begin
  if (public.mfds_permit_upsert((select jsonb_agg(jsonb_build_object('item_seq', seq, 'item_name', name, 'entp_name', firm, 'entp_key', public.mfds_entp_key(firm), 'entp_no', '15',
        'cancel_name', status, 'main_ingr_eng', eng, 'main_ingr_raw', '[M0009' || right(seq, 2) || ']' || eng, 'main_codes', array['M0009' || right(seq, 2)],
        'item_permit_date', '2020-01-01', 'content_sha', repeat('d', 64))) from q5), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;
insert into t.snap select 'sig0', public.member_signal_list_for(null, '신호제약'), null;
insert into t.snap select 'sig1', public.member_signal_list_for(null, '무관신호') -> 'items', null;
\ir ../../web/migrations/242_member_signal_ema_signal.sql

create function t.sig(p_id text, p_firm text default '신호제약') returns jsonb language sql as $$ select t.item('ema-signal:' || p_id, p_firm) $$;
create function t.sigsrc() returns jsonb language sql as $$
  select i from jsonb_array_elements(public.member_signal_list_for(null, '신호제약') -> 'sources') i where i ->> 'name' = '유럽 EMA 안전성 신호 권고' $$;
select t.ok(t.sigsrc() -> 'ok_at' = 'null' and t.sigsrc() -> 'late' = 'true' and t.items('신호제약') = (select list -> 'items' from t.snap where label = 'sig0'), '넣기 전에는 줄이 없다');

create function t.rec(p_id text, p_substance text, p_names text[], p_ago integer, p_more jsonb default '{}') returns jsonb language sql as $$
  select jsonb_build_object('id', p_id, 'adopted', t.day(-p_ago - 30), 'published', t.day(-p_ago), 'names', p_names, 'auto', true, 'held', '', 'changes', '4.8 이상반응, 환자용 설명서',
    'changes_en', '4.8 Undesirable effects, Package leaflet', 'facts', jsonb_build_object('epitt', left(p_id, 5), 'substance', p_substance, 'signal', 'Some reaction', 'meeting', '12-15 January 2026',
    'ref', 'EMA/PRAC/1/2026', 'url', 'https://www.ema.europa.eu/en/documents/prac-recommendation/x_en.pdf')) || p_more $$;
create temp table s5 (j jsonb);
insert into s5 values
  (t.rec('20001@2026-01', 'Cefazolin', '{cefazolin}', 40, '{"auto":false,"ko":"세파졸린","signal_ko":"어떤 반응(some reaction)"}')),
  (t.rec('20002@2026-01', 'Pegylated liposomal doxorubicin', '{doxorubicin}', 40, '{"auto":false,"ko":"리포좀 독소루비신","item_like":"리포좀"}')),
  (t.rec('20003@2026-01', 'Valproate and related substances', '{valproic acid,sodium valproate,divalproex}', 40, '{"auto":false,"ko":"발프로산과 그 염"}')),
  (t.rec('20004@2026-01', 'Pancreatin', '{pancreatin,pancreatin enteric coated granules}', 40, '{"auto":false,"ko":"판크레아틴"}')),
  (t.rec('20005@2026-01', 'Autodrug', '{autodrug}', 10)),
  (t.rec('20006@2026-01', 'Neardrug', '{neardrug}', 10)),
  (t.rec('20007@2026-01', 'Nowheredrug', '{nowheredrug}', 10)),
  (t.rec('20008@2026-01', 'Branddrug', '{branddrug}', 10, '{"held":"named"}')),
  (t.rec('20009@2025-01', 'Olddrug', '{olddrug}', 400, '{"auto":false}'));
create function t.puts(p_complete boolean default true) returns jsonb language sql as $$ select public.ema_signal_replace((select jsonb_agg(j) from s5), '["https://www.ema.europa.eu/a.pdf"]', p_complete) $$;

select t.refuses($q$select public.ema_signal_replace('[]', '[]', true)$q$, '자료가 없거나');
select t.refuses($q$select public.ema_signal_replace((select jsonb_agg(jsonb_set(j, '{facts,url}', '"https://example.com/x"')) from s5), '[]', true)$q$, '자료가 없거나');
create temp table r5 as select t.puts() as j;
select t.ok((select j -> 'held' from r5) = '{"20006@2026-01":"같은 성분인지 모르는 표기가 있다: neardrug oddsalt","20007@2026-01":"허가 자료에서 성분을 찾지 못했다: nowheredrug"}', '확인하지 않은 권고는 정확히 맞을 때만 ' || (select j::text from r5));
select t.ok((select j -> 'linked' from r5) = '{"20001@2026-01":[4,2],"20002@2026-01":[1,1],"20003@2026-01":[2,1],"20004@2026-01":[1,1],"20005@2026-01":[1,1],"20009@2025-01":[1,1]}', '이은 수');
select t.ok(t.puts() = (select j from r5), '두 번 넣어도 같다');

select t.ok((select jsonb_agg(i ->> 'id' order by i ->> 'id') from jsonb_array_elements(t.items('신호제약')) i where i ->> 'kind_code' = 'limit')
          = '["ema-signal:20001@2026-01","ema-signal:20002@2026-01","ema-signal:20003@2026-01","ema-signal:20004@2026-01","ema-signal:20005@2026-01"]', '회사 제품만 가리킨 것·멈춘 것·12개월 밖은 없다');
select t.ok(t.sig('20001@2026-01') #> '{match,limit_seqs}' = '["700000001","700000002","700000003"]', '정상 제품만. 수출용과 복합제도 성분대로');
select t.ok(t.sig('20002@2026-01') #> '{match,limit_seqs}' = '["700000005"]', '보통 독소루비신은 빠진다');
select t.ok(t.sig('20003@2026-01') #> '{match,limit_seqs}' = '["700000007","700000008"]', '발프로산마그네슘은 빠진다');
select t.ok(t.sig('20004@2026-01') #> '{match,limit_seqs}' = '["700000009"]', '적은 별칭만');
select t.ok(t.sig('20001@2026-01', '남의신호') #> '{match,limit_seqs}' = '["700000017"]', '회사마다 자기 제품');
select t.ok((select s.list = t.items('무관신호') from t.snap s where label = 'sig1'), '이어진 제품이 없는 회사는 그대로');
select t.ok(t.sig('20001@2026-01') @> '{"title":"유럽 EMA 안전성 신호 권고: 세파졸린","title_en":"EMA safety signal recommendation: Cefazolin","src":"유럽의약품청(EMA)","ref":false,"kind":"참고 규제"}'
        and t.sig('20005@2026-01') ->> 'title' = '유럽 EMA 안전성 신호 권고: Autodrug', '제목. 확인 전에는 영문 그대로');
select t.ok(jsonb_path_query_array(t.sig('20001@2026-01'), '$.tables[0].rows[0][*].text') = jsonb_build_array('세파졸린', '어떤 반응(some reaction)', '4.8 이상반응, 환자용 설명서', t.day(-70)::text)
        and t.sig('20005@2026-01') #>> '{tables,0,rows,0,1,text}' = 'Some reaction', '권고 내용');
select t.ok(t.sig('20001@2026-01') ->> 'published' = t.day(-40)::text and t.sig('20001@2026-01') #>> '{refs,0,text}' = E'출처: European Medicines Agency\nPRAC recommendations on signals, 12-15 January 2026, EPITT 20001, EMA/PRAC/1/2026', '공개일과 출처');
select t.ok(t.sig('20001@2026-01') #> '{via,700000003}' = '["Cefazolin Sodium Hydrate"]', '허가 표기');
select t.ok(not (t.sig('20001@2026-01') ?| array['due', 'stages', 'steps', 'asks', 'added_at']) and not (t.sig('20001@2026-01') -> 'match' ? 'seqs'), '기한 칸도 들어온 날도 없다');
select t.ok((select count(*) from regexp_matches((select string_agg(i::text, '') from jsonb_array_elements(t.items('신호제약')) i where i ->> 'kind_code' = 'limit'), '해당|우리|바꿔야|반영|조치|필요', 'g')) = 0, '쓰지 않는 말');

select t.ok(bool_and(i ->> 'title_en' ~ '^EMA safety signal recommendation: [^가-힣]+$'), '영문 제목은 모든 줄에 있다(없으면 영문 화면이 종류 이름을 제목으로 쓴다)')
  from jsonb_array_elements(t.items('신호제약')) i where i ->> 'id' like 'ema-signal:%';

-- 확인 시각은 끝까지 읽은 날에만 올라가고, 읽은 PDF 목록은 남는다
select t.ok(t.sigsrc() -> 'late' = 'false' and public.ema_signal_state() -> 'read' = '["https://www.ema.europa.eu/a.pdf"]' and jsonb_array_length(public.ema_signal_state() -> 'rows') = 9, '확인');
update public.mfds_permit_sync_state set state = jsonb_set(state, '{last_ok,at}', to_jsonb(now() - interval '10 days')) where job = 'ema_signal';
select t.ok(t.puts(false) is not null and t.sigsrc() -> 'late' = 'true' and t.sigsrc() -> 'ok_at' <> 'null' and t.sig('20001@2026-01') is not null, '멈춘 날은 확인이 밀리고 줄은 남는다');
select t.ok(t.puts() is not null and t.sigsrc() -> 'late' = 'false', '다시 읽으면 풀린다');
-- 사람이 확인해 줄을 고치면 실린다
update s5 set j = j || '{"auto":false,"names":["neardrug","neardrug oddsalt"],"ko":"비슷약"}' where j ->> 'id' = '20006@2026-01';
select t.ok(t.puts() is not null and t.sig('20006@2026-01') #> '{match,limit_seqs}' = '["700000012","700000013"]', '확인한 뒤');

-- 메일: 이어진 제품이 있어도 새 소식이 되지 않는다. 발송 작업의 규칙은 check_member_todos.py 가 본다
delete from public.member_item where user_id = '00000000-0000-0000-0000-0000000000a1';
insert into public.member_item (user_id, kind, item_key, label, created_at) values ('00000000-0000-0000-0000-0000000000a1', 'company', '신호제약|15', '신호제약(주)', now() - interval '60 days');
create temp table mail5 as select * from public.member_alert_inputs();
drop table t.mail;
create table t.mail as select to_jsonb(mail5) as j from mail5 where exists (select 1 from jsonb_array_elements(mail5.signals) s where s ->> 'id' = 'ema-signal:20005@2026-01');
select t.ok((select count(*) from t.mail) = 1, '메일 입력에 줄이 있다');

select t.ok(not has_table_privilege(r, 'public.ema_signal', 'select') and not has_function_privilege(r, 'public.ema_signal_state()', 'execute') and not has_function_privilege(r, 'public.member_signal_ema_signal(text[])', 'execute')
        and not has_function_privilege(r, 'public.ema_signal_replace(jsonb, jsonb, boolean)', 'execute'), '권한') from unnest(array['anon', 'authenticated']) r;
select t.ok(has_function_privilege('service_role', 'public.ema_signal_replace(jsonb, jsonb, boolean)', 'execute') and has_function_privilege('service_role', 'public.ema_signal_state()', 'execute'), '작업은 부른다');

\ir ../../web/migrations/242_member_signal_ema_signal.sql
select t.ok((select count(*) from jsonb_array_elements(t.items('신호제약')) i where i ->> 'id' = 'ema-signal:20001@2026-01') = 1, '두 번 올려도 한 줄');
\ir ../../web/migrations/rollback/242_member_signal_ema_signal_down.sql
select t.ok((select s.list = public.member_signal_list_for(null, '신호제약') from t.snap s where label = 'sig0'), '되돌리면 처음과 같다');
select t.ok(to_regclass('public.ema_signal') is null and to_regprocedure('public.ema_signal_state()') is null and to_regprocedure('public.member_signal_ema_signal(text[])') is null, '남는 것이 없다');
\ir ../../web/migrations/242_member_signal_ema_signal.sql
select t.ok(t.puts() is not null and t.sig('20001@2026-01') is not null, '다시 올려도 같다');

-- 재적용 순서(web/migrations/checks/member_signal_order.sql): 236 부터 끝까지 다시 실행하면 화면이 그대로다. 240·241 까지 있는 운영과 같은 차례로 본다
\ir ../../web/migrations/rollback/242_member_signal_ema_signal_down.sql
\ir ../../web/migrations/240_member_signal_consign_names.sql
\ir ../../web/migrations/241_member_signal_kp_monograph.sql
insert into t.snap select 'chain0', public.member_signal_list_for(null, '신호제약'), null;
\ir ../../web/migrations/242_member_signal_ema_signal.sql
select t.ok(t.puts() is not null, '넣기');
insert into t.snap select 'chain:' || f, public.member_signal_list_for(null, f), public.mfds_item_form('가상CR정') from unnest(array['신호제약', '가상제약', '이엠제약']) f;
\ir ../../web/migrations/236_member_signal_other_firm_cases.sql
select t.ok(t.sig('20001@2026-01') is null, '236 만 다시 올리면 뒤의 것이 지워진다');
\ir ../../web/migrations/237_member_signal_auto.sql
\ir ../../web/migrations/238_member_signal_consign_cert_reexam.sql
\ir ../../web/migrations/239_member_signal_ema_nitrosamine.sql
\ir ../../web/migrations/240_member_signal_consign_names.sql
\ir ../../web/migrations/241_member_signal_kp_monograph.sql
\ir ../../web/migrations/242_member_signal_ema_signal.sql
select t.ok(s.list -> 'items' = t.items(f) and s.form is not distinct from public.mfds_item_form('가상CR정') and jsonb_array_length(s.list -> 'items') > 0, '끝까지 올리면 그대로 ' || f)
  from unnest(array['신호제약', '가상제약', '이엠제약']) f join t.snap s on s.label = 'chain:' || f;
\ir ../../web/migrations/rollback/242_member_signal_ema_signal_down.sql
select t.ok((select s.list = public.member_signal_list_for(null, '신호제약') from t.snap s where label = 'chain0'), '241 이 있어도 242 만 되돌린다');
\ir ../../web/migrations/242_member_signal_ema_signal.sql
\echo '242 확인 끝'
