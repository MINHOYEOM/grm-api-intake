\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 202·211·110·112·217 위에 220 을 얹고 되돌리기까지 본다. 값은 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
end $$;
alter default privileges in schema public grant execute on functions to anon, authenticated;
alter default privileges in schema public grant all on tables to anon, authenticated;
create schema cron;
create table cron.job (jobname text primary key, schedule text, command text);
create function cron.schedule(p_name text, p_when text, p_cmd text) returns bigint language sql as $$
  insert into cron.job values (p_name, p_when, p_cmd) returning 1::bigint $$;
create function cron.unschedule(p_name text) returns boolean language sql as $$
  delete from cron.job where jobname = p_name returning true $$;

create table public.findings (
  finding_id text primary key, raw_signal_id text, source text, firm_name text, firm_key text, country_key text, fei text, published_date text,
  finding_text_ko text default '지적', finding_language text default 'EN', scope_status text default 'ok', review_status text default 'ok',
  ingested_at timestamptz not null default '2026-07-20');
create table public.raw_signals (raw_signal_id text primary key, source text default 'FDA Warning Letter', raw_json text);
create table public.raw_signal_versions (raw_signal_id text, version_no integer, valid_to timestamptz);
create table public.fda_inspections (inspection_id bigint, firm_key text, fei_number text, legal_name text, city text, state text,
  country_name text, country_key text, inspection_end_date date);
create table public.import_alert_listing (alert_no text, firm_key text, active boolean, last_seen date);
create table public.firm_event (
  event_id text primary key, event_kind text not null, event_date date not null, occurred_on date, date_basis text not null default 'x',
  entity_key text not null default 'x', fei text, firm_key text, firm_name text, country_key text not null default '',
  match_basis text not null, source_ref text not null, doc_id text, verdict text, center_group text, related_event_id text,
  detail jsonb not null default '{}'::jsonb, refreshed_at timestamptz not null default now());
create table public.axis_fix_backup (id bigserial primary key, table_name text not null, row_key text not null,
  column_name text not null, old_value text, new_value text, reason text not null, changed_at timestamptz not null default now());
create function public.grm_firm_group_keys(p_key text) returns text[] language sql stable as $$ select array[p_key] $$;
create function public.grm_backfill_findings_fei_since(timestamptz) returns integer language sql as $$ select 0 $$;
create function public.grm_backfill_finding_clause_since(timestamptz) returns integer language sql as $$ select 0 $$;
create function public.grm_backfill_finding_clause_mfds_rule_since(timestamptz) returns integer language sql as $$ select 0 $$;

create function public.t_wl(p_ref text, p_firm text, p_body text, p_filled text default null) returns void language sql as $$
  insert into public.raw_signals (raw_signal_id, raw_json) values (p_ref, jsonb_build_object('letter_date', '06/01/2025', 'wl_body_full', p_body)::text);
  insert into public.findings (finding_id, raw_signal_id, source, firm_name, firm_key, country_key, fei, published_date)
  values (p_ref || '-1', p_ref, 'FDA Warning Letter', p_firm, lower(p_firm), 'US', null, '2025-06-01'),
         (p_ref || '-2', p_ref, 'FDA Warning Letter', p_firm, lower(p_firm), 'US', p_filled, '2025-06-01');
  insert into public.firm_event (event_id, event_kind, event_date, firm_key, firm_name, match_basis, source_ref)
  values ('fdawl|' || p_ref, 'fda_warning_letter', '2025-06-10', lower(p_firm), p_firm, 'unmatched', p_ref);
$$;
create function public.t_insp(p_firm text, p_fei text, p_end date) returns void language sql as $$
  insert into public.fda_inspections (firm_key, fei_number, legal_name, country_key, inspection_end_date) values (lower(p_firm), p_fei, p_firm, 'US', p_end) $$;

