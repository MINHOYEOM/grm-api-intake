\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 209(적합판정만 있는 업체)을 142·143·144·204 위에 실제로 얹어 본다. 값은 모두 지어낸 것이다
-- (에스케이바이오텍(주) 이름만 209 의 연결 규칙을 돌려 보려고 쓴다. 번호·주소는 지어낸 것).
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

-- 운영과 같은 정의(105·178).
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

-- 가제약: 공개 문서 있음. 나약품: 반려 문서만(업체 키로 이어짐). gamma: 영문 업체(규칙으로 이어짐).
insert into public.findings (raw_signal_id, document_id, document_type, source, firm_name, firm_key, published_date,
                             finding_text, finding_text_ko, finding_language, scope_status, review_status) values
  ('r1', 'd1', 'gmp-inspection', 'MFDS',   '(주)가제약',  '(주)가제약', '2026-01-01', '', '지적', 'KO', 'ok', 'ok'),
  ('r2', 'd2', 'gmp-inspection', 'MFDS',   '나약품(주)',  '나약품(주)', '2026-01-01', '', '지적', 'KO', 'ok', 'rejected'),
  ('r3', 'd3', '483',            'FDA 483', 'Gamma Inc.', 'gamma',      '2026-01-01', 'x', '지적', 'EN', 'ok', 'ok');

create function public.t_id(n integer) returns text language sql immutable as $$ select 'gmpcert-' || lpad(n::text, 40, '0') $$;
insert into public.mfds_gmp_cert (cert_id, firm_name, bizrno, factory_addr, product_kind, dosage_group, valid_until, raw,
                                  first_seen_on, last_seen_on, firm_key, candidate_firm_key) values
  (public.t_id(1),  '가제약 주식회사', '1000000001', '가시 1',  '완제의약품', '비무균', '2099-01-01', '{}', '2026-12-01', '2026-12-01', null, null),
  (public.t_id(2),  '나약품(주)',      '1000000002', '나시 2',  '원료의약품', '',       '2099-01-01', '{}', '2026-12-01', '2026-12-01', '나약품(주)', null),
  (public.t_id(3),  '감마주식회사',    '1000000003', '감시 3',  '원료의약품', '',       '2099-01-01', '{}', '2026-12-01', '2026-12-01', 'gamma', null),
  -- 다가스: 여는 업체. 5 는 4 와 화면에 나가는 칸이 모두 같다(한 줄), 6 은 기한 지남.
  (public.t_id(4),  '(주)다가스',      '1000000004', '다시 4',  '완제의약품', '가스',   '2099-05-01', '{}', '2026-12-01', '2026-12-01', null, null),
  (public.t_id(5),  '(주)다가스',      '1000000004', '다시 4',  '완제의약품', '가스',   '2099-05-01', '{}', '2026-12-01', '2026-12-01', null, null),
  (public.t_id(6),  '(주)다가스',      '1000000004', '다시 6',  '완제의약품', '가스',   '2020-05-01', '{}', '2026-12-01', '2026-12-01', null, null),
  (public.t_id(7),  '(주)다가스',      '1000000004', '다시 7',  '완제의약품', '가스',   '2099-06-01', '{}', '2026-12-01', '2026-12-01', null, null),
  -- 라산업: 이름은 같은데 번호가 다른 두 업체. 마의료: 번호가 빈 행. 바산소: 다른 업체의 연결 후보.
  (public.t_id(8),  '라산업(주)',      '1000000008', '라시 8',  '완제의약품', '',       '2099-01-01', '{}', '2026-12-01', '2026-12-01', null, null),
  (public.t_id(9),  '(주)라산업',      '1000000009', '라시 9',  '완제의약품', '',       '2099-01-01', '{}', '2026-12-01', '2026-12-01', null, null),
  (public.t_id(10), '마의료(주)',      '',           '',        '완제의약품', '',       '2099-01-01', '{}', '2026-12-01', '2026-12-01', null, null),
  (public.t_id(11), '(주)바산소',      '1000000011', '바시 11', '완제의약품', '',       '2099-01-01', '{}', '2026-12-01', '2026-12-01', null, '(주)가제약'),
  -- 사가스: 최신 목록에 없음(11-11 에만 봄).
  (public.t_id(12), '사가스(주)',      '1000000012', '사시 12', '완제의약품', '',       '2099-01-01', '{}', '2026-11-11', '2026-11-11', null, null),
  -- 감마의 최신 목록에서 사라진 옛 행 — 찾기 건수에 넣지 않는다.
  (public.t_id(14), '감마주식회사',    '1000000003', '감시 14', '원료의약품', '',       '2099-02-01', '{}', '2026-11-11', '2026-11-11', 'gamma', null),
  (public.t_id(13), '에스케이바이오텍(주)', '1000000013', '시험시 13', '원료의약품', '', '2099-01-01', '{}', '2026-12-01', '2026-12-01', null, null);
