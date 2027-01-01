-- 별도 빈 테스트 DB 에서만 실행한다. 245 시험(운영 크기 60,000줄까지) 위에 256(바뀌지 않은 줄은 다시 쓰지 않음)를 얹는다. 품목과 날짜는 지어낸 것이다.
\set ON_ERROR_STOP on
\ir mfds_permit_validity.sql

create function t.wal(p_sql text) returns numeric language plpgsql as $$
declare a pg_lsn := pg_current_wal_insert_lsn(); begin execute p_sql; return pg_wal_lsn_diff(pg_current_wal_insert_lsn(), a); end $$;
create function t.rows_of(p_skip text[], p_change text default null) returns jsonb language sql as $$
  select jsonb_agg(jsonb_build_object('item_seq', v.item_seq, 'valid_until', v.valid_until,
                                      'renew_due', case when v.item_seq = p_change then v.renew_due + 1 else v.renew_due end,
                                      'content_sha', case when v.item_seq = p_change then repeat('d', 64) else v.content_sha end))
    from public.mfds_permit_validity v where v.item_seq like '95%' and v.item_seq <> all(p_skip) $$;
create function t.ren() returns setof jsonb language sql as $$
  select jsonb_build_object('oid', oid, 'seqs', obj -> 'match' -> 'seqs') from public.member_signal_renewals((select array_agg(s) from big_seqs)) order by oid $$;
create temp table w (what text, bytes numeric);

-- 245 의 하루: 바뀐 것 없는 판(950000600 은 빠짐)을 넣고 닫는다 — 같은 줄도 모두 다시 쓴다
insert into w select '245', t.wal($q$select public.mfds_permit_validity_upsert(t.rows_of(array['950000600']), t.day(2)::date)$q$);
select t.ok((public.mfds_permit_validity_finish(t.day(2)::date, 59999, 59999) ->> 'gone')::int = 1, '245 판 닫기');
create temp table r_before as select j from t.ren() j;

\ir ../../web/migrations/256_mfds_permit_validity_no_rewrite.sql
select t.ok((select count(*) from public.mfds_permit_validity where gone_on is not null) = 1
            and (select gone_on from public.mfds_permit_validity where item_seq = '950000600') = t.day(2)::date, '지금 판보다 앞서 본 줄만 gone_on');
select t.ok(not exists (select j from t.ren() j except select j from r_before) and not exists (select j from r_before except select j from t.ren() j), '올려도 기한 줄이 그대로');
select t.ok(public.mfds_permit_item_detail('950000300') -> 'validity' ->> 'seen_on' = t.day(2), '상세의 seen_on 은 판 날짜');
\ir ../../web/migrations/256_mfds_permit_validity_no_rewrite.sql
select t.ok(not exists (select j from t.ren() j except select j from r_before) and not exists (select j from r_before except select j from t.ren() j)
            and (select count(*) from public.mfds_permit_validity where gone_on is not null) = 1, '한 번 더 실행해도 같다');
do $$ begin
  if t.plan(t.src('public.member_signal_renewals(text[])', 'p_seqs', '(select array_agg(s) from big_seqs)')) ~ 'Function Scan' then raise exception '실패: 기한 줄이 표 전체를 훑는다'; end if;
end $$;

-- 256 의 하루: 바뀐 것 없는 판 — 쓰는 줄이 없다
insert into w select '256', t.wal($q$select t.ok(public.mfds_permit_validity_upsert(t.rows_of(array['950000600']), t.day(3)::date) = '{"new": 0, "back": 0, "same": 59999, "failed": [], "changed": 0, "n_failed": 0}', '같은 줄')$q$);
select t.ok(not exists (select 1 from public.mfds_permit_validity where last_seen_on = t.day(3)::date), '같은 줄은 쓰지 않는다');
do $$ declare a numeric := (select bytes from w where what = '245'); b numeric := (select bytes from w where what = '256'); begin
  raise notice '바뀐 것 없는 하루(60,000줄)의 WAL: 245 % kB, 256 % kB', round(a / 1024), round(b / 1024);
  if b * 20 > a then raise exception '실패: 256 가 쓰는 양이 줄지 않았다 (% / %)', b, a; end if;
