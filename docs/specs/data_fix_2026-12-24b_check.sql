-- data-fix-2026-12-24b 대조(읽기 전용). WHO 진단기기 공지 7행 qa_relevance Possible→Unrelated.
-- ① 칸 상태: 적용 전 before 7, 적용 뒤 after 7 이어야 한다.
with plan(source, document_id, field, before, after) as (values
  ('WHO', '50f8501e0d56', 'qa_relevance', 'Possible', 'Unrelated'),
  ('WHO', 'd2990eeabe51', 'qa_relevance', 'Possible', 'Unrelated'),
  ('WHO', '8ee7db9d46e6', 'qa_relevance', 'Possible', 'Unrelated'),
  ('WHO', '9fdf0e7ba310', 'qa_relevance', 'Possible', 'Unrelated'),
  ('WHO', 'dea41031927f', 'qa_relevance', 'Possible', 'Unrelated'),
  ('WHO', '7551aea8f0db', 'qa_relevance', 'Possible', 'Unrelated'),
  ('WHO', '6b6b6846919a', 'qa_relevance', 'Possible', 'Unrelated')
)
select case when r.raw_signal_id is null then 'not_found'
            when coalesce(r.row_json::jsonb ->> p.field, '') = p.before then 'before'
            when coalesce(r.row_json::jsonb ->> p.field, '') = p.after then 'after'
            else 'unexpected' end as state, count(*)
from plan p left join public.raw_signals r
  on r.source = p.source and r.document_id = p.document_id
group by 1 order by 1;

-- ② 소식 화면(60일 창)에 남은 이 7행 — 적용 뒤 0행이어야 한다.
with plan(document_id) as (values ('50f8501e0d56'), ('d2990eeabe51'), ('8ee7db9d46e6'), ('9fdf0e7ba310'), ('dea41031927f'), ('7551aea8f0db'), ('6b6b6846919a'))
select n.source, n.published_date, n.title
  from plan p join public.raw_signals r on r.source = 'WHO' and r.document_id = p.document_id
         join public.regulatory_news(60) n on n.source = r.source and n.title = btrim(r.title)
                                           and n.published_date = r.published_date;
