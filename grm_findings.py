#!/usr/bin/env python3
"""FIND-1 M1 schema contract for GRM Findings intelligence.

This module intentionally does not run backfill or write to Supabase.  It freezes
the deterministic record contract that later exporter/backfill/dual-write steps
must satisfy.
"""

from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any


RAW_SIGNAL_SCHEMA_VERSION = "grm-raw-signal/v1"
FINDING_SCHEMA_VERSION = "grm-finding/v1"
# grm-finding-taxonomy/v2 change log (keep in sync with docs/specs FIND1_M1 §분류기 한계):
#   1) matching engine: ASCII keywords now use case-insensitive \b word-boundary regex
#      (with a simple trailing `s?` for plurals) instead of raw substring matching;
#      Korean keywords keep substring matching (no word-boundary concept in Hangul).
#   2) three categories had overly broad keywords narrowed to reduce false positives:
#      documentation_records, deviation_capa, qc_lab_controls (see FINDING_TAXONOMY below).
#   3) v1-tagged records already on disk remain valid; TAXONOMY_VERSIONS accepts both.
#
# grm-finding-taxonomy/v3 change log (2026-07-12 층화 감사 -- 실질 정확도 71%, wrong 25%,
# archive/findings_classification_audit_2026-07-12.md 전문 참조):
#   1) mechanism: FindingCategory gained an optional `patterns` field -- explicit regex
#      strings (compiled case-insensitively) checked alongside `keywords` for a category.
#      This lets a category express negative lookbehind / flexible-gap / alternation rules
#      that the plain word-boundary keyword engine cannot.
#   2) documentation_records: dropped the catch-all "written procedure" keyword (36% of the
#      25 wrong cases -- this category's own strict accuracy was 0%). Added a relaxed
#      `\bbatch\b.{0,40}\brecords?\b` pattern plus "master production and control record" /
#      "master production record" keywords for the CFR phrasing that "batch record" alone
#      could not reach.
#   3) computer_system_validation: replaced the rigid "computer system" keyword with two
#      patterns (`computer(ized)?s? (or related )?systems?` and `electronic data`) and moved
#      the category ahead of documentation_records (and hence also ahead of
#      process_validation/training_personnel) in match order. 컨트롤 타워 판정(648323af
#      충돌 해소): 21 CFR 211.68(b)는 본질적으로 컴퓨터화시스템 통제 조항이고 "master
#      production and control records"는 그 통제로 변경이 방지되어야 할 '대상'일 뿐이다 --
#      컴퓨터/전자데이터 신호가 있는 텍스트에서 기록 키워드는 항상 부차적이므로 CSV 우선.
#      data_integrity 만 여전히 CSV 보다 앞이다(electronic record 신호 선점).
#   4) aseptic_sterility_assurance: replaced the bare "sterile"/"sterility" keywords with a
#      pattern covering sterile/sterility/sterilized/sterilization/sterilizing while
#      excluding "non-sterile"/"non sterile" (negative lookbehind); added a "pyrogen(ic)"
#      pattern (21 CFR 211.94).
#   5) cleaning_validation: dropped the bare "cleaning" keyword (this category's strict
#      accuracy was 0%, both wrong-sample hits were equipment-design text with an incidental
#      trailing "cleaning" mention); added "cleaning procedure" keyword plus
#      residue(s)/carry-over patterns.
#   6) complaint_recall moved ahead of deviation_capa/contamination_control in match order
#      so "field alert"/"complaint" text is no longer intercepted by the more general
#      "investigation"/"contamination" keywords.
#   7) equipment_facility: added a "building" keyword; replaced the bare "facility" keyword
#      with a pattern that excludes "outsourcing facility" (a company-type name, not a
#      finding about physical facilities).
#   8) process_validation: added a "process parameter" keyword (redacted-text CFR variant).
#   9) v1/v2-tagged records already on disk remain valid; TAXONOMY_VERSIONS now accepts all
#      three. Category codes/labels/count (20) are unchanged -- only keyword/pattern/order
#      tuning within the existing categories.
#
# grm-finding-taxonomy/v4 change log (2026-07-12 v3 사후 재감사 -- 실질 정확도 89%, wrong 9건/
# unclassifiable 2건, archive/findings_classification_audit_v3_2026-07-12.md 전문 참조).
# No category is added, removed, relabeled, or reordered in v4 -- every change below is an
# additive keyword/pattern within an existing category. §5 후보1/2/3 그대로:
#   1) OCR 오탈자 내성 (표본에서 실제 확인된 2개 혼동쌍 한정 -- 광범위 퍼지매칭 아님):
#      - quality_unit_oversight: `\bqua[lJ1i]+ty\s+units?\b` 패턴 추가(소문자 l이 대문자 J/숫자
#        1로 오인식되는 "quaJity unit" 류; audit case 0a1df74a).
#      - aseptic_sterility_assurance: `sterih\b` 패턴 추가(선행 \b 없음 -- 실측 원문이 공백
#        탈락으로 "of sterile"이 "ofsterih"로 붙어버려 앞쪽 단어경계가 존재하지 않는다; "sterile"
#        의 "le" 가 OCR 로 "h" 하나로 뭉개진 확인된 손상 케이스, audit case 1b836c8a). 두 패턴 다
#        기존 non-sterile 부정어 lookbehind 를 유지한다.
#   2) 캐치올(other_quality_system)로 떨어지는 CFR 조항 어휘 공백 보강:
#      - quality_unit_oversight: "annual product review" 키워드 + `\bannual\w*\b.{0,40}\b
#        (?:review|evaluation)\b` 패턴(211.180(e) 연차제품검토, audit case 5ab99207 방향 --
#        단 그 실제 원문은 "annually"가 "aimually"로 추가 OCR 손상돼 있어 이 패턴으로도 이 특정
#        사례는 안 잡힌다; known_limitation 유지, 아래 v4 픽스처 참조).
#      - qc_lab_controls: "reserve sample"/"evidence of deterioration" 키워드 +
#        `\breserve\s+samples?\b` 패턴(211.170 보류샘플, audit case 8327eaeb -- 실측 확인).
#      - aseptic_sterility_assurance: `\bsmoke\s+stud(?:y|ies)\b` 패턴(무균공정 스모크스터디,
#        audit case d3f0bcd1 -- 실측 확인).
#   3) material_supplier_control 어휘 확장 + CPV 어순변형:
#      - material_supplier_control: "drug substance"/"excipient" 키워드 +
#        `\bsampling\s+of\s+(?:drug\s+substances?|components?|excipients?)\b` 패턴(audit case
#        a2d14f0f, 1·2차 공통 미해결이었던 케이스 -- 실측 확인).
#      - process_validation: `\bmanufacturing\s+process(?:es)?\b.{0,60}\b(?:variability|
#        monitor|output|validate)\b` 패턴(211.110(a) CPV 어순변형, audit case 596b2bd4, 1·2차
#        공통 미해결이었던 케이스 -- 실측 확인).
#   4) 결과: wrong 9건 중 7건(1b836c8a, 0a1df74a, 596b2bd4, 5ab99207 -- 부분, 8327eaeb, a2d14f0f,
#      d3f0bcd1)이 후보1~3 규칙으로 재검증됐다 -- 단 5ab99207 은 위 §2 의 추가 OCR 손상 때문에
#      실제로는 여전히 미해결(known_limitation)이다. 나머지 2건(07dc5ab1 "cleaning process**es**
#      ... validated" 어순변형, 8d3ae393 극심한 OCR 손상)은 이번 3개 후보 어디에도 해당하지 않는
#      진짜 스코프 밖이라 손대지 않았다 -- tests/fixtures/taxonomy_v4_audit_wrong9.json 에 정직하게
#      known_limitation=true 로 고정.
#   5) v1/v2/v3-tagged records already on disk remain valid; TAXONOMY_VERSIONS now accepts all
#      four. Category codes/labels/count (20) are unchanged.
#
# grm-finding-taxonomy/v5 change log (2026-08-01 사용자 제보 -- "무균공정과 관련 없어 보이는
# 지적이 무균 카테고리에 묶여 있다", 실측 재현 firm=Gascó Industrial Corporation/Veganic SKN
# Limited, 2026-07-28 발행분). No category is added, removed, relabeled, or reordered.
#   1) **역극성(reverse-polarity) 결함**: 21 CFR 211.113(a) 는 "objectionable microorganisms in
#      drug products **not required to be sterile**" -- 즉 **비무균** 제품의 미생물 관리 조항인데,
#      aseptic_sterility_assurance 의 `\bsteril...` 패턴이 이 문장의 "sterile" 한 단어만 보고
#      무균보증/무균공정으로 끌어갔다. 기존 부정어 방어는 `(?<!non-)(?<!non )` lookbehind 뿐이라
#      "non-sterile" 만 막고 "not required to be sterile" 은 통과시킨다. 라이브 실측: 이 문형
#      25건이 **전량**(25/25) 무균 버킷에 들어가 있었다.
#      ★교훈: 카테고리 신호어의 **극성**은 단어 존재만으로 판정할 수 없다. 부정어 lookbehind 를
#      하나씩 덧붙이는 방식은 새 부정 문형이 나올 때마다 같은 결함을 반복한다 -- 그래서 v5 는
#      lookbehind 를 늘리는 대신 매칭 **전에** 역극성 스팬을 중립화한다(`_NEGATED_STERILE_RE`).
#      스팬 단위 중립화라 같은 문서에 진짜 무균 신호(aseptic/media fill/purporting to be sterile
#      등)가 따로 있으면 그 신호로 여전히 무균에 남는다 -- 실측 2건(WL 산문, endotoxin/aseptic
#      rooms)이 이 경로로 보존됨을 확인했다.
#   2) 중립화만 하면 이 문형은 갈 곳이 없어 other_quality_system(기타 품질시스템)으로 떨어진다
#      (실측 확인). 그래서 contamination_control 에 `\bobjectionable\s+micro\w*` 패턴을 추가해
#      정본 카테고리(오염/교차오염 관리)로 보낸다 -- "objectionable microorganism" 은 21 CFR
#      211.113**(a)** 에만 등장하는 어휘다((b)는 "microbiological contamination ... purporting
#      to be sterile"). 기존 키워드("contamination")로는 이 문장이 안 잡힌다.
#   3) 알려진 한계(honesty over forcing a match -- v4 관례 유지): 라이브 1건은 OCR/추출 과정에서
#      "not" 이 탈락해 원문이 literally "objectionable microorganisms in drug products required
#      to be sterile" 이다. 저장된 텍스트만 보면 극성이 뒤집혀 있어 중립화 규칙이 발동하지 않고
#      무균에 남는다. "objectionable micro" 를 무균 **차단** 신호로 승격하면 이 1건은 고쳐지지만
#      진짜 무균 산문 2건(위 §1)이 함께 강등되므로 채택하지 않는다.
#   4) v1~v4-tagged records already on disk remain valid; TAXONOMY_VERSIONS now accepts all five.
#      Category codes/labels/count (20) are unchanged.
#
# grm-finding-taxonomy/v6 change log (2026-08-02 -- v5 작업 중 발견한 **단어 중간 공백**
# (split-word) 결함. No category is added, removed, relabeled, or reordered.
#   1) 결함: 스캔 PDF(FDA 483/WL)의 텍스트층은 단어 중간에 공백 한 칸을 끼워 넣는다
#      ("appropriate laborator y testing", "purporting to be steril e", "obj ectionable",
#      "in drug pro ducts"). 분류기의 ASCII 키워드는 \b 단어경계 정규식이라 쪼개진 단어가
#      **조용히** 매칭에 실패하고, 그 지적은 덜 구체적인 카테고리로 떨어진다.
#      ★교훈: 이 실패는 **소리를 내지 않는다**. 키워드가 안 맞으면 캐치올(other_quality_
#      system)이 정상 응답처럼 반환되므로, 분류 실패와 "분류할 신호가 없음"이 겉보기에
#      구분되지 않는다. v5 의 역극성 결함과 같은 계열(신호어의 **존재**만 보고 판단하는
#      매칭)이고, 이번에는 신호어가 아예 보이지 않게 된 쪽이다.
#   2) 라이브 실측(2026-08-02, 공개 findings 11,844행 전수 스윕 -- 이 구현 그대로 실행):
#      신호어가 쪼개진 행 **134건**(1.1%), 그중 복원 시 카테고리가 **바뀌는 행 48건**.
#      최초 제보는 10건이었고 실제 규모는 그 5배였다 -- 제보된 2개 문형만 고쳤다면 나머지
#      38건은 그대로 남았다. ★먼저 재고, 그다음에 설계한다.
#      주요 이동: contamination_control->aseptic 8(211.113(b) "purporting to be steril e"),
#      other_quality_system->qc_lab_controls 6(211.165(b) "laborator y testing"),
#      other->aseptic 5, other->environmental_monitoring 5.
#      캐치올(other_quality_system)로 내려간 행은 **공개 코퍼스 0건 / 전수(14,944행) 1건**이다.
#      ★정정(2026-08-02 재분류 dry-run): 최초에 "0건 -- 복원은 신호를 지우지 않는다"고 적었으나
#      그 불변식은 **틀렸다**. 공개 코퍼스에서만 0건이었고, 전수 매트릭스는 1건을 드러냈다
#      (fda483-90268, scope_status=fragment 라 공개 스윕에 없던 행). 원인은 §6 의 lookbehind
#      상호작용이다 -- 복원이 매치를 **활성화**만 하는 게 아니라 **제거**할 수도 있다.
#      측정 모집단이 곧 결론의 한계다: 공개 게이트 밖 행은 공개 스윕으로 볼 수 없다.
#   3) 수리 계층 판정 -- **분류기 haystack 정규화**(v5 의 _NEGATED_STERILE_RE 와 같은 층)이고
#      추출/적재 시점 텍스트 수리가 아니다. 근거 셋:
#      · 소급성: 이미 저장된 106건은 재분류(findings_reclassify_service.py)만으로 전부
#        고쳐진다. 추출 시점 수리는 신규 행만 고치고 기존 행은 **텍스트 백필** 없이는 못 고친다.
#      · 번역 정합: finding_text_ko 는 손상된 영문에서 번역된 것이다. finding_text 를
#        나중에 고치면 11,844행의 국문이 존재하지 않는 원문을 가리키게 되고 재번역 트리거도
#        없다. 재분류 서비스가 finding_text 를 **절대 쓰지 않는다**는 기존 계약과도 충돌한다.
#      · 폭발반경: haystack 은 메모리 안 사본이라 규칙이 틀려도 최악이 오분류다. 저장된
#        원문(수집 정본)은 바이트 불변 -- 원문 무결성 원칙을 분류 버그 때문에 깨지 않는다.
#   4) 어휘는 **FINDING_TAXONOMY 자신에서 파생**한다(하드코딩 변형 목록이 아니다). 조인
#      결과가 분류기가 실제로 매칭하는 신호어일 때만 공백을 지우므로 무관한 산문은 건드릴 수
#      없다 -- "단어 안 공백을 전부 삭제"하는 광범위 휴리스틱과는 다르다. 나중에 키워드가
#      추가돼도 복원 규칙이 자동으로 따라온다(v5 가 지적한 "하나씩 덧붙이기" 재발 방지).
#   5) 보수적 경계(실측으로 정한 것만):
#      · 공백은 정확히 1칸 1회. 실측 106행이 전부 그랬다.
#      · 왼쪽 조각이 1글자 영어 단어("a"/"i")인 변형은 일반 규칙에서 제외 -- "a septic tank"가
#        "aseptic tank"로 바뀌면 안 된다. 실측 7건이 전부 "a septic processing/conditions"
#        였고 코퍼스에 "septic tank/system/sewer" 는 0건이라, 뒤 문맥을 요구하는 별도
#        규칙(_SPLIT_ASEPTIC_RE)으로만 복원한다.
#      · "back up"(동사구)은 예방적 제외 -- backup 은 CSV 키워드이고 CSV 는 매치 순서가 이르다.
#      · `patterns` 정규식 소스는 파싱하지 않는다. 측정 단계에서 `\b` 의 'b' 가 뒷단어에 붙어
#        "brecords"/"bmanufacturing" 유령 신호어를 만들었고 "SU¢b records"·"grade A/B
#        manufacturing" 을 손상으로 오인했다(오탐 2건 실측·제거). 패턴 전용 어휘는 손으로 적는다.
#   6) 알려진 한계(honesty over forcing a match -- v4/v5 관례 유지):
#      · **사용자가 화면에서 읽는 텍스트는 여전히 손상된 채다.** 이 변경은 분류만 고친다
#        ("laborator y testing" 은 /findings/ 에 그대로 렌더된다). 표시 계층 수리는 별건.
#      · 손상이 2회 이상 겹친 원문("ste ri I izatio n" -- 공백 3개 + 문자 오인식)은 범위 밖.
#      · "clean room"(10건)·"record keeping"(1건)은 OCR 손상이 아니라 **정당한 띄어쓰기**다.
#        분류기 키워드가 "cleanroom"/"recordkeeping" 이라 같은 메커니즘에 걸리는데, 실측
#        전건(10/10, 1/1)이 명사 용법이고 조인 결과가 의미상 정확한 카테고리라 **의도적으로
#        허용**한다(동사+목적어 오조인 사례 0건 확인).
#      · ★복원은 **부정 lookbehind 를 활성화해 매치를 제거할 수도 있다**. equipment_facility
#        의 v3 패턴은 `(?<!outsourcing )facilit(?:y|ies)` 로, "Outsourcing Facility"(FDA 업소
#        유형 라벨 -- 물리적 시설 지적이 아니다)를 의도적으로 배제한다. 원문이 "Outsour cing
#        Facility" 로 쪼개져 있으면 lookbehind 가 안 걸려 설비/시설로 잘못 잡히는데, 복원이
#        되붙이면 v3 의 배제가 **비로소 정상 작동**한다(전수 1건 fda483-90268 -- 캐치올 이동이
#        맞는 동작이다). 즉 복원의 효과는 "신호 추가" 한 방향이 아니다 -- 실측 전수에서 이
#        경로는 1건이고 전부 정본 동작이지만, 불변식으로 오해하면 안 된다.
#      · 48건 중 **3건**은 새 카테고리가 논쟁적이다 -- 복원된 신호어가 매치 순서상 더 앞선
#        카테고리에 걸리기 때문이다: fda483-85460("batch r ecords" -> aseptic 에서
#        documentation_records 로), fda483-112089("test met hods" -> stability_storage 에서
#        qc_lab_controls 로), fda483-79433("c omplaints" -> deviation_capa 에서
#        complaint_recall 로). 셋 다 **손상되지 않은 원문이었다면 분류기가 원래 그렇게
#        판정했을** 결과다. 즉 이 결함의 잔여물이 아니라 매치 순서 설계의 결과이므로 그대로
#        둔다 -- 순서 재조정은 이 변경의 범위가 아니다(별건 판단 필요).
#   7) v1~v5-tagged records already on disk remain valid; TAXONOMY_VERSIONS now accepts all six.
#      Category codes/labels/count (20) are unchanged.
#
# grm-finding-taxonomy/v7 change log (2026-08-02 -- v6 의 **거울상** 손상. 카테고리 추가·삭제·
# 재명명·재정렬 없음).
#   1) 결함: 같은 텍스트층이 공백을 끼워넣기만 하는 게 아니라 **탈락**시키기도 한다. 앞 단어가
#      신호어에 들러붙으면("rejection ofcomponents", "Clothing ofpersonnel", "materials
#      ofequipment") `\b` 단어경계 키워드가 또 조용히 빗나간다. v5(극성)·v6(분리)에 이은
#      **세 번째 같은 계열**이다 -- 셋 다 "신호어가 있는가"만 보고 "그 신호어가 보이는가·
#      뜻이 뒤집혔는가"를 안 본 결과다.
#   2) ★이 클래스가 앞의 둘보다 위험한 이유: **캐치올로 떨어지지 않는다.** 라이브 실측 109행
#      중 캐치올은 34행뿐이고 나머지는 **엉뚱한 특정 카테고리**에 앉아 있다 -- 신호어 하나가
#      가려지면 매치 순서상 다른 키워드가 대신 이기기 때문이다. 캐치올 비율·미분류 건수 같은
#      지표로는 **영원히 안 보인다**. 실측 사례:
#        · 21 CFR 211.192 "records **ofinvestigations** into unexplained discrepancies" 5건이
#          material_supplier_control("components" 가 대신 매치) -> deviation_capa
#        · 21 CFR 211.80  "approval, and rejection **ofcomponents**" 5건이
#          stability_storage("storage" 가 대신 매치) -> material_supplier_control
#        · 21 CFR 211.65  "materials and workmanship **ofequipment**" 3건이
#          material_supplier_control -> equipment_facility
#   3) 접두어는 `of` **하나로 못박는다**. 후보 15종 실측: of 109 · in 4 · and 1. in 의 4건은
#      손상이 아니라 실제 영어 단어였다("in"+"stability"=instability, "in"+"validation"=
#      invalidation). 일반화했으면 즉시 오탐이다 -- 측정이 규칙의 범위를 정했다.
#   4) 어휘는 v6 와 **같은 파생 함수**(`_split_repair_vocabulary`)를 쓴다. 신호어가 추가되면
#      분리 복원과 접착 복원이 함께 따라온다(v6 §4 의 표류 방지 원칙 유지).
#   5) 순서: 분리 복원 -> 접착 복원 -> v5 중립화. 복원이 먼저여야 v5 가드("not required to be
#      sterile" -- 온전한 단어로 쓰여 있다)를 손상으로 회피할 수 없다(v6 가 세운 근거 그대로).
#   6) 알려진 한계(honesty over forcing a match): 접착과 분리가 겹친 원문("ofcompo nents")·
#      글리프 병합("procedmes" = procedures, ur->m)·문자 오인식("quaJity"·"laborato1y")은
#      범위 밖이다. 표시 텍스트도 여전히 손상된 채다(분류만 고친다 -- v6 와 동일).
#   7) v1~v6-tagged records already on disk remain valid; TAXONOMY_VERSIONS now accepts all seven.
#      Category codes/labels/count (20) are unchanged.
#
# grm-finding-taxonomy/v8 change log (2026-08-02 -- 캐치올 어휘 공백. 카테고리 추가·삭제·
# 재명명·**재정렬 없음**. 기존 키워드·패턴 한 줄도 바꾸지 않고 `patterns` 에 9개 append 만).
#   1) ★v5/v6/v7 과 **성질이 다른 변경**이다. 앞의 셋은 매칭 전 haystack 을 고치는 복원
#      계층이라 없던 신호를 되살릴 뿐 기존 정분류를 빼앗을 수 없었다. 어휘 추가는
#      first-match-wins 매칭 자체를 바꿔 **이미 올바른 행을 앞선 카테고리가 빼앗는다**.
#      그래서 이번 위험은 "캐치올이 안 줄어드는 것"이 아니라 "멀쩡한 행을 망가뜨리는 것"이다.
#   2) 배경 실측: 캐치올 2,497행(공개 1,576) 구성 = 파편/헤더잔해 296 · OCR손상 112 ·
#      **범위밖 183**(donor·미승인약·DSCSA·임상) · **어휘공백 1,010** · 롱테일 948.
#      ★파편과 범위밖은 손대지 않는다 -- 정답 카테고리가 존재하지 않는다. 캐치올을 0 으로
#      만드는 것이 목표가 아니다.
#   3) ★★**채택 게이트를 수치로 강제했다**(사람 판단 아님):
#          rescue_ok >= 5  AND  collateral_harmful <= rescue_ok * 0.3
#      이 게이트는 후보 9개를 통과시키고 기각군 6개(bare record(s) / written procedure(s) /
#      bare specification(s) / purports·represented / SOP·work instruction / investigat- 어간)를
#      전부 자동 차단한다. 기각군은 collateral 이 rescue 의 2.8~13.6배였다.
#   4) ★★**규칙의 형태가 비용을 지배한다**(실측): 다단어 절 구절은 collateral 0~1, 단일
#      명사는 rescue 의 2.8~13.6배. 그래서 v8 규칙은 전부 절 구절이다.
#   5) ★★**순서를 자산으로 쓴다 -- 재정렬은 하지 않았다.** 동일 신호도 붙이는 위치가 비용을
#      12.8배 바꾼다. 실사례: ISO 등급구역 규칙을 원안대로 environmental_monitoring(5번째)에
#      붙이면 collateral 54, 같은 신호를 validation_qualification(15번째)로 옮기면 **0**.
#      regulatory_reporting(18)·training_personnel(19) 뒤에는 캐치올뿐이라 구조적으로
#      collateral 0 구간이고, 실제로 최대 무비용 회수(503B 53 + 보고 41)가 여기서 나왔다.
#   6) ★**전부 `patterns` 에 넣고 `keywords` 에는 넣지 않는다.** `_split_repair_vocabulary()`
#      는 keywords 에서만 어휘를 파생하므로, keywords 에 넣으면 v6 분리복원·v7 접착복원의
#      대상 어휘까지 **조용히** 넓어져 이 변경의 폭발반경이 통제 불능이 된다.
#   7) collateral 은 **건수로 판정하지 않았다** -- 이동하는 행의 원문을 읽어 개악/개선/무해를
#      가른 뒤 개악만 셌다. 예: test method 규칙의 collateral 16건 중 13건은 오분류 복원
#      (개선)이고 개악은 3건이다. 9개 규칙 합계 개악 6건.
#   8) 채택 9종(귀속 카테고리 / rescue_ok / 개악):
#        outsourcing facility 503B 의무      regulatory_reporting     53 / 0
#        보고 의무 불이행                    regulatory_reporting     41 / 0
#        건물·공조·해충·조명·환기            equipment_facility       60 / 0
#        test method 표면형                  qc_lab_controls          55 / 3
#        ISO 등급구역 인증                   validation_qualification 53 / 0
#        시간 한도(211.111)                  process_validation       48 / 0
#        안정성 배치수(211.166(a))           stability_storage        27 / 0
#        규격 적합성 구절                    qc_lab_controls          16 / 3
#        연차검토 어순역전(211.180(e))       quality_unit_oversight    7 / 0
#   9) 알려진 한계(honesty over forcing a match): ①용기/표시 503B 16건은 정답이
#      labeling_packaging(17)이라 별건으로 남긴다 -- 지금 18번으로 끌어오면 그 후보가
#      필요하다는 신호(캐치올 잔류)까지 지운다 ②equipment_facility 룩비하인드가 안 걸려
#      12번에 갇힌 503B 보고 지적 2건은 12번을 건드려야 해서 범위 밖 ③"essentially a copy"
#      12건은 범위밖(미승인약)이라 캐치올 잔류가 정직한 상태다.
#  10) v1~v7-tagged records already on disk remain valid; TAXONOMY_VERSIONS now accepts all eight.
#      Category codes/labels/count (20) are unchanged.
#
# grm-finding-taxonomy/v9 change log (2026-08-02 -- v8 이 "별건"으로 남겨둔 503B(a)(10)(B)
# 용기 표시정보. 카테고리 추가·삭제·재명명·재정렬 없음. labeling_packaging 에 패턴 1개 append).
#   1) 결함: 같은 483 관찰의 (A)/(B) 짝이 **우연한 어휘 차이로 두 카테고리에 갈려** 있었다.
#        (A) "The **labels** of your outsourcing facility's drug products do not include
#            information required by section 503B(a)(10)(A)."  -> "label" 키워드로 표시/포장(17)
#        (B) "The **containers** of your outsourcing facility's drug products do not include
#            information required by section 503B(a)(10)(B)."  -> 문장에 "label" 이 없어 캐치올
#      실측: (A)계열 121행이 labeling_packaging 에, (B)계열 16행이 other_quality_system 에.
#      "표시/포장" 필터를 쓰는 사용자가 (B) 건을 영영 못 보는 상태였다.
#   2) ★v8 이 이 16건을 **일부러 남긴** 이유와 이번에 처리하는 이유: v8 의 503B 규칙은
#      regulatory_reporting(18)에 있었고, 거기로 끌어오면 표시 지적이 규제보고에 섞이는 데다
#      "이 후보가 필요하다"는 신호(캐치올 잔류)까지 지워졌을 것이다. 정본 귀속처인
#      labeling_packaging(17)에 별도 규칙을 세우는 것이 옳았고, v9 가 그 일을 한다.
#   3) 규칙 형태는 v8 규율 그대로 -- 다단어 절 구절이고 `keywords` 가 아니라 `patterns` 다
#      (keywords 는 `_split_repair_vocabulary()` 의 파생원이라 넣으면 v6/v7 복원 어휘가 넓어진다).
#   4) ★인용 조항을 요구하지 **않는다**. 실측 16건의 인용이 전부 OCR 로 깨져 있다
#      ("503B(a)(I0)(B)"·"(a)(lO){B}"·"(10)(8)"·"503B (a)(l0)(B)"). 인용에 의존하는 규칙이었다면
#      이 16건 중 상당수를 놓쳤을 것이다 -- 손상된 부분이 아니라 **온전한 부분**에 규칙을 건다.
#   5) 비용 실측(후보 3종 교차 측정, 전 15,096행): rescue 16(전량 공개) · collateral 0 ·
#      이미 대상 카테고리 8 · 앞선 카테고리에 걸린 것 0. 캐치올의 비-503B 용기 지적 28건
#      (container closure integrity 등 211.94 계열)은 조항 문맥 요구 덕에 걸리지 않는다.
#   6) v1~v8-tagged records already on disk remain valid; TAXONOMY_VERSIONS now accepts all nine.
#      Category codes/labels/count (20) are unchanged.
#
# grm-finding-taxonomy/v10 change log (2026-08-26 · 공개 findings 전건 24,876행 대조):
#   1) ★매칭 엔진: ASCII 키워드의 단어경계를 `\b` 에서 **ASCII 단어문자 전후방 탐색**으로
#      바꾼다. 파이썬 `re` 는 한글도 `\w` 로 보므로 조사가 붙으면 뒤쪽 `\b` 가 성립하지
#      않는다 — `audit trail` 은 v2 부터 등록된 키워드였는데 "Audit Trail과 사용 대장의
#      일치 확인" 문장에서 **조용히 매칭되지 않고** 캐치올로 떨어져 있었다. 등록된 키워드가
#      매칭 안 되는 것은 어휘 공백이 아니라 **엔진 결함**이라 어휘 보강으로는 영영 안 고쳐진다.
#      영문 원문은 앞뒤가 공백·구두점이라 종전과 동일하게 동작한다(아래 비용 실측 참조).
#   2) quality_unit_oversight: "제품품질평가" 키워드 추가 — v4 가 넣은 "annual product
#      review" 의 국내 표기다. 영문 표기만 있어 식약처 지적서의 PQR 문장이 전부 캐치올로
#      떨어졌다. **새 개념이 아니라 이미 있는 개념의 표기 누락**이라는 점이 채택 기준이다.
#   3) ★기각한 후보 3종과 그 이유(전건 교차 측정 — 판정 기준은 "실질→다른 실질 이동",
#      즉 **이미 맞게 분류된 행을 훔치는가**다. 분류기는 선언 순서대로 첫 매치를 쓰므로
#      앞선 카테고리에 어휘를 더하면 뒤 카테고리의 행을 가져간다):
#        후보                          기타→실질   훔침   판정
#        "백업"→컴퓨터화시스템              6       10    기각(시설장비 지적을 대량 탈취)
#        "제품표준서"→문서화                3        5    기각(회수·행정처분 보일러플레이트)
#        "청정구역"→환경모니터링             6        7    기각("청정구역의 저울 관리"를 탈취)
#      채택한 둘은 각각 (1) 훔침 0, (2) 훔침 4 인데 그 4 건은 전부 문장의 주어가
#      제품품질평가라 **이동이 곧 개선**이다(설비/표시포장/시험실에서 잘못 걸려 있었다).
#   4) 비용 실측: 전 24,876행 중 (1)이 1행, (2)가 13행을 캐치올에서 회수하고 4행을
#      재배치한다. **캐치올로 역행하는 행 0 · FDA/캐나다 레인 이동 0.**
#   5) 카테고리 코드·라벨·개수(20) 불변. v1~v9-tagged 레코드는 그대로 유효하다.
#
# grm-finding-taxonomy/v11 change log (2026-12-24 · '기타 품질시스템' 원문 점검):
#   1) 앞의 규칙이 모두 비껴간 뒤 **캐치올로 떨어지기 직전에만** 보는 마지막 단계를 둔다(_LAST_STEP_RULES).
#      키워드 목록에 단어를 더하면 앞선 분류가 이미 맞게 앉은 행을 가져가지만, 여기서는 구조적으로 그럴 수 없다.
#   2) 캐나다 실사 지적은 고정 문장의 조합이다. 첫 문장을 종류별로 읽고 분류를 정했다. 판단이 갈리는 문장
#      (반품 재판매 평가·완제 육안검사·격리구역·수탁자 감독)은 캐치올에 둔다.
#   3) 식약처 회수 공표(document_type=recall-quality)의 품질 부적합 사유는 complaint_recall 로 둔다. 같은 사유가
#      원문에 '회수'가 적혀 있다는 이유만으로 이미 그리 분류돼 있었다. 문서 종류를 알 때만 적용한다.
#   4) 카테고리 코드·라벨·개수(20) 불변. v1~v10-tagged 레코드는 그대로 유효하다.
#   5) [2026-12-29 덧붙임 · 버전·마이그레이션 불변] 낱말만 보고 잘못 가르던 두 문형.
#      · 'maintenance' → 설비/시설: 기록·문서의 유지관리("The maintenance of records was inadequate.")는 설비 신호가 아니다.
#        매칭 전에 그 구절의 낱말만 중립 토큰으로 바꾸고, 문장이 전부 그런 꼴이면 문서화/기록관리로 둔다.
#      · 인력 수 부족 → 밸리데이션/적격성평가: "The number of qualified personnel is inadequate" 가 qualif… 때문에 갔다.
#        그 분류로 갔을 때만 교육/작업자로 바로잡는다(다른 분류로 가던 글은 건드리지 않음).
#   6) [2026-12-30 덧붙임 · 버전·마이그레이션 불변] 5)로 바뀔 144건을 원문과 대조해 찾은 네 가지.
#      · "The maintenance of personnel records was inadequate." 만 있는 글은 교육/작업자다(원문 조항이 기록 조항이면 문서화).
#      · "The maintenance of records was inadequate." 만 있는 글은 원문 조항이 안정성시험(C.02.027·028)이면 안정성/보관이다.
#        글에 무엇의 기록인지 없을 때만 조항을 본다. 다른 말이 있으면 글을 따른다.
#      · 증빙 유지관리 문장이 늘어놓는 "… packaging, … storage, …" 와 포장 책임자의 직책 설명은 분류 신호가 아니다.
TAXONOMY_VERSION = "grm-finding-taxonomy/v11"
TAXONOMY_VERSIONS: tuple[str, ...] = (
    "grm-finding-taxonomy/v1",
    "grm-finding-taxonomy/v2",
    "grm-finding-taxonomy/v3",
    "grm-finding-taxonomy/v4",
    "grm-finding-taxonomy/v5",
    "grm-finding-taxonomy/v6",
    "grm-finding-taxonomy/v7",
    "grm-finding-taxonomy/v8",
    "grm-finding-taxonomy/v9",
    "grm-finding-taxonomy/v10",
    "grm-finding-taxonomy/v11",
)

