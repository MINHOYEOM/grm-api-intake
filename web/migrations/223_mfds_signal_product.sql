-- ============================================================================
-- 223_mfds_signal_product.sql — 식약처 회수·행정처분 ↔ 허가 제품 연결, '같은 성분' 찾기
--
-- 먼저 적용할 것: 222_mfds_permit_store.sql (mfds_permit_item · mfds_ingredient_code)
-- 표
--   mfds_signal_scope     시그널 1건 = 1줄. 처분 범위(품목·제형·공장 전체·적합판정·임상·마약류)와 처리한 원문 지문.
--   mfds_signal_product   시그널 1건 × 제품 1개 = 1줄. 못 이은 이름도 item_seq 없이 남긴다.
--   mfds_item_unlisted    허가 자료에 없는 품목코드와 그 품목구분(한약(생약)제제·의약외품 …).
--   mfds_ingredient_key   성분코드 1개 = 1줄. 완전 일치 키와, 염·수화물을 뗀 키(grm_ingredient_match 가 계산).
-- 지키는 것
--   - 이름 일부가 겹친다고 잇지 않는다. 키 전체가 같을 때만 잇는다(에스오메프라졸 ≠ 오메프라졸).
--   - 성분을 모르는 제품은 결과에서 조용히 빠지지 않는다: mfds_signal_product_gaps 가 까닭과 함께 돌려준다.
--   - 회수 사유·처분 본문은 옮겨 담지 않는다(raw_signals 가 정본). 사업자번호도 담지 않는다.
-- 권한: 표와 함수 모두 service_role 만. 회원 화면을 붙일 때 그 화면의 함수에서 연다.
-- 되돌리기: rollback/223_mfds_signal_product_down.sql
-- ============================================================================

create table if not exists public.mfds_signal_scope (
  raw_signal_id  text primary key,
  source_kind    text not null check (source_kind in ('recall-quality', 'admin-action')),
  firm_name      text not null default '',
  scopes         text[] not null check (cardinality(scopes) > 0 and scopes <@ array[
                   'items', 'dosage_form', 'firm', 'gmp_cert', 'clinical', 'narcotic', 'other']::text[]),
  forms          text[] not null default '{}',
  incomplete     boolean not null default false,   -- 원문이 '등 77품목' 처럼 목록을 줄였다
  input_sha      text not null check (input_sha ~ '^[0-9a-f]{64}$'),
  rule_version   text not null,
  linked_at      timestamptz not null default now()
);

create table if not exists public.mfds_signal_product (
  raw_signal_id  text not null references public.mfds_signal_scope (raw_signal_id) on delete cascade,
  ordinal        integer not null check (ordinal >= 1),
  item_seq       text check (item_seq ~ '^[0-9]{9}$'),
  basis          text not null check (basis in ('code', 'name', 'check', 'none')),
  role           text not null check (role in ('holder', 'consignor')),
  mention        text not null default '',         -- 원문에 적힌 제품 이름
  firm_name      text not null default '',         -- 그 제품의 업체(위탁사 제품이면 위탁사)
  primary key (raw_signal_id, ordinal),
  check ((basis = 'none') = (item_seq is null))
);
create index if not exists mfds_signal_product_item_idx on public.mfds_signal_product (item_seq);

create table if not exists public.mfds_item_unlisted (
  item_seq    text primary key check (item_seq ~ '^[0-9]{9}$'),
  gubun       text,                                -- 품목구분. 확인하지 못했으면 null
  checked_at  timestamptz not null default now()
);

create table if not exists public.mfds_ingredient_key (
  m_code        text primary key check (m_code ~ '^M[0-9]{5,8}$'),
  name_key      text not null check (name_key <> ''),
  base_key      text not null check (base_key <> ''),
  rule_version  text not null,
  updated_at    timestamptz not null default now()
);
create index if not exists mfds_ingredient_key_base_idx on public.mfds_ingredient_key (base_key);
create index if not exists mfds_ingredient_key_name_idx on public.mfds_ingredient_key (name_key);
-- 222 에는 main_codes 색인만 있다. 이름만 온 주성분은 드물어 그 줄만 담는다.
create index if not exists mfds_permit_item_main_uncoded_gin on public.mfds_permit_item using gin (main_uncoded)
  where main_uncoded <> '{}';

alter table public.mfds_signal_scope enable row level security;
alter table public.mfds_signal_product enable row level security;
alter table public.mfds_item_unlisted enable row level security;
alter table public.mfds_ingredient_key enable row level security;
revoke all on public.mfds_signal_scope, public.mfds_signal_product,
              public.mfds_item_unlisted, public.mfds_ingredient_key
  from public, anon, authenticated;
grant all on public.mfds_signal_scope, public.mfds_signal_product,
             public.mfds_item_unlisted, public.mfds_ingredient_key
  to service_role;

