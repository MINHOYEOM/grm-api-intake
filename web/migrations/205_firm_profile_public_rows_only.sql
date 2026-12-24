-- 205 업체 건수 함수 넷이 검토에서 뺀 지적(review_status = 'rejected')을 센다 → 빼기 (2026-12-24 · 초안)
--
-- 문제: 공개 정책(findings_public_read)은 `(ko <> '' or lang = 'KO') and scope_status = 'ok' and review_status <> 'rejected'`
--   인데, 업체 건수를 내는 공개 함수 넷은 scope_status 만 걸렀다.
--     findings_firm_profile  — 업체 화면(이름·합계·분류·반복·연도·기관·문서 목록)
--     findings_firm_counts   — 브리프 카드의 업체 건수
--     findings_firm_search   — 업체 찾기 상자(건수·대표 분류·기관)
--     findings_firm_stats    — 트렌드 화면의 업체 통계
--   그래서 반려 지적만 남은 문서가 문서 목록에 public_obs_cnt 와 함께 나오고(운영 39건: 식약처 31·경고서한 8),
--   공개·반려가 섞인 문서(65건)는 건수가 부풀었다. 하나만 고치면 세 화면의 건수가 서로 어긋나므로 넷을 함께 고친다.
--   적용 뒤 값이 바뀌는 업체 95곳(반려 지적 162건). 문서가 모두 사라지는 28곳은 화면 수리(프로필이 비어도 이력이
--   있으면 그린다)를 먼저 배포해야 한다 — 그중 11곳은 FDA 실사 기록이 있다.
--   순서: 화면 수리 배포 → 204(적합판정 업체 키 잇기) → 205. 28곳 중 유효 적합판정이 있는 국내 5곳은 204 가 있어야 남는다.
-- 고침: 23곳의 `scope_status = 'ok'` 뒤에 `and review_status <> 'rejected'`(별칭이 있으면 같은 별칭)를 붙인다.
--   그 밖은 한 글자도 안 바꾼다 — 반환 shape·키·정렬·limit·시그니처·security definer·search_path 그대로(값만 줄어든다).
--   권한은 create or replace 가 그대로 둔다(넷 모두 anon·authenticated·service_role execute).
-- 시작점: 운영 현재 정의(2026-12-24 pg_get_functiondef, prosrc md5 일치 확인). 되돌리기: rollback/205_firm_profile_public_rows_only_down.sql.
-- 적용은 대표 승인 뒤. 번호는 올릴 때 main 최신 다음으로 다시 맞춘다.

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

CREATE OR REPLACE FUNCTION public.findings_firm_counts(p_firm_keys text[])
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
  select coalesce(jsonb_agg(
    jsonb_build_object(
      'firm_key', firm_key,
      'findings', cnt,
      'documents', doc_cnt
    )
    order by cnt desc, firm_key asc
  ), '[]'::jsonb)
  from (
    select
      firm_key,
      count(*) as cnt,
      count(distinct raw_signal_id) as doc_cnt
    from public.findings
    where scope_status = 'ok' and review_status <> 'rejected'
      and firm_key = any((coalesce(p_firm_keys, '{}'::text[]))[1:200])
    group by firm_key
  ) t;
$function$;

CREATE OR REPLACE FUNCTION public.findings_firm_search(p_q text DEFAULT ''::text, p_limit integer DEFAULT 20)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
with p as (
  select
    btrim(coalesce(p_q, '')) as q,
    replace(replace(replace(btrim(coalesce(p_q, '')), '\', '\\'), '%', '\%'), '_', '\_')
      as q_esc,
    least(greatest(coalesce(p_limit, 20), 1), 50) as lim
),
hit as (
  select
    f.firm_key,
    count(*)                          as findings,
    count(distinct f.raw_signal_id)   as documents,
    min(f.published_date)             as first_seen,
    max(f.published_date)             as last_seen
  from public.findings f, p
  where f.scope_status = 'ok' and f.review_status <> 'rejected'
    and char_length(p.q) >= 2
    and f.firm_name ilike '%' || p.q_esc || '%'
  group by f.firm_key
  order by count(*) desc, f.firm_key
  limit (select lim from p)
)
select jsonb_build_object(
  'query',       (select q from p),
  'match_firms', (select count(*) from hit),
  'items', coalesce((
    select jsonb_agg(
      jsonb_build_object(
        'firm_key',   h.firm_key,
        'firm_name',  (
          select f2.firm_name
          from public.findings f2
          where f2.firm_key = h.firm_key and f2.scope_status = 'ok' and f2.review_status <> 'rejected'
          group by f2.firm_name
          order by count(*) desc, length(f2.firm_name) desc, f2.firm_name asc
          limit 1
        ),
        'findings',   h.findings,
        'documents',  h.documents,
        'first_seen', h.first_seen,
        'last_seen',  h.last_seen,
        'top_category', (
          select f3.category_code
          from public.findings f3
          where f3.firm_key = h.firm_key and f3.scope_status = 'ok' and f3.review_status <> 'rejected'
          group by f3.category_code
          order by count(*) desc, f3.category_code asc
          limit 1
        ),
        'sources', coalesce((
          select jsonb_agg(s.source order by s.n desc, s.source)
          from (
            select f4.source, count(*) as n
            from public.findings f4
            where f4.firm_key = h.firm_key and f4.scope_status = 'ok' and f4.review_status <> 'rejected'
            group by f4.source
          ) s
        ), '[]'::jsonb)
      ) order by h.findings desc, h.firm_key
    ) from hit h
  ), '[]'::jsonb)
);
$function$;

CREATE OR REPLACE FUNCTION public.findings_firm_stats(p_firm text)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
  select jsonb_build_object(
    'firm_name', p_firm,
    'totals', jsonb_build_object(
      'findings', (
        select count(*) from public.findings
        where firm_name = p_firm and scope_status = 'ok' and review_status <> 'rejected'
      ),
      'public_findings', (
        select count(*) from public.findings
        where firm_name = p_firm
          and scope_status = 'ok' and review_status <> 'rejected'
          and (finding_text_ko <> '' or finding_language = 'KO')
      )
    ),
    'by_category', coalesce((
      select jsonb_agg(
        jsonb_build_object('category_code', category_code, 'cnt', cnt)
        order by category_code
      )
      from (
        select category_code, count(*) as cnt
        from public.findings
        where firm_name = p_firm and scope_status = 'ok' and review_status <> 'rejected'
        group by category_code
      ) t
    ), '[]'::jsonb),
    'by_month', coalesce((
      select jsonb_agg(
        jsonb_build_object('month', month, 'cnt', cnt)
        order by month
      )
      from (
        select left(published_date, 7) as month, count(*) as cnt
        from public.findings
        where firm_name = p_firm and scope_status = 'ok' and review_status <> 'rejected'
        group by left(published_date, 7)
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
        where firm_name = p_firm and scope_status = 'ok' and review_status <> 'rejected'
        group by source
      ) t
    ), '[]'::jsonb),
    'first_seen', (
      select min(published_date) from public.findings
      where firm_name = p_firm and scope_status = 'ok' and review_status <> 'rejected'
    ),
    'last_seen', (
      select max(published_date) from public.findings
      where firm_name = p_firm and scope_status = 'ok' and review_status <> 'rejected'
    )
  );
$function$;

commit;
