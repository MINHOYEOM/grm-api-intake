-- 219 같은 공장의 다른 기관 기록 — 식약처 실사·EU/영국 부적합·수입경보를 FDA 공장 번호(FEI)에 잇는다
--     (2026-12-28 · ★미적용, 대표 승인 뒤)
--
-- 왜: 업체 화면은 업체 이름 키로 기록을 모은다. 식약처가 해외 공장을 실사한 기록은 그 키로 이어지지 않아(지적이 없는
--   실사는 findings 에 행이 없다) FDA 쪽 화면에서 보이지 않았다. 예: 그리스 Pharmathen Sapes 는 식약처 실사(지적 없음)
--   한 달 뒤 FDA 실사가 OAI 였는데 두 기록이 한 화면에 없었다.
-- 무엇: 표 firm_site_link(기록 ↔ FEI)와 읽기 함수 firm_site_records(FEI 목록). findings·firm_event·firm_alias 는 바꾸지 않는다.
--   잇는 규칙은 저장소의 firm_site_match.py(이름만 같은 것은 잇지 않는다: 주소·우편번호·도시까지 맞을 때만), 일일 실행은
--   firm_site_link.py(grm-kg-link.yml). 후보는 표에 넣지 않는다.
-- 근거 두 단계: 번지·우편번호까지 맞은 것과 이름+도시까지만 맞은 것(*_city)을 나눠 적고, 읽기 함수는 앞의 것만 돌려준다.
--
-- 적용 뒤: GitHub Actions 'GRM KG Link' 를 한 번 돌리거나 python firm_site_link.py --apply
-- 되돌리기: web/migrations/rollback/219_firm_site_link_down.sql (화면은 404 면 종전 그대로)

create table if not exists public.firm_site_link (
  source_ref   text not null,      -- raw_signal_id, 수입경보는 firm_event.source_ref 와 같은 '경보번호|업체키'
  fei          text not null check (fei ~ '^([0-9]{7}|[0-9]{10})$'),
  kind         text not null check (kind in ('mfds_gmp_inspection', 'eu_ncr', 'uk_ncr', 'fda_import_alert')),
  basis        text not null check (basis in ('name_address', 'name_zip', 'by_hand_address', 'name_city', 'by_hand_city')),
  evidence     text not null default '',
  only_site    boolean not null default true,   -- 그 기록에 적힌 공장이 이것 하나인가(수입경보는 여러 곳일 수 있다)
  refreshed_at timestamptz not null default now(),
  primary key (source_ref, fei)
);
create index if not exists firm_site_link_fei_idx on public.firm_site_link (fei);
alter table public.firm_site_link enable row level security;
revoke all on table public.firm_site_link from public, anon, authenticated;

-- (A) 견줄 자료만 잘라 준다 — 원문(raw_json)을 통째로 내려받지 않는다. id 순으로 나눠 읽는다.
create or replace function public.grm_firm_site_inputs(p_part text, p_after text default '', p_limit integer default 300)
returns jsonb
language plpgsql
stable
set search_path = public
as $$
declare
  v jsonb;
  n integer := least(greatest(coalesce(p_limit, 300), 1), 1000);
