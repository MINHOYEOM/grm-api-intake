\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 205(업체 화면 적합판정)를 142·143·144·204 위에 실제로 얹어 본다. 값은 모두 지어낸 것이다.
-- 확인: 이름 OR 업체 키 잇기 · 옛 표기(superseded_by) 빼기 · 최신 완전 스냅샷 + 95% 안전판 · 같은 줄 하나로 · 사업자번호 미반환 · 되돌리기.
-- 역할은 클러스터 전체라 같은 작업의 앞 단계가 이미 만들었을 수 있다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
create table public.findings (
  finding_id bigserial, raw_signal_id text, document_id text, document_type text, source text,
  firm_name text, firm_key text, published_date text, inspection_date text,
  finding_text text, finding_text_ko text, finding_language text, scope_status text, review_status text);
create table public.raw_signals (raw_signal_id text, document_id text, source text, raw_json text);
create table public.firm_alias (alias_key text primary key, canonical_key text not null);
alter default privileges in schema public grant execute on functions to anon, authenticated;

-- 운영과 같은 정의(105·178) — 이 둘만 있으면 205 가 돈다.
create or replace function public.grm_firm_group_keys(p_key text)
returns text[] language sql stable security definer set search_path = public as $$
  with c as (select coalesce((select a.canonical_key from public.firm_alias a where a.alias_key = p_key), p_key) as ck)
  select array(select ck from c union select a.alias_key from public.firm_alias a, c where a.canonical_key = c.ck);
$$;
create or replace function public.grm_firm_event_key(p_name text)
returns text language sql stable set search_path = public as $$
  select coalesce((select a.canonical_key from public.firm_alias a where a.alias_key = z.v), z.v)
    from (select nullif(regexp_replace(regexp_replace(coalesce(p_name, ''), '\(\s*[주유사]\s*\)|㈜|주식회사|유한회사', '', 'g'),
                                       '[\s.,]+', '', 'g'), '') as v) z;
$$;

\ir ../../web/migrations/142_mfds_gmp_cert.sql
\ir ../../web/migrations/143_mfds_gmp_cert_link_rules.sql
\ir ../../web/migrations/144_mfds_gmp_cert_new_firm_nodes.sql
\ir ../../web/migrations/204_mfds_gmp_cert_lineage.sql
\ir ../../web/migrations/205_firm_mfds_cert_by_firm_key.sql

-- 가제약: 공개 식약처 문서 하나(이름으로 잇는 길). 바제약: 문서 없음(업체 키로만 잇는 길).
insert into public.findings (raw_signal_id, document_id, document_type, source, firm_name, firm_key, published_date,
                             finding_text, finding_text_ko, finding_language, scope_status, review_status)
  values ('r1', 'd1', 'gmp-inspection', 'MFDS', '(주)가제약', '가제약', '2026-01-01', '', '지적', 'KO', 'ok', 'ok');
insert into public.raw_signals values ('r1', 'd1', 'MFDS', '{}');

create function public.t_id(n integer) returns text language sql immutable as $$ select 'gmpcert-' || lpad(n::text, 40, '0') $$;
-- 1 가제약 정상 · 5 같은 줄(같은 사업자번호·네 칸 같음, 옛 이름, 업체 키로 이어짐, 먼저 처음 봄) → 1 로 묶인다
-- 2 바제약 업체 키로만 · 3 옛 표기(4 가 새 표기) · 6 원천에서 사라진 행(11-11 에만 봄) · 7 기한 지남
insert into public.mfds_gmp_cert (cert_id, firm_name, bizrno, factory_addr, product_kind, dosage_group, valid_until, raw,
                                  first_seen_on, last_seen_on, firm_key) values
  (public.t_id(1), '가제약',       '1000000001', '가시 1', '완제의약품', '비무균', '2099-01-01', '{}', '2026-06-01', '2026-12-01', null),
  (public.t_id(5), '가제약옛이름', '1000000001', '가시 1', '완제의약품', '비무균', '2099-01-01', '{}', '2026-01-01', '2026-12-01', '가제약'),
  (public.t_id(2), '바제약 공장',  '2000000002', '바시 2', '원료의약품', '',       '2099-03-01', '{}', '2026-06-01', '2026-12-01', '바제약'),
  (public.t_id(3), '가제약',       '1000000001', '가시 9', '완제의약품', '',       '2099-04-01', '{}', '2026-06-01', '2026-11-11', null),
  (public.t_id(4), '가제약',       '1000000001', '가시 9', '완제의약품', '무균',   '2099-04-01', '{}', '2026-06-01', '2026-12-01', null),
  (public.t_id(6), '가제약',       '1000000001', '가시 6', '완제의약품', '비무균', '2099-02-01', '{}', '2026-06-01', '2026-11-11', null),
  (public.t_id(7), '가제약',       '1000000001', '가시 7', '완제의약품', '비무균', '2020-01-01', '{}', '2019-06-01', '2026-12-01', null);
update public.mfds_gmp_cert set lineage_id = cert_id where lineage_id is null;
update public.mfds_gmp_cert set lineage_id = public.t_id(3) where cert_id = public.t_id(4);
select public.grm_mfds_gmp_cert_supersede(jsonb_build_object(public.t_id(3), public.t_id(4)));

create function public.t_certs(p_key text) returns jsonb language sql as $$
  select public.firm_mfds_timeline(p_key) -> 'certs'
