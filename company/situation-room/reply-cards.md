# 브리프편집팀 · 회신 칸 — 월 11:20 ~ 13:15 KST, 반납 전 (2026-12-28 호부터)

새 호의 경고서한 카드에는 `회사 회신 / FDA 판단`을, 483 카드에는 `이 회사의 그 뒤`를 싣는다. 브리프의 일부이므로 채운 뒤 한 번에 발행한다(대표 결정 2026-12-23).

| 일 | 담당 |
|---|---|
| 실사 판정·수입경보·경고서한의 이름과 날짜 | 코드(DB). 사람과 편집팀은 쓰거나 고치지 않는다 |
| 회사 회신·FDA 판단 옮기기 | 회신 칸 기자(11:20, 재작업 12:40) → `reply.json` |
| 공식 서한과 대조, 반납 | 회신 칸 교열(12:05, 2차 13:00) → `reply_check.json`, `copyedit.json` |
| 빈 카드를 어떻게 할지 | 티로 대장(발행 승인 전) |

공통 값: `D` = 오늘(월요일, KST). 브랜치 `B` = `claude/company-$D`, 폴더 `F` = `company/run/$D`. 브랜치에 올라타는 법과 push 는 `company/editorial/RUN.md` 3항. 의존성은 `company/CLOUD.md` 대로 설치한다.
읽지 않는 것: `GRM_SYSTEM.md`, `web/data/findings_docs.json`(수십 MB), `web/data/reply_cards.json`. 아래 명령이 필요한 것만 뽑아 준다.

## 기자 (11:20)
1. `F/copyedit.json` 의 `status` 가 `본문 통과` 인지 본다. `재작업` 이거나 파일이 없으면 11:50 까지 3분마다 다시 확인하고, 그때도 아니면 `보류: 본문 미통과` 로 끝낸다. `완료` 면 `이미 반납` 으로 끝낸다. `F/reply.json` 이 있으면 `이미 함`.
2. `F/reply_letters.json`(이번 호 경고서한의 저장된 본문)이 아직 없으면 11:35 까지 3분마다 확인한다(`grm-reply-prep` 이 `firm_aftermath.json` 과 함께 만든다). 없어도 계속한다.
3. `python company/editorial/reply_stage.py prepare $F --by "회신 칸 기자 $D"` — 할 일 표와 서한 주소를 보이고 영문 초안 `F/reply.json` 을 만든다. 할 일이 0장이어도 이 파일을 올린다.
4. `wl`(경고서한 카드)과 `own`(483 을 받은 그 회사의 경고서한)의 줄마다 서한을 `curl -s` 로 받아 채운다. 요약해 주는 도구로 열지 않는다.
   - 초안은 규칙으로 나눈 것이라 틀릴 수 있다. 빈칸이어도 서한에 없다는 뜻이 아니다.
   - `response_en`: 회사가 이번 서한 전에 낸 회신의 내용. `Your response attributes …` 처럼 FDA 가 전한 회신도 넣는다. 지난 실사 때의 약속은 이번 회신이 아니다.
   - `judgment_en`: FDA 가 그 회신을 어떻게 봤는지만. 일반론·지침 안내·요구 자료·다른 위반의 문장은 뺀다.
   - 떨어진 문장을 이을 때는 ` […] ` 를 넣는다. 문단만 바뀌었으면 넣지 않는다. 글자는 고치지 않는다. 저장된 원문이 공식 서한과 다르면(검사가 `▲` 로 자리를 보인다) 그 앞에서 끊고 ` […] ` 로 잇는다.
   - 회신이나 판단이 서한에 없는 위반은 그 줄을 지운다. 줄은 위반 번호순이다.
   - `no` 는 서한의 위반 번호, `label_ko` 는 위반을 가리키는 짧은 이름, `clause` 는 서한이 든 조항(`21 CFR 211.192` 꼴, 여럿이면 `, ` 로). 서한이 조항을 들지 않으면 빈칸.
   - `response_ko`·`judgment_ko`: 그 영문에 있는 내용만 짧은 국문으로. 해석·평가·원인 설명을 붙이지 않는다.
   - `wl` 의 `drop`: 카드 시사점(국문 `implication`, 영문 `en.implication`)에 같은 회신·판단을 적은 이어진 문장이 있으면 그대로 복사한다. 없으면 빈칸. 떨어져 있는 문장은 두고 가장 긴 한 덩어리만 적는다. 그 문장에 든 회신 날짜는 빠져도 된다.
5. 서한에 회신이 아예 없으면 `"none": [{"card_id": …, "reason": …}]`. 할 일 표의 두 말은 다르다.
   - `저장된 본문에 회신이 안 보임`: 서한을 열어 정말 없는지 본다. 있으면 저장된 본문에 있는 문장만 옮긴다. 저장된 본문에 그 문장이 없으면 넣지 말고 보고에 적는다. 정말 없으면 `none`.
   - `경고서한을 못 찾음`: 우리 자료에 그 서한이 없다. 회신이 없다는 뜻이 아니다. 공식 서한을 열어 회신이 없을 때만 `none`, 있거나 열지 못하면 넣지 말고 보고에 적는다(`check` 에 `빠진 카드` 로 남고 발행 PR 맨 위에 나온다).
   - 483 카드에서 이어진 서한에 회신이 없고 표에 사례 후보가 있으면 6번으로 본다.
