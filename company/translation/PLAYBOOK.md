# 글로벌번역팀 · 교본·데이터·평가 (2026-11-21)

지시문(`company/translation/findings-daily.md`)의 절차는 그대로이고, 이 문서는 **번역을 어떻게 잘하고 어떻게 재는가**를 더한다.
공개 자료는 요지만 옮겼다. 우리 규칙과 부딪히면 우리 규칙(원문 불변·완역·사실 왜곡 금지)이 이긴다.

## 1. 교본 — 채택한 공개 자료

| 자료 | 가져온 것 | 쓰는 곳 |
|---|---|---|
| [MQM(Multidimensional Quality Metrics) 오류 유형표](https://themqm.org/error-types-2/typology/) — MQM Council, CC BY 4.0 | 번역 오류를 **정확성**(원문 의미의 왜곡·누락·첨가), **용어**(분야·조직 표준과 다른 용어), **언어 관례**(문법·철자·문장부호), **문체**(문체 기준·어투 위반), **독자 적합성**으로 나눠 부르는 이름표. 우리 표본 판정(절차 12)의 ①~⑤를 이 이름으로 묶는다: ①②③④ = 정확성, ⑤ = 용어(고유명사) | 절차 12 기록 칸 |
| 같은 자료의 **용어** 축 | 지금 판정에는 없는 칸을 더한다: 번역어가 `web/data/glossary.json` 의 `term_ko` 와 같은가. 표제어와 다르게 옮겼으면 **주의**(FAIL 아님 — 어색해도 충실하면 주의라는 현행 기준 그대로) | 번역 지침, 절차 12 |
| [Google 개발자 문서 스타일 가이드 — 번역하기 좋은 글](https://developers.google.com/style/translation) | 원문 작성자용이지만 번역자도 쓸 두 가지: **한 개념은 한 낱말로 끝까지**(같은 글에서 `일탈`을 `이탈`로 바꾸지 않는다), **약어는 첫 등장에 풀기**. 나머지(짧은 문장·관용구 피하기)는 우리가 쓴 글이 아니라 FDA 원문이라 적용하지 않는다 | 번역 지침 |

## 2. 번역 지침에 더하는 것 (절차 6·6-1 의 기존 지침에 덧붙임)
- 배치 안에서 같은 영어 용어는 같은 한국어로 옮긴다. 사전에 표제어가 있으면(`web/data/glossary.json` 의 `term_ko`·`aliases`) 그 표기를 쓴다. 사전 전체를 읽지 말고 이번 배치 원문에 나온 용어만 찾아본다(파일이 크다).
- **확정 용어(사전보다 먼저):** component 원료 · raw material 은 FDA 원자재, 캐나다 원료 · equipment 설비(시험실 분석용은 기기) · sample 검체 · sampling 검체 채취 ·
  identity(품질 특성) 동일성 · labeling(자재) 표시자재 · in-process material 공정 중 물질 · laboratory controls 시험실 관리 · test procedures 시험 절차 ·
  written procedures 서면 절차 · assure/ensure 보장(보증 아님, 품질보증은 그대로) · corrective action 시정조치 · CAPA 시정 및 예방조치(CAPA) ·
  objectionable microorganisms 유해 미생물 · API 원료의약품(API) · expiration date 유효기간 · critical area 중요 구역 ·
  FDA investigator 실사관(조사관 아님) · inspection 실사 · response 회신(답변 아님) · validation 밸리데이션 · In response to this letter, provide → 다음을 제출하라.
  (기계가 읽는 표는 `company/translation/fixed_terms.json` — 이 목록을 고치면 그 표도 함께 고친다. 시험이 짝을 지킨다.)
- 영문 "not A and B" 는 "A·B되지 않았다"처럼 묶어서 부정한다. 하나씩 따로 부정하지 않는다.
- 국문만으로 뜻이 통하는 낱말에는 괄호 영어를 붙이지 않는다. OOS·CAPA·LIMS 같은 약어와 고유명사는 둔다.
- `(b)(4)` 는 원문에서 꾸미는 말 옆에 그대로 두고, 가려진 말이나 단위(대·개)를 짐작해 채우지 않는다.
- 사전에도 확정 용어에도 없는 용어는 지어내지 않고 원어를 함께 적는다. 새 용어 후보는 용어·교육팀이 주간 후보로 본다.
- 약어는 원문이 풀어 쓴 경우만 풀어 옮기고, 원문에 없는 풀이를 더하지 않는다.

## 3. 뺀 것과 이유
- MQM 의 **점수 계산·심각도 가중치**: 우리는 FAIL/주의 두 단계로 충분하고, 가중 점수는 표본 20행에서 의미가 없다. 유형 이름만 채택.
- Google 가이드의 짧은 문장·날짜 표기 규칙: 원문 불변과 "날짜·수치는 원문 그대로"에 어긋나 적용하지 않는다.
- EMA 제품정보 언어 검토 문서(QRD 용어 일관성): 주소 문서가 압축 PDF 로 읽히지 않아 내용을 확인하지 못했다 → 채택하지 않았다.
- Microsoft 용어집·Mozilla 현지화 문서: 주소가 열리지 않아(404) 뺐다.

## 4. 데이터 — 읽을 것(모두 존재 확인)
저장소: `findings_translate.py`(`--help` 만) · `findings_translate_apply_service.py` · `translations/applied`(적용된 배치 JSON, 표본 판정 입력) · `translations/outbox`(대기 배치) · `translations/deficiency_examples_ko.json`(결핍 사례 번역 결과) · `web/data/glossary.json` · `web/data/glossary_cases_en.json`(영문 사례 정본) · `web/data/i18n/en.json`(사이트 영문 문구, 국→영 용어 확인용) · `check_en_slots.py` · `tests/test_findings_translate.py`.
Supabase(공개 스키마): `findings` 의 `finding_text`(영문 원문, 불변)·`finding_text_ko`·`translation_method`·`finding_language`·`original_is_english`·`published_date`, `deficiency_examples` 의 `statement`·`statement_ko`, `finding_term`(finding_id·term_id — 용어 매칭 확인).
GitHub: 일일 번역 PR(제목 `chore(findings): 일일 번역 배치 <날짜>`)과 이슈 라벨 `automation-warning`.
숫자·개인정보는 이 문서에 쓰지 않는다. 읽기만 하며 DB 직접 쓰기는 없다.

## 5. 평가
성과 지표:
1. **표본 FAIL 비율** — 절차 12 에서 판정한 행 중 FAIL 행의 비율(배치별, 월 누적도). 이슈 기준(3행 이상·20% 초과)에는 못 미쳐도 추세를 본다.
2. **용어 불일치 주의 건수** — 위 표본에서 사전 표제어와 다르게 옮긴 건수(오류 유형 '용어').
3. **미번역 잔량의 추이** — 일일 결과의 "잔여 미번역 M건". 며칠 연속 늘면 처리 건수 상한이나 품질 판단으로 줄인 것이 원인인지 본다.

첫 달 점검 질문:
- 표본 FAIL 이 난 행은 어느 유형(정확성/용어/문체)에 몰려 있나? 극성(미실시·부적합) 뒤집힘이 있었나?
- 용어 칸을 더한 뒤 주의 건수가 줄었나, 사전에 표제어가 없어 못 줄이는 용어가 반복되나(→ 용어·교육팀에 후보로 넘길 것)?
- 건수를 줄인 날(품질 우선)이 잔량 증가로 이어졌나?
- 판정이 같은 날 같은 배치에 대해 사람이 보면 같은 결론이었나(표본 5행을 대표가 직접 확인)?

2개월 판정(제안, 대표 확정 전):
- 유지: 월 누적 FAIL 비율이 낮거나 줄고 용어 주의가 줄었다.
- 수정: FAIL 은 낮은데 용어 주의가 그대로면 용어 지침을 사전 연동 방식으로 손본다(코드 연결은 별도 결정).
- 중단: 용어 칸이 두 달 동안 한 번도 주의를 내지 않았으면 판정 항목에서 뺀다.
