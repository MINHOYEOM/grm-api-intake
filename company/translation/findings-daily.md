# 글로벌번역팀 · 지적사항 일일 번역 — 모델 Sonnet · 매일 04:00 KST

PC 예약작업 `grm-findings-weekly-translate`(매일 09:10)를 옮긴 것이다. PC 쪽은 2026-11-14 까지 백업으로 남고,
이 작업이 그날 이미 했으면 건너뛴다.

## 읽을 것
`company/CHARTER.md` · `company/CLOUD.md` · 이 파일 · `company/translation/PLAYBOOK.md`(용어 일치 지침과 표본 판정의 오류 유형 이름 — 절차 6·12 에 덧붙는다). 도구 사용법은 `findings_translate.py --help` 만 본다(코드를 고치지 않는다).

## 무엇을 왜
`findings.finding_text`(영문 원문, 불변)에 국문 `finding_text_ko` 를 채운다. 국문이 없으면 공개 RLS(`006_findings_publish_gate.sql`)가
웹 노출을 막는다. 이 작업은 **번역 배치 JSON 을 만들어 PR 로 올리는 것까지**다 — DB 반영은 머지 후 `grm-findings-translate-apply.yml` 이 한다.

- **고르기는 코드가 한다** — `findings_translate_pick.py`(원문 4만 자·100건 중 먼저 닿는 쪽, 최신순 줄과 오래된 순 줄을 번갈아, 어느 줄도 행을 건너뛰지 않음).
  고른 행은 전부 완역한다. 길다고 빼거나 다른 행으로 바꾸지 않는다 — 2026-11-25·26 에 긴 WL 행을 매일 이월해 미번역이 319 로 쌓였다.
- 나머지는 다음 날 이어서. 일일 배치로 못 따라잡는 적체는 `backlog_alert` 로 알린다(절차 6·결과).
- **따라잡기(코드가 한다)** — 잔여 원문이 하루 예산을 넘으면 `findings_translate_pick.py` 가 그날 예산을 스스로 키운다(잔여만큼, 4만~12만 자.
  요약 줄의 `budget_chars` 가 그날 예산). 고른 행은 예산이 커도 전부 완역한다. 2026-12-13 WL 대량 유입이 4만 자 고정 예산으로 2주 가까이 걸린 일의 예방이다.

## 절차
`D=$(TZ=Asia/Seoul date +%F)`, 표식 브랜치 `B=claude/findings-translate-$D`, 스크래치 `/tmp/tr`.

0. **이미 했나:** 원격에 `$B` 가 있거나, 제목이 `chore(findings): 일일 번역 배치 $D` 인 PR(열림·닫힘 모두, `pulls?state=all&per_page=30`)이 있으면
   `스킵: 오늘 이미 함` 으로 끝낸다. 어제 이전 배치 PR 이 열려 있으면 번호와 CI 상태만 기록한다(머지는 코드가 한다).
1. `git fetch origin main && git checkout -b $B FETCH_HEAD`.
   (`origin/main` 이라는 이름은 쓰지 않는다 — 실행 환경에 저장된 `origin/main` 은 며칠 전 것일 수 있다(2026-11-13 리허설: 11-06 커밋). 반드시 방금 `git fetch origin main` 한 `FETCH_HEAD` 를 쓴다.)
2. anon 키·URL 을 `company/CLOUD.md` 방법으로 얻어 `SUPABASE_URL`·`SUPABASE_ANON_KEY` 로 export. 못 얻으면 `보류: 네트워크` 로 끝낸다.
3. `python3 findings_translate.py --export --source supabase --output /tmp/tr/plan.json --pretty`.
4. **브릿지 가드:** `plan.json` 의 `queue_source` 가 `"rpc"` 가 아니면 번역하지 말고
   `★브릿지(009 RPC) 미적용 — 번역 파이프라인이 미번역 행을 볼 수 없음` 을 맨 위에 쓰고 끝낸다.
