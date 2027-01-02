-- 253 의약외품 허가 품목과 원료의약품 등록(DMF) 저장층 + 원료의약품 등록번호 정리 함수 (2026-12-31, 초안·미적용, 대표 승인 뒤)
--
-- 원천: 공공데이터포털 15095679 '의약외품 제품 허가 정보'(QdrgPrdtPrmsnInfoService03) · 15057075 '원료의약품등록(DMF) 현황'(MdcDmfInfoService02).
--   받기 도구는 키가 통한 뒤 칸 이름을 survey 로 정하고 만든다. 이 migration 은 칸 이름과 상관없는 저장·읽기만 둔다.
-- 앞선 것: 222(허가 자료·mfds_entp_key·mfds_permit_sync_state)와 248(원료의약품 처분 판정).
--   ①~④ 는 새 표와 새 함수만이다. 회사 찾기(member_firm_search)는 건드리지 않는다.
--   ⑤ 만 회원 목록 함수(member_signal_list_for)의 한 자리를 바꾼다 — 248 뒤에 올리고, 재적용 순서표(checks/member_signal_order.sql)에 있다.
-- ① 표 mfds_quasi_item — 의약외품. 의약품 표(mfds_permit_item)에 섞지 않는다.
--   재평가·약전·성분 가족·다른 회사 사례(236~243)는 모두 의약품 표만 읽으므로 의약외품이 그쪽 시그널에 잡히지 않는다.
--   칸 이름은 의약품 표와 같게 둔다(화면 코드가 그대로 읽는다). 의약품 전제 칸(주성분 코드·제형·약전)은 두지 않는다.
-- ② 표 mfds_dmf — 원료의약품 등록. 제품에는 잇지 않는다(허가 자료에 원료 제조소가 없다). 신청인의 업체 키로 회사에만 잇는다.
-- ③ 읽기: mfds_quasi_items_for_firm(의약품 목록과 같은 모양 + kind 'quasi')·mfds_quasi_item_detail·mfds_dmf_for_firm(신청인이 같은 회사인 것만).
-- ④ 넣기·판 닫기는 252 와 같은 짜임(service_role 만). 지문이 같고 판에 있는 줄은 다시 쓰지 않는다.
--   판 닫기가 받은 키 목록을 받아 그 밖의 줄에만 gone_on 을 적는다. 앞 판 90% 아래거나 판에 있는 줄 수가 받은 수와 다르면 닫지 않는다. 판 상태는 mfds_permit_sync_state 의 'quasi'·'dmf'.
--   한 번에 같은 품목코드·등록번호가 내용이 다르게 두 줄 이상 오면 하나를 고르지 않고 모두 빼서 failed·duplicates 로 알린다(내용까지 같으면 하나로).
--   한 번호에 제조소가 여럿인 자료인지는 아직 모른다 — survey 가 번호 중복 수와 중복 줄에서 달라지는 칸을 잰 뒤에 기본키(번호 하나)를 확정한다.
-- ⑤ 원료의약품 등록번호 정리 mfds_api_reg_nos(글) — 처분문과 DMF 가 같은 규칙으로 번호를 읽는다(SQL 하나, 받기 도구가 따라 쓰지 않는다).
--   본체 'YYYYMMDD-숫자-영문 한두 글자-숫자'와 가지번호('-08' 꼴 두 자리)만 뽑는다. 앞뒤의 '제'·'호'·괄호·'(A)' 는 번호가 아니다. 원문은 자르지 않는다.
--   가지번호가 세 자리이거나 뒤에 '-숫자'가 더 남으면 번호로 보지 않는다(본체만 떼어 다른 등록에 잇지 않게).
--   12-31 운영 처분 246건: 이 꼴 24개(가지번호 13). 뒤에 '-숫자'가 남는 것을 빼도 제목·원문 속 번호 수(55)와 원료 판정(5)이 그대로다. 영문 두 글자(…-01-HP-12-10)는 248 의 판정 '[0-9]{8}-[0-9]{2,3}-[A-Z]-[0-9]' 가 놓쳤다.
--   248 의 원료 처분 판정을 이 함수로 바꾼다. 같은 246건을 견주면 제목 기준 판정이 달라지는 것은 0건(원료 판정 5건 그대로, HP 번호는 본문에만 있다).
--   DMF 의 번호 칸 꼴은 survey 뒤에 본다. 그때 dmf 표의 번호도 이 함수로 견준다(가지번호까지 같을 때만 잇는다).
-- 사업자번호 칸은 표에 없다. 받기 도구도 읽지 않는다.
-- 되돌리기: rollback/253_mfds_quasi_dmf_down.sql