RAW_SIGNAL_REQUIRED_FIELDS = (
    "schema_version",
    "raw_signal_id",
    "source",
    "source_kind",
    "document_id",
    # published_date 는 필수가 아니다(2026-11-12, migration 147) — 게시일을 단언하지 않는 원천
    # (ICH 토픽 스냅샷·실사일 미상 WHOPIR)은 null 로 저장한다. 날짜를 지어 넣지 않는다.
    "title",
    "raw_sha256",
    "raw_json",
    "row_json",
    "extraction_status",
)

FINDING_REQUIRED_FIELDS = (
    "schema_version",
    "taxonomy_version",
    "finding_id",
    "raw_signal_id",
    "source",
    "agency",
    "document_type",
    "document_id",
    "published_date",
    "firm_name",
    "category_code",
    "finding_text",
    "evidence_level",
    "evidence_url",
    "extraction_method",
    "review_status",
)

EVIDENCE_LEVELS = ("A", "B", "C")

# 문서 유형 어휘(findings.document_type). web/migrations/192 의 주석·트리거와 같아야 한다.
# 원천이 주는 분류(raw_signals.source_kind)는 소스마다 뜻이 달라 그대로 옮기면 축이 서지 않는다 —
# 경고서한은 source_kind 가 '발행 부서'라 60여 종으로 갈라졌다(2026-12-16 기본 축 점검).
# 유형은 normalize_document_type() 로만 정하고, 부서는 issuing_office 로 따로 둔다.
DOCUMENT_TYPES = (
    "483",                 # FDA Form 483
    "eir",                 # FDA 실사 보고서(EIR)
    "warning-letter",      # FDA 경고서한
    "hc-inspection",       # 캐나다 GMP 실사
    "gmp-inspection",      # 식약처 GMP 실사
    "recall-quality",      # 식약처 품질 회수
    "admin-action",        # 식약처 행정처분
    "gmp-non-compliance",  # EU·영국 GMP 부적합 보고
    "who-inspection",      # WHO 실사 보고(WHOPIR)
)
DOCUMENT_TYPE_LABELS_KO = {
    "483": "FDA 483",
    "eir": "실사 보고서(EIR)",
    "warning-letter": "경고서한",
    "hc-inspection": "캐나다 실사",
    "gmp-inspection": "식약처 GMP 실사",
    "recall-quality": "회수",
    "admin-action": "행정처분",
    "gmp-non-compliance": "GMP 부적합",
    "who-inspection": "WHO 실사",
}
# 원천 분류 → 유형. 소스 전체가 한 유형인 경우는 소스 이름으로 정한다(경고서한: source_kind=부서).
_DOCUMENT_TYPE_BY_SOURCE = {
    "FDA Warning Letter": "warning-letter",
}
_DOCUMENT_TYPE_BY_SOURCE_KIND = {
    "483": "483",
    "eir": "eir",
    "hc-inspection": "hc-inspection",
    "gmp-inspection": "gmp-inspection",
    "recall-quality": "recall-quality",
    "admin-action": "admin-action",
    "gmp-non-compliance": "gmp-non-compliance",
    "who-inspection": "who-inspection",
}


HC_INSPECTION_DOCUMENT_TYPE = "hc-inspection"


def normalize_document_type(source: str, source_kind: str) -> str:
    """(원천 이름, 원천 분류) → DOCUMENT_TYPES 의 한 값. 모르면 ''(validate_finding 이 거부한다)."""
    by_source = _DOCUMENT_TYPE_BY_SOURCE.get(_text(source))
    if by_source:
        return by_source
    return _DOCUMENT_TYPE_BY_SOURCE_KIND.get(_text(source_kind).lower(), "")