5. `source_db.untranslated` 가 0 이면 `git push origin HEAD:refs/heads/$B`(표식만 — 1 에서 방금 받은 main 위다) 후 `오늘 번역할 신규 항목 없음` 으로 끝낸다.
6. `python3 findings_translate_pick.py /tmp/tr/plan.json --output /tmp/tr/pick.json` 으로 오늘 번역할 행을 고른다(출력 한 줄 요약을 결과에 옮긴다).
   `pick.json` 의 `items[]` **전부**에 `finding_text_ko` 를 채우고 `translation_method` 를 `"llm_assisted"` 로 둔 완성본을
   **별도 파일** `/tmp/tr/filled.json` 에 쓴다(고른 항목만 담는다). 한 행도 빼지 않는다.
   **캐나다 표준 번역:** `finding_text_ko` 가 이미 채워진 항목(`standard_rows`)은 번역하지 말고 그대로 싣는다. `standard_sentences` 가 있는 항목은
   그 영문 문장을 거기 적힌 국문 그대로 쓰고 새 문장만 번역한다. 8-1 의 대조에서도 표준 국문은 바꾸지 않는다(틀렸으면 결과에 적는다).
   `backlog_alert` 가 `true` 면(잔여 원문이 일일 예산 5일치 초과) 이슈를 연다 — 제목 `번역 적체 — 잔여 {remaining_rows}건·{remaining_chars}자`,
   라벨 `automation-warning`, 본문 = 출처별 건수·원문 길이 중앙값. 같은 제목의 열린 이슈가 있으면 본문만 갱신한다. 번역팀이 일괄 처리한다. `plan.json` 은 절대 고치지 않는다 — 적용 도구가 원문을 바이트로 대조해,
   한 글자라도 다르면 배치 전체를 거부한다. 번역 지침(반드시 지킨다):
   - 독자: 한국 제약사 GMP/QA 실무자. 문체는 간결한 보고체("~했다/~하지 않았다").
   - 용어는 `PLAYBOOK.md` 2절의 확정 용어를 쓰고 괄호 영어는 붙이지 않는다: 무균공정, 배지충전, 일탈, 허위표시, 중요 구역,
     일방향 기류, 제조기록.
   - 법 조항 인용(21 U.S.C., 21 CFR, FD&C Act §, 약사법 등)은 원문 표기 그대로.
   - 회사명·URL·기관명·문서번호·날짜·수치는 원문 그대로.
   - **사실 왜곡 금지**: 없는 내용 추가 금지, 수치·날짜·조항 번호 변경 금지. 긴 원문도 요약하지 말고 완역한다.
   - `finding_text_ko` 는 원문과 같은 문자열이면 안 되고 한글을 1자 이상 담아야 한다(위반 시 배치 전체 거부).
   - 원문이 한국어(MFDS 등)인 표 형태 지적사항은 문장형 평문으로 다듬되 사실·수치·조항 번호는 그대로.
     **원문이 '~할 것'이면 국문도 '~할 것'으로 둔다.** 식약처가 요구한 것이지 '하지 않았다'고 단정한 것이 아니다 — 위 문체보다 이 규칙이 먼저다.
     예: '시험에서 얻은 모든 기록을 보존할 것' → '시험에서 얻은 모든 기록을 보존할 것(…)'. '기록을 보존하지 않았다'는 틀린 번역이다.