begin;

-- ① 의약외품 ─────────────────────────────────────────────
create table if not exists public.mfds_quasi_item (
  item_seq          text primary key check (item_seq ~ '^\d{6,12}$'),
  item_name         text not null,
  item_eng_name     text,
  entp_name         text not null,
  entp_key          text not null,   -- mfds_entp_key(entp_name) — 의약품 표와 같은 규칙
  entp_no           text,
  cancel_name       text,            -- 정상 / 취하 / … 원문 그대로
  cancel_date       date,
  item_permit_date  date,
  class_no          text,            -- 품목 분류 번호(원문)
  class_name        text,
  content_sha       text not null check (content_sha ~ '^[0-9a-f]{64}$'),
  first_seen_on     date not null,
  last_seen_on      date not null,   -- 마지막으로 쓴 날(새로 들어오거나 바뀌거나 돌아온 날). 같은 줄은 매일 다시 쓰지 않는다
  gone_on           date,            -- 끝까지 받은 판에 없었던 날. 판에 있으면 빈다
  updated_at        timestamptz not null default now()
);
create index if not exists mfds_quasi_item_entp_key_idx on public.mfds_quasi_item (entp_key, entp_no);
create index if not exists mfds_quasi_item_entp_no_idx on public.mfds_quasi_item (entp_no);
alter table public.mfds_quasi_item enable row level security;
revoke all on public.mfds_quasi_item from public, anon, authenticated;
grant all on public.mfds_quasi_item to service_role;

-- ② DMF ────────────────────────────────────────────────
create table if not exists public.mfds_dmf (
  dmf_no         text primary key check (btrim(dmf_no) <> ''),
  applicant_raw  text not null,      -- 신청인 원문
  entp_key       text not null,      -- mfds_entp_key(신청인)
  ingr_name      text,
  maker_name     text,               -- 제조소 이름 원문
  maker_country  text,               -- 제조국 원문
  reg_date       date,
  reg_date_raw   text,
  content_sha    text not null check (content_sha ~ '^[0-9a-f]{64}$'),
  first_seen_on  date not null,
  last_seen_on   date not null,   -- 마지막으로 쓴 날
  gone_on        date,            -- 끝까지 받은 판에 없었던 날
  updated_at     timestamptz not null default now()
);
create index if not exists mfds_dmf_entp_key_idx on public.mfds_dmf (entp_key);
alter table public.mfds_dmf enable row level security;
revoke all on public.mfds_dmf from public, anon, authenticated;
grant all on public.mfds_dmf to service_role;

