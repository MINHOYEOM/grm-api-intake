-- 지식그래프 I1·I2 — FDA 483 지적을 FDA 공식 표준 관찰문(fda_inspection_citations)과 글자 대조해 조항에 잇는다.
-- 가산만 한다: 함수 9 + 표 2. 기존 함수·RPC·표 불변, 기존 finding_clause 행·findings.category_code 는 건드리지 않는다.
-- 이 파일은 행을 쓰지 않는다(대응표 시드 제외). 적용 후 select grm_link_fda_std_clause_since('-infinity', false); 로
-- 드라이런 결과(연결 예정 수·게이트)를 먼저 보고, 괜찮으면 두 번째 인자를 true 로 1회 백필한다. 이후는 kg_link_new.py 가 매일.
--
-- 전제: 106(grm_parse_citation·finding_clause) · 133(fda_inspection_citations) 적용.
-- 원복: delete from public.finding_clause where basis = 'fda_std_citation';
--       truncate public.finding_category_candidate;  (둘 다 이 단계가 만든 행만 지운다)
--
-- 규칙(결정적, LLM 없음)
--   1) 표준 관찰문 = citations.long_description 을 영숫자만 남긴 소문자 문자열(줄바꿈 하이픈·공백·구두점 차이 흡수).
--      40자 미만(너무 일반적)은 쓰지 않는다. 조항 = act_cfr_number 를 106 의 grm_parse_citation 으로 키로 만든 것
--      ('FDCA 501(a)(2)(A)' 는 'section 501(a)(2)(A)' 로 읽어 21 USC 351 로 간다).
--   2) 483 지적 본문(정규화)에 관찰문이 통째로 들어 있고, 본문에 걸린 모든 관찰문이 가리키는 조항 키가 정확히 하나일 때만 확정.
--      키가 둘 이상이면 연결하지 않고 개수만 센다. 항(paragraph)은 관찰문들이 한 가지로 일치할 때만 채우고 아니면 ''.
--   3) 이미 본문 인용 등으로 다른 조항이 붙은 지적도 덮어쓰지 않고 별도 행으로 더한다(PK 에 키가 있어 공존).
--      본문이 인용한 법 조항(예: 21 USC 374 점검 권한)은 "관찰문 안에서 언급된 조항"이고 표준 관찰문 조항은 "지적의 근거 조항"이라
--      성격이 다르다. 소비자는 basis 로 가른다(basis='fda_std_citation', confidence 0.90).
--   4) 정확도 게이트: 확정 후보 중 같은 실사(FEI+종료일)의 FDA 공식 인용이 있는 것의 조항 일치율이 p_min_rate(기본 0.98)
--      미만이면 적재하지 않는다. 그날 표본이 p_min_sample 미만이면 전체 이력으로 판정한다.
-- ★004/009 함정: plpgsql 은 변수에 v_ 접두를 쓴다. 정규식은 표준 문자열 이스케이프를 쓰지 않는다.

create or replace function public.grm_std_phrase_norm(p_text text)
returns text
language sql
immutable
set search_path = public
as $$ select regexp_replace(lower(coalesce(p_text, '')), '[^a-z0-9]', '', 'g') $$;
revoke all on function public.grm_std_phrase_norm(text) from public, anon, authenticated;

-- 공식 인용 번호 → 106 의 조항 키(FDCA 표기만 section 으로 바꿔 같은 파서를 쓴다).
create or replace function public.grm_fda_act_key(p_act text)
returns table (citation_key text, citation_paragraph text)
language sql
immutable
set search_path = public
as $$
  select p.citation_key, p.citation_paragraph
    from public.grm_parse_citation(regexp_replace(coalesce(p_act, ''), '^\s*FDCA\s+', 'section ', 'i')) p
$$;
revoke all on function public.grm_fda_act_key(text) from public, anon, authenticated;

-- 표준 관찰문 사전: (정규화 문장, 조항 키, 항, 공식 번호) 한 줄씩.
create or replace function public.grm_fda_std_phrase(p_min_len integer default 40)
returns table (pn text, citation_key text, citation_paragraph text, act text)
language sql
stable
set search_path = public
as $$
  select distinct public.grm_std_phrase_norm(c.long_description), k.citation_key, k.citation_paragraph, c.act_cfr_number
    from public.fda_inspection_citations c
    cross join lateral public.grm_fda_act_key(c.act_cfr_number) k
   where length(public.grm_std_phrase_norm(c.long_description)) >= greatest(coalesce(p_min_len, 40), 1)
