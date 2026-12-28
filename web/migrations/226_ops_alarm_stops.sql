-- ============================================================================
-- 226_ops_alarm_stops.sql — 운영 센터 첫 화면: 멈춘 서비스만 빨간 띠, 나머지는 할 일 (131 후속)
--
-- 왜: 열린 알림 13건이 모두 같은 무게로 보였고, 3일이 지나면 같은 이슈가 '방치 경보' 업무로 한 번 더 생겼다(12-28 기준 6건).
--
-- 무엇:
--   public.ops_alarm_neglect_scan(now)  재정의: 업무를 새로 만들지 않는다. 표시(neglect_flagged_at)만 남기고 원래 업무를 돌려준다
--                                       (부르는 쪽이 이슈에 댓글을 한 번 단다). 반환 모양은 131 과 같다.
--   private.ops_alarm_summary(now)      재정의: 131 의 키 4개는 그대로 두고 stops·todos·todo_count 를 더한다.
--     stops  = 라벨에 'stop:<영역>' 이 있는 열린 이슈. 영역마다 한 줄(같은 영역이 여러 이슈면 가장 오래된 것).
--              영역은 web/ops_alarm_sync.py 가 붙인다: site · search · login · mail · intake.
--              업무를 사람이 완료로 옮겨도 이슈가 열려 있으면 띠에 남는다(아직 멈춰 있다).
--     todos  = 멈춤이 아닌 열린 이슈 중 업무가 끝나지 않은 것. 방문자에게 영향이 큰 순서(라벨 'rank:<n>' · 동기화가 붙인다).
--     checks = 서비스 다섯 곳의 마지막 확인. state: stopped(띠에 있음) · ok · unknown(정한 시간을 넘김 또는 기록 없음).
--   public.ops_alarm_check + ops_alarm_checks(목록)  새 표와 쓰기 함수(service_role 만). 확인 시각은 앞으로만 간다.
--
-- '확인하지 못했습니다'로 바뀌는 시간(예약이 실제로 도착한 간격을 재서 정함 · 2026-10-15~12-28):
--   사이트·검색·로그인 36시간 : 하루 한 번. 가장 길게 벌어진 간격 31.7시간. 한 번 빠지면 넘는다.
--   수집               36시간 : 하루 한 번. 가장 길게 벌어진 간격 32.2시간.
--   메일               9일   : 주 1회. 발송을 확인한 실행만 센다. 확인 작업의 가장 긴 간격 6.7일 + 다음 주 화요일 늦은 도착.
--   동기화 자체가 멈춰도 확인 시각이 그대로 남아 같은 시간 뒤에 'unknown' 이 된다.
--   한 번 실행: 이미 생긴 '방치 경보' 업무를 완료로 옮긴다. 원래 업무와 이슈는 그대로다. 지우지 않는다.
--
-- 권한: 131 과 같다(create or replace 는 권한을 유지하지만 다시 적는다). ops_home·표·정책은 건드리지 않는다.
-- 적용: 131 다음. 131 을 다시 실행하면 두 함수가 옛 판으로 돌아가므로 이 파일을 다시 실행한다.
--   적용 직후에는 다음 점검이 돌 때까지 다섯 곳 모두 unknown 이다(하루 안팎).
--   화면은 이 파일 적용 전에도 깨지지 않는다(새 키가 없으면 빨간 띠를 그리지 않는다).
-- 적용 후 확인: select private.ops_alarm_summary(now());  -- stops · todos · todo_count 가 보인다
--   select count(*) from public.ops_task t join public.ops_alarm a on a.neglect_task_id = t.id where t.lane <> 'done';  -- 0
-- 되돌리기: 131 의 두 함수 정의를 다시 실행하고, drop function public.ops_alarm_checks(jsonb, timestamptz); drop table public.ops_alarm_check;
-- ============================================================================

create table if not exists public.ops_alarm_check (
  area        text primary key check (area in ('site', 'search', 'login', 'mail', 'intake')),
  checked_at  timestamptz not null,
  run_url     text not null check (run_url ~ '^https://github\.com/[^ ]+$'),
  updated_at  timestamptz not null default now()
);
alter table public.ops_alarm_check enable row level security;
revoke all on public.ops_alarm_check from public, anon, authenticated;
grant all on public.ops_alarm_check to service_role;

create or replace function public.ops_alarm_checks(p_checks jsonb, p_now timestamptz default now())
returns integer
language plpgsql
volatile
set search_path = public
as $$
declare
  v_n integer;
begin
  -- 앞선 시각으로 되돌리지 않고, 미래 시각은 받지 않는다(낡음을 가리게 된다)
  insert into public.ops_alarm_check as c (area, checked_at, run_url, updated_at)
  select x->>'area', (x->>'checked_at')::timestamptz, x->>'url', p_now
    from jsonb_array_elements(coalesce(p_checks, '[]'::jsonb)) x
   where (x->>'checked_at')::timestamptz <= p_now + interval '10 minutes'
  on conflict (area) do update set checked_at = excluded.checked_at, run_url = excluded.run_url, updated_at = excluded.updated_at
   where excluded.checked_at > c.checked_at;
  get diagnostics v_n = row_count;
  return v_n;