-- ④ 넣기 — 한 쪽씩. 업체 키는 여기서 원문 이름으로 만든다(받기 도구와 규칙이 갈라지지 않게).
create or replace function public.mfds_quasi_item_upsert(p_rows jsonb, p_today date)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  bad jsonb; dup jsonb; n_new integer; n_changed integer; n_same integer; n_back integer;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or p_today is null then
    raise exception 'mfds_quasi_item_upsert: 줄 배열과 날짜가 필요하다';
  end if;
  create temp table if not exists _q (item_seq text, item_name text, item_eng_name text, entp_name text, entp_key text, entp_no text, cancel_name text, cancel_date date, item_permit_date date, class_no text, class_name text, content_sha text, first_seen_on date, last_seen_on date) on commit drop;   -- like 는 not null 을 함께 가져와 이상한 줄을 걸러 내기 전에 멈춘다
  truncate _q;
  insert into _q (item_seq, item_name, item_eng_name, entp_name, entp_key, entp_no, cancel_name, cancel_date, item_permit_date,
                  class_no, class_name, content_sha, first_seen_on, last_seen_on)
  select x.item_seq, nullif(btrim(x.item_name), ''), nullif(btrim(x.item_eng_name), ''), nullif(btrim(x.entp_name), ''),
         public.mfds_entp_key(x.entp_name), nullif(btrim(x.entp_no), ''), nullif(btrim(x.cancel_name), ''), x.cancel_date, x.item_permit_date,
         nullif(btrim(x.class_no), ''), nullif(btrim(x.class_name), ''), x.content_sha, p_today, p_today
    from jsonb_to_recordset(p_rows) x(item_seq text, item_name text, item_eng_name text, entp_name text, entp_no text, cancel_name text,
                                      cancel_date date, item_permit_date date, class_no text, class_name text, content_sha text);
  select coalesce(jsonb_agg(k order by k), '[]'::jsonb) into bad from (select distinct coalesce(item_seq, '') as k
    from _q where item_seq is null or item_seq !~ '^\d{6,12}$' or item_name is null or entp_name is null or coalesce(entp_key, '') = ''
               or content_sha is null or content_sha !~ '^[0-9a-f]{64}$') z;
  delete from _q where item_seq is null or item_seq !~ '^\d{6,12}$' or item_name is null or entp_name is null or coalesce(entp_key, '') = ''
               or content_sha is null or content_sha !~ '^[0-9a-f]{64}$';
  -- 같은 품목코드에 내용이 다른 줄이 둘 이상이면 하나를 고르지 않는다 — 모두 빼고 failed·duplicates 로 알린다(판은 저장 수가 모자라 닫히지 않는다).
  -- 내용까지 같은 줄은 하나로 둔다. 한 코드에 줄이 여럿인 자료인지는 survey 로 잰다(그 전에는 코드 하나를 키로 확정하지 않는다).
  select coalesce(jsonb_agg(item_seq order by item_seq), '[]'::jsonb) into dup
    from (select item_seq from _q group by item_seq having count(distinct content_sha) > 1) z;
  delete from _q where item_seq in (select jsonb_array_elements_text(dup));
  delete from _q a using _q b where a.item_seq = b.item_seq and a.ctid > b.ctid;
  select count(*) filter (where q.item_seq is null), count(*) filter (where q.item_seq is not null and q.content_sha <> x.content_sha),
         count(*) filter (where q.content_sha = x.content_sha), count(*) filter (where q.content_sha = x.content_sha and q.gone_on is not null)
    into n_new, n_changed, n_same, n_back
    from _q x left join public.mfds_quasi_item q using (item_seq);
  -- 같은 줄(지문이 같고 판에 있음)은 건드리지 않는다. on conflict … do update where 는 거짓이어도 줄마다 잠금을 WAL 에 남겨(252) 고치기와 넣기를 나눈다
  update public.mfds_quasi_item q set
    item_name = x.item_name, item_eng_name = x.item_eng_name, entp_name = x.entp_name, entp_key = x.entp_key,
    entp_no = x.entp_no, cancel_name = x.cancel_name, cancel_date = x.cancel_date,
    item_permit_date = x.item_permit_date, class_no = x.class_no, class_name = x.class_name,
    last_seen_on = greatest(q.last_seen_on, p_today), content_sha = x.content_sha, gone_on = null,
    updated_at = case when q.content_sha = x.content_sha then q.updated_at else now() end
    from _q x
   where q.item_seq = x.item_seq and (q.content_sha <> x.content_sha or q.gone_on is not null);
  insert into public.mfds_quasi_item (item_seq, item_name, item_eng_name, entp_name, entp_key, entp_no, cancel_name, cancel_date,
                                      item_permit_date, class_no, class_name, content_sha, first_seen_on, last_seen_on)
  select item_seq, item_name, item_eng_name, entp_name, entp_key, entp_no, cancel_name, cancel_date,
         item_permit_date, class_no, class_name, content_sha, first_seen_on, last_seen_on
    from _q x where not exists (select 1 from public.mfds_quasi_item q where q.item_seq = x.item_seq)
  on conflict (item_seq) do nothing;
  return jsonb_build_object('new', n_new, 'changed', n_changed, 'same', n_same, 'back', n_back, 'n_failed', jsonb_array_length(bad) + jsonb_array_length(dup), 'failed', bad || dup, 'duplicates', dup);
