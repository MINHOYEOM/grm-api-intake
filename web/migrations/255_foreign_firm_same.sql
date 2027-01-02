-- 255 같은 해외 회사의 두 표기를 하나로 읽기 (2027-01-01, 미적용)
--
-- 앞선 것: 246(저장층)·249(회원용 읽기)·250. 251~254 는 없어도 된다.
-- 무엇: 미국 자료 둘은 회사 이름을 다르게 적는다(허가 자료 'ACME', 판매 목록 'Acme, Inc.'). 그래서 같은 회사가 찾기에 두 줄로 나오고 제품도 나뉜다.
--   표 foreign_firm_same 에 '다른 표기 → 대표 이름'을 한 줄씩 두고, 찾기·품목·FDA 자료가 묶인 이름을 모두 읽는다. 대표는 판매 목록 쪽 이름이다.
-- 자동으로 묶는 조건(모두):
--   ① 허가 자료의 이름과 판매 목록의 이름이 같은 NDA·ANDA·BLA 번호를 2개 이상 적었다
--   ② 그 가운데 판매 목록에서 원 포장 회사로 표시된 것이 있다(재포장 회사 제외)
--   ③ 끝의 법인 표기(inc·llc·ltd 등)만 떼면 이름이 글자까지 같다
--   ④ 그런 짝이 하나뿐이고, 두 이름에 법인 표기가 함께 적혀 있지 않다
--   ★허가번호가 같다는 것만으로는 묶지 않는다. 재포장·판매 회사도 라벨에 남의 허가번호를 적는다.
-- foreign_permit_finish 가 미국 자료를 넣을 때마다 다시 계산한다. 조건이 깨진 자동 줄은 지운다.
-- 사람이 정한 줄: confirmed(묶음)·rejected(묶지 않음). 자동이 덮지도 지우지도 않는다. 넣은 뒤 select foreign_firm_same_refresh(오늘) 을 실행한다.
-- 건드리지 않는 것: foreign_firm_link(국내 회사 잇기)와 그것으로 읽는 함수. 회원이 이미 등록한 회사 열쇠는 어느 표기든 그대로 쓸 수 있다.
-- 246·249·250 을 다시 적용하면 바꾼 자리가 지워진다. 255 를 이어서 실행한다.
-- 되돌리기: rollback/255_foreign_firm_same_down.sql. 250·249·246 보다 먼저 내린다.

begin;

create table if not exists public.foreign_firm_same (
  country        text not null,
  holder_key     text not null,            -- 다른 표기
  group_key      text not null,            -- 대표 이름의 열쇠
  status         text not null check (status in ('auto', 'confirmed', 'rejected')),
  shared_permits integer,                  -- 두 이름이 함께 적은 허가번호 수
  evidence_url   text check (evidence_url like 'https://%'),
  checked_on     date not null,
  n_permits integer, n_other integer, n_unmarked integer, n_discontinued integer, n_tentative integer,   -- 묶음 전체의 수(foreign_permit_firm 과 같은 규칙)
  primary key (country, holder_key),
  check (holder_key <> '' and group_key <> '' and holder_key <> group_key),
  check (status = 'auto' or evidence_url is not null)
);
create index if not exists foreign_firm_same_group_idx on public.foreign_firm_same (country, group_key);
alter table public.foreign_firm_same enable row level security;
revoke all on table public.foreign_firm_same from public, anon, authenticated;
grant select, insert, update, delete on table public.foreign_firm_same to service_role;

-- 이름 하나가 든 묶음의 모든 이름(대표 포함). 묶음이 없으면 자신만.
create or replace function public.foreign_firm_keys(p_country text, p_holder_key text)
returns setof text
language sql
stable
set search_path = public
as $$
  with s as (
    select x.holder_key, x.group_key from public.foreign_firm_same x
     where x.country = p_country and x.status in ('auto', 'confirmed')
       and exists (select 1 from public.foreign_permit_firm f where f.country = x.country and f.holder_key = x.group_key)),
  m as (select coalesce((select s.group_key from s where s.holder_key = p_holder_key), p_holder_key) as k)
  select k from m union select s.holder_key from s join m on s.group_key = m.k
$$;