begin
  if p_part in ('mfds', 'ncr') then
    select jsonb_agg(jsonb_build_object('id', x.id, 'source', x.source, 'n', coalesce(x.j ->> 'manufacturer', x.j ->> 'site_name'),
             'a', concat_ws(' , ', coalesce(x.j ->> 'address', x.j ->> 'site_address'), nullif(x.j ->> 'city', ''), nullif(x.j ->> 'postcode', '')),
             'c', x.j ->> 'country') order by x.id) into v
      from (select r.raw_signal_id as id, r.source, r.raw_json::jsonb as j from public.raw_signals r
             where r.source_kind = case p_part when 'mfds' then 'gmp-inspection' else 'gmp-non-compliance' end
               and (p_part <> 'mfds' or r.source = 'MFDS')
               and r.raw_signal_id > p_after order by r.raw_signal_id limit n) x;
  elsif p_part = 'alert' then
    select jsonb_agg(jsonb_build_object('id', x.id, 'n', x.firm_name, 'a', coalesce(x.addresses::text, x.address), 'c', x.country) order by x.id) into v
      from (select l.alert_no || '|' || l.firm_key as id, l.* from public.import_alert_listing l
             where l.active and l.alert_no || '|' || l.firm_key > p_after order by 1 limit n) x;
  elsif p_part = 'inspection' then
    select jsonb_agg(to_jsonb(x) order by x.id) into v
      from (select i.fei_number as id, array_agg(distinct i.legal_name) as n, array_agg(distinct i.city) as city,
                   array_agg(distinct i.country_key) as c,
                   array_agg(distinct left(i.zip_code, 5)) filter (where i.country_key = 'US' and i.zip_code <> '') as z
              from public.fda_inspections i where i.fei_number > p_after group by i.fei_number order by i.fei_number limit n) x;
  elsif p_part = 'f483' then       -- 미국 공장은 실사 자료의 우편번호로 견주므로 해외만
    select jsonb_agg(jsonb_build_object('id', x.id, 'fei', x.j ->> 'fei_number', 'n', x.j ->> 'firm', 'c', x.j ->> 'country',
             'b', left(x.j ->> 'fda483_body_full', 1100)) order by x.id) into v
      from (select r.raw_signal_id as id, r.raw_json::jsonb as j from public.raw_signals r
             where r.source = 'FDA 483' and r.site_country not in ('United States', 'US', 'USA')
               and r.raw_signal_id > p_after order by r.raw_signal_id limit n) x;
  elsif p_part = 'letter' then
    select jsonb_agg(jsonb_build_object('id', x.id, 'fei', x.fei, 'n', x.n, 'c', x.c,
             'b', left(x.t, 350) || ' ' || case when strpos(x.t, 'FEI') > 0 then substr(x.t, greatest(strpos(x.t, 'FEI') - 200, 1), 500) else '' end)
             order by x.id) into v
      from (select d.*, regexp_replace(coalesce(r.raw_json::jsonb ->> 'wl_body_full', ''), '\s+', ' ', 'g') as t
              from (select f.raw_signal_id as id, max(f.fei) as fei, min(f.firm_name) as n, max(f.country_key) as c
                      from public.findings f
                     where f.source = 'FDA Warning Letter' and f.country_key <> 'US' and f.raw_signal_id > p_after
                     group by f.raw_signal_id having count(f.fei) > 0 order by f.raw_signal_id limit n) d
              join public.raw_signals r on r.raw_signal_id = d.id) x;
  else
    raise exception '모르는 자료: %', p_part;
  end if;
  return coalesce(v, '[]'::jsonb);
end;
$$;
revoke all on function public.grm_firm_site_inputs(text, text, integer) from public, anon, authenticated;

-- (B) 결과 넣기 — 기본은 미리보기(쓰기 0). 새 결과가 직전의 절반 미만이면 쓰지 않는다(원천이 덜 온 날).
create or replace function public.grm_apply_firm_site_links(p_rows jsonb, p_dry_run boolean default true)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_new  integer := coalesce(jsonb_array_length(p_rows), 0);
  v_old  integer;
  v_skip boolean;
