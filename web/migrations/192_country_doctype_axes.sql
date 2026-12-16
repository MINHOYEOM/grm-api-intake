-- 192 기본 축 수리(2026-12-16): 국가(country_key)와 문서 유형(document_type).
--
-- 왜: 공개 문서의 40%에 국가 값이 비어 있었다(경고서한 전부, 식약처 회수·행정처분 전부, 캐나다 해외 실사).
--     경고서한의 document_type 에는 유형 대신 발행 부서명이 60여 종 들어가 있었다.
--
-- 원칙
--   · 빈칸만 채운다. 값이 있는 행은 건드리지 않는다.
--   · 근거가 한 나라로 모일 때만 채운다. 근거가 둘 이상의 나라로 갈리면 빈칸으로 둔다.
--   · 채운 행에는 근거 이름을 site_country_source 에 남기고, 바꾼 값은 axis_fix_backup 에 남긴다.
--     되돌리기: update findings set site_country='', site_country_source=null where site_country_source is not null;
--   · 부서명은 지우지 않는다. findings.issuing_office 로 옮긴다(raw_signals.source_kind 원본도 그대로).
--
-- 매일 자동: grm_fill_site_country() 를 pg_cron 이 매일 22:20 UTC 에 돈다(수집 18:17 UTC 뒤, firm_event 22:30 앞).
-- 새 경고서한 행은 아래 BEFORE INSERT 트리거가 유형·부서를 바로 가른다(수집기 수정 전 행도 안전).

begin;

-- ── 1. 칸 ───────────────────────────────────────────────────────────────
alter table public.findings add column if not exists site_country_source text;
alter table public.findings add column if not exists issuing_office text;
comment on column public.findings.site_country_source is
  '192: site_country 를 원천 밖 근거로 채웠을 때 그 근거 이름(+ 로 이음). null = 원천 값 그대로.';
comment on column public.findings.issuing_office is
  '192: 경고서한 발행 부서(옛 document_type 값). document_type 은 정해진 유형 어휘만 쓴다.';

create table if not exists public.axis_fix_backup (
  id bigserial primary key,
  table_name text not null,
  row_key text not null,
  column_name text not null,
  old_value text,
  new_value text,
  reason text not null,
  changed_at timestamptz not null default now()
);
comment on table public.axis_fix_backup is '192: 기본 축 수리로 바뀐 값의 이전 값(되돌리기용).';
alter table public.axis_fix_backup enable row level security;
revoke all on public.axis_fix_backup from anon, authenticated;

-- ── 2. 지역 → 나라 표(원천이 '주·성' 이름만 주는 경우: 캐나다 해외 실사) ─────────────────
-- 한 나라에만 있는 이름만 싣는다. 'Punjab'(인도·파키스탄)·'Hyderabad'(인도·파키스탄) 같은 겹치는 이름은 싣지 않는다.
create table if not exists public.country_region_map (
  region text primary key,
  country_key text not null,
  country_name text not null,
  constraint country_region_map_name_ck check (public.grm_normalize_country(country_name) = country_key)
);
alter table public.country_region_map enable row level security;
revoke all on public.country_region_map from anon, authenticated;