EXTRACTION_METHODS = ("deterministic", "llm_assisted", "manual")
REVIEW_STATUSES = ("accepted", "needs_review", "rejected")
# FIND-1 M6a: optional 국문 해석 필드 계약. schema_version(grm-finding/v1)과
# FINDING_REQUIRED_FIELDS 는 불변 -- 두 필드 모두 additive/optional 이다.
# ""(빈 문자열)는 "허용값"이자 "미번역" 기본 상태를 동시에 의미한다.
TRANSLATION_METHODS = ("", "llm_assisted", "manual")


@dataclass(frozen=True)
class FindingCategory:
    code: str
    label_ko: str
    label_en: str
    keywords: tuple[str, ...]
    # v3: optional explicit regex strings (compiled case-insensitively), checked
    # alongside `keywords`. Lets a category express negative lookbehind / flexible
    # adjacency / alternation that the plain word-boundary keyword engine cannot.
    patterns: tuple[str, ...] = ()


FINDING_TAXONOMY: tuple[FindingCategory, ...] = (
    FindingCategory(
        "data_integrity",
        "데이터 완전성",
        "Data integrity",
        ("data integrity", "audit trail", "electronic record", "데이터 완전성", "감사추적"),
    ),
    # v3 + 컨트롤 타워 판정(648323af 충돌): computer_system_validation 은
    # documentation_records 보다 앞이다 -- 21 CFR 211.68(b)류 텍스트에서
    # "computers or related systems ... master production and control records" 가
    # 나오면 기록은 통제의 '대상'일 뿐이므로 컴퓨터/전자데이터 신호가 우선한다.
    # (audit cases e1c91f60, 648323af, 51a31e62, 5c069f7f -- v2 에서는 "process
    # control"/"personnel"/기록 키워드가 이 CFR 인용을 반복적으로 가로챘다.)
    # data_integrity 만 여전히 이 카테고리보다 앞이다(electronic record 신호 선점).
    FindingCategory(
        "computer_system_validation",
        "컴퓨터화시스템",
        "Computer system validation",
        ("csv", "access control", "backup", "컴퓨터화", "시스템 접근"),
        patterns=(
            r"\bcomputer(?:ized)?s?\s+(?:or\s+related\s+)?systems?\b",
            r"\belectronic\s+data\b",
        ),
    ),
    FindingCategory(
        "documentation_records",
        "문서화/기록관리",
        "Documentation and records",
        (
            "batch record",
            "master production and control record",
            "master production record",
            "documentation practice",
            "recordkeeping",
            "record retention",
            "제조기록",
            "기록서",
            "문서관리",
            "기록관리",
        ),
        patterns=(r"\bbatch\b.{0,40}\brecords?\b",),
    ),
    FindingCategory(
        "aseptic_sterility_assurance",
        "무균보증/무균공정",
        "Aseptic processing and sterility assurance",
        ("aseptic", "media fill", "무균", "배지충전", "주사제"),
        patterns=(
            r"(?<!non-)(?<!non )\bsteril(?:e|ity|iz(?:ed|ation|ing))s?\b",
            # v4: known OCR corruption of "sterile" -- audit case 1b836c8a. The real
            # extracted text drops the space too ("of sterile" -> "ofsterih"), so there is
            # no word-boundary transition before the "s" -- only the trailing \b is used.
            # Deliberately literal (not a fuzzy class) per the "2 confirmed pairs only" scope.
            r"(?<!non-)(?<!non )sterih\b",
            r"\bpyrogen(?:ic)?s?\b",
            # v4: 211.42/211.113 스모크스터디(무균공정 기류 시각화 검증) -- audit case d3f0bcd1.
            r"\bsmoke\s+stud(?:y|ies)\b",
        ),
    ),
    FindingCategory(
        "environmental_monitoring",
        "환경모니터링",
        "Environmental monitoring",
        ("environmental monitoring", "cleanroom", "청정도", "환경모니터링", "환경 모니터링"),
    ),
    FindingCategory(
        "cleaning_validation",
        "세척밸리데이션",
        "Cleaning validation",
        ("cleaning validation", "cleaning procedure", "세척", "잔류"),
        patterns=(r"\bresidues?\b", r"\bcarry-?over\b"),
    ),
    # v3: complaint_recall moved ahead of deviation_capa/contamination_control so
    # "field alert"/"complaint" text is not intercepted by the more general
    # "investigation"/"contamination" keywords (audit cases 9f360506, dcf1a6bb).
    FindingCategory(
        "complaint_recall",
        "불만/회수",
        "Complaint and recall handling",
        ("complaint", "recall", "field alert", "불만", "회수"),
    ),
    FindingCategory(
        "deviation_capa",
        "일탈/CAPA/조사",
        "Deviation, CAPA, and investigation",
        (
            "deviation",
            "capa",
            "investigation",
            "unexplained discrepancy",
            "일탈",
            "원인조사",
            "일탈조사",
            "시정조치",
        ),
    ),
    FindingCategory(
        "quality_unit_oversight",
        "품질부서 관리감독",
        "Quality unit oversight",
        (
            "quality unit",
            "quality control unit",
            "qa",
            "annual product review",
            "품질부서",
            "품질보증",
            # v10: "annual product review" 의 국내 표기. 영문 표기만 있어서 식약처
            # 지적서의 제품품질평가(PQR) 문장이 전부 캐치올로 떨어지고 있었다.
            "제품품질평가",
        ),
        patterns=(
            # v4: known OCR corruption of "quality" -- audit case 0a1df74a ("quaJity unit",
            # lowercase l misread as uppercase J; also tolerates the digit-1 confusion).
            # Scoped to the "quality unit" phrase (not bare "quality") to stay conservative.
            r"\bqua[lJ1i]+ty\s+units?\b",
            # v4: 211.180(e) 연차제품검토(annual product review) -- audit case 5ab99207
            # direction. Real-world note: the audit's own sample had a *second*, undocumented
            # OCR corruption ("annually" -> "aimually") that this literal pattern cannot
            # reach -- see the v4 change log and tests/fixtures/taxonomy_v4_audit_wrong9.json.
            r"\bannual\w*\b.{0,40}\b(?:review|evaluation)\b",
            # v8: 같은 조항(211.180(e))의 **어순 역전** 문형 -- "records ... shall be
            # reviewed at least annually". 위 v4 패턴은 annual 이 앞에 오는 순방향만 잡는다.
            # rescue_ok 7 · collateral 0(전수 상계로 확정).
            r"\breview\w*\b.{0,40}\bannual\w*\b",
        ),
    ),
    FindingCategory(
        "qc_lab_controls",
        "시험실/품질관리",
        "Laboratory and QC controls",
        (
            "laboratory",
            "quality control",
            "test method",
            "reserve sample",
            "evidence of deterioration",
            "시험실",
            "시험방법",
            "시험성적",
            "품질관리",
        ),
        patterns=(
            # v4: 211.170 보류샘플 프로그램 -- audit case 8327eaeb.
            r"\breserve\s+samples?\b",
            # v8: 규격 적합성 확인 **구절**. bare "specification(s)" 는 기각군이다
            # (실측 rescue 120 vs collateral 277) -- 구절이라야 비용이 닫힌다.
            # rescue_ok 16 · collateral 8 중 개악 3.
            r"\bconformance\s+(?:to|with)\s+(?:\w+\s+){0,3}specifications?\b"
            r"|\bconform\w*\s+to\s+appropriate\s+standards?\b",
            # v8: 이미 가진 "test method" 키워드의 **표면형 공백**.
            # _ascii_keyword_pattern 이 뒤에 `s?` 만 허용해 "testing methods"·
            # "test procedures" 를 못 잡는다. ★엔진을 고치지 않고 패턴으로 메운다 --
            # 엔진을 고치면 20개 카테고리 전체에 파급된다. 선두 `of` 는 v7 접착
            # 손상 잔재("oftest methods")를 함께 받는다.
            # rescue_ok 55 · collateral 16 중 개악 3(13건은 오분류 복원=개선).
            r"\b(?:of)?(?:test\s+(?:method|procedure)s?|testing\s+methods?)\b",
        ),
    ),
    FindingCategory(
        "process_validation",
        "공정밸리데이션",
        "Process validation",
        (
            "process validation",
            "process control",
            "continued process",
            "process parameter",
            "공정밸리데이션",
            "공정 관리",
        ),
        # v4: 211.110(a) CPV(continued process verification) 어순변형 -- "monitor the
        # output and validate ... manufacturing processes ... variability" 처럼 동사가
        # "manufacturing process(es)"보다 앞서 나오는 문형. audit case 596b2bd4(1·2차 감사
        # 공통 미해결).
        patterns=(
            r"\bmanufacturing\s+process(?:es)?\b.{0,60}\b(?:variability|monitor|output|validate)\b",
            # v8: 21 CFR 211.111 시간 한도("appropriate time limits for the completion of
            # each phase of production"). `lim\s?its` 는 v6 분리 손상("lim its")을 함께 받는다.
            # rescue_ok 48 · collateral 0.
            r"\btime\s+lim\s?its?\b.{0,80}\bproduction\b",
        ),
    ),
    FindingCategory(
        "equipment_facility",
        "설비/시설",
        "Equipment and facility",
        ("equipment", "maintenance", "calibration", "building", "설비", "시설", "교정"),
        patterns=(
            r"(?<!outsourcing )facilit(?:y|ies)",
            # v8: 21 CFR 211.42~58 건물·공조·해충·조명·환기. 이 조항군에는 기존 키워드
            # (equipment/maintenance/calibration/building)가 한 단어도 안 나오는 문형이 많다.
            # 차압은 방/구역 문맥을 함께 요구해 일반 공정압력과 가른다.
            # rescue_ok 60 · collateral 2(둘 다 조항 귀속상 개선, 개악 0).
            r"\b(?:vermin|air\s+handling(?:\s+units?)?|air\s+filtration|air\s+suppl(?:y|ies)"
            r"|hepa\s+(?:filter|unit)s?|ventilation|lighting)\b"
            r"|(?:differential\s+(?:air\s+)?pressures?|pressures?\s+differentials?)"
            r"[^.]{0,90}\b(?:rooms?|areas?|zones?|suites?|corridors?|classified|iso\s*\d)\b"
            r"|\b(?:rooms?|areas?|zones?|suites?|corridors?|classified|iso\s*\d)\b"
            r"[^.]{0,90}(?:differential\s+(?:air\s+)?pressures?|pressures?\s+differentials?)",
        ),
    ),
    FindingCategory(
        "material_supplier_control",
        "원자재/공급업체 관리",
        "Material and supplier control",
        (
            "supplier",
            "component",
            "material",
            "raw material",
            "excipient",
            "원자재",
            "공급업체",
        ),
        # v4: "component"/"material" 동의어 부재로 반복 미스매칭됐던 성분 샘플링 조항 --
        # audit case a2d14f0f(1·2차 감사 공통 미해결). 판단: 리포트 §5 후보3은 bare "drug
        # substance" 키워드도 제안했으나, 실측 검증(known_limitation case e2e676d2 -- shelf
        # life 관련 텍스트에 "drug substance (DS)"가 우연히 등장) 결과 bare 키워드는 이 문맥과
        # 무관한 텍스트까지 material_supplier_control 로 끌어당기는 과매칭을 유발함을 확인했다.
        # "sampling of drug substance" 처럼 조항 문맥에 결합된 패턴만으로도 a2d14f0f 는 정확히
        # 해결되므로, 과매칭 위험이 있는 bare "drug substance" 키워드는 추가하지 않는다(보수적
        # 원칙 -- 표본에서 실제 확인된 것만 다룬다).
        patterns=(
            r"\bsampling\s+of\s+(?:drug\s+substances?|components?|excipients?)\b",
        ),
    ),
    FindingCategory(
        "contamination_control",
        "오염/교차오염 관리",
        "Contamination control",
        ("contamination", "cross-contamination", "bioburden", "오염", "교차오염"),
        # v5: 21 CFR 211.113(a) 의 정본 귀속처. 이 조항 문장에는 "contamination" 이라는 단어가
        # 아예 없어("prevent objectionable microorganisms in drug products not required to be
        # sterile") 기존 키워드로는 잡히지 않는다.
        #
        # ★"objectionable microorganism" 만으로 잡지 않고 **`prevent` 를 함께 요구**하는 이유:
        # 같은 어휘가 21 CFR 211.165(b)("each batch ... required to be **free of** objectionable
        # microorganisms is not tested through appropriate **laboratory testing**")에도 나오는데,
        # 그쪽은 시험실 시험 실패라 qc_lab_controls 소관이다(실측 6건). 넓은 패턴을 쓰면 그 6건을
        # 오염관리로 잘못 끌어온다 -- 조항의 **행위**(예방 vs 시험)로 가른다.
        #
        # OCR 내성은 실측에서 확인된 손상만 좁게 수용한다(v4 §1 보수적 원칙):
        #   · `obj\s?ectionable`  -- PDF 텍스트층 단어 중간 공백("obj ectionable", 실측 1건)
        #   · `[il1]?[nm]icro`    -- 선두 'm' 이 'In' 으로 오인식("Inicroorganisms", 실측 1건)
        patterns=(r"\bprevent\w*\s+obj\s?ectionable\s+[il1]?[nm]icro\w*",),
    ),
    FindingCategory(
        "validation_qualification",
        "밸리데이션/적격성평가",
        "Validation and qualification",
        ("validation", "qualification", "qualified", "밸리데이션", "적격성", "검증"),
        # v8: ISO 등급구역 **인증/적격성** 문형. ★귀속처 선택이 규칙 문구만큼 비쌌다 --
        # 원안은 environmental_monitoring(5번째)이었는데 순서가 너무 앞이라 collateral 54 였다.
        # 같은 신호를 15번째인 여기로 옮기니 collateral 0 이 된다("순서를 자산으로 쓴다").
        # `certif` 를 함께 요구해 단순 등급 언급(환경모니터링 소관)과 가른다.
        # OCR 변종 IS0·1SO·is05 를 문자클래스로 받는다. rescue_ok 53 · collateral 0.
        patterns=(
            r"(?:\b[i1l]s[o0][ \t]*-?[ \t]*(?:class[ \t]*-?[ \t]*)?[5-8]\b[\s\S]{0,80}certif\w*"
            r"|certif[\s\S]{0,80}\b[i1l]s[o0][ \t]*-?[ \t]*(?:class[ \t]*-?[ \t]*)?[5-8]\b)",
        ),
    ),
    FindingCategory(
        "stability_storage",
        "안정성/보관",
        "Stability and storage",
        ("stability", "storage", "temperature", "humidity", "안정성", "보관", "온도", "습도"),
        # v8: 21 CFR 211.166(a) 안정성 시험 배치수. 후보 3구절 중 이것만 채택했다 --
        # 나머지 둘("expiration date"·"stability program")은 기존 키워드와 겹치거나
        # 비용이 열려 기각. rescue_ok 27 · collateral 0.
        patterns=(r"\badequate\s+number\s+of\s*batch(?:es)?\b",),
    ),
    FindingCategory(
        "labeling_packaging",
        "표시/포장",
        "Labeling and packaging",
        ("labeling", "packaging", "label", "표시", "포장", "라벨"),
        # v9: FDCA 503B(a)(10)**(B)** 용기 표시정보. v8 이 "별건으로 남긴다"고 적어둔 그 건이다.
        # 같은 관찰의 형제인 (A)항("The **labels** of your outsourcing facility's ...")은 기존
        # "label" 키워드에 걸려 이미 여기 있는데(실측 121행), (B)항은 문장에 "label" 이 한 번도
        # 안 나와("The **containers** of ...") 캐치올로 떨어져 있었다. 같은 483 관찰의 (A)/(B)
        # 짝이 우연한 어휘 차이로 두 카테고리에 갈려 있었다는 뜻이고, 이 패턴이 짝을 합친다.
        #
        # ★"container" 만으로 잡지 않고 조항 문맥을 함께 요구한다 -- 캐치올에는 용기 관련이지만
        # 표시/포장이 아닌 지적이 28건 있다(container closure integrity 등 211.94 계열).
        # `of\s*your` 의 `\s*` 는 v7 접착 손상("ofyour" 실측)을 받는다 -- "your" 는 taxonomy
        # 어휘가 아니라 v7 복원 대상이 아니므로 여기서 직접 받아야 한다.
        # 인용부는 요구하지 않는다: 실측 16건의 인용이 전부 OCR 로 깨져 있다
        # ("503B(a)(I0)(B)"·"(a)(lO){B}"·"(10)(8)" 등) -- 인용에 의존하면 규칙이 깨진다.
        # rescue 16(전량 공개) · collateral 0(후보 3종 교차 측정·전수).
        patterns=(
            r"\bcontainers?\s+of\s*your\s+outsourcing\s+facilit(?:y|ies)"
            r"[^.]{0,120}\b(?:informations?|includ\w*|requir\w*)\b",
        ),
    ),
    FindingCategory(
        "regulatory_reporting",
        "규제보고/변경관리",
        "Regulatory reporting and change control",
        ("change control", "submission", "reporting", "변경관리", "보고", "허가"),
        # ★이 카테고리가 18번째라는 사실이 아래 두 규칙의 비용을 0 으로 만든다 -- 뒤에는
        # training_personnel(19)·other_quality_system(20) 뿐이라 1~17번에 이미 앉은 행은
        # first-match-wins 로 구조적으로 보호된다("순서를 자산으로 쓴다"의 최대 사례).
        patterns=(
            # v8: 보고 의무 불이행(MDR·field alert·3-day report 등). 능동/수동 양쪽 어순.
            # rescue_ok 41 · collateral 0.
            r"(?:\b(?:fail\w*\s+to|(?:did|do|does|ha[sd]|have|was|were|is|are)\s+not)"
            r"\s+(?:been\s+)?(?:submit|sent|send|file|forward)\w*\b.{0,80}\breports?\b)"
            r"|(?:\breports?\b.{0,80}\b(?:was|were|ha[sd]|have|is|are)\s+not"
            r"\s+(?:been\s+)?(?:submit|sent|send|file|forward)\w*)",
            # v8: FDCA 503B 위탁제조소(outsourcing facility)의 등록·보고 의무.
            # ★bare "outsourcing facility" / bare "503B" 로 넓히지 **않는다** -- 읽어보니
            # 셋을 끌어온다: ①483 양식 라벨값 파편(v6 가 캐치올로 내린 것을 되돌린다)
            # ②"essentially a copy" 미승인약 12건(범위밖) ③용기/표시 16건(정답은
            # labeling_packaging 이고 별건이다). 절 구절이라야 이 셋이 배제된다.
            # rescue_ok 53 · collateral 0.
            r"\boutsourcing\s+facilit(?:y|ies)\b"
            r"(?:[\s\S]{0,140}?\b(?:submit\w*|report\w*|regist\w*)"
            r"|[\s\S]{0,140}?\bcompound\w*[\s\S]{0,140}?\bsection\s*503)",
        ),
    ),
    FindingCategory(
        "training_personnel",
        "교육/작업자",
        "Training and personnel",
        ("training", "personnel", "operator", "작업자", "교육", "훈련"),
    ),
    FindingCategory(
        "other_quality_system",
        "기타 품질시스템",
        "Other quality system",
        (),
    ),
)

CATEGORY_BY_CODE = {c.code: c for c in FINDING_TAXONOMY}
FINDING_CATEGORY_CODES = tuple(c.code for c in FINDING_TAXONOMY)


