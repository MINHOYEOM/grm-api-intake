\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 204(적합판정 표기 잇기)을 142·143·144 위에 실제로 얹어 본다. 값은 모두 지어낸 것이다.
create role anon;
create role authenticated;
create role service_role bypassrls;
create table public.findings (firm_name text, firm_key text, document_id text, source text);
create table public.raw_signals (document_id text, source text, raw_json text);
create table public.firm_alias (alias_key text, canonical_key text);
-- Supabase 처럼 새 함수에 anon·authenticated 실행 권한이 기본으로 붙게 한다 — 명시 revoke 를 시험한다.
alter default privileges in schema public grant execute on functions to anon, authenticated;

\ir ../../web/migrations/142_mfds_gmp_cert.sql
\ir ../../web/migrations/143_mfds_gmp_cert_link_rules.sql
\ir ../../web/migrations/144_mfds_gmp_cert_new_firm_nodes.sql

create function public.t_id(n integer) returns text language sql immutable as $$ select 'gmpcert-' || lpad(n::text, 40, '0') $$;
insert into public.findings values ('가제약', '가제약', 'd1', 'MFDS');
-- 1·2: 우리 업체와 이어지는 판정서, 3: 우리 목록에 없는 업체, 4: 목록에서 진짜 빠진 판정서
insert into public.mfds_gmp_cert (cert_id, firm_name, product_kind, valid_until, raw, first_seen_on, last_seen_on)
  select public.t_id(n), case when n = 3 then '나제약' else '가제약' end, '완제의약품', date '2028-01-01' + n,
         jsonb_build_object('n', n), '2026-11-11', '2026-11-11' from generate_series(1, 4) n;
-- 5: 자동으로는 안 이어지고 예외 명단(143)으로만 이어지는 판정서, 6: 예외 명단의 후보(화면에 안 나옴)
insert into public.mfds_gmp_cert_link_rule (bizrno, cert_firm_name, firm_key, status, method, confidence, evidence) values
  ('0000000005', '다제약 제2공장', '가제약', 'confirmed', 'name_and_address', 0.90, '시험'),
  ('0000000006', '라제약', '가제약', 'candidate', 'name_contains', 0.50, '시험');
insert into public.mfds_gmp_cert (cert_id, firm_name, bizrno, product_kind, valid_until, raw, first_seen_on, last_seen_on)
  values (public.t_id(5), '다제약 제2공장', '0000000005', '원료의약품', '2028-02-01', '{"n": 5}', '2026-11-11', '2026-11-11'),
         (public.t_id(6), '라제약', '0000000006', '원료의약품', '2028-02-02', '{"n": 6}', '2026-11-11', '2026-11-11');
select public.grm_link_mfds_gmp_cert();
insert into public.mfds_gmp_cert_snapshot (snapshot_on, fetched, distinct_rows, complete) values ('2026-11-11', 6, 6, true);

create table public.t_pub  as select * from public.mfds_gmp_cert_public();
create table public.t_new  as select * from public.mfds_gmp_cert_new_firms_public();
create table public.t_view as select * from public.kg_firm_mfds_gmp_cert;
create table public.t_rows as select cert_id, raw, first_seen_on, last_seen_on from public.mfds_gmp_cert;

\ir ../../web/migrations/204_mfds_gmp_cert_lineage.sql
\ir ../../web/migrations/204_mfds_gmp_cert_lineage.sql

-- 적용만으로는 읽히는 값이 그대로다.
do $$ begin
  assert (select count(*) from public.t_pub) = 4 and (select count(*) from public.t_new) = 1, 'seed';
  assert not exists ((table public.t_pub except select * from public.mfds_gmp_cert_public())
             union all (select * from public.mfds_gmp_cert_public() except table public.t_pub)), 'public changed';
  assert not exists ((table public.t_new except select * from public.mfds_gmp_cert_new_firms_public())
             union all (select * from public.mfds_gmp_cert_new_firms_public() except table public.t_new)), 'new firms changed';
  assert not exists ((table public.t_view except select * from public.kg_firm_mfds_gmp_cert)
             union all (select * from public.kg_firm_mfds_gmp_cert except table public.t_view)), 'view changed';
  assert not exists (select 1 from public.mfds_gmp_cert where lineage_id is distinct from cert_id or superseded_by is not null), 'backfill';
end $$;

-- 새 표기를 넣는다: 11~13·15·16 은 1~3·5·6 의 새 표기. 새 행은 아직 업체와 이어지지 않았다.
insert into public.mfds_gmp_cert (cert_id, firm_name, bizrno, product_kind, dosage_group, valid_until, raw, first_seen_on, last_seen_on, lineage_id)
  select public.t_id(n + 10), firm_name, bizrno, product_kind, '비무균', valid_until, raw || '{"g": 1}', first_seen_on, '2026-12-24', lineage_id
    from public.mfds_gmp_cert, unnest(array[1, 2, 3, 5, 6]) n where cert_id = public.t_id(n);
create function public.t_kept() returns boolean language sql as $$   -- 처음에 보이던 판정서가 하나도 안 빠졌는가
  select not exists (select firm_key, product_kind, valid_until from public.t_pub
                     except select firm_key, product_kind, valid_until from public.mfds_gmp_cert_public())
