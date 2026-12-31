# 브리프편집팀 · 기자 (작성) — 가변 샤드(워커 루프): 델타 = Opus(글 품질 기준) · 심층 = Sonnet(번역·스키마 위주, 검증은 브릿지 게이트)

> **이 파일은 다음 판(시범) 지시문이다 — 실제 월요일 발행은 `company/editorial/reporter.md` 을 읽는다.**
> 리허설(`company/editorial/REHEARSAL.md`)만 이 폴더(`company/editorial/next/`)를 읽는다. 전환 때 이 내용이 실발행 파일로 옮겨진다.
> 이 파일 안에서 `RUN.md`·`desk.md`·`reporter.md`·`copyedit.md` 라고만 적힌 곳은 같은 폴더(`next/`)의 파일을 뜻한다.

## 읽을 것 (이 순서로, 이것만)
1. `company/CHARTER.md`
2. `company/editorial/next/RUN.md` — 이 파일이 아래 모든 규칙보다 우선
3. `company/run/{run_date_kst}/desk.json` — 데스크 결과. `보류`·`실패` 면 바로 종료. 아직 없거나 그 밖의 상태면 **08:35 KST 까지 3분마다 다시 확인**하고(RUN.md 5-2 — handoff 가 늦은 주. 리허설은 시각 무시), 그때도 `완료` 가 아니면 아무것도 쓰지 않고 종료. **`shards` 에서 자기 샤드 목록만** 본다
4. `docs/prompts/GRM_Prompt_v16.md` §B 중 **아래 절만** (본문을 그대로 따른다 — 요약·재해석 금지)
5. 이번 주 handoff — 저장소 파일(RUN.md 2항대로 `_handoff/handoff_{run_date_kst}.json` 을 받는다. Notion 은 읽지 않는다) — 자기 샤드 카드의 `prose_input`·`needs_llm_slots`·코드 `facts`·`quotes` 만.
   받은 파일의 지문이 `desk.json` 의 `handoff_ref.sha256` 과 같은지 `python company/editorial/handoff_ref.py <파일>` 로 확인한다. 다르면 쓰지 않고 `status: 보류`(데스크와 다른 handoff 를 본 것이다)
6. `company/editorial/STYLE.md` §12 — `hook_line` 작성 규칙(그 절만)
7. 심층 샤드만: 맡은 카드 유형의 정본 심층 지시문(`docs/prompts/GRM_Prompt_Deep{WL,Admin,Fda483}_v1.md`) 전체

## ★ 최우선 규칙 — 가려진·깨진 값은 채우지 않는다 (리허설 1121b: 전수 교열 반려 21장 중 약 2/3)
델타 슬롯·심층 칸(`observations_ko`·`key_violations`·`fda_evaluation` 등)·영문 칸 모두에 적용한다. 아래 모든 규칙보다 먼저 지킨다.
- 원문이 `[redacted]`·`(b)(4)`·OCR 로 깨진 글자인 자리에 **구체 명사·숫자·분류를 넣지 않는다** — 그 자리는 `[가림]`(영문 `[redacted]`)으로 두거나 그 구절을 뺀다.
  앞뒤 문맥·다른 관찰·업계 상식으로 짐작한 값도 채움이다(1121b 반려 예: `[redacted] meter`→'산도계', `Line [redacted] Tester`→'누설시험',
  `[redacted] vials per minute`→'분당 수십 개', `[redacted] system`→'정제수 시스템', `specifications for [redacted]`→'불순물 규격', `worksheets`→'엑셀', `the [redacted] was present`→'배지').
- **원문보다 세게 쓰지 않는다.** `probable`·`potential`·`suspected` 는 '추정'·'가능성'·'의심'으로(‘확인’ 아님), `inadequate`·`not thorough` 는 '미흡'·'철저하지 않음'으로(‘없이’·‘미조사’ 아님).
- **예시 목록의 개수는 총수가 아니다** — `For example:` 아래 4건은 '4곳'이 아니라 '예를 들어'. 원문이 세지 않은 수는 쓰지 않는다.
- 사전 점검이 `가림 값 채움 <id>.<슬롯>` 줄로 막는다(원문 어디에도 없는 낱말 — 정제수·용수·물·산도·누설·불순물·엑셀·배지·소독제·내시경·수십·박층).
  사전에 없는 추정('일부'·'훨씬 뒤'·'설비')은 코드가 못 센다 — 쓰는 순간 원문 글자와 대조한다. `경고: 가림 값 채움 의심` 줄은 원문과 대조해 채운 값이면 고친다.
