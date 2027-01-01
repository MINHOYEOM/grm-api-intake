-- 별도 빈 테스트 DB 에서만 실행한다. 241(약전 고시에서 시험이 달라진 원료 각조)을 240 까지 올린 자리에 얹는다. 업체·제품은 지어낸 것이다.
\set ON_ERROR_STOP on
\ir member_signal_consign_names.sql

create function t.mat(variadic p text[]) returns text language sql as $$   -- '성분명/규격' 들을 허가 자료의 글 모양으로
  select string_agg('총량 : 1정|성분명 : ' || split_part(x, '/', 1) || '|분량 : 10|단위 : 밀리그램|규격 : ' || split_part(x, '/', 2) || '|성분정보 : ', ';' order by n) from unnest(p) with ordinality z(x, n) $$;
create temp table q4 (seq text, name text, material text, firm text default '약전제약(주)', status text default '정상');
insert into q4 (seq, name, material) values
  ('600000001', '나주사', t.mat('염화나트륨/KP')),
  ('600000002', '나주사이피', t.mat('염화나트륨/EP')),
  ('600000003', '나주사유에스피', t.mat('염화나트륨/USP')),
  ('600000004', '나주사별규', t.mat('염화나트륨/별규')),
  ('600000005', '섞인주사', t.mat('염화나트륨/별규', '포도당/KP')),          -- 다른 원료의 KP
  ('600000006', '섞인주사둘', t.mat('포도당/USP', '염화나트륨/KP')),
  ('600000007', '트로메타민정', t.mat('티옥트산트로메타민/KP')),               -- 이름 일부만 같다
  ('600000008', '알티옥트정', t.mat('알티옥트산/KP')),
  ('600000009', '희석산', t.mat('질산이소소르비드/염화나트륨/KP')),
  ('600000010', '두각조주', t.mat('티옥트산/KP', '염화나트륨/ KP ')),
  ('600000011', '띄어쓴주', t.mat('아트로핀황산염 수화물/KP')),
  ('600000012', '글루주', t.mat('글루타티온(환원형)/KP')),
  ('600000013', '글루주별규', t.mat('글루타티온/KP')),                       -- 괄호까지 같아야 한다
  ('600000014', '빈칸정', null),
  ('600000015', '아시클로버정', t.mat('아시클로버/KP')),                     -- 이름만 바로잡은 각조는 표에 없다
  ('600000016', '오매환', t.mat('오매/KP')),
  ('600000017', '콜린캡슐둘', t.mat('콜린알포세레이트/KP', '콜린알포세레이트/KP'));
insert into q4 values ('600000018', '취하주사', t.mat('염화나트륨/KP'), '약전제약(주)', '취하'), ('600000019', '남의주사', t.mat('염화나트륨/KP'), '남의약전(주)', '정상'),
  ('600000020', '없는회사정', t.mat('포도당/KP'), '무관제약(주)', '정상');
