-- 243 되돌리기 — 목록 함수의 두 자리를 242 의 것으로 돌리고, 영국 줄과 243 이 만든 함수를 지운다. 242 보다 먼저 내린다.
-- 영국 줄은 mhra_signals.py 의 RULES 에서 다시 넣는 것이라 지워도 잃는 자료가 없다.
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$      select c.pub, c.oid, public.mhra_signal_joined(c.oid, c.obj) from public.member_signal_ema_signal(array(select item_seq from prods)) c
      union all
      -- 243 영국 MHRA 안전성 안내
      select c.pub, c.oid, c.obj from public.member_signal_mhra(array(select item_seq from prods)) c
$t$, $t$      select c.pub, c.oid, c.obj from public.member_signal_ema_signal(array(select item_seq from prods)) c
$t$),
    (2, $t$      -- 243: MHRA 안전성 안내 목록을 확인한 시각. 매주 본다 — 9일이 지나면 late
      (select jsonb_build_object('name', '영국 MHRA 안전성 안내', 'name_en', 'MHRA Drug Safety Update', 'kinds', '["limit"]'::jsonb,
                                 'ok_at', max(st.state -> 'last_ok' ->> 'at'),
                                 'late', coalesce(max((st.state -> 'last_ok' ->> 'at')::timestamptz) < now() - interval '9 days', true))
         from public.mfds_permit_sync_state st where st.job = 'mhra_signal'),
$t$, '')) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '243 되돌리기: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

drop function if exists public.member_signal_mhra(text[]);
drop function if exists public.mhra_signal_joined(text, jsonb);
drop function if exists public.mhra_signal_ref(public.ema_signal);
drop function if exists public.mhra_signal_replace(jsonb, boolean);
delete from public.ema_signal where id like 'mhra:%';
alter table public.ema_signal drop constraint if exists ema_signal_id_check;
alter table public.ema_signal add constraint ema_signal_id_check check (id ~ '^\d{4,6}@20\d\d-\d\d$');
delete from public.mfds_permit_sync_state where job = 'mhra_signal';

commit;