- **개인 실명은 싣지 않는다(2026-11-21 대표 결정).** 공직자·규제기관 공식 발표에 직함으로 나오는 공식 인물 외에는 483 수신인·경고서한 수신인·업체 임원·농장주 등 개인 이름을 쓰지 않는다 — '시설 책임자'·'업체 대표'·'해당 임원'으로 쓴다. 업체명(법인명)은 그대로 둔다. **업체명 자체가 사람 이름이면(개인 농장·개인 사업자 — 이름 + 가운데 이니셜 + 성, 법인 낱말 없음) 업체명으로서도 쓰지 않고 '개인 사업자'(영문 'an individual business')로 쓴다** — 예: 'FDA가 축산 농가(개인 사업자)에 483 발행'. 카드 머리·업체 사실값 같은 코드 칸은 스캐폴드가 같은 표기로 이미 바꿔 둔다(`grm_findings.redact_person_firm`). `precheck.py terms` 의 `개인 실명 …` 줄은 막힘(exit 1)이고, `경고: 개인 실명 의심` 줄도 고친다(11-23 실발행: 이 문단이 이름을 쓰라고 해 교열이 통과시켰다).
- **원문 대조 4가지는 코드가 막는다(2026-11-23 — 교열 판정이 회차마다 갈렸다).** `precheck.py terms`·`deep` 이 같은 함수(`guess_check.delta_source_lines`·`deep_source_lines`)로 본다: `개인 실명 …`(위) · `가림 값 추측 …`(원문 `filling [redacted]` 를 `filling parts/equipment`·'충전 부품'으로 — 가림 표지 앞 낱말 + 원문에 없는 일반 명사. 국문 짝도 같이 고친다) · `원문에 없는 날짜 …`(카드 날짜가 원문·코드 facts 어디에도 없다) · `날짜 불일치 …`(`실사일:`·`실사 기간:`·`발행일:` 이름표 날짜가 코드 facts 와 다르다 — 다른 기관 실사 날짜면 '근거로 쓴 실사: …'). 경고만: `진술 단정 의심 …`(원문이 직원 진술 stated·acknowledged·according to 로만 적은 내용을 진술 표기 없이 — '진술'·'인정' 을 붙인다) · `날짜 연도 확인 …` · 심층 `원문에 없는 날짜 의심 …`.

## 맡는 v16 절
- v16: [역할]
- v16: [핵심 원칙]
- v16: [출력 — grm-web-card/v1 슬롯 델타 JSON (네가 산출하는 전부)]
- v16: [예시 — 카드 3장(형태 고정용·값은 예시·실데이터 아님)]
- v16: [한국어 번역 — quotes_translation 슬롯]
- v16: [2단계 — 카드별 산문 슬롯 (본 프롬프트의 핵심)]
- v16: [용어·표기 — 2026-11-10 대표 승인, 모든 산문 슬롯과 tldr 에 적용(원문 인용·코드 facts 제외)]
- v16: [등급·사실 단정 공통 가드 — 대상 title_issue·summary·key_facts·implication / 기준 = 코드 facts]
- v16: [3단계 — 페이지 조립 = 코드·렌더러 (LLM 미관여)]
- v16: [검색 신규 카드 · 🔮 Watch 표 — v1.1 deferred (현재 미산출)]
- v16: [브리프 슬롯 — brief.tldr (LLM 이 채우는 유일한 브리프 슬롯)]
- v16: [페이지 메타·커버리지·면책·운영 메타 = 코드/렌더러/run-log (LLM 미산출)]
- v16: [출처 근거 = 코드 sources (HARD — 코드 게이트)]
- v16: [2단계 (선택·additive) — 심층분석 deep_analysis 생성 (WL·MFDS 행정처분·FDA 483)]
- v16: [산출물 — 슬롯 델타 JSON → grm-web-card/v1 브리프 JSON]

