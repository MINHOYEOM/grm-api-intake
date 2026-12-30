-- 239 회원 시그널 — 유럽 EMA 니트로사민 허용량 표에 오른 성분 (2026-12-30, 미적용, 대표 승인 뒤)
--
-- 앞선 것: 238. 목록 함수는 지금 본문에서 두 자리만 바꾼다. 자리가 없거나 둘이면 멈추고 아무것도 바꾸지 않는다.
--   ★236·237·238 을 이 뒤에 다시 적용하면 두 자리가 지워질 수 있다. 그때는 239 를 한 번 더 실행한다.
--   ★화면(member-company.js·member-company-data.js)이 먼저 나가야 한다. 앞의 화면은 kind_code limit 을 '원료 규제 확인하지 못함'으로 적는다.
-- 자료: EMA Appendix 1(Acceptable intakes established for N-nitrosamines) 표 전체. 매주 ema_nitrosamines.py 가 받아 통째로 바꿔 넣는다.
--   바뀐 줄만 쓴다. 끝까지 못 읽은 날은 이 함수를 부르지 않으므로 앞 자료와 앞 확인 시각이 그대로 남고, 9일이 지나면 late(화면 '확인하지 못함').
-- 줄: kind_code limit, id 'ema-nitrosamine:<표에 올린 날>'. 한 줄 = 올린 날. 최근 12개월, 비고만 고친 줄(change note)은 뺀다.
-- 잇기: 허가 자료 주성분 영문명(main_ingr_eng)의 성분 하나하나가 EMA 의 Source 성분명과 같거나, 뒤에 염·수화물·과립 말만 붙은 정상 제품.
--   이름 일부가 같은 것은 잇지 않는다(escitalopram ↔ citalopram). 모르는 말이 붙은 것은 잇지 않고 ema_nitrosamine_report 가 이슈로 보낸다.
--   성분이 같다는 것까지만 말한다. 국내 제품에 그 불순물이 있다는 뜻도, 국내 기준이라는 뜻도 아니다.
-- 화면에만 보인다: match.limit_seqs 와 kind_code limit 은 알림 메일(225·235)이 읽지 않고 added_at 도 없다.
-- 재사용 조건: EMA 자료는 출처를 밝히면 옮길 수 있다(ema.europa.eu 법적 고지). refs 의 첫 줄이 출처 표기다. 값과 비고는 EMA 글 그대로 둔다.
-- 되돌리기: rollback/239_member_signal_ema_nitrosamine_down.sql

begin;

create table if not exists public.ema_nitrosamine_limit (
  sheet      text not null check (sheet in ('nitrosamine', 'other')),
  impurity   text not null check (impurity <> ''),
  source     text not null default '',               -- EMA 가 적은 성분(Source) 그대로
  names      text[] not null default '{}',           -- 견줄 성분 이름(소문자). 빈 것 = 잇지 않는다
  known      boolean not null default false,         -- 이은 제품이 없어도 되는 것으로 사람이 확인했다
  intake     text not null default '',               -- 'AI (ng/day)' 칸 그대로. NMI 가 올 수 있다
  category   text not null default '',
  cas        text not null default '',
  note       text not null default '',
  listed_on  date not null,
  change     text not null check (change in ('listed', 'updated', 'note', 'other')),
  listed_raw text not null,
  primary key (sheet, impurity)
);
create table if not exists public.ema_nitrosamine_name (
  name    text primary key,
  name_ko text                                       -- 허가 자료의 국문 성분 이름(염을 뗀 것). 없으면 영문 그대로 보인다
);
alter table public.ema_nitrosamine_limit enable row level security;
alter table public.ema_nitrosamine_name enable row level security;
revoke all on public.ema_nitrosamine_limit, public.ema_nitrosamine_name from public, anon, authenticated;
grant all on public.ema_nitrosamine_limit, public.ema_nitrosamine_name to service_role;

-- 주성분 영문명 → 성분 하나하나. 'Amlodipine Besylate/Valsartan' → {amlodipine besylate, valsartan}
create or replace function public.ema_ingr_parts(p text)
returns table (part text, licensed text)
language sql
immutable
parallel safe
set search_path = ''
as $$
  select regexp_replace(regexp_replace(btrim(regexp_replace(lower(x), '[\s()]+', ' ', 'g')), '^(anhydrous|dilute) ', ''), '^d-biotin\M', 'biotin'), btrim(x)
    from regexp_split_to_table(coalesce(p, ''), '[/·]') x
   where btrim(x) <> '';
$$;

