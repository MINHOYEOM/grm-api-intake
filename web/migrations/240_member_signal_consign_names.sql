-- 240 회원 시그널 — 위탁 제조소 처분: 처분문에 이름이 적힌 제품을 제형보다 먼저 잇는다 (2026-12-30, 미적용)
--
-- 앞선 것: 238(239 와는 앞뒤가 없다). 238 의 함수 둘을 통째로 바꾸고 mfds_item_form(236) 의 한 줄을 고친다.
--   ★236 이나 238 을 이 뒤에 다시 적용하면 지워진다. 그때는 240 을 한 번 더 실행한다.
-- 적용한 뒤 link_mfds_signal_products.py --apply 를 한 번 돌려야 이름 칸이 찬다. 그 전에는 238 때와 같고 첩부제·세는 수만 바뀐다.
-- ① 이름: 처분 사유에 따옴표로 적힌 이름(grm_mfds_signal_products.quoted_names)을 표를 채울 때 한 번 품목코드로 바꿔 둔다(named).
--   그 제조소에 맡긴 정상 제품 가운데 이름 전체가 같고 하나뿐일 때만. 위탁사 이름이 함께 적혀 있으면 그 회사 제품만 본다.
--   [위탁자: …] 가 붙지 않은 이름은 223 의 이름 연결이 읽지 않는다 — 회사를 모르기 때문이다. 여기서는 위탁제조업체 칸이 그 회사를 정한다.
-- ② 같은 모양: 이름이 적힌 제품이 '가까운 제형'(near)이면 그 처분은 그 제형까지 넣은 것이다(shapes). 제형이 같은 제품을 함께 잇는다.
--   캡슐제 정지가 장용정이 든 경질캡슐을 이름으로 적은 경우다. 연질캡슐은 따로 본다.
-- ③ 이름 끝이 첩부제인 제품은 plaster 로 읽는다(37품목). 전에는 패치와 한 묶음이었다. 다른 회사 사례(236)에서 달라지는 품목은 없다(12-30 운영 대조).
-- ④ 마른 제형만 멈춘 처분에서 액·연조엑스·환은 '제형을 읽지 못함'으로 세지 않는다.
-- 되돌리기: rollback/240_member_signal_consign_names_down.sql

begin;

alter table public.mfds_signal_stop add column if not exists named text[] not null default '{}';    -- 처분 사유에 이름이 적힌 위탁 제품의 품목코드
alter table public.mfds_signal_stop add column if not exists shapes text[] not null default '{}';   -- 그 가운데 near 에 드는 제형(mfds_consign_shape)

-- 제품 이름을 견주는 꼴. 괄호(성분·수출명)를 뺀 이름, p_whole 이면 괄호까지. 띄어쓰기·따옴표·표기만 고른다.
create or replace function public.mfds_item_name_key(p text, p_whole boolean default false)
returns text
language sql
immutable
parallel safe
set search_path = ''
as $$
  select replace(replace(replace(replace(regexp_replace(
           case when p_whole then n else regexp_replace(regexp_replace(n, '[(\[][^()\[\]]*[)\]]', '', 'g'), '[(\[][^()\[\]]*[)\]]', '', 'g') end,
           '[\s‘’“”''"]', '', 'g'), '캅셀', '캡슐'), '패취', '패치'), '밀리그람', '밀리그램'), 'mg', '밀리그램')
    from (select lower(normalize(coalesce(p, ''), NFKC)) as n) x
$$;

create or replace function public.mfds_consign_shape(p_form text, p_name text, p_chart text)
returns text
language sql
immutable
parallel safe
set search_path = ''
as $$
  select p_form || case when p_form in ('ec-cap', 'sr-cap') and coalesce(p_name, '') || ' ' || coalesce(p_chart, '') ~ '연질' then '/soft' else '' end
$$;

