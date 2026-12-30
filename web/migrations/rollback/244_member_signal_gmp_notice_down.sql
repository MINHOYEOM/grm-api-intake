-- 244 되돌리기 — 목록 함수의 두 자리를 앞의 것으로 돌리고, 244 가 만든 함수와 표를 지운다. 243 보다 먼저 내린다.
-- 표의 줄은 244 파일에서 다시 넣는 것이라 지워도 잃는 자료가 없다.
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$      union all
      -- 244 제조소의 적합판정서에 맞는 GMP 고시
      select c.pub, c.oid, c.obj from public.member_signal_gmp_notice(array(select k from fkeys)) c
$t$, ''),
    (2, $t$'MFDS GMP certificates', 'kinds', '["term", "regs"]'::jsonb,$t$, $t$'MFDS GMP certificates', 'kinds', '["term"]'::jsonb,$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '244 되돌리기: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

drop function if exists public.member_signal_gmp_notice(text[]);
drop table if exists public.gmp_notice;

commit;
