-- ============================================================================
-- 246_foreign_permit_store.sql — 해외 허가 제품(미국·EU 중앙허가) 저장
--
-- 무엇: 회원의 회사가 해외에 가진 허가 제품을 보여 주기 위한 저장층. mfds_permit_item(222)은 건드리지 않는다.
--   foreign_permit_item   원천(source)·제품 번호(product_key) 1개 = 1줄. 나라가 늘어도 이 표에 source 만 더한다.
--   foreign_permit_firm   나라·회사 표기 묶음 1개 = 1줄(회사 찾기용). 제품은 허가번호로 센다. 미국 두 원천의 줄 수를 더하지 않는다. foreign_permit_finish 가 다시 만든다.
--   foreign_firm_link     국내 회사(entp_key) ↔ 해외 허가 회사. 이름이 완전히 같은 것만 auto,
--                         나머지는 근거와 함께 candidate 로 두고 사람이 confirmed·rejected 로 바꾼다.
--   foreign_permit_state  원천마다 마지막으로 성공한 날과 줄 수.
--   foreign_permit_maker  미국 라벨에 제조소로 적힌 국내 회사. 라벨·제품(NDC)·제조소 1개 = 1줄. 허가를 가진 회사와 다른 갈래다.
--   foreign_maker_site    제조소(DUNS) ↔ 국내 회사. entp_key 가 비면 국내 허가 자료에 없는 회사라 회원에게 잇지 않는다.
-- 중단·잠정승인: 미국에서 판매 중인 허가가 하나도 없는 회사의 것만 상태와 함께 싣는다(is_active=false). 두 상태를 합치지 않는다.
-- 넣는 도구: foreign_permit_sync.py(회사 잇기는 foreign_firm_link.py, 제조소는 foreign_maker_sync.py). 바뀐 줄만 쓰고, 원천에서 사라진 제품은 지우지 않고 gone_on 을 적는다.
-- 저장하지 않는 것: 라벨 본문, 적응증 글, 담당자 연락처.
-- 권한: 표는 RLS 를 켜고 정책을 두지 않는다. 함수도 모두 service_role 만 부른다.
--   회원 화면용 읽기 함수 3개(foreign_firm_search·foreign_permit_items·foreign_firms_for_entp)는 화면을 만드는
--   migration 에서 authenticated 에게 연다.
-- 되돌리기: rollback/246_foreign_permit_store_down.sql
-- ============================================================================

-- 세고 묶는 단위. NDA·ANDA·BLA 와 EU 번호는 허가번호, 나머지(OTC monograph 의 M012 등)는 허가번호가 아니다.
create or replace function public.foreign_permit_base(p_country text, p_permit_no text)
returns text
language sql
immutable
set search_path = public
as $$ select case when p_country <> 'US' or p_permit_no ~ '^(NDA|ANDA|BLA)[0-9]+$' then p_permit_no end $$;

-- 화면에서 나누는 상태. 그 밖(EU 의 철회·거절 등)은 null 이고 화면에 내지 않는다.
create or replace function public.foreign_permit_status(p_source text, p_is_active boolean, p_status_raw text)
returns text
language sql
immutable
set search_path = public
as $$ select case when p_is_active then 'active'
                  when p_source = 'us_drugsfda' and p_status_raw = 'Discontinued' then 'discontinued'
                  when p_source = 'us_drugsfda' and p_status_raw = 'None (Tentative Approval)' then 'tentative' end $$;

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
  packages             text[] not null default '{}',   -- 포장 설명(포장 번호 포함). 같은 제품번호의 여러 라벨을 합친 것
  label_ids            text[] not null default '{}',   -- 합친 라벨 가운데 source_ref 가 아닌 것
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
  country     text not null,
  holder_key  text not null,
  holder_name text not null,
  n_permits   integer not null,   -- 허가번호 수
  n_other     integer not null,   -- 허가번호가 없는 제품(OTC monograph 등) 수
  n_unmarked  integer not null,   -- 모든 라벨에 원 포장 표시가 없는 줄 수(위 둘에 넣지 않는다)
  n_discontinued integer not null default 0,  -- 판매 중단 허가번호 수. 판매 중인 허가가 없는 회사만 센다
  n_tentative    integer not null default 0,  -- 잠정승인 허가번호 수. 중단과 따로 센다
  primary key (country, holder_key)
);