def canonical_json(data: Any) -> str:
    """Stable JSON representation for hashing and SQLite text storage."""
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stable_hash(data: Any) -> str:
    return hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _first_text(*values: Any) -> str:
    for value in values:
        text = _text(value)
        if text:
            return text
    return ""


# [Fix A 2026-07-12 — findings evidence_url 품질 계층] `/findings/` 의 "원본 확인" 링크
# (evidence_url)가 개별 문서가 아니라 목록/데이터셋/API 엔드포인트로 가는 사고가 연속 2건
# 발생했다(사고1 PR#213=MFDS 행정처분·회수→data.go.kr 오픈API 데이터셋 안내 페이지, 사고2=
# MFDS GMP실사→목록 CCBBD03, raw 에는 결과 PDF 가 멀쩡히 있었음). 이 분류기가 단일 진실원
# 이다 -- findings_extractors._evidence_url(추출기 우선순위 필터)과 아래 validate_finding
# (최후 방어선) 양쪽이 이 함수를 통해 evidence_url 을 걸러낸다. stdlib re 만 사용(이 모듈은
# stdlib-only 계약).
#   - serviceKey= : 오픈API 인증키 포함 엔드포인트(키 유출 + 사용자 무의미)
#   - apis.data.go.kr : 오픈API 엔드포인트(문서 아님)
#   - data.go.kr .../openapi.do 등 데이터셋 안내 페이지(개별 사건 열람 불가)
EVIDENCE_URL_BLOCKLIST: tuple[tuple[str, str], ...] = (
    (r"[?&]serviceKey=", "api-key-url"),
    (r"^https?://apis\.data\.go\.kr/", "api-endpoint"),
    (r"^https?://(www\.)?data\.go\.kr/", "dataset-page"),
)


def evidence_url_quality_error(url: Any) -> str:
    """부적합 evidence_url 이면 사유 문자열, 적합하면 ''.

    빈 값은 ''(적합)을 반환한다 -- required 필드 검증은 별도(validate_finding)의 몫이라
    이 분류기와 중복시키지 않는다.
    """
    text = _text(url)
    if not text:
        return ""
    if not re.match(r"^https?://", text, re.IGNORECASE):
        return "non-http"
    for pattern, reason in EVIDENCE_URL_BLOCKLIST:
        if re.search(pattern, text, re.IGNORECASE):
            return reason
    return ""


_ASCII_KEYWORD_PATTERN_CACHE: dict[str, "re.Pattern[str]"] = {}


def _ascii_keyword_pattern(keyword: str) -> "re.Pattern[str]":
    """Compile (and cache) a case-insensitive word-boundary regex for an ASCII keyword.

    A single word becomes ``\\b{word}s?\\b`` (simple plural allowed).  A multi-word
    phrase keeps internal whitespace flexible (``\\s+``) and also allows a trailing
    ``s?`` so "batch record" matches both "batch record" and "batch records".
    """
    pattern = _ASCII_KEYWORD_PATTERN_CACHE.get(keyword)
    if pattern is None:
        words = keyword.split()
        body = r"\s+".join(re.escape(word) for word in words)
        # v10: 경계를 **ASCII 단어문자로만** 정의한다. 파이썬 `re` 의 `\b` 는 한글도
        # `\w` 로 보므로 "Audit Trail과"처럼 조사가 붙으면 뒤쪽 경계가 성립하지 않아
        # 등록해 둔 영문 키워드가 조용히 매칭되지 않았다(전건 대조로 확인).
        pattern = re.compile(
            rf"(?<![0-9A-Za-z_]){body}s?(?![0-9A-Za-z_])", re.IGNORECASE)
        _ASCII_KEYWORD_PATTERN_CACHE[keyword] = pattern
    return pattern


def _keyword_matches(haystack: str, keyword: str) -> bool:
    """v2 match rule: ASCII keywords use word-boundary regex; Hangul keywords keep substring."""
    if keyword.isascii():
        return _ascii_keyword_pattern(keyword).search(haystack) is not None
    return keyword.lower() in haystack


_EXPLICIT_PATTERN_CACHE: dict[str, "re.Pattern[str]"] = {}


def _explicit_pattern(pattern: str) -> "re.Pattern[str]":
    """Compile (and cache) a v3 category `patterns` regex string, case-insensitive."""
    compiled = _EXPLICIT_PATTERN_CACHE.get(pattern)
    if compiled is None:
        compiled = re.compile(pattern, re.IGNORECASE)
        _EXPLICIT_PATTERN_CACHE[pattern] = compiled
    return compiled


def _pattern_matches(haystack: str, pattern: str) -> bool:
    return _explicit_pattern(pattern).search(haystack) is not None


# v5: 역극성 스팬 중립화. 21 CFR 211.113(a) 의 "(drug products) not required to be sterile" 은
# 문자열로는 "sterile" 을 포함하지만 의미는 정반대 -- **무균이 아닌** 제품이다. 이 스팬을 매칭
# 전에 중립 토큰으로 치환해, aseptic_sterility_assurance 의 `\bsteril...` 패턴이 여기에 걸리지
# 않게 한다. 부정어 lookbehind 를 하나씩 늘리는 대신 스팬을 지우는 이유는 두 가지다:
#   · lookbehind 는 고정폭이어야 해서 OCR 이 만드는 가변 공백/줄바꿈("not  required\nto be")을
#     못 따라간다. 여기서는 `\s+` 를 쓸 수 있다.
#   · 스팬 단위라 **문서 전체를 강등시키지 않는다** -- 같은 지적문에 진짜 무균 신호(aseptic,
#     media fill, purporting to be sterile 등)가 따로 있으면 그 신호로 무균에 그대로 남는다.
# `requi\w*` 는 v4 의 보수적 OCR 내성 원칙 범위 안이다(어간 고정 + 접미부만 개방).
_NEGATED_STERILE_RE = re.compile(r"not\s+requi\w*\s+to\s+be\s+steril\w*", re.IGNORECASE)
# 치환 토큰은 어떤 카테고리의 키워드/패턴과도 겹치지 않아야 한다(공백 1칸 -- 삭제하면 앞뒤
# 단어가 붙어 새 단어경계 오탐이 생긴다).
_NEGATED_STERILE_PLACEHOLDER = " "


# ---------------------------------------------------------------------------
# v6: 단어 중간 공백(split-word) 복원 -- 매칭 haystack 한정
# ---------------------------------------------------------------------------
# 스캔 PDF(FDA 483/WL)의 텍스트층은 단어 중간에 공백 한 칸을 끼워 넣는다("appropriate
# laborator y testing", "purporting to be steril e", "obj ectionable"). 분류기는 ASCII
# 키워드를 \b 단어경계 정규식으로 매칭하므로 쪼개진 단어는 **조용히** 매칭에 실패하고 그
# 지적은 덜 구체적인 카테고리(대개 캐치올 other_quality_system)로 떨어진다.
#
# 복원 어휘는 **분류기 자신의 키워드에서 파생**한다(하드코딩 목록이 아니다). v5 교훈의 연장
# 이다 -- 변형을 하나씩 덧붙이면 다음 달 새 손상 위치에서 같은 결함이 재발한다. 어휘를
# FINDING_TAXONOMY 에서 뽑으면 나중에 키워드를 추가해도 복원 규칙이 따라온다(표류 불가).
#
# ★이 복원은 "단어 안 공백을 전부 지우는" 광범위 휴리스틱이 아니다. 조인 결과가 **분류기가
# 실제로 매칭하는 신호어**일 때만 공백을 지운다. 그래서 무관한 산문은 건드릴 수 없다.
_SPLIT_REPAIR_MIN_LEN = 6
# `patterns` 정규식 **소스는 파싱하지 않는다**. 실측 함정: `\b` 의 'b' 가 뒤 단어에 붙어
# "brecords"/"bmanufacturing" 같은 유령 신호어가 만들어졌고, 그 유령이 "SU¢b records"·
# "grade A/B manufacturing" 을 손상으로 오인했다(측정 단계에서 2건 오탐 확인·제거).
# 패턴으로만 도달하는 어휘는 아래에 손으로 적는다.
_SPLIT_REPAIR_PATTERN_WORDS: tuple[str, ...] = (
    "sterile", "sterility", "sterilized", "sterilization", "sterilizing",
    "pyrogen", "pyrogenic", "objectionable", "microorganism",
    "components", "excipients", "substances", "residues", "carryover",
    "facility", "facilities", "laboratories", "variability", "manufacturing",
    "computer", "computerized", "electronic", "annual", "evaluation",
    "outsourcing", "monitor", "validate", "prevent",
    # ★카테고리 신호어가 아니라 **매칭 계층 자신의 어휘**다. v5 의 `_NEGATED_STERILE_RE`
    # ("not requi\\w* to be steril\\w*")는 온전한 단어로 쓰여 있어 "not requi red to be
    # sterile" 처럼 그 구절이 쪼개지면 중립화가 발동하지 못한다(=역극성 결함 재발). 복원이
    # 중립화보다 먼저 도는 순서와 합쳐져, 이 두 단어가 v5 가드를 회피 불가능하게 만든다.
    # 어느 카테고리의 키워드도 아니므로 이 어휘 자체가 새 매칭을 만들 수는 없다.
    "required", "requiring",
)
# 조인하면 **뜻이 바뀌는** 흔한 영어 구는 제외한다. 실측 코퍼스에서 확인된 오탐은 아니고
# (0건) 예방적 제외다 -- "back up the records"(동사구)가 backup(CSV 키워드)으로 바뀌면 안 된다.
_SPLIT_REPAIR_EXCLUDED: frozenset[str] = frozenset({"back up"})
# 왼쪽 조각이 그 자체로 영어 단어인 1글자("a"/"i")면 조인이 문장 뜻을 바꿀 수 있다
# ("a septic tank" -> "aseptic tank"). 일반 규칙에서 빼고, 실측 확인된 "a septic
# processing/conditions" 만 문맥을 요구하는 별도 규칙(_SPLIT_ASEPTIC_RE)으로 복원한다.
_SPLIT_REPAIR_WORDLIKE_HEADS: frozenset[str] = frozenset({"a", "i"})


def _split_repair_vocabulary() -> tuple[str, ...]:
    """분류기가 실제로 매칭하는 ASCII 신호어 집합(복원 대상 어휘)."""
    words: set[str] = set()
    for category in FINDING_TAXONOMY:
        for keyword in category.keywords:
            if keyword.isascii():
                words.update(re.findall(r"[a-z]+", keyword.lower()))
    words.update(_SPLIT_REPAIR_PATTERN_WORDS)
    # _ascii_keyword_pattern 의 `s?` 복수 규칙을 그대로 반영한다("compo nents" 실측 1건 --
    # 키워드는 단수 "component" 지만 원문은 복수형이 쪼개져 있었다).
    words.update({word + "s" for word in list(words) if not word.endswith("s")})
    return tuple(sorted(word for word in words if len(word) >= _SPLIT_REPAIR_MIN_LEN))


def _build_split_word_pattern() -> "re.Pattern[str]":
    """신호어마다 '공백 1칸이 한 번 끼어든' 변형 전체를 모아 하나의 정규식으로."""
    variants: set[str] = set()
    for word in _split_repair_vocabulary():
        for index in range(1, len(word)):
            left, right = word[:index], word[index:]
            if left in _SPLIT_REPAIR_WORDLIKE_HEADS:
                continue
            if f"{left} {right}" in _SPLIT_REPAIR_EXCLUDED:
                continue
            variants.add(re.escape(left) + r"\s" + re.escape(right))
    return re.compile(r"\b(?:" + "|".join(sorted(variants)) + r")\b", re.IGNORECASE)


# 공백은 정확히 1칸(`\s` 1회)만 허용한다 -- 실측 134행이 전부 1칸이었다. 손상이 2회 이상
# 겹친 원문("ste ri I izatio n" -- 공백 3개 + 문자 오인식)은 의도적으로 복원 범위 밖이다.
_SPLIT_WORD_RE = _build_split_word_pattern()
# "a septic": 실측 7건이 전부 "a septic processing" / "a septic conditions" 였고 코퍼스
# 전체에 "septic tank/system/sewer/waste/drain" 은 **0건**이었다. 그래도 "a septic" 은
# 그 자체로 성립하는 영어라 뒤따르는 GMP 문맥을 요구한다(단어경계 뒤 공백만 삭제).
_SPLIT_ASEPTIC_RE = re.compile(
    r"\ba\s(?=septic\s+(?:process|condition|area|technique|fill))", re.IGNORECASE
)


def _repair_split_words(haystack: str) -> str:
    """매칭용 haystack 에서만 쪼개진 신호어를 되붙인다(저장 텍스트는 불변)."""
    repaired = _SPLIT_ASEPTIC_RE.sub("a", haystack)
    return _SPLIT_WORD_RE.sub(lambda m: re.sub(r"\s+", "", m.group(0)), repaired)


# ─── v7: 접착(adhesion) 복원 -- v6 의 **거울상** ────────────────────────────────
# v6 는 "끼어든 공백"("laborator y")을 지웠다. 같은 텍스트층이 반대 손상도 만든다: 공백이
# **탈락**해 앞 단어가 신호어에 들러붙는다("rejection ofcomponents", "Clothing ofpersonnel",
# "materials ofequipment"). 이때도 `\b` 단어경계 키워드는 조용히 빗나가고, 지적은 캐치올이나
# 엉뚱한 카테고리로 간다 -- v5(극성)·v6(분리)와 **같은 계열의 침묵 실패**다.
#
# 라이브 실측(2026-08-02, 14,944행): `of`+신호어 109행. 그중 캐치올 34행이고, 나머지는
# **캐치올이 아니라 엉뚱한 카테고리**에 앉아 있어 캐치올 지표로는 영원히 안 보인다 --
#   · 21 CFR 211.192 "Written records **ofinvestigations** into unexplained discrepancies"
#     5건이 material_supplier_control("components" 가 대신 매치) → deviation_capa 로 가야 한다
#   · 21 CFR 211.80 "receipt ... approval, and rejection **ofcomponents**"
#     5건이 stability_storage("storage" 가 대신 매치) → material_supplier_control
#   · 21 CFR 211.65 "materials and workmanship **ofequipment**"
#     3건이 material_supplier_control → equipment_facility
#
# ★접두어를 `of` **하나로 못박는다**. 실측으로 후보 15종을 재보니 of 109 · in 4 · and 1 이었고,
#   in 의 4건은 손상이 아니라 **실제 영어 단어**였다("in"+"stability"=instability,
#   "in"+"validation"=invalidation). 접두어를 일반화했으면 즉시 오탐이 된다. 이건 "공백 탈락을
#   전부 복원"하는 규칙이 아니라 **측정된 단일 접두어**만 다루는 규칙이다.
_ADHESION_PREFIX = "of"
# 어휘는 v6 와 **같은 파생 함수**를 쓴다(`_split_repair_vocabulary`) -- 신호어가 추가되면 분리
# 복원과 접착 복원이 함께 따라온다. v6 change log §4 의 "하나씩 덧붙이기 재발 방지" 원칙 유지.
#
# 안전성: 파생 어휘는 전부 len>=6 이므로 `of`+어휘 = 8자 이상이고, 그렇게 분해되는 실제 영어
# 단어는 없다(often/office/officer/official/offer/offset/offshore/offline 등은 뒤 조각이 신호어가
# 아니다). 그래도 침묵 표류를 막으려 명시 제외 집합을 두고 테스트로 잠근다.
_ADHESION_EXCLUDED: frozenset[str] = frozenset()


def _build_adhesion_pattern() -> "re.Pattern[str]":
    """`of` 가 신호어에 들러붙은 형태만 골라내는 정규식."""
    words = [
        word
        for word in _split_repair_vocabulary()
        if _ADHESION_PREFIX + word not in _ADHESION_EXCLUDED
    ]
    alternation = "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))
    return re.compile(
        r"\b" + _ADHESION_PREFIX + r"(?=(?:" + alternation + r")\b)", re.IGNORECASE
    )


_ADHESION_RE = _build_adhesion_pattern()


def _repair_adhesion(haystack: str) -> str:
    """매칭용 haystack 에서만 들러붙은 `of` 를 떼어낸다(저장 텍스트는 불변)."""
    return _ADHESION_RE.sub(_ADHESION_PREFIX + " ", haystack)


# 캐치올로 떨어지기 직전에만 보는 규칙(v11). 캐나다 고정 문장은 글의 **첫머리**에서만 맞춘다.
_LAST_STEP_RULES: tuple[tuple[str, "re.Pattern[str]"], ...] = tuple(
    (code, re.compile("(?:" + "|".join(heads) + ")")) for code, heads in (
        ("documentation_records", (
            "the handling of standard operating procedures",
            "the system for reviewing, revising, and approving standard",
            "the traceability, legibility", "the recorded information",
            "the controls were inadequate for creating", "the master production documents", "the master formula",
            "documents were not available", "the retention time for records", "no records were available",
            "the distribution records",
            "[\"“]?the upkeep of (?:[a-z-]+ ){0,2}?(?:records?|documents?|documentation|evidence)")),
        ("quality_unit_oversight", (
            "the implementation of a self-inspection", "the written self-inspection",
            "the assessment to release finished", "senior management",
            "the responsibilities for annual product quality")),
        ("qc_lab_controls", (
            "the receipt, preparation, and/or handling of reagents",
            "the availability or the content of the authentic certificate",
            "the evidence required to demonstrate compliance with finished", "the written specifications were",
            "complete testing was not", "the confirmatory tests", "periodic confirmatory testing",
            "the written procedures and records for retaining", "the company did not retain large enough",
            "tests were not performed according",
            "lots or batches of finished product (?:were not examined|did not comply)",
            "the sampling, testing, and/or specifications for total", "the suitability of the culture media",
            "the expiry date of the prepared culture", "the company did not test the effectiveness of antimicrobial")),
        ("contamination_control", (
            "the availability, implementation, and/or quality of the written sanitation",
            "the implementation and/or the effectiveness of the sanitation", "the written sanitation program",
            "the written hygiene program")),
        ("computer_system_validation", ("the electronic system was not validated",)),
        ("data_integrity", ("the controls put in place for electronic signatures",)),
        ("environmental_monitoring", (
            "the monitoring procedures for microbial", "the environmental sampling methods",
            "the airborne particle monitoring", "the company did not set appropriate alert and action")),
        ("process_validation", ("critical production processes were not validated",)),
        ("equipment_facility", (
            "the premises were not", "the doors, windows", "the working spaces", "water treatment plants",
            "the purified water system", "the .water for injection", "measuring devices were not",
            "the labelling of outlets", "the production areas were not restricted")),
        ("training_personnel", ("the education, experience",)),
    )
)
_RECALL_QUALITY_FAILURE_RE = re.compile(
    r"중금속|카드뮴|이산화황|곰팡이 ?독소|성상|정량법|순도 ?시험|함량|붕해|용출|회분|분진 ?포집"
    r"|미생물 ?(?:한도|시험)|확인 ?시험|관능|품질 ?부적합|품질 ?우려|이물 ?혼입")


