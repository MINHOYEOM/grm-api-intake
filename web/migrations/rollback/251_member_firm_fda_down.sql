-- 251 되돌리기: 해외 시그널 함수를 249·250 의 것으로 되돌리고 member_firm_fda 를 지운다. 249·250 보다 먼저 내린다.
-- 씨앗 줄은 251 파일에 있다. 손으로 더한 줄이 있으면 먼저 옮겨 적는다.

begin;

do $patch$
declare
  d text := replace(pg_get_functiondef('public.foreign_signals_of(jsonb, integer, integer)'::regprocedure), E'\r\n', E'\n');
  p text[] := array[
    [$t$    select x.country, x.holder_key, x.name, x.grp, x.fei
$t$,
     $t$    select x.country, x.holder_key, x.name, x.grp
$t$],
    [$t$      from jsonb_to_recordset(p_firms) as x(country text, holder_key text, name text, grp text, fei text) where x.holder_key <> ''),
  ff as materialized (select fei, min(grp) as grp from f where fei <> '' group by fei),   -- 251: 사람이 확인한 FDA 시설
$t$,
     $t$      from jsonb_to_recordset(p_firms) as x(country text, holder_key text, name text, grp text) where x.holder_key <> ''),
$t$],
    [$t$    select holder_key, (array_agg(name order by (grp = 'own') desc nulls last, country desc) filter (where name is not null))[1] as name,
$t$,
     $t$    select holder_key, (array_agg(name order by (grp = 'own') desc nulls last, country desc))[1] as name,
$t$],
    [$t$    select e.event_id, e.event_kind, 'company', case when s.fei is null then 'firm_name' else 'fei' end, e.event_date, r.title, e.firm_name, coalesce(c.grp, s.grp), c.name, '[]', '[]', '[]',
$t$,
     $t$    select e.event_id, e.event_kind, 'company', 'firm_name', e.event_date, r.title, e.firm_name, c.grp, c.name, '[]', '[]', '[]',
$t$],
    [$t$      left join fk c on c.holder_key = e.k
      left join ff s on s.fei = e.fei and e.match_basis = 'fei'
$t$,
     $t$      join fk c on c.holder_key = e.k
$t$],
    [$t$     where g.n > 0 and (c.holder_key is not null or s.fei is not null)
$t$,
     $t$     where g.n > 0
$t$],
    [$t$             where e.event_kind in ('fda_483', 'fda_warning_letter') and (public.foreign_holder_key(e.firm_name) in (select holder_key from fk)
               or e.match_basis = 'fei' and e.fei in (select fei from ff)) offset 0) e
$t$,
     $t$             where e.event_kind in ('fda_483', 'fda_warning_letter') offset 0) e
$t$],
    [$t$             coalesce(c.grp, s.grp), c.name, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, null::text, null::text, null::text, null::text,
$t$,
     $t$             c.grp, c.name, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, null::text, null::text, null::text, null::text,
$t$],
    [$t$        left join fk c on c.holder_key = public.foreign_holder_key(l.firm_name)
        left join ff s on s.fei = k.fei
$t$,
     $t$        join fk c on c.holder_key = public.foreign_holder_key(l.firm_name)
$t$],
    [$t$       where k.kind = 'fda_import_alert' and k.basis in ('name_address', 'name_zip', 'by_hand_address') and (c.holder_key is not null or s.fei is not null)
$t$,
     $t$       where k.kind = 'fda_import_alert' and k.basis in ('name_address', 'name_zip', 'by_hand_address')
$t$]];
begin
  if position('ff as materialized' in d) = 0 then return; end if;
  for i in 1 .. array_length(p, 1) loop
    if length(d) - length(replace(d, p[i][1], '')) <> length(p[i][1]) then
      raise exception '251: foreign_signals_of 의 %번째 자리를 하나로 찾지 못했다', i;
    end if;
    d := replace(d, p[i][1], p[i][2]);
  end loop;
  execute d;
end;
$patch$;

create or replace function public.foreign_signals_for_entp(p_entp_key text, p_limit integer default 50, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select public.foreign_signals_of(coalesce((select jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name, 'grp', grp))
                                               from public.foreign_member_links(p_entp_key)), '[]'::jsonb), p_limit, p_offset)
         || jsonb_build_object('checked', public.foreign_source_checks());
$$;

revoke all on function public.foreign_signals_of(jsonb, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_signals_of(jsonb, integer, integer) to service_role;
revoke all on function public.foreign_signals_for_entp(text, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_signals_for_entp(text, integer, integer) to authenticated, service_role;

drop table if exists public.member_firm_fda;

commit;