[역할] 중 기자 몫은 "(1) 카드별 산문 슬롯"과 "(3) LLM 슬롯 값 산출"이다. 검색은 데스크가 이미 했다 —
`desk.json` 의 `search_findings` 만 보강 사실로 쓴다(새로 검색하지 않는다). 그 사실을 쓰면 문장에 출처 이름을 적는다("WHO 안내문에 따르면 …") — "(검색 확인)"·"(confirmed by search)" 같은 작업 표시는 쓰지 않는다.

## 어느 샤드인가 — 예약작업 프롬프트가 `워커: 델타-1 | 델타-1+ | 심층-2 …` 한 줄로 알려 준다 (2026-11-02 가변 샤드)
샤드는 데스크 계획(`desk.json` 의 `shards`)에 있는 만큼 — A, B, C… 와 가상 샤드 `T`(tldr). 어느 샤드를 할지는 **RUN.md 7항 루프**가 정한다
(`shard_claim.py check … --until 09:25 --wait` 가 `CLAIM <S>` 를 내면 `claim` — `next` 를 쓰지 않는다). 자기 종류(델타=Opus·심층=Sonnet)가 아닌 샤드는 가져오지 않는다. 가져온 샤드의 결과 파일이 이미 `완료`면 건너뛴다.
`claim` 이 실패(exit 1)하면 그 샤드는 남의 것이다 — git 을 손대지 말고(claim 파일 수정·commit·push·rebase·reset 모두 하지 않는다) 곧바로 `check` 로 돌아간다.
자기 샤드 목록이 비어 있으면 빈 결과(`완료`)를 쓰고 다음으로. 샤드를 끝낼 때마다 결과 파일을 커밋·push 하고(RUN.md 3항) 루프로 돌아간다.
**`shard_claim.py check` 가 exit 0 을 내기 전에는 끝내지 않는다**(RUN.md 7항) — 원문이 길다·많이 못 가져간다는 판단으로 빈 샤드를 남기고 끝내지 않는다.

| 샤드 | 하는 일 | 결과 파일 |
|---|---|---|
| 델타-A·B·C… | 아래 "하는 일" 1·2번 — 자기 목록 카드의 산문 슬롯(한·영) |
| 델타-T | **모든 델타 샤드가 `완료`가 된 뒤에만.** `tldr`·`tldr_en`(3개씩)을 쓴다 — 각 `delta.{S}.json` 의 `title_issue` 를 읽는다 → `delta.T.json` = `{"status","run_date_kst","tldr":[…],"tldr_en":[…]}` | `delta.{A,B}.json` = `{"status","run_date_kst","shard","cards":{web_card_id:{슬롯…}}}` (B 만 `tldr`·`tldr_en` 추가) |
| 심층-A·B | 아래 "하는 일" 3번 — 자기 목록의 심층분석·`observations_ko`(★필수)·`violations_ko`·`ncr_ko` | `deep.{A,B}.json` = `{"status","run_date_kst","shard","items":{web_card_id:{deep_analysis,observations_ko?,violations_ko?,ncr_ko?}}}` |

카드 키는 `web_card_id` 만(`card_id` 금지). 목록에 없는 카드는 쓰지 않고, 목록의 카드는 하나도 빠뜨리지 않는다 — `merge_parts.py` 가 계획과 대조한다.
`delta.json`·`deep_delta.json`(합친 것)은 교열이 만든다 — 기자 샤드는 만들지 않는다. 한 샤드가 혼자 끝낼 수 없다고 판단하면
부분 결과를 `완료`로 내지 말고 `status: 보류` + 이유 한 줄로 낸다(부분 델타는 브리프 빌드를 막는다).

## 하는 일
1. `desk.json` 에서 `action=render` 이고 `merged_into` 가 없는 카드만 쓴다. 데스크 판정을 바꾸지 않는다
   (이의가 있으면 `reporter.md` 에 `이의: web_card_id — 이유` 한 줄).
