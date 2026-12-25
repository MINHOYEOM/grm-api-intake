-- 215 되돌리기. findings·fda_inspections 를 다시 새로 쓰므로 215 와 같은 주의가 필요하다.
begin;
set local lock_timeout = '5s';
set local statement_timeout = '180s';

alter table public.findings
  alter column firm_key set expression as (public.grm_normalize_firm_name(firm_name));
alter table public.fda_inspections
  alter column firm_key set expression as (public.grm_normalize_firm_name(legal_name));

insert into public.firm_alias (alias_key, canonical_key) values ('the wellness pharmacy', 'wellness pharmacy')
on conflict (alias_key) do nothing;

-- 나뉜 키로만 등록한 사람은 원래 키로 옮긴다. 'the wellness pharmacy' 는 별칭이 돌아오므로 그대로 둔다.
update public.firm_watchlist w
   set firm_key = p.old_key
  from (values ('delta pharma (canada)', 'delta pharma'),
               ('custom compounding center (los alamitos)', 'custom compounding center')) as p(new_key, old_key)
 where w.firm_key = p.new_key
   and not exists (select 1 from public.firm_watchlist x where x.user_id = w.user_id and x.firm_key = p.old_key);
delete from public.firm_watchlist
 where firm_key in ('delta pharma (canada)', 'custom compounding center (los alamitos)');

update public.finding_similar_member m
   set firm_key = f.firm_key
  from public.findings f
 where f.finding_id = m.finding_id
   and m.firm_key in ('delta pharma (canada)', 'custom compounding center (los alamitos)');

drop function public.grm_firm_key(text, text, text);
commit;