insert into public.country_region_map (region, country_key, country_name) values
  -- 인도 주
  ('Andhra Pradesh','IN','India'),('Goa','IN','India'),('Gujarat','IN','India'),
  ('Himachal Pradesh','IN','India'),('Karnataka','IN','India'),('Madhya Pradesh','IN','India'),
  ('Maharashtra','IN','India'),('Tamil Nadu','IN','India'),('Telangana','IN','India'),
  ('Uttarakhand','IN','India'),('Union Territory of Dadra & Nagar Haveli and Daman & Diu','IN','India'),
  ('Uttar Pradesh','IN','India'),('Haryana','IN','India'),('Sikkim','IN','India'),('Kerala','IN','India'),
  ('West Bengal','IN','India'),('Rajasthan','IN','India'),('Odisha','IN','India'),
  -- 중국 성·직할시
  ('Hebei','CN','China'),('Jiangsu','CN','China'),('Shandong','CN','China'),('Tianjin','CN','China'),
  ('Zhejiang','CN','China'),('Guangdong','CN','China'),('Shanghai','CN','China'),('Hubei','CN','China'),
  ('Sichuan','CN','China'),('Henan','CN','China'),('Fujian','CN','China'),('Anhui','CN','China'),
  -- 일본 도도부현
  ('Osaka','JP','Japan'),('Toyama','JP','Japan'),('Tokyo','JP','Japan'),
  -- 말레이시아 주
  ('Selangor','MY','Malaysia'),
  -- 미국 주(두 글자). 'GMP Foreign' 행에만 쓰므로 캐나다 주와 섞이지 않는다.
  ('AL','US','United States'),('AZ','US','United States'),('CA','US','United States'),('CO','US','United States'),
  ('CT','US','United States'),('DE','US','United States'),('FL','US','United States'),('GA','US','United States'),
  ('IL','US','United States'),('IN','US','United States'),('KS','US','United States'),('KY','US','United States'),
  ('MA','US','United States'),('MD','US','United States'),('MI','US','United States'),('MN','US','United States'),
  ('MO','US','United States'),('NC','US','United States'),('NH','US','United States'),('NJ','US','United States'),
  ('NM','US','United States'),('NY','US','United States'),('OH','US','United States'),('OR','US','United States'),
  ('PA','US','United States'),('SC','US','United States'),('TN','US','United States'),('TX','US','United States'),
  ('UT','US','United States'),('VA','US','United States'),('WA','US','United States'),('WI','US','United States'),
  ('PR','PR','푸에르토리코')
on conflict (region) do nothing;

-- ── 3. 문서 유형 정규화: 경고서한 ───────────────────────────────────────────
-- 어휘(grm_findings.DOCUMENT_TYPES 와 같아야 한다 — tests/test_document_type_vocab.py 가 대조):
--   483 · eir · warning-letter · hc-inspection · gmp-inspection · recall-quality · admin-action
--   · gmp-non-compliance · who-inspection
insert into public.axis_fix_backup (table_name, row_key, column_name, old_value, new_value, reason)
select 'findings', finding_id, 'document_type', document_type, 'warning-letter', '192 doctype vocab'
from public.findings
where source = 'FDA Warning Letter' and document_type <> 'warning-letter';

update public.findings
set issuing_office = coalesce(issuing_office, nullif(document_type, 'Warning Letter')),
    document_type = 'warning-letter'
where source = 'FDA Warning Letter' and document_type <> 'warning-letter';

create or replace function public.grm_findings_doctype_bi()
returns trigger
language plpgsql
set search_path to 'public'
as $$
begin
  -- 수집기(grm_findings.normalize_document_type)가 이미 가른 행은 그대로 지나간다.
  if new.source = 'FDA Warning Letter' and new.document_type is distinct from 'warning-letter' then
    new.issuing_office := coalesce(new.issuing_office, nullif(new.document_type, 'Warning Letter'));
    new.document_type := 'warning-letter';
  end if;
  if new.source = 'FDA Warning Letter' and new.issuing_office is null then
    select nullif(nullif(r.source_kind, ''), 'Warning Letter') into new.issuing_office
    from public.raw_signals r where r.raw_signal_id = new.raw_signal_id;
  end if;
  return new;
end;
$$;

drop trigger if exists findings_doctype_bi on public.findings;
create trigger findings_doctype_bi before insert on public.findings
  for each row execute function public.grm_findings_doctype_bi();
revoke all on function public.grm_findings_doctype_bi() from public, anon, authenticated;

-- 부서 묶음을 읽던 두 뷰: 부서는 이제 issuing_office 에 있다(열 목록·이름은 그대로).
create or replace view public.warning_letter_center_v as
 select raw_signal_id,
    min(coalesce(issuing_office, document_type)) as document_type,
    grm_wl_center_group(min(coalesce(issuing_office, document_type))) as center_group
   from findings f
  where source = 'FDA Warning Letter'::text
  group by raw_signal_id;

