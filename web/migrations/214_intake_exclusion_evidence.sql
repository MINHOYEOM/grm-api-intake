-- ============================================================================
-- 214_intake_exclusion_evidence.sql — 제외 장부에 시설 유형과 걸린 낱말 (130 다음)
--
-- 무엇: intake_exclusion 에 열 2개를 더하고, 기록 함수가 그 값을 저장하게 한다.
--   establishment_type = FDA 목록이 적은 시설 유형, rule_detail = 제외 규칙에 실제로 걸린 낱말.
--   수집기는 두 값을 이미 보내고 있고 130 의 함수가 버리고 있었다.
-- 이미 적힌 행: 매일 밤 483 백필과 새벽 수집이 목록에서 다시 만날 때 시설 유형이 채워진다(PDF 를 받지 않는다).
--   유형만으로 버린 행은 낱말도 함께 채워진다. 본문을 읽고 버린 옛 행의 낱말은 비어 있다(본문을 보관하지 않았다).
-- 가산만: 행을 지우거나 고치지 않는다. 함수 이름·인수·반환형 그대로. 코드보다 먼저든 나중이든 안전하다.
-- 권한: 130 과 같다(service_role 만).
-- 적용 후 확인:
--   select grantee, privilege_type from information_schema.routine_privileges
--    where routine_name = 'intake_exclusion_record';   → service_role(+postgres) 만.
-- 되돌리기: rollback/214_intake_exclusion_evidence_down.sql
-- ============================================================================

alter table public.intake_exclusion
  add column if not exists establishment_type text
    check (establishment_type is null or char_length(establishment_type) <= 200),
  add column if not exists rule_detail text
    check (rule_detail is null or char_length(rule_detail) <= 300);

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
           coalesce(r.seen_on, current_date) as seen_on,
           nullif(r.establishment_type, '') as establishment_type,
           nullif(r.rule_detail, '') as rule_detail
      from jsonb_to_recordset(p_rows) as r(
             source text, document_id text, official_url text, title text,
             published_date date, reason_code text, rule_version text,
             basis text, seen_on date, establishment_type text, rule_detail text)
     order by r.source, r.document_id
  ), up as (
    insert into public.intake_exclusion as t
      (source, document_id, official_url, title, published_date,
       reason_code, rule_version, basis, first_seen, last_seen,
       establishment_type, rule_detail)
    select source, document_id, official_url, title, published_date,
           reason_code, rule_version, basis, seen_on, seen_on,
           establishment_type, rule_detail
      from src
    on conflict (source, document_id) do update
      set official_url   = excluded.official_url,
          title          = excluded.title,
          published_date = excluded.published_date,
          reason_code    = excluded.reason_code,
          rule_version   = excluded.rule_version,
          basis          = excluded.basis,
          last_seen      = greatest(t.last_seen, excluded.last_seen),
          establishment_type = coalesce(excluded.establishment_type, t.establishment_type),
          -- 매일 '마지막 본 날'만 고칠 때는 낱말이 비어 온다. 같은 판정이면 적힌 낱말을 지키고,
          -- 판정(이유·규칙 버전)이 달라졌으면 옛 낱말을 남기지 않는다.
          rule_detail = case
            when excluded.rule_detail is not null then excluded.rule_detail
            when t.reason_code = excluded.reason_code and t.rule_version = excluded.rule_version
              then t.rule_detail
          end
    returning 1
  )
  select count(*) into n from up;
  return n;
end;
$$;

revoke all on function public.intake_exclusion_record(jsonb) from public, anon, authenticated;
grant execute on function public.intake_exclusion_record(jsonb) to service_role;
