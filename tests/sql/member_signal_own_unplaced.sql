-- 별도 빈 테스트 DB 에서만 실행한다. 248(제품에 잇지 못한 회사 자신의 회수·처분)을 244 까지 시험한 자리에 얹는다. 업체·문서는 지어낸 것이다.
-- 245·247 이 없는 자리에서 먼저 보고, 나중에 올린 뒤에도 같은지 본다.
\set ON_ERROR_STOP on
\ir member_signal_gmp_notice.sql
\ir ../../web/migrations/230_member_signal_pub_cache.sql

create table public.findings_supersessions (raw_signal_id text primary key, superseded_by jsonb not null);
create temp table p8 (seq text, name text, firm text, no text);
insert into p8 values ('810000001', '홀로정', '홀로제약(주)', '51'), ('810000002', '번호둘정', '홀로제약(주)', '52'), ('810000003', '맡긴정', '맡김제약(주)', '53'), ('810000004', '처음정', '이웃제약(주)', '54');
do $$ begin
  if (public.mfds_permit_upsert((select jsonb_agg(jsonb_build_object('item_seq', seq, 'item_name', name, 'entp_name', firm, 'entp_key', public.mfds_entp_key(firm), 'entp_no', no,
        'cancel_name', '정상', 'cnsgn_manuf', case when seq = '810000003' then '홀로제약(주)' end, 'item_permit_date', '2020-01-01', 'content_sha', repeat('9', 64))) from p8), false, t.day(0)::date) ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;

-- 번호 | 원문 | 업체 | 범위 | 제목(처분문)
create temp table d8 (id text, kind text, firm text, scopes text[], title text, open boolean default true);
insert into d8 (id, kind, firm, scopes, title) values
  ('u-api', 'admin-action', '홀로제약(주)', '{other}', '해당 원료의약품 제조업무정지 1개월(2026. 12. 31. ~ 2027. 1. 30.): 예시나트륨(제20200825-210-J-1호)'),
  ('u-attach', 'admin-action', '홀로제약(주)', '{items}', E'○ 해당 품목 제조업무정지 1개월(2026. 12. 31. ~ 2027. 1. 30.) \n    * (대상품목) 붙임 참조'),
  ('u-recall', 'recall-quality', '홀로제약(주)', '{items}', '이름 없는 회수'),
  ('u-api2', 'admin-action', '주식회사 홀로제약', '{items}', '해당 품목 제조업무정지 1개월: 다른나트륨[원료의약품등록 제20230704-210-J-2호]'),
  ('u-firm', 'admin-action', '홀로제약(주)', '{firm}', '전 제조업무정지 1개월'),
  ('u-item', 'admin-action', '홀로제약(주)', '{items}', '해당 품목 제조업무정지: 홀로정'),
  ('u-other-no', 'admin-action', '홀로제약(주)', '{items}', '해당 품목 제조업무정지: 번호둘정'),
  ('u-neighbor', 'admin-action', '이웃제약(주)', '{other}', '경고'),
  ('u-nobody', 'admin-action', '허가없음(주)', '{other}', '경고'),
  ('u-consign', 'admin-action', '홀로제약(주)', '{dosage_form}', '해당 제형 제조업무정지'),
  ('u-held', 'admin-action', '홀로제약(주)', '{other}', '공개 전 처분'),
  ('u-dup', 'recall-quality', '홀로제약(주)', '{items}', '겹친 회수');
update d8 set open = false where id in ('u-held', 'u-dup');
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json, ingested_at)
  select id, 'MFDS', kind, t.day(-2), case when kind = 'admin-action' then '[행정처분] ' else '[회수·판매중지] ' end || title || ' — ' || firm, firm, 'https://example.test/' || id, '{}', now() - interval '2 days' from d8;
insert into public.findings (finding_id, raw_signal_id, document_id, finding_text, finding_text_ko, finding_language, scope_status, review_status, source, document_type, firm_name)
  select 'f-' || id, id, 'admin-' || id, '원문', case when open then '사유' else '' end, case when open then 'KO' else 'EN' end, 'ok', 'accepted', 'MFDS', kind, firm from d8;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version) select id, kind, firm, scopes, '{}', repeat('1', 64), 't' from d8;
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name) values
  ('u-api2', 1, null, 'none', 'holder', '다른나트륨', '주식회사 홀로제약'), ('u-item', 1, '810000001', 'name', 'holder', '홀로정', '홀로제약(주)'),
  ('u-other-no', 1, '810000002', 'name', 'holder', '번호둘정', '홀로제약(주)');

create function t.reach(p_id text, p_firm text default '홀로제약') returns jsonb language sql as $$ select coalesce(t.item('mfds-raw:' || p_id, p_firm) -> 'reach', 'null') $$;
create function t.strip(p jsonb) returns jsonb language sql as $$ select coalesce(jsonb_agg(i order by n), '[]') from jsonb_array_elements(p) with ordinality x(i, n)
  where not coalesce(i -> 'reach' ? 'unplaced', false) $$;