create table if not exists public.foreign_firm_link (
  entp_key     text not null,
  country      text not null,
  holder_key   text not null,
  relation     text not null check (relation in ('same_company', 'affiliate', 'parent_group')),  -- 같은 회사 / 국내 본사의 계열 / 한국 법인이 속한 해외 그룹
  status       text not null check (status in ('auto', 'candidate', 'confirmed', 'rejected')),
  basis        text not null,
  evidence_url text,
  checked_on   date,           -- 공식 자료를 확인한 날
  ended_on     date,           -- 계열이 아니게 된 첫날(매각·분리). 앞날이면 그날부터 회원 화면에서 저절로 빠진다
  primary key (entp_key, country, holder_key),
  check (ended_on is null or status = 'confirmed'),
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

create table if not exists public.foreign_maker_site (
  maker_id     text primary key,           -- DUNS. 번호 없이 본문에만 적힌 회사는 'name:' + 이름 열쇠
  maker_name   text not null,
  entp_key     text,
  status       text not null check (status in ('auto', 'confirmed', 'rejected')),
  basis        text not null,
  evidence_url text,
  checked_on   date,
  check (status <> 'auto' or (basis = 'exact_name' and entp_key is not null)),
  check (status <> 'confirmed' or evidence_url is not null)
);

create table if not exists public.foreign_permit_maker (
  label_id       text not null,
  product_code   text not null,
  maker_id       text not null,
  maker_name     text not null,
  roles          text[] not null check (cardinality(roles) > 0),   -- 라벨에 적힌 하는 일. api_manufacture·manufacture·analysis·pack …
  basis          text not null check (basis in ('label_field', 'label_text')),
  quote          text check (char_length(quote) <= 240),           -- label_text 일 때 근거 문구
  product_name   text not null,
  permit_no      text,
  rx_otc         text not null check (rx_otc in ('rx', 'otc')),
  label_firm     text not null,
  label_firm_key text not null,
  label_date     date,
  first_seen     date not null,
  primary key (label_id, product_code, maker_id),
  check (basis <> 'label_text' or quote is not null)
);
create index if not exists foreign_permit_maker_maker_idx on public.foreign_permit_maker (maker_id);

alter table public.foreign_maker_site   enable row level security;
alter table public.foreign_permit_maker enable row level security;
revoke all on public.foreign_maker_site, public.foreign_permit_maker from public, anon, authenticated;
grant all on public.foreign_maker_site, public.foreign_permit_maker to service_role;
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
    permit_date, source_ref, packages, label_ids, content_sha, first_seen, changed_on, gone_on)
  select x.source, x.product_key, x.country, x.permit_no, x.product_name, x.generic_name, x.holder_name,
         coalesce(x.holder_key, ''), x.dosage_form, coalesce(x.route, '{}'), coalesce(x.ingr_names, '{}'),
         coalesce(x.ingr_strengths, '{}'), coalesce(x.ingr_ids, '{}'), x.atc_code, x.rx_otc, x.permit_kind,
         x.status_raw, x.is_active, x.is_original_packager, x.permit_date, x.source_ref,
         coalesce(x.packages, '{}'), coalesce(x.label_ids, '{}'), x.content_sha,
         p_today, p_today, null
    from jsonb_populate_recordset(null::public.foreign_permit_item, p_rows) x
  on conflict (source, product_key) do update set
    country = excluded.country, permit_no = excluded.permit_no, product_name = excluded.product_name,
    generic_name = excluded.generic_name, holder_name = excluded.holder_name, holder_key = excluded.holder_key,
    dosage_form = excluded.dosage_form, route = excluded.route, ingr_names = excluded.ingr_names,
    ingr_strengths = excluded.ingr_strengths, ingr_ids = excluded.ingr_ids, atc_code = excluded.atc_code,
    rx_otc = excluded.rx_otc, permit_kind = excluded.permit_kind, status_raw = excluded.status_raw,
    is_active = excluded.is_active, is_original_packager = excluded.is_original_packager,
    permit_date = excluded.permit_date, source_ref = excluded.source_ref, packages = excluded.packages,
    label_ids = excluded.label_ids, content_sha = excluded.content_sha,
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
declare n integer; f integer; c text;
begin
  select count(*) into n from public.foreign_permit_item where source = p_source and gone_on is null;
  if n <> p_expected then
    raise exception 'foreign_permit_finish %: 표 % 줄, 원천 % 줄', p_source, n, p_expected;
  end if;
  c := (select min(country) from public.foreign_permit_item where source = p_source);
  delete from public.foreign_permit_firm where country = c;
  insert into public.foreign_permit_firm (country, holder_key, holder_name, n_permits, n_other, n_unmarked, n_discontinued, n_tentative)
  select country, holder_key, (array_agg(b.holder_name order by b.cnt desc, b.holder_name))[1],
         count(*) filter (where live and has_permit and not unmarked), count(*) filter (where live and not has_permit and not unmarked),
         count(*) filter (where live and unmarked),
         count(*) filter (where not live and stopped), count(*) filter (where not live and not stopped)
    from (select country, holder_key, public.foreign_permit_base(country, permit_no) is not null as has_permit,
                 coalesce(public.foreign_permit_base(country, permit_no), source || ':' || product_key) as base,
                 bool_and(is_original_packager is false) filter (where is_active) as unmarked,
                 bool_or(is_active) as live,
                 bool_or(public.foreign_permit_status(source, is_active, status_raw) = 'discontinued') as stopped,
                 mode() within group (order by holder_name) as holder_name, count(*) as cnt
            from public.foreign_permit_item
           where country = c and gone_on is null and holder_key <> ''
             and public.foreign_permit_status(source, is_active, status_raw) is not null
           group by 1, 2, 3, 4) b
   group by country, holder_key;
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
    'firms', (select coalesce(jsonb_agg(distinct jsonb_build_array(country, holder_key, holder_name, n_permits + n_other + n_unmarked)), '[]'::jsonb)
                from public.foreign_permit_firm));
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

