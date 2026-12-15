-- 용어사전 병합(2026-12-16): 합쳐 없어진 용어 id 의 지적↔용어 엣지를 남는 id 로 옮긴다.
-- finding_term 은 kg_edges.py 가 glossary.json 에서 다시 계산할 수 있는 파생 테이블이다.
-- 남는 id 에 같은 지적이 이미 있으면 그대로 두고(on conflict do nothing), 옛 id 행만 지운다.
begin;

with m(old_id, new_id) as (
  values ('air-handling', 'hvac'),
         ('quality-control-unit', 'quality-unit'),
         ('written-procedure', 'procedure'),
         ('change-management', 'change-control')
)
insert into public.finding_term (finding_id, term_id, surface, confidence)
select ft.finding_id, m.new_id, ft.surface, ft.confidence
from public.finding_term ft
join m on m.old_id = ft.term_id
on conflict (finding_id, term_id) do nothing;

delete from public.finding_term
where term_id in ('air-handling', 'quality-control-unit', 'written-procedure', 'change-management');

commit;