# 문서 종류별 마지막 규칙(v11). '기타'로 남은 FDA 483 관찰과 식약처 지적을 읽고 정했다. 위에서부터 먼저 맞는 것을 쓴다.
# 다른 종류의 글(경고서한 등)에는 쓰지 않는다 — 같은 낱말이 거기서는 다른 뜻으로 나온다.
_LAST_STEP_MFDS_SHARED: tuple[tuple[str, str], ...] = (
    ("regulatory_reporting", r"(?:재평가|재심사|실적).{0,40}(?:미제출|제출하지)"),
    ("data_integrity", r"데이터 ?완전성"),
)
_LAST_STEP_BY_DOCUMENT: dict[str, tuple[tuple[str, "re.Pattern[str]"], ...]] = {
    document_type: tuple((code, re.compile(rule)) for code, rule in rules)
    for document_type, rules in {
        "483": (
            ("deviation_capa", r"corrective (?:and preventive )?action|preventive action|non-?conforming"),
            ("qc_lab_controls", r"analytical method|sampling (?:method|plan)|retain sample|system suitability"
                                r"|reference standard|\bpotency\b|laborato1y"),
            ("aseptic_sterility_assurance", r"(?=.*iso ?-?5).*(?:non-?classified|unclassified|non-?sterile)"),
            ("process_validation", r"results cannot be fully verified"),
            ("documentation_records", r"made concurrently|records.{0,60}readily available"),
            ("quality_unit_oversight", r"quality assurance (?:procedures|inadequate|oversight|review)"
                                       r"|organizational structure"),
            ("regulatory_reporting", r"adverse (?:drug )?(?:experience|event)"),
            ("documentation_records", r"document control|critical documents|written documents"
                                      r"|documentation is complete"),
            ("contamination_control", r"insanitary|unsanitary"),
            ("stability_storage", r"not stored under|failure to store"),
            ("environmental_monitoring", r"non-?viable|environmental sampling conducted"),
            ("training_personnel", r"\btrained\b|raining required"),
        ),
        "gmp-inspection": _LAST_STEP_MFDS_SHARED + (
            ("computer_system_validation", r"백업|접근 ?권한|컴퓨터 ?시스템|컴퓨터화|전자 ?문서|메타 ?데이터"),
            ("material_supplier_control", r"(?:수탁|위탁).{0,30}(?:평가|업체|시험)"),
            ("quality_unit_oversight", r"출하 ?승인|자율 ?점검|gmp ?위원회"),
            ("aseptic_sterility_assurance", r"멸균|무균"),
            ("documentation_records", r"기록[할하을]|문서[를화의]|정본|로그북|기록 ?관리"),
            ("qc_lab_controls", r"^(?!.*(?:필터|기록|백업|위탁|멸균|문서)).*"
                                r"(?:시험(?:을|생략|주기| ?(?:결과|절차|항목|방법))"
                                r"|(?:확인|품질|입고|출하|한도) ?시험)"),
            ("equipment_facility", r"방충|방서|건물"),
        ),
        "admin-action": _LAST_STEP_MFDS_SHARED,
    }.items()
}


def _last_step_category(haystack: str, document_type: str) -> str:
    if document_type == "recall-quality" and _RECALL_QUALITY_FAILURE_RE.search(haystack):
        return "complaint_recall"
    head = " ".join(haystack.split())
    for code, rule in _LAST_STEP_BY_DOCUMENT.get(document_type, ()):
        if rule.search(head):
            return code
    return next((code for code, rule in _LAST_STEP_RULES if rule.match(head)), "other_quality_system")


def last_step_category(text: str, document_type: str) -> str:
    """앞 규칙을 건너뛰고 마지막 단계만 본다 — 이미 '기타'로 저장된 행을 옮길 때 쓴다."""
    return _last_step_category(_text(text).lower(), document_type)


# v11 덧붙임(2026-12-29): '인력 수가 부족하다'는 지적. 문장에 "qualified personnel / qualifications" 가 있어 밸리데이션/
# 적격성평가(qualif…)로 갔다. **그 분류로 갔을 때만** 인력/교육으로 바로잡는다 — 다른 카테고리로 가던 글은 건드리지 않는다.
# 기록·문서의 유지관리를 말하는 'maintenance' 는 설비 신호가 아니다. 낱말만 보고 설비/시설로 가던 글(캐나다 고정 문장
# "The maintenance of records was inadequate.")이 있어, 매칭 전에 이 구절의 낱말만 중립 토큰으로 바꾼다(저장 글은 그대로).
_RECORD_MAINTENANCE_WORD_RE = re.compile(
    r"\bmaintenance(?=\s+of\s+(?:the\s+|all\s+|its\s+|these\s+|an?\s+)?(?:[a-z-]+\s+){0,2}?"
    r"(?:records?|documents?|documentation|logs?|logbooks?|evidence|data\s+governance|(?:quality|technical)\s+agreements?)\b)")
# 캐나다 고정 문장 "the establishment and/or the maintenance of a data governance plan was inadequate" 는 데이터 완전성이다.
_DATA_GOVERNANCE_RE = re.compile(r"\bdata\s+governance\b")
_STAFF_SHORTAGE_RE = re.compile(
    r"\bnumber\s+of(?:\s+[a-z-]+){0,3}\s*(?:personnel|staff|employees|operators)\b[^.]{0,100}?"
    r"\b(?:inadequate|insufficient|not\s+(?:adequate|sufficient))\b"
    r"|\bnot\s+an?\s+(?:adequate|sufficient)\s+number\s+of\s*(?:[a-z-]+\s+){0,3}?(?:personnel|staff|employees|operators)\b"
    r"|\b(?:inadequate|insufficient)\s+number\s+of\s*(?:[a-z-]+\s+){0,3}?(?:personnel|staff|employees|operators)\b"
    r"|(?:인력|인원|직원|작업자)(?:\s*수)?(?:가|이|는)?\s*(?:충분하지|부족)")


# 문장이 전부 "The maintenance of (personnel) records was …" 꼴이면 기록 이야기다. 'personnel' 낱말만 보고 교육/작업자로 가던
# 글("maintenance of personnel records")이 있어 키워드 검사보다 먼저 본다. 다른 문장이 하나라도 섞이면 쓰지 않는다.
_RECORD_MAINTENANCE_HEAD_RE = re.compile(
    r"""^[\s"'“‘]*the\s+(?:maintenance|upkeep)\s+of\s+(?:[a-z-]+\s+){0,2}?(?:records?|documents?|documentation|logs?|logbooks?|evidence)\b""")


# 캐나다 고정 문장에서 지적 내용이 아닌 말. 증빙이 다뤄야 할 작업을 늘어놓은 부분(storage·packaging …)과,
# 교육·경험이 부족한 사람의 직책 설명(packaging operations · reporting structure)이다.
_EVIDENCE_SCOPE_RE = re.compile(r"(\bupkeep\s+of\s+evidence\s+was\s+inadequate)\s+for\s+manufacturing,[^.]*")
_PACKAGING_LEAD_RE = re.compile(
    r"\breporting\s+structure\s+of\s+the\s+individual\s+responsible\s+for\s+packaging\s+operations\b")

# 기록 유지관리 문장만 있는 캐나다 글은 "무엇의 기록인지"가 원문 조항에만 있을 때가 있다. 조항은 이때만 본다.
_HC_RECORDS_CLAUSE_RE = re.compile(r"^\s*C\.02\.02[0-4]\b", re.I)
_HC_STABILITY_CLAUSE_RE = re.compile(r"^\s*C\.02\.02[78]\b", re.I)
_PLAIN_RECORDS_RE = re.compile(r"""^[\s"'“‘]*the\s+upkeep\s+of\s+records\s+was\s+inadequate\b[\s."'”’]*$""")
_PERSONNEL_RECORDS_RE = re.compile(r"""^[\s"'“‘]*the\s+upkeep\s+of\s+personnel\s+records\s+was\s+inadequate\b[\s."'”’]*$""")


def classify_finding_category(text: str, document_type: str = "", regulation: str = "") -> str:
    """Deterministic v6 keyword+pattern classifier.

    The order of FINDING_TAXONOMY is part of the contract.  It gives highly
    specific categories such as aseptic processing a chance to match before more
    general quality-system buckets.  A category matches if any of its `keywords`
    (word-boundary regex for ASCII, substring for Hangul) OR any of its explicit
    `patterns` (raw regex, case-insensitive) matches the haystack.  Two
    normalisation steps run before matching, in this order:

      1. v6 -- signal words that a scanned-PDF text layer split with a stray
         space ("laborator y") are re-joined, so a word-boundary keyword cannot
         silently miss them.
      2. v7 -- the mirror damage: a dropped space that glued "of" onto a signal
         word ("ofcomponents") is un-glued, for the same reason.
      3. v5 -- reverse-polarity spans (text that names a signal word only to
         negate it) are neutralised, so a category's signal word cannot be read
         with the opposite of its meaning.

    The order is load-bearing: v5's `_NEGATED_STERILE_RE` is itself written in
    whole words ("not required to be sterile"), so a split inside *that* phrase
    would defeat it.  Repairing first makes the v5 guard strictly harder to
    evade.  Neither step ever mutates the stored finding_text -- both operate on
    a private in-memory haystack.  See the TAXONOMY_VERSION change log above for
    what changed between v1..v6.

    `regulation` 은 캐나다 실사 지적에 붙은 원문 조항("C.02.028 - Stability")이다. document_type 이
    hc-inspection 이고 글만으로 무엇의 기록인지 알 수 없을 때만 쓴다(clause_dependent_categories).
    """
    haystack = _classification_haystack(text)
    if not haystack:
        return "other_quality_system"
    if _only_record_maintenance_sentences(haystack):
        return _record_maintenance_category(haystack, regulation if document_type == HC_INSPECTION_DOCUMENT_TYPE else "")
    found = _first_keyword_category(haystack)
    if found == "validation_qualification" and _STAFF_SHORTAGE_RE.search(haystack):
        return "training_personnel"
    if found:
        return found
    if _DATA_GOVERNANCE_RE.search(haystack):   # 앞 규칙이 모두 비껴간 글만 — 다른 분류로 가던 글은 건드리지 않는다
        return "data_integrity"
    return _last_step_category(haystack, document_type)


def _classification_haystack(text: str) -> str:
    haystack = _repair_adhesion(_repair_split_words(_text(text).lower()))
    haystack = _NEGATED_STERILE_RE.sub(_NEGATED_STERILE_PLACEHOLDER, haystack)
    haystack = _RECORD_MAINTENANCE_WORD_RE.sub("upkeep", haystack)
    haystack = _EVIDENCE_SCOPE_RE.sub(r"\1", haystack)
    return _PACKAGING_LEAD_RE.sub("role", haystack)


def _record_maintenance_category(haystack: str, regulation: str) -> str:
    """기록 유지관리 문장만 있는 글의 분류. 조항이 없으면 글만 보고 정한다."""
    if _PERSONNEL_RECORDS_RE.match(haystack):
        return "documentation_records" if _HC_RECORDS_CLAUSE_RE.match(regulation) else "training_personnel"
    if _PLAIN_RECORDS_RE.match(haystack) and _HC_STABILITY_CLAUSE_RE.match(regulation):
        return "stability_storage"
    return "documentation_records"


def clause_dependent_categories(text: str, document_type: str) -> frozenset[str]:
    """원문 조항에 따라 갈릴 수 있는 분류들. 조항을 볼 필요가 없는 글이면 빈 집합."""
    if document_type != HC_INSPECTION_DOCUMENT_TYPE:
        return frozenset()
    haystack = _classification_haystack(text)
    if _PERSONNEL_RECORDS_RE.match(haystack):
        return frozenset({"training_personnel", "documentation_records"})
    if _PLAIN_RECORDS_RE.match(haystack):
        return frozenset({"stability_storage", "documentation_records"})
    return frozenset()


def _first_keyword_category(haystack: str) -> str:
    for category in FINDING_TAXONOMY:
        if category.code == "other_quality_system":
            continue
        if any(_keyword_matches(haystack, keyword) for keyword in category.keywords):
            return category.code
        if any(_pattern_matches(haystack, pattern) for pattern in category.patterns):
            return category.code
    return ""