begin
  select count(*) into v_old from public.firm_site_link;
  v_skip := v_new < v_old * 0.5;
  if not p_dry_run and not v_skip then
    delete from public.firm_site_link t
     where not exists (select 1 from jsonb_to_recordset(p_rows) as n(source_ref text, fei text)
                        where n.source_ref = t.source_ref and n.fei = t.fei);
    insert into public.firm_site_link as t (source_ref, fei, kind, basis, evidence, only_site)
    select n.source_ref, n.fei, n.kind, n.basis, coalesce(n.evidence, ''), coalesce(n.only_site, true)
      from jsonb_to_recordset(p_rows) as n(source_ref text, fei text, kind text, basis text, evidence text, only_site boolean)
    on conflict (source_ref, fei) do update
      set kind = excluded.kind, basis = excluded.basis, evidence = excluded.evidence, only_site = excluded.only_site, refreshed_at = now()
      where (t.kind, t.basis, t.evidence, t.only_site) is distinct from (excluded.kind, excluded.basis, excluded.evidence, excluded.only_site);
  end if;
  return jsonb_build_object('dry_run', p_dry_run, 'rows', v_new, 'rows_before', v_old, 'skipped', v_skip);
end;
$$;
revoke all on function public.grm_apply_firm_site_links(jsonb, boolean) from public, anon, authenticated;