$$;
create function public.t_n(p_key text) returns integer language sql as $$ select jsonb_array_length(public.t_certs(p_key)) $$;

do $$ begin
  assert (select superseded_by from public.mfds_gmp_cert where cert_id = public.t_id(3)) = public.t_id(4), 'supersede seed';

  -- 스냅샷 기록 없음 → 거름 끔: 가제약 = 1(5 묶임)·4·6 (3 옛 표기·7 기한 지남은 빠짐), 바제약 = 2.
  assert public.t_n('가제약') = 3, 'no snapshot: ' || public.t_certs('가제약')::text;
  assert public.t_n('바제약') = 1, 'firm key link';
  assert public.t_certs('바제약') -> 0 ->> 'firm_name' = '바제약 공장', 'firm_name';
  assert not exists (select 1 from jsonb_array_elements(public.t_certs('가제약')) e where e ->> 'address' = '가시 9' and e ->> 'dosage_group' is null), 'old label hidden';
  -- 같은 줄은 하나, 대표는 가장 최근에 처음 본 행(이름 '가제약').
  assert (select count(*) from jsonb_array_elements(public.t_certs('가제약')) e where e ->> 'address' = '가시 1') = 1, 'collapse';
  assert (select e ->> 'firm_name' from jsonb_array_elements(public.t_certs('가제약')) e where e ->> 'address' = '가시 1') = '가제약', 'representative';
  -- 사업자번호는 어디에도 돌려주지 않는다.
  assert public.firm_mfds_timeline('가제약')::text !~ '1000000001' and public.firm_mfds_timeline('바제약')::text !~ '2000000002', 'bizrno leaked';
  assert not exists (select 1 from jsonb_array_elements(public.t_certs('가제약')) e, jsonb_object_keys(e) k
                      where k not in ('valid_until', 'product_kind', 'dosage_group', 'address', 'firm_name')), 'keys';
end $$;

-- 12-01 완전 스냅샷, 그날 이후 본 행 5(1·5·2·4·7) / total 5 = 100% → 거름 켬: 6 이 빠진다.
insert into public.mfds_gmp_cert_snapshot (snapshot_on, total_count, fetched, distinct_rows, complete) values ('2026-12-01', 5, 5, 5, true);
do $$ begin
  assert public.t_n('가제약') = 2, 'filter on: ' || public.t_certs('가제약')::text;
  assert not exists (select 1 from jsonb_array_elements(public.t_certs('가제약')) e where e ->> 'address' = '가시 6'), 'stale row';
  assert public.t_n('바제약') = 1, 'firm key link with filter';
end $$;

-- total 6 → 5/6 = 83% < 95% → 끔(일부만 갱신된 채 기록이 남은 꼴).
update public.mfds_gmp_cert_snapshot set total_count = 6 where snapshot_on = '2026-12-01';
do $$ begin assert public.t_n('가제약') = 3, 'below 95%: ' || public.t_certs('가제약')::text; end $$;
update public.mfds_gmp_cert_snapshot set total_count = null where snapshot_on = '2026-12-01';
do $$ begin assert public.t_n('가제약') = 3, 'total null'; end $$;
update public.mfds_gmp_cert_snapshot set total_count = 0 where snapshot_on = '2026-12-01';
do $$ begin assert public.t_n('가제약') = 3, 'total zero'; end $$;

-- 더 늦은 미완료 스냅샷은 무시하고 12-01 을 쓴다.
update public.mfds_gmp_cert_snapshot set total_count = 5 where snapshot_on = '2026-12-01';
insert into public.mfds_gmp_cert_snapshot (snapshot_on, total_count, fetched, distinct_rows, complete) values ('2026-12-20', 5, 1, 1, false);
do $$ begin assert public.t_n('가제약') = 2, 'incomplete ignored'; end $$;

-- 더 늦은 완전 스냅샷인데 그날 본 행이 새 행 하나뿐(12-03 꼴) → 끔.
insert into public.mfds_gmp_cert (cert_id, firm_name, bizrno, factory_addr, product_kind, dosage_group, valid_until, raw,
                                  first_seen_on, last_seen_on, lineage_id)
  values (public.t_id(8), '하제약', '8000000008', '하시 8', '완제의약품', '', '2099-01-01', '{}', '2026-12-21', '2026-12-21', public.t_id(8));
insert into public.mfds_gmp_cert_snapshot (snapshot_on, total_count, fetched, distinct_rows, complete) values ('2026-12-21', 6, 6, 6, true);
do $$ begin assert public.t_n('가제약') = 3, 'only new rows seen: ' || public.t_certs('가제약')::text; end $$;

-- 권한은 203 과 같다(함수 자체를 새로 만들지 않았으므로 기본 권한이 그대로).
do $$ begin
  assert has_function_privilege('anon', 'public.firm_mfds_timeline(text)', 'execute'), 'anon execute';
end $$;

-- 되돌리기: 203 본문으로 — 이름으로만 잇고 firm_name 키가 없다.
\ir ../../web/migrations/rollback/205_firm_mfds_cert_by_firm_key_down.sql
do $$ begin
  assert public.t_n('바제약') = 0, 'rollback: firm key link gone';
  assert not (public.t_certs('가제약') -> 0 ? 'firm_name'), 'rollback: no firm_name';
end $$;
\echo firm_mfds_cert_timeline OK
