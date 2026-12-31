-- ============================================================================
-- 222_mfds_permit_store.sql — 식약처 의약품 허가 자료(DrugPrdtPrmsnInfoService08 상세) 저장
--
-- 무엇: 회원이 회사를 등록하면 그 회사의 허가 품목 → 주성분·첨가제·허가사항을 보여 주기 위한 저장층.
--   mfds_permit_item          품목기준코드(ITEM_SEQ) 1개 = 1줄. 원문 칸 그대로 + 성분 코드 배열.
--   mfds_ingredient_code      M코드 1개 = 1줄(이름 원문·정규화 이름·묶음 키). 같은 물질의 여러 코드는 group_key 로 묶는다.
--   mfds_permit_item_change   바뀐 칸만 전·후 값으로 남긴다(무엇이 바뀌었는지가 곧 시그널).
--   mfds_permit_sync_state    전체·변경분 받기의 이어하기 지점과 마지막 결과(숫자만).
-- 저장하지 않는 것:
--   BIZRNO(사업자번호) — 수집 도구가 행을 만들 때 버린다(저장·기록 금지).
--   효능·용법·주의(EE/UD/NB/PN_DOC_DATA) — 100건에 약 2.7MB. 원문 PDF 주소는 품목코드로 만들어 함수가 돌려준다.
-- 자르지 않는다: 이름·원문 칸에 길이 제한을 두지 않는다(한 줄이 걸리면 묶음 전체가 실패한다). 줄이는 것은 화면에서만.
-- 날짜: first_seen·last_seen·seen_on 은 한국 날짜(mfds_kst_today). DB 시간대가 UTC 여도 오전 9시 전 작업이 전날로 적히지 않는다.
-- 크기(추정, 실행 52248135514 기준): 문서 칸을 빼면 품목당 원문 약 1.5KB → 42,664품목 약 65MB(TOAST 압축 전).
--   첨가제는 줄로 펼치지 않고 text[] + GIN 으로 둔다(펼치면 약 60만 줄).
-- 권한: 표는 RLS 를 켜고 정책을 두지 않는다 → service_role 만 읽고 쓴다. anon·authenticated 는 명시해서 revoke.
--   읽기는 함수 4개(authenticated 만 EXECUTE, 반환은 jsonb 한 값 — PostgREST 1000줄 자르기를 받지 않는다).
--   쓰기 함수는 service_role 만.
-- 적용 후 확인:
--   select grantee, routine_name, privilege_type from information_schema.routine_privileges
--    where routine_name like 'mfds_permit%' or routine_name like 'mfds_ingr%' or routine_name like 'mfds_entp%'
--       or routine_name = 'mfds_kst_today' order by 2, 1;
--   → 읽기 4개·정규화 2개는 authenticated(+service_role·postgres), 쓰기 3개는 service_role(+postgres). anon 이 보이면 안 된다.
-- 되돌리기: rollback/222_mfds_permit_store_down.sql
-- ============================================================================

create or replace function public.mfds_kst_today()
returns date
language sql
stable
set search_path = public
as $$
  select (now() at time zone 'Asia/Seoul')::date;
$$;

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

create or replace function public.mfds_entp_key(p text)
returns text
language sql
immutable
parallel safe
set search_path = public
as $$
  -- 업체 키: 법인 표기·공백을 뺀다. 수집 도구(mfds_permit_sync.entp_key)와 같은 규칙이어야 한다(시험으로 고정).
  select regexp_replace(coalesce(p, ''), '\(주\)|㈜|\(유\)|\(재\)|\(사\)|주식회사|유한회사|유한책임회사|\s+', '', 'g');
$$;

create table if not exists public.mfds_permit_item (
  item_seq            text primary key check (item_seq ~ '^[0-9]{6,12}$'),
  item_name           text not null,
  item_eng_name       text,
  entp_name           text not null,
  entp_key            text not null,   -- mfds_entp_key(entp_name)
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
  main_ingr_eng       text,            -- MAIN_INGR_ENG 영문 주성분 원문
  main_codes          text[] not null default '{}',
  main_uncoded        text[] not null default '{}',  -- 코드 없이 이름만 온 주성분(정규화 이름)
  ingr_raw            text,            -- INGR_NAME 원문(첨가제) "[M코드]이름|…"
  ingr_codes          text[] not null default '{}',
  ingr_uncoded        text[] not null default '{}',  -- 코드 없이 이름만 온 첨가제(정규화 이름) — 배열에서 빠지지 않게
  material_raw        text,            -- MATERIAL_NAME 원문(총량·성분명·분량·단위·규격 KP/USP/JP …)
  chart               text,            -- CHART 성상 원문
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
  first_seen          date not null default public.mfds_kst_today(),
  last_seen           date not null default public.mfds_kst_today(),
  fetched_at          timestamptz not null default now()
);

