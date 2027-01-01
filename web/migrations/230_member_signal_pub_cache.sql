-- 230 회원 회사 찾기 첫 호출을 빠르게: '공개된 글이 있는 식약처 원문'을 작은 표에 미리 둔다.
-- 운영 12-29: 227 적용 뒤 member_firm_search('제약') 첫 호출 7.2초(함수 제한 5초), 두 번째부터 200~240ms.
-- 후보 업체 원문(606건)마다 raw_signals(공개일)·findings(공개된 글 있음)를 한 줄씩 디스크에서 읽은 탓이다.
--
--   mfds_signal_pub   식약처 원문 가운데 공개 조건(findings_public_read 와 같은 식)을 만족하는 글이 하나라도 있는 것:
--                     원문 번호·종류·공개일. 지적 글이 들어오고·고쳐지고·숨겨지고·되살려지고·지워질 때마다
--                     findings 의 줄 트리거가 그 원문 하나를 다시 센다 — 따로 돌리는 갱신이 없어 낡지 않는다.
--   member_firm_search  227 과 같은 결과. 후보 업체 원문을 raw_signals·findings 대신 이 표에서 읽고,
--                     허가 자료에 있는 업체는 먼저 뺀다(허가 업체는 222 쪽 결과로 나온다).
--   mfds_permit_firm  허가 회사 요약(회사마다 한 줄). 222 회사 찾기가 부를 때마다 품목 표 전체를 훑던 것을 이 표만 읽게.
--                     mfds_permit_upsert 가 바뀐 품목의 회사를 끝에 다시 센다.
--   mfds_permit_items_for_firm  or 로 묶은 조건이 색인을 못 타 품목 표 전체를 읽던 것을 갈래로 나눈다(결과 같음).
--   findings 색인      식약처 실사 지적을 제조소 업체 키로 찾는 색인(227 member_signal_list_for 의 실사 갈래).
--                     지금은 식약처 실사 지적 전부를 읽은 뒤 업체로 거른다.
-- 되돌리기: rollback/230_member_signal_pub_cache_down.sql (member_firm_search 는 227 본문으로).

create table if not exists public.mfds_signal_pub (
  raw_signal_id   text primary key,
  source_kind     text not null,
  published_date  text not null
);
alter table public.mfds_signal_pub enable row level security;
revoke all on public.mfds_signal_pub from public, anon, authenticated;
grant all on public.mfds_signal_pub to service_role;

-- 원문 하나를 다시 센다. 공개된 글이 있으면 넣고(공개일은 원문에서), 없으면 뺀다.
create or replace function public.mfds_signal_pub_refresh(p_raw_signal_id text)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if p_raw_signal_id is null or p_raw_signal_id = '' then
    return;
  end if;
  if exists (select 1 from public.findings f
              where f.raw_signal_id = p_raw_signal_id and f.source = 'MFDS'
                and f.scope_status = 'ok' and f.review_status <> 'rejected'
                and (f.finding_text_ko <> '' or f.finding_language = 'KO')) then
    insert into public.mfds_signal_pub (raw_signal_id, source_kind, published_date)
    select r.raw_signal_id, r.source_kind, r.published_date
      from public.raw_signals r
     where r.raw_signal_id = p_raw_signal_id and r.source = 'MFDS'
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
    on conflict (raw_signal_id) do update
      set source_kind = excluded.source_kind, published_date = excluded.published_date;
  else
    delete from public.mfds_signal_pub where raw_signal_id = p_raw_signal_id;
  end if;
end;
$$;

create or replace function public.mfds_signal_pub_on_finding()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  if tg_op in ('UPDATE', 'DELETE') then
    perform public.mfds_signal_pub_refresh(old.raw_signal_id);
  end if;
  if tg_op in ('INSERT', 'UPDATE') and (tg_op = 'INSERT' or new.raw_signal_id is distinct from old.raw_signal_id) then
    perform public.mfds_signal_pub_refresh(new.raw_signal_id);
  end if;
  return null;
end;
$$;

-- 식약처 줄만 깨운다. 공개 여부를 바꾸는 칸이 그대로인 고침(분류·번역 보조 칸 등)은 건너뛴다.
drop trigger if exists mfds_signal_pub_ins on public.findings;
drop trigger if exists mfds_signal_pub_upd on public.findings;
drop trigger if exists mfds_signal_pub_del on public.findings;
create trigger mfds_signal_pub_ins after insert on public.findings
  for each row when (new.source = 'MFDS')
  execute function public.mfds_signal_pub_on_finding();