create temp table f8 as select unnest(array['홀로제약', '맡김제약', '이웃제약', '영국제약', '가상제약', '예시제조', '무균제약']) as f;
-- 앞의 모양: 두 처분이 말없이 빠진다
select t.ok(t.reach(x) = 'null', '248 앞에는 없다 ' || x) from unnest(array['u-api', 'u-attach', 'u-recall']) x;
insert into t.snap select 'v7:' || f, public.member_signal_list_for(null, f), null from f8;
\ir ../../web/migrations/248_member_signal_own_unplaced.sql

-- ① 나머지 전부. firm 이 아니고 제목은 원문 그대로, 제품을 지어내지 않는다
select t.ok(t.reach('u-api') = '["unplaced", "api"]' and t.reach('u-attach') = '["unplaced"]' and t.reach('u-recall') = '["unplaced"]', '세 건이 나온다 ' || t.reach('u-api')::text);
select t.ok(t.item('mfds-raw:u-attach', '홀로제약') ->> 'title' like E'%붙임 참조 — 홀로제약(주)' and coalesce(t.item('mfds-raw:u-attach', '홀로제약') -> 'match', '{}') = '{}'
        and coalesce(t.item('mfds-raw:u-attach', '홀로제약') -> 'unlisted_items', '[]') in ('[]', 'null'), '제목 그대로, 제품 없음');
