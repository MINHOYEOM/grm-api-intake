# GRM 운영 Runbook (v1.0)

> 목적: 운영자 1인 의존(Bus factor 1) 완화. 키·시크릿 관리, 정기 점검, 장애 대응,
> 데이터 누적 관리(아카이브 정책)를 한 문서로 정리해 백업 운영자가 이 문서만으로
> 시스템을 이어받을 수 있게 한다.
> 위치: `docs/ops_runbook.md` · 시스템 구조는 `GRM_SYSTEM.md` 가 기준 (이 문서는 운영 절차만).

---

## 1. 자격증명(Secrets) 인벤토리 · 로테이션

저장 위치: GitHub repo `MINHOYEOM/grm-api-intake` → Settings → Secrets and variables → Actions.
로컬 `.env` 는 개발용이며 git 비추적.

| Secret | 용도 | 발급처 | 만료/특이사항 | 로테이션 절차 |
|---|---|---|---|---|
| `NOTION_TOKEN` | Intake DB 적재 + handoff 생성 | notion.so/my-integrations (internal integration) | 명시 만료 없음. 단 integration 권한 회수·워크스페이스 이전 시 무효 | 새 토큰 발급 → 두 DB(Intake·Weekly Brief 부모 페이지)에 integration 연결 확인 → Secret 교체 → workflow_dispatch dry-run 으로 적재 확인 |
| `NOTION_DATABASE_ID` | Intake DB 식별 | 고정값 `7784c71f…` | DB 이동/재생성 시만 변경 | 변경 시 GRM_SYSTEM §2.2 도 갱신 |
| `DATA_GO_KR_SERVICE_KEY` | 식약처 회수(15059114)·행정처분(15058457)·GMP 적합판정(15097207)·안전성서한(15059182), 법제처 국가법령정보(15000115) API | data.go.kr 마이페이지 | **활용신청 기간 만료 있음** — 만료 시 401/403 | data.go.kr 로그인 → 활용 연장/재신청 → 키 동일하면 조치 불요, 재발급 시 Secret 교체 |
| `DATA_GO_KR_KEY` | 법제처 ogLmPp (현재 `ENABLE_MOLEG_API=false`) | data.go.kr | 비활성 — 만료돼도 운영 영향 없음 | 활성화 시점에 재확인 |
| `LAW_GO_KR_OC` | law.go.kr DRF 고시/행정규칙 본문 enrich | law.go.kr 국가법령정보센터 Open API | 선택. 미설정 시 법제처 목록 수집만 수행 | OC 등록/재발급 → Secret 교체 → `ENABLE_MFDS_LAW=true` dry-run |
| `MFDS_HTTP_PROXY` | MFDS/nedrug/law.go.kr KR-egress 프록시 | 운영자가 구성한 KR proxy/runner | 선택. 잘못된 프록시는 잔여 3종만 실패해야 함 | `probe_mfds_egress.py` 3종 HTTP 200 확인 후 Secret 교체 |
| `OPENFDA_API_KEY` | OpenFDA rate limit 상향(선택) | open.fda.gov | 없어도 동작(쿼터 축소) | 만료 시 무키 운영 가능 |
| `BRAVE_API_KEY` | Brave 보조검색 (현재 `ENABLE_SEARCH=false`) | brave.com/search/api | 비활성 | 활성화 시점에 재확인 |
| `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` | 웹 배포 (`grm-web-deploy.yml` → Cloudflare Pages) | dash.cloudflare.com → API Tokens (Pages 편집 최소 스코프) | 토큰 만료 설정 가능. **미설정 시 배포 스킵**(빌드·아티팩트만, 비차단) | 새 토큰 발급(최소 스코프) → Secret 교체 → `web/**` push 로 preview 배포 확인 |
| `NEWSLETTER_API_KEY` | 뉴스레터 발송 (Brevo Campaigns API v3 `api-key`, `grm-newsletter-send.yml` 전용) | brevo.com → SMTP & API → API Keys (v3) | **생성 2026-06-30 · 만료 2027-06-30**(Brevo 설정). 값 미기재(Secret UI 전용). **노출 시 즉시 폐기·재발급**(채팅 노출 이력 — MINO 판단 재발급 보류). 미설정 시 발송 불가(게이트는 PASS·발송만 스킵) | Brevo 에서 폐기·재생성 → GitHub Secret 값만 교체(코드 무변경) → `grm-newsletter-send.yml` `mode=test` 로 테스트 발송 확인 → 구 키 폐기 |
| `ADMIN_GITHUB_ACTIONS_TOKEN` | PAT — 기본 `GITHUB_TOKEN` 이 만든 이벤트는 후속 워크플로를 재귀적으로 못 깨우므로(GitHub 공식 제약), 머지/쓰기 뒤 다른 워크플로 트리거가 필요한 곳이 이걸 쓴다: `grm-stranded-batch-pr`(PR 자동 머지) · `grm-admin-backend-deploy` · `grm-delta-bridge` · `grm-fda-inspections-backfill` · `grm-findings-docs` · `grm-findings-facets` · `grm-findings-refresh-bundle` · `grm-glossary-cases` · `grm-library-staging` · `grm-web-publish` | GitHub 개인 액세스 토큰(PAT) — Settings → Developer settings → Personal access tokens | 확인 필요(정확한 스코프·만료 설정은 워크플로 주석에 없음) | 새 PAT 재발급 → Secret 교체 → `grm-stranded-batch-pr.yml` 을 `dry_run=true` 로 dispatch 해 "ADMIN_GITHUB_ACTIONS_TOKEN 확인됨" 로그 확인 |
| `SUPABASE_ACCESS_TOKEN` | Supabase CLI 관리 API 인증(`supabase link`) — `grm-admin-backend-deploy.yml`(마이그레이션 배포) · `grm-db-backup.yml`(주간 백업) | supabase.com → Account → Access Tokens | 확인 필요(수동 폐기 전까지 유효로 추정) | Supabase 대시보드에서 재발급 → Secret 교체 → `grm-db-backup.yml` dispatch 로 `supabase link` 성공 확인 |
| `SUPABASE_DB_PASSWORD` | Postgres 직접 연결 비밀번호(`supabase link --password`/`db dump`) — `grm-admin-backend-deploy.yml` · `grm-db-backup.yml` | Supabase 프로젝트 Settings → Database → 비밀번호 재설정 | 명시 만료 없음(수동 변경 전까지 유효) | Supabase 대시보드에서 DB 비밀번호 재설정(**기존 연결 전부 끊김 주의**) → Secret 교체 → `grm-db-backup.yml` dispatch 로 dump 성공 확인 |
| `SUPABASE_SERVICE_ROLE_KEY` | PostgREST service-role 인증 — findings/raw_signals 적재·번역 반영 등 20개 이상 워크플로 공용(`grm-intake.yml` 포함) | Supabase 프로젝트 Settings → API → service_role key | 명시 만료 없음. **재발급 시 이전 키 즉시 무효화**(전 워크플로 동시 영향) | Supabase 대시보드에서 키 재발급 → Secret 교체 → `grm-intake.yml` dry-run 으로 적재 확인 → 나머지 사용 워크플로 순차 확인 |
| `CLOUDFLARE_ANALYTICS_TOKEN` | Cloudflare Web Analytics(RUM) 읽기 — `grm-rum-analytics.yml` | dash.cloudflare.com → API Tokens(Account Analytics Read 전용 스코프로 신규 발급, 워크플로 주석) | 확인 필요 | Cloudflare 에서 Account Analytics Read 스코프로 신규 토큰 발급 → Secret 교체 → `grm-rum-analytics.yml` dispatch 로 수집 확인 |
| `GSC_SERVICE_ACCOUNT_JSON` | Google Search Console API 서비스 계정 키(JSON 전문) — `grm-rum-analytics.yml`(078 GSC 수집) | Google Cloud Console 서비스 계정 키. **서비스 계정 이메일을 GSC 속성 사용자로 추가해야 동작**(`collect_search_console.py` 주석) | 서비스 계정 키 자체는 명시 만료 없음(수동 폐기 전까지) | GCP 콘솔에서 새 키 생성 → GSC 속성에 서비스 계정 이메일 추가/확인 → Secret 값(JSON 전문) 교체 → `grm-rum-analytics.yml` dispatch 로 확인 |
| `FDA_API_USER` / `FDA_DDAPI_KEY` | FDA Data Dashboard API(`inspections_classifications`) 인증 헤더 — `grm-fda-inspections-backfill.yml`(월 1회 GMP 실사등급 자동 갱신 + 수동 dispatch) | FDA Data Dashboard API 계정 등록(이메일+키, GRM_SYSTEM.md §3.4 소스17 상세) | 확인 필요 | FDA Data Dashboard 에서 재발급 → 두 Secret 교체 → `grm-fda-inspections-backfill.yml` 을 `dry_run=true` 로 dispatch 해 DDAPI 응답 확인 |
| `FDA_IRES_KEY` | FDA Enforcement Reports API 키 — **코드에서 읽지 않음(2026-08-12 기준, GRM_SYSTEM.md §5.3)**. 회수 정보는 OpenFDA(소스 2)가 담당하며 이 키는 후보 발급만 돼 있는 상태 | 확인 필요 | 미사용 | 현재 로테이션 불요 — 코드가 이 키를 읽기 시작하는 시점에 재확인 |

