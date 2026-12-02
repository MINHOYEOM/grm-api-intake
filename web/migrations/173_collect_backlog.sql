-- ============================================================================
-- 173_collect_backlog.sql — 수집 상한 이월 대기열 (수집 완전성 N4-2)
--
-- 무엇: 수집기가 상한(페이지·건수·PDF·OCR 예산)에 걸려 **그 실행에서 다 못 받은 몫**의 기록.
--   원칙 "상한은 속도 조절이지 버림이 아니다" — 상한 밖 몫은 반드시 여기에 남고, 다 받아졌다는
--   증거가 생겨야 닫힌다(resolved_on). 닫히지 않은 행은 N3 자동 메움이 이어 받고 N6 일보에 보인다.
--   행 하나 = (source, item_key) 하나.
--     kind='doc'    item_key = 문서 번호(예: FDA 483 PDF 상한 밖 문서 fda483-<id>)
--     kind='window' item_key = 'window:<시작>..<끝>' — 상한 밖 문서 번호를 원천이 주지 않는 페이지
--                   수집기(data.go.kr·WL 목록 등)는 그 실행이 맡은 날짜 창 전체를 이월한다.
--
-- 제외 장부(130 intake_exclusion)와 합치지 않은 이유: 제외 장부는 규칙으로 **버린** 문서(판정 끝)이고,
--   이 표는 **아직 받아야 할** 몫(판정 전)이다. 한 표에 두면 "안 받아도 되는 것"과 "아직 못 받은 것"이
--   같은 행 모양이 되어 대조·일보가 둘을 섞어 읽는다.
--
-- 가산만: 새 표 1개 + 함수 2개. 기존 표·함수·RPC 반환 shape 은 건드리지 않는다.
-- 권한: public·anon·authenticated 를 명시 회수(10-28 교훈). RLS 켜고 정책 없음. service_role 만.
--   함수는 security invoker·search_path 고정, EXECUTE 는 service_role 만.
--
-- 적용: 대표 승인 뒤 SQL 에디터에서 173 한 파일. 적용 후에야 repo 변수 ENABLE_COLLECT_BACKLOG=true.
--   (켜기 전에는 수집기·칸 대조·자동 메움이 이 표를 읽지도 쓰지도 않는다.)
-- 적용 후 확인:
--   select grantee, privilege_type from information_schema.role_table_grants
--    where table_schema='public' and table_name='collect_backlog' order by 1,2;   → service_role(+postgres) 만
--   select routine_name, grantee from information_schema.routine_privileges
--    where routine_name like 'collect\_backlog\_%' order by 1,2;               → service_role(+postgres) 만
--   select relrowsecurity from pg_class where relname='collect_backlog';         → true
--
-- 되돌리기(이 표·함수만 · 기존 불변 · 대기열은 다음 수집이 다시 쌓는 관측 데이터):
--   drop function if exists public.collect_backlog_record(jsonb);
--   drop function if exists public.collect_backlog_resolve(jsonb);
--   drop table if exists public.collect_backlog;
-- ============================================================================

create table if not exists public.collect_backlog (
  source        text not null check (source ~ '^[a-z0-9_]{2,40}$'),
  item_key      text not null check (char_length(item_key) between 1 and 1000),
  kind          text not null check (kind in ('doc','window')),
  window_start  date,
  window_end    date,
  official_url  text check (official_url is null or char_length(official_url) <= 4000),
  cap_label     text check (cap_label is null or char_length(cap_label) <= 200),
  first_seen    date not null default current_date,
  last_seen     date not null default current_date,
  attempts      integer not null default 1 check (attempts >= 1),
  last_error    text check (last_error is null or char_length(last_error) <= 2000),
  resolved_on   date,
  resolved_by   text check (resolved_by is null or resolved_by ~ '^[a-z0-9_]{2,40}$'),
  primary key (source, item_key),
  constraint collect_backlog_seen_order check (last_seen >= first_seen),
  constraint collect_backlog_window check (
    kind = 'doc' or (window_start is not null and window_end is not null and window_end >= window_start))
);
create index if not exists collect_backlog_open_idx
  on public.collect_backlog (source, first_seen) where resolved_on is null;

alter table public.collect_backlog enable row level security;

revoke all on public.collect_backlog from public, anon, authenticated;
grant all on public.collect_backlog to service_role;

-- ── 기록: 없으면 넣고, 있으면 다시 본 것으로 갱신 ─────────────────────────────────────────
--   열린 행: last_seen 앞으로·attempts +1(다시 상한에 걸렸다).
--   닫힌 행이 다시 상한 밖에 나오면 다시 연다(first_seen 은 새로 — 새 이월이다).
create or replace function public.collect_backlog_record(p_rows jsonb)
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
    select distinct on (r.source, r.item_key)
           r.source, r.item_key, r.kind, r.window_start, r.window_end, r.official_url,
           r.cap_label, r.last_error, coalesce(r.seen_on, current_date) as seen_on
      from jsonb_to_recordset(p_rows) as r(
             source text, item_key text, kind text, window_start date, window_end date,
             official_url text, cap_label text, last_error text, seen_on date)
     order by r.source, r.item_key
  ), up as (
    insert into public.collect_backlog as t
      (source, item_key, kind, window_start, window_end, official_url, cap_label,
       last_error, first_seen, last_seen)
    select source, item_key, kind, window_start, window_end, official_url, cap_label,
           last_error, seen_on, seen_on
      from src
    on conflict (source, item_key) do update
      set official_url = coalesce(excluded.official_url, t.official_url),
          cap_label    = coalesce(excluded.cap_label, t.cap_label),
          last_error   = coalesce(excluded.last_error, t.last_error),
          first_seen   = case when t.resolved_on is null then t.first_seen else excluded.first_seen end,
          last_seen    = greatest(t.last_seen, excluded.last_seen),
          attempts     = case when t.resolved_on is null and excluded.last_seen > t.last_seen
                              then t.attempts + 1
                              when t.resolved_on is null then t.attempts
                              else 1 end,
          resolved_on  = null,
          resolved_by  = null
    returning 1
  )
  select count(*) into n from up;
  return n;
end;
$$;

-- ── 닫기: 다 받아졌다는 증거가 생긴 행(증거를 낸 장치 이름을 resolved_by 에) ──────────────────
create or replace function public.collect_backlog_resolve(p_keys jsonb)
returns integer
language plpgsql
set search_path = public
as $$
declare
  n integer;
begin
  if p_keys is null or jsonb_typeof(p_keys) <> 'array' then
    return 0;
  end if;
  with done as (
    update public.collect_backlog t
       set resolved_on = coalesce(k.resolved_on, current_date),
           resolved_by = k.resolved_by
      from jsonb_to_recordset(p_keys) as k(source text, item_key text, resolved_by text, resolved_on date)
     where t.source = k.source and t.item_key = k.item_key and t.resolved_on is null
    returning 1
  )
  select count(*) into n from done;
  return n;
end;
$$;

revoke all on function public.collect_backlog_record(jsonb) from public, anon, authenticated;
revoke all on function public.collect_backlog_resolve(jsonb) from public, anon, authenticated;
grant execute on function public.collect_backlog_record(jsonb) to service_role;
grant execute on function public.collect_backlog_resolve(jsonb) to service_role;
