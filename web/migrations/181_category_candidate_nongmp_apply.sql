-- 181 유형 후보(finding_category_candidate) 정밀화 + 안전한 반영 함수 — 자동 실행 없음(수동 호출 전용).
--
-- 배경: 177 의 후보는 "연결된 21 CFR 조항 -> 유형" 대응표(clause_category_map)만 본다. 그런데 경고서한 본문이
-- 의약품 GMP(21 CFR 210·211)가 아닌 규정을 인용하면(인체조직 기증자 적격성 1271, 의료기기 품질시스템 820, 생물학적제제
-- 표준 600~680) 함께 걸린 211 조항이 지적의 실제 성격을 말해 주지 못한다. 운영 후보 검토에서 이 경우가 오분류로 확인됐다.
--
-- 이 파일이 하는 일(가산·교체만, 행을 쓰지 않는다)
--   1) grm_non_drug_gmp_text(text): 지적 본문이 의약품 GMP 밖 규정을 인용하거나 기증자·조직 관련이면 true.
--        · 21 CFR 1270·1271(인체 세포·조직), 600~680(생물학적제제 표준), 820(의료기기 QS 규정)
--          — 단 820.100(시정·예방조치)은 본문이 211.192 계열과 함께 논하는 경우라 제외 대상에서 뺀다.
--        · 기증자(donor)·HCT/P·이종이식·조직 분산 공정 어휘.
--   2) grm_category_hits(timestamptz) 재정의: 위 본문 판정이 true 인 지적은 후보 계산에서 빠진다(시그니처·반환 불변).
--   3) finding_category_candidate 에 반영 기록 칼럼 3개(가산): applied_at · prior_category_label_ko · reverted_at.
--   4) grm_apply_category_candidates(ids, limit, apply): 후보 -> findings.category_code/category_label_ko 반영.
--      grm_revert_category_candidates(ids, apply): 반영 되돌리기. 둘 다 기본 p_apply=false(드라이런).
--
-- 반영 안전장치(결정적, LLM 없음)
--   · 지금도 유형이 후보표의 current_category_code('other_quality_system') 인 행만. 다른 유형으로 이미 바뀐 행은 건너뛴다.
--   · extraction_method = 'manual'(사람이 정한 행)·review_status = 'rejected' 는 건너뛴다.
--   · 반영 시점에 grm_category_hits 를 다시 계산해 지금도 같은 유형 하나로 특정되는 행만(규칙이 바뀌어 빠진 후보는 반영 안 됨).
--   · 한 번에 p_limit(기본 50, 상한 500)건까지. ids 를 주면 그 id 만.
--   · 이전 유형은 후보표의 current_category_code 와 prior_category_label_ko 에 남는다 -> revert 로 복원.
--   · category_code·category_label_ko 만 바꾼다. taxonomy_version·finding_text 등은 건드리지 않는다.
--   · 자동 실행 없음: cron·워크플로·kg_link_new 어디에도 부르지 않는다. 비서실이 표본 확인 뒤 수동 호출한다.
--   · findings_reclassify_service.py 는 반영된 행(applied_at 있고 reverted_at 없음)의 유형을 재분류로 덮지 않는다.
--
-- 전제: 177 적용. 원복: 반영분은 grm_revert_category_candidates 로 되돌린 뒤
--   alter table public.finding_category_candidate drop column applied_at, drop column prior_category_label_ko, drop column reverted_at;
--   (grm_category_hits 는 177 의 정의로 되돌리려면 177 의 해당 블록을 다시 실행한다.)
-- ★004/009 함정: plpgsql 변수는 v_ 접두. 정규식은 표준 문자열 이스케이프(E'')를 쓰지 않는다.

create or replace function public.grm_non_drug_gmp_text(p_text text)
returns boolean
language sql
immutable
set search_path = public
as $$
  select coalesce(p_text, '') ~* '(\m21\s*c\.?f\.?r\.?|\mpart|§)\s*(part\s*)?(1270|1271|6[0-8][0-9])(\.\d|\s|\)|,|;|$)'
      or coalesce(p_text, '') ~* '(\m21\s*c\.?f\.?r\.?|\mpart|§)\s*(part\s*)?820\.(?!100)\d'
      or coalesce(p_text, '') ~* '(\m21\s*c\.?f\.?r\.?|\mpart|§)\s*(part\s*)?820(\s|\)|,|;|$)'
      or coalesce(p_text, '') ~* '\m(donors?|hct/ps?|xenotransplant\w*|tissue dispersion)\M'
      or coalesce(p_text, '') ~* '\mhuman cells,? tissues'
$$;
revoke all on function public.grm_non_drug_gmp_text(text) from public, anon, authenticated;

-- 177 과 같은 본문에 의약품 GMP 밖 규정 판정만 더했다(시그니처·열 불변).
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
       and not public.grm_non_drug_gmp_text(f.finding_text)
     order by f.finding_id, m.category_code, fc.confidence desc, fc.citation_key
  )
  select h.fid, h.cat, h.ckey, h.para, h.basis,
         (count(*) over (partition by h.fid))::integer
    from h
$$;
revoke all on function public.grm_category_hits(timestamptz) from public, anon, authenticated;

-- 반영 기록(가산). 후보 행이 곧 되돌림 원장이다.
alter table public.finding_category_candidate add column if not exists applied_at timestamptz;
alter table public.finding_category_candidate add column if not exists prior_category_label_ko text;
alter table public.finding_category_candidate add column if not exists reverted_at timestamptz;
create index if not exists idx_finding_category_candidate_applied
  on public.finding_category_candidate (applied_at) where applied_at is not null;

