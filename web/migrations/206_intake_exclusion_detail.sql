-- ============================================================================
-- 206_intake_exclusion_detail.sql — 제외 장부에 시설 유형과 걸린 낱말을 함께 남긴다
--
-- 왜: 장부(130)에는 업체명과 이유 코드만 있어, 483 이 잘못 버려졌는지 우리 자료만으로 가릴 수 없었다
--   (2026-12-23 전수 점검). 규칙 이름은 reason_code, 그 규칙에 걸린 낱말은 rule_detail 에 남긴다.
-- 가산만: 열 2개(null 허용) + intake_exclusion_record 재정의. 재정의는 130 과 같고 두 열만 더한다.
--   값이 비어 오면 저장된 값을 지우지 않는다. 옛 행의 시설 유형은 원천 목록에서 다시 보일 때 채워진다.
-- 순서: 코드가 먼저 나가도 된다 — 130 의 함수는 모르는 키를 무시한다.
-- 권한: create or replace 는 기존 grant 를 유지하지만 130 과 같은 문장을 다시 적어 둔다.
-- 적용 후 확인(SQL 에디터):
--   select column_name from information_schema.columns
--    where table_name='intake_exclusion' and column_name in ('establishment_type','rule_detail');   → 2행
--   select grantee from information_schema.routine_privileges
--    where routine_name='intake_exclusion_record';   → service_role(+postgres) 만
-- 되돌리기: 130 의 intake_exclusion_record 정의를 다시 실행한다(열은 남겨도 무해).
-- ============================================================================

alter table public.intake_exclusion add column if not exists establishment_type text;
alter table public.intake_exclusion add column if not exists rule_detail text;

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
           r.establishment_type, r.rule_detail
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
          -- 규칙이 바뀌어 이유가 달라졌으면 옛 낱말을 새 이유 옆에 남기지 않는다.
          rule_detail    = case when excluded.rule_detail is not null then excluded.rule_detail
                                when t.reason_code = excluded.reason_code then t.rule_detail end
    returning 1
  )
  select count(*) into n from up;
  return n;
end;
$$;

revoke all on function public.intake_exclusion_record(jsonb) from public, anon, authenticated;
grant execute on function public.intake_exclusion_record(jsonb) to service_role;
