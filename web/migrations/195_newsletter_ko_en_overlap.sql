-- 195: 국문·영문 뉴스레터를 둘 다 받는 사람 수 — 성장 일보 합계에서 한 번만 센다 (2026-12-22).
--
-- 194 의 합계는 국문 수 + 영문 수라 두 리스트에 다 있는 사람이 두 번 세어졌다. 수집기가 영문 행에
-- ko_overlap(두 리스트에 다 있고 격리되지 않은 사람 수)을 남기고, newsletter_lang_summary 가 그 값을 함께 준다.
-- ★가산만: 열 하나와 반환 키 하나(ko_overlap)를 더한다. 나머지 정의는 194 와 같다. 멱등.
-- ★순서 안전: 적용 전에는 수집기가 이 열만 빼고 적재하고, 성장 일보는 합계에 "중복 미측정"이라고 적는다.
-- ★적용: 194 다음에, 사람이 SQL 에디터로(web/migrations 채널 — 머지만으로는 적용되지 않는다).

alter table public.newsletter_subscribers_daily
  add column if not exists ko_overlap integer check (ko_overlap >= 0);

comment on column public.newsletter_subscribers_daily.ko_overlap is
  '영문 행 전용: 국문 리스트에도 있고 격리되지 않은 사람 수. NULL = 못 쟀다(0 이 아니다).';

create or replace function public.newsletter_lang_summary(p_date date)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with s as (
    select snap_date, list_id, case when lang = 'en' then 'en' else 'ko' end as lg,
           total_subscribers, quarantined_overlap, ko_overlap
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
             'ko_overlap', l.ko_overlap,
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
             '영문은 194 부터 쌓여 그 이전 증감은 null. 합계는 국문 확정(없으면 원래)+영문 확정(없으면 원래)−영문 행의 ko_overlap(둘 다 받는 사람, 못 쟀으면 null)으로 화면이 더한다.');
$$;

revoke all on function public.newsletter_lang_summary(date) from public, anon, authenticated;
grant execute on function public.newsletter_lang_summary(date) to service_role;
