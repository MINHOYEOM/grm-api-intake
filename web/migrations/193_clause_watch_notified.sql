-- 193: 조항 알림 시범 — 보낸 지적 기록 (2026-12-22)
--
-- clause_watch_notify_service.py 가 조항(clause_key)마다 알림 메일에 담은 지적(finding_id)을 남긴다.
-- 같은 조항의 같은 지적은 다시 보내지 않는다(재실행·중복 크론 안전). 이메일·수신자는 저장하지 않는다.
--
-- ★적용: 사람이 SQL 에디터로(web/migrations 채널 — 머지만으로는 적용되지 않는다).
--   적용 전에는 발송기가 기록을 읽지 못해 dry-run 리포트에 ledger_error 로 남고, 실발송은 멈춘다.
-- ★RLS 켜짐·정책 없음·anon/authenticated 권한 없음(service_role 만 읽고 쓴다).

create table if not exists public.clause_watch_notified (
  clause_key  text not null check (clause_key ~ '^[a-z0-9-]+/[a-z0-9-]+/[a-z0-9-]+$'),
  finding_id  text not null check (length(finding_id) between 1 and 80),
  notified_at timestamptz not null default now(),
  primary key (clause_key, finding_id)
);

alter table public.clause_watch_notified enable row level security;
revoke all on public.clause_watch_notified from public;
revoke all on public.clause_watch_notified from anon;
revoke all on public.clause_watch_notified from authenticated;

comment on table public.clause_watch_notified is
  '조항 알림 시범: 조항별로 알림에 담아 보낸 지적 id (중복 발송 방지). 수신자 정보 없음.';
