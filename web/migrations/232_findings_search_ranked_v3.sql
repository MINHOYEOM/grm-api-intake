-- 232 findings_search_ranked v3 — 낱말을 나눠 모두 든 글도 찾는다. 186 의 규칙에 한 단계를 더하고, 인자 p_groups·p_firm_keys 를 덧붙인다.
-- ★미적용 — 대표 승인 뒤 적용한다.
--
-- ★왜(2026-12-30 실측): 지적 검색(/findings/)은 구절을 통째로만 찾는다. '장갑 손상' 0건 · '청정실차압' 1건인데,
--   통합 검색(/search/)은 낱말마다 같은 뜻의 표기를 함께 찾아 12건 · 138건이다.
-- ★어떻게:
--   · p_groups = 낱말마다 정규식 하나(통합 검색 화면의 groupRx 와 같은 것, 소문자). 2~6개.
--     모두 맞은 글을 찾고, 낱말이 한 문장에 함께 있으면 2점, 떨어져 있으면 1점 — 뜻이 맞는 글이 위로 온다.
--     붙여 쓴 '청정실차압' 은 DB 가 나눌 수 없다 — 말의 표를 가진 화면이 나눠서 보낸다.
--   · p_firm_keys = 업체로 좁히기. '휴온스 세척' 처럼 업체 이름과 낱말을 함께 치면 화면이 이름을 업체 키로 읽어 보낸다.
--     업체 이름은 글에 없어 낱말로는 0건이다. 이때는 낱말이 하나여도 p_groups 로 찾는다. 검색어를 비우면 그 업체의 글 전부.
--   · p_groups 도 p_alts 도 없으면 띄어 쓴 검색어를 DB 가 나눠 본다. 종전 규칙으로 한 건이라도 있으면 쓰지 않는다
--     → p_groups 없는 지금 화면은 0건이던 검색어만 결과가 달라진다.
-- ★인자가 늘어 서명이 바뀐다: 옛 함수를 지우고 만든다(둘이 함께 있으면 PostgREST 가 고르지 못한다).
--   두 인자는 기본값이 있어 지금 화면의 부르는 방식 그대로 된다.
-- ★순서: 이 함수가 운영에 들어간 뒤에 화면이 p_groups 를 보내야 한다. 먼저 보내면 404 → 종전 검색으로 떨어진다.
-- ★되돌리기: rollback/232_findings_search_ranked_v3_down.sql (화면이 p_groups 를 보내고 있으면 화면부터 되돌린다)

begin;
drop function if exists public.findings_search_ranked(
  text, text, text, text, text, text, text, text, integer, integer, text, text, boolean, text[]);