create or replace function public.foreign_firm_same_refresh(p_today date)
returns jsonb
language plpgsql
set search_path = public
as $$
declare v_pairs jsonb; v_gone integer; v_put integer;
begin
  with p as materialized (
    select x.*, regexp_replace(x.holder_key, '( (inc|corp|co|ltd|llc|lp|llp|plc|gmbh|ag|sa|spa|bv|nv|kk|ab|srl|sas|pvt|private|as|oy|kg|kgaa))+$', '') as core
      from (select i.source, i.permit_no, i.holder_key, bool_or(i.is_original_packager is true) as orig
              from public.foreign_permit_item i
             where i.country = 'US' and i.gone_on is null and i.holder_key <> '' and i.source in ('us_drugsfda', 'us_ndc')
               and public.foreign_permit_base(i.country, i.permit_no) is not null
             group by 1, 2, 3) x),
  b as (   -- 허가번호와 이름을 함께 묶어 견준다(두 이름끼리 먼저 이으면 운영에서 33초 걸렸다)
    select permit_no, core, array_agg(holder_key) filter (where source = 'us_drugsfda') as d,
           array_agg(holder_key) filter (where source = 'us_ndc') as n, array_agg(orig) filter (where source = 'us_ndc') as o
      from p group by 1, 2),
  s as (
    select b.core, x.d, y.n, count(*)::integer as shared, bool_or(y.o) as orig
      from b cross join lateral unnest(b.d) x(d) cross join lateral unnest(b.n, b.o) y(n, o)
     where x.d <> y.n group by 1, 2, 3),
  u as (select s.*, count(*) over (partition by s.core) as pairs from s where s.orig)
  select coalesce(jsonb_agg(jsonb_build_object('d', u.d, 'n', u.n, 'shared', u.shared)), '[]') into v_pairs
    from u where u.pairs = 1 and u.shared >= 2 and not (u.d <> u.core and u.n <> u.core)
     -- 사람이 정한 이름은 자동으로 묶지 않는다
     and not exists (select 1 from public.foreign_firm_same h
                      where h.country = 'US' and h.status <> 'auto' and (h.holder_key in (u.d, u.n) or h.group_key = u.d));

  delete from public.foreign_firm_same t where t.country = 'US' and t.status = 'auto'
     and not exists (select 1 from jsonb_to_recordset(v_pairs) x(d text, n text) where x.d = t.holder_key and x.n = t.group_key);
  get diagnostics v_gone = row_count;
  insert into public.foreign_firm_same as t (country, holder_key, group_key, status, shared_permits, checked_on)
  select 'US', x.d, x.n, 'auto', x.shared, p_today from jsonb_to_recordset(v_pairs) x(d text, n text, shared integer)
  on conflict (country, holder_key) do update set shared_permits = excluded.shared_permits, checked_on = excluded.checked_on
    where t.status = 'auto';
  get diagnostics v_put = row_count;

  if exists (select 1 from public.foreign_firm_same a join public.foreign_firm_same b on b.country = a.country and b.holder_key = a.group_key
              where a.status in ('auto', 'confirmed') and b.status in ('auto', 'confirmed')) then
    raise exception 'foreign_firm_same: 대표 이름이 다른 이름으로 다시 묶여 있다';
  end if;

  update public.foreign_firm_same t
     set n_permits = c.n_permits, n_other = c.n_other, n_unmarked = c.n_unmarked, n_discontinued = c.n_discontinued, n_tentative = c.n_tentative
    from (select country, k,
                 count(*) filter (where live and has_permit and not unmarked) as n_permits, count(*) filter (where live and not has_permit and not unmarked) as n_other,
                 count(*) filter (where live and unmarked) as n_unmarked,
                 count(*) filter (where not live and stopped) as n_discontinued, count(*) filter (where not live and not stopped) as n_tentative
            from (select i.country, g.k, public.foreign_permit_base(i.country, i.permit_no) is not null as has_permit,
                         coalesce(public.foreign_permit_base(i.country, i.permit_no), i.source || ':' || i.product_key) as base,
                         bool_and(i.is_original_packager is false) filter (where i.is_active) as unmarked, bool_or(i.is_active) as live,
                         bool_or(public.foreign_permit_status(i.source, i.is_active, i.status_raw) = 'discontinued') as stopped
                    from (select s.country, s.group_key as k, s.holder_key from public.foreign_firm_same s where s.status in ('auto', 'confirmed')
                          union select s.country, s.group_key, s.group_key from public.foreign_firm_same s where s.status in ('auto', 'confirmed')) g
                    join public.foreign_permit_item i on i.country = g.country and i.holder_key = g.holder_key
                   where i.gone_on is null and public.foreign_permit_status(i.source, i.is_active, i.status_raw) is not null
                   group by 1, 2, 3, 4) z group by 1, 2) c
   where t.country = c.country and t.group_key = c.k and t.status in ('auto', 'confirmed');
  return jsonb_build_object('auto', jsonb_array_length(v_pairs), 'written', v_put, 'removed', v_gone);
end;
$$;

revoke all on function public.foreign_firm_keys(text, text) from public, anon, authenticated;
revoke all on function public.foreign_firm_same_refresh(date) from public, anon, authenticated;
grant execute on function public.foreign_firm_keys(text, text) to service_role;
grant execute on function public.foreign_firm_same_refresh(date) to service_role;

