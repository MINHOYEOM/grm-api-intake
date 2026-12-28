\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 130 위에 214 를 얹어 저장·보존·권한·되돌리기를 돌린다. 값은 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated;
alter default privileges in schema public grant all on tables to anon, authenticated;

\ir ../../web/migrations/130_intake_exclusion_ledger.sql

create function pg_temp.rec(p_id text, p_reason text, p_ver text, p_day text, p_est text, p_detail text)
returns integer language sql as $$
  select public.intake_exclusion_record(jsonb_build_array(jsonb_build_object(
    'source', 'FDA 483', 'document_id', p_id, 'reason_code', p_reason, 'rule_version', p_ver,
    'basis', 'text', 'seen_on', p_day, 'establishment_type', p_est, 'rule_detail', p_detail))) $$;
create function pg_temp.want(p_id text, p_est text, p_detail text, p_day date) returns void language plpgsql as $$
declare r record;
begin
  select establishment_type e, rule_detail d, last_seen s, first_seen f into r
    from public.intake_exclusion where document_id = p_id;
  if r.e is distinct from p_est or r.d is distinct from p_detail or r.s is distinct from p_day
     or r.f <> date '2026-12-01' then
    raise exception '% 기대 (%, %, %) 실제 %', p_id, p_est, p_detail, p_day, r;
  end if;
end $$;

-- 214 전: 새 키를 보내도 130 함수는 그대로 저장한다(코드가 먼저 나가도 안전)
select pg_temp.rec('a', 'out_of_scope_type', 'v1aaaa', '2026-12-01', 'Blood Bank', 'blood');
\ir ../../web/migrations/214_intake_exclusion_evidence.sql
\ir ../../web/migrations/214_intake_exclusion_evidence.sql
select pg_temp.want('a', null, null, '2026-12-01');

-- 이미 적힌 행도 다음 실행이 다시 적으면 채워진다
select pg_temp.rec('a', 'out_of_scope_type', 'v1aaaa', '2026-12-02', 'Blood Bank', 'blood');
select pg_temp.want('a', 'Blood Bank', 'blood', '2026-12-02');
-- '마지막 본 날'만 고칠 때 빈 값이 와도 적힌 값을 지킨다
select pg_temp.rec('a', 'out_of_scope_type', 'v1aaaa', '2026-12-03', null, '');
select pg_temp.want('a', 'Blood Bank', 'blood', '2026-12-03');
-- 판정이 달라지면 옛 낱말은 남기지 않는다
select pg_temp.rec('a', 'unrelated_domain', 'v2bbbb', '2026-12-04', 'Manufacturer', null);
select pg_temp.want('a', 'Manufacturer', null, '2026-12-04');

-- 권한: service_role 은 되고 anon·authenticated 는 안 된다
set role service_role;
select public.intake_exclusion_record('[{"source":"s","document_id":"b","reason_code":"ab","rule_version":"vvvv"}]');
reset role;
do $$ begin
  if has_function_privilege('anon', 'public.intake_exclusion_record(jsonb)', 'execute')
     or has_function_privilege('authenticated', 'public.intake_exclusion_record(jsonb)', 'execute')
     or has_table_privilege('anon', 'public.intake_exclusion', 'select')
     or has_table_privilege('authenticated', 'public.intake_exclusion', 'select') then
    raise exception '방문자 권한이 열려 있다';
  end if;
end $$;

\ir ../../web/migrations/rollback/214_intake_exclusion_evidence_down.sql
select pg_temp.rec('a', 'unrelated_domain', 'v2bbbb', '2026-12-05', 'Manufacturer', 'food');
do $$ begin
  if exists (select 1 from information_schema.columns where table_name = 'intake_exclusion'
              and column_name in ('establishment_type', 'rule_detail')) then
    raise exception '되돌리기 뒤 열이 남았다';
  end if;
  if (select last_seen from public.intake_exclusion where document_id = 'a') <> date '2026-12-05' then
    raise exception '되돌리기 뒤 기록이 안 된다';
  end if;
end $$;
\echo 'intake_exclusion_evidence: ok'
