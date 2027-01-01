-- 234 용어 연결 점검이 국문 칸이 빈 식약처 글도 센다. 108 의 kg_link_health 와 다른 곳은 term 의 where 한 곳이다.
-- 식약처 글은 원문이 국문이라 finding_text_ko 가 비어도 공개된다(finding_language = 'KO'). 국문 칸이 찬 글만 세면
-- 이 글들이 연결에서 빠져도 점검 숫자에 나타나지 않는다. 읽는 쪽(kg_link_new.fetch_recent_texts)과 같은 조건이다.
-- kg_link_new.py 가 먼저 돈 뒤 적용한다 — 먼저 적용하면 아직 연결하지 않은 글이 분모에만 들어간다.

create or replace function public.kg_link_health(p_days integer default 7, p_grace_hours integer default 36)
returns jsonb
language sql
stable
security invoker
set search_path = public
as $$
  with w as (
    select f.*
      from public.findings f
     where f.ingested_at >= now() - make_interval(days => greatest(coalesce(p_days, 7), 1))
       and f.ingested_at <  now() - make_interval(hours => greatest(coalesce(p_grace_hours, 36), 0))
  ),
  fei as (
    select count(*) as n, count(*) filter (where w.fei is not null) as filled
      from w
     where w.source = 'FDA 483'
       and exists (select 1 from public.raw_signals r
                    where r.raw_signal_id = w.raw_signal_id
                      and r.raw_json like '{%'
                      and (r.raw_json::jsonb ->> 'fei_number') ~ '^[0-9]{7,10}$')
  ),
  clause as (
    select w.source,
           count(*) as expected,
           count(*) filter (where exists (select 1 from public.finding_clause c
                                           where c.finding_id = w.finding_id and c.confidence >= 0.8)) as linked
      from w
     where exists (
             select 1
               from (select jsonb_array_elements_text(w.cfr_refs) as raw where jsonb_typeof(w.cfr_refs) = 'array'
                     union all
                     select jsonb_array_elements_text(w.mfds_refs) where jsonb_typeof(w.mfds_refs) = 'array') x
               cross join lateral public.grm_parse_citation(x.raw) p
              where p.confidence >= 0.8)
     group by w.source
  ),
  term as (
    select w.source,
           count(*) as texts,
           count(*) filter (where exists (select 1 from public.finding_term t where t.finding_id = w.finding_id)) as linked
      from w
     where coalesce(w.finding_text_ko, '') <> ''
        or (w.finding_language = 'KO' and w.finding_text ~ '[가-힣]')
     group by w.source
  )
  select jsonb_build_object(
    'window_days', greatest(coalesce(p_days, 7), 1),
    'grace_hours', greatest(coalesce(p_grace_hours, 36), 0),
    'fei', (select jsonb_build_object('fillable', n, 'filled', filled) from fei),
    'clause', coalesce((select jsonb_agg(jsonb_build_object('source', source, 'expected', expected, 'linked', linked)
                                         order by source) from clause), '[]'::jsonb),
    'term', coalesce((select jsonb_agg(jsonb_build_object('source', source, 'texts', texts, 'linked', linked)
                                       order by source) from term), '[]'::jsonb)
  );
$$;
revoke all on function public.kg_link_health(integer, integer) from public, anon, authenticated;