만료 의심 신호: 수집 Issue 에 401/403 비일시 오류, 특정 소스만 연속 0건.
점검 우선순위: `DATA_GO_KR_SERVICE_KEY`(만료 존재) > `NOTION_TOKEN`(권한 회수형) > KR-egress 잔여 3종(`MFDS_HTTP_PROXY`/`LAW_GO_KR_OC`) > 나머지. `CLOUDFLARE_*`·`NEWSLETTER_API_KEY` 는 기능 게이트형(스케줄 수집 무영향 — 웹 배포/뉴스레터 발송 시점에만 필요, 발송은 스케줄 자동·무승인 — §2 항목5). 구독자 명단·발송 기록 PII 는 SaaS(Brevo) 소유 — 락인 방지로 명단 주기적 CSV 백업만(bus-factor-1).

## 2. 정기 점검 (주간 5분)

매주 월요일 Routine 후:
1. GitHub Actions → `GRM API Intake (Daily)` 최근 7회가 모두 성공인지 확인. 실패 Issue/`GRM Intake 운영 경고` Issue 열람.
2. Weekly Brief 발행물에 대해 `GRM_Brief_Lint_실행프롬프트.md` 실행 (발행 후 독립 게이트).
3. Intake DB 를 `Run Date (KST)` 내림차순으로 열어 최신 row 가 오늘/어제인지 확인.
4. M2 메타에 "Status 갱신 실패" 또는 "주간 재유입 가드" 기록이 있으면 해당 doc_id 의 Status 를 수동 정리.
5. **뉴스레터 발송** = 월 05:23/06:23/07:23 UTC(14:23/15:23/16:23 KST, 3회차) `GRM Newsletter Send` 스케줄이 최신 호를 자동 발송한다. **승인 게이트는 2026-07-05 커밋 `d92b301`로 제거됐다**(`.github/workflows/grm-newsletter-send.yml` 헤더 참조) — 예약 발송은 무인·무승인이며, 캠페인명(발행일 파생) 키로 멱등(이미 보낸 호는 재발송 0)이다. 새 호가 없으면 조용히 skip — 정상. 수동 테스트 발송은 Actions → `GRM Newsletter Send` → `Run workflow` → `mode=test`(`GRM_NEWSLETTER_TEST_EMAILS` 로만 발송) — `mode=send` 는 실발송이므로 신중히.
6. **HC 실사 주간 재수집** = 매주 일요일 04:23 KST `GRM Health Canada Inspection Deep Backfill` 이 최근 60일 창을 자동 apply(멱등)로 재수집(2026-09-10 신설 — 그 전엔 수동 dispatch 뿐이라 2026-08-10 이후 원장이 얼어붙어 있었다). 스케줄 실패는 이슈 `HC 실사 주간 재수집 실패` 로 뜬다(20h 스로틀, 담당자 배정).
7. **라이브 사이트 합성 점검** = `GRM Site Probe (synthetic, daily)` 가 매일 03:23 UTC(12:23 KST) 방문자 입장에서 페이지 5종·최신 브리프·RPC 지연(anon, 2초 warn/3초 fail)을 잰다. 빨강이면 `사이트 합성 점검 실패` Issue 가 열린다 — Actions 로그 또는 이슈 본문의 실패 점검 행을 확인.