6-1. **WL 절단 복원(restore)** — 6단계 `pick.json` 의 `picked_chars` 가 4만 자 미만이고 `remaining_rows` 가 0 일 때만 남은 용량을 restore 항목으로 채운다. 계획은 Actions 아티팩트인데 `/actions` 가 막혀 있어,
   `grm-wl-truncation-restore-plan.yml` 이 `claude/ops-status` 브랜치 `wl-restore/` 에 사본을 둔다:
   `git fetch origin claude/ops-status && mkdir -p /tmp/restore && git show FETCH_HEAD:wl-restore/wl_truncation_restore_plan.json > /tmp/restore/wl_truncation_restore_plan.json`.
   - 사본이 없으면(첫 실행 전) 요청 마커 `wl-restore-plan`(인자 없음, 브랜치 `claude/request-$D-wl-restore`, `company/CLOUD.md` "Actions 다리")을 한 번 올리고
     결과에 `대기: restore 계획 생성 요청함` 한 줄을 남긴다 — 오늘은 일반 항목만 번역한다. 요청은 하루 한 번만.
   - 있으면 `python3 findings_translate.py --export-restore /tmp/restore/wl_truncation_restore_plan.json --source supabase --output /tmp/tr/restore_queue.json --pretty` 로
     남은 항목을 고르고(`items[]` 는 최신순·라이브가 아직 잘린 행만), 6단계 일반 항목과 겹치는 finding_id 는 뺀다.
     각 항목의 `finding_text` 를 6단계와 같은 지침으로 완역해 `finding_text_ko` 를 채우고 `translation_method` 는 `"llm_assisted"`.
     `kind`·`finding_text_old_md5`·`finding_text` 는 한 글자도 바꾸지 않는다. 같은 `filled.json` 의 `items` 에 함께 넣는다.
     **`translate_text` 가 있는 항목은 앞부분만 번역한다**(앞에 문장이 붙은 글): `translate_text` 를 완역해 `finding_text_ko_head` 에 넣고,
     `finding_text_ko` 는 비워 두며 `translate_text`·`finding_text_ko_keep` 는 한 글자도 바꾸지 않는다 — 7단계가 옛 국문과 이어 붙인다.
     restore 원문은 평균 3천 자대로 길다 — 성실히 완역할 수 있는 만큼만(건수를 줄여도 정상).
   - 사본이 한 달 넘게 묵었으면(브랜치 파일 날짜) 같은 마커로 새 계획을 요청한다.
7. `python3 findings_translate.py --apply /tmp/tr/filled.json --source supabase --sql-output /tmp/tr/$D.sql --outbox-output translations/outbox/$D-batch.json --output /tmp/tr/apply_report.json --pretty`
   (`--sql-output` 은 필수다. SQL 은 저장소 밖에 쓴다).
8. `apply_report.json` 의 `ready` 가 `false` 면 아무것도 커밋하지 말고, 어떤 항목이 왜 실패했는지 요약해 `실패` 로 끝낸다(우회 금지).
   - 국문에 `…N tokens truncated…` 같은 실행기 출력 잘림 흔적이 있으면 `ready:false`(배치 전체 거부) — 그 항목을 파일에서 다시 번역한다. 화면 출력을 거쳐 복사하지 않는다.
   - `apply_report.json` 의 `held` 에 든 항목(영문 400자 이상인데 국문이 0.3배 미만)은 이번 적용에서 빠진다(`ready` 는 그대로). 결과에 건수·finding_id 를 적고, 번역이 정말 빠졌으면 다시 번역한다. 영문이 OCR 중복·깨진 글이라 짧은 게 맞으면 그 항목에 `"short_ko_ok": true` 를 더한다.
     `reason` 이 `ko_demand_lost` 면 원문의 '~할 것'이 국문에서 단정으로 바뀐 것이다 — 그 항목을 '~할 것'으로 다시 옮긴다.
   - `reason` 이 `ko_source_check` 면 영문 원문과 국문이 어긋난 것이다(`found` 에 규칙과 걸린 낱말). 그 항목만 빠진다 — 원문을 다시 보고 고친 뒤 7단계를 다시 한다.
     `num_lost`·`num_added` 숫자가 빠지거나 생김 · `term:…` 확정 용어(`company/translation/fixed_terms.json`) · `paren` 괄호 영어 · `negation_lost`·`negation_half` 부정이 사라지거나 반만 부정됨 · `translator_remark` 원문 상태를 설명한 옮긴이 말 · `inspection_time` 지난 실사의 시점이 뒤바뀜.
     국문이 맞는데 걸렸으면 고치지 말고 8-1 의 대조하는 실행에 넘긴다.
   - `skipped_ko_same_as_source` 는 한국어 원문을 글자까지 그대로 국문에 둔 항목 수다(번호는 `ko_same_as_source_ids`). 그 항목만 빠지고 나머지는 적용된다 — 결과에 건수를 적는다. 영문 원문이 그대로 든 항목은 전처럼 `ready:false`.
