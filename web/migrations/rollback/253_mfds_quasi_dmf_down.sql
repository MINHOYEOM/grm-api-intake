-- 253 되돌리기: 원료 처분 판정을 248 의 글로 되돌리고, 의약외품·DMF 표와 함수를 지운다.
begin;
do $patch$
declare
  old text := $t$and r.title ~ '원료의약품|[0-9]{8}-[0-9]{2,3}-[A-Z]-[0-9]') as api,$t$;
  new text := $t$and (r.title ~ '원료의약품' or cardinality(public.mfds_api_reg_nos(r.title)) > 0)) as api,$t$;
  d text;
begin
  if to_regprocedure('public.member_signal_list_for(uuid, text)') is null then return; end if;
  d := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  if position(new in d) > 0 then execute replace(d, new, old); end if;
end;
$patch$;
drop function if exists public.mfds_api_reg_nos(text);
drop function if exists public.mfds_dmf_for_firm(text, integer, integer);
drop function if exists public.mfds_dmf_for_firm(text, integer);
drop function if exists public.mfds_quasi_item_detail(text);
drop function if exists public.mfds_quasi_items_for_firm(text, text, integer, integer);
drop function if exists public.mfds_quasi_dmf_finish(text, date, integer, integer, text[]);
drop function if exists public.mfds_quasi_dmf_finish(text, date, integer, integer);
drop function if exists public.mfds_dmf_upsert(jsonb, date);
drop function if exists public.mfds_quasi_item_upsert(jsonb, date);
drop table if exists public.mfds_dmf;
drop table if exists public.mfds_quasi_item;
delete from public.mfds_permit_sync_state where job in ('quasi', 'dmf');
commit;