$$;
revoke all on function public.grm_fda_std_phrase(integer) from public, anon, authenticated;

-- 483 지적별 후보: n_keys=1 이 확정, 2 이상이 여러 후보.
create or replace function public.grm_fda_std_candidates(p_since timestamptz)
returns table (finding_id text, fei text, inspection_date text, n_keys integer,
               citation_key text, citation_paragraph text, raw_ref text)
language sql
stable
set search_path = public
as $$
  with dict as materialized (select * from public.grm_fda_std_phrase()),
  fx as materialized (
    select f.finding_id as fid, f.fei as fei, f.inspection_date as idate,
           public.grm_std_phrase_norm(f.finding_text) as tn
      from public.findings f
     where f.source = 'FDA 483' and f.ingested_at >= p_since
  ),
  m as materialized (
    select fx.fid, fx.fei, fx.idate, d.citation_key as k, d.citation_paragraph as para, d.act
      from fx join dict d on position(d.pn in fx.tn) > 0
  )
  select m.fid, min(m.fei), min(m.idate), count(distinct m.k)::integer, min(m.k),
         case when count(distinct m.para) = 1 then min(m.para) else '' end, min(m.act)
    from m group by m.fid
$$;
revoke all on function public.grm_fda_std_candidates(timestamptz) from public, anon, authenticated;

-- 정확도 게이트 재료: 확정 후보 중 같은 실사(FEI+종료일)의 공식 인용이 있는 것 / 그중 조항이 같은 것.
create or replace function public.grm_fda_std_gate(p_since timestamptz)
returns table (sample integer, agree integer)
language sql
stable
set search_path = public
as $$
  with c as (
    select * from public.grm_fda_std_candidates(p_since) x
     where x.n_keys = 1 and x.fei is not null and x.inspection_date is not null
  ),
  off as (
    select z.fei_number as fei, z.inspection_end_date::text as ed, array_agg(distinct k.citation_key) as ks
      from public.fda_inspection_citations z
      cross join lateral public.grm_fda_act_key(z.act_cfr_number) k
     where z.inspection_end_date is not null
     group by 1, 2
  )
  select count(*)::integer, (count(*) filter (where c.citation_key = any (off.ks)))::integer
    from c join off on off.fei = c.fei and off.ed = c.inspection_date
$$;
revoke all on function public.grm_fda_std_gate(timestamptz) from public, anon, authenticated;

-- 일일·백필 진입점. p_apply=false 면 아무것도 쓰지 않고 결과만 낸다(드라이런).
create or replace function public.grm_link_fda_std_clause_since(
  p_since timestamptz,
  p_apply boolean default true,
  p_min_rate numeric default 0.98,
  p_min_sample integer default 20
)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_unique   integer;
  v_multi    integer;
  v_new      integer;
  v_coexist  integer;
  v_gs       integer;
  v_ga       integer;
  v_mode     text := 'window';
  v_ok       boolean;
  v_ins      integer := 0;