create function t.put4() returns void language plpgsql as $$ begin
  if (public.mfds_permit_upsert((select jsonb_agg(jsonb_build_object('item_seq', seq, 'item_name', name, 'entp_name', firm, 'entp_key', public.mfds_entp_key(firm), 'entp_no', '14',
        'cancel_name', status, 'material_raw', material, 'item_permit_date', '2020-01-01', 'content_sha', encode(sha256(convert_to(concat_ws('|', name, status, material), 'UTF8')), 'hex'))) from q4), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;
select t.put4();
insert into t.snap select 'kp0', public.member_signal_list_for(null, '약전제약'), null;
insert into t.snap select 'kp1', public.member_signal_list_for(null, '무관제약'), null;
\ir ../../web/migrations/241_member_signal_kp_monograph.sql

create function t.kp(p_firm text default '약전제약') returns jsonb language sql as $$ select t.item('kp:2026-44', p_firm) $$;
create function t.kprow(p_name text) returns jsonb language sql as $$
  select r from jsonb_array_elements(t.kp() #> '{tables,0,rows}') r where r #>> '{0,text}' = p_name $$;

select t.ok((select count(*) from jsonb_array_elements(t.items('약전제약')) i where i ->> 'kind_code' = 'ingredient') = 1, '고시 한 건은 한 줄');
select t.ok(t.kp() #> '{match,seqs}' = '["600000001","600000006","600000010","600000011","600000012","600000016","600000017"]', '규격 KP 이고 이름이 같은 정상 제품만 ' || (t.kp() #> '{match,seqs}')::text);
-- 하나씩: 무엇이 왜 빠지는가
select t.ok(not (t.kp() #> '{match,seqs}' ? s), why) from (values
  ('600000002', 'EP'), ('600000003', 'USP'), ('600000004', '별규'), ('600000005', '다른 원료의 KP 를 짝짓지 않는다'), ('600000007', '이름 뒤가 다르다'), ('600000008', '이름 앞이 다르다'),
  ('600000009', '두 이름이 한 줄에 있다'), ('600000013', '괄호까지 같아야 한다'), ('600000014', '원료 칸이 비었다'), ('600000015', '이름만 바로잡은 각조'), ('600000018', '취하')) v(s, why);
select t.ok(jsonb_path_query_array(t.kp(), '$.tables[0].rows[*][0].text') = '["염화나트륨","콜린알포세레이트","티옥트산","글루타티온(환원형)","아트로핀황산염수화물","오매"]', '이 회사에 이어진 각조만, 고시 차례로');
select t.ok(t.kprow('염화나트륨') #> '{3,seqs}' = '["600000001","600000010","600000006"]' and t.kprow('티옥트산') #> '{3,seqs}' = '["600000010"]', '각조마다 그 제품');
select t.ok(t.kprow('염화나트륨') #>> '{2,text}' = '2026-09-29' and t.kprow('오매') #>> '{2,text}' = '2026-06-29', '시행일은 각조마다');
select t.ok(t.kprow('아트로핀황산염수화물') #>> '{1,sub}' = '누락된 건조 조건 추가' and t.kprow('염화나트륨') #>> '{1,text}' = '순도시험 6) 인산염', '고시 표의 말');
select t.ok(t.kp() #> '{via,600000010}' = '["염화나트륨","티옥트산"]' and t.kp() #> '{via,600000011}' = '["아트로핀황산염 수화물"]' and t.kp() #> '{via,600000017}' = '["콜린알포세레이트"]', '허가 자료에 적힌 이름');
select t.ok(t.kp() @> '{"published":"2026-06-29","url":"https://www.mfds.go.kr/brd/m_211/view.do?seq=14975","ref":false,"firm_keys":["약전제약"]}'
        and not (t.kp() ?| array['due', 'stages', 'steps', 'asks']), '기한 칸이 없다');
select t.ok(jsonb_array_length(t.kp() #> '{clauses,lines}') = 2 and t.kp() #>> '{clauses,lines,0}' like '제2조(적용례)%' and t.kp() #>> '{clauses,lines,1}' like '제3조(%', '부칙 두 조');
select t.ok((t.kp() - 'clauses')::text !~ '우리|변경허가|조치|필요', '부칙 원문 말고는 쓰지 않는 말');
select t.ok(t.kp('남의약전') #> '{match,seqs}' = '["600000019"]' and jsonb_array_length(t.kp('남의약전') #> '{tables,0,rows}') = 1, '회사마다 자기 제품');
select t.ok((select s.list = public.member_signal_list_for(null, '무관제약') from t.snap s where label = 'kp1'), '이어진 제품이 없는 회사는 그대로');

-- 허가 자료가 바뀌면 다시 잇지 않아도 따라온다
update q4 set material = t.mat('염화나트륨/KP') where seq = '600000003';
update q4 set material = t.mat('염화나트륨/USP') where seq = '600000001';
update q4 set status = '취하' where seq = '600000012';
insert into q4 (seq, name, material) values ('600000021', '새주사', t.mat('초과/KP'));
select t.put4();
select t.ok(t.kp() #> '{match,seqs}' = '["600000003","600000006","600000010","600000011","600000016","600000017","600000021"]' and t.kprow('초과') is not null and t.kprow('글루타티온(환원형)') is null, '규격·상태·새 품목을 따라간다');

-- 알림: 켠 뒤 지난 고시를 새 소식으로 보내지 않는다. 발송 작업의 규칙은 check_member_todos.py 가 본다
insert into auth.users (id) values ('00000000-0000-0000-0000-0000000000a4') on conflict do nothing;
delete from public.member_item where user_id = '00000000-0000-0000-0000-0000000000a1';
insert into public.member_item (user_id, kind, item_key, label, created_at) values ('00000000-0000-0000-0000-0000000000a1', 'company', '약전제약|14', '약전제약(주)', now() - interval '7 days');
create temp table mail4 as select * from public.member_alert_inputs();
drop table t.mail;
create table t.mail as select to_jsonb(mail4) as j from mail4 where exists (select 1 from jsonb_array_elements(mail4.signals) s where s ->> 'id' = 'kp:2026-44');
select t.ok((select count(*) from t.mail) = 1, '메일 입력에 줄이 있다');

select t.ok(not has_table_privilege(r, 'public.kp_monograph_change', 'select') and not has_function_privilege(r, 'public.member_signal_kp(text[])', 'execute')
        and not has_function_privilege(r, 'public.mfds_kp_materials(text)', 'execute'), '권한') from unnest(array['anon', 'authenticated']) r;

\ir ../../web/migrations/241_member_signal_kp_monograph.sql
select t.ok((select count(*) from jsonb_array_elements(t.items('약전제약')) i where i ->> 'id' = 'kp:2026-44') = 1, '두 번 올려도 한 줄');
\ir ../../web/migrations/rollback/241_member_signal_kp_monograph_down.sql
select t.ok((select s.list = public.member_signal_list_for(null, '무관제약') from t.snap s where label = 'kp1') and t.kp() is null, '되돌리면 처음과 같다');
select t.ok(to_regclass('public.kp_monograph_change') is null and to_regprocedure('public.mfds_kp_materials(text)') is null and to_regprocedure('public.member_signal_kp(text[])') is null, '남는 것이 없다');
\ir ../../web/migrations/241_member_signal_kp_monograph.sql
select t.ok(t.kp() is not null, '다시 올린다');
\echo '241 확인 끝'
