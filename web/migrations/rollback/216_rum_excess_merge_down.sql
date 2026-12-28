-- 216 되돌리기 — 보기 3개와 요약 함수를 188 본문으로 돌리고 rum_anomaly_excess 를 지운다.

create or replace view public.rum_daily_clean with (security_invoker = true) as
select r.snap_date, r.metric,
       greatest(r.value - coalesce(x.excess, 0) - coalesce(k.excess, 0), 0)::integer as value,
       r.sample_interval
  from public.rum_daily r
  left join (select snap_date, sum(excess)::integer as excess
               from public.rum_anomaly_paths group by snap_date) x on x.snap_date = r.snap_date
  left join (select snap_date, sum(excess)::integer as excess
               from public.rum_anomaly_countries where tier = 'cut' group by snap_date) k on k.snap_date = r.snap_date
 where not exists (select 1 from public.rum_anomaly_days a where a.snap_date = r.snap_date);

create or replace view public.rum_referrer_daily_clean with (security_invoker = true) as
select r.snap_date, r.referer_host,
       case when r.referer_host = '(direct)'
            then greatest(r.visits - coalesce(k.excess, 0), 0) else r.visits end::integer as visits,
       r.sample_interval
  from public.rum_referrer_daily r
  left join (select snap_date, sum(excess)::integer as excess
               from public.rum_anomaly_countries where tier = 'cut' group by snap_date) k on k.snap_date = r.snap_date
 where not exists (select 1 from public.rum_anomaly_days a where a.snap_date = r.snap_date);

create or replace view public.rum_device_daily_clean with (security_invoker = true) as
select r.snap_date, r.device_type,
       case when r.device_type = 'desktop'
            then greatest(r.visits - coalesce(k.excess, 0), 0) else r.visits end::integer as visits,
       r.sample_interval
  from public.rum_device_daily r
  left join (select snap_date, sum(excess)::integer as excess
               from public.rum_anomaly_countries where tier = 'cut' group by snap_date) k on k.snap_date = r.snap_date
 where not exists (select 1 from public.rum_anomaly_days a where a.snap_date = r.snap_date);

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
    'basis', '방문 통계는 자동 접속 급증을 뺀 값이다(139·188). 제외일 = 방문 ≥200 이고 직전 28일 중앙값의 8배 이상 → 하루 통째로 뺀다. 급증 경로 = 한 쪽이 ≥100 이고 평소의 20배 이상 → 평소 값으로 깎는다. 급증 나라(한국 제외) = 하루 ≥20 이고 평소의 10배 이상이며 같은 날 직접 유입도 그만큼 뛴 경우 → 평소 값으로 깎고 같은 양을 직접 유입·데스크톱·일 합계에서 뺀다. 원본은 rum_* 표에 그대로 있고 판정 내역은 rum_anomaly_countries 에 남는다.');
$$;
revoke all on function public.rum_anomaly_summary(date, date) from public, anon, authenticated;
grant execute on function public.rum_anomaly_summary(date, date) to authenticated, service_role;

drop view if exists public.rum_anomaly_excess;