8-1. **올리기 전 대조(옮긴 실행이 하지 않는다):** 하위 에이전트 하나를 새로 띄워 `translations/outbox/$D-batch.json` 의 **모든 항목**과 `held` 에 남은 항목을 원문과 끝까지 나란히 읽게 한다.
   옮긴 과정이나 의견은 넘기지 않는다. 기준은 12 의 ①~⑤ 와 `PLAYBOOK.md` 2절이다. 먼저 `python3 ko_source_check.py translations/outbox/$D-batch.json` 을 돌려 `표시` 로 나온 자리(가림 표시 수·읽기 어려운 날짜·양식 글자·부정이 걸리는 범위·낱말)를 반드시 본다 — 코드가 막지 않는 것이다. 항목마다 통과·고침·보류 중 하나와 까닭을 돌려받는다.
   - 고침: `filled.json` 의 그 국문을 고친다. 보류: `filled.json` 에서 그 항목을 뺀다.
   - 코드에 걸렸지만 국문이 맞으면 이 실행만 그 항목에 `"ko_check_ok": {"<규칙>": "<까닭 한 줄>"}` 을 더한다. 옮긴 실행은 붙이지 않는다.
   - 하나라도 바뀌었으면 7·8 을 다시 한다. 대조를 끝내지 못하면 PR 을 만들지 않고 `보류: 대조 못 함` 으로 끝낸다.
   - 보류 명단: `python3 ko_held_ledger.py --plan /tmp/tr/plan.json --report /tmp/tr/apply_report.json --batch translations/outbox/$D-batch.json` 로 `translations/ko_held.json` 을 갱신한다.
     대조에서 뺀 항목은 적용 결과에 없으므로 `--review-held <번호>` 로 함께 넘긴다. 미룬 글은 국문이 비어 있어 다음 날 대기열에 다시 잡히고, `findings_translate_pick.py` 가 이 명단의 번호를 먼저 고른다.
     3일을 넘기면 `grm-findings-backlog-monitor.yml` 이 이슈로 알린다.
9. **outbox 정리(기아 방지):** `git fetch origin main && python3 findings_outbox_archive.py --ref FETCH_HEAD --keep $D-batch.json --apply`.
   파일마다 main 첫 부모 줄기의 머지 커밋에서 반영 체크(`Apply queued translation outbox → Supabase`) success 를 확인한 것만 `git mv` 로
   `translations/applied/` 에 옮긴다(판정은 코드가 한다 — 체크를 못 읽으면 남긴다). 출력의 `moved` 개수와 `keep:*` 이유를 결과에 한 줄로 남긴다.
   (2026-11-14~26 정리가 멈춘 원인: 옛 규칙의 `git log -1 -- translations/outbox` 가 머지 커밋이 아니라 PR 브랜치 커밋을 돌려줘 체크가 늘 없었다.)
9-1. 9 에서 옮긴 파일이 있으면 `python3 hc_standard_ko.py --learn translations/applied/<옮긴 파일> …` 로 캐나다 새 문장을 표준표에 더한다(라이브에 반영된 국문을 읽는다).
10. `git add translations/standard/hc_inspection_ko.json translations/outbox/$D-batch.json translations/ko_held.json`(9 의 이동분은 이미 스테이징됨). 커밋 `chore(findings): 일일 번역 배치 $D - N건`. `git push -u origin $B`.
11. PR(`gh api`) — 제목 **`chore(findings): 일일 번역 배치 $D`**, 본문: N건 번역(`findings_translate_pick.py` 선택, 원문 X자, 잔여 M건·Y자는 다음 실행, backlog_alert 값), dry-run 검증 통과(ready=true),
    머지되면 `grm-findings-translate-apply.yml` 이 Supabase 에 반영. **머지하지 않는다** — CI 초록 3시간 뒤 워치독이 머지한다.
