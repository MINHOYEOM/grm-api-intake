-- 231 되돌리기: member_firm_search 를 227 본문으로, mfds_permit_upsert·mfds_permit_firm_search·mfds_permit_items_for_firm 을
-- 222 본문으로(각 파일에서 잘라 만든 것), 트리거·표·색인을 지운다.

create or replace function public.member_firm_search(p_query text, p_limit integer default 20)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with q as (
    select public.mfds_entp_key(p_query) as k, least(greatest(coalesce(p_limit, 20), 1), 50) as lim
  ), base as (
    select public.mfds_permit_firm_search(p_query, p_limit) as r
  ), sig as (
    select public.mfds_entp_key(sc.firm_name) as k, sc.firm_name, sc.source_kind, r.published_date
      from q, public.mfds_signal_scope sc
      join public.raw_signals r on r.raw_signal_id = sc.raw_signal_id
     where q.k !~ '^[0-9]+$' and char_length(q.k) >= 2
       and sc.firm_name <> ''
       and strpos(public.mfds_entp_key(sc.firm_name), q.k) > 0
       and r.source = 'MFDS' and r.source_kind in ('recall-quality', 'admin-action')
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
       and exists (select 1 from public.findings f
                    where f.raw_signal_id = r.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
  ), cand as (
    select s.k, mode() within group (order by s.firm_name) as entp_name,
           count(*) filter (where s.source_kind = 'recall-quality')::integer as recalls,
           count(*) filter (where s.source_kind = 'admin-action')::integer as actions,
           max(s.published_date) as last_published
      from sig s
     where s.k <> ''
       and not exists (select 1 from public.mfds_permit_item i where i.entp_key = s.k)
     group by s.k
  ), cand_top as (
    select c.*, row_number() over (order by c.recalls + c.actions desc, c.k) as n
      from cand c
  )
  select jsonb_build_object(
    'query', p_query,
    'items', (select coalesce(jsonb_agg(x.it order by x.ord, x.n), '[]'::jsonb) from (
        select 0 as ord, b.n, b.it || '{"permits": true}'::jsonb as it
          from base, jsonb_array_elements(base.r -> 'items') with ordinality as b(it, n)
        union all
        select 1, c.n,
               jsonb_build_object('entp_key', c.k, 'entp_name', c.entp_name, 'entp_eng_name', null,
                                  'active', 0, 'total', 0, 'sample_items', '[]'::jsonb,
                                  'numbers', jsonb_build_array(jsonb_build_object('entp_no', null, 'entp_name', c.entp_name,
                                                                                  'active', 0, 'total', 0)),
                                  'permits', false, 'recalls', c.recalls, 'actions', c.actions,
                                  'last_published', c.last_published)
          from cand_top c
         where c.n <= (select lim from q)) x),
    'more', coalesce((select (r ->> 'more')::boolean from base), false)
            or (select count(*) from cand) > (select lim from q));
$$;
revoke all on function public.member_firm_search(text, integer) from public, anon, authenticated;
grant execute on function public.member_firm_search(text, integer) to authenticated, service_role;

drop trigger if exists mfds_signal_pub_ins on public.findings;
drop trigger if exists mfds_signal_pub_upd on public.findings;
drop trigger if exists mfds_signal_pub_del on public.findings;
drop function if exists public.mfds_signal_pub_on_finding();
drop function if exists public.mfds_signal_pub_refresh(text);
drop table if exists public.mfds_signal_pub;
drop index if exists public.findings_mfds_insp_firm_key_idx;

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
  return jsonb_build_object('new', n_new, 'changed', n_chg, 'same', n_same,
                            'n_failed', n_fail, 'failed', to_jsonb(failed), 'failed_why', why);
end;
$$;
revoke all on function public.mfds_permit_upsert(jsonb, boolean, date) from public, anon, authenticated;
grant execute on function public.mfds_permit_upsert(jsonb, boolean, date) to service_role;

create or replace function public.mfds_permit_firm_search(p_query text, p_limit integer default 20)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  -- 순서: 맞는 업체 키 → 키마다 품목 수만 세어 순위 → 상위 lim 곳에만 이름·번호·대표 제품을 만든다.
  -- (넓은 말 '제약'·두 글자는 키가 수천 곳이다. 키마다 대표 제품을 고르는 일을 상위만 하도록 — 12-29 시험 6.4초 → 고침)
  with q as (
    select public.mfds_entp_key(p_query) as k,
           lower(regexp_replace(coalesce(p_query, ''), '\s+', '', 'g')) as e,
           least(greatest(coalesce(p_limit, 20), 1), 50) as lim
  ), hits as (
    select distinct i.entp_key
      from public.mfds_permit_item i, q
     where (q.k ~ '^[0-9]+$' and i.entp_no = q.k)
        or (q.k !~ '^[0-9]+$' and char_length(q.k) >= 2
            and (strpos(i.entp_key, q.k) > 0
                 or strpos(lower(regexp_replace(coalesce(i.entp_eng_name, ''), '\s+', '', 'g')), q.e) > 0))
  ), keys as (
    select entp_key from hits
  ), rank as (
    -- 허가번호로 찾았어도 그 회사(업체 키)의 다른 번호까지 한 줄로 묶는다
    select i.entp_key, count(*) filter (where i.cancel_name = '정상')::integer as active, count(*)::integer as total
      from public.mfds_permit_item i join keys using (entp_key)
     group by i.entp_key
  ), top as (
    select * from rank order by active desc, total desc, entp_key limit (select lim from q)
  ), nums as (
    select i.entp_key, i.entp_no, mode() within group (order by i.entp_name) as entp_name,
           max(i.entp_eng_name) as entp_eng_name,
           count(*) filter (where i.cancel_name = '정상') as active, count(*) as total
      from public.mfds_permit_item i join top t using (entp_key)
     group by i.entp_key, i.entp_no
  ), firms as (
    select t.entp_key,
           (select (array_agg(n.entp_name order by n.active desc, n.total desc))[1] from nums n where n.entp_key = t.entp_key) as entp_name,
           (select max(n.entp_eng_name) from nums n where n.entp_key = t.entp_key) as entp_eng_name,
           t.active, t.total,
           (select to_jsonb(array_agg(x.item_name order by x.act desc, x.item_name))
              from (select i.item_name, (i.cancel_name = '정상') as act
                      from public.mfds_permit_item i
                     where i.entp_key = t.entp_key
                     order by (i.cancel_name = '정상') desc, i.item_name
                     limit 3) x) as sample_items,
           (select jsonb_agg(jsonb_build_object('entp_no', n.entp_no, 'entp_name', n.entp_name,
                                                'active', n.active, 'total', n.total)
                             order by n.active desc, n.total desc)
              from nums n where n.entp_key = t.entp_key) as numbers
      from top t
  )
  select jsonb_build_object(
    'query', p_query,
    'items', coalesce((select jsonb_agg(to_jsonb(f) order by f.active desc, f.total desc, f.entp_key) from firms f), '[]'::jsonb),
    'more', (select count(*) from rank) > (select lim from q));
$$;
revoke all on function public.mfds_permit_firm_search(text, integer) from public, anon, authenticated;
grant execute on function public.mfds_permit_firm_search(text, integer) to authenticated, service_role;

create or replace function public.mfds_permit_items_for_firm(p_entp_key text, p_entp_no text default null,
                                                            p_limit integer default 200, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with f as (
    select i.* from public.mfds_permit_item i
     where (nullif(p_entp_key, '') is not null or nullif(p_entp_no, '') is not null)
       and (nullif(p_entp_key, '') is null or i.entp_key = p_entp_key)
       and (p_entp_no is null
            or (p_entp_no = '' and i.entp_no is null)
            or i.entp_no = p_entp_no)
  ), lim as (
    select least(greatest(coalesce(p_limit, 200), 1), 500) as l, greatest(coalesce(p_offset, 0), 0) as o
  )
  select jsonb_build_object(
    'total', (select count(*) from f),
    'limit', lim.l, 'offset', lim.o,
    'items', coalesce((
      select jsonb_agg(jsonb_build_object(
               'item_seq', x.item_seq, 'item_name', x.item_name, 'entp_name', x.entp_name, 'entp_no', x.entp_no,
               'cancel_name', x.cancel_name, 'cancel_date', x.cancel_date, 'item_permit_date', x.item_permit_date,
               'change_date', x.change_date, 'etc_otc', x.etc_otc, 'main_ingr_raw', x.main_ingr_raw,
               'item_eng_name', x.item_eng_name, 'main_ingr_eng', x.main_ingr_eng, 'ingr_raw', x.ingr_raw,
               'permit_kind', x.permit_kind, 'make_material_flag', x.make_material_flag, 'chart', x.chart)
             order by x.ord)
        from (select f.*, row_number() over (order by (f.cancel_name = '정상') desc nulls last, f.item_name, f.item_seq) as ord
                from f order by ord limit lim.l offset lim.o) x), '[]'::jsonb),
    'synced', (select s.state -> 'last_ok' from public.mfds_permit_sync_state s where s.job = 'delta'))
  from lim;
$$;
revoke all on function public.mfds_permit_items_for_firm(text, text, integer, integer) from public, anon, authenticated;
grant execute on function public.mfds_permit_items_for_firm(text, text, integer, integer) to authenticated, service_role;

drop function if exists public.mfds_permit_firm_refresh(text[]);
drop table if exists public.mfds_permit_firm;
