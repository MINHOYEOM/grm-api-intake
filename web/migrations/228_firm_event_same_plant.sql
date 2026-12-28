-- [228 2026-12-28] 업체 화면 — 시설번호(FEI)가 같으면 같은 공장이므로 FDA 실사를 모두 보인다.
--
-- 종전에는 시설번호가 같아도 이름 키까지 같은 실사만 실어, 지적 문서와 실사 자료의 이름이 다르면(철자 차이·주인 바뀜)
-- 실사가 통째로 빠졌다. 바뀐 것은 읽기 함수 firm_event_timeline 하나이고, 211 본문에 [228] 표시 네 곳만 더했다.
--   * 실사만 넓힌다. 483·경고서한·수입경보가 실리는 조건은 그대로다.
--   * 응답에 'names'(화면 문서의 업체 이름들)와 사건별 'other_name' 이 는다. 기존 키는 그대로다.
--   * FDA 실사 자료의 legal_name 은 실사 당시가 아니라 **지금 등록된 이름**이다 → 화면은 'FDA 등록 이름'으로 적는다.
--   * firm_alias 는 건드리지 않는다(검색·묶음이 함께 바뀐다).
-- 표·예약·데이터 변경 없음. 211 이 먼저 적용돼 있어야 한다.
-- 되돌리기: web/migrations/rollback/228_firm_event_same_plant_down.sql
-- 상태: 미적용 — 대표 승인 뒤 적용 담당이 실행한다.

begin;