-- 채우는 꼴: 첫 문장의 FEI + 같은 날 끝난 실사 / 적힌 종료일의 실사가 하나.
select public.t_wl('st', 'Alpha Labs', 'During our inspection, we saw.');                          select public.t_insp('Other Name', '3000000001', '2025-01-10');
select public.t_wl('in', 'Beta Labs', 'FDA inspected your facility from January 6 to 10, 2025.');    select public.t_insp('Beta Labs', '3000000002', '2025-01-10');
select public.t_wl('part', 'Eta Labs', 'FDA inspected your facility from January 6 to 10, 2025.', '3000000008'); select public.t_insp('Eta Labs', '3000000008', '2025-01-10');
-- 비우는 꼴: 문장의 날짜와 다른 실사 / 공장 둘 / 날짜 없음 / 편지에 다른 번호 / 이미 다른 값 / 제외한 편지.
select public.t_wl('st_day', 'Gamma Labs', 'During our inspection, we saw.');                      select public.t_insp('Gamma Labs', '3000000003', '2025-02-10');
select public.t_wl('two', 'Delta Labs', 'FDA inspected your facility from January 6 to 10, 2025.');  select public.t_insp('Delta Labs', '3000000004', '2025-01-10'); select public.t_insp('Delta Labs', '3000000014', '2025-01-10');
select public.t_wl('noday', 'Epsilon Labs', 'During our inspection, we saw.');                     select public.t_insp('Epsilon Labs', '3000000005', '2025-01-10');
select public.t_wl('other', 'Zeta Labs', 'FDA inspected your facility from January 6 to 10, 2025. Your supplier, X, FEI 3000000016, at Y'); select public.t_insp('Zeta Labs', '3000000006', '2025-01-10');
select public.t_wl('diff', 'Theta Labs', 'FDA inspected your facility from January 6 to 10, 2025.', '3000000099'); select public.t_insp('Theta Labs', '3000000009', '2025-01-10');
select public.t_wl('rawsig-201afd62969fb1f842c2ec94', 'Iota Labs', 'FDA inspected your facility from January 6 to 10, 2025.'); select public.t_insp('Iota Labs', '3000000010', '2025-01-10');
-- 483: 같은 FEI·같은 날(st), 같은 FEI·다른 날(st_day).
insert into public.firm_event (event_id, event_kind, event_date, occurred_on, fei, firm_key, firm_name, match_basis, source_ref) values
  ('fda483|a', 'fda_483', '2025-02-01', '2025-01-10', '3000000001', 'site a', 'Site A', 'fei', 'a'),
  ('fda483|b', 'fda_483', '2025-03-01', '2025-02-10', '3000000003', 'site b', 'Site B', 'fei', 'b');

\ir ../../web/migrations/202_firm_event_timeline.sql
\ir ../../web/migrations/211_firm_event_wl_link.sql
\ir ../../web/migrations/110_wl_fei_backfill.sql
\ir ../../web/migrations/112_wl_fei_backfill_narrow.sql
\ir ../../web/migrations/217_wl_fei_recipient_rule.sql
do $$ begin assert (select count(*) from public.grm_firm_event_wl_links()) = 0, 'no links before'; end $$;
\ir ../../web/migrations/220_wl_fei_inspection_statement.sql
\ir ../../web/migrations/220_wl_fei_inspection_statement.sql
insert into public.wl_inspection_statement values
  ('st', '3000000001', '{2025-01-10}', 'FDA inspected your facility, Site A, FEI 3000000001, from January 6 to 10, 2025', 'x'),
  ('st_day', '3000000003', '{2025-01-10}', 'FDA inspected your facility, Site B, FEI 3000000003, from January 6 to 10, 2025', 'x');

do $$ declare bad text; begin
  assert (select count(*) from public.wl_inspection_statement where raw_signal_id like 'rawsig-%') = 162, 'seed';
  assert not exists (select 1 from public.wl_inspection_statement where raw_signal_id like 'rawsig-201afd62969f%'), 'excluded letter';
  -- 같은 FEI·같은 날만 이어진다. FEI 가 같고 날짜가 다른 b 는 그대로 끊겨 있다.
  assert (select string_agg(event_483_id || '-' || wl_event_id || '-' || basis, ',') from public.grm_firm_event_wl_links()) = 'fda483|a-fdawl|st-fei_date', 'links';

  with want(ref, fei, reason) as (values ('st', '3000000001', 'ok_statement'), ('in', '3000000002', 'ok_inspection'), ('part', '3000000008', 'ok_inspection'),
    ('two', null, 'multiple'), ('other', '3000000006', 'not_written'), ('diff', '3000000009', 'filled_diff'))
  select string_agg(coalesce(w.ref, p.raw_signal_id) || ' ' || coalesce(p.reason, '-') || ' ' || coalesce(p.fei, '-'), '; ') into bad
    from want w full join public.grm_wl_fei_record_plan('-infinity') p on p.raw_signal_id = w.ref where (p.fei, p.reason) is distinct from (w.fei, w.reason);
  assert bad is null, 'plan: ' || bad;

end $$;

-- [228] 본문 비교는 편지 수와 무관하게 (편지, 실사) 짝마다 한 번만 부른다. 220 원래 정의는 편지마다 되풀이했다(12-29 매일 연결 중단).
--   중첩 반복만 쓰게 해 운영에서 난 실행 순서를 여기서도 만든다. 짝은 8개: in·part·st_day·noday·other·diff 하나씩, two 둘.
create sequence public.t_calls;
alter function public.grm_wl_states_inspection(text, date) rename to t_states_real;
create function public.grm_wl_states_inspection(p_text text, p_day date) returns boolean language plpgsql immutable as $$   -- 원래 함수처럼 immutable 이어야 실행 순서가 같다
  begin perform nextval('public.t_calls'); return public.t_states_real(p_text, p_day); end $$;