create function public.findings_search_ranked(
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
  p_alts text[] default '{}'::text[],
  p_groups text[] default '{}'::text[],
  p_firm_keys text[] default '{}'::text[]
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
    -- [186] 낱말 경계를 ASCII 로: '\m…\M' 은 한글도 낱말 글자로 봐서 'OOS가'·'CAPA를'(조사 붙은 약어)을 놓쳤다.
    (select '(^|[^a-z0-9])(' || string_agg(n, '|') || ')s?($|[^a-z0-9])' from needles where short) as words,
    -- [186] 업체명 일치(4점)에 쓰는 짧은 약어 = **사용자가 친 검색어 자체** + 펼친 표기가 **모두** 짧을 때의
    --   표기(한글 업체명 펼침 '테바' → 'teva' 의 모양). 용어사전 펼침에는 늘 긴 표기가 함께 오므로 거기 붙은
    --   약어(APS·PW·QA …)는 빠진다 — '배지충전' 상위에 '… dba APS Pharmacy' 약국 문서 4건이 먼저 왔다.
    (select '(^|[^a-z0-9])(' || string_agg(s.n, '|') || ')s?($|[^a-z0-9])'
       from needles s
      where s.short
        and (s.n = regexp_replace(lower(btrim(coalesce(p_q, ''))), '\s+', ' ', 'g')
             or not exists (select 1 from needles l
                             where not l.short
                               and l.n <> regexp_replace(lower(btrim(coalesce(p_q, ''))), '\s+', ' ', 'g'))))
                                                                                         as qword,
    coalesce((select jsonb_agg(n order by n) from needles), '[]'::jsonb)               as list,
    -- [232] 낱말마다 정규식 하나 — 모두 든 글을 찾는다. 화면이 묶음(p_groups)을 주면 그것을, 안 주면 띄어 쓴 검색어를 나눈다.
    --   나눌 때 영문은 낱말 첫머리부터, 4자까지는 끝도 맞춘다('oos' 가 'loose' 에 걸리지 않게).
    (select case when count(*) between (case when cardinality(p_firm_keys) > 0 then 1 else 2 end) and 6 then array_agg(left(g, 4000)) end
       from unnest(p_groups) g where btrim(g) <> '')                                     as groups,
    --   같은 뜻의 표기(p_alts)가 함께 온 말은 사전에 있는 말이라 나누지 않는다(괜한 비교로 느려지지 않게).
    (select case when coalesce(cardinality(p_alts), 0) = 0 and coalesce(cardinality(p_groups), 0) = 0 and count(*) between 2 and 6 and min(char_length(w)) >= 2 then array_agg(
              case when w ~ '^[a-z0-9]' then '(^|[^a-z0-9])' else '' end
              || regexp_replace(w, '([^a-z0-9가-힣])', '\\\1', 'g')
              || case when w ~ '^[a-z0-9]{1,4}$' then 's?($|[^a-z0-9])' else '' end) end
       from (select distinct w from regexp_split_to_table(lower(btrim(left(coalesce(p_q, ''), 200))), '\s+') w) t)
                                                                                         as words_all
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
              or (nd.qword is not null and lower(coalesce(f.firm_name, '')) ~ nd.qword)) then 4
       when b.lb like any (nd.likes)
         or (nd.words is not null and b.lb like any (nd.short_likes) and b.lb ~ nd.words) then 3
       -- [232] 낱말이 모두 든 글(-3) — 구절이 그대로 있는 글(3)보다 아래. 점수는 아래 near 에서 2 또는 1 로 정한다.
       when nd.groups is not null and b.lb ~ all (nd.groups) then -3
       -- [232] 화면이 묶음을 안 주었을 때 나눠 찾은 글(-2) — 다른 일치가 하나도 없을 때만 쓴다(searched).
       when p.f_text_only then case when b.lb ~ all (nd.words_all) then -2 else -1 end
       -- [186] 분류 이름도 같은 뜻·띄어쓰기 변형으로 — 종전엔 원 검색어만 비교해 '세척밸리데이션' 575건 vs
       --   '세척 밸리데이션'·'cleaning validation' 232건처럼 띄어쓰기·언어에 따라 건수가 2~3배 갈렸다.
       when lower(coalesce(f.category_label_ko, '')) like any (nd.likes) then 1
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
       when (lower(coalesce(f.firm_name, '')) || ' ' || b.lb) ~ all (nd.words_all) then -2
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
  where coalesce(cardinality(p_firm_keys), 0) = 0 or f.firm_key = any (p_firm_keys)
),
matched as (
  -- 지적이 아닌 행(캐나다 '기록된 지적사항 없음' · 경고서한 머리말)은 일치해도 점수 0 → 맨 아래.
  -- 일치한 행에만 계산한다(여러 번 참조되는 CTE 라 한 번 만들어 둔다).
  select
    s.finding_id, s.raw_signal_id, s.source, s.agency, s.published_date, s.firm_name,
    s.firm_key, s.category_code, s.evidence_level, s.review_status, s.country_key,
    s.original_is_english, s.month,
    (case when s.raw_score <> 0
           and (coalesce(s.finding_text, '') ~* '^\s*no (deficiencies|observations)\M'
             or coalesce(s.finding_text, '') ~* '^\s*(the )?(u\.s\. )?(food and drug administration|fda)\M[^.]{0,120}\minspected\M'
             or coalesce(s.finding_text, '') ~* '^\s*during an inspection of your\M'
             or coalesce(s.finding_text_ko, '') ~ '에 위치한 귀사')
          then 0 when s.raw_score < 0 then 1 else s.raw_score end)::int as score,
    s.raw_score
  from scored s
  where s.raw_score <> -1
),
searched as (
  -- [232] 나눠 찾은 글은 그대로 찾은 글이 하나도 없을 때만.
  select m.* from matched m
  where m.raw_score <> -2 or not exists (select 1 from matched x where x.raw_score <> -2)
),
kept as (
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
near as (
  -- [232] 낱말들이 한 문장에 함께 있는 글 — 떨어져 있는 글보다 먼저 보인다('장갑 손상' → 장갑이 찢어진 글).
  --   글을 문장으로 나누는 일이 무거워 최근 300건만 본다.
  select k.finding_id
  from (select kk.finding_id from kept kk, p
         where kk.raw_score < 0 and kk.score = 1 and p.sort = 'relevance'
         order by kk.published_date desc, kk.finding_id limit 300) k
  join public.findings f on f.finding_id = k.finding_id
  cross join nd
  where exists (
    select 1 from regexp_split_to_table(
      lower(coalesce(f.finding_text, '') || E'\n' || coalesce(f.finding_text_ko, '')), '[.;?!]\s|\n') t(line)
    where t.line ~ all (coalesce(nd.groups, nd.words_all)))
),
filtered as (
  select k.finding_id, k.raw_signal_id, k.agency, k.published_date, k.firm_name, k.firm_key,
    k.category_code, k.country_key, k.month,
    (case when k.finding_id in (select n.finding_id from near n) then 2 else k.score end) as score
  from kept k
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
  text, text, text, text, text, text, text, text, integer, integer, text, text, boolean, text[], text[], text[]) from public;
grant execute on function public.findings_search_ranked(
  text, text, text, text, text, text, text, text, integer, integer, text, text, boolean, text[], text[], text[])
  to anon, authenticated, service_role;

commit;
notify pgrst, 'reload schema';