-- 후보 -> 실제 유형. p_apply=false(기본)면 아무것도 쓰지 않고 대상만 센다.
create or replace function public.grm_apply_category_candidates(
  p_finding_ids text[] default null,
  p_limit integer default 50,
  p_apply boolean default false
)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_limit    integer := least(greatest(coalesce(p_limit, 50), 1), 500);
  v_all      text[];
  v_ids      text[];
  v_pending  integer;
  v_picked   integer;
  v_done     integer := 0;
begin
  select coalesce(array_agg(x.finding_id order by x.finding_id), '{}')
    into v_all
    from (
      select c.finding_id
        from public.finding_category_candidate c
        join public.findings f on f.finding_id = c.finding_id
        join public.grm_category_hits('-infinity'::timestamptz) h
          on h.finding_id = c.finding_id and h.n_cat = 1 and h.cat = c.candidate_category_code
       where c.applied_at is null
         and c.reverted_at is null
         and f.category_code = c.current_category_code
         and f.category_code = 'other_quality_system'
         and f.extraction_method <> 'manual'
         and f.review_status <> 'rejected'
         and (p_finding_ids is null or c.finding_id = any (p_finding_ids))
    ) x;

  v_pending := coalesce(array_length(v_all, 1), 0);
  v_ids := v_all[1:v_limit];                       -- 한도만큼만(id 순)
  v_picked := coalesce(array_length(v_ids, 1), 0);

  if p_apply then

    update public.finding_category_candidate c
       set applied_at = now(),
           prior_category_label_ko = f.category_label_ko
      from public.findings f
     where f.finding_id = c.finding_id and c.finding_id = any (v_ids);

    update public.findings f
       set category_code = c.candidate_category_code,
           category_label_ko = t.label_ko
      from public.finding_category_candidate c
      -- 한글 라벨은 grm_findings.FINDING_TAXONOMY 와 같다(시험이 대조). 대응표가 가리키는 15개 유형만 둔다.
      join (values
        ('quality_unit_oversight', '품질부서 관리감독'),
        ('training_personnel', '교육/작업자'),
        ('equipment_facility', '설비/시설'),
        ('computer_system_validation', '컴퓨터화시스템'),
        ('material_supplier_control', '원자재/공급업체 관리'),
        ('process_validation', '공정밸리데이션'),
        ('contamination_control', '오염/교차오염 관리'),
        ('aseptic_sterility_assurance', '무균보증/무균공정'),
        ('labeling_packaging', '표시/포장'),
        ('stability_storage', '안정성/보관'),
        ('qc_lab_controls', '시험실/품질관리'),
        ('documentation_records', '문서화/기록관리'),
        ('deviation_capa', '일탈/CAPA/조사'),
        ('complaint_recall', '불만/회수'),
        ('regulatory_reporting', '규제보고/변경관리')
      ) as t (code, label_ko) on t.code = c.candidate_category_code
     where f.finding_id = c.finding_id
       and c.finding_id = any (v_ids)
       and f.category_code = 'other_quality_system';
    get diagnostics v_done = row_count;
  end if;

  return jsonb_build_object(
    'applied', p_apply,
    'eligible', v_pending,
    'limit', v_limit,
    'selected', v_picked,
    'updated', v_done,
    'sample_ids', to_jsonb(v_ids[1:20])
  );
end;
$$;
revoke all on function public.grm_apply_category_candidates(text[], integer, boolean) from public, anon, authenticated;

-- 되돌리기: 반영됐고(applied_at) 아직 되돌리지 않았으며 지금도 후보 유형 그대로인 행만 이전 유형으로 복원한다.
-- 그 사이 다른 유형으로 바뀐 행(재분류·사람 수정)은 건드리지 않는다. 되돌린 행은 reverted_at 이 찍혀 다시 반영되지 않는다.
create or replace function public.grm_revert_category_candidates(
  p_finding_ids text[] default null,
  p_apply boolean default false
)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_elig  integer;
  v_done  integer := 0;
begin
  select count(*)::integer into v_elig
    from public.finding_category_candidate c
    join public.findings f on f.finding_id = c.finding_id
   where c.applied_at is not null and c.reverted_at is null
     and f.category_code = c.candidate_category_code
     and (p_finding_ids is null or c.finding_id = any (p_finding_ids));

  if p_apply then
    update public.findings f
       set category_code = c.current_category_code,
           category_label_ko = coalesce(c.prior_category_label_ko, f.category_label_ko)
      from public.finding_category_candidate c
     where f.finding_id = c.finding_id
       and c.applied_at is not null and c.reverted_at is null
       and f.category_code = c.candidate_category_code
       and (p_finding_ids is null or c.finding_id = any (p_finding_ids));
    get diagnostics v_done = row_count;

    update public.finding_category_candidate c
       set reverted_at = now()
     where c.applied_at is not null and c.reverted_at is null
       and (p_finding_ids is null or c.finding_id = any (p_finding_ids))
       and exists (select 1 from public.findings f
                    where f.finding_id = c.finding_id and f.category_code = c.current_category_code);
  end if;

  return jsonb_build_object('applied', p_apply, 'eligible', v_elig, 'reverted', v_done);
end;
$$;
revoke all on function public.grm_revert_category_candidates(text[], boolean) from public, anon, authenticated;