end;
$$;

create or replace function public.mfds_dmf_upsert(p_rows jsonb, p_today date)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  bad jsonb; dup jsonb; n_new integer; n_changed integer; n_same integer; n_back integer;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or p_today is null then
    raise exception 'mfds_dmf_upsert: 줄 배열과 날짜가 필요하다';
  end if;
  create temp table if not exists _d (dmf_no text, applicant_raw text, entp_key text, ingr_name text, maker_name text, maker_country text, reg_date date, reg_date_raw text, content_sha text, first_seen_on date, last_seen_on date) on commit drop;
  truncate _d;
  insert into _d (dmf_no, applicant_raw, entp_key, ingr_name, maker_name, maker_country, reg_date, reg_date_raw, content_sha, first_seen_on, last_seen_on)
  select btrim(x.dmf_no), nullif(btrim(x.applicant_raw), ''), public.mfds_entp_key(x.applicant_raw),
         nullif(btrim(x.ingr_name), ''), nullif(btrim(x.maker_name), ''), nullif(btrim(x.maker_country), ''),
         x.reg_date, nullif(btrim(x.reg_date_raw), ''), x.content_sha, p_today, p_today
    from jsonb_to_recordset(p_rows) x(dmf_no text, applicant_raw text, ingr_name text, maker_name text, maker_country text,
                                      reg_date date, reg_date_raw text, content_sha text);
  select coalesce(jsonb_agg(k order by k), '[]'::jsonb) into bad from (select distinct coalesce(dmf_no, '') as k
    from _d where coalesce(dmf_no, '') = '' or applicant_raw is null or coalesce(entp_key, '') = ''
               or content_sha is null or content_sha !~ '^[0-9a-f]{64}$') z;
  delete from _d where coalesce(dmf_no, '') = '' or applicant_raw is null or coalesce(entp_key, '') = ''
               or content_sha is null or content_sha !~ '^[0-9a-f]{64}$';
  -- 같은 등록번호에 내용이 다른 줄(제조소가 여럿일 수 있다)은 고르지 않고 모두 빼서 알린다. 번호 하나를 키로 둘지는 survey 뒤에 정한다.
  select coalesce(jsonb_agg(dmf_no order by dmf_no), '[]'::jsonb) into dup
    from (select dmf_no from _d group by dmf_no having count(distinct content_sha) > 1) z;
  delete from _d where dmf_no in (select jsonb_array_elements_text(dup));
  delete from _d a using _d b where a.dmf_no = b.dmf_no and a.ctid > b.ctid;
  select count(*) filter (where d.dmf_no is null), count(*) filter (where d.dmf_no is not null and d.content_sha <> x.content_sha),
         count(*) filter (where d.content_sha = x.content_sha), count(*) filter (where d.content_sha = x.content_sha and d.gone_on is not null)
    into n_new, n_changed, n_same, n_back
    from _d x left join public.mfds_dmf d using (dmf_no);
  update public.mfds_dmf d set
    applicant_raw = x.applicant_raw, entp_key = x.entp_key, ingr_name = x.ingr_name,
    maker_name = x.maker_name, maker_country = x.maker_country, reg_date = x.reg_date, reg_date_raw = x.reg_date_raw,
    last_seen_on = greatest(d.last_seen_on, p_today), content_sha = x.content_sha, gone_on = null,
    updated_at = case when d.content_sha = x.content_sha then d.updated_at else now() end
    from _d x
   where d.dmf_no = x.dmf_no and (d.content_sha <> x.content_sha or d.gone_on is not null);
  insert into public.mfds_dmf (dmf_no, applicant_raw, entp_key, ingr_name, maker_name, maker_country, reg_date, reg_date_raw,
                               content_sha, first_seen_on, last_seen_on)
  select dmf_no, applicant_raw, entp_key, ingr_name, maker_name, maker_country, reg_date, reg_date_raw,
         content_sha, first_seen_on, last_seen_on
    from _d x where not exists (select 1 from public.mfds_dmf d where d.dmf_no = x.dmf_no)
  on conflict (dmf_no) do nothing;
  return jsonb_build_object('new', n_new, 'changed', n_changed, 'same', n_same, 'back', n_back, 'n_failed', jsonb_array_length(bad) + jsonb_array_length(dup), 'failed', bad || dup, 'duplicates', dup);