## 3. 장애 대응 빠른 분기

| 증상 | 1차 확인 | 조치 |
|---|---|---|
| 월요일 브리프 미발행 | Routine 실행 여부(수동/예약) | 수동 재실행. handoff 가 이미 CONSUMED 면 그 주는 빈 브리프가 정상(PL-10) |
| handoff 0건/없음 | Actions Job Summary 의 "Routine handoff" 라인 | 수집기 실패면 Issue 확인. Routine 은 WebSearch-only 로 자동 강등되므로 발행 자체는 가능 |
| 특정 소스 연속 0건(4주+) | 해당 collector 의 원 사이트 직접 확인 | 구조 변경이면 collector 수정 트랙 오픈. M2 기록과 대조 |
| Notion 적재 실패 | `NOTION_TOKEN` 권한, DB 연결 | §1 로테이션 절차 |
| data.go.kr 403/401 | 활용신청 만료 | §1 로테이션 절차 |
| MFDS 가이드라인/GMP 실태조사/law.go.kr 본문만 실패 | KR proxy 차단·proxy URL 오류·law.go.kr OC 문제 | `MFDS_HTTP_PROXY` 설정 상태에서 `python probe_mfds_egress.py` 실행. RSS/nedrug/law.go.kr 3종 200 확인 후 `MFDS_RSS_BOARD_MODE=residual` 유지 여부 점검 |
| 중복 카드 발견 | 전주 M2 의 Status 갱신 실패 기록 | PL-10b 가드 동작 여부 확인, 남은 New row Processed 처리 |
| 일일 번역 배치 PR(`chore(findings): 일일 번역 배치 …`)이 초록인데 안 머지됨 / apply 런이 오래 없음 | Actions → `GRM Stranded Batch PR Watchdog` 최근 실행, 열린 `automation-failure` 이슈 | 이 워치독(6시간 주기)이 3시간 넘게 방치된 초록 PR 을 PAT 로 자동 머지한다(머지해야 `grm-findings-translate-apply` push 트리거가 걸린다); 검사 실패·충돌이나 마지막 성공 apply 에 포함되지 않은 outbox 배치의 48시간 잔류는 이슈로만 알린다(적용 끝난 파일이 아카이브 대기로 남은 것은 정상) |

