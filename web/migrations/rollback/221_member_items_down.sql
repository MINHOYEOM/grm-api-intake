-- 221 되돌리기. ★회원이 담은 회사·제품·원료·메모·답도 함께 지워진다.
begin;
drop function if exists public.member_data_clear();
drop function if exists public.member_answer_list(text);
drop function if exists public.member_answer_remove(text, text[], text);
drop function if exists public.member_answer_set(text, text[], text, text);
drop function if exists public.member_note_list();
drop function if exists public.member_note_remove(text[]);
drop function if exists public.member_note_set(text, text, text);
drop function if exists public.member_item_list();
drop function if exists public.member_item_remove(text, text[]);
drop function if exists public.member_item_add(jsonb);
drop table if exists public.member_answer;
drop table if exists public.member_note;
drop table if exists public.member_item;
drop function if exists private.enforce_member_answer_cap();
drop function if exists private.enforce_member_note_cap();
drop function if exists private.enforce_member_item_cap();
commit;
