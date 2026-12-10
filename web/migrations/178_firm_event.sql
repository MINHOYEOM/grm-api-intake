-- 업체 사건 표 firm_event (DIKW 설계도 I4·I5, 첫 2주 2번) — 같은 업체의 사건을 한 줄씩.
--
-- 담는 사건(종류 event_kind):
--   fda_483 · fda_inspection(실사 판정 NAI/VAI/OAI) · fda_warning_letter · fda_import_alert
--   mfds_gmp_inspection · mfds_admin_action · mfds_recall · mfds_gmp_cert(적합판정)
--
-- 왜 필요한가: 재료는 다 있는데 업체 키가 표마다 달라 못 만났다(수입경보 firm_key 는 "경보|국가|이름" 형식).
-- 이 표는 "업체 한 곳(entity_key)에 무슨 일이 어떤 순서로 있었나"를 한 표로 모은다.
--
-- 매칭 원칙(오매칭이 타임라인을 오염시키는 것이 가장 큰 위험):
--   1) 사건 원본에 FEI 가 있으면 그 FEI 가 업체다(match_basis='fei').
--   2) FEI 가 없는 사건은 이름 키(grm_firm_event_key)로, FEI 를 가진 다른 사건과 맞춘다.
--        name_country_city : 이름 키 + 국가 + 도시가 같은 FEI 가 정확히 1개 (도시가 있는 수입경보)
--        name_country      : 이름 키 + 국가가 같은 FEI 가 정확히 1개      (사건에 국가가 있을 때만)
--        name_only         : 이름 키가 같은 FEI 가 정확히 1개              (사건에 국가가 없을 때만)
--      후보가 둘 이상이면 'ambiguous', 없으면 'unmatched' — FEI 를 붙이지 않는다.
--   3) 정확도 게이트(grm_firm_event_name_gate): FEI 가 있는 사건 하나를 빼고(leave-one-out) 이름 매칭으로 FEI 를
--      예측해 실제와 같은 비율을 센다. 기준(기본 0.98, 표본 100건) 미달이거나 표본 부족이면 그 방식의 이름 매칭분은
--      FEI 를 붙이지 않는다(사건 행은 적재하되 entity 는 이름+국가 그대로, match_basis 는 unmatched/ambiguous).
--   4) 483 ↔ 실사 판정은 FEI 와 실사 종료일이 둘 다 같을 때만 related_event_id·verdict 를 채운다.
--
-- 한계(화면에 쓸 때 같이 적을 것): 판정 수집은 FY2020 이후, 483 은 공개분만, 수입경보·식약처는 FEI 가 없어
-- 이름 매칭에 기댄다. 함께 있었다는 것이지 원인이라는 뜻이 아니다.
--
-- 다음 단계(clause_outcome)가 쓰는 열: source_ref(= findings.raw_signal_id, 483·경고서한·식약처 문서),
-- verdict, related_event_id, entity_key, center_group, firm_event_483_wl_pairs() 의 소요일.
--
-- 이 파일은 가산 전용이다: 기존 표·함수·document_type 값을 바꾸지 않는다. 운영 적용은 대표 승인 뒤.
-- 데이터 층만 — 공개 화면에 노출하지 않는다(anon/authenticated 접근 없음).
-- ★ plpgsql 변수명이 열 이름과 겹치지 않게 v_ 접두를 쓴다(004/009 함정).