end;
$$;

-- 판 닫기 — 두 표가 같이 쓴다. 받은 키(p_keys) 밖의 줄에만 gone_on 을 적는다(252 와 같음).
-- 키 수가 받은 수와 다르거나, 앞 판의 90% 아래거나, 판에 있는 줄 수가 받은 수와 다르면 멈추고 아무것도 바꾸지 않는다.
drop function if exists public.mfds_quasi_dmf_finish(text, date, integer, integer);   -- 초안의 앞 모양(키 목록 없이)
create or replace function public.mfds_quasi_dmf_finish(p_job text, p_today date, p_total integer, p_distinct integer, p_keys text[])
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  prev integer; alive integer; n_gone integer; gone integer; st jsonb;
begin
  if p_job not in ('quasi', 'dmf') then
    raise exception 'mfds_quasi_dmf_finish: 알 수 없는 판 %', p_job;
  end if;
  if p_today is null or coalesce(p_total, 0) <= 0 or coalesce(p_distinct, 0) <= 0 or p_distinct > p_total then
    raise exception 'mfds_quasi_dmf_finish: 받은 수가 이상하다 (%/%)', p_distinct, p_total;
  end if;
  if (select count(distinct k) from unnest(p_keys) k where k is not null) <> p_distinct then
    raise exception 'mfds_quasi_dmf_finish: 키 %개, 받은 줄 %', coalesce(cardinality(p_keys), 0), p_distinct;
  end if;
  select (s.state ->> 'distinct')::integer into prev from public.mfds_permit_sync_state s where s.job = p_job;
  if prev is not null and p_distinct < prev * 0.9 then
    raise exception 'mfds_quasi_dmf_finish: 앞 판(%)보다 너무 적다 %', prev, p_distinct;
  end if;
  create temp table if not exists _seen (k text primary key) on commit drop;
  truncate _seen;
  insert into _seen select distinct k from unnest(p_keys) k where k is not null;
  if p_job = 'quasi' then
    update public.mfds_quasi_item q set gone_on = p_today where q.gone_on is null and not exists (select 1 from _seen s where s.k = q.item_seq);
    get diagnostics n_gone = row_count;
    select count(*) filter (where q.gone_on is null), count(*) filter (where q.gone_on is not null) into alive, gone from public.mfds_quasi_item q;
  else
    update public.mfds_dmf d set gone_on = p_today where d.gone_on is null and not exists (select 1 from _seen s where s.k = d.dmf_no);
    get diagnostics n_gone = row_count;
    select count(*) filter (where d.gone_on is null), count(*) filter (where d.gone_on is not null) into alive, gone from public.mfds_dmf d;
  end if;
  if alive <> p_distinct then
    raise exception 'mfds_quasi_dmf_finish: 저장된 줄 %, 받은 줄 %', alive, p_distinct;   -- 위의 gone_on 도 함께 되돌린다
  end if;
  st := jsonb_build_object('last_ok', now(), 'full_on', p_today, 'total', p_total, 'distinct', p_distinct, 'gone_now', n_gone, 'gone', gone);
  insert into public.mfds_permit_sync_state as s (job, state, updated_at) values (p_job, st, now())
  on conflict (job) do update set state = excluded.state, updated_at = excluded.updated_at;
  return st;
