-- 별도 빈 테스트 DB 에서만 실행한다. 247(허가 제품이 없는 제조사 등록)을 244 까지 시험한 자리에 245 를 올리고 얹는다. 업체·제품은 지어낸 것이다(명단의 첫 줄만 실제 이름).
\set ON_ERROR_STOP on
\ir member_signal_gmp_notice.sql
\ir ../../web/migrations/245_mfds_permit_validity.sql
\ir ../../web/migrations/230_member_signal_pub_cache.sql

-- 244 시험의 '허가없는원료'(원료, 무균)·'만료제약'(허가 있음)·'빠진제약'(목록에서 사라짐)에 더한다
select t.cert(201, '새원료(주)', '가상시  셋로 3', t.day(300), t.last(), '원료의약품', '비무균-일반제제-합성'),
       t.cert(202, '주식회사 새원료', '가상시 넷로 4', t.day(0), t.last(), '원료의약품', '비무균-일반제제-추출'),                  -- 오늘까지. 법인 표기만 다르다
       t.cert(203, '새원료바이오(주)', '가상시 다섯로 5', t.day(300), t.last(), '원료의약품', '비무균-일반제제-합성'),               -- 이름 앞이 같은 다른 회사
       t.cert(204, '끝난원료(주)', '가상시 하나로 1', t.day(-3), t.last(), '원료의약품', '비무균-일반제제-합성'),
       t.cert(205, '사라진원료(주)', '가상시 하나로 1', t.day(300), t.day(-300), '원료의약품', '비무균-일반제제-합성'),
       t.cert(206, '바뀐원료(주)', '가상시 하나로 1', t.day(300), t.last(), '원료의약품', '비무균-일반제제-합성'),
       t.cert(207, '처분원료(주)', '가상시 하나로 1', t.day(300), t.last(), '원료의약품', ''),
       t.cert(208, '새원료(주)', '가상시 셋로 3', t.day(100), t.last(), '원료의약품', '비무균-일반제제-합성');                       -- 같은 자리·범위의 앞 판정서
