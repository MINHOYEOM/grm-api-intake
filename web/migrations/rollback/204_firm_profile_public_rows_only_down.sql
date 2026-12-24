-- 204 되돌리기 (운영 적용 뒤 문제가 생겼을 때만, 적용 담당이 실행한다)
--
-- 204 는 findings_firm_profile(text) 의 본문만 바꿨다(반환 shape·권한·시그니처 그대로). 되돌리기는
-- 적용 직전 운영 정의(2026-12-24 pg_get_functiondef 그대로 — 105 정의와 같음)로 다시 덮는다.
-- 이 폴더(web/migrations/rollback/)는 번호 마이그레이션 glob(web/migrations/*.sql) 밖이다.

begin;

CREATE OR REPLACE FUNCTION public.findings_firm_profile(p_firm_key text)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
  select jsonb_build_object(
    'firm_key', p_firm_key,
    'display_name', coalesce((
      select firm_name
      from (
        select firm_name, count(*) as cnt
        from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
        group by firm_name
        order by cnt desc, length(firm_name) desc, firm_name asc
        limit 1
      ) t
    ), ''),
    'totals', jsonb_build_object(
      'findings', (
        select count(*) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
      ),
      'public_findings', (
        select count(*) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
          and (finding_text_ko <> '' or finding_language = 'KO')
      ),
      'documents', (
        select count(distinct raw_signal_id) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
      ),
      'first_seen', (
        select min(published_date) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
      ),
      'last_seen', (
        select max(published_date) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
      )
    ),
    'by_category', coalesce((
      select jsonb_agg(
        jsonb_build_object('category_code', category_code, 'cnt', cnt)
        order by cnt desc, category_code
      )
      from (
        select category_code, count(*) as cnt
        from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
        group by category_code
      ) t
    ), '[]'::jsonb),
    'repeats', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'category_code', category_code,
          'documents',     documents,
          'findings',      findings,
          'first_seen',    first_seen,
          'last_seen',     last_seen,
          'years',         years
        )
        order by documents desc, findings desc, category_code
      )
      from (
        select
          category_code,
          count(distinct raw_signal_id)::int as documents,
          count(*)::int                      as findings,
          min(published_date)                as first_seen,
          max(published_date)                as last_seen,
          to_jsonb(array_agg(distinct left(published_date, 4)
                             order by left(published_date, 4))) as years
        from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
          and coalesce(category_code, '') <> ''
        group by category_code
        having count(distinct raw_signal_id) >= 2
      ) t
    ), '[]'::jsonb),
    'by_year', coalesce((
      select jsonb_agg(
        jsonb_build_object('year', year, 'cnt', cnt)
        order by year
      )
      from (
        select left(published_date, 4) as year, count(*) as cnt
        from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
        group by left(published_date, 4)
      ) t
    ), '[]'::jsonb),
    'by_source', coalesce((
      select jsonb_agg(
        jsonb_build_object('source', source, 'cnt', cnt)
        order by source
      )
      from (
        select source, count(*) as cnt
        from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
        group by source
      ) t
    ), '[]'::jsonb),
    'documents', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'raw_signal_id', raw_signal_id,
          'published_date', published_date,
          'source', source,
          'obs_cnt', obs_cnt,
          'public_obs_cnt', public_obs_cnt,
          'categories', categories
        )
        order by published_date desc, raw_signal_id asc
      )
      from (
        select
          raw_signal_id,
          max(published_date) as published_date,
          max(source) as source,
          count(*) as obs_cnt,
          count(*) filter (
            where finding_text_ko <> '' or finding_language = 'KO'
          ) as public_obs_cnt,
          to_jsonb(array_agg(distinct category_code
                             order by category_code)) as categories
        from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok'
        group by raw_signal_id
        order by max(published_date) desc, raw_signal_id asc
        limit 100
      ) t
    ), '[]'::jsonb)
  );
$function$;

commit;
