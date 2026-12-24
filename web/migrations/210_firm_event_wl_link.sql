-- 210 업체 화면 '규제 이력' — 483 뒤의 경고서한이 회사 이름이 달라 끊기던 곳을 잇는다 (2026-12-24 · ★미적용, 대표 승인 뒤)
--
-- 왜: 202 는 경고서한을 **이름 키가 같은 화면 문서**일 때만 싣는다. 그래서 483 은 Mylan Laboratories, 그 실사의 경고서한은
--   Viatris 앞으로 나온 경우나 483 은 'X LLC', 서한은 'X LLC dba Y' 인 경우에 483 화면에서 서한이 보이지 않았다.
-- 무엇: 서한과 483 을 잇는 표 firm_event_wl_link 를 하루 한 번 만들고, 202 의 읽기 함수가 그 표로 이어진 공개 서한도 싣는다.
--   findings·firm_event·firm_alias 는 바꾸지 않는다(업체 키·주소·묶음 그대로). 이름이 비슷하다는 것만으로는 잇지 않는다.
--
-- 잇는 근거(basis) — 하나를 만족해야 하고, 서한 날짜는 실사 종료일보다 앞설 수 없다:
--   fei_date   : 서한을 받은 공장의 FEI = 483 의 FEI, 서한에 적힌 실사 날짜(또는 483 발부일) = 483 의 실사 종료일. 3년 안.
--   fei_latest : FEI 가 같고 서한에는 실사 날짜 문장이 없음(저장 본문에 머리말이 빠진 서한). 그 FEI 에서 서한 날짜까지의
--                공개 실사·483 중 **가장 늦은 실사**가 이 483 이고 1년 안. 뒤에 다른 실사가 있으면 어느 실사의 서한인지
--                모르므로 잇지 않는다(공장을 넘겨받은 새 주인의 서한이 옛 주인의 옛 483 에 붙지 않는 까닭).
--   date_name  : 서한에 적힌 실사 날짜 = 483 의 실사 종료일이고, 상호(법인명 또는 dba 이름) 하나가 법인 접미어만 떼면
--                **글자 그대로 같다**. 3년 안. 서한의 FEI 를 알면 483 과 달라선 안 된다. 같은 날짜·상호인 FEI 가 둘이면 잇지 않는다.
-- 공장 FEI 는 받는 회사 것만 읽는다: 회신 안내 문장("Identify your response with FEI …") 또는 "your … facility, 이름, FEI …".
--   두 문장이 어긋나거나 다른 공장·위탁 제조소 FEI 만 적힌 서한은 비운다.
--
-- 적용 뒤: select public.grm_refresh_firm_event_wl_link(false);  한 번. 이후 매일 07:34 KST(firm_event 갱신 07:30 뒤).
-- 되돌리기: web/migrations/rollback/210_firm_event_wl_link_down.sql

-- (A) 서한에서 읽는 것 ------------------------------------------------------------------------------
-- 정규식의 첫 반복을 모두 최소 일치로 둔다 — PostgreSQL 은 첫 반복의 성격이 식 전체를 정하므로, 섞으면 가장 먼 FEI 를 집는다.
create or replace function public.grm_wl_recipient_fei(p_text text)
returns text
language sql
immutable
set search_path = public
as $$
  select case
           when cardinality(x.r) = 1 and (x.o is null or x.o = x.r) and x.r[1] ~ '^([0-9]{7}|[0-9]{10})$' then x.r[1]
           when x.r is null and cardinality(x.o) = 1 and x.a = x.o and x.o[1] ~ '^([0-9]{7}|[0-9]{10})$' then x.o[1]
         end
    from (select
      (select array_agg(distinct m[1]) from regexp_matches(coalesce(p_text, ''),
         '(?:[Ii]dentify your|should refer to|[Rr]efer to)[^.]{0,120}?FEI\)?[\s:#]*(?:number|no\.?)?[\s:#]*([0-9]{7,10})\y', 'g') m) as r,
      (select array_agg(distinct m[1]) from regexp_matches(coalesce(p_text, ''),
         '\y[Yy]our (?:[a-z-]+ ){0,4}?(?:facility|establishment|firm), [^;]{0,110}?FEI\)?[\s:#]*(?:number|no\.?)?[\s:#]*([0-9]{7,10})\y', 'g') m) as o,
      (select array_agg(distinct m[1]) from regexp_matches(coalesce(p_text, ''),
         'FEI\)?[\s:#]*(?:number|no\.?)?[\s:#]*([0-9]{7,10})\y', 'g') m) as a
    ) x;
$$;
revoke all on function public.grm_wl_recipient_fei(text) from public, anon, authenticated;

