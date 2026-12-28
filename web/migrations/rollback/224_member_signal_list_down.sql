-- 224 되돌리기
drop function if exists public.mfds_member_signal_load(jsonb);
drop function if exists public.mfds_member_signal_counts();
drop function if exists public.mfds_member_signal_fingerprint(text);
drop function if exists public.member_signal_list(text);
drop function if exists public.member_signal_list_for(uuid, text);
drop function if exists public.mfds_name_key(text);
drop table if exists public.mfds_member_signal_target;
drop table if exists public.mfds_member_signal;
