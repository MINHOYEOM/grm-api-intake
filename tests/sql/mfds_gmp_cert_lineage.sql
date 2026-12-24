\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 206(적합판정 표기 잇기)을 142·143·144 위에 실제로 얹어 본다. 값은 모두 지어낸 것이다.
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
select public.grm_link_mfds_gmp_cert();
insert into public.mfds_gmp_cert_snapshot (snapshot_on, fetched, distinct_rows, complete) values ('2026-11-11', 4, 4, true);

create table public.t_pub  as select * from public.mfds_gmp_cert_public();
create table public.t_new  as select * from public.mfds_gmp_cert_new_firms_public();
create table public.t_view as select * from public.kg_firm_mfds_gmp_cert;
create table public.t_rows as select cert_id, raw, first_seen_on, last_seen_on from public.mfds_gmp_cert;

\ir ../../web/migrations/206_mfds_gmp_cert_lineage.sql
\ir ../../web/migrations/206_mfds_gmp_cert_lineage.sql

-- 적용만으로는 읽히는 값이 그대로다.
do $$ begin
  assert (select count(*) from public.t_pub) = 3 and (select count(*) from public.t_new) = 1, 'seed';
  assert not exists ((table public.t_pub except select * from public.mfds_gmp_cert_public())
             union all (select * from public.mfds_gmp_cert_public() except table public.t_pub)), 'public changed';
  assert not exists ((table public.t_new except select * from public.mfds_gmp_cert_new_firms_public())
             union all (select * from public.mfds_gmp_cert_new_firms_public() except table public.t_new)), 'new firms changed';
  assert not exists ((table public.t_view except select * from public.kg_firm_mfds_gmp_cert)
             union all (select * from public.kg_firm_mfds_gmp_cert except table public.t_view)), 'view changed';
  assert not exists (select 1 from public.mfds_gmp_cert where lineage_id is distinct from cert_id or superseded_by is not null), 'backfill';
end $$;

-- 새 표기를 넣는다: 11~13 은 1~3 의 새 표기. 표시 전까지는 옛 행도 남아 있다.
insert into public.mfds_gmp_cert (cert_id, firm_name, product_kind, dosage_group, valid_until, raw, first_seen_on, last_seen_on, lineage_id)
  select public.t_id(n + 10), firm_name, product_kind, '비무균', valid_until, raw || '{"g": 1}', first_seen_on, '2026-12-24', lineage_id
    from public.mfds_gmp_cert, generate_series(1, 3) n where cert_id = public.t_id(n);
do $$ declare n integer; begin
  -- 다른 묶음·자기 자신·없는 행은 고치지 않는다.
  assert public.grm_mfds_gmp_cert_supersede(jsonb_build_object(
    public.t_id(4), public.t_id(11), public.t_id(1), public.t_id(1), public.t_id(99), public.t_id(11))) = 0, 'guard';
  assert public.grm_mfds_gmp_cert_supersede(null) = 0, 'null';
  n := public.grm_mfds_gmp_cert_supersede(jsonb_build_object(
    public.t_id(1), public.t_id(11), public.t_id(2), public.t_id(12), public.t_id(3), public.t_id(13)));
  assert n = 3, 'marked ' || n;
  -- 옛 표기로 되돌려 잇는 것(고리)은 막힌다.
  assert public.grm_mfds_gmp_cert_supersede(jsonb_build_object(public.t_id(11), public.t_id(1))) = 0, 'cycle';
end $$;
select public.grm_link_mfds_gmp_cert();

do $$ begin
  assert not exists (select 1 from public.t_rows t join public.mfds_gmp_cert c using (cert_id)
    where (t.raw, t.first_seen_on, t.last_seen_on) is distinct from (c.raw, c.first_seen_on, c.last_seen_on)), 'old rows rewritten';
  -- 스냅샷 전(적재가 끊긴 상태): 새 표기만 보이고 '현재 목록에 있음'이 유지된다.
  assert (select count(*) = 3 and count(*) filter (where dosage_group = '비무균' and listed_now) = 2
            and count(*) filter (where listed_now) = 3 from public.mfds_gmp_cert_public()), 'public before snapshot';
  assert (select count(*) = 1 and bool_and(cert_count = 1 and listed_now) from public.mfds_gmp_cert_new_firms_public()), 'double count';
end $$;

-- 덜 받은 스냅샷은 기준이 되지 않는다.
insert into public.mfds_gmp_cert_snapshot (snapshot_on, fetched, distinct_rows, complete) values ('2026-12-25', 1, 1, false);
do $$ begin
  assert (select bool_and(measured_on = '2026-11-11') from public.mfds_gmp_cert_public()), 'incomplete snapshot used';
end $$;
delete from public.mfds_gmp_cert_snapshot where not complete;
insert into public.mfds_gmp_cert_snapshot (snapshot_on, fetched, distinct_rows, complete) values ('2026-12-24', 3, 3, true);
do $$ begin
  assert (select count(*) = 3 and count(*) filter (where listed_now) = 2 from public.mfds_gmp_cert_public()), 'public after snapshot';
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
\ir ../../web/migrations/rollback/206_mfds_gmp_cert_lineage_down.sql
do $$ begin
  assert (select count(*) from public.mfds_gmp_cert) = 7, 'rows lost';
  assert (select count(*) from public.mfds_gmp_cert_public()) = 5, 'rollback public';
  assert not exists (select 1 from information_schema.columns
                     where table_name = 'mfds_gmp_cert' and column_name in ('lineage_id', 'superseded_by')), 'columns left';
end $$;
\echo 206 ok
