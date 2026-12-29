-- MHRA 원문 걷기 되돌리기 — 보관해 둔 원문을 findings 에 돌려놓는다.
-- ★이것을 하면 공개 검색에 MHRA 원문이 다시 나간다. 코드(source_text_policy)도 함께 되돌려야 다음 수집·갱신이 요약으로 덮지 않는다.
begin;
set local statement_timeout='30s';
set local lock_timeout='5s';

update public.findings f
   set finding_text = o.finding_text,
       finding_text_ko = o.finding_text_ko,
       translation_method = o.translation_method
  from public.findings_withheld_original o
 where f.finding_id = o.finding_id
   and f.source = 'MHRA GMP NCR';
-- 확인: 8 행이어야 한다.
commit;
-- 이어서 캐시를 다시 계산한다: apply.sql [3] 과 같은 문장을 한 번 더 돌린다.
