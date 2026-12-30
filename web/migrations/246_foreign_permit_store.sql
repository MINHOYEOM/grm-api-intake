-- ============================================================================
-- 246_foreign_permit_store.sql — 해외 허가 제품(미국·EU 중앙허가) 저장
--
-- 무엇: 회원의 회사가 해외에 가진 허가 제품을 보여 주기 위한 저장층. mfds_permit_item(222)은 건드리지 않는다.
--   foreign_permit_item   원천(source)·제품 번호(product_key) 1개 = 1줄. 나라가 늘어도 이 표에 source 만 더한다.
--   foreign_permit_firm   회사 표기 묶음 1개 = 1줄(회사 찾기용). foreign_permit_finish 가 다시 만든다.
--   foreign_firm_link     국내 회사(entp_key) ↔ 해외 허가 회사. 이름이 완전히 같은 것만 auto,
--                         나머지는 근거와 함께 candidate 로 두고 사람이 confirmed·rejected 로 바꾼다.
--   foreign_permit_state  원천마다 마지막으로 성공한 날과 줄 수.
-- 넣는 도구: foreign_permit_sync.py(회사 잇기는 foreign_firm_link.py). 바뀐 줄만 쓰고, 원천에서 사라진 제품은 지우지 않고 gone_on 을 적는다.
-- 저장하지 않는 것: 라벨 본문, 적응증 글, 담당자 연락처.
-- 권한: 표는 RLS 를 켜고 정책을 두지 않는다. 함수도 모두 service_role 만 부른다.
--   회원 화면용 읽기 함수 3개(foreign_firm_search·foreign_permit_items·foreign_firms_for_entp)는 화면을 만드는
--   migration 에서 authenticated 에게 연다.
-- 되돌리기: rollback/246_foreign_permit_store_down.sql
-- ============================================================================

create table if not exists public.foreign_permit_item (
  source               text not null,
  product_key          text not null,
  country              text not null,
  permit_no            text,
  product_name         text not null,
  generic_name         text,
  holder_name          text,
  holder_key           text not null default '',
  dosage_form          text,
  route                text[] not null default '{}',
  ingr_names           text[] not null default '{}',
  ingr_strengths       text[] not null default '{}',
  ingr_ids             text[] not null default '{}',   -- ingr_names 와 같은 순서의 UNII. 모르면 ''
  atc_code             text,
  rx_otc               text check (rx_otc in ('rx', 'otc')),
  permit_kind          text,
  status_raw           text,
  is_active            boolean not null default true,
  is_original_packager boolean,                        -- null = 원천에 판단할 근거가 없음
  permit_date          date,
  source_ref           text,                           -- 원문 주소를 만드는 번호 또는 주소
  content_sha          text not null,
  first_seen           date not null,
  changed_on           date not null,
  gone_on              date,
  primary key (source, product_key),
  check (cardinality(ingr_names) = cardinality(ingr_strengths) and cardinality(ingr_names) = cardinality(ingr_ids))
);
create index if not exists foreign_permit_item_holder_idx on public.foreign_permit_item (holder_key, country);
create index if not exists foreign_permit_item_permit_idx on public.foreign_permit_item (permit_no);
create index if not exists foreign_permit_item_ids_gin on public.foreign_permit_item using gin (ingr_ids);

create table if not exists public.foreign_permit_firm (
  source      text not null,
  holder_key  text not null,
  country     text not null,
  holder_name text not null,
  n_active    integer not null,
  n_original  integer not null,
  primary key (source, holder_key)
);

create table if not exists public.foreign_firm_link (
  entp_key     text not null,
  country      text not null,
  holder_key   text not null,
  relation     text not null check (relation in ('same_company', 'affiliate')),
  status       text not null check (status in ('auto', 'candidate', 'confirmed', 'rejected')),
  basis        text not null,
  evidence_url text,
  checked_on   date,
  primary key (entp_key, country, holder_key),
  check (status <> 'auto' or (relation = 'same_company' and basis = 'exact_name')),
  check (status <> 'confirmed' or evidence_url is not null)
);
create index if not exists foreign_firm_link_holder_idx on public.foreign_firm_link (holder_key, country);

