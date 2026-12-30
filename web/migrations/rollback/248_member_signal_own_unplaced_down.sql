-- 248 되돌리기 — 목록 함수의 일곱 자리를 앞 것으로 돌리고 점검 함수를 지운다. 표를 만들지 않아 잃는 자료가 없다.
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
  a integer := position('  ), own_unplaced as (' in d);
  b integer := position('  ), own_insp as (' in d);
begin
  if a = 0 or b <= a then
    raise exception '248 되돌리기: own_unplaced 자리를 찾지 못했다';
  end if;
  d := left(d, a - 1) || substr(d, b);
  for x in select * from (values
    (2, $t$
           (n.raw_signal_id is not null) as unplaced,
           -- 248 원료의약품 처분: 제목(처분문 그대로)에 그 말이나 원료의약품 등록번호가 있고, 이어진 허가 제품이 없는 것
           (r.source_kind = 'admin-action' and l.seqs is null and l.check_seqs is null
            and r.title ~ '원료의약품|[0-9]{8}-[0-9]{2,3}-[A-Z]-[0-9]') as api,$t$, ''),
    (3, $t$ union select n.k) z(k)$t$, $t$) z(k)$t$),
    (4, $t$ union select raw_signal_id from own_unplaced) x$t$, $t$) x$t$),
    (5, $t$
      left join own_unplaced n on n.raw_signal_id = x.raw_signal_id$t$, ''),
    (6, $t$ and not o.unplaced$t$, ''),
    (7, $t$
                               || case when o.unplaced then '["unplaced"]'::jsonb else '[]'::jsonb end
                               || case when o.api then '["api"]'::jsonb else '[]'::jsonb end$t$, '')) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '248 되돌리기: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

drop function if exists public.member_signal_own_missing(text, integer);

commit;
