-- 194: 영문 뉴스레터 구독자도 일별 스냅샷에 — 국문·영문·합계를 따로 읽는다 (2026-12-22).
--
-- 계기: 수집기(collect_newsletter_subscribers.py)가 국문 리스트만 newsletter_subscribers_daily 에 남겨
-- 성장 일보·관리 화면에 영문 구독자가 보이지 않았다. 이제 수집기가 영문 리스트도 **자기 행**으로 남긴다
-- (list_id = 영문 리스트 id, lang = 'en'). 국문 행은 종전 그대로(lang 을 쓰지 않는다 = NULL = 국문).
--
-- ★왜 판독 함수도 고치나: 077 growth_daily_report·089 growth_weekly_report·128 측정(private.ops_m_subs_daily_delta)·176 격리 요약은
--   리스트를 가리지 않고 "가장 최근 snap_date 행 하나"를 읽는다. 같은 날 영문 행이 생기면 어느 행을 읽을지
--   정해지지 않는다. 그래서 이 파일이 그 함수들의 본문에서 표 이름을 국문 전용 뷰
--   (newsletter_subscribers_daily_ko)로만 바꾼다 — 반환 모양·키·의미는 그대로(국문 수).
--   운영 현재 정의(pg_get_functiondef)를 읽어 바꾸므로 135·139·176 이 입힌 변경을 잃지 않는다. 멱등.
-- ★적용 순서 안전: lang 열은 이 파일이 만든다. 이 파일 적용 전에는 수집기의 영문 행 적재가 "열 없음"으로
--   거부되고(경고만), 국문 행만 쌓인다 → 옛 함수가 영문 행을 국문 수로 읽는 창이 없다.
-- ★가산만: 기존 열·행·키는 바꾸지 않는다. growth_daily_v2 에는 'newsletter_by_lang' 키 하나만 더한다.
-- ★적용: 사람이 SQL 에디터로(web/migrations 채널 — 머지만으로는 적용되지 않는다).

alter table public.newsletter_subscribers_daily
  add column if not exists lang text check (lang in ('ko', 'en'));

comment on column public.newsletter_subscribers_daily.lang is
  '리스트 언어. ''en'' = 영문 리스트 행. NULL(또는 ''ko'') = 국문 리스트 행(194 이전 행과 수집기의 국문 행은 NULL 로 둔다).';

-- 국문 전용 뷰 — 국문 수를 읽던 함수가 읽는 곳. security_invoker 라 바탕 표의 RLS·권한이 그대로 적용된다.
create or replace view public.newsletter_subscribers_daily_ko
with (security_invoker = true) as
  select * from public.newsletter_subscribers_daily where lang is distinct from 'en';

revoke all on public.newsletter_subscribers_daily_ko from public, anon, authenticated;
grant select on public.newsletter_subscribers_daily_ko to authenticated;   -- 바탕 표(077)와 같은 노출
grant select on public.newsletter_subscribers_daily_ko to service_role;

comment on view public.newsletter_subscribers_daily_ko is
  '국문 리스트 행만(lang 이 en 이 아닌 행). 194 이전부터 국문 수를 읽던 판독 함수가 이 뷰를 읽는다.';

-- 국문 수를 읽던 함수들: 본문 속 표 이름만 국문 뷰로 바꾼다(운영 현재 정의에서, 멱등).
-- \M = 낱말 끝(Postgres 정규식) — 이미 바뀐 '..._daily_ko' 는 다시 걸리지 않는다.
do $mig$
declare
  r record;
  src text;
  out_src text;
  n int := 0;
