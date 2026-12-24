\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 211(483 뒤 경고서한 잇기)을 202 위에 실제로 얹어 보고, 되돌리기까지 돌린다. 값은 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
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
  finding_id bigserial, raw_signal_id text, firm_name text, firm_key text, finding_text_ko text default '지적',
  finding_language text default 'EN', scope_status text default 'ok', review_status text default 'ok');
create table public.raw_signals (raw_signal_id text primary key, raw_json text);
create table public.fda_inspections (inspection_id bigint, firm_key text, fei_number text, legal_name text, city text,
  state text, country_name text, inspection_end_date date);
create table public.import_alert_listing (alert_no text, firm_key text, active boolean, last_seen date);
create table public.firm_event (
  event_id text primary key, event_kind text not null, event_date date not null, occurred_on date, date_basis text not null default 'x',
  entity_key text not null default 'x', fei text, firm_key text, firm_name text, country_key text not null default '',
  match_basis text not null, source_ref text not null, doc_id text, verdict text, center_group text, related_event_id text,
  detail jsonb not null default '{}'::jsonb, refreshed_at timestamptz not null default now());
create function public.grm_firm_group_keys(p_key text) returns text[] language sql stable as $$ select array[p_key] $$;

-- 483 하나: 사건 + 공개 지적. 서한 하나: 사건 + 원문 + 공개 지적 2건.
create function public.t_483(p_ref text, p_firm text, p_key text, p_fei text, p_end date) returns void language sql as $$
  insert into public.firm_event (event_id, event_kind, event_date, occurred_on, fei, firm_key, firm_name, match_basis, source_ref)
  values ('fda483|' || p_ref, 'fda_483', p_end + 30, p_end, p_fei, p_key, p_firm, 'fei', p_ref);
  insert into public.findings (raw_signal_id, firm_name, firm_key) values (p_ref, p_firm, p_key);
$$;
create function public.t_wl(p_ref text, p_firm text, p_key text, p_fei text, p_date date, p_body text, p_review text default 'ok')
returns void language sql as $$
  insert into public.firm_event (event_id, event_kind, event_date, fei, firm_key, firm_name, match_basis, source_ref)
  values ('fdawl|' || p_ref, 'fda_warning_letter', p_date + 14, p_fei, p_key, p_firm,
          case when p_fei is null then 'unmatched' else 'fei' end, p_ref);
  insert into public.raw_signals values (p_ref, jsonb_build_object('letter_date', to_char(p_date, 'MM/DD/YYYY'), 'wl_body_full', p_body)::text);
  insert into public.findings (raw_signal_id, firm_name, firm_key, review_status) values (p_ref, p_firm, p_key, p_review), (p_ref, p_firm, p_key, p_review);
$$;

select public.t_483('f1', 'Old Name Labs Ltd.', 'old name labs', '3000000001', '2024-06-26');
-- 같은 FEI 의 새 이름 앞 서한. FEI 는 회신 안내에서 읽고 483 날짜가 적혀 있다 → fei_date.
select public.t_wl('w1', 'NewName, Inc.', 'newname', null, '2024-12-19', 'FDA issued a Form FDA 483 to your firm on June 26, 2024. Identify your response with FEI 3000000001 and ATTN: A');
-- 같은 FEI, 서한에 날짜 문장 → fei_date(1년이 넘어도 3년 안).
select public.t_483('f2', 'Site Two GmbH', 'site two', '3000000002', '2024-01-10');
select public.t_wl('w2', 'Parent Two AG', 'parent two', '3000000002', '2025-06-01', E'FDA inspected your drug\nmanufacturing facility, Site Two, FEI 3000000002, at X, from January 3 to 10, 2024.');
-- FEI 가 같고 알려진 실사가 이것뿐이어도, 서한에 실사 날짜가 없으면 어느 실사인지 모른다 → 잇지 않는다.
select public.t_483('f3', 'Site Three', 'site three', '3000000003', '2024-01-10');
select public.t_wl('w3', 'New Owner', 'new owner', '3000000003', '2024-06-01', 'During our inspection we saw. Identify your response with FEI 3000000003.');
-- FEI 는 같지만 서한이 다른 실사 날짜를 적었다 → 잇지 않는다.
select public.t_483('f4', 'Site Four', 'site four', '3000000004', '2024-01-10');
select public.t_wl('w4', 'Other Four', 'other four', '3000000004', '2024-06-01', 'FDA inspected your facility, Four, from March 1 to 5, 2024.');
-- FEI 모름 + 날짜 같음 + dba 앞 법인명이 글자 그대로 같음 → date_name.
select public.t_483('f5', 'Thrive Demo LLC', 'thrive demo', '3000000005', '2025-04-03');
select public.t_wl('w5', 'Thrive Demo, LLC dba Demo Solutions', 'thrive demo dba demo solutions', null, '2026-02-09', 'FDA issued a Form FDA 483 to your firm on April 3, 2025. FDA acknowledges');
-- 날짜만 같고 이름은 낱말만 겹침 → 잇지 않는다. 이름만 같고 날짜가 다름 → 잇지 않는다.
select public.t_wl('w6', 'Thrive Demo Compounding, LLC', 'thrive demo compounding', null, '2026-02-09', 'FDA issued a Form FDA 483 to your firm on April 3, 2025.');
select public.t_wl('w7', 'Thrive Demo LLC dba Seven', 'thrive demo dba seven', null, '2026-02-09', 'FDA issued a Form FDA 483 to your firm on April 30, 2025.');
-- 이름·날짜가 같지만 서한의 FEI 가 다른 공장 → 잇지 않는다.
select public.t_wl('w8', 'Thrive Demo LLC dba Eight', 'thrive demo dba eight', '3999999999', '2026-02-09', 'FDA issued a Form FDA 483 to your firm on April 3, 2025.');
-- 같은 날짜·상호인 FEI 가 둘(체인 약국) → 잇지 않는다.
select public.t_483('f9a', 'Chain Pharmacy', 'chain pharmacy', '3000000091', '2024-02-02');
select public.t_483('f9b', 'Chain Pharmacy', 'chain pharmacy', '3000000092', '2024-02-02');
select public.t_wl('w9', 'Nine Corp dba Chain Pharmacy', 'nine', null, '2024-09-01', 'FDA issued a Form FDA 483 to your firm on February 2, 2024.');
-- 이어지지만 공개 지적이 없는 서한 → 표에는 있어도 화면에는 없다.
select public.t_483('f10', 'Site Ten', 'site ten', '3000000010', '2024-03-03');
select public.t_wl('w10', 'Ten Parent', 'ten parent', '3000000010', '2024-09-01', 'FDA issued a Form FDA 483 to your firm on March 3, 2024. Identify your response with FEI 3000000010.', 'rejected');
-- 서한이 483 의 실사보다 앞섬 → 잇지 않는다.
select public.t_483('f11', 'Site Eleven', 'site eleven', '3000000011', '2024-10-10');
select public.t_wl('w11', 'Eleven Parent', 'eleven parent', '3000000011', '2024-03-01', 'Identify your response with FEI 3000000011.');
-- 이름이 같아 종전에도 보이던 서한.
select public.t_483('f12', 'Same Name Co', 'same name', '3000000012', '2024-03-03');
select public.t_wl('w12', 'Same Name Co', 'same name', '3000000012', '2024-09-01', 'FDA issued a Form FDA 483 to your firm on March 3, 2024. Identify your response with FEI 3000000012.');