end;
$$;

-- ③ 읽기 ─────────────────────────────────────────────────
-- 한 회사의 의약외품. 모양은 mfds_permit_items_for_firm(230)과 같고 줄마다 kind 'quasi' 가 붙는다.
-- 끝까지 받은 판이 하나도 없으면 빈 목록(total 0) — 화면은 지금과 같다.
create or replace function public.mfds_quasi_items_for_firm(p_entp_key text, p_entp_no text default null,
                                                           p_limit integer default 200, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with st as (
    select (s.state ->> 'full_on')::date as full_on, s.state -> 'last_ok' as last_ok from public.mfds_permit_sync_state s where s.job = 'quasi'
  ), f as (
    select q.* from public.mfds_quasi_item q, st
     where nullif(p_entp_key, '') is not null and q.entp_key = p_entp_key and q.gone_on is null and st.full_on is not null
       and (p_entp_no is null or (p_entp_no = '' and q.entp_no is null) or q.entp_no = p_entp_no)
    union all
    select q.* from public.mfds_quasi_item q, st
     where nullif(p_entp_key, '') is null and nullif(p_entp_no, '') is not null and q.entp_no = p_entp_no and q.gone_on is null and st.full_on is not null
  ), lim as (
    select least(greatest(coalesce(p_limit, 200), 1), 500) as l, greatest(coalesce(p_offset, 0), 0) as o
  )
  select jsonb_build_object(
    'total', (select count(*) from f),
    'active', (select count(*) from f where btrim(f.cancel_name) = '정상'),   -- 화면 머리의 정상 수. 다 받지 못했을 때도 전체를 센다
    'limit', lim.l, 'offset', lim.o,
    'items', coalesce((
      select jsonb_agg(jsonb_build_object(
               'kind', 'quasi', 'item_seq', x.item_seq, 'item_name', x.item_name, 'entp_name', x.entp_name, 'entp_no', x.entp_no,
               'cancel_name', x.cancel_name, 'cancel_date', x.cancel_date, 'item_permit_date', x.item_permit_date,
               'item_eng_name', x.item_eng_name, 'class_no', x.class_no, 'class_name', x.class_name)
             order by x.ord)
        from (select f.*, row_number() over (order by (f.cancel_name = '정상') desc nulls last, f.item_name, f.item_seq) as ord
                from f order by ord limit lim.l offset lim.o) x), '[]'::jsonb),
    'synced', (select st.last_ok from st))
  from lim;
$$;

create or replace function public.mfds_quasi_item_detail(p_item_seq text)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  select jsonb_build_object('kind', 'quasi', 'item_seq', q.item_seq, 'item_name', q.item_name, 'item_eng_name', q.item_eng_name,
           'entp_name', q.entp_name, 'entp_key', q.entp_key, 'entp_no', q.entp_no, 'cancel_name', q.cancel_name, 'cancel_date', q.cancel_date,
           'item_permit_date', q.item_permit_date, 'class_no', q.class_no, 'class_name', q.class_name,
           'seen_on', case when q.gone_on is null then (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'quasi') end)
    from public.mfds_quasi_item q where q.item_seq = p_item_seq
$$;

-- 신청인이 이 회사(업체 키가 정확히 같음)인 DMF 만. 부분 일치·대리인 표기로는 잇지 않는다. 등록일 최근 순.
drop function if exists public.mfds_dmf_for_firm(text, integer);   -- 초안의 앞 모양(나눠 받기 전)
create or replace function public.mfds_dmf_for_firm(p_entp_key text, p_limit integer default 200, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with st as (
    select (s.state ->> 'full_on')::date as full_on, s.state -> 'last_ok' as last_ok from public.mfds_permit_sync_state s where s.job = 'dmf'
  ), f as (
    select d.* from public.mfds_dmf d, st where nullif(p_entp_key, '') is not null and d.entp_key = p_entp_key and d.gone_on is null and st.full_on is not null
  )
  select jsonb_build_object(
    'total', (select count(*) from f),
    'items', coalesce((select jsonb_agg(jsonb_build_object('dmf_no', x.dmf_no, 'ingr_name', x.ingr_name, 'maker_name', x.maker_name,
                                                           'maker_country', x.maker_country, 'reg_date', x.reg_date, 'reg_date_raw', x.reg_date_raw)
                                        order by x.reg_date desc nulls last, x.dmf_no)
                         from (select * from f order by reg_date desc nulls last, dmf_no limit least(greatest(coalesce(p_limit, 200), 1), 500)
                                 offset greatest(coalesce(p_offset, 0), 0)) x), '[]'::jsonb),
    'synced', (select st.last_ok from st));
$$;

revoke all on function public.mfds_quasi_item_upsert(jsonb, date) from public, anon, authenticated;
revoke all on function public.mfds_dmf_upsert(jsonb, date) from public, anon, authenticated;
revoke all on function public.mfds_quasi_dmf_finish(text, date, integer, integer, text[]) from public, anon, authenticated;
grant execute on function public.mfds_quasi_item_upsert(jsonb, date) to service_role;
grant execute on function public.mfds_dmf_upsert(jsonb, date) to service_role;
grant execute on function public.mfds_quasi_dmf_finish(text, date, integer, integer, text[]) to service_role;
-- 화면 읽기는 의약품 목록(230)과 같이 로그인한 회원과 service_role 만
revoke all on function public.mfds_quasi_items_for_firm(text, text, integer, integer) from public, anon, authenticated;
revoke all on function public.mfds_quasi_item_detail(text) from public, anon, authenticated;
revoke all on function public.mfds_dmf_for_firm(text, integer, integer) from public, anon, authenticated;
grant execute on function public.mfds_quasi_items_for_firm(text, text, integer, integer) to authenticated, service_role;
grant execute on function public.mfds_quasi_item_detail(text) to authenticated, service_role;
grant execute on function public.mfds_dmf_for_firm(text, integer, integer) to authenticated, service_role;

-- ⑤ 원료의약품 등록번호 ─────────────────────────────────
create or replace function public.mfds_api_reg_nos(p_text text)
returns text[]
language sql
immutable
parallel safe
as $$
  select coalesce(array_agg(distinct m[1] order by m[1]), '{}')
    from regexp_matches(coalesce(p_text, ''), '(?<![0-9])([0-9]{8}-[0-9]{1,3}-[A-Z]{1,2}-[0-9]{1,5}(?:-[0-9]{2})?)(?![0-9])(?!-[0-9])', 'g') m;
$$;
revoke all on function public.mfds_api_reg_nos(text) from public, anon, authenticated;
grant execute on function public.mfds_api_reg_nos(text) to service_role;

-- 248 의 원료 처분 판정을 이 함수로. 목록 함수가 없는 빈 DB 에서는 건너뛴다(순서표가 '빠짐'으로 알린다)
do $patch$
declare
  old text := $t$and r.title ~ '원료의약품|[0-9]{8}-[0-9]{2,3}-[A-Z]-[0-9]') as api,$t$;
  new text := $t$and (r.title ~ '원료의약품' or cardinality(public.mfds_api_reg_nos(r.title)) > 0)) as api,$t$;
  d text;
begin
  if to_regprocedure('public.member_signal_list_for(uuid, text)') is null then
    raise notice '253: 회원 목록 함수가 없어 원료 처분 판정은 고치지 않는다';
    return;
  end if;
  d := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  if position('mfds_api_reg_nos(r.title)' in d) > 0 then
    return;   -- 한 번 더 실행
  end if;
  if (length(d) - length(replace(d, old, ''))) <> length(old) then
    raise exception '253: 248 의 원료 처분 판정 자리를 하나로 찾지 못했다(248 을 먼저 올린다)';
  end if;
  execute replace(d, old, new);
end;
$patch$;

commit;
