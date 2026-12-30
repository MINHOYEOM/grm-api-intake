-- 246 되돌리기. 표를 함께 지운다(원천에서 다시 받을 수 있다. foreign_firm_link 의 확인 기록은 먼저 내보낼 것).
drop function if exists public.foreign_firms_for_entp(text);
drop function if exists public.foreign_permit_items(text, text, integer, integer);
drop function if exists public.foreign_firm_search(text, integer);
drop function if exists public.foreign_firm_link_put(jsonb, date);
drop function if exists public.foreign_firm_link_sources();
drop function if exists public.foreign_permit_finish(text, date, date, integer);
drop function if exists public.foreign_permit_gone(text, text[], date);
drop function if exists public.foreign_permit_upsert(jsonb, date);
drop function if exists public.foreign_permit_shas(text, text, integer);
drop table if exists public.foreign_permit_state;
drop table if exists public.foreign_firm_link;
drop table if exists public.foreign_permit_firm;
drop table if exists public.foreign_permit_item;
drop function if exists public.foreign_permit_base(text, text);
