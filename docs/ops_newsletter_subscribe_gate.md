# 뉴스레터 구독 접수 창구 전환 (newsletter-subscribe)

## 무엇이 바뀌나
구독 폼이 Brevo 호스팅 공개 가입 주소로 직접 POST 되던 것을, 사이트 자체 접수 창구(Supabase Edge Function)로 바꾼다.
사람이 확인해야 구독이 확정된다 — 메일로 받은 6자리 숫자 코드를 사이트에 입력하거나, 메일의 '구독 확정' 링크로 간
확정 화면(`/subscribe/confirm/`)으로 간다. 그 브라우저에서 직접 신청했으면(24시간 안의 코드 대기 기억이 있으면) 화면이
열리자마자 확정된다 — 링크 한 번. 기억이 없는 브라우저(메일 보안 스캐너·다른 기기)는 버튼을 눌러야 하고, 함수는 POST 만
받는다 — 스캐너의 미리 열기로는 남의 주소가 구독되지 않는다.

## 구독 확정 한 번에 (2026-12-15)
- 코드·링크 유효 24시간(전 15분). 링크 토큰은 32바이트 난수, HMAC 만 저장, 한 번만.
- 신청 응답에 요청 번호(pid)가 온다. 사이트는 코드 대기 상태(pid·가린 주소·언어·만료)를 브라우저에 기억해
  다른 화면·재방문에서도 구독 칸이 코드 입력으로 열린다. 이메일 원문은 브라우저에 저장하지 않는다.
- 이메일은 확정 때 Brevo 에 넣기 위해 행에 암호문(`email_enc`, pepper 파생 키 AES-GCM)으로 두고, 확정·만료 뒤 지운다.
- `slot`(신청한 칸)·`confirm_via`(code|link) 를 남긴다 — `web/migrations/190_newsletter_signup_link_confirm.sql`.

## 메일 앱 갔다 오기·매일 감시 (2026-12-17)
- 코드 대기 기억은 localStorage 에, 막힌 브라우저는 sessionStorage 에 둔다. 신청 화면 주소도 기억해 그 화면으로 돌아오면
  코드 칸을 화면 가운데로 보인다. 캐시 복귀(pageshow)·다른 탭 확정(storage)도 칸 상태를 맞춘다.
- `completeness_daily.py` ⑤ 가 매일 최근 48시간 신청을 읽어(세 칸·행 상한) 24시간 지나도 안 끝난 확인(2건 이상·50% 이상),
  같은 주소가 코드를 두 번 이상 받고도 못 끝낸 경우를 '사람 필요'로 일보 이슈에 올린다. 기준 근거는 모듈 머리말.
- 적용 순서: 190 SQL 먼저 → 함수 배포 → 사이트 배포. 함수는 190 이 없으면 옛 열만으로 저장하고 코드만 보낸다(신청이 끊기지 않음).

## 되돌아온 확인 메일 안내 (2026-12-23)
- `{"action":"status","pid":…}` 는 `{ok:true, bounced:true|false}` 만 답한다. 신청 뒤 15분 안의 행에만 Brevo 발송 기록을 본다.
  모르는 번호·15분 지난 번호·수신거부 주소는 모두 `false` 다 — 주소가 있는지 알아내는 데 쓸 수 없다. 이메일은 받지 않는다.
- 사이트는 신청 10·30·90초 뒤와, 15분 안에 코드 대기 화면으로 돌아왔을 때 묻는다. 되돌아왔으면 이메일 칸으로 돌려보내고
  주소 확인을 안내한다. 조회 실패·옛 함수(`bad_request`)면 아무 일도 하지 않아 배포 순서에 매이지 않는다.

## 확정 링크를 다시 누르거나 늦게 누른 사람 (2026-12-25)
- 이미 확정에 쓴 링크에는 `{ok:true, status:"already"}` 로 답한다(등록·발송 없음). 전에는 만료와 같은 답이라 다시 신청하라고 안내했다.
- 만료된 링크로 온 사람에게는 확정 화면이 '다시 신청하기' 버튼을 보인다. 영문 메일(`l=en`)로 온 사람은 영문 확정 화면(`/en/subscribe/confirm/`)으로 넘어간다.
- 링크·코드는 24시간 그대로다 — 개인정보 처리방침이 확인 전 이메일을 24시간 뒤 지운다고 밝힌다. 늘리려면 처리방침부터 고친다.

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
