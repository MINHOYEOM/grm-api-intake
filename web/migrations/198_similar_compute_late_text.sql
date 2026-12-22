-- 198 similar_compute_late_text — 유사 사례 계산이 임시 파일을 덜 쓰게 한다(답은 그대로).
-- 197 과 독립이다(순서 무관). 함수 1개 교체뿐 — 표·권한·예약은 건드리지 않는다. ★적용은 사람이 한다.
--
-- ★왜(2026-12-23 pg_stat_statements, 12-12 부터 11일): 임시 파일 쓰기의 대부분을 유사 사례 캐시 갱신 하나가 냈다
--   (56회 호출에 약 63GB. 다음 작업은 0.4GB). 디스크 IO 한도를 쓰는 만큼 장애 때 여유가 줄어든다.
--   원인: matches 는 두 번 읽혀 통째로 저장되는데, 일치하는 지적 수천~1.8만 행에 본문까지 실었다.
-- ★무엇을: matches 에는 순위에 필요한 값만 두고, 고른 400건에만 본문·업체명 등을 붙인다. 순위·묶음·타이브레이크·반환은 079 그대로.
-- ★검증: tests/sql/similar_compute_late_text.sql 이 옛 식과 새 식의 답을 글자까지 대조한다.
-- ★적용 전 확인: 운영 본문이 079 와 같은지(주석·공백 제외 md5 = 85496c83561a911d7a1eafaff29abccf, 12-23 확인)
--   select md5(regexp_replace(regexp_replace(prosrc,'--[^\n]*','','g'),'\s','','g')) from pg_proc
--    where oid = 'public.findings_similar_to_compute(text,integer)'::regprocedure;
-- ★되돌리기: 079 파일의 findings_similar_to 정의를 이름만 findings_similar_to_compute 로 바꿔 실행한다(092 가 이름만 바꾼 본문).

create or replace function public.findings_similar_to_compute(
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
  -- ★[079] `as materialized` — 이 CTE 는 한 번만 참조되므로 종전엔 인라인되어
  --   `websearch_to_tsquery(500자)+to_tsquery(107항)` 이 **매치 행마다** 다시 돌았다
  --   (실측 지배 원인 · 약 8.5초). 값은 input 1행의 결정론 함수라 1회 평가로 고정해도
  --   결과가 바뀌지 않는다 — 바뀌는 것은 평가 **횟수**뿐이다.
  tsq as materialized (
    select case
      when websearch_to_tsquery('simple', i.q)::text = '' then null
      else to_tsquery('simple', replace(websearch_to_tsquery('simple', i.q)::text, ' & ', ' | '))
    end as tq
    from input i
  ),
  -- ★[198] 본문·업체명 등은 여기 싣지 않는다. 이 묶음은 두 번 읽혀 통째로 저장되는데, 일치가 ~1.8만 행이라
  --   본문까지 실으면 호출마다 수십 MB 가 임시 파일로 나갔다. 고른 400건에만 아래에서 붙인다(결과 동일).
  matches as (
    -- 같은 문서(raw_signal_id) 제외는 종전대로 **집계 이전**에 적용 — "기준 외 N개 문서" 의미.
    select
      f.finding_id, f.raw_signal_id, f.published_date,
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
    select distinct on (grp) grp, finding_id, published_date
    from matches
    order by grp, published_date desc, finding_id asc
  ),
  picked as (
    select r.finding_id, g.dup_documents, g.dup_findings, g.best_rank
    from reps r
    join groups g using (grp)
    order by g.best_rank desc, r.published_date desc, r.finding_id asc
    limit 400
  ),
  window_reps as (
    select f.finding_id, f.raw_signal_id, f.source, f.agency, f.published_date,
      f.firm_name, f.category_code, f.evidence_level, f.review_status,
      coalesce(nullif(f.finding_text_ko, ''), f.finding_text) as search_text,
      p.dup_documents, p.dup_findings, p.best_rank
    from picked p
    join public.findings f on f.finding_id = p.finding_id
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