end
$$;

create or replace function public.ops_alarm_neglect_scan(p_now timestamptz default now())
returns jsonb
language plpgsql
volatile
set search_path = public
as $$
declare
  r record;
  v_out jsonb := '[]'::jsonb;
begin
  for r in select * from public.ops_alarm_neglected(p_now) n where not n.flagged order by n.issue_number loop
    perform pg_advisory_xact_lock(hashtext('ops_alarm'), r.issue_number);
    update public.ops_alarm set neglect_flagged_at = p_now, updated_at = p_now
     where issue_number = r.issue_number and neglect_flagged_at is null;
    -- 그 사이 다른 호출이 표시했으면 건너뛴다(댓글은 이슈당 한 번)
    if found then
      v_out := v_out || jsonb_build_array(jsonb_build_object(
        'issue', r.issue_number, 'url', r.issue_url, 'team', r.team, 'days', r.days, 'task_id', r.task_id));
    end if;
  end loop;
  return v_out;
end
$$;

create or replace function private.ops_alarm_summary(p_now timestamptz)
returns jsonb
language sql
stable
set search_path = public
as $$
  with a as (
    select al.issue_number, al.issue_url, al.created_at, al.labels, t.title, t.lane, tm.name as team,
           -- 업무가 아직 지시함이면 updated_at 이 '만들어진(다시 열린) 때'다. 옮겨진 뒤에는 처음 본 때를 쓴다.
           case when t.lane = 'inbox' then t.updated_at else al.created_at end as since
      from public.ops_alarm al
      join public.ops_task t on t.id = al.task_id
      join public.ops_team tm on tm.id = t.team_id
     where al.issue_state = 'open'
  ),
  stops as (
    select distinct on (area) substr(l, 6) as area, a.*
      from a cross join lateral unnest(a.labels) l
     where l like 'stop:%'
     order by area, a.since, a.issue_number
  ),
  todos as (
    select a.*, coalesce((select min(substr(l, 6)::int) from unnest(a.labels) l where l ~ '^rank:[0-9]{1,3}$'), 999) as rank
      from a where lane <> 'done' and not exists (select 1 from unnest(a.labels) l where l like 'stop:%')
  )
  select jsonb_build_object(
    'open', (select count(*) from a where lane <> 'done'),
    'neglected', (select count(*) from public.ops_alarm_neglected(p_now)),
    'neglect_days', 3,
    'items', coalesce((
      select jsonb_agg(jsonb_build_object('issue', n.issue_number, 'url', n.issue_url, 'title', n.title,
                                          'team', n.team, 'days', n.days) order by n.since, n.issue_number)
      from (select * from public.ops_alarm_neglected(p_now) order by since, issue_number limit 5) n), '[]'::jsonb),
    'stops', coalesce((
      select jsonb_agg(jsonb_build_object('area', s.area, 'url', s.issue_url, 'team', s.team, 'since', s.since,
                                          'working', s.lane in ('doing', 'review')) order by s.since, s.area)
      from stops s), '[]'::jsonb),
    'checks', (
      select jsonb_agg(jsonb_build_object('area', w.area, 'checked_at', k.checked_at,
               'state', case when exists (select 1 from stops s where s.area = w.area) then 'stopped'
                             when k.checked_at > p_now - w.every then 'ok' else 'unknown' end) order by w.ord)
      from (values (1, 'site', interval '36 hours'), (2, 'search', interval '36 hours'), (3, 'login', interval '36 hours'),
                   (4, 'mail', interval '9 days'), (5, 'intake', interval '36 hours')) w(ord, area, every)
      left join public.ops_alarm_check k on k.area = w.area),
    'todo_count', (select count(*) from todos),
    'todos', coalesce((
      select jsonb_agg(jsonb_build_object('title', d.title, 'url', d.issue_url, 'team', d.team,
                                          'days', floor(extract(epoch from (p_now - d.created_at)) / 86400)::int,
                                          'working', d.lane in ('doing', 'review')) order by d.rank, d.created_at, d.issue_number)
      from (select * from todos order by rank, created_at, issue_number limit 100) d), '[]'::jsonb))
$$;

revoke all on function public.ops_alarm_checks(jsonb, timestamptz) from public, anon, authenticated;
grant execute on function public.ops_alarm_checks(jsonb, timestamptz) to service_role;
revoke all on function public.ops_alarm_neglect_scan(timestamptz) from public, anon, authenticated;
revoke all on function private.ops_alarm_summary(timestamptz) from public, anon, authenticated;
grant execute on function public.ops_alarm_neglect_scan(timestamptz) to service_role;

-- 이미 생긴 중복 업무를 완료로(원래 업무는 그대로)
update public.ops_task set lane = 'done', done_at = coalesce(done_at, now()), updated_at = now()
 where lane <> 'done' and id in (select neglect_task_id from public.ops_alarm where neglect_task_id is not null);
