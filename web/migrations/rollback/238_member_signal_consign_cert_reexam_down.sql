-- 238 되돌리기 — 목록 함수의 네 자리와 mfds_item_form 의 한 줄을 앞의 글로 바꾸고, 238 이 만든 함수와 표를 지운다.
-- 순서: 238 → 237 → 236 → 235 로 거꾸로 내린다. 표 mfds_signal_stop 은 원문에서 매일 다시 만드는 것이라 지워도 잃는 자료가 없다.
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  for x in select * from (values
    (1, $t$      union all
      -- 238 위탁 제조소 처분 · 자기 적합판정서 만료 예정 · 재심사 종료
      select c.pub, c.oid, c.obj from consign c
      union all
      select c.pub, c.oid, c.obj from public.member_signal_certs(array(select k from fkeys)) c
      union all
      select c.pub, c.oid, c.obj from public.member_signal_reexams(array(select item_seq from prods)) c
      ) all_items), '[]'::jsonb));$t$, $t$      ) all_items), '[]'::jsonb));$t$),
    (2, $t$      -- 238: 마지막으로 끝까지 받은 적합판정서 목록. 매달 2일에 받는다 — 그 달 것이 없으면 late(하루 여유)
      (select jsonb_build_object('name', '식약처 GMP 적합판정서', 'name_en', 'MFDS GMP certificates', 'kinds', '["term"]'::jsonb,
                                 'ok_at', max(sn.created_at),
                                 'late', coalesce(max(sn.snapshot_on) < date_trunc('month', (now() at time zone 'Asia/Seoul')::date - 2)::date + 1, true))
         from public.mfds_gmp_cert_snapshot sn where sn.complete),
      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$, $t$      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각$t$),
    (3, $t$  ), consign as materialized (
    -- 238 위탁 제조소가 받은 처분
    select * from public.member_signal_consign(array(select item_seq from prods))
  ), own as ($t$, $t$  ), own as ($t$),
    (4, $t$    select * from own_all o where o.pub
       -- 238: 위탁사 제품으로 이름이 나온 처분은 위탁 제조소 줄에 그 제품이 모두 있으면 두 번 보이지 않는다
       and not (o.scopes is null and not o.unlisted and o.check_seqs is null and o.seqs is not null
                and exists (select 1 from consign c where o.raw_signal_id = any(c.raws) and c.seqs @> o.seqs))
  )$t$, $t$    select * from own_all where pub
  )$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '238 되돌리기: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

do $form$
declare
  d text := pg_get_functiondef('public.mfds_item_form(text, text, text, text)'::regprocedure);
  a text := $t$    when n ~ '서방|지속|(엑스엘|엑스알|씨알|에스알|CR|SR|XR|XL)\s*(정|캡슐|캅셀)' or$t$;
  b text := $t$    when n ~ '서방|지속' or$t$;
begin
  if (length(d) - length(replace(d, a, ''))) <> length(a) then
    raise exception '238 되돌리기: mfds_item_form 의 자리를 하나로 찾지 못했다';
  end if;
  execute replace(d, a, b);
end;
$form$;

drop function if exists public.mfds_consign_report();
drop function if exists public.member_signal_consign(text[]);
drop function if exists public.member_consign_links(text[]);
drop function if exists public.member_signal_certs(text[]);
drop function if exists public.member_signal_reexams(text[]);
drop function if exists public.mfds_signal_stop_replace(jsonb, integer);
drop function if exists public.mfds_consign_keys(text);
drop table if exists public.mfds_signal_stop;

commit;