-- (A) 이름 키 -------------------------------------------------------------------------------
-- 102 의 grm_normalize_firm_name_v2 규칙(괄호·법인접미사·and→&·the·incorporated 등 제거)을 그대로 따르되,
-- v2 함수가 운영 DB 에 없을 수 있어 함수 호출 없이 이 파일 안에 풀어 쓴다(순서 동일). 한글 이름은 한국 법인 표기
-- ((주)·㈜·주식회사·유한회사)와 공백을 지운다. 마지막으로 firm_alias(105·115·118·159) 정본으로 접는다.
-- 기존 findings.firm_key 는 바꾸지 않는다.
create or replace function public.grm_firm_event_key(p_name text)
returns text
language sql
stable
set search_path = public
as $$
  select coalesce((select a.canonical_key from public.firm_alias a where a.alias_key = z.v), z.v)
    from (
      select nullif(
        case when t0.s ~ '[가-힣]' then
               regexp_replace(regexp_replace(t0.s, '\(\s*[주유사]\s*\)|㈜|주식회사|유한회사', '', 'g'), '[\s.,]+', '', 'g')
             else t6.s end, '') as v
        from (select coalesce(p_name, '') as s) t0,
        lateral (select lower(replace(replace(replace(t0.s, '&amp;', '&'), '&#039;', ''''), '&#39;', '''')) as s) t1,
        lateral (select regexp_replace(regexp_replace(t1.s, '\([^)]*\)', ' ', 'g'), '[.,]', '', 'g') as s) t2,
        lateral (select regexp_replace(t2.s,
                   '\y(inc|llc|ltd|co|corp|corporation|company|limited|lp|llp|pvt|private|gmbh|sa|srl|dba)\y', '', 'g') as s) t3,
        lateral (select regexp_replace(regexp_replace(regexp_replace(t3.s, '\s+and\s+', ' & ', 'g'),
                   '\s*&\s*', ' & ', 'g'), '\s+', ' ', 'g') as s) t4,
        lateral (select regexp_replace(regexp_replace(t4.s, '^\s+|[\s&-]+$', '', 'g'), '^the\s+', '') as s) t5,
        lateral (select regexp_replace(regexp_replace(regexp_replace(t5.s,
                   '\s+(incorporated|plc|ag|bv|nv|spa|sas|sarl|kg|bhd)$', ''), '\s+(sdn|pte|pty)$', ''),
                   '[\s&-]+$', '') as s) t6
    ) z;
$$;
revoke all on function public.grm_firm_event_key(text) from public, anon, authenticated;

-- (B) 경고서한 발행 부서 → 묶음 ---------------------------------------------------------------
-- document_type(53종 이상의 발행 부서 문자열)은 그대로 두고 묶음만 더한다.
--   drug_cder · biologics_cber · device · food · tobacco · promotion_opdp · unclassified(부서만으로 알 수 없음)
-- 의약품 통계는 drug_cder·biologics_cber 만 읽는다. unclassified 는 의약품으로 세지 않는다.
create or replace function public.grm_wl_center_group(p_document_type text)
returns text
language sql
immutable
set search_path = public
as $$
  select case
    when t ~ 'prescription drug promotion|opdp'                              then 'promotion_opdp'
    when t ~ 'tobacco'                                                       then 'tobacco'
    when t ~ 'human foods|\yfoods?\y|food safety'                            then 'food'
    when t ~ 'medical device|radiological|\yoht[0-9]|product evaluation and quality|\yorp:' then 'device'
    when t ~ 'biolog|cber'                                                   then 'biologics_cber'
    when t ~ 'cder|\ydrugs?\y|pharmaceutical quality|unapproved drugs|manufacturing quality' then 'drug_cder'
    else 'unclassified'
  end
  from (select lower(coalesce(p_document_type, '')) as t) x;
$$;
revoke all on function public.grm_wl_center_group(text) from public, anon, authenticated;

-- 문서(raw_signal_id)별 묶음 보기. findings 에 열을 더하지 않는다(행 재작성 없음).
create or replace view public.warning_letter_center_v with (security_invoker = true) as
select f.raw_signal_id,
       min(f.document_type) as document_type,
       public.grm_wl_center_group(min(f.document_type)) as center_group
  from public.findings f
 where f.source = 'FDA Warning Letter'
 group by f.raw_signal_id;
revoke all on public.warning_letter_center_v from public, anon, authenticated;

-- (C) 사건 표 ---------------------------------------------------------------------------------
create table if not exists public.firm_event (
  event_id         text primary key,
  event_kind       text not null check (event_kind in (
                     'fda_483','fda_inspection','fda_warning_letter','fda_import_alert',
                     'mfds_gmp_inspection','mfds_admin_action','mfds_recall','mfds_gmp_cert')),
  event_date       date not null,        -- 타임라인 기준일: 483=FDA 게시일, 실사=종료일, 경고서한=발행일 등
  occurred_on      date,                 -- 실제 일어난 날(483 의 실사 종료일 등). 모르면 null
  date_basis       text not null,        -- published | inspection_end | listed | judged_est
  entity_key       text not null,        -- 'fei:<FEI>' 또는 'name:<이름키>|<국가>' — 같은 업체끼리 같은 값
  fei              text,
  firm_key         text,                 -- grm_firm_event_key(원본 업체명)
  firm_name        text,                 -- 원본 표기(표시용 아님, 대조용)
  country_key      text not null default '',
  match_basis      text not null check (match_basis in ('fei','name_country_city','name_country','name_only','ambiguous','unmatched')),
  source_ref       text not null,        -- findings.raw_signal_id / fda_inspections.inspection_id / cert_id / 경보키
  doc_id           text,                 -- 원본 문서 번호(있으면)
  verdict          text check (verdict is null or verdict in ('NAI','VAI','OAI')),
  center_group     text,                 -- 경고서한만(grm_wl_center_group)
  related_event_id text,                 -- 483 → 같은 실사의 판정 사건(FEI + 종료일 둘 다 일치할 때만)
  detail           jsonb not null default '{}'::jsonb,
  refreshed_at     timestamptz not null default now()
);
create index if not exists firm_event_entity_idx on public.firm_event (entity_key, event_date);
create index if not exists firm_event_kind_idx   on public.firm_event (event_kind, event_date);
create index if not exists firm_event_fei_idx    on public.firm_event (fei) where fei is not null;
alter table public.firm_event enable row level security;
revoke all on table public.firm_event from public, anon, authenticated;

-- (D) 원천 보기: 종류별 사건 후보 (아직 FEI 매칭 전) ---------------------------------------------
-- city_key: 실사 판정·수입경보만 도시가 있다(대문자 영숫자만). 이름+국가+도시 매칭에 쓴다.
create or replace view public.firm_event_source_v with (security_invoker = true) as
with doc as (
  select f.raw_signal_id, f.source,
         min(f.document_type) as document_type,
         min(f.document_id)   as document_id,
         min(f.published_date) as published_date,
         min(f.firm_name)     as firm_name,
         max(case when f.fei ~ '^[0-9]{7,10}$' then f.fei end) as fei,
         max(case when f.inspection_date ~ '^\d{4}-\d{2}-\d{2}$' then f.inspection_date end) as inspection_date,
         coalesce(max(nullif(f.country_key, '')), '') as country_key
    from public.findings f
   where f.source in ('FDA 483', 'FDA Warning Letter', 'MFDS')
     and f.published_date ~ '^\d{4}-\d{2}-\d{2}$'
   group by f.raw_signal_id, f.source
)
select 'fda483|' || d.raw_signal_id as event_id, 'fda_483'::text as event_kind,
       d.published_date::date as event_date, d.inspection_date::date as occurred_on,
       'published'::text as date_basis, d.raw_signal_id as source_ref, d.document_id as doc_id,
       d.firm_name, public.grm_firm_event_key(d.firm_name) as firm_key, d.fei as own_fei,
       d.country_key, ''::text as city_key, null::text as verdict, null::text as center_group, '{}'::jsonb as detail
  from doc d where d.source = 'FDA 483'
union all
select 'fdawl|' || d.raw_signal_id, 'fda_warning_letter',
       d.published_date::date, null::date, 'published', d.raw_signal_id, d.document_id,
       d.firm_name, public.grm_firm_event_key(d.firm_name), d.fei,
       d.country_key, '', null::text, public.grm_wl_center_group(d.document_type), '{}'::jsonb
  from doc d where d.source = 'FDA Warning Letter'
union all
select 'mfds|' || d.raw_signal_id,
       case d.document_type when 'gmp-inspection' then 'mfds_gmp_inspection'
                            when 'admin-action'   then 'mfds_admin_action'
                            else 'mfds_recall' end,
       d.published_date::date, d.inspection_date::date, 'published', d.raw_signal_id, d.document_id,
       d.firm_name, public.grm_firm_event_key(d.firm_name), null::text,
       'KR', '', null::text, null::text, '{}'::jsonb
  from doc d where d.source = 'MFDS' and d.document_type in ('gmp-inspection', 'admin-action', 'recall-quality')
union all
select 'fdainsp|' || i.inspection_id, 'fda_inspection',
       i.inspection_end_date, i.inspection_end_date, 'inspection_end', i.inspection_id, null::text,
       i.legal_name, public.grm_firm_event_key(i.legal_name),
       case when i.fei_number ~ '^[0-9]{7,10}$' then i.fei_number end,
       coalesce(i.country_key, ''), regexp_replace(upper(coalesce(i.city, '')), '[^A-Z0-9]', '', 'g'),
       i.classification_code, null::text,
       jsonb_build_object('fiscal_year', i.fiscal_year)
  from public.fda_inspections i where i.inspection_end_date is not null
union all
select 'ia|' || a.alert_no || '|' || a.firm_key, 'fda_import_alert',
       coalesce(a.firm_published, a.first_seen), null::date,
       case when a.firm_published is not null then 'listed' else 'first_seen' end,
       a.alert_no || '|' || a.firm_key, a.alert_no,
       a.firm_name, public.grm_firm_event_key(a.firm_name), null::text,
       coalesce(public.grm_normalize_country(a.country), ''),
       regexp_replace(upper(coalesce(a.city, '')), '[^A-Z0-9]', '', 'g'), null::text, null::text,
       jsonb_build_object('alert_no', a.alert_no, 'active', a.active, 'delisted_on', a.delisted_on)
  from public.import_alert_listing a
union all
select 'mfdscert|' || c.cert_id, 'mfds_gmp_cert',
       ((c.valid_until - interval '3 years') + interval '1 day')::date, null::date, 'judged_est', c.cert_id, null::text,
       c.firm_name, public.grm_firm_event_key(c.firm_name), null::text,
       'KR', '', null::text, null::text, jsonb_build_object('valid_until', c.valid_until)
  from public.mfds_gmp_cert c where c.valid_until is not null;
revoke all on public.firm_event_source_v from public, anon, authenticated;

-- (E) 정확도 게이트 -----------------------------------------------------------------------------
-- "FEI 가 없는 사건에 이름으로 FEI 를 붙이면 맞는가"를, FEI 가 있는 사건 하나를 빼고(leave-one-out) 나머지의
-- 이름 매칭이 만드는 FEI 와 견주어 센다. 예측이 하나로 모이는 경우(eval)에서 실제 FEI 와 같은 비율(rate).
-- 후보가 둘 이상이면 ambiguous 로 따로 센다(적재에서도 FEI 를 붙이지 않는다).
-- 방식별: name_country_city(이름+국가+도시) · name_country · name_only. 종류별(by_kind)로도 낸다 —
-- 적용은 "그 종류의 FEI 사건으로 잰 결과"가 있으면 그것을, 없는 종류(수입경보 등)는 전체 결과를 쓴다.
-- 표본(eval)이 p_min_eval 미만이거나 rate 가 p_min_rate 미만이면 그 방식은 적재에 쓰지 않는다.
-- 한계: 사이트가 한 건뿐인 업체(같은 이름의 다른 사이트가 많은 대기업 등)에서 틀리기 쉽다 — 그래서 일부러 엄격하다.
create or replace function public.grm_firm_event_name_gate(p_min_rate numeric default 0.98,
                                                           p_min_eval integer default 100)
returns jsonb
language sql
stable
set search_path = public
as $$
  with s as (
    select event_id, event_kind, firm_key, country_key, city_key, own_fei
      from public.firm_event_source_v
     where own_fei is not null and firm_key is not null
  ),
  ncc as (
    select 'name_country_city'::text as cls, a.event_id, a.event_kind, a.firm_key, a.own_fei,
           count(distinct b.own_fei) as n_pred, min(b.own_fei) as pred
      from s a join s b on b.firm_key = a.firm_key and b.country_key = a.country_key
                       and b.city_key = a.city_key and b.event_id <> a.event_id
     where a.country_key <> '' and a.city_key <> ''
     group by a.event_id, a.event_kind, a.firm_key, a.own_fei
  ),
  nc as (
    select 'name_country'::text as cls, a.event_id, a.event_kind, a.firm_key, a.own_fei,
           count(distinct b.own_fei) as n_pred, min(b.own_fei) as pred
      from s a join s b on b.firm_key = a.firm_key and b.country_key = a.country_key and b.event_id <> a.event_id
     where a.country_key <> ''
     group by a.event_id, a.event_kind, a.firm_key, a.own_fei
  ),
  n1 as (
    select 'name_only'::text as cls, a.event_id, a.event_kind, a.firm_key, a.own_fei,
           count(distinct b.own_fei) as n_pred, min(b.own_fei) as pred
      from s a join s b on b.firm_key = a.firm_key and b.event_id <> a.event_id
     group by a.event_id, a.event_kind, a.firm_key, a.own_fei
  ),
  allc as (select * from ncc union all select * from nc union all select * from n1),
  agg as (
    select cls, event_kind,
           count(*) filter (where n_pred = 1) as ev,
           count(*) filter (where n_pred = 1 and pred = own_fei) as ag,
           count(*) filter (where n_pred > 1) as am
      from allc group by grouping sets ((cls, event_kind), (cls))
  ),
  j as (
    select cls, event_kind,
           jsonb_build_object('eval', ev, 'agree', ag, 'ambiguous', am,
                              'rate', round(ag::numeric / nullif(ev, 0), 4),
                              'pass', coalesce(ev >= p_min_eval and ag::numeric / nullif(ev, 0) >= p_min_rate, false)) as o
      from agg
  ),
  bad as (select cls, firm_key, own_fei, pred from allc where n_pred = 1 and pred <> own_fei)
  select jsonb_build_object(
    'min_rate', p_min_rate, 'min_eval', p_min_eval,
    'classes', coalesce((
      select jsonb_object_agg(c.cls,
               (select o from j j1 where j1.cls = c.cls and j1.event_kind is null)
               || jsonb_build_object('by_kind', coalesce(
                    (select jsonb_object_agg(j2.event_kind, j2.o) from j j2
                      where j2.cls = c.cls and j2.event_kind is not null), '{}'::jsonb)))
        from (select distinct cls from j) c), '{}'::jsonb),
    'mismatch_samples', coalesce((select jsonb_agg(to_jsonb(x))
                                    from (select * from bad order by cls, firm_key, own_fei limit 12) x), '[]'::jsonb)
  );
$$;
revoke all on function public.grm_firm_event_name_gate(numeric, integer) from public, anon, authenticated;

-- (F) 매칭 결과 계산(쓰기 없음) --------------------------------------------------------------------
-- p_gate: grm_firm_event_name_gate 결과. 비어 있으면('{}') 이름 매칭은 하나도 허용하지 않는다.
create or replace function public.grm_firm_event_resolve(p_gate jsonb default '{}'::jsonb)
returns setof public.firm_event
language sql
stable
set search_path = public
as $$
  with s as (select * from public.firm_event_source_v),
  fr as (select firm_key, country_key, city_key, own_fei from s where own_fei is not null and firm_key is not null),
  m_ncc as (select firm_key, country_key, city_key, min(own_fei) as fei, count(distinct own_fei) as n
              from fr where country_key <> '' and city_key <> '' group by firm_key, country_key, city_key),
  m_nc as (select firm_key, country_key, min(own_fei) as fei, count(distinct own_fei) as n
             from fr where country_key <> '' group by firm_key, country_key),
  m_n  as (select firm_key, min(own_fei) as fei, count(distinct own_fei) as n from fr group by firm_key),
  insp as (  -- 483 ↔ 판정: FEI + 종료일이 모두 같고 후보가 하나일 때만
    select own_fei, event_date, min(event_id) as event_id, min(verdict) as verdict
      from s where event_kind = 'fda_inspection' and own_fei is not null
     group by own_fei, event_date having count(*) = 1
  ),
  c as (
    select s.*, ncc.fei as f_ncc, ncc.n as n_ncc, nc.fei as f_nc, nc.n as n_nc, n1.fei as f_n, n1.n as n_n,
           coalesce(p_gate #>> array['classes','name_country_city','by_kind', s.event_kind, 'pass'],
                     p_gate #>> array['classes','name_country_city','pass'], 'false')::boolean as ok_ncc,
           coalesce(p_gate #>> array['classes','name_country','by_kind', s.event_kind, 'pass'],
                     p_gate #>> array['classes','name_country','pass'], 'false')::boolean as ok_nc,
           coalesce(p_gate #>> array['classes','name_only','by_kind', s.event_kind, 'pass'],
                     p_gate #>> array['classes','name_only','pass'], 'false')::boolean as ok_n
      from s
      left join m_ncc ncc on ncc.firm_key = s.firm_key and ncc.country_key = s.country_key
                         and ncc.city_key = s.city_key and s.own_fei is null and s.city_key <> ''
      left join m_nc nc on nc.firm_key = s.firm_key and nc.country_key = s.country_key
                       and s.own_fei is null and s.country_key <> ''
      left join m_n  n1 on n1.firm_key = s.firm_key and s.own_fei is null and s.country_key = ''
  ),
  r as (
    select c.*,
           case when c.own_fei is not null then c.own_fei
                when c.ok_ncc and c.n_ncc = 1 then c.f_ncc
                when c.ok_nc  and c.n_nc  = 1 then c.f_nc
                when c.ok_n   and c.n_n   = 1 then c.f_n end as fei,
           case when c.own_fei is not null then 'fei'
                when c.firm_key is null then 'unmatched'
                when c.ok_ncc and c.n_ncc = 1 then 'name_country_city'
                when c.ok_nc  and c.n_nc  = 1 then 'name_country'
                when c.ok_n   and c.n_n   = 1 then 'name_only'
                when coalesce(c.n_ncc, 0) > 1 or coalesce(c.n_nc, 0) > 1 or coalesce(c.n_n, 0) > 1 then 'ambiguous'
                else 'unmatched' end as match_basis
      from c
  )
  select r.event_id, r.event_kind, r.event_date, r.occurred_on, r.date_basis,
         case when r.fei is not null then 'fei:' || r.fei
              else 'name:' || r.firm_key || '|' || coalesce(nullif(r.country_key, ''), '?') end as entity_key,
         r.fei, r.firm_key, r.firm_name, r.country_key, r.match_basis, r.source_ref, r.doc_id,
         case when r.event_kind = 'fda_483' then i.verdict else r.verdict end as verdict,
         r.center_group,
         case when r.event_kind = 'fda_483' then i.event_id end as related_event_id,
         r.detail, now() as refreshed_at
    from r
    left join insp i on r.event_kind = 'fda_483' and i.own_fei = r.fei and i.event_date = r.occurred_on
   where r.fei is not null or r.firm_key is not null;
$$;
revoke all on function public.grm_firm_event_resolve(jsonb) from public, anon, authenticated;

-- (G) 일일 갱신 — 전체를 다시 계산해 upsert(표가 작다, 멱등) -----------------------------------------
-- p_dry_run=true(기본)면 아무것도 쓰지 않고 보고만 한다. 게이트 미달인 방식은 이름 매칭분에 FEI 를 붙이지 않는다.
-- 원천이 비정상적으로 비었을 때(기존의 절반 미만) 삭제 단계는 건너뛴다.
create or replace function public.grm_refresh_firm_event(p_dry_run boolean default true,
                                                        p_min_rate numeric default 0.98,
                                                        p_min_eval integer default 100)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_gate   jsonb;
  v_total  integer;
  v_old    integer;
  v_upsert integer := 0;
  v_del    integer := 0;
  v_kinds  jsonb;
  v_basis  jsonb;
begin
  v_gate := public.grm_firm_event_name_gate(p_min_rate, p_min_eval);

  create temp table _fe_new on commit drop as
    select * from public.grm_firm_event_resolve(v_gate);
  select count(*) into v_total from _fe_new;
  select count(*) into v_old from public.firm_event;

  select coalesce(jsonb_object_agg(k.event_kind, k.c), '{}'::jsonb) into v_kinds
    from (select n.event_kind, count(*) c from _fe_new n group by 1) k;
  select coalesce(jsonb_object_agg(b.match_basis, b.c), '{}'::jsonb) into v_basis
    from (select n.event_kind || '/' || n.match_basis as match_basis, count(*) c from _fe_new n group by 1) b;

  if not p_dry_run then
    insert into public.firm_event as t
    select * from _fe_new
    on conflict (event_id) do update set
      event_kind = excluded.event_kind, event_date = excluded.event_date, occurred_on = excluded.occurred_on,
      date_basis = excluded.date_basis, entity_key = excluded.entity_key, fei = excluded.fei,
      firm_key = excluded.firm_key, firm_name = excluded.firm_name, country_key = excluded.country_key,
      match_basis = excluded.match_basis, source_ref = excluded.source_ref, doc_id = excluded.doc_id,
      verdict = excluded.verdict, center_group = excluded.center_group,
      related_event_id = excluded.related_event_id, detail = excluded.detail, refreshed_at = excluded.refreshed_at
    where (t.event_date, t.occurred_on, t.entity_key, t.fei, t.firm_key, t.firm_name, t.country_key,
           t.match_basis, t.verdict, t.center_group, t.related_event_id, t.detail::text)
          is distinct from
          (excluded.event_date, excluded.occurred_on, excluded.entity_key, excluded.fei, excluded.firm_key,
           excluded.firm_name, excluded.country_key, excluded.match_basis, excluded.verdict, excluded.center_group,
           excluded.related_event_id, excluded.detail::text);
    get diagnostics v_upsert = row_count;

    if v_old = 0 or v_total >= v_old * 0.5 then
      delete from public.firm_event t where not exists (select 1 from _fe_new n where n.event_id = t.event_id);
      get diagnostics v_del = row_count;
    end if;
  end if;

  return jsonb_build_object('dry_run', p_dry_run, 'rows', v_total, 'rows_before', v_old,
                            'upserted', v_upsert, 'deleted', v_del,
                            'by_kind', v_kinds, 'by_kind_match_basis', v_basis, 'gate', v_gate);
end;
$$;
revoke all on function public.grm_refresh_firm_event(boolean, numeric, integer) from public, anon, authenticated;

-- (H) 파생 — 업체별 타임라인, 483 → 경고서한 쌍 ----------------------------------------------------
create or replace view public.firm_event_timeline_v with (security_invoker = true) as
select e.entity_key, e.event_date, e.event_kind, e.verdict, e.center_group, e.match_basis,
       e.fei, e.firm_name, e.country_key, e.event_id, e.source_ref,
       row_number() over (partition by e.entity_key order by e.event_date, e.event_kind, e.event_id) as seq
  from public.firm_event e;
revoke all on public.firm_event_timeline_v from public, anon, authenticated;

-- 483 한 건마다 그 뒤 가장 가까운 경고서한 하나(기간 상한 p_max_days, 기본 2년).
-- 기준일: 483 의 실사 종료일(없으면 게시일). 소요일을 둘 다 낸다(게시일 기준은 FDA 게시가 늦을 수 있어 음수 가능).
-- pair_basis: 둘 다 원본 FEI 면 'fei', 경고서한이 이름 매칭으로 붙었으면 그 매칭 방식.
create or replace function public.firm_event_483_wl_pairs(p_max_days integer default 730)
returns table (entity_key text, event_483_id text, wl_event_id text, wl_center_group text,
               inspected_on date, posted_on date, wl_date date,
               days_from_inspection integer, days_from_posting integer, pair_basis text)
language sql
stable
set search_path = public
as $$
  select f.entity_key, f.event_id, w.event_id, w.center_group,
         f.occurred_on, f.event_date, w.event_date,
         (w.event_date - coalesce(f.occurred_on, f.event_date))::integer,
         (w.event_date - f.event_date)::integer,
         case when f.match_basis = 'fei' and w.match_basis = 'fei' then 'fei' else w.match_basis end
    from public.firm_event f
    cross join lateral (
      select w.* from public.firm_event w
       where w.entity_key = f.entity_key and w.event_kind = 'fda_warning_letter'
         and w.event_date >= coalesce(f.occurred_on, f.event_date)
         and w.event_date <= coalesce(f.occurred_on, f.event_date) + greatest(coalesce(p_max_days, 730), 1)
       order by w.event_date, w.event_id limit 1
    ) w
   where f.event_kind = 'fda_483';
$$;
revoke all on function public.firm_event_483_wl_pairs(integer) from public, anon, authenticated;
