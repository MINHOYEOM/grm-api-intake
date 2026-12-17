-- 190: 구독 확정 한 번에 — 메일 '구독 확정' 링크 · 칸 이름 · 확정 경로 (2026-12-15)
--
-- 계기: 12-08 코드 확인 방식 뒤 코드 요청 중 확정되지 않은 것은 전부 코드 입력 0회였다(코드를 틀린 게 아니라
-- 넣으러 돌아오지 않았다). 메일에 '구독 확정' 버튼 링크를 함께 싣고, 유효 시간을 24시간으로 늘린다.
-- 링크를 여는 것(GET)만으로는 확정되지 않는다 — 사이트 확정 화면의 버튼이 POST 를 보내야 한다
-- (메일 보안 스캐너가 링크를 미리 열어 남의 주소가 구독되던 문제를 다시 열지 않는다).
--
-- 열(전부 가산·NULL 허용 — 적용 전 행·적용 전 함수와 함께 돈다)
--   link_hash   링크 토큰(32바이트 난수)의 HMAC. 토큰 원문은 저장하지 않는다. 한 번 쓰면 consumed_at 이 찬다.
--   email_enc   확정 때 Brevo 에 넣을 주소의 암호문(AES-GCM, 함수 비밀값에서 파생한 키). 원문 아님.
--               확정되면 함수가 지우고, 만료된 행은 다음 신청 때 함수가 지운다.
--   slot        어느 구독 칸에서 신청했나(band · cta · inline-top · inline-after-findings · home-band …)
--   confirm_via 어느 길로 확정했나('code' | 'link')
--
-- ★적용 순서: 이 파일 먼저 → 그 뒤 함수 배포. 함수는 새 열이 없으면 옛 열만으로 저장하고 코드만 보내므로
--   순서가 어긋나도 신청은 끊기지 않는다(다만 그동안 메일에 링크가 없다).
-- ★RLS·권한 불변: 표는 이미 RLS 켜짐·정책 없음·anon/authenticated 권한 없음(service_role 만).

alter table public.newsletter_signup_challenge
  add column if not exists link_hash text,
  add column if not exists email_enc text,
  add column if not exists slot text,
  add column if not exists confirm_via text;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'newsletter_signup_challenge_slot_chk') then
    alter table public.newsletter_signup_challenge
      add constraint newsletter_signup_challenge_slot_chk check (slot is null or slot ~ '^[a-z0-9-]{1,24}$');
  end if;
  if not exists (select 1 from pg_constraint where conname = 'newsletter_signup_challenge_via_chk') then
    alter table public.newsletter_signup_challenge
      add constraint newsletter_signup_challenge_via_chk check (confirm_via is null or confirm_via in ('code', 'link'));
  end if;
end $$;

create unique index if not exists newsletter_signup_challenge_link_idx
  on public.newsletter_signup_challenge (link_hash) where link_hash is not null;

comment on column public.newsletter_signup_challenge.link_hash is
  '메일 구독 확정 링크 토큰의 HMAC(원문 없음). 확정 화면 버튼(POST confirm_link)으로만 쓴다.';
comment on column public.newsletter_signup_challenge.email_enc is
  'Brevo 등록용 주소 암호문(AES-GCM). 확정·만료 뒤 NULL.';
comment on column public.newsletter_signup_challenge.slot is
  '신청한 구독 칸 이름(band·cta·inline-top·inline-after-findings·home-band 등). NULL=모름(190 이전·옛 화면).';
comment on column public.newsletter_signup_challenge.confirm_via is
  '확정 경로: code(코드 입력) | link(메일 링크 → 확정 화면 버튼). NULL=미확정 또는 190 이전.';

-- 권한은 표 단위로 이미 닫혀 있다 — 새 열에도 그대로 적용된다(다시 한 번 명시).
revoke all on public.newsletter_signup_challenge from anon;
revoke all on public.newsletter_signup_challenge from authenticated;