$$;
do $$ begin
  -- 연결 전(연결 함수가 실패한 상태): 옛 행이 그대로 보인다.
  assert public.t_kept() and (select count(*) from public.mfds_gmp_cert_public()) = 4, 'shrunk before link';
  -- 이때 표시를 불러도 이어져 있던 옛 행은 가려지지 않는다.
  assert public.grm_mfds_gmp_cert_supersede(jsonb_build_object(
    public.t_id(1), public.t_id(11), public.t_id(5), public.t_id(15))) = 0, 'marked while unlinked';
  assert public.t_kept(), 'shrunk by marking';
end $$;
select public.grm_link_mfds_gmp_cert();
do $$ begin
  assert public.t_kept(), 'shrunk after link';
  -- 예외 명단은 사업자번호 + 업체명 기준이라 표기가 바뀐 행에도 같은 연결이 붙는다. 후보는 후보로 남는다.
  assert (select (n.firm_key, n.link_method, n.link_confidence) = (o.firm_key, o.link_method, o.link_confidence)
                 and n.link_method = 'name_and_address'
            from public.mfds_gmp_cert o, public.mfds_gmp_cert n
           where o.cert_id = public.t_id(5) and n.cert_id = public.t_id(15)), 'rule lost';
  assert (select firm_key is null and candidate_firm_key = '가제약' from public.mfds_gmp_cert
           where cert_id = public.t_id(16)), 'candidate lost';
end $$;
do $$ declare n integer; begin
  -- 다른 묶음·자기 자신·없는 행은 고치지 않는다.
  assert public.grm_mfds_gmp_cert_supersede(jsonb_build_object(
    public.t_id(4), public.t_id(11), public.t_id(1), public.t_id(1), public.t_id(99), public.t_id(11))) = 0, 'guard';
  assert public.grm_mfds_gmp_cert_supersede(null) = 0, 'null';
  n := public.grm_mfds_gmp_cert_supersede(jsonb_build_object(
    public.t_id(1), public.t_id(11), public.t_id(2), public.t_id(12), public.t_id(3), public.t_id(13),
    public.t_id(5), public.t_id(15), public.t_id(6), public.t_id(16)));
  assert n = 5, 'marked ' || n;
  -- 옛 표기로 되돌려 잇는 것(고리)은 막힌다.
  assert public.grm_mfds_gmp_cert_supersede(jsonb_build_object(public.t_id(11), public.t_id(1))) = 0, 'cycle';
  assert public.t_kept(), 'shrunk after mark';
end $$;
select public.grm_link_mfds_gmp_cert();

do $$ begin
  assert public.t_kept(), 'shrunk after relink';
  assert not exists (select 1 from public.t_rows t join public.mfds_gmp_cert c using (cert_id)
    where (t.raw, t.first_seen_on, t.last_seen_on) is distinct from (c.raw, c.first_seen_on, c.last_seen_on)), 'old rows rewritten';
  -- 스냅샷 전(적재가 끊긴 상태): 새 표기만 보이고 '현재 목록에 있음'이 유지된다.
  assert (select count(*) = 4 and count(*) filter (where dosage_group = '비무균' and listed_now) = 3
            and count(*) filter (where listed_now) = 4 from public.mfds_gmp_cert_public()), 'public before snapshot';
  assert (select count(*) = 1 and bool_and(cert_count = 1 and listed_now) from public.mfds_gmp_cert_new_firms_public()), 'double count';
end $$;

-- 덜 받은 스냅샷은 기준이 되지 않는다.
insert into public.mfds_gmp_cert_snapshot (snapshot_on, fetched, distinct_rows, complete) values ('2026-12-25', 1, 1, false);
do $$ begin
  assert (select bool_and(measured_on = '2026-11-11') from public.mfds_gmp_cert_public()), 'incomplete snapshot used';
end $$;
delete from public.mfds_gmp_cert_snapshot where not complete;
insert into public.mfds_gmp_cert_snapshot (snapshot_on, fetched, distinct_rows, complete) values ('2026-12-24', 5, 5, true);
do $$ begin
  assert (select count(*) = 4 and count(*) filter (where listed_now) = 3 from public.mfds_gmp_cert_public()), 'public after snapshot';
  assert (select count(*) = 1 from public.kg_firm_mfds_gmp_cert where not listed_now and cert_id = public.t_id(4)), 'view after snapshot';
end $$;

-- 권한
do $$ declare r text; begin
  foreach r in array array['anon', 'authenticated'] loop
    assert not has_function_privilege(r, 'public.grm_mfds_gmp_cert_supersede(jsonb)', 'execute'), r || ' supersede';
    assert has_function_privilege(r, 'public.mfds_gmp_cert_public()', 'execute'), r || ' public';
    assert has_function_privilege(r, 'public.mfds_gmp_cert_new_firms_public()', 'execute'), r || ' new firms';
    assert not has_table_privilege(r, 'public.mfds_gmp_cert', 'select'), r || ' table';
    assert not has_table_privilege(r, 'public.kg_firm_mfds_gmp_cert', 'select'), r || ' view';
  end loop;
  assert has_function_privilege('service_role', 'public.grm_mfds_gmp_cert_supersede(jsonb)', 'execute'), 'service_role';
end $$;

-- 되돌리기: 행은 하나도 잃지 않는다.
\ir ../../web/migrations/rollback/204_mfds_gmp_cert_lineage_down.sql
do $$ begin
  assert (select count(*) from public.mfds_gmp_cert) = 11, 'rows lost';
  assert (select count(*) from public.mfds_gmp_cert_public()) = 7, 'rollback public';
  assert not exists (select 1 from information_schema.columns
                     where table_name = 'mfds_gmp_cert' and column_name in ('lineage_id', 'superseded_by')), 'columns left';
end $$;
\echo 204 ok