-- 서한이 이 날을 실사 종료일(또는 483 발부일)로 적었는가. 날짜를 뽑아 추측하지 않고, 483 의 날짜가 그 문장에 있는지만 본다.
create or replace function public.grm_wl_states_inspection(p_text text, p_day date)
returns boolean
language sql
immutable
set search_path = public
as $$
  select coalesce(
       p_text ~ ('FDA[ -]?483[^.]{0,80} on ' || to_char(p_day, 'FMMonth FMDD') || ',? ' || to_char(p_day, 'YYYY') || '\y')
    or p_text ~ ('nspect.{0,250} (?:on|to|through|and|-|–) ' || to_char(p_day, 'FMMonth FMDD') || ',? ' || to_char(p_day, 'YYYY') || '\y')
    or p_text ~ ('nspect.{0,250} ' || to_char(p_day, 'FMMonth') || ' [0-9]{1,2}(?:, [0-9]{4},?)? ?(?:to|through|and|-|–) ?'
                 || to_char(p_day, 'FMDD') || ',? ' || to_char(p_day, 'YYYY') || '\y'), false);
$$;
revoke all on function public.grm_wl_states_inspection(text, date) from public, anon, authenticated;

-- 상호 조각: 'A LLC dba B' → {a, b}. 법인 접미어·문장부호만 떼고, 다섯 글자 미만은 버린다.
create or replace function public.grm_firm_name_parts(p_name text)
returns text[]
language sql
immutable
set search_path = public
as $$
  select coalesce(array_agg(distinct q.v) filter (where char_length(q.v) >= 5), '{}'::text[])
    from (
      select btrim(regexp_replace(regexp_replace(
               regexp_replace(replace(s, '&', ' and '), '[^a-z0-9 ]+', '', 'g'),
               '\y(inc|llc|ltd|co|corp|corporation|company|limited|lp|llp|pllc|pvt|private|incorporated|plc|pc|the)\y', '', 'g'),
               '\s+', ' ', 'g')) as v
        from regexp_split_to_table(
               lower(replace(replace(replace(coalesce(p_name, ''), '&amp;', '&'), '&#039;', ''''), '&quot;', ' ')),
               '\yd\.?b\.?a\y|\ydoing business as\y|[/()]') as s
    ) q;
$$;
revoke all on function public.grm_firm_name_parts(text) from public, anon, authenticated;

-- (B) 잇는 표 -----------------------------------------------------------------------------------------
create table if not exists public.firm_event_wl_link (
  wl_event_id  text not null,
  event_483_id text not null,
  basis        text not null check (basis in ('fei_date', 'fei_latest', 'date_name')),
  inspected_on date not null,
  letter_date  date not null,
  refreshed_at timestamptz not null default now(),
  primary key (event_483_id, wl_event_id)
);
alter table public.firm_event_wl_link enable row level security;
revoke all on table public.firm_event_wl_link from public, anon, authenticated;

create or replace function public.grm_firm_event_wl_links()
returns table (wl_event_id text, event_483_id text, basis text, inspected_on date, letter_date date)
language sql
stable
set search_path = public
as $$
  with raw as materialized (
    select e.event_id, e.event_date, e.firm_name, e.match_basis, e.fei as own_fei,
           r.raw_json::jsonb ->> 'letter_date' as ld,
           regexp_replace(coalesce(r.raw_json::jsonb ->> 'wl_body_full', r.raw_json::jsonb ->> 'wl_body_excerpt', ''), '\s+', ' ', 'g') as body
      from public.firm_event e
      join public.raw_signals r on r.raw_signal_id = e.source_ref
     where e.event_kind = 'fda_warning_letter'
  ),
  wl as materialized (
    select w.event_id, w.body, w.firm_name,
           case when w.ld ~ '^[0-9]{2}/[0-9]{2}/[0-9]{4}$' then to_date(w.ld, 'MM/DD/YYYY') else w.event_date end as d,
           case when w.match_basis = 'fei' then w.own_fei else public.grm_wl_recipient_fei(w.body) end as fei,
           public.grm_firm_name_parts(w.firm_name) as parts
      from raw w
  ),
  f as materialized (
    select e.event_id, e.fei, e.occurred_on as d, public.grm_firm_name_parts(e.firm_name) as parts
      from public.firm_event e
     where e.event_kind = 'fda_483' and e.match_basis = 'fei' and e.occurred_on is not null
  ),
  visits as materialized (
    select distinct e.fei, coalesce(e.occurred_on, e.event_date) as d
      from public.firm_event e
     where e.event_kind in ('fda_483', 'fda_inspection') and e.match_basis = 'fei'
  ),
  by_fei as (
    select w.event_id as wl_id, f.event_id as f_id, f.d as f_d, w.d as w_d,
           case when w.d - f.d <= 1095 and public.grm_wl_states_inspection(w.body, f.d) then 'fei_date'
                when w.d - f.d <= 365
                 and f.d = (select max(v.d) from visits v where v.fei = w.fei and v.d <= w.d)
                 and w.body !~ 'nspected your.{0,250} (?:from|between|on) (?:January|February|March|April|May|June|July|August|September|October|November|December) [0-9]'
                 and w.body !~ 'nspection of your.{0,250} (?:from|between|on) (?:January|February|March|April|May|June|July|August|September|October|November|December) [0-9]'
                 and w.body !~ 'issued (?:a |the )?(?:Form )?(?:FDA[ -]?)?(?:Form )?(?:FDA[ -]?)?483[^.]{0,80} on (?:January|February|March|April|May|June|July|August|September|October|November|December) [0-9]' then 'fei_latest'
           end as basis
      from wl w join f on f.fei = w.fei and f.d <= w.d
  ),
  by_name as (
    select w.event_id as wl_id, f.event_id as f_id, f.d as f_d, w.d as w_d, 'date_name'::text as basis,
           min(f.fei) over (partition by w.event_id, f.d) as fei_min, max(f.fei) over (partition by w.event_id, f.d) as fei_max
      from wl w join f on f.parts && w.parts and f.d <= w.d and w.d - f.d <= 1095
     where w.fei is null and public.grm_wl_states_inspection(w.body, f.d)
  )
  select wl_id, f_id, basis, f_d, w_d from by_fei where basis is not null
  union all
  select wl_id, f_id, basis, f_d, w_d from by_name where fei_min = fei_max;
$$;
revoke all on function public.grm_firm_event_wl_links() from public, anon, authenticated;

-- (C) 하루 한 번 다시 만들기 — 기본은 미리보기(쓰기 0). 새 결과가 직전의 절반 미만이면 쓰지 않는다(원천이 덜 온 날).
create or replace function public.grm_refresh_firm_event_wl_link(p_dry_run boolean default true)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_rows jsonb;
  v_new  integer;
  v_old  integer;
  v_skip boolean;
begin
  select coalesce(jsonb_agg(to_jsonb(x)), '[]'::jsonb), count(*) into v_rows, v_new from public.grm_firm_event_wl_links() x;
  select count(*) into v_old from public.firm_event_wl_link;
  v_skip := v_new < v_old * 0.5;
  if not p_dry_run and not v_skip then
    delete from public.firm_event_wl_link t
     where not exists (select 1 from jsonb_to_recordset(v_rows) as n(wl_event_id text, event_483_id text)
                        where n.wl_event_id = t.wl_event_id and n.event_483_id = t.event_483_id);
    insert into public.firm_event_wl_link as t (wl_event_id, event_483_id, basis, inspected_on, letter_date)
    select n.wl_event_id, n.event_483_id, n.basis, n.inspected_on, n.letter_date
      from jsonb_to_recordset(v_rows) as n(wl_event_id text, event_483_id text, basis text, inspected_on date, letter_date date)
    on conflict (event_483_id, wl_event_id) do update
      set basis = excluded.basis, inspected_on = excluded.inspected_on, letter_date = excluded.letter_date, refreshed_at = now()
      where (t.basis, t.inspected_on, t.letter_date) is distinct from (excluded.basis, excluded.inspected_on, excluded.letter_date);
  end if;
  return jsonb_build_object('dry_run', p_dry_run, 'rows', v_new, 'rows_before', v_old, 'skipped', v_skip);
end;
$$;
revoke all on function public.grm_refresh_firm_event_wl_link(boolean) from public, anon, authenticated;

select cron.unschedule('grm-firm-event-wl-link-daily') where exists (select 1 from cron.job where jobname = 'grm-firm-event-wl-link-daily');
select cron.schedule('grm-firm-event-wl-link-daily', '34 22 * * *',
                     $c$set statement_timeout = '120s'; select public.grm_refresh_firm_event_wl_link(false)$c$);

-- (D) 읽기 함수 — 202 본문 그대로, [210] 표시가 있는 세 곳만 더했다. 기존 키는 그대로이고 'doc' 키만 는다.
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
  linked as (
    -- [210] 이 화면의 공개 483 과 같은 실사로 이어진 경고서한(받는 회사 이름이 달라 화면 문서에 없던 것). 공개 서한만.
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
       and e.firm_key in (select firm_key from ekeys)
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
               -- [210] 이어진 서한만: 화면 문서 목록에 없으므로 펼칠 문서를 함께 준다(지적 수 = 공개 지적).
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
