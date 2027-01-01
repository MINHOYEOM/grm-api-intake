-- 별도 빈 테스트 DB 에서만 실행한다. 244(GMP 고시를 적합판정서에 잇기)를 243 까지 시험한 자리에 얹는다. 업체·제조소는 지어낸 것이다.
\set ON_ERROR_STOP on
\ir member_signal_mhra.sql

-- 가상제약의 238 시험 판정서는 그대로 두고, 마지막으로 끝까지 받은 목록의 날짜에 새 판정서를 넣는다
create function t.last() returns text language sql stable as $$ select max(snapshot_on)::text from public.mfds_gmp_cert_snapshot where complete $$;
create temp table q7 (seq text, firm text);
insert into q7 values ('900000001', '무균제약(주)'), ('900000002', '비무균제약(주)'), ('900000003', '만료제약(주)'), ('900000004', '생물제약(주)'), ('900000005', '둘다제약(주)'),
  ('900000006', '무균제약바이오(주)'), ('900000007', '빠진제약(주)'), ('900000008', '갱신제약(주)');
do $$ begin
  if (public.mfds_permit_upsert((select jsonb_agg(jsonb_build_object('item_seq', seq, 'item_name', '이름주사' || seq, 'entp_name', firm, 'entp_key', public.mfds_entp_key(firm), 'entp_no', '17',
        'cancel_name', '정상', 'item_permit_date', '2020-01-01', 'content_sha', repeat('f', 64))) from q7), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;
select t.cert(101, '무균제약(주)', '가상시  하나로 1', t.day(400), t.last(), p_group => '비무균-일반제제-내용고형제(정제, 시럽제(고형)), 무균-일반제제-주사제(주사제, 동결건조주사제)'),
       t.cert(102, '주식회사 무균제약', '가상시 둘로 2', t.day(0), t.last(), p_group => '무균-일반제제-점안제(점안제)'),              -- 오늘까지 유효
       t.cert(103, '무균제약(주)', '가상시 셋로 3', t.day(400), t.last(), p_group => '비무균-일반제제-연고제(크림제)'),
       t.cert(104, '무균제약(주)', '가상시 넷로 4', t.day(-1), t.last(), p_group => '무균-일반제제-주사제(주사제)'),                  -- 어제 끝났다
       t.cert(105, '비무균제약(주)', '가상시 하나로 1', t.day(400), t.last(), p_group => '비무균-일반제제-내용고형제(정제), 비무균-일반제제-내용액제(시럽제(액상))'),
       t.cert(106, '만료제약(주)', '가상시 하나로 1', t.day(-30), t.last(), p_group => '무균-일반제제-주사제(주사제)'),
       t.cert(107, '생물제약(주)', '가상시 하나로 1', t.day(400), t.last(), p_group => '생물-백신-주사제(주사제)'),
       t.cert(108, '둘다제약(주)', '가상시 하나로 1', t.day(400), t.last(), p_group => '무균-일반제제-주사제(주사제)'),
       t.cert(109, '둘다제약(주)', '가상시 둘로 2', t.day(400), t.last(), '원료의약품', '무균-일반제제-합성, 비무균-일반제제-합성'),
       t.cert(110, '허가없는원료(주)', '가상시 하나로 1', t.day(400), t.last(), '원료의약품', '무균-일반제제-합성'),
       t.cert(111, '빠진제약(주)', '가상시 하나로 1', t.day(400), t.day(-300), p_group => '무균-일반제제-주사제(주사제)'),             -- 마지막 목록에 없다
       t.cert(112, '갱신제약(주)', '가상시 하나로 1', t.day(300), t.last(), p_group => '무균-일반제제-주사제(주사제)'),
       t.cert(113, '갱신제약(주)', '가상시 하나로 1', t.day(900), t.last(), p_group => '비무균-일반제제-내용고형제(정제)');
update public.mfds_gmp_cert set superseded_by = 'gmpcert-' || lpad('113', 40, '0') where cert_id = 'gmpcert-' || lpad('112', 40, '0');
create temp table f7 as select unnest(array['무균제약', '비무균제약', '만료제약', '생물제약', '둘다제약', '무균제약바이오', '허가없는원료', '빠진제약', '갱신제약', '영국제약', '신호제약']) as f;
insert into t.snap select 'gmp:' || f, public.member_signal_list_for(null, f), null from f7;
\ir ../../web/migrations/244_member_signal_gmp_notice.sql

create function t.gmp(p_part text, p_firm text default '무균제약') returns jsonb language sql as $$ select t.item('gmp:2023-94:' || p_part, p_firm) $$;
create function t.gmps(p_firm text) returns integer language sql as $$ select count(*)::int from jsonb_array_elements(t.items(p_firm)) i where i ->> 'kind_code' = 'gmp_notice' $$;

select t.ok(t.gmp('finished') -> 'sites' = '[{"site":"무균제약(주), 가상시 하나로 1","scope":"비무균-일반제제-내용고형제(정제, 시럽제(고형)), 무균-일반제제-주사제(주사제, 동결건조주사제)"},
  {"site":"주식회사 무균제약, 가상시 둘로 2","scope":"무균-일반제제-점안제(점안제)"}]', '무균이 적힌 유효한 판정서만, 제조소와 적힌 글 그대로 ' || (t.gmp('finished') -> 'sites')::text);
select t.ok(t.gmps('무균제약') = 1 and t.gmp('api') is null, '제조소가 여럿이어도 고시 한 줄, 원료 판정서가 없으면 원료 줄도 없다');
select t.ok(t.gmps(f) = 0, why) from (values ('비무균제약', '비무균만'), ('만료제약', '끝난 판정서만'), ('생물제약', '생물만 적혔다'), ('무균제약바이오', '이름 앞이 같은 다른 회사'),
  ('허가없는원료', '허가 자료에 없는 이름'), ('빠진제약', '목록에서 사라졌다'), ('갱신제약', '갱신된 앞의 판정서')) v(f, why);
select t.ok(t.gmps('둘다제약') = 2 and t.gmp('finished', '둘다제약') #> '{sites}' = '[{"site":"둘다제약(주), 가상시 하나로 1","scope":"무균-일반제제-주사제(주사제)"}]'
        and t.gmp('api', '둘다제약') #> '{sites}' = '[{"site":"둘다제약(주), 가상시 둘로 2","scope":"무균-일반제제-합성, 비무균-일반제제-합성"}]', '완제와 원료는 따로');
-- 갈래마다 자기 부칙만
select t.ok((t.gmp('finished', '둘다제약') -> 'tables')::text like '%제1호%' and (t.gmp('finished', '둘다제약') -> 'tables')::text !~ '무균 원료의약품'
        and jsonb_array_length(t.gmp('finished', '둘다제약') -> 'tables') = 3, '완제의 글');
select t.ok((t.gmp('api', '둘다제약') -> 'tables')::text like '%무균 원료의약품 : 고시 후 3년이 경과한 날%' and (t.gmp('api', '둘다제약') -> 'tables')::text !~ '무균 완제의약품|8\.10|8\.13'
        and jsonb_array_length(t.gmp('api', '둘다제약') -> 'tables') = 2, '원료의 글');
select t.ok(t.gmp('finished') @> '{"published":"2023-12-28","in_force":"2026-12-29","kind":"GMP 고시","ref":false,"match":{},"firm_keys":["무균제약"]}'
        and not (t.gmp('finished') ?| array['due', 'stages', 'steps', 'asks', 'added_at', 'products']), '기한도 들어온 날도 제품도 없다');
select t.ok(jsonb_path_query_array(t.gmp('finished'), '$.refs[*].url') = '["https://www.mfds.go.kr/brd/m_207/view.do?seq=14945","https://www.mfds.go.kr/brd/m_99/view.do?seq=50544","https://www.data.go.kr/data/15097207/openapi.do"]', '근거');
select t.ok((select jsonb_agg(i order by n) from jsonb_array_elements(t.items(f)) with ordinality x(i, n) where i ->> 'kind_code' <> 'gmp_notice') is not distinct from
            (select jsonb_agg(i order by n) from t.snap s, jsonb_array_elements(s.list -> 'items') with ordinality x(i, n) where s.label = 'gmp:' || f), '다른 줄은 그대로 ' || f) from f7;
select t.ok((select i -> 'kinds' from jsonb_array_elements(public.member_signal_list_for(null, '무균제약') -> 'sources') i where i ->> 'name' = '식약처 GMP 적합판정서') = '["term", "regs"]', '판정서 목록이 밀리면 규제도 확인하지 못한 것이다');

-- 다음 고시: 줄 하나로 다른 범위에 잇는다. 처음에 맞추지 않은 식은 받지 않는다
insert into public.gmp_notice (id, product_kind, cert_match, title, title_en, published, url, tables, refs)
  select 'gmp:2099-1:bio', '완제의약품', '(^|, )생물-[^,(]*-주사제', '가상 고시', 'Made-up notice', t.day(-3)::date, 'https://example.test/n', tables, refs from public.gmp_notice where id = 'gmp:2023-94:api';
select t.ok(t.gmps('생물제약') = 1 and t.gmps('무균제약') = 1 and not (t.item('gmp:2099-1:bio', '생물제약') ?| array['in_force', 'in_force_text']), '새 고시는 줄만 넣는다. 날짜가 적힌 글이 없으면 시행일도 없다');
delete from public.gmp_notice where id = 'gmp:2099-1:bio';
select t.refuses($q$update public.gmp_notice set cert_match = '무균'$q$, 'cert_match');
select t.refuses($q$update public.gmp_notice set in_force_text = ''$q$, 'gmp_notice');

-- 메일: 새 소식도 기한도 되지 않는다. 발송 작업의 규칙은 check_member_todos.py 가 본다
delete from public.member_item where user_id = '00000000-0000-0000-0000-0000000000a1';
insert into public.member_item (user_id, kind, item_key, label, created_at) values ('00000000-0000-0000-0000-0000000000a1', 'company', '무균제약|17', '무균제약(주)', now() - interval '60 days');
create temp table mail7 as select * from public.member_alert_inputs();
drop table t.mail;
create table t.mail as select to_jsonb(mail7) as j from mail7 where exists (select 1 from jsonb_array_elements(mail7.signals) s where s ->> 'id' = 'gmp:2023-94:finished');
select t.ok((select count(*) from t.mail) = 1, '메일 입력에 줄이 있다');

select t.ok(not has_function_privilege(r, 'public.member_signal_gmp_notice(text[])', 'execute') and not has_table_privilege(r, 'public.gmp_notice', 'select'), '권한') from unnest(array['anon', 'authenticated']) r;

\ir ../../web/migrations/244_member_signal_gmp_notice.sql
select t.ok(t.gmps('둘다제약') = 2, '두 번 올려도 한 줄씩');
\ir ../../web/migrations/243_member_signal_mhra.sql
select t.ok(t.gmps('둘다제약') = 2, '243 만 다시 올려도 그대로');
\ir ../../web/migrations/rollback/244_member_signal_gmp_notice_down.sql
select t.ok((s.list -> 'items') = t.items(f) and (select jsonb_agg(x - 'ok_at') from jsonb_array_elements(s.list -> 'sources') x) = (select jsonb_agg(x - 'ok_at') from jsonb_array_elements(public.member_signal_list_for(null, f) -> 'sources') x), '되돌리면 처음과 같다 ' || f)
  from f7 join t.snap s on s.label = 'gmp:' || f;
select t.ok(to_regclass('public.gmp_notice') is null and to_regprocedure('public.member_signal_gmp_notice(text[])') is null, '남는 것이 없다');
\ir ../../web/migrations/244_member_signal_gmp_notice.sql

-- 재적용 순서: 236 부터 끝까지 다시 실행하면 화면이 그대로다
update t.snap s set list = public.member_signal_list_for(null, f) from f7 where s.label = 'gmp:' || f;
\ir ../../web/migrations/236_member_signal_other_firm_cases.sql
\ir ../../web/migrations/237_member_signal_auto.sql
\ir ../../web/migrations/238_member_signal_consign_cert_reexam.sql
\ir ../../web/migrations/239_member_signal_ema_nitrosamine.sql
\ir ../../web/migrations/240_member_signal_consign_names.sql
\ir ../../web/migrations/241_member_signal_kp_monograph.sql
\ir ../../web/migrations/242_member_signal_ema_signal.sql
\ir ../../web/migrations/243_member_signal_mhra.sql
\ir ../../web/migrations/244_member_signal_gmp_notice.sql
select t.ok(s.list -> 'items' = t.items(f), '끝까지 올리면 그대로 ' || f) from f7 join t.snap s on s.label = 'gmp:' || f;
select t.ok(t.gmps('둘다제약') = 2, '끝');
\echo '244 확인 끝'