-- (C) 화면이 읽는 함수 — 화면에 이미 있는 FEI 들의 다른 기관 기록. 업체 키를 쓰지 않으므로 묶음·나누기와 부딪히지 않는다.
--   식약처 실사: 공개 목록에 있는 사실만(실사일·공개일·첨부 PDF·지적 유무). 공개 지적이 있으면 펼칠 문서(doc)를 함께 준다.
--   EU·영국 부적합: 공개 지적이 있는 문서만. 수입경보: 지금 등재 중인 것만.
create or replace function public.firm_site_records(p_feis text[])
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with l as (
    select s.* from public.firm_site_link s
     where s.fei = any((select array_agg(x) from (select distinct x from unnest(p_feis) x where x ~ '^[0-9]{7,10}$' limit 100) q)::text[])
       and s.basis in ('name_address', 'name_zip', 'by_hand_address')   -- 이름+도시까지만 맞은 것은 화면에 내지 않는다
     order by s.source_ref limit 200
  ),
  d as (
    select l.source_ref, min(f.published_date) as published_on, count(*) as cnt
      from l join public.findings f on f.raw_signal_id = l.source_ref
     where f.scope_status = 'ok' and f.review_status <> 'rejected' and (f.finding_text_ko <> '' or f.finding_language = 'KO')
     group by l.source_ref
  ),
  r as (
    select l.source_ref, l.fei, l.kind, l.only_site, g.source, g.published_date, g.raw_json::jsonb as j, d.published_on, d.cnt
      from l join public.raw_signals g on g.raw_signal_id = l.source_ref left join d on d.source_ref = l.source_ref
     where l.kind <> 'fda_import_alert'
  ),
  -- 식약처 결과서 표가 다음 쪽으로 넘어가면 저장된 지적이 실제보다 적다. 표를 읽었고(extracted) 결과서에 적힌
  -- 총 건수('중요 2건, 기타 11건'), 그게 없으면 줄마다 적힌 조치 결과 수와 같을 때만 건수를 준다. 아니면 비운다.
  k as (
    select r.source_ref, r.fei, r.kind <> 'mfds_gmp_inspection' or (
             coalesce(r.j ->> 'gmp_deficiency_table_status', '') = 'extracted'
             and r.cnt = coalesce(
               (select sum(z[2]::int) from regexp_matches(coalesce(r.j ->> 'attachment_text', ''), '(중대|중요|경미|기타)\s*[:：]?\s*([0-9]{1,3})\s*건', 'g') z),
               regexp_count(coalesce(r.j ->> 'attachment_text', ''), '보완\s*완료|타당성\s*인정'))) as sure
      from r where r.cnt > 0
  ),
  o as (
    select r.fei, r.source_ref, coalesce(nullif(r.j ->> 'inspection_end', ''), nullif(r.j ->> 'inspection_end_date', ''), r.published_date) as at,
           jsonb_build_object(
             'kind', r.kind, 'fei', r.fei, 'source_ref', r.source_ref, 'only_site', r.only_site,
             'at', coalesce(nullif(r.j ->> 'inspection_end', ''), nullif(r.j ->> 'inspection_end_date', ''), r.published_date),
             'inspected_on', coalesce(nullif(r.j ->> 'inspection_end', ''), nullif(r.j ->> 'inspection_end_date', '')),
             'published_on', coalesce(nullif(r.j ->> 'registered_date', ''), nullif(r.j ->> 'issue_date', ''), r.published_date),
             'name', coalesce(r.j ->> 'manufacturer', r.j ->> 'site_name'),
             -- 수집기의 none 은 '지적(보완)사항 없음'과 '평가 결과: 적합' 둘을 함께 담는다(12-28 운영 221·159건).
             -- 결과서에 적힌 말대로 가른다: 앞의 것만 no_findings, 나머지 none 은 passed('적합').
             'no_findings', case when r.kind = 'mfds_gmp_inspection' then
                 coalesce(r.j ->> 'attachment_deficiency_assessment', '') = 'none' and coalesce(r.j ->> 'attachment_text', '') ~ '(지적|보완)\s*(\(?보완\)?)?\s*사항\s*(\(Deficiencies\))?\s*없음' end,
             'passed', case when r.kind = 'mfds_gmp_inspection' then
                 coalesce(r.j ->> 'attachment_deficiency_assessment', '') = 'none' and coalesce(r.j ->> 'attachment_text', '') !~ '(지적|보완)\s*(\(?보완\)?)?\s*사항\s*(\(Deficiencies\))?\s*없음'
                 and coalesce(r.j ->> 'attachment_text', '') ~ '적합'
                 and coalesce(r.j ->> 'attachment_text', '') !~ '[부불]\s*적\s*합|적\s*합\s*하지' end,   -- '부적합'이 none 으로 잘못 분류돼도 '적합'이라 하지 않는다
             'pdf', case when r.j ->> 'download_url' like 'https://nedrug.mfds.go.kr/%' then r.j ->> 'download_url' end,
             'doc', case when r.cnt > 0 then jsonb_build_object('raw_signal_id', r.source_ref, 'published_date', r.published_on,
                                                                'source', r.source, 'obs_cnt', case when k.sure then r.cnt end, 'public_obs_cnt', r.cnt) end) as v
      from r left join k on k.source_ref = r.source_ref and k.fei = r.fei where r.kind = 'mfds_gmp_inspection' or r.cnt > 0
    union all
    select l.fei, l.source_ref, coalesce(a.firm_published::text, a.first_seen::text),
           jsonb_build_object(
             'kind', l.kind, 'fei', l.fei, 'source_ref', l.source_ref, 'only_site', l.only_site,
             'at', coalesce(a.firm_published::text, a.first_seen::text), 'published_on', coalesce(a.firm_published::text, a.first_seen::text),
             'name', a.firm_name, 'alert_no', a.alert_no, 'active', a.active, 'listed_as_of', a.last_seen)
      from l join public.import_alert_listing a on l.kind = 'fda_import_alert' and a.active
        and a.alert_no = split_part(l.source_ref, '|', 1) and a.firm_key = substr(l.source_ref, char_length(split_part(l.source_ref, '|', 1)) + 2)
  )
  select jsonb_build_object('records', coalesce(jsonb_agg(o.v order by o.at desc nulls last, o.source_ref, o.fei), '[]'::jsonb)) from o;
$$;
revoke all on function public.firm_site_records(text[]) from public, anon, authenticated;
grant execute on function public.firm_site_records(text[]) to anon, authenticated;

do $$ begin
  if exists (select 1 from pg_roles where rolname = 'service_role') then
    grant select on table public.firm_site_link to service_role;
    grant insert, update, delete on table public.firm_site_link to service_role;
    grant execute on function public.grm_firm_site_inputs(text, text, integer) to service_role;
    grant execute on function public.grm_apply_firm_site_links(jsonb, boolean) to service_role;
  end if;
end $$;
