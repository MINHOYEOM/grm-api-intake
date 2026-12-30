-- 234 되돌리기: 108 본문 그대로.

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
