-- 249 되돌리기. 246 의 읽기 함수를 다시 닫고 249 가 만든 함수를 지운다. 표와 자료는 그대로다. 화면을 먼저 내린 뒤 실행한다.
begin;
revoke all on function public.foreign_firm_search(text, integer) from public, anon, authenticated;
revoke all on function public.foreign_permit_items(text, text, integer, integer, text) from public, anon, authenticated;
revoke all on function public.foreign_made_items(text, text, integer, integer) from public, anon, authenticated;
revoke all on function public.foreign_firms_for_entp(text) from public, anon, authenticated;
drop function if exists public.foreign_signals_for_firm(text, text, integer, integer);
drop function if exists public.foreign_signals_for_entp(text, integer, integer);
drop function if exists public.foreign_items_for_entp(text, text, text, integer, integer, text);
drop function if exists public.foreign_counts_for_entp(text);
drop function if exists public.foreign_firm_find(text, integer);
drop function if exists public.foreign_signals_of(jsonb, integer, integer);
drop function if exists public.foreign_member_rows(text);
drop function if exists public.foreign_member_links(text);
drop function if exists public.foreign_holder_key(text);
commit;