set enable_hashjoin = off; set enable_mergejoin = off; set enable_material = off;
create function public.t_count_calls() returns bigint language plpgsql as $$
  declare a bigint := nextval('public.t_calls'); begin
    perform count(*) from public.grm_wl_fei_record_plan('-infinity');
    return nextval('public.t_calls') - a - 1; end $$;
create table public.t_plan_before as select * from public.grm_wl_fei_record_plan('-infinity');
do $$ begin assert public.t_count_calls() > 8, 'the old definition repeats: ' || public.t_count_calls(); end $$;
\ir ../../web/migrations/228_firm_event_same_plant.sql
do $$ begin
  assert public.t_count_calls() = 8, 'one call per pair: ' || public.t_count_calls();
  assert not exists ((select * from public.t_plan_before except all select * from public.grm_wl_fei_record_plan('-infinity'))
    union all (select * from public.grm_wl_fei_record_plan('-infinity') except all select * from public.t_plan_before)), 'same answer';
end $$;
reset enable_hashjoin; reset enable_mergejoin; reset enable_material;
drop function public.grm_wl_states_inspection(text, date);
alter function public.t_states_real(text, date) rename to grm_wl_states_inspection;

do $$ declare r jsonb; begin
  -- 나눠 돌리기: 앞 글자로 나눈 판정을 모으면 한 번에 돌린 판정과 같고, 묶음 밖의 편지는 보지 않는다.
  assert not exists (
    (select * from public.grm_wl_fei_record_plan('-infinity')
     except all select p.* from unnest(array['s', 'i', 'p', 't', 'o', 'd', 'n', 'r']) x, public.grm_wl_fei_record_plan('-infinity', x) p)
    union all
    (select p.* from unnest(array['s', 'i', 'p', 't', 'o', 'd', 'n', 'r']) x, public.grm_wl_fei_record_plan('-infinity', x) p
     except all select * from public.grm_wl_fei_record_plan('-infinity'))), 'split = whole';
  assert (select string_agg(raw_signal_id, ',') from public.grm_wl_fei_record_plan('-infinity', 'p')) = 'part', 'prefix';

  assert public.grm_backfill_wl_fei_by_record('-infinity') = 5 and not exists (select 1 from public.axis_fix_backup), 'dry run';
  -- 매일 연결이 부른다: 창 밖이면 0, 본문이 바뀐 편지는 채운다. 다시 돌리면 0.
  r := public.grm_link_new_findings(7);
  assert (r ->> 'wl_fei_filled')::int = 0, 'outside window ' || r::text;
  insert into public.raw_signal_versions values ('st', 1, now());
  r := public.grm_link_new_findings(7);
  assert (r ->> 'wl_fei_filled')::int = 2, 'daily ' || r::text;
  assert public.grm_backfill_wl_fei_by_record('-infinity', true, 'i') = 2 and public.grm_backfill_wl_fei_by_record('-infinity', false, 'i') = 2
     and public.grm_backfill_wl_fei_by_record('-infinity', false, 'i') = 0 and public.grm_backfill_wl_fei_by_record('-infinity', false, 'z') = 0, 'one batch';
  assert public.grm_backfill_wl_fei_by_record('-infinity', false) = 1 and public.grm_backfill_wl_fei_by_record('-infinity', false) = 0, 'rest';
  assert (select fei from public.findings where finding_id = 'diff-2') = '3000000099' and (select fei from public.findings where finding_id = 'diff-1') is null, 'kept';
  assert (select count(*) from public.axis_fix_backup where reason like '220 ok%') = 5, 'backup';
  assert not has_table_privilege('anon', 'public.wl_inspection_statement', 'select')
     and not has_function_privilege('anon', 'public.grm_wl_fei_record_plan(timestamptz, text)', 'execute')
     and not has_function_privilege('anon', 'public.grm_backfill_wl_fei_by_record(timestamptz, boolean, text)', 'execute')
     and not has_function_privilege('anon', 'public.grm_backfill_wl_fei_since(timestamptz)', 'execute')
     and not has_function_privilege('anon', 'public.grm_firm_event_wl_links()', 'execute'), 'closed';
end $$;

update public.findings set fei = '3000000077' where finding_id = 'in-1';   -- 그 뒤 고쳐진 값은 둔다
\ir ../../web/migrations/rollback/220_wl_fei_inspection_statement_down.sql
do $$ begin
  assert (select string_agg(finding_id || '=' || fei, ',' order by finding_id) from public.findings where fei is not null) = 'diff-2=3000000099,in-1=3000000077,part-2=3000000008', 'rolled back';
  assert to_regclass('public.wl_inspection_statement') is null and to_regprocedure('public.grm_wl_fei_record_plan(timestamptz, text)') is null, 'dropped';
  assert (select count(*) from public.grm_firm_event_wl_links()) = 0 and public.grm_backfill_wl_fei_since('-infinity') = 0, '211 and 217 bodies back';
end $$;
select 'wl_fei_inspection_statement: ok' as result;