create or replace function public.foreign_maker_sites()
returns jsonb
language sql
stable
set search_path = public
as $$ select coalesce(jsonb_agg(maker_id order by maker_id), '[]'::jsonb) from public.foreign_maker_site where status <> 'rejected' $$;

create or replace function public.foreign_maker_put(p_rows jsonb, p_sites jsonb, p_today date)
returns jsonb
language plpgsql
set search_path = public
as $$
declare old integer; d integer; n integer;
begin
  select count(*) into old from public.foreign_permit_maker;
  if jsonb_array_length(p_rows) = 0 or jsonb_array_length(p_rows) < 0.7 * old then
    raise exception 'foreign_maker_put: % 줄 → % 줄', old, jsonb_array_length(p_rows);
  end if;
  -- 사람이 정한 것(confirmed·rejected)은 덮지 않는다.
  insert into public.foreign_maker_site as t (maker_id, maker_name, entp_key, status, basis, checked_on)
  select x.maker_id, x.maker_name, x.entp_key, 'auto', 'exact_name', p_today
    from jsonb_populate_recordset(null::public.foreign_maker_site, p_sites) x
   where x.status = 'auto' and x.basis = 'exact_name'
  on conflict (maker_id) do nothing;
  delete from public.foreign_permit_maker m
   where not exists (select 1 from jsonb_populate_recordset(null::public.foreign_permit_maker, p_rows) x
                      where x.label_id = m.label_id and x.product_code = m.product_code and x.maker_id = m.maker_id);
  get diagnostics d = row_count;
  insert into public.foreign_permit_maker as t (label_id, product_code, maker_id, maker_name, roles, basis, quote, product_name,
         permit_no, rx_otc, label_firm, label_firm_key, label_date, first_seen)
  select x.label_id, x.product_code, x.maker_id, x.maker_name, x.roles, x.basis, x.quote, x.product_name,
         x.permit_no, x.rx_otc, x.label_firm, x.label_firm_key, x.label_date, p_today
    from jsonb_populate_recordset(null::public.foreign_permit_maker, p_rows) x
  on conflict (label_id, product_code, maker_id) do update set
    maker_name = excluded.maker_name, roles = excluded.roles, basis = excluded.basis, quote = excluded.quote,
    product_name = excluded.product_name, permit_no = excluded.permit_no, rx_otc = excluded.rx_otc,
    label_firm = excluded.label_firm, label_firm_key = excluded.label_firm_key, label_date = excluded.label_date;
  select count(*) into n from public.foreign_permit_maker;
  if n <> jsonb_array_length(p_rows) then
    raise exception 'foreign_maker_put: 표 % 줄, 보낸 % 줄', n, jsonb_array_length(p_rows);
  end if;
  insert into public.foreign_permit_state as s (source, last_ok, n_items) values ('us_dailymed_maker', p_today, n)
  on conflict (source) do update set last_ok = excluded.last_ok, n_items = excluded.n_items;
  return jsonb_build_object('rows', n, 'removed', d);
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
  with q as (select regexp_replace(lower(trim(coalesce(p_query, ''))), '([\\%_])', '\\\1', 'g') as s),
  hit as (
    select f.* from public.foreign_permit_firm f, q
     where char_length(q.s) >= 2
       and (f.holder_key like '%' || q.s || '%' or lower(f.holder_name) like '%' || q.s || '%')
     order by f.n_permits + f.n_other desc, f.n_unmarked desc, f.n_discontinued desc, f.holder_key, f.country
     limit least(greatest(coalesce(p_limit, 20), 1), 50))
  select coalesce(jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name,
           'n_permits', n_permits, 'n_other', n_other, 'n_unmarked', n_unmarked,
           'n_discontinued', n_discontinued, 'n_tentative', n_tentative)
           order by n_permits + n_other desc, n_unmarked desc, n_discontinued desc, holder_key, country), '[]'::jsonb)
    from hit;