\ir ../../web/migrations/202_firm_event_timeline.sql
create table public.t_before as
  select k, public.firm_event_timeline(k) as j from (select distinct firm_key as k from public.findings) x;

\ir ../../web/migrations/211_firm_event_wl_link.sql
-- 두 번 돌려도 예약은 하나다.
\ir ../../web/migrations/211_firm_event_wl_link.sql

create function public.t_wls(p_key text) returns text[] language sql as $$
  select coalesce(array_agg(e ->> 'source_ref' order by e ->> 'source_ref'), '{}')
    from jsonb_array_elements(public.firm_event_timeline(p_key) -> 'events') e where e ->> 'kind' = 'fda_warning_letter' $$;

do $$ declare v jsonb; begin
  assert (select count(*) from cron.job where jobname = 'grm-firm-event-wl-link-daily') = 1, 'cron once';
  -- 받는 회사 FEI: 회신 안내 / 우리 공장 / 어긋남 / 위탁 제조소만.
  assert public.grm_wl_recipient_fei('Identify your response with FEI 3010453141 and ATTN: J') = '3010453141', 'reply line';
  assert public.grm_wl_recipient_fei('inspection of your drug manufacturing facility, A Co., Ltd., FDA Establishment Identifier (FEI) 3014217121, at') = '3014217121', 'own site';
  assert public.grm_wl_recipient_fei('inspected your facility, A, FEI 3000000001, at B. Identify your response with FEI 3000000002.') is null, 'conflict';
  assert public.grm_wl_recipient_fei('Your contract manufacturer, B Inc., FEI 3000000001, at C') is null, 'other site';
  assert public.grm_wl_recipient_fei('') is null and public.grm_wl_recipient_fei(null) is null, 'empty';
  assert public.grm_wl_states_inspection('inspected your facility from April 6 to 14, 2026.', '2026-04-14'), 'short range';
  assert public.grm_wl_states_inspection('inspected your facility from March 23 to April 2, 2026.', '2026-04-02'), 'two months';
  assert not public.grm_wl_states_inspection('inspected your facility from April 6 to 14, 2026.', '2026-04-06'), 'start day';
  assert not public.grm_wl_states_inspection('We reviewed your April 14, 2026 response.', '2026-04-14'), 'response date';
  assert not public.grm_wl_states_inspection('documented on inspection including risks at your facility. We also discussed risks at a regulatory meeting held with your firm on July 16, 2024.', '2024-07-16'), 'meeting date';
  assert public.grm_wl_states_inspection('inspected your facility, A Co., Ltd., FEI 3000000001, at No. 5 Rd., from July 8 to 16, 2024.', '2024-07-16'), 'periods inside the sentence';
  assert public.grm_firm_name_parts('Right &amp; Value Stores, LLC d/b/a X') @> array['right and value stores'], 'name part';

  -- 미리보기는 쓰지 않는다.
  v := public.grm_refresh_firm_event_wl_link();
  assert (v ->> 'dry_run')::boolean and (v ->> 'rows')::int = 5, 'dry run: ' || v::text;
  assert (select count(*) from public.firm_event_wl_link) = 0, 'dry run writes nothing';
  assert public.t_wls('old name labs') = '{}', 'nothing before refresh';
  assert not exists (select 1 from public.t_before b where public.firm_event_timeline(b.k)::text <>
           (select jsonb_set(b.j, '{events}', coalesce((select jsonb_agg(e || '{"doc": null}' order by o)
              from jsonb_array_elements(b.j -> 'events') with ordinality t(e, o)), '[]'))::text)), 'same as 202 while empty';

  v := public.grm_refresh_firm_event_wl_link(false);
  assert (select array_agg(source_pair order by source_pair collate "C") from (
            select replace(event_483_id, 'fda483|', '') || '-' || replace(wl_event_id, 'fdawl|', '') || '-' || basis as source_pair
              from public.firm_event_wl_link) x)
         = array['f1-w1-fei_date', 'f10-w10-fei_date', 'f12-w12-fei_date', 'f2-w2-fei_date', 'f5-w5-date_name'],
         'links: ' || (select string_agg(event_483_id || wl_event_id || basis, ' ') from public.firm_event_wl_link);

  assert public.t_wls('old name labs') = array['w1'] and public.t_wls('site two') = array['w2'] and public.t_wls('thrive demo') = array['w5'], 'shown';
  assert public.t_wls('site three') = '{}' and public.t_wls('site four') = '{}' and public.t_wls('chain pharmacy') = '{}'
     and public.t_wls('site ten') = '{}' and public.t_wls('site eleven') = '{}', 'not shown';
  assert public.t_wls('same name') = array['w12'], 'same name once';
  -- 서한을 받은 쪽 화면은 그대로 서한만.
  assert public.t_wls('newname') = array['w1'], 'recipient page';

  select e into v from jsonb_array_elements(public.firm_event_timeline('old name labs') -> 'events') e where e ->> 'source_ref' = 'w1';
  assert v -> 'doc' ->> 'raw_signal_id' = 'w1' and (v -> 'doc' ->> 'public_obs_cnt')::int = 2 and v -> 'site' ->> 'name' = 'NewName, Inc.', 'doc: ' || v::text;
  select e into v from jsonb_array_elements(public.firm_event_timeline('same name') -> 'events') e where e ->> 'source_ref' = 'w12';
  assert v -> 'doc' = 'null'::jsonb and v -> 'site' = 'null'::jsonb, 'page document unchanged: ' || v::text;

  -- 끊기는 것 0: 종전 줄은 모두 남아 있다.
  assert not exists (
    select 1 from public.t_before b, jsonb_array_elements(b.j -> 'events') o
     where not exists (select 1 from jsonb_array_elements(public.firm_event_timeline(b.k) -> 'events') n
                        where n - 'doc' = o)), 'nothing lost or changed';

  -- 다시 돌려도 같고, 원천이 크게 비면 쓰지 않는다.
  v := public.grm_refresh_firm_event_wl_link(false);
  assert (v ->> 'rows')::int = 5 and not (v ->> 'skipped')::boolean, 'again';
  update public.raw_signals set raw_json = '{}';
  update public.firm_event set fei = null, match_basis = 'unmatched' where event_kind = 'fda_warning_letter';
  v := public.grm_refresh_firm_event_wl_link(false);
  assert (v ->> 'skipped')::boolean and (select count(*) from public.firm_event_wl_link) = 5, 'skip: ' || v::text;

  -- 권한: 읽기 함수만 방문자에게.
  assert has_function_privilege('anon', 'public.firm_event_timeline(text)', 'execute'), 'anon timeline';
  assert not has_function_privilege('anon', 'public.grm_refresh_firm_event_wl_link(boolean)', 'execute')
     and not has_function_privilege('anon', 'public.grm_firm_event_wl_links()', 'execute')
     and not has_function_privilege('anon', 'public.grm_wl_recipient_fei(text)', 'execute')
     and not has_function_privilege('anon', 'public.grm_wl_states_inspection(text, date)', 'execute')
     and not has_function_privilege('anon', 'public.grm_firm_name_parts(text)', 'execute')
     and not has_table_privilege('anon', 'public.firm_event_wl_link', 'select'), 'anon helpers';
end $$;

\ir ../../web/migrations/rollback/211_firm_event_wl_link_down.sql
do $$ begin
  assert to_regclass('public.firm_event_wl_link') is null and to_regprocedure('public.grm_firm_event_wl_links()') is null, 'dropped';
  assert (select count(*) from cron.job) = 0, 'cron gone';
  assert not (public.firm_event_timeline('same name') -> 'events' -> 0) ? 'doc', '202 body back';
  assert has_function_privilege('anon', 'public.firm_event_timeline(text)', 'execute'), 'anon after rollback';
end $$;