create index if not exists mfds_permit_item_entp_key_idx on public.mfds_permit_item (entp_key, entp_no);
create index if not exists mfds_permit_item_entp_no_idx on public.mfds_permit_item (entp_no);
create index if not exists mfds_permit_item_last_seen_idx on public.mfds_permit_item (last_seen);
create index if not exists mfds_permit_item_ingr_codes_gin on public.mfds_permit_item using gin (ingr_codes);
create index if not exists mfds_permit_item_main_codes_gin on public.mfds_permit_item using gin (main_codes);
create index if not exists mfds_permit_item_ingr_uncoded_gin on public.mfds_permit_item using gin (ingr_uncoded);

create table if not exists public.mfds_ingredient_code (
  m_code      text primary key check (m_code ~ '^M[0-9]{5,8}$'),
  name_raw    text not null,
  name_norm   text not null,
  group_key   text not null,           -- 기본 = name_norm. 사람이 묶은 값(또는 성분 규칙 모듈)이 있으면 그것을 지킨다
  group_manual boolean not null default false,
  first_seen  date not null default public.mfds_kst_today(),
  last_seen   date not null default public.mfds_kst_today()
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
  after     jsonb,
  -- 내용으로 정해지는 번호. new = 품목코드:new:지문12, changed = 품목코드:changed:원천 변경일:옛 지문12:새 지문12.
  -- 본 날을 넣지 않는다 — 이력을 다시 채워도(다른 날 받아도) 같은 변경은 같은 번호.
  change_key text not null unique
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
--   한 줄이 실패해도 나머지 줄은 저장한다 — 실패한 품목코드는 failed 로 돌려준다(최대 50개, 수는 n_failed).
-- 반환: {"new": n, "changed": n, "same": n, "n_failed": n, "failed": [item_seq…]}
-- ---------------------------------------------------------------------------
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

-- 쓰기: 성분 코드 사전. 사람이 묶은 group_key(group_manual)는 덮지 않는다.
create or replace function public.mfds_ingredient_code_upsert(p_rows jsonb, p_today date default null)
returns integer
language plpgsql
set search_path = public
as $$
declare
  n integer;
  d date := coalesce(p_today, public.mfds_kst_today());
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
    insert into public.mfds_ingredient_code as t (m_code, name_raw, name_norm, group_key, first_seen, last_seen)
    select m_code, name_raw, public.mfds_ingr_norm(name_raw), public.mfds_ingr_norm(name_raw), d, d from src
    on conflict (m_code) do update set
      name_raw = excluded.name_raw,
      name_norm = excluded.name_norm,
      group_key = case when t.group_manual then t.group_key else excluded.group_key end,
      last_seen = greatest(t.last_seen, d)
    returning 1
  )
  select count(*) into n from up;
  return n;
end;
$$;

-- 쓰기(대조용): 이 날 이후 본 품목 수. 전체 받기가 끝날 때 total 과 맞춰 본다(이어 받은 쪽까지 함께 센다).
create or replace function public.mfds_permit_seen_since(p_since date)
returns integer
language sql
stable
set search_path = public
as $$
  select count(*)::integer from public.mfds_permit_item where last_seen >= p_since;
$$;

revoke all on function public.mfds_permit_upsert(jsonb, boolean, date) from public, anon, authenticated;
revoke all on function public.mfds_ingredient_code_upsert(jsonb, date) from public, anon, authenticated;
revoke all on function public.mfds_permit_seen_since(date) from public, anon, authenticated;
grant execute on function public.mfds_permit_upsert(jsonb, boolean, date) to service_role;
grant execute on function public.mfds_ingredient_code_upsert(jsonb, date) to service_role;
grant execute on function public.mfds_permit_seen_since(date) to service_role;

-- ---------------------------------------------------------------------------
-- 읽기 1: 회사 찾기(회사 등록 화면). 법인 표기·띄어쓰기를 무시하고 이름 일부로, 영문명도.
--   한 회사(업체 키) = 한 줄, 그 안에 업체 허가번호별 품목 수(numbers). 허가번호가 빈 품목은 entp_no=null 로 따로.
--   숫자만 넣으면 업체 허가번호로 찾는다. 대표 제품 = 정상 품목 이름순 앞 3개.
--   반환: {"query", "items":[{entp_key, entp_name, entp_eng_name, active, total, sample_items:[…],
--          numbers:[{entp_no, entp_name, active, total}]}], "more"}
-- ---------------------------------------------------------------------------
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

-- ---------------------------------------------------------------------------
-- 읽기 2: 회사의 허가 품목. 업체 키·업체 허가번호 — 둘 다 주면 둘 다 맞아야 한다.
--   p_entp_no: null = 그 업체 키의 모든 번호 / '' = 허가번호가 빈 품목만 / 값 = 그 번호만.
--   업체 키가 비면 번호(값)로만 찾는다. 둘 다 비면 아무것도 돌려주지 않는다.
--   반환: {"total", "limit", "offset", "items":[…], "synced"} — limit 최대 500, total 로 쪽을 나눈다.
-- ---------------------------------------------------------------------------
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