6. `다른 회사 사례가 맞는지 판단` 카드는 표의 사례 후보를 본다(관찰과 사례의 원문이 함께 나온다. 표 밖의 사례는 쓰지 않는다). 관찰과 사례의 문제가 정말 같을 때만 `"fda483": [{"card_id", "observation", "case", "questions": []}]`, 아니면 `none` 에 이유와 함께.
7. 서한이 열리지 않으면(403·429 등) 우회하지 않는다. `python company/editorial/reply_stage.py letter $F <카드>` 로 저장된 본문을 읽어 쓰고, 보고에 그 카드를 `저장된 본문으로 씀` 으로 적는다. 저장된 본문도 없으면 지우고 `열지 못함` 으로 적는다.
8. `python company/editorial/reply_stage.py check $F` 가 `고칠 것 0장` 이 될 때까지 고친다. 두 번 고쳐도 안 되는 카드는 지우고 보고에 적는다. `F/reply.json` 만 커밋·push.

## 교열 (12:05)
1. `copyedit.json` 이 `완료` 면 끝낸다. `F/reply.json` 이 없으면 12:20 까지 3분마다 확인하고, 그때도 없으면 아무것도 쓰지 않고 끝낸다(13:00 이 마무리한다). 기자 일을 대신 쓰지 않는다.
2. `reply_stage.py check $F` 를 돌려 마지막 줄의 `sha256` 을 적어 둔다. 카드마다 열 서한 주소, `drop` 을 견줄 시사점(빈칸이어도 같은 문장이 남아 있지 않은지 본다), `fda483` 의 관찰과 사례 원문도 여기서 나온다. 고칠 것이 나온 카드는 `reject`.
3. 카드마다 서한을 `curl -s` 로 받아 줄마다 본다. 태그를 걷고 공백을 하나로 줄여 비교한다(글자 안에 태그가 있으면 붙여서 본다).
   - 영문이 서한에 글자 그대로 있는가(` […] ` 는 조각마다). 회신과 판단이 바뀌지 않았는가. 다른 위반의 문장이 섞이지 않았는가. 번호·이름표·조항이 맞는가.
   - 국문에 그 영문에 없는 사실·평가·원인 설명이 없는가. 뜻이 바뀌게 더하거나 뺀 것만 반려한다.
   - `drop` 이 회신·판단 칸에 없는 사실까지 지우지 않는가(회신 날짜는 괜찮다).
   - `none` 은, 경고서한이면 서한에 정말 회신이 없는가(`against` 도 적는다. `경고서한을 못 찾음` 카드는 `FDA 공식 서한` 이어야 닫힌다), 483 이면 사례와 문제가 정말 다른가(표의 후보와 원문은 `prepare` 를 다시 돌리면 나온다. 이미 있는 `reply.json` 은 덮어쓰지 않는다).
   - `fda483` 은 관찰과 사례의 문제가 정말 같은가. 저장된 원문끼리 견주고 `against` 는 `저장된 본문`. 스캔한 483 PDF 까지 열 필요는 없다.
4. `F/reply_check.json`. `reply.json` 의 모든 카드가 있어야 한다.
   ```
   {"issue": "<D>", "by": "회신 칸 교열 <D>", "reply_sha256": "<2의 값>",
    "cards": [{"kind": "wl|own|fda483|none", "card_id": "…", "result": "pass|reject|unread", "against": "FDA 공식 서한|저장된 본문", "reason": "", "note": "", "url": "연 주소"}]}
   ```
   `reject` 는 `reason` 필수. `against` 는 실제로 견준 것을 적는다(`pass` 에 필수). 서한이 열리지 않으면(403·429 등) 우회하지 않고 `reply_stage.py letter $F <카드>` 의 저장된 본문과 견준 뒤 `저장된 본문` 이라고 적는다. 둘 다 없으면 `unread`. 통과했지만 남길 말은 `note`.
5. `python company/editorial/reply_stage.py finish $F`
   - exit 0: `copyedit.json` 이 `완료` 가 됐다. `reply_check.json`·`copyedit.json` 을 커밋·push 하면 **반납**이다. 이어서 `company/editorial/copyedit.md` 4번의 3(브릿지 요청)을 한다.
   - exit 3 인데 `못 채움` 이 모두 `경고서한을 못 찾음` 이면 재작업이 풀 수 없다. 바로 `finish $F --last` 로 반납한다.
   - 그 밖의 exit 3: 남은 카드가 있다. `cp F/reply.json F/reply.r1.json` · `cp F/reply_check.json F/reply_check.r1.json` 하고 `reply_check.json` 과 두 사본을 push 한 뒤 끝낸다. 12:40 이 고친다.
   - exit 2: 본문이 통과하지 않았다. 쓰지 않고 보고한다.

