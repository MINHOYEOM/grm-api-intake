-- ============================================================================
-- 221_mfds_permit_store.sql — 식약처 의약품 허가 자료(DrugPrdtPrmsnInfoService08 상세) 저장
--
-- 무엇: 회원이 회사를 등록하면 그 회사의 허가 품목 → 주성분·첨가제·허가사항을 보여 주기 위한 저장층.
--   mfds_permit_item          품목기준코드(ITEM_SEQ) 1개 = 1줄. 원문 칸 그대로 + 성분 코드 배열.
--   mfds_ingredient_code      M코드 1개 = 1줄(이름 원문·정규화 이름·묶음 키). 같은 물질의 여러 코드는 group_key 로 묶는다.
--   mfds_permit_item_change   바뀐 칸만 전·후 값으로 남긴다(무엇이 바뀌었는지가 곧 시그널).
--   mfds_permit_sync_state    전체·변경분 받기의 이어하기 지점.
-- 저장하지 않는 것:
--   BIZRNO(사업자번호) — 수집 도구가 행을 만들 때 버린다(저장·기록 금지).
--   효능·용법·주의(EE/UD/NB/PN_DOC_DATA) — 100건에 약 2.7MB. 원문 PDF 주소는 품목코드로 만들어 함수가 돌려준다.
-- 크기(실측 2026-12-28, 실행 52248135514 기준 추정): 문서 칸을 빼면 품목당 원문 약 1.5KB → 42,664품목 약 65MB(TOAST 압축 전).
--   첨가제는 줄로 펼치지 않고 text[] + GIN 으로 둔다(펼치면 약 60만 줄).
-- 권한: 표는 RLS 를 켜고 정책을 두지 않는다 → service_role 만 읽고 쓴다. anon·authenticated 는 명시해서 revoke.
--   읽기는 함수 3개(authenticated 만 EXECUTE). 쓰기 함수는 service_role 만.
-- 적용 후 확인:
--   select grantee, routine_name, privilege_type from information_schema.routine_privileges
--    where routine_name like 'mfds_permit%' or routine_name like 'mfds_ingr%' order by 2, 1;
--   → 읽기 3개는 authenticated(+postgres), 쓰기 2개는 service_role(+postgres). anon 이 보이면 안 된다.
-- 되돌리기: rollback/221_mfds_permit_store_down.sql
-- ============================================================================

create or replace function public.mfds_ingr_norm(p text)
returns text
language sql
immutable
parallel safe
set search_path = public
as $$
  -- 이름 정규화: 공백 제거 + 영문 소문자. 수집 도구(mfds_permit_sync.ingr_norm)와 같은 규칙이어야 한다(시험으로 고정).
  select lower(regexp_replace(coalesce(p, ''), '\s+', '', 'g'));
$$;

create table if not exists public.mfds_permit_item (
  item_seq            text primary key check (item_seq ~ '^[0-9]{6,12}$'),
  item_name           text not null check (char_length(item_name) <= 500),
  item_eng_name       text,
  entp_name           text not null check (char_length(entp_name) <= 200),
  entp_key            text not null check (char_length(entp_key) <= 200),  -- 이름에서 (주)·주식회사·공백을 뺀 것
  entp_no             text,            -- 업체 허가번호(ENTP_NO). 같은 이름에 둘인 회사가 있어 이름과 함께 쓴다
  entp_eng_name       text,
  cancel_name         text,            -- 정상 / 취하 / 유효기간만료 / … 원문 그대로
  cancel_date         date,
  item_permit_date    date,
  change_date         date,
  etc_otc             text,            -- 전문/일반
  permit_kind         text,
  induty_type         text,
  main_ingr_raw       text,            -- MAIN_ITEM_INGR 원문 "[M코드]이름|…"
  main_codes          text[] not null default '{}',
  ingr_raw            text,            -- INGR_NAME 원문(첨가제) "[M코드]이름|…"
  ingr_codes          text[] not null default '{}',
  material_raw        text,            -- MATERIAL_NAME 원문(총량·성분명·분량·단위·규격 KP/USP/JP …)
  storage_method      text,
  valid_term          text,
  pack_unit           text,
  cnsgn_manuf         text,            -- 위탁제조업체(약 절반만 채워져 온다)
  reexam_target       text,
  reexam_date         text,
  atc_code            text,
  edi_code            text,
  rare_drug_yn        text,
  make_material_flag  text,
  change_history_raw  text,            -- GBN_NAME 원문 "변경종류, YYYY-MM-DD/…"
  content_sha         text not null check (content_sha ~ '^[0-9a-f]{64}$'),
  first_seen          date not null default current_date,
  last_seen           date not null default current_date,
  fetched_at          timestamptz not null default now()
);

