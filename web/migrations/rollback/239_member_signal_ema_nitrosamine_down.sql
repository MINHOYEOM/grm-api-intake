-- 239 되돌리기 — 목록 함수의 두 자리를 앞의 글로 바꾸고 239 가 만든 함수와 표를 지운다. 238 보다 먼저 내린다.
-- 표는 EMA 원문에서 매주 다시 만드는 것이라 지워도 잃는 자료가 없다.
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$      union all
      -- 239 유럽 EMA 니트로사민 허용량 표에 오른 성분
      select c.pub, c.oid, c.obj from public.member_signal_ema(array(select item_seq from prods)) c
$t$, ''),
    (2, $t$      -- 239: EMA 표를 끝까지 읽은 시각. 매주 받는다 — 9일이 지나면 late
      (select jsonb_build_object('name', '유럽 EMA 니트로사민 허용량 표', 'name_en', 'EMA nitrosamine intake table', 'kinds', '["limit"]'::jsonb,
                                 'ok_at', max(st.state -> 'last_ok' ->> 'at'),
                                 'late', coalesce(max((st.state -> 'last_ok' ->> 'at')::timestamptz) < now() - interval '9 days', true))
         from public.mfds_permit_sync_state st where st.job = 'ema_nitrosamine'),
$t$, '')) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '239 되돌리기: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

drop function if exists public.ema_nitrosamine_report();
drop function if exists public.member_signal_ema(text[]);
drop function if exists public.ema_nitrosamine_replace(jsonb, jsonb);
drop function if exists public.ema_ingr_same(text, text);
drop function if exists public.ema_ingr_parts(text);
drop table if exists public.ema_nitrosamine_limit;
drop table if exists public.ema_nitrosamine_name;
delete from public.mfds_permit_sync_state where job = 'ema_nitrosamine';

commit;
