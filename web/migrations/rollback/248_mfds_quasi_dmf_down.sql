-- 248 되돌리기: 의약외품·DMF 표와 함수를 지운다. 다른 함수는 248 이 고친 것이 없어 되돌릴 것이 없다.
begin;
drop function if exists public.mfds_dmf_for_firm(text, integer);
drop function if exists public.mfds_quasi_item_detail(text);
drop function if exists public.mfds_quasi_items_for_firm(text, text, integer, integer);
drop function if exists public.mfds_quasi_dmf_finish(text, date, integer, integer);
drop function if exists public.mfds_dmf_upsert(jsonb, date);
drop function if exists public.mfds_quasi_item_upsert(jsonb, date);
drop table if exists public.mfds_dmf;
drop table if exists public.mfds_quasi_item;
delete from public.mfds_permit_sync_state where job in ('quasi', 'dmf');
commit;