update public.mfds_gmp_cert set lineage_id = cert_id where lineage_id is null;
create table public.t_rows as select cert_id, firm_name, bizrno, valid_until, raw from public.mfds_gmp_cert;

-- 연결 함수는 판정(이름·번호)을 다시 하므로 시험 자료의 연결을 지우지 않게 규칙 표에도 적어 둔다.
insert into public.mfds_gmp_cert_link_rule (bizrno, cert_firm_name, firm_key, status, method, confidence, evidence) values
  ('1000000003', '감마주식회사', 'gamma',      'confirmed', 'english_name_and_site', 0.90, '시험'),
  ('1000000011', '(주)바산소',   '(주)가제약', 'candidate', 'name_contains',         0.50, '시험');

\ir ../../web/migrations/209_firm_mfds_cert_only.sql
-- 두 번 돌려도 규칙은 하나다.
\ir ../../web/migrations/209_firm_mfds_cert_only.sql

create function public.t_n(p_key text) returns integer language sql as $$
  select jsonb_array_length(public.firm_mfds_cert_only(p_key) -> 'certs') $$;
create function public.t_hits(p_q text) returns text[] language sql as $$
  select coalesce(array_agg(e ->> 'firm_key' order by e ->> 'firm_key'), '{}')
    from jsonb_array_elements(public.mfds_cert_firm_search(p_q, 20) -> 'items') e $$;

do $$ begin
  -- 연결 규칙: 번호는 원장에서 읽어 넣었고 그 행이 이어졌다.
  assert (select count(*) from public.mfds_gmp_cert_link_rule where cert_firm_name = '에스케이바이오텍(주)') = 1, 'rule once';
  assert (select bizrno from public.mfds_gmp_cert_link_rule where cert_firm_name = '에스케이바이오텍(주)') = '1000000013', 'rule bizrno';
  assert (select firm_key from public.mfds_gmp_cert where cert_id = public.t_id(13)) = 'sk biotek (sejong plant)', 'sk linked';
  assert (select firm_key from public.mfds_gmp_cert where cert_id = public.t_id(3)) = 'gamma', 'gamma linked';

  -- 여는 업체: 같은 줄은 하나, 기한 지난 행은 빠진다. 스냅샷 기록이 없으면 사가스도 열린다.
  assert public.t_n('(주)다가스') = 2, 'open: ' || public.firm_mfds_cert_only('(주)다가스')::text;
  assert public.t_n('사가스(주)') = 1, 'no snapshot';
  assert public.firm_mfds_cert_only('(주)다가스') -> 'certs' -> 0 ->> 'valid_until' = '2099-06-01', 'order';
  assert public.firm_mfds_cert_only('(주)다가스') -> 'events' = '[]'::jsonb, 'events';

  -- 열지 않는 업체.
  assert public.t_n('라산업(주)') = 0 and public.t_n('(주)라산업') = 0, 'same name, two firms';
  assert public.t_n('마의료(주)') = 0, 'blank bizrno';
  assert public.t_n('(주)바산소') = 0, 'candidate';
  assert public.t_n('(주)가제약') = 0 and public.t_n('가제약 주식회사') = 0, 'has public document';
  assert public.t_n('나약품(주)') = 0 and public.t_n('감마주식회사') = 0 and public.t_n('에스케이바이오텍(주)') = 0, 'linked';
  assert public.t_n('') = 0 and public.t_n(null) = 0 and public.t_n('없는업체') = 0, 'empty';

  -- 업체 찾기.
  assert public.t_hits('다가스') = array['(주)다가스'], 'search open';
  assert public.t_hits('감마') = array['gamma'], 'search linked by other name';
  assert public.t_hits('나약품') = array['나약품(주)'], 'search rejected only';
  assert public.t_hits('라산업') = '{}' and public.t_hits('마의료') = '{}' and public.t_hits('바산소') = '{}', 'search held';
  assert public.t_hits('가제약') = '{}', 'already in findings_firm_search';
  assert public.t_hits('가') = '{}' and public.t_hits('%%') = '{}' and public.t_hits('__') = '{}', 'short and wildcard';
  assert (public.mfds_cert_firm_search('다가스', 20) -> 'items' -> 0 ->> 'certs')::int = 2, 'search count';

  -- 사업자번호는 어디에도 나가지 않는다.
  assert public.firm_mfds_cert_only('(주)다가스')::text !~ '10000000' and public.mfds_cert_firm_search('다가스', 20)::text !~ '10000000', 'bizrno leaked';

  -- 권한: 공개 함수 둘만 열리고 안쪽 함수는 닫힌다.
  assert has_function_privilege('anon', 'public.firm_mfds_cert_only(text)', 'execute')
     and has_function_privilege('anon', 'public.mfds_cert_firm_search(text, integer)', 'execute'), 'anon execute';
  assert not has_function_privilege('anon', 'public.grm_mfds_cert_only_rows()', 'execute')
     and not has_function_privilege('authenticated', 'public.grm_mfds_cert_only_rows()', 'execute'), 'inner closed';
