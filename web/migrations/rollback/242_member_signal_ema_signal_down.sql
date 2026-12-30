-- 242 되돌리기 — 목록 함수의 두 자리를 빼고 242 가 만든 함수와 표를 지운다. 239 보다 먼저 내린다.
-- 표는 EMA 원문에서 다시 만드는 것이라 지워도 잃는 자료가 없다(다시 켜면 그해 권고 PDF 를 처음부터 읽는다).
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$      union all
      -- 242 유럽 EMA 안전성 신호 권고
      select c.pub, c.oid, c.obj from public.member_signal_ema_signal(array(select item_seq from prods)) c
$t$),
    (2, $t$      -- 242: EMA 신호 권고를 끝까지 확인한 시각. 매주 본다 — 9일이 지나면 late
      (select jsonb_build_object('name', '유럽 EMA 안전성 신호 권고', 'name_en', 'EMA safety signal recommendations', 'kinds', '["limit"]'::jsonb,
                                 'ok_at', max(st.state -> 'last_ok' ->> 'at'),
                                 'late', coalesce(max((st.state -> 'last_ok' ->> 'at')::timestamptz) < now() - interval '9 days', true))
         from public.mfds_permit_sync_state st where st.job = 'ema_signal'),
$t$)) v(n, old) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '242 되돌리기: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, '');
  end loop;
  execute d;
end;
$patch$;

drop function if exists public.member_signal_ema_signal(text[]);
drop function if exists public.ema_signal_replace(jsonb, jsonb, boolean);
drop function if exists public.ema_signal_state();
drop table if exists public.ema_signal;
delete from public.mfds_permit_sync_state where job = 'ema_signal';

commit;