create or replace view public.firm_event_source_v as
 WITH doc AS (
         SELECT f.raw_signal_id,
            f.source,
            min(COALESCE(f.issuing_office, f.document_type)) AS document_type,
            min(f.document_id) AS document_id,
            min(f.published_date) AS published_date,
            min(f.firm_name) AS firm_name,
            max(
                CASE
                    WHEN (f.fei ~ '^[0-9]{7,10}$'::text) THEN f.fei
                    ELSE NULL::text
                END) AS fei,
            max(
                CASE
                    WHEN (f.inspection_date ~ '^\d{4}-\d{2}-\d{2}$'::text) THEN f.inspection_date
                    ELSE NULL::text
                END) AS inspection_date,
            COALESCE(max(NULLIF(f.country_key, ''::text)), ''::text) AS country_key
           FROM findings f
          WHERE ((f.source = ANY (ARRAY['FDA 483'::text, 'FDA Warning Letter'::text, 'MFDS'::text])) AND (f.published_date ~ '^\d{4}-\d{2}-\d{2}$'::text))
          GROUP BY f.raw_signal_id, f.source
        )
 SELECT ('fda483|'::text || d.raw_signal_id) AS event_id,
    'fda_483'::text AS event_kind,
    (d.published_date)::date AS event_date,
    (d.inspection_date)::date AS occurred_on,
    'published'::text AS date_basis,
    d.raw_signal_id AS source_ref,
    d.document_id AS doc_id,
    d.firm_name,
    grm_firm_event_key(d.firm_name) AS firm_key,
    d.fei AS own_fei,
    d.country_key,
    ''::text AS city_key,
    NULL::text AS verdict,
    NULL::text AS center_group,
    '{}'::jsonb AS detail
   FROM doc d
  WHERE (d.source = 'FDA 483'::text)
UNION ALL
 SELECT ('fdawl|'::text || d.raw_signal_id) AS event_id,
    'fda_warning_letter'::text AS event_kind,
    (d.published_date)::date AS event_date,
    NULL::date AS occurred_on,
    'published'::text AS date_basis,
    d.raw_signal_id AS source_ref,
    d.document_id AS doc_id,
    d.firm_name,
    grm_firm_event_key(d.firm_name) AS firm_key,
    d.fei AS own_fei,
    d.country_key,
    ''::text AS city_key,
    NULL::text AS verdict,
    grm_wl_center_group(d.document_type) AS center_group,
    '{}'::jsonb AS detail
   FROM doc d
  WHERE (d.source = 'FDA Warning Letter'::text)
UNION ALL
 SELECT ('mfds|'::text || d.raw_signal_id) AS event_id,
        CASE d.document_type
            WHEN 'gmp-inspection'::text THEN 'mfds_gmp_inspection'::text
            WHEN 'admin-action'::text THEN 'mfds_admin_action'::text
            ELSE 'mfds_recall'::text
        END AS event_kind,
    (d.published_date)::date AS event_date,
    (d.inspection_date)::date AS occurred_on,
    'published'::text AS date_basis,
    d.raw_signal_id AS source_ref,
    d.document_id AS doc_id,
    d.firm_name,
    grm_firm_event_key(d.firm_name) AS firm_key,
    NULL::text AS own_fei,
    'KR'::text AS country_key,
    ''::text AS city_key,
    NULL::text AS verdict,
    NULL::text AS center_group,
    '{}'::jsonb AS detail
   FROM doc d
  WHERE ((d.source = 'MFDS'::text) AND (d.document_type = ANY (ARRAY['gmp-inspection'::text, 'admin-action'::text, 'recall-quality'::text])))