do $patch$
declare
  d text;
  p text[] := array[
    ['foreign_permit_finish(text, date, date, integer)',
$t$  insert into public.foreign_permit_state as s (source, last_ok, source_updated, n_items)
$t$,
$t$  if c = 'US' then perform public.foreign_firm_same_refresh(p_today); end if;   -- 255
  insert into public.foreign_permit_state as s (source, last_ok, source_updated, n_items)
$t$],
    ['foreign_firm_search(text, integer)',
$t$    select f.* from public.foreign_permit_firm f, q
     where char_length(q.s) >= 2
       and (f.holder_key like '%' || q.s || '%' or lower(f.holder_name) like '%' || q.s || '%')
     order by f.n_permits + f.n_other desc, f.n_unmarked desc, f.n_discontinued desc, f.holder_key, f.country
$t$,
$t$    select f.country, f.holder_key, f.holder_name, coalesce(g.n_permits, f.n_permits) as n_permits, coalesce(g.n_other, f.n_other) as n_other,
           coalesce(g.n_unmarked, f.n_unmarked) as n_unmarked, coalesce(g.n_discontinued, f.n_discontinued) as n_discontinued,
           coalesce(g.n_tentative, f.n_tentative) as n_tentative
      from (select distinct x.country, coalesce(m.holder_key, x.holder_key) as k   -- 255: 묶인 이름은 대표 이름 한 줄로
              from public.foreign_permit_firm x
              left join public.foreign_firm_same s on s.country = x.country and s.holder_key = x.holder_key and s.status in ('auto', 'confirmed')
              left join public.foreign_permit_firm m on m.country = s.country and m.holder_key = s.group_key
             cross join q
             where char_length(q.s) >= 2
               and (x.holder_key like '%' || q.s || '%' or lower(x.holder_name) like '%' || q.s || '%')) h
      join public.foreign_permit_firm f on f.country = h.country and f.holder_key = h.k
      left join lateral (select s.* from public.foreign_firm_same s where s.country = f.country and s.group_key = f.holder_key
                            and s.status in ('auto', 'confirmed') and s.n_permits is not null limit 1) g on true
     order by coalesce(g.n_permits, f.n_permits) + coalesce(g.n_other, f.n_other) desc, coalesce(g.n_unmarked, f.n_unmarked) desc,
              coalesce(g.n_discontinued, f.n_discontinued) desc, f.holder_key, f.country
$t$],
    ['foreign_firm_find(text, integer)',
$t$where i.country = x.j->>'country' and i.holder_key = x.j->>'holder_key' and i.gone_on is null$t$,
$t$where i.country = x.j->>'country' and i.holder_key = any(array(select public.foreign_firm_keys(x.j->>'country', x.j->>'holder_key'))) and i.gone_on is null$t$],
    ['foreign_firm_find(text, integer)',
$t$coalesce(jsonb_agg(l.entp_key order by l.entp_key), '[]'::jsonb)$t$,
$t$coalesce(jsonb_agg(distinct l.entp_key), '[]'::jsonb)$t$],
    ['foreign_firm_find(text, integer)',
$t$where l.country = x.j->>'country' and l.holder_key = x.j->>'holder_key' and$t$,
$t$where l.country = x.j->>'country' and l.holder_key = any(array(select public.foreign_firm_keys(x.j->>'country', x.j->>'holder_key'))) and$t$],
    ['foreign_permit_items(text, text, integer, integer, text)',
$t$i.holder_key = p_holder_key and p_holder_key <> ''$t$,
$t$i.holder_key = any(array(select public.foreign_firm_keys(p_country, p_holder_key))) and p_holder_key <> ''$t$],
    ['foreign_signals_for_firm(text, text, integer, integer)',
$t$where country = p_country and holder_key = p_holder_key)$t$,
$t$where country = p_country and holder_key = any(array(select public.foreign_firm_keys(p_country, p_holder_key))))$t$]];
begin
  for i in 1 .. array_length(p, 1) loop
    d := replace(pg_get_functiondef(('public.' || p[i][1])::regprocedure), E'\r\n', E'\n');
    if position(p[i][3] in d) > 0 then continue; end if;
    if length(d) - length(replace(d, p[i][2], '')) <> length(p[i][2]) then
      raise exception '255: % 에서 바꿀 자리를 하나로 찾지 못했다', p[i][1];
    end if;
    execute replace(d, p[i][2], p[i][3]);
  end loop;
end;
$patch$;

select public.foreign_firm_same_refresh((now() at time zone 'Asia/Seoul')::date);

commit;
