-- 188: 방문 통계 봇 거르기 확장 — "나라 단위 급증" 판정을 139 의 _clean 보기에 더한다.
--
-- 계기(2026-12-14): 12-07 주 SG 방문이 평소 주 ~19건에서 ~240건으로 뛰었다(12-09 24 · 12-10 132 · 12-11 68).
--   139 의 날짜 규칙(하루 ≥200 이고 28일 중앙값 ×8)과 경로 규칙(한 경로 ≥100)은 둘 다 못 잡았다.
--   그날 전체 방문은 268(평소의 1.7배)이고 봇이 롱테일 경로를 한 건씩 훑어서(상위 경로 최대 7건) 한 경로도
--   튀지 않았다. 12-06 CN 100건(평소 6)도 같은 모양이다. JS 를 도는 데이터센터 수집 봇이라 Cloudflare 의
--   bot 필터를 통과한다.
--
-- ★실측으로 알아낸 것(그 시점 원본 표 기준) — 그래서 이 규칙이 이 모양이다.
--   · 원본은 전부 "날짜 × 차원 하나" 합계다. 나라×출처, 나라×기기, 나라×경로 결합 표가 없다. 그래서
--     "SG 방문 중 몇 건이 직접 유입인가"는 직접 알 수 없고, **나라 합계의 급증분이 같은 날 직접 유입 합계의
--     급증분과 맞물리는가**로만 교차 확인할 수 있다(12-10: SG 초과 131 ↔ 직접 초과 129).
--   · 경로 집중도는 구별 신호가 못 된다. 경로 표는 상위 40개뿐이고 봇은 롱테일을 훑는다. 봇 날은 오히려
--     경로 합계가 그날 방문의 31%(평소 70%)로 떨어진다 — 이 값은 보조 관찰일 뿐 판정에 쓰지 않는다.
--   · 시간대·페이지/방문·브라우저·en/ko 는 원본에 나라별로 없다. 판정에 쓸 수 없다.
--
-- ■ 나라 규칙(rum_anomaly_countries, 한국 제외):
--   그 나라의 하루 방문 v 가 ≥ 20 이고 ≥ 직전 28일(방문 집계가 있는 날, 빈 날은 0) 중앙값 b 의
--   10배(b 는 최소 2 로 본다)이고 표본 간격 < 2(대략 전수)면 "급증 후보". 초과분 = v − ceil(b).
--   그날 후보들의 초과분 합 E 가 **같은 날 직접 유입의 초과분(직접 − 직전 28일 직접 중앙값)의 1/0.6 이하**
--   (= 직접 초과 ≥ 0.6·E)일 때만 tier='cut'(제외), 아니면 tier='watch'(보기만). 직접 유입이 안 뛰었는데
--   한 나라만 뛴 날은 검색·공유 유입일 수 있어서 빼지 않는다.
--   · 한국(KR)은 규칙 대상이 아니다 — 본 독자 시장이라 합계만으로 봇과 가를 수 없다(11-14·15 KR 직접 급증은
--     본 독자인지 봇인지 판별 못 함). KR 은 139 날짜 규칙(하루 통째)만 적용받는다.
--   · tier='watch' 에는 3배 이상 ≥20 인 나라도 들어간다(정상 급증 포함) — 숫자를 안 건드리고 감사용으로만 본다.
-- ■ 깎는 법: cut 의 초과분 E 를 같은 날 (1) 나라 행은 평소 값(ceil b)으로, (2) 직접 유입 행에서, (3) 데스크톱
--   기기 행에서, (4) rum_daily 의 visits·page_views 에서 뺀다(음수는 0). 한 날의 나라·출처·기기·일 합계가 서로
--   같은 양만큼 줄어 일관된다. 경로(rum_path_daily)·출처×경로 표는 나라 차원이 없고 상위 N 만 담아 어느 행에서
--   뺄지 정할 수 없어 그대로 둔다(139 경로 규칙만 적용).
-- ■ 감사: rum_anomaly_countries 에 cut·watch 행과 근거 열이 그대로 남는다. rum_anomaly_summary 의
--   'capped_countries' 키가 같은 목록을 보고 함수(135 growth_daily_v2 의 rum_anomalies)로 내보낸다.
--
-- rum_ui_daily 에는 나라 열이 없다(lang·page_kind·ui_kind·ui_id·ctx). 나라 규칙을 걸 수 없고 139 의 날짜 제외만
-- 받는다. 12-11 부터 쌓인 'view/sub-after-findings' 가 하루 방문의 7~9배(12-12 673건 ↔ 방문 89)인 것은 봇 날(SG
-- 12-10·11)이 아니라 평범한 날에 생겼고 같은 기간 page_views(94)보다도 많다 — 봇이 아니라 이벤트 정의(페이지당
-- 여러 번 발화)의 문제로 보인다. 이 마이그레이션은 건드리지 않는다.
--
-- 원본 표·139 의 날짜/경로 판정·보고 함수 본문은 건드리지 않는다. 기존 _clean 보기 4개를 같은 열로 다시 정의한다.
-- 비용 0: 후보(≥20) 행만 상관 질의를 돈다.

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

comment on view public.rum_anomaly_countries is
  '188 — 나라 단위 방문 급증 판정(한국 제외). tier=cut 은 _clean 보기에서 평소 값으로 깎고 같은 양을 직접 유입·데스크톱·일 합계에서 뺀다. tier=watch 는 감사용으로만 남기고 숫자는 건드리지 않는다.';

-- 일 합계: 139 경로 초과분에 나라 초과분을 더해서 뺀다. 열·순서는 139 와 같다.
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

create or replace view public.rum_country_daily_clean with (security_invoker = true) as
select r.snap_date, r.country,
       coalesce(k.cap, r.visits)::integer as visits,
       r.sample_interval
  from public.rum_country_daily r
  left join public.rum_anomaly_countries k
         on k.snap_date = r.snap_date and k.country = r.country and k.tier = 'cut'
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

revoke all on public.rum_anomaly_countries from public, anon, authenticated;
grant select on public.rum_anomaly_countries to authenticated, service_role;

-- 보고용 요약에 'capped_countries' 를 더한다(기존 키·반환 모양은 그대로, 키만 추가).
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