begin
  select count(*) filter (where n_keys = 1), count(*) filter (where n_keys > 1)
    into v_unique, v_multi
    from public.grm_fda_std_candidates(p_since);

  select g.sample, g.agree into v_gs, v_ga from public.grm_fda_std_gate(p_since) g;
  if coalesce(v_gs, 0) < p_min_sample then
    v_mode := 'history';
    select g.sample, g.agree into v_gs, v_ga from public.grm_fda_std_gate('-infinity'::timestamptz) g;
  end if;
  v_gs := coalesce(v_gs, 0);
  v_ga := coalesce(v_ga, 0);
  -- 적재할 게 없으면 통과. 있는데 표본이 하나도 없으면(비교 불가) 닫는다.
  v_ok := (v_unique = 0) or (v_gs > 0 and v_ga::numeric / v_gs >= p_min_rate);

  select count(*) filter (where not exists (select 1 from public.finding_clause fc
                                             where fc.finding_id = c.finding_id and fc.citation_key = c.citation_key
                                               and fc.citation_paragraph = c.citation_paragraph)),
         count(*) filter (where exists (select 1 from public.finding_clause fc
                                         where fc.finding_id = c.finding_id and fc.citation_key <> c.citation_key))
    into v_new, v_coexist
    from public.grm_fda_std_candidates(p_since) c
   where c.n_keys = 1;

  if p_apply and v_ok then
    insert into public.finding_clause (finding_id, citation_key, citation_paragraph, confidence, basis, raw_ref)
    select c.finding_id, c.citation_key, c.citation_paragraph, 0.90, 'fda_std_citation', c.raw_ref
      from public.grm_fda_std_candidates(p_since) c
     where c.n_keys = 1
    on conflict do nothing;
    get diagnostics v_ins = row_count;
  end if;

  return jsonb_build_object(
    'since', p_since,
    'applied', (p_apply and v_ok),
    'unique_findings', v_unique,
    'multi_candidate_findings', v_multi,
    'would_insert', v_new,
    'coexisting_other_clause', v_coexist,
    'inserted', v_ins,
    'gate', jsonb_build_object('mode', v_mode, 'sample', v_gs, 'agree', v_ga,
                               'rate', case when v_gs > 0 then round(v_ga::numeric / v_gs, 4) end,
                               'min_rate', p_min_rate, 'passed', v_ok)
  );
end;
$$;
revoke all on function public.grm_link_fda_std_clause_since(timestamptz, boolean, numeric, integer) from public, anon, authenticated;

-- 건강 점검: 창 안 483 지적 중 확정 후보(expected) 가 실제로 연결(linked)됐는지 + 전체 연결 비율.
create or replace function public.kg_link_health_483_std(p_days integer default 7, p_grace_hours integer default 36)
returns jsonb
language sql
stable
security invoker
set search_path = public
as $$
  with w as (
    select f.finding_id, f.ingested_at
      from public.findings f
     where f.source = 'FDA 483'
       and f.ingested_at >= now() - make_interval(days => greatest(coalesce(p_days, 7), 1))
       and f.ingested_at <  now() - make_interval(hours => greatest(coalesce(p_grace_hours, 36), 0))
  ),
  c as (
    select x.finding_id from public.grm_fda_std_candidates(now() - make_interval(days => greatest(coalesce(p_days, 7), 1))) x
     where x.n_keys = 1
  )
  select jsonb_build_object(
    'window_days', greatest(coalesce(p_days, 7), 1),
    'findings', (select count(*) from w),
    'expected', (select count(*) from w where w.finding_id in (select finding_id from c)),
    'linked',   (select count(*) from w where w.finding_id in (select finding_id from c)
                    and exists (select 1 from public.finding_clause fc
                                 where fc.finding_id = w.finding_id and fc.basis = 'fda_std_citation')),
    'any_std',  (select count(*) from w where exists (select 1 from public.finding_clause fc
                                 where fc.finding_id = w.finding_id and fc.basis = 'fda_std_citation'))
  );
$$;
revoke all on function public.kg_link_health_483_std(integer, integer) from public, anon, authenticated;

-- ---------------------------------------------------------------------------------------------------------------
-- I2. 조항 → 지적 유형 대응표. category_code 는 바꾸지 않는다. '기타 품질시스템' 중 조항이 있는 것의 유형 "후보"만 별도 표에 둔다.
-- citation_paragraph 가 ''(빈 문자열)이면 항 무관, 값이 있으면 그 항(소문자, 예 '(b)')으로 시작하는 지적에만 적용(항 지정이 우선).
create table if not exists public.clause_category_map (
  citation_key       text not null,
  citation_paragraph text not null default '',
  category_code      text not null,
  note               text not null default '',
  primary key (citation_key, citation_paragraph)
);
alter table public.clause_category_map enable row level security;
revoke all on table public.clause_category_map from public, anon, authenticated;