-- ---------------------------------------------------------------------------
-- 읽기 3: 품목 상세. 원문 칸 + 성분 사전 + 최근 바뀐 것 + 원문 PDF 주소 + 기준 시각.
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
        select jsonb_agg(jsonb_build_object('id', ch.id, 'change_key', ch.change_key, 'seen_on', ch.seen_on, 'kind', ch.kind, 'fields', ch.fields,
                                            'before', ch.before, 'after', ch.after) order by ch.seen_on desc, ch.id desc)
          from (select * from public.mfds_permit_item_change x
                 where x.item_seq = i.item_seq order by x.seen_on desc, x.id desc limit 20) ch), '[]'::jsonb),
      'synced', (select s.state -> 'last_ok' from public.mfds_permit_sync_state s where s.job = 'delta'))
  end
  from (select 1) one
  left join public.mfds_permit_item i on i.item_seq = p_item_seq;
$$;

-- ---------------------------------------------------------------------------
-- 읽기 4: 역검색 — 이 성분(M코드 또는 이름)을 쓰는 품목. 같은 group_key 의 코드를 모두 잇고,
--   코드 없이 이름만 온 성분(*_uncoded)도 정규화 이름으로 찾는다.
--   p_kind: 'excipient'(첨가제) | 'main'(주성분) | 'any'
--   반환: {"total", "limit", "offset", "codes":[…], "items":[{item_seq, item_name, entp_name, entp_no, cancel_name, matched_codes, matched_uncoded}]}
-- ---------------------------------------------------------------------------
create or replace function public.mfds_permit_items_by_ingredient(p_query text, p_kind text default 'excipient',
                                                                 p_limit integer default 200, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with seed as (
    select c.group_key from public.mfds_ingredient_code c
     where c.m_code = upper(trim(p_query)) or c.name_norm = public.mfds_ingr_norm(p_query)
  ), grp as (
    select coalesce(array_agg(distinct c.m_code), '{}') as codes,
           coalesce(array_agg(distinct c.name_norm), '{}') || array[public.mfds_ingr_norm(p_query)] as names
      from public.mfds_ingredient_code c
     where c.group_key in (select group_key from seed)
  ), f as (
    select i.item_seq, i.item_name, i.entp_name, i.entp_no, i.cancel_name,
           array(select unnest(case when p_kind = 'main' then i.main_codes
                                    when p_kind = 'any' then i.main_codes || i.ingr_codes
                                    else i.ingr_codes end)
                 intersect select unnest(grp.codes)) as matched_codes,
           array(select unnest(case when p_kind = 'main' then i.main_uncoded
                                    when p_kind = 'any' then i.main_uncoded || i.ingr_uncoded
                                    else i.ingr_uncoded end)
                 intersect select unnest(grp.names)) as matched_uncoded
      from public.mfds_permit_item i, grp
     where char_length(public.mfds_ingr_norm(p_query)) >= 2
       and ((p_kind in ('excipient', 'any') and (i.ingr_codes && grp.codes or i.ingr_uncoded && grp.names))
         or (p_kind in ('main', 'any') and (i.main_codes && grp.codes or i.main_uncoded && grp.names)))
  ), lim as (
    select least(greatest(coalesce(p_limit, 200), 1), 500) as l, greatest(coalesce(p_offset, 0), 0) as o
  )
  select jsonb_build_object(
    'total', (select count(*) from f),
    'limit', lim.l, 'offset', lim.o,
    'codes', (select to_jsonb(codes) from grp),
    'items', coalesce((select jsonb_agg(to_jsonb(x) - 'ord' order by x.ord)
                         from (select f.*, row_number() over (order by f.entp_name, f.item_name, f.item_seq) as ord
                                 from f order by ord limit lim.l offset lim.o) x), '[]'::jsonb))
  from lim;
$$;

revoke all on function public.mfds_permit_firm_search(text, integer) from public, anon, authenticated;
revoke all on function public.mfds_permit_items_for_firm(text, text, integer, integer) from public, anon, authenticated;
revoke all on function public.mfds_permit_item_detail(text) from public, anon, authenticated;
revoke all on function public.mfds_permit_items_by_ingredient(text, text, integer, integer) from public, anon, authenticated;
revoke all on function public.mfds_ingr_norm(text) from public, anon, authenticated;
revoke all on function public.mfds_entp_key(text) from public, anon, authenticated;
revoke all on function public.mfds_kst_today() from public, anon, authenticated;
grant execute on function public.mfds_permit_firm_search(text, integer) to authenticated, service_role;
grant execute on function public.mfds_permit_items_for_firm(text, text, integer, integer) to authenticated, service_role;
grant execute on function public.mfds_permit_item_detail(text) to authenticated, service_role;
grant execute on function public.mfds_permit_items_by_ingredient(text, text, integer, integer) to authenticated, service_role;
grant execute on function public.mfds_ingr_norm(text) to authenticated, service_role;
grant execute on function public.mfds_entp_key(text) to authenticated, service_role;
grant execute on function public.mfds_kst_today() to authenticated, service_role;
