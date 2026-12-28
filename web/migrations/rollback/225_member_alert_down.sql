-- 회원 알림 메일 되돌리기. 보낸 기록과 켬·끔이 함께 지워진다. member_data_clear 는 221 의 것으로 돌린다.
begin;
drop function if exists public.member_alert_inputs(uuid, integer);
drop function if exists public.member_alert_prune();
drop function if exists public.member_alert_status();
drop function if exists public.member_alert_set(boolean, text);
create or replace function public.member_data_clear() returns integer
language plpgsql security invoker set search_path = '' as $$
declare a integer; b integer; c integer;
begin
  if auth.uid() is null then raise exception 'member_data: sign in' using errcode = '42501'; end if;
  delete from public.member_item m where m.user_id = auth.uid();
  get diagnostics a = row_count;
  delete from public.member_note m where m.user_id = auth.uid();
  get diagnostics b = row_count;
  delete from public.member_answer m where m.user_id = auth.uid();
  get diagnostics c = row_count;
  return a + b + c;
end $$;
drop table if exists public.member_alert_pref;
drop table if exists public.member_alert_mail;
commit;