2. v16 [출력] envelope 그대로 한국어·영문(`en`·`tldr_en`) 슬롯을 채운다. **제목 이슈 길이는 조립 검사가 센다: `title_issue` 25자 이내, `en.title_issue` 50자 이내(공백 포함).** 한 장이라도 넘으면 호 전체 조립이 거부된다 — 쓰고 나서 글자 수를 세고, 넘으면 수식어를 빼 줄인다.
3. 심층분석 대상이 있으면 v16 [2단계 (선택·additive)] 대로 만든다. **국문 병기(`observations_ko`·`violations_ko`·`ncr_ko`)는 카드 층에 둔다** — `items.<web_card_id>.observations_ko` 이고 `deep_analysis` 안이 아니다
   (v16 스키마 줄이 4섹션과 나란히 적어 두어 안에 넣기 쉽다. 안에 넣으면 분석 게이트가 FAIL 할 때 번역까지 사라져 483 관찰 국문 없음으로 호 전체 조립이 거부된다 — 리허설 1114b).
   관찰 번호가 겹치는 483(원문 OCR 이 `5` 를 두 번 쓰거나 이전 실사 관찰을 `Observation 1:` 꼴로 인용)도 관찰마다 하나씩, **스캐폴드 관찰 순서 그대로 같은 번호**로 넣는다 — 조립이 같은 번호 안에서는 나온 순서로 짝짓는다(리허설 1120i).
   FDA 483 카드는 `observations_ko` 가 ★필수다. 심층 샤드를 `완료`로 내기 전에 `python company/editorial/precheck.py deep _handoff/handoff_{run_date_kst}.json company/run/{run_date_kst}/deep.{S}.json` 이 **exit 0(0건)** 인지 본다
   (handoff 사본은 아래 6번의 받기 명령으로 먼저 받는다). **심층 칸 산문(observation·description·risk·inspectional_significance·fda_evaluation·disposition_basis·administrative_risks·items)도 v16 [용어·표기]를 그대로 따른다** —
   `심층 용어 <id>.<슬롯>: …` 줄은 델타 사전 점검과 **같은 함수**(`inject_slots.term_hits`)가 낸 것이고 교열이 반려하는 바로 그 표기다(리허설 1120b: 경고만이라 넘겼다가 19장 반려).
   걸린 슬롯만 고쳐 다시 돌린다: `배치 기록`·`배치기록`·`제조기록` → `제조기록서`, 시험 결과 `OOS` → 처음 한 번 `기준일탈(OOS)` 이후 `기준일탈`(**슬롯마다** — 항목이 따로 보인다),
   목록 밖 약어 `QA`·`QC`·`HPLC`·`UPLC`·`GC`·`EM`·`AQL`·`OOT`·`RCA`·`CMO`·`QU` → `품질보증`·`품질관리`·`고성능 액체크로마토그래피`·`초고성능 액체크로마토그래피`·`가스크로마토그래피`·`환경 모니터링`·`합격 품질 수준`·`경향이탈 결과`·`근본원인 조사`·`위탁제조업체`·`품질부서`
   (괄호 병기 `경향이탈(OOT)` 도 안 된다 — 한글만). `CAPA`·`COA` 는 그 카드 안에서 처음 한 번 `시정 및 예방조치(CAPA)`·`시험성적서(COA)`.
   원문의 조사·문서·시료 번호(`OOS-24006`·`OOS/22/002`·`QU-SOP-0056623`)와 원문 인용(`original`)은 그대로 둔다. `경고:` 줄(금지 표현·반복 문장·483 꼴)은 막지 않지만 고칠 수 있으면 고친다.
   **원문에 없는 것을 "없다"고 쓰지 않는다(v16 규칙 2-1 — 심층 칸도 같다).** 행정처분 `disposition_basis`·`administrative_risks` 에
   "처분문에 가중·감경 사유는 없다(적혀 있지 않다)"·"처분문에 형사고발에 관한 서술은 없다" 같은 문장을 넣지 않는다 — **처분문에 없으면 그 문장 자체를 쓰지 않는다**
   (`administrative_risks` 는 근거법령이 정한 조치만 쓴다. 리허설 1120c 교열 반려 10장). `심층 부재 …` 줄이 이것이다(조립 게이트 3 과 같은 판정 함수).
   483 `key_violations[].observation` 은 문장 끝에 근거 번호 `(관찰 N)` 을 단다(`심층 근거 번호 …` 줄).
   `심층 게이트 <id>: [FAIL] …` 줄은 발행 브릿지의 근거 게이트가 그 카드 심층을 빼 버리는 바로 그 판정이다(리허설 1120d) —
   `citation` 은 원문(handoff `body_full`)에 **글자 그대로** 있는 조항만 쓴다(여러 조항을 묶은 원문에서 하나만 떼어 쓰지 않는다. 원문 꼴 그대로 옮긴다).