-- ---------------------------------------------------------------------------
-- 쓰기: 시그널마다 범위 1줄과 제품 줄을 통째로 바꿔 넣는다(한 거래 안에서).
--   p_rows = [{raw_signal_id, source_kind, firm_name, scopes[], forms[], incomplete, input_sha, rule_version,
--              products: [{item_seq, basis, role, mention, firm_name}]}]
-- ---------------------------------------------------------------------------
create or replace function public.mfds_signal_product_replace(p_rows jsonb)
returns integer
language plpgsql
set search_path = public
as $$
declare
  r jsonb;
  n integer := 0;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' then
    return 0;
  end if;
  for r in select * from jsonb_array_elements(p_rows) loop
    insert into public.mfds_signal_scope as t
      (raw_signal_id, source_kind, firm_name, scopes, forms, incomplete, input_sha, rule_version, linked_at)
    values (r->>'raw_signal_id', r->>'source_kind', coalesce(r->>'firm_name', ''),
            array(select jsonb_array_elements_text(r->'scopes')),
            array(select jsonb_array_elements_text(r->'forms')),
            coalesce((r->>'incomplete')::boolean, false), r->>'input_sha', r->>'rule_version', now())
    on conflict (raw_signal_id) do update set
      source_kind = excluded.source_kind, firm_name = excluded.firm_name, scopes = excluded.scopes,
      forms = excluded.forms, incomplete = excluded.incomplete, input_sha = excluded.input_sha,
      rule_version = excluded.rule_version, linked_at = excluded.linked_at;
    delete from public.mfds_signal_product where raw_signal_id = r->>'raw_signal_id';
    insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name)
    select r->>'raw_signal_id', p.ord::integer, nullif(p.v->>'item_seq', ''), p.v->>'basis', p.v->>'role',
           coalesce(p.v->>'mention', ''), coalesce(p.v->>'firm_name', '')
      from jsonb_array_elements(r->'products') with ordinality as p(v, ord);
    n := n + 1;
  end loop;
  return n;
end;
$$;

-- ---------------------------------------------------------------------------
-- 읽기 1: 이 허가 제품과 같은 주성분을 쓰는 제품의 회수·처분.
--   coverage   all  = 주성분 구성이 같다 / part = 여러 성분 가운데 일부만 같다
--   same_form  false = 이어진 성분 가운데 염·수화물·규격이 다른 것이 있다
--   products_with_ingredient = 이어진 성분 중 가장 드문 것을 쓰는 허가 제품 수. 흔한 성분(포도당 등)을 뒤로 보내는 데 쓴다.
--   같은 제품 자신의 시그널은 is_same_item 으로 갈라 준다.
-- ---------------------------------------------------------------------------
create or replace function public.mfds_signals_same_ingredient(p_item_seq text)
returns table (raw_signal_id text, item_seq text, item_name text, entp_name text, basis text, is_same_item boolean,
               coverage text, same_form boolean, shared_names text[], products_with_ingredient bigint)
