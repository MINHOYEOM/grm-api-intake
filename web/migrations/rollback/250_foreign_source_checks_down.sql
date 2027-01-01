-- 250 되돌리기: 해외 시그널 함수 둘을 249 의 것으로 되돌리고 foreign_source_checks 를 없앤다.
-- 적어 둔 확인 시각(mfds_permit_sync_state 의 fda_* 세 줄)은 남는다. 249 를 내릴 때는 이것을 먼저 실행한다.

begin;

create or replace function public.foreign_signals_for_entp(p_entp_key text, p_limit integer default 50, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select public.foreign_signals_of(coalesce((select jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name, 'grp', grp))
                                               from public.foreign_member_links(p_entp_key)), '[]'::jsonb), p_limit, p_offset);
$$;

create or replace function public.foreign_signals_for_firm(p_country text, p_holder_key text, p_limit integer default 50, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select public.foreign_signals_of(coalesce((select jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name))
                                               from public.foreign_permit_firm where country = p_country and holder_key = p_holder_key), '[]'::jsonb), p_limit, p_offset);
$$;

revoke all on function public.foreign_signals_for_entp(text, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_signals_for_entp(text, integer, integer) to authenticated, service_role;
revoke all on function public.foreign_signals_for_firm(text, text, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_signals_for_firm(text, text, integer, integer) to authenticated, service_role;

drop function if exists public.foreign_source_checks();

commit;
