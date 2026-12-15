# 뉴스레터 구독 접수 창구 전환 (newsletter-subscribe)

## 무엇이 바뀌나
구독 폼이 Brevo 호스팅 공개 가입 주소로 직접 POST 되던 것을, 사이트 자체 접수 창구(Supabase Edge Function)로 바꾼다.
사람이 확인해야 구독이 확정된다 — 메일로 받은 6자리 숫자 코드를 사이트에 입력하거나, 메일의 '구독 확정' 링크로 간
확정 화면(`/subscribe/confirm/`)에서 버튼을 누른다. 링크를 여는 것만으로는 확정되지 않는다(화면이 버튼 전에는 아무것도
보내지 않고, 함수는 POST 만 받는다) — 메일 보안 스캐너의 미리 열기로는 구독되지 않는다.

## 구독 확정 한 번에 (2026-12-15)
- 코드·링크 유효 24시간(전 15분). 링크 토큰은 32바이트 난수, HMAC 만 저장, 한 번만.
- 신청 응답에 요청 번호(pid)가 온다. 사이트는 코드 대기 상태(pid·가린 주소·언어·만료)를 브라우저에 기억해
  다른 화면·재방문에서도 구독 칸이 코드 입력으로 열린다. 이메일 원문은 브라우저에 저장하지 않는다.
- 이메일은 확정 때 Brevo 에 넣기 위해 행에 암호문(`email_enc`, pepper 파생 키 AES-GCM)으로 두고, 확정·만료 뒤 지운다.
- `slot`(신청한 칸)·`confirm_via`(code|link) 를 남긴다 — `web/migrations/190_newsletter_signup_link_confirm.sql`.
- 적용 순서: 190 SQL 먼저 → 함수 배포 → 사이트 배포. 함수는 190 이 없으면 옛 열만으로 저장하고 코드만 보낸다(신청이 끊기지 않음).

## 전환 순서
1. 마이그레이션 적용 — `supabase/migrations/20261208000001_newsletter_signup_challenge.sql`
   (원격 이력에 수동 적용분이 있으면 배포 워크플로의 `db push` 가 건너뛰므로 SQL 에디터로 직접 적용한다.)
2. 함수 배포 — 머지 후 `GRM Admin Backend Deploy` 가 `newsletter-subscribe` 를 배포한다(수동: workflow_dispatch).
3. 시크릿 확인 — 아래 목록. 필수가 비면 함수가 `server_not_configured` 로 답한다.
4. 사이트 변수 — repo var `GRM_NEWSLETTER_SUBSCRIBE_URL` = `https://<프로젝트>.supabase.co/functions/v1/newsletter-subscribe`
   (선택: `GRM_TURNSTILE_SITE_KEY`). 이 변수를 넣은 뒤 사이트를 다시 배포하면 구독 칸 전부가 창구로 바뀐다.
   변수를 비우면 즉시 종전 sibforms 경로로 돌아간다(되돌리기 스위치).
5. 확인 후 옛 Brevo 호스팅 폼 비활성(공개 주소 차단) — 4 가 라이브에서 검증된 다음에.

## 시크릿·환경변수
Edge Function 시크릿(필수): `SUPABASE_URL` · `SUPABASE_SERVICE_ROLE_KEY` · `BREVO_API_KEY`(또는 `NEWSLETTER_API_KEY`) ·
`BREVO_LIST_ID`(또는 `GRM_NEWSLETTER_LIST_ID`) · `GRM_NEWSLETTER_LIST_ID_EN` · `GRM_NEWSLETTER_SENDER_EMAIL`
(배포 워크플로가 repo var `GRM_NEWSLETTER_SENDER_EMAIL`·`GRM_NEWSLETTER_LIST_ID(_EN)` 을 시크릿으로 올린다).
선택: `TURNSTILE_SECRET_KEY`(repo secret → 워크플로가 올림, 없으면 사람 확인 단계만 건너뜀) ·
`GRM_NEWSLETTER_SENDER_NAME` · `GRM_SUBSCRIBE_PEPPER`(없으면 서비스 키로 대신) · `GRM_SUBSCRIBE_DAILY_CAP`(기본 150).

사이트 빌드 변수: `GRM_NEWSLETTER_SUBSCRIBE_URL` · `GRM_TURNSTILE_SITE_KEY`(공개 값).

## 규칙
- 코드·링크 24시간 만료·코드당 5회 시도 · 같은 이메일 45초 간격·시간당 5회 · 같은 접속지 시간당 20회 · 하루 총량 150(Brevo 거래 메일 무료 한도 보호).
- 이메일·접속지는 HMAC 해시로만 저장, 응답·로그에 이메일 없음.
- 수신거부(emailBlacklisted) 연락처에는 코드를 보내지 않고 되살리지 않는다.
- 확정 시 KO/EN 리스트에 upsert, `SIGNUP_PATH`·`SIGNUP_LANG` 를 채운다(`is_suspect_contact` 가 빈칸을 의심으로 본다).