create or replace function public.firm_event_timeline(p_firm_key text)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with k as (
    -- 빈 키·200자 넘는 키(실측 최장 155자)는 빈 결과.
    select case when char_length(btrim(coalesce(p_firm_key, ''))) between 1 and 200
                then btrim(p_firm_key) else '' end as key
  ),
  page_rows as (
    select distinct f.raw_signal_id as ref, f.firm_name
      from public.findings f, k
     where k.key <> ''
       and f.firm_key = any(public.grm_firm_group_keys(k.key))
       -- 방문자가 읽을 수 있는 행만(findings_public_read 정책과 같은 세 조건). 이 함수는
       -- security definer 라 정책을 거치지 않으므로, 반려·미번역 행만 있는 문서가 이력의
       -- 닻이 되지 않게 여기서 같은 조건을 건다.
       and f.scope_status = 'ok' and f.review_status <> 'rejected'
       and (f.finding_text_ko <> '' or f.finding_language = 'KO')
       and f.raw_signal_id is not null
  ),
  page_docs as (select distinct ref from page_rows),
  page_names as (
    select distinct public.grm_ia_strict_key(firm_name) as sk from page_rows
     where public.grm_ia_strict_key(firm_name) <> ''
  ),
  page_insp as (
    select i.inspection_id::text as ref, i.fei_number as fei
      from public.fda_inspections i, k
     where k.key <> '' and i.firm_key = k.key
  ),
  anchor as (
    select e.* from public.firm_event e where e.source_ref in (select ref from page_docs)
    union
    select e.* from public.firm_event e
     where e.event_kind = 'fda_inspection' and e.source_ref in (select ref from page_insp)
  ),
  feis as (
    select fei from anchor where match_basis = 'fei' and coalesce(fei, '') <> ''
    union
    select fei from page_insp where coalesce(fei, '') <> ''
  ),
  same_plant as (
    -- [228] 등록 이름이 달라도 실사를 모두 보일 시설번호. 문서에 적힌 번호가 다른 공장의 것이면 넓히지 않는다:
    --   ① 문서와 FDA 실사 자료의 나라가 다르고 이름 첫 낱말도 다르다
    --      (중국 대학 시험기관의 경고서한에 적힌 번호가 실사 자료에서는 미국 시험소의 것)
    --   ② 저장된 번호가 483 원문과 다른 문서 두 건(2026-12-28 원문 확인). 저장값을 바로잡으면 빼도 된다.
    --      rawsig-8867b417…: 원문 3006072852, 저장된 3008563008 은 다른 회사(노스캐롤라이나) 공장
    --      rawsig-a63800a9…: 원문 3010813678, 저장된 2243092 는 다른 회사(뉴저지) 공장
    select fei from page_insp where coalesce(fei, '') <> ''
    union
    select a.fei from anchor a
     where a.match_basis = 'fei' and coalesce(a.fei, '') <> ''
       and a.source_ref not in ('rawsig-8867b417bdd44afb3eea0171', 'rawsig-a63800a99116c97a768b093e')
       and not exists (
         select 1 from public.fda_inspections i
          where i.fei_number = a.fei
            and coalesce(a.country_key, '') <> '' and coalesce(i.country_key, '') <> ''
            and i.country_key <> a.country_key
            and split_part(lower(i.legal_name), ' ', 1) <> split_part(lower(coalesce(a.firm_name, '')), ' ', 1)
       )
  ),
  ekeys as (
    select distinct firm_key from anchor where firm_key is not null and firm_key <> ''
  ),
  countries as (
    select distinct e.country_key from public.firm_event e
     where e.match_basis = 'fei' and e.fei in (select fei from feis) and coalesce(e.country_key, '') <> ''
  ),
  ia_cand as (
    -- 이 화면 사건 키의 현재 등재 경보만 후보로(firm_key 색인).
    select e.*, public.grm_ia_strict_key(e.firm_name) as sk
      from public.firm_event e
     where e.event_kind = 'fda_import_alert'
       and e.firm_key in (select firm_key from ekeys)
       and (e.detail ->> 'active') = 'true'
       -- 원장(import_alert_listing, 매일 대조)에서도 지금 등재 중이어야 한다(기본 키 조회).
       and exists (
         select 1 from public.import_alert_listing l
          where l.alert_no = (e.detail ->> 'alert_no')
            and l.firm_key = substr(e.source_ref, char_length(e.detail ->> 'alert_no') + 2)
            and l.active
       )
  ),
  linked as (
    -- [211] 이 화면의 공개 483 과 같은 실사로 이어진 경고서한(받는 회사 이름이 달라 화면 문서에 없던 것). 공개 서한만.
    select distinct w.source_ref as ref
      from public.firm_event_wl_link l
      join public.firm_event w on w.event_id = l.wl_event_id
     where l.event_483_id in (select event_id from anchor where event_kind = 'fda_483')
       and w.source_ref not in (select ref from page_docs)
       and exists (
         select 1 from public.findings g
          where g.raw_signal_id = w.source_ref
            and g.scope_status = 'ok' and g.review_status <> 'rejected'
            and (g.finding_text_ko <> '' or g.finding_language = 'KO')
       )
  ),
  picked as (
    select e.* from public.firm_event e
     where e.event_kind in ('fda_inspection', 'fda_483')
       and e.match_basis = 'fei' and e.fei in (select fei from feis)
       -- [228] 실사는 시설번호만 같으면 싣는다. 483 은 종전대로 이름 키까지 같은 것만.
       and (e.firm_key in (select firm_key from ekeys)
            or (e.event_kind = 'fda_inspection' and e.fei in (select fei from same_plant)))
    union
    select e.* from public.firm_event e
     where e.event_kind = 'fda_warning_letter'
       and (e.source_ref in (select ref from page_docs) or e.source_ref in (select ref from linked))
    union
    select e.event_id, e.event_kind, e.event_date, e.occurred_on, e.date_basis, e.entity_key, e.fei, e.firm_key,
           e.firm_name, e.country_key, e.match_basis, e.source_ref, e.doc_id, e.verdict, e.center_group,
           e.related_event_id, e.detail, e.refreshed_at
      from ia_cand e
     where e.sk in (select sk from page_names)
       -- 같은 엄격 키가 현재 등재 경보에서 다른 나라에도 있으면 뺀다(라이브 규칙 ③). 표 전체가 아니라
       -- firm_event_ia_strict_key_idx 로 그 키만 본다(엄격 키가 같아도 사건 키가 다른 경우가 있어 사건 키로 좁히지 않는다).
       and not exists (
         select 1 from public.firm_event m
          where m.event_kind = 'fda_import_alert' and (m.detail ->> 'active') = 'true'
            and public.grm_ia_strict_key(m.firm_name) = e.sk
            and m.country_key is distinct from e.country_key
       )
       and coalesce(e.country_key, '') <> ''
       and e.country_key in (select country_key from countries)
       -- 같은 이름·국가의 공장 중 이 화면 밖 공장이 하나라도 있으면 어느 공장인지 모른다 → 뺀다.
       and not exists (
         select 1 from public.firm_event o
          where o.firm_key = e.firm_key and o.country_key = e.country_key
            and o.match_basis = 'fei' and coalesce(o.fei, '') <> ''
            and o.fei not in (select fei from feis)
       )
  )
  select jsonb_build_object(
    'firm_key', (select key from k),
    'sites', (select count(distinct fei) from picked where match_basis = 'fei' and coalesce(fei, '') <> ''),
    -- [228] 이 화면 문서에 적힌 업체 이름들 — 화면이 실사 자료의 등록 이름과 견준다.
    'names', coalesce((select jsonb_agg(distinct firm_name) from page_rows where coalesce(firm_name, '') <> ''), '[]'::jsonb),
    'events', coalesce((
      select jsonb_agg(jsonb_build_object(
               'event_id', p.event_id,
               'kind', p.event_kind,
               'at', coalesce(p.occurred_on, p.event_date),
               'published_on', p.event_date,
               'occurred_on', p.occurred_on,
               'fei', case when p.match_basis = 'fei' then p.fei end,
               'verdict', p.verdict,
               'same_inspection_as', p.related_event_id,
               'source_ref', p.source_ref,
               -- [228] 시설번호로만 이어진 실사(이름 키가 다르다).
               'other_name', case when p.event_kind = 'fda_inspection'
                                  then not coalesce(p.firm_key in (select firm_key from ekeys), false) end,
               'alert_no', p.detail ->> 'alert_no',
               'active', (p.detail ->> 'active')::boolean,
               -- 수입경보: 원장에서 이 경보가 마지막으로 확인된 날. 화면은 '현재' 대신 이 날짜로 적는다.
               'listed_as_of', case when p.event_kind = 'fda_import_alert' then (
                   select l.last_seen from public.import_alert_listing l
                    where l.alert_no = (p.detail ->> 'alert_no')
                      and l.firm_key = substr(p.source_ref, char_length(p.detail ->> 'alert_no') + 2)
                 ) end,
               'doc_public', case when p.event_kind in ('fda_483', 'fda_warning_letter') then exists (
                   select 1 from public.findings g
                    where g.raw_signal_id = p.source_ref
                      and g.scope_status = 'ok' and g.review_status <> 'rejected'
                      and (g.finding_text_ko <> '' or g.finding_language = 'KO')
                 ) end,
               -- [211] 이어진 서한만: 화면 문서 목록에 없으므로 펼칠 문서를 함께 준다(지적 수 = 공개 지적).
               'doc', case when p.source_ref in (select ref from linked) then (
                   select jsonb_build_object('raw_signal_id', p.source_ref, 'published_date', p.event_date,
                                             'source', 'FDA Warning Letter', 'obs_cnt', count(*), 'public_obs_cnt', count(*))
                     from public.findings g
                    where g.raw_signal_id = p.source_ref
                      and g.scope_status = 'ok' and g.review_status <> 'rejected'
                      and (g.finding_text_ko <> '' or g.finding_language = 'KO')
                 ) end,
               'site', case when p.source_ref in (select ref from linked) then jsonb_build_object('name', p.firm_name) else (
                 select jsonb_build_object('name', s.legal_name, 'city', s.city, 'state', s.state, 'country', s.country_name)
                   from public.fda_inspections s
                  where p.match_basis = 'fei' and s.fei_number = p.fei
                  order by (s.inspection_id::text = p.source_ref) desc, s.inspection_end_date desc nulls last
                  limit 1
               ) end
             ) order by coalesce(p.occurred_on, p.event_date) desc nulls last, p.event_id)
        from (select * from picked order by coalesce(occurred_on, event_date) desc nulls last limit 300) p
    ), '[]'::jsonb)
  );
$$;

revoke all on function public.firm_event_timeline(text) from public, anon, authenticated;
grant execute on function public.firm_event_timeline(text) to anon, authenticated;

notify pgrst, 'reload schema';

commit;
