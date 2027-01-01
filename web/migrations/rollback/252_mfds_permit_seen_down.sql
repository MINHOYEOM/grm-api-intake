-- 252 되돌리기: 좁은 표의 날짜를 넓은 표로 옮기고, 230 의 쓰기 본문과 222 의 이어 받기 셈, last_seen 색인을 되살린 뒤 좁은 표를 지운다.
do $$ begin
  if to_regclass('public.mfds_permit_seen') is not null then
    update public.mfds_permit_item i set last_seen = s.last_seen
      from public.mfds_permit_seen s where s.item_seq = i.item_seq and s.last_seen > i.last_seen;
  end if;
end $$;
create index if not exists mfds_permit_item_last_seen_idx on public.mfds_permit_item (last_seen);

create or replace function public.mfds_permit_upsert(p_rows jsonb, p_record_new boolean default true,
                                                     p_today date default null)
returns jsonb
language plpgsql
set search_path = public
as $$
declare
  r        jsonb;
  old_row  jsonb;
  new_row  jsonb;
  k        text;
  changed  text[];
  b        jsonb;
  a        jsonb;
  d        date := coalesce(p_today, public.mfds_kst_today());
  n_new    integer := 0;
  n_chg    integer := 0;
  n_same   integer := 0;
  n_fail   integer := 0;
  failed   text[] := '{}';
  why      jsonb := '[]'::jsonb;
  firm_keys text[] := '{}';
  e_state  text;
  e_cons   text;
  e_col    text;
  tracked  constant text[] := array[
    'item_name','item_eng_name','entp_name','entp_key','entp_no','entp_eng_name','cancel_name','cancel_date',
    'item_permit_date','change_date','etc_otc','permit_kind','induty_type','main_ingr_raw','main_codes',
    'main_uncoded','ingr_raw','ingr_codes','ingr_uncoded','material_raw','storage_method','valid_term',
    'pack_unit','cnsgn_manuf','reexam_target','reexam_date','atc_code','edi_code','rare_drug_yn',
    'make_material_flag','change_history_raw','main_ingr_eng','chart'];
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' then
    return jsonb_build_object('new', 0, 'changed', 0, 'same', 0, 'n_failed', 0, 'failed', '[]'::jsonb);
  end if;
  for r in select * from jsonb_array_elements(p_rows) loop
    begin
      old_row := null;
      select to_jsonb(t) into old_row from public.mfds_permit_item t where t.item_seq = r->>'item_seq';
      if old_row is not null and old_row->>'content_sha' = r->>'content_sha' then
        update public.mfds_permit_item set last_seen = greatest(last_seen, d), fetched_at = now()
         where item_seq = r->>'item_seq';
        n_same := n_same + 1;
        continue;
      end if;
      insert into public.mfds_permit_item as t (
        item_seq, item_name, item_eng_name, entp_name, entp_key, entp_no, entp_eng_name, cancel_name, cancel_date,
        item_permit_date, change_date, etc_otc, permit_kind, induty_type, main_ingr_raw, main_codes, main_uncoded,
        ingr_raw, ingr_codes, ingr_uncoded, material_raw, storage_method, valid_term, pack_unit, cnsgn_manuf,
        reexam_target, reexam_date, atc_code, edi_code, rare_drug_yn, make_material_flag, change_history_raw,
        main_ingr_eng, chart, content_sha, first_seen, last_seen)
      select x.item_seq, x.item_name, x.item_eng_name, x.entp_name, x.entp_key, x.entp_no, x.entp_eng_name,
             x.cancel_name, x.cancel_date, x.item_permit_date, x.change_date, x.etc_otc, x.permit_kind, x.induty_type,
             x.main_ingr_raw, coalesce(x.main_codes, '{}'), coalesce(x.main_uncoded, '{}'), x.ingr_raw,
             coalesce(x.ingr_codes, '{}'), coalesce(x.ingr_uncoded, '{}'), x.material_raw, x.storage_method,
             x.valid_term, x.pack_unit, x.cnsgn_manuf, x.reexam_target, x.reexam_date, x.atc_code, x.edi_code,
             x.rare_drug_yn, x.make_material_flag, x.change_history_raw, x.main_ingr_eng, x.chart, x.content_sha, d, d
        from jsonb_populate_record(null::public.mfds_permit_item, r) as x
      on conflict (item_seq) do update set
        item_name = excluded.item_name, item_eng_name = excluded.item_eng_name, entp_name = excluded.entp_name,
        entp_key = excluded.entp_key, entp_no = excluded.entp_no, entp_eng_name = excluded.entp_eng_name,
        cancel_name = excluded.cancel_name, cancel_date = excluded.cancel_date,
        item_permit_date = excluded.item_permit_date, change_date = excluded.change_date,
        etc_otc = excluded.etc_otc, permit_kind = excluded.permit_kind, induty_type = excluded.induty_type,
        main_ingr_raw = excluded.main_ingr_raw, main_codes = excluded.main_codes,
        main_uncoded = excluded.main_uncoded, ingr_raw = excluded.ingr_raw, ingr_codes = excluded.ingr_codes,
        ingr_uncoded = excluded.ingr_uncoded, material_raw = excluded.material_raw,
        storage_method = excluded.storage_method, valid_term = excluded.valid_term, pack_unit = excluded.pack_unit,
        cnsgn_manuf = excluded.cnsgn_manuf, reexam_target = excluded.reexam_target,
        reexam_date = excluded.reexam_date, atc_code = excluded.atc_code, edi_code = excluded.edi_code,
        rare_drug_yn = excluded.rare_drug_yn, make_material_flag = excluded.make_material_flag,
        change_history_raw = excluded.change_history_raw, main_ingr_eng = excluded.main_ingr_eng,
        chart = excluded.chart, content_sha = excluded.content_sha,
        last_seen = greatest(t.last_seen, d), fetched_at = now();
      select to_jsonb(t) into new_row from public.mfds_permit_item t where t.item_seq = r->>'item_seq';
      firm_keys := firm_keys || (new_row->>'entp_key') || coalesce(old_row->>'entp_key', new_row->>'entp_key');
      if old_row is null then
        n_new := n_new + 1;
        if p_record_new then
          insert into public.mfds_permit_item_change (item_seq, seen_on, kind, fields, before, after, change_key)
          values (r->>'item_seq', d, 'new', '{}', null, null,
                  concat_ws(':', r->>'item_seq', 'new', left(r->>'content_sha', 12)))
          on conflict (change_key) do nothing;
        end if;
      else
        changed := '{}'; b := '{}'::jsonb; a := '{}'::jsonb;
        foreach k in array tracked loop
          if (old_row->k) is distinct from (new_row->k) then
            changed := changed || k;
            b := b || jsonb_build_object(k, old_row->k);
            a := a || jsonb_build_object(k, new_row->k);
          end if;
        end loop;
        n_chg := n_chg + 1;
        if cardinality(changed) > 0 then
          insert into public.mfds_permit_item_change (item_seq, seen_on, kind, fields, before, after, change_key)
          values (r->>'item_seq', d, 'changed', changed, b, a,
                  concat_ws(':', r->>'item_seq', 'changed', coalesce(new_row->>'change_date', '-'),
                            left(old_row->>'content_sha', 12), left(r->>'content_sha', 12)))
          on conflict (change_key) do nothing;
        end if;
      end if;
    exception when others then
      -- 한 줄의 실패(형식 위반 등)가 묶음 전체를 넘어뜨리지 않게. 원인은 품목코드로 다시 받아 본다.
      -- 까닭은 SQLSTATE·제약 이름·칸 이름만(값은 싣지 않는다 — 기록에 업체·제품 글이 남지 않게).
      get stacked diagnostics e_state = returned_sqlstate, e_cons = constraint_name, e_col = column_name;
      n_fail := n_fail + 1;
      if cardinality(failed) < 50 then
        failed := failed || coalesce(r->>'item_seq', '(없음)');
        why := why || jsonb_build_object('item_seq', coalesce(r->>'item_seq', '(없음)'), 'sqlstate', e_state,
                                         'constraint', nullif(e_cons, ''), 'column', nullif(e_col, ''));
      end if;
    end;
  end loop;
  -- 회사 찾기 요약(230): 이 묶음에서 새로 들어오거나 바뀐 품목의 회사만 다시 센다
  perform public.mfds_permit_firm_refresh(firm_keys);
  return jsonb_build_object('new', n_new, 'changed', n_chg, 'same', n_same,
                            'n_failed', n_fail, 'failed', to_jsonb(failed), 'failed_why', why);
end;
$$;
revoke all on function public.mfds_permit_upsert(jsonb, boolean, date) from public, anon, authenticated;
grant execute on function public.mfds_permit_upsert(jsonb, boolean, date) to service_role;

create or replace function public.mfds_permit_seen_since(p_since date)
returns integer
language sql
stable
set search_path = public
as $$
  select count(*)::integer from public.mfds_permit_item where last_seen >= p_since;
$$;
revoke all on function public.mfds_permit_seen_since(date) from public, anon, authenticated;
grant execute on function public.mfds_permit_seen_since(date) to service_role;

drop table if exists public.mfds_permit_seen;
