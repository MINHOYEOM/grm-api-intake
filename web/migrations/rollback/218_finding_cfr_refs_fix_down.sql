-- 218 되돌리기 — 218 이 바꾼 조항칸·엣지만 되돌리고(그 뒤 다른 값으로 바뀐 행은 둔다) 113 본문으로 돌린다.
begin;

-- 218 이 더한 엣지 지우기
delete from public.finding_clause fc
 using public.axis_fix_backup b
 where b.reason = '218 cfr_refs' and b.table_name = 'finding_clause' and b.old_value is null
   and b.row_key = fc.finding_id || '|' || fc.citation_key || '|' || fc.citation_paragraph;

-- 218 이 지운 엣지 되살리기
insert into public.finding_clause (finding_id, citation_key, citation_paragraph, confidence, basis, raw_ref)
select r.finding_id, r.citation_key, r.citation_paragraph, r.confidence, r.basis, r.raw_ref
  from public.axis_fix_backup b
  cross join lateral jsonb_populate_record(null::public.finding_clause, b.old_value::jsonb) r
 where b.reason = '218 cfr_refs' and b.table_name = 'finding_clause' and b.new_value is null
on conflict do nothing;

-- 조항칸 되돌리기(지금 값이 218 이 쓴 값일 때만)
update public.findings f
   set cfr_refs = b.old_value::jsonb
  from public.axis_fix_backup b
 where b.reason = '218 cfr_refs' and b.table_name = 'findings' and b.column_name = 'cfr_refs'
   and f.finding_id = b.row_key and f.cfr_refs = b.new_value::jsonb;

delete from public.axis_fix_backup where reason = '218 cfr_refs';

-- 113 본문
create or replace function public.grm_text_citations(p_source text, p_text text)
returns table (citation_key text, citation_paragraph text, confidence numeric, basis text)
language sql
immutable
set search_path = public
as $$
  select distinct on (k, para) k, para, c, b from (
    select '21 CFR ' || m[1] || '.' || m[2] as k, lower(m[3]) as para, 0.95::numeric as c, 'cfr_text'::text as b
      from regexp_matches(coalesce(p_text, ''), '\y21\s*CFR\s*(?:Part\s*)?(\d{1,4})\.(\d{1,4})((?:\([A-Za-z0-9]+\))*)', 'gi') as m
     where p_source in ('FDA 483', 'FDA Warning Letter')
    union all
    select 'EU GMP Annex ' || case when lower(m[1]) = 'i' then '1' else m[1] end, '', 0.9::numeric, 'eu_gmp_annex_text'
      from regexp_matches(coalesce(p_text, ''), '(?<!\()\yannex\s*(1|i|11|16)\y(?!\))', 'gi') as m
     where p_source in ('EU GMP NCR (EudraGMDP)', 'MHRA GMP NCR')
    union all
    select 'Canada GUI-' || m[1], '', 0.9::numeric, 'hc_guidance_text'
      from regexp_matches(coalesce(p_text, ''), '\yGUI-?\s?(\d{4})\y', 'gi') as m
     where p_source = 'Health Canada Inspection'
  ) s(k, para, c, b)
  order by k, para
$$;
revoke all on function public.grm_text_citations(text, text) from public, anon, authenticated;

drop function if exists public.grm_cfr_refs_fix_apply(jsonb);
drop function if exists public.grm_without_advice(text);

commit;