def _only_record_maintenance_sentences(haystack: str) -> bool:
    """문장이 전부 "The maintenance of (…) records was …" 꼴인가. 다른 이야기가 한 문장이라도 섞이면 거짓이다."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", haystack.strip()) if s.strip(" \"'“”‘’.")]
    return bool(sentences) and all(_RECORD_MAINTENANCE_HEAD_RE.match(s) for s in sentences)


# FIND-1 M10a: FDA 483 페이지 넘김 헤더(양식 라벨·값 인터리브) 스크럽. 483 PDF 는 페이지가
# 바뀔 때마다 DISTRICT OFFICE ADDRESS / FEI NUMBER / STREET ADDRESS / TYPE OF ESTABLISHMENT
# INSPECTED 등 표지 라벨-값 블록이 텍스트층에 반복 삽입된다. Observation 이 페이지 경계에 걸치면
# 이 블록이 finding 본문(deficiency) 앞에 접두사로 섞여 들어온다. 기존 _FDA483_FOOTER_RE
# (collect_fda_483.py)는 페이지 **하단** 서명/양식 푸터만 잡고, 이 페이지 **상단** 헤더 라벨은
# 못 잡는다 — 게다가 라이브 실측(VA San Diego Healthcare Systems, doc fda483-193454)에서는
# 푸터 마커(FORM FDA 4/DEPARTMENT OF HEAL/PAGE n OF n)가 OCR 누락으로 아예 없는 헤더 파편이
# 나왔다(푸터 절단이 발동하지 못함). 라벨(전부 대문자 — PDF 양식 고정 문구)이 하나도 없으면
# 산문 오탐을 피하기 위해 입력을 그대로 반환한다(byte 불변). 라벨이 있으면 라벨에서 시작해
# 뒤따르는 "헤더 값 토큰"(다른 라벨·날짜범위·FEI 숫자런·전화/팩스·URL·TO: 인명·미국식 주소·
# 도시/주/우편 + 옵션 힌트값)을 탐욕적으로 반복 소비한 스팬을 제거한다.
_FDA483_HEADER_LABELS: tuple[str, ...] = (
    r"DISTRICT OFFICE ADDRESS(?: AND PHONE NUMBER)?",
    r"DATE\(S\) OF INSPECTION",
    r"FEI NUMBER",
    r"NAME AND TITLE OF INDIVIDUAL TO WHOM REPORT IS(?: ISSUED)?",
    r"FIRM NAME",
    r"STREET ADDRESS",
    r"CITY, STATE AND ZIP CODE",
    r"TYPE OF ESTABLISHMENT INSPECTED",
    r"DEPARTMENT OF HEALTH AND HUMAN SERVICES",
    r"FOOD AND DRUG ADMINISTRATION",
)
_FDA483_LABEL_ALT = "(?:" + "|".join(_FDA483_HEADER_LABELS) + ")"
_FDA483_LABEL_RE = re.compile(_FDA483_LABEL_ALT)  # 대소문자 구분 -- 산문 오탐 방지

_FDA483_DATE_CHAIN = r"\d{1,2}/\d{1,2}/\d{2,4}(?:\s*[-,]\s*\d{1,2}/\d{1,2}/\d{2,4})*"
_FDA483_FEI_RUN = r"\d{5,}"
_FDA483_PHONE = r"(?:Fax:)?\(\d{3}\)\d{3}-\d{4}"
_FDA483_URL = r"(?:Industry Information:\s*)?(?:www\.|https?://)\S+"
# TO: 인명·직함은 반드시 **다음 라벨이 뒤따를 때만** 소비한다 -- `|$` 를 허용하면 TO: 가
# 헤더 파편의 마지막 요소일 때 뒤따르는 관찰 본문 전체를 문서 끝까지 삼켜(잡음 제거가 아니라
# 데이터 손실) deficiency 가 통째로 사라진다. 라벨이 안 따라오면 "TO: ..." 는 남긴다(안전 우선).
_FDA483_TO_NAME = r"TO:\s+.*?(?=" + _FDA483_LABEL_ALT + r")"
_FDA483_STREET_ADDR = (
    r"\d+\s+(?:[A-Z][A-Za-z.]*\s+){1,5}"
    r"(?:Dr|St|Ave|Rd|Blvd|Drive|Street|Avenue|Road|Boulevard|Lane|Ln|Way|Pkwy)\.?\b"
)
_FDA483_CITY_STATE_ZIP = r"[A-Z][A-Za-z .]+,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?"

# 값 토큰 순서: 더 구체적인 패턴(날짜/전화/URL/TO:/주소)을 FEI_RUN(순수 5자리+ 숫자런)보다
# 앞에 둔다 -- FEI_RUN 이 먼저면 주소의 5자리+ 번지수(예: "12345 Main St")를 통째로 삼켜버릴 수 있다.
_FDA483_BASE_UNITS: tuple[str, ...] = (
    _FDA483_LABEL_ALT,
    _FDA483_DATE_CHAIN,
    _FDA483_PHONE,
    _FDA483_URL,
    _FDA483_TO_NAME,
    _FDA483_STREET_ADDR,
    _FDA483_CITY_STATE_ZIP,
    _FDA483_FEI_RUN,
)

_FDA483_SPAN_PATTERN_CACHE: dict[tuple[str, str, str], "re.Pattern[str]"] = {}


def _fda483_hint_unit(hint: str) -> str:
    """힌트 문자열 -> 문자 사이 \\s* 유연 매칭 유닛(공백 문자는 버리고 나머지를 \\s* 로 이음).

    OCR 이 "Producer of Sterile Drug Products"의 공백을 지우거나("ofSterile") 끼워 넣는
    변형에 대응한다. 힌트가 비어 있으면 ''(unit 리스트에서 제외).
    """
    chars = [c for c in (hint or "") if not c.isspace()]
    if not chars:
        return ""
    return r"\s*".join(re.escape(c) for c in chars)


def _fda483_span_pattern(establishment_type: str, fei_number: str, firm_name: str) -> "re.Pattern[str]":
    key = (establishment_type or "", fei_number or "", firm_name or "")
    pattern = _FDA483_SPAN_PATTERN_CACHE.get(key)
    if pattern is not None:
        return pattern
    units = list(_FDA483_BASE_UNITS)
    for hint in (establishment_type, fei_number, firm_name):
        unit = _fda483_hint_unit(hint)
        if unit:
            units.append(unit)
    unit_alt = "(?:" + "|".join(units) + ")"
    pattern = re.compile(_FDA483_LABEL_ALT + r"(?:\s*" + unit_alt + r")*")
    _FDA483_SPAN_PATTERN_CACHE[key] = pattern
    return pattern


def strip_fda483_page_header(
    text: str,
    *,
    establishment_type: str = "",
    fei_number: str = "",
    firm_name: str = "",
) -> str:
    """FDA 483 페이지 넘김 헤더(양식 라벨-값 인터리브) 제거(순수 함수).

    483 PDF 는 페이지 경계마다 STREET ADDRESS / FEI NUMBER / TYPE OF ESTABLISHMENT INSPECTED
    등 표지 라벨-값 블록이 텍스트층에 반복돼, Observation 이 페이지에 걸치면 이 블록이 finding
    본문 앞에 섞여 들어온다(collect_fda_483._FDA483_FOOTER_RE 는 페이지 **하단** 서명/양식
    푸터만 잡고 이 **상단** 헤더는 못 잡는다 -- 게다가 푸터 마커 자체가 OCR 누락으로 빠진
    헤더-only 파편도 실재한다). 텍스트에 헤더 라벨(전부 대문자 고정 문구)이 하나도 없으면
    산문 오탐을 피해 입력을 그대로(공백 정규화도 없이) 반환한다. 라벨이 있으면 그 지점부터
    날짜범위/FEI 숫자런/전화·팩스/URL/TO: 인명/미국식 주소/도시·주·우편 + (있으면) 힌트값을
    탐욕적으로 반복 소비한 스팬을 제거하고, 공백을 재정규화해 반환한다.
    """
    if not text:
        return text
    normalized = " ".join(text.split())
    if not _FDA483_LABEL_RE.search(normalized):
        return text
    span_re = _fda483_span_pattern(establishment_type, fei_number, firm_name)
    cleaned = span_re.sub(" ", normalized)
    return " ".join(cleaned.split())


_LABEL_ENTITY_RE = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")


def clean_label(value: Any) -> str:
    """업체명·제목에 남은 HTML 기호(`&#039;`·`&quot;`·`&amp;` 등)를 푼다(한 겹만).

    원문이 빈 따옴표 한 쌍(`&quot;&quot;`)으로 시작하는 이름이 있어 푼 뒤 빈 따옴표도 뗀다.
    기호가 없는 글은 그대로 돌려준다. raw_json·row_json 은 원문이라 여기서 바꾸지 않는다.
    """
    text = _text(value)
    if not _LABEL_ENTITY_RE.search(text):
        return text
    text = _LABEL_ENTITY_RE.sub(lambda m: html.unescape(m.group(0)), text)
    return " ".join(text.replace('""', "").split())


def raw_signal_from_row(
    row: dict[str, Any],
    raw: dict[str, Any],
    *,
    collected_at: str = "",
    extraction_status: str = "captured",
) -> dict[str, Any]:
    """Build a deterministic raw_signals record from an Intake/web-card row."""
    source = _text(row.get("source"))
    document_id = _text(row.get("document_id"))
    source_kind = _text(row.get("type_or_class"))
    raw_json = canonical_json(raw or {})
    row_json = canonical_json(row or {})
    raw_signal_id = "rawsig-" + stable_hash({
        "schema_version": RAW_SIGNAL_SCHEMA_VERSION,
        "source": source,
        "document_id": document_id,
    })[:24]
    return {
        "schema_version": RAW_SIGNAL_SCHEMA_VERSION,
        "raw_signal_id": raw_signal_id,
        "source": source,
        "source_kind": source_kind,
        "document_id": document_id,
        "published_date": _text(row.get("date")) or None,   # 게시일 없음 = null(migration 147)
        "collected_at": _text(collected_at),
        "title": clean_label(_text(row.get("headline"))),
        "firm_name": clean_label(_first_text(row.get("firm"), raw.get("firm"), raw.get("company"), raw.get("manufacturer"))),
        "site_name": clean_label(_first_text(raw.get("manufacturer"), raw.get("company"), raw.get("firm"), row.get("firm"))),
        "site_country": _first_text(row.get("site_country"), raw.get("site_country"), raw.get("country"), raw.get("Site Country")),
        "modality": _text(row.get("modality")),
        "source_url": _first_text(row.get("source_url"), row.get("api_query")),
        "official_url": _text(row.get("official_url")),
        "raw_sha256": hashlib.sha256(raw_json.encode("utf-8")).hexdigest(),
        "raw_json": raw_json,
        "row_json": row_json,
        "extraction_status": _text(extraction_status) or "captured",
    }


def _choose_evidence_url(evidence_url: str, raw_signal: dict[str, Any]) -> str:
    """[Fix A 2026-07-12] 근본 원인 #2 수리: raw_signal.official_url/source_url 무조건
    폴백을 품질 필터 통과 후보만 채택으로 교체한다. official_url/source_url 의 의미는
    소스마다 다르다(483/WL=개별 문서라 대개 적합, MFDS 계열=목록/데이터셋/serviceKey API
    엔드포인트라 부적합) -- serviceKey/API 엔드포인트가 조용히 evidence_url 로 승격되는
    경로를 막는다. 전부 부적합이면 ''(침묵 승격 대신 validate_finding required 에러로
    표면화된다).
    """
    candidates = (_text(evidence_url), _text(raw_signal.get("official_url")), _text(raw_signal.get("source_url")))
    return next((c for c in candidates if c and not evidence_url_quality_error(c)), "")


# 실사일이 들어 있는 raw_json 키를 **이름으로** 훑는다. 소스별 하드코딩 표를 만들지
# 않는 이유는 표가 새 소스에서 조용히 낡기 때문이다(같은 이름을 쓰는 새 소스는 배선 없이
# 잡힌다). 실측(2026-08-27) 기준 세 이름이 각각 한 소스에만 있어 충돌이 없다:
#   record_date            → FDA 483 (483 발부일 = 실사 종료일) · MM/DD/YYYY
#   inspection_end_date    → EU GMP NCR (EudraGMDP) · MHRA GMP NCR · YYYY-MM-DD
#   inspection_end         → MFDS GMP 실사 · YYYY-MM-DD
#   inspection_start_date  → 캐나다 실사 · YYYY-MM-DD
# ★종료일 계열을 먼저 훑고 **시작일은 맨 뒤**다 — 둘 다 있으면 종료일이 이긴다. 캐나다만
#   시작일인 이유는 원천이 `inspectionEndDate` 를 **전 행 null** 로 주기 때문이고(실측
#   1,528/1,528), 없는 값을 지어내지 않는다. 실사 하나의 시작과 끝은 며칠 차이라 "언제
#   실사받았나"에는 시작일로 충분하고, 그 차이는 칼럼 코멘트와 mig 069 에 적어 뒀다.
# ★FDA Warning Letter 의 `letter_date` 는 **넣지 않는다** — 서한일은 실사일이 아니고,
#   `published_date`(게시일)와 차이도 7~14일(정상 발행 지연)이라 고칠 결함이 없다.
# ★web/migrations/066 의 SQL 이 **같은 순서·같은 파싱**을 쓴다. 두 곳이 갈리면 백필분과
#   신규 적재분이 다른 값을 갖게 되므로 테스트가 두 구현의 일치를 잰다.
INSPECTION_DATE_KEYS = ("record_date", "inspection_end_date", "inspection_end",
                        "inspection_start_date")


def inspection_date_from_raw(raw_signal: dict[str, Any]) -> str:
    """규제기관이 실사한 날. 없으면 빈 문자열(부재를 지어내지 않는다).

    `published_date` 를 대체하지 않는다 — 그건 우리가 문서를 확보한 날이고 dedup 키·
    수집 창·발행 축이 전부 그 위에 서 있다. 실사일은 **다른 축**이다.

    왜 필요한가(실측 raw_signals 전수): FDA 483 은 1,994건이 공개일과 다르고 평균 격차가
    1,524일(4.2년)이다. FOIA 일괄 공개분 941건은 공개일이 `2024-01-17` 하나인데 실사는
    2015~2019년이다 — 화면이 2015년 지적을 2024년 것으로 보이게 하고 있었다.
    """
    raw = raw_signal.get("raw_json")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            return ""
    if not isinstance(raw, dict):
        return ""
    # [2026-12-16 #2242] 사람이 원본 PDF 로 확인한 실사일(backfill_483_obs_split 의 manual spec 이 남김)이
    # 있으면 그것이 먼저다 — FDA 목록 record_date 가 실사일과 다른 문서(fda483-70798: 07/11/2015 ↔ 2001).
    verified = raw.get("inspection_date_verified")
    if isinstance(verified, dict):
        parsed = _normalize_inspection_date(_text(verified.get("date")).strip())
        if parsed:
            return parsed
    for key in INSPECTION_DATE_KEYS:
        value = _text(raw.get(key)).strip()
        if not value:
            continue
        parsed = _normalize_inspection_date(value)
        if parsed:
            return parsed
    return ""


def _normalize_inspection_date(value: str) -> str:
    """MM/DD/YYYY 또는 YYYY-MM-DD(뒤에 시각이 붙어도 됨) → YYYY-MM-DD. 아니면 ''.

    ★달력상 없는 날짜는 버린다 — `datetime` 없이 문자열만 보면 `02/30/2015` 가 통과해
    조용히 3월 2일이 된다(SQL 쪽 `to_date` 도 같은 성질이라 왕복 대조로 확인했다).
    """
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", value)
    if m:
        mm, dd, yyyy = m.group(1), m.group(2), m.group(3)
        iso = f"{yyyy}-{mm}-{dd}"
    elif re.match(r"^\d{4}-\d{2}-\d{2}", value):
        iso = value[:10]
    else:
        return ""
    try:
        datetime.date.fromisoformat(iso)
    except ValueError:
        return ""
    return iso


def finding_id_for(raw_signal_id: Any, ordinal: int, text: str) -> str:
    return "finding-" + stable_hash({
        "schema_version": FINDING_SCHEMA_VERSION,
        "raw_signal_id": raw_signal_id,
        "ordinal": int(ordinal),
        "finding_text": text,
    })[:24]


def finding_from_raw_signal(
    raw_signal: dict[str, Any],
    *,
    finding_text: str,
    ordinal: int = 1,
    category_code: str = "",
    evidence_level: str = "A",
    evidence_url: str = "",
    extraction_method: str = "deterministic",
    review_status: str = "accepted",
    finding_language: str = "",
    inspector_names: list[str] | None = None,
    cfr_refs: list[str] | None = None,
    mfds_refs: list[str] | None = None,
    confidence: float = 1.0,
    finding_text_ko: str = "",
    translation_method: str = "",
    regulation: str = "",
) -> dict[str, Any]:
    """Build one grm-finding/v1 record from a validated raw signal."""
    text = _text(finding_text)
    document_type = normalize_document_type(_text(raw_signal.get("source")), _text(raw_signal.get("source_kind")))
    category = category_code or classify_finding_category(text, document_type, regulation)
    finding_id = finding_id_for(raw_signal.get("raw_signal_id"), ordinal, text)
    return {
        "schema_version": FINDING_SCHEMA_VERSION,
        "taxonomy_version": TAXONOMY_VERSION,
        "finding_id": finding_id,
        "raw_signal_id": _text(raw_signal.get("raw_signal_id")),
        "source": _text(raw_signal.get("source")),
        "agency": agency_from_source(_text(raw_signal.get("source"))),
        "document_type": document_type,
        "document_id": _text(raw_signal.get("document_id")),
        "published_date": _text(raw_signal.get("published_date")),
        # 우리가 확보한 날(위)과 규제기관이 실사한 날(아래)은 다른 축이다.
        "inspection_date": inspection_date_from_raw(raw_signal),
        "firm_name": _text(raw_signal.get("firm_name")),
        "entity_id": "",
        "site_name": _text(raw_signal.get("site_name")),
        "site_country": _text(raw_signal.get("site_country")),
        "product_family": _text(raw_signal.get("modality")),
        "modality": _text(raw_signal.get("modality")),
        "category_code": category,
        "category_label_ko": CATEGORY_BY_CODE.get(category, CATEGORY_BY_CODE["other_quality_system"]).label_ko,
        "finding_text": text,
        "finding_language": _text(finding_language),
        "evidence_level": _text(evidence_level),
        "evidence_url": _choose_evidence_url(evidence_url, raw_signal),
        "inspector_names": list(inspector_names or []),
        "cfr_refs": list(cfr_refs or []),
        "mfds_refs": list(mfds_refs or []),
        "extraction_method": _text(extraction_method),
        "confidence": float(confidence),
        "review_status": _text(review_status),
        "finding_text_ko": _text(finding_text_ko),
        "translation_method": _text(translation_method),
    }


def agency_from_source(source: str) -> str:
    source_norm = source.lower()
    if "fda" in source_norm:
        return "FDA"
    if "mfds" in source_norm:
        return "MFDS"
    if "who" in source_norm:
        return "WHO"
    if "health canada" in source_norm or source == "HC":
        return "HC"
    if "ich" in source_norm:
        return "ICH"
    if "eudragmdp" in source_norm or "eu gmp ncr" in source_norm:
        return "EMA"
    if "mhra" in source_norm:
        return "MHRA"
    return source


_FIRM_SUFFIX_RE = re.compile(
    r"\b(inc|llc|ltd|co|corp|corporation|company|limited|lp|llp|pvt|private|gmbh|sa|srl|dba)\b",
    re.IGNORECASE,
)
_FIRM_PUNCT_RE = re.compile(r"[.,]")
_FIRM_WHITESPACE_RE = re.compile(r"\s+")


def normalize_firm_name(name: str) -> str:
    """FIND-1 업체명 정규화(firm_key) — 단일 정의.

    실측(컨트롤 타워, 2026-07): findings.firm_name 982 고유 표기 -> 정규화 시 855 실업체
    (충돌 100그룹, 표본 오병합 0건) — 같은 회사가 구두점/법인접미사 변형(예: "SCA
    Pharmaceuticals" / "SCA Pharmaceuticals, Inc." / "SCA Pharmaceuticals LLC")으로
    흩어져 있던 것을 하나로 묶는다.

    규칙(순서 고정 — web/migrations/013_findings_firm_key.sql 의
    public.grm_normalize_firm_name 이 이 함수의 SQL 복제본이며 반드시 동일 결과를 내야
    한다. 파리티는 tests/test_findings_firm_key.py 로 고정):
      1) HTML 엔티티 복원: `&amp;` -> `&`, `&#039;` -> `'`
      2) lowercase
      3) `[.,]` 제거
      4) 단어경계 법인접미사 제거: inc|llc|ltd|co|corp|corporation|company|limited|lp|llp|
         pvt|private|gmbh|sa|srl|dba (예: "Coherus" 는 안전 -- \\b 가 "co" 를 단어 전체로만
         매치하므로 "coherus" 내부의 "co" 는 매치되지 않는다)
      5) 연속 공백을 1개로 축약 후 trim

    빈 입력(None/공백)은 빈 문자열을 반환한다.
    """
    text = _text(name)
    if not text:
        return ""
    text = text.replace("&amp;", "&").replace("&#039;", "'")
    text = text.lower()
    text = _FIRM_PUNCT_RE.sub("", text)
    text = _FIRM_SUFFIX_RE.sub("", text)
    text = _FIRM_WHITESPACE_RE.sub(" ", text).strip()
    return text


# [개인 사업자 2026-11-23] 업체명 칸이 **사람 이름**인 경우(483 수신 업체가 개인 농장·개인 사업자 —
# 11-23호 'Bennick F Varch'·'Matthew A. Leo'). 2026-11-21 대표 결정(공직자·기관 대표 공식 발표 외 개인 실명 금지)에 따라
# 그 자리는 '개인 사업자' 로 쓴다. 표기는 여기 한 곳(`web/render.py` 가 영어 트리에서 같은 표로 바꾼다 — #1876).
# 판정은 **확실한 꼴만**: 이름 + 가운데 이니셜 + 성(`Bennick F Varch`·`Matthew A. Leo`·`Frederick J. Raal`), 법인·업종 낱말 없음.
# 두 낱말 이름('Novo Nordisk'·'Sanofi Pasteur'·'Excel Vision' — 브리프 483 업체 449곳 실측 8곳이 전부 법인)은 코드가 못 가른다.
REDACTED_PERSON_BY_LANG = {"ko": "개인 사업자", "en": "Individual business"}
_PERSON_NAME_RE = re.compile(
    r"^[A-Z][a-z'\-]+(?:\s+[A-Z][a-z'\-]+)?\s+[A-Z]\.?\s+[A-Z][a-zA-Z'\-]+(?:,?\s+(?:Jr|Sr|II|III|IV)\.?)?$")
_PERSON_TWO_RE = re.compile(r"^[A-Z][a-z'\-]+\s+[A-Z][a-zA-Z'\-]+$")
_ORG_WORD_RE = re.compile(
    r"\b(inc|llc|l\.l\.c|ltd|limited|co|corp|corporation|company|gmbh|ag|sa|spa|srl|bv|nv|plc|pvt|private|pte|kk|oy|ab|"
    r"lp|llp|dba|farms?|ranch|dairy|labs?|laborator\w*|pharma\w*|health\w*|medical|clinic|hospital|cent(?:er|re)|group|"
    r"industr\w*|international|enterprises?|services?|scien\w*|technolog\w*|solutions|products|holdings|partners|"
    r"associates|trust|universit\w*|institute|foundation|research|bio\w*|chem\w*|manufactur\w*|packag\w*|distribut\w*|"
    r"supply|cooperative|coop|feeds?|mill|livestock|cattle|calves|veal|poultry|sales|store|market|the|and|of)\b",
    re.IGNORECASE)
_INDIVIDUAL_ESTABLISHMENT_RE = re.compile(
    r"grower|ranch|farm|dairy|feedlot|producer|calf|veal|clinical investigator|individual", re.IGNORECASE)


def person_firm_name(name: str) -> bool:
    """업체명 칸 값이 **확실히** 사람 이름 꼴이면 True(순수). '개인 사업자' 로 가릴 대상이다."""
    text = _FIRM_WHITESPACE_RE.sub(" ", _text(name)).strip()
    return bool(text) and not _ORG_WORD_RE.search(text) and bool(_PERSON_NAME_RE.match(text))


def person_firm_name_suspect(name: str, establishment_type: str = "") -> bool:
    """확실하진 않지만 사람 이름일 수 있는 업체명(순수 — 경고용): 두 낱말 이름 + 개인 시설 유형(농장·목장·임상시험자 등)."""
    text = _FIRM_WHITESPACE_RE.sub(" ", _text(name)).strip()
    if not text or person_firm_name(text) or _ORG_WORD_RE.search(text):
        return False
    return bool(_PERSON_TWO_RE.match(text)) and bool(_INDIVIDUAL_ESTABLISHMENT_RE.search(_text(establishment_type)))


# [자격박탈 대상자 2026-11-25] FDA 자격박탈 명령(Federal Register 'Final Debarment Order')은 공식 처분이지만 대상이
# **민간 개인**이라 11-21 결정상 실명을 싣지 않는다(06-22 호 실발행분). 문서 제목 '<이름>: Final Debarment Order' 와
# 본문 '… debarring <이름> for/from …' 두 꼴만 잡는다. 법인 낱말이 있으면(회사 자격박탈) 사람이 아니다.
DEBARRED_PERSON_BY_LANG = {"ko": "[자격박탈 대상자]", "en": "[debarred individual]"}
_DEBARMENT_TITLE_RE = re.compile(
    r"(?<![A-Za-z])((?:[A-Z][A-Za-z'\-]*\.?\s+){1,4}[A-Z][A-Za-z'\-]+)\s*[:;]\s*(?:[A-Z][A-Za-z ]{0,40};\s*)?"
    r"(?:Final\s+)?(?:Debarment|Disqualification)\s+Order")
_AGENCY_WORD_RE = re.compile(
    r"\b(?:administration|agency|department|office|service|commission|notice|order|federal|register|hearing|"
    r"denial|final|proposed|rule|docket|united|states|food|drug)\b", re.IGNORECASE)
_DEBARRING_RE = re.compile(
    r"\bdebarring\s+((?:[A-Z][A-Za-z'\-]*\.?\s+){1,4}?[A-Z][A-Za-z'\-]+)(?=\s*(?:,|\(|for\b|from\b|\.|$))")


def debarred_person_names(text: str) -> list[str]:
    """자격박탈 명령 문구 속 개인 이름(순수) — 제목 '<이름>: Final Debarment Order'·본문 'debarring <이름> for …'."""
    out = []
    for rx in (_DEBARMENT_TITLE_RE, _DEBARRING_RE):
        for m in rx.finditer(_text(text)):
            name = m.group(1).strip()
            if not (_ORG_WORD_RE.search(name) or _AGENCY_WORD_RE.search(name)) and name not in out:
                out.append(name)
    return out


def redact_debarred_person(text: str, names: "list[str] | None" = None, lang: str = "en") -> str:
    """자격박탈 대상자 이름 → 역할 표기(순수). `names` 를 안 주면 그 글에서 찾는다. URL 같은 소문자 꼴은 건드리지 않는다."""
    label = DEBARRED_PERSON_BY_LANG.get(lang, DEBARRED_PERSON_BY_LANG["en"])
    for name in sorted(names if names is not None else debarred_person_names(text), key=len, reverse=True):
        text = re.sub(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", label, text)
    return text


def redact_person_firm(name: str, lang: str = "ko") -> str:
    """업체명 칸 값 → 사람 이름이면 '개인 사업자'(그 언어 표기), 아니면 그대로(순수)."""
    return REDACTED_PERSON_BY_LANG.get(lang, REDACTED_PERSON_BY_LANG["ko"]) if person_firm_name(name) else name


# [개인 번지 주소 2026-11-25] 개인 사업자(개인 농장 등) 카드의 원문에는 업체명 자리에 사람 이름이, 그 아래
# 'STREET ADDRESS' 칸에 **집 주소(번지)** 가 있다 — 11-23호 196329 는 이름을 '개인 사업자'로 바꾼 뒤에도 deep
# `source_text` 에 번지가 남았다. 개인정보 최소화: 개인 사업자 카드에서는 번지를 싣지 않고 도시·주 단위까지만 둔다.
# 규제기관 사무소 주소(483 머리말 'DISTRICT ADDRESS' 칸)는 공공기관 주소라 뺀다.
STREET_REDACTED = "[번지 생략]"
_STREET_SUFFIX = (r"(?:Avenue|Ave|Road|Rd|Street|St|Lane|Ln|Drive|Dr|Highway|Hwy|Boulevard|Blvd|Way|Court|Ct|"
                  r"Place|Pl|Trail|Trl|Parkway|Pkwy|Circle|Cir|Pike|Terrace|Ter)")
STREET_ADDRESS_RE = re.compile(
    r"(?<![\w/.\-])(?:[NSEW]\s?)?\d{1,6}[A-Z]?\s+(?:(?:[NSEW]|North|South|East|West)\.?\s+)?"
    r"(?:[A-Z][A-Za-z'\-]+\.?\s+){1,4}" + _STREET_SUFFIX + r"\b\.?")
_AGENCY_ADDRESS_HEAD_RE = re.compile(r"DISTRICT\s+(?:OFFICE\s+)?ADDRESS", re.I)
_AGENCY_ADDRESS_END_RE = re.compile(r"FIRM\s+NAME|STREET\s+ADDRESS|NAME\s+AND\s+TITLE|INDIVIDUAL\s+TO\s+WHOM", re.I)


def street_addresses(text: str) -> list[tuple[int, int, str]]:
    """원문 → 번지 주소 (시작, 끝, 글자) 목록(순수). 규제기관 사무소 주소 칸('DISTRICT ADDRESS' 뒤)은 뺀다."""
    text = _text(text)
    agency = []
    for m in _AGENCY_ADDRESS_HEAD_RE.finditer(text):
        end = _AGENCY_ADDRESS_END_RE.search(text, m.end())
        agency.append((m.end(), min(end.start() if end else len(text), m.end() + 250)))
    return [(m.start(), m.end(), m.group(0)) for m in STREET_ADDRESS_RE.finditer(text)
            if not any(a <= m.start() < b for a, b in agency)]


def redact_street_addresses(text: str) -> str:
    """번지 주소를 `STREET_REDACTED` 로 바꾼다(순수) — 개인 사업자 카드에만 쓴다. 규제기관 주소는 그대로."""
    text = _text(text)
    for start, end, _ in reversed(street_addresses(text)):
        text = text[:start] + STREET_REDACTED + text[end:]
    return text


def redact_person_firm_source(text: str, firm: str) -> str:
    """원문 → 업체명이 사람 이름(개인 사업자)이면 그 이름은 '개인 사업자', 번지는 `STREET_REDACTED` 로(순수).
    법인 업체는 원문 그대로다. 발행 브릿지가 deep `source_text` 를 붙일 때 쓴다(공개 저장소에 실린다)."""
    text, firm = _text(text), _FIRM_WHITESPACE_RE.sub(" ", _text(firm)).strip()
    if not text or not person_firm_name(firm):
        return text
    name_re = re.compile(r"\s+".join(re.escape(t) for t in firm.split()))
    return redact_street_addresses(name_re.sub(REDACTED_PERSON_BY_LANG["ko"], text))


_FIRM_PAREN_RE = re.compile(r"\([^)]*\)")
_FIRM_AND_RE = re.compile(r"\s+and\s+")
_FIRM_AMP_RE = re.compile(r"\s*&\s*")
_FIRM_EDGE_RE = re.compile(r"^\s+|[\s&-]+$")
_FIRM_TRAIL_RE = re.compile(r"[\s&-]+$")
_FIRM_THE_RE = re.compile(r"^the\s+")
_FIRM_TAIL_SUFFIX1_RE = re.compile(r"\s+(incorporated|plc|ag|bv|nv|spa|sas|sarl|kg|bhd)$")
_FIRM_TAIL_SUFFIX2_RE = re.compile(r"\s+(sdn|pte|pty)$")
_HANGUL_RE = re.compile("[가-힣]")


def normalize_firm_name_v2(name: str) -> str:
    """업체명 정규화 v2 — 지식그래프용 보강안. 아직 firm_key 에 배선되지 않았다.

    web/migrations/102_firm_name_normalize_v2.sql 의 public.grm_normalize_firm_name_v2 와 같은
    결과를 내야 한다(규칙 순서 포함). v1 에 더하는 것: 괄호 구간 제거, and->&, 후미 법인접미사
    (incorporated|plc|ag|bv|nv|spa|sas|sarl|kg|bhd|sdn|pte|pty), 선행 The. 한글이 있는 이름은
    v1 결과를 그대로 쓴다.
    """
    text = _text(name)
    if not text:
        return ""
    if _HANGUL_RE.search(text):
        return normalize_firm_name(text)
    text = text.replace("&amp;", "&").replace("&#039;", "'").replace("&#39;", "'")
    text = text.lower()
    text = _FIRM_PAREN_RE.sub(" ", text)
    text = _FIRM_PUNCT_RE.sub("", text)
    text = _FIRM_SUFFIX_RE.sub("", text)
    text = _FIRM_AND_RE.sub(" & ", text)
    text = _FIRM_AMP_RE.sub(" & ", text)
    text = _FIRM_WHITESPACE_RE.sub(" ", text)
    text = _FIRM_EDGE_RE.sub("", text)
    text = _FIRM_THE_RE.sub("", text)
    text = _FIRM_TAIL_SUFFIX1_RE.sub("", text)
    text = _FIRM_TAIL_SUFFIX2_RE.sub("", text)
    return _FIRM_TRAIL_RE.sub("", text)


# 같은 회사의 표기 변종 49개 별칭(26그룹 + 115 의 23 + 118 의 35)(별칭 -> 정본 firm_key). firm_key 자체는 바꾸지 않는다 —
# 업체 URL·firm_watchlist 가 그대로 유효하고, 합쳐 보이는 일은 조회 쪽이 맡는다:
# DB 는 web/migrations/105_firm_alias_groups.sql 의 firm_alias 시드, 정적 업체 페이지는
# 이 사전(web/render.py). 두 시드는 tests/test_firm_alias_groups.py 가 일치를 고정한다.
FIRM_KEY_ALIASES: dict[str, str] = {
    "accurate rx pharmacy consulting accurate rx pharmacy": "accurate rx pharmacy consulting",
    "acrx specialty pharmacy lnc": "acrx specialty pharmacy",
    "agc biologics spa": "agc biologics",
    "akorn ag": "akorn",
    "alvotech hf": "alvotech",
    "american red cross donor and client support center": "american red cross - donor and client support center",
    "american red cross greater alleghenies regio": "american red cross greater alleghenies region",
    "aurobindo pharma (unit vii)": "aurobindo pharma",
    "aurobindo pharma - unit 4": "aurobindo pharma unit 4",
    "aurobindo pharma unit iv": "aurobindo pharma unit 4",
    "avella of deer valley avella": "avella of deer valley",
    "barclay luke & pillai specialty pharmacy pllc": "barclay luke pillai specialty pharmacy pllc",
    "barclay luke & pillai specialty pharmacy pllc meta pharmacy services": "barclay luke pillai specialty pharmacy pllc",
    "bausch and lomb incorporated": "bausch & lomb",
    "bioclinica /clario (eresearch technology )": "bioclinica / clario (eresearch technology )",
    "biocon sdn bhd": "biocon",
    "brookfield medical / surgical supply": "brookfield medical/surgical supply",
    "brookfield medical /surgical supply": "brookfield medical/surgical supply",
    "brookfield medical surgical supplies": "brookfield medical/surgical supply",
    "central admixture pharmacy services (caps)": "central admixture pharmacy services",
    "college pharmacy incorporated": "college pharmacy",
    "crosby’s drugs": "crosbys drugs",
    "curexa - east curexa": "curexa – east curexa",
    "denver solutions leiter's health": "denver solutions leiters health",
    "denver solutions leiter’s health": "denver solutions leiters health",
    "denver solutions oba leiters health": "denver solutions leiters health",
    "dignity health- northridge hospital medical center": "dignity health-northridge hospital medical center",
    "divi's laboratories (unit ii)": "divi's laboratories",
    "dougherty’s pharmacy": "dougherty's pharmacy",
    "downing labs (formerly nuvision pharmacy )": "downing labs",
    "dr reddy's laboratories cto -- unit 6": "dr reddy's laboratories unit 6",
    "dr reddy's laboratories cto unit vi": "dr reddy's laboratories unit 6",
    "dr reddy’s laboratories": "dr reddy's laboratories",
    "dr reddy’s laboratories biologics": "dr reddy's laboratories biologics",
    "dyna labs": "dynalabs",
    "eurorni": "euromi",
    "excelvision - fareva": "excelvision fareva",
    "fagron compounding service fagron sterile services": "fagron compounding services",
    "fagron compounding services fagron sterile services": "fagron compounding services",
    "fin vector oy": "finvector oy",
    "first royal care red mountain compounding": "first royal care red mountain compounding pharmacy",
    "fresenius kabi ag": "fresenius kabi",
    "fusion iv pharmaceuticals axia pharmaceutical": "fusion iv pharmaceuticals axia pharmaceuticals",
    "grandpa’s compounding pharmacy": "grandpa's compounding pharmacy",
    "hartley medical center pharmacy incorporated": "hartley medical center pharmacy",
    "imclone systems ll c": "imclone systems",
    "imprimis njof -": "imprimis njof",
    "infusion partners (subsidiary of bioscrip)": "infusion partners",
    "intas pharmaceutical": "intas pharmaceuticals",
    "intratheca l compounding specialists": "intrathecal compounding specialists",
    "intrathecal compounding specialist": "intrathecal compounding specialists",
    "isomeric pharmacy solution": "isomeric pharmacy solutions",
    "jd and sn": "jd & sn",
    "jiangsu hengrui pharmceuticals": "jiangsu hengrui pharmaceuticals",
    "joe wise pharmacy wise pharmacy": "joe wise pharmacy",
    "johnson and johnson (mcneil)": "johnson & johnson",
    "kalman health & wellness essential wellness pharma 2": "kalman health & wellness essential wellness pharma",
    "kelley-ross & associates kelley-ross compounding pharmacy": "kelley-ross compounding pharmacy",
    "leiter's enterprises leiter's": "leiter’s enterprises",
    "logistic support unit (now operating under del 3-002794-a)": "logistic support unit",
    "mandell’s clinical pharmacy": "mandell's clinical pharmacy",
    "maplerose enterprises pencol pharmacy": "maple rose enterprises pencol pharmacy",
    "master pharm": "masterpharm",
    "medi-fare drug and home health center": "medi-fare drug & home health center",
    "medlmmune uk (astrazeneca/supply biologics)": "medimmune uk",
    "natco pharma (canada)": "natco pharma",
    "new vitalis pharmacy new vitalis pharmacy": "new vitalis pharmacy",
    "nubratori nubratori rx": "nubratori",
    "peanut of america (pca)": "peanut of america",
    "people’s custom rx and clinical care": "people's custom rx and clinical care",
    "pharmacia and upjohn": "pharmacia & upjohn",
    "pharmedium service": "pharmedium services",
    "region care (northwell health)": "region care",
    "right value drug stores carie boyd’s prescription shop": "right value drug stores carie boyd's prescription shop",
    "rx south rx3 pharmacy": "rxsouth ( rx3 pharmacy)",
    "samsung biologic": "samsung biologics",
    "sanofi spa": "sanofi",
    "south coast specialty compounding (park pharmacy and compounding)": "south coast specialty compounding",
    "sun pharmaceutical medicare (spml)": "sun pharmaceutical medicare",
    "suzhou suncadia biopharmaceutical": "suzhou suncadia biopharmaceuticals",
    "the american national red cross": "american national red cross",
    "the wellness pharmacy": "wellness pharmacy",
    "triangle compounding cary nc": "triangle compounding",
    "unique pharmaceuticals": "unique pharmaceutical",
    "veganicskn": "veganic skn",
    "w & c apothecary the apothecary": "w & c the apothecary",
    "zions rx formulations services rx formulation serv": "zions rx formulations services rx formulations serv",
    # 203(2026-12-24): 식약처 문서 표기 둘 — 사업자번호 같음.
    "(주)삼현제약": "주식회사삼현제약",
}


def canonical_firm_key(firm_key: str) -> str:
    """별칭이면 정본 firm_key, 아니면 입력 그대로."""
    return FIRM_KEY_ALIASES.get(firm_key, firm_key)


# ----------------------------------------------------------------------------
# 국가 정규화(country_key) — web/migrations/055_findings_country_key.sql 의
# public.grm_normalize_country(지금 정의는 215) 가 이 사전/함수의 SQL 복제본이다(순서는 무관하되 키
# 집합·값은 반드시 일치 -- 파리티는 tests/test_findings_country_key.py 로 고정).
#
# 매핑 정본: 왼쪽 주석 = ISO 3166-1 alpha-2 코드, 오른쪽 = 소문자로 접힌 원문 변종.
# 대소문자 변종(예: China/CHINA)은 별도 키가 필요 없다 -- normalize_country() 가 비교
# 전에 항상 lower() 를 적용하므로 이미 하나의 키('china')로 수렴한다.
_COUNTRY_CODE_MAP: dict[str, str] = {
    # US
    "united states": "US",
    "usa": "US",
    "미국": "US",
    "united states of america (usa)": "US",
    # PR -- 미국령. country_key 자체는 US 와 분리하되, zone 판정(해외/미국 이분, 예:
    # findings_zone_category())에서는 US 로 합산한다(FDA 관할 미국령이자 제약 제조
    # 거점 -- 합산 판단은 이 함수가 아니라 소비 측 책임).
    "푸에르토리코": "PR",
    # KR
    "대한민국": "KR",
    "republic of korea": "KR",
    "south korea": "KR",
    "the republic of korea": "KR",
    "korea": "KR",
    # IN / CN / JP / DE / CA / FR
    "india": "IN",
    "인도": "IN",
    "china": "CN",
    "중국": "CN",
    "japan": "JP",
    "일본": "JP",
    "germany": "DE",
    "독일": "DE",
    "canada": "CA",
    "캐나다": "CA",
    "france": "FR",
    "프랑스": "FR",
    # GB / IS / IT / MY / ES / BE / HU
    "united kingdom": "GB",
    "영국": "GB",
    "iceland": "IS",
    "italy": "IT",
    "이탈리아": "IT",
    "malaysia": "MY",
    "spain": "ES",
    "스페인": "ES",
    "belgium": "BE",
    "벨기에": "BE",
    "hungary": "HU",
    # TW / CH / CY / AU / IE / SE / JO
    "taiwan": "TW",
    "대만": "TW",
    "switzerland": "CH",
    "cyprus": "CY",
    "사이프러스": "CY",
    "australia": "AU",
    "호주": "AU",
    "ireland": "IE",
    "아일랜드": "IE",
    "sweden": "SE",
    "스웨덴": "SE",
    "jordan": "JO",
    # GR / DK / NL / MX / CZ / LT / PL / CL
    "greece": "GR",
    "그리스": "GR",
    "denmark": "DK",
    "덴마크": "DK",
    "netherlands": "NL",
    "네덜란드": "NL",
    "mexico": "MX",
    "멕시코": "MX",
    "czechia": "CZ",
    "lithuania": "LT",
    "poland": "PL",
    "chile": "CL",
    # AT / RO / ZA / BD / ID / LB / PT / SK / LK / TR
    "austria": "AT",
    "오스트리아": "AT",
    "romania": "RO",
    "루마니아": "RO",
    "south africa": "ZA",
    "남아프리카 공화국": "ZA",
    "bangladesh": "BD",
    "indonesia": "ID",
    "인도네시아": "ID",
    "lebanon": "LB",
    "portugal": "PT",
    "포르투갈": "PT",
    "slovakia": "SK",
    "sri lanka": "LK",
    "turkey": "TR",
    "türkiye": "TR",
    # NO / FI / VN / BY / SI / IL
    "노르웨이": "NO",
    "핀란드": "FI",
    "vietnam": "VN",
    "베트남": "VN",
    "벨라루스": "BY",
    "슬로베니아": "SI",
    "이스라엘": "IL",
    # ------------------------------------------------------------------
    # [057] FDA Data Dashboard API(inspections_classifications) CountryName
    # 확장분 -- web/migrations/057_grm_normalize_country_ddapi.sql 이 이 27개를
    # 동일하게 SQL 함수 본문에 추가한다(파리티 대상). 6개(KR/CZ/FI/IL/SI/NO)는
    # 기존 코드를 재사용하고(같은 나라의 미국 정부 공식 영문 국호가 findings
    # 소스들의 표기와 달랐을 뿐), 21개는 이 확장 전까지 findings.site_country
    # 축에 전혀 없던 신규 코드다. DDAPI 실측 62개국 중 35개는 기존 47개 코드
    # 매핑으로 이미 커버되고(예: "United States"/"India"/"China" 등은 변형 없이
    # 그대로 매치), 아래 27개가 그 나머지 전부다(35+27=62, 잔여 미매핑 0 --
    # tests/test_findings_country_key.py DdapiCountryCoverageTest 로 고정).
    "korea (the republic of)": "KR",  # DDAPI 공식 표기(기존 KR 5변종에 추가)
    "singapore": "SG",
    "czech republic": "CZ",           # 기존 "czechia" 와 별도 표기(같은 CZ)
    "finland": "FI",                  # 기존 "핀란드" 의 영문 표기
    "israel": "IL",                   # 기존 "이스라엘" 의 영문 표기
    "brazil": "BR",
    "slovenia": "SI",                 # 기존 "슬로베니아" 의 영문 표기
    "thailand": "TH",
    "malta": "MT",
    "argentina": "AR",
    "croatia": "HR",
    "hong kong sar": "HK",
    "norway": "NO",                   # 기존 "노르웨이" 의 영문 표기
    "colombia": "CO",
    "new zealand": "NZ",
    "bulgaria": "BG",
    "dominican republic (the)": "DO",
    "latvia": "LV",
    "oman": "OM",
    "costa rica": "CR",
    "egypt": "EG",
    "macao": "MO",
    "philippines": "PH",
    "uruguay": "UY",
    "aruba": "AW",
    "estonia": "EE",
    "united arab emirates": "AE",
    # [215] 경고서한에 적혔지만 이름표에 없던 나라 9곳 + 푸에르토리코 영문 표기.
    "turks & caicos islands": "TC",
    "albania": "AL",
    "russia": "RU",
    "honduras": "HN",
    "armenia": "AM",
    "ukraine": "UA",
    "guatemala": "GT",
    "panama": "PA",
    "vanuatu": "VU",
    "puerto rico": "PR",
}
_COUNTRY_WHITESPACE_RE = re.compile(r"\s+")
_COUNTRY_HANGUL_RE = re.compile(r"[가-힣]")

# 화면 표시용 보충 표기. 기존 한국어 라벨은 _COUNTRY_CODE_MAP에서 가져온다.
_COUNTRY_LABELS_KO_ADDITIONS = {
    "AE": "아랍에미리트",
    "AL": "알바니아",
    "AM": "아르메니아",
    "AR": "아르헨티나",
    "AW": "아루바",
    "BD": "방글라데시",
    "BG": "불가리아",
    "BR": "브라질",
    "CH": "스위스",
    "CL": "칠레",
    "CO": "콜롬비아",
    "CR": "코스타리카",
    "CZ": "체코",
    "DO": "도미니카공화국",
    "EE": "에스토니아",
    "EG": "이집트",
    "GT": "과테말라",
    "HK": "홍콩",
    "HN": "온두라스",
    "HR": "크로아티아",
    "HU": "헝가리",
    "IS": "아이슬란드",
    "JO": "요르단",
    "LB": "레바논",
    "LK": "스리랑카",
    "LT": "리투아니아",
    "LU": "룩셈부르크",
    "LV": "라트비아",
    "MO": "마카오",
    "MT": "몰타",
    "MY": "말레이시아",
    "NE": "니제르",
    "NG": "나이지리아",
    "NZ": "뉴질랜드",
    "OM": "오만",
    "PA": "파나마",
    "PH": "필리핀",
    "PL": "폴란드",
    "RU": "러시아",
    "SA": "사우디아라비아",
    "SG": "싱가포르",
    "SK": "슬로바키아",
    "TC": "터크스 케이커스 제도",
    "TH": "태국",
    "TR": "튀르키예",
    "UA": "우크라이나",
    "UY": "우루과이",
    "VU": "바누아투",
}


def country_labels_ko() -> dict[str, str]:
    """국가 코드별 표시명. 기존 표기가 여럿이면 처음 등록된 표기를 쓴다."""
    labels: dict[str, str] = {}
    for name, code in _COUNTRY_CODE_MAP.items():
        if _COUNTRY_HANGUL_RE.search(name):
            labels.setdefault(code, name)
    return {**_COUNTRY_LABELS_KO_ADDITIONS, **labels}


_COUNTRY_LABELS_KO = country_labels_ko()
_COUNTRY_TERMS = {
    **_COUNTRY_CODE_MAP,
    **{code.lower(): code for code in _COUNTRY_LABELS_KO},
    **{label: code for code, label in _COUNTRY_LABELS_KO.items()},
    "u.s.": "US",
    "u.s.a.": "US",
    "united states of america": "US",
    "uk": "GB",
    "u.k.": "GB",
    "한국": "KR",
    "korea republic of": "KR",
    "korea the republic of": "KR",
    "키프로스": "CY",
    "터키": "TR",
    "남아프리카공화국": "ZA",
    "luxembourg": "LU",
    "niger": "NE",
    "nigeria": "NG",
    "russian federation": "RU",
    "saudi arabia": "SA",
    "사우디": "SA",
    "유럽연합": "EU",
    "유럽 연합": "EU",
    "european union": "EU",
    "eu": "EU",
    "e.u.": "EU",
}


def match_country_term(value: str) -> str:
    """국가·지역 입력란의 전체 값을 등록된 용어와 비교한다."""
    term = unicodedata.normalize("NFKC", _text(value))
    return _COUNTRY_TERMS.get(" ".join(term.split()).casefold(), "")


def normalize_country(value: str) -> str:
    """FIND-1 소재국 정규화(country_key) — 단일 정의.

    실측(컨트롤 타워, 2026-08): findings.site_country 는 자유 텍스트다. distinct 85종
    (빈값 제외)이 있고, 같은 나라가 영/한/전체대문자/정식국호로 최대 5중 분열돼 있다
    (한국 5종: 대한민국/Republic of Korea/South Korea/The Republic of Korea/Korea,
    미국 4종: United States/USA/미국/United States of America (USA), 중국 3종 등).
    ISO 3166-1 alpha-2 코드로 수렴시킨다.

    web/migrations/055_findings_country_key.sql 이 원본 47코드 매핑을 만들었고
    057_grm_normalize_country_ddapi.sql 이 FDA Data Dashboard API(inspections_
    classifications) CountryName 표기 27종을 추가했다(47→68 코드로 확장).
    215_country_names_wl.sql 이 10종을 더했다(68→77 코드). 마지막 파일(215)의
    public.grm_normalize_country 정의가 이 함수의 SQL 복제본이며 반드시 동일 결과를 내야 한다(파리티는
    tests/test_findings_country_key.py 로 고정).

    처리: trim → 연속 공백 1칸 축약 → 소문자 비교 → 매핑 정본(_COUNTRY_CODE_MAP) 조회.

    매핑에 없거나 빈 입력이면 빈 문자열을 반환한다(NULL 이 아니다 -- 추측 금지 규율:
    모르는 나라를 임의 코드로 찍지 않는다. 값이 없으면 비워 둔다).

    ★PR(푸에르토리코)은 별도 코드로 반환한다 -- 미국 zone 으로 합산할지는 이 함수가
    아니라 호출 측(예: findings_zone_category())의 책임이다.
    """
    text = _text(value)
    if not text:
        return ""
    normalized = _COUNTRY_WHITESPACE_RE.sub(" ", text).strip().lower()
    return _COUNTRY_CODE_MAP.get(normalized, "")


def validate_raw_signal(record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in RAW_SIGNAL_REQUIRED_FIELDS:
        if not _text(record.get(key)):
            errors.append(f"raw_signals.{key} required")
    if record.get("schema_version") != RAW_SIGNAL_SCHEMA_VERSION:
        errors.append("raw_signals.schema_version must be grm-raw-signal/v1")
    for key in ("raw_json", "row_json"):
        try:
            json.loads(_text(record.get(key)))
        except json.JSONDecodeError:
            errors.append(f"raw_signals.{key} must be JSON text")
    if len(_text(record.get("raw_sha256"))) != 64:
        errors.append("raw_signals.raw_sha256 must be a sha256 hex digest")
    return errors


def validate_finding(record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in FINDING_REQUIRED_FIELDS:
        if not _text(record.get(key)):
            errors.append(f"findings.{key} required")
    if record.get("schema_version") != FINDING_SCHEMA_VERSION:
        errors.append("findings.schema_version must be grm-finding/v1")
    if record.get("taxonomy_version") not in TAXONOMY_VERSIONS:
        errors.append(
            "findings.taxonomy_version must be one of " + ", ".join(TAXONOMY_VERSIONS)
        )
    if record.get("category_code") not in CATEGORY_BY_CODE:
        errors.append("findings.category_code must be in grm-finding-taxonomy/v1")
    if record.get("document_type") not in DOCUMENT_TYPES:
        errors.append(
            "findings.document_type must be one of " + ", ".join(DOCUMENT_TYPES)
            + f": {_text(record.get('document_type'))[:60]}"
        )
    if record.get("evidence_level") not in EVIDENCE_LEVELS:
        errors.append("findings.evidence_level must be A/B/C")
    # [Fix A 2026-07-12] 최후 방어선 — 어느 경로로 만들어졌든(추출기/수동/백필) evidence_url
    # 이 목록/API/serviceKey 클래스면 POST 전에 반드시 거부되고 extraction report
    # invalid_errors 로 관측된다. 빈 값은 위 required 루프의 몫이라 여기선 다루지 않는다
    # (evidence_url_quality_error 자체도 빈 값엔 ''을 반환해 중복 에러를 안 만든다).
    evidence_url_reason = evidence_url_quality_error(record.get("evidence_url"))
    if evidence_url_reason:
        errors.append(
            f"findings.evidence_url {evidence_url_reason}: {_text(record.get('evidence_url'))[:80]}"
        )
    if record.get("extraction_method") not in EXTRACTION_METHODS:
        errors.append("findings.extraction_method invalid")
    if record.get("review_status") not in REVIEW_STATUSES:
        errors.append("findings.review_status invalid")
    confidence = record.get("confidence", 0)
    if not isinstance(confidence, (int, float)) or not (0 <= float(confidence) <= 1):
        errors.append("findings.confidence must be between 0 and 1")
    for key in ("inspector_names", "cfr_refs", "mfds_refs"):
        if not isinstance(record.get(key), list):
            errors.append(f"findings.{key} must be a list")
    errors.extend(_validate_translation_fields(record))
    return errors


def _validate_translation_fields(record: dict[str, Any]) -> list[str]:
    """FIND-1 M6a optional 국문 해석 필드 계약.

    Both fields are additive/optional -- a record that has neither key at all
    (a pre-M6a record) passes untouched. Once either key is present, the pair
    must agree: a non-empty finding_text_ko requires a non-empty
    translation_method, and vice versa; translation_method (when present)
    must be one of TRANSLATION_METHODS.
    """
    errors: list[str] = []
    has_ko_key = "finding_text_ko" in record
    has_method_key = "translation_method" in record
    if not has_ko_key and not has_method_key:
        return errors

    ko = _text(record.get("finding_text_ko")) if has_ko_key else ""
    method = _text(record.get("translation_method")) if has_method_key else ""

    if has_method_key and method not in TRANSLATION_METHODS:
        errors.append(
            "findings.translation_method must be one of " + ", ".join(TRANSLATION_METHODS)
        )
    if ko and not method:
        errors.append("findings.translation_method required when finding_text_ko is set")
    if method and not ko:
        errors.append("findings.finding_text_ko required when translation_method is set")
    return errors


def sqlite_row(record: dict[str, Any]) -> dict[str, Any]:
    """Convert Python list/dict values to JSON strings for SQLite insertion."""
    out: dict[str, Any] = {}
    for key, value in record.items():
        if isinstance(value, (list, dict)):
            out[key] = canonical_json(value)
        else:
            out[key] = value
    return out


def sqlite_schema_ddl() -> str:
    category_check = ", ".join(f"'{code}'" for code in FINDING_CATEGORY_CODES)
    taxonomy_check = ", ".join(f"'{version}'" for version in TAXONOMY_VERSIONS)
    translation_method_check = ", ".join(f"'{method}'" for method in TRANSLATION_METHODS)
    return f"""
