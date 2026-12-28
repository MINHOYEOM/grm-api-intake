-- 222 되돌리기: 함수 → 표 순서. 받은 허가 자료가 모두 지워진다(다시 받으면 된다, 원천은 식약처).
drop function if exists public.mfds_permit_items_by_ingredient(text, text, integer, integer);
drop function if exists public.mfds_permit_item_detail(text);
drop function if exists public.mfds_permit_items_for_firm(text, text, integer, integer);
drop function if exists public.mfds_permit_firm_search(text, integer);
drop function if exists public.mfds_permit_seen_since(date);
drop function if exists public.mfds_ingredient_code_upsert(jsonb, date);
drop function if exists public.mfds_permit_upsert(jsonb, boolean, date);
drop table if exists public.mfds_permit_item_change;
drop table if exists public.mfds_permit_sync_state;
drop table if exists public.mfds_ingredient_code;
drop table if exists public.mfds_permit_item;
drop function if exists public.mfds_entp_key(text);
drop function if exists public.mfds_ingr_norm(text);
drop function if exists public.mfds_kst_today();