end $$;

-- 다음 판: 950000010 은 기한이 바뀌고 950000020 은 빠진다
select t.ok(public.mfds_permit_validity_upsert(t.rows_of(array['950000600', '950000020'], '950000010'), t.day(3)::date) ->> 'changed' = '1', '바뀐 줄만 쓴다');
select t.ok((select count(*) from public.mfds_permit_validity where last_seen_on = t.day(3)::date) = 1, '쓴 줄은 하나');
create temp table seqs3 as select array_agg(item_seq) a from public.mfds_permit_validity where item_seq like '95%' and item_seq not in ('950000600', '950000020');
select t.refuses($q$select public.mfds_permit_validity_finish(t.day(3)::date, 59998, 59997, (select a from seqs3))$q$, '품목코드 59998개');
select t.refuses($q$select public.mfds_permit_validity_finish(t.day(3)::date, 59998, 59998, (select array_replace(a, '950000030', '799999999') from seqs3))$q$, '저장된 품목 59997');
select t.ok((select count(*) from public.mfds_permit_validity where gone_on is not null) = 1, '멈춘 판 닫기는 아무것도 적지 않는다');
select t.ok((public.mfds_permit_validity_finish(t.day(3)::date, 59998, 59998, (select a from seqs3)) ->> 'gone_now')::int = 1, '판 닫기: 빠진 줄만 적는다');
select t.ok(public.mfds_permit_item_detail('950000020') -> 'validity' = 'null' and public.mfds_permit_item_detail('950000010') -> 'validity' ->> 'renew_due' = (t.day(-365 + 10 % 765)::date + 1)::text
            and not exists (select 1 from t.ren() j where j -> 'seqs' ? '950000020') and exists (select 1 from t.ren() j where j -> 'seqs' ? '950000010'), '빠진 줄은 화면에서 빠지고 바뀐 줄은 새 값');

-- 빠졌다 돌아온 줄
select t.ok(public.mfds_permit_validity_upsert((select jsonb_agg(jsonb_build_object('item_seq', item_seq, 'valid_until', valid_until, 'renew_due', renew_due, 'content_sha', content_sha))
                                             from public.mfds_permit_validity where item_seq = '950000600'), t.day(4)::date) ->> 'back' = '1', '돌아온 줄');
select t.ok((select gone_on from public.mfds_permit_validity where item_seq = '950000600') is null and public.mfds_permit_item_detail('950000600') -> 'validity' is not null, '돌아오면 바로 보인다');

select t.ok(not has_function_privilege('anon', 'public.mfds_permit_validity_finish(date, integer, integer, text[])', 'execute')
            and not has_function_privilege('authenticated', 'public.mfds_permit_validity_finish(date, integer, integer, text[])', 'execute')
            and has_function_privilege('service_role', 'public.mfds_permit_validity_finish(date, integer, integer, text[])', 'execute')
            and to_regprocedure('public.mfds_permit_validity_finish(date, integer, integer)') is null, '권한, 세 칸 판 닫기는 없다');

-- 되돌리고 다시 올리기 — 화면은 그대로
create temp table r_up as select j from t.ren() j;
\ir ../../web/migrations/rollback/256_mfds_permit_validity_no_rewrite_down.sql
select t.ok(not exists (select j from t.ren() j except select j from r_up) and not exists (select j from r_up except select j from t.ren() j)
            and to_regprocedure('public.mfds_permit_validity_finish(date, integer, integer)') is not null
            and not exists (select 1 from information_schema.columns where table_name = 'mfds_permit_validity' and column_name = 'gone_on'), '되돌려도 기한 줄이 그대로');
\ir ../../web/migrations/256_mfds_permit_validity_no_rewrite.sql
select t.ok(not exists (select j from t.ren() j except select j from r_up) and not exists (select j from r_up except select j from t.ren() j), '다시 올려도 그대로');
\echo '256 확인 끝'