create trigger mfds_signal_pub_upd after update on public.findings
  for each row when ((old.source = 'MFDS' or new.source = 'MFDS')
                     and (old.raw_signal_id, old.source, old.scope_status, old.review_status, old.finding_text_ko, old.finding_language)
                         is distinct from
                         (new.raw_signal_id, new.source, new.scope_status, new.review_status, new.finding_text_ko, new.finding_language))
  execute function public.mfds_signal_pub_on_finding();
create trigger mfds_signal_pub_del after delete on public.findings
  for each row when (old.source = 'MFDS')
  execute function public.mfds_signal_pub_on_finding();

-- 지금 있는 것을 한 번 채운다(트리거가 생긴 같은 거래 안이라 사이에 빠지는 줄이 없다).
insert into public.mfds_signal_pub (raw_signal_id, source_kind, published_date)
select r.raw_signal_id, r.source_kind, r.published_date
  from public.raw_signals r
 where r.source = 'MFDS' and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
   and exists (select 1 from public.findings f
                where f.raw_signal_id = r.raw_signal_id and f.source = 'MFDS'
                  and f.scope_status = 'ok' and f.review_status <> 'rejected'
                  and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
on conflict (raw_signal_id) do update
  set source_kind = excluded.source_kind, published_date = excluded.published_date;

revoke all on function public.mfds_signal_pub_refresh(text) from public, anon, authenticated;
revoke all on function public.mfds_signal_pub_on_finding() from public, anon, authenticated;
grant execute on function public.mfds_signal_pub_refresh(text) to service_role;

-- ── 허가 회사 요약: 회사 찾기(222)가 품목 표를 훑지 않게 ─────────────────────────────────────────
-- 운영 12-29: mfds_permit_firm_search('바이오') 23,049쪽(디스크 2,192쪽) 1.3초 — 부를 때마다 품목 42,664줄을 훑었다.
-- 회사(업체 키)마다 한 줄: 이름·영문 이름·허가번호·정상/전체 품목 수·대표 제품 3개·번호별 묶음(222 가 화면에 내던 것 그대로).
-- mfds_permit_upsert 가 묶음마다 새로 들어오거나 바뀐 품목의 회사(옛 업체 키 포함)를 끝에 다시 센다 — 따로 돌리는 갱신이 없다.
create table if not exists public.mfds_permit_firm (
  entp_key       text primary key,
  entp_name      text,
  entp_eng_name  text,
  eng_norm       text not null default '',   -- 품목별 영문 업체명(공백 없앤 소문자)을 '|' 로 이은 것 — 영문 찾기
  nos            text[] not null default '{}',
  active         integer not null,
  total          integer not null,
  sample_items   jsonb,
  numbers        jsonb
);
alter table public.mfds_permit_firm enable row level security;
revoke all on public.mfds_permit_firm from public, anon, authenticated;
grant all on public.mfds_permit_firm to service_role;

create or replace function public.mfds_permit_firm_refresh(p_keys text[])
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  n integer;
  ks text[];
begin
  select coalesce(array_agg(distinct k), '{}') into ks from unnest(coalesce(p_keys, '{}')) k where coalesce(k, '') <> '';
  if cardinality(ks) = 0 then
    return 0;
  end if;
  delete from public.mfds_permit_firm where entp_key = any(ks);
  with nums as (
    select i.entp_key, i.entp_no, mode() within group (order by i.entp_name) as entp_name,
           max(i.entp_eng_name) as entp_eng_name,
           count(*) filter (where i.cancel_name = '정상') as active, count(*) as total
      from public.mfds_permit_item i
     where i.entp_key = any(ks)
     group by i.entp_key, i.entp_no
  ), firm as (
    select n.entp_key,
           (array_agg(n.entp_name order by n.active desc, n.total desc, n.entp_no nulls last))[1] as entp_name,
           max(n.entp_eng_name) as entp_eng_name,
           sum(n.active)::integer as active, sum(n.total)::integer as total,
           coalesce(array_agg(n.entp_no) filter (where n.entp_no is not null), '{}') as nos,
           jsonb_agg(jsonb_build_object('entp_no', n.entp_no, 'entp_name', n.entp_name,
                                        'active', n.active, 'total', n.total)
                     order by n.active desc, n.total desc, n.entp_no nulls last) as numbers
      from nums n
     group by n.entp_key
  )
  insert into public.mfds_permit_firm (entp_key, entp_name, entp_eng_name, eng_norm, nos, active, total, sample_items, numbers)
  select f.entp_key, f.entp_name, f.entp_eng_name,
         coalesce((select string_agg(distinct lower(regexp_replace(i.entp_eng_name, '\s+', '', 'g')), '|')
                     from public.mfds_permit_item i
                    where i.entp_key = f.entp_key and coalesce(i.entp_eng_name, '') <> ''), ''),
         f.nos, f.active, f.total,
         (select to_jsonb(array_agg(x.item_name order by x.act desc, x.item_name))
            from (select i.item_name, (i.cancel_name = '정상') as act
                    from public.mfds_permit_item i
                   where i.entp_key = f.entp_key
                   order by (i.cancel_name = '정상') desc, i.item_name
                   limit 3) x),
         f.numbers
    from firm f;
  get diagnostics n = row_count;
  return n;
end;
$$;
revoke all on function public.mfds_permit_firm_refresh(text[]) from public, anon, authenticated;
grant execute on function public.mfds_permit_firm_refresh(text[]) to service_role;

-- 지금 있는 회사를 한 번 채운다(같은 거래 안이라 사이에 들어오는 품목이 빠지지 않는다 — upsert 가 그 회사를 다시 센다)
select public.mfds_permit_firm_refresh(array(select distinct entp_key from public.mfds_permit_item));

-- 222 의 쓰기(같은 본문 + 끝에 회사 요약 다시 세기)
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

-- 회사 찾기·회사 제품 목록(222 와 같은 결과)
create or replace function public.mfds_permit_firm_search(p_query text, p_limit integer default 20)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  -- 230: 품목 표(운영 42,664줄·64MB)를 훑지 않고 회사 요약(mfds_permit_firm)만 읽는다. 결과 모양·순서는 222 와 같다.
  with q as (
    select public.mfds_entp_key(p_query) as k,
           lower(regexp_replace(coalesce(p_query, ''), '\s+', '', 'g')) as e,
           least(greatest(coalesce(p_limit, 20), 1), 50) as lim
  ), rank as (
    select f.*
      from public.mfds_permit_firm f, q
     where (q.k ~ '^[0-9]+$' and q.k = any(f.nos))
        or (q.k !~ '^[0-9]+$' and char_length(q.k) >= 2
            and (strpos(f.entp_key, q.k) > 0 or strpos(f.eng_norm, q.e) > 0))
  ), top as (
    select * from rank order by active desc, total desc, entp_key limit (select lim from q)
  )
  select jsonb_build_object(
    'query', p_query,
    'items', coalesce((select jsonb_agg(jsonb_build_object(
                                 'entp_key', t.entp_key, 'entp_name', t.entp_name, 'entp_eng_name', t.entp_eng_name,
                                 'active', t.active, 'total', t.total, 'sample_items', t.sample_items, 'numbers', t.numbers)
                               order by t.active desc, t.total desc, t.entp_key) from top t), '[]'::jsonb),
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
  -- 230: 업체 키가 있으면 (entp_key, entp_no) 색인, 없으면 허가번호 색인. 한 식에 or 로 묶으면 표 전체를 읽는다(운영 5초).
  with f as (
    select i.* from public.mfds_permit_item i
     where nullif(p_entp_key, '') is not null and i.entp_key = p_entp_key
       and (p_entp_no is null
            or (p_entp_no = '' and i.entp_no is null)
            or i.entp_no = p_entp_no)
    union all
    select i.* from public.mfds_permit_item i
     where nullif(p_entp_key, '') is null and nullif(p_entp_no, '') is not null
       and i.entp_no = p_entp_no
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

create index if not exists findings_mfds_insp_firm_key_idx
  on public.findings (public.mfds_entp_key(firm_name))
  where source = 'MFDS' and document_type = 'gmp-inspection'
    and scope_status = 'ok' and review_status <> 'rejected';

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
  ), sc as (
    select sc.raw_signal_id, sc.firm_name, sc.source_kind, public.mfds_entp_key(sc.firm_name) as k
      from q, public.mfds_signal_scope sc
     where q.k !~ '^[0-9]+$' and char_length(q.k) >= 2
       and sc.firm_name <> ''
       and strpos(public.mfds_entp_key(sc.firm_name), q.k) > 0
  ), sig as (
    -- 공개된 글이 있는 원문만(mfds_signal_pub). 허가 자료에 있는 업체는 222 쪽에 나오므로 먼저 뺀다.
    select s.k, s.firm_name, s.source_kind, p.published_date
      from sc s
      join public.mfds_signal_pub p on p.raw_signal_id = s.raw_signal_id
     where s.k <> ''
       and p.source_kind in ('recall-quality', 'admin-action')
       and not exists (select 1 from public.mfds_permit_firm i where i.entp_key = s.k)
  ), cand as (
    select s.k, mode() within group (order by s.firm_name) as entp_name,
           count(*) filter (where s.source_kind = 'recall-quality')::integer as recalls,
           count(*) filter (where s.source_kind = 'admin-action')::integer as actions,
           max(s.published_date) as last_published
      from sig s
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
