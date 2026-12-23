-- 202 업체 화면 '규제 이력'용 읽기 RPC — firm_event_timeline(p_firm_key) (2026-12-23 · 대표 승인 "넣어줘")
--
-- 화면(/findings/firm/?key=)이 이 업체의 사건을 **일어난 날 순서**로, **같은 실사의 483 과 판정을 한 묶음**으로,
-- **현재 걸린 수입경보까지** 보이게 한다. firm_event(178)은 그대로 비공개 데이터 층이다 — anon 은 이 함수 실행만 한다.
--
-- 이 파일은 가산 전용이다: 기존 표·함수를 바꾸지 않는다(색인 3개 + 보조 함수 1개 + 함수 1개).
--
-- ★화면 키와 사건 키는 다를 수 있다(화면 findings.firm_key ↔ 사건 grm_firm_event_key).
--   2026-12-23 실측: 483·경고서한 문서가 있는 화면 키 2,656개 중 238개가 사건 키와 문자 그대로 한 번도 같지 않다
--   (예: 'engeneic pty' ↔ 'engeneic'). 그래서 키를 문자 그대로 잇지 않고 **화면이 이미 가진 것에서 출발한다**:
--     화면 문서 = findings(firm_key ∈ grm_firm_group_keys(키), scope_status='ok')  — findings_firm_profile(105)의 문서 목록과 같은 조건
--     화면 실사 = fda_inspections.firm_key = 키                                     — fda_inspection_firm(063)과 같은 조건
--   → 그 사건들의 FEI·사건 키 → 나머지 사건. 이 방식으로 빠지는 화면 키는 0개(같은 날 실측).
--   국문·영문 화면은 같은 프로파일 RPC 를 쓰므로 문서 조건이 같다(영문은 문서 페이지 링크만 다르게 거른다 — firm.js).
--
-- 싣는 기준(화면에는 설명을 쓰지 않으므로 틀린 연결이 없어야 한다 — 애매하면 싣지 않는다):
--   실사·483   : match_basis = 'fei', FEI 가 위 FEI 집합에 있고, **사건 업체 키도 이 화면 사건 키 중 하나**일 때만.
--                (한 공장을 다른 회사가 넘겨받은 경우 옛 주인의 기록이 새 주인 화면에 붙지 않게.)
--   경고서한    : source_ref 가 화면 문서일 때만(= 화면 '공개 문서'와 같은 것).
--   수입경보    : 라이브 업체 페이지 표시(render.py firm_import_alerts)와 같은 규칙을 모두 통과할 때만 —
--                 ① 현재 등재(active)  ② 경보 업체명의 엄격 키(법인격 접미어 유지·동의어만 접음)가 화면 문서 업체명의
--                 엄격 키 중 하나와 같다  ③ 그 엄격 키가 현재 등재 경보에서 두 나라 이상에 있으면 뺀다.
--                 그리고 이 RPC 의 조건까지: 사건 키가 화면 사건 키 중 하나, 국가가 FEI 로 이어진 사건의 국가와 같음(빈 국가 제외),
--                 같은 이름·국가의 공장 중 이 화면 밖 FEI 가 없음. 해제된 경보는 싣지 않는다.
--                 등재 여부는 원장 import_alert_listing(매일 대조, last_seen)에서도 확인하고, 화면에는 '현재' 대신
--                 listed_as_of(원장이 마지막으로 확인한 날)를 적는다. 사이트 정적 스냅샷(web/data/import_alerts.json)은
--                 수동 갱신이라 더 늦을 수 있다 — 이 RPC 는 그 스냅샷을 읽지 않는다.
--   식약처 사건 : 이번 범위 밖(국내 업체는 이 화면에서 키가 다르다 — 별도 결정).
-- doc_public  : 그 문서의 지적이 사이트에 공개돼 있는가(findings_public_read 정책과 같은 조건). 화면은 이 값이 false 면
--               링크·펼치기 없이 사실 줄만 둔다. FEI 로 이어진 483 은 이 화면 문서 밖일 수 있어 필요하다.
-- same_inspection_as 는 "같은 실사"라는 뜻만 싣는다. 인과가 아니다.
--
-- 성능: firm_event 15,305행·11MB(2026-12-23). 사건 조회는 source_ref·fei·firm_key 색인으로 탄다.

create index if not exists firm_event_source_ref_idx on public.firm_event (source_ref);
create index if not exists firm_event_firm_key_idx   on public.firm_event (firm_key) where firm_key is not null;

-- 수입경보 엄격 키 — render.py import_alert_strict_key 와 같은 규칙(대문자·&→AND·영숫자 외 공백·선행 THE 제거·
-- LIMITED=LTD·PRIVATE=PVT·CORPORATION=CORP·INCORPORATED=INC·COMPANY=CO 만 접고 공백 없이 잇는다).
create or replace function public.grm_ia_strict_key(p text)
returns text
language sql
immutable
set search_path = public
as $$
  select coalesce(string_agg(
           case x.t when 'LIMITED' then 'LTD' when 'PRIVATE' then 'PVT' when 'CORPORATION' then 'CORP'
                    when 'INCORPORATED' then 'INC' when 'COMPANY' then 'CO' else x.t end,
           '' order by x.ord), '')
    from regexp_split_to_table(
           btrim(regexp_replace(
             replace(upper(normalize(replace(coalesce(p, ''), '&amp;', '&'), NFKC)), '&', ' AND '),
             '[^[:alnum:]]+', ' ', 'g')),
           ' ') with ordinality as x(t, ord)
   where x.t <> '' and not (x.ord = 1 and x.t = 'THE');
$$;

create index if not exists firm_event_ia_strict_key_idx
  on public.firm_event (public.grm_ia_strict_key(firm_name)) where event_kind = 'fda_import_alert';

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

-- 권한 — revoke 가 grant 보다 먼저. public 만 revoke 하면 anon 의 EXECUTE 가 남는다(046 사례) → 셋 다 명시.
revoke all on function public.grm_ia_strict_key(text) from public, anon, authenticated;
revoke all on function public.firm_event_timeline(text) from public, anon, authenticated;
grant execute on function public.firm_event_timeline(text) to anon, authenticated;
