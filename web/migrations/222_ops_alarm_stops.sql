-- ============================================================================
-- 222_ops_alarm_stops.sql — 운영 센터 첫 화면: 멈춘 서비스만 빨간 띠, 나머지는 할 일 (131 후속)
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
--     todos  = 멈춤이 아닌 열린 이슈 중 업무가 끝나지 않은 것(오래된 순 30건).
--   한 번 실행: 이미 생긴 '방치 경보' 업무를 완료로 옮긴다. 원래 업무와 이슈는 그대로다. 지우지 않는다.
--
-- 권한: 131 과 같다(create or replace 는 권한을 유지하지만 다시 적는다). ops_home·표·정책은 건드리지 않는다.
-- 적용: 131 다음. 131 을 다시 실행하면 두 함수가 옛 판으로 돌아가므로 이 파일을 다시 실행한다.
--   화면은 이 파일 적용 전에도 깨지지 않는다(새 키가 없으면 빨간 띠를 그리지 않는다).
-- 적용 후 확인: select private.ops_alarm_summary(now());  -- stops · todos · todo_count 가 보인다
--   select count(*) from public.ops_task t join public.ops_alarm a on a.neglect_task_id = t.id where t.lane <> 'done';  -- 0
-- 되돌리기: 131 의 두 함수 정의를 다시 실행한다.
-- ============================================================================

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
    select * from a where lane <> 'done' and not exists (select 1 from unnest(a.labels) l where l like 'stop:%')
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
    'todo_count', (select count(*) from todos),
    'todos', coalesce((
      select jsonb_agg(jsonb_build_object('title', d.title, 'url', d.issue_url, 'team', d.team,
                                          'days', floor(extract(epoch from (p_now - d.created_at)) / 86400)::int,
                                          'working', d.lane in ('doing', 'review')) order by d.created_at, d.issue_number)
      from (select * from todos order by created_at, issue_number limit 30) d), '[]'::jsonb))
$$;

revoke all on function public.ops_alarm_neglect_scan(timestamptz) from public, anon, authenticated;
revoke all on function private.ops_alarm_summary(timestamptz) from public, anon, authenticated;
grant execute on function public.ops_alarm_neglect_scan(timestamptz) to service_role;

-- 이미 생긴 중복 업무를 완료로(원래 업무는 그대로)
update public.ops_task set lane = 'done', done_at = coalesce(done_at, now()), updated_at = now()
 where lane <> 'done' and id in (select neglect_task_id from public.ops_alarm where neglect_task_id is not null);
