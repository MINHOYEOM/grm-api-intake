-- 254 되돌리기: EMA·MHRA 성분 대조에서 첫 낱말 조건을 뺀다. 결과는 같고 느려진다. 243·242·239 보다 먼저 내린다.

begin;

do $patch$
declare
  f text;
  d text;
  a text := 'on split_part(i.part, '' '', 1) = split_part(n.name, '' '', 1) and public.ema_ingr_same(i.part, n.name)';
  b text := 'on public.ema_ingr_same(i.part, n.name)';
begin
  foreach f in array array['member_signal_ema', 'member_signal_ema_signal', 'member_signal_mhra'] loop
    d := pg_get_functiondef(('public.' || f || '(text[])')::regprocedure);
    if position(a in d) = 0 then continue; end if;
    if length(d) - length(replace(d, a, '')) <> length(a) then
      raise exception '254: % 에서 바꿀 자리를 하나로 찾지 못했다', f;
    end if;
    execute replace(d, a, b);
  end loop;
end;
$patch$;

commit;