## 재작업 (12:40, 기자와 같은 규칙)
`copyedit.json` 이 `완료` 면 끝낸다. `reply.json` 이 아예 없으면 기자 절 3~8 을 12:55 까지 한다. `reply_check.json` 이 있으면 `reject`·`unread` 카드와 `finish` 가 비었다고 한 카드만 고친다. 통과한 카드는 건드리지 않는다. 그 밖(교열이 아직 안 봄)이면 끝낸다.

## 교열 2차 (13:00)
`copyedit.json` 이 `완료` 면 끝낸다. 13:03 까지 기다려도 `reply.json` 이 1차와 같으면 다시 대조하지 않고 `reply_check.json` 도 그대로 둔 채 `finish --last` 로 간다. 달라졌으면 `check` 가 알려 주는 `1차와 달라진 카드` 만 대조하고(바뀐 줄은 `git diff --no-index $F/reply.r1.json $F/reply.json`, 대조는 카드 전체) 나머지는 1차 판정을 옮기고 `note` 에 `1차 판정` 이라고 적어 `reply_check.json` 을 새로 쓴다. 1차 판정이 없으면 모두 대조한다.
그다음 `reply_stage.py finish $F --last` → `reply_check.json`·`copyedit.json` 커밋·push = **반납**(늦어도 13:15). 이어서 "교열" 5번처럼 브릿지 요청을 한다. `--last` 는 빈 카드가 남아도 exit 0 이므로 보고에는 출력에 나온 빈 카드를 적는다. 남은 카드는 비고 까닭이 `copyedit.json` 의 `reply.blank` 에 남는다.

## 그 뒤는 코드가 한다
- `grm-web-publish` 가 이 브랜치의 `reply.json`·`reply_check.json` 을 읽어 통과한 카드를 확인 기록과 함께 `web/data/reply_cards.json` 에 넣고 같은 발행 PR 에 담는다. 교열이 본 파일과 같은가(sha256), 쓴 쪽과 대조한 쪽이 다른가, 인용이 저장된 원문에 있는가, 그 카드의 서한인가를 다시 본다.
- 대조·시간·자료 때문에 못 채운 카드가 있으면 발행 PR 본문 맨 위와 이슈 `[회신 칸] D 호에 빈 카드가 있습니다` 에 이름과 까닭이 나온다. 서한에 회신이 없는 등 실을 것이 없는 카드는 PR 본문 아래쪽에만 적는다. 발행 PR 은 그대로 만들어진다.
- `본문 통과` 에 머문 호는 자동으로 나가지 않는다. 종합상황실 14:15 확인이 이슈로 알린다.

## 손으로 할 때 (티로 대장)
- `본문 통과` 에서 멈춘 호를 회신 칸을 기다리지 않고 내려면: `grm-delta-bridge` 를 손으로 실행해 `publish_date` 를 적고 `without_reply` 를 켠다(기본 꺼짐, 예약·push 실행은 켤 수 없다). 까닭까지 기록에 남기려면 그 브랜치에서 `python company/editorial/reply_stage.py finish company/run/<D> --last` → `copyedit.json` 커밋·push. 남은 카드는 비고 까닭이 남는다.
- 빈 카드를 승인 전에 채우려면: 발행 PR 브랜치에서 `web/reply_cards.py add 초안.json` 뒤 원문과 대조한 사람이 `approve`. 싣지 않으려면 `none`. 쓴 사람이 스스로 확인하지 않는다.
- 발행 요약의 `대조 필요` 서한: FDA 공식 페이지에서 FEI 와 실사 날짜 문장을 읽는다. 둘 다 있으면 `web/data/firm_aftermath.json` 의 `confirmed` 에 `{"fei","inspection_end","basis","read"}` 를, FEI 가 없으면 `{"skip": 이유, "read"}` 를 서한 주소 끝부분 이름으로 적는다.
- 서한 본문은 DB 의 공개 지적에서 직접 읽는다(`reply_letters.py`). `경고서한을 못 찾음` 이면 그 서한의 지적이 아직 없거나 국문 번역 전이라 공개되지 않은 것이다. `web/data/findings_docs.json` 은 지적 3건 미만 문서를 싣지 않으므로 있고 없음을 이것으로 판단하지 않는다.
- 새 사례를 찾을 때: `python reply_letters.py --cases --out 파일` → `python reply_candidates.py <D> --new --letters 파일`.

## 하지 않는 것
이름만 같은 서한 잇기 · 공개 기록이 없는 것을 '조치 없음'으로 쓰기 · 확인 전 공개(`GRM_REPLY_PREVIEW` 는 로컬 확인용) · 발행본(`web/data/briefs`) 고치기 · main 에 push·머지 · PR 만들기 · 운영 DB 쓰기.
보고는 다섯 줄 안: `완료|재작업 대기|보류|실패` · 호 · 카드 수(통과/반려/못 읽음) · 비운 카드와 까닭 · `이의:`.
