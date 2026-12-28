-- 되돌리기 (★apply.sql 을 적용한 뒤에만)
-- 적용 뒤 다른 일이 같은 줄을 또 고쳤으면 전부 취소된다.
begin;
set local statement_timeout='120s';
set local lock_timeout='5s';
do $$
declare rec record; ver record; res jsonb; n integer; w integer;
begin
  for rec in select * from public.axis_fix_backup where reason = 'firm_name_fei_1228' and table_name = 'raw_signals' loop
    select * into strict ver from public.raw_signal_versions
     where raw_signal_id = rec.row_key and raw_sha256 = rec.old_value and changed_by = 'firm_name_fei_1228';
    res := public.raw_signal_apply_version(rec.row_key, rec.new_value,
      jsonb_build_object('raw_json', ver.raw_json, 'row_json', ver.row_json, 'raw_sha256', ver.raw_sha256,
        'title', ver.record_json->>'title', 'firm_name', ver.record_json->>'firm_name', 'site_name', ver.record_json->>'site_name'),
      'repair', 'firm_name_fei_1228_rollback', '', jsonb_build_object('reason', 'firm_name_fei_1228_rollback'));
    if res->>'status' <> 'applied' then raise exception '원자료 % 상태 %', rec.row_key, res; end if;
  end loop;

  select count(distinct row_key) into w from public.axis_fix_backup where reason = 'firm_name_fei_1228' and table_name = 'findings';
  with c as (
    select row_key, bool_or(column_name='firm_name') has_name, bool_or(column_name='fei') has_fei,
           max(old_value) filter (where column_name='firm_name') o_name, max(new_value) filter (where column_name='firm_name') n_name,
           max(old_value) filter (where column_name='fei') o_fei, max(new_value) filter (where column_name='fei') n_fei
      from public.axis_fix_backup where reason = 'firm_name_fei_1228' and table_name = 'findings' group by row_key)
  update public.findings f
     set firm_name = case when c.has_name then c.o_name else f.firm_name end,
         site_name = case when c.has_name then c.o_name else f.site_name end,
         fei = case when c.has_fei then c.o_fei else f.fei end
    from c where f.finding_id = c.row_key
     and (not c.has_name or (f.firm_name = c.n_name and f.site_name = c.n_name))
     and (not c.has_fei or f.fei is not distinct from c.n_fei);
  get diagnostics n = row_count;
  if n <> w then raise exception '지적 % 줄(기대 %)', n, w; end if;

  update public.finding_similar_member m set firm_key = b.old_value
    from public.axis_fix_backup b
   where b.reason = 'firm_name_fei_1228' and b.table_name = 'finding_similar_member' and m.finding_id = b.row_key and m.firm_key = b.new_value;
  get diagnostics n = row_count;
  if n <> 8 then raise exception '비슷한 지적 % 줄(기대 8)', n; end if;
  update public.axis_fix_backup set reason = 'firm_name_fei_1228_rolled_back' where reason = 'firm_name_fei_1228';
end $$;
commit;
-- 이어서 경과 자료도 다시 만든다: select public.grm_refresh_firm_event(true); 확인 뒤 false