UNION ALL
 SELECT ('fdainsp|'::text || i.inspection_id) AS event_id,
    'fda_inspection'::text AS event_kind,
    i.inspection_end_date AS event_date,
    i.inspection_end_date AS occurred_on,
    'inspection_end'::text AS date_basis,
    i.inspection_id AS source_ref,
    NULL::text AS doc_id,
    i.legal_name AS firm_name,
    grm_firm_event_key(i.legal_name) AS firm_key,
        CASE
            WHEN (i.fei_number ~ '^[0-9]{7,10}$'::text) THEN i.fei_number
            ELSE NULL::text
        END AS own_fei,
    COALESCE(i.country_key, ''::text) AS country_key,
    regexp_replace(upper(COALESCE(i.city, ''::text)), '[^A-Z0-9]'::text, ''::text, 'g'::text) AS city_key,
    i.classification_code AS verdict,
    NULL::text AS center_group,
    jsonb_build_object('fiscal_year', i.fiscal_year) AS detail
   FROM fda_inspections i
  WHERE (i.inspection_end_date IS NOT NULL)
UNION ALL
 SELECT ((('ia|'::text || a.alert_no) || '|'::text) || a.firm_key) AS event_id,
    'fda_import_alert'::text AS event_kind,
    COALESCE(a.firm_published, a.first_seen) AS event_date,
    NULL::date AS occurred_on,
        CASE
            WHEN (a.firm_published IS NOT NULL) THEN 'listed'::text
            ELSE 'first_seen'::text
        END AS date_basis,
    ((a.alert_no || '|'::text) || a.firm_key) AS source_ref,
    a.alert_no AS doc_id,
    a.firm_name,
    grm_firm_event_key(a.firm_name) AS firm_key,
    NULL::text AS own_fei,
    COALESCE(grm_normalize_country(a.country), ''::text) AS country_key,
    regexp_replace(upper(COALESCE(a.city, ''::text)), '[^A-Z0-9]'::text, ''::text, 'g'::text) AS city_key,
    NULL::text AS verdict,
    NULL::text AS center_group,
    jsonb_build_object('alert_no', a.alert_no, 'active', a.active, 'delisted_on', a.delisted_on) AS detail
   FROM import_alert_listing a
UNION ALL
 SELECT ('mfdscert|'::text || c.cert_id) AS event_id,
    'mfds_gmp_cert'::text AS event_kind,
    (((c.valid_until - '3 years'::interval) + '1 day'::interval))::date AS event_date,
    NULL::date AS occurred_on,
    'judged_est'::text AS date_basis,
    c.cert_id AS source_ref,
    NULL::text AS doc_id,
    c.firm_name,
    grm_firm_event_key(c.firm_name) AS firm_key,
    NULL::text AS own_fei,
    'KR'::text AS country_key,
    ''::text AS city_key,
    NULL::text AS verdict,
    NULL::text AS center_group,
    jsonb_build_object('valid_until', c.valid_until) AS detail
   FROM mfds_gmp_cert c
  WHERE (c.valid_until IS NOT NULL);

-- ── 4. 국가 채움(매일, 멱등) ─────────────────────────────────────────────
-- 근거(문서 단위, raw_signal_id):
--   raw_site_country     raw_signals.site_country(원천 값. 경고서한은 편지 머리 수신인 주소 — 수집기·백필이 넣는다)
--   fda_inspection_fei   문서의 FEI → fda_inspections 의 나라
--   firm_event_fei       firm_event 가 이 문서에 붙인 FEI(이름 매칭 정확도 게이트 통과분) → fda_inspections
--   fda_inspection_firm  업체 키 → fda_inspections 의 나라
--   fda_483_firm         업체 키 → 같은 업체 483 의 나라
--   hc_region            캐나다 실사: insType 'GMP Domestic…' → Canada, 'GMP Foreign' → province 가 country_region_map 에 있을 때
--   mfds_kr_bizrno       식약처 회수·행정처분: 사업자등록번호(10자리)가 있고 본문에 '수입' 이 없을 때 → 대한민국
-- 근거의 나라가 하나일 때만 채운다. 갈리면 'conflict' 로 세고 비워 둔다.
create or replace function public.grm_fill_site_country(p_dry_run boolean default true)
returns jsonb
language plpgsql
set search_path to 'public'
as $$
declare
  v_filled_rows int := 0;
  v_report jsonb;