create or replace function public.mfds_signal_stop_replace(p_rows jsonb, p_seen integer)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  n_put integer;
  n_del integer;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or coalesce(p_seen, 0) <= 0 then
    raise exception 'mfds_signal_stop_replace: 읽은 처분이 없다';
  end if;
  if p_seen < (select count(*) from public.mfds_signal_scope c where c.source_kind = 'admin-action') * 0.9 then
    raise exception 'mfds_signal_stop_replace: 처분을 덜 읽었다 %', p_seen;
  end if;
  delete from public.mfds_signal_stop s
   where not exists (select 1 from jsonb_to_recordset(p_rows) x(raw_signal_id text, ordinal integer)
                      where x.raw_signal_id = s.raw_signal_id and x.ordinal = s.ordinal);
  get diagnostics n_del = row_count;
  with x as materialized (
    select z.*, public.mfds_entp_key(z.firm_name) as mk
      from jsonb_to_recordset(p_rows) z(raw_signal_id text, ordinal integer, firm_name text, label text, label_en text,
                                        stop_from date, stop_to date, forms text[], near text[], unread text, names jsonb)
  ), n as materialized (
    -- 처분 사유에 따옴표로 적힌 이름. 위탁사가 함께 적혔으면 그 회사 제품만 본다
    select distinct x.raw_signal_id, x.mk, public.mfds_item_name_key(e ->> 'name') as short, public.mfds_item_name_key(e ->> 'name', true) as whole,
           case when coalesce(e ->> 'firm', '') <> '' then public.mfds_entp_key(e ->> 'firm') end as fk
      from x cross join lateral jsonb_array_elements(coalesce(x.names, '[]'::jsonb)) e
  ), i as materialized (
    select i.item_seq, i.entp_key, i.item_name, i.chart, i.cnsgn_manuf, public.mfds_item_name_key(i.item_name) as short,
           public.mfds_item_form(i.item_name, i.chart, i.atc_code, i.main_ingr_raw) as form
      from public.mfds_permit_item i
     where btrim(i.cancel_name) = '정상' and i.cnsgn_manuf is not null
       and public.mfds_item_name_key(i.item_name) in (select n.short from n where n.short <> '')
  ), h as (
    select n.*, i.item_seq, i.form, i.item_name, i.chart, public.mfds_item_name_key(i.item_name, true) = n.whole as same
      from n join i on i.short = n.short and n.mk = any(public.mfds_consign_keys(i.cnsgn_manuf)) and i.entp_key <> n.mk
                   and (n.fk is null or n.fk = i.entp_key)
  ), hit as materialized (
    -- 전체가 같은 것이 있으면 그것, 없으면 괄호를 뺀 이름이 같은 것. 둘 이상 남으면 고르지 않는다
    select raw_signal_id, min(item_seq) as item_seq, min(public.mfds_consign_shape(form, item_name, chart)) as shape, min(form) as form
      from (select h.*, bool_or(same) over w as any_same from h window w as (partition by raw_signal_id, whole, fk)) z
     where same or not any_same
     group by raw_signal_id, whole, fk having count(distinct item_seq) = 1
  )
  insert into public.mfds_signal_stop as s (raw_signal_id, ordinal, firm_name, maker_key, label, label_en, stop_from, stop_to, forms, near, unread, named, shapes)
  select x.raw_signal_id, x.ordinal, x.firm_name, x.mk, x.label, x.label_en, x.stop_from, x.stop_to, x.forms, x.near, x.unread,
         array(select distinct hit.item_seq from hit where hit.raw_signal_id = x.raw_signal_id order by 1),
         array(select distinct hit.shape from hit where hit.raw_signal_id = x.raw_signal_id and hit.form = any(x.near) order by 1)
    from x
  on conflict (raw_signal_id, ordinal) do update set
    firm_name = excluded.firm_name, maker_key = excluded.maker_key, label = excluded.label, label_en = excluded.label_en,
    stop_from = excluded.stop_from, stop_to = excluded.stop_to, forms = excluded.forms, near = excluded.near, unread = excluded.unread,
    named = excluded.named, shapes = excluded.shapes
   where (s.firm_name, s.maker_key, s.label, s.label_en, s.stop_from, s.stop_to, s.forms, s.near, s.unread, s.named, s.shapes)
     is distinct from (excluded.firm_name, excluded.maker_key, excluded.label, excluded.label_en, excluded.stop_from, excluded.stop_to,
                       excluded.forms, excluded.near, excluded.unread, excluded.named, excluded.shapes);
  get diagnostics n_put = row_count;
  return jsonb_build_object('written', n_put, 'removed', n_del, 'rows', (select count(*) from public.mfds_signal_stop),
    'named', (select count(distinct q) from public.mfds_signal_stop s cross join lateral unnest(s.named) q));
end;
$$;

