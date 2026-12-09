-- 180 조항별 결과 통계 clause_outcome_stat — "이 조항을 지적받은 FDA 실사 뒤 1년 안에 같은 업체(FEI)가 경고서한을 받은 비율".
--
-- 표본: fda_inspection_citations 의 실사(inspection_id, fei_number, inspection_end_date 의 distinct 묶음) 중
--   종료일이 (원장 최신 실사일 - 365일) 이하인 것 — 1년 창이 이미 지난 실사만 센다(창이 덜 닫힌 최근 실사는 뺀다).
-- 결과: 같은 FEI 의 FDA 경고서한(firm_event.event_kind = 'fda_warning_letter', fei 있음)의 event_date 가
--   (실사 종료일, 종료일 + 365일] 안에 있으면 그 실사는 "1년 안 WL 있음".
-- 조항: level='code' 는 act_cfr_number 를 글자 그대로(`21 CFR 211.84(d)(1)`), level='section' 은 하위항을 합친 섹션
--   (`21 CFR 211.84`). 둘 다 실사 단위 distinct(한 실사에서 같은 조항을 여러 번 인용해도 1건). 21 CFR 이 아닌 인용은 뺀다.
-- 전체 평균(base_rate)은 같은 표본 전체(조항 무관) 비율, lift = rate / base_rate. Wilson 95% 구간(z=1.96).
-- sufficient = 표본 실사 수 >= 30. 부족한 조항도 저장하되(분석·점검용) 화면은 sufficient 만 쓴다 — 표본이 작으면
--   비율이 크게 흔들려 "위험한 조항"처럼 읽히기 때문이다.
--
-- 읽기: 사이트 빌드는 service_role 로 clause_outcome_refresh.py 가 내보내는 커밋 스냅샷(web/data/clause_outcome.json)만
--   읽는다(fda_citation_firms 와 같은 경로). 원천 표가 RLS 로 닫혀 있어 이 표도 anon·authenticated 에 열지 않는다.
-- 갱신: 전체 재계산 1회가 PostgREST 8초 제한을 넘을 수 있어 REST 로 부르지 않는다 — pg_cron(120초)이 주 1회.
-- 원복: drop table public.clause_outcome_stat; drop function public.grm_refresh_clause_outcome();
--       select cron.unschedule('grm-clause-outcome-weekly');

create table if not exists public.clause_outcome_stat (
  level          text        not null check (level in ('code', 'section')),
  clause_key     text        not null,
  n_insp         integer     not null check (n_insp >= 1),
  n_wl           integer     not null check (n_wl >= 0 and n_wl <= n_insp),
  rate           numeric(8,6) not null,
  base_rate      numeric(8,6) not null,
  lift           numeric(10,4),
  wilson_lo      numeric(8,6) not null,
  wilson_hi      numeric(8,6) not null,
  sufficient     boolean     not null,
  base_n         integer     not null,
  base_wl        integer     not null,
  window_end     date        not null,
  observed_through date      not null,
  refreshed_at   timestamptz not null default now(),
  primary key (level, clause_key)
);
alter table public.clause_outcome_stat enable row level security;
revoke all on table public.clause_outcome_stat from public, anon, authenticated;

create or replace function public.grm_refresh_clause_outcome()
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_obs   date;
  v_end   date;
  v_n     integer;
  v_k     integer;
  v_rows  integer;
  v_old   integer;
