-- 241 되돌리기 — 목록 함수에서 약전 각조 자리를 빼고 241 이 만든 함수와 표를 지운다. 239 보다 먼저 내린다.
-- 표의 줄은 241 파일에 그대로 있다. 그 뒤에 넣은 고시가 있으면 먼저 적어 둔다.
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  a text := $t$      union all
      -- 241 약전 고시에서 시험이 달라진 원료 각조
      select c.pub, c.oid, c.obj from public.member_signal_kp(array(select item_seq from prods)) c
$t$;
begin
  if (length(d) - length(replace(d, a, ''))) <> length(a) then
    raise exception '241 되돌리기: member_signal_list_for 의 자리를 하나로 찾지 못했다';
  end if;
  execute replace(d, a, '');
end;
$patch$;

drop function if exists public.member_signal_kp(text[]);
drop function if exists public.mfds_kp_materials(text);
drop table if exists public.kp_monograph_change;

commit;