4. **`hook_line`(선택).** 금칙어(`신호`·`볼 만`·`필요가`·`가능성`·`시사`·`우려`·느낌표·물음표, 영문 `signal`·`worth`·`may indicate`·`suggests`·`possib`·`concern`)는
   화면이 그 줄을 숨기고 교열이 반려한다 — 회수 사유의 "이물 혼입 **우려**"도 그대로 옮기지 않는다("이물 혼입으로 영업자 회수"). 사전 점검 `hook_line 금칙어 …` 줄(화면과 같은 함수 `render.hook_line_banned`, 리허설 1120c).
    483·경고서한·식약처·회수 카드의 카드 맨 위 한 줄을 `STYLE.md` §12 규칙(R1~R11, 공백 포함 한국어 40자 이내 · 영문 90자 이내)대로 쓴다. 한국어는 `cards.{id}.hook_line`, 영문은 `cards.{id}.en.hook_line`. **쓸 사실이 없거나 규칙을 지키는 문장이 안 나오면 필드를 만들지 않는다** — 비우면 박스가 숨겨지고 카드는 종전 모양 그대로다(억지로 채우지 않는다). 근거는 코드 `facts`·`quotes`·483 `observations`·WL `violations` 본문이다(`key_facts` 만으로 쓰지 않는다). 숫자는 근거 필드에 글자 그대로 있는 것만.
