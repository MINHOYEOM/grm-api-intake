-- 218 지적 조항칸(cfr_refs) 정정 — 추출 규칙 수리(findings_extractors, PR #2750)를 이미 적재된 지적에 옮긴다
--     (2026-12-27 · ★미적용, 대표 승인 뒤)
--
-- 왜: 경고서한 지적의 조항칸이 틀린 꼴이 1,103건이다(편지 전수 대조).
--   · 컨설턴트 고용 권고 문장의 21 CFR 211.34 가 위반 조항으로 들어감
--   · "21 CFR 211.84(d)(1) and 211.84(d)(2)" 의 뒤 항목 누락, "211.100 (a)" 띄어 쓴 괄호 절단
--   · 503A·503B·353a·360eee-1 의 뒤 글자 절단, 절차서·의정서의 절 번호가 법 조항으로 들어감
--
-- 이 파일이 하는 일(행은 쓰지 않는다 — 함수만 만든다):
--  (A) grm_without_advice: 본문에서 컨설턴트 권고 문장을 뺀다. 문장 경계는 ". " 와 줄바꿈(파이썬 kg_clause_text 와 같다).
--  (B) grm_text_citations(113): 21 CFR 직접 인용을 (A) 를 거친 본문에서만 읽는다 → 매일 연결이 새 편지의
--      권고 문장 211.34 를 다시 잇지 않는다. 다른 분기(EU Annex·캐나다 GUI)와 반환 모양은 그대로.
--  (D) grm_parse_citation(106): FD&C→U.S.C. 대응표에 503A→353a·505G→355g·506E→356e 를 더한다.
--  (C) grm_cfr_refs_fix_apply(p_plan): 계획(cfr_refs_fix_plan.py 가 만든 [{finding_id, old, new}])을 적용한다.
--      · 지금 cfr_refs 가 계획의 old 와 글자 그대로 같은 행만 바꾼다(그 사이 바뀐 행은 건너뛴다).
--      · finding_id·본문·다른 열은 건드리지 않는다.
--      · finding_clause: 빠진 조항에서만 나온 엣지는 지우고, 새 조항의 엣지는 더한다(106 과 같은 해석기).
--      · 바꾼 값·지운 엣지·더한 엣지를 모두 axis_fix_backup(reason '218 cfr_refs')에 남긴다.
--
-- 적용 순서: 이 파일 → python -X utf8 cfr_refs_fix_plan.py --output plan.json --sql-output apply.sql(읽기 전용)
--           → apply.sql 실행(300건씩 grm_cfr_refs_fix_apply 호출).
-- 되돌리기: web/migrations/rollback/218_finding_cfr_refs_fix_down.sql

-- (A) 권고 문장을 뺀 본문
create or replace function public.grm_without_advice(p_text text)
returns text
language sql
immutable
set search_path = public
as $$
  select coalesce(string_agg(s, ' . ' order by n), '')
    from regexp_split_to_table(coalesce(p_text, ''), '\. |\n') with ordinality as t(s, n)
   where s !~* '\yconsultant.*\y(recommend\w*|engag\w*|retain\w*|hire|set\s+forth\s+in)\y|\y(recommend\w*|engag\w*|retain\w*|hire|set\s+forth\s+in)\y.*\yconsultant';
$$;
revoke all on function public.grm_without_advice(text) from public, anon, authenticated;

-- (B) 113 본문 그대로, 21 CFR 분기의 입력만 (A) 를 거친다
create or replace function public.grm_text_citations(p_source text, p_text text)
returns table (citation_key text, citation_paragraph text, confidence numeric, basis text)
language sql
immutable
set search_path = public
as $$
  select distinct on (k, para) k, para, c, b from (
    select '21 CFR ' || m[1] || '.' || m[2] as k, lower(m[3]) as para, 0.95::numeric as c, 'cfr_text'::text as b
      from regexp_matches(public.grm_without_advice(p_text), '\y21\s*CFR\s*(?:Part\s*)?(\d{1,4})\.(\d{1,4})((?:\([A-Za-z0-9]+\))*)', 'gi') as m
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

-- (D) 106 해석기 그대로, FD&C→U.S.C. 대응표에 503A·505G·506E 를 더한다(뒤 글자를 살린 조항칸이 틀린 353·355·356 에서
--     빠지기만 하지 않고 제 조항으로 이어지게). 21 USC 키는 조항 페이지가 없는 연결 키라 따로 만들 행이 없다.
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
      ('704','374'),('801','381'),
      ('503a','353a'),('505g','355g'),('506e','356e')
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

-- (C) 계획 적용
create or replace function public.grm_cfr_refs_fix_apply(p_plan jsonb)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_reason constant text := '218 cfr_refs';
  v_plan integer;
  v_rows integer;
  v_del integer;
  v_ins integer;
begin
  drop table if exists pg_temp._cfr_fix;
  create temp table _cfr_fix on commit drop as
    select p.finding_id, p.old_refs, p.new_refs
      from (select e ->> 'finding_id' as finding_id, e -> 'old' as old_refs, e -> 'new' as new_refs
              from jsonb_array_elements(p_plan) e) p
      join public.findings f on f.finding_id = p.finding_id
     where f.source in ('FDA Warning Letter', 'FDA 483')
       and f.cfr_refs = p.old_refs
       and jsonb_typeof(p.new_refs) = 'array'
       and p.old_refs is distinct from p.new_refs;
  select jsonb_array_length(p_plan) into v_plan;
  select count(*) into v_rows from _cfr_fix;

  -- 빠진 조항에서만 나온 엣지(같은 키·항을 새 조항이 내면 남긴다). 본문 직접 인용(…_text)은 113 경로라 두지 않는다 —
  -- 권고 문장에서 읽은 것은 (B) 이후 다시 생기지 않는다.
  with gone as (
    select fc.*
      from public.finding_clause fc
      join _cfr_fix x on x.finding_id = fc.finding_id
     where fc.raw_ref in (select r from jsonb_array_elements_text(x.old_refs) r
                           where not (x.new_refs ? r))
       and fc.basis not like '%\_text'
       and not exists (select 1
                         from jsonb_array_elements_text(x.new_refs) n
                         cross join lateral public.grm_parse_citation(n) p
                        where p.citation_key = fc.citation_key and p.citation_paragraph = fc.citation_paragraph)
  ), bk as (
    insert into public.axis_fix_backup (table_name, row_key, column_name, old_value, new_value, reason)
    select 'finding_clause', g.finding_id || '|' || g.citation_key || '|' || g.citation_paragraph, 'edge',
           to_jsonb(g)::text, null, v_reason
      from gone g
    returning row_key
  )
  delete from public.finding_clause fc
   using bk
   where bk.row_key = fc.finding_id || '|' || fc.citation_key || '|' || fc.citation_paragraph;
  get diagnostics v_del = row_count;

  with ins as (
    insert into public.finding_clause (finding_id, citation_key, citation_paragraph, confidence, basis, raw_ref)
    select distinct on (s.finding_id, s.citation_key, s.citation_paragraph)
           s.finding_id, s.citation_key, s.citation_paragraph, s.confidence, s.basis, s.raw
      from (select x.finding_id, n as raw, p.citation_key, p.citation_paragraph, p.confidence, p.basis
              from _cfr_fix x
              cross join lateral jsonb_array_elements_text(x.new_refs) n
              cross join lateral public.grm_parse_citation(n) p) s
     order by s.finding_id, s.citation_key, s.citation_paragraph, s.confidence desc, s.raw
    on conflict do nothing
    returning *
  )
  insert into public.axis_fix_backup (table_name, row_key, column_name, old_value, new_value, reason)
  select 'finding_clause', i.finding_id || '|' || i.citation_key || '|' || i.citation_paragraph, 'edge',
         null, to_jsonb(i)::text, v_reason
    from ins i;
  get diagnostics v_ins = row_count;

  insert into public.axis_fix_backup (table_name, row_key, column_name, old_value, new_value, reason)
  select 'findings', x.finding_id, 'cfr_refs', x.old_refs::text, x.new_refs::text, v_reason
    from _cfr_fix x;

  update public.findings f
     set cfr_refs = x.new_refs
    from _cfr_fix x
   where f.finding_id = x.finding_id
     and f.cfr_refs = x.old_refs;

  return jsonb_build_object('plan', v_plan, 'updated', v_rows, 'skipped', v_plan - v_rows,
                            'edges_deleted', v_del, 'edges_inserted', v_ins,
                            'skipped_ids', (select coalesce(jsonb_agg(e ->> 'finding_id' order by e ->> 'finding_id'), '[]'::jsonb)
                                              from jsonb_array_elements(p_plan) e
                                             where not exists (select 1 from _cfr_fix x where x.finding_id = e ->> 'finding_id')));
end;
$$;
revoke all on function public.grm_cfr_refs_fix_apply(jsonb) from public, anon, authenticated;
-- 적용은 워크플로(grm-cfr-refs-fix.yml)가 service-role 로 PostgREST RPC 를 부른다.
grant execute on function public.grm_cfr_refs_fix_apply(jsonb) to service_role;
