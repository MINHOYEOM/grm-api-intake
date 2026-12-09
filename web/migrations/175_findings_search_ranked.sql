-- 175 findings_search_ranked — 지적사항 검색(/findings/)의 한국어 검색 품질: 동의어 묶음 · 띄어쓰기 무시 ·
-- 약어 낱말 경계 · 관련도 정렬 · '지적사항 없음'·서한 머리말 행 아래로.
-- Max local web/migrations prefix was 174 on main. **가산만** — 새 함수 하나. 기존 `findings_search`
-- (086 래퍼)·`findings_search_compute`(153 본문)·캐시 함수는 손대지 않는다(반환 shape·동작 불변).
--
-- ★왜(2026-12-03, 대표 확인 "동의어인데 전혀 연관 검색이 진행되지는 않음"):
--   · "데이터 무결성" 15건 vs data integrity 197 — 번역문은 "데이터 완전성"이라 문자열 그대로 일치만으로는
--     못 찾는다. 통합 검색(/search/)은 용어사전(lookup.json)으로 바꿔 찾는데 /findings/ 에는 없었다.
--   · "데이터무결성"·"세척밸리데이션"처럼 붙여 쓰면 0건이거나 건수가 2.5배 달랐다.
--   · CAPA 3,080건의 최신 10건에 본문 CAPA 0 — 분류 코드(deviation_capa)만 걸린 행이 최신순으로 위에 왔다.
--   · 'OOS' 부분 일치가 bOOSt·lOOSe 를 같이 잡았다(glossary_cases.json 의 oos 메모: 44%).
--   · Health Canada "No deficiencies were recorded."(151행)·경고서한 머리말이 지적처럼 위에 섞였다.
--
-- ★무엇을(원 계산 153 본문에서 `searched` 의 일치 조건·정렬만 바꾼 새 함수):
--   인자 = 153 의 13개 + `p_alts text[]`(화면이 용어사전으로 펼친 같은 뜻의 표기들).
--   needle = p_q 와 p_alts 를 소문자·앞뒤 공백 제거·중복 제거(최대 16개, 각 120자).
--     · 영숫자 1~4자(OOS·CAPA·SOP·211) = 낱말 경계 정규식 `\m(oos|capa)s?\M` — 복수 s 허용.
--     · 그 밖 = 소문자 본문에 부분 일치(LIKE ANY). 띄어쓰기 변형은 검색어 쪽에서 만든다 — 띄어 쓴
--       표기는 붙여 쓴 꼴도, 붙여 쓴 한글 4~12자는 가운데 한 곳에 띄운 꼴들도 함께 찾는다.
--       (본문 공백을 지우는 방식은 행마다 정규식이라 4초 → 이 방식 1.3초, 12-03 실측.)
--       종전 본문 결과 ⊆ 새 결과(낱말 경계로 바뀐 짧은 약어만 예외 — 의도한 축소).
--   ★측정(12-03, 운영 DB 30,652행, 트랜잭션 안 임시 함수 → rollback): 데이터 무결성 1.5s(종전 1.0s) ·
--     OOS 1.9s · CAPA 3.0s(결과 3,267건) · Pfizer 0.9s. 8초 제한 안. 새 저장·색인 0.
--   점수(행): 업체명 일치 4(한글 업체명 검색이 그 업체를 먼저) · 본문 일치 3 · 그 밖의 메타(분류·문서 번호·조항·실사관 …, 종전 규칙 그대로
--     **원 검색어만** ilike) 1. 머리말·'지적사항 없음' 행은 일치해도 0 — 결과에는 남고 맨 아래로 간다.
--   정렬 `relevance`(새 값): 문서 점수(행 점수 최댓값) 높은 순 → 최신순. 그 밖의 정렬값은 종전 그대로.
--     relevance 일 때 문서 안 지적 순서도 점수 높은 것 먼저.
--   반환 = 153 과 같은 키 + `needles`(실제로 찾은 표기 목록 — 화면 강조·안내용) + 문서별
--     `match_score`. 기존 키·모양은 그대로라 같은 렌더러가 쓴다.
--
-- ★비용: 색인 없음(새 저장 0). 종전과 같은 순차 읽기 1회 + 행마다 공백 제거 1회. 8초 제한(157 과 같다).
-- ★권한: 공개 화면이 anon 으로 부른다 — anon·authenticated·service_role 에 execute. security invoker 라
--   공개 게이트는 종전처럼 RLS(010)가 강제한다.
-- 되돌리기: `drop function public.findings_search_ranked(text, text, text, text, text, text, text, text,
--   integer, integer, text, text, boolean, text[]);` — 화면은 이 함수가 404 면 종전 findings_search 로 돌아간다.