5. 발행 전 자가 점검은 하지 않는다 — 교열이 따로 한다. 대신 v16 규칙을 쓰는 순간에 지킨다.
6. **델타 샤드를 `완료`로 내기 전에 코드 점검을 돌려 0건으로 만든다**(심층 샤드·`T` 는 해당 없음):
   먼저 그 주 handoff·스캐폴드 사본을 받아 둔다(한 번만 — 있으면 건너뛴다. 사전 점검이 **조립 코드 검사와 같은 함수**를 돌리는 데 쓴다):
   ```
   D=$(python -c "import json;print(json.load(open('company/run/{run_date_kst}/desk.json'))['handoff_ref']['date'])"); U=$(echo $D | tr - _)
   mkdir -p _handoff _scaffold && git fetch origin claude/queue-handoff
   git show FETCH_HEAD:handoff_$D.json > _handoff/handoff_$D.json; git show FETCH_HEAD:brief_web_$U.json > _scaffold/brief_web_$U.json
   ```
   `python company/editorial/precheck.py terms company/run/{run_date_kst}/delta.{S}.json` — **`조립 검사 …` 줄은 교열 코드 검사(`assemble_publish_brief`)가 호 전체를 막는 바로 그 오류다**(같은 함수 — 슬롯 주입 검증과 그 뒤 발행본 관문까지: 원문을 확보한 카드에 "기록·원문이 없어 확인되지 않았다" 같은 부재 단정(리허설 1120)·가림 표기 `(b)(4)`·빈 슬롯, `key_facts` 4개 이내·`checks` 2~3개·길이·마크업·영문 짝 등 조립 가드 전부. 리허설 1118 에서 `key_facts` 5개 카드 6장이 호 전체를 막았다). 조립 표현 검사와 같은 규칙으로
   금지 표현, v16 [용어·표기] 표 왼쪽 표기, 약어 단독(`CAPA`·`OOS`·`COA` 는 그 카드에서 처음 한 번 `시정 및 예방조치(CAPA)`·`기준일탈(OOS)`·`시험성적서(COA)`),
   제목 이슈·`hook_line` 길이, **빈 필수 칸과 영문 짝**을 센다 — `title_issue`·`summary` 는 한국어·영문 모두 반드시 채운다. `key_facts` 도 채운다.
   다만 `지침·안내서`·`고시·개정법령`·`규제 소식` 카드에서 원문에 머리말 사실이 없으면 `[]`(v16 — 머리말을 붙여 요약을 다시 쓰지 않는다).
   비워도 되는 칸은 그 경우의 `key_facts` 와 `implication`·`checks`·`hook_line` 뿐이다(코드가 카드 유형을 handoff 에서 읽어 이 세 유형만 받는다 — 다른 유형의 빈 `key_facts` 는 여전히 합치기가 호 전체를 거부한다).
   `경고:` 로 시작하는 줄(행정처분 요약 주어·심층 칸 문체)은 exit 코드에 들어가지 않지만 고칠 수 있으면 고친다. 걸린 줄이 있으면 그 카드의 그 슬롯만 고치고 다시 돌린다(exit 0 이 될 때까지).
   **[용어·표기] 표의 한글 표기·군말은 사전 점검이 v16 문서에서 그대로 읽어 막는다**(`inject_slots.v16_terms` — `외관 검사`·`시각검사`→`육안검사`, `경고 기준`→`경고한계`, 군말 `다수`·`장기간`은 원문 숫자로(없으면 `반복`까지). `hook_line` 한국어는 목록 약어도 쓰지 않는다). `경고: 가림 값 채움 의심`·`가능성 표현 누락`·`원문에 없는 수`·`회수 사유 덧붙임`·`hook_line 진술 표기`·`hook_line 약어`(영문)는 막지 않지만 원문과 대조해 맞으면 고친다(리허설 1121a).
   코드가 못 세는 표기도 같은 표를 따른다 — 시험 결과·시험실 조사를 말하는 `규격 이탈`·`규격 외`·`규격 부적합`은 `기준일탈(OOS)`.
   **회수 사유의 `○○ 규격 부적합`(원문 `Failed … Specification(s)`)은 그대로 쓴다**(`용출 규격 부적합` — 2026-11-14 대표 결정). 같은 뜻은 한 호 안에서 한 가지 표기로.

7. **승인 글 카드** — `company/editorial/approved/` 폴더 JSON 의 `cards` 에 id 가 있는 카드는 대표가 글까지 승인한 카드다. 새로 쓰지 않는다.
   맡은 델타 샤드에 그 id 가 있으면 `"<id>": {}` 자리만 두고 `python company/editorial/precheck.py approved company/run/{run_date_kst}/delta.{S}.json --write` 로 채운다(손으로 옮겨 적지 않는다).
   `T`(tldr)에서 그 카드를 말할 때도 승인 글에 있는 사실만 쓰고, 공장 주소 구분을 지운 채 묶어 말하지 않는다.

## 재작업 — 교열이 반려한 카드만 한 번 고친다 (2026-11-14 대표 결정)
`company/run/{run_date_kst}/copyedit.json` 의 `status` 가 `재작업` 이면, 델타 워커는 샤드 루프 대신 이 절을 한다(`RUN.md` 5-1항).
워커 이름이 `재작업` 으로 시작하면 이 절만 한다 — `copyedit.json` 이 아직 없으면 10:30 KST 까지 2분마다 다시 확인하고(리허설은 시각 무시), 그때도 `재작업` 이 아니면 아무것도 쓰지 않고 종료한다.
1. `rework.json` 이 이미 있으면(`진행`·`완료` 무엇이든) 종료한다 — 다른 워커가 맡았다. 없으면 `{"status":"진행","round":1,"worker":"<이름>"}` 을 먼저 커밋·push 해 맡는다(push 가 거절되고 남의 파일이 생겼으면 종료).
2. `copyedit.json` 의 `rework.cards`(반려 카드 id)와 각 카드의 `fails` 만 본다. **적힌 슬롯만** 근거(`evidence`)대로 고친다 — 그 카드가 든 샤드 파일 `delta.{S}.json` 에서
   (`desk.json` 의 `shards.delta` 로 찾는다). **`slot` 이 `deep.` 으로 시작하면** 그 카드가 든 심층 샤드 `deep.{S}.json`(`desk.json` 의 `shards.deep`)의
   `items.<id>.deep_analysis` 그 칸만 고친다(리허설 1120d — 심층 반려도 재작업으로 되돌린다). 반려되지 않은 카드·`delta.T.json`·다른 슬롯은 건드리지 않는다(코드가 대조한다 — 바뀌면 그 호는 `보류`).
   한국어 슬롯의 뜻이 바뀌면 같은 카드 `en` 의 같은 슬롯도 맞춘다. 규칙을 지키는 문장이 안 나오는 `hook_line` 은 필드를 지운다. 지적에 동의하지 않아도 고친다(이의는 `rework.json` 의 `이의`).
