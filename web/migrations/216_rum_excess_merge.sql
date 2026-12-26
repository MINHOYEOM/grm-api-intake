-- 216: 방문 통계 — 같은 봇을 두 번 빼지 않는다(경로 초과분과 나라 초과분 중 큰 쪽만).
--
-- 계기(2026-12-26): 관리 화면에서 직접 방문이 방문보다 큰 날이 있었다. 188 의 rum_daily_clean 은 급증 경로
--   초과분(139)과 급증 나라 초과분(188)을 **더해서** 뺀다. 한 나라 봇이 한 경로를 훑은 날에는 둘이 같은
--   방문이라 두 번 빠진다. 직접 유입·기기 보기는 나라 초과분만 빼서 값이 맞았고, 그래서 두 칸이 어긋났다.
--
-- ■ 규칙: 하루 초과분 = greatest(경로 초과분 합, 나라 초과분 합). 경로 × 나라 결합 표가 없어 실제로 겹친 양은
--   모른다. 큰 쪽만 빼면 "적어도 이만큼은 자동 접속"인 값이 된다(덜 뺄 수는 있어도 두 번 빼지는 않는다).
-- ■ 같은 양을 일 합계(visits·page_views)·직접 유입·데스크톱에서 뺀다. 경로만 튄 날에도 직접 유입이 함께
--   줄어 직접 유입이 방문보다 커지지 않는다. 나라·경로 보기는 자기 규칙만 쓰므로 그대로 둔다.
-- ■ rum_anomaly_summary 에 'excess_merge': 'max' 를 더한다. 관리 화면(admin.js rumFixOverlap)과 성장 일보
--   (growth_daily.py fix_overlap)는 이 키가 있으면 자기 보정을 멈춘다 — 없으면 두 번 되돌리게 된다.
--
-- 원본 표·판정 보기·보고 함수 본문은 건드리지 않는다. 바뀌는 날은 경로와 나라가 함께 급증한 날뿐이다.

create or replace view public.rum_anomaly_excess with (security_invoker = true) as
with p as (
  select snap_date, sum(excess)::integer as excess from public.rum_anomaly_paths group by snap_date),
c as (
  select snap_date, sum(excess)::integer as excess
    from public.rum_anomaly_countries where tier = 'cut' group by snap_date)
select snap_date,
       coalesce(p.excess, 0) as path_excess,
       coalesce(c.excess, 0) as country_excess,
       greatest(coalesce(p.excess, 0), coalesce(c.excess, 0)) as excess
  from p full join c using (snap_date);

comment on view public.rum_anomaly_excess is
  '216 — 하루에서 뺄 자동 접속 양. 급증 경로(139)와 급증 나라(188)는 같은 방문일 수 있어 큰 쪽만 쓴다.';

revoke all on public.rum_anomaly_excess from public, anon, authenticated;
grant select on public.rum_anomaly_excess to authenticated, service_role;

create or replace view public.rum_daily_clean with (security_invoker = true) as
select r.snap_date, r.metric,
       greatest(r.value - coalesce(k.excess, 0), 0)::integer as value,
       r.sample_interval
  from public.rum_daily r
  left join public.rum_anomaly_excess k on k.snap_date = r.snap_date
 where not exists (select 1 from public.rum_anomaly_days a where a.snap_date = r.snap_date);

create or replace view public.rum_referrer_daily_clean with (security_invoker = true) as
select r.snap_date, r.referer_host,
       case when r.referer_host = '(direct)'
            then greatest(r.visits - coalesce(k.excess, 0), 0) else r.visits end::integer as visits,
       r.sample_interval
  from public.rum_referrer_daily r
  left join public.rum_anomaly_excess k on k.snap_date = r.snap_date
 where not exists (select 1 from public.rum_anomaly_days a where a.snap_date = r.snap_date);

create or replace view public.rum_device_daily_clean with (security_invoker = true) as
select r.snap_date, r.device_type,
       case when r.device_type = 'desktop'
            then greatest(r.visits - coalesce(k.excess, 0), 0) else r.visits end::integer as visits,
       r.sample_interval
  from public.rum_device_daily r
  left join public.rum_anomaly_excess k on k.snap_date = r.snap_date
 where not exists (select 1 from public.rum_anomaly_days a where a.snap_date = r.snap_date);

-- 보고용 요약에 'excess_merge' 를 더한다(기존 키는 그대로).
create or replace function public.rum_anomaly_summary(p_from date, p_to date)
returns jsonb
language sql
stable
security invoker
set search_path = ''
as $$
  select jsonb_build_object(
    'from', p_from, 'to', p_to,
    'excluded_days', coalesce((
      select jsonb_agg(jsonb_build_object('date', a.snap_date, 'visits', a.visits,
                                          'baseline', a.baseline, 'ratio', a.ratio,
                                          'source', a.source, 'reason', a.reason)
                       order by a.snap_date)
        from public.rum_anomaly_days a where a.snap_date between p_from and p_to), '[]'::jsonb),
    'capped_paths', coalesce((
      select jsonb_agg(jsonb_build_object('date', x.snap_date, 'path', x.request_path,
                                          'visits', x.visits, 'baseline', x.baseline, 'excess', x.excess)
                       order by x.snap_date, x.request_path)
        from public.rum_anomaly_paths x where x.snap_date between p_from and p_to), '[]'::jsonb),
    'capped_countries', coalesce((
      select jsonb_agg(jsonb_build_object('date', k.snap_date, 'country', k.country,
                                          'visits', k.visits, 'baseline', k.baseline, 'excess', k.excess)
                       order by k.snap_date, k.country)
        from public.rum_anomaly_countries k
       where k.tier = 'cut' and k.snap_date between p_from and p_to), '[]'::jsonb),
    'excess_merge', 'max',
    'basis', '방문 통계는 자동 접속 급증을 뺀 값이다(139·188·216). 제외일 = 방문 ≥200 이고 직전 28일 중앙값의 8배 이상 → 하루 통째로 뺀다. 급증 경로 = 한 쪽이 ≥100 이고 평소의 20배 이상 → 평소 값으로 깎는다. 급증 나라(한국 제외) = 하루 ≥20 이고 평소의 10배 이상이며 같은 날 직접 유입도 그만큼 뛴 경우 → 평소 값으로 깎고 같은 양을 직접 유입·데스크톱·일 합계에서 뺀다. 경로와 나라가 같은 날 함께 급증하면 둘은 같은 방문으로 보고 큰 쪽만 뺀다. 원본은 rum_* 표에 그대로 있고 판정 내역은 rum_anomaly_countries 에 남는다.');
$$;
revoke all on function public.rum_anomaly_summary(date, date) from public, anon, authenticated;
grant execute on function public.rum_anomaly_summary(date, date) to authenticated, service_role;