create or replace function public.findings_search_ranked(
  p_q text default ''::text,
  p_source text default ''::text,
  p_category text default ''::text,
  p_month text default ''::text,
  p_evidence text default ''::text,
  p_review_status text default ''::text,
  p_agency text default ''::text,
  p_sort text default 'relevance'::text,
  p_page integer default 1,
  p_docs_per_page integer default 24,
  p_country text default ''::text,
  p_orig_lang text default ''::text,
  p_text_only boolean default false,
  p_alts text[] default '{}'::text[]
)
returns jsonb
language sql
stable
security invoker
set search_path to 'public', 'extensions'
set work_mem to '16MB'
set statement_timeout to '8s'
as $function$
with p as (
  select
    coalesce(btrim(p_q), '')                                       as q,
    replace(replace(replace(coalesce(btrim(p_q), ''), '\', '\\'), '%', '\%'), '_', '\_') as q_esc,
    coalesce(p_source, '')                                         as f_source,
    coalesce(p_category, '')                                       as f_cat,
    coalesce(p_month, '')                                          as f_month,
    (case when position('..' in coalesce(p_month, '')) > 0
          then coalesce(nullif(split_part(p_month, '..', 1), ''), '0000-00')
          else coalesce(p_month, '') end)                         as f_mfrom,
    (case when position('..' in coalesce(p_month, '')) > 0
          then coalesce(nullif(split_part(p_month, '..', 2), ''), '9999-99')
          else coalesce(p_month, '') end)                         as f_mto,
    coalesce(p_evidence, '')                                       as f_ev,
    coalesce(p_review_status, '')                                  as f_rs,
    coalesce(p_agency, '')                                         as f_agency,
    upper(coalesce(btrim(p_country), ''))                          as f_country,
    (case when upper(coalesce(btrim(p_country), '')) = 'UNKNOWN' then ''
          else upper(coalesce(btrim(p_country), '')) end)          as f_country_key,
    (lower(coalesce(btrim(p_orig_lang), '')) = 'en')                as f_orig_en,
    coalesce(p_text_only, false)                                    as f_text_only,
    case when p_sort in ('relevance', 'date_desc', 'date_asc', 'firm_asc')
         then p_sort else 'relevance' end                          as sort,
    least(greatest(coalesce(p_page, 1), 1), 400000)                as page,
    least(greatest(coalesce(p_docs_per_page, 24), 1), 100)         as per
),
needles as (
  -- 소문자 · 연속 공백 하나로 · 중복 제거. 최대 16개, 각 120자.
  select n, (n ~ '^[a-z0-9]{1,4}$') as short
  from (
    select distinct left(regexp_replace(lower(btrim(x)), '\s+', ' ', 'g'), 120) as n
    from unnest(array[coalesce(p_q, '')] || coalesce(p_alts, '{}'::text[])) as x
  ) a
  where n <> ''
  order by n
  limit 16
),
variants as (
  -- 띄어쓰기 변형은 **검색어 쪽에서** 만든다(본문 공백 제거는 행마다 정규식이라 4초가 걸렸다 — 12-03 실측).
  --   · 공백이 있는 표기 → 공백을 뺀 표기도("데이터 무결성" → "데이터무결성")
  --   · 공백 없는 한글 4~12자 → 가운데 한 곳에 공백을 넣은 표기들("세척밸리데이션" → "세척 밸리데이션" …)
  select v from needles, lateral (
      select n as v
      union all select replace(n, ' ', '') where n ~ ' '
      union all select left(n, k) || ' ' || substr(n, k + 1)
        from generate_series(2, char_length(n) - 2) as k
        where n !~ ' ' and n ~ '[가-힣]' and char_length(n) between 4 and 12
  ) vs
  where not short
),
nd as (
  select
    coalesce((select array_agg(distinct '%' || replace(replace(replace(v, '\', '\\'), '%', '\%'), '_', '\_') || '%')
              from variants), '{}'::text[])                                              as likes,
    coalesce((select array_agg('%' || n || '%') from needles where short), '{}'::text[])   as short_likes,
    (select '\m(' || string_agg(n, '|') || ')s?\M' from needles where short)            as words,
    coalesce((select jsonb_agg(n order by n) from needles), '[]'::jsonb)               as list
),
scored as (
  select
    f.finding_id, f.raw_signal_id, f.source, f.agency, f.published_date, f.firm_name,
    f.firm_key, f.category_code, f.evidence_level, f.review_status, f.country_key,
    f.original_is_english, f.finding_text, f.finding_text_ko,
    left(f.published_date, 7) as month,
    -- 행 점수(일치 안 함 = -1). CASE 라 앞에서 맞으면 뒤(메타 이어붙이기)는 계산하지 않는다.
    (case
       when p.q = '' then 0
       -- 업체명 일치가 맨 위(4): '삼성바이오로직스'를 치면 다른 업체 본문에 이름이 나온 문서보다
       -- 그 업체 문서가 먼저다(12-03 실측: 본문 우선이면 상위 10 중 4건만 그 업체). 업체명은 짧아 싸다.
       when not p.f_text_only
         and (lower(coalesce(f.firm_name, '')) like any (nd.likes)
              or (nd.words is not null and lower(coalesce(f.firm_name, '')) ~ nd.words)) then 4
       when b.lb like any (nd.likes)
         or (nd.words is not null and b.lb like any (nd.short_likes) and b.lb ~ nd.words) then 3
       when p.f_text_only then -1
       when (
          coalesce(f.document_id, '')       || ' ' ||
          coalesce(f.agency, '')             || ' ' ||
          coalesce(f.source, '')             || ' ' ||
          coalesce(f.published_date, '')     || ' ' ||
          coalesce(f.evidence_level, '')      || ' ' ||
          coalesce(f.review_status, '')      || ' ' ||
          replace(coalesce(f.review_status, ''), '_', ' ') || ' ' ||
          coalesce(f.category_code, '')      || ' ' ||
          coalesce(f.category_label_ko, '')  || ' ' ||
          coalesce(f.translation_method, '') || ' ' ||
          coalesce((select string_agg(cr.v, ' ') from jsonb_array_elements_text(f.cfr_refs)  cr(v)), '') || ' ' ||
          coalesce((select string_agg(mr.v, ' ') from jsonb_array_elements_text(f.mfds_refs) mr(v)), '') || ' ' ||
          coalesce((select string_agg(ins.v, ' ') from jsonb_array_elements_text(f.inspector_names) ins(v)), '')
        ) ilike '%' || p.q_esc || '%' then 1
       else -1
     end) as raw_score
  from public.findings f
  cross join p
  cross join nd
  -- offset 0 = 끌어올리기 금지 → 본문 소문자화는 행마다 한 번만.
  cross join lateral (
    select (case when p.q = '' then ''
                 else lower(coalesce(f.finding_text, '') || ' ' || coalesce(f.finding_text_ko, '')) end) as lb
    offset 0
  ) b
),
searched as (
  -- 지적이 아닌 행(캐나다 '기록된 지적사항 없음' · 경고서한 머리말)은 일치해도 점수 0 → 맨 아래.
  -- 일치한 행에만 계산한다(여러 번 참조되는 CTE 라 한 번 만들어 둔다).
  select
    s.finding_id, s.raw_signal_id, s.source, s.agency, s.published_date, s.firm_name,
    s.firm_key, s.category_code, s.evidence_level, s.review_status, s.country_key,
    s.original_is_english, s.month,
    (case when s.raw_score > 0
           and (coalesce(s.finding_text, '') ~* '^\s*no (deficiencies|observations)\M'
             or coalesce(s.finding_text, '') ~* '^\s*(the )?(u\.s\. )?(food and drug administration|fda)\M[^.]{0,120}\minspected\M'
             or coalesce(s.finding_text, '') ~* '^\s*during an inspection of your\M'
             or coalesce(s.finding_text_ko, '') ~ '에 위치한 귀사')
          then 0 else greatest(s.raw_score, 0) end)::int as score
  from scored s
  where s.raw_score >= 0
),
filtered as (
  select s.* from searched s, p
  where (p.f_source = '' or s.source          = p.f_source)
    and (p.f_cat    = '' or s.category_code   = p.f_cat)
    and (p.f_month  = '' or s.month between p.f_mfrom and p.f_mto)
    and (p.f_ev     = '' or s.evidence_level  = p.f_ev)
    and (p.f_rs     = '' or s.review_status   = p.f_rs)
    and (p.f_agency = '' or s.agency          = p.f_agency)
    and (p.f_country = '' or s.country_key     = p.f_country_key)
    and (not p.f_orig_en or s.original_is_english)
),
docs as (
  select
    f.raw_signal_id,
    min(f.published_date) as pub,
    min(f.firm_name)      as firm,
    min(f.finding_id)     as tie,
    max(f.score)          as score,
    count(*)::int         as doc_findings
  from filtered f
  group by f.raw_signal_id
),
ordered as (
  select
    d.raw_signal_id,
    d.score,
    row_number() over (
      order by
        (case when p.sort = 'relevance' then d.score end) desc nulls last,
        (case when p.sort = 'firm_asc' then d.firm end) collate "ko-KR-x-icu" asc nulls last,
        (case when p.sort = 'date_asc' then d.pub  end) asc  nulls last,
        (case when p.sort in ('date_desc', 'relevance') then d.pub end) desc nulls last,
        (case when p.sort = 'firm_asc' then d.pub  end) desc nulls last,
        d.tie asc
    )::int as rn
  from docs d, p
),
tot as (
  select
    (select count(*) from docs)::int                        as doc_total,
    (select coalesce(sum(doc_findings), 0) from docs)::int  as finding_total
),
page_docs as (
  select o.raw_signal_id, o.rn, o.score
  from ordered o, p
  where o.rn > (p.page - 1) * p.per
    and o.rn <= p.page * p.per
),
page_rows as (
  select
    pd.rn, pd.score as doc_score, fl.score,
    f.finding_id, f.raw_signal_id, f.source, f.agency, f.document_id, f.published_date,
    f.inspection_date,
    f.firm_name, f.firm_key, f.category_code, f.category_label_ko, f.finding_text,
    f.finding_text_ko, f.translation_method, f.confidence,
    f.evidence_level, f.review_status, f.evidence_url, f.cfr_refs, f.mfds_refs, f.inspector_names
  from page_docs pd
  join public.findings f on f.raw_signal_id = pd.raw_signal_id
  join filtered fl on fl.finding_id = f.finding_id
),
page_docs_full as (
  select
    pr.rn,
    pr.raw_signal_id,
    max(pr.doc_score)      as match_score,
    min(pr.firm_name)      as firm_name,
    min(pr.source)         as source,
    min(pr.agency)         as agency,
    min(pr.published_date) as published_date,
    min(coalesce(pr.inspection_date, '')) as inspection_date,
    min(pr.document_id)    as document_id,
    min(pr.evidence_url)   as evidence_url,
    min(pr.firm_key)       as firm_key,
    count(*)::int          as matched_findings,
    jsonb_agg(
      jsonb_build_object(
        'finding_id',        pr.finding_id,
        'raw_signal_id',     pr.raw_signal_id,
        'source',            pr.source,
        'agency',            pr.agency,
        'document_id',       pr.document_id,
        'published_date',    pr.published_date,
        'firm_name',         pr.firm_name,
        'firm_key',          pr.firm_key,
        'translation_method', pr.translation_method,
        'confidence',        pr.confidence,
        'category_code',     pr.category_code,
        'category_label_ko', pr.category_label_ko,
        'finding_text',      pr.finding_text,
        'finding_text_ko',   pr.finding_text_ko,
        'evidence_level',    pr.evidence_level,
        'review_status',     pr.review_status,
        'evidence_url',      pr.evidence_url,
        'cfr_refs',          pr.cfr_refs,
        'mfds_refs',         pr.mfds_refs,
        'inspector_names',  pr.inspector_names
      ) order by (case when (select sort from p) = 'relevance' then pr.score end) desc nulls last,
                 pr.finding_id
    ) as findings
  from page_rows pr
  group by pr.rn, pr.raw_signal_id
),
fac_source as (
  select s.source as v, count(*)::int as c from searched s, p
  where (p.f_cat = '' or s.category_code = p.f_cat) and (p.f_month = '' or s.month between p.f_mfrom and p.f_mto)
    and (p.f_ev = '' or s.evidence_level = p.f_ev) and (p.f_rs = '' or s.review_status = p.f_rs)
    and (p.f_agency = '' or s.agency = p.f_agency) and (p.f_country = '' or s.country_key = p.f_country_key)
    and (not p.f_orig_en or s.original_is_english)
  group by s.source
),
fac_cat as (
  select s.category_code as v, count(*)::int as c from searched s, p
  where (p.f_source = '' or s.source = p.f_source) and (p.f_month = '' or s.month between p.f_mfrom and p.f_mto)
    and (p.f_ev = '' or s.evidence_level = p.f_ev) and (p.f_rs = '' or s.review_status = p.f_rs)
    and (p.f_agency = '' or s.agency = p.f_agency) and (p.f_country = '' or s.country_key = p.f_country_key)
    and (not p.f_orig_en or s.original_is_english)
  group by s.category_code
),
fac_month as (
  select s.month as v, count(*)::int as c from searched s, p
  where (p.f_source = '' or s.source = p.f_source) and (p.f_cat = '' or s.category_code = p.f_cat)
    and (p.f_ev = '' or s.evidence_level = p.f_ev) and (p.f_rs = '' or s.review_status = p.f_rs)
    and (p.f_agency = '' or s.agency = p.f_agency) and (p.f_country = '' or s.country_key = p.f_country_key)
    and (not p.f_orig_en or s.original_is_english)
  group by s.month
),
fac_ev as (
  select s.evidence_level as v, count(*)::int as c from searched s, p
  where (p.f_source = '' or s.source = p.f_source) and (p.f_cat = '' or s.category_code = p.f_cat)
    and (p.f_month = '' or s.month between p.f_mfrom and p.f_mto) and (p.f_rs = '' or s.review_status = p.f_rs)
    and (p.f_agency = '' or s.agency = p.f_agency) and (p.f_country = '' or s.country_key = p.f_country_key)
    and (not p.f_orig_en or s.original_is_english)
  group by s.evidence_level
),
fac_rs as (
  select s.review_status as v, count(*)::int as c from searched s, p
  where (p.f_source = '' or s.source = p.f_source) and (p.f_cat = '' or s.category_code = p.f_cat)
    and (p.f_month = '' or s.month between p.f_mfrom and p.f_mto) and (p.f_ev = '' or s.evidence_level = p.f_ev)
    and (p.f_agency = '' or s.agency = p.f_agency) and (p.f_country = '' or s.country_key = p.f_country_key)
    and (not p.f_orig_en or s.original_is_english)
  group by s.review_status
),
fac_agency as (
  select s.agency as v, count(*)::int as c from searched s, p
  where (p.f_source = '' or s.source = p.f_source) and (p.f_cat = '' or s.category_code = p.f_cat)
    and (p.f_month = '' or s.month between p.f_mfrom and p.f_mto) and (p.f_ev = '' or s.evidence_level = p.f_ev)
    and (p.f_rs = '' or s.review_status = p.f_rs) and (p.f_country = '' or s.country_key = p.f_country_key)
    and (not p.f_orig_en or s.original_is_english)
  group by s.agency
),
dash_agency as (
  select f.agency as v, count(*)::int as c from filtered f group by f.agency
),
dash_agency_docs as (
  select f.agency as v, count(distinct f.raw_signal_id)::int as c from filtered f group by f.agency
),
dash_cat as (
  select f.category_code as v, count(*)::int as c from filtered f group by f.category_code
),
dash_month as (
  select f.month as v, count(*)::int as c from filtered f group by f.month
),
dash_month_docs as (
  select f.month as v, count(distinct f.raw_signal_id)::int as c from filtered f group by f.month
),
dash_country as (
  select
    f.country_key                                as v,
    count(distinct f.raw_signal_id)::int          as docs,
    count(*)::int                                 as findings
  from filtered f
  group by f.country_key
),
firm_counts as (
  select f.firm_key, f.firm_name, count(*)::int as nc
  from filtered f
  where coalesce(f.firm_key, '') <> ''
  group by f.firm_key, f.firm_name
),
firm_totals as (
  select fc.firm_key, sum(fc.nc)::int as c
  from firm_counts fc
  group by fc.firm_key
  order by sum(fc.nc) desc, fc.firm_key asc
  limit 10
),
firm_best_name as (
  select distinct on (fc.firm_key) fc.firm_key, fc.firm_name
  from firm_counts fc
  order by fc.firm_key, fc.nc desc, length(fc.firm_name) desc, fc.firm_name asc
),
dash_firms as (
  select ft.firm_key as k, fb.firm_name as name, ft.c
  from firm_totals ft
  join firm_best_name fb on fb.firm_key = ft.firm_key
)
select jsonb_build_object(
  'documents', coalesce(
      (select jsonb_agg(
         jsonb_build_object(
           'raw_signal_id',    d.raw_signal_id,
           'firm_name',        d.firm_name,
           'firm_key',         d.firm_key,
           'source',           d.source,
           'agency',           d.agency,
           'published_date',   d.published_date,
           'inspection_date',  d.inspection_date,
           'document_id',      d.document_id,
           'evidence_url',     d.evidence_url,
           'matched_findings', d.matched_findings,
           'match_score',      d.match_score,
           'findings',         d.findings
         ) order by d.rn
       ) from page_docs_full d),
      '[]'::jsonb),
  'totals', jsonb_build_object(
      'documents', (select doc_total from tot),
      'findings',  (select finding_total from tot)),
  'facets', jsonb_build_object(
      'by_source',        coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by c desc, v asc) from fac_source), '[]'::jsonb),
      'by_category',      coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by c desc, v asc) from fac_cat),    '[]'::jsonb),
      'by_month',         coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by v desc)          from fac_month),  '[]'::jsonb),
      'by_evidence',      coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by v asc)           from fac_ev),     '[]'::jsonb),
      'by_review_status', coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by c desc, v asc) from fac_rs),     '[]'::jsonb),
      'by_agency',        coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by c desc, v asc) from fac_agency), '[]'::jsonb)),
  'dash', jsonb_build_object(
      'by_agency',   coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by c desc, v asc) from dash_agency), '[]'::jsonb),
      'by_agency_docs', coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by c desc, v asc) from dash_agency_docs), '[]'::jsonb),
      'by_category', coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by c desc, v asc) from dash_cat),    '[]'::jsonb),
      'by_month',    coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by v asc)          from dash_month),  '[]'::jsonb),
      'by_month_docs', coalesce((select jsonb_agg(jsonb_build_object('v', v, 'c', c) order by v asc)          from dash_month_docs), '[]'::jsonb),
      'by_country',  coalesce((select jsonb_agg(jsonb_build_object('v', v, 'docs', docs, 'findings', findings) order by docs desc, v asc) from dash_country), '[]'::jsonb),
      'top_firms',   coalesce((select jsonb_agg(jsonb_build_object('firm_key', k, 'firm_name', name, 'c', c) order by c desc, k asc) from dash_firms), '[]'::jsonb)),
  'page',          (select page from p),
  'docs_per_page', (select per from p),
  'pages',         (select case when (select per from p) > 0
                                then ((select doc_total from tot) + (select per from p) - 1) / (select per from p)
                                else 0 end),
  'sort',          (select sort from p),
  'needles',       (select list from nd)
);
$function$;

revoke execute on function public.findings_search_ranked(
  text, text, text, text, text, text, text, text, integer, integer, text, text, boolean, text[]) from public;
grant execute on function public.findings_search_ranked(
  text, text, text, text, text, text, text, text, integer, integer, text, text, boolean, text[])
  to anon, authenticated, service_role;

notify pgrst, 'reload schema';
