-- 255 되돌리기: 해외 회사를 적힌 이름마다 따로 읽는다. 250·249·246 보다 먼저 내린다.
-- 사람이 정한 줄(confirmed·rejected)이 있으면 먼저 옮겨 적는다.

begin;

do $patch$
declare
  d text;
  p text[] := array[
    ['foreign_permit_finish(text, date, date, integer)',
$t$  if c = 'US' then perform public.foreign_firm_same_refresh(p_today); end if;   -- 255
  insert into public.foreign_permit_state as s (source, last_ok, source_updated, n_items)
$t$,
$t$  insert into public.foreign_permit_state as s (source, last_ok, source_updated, n_items)
$t$],
    ['foreign_firm_search(text, integer)',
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
$t$,
$t$    select f.* from public.foreign_permit_firm f, q
     where char_length(q.s) >= 2
       and (f.holder_key like '%' || q.s || '%' or lower(f.holder_name) like '%' || q.s || '%')
     order by f.n_permits + f.n_other desc, f.n_unmarked desc, f.n_discontinued desc, f.holder_key, f.country
$t$],
    ['foreign_firm_find(text, integer)',
$t$where i.country = x.j->>'country' and i.holder_key = any(array(select public.foreign_firm_keys(x.j->>'country', x.j->>'holder_key'))) and i.gone_on is null$t$,
$t$where i.country = x.j->>'country' and i.holder_key = x.j->>'holder_key' and i.gone_on is null$t$],
    ['foreign_firm_find(text, integer)',
$t$coalesce(jsonb_agg(distinct l.entp_key), '[]'::jsonb)$t$,
$t$coalesce(jsonb_agg(l.entp_key order by l.entp_key), '[]'::jsonb)$t$],
    ['foreign_firm_find(text, integer)',
$t$where l.country = x.j->>'country' and l.holder_key = any(array(select public.foreign_firm_keys(x.j->>'country', x.j->>'holder_key'))) and$t$,
$t$where l.country = x.j->>'country' and l.holder_key = x.j->>'holder_key' and$t$],
    ['foreign_permit_items(text, text, integer, integer, text)',
$t$i.holder_key = any(array(select public.foreign_firm_keys(p_country, p_holder_key))) and p_holder_key <> ''$t$,
$t$i.holder_key = p_holder_key and p_holder_key <> ''$t$],
    ['foreign_signals_for_firm(text, text, integer, integer)',
$t$where country = p_country and holder_key = any(array(select public.foreign_firm_keys(p_country, p_holder_key))))$t$,
$t$where country = p_country and holder_key = p_holder_key)$t$]];
begin
  for i in 1 .. array_length(p, 1) loop
    d := replace(pg_get_functiondef(('public.' || p[i][1])::regprocedure), E'\r\n', E'\n');
    if position(p[i][3] in d) > 0 and position(p[i][3] in p[i][2]) = 0 then continue; end if;
    if length(d) - length(replace(d, p[i][2], '')) <> length(p[i][2]) then
      raise exception '255: % 에서 바꿀 자리를 하나로 찾지 못했다', p[i][1];
    end if;
    execute replace(d, p[i][2], p[i][3]);
  end loop;
end;
$patch$;

drop function if exists public.foreign_firm_same_refresh(date);
drop function if exists public.foreign_firm_keys(text, text);
drop table if exists public.foreign_firm_same;

commit;
