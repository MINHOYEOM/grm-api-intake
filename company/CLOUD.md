# 클라우드 실행 공통 규칙 — claude.ai 예약작업(Routine)이 읽는다

2026-10-31 실측(환경 `env_01ErF8qqKJtFSxMYM6UcCCz4`). 저장소 main 이 작업 폴더에 받아져 있다. `python3` 는 3.11(`python3.12` 도 있다 — 3.12 문법이 필요한 코드는 그 venv 로).

## 시작할 때
- `pip install -q -r requirements.txt` (pypi 는 열려 있다). 테스트가 더 요구하는 모듈만 그때 설치한다.
- 오늘 날짜·주차는 KST 로 계산한다: `TZ=Asia/Seoul date +%F` · ISO 주차 `TZ=Asia/Seoul date +%G%V`.

## GitHub — `gh api` 만 쓴다
`gh pr`·`gh run`·`gh workflow`·`gh variable` 은 쓰지 않는다. **`/actions/…` 경로(워크플로 실행 조회·재실행·아티팩트·변수)는 프록시가 막는다(403).**
지시문이 이런 일을 시키면 아래 두 다리를 먼저 쓰고, 그래도 안 되면 결과에 `막힘: Actions — <하려던 일>` 한 줄을 남긴다(PC 백업이나 대표가 한다).

### Actions 다리 (2026-11-02) — 읽기는 status.json, 쓰기(깨우기)는 요청 마커
- **읽기**: `git fetch origin claude/ops-status` 후 `git show FETCH_HEAD:status.json` — 주요 워크플로 최근 5회 실행(번호·상태·결론·시각·URL)과
  최근 intake 성공 run 의 `grm-web-brief` 아티팩트 보유 여부(`intake_artifacts[].run_id`, 발행 재실행의 `intake_run_id` 로 쓴다). 30분마다 갱신되고 `generated_at` 이 있다.
- **깨우기**: 브랜치 `claude/request-<날짜>-<이름>` 에 `company/requests/<id>.json` 한 파일을 커밋·push.
  `id` = `YYYYMMDD-HHMM-<소문자·숫자·->` (파일명과 같아야 함). 형식 `{"id": "…", "action": "…", "args": {…}}`.
  허용 동작은 `ping` · `ops-status-refresh` · `delta-bridge`(publish_date) · `web-publish`(publish_date, intake_run_id?) · `scaffold-mirror`(intake_run_id) · `wl-restore-plan` · `intake` · `queue-handoff-mirror`(intake_run_id). 그 밖은 거부된다.
  `intake`(인자 없음) = 일일 수집 실행 — 오늘(KST) `handoff_<오늘>.json` 이 `claude/queue-handoff` 에 있거나 오늘 수집이 돌고 있거나 성공했으면 `skipped`(이유는 `reason`). 깨우면 사본이 따라 돈다(약 30분 뒤 `claude/queue-handoff`). 예: 브랜치 `claude/request-2026-11-23-intake` · 파일 `company/requests/<id>.json`(id `20261123-0500-intake`) · 내용 `{"id": "20261123-0500-intake", "action": "intake", "args": {}}`.
  결과: `claude/ops-status` 의 `requests/<id>.json` (`outcome`: dispatched · skipped · rejected · pinged · dispatch-failed · dispatched-no-pat(사본이 안 붙을 수 있음 — `queue-handoff-mirror` 로 다시)). 몇 분 뒤 status.json 에서 실제 실행 결과를 본다. 같은 id 는 한 번만, 시간당 10건.
  깨운 것이 발행이어도 PR 머지·라이브 발행은 대표의 관리자 승인이다.