상세 판정 기준(failure/warning)은 GRM_SYSTEM §3.5 운영 모니터링 health check 참조.

## 4. Intake DB 아카이브 정책 (Notion-as-DB 누적 관리)

배경: Notion 을 DB 로 쓰므로 병목은 사용자 수가 아니라 row 누적(쿼리 페이지네이션·rate limit ~3rps)이다.
handoff 조회는 `Run Date 7일 + Status=New` 필터라 직접 영향은 작지만, dedup 조회(최근 30~1095일)와
수동 열람 성능은 누적에 따라 저하된다.

정책(권장 기본값):
- **보존**: `Status=New` row 는 기간 무관 보존(처리 대기 큐).
- **아카이브 대상**: `Status=Processed/Skipped` 이고 `Run Date` 가 **180일 경과**한 row.
  단 ICH·WHO 스냅샷 소스는 장기 dedup(1095일)이 row 존재를 전제로 하므로 **아카이브 제외**.
- **방법**: 분기 1회(1/4/7/10월 첫째 주) Notion 에서 해당 row 를 Archive (Notion archive 는 복구 가능).
  Raw payload 는 row 본문에 있으므로 아카이브해도 Notion 휴지통/복구 범위에서 보존된다.
- **Error/Needs Review row**: 아카이브 전에 반드시 수동 확인 후 처리.
- 자동화가 필요해지면 collector 에 maintenance 플래그(예: `ARCHIVE_PROCESSED_DAYS=180`)로 구현 — 별도 트랙.

## 5. 백업 운영자 인수인계 체크리스트

- [ ] GitHub repo `MINHOYEOM/grm-api-intake` collaborator 권한 (Actions·Secrets 접근)
- [ ] Notion `Global Regulatory Monitor` 부모 페이지 + 두 DB 편집 권한, integration 소유 확인
- [ ] data.go.kr 계정 또는 키 공유 방식 합의 (활용신청 명의 확인)
- [ ] `GRM_SYSTEM.md` §2(구성)·§3(흐름) 정독, 이 runbook §2 주간 점검 1회 동행 수행
- [ ] Routine 실행 방법 숙지: `docs/prompts/GRM_Prompt_v15.7.md` 를 새 채팅에 붙여넣어 실행
- [ ] Brief Lint 실행 방법 숙지: `docs/prompts/GRM_Brief_Lint_실행프롬프트.md`

