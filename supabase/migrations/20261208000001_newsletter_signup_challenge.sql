-- 뉴스레터 구독 접수 창구(Edge Function newsletter-subscribe)의 확인 코드 장부.
--
-- 왜: 구독을 Brevo 호스팅 공개 가입 주소로 직접 받으면 누구나 그 주소로 남의 이메일을 보낼 수 있고,
-- 확인 메일 링크는 기업·대학 메일 보안 스캐너가 대신 열어 '확인 완료'가 되어 버린다.
-- 그래서 사이트 자체 접수 창구가 메일로 숫자 코드를 보내고, 사람이 사이트에 그 코드를 입력해야 확정한다.
--
-- 이 테이블에는 이메일도 접속지(IP)도 원문으로 두지 않는다 — 둘 다 서버 비밀값(pepper)으로 만든 HMAC 해시,
-- 코드도 해시뿐이다. 같은 이메일·같은 접속지의 요청 횟수 제한과 코드 시도 횟수 제한이 이 테이블 한 곳으로 돈다.
-- RLS 를 켜고 정책을 만들지 않는다 — anon·authenticated 는 읽기도 쓰기도 못 하고 service_role(Edge Function)만 쓴다.

create table if not exists public.newsletter_signup_challenge (
  id uuid primary key,
  email_hash text not null,
  ip_hash text not null,
  code_hash text not null,
  lang text not null check (lang in ('ko', 'en')),
  signup_path text not null default '/',
  attempts smallint not null default 0 check (attempts >= 0),
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  consumed_at timestamptz
);

create index if not exists newsletter_signup_challenge_email_idx
  on public.newsletter_signup_challenge (email_hash, created_at desc);
create index if not exists newsletter_signup_challenge_ip_idx
  on public.newsletter_signup_challenge (ip_hash, created_at desc);
create index if not exists newsletter_signup_challenge_created_idx
  on public.newsletter_signup_challenge (created_at);

alter table public.newsletter_signup_challenge enable row level security;

revoke all on public.newsletter_signup_challenge from public;
revoke all on public.newsletter_signup_challenge from anon;
revoke all on public.newsletter_signup_challenge from authenticated;
grant all on public.newsletter_signup_challenge to service_role;

-- 코드 시도 횟수를 원자적으로 올린다(동시에 여러 번 찍어 보는 요청이 한도를 넘지 못하게).
-- 이미 쓴 코드이거나 한도에 닿았으면 null.
create or replace function public.newsletter_signup_bump_attempt(p_id uuid, p_max integer)
returns integer
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_attempts integer;
begin
  update public.newsletter_signup_challenge
     set attempts = attempts + 1
   where id = p_id
     and consumed_at is null
     and attempts < p_max
  returning attempts into v_attempts;
  return v_attempts;
end;
$$;

revoke all on function public.newsletter_signup_bump_attempt(uuid, integer) from public;
revoke all on function public.newsletter_signup_bump_attempt(uuid, integer) from anon;
revoke all on function public.newsletter_signup_bump_attempt(uuid, integer) from authenticated;
grant execute on function public.newsletter_signup_bump_attempt(uuid, integer) to service_role;
