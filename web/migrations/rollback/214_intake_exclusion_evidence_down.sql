-- 214 되돌리기: 기록 함수를 130 의 정의로 돌린 뒤 열 2개를 지운다(적힌 유형·낱말은 사라진다).
create or replace function public.intake_exclusion_record(p_rows jsonb)
returns integer
language plpgsql
set search_path = public
as $$
declare
  n integer;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' then
    return 0;
  end if;
  with src as (
    -- 같은 키가 한 배치에 두 번 있으면 on conflict 가 같은 행을 두 번 못 건드린다 → 마지막 것만.
    select distinct on (r.source, r.document_id)
           r.source, r.document_id, r.official_url, r.title, r.published_date,
           r.reason_code, r.rule_version, coalesce(r.basis, 'text') as basis,
           coalesce(r.seen_on, current_date) as seen_on
      from jsonb_to_recordset(p_rows) as r(
             source text, document_id text, official_url text, title text,
             published_date date, reason_code text, rule_version text,
             basis text, seen_on date)
     order by r.source, r.document_id
  ), up as (
    insert into public.intake_exclusion as t
      (source, document_id, official_url, title, published_date,
       reason_code, rule_version, basis, first_seen, last_seen)
    select source, document_id, official_url, title, published_date,
           reason_code, rule_version, basis, seen_on, seen_on
      from src
    on conflict (source, document_id) do update
      set official_url   = excluded.official_url,
          title          = excluded.title,
          published_date = excluded.published_date,
          reason_code    = excluded.reason_code,
          rule_version   = excluded.rule_version,
          basis          = excluded.basis,
          last_seen      = greatest(t.last_seen, excluded.last_seen)
    returning 1
  )
  select count(*) into n from up;
  return n;
end;
$$;

revoke all on function public.intake_exclusion_record(jsonb) from public, anon, authenticated;
grant execute on function public.intake_exclusion_record(jsonb) to service_role;

alter table public.intake_exclusion
  drop column if exists establishment_type,
  drop column if exists rule_detail;
