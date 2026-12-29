\set ON_ERROR_STOP on
-- 첫 호출 시간: 워크플로가 DB 를 다시 켜고 디스크 캐시를 비운 바로 뒤 새 접속에서 한 번 부른다(아무것도 메모리에 없을 때).
-- psql 변수: label(이름), q(부를 쿼리), max_read(읽어도 되는 쪽 수 상한 = 디스크 읽기 + 캐시 적중, 0 이면 재기만).
-- CI 디스크는 운영보다 빨라 ms 는 참고로만 남기고, 판정은 읽은 쪽 수로 한다(운영 기준 1,500쪽, 12-29 티로).
select set_config('probe.q', :'q', false), set_config('probe.label', :'label', false), set_config('probe.max_read', :'max_read', false);
do $$
declare
  t0 timestamptz;
  ms numeric;
  plan jsonb;
  rd bigint;
  ht bigint;
  lim integer := current_setting('probe.max_read')::integer;
begin
  t0 := clock_timestamp();
  execute 'explain (analyze, buffers, format json) ' || current_setting('probe.q') into plan;
  ms := round((extract(epoch from clock_timestamp() - t0) * 1000)::numeric, 1);
  rd := (plan -> 0 -> 'Plan' ->> 'Shared Read Blocks')::bigint;
  ht := (plan -> 0 -> 'Plan' ->> 'Shared Hit Blocks')::bigint;
  raise notice 'cold first call: % % ms (read % pages, hit %)', current_setting('probe.label'), ms, rd, ht;
  if lim > 0 and rd + ht > lim then
    raise exception '첫 호출이 % 쪽을 읽었다(디스크 % + 캐시 %, 상한 %): %', rd + ht, rd, ht, lim, current_setting('probe.label');
  end if;
end $$;
