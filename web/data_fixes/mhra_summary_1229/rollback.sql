-- MHRA 원문 걷기 되돌리기 — 보관해 둔 원문을 findings 에 돌려놓는다.
-- ★이것을 하면 공개 검색에 MHRA 원문이 다시 나간다. 코드(source_text_policy)도 함께 되돌려야 다음 수집·갱신이 요약으로 덮지 않는다.
begin;
set local statement_timeout='30s';
set local lock_timeout='5s';

update public.findings f
   set finding_text = t.old_value,
       finding_text_ko = k.old_value,
       translation_method = 'llm_assisted'
  from public.axis_fix_backup t, public.axis_fix_backup k
 where f.source = 'MHRA GMP NCR'
   and t.table_name = 'findings' and t.row_key = f.finding_id and t.column_name = 'finding_text'
   and t.reason like 'mhra_summary_1229:%'
   and k.table_name = 'findings' and k.row_key = f.finding_id and k.column_name = 'finding_text_ko'
   and k.reason like 'mhra_summary_1229:%';
-- 확인: 8 행이어야 한다.
commit;
-- 이어서 캐시를 다시 계산한다: apply.sql [3] 과 같은 문장을 한 번 더 돌린다.