create table if not exists public.foreign_permit_state (
  source         text primary key,
  last_ok        date not null,
  source_updated date,
  n_items        integer not null
);

alter table public.foreign_permit_item  enable row level security;
alter table public.foreign_permit_firm  enable row level security;
alter table public.foreign_firm_link    enable row level security;
alter table public.foreign_permit_state enable row level security;
revoke all on public.foreign_permit_item, public.foreign_permit_firm, public.foreign_firm_link,
              public.foreign_permit_state from public, anon, authenticated;
grant all on public.foreign_permit_item, public.foreign_permit_firm, public.foreign_firm_link,
             public.foreign_permit_state to service_role;

-- ── 쓰기(service_role) ──────────────────────────────────────────────────────
create or replace function public.foreign_permit_shas(p_source text, p_after text default '', p_limit integer default 20000)
returns jsonb
language sql
stable
set search_path = public
as $$
  -- 사라진 제품(gone_on)은 뺀다. 다시 나타나면 새 줄처럼 보내져 gone_on 이 지워진다.
  select coalesce(jsonb_object_agg(x.product_key, x.content_sha), '{}'::jsonb)
    from (select product_key, content_sha from public.foreign_permit_item
           where source = p_source and gone_on is null and product_key collate "C" > coalesce(p_after, '')
           order by product_key collate "C" limit least(greatest(p_limit, 1), 50000)) x;
$$;

create or replace function public.foreign_permit_upsert(p_rows jsonb, p_today date)
returns integer
language plpgsql
set search_path = public
as $$
declare n integer;
begin
  insert into public.foreign_permit_item as t (
    source, product_key, country, permit_no, product_name, generic_name, holder_name, holder_key, dosage_form, route,
    ingr_names, ingr_strengths, ingr_ids, atc_code, rx_otc, permit_kind, status_raw, is_active, is_original_packager,
    permit_date, source_ref, content_sha, first_seen, changed_on, gone_on)
  select x.source, x.product_key, x.country, x.permit_no, x.product_name, x.generic_name, x.holder_name,
         coalesce(x.holder_key, ''), x.dosage_form, coalesce(x.route, '{}'), coalesce(x.ingr_names, '{}'),
         coalesce(x.ingr_strengths, '{}'), coalesce(x.ingr_ids, '{}'), x.atc_code, x.rx_otc, x.permit_kind,
         x.status_raw, x.is_active, x.is_original_packager, x.permit_date, x.source_ref, x.content_sha,
         p_today, p_today, null
    from jsonb_populate_recordset(null::public.foreign_permit_item, p_rows) x
  on conflict (source, product_key) do update set
    country = excluded.country, permit_no = excluded.permit_no, product_name = excluded.product_name,
    generic_name = excluded.generic_name, holder_name = excluded.holder_name, holder_key = excluded.holder_key,
    dosage_form = excluded.dosage_form, route = excluded.route, ingr_names = excluded.ingr_names,
    ingr_strengths = excluded.ingr_strengths, ingr_ids = excluded.ingr_ids, atc_code = excluded.atc_code,
    rx_otc = excluded.rx_otc, permit_kind = excluded.permit_kind, status_raw = excluded.status_raw,
    is_active = excluded.is_active, is_original_packager = excluded.is_original_packager,
    permit_date = excluded.permit_date, source_ref = excluded.source_ref, content_sha = excluded.content_sha,
    changed_on = excluded.changed_on, gone_on = null;
  get diagnostics n = row_count;
  return n;
end;
$$;

create or replace function public.foreign_permit_gone(p_source text, p_keys text[], p_today date)
returns integer
language sql
set search_path = public
as $$
  with u as (update public.foreign_permit_item set gone_on = p_today
              where source = p_source and product_key = any(p_keys) and gone_on is null returning 1)
  select count(*)::integer from u;
$$;

