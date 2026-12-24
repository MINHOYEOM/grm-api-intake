-- 211 되돌리기 (운영 적용 뒤 문제가 생겼을 때만, 적용 담당이 실행한다)
-- 읽기 함수를 202 본문으로 돌리고, 211 이 만든 예약·함수·표를 지운다. 원천 표는 211 이 바꾸지 않았다.
-- 화면(firm.js)은 'doc' 키가 없으면 종전대로 돈다 — 화면을 먼저 되돌릴 필요는 없다.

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
  picked as (
    select e.* from public.firm_event e
     where e.event_kind in ('fda_inspection', 'fda_483')
       and e.match_basis = 'fei' and e.fei in (select fei from feis)
       and e.firm_key in (select firm_key from ekeys)
    union
    select e.* from public.firm_event e
     where e.event_kind = 'fda_warning_letter' and e.source_ref in (select ref from page_docs)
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
               'site', (
                 select jsonb_build_object('name', s.legal_name, 'city', s.city, 'state', s.state, 'country', s.country_name)
                   from public.fda_inspections s
                  where p.match_basis = 'fei' and s.fei_number = p.fei
                  order by (s.inspection_id::text = p.source_ref) desc, s.inspection_end_date desc nulls last
                  limit 1
               )
             ) order by coalesce(p.occurred_on, p.event_date) desc nulls last, p.event_id)
        from (select * from picked order by coalesce(occurred_on, event_date) desc nulls last limit 300) p
    ), '[]'::jsonb)
  );
$$;

revoke all on function public.firm_event_timeline(text) from public, anon, authenticated;
grant execute on function public.firm_event_timeline(text) to anon, authenticated;

select cron.unschedule('grm-firm-event-wl-link-daily') where exists (select 1 from cron.job where jobname = 'grm-firm-event-wl-link-daily');
drop function if exists public.grm_refresh_firm_event_wl_link(boolean);
drop function if exists public.grm_firm_event_wl_links();
drop table if exists public.firm_event_wl_link;
drop function if exists public.grm_firm_name_parts(text);
drop function if exists public.grm_wl_states_inspection(text, date);
drop function if exists public.grm_wl_recipient_fei(text);

commit;