insert into public.clause_category_map (citation_key, citation_paragraph, category_code, note) values
  ('21 CFR 211.22',  '', 'quality_unit_oversight', '품질부서 책임·권한'),
  ('21 CFR 211.25',  '', 'training_personnel', '인력 자격·교육'),
  ('21 CFR 211.28',  '', 'training_personnel', '보호복·위생'),
  ('21 CFR 211.34',  '', 'training_personnel', '컨설턴트'),
  ('21 CFR 211.42',  '', 'equipment_facility', '시설 설계·구조'),
  ('21 CFR 211.44',  '', 'equipment_facility', '조명'),
  ('21 CFR 211.46',  '', 'equipment_facility', '환기·공조'),
  ('21 CFR 211.48',  '', 'equipment_facility', '배관'),
  ('21 CFR 211.50',  '', 'equipment_facility', '위생 시설'),
  ('21 CFR 211.52',  '', 'equipment_facility', '세척 시설'),
  ('21 CFR 211.56',  '', 'equipment_facility', '위생 관리'),
  ('21 CFR 211.58',  '', 'equipment_facility', '시설 유지보수'),
  ('21 CFR 211.63',  '', 'equipment_facility', '설비 설계'),
  ('21 CFR 211.65',  '', 'equipment_facility', '설비 구조'),
  ('21 CFR 211.67',  '', 'equipment_facility', '설비 세척·유지보수'),
  ('21 CFR 211.68',  '', 'computer_system_validation', '자동·전자 설비'),
  ('21 CFR 211.72',  '', 'equipment_facility', '필터'),
  ('21 CFR 211.80',  '', 'material_supplier_control', '구성 성분·용기 일반'),
  ('21 CFR 211.82',  '', 'material_supplier_control', '입고 관리'),
  ('21 CFR 211.84',  '', 'material_supplier_control', '성분 시험·승인'),
  ('21 CFR 211.86',  '', 'material_supplier_control', '사용 순서'),
  ('21 CFR 211.87',  '', 'material_supplier_control', '재평가'),
  ('21 CFR 211.89',  '', 'material_supplier_control', '불합격 성분'),
  ('21 CFR 211.94',  '', 'material_supplier_control', '용기·마개'),
  ('21 CFR 211.100', '', 'process_validation', '생산·공정 관리 절차'),
  ('21 CFR 211.101', '', 'process_validation', '배치 충전'),
  ('21 CFR 211.103', '', 'process_validation', '수율 계산'),
  ('21 CFR 211.105', '', 'equipment_facility', '설비 표시'),
  ('21 CFR 211.110', '', 'process_validation', '공정 중 관리·표본'),
  ('21 CFR 211.111', '', 'process_validation', '생산 시간 한도'),
  ('21 CFR 211.113', '(a)', 'contamination_control', '미생물 오염 방지'),
  ('21 CFR 211.113', '(b)', 'aseptic_sterility_assurance', '무균 공정 밸리데이션'),
  ('21 CFR 211.115', '', 'process_validation', '재가공'),
  ('21 CFR 211.122', '', 'labeling_packaging', '표시·포장 자재'),
  ('21 CFR 211.125', '', 'labeling_packaging', '표시 불출'),
  ('21 CFR 211.130', '', 'labeling_packaging', '포장·표시 작업'),
  ('21 CFR 211.132', '', 'labeling_packaging', '변조 방지 포장'),
  ('21 CFR 211.134', '', 'labeling_packaging', '포장 검사'),
  ('21 CFR 211.137', '', 'labeling_packaging', '사용기한'),
  ('21 CFR 211.142', '', 'stability_storage', '보관'),
  ('21 CFR 211.150', '', 'stability_storage', '유통'),
  ('21 CFR 211.160', '', 'qc_lab_controls', '시험실 관리 일반'),
  ('21 CFR 211.165', '', 'qc_lab_controls', '시험·출하 판정'),
  ('21 CFR 211.166', '', 'stability_storage', '안정성 시험'),
  ('21 CFR 211.167', '', 'qc_lab_controls', '특수 시험'),
  ('21 CFR 211.170', '', 'qc_lab_controls', '보관 검체'),
  ('21 CFR 211.173', '', 'qc_lab_controls', '시험동물'),
  ('21 CFR 211.176', '', 'qc_lab_controls', '페니실린 시험'),
  ('21 CFR 211.180', '', 'documentation_records', '기록 일반'),
  ('21 CFR 211.182', '', 'documentation_records', '설비 청소·사용 일지'),
  ('21 CFR 211.184', '', 'documentation_records', '성분 기록'),
  ('21 CFR 211.186', '', 'documentation_records', '마스터 생산 기록'),
  ('21 CFR 211.188', '', 'documentation_records', '배치 생산 기록'),
  ('21 CFR 211.192', '', 'deviation_capa', '생산 기록 검토·조사'),
  ('21 CFR 211.194', '', 'qc_lab_controls', '시험실 기록'),
  ('21 CFR 211.196', '', 'documentation_records', '유통 기록'),
  ('21 CFR 211.198', '', 'complaint_recall', '불만 처리'),
  ('21 CFR 211.204', '', 'material_supplier_control', '반품 제품'),
  ('21 CFR 314.80',  '', 'complaint_recall', '이상사례 보고'),
  ('21 CFR 314.81',  '', 'regulatory_reporting', '허가 후 보고')