end $$;

-- 방문자 권한으로도 실제로 돈다(안쪽 함수는 정의자 권한으로 불린다).
set role anon;
select public.firm_mfds_cert_only('(주)다가스'), public.mfds_cert_firm_search('다가스', 5);
reset role;

-- 최신 완전 스냅샷(12-01, 12행 본 상태 / total 12) → 목록에서 사라진 사가스가 빠진다. 95% 아래면 거름을 끈다.
insert into public.mfds_gmp_cert_snapshot (snapshot_on, total_count, fetched, distinct_rows, complete) values ('2026-12-01', 12, 12, 12, true);
do $$ begin assert public.t_n('사가스(주)') = 0 and public.t_n('(주)다가스') = 2 and public.t_hits('사가스') = '{}', 'stale row';
  assert (public.mfds_cert_firm_search('감마', 20) -> 'items' -> 0 ->> 'certs')::int = 1, 'stale linked row counted'; end $$;
update public.mfds_gmp_cert_snapshot set total_count = 20;
do $$ begin assert public.t_n('사가스(주)') = 1, 'below 95%'; end $$;

-- 나중에 같은 이름의 공개 식약처 문서가 들어오면 이 길은 닫히고 업체 화면(205)이 맡는다. 주소 키는 같다.
insert into public.findings (raw_signal_id, document_id, document_type, source, firm_name, firm_key, published_date,
                             finding_text, finding_text_ko, finding_language, scope_status, review_status)
  values ('r9', 'd9', 'gmp-inspection', 'MFDS', '(주)다가스', '(주)다가스', '2026-12-10', '', '지적', 'KO', 'ok', 'ok');
do $$ begin assert public.t_n('(주)다가스') = 0 and public.t_hits('다가스') = '{}', 'document arrived'; end $$;

-- 되돌리기: 함수 셋과 규칙이 없어지고 원천 행은 그대로다.
\ir ../../web/migrations/rollback/209_firm_mfds_cert_only_down.sql
do $$ begin
  assert to_regprocedure('public.firm_mfds_cert_only(text)') is null
     and to_regprocedure('public.mfds_cert_firm_search(text, integer)') is null
     and to_regprocedure('public.grm_mfds_cert_only_rows()') is null, 'rollback functions';
  assert not exists (select 1 from public.mfds_gmp_cert_link_rule where cert_firm_name = '에스케이바이오텍(주)'), 'rollback rule';
  assert (select firm_key from public.mfds_gmp_cert where cert_id = public.t_id(13)) is null, 'rollback link';
  assert not exists (select * from public.t_rows except select cert_id, firm_name, bizrno, valid_until, raw from public.mfds_gmp_cert), 'rows kept';
end $$;
\echo firm_mfds_cert_only OK