create index if not exists mfds_permit_item_entp_key_idx on public.mfds_permit_item (entp_key);
create index if not exists mfds_permit_item_entp_no_idx on public.mfds_permit_item (entp_no);
create index if not exists mfds_permit_item_ingr_codes_gin on public.mfds_permit_item using gin (ingr_codes);
create index if not exists mfds_permit_item_main_codes_gin on public.mfds_permit_item using gin (main_codes);

create table if not exists public.mfds_ingredient_code (
  m_code      text primary key check (m_code ~ '^M[0-9]{5,8}$'),
  name_raw    text not null check (char_length(name_raw) <= 300),
  name_norm   text not null,
  group_key   text not null,           -- 기본 = name_norm. 사람이 묶은 값(또는 성분 규칙 모듈)이 있으면 그것을 지킨다
  group_manual boolean not null default false,
  first_seen  date not null default current_date,
  last_seen   date not null default current_date
);
create index if not exists mfds_ingredient_code_norm_idx on public.mfds_ingredient_code (name_norm);
create index if not exists mfds_ingredient_code_group_idx on public.mfds_ingredient_code (group_key);

create table if not exists public.mfds_permit_item_change (
  id        bigint generated always as identity primary key,
  item_seq  text not null references public.mfds_permit_item (item_seq),
  seen_on   date not null,
  kind      text not null check (kind in ('new', 'changed')),
  fields    text[] not null,
  before    jsonb,
  after     jsonb
);
create index if not exists mfds_permit_item_change_seen_idx on public.mfds_permit_item_change (seen_on);
create index if not exists mfds_permit_item_change_item_idx on public.mfds_permit_item_change (item_seq, seen_on desc);