-- verdict 의 뜻은 238 과 같다
create or replace function public.member_consign_links(p_seqs text[])
returns table (raw_signal_id text, ordinal integer, item_seq text, entp_key text, maker_key text, several boolean, verdict text)
language sql
stable
security definer
set search_path = public
as $$
  with stops as materialized (
    select s.* from public.mfds_signal_stop s join public.raw_signals r on r.raw_signal_id = s.raw_signal_id
     where s.unread is null and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
       and r.published_date >= (((now() at time zone 'Asia/Seoul')::date) - 365)::text
       -- 공개된 글이 있는 원문만(own·cases 와 같은 조건)
       and exists (select 1 from public.findings f
                    where f.raw_signal_id = s.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
  ), items as materialized (
    select i.item_seq, i.entp_key, i.item_permit_date, i.item_name, i.chart, i.atc_code, i.main_ingr_raw,
           public.mfds_consign_keys(i.cnsgn_manuf) as makers
      from public.mfds_permit_item i
     where i.item_seq = any(p_seqs) and btrim(i.cancel_name) = '정상' and i.cnsgn_manuf is not null
       and exists (select 1 from stops)
  ), v as (
    select s.raw_signal_id, s.ordinal, i.item_seq, i.entp_key, s.maker_key, cardinality(i.makers) > 1 as several, i.item_seq = any(s.named) as named,
           case when i.item_permit_date > s.stop_to then 'late'
                when s.forms is null then 'link'
                -- 처분은 필름코팅정인데 제품은 당의정: 함수는 둘 다 장용정으로 읽는다
                when s.label like '%필름코팅%' and i.chart like '%당의%' then 'near'
                -- 정제·캡슐처럼 마른 것만 멈춘 처분에 액·연조엑스·환은 상관이 없다. 세지도 않는다
                when f.form is null and s.forms <@ array['tab', 'sr-tab', 'ec-tab', 'odt', 'chew', 'eff', 'disp-tab', 'cap', 'softcap', 'sr-cap', 'ec-cap', 'gran', 'fgran', 'pow', 'pill']
                 and (i.chart ~ '액제|액체|연조엑스' or (i.chart ~ '환제' and not 'pill' = any(s.forms || coalesce(s.near, '{}')))) then null
                when f.form is null then 'noform'
                when f.form = any(s.forms) then 'link'
                -- 같은 처분이 이름을 적은 제품과 제형이 같으면 그 처분은 이 제형까지 넣은 것이다
                when f.form = any(s.near) and public.mfds_consign_shape(f.form, i.item_name, i.chart) = any(s.shapes) then 'link'
                when f.form = any(s.near) then 'near' end as verdict
      from items i
      join stops s on s.maker_key = any(i.makers) and s.maker_key <> i.entp_key
     cross join lateral (select case when s.forms is not null then public.mfds_item_form(i.item_name, i.chart, i.atc_code, i.main_ingr_raw) end as form) f
  ), r as (
    -- 이름이 적힌 제품은 제형보다 이름이 먼저다. 한 처분문에 정지가 둘 이상이면 제형이 가장 가까운 쪽에만 잇는다
    select v.*, rank() over (partition by v.raw_signal_id, v.item_seq
                                 order by case v.verdict when 'link' then 1 when 'near' then 2 when 'noform' then 3 when 'late' then 5 else 4 end) as rk
      from v
  )
  select r.raw_signal_id, r.ordinal, r.item_seq, r.entp_key, r.maker_key, r.several, z.verdict
    from r cross join lateral (select case when r.named and r.rk = 1 and r.verdict is distinct from 'late' then 'link' else r.verdict end as verdict) z
   where z.verdict is not null
$$;

revoke all on function public.mfds_item_name_key(text, boolean), public.mfds_consign_shape(text, text, text)
  from public, anon, authenticated, service_role;

do $form$
declare
  d text := pg_get_functiondef('public.mfds_item_form(text, text, text, text)'::regprocedure);
  a text := $t$    when n ~ '플라스타|플라스터' then 'plaster'$t$;
  b text := $t$    when n ~ '플라스타|플라스터|첩부제' then 'plaster'$t$;
begin
  if position(b in d) > 0 then return; end if;
  if (length(d) - length(replace(d, a, ''))) <> length(a) then
    raise exception '240: mfds_item_form 의 자리를 하나로 찾지 못했다';
  end if;
  execute replace(d, a, b);
end;
$form$;

commit;
