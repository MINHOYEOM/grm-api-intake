-- 217 되돌리기 — 217 이 채운 행만 비우고(그 뒤 다른 값으로 바뀐 행은 두고) 매일 연결을 112 본문으로 돌린다.
begin;

update public.findings f
   set fei = null
  from public.axis_fix_backup b
 where b.table_name = 'findings' and b.column_name = 'fei' and b.reason = '217 wl_fei'
   and f.finding_id = b.row_key and f.source = 'FDA Warning Letter' and f.fei = b.new_value;
delete from public.axis_fix_backup where table_name = 'findings' and column_name = 'fei' and reason = '217 wl_fei';

create or replace function public.grm_backfill_wl_fei_since(p_since timestamptz)
returns integer
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_rows integer;
begin
  with t as materialized (
    select distinct f0.raw_signal_id
      from public.findings f0
     where f0.source = 'FDA Warning Letter'
       and f0.fei is null
       and f0.ingested_at >= p_since
  )
  update public.findings f
     set fei = x.fei
    from (
      select r.raw_signal_id,
             public.grm_wl_fei_from_text(r.raw_json) as fei
        from t
        join public.raw_signals r on r.raw_signal_id = t.raw_signal_id
       where r.source = 'FDA Warning Letter'
         and r.raw_json ~* 'FEI'
    ) x
   where f.raw_signal_id = x.raw_signal_id
     and x.fei is not null
     and f.source = 'FDA Warning Letter'
     and f.fei is null
     and f.ingested_at >= p_since;
  get diagnostics v_rows = row_count;
  return v_rows;
end;
$$;
revoke all on function public.grm_backfill_wl_fei_since(timestamptz) from public, anon, authenticated;

drop function if exists public.grm_wl_fei_plan(timestamptz);
drop function if exists public.grm_wl_fei_conflict(text, text, text, text);
drop function if exists public.grm_wl_fei_read(text);
drop function if exists public.grm_wl_body_line(text);

commit;

-- 되돌린 뒤 사건표는 다음 매일 갱신(07:30·07:34 KST)에서 따라온다.