12. **번역 표본 판정(사후 확인):** `translations/applied/` 에서 오늘 것을 뺀 가장 최근 배치 파일(20행 미만이면 그 앞 파일까지, 최대 20행)을 읽어
    각 행을 판정한다 — ① 의미 보존(없는 사실·주체·제품·수치·원인 추가 없음, 중요 내용 누락 없음) ② 극성 보존(미실시·부적합·없음·not·failed to 유지)
    ③ 숫자·날짜·단위·조항 인용 그대로 ④ 원문이 한국어면 원문 범위를 벗어나지 않음 ⑤ 고유명사 글자 일치. 하나라도 어긋나면 FAIL, 어색하지만 충실하면 주의.
    **FAIL 이 3행 이상이거나 20% 를 넘으면** 이슈를 연다(제목 `번역 품질 표본 판정 — {배치 날짜} {n}/{m} 실패`, 라벨 `automation-warning`,
    본문 = finding_id·기준·사유 표). 데이터는 고치지 않는다.

## 결과 (최종 메시지)
맨 위 3줄(`CHARTER.md`) 다음에 한 줄씩: 번역 N건(원문 X자) · 잔여 미번역 M건·Y자 · backlog_alert(참이면 이슈 번호) · outbox 정리 여부 · PR 번호 · 대조 `m행 중 고침 n·보류 k`(남은 보류 명단 수) · 표본 판정 `m행 중 FAIL n·주의 k`.

## 금지
Supabase 직접 쓰기(커넥터 포함) · 코드 수정(`grm_findings.py`·`findings_extractors.py`·`findings_translate.py` 등) · 검증 우회 · `main` push·머지.

## 483 상세 재번역(stale) 원문 — 이 작업의 절차 밖, 번역팀이 일괄로
483 상세(`detail_text`)가 소급 수리로 바뀌어 국문(`detail_text_ko`)이 낡은 행은 이 일일 작업이 번역하지 않는다.
매일 `grm-findings-detail-stale-monitor.yml` 이 행 수만 세고, 줄지 않으면 이슈로 알린다. 원문 묶음은 아래 '483 새 상세' 의
방법으로 로컬에서 만든다(국문이 있는 행 가운데 `detail_text` 가 지금 원문과 다른 것). 국문을 새 원문에 맞춰 같은 방법으로 낸다.
원문과 저장 영문을 끝까지 대조해 **늘어난 것이 되풀이·양식 칸뿐**이면 국문을 고치지 않고 `translations/detail_stale_accepted.json` 에
`{"finding_id","detail_text_md5","stored_detail_md5"}` 를 더한다(앞은 지금 원문, 뒤는 저장 영문의 md5). **사람이 읽은 행만 적는다.**
둘 중 하나라도 바뀌면 다시 세고, 본문 문장이 빠져 있으면 표식이 있어도 센다. 표 줄처럼 낱말이 적은 누락은 자동으로 못 잡는다.
영문을 고치는 묶음을 낼 때는 고친 뒤의 영문 md5 로 적는다.

## 483 새 상세(pending) — 이것도 이 작업의 절차 밖, 번역팀이 매주 목요일
새로 들어온 483 은 표제만 이 일일 작업이 번역한다. 상세(`detail_text`·`detail_text_ko`)는 번역팀이 매주 목요일 따로 낸다 —
내지 않으면 화면에 규정 문구만 보인다(2026-11-12 이후 공개분이 그랬다). 들어온 지 7일이 넘은 행이 있으면 이슈
`[findings-detail-pending] …` 이 열린다. 이슈가 열리면 목요일을 기다리지 않는다.

