-- 198 유사 사례 계산: 옛 식(079)과 새 식의 답이 글자까지 같고 임시 파일이 줄었는지 격리 PostgreSQL 에서 확인한다.
create schema if not exists extensions;
create extension if not exists pg_trgm schema extensions;
create table public.findings (
  finding_id text primary key, raw_signal_id text, source text, agency text, published_date date, firm_name text,
  category_code text, evidence_level text, review_status text, finding_text text, finding_text_ko text not null default '',
  finding_language text, scope_status text,
  search_tsv tsvector generated always as (to_tsvector('simple', coalesce(nullif(finding_text_ko, ''), finding_text))) stored);
select setseed(0.42);
-- 지적 4,000건: 3건 중 1건은 같은 본문이 여러 문서에 반복되고, 발행일이 자주 겹친다(타이브레이크 확인).
insert into public.findings (finding_id, raw_signal_id, source, agency, published_date, firm_name, category_code, evidence_level,
                             review_status, finding_text, finding_text_ko, finding_language, scope_status)
select 'f' || lpad(g::text, 5, '0'), 'r' || (g / 4), 'S', 'A', date '2020-01-01' + (random() * 60)::int, 'Firm ' || (g % 900), 'C', 'E', 'y',
       'english', case when g % 11 = 0 then '' when g % 3 = 0
         then (select string_agg('w' || i || repeat(chr(97 + i % 26), i % 5), ' ' order by i) from generate_series(g % 300, g % 300 + 60) i)
         else (select string_agg('w' || x || repeat(chr(97 + x % 26), x % 5), ' ')
                 from (select (4000 * power(random(), 4))::int + g * 0 as x from generate_series(1, 60 + g % 30)) q) end,
       case when g % 22 = 0 then 'KO' else 'EN' end, case when g % 29 = 0 then 'no' else 'ok' end
  from generate_series(1, 4000) g;
create index on public.findings using gin (to_tsvector('simple', coalesce(nullif(finding_text_ko, ''), finding_text)));
analyze public.findings;

-- 옛 식(079 본문, 이름만 다르다)
create or replace function public.old_similar_compute(
  p_finding_id text,
  p_limit int default 5
)
returns jsonb
language sql
stable
security definer
set search_path = public, extensions
as $$
  with base as (
    select f.finding_id, f.raw_signal_id,
           coalesce(nullif(f.finding_text_ko, ''), f.finding_text) as txt
    from public.findings f
    where f.finding_id = p_finding_id
      and (f.finding_text_ko <> '' or f.finding_language = 'KO')
      and f.scope_status = 'ok'
  ),
  input as (
    select b.finding_id, b.raw_signal_id,
           left(btrim(b.txt), 500) as q,
           greatest(1, least(coalesce(p_limit, 5), 50)) as lim
    from base b
  ),
  tsq as materialized (
    select case
      when websearch_to_tsquery('simple', i.q)::text = '' then null
      else to_tsquery('simple', replace(websearch_to_tsquery('simple', i.q)::text, ' & ', ' | '))
    end as tq
    from input i
  ),
  matches as (
    select
      f.finding_id, f.raw_signal_id, f.source, f.agency, f.published_date,
      f.firm_name, f.category_code, f.evidence_level, f.review_status,
      coalesce(nullif(f.finding_text_ko, ''), f.finding_text) as search_text,
      md5(coalesce(nullif(f.finding_text_ko, ''), f.finding_text)) as grp,
      ts_rank(f.search_tsv, t.tq) as fts_rank
    from public.findings f, input i, tsq t
    where char_length(i.q) >= 2
      and (f.finding_text_ko <> '' or f.finding_language = 'KO')
      and f.scope_status = 'ok'
      and f.raw_signal_id is distinct from i.raw_signal_id
      and f.finding_id <> i.finding_id
      and t.tq is not null
      and to_tsvector('simple', coalesce(nullif(f.finding_text_ko, ''), f.finding_text)) @@ t.tq
  ),
  groups as (
    select grp,
      count(distinct raw_signal_id) as dup_documents,
      count(*) as dup_findings,
      max(fts_rank) as best_rank
    from matches
    group by grp
  ),
  reps as (
    select distinct on (grp) *
    from matches
    order by grp, published_date desc, finding_id asc
  ),
  window_reps as (
    select r.finding_id, r.raw_signal_id, r.source, r.agency, r.published_date,
      r.firm_name, r.category_code, r.evidence_level, r.review_status, r.search_text,
      g.dup_documents, g.dup_findings, g.best_rank
    from reps r
    join groups g using (grp)
    order by g.best_rank desc, r.published_date desc, r.finding_id asc
    limit 400
  ),
  scored as (
    select w.*,
      (0.6 * similarity(w.search_text, i.q) + 0.4 * w.best_rank) as group_score
    from window_reps w, input i
  )
  select jsonb_build_object(
    'items', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'finding_id', finding_id,
          'raw_signal_id', raw_signal_id,
          'source', source,
          'agency', agency,
          'published_date', published_date,
          'firm_name', firm_name,
          'category_code', category_code,
          'evidence_level', evidence_level,
          'review_status', review_status,
          'text', search_text,
          'score', round(group_score::numeric, 4),
          'dup_documents', dup_documents,
          'dup_findings', dup_findings
        )
        order by group_score desc, published_date desc, finding_id asc
      )
      from (
        select * from scored
        order by group_score desc, published_date desc, finding_id asc
        limit (select lim from input)
      ) top_items
    ), '[]'::jsonb)
  );
$$;

\ir ../../web/migrations/198_similar_compute_late_text.sql

do $$
declare r record; n integer := 0; a text; b text;
begin
  for r in (select finding_id from public.findings order by md5(finding_id) limit 25) loop
    a := public.old_similar_compute(r.finding_id, 5)::text || public.old_similar_compute(r.finding_id, 50)::text;
    b := public.findings_similar_to_compute(r.finding_id, 5)::text || public.findings_similar_to_compute(r.finding_id, 50)::text;
    assert a = b, 'different answer: ' || r.finding_id;
    if b like '%"score"%' then n := n + 1; end if;
  end loop;
  assert n >= 15, 'too few non-empty answers: ' || n;
  assert public.findings_similar_to_compute('nope', 5) = '{"items": []}'::jsonb, 'missing id';
end $$;

-- 임시 파일: 같은 메모리에서 새 식이 옛 식의 절반 아래여야 한다.
set work_mem = '1MB';
do $$
declare p json; o bigint; w bigint; id text;
begin
  select finding_id into id from public.findings where scope_status = 'ok' and finding_text_ko <> '' and finding_id > 'f00100' order by 1 limit 1;
  execute format('explain (analyze, buffers, format json) select public.old_similar_compute(%L, 5)', id) into p;
  o := (p->0->'Plan'->>'Temp Written Blocks')::bigint;
  execute format('explain (analyze, buffers, format json) select public.findings_similar_to_compute(%L, 5)', id) into p;
  w := (p->0->'Plan'->>'Temp Written Blocks')::bigint;
  raise notice 'temp blocks old % new %', o, w;
  assert o > 0 and w * 2 < o, format('temp old %s new %s', o, w);
end $$;
