-- 256 되돌리기 — 두 보기를 188·139 본문으로. 날짜 보기를 먼저 되돌려야 서로 물리지 않는다.

create or replace view public.rum_anomaly_days with (security_invoker = true) as
with d as (
  select snap_date, value as visits from public.rum_daily where metric = 'visits'),
b as (
  select d.snap_date, d.visits,
         (select percentile_cont(0.5) within group (order by d2.visits)
            from d d2 where d2.snap_date between d.snap_date - 28 and d.snap_date - 1)::numeric as baseline,
         (select count(*) from d d2 where d2.snap_date between d.snap_date - 28 and d.snap_date - 1)::int as baseline_days
    from d),
a as (
  select b.*, (b.visits >= 200 and b.baseline_days >= 7 and b.visits >= 8 * b.baseline) as hit from b)
select coalesce(a.snap_date, o.snap_date) as snap_date,
       a.visits,
       a.baseline,
       a.baseline_days,
       round(a.visits / nullif(a.baseline, 0), 1) as ratio,
       case when o.snap_date is not null then 'manual' else 'auto' end as source,
       coalesce(o.note, '방문이 직전 28일 중앙값의 8배 이상이고 200건 이상(139 날짜 규칙)') as reason
  from a full join public.rum_anomaly_overrides o on o.snap_date = a.snap_date
 where coalesce(o.excluded, a.hit);

create or replace view public.rum_anomaly_countries with (security_invoker = true) as
with days as (
  select snap_date from public.rum_daily where metric = 'visits'),
cand as (
  select r.snap_date, r.country, r.visits, r.sample_interval,
         (select percentile_cont(0.5) within group (order by coalesce(c2.visits, 0))
            from days d2
            left join public.rum_country_daily c2
                   on c2.snap_date = d2.snap_date and c2.country = r.country
           where d2.snap_date between r.snap_date - 28 and r.snap_date - 1)::numeric as baseline,
         (select count(*) from days d2
           where d2.snap_date between r.snap_date - 28 and r.snap_date - 1)::int as baseline_days
    from public.rum_country_daily r
   where r.country <> 'KR'
     and r.visits >= 20
     and coalesce(r.sample_interval, 1) < 2
     and not exists (select 1 from public.rum_anomaly_days a where a.snap_date = r.snap_date)),
sp as (
  select c.*,
         ceil(c.baseline)::int as cap,
         (c.visits - ceil(c.baseline))::int as excess,
         (c.visits >= 10 * greatest(c.baseline, 2)) as hit10
    from cand c
   where c.baseline_days >= 14 and c.visits >= 3 * greatest(c.baseline, 2)),
dir as (
  select s.snap_date,
         coalesce(sum(s.excess) filter (where s.hit10), 0)::int as e_day,
         (coalesce((select sum(f.visits) from public.rum_referrer_daily f
                     where f.snap_date = s.snap_date and f.referer_host = '(direct)'), 0)
          - coalesce((select percentile_cont(0.5) within group (order by coalesce(x.dv, 0))
                        from (select d2.snap_date,
                                     (select sum(f.visits) from public.rum_referrer_daily f
                                       where f.snap_date = d2.snap_date and f.referer_host = '(direct)') as dv
                                from days d2
                               where d2.snap_date between s.snap_date - 28 and s.snap_date - 1) x), 0))::numeric
           as direct_excess
    from sp s group by s.snap_date)
select s.snap_date, s.country, s.visits, s.baseline, s.baseline_days, s.cap, s.excess,
       round(s.visits / greatest(s.baseline, 2), 1) as ratio,
       round(d.direct_excess, 0)::int as direct_excess,
       case when s.hit10 and d.direct_excess >= 0.6 * d.e_day then 'cut' else 'watch' end as tier,
       case when s.hit10 and d.direct_excess >= 0.6 * d.e_day
            then '나라 방문이 직전 28일 중앙값의 10배 이상(≥20)이고, 같은 날 직접 유입도 그만큼 뛰었다(188 나라 규칙)'
            when s.hit10
            then '나라만 10배 이상 뛰었고 직접 유입은 따라 뛰지 않았다 — 검색·공유 유입 가능성, 숫자는 그대로 둔다'
            else '평소의 3배 이상(≥20) — 감사용 관찰, 숫자는 그대로 둔다' end as reason
  from sp s join dir d using (snap_date);

do $$
declare def text;
begin
  if to_regprocedure('public.rum_anomaly_summary(date, date)') is null then return; end if;
  def := pg_get_functiondef('public.rum_anomaly_summary(date, date)'::regprocedure);
  execute replace(def, '제외일 = 급증 나라를 뺀 방문이 ≥200 이고', '제외일 = 방문 ≥200 이고');
end $$;
