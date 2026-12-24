-- 204 업체 프로필(findings_firm_profile)에서 검토에서 뺀 지적(review_status = 'rejected')을 센다 → 빼기 (2026-12-24)
--
-- 문제: 공개 정책(findings_public_read)은 `(ko <> '' or lang = 'KO') and scope_status = 'ok' and review_status <> 'rejected'`
--   인데, 이 함수의 모든 블록(이름·합계·분류·반복·연도·기관·문서 목록)은 scope_status 만 걸렀다. 그래서
--   반려 지적만 남은 문서가 문서 목록에 public_obs_cnt 와 함께 나오고(운영 39건: 식약처 31·경고서한 8, 업체 38곳),
--   공개·반려가 섞인 문서(65건)는 건수가 부풀었다. 펼치면 보이는 지적은 0이거나 그보다 적다.
--   적용 뒤 값이 바뀌는 업체 95곳(반려 지적 162건): 문서가 모두 사라지는 28곳 · 문서 수가 줄어드는 38곳 ·
--   공개 건수가 줄어드는 70곳(2026-12-24 운영 읽기). 응답 시간은 같은 색인으로 그대로(가장 큰 업체 약 11~17ms).
-- 고침: 블록 11곳의 `scope_status = 'ok'` 뒤에 `and review_status <> 'rejected'` 를 붙인다. 그 밖은 한 글자도 안 바꾼다
--   — 반환 shape·키·정렬·limit 100·시그니처·security definer·search_path 그대로(RPC 계약 변경 없음, 값만 줄어든다).
--   권한은 create or replace 가 그대로 둔다(anon·authenticated·service_role execute).
-- 시작점: 운영 현재 정의(2026-12-24 pg_get_functiondef). 되돌리기: rollback/204_firm_profile_public_rows_only_down.sql.
-- 적용은 대표 승인 뒤. 번호는 올릴 때 main 최신 다음으로 다시 맞춘다.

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
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
        group by firm_name
        order by cnt desc, length(firm_name) desc, firm_name asc
        limit 1
      ) t
    ), ''),
    'totals', jsonb_build_object(
      'findings', (
        select count(*) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
      ),
      'public_findings', (
        select count(*) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
          and (finding_text_ko <> '' or finding_language = 'KO')
      ),
      'documents', (
        select count(distinct raw_signal_id) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
      ),
      'first_seen', (
        select min(published_date) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
      ),
      'last_seen', (
        select max(published_date) from public.findings
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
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
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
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
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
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
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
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
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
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
        where firm_key = any(public.grm_firm_group_keys(p_firm_key)) and scope_status = 'ok' and review_status <> 'rejected'
        group by raw_signal_id
        order by max(published_date) desc, raw_signal_id asc
        limit 100
      ) t
    ), '[]'::jsonb)
  );
$function$;