begin
  create temporary table _cf_doc on commit drop as
  select f.raw_signal_id, min(f.source) as source, min(f.document_type) as document_type,
         max(nullif(f.fei, '')) as fei, max(nullif(f.firm_key, '')) as firm_key
  from findings f
  where coalesce(f.site_country, '') = ''
    and f.source in ('FDA Warning Letter', 'FDA 483', 'Health Canada Inspection', 'MFDS')
  group by f.raw_signal_id;

  create temporary table _cf_ev on commit drop as
  -- raw_site_country
  select d.raw_signal_id, 'raw_site_country'::text as basis, r.site_country as name
  from _cf_doc d join raw_signals r on r.raw_signal_id = d.raw_signal_id
  where coalesce(r.site_country, '') <> ''
  union all
  -- fda_inspection_fei
  select d.raw_signal_id, 'fda_inspection_fei', i.country_name
  from _cf_doc d join fda_inspections i on i.fei_number = d.fei
  where d.source in ('FDA Warning Letter', 'FDA 483') and coalesce(i.country_key, '') <> ''
  union all
  -- firm_event_fei
  select d.raw_signal_id, 'firm_event_fei', i.country_name
  from _cf_doc d
  join firm_event e on e.source_ref = d.raw_signal_id and e.event_kind in ('fda_warning_letter', 'fda_483')
  join fda_inspections i on i.fei_number = e.fei
  where coalesce(e.fei, '') <> '' and coalesce(i.country_key, '') <> ''
  union all
  -- fda_inspection_firm
  select d.raw_signal_id, 'fda_inspection_firm', i.country_name
  from _cf_doc d join fda_inspections i on i.firm_key = d.firm_key
  where d.source in ('FDA Warning Letter', 'FDA 483') and coalesce(i.country_key, '') <> ''
  union all
  -- fda_483_firm
  select d.raw_signal_id, 'fda_483_firm', f.site_country
  from _cf_doc d join findings f on f.firm_key = d.firm_key and f.source = 'FDA 483'
  where d.source in ('FDA Warning Letter', 'FDA 483') and coalesce(f.country_key, '') <> ''
  union all
  -- hc_region
  select d.raw_signal_id, 'hc_region',
         case when r.raw_json::jsonb->>'insType' like 'GMP Domestic%' then 'Canada' else m.country_name end
  from _cf_doc d
  join raw_signals r on r.raw_signal_id = d.raw_signal_id
  left join country_region_map m on m.region = r.raw_json::jsonb->>'province'
  where d.source = 'Health Canada Inspection'
    and (r.raw_json::jsonb->>'insType' like 'GMP Domestic%'
         or (r.raw_json::jsonb->>'insType' = 'GMP Foreign' and m.region is not null))
  union all
  -- mfds_kr_bizrno
  select d.raw_signal_id, 'mfds_kr_bizrno', '대한민국'
  from _cf_doc d join raw_signals r on r.raw_signal_id = d.raw_signal_id
  where d.source = 'MFDS' and d.document_type in ('recall-quality', 'admin-action')
    and coalesce(r.raw_json::jsonb->>'BIZRNO', '') ~ '^\d{10}$'
    and (coalesce(r.raw_json::jsonb->>'EXPOSE_CONT', '') || coalesce(r.raw_json::jsonb->>'ADM_DISPS_NAME', '')
         || coalesce(r.raw_json::jsonb->>'RTRVL_RESN', '') || coalesce(r.raw_json::jsonb->>'admin_body_full', '')) !~ '수입';

  create temporary table _cf_pick on commit drop as
  select e.raw_signal_id,
         count(distinct grm_normalize_country(e.name)) as n_countries,
         min(e.name) filter (where e.basis = 'raw_site_country') as raw_name,
         min(e.name) as any_name,
         string_agg(distinct e.basis, '+' order by e.basis) as bases
  from _cf_ev e
  where grm_normalize_country(e.name) <> ''
  group by e.raw_signal_id;

  if not p_dry_run then
    insert into axis_fix_backup (table_name, row_key, column_name, old_value, new_value, reason)
    select 'findings', f.finding_id, 'site_country', f.site_country, coalesce(p.raw_name, p.any_name), '192 ' || p.bases
    from findings f join _cf_pick p on p.raw_signal_id = f.raw_signal_id
    where p.n_countries = 1 and coalesce(f.site_country, '') = '';

    update findings f
    set site_country = coalesce(p.raw_name, p.any_name),
        site_country_source = p.bases
    from _cf_pick p
    where p.raw_signal_id = f.raw_signal_id and p.n_countries = 1 and coalesce(f.site_country, '') = '';
    get diagnostics v_filled_rows = row_count;
  end if;

  select jsonb_build_object(
    'dry_run', p_dry_run,
    'empty_docs', (select count(*) from _cf_doc),
    'fillable_docs', (select count(*) from _cf_pick where n_countries = 1),
    'conflict_docs', (select count(*) from _cf_pick where n_countries > 1),
    'no_evidence_docs', (select count(*) from _cf_doc d where not exists (select 1 from _cf_pick p where p.raw_signal_id = d.raw_signal_id)),
    'filled_rows', v_filled_rows,
    'fillable_by_source', (select coalesce(jsonb_object_agg(s, n), '{}'::jsonb) from (
        select d.source || '/' || d.document_type as s, count(*) as n
        from _cf_doc d join _cf_pick p using (raw_signal_id) where p.n_countries = 1 group by 1) x),
    'conflict_by_source', (select coalesce(jsonb_object_agg(s, n), '{}'::jsonb) from (
        select d.source || '/' || d.document_type as s, count(*) as n
        from _cf_doc d join _cf_pick p using (raw_signal_id) where p.n_countries > 1 group by 1) x),
    'no_evidence_by_source', (select coalesce(jsonb_object_agg(s, n), '{}'::jsonb) from (
        select d.source || '/' || d.document_type as s, count(*) as n
        from _cf_doc d where not exists (select 1 from _cf_pick p where p.raw_signal_id = d.raw_signal_id) group by 1) x)
  ) into v_report;
  return v_report;