language sql
stable
set search_path = public
set statement_timeout = '5s'
as $$
  -- 허가 표(4만여 줄)를 통째로 훑지 않는다: 내 성분에서 출발해 색인으로 그 성분의 제품만 읽는다.
  -- 두 칸 조건을 or 로 묶으면 색인을 못 타므로 union 으로 나눈다. lateral 의 offset 0·limit 1 은 줄마다 색인을 타게 한다.
  with mine as (
    select c.code, coalesce(k.name_key, c.code) as name_key, coalesce(k.base_key, c.code) as base_key
      from public.mfds_permit_item i
      cross join lateral unnest(i.main_codes) as c(code)
      left join public.mfds_ingredient_key k on k.m_code = c.code
     where i.item_seq = p_item_seq
    union
    -- 코드 없이 이름만 온 성분(222 main_uncoded). 이름 전체가 같아야 같은 성분이다.
    select null, u.name,
           coalesce((select min(k.base_key) from public.mfds_ingredient_key k where k.name_key = u.name), u.name)
      from public.mfds_permit_item i
      cross join lateral unnest(i.main_uncoded) as u(name)
     where i.item_seq = p_item_seq
  ), mine_n as (
    select count(distinct base_key) as n from mine
  ), bases as (
    select b.base_key,
           array(select k.m_code from public.mfds_ingredient_key k where k.base_key = b.base_key)
             || array(select m.code from mine m where m.base_key = b.base_key and m.code is not null) as codes,
           array(select k.name_key from public.mfds_ingredient_key k where k.base_key = b.base_key)
             || array(select m.name_key from mine m where m.base_key = b.base_key) || b.base_key as names
      from (select distinct base_key from mine) b
  ), users as (
    select b.base_key, x.item_seq from bases b
      cross join lateral (select i.item_seq from public.mfds_permit_item i
                           where i.main_codes && b.codes offset 0) x
    union
    select b.base_key, x.item_seq from bases b
      cross join lateral (select i.item_seq from public.mfds_permit_item i
                           where i.main_uncoded <> '{}' and i.main_uncoded && b.names offset 0) x
  ), usage as (
    select base_key, count(*) as n from users group by base_key
  ), targets as (
    select t.item_seq, x.item_name, x.entp_name, x.main_codes, x.main_uncoded
      from (select distinct u.item_seq from users u
             where exists (select 1 from public.mfds_signal_product p where p.item_seq = u.item_seq)) t
      cross join lateral (select i.item_name, i.entp_name, i.main_codes, i.main_uncoded
                            from public.mfds_permit_item i where i.item_seq = t.item_seq limit 1) x
  ), theirs as (
    select t.item_seq, c.code, coalesce(k.name_key, c.code) as name_key, coalesce(k.base_key, c.code) as base_key,
           coalesce(d.name_raw, c.code) as shown
      from targets t
      cross join lateral unnest(t.main_codes) as c(code)
      left join public.mfds_ingredient_key k on k.m_code = c.code
      left join public.mfds_ingredient_code d on d.m_code = c.code
    union
    select t.item_seq, null, u.name,
           coalesce((select min(k.base_key) from public.mfds_ingredient_key k where k.name_key = u.name), u.name), u.name
      from targets t
      cross join lateral unnest(t.main_uncoded) as u(name)
  ), theirs_n as (
    select h.item_seq, count(distinct h.base_key) as n from theirs h group by h.item_seq
  ), hit as (
    select h.item_seq, h.base_key, min(h.shown) as shown,
           bool_or(coalesce(h.code = m.code, false) or h.name_key = m.name_key) as same_form
      from theirs h join mine m on m.base_key = h.base_key
     group by h.item_seq, h.base_key
  ), scored as (
    select h.item_seq, count(*) as n, bool_and(h.same_form) as same_form,
           array_agg(h.shown order by h.shown) as shared_names, min(u.n) as rarest
      from hit h join usage u on u.base_key = h.base_key
     group by h.item_seq
  )
  select p.raw_signal_id, s.item_seq, i.item_name, i.entp_name, p.basis, s.item_seq = p_item_seq,
         case when s.n = mine_n.n and s.n = tn.n then 'all' else 'part' end,
         s.same_form, s.shared_names, s.rarest
    from scored s
    cross join mine_n
    join theirs_n tn on tn.item_seq = s.item_seq
    join targets i on i.item_seq = s.item_seq
    join public.mfds_signal_product p on p.item_seq = s.item_seq
   order by (s.item_seq = p_item_seq) desc, (s.n = mine_n.n and s.n = tn.n) desc, s.same_form desc,
            s.rarest, p.raw_signal_id, s.item_seq;
$$;

-- ---------------------------------------------------------------------------
-- 읽기 2: 성분으로 견줄 수 없는 시그널 제품과 그 까닭. 화면은 이것을 '해당 없음'이 아니라 '확인 필요'로 다룬다.
-- ---------------------------------------------------------------------------
create or replace function public.mfds_signal_product_gaps()
returns table (raw_signal_id text, source_kind text, ordinal integer, item_seq text, mention text, firm_name text,
               reason text, gubun text)
language sql
stable
set search_path = public
set statement_timeout = '5s'
as $$
  select p.raw_signal_id, s.source_kind, p.ordinal, p.item_seq, p.mention, p.firm_name,
         case when p.basis = 'none' then 'product_not_found'
              when p.basis = 'check' then 'several_candidates'
              when i.item_seq is null and u.gubun is not null then 'not_in_permit_data'
              when i.item_seq is null then 'permit_not_loaded'
              when cardinality(i.main_codes) + cardinality(i.main_uncoded) = 0 then 'no_main_ingredient'
              else 'uncoded_ingredient' end,
         u.gubun
    from public.mfds_signal_product p
    join public.mfds_signal_scope s on s.raw_signal_id = p.raw_signal_id
    left join public.mfds_permit_item i on i.item_seq = p.item_seq
    left join public.mfds_item_unlisted u on u.item_seq = p.item_seq
   where p.basis in ('none', 'check') or i.item_seq is null
      or cardinality(i.main_codes) + cardinality(i.main_uncoded) = 0
      -- 이름만 온 성분인데 성분 사전에 같은 이름이 없으면 염이 다른 제품을 놓칠 수 있다
      or exists (select 1 from unnest(i.main_uncoded) as n(name)
                  where not exists (select 1 from public.mfds_ingredient_key k where k.name_key = n.name))
   order by p.raw_signal_id, p.ordinal;
$$;

revoke all on function public.mfds_signal_product_replace(jsonb) from public, anon, authenticated;
revoke all on function public.mfds_signals_same_ingredient(text) from public, anon, authenticated;
revoke all on function public.mfds_signal_product_gaps() from public, anon, authenticated;
grant execute on function public.mfds_signal_product_replace(jsonb) to service_role;
grant execute on function public.mfds_signals_same_ingredient(text) to service_role;
grant execute on function public.mfds_signal_product_gaps() to service_role;