$$;

create or replace function public.foreign_permit_items(p_country text, p_holder_key text,
                                                       p_limit integer default 200, p_offset integer default 0,
                                                       p_status text default 'active')
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  -- p_status 는 active·discontinued·tentative 가운데 하나. 섞어서 주지 않는다. 허가번호 하나는 한 상태에만 나온다.
  -- 한 줄 = 허가번호 하나. 그 회사가 낸 판매 목록(NDC)·함량은 products 로 아래에 묶는다. 허가번호가 없으면 제품 하나가 한 줄.
  with a as (
    select i.*, public.foreign_permit_status(i.source, i.is_active, i.status_raw) as st, coalesce(public.foreign_permit_base(i.country, i.permit_no), i.source || ':' || i.product_key) as base,
           public.foreign_permit_base(i.country, i.permit_no) is not null as has_permit
      from public.foreign_permit_item i
     where i.country = p_country and i.holder_key = p_holder_key and p_holder_key <> '' and i.gone_on is null
       and public.foreign_permit_status(i.source, i.is_active, i.status_raw) is not null),
  c as (select base, case when bool_or(st = 'active') then 'active' when bool_or(st = 'discontinued') then 'discontinued'
                          else 'tentative' end as cls from a group by base),
  g as (
    select base, bool_or(has_permit) as has_permit,
           (array_agg(product_name order by (source = 'us_ndc'), product_key))[1] as name,
           (array_agg(generic_name order by product_key) filter (where generic_name is not null))[1] as generic,
           (array_agg(permit_kind order by (source = 'us_ndc'), product_key))[1] as kind,
           (array_agg(atc_code order by product_key) filter (where atc_code is not null))[1] as atc,
           bool_and(is_original_packager is false) as unmarked,
           min(permit_date) filter (where source <> 'us_ndc') as approved_on,
           min(permit_date) filter (where source = 'us_ndc') as marketed_on,
           jsonb_agg(jsonb_build_object(
             'source', source, 'product_key', product_key, 'name', product_name, 'form', dosage_form, 'route', route,
             'ingredients', ingr_names, 'strengths', ingr_strengths, 'ingredient_ids', ingr_ids, 'rx_otc', rx_otc,
             'status', status_raw, 'original_packager', is_original_packager, 'packages', packages,
             'url', case source
               when 'us_ndc' then 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=' || source_ref
               when 'us_drugsfda' then 'https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo='
                                       || regexp_replace(source_ref, '\D', '', 'g')
               else source_ref end) order by (source = 'us_ndc'), product_key) as products
      from a join c using (base) where c.cls = p_status and (a.st = 'active' or p_status <> 'active') group by base),
  p as (select g.*, row_number() over (order by name, base) as rn from g
         order by name, base limit least(greatest(coalesce(p_limit, 200), 1), 500) offset greatest(coalesce(p_offset, 0), 0))
  select jsonb_build_object(
    'status', p_status, 'total', (select count(*) from g),
    'as_of', (select min(last_ok) from public.foreign_permit_state s where s.source in (select source from a)),
    'items', coalesce(jsonb_agg(jsonb_build_object('permit_no', case when has_permit then base end, 'name', name,
      'permit_holder', (select min(d.holder_name) from public.foreign_permit_item d
                         where has_permit and d.permit_no = base and d.source <> 'us_ndc' and d.gone_on is null),
      'unmarked', unmarked,
      'generic', generic, 'kind', kind, 'atc', atc, 'approved_on', approved_on, 'marketed_on', marketed_on,
      'products', products) order by rn), '[]'::jsonb))
  from p;