end;
$$;

revoke all on function public.grm_fill_site_country(boolean) from public, anon, authenticated;
grant execute on function public.grm_fill_site_country(boolean) to service_role;

-- 국가 빈칸 계기: 공개 문서 중 country_key 가 빈 문서 수(유형별). completeness_daily.py 가 기준선과 비교한다.
create or replace function public.grm_country_blank_docs()
returns jsonb
language sql
stable
set search_path to 'public'
as $$
  with d as (
    select document_id, agency, document_type, max(coalesce(country_key, '')) as ck
    from findings
    where scope_status = 'ok' and review_status = 'accepted'
    group by 1, 2, 3)
  select jsonb_build_object(
    'total_docs', (select count(*) from d),
    'blank_docs', (select count(*) from d where ck = ''),
    'blank_by_type', (select coalesce(jsonb_object_agg(k, n), '{}'::jsonb) from (
        select agency || '/' || document_type as k, count(*) as n from d where ck = '' group by 1) x))
$$;
revoke all on function public.grm_country_blank_docs() from public, anon, authenticated;
grant execute on function public.grm_country_blank_docs() to service_role;

commit;

-- pg_cron(트랜잭션 밖): 매일 22:20 UTC.
select cron.schedule('grm-country-fill-daily', '20 22 * * *',
  $c$set statement_timeout = '120s'; select public.grm_fill_site_country(false)$c$);