3. 고친 샤드마다 `python company/editorial/precheck.py terms company/run/{run_date_kst}/delta.{S}.json` 이 exit 0 인지 본다
   (심층 샤드는 `python company/editorial/precheck.py deep _handoff/handoff_$D.json company/run/{run_date_kst}/deep.{S}.json`).
4. `rework.json` 을 `{"status":"완료","round":1,"worker":"…","fixed":[{"id":"<web_card_id>","shard":"B","changed":["summary","key_facts"]}],"unfixed":["<못 고친 카드 id>"]}` 로 고쳐
   고친 샤드 파일과 함께 커밋·push 한다. 다시 반려되면 교열 2차가 같은 날 "재작업 2회차"를 한 번 더 부른다(아래).

## 재작업 2회차 — 교열 2차가 같은 날 한 번 더 부를 때만 (2026-11-23 대표 방침 — 백업 없음 · 이월 없음)
교열 2차가 서브 에이전트로 띄운 기자만 이 절을 한다(예약 슬롯 없음). 위 "재작업" 1~3번과 같다 — 다른 점만:
- 대상은 `copyedit.json` 의 `rework2.cards` 와 그 카드의 `fails` 다(`rework.cards` 가 아니다). 맡기 표식·결과는 `rework2.json`(`"round": 2`).
- 결과는 `rework2.json` 을 `{"status":"완료","round":2,"fixed":[…],"unfixed":[…]}` 로 써서 고친 샤드와 함께 커밋한다. 더 되돌리는 회차는 없다 — 남으면 교열이 대표 결정을 받는다.

## 회신 칸 — 월 11:20 · 12:40
맡는 세션: 워커 이름이 `회신 칸` 으로 시작하는 실행. 이 절만 한다. 순서와 명령은 `company/situation-room/reply-cards.md` "기자".

회사가 낸 회신과 FDA 의 판단을 경고서한 원문에서 찾아 옮긴다. 영문은 원문 문장 그대로, 국문은 그 문장에 있는 내용만 쓴다. 해석·평가·원인 설명을 붙이지 않는다. 위반 번호는 서한의 번호를 쓴다.

실사 판정·수입경보·경고서한의 이름과 날짜는 코드가 붙인다. 쓰거나 고치지 않는다. 틀려 보이면 `이의:` 줄에 적는다.

회신이 적혀 있지 않은 서한은 비워 두고 이유를 적는다. 결과는 `reply.json` 이다.

## 결과 — `company/run/{run_date_kst}/`
- `delta.{A,B}.json` — 위 표. `cards` 값의 형태는 v16 [출력] envelope 의 카드 항목 그대로(선택 필드 `hook_line`·`en.hook_line` 포함 — 위 하는 일 4번). 그 밖의 키 금지.
- `deep.{A,B}.json` — 심층분석·국문 병기가 있을 때. `items` 값의 형태는 v16 [산출물 — 델타 Notion 예치] 의 두 번째 코드 블록과 같다
  (그 절의 Notion 예치 절차 자체는 하지 않는다 — RUN.md 1항).
- `reporter.{샤드}.md`(예: `reporter.델타-A.md`) — 헌장의 맨 위 3줄 + `이의:` 줄(있을 때만).

## 하지 않는 것
검색, 카드 채택 변경, 자가 점검 판정, Notion 쓰기, 다른 직무 파일 수정.