```
R=repos/MINHOYEOM/grm-api-intake
gh api "$R/pulls?state=open&per_page=100" --jq '.[]|[.number,.title,.head.ref]|@tsv'          # 열린 PR
gh api "$R/pulls" -f title="…" -f head=claude/… -f base=main -F body=@/tmp/pr.md --jq .html_url  # PR 만들기
gh api "$R/commits/<sha>/check-runs?per_page=100" --jq '.check_runs[]|[.name,.status,.conclusion]|@tsv'  # CI 결과
gh api "$R/issues" -f title="…" -F body=@/tmp/issue.md -f 'labels[]=automation-warning'       # 이슈
gh api "$R/issues?state=open&labels=automation-warning" --jq '.[]|select(.pull_request==null)|[.number,.title]|@tsv'  # 경고 이슈(이 API 는 PR 도 섞어 준다 — 걸러라)
```
다른 브랜치의 파일은 `git fetch origin <branch>` 후 `git show FETCH_HEAD:<path>` 로 읽는다.

## 브랜치·PR·머지
- push 전 `python ci_slot_wait.py` 실행. **단, `claude/company-*` 브랜치(편집팀 기자·교열·백업)는 건너뛴다** — PR CI 를 띄우지 않고, 기다리다 120초를 넘겨 백그라운드로 가면 세션이 끝나며 push 가 사라진다(11-28 리허설 불합격). 스크립트도 이 접두 브랜치면 바로 통과시킨다.
- push 는 `claude/` 로 시작하는 브랜치에만. PR 제목은 지시문이 정한 형식 그대로 쓴다 — PC 백업의 중복 확인과 자동 머지가 그 제목을 찾는다.
- 머지하지 않는다. `grm-stranded-batch-pr.yml` 이 6시간마다 돌며 CI 가 전부 성공하고 3시간 지난 PR 을 머지한다
  (대상 제목: `chore(findings): 일일 번역 배치` · `glossary(weekly):` · `quiz(weekly):` · `glossary(fig):`).
- 그 밖의 PR 은 올린 뒤 `gh pr edit N -R MINHOYEOM/grm-api-intake --add-label automerge` 를 붙이고 CI 를 지켜보지 않는다. `grm-automerge.yml` 이 모든 검사가 초록이고 충돌이 없을 때 머지한다(실패·충돌이면 PR 에 코멘트 한 번, 라벨은 그대로). **브리프 발행 PR(`publish/brief-*`·`publish(web)` 제목·`web/data/briefs/` 변경)에는 붙이지 않는다** — 대표 승인 뒤 사람이 머지한다(붙여도 거부된다). 막아야 할 PR 은 `do-not-merge` 라벨.
- 전체 테스트(약 2시간)는 돌리지 않는다. 지시문이 정한 표적 테스트만 돌리고 나머지는 CI 가 본다.

## 네트워크
2026-11-01 대표가 환경 네트워크를 전체 허용으로 바꿨다(fda.gov·grm-solutions.com·WebFetch 실측 통과).
그래도 어떤 주소가 `ENOTFOUND`·`connect_rejected` 로 실패하면 다른 길로 우회하지 말고
`보류: 네트워크 — <주소>` 로 끝낸다(환경 설정이 바뀐 것이다 — 대표가 확인).
- 쓰는 주소: `grm-solutions.com` · `rfwixqqdljpmtjdlblct.supabase.co` · 공식 출처(용어 정의 확인용).
- Supabase anon 키·URL(공개값)은 `curl -s https://grm-solutions.com/findings/ | grep -o 'data-url="[^"]*"\|data-key="[^"]*"'` 로 얻는다.
- Supabase 커넥터는 `select` 만 쓴다. 쓰기·마이그레이션 금지.

## PC 백업과의 관계 (2026-11-14 까지)
같은 일을 하는 PC 예약작업이 클라우드보다 늦게 돌며, 클라우드가 이미 했으면(지시문이 정한 PR 제목·결과 파일이 있으면) 건너뛴다.
그래서 **표식을 지시문대로 정확히 남기는 것**이 중복을 막는다. 일을 시작하기 전에도 같은 표식으로 "이미 했나"를 먼저 본다.