create table if not exists public.mfds_permit_sync_state (
  job        text primary key check (job ~ '^[a-z0-9_]{2,40}$'),
  state      jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

alter table public.mfds_permit_item enable row level security;
alter table public.mfds_ingredient_code enable row level security;
alter table public.mfds_permit_item_change enable row level security;
alter table public.mfds_permit_sync_state enable row level security;
revoke all on public.mfds_permit_item, public.mfds_ingredient_code,
              public.mfds_permit_item_change, public.mfds_permit_sync_state
  from public, anon, authenticated;
grant all on public.mfds_permit_item, public.mfds_ingredient_code,
             public.mfds_permit_item_change, public.mfds_permit_sync_state
  to service_role;

-- ---------------------------------------------------------------------------
-- 쓰기: 품목 upsert. 지문(content_sha)이 같으면 last_seen 만 고친다.
--   다르면 바뀐 칸 이름과 전·후 값을 change 에 남긴다. p_record_new=false(첫 전체 받기)면 새 품목은 change 에 안 남긴다.
-- 반환: {"new": n, "changed": n, "same": n}
-- ---------------------------------------------------------------------------
create or replace function public.mfds_permit_upsert(p_rows jsonb, p_record_new boolean default true)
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
  n_new    integer := 0;
  n_chg    integer := 0;
  n_same   integer := 0;
  tracked  constant text[] := array[
    'item_name','item_eng_name','entp_name','entp_key','entp_no','entp_eng_name','cancel_name','cancel_date',
    'item_permit_date','change_date','etc_otc','permit_kind','induty_type','main_ingr_raw','main_codes',
    'ingr_raw','ingr_codes','material_raw','storage_method','valid_term','pack_unit','cnsgn_manuf',
    'reexam_target','reexam_date','atc_code','edi_code','rare_drug_yn','make_material_flag','change_history_raw'];
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' then
    return jsonb_build_object('new', 0, 'changed', 0, 'same', 0);
  end if;
  for r in select * from jsonb_array_elements(p_rows) loop
    select to_jsonb(t) into old_row from public.mfds_permit_item t where t.item_seq = r->>'item_seq';
    if old_row is not null and old_row->>'content_sha' = r->>'content_sha' then
      update public.mfds_permit_item set last_seen = greatest(last_seen, current_date), fetched_at = now()
       where item_seq = r->>'item_seq';
      n_same := n_same + 1;
      continue;
    end if;
    insert into public.mfds_permit_item as t (
      item_seq, item_name, item_eng_name, entp_name, entp_key, entp_no, entp_eng_name, cancel_name, cancel_date,
      item_permit_date, change_date, etc_otc, permit_kind, induty_type, main_ingr_raw, main_codes, ingr_raw,
      ingr_codes, material_raw, storage_method, valid_term, pack_unit, cnsgn_manuf, reexam_target, reexam_date,
      atc_code, edi_code, rare_drug_yn, make_material_flag, change_history_raw, content_sha)
    select x.item_seq, x.item_name, x.item_eng_name, x.entp_name, x.entp_key, x.entp_no, x.entp_eng_name,
           x.cancel_name, x.cancel_date, x.item_permit_date, x.change_date, x.etc_otc, x.permit_kind, x.induty_type,
           x.main_ingr_raw, coalesce(x.main_codes, '{}'), x.ingr_raw, coalesce(x.ingr_codes, '{}'), x.material_raw,
           x.storage_method, x.valid_term, x.pack_unit, x.cnsgn_manuf, x.reexam_target, x.reexam_date, x.atc_code,
           x.edi_code, x.rare_drug_yn, x.make_material_flag, x.change_history_raw, x.content_sha
      from jsonb_populate_record(null::public.mfds_permit_item, r) as x
    on conflict (item_seq) do update set
      item_name = excluded.item_name, item_eng_name = excluded.item_eng_name, entp_name = excluded.entp_name,
      entp_key = excluded.entp_key, entp_no = excluded.entp_no, entp_eng_name = excluded.entp_eng_name,
      cancel_name = excluded.cancel_name, cancel_date = excluded.cancel_date,
      item_permit_date = excluded.item_permit_date, change_date = excluded.change_date,
      etc_otc = excluded.etc_otc, permit_kind = excluded.permit_kind, induty_type = excluded.induty_type,
      main_ingr_raw = excluded.main_ingr_raw, main_codes = excluded.main_codes, ingr_raw = excluded.ingr_raw,
      ingr_codes = excluded.ingr_codes, material_raw = excluded.material_raw,
      storage_method = excluded.storage_method, valid_term = excluded.valid_term, pack_unit = excluded.pack_unit,
      cnsgn_manuf = excluded.cnsgn_manuf, reexam_target = excluded.reexam_target,
      reexam_date = excluded.reexam_date, atc_code = excluded.atc_code, edi_code = excluded.edi_code,
      rare_drug_yn = excluded.rare_drug_yn, make_material_flag = excluded.make_material_flag,
      change_history_raw = excluded.change_history_raw, content_sha = excluded.content_sha,
      last_seen = greatest(t.last_seen, current_date), fetched_at = now();
    select to_jsonb(t) into new_row from public.mfds_permit_item t where t.item_seq = r->>'item_seq';
    if old_row is null then
      n_new := n_new + 1;
      if p_record_new then
        insert into public.mfds_permit_item_change (item_seq, seen_on, kind, fields, before, after)
        values (r->>'item_seq', current_date, 'new', '{}', null, null);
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
        insert into public.mfds_permit_item_change (item_seq, seen_on, kind, fields, before, after)
        values (r->>'item_seq', current_date, 'changed', changed, b, a);
      end if;
    end if;
  end loop;
  return jsonb_build_object('new', n_new, 'changed', n_chg, 'same', n_same);
end;
$$;

-- 쓰기: 성분 코드 사전. 사람이 묶은 group_key(group_manual)는 덮지 않는다.
create or replace function public.mfds_ingredient_code_upsert(p_rows jsonb)
returns integer
language plpgsql
set search_path = public
as $$
declare
  n integer;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' then
    return 0;
  end if;
  with src as (
    select distinct on (x.m_code) x.m_code, x.name_raw
      from jsonb_to_recordset(p_rows) as x(m_code text, name_raw text)
     where x.m_code ~ '^M[0-9]{5,8}$' and coalesce(x.name_raw, '') <> ''
     order by x.m_code
  ), up as (
    insert into public.mfds_ingredient_code as t (m_code, name_raw, name_norm, group_key)
    select m_code, name_raw, public.mfds_ingr_norm(name_raw), public.mfds_ingr_norm(name_raw) from src
    on conflict (m_code) do update set
      name_raw = excluded.name_raw,
      name_norm = excluded.name_norm,
      group_key = case when t.group_manual then t.group_key else excluded.group_key end,
      last_seen = greatest(t.last_seen, current_date)
    returning 1
  )
  select count(*) into n from up;
  return n;
end;
$$;

revoke all on function public.mfds_permit_upsert(jsonb, boolean) from public, anon, authenticated;
revoke all on function public.mfds_ingredient_code_upsert(jsonb) from public, anon, authenticated;
grant execute on function public.mfds_permit_upsert(jsonb, boolean) to service_role;
grant execute on function public.mfds_ingredient_code_upsert(jsonb) to service_role;

-- ---------------------------------------------------------------------------
-- 읽기 1: 업체의 허가 품목 목록. 업체 키(정규화 이름) 또는 업체 허가번호로.
-- ---------------------------------------------------------------------------
create or replace function public.mfds_permit_items_for_firm(p_entp_key text, p_entp_no text default null)
returns table (item_seq text, item_name text, entp_name text, cancel_name text, cancel_date date,
               item_permit_date date, change_date date, etc_otc text, main_ingr_raw text, fetched_at timestamptz)
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  select i.item_seq, i.item_name, i.entp_name, i.cancel_name, i.cancel_date, i.item_permit_date, i.change_date,
         i.etc_otc, i.main_ingr_raw, i.fetched_at
    from public.mfds_permit_item i
   where (nullif(p_entp_key, '') is not null and i.entp_key = p_entp_key)
      or (nullif(p_entp_no, '') is not null and i.entp_no = p_entp_no)
   order by (i.cancel_name = '정상') desc, i.item_name
   limit 2000;
$$;

-- ---------------------------------------------------------------------------
-- 읽기 2: 품목 상세. 원문 칸 + 성분 사전 + 최근 바뀐 것 + 원문 PDF 주소 + 기준 시각.
-- ---------------------------------------------------------------------------
create or replace function public.mfds_permit_item_detail(p_item_seq text)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  select case when i.item_seq is null then null else
    (to_jsonb(i) - 'content_sha') || jsonb_build_object(
      'doc_links', jsonb_build_object(
        'ee', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/EE',
        'ud', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/UD',
        'nb', 'https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/' || i.item_seq || '/NB'),
      'detail_url', 'https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=' || i.item_seq,
      'ingredients', coalesce((
        select jsonb_agg(jsonb_build_object('m_code', c.m_code, 'name', c.name_raw, 'group_key', c.group_key,
                                            'kind', case when c.m_code = any(i.main_codes) then 'main' else 'excipient' end)
                         order by c.m_code)
          from public.mfds_ingredient_code c
         where c.m_code = any(i.main_codes || i.ingr_codes)), '[]'::jsonb),
      'changes', coalesce((
        select jsonb_agg(jsonb_build_object('seen_on', ch.seen_on, 'kind', ch.kind, 'fields', ch.fields,
                                            'before', ch.before, 'after', ch.after) order by ch.seen_on desc)
          from (select * from public.mfds_permit_item_change x
                 where x.item_seq = i.item_seq order by x.seen_on desc, x.id desc limit 20) ch), '[]'::jsonb),
      'synced', (select s.state from public.mfds_permit_sync_state s where s.job = 'delta'))
  end
  from (select 1) one
  left join public.mfds_permit_item i on i.item_seq = p_item_seq;
$$;

-- ---------------------------------------------------------------------------
-- 읽기 3: 역검색 — 이 성분(M코드 또는 이름)을 쓰는 품목. 같은 group_key 의 코드를 모두 잇는다.
--   p_kind: 'excipient'(첨가제) | 'main'(주성분) | 'any'
-- ---------------------------------------------------------------------------
create or replace function public.mfds_permit_items_by_ingredient(p_query text, p_kind text default 'excipient',
                                                                 p_limit integer default 200)
returns table (item_seq text, item_name text, entp_name text, cancel_name text, matched_codes text[])
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with seed as (
    select c.group_key from public.mfds_ingredient_code c
     where c.m_code = upper(trim(p_query)) or c.name_norm = public.mfds_ingr_norm(p_query)
  ), codes as (
    select array_agg(distinct c.m_code) as arr from public.mfds_ingredient_code c
     where c.group_key in (select group_key from seed)
  )
  select i.item_seq, i.item_name, i.entp_name, i.cancel_name,
         array(select unnest(case when p_kind = 'main' then i.main_codes
                                  when p_kind = 'any' then i.main_codes || i.ingr_codes
                                  else i.ingr_codes end)
               intersect select unnest(codes.arr)) as matched_codes
    from public.mfds_permit_item i, codes
   where codes.arr is not null
     and ((p_kind in ('excipient', 'any') and i.ingr_codes && codes.arr)
       or (p_kind in ('main', 'any') and i.main_codes && codes.arr))
   order by i.entp_name, i.item_name
   limit least(greatest(coalesce(p_limit, 200), 1), 1000);
$$;

revoke all on function public.mfds_permit_items_for_firm(text, text) from public, anon, authenticated;
revoke all on function public.mfds_permit_item_detail(text) from public, anon, authenticated;
revoke all on function public.mfds_permit_items_by_ingredient(text, text, integer) from public, anon, authenticated;
revoke all on function public.mfds_ingr_norm(text) from public, anon, authenticated;
grant execute on function public.mfds_permit_items_for_firm(text, text) to authenticated, service_role;
grant execute on function public.mfds_permit_item_detail(text) to authenticated, service_role;
grant execute on function public.mfds_permit_items_by_ingredient(text, text, integer) to authenticated, service_role;
grant execute on function public.mfds_ingr_norm(text) to authenticated, service_role;