$$;

-- 라벨에 제조소로 적힌 미국 제품. 회원 자신의 허가와 확인된 계열의 허가로 이미 나온 것은 뺀다(세 갈래가 겹치지 않는다).
-- 라벨에 적힌 것만이라 전부가 아니다. 화면 제목은 '라벨에 제조소로 적힌 미국 제품'.
create or replace function public.foreign_made_items(p_entp_key text, p_rx_otc text, p_limit integer default 200, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with mine as (
    select l.holder_key from public.foreign_firm_link l
     where l.entp_key = p_entp_key and l.country = 'US' and l.status in ('auto', 'confirmed')
       and (l.ended_on is null or l.ended_on > (now() at time zone 'Asia/Seoul')::date)),
  a as (
    select m.*, coalesce(public.foreign_permit_base('US', m.permit_no), 'label:' || m.label_id) as base
      from public.foreign_maker_site s join public.foreign_permit_maker m on m.maker_id = s.maker_id
     where s.entp_key = p_entp_key and s.status in ('auto', 'confirmed') and m.rx_otc = p_rx_otc
       and m.label_firm_key not in (select holder_key from mine)
       and not exists (select 1 from public.foreign_permit_item i join mine on mine.holder_key = i.holder_key
                        where i.country = 'US' and i.gone_on is null and i.permit_no = m.permit_no
                          and public.foreign_permit_base('US', m.permit_no) is not null)),
  g as (
    select base, (array_agg(product_name order by label_date desc nulls last, product_code))[1] as name,
           max(public.foreign_permit_base('US', permit_no)) as permit_no, max(label_date) as label_date,
           -- 하는 일은 라벨의 제조소 칸에 적힌 것만. 본문에만 적힌 것은 하는 일로 옮기지 않고 라벨 문구(quote)를 준다.
           coalesce((select jsonb_agg(distinct r) from a b, unnest(b.roles) r where b.base = a.base and b.basis = 'label_field'), '[]'::jsonb) as roles,
           (array_agg(quote order by label_date desc nulls last, product_code) filter (where basis = 'label_text'))[1] as quote,
           jsonb_agg(jsonb_build_object('product_code', product_code, 'name', product_name, 'label_firm', label_firm,
             'maker_name', maker_name, 'roles', case when basis = 'label_field' then to_jsonb(roles) else '[]'::jsonb end,
             'basis', basis, 'quote', quote, 'label_date', label_date,
             'url', 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=' || label_id)
             order by label_date desc nulls last, label_id, product_code) as labels
      from a group by base),
  p as (select g.*, row_number() over (order by name, base) as rn from g
         order by name, base limit least(greatest(coalesce(p_limit, 200), 1), 500) offset greatest(coalesce(p_offset, 0), 0))
  select jsonb_build_object('rx_otc', p_rx_otc, 'total', (select count(*) from g),
    'as_of', (select last_ok from public.foreign_permit_state where source = 'us_dailymed_maker'),
    'items', coalesce(jsonb_agg(jsonb_build_object('permit_no', permit_no, 'name', name, 'roles', roles, 'quote', quote,
      'label_date', label_date, 'labels', labels) order by rn), '[]'::jsonb))
  from p;
$$;

create or replace function public.foreign_firms_for_entp(p_entp_key text)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  -- 저절로 이은 것(auto)과 사람이 확인한 것(confirmed)만. candidate 는 회원에게 보이지 않는다.
  -- 회원 자신의 허가(own), 이름이 다른 계열 회사의 허가(affiliates), 라벨에 제조소로 적힌 제품 수(made)를 나눠 준다.
  -- 셋은 겹치지 않으며 더한 수는 주지 않는다. made 의 목록은 foreign_made_items 로 읽는다.
  with x as (
    select l.relation, l.country, l.holder_key, f.holder_name, f.n_permits, f.n_other, f.n_unmarked,
           f.n_discontinued, f.n_tentative
      from public.foreign_firm_link l
      join public.foreign_permit_firm f on f.country = l.country and f.holder_key = l.holder_key
     where l.entp_key = p_entp_key and l.status in ('auto', 'confirmed')
       and (l.ended_on is null or l.ended_on > (now() at time zone 'Asia/Seoul')::date)
  ), y as (
    select x.relation = 'same_company' own,
           jsonb_agg(jsonb_build_object('country', x.country, 'holder_key', x.holder_key, 'name', x.holder_name,
             'relation', x.relation, 'n_permits', x.n_permits, 'n_other', x.n_other, 'n_unmarked', x.n_unmarked,
             'n_discontinued', x.n_discontinued, 'n_tentative', x.n_tentative)
             order by x.country, x.n_permits + x.n_other desc, x.n_unmarked desc, x.holder_key) j
      from x group by 1
  )
  select jsonb_build_object('own', coalesce((select j from y where own), '[]'::jsonb),
                            'affiliates', coalesce((select j from y where not own), '[]'::jsonb),
                            'made', jsonb_build_object('rx', public.foreign_made_items(p_entp_key, 'rx', 1)->'total',
                                                       'otc', public.foreign_made_items(p_entp_key, 'otc', 1)->'total'));
$$;

revoke all on function public.foreign_permit_base(text, text) from public, anon, authenticated;
revoke all on function public.foreign_permit_shas(text, text, integer) from public, anon, authenticated;
revoke all on function public.foreign_permit_upsert(jsonb, date) from public, anon, authenticated;
revoke all on function public.foreign_permit_gone(text, text[], date) from public, anon, authenticated;
revoke all on function public.foreign_permit_finish(text, date, date, integer) from public, anon, authenticated;
revoke all on function public.foreign_firm_link_sources() from public, anon, authenticated;
revoke all on function public.foreign_firm_link_put(jsonb, date) from public, anon, authenticated;
revoke all on function public.foreign_firm_search(text, integer) from public, anon, authenticated;
revoke all on function public.foreign_permit_items(text, text, integer, integer, text) from public, anon, authenticated;
revoke all on function public.foreign_permit_status(text, boolean, text) from public, anon, authenticated;
revoke all on function public.foreign_maker_sites() from public, anon, authenticated;
revoke all on function public.foreign_maker_put(jsonb, jsonb, date) from public, anon, authenticated;
revoke all on function public.foreign_made_items(text, text, integer, integer) from public, anon, authenticated;
revoke all on function public.foreign_firms_for_entp(text) from public, anon, authenticated;
grant execute on function public.foreign_permit_base(text, text) to service_role;
grant execute on function public.foreign_permit_shas(text, text, integer) to service_role;
grant execute on function public.foreign_permit_upsert(jsonb, date) to service_role;
grant execute on function public.foreign_permit_gone(text, text[], date) to service_role;
grant execute on function public.foreign_permit_finish(text, date, date, integer) to service_role;
grant execute on function public.foreign_firm_link_sources() to service_role;
grant execute on function public.foreign_firm_link_put(jsonb, date) to service_role;
grant execute on function public.foreign_firm_search(text, integer) to service_role;
grant execute on function public.foreign_permit_items(text, text, integer, integer, text) to service_role;
grant execute on function public.foreign_permit_status(text, boolean, text) to service_role;
grant execute on function public.foreign_maker_sites() to service_role;
grant execute on function public.foreign_maker_put(jsonb, jsonb, date) to service_role;
grant execute on function public.foreign_made_items(text, text, integer, integer) to service_role;
grant execute on function public.foreign_firms_for_entp(text) to service_role;