-- ② 이름을 읽은 원료 처분은 허가 목록에 없는 제품 + 원료 표시
select t.ok(t.reach('u-api2') = '["unlisted_item", "api"]' and t.item('mfds-raw:u-api2', '홀로제약') -> 'unlisted_items' = '["다른나트륨"]', '이름을 읽은 원료 처분');
select t.ok(t.reach('u-firm') = '["firm"]' and t.reach('u-item') = 'null' and t.item('mfds-raw:u-item', '홀로제약') #> '{match,seqs}' = '["810000001"]' and t.reach('u-consign') = '["dosage_form"]', '이미 걸린 것은 그대로');
select t.ok(t.reach('u-neighbor') = 'null' and t.reach('u-neighbor', '이웃제약') = '["unplaced"]' and t.reach('u-api', '이웃제약') = 'null', '다른 회사 것은 없다');
select t.ok(t.reach('u-held') = 'null' and t.reach('u-dup') = 'null', '공개 전은 싣지 않는다');
-- 다른 줄은 순서까지 그대로다(원료 표시만 더해진다)
select t.ok((select jsonb_agg(case when i ->> 'id' = 'mfds-raw:u-api2' then jsonb_set(i, '{reach}', '["unlisted_item"]') else i end order by n)
               from jsonb_array_elements(t.strip(t.items(f))) with ordinality x(i, n)) is not distinct from
            (select jsonb_agg(i order by n) from t.snap s, jsonb_array_elements(s.list -> 'items') with ordinality x(i, n) where s.label = 'v7:' || f), '다른 줄 ' || f) from f8;

-- 맡긴 회사와 받은 회사를 함께 등록해도 처분받은 회사의 줄이 남는다. 일부 허가번호로만 등록해 제품이 목록에 없어도 나온다
insert into auth.users values ('00000000-0000-0000-0000-0000000000c1', now()), ('00000000-0000-0000-0000-0000000000c2', now());
insert into public.member_item (user_id, kind, item_key, label, created_at) values
  ('00000000-0000-0000-0000-0000000000c1', 'company', '홀로제약|51', '홀로제약(주)', now() - interval '60 days'),
  ('00000000-0000-0000-0000-0000000000c2', 'company', '맡김제약|53', '맡김제약(주)', now() - interval '60 days');
create temp table m8 as select u, i ->> 'id' as id, i from unnest(array['c1', 'c2']) u,
  jsonb_array_elements(public.member_signal_list_for(('00000000-0000-0000-0000-0000000000' || u)::uuid) -> 'items') i;
select t.ok((select i -> 'reach' from m8 where u = 'c1' and id = 'mfds-raw:u-other-no') = '["unplaced"]' or (select i #> '{match,seqs}' from m8 where u = 'c1' and id = 'mfds-raw:u-other-no') = '["810000002"]',
            '등록한 허가번호 밖의 제품이 받은 처분도 나온다');
select t.ok((select count(*) from m8 where u = 'c1' and id in ('mfds-raw:u-api', 'mfds-raw:u-attach', 'mfds-raw:u-recall')) = 3 and not exists (select 1 from m8 where u = 'c2' and i -> 'reach' ? 'unplaced'), '회원으로 불러도 같다');

-- ⑤ 알림 메일: 제품이 없어도 새 소식으로 간다. 발송 작업의 규칙은 check_member_todos.py 가 본다
insert into public.member_alert_pref (user_id, enabled, lang, enabled_at) values ('00000000-0000-0000-0000-0000000000c1', true, 'ko', now() - interval '60 days');
create temp table mail8 as select * from public.member_alert_inputs();
drop table t.mail;
create table t.mail as select to_jsonb(mail8) as j from mail8 where exists (select 1 from jsonb_array_elements(mail8.signals) s where s ->> 'id' = 'mfds-raw:u-api');
select t.ok((select count(*) from t.mail) = 1 and not (select j -> 'seen' ? 'mfds-raw:u-api' or j -> 'seen' ? 'mfds-raw:u-attach' from t.mail), '메일 입력에 새 소식으로');

-- ④ 점검: 몇 곳씩 이어 부르고, 나오지 않는 것만 문서 번호로
create function t.miss(p_size integer default 3) returns jsonb language plpgsql as $$
declare a text := ''; r jsonb; o jsonb := '[]'; n integer := 0;
begin
  loop
    r := public.member_signal_own_missing(a, p_size);
    exit when (r ->> 'firms')::int = 0;
    o := o || (r -> 'missing'); n := n + (r ->> 'firms')::int; a := r ->> 'next';
  end loop;
  return jsonb_build_object('firms', n, 'missing', (select coalesce(jsonb_agg(x ->> 'why' || ' ' || (x ->> 'doc') order by x ->> 'doc'), '[]') from jsonb_array_elements(o) x where x ->> 'doc' like 'admin-u-%'));
end $$;
select t.ok(t.miss() -> 'missing' = '["unpublished admin-u-dup", "unpublished admin-u-held"]' and t.miss(1) = t.miss(20), '공개 전만 남는다 ' || t.miss()::text);
insert into public.findings_supersessions values ('u-dup', '["f-u-recall"]');
select t.ok(t.miss() -> 'missing' = '["unpublished admin-u-held"]', '남긴 쪽이 나오면 겹친 글은 세지 않는다');
update public.findings_supersessions set superseded_by = '["f-u-held"]';
select t.ok(t.miss() -> 'missing' = '["duplicate admin-u-dup", "unpublished admin-u-held"]', '남긴 쪽도 나오지 않으면 센다');
select t.ok(public.member_signal_own_missing('', 3)::text !~ '제약\(주\)' and (public.member_signal_own_missing('', 20) -> 'missing')::text !~ '제약', '업체 이름을 싣지 않는다');
select t.ok(not has_function_privilege(r, 'public.member_signal_own_missing(text, integer)', 'execute') and not has_function_privilege(r, 'public.member_signal_list_for(uuid, text)', 'execute'), '권한 ' || r)
  from unnest(array['anon', 'authenticated']) r;
select t.ok(has_function_privilege('service_role', 'public.member_signal_own_missing(text, integer)', 'execute'), '작업은 부른다');

-- 두 번 올리기, 되돌리기(글자까지 앞과 같다), 다시 올리기
create temp table body as select pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure) as d;
\ir ../../web/migrations/248_member_signal_own_unplaced.sql
select t.ok(d = pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure), '두 번 올려도 같다') from body;
\ir ../../web/migrations/rollback/248_member_signal_own_unplaced_down.sql
select t.ok(s.list -> 'items' = t.items(f), '되돌리면 앞과 같다 ' || f) from f8 join t.snap s on s.label = 'v7:' || f;
select t.ok(to_regprocedure('public.member_signal_own_missing(text, integer)') is null, '남는 것이 없다');
select t.refuses($q$do $x$ begin if position('own_unplaced' in pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure)) = 0 then raise exception '지워졌다'; end if; end $x$ $q$, '지워졌다');
-- 되돌리면 그 자리의 점검이 빠진 것을 말해 준다: 옛 목록 함수에 점검 함수만 있을 때
\ir ../../web/migrations/248_member_signal_own_unplaced.sql
do $$ begin execute replace(pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure), 'union select raw_signal_id from own_unplaced) x', ') x'); end $$;
select t.ok(t.miss() -> 'missing' @> '["not_shown admin-u-api", "not_shown admin-u-attach", "not_shown admin-u-recall", "not_shown admin-u-neighbor"]', '옛 목록이면 점검이 잡는다 ' || t.miss()::text);
do $$ begin execute (select d from body); end $$;

-- 245·247 을 나중에 올려도 같다. 245 → 248 순서도 같은 본문이 된다
insert into t.snap select 'v8:' || f, public.member_signal_list_for(null, f), null from f8;
\ir ../../web/migrations/245_mfds_permit_validity.sql
\ir ../../web/migrations/247_member_firm_makers.sql
select t.ok(s.list -> 'items' = t.items(f), '245·247 뒤에도 같다 ' || f) from f8 join t.snap s on s.label = 'v8:' || f;
create temp table body2 as select pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure) as d;
\ir ../../web/migrations/rollback/248_member_signal_own_unplaced_down.sql
\ir ../../web/migrations/248_member_signal_own_unplaced.sql
select t.ok(d = pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure), '245 뒤에 올려도 같은 본문') from body2;
\echo '248 확인 끝'