**원문 묶음은 저장소 밖 로컬 폴더에만 둔다.** 483 원문에는 가리지 않은 사람 이름이 있고 이 저장소는 공개다 — 아티팩트·이슈·PR·커밋에
원문 묶음을 올리지 않는다.
1. **읽기:** 운영 DB 에서 게시일을 나눠 한 번씩 읽어 파일로 저장한다(읽기 전용, `statement_timeout` 9초, 문서 50개 안팎).
   `<부터>`·`<까지>` 만 바꾼다. 표제 앞에 양식 머리글이 붙은 관찰도 짝으로 잡는다. `det` 가 비면 저장된 상세가 없는 행이니 뺀다. `translations/detail_hold.json` 에 md5 까지 같은 행도 뺀다.
   ```sql
   set statement_timeout='9s';
   with e as (
     select finding_id, raw_signal_id, document_id, published_date, finding_text, finding_text_ko,
            regexp_replace(btrim(finding_text),'\s+',' ','g') t
     from findings
     where document_id like 'fda483-%' and published_date >= '<부터>' and published_date < '<까지>'
       and coalesce(detail_text_ko,'')='' and scope_status='ok' and review_status<>'rejected' and coalesce(finding_text_ko,'')<>''),
   r as materialized (
     select raw_signal_id, raw_json::jsonb j from raw_signals where raw_signal_id in (select raw_signal_id from e))
   select e.finding_id, e.document_id, e.published_date, md5(e.finding_text) finding_text_md5, e.finding_text, e.finding_text_ko,
          (select x->>'detail' from jsonb_array_elements(r.j->'fda_483_observations') x
           where right(regexp_replace(btrim(x->>'deficiency'),'\s+',' ','g'), length(e.t)+1) in (e.t, ' '||e.t)
           order by length(x->>'deficiency') limit 1) det
   from e join r using (raw_signal_id) order by published_date desc, document_id, finding_id;
   ```
2. **나누기:** 최신 게시일부터, 한 문서는 한 묶음에, 묶음마다 영문 3만 5천 자 안팎.
3. **번역:** `docs/specs/483_detail_translation_brief.md` 규칙. 판독이 깨진 곳은 지어내지 않고 `(판독 불가)`.
4. **대조:** 적용기가 용어·부정문·괄호 영어를 코드로 다시 보고, 걸리면 쓰지 않는다(`ko_held`). 내기 전에 `python3 ko_source_check.py <파일>` 로 막힐 글과 `표시` 를 먼저 본다. 옮긴 사람이 아닌 다른 실행이 원문과 끝까지 나란히 읽는다(빠진 문장·뒤집힌 부정·숫자·추측).
5. **이름 가리기:** 영문·국문 모두 — 수신인 `[recipient]`/`[수신인]`, 실사관 `[FDA contact]`/`[FDA 담당자]`, 그 밖 `[individual]`/`[개인]`.
   서명란·양식 칸 조각은 걷는다. 영문을 걷은 뒤 `grm_findings.fda483_prose_grew(걷은 영문, 원문)` 이 참이면 stale 로 잡히니 덜 걷는다.
6. **내기:** `{"finding_id","finding_text_md5","published_date","detail_text","detail_text_ko"}` 배열을 50건씩
   `translations/detail_outbox/<겹치지 않는 이름>.json` 으로 PR. 먼저 `python3 findings_detail_qa.py --strict <파일>` 이 0 실패여야 한다.
7. **보류:** 뜻을 읽을 수 없는 행은 `translations/detail_hold.json` 배열에 `{"finding_id","detail_text_md5","reason"}` 을 더한다
   (md5 는 저장된 원문 `det` 의 것, `reason` 에 이름을 쓰지 않는다). 원문이 고쳐지면 저절로 다시 대기로 잡힌다.
