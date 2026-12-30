-- 242 회원 시그널 — 유럽 EMA 안전성 신호 권고(PRAC) (2026-12-30, 미적용, 대표 승인 뒤)
--
-- 앞선 것: 239(이름 규칙 ema_ingr_parts·ema_ingr_same 과 목록 함수의 두 자리). 다시 적용하는 순서와 확인은 checks/member_signal_order.sql.
--   ★화면(member-company.js)이 먼저 나가야 한다. 앞의 화면은 날짜를 'EMA 표의 공개일'로 적는다.
-- 자료: PRAC 권고 PDF 의 1절(제품 정보를 바꾸도록 한 권고). 매주 ema_signals.py 가 새 PDF 만 읽어 넣는다. 읽은 PDF 와 확인 시각은 job 'ema_signal' 에 적는다.
--   끝까지 읽지 못한 날은 확인 시각을 올리지 않는다. 9일이 지나면 late(화면 '확인하지 못함').
-- 줄: kind_code limit, id 'ema-signal:<EPITT 번호>@<채택한 달>'. 한 줄 = 권고 한 건. 공개한 지 12개월 안의 것만.
-- 잇기: 성분 이름은 239 의 규칙 그대로. 이름 규칙이 못 잡는 별칭과 제품명에 있어야 하는 말은 그 권고에만 적는다(ema_signals.py 의 RULES).
--   회사 제품만 가리킨 권고는 held 'named' 로 남기고 싣지 않는다. 사람이 확인하지 않은 권고(auto)는 이름이 모두 허가 자료와 정확히 맞고 비슷한 다른 이름이 없을 때만 싣는다.
-- 화면에만 보인다: 239 와 같이 match.limit_seqs 와 kind_code limit 은 알림 메일(225·235)이 읽지 않고 added_at 도 없다. 기한 칸도 없다.
-- 성분이 같다는 것까지만 말한다. 국내 허가사항에 들어 있는지, 바꿔야 하는지는 말하지 않는다.
-- 되돌리기: rollback/242_member_signal_ema_signal_down.sql

begin;

create table if not exists public.ema_signal (
  id         text primary key check (id ~ '^\d{4,6}@20\d\d-\d\d$'),
  adopted    date not null,                          -- PRAC 이 채택한 날
  published  date not null,                          -- PDF 의 공개일
  facts      jsonb not null,                         -- PDF 에서 읽은 그대로: epitt, substance, signal, who, sections, meeting, ref, url …
  names      text[] not null check (cardinality(names) > 0),
  item_like  text,                                   -- 제품명에 있어야 하는 말(제형을 가를 때만)
  ko         text,
  signal_ko  text,
  changes    text not null default '',               -- 바꾸도록 권고한 항목
  changes_en text not null default '',
  auto       boolean not null,                       -- 사람이 확인하지 않았다
  held       text not null default ''                -- 비면 싣는다
);
alter table public.ema_signal enable row level security;
revoke all on public.ema_signal from public, anon, authenticated;
grant all on public.ema_signal to service_role;

create or replace function public.ema_signal_state()
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select jsonb_build_object(
    'read', coalesce((select st.state -> 'read' from public.mfds_permit_sync_state st where st.job = 'ema_signal'), '[]'::jsonb),
    'rows', (select coalesce(jsonb_agg(jsonb_build_object('id', s.id, 'adopted', s.adopted, 'published', s.published, 'facts', s.facts) order by s.id), '[]'::jsonb) from public.ema_signal s))
$$;