## 6. DB 백업·복원 (2026-09-10 신설)

- **무엇이**: `.github/workflows/grm-db-backup.yml` 이 **매주 일요일 20:37 UTC(월 05:37 KST)** `public` 스키마 전체를 `supabase db dump`(schema + data/COPY)로 떠서 **행 수를 라이브와 대조**(`db_backup_verify.py`, PostgREST `count=exact`)한 뒤 GPG 공개키로 암호화해 **Actions 아티팩트(보존 90일 ≈ 주간 사본 13개)** 로 올린다. 비용 0. `auth.users`(로그인 계정, 2026-12-28 기준 21개)·storage 는 대상 밖. 회원 표의 권한과 방아쇠가 기대는 `private` 스키마는 2026-12-28 부터 함께 뜬다(그 전 백업에는 없다).
- **Supabase 자체 백업(먼저 쓸 것)**: 지금은 Pro 플랜이라 Supabase 가 매일 한 번 전체(로그인 계정 포함, storage 파일 제외)를 백업하고 최근 7일을 둔다. Dashboard → Database → Backups 에서 되살린다. 되살리는 동안 서비스가 멈춘다. 프로젝트를 지우면 이 백업도 사라지므로 아래 암호화 백업이 바깥 사본이다.
- **왜 아티팩트인가**: R2 는 결제수단이 필요해 쓰지 않는다. 공개 저장소 아티팩트는 누구나 받을 수 있으므로 **암호화본만** 올린다. 공개키 `.github/db-backup-gpg.pub.asc`, 지문 `23C48C109F69820B410C3612F21828B7E6566191`(워크플로 `EXPECTED_FPR` 와 일치해야 암호화한다).
- **개인키(복호화 열쇠)**: 운영자 PC `private/credentials/db-backup-gpg/grm-db-backup.SECRET.asc` (키링 `C:/Users/user/.grm-db-backup-gpg`). **저장소·채팅에 올리지 않는다.** 잃으면 모든 백업을 못 연다 → 오프라인 사본 1개 권장.
- **수동 백업**: 마이그레이션 직전엔 Actions → `GRM DB Backup` → Run workflow, `label` 에 `pre-migration-NNN`.
- **복원 절차**(Postgres 17 + pgvector 가 있는 곳): ① 아티팩트 zip 안의 `grm-db-<날짜>.tar.gz.gpg` 를 받는다 ② `gpg --import grm-db-backup.SECRET.asc` ③ `gpg --output grm-db.tar.gz --decrypt grm-db-<날짜>.tar.gz.gpg` ④ `tar xzf` → `schema.sql`·`data.sql`·`counts.json`·`verify_report.md` ⑤ 새 DB 에 `psql -f schema.sql`(auth·확장 참조 오류는 정책·트리거 수준이라 표 생성엔 영향 없음, `ON_ERROR_STOP` 끄고 진행) → `psql -f data.sql` ⑥ 표별 `count(*)` 를 `counts.json` 과 대조 ⑦ DB 예약은 `python db_backup_cron.py restore-sql --in cron.json` 이 내는 문장으로 넣는다(pg_cron 이 켜진 DB 에서). 모두 꺼진 상태로 들어가며, 맨 아래 주석의 문장으로 켠다. `cron.json` 은 2026-12-28 뒤의 백업부터 있다.
- **되살리기 연습**: Actions → `GRM DB Restore Drill` → Run workflow. `fresh` 는 지금 떠서, `artifact` 는 저장된 최근 백업을 풀어 네트워크 없는 임시 DB 에 되살린다. 표별 행 수, 표 사이 연결, 회원 표 권한, 핵심 화면 조회를 대조하고 지운다. `artifact` 는 비밀값 `DB_BACKUP_GPG_PRIVATE_KEY`(암호가 있으면 `DB_BACKUP_GPG_PASSPHRASE`)가 있어야 한다. 넣을지는 대표 판단이고, 넣지 않으면 열쇠 확인은 운영자 PC 에서 한다.
- **회원 표의 행 수**: 실행 기록은 누구나 보므로 싣지 않는다. 로그인 계정을 가리키거나 회원 번호·이메일 칸이 있는 표를 스키마에서 골라 저절로 가린다(`db_backup_verify.member_tables`). 대조는 다른 표와 똑같이 하고, 실제 숫자는 암호화된 묶음 안 `counts.json` 에 있다.
- **분기 1회 복원 시험**: 위 절차를 로컬 Docker `pgvector/pgvector:pg17` 에 실제로 수행하고 결과를 이 표 아래 변경 이력에 한 줄 남긴다. 스케줄 실패는 이슈 `GRM DB 백업 실패` 로 뜬다(담당자 배정·20h 스로틀).

