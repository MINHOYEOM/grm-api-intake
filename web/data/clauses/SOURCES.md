# 기준 조항 원문 — 원천·이용 조건

`clause_text_collect.py` 가 만든 조항 단위 정적 데이터(`*.json`)의 출처와 이용 조건입니다.
원문은 자르지 않고 전부 저장합니다. 줄이는 것은 화면에서만 합니다. 수집일은 각 파일의 `source.retrieved` 에 있습니다.

| 파일 | 원천 | 공식 원문 | 이용 조건 | 게재 |
|---|---|---|---|---|
| `cfr21.json` | 21 CFR Part 210·211(CGMP) + Part 600·601·606·610(생물의약품 총칙·허가·혈액 CGMP·일반 기준) + Part 212(PET 의약품 CGMP)·1271(세포·조직 제품)·4(복합제품) — 뒤 두 묶음 2026-11-16 추가 | eCFR 공개 API `https://www.ecfr.gov/api/versioner/v1/full/{date}/title-21.xml?part=…`(Part 마다 한 번) | 미국 연방정부 저작물 = 공중 영역(17 U.S.C. §105). eCFR 은 편집본이며 공식 법적 판본(연방관보 CFR)이 아니라는 점을 화면에 밝힙니다. | 전문 |
| `eu_gmp.json` | EudraLex Vol.4 Part I 1~9장 + Annex 1(2022) | `health.ec.europa.eu` 공식 PDF(자료실 `library/eu_gmp.json` 과 같은 주소) | © European Union. 출처를 밝히면 재이용 허용(Commission Decision 2011/833/EU, 위원회 법적 고지). | 전문 |
| `ich.json` | ICH Q7·Q9(R1)·Q10 | `database.ich.org` 공식 PDF | © ICH. 각 지침 표지의 법적 고지: ICH 저작권을 표시하면 사용·복제·배포 허용. 번역·수정본은 그 사실을 표시하고 ICH 가 승인한 것처럼 보이게 하면 안 됩니다 → 국문 번역은 "참고 번역" 표시가 필수입니다. | 전문 |
| `fda_guidance.json` | FDA 가이던스 — 「Data Integrity and Compliance With Drug CGMP: Questions and Answers」(2018-12) · 「Process Validation: General Principles and Practices」(2011-01) · 「Investigating Out-of-Specification (OOS) Test Results for Pharmaceutical Production」(Rev. 1, 2022-05) · 「Quality Systems Approach to Pharmaceutical CGMP Regulations」(2006-09) · 「Sterile Drug Products Produced by Aseptic Processing — CGMP」(2004-09) · 「Contract Manufacturing Arrangements for Drugs: Quality Agreements」(2016-11). 문서별로 나뉘어 들어온다 | fda.gov 공식 PDF(`https://www.fda.gov/media/119267/download` · `/71021/download` · `/158416/download` · `/71023/download` · `/71026/download` · `/86193/download`, 자료실 `library/fda_guidance.json` 항목과 같은 문서) — 이 PC 는 보안 프로그램이 PDF 저장을 암호화하므로 PDF 는 CI 러너에서만 받아 줄 단위 행(텍스트)만 가져왔다(`clause_guidance_collect.py dump` → `build`). 추가 3건(품질시스템·무균공정·품질협약서)은 대표가 fda.gov 에서 직접 받은 PDF 로 줄 행을 만들었고, 같은 경로로 받은 데이터 완전성 Q&A PDF 의 sha256 이 러너 기준값과 같아 원본 그대로임을 확인했다(감시 기준값은 `clause_revision_registry.json`) | 미국 연방정부 저작물 = 공중 영역(17 U.S.C. §105). FDA 가이던스는 구속력 없는 권고이며, 공식 국문본은 없다 → 국문은 GRM 참고 번역(공식 번역 아님) | 전문 + 국문 참고 번역 |
| `mhra_guidance.json` | MHRA 가이던스 — 「'GXP' Data Integrity Guidance and Definitions」(Rev 1, 2018-03; GOV.UK 게시 페이지는 2021-09-27 갱신). PDF 본문 + GOV.UK 페이지에만 있는 'Good Laboratory Practice (GLP)' 절(2021-09-27 추가)을 조항 하나(`GLP`)로 싣는다 | gov.uk 공식 PDF(`https://assets.publishing.service.gov.uk/media/5aa2b9ede5274a3e391e37f3/MHRA_GxP_data_integrity_guide_March_edited_Final.pdf`)와 게시 페이지 `https://www.gov.uk/government/publications/guidance-on-gxp-data-integrity`(자료실 `library/mhra.json` 항목 `mhra-guidance-on-gxp-data-integrity`). 이 PC 는 PDF 저장이 암호화되므로 PDF 는 CI 러너에서만 받아 줄 단위 행만 가져왔다 | Open Government Licence v3.0 — "Contains public sector information licensed under the Open Government Licence v3.0. © Crown copyright." 국문은 GRM 참고 번역이며 MHRA 의 공식 번역도, MHRA 가 보증한 것도 아님. 용어집(§7)·개정 이력(Revision History) 표는 한 줄씩 평탄화돼 실린다 | 전문 + 국문 참고 번역 |
| `who_guidance.json` | WHO 지침 — 「Guideline on data integrity」(WHO Technical Report Series No. 1033, 2021, Annex 4; TRS 996 Annex 5(2016) 대체). 1~13장 번호 문단 전부·References·Further reading·Appendix 1(Example 1~11). 원문 12장은 12.1 없이 12.2 부터다(인쇄본 그대로). 그림·표·제3자 출처 자료 없음(쪽 테두리 선만) | WHO 공식 PDF `https://cdn.who.int/media/docs/default-source/medicines/norms-and-standards/guidelines/inspections/trs1033-annex4-guideline-on-data-integrity.pdf`(게시 페이지 `https://www.who.int/publications/m/item/annex-4-trs-1033`, 자료실 `who-trs1033-annex4`). 주간 원문 대조 `clause_revision_registry.json` 에 PDF sha256 기준선 | CC BY-NC-SA 3.0 IGO(TRS 1033 권 판권면) — 원문 인용 표기와 WHO 가 정한 번역 고지(영어 원문 그대로 + 국문)를 국문 페이지에 싣는다. 국문 번역은 GRM 이 옮긴 것으로 CC BY-NC-SA 4.0 으로 공개하며 이 조건은 이 번역에만 적용된다(이용약관 '저작권과 출처' 2026-12-30 개정). WHO 로고·보증·협력 표현은 쓰지 않는다 | 전문 + 국문 참고 번역 |
| `mfds_gmp.json` | 식약처 「의약품 제조 및 품질관리에 관한 규정」(고시 제2026-89호, 2026-12-18 시행) 조문 제1조~제5조 + 별표 1~18(2의2 포함) | 국가법령정보센터 행정규칙 화면 `https://www.law.go.kr/행정규칙/의약품제조및품질관리에관한규정` — 조문은 `admRulLsInfoR.do?admRulSeq=2100000289860` HTML, 별표는 같은 화면의 첨부 PDF(`flDownload.do?flSeq=…`) | 법령·고시는 저작권법 제7조의 비보호 저작물. 공식 효력은 관보·국가법령정보센터 원문. | 전문(국문) |
| `hc_c02.json` | 캐나다 「Food and Drug Regulations」(C.R.C., c. 870) Part C Division 2(GMP) C.02.003~C.02.029 — 지적사례 조항 페이지 '조항 내용' 전용(/clauses/ 트리 아님) | 캐나다 법무부 공식 XML 저장소 `github.com/justicecanada/laws-lois-xml` 의 `eng/regulations/C.R.C.,_c._870.xml`(커밋·blob 해시·'Current to' 기준일은 파일의 `source`). Justice Laws 사이트는 자동 접속을 보안 확인으로 막아 공식 XML 저장소를 쓴다. 화면 링크는 Justice Laws 조항 주소 | 연방 법령 복제 허용(Reproduction of Federal Law Order, SI/97-5). 공식판이 아니며 공식판은 법무부 게재본. 국문은 GRM 참고 번역 | 전문 + 국문 참고 번역 |
| `hc_gui0001.json` | Health Canada 「Good manufacturing practices guide for drug products (GUI-0001)」(2020-07-01 시행, 페이지 갱신일은 파일의 `source.modified`) — 조문 C.02.002~C.02.030 별 근거(Rationale)·해석(Interpretation) + 앞부분 1~4장 + 부록 A 용어·B 질의응답(조문별)·C 참고문헌. 지적사례 조항 페이지(캐나다 C.02)의 '해석' 블록 전용(/clauses/ 트리 아님) | canada.ca 공식 HTML `https://www.canada.ca/en/health-canada/services/drugs-health-products/compliance-enforcement/good-manufacturing-practices/guidance-documents/gmp-guidelines-0001/document.html`(`clause_hc_gui_collect.py`, IPv4 로 받음 — 이 PC 의 IPv6 경로는 시간 초과. CI 러너는 그대로 받힘, 2026-12-22 확인). 자료실 항목 `health_canada:health-canada-gui-0001` | Canada.ca 이용 약관(`https://www.canada.ca/en/transparency/terms.html`): 비상업적 복제는 허락 없이 가능 — 정확성 확인·제목과 저자(Health Canada) 표시·원문 URL 판의 사본이라는 표시. 상업적 재배포는 서면 허락 필요. 문서 스스로 법령의 일부가 아니라고 밝힌다 → 블록마다 출처·사본·비공식판 문장(시험이 막는다). 해석 번호는 원문 `<ol start>` 그대로(212개) | 전문(영어 원문, 국문 번역 없음) |