-- 읽은 권고를 넣는다. 지우지 않는다. 돌려주는 것: 싣지 않은 까닭(held)과 이은 품목·회사 수(linked)
create or replace function public.ema_signal_replace(p_rows jsonb, p_read jsonb, p_complete boolean)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '60s'
as $$
declare
  out_ jsonb;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or jsonb_array_length(p_rows) = 0 or p_read is null or jsonb_typeof(p_read) <> 'array' or p_complete is null
     or exists (select 1 from jsonb_array_elements(p_rows) x where coalesce(x #>> '{facts,url}', '') !~ '^https://www\.ema\.europa\.eu/') then
    raise exception 'ema_signal_replace: 자료가 없거나 EMA 주소가 아니다';
  end if;
  insert into public.ema_signal as s
    select x.id, x.adopted, x.published, x.facts, x.names, x.item_like, x.ko, x.signal_ko, coalesce(x.changes, ''), coalesce(x.changes_en, ''), x.auto, coalesce(x.held, '')
      from jsonb_to_recordset(p_rows) x(id text, adopted date, published date, facts jsonb, names text[], item_like text, ko text, signal_ko text, changes text, changes_en text, auto boolean, held text)
  on conflict (id) do update set adopted = excluded.adopted, published = excluded.published, facts = excluded.facts, names = excluded.names, item_like = excluded.item_like,
    ko = excluded.ko, signal_ko = excluded.signal_ko, changes = excluded.changes, changes_en = excluded.changes_en, auto = excluded.auto, held = excluded.held;

  create temp table ema_part on commit drop as
    select p.part, i.item_seq, i.entp_key, i.item_name from public.mfds_permit_item i cross join lateral public.ema_ingr_parts(i.main_ingr_eng) p
     where btrim(i.cancel_name) = '정상' and i.main_ingr_eng <> '';
  -- 사람이 확인하지 않은 권고: 이름마다 정확히 맞는 제품이 있고, 그 이름이 들어간 다른 표기가 하나도 없어야 한다
  update public.ema_signal s set held = z.why
    from (select r.id, left(string_agg(z.why, ' · ' order by z.why), 400) as why
            from public.ema_signal r cross join lateral unnest(r.names) n(name)
            cross join lateral (
              select '허가 자료에서 성분을 찾지 못했다: ' || n.name as why where not exists (select 1 from ema_part p where public.ema_ingr_same(p.part, n.name))
              union all
              select distinct '같은 성분인지 모르는 표기가 있다: ' || p.part from ema_part p
               where position(n.name in p.part) > 0 and not exists (select 1 from unnest(r.names) m(name) where public.ema_ingr_same(p.part, m.name))) z
           where r.auto and r.held = '' group by r.id) z
   where z.id = s.id;
  select jsonb_build_object(
    'held', (select coalesce(jsonb_object_agg(s.id, s.held), '{}'::jsonb) from public.ema_signal s where s.held not in ('', 'named')),
    'linked', (select coalesce(jsonb_object_agg(z.id, z.n), '{}'::jsonb) from (
        select s.id, jsonb_build_array(count(distinct p.item_seq), count(distinct p.entp_key)) as n
          from public.ema_signal s cross join lateral unnest(s.names) n(name)
          left join ema_part p on public.ema_ingr_same(p.part, n.name) and (s.item_like is null or position(s.item_like in p.item_name) > 0)
         where s.held = '' group by s.id) z)) into out_;
  drop table ema_part;

  insert into public.mfds_permit_sync_state as st (job, state, updated_at)
  values ('ema_signal', jsonb_build_object('read', p_read) || case when p_complete then jsonb_build_object('last_ok', jsonb_build_object('at', now())) else '{}'::jsonb end, now())
  on conflict (job) do update set state = st.state || excluded.state, updated_at = excluded.updated_at;
  return out_;
end;
$$;

create or replace function public.member_signal_ema_signal(p_seqs text[])
returns table (pub date, oid text, obj jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with s as materialized (
    select x.* from public.ema_signal x
     where x.held = '' and x.published between (now() at time zone 'Asia/Seoul')::date - 365 and (now() at time zone 'Asia/Seoul')::date
  ), items as materialized (
    select i.item_seq, i.entp_key, i.item_name, p.part, p.licensed
      from public.mfds_permit_item i cross join lateral public.ema_ingr_parts(i.main_ingr_eng) p
     where i.item_seq = any(p_seqs) and btrim(i.cancel_name) = '정상' and i.main_ingr_eng <> ''
  ), h as materialized (
    select distinct s.id, i.item_seq, i.entp_key, i.licensed
      from s cross join lateral unnest(s.names) n(name)
      join items i on public.ema_ingr_same(i.part, n.name) and (s.item_like is null or position(s.item_like in i.item_name) > 0)
  ), g as (
    select h.id, jsonb_agg(distinct h.item_seq) as seqs, jsonb_agg(distinct h.entp_key) as keys from h group by 1
  )
  select s.published, 'ema-signal:' || s.id,
         jsonb_build_object(
           'id', 'ema-signal:' || s.id, 'kind_code', 'limit', 'kind', '참고 규제', 'kind_en', 'Reference',
           'src', '유럽의약품청(EMA)', 'src_en', 'European Medicines Agency (EMA)',
           'title', '유럽 EMA 안전성 신호 권고: ' || coalesce(s.ko, s.facts ->> 'substance'),
           'title_en', 'EMA safety signal recommendation: ' || (s.facts ->> 'substance'),
           'summary', '', 'summary_en', null, 'published', s.published, 'url', s.facts ->> 'url', 'ref', false,
           'match', jsonb_build_object('limit_seqs', g.seqs), 'firm_keys', g.keys,
           'via', (select jsonb_object_agg(z.item_seq, z.v) from (select h.item_seq, jsonb_agg(distinct h.licensed) as v from h where h.id = s.id group by 1) z),
           'tables', jsonb_build_array(jsonb_build_object(
             'title', 'EMA 권고 내용', 'title_en', 'What the EMA recommended',
             'head', '[{"text":"성분","text_en":"Substance"},{"text":"안전성 신호","text_en":"Safety signal"},{"text":"유럽 제품 정보에서 바꾸도록 권고한 항목","text_en":"Sections of the EU product information to be updated"},{"text":"회의에서 채택한 날","text_en":"Adopted by the PRAC"}]'::jsonb,
             'rows', jsonb_build_array(jsonb_build_array(
               jsonb_build_object('text', coalesce(s.ko, s.facts ->> 'substance'), 'text_en', s.facts ->> 'substance'),
               jsonb_build_object('text', coalesce(s.signal_ko, s.facts ->> 'signal'), 'text_en', s.facts ->> 'signal'),
               jsonb_build_object('text', s.changes, 'text_en', s.changes_en),
               jsonb_build_object('text', s.adopted::text))))),
           'refs', jsonb_build_array(jsonb_build_object('org', '유럽의약품청(EMA)', 'org_en', 'European Medicines Agency (EMA)',
             'text', E'출처: European Medicines Agency\nPRAC recommendations on signals, ' || (s.facts ->> 'meeting') || ', EPITT ' || (s.facts ->> 'epitt') || ', ' || (s.facts ->> 'ref'),
             'text_en', E'Source: European Medicines Agency\nPRAC recommendations on signals, ' || (s.facts ->> 'meeting') || ', EPITT ' || (s.facts ->> 'epitt') || ', ' || (s.facts ->> 'ref'),
             'date', s.published, 'url', s.facts ->> 'url')))
    from g join s using (id)
$$;

revoke all on function public.ema_signal_state(), public.ema_signal_replace(jsonb, jsonb, boolean), public.member_signal_ema_signal(text[]) from public, anon, authenticated, service_role;
grant execute on function public.ema_signal_state(), public.ema_signal_replace(jsonb, jsonb, boolean) to service_role;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  if position('public.member_signal_ema_signal(' in d) > 0 then return; end if;
  for x in select * from (values
    (1, $t$      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$, $t$      -- 242: EMA 신호 권고를 끝까지 확인한 시각. 매주 본다 — 9일이 지나면 late
      (select jsonb_build_object('name', '유럽 EMA 안전성 신호 권고', 'name_en', 'EMA safety signal recommendations', 'kinds', '["limit"]'::jsonb,
                                 'ok_at', max(st.state -> 'last_ok' ->> 'at'),
                                 'late', coalesce(max((st.state -> 'last_ok' ->> 'at')::timestamptz) < now() - interval '9 days', true))
         from public.mfds_permit_sync_state st where st.job = 'ema_signal'),
      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$),
    (2, $t$      ) all_items), '[]'::jsonb));$t$, $t$      union all
      -- 242 유럽 EMA 안전성 신호 권고
      select c.pub, c.oid, c.obj from public.member_signal_ema_signal(array(select item_seq from prods)) c
      ) all_items), '[]'::jsonb));$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '242: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

commit;
