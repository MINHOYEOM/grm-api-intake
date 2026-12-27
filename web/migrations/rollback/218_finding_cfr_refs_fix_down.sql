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

-- 106 해석기(대응표 원래대로)
create or replace function public.grm_parse_citation(p_raw text)
returns table (citation_key text, citation_paragraph text, confidence numeric, basis text)
language sql
immutable
set search_path = public
as $$
  -- 21 CFR 절(Part.Section)
  select '21 CFR ' || m[1] || '.' || m[2], lower(coalesce(m[3], '')), 1.0::numeric, 'cfr'
    from (select regexp_match(p_raw, '^\s*21\s*CFR\s*(?:Part\s*)?(\d{1,4})\.(\d{1,4})((?:\([A-Za-z0-9]+\))*)\s*$', 'i') as m) t
   where m is not null
  union all
  -- 21 CFR Part 단독
  select '21 CFR ' || m[1], '', 0.9::numeric, 'cfr_part'
    from (select regexp_match(p_raw, '^\s*21\s*CFR\s*(?:Part\s*)?(\d{1,4})\s*$', 'i') as m) t
   where m is not null
  union all
  -- 21 U.S.C.
  select '21 USC ' || lower(m[1]), lower(coalesce(m[2], '')), 1.0::numeric, 'usc'
    from (select regexp_match(p_raw, '^\s*21\s*U\.?\s*S\.?\s*C\.?\s*(?:§+|section)?\s*(\d{3}[A-Za-z]?(?:-\d+)?)((?:\([A-Za-z0-9]+\))*)\s*$', 'i') as m) t
   where m is not null
  union all
  -- FD&C Act section N -> U.S.C. (대응표에 있는 것만)
  select '21 USC ' || map.usc, lower(coalesce(m[2], '')), 0.9::numeric, 'fdca_section'
    from (select regexp_match(p_raw, '^\s*section\s+(\d{3}[A-Za-z]?(?:-\d+)?)((?:\([A-Za-z0-9]+\))*)\s*$', 'i') as m) t
    join (values
      ('201','321'),('301','331'),('303','333'),('402','342'),('403','343'),('409','348'),
      ('501','351'),('502','352'),('503','353'),('503b','353b'),('505','355'),('505-1','355-1'),
      ('506','356'),('510','360'),('512','360b'),('515','360e'),('519','360i'),('520','360j'),
      ('704','374'),('801','381')
    ) as map(fdca, usc) on map.fdca = lower(t.m[1])
   where m is not null
  union all
  -- 식약처 별표: 규칙명 + 표 + 호(여러 개면 호마다 한 행) + 목
  select coalesce(nullif(btrim(l.law), ''), '[규칙 미상]') || ' 별표' || l.tbl || ' 제' || i.item || '호',
         coalesce((regexp_match(l.rest, '([가-하])목'))[1] || '목', ''),
         case when nullif(btrim(l.law), '') is null then 0.7 else 0.95 end::numeric,
         'mfds_byeolpyo'
    from (select (regexp_match(p_raw, '^\s*(.*?)\s*\[별표\s*(\d+(?:의\d+)?)\]\s*(.*)$'))[1] as law,
                 (regexp_match(p_raw, '^\s*(.*?)\s*\[별표\s*(\d+(?:의\d+)?)\]\s*(.*)$'))[2] as tbl,
                 (regexp_match(p_raw, '^\s*(.*?)\s*\[별표\s*(\d+(?:의\d+)?)\]\s*(.*)$'))[3] as rest) l
    cross join lateral (
      select (mm)[1] as item from regexp_matches(l.rest, '제\s*(\d+(?:[.의]\d+)*)\s*호', 'g') as mm
      union all
      select (mm)[1] from regexp_matches(l.rest, '^(\d+(?:\.\d+)*)\s*$') as mm
    ) i
   where l.tbl is not null and l.law !~ '[*0]{4,}'
  union all
  -- 식약처 별표: 항목 없이 표만 (행정처분의 / Ⅰ·Ⅱ 같은 잘린 표기)
  select coalesce(nullif(btrim(l.law), ''), '[규칙 미상]') || ' 별표' || l.tbl, '', 0.5::numeric, 'mfds_table'
    from (select (regexp_match(p_raw, '^\s*(.*?)\s*\[별표\s*(\d+(?:의\d+)?)\]\s*(.*)$'))[1] as law,
                 (regexp_match(p_raw, '^\s*(.*?)\s*\[별표\s*(\d+(?:의\d+)?)\]\s*(.*)$'))[2] as tbl,
                 (regexp_match(p_raw, '^\s*(.*?)\s*\[별표\s*(\d+(?:의\d+)?)\]\s*(.*)$'))[3] as rest) l
   where l.tbl is not null and l.law !~ '[*0]{4,}'
     and l.rest !~ '제\s*\d' and l.rest !~ '^\d+(?:\.\d+)*\s*$'
$$;

revoke all on function public.grm_parse_citation(text) from public, anon, authenticated;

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