begin
  select max(c.inspection_end_date) into v_obs from public.fda_inspection_citations c;
  if v_obs is null then
    return jsonb_build_object('replaced', false, 'reason', 'source_empty');
  end if;
  v_end := v_obs - 365;

  drop table if exists _co_insp;
  drop table if exists _co_code;
  drop table if exists _co_new;

  create temp table _co_insp on commit drop as
    with wl as (
      select distinct e.fei, e.event_date
        from public.firm_event e
       where e.event_kind = 'fda_warning_letter' and e.fei is not null and e.event_date is not null
    ),
    insp as (
      select distinct c.inspection_id, c.fei_number as fei, c.inspection_end_date as ed
        from public.fda_inspection_citations c
       where c.fei_number is not null and c.inspection_end_date is not null
         and c.inspection_end_date <= v_end
    )
    select i.inspection_id, i.fei, i.ed,
           exists (select 1 from wl where wl.fei = i.fei and wl.event_date > i.ed and wl.event_date <= i.ed + 365) as got_wl
      from insp i;
  create index on _co_insp (inspection_id, fei, ed);

  select count(*)::integer, (count(*) filter (where got_wl))::integer into v_n, v_k from _co_insp;
  if v_n = 0 then
    return jsonb_build_object('replaced', false, 'reason', 'sample_empty', 'window_end', v_end);
  end if;

  -- 실사 × 조항(코드 그대로 / 섹션) distinct
  create temp table _co_code on commit drop as
    select distinct c.inspection_id, c.fei_number as fei, c.inspection_end_date as ed, 'code'::text as level, c.act_cfr_number as clause_key
      from public.fda_inspection_citations c
     where c.act_cfr_number like '21 CFR %' and c.fei_number is not null and c.inspection_end_date <= v_end
    union
    select distinct c.inspection_id, c.fei_number, c.inspection_end_date, 'section',
           '21 CFR ' || substring(c.act_cfr_number from '^21 CFR (\d+\.\d+)')
      from public.fda_inspection_citations c
     where c.act_cfr_number ~ '^21 CFR \d+\.\d+' and c.fei_number is not null and c.inspection_end_date <= v_end;

  create temp table _co_new on commit drop as
    with agg as (
      select k.level, k.clause_key, count(*)::integer as n, (count(*) filter (where i.got_wl))::integer as w
        from _co_code k
        join _co_insp i on i.inspection_id = k.inspection_id and i.fei = k.fei and i.ed = k.ed
       group by k.level, k.clause_key
    ),
    p as (
      select a.*, a.w::numeric / a.n as r, (v_k::numeric / v_n) as b, 1.96::numeric as z from agg a
    )
    select p.level, p.clause_key, p.n as n_insp, p.w as n_wl,
           round(p.r, 6) as rate, round(p.b, 6) as base_rate,
           case when p.b > 0 then round(p.r / p.b, 4) end as lift,
           round(greatest(0, ((p.r + p.z * p.z / (2 * p.n)) - p.z * sqrt(p.r * (1 - p.r) / p.n + p.z * p.z / (4.0 * p.n * p.n)))
                           / (1 + p.z * p.z / p.n)), 6) as wilson_lo,
           round(least(1, ((p.r + p.z * p.z / (2 * p.n)) + p.z * sqrt(p.r * (1 - p.r) / p.n + p.z * p.z / (4.0 * p.n * p.n)))
                          / (1 + p.z * p.z / p.n)), 6) as wilson_hi,
           (p.n >= 30) as sufficient, v_n as base_n, v_k as base_wl, v_end as window_end, v_obs as observed_through
      from p;
  select count(*) into v_rows from _co_new;
  select count(*) into v_old from public.clause_outcome_stat;

  -- 새 계산이 비었으면 기존 표를 지우지 않는다.
  if v_rows = 0 then
    return jsonb_build_object('replaced', false, 'reason', 'no_clause_rows', 'rows_before', v_old);
  end if;
  delete from public.clause_outcome_stat;
  insert into public.clause_outcome_stat
    (level, clause_key, n_insp, n_wl, rate, base_rate, lift, wilson_lo, wilson_hi, sufficient,
     base_n, base_wl, window_end, observed_through, refreshed_at)
    select level, clause_key, n_insp, n_wl, rate, base_rate, lift, wilson_lo, wilson_hi, sufficient,
           base_n, base_wl, window_end, observed_through, now()
      from _co_new;
  return jsonb_build_object('replaced', true, 'rows', v_rows, 'rows_before', v_old, 'sample', v_n,
                            'with_wl', v_k, 'window_end', v_end);
end;
$$;
revoke all on function public.grm_refresh_clause_outcome() from public, anon, authenticated;

-- 매주 월요일 21:10 UTC(화 06:10 KST) — 일요일 밤 수집·월요일 연결 뒤. pg_cron 은 120초까지 허용한다.
select cron.unschedule('grm-clause-outcome-weekly') where exists (select 1 from cron.job where jobname = 'grm-clause-outcome-weekly');
select cron.schedule('grm-clause-outcome-weekly', '10 21 * * 1',
                     $c$set statement_timeout = '120s'; select public.grm_refresh_clause_outcome()$c$);
