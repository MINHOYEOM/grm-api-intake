# 조항 알림 시범(1단계) — Brevo `CLAUSE_WATCH` 켜기

조항 상세 페이지(`/clauses/…/`·`/en/clauses/…/`) 가운데 시범 조항(`web/data/clause_watch_pilot.json`)의
지적 뒤 구독 칸을 "이 조항에 새 지적이 생기면 알려드립니다" 상자로 바꾼다. 제출은 종전 구독 칸과 같은
Brevo 호스팅 폼(sibforms)·같은 확인 메일이고, 숨은 칸 `CLAUSE_WATCH` 에 조항 키(예: `eu-gmp/annex1/9-30`)만 더 싣는다.

- 기본 꺼짐: repo var `GRM_CLAUSE_WATCH` 가 `1` 일 때만 상자가 나간다. 꺼져 있으면 페이지는 종전과 같다.
- 코드 입력 창구(`GRM_NEWSLETTER_SUBSCRIBE_URL`, 지금 라이브 경로)를 켠 빌드에서도 상자는 같다. 이 경로는 숨은 칸 대신
  신청 slot 을 `clause-watch` 로 보낸다. 창구는 이미 slot·가입 경로를 `newsletter_signup_challenge` 에, 가입 경로를 Brevo
  `SIGNUP_PATH` 에 남기므로 어느 조항인지는 `SIGNUP_PATH = /clauses/<조항>/`(또는 `/en/clauses/…`)로 고른다.
  이 경로에서 Brevo `CLAUSE_WATCH` 까지 채우려면 `newsletter-subscribe` 함수 수정이 필요하다(2단계).
- 한계: sibforms 는 속성을 덮어쓴다 — 사람당 조항 1개. 여러 조항 누적·알림 발송 자동화는 2단계.

## 사람이 할 일(순서대로)

지금 라이브는 코드 입력 창구 경로라 1·2번은 sibforms 로 되돌릴 때를 위한 준비다. 시범을 켜는 데 꼭 필요한 것은 3번이다.

1. Brevo → Contacts → Settings → Contact attributes 에서 **`CLAUSE_WATCH`(Text)** 를 만든다.
2. 한국어·영문 구독 폼(sibforms 두 개) 각각에 `CLAUSE_WATCH` 를 **숨은 필드**로 연결하고 저장한다
   (`SIGNUP_PATH` 를 연결한 방식과 같다 — docs/ops_brevo_signup_path_attributes.md).
3. GitHub → Settings → Secrets and variables → Actions → Variables 에 `GRM_CLAUSE_WATCH` = `1`.
4. 배포 후 **본인 시험용 이메일 1개**로 시범 조항 한 곳에서 브라우저로 제출하고, Brevo 연락처의 `CLAUSE_WATCH`
   값이 그 조항 키인지 본다(curl 제출은 성공처럼 보이고 저장되지 않는 사례가 있다). 영문 페이지에서 한 번 더.
5. 가입 자체가 막히면 즉시 `GRM_CLAUSE_WATCH` 를 지운다.

시범 조항 목록을 바꾸려면 `web/data/clause_watch_pilot.json` 의 `hrefs` 만 고친다(최대 20개, `clauses/<기관>/<문서>/<조항>/` 꼴).