create or replace function public.foreign_permit_finish(p_source text, p_today date, p_source_updated date, p_expected integer)
returns jsonb
language plpgsql
set search_path = public
as $$
declare n integer; f integer;
begin
  select count(*) into n from public.foreign_permit_item where source = p_source and gone_on is null;
  if n <> p_expected then
    raise exception 'foreign_permit_finish %: 표 % 줄, 원천 % 줄', p_source, n, p_expected;
  end if;
  delete from public.foreign_permit_firm where source = p_source;
  insert into public.foreign_permit_firm (source, holder_key, country, holder_name, n_active, n_original)
  select source, holder_key, min(country), mode() within group (order by holder_name),
         count(*) filter (where is_active), count(*) filter (where is_active and is_original_packager is not false)
    from public.foreign_permit_item
   where source = p_source and gone_on is null and holder_key <> ''
   group by source, holder_key;
  get diagnostics f = row_count;
  insert into public.foreign_permit_state as s (source, last_ok, source_updated, n_items)
  values (p_source, p_today, p_source_updated, n)
  on conflict (source) do update set last_ok = excluded.last_ok, source_updated = excluded.source_updated, n_items = excluded.n_items;
  return jsonb_build_object('items', n, 'firms', f);
end;
$$;

create or replace function public.foreign_firm_link_sources()
returns jsonb
language sql
stable
set search_path = public
as $$
  select jsonb_build_object(
    'domestic', (select coalesce(jsonb_agg(distinct jsonb_build_array(entp_key, entp_eng_name)), '[]'::jsonb)
                   from public.mfds_permit_item where cancel_name = '정상' and coalesce(entp_eng_name, '') <> ''),
    'firms', (select coalesce(jsonb_agg(distinct jsonb_build_array(country, holder_key, holder_name, n_active)), '[]'::jsonb)
                from public.foreign_permit_firm where n_active > 0));
$$;

create or replace function public.foreign_firm_link_put(p_rows jsonb, p_today date)
returns jsonb
language plpgsql
set search_path = public
as $$
declare d integer; n integer;
begin
  -- 사람이 정한 것(confirmed·rejected)은 지우지도 덮지도 않는다.
  if jsonb_array_length(p_rows) = 0 then raise exception 'foreign_firm_link_put: 빈 목록'; end if;
  delete from public.foreign_firm_link l
   where l.status in ('auto', 'candidate')
     and not exists (select 1 from jsonb_populate_recordset(null::public.foreign_firm_link, p_rows) x
                      where x.entp_key = l.entp_key and x.country = l.country and x.holder_key = l.holder_key);
  get diagnostics d = row_count;
  insert into public.foreign_firm_link as t (entp_key, country, holder_key, relation, status, basis, checked_on)
  select x.entp_key, x.country, x.holder_key, x.relation, x.status, x.basis, p_today
    from jsonb_populate_recordset(null::public.foreign_firm_link, p_rows) x
   where x.status in ('auto', 'candidate')
  on conflict (entp_key, country, holder_key) do update
    set relation = excluded.relation, status = excluded.status, basis = excluded.basis, checked_on = excluded.checked_on
    where t.status in ('auto', 'candidate')
      and (t.relation, t.status, t.basis) is distinct from (excluded.relation, excluded.status, excluded.basis);
  get diagnostics n = row_count;
  return jsonb_build_object('written', n, 'removed', d);
end;
$$;

-- ── 읽기(회원 화면용, 아직 닫힘) ─────────────────────────────────────────────────────
create or replace function public.foreign_firm_search(p_query text, p_limit integer default 20)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  -- 회사 찾기: 나라마다 한 줄. 원천이 둘(NDC·Drugs@FDA)인 미국은 같은 표기 묶음을 합친다.
  with q as (select regexp_replace(lower(trim(coalesce(p_query, ''))), '([\\%_])', '\\\1', 'g') as s),
  hit as (
    select f.country, f.holder_key, (array_agg(f.holder_name order by f.n_active desc, f.source))[1] as holder_name,
           max(f.n_active) as n_active
      from public.foreign_permit_firm f, q
     where char_length(q.s) >= 2 and f.n_active > 0
       and (f.holder_key like '%' || q.s || '%' or lower(f.holder_name) like '%' || q.s || '%')
     group by f.country, f.holder_key
     order by max(f.n_active) desc, f.holder_key
     limit least(greatest(coalesce(p_limit, 20), 1), 50))
  select coalesce(jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name,
                                               'n_active', n_active) order by n_active desc, holder_key), '[]'::jsonb)
    from hit;