CREATE TABLE IF NOT EXISTS raw_signals (
  schema_version TEXT NOT NULL CHECK (schema_version = '{RAW_SIGNAL_SCHEMA_VERSION}'),
  raw_signal_id TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  source_kind TEXT NOT NULL,
  document_id TEXT NOT NULL,
  published_date TEXT NOT NULL,
  collected_at TEXT,
  title TEXT NOT NULL,
  firm_name TEXT,
  site_name TEXT,
  site_country TEXT,
  modality TEXT,
  source_url TEXT,
  official_url TEXT,
  raw_sha256 TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  row_json TEXT NOT NULL,
  extraction_status TEXT NOT NULL,
  UNIQUE (source, document_id)
);

CREATE TABLE IF NOT EXISTS findings (
  schema_version TEXT NOT NULL CHECK (schema_version = '{FINDING_SCHEMA_VERSION}'),
  taxonomy_version TEXT NOT NULL CHECK (taxonomy_version IN ({taxonomy_check})),
  finding_id TEXT PRIMARY KEY,
  raw_signal_id TEXT NOT NULL REFERENCES raw_signals(raw_signal_id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  agency TEXT NOT NULL,
  document_type TEXT NOT NULL,
  document_id TEXT NOT NULL,
  published_date TEXT NOT NULL,
  inspection_date TEXT NOT NULL DEFAULT '',
  firm_name TEXT NOT NULL,
  entity_id TEXT,
  site_name TEXT,
  site_country TEXT,
  product_family TEXT,
  modality TEXT,
  category_code TEXT NOT NULL CHECK (category_code IN ({category_check})),
  category_label_ko TEXT NOT NULL,
  finding_text TEXT NOT NULL,
  finding_language TEXT,
  evidence_level TEXT NOT NULL CHECK (evidence_level IN ('A', 'B', 'C')),
  evidence_url TEXT NOT NULL,
  inspector_names TEXT NOT NULL DEFAULT '[]',
  cfr_refs TEXT NOT NULL DEFAULT '[]',
  mfds_refs TEXT NOT NULL DEFAULT '[]',
  extraction_method TEXT NOT NULL CHECK (extraction_method IN ('deterministic', 'llm_assisted', 'manual')),
  confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
  review_status TEXT NOT NULL CHECK (review_status IN ('accepted', 'needs_review', 'rejected')),
  finding_text_ko TEXT NOT NULL DEFAULT '',
  translation_method TEXT NOT NULL DEFAULT '' CHECK (translation_method IN ({translation_method_check})),
  UNIQUE (raw_signal_id, finding_text)
);

CREATE INDEX IF NOT EXISTS idx_findings_facets
  ON findings (agency, category_code, modality, published_date);
CREATE INDEX IF NOT EXISTS idx_findings_firm
  ON findings (firm_name, published_date);
"""


# ── [11-26] FDA 483 서명란 판독 변형 — **꼬리 전용** 표지(수집기·발행 게이트가 이 함수 하나를 쓴다) ──
# 판독이 서명란 머리 `EMPLOYEE(S)` 를 `EMF'I..OYEE(S)`·`EIM'LOYEE(S)`·`EM PL OYEE($)`·`ENPI.OVEE(S)` 로,
# `SIGNATURE` 를 `SIGNA TURE`·`SIGNATIJRE` 로 깨뜨리면 기존 표지(`EMP…OY`·`SIGNATURE`)가 못 잡는다.
# 공통점은 꼬리 `O‥E‥(S` 다(대문자 O·여는 괄호·S/5/$). 운영 저장 상세 실측(11-26): 이 꼴 336관찰(221문서).
# ★그러나 쪽 경계 **중간**에 박힌 것도 많다 — 표지 뒤로 산문이 이어진다(106768 "EMPL OWEE(S) and reuse.
#   The firm does not track…", 187975·190601·195189). 이것을 자르는 표지로 쓰면 쪽 잇기가 실패한 자리에서
#   관찰이 잘린다(저장 단계 절단 금지 위반). 또 `SIGNAT…` 는 산문 표제 "ELECTRONIC SIGNATURES" 와 겹친다
#   (193583). 그래서 **뒤에 산문이 없을 때만**(소문자 3자+ 낱말 2개 이하) 상세 꼬리의 서명란으로 본다 —
#   이 규칙으로는 문장을 지울 수 없다. 중간 것은 손대지 않는다(게이트도 막지 않는다).
_FDA483_SIGNER_VARIANT_RE = re.compile(
    r"(?<=[A-Za-z.'!;:\~\"\-])O[^\s(]{0,3}E[^\s(]{0,3}[({][S5$]"
    r"|S[I1l]G[NW]A ?T")
_FDA483_PROSE_WORD_RE = re.compile(r"(?<![A-Za-z])[a-z]{3,}(?![A-Za-z])")
FDA483_SIGNER_TAIL_MAX_PROSE = 2


def fda483_signer_variant_tail_start(text: str) -> int | None:
    """상세 꼬리의 판독 변형 서명란 시작 위치(순수 함수). 없으면 None.

    표지 뒤에 산문 낱말이 `FDA483_SIGNER_TAIL_MAX_PROSE` 개 이하일 때만 서명란으로 본다. 시작은 표지가 든
    낱말의 머리이고, 바로 앞 짧은 대문자 조각(`EM PL`·`E MP L` 처럼 판독이 벌린 것)까지 함께 걷는다."""
    t = text or ""
    for m in _FDA483_SIGNER_VARIANT_RE.finditer(t):
        if len(_FDA483_PROSE_WORD_RE.findall(t, m.end())) > FDA483_SIGNER_TAIL_MAX_PROSE:
            continue
        start = m.start()
        while start > 0 and not t[start - 1].isspace():
            start -= 1
        while True:
            head = t[:start].rstrip()
            prev = head[head.rfind(" ") + 1:] if head else ""
            if not prev or len(prev) > 3 or any(ch.islower() for ch in prev) or prev.endswith((".", ",", ":", ";")):
                break
            start = len(head) - len(prev)
        return start
    return None


# ── [11-26] 483 상세 본문 양 — 산문 낱말(소문자 3자 이상) 수와 "본문이 늘었나" 판정(한 벌) ────────────
# 다시 읽기 백필(backfill_483_detail_refresh 의 복원 계수)과 재번역 대기열(findings_detail_export
# --mode stale 의 산문 증가 조건)이 이 두 함수를 함께 쓴다 — 같은 기준이어야 "백필이 늘었다고 센 행"과
# "번역팀에 가는 행"이 맞는다. 쪽 블록 잡문(서명자·머리말·양식 낱말)은 대문자·약어라 거의 세지 않는다.
FDA483_PROSE_TOLERANCE = 0.05
FDA483_PROSE_MIN_GROWTH = 5


def fda483_prose_words(text: str) -> int:
    """본문 양 — 산문 낱말 수(순수 함수)."""
    return len(_FDA483_PROSE_WORD_RE.findall(text or ""))


def fda483_prose_grew(old_text: str, new_text: str) -> bool:
    """새 판이 옛 판보다 본문이 늘었나(순수 함수) — 5낱말 이상이면서 5% 넘게. 판독 흔들림은 늘었다고 보지 않는다."""
    before, after = fda483_prose_words(old_text), fda483_prose_words(new_text)
    return after - before >= FDA483_PROSE_MIN_GROWTH and after > before * (1 + FDA483_PROSE_TOLERANCE)


def fda483_bare_signature_is_prose(text: str, end: int, *, other_marker_near: bool, endpos: int | None = None) -> bool:
    """맨 `SIGNATURE` 표지가 서명란이 아니라 산문 표제("ELECTRONIC SIGNATURES")인가(순수 함수).

    곁(±200자)에 다른 양식 표지가 없고, 표지 뒤 400자 안에 산문 낱말이 `FDA483_SIGNER_TAIL_MAX_PROSE` 개를
    넘으면 산문으로 본다. 수집기의 절단점(`collect_fda_483._footer_cut`)과 발행 게이트가 같이 쓴다."""
    if other_marker_near:
        return False
    stop = len(text or "") if endpos is None else endpos
    return fda483_prose_words((text or "")[end:min(stop, end + 400)]) > FDA483_SIGNER_TAIL_MAX_PROSE


# ── Health Canada 실사 '지적 없음' 표기 ─────────────────────────────────────────
# HC 리포트카드는 지적이 없는 실사에도 관찰 1건을 만들어 문장 "No deficiencies were recorded."
# (조항 칸은 자리표시 'C.02.000 - GMP Sections')를 넣는다. 지적이 아니라 '없다'는 표기다 —
# 12-15 실측으로 151건이 공개 지적사항이 되어 있었다. 문장 **전체**가 이 표기일 때만 해당한다
# (뒤에 다른 내용이 붙으면 지적일 수 있으므로 해당하지 않는다).
_HC_NO_DEFICIENCY_RE = re.compile(r"no\s+deficiencies\s+(?:were|was)\s+recorded\.?", re.IGNORECASE)


def is_hc_no_deficiency_placeholder(text: Any) -> bool:
    """문장 전체가 "No deficiencies were recorded." 인가(공백·마침표·대소문자 차이만 흡수)."""
    return bool(_HC_NO_DEFICIENCY_RE.fullmatch(" ".join(str(text or "").split())))

