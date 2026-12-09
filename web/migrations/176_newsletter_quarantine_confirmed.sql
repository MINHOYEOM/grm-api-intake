-- 176: 성장 일보 확정 구독자 보정 — 격리(가짜 가입)와 겹치는 인원을 뺀다 (2026-12-08).
--
-- 계기: 구독 폭탄 가짜 가입이 구독 리스트에 쌓여 "확정 구독자"를 부풀렸다(격리분을 빼지 않음).
-- 수집기(collect_newsletter_subscribers.py)가 KO 리스트 중 격리 리스트에도 있는 인원을 같은 행의
-- 새 열에 남기고, 성장 일보 v2 가 그 값을 'newsletter_quarantine' 키로 싣는다.
--
-- ★적용 순서: 이 파일 먼저(열·함수) → 그 뒤 수집기가 새 열을 쓴다(수집기는 열이 없으면 기존 열만으로
--   재시도하므로 순서가 어긋나도 적재는 끊기지 않는다). v2 렌더러는 키가 없으면 종전 표시로 내려간다.
-- ★가산만: 기존 열·077 growth_daily_report·키는 건드리지 않는다. growth_daily_v2 는 135 파일 본문을
--   다시 쓰지 않는다 — 운영 정의(139 가 rum_anomalies·_clean 을 입힌 것)를 읽어 키 하나만 더한다.
-- ★열이 NULL = "못 쟀다". 0 으로 채우지 않는다(0 은 "격리 0명"으로 읽힌다).

alter table public.newsletter_subscribers_daily
  add column if not exists quarantined_overlap integer check (quarantined_overlap >= 0),
  add column if not exists quarantine_list_total integer check (quarantine_list_total >= 0);

comment on column public.newsletter_subscribers_daily.quarantined_overlap is
  'KO 리스트 연락처 중 격리 리스트("GRM 격리(가짜가입)")에도 속한 인원. 확정 구독자 = total_subscribers - 이 값. NULL=못 쟀다(0 아님).';
comment on column public.newsletter_subscribers_daily.quarantine_list_total is
  '격리 리스트 전체 인원(KO 와 겹치지 않는 것 포함). NULL=못 쟀다.';

create or replace function public.newsletter_quarantine_summary(p_date date)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with s as (
    select snap_date, total_subscribers, quarantined_overlap, quarantine_list_total
      from public.newsletter_subscribers_daily
     where snap_date <= p_date + 1),
  latest as (select * from s order by snap_date desc limit 1),
  prev as (select s.* from s, latest where s.snap_date < latest.snap_date order by s.snap_date desc limit 1),
  week_ago as (select s.* from s, latest where s.snap_date <= latest.snap_date - 7 order by s.snap_date desc limit 1)
  select jsonb_build_object(
    'available', coalesce((select quarantined_overlap is not null from latest), false),
    'snap_date', (select snap_date from latest),
    'raw_total', (select total_subscribers from latest),
    'quarantined', (select quarantined_overlap from latest),
    'quarantine_list_total', (select quarantine_list_total from latest),
    'confirmed', (select total_subscribers - quarantined_overlap from latest),
    'confirmed_previous', (select total_subscribers - quarantined_overlap from prev),
    'confirmed_week_ago', (select total_subscribers - quarantined_overlap from week_ago),
    'delta_since_previous', (select l.total_subscribers - l.quarantined_overlap - (p.total_subscribers - p.quarantined_overlap)
                               from latest l, prev p),
    'delta_7d', (select l.total_subscribers - l.quarantined_overlap - (w.total_subscribers - w.quarantined_overlap)
                   from latest l, week_ago w),
    'basis', '확정 구독자 = Brevo KO 리스트 − (KO 와 겹치는 격리 인원). 증감은 비교 시점에도 격리 겹침이 기록된 경우만 낸다(없으면 null).');
$$;

revoke all on function public.newsletter_quarantine_summary(date) from public, anon, authenticated;
grant execute on function public.newsletter_quarantine_summary(date) to service_role;

-- growth_daily_v2: 운영 현재 정의에 'newsletter_quarantine' 키 하나만 더한다(가산, 멱등).
do $mig$
declare
  f regprocedure := 'public.growth_daily_v2(date)'::regprocedure;
  src text;
  out_src text;
begin
  src := pg_get_functiondef(f);
  if position('newsletter_quarantine' in src) > 0 then
    raise notice '176: growth_daily_v2 에 이미 newsletter_quarantine 이 있다 — 건너뜀';
    return;
  end if;
  if (select count(*) from regexp_matches(src, '''version'', 2,', 'g')) <> 1 then
    raise exception '176: growth_daily_v2 의 version 기준점이 1개가 아님';
  end if;
  out_src := replace(src, '''version'', 2,',
                     '''version'', 2, ''newsletter_quarantine'', public.newsletter_quarantine_summary(d),');
  execute out_src;
  raise notice '176: growth_daily_v2 에 newsletter_quarantine 키 추가';
end
$mig$;

-- create or replace 는 권한을 유지하지만 명시한다.
revoke all on function public.growth_daily_v2(date) from public, anon, authenticated;
grant execute on function public.growth_daily_v2(date) to service_role;
