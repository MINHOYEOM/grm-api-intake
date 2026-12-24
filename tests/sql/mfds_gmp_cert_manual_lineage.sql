\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 208(사람이 정한 잇기)을 142·143·144·204 위에 얹어 본다. 사업자번호는 지어낸 것이다.
do $$ begin   -- 역할은 DB 가 아니라 서버 전체 것이라, 앞 시험이 이미 만들었을 수 있다
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
create table public.findings (firm_name text, firm_key text, document_id text, source text);
create table public.raw_signals (document_id text, source text, raw_json text);
create table public.firm_alias (alias_key text, canonical_key text);
\ir ../../web/migrations/142_mfds_gmp_cert.sql
\ir ../../web/migrations/143_mfds_gmp_cert_link_rules.sql
\ir ../../web/migrations/144_mfds_gmp_cert_new_firm_nodes.sql
\ir ../../web/migrations/204_mfds_gmp_cert_lineage.sql

insert into public.findings values ('(주)셀트리온', '(주)셀트리온', 'd1', 'MFDS'), ('(주)한풍제약', '(주)한풍제약', 'd2', 'MFDS'),
                                   ('한국유니온제약(주)', '한국유니온제약(주)', 'd3', 'MFDS');
insert into public.raw_signals values ('d2', 'MFDS', '{"BIZRNO": "0000000021"}'), ('d3', 'MFDS', '{"BIZRNO": "0000000031"}');
create function public.t_add(p_id text, p_firm text, p_biz text, p_kind text, p_valid date, p_on date) returns void language sql as $$
  insert into public.mfds_gmp_cert (cert_id, firm_name, bizrno, product_kind, valid_until, raw, first_seen_on, last_seen_on, lineage_id)
  values (p_id, p_firm, p_biz, p_kind, p_valid, jsonb_build_object('id', p_id), p_on, p_on, p_id) $$;
select public.t_add('gmpcert-c7a54b4f2f4dfe9ae779ca495f8805235c1ca6a8', '(주)셀트리온', '0000000011', '원료의약품', '2028-02-17', '2026-11-11'),
       public.t_add('gmpcert-d3814ca70b98aec111383dd77c65271eb08c65cc', '한국유니온제약(주)', '0000000031', '완제의약품', '2028-11-22', '2026-11-11'),
       public.t_add('gmpcert-3961c678fae6aa91c4d38380cb8887388ebe8abc', '부광유니파마(주)', '0000000031', '완제의약품', '2028-11-22', '2026-12-03'),
       public.t_add('gmpcert-c29b456e2b46347e8dc4b428953954ddc1aed738', '(주)한풍제약', '0000000021', '완제의약품', '2028-02-15', '2026-11-11'),
       public.t_add('gmpcert-351302a7a8fdb6d1717b8e9dfc473cda894ea38e', '(주)한풍제약', '0000000021', '원료의약품', '2028-02-15', '2026-11-11');
insert into public.mfds_gmp_cert_snapshot (snapshot_on, fetched, distinct_rows, complete) values ('2026-11-11', 4, 4, true);
select public.grm_link_mfds_gmp_cert();

create function public.t_state() returns text language sql as $$
  select md5((select string_agg(concat_ws('|', cert_id, lineage_id, superseded_by, first_seen_on, last_seen_on, firm_key, link_method), ',' order by cert_id)
                from public.mfds_gmp_cert) || (select count(*) from public.mfds_gmp_cert_link_rule)) $$;
create table public.t_mark (name text primary key, v text);
\set f ../../web/migrations/208_mfds_gmp_cert_manual_lineage.sql

-- 받기 전: 멈추고 아무것도 안 바뀐다.
insert into public.t_mark values ('before', public.t_state());
\set ON_ERROR_STOP off
\ir :f
\set ON_ERROR_STOP on
do $$ begin assert public.t_state() = (select v from public.t_mark where name = 'before'), 'changed before load'; end $$;

-- 다시 받은 상태
select public.t_add('gmpcert-af0477dc433509ea215e522d63835ac5da68300c', '(주)셀트리온', '0000000011', '원료의약품', '2028-02-17', '2026-12-25'),
       public.t_add('gmpcert-e988deffc6c85eed2ed32d83ffbc3b4a34a265f2', '(주)셀트리온', '0000000011', '원료의약품', '2028-02-17', '2026-12-25'),
       public.t_add('gmpcert-d68933cd37908290f0a945cefc09d7c0e2fb1273', '부광유니파마(주)', '0000000031', '완제의약품', '2028-11-22', '2026-12-25'),
       public.t_add('gmpcert-c223947dc84c414561f8ad3d6cf7693ab33f74a0', '(주)한풍제약', '0000000022', '완제의약품', '2028-02-15', '2026-12-25'),
       public.t_add('gmpcert-fe4e5231580996abc7efb17df019ddcb458833e2', '(주)한풍제약', '0000000022', '원료의약품', '2028-02-15', '2026-12-25');
insert into public.mfds_gmp_cert_snapshot (snapshot_on, fetched, distinct_rows, complete) values ('2026-12-25', 5, 5, true);
select public.grm_link_mfds_gmp_cert();
do $$ begin assert (select count(*) from public.mfds_gmp_cert_public()) = 8, 'seed'; end $$;
insert into public.t_mark values ('loaded', public.t_state());

-- 기대와 다른 값이 하나라도 있으면 전부 그대로다: 유효기한이 다름 / 한풍제약 번호가 둘로 갈림.
update public.mfds_gmp_cert set valid_until = '2028-02-18' where cert_id like 'gmpcert-af0477dc%';
\set ON_ERROR_STOP off
\ir :f
\set ON_ERROR_STOP on
update public.mfds_gmp_cert set valid_until = '2028-02-17' where cert_id like 'gmpcert-af0477dc%';
update public.mfds_gmp_cert set bizrno = '0000000023' where cert_id like 'gmpcert-fe4e5231%';
\set ON_ERROR_STOP off
\ir :f
\set ON_ERROR_STOP on
update public.mfds_gmp_cert set bizrno = '0000000022' where cert_id like 'gmpcert-fe4e5231%';
do $$ begin assert public.t_state() = (select v from public.t_mark where name = 'loaded'), 'changed on mismatch'; end $$;

\ir :f
do $$ begin
  assert (select count(*) from public.mfds_gmp_cert where superseded_by is not null) = 5, 'marked';
  assert (select count(*) from public.mfds_gmp_cert_public()) = 5, 'public';
  assert (select bool_and(listed_now) from public.mfds_gmp_cert_public()), 'listed';
  assert (select count(*) from public.mfds_gmp_cert_public() where firm_key = '(주)한풍제약') = 2, 'hanpoong';
  assert (select count(*) from public.mfds_gmp_cert_public() where firm_key = '한국유니온제약(주)') = 1, 'bukwang';
  assert (select count(*) from public.mfds_gmp_cert_public() where firm_key = '(주)셀트리온') = 2, 'celltrion';
  assert (select bool_and(first_seen_on = '2026-11-11') from public.mfds_gmp_cert where superseded_by is null), 'first seen';
end $$;
insert into public.t_mark values ('applied', public.t_state());
\ir :f
do $$ begin assert public.t_state() = (select v from public.t_mark where name = 'applied'), 'not idempotent'; end $$;

\ir ../../web/migrations/rollback/208_mfds_gmp_cert_manual_lineage_down.sql
do $$ begin assert public.t_state() = (select v from public.t_mark where name = 'loaded'), 'rollback'; end $$;
\ir :f
do $$ begin assert public.t_state() = (select v from public.t_mark where name = 'applied'), 'reapply'; end $$;
\echo 208 ok