-- 성분 이름 뒤에 붙어도 같은 성분인 말. 12-30 운영 허가 자료에서 나온 것과 흔한 염 이름이다. 여기 없는 말은 잇지 않는다.
create or replace function public.ema_ingr_same(p_part text, p_name text)
returns boolean
language sql
immutable
parallel safe
set search_path = ''
as $$
  select p_part = p_name or (left(p_part, length(p_name) + 1) = p_name || ' ' and substr(p_part, length(p_name) + 1) ~ ('^( ('
    || 'hydrochloride|hydrochrloride|dihydrochloride|hydrobromide|chloride|sulfate|hydrogen|phosphate|nitrate|maleate|fumarate|succinate|citrate|acetate|benzoate'
    || '|besylate|besilate|esylate|esilate|mesylate|mesilate|tosylate|tartrate|tartarate|bitartrate|oxalate|salicylate|stearate|stinoprate|hyclate|polacrilex|resinate'
    || '|epolamine|arginine|tert-butylamine|diethylammonium|diethylamine|beta-dimethylaminoethanol|sodium|potassium|calcium|carbonate|dried'
    || '|hydrate|hemihydrate|monohydrate|dihydrate|trihydrate|sesquihydrate|anhydrous|micronized|powder|granules|pellets|coated|enteric-coated|extended-release|sustained-release'
    || '|acidic polymer complex|hydroxypropyl methylcellulose|silicone dioxide|[0-9.]+%))+$'));
$$;

-- 표 전체를 바꿔 넣는다. 같은 줄은 고쳐 쓰지 않는다. 확인 시각도 같은 트랜잭션에서 적는다.
create or replace function public.ema_nitrosamine_replace(p_rows jsonb, p_doc jsonb)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '60s'
as $$
declare
  n_rows integer;
  n_old  integer;
  n_new  integer;
  n_chg  integer;
  n_del  integer;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or coalesce(p_doc ->> 'ref', '') = '' or p_doc ->> 'url' !~ '^https://www\.ema\.europa\.eu/' then
    raise exception 'ema_nitrosamine_replace: 자료나 문서 번호가 없다';
  end if;
  select count(*) into n_old from public.ema_nitrosamine_limit;
  n_rows := jsonb_array_length(p_rows);
  -- 표가 갑자기 줄면 덜 읽은 것으로 본다
  if n_rows < 200 or n_rows < n_old * 0.9 then
    raise exception 'ema_nitrosamine_replace: 줄이 모자란다 % (앞 %)', n_rows, n_old;
  end if;
  create temp table ema_in on commit drop as
    select x.sheet, x.impurity, coalesce(x.source, '') as source, coalesce(x.names, '{}') as names, coalesce(x.known, false) as known, coalesce(x.intake, '') as intake,
           coalesce(x.category, '') as category, coalesce(x.cas, '') as cas, coalesce(x.note, '') as note, x.listed_on, x.change, x.listed_raw
      from jsonb_to_recordset(p_rows) x(sheet text, impurity text, source text, names text[], known boolean, intake text, category text, cas text, note text,
                                        listed_on date, change text, listed_raw text);
  delete from public.ema_nitrosamine_limit l where not exists (select 1 from ema_in x where (x.sheet, x.impurity) = (l.sheet, l.impurity));
  get diagnostics n_del = row_count;
  select count(*) into n_new from ema_in x where not exists (select 1 from public.ema_nitrosamine_limit l where (x.sheet, x.impurity) = (l.sheet, l.impurity));
  insert into public.ema_nitrosamine_limit as l select * from ema_in
  on conflict (sheet, impurity) do update set source = excluded.source, names = excluded.names, known = excluded.known, intake = excluded.intake,
    category = excluded.category, cas = excluded.cas, note = excluded.note, listed_on = excluded.listed_on, change = excluded.change, listed_raw = excluded.listed_raw
   where (l.source, l.names, l.known, l.intake, l.category, l.cas, l.note, l.listed_on, l.change, l.listed_raw)
     is distinct from (excluded.source, excluded.names, excluded.known, excluded.intake, excluded.category, excluded.cas, excluded.note, excluded.listed_on,
                       excluded.change, excluded.listed_raw);
  get diagnostics n_chg = row_count;
  drop table ema_in;

  -- 국문 이름: 그 성분 하나만 든 허가 품목의 성분 이름에서 염을 뗀 것(223 base_key). 짧은 것, 같으면 품목이 많은 것
  insert into public.ema_nitrosamine_name as n (name, name_ko)
  with want as (select distinct unnest(l.names) as name from public.ema_nitrosamine_limit l),
  one as materialized (
    select p.part, i.main_codes[1] as code, count(*) as items
      from public.mfds_permit_item i cross join lateral public.ema_ingr_parts(i.main_ingr_eng) p
     where btrim(i.cancel_name) = '정상' and cardinality(i.main_codes) = 1 and i.main_ingr_eng !~ '[/·]'
     group by 1, 2)
  select w.name, (select k.base_key from one o join public.mfds_ingredient_key k on k.m_code = o.code
                   where public.ema_ingr_same(o.part, w.name) and k.base_key ~ '[가-힣]'
                   group by k.base_key order by length(k.base_key), sum(o.items) desc, k.base_key limit 1)
    from want w
  on conflict (name) do update set name_ko = excluded.name_ko where n.name_ko is distinct from excluded.name_ko;
  delete from public.ema_nitrosamine_name n where not exists (select 1 from public.ema_nitrosamine_limit l where n.name = any(l.names));

  insert into public.mfds_permit_sync_state (job, state, updated_at)
  values ('ema_nitrosamine', jsonb_build_object('last_ok', jsonb_build_object('at', now(), 'rows', n_rows), 'doc', p_doc), now())
  on conflict (job) do update set state = excluded.state, updated_at = excluded.updated_at;
  return jsonb_build_object('rows', n_rows, 'new', n_new, 'changed', n_chg - n_new, 'removed', n_del);