begin
  for r in
    select p.oid::regprocedure as f
      from pg_proc p join pg_namespace ns on ns.oid = p.pronamespace
     where ns.nspname in ('public', 'private') and p.prokind = 'f'
       and p.prosrc ~ 'public\.newsletter_subscribers_daily\M'
       and p.proname <> 'newsletter_lang_summary'
  loop
    src := pg_get_functiondef(r.f);
    out_src := regexp_replace(src, 'public\.newsletter_subscribers_daily\M',
                              'public.newsletter_subscribers_daily_ko', 'g');
    if out_src <> src then
      execute out_src;
      n := n + 1;
      raise notice '194: % → 국문 뷰로 판독', r.f;
    end if;
  end loop;
  raise notice '194: 판독 함수 % 개를 국문 뷰로 바꿈', n;
end
$mig$;

-- 국문·영문 각각의 최신·직전·7일 전 + 합계. 국문은 격리 보정(176 과 같은 정의)을 함께 싣는다.
create or replace function public.newsletter_lang_summary(p_date date)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with s as (
    select snap_date, list_id, case when lang = 'en' then 'en' else 'ko' end as lg,
           total_subscribers, quarantined_overlap
      from public.newsletter_subscribers_daily
     where snap_date <= p_date + 1),
  latest as (select distinct on (lg) * from s order by lg, snap_date desc),
  prev as (select distinct on (s.lg) s.* from s join latest l on l.lg = s.lg
            where s.snap_date < l.snap_date order by s.lg, s.snap_date desc),
  week_ago as (select distinct on (s.lg) s.* from s join latest l on l.lg = s.lg
                where s.snap_date <= l.snap_date - 7 order by s.lg, s.snap_date desc),
  blk as (
    select l.lg, jsonb_build_object(
             'available', true,
             'snap_date', l.snap_date,
             'list_id', l.list_id,
             'total', l.total_subscribers,
             'quarantined', l.quarantined_overlap,
             'confirmed', l.total_subscribers - l.quarantined_overlap,
             'previous_total', p.total_subscribers,
             'delta_since_previous', l.total_subscribers - p.total_subscribers,
             'delta_7d', l.total_subscribers - w.total_subscribers) as j
      from latest l
      left join prev p on p.lg = l.lg
      left join week_ago w on w.lg = l.lg)
  select jsonb_build_object(
    'ko', coalesce((select j from blk where lg = 'ko'), jsonb_build_object('available', false)),
    'en', coalesce((select j from blk where lg = 'en'), jsonb_build_object('available', false)),
    'en_first_date', (select min(snap_date) from public.newsletter_subscribers_daily where lang = 'en'),
    'basis', '국문·영문 리스트별 Brevo 구독자(원래 값). confirmed = total − 격리 겹침(겹침을 못 쟀으면 null). '
             '영문은 194 부터 쌓여 그 이전 증감은 null. 합계는 국문 확정(없으면 원래)+영문 확정(없으면 원래)으로 화면이 더한다.');
$$;

revoke all on function public.newsletter_lang_summary(date) from public, anon, authenticated;
grant execute on function public.newsletter_lang_summary(date) to service_role;

-- growth_daily_v2: 운영 현재 정의에 'newsletter_by_lang' 키 하나만 더한다(가산, 멱등 — 176 과 같은 방식).
do $mig$
declare
  f regprocedure := 'public.growth_daily_v2(date)'::regprocedure;
  src text;
  out_src text;
begin
  src := pg_get_functiondef(f);
  if position('newsletter_by_lang' in src) > 0 then
    raise notice '194: growth_daily_v2 에 이미 newsletter_by_lang 이 있다 — 건너뜀';
    return;
  end if;
  if (select count(*) from regexp_matches(src, '''version'', 2,', 'g')) <> 1 then
    raise exception '194: growth_daily_v2 의 version 기준점이 1개가 아님';
  end if;
  out_src := replace(src, '''version'', 2,',
                     '''version'', 2, ''newsletter_by_lang'', public.newsletter_lang_summary(d),');
  execute out_src;
  raise notice '194: growth_daily_v2 에 newsletter_by_lang 키 추가';
end
$mig$;

revoke all on function public.growth_daily_v2(date) from public, anon, authenticated;
grant execute on function public.growth_daily_v2(date) to service_role;
