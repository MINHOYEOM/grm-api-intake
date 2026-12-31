-- 220 되돌리기 (적용 담당이 실행한다). 220 이 채운 FEI 만 비우고, 211·217 본문으로 돌린다.
update public.findings f set fei = null
  from public.axis_fix_backup b
 where b.table_name = 'findings' and b.column_name = 'fei' and b.reason in ('220 ok_statement', '220 ok_inspection')
   and b.row_key = f.finding_id::text and f.fei = b.new_value;
delete from public.axis_fix_backup where reason in ('220 ok_statement', '220 ok_inspection');

create or replace function public.grm_backfill_wl_fei_since(p_since timestamptz)
returns integer
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_rows integer;
begin
  with p as materialized (
    select q.raw_signal_id, q.fei from public.grm_wl_fei_plan(p_since) q where q.reason = 'ok'
  ),
  u as (
    update public.findings f
       set fei = p.fei
      from p
     where f.raw_signal_id = p.raw_signal_id
       and f.source = 'FDA Warning Letter'
       and f.fei is null
    returning f.finding_id, f.fei
  )
  insert into public.axis_fix_backup (table_name, row_key, column_name, old_value, new_value, reason)
  select 'findings', u.finding_id, 'fei', null, u.fei, '217 wl_fei' from u;
  get diagnostics v_rows = row_count;
  return v_rows;
end;
$$;

create or replace function public.grm_firm_event_wl_links()
returns table (wl_event_id text, event_483_id text, basis text, inspected_on date, letter_date date)
language sql
stable
set search_path = public
as $$
  with raw as materialized (
    select e.event_id, e.event_date, e.firm_name, e.match_basis, e.fei as own_fei,
           r.raw_json::jsonb ->> 'letter_date' as ld,
           regexp_replace(coalesce(r.raw_json::jsonb ->> 'wl_body_full', r.raw_json::jsonb ->> 'wl_body_excerpt', ''), '\s+', ' ', 'g') as body
      from public.firm_event e
      join public.raw_signals r on r.raw_signal_id = e.source_ref
     where e.event_kind = 'fda_warning_letter'
  ),
  wl as materialized (
    select w.event_id, w.body, w.firm_name,
           case when w.ld ~ '^[0-9]{2}/[0-9]{2}/[0-9]{4}$' then to_date(w.ld, 'MM/DD/YYYY') else w.event_date end as d,
           case when w.match_basis = 'fei' then w.own_fei else public.grm_wl_recipient_fei(w.body) end as fei,
           public.grm_firm_name_parts(w.firm_name) as parts
      from raw w
  ),
  f as materialized (
    select e.event_id, e.fei, e.occurred_on as d, public.grm_firm_name_parts(e.firm_name) as parts
      from public.firm_event e
     where e.event_kind = 'fda_483' and e.match_basis = 'fei' and e.occurred_on is not null
  ),
  by_fei as (
    select w.event_id as wl_id, f.event_id as f_id, f.d as f_d, w.d as w_d, 'fei_date'::text as basis
      from wl w join f on f.fei = w.fei and f.d <= w.d and w.d - f.d <= 1095
     where public.grm_wl_states_inspection(w.body, f.d)
  ),
  by_name as (
    select w.event_id as wl_id, f.event_id as f_id, f.d as f_d, w.d as w_d, 'date_name'::text as basis,
           min(f.fei) over (partition by w.event_id, f.d) as fei_min, max(f.fei) over (partition by w.event_id, f.d) as fei_max
      from wl w join f on f.parts && w.parts and f.d <= w.d and w.d - f.d <= 1095
     where w.fei is null and public.grm_wl_states_inspection(w.body, f.d)
  )
  select wl_id, f_id, basis, f_d, w_d from by_fei
  union all
  select wl_id, f_id, basis, f_d, w_d from by_name where fei_min = fei_max;
$$;

drop function if exists public.grm_backfill_wl_fei_by_record(timestamptz, boolean, text);
drop function if exists public.grm_wl_fei_record_plan(timestamptz, text);
drop table if exists public.wl_inspection_statement;
-- 이어진 줄은 다음 날 갱신에서 줄어든다. 바로 되돌리려면: select public.grm_refresh_firm_event_wl_link(false);