## 7. DB 저장공간 (2026-12-23 신설)

원본(`findings` 원문·`raw_signals`·`raw_signal_versions`)은 자르거나 지우지 않는다. 한도는 저장소 변수 `GRM_DB_LIMIT_BYTES`(지금 8GB)다.

1. **대량 수정은 나눠서 한다.** `findings` 를 1,000행 넘게 고칠 때는 500행씩 고치고, 묶음 사이에 `vacuum public.findings;` 를 따로 실행한다. 표를 잠그지 않는다. `findings` 는 짧은 칸 하나만 고쳐도 검색용 열(`search_tsv`)까지 새로 쓴다. BEFORE UPDATE 트리거(164)가 있으면 PostgreSQL 이 생성 열을 모두 다시 계산하기 때문이고, 트리거를 잠시 꺼도 같다. 2026-12-16 의 192 가 한 번에 고쳐 하루에 51MB 가 늘었다.
2. **캐시에는 상한을 둔다.** 새 캐시 표는 대상 목록과 지우는 기한을 함께 만든다. 수리용 백업 표(예: `axis_fix_backup`)는 90일 뒤 암호화 백업에 들어 있는지 확인하고 지운다.
3. **갑자기 뛰면 알린다.** 주간 점검(`db_size_health.py`)이 최근 7일에 평소보다 30MB 넘게 늘면 이슈를 연다.

**회수:** 일반 `vacuum` 은 파일을 거의 줄이지 않지만 빈자리를 다음 쓰기에 다시 쓰게 한다. 평소에는 이것으로 충분하다. 파일을 실제로 줄이는 `VACUUM FULL` 은 끝날 때까지 그 표의 읽기와 쓰기를 모두 막으므로, 한도의 70% 를 넘었을 때만 백업 뒤 새벽에 판단한다.

## 📝 변경 이력
| 날짜 | 변경 내용 |
|---|---|
| 2026-12-23 | §7 DB 저장공간 신설 — 대량 수정 나누기, 캐시 상한, 급증 경보, 회수 기준 |
| 2026-09-10 | 정본·런북 스윕 — §2 항목5 뉴스레터 승인 게이트 제거 반영(2026-07-05 `d92b301`로 이미 제거됨, "Review deployments → Approve"·reviewer 등록 문구 삭제) + §1 secrets 표에 `gh secret list` 대비 누락 9종(`ADMIN_GITHUB_ACTIONS_TOKEN`·`SUPABASE_ACCESS_TOKEN`·`SUPABASE_DB_PASSWORD`·`SUPABASE_SERVICE_ROLE_KEY`·`CLOUDFLARE_ANALYTICS_TOKEN`·`GSC_SERVICE_ACCOUNT_JSON`·`FDA_API_USER`/`FDA_DDAPI_KEY`·`FDA_IRES_KEY`) 행 보강 |
| 2026-09-10 | §6 DB 백업·복원 신설 — grm-db-backup.yml(주 1회 암호화 덤프 → Actions 아티팩트 90일), 개인키 위치·복원 절차·분기 복원 시험 |
| 2026-06-30 | Brevo 뉴스레터 설정 완료 — NEWSLETTER_API_KEY Secret 등록, 변수 4개(GRM_NEWSLETTER_*) 등록 |
| 2026-06-18 | KR-egress 잔여 QA 3종 운영 항목 추가 — `MFDS_HTTP_PROXY`, `LAW_GO_KR_OC`, `probe_mfds_egress.py`, `MFDS_RSS_BOARD_MODE=residual` 점검 경로 |
| 2026-06-04 | 최초 작성 — Secrets 인벤토리·로테이션, 주간 점검, 장애 분기, Intake 아카이브 정책(180일), 인수인계 체크리스트 |