update public.mfds_gmp_cert set superseded_by = 'gmpcert-' || lpad('203', 40, '0') where cert_id = 'gmpcert-' || lpad('206', 40, '0');
-- 처분을 받은 업체이면서 판정서가 있는 곳
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, input_sha, rule_version) values ('raw-247', 'admin-action', '처분원료 주식회사', '{firm}', repeat('a', 64), 't');
insert into public.mfds_signal_pub (raw_signal_id, source_kind, published_date) values ('raw-247', 'admin-action', '2026-10-01');
do $$ begin
  if (public.mfds_permit_upsert(jsonb_build_array(
        jsonb_build_object('item_seq', '910000001', 'item_name', '맡긴주', 'entp_name', '맡긴제약(주)', 'entp_key', '맡긴제약', 'entp_no', '1', 'cancel_name', '정상', 'cnsgn_manuf', 'Made Up LLC, 삼성바이오로직스 주식회사', 'content_sha', repeat('f', 64)),
        jsonb_build_object('item_seq', '910000002', 'item_name', '맡긴정', 'entp_name', '맡긴제약(주)', 'entp_key', '맡긴제약', 'entp_no', '1', 'cancel_name', '정상', 'cnsgn_manuf', '[수출용]삼성바이오로직스(주)', 'content_sha', repeat('f', 64)),
        jsonb_build_object('item_seq', '910000003', 'item_name', '취하주', 'entp_name', '맡긴제약(주)', 'entp_key', '맡긴제약', 'entp_no', '1', 'cancel_name', '취하', 'cnsgn_manuf', '삼성바이오로직스 주식회사', 'content_sha', repeat('f', 64)),
        jsonb_build_object('item_seq', '910000004', 'item_name', '다른주', 'entp_name', '맡긴제약(주)', 'entp_key', '맡긴제약', 'entp_no', '1', 'cancel_name', '정상', 'cnsgn_manuf', '열지않은제조(주)', 'content_sha', repeat('f', 64))), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;

create function t.find(p_q text, p_limit integer default 20) returns jsonb language sql as $$ select public.member_firm_search(p_q, p_limit) $$;
create function t.keys(p_q text) returns text language sql as $$ select coalesce(string_agg(i ->> 'entp_key', ',' order by n), '') from jsonb_array_elements(t.find(p_q) -> 'items') with ordinality x(i, n) $$;
create function t.hit(p_q text, p_k text) returns jsonb language sql as $$ select i from jsonb_array_elements(t.find(p_q) -> 'items') i where i ->> 'entp_key' = p_k $$;
create temp table q247 as select unnest(array['제약', '가상', '무균', '영국제약', '처분원료', '원료', '1', '12345', '가', '', '없는회사']) as q;
insert into t.snap select 'find:' || q, t.find(q), null from q247;
insert into t.snap select 'gmp247:' || f, public.member_signal_list_for(null, f), null from f7;
select t.ok(t.keys('새원료') = '' and t.keys('삼성바이오로직스') = '', '적용 전에는 찾지 못한다');
\ir ../../web/migrations/247_member_firm_makers.sql

-- 찾기
select t.ok(t.keys('새원료') = '새원료,새원료바이오', '이름이 같은 줄이 먼저, 이름 앞만 같은 회사는 따로 ' || t.keys('새원료'));
select t.ok(t.hit('새원료', '새원료') @> '{"permits":false,"certs":3,"cert_kinds":["원료의약품"],"consigned":null,"active":0,"total":0,"recalls":0,"actions":0,"last_published":null,"sample_items":[]}'
        and t.hit('새원료', '새원료') -> 'numbers' = jsonb_build_array(jsonb_build_object('entp_no', null, 'entp_name', t.hit('새원료', '새원료') ->> 'entp_name', 'active', 0, 'total', 0)), '법인 표기만 다른 이름은 한 줄');
select t.ok(t.keys(q) = '', why) from (values ('끝난원료', '끝난 판정서뿐'), ('사라진원료', '마지막 목록에 없다'), ('바뀐원료', '갱신된 앞의 판정서'), ('열지않은제조', '위탁제조업체 칸의 이름은 저절로 열지 않는다'), ('새', '한 글자')) v(q, why);
select t.ok(t.keys('처분원료') = '처분원료' and t.hit('처분원료', '처분원료') @> '{"certs":1,"actions":1,"last_published":"2026-10-01"}', '처분과 판정서는 한 줄');
select t.ok(t.keys('무균제약') = '무균제약,비무균제약,무균제약바이오' or (select count(*) from jsonb_array_elements(t.find('무균제약') -> 'items') i where i ->> 'entp_key' = '무균제약') = 1, '허가 있는 회사는 한 줄');
select t.ok((select count(*) = count(distinct i ->> 'entp_key') from jsonb_array_elements(t.find(q) -> 'items') i), '같은 업체 키가 두 번 나오지 않는다 ' || q) from q247;
-- 허가 자료에 있는 업체의 줄은 앞과 글자까지 같다. 앞에 있던 줄은 모두 남고, 더한 칸 말고는 그대로다
select t.ok((select jsonb_agg(i order by n) from jsonb_array_elements(t.find(q) -> 'items') with ordinality x(i, n) where (i ->> 'permits')::boolean)
            is not distinct from (select jsonb_agg(i order by n) from t.snap s, jsonb_array_elements(s.list -> 'items') with ordinality x(i, n) where s.label = 'find:' || q and (i ->> 'permits')::boolean), '허가 업체 줄 그대로 ' || q) from q247;
select t.ok(not exists (select 1 from t.snap s, jsonb_array_elements(s.list -> 'items') o where s.label = 'find:' || q
                         and not exists (select 1 from jsonb_array_elements(t.find(q) -> 'items') i where i - 'certs' - 'cert_kinds' - 'consigned' - 'former_names' = o)), '앞의 줄이 남는다 ' || q) from q247;
select t.ok(jsonb_array_length(t.find('새원료', 1) -> 'items') = 1 and (t.find('새원료', 1) ->> 'more')::boolean and not (t.find('새원료') ->> 'more')::boolean, '더 있음');
-- 명단
select t.ok(t.keys(q) = '삼성바이오로직스' and t.hit(q, '삼성바이오로직스') @> '{"permits":false,"certs":0,"cert_kinds":[],"consigned":2,"entp_eng_name":"Samsung Biologics Co., Ltd."}', '명단: 국문·영문 ' || q)
  from unnest(array['삼성바이오로직스', '삼성바이오로직스(주)', 'samsung bio', 'Samsung Biologics']) q;
select t.ok(t.keys(q) = '비티젠' and t.hit(q, '비티젠') @> '{"entp_name":"비티젠(주)","permits":false,"certs":0,"consigned":0,"former_names":["에스티젠바이오","디엠바이오"]}', '명단: 옛 이름 ' || q)
  from unnest(array['비티젠', '에스티젠바이오', '(주)에스티젠바이오', '에스티젠', '디엠바이오', 'btgen']) q;
select t.ok(strpos(t.keys('바이오'), '비티젠') = 0 and t.hit('삼성바이오로직스', '삼성바이오로직스') -> 'former_names' = '[]' and t.hit('새원료', '새원료') -> 'former_names' = '[]', '옛 이름은 앞부분이 같을 때만');
select t.ok(public.member_firm_sites('비티젠') -> 'maker' @> '{"total":0,"former_names":["에스티젠바이오","디엠바이오"]}' and public.member_firm_sites('에스티젠바이오') -> 'maker' = 'null', '옛 이름은 회사 줄이 아니다');
select t.refuses($q$insert into public.member_firm_extra values ('가', '가나(주)', null, 'x', 'https://example.test', '2026-12-31')$q$, 'member_firm_extra');
select t.refuses($q$insert into public.member_firm_extra values ('가나', '가나(주)', null, ' ', 'https://example.test', '2026-12-31')$q$, 'member_firm_extra');
select t.refuses($q$insert into public.member_firm_extra values ('가나', '가나(주)', null, 'x', 'http://example.test', '2026-12-31')$q$, 'member_firm_extra');
-- 명단의 회사가 나중에 허가를 받으면 허가 회사 줄 하나로 바뀐다
insert into public.member_firm_extra values ('가상제약', '가상제약(주)', null, 'x', 'https://example.test', '2026-12-31');
select t.ok((t.hit('가상제약', '가상제약') ->> 'permits')::boolean and (select count(*) from jsonb_array_elements(t.find('가상제약') -> 'items') i where i ->> 'entp_key' = '가상제약') = 1, '허가가 먼저');
delete from public.member_firm_extra where entp_key = '가상제약';

-- 제조소와 적합판정서
select t.ok(public.member_firm_sites('새원료') -> 'sites' = jsonb_build_array(
    jsonb_build_object('name', '새원료(주)', 'addr', '가상시 셋로 3', 'certs', jsonb_build_array(jsonb_build_object('product_kind', '원료의약품', 'scope', '비무균-일반제제-합성', 'valid_until', t.day(300)))),
    jsonb_build_object('name', '주식회사 새원료', 'addr', '가상시 넷로 4', 'certs', jsonb_build_array(jsonb_build_object('product_kind', '원료의약품', 'scope', '비무균-일반제제-추출', 'valid_until', t.day(0))))),
  '제조소마다, 늦은 판정서만, 다른 회사 것은 없다 ' || (public.member_firm_sites('새원료') -> 'sites')::text);
select t.ok(public.member_firm_sites('새원료') -> 'certs' @> jsonb_build_object('listed', 3, 'valid', 2, 'late', false, 'as_of', t.last(), 'last_ended', null) and public.member_firm_sites('새원료') -> 'maker' = 'null', '받은 날과 수');
select t.ok(public.member_firm_sites('처분원료') #> '{sites,0,certs,0,scope}' = 'null', '범위가 비면 null');
select t.ok(public.member_firm_sites('끝난원료') -> 'sites' = '[]' and public.member_firm_sites('끝난원료') -> 'certs' @> jsonb_build_object('listed', 1, 'valid', 0, 'last_ended', t.day(-3)), '끝난 것은 끝난 날만');
select t.ok(public.member_firm_sites('삼성바이오로직스') -> 'certs' @> '{"listed":0,"valid":0}' and public.member_firm_sites('삼성바이오로직스') -> 'maker' @> '{"total":2,"firms":1,"checked_on":"2026-12-31"}'
        and public.member_firm_sites('삼성바이오로직스') #> '{maker,items}' = '[{"item_seq":"910000002","item_name":"맡긴정","entp_name":"맡긴제약(주)","several":false},{"item_seq":"910000001","item_name":"맡긴주","entp_name":"맡긴제약(주)","several":true}]', '명단의 회사는 맡은 정상 제품');
select t.ok(public.member_firm_sites('열지않은제조') @> '{"sites":[],"maker":null}' and public.member_firm_sites(k) @> '{"sites":[],"maker":null}', '모르는 이름') from unnest(array['', null, '%']) k;

-- GMP 고시: 허가가 없는 제조소에도 잇는다. 다른 회사는 그대로
select t.ok(t.gmps('허가없는원료') = 1 and t.gmp('api', '허가없는원료') -> 'sites' = '[{"site":"허가없는원료(주), 가상시 하나로 1","scope":"무균-일반제제-합성"}]', 'GMP 고시');
select t.ok(t.gmps(f) = 0, 'GMP 고시 아님 ' || f) from unnest(array['새원료', '끝난원료', '만료제약', '빠진제약', '갱신제약', '삼성바이오로직스']) f;
select t.ok(t.items(f) = s.list -> 'items', '목록 그대로 ' || f) from f7 join t.snap s on s.label = 'gmp247:' || f where f <> '허가없는원료';

-- 등록: '업체 키|-' 로 담으면 판정서 만료 예정과 고시가 나오고, 메일 입력도 만들어진다
delete from public.member_item where user_id = '00000000-0000-0000-0000-0000000000a1';
insert into public.member_item (user_id, kind, item_key, label, created_at) values ('00000000-0000-0000-0000-0000000000a1', 'company', '허가없는원료|-', '허가없는원료(주)', now() - interval '60 days');
update public.mfds_gmp_cert set valid_until = t.day(30)::date where cert_id = 'gmpcert-' || lpad('110', 40, '0');
select t.ok((select array_agg(i ->> 'kind_code' order by i ->> 'kind_code') from jsonb_array_elements(public.member_signal_list_for('00000000-0000-0000-0000-0000000000a1') -> 'items') i) = array['cert', 'gmp_notice'], '등록한 회원의 목록');
create temp table mail247 as select * from public.member_alert_inputs();
drop table t.mail;
create table t.mail as select to_jsonb(mail247) as j from mail247 where exists (select 1 from jsonb_array_elements(mail247.signals) s where s ->> 'id' = 'gmp:2023-94:api');
select t.ok((select count(*) from t.mail) = 1, '메일 입력에 줄이 있다');

-- 권한과 색인
select t.ok(not has_function_privilege('anon', f, 'execute') and has_function_privilege('authenticated', f, 'execute'), '권한 ' || f) from unnest(array['public.member_firm_search(text, integer)', 'public.member_firm_sites(text)']) f;
select t.ok(not has_table_privilege(r, 'public.member_firm_extra', 'select'), '권한 표') from unnest(array['anon', 'authenticated']) r;
select t.ok((select count(*) from pg_indexes where indexname in ('mfds_gmp_cert_live_idx', 'mfds_permit_item_consign_gin')) = 2, '색인');
-- 색인이 부르는 함수를 저장 계정이 실행하지 못하면 새 품목·바뀐 품목을 저장할 수 없다
begin;
set local role service_role;
update public.mfds_permit_item set cnsgn_manuf = coalesce(cnsgn_manuf, '') || '(주)시험제조';
rollback;
select t.ok(not exists (select 1 from pg_index i join pg_class c on c.oid = i.indrelid and c.relnamespace = 'public'::regnamespace
  join pg_depend d on d.classid = 'pg_class'::regclass and d.objid = i.indexrelid and d.refclassid = 'pg_proc'::regclass
  where not has_function_privilege('service_role', d.refobjid, 'execute')), '색인이 부르는 함수는 저장 계정이 실행할 수 있다');

-- 두 번 올리기, 244 만 다시 올렸을 때, 되돌리기
\ir ../../web/migrations/247_member_firm_makers.sql
select t.ok(t.gmps('허가없는원료') = 1 and (select count(*) from public.member_firm_extra) = 2, '두 번 올려도 같다');
\ir ../../web/migrations/244_member_signal_gmp_notice.sql
select t.ok(t.gmps('허가없는원료') = 0, '244 를 다시 올리면 지워진다');
\ir ../../web/migrations/247_member_firm_makers.sql
select t.ok(t.gmps('허가없는원료') = 1, '247 을 이어서 올리면 돌아온다');
\ir ../../web/migrations/rollback/247_member_firm_makers_down.sql
select t.ok(t.find(q) = s.list, '되돌리면 앞과 같다 ' || q) from q247 join t.snap s on s.label = 'find:' || q;
select t.ok(t.gmps('허가없는원료') = 0 and to_regclass('public.member_firm_extra') is null and to_regprocedure('public.member_firm_sites(text)') is null
        and not exists (select 1 from pg_indexes where indexname in ('mfds_gmp_cert_live_idx', 'mfds_permit_item_consign_gin')), '남는 것이 없다');
\ir ../../web/migrations/247_member_firm_makers.sql
\echo '247 확인 끝'