## 제외한 것과 남은 일

- **GUI-0001 개정 감시** — 아직 `clause_revision_watch.py` 에 없습니다(데이터가 조항 목록이 아니라 조문 섹션이고, canada.ca HTML 은 페이지 틀이 바뀌어 원문 해시를 그대로 비교할 수 없습니다). 파싱한 본문 해시를 비교하는 감시 방식이 필요합니다. 그 전까지는 `python clause_hc_gui_collect.py` 를 다시 돌려 차이를 봅니다.
- **GUI-0001 국문 참고 번역·부록 B 질의응답 화면** — 데이터에는 있고 화면에는 아직 싣지 않았습니다.
- **식약처 개정 감시** — 법제처 Open API 키(OC)가 없어 이번에는 화면·첨부 PDF 를 한 번 받아 실었습니다. 고시가 개정되면 `admRulSeq` 가 바뀝니다. 키가 생기면 개정 감시(일련번호·시행일 비교 → 재수집)를 붙입니다. 그 전까지는 `clause_text_collect.py --mfds-seq <새 번호>` 로 사람이 다시 돌립니다.
- **식약처 부칙** — 제·개정 이력이라 조문이 아니어서 싣지 않았습니다(공식 화면 링크로 갈음).

## 파서의 한계(PDF)