end;
$$;

create or replace function public.member_signal_ema(p_seqs text[])
returns table (pub date, oid text, obj jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with l as materialized (
    select x.*, n.name, k.name_ko from public.ema_nitrosamine_limit x cross join lateral unnest(x.names) n(name)
      left join public.ema_nitrosamine_name k on k.name = n.name
     where x.change in ('listed', 'updated') and x.listed_on between (now() at time zone 'Asia/Seoul')::date - 365 and (now() at time zone 'Asia/Seoul')::date
  ), items as materialized (
    select i.item_seq, i.entp_key, p.part, p.licensed
      from public.mfds_permit_item i cross join lateral public.ema_ingr_parts(i.main_ingr_eng) p
     where i.item_seq = any(p_seqs) and btrim(i.cancel_name) = '정상' and i.main_ingr_eng <> ''
  ), h as materialized (
    select n.name, i.item_seq, i.entp_key, i.licensed from (select distinct name from l) n join items i on public.ema_ingr_same(i.part, n.name)
  ), g as (
    select l.listed_on, jsonb_agg(distinct h.item_seq) as seqs, jsonb_agg(distinct h.entp_key) as keys from l join h using (name) group by 1
  ), doc as (
    select st.state -> 'doc' as d from public.mfds_permit_sync_state st where st.job = 'ema_nitrosamine'
  )
  select g.listed_on, 'ema-nitrosamine:' || g.listed_on,
         jsonb_build_object(
           'id', 'ema-nitrosamine:' || g.listed_on, 'kind_code', 'limit', 'kind', '참고 규제', 'kind_en', 'Reference',
           'src', '유럽의약품청(EMA)', 'src_en', 'European Medicines Agency (EMA)',
           'title', '유럽 EMA 니트로사민 허용량 표에 오른 성분: ' || (select string_agg(coalesce(z.name_ko, z.name), ', ' order by coalesce(z.name_ko, z.name)) from (select distinct name, name_ko from l join h using (name) where l.listed_on = g.listed_on) z),
           'title_en', 'Listed in the EMA nitrosamine intake table: ' || (select string_agg(z.name, ', ' order by z.name) from (select distinct name from l join h using (name) where l.listed_on = g.listed_on) z),
           'summary', '', 'summary_en', null, 'published', g.listed_on, 'url', doc.d ->> 'url', 'ref', false,
           'match', jsonb_build_object('limit_seqs', g.seqs), 'firm_keys', g.keys,
           -- 제품마다 허가 자료에 적힌 주성분 이름
           'via', (select jsonb_object_agg(z.item_seq, z.v) from (select h.item_seq, jsonb_agg(distinct h.licensed) as v from h
                    where h.name in (select name from l where l.listed_on = g.listed_on) group by 1) z),
           'tables', jsonb_build_array(jsonb_build_object(
             'title', 'EMA 표에 적힌 값', 'title_en', 'Values in the EMA table',
             -- 비고가 하나도 없으면 그 칸을 만들지 않는다
             'head', '[{"text":"성분","text_en":"Substance"},{"text":"불순물","text_en":"Impurity"},{"text":"허용량(ng/일)","text_en":"Acceptable intake (ng/day)"}]'::jsonb
                     || case when v.noted then '[{"text":"EMA 비고","text_en":"EMA note"}]'::jsonb else '[]'::jsonb end,
             'rows', (select jsonb_agg(jsonb_build_array(
                               jsonb_strip_nulls(jsonb_build_object('text', coalesce(z.name_ko, z.name), 'text_en', z.name,
                                 'sub', case when lower(z.source) <> z.name then 'EMA 표기 ' || z.source end, 'sub_en', case when lower(z.source) <> z.name then 'In the table: ' || z.source end)),
                               jsonb_build_object('text', z.impurity) || case when z.change = 'updated' then '{"sub":"허용량을 고침","sub_en":"Intake updated"}'::jsonb else '{}'::jsonb end,
                               case when z.intake = '' then '{"text":"값 없음","text_en":"Not given"}'::jsonb else jsonb_build_object('text', z.intake) end)
                               || case when v.noted then jsonb_build_array(jsonb_build_object('text', z.note)) else '[]'::jsonb end order by coalesce(z.name_ko, z.name), z.impurity)
                        from (select l.* from l where l.listed_on = g.listed_on and l.name in (select name from h)) z))),
           'refs', jsonb_build_array(
             jsonb_build_object('org', '유럽의약품청(EMA)', 'org_en', 'European Medicines Agency (EMA)',
               'text', E'출처: European Medicines Agency\nAppendix 1, Acceptable intakes established for N-nitrosamines, ' || (doc.d ->> 'ref'),
               'text_en', E'Source: European Medicines Agency\nAppendix 1, Acceptable intakes established for N-nitrosamines, ' || (doc.d ->> 'ref'),
               'date', doc.d ->> 'date', 'url', doc.d ->> 'url'),
             jsonb_build_object('org', '유럽의약품청(EMA)', 'org_en', 'European Medicines Agency (EMA)',
               'text', 'Nitrosamine impurities: guidance for marketing authorisation holders',
               'url', 'https://www.ema.europa.eu/en/human-regulatory-overview/post-authorisation/referral-procedures-human-medicines/nitrosamine-impurities/nitrosamine-impurities-guidance-marketing-authorisation-holders')))
    from g cross join doc
    cross join lateral (select coalesce(bool_or(l.note <> ''), false) as noted from l where l.listed_on = g.listed_on and l.name in (select name from h)) v
$$;

-- 실행 기록과 이슈: 이은 수, 그리고 규칙이 모르는 것(처음 보는 Source 이름·성분 뒤의 모르는 말·읽지 못한 날짜 꼬리)
create or replace function public.ema_nitrosamine_report()
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '60s'
as $$
  with parts as materialized (
    select p.part, count(*) as n from public.mfds_permit_item i cross join lateral public.ema_ingr_parts(i.main_ingr_eng) p
     where btrim(i.cancel_name) = '정상' and i.main_ingr_eng <> '' group by 1
  ), near as materialized (
    select n.name, p.part, p.n, public.ema_ingr_same(p.part, n.name) as same
      from public.ema_nitrosamine_name n join parts p on p.part = n.name or left(p.part, length(n.name) + 1) = n.name || ' '
  ), odd as (
    select 'word:' || part as id, '성분 이름 뒤의 말을 모른다: ' || part || ' (제품 ' || n || '개)' as why from near where not same
    union
    select 'source:' || lower(l.source), 'EMA 표의 새 성분 이름을 허가 자료에서 찾지 못했다: ' || l.source from public.ema_nitrosamine_limit l
     where l.source <> '' and not l.known and not exists (select 1 from near x where x.same and x.name = any(l.names))
    union
    select 'date:' || l.impurity, '날짜 칸의 말을 모른다: ' || l.impurity || ', ' || l.listed_raw from public.ema_nitrosamine_limit l where l.change = 'other'
  )
  select jsonb_build_object('names', (select count(*) from public.ema_nitrosamine_name), 'linked_names', (select count(distinct name) from near where same),
    'doc', (select st.state -> 'doc' from public.mfds_permit_sync_state st where st.job = 'ema_nitrosamine'),
    'unread', (select coalesce(jsonb_agg(jsonb_build_object('id', id, 'why', why) order by id), '[]'::jsonb) from odd))
$$;

revoke all on function public.ema_ingr_parts(text), public.ema_ingr_same(text, text), public.ema_nitrosamine_replace(jsonb, jsonb),
  public.member_signal_ema(text[]), public.ema_nitrosamine_report() from public, anon, authenticated, service_role;
grant execute on function public.ema_nitrosamine_replace(jsonb, jsonb), public.ema_nitrosamine_report() to service_role;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$, $t$      -- 239: EMA 표를 끝까지 읽은 시각. 매주 받는다 — 9일이 지나면 late
      (select jsonb_build_object('name', '유럽 EMA 니트로사민 허용량 표', 'name_en', 'EMA nitrosamine intake table', 'kinds', '["limit"]'::jsonb,
                                 'ok_at', max(st.state -> 'last_ok' ->> 'at'),
                                 'late', coalesce(max((st.state -> 'last_ok' ->> 'at')::timestamptz) < now() - interval '9 days', true))
         from public.mfds_permit_sync_state st where st.job = 'ema_nitrosamine'),
      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$),
    (2, $t$      ) all_items), '[]'::jsonb));$t$, $t$      union all
      -- 239 유럽 EMA 니트로사민 허용량 표에 오른 성분
      select c.pub, c.oid, c.obj from public.member_signal_ema(array(select item_seq from prods)) c
      ) all_items), '[]'::jsonb));$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '239: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

commit;