on conflict do nothing;

-- 후보 저장소: 현재 유형은 그대로 두고 대응표가 가리키는 유형을 옆에 둔다. 표본 검증 후 다음 단계에서 반영 여부를 정한다.
create table if not exists public.finding_category_candidate (
  finding_id              text primary key references public.findings (finding_id) on delete cascade,
  current_category_code   text not null,
  candidate_category_code text not null,
  citation_key            text not null,
  citation_paragraph      text not null default '',
  clause_basis            text not null,
  created_at              timestamptz not null default now()
);
create index if not exists idx_finding_category_candidate_cand on public.finding_category_candidate (candidate_category_code);
alter table public.finding_category_candidate enable row level security;
revoke all on table public.finding_category_candidate from public, anon, authenticated;

-- '기타 품질시스템' 이면서 신뢰도 0.8 이상 조항이 대응표에 걸리는 지적별 (유형, 조항) 한 줄.
create or replace function public.grm_category_hits(p_since timestamptz)
returns table (finding_id text, cat text, ckey text, para text, basis text, n_cat integer)
language sql
stable
set search_path = public
as $$
  with h as (
    select distinct on (f.finding_id, m.category_code)
           f.finding_id as fid, m.category_code as cat, fc.citation_key as ckey,
           fc.citation_paragraph as para, fc.basis as basis
      from public.findings f
      join public.finding_clause fc on fc.finding_id = f.finding_id and fc.confidence >= 0.8
      join public.clause_category_map m on m.citation_key = fc.citation_key
           and (m.citation_paragraph = '' or fc.citation_paragraph like m.citation_paragraph || '%')
     where f.category_code = 'other_quality_system' and f.ingested_at >= p_since
     order by f.finding_id, m.category_code, fc.confidence desc, fc.citation_key
  )
  select h.fid, h.cat, h.ckey, h.para, h.basis,
         (count(*) over (partition by h.fid))::integer
    from h
$$;
revoke all on function public.grm_category_hits(timestamptz) from public, anon, authenticated;

-- 걸린 유형이 하나뿐인 지적만 후보로 둔다(서로 다른 유형이면 건너뛰고 개수만 센다). p_apply=false 면 쓰지 않는다.
create or replace function public.grm_refresh_category_candidates_since(p_since timestamptz, p_apply boolean default true)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_one    integer;
  v_multi  integer;
  v_ins    integer := 0;
begin
  select count(*) filter (where n_cat = 1), count(distinct finding_id) filter (where n_cat > 1)
    into v_one, v_multi
    from public.grm_category_hits(p_since);
  if p_apply then
    insert into public.finding_category_candidate
      (finding_id, current_category_code, candidate_category_code, citation_key, citation_paragraph, clause_basis)
    select h.finding_id, 'other_quality_system', h.cat, h.ckey, h.para, h.basis
      from public.grm_category_hits(p_since) h
     where h.n_cat = 1
    on conflict (finding_id) do nothing;
    get diagnostics v_ins = row_count;
  end if;
  return jsonb_build_object('candidates', v_one, 'conflicting_types', v_multi, 'inserted', v_ins, 'applied', p_apply);
end;
$$;
revoke all on function public.grm_refresh_category_candidates_since(timestamptz, boolean) from public, anon, authenticated;