$$;

create or replace function public.foreign_permit_items(p_country text, p_holder_key text,
                                                       p_limit integer default 200, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with a as (
    select i.*, count(*) over () as total from public.foreign_permit_item i
     where i.country = p_country and i.holder_key = p_holder_key and p_holder_key <> '' and i.is_active and i.gone_on is null
     order by i.product_name, i.source, i.product_key
     limit least(greatest(coalesce(p_limit, 200), 1), 500) offset greatest(coalesce(p_offset, 0), 0))
  select jsonb_build_object(
    'total', coalesce(max(total), 0),
    'as_of', (select min(last_ok) from public.foreign_permit_state s
               where s.source in (select f.source from public.foreign_permit_firm f
                                   where f.country = p_country and f.holder_key = p_holder_key)),
    'items', coalesce(jsonb_agg(jsonb_build_object(
      'source', source, 'product_key', product_key, 'permit_no', permit_no, 'name', product_name, 'generic', generic_name,
      'holder', holder_name, 'form', dosage_form, 'route', route, 'ingredients', ingr_names, 'strengths', ingr_strengths,
      'ingredient_ids', ingr_ids, 'atc', atc_code, 'rx_otc', rx_otc, 'kind', permit_kind, 'status', status_raw,
      'original_packager', is_original_packager, 'date', permit_date,
      'url', case source
        when 'us_ndc' then 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=' || source_ref
        when 'us_drugsfda' then 'https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo='
                                || regexp_replace(source_ref, '\D', '', 'g')
        else source_ref end) order by product_name, source, product_key), '[]'::jsonb))
  from a;
$$;

create or replace function public.foreign_firms_for_entp(p_entp_key text)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  -- 저절로 이은 것(auto)과 사람이 확인한 것(confirmed)만. candidate 는 회원에게 보이지 않는다.
  select coalesce(jsonb_agg(jsonb_build_object('country', l.country, 'holder_key', l.holder_key, 'name', f.holder_name,
                    'relation', l.relation, 'n_active', f.n_active) order by l.country, f.n_active desc, l.holder_key), '[]'::jsonb)
    from public.foreign_firm_link l
    join lateral (select (array_agg(holder_name order by n_active desc, source))[1] as holder_name, max(n_active) as n_active
                    from public.foreign_permit_firm f where f.country = l.country and f.holder_key = l.holder_key
                  having count(*) > 0) f on true
   where l.entp_key = p_entp_key and l.status in ('auto', 'confirmed');
$$;

revoke all on function public.foreign_permit_shas(text, text, integer) from public, anon, authenticated;
revoke all on function public.foreign_permit_upsert(jsonb, date) from public, anon, authenticated;
revoke all on function public.foreign_permit_gone(text, text[], date) from public, anon, authenticated;
revoke all on function public.foreign_permit_finish(text, date, date, integer) from public, anon, authenticated;
revoke all on function public.foreign_firm_link_sources() from public, anon, authenticated;
revoke all on function public.foreign_firm_link_put(jsonb, date) from public, anon, authenticated;
revoke all on function public.foreign_firm_search(text, integer) from public, anon, authenticated;
revoke all on function public.foreign_permit_items(text, text, integer, integer) from public, anon, authenticated;
revoke all on function public.foreign_firms_for_entp(text) from public, anon, authenticated;
grant execute on function public.foreign_permit_shas(text, text, integer) to service_role;
grant execute on function public.foreign_permit_upsert(jsonb, date) to service_role;
grant execute on function public.foreign_permit_gone(text, text[], date) to service_role;
grant execute on function public.foreign_permit_finish(text, date, date, integer) to service_role;
grant execute on function public.foreign_firm_link_sources() to service_role;
grant execute on function public.foreign_firm_link_put(jsonb, date) to service_role;
grant execute on function public.foreign_firm_search(text, integer) to service_role;
grant execute on function public.foreign_permit_items(text, text, integer, integer) to service_role;
grant execute on function public.foreign_firms_for_entp(text) to service_role;
