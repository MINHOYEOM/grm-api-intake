# 조항 알림 시범(1단계) — Brevo `CLAUSE_WATCH` 켜기

조항 상세 페이지(`/clauses/…/`·`/en/clauses/…/`) 가운데 시범 조항(`web/data/clause_watch_pilot.json`)의
지적 뒤 구독 칸을 "이 조항에 새 지적이 생기면 알려드립니다" 상자로 바꾼다. 제출은 종전 구독 칸과 같은
Brevo 호스팅 폼(sibforms)·같은 확인 메일이고, 숨은 칸 `CLAUSE_WATCH` 에 조항 키(예: `eu-gmp/annex1/9-30`)만 더 싣는다.

- 기본 꺼짐: repo var `GRM_CLAUSE_WATCH` 가 `1` 일 때만 상자가 나간다. 꺼져 있으면 페이지는 종전과 같다.
- 코드 입력 창구(`GRM_NEWSLETTER_SUBSCRIBE_URL`, 지금 라이브 경로)를 켠 빌드에서도 상자는 같다. 이 경로는 숨은 칸 대신
  신청 slot 을 `clause-watch` 로 보낸다. 창구는 이미 slot·가입 경로를 `newsletter_signup_challenge` 에, 가입 경로를 Brevo
  `SIGNUP_PATH` 에 남기므로 어느 조항인지는 `SIGNUP_PATH = /clauses/<조항>/`(또는 `/en/clauses/…`)로 고른다.
  확정 때 `newsletter-subscribe` 함수가 slot `clause-watch` 신청이면 Brevo `CLAUSE_WATCH` 에 조항 키를 싣는다
  (Brevo 에 그 속성이 없으면 속성 없이 등록 — 구독은 막히지 않는다).
- 한계: Brevo 속성은 덮어쓰기라 사람당 조항 1개(마지막에 신청한 조항). 여러 조항 누적은 다음 단계.
- 상자의 약속: "이 조항을 인용한 새 지적이 공개되면, 그 주에 알림 메일을 한 통"(직접 인용만 — 같은 주제 분류는 쓰지 않는다).
  실행은 `clause_watch_notify_service.py`(주 1회 `grm-clause-watch-notify.yml`, 월 11:40 KST)가 한다.

## 사람이 할 일(순서대로)

지금 라이브는 코드 입력 창구 경로다. 1번(속성)은 필수, 2번(sibforms 폼 필드)은 sibforms 로 되돌릴 때를 위한 준비다.

1. Brevo → Contacts → Settings → Contact attributes 에서 **`CLAUSE_WATCH`(Text)** 를 만든다.
2. 한국어·영문 구독 폼(sibforms 두 개) 각각에 `CLAUSE_WATCH` 를 **숨은 필드**로 연결하고 저장한다
   (`SIGNUP_PATH` 를 연결한 방식과 같다 — docs/ops_brevo_signup_path_attributes.md).
3. GitHub → Settings → Secrets and variables → Actions → Variables 에 `GRM_CLAUSE_WATCH` = `1`.
4. 배포 후 **본인 시험용 이메일 1개**로 시범 조항 한 곳에서 브라우저로 제출하고, Brevo 연락처의 `CLAUSE_WATCH`
   값이 그 조항 키인지 본다(curl 제출은 성공처럼 보이고 저장되지 않는 사례가 있다). 영문 페이지에서 한 번 더.
5. 가입 자체가 막히면 즉시 `GRM_CLAUSE_WATCH` 를 지운다.

## 알림 발송 켜기(기본 꺼짐 — dry-run)

1. SQL 에디터로 `web/migrations/193_clause_watch_notified.sql` 적용(보낸 지적 기록 표 — 같은 지적 재발송 방지).
2. Actions → GRM Clause Watch Notify → Run workflow(dry_run=true). 리포트에서 조항별 `new`(새 지적 수)·
   `recipients`·`would_send`(보낼 메일 수)를 본다. 기록 표가 없으면 `ledger_error` 가 찍힌다.
3. 대표 확인 후 repo var `GRM_CLAUSE_WATCH_SEND` = `1`. 그다음 월요일 크론부터 실발송한다
   (수동 실행도 dry_run=false 를 골라야 실발송). 끄려면 변수를 지운다.
- 메일에는 업체명·기관·공개일·문서 링크만(지적 본문 없음), 1통에 최대 5건 + 나머지 건수.
- 트랜잭션 메일이라 메일 안에 원클릭 수신거부 링크가 없다 — 회신으로 알림 해제, 주간 메일 링크로 전체 해지를 안내한다.
  회신이 오면 그 연락처의 `CLAUSE_WATCH` 를 비운다(Brevo 연락처 화면).

시범 조항은 "직접 인용이 꾸준히 들어오는 조항"에서 고른다 — 최근 12주 `findings_docs.json` 직접 인용(조항 페이지와 같은 판정)이
3건 이상·서로 다른 2주 이상인 조항을 방문 순으로. 기준값은 목록 파일 머리에 있다. 인용이 없는 조항은 시험이 막는다.
시범 조항 목록을 바꾸려면 `web/data/clause_watch_pilot.json` 의 `hrefs` 만 고친다(최대 20개, `clauses/<기관>/<문서>/<조항>/` 꼴).