- 식약처 별표 PDF(HWP 변환본)에는 띄어쓰기 문자가 없어 글자 사이 간격으로 되살렸습니다. 줄 끝에서 한글끼리 이어질 때는 붙였기 때문에, 원문에서 줄 끝이 띄어쓰기였던 자리는 붙어 보일 수 있습니다(예: "요구사항이충족되었는지"). 글자 자체는 바꾸지 않았습니다.

- PDF 의 표(예: ICH Q7 표 1, Annex 1 청정도 표)는 칸 순서가 섞인 글자로 남습니다. 문장은 그대로이고, 화면에는 공식 PDF 링크를 같이 둡니다.
- 소제목만 있고 본문이 없는 번호(예: ICH Q7 `2.1 Principles`)는 빈 조항으로 남겨 목차에만 씁니다.
- 위첨자 각주 번호는 `[1]`, 쪽 아래 각주 문장은 조항의 `notes` 로 보존합니다.
- 표지·목차·문서 지도는 버리지 않고 문서의 `front_matter` 로 둡니다.

## 번역

`translation_queue.json` 이 국문 번역 대기 목록입니다(조항 id·글자 수·원문 해시). 번역은 구독 경로(Codex 배치)로 나중에 합니다. 원문 해시가 바뀐 조항은 다시 번역합니다.

## 개정 감시

조항 문서마다 자료실 항목(없으면 그 이유)과 감시 방법이 `web/data/clause_revision_registry.json` 에 있습니다. `clause_revision_watch.py` 가 주 1회(`grm-clause-revision-watch.yml`) 공식 원천을 다시 받아 기준값과 비교하고, 달라지면 `automation-warning` 이슈 'GRM 조항 원문 개정 감시'에 문서·옛값·새값·영향(조항 페이지 수·재번역 대상 수)을 적습니다. 자료실 최신성 점검 이슈에도 받치는 항목이 새 판·대체로 걸린 조항 문서가 이름으로 적힙니다. 조항 데이터는 자동으로 고치지 않습니다 — 원문 갱신 PR 에서 `python clause_revision_watch.py --rebaseline <문서 키>` 로 기준값을 새로 적습니다.
