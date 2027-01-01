#!/usr/bin/env python3
"""GRM 웹 렌더러 (P2·P4) — `grm-web-card/v1` JSON → 정적 멀티페이지 사이트.

순수·결정론 빌더. `web/data/briefs/*.json`(주차별 브리프)을 읽어 `dist/` 에
랜딩(`index.html`)·아카이브(`archive/index.html`)·브리프 상세
(`briefs/{slug}/index.html`)를 생성한다. 디자인 계약 = `GRM_웹_프로토타입_v4.html`
+ 검색/네비/모션 = `GRM_웹_P4_아카이브검색_프로토타입_v2.html`
(CSS 는 `assets/grm.css` 로 동결 추출).

불변식
  1. 순수 렌더 — 사실/URL/숫자/업체명 무변형(JSON 값 그대로). 렌더러가 보유하는
     텍스트는 디자인 정적 카피(템플릿)와 면책 캐논 문안(brief.html)뿐.
  2. 결정론 — 같은 입력 JSON → 바이트 동일 HTML. `datetime.now`/난수 0,
     정렬은 입력에서만 파생, autoescape on, 출력은 항상 LF/UTF-8.
  3. 정적·$0 — 외부 fetch 0, 런타임 서버 0.
  4. 멀티페이지 — 라우트별 개별 HTML. 링크는 페이지 깊이별 상대경로(호스트 무관).

스키마 한계 2건(§1.a/§1.b)은 결정론 파생으로 처리(v1.1 후보):
  - issue 번호: data/briefs 의 publish_date 오름차순 순위(가장 오래된=1).
  - 브리프 제목: tldr[0] 있으면 사용, 없으면 publish_date 파생 "{Y}년 {M}월 {N}주차".

P4 — 아카이브 교차검색(정적·클라이언트사이드):
  - `dist/assets/search-index.json` 을 빌드시 결정론 파생(카드 1개=1엔트리 + facet
    메타 + 호 메타). 사실/URL/제목 재생성 0 — 카드 기존 값만 담는다(무변형).
  - 검색·필터는 `assets/archive.js`(정적 클라이언트사이드)가 이 인덱스로 동작.
    JS 미로드/fetch 실패 시 서버사이드로 이미 렌더된 호 목록이 그대로 보임(graceful).
  - 상세 카드 앵커는 `document_id`(=card.id) 기준(검색결과→카드 점프 안정화). 인덱스의
    href 와 상세 article id 는 같은 `_card_anchor()` 로 파생 — 항상 일치.
"""
from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import os
import functools
import re
import shutil
import sys
import unicodedata
from pathlib import Path
from typing import Any, Callable

from jinja2 import Environment, FileSystemLoader, select_autoescape
from xml.sax.saxutils import escape as _x

from markupsafe import Markup, escape as _escape

# ── 경로(이 파일 기준 — cwd 무관) ──────────────────────────────────────────────
WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent                 # grm_findings.py 등 저장소 루트 모듈
TEMPLATES_DIR = WEB_DIR / "templates"
PARTIALS_PARENT = WEB_DIR                  # "partials/card.html" 해석용
DATA_DIR = WEB_DIR / "data" / "briefs"
LIBRARY_DIR = WEB_DIR / "data" / "library"      # [자료실] ICH/MFDS 참조 카탈로그 커밋 데이터
LIBRARY_UPDATES_FILE = WEB_DIR / "data" / "library_updates.json"  # [자료실] 주간 자동 갱신 변경 이력
GUIDE_FILE = WEB_DIR / "data" / "guide_content.md"   # [이용안내] 본문 마크다운(정본)
# [다국어 2026-09-05] 영문 이용안내 본문 — **번역 파일이 아니라 또 하나의 정본**이다.
# 한국어 파일과 **같은 h2 순서**여야 한다(목차가 h2 에서 결정론 파생되므로 구조가 어긋나면
# 두 언어판의 목차·딥링크가 갈라진다 — `WebGuideEnTest` 가 모양을 고정한다).
# ★파일이 없으면 영어 이용안내는 **조용히 0장**이다(load_guide 의 부재 관례 그대로).
GUIDE_EN_FILE = WEB_DIR / "data" / "guide_content_en.md"
# [소개 2026-09-06] 소개 페이지(/about/) 본문 — 이용안내와 같은 제한 md 서브셋·같은 부재 관례.
# `# ` 한 줄 = 제목, 첫 `## ` 앞 문단 = 리드, `## ` 마다 한 블록(왼쪽 레이블 + 본문).
# 영문 파일은 번역본이 아니라 또 하나의 정본이며 h2 순서가 같아야 한다(WebAboutTest 가 고정).
ABOUT_FILE = WEB_DIR / "data" / "about_content.md"
# [법무] 개인정보처리방침·이용약관(2026-11-03 시행). 한국어가 정본이고 영문(*_en.md)은 같은 절 순서의
#   번역본이다(충돌 시 한국어 우선 — 영문 문안 첫머리에 명시). 문안은 web/data/legal/*.md.
LEGAL_DIR = WEB_DIR / "data" / "legal"
LEGAL_PAGES = (("privacy_ko", "privacy_en", "privacy/"), ("terms_ko", "terms_en", "terms/"))
ABOUT_EN_FILE = WEB_DIR / "data" / "about_content_en.md"
# [소개 2026-09-06] 연락처 — 푸터 법적 줄과 소개 페이지의 이메일. 값이 비어 있으면
# 그 링크는 **그리지 않는다**(죽은 링크 금지). 사이트에 그대로 실리므로 공개 주소만 넣는다.
CONTACT_FILE = WEB_DIR / "data" / "contact.json"
GLOSSARY_FILE = WEB_DIR / "data" / "glossary.json"   # [용어사전] GMP/규제 용어 커밋 데이터
GLOSSARY_MERGED_FILE = WEB_DIR / "data" / "glossary_merged.json"  # [12-16 용어 병합] 옛 id → 남은 id (301 정본)
GLOSSARY_CASES_FILE = WEB_DIR / "data" / "glossary_cases.json"  # [용어사전→사례] 용어별 findings 검색 건수 커밋 데이터
FIRM_NAMES_KO_FILE = WEB_DIR / "data" / "firm_names_ko.json"  # [12-03 검색] 한글 업체명 → 영문 검색어
# 영어 트리 전용: p_orig_lang=en 모집단에서 다시 센 값. 전체 코퍼스 정본을 재사용하면
# 영어 /findings/가 보여 줄 수와 카드의 수가 갈라진다.
GLOSSARY_CASES_EN_FILE = WEB_DIR / "data" / "glossary_cases_en.json"
GLOSSARY_CASE_CURATION_FILE = WEB_DIR / "data" / "glossary_case_curation.json"  # [용어사전→사례] 사람이 읽고 정한 인용(뺄 것·먼저 보일 것)
# [마케팅 2026-09-28] GMP 용어집 PDF 의 사이트 내 경로(루트 상대). glossary_pdf.py 가 배포 때
# `dist/` 아래 이 경로로 쓰고, 도착 페이지(welcome/)가 이 경로로 링크한다 — 두 곳이 같은
# 상수를 본다. 목록에 없는 파일이라 _headers 가 noindex 를 건다. ★glossary/ 아래에 두지
# 않는다 — 그 아래 디렉터리는 전부 용어 페이지여야 한다(WebGlossaryTermPageTest 의 유령
# 페이지 가드).
GLOSSARY_PDF_PATH = "files/grm-gmp-glossary.pdf"
# 같은 PDF 의 표지 이미지 — 구독 확인 메일(Brevo)이 이 주소의 그림을 싣는다. PDF 와 함께
# 배포마다 다시 그려 표지의 판 날짜·개수가 메일에서도 낡지 않는다.
GLOSSARY_PDF_COVER_PATH = "files/grm-gmp-glossary-cover.png"
# [2026-12-22] 483 회신 점검 질문지 PDF — reply_checklist_pdf.py 가 배포 때 이 경로에 쓴다. 용어집과 같은 구독자 자료.
REPLY_CHECKLIST_PDF_PATH = "files/grm-483-reply-checklist.pdf"
GLOSSARY_FIG_DIR = WEB_DIR / "partials" / "glossary_fig"  # [용어 그림] 용어당 정의를 묘사만 하는 SVG partial(있는 것만)


def _glossary_figure_partial(term_id: str) -> str:
    """용어 그림 partial 경로(web/ 기준 include 이름). 파일이 없으면 "" — 섹션이 조용히 빠진다.
    파일 존재는 커밋된 저장소 상태라 결정론이다(네트워크·난수·now() 0)."""
    p = GLOSSARY_FIG_DIR / f"{term_id}.html"
    return f"partials/glossary_fig/{term_id}.html" if p.is_file() else ""
FINDINGS_FACETS_FILE = WEB_DIR / "data" / "findings_facets.json"  # [검색 유입] 분류·국가·기관 모음 페이지 정본(findings_facets_refresh.py)
# [다국어 2026-09-04] 영어 트리용 같은 정본 — **영어 모집단으로 다시 잰 값**이다
# (`findings_facets_refresh.py --orig-lang en`). 한국어 파일을 받아 표본에서 한글만
# 걸러 쓰지 않는 이유는, 그러면 표본만 고쳐지고 건수·문서수·기관 구성이 한국어인 채로
# 남아 **화면의 머리 숫자가 거짓**이 되기 때문이다.
FINDINGS_FACETS_EN_FILE = WEB_DIR / "data" / "findings_facets_en.json"
FINDINGS_DETAIL_EN_FILE = WEB_DIR / "data" / "findings_detail_en.json"  # [12-14] 영문 483 '구체 내용' 정적 렌더 원문(findings_docs_refresh.py)
PARTIAL_DETAIL_FILE = WEB_DIR / "data" / "partial_detail_findings.json"  # [UI 2단] 483 구체 내용 "원문 일부" 대상(partial_detail_map.py)
FINDINGS_DOCS_FILE = WEB_DIR / "data" / "findings_docs.json"      # [검색 유입] 문서 단위 페이지 정본(findings_docs_refresh.py · 임계 3 + 소스 소거 면제)
QUIZ_FILE = WEB_DIR / "data" / "quiz_bank.json"      # [주간 퀴즈] 정본 문항 뱅크(커밋 데이터)
ASSETS_DIR = WEB_DIR / "assets"
DIST_DIR = WEB_DIR / "dist"

# [브리프→업체 프로파일 브릿지] normalize_firm_name() 은 grm_findings.py 의 파이썬
# 정본(013_findings_firm_key.sql 의 SQL 복제본과 파리티가 유일한 계약)을 그대로
# import 한다 — web/tests/test_render.py 가 이미 동일 sys.path 트릭(REPO_ROOT 삽입)
# 으로 grm_findings 를 import 하고 있어(카테고리 라벨 동기화 대조용) 이 실행 컨텍스트
# (`python web/render.py ...`, repo 루트에서 실행)에서도 구조적으로 문제 없음을 확인—
# render.py 는 스크립트로 직접 실행되므로 sys.path[0] 이 web/ 디렉터리라 REPO_ROOT 를
# 명시적으로 추가해야 한다(cwd 의존 없이 __file__ 기준 — 워크플로/로컬 어디서 실행해도
# 동일). 순수 함수 재사용일 뿐 네트워크·부작용 없음(grm_findings 모듈 최상위는 상수/
# 함수 정의만 — 010 계열 검증됨).
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from law_links import public_law_links  # noqa: E402
from grm_findings import normalize_firm_name as _normalize_firm_name  # noqa: E402
from grm_findings import canonical_firm_key as _canonical_firm_key  # noqa: E402
from grm_findings import FIRM_KEY_ALIASES  # noqa: E402
from grm_findings import REDACTED_PERSON_BY_LANG as _GRM_REDACTED_PERSON_BY_LANG  # noqa: E402
import graph_export  # noqa: E402
import clause_citations  # noqa: E402
# [FDA 지적 조항 × 업체 2026-11-10] 업체 페이지·조항 페이지 블록(로더·매칭·뷰).
import clause_firms_page  # noqa: E402
import clause_outcome_page  # noqa: E402  [조항별 결과 통계] 조항 페이지 "1년 안 경고서한" 블록
# [수입경보 1단계 2026-11-10] 이름 정규화·경보 URL 상수의 단일 정의(수집기 모듈 — stdlib 만 import).
import collect_fda_import_alert as _ia  # noqa: E402
# [정보출처 링크 품질 게이트 2026-09-10] card_scaffold._dual_links 가 이미 신규 발행분을
# 걸러도, 게이트 이전에 발행된 브리프 JSON(`web/data/briefs/*.json`)은 여전히 파일에
# serviceKey= API 원주소를 담고 있다 — 브리프는 매 빌드마다 이 JSON 에서 다시 렌더되므로
# (재수집 없음), 렌더 단에도 같은 분류기로 최후 방어선을 둔다(단일 진실원 재사용).
from grm_findings import evidence_url_quality_error as _evidence_url_quality_error  # noqa: E402
from grm_findings import fda483_signer_variant_tail_start as _gf_signer_variant_tail_start  # noqa: E402
from grm_findings import fda483_bare_signature_is_prose as _gf_bare_signature_is_prose  # noqa: E402
# [WHOPIR 결론 한 줄 2026-11-03] 결론은 접힌 상세(`deterministic_detail.outcome`)에만 있었다.
# 매 빌드가 브리프 JSON 을 다시 렌더하므로(재수집 없음) 과거 호도 이 판정으로 첫 화면에 오른다.
from card_scaffold import whopir_outcome_parts as _whopir_outcome_parts  # noqa: E402
import ncr_deficiencies  # noqa: E402  [부적합 문서 개수 2026-12-25] 기관이 적은 결함 개수 글
from inspection_card import MFDS_SEV as _MFDS_SEV  # noqa: E402  [식약처 등급 2026-12-28]
import card_weight as _cw  # noqa: E402  [카드 무게 2026-11-10] 지적 건수·무지적 판정 공유
import firm_groups as _fg  # noqa: E402  [업체 그룹 묶음 2026-11-23] 등록 근거로만 묶는다

# [다국어 2단계 2026-09-03] 문구 사전 — 키는 한국어 원문, 한국어 빌드는 항등(바이트 불변).
# `tr("…")` 은 render_site 가 언어별로 만드는 번역기, `N_("…")` 은 모듈 상수를 키로
# 표시만 하는 no-op(번역은 쓰는 자리에서 `tr(상수)`). 헬퍼 함수는 `tr=_KO` 기본값으로
# 한국어를 유지한다(테스트가 헬퍼를 직접 부르는 계약 불변). 상세는 web/grm_i18n.py.
if str(WEB_DIR) not in sys.path:
    sys.path.insert(0, str(WEB_DIR))
from grm_i18n import (  # noqa: E402
    KO as _KO, SUPPORTED_LANGS, MissingTranslation, Translator, build_js_catalog,
    hide_reply_address, noop as N_,
)
from wl_anatomy import split_wl_finding  # noqa: E402
import finding_order  # noqa: E402  [원문 번호 2026-12-29] 지적 차례와 번호
import wl_reply_eval  # noqa: E402  [회신 평가 2026-12-27] 경고서한의 회신 평가 글을 문서 끝에 모은다
import source_text_policy  # noqa: E402  [2026-12-29] MHRA 성명서 원문 비공개 정책
from detail_footer import trim_form_footer  # noqa: E402  [12-14] 483 상세 화면 바닥글 걷기(doc-detail.js 와 같은 규칙)
from indexnow_submit import INDEXNOW_KEY as _INDEXNOW_KEY  # noqa: E402  [IndexNow]
import example_page  # noqa: E402  [지적 사례 화면 2026-11-09]
import import_alerts_page  # noqa: E402  [수입경보 2단계 2026-11-10] 전체 목록 화면 뷰
import citation_firms_page  # noqa: E402  [FDA 지적 조항 × 업체 전체 목록 2026-11-10]
import reply_cards  # noqa: E402  [브리프 회신 칸 2026-12-23]
import doc_aftermath  # noqa: E402  [이 실사 뒤 2026-12-25] 483 문서 페이지의 다음 공개 기록
import reply_page  # noqa: E402  [483 회신 점검 2026-12-23] /findings/reply/
import response_cases_page  # noqa: E402  [회신 사례 2026-12-22] 조항 원문 페이지 '회신이 왜 통하지 않았나'
import clause_text_page  # noqa: E402  [기준 조항 원문 2026-11-15] /clauses/ 트리·근거 조항 해석기
import clause_prev_edition  # noqa: E402  [개정 전후 비교 2026-12-25] 조항 페이지 '바뀐 내용'·이전 판 보기
import clause_check_status  # noqa: E402  [조항 원문 대조일 2026-12-21] 조항 페이지 '공식 원문과 대조' 한 줄
import guideline_backlinks  # noqa: E402  [가이드라인→용어·조항 2026-12-17] 자료실 연결의 역방향
import glossary_clause_links  # noqa: E402  [용어→조항 2026-12-17] 조항 페이지가 건 용어 링크의 역방향
import glossary_definitions  # noqa: E402  [규정의 정의 2026-12-24] 규정 용어 조항의 정의 그대로
import clause_reading  # noqa: E402  [조항 읽기 블록 2026-12-16] 지적사례 페이지의 '조항 내용'(문장·참조·항목·식약처 줄)
import clause_eu_page  # noqa: E402  [EU GMP 조항 2026-12-16] /findings/clause/eu-gmp-<문서>/ (한국어 트리)
import deficiency_cases_page  # noqa: E402  [해외 지적 사례 전체 2026-11-10] PMDA·MHRA 전체·조항/용어 블록
import news_page  # noqa: E402  [최근 규제 소식 2026-11-10]
import inspection_notes_page  # noqa: E402  [실사 대비 노트 2026-11-15] 주제별 지적 문장 묶음
import member_intro  # noqa: E402  [회원 기능 알리기 2026-12-30] 첫 화면 배너·푸터 링크의 문구
import monthly_topics_page  # noqa: E402  [월간 주제 모음 2026-12-11] 영어 전용 월간 주제 모음
import doc_gist  # noqa: E402  [구글 품질 2단계 2026-11-20] 국문 짧은 문서 첫머리 'GRM 요지'

# ── 언어 트리 상수 ────────────────────────────────────────────────────────────
# ★첫 사용처(_library_item_view)보다 위에 있어야 한다 — 아래 PagePath 옆에 두었더니
#   import 시점에 NameError 였다(정의 순서가 강제되는 자리).
DEFAULT_LANG = "ko"
LANG_PREFIXES: dict[str, str] = {"ko": "", "en": "en/"}
# 언어 전환 UI·hreflang 이 쓰는 표시 이름(그 언어의 자칭 — 번역 대상이 아니다).
LANG_ENDONYM: dict[str, str] = {"ko": "한국어", "en": "English"}
# `og:locale` — 언어별 고정값(번역 대상 아님).
LANG_OG_LOCALE: dict[str, str] = {"ko": "ko_KR", "en": "en_US"}

# ── v4 디자인 계약에서 가져온 결정론 매핑 ──────────────────────────────────────
# 사실표에서 mono(ASCII 데이터)로 표기하는 라벨(v4 dataLabels 동결). 한글에 mono 금지.
MONO_LABELS = {"발행일", "문서번호", "실사일", "Class", "회수 등급"}
SIG_COLOR = {"High": "var(--hi)", "Med": "var(--med)", "Low": "var(--lo)"}
SECTION_ICON = {"글로벌": "ti-world", "국내": "ti-map-pin", "Recall": "ti-alert-triangle"}
# [D2 2026-09-11] "Intake raw" 는 card_scaffold §13 Evidence 판정의 내부 계약 토큰
# (docs/GRM_card_spec_v16.md:287)이지 방문자 문구가 아니다 — 08-31 발행분 21장 중 20장이
# 그 토큰을 그대로 노출했다. 이미 발행된 브리프 JSON 도 매 빌드 재렌더되므로 프로듀서/
# 스펙 쪽 토큰은 그대로 두고(백필 불필요) **렌더 시점에만** 사람이 읽는 문구로 바꾼다.
# [2026-12-28] "수집기가 보존한"·"공식 인덱스 + 보조 출처" 도 독자가 모르는 말이라 걷었다. 원문을
# 확보한 카드만 "공식 원문"이라 적고, 나머지는 빈 값 — 근거 줄을 그리지 않는다(출처 링크는 그대로).
EVIDENCE_BASIS_LABELS = {"Intake raw": N_("공식 원문"), "공식 인덱스 + 보조 출처": ""}
_SECTION_ICON_DEFAULT = "ti-folder"
MARKS = "①②③④⑤"

# ── [브리프→업체 프로파일 브릿지] 카드 facts → firm_key 스탬프 ────────────────
# card_scaffold.py _w2_extra_*() 실측 기준 업체명을 담는 fact 라벨 4종(카드 유형별
# 배선): WL="업체/제조소", FDA 483="제조소/업체", GMP 정기실태조사="제조소",
# 그 외(행정처분/회수(질)/GMP 인증서/openFDA 회수/HC 회수)="업체". 그 외 유형
# (guidance/FR·rss-news·mfds-notice·safety-letter·legislative·regulation·WHO)은
# 업체 개념 자체가 없는 문서라 매칭 없음 — 정상(링크가 성립하지 않을 뿐).
_FIRM_FACT_LABELS = frozenset({"업체", "제조소", "제조소/업체", "업체/제조소"})
# fact 값 접미사 구분자 — 이 지점 이전까지만 업체명으로 취급한다. 카드유형별로 서로
# 다른 접미사를 붙인다: 행정처분=" (KR)" 국가코드(공백+괄호), FDA 483=" · FEI 12345"
# 식별자(공백+가운뎃점). 한글 법인 표기(예: "경방신약(주)")는 괄호가 공백 없이 바로
# 붙어 있어 오탐하지 않는다 — 013 정규화(normalize_firm_name)가 처리하는 법인접미사/
# 구두점 규칙과는 별개 계층(이 절단은 그 앞단 "카드 표시값 → 순수 업체명" 전처리다).
_FIRM_VALUE_SEPS = (" (", " · ")
_FIRM_PLACEHOLDER = "원문 미기재"

# [개인 사업자 2026-11-23] 개인(농장주 등) 실명을 가린 자리의 표기 — 언어별로 **뷰가** 정한다.
# 11-23호(#1873)에서 `headline_target`·업체 사실값(국·영 공용 코드 칸)에 국문 '개인 사업자'를
# 넣자 영문 페이지 카드 머리·목차·data-firm-key 6곳에 한글이 보였다. 데이터는 국문 한 벌만
# 적고, 영어 트리는 `_card_with_english_narrative` 가 이 표로 바꿔 넘긴다(템플릿은 고르지 않는다).
# 가린 이름은 실제 업체가 아니므로 업체 프로파일로 잇지 않는다(`_firm_key_for_card`).
REDACTED_PERSON_BY_LANG = _GRM_REDACTED_PERSON_BY_LANG   # 표기 단일 출처 = grm_findings(스캐폴드·사전 점검과 같은 표)
REDACTED_PERSON = REDACTED_PERSON_BY_LANG["ko"]

# [영문 사실표 2026-09-23] 사실값 중 **고정 어휘 토큰**(실명이 아니라 상태값)은 영어
# 트리에서 tr() 을 태워 실제로 번역한다 — "미확인"이 업체/제조소 라벨 아래 있어도
# 그 값은 "이름이 없다"는 뜻이지 실제 이름이 아니다. 목록은 실측(web/data/briefs 전량
# 스캔)으로 반복 등장한 것만 싣는다 — 손목록 확장 금지(그때그때 하나씩 실측으로 추가).
_FACT_SENTINEL_VALUES = frozenset({"미확인"})
# 고유명사 사실 라벨 — `_FIRM_FACT_LABELS`(firm_key 매칭 4종)에 `제품`·`대상`·
# `대상품목`을 더한 것. 이 라벨의 값은 그 조직/제품의 **실제 이름**이라 옮기면 존재하지
# 않는 것을 가리키게 되므로 영어 트리에서도 그대로 두고 "한국어 원문" 카운트에서 뺀다
# (README 불변식 #8·#20 과 같은 판단).
_FACT_PROPER_NOUN_LABELS = _FIRM_FACT_LABELS | frozenset({"제품", "대상", "대상품목"})


def _firm_key_for_card(card: dict[str, Any]) -> str:
    """카드 facts → firm_key(013 grm_normalize_firm_name 파리티, grm_findings.py 정본
    import). 라벨이 매칭되는 첫 fact 1개만 확인한다 — 그 fact 의 값이 비어있거나
    placeholder("원문 미기재")면 다른 fact 로 넘어가지 않고 바로 실패(빈 문자열)
    처리한다. 실패 시 card.html 이 data-firm-key 속성 자체를 생략한다.

    순수 함수(로컬 카드 JSON 값만 참조, 네트워크 0) — 빌드 결정론(골든) 계약 유지.

    ★여러 **업체**를 묶은 카드(`merged_multi_firm`)는 업체 프로파일로 잇지 않는다 —
    업체 칸이 `A 외 N개사` 라서 그대로 키를 만들면 어느 업체와도 안 맞는 죽은 키가 된다
    (2026-09-21 동일 일괄 행정처분 접기). 회수·483 병합은 이 플래그가 없어 무변화."""
    if card.get("merged_multi_firm"):
        return ""
    for f in (card.get("facts") or []):
        if f.get("label", "") not in _FIRM_FACT_LABELS:
            continue
        value = str(f.get("value") or "")
        cut = len(value)
        for sep in _FIRM_VALUE_SEPS:
            idx = value.find(sep)
            if idx != -1 and idx < cut:
                cut = idx
        name = value[:cut].strip()
        if not name or name == _FIRM_PLACEHOLDER or name in REDACTED_PERSON_BY_LANG.values():
            return ""
        return _normalize_firm_name(name)
    return ""


# ── 날짜 파생(결정론) ──────────────────────────────────────────────────────────
def _date_parts(date_str: str) -> tuple[int, int, int]:
    y, m, d = (int(x) for x in date_str.split("-"))
    return y, m, d


def title_dateform(publish_date: str, tr: Translator = _KO) -> str:
    """publish_date → "{Y}년 {M}월 {N}주차". 주차 = (day-1)//7 + 1 (결정론)."""
    y, m, d = _date_parts(publish_date)
    week = (d - 1) // 7 + 1
    return tr("{y}년 {m}월 {week}주차", y=y, m=m, week=week)


def _date_dotted(publish_date: str) -> str:
    """"2026-06-22" → "2026 · 06 · 22" (표지 .ch 라벨)."""
    return " · ".join(publish_date.split("-"))


# href 에 들어갈 수 있는 안전 스킴 화이트리스트(방어선). autoescape 는 속성 탈출만 막고
# 스킴(javascript:·data:·vbscript:)은 못 막으므로, 렌더러가 마지막 게이트로 거른다.
# 실데이터 URL 은 전부 http(s) 라 출력 byte-동일(무변형); 비허용 스킴만 ""→링크 생략.
_SAFE_URL_PREFIXES = ("https://", "http://", "/", "#")


def _safe_url(u: str) -> str:
    u = public_law_links(u)   # 이미 발행된 브리프의 법령 API 주소(이용자 ID 포함)도 공개 주소로 낸다
    return u if (u or "").strip().lower().startswith(_SAFE_URL_PREFIXES) else ""


def _brief_tldr(brief_meta: dict[str, Any], lang: str = DEFAULT_LANG) -> list[str]:
    """[다국어 5단계] 읽는 언어의 요약 세 줄.

    ★영어판은 `brief.en.tldr` 만 본다 — 없으면 **빈 리스트**다. 한국어를 대신 끼워 넣으면
      제목·description·본문이 조용히 한국어가 된다(영어 화면에 한국어 = 반쪽 영어 금지).
    """
    key = brief_meta if lang == DEFAULT_LANG else (brief_meta.get("en") or {})
    return [t for t in (key.get("tldr") or []) if str(t).strip()]


def _brief_title(brief_meta: dict[str, Any], tr: Translator = _KO,
                 lang: str = DEFAULT_LANG) -> str:
    """아카이브/표지 제목 = tldr[0] 있으면 사용, 없으면 날짜 파생(§1.b)."""
    tldr = _brief_tldr(brief_meta, lang)
    if tldr:
        return tldr[0]
    return title_dateform(brief_meta.get("publish_date", ""), tr)


def _card_anchor(card: dict[str, Any]) -> str:
    """상세 카드의 안정 앵커 = document_id(=card.id). 검색결과→카드 점프용(P4 §2.2).

    상세 article id·TOC href(brief.html)와 search-index 의 href 가 **모두** 이 함수로
    파생 → 항상 일치(드리프트 0). id 없는 적대/합성 입력은 render_order 폴백.
    """
    cid = str(card.get("id") or "").strip()
    return cid if cid else f"c{card.get('render_order')}"


# ── [백링크 패널 2026-11-04] 지식 그래프 역방향 간선 — 카드 id → 실린 호 ─────────────
# 카드 id 는 문서 id(document_id)와 같은 형식이라 브리프 JSON 만으로 "이 문서가 실린
# 호"를 빌드 때 역으로 셀 수 있다. 앵커는 `_card_anchor`(= 상세 article id)가 낳는 값이라
# 호 페이지에 실제로 존재한다 — 같은 함수에서 파생하므로 별도 크롤 없이 보장되고,
# 테스트가 빌드 산출물에서 한 번 더 대조한다. 공백·슬래시가 든 id(MHRA)는 URL 조각으로
# 안전하지 않아 앵커를 버리고 호 링크만 낸다.
_BACKLINK_SAFE_ANCHOR = re.compile(r"^[A-Za-z0-9_.:\-]+$")


def build_card_issue_index(briefs: "list[dict[str, Any]]") -> "dict[str, list[dict[str, str]]]":
    """카드 id → [{date, anchor}] (날짜 내림차순). 렌더되는 카드만 센다."""
    out: dict[str, list[dict[str, str]]] = {}
    for b in briefs:
        pub = (b.get("brief") or {}).get("publish_date", "")
        if not pub:
            continue
        for c in b.get("cards") or []:
            cid = str(c.get("id") or "").strip()
            if not cid or not _is_renderable(c):
                continue
            anchor = _card_anchor(c)
            ent = {"date": pub,
                   "anchor": anchor if _BACKLINK_SAFE_ANCHOR.match(anchor) else ""}
            if all(e["date"] != pub for e in out.setdefault(cid, [])):
                out[cid].append(ent)
    for lst in out.values():
        lst.sort(key=lambda e: e["date"], reverse=True)
    return out


def build_backlink_panel(kind: str, node_id: str, *, index: "dict[str, list[dict[str, str]]]",
                         lang: str, issue_slugs: "set[str]", rel_root: str, tr,
                         ko_issue_slugs: "set[str]" = frozenset(),
                         ko_root: str = "") -> "dict[str, Any]":
    """백링크 패널 뷰모델 — 칸 구조는 노드 유형(doc·firm·term)이 달라도 같다.

    이번에는 kind="doc" 의 첫 칸(실린 브리프 호)만 채운다. 링크가 없는 칸은 내지 않고,
    칸이 모두 비면 패널도 내지 않는다. 링크는 **실제로 있는 호 페이지**로만 건다 — 그 언어
    트리의 호가 먼저다.

    [12-23] 국문으로만 낸 호(영문 서사가 없는 주)에 실린 문서는 영문 페이지에서 칸이 통째로
    사라져 언어판 구조가 갈라졌다(#2469: 경고서한 국문 정비로 지적 1→5건이 된 Wizcure 서한이
    새로 페이지를 얻었는데, 시험용 국문 전용 호 07-06 에 실려 있었다). 영문 트리에 그 호가
    없을 뿐 국문 호 페이지는 실재하므로, ``ko_issue_slugs``·``ko_root`` 가 주어지면 그 호를
    국문 페이지로 잇고 라벨에 국문임을 밝힌다(없는 페이지로는 여전히 걸지 않는다).
    """
    cells: list[dict[str, Any]] = []
    if kind == "doc":
        chips = []
        for e in index.get(node_id, []):
            frag = f"#{e['anchor']}" if e["anchor"] else ""
            if e["date"] in issue_slugs:
                chips.append({"href": f"{rel_root}briefs/{e['date']}/{frag}",
                              "label": tr("{date} 호", date=e["date"])})
            elif ko_root and e["date"] in ko_issue_slugs:
                chips.append({"href": f"{ko_root}briefs/{e['date']}/{frag}",
                              "label": tr("{date} 호 (국문)", date=e["date"])})
        if chips:
            cells.append({"key": "briefs", "label": tr("이 문서가 실린 브리프 호"),
                          "chips": chips, "empty": ""})
    # [빈 패널 숨김 2026-11-12] 채워진 칸이 하나도 없으면 cells 를 비워 패널 자체를 내지
    # 않는다(템플릿이 `backlinks.cells` 로 거른다) — 빈 제목만 보이던 화면(UI/UX 점검 11-11).
    return {"title": tr("연결된 글 (백링크)"), "cells": cells}


# ── [소스확장 2026-07-02] 상세보기 접힘 미리보기 태그(결정론 파생 — 사실 재작성 0) ──────
def detail_is_korean(detail: "dict[str, Any] | None") -> bool:
    """이 결정론 상세가 **한국어 기록인가** — 값으로 판정한다.

    ★[2026-09-05] 영문 브리프 실측: `/en/briefs/2026-08-31/` 의 한글 낱말 2,933개 중
      2,688개가 이 블록이었다(식약처 실사기록의 지적 요약·조치 경과·근거법령·구분 라벨).
      영어 껍데기 안의 한국어 산문이라, 문서 페이지에서 원문이 한국어인 문서를 내지
      않는 것과 **같은 규율**로 영어판에서는 싣지 않고 화면이 이유를 밝힌다.
    ★타입으로 가르지 않는다(`gmp_deficiencies` 는 한국어, `fda_483_observations` 는
      영어 — 지금은 맞아도 소스가 늘면 낡는다). 값에 한글이 있는지로 판정한다.
      영어로 쓰인 상세(FDA 483 관찰사항)는 그대로 남는다.
    """
    if not detail:
        return False
    return bool(_HANGUL_RE.search(json.dumps(detail, ensure_ascii=False)))


def _detail_without_ko_slots(node: Any, tr: Translator) -> Any:
    """상세에서 **국문 슬롯을 걷어내고 표시 라벨을 읽는 언어로** 옮긴 사본.

    ★[2026-09-07] 종전에는 `("statement_ko","deficiency_ko","detail_ko")` × `("violations",
      "observations","rows")` 라는 **손목록**이었다. 실제 성질은 "`_ko` 는 옆 칸(`X`)의 국문
      렌더"이고, 그 성질을 가진 슬롯이 손목록 밖에 더 있었다 — 전 호 실측:
      `whopir_report.outcome_ko`·`sections[].title_ko`·`text_ko`(467) ·
      `openfda_recall_detail.status_ko`·`initiation_ko`·`notification_ko`(176) ·
      EU/MHRA NCR 의 `nature_ko`·`action_ko`·`operations_ko`·`additional_ko`(56).
      그래서 영어 원문이 멀쩡히 있는데도 상세가 통째로 빠지고 있었다(09-07호 영문에서
      FDA 회수 9장·WHO 실사보고서 1장). 접미 하나로 판정한다 — 목록은 낡고 성질은 안 낡는다.
    ★`label` 은 우리가 만든 **표시 어휘**라 카탈로그를 탄다(`facts[].label` 과 같은 규율).
      값은 옆 칸(`value`)에 있고 이 칸은 이름이다. tr 에 항등 폴백이 없으므로 새 라벨이
      들어오면 영어 빌드가 그 자리에서 멈춘다 — 조용히 한국어로 나가는 것보다 낫다.
    """
    if isinstance(node, dict):
        return {k: (tr(v) if k == "label" and isinstance(v, str) and v.strip()
                    else _detail_without_ko_slots(v, tr))
                for k, v in node.items() if not k.endswith("_ko")}
    if isinstance(node, list):
        return [_detail_without_ko_slots(v, tr) for v in node]
    return node


def _detail_for_lang(detail: "dict[str, Any] | None", lang: str,
                     tr: Translator = _KO) -> "dict[str, Any] | None":
    """읽는 언어의 결정론 상세 — 한국어 기록은 통째로 빼고, 영어 기록의 국문 패널만 뗀다."""
    if lang == DEFAULT_LANG or not detail:
        return detail
    out = _detail_without_ko_slots(detail, tr)
    # ★국문 슬롯을 **뗀 뒤에** 판정한다. 먼저 판정하면 원문이 영어인 상세도 딸린 번역
    #   때문에 "한국어 기록"으로 잘못 걸려 통째로 사라진다(합성 입력으로 확인한 결함).
    return None if detail_is_korean(out) else out


def _count_conflict(card: dict[str, Any]) -> bool:
    """맨 위 지적 건수가 같은 카드의 다른 칸과 어긋나는가."""
    known = card.get("_count_conflict")
    return known if isinstance(known, bool) else bool(_cw.finding_total_problems(card))


def _deep_count(card: dict[str, Any], tr: Translator = _KO) -> str:
    """상세 분석 머리의 건수 — **원문** 지적 건수다. 모르면 "".

    2026-12-28: 설명 칸 수를 세어 '위반 N건' 이라 적었다(관찰 5건인 483 이 '위반 4건', 위반 3건인
    경고서한이 '위반 6건'). 한 칸이 지적 둘을 묶거나 한 지적을 두 칸으로 나누므로 칸 수는 건수가 아니다.
    상세가 전체의 일부만 다루면 'N건 중 M건'. 이 블록은 한국어 화면에만 있다(영어 카드엔 해설층 없음)."""
    total = _cw.source_total(card)
    kv = (card.get("deep_analysis") or {}).get("key_violations")
    if not total or not isinstance(kv, list) or not kv:
        return ""
    is_483 = (card.get("deterministic_detail") or {}).get("type") == "fda_483_observations"
    label = tr("Observation {n}건", n=total) if is_483 else tr("위반 {n}건", n=total)
    per_row = [_cw.finding_refs(v) for v in kv]
    covered = set().union(*per_row)
    if all(per_row) and len(covered) < total and lang_is_ko(tr):
        return f"{label} 중 {len(covered)}건"
    return label


def _deep_preview(da: dict[str, Any] | None, tr: Translator = _KO, count: str = "") -> str:
    """분석층(deep) 접힘 summary 에 붙는 내용 힌트 — 펼치기 전에 무엇이 들었는지 스캔용.
    유형별 ②섹션명으로 구분: admin=처분근거(disposition_basis)·483=실사의미
    (inspectional_significance)·WL=대응조치(기본). 결정론(값 재생성 0)."""
    if not isinstance(da, dict):
        return ""
    # [2026-11-16 브리프 품질 ①] 483 은 ②·④ 칸을 비울 수 있다 — 빈 칸은 화면에서 숨기므로 힌트에도
    # 넣지 않는다. 네 칸이 다 찬 카드(WL·admin·종전 483)는 종전 문자열 그대로다.
    if da.get("disposition_basis"):
        mid = tr("처분근거")
    elif "inspectional_significance" in da:
        mid = tr("실사의미") if str(da.get("inspectional_significance") or "").strip() else ""
    else:
        mid = tr("대응조치")
    risk = tr("행정리스크") if (str(da.get("administrative_risks") or "").strip()
                              or "inspectional_significance" not in da) else ""
    parts = ([count] if count else []) + [x for x in (mid, risk) if x]
    return " · ".join(parts)


def _detail_preview(dd: dict[str, Any] | None, tr: Translator = _KO) -> str:
    """결정론 상세(deterministic_detail) 접힘 summary 힌트. fda_483_observations 는 Observation
    건수. gmp_deficiencies 는 card.html 이 자체 '· N건' 힌트를 쓰므로 빈 문자열."""
    if not isinstance(dd, dict):
        return ""
    if dd.get("type") == "fda_483_observations":
        # count 가 비면(원문 번호 불연속 — 건수 단정 불가) 숫자를 지어내지 않는다.
        if not isinstance(dd.get("count"), int):
            return ""
        return tr("Observation {n}건", n=dd["count"])
    return ""


_INSPECTOR_NAMES_LIMIT = 6


def _sanitize_inspector_names(value: Any) -> list[str]:
    """[실사관 표기 2026-07-30] FDA 483 카드 `deterministic_detail.inspectors` 방어적 정제.

    `/findings/` 검색 화면(`web/assets/findings.js` sanitizeInspectorNames())과 동일 규칙을
    복제한다 — 별도 정적 자산·언어(JS vs Python)라 코드 공유는 불가능하지만 계약(리스트가
    아니면 무시·비문자열/공백 원소 제거·strip·6개 절단)은 반드시 같아야 한다. 카드 JSON 이
    상류(card_scaffold/수집기) 버전 표류나 수기 편집으로 무엇을 담고 있어도 이 함수는
    예외를 던지지 않는다 — 순수 방어 계층."""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if len(out) >= _INSPECTOR_NAMES_LIMIT:
            break
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


# ── [상세 본문 가독성 2026-07-27] 통짜 문단 → 목록 복원 ──────────────────────
# EU/UK GMP 비준수(NCR) 상세는 1,000~2,300자가 **줄바꿈 0개**로 한 덩어리다(실측:
# Technophage additional 2,282자·nature 1,902자). 그런데 원문에는 구조가 **이미 있다** —
# `•` 불릿, `A.`/`1.`/`a.` 열거, GMP 운영항목의 계층 코드(`1.1.1.4`). 지금은 그 마커가
# 글자로만 남아 한 줄로 이어져 읽을 수가 없다.
#
# 여기서 하는 일은 **표현층 분해뿐**이다 — 데이터(JSON)는 verbatim 그대로 두고, 렌더가
# 원문에 실재하는 마커에서만 끊는다. 마커가 없으면 끊지 않는다(구조를 지어내지 않는다).
# 영문 원문과 국문 번역에 같은 함수를 쓰므로 두 열의 항목 수가 어긋나지 않는다.
# `•` 는 명백한 불릿이지만 `·`(가운뎃점)는 아니다 — **한국어에서 `·` 는 낱말을 잇는 정상
# 문장부호**다("책임·권한·상호관계", "제품·서비스"). 종전 규칙(`\s*[•·]\s*`)은 공백 없는
# 가운뎃점까지 끊어서 국문 한 문장을 세 항목으로 찢었다(2026-07-27 라이브 실측). 그래서
# `·` 는 **앞뒤가 공백일 때만** 불릿으로 본다 — 실제 불릿은 " · " 형태로 떨어져 나온다.
_BULLET_SPLIT_RE = re.compile(r"\s*•\s*|\s+·\s+")
_BULLET_MARK_RE = re.compile(r"•|\s·\s")
# 문장 끝(또는 문두) 뒤에 오는 열거 마커. `A.` `B)` `1.` `2)` `a.` `i.` 를 잡되, 소수점
# 숫자(`0.22 µm`)·약어(`No.`)를 끊지 않도록 **마커 뒤 공백**을 필수로 둔다.
_ENUM_SPLIT_RE = re.compile(r"(?<=[.。:])\s+(?=(?:[A-Za-z]|[ivx]{1,4}|\d{1,2})[.)]\s)")
# GMP 운영항목 코드(`1` `1.1` `1.1.1.4`) — 코드 앞에서 끊는다.
_GMP_CODE_RE = re.compile(r"(?=(?:^|\s)(\d+(?:\.\d+)*)\s+\D)")


def split_detail_blocks(text: str) -> list[dict[str, Any]]:
    """상세 본문 → 표시 블록 목록(순수 함수). 원문에 있는 마커에서만 끊는다.

    반환: `[{"kind": "para"|"item", "text": str}, ...]`.
    마커가 하나도 없으면 `[{"kind": "para", "text": <원문>}]` 그대로(무변형).
    """
    s = " ".join((text or "").split())
    if not s:
        return []
    out: list[dict[str, Any]] = []
    # ① 불릿이 있으면 불릿 우선(불릿 앞 도입문은 문단으로 남긴다)
    if _BULLET_MARK_RE.search(s):
        parts = [p.strip() for p in _BULLET_SPLIT_RE.split(s)]
        head, items = parts[0], [p for p in parts[1:] if p]
        if head:
            out.append({"kind": "para", "text": head})
        out.extend({"kind": "item", "text": p} for p in items)
        return out
    # ② 열거 마커(A. 1. a. i.)로 끊는다 — 첫 조각은 도입문일 수 있다
    chunks = [c.strip() for c in _ENUM_SPLIT_RE.split(s) if c.strip()]
    if len(chunks) > 1:
        return [{"kind": ("item" if re.match(r"^(?:[A-Za-z]|[ivx]{1,4}|\d{1,2})[.)]\s", c)
                          else "para"), "text": c} for c in chunks]
    return [{"kind": "para", "text": s}]


def split_gmp_operations(text: str) -> list[dict[str, Any]]:
    """GMP 운영항목 문자열 → `[{"code","label","depth"}]`(순수 함수).

    `1 비준수 제조 작업 1.1 무균 제품 1.1.1 무균 조제 …` 처럼 계층 코드가 한 줄로 붙어
    나오는 필드를 코드 단위로 끊고 점(.) 개수로 들여쓰기 깊이를 준다. 코드가 하나도
    안 잡히면 빈 목록 — 호출부가 기존 문단 렌더로 폴백한다(무변형).
    """
    s = " ".join((text or "").split())
    if not s:
        return []
    pos = [m.start() for m in _GMP_CODE_RE.finditer(s)]
    if len(pos) < 2:
        return []
    rows: list[dict[str, Any]] = []
    for i, start in enumerate(pos):
        seg = s[start:(pos[i + 1] if i + 1 < len(pos) else len(s))].strip()
        m = re.match(r"^(\d+(?:\.\d+)*)\s+(.*)$", seg)
        if not m:
            continue
        code, label = m.group(1), m.group(2).strip()
        if label:
            rows.append({"code": code, "label": label, "depth": code.count(".")})
    return rows if len(rows) >= 2 else []


# ── 카드 뷰모델(표시 플래그만 산출 — 사실/URL 값은 절대 변형 금지) ─────────────
def card_has_english(card: dict[str, Any]) -> bool:
    """[다국어 5단계] 이 카드를 영어로 낼 수 있는가 — 서사 다섯이 **전부** 있는가.

    ★부분 충족은 실패로 친다. 다섯 중 넷만 영어면 화면에 한국어 한 문단이 섞이는데,
      그건 번역 누락처럼 보이고 실제로도 그렇다. 반쪽짜리 영어 카드는 만들지 않는다.
    """
    return isinstance(card.get("en"), dict) and not card_english_gaps(card)


def _narrative_filled(value: Any) -> bool:
    if isinstance(value, list):
        return bool([v for v in value if str(v).strip()])
    return bool(str(value or "").strip())


def card_english_gaps(card: dict[str, Any]) -> list[str]:
    """영어 갈래에서 비어 있으면 안 되는데 빈 서사 필드 목록(완결이면 []).

    [2026-11-10 브리프 재정비 — 결정 2·9] `implication`·`checks` 는 **쓸 원문 정보가 없으면
    한국어도 비운다**(사유 한 단어 회수·지적 없는 실사). 그런 칸은 영어도 비어 있는 것이 맞다 —
    한국어가 채워진 칸만 영어가 반드시 채운다(짝). 나머지 셋은 늘 필수.
    """
    en = card.get("en")
    en = en if isinstance(en, dict) else {}
    optional = CARD_NARRATIVE_OPTIONAL + (
        ("key_facts",) if card.get("card_type") in KEY_FACTS_OPTIONAL_CARD_TYPES else ())
    gaps: list[str] = []
    for field in CARD_NARRATIVE_FIELDS:
        if _narrative_filled(en.get(field)):
            continue
        if field in optional and not _narrative_filled(card.get(field)):
            continue
        gaps.append(field)
    return gaps


def brief_has_english(brief: dict[str, Any]) -> bool:
    """브리프 한 호를 영어로 낼 수 있는가 — `tldr` 과 **렌더되는 카드 전부**가 영어인가.

    한 장이라도 빠지면 그 호는 영어로 내지 않는다. 카드가 목차·앵커로 서로 엮여 있어
    일부만 빼면 목차가 없는 카드를 가리키게 되고, 남은 한국어 카드는 영어 독자에게
    "고장난 페이지"로 읽힌다(설계 문서 §4 "지어내지 않기"와 같은 결의 판단).
    """
    en_meta = (brief.get("brief") or {}).get("en") or {}
    if not [t for t in (en_meta.get("tldr") or []) if str(t).strip()]:
        return False
    cards = [c for c in (brief.get("cards") or []) if _is_renderable(c)]
    return bool(cards) and all(card_has_english(c) for c in cards)


def _card_with_english_narrative(card: dict[str, Any], lang: str) -> dict[str, Any]:
    """영어 트리면 `card["en"]` 의 서사 다섯을 덮어쓴 사본, 아니면 card 그대로.

    [용어 자동 링크 2026-09-08] `_card_view`·`_card_index_entry`·`_card_term_link_blob`
    이 같은 식을 세 번 따로 두지 않도록 뽑아냈다(의미 동일 — 골든이 증명한다).
    """
    if lang != DEFAULT_LANG and card_has_english(card):
        en = card["en"]
        return {**card, **_code_slots_for_lang(card, lang),
                **{f: en.get(f, [] if f in ("key_facts", "checks") else "")
                   for f in CARD_NARRATIVE_FIELDS}}
    return card


# [영문 코드 칸 2026-11-23] 코드가 국문으로 덧붙이는 정형 조각 — 영어 트리에서 뷰가 영어로 바꾼다.
# 실측(web/data/briefs 전량): 회수 병합 `… 외 N품목` 79·`외 N곳` 6·`외 N개사` 2·`외 N건` 1, MHRA `발행기관`
# `MHRA (영국)` 3. 이름 부분은 원문 그대로 두고 꼬리만 바꾼다(실명은 옮기지 않는다 — 불변식 #8).
_EN_MORE_SUFFIX_RE = re.compile(r" 외 (\d+)(품목|곳|개사|건)$")
_EN_MORE_NOUN = {"품목": "product", "곳": "site", "개사": "firm", "건": ""}
_EN_CODE_FRAGMENTS = (("(영국)", "(UK)"),)


def _code_slot_value_for_lang(value: str, lang: str) -> str:
    """코드 칸 값 1개 → 그 언어 표기(한국어 트리는 항등). 가린 실명·정형 꼬리·국가 괄호만 바꾼다."""
    if lang == DEFAULT_LANG or not isinstance(value, str) or not _HANGUL_RE.search(value):
        return value
    word = REDACTED_PERSON_BY_LANG.get(lang)
    if word:
        value = value.replace(REDACTED_PERSON, word)
    for ko, en in _EN_CODE_FRAGMENTS:
        value = value.replace(ko, en)
    m = _EN_MORE_SUFFIX_RE.search(value)
    if m:
        n, noun = int(m.group(1)), _EN_MORE_NOUN[m.group(2)]
        tail = f" and {n} more" + (f" {noun}{'' if n == 1 else 's'}" if noun else "")
        value = value[:m.start()] + tail
    return value


def _code_slots_for_lang(card: dict[str, Any], lang: str) -> dict[str, Any]:
    """코드 칸(`headline_target`·`facts[].value`)을 그 언어 표기로 바꾼 값들(바뀐 것이 없으면 {} — 원본 무변형).

    국·영 공용 칸이라 데이터는 국문 한 벌만 적는다. 언어별 표기는 여기(뷰)가 정한다 — 템플릿은 고르지 않는다."""
    if lang == DEFAULT_LANG:
        return {}
    out: dict[str, Any] = {}
    target = card.get("headline_target")
    new_target = _code_slot_value_for_lang(target, lang)
    if new_target != target:
        out["headline_target"] = new_target
    facts = card.get("facts") or []
    new_facts = [({**f, "value": _code_slot_value_for_lang(f["value"], lang)}
                  if isinstance(f, dict) and isinstance(f.get("value"), str) else f) for f in facts]
    if new_facts != facts:
        out["facts"] = new_facts
    return out


def en_code_slot_hangul(card: dict[str, Any]) -> list[str]:
    """영어 트리에서 **해외 기관 카드**의 코드 칸(`headline_target`·`facts[].value`)에 한글이 남은 자리 목록.

    식약처 카드는 업체·기관 실명이 원래 한국어라 그대로 두고 화면이 밝힌다(`count_ko_only_names`).
    해외 카드의 코드 칸에 한글이 있으면 실명이 아니라 사람이 넣은 국문 표기다 — 11-23호 '개인 사업자'.
    판정은 영어 트리가 실제로 그리는 값(`_card_with_english_narrative` 뒤, 사실값은 `_fact_value_for_lang`
    뒤)으로 한다. `check_en_slots.card_problem` 이 부른다(두 벌 금지)."""
    if card.get("agency") == "MFDS" or not _is_renderable(card):
        return []
    view = _card_with_english_narrative(card, "en")
    out: list[str] = []
    if _HANGUL_RE.search(str(view.get("headline_target") or "")):
        out.append("headline_target")
    for i, f in enumerate(view.get("facts") or []):
        if not isinstance(f, dict):
            continue
        value, _ = _fact_value_for_lang(str(f.get("label") or ""), str(f.get("value") or ""),
                                        "en", _sentinel_blank_tr)
        if _HANGUL_RE.search(value):
            out.append(f"facts[{i}]")
    return out


def _sentinel_blank_tr(text: str, **_kw: Any) -> str:
    """`en_code_slot_hangul` 전용 — 고정 어휘 토큰(`_FACT_SENTINEL_VALUES`)은 영어 트리가 반드시 번역하므로 빈 값으로 본다."""
    return "" if text in _FACT_SENTINEL_VALUES else text


def _fact_value_for_lang(label: str, value: str, lang: str,
                          tr: Translator) -> "tuple[str, bool]":
    """영어 트리의 사실값 1개 → (표시값, "한국어 원문 그대로" 카운트 대상인가).

    한국어 트리는 항상 `(value, False)` — 이 판정 자체가 영어 트리 전용이라 한국어
    골든은 이 함수를 타도 바이트 불변이다.
    (a) 고정 어휘 토큰(`_FACT_SENTINEL_VALUES`)은 tr() 을 태운다 — 실명이 아니라
        상태값이라 "미확인"→"Unknown"(라벨이 업체·제조소여도 마찬가지).
    (b) 고유명사 라벨(`_FACT_PROPER_NOUN_LABELS`)의 값은 그대로 두고 세지 않는다.
    (c) 그 외 한글이 남은 값은 그대로 두되 센다 — 카드가 화면에서 그 사실을 밝힌다
        (지어내지도 감추지도 않는다 — 자료실 "and N more"·용어사전 출처와 같은 판단).
    """
    if lang == DEFAULT_LANG:
        return value, False
    if value in _FACT_SENTINEL_VALUES:
        return tr(value), False
    if label in _FACT_PROPER_NOUN_LABELS:
        return value, False
    return value, bool(_HANGUL_RE.search(value))


# [카드 훅1 2026-11-03 · 편집팀 규칙 R2·R4·R5·R11] `hook_line` — 제목 아래 핵심 한 줄.
# 필드는 **가산**이고, 아래 검사에 하나라도 걸리면 박스를 숨긴다(고치지 않고 감춘다 —
# 억지 문장보다 빈 칸이 낫다는 R11). 영문판은 `en.hook_line` 이 있을 때만 싣는다
# (한국어 문장을 영어 화면에 노출하지 않는다).
HOOK_LINE_MAX_CHARS = {"ko": 40, "en": 90}
_HOOK_BANNED = {
    "ko": ("신호", "볼 만", "볼만", "필요가", "가능성", "시사", "우려", "!", "?", "！", "？"),
    "en": ("signal", "worth ", "may indicate", "suggests", "possib", "concern", "!", "?"),
}
_HOOK_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")


def _hook_haystack(card: dict[str, Any]) -> str:
    """헤드라인 숫자 대조 대상 — `deterministic_detail` 의 모든 문자열 + `facts` 값."""
    out: list[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
        elif isinstance(x, (int, float)) and not isinstance(x, bool):
            out.append(str(x))

    walk(card.get("deterministic_detail"))
    for f in card.get("facts") or []:
        walk(f.get("value"))
    return "\n".join(out)


def hook_line_banned(text: str, lang: str) -> list[str]:
    """`hook_line` 금칙어·느낌표·물음표 중 걸린 것(순수, STYLE §12 ①). 화면(`_valid_hook_line`)과
    편집팀 사전 점검(`precheck.py terms`)이 이 함수를 같이 부른다 — 리허설 1120c: 화면은 '우려' 를 조용히 숨기고
    교열은 반려했는데 기자 점검에는 없었다."""
    low = (text or "").lower()
    return [b for b in _HOOK_BANNED["ko" if lang == DEFAULT_LANG or lang == "ko" else "en"] if b in low]


def _valid_hook_line(card: dict[str, Any], lang: str) -> str:
    """검사를 통과한 헤드라인, 아니면 "" (박스 숨김).

    ① 문자열이고 비어 있지 않다 ② 글자 수 상한(한국어 40) ③ 금칙어·느낌표·물음표 없음
    ④ 숫자 토큰이 모두 같은 카드의 `deterministic_detail`·`facts` 에 그대로 있다(R2 —
    세거나 반올림한 숫자는 걸러진다). 영문판은 `en.hook_line` 만 본다.
    """
    is_ko = lang == DEFAULT_LANG
    raw = card.get("hook_line") if is_ko else (card.get("en") or {}).get("hook_line")
    if not isinstance(raw, str):
        return ""
    text = " ".join(raw.split())
    key = "ko" if is_ko else "en"
    if not text or len(text) > HOOK_LINE_MAX_CHARS[key]:
        return ""
    if hook_line_banned(text, key):
        return ""
    if not is_ko and _HANGUL_RE.search(text):
        return ""
    hay = _hook_haystack(card)
    for tok in _HOOK_NUM_RE.findall(text):
        if not re.search(r"(?<![\d.,])" + re.escape(tok) + r"(?![\d])", hay):
            return ""
    return text


_TIDY_483_LABELS = ("발행일", "제조소/업체", "시설 · 유형", "실사일")


_TIDY_DATE_RE = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")


def _norm_tidy_value(v: str) -> str:
    """사실표 값 ↔ 핵심 사실 값 비교용 정규화 — 날짜 mm/dd/yyyy→yyyy-mm-dd, 꼬리 "· 483"·", 483"·
    "(FEI n)" 제거, 공백 접기. 이 밖의 글자는 한 자도 건드리지 않는다(덧붙은 말이 있으면 다른 값)."""
    t = _TIDY_DATE_RE.sub(lambda m: f"{m.group(3)}-{m.group(1)}-{m.group(2)}", str(v))
    t = re.sub(r"\s*\(FEI \d+\)", "", t)
    t = re.sub(r"\s*[·,]\s*483\s*$", "", t)
    return " ".join(t.split())


def _tidy_483(card: dict[str, Any], facts: list[dict[str, Any]],
              tr: Translator) -> "tuple[str, list[str], list[dict[str, Any]]]":
    """[카드 정돈 2026-11-03 · PR1] FDA 483 단독 카드의 4칸 표 + "핵심 사실" 중복을 메타 한 줄로.

    반환 (메타 한 줄, 표시할 핵심 사실, 메타 조각 `{prefix, value, mono}` 목록 — 날짜·번호 값만 mono 로
    그리던 사실표의 약속을 메타 줄에서도 지키려고 조각 단위로 넘긴다). 483 단독 카드가 아니거나 사실표 모양이 예상과 다르면
    `("", 원본 key_facts)` — 템플릿이 기존 표·목록을 그대로 그린다(다른 유형 바이트 불변).
    메타 한 줄 = 발행일·실사일·시설유형·제조소(FEI) 값. 문서번호(해시)는 싣지 않는다.
    핵심 사실에서는 **표 값을 그대로 되풀이하는 항목**("실사일: 11/10/2023" 등)만 뺀다 —
    관찰 항목은 한 글자도 건드리지 않는다. 값 비교라 영어 트리도 같은 규칙으로 걸러진다.
    """
    raw_kf = card.get("key_facts") or []
    if card.get("type_tag") != "483" or (card.get("merged_count") or 1) > 1:
        return "", raw_kf, []
    raw = {f.get("label"): f.get("value", "") for f in (card.get("facts") or [])}
    if any(not raw.get(k) for k in _TIDY_483_LABELS):
        return "", raw_kf, []
    by_label = {f["label"]: f["value"] for f in facts}   # 표시 언어 값(영어 트리는 번역·고지 규칙 통과)
    firm = by_label.get(tr("제조소/업체"), "")
    fei = firm.split(" · ", 1)[1] if " · " in firm else ""
    fac = by_label.get(tr("시설 · 유형"), "")
    if fac.endswith(" · 483"):
        fac = fac[: -len(" · 483")]
    # 제목의 업체명이 사실표의 업체명과 글자 단위로 다르면(", Inc." 같은 꼬리가 잘린 제목) 표 쪽
    # 이름을 메타 줄에 남긴다 — 표를 없애면서 이름 표기 하나가 사라지지 않게.
    name = firm.split(" · ", 1)[0].strip()
    lead = [name] if name and name != (card.get("headline_target") or "").strip() else []
    segs = [{"prefix": "", "value": n, "mono": False} for n in lead]
    for lab in ("발행일", "실사일"):
        v = by_label.get(tr(lab), "")
        segs.append({"prefix": f"{tr(lab)} ", "value": v, "mono": bool(v) and v.isascii()})
    segs += [{"prefix": "", "value": fac, "mono": False}, {"prefix": "", "value": fei, "mono": False}]
    segs = [g for g in segs if g["value"] and str(g["value"]).strip()]
    meta = " · ".join(g["prefix"] + g["value"] for g in segs)
    shown_values = set()
    for v in by_label.values():
        for x in [v] + v.split(" · "):
            shown_values.add(_norm_tidy_value(x))
    shown_values.add(_norm_tidy_value(card.get("headline_target") or ""))
    kf = []
    for k in raw_kf:
        head, sep, val = str(k).partition(":")
        # 값이 표와 **같을 때만** 뺀다(표기 차이 — 날짜 순서·꼬리 "· 483"·"(FEI n)" — 는 같은 값으로 본다).
        # 값에 덧붙은 말("— 이번에 공개된 과거 실사기록", "(API Manufacture)")이 있으면 남긴다.
        if sep and val.strip() and _norm_tidy_value(val) in shown_values:
            continue
        kf.append(k)
    return meta, kf, segs


# [카드 정돈 2026-11-04 · PR3] 483 외 유형 — 같은 원칙(정보 삭제 없이 중복만 합침).
# 사실표 값은 메타 한 줄에 **그대로** 남는다. 빠지는 것은 ① 내부 ID 문서번호(해시·접두+ID)
# ② 제목(headline_target)과 같은 값(제목에 이미 있다) ③ 핵심 사실에서 표 값을 되풀이하는 항목뿐.
# 공식 식별자(FDA 회수번호 D-0876-2026·MHRA Insp GMP …·EU 부적합 번호·MFDS 지침 번호 등)는
# 사실이므로 "문서번호 …" 로 메타 줄에 남긴다.
_INTERNAL_DOCNO_RE = re.compile(
    r"^(?:fda483-\d+|[0-9a-f]{12}|recall-[0-9a-f]+|admin-\d+|gmpinspect-\S+"
    r"|who-whopir-[0-9a-f]+|data\d+-\d+)$")
# 값만으로 뜻이 서는 라벨(값 앞에 라벨을 붙이지 않는다).
_TIDY_PLAIN_LABELS = frozenset({"업체", "제조소", "제조소/업체", "업체/제조소", "Class", "시설 · 유형"})
_DATE_VALUE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _tidy_generic(card: dict[str, Any], facts: list[dict[str, Any]],
                  tr: Translator) -> "tuple[str, list[str], list[dict[str, Any]]]":
    raw_kf = card.get("key_facts") or []
    raw_facts = card.get("facts") or []
    if ((card.get("merged_count") or 1) > 1 or len(raw_facts) < 2
            or not {f.get("label") for f in raw_facts} & {"발행일", "실사일"}):
        return "", raw_kf, []
    # 뷰는 데이터에 없는 행을 끼워 넣을 수 있다(WHOPIR "결론" 행) — 원본 라벨은 번역 라벨로 되짚는다.
    raw_by_view = {tr(f.get("label", "")): f.get("label", "") for f in raw_facts if f.get("label")}
    target = (card.get("headline_target") or "").strip()
    parts: list[dict[str, Any]] = []
    for view in facts:
        label, value = raw_by_view.get(view["label"], ""), view["value"]
        if not str(value).strip():
            continue
        if label == "문서번호" and _INTERNAL_DOCNO_RE.match(str(value)):
            continue
        if str(value).strip() == target:
            continue
        sv = str(value)
        parts.append({"prefix": "" if label in _TIDY_PLAIN_LABELS else f"{view['label']} ",
                      "value": sv, "mono": label in MONO_LABELS and sv.isascii()})
    if not parts:
        return "", raw_kf, []
    shown = set()
    for f in facts:
        v = str(f["value"]).strip()
        shown.add(v)
        shown.update(x.strip() for x in v.split(" · "))
    shown.add(target)
    kf = []
    for k in raw_kf:
        head, sep, val = str(k).partition(":")
        v = val.strip()
        if sep and v and v in shown and not _DATE_VALUE_RE.match(v):
            continue
        kf.append(k)
    return " · ".join(g["prefix"] + g["value"] for g in parts), kf, parts


def _tidy_card(card: dict[str, Any], facts: list[dict[str, Any]],
               tr: Translator) -> "tuple[str, list[str], list[dict[str, Any]]]":
    """사실표 → 메타 한 줄 정돈의 단일 입구. 483 은 PR1 규칙, 그 밖의 유형은 `_tidy_generic`."""
    if card.get("type_tag") == "483":
        return _tidy_483(card, facts, tr)
    return _tidy_generic(card, facts, tr)


# ── [실사 결과 카드 2026-11-08] 앞면 블록 뷰 ────────────────────────────────────
# 데이터(`card["inspection"]`)는 `inspection_card.py` 가 조립 단계에서 결정론으로 만든다.
# 여기서는 표시 언어를 고르고 라벨을 번역할 뿐이다(템플릿은 언어를 고르지 않는다).
# ★블록이 없는 카드(이미 발행된 호 전부)는 None → card.html 이 종전 모양 그대로 그린다.
INSPECTION_FRONT_ITEMS = 5
_INSPECTION_SEV_LABEL = {"critical": N_("치명"), "major": N_("주요"), "other": N_("기타")}
_INSPECTION_SEV_LABEL_MFDS = {"critical": N_("치명"),  # 한국어 화면은 원문 낱말 "중대"(_inspection_view)
                              "major": N_("중요"), "other": N_("기타")}
_INSPECTION_ACTION_LABEL = {
    "prohibition_of_supply": N_("공급 금지"),
    "recall": N_("출하 배치 회수"),
    "ma_suspension": N_("판매허가 정지"),
    "ma_revocation": N_("판매허가 취소"),
    "cep_suspension": N_("CEP 정지·무효화"),
    "certificate_withdrawal": N_("GMP 인증서 철회"),
    "clinical_trial_suspension": N_("임상시험 중지"),
}


def _inspection_view(card: dict[str, Any], tr: Translator, lang: str) -> "dict[str, Any] | None":
    blk = card.get("inspection")
    if not isinstance(blk, dict):
        return None
    dd = card.get("deterministic_detail") or {}
    mfds = dd.get("type") == "gmp_deficiencies"
    sev_label = _INSPECTION_SEV_LABEL_MFDS if mfds else _INSPECTION_SEV_LABEL
    sev_text = {s: tr(label) for s, label in sev_label.items()}
    if lang == DEFAULT_LANG:
        # 식약처 원문도 EU·MHRA 카드 본문도 '중대'로 쓴다. 영문 카탈로그의 "중대"는
        # FDA 실사 결과(Official action)라 그 키를 쓰면 영문이 틀린다.
        sev_text["critical"] = "중대"
    chips: list[dict[str, Any]] = []
    conflict = _count_conflict(card)   # 다른 칸과 어긋난 건수는 화면에 쓰지 않는다
    for c in blk.get("counts") or []:
        sev, n = c.get("sev"), c.get("n")
        if not isinstance(n, int) or n <= 0 or (conflict and sev in ("observation", "violation")):
            continue
        if sev == "observation":
            chips.append({"text": tr("Observation {n}건", n=n), "cls": "obs"})
        elif sev == "violation":
            chips.append({"text": tr("위반 {n}건", n=n), "cls": "obs"})
        elif sev in sev_label:
            chips.append({"text": f"{sev_text[sev]} {n}", "cls": sev})
    items: list[dict[str, Any]] = []
    for it in blk.get("items") or []:
        # 한국어 트리 = 국문 한 줄(없으면 원문). 영어 트리 = 원문(영문)만 — 원문이 한국어뿐인
        # 식약처 항목은 영어 트리에 싣지 않는다(지어 옮기지 않는다 · 개수 칩은 남는다).
        if lang == DEFAULT_LANG:
            text, more = it.get("text") or it.get("orig") or "", it.get("more") if it.get("text") else it.get("orig_more")
        else:
            text, more = it.get("orig") or "", it.get("orig_more")
        if not text:
            continue
        sev = it.get("sev")
        items.append({
            "no": it.get("no", ""),
            "sev": sev_text.get(sev, ""),
            "sev_cls": sev if sev in sev_label else "",
            "text": text, "more": more or "",
            "area": (it.get("area") or "") if lang == DEFAULT_LANG else "",
            "clause": it.get("clause") or "",
            "note": (it.get("note") or "") if lang == DEFAULT_LANG else "",
        })
    actions = [tr(_INSPECTION_ACTION_LABEL[a]) for a in (blk.get("actions") or [])
               if a in _INSPECTION_ACTION_LABEL]
    country = ((blk.get("authority") or {}).get("country") or "").strip()
    stmts = blk.get("statements") or []
    if not (chips or items or actions):
        return None
    return {
        "chips": chips,
        "items_head": items[:INSPECTION_FRONT_ITEMS],
        "items_rest": items[INSPECTION_FRONT_ITEMS:],
        "actions": actions,
        "authority": tr("{country} 규제당국", country=country) if country else "",
        "statements": tr("판정서 {n}건", n=len(stmts)) if len(stmts) > 1 else "",
    }


# ── [카드 무게 2026-11-10 · 대표 결정 A·B·C] 깊이·표준·표 한 줄 ─────────────────────
# 값(`card["card_weight"]`)은 조립 단계(`card_weight.py`)가 코드로 정해 넣는다. 여기서는
# 그 값대로 그릴 재료만 만든다. ★값이 없는 카드(11-16호 앞의 모든 호)는 weight="" →
# 순서·꼬리표·라벨·표 묶음이 전부 종전 그대로(바이트 불변, 소급 없음).
CARD_WEIGHTS = ("deep", "standard", "row")
_WEIGHT_RANK = {"deep": 0, "standard": 1, "row": 2}
LIST_TAG_MAX_CHARS = 48
ROW_CELL_MAX_CHARS = 60
# 깊이 카드 앞면에 지적 목록 아래로 올리는 핵심 사실 줄(머리말은 v16 고정 머리말 — 두 언어).
_DEEP_FRONT_PREFIXES = ("당국 조치:", "회신과 FDA 판단:", "Agency action:",
                        "Response and FDA's assessment:")
# 목록 줄 꼬리표로 쓸 핵심 사실 머리말(앞의 것이 먼저) — 회수·실사 외 유형.
_TAG_KF_PREFIXES = ("처분:", "Sanction:", "시행일:", "Effective date:", "바뀌는 것:",
                    "What changes:", "결론:", "Outcome:", "사유:", "Reason:")
_RECALL_CARD_TYPES = ("회수·판매중지", "Recall", "Recall(UK)", "Recall(HC)")
# 식약처 회수 구분(`ENFRC_YN` 파생 — 값 집합이 닫혀 있다).
_MFDS_ENFORCEMENT_LABEL = {"회수명령 (강제)": N_("회수명령 (강제)"), "자진회수": N_("자진회수")}


def lang_is_ko(tr: Translator) -> bool:
    return getattr(tr, "lang", DEFAULT_LANG) == DEFAULT_LANG


# ── [브리프 카드 A안 2026-11-16] 카드 머리 한 줄 ────────────────────────────────────
# 대표 확정: 표지 상자·이모지 없이 제목 위 한 줄 "식약처 · GMP실사 · 합성의약품". 값은 데이터
# 그대로 두고(이모지는 group_label·modality 데이터에 박혀 있다) 화면에서만 떼어 낸다.
# '기타'는 정보가 없으므로 표시하지 않는다. 국내(식약처)는 왼쪽 세로선을 주황으로 가른다.
_LEAD_SYMBOLS_RE = re.compile(r"^[^\w(]+")
_AGENCY_DISPLAY = {"MFDS": N_("식약처")}


def _plain_label(raw: Any, tr: Translator) -> str:
    """표시용 묶음·제품군 이름 — 앞머리 이모지·기호를 떼고, '기타'면 빈 문자열."""
    if not raw:
        return ""
    if _LEAD_SYMBOLS_RE.sub("", str(raw)).strip() == "기타":
        return ""
    return _LEAD_SYMBOLS_RE.sub("", tr(str(raw))).strip()


def _kicker_parts(card: dict[str, Any], agency_label: str, tr: Translator) -> list[str]:
    """카드 머리 한 줄(기관 · 문서 종류 · 제품군). 겹치는 말은 한 번만 쓴다."""
    agency = card.get("agency") or ""
    ag = tr(_AGENCY_DISPLAY[agency]) if agency in _AGENCY_DISPLAY and agency_label == agency \
        else agency_label
    ct = card.get("card_type") or ""
    kind = tr("회수") if ct in _RECALL_CARD_TYPES else (tr(ct) if ct else "")
    for pre in {ag, agency}:                    # 'FDA 483 실사 관찰' → '483 실사 관찰'
        if pre and kind.startswith(pre + " "):
            kind = kind[len(pre) + 1:]
    if kind in (ag, agency):                    # WHO · WHO
        kind = ""
    parts = [p for p in (ag, kind, _plain_label(card.get("modality"), tr)) if p]
    return parts


def _clip(text: str, n: int) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _fact_of(card: dict[str, Any], *labels: str) -> str:
    for f in card.get("facts") or []:
        if (f.get("label") or "").strip() in labels:
            return str(f.get("value") or "").strip()
    return ""


def _kf_value(key_facts: list[Any], prefixes: "tuple[str, ...]") -> str:
    for p in prefixes:
        for k in key_facts or []:
            s = str(k).strip()
            if s.startswith(p):
                return s[len(p):].strip()
    return ""


def _recall_reason_for_lang(card: dict[str, Any], lang: str) -> str:
    """회수 사유 — 원문 사유어(첫 인용). 영어 트리에서 원문이 한국어면 영문 핵심 사실 `Reason:`."""
    qs = card.get("quotes") or []
    reason = " ".join(str((qs[0] or {}).get("original") or "").split()) if qs else ""
    if lang != DEFAULT_LANG and _HANGUL_RE.search(reason):
        reason = _kf_value(card.get("key_facts") or [], ("Reason:",))
    return reason


def _short_reason(card: dict[str, Any], lang: str, limit: int) -> str:
    """짧은 회수 사유 — 원문 사유어가 `limit` 자 이하면 그대로, 길면(MHRA 알림 문장 등) 핵심 사실
    `사유:`/`Reason:` 값, 그것도 길면 카드 제목 쟁점(`title_issue`). 원문을 자르지 않고 고른다."""
    reason = _recall_reason_for_lang(card, lang)
    if reason and len(reason) <= limit:
        return reason
    kf = _kf_value(card.get("key_facts") or [], ("사유:", "Reason:"))
    if kf and len(kf) <= limit:
        return kf
    return card.get("title_issue") or reason or kf


def _recall_grade(card: dict[str, Any], tr: Translator) -> str:
    """등급(FDA·HC·MHRA `Class`) 또는 식약처 구분(강제·영업자)."""
    klass = _fact_of(card, "Class")
    if klass:
        return klass
    dd = card.get("deterministic_detail") or {}
    enf = str(dd.get("enforcement") or "").strip() if dd.get("type") == "mfds_recall_detail" else ""
    if enf in _MFDS_ENFORCEMENT_LABEL:
        return tr(_MFDS_ENFORCEMENT_LABEL[enf])
    # 모르는 값은 한국어 트리에만 원문 그대로(영어 트리에 지어 옮기지 않는다).
    return enf if lang_is_ko(tr) else ""


def _finding_tag(card: dict[str, Any], tr: Translator,
                 insp: "dict[str, Any] | None") -> str:
    """실사 결과 카드의 지적 건수 꼬리표. 셀 수 없으면 ""."""
    if _cw.is_no_finding_inspection(card):
        return tr("지적 없음")
    n = None if _count_conflict(card) else _cw.finding_count(card)
    if card.get("type_tag") == "483" and n:
        return tr("Observation {n}건", n=n)
    if card.get("card_type") == "Warning Letter" and n:
        return tr("위반 {n}건", n=n)
    if card.get("card_type") == "GMP실사" and n:
        return tr("지적 {n}건", n=n)
    if insp and insp.get("chips"):
        return " · ".join(c["text"] for c in insp["chips"])
    return ""


def _list_tag(card: dict[str, Any], tr: Translator, lang: str,
              insp: "dict[str, Any] | None") -> str:
    """목록 줄 꼬리표 — 그 건의 사실 하나(등급·사유·지적 건수). `card` 는 표시 언어 서사 적용본."""
    if card.get("card_type") in _RECALL_CARD_TYPES:
        bits = [b for b in (_recall_grade(card, tr), _short_reason(card, lang, 36)) if b]
        return _clip(" · ".join(bits), LIST_TAG_MAX_CHARS)
    tag = _finding_tag(card, tr, insp)
    if tag:
        return _clip(tag, LIST_TAG_MAX_CHARS)
    return _clip(_kf_value(card.get("key_facts") or [], _TAG_KF_PREFIXES), LIST_TAG_MAX_CHARS)


def _row_view(card: dict[str, Any], tr: Translator, lang: str,
              sources: dict[str, Any]) -> dict[str, Any]:
    """표 한 줄 칸 — 업체 · 제품 · 사유 · 등급(구분) · 날짜 · 원문 링크. 전부 사실값에서 파생."""
    is_recall = card.get("card_type") in _RECALL_CARD_TYPES
    firm = _fact_of(card, "업체", "제조소", "제조소/업체", "업체/제조소") or card.get("agency", "")
    product = _fact_of(card, "제품")
    if not product:
        head = (card.get("headline_target") or "").strip()
        product = head if head and head != firm else ""
    reason = _short_reason(card, lang, ROW_CELL_MAX_CHARS) if is_recall else ""
    if not reason:
        reason = card.get("title_issue") or ""
    if is_recall:
        grade = _recall_grade(card, tr)
    elif card.get("card_type") == "GMP실사":
        grade = tr("지적 없음") if _finding_tag(card, tr, None) == tr("지적 없음") else ""
    else:
        grade = tr(card["card_type"]) if card.get("card_type") else ""
    link = sources["official"] if sources["official"]["url"] else sources["info"]
    return {
        "firm": _clip(firm, ROW_CELL_MAX_CHARS),
        "product": _clip(product, ROW_CELL_MAX_CHARS),
        "reason": _clip(reason, ROW_CELL_MAX_CHARS),
        "grade": grade,
        "date": _fact_of(card, "발행일"),
        "url": link["url"] if link.get("state") != "broken" else "",
    }


def _card_view(card: dict[str, Any], tr: Translator = _KO,
               lang: str = DEFAULT_LANG,
               doc_url_index: "dict[str, tuple[str, int]] | None" = None,
               en_paths: "set[str] | None" = None,
               anatomy_slugs: "set[str] | None" = None) -> dict[str, Any]:
    # [다국어 5단계] 서사 다섯은 언어에 따라 **다른 출력**을 쓴다(번역이 아니라 같은
    # 요약의 다른 언어판 — 설계 문서 §4). 영어 슬롯이 없으면 한국어 그대로다.
    hook_line = _valid_hook_line(card, lang)
    conflict = _count_conflict(card)          # 영문 글을 덮기 전 카드로 판정한다(두 언어 같은 결과)
    card = _card_with_english_narrative(card, lang)
    card = {**card, "_count_conflict": conflict}
    quotes_in = card.get("quotes") or []
    multi = len(quotes_in) > 1
    any_trans = any(q.get("translation") for q in quotes_in)  # null·"" 둘 다 falsy
    quotes: list[dict[str, Any]] = []
    for i, q in enumerate(quotes_in):
        trans = q.get("translation")
        quotes.append({
            "original": q.get("original", ""),
            "translation": trans,
            # ★[2026-09-06] 영어판은 번역 줄을 싣지 않는다. `translation` 은 **원문을
            #   한국어로 옮긴 것**이라, 영어 화면에서는 바로 위 원문과 같은 내용을 읽을 수
            #   없는 언어로 한 번 더 보여주는 셈이다(브리프의 국문 해석 패널과 같은 판단).
            #   원문(`original`)은 그대로 둔다 — 그것이 규제기관이 쓴 문장 자체이고,
            #   식약처 처분문처럼 원문이 한국어인 경우도 **원문이라서** 한국어인 것이다.
            "show_translation": bool(trans) and lang == DEFAULT_LANG,
            "mark": (MARKS[i] if (multi and i < len(MARKS)) else ""),
        })

    src = card.get("sources") or {}
    lc = src.get("link_check") or {}
    is_pdf = bool(src.get("official_is_pdf"))
    # [정보출처 링크 품질 게이트 2026-09-10] 09-07호 등 게이트 이전 발행분은 브리프 JSON
    # 에 serviceKey= API 원주소가 그대로 박혀 있다 — 매 빌드가 이 JSON 을 다시 렌더하므로
    # (재수집 없음) 여기서 걸러야 이미 발행된 카드도 다음 빌드부터 죽은 링크를 멈춘다.
    info_url = src.get("info_url", "")
    if _evidence_url_quality_error(info_url):
        info_url = ""
    sources = {
        "info": {
            "url": _safe_url(info_url),
            "state": lc.get("info", "pending"),
            "icon": "ti-database",
            "text": "data source",
        },
        "official": {
            "url": _safe_url(src.get("official_url", "")),
            "state": lc.get("official", "pending"),
            "icon": ("ti-file-type-pdf" if is_pdf else "ti-file-text"),
            "text": (tr("PDF 원문") if is_pdf else tr("공식 페이지")),
        },
    }

    # [브리프→문서 페이지 내부링크 2026-09-23 · S-06] 카드의 공식원본이 문서 정본의
    # evidence_url 과 정확히 일치하면 그 문서의 정적 페이지(모든 지적을 실은 통짜 목록)로
    # 가는 링크를 단다 — 카드는 그 문서에서 뽑은 지적 중 한둘뿐이라, 독자가 나머지를 보려면
    # 검색으로 다시 찾아야 했다(있는 페이지로 못 가는 링크 부재는 자료실 카탈로그의
    # "and N more"와 같은 결의 결손). 정규화는 문서 인덱스와 동일 계약(strip·trailing
    # slash 제거·소문자화) — 한쪽만 바꾸면 일치가 깨진다.
    doc_href, doc_findings = "", 0
    if doc_url_index:
        official_norm = (sources["official"]["url"] or "").strip().rstrip("/").lower()
        hit = official_norm and doc_url_index.get(official_norm)
        if hit:
            _slug, _n = hit
            _href = f"findings/doc/{_slug}/"
            # 영어 트리는 **그 문서의 영문 페이지가 실제로 나올 때만** 잇는다(en_paths 가
            # 최종 판정 — doc_is_english() 모집단과 같은 값). 없는 페이지로 보내는 링크는
            # 무링크보다 나쁘다는 저장소 규율 그대로.
            if lang == DEFAULT_LANG or (en_paths is not None and _href in en_paths):
                doc_href, doc_findings = _href, _n

    # [실사관 표기 2026-07-30] `/findings/` 화면과 동일 형식("실사관: A · B")을 브리프
    # 카드에도 낸다. card_scaffold 는 raw.fda483_inspectors 를 그대로 옮기므로(무변형
    # producer 원칙), 카드 JSON 값이 무엇이든 여기서 방어적으로 정제한다 — 카드 dict 자체는
    # 복사본만 바꾸고 원본(card 인자)은 건드리지 않는다(다른 카드 뷰 파생과 동일 원칙).
    # 정제 결과가 빈 리스트면 키를 아예 지운다 → card.html 이 `{% if dd.inspectors %}` 로
    # 요소를 만들지 않는다(빈 라벨 금지) — 이 필드가 없던 기존 카드는 애초에 변형이 없다.
    detail = card.get("deterministic_detail") or None
    # [#308 2026-10-26] 이미 발행된 브리프 JSON 에 HC 권고 조치의 `&nbsp;` 가 글자로 남아 있다
    # (215곳 — 템플릿이 다시 이스케이프해 화면에 "&nbsp;" 가 보였다). 새 카드는
    # card_scaffold.unescape_entities 가 막고, 과거 호는 여기서 같은 규칙으로 고친다.
    if isinstance(detail, dict) and detail.get("type") == "hc_recall_detail":
        detail = {k: (_html.unescape(v).replace("\xa0", " ") if isinstance(v, str) else v)
                  for k, v in detail.items()}
    if isinstance(detail, dict) and detail.get("type") == "fda_483_observations":
        detail = dict(detail)
        inspectors = _sanitize_inspector_names(detail.get("inspectors"))
        if inspectors:
            detail["inspectors"] = inspectors
        else:
            detail.pop("inspectors", None)

    # [영문 사실표 2026-09-23] 값 자체는 `_fact_value_for_lang` 이 언어별로 정한다
    # (한국어 트리는 항등이라 아래 루프를 타도 값·개수 모두 종전과 바이트 동일).
    # 카운트는 "이 표의 {n}개 값은 한국어 원문 그대로입니다" 고지(card.html)가 쓴다.
    facts: list[dict[str, Any]] = []
    facts_ko_count = 0
    for f in (card.get("facts") or []):
        raw_label = f.get("label", "")
        value, counted = _fact_value_for_lang(raw_label, f.get("value", ""), lang, tr)
        if counted:
            facts_ko_count += 1
        facts.append({
            # ★`mono` 판정은 **원본 라벨**로 한다 — 번역된 라벨로 보면 한글 상수 집합과
            #   영영 안 맞아 날짜 칸의 모노 서체가 조용히 사라진다.
            "label": tr(raw_label) if raw_label else "",
            "value": value,
            "mono": raw_label in MONO_LABELS,
        })

    # [WHOPIR 결론 한 줄 2026-11-03] 접힘 밖 사실표에 "결론" 행을 결정론으로 낸다(생성 0).
    # 정형 어구를 못 읽으면 행을 만들지 않는다. 실사일 행 바로 아래에 둔다.
    if isinstance(detail, dict) and detail.get("type") == "whopir_report":
        _parts = _whopir_outcome_parts(detail)
        if _parts:
            _bits = [tr("수용 가능") if _parts["verdict"] == "acceptable" else tr("수용 불가")]
            if _parts["years"]:
                _bits.append(tr("{n}년 유효", n=_parts["years"]))
            if _parts["desk"]:
                _bits.append(tr("서면 평가"))
            facts.insert(min(1, len(facts)),
                         {"label": tr("결론"), "value": " · ".join(_bits), "mono": False})

    tidy_meta, key_facts, tidy_parts = _tidy_card(card, facts, tr)

    # [실사 결과 카드 2026-11-08] 앞면 블록이 있고 지적 목록이 실리면, 목록이 대신하는 서술층
    # (요약 문단·원문 앞 250자 인용·핵심 사실·시사점)을 앞면에서 뺀다. 데이터는 그대로 둔다
    # (링크드인 카드뉴스가 같은 칸을 쓴다). 목록이 없으면(원문 구조·번역 없음) 종전 층을 둔다.
    insp = _inspection_view(card, tr, lang)
    insp_list = bool(insp and (insp["items_head"] or insp["items_rest"]))

    # [카드 무게 2026-11-10] 값이 있는 카드만 새 짜임. 없으면 아래 값이 전부 비어 종전 그대로.
    weight = card.get("card_weight") if card.get("card_weight") in CARD_WEIGHTS else ""
    implication = "" if insp_list else card.get("implication", "")
    checks = card.get("checks") or []
    imp_label, imp_sub = tr("시사점"), tr("편집 해석")
    front_facts: list[str] = []
    if weight:
        # 시사점 칸은 v16(11-10)부터 원문에 있는 추가 정보만 싣는다 — 이름을 맞춘다.
        imp_label, imp_sub = tr("더 알아둘 사실"), tr("원문 기준")
        if weight == "deep" and insp_list:
            # 결정 C: 지적 목록 아래에 `당국 조치:`(경고서한은 `회신과 FDA 판단:` 도) 줄을 앞면에.
            front_facts = [str(k) for k in key_facts
                           if str(k).strip().startswith(_DEEP_FRONT_PREFIXES)]
            if card.get("card_type") == "Warning Letter":
                implication = card.get("implication", "")
                if implication:   # 회신·판단은 아래 칸이 원문대로 싣는다 — 같은 말을 두 번 두지 않는다
                    front_facts = [k for k in front_facts
                                   if not k.strip().startswith(_DEEP_FRONT_PREFIXES[1::2])]
        if card.get("card_type") == "Warning Letter":
            imp_label, imp_sub = tr("회신과 FDA 판단"), tr("원문 기준")
        if weight == "row":
            # 결정 B: 표 한 줄에는 해석 칸이 없다(펼쳐도 시사점·점검 없음).
            implication, checks = "", []

    return {
        "weight": weight,
        "list_tag": _list_tag(card, tr, lang, insp) if weight else "",
        "row": _row_view(card, tr, lang, sources) if weight == "row" else None,
        "row_open": False,                  # 표 묶음 시작·끝 — 섹션 조립 시 결정
        "row_close": False,
        "row_head": None,
        "front_facts": front_facts,
        "imp_label": imp_label,
        "imp_sub": imp_sub,
        "render_order": card.get("render_order"),
        "anchor": _card_anchor(card),
        # ★`group` 은 **데이터 값**이다(섹션 묶기·정렬 키) — 번역하면 묶임이 깨진다.
        #   화면에 보이는 것은 `group_label` 이므로 그쪽만 언어를 탄다.
        "group": card.get("group"),
        "group_label": tr(card["group_label"]) if card.get("group_label") else
                       card.get("group_label"),
        "group_label_raw": card.get("group_label"),   # '기타' 판정용 원래 값
        "group_head": None,                            # 섹션 조립 시 결정
        # Open Government Licence – Canada 로 공개된 자료(회수 목록·실사 DB) 카드인가 — brief.html 이 출처 문장을 단다.
        "ogl_canada": any(h in (sources["official"]["url"] or "")
                          for h in ("recalls-rappels.canada.ca", "drug-inspections.canada.ca")),
        # MHRA 비준수 성명서 요약 카드인가 — brief.html 이 이용 조건 문장을 단다(source_text_policy).
        "mhra_ncr": source_text_policy.is_withheld_card(card),
        "is_evA": card.get("evidence_level") == "A",
        "card_type": tr(card["card_type"]) if card.get("card_type") else "",
        "agency": card.get("agency", ""),
        # 화면 표기 기관 — EU 비준수는 실제 판정한 회원국 당국(예: "Malta 규제당국").
        "agency_label": (insp["authority"] if insp and insp["authority"] else card.get("agency", "")),
        "kicker": _kicker_parts(card, (insp["authority"] if insp and insp["authority"]
                                       else card.get("agency", "")), tr),
        "is_domestic": card.get("agency") == "MFDS",
        "inspection": insp,
        "headline_target": card.get("headline_target", ""),
        "title_issue": card.get("title_issue", ""),
        "toc_distinguisher": "",            # P1-1: 동명 카드 목차 구분자(annotate 단계서 채움)
        "evidence_level": card.get("evidence_level", ""),
        "signal_label": card.get("signal_label", ""),
        "signal_tier": card.get("signal_tier", ""),
        "sig_color": SIG_COLOR.get(card.get("signal_label"), "var(--lo)"),
        "modality": tr(card["modality"]) if card.get("modality") else card.get("modality"),
        "type_tag": tr(card["type_tag"]) if card.get("type_tag") else card.get("type_tag"),
        "summary": "" if insp_list else card.get("summary", ""),
        # [카드 훅1 2026-11-03] 검증을 통과한 한 줄 헤드라인 — 없거나 검사에 걸리면 빈 문자열
        # (card.html 이 박스를 아예 그리지 않아 오늘과 같은 모양).
        "hook_line": hook_line,
        "facts": facts,
        # 영어 트리에서 한국어 원문 그대로 남은 사실값 개수(고유명사 라벨 제외) —
        # card.html 이 0이면 고지를 생략하고, 그 외엔 "이 표의 {n}개 값은 한국어
        # 원문 그대로입니다"를 낸다. 한국어 트리는 항상 0(바이트 불변).
        "facts_ko_count": facts_ko_count,
        # [브리프→업체 프로파일 브릿지] 파생 키(사실 재작성 0 — facts 값에서 결정론
        # 파생만). 빈 문자열이면 card.html 이 data-firm-key 속성을 생략한다.
        "firm_key": _firm_key_for_card(card),
        "merged": (card.get("merged_count") or 1) > 1,
        "merged_count": card.get("merged_count", 1),
        "merged_items": card.get("merged_items") or [],
        # 병합 목록 단위 명사(기본 '품목' — 회수 골든 불변). 483 실사기록 다건 공개 디제스트는 '건'.
        # ★단위 명사도 **표시 문구**다 — 데이터로 실려온 값(`건`)을 tr() 없이 통과시키면
        #   영어 카드에 "All 6 건" 이 그대로 나간다(483 디제스트에서 이미 그랬다).
        #   한국어는 tr() 이 항등이라 회수 골든은 바이트 불변.
        # ★데이터로 온 단위 명사도 tr() 을 태운다 — 안 태우면 영어 카드에 "All 6 건" 이
        #   그대로 나간다(483 디제스트에서 이미 그랬다). 한국어는 tr() 항등이라 골든 불변.
        #   기본값은 `tr("품목")` **리터럴 호출로 남겨 둔다** — `tr(x or "품목")` 로 접으면
        #   i18n 스캐너가 리터럴을 못 보고 `품목` 이 사전 고아로 잡힌다(실측 1회 실패).
        "merged_noun": (tr(card["merged_noun"]) if card.get("merged_noun")
                        else tr("품목")),
        "quotes": [] if insp_list else quotes,
        "quote_label": (None if insp_list else
                        ((tr("원문 및 번역") if any_trans else tr("원문")) if quotes_in else None)),
        "key_facts": [] if insp_list else key_facts,
        # [카드 정돈 2026-11-03·11-04] 정돈 대상 카드만 값이 있다 — 4칸 표 대신 메타 한 줄(템플릿이 분기).
        "tidy_meta": tidy_meta,
        "tidy_parts": tidy_parts,
        # ★근거 라벨도 데이터로 오는 표시 문구다(불변식 #13) — 여기서 한 번 번역해
        #   넘기지 않으면 영어 카드의 "핵심 사실" 줄에 한국어가 그대로 실린다.
        # [D2 2026-09-11] tr() 에 넘기기 전에 내부 계약 토큰을 방문자 문구로 먼저
        #   바꾼다(EVIDENCE_BASIS_LABELS) — card_scaffold 의 "Intake raw" 토큰 자체는
        #   손대지 않는다.
        "evidence_basis": (tr(_basis) if (_basis := EVIDENCE_BASIS_LABELS.get(
            card.get("evidence_basis") or "", card.get("evidence_basis") or "")) else ""),
        "implication": implication,
        "checks": checks,
        # [WL 심층분석 fan-out 2026-07-01] 7번째·선택 슬롯 그대로 통과(사실/URL 무변형 원칙과
        # 동형 — 표시 플래그 미가공, 값 자체는 raw). 대다수 카드는 키 부재/None → card.html
        # `{% if card.deep_analysis %}` 가 False 라 기존 golden 출력 바이트 불변(additive).
        # 심층분석(LLM 서술)도 같은 규율 — 한국어로 쓰였으면 영어판에 싣지 않는다.
        # `deterministic_detail` 과 판정·고지를 공유한다(두 벌 두지 않는다).
        "deep_analysis": (
            None if lang != DEFAULT_LANG and detail_is_korean(card.get("deep_analysis"))
            else (card.get("deep_analysis") or None)),
        # [상세보기 결정론 승격 2026-07-02] 결정론 상세 슬롯 그대로 통과(deep_analysis 와 동형).
        # 키 부재/None → card.html `{% if card.deterministic_detail %}` False → golden 불변.
        # 영어판은 **한국어로 쓰인 상세를 싣지 않는다**(위 detail_is_korean 참조).
        # 한국어 트리는 판정 자체가 없어 바이트 불변이다.
        # 영어판은 **한국어로 쓰인 상세를 싣지 않고**, 영어 상세에 딸린 국문 번역 패널도
        # 걷어낸다(원문이 바로 옆에 있어 중복이다). 후자는 `*_ko` 슬롯을 뷰에서 지워
        # 템플릿의 기존 분기가 저절로 원문 쪽을 타게 한다 — 템플릿 조건을 건드리면
        # 한국어 분기까지 흔들린다(실제로 그렇게 해서 한국어 9장이 바뀌었다).
        "deterministic_detail": _detail_for_lang(detail, lang, tr),
        # 고지는 **실제로 뺐을 때만** 뜬다 — 뺀 것이 없는데 "싣지 않습니다"라고 하면
        # 거짓이다. 판정은 `_detail_for_lang` 과 같은 함수를 통해 일치시킨다.
        # ★[2026-09-07] 조건을 **규제기관 기록으로 좁혔다.** 종전에는 우리가 쓴 해설
        #   (`deep_analysis`)이 한국어라 빠질 때도 같은 고지가 떴는데, 그 문장은 "한국
        #   규제기관이 한국어로 공개한 기록"이라고 말한다 — FDA·WHO 카드에서 거짓이다.
        #   실측(09-07호): 33장 중 31장에 떴고 그중 16장이 FDA 15·WHO 1 이었다.
        # ★해설이 빠지는 쪽은 아예 말하지 않는다. 그 층은 우리가 붙인 것이라 독자가
        #   잃는 원자료가 아니고(영어 카드엔 해설 블록이 없을 뿐이다), 고지하면 독자에게
        #   쓸모 있는 사실이 아니라 **제작 사정**을 알리는 문장이 된다. 원자료를 뺄 때만
        #   말한다는 규율은 그대로다(자료실 "and N more" 와 같은 결).
        "detail_omitted_ko": (lang != DEFAULT_LANG and detail is not None
                              and _detail_for_lang(detail, lang, tr) is None),
        # [소스확장 2026-07-02 · UI 보강] 접힘 미리보기 태그(결정론 파생 — 사실 재작성 0).
        "deep_preview": _deep_preview(card.get("deep_analysis"), tr, _deep_count(card, tr)),
        "count_conflict": conflict,
        "detail_preview": _detail_preview(card.get("deterministic_detail"), tr),
        "sources": sources,
        # [S-06] 빈 문자열/0 이 기본값 — card.html 은 `{% if card.doc_href %}` 로만 연다
        # (firm_key 와 같은 관례: 매치 없으면 키가 있어도 항상 falsy).
        "doc_href": doc_href,
        "doc_findings": doc_findings,
        # [WL 해부 2026-10-31] 그 문서 페이지가 경고서한을 회신·판단으로 나눠 그리면 링크
        # 문구가 그 사실을 말한다(한국어 트리 전용 — 영어판 문서 페이지는 나누지 않는다).
        "doc_anatomy": bool(doc_href and lang == DEFAULT_LANG and anatomy_slugs
                            and doc_href[len("findings/doc/"):-1] in anatomy_slugs),
    }


# ── [업계 브리핑 노트 2026-07-13] resource note 뷰모델(표시 플래그만 산출) ────────
def _resource_view(r: dict[str, Any], lang: str = DEFAULT_LANG) -> dict[str, Any]:
    """assemble_publish_brief.extract_resource_notes() 산출 dict → 렌더 뷰모델.

    사실/URL 무변형 원칙(card 뷰모델과 동형) — 유일한 파생은 official_url 스킴
    화이트리스트 게이트(_safe_url, card.html 의 sources.official 과 동일 계약).
    info_url(RSS 피드)은 렌더에 쓰지 않는다(§1 근거).
    """
    src = r.get("sources") or {}
    # ★[2026-09-06] 영어판은 **그 글의 실제 영문 제목**(`original_title`)을 표제로 쓴다.
    #   한국어 제목은 우리가 붙인 것이고 영문 원제는 매체가 붙인 것이라, 영어 독자에게는
    #   원제가 곧 그 글을 찾는 이름이다(실측: 44건 전부 영문 원제를 갖고 있다).
    #   요약은 우리가 한국어로 쓴 것이라 값에 한글이 있으면 싣지 않는다(37/44) —
    #   지어내지 않고, 없는 것을 있는 척하지도 않는다. 공식 링크는 그대로 남는다.
    title, original = r.get("title", ""), r.get("original_title", "")
    summary = r.get("summary", "")
    if lang != DEFAULT_LANG:
        if original:
            title, original = original, ""
        if _HANGUL_RE.search(summary or ""):
            summary = ""
    return {
        "id": r.get("id", ""),
        "title": title,
        "original_title": original,
        "summary": summary,
        "agency": r.get("agency", ""),
        "type_tag": r.get("type_tag", ""),
        "official_url": _safe_url(src.get("official_url", "")),
    }


def _annotate_toc_distinguishers(card_views: list[dict[str, Any]]) -> None:
    """동일 headline_target 이 2장 이상이면 목차 라벨이 중복으로 보이므로(P1-1),
    그 카드들에 한해 구분자를 단다 — title_issue 우선, 없으면 anchor(=문서번호).

    목차 표시 전용(브리프 단위로 산출). 카드 본문·딥링크 앵커(anchor)는 불변 —
    값을 새로 만들지 않고 기존 카드값(title_issue/anchor)만 라벨에 덧붙인다(무변형).
    """
    counts: dict[str, int] = {}
    for cv in card_views:
        t = cv.get("headline_target", "")
        counts[t] = counts.get(t, 0) + 1
    for cv in card_views:
        if counts.get(cv.get("headline_target", ""), 0) > 1:
            cv["toc_distinguisher"] = cv.get("title_issue") or cv.get("anchor", "")


# ── [업체 그룹 묶음 2026-11-23 · 대표 결정] ───────────────────────────────────────
# 같은 그룹(등록 원천 web/data/firm_groups.json) 또는 같은 FEI 카드가 한 묶음(섹션·소제목)
# 안에 2장 이상이면 나란히 붙이고 머리말 한 줄을 단다. 이름이 비슷한 것만으로는 묶지 않는다
# (판정은 firm_groups.cluster_key — FEI 가 근거). 카드 데이터·문안은 건드리지 않고 뷰에만 싣는다.
# 실사일이 게시일보다 2년(OLD_INSPECTION_DAYS — 근거는 firm_groups 주석) 넘게 앞선 카드는
# '옛 실사' 표시와 실사일을 카드 머리에 올린다. 같은 게시일의 옛 실사가 2장 이상이면 '일괄 공개'.
def _annotate_firm_groups(card_views: list[dict[str, Any]], cards_raw: list[dict[str, Any]],
                          tr: Translator = _KO) -> None:
    """뷰에 `fgroup_key`(묶음 열쇠·2장 이상일 때만)·`fgroup_name`·`fgroup_sites`·`fgroup_kind`·
    `old_insp` 를 단다. `cards_raw` 는 `card_views` 와 같은 순서의 원본 카드."""
    reg = _fg.default_registry()
    idx = _fg.fei_index(reg)
    en = not lang_is_ko(tr)
    keys = [_fg.cluster_key(raw, idx) for raw in cards_raw]
    runs: dict[tuple[Any, ...], int] = {}
    for cv, k in zip(card_views, keys):
        if k:
            rk = (cv.get("group"), cv.get("group_label"), k)
            runs[rk] = runs.get(rk, 0) + 1
    old_by_pub: dict[str, int] = {}
    for raw in cards_raw:
        if _fg.is_old_inspection(raw):
            pub = _fg.inspection_dates(raw)[1].isoformat()  # type: ignore[index]
            old_by_pub[pub] = old_by_pub.get(pub, 0) + 1
    for cv, raw, k in zip(card_views, cards_raw, keys):
        if k and runs.get((cv.get("group"), cv.get("group_label"), k), 0) >= 2:
            cv["fgroup_key"] = k
            fei = _fg.card_fei(raw)
            g = idx.get(fei)
            cv["fgroup_fei"] = fei
            cv["fgroup_kind"] = _fg.doc_kind(raw)
            cv["fgroup_name"] = ((g["name_en"] if en else g["name_ko"]) if g
                                 else _fg.card_firm_name(raw))
            cv["fgroup_registered"] = bool(g)
        if _fg.is_old_inspection(raw):
            insp, pub = _fg.inspection_dates(raw)  # type: ignore[misc]
            years = (pub - insp).days // 365
            batch = old_by_pub.get(pub.isoformat(), 0) >= 2
            cv["old_insp"] = {
                "label": tr("옛 실사 일괄 공개") if batch else tr("옛 실사 공개"),
                "date": insp.isoformat(),
                "date_label": tr("실사일 {date}", date=insp.isoformat()),
                "lag": tr("게시 {n}년 전 실사", n=years),
            }


def _fgroup_head(members: list[dict[str, Any]], tr: Translator) -> str:
    """묶음 머리말 — '○○ 그룹 — 시설 N곳 · 483 M건' (같은 FEI 묶음은 '업체명 — 483 M건')."""
    first = members[0]
    kinds: dict[str, int] = {}
    for cv in members:
        kinds[cv.get("fgroup_kind") or ""] = kinds.get(cv.get("fgroup_kind") or "", 0) + 1
    parts: list[str] = []
    if first.get("fgroup_registered"):
        name = tr("{name} 그룹", name=first.get("fgroup_name") or "")
        parts.append(tr("시설 {n}곳", n=len({cv.get("fgroup_fei") for cv in members})))
    else:
        name = first.get("fgroup_name") or ""
    for kind, n in kinds.items():
        if kind == "483":
            parts.append(tr("483 {n}건", n=n))
        elif kind == "WL":
            parts.append(tr("경고서한 {n}건", n=n))
        else:
            parts.append(f"{tr(kind)} {tr('{n}건', n=n)}".strip())
    return f"{name} — {' · '.join(parts)}"


def _mark_fgroup_runs(cards: list[dict[str, Any]], tr: Translator) -> None:
    """섹션 안에서 연속한 같은 묶음 카드에 시작·끝 표시와 머리말을 단다(2장 이상만)."""
    i = 0
    while i < len(cards):
        k = cards[i].get("fgroup_key")
        if not k:
            i += 1
            continue
        j = i
        while (j + 1 < len(cards) and cards[j + 1].get("fgroup_key") == k
               and cards[j + 1].get("group_label") == cards[i].get("group_label")):
            j += 1
        if j > i:
            cards[i]["fgrp_open"] = True
            cards[i]["fgrp_head"] = _fgroup_head(cards[i:j + 1], tr)
            cards[j]["fgrp_close"] = True
        i = j + 1


def _is_renderable(card: dict[str, Any]) -> bool:
    """렌더 제외 카드 판별(방어적 — 상류 순수성 미가정, §3.2/§3.3 렌더러 책임).

    병합 멤버(`merged_into` truthy)와 watch(비카드 영역)는 렌더하지 않는다. 스키마 v1 정상
    데이터엔 없음(상류 `assemble_web_brief` 가 이미 제외) — 적대/직접 주입에 대한 방어선.
    정렬·섹션 카운트·TOC 산출 *이전*에 적용해 제외 카드가 목차·건수에 새지 않게 한다.
    """
    if card.get("merged_into"):
        return False
    if card.get("group") == "watch" or card.get("section") == "watch":
        return False
    return True


def count_ko_only_names(card_views: list[dict[str, Any]]) -> int:
    """카드 중 **한국어 실명**(업체·기관)이 남은 장수.

    ★영문 브리프에 한글이 남는 자리는 두 종류다: ①`headline_target`·`facts[].value` 에
      적힌 **그 조직의 실제 이름**(동아제약(주)·화순전남대학병원) ②인용한 **원문 그 자체**
      (식약처 처분문 — 실측 인용 22건 중 17건, 카드 21장 중 14장).
      옮기면 존재하지 않는 이름을 가리키게 되므로 원문 그대로 둔다 — 용어사전의 출처
      이름, 자료실의 한국어 원제와 **같은 판단**이다.
    ★다만 그 두 자리는 화면이 이유를 밝히는데 여기만 밝히지 않았다. 영어 독자에게는
      번역이 덜 된 것으로 읽힌다. 세는 것은 카드 수다(이름 수가 아니라) — 독자가 "이
      호에서 몇 장이 그런가"를 알면 되고, 이름을 몇 개 셌는지는 알 바가 아니다.
    """
    return sum(
        1 for v in card_views
        if _HANGUL_RE.search(v.get("headline_target") or "")
        or any(_HANGUL_RE.search(str(f.get("value") or "")) for f in v.get("facts") or [])
        # 인용 원문이 한국어인 것도 같은 이유(원본 그대로)라 같은 고지가 설명한다.
        or any(_HANGUL_RE.search(str(q.get("original") or ""))
               for q in v.get("quotes") or []))


def _build_sections(card_views: list[dict[str, Any]],
                    tr: Translator = _KO) -> list[dict[str, Any]]:
    """render_order 순 카드를 group(섹션)·group_label(소제목)별로 연속 묶음.

    재정렬 금지 — 입력 순서 그대로 인접 그룹핑(v4 JS 동치). 섹션 count 는 파생.

    ★연속 판정은 **원본 group 값끼리** 한다(`slug`) — 화면 이름(`name`)은 `tr` 을 거친
      번역문이라 언어가 섞인 비교가 된다. 한국어는 `tr` 이 항등이라 둘이 같아 오래
      멀쩡했지만, 영어에서는 `cv["group"]`("글로벌") != `cur["name"]`("Global") 이 매번
      참이 되어 **카드마다 섹션이 새로 열렸다**(2026-08-31 실측: 한국어 3그룹 · 영어
      13그룹 — 목차가 "Global│Global│Korea×10│Recall"). 정렬·비교의 기준은 비교하려는
      값 그 자체여야 한다(README 불변식 #14 와 같은 결).
    """
    sections: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    cur_grp: Any = object()                            # sentinel
    for cv in _order_by_weight(card_views):
        if cur is None or cv["group"] != cur["slug"]:
            cur = {
                # [다국어 5단계] 화면에 보이는 이름만 번역한다. `slug` 는 앵커 id 이자
                # 딥링크(`#sec-글로벌`)라 **원본 값 그대로** — 번역하면 기존 링크가 죽고
                # 두 언어판의 앵커가 갈라진다.
                # 'Recall' 묶음은 화면에서 '회수'(영어판은 그대로 Recall).
                "name": (tr("회수") if cv.get("group") == "Recall"
                         else tr(cv["group"]) if cv.get("group") else cv["group"]),
                "slug": cv["group"],                   # 앵커 id (HTML5 허용 — 한글 가능)
                "icon": SECTION_ICON.get(cv["group"], _SECTION_ICON_DEFAULT),
                "cards": [],
            }
            sections.append(cur)
            cur_grp = object()                         # 새 섹션 → 그룹 리셋
        gl = cv.get("group_label")
        if gl and gl != cur_grp:
            cur_grp = gl
            # 소제목은 이모지를 떼고, '기타'는 쓰지 않는다(묶음 판정은 원래 값 그대로).
            cv["group_head"] = _LEAD_SYMBOLS_RE.sub("", gl).strip()
            if _plain_label(cv.get("group_label_raw") or gl, _KO) == "":
                cv["group_head"] = None
        else:
            cv["group_head"] = None
        cur["cards"].append(cv)
    for s in sections:
        s["count"] = len(s["cards"])
        _mark_row_runs(s["cards"], tr)
        _mark_fgroup_runs(s["cards"], tr)
    return sections


# ── [브리프 4단 2026-11-12] 주간 현황 ────────────────────────────────────────────
# 대표 확정안 0절 5번: 이번 주 핵심 → "주간 현황"(카드 태그로 센 건수 + 몰린 것 한 줄) → 목록.
# 건수는 카드에 이미 붙은 묶음(group)·카드 종류(card_type)로 센다(글을 새로 쓰지 않는다).
# 몰린 것 한 줄의 국가·분류는 **DB 값**(findings.country_key·category_code)으로만 센다 —
# 업체 이름으로 국가를 추정하지 않는다. 렌더러는 네트워크를 타지 않으므로 그 값은 커밋 정본
# `web/data/brief_glance.json`(brief_glance_refresh.py, 공개 읽기·일일 갱신)에서 온다. 정본에
# 없는 카드는 세지 않고, 규칙을 넘는 몰림이 없으면 줄을 내지 않는다(건수 칸은 그대로).
BRIEF_GLANCE_FILE = WEB_DIR / "data" / "brief_glance.json"
GLANCE_DOC_TYPES = ("FDA 483 실사 관찰", "Warning Letter")
GLANCE_CATCHALL = "other_quality_system"
GLANCE_MIN = 3


def load_brief_glance(path: Path = BRIEF_GLANCE_FILE) -> dict[str, dict[str, Any]]:
    """원문 URL → {"c": 국가 코드, "k": [분류 코드]}. 파일이 없으면 빈 표(줄이 안 나온다)."""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return dict(data.get("items") or {})


def _glance_line(card_views: list[dict[str, Any]], cards_raw: list[dict[str, Any]],
                 db: dict[str, dict[str, Any]], tr: Translator) -> str:
    """몰린 것 한 줄. ① 한 종류 안에서 같은 국가가 3건 이상·절반 이상이면 국가 줄(비율이 가장
    높은 종류). ② 아니면 정본에 잡힌 문서 중 같은 분류(캐치올 제외)가 3건 이상·1/3 이상이면
    분류 줄. ③ 둘 다 아니면 빈 문자열."""
    import grm_findings as _gf
    by_type: dict[str, list[str]] = {}
    for raw, cv in zip(cards_raw, card_views):
        if raw.get("card_type") not in GLANCE_DOC_TYPES:
            continue
        u = ((raw.get("sources") or {}).get("official_url") or "").strip()
        if u.startswith("http"):
            by_type.setdefault(cv.get("card_type") or "", []).append(u)
    country_ko = _gf.country_labels_ko()
    best: "tuple[float, str] | None" = None
    for t, urls in by_type.items():
        n = len(urls)
        cnt: dict[str, int] = {}
        for u in urls:
            c = (db.get(u) or {}).get("c") or ""
            if c in country_ko:
                cnt[c] = cnt.get(c, 0) + 1
        for c, k in sorted(cnt.items()):
            if k >= GLANCE_MIN and k * 2 >= n and (best is None or k / n > best[0]):
                best = (k / n, tr("{type} {n}건 중 {k}건이 {country} 소재 제조소",
                                  type=t, n=n, k=k, country=tr(country_ko[c])))
    if best:
        return best[1]
    labels = {c.code: c.label_ko for c in _gf.FINDING_TAXONOMY if c.code != GLANCE_CATCHALL}
    matched = sorted({u for urls in by_type.values() for u in urls if u in db})
    kc: dict[str, int] = {}
    for u in matched:
        for k in db[u].get("k") or []:
            if k in labels:
                kc[k] = kc.get(k, 0) + 1
    if kc:
        k, v = sorted(kc.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        if v >= GLANCE_MIN and v * 3 >= len(matched):
            return tr("문서 {n}건 중 {k}건에 {cat} 지적", n=len(matched), k=v, cat=tr(labels[k]))
    return ""


# ── [브리프 첫 화면 2026-11-26 · 대표 결정] 이번 주 꼭 볼 5건 ──────────────────────────
# 고르는 규칙은 이 함수 하나에만 둔다(시험: tests/test_brief_must_see.py). 매주 발행분에 그대로 적용된다.
#   묶음 0 처분      — 경고서한, 식약처 행정처분 중 허가 취소
#   묶음 1 식약처    — GMP 실사(지적 있는 것), 그 밖의 행정처분
#   묶음 2 483       — 무균·데이터 신뢰성 지적 483, 관찰사항이 많은 순(나머지 묶음은 편집 순서 = 화면 순서)
#   묶음 3 지침      — 여러 기관이 함께 낸 해석·지침이 먼저
# 묶음마다 한 건씩 먼저 고르고, 남은 자리는 같은 순서로 다시 돈다. 한 기관은 최대 2건.
# 한 줄 표(row) 카드와 회수는 고르지 않는다. 판정은 번역 전 원본 카드 값으로 한다(국·영 같은 5건).
MUST_SEE_N = 5
MUST_SEE_PER_AGENCY = 2
_MUST_STERILE_DI_RE = re.compile(r"무균|데이터|원자료|허위|위조|재작성|환경 ?모니터링|청정|배지충전")
_MUST_JOINT_RE = re.compile(r"harmoni[sz]ed|통일|공동|PIC/S", re.I)
_MUST_GUIDE_TYPES = ("규제 소식", "지침·안내서", "Guidance", "고시·개정법령")


def _must_see_key(card: dict[str, Any]) -> "tuple[int, int, int, int] | None":
    """(묶음, 묶음 안 우선, -관찰 수(483만), 화면 순서) — 고르지 않는 카드면 None."""
    if card.get("card_weight") == "row":
        return None
    ct = card.get("card_type") or ""
    text = f"{card.get('headline_target') or ''} {card.get('title_issue') or ''} {card.get('hook_line') or ''}"
    n = int((card.get("deterministic_detail") or {}).get("count") or 0)
    order = card.get("render_order")
    order = order if isinstance(order, int) else 10 ** 6
    if ct == "Warning Letter":
        return (0, 0, 0, order)
    if ct == "행정처분":
        return (0, 1, 0, order) if "취소" in text else (1, 1, 0, order)
    if ct == "GMP실사":
        return (1, 0, 0, order)
    if card.get("type_tag") == "483" and _MUST_STERILE_DI_RE.search(text):
        return (2, 0, -n, order)
    if ct in _MUST_GUIDE_TYPES:
        return (3, 0 if _MUST_JOINT_RE.search(text) else 1, 0, order)
    return None


def select_must_see(cards: list[dict[str, Any]], n: int = MUST_SEE_N,
                    per_agency: int = MUST_SEE_PER_AGENCY) -> list[int]:
    """이번 주 꼭 볼 카드의 위치(`cards` 안 index) — 묶음 순서대로 돌려준다."""
    buckets: dict[int, list[tuple[tuple[int, int, int, int], int]]] = {0: [], 1: [], 2: [], 3: []}
    for i, c in enumerate(cards):
        k = _must_see_key(c)
        if k is not None:
            buckets[k[0]].append((k, i))
    for b in buckets.values():
        b.sort()
    picked: dict[int, tuple[int, int, int, int]] = {}
    per: dict[str, int] = {}

    def take(b: int) -> bool:
        for k, i in buckets[b]:
            ag = cards[i].get("agency") or ""
            if i in picked or per.get(ag, 0) >= per_agency:
                continue
            picked[i] = k
            per[ag] = per.get(ag, 0) + 1
            return True
        return False

    progress = True
    while len(picked) < n and progress:
        progress = False
        for b in (0, 1, 2, 3):
            if len(picked) < n and take(b):
                progress = True
    return sorted(picked, key=lambda i: picked[i])


def build_must_see(card_views: list[dict[str, Any]], cards_raw: list[dict[str, Any]],
                   tr: Translator = _KO) -> list[dict[str, Any]]:
    """화면용 5칸 — `card_views` 는 `cards_raw` 와 같은 순서(언어별 문장은 뷰에서)."""
    out = []
    for i in select_must_see(cards_raw):
        c, cv = cards_raw[i], card_views[i]
        ag = c.get("agency") or ""
        ag_t = tr(_AGENCY_DISPLAY[ag]) if ag in _AGENCY_DISPLAY else ag
        ct = c.get("card_type") or ""
        if ct == "Warning Letter":
            label = tr("{a} 경고서한", a=ag_t)
        elif ct == "행정처분":
            label = tr("식약처 행정처분")
        elif ct == "GMP실사":
            label = tr("식약처 GMP 실사")
        elif c.get("type_tag") == "483":
            label = tr("{a} 483", a=ag_t)
        else:
            label = tr("{a} 지침·소식", a=ag_t)
        out.append({
            "anchor": cv["anchor"],
            "label": label,
            "tone": {"FDA": "fda", "MFDS": "mfds"}.get(ag, "etc"),
            "firm": cv.get("headline_target") or "",
            "issue": cv.get("title_issue") or "",
            "why": cv.get("hook_line") or "",
        })
    return out


def brief_agency_counts(cards_raw: list[dict[str, Any]], tr: Translator = _KO) -> list[dict[str, Any]]:
    """목차 축약 — 기관별 카드 수(많은 순, 같으면 이름순)."""
    cnt: dict[str, int] = {}
    for c in cards_raw:
        ag = c.get("agency") or ""
        if ag:
            cnt[ag] = cnt.get(ag, 0) + 1
    return [{"name": tr(_AGENCY_DISPLAY[a]) if a in _AGENCY_DISPLAY else a, "n": v}
            for a, v in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))]


# ── [네이버 블로그 원고 2026-11-26 · 대표 결정] 이번 주 483 한 건 해설 ──────────────────
# 매 빌드가 briefs/{pub}/naver-blog.txt 로 낸다(share.txt 와 같은 자리·같은 규율 — sitemap 비등록).
# 고르는 카드는 '이번 주 꼭 볼 5건'의 483 칸과 같다(select_must_see 를 그대로 부른다 — 규칙을 베끼지 않는다).
# 문장은 발행된 카드 원문 그대로 옮긴다(새 문장을 짓지 않는다). 계정·게시는 대표가 한다.
NAVER_BLOG_FILE = "naver-blog.txt"
# [네이버 블로그 붙여넣기 쪽 2026-11-26] 같은 원고를 복사 단추 둘(제목·본문)로 — 본문은 text/html 로
# 복사해 스마트에디터에 붙여도 문단·굵은 글씨·링크가 산다. 사이트 틀(base.html)을 쓰되 noindex·sitemap 비등록.
# 글과 쪽은 naver_blog_483_doc() 한 벌에서 나온다(평문·HTML 이 갈라지지 않게). /admin/ '네이버 블로그' 탭이
# 최신 발행일로 이 주소를 연다 — 매주 사람이 주소를 챙기지 않는다. 가드: tests/test_naver_blog_draft.py
NAVER_BLOG_PAGE = "naver-blog.html"
# GRM 네이버 블로그(대표 계정 2026-11-26) — 붙여넣기 쪽·/admin/ 탭의 '글쓰기 바로가기'. 원고 속 사이트 링크는
# utm.CHANNELS["naver_blog"] 표식을 달아 블로그에서 온 방문을 따로 센다.
NAVER_BLOG_HOME = "https://blog.naver.com/grmsolution"
NAVER_BLOG_WRITE_URL = NAVER_BLOG_HOME + "/postwrite"
_BLOG_FACT_LABELS = (("제조소/업체", "제조소/업체"), ("시설 · 유형", "시설 유형"),
                     ("실사일", "실사일"), ("발행일", "발행일"))


def pick_blog_483(cards: list[dict[str, Any]]) -> "int | None":
    """해설할 483 — 꼭 볼 5건의 483 칸, 없으면 관찰 수가 가장 많은 483(표 한 줄 카드 제외)."""
    for i in select_must_see(cards):
        if cards[i].get("type_tag") == "483":
            return i
    pool = [(-int((c.get("deterministic_detail") or {}).get("count") or 0),
             c.get("render_order") if isinstance(c.get("render_order"), int) else 10 ** 6, i)
            for i, c in enumerate(cards)
            if c.get("type_tag") == "483" and c.get("card_weight") != "row"]
    return min(pool)[2] if pool else None


def naver_blog_483_doc(cards: list[dict[str, Any]], card_views: list[dict[str, Any]],
                       brief_url: str, title_dateform: str, pub: str = "",
                       glossary_terms: "list[dict[str, Any]] | None" = None,
                       term_freq: "dict[str, int] | None" = None,
                       why: "list[str] | None" = None) -> dict[str, Any]:
    """블로그 원고 한 벌 — {"title": 제목(없으면 ""), "blocks": [...], "site_text": 겹침 비교용 카드 문장}.

    [위성 원고 2026-11-26] 사이트 카드 문장(요약·핵심 사실·시사점)을 그대로 붙이지 않는다 — 같은 글이 두 곳에
    있으면 네이버가 중복 문서로 본다. 대신 카드 사실 표·483 관찰 제목 전체·용어사전 풀이(모두 커밋된 데이터)로
    짓고 사이트 해설로 잇는다. 지어낸 사실 0, LLM 0. 규칙 점검은 naver_blog_checks() 한 곳.

    블록 꼴: ("p", 문장) · ("hp", 소제목, 문장) · ("list", 소제목, [항목]) · ("links", 소제목, [(이름, URL)])
    · ("link_p", 이름, URL). `card_views` 는 `cards` 와 같은 순서(문서 링크만 뷰에서 쓴다).
    `glossary_terms` 가 없으면 용어 칸을 빼고, `term_freq`(브리프 카드 용어 빈도)가 있으면 드문 용어부터 고른다."""
    from utm import channel_url  # 채널 표식 정본(web/utm.py) — 발행일이 있을 때만 단다

    def tag(u: str) -> str:
        return channel_url(u, "naver_blog", date=pub) if pub else u

    home = _abs_url("")
    i = pick_blog_483(cards)
    if i is None:
        return {"title": "", "blocks": [
            ("p", f"[{title_dateform}] 이번 주에는 해설할 FDA 483 이 없습니다."),
            ("link_p", "이번 주 규제뉴스 전체", tag(brief_url))]}
    c, cv = cards[i], card_views[i]
    dd = c.get("deterministic_detail") or {}
    n = int(dd.get("count") or 0)
    facts = {f.get("label"): _nb_clean(f.get("value")) for f in (c.get("facts") or [])
             if isinstance(f, dict) and f.get("value")}
    firm = _nb_clean(c.get("headline_target"))
    issue = _nb_clean(c.get("title_issue"))
    blocks: list[tuple[Any, ...]] = []
    # 1) 첫 문단 — 키워드(FDA 483)와 업체·관찰 수. 연결 문장은 고정, 사실은 카드 값.
    intro = "FDA 483 한 건을 골라 정리합니다."
    if firm:
        intro += f" 이번에 볼 문서는 {firm}의 Form 483 입니다."
    if n:
        intro += f" FDA가 적은 관찰사항은 {n}건입니다."
    blocks.append(("p", intro))
    if issue:
        blocks.append(("hp", "이번 문서의 쟁점",
                       f"GRM 사이트 해설이 꼽은 쟁점은 {issue}입니다. "
                       "관찰사항별 한국어 해설과 원문은 아래 링크에 있습니다."))
    # [왜 중요한가 슬롯 2026-11-26] 편집팀 Routine 이 쓴 블로그 전용 2~3문장(web/data/naver_blog/<발행일>.json).
    # 호출부가 naver_blog_slot_problems() 를 통과한 것만 넘긴다 — 없으면 이 칸이 빠질 뿐(발행을 막지 않는다).
    if why:
        blocks.append(("hp", "왜 중요한가", " ".join(_nb_clean(w) for w in why)))
    # 2) 문서 기본 정보 — 카드의 사실 표(facts) 값 그대로.
    info = [f"{lab.replace(' · ', ' ')}: {facts[k].removesuffix(' · 483')}"
            for k, lab in _BLOG_FACT_LABELS if facts.get(k)]
    if not facts.get("제조소/업체") and firm:
        info.insert(0, f"제조소/업체: {firm}")
    if n:
        info.append(f"관찰사항: {n}건")
    if info:
        blocks.append(("list", "문서 기본 정보", info))
    # 3) 관찰사항 제목 — 483 관찰 원문의 한국어 제목(deterministic_detail). 같은 제목은 번호를 묶는다.
    #    사이트 카드는 이 중 몇 건만 풀어 쓰므로 블로그는 전체 목록을 보여 준다(카드 문장 재게시가 아니다).
    by_title: dict[str, list[str]] = {}
    for o in dd.get("observations") or []:
        t = _nb_clean(o.get("deficiency_ko"))
        if t:
            by_title.setdefault(t, []).append(str(o.get("number") or "").strip())
    if by_title:
        blocks.append(("list", f"FDA가 적은 관찰사항 {n or len(by_title)}건의 제목",
                       [f"관찰 {'·'.join(x for x in nums if x)}: {t}" if any(nums) else t
                        for t, nums in by_title.items()]))
    # 4) 글에 나온 용어 — 카드·관찰 제목에 실제로 나온 표제어만, GRM 용어사전(glossary.json) 쉬운 풀이 그대로.
    if glossary_terms:
        by_id = {t["id"]: t for t in glossary_terms if t.get("id")}
        blob = "\n".join([_card_term_link_blob(c), *by_title])
        sel = _select_term_links_from_blob(blob, build_doc_term_link_index(glossary_terms),
                                           term_freq or {}, 6)
        items = []
        for _surface, tid in sel:
            t = by_id.get(tid) or {}
            easy = _nb_clean(t.get("easy_ko"))
            if easy and len(items) < 3:
                en = _nb_clean(t.get("term_en"))
                items.append(f"{_nb_clean(t.get('term_ko'))}{f'({en})' if en else ''}: {easy}")
        if items:
            blocks.append(("list", "글에 나온 용어", items))
    # 5) 현장 점검 질문 — 사이트 카드의 점검 항목(짧은 질문이라 그대로 둔다).
    if c.get("checks"):
        blocks.append(("list", "우리 현장에서 확인할 것", [_nb_clean(k) for k in c["checks"] if k]))
    links = []
    if cv.get("doc_href"):
        links.append(("483 원문과 지적 전체(한국어)", tag(_abs_url(cv["doc_href"]))))
    links += [("이번 주 규제뉴스 전체", tag(brief_url)),
              ("실사 지적을 매주 메일로 받기(무료)", tag(f"{home}#subscribe"))]
    note = ("이 글은 FDA가 공개한 Form 483 을 바탕으로 GRM(grm-solutions.com)이 정리했습니다. "
            "요약·번역에는 생성형 AI 를 썼고, 기준은 FDA 영어 원문입니다.")
    if any(b[0] == "list" and b[1] == "글에 나온 용어" for b in blocks):
        note += " 용어 풀이는 GRM 용어사전에서 옮겼습니다."
    blocks += [("links", "원문과 더 보기", links),
               ("hp", "이 글의 출처", note),
               ("p", "#FDA483 #Form483 #FDA실사 #GMP #제약품질 #실사대비 #GRM")]
    title = f"FDA 483 해설 · {firm}, {issue}" if firm and issue else f"FDA 483 해설 · {firm or issue}"
    if len(title) > NAVER_BLOG_TITLE_MAX and issue:
        title = f"FDA 483 해설 · {issue}"      # 업체는 본문 첫 문단·기본 정보에 남는다
    return {"title": title, "blocks": blocks, "site_text": naver_blog_site_text(c)}


def build_naver_blog_483(cards: list[dict[str, Any]], card_views: list[dict[str, Any]],
                         brief_url: str, title_dateform: str, pub: str = "",
                         glossary_terms: "list[dict[str, Any]] | None" = None,
                         term_freq: "dict[str, int] | None" = None) -> str:
    """블로그 원고(한국어 평문) — naver_blog_483_doc() 를 줄글로 편다."""
    return build_naver_blog_txt(naver_blog_483_doc(cards, card_views, brief_url, title_dateform, pub,
                                                   glossary_terms, term_freq))


def build_naver_blog_txt(doc: dict[str, Any]) -> str:
    """원고 한 벌 → 평문(naver-blog.txt). 붙여넣기 HTML(build_naver_blog_html)과 같은 doc 에서 나온다."""
    lines =[f"제목: {doc['title']}", ""] if doc["title"] else []
    for b in doc["blocks"]:
        if b[0] == "p":
            lines += [b[1], ""]
        elif b[0] == "hp":
            lines += [b[1], b[2], ""]
        elif b[0] == "list":
            lines += [b[1]] + [f"- {k}" for k in b[2]] + [""]
        elif b[0] == "links":
            lines += [b[1]] + [f"- {k}: {u}" for k, u in b[2]] + [""]
        elif b[0] == "link_p":
            lines += [f"{b[1]}: {b[2]}", ""]
    return "\n".join(lines)


def build_naver_blog_html(doc: dict[str, Any]) -> str:
    """붙여넣기용 본문 HTML — 스마트에디터가 받아들이는 태그만(p·b·a·br). 블록 사이 빈 문단 한 줄."""
    esc = _html.escape
    out: list[str] = []
    for b in doc["blocks"]:
        if out:
            out.append("<p><br></p>")
        if b[0] == "p":
            out.append(f"<p>{esc(b[1])}</p>")
        elif b[0] == "hp":
            out.append(f"<p><b>{esc(b[1])}</b></p><p>{esc(b[2])}</p>")
        elif b[0] == "list":
            out.append(f"<p><b>{esc(b[1])}</b></p>" + "".join(f"<p>· {esc(k)}</p>" for k in b[2]))
        elif b[0] == "links":
            out.append(f"<p><b>{esc(b[1])}</b></p>" + "".join(
                f'<p>· <a href="{esc(u)}">{esc(k)}</a></p>' for k, u in b[2]))
        elif b[0] == "link_p":
            out.append(f'<p><a href="{esc(b[2])}">{esc(b[1])}</a></p>')
    return "\n".join(out)


# ── [네이버 블로그 점검 2026-11-26] 규칙 한 곳 — 시험(전 발행호 게이트)과 붙여넣기 쪽(점검 목록)이 같은 함수를 부른다.
# hard = 생성기가 늘 지킬 수 있는 것(어기면 시험 실패) · soft = 카드가 얼마나 풍부한지에 달린 것(쪽에 △ 로만 보인다).
NAVER_BLOG_TITLE_MAX = 40
NAVER_BLOG_KEYWORD = "FDA 483"
NAVER_BLOG_BODY_MIN = 1200
# 블로그 어절 5-gram 중 사이트 카드 문장에도 있는 몫의 상한. 실측(11-26, 483 이 있는 발행호 19건): 카드를 그대로
# 옮기던 원고 65~86%, 위성 원고 3~14%, 위성 + 핵심 사실(key_facts) 재게시 8~33%. 상한 25% = 최댓값 위 11%p 여유이면서
# 요약·핵심 사실을 다시 붙이면 여러 호가 걸리는 자리(35% 는 핵심 사실 재게시를 못 잡는다).
NAVER_BLOG_OVERLAP_MAX = 0.25
_NB_INVISIBLE_RE = re.compile("[­᠎​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")
_NB_SITE_HOST = "grm-solutions.com"


def _nb_clean(s: str) -> str:
    """원고에 들어갈 문자열 — 보이지 않는 유니코드·마크다운 흔적(**, |, 줄머리 #)을 걷는다(사실은 바꾸지 않는다)."""
    s = _NB_INVISIBLE_RE.sub("", str(s or "")).replace("**", "").replace("|", "·")
    return re.sub(r"(?m)^#+\s*", "", s).strip()


def naver_blog_site_text(card: dict[str, Any]) -> str:
    """겹침 비교 대상 — 사이트 카드에 실린 문장(제목·요약·핵심 사실·시사점·점검)."""
    parts = [f"{card.get('headline_target') or ''} {card.get('title_issue') or ''}", card.get("summary") or ""]
    parts += list(card.get("key_facts") or []) + [card.get("implication") or ""] + list(card.get("checks") or [])
    return "\n".join(p for p in parts if p)


def _nb_shingles(text: str, n: int = 5) -> set[tuple[str, ...]]:
    out: set[tuple[str, ...]] = set()
    for line in text.splitlines():
        toks = [t for t in (w.strip(".,·:;()[]'\"?“”‘’") for w in line.split()) if t]
        out.update(tuple(toks[k:k + n]) for k in range(len(toks) - n + 1))
    return out


def naver_blog_overlap(blog_text: str, site_text: str) -> float:
    """블로그 어절 5-gram 가운데 사이트 문장에도 있는 몫(0~1). 블로그 5-gram 이 없으면 0."""
    mine = _nb_shingles(blog_text)
    return len(mine & _nb_shingles(site_text)) / len(mine) if mine else 0.0


def naver_blog_lines(doc: dict[str, Any]) -> list[str]:
    """원고 본문 줄(제목 제외, URL 제외) — 길이·겹침·흔적 점검이 보는 글."""
    out: list[str] = []
    for b in doc["blocks"]:
        if b[0] == "p":
            out.append(b[1])
        elif b[0] == "hp":
            out += [b[1], b[2]]
        elif b[0] == "list":
            out += [b[1], *b[2]]
        elif b[0] == "links":
            out += [b[1], *(k for k, _ in b[2])]
        elif b[0] == "link_p":
            out.append(b[1])
    return out


def naver_blog_checks(doc: dict[str, Any], site_text: "str | None" = None) -> list[dict[str, Any]]:
    """[{name, ok, value, target, hard}] — 네이버 블로그 원고 규칙(공개 SEO 도구에서 옮긴 결정적 규칙만)."""
    title = doc.get("title") or ""
    lines = naver_blog_lines(doc)
    body = "\n".join(lines)
    site = doc.get("site_text", "") if site_text is None else site_text
    tags = [ln for ln in lines if ln.startswith("#") and all(w.startswith("#") for w in ln.split())]
    n_tags = sum(len(ln.split()) for ln in tags)
    urls = [u for b in doc["blocks"] for u in ([x for _, x in b[2]] if b[0] == "links" else
                                                 [b[2]] if b[0] == "link_p" else [])]
    site_links = len({u.split("?")[0].split("#")[0] for u in urls if _NB_SITE_HOST in u})
    heads = sum(1 for b in doc["blocks"] if b[0] in ("hp", "list", "links"))
    md = [ln for ln in [title, *lines] if ln not in tags and (ln.startswith("#") or "**" in ln or "|" in ln)]
    invisible = len(_NB_INVISIBLE_RE.findall(title + body))
    first_p = next((b[1] for b in doc["blocks"] if b[0] == "p"), "")
    ov = naver_blog_overlap(body, site) if site else 0.0
    kw = title.find(NAVER_BLOG_KEYWORD)
    has_title = bool(title)
    rows = [
        ("제목 길이", len(title) <= NAVER_BLOG_TITLE_MAX, f"{len(title)}자", f"≤{NAVER_BLOG_TITLE_MAX}자", False),
        ("제목 앞 15자 안 키워드", (not has_title) or 0 <= kw <= 15 - len(NAVER_BLOG_KEYWORD),
         f"{kw + 1}번째 글자" if kw >= 0 else "없음", "15자 안", True),
        ("제목 키워드 반복", title.count(NAVER_BLOG_KEYWORD) < 3, f"{title.count(NAVER_BLOG_KEYWORD)}회", "3회 미만", True),
        ("첫 문단 키워드", (not has_title) or NAVER_BLOG_KEYWORD in first_p,
         "있음" if NAVER_BLOG_KEYWORD in first_p else "없음", "있음", True),
        ("본문 길이", len(body) >= NAVER_BLOG_BODY_MIN, f"{len(body):,}자", f"≥{NAVER_BLOG_BODY_MIN:,}자", False),
        ("소제목", (not has_title) or heads >= 3, f"{heads}개", "3개 이상", True),
        ("해시태그", (not has_title) or 5 <= n_tags <= 10,f"{n_tags}개", "5~10개", True),
        ("사이트 링크", 1 <= site_links <= 3, f"{site_links}개", "1~3개", True),
        ("마크다운 흔적", not md, f"{len(md)}줄", "0줄", True),
        ("보이지 않는 문자", invisible == 0, f"{invisible}자", "0자", True),
        ("사이트 문장 겹침", ov <= NAVER_BLOG_OVERLAP_MAX, f"{ov:.0%}", f"≤{NAVER_BLOG_OVERLAP_MAX:.0%}", True),
    ]
    return [{"name": a, "ok": bool(b), "value": c, "target": d, "hard": e} for a, b, c, d, e in rows]


# ── [네이버 블로그 '왜 중요한가' 슬롯 2026-11-26] 편집팀 Routine 이 매주 쓰는 블로그 전용 해설 2~3문장 ──────────
# 파일: web/data/naver_blog/<발행일>.json = {"schema": "grm-naver-blog-why/v1", "pub", "card_id", "why": [문장 2~3]}.
# 규칙(슬롯 게이트 = 이 함수 한 곳 — 빌드·CLI(web/naver_blog_slot.py --check)·시험이 같이 부른다):
#   고른 483(pick_blog_483)과 같은 카드 · 문장 2~3개·각 20~160자 · 느낌표·회사 규모 낮춰 부르기·마크다운 흔적 금지 ·
#   숫자는 카드·관찰 자료에 있는 것만(새 사실 금지) · 사이트 카드 문장과 겹침 ≤ NAVER_BLOG_OVERLAP_MAX.
# 빌드는 게이트를 못 넘는 슬롯을 조용히 쓰지 않는다 — 경고 한 줄 남기고 그 칸만 뺀다(발행은 막지 않는다).
NAVER_BLOG_SLOT_DIR = WEB_DIR / "data" / "naver_blog"
NAVER_BLOG_SLOT_SCHEMA = "grm-naver-blog-why/v1"
_NB_WHY_BANNED = ("중소", "영세", "작은 회사", "!")


def naver_blog_slot_material(card: dict[str, Any]) -> str:
    """슬롯 문장의 숫자가 거슬러 올라가야 할 자료 — 사이트 카드 문장 + 사실 표 + 483 관찰 제목."""
    dd = card.get("deterministic_detail") or {}
    parts = [naver_blog_site_text(card)]
    parts += [str(f.get("value") or "") for f in (card.get("facts") or []) if isinstance(f, dict)]
    parts += [str(o.get("deficiency_ko") or "") for o in (dd.get("observations") or [])]
    if dd.get("count"):
        parts.append(f"{dd['count']}건")
    return "\n".join(parts)


def naver_blog_slot_problems(slot: dict[str, Any], card: "dict[str, Any] | None") -> list[str]:
    """슬롯이 게이트를 못 넘는 까닭 목록(비면 통과)."""
    probs: list[str] = []
    if not isinstance(slot, dict) or slot.get("schema") != NAVER_BLOG_SLOT_SCHEMA:
        return [f"schema 가 {NAVER_BLOG_SLOT_SCHEMA} 가 아니다"]
    if card is None:
        return ["이번 호에 해설할 483 이 없다"]
    if slot.get("card_id") != card.get("id"):
        probs.append(f"card_id {slot.get('card_id')!r} ≠ 고른 483 {card.get('id')!r}")
    why = slot.get("why")
    if not (isinstance(why, list) and 2 <= len(why) <= 3 and all(isinstance(w, str) for w in why)):
        return probs + ["why 는 문장 2~3개 목록이어야 한다"]
    material = naver_blog_slot_material(card)
    for k, w in enumerate(why, 1):
        if not 20 <= len(w.strip()) <= 160:
            probs.append(f"why[{k}] 길이 {len(w.strip())}자(20~160)")
        for bad in _NB_WHY_BANNED:
            if bad in w:
                probs.append(f"why[{k}] 금지 표현 {bad!r}")
        if w != _nb_clean(w):
            probs.append(f"why[{k}] 마크다운 흔적·보이지 않는 문자")
        for num in re.findall(r"\d+(?:[.,]\d+)*", w):
            if num not in material:
                probs.append(f"why[{k}] 숫자 {num} 이 카드·관찰 자료에 없다(새 사실 금지)")
    ov = naver_blog_overlap(" ".join(why), naver_blog_site_text(card))
    if ov > NAVER_BLOG_OVERLAP_MAX:
        probs.append(f"사이트 카드 문장과 겹침 {ov:.0%} > {NAVER_BLOG_OVERLAP_MAX:.0%}")
    return probs


def load_naver_blog_why(pub: str, card: "dict[str, Any] | None") -> "list[str] | None":
    """그 호 슬롯의 why 문장 — 파일이 없거나 게이트를 못 넘으면 None(경고만)."""
    path = NAVER_BLOG_SLOT_DIR / f"{pub}.json"
    if not path.exists():
        return None
    try:
        slot = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"[naver-blog] {path.name} 읽기 실패 — 왜 중요한가 칸을 뺀다: {e}", file=sys.stderr)
        return None
    probs = naver_blog_slot_problems(slot, card)
    if probs:
        print(f"[naver-blog] {path.name} 게이트 미통과 — 칸을 뺀다: {'; '.join(probs)}", file=sys.stderr)
        return None
    return list(slot["why"])


def naver_blog_pick_from_brief(brief: dict[str, Any]) -> "dict[str, Any] | None":
    """브리프 JSON → 블로그가 해설할 483 카드(빌드와 같은 정렬·같은 pick_blog_483)."""
    renderable = [c for c in (brief.get("cards") or []) if _is_renderable(c)]
    cards = sorted(renderable, key=lambda c: (c.get("render_order") is None, c.get("render_order")))
    i = pick_blog_483(cards)
    return cards[i] if i is not None else None


def build_brief_glance(sections: list[dict[str, Any]], card_views: list[dict[str, Any]],
                       cards_raw: list[dict[str, Any]], db: dict[str, dict[str, Any]],
                       tr: Translator = _KO) -> "dict[str, Any] | None":
    """주간 현황 뷰모델 — 묶음별 건수·종류 내역 + DB 값으로 센 한 줄.

    `cards_raw` 는 `card_views` 와 같은 순서의 원본 카드다(종류 판정은 번역 전 값으로 한다)."""
    if not sections:
        return None
    groups = []
    for s in sections:
        counts: dict[str, int] = {}
        for cv in s["cards"]:
            t = cv.get("card_type") or ""
            if t:
                counts[t] = counts.get(t, 0) + 1
        order = {t: i for i, t in enumerate(counts)}
        parts = sorted(counts.items(), key=lambda kv: (-kv[1], order[kv[0]]))
        groups.append({"name": s["name"], "n": s["count"],
                       "parts": [{"t": t, "n": n} for t, n in parts]})
    return {"groups": groups, "line": _glance_line(card_views, cards_raw, db, tr)}


def _order_by_weight(card_views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[카드 무게 2026-11-10 · 재정비안 §2-2] 각 묶음 안에서 깊이 → 표준 → 표 한 줄.

    묶음 = 연속한 (group, group_label) 구간(섹션 · 국내 소제목). 구간 안에서만 안정 정렬하므로
    섹션·소제목 순서와 같은 무게 안의 원래 순서는 그대로다. 무게 값이 하나도 없는 호(11-16 앞)는
    입력 그대로 돌려준다(바이트 불변).

    [업체 그룹 묶음 2026-11-23] 같은 묶음 열쇠(`fgroup_key`) 카드는 한 덩어리로 움직인다 —
    덩어리의 무게는 구성원 중 가장 무거운 것, 자리는 그 무게 안에서 첫 구성원의 자리.
    구성원끼리는 원래 순서. 묶음도 무게도 없는 호는 입력 그대로다."""
    if not any(cv.get("weight") or cv.get("fgroup_key") for cv in card_views):
        return card_views

    def _sorted_run(run: list[dict[str, Any]]) -> list[dict[str, Any]]:
        crank: dict[str, int] = {}
        cfirst: dict[str, int] = {}
        for i, v in enumerate(run):
            k = v.get("fgroup_key")
            if k:
                crank[k] = min(crank.get(k, 9), _WEIGHT_RANK.get(v.get("weight"), 1))
                cfirst.setdefault(k, i)

        def sk(iv: "tuple[int, dict[str, Any]]") -> tuple[int, int, int]:
            i, v = iv
            k = v.get("fgroup_key")
            if k:
                return (crank[k], cfirst[k], i)
            return (_WEIGHT_RANK.get(v.get("weight"), 1), i, i)
        return [v for _, v in sorted(enumerate(run), key=sk)]

    out: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []
    key: Any = object()
    for cv in card_views + [None]:                     # type: ignore[list-item]
        k = None if cv is None else (cv.get("group"), cv.get("group_label"))
        if cv is None or k != key:
            out.extend(_sorted_run(run))
            run, key = [], k
        if cv is not None:
            run.append(cv)
    return out


def _mark_row_runs(cards: list[dict[str, Any]], tr: Translator) -> None:
    """연속한 표 한 줄 카드(같은 소제목 안)를 표 묶음 하나로 — 시작·끝 표시와 묶음 제목."""
    i = 0
    while i < len(cards):
        if cards[i].get("weight") != "row":
            i += 1
            continue
        j = i
        while (j + 1 < len(cards) and cards[j + 1].get("weight") == "row"
               and cards[j + 1].get("group_label") == cards[i].get("group_label")
               # [업체 그룹 묶음] 표 묶음은 업체 묶음 경계에서 끊는다(묶음 상자 안팎이 엇갈리지 않게).
               and cards[j + 1].get("fgroup_key") == cards[i].get("fgroup_key")):
            j += 1
        run = cards[i:j + 1]
        by_agency: dict[str, int] = {}
        for cv in run:
            a = cv.get("agency") or ""
            by_agency[a] = by_agency.get(a, 0) + 1
        cards[i]["row_open"] = True
        cards[i]["row_head"] = {
            "n": len(run),
            "agencies": " · ".join(f"{a} {n}" for a, n in by_agency.items() if a),
        }
        cards[j]["row_close"] = True
        i = j + 1


def _norm_coverage(cov: dict[str, Any]) -> dict[str, Any]:
    ev = cov.get("evidence") or {}
    return {
        "intake_total": cov.get("intake_total", 0),
        "rendered": cov.get("rendered", 0),
        "evidence": {"A": ev.get("A", 0), "B": ev.get("B", 0), "C": ev.get("C", 0)},
    }


# ── 브리프 로드·issue 번호 부여 ───────────────────────────────────────────────
def load_briefs(data_dir: Path) -> list[dict[str, Any]]:
    """data_dir 의 *.json 을 로드. 파일명 정렬로 결정론적 순회."""
    briefs = []
    for fp in sorted(data_dir.glob("*.json")):
        briefs.append(_unescape_brief_names(json.loads(fp.read_text(encoding="utf-8"))))
    return briefs


_HTML_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z]+);")


def _unescape_entities(text: str) -> str:
    """세미콜론까지 갖춘 HTML 엔티티만 글자로 되돌린다(`&section=` 같은 링크 조각은 그대로)."""
    return _HTML_ENTITY_RE.sub(lambda m: _html.unescape(m.group(0)), text).replace("\xa0", " ")


def _unescape_brief_names(brief: dict[str, Any]) -> dict[str, Any]:
    """발행본에 글자로 남은 HTML 엔티티(`&amp;`·`&#039;`)를 카드 제목·사실값·원제에서 되돌린다.

    템플릿이 다시 이스케이프해 업체명이 "Dreyer&#039;s" 로 보였다. 본문·링크·식별자는 그대로 둔다."""
    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("headline_target", "original_title", "value") and isinstance(v, str):
                    node[k] = _unescape_entities(v)
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(brief)
    return brief


# ── [자료실] 카탈로그 registry — 카탈로그 1개 추가 = 데이터 파일 1개 + 아래 항목 1개 ──
# file 은 web/data/library/ 상대 파일명(v2 스키마: 평면 items[]·meta 없음 — 표시 카피는
# 전부 registry 소유). 렌더는 전 카탈로그가 공통 템플릿(library_catalog.html) 하나를 쓴다
# — 템플릿·render_site 는 추가 시 무수정. 선택 키:
#   sort="published_desc"  발행일 내림차순 뷰 정렬(무날짜 항목은 뒤, 동일 날짜는 데이터 순).
#                          미지정 = 데이터 순서 유지(ICH=코드순·EU GMP=Part/Annex 구조순).
#   link_label             항목 official_url 이 개별 문서가 아니라 카탈로그 페이지로 수렴할 때
#                          (ICH: 전 31토픽 → 공식 카탈로그 2페이지) 제목 링크 대신 그룹/항목
#                          레벨의 정직한 라벨 링크로 렌더한다(개별 문서 링크로 오인 방지).
#   groups_by_url          평면 items 를 official_url 부분일치로 계열 그룹핑(결정론 파생).
#   public_base            상단 메타의 "공식 사이트" 링크.
#   doc_type_labels        doc_type 표시층 매핑(데이터 무수정 — 뷰만). 내부 슬러그
#                          (guidance-internal 등)를 한국어 라벨로, ""로 매핑하면 칩 숨김.
#                          미등재 값은 원문 그대로 표시.
LIBRARY_REGISTRY: list[dict[str, Any]] = [
    {"slug": "ich", "short": N_("ICH"), "file": "ich.json", "unit": N_("토픽"), "kick": "ICH · Guidelines",
     "title": N_("ICH 가이드라인 카탈로그"),
     "blurb": N_("FDA·EMA·식약처가 공통으로 채택하는 국제 조화 가이드라인. 품질(Q)·다분야(M) 계열별 토픽을 한글 명칭과 함께 정리."),
     "intro": N_("FDA·EMA·식약처가 공통으로 채택하는 국제 조화(ICH) 가이드라인의 토픽 카탈로그입니다. 품질(Q)·다분야(M) 계열별로 한글 명칭을 병기해 정리했습니다. 제목은 가이드라인별 ICH 공식 안내 페이지로 연결되어 최신 Step·개정 현황을 바로 확인할 수 있고, 원문 PDF와 식약처 한글 번역본은 따로 표시합니다. 대체되거나 폐지된 판은 회색으로 표시하고 현행판을 함께 안내합니다."),
     "desc": N_("ICH Q(품질)·M(다분야) 가이드라인 토픽 카탈로그 — 코드·한글 명칭 병기, 원문 PDF·식약처 번역본·ICH 공식 카탈로그 링크."),
     "public_base": "https://www.ich.org/",
     "link_label": N_("ICH 공식 카탈로그"),
     # [가이드라인 2026-12-16] 토픽 행 뒤에 같은 토픽의 개별 문서(구판·초안·Q&A)가 붙는다 —
     # 문서 종류 칩은 Q&A 만 보인다(가이드라인 본문은 칩 없음, 판 상태는 상태 칩이 말한다).
     "doc_type_labels": {"guideline-topic": "", "guideline": "",
                         "questions-and-answers": N_("질의응답(Q&A)")},
     "groups_by_url": [
         {"contains": "quality-guidelines", "badge": "Q", "label": N_("품질"), "label_en": "Quality"},
         {"contains": "multidisciplinary-guidelines", "badge": "M", "label": N_("다분야"), "label_en": "Multidisciplinary"},
     ]},
    {"slug": "mfds", "short": N_("식약처"), "file": "mfds.json", "unit": N_("건"), "kick": "MFDS · Guidance",
     "title": N_("MFDS 지침·고시 아카이브"),
     "blurb": N_("식약처가 공개한 지침·안내서·고시·행정예고. 주간 브리프에서 다룬 뒤에도 다시 찾아볼 수 있는 누적 목록."),
     "intro": N_("식약처(MFDS)가 공개한 지침·안내서·고시·행정예고를 발행일 순으로 모았습니다. 주간 브리프에서 한 번 다룬 문서도 이곳에서 다시 찾아볼 수 있습니다. 법적 효력과 최신본은 반드시 공식 원문에서 확인하세요."),
     "desc": N_("식약처(MFDS) 지침·안내서·고시·행정예고 아카이브 — 제목·유형·발행일·공식 원문 링크."),
     "sort": "published_desc",
     "doc_type_labels": {"guidance-internal": N_("공무원 지침서"), "guidance-industry": N_("민원인 안내서·지침"),
                         "legislative-notice": N_("입법·행정예고"), "notice-final": N_("고시 전문")}},
    {"slug": "eu-gmp", "short": N_("EU GMP"), "file": "eu_gmp.json", "unit": N_("건"), "kick": "EU · EudraLex Vol 4",
     "title": N_("EU GMP 기준서 (EudraLex Vol 4)"),
     "blurb": N_("유럽연합 의약품 GMP 기준서. Part I·II·III 각 장과 부속서(Annex)를 구조 순서대로 정리."),
     "intro": N_("유럽연합 의약품 GMP 기준서(EudraLex Volume 4)의 문서 목록입니다. Part I(기본 요건)·Part II(원료의약품)·Part III(보조 문서)과 부속서(Annex)를 기준서 구조 순서대로 정리했으며, 각 문서의 공식 원문 PDF로 바로 연결됩니다. 법적 효력과 최신 개정본은 반드시 공식 원문에서 확인하세요."),
     "desc": N_("EU GMP 기준서(EudraLex Volume 4) 문서 목록 — Part I·II·III과 부속서(Annex), 공식 원문 PDF 링크.")},
    {"slug": "pics", "short": N_("PIC/S"), "file": "pics.json", "unit": N_("건"), "kick": "PIC/S · GMP Guide",
     "title": N_("PIC/S GMP 가이드"),
     "blurb": N_("의약품실사상호협력기구(PIC/S)의 GMP 가이드(PE 009)와 부속서·가이던스 문서 목록."),
     "intro": N_("의약품실사상호협력기구(PIC/S)가 공개한 GMP 가이드(PE 009) 각 부와 부속서, 관련 가이던스 문서를 발행일 순으로 정리했습니다. 식약처를 포함한 PIC/S 가입 규제기관의 실사 기준과 맞닿아 있는 문서들입니다. 법적 효력과 최신본은 반드시 공식 원문에서 확인하세요."),
     "desc": N_("PIC/S GMP 가이드(PE 009)·부속서·가이던스 문서 목록 — 발행일·공식 원문 링크."),
     "sort": "published_desc"},
    {"slug": "who", "short": N_("WHO"), "file": "who.json", "unit": N_("건"), "kick": "WHO · TRS Annexes",
     "title": N_("WHO TRS 부속서 모음"),
     "blurb": N_("WHO 전문가위원회 기술보고서(TRS) 부속서 중 GMP·품질 관련 문서 선별 목록."),
     "intro": N_("세계보건기구(WHO) 의약품 표준 전문가위원회 기술보고서(TRS)의 부속서 가운데 GMP·품질 관련 문서를 발행일 순으로 선별해 정리했습니다. WHO 사전적격성평가(PQ)나 국제 조달 요건을 다룰 때 기준이 되는 문서들입니다. 법적 효력과 최신본은 반드시 공식 원문에서 확인하세요."),
     "desc": N_("WHO 기술보고서(TRS) 부속서 중 GMP·품질 문서 선별 목록 — 발행일·공식 원문 링크."),
     "sort": "published_desc"},
    {"slug": "fda-guidance", "short": N_("FDA"), "file": "fda_guidance.json", "unit": N_("건"), "kick": "FDA · Guidance",
     "title": N_("FDA 가이던스 문서"),
     "blurb": N_("FDA가 공개한 의약품 GMP·품질 관련 가이던스 문서 선별 목록."),
     "intro": N_("미국 FDA가 공개한 의약품 GMP·품질 관련 가이던스 문서를 발행일 순으로 선별해 정리했습니다. 가이던스는 FDA의 현재 견해를 담은 권고 문서로, 법적 구속력이 있는 규정(CFR)과는 구분해 읽어야 합니다. 최신 개정 여부는 반드시 공식 원문에서 확인하세요."),
     "desc": N_("FDA 의약품 GMP·품질 가이던스 문서 선별 목록 — 발행일·유형·공식 원문 링크."),
     "sort": "published_desc"},
    # [자료실 배치 2026-08-11] 같은 관할은 붙여 둔다. 미국은 "가이던스(권고) → 21 CFR(법령)",
    #   유럽은 "EudraLex Vol 4(기준서) → EMA(가이던스)" 로 이미 쌍을 이루고 있었는데, 신규
    #   2종(cfr·mhra)을 registry 끝에 append 했더니 21 CFR 이 FDA 가이던스와 네 칸 떨어져
    #   화면에서 "왜 FDA 자료가 두 군데냐"로 읽혔다(사용자 지적). 분리 자체는 유지한다 —
    #   입도가 다르기 때문이다(가이던스 86건 = 문서 단위, 21 CFR 63건 = 조항 단위. 합치면
    #   "FDA 149건"이 무엇을 센 숫자인지 알 수 없게 되고, findings 의 cfr_refs 가 조항으로
    #   바로 갈 수 있는 조인 축도 사라진다). 배치와 상호 참조 문구로 관계를 밝힌다.
    {"slug": "cfr", "short": N_("21 CFR"), "file": "cfr.json", "unit": N_("개 조항"), "kick": "US · 21 CFR",
     "title": N_("미국 연방규정 21 CFR (GMP)"),
     "blurb": N_("미국 연방규정(CFR) 중 의약품 GMP 조항 원문. 가이드라인이 아니라 법령 그 자체 — Part 210(총칙)·Part 211(완제의약품 CGMP) 전 조항을 조문 단위로 수록."),
     "intro": N_("미국 연방규정집(Code of Federal Regulations) Title 21 가운데 의약품 현행 우수제조관리기준(CGMP)을 담은 Part 210(총칙)과 Part 211(완제의약품 CGMP) 전 조항을 조문 단위로 정리했습니다. 규정·조항의 지침·문서 목록이 가이드라인·기준서인 것과 달리 이 컬렉션은 법적 구속력을 갖는 규정 원문 그 자체입니다. FDA가 권고 형태로 내는 문서는 바로 앞의 'FDA 가이던스 문서' 컬렉션에 있습니다. 각 조항은 공식 원문(eCFR)으로 바로 연결됩니다. 개정 이력과 최신본은 반드시 공식 원문에서 확인하세요."),
     "desc": N_("미국 연방규정(21 CFR) Part 210(총칙)·Part 211(완제의약품 CGMP) 조항 목록 — 조번호·제목·공식 원문(eCFR) 링크."),
     "public_base": "https://www.ecfr.gov/current/title-21",
     "doc_type_labels": {"regulation-section": N_("규정 조항")},
     "groups_by_url": [
         {"contains": "/part-210/", "badge": "210", "label": N_("총칙"), "label_en": "General Provisions"},
         {"contains": "/part-211/", "badge": "211", "label": N_("완제의약품 CGMP"), "label_en": "Finished Pharmaceuticals"},
     ]},
    {"slug": "ema", "short": N_("EMA"), "file": "ema.json", "unit": N_("건"), "kick": "EMA · Guidance",
     "title": N_("EMA GMP·품질 가이드라인"),
     "blurb": N_("유럽의약품청(EMA)이 공개한 GMP 관련 절차·과학 가이드라인과 질의응답(Q&A) 선별 목록."),
     "intro": N_("유럽의약품청(EMA)이 공개한 GMP·품질 관련 문서를 발행일 순으로 선별해 정리했습니다. 실사 당국 품질 시스템, 품질 결함 보고·신속 경보 처리 등 규제 절차 가이드라인과 과학 가이드라인, 질의응답(Q&A)을 포함합니다. 법적 효력과 최신본은 반드시 공식 원문에서 확인하세요."),
     "desc": N_("EMA GMP·품질 절차·과학 가이드라인과 질의응답(Q&A) 선별 목록 — 발행일·유형·공식 원문 링크."),
     "sort": "published_desc",
     "public_base": "https://www.ema.europa.eu/",
     "doc_type_labels": {"regulatory-procedural-guideline": N_("규제·절차 가이드라인"),
                         "scientific-guideline": N_("과학 가이드라인"),
                         "questions-and-answers": N_("질의응답(Q&A)")}},
    {"slug": "mhra", "short": N_("MHRA"), "file": "mhra.json", "unit": N_("건"), "kick": "UK · MHRA",
     "title": N_("MHRA GMP·GDP 가이던스"),
     # [정적 연도 제거 2026-08-12] 옛 문구는 "2019년 이후 갱신 없음"이라고 못박아 뒀다.
     # 외부 기관 상태를 정적으로 단정한 것이라, MHRA 가 새 통계를 내는 순간 조용히 거짓이
     # 된다(카탈로그는 매주 자동 갱신되는데 이 문장만 안 바뀐다). 경고는 유지하되 연도는
     # 아래 목록이 스스로 보여주게 넘긴다.
     "blurb": N_("영국 MHRA의 GMP·GDP 컴플라이언스 정보시트·실사 결함통계·가이던스 문서 목록."),
     "intro": N_("영국 의약품·의료제품규제청(MHRA)이 공개한 GMP·GDP 관련 문서를 정보시트·실사 결함통계·가이던스로 나누어 정리했습니다. 컴플라이언스 매니지먼트(Compliance Management)·규제조치(Regulatory Action) 절차를 설명하는 정보시트, 실사에서 반복 확인되는 결함 유형을 다룬 GMP 실사 결함통계, 실사 대응·분산형 제조 등 개별 주제를 다루는 가이던스·공지 문서를 포함합니다. GMP 실사 결함통계 시리즈는 발행 간격이 길어 목록의 최신 자료가 몇 해 전일 수 있습니다 — 아래 각 문서의 발행 연도를 확인하시고, 오래된 통계를 현재 실사 경향으로 그대로 참고하지 마세요. 법적 효력과 최신본은 반드시 공식 원문에서 확인하세요."),
     "desc": N_("MHRA(영국) GMP·GDP 컴플라이언스 정보시트·실사 결함통계·가이던스 문서 목록 — 제목·유형·공식 원문 링크."),
     "doc_type_labels": {"information-sheet": N_("정보시트"), "gmp-deficiency-statistics": N_("GMP 실사 결함통계"),
                         "detailed_guide": N_("가이던스"), "notice": N_("공지"),
                         "transparency": N_("투명성 공개"), "guidance": N_("가이던스 자료")}},
    {"slug": "health-canada", "short": N_("Health Canada"), "file": "health_canada.json", "unit": N_("건"),
     "kick": "Health Canada · GMP",
     "title": N_("Health Canada GMP 가이드"),
     "blurb": N_("캐나다 보건부(Health Canada)의 GMP 가이드(GUI 시리즈) 문서 목록."),
     "intro": N_("캐나다 보건부(Health Canada)가 공개한 GMP 가이드(GUI 시리즈) 문서를 발행일 순으로 정리했습니다. 의약품 GMP 실사와 시설 허가(Establishment Licence) 운영의 기준이 되는 문서들입니다. 법적 효력과 최신본은 반드시 공식 원문에서 확인하세요."),
     "desc": N_("Health Canada GMP 가이드(GUI 시리즈) 문서 목록 — 코드·발행일·공식 원문 링크."),
     "sort": "published_desc",
     "public_base": "https://www.canada.ca/en/health-canada.html",
     "doc_type_labels": {"guidance": N_("가이던스")}},
    {"slug": "pmda", "short": N_("PMDA"), "file": "pmda.json", "unit": N_("건"),
     "kick": "PMDA · Inspection Cases",
     "title": N_("PMDA 실사 지적사례 (ORANGE Letter)"),
     "blurb": N_("일본 PMDA가 공개한 GMP 실사 지적사례(ORANGE Letter) 영문판과 GMP/GCTP 연차보고서 목록."),
     "intro": N_("일본 의약품의료기기종합기구(PMDA)가 공개한 GMP 실사 지적사례(ORANGE Letter)의 영문판과 GMP/GCTP 연차보고서를 정리했습니다. ORANGE Letter는 특정 업체가 아니라 실사에서 반복 확인되는 결함 유형(기록 부적정·CAPA 미흡·무균 환경모니터링 등)의 배경·위험·점검 포인트를 익명 케이스로 설명하는 자료입니다. 각 문서의 공식 원문 PDF로 바로 연결됩니다. 영문판은 일본어 원문 대비 시차가 있을 수 있으며, 최신 현황은 공식 원문에서 확인하세요."),
     "desc": N_("일본 PMDA GMP 실사 지적사례(ORANGE Letter) 영문판·GMP/GCTP 연차보고서 목록 — 제목·유형·공식 원문 PDF 링크."),
     "public_base": "https://www.pmda.go.jp/english/review-services/gmp-qms-gctp/0007.html",
     "groups_by_doc_type": [
         {"doc_type": "inspection-observation", "label": N_("실사 지적사례"), "label_en": "Inspection Cases"},
         {"doc_type": "annual-report", "label": N_("연차보고서"), "label_en": "Annual Reports"},
     ],
     "doc_type_labels": {"inspection-observation": N_("실사 지적사례"), "annual-report": N_("연차보고서")}},
]


# ── [자료실 가이드라인 2026-12-16] 판 상태·분야·관련 용어/조항 — 카탈로그 밖 덧붙임 파일 ──
# 카탈로그 파일(web/data/library/*.json)은 주간 자동 갱신(library_staging_build)이 허용
# 필드(CATALOG_FIELDS)만 받는다 — 거기에 새 필드를 넣으면 갱신이 예외로 멈춘다. 그래서
# 사람이 정한 해설층(상태·대체 관계·분야·연결)은 이 파일 하나에 `<source>:<id>` 키로 둔다.
#   status        current(현행) | draft(초안·의견수렴) | superseded(다른 판으로 대체) | withdrawn(폐지).
#                 모든 항목에 적는다(없으면 CI 실패). 현행은 칩 없음, 대체·폐지는 회색.
#   checked       마지막 확인일 — 주간 최신성 점검(library_currency_check.py)이 갱신. 45일 넘으면 CI 실패.
#   page_url      기관의 문서 안내 페이지(ICH 가이드라인 페이지 등). 있으면 제목 링크가 이리로 간다.
#   basis         기관 페이지 표시보다 앞선 대체 근거 문장(공식 문서 인용).
#   superseded_by 같은 파일 키 형식(`ich:ich-...`) — 같은 카탈로그 안의 현행판.
#   topics        분야 태그(LIBRARY_TOPIC_LABELS 의 키만).
#   glossary      용어 카드 id(/glossary/<id>/). 지금 용어사전에 없는 id 는 조용히 빠진다.
#   clauses       조항 원문 문서 경로(clauses/<기관>/<문서>/). 그 언어 트리에 없는 경로는 빠진다
#                 (영문 트리는 식약처 고시 원문을 싣지 않는다).
# 키·어휘·대상 존재는 테스트(test_library_guideline_meta)가 지킨다.
LIBRARY_META_FILE = WEB_DIR / "data" / "library_guideline_meta.json"
# 현행(current)은 칩 없이 둔다. 대체됨·폐지는 목록에서 회색으로 내린다(지난 판이 최신처럼 보이지 않게).
LIBRARY_STATUS_LABELS = {"superseded": N_("대체됨"), "draft": N_("초안·의견수렴"), "withdrawn": N_("폐지")}
LIBRARY_INACTIVE_STATUSES = ("superseded", "withdrawn")
LIBRARY_TOPIC_LABELS = {
    "gmp-general": N_("GMP 일반"), "pqs": N_("품질 시스템"), "qrm": N_("품질위험관리"),
    "validation": N_("밸리데이션"), "data-integrity": N_("데이터 완전성"),
    "computerised": N_("컴퓨터화 시스템"), "sterile": N_("무균"), "stability": N_("안정성"),
    "impurities": N_("불순물"), "specifications": N_("규격"), "analytical": N_("분석법"),
    "api": N_("원료의약품"), "biologics": N_("바이오의약품"), "lifecycle": N_("변경관리"),
    "deviation-oos": N_("일탈·OOS"), "contamination": N_("교차오염"), "outsourcing": N_("위탁"),
    "distribution": N_("유통"), "inspection": N_("실사"), "continuous-mfg": N_("연속 제조"),
    "clinical-supply": N_("임상시험용 의약품"), "packaging": N_("포장·용기"),
    "development": N_("제품 개발"),
}


def load_library_meta(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """덧붙임 파일의 items(키 → 값). 파일이 없으면 빈 dict — 카탈로그는 종전과 바이트 동일."""
    path = path or LIBRARY_META_FILE
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") or {}
    return {str(k): v for k, v in items.items() if isinstance(v, dict)}


def _library_link_targets(lang: str) -> tuple[dict[str, str], dict[str, str]]:
    """(용어 id → 표시 이름, 조항 문서 경로 → 문서 코드) — 그 언어 트리에 실제로 있는 것만."""
    terms = load_glossary() or []
    names: dict[str, str] = {}
    for t in terms:
        tid = str(t.get("id") or "")
        if not tid:
            continue
        ko, en = t.get("term_ko") or "", t.get("term_en") or ""
        names[tid] = (en or ko) if lang != DEFAULT_LANG else (ko or en)
    try:
        view = clause_text_page.build(clause_text_page.for_lang(clause_text_page.load_sources(), lang))
        paths = {d["path"]: d["code"] for sv in view["sources"] for d in sv["docs"]}
    except Exception:  # noqa: BLE001 — 조항 원문이 없는 빌드(테스트 픽스처)는 연결 없이 렌더
        paths = {}
    return names, paths


def library_edition(title_en: str, pdf_url: str) -> str:
    """자료실 항목의 개정 번호("R5"). 제목의 (Rn)이 먼저, 없으면 PDF 파일 이름의 마지막 Rn. 없으면 빈 문자열."""
    revs = (re.findall(r"\((R\d+)\)", title_en or "")
            or re.findall(r"R\d+(?!\d)", (pdf_url or "").rsplit("/", 1)[-1]))
    return revs[-1] if revs else ""


def _apply_library_meta(source: str, items: list[dict[str, Any]], meta: dict[str, dict[str, Any]],
                        targets: tuple[dict[str, str], dict[str, str]], tr: Translator) -> None:
    """항목 뷰에 상태·분야·관련 링크를 싣는다(뷰만 — 데이터 무수정). 없으면 빈 값."""
    names, paths = targets
    by_id = {it["id"]: it for it in items}
    for it in items:
        m = meta.get(f"{source}:{it['id']}") or {}
        status = m.get("status") or ""
        it["status"] = status if status in LIBRARY_STATUS_LABELS else ""
        it["status_label"] = tr(LIBRARY_STATUS_LABELS[status]) if it["status"] else ""
        it["inactive"] = status in LIBRARY_INACTIVE_STATUSES
        # 마지막 확인일 — 주간 최신성 점검(library_currency_check.py)이 공식 출처와 대조해 갱신한다.
        checked = str(m.get("checked") or "")
        it["checked"] = checked if re.fullmatch(r"\d{4}-\d{2}-\d{2}", checked) else ""
        # 기관의 문서 안내 페이지(늘 최신판을 가리킨다). 있으면 제목이 판 고정 PDF 대신 이리로 간다.
        it["page_url"] = _safe_url(str(m.get("page_url") or ""))
        # 국문본의 판(ko_edition, 국문본 제목에서 확인한 값)이 이 항목의 판과 다르면 그 사실만 붙인다.
        it["ko_older"] = ""
        if it["ko_url"] and "ko_edition" in m:
            now = library_edition(it["title_en"], it["pdf_url"])
            if m["ko_edition"] != now:
                it["ko_older"] = f"{tr('이전 판')} {m['ko_edition']}".strip()
        it["topics"] = [tr(LIBRARY_TOPIC_LABELS[t]) for t in (m.get("topics") or [])
                        if t in LIBRARY_TOPIC_LABELS]
        repl = None
        sb = str(m.get("superseded_by") or "")
        if sb.startswith(f"{source}:"):
            target = by_id.get(sb.split(":", 1)[1])
            if target:
                # ICH 토픽 행의 code 는 토픽 묶음("Q3A-Q3E")일 수 있어 대체 문서 이름으로 쓰면 틀린다 —
                # 영문 제목 첫 토큰(현행 문서 번호, 예: "Q1")을 쓴다.
                en_title = target["sub"] or target["title"]
                label = (en_title.split()[0] if source == "ich" and en_title
                         else target["code"] or target["title"])
                target_meta = meta.get(sb) or {}
                repl = {"label": label,
                        "url": (_safe_url(str(target_meta.get("page_url") or ""))
                                or target["official_url"] or target["pdf_url"])}
        it["superseded_by"] = repl
        it["glossary_links"] = [{"href": f"glossary/{g}/", "label": names[g]}
                                for g in (m.get("glossary") or []) if g in names]
        it["clause_links"] = [{"href": c, "label": paths[c]}
                              for c in (m.get("clauses") or []) if c in paths]


def _library_item_view(it: dict[str, Any], lang: str = DEFAULT_LANG,
                       as_of: str = "") -> dict[str, Any]:
    """카탈로그 항목 → 공통 항목 뷰 — 스키마 v2(값 무변형 통과).

    표시 제목은 한국어 우선: title_ko 가 있으면 주 제목, title_en 은 병기 줄(sub)로
    내린다(한국어 사이트 — MFDS/ICH 병기). 선택 필드(code·doc_type·published_date·
    ko_url·pdf_url)는 있으면 표시, 없으면 빈 문자열 → 템플릿이 조용히 생략. 날짜는
    **발행일(published_date)만** 노출 — 수집일 등 내부 운영 개념은 사용자 표기 금지
    (품질 기준 2026-07-18)."""
    title_en = it.get("title_en") or it.get("title") or ""
    title_ko = it.get("title_ko") or ""
    # [다국어 3단계] 표시 제목은 **읽는 사람의 언어를 먼저** 고른다 — 한국어판은 title_ko,
    # 영어판은 title_en, 없으면 있는 쪽으로 떨어지고 병기 줄(sub)은 반대편이 된다.
    #   ★영문 제목이 없는 항목(실측: 식약처 99건 중 40건, 나머지 10개 카탈로그는 100% 보유)은
    #     영어판에서도 한국어 제목 그대로다. 그 문서의 **실제 이름**이 한국어이기 때문이고,
    #     여기서 지어낸 영어 제목을 붙이면 원문에 없는 이름을 만드는 것이다(무변형 규율).
    if lang != DEFAULT_LANG:
        # ★영어판에는 한국어 제목을 병기하지 않는다 — 한국어판의 병기는 영문 원제를
        #   확인시켜 주는 장치인데, 그 반대는 영어 독자에게 읽을 수 없는 줄을 하나 더
        #   얹을 뿐이다. 영문 제목이 없으면 한국어 제목 하나만 남는다(그 문서의 실제 이름).
        primary, secondary = (title_en or title_ko), ""
    else:
        primary, secondary = (title_ko or title_en), (title_en if title_ko else "")
    return {
        # id 는 화면에 쓰지 않는다 — 변경이력(library_updates.json)이 id 만 저장하고
        # 제목·링크는 렌더 시점에 이 뷰에서 join 하므로 조인 키로만 싣는다.
        "id": it.get("id") or "",
        "title": primary,
        "sub": secondary,
        "title_en": title_en,
        "code": it.get("code") or "",
        "doc_type": it.get("doc_type") or "",
        "published_date": it.get("published_date") or "",
        # 기준일보다 뒤면 그건 발행일이 아니라 **시행 예정일**이다(위 library_as_of 참조).
        "published_is_future": _is_future_date(it.get("published_date") or "", as_of),
        "official_url": _safe_url(it.get("official_url") or ""),
        "ko_url": _safe_url(it.get("ko_url") or ""),
        "pdf_url": _safe_url(it.get("pdf_url") or ""),
    }


def _catalog_view(entry: dict[str, Any], raw: dict[str, Any],
                  tr: Translator = _KO, as_of: str = "",
                  meta: dict[str, dict[str, Any]] | None = None,
                  targets: tuple[dict[str, str], dict[str, str]] | None = None) -> dict[str, Any]:
    """카탈로그 raw(v2 평면 items[]) → 공통 템플릿 뷰모델(결정론 — 데이터 파생, 창작 0).

    [다국어 2단계] registry 의 화면 카피(title·blurb·intro·desc·unit·short·link_label·
    그룹 라벨·doc_type 라벨)는 여기서 `tr` 을 거쳐 뷰에 실린다 — 템플릿은 뷰 값을 그대로
    찍으므로 언어를 모른다. 데이터 값(항목 제목·URL)은 무변형.

    - sort="published_desc": 발행일 내림차순 뷰 정렬(값 무수정 — 표시 순서만). 무날짜
      항목은 뒤로, 동일 날짜는 데이터 순 유지(안정 정렬).
    - groups_by_url: official_url 부분일치로 계열 그룹핑(ICH Q/M — 결정론 파생). 그룹
      공식 링크 = 그룹 내 공유 URL. 매칭 실패 항목은 무라벨 그룹으로 뒤에 둔다.
    - Tier/QA·수집일 등 내부 운영 필드는 뷰에 올리지 않는다(사용자 노출 금지)."""
    items = [_library_item_view(it, tr.lang, as_of) for it in raw.get("items", [])]
    _apply_library_meta(entry["file"].rsplit(".", 1)[0], items, meta or {},
                        targets or ({}, {}), tr)
    labels = entry.get("doc_type_labels") or {}
    if entry.get("sort") == "published_desc":
        items = sorted(items, key=lambda it: it["published_date"], reverse=True)
    groups: list[dict[str, Any]] = []
    if entry.get("groups_by_url"):
        rest = list(items)
        for spec in entry["groups_by_url"]:
            matched = [it for it in rest if spec["contains"] in it["official_url"]]
            rest = [it for it in rest if it not in matched]
            groups.append({
                "badge": spec.get("badge", ""),
                "label": tr(spec.get("label", "")),
                "label_en": spec.get("label_en", ""),
                "blurb": tr(spec.get("blurb", "")),
                "official_url": matched[0]["official_url"] if matched else "",
                "items": matched,
            })
        if rest:
            groups.append({"badge": "", "label": "", "label_en": "", "blurb": "",
                           "official_url": "", "items": rest})
    elif entry.get("groups_by_doc_type"):
        # doc_type(원 slug) 기준 계열 그룹핑 — URL 로 안 갈리는 카탈로그(PMDA 실사사례/연차보고서)용.
        # 라벨 치환 전 slug 로 매칭하므로 이 블록은 반드시 아래 doc_type 라벨 치환보다 앞에 온다.
        rest = list(items)
        for spec in entry["groups_by_doc_type"]:
            matched = [it for it in rest if it["doc_type"] == spec["doc_type"]]
            rest = [it for it in rest if it not in matched]
            groups.append({
                "badge": spec.get("badge", ""),
                "label": tr(spec.get("label", "")),
                "label_en": spec.get("label_en", ""),
                "blurb": tr(spec.get("blurb", "")),
                "official_url": "",
                "items": matched,
            })
        if rest:
            groups.append({"badge": "", "label": "", "label_en": "", "blurb": "",
                           "official_url": "", "items": rest})
    else:
        groups.append({"badge": "", "label": "", "label_en": "", "blurb": "",
                       "official_url": "", "items": items})
    # doc_type 표시 라벨은 그룹핑(원 slug 매칭) 이후 적용 — groups_by_doc_type 가 slug 로 나뉘도록.
    for it in items:
        mapped = labels.get(it["doc_type"])
        it["doc_type"] = tr(mapped) if mapped is not None else it["doc_type"]
    dates = [it["published_date"] for it in items if it["published_date"]]
    meta = raw.get("meta", {})
    return {
        "slug": entry["slug"], "unit": tr(entry["unit"]), "kick": entry["kick"],
        # source = 카탈로그 파일 stem — 수집기 LIBRARY_SOURCE·변경이력 키와 같은 값.
        "source": entry["file"].rsplit(".", 1)[0], "short": tr(entry.get("short", "")),
        "items_by_id": {it["id"]: it for it in items},
        "intro": tr(entry["intro"]), "blurb": tr(entry["blurb"]), "desc": tr(entry["desc"]),
        "title": tr(entry["title"]) if entry.get("title") else meta.get("title", ""),
        "note": meta.get("note", ""),
        "public_base": _safe_url(entry.get("public_base") or meta.get("public_base", "")),
        "link_label": tr(entry.get("link_label", "")),
        "count": len(items),
        # [다국어 3단계] 공식 영문 제목이 없는 항목 수 — 영어판이 "왜 한국어 제목이 보이는지"
        # 를 밝히는 데만 쓴다(실측: 식약처 99건 중 40건, 나머지 카탈로그는 0).
        "ko_only_titles": sum(1 for it in raw.get("items", [])
                              if not (it.get("title_en") or it.get("title") or "").strip()),
        "latest_published": max(dates) if dates else "",
        # 최신 날짜가 기준일보다 뒤면 그 카탈로그의 최신본은 **아직 시행 전**이다.
        "latest_is_future": _is_future_date(max(dates) if dates else "", as_of),
        "grouped": bool(entry.get("groups_by_url") or entry.get("groups_by_doc_type")),
        "groups": groups,
    }


# ── [시행 예정 2026-09-06] 미래 날짜를 "발행"이라 부르지 않는다 ────────────────
# 원천이 **시행 예정일**을 발행일 자리에 싣는 경우가 있다(실측: picscheme.org 발간물 표의
# `PI 006-4`(docview/11277) 날짜 속성 = 2026-10-01, 오늘 이후). 값은 원천 그대로가 맞고
# 고칠 것이 아니다 — 틀린 것은 **라벨**이다. 아직 오지 않은 날짜에 "발행"이라고 적으면
# 이미 나온 문서로 읽힌다.
#
# ★기준일은 `date.today()` 가 **아니라** 커밋 데이터에서 온다. 이 렌더러의 2번 불변식이
#   결정론(같은 입력 JSON → 바이트 동일 HTML)이라 오늘 날짜를 끌어오면 매일 산출이
#   흔들리고 골든 대조가 무의미해진다. 그래서 "자료실이 원천을 마지막으로 확인한 날"
#   (`library_updates.json` 최신 이력)을 기준으로 삼는다 — 의미도 이쪽이 맞다:
#   우리가 아는 한 아직 시행되지 않았다는 뜻이지, 지금 이 순간의 시각이 아니다.
# ★기준일을 못 구하면 **아무것도 표시하지 않는다**(빈 문자열). 기준 없이 "미래"를 말할
#   수 없기 때문이다. 그 상태를 침묵으로 두지 않도록 테스트가 기준일 해석을 따로 본다.
def library_as_of(updates_file: Path | None = None) -> str:
    """자료실 데이터의 기준일(YYYY-MM-DD) — 최근 변경 이력의 날짜. 없으면 빈 문자열."""
    entries = load_library_update_entries(updates_file)
    for e in entries:
        d = str(e.get("date") or "").strip()
        if len(d) == 10 and d[4] == "-" and d[7] == "-":
            return d
    return ""


def _is_future_date(value: str, as_of: str) -> bool:
    """`value` 가 기준일보다 뒤인가. 둘 다 `YYYY-MM-DD` 라 문자열 비교로 충분하다."""
    return bool(as_of) and len(value) == 10 and value > as_of


def load_library(library_dir: Path = LIBRARY_DIR,
                 tr: Translator = _KO, as_of: str | None = None) -> list[dict[str, Any]]:
    """[자료실] registry 순서대로 커밋 데이터를 로드해 공통 뷰 리스트로 반환 — 결정론
    (파일 byte 파생, 네트워크 0). 파일 부재 카탈로그는 조용히 건너뛴다(허브는 존재분만).

    `as_of` 는 "시행 예정" 판정 기준일이다. None 이면 커밋 데이터에서 스스로 구한다
    (`library_as_of`) — 호출부마다 다른 기준을 쓰면 같은 문서가 화면마다 달라진다."""
    resolved = library_as_of() if as_of is None else as_of
    meta = load_library_meta()
    targets = _library_link_targets(tr.lang) if meta else ({}, {})
    views = []
    for entry in LIBRARY_REGISTRY:
        p = library_dir / entry["file"]
        if p.is_file():
            views.append(_catalog_view(entry, json.loads(p.read_text(encoding="utf-8")),
                                       tr, resolved, meta, targets))
    return views


# ── [자료실] 최근 변경 알림 — 주간 자동 갱신이 무엇을 바꿨는지 ────────────────
# 데이터(web/data/library_updates.json)는 **id 와 개수만** 갖는다(library_updates.py).
# 표시 제목·링크는 여기서 라이브 카탈로그 뷰와 join 한다 — 카탈로그가 표시 카피의
# 단일 출처라는 규칙을 지키기 위해서다. 이미 사라진 id 는 조용히 건너뛴다(이력이
# 없는 문서를 지어내지 않는다). 표시 상한을 넘기면 "외 N건"으로 정직하게 남긴다.
LIBRARY_UPDATE_ITEM_CAP = 12       # 자료실 허브 — 한 화면에 남는 분량
# 모아보기 스트립은 검색·필터 위에 오는 부차 정보 — 제목 인라인 한 줄을 넘기지 않는 값.
LIBRARY_UPDATE_ITEM_CAP_COMPACT = 3


def _update_row_keeps_korean_title(row: dict[str, Any], lang: str) -> bool:
    """이 제목 줄이 그 언어 화면에 **한국어 원제로** 실리는가(고지 대상인가).

    판정은 **값**으로 한다(문서 제목에 한글이 남았는가) — 소스 이름으로 가르면 지금은
    맞아도 낡는다(README 불변식 #8 과 같은 규율). 자료실 항목의 `title_en` 은 있어도
    값이 한국어인 경우가 있다(실측 2026-09-05: 최근 자료실 갱신 이력 7건이 전부 식약처
    문서이고, 그 `title_en` 은 문서의 실제 이름인 한국어 그대로다).

    ★[2026-09-05 판단 뒤집음] 종전에는 그런 줄을 **싣지 않고 개수로만** 남겼다. 정직했지만
      실측에서 영어 스트립이 "MFDS 2 items · and 2 more" 만 되어 **실린 항목이 0** 이었다.
      이 저장소가 같은 상황에서 이미 두 번 내린 판단은 반대다 — 용어사전의 출처 이름과
      자료실 카탈로그의 원제는 **한국어 그대로 보이고 화면이 이유를 밝힌다**. 옮기면
      존재하지 않는 문서를 가리키게 되므로 이름은 그대로 두고, 감추는 대신 밝힌다.
      그래야 영어 독자가 그 문서를 실제로 찾을 수 있다.
    한국어 트리는 항상 거짓이라 고지가 뜨지 않는다(바이트 불변)."""
    if lang == DEFAULT_LANG:
        return False
    return bool(_HANGUL_RE.search(row.get("title") or ""))


def _library_update_view(
    entry: dict[str, Any], catalogs: list[dict[str, Any]], *, cap: int,
    lang: str = DEFAULT_LANG,
) -> dict[str, Any] | None:
    """이력 항목 1건 + 카탈로그 뷰 → 표시 뷰모델(결정론 — 데이터 파생, 창작 0).

    카탈로그 순서는 registry 순서를 따른다(사이트 전역 일관). 신규를 변경보다 앞에
    두고, 그 안에서는 카탈로그의 표시 순서를 그대로 쓴다.

    표시 상한(cap)은 **카탈로그마다 한 건씩 돌아가며** 배분한다. 앞선 카탈로그가 상한을
    통째로 먹으면 "FDA 3건 · EMA 3건 · PMDA 1건"이라 써놓고 제목은 FDA 것만 보이는
    화면이 된다(2026-07-25 실측) — 좁은 스트립일수록 소스가 고르게 보여야 한다."""
    collected: list[dict[str, Any]] = []
    new_total = changed_total = removed_total = 0
    for view in catalogs:                       # registry 순서 유지
        detail = (entry.get("sources") or {}).get(view["source"])
        if not detail:
            continue
        # 개수는 **카탈로그에서 실제로 해소된 항목**만 센다. 이력의 id 가 지금 카탈로그에
        # 없으면(뒤이은 큐레이션으로 정리된 항목 등) 링크를 만들 수 없는데, 그런 id 까지
        # 세면 "신규 1건"이라 써놓고 목록은 비어 있는 화면이 된다 — 읽는 사람이 확인할 수
        # 있는 것만 센다.
        rows: list[dict[str, Any]] = []
        counted = {"신규": 0, "변경": 0}
        # state 는 데이터 값이자 화면 라벨이다(템플릿이 `_(it.state)` 로 찍는다) — N_ 로
        # 키를 등록만 하고 값은 그대로 둔다(개수 집계·CSS 분기가 이 값을 비교한다).
        for state, key in ((N_("신규"), "new_ids"), (N_("변경"), "changed_ids")):
            for item_id in sorted(set(detail.get(key) or [])):
                item = view["items_by_id"].get(item_id)
                if not item:
                    continue
                counted[state] += 1
                rows.append({"title": item["title"], "sub": item["sub"],
                             "url": item["official_url"], "state": state})
        new_count, changed_count = counted["신규"], counted["변경"]
        # 내려간 항목은 카탈로그에 없어 링크가 없다 — 개수만 정직하게 남긴다.
        removed_count = len(set(detail.get("removed_ids") or []))
        if not (new_count or changed_count or removed_count):
            continue
        new_total += new_count
        changed_total += changed_count
        removed_total += removed_count
        collected.append({
            "view": view, "rows": rows, "truncated": bool(detail.get("truncated")),
            # 제목 줄은 언어와 무관하게 **전부** 후보다(상한만 자른다). 한국어 원제로
            # 실리는 줄은 아래에서 세어 화면이 그 사실을 밝힌다.
            "shown": rows,
            "new_count": new_count, "changed_count": changed_count,
            "removed_count": removed_count,
        })
    if not collected:
        return None

    # 라운드로빈 배분 — 한 바퀴에 카탈로그당 한 건씩, 상한이 차거나 더 줄 게 없을 때까지.
    quota = [0] * len(collected)
    remaining = cap
    while remaining > 0 and any(quota[i] < len(c["shown"])
                                for i, c in enumerate(collected)):
        for index, entry_rows in enumerate(collected):
            if remaining <= 0:
                break
            if quota[index] < len(entry_rows["shown"]):
                quota[index] += 1
                remaining -= 1

    sources: list[dict[str, Any]] = []
    for index, collected_source in enumerate(collected):
        view, rows = collected_source["view"], collected_source["rows"]
        new_count = collected_source["new_count"]
        changed_count = collected_source["changed_count"]
        removed_count = collected_source["removed_count"]
        sources.append({
            "slug": view["slug"], "short": view["short"], "title": view["title"],
            "new_count": new_count, "changed_count": changed_count,
            "removed_count": removed_count,
            "change_count": new_count + changed_count,
            "items": collected_source["shown"][:quota[index]],
            # 못 보여준 건수 = **해소된 전체** - 실제로 보인 것. 제목을 못 싣는 줄도
            # 여기 들어가므로 "외 N건"이 조용히 줄지 않는다(조용한 절삭 금지).
            "hidden_count": len(rows) - quota[index],
            # truncated = 이력 저장 단계에서 id 자체가 잘린 경우(표시 상한과 별개).
            "truncated": collected_source["truncated"],
        })
    return {
        "date": entry.get("date", ""),
        "sources": sources,
        "new_count": new_total, "changed_count": changed_total,
        "removed_count": removed_total,
        "change_count": new_total + changed_total,
        "catalog_count": len(sources),
        # 표시 상한에 걸려 못 보여준 건수 — "외 N건"으로 반드시 드러낸다(조용한 절삭 금지).
        "hidden_count": sum(s["hidden_count"] for s in sources),
        # 화면에 **실제로 실린** 줄 중 한국어 원제인 것의 수. 실린 것만 센다 — 독자가
        # 눈으로 보는 것에 대한 설명이지, 데이터에 그런 게 몇 개인지가 아니다.
        "ko_only_titles": sum(
            1 for src in sources for row in src["items"]
            if _update_row_keeps_korean_title(row, lang)),
    }


def load_library_update_entries(updates_file: Path | None = None) -> list[dict[str, Any]]:
    """변경 이력 항목을 최신 우선으로 반환(파일 없으면 빈 리스트).

    기본 경로는 **호출 시점에** 모듈 전역에서 읽는다(기본인자로 묶으면 정의 시점 값이
    박혀 테스트의 모듈 속성 monkeypatch 가 반영되지 않는다)."""
    updates_file = updates_file or LIBRARY_UPDATES_FILE
    entries: list[dict[str, Any]] = []
    if updates_file.is_file():
        payload = json.loads(updates_file.read_text(encoding="utf-8"))
        entries = [e for e in (payload.get("entries") or []) if isinstance(e, dict)]
    entries.sort(key=lambda e: str(e.get("date") or ""), reverse=True)
    return entries


def build_library_update_view(
    entry: dict[str, Any] | None, catalogs: list[dict[str, Any]], *, cap: int,
    lang: str = DEFAULT_LANG,
) -> dict[str, Any] | None:
    """이력 항목 1건 → 표시 뷰(공개 진입점). **표시 상한은 부르는 쪽(채널)이 정한다** —
    자료실 허브·모아보기 스트립·뉴스레터가 각자 다른 분량을 싣기 때문이다.

    `catalogs` 는 **그 언어로 읽은 카탈로그 뷰**를 받는다(제목이 `title_en` 에서 나온다).
    `lang` 은 한국어 원제로 실리는 줄을 세는 데만 쓴다(`_update_row_keeps_korean_title`)."""
    return _library_update_view(entry, catalogs, cap=cap, lang=lang) if entry else None


def load_library_updates(
    catalogs: list[dict[str, Any]], updates_file: Path | None = None,
    lang: str = DEFAULT_LANG,
) -> dict[str, Any]:
    """최근 자료실 변경 1건을 두 화면(자료실 허브·모아보기)용 뷰로 반환.

    반환 dict 는 항상 존재한다 — 이력이 없거나(첫 가동 전) 최근 변경이 0이면
    latest/compact 가 None 이고, 템플릿은 "최근 변경 없음"으로 정직하게 표시한다."""
    entries = load_library_update_entries(updates_file)
    latest = entries[0] if entries else None
    return {
        "latest": build_library_update_view(latest, catalogs, lang=lang,
                                            cap=LIBRARY_UPDATE_ITEM_CAP),
        "compact": build_library_update_view(latest, catalogs, lang=lang,
                                             cap=LIBRARY_UPDATE_ITEM_CAP_COMPACT),
    }


# ── [브리프 자료실 스트립 2026-08-31] 주간 창(window) 안 변경만 모아 보여준다 ──────
# 배경: 위 load_library_updates() 는 "가장 최근 이력 1건"만 본다(자료실 허브·모아보기
# 전용 — 둘 다 "지금 화면"이라 최신 스냅샷이 맞다). 브리프 상세는 그 주에 발행된
# **과거 특정 주간**을 보여주는 페이지라 "지금 최신 이력"을 붙이면 주차와 이력 날짜가
# 어긋난다(예: 이번 주 브리프에 지난달 이력이 붙는 사고). 그래서 브리프는 자기 창
# (window)에 실제로 들어오는 이력만 모아야 한다 — 여러 주 전 이력을 뒤늦게 열람해도
# 그 브리프가 커버하던 기간의 자료실 변경만 보이게.
def build_library_update_window_view(
    entries: list[dict[str, Any]],
    catalogs: list[dict[str, Any]],
    window_start_iso: str,
    window_end_iso: str,
    *,
    cap: int = LIBRARY_UPDATE_ITEM_CAP_COMPACT,
    lang: str = DEFAULT_LANG,
) -> dict[str, Any] | None:
    """브리프 한 주 창(window_start_iso~window_end_iso, ISO 문자열 비교·양끝 포함) 안에
    든 자료실 변경 이력만 모아 표시 뷰로 반환한다. 창 안에 이력이 0건이면 None — 브리프
    독자가 "자료실 갱신 없음"을 빈 상자로 오인하지 않도록 아예 렌더하지 않는다(빈 상자 금지).

    entries 는 load_library_update_entries() 결과(날짜 내림차순 정렬 전제) 그대로 받는다
    — 이 함수 자신은 파일을 읽지 않는다(순수·결정론).

    창에 여러 이력이 걸리면(격주 이상 지난 브리프를 뒤늦게 열람하는 경우 등) 소스별로
    new_ids/changed_ids/removed_ids 를 등장 순서를 지키며 하나로 합치고(중복 제거),
    total_count 는 그 소스를 언급한 이력 중 가장 최근 값을 쓴다(entries 가 최신순이라
    먼저 만난 값을 그대로 두면 된다). 합성 date 는 창 안 최신 이력의 date. 합쳐진 뒤의
    실제 렌더(제목 해석·라벨·round-robin 배분·hidden_count)는 기존 `_library_update_view`
    에 그대로 맡긴다 — 그 로직을 여기서 다시 구현하지 않는다(단일 출처 유지)."""
    matched = [e for e in entries
               if window_start_iso <= str(e.get("date") or "") <= window_end_iso]
    if not matched:
        return None

    merged_sources: dict[str, dict[str, Any]] = {}
    for e in matched:                                  # matched 도 최신 우선(entries 순서 상속)
        for src, detail in (e.get("sources") or {}).items():
            if not isinstance(detail, dict):
                continue
            slot = merged_sources.setdefault(src, {
                "new_ids": [], "changed_ids": [], "removed_ids": [],
                "total_count": detail.get("total_count", 0),   # 이 소스를 처음 만난(=가장 최신) 값 고정
            })
            for key in ("new_ids", "changed_ids", "removed_ids"):
                seen = set(slot[key])
                for item_id in (detail.get(key) or []):
                    if item_id not in seen:
                        slot[key].append(item_id)
                        seen.add(item_id)

    merged_entry = {"date": matched[0].get("date", ""), "sources": merged_sources}
    return _library_update_view(merged_entry, catalogs, cap=cap, lang=lang)


def _parse_brief_window(window: str) -> tuple[str, str] | None:
    """브리프 표시용 window 문자열("2026-08-24 ~ 2026-08-31")에서 ISO 날짜 두 개를 뽑아
    (start, end) 로 반환한다. 정확히 두 개를 못 뽑으면(형식이 깨졌거나 비어 있으면) None
    — 호출부는 조용히 스트립을 생략한다(깨진 표시보다 안 보이는 게 낫다)."""
    found = re.findall(r"\d{4}-\d{2}-\d{2}", window or "")
    if len(found) != 2:
        return None
    return found[0], found[1]


# ── [이용안내] 제한 마크다운 서브셋 → 결정론 HTML ──────────────────────────────
# guide_content.md 는 정확히 다음 서브셋만 쓴다(콘텐츠 실측): # / ## / ### 헤딩,
# `- ` 순서없는 목록, `N. ` 순서있는 목록, `**굵게**`, 인라인 `` `코드` ``, 그 외는 문단.
# 링크/이미지/표/인용/코드블록 0. 외부 md 라이브러리 없이 이 서브셋만 순수·결정론 변환한다
# (같은 입력 → byte 동일). 텍스트는 markupsafe 로 먼저 escape → 제한된 인라인 마커만 태그로
# 승격하므로 autoescape 계약(<,>,&,",' 무해화)을 그대로 유지한다(XSS·브레이크아웃 방어선).
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_MD_CODE_RE = re.compile(r"`([^`]+)`")
_MD_OL_RE = re.compile(r"^\d+\. ")


def _md_inline(text: str) -> str:
    """인라인 마크다운(`code` → <code>, **bold** → <strong>) 변환.

    입력 텍스트를 먼저 escape(원문에 <,>,& 등이 있어도 무해화)한 뒤, 이스케이프가 손대지
    않는 마커(`·*)만 태그로 치환한다. code 를 먼저 처리해 코드 내부의 * 가 굵게로 오인되지
    않게 한다(콘텐츠엔 그런 중첩이 없지만 방어적). 순수·결정론."""
    esc = str(_escape(text))
    esc = _MD_CODE_RE.sub(lambda m: f"<code>{m.group(1)}</code>", esc)
    esc = _MD_BOLD_RE.sub(lambda m: f"<strong>{m.group(1)}</strong>", esc)
    return esc


def render_guide_html(md_text: str, *,
                      keep_line_breaks: bool = False,
                      ) -> tuple[str, list[dict[str, str]], Markup]:
    """제한 md 서브셋 → (페이지 제목, h2 목차, 본문 HTML). 순수·결정론(같은 입력 → byte 동일).

    최상위 `# ` 헤딩은 페이지 제목으로 빼고 본문에는 넣지 않는다(템플릿 page-head 가 렌더).
    `## ` 헤딩은 등장 순서 기반 안정 앵커(id="sec-N")를 부여하고 목차 리스트
    [{id, title(마커 제거 평문)}] 로도 반환한다 — 템플릿 상단 목차가 소비(결정론 파생).
    반환 본문은 Markup 이라 Jinja autoescape 가 다시 이스케이프하지 않는다 — 단, 모든
    사용자 표시 텍스트는 _md_inline 이 이미 escape 했으므로 안전(제한 태그만 raw).

    ★`keep_line_breaks` — 문단 **안**의 원본 줄바꿈을 화면 줄바꿈으로 낸다(`<br>`).
      기본값(False)은 종전대로 한 칸으로 이어 붙이므로 이용안내는 바이트 불변이다.
      소개 페이지가 이걸 켠다: 어디서 줄을 나눌지는 문안을 쓰는 사람이 정하는 일이고,
      그러려면 **정본 파일의 줄이 곧 화면의 줄**이어야 한다. 줄 끝 두 칸 같은 눈에 안
      보이는 표식은 쓰지 않는다 — 이 변환기는 줄마다 rstrip 하므로 애초에 남지 않고,
      보이지 않는 문자에 의미를 싣는 규칙은 다음 사람이 반드시 지운다."""
    title = ""
    toc: list[dict[str, str]] = []
    blocks: list[str] = []
    para: list[str] = []

    def flush_para() -> None:
        if para:
            if keep_line_breaks:
                # `_md_inline` 은 **이미 escape 된 문자열**을 돌려준다 — `Markup.join` 으로
                # 이으면 그것을 한 번 더 escape 해 화면에 `&lt;` 가 그대로 보인다(테스트가
                # 잡았다). 아래 갈래와 같이 순수 str 로 잇고, `<p>` 조립도 같은 모양을 쓴다.
                body = "<br>".join(_md_inline(ln) for ln in para)
            else:
                body = _md_inline(" ".join(para))
            blocks.append(f"<p>{body}</p>")
            para.clear()

    lines = md_text.split("\n")
    i, n = 0, len(lines)
    while i < n:
        line = lines[i].rstrip()
        if not line.strip():
            flush_para()
            i += 1
            continue
        if line.startswith("### "):
            flush_para()
            blocks.append(f"<h3>{_md_inline(line[4:])}</h3>")
            i += 1
        elif line.startswith("## "):
            flush_para()
            sec_id = f"sec-{len(toc) + 1}"
            plain = _MD_CODE_RE.sub(r"\1", _MD_BOLD_RE.sub(r"\1", line[3:])).strip()
            toc.append({"id": sec_id, "title": plain})
            blocks.append(f'<h2 id="{sec_id}">{_md_inline(line[3:])}</h2>')
            i += 1
        elif line.startswith("# "):
            flush_para()
            title = line[2:].strip()
            i += 1
        elif line.startswith("- "):
            flush_para()
            items = []
            while i < n and lines[i].rstrip().startswith("- "):
                items.append(f"<li>{_md_inline(lines[i].rstrip()[2:])}</li>")
                i += 1
            blocks.append("<ul>" + "".join(items) + "</ul>")
        elif _MD_OL_RE.match(line):
            flush_para()
            items = []
            while i < n and _MD_OL_RE.match(lines[i].rstrip()):
                items.append(f"<li>{_md_inline(_MD_OL_RE.sub('', lines[i].rstrip()))}</li>")
                i += 1
            blocks.append("<ol>" + "".join(items) + "</ol>")
        else:
            para.append(line.strip())
            i += 1
    flush_para()
    return title, toc, Markup("\n".join(blocks))


def load_guide(path: Path = GUIDE_FILE) -> str | None:
    """[이용안내] 본문 md 로드(파일 부재 시 None → 페이지 조용히 생략)."""
    return path.read_text(encoding="utf-8") if path.is_file() else None


def load_contact(path: Path = CONTACT_FILE) -> dict[str, str]:
    """[소개] 연락처 로드 — 비어 있지 않은 값만 남긴다(빈 값 = 그 링크 미출력).

    허용 키는 email 하나뿐이고 값은 문자열이어야 한다(LinkedIn 은 2026-10-11 사이트에서
    걷었다). 모르는 키·다른 형·모양이 아닌 값은 조용히 무시하지 않고 실패한다 — 운영자가
    오타를 낸 자리를 렌더가 숨기면 사이트에 잘못된 주소가 그대로 실린다.
    """
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) - {"email"}:
        raise ValueError(f"contact.json 은 email 키만 허용한다: {path}")
    out: dict[str, str] = {}
    for key, val in data.items():
        if not isinstance(val, str):
            raise ValueError(f"contact.json 값은 문자열이어야 한다: {key}={val!r}")
        val = val.strip()
        if not val:
            continue
        if key == "email" and ("@" not in val or any(c in val for c in " /<>\"'")):
            raise ValueError(f"email 모양이 아니다: {val!r}")
        out[key] = val
    return out


# [소개] 본문 md 가 템플릿 위젯을 부르는 자리 — `## 문의 및 정정 요청 {contact}` 처럼 제목 끝에
# 적는다. 링크·버튼은 md 서브셋이 표현할 수 없어(링크 문법 없음) 템플릿이 그리는데, 그리는
# **위치**까지 템플릿이 정하면 문안을 손보는 사람이 순서를 못 바꾼다. 슬롯은 섹션에 붙어
# 다니므로 md 에서 절을 옮기면 위젯도 함께 옮겨간다. 모르는 이름은 조용히 무시하지 않고
# 즉시 실패한다 — 오타 하나로 연락처가 통째로 사라지는 것이 가장 나쁜 결과다.
ABOUT_SLOTS: frozenset[str] = frozenset({"contact"})
_ABOUT_SLOT_RE = re.compile(r"\s*\{([a-z][a-z0-9-]*)\}\s*$")


def render_about_html(md_text: str) -> tuple[str, Markup, list[dict[str, Any]]]:
    """[소개] 제한 md 서브셋 → (제목, 리드 HTML, 블록 목록). 순수·결정론.

    이용안내 변환기(render_guide_html)를 그대로 쓰되 모양만 다르다 — 소개 페이지는 목차가
    달린 긴 문서가 아니라 **왼쪽 레이블 + 오른쪽 본문** 블록 몇 개다. 그래서 `## ` 단위로
    잘라 조각마다 변환한다(조각 안에는 `#`/`##` 가 없어 제목·목차가 비고 본문만 나온다).
    · `# ` 한 줄 = 페이지 제목(page-head h1)
    · 첫 `## ` 앞의 문단 = 리드(page-head 아래 문단)
    · `## ` 마다 {id: "sec-N", title, slot, body} — 레이블은 h2 평문, 본문은 변환된 HTML
    · 제목 끝의 `{slot}` 은 그 절에 붙는 템플릿 위젯 이름(ABOUT_SLOTS)이며 제목에서 뗀다
    """
    title = ""
    lead_lines: list[str] = []
    chunks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for raw in md_text.split("\n"):
        line = raw.rstrip()
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.startswith("## "):
            head = _MD_CODE_RE.sub(r"\1", _MD_BOLD_RE.sub(r"\1", line[3:])).strip()
            slot = ""
            m = _ABOUT_SLOT_RE.search(head)
            if m:
                slot = m.group(1)
                if slot not in ABOUT_SLOTS:
                    raise ValueError(
                        f"모르는 소개 슬롯: {{{slot}}} (허용: {sorted(ABOUT_SLOTS)}) — "
                        f"절 제목: {head!r}")
                head = head[:m.start()].strip()
            cur = {"id": f"sec-{len(chunks) + 1}", "title": head, "slot": slot, "lines": []}
            chunks.append(cur)
        elif cur is None:
            lead_lines.append(raw)
        else:
            cur["lines"].append(raw)
    _, _, lead = render_guide_html("\n".join(lead_lines), keep_line_breaks=True)
    sections = []
    for c in chunks:
        _, _, body = render_guide_html("\n".join(c["lines"]), keep_line_breaks=True)
        sections.append({"id": c["id"], "title": c["title"], "slot": c["slot"], "body": body})
    return title, lead, sections


# ── [용어사전] 초성 색인 그룹핑(결정론 — 데이터 파생, 분류 창작 0) ──────────────
_GLOSSARY_LEAD = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
# 된소리 초성은 기본 자음 버킷으로 합친다(ㄲ→ㄱ 등) — 가나다 색인 표준.
_GLOSSARY_LEAD_BASE = {"ㄲ": "ㄱ", "ㄸ": "ㄷ", "ㅃ": "ㅂ", "ㅆ": "ㅅ", "ㅉ": "ㅈ"}
_GLOSSARY_LATIN = "A–Z"
_GLOSSARY_ETC = "#"
# 색인 바·그룹 정렬 순서 = 가나다(한글 초성) → 라틴(A–Z) → 기타(#). 한글 term_ko 우선.
_GLOSSARY_BUCKET_ORDER = [
    "ㄱ", "ㄴ", "ㄷ", "ㄹ", "ㅁ", "ㅂ", "ㅅ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ",
    _GLOSSARY_LATIN, _GLOSSARY_ETC,
]


def _glossary_bucket(term: str, lang: str = DEFAULT_LANG) -> str:
    """표제어 첫 글자 → 색인 버킷.

    한국어판: 한글=초성(된소리 합침), 라틴 알파벳은 **한 덩어리**(A–Z), 그 외=#.
    ★영어판: 라틴을 한 덩어리로 두면 242개가 버킷 하나에 들어가 색인이 아무것도
      가르지 못한다. 그래서 영어 트리에서는 **낱자**(A, B, C…)로 가른다.
    """
    ch = term[0]
    o = ord(ch)
    if 0xAC00 <= o <= 0xD7A3:
        lead = _GLOSSARY_LEAD[(o - 0xAC00) // 588]
        return _GLOSSARY_LEAD_BASE.get(lead, lead)
    if ch.isascii() and ch.isalpha():
        return ch.upper() if lang != DEFAULT_LANG else _GLOSSARY_LATIN
    return _GLOSSARY_ETC


def _glossary_bucket_order(lang: str = DEFAULT_LANG) -> "list[str]":
    """색인 바의 순서 — 영어는 A–Z 낱자, 한국어는 가나다 → 라틴 → 기타."""
    if lang != DEFAULT_LANG:
        return [chr(c) for c in range(ord("A"), ord("Z") + 1)] + [_GLOSSARY_ETC]
    return _GLOSSARY_BUCKET_ORDER


def load_glossary(path: Path = GLOSSARY_FILE) -> list[dict[str, Any]] | None:
    """[용어사전] 용어 리스트 로드(파일 부재 시 None → 페이지 조용히 생략)."""
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


# RFC 3986 percent-encoding, byte-identical to urllib.parse.quote(s, safe="") — 표준
# urllib 은 쓰지 않는다(WebRenderPurityTest.test_no_impure_imports 가 render.py 안의
# `urllib` 루트 import 자체를 순수성 위반으로 차단 — urllib.parse 는 네트워크 0 이지만
# 루트 이름만 보는 AST 가드라 서브모듈을 구분하지 않는다). CPython 의 `_ALWAYS_SAFE`
# 상수와 동일한 미보호 문자 집합(ASCII 영숫자 + `_.-~`)을 그대로 재현한다.
_URL_QUOTE_UNRESERVED = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-~"
)


def _url_quote(value: str, safe: str = "") -> str:
    """[용어사전→사례] 검색어 → URL query 안전 인코딩(결정론·네트워크 0). UTF-8 인코딩 후
    미보호 바이트만 %XX(대문자 hex)로 치환 — urllib.parse.quote(value, safe=safe) 와
    동일 출력을 표준 라이브러리 없이 재현한다."""
    safe_set = _URL_QUOTE_UNRESERVED | set(safe)
    out: list[str] = []
    for byte in value.encode("utf-8"):
        ch = chr(byte)
        if ch in safe_set:
            out.append(ch)
        else:
            out.append(f"%{byte:02X}")
    return "".join(out)


def glossary_cases_measured_on(path: Path = GLOSSARY_CASES_FILE) -> str:
    """[용어사전→사례] 사례 건수 스냅샷의 재측정일(`measured_on`).

    ★사례 수는 **주 1회 재측정하는 스냅샷**이라 눌렀을 때의 검색 결과와 며칠씩 어긋난다
      (실측 2026-09-06: "데이터 완전성" 사례 136 vs 검색 137). 정의는 완전히 같고 시점만
      다르므로, 값을 맞추는 게 아니라 **언제 기준인지를 화면이 밝힌다**(자료실·둘러보기가
      이미 쓰는 관례). `load_glossary_cases` 는 items 만 돌려주므로 여기서 따로 읽는다."""
    if not path.is_file():
        return ""
    data = json.loads(path.read_text(encoding="utf-8"))
    return str(data.get("measured_on") or "")


def load_glossary_cases(path: Path = GLOSSARY_CASES_FILE) -> dict[str, dict[str, Any]] | None:
    """[용어사전→사례] 용어별 findings 검색어/건수 커밋 데이터 로드(id → item 딕셔너리).

    파일 부재 시 None → 기능이 조용히 꺼진다(load_glossary 와 동일 패턴). `excluded`
    항목은 여기서 걸러진다(딕셔너리에 없는 용어 id 는 build_glossary_view 가 빈 값으로
    렌더 — 링크 미표시)."""
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return {it["id"]: it for it in (data.get("items") or [])}


# ── [용어사전 심화 B2] 관련 조항 라벨 → 공식 원문 URL 해석기 ──────────────────────
# URL 은 새로 수집하지 않는다 — 자료실(web/data/library/*.json) 커밋 데이터를 재사용
# 한다(네트워크 0·결정론). 규칙은 R1→R7 순서로 적용, 첫 매치 채택, 매치 없으면 ""
# (무링크가 안전 — 억지 매칭보다 낫다). 라벨 prefix 가 서로 배타적이라 순서 충돌 없음.
_REG_REF_EN_DASH = "–"  # 21 CFR 범위 표기(예: 211.160–211.194) — 특정 문서 1개를 못 가리킨다.

# mfds.json 은 code 필드가 없어 title_ko 로 특정한다. "의약품 제조 및 품질관리에 관한
# 규정"(K-GMP 고시) 자체는 카탈로그에 없다(있는 건 "의료기기 제조 및 품질관리..." 변형뿐
# — 확인 완료, 08-04). 접두 일치 후 title_ko 정확 일치를 시도하되 0건이면 "" 로 남긴다.
_MFDS_GMP_REG_PREFIX = "의약품 제조 및 품질관리에 관한 규정"
# FDA 가이던스 근거 라벨 접두 → 자료실 FDA 가이던스 항목 id (문서 하나의 공식 페이지로 건다)
_FDA_GUIDANCE_REG_PREFIX_LIBRARY_ID = {
    "FDA Data Integrity Q&A ": ("fda_guidance", "fda-data-integrity-drug-cgmp-qa"),
    "FDA Process Validation ": ("fda_guidance", "fda-process-validation-general-principles"),
    "FDA OOS Guidance ": ("fda_guidance", "fda-investigating-oos-test-results"),
    "FDA Quality Systems Guidance ": ("fda_guidance", "fda-quality-systems-pharmaceutical-cgmp"),
    "FDA Aseptic Processing Guidance ": ("fda_guidance", "fda-sterile-drug-products-aseptic-processing"),
    "FDA Quality Agreements Guidance ": ("fda_guidance", "fda-contract-manufacturing-quality-agreements"),
    "MHRA GxP Data Integrity Guidance ": ("mhra", "mhra-guidance-on-gxp-data-integrity"),
}

# 자료실 카탈로그 중 항목 official_url 이 개별 문서가 아니라 공식 카탈로그 페이지로
# 수렴하는 것(ICH) — library_catalog.html 제목 링크와 동일 우선순위(pdf_url 우선)를 쓴다.
_REG_REF_LINK_LABEL_CATALOGS = {"ich"}


def _reg_ref_norm(s: str) -> str:
    """[용어사전 심화] 카탈로그 code 비교용 정규화 — 소문자화 + 영숫자만 남김.

    공백·쉼표·마침표 등 구두점 차이(카탈로그 "Part I, Chapter 1" vs 라벨 "Part I
    Chapter 1")를 흡수한다. 순수 함수."""
    return "".join(ch for ch in s.lower() if ch.isalnum())


def _reg_ref_catalog_link(item: dict[str, Any], catalog_key: str) -> str:
    """[용어사전 심화] 매칭된 카탈로그 항목 1건 → 표시용 URL.

    자료실 페이지(library_catalog.html)가 제목 링크에 쓰는 것과 동일한 우선순위:
    link_label 있는 카탈로그(ICH)는 official_url 이 카탈로그 페이지로 수렴하므로
    pdf_url 우선(없으면 무링크 — official_url 로 대체하지 않는다, 오인 방지). 그 외
    카탈로그는 official_url 우선(이 저장소 데이터셋에서 pdf_url 과 대개 동일)."""
    if catalog_key in _REG_REF_LINK_LABEL_CATALOGS:
        return item.get("pdf_url") or ""
    return item.get("official_url") or item.get("pdf_url") or ""


def _load_reg_ref_catalogs(library_dir: Path = LIBRARY_DIR) -> dict[str, list[dict[str, Any]]]:
    """[용어사전 심화] reg_refs URL 해석에 쓰는 자료실 카탈로그 원본 items 로드.

    _catalog_view(자료실 페이지 뷰모델)를 재사용하지 않는 이유는 그쪽이 표시용 가공
    (doc_type 라벨 치환·정렬·그룹핑)을 거치기 때문 — code·official_url·pdf_url 원본이
    필요한 이 해석기는 raw items 를 직접 읽는 편이 더 안전하다. 파일 부재 카탈로그는
    빈 리스트(무매치 → 무링크, 예외 아님). 결정론(파일 byte 파생, 네트워크 0)."""
    files = {"ich": "ich.json", "eu_gmp": "eu_gmp.json", "pics": "pics.json",
             "who": "who.json", "mfds": "mfds.json", "fda_guidance": "fda_guidance.json", "mhra": "mhra.json"}
    catalogs: dict[str, list[dict[str, Any]]] = {}
    for key, fname in files.items():
        p = library_dir / fname
        catalogs[key] = json.loads(p.read_text(encoding="utf-8"))["items"] if p.is_file() else []
    # 식약처 GMP 고시 별표 — 자료실엔 고시가 없어, 조항 원문을 받아 온 법제처 별표 파일 주소를 쓴다.
    p = library_dir.parent / "clauses" / "mfds_gmp.json"
    catalogs["mfds_gmp_byl"] = ([{"code": d["code"], "official_url": d["url"]}
                                 for d in json.loads(p.read_text(encoding="utf-8"))["docs"] if "[별표" in d["code"]]
                                if p.is_file() else [])
    return catalogs


def _reg_ref_url(label: str, catalogs: dict[str, list[dict[str, Any]]]) -> str:
    """[용어사전 심화 B2] 관련 조항 라벨 → 공식 원문 URL(자료실 카탈로그 재사용).

    R1 21 CFR → eCFR(trends.js ecfrHref 와 동일 형태) · R2 ICH/R3 EU GMP/R4 PIC/S/
    R5 WHO → 카탈로그 code 정확 일치(정확히 1건일 때만) · R6 국내(식약처) → title_ko
    특정 시도 · R7 그 외 → "". 매치 없거나 모호(0건·2건 이상)하면 "" — 무링크이 안전
    (틀린 링크가 무링크보다 나쁘다). 순수 함수(창작 0 — 라벨/카탈로그 값만 조회)."""
    label = (label or "").strip()
    if not label:
        return ""

    # R1: 21 CFR
    if label.startswith("21 CFR"):
        if _REG_REF_EN_DASH in label:
            return ""
        m = re.match(r"^21 CFR Part (\d+)$", label)
        if m:
            return f"https://www.ecfr.gov/current/title-21/part-{m.group(1)}"
        m = re.match(r"^21 CFR (\d+\.\d+)", label)
        if m:
            return f"https://www.ecfr.gov/current/title-21/section-{m.group(1)}"
        return ""

    # R2: ICH — 문서코드 추출("Q9(R1)"→"Q9") 후 code 정확 일치.
    if label.startswith("ICH "):
        rest = label[len("ICH "):].strip()
        first = rest.split()[0] if rest.split() else ""
        code = re.sub(r"\(R\d+\)", "", first).strip()
        matches = [it for it in catalogs.get("ich", []) if (it.get("code") or "") == code]
        if len(matches) == 1:
            return _reg_ref_catalog_link(matches[0], "ich")
        return ""

    # R3: EU GMP — "EU GMP " 접두·§ 이후 제거 후 정규화 정확 일치.
    if label.startswith("EU GMP "):
        doc_part = label[len("EU GMP "):].split("§", 1)[0].strip()
        target = _reg_ref_norm(doc_part)
        matches = [it for it in catalogs.get("eu_gmp", [])
                   if _reg_ref_norm(it.get("code") or "") == target]
        # [EU GMP Annex 16 2026-12-17] 번호 대신 이름이 붙은 절('Annex 16 Scope')은 § 가 없어 위에서
        # 부속서 코드와 맞지 않는다 — 부속서 번호까지만 떼어 한 번 더 본다(§5 와 같은 부속서 원문으로).
        m_named = re.match(r"(Annex \d{1,2})\s+[A-Za-z]", doc_part) if not matches else None
        if m_named:
            target = _reg_ref_norm(m_named.group(1))
            matches = [it for it in catalogs.get("eu_gmp", [])
                       if _reg_ref_norm(it.get("code") or "") == target]
        if len(matches) == 1:
            return _reg_ref_catalog_link(matches[0], "eu_gmp")
        return ""

    # R4: PIC/S — "PIC/S " 접두·§ 이후 제거 후 code 정확 일치(공백 정리만, 대소문자 유지).
    if label.startswith("PIC/S "):
        doc_part = label[len("PIC/S "):].split("§", 1)[0].strip()
        matches = [it for it in catalogs.get("pics", [])
                   if (it.get("code") or "").strip() == doc_part]
        if len(matches) == 1:
            return _reg_ref_catalog_link(matches[0], "pics")
        return ""

    # R5: WHO — "TRS <report> Annex <n>" 형태로 정규화 후 code 정규화 정확 일치.
    if label.startswith("WHO "):
        m_trs = re.search(r"TRS\s+(\d+)", label) or re.search(
            r"Technical Report Series No\.?\s*(\d+)", label)
        m_annex = re.search(r"Annex\s+(\d+)", label)
        if m_trs and m_annex:
            target = _reg_ref_norm(f"TRS {m_trs.group(1)} Annex {m_annex.group(1)}")
            matches = [it for it in catalogs.get("who", [])
                       if _reg_ref_norm(it.get("code") or "") == target]
            if len(matches) == 1:
                return _reg_ref_catalog_link(matches[0], "who")
        return ""

    # R6: 국내(식약처) — code 필드가 없어 title_ko 로 특정 시도(대괄호 부표 표기 제거 후
    # 정확 일치). 확실히 1건일 때만 링크 — 애매하면 "".
    if label.startswith(_MFDS_GMP_REG_PREFIX):
        byl = [it for it in catalogs.get("mfds_gmp_byl", []) if it["code"] == label]
        if len(byl) == 1:
            return _reg_ref_catalog_link(byl[0], "mfds_gmp_byl")
        base = re.sub(r"\s*\[[^\]]*\]\s*$", "", label).strip()
        matches = [it for it in catalogs.get("mfds", [])
                   if (it.get("title_ko") or "").strip() == base]
        if len(matches) == 1:
            return _reg_ref_catalog_link(matches[0], "mfds")
        return ""

    # R6b: FDA 가이던스(데이터 완전성 Q&A·공정 밸리데이션·OOS)·MHRA GXP 데이터 완전성 가이던스의 질문·절 근거("FDA Data Integrity Q&A Q1.d") — 자료실 FDA 가이던스 항목
    # (문서 하나) 의 공식 페이지로. 질문 단위 조항 링크는 조항 페이지(clause_text_page.ref_href)가 맡는다.
    for prefix, (cat_key, lib_id) in _FDA_GUIDANCE_REG_PREFIX_LIBRARY_ID.items():
        if label.startswith(prefix):
            matches = [it for it in catalogs.get(cat_key, []) if it.get("id") == lib_id]
            return _reg_ref_catalog_link(matches[0], cat_key) if len(matches) == 1 else ""

    # R7: 그 외(MHRA 등) — 자료실에 해당 카탈로그가 없다.
    return ""


_REG_REF_CFR_SECTION_RE = re.compile(r"^21 CFR (\d{3}\.\d+[a-z]?)$")


def _reg_ref_cases_href(label: str, clause_slugs: "set[str] | None" = None) -> str:
    """[용어사전 조항 착지] `21 CFR 211.192` → 그 조항의 지적사례 화면 상대경로.

    [2026-09-03 2차] 착지를 **조항 정적 페이지**(`findings/clause/211-192/`)로 옮긴다.
    1차(#883)는 체크리스트에 `?section=` 을 붙여 보냈는데 그건 런타임 RPC 라 크롤러에게는
    빈 화면이고, 조항 원문 제목·관련 용어도 없다. 정적 페이지가 있으면 그쪽이 낫다.
    `clause_slugs` 는 **실제로 만들어진 페이지 집합**이다 — 없는 페이지로 보내는 링크는
    무링크보다 나쁘므로, 미지정이거나 그 조항 페이지가 없으면 "" 를 낸다(사례 3건 미만
    조항은 페이지를 만들지 않는다).

    종전에는 관련 조항이 **전부 사이트 밖으로만** 나갔다(503 건 중 469 건이 링크되는데
    도착지는 eCFR·ICH·EU 공식문서 뿐이고 내부 링크는 0). 국문 사용자가 조항을 눌러
    닿는 곳이 영문 법령이라, "이 조항으로 실제 어떤 지적이 나왔나"를 볼 길이 없었다.

    범위 계약: 단일 조항 번호 형태만(`21 CFR 211.192`). 구간 표기(`211.160–211.194`)나
    Part 표기(`21 CFR Part 211`)는 대상 조항이 하나로 정해지지 않으므로 "" — 무링크가
    틀린 링크보다 안전하다(_reg_ref_url 과 같은 규율). 순수 함수(창작 0)."""
    m = _REG_REF_CFR_SECTION_RE.match((label or "").strip())
    if not m:
        return ""
    slug = clause_slug(m.group(1))
    if clause_slugs is not None and slug not in clause_slugs:
        return ""
    return f"findings/clause/{slug}/"


def _reg_ref_view(item: Any, catalogs: dict[str, list[dict[str, Any]]] | None = None,
                  clause_slugs: "set[str] | None" = None) -> dict[str, str] | None:
    """[용어사전 심화] reg_refs 항목 1건 → {"label","url","cases_href"} 정규화.

    문자열이면 label=문자열, url 은 _reg_ref_url 해석기로 채운다(B2). dict 면 label/url
    을 각각 strip/_safe_url 게이트만 거쳐 통과하되, **데이터의 url 이 비어 있을 때만**
    해석기로 보강한다(데이터가 코드를 이긴다 — 이미 명시된 url 은 그대로 우선). catalogs
    미지정(None) 은 빈 카탈로그 취급(무매치 → ""·기존 호출부 호환). label 이 빈 항목
    (빈 문자열·공백뿐)은 조용히 제외(None) — 호출부가 필터."""
    cat = catalogs or {}
    if isinstance(item, str):
        label = item.strip()
        if not label:
            return None
        return {"label": label, "url": _reg_ref_url(label, cat),
                "cases_href": _reg_ref_cases_href(label, clause_slugs)}
    if isinstance(item, dict):
        label = (item.get("label") or "").strip()
        if not label:
            return None
        url = _safe_url(item.get("url") or "")
        if not url:
            url = _reg_ref_url(label, cat)
        return {"label": label, "url": url,
                "cases_href": _reg_ref_cases_href(label, clause_slugs)}
    return None


# ── [용어사전 A1] 동의어(aliases) 표시 중복판정 ─────────────────────────────────
def _glossary_alias_norm(s: str) -> str:
    """[용어사전 A1] 동의어 표시 중복판정 전용 정규화(소문자화 + 하이픈·공백 제거). 순수 함수.

    표제어가 `Back-up` 인데 동의어 `backup` 을 화면에 "다른 표현"으로 나란히 보여주면
    표기 차이(하이픈·띄어쓰기)만 있는 같은 말을 두 번 보여주는 잡음이다. 반대로
    `Retention Sample` 에 대한 `reserve sample` 은 하이픈·공백을 지워도 표제어 안에
    없는 진짜 다른 이름이라 감추면 안 된다 — FDA 문서에서 그 표현을 보고 온 사용자가
    화면에서 알아볼 단서다. 이 정규화는 감춤 판정에만 쓰며 표시 텍스트 자체(term_en/
    term_ko/aliases 원문)는 무변형으로 남는다."""
    return re.sub(r"[-\s]+", "", s.lower())


def _glossary_case_count(case: "dict[str, Any] | None") -> int:
    """glossary_cases 항목 → 사례 건수(정수). 없거나 깨졌거나 음수면 0 = 표시 생략.

    용어 자신의 사례 수와 `related` 칩에 붙는 수가 **같은 규칙**을 쓰게 하려고 함수로
    뽑았다 — 두 곳이 각자 파싱하면 한쪽만 고쳐질 때 같은 용어가 화면 두 곳에서 다른
    숫자를 갖는다.
    """
    try:
        n = int((case or {}).get("findings") or 0)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


# [영문 용어 출처 2026-09-23] `definition_source` 의 **기관명만** 공식 약칭으로 바꾼다 —
# 문서 제목·조항 인용은 그대로 둔다(옮기면 존재하지 않는 문서를 가리키게 된다, 불변식
# #8 과 같은 판단). 손목록은 실측(glossary.json 242건)에서 반복 등장한 기관명 1개뿐이다
# (일반 번역기가 아니라 이 작은 사전 하나로 충분하다 — 새 기관명이 생기면 실측 후 추가).
_GLOSSARY_SOURCE_AGENCY_EN = {"식품의약품안전처": "MFDS"}


def _drop_ko_source_note(part: str) -> str:
    """영문 출처 한 토막에서 **우리가 덧붙인 한국어 메모**만 뺀다(문서 이름·조항·쪽수는 그대로).

    '§1.2 Scope(용어집 정의 조항 없음, 범위 서술)' 처럼 문서 이름이 아닌 설명이 영문 화면에
    남아 있었다. 「」 가 든 토막은 한국어 문서·법령의 실제 이름이라 손대지 않는다. 괄호는 쉼표로
    나눠 한글이 든 칸만 빼고, 줄표 뒤나 마침표 뒤의 한국어 설명은 통째로 뺀다."""
    if "「" in part or not _HANGUL_RE.search(part):
        return part

    def _paren(m: "re.Match[str]") -> str:
        if not _HANGUL_RE.search(m.group(2)):
            return m.group(0)
        keep = [x for x in m.group(2).split(", ") if not _HANGUL_RE.search(x)]
        return f"{m.group(1)}({', '.join(keep)})" if keep else ""

    part = re.sub(r"(\s*)\(([^()]*)\)", _paren, part)
    first = _HANGUL_RE.search(part)
    if first:  # 첫 한글 바로 앞의 줄표·마침표에서 끊는다(그 앞의 표제어·쪽수는 남는다).
        cuts = [m.start() for m in re.finditer(r" — |(?<=[)'])\. ", part[:first.start()])]
        part = part[:cuts[-1]] if cuts else part
    return part.strip()


def _glossary_source_for_lang(source: str, lang: str) -> "tuple[str, bool]":
    """영어 트리의 출처 문자열 1개 → (표시 문자열, 한국어 원문이 남아 있는가).

    한국어 트리는 항상 `(source, False)`. 기관명만 공식 약칭으로 바꾼 뒤에도 한글이
    남으면(「」 안 실제 문서·법령 이름) 화면이 "Korean original" 로 밝힌다 — 문서
    제목을 지어내지도, 남은 한글을 감추지도 않는다(README 불변식 #20 과 같은 판단).
    """
    if lang == DEFAULT_LANG:
        return source, False
    text = "; ".join(filter(None, map(_drop_ko_source_note, source.split("; "))))
    for ko, en in _GLOSSARY_SOURCE_AGENCY_EN.items():
        text = text.replace(ko, en)
    return text, bool(_HANGUL_RE.search(text))


_ICH_SOURCE_RE = re.compile(r"(?<![A-Za-z])ICH(?![A-Za-z])")


def _glossary_source_credit(source: str, lang: str) -> str:
    """출처에 ICH 문서가 든 용어의 저작권 표시. 없으면 빈 문자열.

    ICH 는 저작권을 표시하면 이용·번역을 허락하고, 번역했으면 그 사실을 밝히라고 한다
    (https://ich.org/legal-mentions/). 출처 값은 문서 이름이라 건드리지 않고 따로 넘긴다.
    """
    if not _ICH_SOURCE_RE.search(source):
        return ""
    return "© ICH · 국문은 GRM 번역" if lang == DEFAULT_LANG else "© ICH"


def build_glossary_view(
    terms: list[dict[str, Any]],
    reg_ref_catalogs: dict[str, list[dict[str, Any]]] | None = None,
    cases: dict[str, dict[str, Any]] | None = None,
    clause_slugs: "set[str] | None" = None,
    lang: str = DEFAULT_LANG,
    clause_text_view: "dict[str, Any] | None" = None,
) -> dict[str, Any]:
    """용어 리스트 → 초성 그룹 뷰모델(무변형 — 값 재작성 0, 파생만).

    related 는 데이터 순서 그대로 유지하며 존재하는 id 만 term_ko 라벨과 함께 통과(고아
    참조는 조용히 제외). search 는 term_ko/term_en/easy_ko(+detail_ko 있을 때만, +aliases
    있을 때만)를 소문자 결합(클라이언트 필터 입력값 — 표시 텍스트 무변형, 검색 대상
    문자열만 별도 파생). detail_ko(실무 맥락 설명)·reg_refs(관련 조항 참조)는 병렬
    작업자가 데이터에 추가할 선택 필드 — 있으면 통과(reg_refs 는 _reg_ref_view 로
    정규화, reg_ref_catalogs 가 있으면 B2 URL 해석기가 자료실 카탈로그로 링크를 채운다),
    없으면 빈 값이라 기존 렌더와 byte 동일(search 에도 잉여 공백 미추가). reg_ref_catalogs
    미지정 시 URL 은 모두 ""(호출부 호환 — 기존 동작 그대로). 그룹·용어 정렬 결정론.

    aliases([A1] 동의어, glossary.json 정본 — 여기서 수정 안 함)는 검색용과 표시용이
    다르다. 한국어판 search 에는 항상 전량 포함(사용자가 FDA 표현으로 검색해도 걸리도록).
    뷰모델 "aliases" 키(표시용)는 _glossary_alias_norm 판정으로 **그 트리가 띄운 표제어**
    (한국어판=term_ko·term_en, 영어판=term_en)와 하이픈·공백 차이만 있는 표현을 제외한
    나머지만 담는다(원본 순서 유지). 영어판은 거기서 한 겹 더 — 한글이 든 동의어는
    싣지 않는다(영어 트리에 한국어 0). aliases 없거나 전량 제외면 빈 리스트라 템플릿
    {% if t.aliases %} 게이트로 조용히 생략, search 도 기존과 byte 동일.

    cases(glossary_cases.json items, id→item)는 [C1] 사례 링크 심화 필드 — 있으면
    case_q/case_findings/case_count_label/case_href 를 채운다(id 가 cases 에 없으면
    빈 값 → 템플릿 {% if t.case_findings %} 게이트로 조용히 생략, 기존 렌더와 byte
    동일). 숫자 포맷(천단위 쉼표)은 여기서 만든다(템플릿 필터는 로케일 영향을 받을 수
    있다). URL 인코딩은 _url_quote(q, safe="")(urllib.parse.quote 와 byte-동일 출력을
    자체 구현 — 순수성 게이트가 render.py 안의 urllib import 를 막는다. 결정론 — 한글
    검색어 포함). [#804] case_href 끝에는 항상 `&text=1` 이 붙는다 — findings_search RPC
    가 분류 코드/라벨·document_id 같은 메타 필드까지 매치해 카드의 N 이 부풀려지는 결함
    (082 마이그레이션의 p_text_only) 수정의 화면쪽 절반이다. 붙이지 않으면 카드에 적힌
    수와 눌렀을 때 나오는 결과 수가 다시 어긋난다."""
    # 관련 용어 칩의 라벨도 읽는 언어를 따른다 — 영어 화면에 한국어 표제어가 섞이면
    # 그 칩만 번역이 덜 된 것으로 읽힌다.
    label_by_id = {t["id"]: (t["term_ko"] if lang == DEFAULT_LANG else t["term_en"])
                   for t in terms}
    cases = cases or {}
    related_back = glossary_related_back(terms)

    def _term_view(t: dict[str, Any]) -> dict[str, Any]:
        # [C2] 관련 용어 칩에 그 용어의 사례 건수를 병기한다. ★순서는 손대지 않는다 —
        # related 는 사람이 고른 목록이고 그 순서가 정본이다(사례 있는 것을 위로 올리면
        # 큐레이션을 코드가 덮어쓴다). 사례가 있다는 **사실만** 덧붙여, 정의만 있는
        # 용어에 착지한 방문자가 실제 지적사례가 있는 쪽으로 갈 수 있게 한다.
        def _related_view(rid: str) -> "dict[str, Any]":
            n = _glossary_case_count(cases.get(rid))
            return {"id": rid, "label": label_by_id[rid],
                    "case_count_label": f"{n:,}" if n else ""}

        related = [_related_view(r) for r in (t.get("related") or [])
                   if r in label_by_id]
        # [용어 페이지 보강 2026-12-11] 이 용어를 관련 용어로 꼽은 쪽(역방향) — 사람이 고른 목록 뒤에,
        # 사례 있는 것부터(건수 큰 순·id 순) 합계 상한까지만. 목록 모양은 related 와 같다.
        back_ids = sorted((r for r in related_back.get(t["id"], []) if r in label_by_id),
                          key=lambda r: (-_glossary_case_count(cases.get(r)), r))
        related_back_view = [_related_view(r) for r in
                             back_ids[:max(0, _GLOSSARY_RELATED_TOTAL_MAX - len(related))]]
        reg_refs = [v for v in (_reg_ref_view(r, reg_ref_catalogs, clause_slugs)
                                for r in (t.get("reg_refs") or [])) if v]
        # ★[다국어 2026-09-04] 화면에 나갈 본문은 **뷰가 언어를 정해** 넘긴다
        #   (불변식 #13). 템플릿이 `easy_ko` 를 직접 읽으면 영어 페이지에 한국어
        #   설명이 실린다 — 이번 다국어 작업에서 세 번 밟은 자리와 같은 모양이다.
        is_ko = lang == DEFAULT_LANG
        # 조항 사례 정적 페이지는 아직 한국어 트리에만 있다. 영문 용어사전이 그곳으로
        # 보내면 영어→한국어 전용 표면이라는 거짓 간선이 된다. 공식 원문 URL은 그대로
        # 남기되, 한국어 조항 사례 착지만 비운다.
        if not is_ko:
            for ref in reg_refs:
                ref["cases_href"] = ""
        # [기준 조항 원문 2026-11-15] 근거 조항 → 사이트 안 원문 페이지(확실할 때만 · 두 트리 공통).
        if clause_text_view:  # 뷰가 없으면 키도 없다(종전 reg_refs 모양 그대로)
            for ref in reg_refs:
                ref["text_href"] = clause_text_page.ref_href(clause_text_view, ref["label"])
        term = t["term_ko"] if is_ko else t["term_en"]
        easy = t["easy_ko"] if is_ko else (t.get("easy_en") or "")
        detail = (t.get("detail_ko") or "") if is_ko else (t.get("detail_en") or "")
        search_parts = [t["term_ko"], t["term_en"], t["easy_ko"]]
        detail_ko = t.get("detail_ko") or ""
        if detail_ko:
            search_parts.append(detail_ko)
        aliases = list(t.get("aliases") or [])
        if aliases:
            search_parts.extend(aliases)
        if not is_ko:
            # 영어판 검색은 영어 본문으로 한다 — 한국어 문자열을 남기면 화면에 안 보이는
            # 한글이 검색 인덱스에만 남아, 영어 사용자가 왜 걸렸는지 알 수 없게 된다.
            search_parts = [t["term_en"], easy] + ([detail] if detail else [])
        # [A1] 표시용: 표제어와 하이픈·공백 차이만 있는 동의어는 잡음이라 제외(감춤은
        # 화면뿐 — 한국어판 search 는 위에서 이미 전량 포함했다). 순서는 데이터 원본 유지.
        # ★비교 대상 표제어는 **그 트리가 실제로 띄운 표제어**다(2026-09-05). 영어판은
        #   `term_en` 만 보이므로 한국어 표제어와 대조하면 아무것도 걸러지지 않는다 —
        #   한글과 로마자는 하이픈·공백을 지워도 겹칠 수가 없기 때문이다. 그러면
        #   `Back-up` 옆에 `backup` 이 "다른 표기"로 나란히 서는, 한국어판에서 이미
        #   잡음이라고 판정한 그 화면이 영어판에서만 되살아난다.
        head_norms = ([_glossary_alias_norm(t["term_ko"]),
                       _glossary_alias_norm(t["term_en"])] if is_ko
                      else [_glossary_alias_norm(t["term_en"])])
        display_aliases = [a for a in aliases
                           if all(_glossary_alias_norm(a) not in h for h in head_norms)]
        if not is_ko:
            # ★영어 화면에 한글 표기는 싣지 않는다. 동의어 149개 중 40개는 한국어 표기
            #   (「기준일탈」·「밸리데이션」…)라 영어 독자에게는 읽히지 않고, 이 사이트가
            #   지켜 온 "영어 트리에 한국어 0" 규율을 화면 한복판에서 깬다. 남는 것이
            #   하나도 없는 용어는 빈 리스트가 되어 템플릿 {% if %} 게이트가 라벨까지
            #   통째로 생략한다(빈 "Also written" 만 남기지 않는다).
            display_aliases = [a for a in display_aliases if not _HANGUL_RE.search(a)]
        # 사례 정본도 읽는 트리의 모집단이어야 한다. 영어는 `term_en`을 실제 RPC로
        # 확인하고 p_orig_lang=en으로 다시 센 별도 파일만 넘긴다. 파일 부재는 링크를
        # 조용히 비우지만, 한국어 전체 코퍼스 파일로 폴백해 거짓 수를 만들지는 않는다.
        case = cases.get(t["id"]) or {}
        case_q = str(case.get("q") or "")
        case_findings = _glossary_case_count(case)
        # [영문 용어 출처 2026-09-23] 기관명만 공식 약칭으로 바꾸고, 그래도 한글이
        # 남으면(문서 제목·조항은 옮기지 않는다) 화면이 "Korean original" 로 밝힌다.
        # 한국어 트리는 항상 (원문, False) — 골든 바이트 불변.
        definition_source, source_has_ko_original = _glossary_source_for_lang(
            t["definition_source"], lang)
        return {
            "id": t["id"],
            # 표시용(언어가 정해진 값) — 템플릿은 이것만 쓴다.
            "term": term,
            # 부제는 한국어판에서만 영문 표제어를 덧붙인다(영어판에선 표제어 자신이다).
            "term_sub": t["term_en"] if is_ko else "",
            "easy": easy,
            "detail": detail,
            # 정본 값(무변형) — 정렬·앵커·데이터 대조용으로 남긴다.
            "term_ko": t["term_ko"],
            "term_en": t["term_en"],
            "easy_ko": t["easy_ko"],
            "definition_source": definition_source,
            "source_has_ko_original": source_has_ko_original,
            "source_credit": _glossary_source_credit(t["definition_source"], lang),
            # v2: 출처 공식 링크(있으면 출처 표기를 새 탭 링크로 — 값 무변형·안전 URL 만).
            "source_url": _safe_url(t.get("source_url") or ""),
            "related": related,
            "related_back": related_back_view,
            "bucket": _glossary_bucket(term, lang),
            "search": " ".join(search_parts).lower(),
            # v3(8차 웨이브 A): 심화 필드 — 부재 시 ""/[] 라 템플릿 {% if %} 게이트로 조용히 생략.
            "detail_ko": detail_ko,
            "reg_refs": reg_refs,
            # [A1] 표시용 동의어(표제어와 하이픈·공백만 다른 것 제외) — 부재/전량제외 시
            # 빈 리스트라 템플릿 {% if t.aliases %} 게이트로 조용히 생략.
            # 영어판은 한글이 든 동의어만 더 걸러 낸다(위 head_norms/한글 판정 참조).
            "aliases": display_aliases,
            # [C1] 용어→사례 링크: glossary_cases.json 미제공/미매칭이면 전부 빈 값.
            # [#804 본문 전용 검색] `&text=1` 을 붙여 findings.js 가 findings_search RPC를
            # `p_text_only=true` 로 호출하게 한다(082 마이그레이션). glossary_cases_refresh.py
            # 도 같은 파라미터로 이 숫자를 세므로, 클릭해서 나오는 결과가 카드에 적힌 N 과
            # 다시 일치한다 — 링크 없이 파라미터만 빼면(분류 코드·document_id 등도 매치되는
            # 기존 전체 검색으로 이동) 화면 숫자와 클릭 결과가 다시 어긋난다.
            "case_q": case_q,
            "case_findings": case_findings,
            "case_count_label": f"{case_findings:,}" if case_findings else "",
            # `alts` 가 있는 항목은 그 표기들도 함께 센 수다 — 링크에도 그대로 싣는다.
            "case_href": (f"findings/index.html?q={_url_quote(case_q, safe='')}&text=1"
                          + "".join(f"&alt={_url_quote(a, safe='')}" for a in case.get("alts") or [])
                          if case_q else ""),
        }

    views = [_term_view(t) for t in terms]
    # ★출처는 **실제 문서 이름**이라 번역하지도 빼지도 않는다 — 「알기 쉬운 GMP 용어집」을
    #   영어로 옮기면 존재하지 않는 문서를 가리키게 되고, 빼면 근거를 감추는 것이 된다.
    #   대신 영어 화면이 그 사실을 밝힌다(자료실의 한국어 원제와 같은 판단).
    # 출처만이 아니라 **관련 조항**도 한국어 법령 이름이다(「약사법」 제39조,
    # 「의약품 제조 및 품질관리에 관한 규정 [별표 1]」 …). 둘 다 실제 문서·법령의
    # 이름이라 옮기면 존재하지 않는 것을 가리키게 되므로 원문 그대로 두고 함께 센다.
    # ★출처 판정은 **화면에 실제로 뜨는 값**(기관명을 MFDS 로 바꾼 뒤)을 본다 — view 의
    #   `source_has_ko_original` 이 이미 그 판정이다(_glossary_source_for_lang).
    def _ko_named(t: dict[str, Any], v: dict[str, Any]) -> bool:
        if v.get("source_has_ko_original"):
            return True
        return any(_HANGUL_RE.search(str(r)) for r in (t.get("reg_refs") or []))

    ko_only_sources = sum(1 for t, v in zip(terms, views) if _ko_named(t, v))
    order = {b: i for i, b in enumerate(_glossary_bucket_order(lang))}
    groups_map: dict[str, list[dict[str, Any]]] = {}
    for v in views:
        groups_map.setdefault(v["bucket"], []).append(v)
    groups: list[dict[str, Any]] = []
    for idx, bucket in enumerate(sorted(groups_map, key=lambda b: (order.get(b, 99), b))):
        items = sorted(groups_map[bucket], key=lambda v: v["term"])
        # 그룹 앵커는 결정론 인덱스 파생(유니코드/en-dash 를 href 에 넣지 않음).
        groups.append({"bucket": bucket, "anchor": f"grp-{idx}", "terms": items})
    return {"groups": groups, "total": len(views),
            # 한국어 출처명이 남는 건수 — 영어판에서만 화면이 밝힌다(0 이면 문구 없음).
            "ko_only_sources": ko_only_sources if lang != DEFAULT_LANG else 0,
            "buckets": [{"bucket": g["bucket"], "anchor": g["anchor"]} for g in groups]}


def build_glossary_size(view: dict[str, Any]) -> dict[str, Any]:
    """용어 뷰모델 → 낱개 페이지 하단 '사전 전체 규모' 블록 입력(무변형 파생 — 값 재작성 0).

    [마케팅 2026-09-28] 검색으로 용어 하나만 보고 나가는 방문자에게 사전이 얼마나 큰지
    보여 준다 — 다음에 모르는 용어가 나오면 여기서 찾게. 숫자는 전부 같은 뷰모델에서
    세므로 색인 페이지의 개수·버킷과 갈라질 수 없고, 배포마다 다시 세니 낡지 않는다."""
    return {"total": view["total"],
            "buckets": [{"bucket": g["bucket"], "anchor": g["anchor"], "count": len(g["terms"])}
                        for g in view["groups"] if g["terms"]]}


def build_glossary_index(view: dict[str, Any],
                         lang: str = DEFAULT_LANG) -> dict[str, Any]:
    """용어 뷰모델 → id→표시 표제어·링크 인덱스(무변형 파생 — 값 재작성 0).

    [용어 저장] /me '저장한 용어' 가 읽는 입력. 저장은 카드 스크랩과 **같은 reaction
    테이블**에 `glossary:<id>` 로 들어가므로 Supabase 엔 불투명 id 만 있다 — 표제어와
    링크는 우리 인덱스에서만 온다(search-index.json 과 동일 관례·provenance 보존).
    순서는 뷰모델 그대로라 결정론이고, 표제어는 **뷰가 언어를 정해 넘긴 값**(`term`)을
    그대로 쓴다(영어 인덱스에 한국어 표제어가 실리지 않는다)."""
    root = "/" if lang == DEFAULT_LANG else f"/{lang}/"
    return {"terms": [{"id": t["id"], "term": t["term"],
                       "href": f"{root}glossary/{t['id']}/"}
                      for g in view["groups"] for t in g["terms"]]}


# ── [전역 검색 2026-11-12 · 대표 확정안 3] 검색 결과 맨 위 '가장 가까운 답' 색인 ──────────
# 헤더 검색칸 → /search/?q= → search.js 가 이 파일로 **대상 한 건**(용어·업체·조항)을 고르고,
# 지적 문장은 findings_search RPC(본문 전용 모드)로 받는다. 비용 0 — 정적 JSON 하나.
# ★값은 이미 화면에 나가는 뷰에서만 가져온다(용어 뷰·업체 페이지 뷰·조항 뷰). 새 문구를
#   만들지 않고, 그 언어 트리에 **실제로 있는 페이지**만 싣는다(없는 페이지로 보내지 않는다).
# ★실사관은 싣지 않는다 — 실명 개인 집계는 noindex·sitemap 제외 정책이라, 크롤러가 읽는
#   공개 JSON 에 이름 목록을 두면 그 정책을 우회한다.
# 매칭 재료(`m`)는 소문자 결합 문자열 — 한국어판 용어는 동의어 전량, 영어판은 한글 제외.
_LOOKUP_EASY_MAX = 200


def _lookup_first_sentence(text: str, limit: int = _LOOKUP_EASY_MAX) -> str:
    s = " ".join(str(text or "").split())
    m = re.search(r"(?<=[.。!?])\s", s)
    if m and m.start() <= limit:
        return s[:m.start()]
    return s if len(s) <= limit else s[:limit].rstrip() + "…"


def _load_firm_names_ko(p: Path = FIRM_NAMES_KO_FILE) -> "list[dict[str, Any]]":
    if not p.exists():
        return []
    d = json.loads(p.read_text(encoding="utf-8"))
    if d.get("schema") != "grm-firm-names-ko/v1":
        raise ValueError(f"{p}: schema {d.get('schema')!r}")
    return list(d.get("names") or [])


def firm_screen_names_ko() -> dict[str, str]:
    """국문 업체 화면이 이름 앞에 놓을 국문 이름 — {영문 업체 키: 국문 이름}.

    식약처 자료로 확인한 것만 온다(firm_ko_en.json 의 짝 + firm_names_ko.json 의 screens). 없는 업체는 영문 그대로 둔다."""
    out = {k: r["ko"] for r in json.loads(FIRM_KO_EN_FILE.read_text(encoding="utf-8"))["firms"]
           for k in r.get("en_keys") or []}
    for r in json.loads(FIRM_NAMES_KO_FILE.read_text(encoding="utf-8")).get("screens") or []:
        out.update({k: r["ko"] for k in r["keys"]})
    return dict(sorted(out.items()))


SEARCH_ALIASES_FILE = "search_aliases.json"


def _load_search_aliases() -> dict[str, Any]:
    """통합 검색 전용 다른 표기(용어·기관). 없으면 빈 값."""
    p = WEB_DIR / "data" / SEARCH_ALIASES_FILE
    if not p.is_file():
        return {}
    d = json.loads(p.read_text(encoding="utf-8"))
    if d.get("schema") != "grm-search-aliases/v1":
        raise ValueError(f"{p}: schema {d.get('schema')!r}")
    return d


def lookup_agencies(facets_data: "dict[str, Any] | None", tr: Translator = _KO) -> list[dict[str, str]]:
    """그 언어 트리에 기관 페이지(findings/agency/…)가 서는 기관만 — 없는 페이지로 보내지 않는다."""
    labels = (facets_data or {}).get("agency_labels") or {}
    return [{"v": it["key"], "n": tr(labels.get(it["key"]) or it["key"]),
             "path": f"findings/{FACET_AXES['agency']['path']}/{it['slug']}/"}
            for ax in (facets_data or {}).get("axes") or [] if ax["axis"] == "agency"
            for it in ax.get("items") or []]


def lookup_doc_aliases(source_key: str, key: str) -> list[str]:
    """조항 원문 문서를 사람들이 부르는 이름들(예: annex1 → 'annex 1'·'부속서 1'). 맨 앞이 짧은 정식 표기."""
    m = re.fullmatch(r"(annex|ch|byl|q)?(\d+)(?:-(\d+))?", key)
    if not m:
        return []
    kind, n = m.group(1) or "", m.group(2)
    if source_key == "eu_gmp" and kind == "annex":
        return [f"Annex {n}", f"EU GMP Annex {n}", f"EU Annex {n}", f"부속서 {n}", f"EU GMP 부속서 {n}", f"GMP Annex {n}",
                f"EudraLex Volume 4 Annex {n}", f"EudraLex Vol 4 Annex {n}"]
    if source_key == "eu_gmp" and kind == "ch":
        return [f"Chapter {n}", f"EU GMP Chapter {n}", f"EU GMP Part 1 Chapter {n}", f"EU GMP {n}장"]
    if source_key == "cfr21" and not kind:
        return [f"Part {n}", f"21 CFR {n}", f"21 CFR Part {n}", f"CFR {n}", f"CFR Part {n}"]
    if source_key == "ich" and kind == "q":
        return [f"ICH Q{n}", f"Q{n}", f"ICH Q{n} Guideline", f"ICH Q{n} 가이드라인"]
    if source_key == "mfds_gmp" and kind == "byl":
        no = n + (f"의{m.group(3)}" if m.group(3) else "")
        return [f"별표 {no}", f"GMP 규정 별표 {no}", f"규정 별표 {no}"]
    return []


def lookup_library_docs(catalogs: "list[dict[str, Any]] | None") -> list[dict[str, str]]:
    """[2027-01-01] 번호로 찾는 WHO·PIC/S 자료실 문서 → 통합 검색의 문서(자료실의 그 줄로 간다). 번호·제목·주소만 싣는다.

    판 번호를 뺀 이름('PI 006'·'PIC/S GMP Guide Part 2')은 현행판만, 'TRS 1044' 는 그 보고서의 부속서 모두가 받는다
    (w = 여러 문서를 함께 가리키는 이름. 찾아가는 데만 쓰고 지적 문장을 찾는 말로는 보내지 않는다)."""
    def spread(names: list[str]) -> list[str]:
        return [f"{w}{x}" for x in names for w in (("PIC/S ", "PICS ") if x.startswith("GMP") else ("PIC/S ", "", "PICS "))]

    pics_re = re.compile(r"(P[IE]) (\d{3})-(\d+)(?: \((\w+)(?: (I+))?\))?")
    out, newest = [], {}
    for v in catalogs or []:
        if v.get("slug") not in ("who", "pics"):
            continue
        for it in v["items_by_id"].values():   # 같은 문서의 가장 높은 판만 현행으로 본다
            if m := pics_re.fullmatch(it["code"]):
                k = (m[1], m[2], m[4], m[5])
                newest[k] = max(newest.get(k, 0), int(m[3]))
        for it in v["items_by_id"].values():
            code, wide = it["code"], []
            if m := re.fullmatch(r"TRS (\d+) Annex (\d+)", code):
                no, an = m.groups()
                name, wide = f"WHO {code}", [f"{w}{t} {no}" for w in ("WHO ", "") for t in ("TRS", "TRS No.", "Technical Report Series")]
                al = [f"{x} Annex {an}" for x in wide]
            elif m := pics_re.fullmatch(code):
                kind, no, ed, part, roman = m.groups()
                now = int(ed) == newest[(kind, no, part, roman)] and not it.get("inactive")
                tails = [""] if not part else ([f" Part {roman}", f" Part {len(roman)}"] if roman else [f" {part}"])
                name = f"PIC/S {code}"
                al = [f"{kind} {no}{e}{t}" for e in ([f"-{ed}", ""] if now else [f"-{ed}"]) for t in tails]
                if part and now:
                    al += [f"GMP {g}{t}" for g in ("Guide", "") for t in tails]
                    if roman:   # 안내서 이름만 친 말은 본문 두 편으로
                        wide = spread([f"{kind} {no}-{ed}", f"{kind} {no}", "GMP Guide", "GMP Guidelines"])
                al = spread([x.replace("  ", " ").strip() for x in al])
            else:
                continue
            out.append({"p": f"library/{v['slug']}/#lib-{it['id']}", "n": name, "t": it["title"],
                        "m": " | ".join(dict.fromkeys([name, *al, it["title_en"]])).lower(), "c": "",
                        **({"w": " | ".join(wide).lower()} if wide else {})})
    return sorted(out, key=lambda d: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", d["n"])])


def build_lookup_index(glossary_view: "dict[str, Any] | None",
                       raw_terms: "list[dict[str, Any]] | None",
                       firm_pages: "list[dict[str, Any]] | None",
                       clause_views: "list[dict[str, Any]] | None",
                       lang: str = DEFAULT_LANG,
                       firm_ko: "list[dict[str, Any]] | None" = None,
                       clause_docs: "dict[str, Any] | None" = None,
                       agencies: "list[dict[str, str]] | None" = None,
                       aliases: "dict[str, Any] | None" = None,
                       library: "list[dict[str, Any]] | None" = None) -> dict[str, Any]:
    is_ko = lang == DEFAULT_LANG
    raw_by_id = {t["id"]: t for t in (raw_terms or [])}
    terms: list[dict[str, Any]] = []
    for g in (glossary_view or {}).get("groups", []):
        for t in g["terms"]:
            raw = raw_by_id.get(t["id"], {})
            names = [t["term"], t.get("term_sub") or ""]
            if is_ko:
                names += [raw.get("term_en") or ""] + list(raw.get("aliases") or [])
            else:
                names += list(t.get("aliases") or [])
            terms.append({
                "id": t["id"], "n": t["term"], "s": t.get("term_sub") or "",
                "e": _lookup_first_sentence(t.get("easy") or ""),
                "m": " | ".join(x for x in dict.fromkeys(names) if x).lower(),
                "q": t.get("case_q") or "", "c": int(t.get("case_findings") or 0),
                "r": [{"id": r["id"], "n": r["label"]} for r in (t.get("related") or [])[:5]],
                "g": [r["label"] for r in (t.get("reg_refs") or [])[:3]],
            })
    firms = [{"slug": f["slug"], "n": f["name"], "d": f["doc_count"],
              "f": f["finding_count"], "a": f["agencies"], "l": f["last_seen"],
              "m": " | ".join(dict.fromkeys([f["name"], f["key"]])).lower()}
             for f in sorted(firm_pages or [], key=lambda x: x["slug"])]
    clauses = [{"slug": c["slug"], "n": c["code"], "t": c.get("title_en") or "",
                "d": c["documents"], "f": c["findings"],
                "m": " | ".join([c["code"], c["section"], c.get("title_en") or ""]).lower(),
                "r": [{"id": x["id"], "n": x["label"]} for x in (c.get("terms") or [])[:5]]}
               for c in sorted(clause_views or [], key=lambda x: x["slug"])]
    out = {"schema": "grm-lookup/v1", "lang": lang,
           "terms": terms, "firms": firms, "clauses": clauses}
    # [12-03] 한글 업체명 → 영문 검색어(data/firm_names_ko.json). 한국어판만 — /findings/ 검색이
    #   '화이자'를 'pfizer' 와 함께 찾는다(findings.js expandQuery). 영어판은 한글 이름이 필요 없다.
    # [12-25] 검색 화면용 칸 — 용어의 다른 표기(x) · 조항 원문 문서(docs) · 기관(agencies). 지적 검색
    #   (findings.js)은 x 를 용어를 알아보는 데만 쓴다: 'APR' 을 문장 찾는 말로 보내면 'April' 이 걸린다.
    extra = (aliases or {}).get("terms") or {}
    for t in terms:
        if extra.get(t["id"]):
            t["x"] = " | ".join(extra[t["id"]]).lower()
    if clause_docs and clause_docs.get("sources"):
        # c = 그 문서에 실제로 있는 조항 주소 조각(공백으로 이음) — 'Annex 1 8.35' 를 그 조항으로 바로 보낸다.
        out["docs"] = [{"p": d["path"], "n": d["code"], "t": d.get("title") or "",
                        "m": " | ".join([d["code"], *lookup_doc_aliases(d["source_key"], d["key"]),
                                         *([d["title"]] if d.get("title") else [])]).lower(),
                        "c": " ".join(c["href"].rstrip("/").rsplit("/", 1)[-1]
                                      for _d, c in clause_text_page.pages(
                                          {"sources": [{**sv, "docs": [d]}]}))}
                       for sv in clause_docs["sources"] for d in sv["docs"]]
    if lib := lookup_library_docs(library):
        out["docs"] = out.get("docs", []) + lib
    if agencies:
        by_v = (aliases or {}).get("agencies") or {}
        out["agencies"] = [{"v": a["v"], "n": a["n"], "p": a["path"],
                            "m": " | ".join(dict.fromkeys([a["n"], a["v"], *(by_v.get(a["v"]) or [])])).lower()}
                           for a in agencies]
    if is_ko and firm_ko:
        out["firm_ko"] = [{"k": list(r["ko"]), "q": list(r["q"])}
                          for r in firm_ko if r.get("ko") and r.get("q")]
    return out


SEARCH_WORDS_FILE = WEB_DIR / "data" / "search_synonyms.json"   # 통합 검색의 같은 뜻 표기 묶음(손으로 고친다)
FIRM_KO_EN_FILE = WEB_DIR / "data" / "firm_ko_en.json"
FIRM_COMMON_WORD_DOCS = 8   # 다른 업체의 문서 이만큼에 나오는 낱말은 이름의 앞말만으로 업체라 읽지 않는다


def _load_firm_pairs(p: Path = FIRM_KO_EN_FILE) -> "list[dict[str, Any]]":
    """국문·영문 이름이 확인된 국내 업체(경과 연결 정본). 파일이 없으면 빈 값.

    `s` = 주소까지 맞은 쌍만 True — 그 이름을 그대로 쳤을 때 함께 맨 위에 놓는다. 나머지는 나란히만 보인다."""
    if not p.exists():
        return []
    out = []
    for r in json.loads(p.read_text(encoding="utf-8")).get("firms") or []:
        out.append({"ko": r.get("ko") or "", "en": r.get("en") or "",
                    "k": [*(r.get("ko_keys") or []), *(r.get("en_keys") or [])],
                    "s": r.get("evidence") == "address"})
    return out


def firm_record_pairs(docs: "Callable[[str], int]", p: Path = FIRM_KO_EN_FILE) -> dict[str, dict[str, str]]:
    """조회 화면의 '식약처 기록 / FDA 기록' 링크 — {업체 키: {key: 갈 화면의 키, to: mfds|fda}}.

    정본에서 **번지까지 확인한**(evidence=address) 짝만, 두 쪽 키가 다 있을 때만. 키가 여럿이면 공개 문서가 많은 쪽으로."""
    if not p.exists():
        return {}
    out: dict[str, dict[str, str]] = {}
    for r in json.loads(p.read_text(encoding="utf-8")).get("firms") or []:
        ko, en = r.get("ko_keys") or [], r.get("en_keys") or []
        if r.get("evidence") != "address" or not ko or not en:
            continue
        out.update({k: {"key": max(en, key=docs), "to": "fda"} for k in ko})
        out.update({k: {"key": max(ko, key=docs), "to": "mfds"} for k in en})
    return out


FIRM_ALIASES_FILE = WEB_DIR / "data" / "firm_aliases.json"


def _load_firm_aliases(p: Path = FIRM_ALIASES_FILE) -> "list[dict[str, Any]]":
    """옛 이름·영문 이름·줄임말 → 자료에 적힌 이름(근거 주소가 있는 것만). `o` = 업체 칸에 옛 이름을 함께 적는다."""
    if not p.exists():
        return []
    d = json.loads(p.read_text(encoding="utf-8"))
    if d.get("schema") != "grm-firm-aliases/v1":
        raise ValueError(f"{p}: schema {d.get('schema')!r}")
    return [{"k": r["k"], "q": r["q"], **({"o": 1} if r["kind"] in ("former", "merged") else {}), **({"x": 1} if r.get("only") else {})}
            for r in d.get("names") or [] if r.get("source")]


def build_firm_names(documents: list[dict[str, Any]], firm_records: list[dict[str, Any]],
                     firm_ko: "list[dict[str, Any]] | None" = None,
                     pairs: "list[dict[str, Any]] | None" = None,
                     aliases: "list[dict[str, Any]] | None" = None) -> dict[str, Any]:
    """[2026-12-28] 통합 검색의 업체 이름표(assets/firm-names.json) — 공개 지적이 있는 업체 전부.

    lookup.json 에는 업체 페이지가 있는 업체(문서 2건 이상)의 대표 이름만 있어 나머지 업체는 이름으로 찾을 수
    없었다. firms = [표시 이름, [업체 키…], 지적 수], common = 다른 업체의 글에도 흔한 이름 앞말('대한'·'oral')."""
    names: dict[str, dict[str, int]] = {}
    keys: dict[str, set[str]] = {}
    count: dict[str, int] = {}
    word_docs: dict[str, dict[str, int]] = {}
    token_re = re.compile(r"[a-z]{2,}|[가-힣]{2,}")
    for d in (*documents, *firm_records):
        raw = d.get("firm_key") or ""
        key = _canonical_firm_key(raw)
        name = (d.get("firm_name") or "").strip()
        if not key or not name:
            continue
        names.setdefault(key, {})
        names[key][name] = names[key].get(name, 0) + 1
        keys.setdefault(key, set()).add(raw)
        count[key] = count.get(key, 0) + firm_doc_findings(d)
        text = " ".join([d.get("gist") or "", *(
            f"{f.get('text_ko') or ''} {f.get('text_orig') or ''}" for f in d.get("findings") or [])])
        for w in set(token_re.findall(text.lower())):
            by = word_docs.setdefault(w, {})
            by[key] = by.get(key, 0) + 1
    firms = []
    heads: dict[str, set[str]] = {}
    for key in sorted(names):
        name = max(names[key], key=lambda n: (names[key][n], len(n), n))
        firms.append([name, sorted(keys[key]), count[key]])
        core = _FIRM_SORT_PREFIX.sub("", name).strip().lower()
        for w in token_re.findall(core):
            for x in ({w, w[:2], w[:3], w[:4]} if "가" <= w[0] <= "힣" else {w}):
                heads.setdefault(x, set()).add(key)
    common = sorted(w for w, own in heads.items()
                    if sum(n for k, n in (word_docs.get(w) or {}).items() if k not in own)
                    >= FIRM_COMMON_WORD_DOCS)
    return {"schema": "grm-firm-names/v1", "firms": firms, "common": common,
            "ko": [{"k": list(r["ko"]), "q": list(r["q"])} for r in firm_ko or [] if r.get("ko") and r.get("q")],
            "pairs": list(pairs or []), "alias": list(aliases or [])}


# ── [용어사전 낱개] 검색 유입용 per-term 페이지의 SEO 파생(결정론 — 값 무변형 절단·조립) ──
# 색인 페이지 1건으로는 226 어가 URL 하나에 묶여 "OOS 뜻" 같은 실제 검색어에 걸릴 대상이
# 없다. 용어당 페이지를 내고 각각에 description·JSON-LD 를 준다. 문구는 **생성하지 않고**
# 정본(easy_ko)을 자른다 — LLM 슬롯 아님.
_GLOSSARY_META_MAX = 155


def glossary_term_description(term: dict[str, Any], tr: Translator = _KO) -> str:
    """meta description — easy_ko 를 어절 경계에서 절단(정본 무변형·now()/난수 0).

    155 자를 넘으면 마지막 공백까지만 남기고 말줄임표를 붙인다. 공백이 없으면(붙여쓴 긴
    한 덩어리) 그냥 자른다 — 한글은 어절이 짧아 실제로는 거의 항상 공백이 있다.

    [SERP 차별화] 뷰모델 입력(term 에 case_findings>0, glossary_cases.json 실측치)이면
    사례 건수 문장을 뒤에 덧붙인다 — "X 뜻" 검색 결과에서 정의만 있는 사전류와 달리
    실제 지적사례가 연결된 사전임이 스니펫에 드러나야 클릭을 딴다(GSC 실측: 평균 순위
    9.4·CTR 2%). 정의부가 항상 앞이라 기존 접두 계약이 유지되고, 전체 길이는 접미사를
    포함해 상한을 지킨다. 원본 glossary.json(raw)에는 case_findings 가 없으므로 raw
    입력에서는 기존과 byte 동일하다. DefinedTerm JSON-LD 의 description 은 이 함수를
    쓰지 않는다 — 구조화 데이터의 정의문은 순수 정의(easy_ko)로 남아야 한다.
    """
    text = " ".join((term.get("easy") or term.get("easy_ko") or "").split())
    try:
        case_findings = int(term.get("case_findings") or 0)
    except (TypeError, ValueError):
        case_findings = 0
    suffix = (" " + tr("실제 지적사례 {n}건과 공식 출처를 함께 정리했습니다.",
                       n=f"{case_findings:,}")
              if case_findings > 0 else "")
    budget = _GLOSSARY_META_MAX - len(suffix)
    if len(text) > budget:
        cut = text[:budget]
        head, sep, _ = cut.rpartition(" ")
        text = (head if sep else cut).rstrip(" ,·") + "…"
    return text + suffix


# [SERP 절단] 구글은 제목을 픽셀 폭으로 자른다. 초기 제목은 영문 정식명을 통째로 넣어
# `{한글}({영문 정식명}) 뜻 · GRM 규제 용어사전` 이었는데, 영문 정식명 안에 약어가 괄호로
# 들어 있는 용어가 226 중 51 개라 제목이 **이중 괄호 + 장문**이 됐다(최대 94 자·45 자 초과
# 69 개). 그 결과 사용자가 실제로 친 검색어 토큰이 절단선 뒤로 밀린다 — 예:
#   "capa 뜻" → 시정 및 예방조치(Corrective and Preventive Action (CAPA)) 뜻 · GRM 규제…
#                                                          ^^^^ 여기가 잘려 CAPA 가 안 보인다
# 그래서 제목에는 **검색어가 되는 짧은 형태**(약어가 있으면 약어)만 남긴다. 영문 정식명은
# h1·본문·JSON-LD 에 그대로 있으므로 정보 손실이 아니라 제목에서만 접는 것이다.
_GLOSSARY_ACRONYM = re.compile(r"^[A-Z][A-Za-z0-9./-]{1,9}$")


def glossary_title_en(term_ko: str, term_en: str) -> str:
    """제목 괄호에 넣을 짧은 영문 — 없으면 빈 문자열(괄호 자체를 생략).

    ① 한글 용어에 이미 괄호가 있으면(`품질관리부서(QCU)`·`공조(공기처리)`) 아무것도 붙이지
       않는다 — 붙이면 `A(B)(C)` 꼴 이중 괄호가 된다.
    ② 영문 안 괄호가 약어면(`… (CAPA)`·`… (APS, Media Fill)`) 그 약어를 쓴다. 약어 판정은
       대문자로 시작하고 **첫 글자 뒤에도 대문자가 있는** 짧은 토큰 — `(or Lot)`·
       `(Non-viable)` 같은 일반어 괄호를 배제한다.
    ③ 그 외에는 괄호구를 제거한 본문을 쓴다(`Total Particle (Non-viable) Monitoring`
       → `Total Particle Monitoring`). 뒤에 `/` 이형이 붙으면 첫 이름만 남긴다.
    """
    if "(" in term_ko:
        return ""
    for inner in re.findall(r"\(([^()]*)\)", term_en):
        head = inner.split(",")[0].strip()
        if _GLOSSARY_ACRONYM.match(head) and any(c.isupper() for c in head[1:]):
            return head
    base = re.sub(r"\s*\([^()]*\)", "", term_en).split("/")[0].strip()
    return base or term_en.strip()


# ── [용어사전 낱개 — 순위] 실제 지적사항 인용 ────────────────────────────────────
# 용어 페이지 본문이 390~530 자뿐이라 "정의 한 줄짜리 사전"과 구별되지 않는다(GSC 실측
# 2026-08-17: 용어 쿼리 평균순위 9~11). 우리에게만 있는 자산 — 실제 규제 지적 문장 —
# 은 정작 "N 건 보기" 링크의 **숫자로만** 실려 있었다. 그 문장을 본문에 싣는다.
#
# 정직성 규율(이게 이 기능의 전부다):
#   · 표시 문구는 "이 용어가 등장한 실제 지적사항" — **이 용어에 관한** 지적이라고 하지
#     않는다. 인용문 안에 토큰이 그대로 보이므로 독자가 즉시 검증할 수 있는 주장만 한다.
#   · 업체명은 싣지 않는다. 용어 페이지는 용어를 설명하는 곳이고, 업체는 링크로 잇는
#     문서 페이지의 주제다 — 실명 기록 표면을 127 장 더 만들지 않는다.
#   · 원천은 커밋된 `findings_docs.json` 이다. 렌더러는 네트워크를 타지 않는다.
#
# 후보를 그냥 상위 N 개 뽑으면 안 되는 이유(실측으로 셋 다 발생했다):
#   ① 문서 단위 검색 상위가 최신순이라 **OOS·CAPA·시정조치·가독성·GMP 다섯 용어에서
#      같은 문서가 1 위**였다 → 123 장에 같은 본문이 깔린다.
#   ② `21 CFR 211.22` 류 규제 상용구가 문서마다 반복돼 **한 용어에 똑같은 문장 3 개**가
#      뽑혔다 → 여러 문서에 반복되는 문장형을 보일러플레이트로 보고 배제한다.
#   ③ `제조, 가공, 포장 또는 보관` 열거에 걸린 설비 조항이 `포장` 사례로 뽑혔다 →
#      토큰이 **열거 안에만** 있으면 우연한 언급이라 배제한다.
_GLOSSARY_CASE_MIN = 2          # 2 건도 못 채우면 섹션 자체를 내지 않는다(빈약한 것보다 없는 게 낫다)
_GLOSSARY_CASE_MAX = 4          # 기관당 한 건 — 식약처·FDA·그 밖 2 곳까지
_GLOSSARY_AGENCY_ORDER = ("MFDS", "FDA")   # 그 밖의 기관(HC·EMA·MHRA …)은 이름순
_GLOSSARY_QUOTE_MIN = 60
_GLOSSARY_QUOTE_MAX = 300
_GLOSSARY_BOILER_DOCS = 4       # 문장형이 이 수 이상의 문서에 반복되면 규제 상용구
_GLOSSARY_SENT_SPLIT = re.compile(r"(?<=다\.)\s*|(?<=[.!?])\s+")
_GLOSSARY_SHAPE_STRIP = re.compile(r"[\d(){}\[\]§·,．、\s]+")
_GLOSSARY_ENUM_L = re.compile(r"(?:[,·]|또는|및)\s*$")
_GLOSSARY_ENUM_R = re.compile(r"^\s*(?:[,·]|또는|및)")


def _glossary_sentences(text: str) -> list[str]:
    return [s.strip() for s in _GLOSSARY_SENT_SPLIT.split(text or "") if s.strip()]


def _glossary_shape(sentence: str) -> str:
    """상용구 판정 키 — 숫자·괄호·조문기호·공백을 지운 앞부분(번역 차이는 남는다)."""
    return _GLOSSARY_SHAPE_STRIP.sub("", sentence)[:80]


def _glossary_incidental(sentence: str, token: str) -> bool:
    """토큰이 열거(`제조, 가공, 포장 또는 보관`) 안에만 있으면 우연한 언급이다."""
    for m in re.finditer(re.escape(token), sentence, flags=re.IGNORECASE):
        left = sentence[max(0, m.start() - 8):m.start()]
        right = sentence[m.end():m.end() + 8]
        if not (_GLOSSARY_ENUM_L.search(left) and _GLOSSARY_ENUM_R.match(right)):
            return False
    return True


# 같은 약어가 지적 본문에서 다른 뜻으로도 쓰이는 것(findings_docs 의 '한글(약어)' 표기로 잼, 2026-12-24).
# CCS=용기·마개 시스템, PM=인원 모니터링, SPF=자외선차단지수, VMP=무균 동물용의약품, CM=상호인정 회원국(CMS).
_GLOSSARY_HOMONYM_ACRONYMS = frozenset({"CCS", "PM", "SPF", "VMP", "CM"})
_GLOSSARY_PAREN = re.compile(r"\s*\([^()]*\)")
_GLOSSARY_PAREN_ACRONYM = re.compile(r"\s*\([A-Z][A-Za-z0-9/-]*[A-Z][A-Za-z0-9/-]*\)$")
_GLOSSARY_KO_SPLIT = re.compile(r"·(?![^()]*\))")     # 괄호 밖의 가운뎃점만 — '(Class I·II·III)' 는 쪼개지 않는다


def _glossary_ko_heads(term: dict[str, Any]) -> list[str]:
    """국문 표제어 분절. 괄호는 약어일 때만 뗀다 — '책임자(responsible person)' 에서 떼면 아무 책임자나 걸린다."""
    return [_GLOSSARY_PAREN_ACRONYM.sub("", h).strip()
            for h in _GLOSSARY_KO_SPLIT.split(term.get("term_ko") or "")]
_GLOSSARY_NAME_STRIP = re.compile(r"[\s·\-]")


# 글자는 같지만 다른 말인 자리 — '사+용기+한', '보장하기 위해'·'품질을 위해' 는 용기·위해(harm)가 아니다.
_GLOSSARY_KO_NOT_AFTER = {"용기": "(?<!사)", "위해": "(?<!기 )(?<![을를] )(?<!기)"}


def _glossary_token_in(sentence: str, token: str, names: "list[str] | tuple[str, ...]" = ()) -> bool:
    """토큰이 **그 낱말로** 문장에 있는가. 글자 일부로 찾으면 IQ 가 technique 에, TOC 가 protocol 에 걸린다.

    한글 토큰은 뒤에 조사가 붙으므로 앞만 본다 — 앞에 한글이 붙으면 다른 말이다(공정+성능적격성평가,
    오염+관리전략). 세 글자 이하는 합성어가 흔해 종전대로 둔다. 영문은 앞이 낱말 경계여야 하고,
    대문자로 시작하면 뒤도 경계(굴절 어미만 허용), 소문자 q 는 어간(`falsif`)이라 뒤를 열어 둔다.
    대문자 둘 이상인 약어는 대소문자까지 같아야 한다. 뜻이 여럿인 약어는 용어 이름이 같은 문장에 있어야 한다.
    """
    if not token.isascii():
        ahead = "(?<![비미])" if len(token) <= 3 else "(?<![가-힣0-9])"      # 비+멸균, 제3+자가 사용
        ahead += _GLOSSARY_KO_NOT_AFTER.get(token, "")
        return bool(re.search(ahead + re.escape(token), sentence, re.IGNORECASE))
    acronym = " " not in token and sum(ch.isupper() for ch in token) >= 2
    suffix = "s" if acronym else "s|es|d|ed|ing|ly"
    tail = rf"(?:{suffix})?(?![A-Za-z0-9])" if token[:1].isupper() or token in names else ""
    if not re.search(r"(?<![A-Za-z0-9])" + re.escape(token) + tail, sentence,
                     flags=0 if acronym else re.IGNORECASE):
        return False
    if token.casefold() == "performance qualification":      # process performance qualification(PPQ)은 다른 용어다
        return bool(re.search(r"(?<!process )\bperformance qualification", sentence, re.IGNORECASE))
    if token in _GLOSSARY_HOMONYM_ACRONYMS:
        flat = _GLOSSARY_NAME_STRIP.sub("", sentence).casefold()
        return any(_GLOSSARY_NAME_STRIP.sub("", n).casefold() in flat for n in names)
    return True


def _glossary_term_names(term: dict[str, Any]) -> list[str]:
    """용어의 이름들(표제어 분절·별칭·영문명) — 약어 하나짜리 표기는 뺀다."""
    en = _GLOSSARY_PAREN.sub("", term.get("term_en") or "").strip()
    raw = [*_glossary_ko_heads(term), *(term.get("aliases") or []), en]
    return [n.strip() for n in raw if len(n.strip()) >= 3 and not re.fullmatch(r"[A-Z0-9/+-]+", n.strip())]


def _glossary_other_names(term: dict[str, Any], lang: str) -> list[str]:
    """표제어로 사례가 모자랄 때 쓰는 이름 — 그 언어의 별칭과 '설계 적격성평가' 처럼 띄어 쓴 표기."""
    names = _glossary_term_names(term)
    if lang != DEFAULT_LANG:
        return [n for n in names if n.isascii()]
    # 짧은 이름('책임자'·'기타 결함')은 흔한 말과 겹쳐 뺀다.
    hangul = [n for n in names if _HANGUL_RE.search(n) and len(_GLOSSARY_NAME_STRIP.sub("", n)) >= 5]
    return hangul + [f"{n[:-5]} {n[-5:]}" for n in hangul if n.endswith("적격성평가") and len(n) > 5 and n[-6] != " "]


def glossary_case_probes(term: dict[str, Any], case_q: str = "",
                         lang: str = DEFAULT_LANG) -> list[str]:
    """인용문에서 눈으로 확인 가능한 토큰만.

    한국어판은 사람이 검수한 q와 한글 표제어 분절을 쓴다. 영어판은 같은 문장에 실제로
    나타날 영문 q/표제어만 쓴다. 한국어 탐침이 영어 원문을 고르는 일을 허용하면, 화면의
    인용이 링크의 영문 검색어를 입증하지 못한다.
    """
    out: list[str] = []
    candidates = ([case_q, term.get("term_en") or ""] if lang != DEFAULT_LANG
                  else [case_q, *_glossary_ko_heads(term)])
    for cand in candidates:
        cand = (cand or "").strip()
        if len(cand) >= 2 and cand not in out:
            out.append(cand)
    m = re.search(r"\(([A-Z][A-Za-z0-9/-]{1,9})\)", term.get("term_en") or "")
    # 괄호 안이 약어(대문자 둘 이상)나 'Non-viable' 같은 말일 때만 — '(Korea)'·'(Gijunseo)' 는 용어가 아니다.
    if m and m.group(1) not in out and (sum(ch.isupper() for ch in m.group(1)) >= 2 or "-" in m.group(1)):
        out.append(m.group(1))
    return out


def load_glossary_case_curation(path: Path = GLOSSARY_CASE_CURATION_FILE) -> dict[str, dict[str, list[str]]]:
    """용어별 인용 편집 정본 → {"drop": {용어 id: [finding_id …]}, "first": {…}}. 파일이 없으면 빈 값.

    자동 선별은 낱말이 들어 있는지만 본다 — 낱말은 맞는데 다른 이야기인 문장(예: 방충·방서에
    동물 사료 오염)은 사람이 읽어야 걸러진다. drop 은 그 용어에서만 빼고 다른 용어에는 그대로 쓴다."""
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {k: {tid: list(ids) for tid, ids in (data.get(k) or {}).items()} for k in ("drop", "first")}


# 업체 이름 — 'A LLC dba B' 는 A·B 둘 다, 법인 꼬리(Inc.·LLC·(주))를 뗀 줄기까지 본다.
_GLOSSARY_FIRM_ALIAS_SPLIT = re.compile(
    r"[\s,(;/]*(?<![A-Za-z0-9])(?:d\.?/?b\.?/?a|a/?k/?a|f/?k/?a|doing business as|formerly(?: known as)?)"
    r"(?![A-Za-z0-9])[\s.,:]*", re.IGNORECASE)
_GLOSSARY_FIRM_TAIL = re.compile(
    r"[\s,]+(?:Inc|LLC|L\.L\.C|Ltd|Limited|Corp|Corporation|Co|Company|LP|L\.P|PLC|GmbH|AG|S\.?A|S\.?p\.?A"
    r"|S\.?r\.?l|B\.?V|N\.?V|KG|Pvt|Private|Pty|PLLC|P\.?C)\.?$", re.IGNORECASE)
_GLOSSARY_FIRM_KEY = 3          # 이름 색인의 앞 글자 수 — 이보다 짧은 줄기('AQ')는 흔한 약어와 겹쳐 보지 않는다


def _glossary_firm_names(firm_name: str) -> set[str]:
    """업체 표기 하나 → 문장에서 찾을 이름들(전체 · dba 앞뒤 · 법인 꼬리를 뗀 줄기)."""
    full = _html.unescape(firm_name or "").strip()
    names = {full, *(p.strip(" ,()") for p in _GLOSSARY_FIRM_ALIAS_SPLIT.split(full))}
    for name in list(names):
        stem = name
        while _GLOSSARY_FIRM_TAIL.search(stem):
            stem = _GLOSSARY_FIRM_TAIL.sub("", stem).strip(" ,")
        names.add(stem)
        # 한글 이름은 네 글자부터 — '보령'·'대원' 은 땅 이름·보통 말과 겹친다.
        hangul = name.replace("(주)", "").replace("주식회사", "").strip()
        if len(hangul) >= 4:
            names.add(hangul)
    return {n for n in names if len(n) >= _GLOSSARY_FIRM_KEY}


def _glossary_firm_matcher(documents: list[dict[str, Any]]) -> "Callable[[str], bool]":
    """문장에 **어느 업체든** 이름이 들어 있는지 보는 함수. 그 문서의 업체만 보면 다른 업체를 적은 문장이 샌다.

    이름 앞 세 글자로 색인해 문장마다 이름 수천 개를 훑지 않는다. 영문은 낱말 경계로 보고, 한 낱말짜리
    이름('Advanced'·'Compass')은 보통 말과 겹치므로 적힌 대로이거나 모두 대문자일 때만 업체로 본다.
    """
    by_head: dict[str, set[tuple[str, str]]] = {}
    for firm in {d.get("firm_name") or "" for d in documents}:
        for name in _glossary_firm_names(firm):
            folded = name.casefold()
            by_head.setdefault(folded[:_GLOSSARY_FIRM_KEY], set()).add((folded, name))
    memo: dict[str, bool] = {}

    def _edge(ch: str) -> bool:
        return not (ch.isascii() and ch.isalnum())

    def _scan(sentence: str) -> bool:
        text = sentence.casefold()
        for i in range(len(text) - _GLOSSARY_FIRM_KEY + 1):
            for folded, name in by_head.get(text[i:i + _GLOSSARY_FIRM_KEY], ()):
                end = i + len(folded)
                if (text.startswith(folded, i) and _edge(text[i - 1:i]) and _edge(text[end:end + 1])
                        and (" " in name or name in sentence or name.upper() in sentence)):
                    return True
        return False

    def names_a_firm(sentence: str) -> bool:
        if sentence not in memo:
            memo[sentence] = _scan(sentence)
        return memo[sentence]
    return names_a_firm


def build_glossary_case_excerpts(
    terms: list[dict[str, Any]],
    docs_payload: "dict[str, Any] | None",
    cases: "dict[str, dict[str, Any]] | None" = None,
    lang: str = DEFAULT_LANG,
) -> dict[str, list[dict[str, Any]]]:
    """{term_id: [인용 …]} — 결정론(입력 순서 고정·now()/난수 0·네트워크 0).

    희소한 용어부터 배정한다. 흔한 용어가 먼저 집어가면 사례가 몇 건뿐인 용어가 빈손이
    되는데, 반대로 하면 양쪽 다 채워진다(finding 은 용어 간 중복 배정하지 않는다 —
    같은 문장이 여러 페이지에 실리면 중복 본문이다).
    """
    documents = (docs_payload or {}).get("documents") or []
    if not documents or not cases:
        return {}

    # 문장 분할은 **한 번만** 한다. 용어마다 다시 쪼개면 21,347 건 × 226 어라 렌더·테스트가
    # 폭발한다(대량 페이지가 테스트 시간을 터뜨린 전례가 있다).
    # ★[2026-09-05] 소문자 접기도 같은 이유로 한 번만 한다. 종전엔 대조 루프 안에서
    #   `sent.casefold()` 를 **용어 242 개마다 다시** 계산했다(문장 수 × 242 회). 영문
    #   발췌가 더해져 이 함수가 렌더당 두 번 돌게 되자 단일 렌더가 10.4s → 22.9s 가 됐고
    #   CI 가 20 분 상한에서 잘렸다. 접은 문자열을 색인에 함께 실어 두면 동작은 그대로고
    #   비용만 빠진다(대조 결과는 바이트 동일 — 골든이 지킨다).
    shape_docs: dict[str, set[str]] = {}
    index: list[tuple[dict[str, Any], str, list[str]]] = []   # (doc, finding_id, 문장들)
    for doc in documents:
        # 영문 사례 정본의 모집단(p_orig_lang=en) 밖 문서에서 인용을 보태면, 카드의
        # 링크·건수와 인용이 서로 다른 세계를 말하게 된다. `finding_body(..., "en")`의
        # 한국어 fallback은 일반 영문 화면에는 유용하지만 여기서는 허용하지 않는다.
        if lang != DEFAULT_LANG and not doc_is_english(doc):
            continue
        for finding in doc.get("findings") or []:
            sents = [s for s in _glossary_sentences(finding_body(finding, lang))
                     if _GLOSSARY_QUOTE_MIN <= len(s) <= _GLOSSARY_QUOTE_MAX]
            if not sents:
                continue
            for sent in sents:
                shape_docs.setdefault(_glossary_shape(sent), set()).add(doc["document_id"])
            index.append((doc, finding.get("finding_id") or "", sents))
    boiler = {k for k, v in shape_docs.items() if len(v) >= _GLOSSARY_BOILER_DOCS}
    # 문장과 **접은 사본**을 짝으로 싣는다(대조는 접은 쪽, 표시·우연언급 판정은 원문 쪽).
    index = [(doc, fid, [(s, s.casefold()) for s in sents
                         if _glossary_shape(s) not in boiler])
             for doc, fid, sents in index]

    curation = load_glossary_case_curation()
    names_a_firm = _glossary_firm_matcher(documents)      # 용어에 걸린 문장만 본다(전 문장을 훑지 않는다)

    def _candidates(term: dict[str, Any]) -> list[dict[str, Any]]:
        probes = glossary_case_probes(
            term, ((cases or {}).get(term["id"]) or {}).get("q", ""), lang)
        found = _scan(term, probes)
        if len(found) < _GLOSSARY_CASE_MIN:        # 표제어로 모자랄 때만 사람이 정해 둔 다른 이름으로 다시
            extra = [n for n in _glossary_other_names(term, lang) if n not in probes]
            if extra:
                found = _scan(term, [*probes, *extra])
        return found

    def _scan(term: dict[str, Any], probes: list[str]) -> list[dict[str, Any]]:
        probes_cf = [(p, p.casefold()) for p in probes]
        names = _glossary_term_names(term)
        found: list[dict[str, Any]] = []
        seen_docs: set[str] = set()
        for doc, fid, sents in index:              # 문서당 최대 1 건 — 한 문서로 도배 금지
            if doc["document_id"] in seen_docs:
                continue
            for sent, sent_cf in sents:
                tok = next((p for p, p_cf in probes_cf
                            if p_cf in sent_cf and _glossary_token_in(sent, p, names)
                            and not _glossary_incidental(sent, p)), None)
                if tok and not names_a_firm(sent):
                    found.append({"quote": sent, "token": tok,
                                  "agency": doc.get("agency") or "",
                                  "source": doc.get("source") or "",
                                  "published_date": doc.get("published_date") or "",
                                  "doc_href": f"findings/doc/{doc['slug']}/",
                                  "finding_id": fid})
                    seen_docs.add(doc["document_id"])
                    break
        # [UI 2단 후속 2026-11-13] 고르는 순서도 '짧고 온전한 것 먼저'로 — 종전엔 문서 순서대로
        # 앞의 2~3건을 가져가, 후보가 많아도 가림 표기((b)(4))가 박힌 문장이 먼저 뽑혔다(청정실).
        # 안정 정렬이라 같은 점수면 문서 순서 그대로(결정론). 문서당 1건 규칙은 위에서 이미 지켰다.
        found.sort(key=_glossary_quote_read_key)
        return found

    pool = {t["id"]: _glossary_apply_curation(t["id"], _candidates(t), curation) for t in terms}
    used: set[str] = set()
    used_quotes: set[str] = set()      # finding 이 달라도 문장이 같을 수 있다(실측) — 문장으로도 막는다
    out: dict[str, list[dict[str, Any]]] = {}
    for tid in sorted(pool, key=lambda k: (len(pool[k]), k)):
        picked = _glossary_pick_by_agency(pool[tid], used, used_quotes)
        if len(picked) >= _GLOSSARY_CASE_MIN:
            out[tid] = picked
    _glossary_spread_agencies(out, pool, curation["first"])
    return out


def _glossary_spread_agencies(picked: dict[str, list[dict[str, Any]]], pool: dict[str, list[dict[str, Any]]],
                              first: dict[str, list[str]]) -> None:
    """같은 기관 인용이 두 건인 용어에, 다른 용어가 먼저 가져간 다른 기관 인용을 돌려준다(`picked` 를 고친다).

    희소한 용어부터 고르므로 EMA·MHRA 처럼 건수가 적은 기관의 문장은 먼저 고른 용어가 셋째·넷째 인용으로
    가져가고, 뒤 용어는 후보가 있는데도 같은 기관 두 건이 된다. 가져간 용어가 ① 같은 기관의 남은 후보로
    바꿀 수 있거나 ② 그 인용을 빼도 최소 건수와 기관 구성이 지켜질 때만 옮긴다. 사람이 앞세운(first) 인용은 두고,
    어느 쪽도 안 되면 그대로 둔다.
    """
    def holders(c: dict[str, Any]) -> list[str]:
        return [t for t in dict.fromkeys((by_id.get(c["finding_id"]), by_quote.get(c["quote"]))) if t]

    def swap(tid: str, old: dict[str, Any], new: "dict[str, Any] | None") -> None:
        del by_id[old["finding_id"]], by_quote[old["quote"]]
        rows = [c for c in picked[tid] if c is not old]
        if new:
            by_id[new["finding_id"]] = by_quote[new["quote"]] = tid
            rows.append(new)
        picked[tid] = sorted(rows, key=lambda c: _glossary_agency_rank(c["agency"]))

    def release(c: dict[str, Any], owner: str) -> bool:
        rows = [r for r in picked[owner] if r["finding_id"] == c["finding_id"] or r["quote"] == c["quote"]]
        if len(rows) != 1 or rows[0]["finding_id"] in (first.get(owner) or ()):
            return False
        held = rows[0]
        spare = next((r for r in pool[owner] if r["agency"] == held["agency"] and not holders(r)
                      and r["finding_id"] != c["finding_id"] and r["quote"] != c["quote"]), None)
        if spare is None and len(picked[owner]) <= _GLOSSARY_CASE_MIN:
            return False
        swap(owner, held, spare)
        return True

    by_id = {c["finding_id"]: t for t, rows in picked.items() for c in rows}
    by_quote = {c["quote"]: t for t, rows in picked.items() for c in rows}
    for tid in list(picked):
        agencies = [c["agency"] for c in picked[tid]]
        if len(set(agencies)) == len(agencies):
            continue
        others = sorted((c for c in pool[tid] if c["agency"] not in agencies),
                        key=lambda c: _glossary_agency_rank(c["agency"]))
        for cand in others:
            owners = holders(cand)
            if tid in owners or len(owners) > 1 or (owners and not release(cand, owners[0])):
                continue
            swap(tid, picked[tid][-1], cand)
            break


def _glossary_apply_curation(tid: str, cands: list[dict[str, Any]],
                             curation: dict[str, dict[str, list[str]]]) -> list[dict[str, Any]]:
    """drop 은 빼고("*" 면 통째로) first 는 적힌 순서대로 앞에 세운다(나머지는 읽기 쉬운 순서 그대로)."""
    drop = set(curation["drop"].get(tid) or ())
    if "*" in drop:                    # '범위'처럼 흔한 말 — 맞는 문장을 고를 수 없는 용어
        return []
    first = {fid: i for i, fid in enumerate(curation["first"].get(tid) or ())}
    return sorted((c for c in cands if c["finding_id"] not in drop),
                  key=lambda c: first.get(c["finding_id"], len(first)))


def _glossary_agency_rank(agency: str) -> tuple[int, str]:
    """기관 순서 — 식약처 → FDA → 그 밖(이름순). 한국 독자의 기준 규제기관이 맨 앞."""
    return (_GLOSSARY_AGENCY_ORDER.index(agency) if agency in _GLOSSARY_AGENCY_ORDER
            else len(_GLOSSARY_AGENCY_ORDER), agency)


def _glossary_pick_by_agency(cands: list[dict[str, Any]], used: set[str],
                             used_quotes: set[str]) -> list[dict[str, Any]]:
    """[2026-12-21] 기관마다 한 건씩, 식약처 → FDA → 그 밖 순으로 최대 `_GLOSSARY_CASE_MAX` 건.

    종전엔 읽기 쉬운 순으로 3 건을 골라 FDA 경고서한만 보였다(식약처 문서는 용어 118 개에
    나오는데도). 후보(`cands`)는 이미 '짧고 온전한 것 먼저'로 정렬돼 있으므로 기관 안에서는
    그 순서의 첫 번째를 쓴다. 기관 수가 모자라 `_GLOSSARY_CASE_MIN` 에 못 미치면(영문 트리는
    식약처 문서가 없다) 같은 기관의 다음 후보로 채우되 기관 순서 뒤에 붙인다 — 한 건짜리
    블록을 내지 않는 종전 규칙은 그대로다. `used`/`used_quotes` 는 호출 간 공유(중복 배정 금지)."""
    by_agency: dict[str, list[dict[str, Any]]] = {}
    for c in cands:
        if c["finding_id"] in used or c["quote"] in used_quotes:
            continue
        by_agency.setdefault(c["agency"], []).append(c)
    picked: list[dict[str, Any]] = []
    seen_q: set[str] = set()           # 기관이 달라도 같은 문장이 올 수 있다(실측) — 한 용어 안에서도 막는다
    for ag in sorted(by_agency, key=_glossary_agency_rank):
        if len(picked) == _GLOSSARY_CASE_MAX:
            break
        first = next((c for c in by_agency[ag] if c["quote"] not in seen_q), None)
        if first:
            picked.append(first)
            seen_q.add(first["quote"])
    if len(picked) < _GLOSSARY_CASE_MIN:
        rest = [c for ag in sorted(by_agency, key=_glossary_agency_rank)
                for c in by_agency[ag] if c not in picked and c["quote"] not in seen_q]
        for c in rest:
            if len(picked) >= _GLOSSARY_CASE_MIN:
                break
            if c["quote"] not in seen_q:
                picked.append(c)
                seen_q.add(c["quote"])
    if len(picked) >= _GLOSSARY_CASE_MIN:
        for c in picked:
            used.add(c["finding_id"])
            used_quotes.add(c["quote"])
    return picked


_GLOSSARY_REDACT_RE = re.compile(r"\(b\)\s*\(\d\)|\[redacted\]|\*{3,}|█", re.IGNORECASE)
_GLOSSARY_SENT_END_RE = re.compile(r"(다|함|음|됨|임|[.!?。])[\"'”’)\]]*$")


# 번역 잡음 표지 — 겹친 어미("관찰되었했다")·같은 말 중첩 괄호("무균공정(무균공정(…))").
_GLOSSARY_GARBLE_RE = re.compile(r"(?:었|았|웠|였)했다|\([^()]*\(")


def _glossary_quote_read_key(c: dict[str, Any]) -> tuple[int, int, int]:
    """(가림 표기 + 번역 잡음 수, 끝맺음 없음 0/1, 길이) — 작을수록 먼저 보이고 먼저 골린다."""
    q = c.get("quote") or ""
    return (len(_GLOSSARY_REDACT_RE.findall(q)) + len(_GLOSSARY_GARBLE_RE.findall(q)),
            0 if _GLOSSARY_SENT_END_RE.search(q.strip()) else 1,
            len(q))


# ── [내부 링크] 문서 본문 → 용어 페이지 자동 링크 ────────────────────────────────
# 용어 페이지 인바운드가 평균 4 개고 **45 개는 색인 페이지 1 개뿐**이다(2026-08-17 실측).
# 문서 페이지 3,202 장은 용어로 가는 링크를 하나도 갖고 있지 않았다 — 사이트에서 가장 많은
# 페이지 무리가 가장 얇은 페이지 무리로 권위를 전혀 흘려보내지 않고 있었다.
#
# 다만 본문에 링크를 뿌리면 안 된다. 규칙은 **희소한 용어 우선**이다:
#   · 페이지에 등장한 용어를 코퍼스 문서빈도(df) 오름차순으로 세워 상위 N 개만 링크한다.
#   · 그러면 `PUPSIT`·`CCIT` 같은 특수 용어가 먼저 걸리고 `품질`·`제조` 처럼 어디에나 있는
#     말은 자연히 밀린다 — 손으로 불용어 목록을 적을 필요가 없다(손목록은 반드시 낡는다).
#   · 링크가 필요한 건 인바운드 1 개짜리 롱테일 용어들인데, 희소 우선이 정확히 그 쪽이다.
#   · 한 페이지에서 한 용어는 **첫 등장 1 회만** 링크한다(같은 말에 반복 링크는 잡음).
#
# 원문 무결성: 텍스트는 한 글자도 바뀌지 않는다. escape 한 조각들 사이에 `<a>` 만 끼우고
# `Markup` 으로 돌려준다 — 태그를 벗기면 입력과 byte 동일이어야 한다(테스트가 검사).
_DOC_TERM_LINK_MAX = 8          # 한 문서 페이지에서 링크할 용어 수 상한
_DOC_TERM_MIN_LEN = 2
_LATIN_TOKEN = re.compile(r"^[A-Za-z0-9/-]+$")


def build_doc_term_link_index(
    terms: list[dict[str, Any]], lang: str = DEFAULT_LANG,
) -> list[tuple[str, str]]:
    """[(표면형, term_id)] — 읽는 언어의 표제어를 긴 것부터 고른다.

    한국어는 기존의 한글 표제어(및 영문 약어)만, 영어는 영문 표제어와 한글이 없는
    aliases만 쓴다. 영어 셸에 한국어 링크 라벨이 생기지 않게 표면형 단계에서 막는다.
    """
    surfaces: dict[str, str] = {}
    for t in terms:
        if lang == DEFAULT_LANG:
            # 한국어 출력의 기존 선정 규칙은 바이트까지 불변이어야 한다.
            cands = [p.strip() for p in (t.get("term_ko") or "").split("·")]
            # 괄호 속이 약어(대문자·숫자가 둘 이상, 또는 Rx)일 때만 — `(Korea)`·`(Non-viable)` 같은 한정어는 표기가 아니다.
            m = re.search(r"\(([A-Z][A-Za-z0-9/-]{1,9})\)", t.get("term_en") or "")
            if m and (len(re.findall(r"[A-Z0-9]", m.group(1))) >= 2 or m.group(1) == "Rx"):
                cands.append(m.group(1))
        else:
            cands = [str(t.get("term_en") or "").strip()]
            cands.extend(str(a).strip() for a in (t.get("aliases") or [])
                         if not _HANGUL_RE.search(str(a)))
        for c in cands:
            if len(c) >= _DOC_TERM_MIN_LEN and c not in surfaces:
                surfaces[c] = t["id"]
    return sorted(surfaces.items(), key=lambda kv: (-len(kv[0]), kv[0]))


def build_doc_term_doc_freq(
    index: list[tuple[str, str]], documents: list[dict[str, Any]],
    lang: str = DEFAULT_LANG,
) -> dict[str, int]:
    """term_id → 그 용어가 등장한 문서 수. 희소도 판정의 유일한 근거(사람 목록 0)."""
    freq: dict[str, int] = {tid: 0 for _, tid in index}
    for doc in documents:
        # 한국어는 종전 `text_ko` 전용 정책을 byte까지 보존한다. 영어만 #13의
        # 언어 확정 뷰(`finding_body`)를 쓴다.
        blob = "\n".join(
            (f.get("text_ko") or "") if lang == DEFAULT_LANG else finding_body(f, lang)
            for f in doc.get("findings") or [])
        hit: set[str] = set()
        for surface, tid in index:
            if tid not in hit and _doc_term_find(blob, surface, lang=lang) >= 0:
                hit.add(tid)
        for tid in hit:
            freq[tid] += 1
    return freq


# ── [용어 페이지 보강 2026-12-11] 최근 지적 문서 · 조항 원문 · 관련 용어(역방향) ────────────
# 용어 낱개 페이지는 네이버 유입이 가장 큰 착지인데 본문이 짧다. 글을 늘리는 대신, 사이트가 이미
# 쓰는 스냅샷에서 **그 용어에 실제로 이어지는 것**을 빌드 때 뽑아 싣는다. 셋 다 "틀린 것을
# 싣느니 비운다"가 원칙이다.
#   ① 최근 지적 문서 — 지적 본문에 그 용어가 **문서 속 용어 링크와 같은 판정**(`_doc_term_find`:
#      낱말 경계·동사형 배제·한글 낱말 시작 규칙)으로 나온 문서 가운데 공개일이 가장 늦은 것.
#      · 사례 연결 정본(glossary_cases)에서 빠진 용어(너무 흔하거나 지적문에 안 나오는 개념어)는 건너뛴다.
#      · 문서의 `_GLOSSARY_RECENT_GENERIC` 넘게 나오는 말은 "최근 문서"가 그 말을 설명하지 못해 건너뛴다.
#      · 이미 '실제 지적 사례' 인용으로 보여 준 문서는 뺀다(같은 문서를 두 번 보이지 않는다).
#      · 업체명은 싣지 않는다(인용 블록과 같은 규율) — 기관·출처·공개일과 문서 링크만.
#   ② 조항 — 조항 페이지가 실제로 건 용어 링크의 역방향(glossary_clause_links.py) — 조항 페이지를 다 쓴 뒤 싣는다.
#   ③ 관련 용어(역방향) — 다른 용어가 사람이 고른 관련 목록에 이 용어를 넣었는데 이쪽엔 없는 것.
_GLOSSARY_RECENT_MIN = 2
_GLOSSARY_RECENT_MAX = 5
_GLOSSARY_RECENT_GENERIC = 0.15
_GLOSSARY_RELATED_TOTAL_MAX = 6
_GLOSSARY_WS = re.compile(r"\s+")
_GLOSSARY_POSTINGS_MEMO: "dict[Any, dict[str, list[int]]]" = {}


def _glossary_term_postings(terms: list[dict[str, Any]], documents: list[dict[str, Any]],
                            wanted: "set[str]", lang: str) -> "dict[str, list[int]]":
    """{term_id: [documents 안의 위치 …]} — 그 문서 본문에 용어 표면형이 `_doc_term_find` 로 나온 것.

    본문은 `build_doc_term_doc_freq`(문서 속 용어 링크)와 같다: 한국어 `text_ko`, 영어 `finding_body`.
    표면형 대조 앞에 공백을 지운 부분문자열 검사를 둔다 — 필요조건이라 결과를 바꾸지 않고(공백 접기
    매칭도 공백만 다르다) 정규식 경로로 가는 횟수만 줄인다. 같은 입력은 한 프로세스 안에서 한 번만 센다
    (테스트가 사이트를 수십 번 다시 짓는다)."""
    index = [(s, tid) for s, tid in build_doc_term_link_index(terms, lang) if tid in wanted]
    if not index or not documents:
        return {}
    ko = lang == DEFAULT_LANG
    blobs = ["\n".join((f.get("text_ko") or "") if ko else finding_body(f, lang)
                       for f in d.get("findings") or []) for d in documents]
    h = hashlib.sha1()
    for b in blobs:
        h.update(b.encode("utf-8", "surrogatepass"))
        h.update(b"\x00")
    key = (lang, h.hexdigest(), tuple(index))
    hit = _GLOSSARY_POSTINGS_MEMO.get(key)
    if hit is not None:
        return hit
    surf: "dict[str, list[tuple[str, str]]]" = {}
    for s, tid in index:
        surf.setdefault(tid, []).append((s, _GLOSSARY_WS.sub("", s) if ko else s.lower()))
    out: "dict[str, list[int]]" = {}
    for i, blob in enumerate(blobs):
        if not blob:
            continue
        tight = _GLOSSARY_WS.sub("", blob) if ko else blob.lower()
        for tid, pairs in surf.items():
            for s, pre in pairs:
                if pre in tight and _doc_term_find(blob, s, lang=lang) >= 0:
                    out.setdefault(tid, []).append(i)
                    break
    if len(_GLOSSARY_POSTINGS_MEMO) >= 4:
        _GLOSSARY_POSTINGS_MEMO.clear()
    _GLOSSARY_POSTINGS_MEMO[key] = out
    return out


def build_glossary_recent_docs(
    terms: list[dict[str, Any]],
    docs_payload: "dict[str, Any] | None",
    cases: "dict[str, dict[str, Any]] | None",
    excerpts: "dict[str, list[dict[str, Any]]] | None" = None,
    lang: str = DEFAULT_LANG,
) -> dict[str, list[dict[str, str]]]:
    """{term_id: [최근 지적 문서 …]} — 위 ① 의 규칙. 결정론(정렬 키 고정·now()/난수 0·네트워크 0).

    행은 기관·출처·공개일·문서 주소뿐이다. 영어 트리는 원문이 영어인 문서(`doc_is_english`)만 본다."""
    documents = (docs_payload or {}).get("documents") or []
    if not documents or not cases:
        return {}
    pool = [d for d in documents if lang == DEFAULT_LANG or doc_is_english(d)]
    wanted = {t["id"] for t in terms if t["id"] in cases}
    postings = _glossary_term_postings(terms, pool, wanted, lang)
    out: dict[str, list[dict[str, str]]] = {}
    for t in terms:
        tid = t["id"]
        hits = postings.get(tid) or []
        if not hits or len(hits) > _GLOSSARY_RECENT_GENERIC * len(pool):
            continue
        shown = {c.get("doc_href") for c in (excerpts or {}).get(tid, [])}
        rows: list[dict[str, str]] = []
        for d in sorted((pool[i] for i in hits),
                        key=lambda d: (d.get("published_date") or "", d["document_id"]), reverse=True):
            href = f"findings/doc/{d['slug']}/"
            if not d.get("published_date") or href in shown:
                continue
            rows.append({"agency": d.get("agency") or "", "source": d.get("source") or "",
                         "published_date": d["published_date"], "doc_href": href})
            if len(rows) == _GLOSSARY_RECENT_MAX:
                break
        if len(rows) >= _GLOSSARY_RECENT_MIN:
            out[tid] = rows
    return out


def glossary_related_back(terms: list[dict[str, Any]]) -> dict[str, list[str]]:
    """{term_id: [이 용어를 관련 용어로 꼽았지만 이쪽 목록엔 없는 용어 id …]} — id 순(결정론)."""
    known = {t["id"] for t in terms}
    back: dict[str, set[str]] = {}
    for t in terms:
        for r in t.get("related") or []:
            if r in known and r != t["id"]:
                back.setdefault(r, set()).add(t["id"])
    return {t["id"]: sorted(back.get(t["id"], set()) - set(t.get("related") or []))
            for t in terms}


# [오탐 차단] 한글은 낱말 경계가 없어 표면형이 **명사가 아닌 자리**에도 걸린다. 27 개
# 짧은 한글 표면형을 실제 문맥과 함께 전수로 읽어 보니 위험은 두 갈래뿐이었고, 둘 다
# 손목록 없이 규칙으로 잡힌다(손목록은 반드시 낡는다):
#   ① 목적구·목적어 — `…하기 위해`(위해=harm 아님)·`…을 기록`·`…를 제조`
#   ② 동사 용법 — `기록하고`·`제조된`·`교정되지`(대부분의 한자어 명사가 `하다/되다` 를 붙는다)
# 조사 결합률로 가르려던 시도는 실패했다(`품질관리` 0.7%·`일탈` 8.4% — 복합명사라 조사가
# 안 붙는다). 앞뒤 두 글자만 보는 이 규칙이 실측 11/11 정확했다.
_DOC_TERM_PRE_VERBISH = re.compile(r"(?:기|을|를)\s$")
_DOC_TERM_POST_VERBISH = re.compile(r"^(?:하|되|한|된|할|합|됩)")


def _doc_term_is_verbish(text: str, start: int, end: int) -> bool:
    """그 자리가 명사가 아니라 목적구/동사 용법이면 True(링크하지 않는다)."""
    return bool(_DOC_TERM_PRE_VERBISH.search(text[max(0, start - 2):start])
                or _DOC_TERM_POST_VERBISH.match(text[end:end + 2]))


@functools.lru_cache(maxsize=4096)
def _doc_term_pattern(surface: str, ignore_case: bool) -> "re.Pattern[str]":
    """낱말 경계 패턴 — **표면형당 한 번만** 컴파일한다.

    ★[2026-09-05] 종전에는 `_doc_term_find` 안에서 매 호출마다 `re.compile` 했다.
      영어 경로가 생기면서 표면형 351개 × 문서 3,305장 = 116만 회가 됐고, 문서 빈도
      계산이 **한국어 2.9s / 영어 40.7s** 로 벌어졌다(같은 일인데 14배). CI 전체가
      15m50s → 29m28s 로 늘어 30분 상한에 닿았다 — 상한을 올리기 전에 이유를 재니
      알고리즘이 아니라 컴파일 반복이었다. 판정 결과는 그대로다(패턴이 같다).
    """
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(surface)}(?![A-Za-z0-9])",
                      re.IGNORECASE if ignore_case else 0)


# [띄어쓰기 무시 2026-11-16] 한글 매칭이 글자 그대로라 띄어쓰기만 다른 표기를 못 이었다
# (번역문 실측: `무균공정`↔"무균 공정" 480건·`공정관리`↔"공정 관리" 315건·`컴퓨터화 시스템`↔
# "컴퓨터화시스템" 274건 등 138개 표기). 별칭을 표기마다 더하는 대신 매칭에서 공백을 접는다.
# 오탐을 막는 경계:
#   · 표면형에 이미 있는 한글 사이 공백은 "있어도 없어도"(`교육 훈련`↔"교육훈련").
#   · 공백이 없던 자리에 공백을 허용하는 건 **양쪽이 모두 한글 2음절 이상**일 때만
#     (`무균|공정`·`안정성|시험`). 그래서 3음절 이하 표면형(`수율`·`시험법`)은 종전 그대로
#     글자 일치만 본다 — 1음절 조각(`안|정성`)이 앞 낱말 꼬리에 붙는 오탐을 원천 차단.
#   · 허용하는 공백은 한 칸(스페이스·NBSP)뿐. 줄바꿈·여러 칸은 다른 문장 조각으로 본다.
#   · 낱말 시작 규칙(앞 글자가 한글이면 건너뜀)·동사형 배제는 **실제 매치 범위**에 그대로 건다.
_DOC_TERM_SPACE = "[  ]?"
# 띄어쓰기 무시를 **끄는** 표면형(글자 그대로 일치만 유지). 한 줄에 하나, 사유 주석 필수.
# 2026-11-16 #1773: '위험 평가' 표제 충돌이 정리돼(risk-evaluation 표제 → '위험 판정',
# '위험평가' → risk-assessment 별칭) 예외가 필요 없어졌다. 장치는 남겨 둔다.
_DOC_TERM_SPACE_FOLD_DENY: frozenset = frozenset()


def _is_hangul_char(c: str) -> bool:
    return "가" <= c <= "힣"


@functools.lru_cache(maxsize=4096)
def _doc_term_ko_space_pattern(surface: str) -> "re.Pattern[str] | None":
    """띄어쓰기를 무시하는 한글 표면형 패턴. 공백을 접을 자리가 없으면 None(글자 일치 경로)."""
    if surface in _DOC_TERM_SPACE_FOLD_DENY:
        return None
    tight = re.sub(r"\s+", "", surface)
    # 각 글자 뒤의 공백 허용 여부: 원래 공백(한글 사이) 또는 양쪽 2음절 이상인 한글 경계
    had_space: set[int] = set()
    i = 0
    for ch in surface:
        if ch.isspace():
            had_space.add(i)        # tight[i-1] 과 tight[i] 사이에 원래 공백이 있었다
        else:
            i += 1
    n_hangul = sum(1 for c in tight if _is_hangul_char(c))
    left = 0
    parts: list[str] = []
    flexible = False
    for k, ch in enumerate(tight):
        if k > 0:
            prev = tight[k - 1]
            if _is_hangul_char(prev) and _is_hangul_char(ch) and (
                    k in had_space or (left >= 2 and n_hangul - left >= 2)):
                parts.append(_DOC_TERM_SPACE)
                flexible = True
            elif k in had_space:
                parts.append(" ")   # 한글 사이가 아닌 원래 공백은 종전처럼 글자 그대로
        parts.append(re.escape(ch))
        if _is_hangul_char(ch):
            left += 1
    if not flexible:
        return None
    return re.compile("".join(parts))


def _doc_term_span(
    text: str, surface: str, start: int = 0, lang: str = DEFAULT_LANG,
) -> tuple[int, int]:
    """`_doc_term_find` 와 같은 판정으로 (시작, 끝) — 띄어쓰기 무시 매치는 길이가 표면형과
    다를 수 있어 링크를 끼우는 쪽은 이 끝 위치를 써야 한다. 없으면 (-1, -1)."""
    if lang == DEFAULT_LANG and not _LATIN_TOKEN.match(surface) and _HANGUL_RE.search(surface):
        rx = _doc_term_ko_space_pattern(surface)
        if rx is not None:
            m = rx.search(text, start)
            while m and (
                _doc_term_is_verbish(text, m.start(), m.end())
                or (m.start() > 0 and _HANGUL_RE.match(text[m.start() - 1]))
            ):
                m = rx.search(text, m.start() + 1)
            return (m.start(), m.end()) if m else (-1, -1)
    pos = _doc_term_find_literal(text, surface, start, lang)
    return (pos, pos + len(surface)) if pos >= 0 else (-1, -1)


def _doc_term_find(
    text: str, surface: str, start: int = 0, lang: str = DEFAULT_LANG,
) -> int:
    """등장 위치(`_doc_term_span` 의 시작). 판정 규칙은 `_doc_term_find_literal`·위 주석."""
    return _doc_term_span(text, surface, start, lang)[0]


# ★[2026-12-16] 영어 경로의 "텍스트를 한 번만 접는다"가 실제로는 호출마다(표면형 수 × 문서 수)
#   `text.lower()` 를 다시 돌았다 — 프로파일에서 lower 3,700만 회·빌드 시간의 18%. 용어가 늘수록
#   선형으로 커져 CI 샤드가 45분 제한을 넘겼다. 같은 텍스트 객체(문서 덩어리)를 연달아 대조하므로
#   마지막 하나만 기억한다. 객체 동일성(`is`)으로만 재사용해 결과는 바이트까지 같다.
_DOC_TERM_FOLD_MEMO: list = [None, ""]


def _doc_term_folded(text: str) -> str:
    if _DOC_TERM_FOLD_MEMO[0] is not text:
        _DOC_TERM_FOLD_MEMO[0], _DOC_TERM_FOLD_MEMO[1] = text, text.lower()
    return _DOC_TERM_FOLD_MEMO[1]


def _doc_term_find_literal(
    text: str, surface: str, start: int = 0, lang: str = DEFAULT_LANG,
) -> int:
    """등장 위치. 라틴 표면형은 낱말 경계를 요구한다(`API` 가 `RAPID` 안에 걸리면 안 된다).

    ★[띄어쓰기 무시 2026-11-16] 한국어 경로의 한글 표면형 중 공백을 접을 자리가 있는 것은
      `_doc_term_span` 이 정규식으로 찾고, 나머지만 이 글자 일치 경로로 온다.

    ★[한글 낱말 시작 규칙 2026-09-08] 한글은 낱말 경계가 없어 표면형이 다른 낱말 **중간**
      에도 걸린다(문서 코퍼스 3,310장 매칭의 3.3%·1,138쌍 실측): `회수율`→"수율",
      `소독용에탄올`→"소독", `기준일탈(OOS)`→"일탈", `미문서화`→"문서화",
      `위탁제조시설`→"제조". 한국어 경로에서 표면형에 한글 음절이 하나라도 있으면
      **매치 위치 바로 앞 글자가 한글 음절인 자리**는 건너뛴다(뒤쪽은 조사가 바로
      붙으므로 그대로 둔다 — 기존 verbish 규칙이 이미 뒤쪽을 본다).
    """
    if lang != DEFAULT_LANG:
        # 영어는 대소문자가 문장 안에서 바뀌어도 같은 표제어다. 다만 낱말 경계는
        # 표제어 전체에 적용해 `quality`가 `inequality` 안에 걸리는 일을 막는다.
        # ★대소문자 무시 스캔은 문서마다 표면형 수만큼 돌아 비싸다(실측: 표면형 351개 ×
        #   문서 3,305장에서 IGNORECASE 정규식 39.6s vs 한국어 경로 2.9s — 한국어는
        #   표면형 대부분이 한글이라 `str.find` 로 빠지기 때문이다). 그래서 텍스트를
        #   **한 번만 접어** `str.find` 로 위치를 잡고 경계는 따로 본다. 길이가 보존되지
        #   않는 문자가 섞이면(예: 'İ'.lower() 는 2자) 위치가 어긋나므로 그때만 정규식으로
        #   되돌아간다 — 빠른 길은 안전할 때만 탄다.
        low, s_low = _doc_term_folded(text), surface.lower()
        if len(low) != len(text) or len(s_low) != len(surface):
            m = _doc_term_pattern(surface, True).search(text, start)
            return m.start() if m else -1
        pos = low.find(s_low, start)
        while pos >= 0:
            before = low[pos - 1] if pos else ""
            after = low[pos + len(s_low):pos + len(s_low) + 1]
            if not (before.isalnum() and before.isascii()) and                not (after.isalnum() and after.isascii()):
                return pos
            pos = low.find(s_low, pos + 1)
        return -1
    if _LATIN_TOKEN.match(surface):
        m = _doc_term_pattern(surface, False).search(text, start)
        return m.start() if m else -1
    hangul_surface = bool(_HANGUL_RE.search(surface))
    pos = text.find(surface, start)
    while pos >= 0 and (
        _doc_term_is_verbish(text, pos, pos + len(surface))
        or (hangul_surface and pos > 0 and _HANGUL_RE.match(text[pos - 1]))
    ):
        pos = text.find(surface, pos + 1)
    return pos


def _select_term_links_from_blob(
    blob: str, index: list[tuple[str, str]], freq: dict[str, int],
    limit: int, lang: str = DEFAULT_LANG,
) -> list[tuple[str, str]]:
    """공용 선정 로직(문서 페이지·브리프 페이지가 공유) — 텍스트 덩어리 하나에서 희소
    (freq 낮은) 용어 우선·용어당 1 개를 뽑는다. 정렬 키는 반드시 `(freq, tid)` — 결정론
    (같은 입력 → 같은 바이트)."""
    best: dict[str, str] = {}
    for surface, tid in index:                     # index 가 긴 표면형 우선이라 첫 매치가 최장
        if tid not in best and _doc_term_find(blob, surface, lang=lang) >= 0:
            best[tid] = surface
    ranked = sorted(best.items(), key=lambda kv: (freq.get(kv[0], 0), kv[0]))
    return [(surface, tid) for tid, surface in ranked[:limit]]


def select_doc_term_links(
    doc: dict[str, Any],
    index: list[tuple[str, str]],
    doc_freq: dict[str, int],
    limit: int = _DOC_TERM_LINK_MAX,
    lang: str = DEFAULT_LANG,
) -> list[tuple[str, str]]:
    """이 문서에서 링크할 [(표면형, term_id)] — 희소(df 낮은) 용어 우선, 용어당 1 개."""
    # 한국어의 기존 매칭 입력은 `text_ko` 그대로다. 영어만 번역본이 아니라 원문을
    # 본다(README 불변식 #13).
    blob = "\n".join(
        (f.get("text_ko") or "") if lang == DEFAULT_LANG else finding_body(f, lang)
        for f in doc.get("findings") or [])
    return _select_term_links_from_blob(blob, index, doc_freq, limit, lang)


# [2026-12-23] 조항 문단 하나마다 표면형 수백 개를 모두 대조해 사이트 빌드의 1/3 을 썼다. 같은 문단을 국문·영문
#   트리와 지적사례 페이지가 되풀이하고, 시험은 한 프로세스에서 사이트를 여러 번 짓는다. 그 글자에 한 번도 안 나오는
#   표면형은 `term_link_spans` 결과에 영향이 없으므로, 나오는 것만 골라 (언어·표면형 목록·글자)별로 기억한다.
_TERM_HITS_MIN = 50             # 이보다 짧은 목록(문서·브리프)은 기억하지 않는다
_TERM_HITS_MAX = 60_000         # 기억하는 글자 수의 상한 — 넘으면 비우고 다시 쌓는다
_TERM_HITS: "dict[tuple[str, tuple], dict[str, tuple[tuple[str, str], ...]]]" = {}
_TERM_HITS_LAST: "dict[str, tuple[list, dict]]" = {}


def _terms_present(text: str, selected: "list[tuple[str, str]]", lang: str) -> "Iterable[tuple[str, str]]":
    """`selected` 가운데 `text` 에 한 번이라도 나오는 것만, 순서 그대로."""
    if len(selected) < _TERM_HITS_MIN:
        return selected
    last = _TERM_HITS_LAST.get(lang)
    if last is None or last[0] != selected:
        last = (list(selected), _TERM_HITS.setdefault((lang, tuple(selected)), {}))
        _TERM_HITS_LAST[lang] = last
    memo = last[1]
    hit = memo.get(text)
    if hit is None:
        if sum(map(len, _TERM_HITS.values())) >= _TERM_HITS_MAX:
            _TERM_HITS.clear()
            _TERM_HITS_LAST.clear()
        hit = memo[text] = tuple(p for p in selected if _doc_term_find(text, p[0], lang=lang) >= 0)
    return hit


def term_link_spans(
    text: str, selected: list[tuple[str, str]], used: set[str],
    lang: str = DEFAULT_LANG,
    reject: "Callable[[str, int, int], bool] | None" = None,
) -> list[tuple[int, int, str]]:
    """Pick non-overlapping spans in selection order, sharing `used` across paragraphs.

    `reject(text, start, end)` 가 True 인 자리는 건너뛰고 다음 등장을 본다(조항 원문 전용 —
    문서·브리프 경로는 None 이라 종전 바이트 그대로)."""
    spans: list[tuple[int, int, str]] = []
    for surface, tid in _terms_present(text, selected, lang):
        if tid in used:
            continue
        # 띄어쓰기 무시 매치는 길이가 표면형과 다를 수 있어 (시작, 끝)을 함께 받는다.
        pos, end = _doc_term_span(text, surface, lang=lang)
        while pos >= 0 and (any(s < end and pos < e for s, e, _ in spans)
                            or (reject is not None and reject(text, pos, end))):
            pos, end = _doc_term_span(text, surface, pos + 1, lang=lang)
        if pos >= 0:
            spans.append((pos, end, tid))
            used.add(tid)
    return sorted(spans)


def link_terms_in_text(
    text: str, selected: list[tuple[str, str]], rel_root: str, used: set[str],
    lang: str = DEFAULT_LANG,
) -> Markup:
    """Escape the source text and link each selected term once per page."""
    out: list[str] = []
    cursor = 0
    for start, end, tid in term_link_spans(text, selected, used, lang):
        out.append(str(_escape(text[cursor:start])))
        out.append(f'<a class="fd-term" href="{rel_root}glossary/{tid}/">'
                   f'{_escape(text[start:end])}</a>')
        cursor = end
    out.append(str(_escape(text[cursor:])))
    return Markup("".join(out))


# [조항 원문 툴팁 오정의 2026-12-15] 211.22 실측 두 건.
#  ① 복합 명사 앞머리: '품질관리부서'의 '품질관리'에 품질관리(QC 활동) 정의가 붙었다. 한글 낱말
#     시작 규칙은 **앞** 글자만 본다. 조항 원문은 조직·직책 이름이 많아, 뒤에 이 꼬리가 바로
#     붙으면 다른 낱말로 보고 건너뛴다.
#  ② 표제어 쪼개기: '함량·역가시험'이 '·'로 나뉘며 '함량' 한 단어가 assay(정량시험)로 링크됐다.
#     조항의 '함량'은 strength(제품 특성)다. 조항 원문 표면형에서만 그 짝을 뺀다(문서·브리프 불변).
_CLAUSE_TERM_TAIL_DENY: tuple[str, ...] = ("부서", "책임자")
CLAUSE_TOOLTIP_SURFACE_DENY: frozenset = frozenset({("함량", "assay")})


def _clause_term_reject(text: str, start: int, end: int) -> bool:
    return (text.startswith(_CLAUSE_TERM_TAIL_DENY, end)
            or clause_text_page.common_phrase_reject(text, start, end))


_CLAUSE_LABEL_RE = re.compile(r"^(\((?:[a-z]{1,5}|[0-9]{1,3})\)|[가-하허호후]\.|[0-9]{1,3}\))\s+")
_ROMAN = frozenset({"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii"})
#: 조항 원문 전체에서 이 비율 넘게 나오는 용어는 툴팁 밑줄을 달지 않는다(일상어: 기록·절차·제조·생산 …).
CLAUSE_TERM_COMMON_SHARE = 0.12


def clause_para_rows(paragraphs: "list[Markup] | list[str]") -> list[dict[str, Any]]:
    """[{label, depth, body}] — 문단 맨 앞의 항 번호를 떼어 낸다. depth: 1=(a)/가., 2=(1)/1), 3=(i)/(aa).
    라벨이 없으면 label="" · depth 0. 라벨·공백(gap)·본문을 이으면 원래 문단과 같은 텍스트다(찾기·테스트가 그 텍스트를 본다)."""
    rows: list[dict[str, Any]] = []
    prev_depth = 0
    for p in paragraphs:
        s = str(p)
        m = _CLAUSE_LABEL_RE.match(s)
        if not m:
            rows.append({"label": "", "gap": "", "depth": 0, "body": Markup(s)})
            prev_depth = 0
            continue
        lab = m.group(1)
        inner = lab.strip("().")
        if lab.startswith("(") and inner.isdigit():
            depth = 2
        elif lab.startswith("(") and (len(inner) > 1 or (inner in _ROMAN and prev_depth >= 2)):
            depth = 3
        elif lab.startswith("("):
            depth = 1
        elif lab.endswith(")"):
            depth = 2
        else:
            depth = 1
        rows.append({"label": lab, "gap": s[m.end(1):m.end()], "depth": depth, "body": Markup(s[m.end():])})
        prev_depth = depth
    return rows


def clause_blank_tables(paras: list[str], tables: list[dict[str, Any]]) -> list[str]:
    """표가 될 문단을 비운 사본."""
    at = {i for t in tables for i in range(t["at"], t["at"] + t.get("n", 1))}
    return ["" if i in at else p for i, p in enumerate(paras)]


_NOTE_KO_RE = re.compile(r"주\d+\)")
_NOTE_AZ_RE = re.compile(r"(?<=[0-9A-Za-z가-힣])[a-z](?:,[a-z])*(?=$|\s*\()")


def clause_note_marks(after: list[str], notes: list[str]) -> set[str]:
    """표 아래에 실제로 있는 각주의 표시 — 'a- …' 부터 차례로 이어진 글자, '주1) …'."""
    marks = {m.group() for s in [*notes, *after] if (m := _NOTE_KO_RE.match(s))}
    for want, s in zip("abcdefghijklmnopqrstuvwxyz", after):
        if not s.startswith(want + "- "):
            break
        marks.add(want)
    return marks


def clause_sup_marks(text: str, marks: set[str], words: set[str]) -> Markup:
    """글자에 붙은 각주 표시를 위첨자로 — 글자는 그대로다. '1e' → 1<sup>e</sup>.

    영어 낱말 끝 글자는 각주인지 낱말인지 갈리므로, 뗀 꼴로 시작하는 낱말이 이 조항의 다른 문단(words)에 있고
    붙은 꼴은 없을 때만 각주로 본다('Levelsc' 는 levels 가 있어 각주, 'Grade' 는 그대로)."""
    spans = [m.span() for m in _NOTE_KO_RE.finditer(text)
             if m.group() in marks and m.start() and not text[m.start() - 1].isspace()]
    for m in _NOTE_AZ_RE.finditer(text):
        if not set(m.group().split(",")) <= marks:
            continue
        stem = re.search(r"[A-Za-z]*$", text[:m.start()]).group().lower()
        if stem and (stem + m.group()[0] in words or not any(w.startswith(stem) for w in words)):
            continue
        spans.append(m.span())
    out, pos = Markup(""), 0
    for a, b in sorted(spans):
        out += Markup("{}<sup>{}</sup>").format(text[pos:a], text[a:b])
        pos = b
    return out + text[pos:]


def clause_place_tables(rows: list[dict[str, Any]], paras: list[str],
                        tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """본문 행 가운데 표 자리(tables[].at)를 표로 바꾼다. 표 아래 화살표 글(foot)은 표에 붙이고 행에서 뺀다.
    맨 아래의 한 칸짜리 행('주1) …')은 표 밑 글로 내린다 — 휴대폰에서 표를 옆으로 밀지 않고 읽게.
    머리 행 수: 첫 칸이 합친 행 수 + 그 아래 첫 칸이 빈 행(별표 1 9.3 처럼 합치지 않고 비워 둔 머리)."""
    out = list(rows)
    drop: set[int] = set()
    for t in tables:
        trs, notes = list(t["rows"]), []
        while len(trs) > 1 and len(trs[-1]) == 1 and trs[-1][0].get("cs", 1) == sum(c.get("cs", 1) for c in trs[0]):
            notes[:0] = trs.pop()[0]["t"].split("\n")
        head = int(t.get("head", trs[0][0].get("rs") or 1))     # head 0 = 원본에 머리 행이 없는 표
        while "head" not in t and head < len(trs) and not trs[head][0]["t"].strip() and not trs[head][0].get("fill"):
            head += 1
        foot = t.get("foot")
        drop.update(range(t["at"] + 1, t["at"] + t.get("n", 1)))
        if foot is not None:
            drop.add(foot)
        end = t["at"] + t.get("n", 1)
        marks = clause_note_marks(paras[end:], notes)
        if marks:
            words = {w.lower() for i, p in enumerate(paras) if not t["at"] - 1 <= i < end
                     for w in re.findall(r"[A-Za-z]+", p)}
            trs = [[{**c, "t": clause_sup_marks(c["t"], marks, words)} for c in tr] for tr in trs]
            if t["at"]:      # 표 제목('… Classificationsa')의 끝 글자. 용어 표시가 든 본문이라 끝만 바꾼다.
                tail = re.search(r"<sup>([^<]+)</sup>$", clause_sup_marks(paras[t["at"] - 1], marks, words))
                body = out[t["at"] - 1].get("body")
                if tail and body is not None and str(body).endswith(tail.group(1)):
                    out[t["at"] - 1] = {**out[t["at"] - 1],
                                        "body": Markup(str(body)[:-len(tail.group(1))] + tail.group(0))}
        # 단위의 위첨자(본문의 '/m[3]' 표기)는 칸 안에서 m³ 로 보이게 한다. 글자 정본은 그대로다.
        # 수집기와 같이 '/m' 뒤만 — 낱말 뒤의 '[3]' 은 각주 번호다.
        trs = [[{**c, "t": Markup(re.sub(r"(/ ?m)\[3\]", r"\1<sup>3</sup>", str(_escape(c["t"]))))} if "m[3]" in c["t"] else c
                for c in tr] for tr in trs]
        # 빈칸으로 자릿수를 나눈 수('3 520 000')는 좁은 칸에서도 끊지 않는다 — 두 수로 읽힌다.
        trs = [[{**c, "t": Markup('<span class="ct-nb">{}</span>').format(c["t"])}
                if re.fullmatch(r"\d{1,3}(?: \d{3})+", c["t"]) else c for c in tr] for tr in trs]
        out[t["at"]] = {"table": trs, "notes": notes, "head": head, "cols": sum(c.get("cs", 1) for c in trs[0]),
                        "foot": paras[foot] if foot is not None else "", "blank": "색칠된 칸",
                        "caption": paras[t["at"] - 1] if t["at"] else ""}
    return [r for i, r in enumerate(out) if i not in drop]


def clause_front_rows(doc: dict[str, Any]) -> dict[str, Any]:
    """표지·목차 원문에 표가 있으면(EU GMP Annex 2 표 1) 문단 대신 표가 든 행으로 보여 준다."""
    paras = doc["front_matter"]
    return {**doc, "front_rows": clause_place_tables([{"body": p} for p in paras], paras, doc["front_tables"])} \
        if doc.get("front_tables") else doc


def clause_common_term_ids(pages_paras: "list[list[str]]", surfaces: "list[tuple[str, str]]",
                           lang: str, share: float = CLAUSE_TERM_COMMON_SHARE) -> frozenset:
    """조항 페이지 묶음에서 문서 빈도 비율이 `share` 를 넘는 용어 id — 결정론(입력 순서 무관)."""
    n = len(pages_paras)
    if not n:
        return frozenset()
    df: dict[str, int] = {}
    for paras in pages_paras:
        blob = "\n".join(paras)
        seen: set[str] = set()
        for surface, tid in surfaces:
            if tid not in seen and _doc_term_find(blob, surface, lang=lang) >= 0:
                seen.add(tid)
        for tid in seen:
            df[tid] = df.get(tid, 0) + 1
    return frozenset(t for t, k in df.items() if k / n > share)


def clause_tooltip_selection(
    glossary_terms: "list[dict[str, Any]]", term_ids: "set[str]", view: "dict[str, Any]",
) -> "tuple[dict[str, dict[str, str]], dict[str, list[tuple[str, str]]]]":
    """조항 원문 툴팁 후보 — (언어별 정의, 언어별 (표면, 용어 id) 목록).

    정의가 있고 용어 페이지가 서는 용어만, 잘못 잇는 표면(CLAUSE_TOOLTIP_SURFACE_DENY)은 빼고,
    [조항 읽기 화면 2026-12-15] 흔한 일상어(기록·절차·제조 …)도 뺀다 — 언어별로 그 언어로 읽히는
    조항 문단 전체에서 문서 빈도를 잰다(국문=참고 번역+국문 원문, 영어=원문). 렌더와 테스트가 이
    함수 하나를 부른다(같은 함수·같은 입력)."""
    definitions = {
        lg: {t["id"]: (t.get(f"easy_{lg}") or "").strip() for t in glossary_terms
             if (t.get(f"easy_{lg}") or "").strip()}
        for lg in SUPPORTED_LANGS
    }
    surfaces = {
        lg: [(surface, tid) for surface, tid in build_doc_term_link_index(glossary_terms, lg)
             if tid in definitions[lg] and tid in term_ids
             and (surface, tid) not in CLAUSE_TOOLTIP_SURFACE_DENY]
        for lg in SUPPORTED_LANGS
    }
    pages = list(clause_text_page.pages(view))
    common = {
        DEFAULT_LANG: clause_common_term_ids(
            [c["ko_paras"] for _d, c in pages if c["ko_paras"]]
            + [c["paras"] for _d, c in pages if _d["source"]["lang"] == DEFAULT_LANG],
            surfaces[DEFAULT_LANG], DEFAULT_LANG),
        "en": clause_common_term_ids(
            [c["paras"] for _d, c in pages if _d["source"]["lang"] == "en"],
            surfaces["en"], "en"),
    }
    surfaces = {lg: [(sf, t) for sf, t in v if t not in common.get(lg, frozenset())]
                for lg, v in surfaces.items()}
    return definitions, surfaces


def clause_term_paragraphs(
    paragraphs: list[str], selected: list[tuple[str, str]], definitions: dict[str, str],
    rel_root: str, used: set[str], lang: str,
) -> list[Markup]:
    """Add glossary links with inline definitions while preserving paragraph text."""
    rendered = []
    for text in paragraphs:
        out: list[str] = []
        cursor = 0
        for start, end, tid in term_link_spans(text, selected, used, lang, _clause_term_reject):
            out.append(str(_escape(text[cursor:start])))
            out.append(f'<a class="ct-term" href="{_escape(rel_root)}glossary/{_escape(tid)}/" '
                       f'data-clause-definition="{_escape(definitions[tid])}">'
                       f'{_escape(text[start:end])}</a>')
            cursor = end
        out.append(str(_escape(text[cursor:])))
        rendered.append(Markup("".join(out)))
    return rendered


def clause_bold_heads(paragraphs: "list[Markup]", lengths: "list[int]") -> "list[Markup]":
    """문단 앞 lengths[i] 글자를 <strong> 으로 감싼다. 글자는 그대로다. 경계가 용어 링크 안이면 그 문단은 두고 간다."""
    if not lengths:
        return paragraphs
    out = []
    for p, n in zip(paragraphs, lengths, strict=True):
        at = seen = depth = 0
        for m in re.finditer(r"<(/?)[^>]*>|&[^;\s]+;|.", str(p), re.S):
            if seen == n:
                break
            if m.group().startswith("<"):
                depth += -1 if m.group(1) else 1
            else:
                seen += 1
            at = m.end()
        out.append(Markup(f"<strong>{str(p)[:at]}</strong>{str(p)[at:]}") if n and not depth else p)
    return out


# ── [조항 읽기 블록 2026-12-16] 조항별 지적사례 페이지(`/findings/clause/<slug>/`)의 '조항 내용' ─────────────
# 지적사례 페이지에 조항 원문이 없어 처음 온 독자가 조항의 요구를 몰랐다. 항목 단위로 국문 참고 번역과 원문을
# 나란히 두고(A 문장 짝 강조), 항목별 인용 건수(B), 다른 조항 링크(C), 항목 주소(E), 용어 툴팁을 단다.
# 데이터는 /clauses/ 트리와 같은 뷰(clause_text_view: 원문 정본 + 번역 덧씌우기)·같은 툴팁 선택(clause_tooltip_selection)
# 이다 — 두 화면이 같은 번역·같은 툴팁을 본다. 영문 트리에는 번역 블록이 없다(원문과 툴팁만).
# 문자열 판단(문장·참조·항목·식약처 줄)은 clause_reading(순수 함수), 이스케이프·링크 HTML 은 여기.


def clause_reading_markup(
    text: str, lang: str, selected: "list[tuple[str, str]]", definitions: "dict[str, str]",
    rel_root: str, used: "set[str]", xref_href: "Callable[[str], str] | None" = None,
    sentence_ids: bool = False,
) -> Markup:
    """본문 한 조각 → Markup. 문장마다 `<span class="cr-s" data-s="i">`(sentence_ids 일 때), 그 안에 다른 조항
    링크(`a.cr-x`)와 용어 툴팁(`a.ct-term[data-clause-definition]` — clause_tooltip.js 가 버튼으로 바꾼다).
    태그를 벗기면 원문 글자 그대로다(시험이 지킨다). 용어는 페이지당 한 번(`used` 공유)."""
    sents = clause_reading.sentence_spans(text, lang) if sentence_ids else [(0, len(text))]
    out: list[str] = []
    cursor = 0
    for i, (a, b) in enumerate(sents):
        out.append(str(_escape(text[cursor:a])))
        piece = text[a:b]
        xspans = clause_reading.cfr_xref_spans(piece) if xref_href else []

        def _reject(t: str, s0: int, e0: int, _x=xspans) -> bool:
            return _clause_term_reject(t, s0, e0) or any(s0 < xe and xs < e0 for xs, xe, _ in _x)

        marks = [(s0, e0, "t", tid) for s0, e0, tid in term_link_spans(piece, selected, used, lang, _reject)]
        marks += [(s0, e0, "x", sec) for s0, e0, sec in xspans]
        marks.sort()
        inner: list[str] = []
        c2 = 0
        for s0, e0, kind, val in marks:
            inner.append(str(_escape(piece[c2:s0])))
            frag = _escape(piece[s0:e0])
            if kind == "t":
                inner.append(f'<a class="ct-term" href="{_escape(rel_root)}glossary/{_escape(val)}/" '
                             f'data-clause-definition="{_escape(definitions[val])}">{frag}</a>')
            else:
                href = xref_href(val) if xref_href else ""
                inner.append(f'<a class="cr-x" href="{_escape(rel_root)}{_escape(href)}">{frag}</a>' if href else str(frag))
            c2 = e0
        inner.append(str(_escape(piece[c2:])))
        body = "".join(inner)
        out.append(f'<span class="cr-s" data-s="{i}">{body}</span>' if sentence_ids else body)
        cursor = b
    out.append(str(_escape(text[cursor:])))
    return Markup("".join(out))


#: 항목별 '이 항목을 인용한 지적' — 지적 본문 cfr_refs 의 항목 표기('21 CFR 211.67(b)'·'(b)(3)').
_CR_ITEM_REF = re.compile(r"^21 CFR (\d{1,4}\.\d+)((?:\([a-z0-9]{1,4}\))+)")


def clause_item_findings(docs_data: "dict[str, Any] | None") -> "dict[str, dict[str, dict[str, Any]]]":
    """{섹션: {항목 키('b'·'b-3'): {'n': 지적 수, 'latest': {doc_slug, firm_name, published_date}}}}.

    지적 한 건이 같은 항목을 여러 번 적어도 한 번만 센다. 상위 항목('b')은 그 아래 항목('b-3') 인용도 센다
    (‘(b)(3)’ 은 (b) 의 일부다). 최근 사례 = 공개일 내림차순 → 문서 id 순 첫 문서(결정론)."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for d in (docs_data or {}).get("documents") or []:
        for f in d.get("findings") or []:
            keys: set[tuple[str, str]] = set()
            for r in f.get("cfr_refs") or []:
                m = _CR_ITEM_REF.match(str(r).strip())
                if not m:
                    continue
                parts = re.findall(r"\(([a-z0-9]{1,4})\)", m.group(2))
                for k in range(1, len(parts) + 1):
                    keys.add((m.group(1), "-".join(parts[:k])))
            for sec, key in keys:
                slot = out.setdefault(sec, {}).setdefault(key, {"n": 0, "latest": None})
                slot["n"] += 1
                cand = {"doc_slug": d.get("slug") or "", "firm_name": d.get("firm_name") or "",
                        "published_date": d.get("published_date") or "", "_id": d.get("document_id") or ""}
                cur = slot["latest"]
                if cand["doc_slug"] and (cur is None or (cand["published_date"], cur["_id"]) > (cur["published_date"], cand["_id"])):
                    slot["latest"] = cand
    return out


def _cr_row_view(row: "dict[str, Any]", anchor: str, path: "list[str]") -> dict[str, Any]:
    return {"label": row.get("label") or "", "depth": row.get("depth") or 0, "anchor": anchor, "path": path}


#: [캐나다 C.02 원문 2026-12-16] Food and Drug Regulations(C.R.C., c. 870) Part C Division 2 원문 + 국문 참고 번역.
#  원문은 캐나다 법무부의 공식 XML(github.com/justicecanada/laws-lois-xml) — 출처·커밋·기준일은 파일의 source 에 있다.
#  /clauses/ 원문 트리(clause_text_page)와는 따로 둔다 — 이 데이터는 지적사례 조항 페이지의 '조항 내용' 블록만 쓴다.
HC_CLAUSE_TEXT_PATH = Path(__file__).resolve().parent / "data" / "clauses" / "hc_c02.json"
HC_CLAUSE_TEXT_SCHEMA = "grm-hc-clause-text/v1"
_HC_ROW_LABEL_RE = re.compile(r"^(\([0-9A-Za-z.]{1,6}\))(\s+)")


def load_hc_clause_text(path: "Path | None" = None) -> "dict[str, dict[str, Any]]":
    """섹션 번호(`C.02.015`) → 조항(원문·국문 참고 번역·깊이·출처). 파일이 없거나 깨졌거나 스키마가 다르면 {}.

    국문 번역은 번역한 원문의 해시(`text_ko_sha`)가 지금 원문 해시(`sha`)와 같을 때만 싣는다(낡은 번역을 싣지 않는다)."""
    p = HC_CLAUSE_TEXT_PATH if path is None else path
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if obj.get("schema") != HC_CLAUSE_TEXT_SCHEMA:
        return {}
    src = obj.get("source") or {}
    out: dict[str, dict[str, Any]] = {}
    for c in obj.get("clauses") or []:
        if not c.get("number") or not (c.get("text") or "").strip():
            continue
        fresh = bool(c.get("text_ko")) and c.get("text_ko_sha") == c.get("sha")
        out[c["number"]] = {
            **c,
            "text_ko": c["text_ko"] if fresh else "",
            "title_ko": (c.get("title_ko") or "") if fresh else "",
            "current_to": src.get("current_to") or "",
        }
    return out


def hc_clause_rows(text: str, depths: "list[int]") -> "list[dict[str, Any]]":
    """캐나다 원문 문단 → clause_para_rows 와 같은 꼴의 행. 깊이는 원문 XML 의 항·호·목 구조에서 온 값을 쓴다
    ((1)·(a)·(i)·(A) 를 글자 모양으로 추측하지 않는다 — (i) 가 호인지 목인지 모양으로는 못 가린다)."""
    paras = [p for p in (text or "").split("\n\n") if p.strip()]
    rows: list[dict[str, Any]] = []
    for i, s in enumerate(paras):
        m = _HC_ROW_LABEL_RE.match(s)
        d = depths[i] if i < len(depths) else 0
        if not m:
            rows.append({"label": "", "gap": "", "depth": 0, "body": Markup(s)})
        else:
            rows.append({"label": m.group(1), "gap": m.group(2), "depth": max(1, d), "body": Markup(s[m.end():])})
    return rows


#: [캐나다 GUI-0001 2026-12-22] Health Canada 「Good manufacturing practices guide for drug products (GUI-0001)」 —
#  조문(C.02.xxx)마다 근거(Rationale)·해석(Interpretation). 원문은 canada.ca 공식 HTML(clause_hc_gui_collect.py).
#  지적사례 조항 페이지(캐나다 C.02)의 '조항 내용' 아래 '해석' 블록만 이 파일을 읽는다.
#  이용 조건(Canada.ca 약관): 비상업적 복제 — 제목·저자 표시 + 원문 URL 판의 사본이라는 표시. 문서 스스로 법령의
#  일부가 아니라고 밝힌다 → 블록 끝에 출처·사본·비공식판 문장을 늘 붙인다(빼면 시험이 막는다).
HC_GUI_PATH = Path(__file__).resolve().parent / "data" / "clauses" / "hc_gui0001.json"
HC_GUI_SCHEMA = "grm-hc-gui0001/v1"
#: 블록 문구는 템플릿(partials/hc_gui_block.html)의 `_()` 와 en.json 키로 낸다(AGENTS.md 영문판 규칙).
#  뷰는 데이터만 넘긴다. 원문은 두 트리 모두 영어 그대로다.


def load_hc_gui(path: "Path | None" = None) -> "dict[str, Any]":
    """{'source': …, 'sections': {번호: 섹션}, 'order': [번호…]}. 파일이 없거나 깨졌거나 스키마가 다르면 {}."""
    p = HC_GUI_PATH if path is None else path
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if obj.get("schema") != HC_GUI_SCHEMA or not obj.get("sections"):
        return {}
    secs = {s["number"]: s for s in obj["sections"] if s.get("number")}
    return {"source": obj.get("source") or {}, "sections": secs, "order": [s["number"] for s in obj["sections"]]}


def _hc_gui_has_body(s: "dict[str, Any]") -> bool:
    return bool(s.get("rationale") or s.get("interpretation"))


def hc_gui_rows(rows: "list[dict[str, Any]]", *, anchors: bool) -> "list[dict[str, Any]]":
    """수집 행 → 화면 행. 최상위 번호 항목(depth 1, 숫자 표지)에만 앵커 `gui-{n}` — 원문 번호가 겹치면
    `gui-{n}-2` 처럼 뒤에 붙여 유일하게 한다(번호 글자는 원문 그대로). 글자는 자르지 않는다."""
    out: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for r in rows:
        v = {"label": r.get("label") or "", "depth": int(r.get("depth") or 0), "text": r.get("text") or "",
             "heading": r.get("heading") or "", "table": r.get("table") or None, "caption": r.get("caption") or "",
             "anchor": "", "top": False}
        if anchors and v["depth"] == 1 and v["label"].isdigit():
            k = seen.get(v["label"], 0) + 1
            seen[v["label"]] = k
            v["anchor"] = f"gui-{v['label']}" + (f"-{k}" if k > 1 else "")
            v["top"] = True
        out.append(v)
    return out


def build_hc_gui_block(clause: "dict[str, Any]", lang: str, gui: "dict[str, Any] | None") -> "dict[str, Any] | None":
    """캐나다 조항 페이지의 GUI-0001 '해석' 블록 뷰. 그 조문에 근거·해석이 없으면 같은 묶음(group)에서
    근거·해석을 가진 조문이 **딱 하나**일 때만 그것을 '묶음 공통'으로 보인다(기록 C.02.020~024 → C.02.024.1,
    검체 C.02.025 → C.02.026). 둘 이상이거나 없으면 None — 지어 붙이지 않는다."""
    if not gui or clause.get("family") != "hc":
        return None
    secs = gui["sections"]
    sec = secs.get(clause.get("section") or "")
    if sec is None:
        return None
    shared_from = ""
    if not _hc_gui_has_body(sec):
        mates = [secs[n] for n in gui["order"] if secs[n].get("group") == sec.get("group") and _hc_gui_has_body(secs[n])]
        if len(mates) != 1:
            return None
        sec, shared_from = mates[0], mates[0]["number"]
    src = gui["source"]
    rows = hc_gui_rows(sec.get("interpretation") or [], anchors=True)
    url = src.get("url") or ""
    return {
        "rationale": hc_gui_rows(sec.get("rationale") or [], anchors=False),
        "rows": rows,
        "n_items": sum(1 for r in rows if r["top"]),
        "shared_group": (sec.get("group") or "") if shared_from else "",
        "shared_at": shared_from,
        # 국문 트리에만 '원문 그대로·국문 번역 없음' 한 줄 — 영문 트리는 원문이 곧 그 언어라 낼 말이 없다.
        "lang_note": lang != "en",
        "title": src.get("title") or "GUI-0001",
        "implemented": src.get("implemented") or "",
        "url": url,
        "modified": src.get("modified") or "",
        "retrieved": src.get("retrieved") or "",
        "href": url + (f"#{sec['anchor']}" if sec.get("anchor") else ""),
    }


def build_clause_reading(
    clause: "dict[str, Any]", *, lang: str, text_view: "dict[str, Any]", rel_root: str,
    tooltip_definitions: "dict[str, dict[str, str]]", tooltip_surfaces: "dict[str, list[tuple[str, str]]]",
    citations: "dict[str, Any] | None" = None, item_findings: "dict[str, dict[str, Any]] | None" = None,
    doc_slugs: "set[str] | None" = None, clause_slugs: "set[str] | None" = None,
    hc_text: "dict[str, dict[str, Any]] | None" = None,
) -> "dict[str, Any] | None":
    """지적사례 페이지 '조항 내용' 블록 뷰 — 원문이 없으면 None(블록을 그리지 않는다).

    mode: 'pair'(국문 트리 + 번역 있음 + 항 수·라벨 일치) · 'single'(그 밖). 21 CFR 은 /clauses/ 뷰의 원문·번역,
    식약처(family 'mfds')는 조항 뷰의 official_text(국문 원문 — 번역 칸 없음). 캐나다 C.02 는 원문 정본이 아직 없다."""
    fam = clause.get("family")
    used: dict[str, set[str]] = {lg: set() for lg in SUPPORTED_LANGS}
    defs = tooltip_definitions or {}
    surf = tooltip_surfaces or {}
    if fam == "cfr":
        sec = clause.get("section") or ""
        tc = clause_text_page._find(text_view, "cfr21", sec.split(".")[0], sec)
        if not tc or not tc.get("paras"):
            return None
        src_lang = "en"

        def _xref(s: str) -> str:
            if s == sec:
                return ""
            slug = clause_slug(s)
            if clause_slugs is not None and slug in clause_slugs:
                return f"findings/clause/{slug}/"
            return clause_text_page.cfr_href(text_view, s) or ""

        en_rows = clause_para_rows(list(tc["paras"]))
        ko_paras = list(tc.get("ko_paras") or []) if lang == DEFAULT_LANG else []
        ko_rows = clause_para_rows(ko_paras) if ko_paras else []
        paired = bool(ko_rows) and len(ko_rows) == len(en_rows) and all(
            k["label"] == e["label"] for k, e in zip(ko_rows, en_rows))
        counts = clause_reading.cfr_item_counts(citations, sec)
        mine = (item_findings or {}).get(sec) or {}
        source = {"href": tc.get("url") or "", "label": "eCFR", "version": ""}
        title_ko = (tc.get("title_ko") or "") if lang == DEFAULT_LANG else ""
    elif fam == "mfds" and lang == DEFAULT_LANG and (clause.get("official_text") or "").strip():
        # 식약처 원문은 국문이다 — 영문 트리에 한국어 값을 내지 않는다(블록 없음).
        src_lang = DEFAULT_LANG
        _xref = None
        en_rows = clause_reading.mfds_rows(clause["official_text"])
        ko_rows, paired, counts, mine = [], False, {}, {}
        source = {"href": clause.get("official_url") or "", "label": clause.get("law") or "",
                  "version": clause.get("official_version") or ""}
        title_ko = ""
    elif fam == "hc" and (hc_text or {}).get(clause.get("section") or ""):
        # [캐나다 C.02 2026-12-16] 원문(영어)은 두 트리 모두, 국문 참고 번역은 국문 트리에만 — 21 CFR 과 같은 배치.
        hc = hc_text[clause["section"]]
        src_lang = "en"
        _xref = None
        en_rows = hc_clause_rows(hc["text"], list(hc.get("depths") or []))
        ko_rows = hc_clause_rows(hc.get("text_ko") or "", list(hc.get("depths") or [])) if lang == DEFAULT_LANG else []
        paired = bool(ko_rows) and len(ko_rows) == len(en_rows) and all(
            k["label"] == e["label"] for k, e in zip(ko_rows, en_rows))
        counts, mine = {}, {}
        source = {"href": hc.get("url") or HC_CLAUSE_URL.format(sec=clause["section"]), "label": "Justice Laws",
                  "version": f"Current to {hc['current_to']}" if hc.get("current_to") else ""}
        title_ko = (hc.get("title_ko") or "") if lang == DEFAULT_LANG and paired else ""
    else:
        return None

    # 식약처 별표 호는 원문에서 가장 얕은 번호가 최상위다 — 절 호('7.1')는 목('가.', 깊이 2)부터 시작하므로
    # 가.·나.·다. 가 모두 최상위, 상위 호('2')는 원문에 '2.1' 절 줄이 있어 절이 최상위·목이 그 아래다.
    top_depth = 1
    if fam == "mfds":
        top_depth = min((r["depth"] for r in en_rows if r.get("label")), default=1)
    items = clause_reading.group_items(en_rows, top_depth=top_depth)
    ko_by_row: dict[int, dict[str, Any]] = {}
    if paired:
        ko_by_row = {id(e): k for e, k in zip(en_rows, ko_rows)}

    def _cell(row: "dict[str, Any]", lg: str, other: "dict[str, Any] | None") -> Markup:
        text = str(row["body"])
        pair_s = False
        if other is not None:
            pair_s = (len(clause_reading.sentence_spans(text, lg))
                      == len(clause_reading.sentence_spans(str(other["body"]), "en" if lg == DEFAULT_LANG else DEFAULT_LANG)))
        # 용어 툴팁은 페이지 언어 칸에만 — 국문 페이지의 영어 원문 칸에 영어 정의를 띄우지 않는다.
        sel = surf.get(lg, []) if lg == lang else []
        return clause_reading_markup(text, lg, sel, defs.get(lg, {}), rel_root, used.setdefault(lg, set()),
                                     _xref, sentence_ids=pair_s)

    top_n = max([counts.get("-".join(it["path"]), {}).get("n", 0) for it in items] + [0])
    out_items = []
    for it in items:
        rows = [(it["row"], it["anchor"], it["path"])] + [(s["row"], s["anchor"], s["path"]) for s in it["subs"]]
        cells = []
        for r, anchor, path in rows:
            ko = ko_by_row.get(id(r))
            v = _cr_row_view(r, anchor, path)
            v["src"] = _cell(r, src_lang, ko)
            v["ko"] = _cell(ko, DEFAULT_LANG, r) if ko is not None else None
            cells.append(v)
        key = "-".join(it["path"])
        fda = counts.get(key)
        sub_fda = [{"label": "".join(f"({p})" for p in k.split("-")), "n": v2["n"]}
                   for k, v2 in sorted(counts.items()) if k.startswith(key + "-")]
        own = mine.get(key) if it["row"].get("label") else None
        latest = (own or {}).get("latest")
        if latest and doc_slugs is not None and latest["doc_slug"] not in doc_slugs:
            latest = None
        out_items.append({
            "anchor": it["anchor"], "label": it["row"].get("label") or "",
            "head": cells[0], "subs": cells[1:],
            "fda_n": fda["n"] if fda else 0, "fda_w": round(100 * fda["n"] / top_n) if fda and top_n else 0,
            "fda_subs": sub_fda,
            "mine_n": (own or {}).get("n", 0),
            "latest": {k: latest[k] for k in ("doc_slug", "firm_name", "published_date")} if latest else None,
        })
    return {
        "mode": "pair" if paired else "single",
        "src_lang": src_lang,
        "title_ko": title_ko,
        "items": out_items,
        "source": source,
        "has_counts": any(i["fda_n"] or i["mine_n"] for i in out_items),
        "fda_as_of": (citations or {}).get("as_of") or "",
    }


# ── [브리프 카드 용어 자동 링크 2026-09-08] 지적문서 페이지(`/findings/doc/<slug>/`)와
# 같은 엔진(`_doc_term_find`·`link_terms_in_text`)을 카드 본문(summary·핵심 사실·시사점·
# 점검 사항)에도 쓴다. 모집단이 문서가 아니라 브리프 아카이브 카드라 희소도 분모를
# 새로 잰다(`build_brief_term_card_freq`) — 문서 페이지의 `build_doc_term_doc_freq` 와
# 같은 결. 실측(최근 5개 호): 카드 본문에 표제어가 매주 45~60개 걸리는데 카드 수 기준
# 상위는 늘 제조·규격·품질보증 같은 일반어라, 빈도 순이 아니라 **희소 우선 + 상한**으로
# 고른다(설계 문서 §1).
_BRIEF_TERM_LINK_MAX = 20     # 한 브리프 페이지에서 링크할 용어 수 상한(실측 45~60 히트 중 드문 20)


def _card_term_link_blob(card: dict[str, Any], lang: str = DEFAULT_LANG) -> str:
    """카드에서 용어 링크 후보를 찾을 텍스트 — `summary`·`key_facts` 항목들·`implication`·
    `checks` 항목들을 이 순서로 `"\\n"` 결합한다. `title_issue`·`headline_target`·facts
    값·quotes·merged_items 는 넣지 않는다(제목·원문 인용·사실 표에는 링크를 걸지 않는다).
    """
    card = _card_with_english_narrative(card, lang)
    parts: list[str] = []
    if card.get("summary"):
        parts.append(card["summary"])
    parts += [k for k in (card.get("key_facts") or []) if k]
    if card.get("implication"):
        parts.append(card["implication"])
    parts += [c for c in (card.get("checks") or []) if c]
    return "\n".join(parts)


def build_brief_term_card_freq(
    index: list[tuple[str, str]], briefs: list[dict[str, Any]],
    lang: str = DEFAULT_LANG,
) -> dict[str, int]:
    """term_id → 그 용어가 등장한 카드 수(이 빌드의 모든 브리프, 렌더 대상 카드만).

    희소도 판정의 유일한 근거 — `build_doc_term_doc_freq` 와 같은 결이나 모집단이
    문서가 아니라 브리프 카드다(선정도 카드 blob 기준이라 분모를 맞춘다). 영어 트리는
    실제로 영어 페이지가 나는 호(`brief_has_english`)만 센다.
    """
    freq: dict[str, int] = {tid: 0 for _, tid in index}
    for b in briefs:
        if lang != DEFAULT_LANG and not brief_has_english(b):
            continue
        for card in (b.get("cards") or []):
            if not _is_renderable(card):
                continue
            blob = _card_term_link_blob(card, lang)
            hit: set[str] = set()
            for surface, tid in index:
                if tid not in hit and _doc_term_find(blob, surface, lang=lang) >= 0:
                    hit.add(tid)
            for tid in hit:
                freq[tid] += 1
    return freq


def select_brief_term_links(
    cards: list[dict[str, Any]],
    index: list[tuple[str, str]],
    card_freq: dict[str, int],
    limit: int = _BRIEF_TERM_LINK_MAX,
    lang: str = DEFAULT_LANG,
) -> list[tuple[str, str]]:
    """이 호의 카드들에서 링크할 [(표면형, term_id)] — 희소(card_freq 낮은) 용어 우선,
    용어당 1 개. `select_doc_term_links` 와 같은 방식(`_select_term_links_from_blob`)을
    호 전체 카드 blob 하나에 적용한다(구현을 두 벌 두지 않는다)."""
    blob = "\n".join(_card_term_link_blob(c, lang) for c in cards)
    return _select_term_links_from_blob(blob, index, card_freq, limit, lang)


def _link_card_view_terms(
    cv: dict[str, Any], selected: list[tuple[str, str]], rel_root: str,
    used: set[str], lang: str = DEFAULT_LANG,
) -> None:
    """카드 뷰모델의 서사 필드를 **템플릿(화면) 순서대로**(summary → key_facts 각 항목 →
    implication → checks 각 항목) 용어 링크로 바꾼다(제자리 수정) — 이 순서라야 "첫
    등장 한 곳"이 화면의 첫 등장과 일치한다. 빈 값은 건드리지 않는다(`{% if card.summary %}`
    게이트 보존 — `Markup("")` 도 falsy 이니 무방하나, 건드리지 않는 편이 명확하다).
    """
    if cv.get("summary"):
        cv["summary"] = link_terms_in_text(cv["summary"], selected, rel_root, used, lang)
    if cv.get("key_facts"):
        cv["key_facts"] = [link_terms_in_text(k, selected, rel_root, used, lang)
                           for k in cv["key_facts"]]
    if cv.get("implication"):
        cv["implication"] = link_terms_in_text(cv["implication"], selected, rel_root, used, lang)
    if cv.get("checks"):
        cv["checks"] = [link_terms_in_text(c, selected, rel_root, used, lang)
                        for c in cv["checks"]]


def glossary_term_page_title(term: dict[str, Any], tr: Translator = _KO) -> str:
    """`{한글}({짧은 영문}) 뜻 · 제약 GMP 용어사전` — 검색어 형태("OOS 뜻")를 앞쪽에 둔다.

    [분야 한정어 2026-09-09] 꼬리표가 `GRM 용어사전` 이었는데, 그 자리는 검색 결과에서
    **아무 정보도 주지 않는 자리**였다(브랜드 인지 0). GSC 실측이 그 대가를 보여 준다:

      acceptance criteria 뜻 — 평균 순위 4.6 · 노출 95 · 클릭 **0**
      attributable 뜻       — 평균 순위 4.7 · 노출 32 · 클릭 **0**
      귀속성                 — 평균 순위 2.6 · 노출 30 · 클릭 **0**

    순위 문제가 아니다. 이 낱말들은 일반 영어 단어라 검색 상위가 소프트웨어·기획 쪽
    글로 채워지고(실측: "acceptance criteria 뜻" 1위가 애자일 인수기준 글), 그 검색자에게
    `GRM 용어사전` 은 자기 분야인지 아닌지조차 알려 주지 않는다. 실제로 클릭이 난 8건은
    전부 **제약 사람만 치는 낱말**이었다(바이오버든·역가시험·PQS·NAI VAI OAI·데이터 완전성).

    그래서 같은 자리에 분야를 박는다. 제약 종사자에게는 "내 것"이라는 신호가 되고,
    아닌 사람은 거르는데 **어차피 지금도 안 누른다** — 잃을 것이 없는 교환이다.
    검색어가 되는 앞부분(표제어 + "뜻")은 건드리지 않으므로 위 SERP 절단 계약도 그대로다
    (전수 실측: 평균 19.2→22.2자, 최대 31→34자, 45자 초과 0건 유지).
    """
    # ★표시 이름은 **뷰가 정한 값**을 쓴다(불변식 #13). 영어판에는 부제가 없으므로
    #   괄호 약어를 붙이지 않는다 — 표제어 자신이 이미 영문이다.
    head = term.get("term") or term.get("term_ko") or ""
    if term.get("term_sub"):
        short_en = glossary_title_en(head, term.get("term_sub") or "")
        head = f"{head}({short_en})" if short_en else head
    return tr("{head} 뜻 · 제약 GMP 용어사전", head=head)


# build_glossary_term_json_ld 는 SITE_BASE_URL 정의 이후(SEO 섹션)에 있다 — 기본 인자로
# 모듈 상수를 쓰기 때문에 정의 순서가 강제된다.


# ── [검색 유입] 분류·국가·기관 모음 페이지 — 커밋 데이터 로드·뷰모델 ─────────────────
# `/findings/` 는 런타임 RPC 로 결과를 불러오는 검색 앱이라 HTML 에 지적 본문이 없다.
# 그래서 공개 24,797건 전체가 검색엔진에 색인 대상 0개였다(2026-08-12 실측). 축마다 정적
# 표면을 만들어 각 축이 색인 대상이 되게 한다. 데이터는 `findings_facets_refresh.py` 가
# anon RPC(=공개 RLS 그대로)로 떠서 커밋한 정본이고, 렌더러는 네트워크를 타지 않는다.
#
# 축 메타(제목·경로·검색 파라미터)는 여기가 정본이다 — 축은 셋 고정이고 URL 경로를
# 정하는 층이 여기뿐이라, 데이터에 실으면 오히려 두 곳이 갈라진다.
FACET_AXES: dict[str, dict[str, str]] = {
    "category": {
        "path": "c",
        "kick": "By Category",
        "title": N_("분류별 지적사항"),
        "query_key": "cat",
        "headline_suffix": N_("지적사항"),
        "lede_prefix": N_("이 분류로"),
        "sibling_title": N_("다른 분류 보기"),
        "index_lede": N_("규제기관이 지적한 내용을 주제별로 묶었습니다. 무균공정·시험실 관리·일탈 조사처럼 실사에서 반복되는 축이라, 우리 현장의 취약 지점과 대조해 보실 수 있습니다."),
    },
    "country": {
        "path": "country",
        "kick": "By Country",
        "title": N_("국가별 지적사항"),
        "query_key": "country",
        "headline_suffix": N_("제조소 지적사항"),
        "lede_prefix": N_("이 나라에 있는 제조소에서"),
        "sibling_title": N_("다른 국가 보기"),
        "index_lede": N_("지적을 받은 제조소가 어느 나라에 있는지로 묶었습니다. 위탁 제조·원료 공급을 맡긴 지역의 규제 동향을 확인하실 때 쓰실 수 있습니다."),
    },
    "agency": {
        "path": "agency",
        "kick": "By Agency",
        "title": N_("규제기관별 지적사항"),
        "query_key": "agency",
        "headline_suffix": N_("지적사항"),
        "lede_prefix": N_("이 기관이"),
        "sibling_title": N_("다른 기관 보기"),
        "index_lede": N_("어느 규제기관이 공개한 지적인지로 묶었습니다. 기관마다 문서 형식과 지적의 결이 달라, 대응 준비도 기관 단위로 갈립니다."),
    },
}


_FACET_COPY_KEYS = ("title", "headline_suffix", "lede_prefix", "sibling_title", "index_lede")


def facet_meta(axis_key: str, tr: Translator = _KO) -> dict[str, str]:
    """[다국어 2단계] FACET_AXES 항목의 **번역된 사본** — 경로·쿼리 키는 그대로, 화면 카피
    5종만 `tr` 을 거친다. 템플릿은 이 사본(`axis`)을 그대로 찍으므로 언어를 모른다.
    모르는 축은 KeyError(조용한 누락 금지 — 종전 `FACET_AXES[axis_key]` 와 동일)."""
    meta = FACET_AXES[axis_key]
    return {**meta, **{k: tr(meta[k]) for k in _FACET_COPY_KEYS}}


def load_findings_facets(path: Path = FINDINGS_FACETS_FILE) -> "dict[str, Any] | None":
    """모음 페이지 정본 로드. 파일 부재 시 None → 섹션이 조용히 꺼진다(load_glossary 동형).

    스키마 버전이 다르면 **조용히 넘어가지 않고 실패**한다 — 모양이 바뀐 데이터를 옛
    템플릿으로 렌더하면 빈 페이지 36장이 라이브로 나가고, 그건 없느니만 못하다.
    """
    if not path.exists():
        return None
    obj = json.loads(path.read_text(encoding="utf-8"))
    got = obj.get("schema_version")
    # v2 = 분류×기관 조합(`combos`) 추가. v1 을 계속 받으면 조합 페이지가 **조용히 0장**
    # 이 되므로 받지 않는다 — 이 로더가 실패를 말하지 않으면 아무도 안 만들어진 걸 모른다.
    if got != "grm-findings-facets/v2":
        raise SystemExit(f"findings_facets 스키마 불일치: {got!r} (기대: grm-findings-facets/v2)")
    return obj


# ── [조항 페이지] 21 CFR 조항별 지적사례 — /findings/clause/{slug}/ ──────────────
# 검색 실측(2026-09-03, 13쿼리): `21 CFR 211.192` 류 쿼리는 결과가 **전부 영문 법령
# 사이트**로 국문 해설이 사실상 공백이다. 우리는 그 조항으로 지적받은 사례를 국문으로
# 갖고 있는데 검색엔진에 보이는 형태로는 없었다(#883 의 용어사전 착지는 런타임 RPC 라
# 크롤러에게 빈 화면이다). 이 페이지가 그 자리를 정적으로 채운다.
#
# 범위 계약 — 넓히지 않는다:
#   · **GMP 조항만**(자료실 cfr.json 카탈로그 교집합 = Part 210/211). 경고서한은 표시
#     (201.x)·등록(207.x)·FD&C Act(section 503 등)도 인용하는데, 그건 이 사이트의 주제가
#     아니고 국문 맥락(카탈로그 제목·용어사전)도 없어 얇은 페이지가 된다.
#   · **문서 3건 이상**(문서 페이지 임계와 같은 값). 사례 1~2건짜리 페이지는 사용자에게도
#     검색엔진에게도 빈손이다.
#   실측(2026-09-03): 원시 표기 497 → 정규화 96 섹션 → 위 두 게이트 통과 34개.
_CFR_SECTION_RE = re.compile(r"^21 CFR (\d{3}\.\d+)")
CLAUSE_MIN_DOCUMENTS = 3
CLAUSE_MAX_SAMPLES = 6


def load_cfr_catalog(library_dir: Path = LIBRARY_DIR) -> list[dict[str, Any]]:
    """자료실 21 CFR 카탈로그(조항 제목·공식 원문 링크) 원본 items.

    ★`_load_reg_ref_catalogs()` 를 쓰지 않는다 — 그쪽은 ich/eu_gmp/pics/who/mfds 만 싣고
    **cfr 은 넣지 않는다**(21 CFR 은 정규식만으로 eCFR URL 을 조립할 수 있어 카탈로그가
    필요 없었다). 모르고 `.get("cfr")` 를 쓰면 조용히 빈 리스트가 되고 조항 페이지가
    0 장이 된다 — 실제로 그렇게 한 번 걸렸다. 파일 부재는 빈 리스트(무페이지)."""
    p = library_dir / "cfr.json"
    if not p.is_file():
        return []
    return json.loads(p.read_text(encoding="utf-8")).get("items") or []


def _cfr_section_of(label: Any) -> str:
    """`21 CFR 211.100(a)` → `211.100`. 조항이 아니면 "".

    하위항(a)(1) 은 섹션으로 접는다 — eCFR 도 섹션 단위로만 앵커를 주고(`_reg_ref_url`
    R1 과 같은 규칙), 사람도 "211.100"으로 검색한다. 접지 않으면 같은 조항이 페이지
    대여섯 장으로 쪼개져 전부 얇아진다."""
    m = _CFR_SECTION_RE.match(str(label or "").strip())
    return m.group(1) if m else ""


def clause_slug(section: str) -> str:
    """`211.192` → `211-192`(URL 조각). 점은 확장자로 오독될 수 있어 하이픈으로."""
    return section.replace(".", "-")


# [조항 페이지 확장 2026-12-16] 해밀턴(비서) 소관 정책 항목 — 지적사항이 이 값 미만인 조항 페이지는
# 구글봇만 noindex(네이버·빙은 색인 유지)하고 sitemap.xml 에서도 뺀다. 문서 3건 게이트(색인 대상 여부)와
# 별개의 "얇음" 기준이며, 값을 바꾸는 것도 해밀턴이 정한다. 판정은 clause_google_noindex 하나만 본다.
CLAUSE_GOOGLE_MIN_FINDINGS = 10

# ── 정해진 문단(위반 인용이 아닌 안내·권고)에서만 온 조항 연결은 세지 않는다 — 공용 목록 ──────────
# 경고서한에는 위반 항목과 별개로 매번 같은 글로 들어가는 문단이 있다. 그 안의 조항 번호는 "이 조항을
# 위반했다"가 아니라 안내·권고다. 본문 cfr_refs 와 DB 엣지(basis cfr) 모두 같은 본문 정규식에서 왔으므로
# 두 갈래에 똑같이 적용한다. 판정은 **문단을 지운 나머지 본문에 그 조항 번호가 남는가** — 같은 지적이
# 다른 자리에서 그 조항을 실제로 인용하면 센다(문단이 있다는 이유만으로 진짜 인용까지 지우지 않게).
# 항목을 더할 때는 DB 실측 근거(몇 건의 문서에서 같은 문장인지)를 주석에 함께 적는다.
CLAUSE_BOILERPLATE: "tuple[tuple[str, re.Pattern[str]], ...]" = (
    # 211.34 컨설턴트 권고("CGMP Consultant Recommended … engage a consultant qualified as set forth in
    # 21 CFR 211.34") — 12-16 실측: 211.34 엣지 대부분이 이 문단. 문구 변형이 많다("qualified, as set forth",
    # "a consultant (i.e., …) qualified as set forth", "consultants you use are qualified as set forth" …) — 같은 문장 안에
    # consultant 와 "as set forth in 21 CFR 211.34" 가 함께 있으면 권고 문단이다.
    ("211.34", re.compile(
        r"consultants?\b(?:[^.]|\.(?!\s)){0,100}?as\s+set\s+forth\s+in\s+21\s+CFR\s+211\.34", re.I)),
    # 210.1 위탁 품질 책임 안내("Regardless of whether you rely on a contract facility, you are responsible
    # for assuring that drugs you produce are neither adulterated nor misbranded. [See 21 CFR 210.1(b), …]")
    # — 12-16 실측: 210.1 엣지 34건(문서 34건)이 전부 이 문단.
    ("210.1", re.compile(
        r"neither\s+adulterated\s+nor\s+misbranded\.?[\s\[\]().]*See\s+21\s+CFR\s+210\.1", re.I)),
)


def clause_boilerplate_sections(text: str) -> "set[str]":
    """정해진 문단에서**만** 인용된 조항 — 이 지적에서 그 조항 연결은 세지 않는다."""
    if not text:
        return set()
    hit = [(sec, rx) for sec, rx in CLAUSE_BOILERPLATE if rx.search(text)]
    if not hit:
        return set()
    rest = text
    for _sec, rx in hit:
        rest = rx.sub(" ", rest)
    return {sec for sec, _rx in hit
            if not re.search(r"(?<![\d.])" + re.escape(sec) + r"(?!\d)", rest)}

# 출처 표기(정본 문서의 source 값) — 표시 순서 고정. 그 밖의 출처는 건수 막대에 싣지 않는다.
CLAUSE_SOURCES: tuple[str, ...] = ("FDA 483", "FDA Warning Letter", "Health Canada Inspection", "MFDS")
CLAUSE_YEARS_SHOWN = 8
CLAUSE_YEAR_MIN_DENOM = 20      # 그해 같은 종류 문서가 이보다 적으면 비율 칸을 그리지 않는다
CLAUSE_PATTERN_MIN = 3
CLAUSE_PATTERN_TOP = 5
CLAUSE_SAMPLES_PER_SOURCE = 2

_HC_SECTION_RE = re.compile(r"^C\.\d{2}[A-Z]?\.\d{3}$")
_CLAUSE_LEAD_RE = re.compile(r"^(.*?[a-z0-9\)”\"])\.(?:\s|$)", re.S)
_CLAUSE_OBS_RE = re.compile(r"^\s*(OBSERVATION\s*\d+\s*[:.]?\s*)", re.I)
_CLAUSE_KO_LEAD_RE = re.compile(r"^(.*?다)\.(?:\s|$)", re.S)
HC_CLAUSE_URL = "https://laws-lois.justice.gc.ca/eng/regulations/C.R.C.,_c._870/FullText.html#s-{sec}"

# ── [식약처 GMP 조항 2026-12-16] 「의약품 등의 안전에 관한 규칙」 [별표 1]·[별표 1의2] 의 호 ──────────────
# 식약처 실사 지적은 "[별표 1] 제7.1호" 처럼 규칙 별표의 호로 인용한다. DB 조항 엣지(finding_clause)의 키
# '의약품 등의 안전에 관한 규칙 별표1 제7.1호' 만 센다 — 규칙명이 확인된 것(본문 명시 0.95 · 같은 문서의 실사 목적
# 문장 0.90). '[규칙 미상]'(0.70)은 공개 RPC 문턱(0.90)에서 빠지고 이 정규식도 받지 않는다. 별표 번호만으로
# 어느 규칙인지 단정하지 않는다. 페이지는 **원문 정본(mfds_rule_gmp.json)에 있는 호**만 선다(없는 번호·삭제된 호 제외).
MFDS_RULE_FILE = WEB_DIR / "data" / "mfds_rule_gmp.json"
MFDS_RULE_LAW = "의약품 등의 안전에 관한 규칙"
_MFDS_CLAUSE_KEY_RE = re.compile(r"^의약품 등의 안전에 관한 규칙 별표(1(?:의2)?) 제(\d+(?:의\d+|\.\d+)?)호$")
MFDS_TABLE_ORDER: tuple[str, ...] = ("1", "1의2")
# 정해진 문단 장치(CLAUSE_BOILERPLATE)와 같은 자리 — 식약처 공개본에서 가림 처리된 지적('000000', '****')은
# 세되(인용 사실은 있다) 대표 사례로는 싣지 않는다(읽을 수 있는 내용이 없다).
_MASKED_BODY_RE = re.compile(r"(?:0{6,}|\*{6,})")


def load_mfds_rule(path: Path = MFDS_RULE_FILE) -> dict[tuple[str, str], dict[str, Any]]:
    """(별표, 호) → {title, text, table_title, url, version}. 없거나 모양이 다르면 빈 dict(식약처 페이지 0장)."""
    if not path.is_file():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    if obj.get("schema") != "grm-mfds-rule-gmp/v1":
        return {}
    version = (obj.get("source") or {}).get("version") or ""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for t in obj.get("tables") or []:
        items = [it for it in t.get("items") or []
                 if (it.get("title") or "").strip() and not (it.get("title") or "").strip().startswith("삭제")]
        for it in items:
            num, text = it.get("num") or "", (it.get("text") or "").strip()
            if "." not in num:
                # 장(제7호) 인용은 그 장 전체를 가리킨다 — 머리글 + 딸린 절(제7.1호…)을 번호·제목과 함께 잇는다.
                # 호·목 구분(줄바꿈·'가.'·'1)' 표기)은 원문 그대로 둔다(조항팀 계약: 원문 한 칸, 자르지 않음).
                subs = [f"{s['num']} {s['title'].strip()}\n{(s.get('text') or '').strip()}".strip()
                        for s in items if (s.get("num") or "").startswith(num + ".")]
                text = "\n".join([x for x in [text] + subs if x])
            out[(t.get("table") or "", num)] = {
                "title": it["title"].strip(), "text": text, "table_title": t.get("title") or "",
                "url": _safe_url(t.get("url") or ""), "version": version}
    return out


def mfds_clause_section(table: str, num: str) -> str:
    """('1', '7.1') → '별표 1 제7.1호'(화면 표기 · 섹션 키)."""
    return f"별표 {table} 제{num}호"


def mfds_clause_slug(table: str, num: str) -> str:
    """('1', '7.1') → 'mfds-b1-7-1' · ('1의2', '5') → 'mfds-b1ui2-5' · ('1', '1의2') → 'mfds-b1-1ui2'.
    '의' 를 'ui' 로 적어 별표 1의2 제5호와 별표 1 제2.5호가 같은 주소가 되지 않게 한다."""
    return f"mfds-b{table.replace('의', 'ui')}-" + num.replace(".", "-").replace("의", "ui")


def mfds_clause_key_of(citation_key: str) -> "tuple[str, str] | None":
    m = _MFDS_CLAUSE_KEY_RE.match((citation_key or "").strip())
    return (m.group(1), m.group(2)) if m else None


def clause_google_noindex(view: dict[str, Any]) -> bool:
    """조항 페이지를 구글에서 뺄까 — meta(googlebot noindex)와 sitemap.xml 제외가 **이 함수 하나**를 본다.
    [2026-12-16] 해밀턴 소관 정책: 지적사항이 CLAUSE_GOOGLE_MIN_FINDINGS 미만이면 얇은 페이지로 본다."""
    # [2026-12-30] 건수를 검색 목록에 맞춘 것이 색인 정책을 바꾸지 않게, 문서 페이지가 있는 지적만 본다.
    return int(view.get("paged_findings", view.get("findings")) or 0) < CLAUSE_GOOGLE_MIN_FINDINGS


def hc_clause_slug(section: str) -> str:
    """`C.02.015` → `ca-c-02-015`."""
    return "ca-" + section.lower().replace(".", "-")


def _clause_lead(text: str) -> str:
    """원문(영어) 첫 문장 — 앞의 'OBSERVATION n' 표지를 떼고, 마침표 앞이 소문자·숫자·닫는 괄호·따옴표인 첫 마침표까지."""
    t = _CLAUSE_OBS_RE.sub("", text or "", count=1).strip()
    m = _CLAUSE_LEAD_RE.match(t)
    return (m.group(1) if m else t).strip()


def _clause_lead_key(text: str) -> str:
    """같은 표현을 묶는 키 — 첫 문장의 소문자 영숫자 단어 앞 12개."""
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", _clause_lead(text).lower()).split()[:12])


def _clause_ko_lead(text: str) -> str:
    """국문 첫 문장('…다.' 까지). 없으면 일반 문장부호 기준 첫 문장, 그래도 없으면 전체(자르지 않는다)."""
    t = (text or "").strip()
    m = _CLAUSE_KO_LEAD_RE.match(t)
    if m and "\n" not in m.group(1):
        return m.group(1) + "."
    t = t.split("\n", 1)[0].strip()      # 소제목·문단이 끼면 첫 줄까지만(여러 문단을 한 문장처럼 싣지 않는다)
    m = _CLAUSE_KO_LEAD_RE.match(t) or re.match(r"^(.*?[.?!])(?:\s|$)", t, re.S)
    return (m.group(1) + ("." if m.re is _CLAUSE_KO_LEAD_RE else "")) if m else t


def _clause_source_denoms(docs: list[dict[str, Any]], lang: str) -> dict[tuple[str, str], int]:
    """(출처, 공개 연도) → 그 언어 트리에서 본문이 있는 문서 수. 연도별 비율의 분모.
    한 해에 몰아 공개되는 묶음 때문에 건수 자체는 해마다 크게 흔들린다 — 비율이 정직한 추세다."""
    out: dict[tuple[str, str], int] = {}
    for d in docs:
        year = (d.get("published_date") or "")[:4]
        if not year.isdigit() or not any(_finding_text_ok(f, lang) for f in d.get("findings") or []):
            continue
        k = (d.get("source") or "", year)
        out[k] = out.get(k, 0) + 1
    return out


def clause_stats(rows: list[dict[str, Any]], denoms: dict[tuple[str, str], int],
                 lang: str = DEFAULT_LANG) -> dict[str, Any]:
    """조항 1개의 파생 지표. rows 는 공개일 내림차순 정렬된 지적 행(source·text_orig·text_ko 포함).
    순수 함수 — now()·난수 0, 같은 입력이면 같은 출력."""
    findings = len(rows)
    by_src_f: dict[str, int] = {}
    by_src_d: dict[str, set] = {}
    for r in rows:
        by_src_f[r["source"]] = by_src_f.get(r["source"], 0) + 1
        by_src_d.setdefault(r["source"], set()).add(r["document_id"])
    by_source = [{"source": s, "findings": by_src_f[s], "documents": len(by_src_d[s])}
                 for s in CLAUSE_SOURCES if s in by_src_f]

    # 연도별 비율 — 이 조항이 나온 마지막 해부터 최대 8년(중간 해는 0건이어도 이은 구간으로 둔다).
    years: list[dict[str, Any]] = []
    yrs = sorted({r["published_date"][:4] for r in rows if r["published_date"][:4].isdigit()})
    if yrs:
        hi = int(yrs[-1])
        lo = max(int(yrs[0]), hi - CLAUSE_YEARS_SHOWN + 1)
        docs_by_sy: dict[tuple[str, str], set] = {}
        for r in rows:
            docs_by_sy.setdefault((r["source"], r["published_date"][:4]), set()).add(r["document_id"])
        cells_all = []
        for b in by_source:
            cells = []
            for y in range(lo, hi + 1):
                total = denoms.get((b["source"], str(y)), 0)
                if total < CLAUSE_YEAR_MIN_DENOM:
                    continue
                n = len(docs_by_sy.get((b["source"], str(y)), ()))
                cells.append({"year": str(y), "n": n, "total": total,
                              "pct": round(100.0 * n / total, 1)})
            if cells:
                cells_all.extend(cells)
                years.append({"source": b["source"], "rows": cells})
        top = max((c["pct"] for c in cells_all), default=0.0)
        for blk in years:
            for c in blk["rows"]:
                c["w"] = 0 if not c["n"] else max(2, round(100.0 * c["pct"] / top)) if top else 0

    # 실사관 표현 패턴 — 원문 첫 문장 키로 묶는다(원문이 없는 지적은 뺀다).
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        k = _clause_lead_key(r.get("text_orig") or "")
        if k:
            groups.setdefault(k, []).append(r)
    patterns: list[dict[str, Any]] = []
    for k, lst in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(lst) < CLAUSE_PATTERN_MIN or len(patterns) >= CLAUSE_PATTERN_TOP:
            continue
        leads: dict[str, int] = {}
        for r in lst:
            ld = _clause_lead(r["text_orig"])
            leads[ld] = leads.get(ld, 0) + 1
        en = sorted(leads.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        mix = {s: sum(1 for r in lst if r["source"] == s) for s in {r["source"] for r in lst}}
        order = list(CLAUSE_SOURCES)
        dom = sorted(mix, key=lambda s: (-mix[s], order.index(s) if s in order else 99, s))[0]
        patterns.append({
            "n": len(lst), "share": round(100.0 * len(lst) / findings, 1), "source": dom,
            "mix": [{"source": s, "n": mix[s]} for s in sorted(
                mix, key=lambda s: (order.index(s) if s in order else 99, s))],
            "en": en,
            "ko": _clause_ko_lead(next((r["text_ko"] for r in lst if r.get("text_ko")), "")) if lang == DEFAULT_LANG else "",
        })
    return {
        "by_source": by_source,
        "latest": max((r["published_date"] for r in rows), default=""),
        "years": years,
        "patterns": patterns,
        "pattern_cover": round(sum(p["n"] for p in patterns) / findings, 3) if findings else 0.0,
    }


def _clause_pick_samples(rows: list[dict[str, Any]], max_samples: int,
                         lang: str = DEFAULT_LANG) -> list[dict[str, Any]]:
    """출처마다 최근 2건(483 → 경고서한 → 캐나다 순, 그 밖의 출처는 이름순 뒤에), 합계 max_samples."""
    present = {r["source"] for r in rows}
    order = [s for s in CLAUSE_SOURCES if s in present] + sorted(present - set(CLAUSE_SOURCES))
    out: list[dict[str, Any]] = []
    for s in order:
        out.extend([r for r in rows if r["source"] == s and not _MASKED_BODY_RE.search(r["body"])]
                   [:CLAUSE_SAMPLES_PER_SOURCE])
    # lead = 카드에 먼저 보이는 첫 문장(본문 전체는 body — 화면은 접어 두되 지우지 않는다).
    return [{**r, "lead": _clause_ko_lead(r["body"]) if lang == DEFAULT_LANG else _clause_lead(r["body"])}
            for r in out[:max_samples]]


def build_clause_views(docs_data: "dict[str, Any] | None",
                       cfr_items: "list[dict[str, Any]] | None",
                       glossary_terms: "list[dict[str, Any]] | None" = None,
                       *, min_documents: int = CLAUSE_MIN_DOCUMENTS,
                       max_samples: int = CLAUSE_MAX_SAMPLES,
                       lang: str = DEFAULT_LANG,
                       clauses_by_doc: "dict[str, list[list[str]]] | None" = None,
                       mfds_rule: "dict[tuple[str, str], dict[str, Any]] | None" = None,
                       other_findings: "list[dict[str, Any]] | None" = None) -> list[dict[str, Any]]:
    """조항별 페이지 뷰 목록. 입력은 전부 커밋된 정본 — 네트워크·난수·now() 0.

    세는 근거 = 본문 cfr_refs ∪ DB 조항 엣지(`clauses_by_doc`, findings_clauses.json). 같은 지적은
    한 조항에 한 번만 센다. `clauses_by_doc=None` 이면 종전과 똑같이 본문만 본다.
    21 CFR(family=cfr)은 카탈로그에 있는 섹션만, 캐나다(family=hc, `Canada C.02.015`)는 엣지에서만 선다.
    식약처(family=mfds, '의약품 등의 안전에 관한 규칙 별표1 제7.1호')는 엣지에서만, 원문 정본(`mfds_rule`,
    None 이면 mfds_rule_gmp.json)에 있는 호만 선다. 본문이 한국어라 영어 트리에는 서지 않는다.
    `other_findings`(자기 페이지가 없는 공개 문서의 지적)는 **건수에만** 더한다 — 검색 목록과 같은 수가 되게.
    페이지를 세울지·구글에 열지(`paged_findings`)·연도별 비율·실제 사례는 종전대로 문서 페이지의 지적으로 정한다.

    본문은 자르지 않는다(길이 조절은 CSS 의 일이다 — findings_facet 과 같은 규율).
    정렬은 공개일 내림차순 → 문서 id → 지적 id 로 완전 결정론이다(같은 입력이면 같은 바이트).
    실사관 이름은 싣지 않는다(037 제약: 실명 개인 집계는 목적 밖)."""
    docs = list((docs_data or {}).get("documents") or [])
    catalog = {}
    for it in (cfr_items or []):
        sec = _cfr_section_of(it.get("code"))
        if sec and sec not in catalog:
            catalog[sec] = it
    if not docs or not catalog:
        return []

    # 섹션 키 → {(문서 id, 지적 id): 행}. 키는 21 CFR 섹션("211.42") 또는 캐나다 섹션("C.02.015").
    by_section: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    hc_titles: dict[str, str] = {}
    if mfds_rule is None:
        mfds_rule = load_mfds_rule()
    mfds_of: dict[str, tuple[str, str]] = {}     # 섹션 키('별표 1 제7.1호') → (별표, 호)

    def add(sec: str, doc: dict[str, Any], f: dict[str, Any], text: str) -> None:
        did, fid = doc.get("document_id") or "", f.get("finding_id") or ""
        by_section.setdefault(sec, {}).setdefault((did, fid), {
            "firm_name": doc.get("firm_name") or "",
            "agency": doc.get("agency") or "",
            "source": doc.get("source") or "",
            "published_date": doc.get("published_date") or "",
            "doc_slug": doc.get("slug") or "",
            "evidence_url": doc.get("evidence_url") or "",
            "finding_id": fid,
            "document_id": did,
            "body": text,
            "text_orig": (f.get("text_orig") or "").strip(),
            "text_ko": (f.get("text_ko") or "").strip(),
            "paged": not doc.get("other"),
        })

    def add_edge(e: "list[str]", doc: dict[str, Any], f: dict[str, Any], text: str, boiler: "set[str]") -> None:
        """조항 표기 한 줄([조항 키, 원 표기])을 그 조항에 단다."""
        sec = _cfr_section_of(e[0])
        if sec:
            if sec in catalog and sec not in boiler:
                add(sec, doc, f, text)
            return
        m = _HC_CLAUSE_KEY_RE.match(e[0] or "")
        if m and _HC_SECTION_RE.match(m.group(1)):
            add(m.group(1), doc, f, text)
            t = _hc_clause_title(e[1])
            if t:
                hc_titles.setdefault(m.group(1), t)
            return
        mk = mfds_clause_key_of(e[0])
        if mk and mk in mfds_rule:
            sec_k = mfds_clause_section(*mk)
            mfds_of[sec_k] = mk
            add(sec_k, doc, f, text)

    for doc in docs:
        edges = (clauses_by_doc or {}).get(doc.get("document_id") or "") or []
        edge_by_fid: dict[str, list[list[str]]] = {}
        for e in edges:
            if isinstance(e, list) and len(e) == 3:
                edge_by_fid.setdefault(e[0], []).append(e)
        for f in doc.get("findings") or []:
            # ★본문은 **읽는 언어**를 따른다(불변식 #13). 영어판은 원문이 실제로
            #   영어인 지적만 싣는다 — 한글이 섞인 원문을 영어 화면에 올리면 그 페이지의
            #   본문이 곧 한국어가 된다(문서 페이지의 doc_is_english 와 같은 판정).
            text = finding_body(f, lang).strip()
            if not text or (lang != DEFAULT_LANG and _HANGUL_RE.search(text)):
                continue
            boiler = clause_boilerplate_sections(f.get("text_orig") or "")
            for sec in {_cfr_section_of(r) for r in (f.get("cfr_refs") or [])}:
                if not sec or sec not in catalog:
                    continue
                if sec in boiler:
                    continue            # 정해진 문단(CLAUSE_BOILERPLATE)에서만 온 인용 — 위반 인용이 아니다
                add(sec, doc, f, text)
            for e in edge_by_fid.get(f.get("finding_id") or "", ()):
                add_edge(e[1:], doc, f, text, boiler)
    paged_ids = {f.get("finding_id") for d in docs for f in d.get("findings") or []}
    for r in other_findings or ():
        orig = r.get("text_orig") or ""      # 비어 있으면 원문이 한국어인 지적이다
        if r.get("finding_id") in paged_ids or (lang != DEFAULT_LANG and (not orig or _HANGUL_RE.search(orig))):
            continue
        boiler = clause_boilerplate_sections(orig)
        for e in r.get("clauses") or ():
            add_edge(e, {**r, "other": True}, r, "", boiler)

    # 조항 → 이 조항을 인용하는 용어사전 표제어(국문 맥락 · 상호 진입 간선).
    terms_by_section: dict[str, list[dict[str, str]]] = {}
    for t in (glossary_terms or []):
        tid, tko = t.get("id") or "", t.get("term_ko") or ""
        if not tid or not tko:
            continue
        # 용어 라벨도 읽는 언어를 따른다 — 영문 용어사전이 생겨 링크가 성립한다.
        label = tko if lang == DEFAULT_LANG else (t.get("term_en") or tko)
        refs = t.get("reg_refs") or []
        for sec in sorted({_cfr_section_of(r) for r in refs} - {""}):
            terms_by_section.setdefault(sec, []).append({"id": tid, "label": label})
        # 캐나다: 'Canada C.02.015' 로 적힌 참조만 잇는다(없으면 비어 있다 — 지어내지 않는다).
        for sec in sorted({m.group(1) for m in (_HC_CLAUSE_KEY_RE.match(str(r or "").strip()) for r in refs) if m}):
            terms_by_section.setdefault(sec, []).append({"id": tid, "label": label})

    denoms = _clause_source_denoms(docs, lang)
    views: list[dict[str, Any]] = []
    for sec in sorted(by_section):
        rows = list(by_section[sec].values())
        n_docs = len({r["document_id"] for r in rows})
        paged = [r for r in rows if r["paged"]]
        if len({r["document_id"] for r in paged}) < min_documents:
            continue
        rows.sort(key=lambda r: (r["published_date"], r["document_id"], r["finding_id"]),
                  reverse=True)
        paged.sort(key=lambda r: (r["published_date"], r["document_id"], r["finding_id"]), reverse=True)
        stats = {**clause_stats(rows, denoms, lang), "years": clause_stats(paged, denoms, lang)["years"]}
        if sec in catalog:
            item = catalog[sec]
            ident = {
                "family": "cfr", "section": sec, "code": f"21 CFR {sec}", "display": f"21 CFR {sec}",
                "slug": clause_slug(sec),
                # 카탈로그 제목은 원문 그대로(영문) — 번역본을 지어내지 않는다.
                "title_en": (item.get("title_en") or "").strip(),
                "official_url": _safe_url(item.get("official_url") or ""),
            }
        elif sec in mfds_of:
            tbl, num = mfds_of[sec]
            rule = mfds_rule[(tbl, num)]
            ident = {
                "family": "mfds", "section": sec, "code": sec, "display": sec,
                "slug": mfds_clause_slug(tbl, num),
                # 제목은 법령 원문의 호 제목 그대로(국문) — 해석·요약을 붙이지 않는다.
                "title_en": rule["title"],
                "official_url": rule["url"],
                "law": MFDS_RULE_LAW, "table": tbl, "num": num,
                "table_title": rule["table_title"], "official_text": rule["text"],
                "official_version": rule["version"],
            }
        else:
            ident = {
                "family": "hc", "section": sec, "code": f"Canada {sec}", "display": sec,
                "slug": hc_clause_slug(sec),
                "title_en": hc_titles.get(sec, ""),
                "official_url": HC_CLAUSE_URL.format(sec=sec),
            }
        views.append({
            **ident,
            "documents": n_docs,
            "findings": len(rows),
            "paged_findings": len(paged),
            "samples": _clause_pick_samples(paged, max_samples, lang),
            "terms": terms_by_section.get(sec) or [],
            **stats,
        })
    return views


# [조항 페이지 확장 2026-12-16] 색인·형제 목록의 개념 묶음 — 21 CFR Part 211 은 소부(Subpart)별,
# Part 210 은 공통, 캐나다는 C.02(GMP) 부문. 묶음 안은 **섹션 번호순**(건수순 아님).
# (시작 섹션 번호, 소부 영문 원명, 한국어 라벨) — 번호는 그 소부의 첫 섹션이고, 사이 빈 번호는 앞 소부에 속한다.
CLAUSE_SUBPARTS: tuple[tuple[int, str, str], ...] = (
    (1, "Subpart A — General Provisions", N_("총칙")),
    (22, "Subpart B — Organization and Personnel", N_("조직과 인력")),
    (42, "Subpart C — Buildings and Facilities", N_("건물과 시설")),
    (63, "Subpart D — Equipment", N_("설비")),
    (80, "Subpart E — Control of Components and Drug Product Containers and Closures", N_("원료·용기·마개 관리")),
    (100, "Subpart F — Production and Process Controls", N_("생산·공정 관리")),
    (122, "Subpart G — Packaging and Labeling Control", N_("포장·표시 관리")),
    (142, "Subpart H — Holding and Distribution", N_("보관과 출하")),
    (160, "Subpart I — Laboratory Controls", N_("시험실 관리")),
    (180, "Subpart J — Records and Reports", N_("기록과 보고")),
    (204, "Subpart K — Returned and Salvaged Drug Products", N_("반품·재처리 의약품")),
)
_HC_SECTION_PARTS_RE = re.compile(r"^C\.(\d{2})([A-Z]?)\.(\d{3})$")


def clause_sort_key(view: dict[str, Any]) -> tuple:
    """섹션 번호순(문자열 순이 아니다 — 211.100 이 211.22 앞에 서면 안 된다)."""
    sec = view["section"]
    if view.get("family") == "mfds":
        tbl, num = view["table"], view["num"]
        head, _, sub = num.partition(".")
        ch, _, ch2 = head.partition("의")
        return (-1, MFDS_TABLE_ORDER.index(tbl) if tbl in MFDS_TABLE_ORDER else 9,
                int(ch), int(ch2 or 0), int(sub or 0))
    if view.get("family") == "hc":
        m = _HC_SECTION_PARTS_RE.match(sec)
        return (1, int(m.group(1)), m.group(2), int(m.group(3))) if m else (1, 99, sec, 0)
    a, _, b = sec.partition(".")
    return (0, int(a) if a.isdigit() else 0, "", int(b) if b.isdigit() else 0)


def clause_group_key(view: dict[str, Any]) -> str:
    sec = view["section"]
    if view.get("family") == "mfds":
        return "mfds-b" + view["table"].replace("의", "ui")
    if view.get("family") == "hc":
        return f"hc-{sec[:4].lower()}"
    a, _, b = sec.partition(".")
    if a != "211" or not b.isdigit():
        return "cfr-210"
    n = int(b)
    return "cfr-211-" + ([s for s in CLAUSE_SUBPARTS if s[0] <= n] or [CLAUSE_SUBPARTS[0]])[-1][1].split(" ")[1].lower()


def build_clause_groups(views: "list[dict[str, Any]]", tr: Translator = _KO) -> list[dict[str, Any]]:
    """색인·형제 목록용 묶음. 각 묶음 {key, en(영문 원명), label(읽는 언어), clauses(번호순)}."""
    meta: dict[str, tuple[str, str]] = {"cfr-210": ("Part 210 — General", N_("공통(Part 210)"))}
    for _, en, ko in CLAUSE_SUBPARTS:
        meta["cfr-211-" + en.split(" ")[1].lower()] = (en, ko)
    meta["hc-c.02"] = ("Food and Drug Regulations, Division 2 — Good Manufacturing Practices",
                       N_("캐나다 식품의약품규정 제2부(C.02) GMP"))
    # [식약처 2026-12-16] 식약처 별표가 맨 앞(한국 독자의 기준 규정) — 규정 구조 순(별표 1 → 1의2, 호 번호순).
    # 묶음 이름은 법령 원문 제명 그대로(국문 전용 페이지라 번역하지 않는다).
    mfds_meta: dict[str, str] = {}
    for v in views:
        if v.get("family") == "mfds":
            mfds_meta.setdefault(clause_group_key(v),
                                 f"{MFDS_RULE_LAW} [별표 {v['table']}] {v.get('table_title') or ''}".strip())
    order = (["mfds-b" + t.replace("의", "ui") for t in MFDS_TABLE_ORDER]
             + ["cfr-210"] + ["cfr-211-" + s[1].split(" ")[1].lower() for s in CLAUSE_SUBPARTS])
    buckets: dict[str, list[dict[str, Any]]] = {}
    for v in sorted(views, key=clause_sort_key):
        buckets.setdefault(clause_group_key(v), []).append(v)
    out = []
    for k in order + sorted(k for k in buckets if k not in order):
        if k not in buckets:
            continue
        if k in mfds_meta:
            out.append({"key": k, "en": mfds_meta[k], "label": mfds_meta[k], "clauses": buckets[k]})
            continue
        en, ko = meta.get(k) or (f"Health Canada {k[3:].upper()}", f"Health Canada {k[3:].upper()}")
        out.append({"key": k, "en": en, "label": tr(ko) if k in meta else ko, "clauses": buckets[k]})
    return out


CLAUSE_SOURCE_KEYS: dict[str, str] = {
    "FDA 483": N_("FDA 483"),
    "FDA Warning Letter": N_("FDA 경고서한"),
    "Health Canada Inspection": N_("캐나다 Health Canada 실사"),
    "MFDS": N_("식약처 GMP 실사"),
}


def clause_description(clause: dict[str, Any], tr: Translator = _KO) -> str:
    """meta description — 검색 결과에 그대로 나가는 문장(≈150자 이내). 숫자는 뷰에서 파생(사본 금지)."""
    code = f"{clause['law']} {clause['code']}" if clause.get("law") else clause["code"]
    head = tr("{code} 지적사례 {n}건", code=code, n=f"{clause['findings']:,}")
    title = clause.get("title_en") or ""
    mix = ", ".join(tr("{label} {n}건", label=tr(CLAUSE_SOURCE_KEYS[b["source"]]), n=f"{b['findings']:,}")
                    for b in clause.get("by_source") or [] if b["source"] in CLAUSE_SOURCE_KEYS)
    tail = " " + tr("공개 문서 {n}건에서 우리말로 정리했습니다.", n=f"{clause['documents']:,}")
    if mix:
        tail += " " + mix + "."
    return f"{head}({title}){tail}" if title else f"{head}.{tail}"


FIRM_PAGE_MIN_DOCS = 2


def build_firm_pages(documents: list[dict[str, Any]], firm_records: list[dict[str, Any]],
                     en_doc_slugs: "set[str]") -> dict[str, Any]:
    """업체 묶음과 업체 페이지 뷰(ko·en) — 렌더의 업체 관련 면이 모두 이 결과 하나를 쓴다.

    ── [B1 색인 표면] 업체별 정적 페이지 ──
    사람들이 실제로 검색창에 치는 말은 "업체명 + 483" 인데, 그 질문에 답하는 화면
    (/findings/firm/?key=)은 실행 시점에 데이터를 불러오는 페이지라 검색엔진에 잡히지 않는다.
    같은 정본에서 업체 단위 정적 페이지를 내는 것은 공개 범위를 넓히는 게 아니라 이미 공개된
    것에 닿는 길을 내는 것이다(실사관 면은 사람에 대한 페이지라 대상이 아니다).

    ── [업체 축 2026-12-16] 입력 = 그 업체의 공개 문서 전부 ──
    종전에는 개별 페이지가 있는 문서(지적 3건 이상)만 모아, 회수·행정처분·짧은 경고서한이
    업체 이력에서 통째로 빠졌다(예: 문서 10건 업체에 2건). 이제 `firm_records`(개별 페이지가
    없는 공개 문서)를 함께 싣는다. 문서 2건 이상 임계(FIRM_PAGE_MIN_DOCS)도 이 전체에서 센다.
    `by_firm` 은 **개별 페이지 문서만**이다 — 문서 상세의 '같은 업체의 다른 기록'은 페이지로만
    잇기 때문이다.

    ── 영어판 ──
    슬러그는 한국어판에서 물려받는다(서로 다른 업체가 같은 슬러그를 차지하지 않게). 영어판
    행은 영어로 낸 문서 페이지 + 업체명·대표 문장에 한글이 없는 업체 기록 행이고, 같은 임계를
    다시 적용한다.
    """
    by_firm: dict[str, list[dict[str, Any]]] = {}
    by_firm_all: dict[str, list[dict[str, Any]]] = {}
    for d in documents:
        # 표기 변종 별칭은 정본 키 한 곳으로 모은다(grm_findings.FIRM_KEY_ALIASES).
        key = _canonical_firm_key(d.get("firm_key") or "")
        if key:
            by_firm.setdefault(key, []).append(d)
            by_firm_all.setdefault(key, []).append(d)
    paged = {d.get("document_id") for d in documents}
    for rec in firm_records:
        key = _canonical_firm_key(rec.get("firm_key") or "")
        if key and rec.get("document_id") not in paged:
            by_firm_all.setdefault(key, []).append(firm_record_row(rec))
    firm_pages: list[dict[str, Any]] = []
    slug_by_key: dict[str, str] = {}
    used: set[str] = set()
    for key in sorted(by_firm_all):
        group = by_firm_all[key]
        if len(group) < FIRM_PAGE_MIN_DOCS:
            continue
        slug = _firm_slug(key)
        if not slug or slug in used:
            continue  # 슬러그를 못 만들거나 충돌하면 페이지를 만들지 않는다
        used.add(slug)
        slug_by_key[key] = slug
        firm_pages.append(firm_page_view(key, slug, group))
    en_firm_pages: list[dict[str, Any]] = []
    for fp in firm_pages:
        en_rows = [d for d in fp["documents"]
                   if (d["slug"] in en_doc_slugs if d.get("slug") else
                       not _HANGUL_RE.search((d.get("firm_name") or "") + (d.get("gist") or "")))]
        if len(en_rows) >= FIRM_PAGE_MIN_DOCS:
            en_firm_pages.append(firm_page_view(fp["key"], fp["slug"], en_rows))
    return {"by_firm": by_firm, "by_firm_all": by_firm_all, "firm_pages": firm_pages,
            "slug_by_key": slug_by_key, "en_firm_pages": en_firm_pages,
            "en_firm_slugs": {fp["slug"] for fp in en_firm_pages}}


_FIRM_SORT_PREFIX = re.compile(r"^\s*(?:\(주\)|㈜|\(유\)|\(재\)|주식회사|유한회사)\s*")
_CHOSEONG = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_CHOSEONG_FOLD = {"ㄲ": "ㄱ", "ㄸ": "ㄷ", "ㅃ": "ㅂ", "ㅆ": "ㅅ", "ㅉ": "ㅈ"}


def firm_index_initial(name: str) -> tuple[int, str]:
    """업체 목록 색인 머리 — (순서, 머리글자). 한글 초성(ㄱ~ㅎ) → A~Z → 그 밖(#).

    "(주)"·"주식회사" 같은 법인격 접두는 머리글자를 정할 때만 건너뛴다(표시명은 무변형)."""
    core = _FIRM_SORT_PREFIX.sub("", name or "").strip() or (name or "")
    ch = core[:1]
    if "가" <= ch <= "힣":
        cho = _CHOSEONG[(ord(ch) - 0xAC00) // 588]
        return (0, _CHOSEONG_FOLD.get(cho, cho))
    up = ch.upper()
    if "A" <= up <= "Z":
        return (1, up)
    return (2, "#")


def firm_index_view(firm_pages: list[dict[str, Any]], lang: str) -> list[dict[str, Any]]:
    """[업체 축 2026-12-16] 업체 목록(/findings/firm/)의 정적 색인 — [{initial, firms:[{slug,name,docs}]}].

    업체 목록에서 정적 업체 페이지로 가는 길이 0이었다(조회 화면만 있었다). 그 트리에 실제로
    있는 업체 페이지만 싣는다. 영어 트리에는 한글 업체명을 싣지 않는다(로마자로 지어내지 않는다)."""
    groups: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for fp in firm_pages:
        name = fp.get("name") or ""
        if lang != DEFAULT_LANG and _HANGUL_RE.search(name):
            continue
        core = _FIRM_SORT_PREFIX.sub("", name).strip() or name
        groups.setdefault(firm_index_initial(name), []).append(
            {"slug": fp["slug"], "name": name, "docs": fp["doc_count"], "_k": core.lower()})
    return [{"initial": k[1],
             "firms": [{x: f[x] for x in ("slug", "name", "docs")}
                       for f in sorted(v, key=lambda f: (f["_k"], f["slug"]))]}
            for k, v in sorted(groups.items())]


def firm_page_slug_for(slug_by_key: "dict[str, str]", en_slugs: "set[str]",
                       firm_key: str, lang: str) -> "str | None":
    """그 언어 트리에 **실제로 있는** 업체 페이지의 슬러그(없으면 None — 없는 페이지로 보내지 않는다)."""
    slug = slug_by_key.get(_canonical_firm_key(firm_key or ""))
    if not slug:
        return None
    return slug if (lang == DEFAULT_LANG or slug in en_slugs) else None


# [업체 축 2026-12-16] 업체 페이지 문서 목록의 묶음 — 유형별로 묶고 묶음 안은 최신순.
# 순서가 곧 화면 순서다. 라벨은 문구 키(N_)라 템플릿이 그 트리 언어로 찍는다.
FIRM_DOC_KINDS: tuple[tuple[str, str], ...] = (
    ("fda-483", N_("FDA 483")),
    ("fda-wl", N_("FDA 경고서한")),
    ("hc", N_("캐나다 실사")),
    ("mfds-gmp", N_("식약처 GMP 실사")),
    ("mfds-recall", N_("식약처 회수")),
    ("mfds-admin", N_("식약처 행정처분")),
    ("ema", N_("EU GMP 비준수")),
    ("mhra", N_("UK GMP 비준수")),
    ("other", N_("기타 공개 문서")),
)


def firm_doc_kind(doc: dict[str, Any]) -> str:
    """문서 유형 키 — 출처(source)와 식약처 문서 id 접두(gmpinspect-·recall-·admin-)로 가른다."""
    src = (doc.get("source") or "").strip()
    ag = (doc.get("agency") or "").strip().upper()
    did = (doc.get("document_id") or "").strip()
    if src == "FDA 483":
        return "fda-483"
    if src == "FDA Warning Letter":
        return "fda-wl"
    if ag == "HC":
        return "hc"
    if ag == "MFDS":
        if did.startswith("recall-"):
            return "mfds-recall"
        if did.startswith("admin-"):
            return "mfds-admin"
        return "mfds-gmp"
    if ag == "EMA":
        return "ema"
    if ag == "MHRA":
        return "mhra"
    return "other"


def firm_record_row(rec: dict[str, Any]) -> dict[str, Any]:
    """개별 페이지가 없는 공개 문서(findings_docs.json `firm_records`) → 업체 페이지 행.

    페이지 문서 행과 같은 모양으로 맞추되 `slug` 는 None(가는 곳은 원문 링크뿐), `findings` 는
    빈 목록이다 — 지적 수는 `n_findings`, 대표 문장은 `gist` 가 맡는다."""
    return {**rec, "slug": None, "findings": [], "firm_record": True,
            "categories": list(rec.get("categories") or []),
            "n_findings": int(rec.get("n_findings") or 0)}


def firm_doc_findings(d: dict[str, Any]) -> int:
    """문서 한 줄의 지적 수 — 페이지 문서는 실린 지적 수, 업체 기록 행은 `n_findings`."""
    return len(d.get("findings") or []) or int(d.get("n_findings") or 0)


def firm_doc_groups(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """유형별 묶음 [{kind, label(문구 키), documents(최신순)}] — 빈 묶음은 내지 않는다."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for d in rows:
        buckets.setdefault(firm_doc_kind(d), []).append(d)
    return [{"kind": k, "label": label, "documents": buckets[k]}
            for k, label in FIRM_DOC_KINDS if k in buckets]


def firm_page_view(key: str, slug: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """업체 페이지 1장의 뷰 — **주어진 문서 집합에서만** 센다.

    ★언어 트리마다 문서 집합이 다르므로(영어판은 원문이 영어인 문서만) 집계를 여기서
      다시 한다. 한국어 집계를 영어 화면에 그대로 실으면 머리 숫자("문서 7건")와 그
      아래 실린 문서 목록이 어긋난다 — 한 페이지 안에서 두 숫자가 다른 것은 그 자체로
      결함이고, 사용자는 어느 쪽이 맞는지 알 방법이 없다.
    """
    rows = sorted(rows, key=lambda x: (x["published_date"], x.get("slug") or x["document_id"]),
                  reverse=True)
    cat_counts: dict[str, int] = {}
    for d in rows:
        for label in (d.get("categories") or []):
            cat_counts[label] = cat_counts.get(label, 0) + 1
    return {
        "key": key, "slug": slug,
        # 표시명은 그 업체의 문서에서 가장 많이 쓰인 표기(동률이면 긴 쪽) —
        # firm_key 는 정규화값이라 화면에 그대로 쓰면 "(주)" 가 사라진 형태가 된다.
        "name": max(
            sorted({d.get("firm_name", "") for d in rows if d.get("firm_name")}),
            key=lambda n: (sum(1 for d in rows if d.get("firm_name") == n), len(n)),
            default=key),
        "documents": rows,
        # [업체 축 2026-12-16] 화면은 유형별 묶음으로 그린다(묶음 안은 위 최신순 그대로).
        "groups": firm_doc_groups(rows),
        "doc_count": len(rows),
        "finding_count": sum(firm_doc_findings(d) for d in rows),
        "first_seen": min(d["published_date"] for d in rows),
        "last_seen": max(d["published_date"] for d in rows),
        "agencies": sorted({d["agency"] for d in rows}),
        "categories": [c for c, _ in sorted(cat_counts.items(),
                                            key=lambda kv: (-kv[1], kv[0]))],
    }


def facet_tree_paths(facets_data: "dict[str, Any] | None") -> "set[str]":
    """이 정본이 만들어 낼 면 집합 — 렌더와 테스트가 **같은 함수**에서 파생한다."""
    if not facets_data:
        return set()
    out: set[str] = set()
    for axis in facets_data.get("axes") or []:
        path = facet_meta(axis["axis"], _KO)["path"]
        out.add(f"findings/{path}/")
        out |= {f"findings/{path}/{it['slug']}/" for it in axis.get("items") or []}
    cat = facet_meta("category", _KO)["path"]
    out |= {f"findings/{cat}/{c['category_slug']}/{c['slug']}/"
            for c in ((facets_data.get("combos") or {}).get("items") or [])}
    return out


def restrict_facets_to_tree(facets_en: "dict[str, Any] | None",
                            facets_ko: "dict[str, Any] | None") -> "dict[str, Any] | None":
    """영어 정본에서 **한국어 정본에도 있는 면**만 남긴다(항목·조합 단위).

    [2026-11-15] 두 정본은 언어별 모집단으로 따로 재서 표본 문턱을 넘는 면이 갈린다
    (실측: 영어에만 training-personnel × HC 조합). 영어 트리 계약은 "모든 영어 페이지에
    한국어 짝이 있다"(WebEnTreeTest.test_every_en_page_has_a_korean_counterpart)라,
    짝 없는 영어 면은 그리지 않는다. 건수(totals)·제외 목록은 영어 정본 그대로 둔다."""
    if not facets_en:
        return facets_en
    if not facets_ko:
        return None
    ko_axes = {a["axis"]: {it["slug"] for it in a.get("items") or []}
               for a in facets_ko.get("axes") or []}
    ko_combos = {(c["category_slug"], c["slug"])
                 for c in ((facets_ko.get("combos") or {}).get("items") or [])}
    out = dict(facets_en)
    out["axes"] = [dict(a, items=[it for it in a.get("items") or []
                                  if it["slug"] in ko_axes.get(a["axis"], set())])
                   for a in facets_en.get("axes") or [] if a["axis"] in ko_axes]
    if facets_en.get("combos") is not None:
        combos = facets_en["combos"]
        out["combos"] = dict(combos, items=[c for c in combos.get("items") or []
                                            if (c["category_slug"], c["slug"]) in ko_combos])
    return out


def facets_root(facets_data: "dict[str, Any] | None") -> "str | None":
    """지적사항 탭 `찾기 › 분류`가 가리킬 모음 첫 화면 — 분류 → 기관 → 국가 중 이 트리에 선 첫 축.

    [탭 3묶음 2026-11-11] 모음 페이지는 둘러보기 면에서만 링크됐다 — 둘러보기를 없애면
    입구가 사라지므로 탭으로 옮긴다. 면이 없으면 None(탭을 그리지 않는다)."""
    axes = facets_axes(facets_data)
    return f"findings/{axes[0]['path']}/" if axes else None


#: 분류 화면 안 보기 전환(분류 · 기관 · 국가)의 순서와 라벨 — 탭 '분류'의 3단째.
FACET_VIEW_ORDER: tuple[tuple[str, str], ...] = (
    ("category", N_("분류")), ("agency", N_("기관")), ("country", N_("국가")))


def facets_axes(facets_data: "dict[str, Any] | None") -> "list[dict[str, str]]":
    """이 트리에 선 모음 축 — [{"path", "label"}] (분류 → 기관 → 국가). 화면 안 보기 전환이 쓴다.

    둘러보기 면이 세 축 색인을 모두 링크하던 유일한 곳이라, 그 면을 없애면 국가·기관 축이 고아가
    된다(도달성 가드가 잡았다) — 분류 화면 위 보기 전환이 그 자리를 잇는다. 라벨은 문구 키(N_)라
    템플릿이 `_()` 로 그 트리의 언어로 찍는다."""
    paths = facet_tree_paths(facets_data)
    return [{"path": FACET_AXES[key]["path"], "label": label}
            for key, label in FACET_VIEW_ORDER
            if f"findings/{FACET_AXES[key]['path']}/" in paths]


def facet_excluded_view(axis_key: str, excluded: "list[dict[str, Any]] | None",
                        tr: Translator = _KO) -> "list[dict[str, Any]]":
    """따로 페이지가 없는 항목 — 이름·건수·검색 화면 주소만 넘긴다.

    뺀 사유("표본 미달(<20)" 등)는 정본(JSON)과 갱신 로그에만 둔다. 화면에 약어 코드와 함께
    그대로 실리던 것을 걷었다(2026-12-28). 이름이 없는 코드는 화면에 코드로 내보내지 않고
    '기타'로 합쳐 건수만 남긴다 — 조용히 빼지 않는다."""
    named: list[dict[str, Any]] = []
    unknown = rest = 0
    for ex in excluded or []:
        key, n = ex.get("key") or "", int(ex.get("findings") or 0)
        name = import_alerts_page.COUNTRY_LABELS_KO.get(key, "") if axis_key == "country" else ""
        if name:
            named.append({"name": tr(name), "findings": n,
                          "query": f"{FACET_AXES[axis_key]['query_key']}={key}"})
        elif key:
            rest += n
        else:
            unknown += n
    if rest:
        named.append({"name": tr("기타"), "findings": rest, "query": ""})
    if unknown:
        named.append({"name": tr("국가 미상"), "findings": unknown, "query": ""})
    return named


def build_facet_item_view(item: dict[str, Any],
                          doc_slugs: "set[str] | None" = None,
                          lang: str = DEFAULT_LANG,
                          firm_slug_of: "Callable[[str], str | None] | None" = None,
                          ) -> dict[str, Any]:
    """항목 1건의 표시용 투영 — 값 무변형, 파생은 막대 비율뿐.

    `pct` 는 그 항목 안에서 가장 큰 기관 건수를 100 으로 둔 상대값이다(전체 대비가 아니다
    — 한 기관이 압도적인 축에서 나머지가 전부 0px 로 뭉개지는 것을 막는다).
    """
    agencies = list(item.get("by_agency") or [])
    top = max((int(a.get("c") or 0) for a in agencies), default=0)
    view = dict(item)
    view["by_agency"] = [
        {**a, "pct": round(int(a.get("c") or 0) * 100 / top, 1) if top else 0}
        for a in agencies
    ]
    # 사례 → 문서 페이지 연결. `doc_slugs` 에 있는 것만 잇는다 — 지적 3건 미만 문서는
    # 페이지가 없고, 없는 페이지로 보내는 링크는 무링크보다 나쁘다.
    known = doc_slugs or set()
    # ★[다국어 2026-09-04] 표본 본문은 **읽는 언어**를 따른다. 템플릿이 `text_ko` 를
    #   직접 읽으면 영어 페이지에 한국어 지적 문장이 실린다(업체 페이지에서 밟은 자리와
    #   같다) — 언어를 아는 곳은 여기뿐이므로 여기서 정해 `body` 로 넘긴다.
    # [업체 축 2026-12-16] 최근 사례는 **문서당 1개**. 한 문서의 지적 6개가 '최근 사례' 칸을 통째로
    # 채우면 그 축의 최근 흐름이 아니라 문서 한 건의 요약이 된다(실측: 국가·기관 페이지 사례 5~6개가
    # 한 문서). 정본(findings_facets_refresh.collect_samples)도 같은 규칙으로 고르고, 여기서 한 번 더
    # 거른다 — 지난 스냅샷이 남아 있어도 화면에는 중복이 서지 않는다. 문서 id 가 없는 사례는 그대로 둔다.
    seen_docs: set[str] = set()
    picked: list[dict[str, Any]] = []
    for s in (item.get("samples") or []):
        did = s.get("document_id") or ""
        if did and did in seen_docs:
            continue
        if did:
            seen_docs.add(did)
        picked.append(s)
    view["samples"] = [
        {**s, "body": finding_body(s, lang),
         "doc_slug": (s.get("document_id") or "")
         if (s.get("document_id") or "") in known else ""}
        for s in picked
    ]
    # [업체 축 2026-12-16] '지적이 많았던 업체' → 그 트리에 정적 업체 페이지가 있으면 그 주소.
    # 없을 때만 템플릿이 종전 조회 화면(nofollow)으로 잇는다.
    view["top_firms"] = [
        {**f, "firm_slug": (firm_slug_of(f.get("firm_key") or "") or "")
         if firm_slug_of and f.get("firm_key") else ""}
        for f in (item.get("top_firms") or [])
    ]
    return view


_HANGUL_RE = re.compile("[가-힣]")

# [다국어 4단계 2026-09-04] **데이터에서 오는 표시 라벨**은 소스에 리터럴이 없어(값이
# `findings_docs.json`·`findings_facets.json` 의 `agency_labels` 에서 온다) 문구 추출기가
# 보지 못한다. 그래서 여기에 키로 등록한다 — 빠뜨리면 영어 빌드가 MissingTranslation 으로
# **멈춘다**(조용히 한국어가 남는 것보다 낫다). 새 규제기관이 편입되면 이 목록도 함께
# 늘어야 하고, 그 강제는 `WebEnFindingsTest` 가 데이터와 대조해 한다.
# ★분류 라벨 20종은 이미 JS 맵(`CATEGORY_LABELS`)에 리터럴로 있어 자동 추출된다.
DATA_LABEL_KEYS: tuple[str, ...] = (
    N_("미국 FDA"), N_("캐나다 보건부"), N_("식품의약품안전처"),
    N_("유럽 EMA"), N_("영국 MHRA"),
)

# [다국어 5단계 2026-09-04] 주간 브리프 카드가 **데이터로** 들고 오는 표시 라벨.
# 위와 같은 이유로 여기에 등록한다(소스에 리터럴이 없어 추출기가 못 본다). 어휘가 닫혀
# 있어야 영어 브리프가 성립하므로, 새 값이 들어오면 `WebEnBriefTest` 가 이름을 대며 실패한다.
# [국가명 40개국] 수입경보 국가 라벨은 grm_findings(웹 밖)의 용어 표에서 데이터로 오므로 소스에 리터럴이 없다 — 여기에 등록한다.
COUNTRY_TERM_LABEL_KEYS: tuple[str, ...] = (
    N_("나이지리아"), N_("남아프리카 공화국"), N_("니제르"), N_("러시아"), N_("룩셈부르크"), N_("사우디아라비아"), N_("사이프러스"), N_("유럽연합"),
)

BRIEF_LABEL_KEYS: tuple[str, ...] = (
    # card_type · type_tag — 카드 종류
    N_("FDA 483 실사 관찰"), N_("GMP 비준수"), N_("GMP실사"), N_("UK GMP 비준수"), N_("FDA 수입경보"),
    N_("규제 소식"), N_("지침·안내서"), N_("행정처분"), N_("회수"), N_("회수·판매중지"),
    N_("처분"), N_("주제"), N_("EU GMP 비준수"),
    N_("고시·개정법령"), N_("입법예고"), N_("안전성서한"), N_("GMP적합판정"),
    N_("GMP적합"), N_("규정"), N_("안전성"),
    # group · group_label · modality — 묶음/제형
    N_("국내"), N_("글로벌"), N_("💊 합성의약품"), N_("🧬 바이오의약품"), N_("▫️ 기타"),
    # facts[].label — 표 라벨
    N_("문서번호"), N_("공고번호"), N_("의견기한"), N_("발행 부서/일자"), N_("발행기관"), N_("발행기관(NCA)"), N_("발행일"),
    N_("시설 · 유형"), N_("실사기간"), N_("실사일"), N_("업체/제조소"), N_("제조소"),
    N_("제조소/업체"), N_("제품"), N_("제품범위"), N_("제품유형"), N_("업체"), N_("Class"), N_("브랜드"), N_("정정일"),
    N_("등재일"), N_("소재지"),
    # evidence_basis — "핵심 사실 · 근거: …" 줄에 그대로 실린다. Evidence A 원본 토큰
    # "Intake raw" 는 EVIDENCE_BASIS_LABELS 가 여기 도달하기 전에 방문자 문구로 바꾸므로
    # 그 문구를 등록한다(D2 2026-09-11) — 등록은 위 dict 정의에서도 이뤄지지만 이 표가
    # evidence_basis 어휘 전체를 한눈에 보여주는 문서 역할이라 함께 적어 둔다.
    N_("공식 원문"),
    # ★영어처럼 보이는 값도 사전을 거친다. `tr()` 에는 항등 폴백이 없어 결손이면
    #   영어 빌드가 MissingTranslation 으로 **멈춘다** — 한글이 없으니 아래 등록
    #   검사(한글만 훑는 판)로는 안 잡혀서, 라벨 어휘는 언어와 무관하게 등록한다.
    N_("483"), N_("CGMP"), N_("GMP News"), N_("Guidance"),
    N_("Recall"), N_("Recall(HC)"), N_("Recall(UK)"), N_("Warning Letter"), N_("WHO"),
    # [2026-09-07] 결정론 상세 안의 `label` — 값은 옆 칸(`value`·`date`)에 있고 이 칸은
    # 우리가 붙인 **이름**이다(`openfda_recall_detail` 의 처리 경과·제품 식별 두 표).
    # 전 호 실측 어휘 8개로 닫혀 있다. 새 라벨이 들어오면 영어 빌드가 그 자리에서
    # 멈춘다 — 영어 표에 한국어 칸 이름이 조용히 실리는 것보다 낫다.
    N_("회수 착수"), N_("FDA 등급 확정"), N_("FDA 공표"),
    N_("브랜드명"), N_("성분명"), N_("주성분"), N_("투여경로"), N_("허가번호"),
)

# 카드에서 **언어에 따라 갈리는 서사 필드** — Routine 이 원문을 요약해 만든 산문이라
# 번역이 아니라 **같은 요약의 다른 언어 출력**이다(설계 문서 §4). 영어판 카드는 이 다섯이
# 전부 있어야 성립한다. 하나라도 비면 그 브리프는 영어로 내지 않는다(반쪽 영어 금지).
CARD_NARRATIVE_FIELDS: tuple[str, ...] = (
    "title_issue", "summary", "implication", "key_facts", "checks",
)
# 그중 한국어가 비어 있으면 영어도 비어도 되는 둘(쓸 원문 정보가 없는 카드 — 2026-11-10).
CARD_NARRATIVE_OPTIONAL: tuple[str, ...] = ("implication", "checks")
# [2026-11-16 브리프 품질 ③] 소식·지침·고시 카드는 원문에 머리말 사실이 없으면 `key_facts` 도 비운다.
# 이 세 유형에서만 한국어 `key_facts` 가 비면 영어도 비어도 된다(inject_slots·merge_parts 와 같은 목록).
KEY_FACTS_OPTIONAL_CARD_TYPES: tuple[str, ...] = ("규제 소식", "지침·안내서", "고시·개정법령")

# [다국어 6단계 2026-09-04] 404 의 되돌림 카드 — **그 트리에 실제로 있는 면만** 싣는다.
# ★영어 트리에는 아카이브(영문 브리프가 있어야 선다)와 용어사전이 없다. 손으로 적은
#   여섯 장을 두 트리에 똑같이 그리면 404 를 고치려다 404 를 여섯 개 만든다 —
#   "없는 페이지로 보내는 링크는 무링크보다 나쁘다"가 여기서 가장 아프게 걸린다.
#   그래서 목록을 손으로 갈래별로 적지 않고 `en_paths`(실제 산출된 라우트)로 거른다.
NOT_FOUND_CARDS: tuple[tuple[str, str, str], ...] = (
    ("findings/", N_("지적사항 검색"), N_("규제기관 공개 지적사항을 검색합니다.")),
    ("findings/docs/", N_("문서로 찾기"), N_("실사 문서를 기관·연도로 묶어 봅니다.")),
    ("archive/", N_("주간 브리프 아카이브"), N_("매주 발행한 규제 소식을 모았습니다.")),
    ("library/", N_("규정·조항"), N_("기관별 조항 원문과 지침·문서.")),
    ("glossary/", N_("규제 용어사전"), N_("GMP·규제 용어를 쉬운 우리말로.")),
    ("", N_("홈으로"), N_("이번 주 브리프부터 다시 보기.")),
)


def not_found_cards(tr: Translator = _KO, lang: str = DEFAULT_LANG,
                    en_paths: "set[str] | None" = None) -> list[dict[str, str]]:
    """404 되돌림 카드 — 그 언어 트리에 **실제로 산출된** 면만 남긴다."""
    allowed = en_paths or set()
    return [{"path": path, "title": tr(title), "desc": tr(desc)}
            for path, title, desc in NOT_FOUND_CARDS
            if lang == DEFAULT_LANG or path in allowed]


def finding_body(f: dict[str, Any], lang: str = DEFAULT_LANG) -> str:
    """지적 본문 — **읽는 언어를 먼저**. 영어판은 규제기관 원문(`text_orig`), 한국어판은
    국문(`text_ko`). 한쪽이 비면 있는 쪽을 쓴다(빈 화면보다 낫다).

    [다국어 4단계 2026-09-04] `text_orig` 는 `findings_docs_refresh.py` 가 국문과 다를 때만
    싣는 필드다. 자르지 않는다 — 이 문장이 그 페이지의 색인 대상 본문이다.
    """
    ko = (f.get("text_ko") or "").strip()
    orig = (f.get("text_orig") or "").strip()
    return hide_reply_address((ko or orig) if lang == DEFAULT_LANG else (orig or ko))


# [SEO 2026-11-09] 얇은 문서·업체 페이지는 **구글봇에만** noindex 를 건다.
# 왜: 11-09 Search Console 에서 구글이 사이트를 알고리즘적으로 강등했고, "발견됨/크롤링됨 -
# 현재 색인 안 됨" 2,793장이 대부분 본문이 얇은 문서·업체 페이지(한국어·영어 모두)였다.
# 네이버가 우리 주 검색 유입이므로 `name="robots"` 는 쓰면 안 된다(네이버까지 빠진다) —
# `name="googlebot"` 만 쓴다. 판정은 렌더 입력(지적 수·본문 바이트)만으로 결정론이다.
# 임계 근거(11-09 실측, findings_docs.json): 문서 지적 본문 바이트 중앙값 ko 881 · en 872,
# 상위 10% 2.1KB. 보수적으로 "지적 4건 이하 **그리고** 본문 2KB 이하"만 얇다고 본다
# (ko 1,176 / 3,565 · en 1,177 / 3,415). 업체는 "문서 2건 **그리고** 대표 발췌 합 2KB 이하".
# 경계에 걸리면 색인 가능 쪽으로 둔다.
THIN_DOC_MAX_FINDINGS = 4
THIN_DOC_MAX_BYTES = 2048
THIN_FIRM_MAX_DOCS = 3   # [구글 회복 2026-12-11] 2→3 (국문·영문 공통 — 영문은 아래 EN_VERBATIM 이 어차피 전부 뺀다)
THIN_FIRM_MAX_EXCERPT_BYTES = 2048

# [구글 회복 2026-12-11 · 조치 2] 국문 문서 한 단계 위 임계(규칙 A2). 지적 8건 이하 **그리고** 본문 4KB 이하
# **그리고** GRM 고유 블록(비슷한 지적·인용 조항·GRM 요지)이 하나도 없는 문서. 블록 유무는 렌더 중에 정해지므로
# 판정은 `doc_a2_noindex` 한 함수고, 메타와 sitemap 제외가 같은 값을 본다(규칙 F 의 `_doc_bare` 와 같은 모양).
# 값은 4~6주 고정한다 — 주 단위로 오르내리면 구글 재평가와 어긋난다. 한 줄을 되돌리면 다음 빌드에서 전부 복귀.
THIN_DOC_A2_MAX_FINDINGS = 8
THIN_DOC_A2_MAX_BYTES = 4096

# [구글 회복 2026-12-11 · 조치 1] 영문 문서·조항·업체 트리는 공식 원문(FDA·EMA·eCFR 등)의 재게시라 GRM 고유
# 가치가 작다. 구글봇에만 noindex 하고 sitemap.xml 에서 뺀다 — 빙·네이버·ChatGPT 는 `googlebot` 메타를 보지 않아
# 그대로다(`name="robots"` 금지). 한 줄(False)로 끄면 다음 빌드에서 전부 복귀한다.
# 예외(자동 복귀): 그 페이지에 GRM 이 쓴 영문 산문이 실리면 — 조항 페이지의 '핵심 용어'(용어사전 easy_en 풀이)가
# 서면 색인 대상으로 남는다. 영문 문서·업체 페이지에는 아직 GRM 영문 산문 블록이 없다(요지는 국문 전용).
# 유지되는 영문 면: 용어사전·월간 주제 모음(/en/topics/)·사례 모음(/en/findings/clause·country·agency·examples…)·
# 브리프·홈 등 이 세 유형 밖의 모든 영문 페이지(원래 GRM 이 모아 쓴 면이다).
#: (상수 정본은 clause_text_page.EN_VERBATIM_GOOGLE_NOINDEX — 문서·업체·조항이 한 줄 하나로 켜고 끈다.)


def en_verbatim_noindex(lang: str) -> bool:
    """영문 트리의 문서·업체 페이지를 구글에서 뺄까(조치 1). 조항 페이지는 clause_text_page 가 같은 상수를 본다."""
    return clause_text_page.EN_VERBATIM_GOOGLE_NOINDEX and lang != DEFAULT_LANG


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def is_thin_doc_page(doc: dict[str, Any], lang: str = DEFAULT_LANG) -> bool:
    """문서 페이지(findings_doc.html)가 얇은가 — 지적 수·그 언어 본문 바이트로만 판정."""
    findings = doc.get("findings") or []
    total = sum(_utf8_len(finding_body(f, lang)) for f in findings)
    return len(findings) <= THIN_DOC_MAX_FINDINGS and total <= THIN_DOC_MAX_BYTES


def is_a2_thin_doc_page(doc: dict[str, Any], lang: str = DEFAULT_LANG) -> bool:
    """규칙 A2 의 크기 조건(지적 수·본문 바이트) — GRM 블록 유무는 따로 본다(`doc_a2_noindex`)."""
    findings = doc.get("findings") or []
    total = sum(_utf8_len(finding_body(f, lang)) for f in findings)
    return (len(findings) <= THIN_DOC_A2_MAX_FINDINGS and total <= THIN_DOC_A2_MAX_BYTES)


def doc_a2_noindex(doc: dict[str, Any], lang: str, similar: Any, cited_clauses: Any,
                   gist: Any) -> bool:
    """[구글 회복 2026-12-11 규칙 A2] 국문 문서 — 크기가 A2 이하이고 강한 GRM 블록(비슷한 지적·인용 조항·요지)이
    없으면 구글에서 뺀다. 영문은 EN_VERBATIM 이 전부 맡으므로 여기서는 국문만 본다."""
    return (lang == DEFAULT_LANG and is_a2_thin_doc_page(doc, lang)
            and not any(bool(x) for x in (similar, cited_clauses, gist)))


# [A2 개방 표본 2026-12-16 · 대표 결정 "추천대로 7건만 열어"] DB 인용 조항(#2247)이 화면에 붙었는데 규칙 A2
# 하나 때문에 구글에서 빠진 국문 문서를 **고정 목록으로만** 연다. 판정 규칙으로 고르면 빌드마다 바뀌므로 목록이 정본.
# 규칙 A(얇음)·B(중복)·영문은 건드리지 않는다 — A2 판정 한 곳에서만 본다. 4주 비교 2027-01-13 무렵.
# 상한 7 = 승인 범위. 실제 목록은 화면에 조항 블록이 서는 3건(212·606·630 조항은 조항 페이지가 없어 블록이 안 선다).
A2_CLAUSE_OPEN_FILE = WEB_DIR / "data" / "a2_clause_index_open.json"
A2_CLAUSE_OPEN_CAP = 7


def load_a2_clause_open(path: Path = A2_CLAUSE_OPEN_FILE) -> "frozenset[str]":
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return frozenset()
    slugs = data.get("slugs") if isinstance(data, dict) and data.get("schema_version") == 1 else None
    if not isinstance(slugs, list):
        return frozenset()
    return frozenset(s for s in slugs[:A2_CLAUSE_OPEN_CAP] if isinstance(s, str) and s)


def a2_clause_open(doc: dict[str, Any], lang: str, cited_clauses: Any,
                   open_slugs: "frozenset[str]") -> bool:
    """A2 로 뺄 문서라도 고정 목록에 있고 화면에 인용 조항이 실제로 서면 연다(국문만)."""
    return lang == DEFAULT_LANG and doc.get("slug") in open_slugs and bool(cited_clauses)


def is_thin_firm_page(firm: dict[str, Any], lang: str = DEFAULT_LANG) -> bool:
    """업체 페이지(findings_firm_page.html)가 얇은가 — 그 언어 트리의 문서 수와, 페이지에
    실제로 실리는 문서별 대표 발췌(첫 지적) 바이트 합으로만 판정."""
    # [업체 축 2026-12-16] 판정은 **개별 페이지가 있는 문서**로만 한다 — 원문 링크 한 줄뿐인
    # 업체 기록 행(firm_record_row 가 표시)을 세면 같은 업체가 기준을 바꾸지 않고도 색인 대상으로 넘어간다.
    # 그 판단은 색인 담당의 몫이라 여기서 기준을 넓히지 않는다(종전 페이지는 판정 불변).
    docs = [d for d in (firm.get("documents") or []) if not d.get("firm_record")]
    excerpt = sum(_utf8_len(finding_body(d["findings"][0], lang))
                  for d in docs if d.get("findings"))
    return len(docs) <= THIN_FIRM_MAX_DOCS and excerpt <= THIN_FIRM_MAX_EXCERPT_BYTES


# [구글 품질 1단계 2026-11-19] 중복 문서(규칙 B)도 구글에서만 뺀다.
# 왜: HC 보고서는 표준 문구를 써서 영문 지적의 92%가 다른 문서와 글자까지 같다. 얇지 않아도
# "다른 문서의 사본"이라 사이트 단위 품질 판정을 끌어내린다(범위안 2026-11-19, 대표 결정 1).
# 판정 단위는 **지적 하나의 본문**(그 언어로 페이지에 실리는 것 — finding_body)이고, 공백·대소문자만
# 정규화해 **다른 문서**에 글자 그대로 있으면 중복이다. 비교 모집단은 같은 언어 본문의 전 문서다.
# 렌더 입력만으로 결정론이라, 2단계 보강으로 본문이 달라지면 다음 빌드에서 자동으로 돌아온다.
DUP_DOC_MIN_RATIO = 0.8


def _dup_key(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def doc_duplicate_ratios(documents: list[dict[str, Any]],
                         lang: str = DEFAULT_LANG) -> dict[str, float]:
    """document_id → 지적 가운데 다른 문서에도 글자 그대로 있는 비율(0~1). 지적이 없으면 0."""
    owners: dict[str, set[str]] = {}
    keys_by_doc: dict[str, list[str]] = {}
    for d in documents:
        keys = [k for k in (_dup_key(finding_body(f, lang)) for f in d.get("findings") or []) if k]
        keys_by_doc[d["document_id"]] = keys
        for k in keys:
            owners.setdefault(k, set()).add(d["document_id"])
    return {i: (sum(1 for k in keys if len(owners[k]) > 1) / len(keys) if keys else 0.0)
            for i, keys in keys_by_doc.items()}


def is_duplicate_doc_page(doc: dict[str, Any], ratios: dict[str, float]) -> bool:
    """규칙 B — 지적의 80% 이상이 다른 문서에 글자 그대로 있다(ratios 는 그 언어로 잰 값)."""
    return ratios.get(doc.get("document_id", ""), 0.0) >= DUP_DOC_MIN_RATIO


def doc_has_grm_addition(similar: Any, cited_clauses: Any, standard_refs: Any,
                         doc_terms: Any, backlinks: Any) -> bool:
    """[구글 유입 2026-11-27 규칙 F] 문서 페이지에 GRM 고유 블록(비슷한 지적·인용 조항·기준 링크·
    관련 용어·실린 브리프 호)이 하나라도 서는가. 렌더가 이 함수 하나로 meta 와 sitemap 제외를 정한다.
    하나라도 생기면 다음 빌드에서 구글 색인 대상으로 자동 복귀."""
    cells = backlinks.get("cells") if isinstance(backlinks, dict) else backlinks
    return any(bool(x) for x in (similar, cited_clauses, standard_refs, doc_terms, cells))


def google_noindex_doc_page(doc: dict[str, Any], lang: str,
                            ratios: dict[str, float],
                            allow: "frozenset[str]" = frozenset()) -> bool:
    """문서 페이지를 구글에서 뺄까(A 얇음 · B 중복 · 영문 원문 재게시). 템플릿 메타와 sitemap 이 **이 함수 하나**를
    본다. (A2 는 렌더 중 GRM 블록을 본 뒤에 정해져 `doc_a2_noindex` 가 따로 맡는다.)

    `allow`(영문만 — 검색 착지 수요 허용목록, K1)에 든 슬러그는 A·B·영문 재게시 여도 뺀다(구글에 연다)."""
    if lang != DEFAULT_LANG and doc.get("slug") in allow:
        return False
    return (is_thin_doc_page(doc, lang) or is_duplicate_doc_page(doc, ratios)
            or en_verbatim_noindex(lang))


def google_noindex_firm_page(firm: dict[str, Any], lang: str) -> bool:
    """업체 페이지를 구글에서 뺄까(C 얇음 · 영문 원문 재게시). 메타와 sitemap 이 이 함수 하나를 본다."""
    return is_thin_firm_page(firm, lang) or en_verbatim_noindex(lang)


# [조항 알림 시범 2026-12-22] 알림 상자를 붙일 조항 — 방문 상위 조항(rum_path_daily_clean, 한·영 합산,
# 최근 60일·서로 다른 날 4일 이상)을 손으로 뽑아 둔 목록이다. 상한 CLAUSE_WATCH_CAP 개를 넘으면 앞에서 자른다.
# 없거나 모양이 다르면 빈 목록 — 상자 없음(종전 구독 칸 그대로).
CLAUSE_WATCH_FILE = WEB_DIR / "data" / "clause_watch_pilot.json"
CLAUSE_WATCH_CAP = 20
_CLAUSE_WATCH_HREF = re.compile(r"clauses/[a-z0-9-]+(?:/[a-z0-9-]+){2}/")


def load_clause_watch(path: Path = CLAUSE_WATCH_FILE) -> "frozenset[str]":
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return frozenset()
    hrefs = data.get("hrefs") if isinstance(data, dict) and data.get("schema_version") == 1 else None
    if not isinstance(hrefs, list):
        return frozenset()
    return frozenset(h for h in hrefs[:CLAUSE_WATCH_CAP]
                     if isinstance(h, str) and _CLAUSE_WATCH_HREF.fullmatch(h))


def clause_watch_key(href: str, pilot: "frozenset[str]", enabled: "bool | None" = None) -> str:
    """시범 조항이면 Brevo CLAUSE_WATCH 에 실을 조항 키(예: eu-gmp/annex1/9-30), 아니면 빈 문자열.
    enabled 를 안 주면 env 게이트 CLAUSE_WATCH_FIELD(GRM_CLAUSE_WATCH)를 부를 때 읽는다."""
    if enabled is None:
        enabled = CLAUSE_WATCH_FIELD
    if not enabled or href not in pilot:
        return ""
    return href[len("clauses/"):].rstrip("/")


# [구글 개방 K1 2026-12-14] 검색엔진으로 실제 착지한 영문 문서만 구글에 연다(대표 결정 12-14).
# 정본은 en_search_demand_refresh.py 가 rum_referrer_path_daily_clean(최근 60일·2회 이상)에서 만든
# web/data/en_search_demand.json — 슬러그만 싣는다. 상한 EN_SEARCH_DEMAND_CAP 장을 넘으면 앞에서 자른다
# (대량 개방은 11-09 품질 강등 재발 위험). 없거나 모양이 다르면 빈 목록 — 지금 규칙 그대로.
EN_SEARCH_DEMAND_FILE = WEB_DIR / "data" / "en_search_demand.json"
EN_SEARCH_DEMAND_CAP = 50


def load_en_search_demand(path: Path = EN_SEARCH_DEMAND_FILE) -> "frozenset[str]":
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return frozenset()
    slugs = data.get("slugs") if isinstance(data, dict) and data.get("schema_version") == 1 else None
    if not isinstance(slugs, list):
        return frozenset()
    return frozenset(s for s in slugs[:EN_SEARCH_DEMAND_CAP] if isinstance(s, str) and s)


# ── [SEO 2단계 2026-11-09] 문서·업체 페이지의 GRM 고유 맥락 ─────────────────────────
# 1단계(googlebot noindex)는 얇은 페이지를 빼는 것이었고, 이 단계는 **원문에 없는 정보**를
# 더한다. 문서 페이지는 공개 문서를 옮긴 것이라 그대로는 사본이다. 우리만 가진 연결 두 가지를
# 붙인다 — 둘 다 데이터가 있을 때만 블록이 생긴다(빈 제목 금지):
#   ① 다른 업체의 비슷한 지적 — 지식그래프 엣지(finding_similar, 점수 0.40 이상·같은 문서 유형).
#      정본 web/data/findings_similar.json(findings_docs_refresh.py · findings_similar_edges RPC).
#   ② 이 문서가 인용한 조항 — 조항 페이지가 실제로 있는 21 CFR 섹션만, 다른 문서 수와 함께.
# 업체 페이지에는 ①을 업체 단위로 모은 "비슷한 지적을 받은 다른 업체"를 붙인다.
FINDINGS_SIMILAR_FILE = WEB_DIR / "data" / "findings_similar.json"
SIMILAR_SHOW_PER_DOC = 5
SIMILAR_EXCERPT_CHARS = 160
FIRM_SIMILAR_SHOW = 6


def load_findings_similar(path: Path = FINDINGS_SIMILAR_FILE) -> dict[str, list[list[Any]]]:
    """문서 id → [[이 문서 지적 id, 대상 문서 id, 대상 지적 id, 점수], ...]. 없거나 모양이
    다르면 빈 dict — 부가 정보라 블록만 꺼지고 빌드는 계속된다."""
    if not path.is_file():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    if obj.get("schema_version") != "grm-findings-similar/v1":
        return {}
    by_doc = obj.get("by_document")
    return by_doc if isinstance(by_doc, dict) else {}


def _excerpt(text: str, limit: int = SIMILAR_EXCERPT_CHARS) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sp = cut.rfind(" ")
    if sp >= limit * 0.6:
        cut = cut[:sp]
    return cut.rstrip(" ,.;:·") + "…"


def doc_similar_view(doc: dict[str, Any], entries: "list[list[Any]] | None",
                     docs_by_id: dict[str, dict[str, Any]], lang: str = DEFAULT_LANG,
                     allowed_slugs: "set[str] | None" = None,
                     canonical=lambda k: k,
                     limit: int = SIMILAR_SHOW_PER_DOC) -> list[dict[str, Any]]:
    """문서 페이지 "다른 업체의 비슷한 지적" 행. 대상 문서가 그 언어 트리에 **실제로 있는**
    것만, 같은 업체(정규화 키)는 빼고, 업체당 1건. 데이터 순서(점수순)를 그대로 따른다."""
    if not entries:
        return []
    numbers = wl_reply_eval.finding_numbers(doc)
    known = {f.get("finding_id") for f in doc.get("findings") or []}
    own = canonical(doc.get("firm_key") or "")
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in entries:
        if not isinstance(row, list) or len(row) != 4:
            continue
        src_fid, tdoc_id, tfid, _score = row
        target = docs_by_id.get(tdoc_id)
        if target is None or src_fid not in known or target is doc:
            continue
        if allowed_slugs is not None and target["slug"] not in allowed_slugs:
            continue
        tkey = canonical(target.get("firm_key") or "") or target["slug"]
        if (own and tkey == own) or tkey in seen:
            continue
        tf = next((f for f in target.get("findings") or [] if f.get("finding_id") == tfid), None)
        if tf is None:
            continue
        body = finding_body(tf, lang).strip()
        if not body or (lang != DEFAULT_LANG and _HANGUL_RE.search(body)):
            continue
        seen.add(tkey)
        out.append({
            "slug": target["slug"], "finding_id": tfid, "document_id": tdoc_id,
            "firm_name": target.get("firm_name") or "",
            "agency": target.get("agency") or "",
            "date": doc_display_date(target),
            "excerpt": _excerpt(body), "no": numbers.get(src_fid),   # 원문 번호를 아는 지적만
        })
        if len(out) >= limit:
            break
    return out


# [지식그래프 빈틈 12-15] DB 조항 엣지(finding_clause) 의 공개 사본 — findings_docs_refresh.py 가
# findings_clause_edges RPC(189)로 쓴다. 문서 id → [[지적 id, 조항 키, 원 표기], ...]. 키는 두 가지만:
# `21 CFR 211.42`(483 표준 관찰문 조항 등) · `Canada C.02.015`(캐나다 원문 regulation 필드).
FINDINGS_CLAUSES_FILE = WEB_DIR / "data" / "findings_clauses.json"
_HC_CLAUSE_KEY_RE = re.compile(r"^Canada (C\.\d{2}[A-Z]?\.\d{3})$")


def load_findings_clauses(path: Path = FINDINGS_CLAUSES_FILE) -> dict[str, list[list[str]]]:
    """없거나 모양이 다르면 빈 dict — 부가 정보라 블록이 본문 cfr_refs 만으로 돌아간다."""
    if not path.is_file():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    if obj.get("schema_version") != "grm-findings-clauses/v1":
        return {}
    by_doc = obj.get("by_document")
    return by_doc if isinstance(by_doc, dict) else {}


def load_other_clause_findings(path: Path = FINDINGS_CLAUSES_FILE) -> list[dict[str, Any]]:
    """[조항 건수 2026-12-30] 자기 페이지가 없는 공개 문서의 지적과 그 조항(findings_docs_refresh.write_clauses).
    파일이나 칸이 없으면 빈 목록 — 종전처럼 문서 페이지의 지적만 센다."""
    if not path.is_file():
        return []
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return []
    rows = obj.get("other_findings") if obj.get("schema_version") == "grm-findings-clauses/v1" else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _hc_clause_title(raw_ref: str) -> str:
    """'C.02.015 - Quality control department' → 'Quality control department'(원문 그대로, 번역 안 함)."""
    _, sep, title = (raw_ref or "").partition(" - ")
    return title.strip() if sep else ""


def _finding_text_ok(f: dict[str, Any], lang: str) -> bool:
    body = finding_body(f, lang)
    return bool(body.strip()) and not (lang != DEFAULT_LANG and _HANGUL_RE.search(body))


def hc_clause_doc_counts(documents: list[dict[str, Any]], clauses_by_doc: dict[str, list[list[str]]],
                         lang: str = DEFAULT_LANG,
                         allowed_slugs: "set[str] | None" = None) -> dict[str, int]:
    """캐나다 조항 번호 → 그 조항으로 지적된 공개 문서 수(그 언어 트리, 본문이 그 언어로 있는 지적만).
    21 CFR 은 조항 페이지 집계(clause_views)를 그대로 쓰므로 여기서 세지 않는다."""
    counts: dict[str, int] = {}
    for d in documents:
        rows = clauses_by_doc.get(d.get("document_id") or "")
        if not rows or (allowed_slugs is not None and d.get("slug") not in allowed_slugs):
            continue
        by_id = {f.get("finding_id"): f for f in d.get("findings") or []}
        keys = set()
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                continue
            m = _HC_CLAUSE_KEY_RE.match(row[1] or "")
            f = by_id.get(row[0])
            if m and f is not None and _finding_text_ok(f, lang):
                keys.add(m.group(1))
        for k in keys:
            counts[k] = counts.get(k, 0) + 1
    return counts


def doc_clause_view(doc: dict[str, Any], clause_by_section: dict[str, dict[str, Any]],
                    lang: str = DEFAULT_LANG,
                    kg_rows: "list[list[str]] | None" = None,
                    hc_counts: "dict[str, int] | None" = None,
                    hc_by_section: "dict[str, dict[str, Any]] | None" = None,
                    mfds_by_section: "dict[str, dict[str, Any]] | None" = None) -> list[dict[str, Any]]:
    """이 문서가 인용한 조항. 근거는 두 갈래를 합친다.
    · 21 CFR 섹션 — 본문 cfr_refs + DB 조항 엣지(483 표준 관찰문 조항 등). **조항 페이지가 있는 것**만, 링크.
      `others` 는 조항 페이지 집계(본문 cfr_refs 기준) 문서 수에서, 이 문서가 그 집계에 들어 있으면 뺀 값.
    · 캐나다 C.02.xxx — 원문 regulation 필드에서 온 엣지. 조항 페이지(`hc_by_section`)가 있으면 링크하고
      `others` 도 그 페이지 문서 수에서 센다. 없으면 링크 없이 번호·원 제목만.
    [2026-12-16] 조항 페이지 집계가 DB 엣지도 세므로, 엣지로 이 문서가 들어간 섹션도 `counted` 로 본다.
    · 식약처 별표 호 — DB 엣지. **조항 페이지(`mfds_by_section`)가 있는 것만**, 링크(2026-12-16).
    같은 조항이 다른 공개 문서에 하나도 없으면 싣지 않는다(기존 규칙)."""
    findings = doc.get("findings") or []
    mfds_nos: dict[str, list[int]] = {}
    idx = {f.get("finding_id"): i for i, f in enumerate(findings, 1)}
    nos: dict[str, list[int]] = {}
    counted: set[str] = set()            # 조항 페이지 집계에 이 문서가 들어간 섹션(본문 cfr_refs + 그 언어 본문)
    for i, f in enumerate(findings, 1):
        for sec in sorted({_cfr_section_of(r) for r in (f.get("cfr_refs") or [])} - {""}):
            if sec in clause_by_section:
                nos.setdefault(sec, []).append(i)
                if _finding_text_ok(f, lang):
                    counted.add(sec)
    hc_nos: dict[str, list[int]] = {}
    hc_title: dict[str, str] = {}
    for row in kg_rows or []:
        if not isinstance(row, list) or len(row) != 3 or row[0] not in idx:
            continue
        i = idx[row[0]]
        sec = _cfr_section_of(row[1])
        if sec:
            if sec in clause_by_section and i not in nos.setdefault(sec, []):
                nos[sec].append(i)
            if sec in clause_by_section and _finding_text_ok(findings[i - 1], lang):
                counted.add(sec)
            continue
        mk = mfds_clause_key_of(row[1])
        if mk:
            k = mfds_clause_section(*mk)
            if k in (mfds_by_section or {}) and _finding_text_ok(findings[i - 1], lang):
                if i not in mfds_nos.setdefault(k, []):
                    mfds_nos[k].append(i)
            continue
        m = _HC_CLAUSE_KEY_RE.match(row[1] or "")
        if m and _finding_text_ok(findings[i - 1], lang):
            k = m.group(1)
            if i not in hc_nos.setdefault(k, []):
                hc_nos[k].append(i)
            hc_title.setdefault(k, _hc_clause_title(row[2]))
    out = []
    for sec in sorted(nos, key=lambda s: tuple(int(p) for p in s.split("."))):
        c = clause_by_section[sec]
        others = c["documents"] - (1 if sec in counted else 0)
        if others < 1:
            continue
        out.append({"code": c["code"], "slug": c["slug"], "title_en": c.get("title_en") or "",
                    "others": others, "nos": sorted(nos[sec])})
    for k in sorted(hc_nos):
        page_view = (hc_by_section or {}).get(k)
        others = (page_view["documents"] if page_view else (hc_counts or {}).get(k, 0)) - 1
        if others < 1:
            continue
        out.append({"code": k, "slug": page_view["slug"] if page_view else "",
                    "title_en": (page_view or {}).get("title_en") or hc_title.get(k, ""),
                    "others": others, "nos": sorted(hc_nos[k])})
    for k in sorted(mfds_nos, key=lambda s: clause_sort_key(mfds_by_section[s])):
        page_view = mfds_by_section[k]
        others = page_view["documents"] - 1        # 이 문서도 그 페이지 집계에 들어 있다(같은 엣지·같은 언어 판정)
        if others < 1:
            continue
        out.append({"code": k, "slug": page_view["slug"], "title_en": page_view.get("title_en") or "",
                    "others": others, "nos": sorted(mfds_nos[k])})
    return out


#: [시안 2 2026-12-20 · 대표 승인] 문서 위쪽 '같은 조항, 다른 회사' — 조항 수·조항당 업체 수 상한.
DOC_PEER_CLAUSES = 3
DOC_PEERS_PER_CLAUSE = 2


def doc_clause_peers(doc: dict[str, Any], cited_clauses: "list[dict[str, Any]] | None",
                     clause_by_slug: "dict[str, dict[str, Any]]", docs_by_id: "dict[str, dict[str, Any]]",
                     doc_slugs: "set[str] | None", canonical=lambda k: k) -> list[dict[str, Any]]:
    """[시안 2] 이 문서가 인용한 조항(조항 페이지가 있는 것)마다, 그 조항 페이지에 이미 실린 최근 사례(samples)에서
    **다른 업체** 문서 DOC_PEERS_PER_CLAUSE 건. 새 연결을 만들지 않는다 — 인용(cited_clauses)과 조항 페이지 표본만 쓴다.
    그 언어 트리에 페이지가 있는 문서만(doc_slugs). 같은 업체(정규화 firm_key)·같은 문서는 뺀다. 순수·결정론."""
    own = canonical(doc.get("firm_key") or "")
    out: list[dict[str, Any]] = []
    for c in cited_clauses or []:
        v = clause_by_slug.get(c.get("slug") or "")
        if not v:
            continue
        rows = sorted(v.get("samples") or [],
                      key=lambda r: (r.get("published_date") or "", r.get("document_id") or ""), reverse=True)
        peers, seen = [], set()
        for r in rows:
            slug = r.get("doc_slug") or ""
            if not slug or slug == doc.get("slug") or (doc_slugs is not None and slug not in doc_slugs):
                continue
            src = docs_by_id.get(r.get("document_id") or "") or {}
            fk = canonical(src.get("firm_key") or "") or slug
            if (own and fk == own) or fk in seen:
                continue
            seen.add(fk)
            peers.append({"slug": slug, "firm_name": r.get("firm_name") or "",
                          "published_date": r.get("published_date") or ""})
            if len(peers) == DOC_PEERS_PER_CLAUSE:
                break
        if peers:
            out.append({"code": c["code"], "title_en": c.get("title_en") or "", "slug": c["slug"], "peers": peers})
            if len(out) == DOC_PEER_CLAUSES:
                break
    return out


STANDARD_REFS_SHOW = 6


def doc_standard_view(doc: dict[str, Any], text_view: dict[str, Any],
                      labels: "dict[str, tuple[str, str]]",
                      limit: int = STANDARD_REFS_SHOW) -> list[dict[str, str]]:
    """[GRM 연결 빈 문서 2026-11-20] 이 문서의 지적 본문이 적은 기준의 **원문 페이지**(/clauses/) 링크.
    비슷한 지적도 조항 지도도 없는 문서에만 쓴다(호출부가 가른다). 라벨→주소는 ref_href 가 확실할 때만 낸다."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for label in clause_text_page.cited_standard_labels(doc):
        href = clause_text_page.ref_href(text_view, label)
        if not href or href in seen or href not in labels:
            continue
        seen.add(href)
        code, title = labels[href]
        out.append({"href": href, "code": code, "title": title})
        if len(out) >= limit:
            break
    return out


def firm_similar_view(firm_docs: list[dict[str, Any]],
                      similar: dict[str, list[list[Any]]],
                      docs_by_id: dict[str, dict[str, Any]], lang: str,
                      allowed_slugs: "set[str] | None", canonical,
                      firm_slug_of, limit: int = FIRM_SIMILAR_SHOW) -> list[dict[str, Any]]:
    """업체 페이지 "비슷한 지적을 받은 다른 업체" — 이 업체 문서들의 행을 업체 단위로 모은다.
    `count` = 이 업체 문서 중 그 업체와 이어진 문서 수. 목적지는 그 업체 페이지(그 트리에
    있을 때) 아니면 가장 비슷한 문서 페이지."""
    agg: dict[str, dict[str, Any]] = {}
    for d in firm_docs:
        for row in doc_similar_view(d, similar.get(d.get("document_id") or ""), docs_by_id,
                                    lang, allowed_slugs, canonical, limit=SIMILAR_SHOW_PER_DOC):
            target = docs_by_id[row["document_id"]]
            key = canonical(target.get("firm_key") or "") or target["slug"]
            a = agg.setdefault(key, {"name": row["firm_name"], "count": 0, "docs": set(),
                                     "slug": row["slug"], "finding_id": row["finding_id"],
                                     "firm_slug": firm_slug_of(target)})
            if d["slug"] not in a["docs"]:
                a["docs"].add(d["slug"])
                a["count"] += 1
    own = {canonical(d.get("firm_key") or "") for d in firm_docs} - {""}
    rows = sorted((a for k, a in agg.items() if k not in own),
                  key=lambda a: (-a["count"], a["name"].lower(), a["slug"]))
    return [{k: v for k, v in a.items() if k != "docs"} for a in rows[:limit]]


# ── [식약처 GMP 적합판정 2026-11-11] 업체 페이지 "식약처 GMP 적합판정 이력" 한 줄 ──────────
# 원장 mfds_gmp_cert(142)는 닫혀 있다 → 업체와 연결된 행만 공개 칸으로 뽑은 스냅샷
# (web/data/mfds_gmp_cert.json, findings_docs_refresh.py 가 mfds_gmp_cert_public RPC 로 주 1회 갱신).
# 연결은 DB 가 정한다(사업자번호 > 업체명 원문 > 법인격만 접은 이름, 모호하면 미연결) — 렌더는
# 키만 맞춘다. 원천 값이 전부 한국어라 **한국어 트리에만** 싣는다. 파일이 없거나 모양이 다르면 표시만 꺼진다.
MFDS_GMP_CERT_FILE = WEB_DIR / "data" / "mfds_gmp_cert.json"
MFDS_GMP_CERT_SCHEMA = "grm-mfds-gmp-cert-public/v1"


def load_mfds_gmp_certs(path: Path) -> "dict[str, Any] | None":
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not isinstance(obj, dict) or obj.get("schema_version") != MFDS_GMP_CERT_SCHEMA:
        return None
    if not _IA_DATE_RE.match(str(obj.get("measured_on") or "")) or not isinstance(obj.get("by_firm"), dict):
        return None
    return obj


def firm_gmp_cert_index(snapshot: "dict[str, Any] | None", canon) -> dict[str, list[dict[str, Any]]]:
    """정본 업체 키 → 화면 행(현재 목록 먼저, 유효기한 늦은 순). 깨진 행은 버린다."""
    out: dict[str, list[dict[str, Any]]] = {}
    for key, rows in ((snapshot or {}).get("by_firm") or {}).items():
        if not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            until = str(r.get("valid_until") or "")
            kind = str(r.get("product_kind") or "").strip()
            if not kind or not _IA_DATE_RE.match(until):
                continue
            out.setdefault(canon(key), []).append({
                "product_kind": kind,
                "dosage_group": str(r.get("dosage_group") or "").strip(),
                "factory_addr": " ".join(str(r.get("factory_addr") or "").split()),
                "valid_until": until,
                "listed_now": r.get("listed_now") is True,
            })
    for rows in out.values():
        rows.sort(key=lambda r: r["valid_until"], reverse=True)
        rows.sort(key=lambda r: not r["listed_now"])
    return out


def firm_gmp_current(index: dict[str, list[dict[str, Any]]], measured_on: str) -> dict[str, list[dict[str, Any]]]:
    """업체 페이지에 싣는 판정서 — 조회 화면(205 firm_mfds_timeline)과 같이 지금 목록에 있고 기한이 남은 것만.

    갱신된 판정서는 옛 행이 원장에 남아, 새 판정서가 있는 업체에 '현재 목록에 없음' 줄이 함께 보였다(2026-12-28 15곳).
    205 의 안전판도 같은 뜻으로 둔다: 목록에서 본 행이 전체의 절반이 안 되면 덜 받은 날이라 보고 거르지 않는다.
    기한은 빌드 날짜가 아니라 확인한 날로 견준다(같은 입력 = 같은 화면).
    """
    rows = [r for v in index.values() for r in v]
    if 2 * sum(r["listed_now"] for r in rows) < len(rows):
        return index
    kept = {k: [r for r in v if r["listed_now"] and r["valid_until"] >= measured_on] for k, v in index.items()}
    return {k: v for k, v in kept.items() if v}


# ── [수입경보 1단계 2026-11-10] 업체 페이지 상단 "FDA 수입경보 대상" ─────────────────────
# 원천 표 import_alert_listing(132)은 RLS 로 닫혀 있다(service_role 전용) → 공개 필드만 뽑은
# 스냅샷(web/data/import_alerts.json, import_alerts_refresh.py)을 커밋하고 정적으로 렌더한다.
# 파일이 없거나 모양이 다르면 표시만 꺼진다(빌드는 계속).
#
# ★매칭 규칙(오매칭 금지 — 애매하면 매칭하지 않는다). 업체 페이지는 **회사명 단위**(findings
#   firm_key + 별칭)이고 수입경보는 **제조소 단위**(경보·국가·이름)라, 문서 표기명 하나가 아래
#   두 키를 **모두** 같게 가질 때만 잇는다:
#   ① 수집기 정규화(collect_fda_import_alert.normalize_firm_name, 공백 제거) == 스냅샷 name_norm
#      (공백 제거) — 즉 import_alert_listing.firm_key 의 이름 부분.
#   ② 법인격 접미어까지 같다(LIMITED=LTD·PRIVATE=PVT·CORPORATION=CORP·INCORPORATED=INC·
#      COMPANY=CO 만 동의어). ①만 쓰면 "Baxter Healthcare Corporation"(미국) ↔ "Baxter
#      Healthcare"(캐나다), "Procter & Gamble Inc"(캐나다) ↔ "Procter & Gamble Co"(인도),
#      "The Wellness Pharmacy, LLC"(미국) ↔ "Wellness Pharmacy"(캐나다)가 붙는다(2026-11-09 원문 실측).
#   ③ 같은 이름(②의 키)이 수입경보에서 **두 나라 이상**에 있으면 그 이름은 매칭하지 않는다
#      (GlaxoSmithKline 영국·사우디 등 실측 10개 키 — findings 문서에는 국가가 없어 가를 수 없다).
#   그리고 화면에는 등재 제조소의 도시·국가를 함께 적는다(어느 사업장인지 독자가 본다).
IMPORT_ALERTS_FILE = WEB_DIR / "data" / "import_alerts.json"
# [해외 지적 사례 전체 2026-11-10] PMDA·MHRA 지적 사례 공개 스냅샷(deficiency_cases_refresh.py).
DEFICIENCY_CASES_FILE = WEB_DIR / "data" / "deficiency_cases.json"
IMPORT_ALERTS_SCHEMA = "grm-import-alerts/v1"
_IA_SUFFIX_SYNONYMS = {"LIMITED": "LTD", "PRIVATE": "PVT", "CORPORATION": "CORP",
                       "INCORPORATED": "INC", "COMPANY": "CO"}
_IA_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_IA_ALERT_RE = re.compile(r"^\d{2}-\d{2}$")


def load_import_alerts(path: Path) -> "dict[str, Any] | None":
    """수입경보 스냅샷. 없거나 깨졌거나 스키마가 다르면 None(표시 생략, 빌드 계속)."""
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not isinstance(obj, dict) or obj.get("schema_version") != IMPORT_ALERTS_SCHEMA:
        return None
    if not _IA_DATE_RE.match(str(obj.get("measured_on") or "")):
        return None
    if not isinstance(obj.get("listings"), list):
        return None
    return obj


def import_alert_strict_key(name: str) -> str:
    """법인격 접미어를 **남긴** 비교 키(동의어만 접는다). 선행 THE 만 뗀다."""
    s = unicodedata.normalize("NFKC", _html.unescape(name or "")).upper().replace("&", " AND ")
    s = "".join(ch if ch.isalnum() else " " for ch in s)
    toks = [_IA_SUFFIX_SYNONYMS.get(t, t) for t in s.split()]
    if toks and toks[0] == "THE":
        toks = toks[1:]
    return "".join(toks)


def import_alert_loose_key(name: str) -> str:
    """수집기 정규화(firm_key 의 이름 부분과 같은 규칙)."""
    return _ia.normalize_firm_name(_html.unescape(name or "")).replace(" ", "")


def build_import_alert_index(snapshot: "dict[str, Any] | None") -> dict[str, list[dict[str, Any]]]:
    """strict 키 → 현재 등재(active) 행들. 필드가 깨진 행은 버리고, 두 나라 이상에 걸친
    이름(규칙 ③)은 통째로 뺀다."""
    if not snapshot:
        return {}
    idx: dict[str, list[dict[str, Any]]] = {}
    for r in snapshot.get("listings") or []:
        if not isinstance(r, dict) or r.get("active") is not True:
            continue
        name, norm = r.get("firm_name"), r.get("name_norm")
        if not (isinstance(name, str) and name.strip() and isinstance(norm, str) and norm.strip()):
            continue
        if not _IA_ALERT_RE.match(str(r.get("alert_no") or "")) or not r.get("country"):
            continue
        key = import_alert_strict_key(name)
        if key:
            idx.setdefault(key, []).append(r)
    return {k: v for k, v in idx.items()
            if len({_ia.normalize_country(r["country"]) for r in v}) == 1}


def firm_import_alerts(names, index: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """업체 표기명들 → 화면 행(경보 번호순). 규칙 ①②를 모두 통과한 행만."""
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for name in sorted({n for n in names if n}):
        loose = import_alert_loose_key(name)
        for r in index.get(import_alert_strict_key(name), []):
            if not loose or r["name_norm"].replace(" ", "") != loose:
                continue
            ident = (r["alert_no"], r.get("firm_key") or r["firm_name"])
            if ident in seen:
                continue
            seen.add(ident)
            alert = _ia.ALERTS.get(r["alert_no"])
            out.append({
                "alert_no": r["alert_no"],
                "firm_name": r["firm_name"].strip(),
                "place": ", ".join(x for x in (str(r.get("city") or "").strip(),
                                               str(r.get("country") or "").strip()) if x),
                **import_alerts_page.site_view(r),
                "n_products": len(r.get("product_codes") or []),
                "url": _ia.URL_TMPL.format(page_id=alert["page_id"]) if alert else "",
                # [수입경보 2단계] 전체 목록 화면이 이 행을 업체 페이지로 잇는 키(화면 표시 안 함).
                "listing_key": str(r.get("firm_key") or ""),
            })
    out.sort(key=lambda a: (a["alert_no"], a["firm_name"]))
    return out


_SUB_BULLET = re.compile(r"(?:^|(?<=[.:;]) )o (?=\S)")
_SUB_BULLET_LOOSE = re.compile(r"(?:^|\s)o (?=\S)")


def request_rows(requests: "list[str]") -> "list[dict[str, Any]]":
    """FDA 요구 문장 → 목록 줄 [{text, sub}]. 원문의 둘째 단계 글머리표 'o' 로 시작하는 줄은 sub=True 이고 text 에서 'o' 를 뺀다.

    줄 첫머리이거나 앞 글이 마침표·쌍점으로 끝난 'o' 만 글머리표로 본다. 끝 표시 없이 이어 붙은 'o' 가 섞인 문장은
    마지막 항목이 어디서 끝나는지 알 수 없어 나누지 않고 그대로 둔다."""
    out: list[dict[str, Any]] = []
    for row in requests:
        marks = list(_SUB_BULLET.finditer(row))
        if not marks or len(marks) != len(_SUB_BULLET_LOOSE.findall(row)):
            out.append({"text": row, "sub": False})
            continue
        if marks[0].start():
            out.append({"text": row[:marks[0].start()], "sub": False})
        for m, nxt in zip(marks, [*(x.start() for x in marks[1:]), len(row)]):
            out.append({"text": row[m.end():nxt], "sub": True})
    return out


_O_MARK = re.compile(r"(?<=\s)o (?=\S)")


def break_o_items(html: Markup) -> Markup:
    """줄바꿈 없이 이어 붙은 경고서한의 둘째 단계 글머리표 'o' 앞에서 줄을 바꾼다. 글자는 그대로다.

    마지막 항목이 어디서 끝나는지는 원문에 없으므로 목록 칸으로 묶지 않고 줄만 나눈다(request_rows 가 못 나눈 글)."""
    return Markup(_O_MARK.sub("<br>o ", str(html)))


def doc_finding_anatomy(doc: dict[str, Any], f: dict[str, Any], lang: str,
                        link) -> "dict[str, Any] | None":
    """경고서한 지적 1건을 '지적 내용·회사 회신·FDA 판단·FDA 요구'로 나눈 표시용 뷰.

    FDA 경고서한만 나눈다 — 한국어 트리는 국문 번역을, 영어 트리는 규제기관 원문을 각자의
    표지어로 나눈다(같은 기능이 두 언어에 다 있어야 한다는 문서 언어판 구조 가드). 실제로
    읽는 본문의 문자로 규칙을 고른다(영어판이 원문 없이 국문으로 떨어지는 지적도 있다).
    나눌 근거가 없으면 None 이고 템플릿은 종전 문단을 낸다.
    `link` 는 문장 조각에 용어 링크를 끼우는 함수(페이지 단위 `used` 를 공유) — 부분마다
    따로 부르므로 같은 용어는 여전히 페이지에서 첫 곳 하나만 링크된다.
    """
    if doc.get("source") != "FDA Warning Letter":
        return None
    body = finding_body(f, lang)
    parts = split_wl_finding(body, "ko" if _HANGUL_RE.search(body) else "en")
    if parts is None:
        return None
    return {
        "lead": link(parts["lead"]),
        "issues": [{k: (link(v) if v else "") for k, v in it.items()} for it in parts["issues"]],
        "request_head": link(parts["request_head"]) if parts["request_head"] else "",
        "requests": [{**r, "text": link(r["text"])} for r in request_rows(parts["requests"])],
    }


def clause_text_cites(docs_data: "dict[str, Any] | None",
                      views: dict[str, dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    """[구글 품질 2단계 2026-11-20] 언어 → (조항 원문 페이지 주소 → 이 조항을 인용한 지적).

    렌더·sitemap 판정·테스트가 이 한 함수를 본다(갈라지지 않게). 영어 트리는 문서 페이지가 서는
    문서(doc_is_english)만, 본문은 원문(영어)만 센다 — findings/clause 영어판과 같은 규율."""
    docs = (docs_data or {}).get("documents") or []
    out = {DEFAULT_LANG: clause_text_page.citing_findings(
        docs, views[DEFAULT_LANG], lambda f: finding_body(f, DEFAULT_LANG))}
    if "en" in views:
        out["en"] = clause_text_page.citing_findings(
            docs, views["en"],
            lambda f: "" if _HANGUL_RE.search(finding_body(f, "en")) else finding_body(f, "en"),
            doc_ok=doc_is_english)
    return out


def clause_text_extras(docs_data: "dict[str, Any] | None", views: dict[str, dict[str, Any]],
                       glossary_terms: "list[dict[str, Any]]",
                       term_ids: "Any" = None) -> dict[str, dict[str, dict[str, Any]]]:
    """[조항 덧붙임 2026-11-27] 언어 → {"key_terms", "topic_cases", "counterparts"}(조항 원문 페이지 주소 → 블록 내용).

    렌더와 sitemap·googlebot 판정이 이 한 함수를 본다(`clause_text_cites` 와 같은 규율)."""
    docs = (docs_data or {}).get("documents") or []
    ids = set(term_ids) if term_ids is not None else None
    picks = clause_text_page.load_picks()
    counterparts = clause_text_page.load_counterparts()
    out = {}
    for lg, view in views.items():
        if lg == DEFAULT_LANG:
            body, ok = (lambda f: finding_body(f, DEFAULT_LANG)), None
        else:
            body = lambda f: "" if _HANGUL_RE.search(finding_body(f, "en")) else finding_body(f, "en")
            ok = doc_is_english
        out[lg] = {
            "key_terms": clause_text_page.key_terms_by_href(view, glossary_terms, lg, ids),
            "topic_cases": clause_text_page.topic_cases_by_href(docs, view, body, doc_ok=ok, picks=picks),
            "counterparts": clause_text_page.counterparts_by_href(view, counterparts),
        }
    return out


def doc_is_english(doc: dict[str, Any]) -> bool:
    """이 문서를 **영어 트리에 낼 수 있는가** — 원문이 실제로 영어인가.

    ★영어 껍데기에 한국어 본문을 담지 않는다는 것이 언어 트리의 유일한 기준이다. 판정은
    소스 이름이 아니라 **값**으로 한다(그래야 원천이 바뀌어도 저절로 옳다). 실측(2026-09-04):
    문서 3,305건 중 3,174건이 원문 전부 영어, 131건(전부 식약처)이 원문 한국어이고 **혼재는
    0건**이라 문서 단위 판정이 깨끗하게 성립한다. 지적 기준으로는 21,499건 중 96%가 영어다.

    빠진 131건은 번역이 누락된 것이 아니라 **원문이 한국어인 것**이다(식약처 지적의 영문화는
    설계 문서가 별도 트랙으로 둔 일이다). 그 사실은 영어 문서 색인이 화면에 밝힌다.
    """
    findings = doc.get("findings") or []
    if not findings:
        return False
    return not any(_HANGUL_RE.search(finding_body(f, "en")) for f in findings)


def load_partial_detail_ids(path: Path = PARTIAL_DETAIL_FILE) -> frozenset[str]:
    """483 '구체 내용' 에 "원문 일부" 를 붙일 지적 id. 판정은 content_completeness.
    partial_detail_notice 가 이미 했다(partial_detail_map.py). 없거나 깨지면 빈 집합."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(data, dict) or data.get("schema") != "grm-partial-detail/v1":
        return frozenset()
    return frozenset(str(i) for i in data.get("finding_ids") or [] if i)


def load_findings_detail_en(path: Path = FINDINGS_DETAIL_EN_FILE) -> dict[str, str]:
    """[영문 483 정적 상세 2026-12-14] 지적 id → 원문 상세. 없거나 깨지면 빈 사전(런타임이 종전대로 붙인다)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema_version") != "grm-finding-detail-en/v1":
        return {}
    details = data.get("details")
    if not isinstance(details, dict):
        return {}
    return {str(k): v for k, v in details.items() if k and isinstance(v, str) and v.strip()}


# content_completeness._SENTENCE_END_RE · doc-detail.js SENT_END 와 같은 규칙(tests/test_partial_detail_map.py 대조).
_DETAIL_SENT_END = re.compile(r"[.!?][)\"'”’]?\s*$")


def doc_static_details(doc: dict[str, Any], details: dict[str, str],
                       partial_ids: "frozenset[str]") -> "list[dict[str, Any] | None] | None":
    """[영문 483 정적 상세 2026-12-14 · 대표 결정] 지적마다 '구체 내용' 화면 값(doc.findings 와 같은 순서).

    doc-detail.js 가 브라우저에서 하던 일을 서버에서 한다 — 저장값은 자르지 않고, 끝에 붙은
    483 양식 바닥글만 화면에서 걷는다(trim_form_footer). 상세가 하나도 없으면 None."""
    out: "list[dict[str, Any] | None]" = []
    for f in doc.get("findings") or []:
        fid = f.get("finding_id") or ""
        orig = (details.get(fid) or "").strip()
        text = trim_form_footer(orig)[0] if orig else ""
        if not text:
            out.append(None)
            continue
        out.append({"text": text,
                    "partial": (not _DETAIL_SENT_END.search(orig)) and fid in partial_ids})
    return out if any(out) else None


def load_findings_docs(path: Path = FINDINGS_DOCS_FILE) -> "dict[str, Any] | None":
    """문서 단위 페이지 정본 로드. 부재 시 None → 섹션이 조용히 꺼진다.

    스키마 버전 불일치는 실패시킨다 — 모양이 바뀐 데이터를 옛 템플릿으로 렌더하면 실명
    업체 페이지 수천 장이 빈 채로 라이브에 나간다(없느니만 못하다).
    """
    if not path.exists():
        return None
    obj = json.loads(path.read_text(encoding="utf-8"))
    got = obj.get("schema_version")
    if got != "grm-findings-docs/v1":
        raise SystemExit(f"findings_docs 스키마 불일치: {got!r} (기대: grm-findings-docs/v1)")
    # DB 업체명에 엔티티가 글자로 남은 행이 있다("Dr. Reddy&#039;s"). 템플릿이 다시 이스케이프하므로 여기서 되돌린다.
    for row in (*(obj.get("documents") or []), *(obj.get("firm_records") or [])):
        if row.get("firm_name"):
            # 원천이 주소와 함께 적은 이름 끝에 남은 쉼표("Region Care, Inc.,")는 화면에서만 뗀다.
            row["firm_name"] = _unescape_entities(row["firm_name"]).rstrip(" ,")
    return obj


# [부적합 문서 개수 2026-12-25] EU·MHRA GMP 부적합 문서에 기관이 적은 결함 개수와, 결함별로 나눈 문서에서 어느 지적에도
# 들지 않은 글(기관 조치·추가 정보). findings_docs_refresh.py 가 RPC(213)로 쓴다. 비어 있으면 화면은 종전 "지적 N건" 그대로다.
NCR_NOTES_FILE = WEB_DIR / "data" / "ncr_doc_notes.json"


def attach_ncr_notes(docs_data: "dict[str, Any] | None", path: Path = NCR_NOTES_FILE) -> dict[str, dict[str, str]]:
    """문서 행에 `stated_label`({언어: 글})·`ncr_rest`({언어: 문단들})를 단다. 반환 {문서 id: stated_label} = 검색 화면용."""
    if not docs_data or not path.is_file():
        return {}
    obj = json.loads(path.read_text(encoding="utf-8"))
    if obj.get("schema_version") != ncr_deficiencies.NOTES_SCHEMA_VERSION:
        raise SystemExit(f"ncr_doc_notes 스키마 불일치: {obj.get('schema_version')!r}")
    notes = obj.get("documents") or {}
    labels: dict[str, dict[str, str]] = {}
    for row in (*(docs_data.get("documents") or []), *(docs_data.get("firm_records") or [])):
        note = notes.get(row.get("document_id"))
        # 숫자 문서 id 는 FDA 483 과 겹칠 수 있다 — 소스까지 같을 때만 그 문서의 값이다.
        if not note or note.get("source") != row.get("source"):
            continue
        if note.get("stated"):
            row["stated_label"] = {lg: ncr_deficiencies.count_label(note["stated"], lg) for lg in ("ko", "en")}
            labels[row["document_id"]] = row["stated_label"]
        # 아직 한 줄로 담긴 문서는 그 줄에 글 전체가 들어 있다 — 나머지를 또 보이지 않는다.
        if note.get("rest") and len(row.get("findings") or []) > 1:
            row["ncr_rest"] = {"en": note["rest"], "ko": note.get("rest_ko") or note["rest"]}
    return labels


def build_doc_evidence_url_index(
        docs_data: "dict[str, Any] | None") -> "dict[str, tuple[str, int]]":
    """[브리프→문서 페이지 내부링크 2026-09-23 · S-06] `evidence_url(정규화) → (slug, 지적건수)`.

    브리프 카드의 `sources.official_url` 과 문서 정본의 `evidence_url` 은 같은 1차 공식
    URL 을 가리키는 두 값이다(카드는 수집 당시 원문 링크, 문서는 그 문서 페이지의 근거
    링크) — 정규화(strip·trailing slash 제거·소문자화)해 맞대면 **정확히 일치하는 건만**
    잇는다(실측: 발행 카드 558장 중 161장). 문서 정본 안에서 evidence_url 은 유일하므로
    (실측 — 두 문서가 같은 URL 을 공유한 사례 0) 딕셔너리 하나로 충분하다.

    한 번만 지어 카드 뷰 루프마다 재사용한다(`_card_view` 호출부가 넘겨받는다) — 문서
    3천여 장을 카드마다 다시 스캔하면 브리프 108장 × 카드 수만큼 비용이 곱해진다.
    """
    index: dict[str, tuple[str, int]] = {}
    for doc in (docs_data or {}).get("documents") or []:
        url = (doc.get("evidence_url") or "").strip().rstrip("/").lower()
        slug = doc.get("slug") or ""
        if not url or not slug:
            continue
        index[url] = (slug, len(wl_reply_eval.shown_findings(doc)))   # 문서 화면의 지적 수
    return index


def build_doc_anatomy_slugs(docs_data: "dict[str, Any] | None") -> "set[str]":
    """[WL 해부 2026-10-31] 지적 하나라도 회신·판단으로 나뉘는 경고서한 문서의 slug.

    문서 페이지(`doc_finding_anatomy`)와 같은 판정(국문 본문 → split_wl_finding)이라
    카드의 "회신·판단까지 보기" 문구가 실제 화면과 어긋나지 않는다.
    """
    out: set[str] = set()
    for doc in (docs_data or {}).get("documents") or []:
        if doc.get("source") != "FDA Warning Letter" or not doc.get("slug"):
            continue
        if any(split_wl_finding(finding_body(f)) for f in doc.get("findings") or []):
            out.add(doc["slug"])
    return out


_FIRM_SLUG_KEEP = re.compile(r"[^a-z0-9]+")


def _firm_slug(firm_key: str) -> "str | None":
    """업체 정규화 키 → URL 안전 슬러그. 같은 키는 언제나 같은 슬러그(재실행 안정).

    `findings_docs_refresh._safe_slug` 와 같은 계약이다 — 읽을 수 있는 몸통을 남기되
    원본의 sha1 앞 8자를 접미해 충돌을 막는다. 접미가 **항상** 붙는 것이 문서 슬러그와
    다른 점인데, 업체 키는 한글·괄호가 흔해 몸통만으로는 서로 다른 업체가 같은 슬러그로
    뭉갤 수 있기 때문이다("(주)한국콜마" 와 "한국콜마" 는 다른 키다). 몸통이 통째로
    비는 한글 상호는 접미만으로 식별된다 — 읽기 좋진 않지만 **틀리지 않는다**.
    """
    key = (firm_key or "").strip().lower()
    if not key:
        return None
    body = _FIRM_SLUG_KEEP.sub("-", key).strip("-")[:60].rstrip("-")
    tail = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    return f"{body}-{tail}" if body else f"firm-{tail}"


def doc_source_label(doc: dict[str, Any]) -> str:
    """문서종류 표시값 — 문서종류가 아닌 값이면 **빈 문자열**(= 표기 생략).

    ★식약처 문서 121장은 `source` 가 기관 코드 그대로 `"MFDS"` 다. 그대로 쓰면 제목이
    "명문제약(주) — MFDS 지적사항"이 되어 실재하지 않는 문서종류를 단정하게 된다.
    없는 것을 지어내지도(예: "GMP 실사 보고서") 않고 코드를 노출하지도 않는 유일한 답은
    **말하지 않는 것**이다 — "명문제약(주) 지적사항".
    """
    src = (doc.get("source") or "").strip()
    if not src or src.upper() == (doc.get("agency") or "").strip().upper():
        return ""
    return src


def doc_heading_label(doc: dict[str, Any], tr: Translator = _KO) -> str:
    """문서 화면 제목·머리글의 문서종류. 식약처 문서는 `source` 가 기관 코드뿐이라 문서 id 접두로 가른 종류를 쓴다
    (업체 화면의 묶음 이름과 같은 말: 식약처 GMP 실사·식약처 행정처분). 종류를 모르면 빈 문자열."""
    if (doc.get("agency") or "").strip().upper() == "MFDS" and not doc_source_label(doc):
        if (doc.get("document_id") or "").startswith(("gmpinspect-", "admin-", "recall-")):
            return tr(dict(FIRM_DOC_KINDS)[firm_doc_kind(doc)])
    return doc_source_label(doc)


def serp_width(text: str) -> int:
    """검색 결과 표시폭 근사 — 한글·CJK 는 라틴의 약 두 배 자리를 차지한다.

    구글은 제목을 글자 수가 아니라 **픽셀 폭**으로 자른다. 글자 수로 재면 한글이 섞인
    제목이 실제보다 짧아 보여 잘림을 놓친다. 라틴 1·CJK 2 로 세고 데스크톱 절단선을
    라틴 60자 상당(= 60폭)으로 본다.
    """
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def title_firm_name(name: str) -> str:
    """`<title>` 에 쓰는 업체명 — 화면·본문의 업체명은 **무변형**이고 여기만 손본다.

    [B2 2026-08-27] 처음에는 폭 상한을 걸어 기계 절단하려 했는데 **실측이 그 가설을
    반증했다**: 업체명 폭은 중앙값 23 으로 애초에 병목이 아니었다. 이름을 뭉개면 사람이
    검색창에 치는 바로 그 말이 잘리므로 폭 절단은 **하지 않는다**.

    남기는 것은 의미가 보존되는 트림 하나 — `X dba Y`(상호 별칭·실측 227건) → 법인명만.
    규제 기록에 실리는 이름이 법인명이고, 덤으로 같은 법인의 표기 변종 26군이 한 이름으로
    모인다(예: `Right Value Drug Stores, LLC` 에 별칭 표기 3종이 붙어 있었다).
    `D/B/A`·`O/A` 는 같은 뜻의 다른 표기라 함께 본다(실측 8건).

    ★`A / B` 이중언어 병기(캐나다 문서)도 후보였는데 **뺐다**. 전수 9건 중 1건이
    `Brookfield Medical / Surgical Supply, Inc.` — 병기가 아니라 이름 자체에 사선이 든
    경우라, 앞쪽만 취하면 실재하지 않는 회사명이 된다. 쌍둥이 감소분은 4장뿐이라
    (340 → 336) 회사명을 틀릴 값이 없다.

    같은 이름은 언제나 같은 결과다(재실행 안정). 줄인 결과가 서로 겹치면 호출부의
    유일성 로직(분류 → 문서번호)이 그대로 받아 해소한다.
    """
    s = re.split(r"\s+(?:dba|d/b/a|o/a)\s+", name or "",
                 flags=re.IGNORECASE)[0].strip().rstrip(",")
    return s or (name or "")


# 제목 전용 문서종류 라벨. **화면(h1)은 원문 라벨 그대로**이고 여기만 짧게 쓴다.
# 근거는 실측이다 — 문서 제목의 82%가 SERP 폭을 넘었는데 그 원인이 업체명이 아니라
# `Health Canada Inspection`(24폭·문서의 40%)·`EU GMP NCR (EudraGMDP)`(22폭)이었다.
# ★새 어휘를 지어내지 않는다 — 사이트가 이미 쓰는 말로만 바꾼다(`trends.js` 순위 각주와
# `/findings/coverage/` 가 "캐나다 실사", `card_scaffold` 카드 라벨이 "EU GMP 비준수").
# ★FDA 계열은 **줄이지 않는다**: "483"·"Warning Letter" 는 사람들이 검색창에 그대로
# 치는 말이라, 짧게 만드는 이득보다 그 말이 사라지는 손해가 크다(실측 — 이 둘까지 줄여
# 뒤로 미는 배치는 쌍둥이를 336→197 로 더 줄이지만 "Warning Letter" 노출을 346→126장으로
# 잃었다. 쌍둥이 139장 값으로 220장의 검색어를 파는 거래라 기각).
#
# ★저장된 `source` 문자열은 여전히 불가침이다(`raw_signal_id`/`finding_id` 해시 입력).
# 여기서 바꾸는 건 표시용 사본뿐이고 `doc_source_label` 은 손대지 않는다.
TITLE_SOURCE_SHORT = {
    "Health Canada Inspection": N_("캐나다 실사"),
    "EU GMP NCR (EudraGMDP)": N_("EU GMP 비준수"),
}


def title_source_label(doc: dict[str, Any], tr: Translator = _KO) -> str:
    """`<title>` 에 쓰는 문서종류 — 표에 있으면 짧은 말로, 없으면 화면과 같은 값."""
    short = TITLE_SOURCE_SHORT.get(doc_source_label(doc))
    return tr(short) if short else doc_heading_label(doc, tr)


def build_doc_page_titles(documents: list[dict[str, Any]],
                          tr: Translator = _KO) -> dict[str, str]:
    """문서 페이지 `<title>` — 슬러그별로 **유일**하게 만든다.

    ★기본형 "{업체} {문서종류} 지적사항 ({발행일})" 은 문서를 유일하게 식별하지 못한다.
    같은 업체·같은 기관·같은 공개일로 나뉜 실사 보고서가 실재하기 때문이다(실측 362장이
    141개 군집으로 겹쳤고 최대 군집은 8장). 제목은 검색 결과의 1차 식별자라, 겹치면
    구글이 하나만 고르고 나머지를 중복으로 떨어뜨린다.

    그래서 겹칠 때만 단계적으로 넓힌다 — ①분류(사람이 읽어 뜻이 있는 구분) → ②문서번호
    (마지막 수단, 반드시 유일). 겹치지 않는 문서의 제목은 건드리지 않는다.

    ★★[B2 2026-08-27] **문자열이 유일한 것과 화면에서 구별되는 것은 다르다.** 위 확장은
    전체 문자열이 겹칠 때만 돌고, 넓히는 방식이 꼬리에 덧붙이기다. 그런데 구글이 보여주는
    건 앞 60폭뿐이라, 문자열은 유일해졌는데 **보이는 글자는 그대로 같았다** — 수리가 되레
    변별 요소를 절단선 밖으로 밀고 있었다. 실측(전수 3,301장): 절단선까지 보이는 제목이
    다른 URL 과 똑같은 문서가 **853장**이었고, 최대 군집은 `Air Liquide Canada Inc.` 30장이
    「… Health Canada Inspection 지적사항 (2」에서 잘려 **날짜가 통째로 안 보였다**.

    그래서 날짜와 "지적사항"의 자리를 맞바꾼다 — 변별 요소를 8폭 앞으로 당기는 최소 변경.
    문서종류는 자리를 지킨다(위 TITLE_SOURCE_SHORT 주석의 거래 참조).
    덤으로 한국어 어순이 오히려 자연스러워진다 — 수식어가 머리명사 앞에 오므로
    "(2021-01-13) 지적사항"이 "지적사항 (2021-01-13)"보다 제 자리다.
    전수 재측정: 쌍둥이 853 → 336 · 날짜가 온전히 보이는 문서 1,333 → 2,852 ·
    문서종류가 온전히 보이는 문서 2,938 → 3,168. 세 축 모두 개선이고 퇴행이 없다.

    잔여 336장은 제목으로는 더 못 가른다 — 업체명 자체가 60폭을 먹거나(`Isologic
    Innovative Radiopharmaceuticals of Ontario Limited` 59폭) 같은 업체·같은 날 문서가
    여럿인 경우다. 후자의 상당수는 FDA FOIA 일괄 공개분이라 날짜가 변별력을 못 낸다
    (문서 619장이 `2024-01-17` 하나를 공유 — 실사는 2015~2019년).
    """
    def base(d: dict[str, Any]) -> str:
        src = title_source_label(d, tr)
        firm = title_firm_name(d["firm_name"])
        head = f"{firm} {src}".strip() if src else firm
        return tr("{head} ({date}) 지적사항", head=head, date=doc_display_date(d))

    counts: dict[str, int] = {}
    for d in documents:
        counts[base(d)] = counts.get(base(d), 0) + 1

    out: dict[str, str] = {}
    second: dict[str, list[dict[str, Any]]] = {}
    for d in documents:
        key = base(d)
        if counts[key] == 1:
            out[d["slug"]] = key
            continue
        # [다국어 4단계] 제목을 넓히는 구분자도 화면 문구다 — 분류 라벨이 데이터에
        # 한국어로 실려 있으므로 그 언어의 번역기를 태운다(영어 제목에 한국어가 섞였다).
        cats = [tr(c) for c in (d.get("categories") or [])]
        widened = f"{key} · {cats[0]}" if cats else key
        second.setdefault(widened, []).append(d)

    for widened, group in second.items():
        if len(group) == 1:
            out[group[0]["slug"]] = widened
            continue
        for d in group:
            # 문서번호 = document_id 의 마지막 마디(hc-insp-82408 → 82408). id 자체가
            # 유일하므로 이 단계는 반드시 충돌을 해소한다.
            out[d["slug"]] = tr("{title} · 문서 {no}", title=widened,
                                no=d["document_id"].rsplit("-", 1)[-1])
    return out


# [이 실사 뒤 2026-12-25] 같은 업체의 다른 기록 — 문서 종류 표기(없으면 종전대로 기관명).
SAME_FIRM_KIND = {"FDA 483": N_("FDA 483"), "FDA Warning Letter": N_("FDA 경고서한")}


def doc_display_date(doc: dict[str, Any]) -> str:
    """제목·목록에 쓰는 날짜 — **문서가 다루는 날**을 우선한다.

    ★[실사일 2026-08-27] 여태 쓰던 `published_date` 는 우리가 그 문서를 확보한 날이지
    규제기관이 실사한 날이 아니다. 대개는 며칠 차이라 문제가 없는데 FDA 483 에서는
    무너진다 — FOIA 일괄 공개분 941건이 공개일 `2024-01-17` 하나를 공유하고 그 실사는
    **2015~2019년**이다(전수 평균 격차 1,524일 · 최대 6,143일). 2015년 지적이 2024년
    것으로 읽히는 건 실명 업체 페이지에서 사실 왜곡이다.

    그래서 실사일이 있으면 그걸 쓴다. 없으면(캐나다 실사·경고서한 등) 종전대로 공개일.
    ★어느 쪽인지는 **설명문이 밝힌다**(`doc_page_description`) — 제목에 "실사" 라벨을
    붙이는 안도 쟀는데 폭 5 를 먹어 제목 276장을 절단선 밖으로 밀었다. 검색 결과에서는
    제목과 설명이 함께 보이므로, 폭이 비싼 제목 대신 여유 있는 설명에서 밝히는 쪽이 낫다.
    """
    return (doc.get("inspection_date") or "").strip() or doc["published_date"]


# [기본 축 192 2026-12-16] 문서 유형 축. FDA 는 한 기관 안에 483 과 경고서한이 섞여 연도 목록만으로는
# "경고서한만" 볼 수 없다. 다른 기관은 기관 = 유형이라 유형 페이지를 따로 내면 같은 목록이 두 번 생긴다(내지 않는다).
# 유형 키는 grm_findings.DOCUMENT_TYPES 의 값이다. 문서 정본(findings_docs.json)은 원천 이름(source)을 들고 있다.
DOC_TYPE_BY_SOURCE = {"FDA 483": "483", "FDA Warning Letter": "warning-letter"}
DOC_TYPE_LABELS = {"483": N_("FDA 483"), "warning-letter": N_("FDA 경고서한")}


def doc_type_tree_paths(documents: "list[dict[str, Any]]") -> "set[str]":
    """유형 목록 경로(`findings/type/{유형}/` + 유형×연도). 렌더와 테스트가 같은 함수를 쓴다."""
    out: set[str] = set()
    for d in documents:
        t = DOC_TYPE_BY_SOURCE.get(d.get("source") or "")
        if t:
            out |= {f"findings/type/{t}/", f"findings/type/{t}/{d['published_date'][:4]}/"}
    return out


def date_axis_verb(documents: "list[dict[str, Any]]", tr: Translator = _KO) -> str:
    """연도별 목록의 축이 '공개'인가 '실사'인가 — **데이터에서 파생한다.**

    `/findings/docs/{기관}/{연도}/` 는 `published_date` 의 연도로 묶는다. 대개 그건
    우리가 문서를 확보한 날이라 "공개한"이 맞는데, **캐나다 실사는 아니다** — 수집기가
    `inspectionStartDate` 를 `published_date` 에 넣기 때문에 그 축은 실사 연도다.
    거기에 "공개한"이라고 적으면 1,330장이 거짓을 말한다.

    기관 이름으로 분기하지 않는다(손목록은 새 소스에서 조용히 낡는다). 그 묶음의 문서가
    **전부** 두 날짜가 같으면 축은 실사일이다 — 값으로만 판정하므로 원천이 바뀌면 문구도
    저절로 따라온다. 비어 있으면 종전 표현을 쓴다(없는 것을 단정하지 않는다).
    """
    if not documents:
        return tr("공개한")
    same = all((d.get("inspection_date") or "") == (d.get("published_date") or "")
               for d in documents)
    return tr("실사한") if same else tr("공개한")


def doc_page_description(doc: dict[str, Any], agency_labels: dict[str, str],
                         tr: Translator = _KO) -> str:
    """meta description — 누가·언제·몇 건·어떤 주제. 데이터 조립뿐(문구 생성 0).

    ★날짜를 반드시 넣는다. 검색 결과 스니펫에 연도가 없으면 몇 년 전 지적이 현재 상태로
    읽힌다 — 실명 업체 페이지에서 그건 사실 왜곡이다.

    ★그리고 **어느 날짜인지 밝힌다.** 실사일이 있으면 그걸 앞세우고(문서가 다루는 날)
    공개일은 괄호로 함께 적는다 — 제목이 맨몸 날짜를 쓰기 때문에, 그 날짜의 정체를
    말해 주는 자리가 여기다. 실측 비용: 이 한 줄 때문에 문서 148장이 "주요 분류" 시작을
    절단선 밖으로 밀지만, 1,524장이 평균 4.2년 어긋난 날짜를 그만 보여준다.
    """
    label = agency_labels.get(doc["agency"])
    agency = tr(label) if label else doc["agency"]
    cats = " · ".join(tr(c) for c in (doc.get("categories") or []))
    tail = " " + tr("주요 분류: {cats}.", cats=cats) if cats else ""
    src = doc_source_label(doc)
    subject = f"{doc['firm_name']} {src}".strip() if src else doc["firm_name"]
    inspected = (doc.get("inspection_date") or "").strip()
    n = len(doc["findings"])
    if doc.get("stated_label"):                  # 기관이 적은 개수를 화면과 같은 말로
        when = (tr("{agency} {date} 실사", agency=agency, date=inspected) if inspected
                else tr("{agency} {date} 공개", agency=agency, date=doc["published_date"]))
        return tr("{when} · {subject} 지적사항: {label}.", when=when, subject=subject, label=doc["stated_label"]["ko" if tr.lang == DEFAULT_LANG else "en"]) + tail
    if inspected and inspected != doc["published_date"]:
        return tr("{agency}가 {inspected} 실사에서 확인한 {subject} 지적사항 {n}건을 "
                  "우리말로 정리했습니다({published} 공개).",
                  agency=agency, inspected=inspected, subject=subject, n=n,
                  published=doc["published_date"]) + tail
    if inspected:
        # ★두 값이 같으면 **날짜가 하나뿐**이라는 뜻이다 — 캐나다 실사가 그렇다
        #   (수집기가 `inspectionStartDate` 를 published_date 에 넣는다). 한 날짜를
        #   두 번 적으면서 한쪽을 "공개"라고 부르면 그게 바로 고치려던 거짓말이다.
        #   소스 이름이 아니라 **값**으로 판정하므로 다른 소스에서 우연히 같아져도
        #   (실측 FDA 483 에 1건) 알아서 옳게 나온다.
        return tr("{agency}가 {inspected} 실사에서 확인한 {subject} 지적사항 {n}건을 "
                  "우리말로 정리했습니다.",
                  agency=agency, inspected=inspected, subject=subject, n=n) + tail
    return tr("{agency}가 {published}에 공개한 {subject} 지적사항 {n}건을 "
              "우리말로 정리했습니다.",
              agency=agency, published=doc["published_date"], subject=subject, n=n) + tail


_DOC_INSPECTOR_LIMIT = 3


def doc_inspector_line(doc: dict[str, Any], tr: Translator = _KO) -> str:
    """문서 상세 '실사관' 행 표시 문자열 — 최대 3명 평문 표기 + 초과분 "외 N명".

    [실사관 표기 · 정적 문서 페이지 2026-08-31] `_sanitize_inspector_names()` 로 먼저
    방어 정제한다(리스트가 아니면 무시·비문자열/공백 원소 제거·strip·6개 절단) —
    `findings_docs_refresh._collect_inspector_names()` 는 문서 단위로 순서보존 중복
    제거만 하고 값 자체는 정제하지 않으므로(그 함수 주석 참조), 정제는 표시 직전인
    여기 한 곳에서만 일어난다(FDA483 카드 경로 `_card_view()`와 동일 원칙 — 이중 정제
    금지). 6개 상한 안에서 다시 3개만 보이고 나머지는 "외 N명"으로 뭉친다 — 두 상한이
    겹치는 만큼 6명을 넘는 실사관은 정확한 초과 인원이 아니라 절삭된 하한값을 보일 수
    있으나, 그 상한은 이미 카드·검색 화면에서도 조용히 적용되는 기존 방어선이다.

    ★코호트(문서 5건 이상 서명한 실사관) 여부와 무관하게 **전원 평문**이다. 코호트는
    `findings_inspector_index` RPC 가 정하는 런타임 개념이라, 커밋된 JSON 만 보는 정적
    빌드가 이를 재현하면 코호트 정의가 RPC 판정과 정적 스냅샷 두 곳으로 갈라진다
    (드리프트) — 갈라진 채로 프로필 링크를 걸면 존재하지 않는 프로파일("없음" 페이지)로
    사용자를 보내는 경우가 생긴다. 그래서 정적 페이지는 **사실(누가 서명했다)만** 싣고,
    프로파일로 가는 링크는 코호트를 아는 동적 층(검색 카드 findings.js buildDocHead())이
    계속 담당한다 — 이 함수는 링크를 만들지 않는다.

    값이 없으면 빈 문자열 — 호출부(findings_doc.html)가 행 자체를 렌더하지 않는다
    (빈 라벨 금지).
    """
    names = _sanitize_inspector_names(doc.get("inspector_names"))
    if not names:
        return ""
    shown = names[:_DOC_INSPECTOR_LIMIT]
    extra = len(names) - len(shown)
    line = " · ".join(shown)
    if extra > 0:
        line = tr("{names} 외 {n}명", names=line, n=extra)
    return line


def doc_mfds_attendees(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """정적 층은 원문 사실인 이름·참관만 보존한다. 공개 코호트는 재계산하지 않는다."""
    if doc.get("agency") != "MFDS" or not isinstance(doc.get("mfds_attendees"), list):
        return []
    rows, seen = [], set()
    for row in doc["mfds_attendees"]:
        if not isinstance(row, dict):
            continue
        name, observer = row.get("name"), row.get("is_observer")
        if not isinstance(name, str) or not re.fullmatch(r"[가-힣]{2,5}", name) or type(observer) is not bool:
            continue
        pair = (name, observer)
        if pair not in seen:
            seen.add(pair)
            rows.append({"name": name, "is_observer": observer})
    return rows


def combo_description(combo: dict[str, Any], tr: Translator = _KO) -> str:
    """분류 × 기관 조합 페이지의 meta description — 데이터에서 조립(문구 생성 0).

    단일 축(facet_description)은 "어느 기관들이" 를 뒤에 붙이지만, 조합은 기관이 이미
    확정돼 제목에 있다. 대신 **업체 수**를 넣는다 — 검색 결과에서 이 페이지가 목록형
    이라는 신호가 되고, 같은 분류의 다른 기관 페이지와 문장이 겹치지 않는다.

    ★조사(가/이)를 기관명에 붙이지 않는다 — 한국어 조사는 앞말의 받침으로 갈리는데
    기관명에는 영문 약어(FDA·EMA·MHRA)가 섞여 있어 규칙이 성립하지 않는다.
    """
    firms = len(combo.get("top_firms") or [])
    tail = (" " + tr("지적이 많았던 업체 {n}곳도 함께 보실 수 있습니다.", n=firms)
            if firms else "")
    return tr("{agency} 공개 문서에서 {category} 지적사항 {n}건(문서 {d}건)을 "
              "우리말로 정리했습니다.",
              agency=tr(combo["agency_label_ko"]), category=tr(combo["category_label_ko"]),
              n=f"{combo['findings']:,}", d=f"{combo['documents']:,}") + tail


def facet_description(axis_key: str, item: dict[str, Any],
                      agency_labels: dict[str, str], tr: Translator = _KO) -> str:
    """meta description — 데이터에서 조립한다(문구 생성 0·now()/난수 0).

    "무엇이 몇 건, 어느 기관에서" 를 앞세운다. 검색 결과에 그대로 노출되는 문장이라
    수식어보다 숫자와 기관명이 클릭을 만든다.
    """
    # ★[다국어 2026-09-04] `agency_labels` 와 `item["label"]` 은 **이미 그 트리의 언어**로
    #   와 있다(호출부가 한 번 번역해 화면·설명이 같은 값을 쓰게 한다). 여기서 또 걸면
    #   이미 영어인 값을 사전에서 찾다가 멈춘다 — CI 가 `'US FDA'` 로 잡아냈다.
    #   fail-closed 라 유출 대신 빌드가 선 것이고, 고칠 곳은 **두 번 거는 쪽**이다.
    meta = facet_meta(axis_key, tr)
    names = [agency_labels.get(a["v"], a["v"]) for a in (item.get("by_agency") or [])[:3]]
    who = "·".join(n for n in names if n)
    tail = " " + tr("{who} 공개 문서 기준.", who=who) if who else ""
    return tr("{label} {suffix} {n}건(문서 {d}건)을 우리말로 정리했습니다.",
              label=item["label"], suffix=meta["headline_suffix"],
              n=f"{item['findings']:,}", d=f"{item['documents']:,}") + tail


# ── [주간 퀴즈] 문항 뱅크 로드·뷰모델(결정론 — 값 무변형, 파생은 근거 링크/라벨뿐) ────
# "이번 주" 문항 선택은 렌더러가 하지 않는다(now() 금지·결정론 불가침). 렌더러는 정본
# 뱅크 전 문항을 순서 그대로 페이지에 embed 하고, 클라이언트(assets/quiz.js)가 ISO 주차
# 키로 결정론 회전 선택한다(같은 주 = 전 직원 동일 세트). 사실/정답/해설은 무변형 통과.
_QUIZ_DIFFICULTY_LABEL = {"easy": N_("기본"), "normal": N_("심화")}
# source_type → 근거 진입 라벨(어디로 가는지). glossary=자체 딥링크, brief/finding=공개 URL.
_QUIZ_SOURCE_KIND = {"glossary": N_("용어사전"), "brief": N_("주간 브리프"),
                     "finding": N_("지적사항 검색")}
# 기본 노출 문항 수(운영설계 §2.3 — 주 4문항 기본, 운영자가 3~5 범위 조정). 이 상수만
# 바꾸면 클라이언트 회전 로직이 easy 과반·normal 1~2 구성을 자동으로 맞춘다(코드 수정 0).
WEEKLY_QUIZ_COUNT = 4


def load_quiz_bank(path: Path = QUIZ_FILE) -> list[dict[str, Any]] | None:
    """[주간 퀴즈] 정본 문항 뱅크 로드(파일 부재 시 None → 페이지 조용히 생략)."""
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


# [다국어 2026-09-05] 영문 문항의 세 필드 — **셋을 전부 채우거나 전부 비운다**(반쪽 영어
# 금지). 브리프의 `CARD_NARRATIVE_FIELDS`·`brief_has_english` 와 같은 규율이다.
QUIZ_EN_FIELDS: tuple[str, ...] = ("question_en", "choices_en", "explanation_en")


def quiz_has_english(q: dict[str, Any]) -> bool:
    """이 문항을 영어 퀴즈에 낼 수 있는가 — 셋이 전부 있고 선택지가 **같은 길이**인가.

    ★`choices_en` 은 `choices` 와 같은 길이·같은 순서여야 한다. `answer_index` 는 두
      언어가 **공유하는 하나의 값**이라, 순서를 바꾸거나 개수를 줄이면 영어판의 정답이
      다른 선택지를 가리킨다 — 화면에는 아무 이상이 없고 채점만 조용히 틀린다.
      그래서 길이를 여기서 막고, 순서는 병합 스크립트(`quiz_en_merge.py`)가 사람 손에서
      바뀌지 않게 지킨다(`WebQuizEnTest` 가 둘 다 고정).
    """
    if any(not q.get(f) for f in QUIZ_EN_FIELDS):
        return False
    choices, choices_en = q.get("choices") or [], q.get("choices_en") or []
    if len(choices_en) != len(choices):
        return False
    return all(isinstance(c, str) and c.strip() for c in choices_en)


def quiz_question_text(q: dict[str, Any], lang: str = DEFAULT_LANG) -> str:
    """문항 지문 — **뷰가 언어를 정한다**(README 불변식 #13). 템플릿은 `q.question` 만 본다."""
    return str((q.get("question_en") if lang != DEFAULT_LANG else q.get("question_ko")) or "")


def quiz_choices(q: dict[str, Any], lang: str = DEFAULT_LANG) -> list[str]:
    """선택지 — 언어를 정해 넘긴다. 순서는 두 언어가 같아야 한다(`answer_index` 공유)."""
    return list((q.get("choices_en") if lang != DEFAULT_LANG else q.get("choices")) or [])


def quiz_explanation(q: dict[str, Any], lang: str = DEFAULT_LANG) -> str:
    """해설 — 언어를 정해 넘긴다."""
    return str((q.get("explanation_en") if lang != DEFAULT_LANG
                else q.get("explanation_ko")) or "")


def _quiz_question_view(q: dict[str, Any], tr: Translator = _KO,
                        lang: str = DEFAULT_LANG,
                        glossary_link: bool = True) -> dict[str, Any]:
    """문항 1건 → 렌더 뷰모델. 값(질문/선택지/정답/해설)은 무변형, 파생은 난이도 라벨과
    근거 링크 구성뿐. glossary 는 자체 용어사전 딥링크 id(무변형 통과 — 템플릿이 rel_root
    로 조립), brief/finding 은 공개 URL(_safe_url 스킴 게이트만). 순수·결정론.

    ★본문 세 필드는 **여기서 언어가 확정된다**(`question`·`choices`·`explanation`) —
      템플릿이 `question_ko` 로 데이터에 직접 손을 뻗으면 영어 셸에 한국어 본문이 실린다
      (README 불변식 #13. 이 저장소가 세 번 밟은 자리다).
    ★`glossary_link=False` 는 **그 언어 트리에 용어사전 페이지가 없다**는 뜻이다. 없는
      페이지로 보내는 링크는 무링크보다 나쁘므로 근거 링크를 통째로 접는다(라벨은 남아
      출처가 용어사전이라는 사실은 그대로 보인다).
    """
    st = q.get("source_type", "")
    ref = str(q.get("source_ref") or "")
    is_glossary = st == "glossary"
    difficulty = q.get("difficulty", "")
    difficulty_label = _QUIZ_DIFFICULTY_LABEL.get(difficulty)
    source_kind = _QUIZ_SOURCE_KIND.get(st)
    return {
        "id": q.get("id", ""),
        "question": quiz_question_text(q, lang),
        "choices": quiz_choices(q, lang),
        "answer_index": q.get("answer_index"),
        "explanation": quiz_explanation(q, lang),
        "difficulty": difficulty,
        "difficulty_label": tr(difficulty_label) if difficulty_label else difficulty,
        "source_type": st,
        "source_kind": tr(source_kind) if source_kind else st,
        # glossary → 용어사전 앵커 id(템플릿이 rel_root+glossary/#id 로 조립), 그 외는 "".
        # 그 트리에 용어사전이 없으면 "" — 없는 페이지로 보내지 않는다(위 docstring).
        "source_glossary_id": ref if (is_glossary and glossary_link) else "",
        # brief/finding → 공개 절대 URL(스킴 화이트리스트 통과분만; 비허용은 ""→링크 생략).
        "source_url": (_safe_url(ref) if not is_glossary else ""),
        # [9차 G3] week(YYYYWW) — 월 13:00 자동 생성 파이프라인이 붙이는 선택 필드. 있으면
        # data-week 로 embed(문자열 정규화만 — 값 무변형), 없으면 "" → 템플릿이 조용히 생략
        # (현 데이터 경로 = 기존 회전 그대로). 선택 로직은 클라이언트 quiz.js 소관.
        "week": str(q.get("week") or ""),
    }


def build_quiz_view(bank: list[dict[str, Any]], tr: Translator = _KO,
                    lang: str = DEFAULT_LANG,
                    glossary_link: bool = True) -> dict[str, Any]:
    """문항 뱅크 → 렌더 뷰모델(무변형 — 값 재작성 0). 전 문항을 뱅크 순서 그대로 embed
    (클라이언트 결정론 회전용). 난이도 집계는 클라이언트 주차 회전이 easy 과반·normal 1~2
    구성을 맞추는 데 쓰는 파생 메타다.

    ★기본 언어가 아니면 **영문 세 필드가 다 있는 문항만** 남는다(`quiz_has_english`).
      반쪽 영어를 내느니 그 문항을 빼는 쪽이 맞다 — 브리프의 `brief_has_english` 와 같은
      규율이다. 남은 문항이 0이면 호출부가 페이지를 내지 않는다(빈 퀴즈 금지).
    """
    if lang != DEFAULT_LANG:
        bank = [q for q in bank if quiz_has_english(q)]
    questions = [_quiz_question_view(q, tr, lang, glossary_link) for q in bank]
    easy_total = sum(1 for q in questions if q["difficulty"] == "easy")
    return {
        "questions": questions,
        "total": len(questions),
        "weekly_count": WEEKLY_QUIZ_COUNT,
        "easy_total": easy_total,
        "normal_total": len(questions) - easy_total,
    }


def assign_issue_numbers(briefs: list[dict[str, Any]]) -> dict[str, int]:
    """publish_date 오름차순 순위로 issue 번호 부여(가장 오래된=1).

    계약 = "주차별 1파일"(고유 publish_date). 중복 publish_date 는 slug 충돌로 한 브리프가
    조용히 덮어써지므로(데이터 손실), 조용한 손실 대신 즉시 실패한다(verbatim 불변식 보호).
    """
    dates = [b["brief"].get("publish_date", "") for b in briefs]
    dups = sorted({d for d in dates if dates.count(d) > 1})
    if dups:
        raise SystemExit(f"중복 publish_date — 주차별 1파일 계약 위반(slug 충돌): {dups}")
    keyed = sorted(briefs, key=lambda b: b["brief"].get("publish_date", ""))
    return {b["brief"].get("publish_date", ""): i + 1 for i, b in enumerate(keyed)}


# ── 컨텍스트 빌더 ─────────────────────────────────────────────────────────────
def _brief_context(brief: dict[str, Any], issue_no: int,
                   tr: Translator = _KO, lang: str = DEFAULT_LANG) -> dict[str, Any]:
    bm = brief["brief"]
    # [업계 브리핑 노트 2026-07-13] resources 키 부재/빈값 → None(리스트 아님) — 템플릿의
    # `{% if brief.resources %}` 게이트가 그대로 False 라 partial 이 0바이트 렌더(하드 요구:
    # resources 없는 브리프는 바이트 불변). 값이 있을 때만 뷰모델 리스트로 변환.
    raw_resources = bm.get("resources")
    resources = ([_resource_view(r, lang) for r in raw_resources]
                 if raw_resources else None)
    return {
        "issue_no": issue_no,
        "run_date_kst": bm.get("run_date_kst", ""),
        "publish_date": bm.get("publish_date", ""),
        "window": bm.get("window", ""),
        "title_dateform": title_dateform(bm.get("publish_date", ""), tr),
        "coverage": _norm_coverage(bm.get("coverage") or {}),
        "tldr": _brief_tldr(bm, lang),
        "ai_disclosure": bool(bm.get("ai_disclosure")),
        "agencies": bm.get("agencies") or [],
        "resources": resources,
    }


def _issue_row(brief: dict[str, Any], issue_no: int, latest_slug: str,
               tr: Translator = _KO, lang: str = DEFAULT_LANG) -> dict[str, Any]:
    bm = brief["brief"]
    cov = _norm_coverage(bm.get("coverage") or {})
    pub = bm.get("publish_date", "")
    ev = cov["evidence"]
    agencies = list(bm.get("agencies") or [])
    return {
        "slug": pub,
        "issue_no": issue_no,
        "title": _brief_title(bm, tr, lang),
        "date": pub,
        "month": pub[:7],                          # YYYY-MM (publish_date 파생 — facet 기간)
        "agencies": agencies,                      # 칩(기관) per-tag 렌더(v2)
        "tags": " · ".join(agencies),              # (구) 조인 문자열 — 하위호환
        "count": cov["rendered"],
        "ev": f"A{ev['A']} · B{ev['B']}",
        "latest": pub == latest_slug,
    }


def _cover_context(brief: dict[str, Any], issue_no: int,
                   tr: Translator = _KO,
                   lang: str = DEFAULT_LANG) -> dict[str, Any]:
    """홈 히어로의 이슈카드 — 제목·요약이 **읽는 언어**를 따른다.

    ★[다국어 2026-09-05] 종전에는 영어 홈이 `landing_en.html` 이라는 **별도 템플릿**을
      썼다. 이유는 하나였다 — 그때는 영문 브리프가 0호라 히어로에 실을 표지가 없었다.
      이제 10호가 있으므로 그 전제가 사라졌고, 템플릿을 두 벌 두면 한쪽만 고쳐지는
      날이 반드시 온다(구현을 두 벌 두지 않는다 — 모음·조항에서 쓴 것과 같은 규율).
    """
    bm = brief["brief"]
    cov = _norm_coverage(bm.get("coverage") or {})
    pub = bm.get("publish_date", "")
    return {
        "issue_no": issue_no,
        "slug": pub,
        "publish_date": pub,
        "date_dotted": _date_dotted(pub),
        "rendered": cov["rendered"],
        "intake_total": cov["intake_total"],     # 다크밴드 바인딩(단일 파생 경로)
        "evidence": cov["evidence"],              # 다크밴드 Evidence A/B
        "title_dateform": title_dateform(pub, tr),  # 다크밴드 "{Y}년 {M}월 {N}주차"
        "window": bm.get("window", ""),
        "title": _brief_title(bm, tr, lang),
        "tldr": _brief_tldr(bm, lang),
        # [홈 2026-11-15] 핵심 줄마다 출처 표지(줄 머리의 기관 이름에서 읽는다).
        "tldr_items": [{"text": home_nobreak_middot(t), **home_source_tag(t)}
                       for t in _brief_tldr(bm, lang)],
    }


# ── [홈 출처 색 표지 2026-11-15] ───────────────────────────────────────────────
# 기관마다 색 하나(landing.html 의 .hs-*). 핵심 줄은 구조화된 기관 필드가 없어 **줄 머리의
# 기관 이름**으로 읽는다("FDA, …"·"식약처, …"). 표지 글자는 그 줄에 적힌 이름 그대로다
# (새 말을 만들지 않는다). 목록에 없는 기관(WHO·PIC/S·ECA 등)은 표지 없이 나간다.
HOME_SOURCE_CLASS = {"FDA": "fda", "MFDS": "mfds", "EMA": "eu", "MHRA": "uk", "HC": "hc"}
_HOME_TLDR_PREFIXES: tuple[tuple[str, str], ...] = (
    ("Health Canada", "hc"), ("캐나다 보건부", "hc"), ("캐나다", "hc"),
    ("미국 FDA", "fda"), ("US FDA", "fda"), ("U.S. FDA", "fda"), ("FDA", "fda"),
    ("식품의약품안전처", "mfds"), ("식약처", "mfds"), ("MFDS", "mfds"),
    ("영국 MHRA", "uk"), ("MHRA", "uk"),
    ("유럽 EMA", "eu"), ("EMA", "eu"), ("EU", "eu"),
)


_HOME_MIDDOT_TOKEN_RE = re.compile(r"\S+")


def _home_nobreak_token(m: "re.Match[str]") -> str:
    tok = m.group(0)
    return f'<span class="ht-nb">{tok}</span>' if re.search(r"\S·", tok) else tok


def home_nobreak_middot(line: str) -> Markup:
    """가운뎃점 앞에서 줄이 끊기지 않게 한다 — "위조·DEG" 가 "위조 / ·DEG" 로 갈라지면 다음
    줄이 점으로 시작한다(375px 실측). 글자는 그대로 두고 **띄어쓰기 단위 낱말 전체**를 묶는다.
    [2026-11-26] 예전에는 점 앞 한 글자만 묶어("충<span>전·</span>포") 낱말 한가운데에 태그
    경계가 생겼다 — 화면 읽기·텍스트 추출이 "충 전· 포 장·"·"충포출하한"으로 깨졌다. 태그 경계는
    늘 빈칸 자리에만 둔다(test_home_keypoints_have_no_tag_inside_a_word 가 지킨다)."""
    return Markup(_HOME_MIDDOT_TOKEN_RE.sub(_home_nobreak_token, str(_escape(line or ""))))


def home_source_tag(line: str) -> dict[str, str]:
    """핵심 한 줄 → {"src_cls", "src_label"}. 줄 머리가 아는 기관 이름이 아니면 둘 다 빈 값."""
    text = (line or "").lstrip()
    for prefix, cls in _HOME_TLDR_PREFIXES:
        if text.startswith(prefix) and not text[len(prefix):len(prefix) + 1].isalnum():
            return {"src_cls": cls, "src_label": prefix}
    return {"src_cls": "", "src_label": ""}


# ── [홈 4단 2026-11-12 · 내용 먼저 2026-11-14] '제공 정보' 세 칸 + 신규 공개 문서 ──
# 홈이 기능 설명 대신 **실제 내용**을 보여 준다(대표 확정안 0절 2번 + 11-14 시안 선택
# "A 바탕 + 지적 한 건 칸"). 첫 칸은 최근 공개된 지적 한 건과 거기서 이어지는 업체·실사관·
# 영역·용어·문서, 둘째 칸은 용어의 뜻, 셋째 칸은 기관의 지적 영역 막대다. 값은 전부 커밋
# 스냅샷(findings_docs·findings_facets·glossary·glossary_cases)에서 파생한다 — 손으로 적은
# 예시는 낡는다. 칸마다 데이터가 없으면 그 칸만 빠진다. 페이지는 원격 호출을 하지 않는다.
HOME_TERM_PREFERRED = ("cleanroom", "data-integrity", "audit-trail", "cleaning-validation")
HOME_AGENCY_BY_LANG = {DEFAULT_LANG: "MFDS", "en": "FDA"}
HOME_CATCHALL_KEY = "other_quality_system"
HOME_CATCHALL_LABEL = "기타 품질시스템"
HOME_NEW_DOCS = 5
HOME_AGENCY_TOP = 3
# 지적 한 건 — 최근 문서 몇 장 안에서만 찾는다('최근 공개'라는 말이 참이어야 한다). 길이
# 범위는 한 칸에서 한눈에 읽히는 문장만 고르려는 것이다(고르는 기준이지 자르는 게 아니다).
HOME_CASE_SCAN_DOCS = 30
HOME_CASE_LEN = {DEFAULT_LANG: (30, 150), "en": (50, 240)}
# 홈은 제약 GMP 독자의 얼굴이다 — 의료기기 실사 문서는 지적 한 건 후보에서 뺀다(문서에
# 제품군 필드가 없어 본문 낱말로 가린다. 문서 자체는 검색·목록에 그대로 있다).
HOME_CASE_SKIP_WORDS = ("의료기기", "device")
# 검색 예시의 조항 한 건 — 조항 번호는 낡지 않는다.
HOME_SEARCH_CLAUSE = "21 CFR 211.192"


def _home_case(docs: list[dict[str, Any]], facets: "dict[str, Any] | None",
               glossary_terms: "list[dict[str, Any]] | None",
               glossary_cases: "dict[str, dict[str, Any]] | None",
               tr: Translator, lang: str) -> "dict[str, Any] | None":
    """홈 첫 칸 '최근 공개된 지적 한 건'.

    최신 문서부터 훑어, **쓸 만한 지적이 있는 첫 문서**에서 한 건을 고른다.
    · 후보: 분류가 붙어 있고(캐치올 제외) 길이가 알맞은 지적. 한국어판은 원문이 영어인
      지적을 먼저 찾는다("원문과 함께"라는 소개가 이 칸에서 보여야 한다) — 창 안에 없으면
      그 조건만 푼다.
    · 그 문서 안에서는 **가장 드문 용어가 걸리는 지적**을 고른다(문서 화면 용어 링크의
      희소 우선과 같은 생각 — '생산'·'품질' 같은 흔한 말보다 '변경관리'가 이어 볼 값이 있다).
      드문 정도는 용어 사례 수로 잰다(사례 0건 용어는 사례 화면이 비어 있어 뺀다).
    · 용어가 걸리는 지적이 창 안에 없으면 용어 줄 없이 첫 후보를 쓴다.
    같은 입력이면 같은 결과다(문서 정렬·지적 순서·용어 색인이 모두 결정론).
    """
    lo, hi = HOME_CASE_LEN.get(lang, HOME_CASE_LEN["en"])
    index = build_doc_term_link_index(glossary_terms, lang) if glossary_terms else []
    by_id = {t["id"]: t for t in (glossary_terms or [])}

    def _rarest(body: str) -> "tuple[int, str] | None":
        hits: dict[str, int] = {}
        for surface, tid in index:
            if tid not in hits and _doc_term_find(body, surface, lang=lang) >= 0:
                # 사례 정본이 없으면(픽스처·부분 빌드) 걸린 순서(긴 표면형 먼저)를 그대로 쓴다.
                n = (_glossary_case_count(glossary_cases.get(tid)) if glossary_cases
                     else len(hits) + 1)
                if n:
                    hits[tid] = n
        return min(((n, tid) for tid, n in hits.items()), default=None)

    def _scan(need_english_orig: bool):
        fallback = None
        for d in docs[:HOME_CASE_SCAN_DOCS]:
            blob = " ".join(f"{f.get('text_ko') or ''} {f.get('text_orig') or ''}"
                            for f in d.get("findings") or []).lower()
            if any(w in blob for w in HOME_CASE_SKIP_WORDS):
                continue
            best = None
            for f in d.get("findings") or []:
                label = f.get("category_label_ko") or ""
                body = finding_body(f, lang)
                orig = (f.get("text_orig") or "").strip()
                if not label or label == HOME_CATCHALL_LABEL or not lo <= len(body) <= hi:
                    continue
                if need_english_orig and (not orig or _HANGUL_RE.search(orig)):
                    continue
                rare = _rarest(body)
                if rare and (best is None or rare[0] < best[0]):
                    best = (rare[0], d, f, body, label, rare[1])
                fallback = fallback or (d, f, body, label, None)
            if best:
                return best[1:]
        return fallback

    picked = (_scan(True) if lang == DEFAULT_LANG else None) or _scan(False)
    if not picked:
        return None
    d, f, body, label, tid = picked
    orig = hide_reply_address((f.get("text_orig") or "").strip())
    cat_slug = ""
    for axis in (facets or {}).get("axes") or []:
        if axis.get("axis") == "category":
            cat_slug = next((it.get("slug") or "" for it in axis.get("items") or []
                             if it.get("label_ko") == label), "")
    term = None
    if tid:
        t = by_id[tid]
        term = {"id": tid,
                "name": (t.get("term_ko") if lang == DEFAULT_LANG else t.get("term_en"))
                        or t.get("term_en") or tid}
    published = d.get("published_date") or ""
    inspected = (d.get("inspection_date") or "").strip()
    return {
        "body": body,
        # 한국어판만, 원문이 영어일 때만 함께 싣는다(영어판은 본문이 곧 원문이고, 식약처
        # 원문은 같은 한국어라 두 번 적는 셈이 된다).
        "orig": (orig if lang == DEFAULT_LANG and orig and orig != body
                 and not _HANGUL_RE.search(orig) else ""),
        "source": doc_source_label(d) or tr((facets or {}).get("agency_labels", {})
                                            .get(d.get("agency") or "", "")
                                            or d.get("agency") or ""),
        "published": published,
        "inspected": inspected if inspected != published else "",
        "slug": d["slug"],
        "firm": d.get("firm_name") or "",
        "firm_key": d.get("firm_key") or "",
        "inspector": doc_inspector_line(d, tr),
        "category": tr(label),
        "category_slug": cat_slug,
        "term": term,
    }


def build_home_showcase(docs_data: "dict[str, Any] | None",
                        facets: "dict[str, Any] | None",
                        glossary_terms: "list[dict[str, Any]] | None",
                        glossary_cases: "dict[str, dict[str, Any]] | None",
                        tr: Translator = _KO,
                        lang: str = DEFAULT_LANG) -> dict[str, Any]:
    """홈의 지적 한 건·용어·기관 칸과 신규 공개 문서 목록, 검색 예시.

    · 지적 한 건: `_home_case` — 최근 공개 문서의 지적 하나와 이어지는 다섯 갈래.
    · 용어: 선호 목록에서 사례가 있는 첫 용어, 없으면 사례가 가장 많은 용어. 뜻을 함께 싣는다.
    · 기관: 그 언어 독자에게 가까운 기관 하나의 분류 상위 셋(캐치올 분류는 순위 밖).
    · 신규 문서: 공개일 최신순 다섯 건. 영어 트리는 원문이 영어인 문서만.
    · 검색 예시: 위 칸들에 실린 업체명·용어와 조항 한 건.
    """
    out: dict[str, Any] = {"case": None, "term": None, "agency": None, "new_docs": [],
                           "examples": []}
    docs = list((docs_data or {}).get("documents") or [])
    if lang != DEFAULT_LANG:
        docs = [d for d in docs if doc_is_english(d)]
    docs.sort(key=lambda d: (d.get("published_date") or "", d.get("slug") or ""),
              reverse=True)

    def _cats(d: dict[str, Any]) -> list[str]:
        # 캐치올 분류는 아무것도 말하지 않는다 — 줄에 싣지 않는다(1단 미분류 규칙과 같다).
        return [tr(c) for c in (d.get("categories") or [])
                if c != HOME_CATCHALL_LABEL][:2]

    for d in docs[:HOME_NEW_DOCS]:
        out["new_docs"].append({
            "slug": d["slug"],
            "date": (d.get("published_date") or "")[5:].replace("-", "."),
            "source": doc_source_label(d) or tr((facets or {}).get("agency_labels", {})
                                                .get(d.get("agency") or "", "")
                                                or d.get("agency") or ""),
            "firm": d.get("firm_name") or "",
            "cats": " · ".join(_cats(d)),
            "src_cls": HOME_SOURCE_CLASS.get(d.get("agency") or "", ""),
        })

    out["case"] = _home_case(docs, facets, glossary_terms, glossary_cases, tr, lang)

    if glossary_terms and glossary_cases:
        by_id = {t["id"]: t for t in glossary_terms}
        pick = next((i for i in HOME_TERM_PREFERRED
                     if i in by_id and _glossary_case_count(glossary_cases.get(i))), None)
        if pick is None:
            ranked = sorted((i for i in by_id if _glossary_case_count(glossary_cases.get(i))),
                            key=lambda i: (-_glossary_case_count(glossary_cases.get(i)), i))
            pick = ranked[0] if ranked else None
        if pick:
            t = by_id[pick]
            ko = lang == DEFAULT_LANG
            out["term"] = {
                "id": pick,
                "name": (t.get("term_ko") if ko else t.get("term_en"))
                        or t.get("term_en") or pick,
                # 한국어판은 영문 표제어를 곁에 적는다(현장에서 두 말을 함께 쓴다).
                "alt": (t.get("term_en") or "") if ko else "",
                "definition": ((t.get("easy_ko") if ko else t.get("easy_en")) or "").strip(),
                "ref": next((r for r in (t.get("reg_refs") or []) if r), ""),
                "findings": f"{_glossary_case_count(glossary_cases.get(pick)):,}",
            }

    agency = HOME_AGENCY_BY_LANG.get(lang, "FDA")
    if facets:
        rows = []
        for axis in facets.get("axes") or []:
            if axis.get("axis") != "category":
                continue
            for it in axis.get("items") or []:
                if it.get("key") == HOME_CATCHALL_KEY:
                    continue
                c = next((b["c"] for b in it.get("by_agency") or [] if b.get("v") == agency), 0)
                if c:
                    rows.append((c, it.get("label_ko") or ""))
        rows.sort(key=lambda r: (-r[0], r[1]))
        if len(rows) >= 2:
            top = rows[:HOME_AGENCY_TOP]
            out["agency"] = {
                "code": agency,
                "label": tr((facets.get("agency_labels") or {}).get(agency) or agency),
                # pct = 막대 길이(첫 줄이 100). 값이 작아도 막대가 보이게 바닥을 둔다.
                "top": [{"label": tr(lbl), "n": f"{n:,}",
                         "pct": max(4, round(n * 100 / top[0][0]))} for n, lbl in top],
                "as_of": facets.get("measured_on", ""),
            }

    seen: set[str] = set()
    for ex in ((out["case"] or {}).get("firm"), HOME_SEARCH_CLAUSE,
               (out["term"] or {}).get("name"),
               ((out["case"] or {}).get("term") or {}).get("name")):
        if ex and ex not in seen:
            seen.add(ex)
            out["examples"].append(ex)
    return out


# ── 페이지 주소(단일 원천) ────────────────────────────────────────────────────
# [다국어 1단계 2026-09-03] 페이지 하나의 주소는 **사이트 루트 기준 상대 디렉터리 경로
# 하나**(`"findings/docs/"`)에서 전부 파생한다 — 출력 파일·템플릿의 rel_root·canonical·
# sitemap 경로·빵부스러기 절대 URL. 종전에는 이 넷을 렌더 호출마다 손으로 따로 적었다
# (rel_root 27곳 + 출력 경로 15곳 = 42곳). 깊이를 세는 규칙이 한 곳에 있어야 `/en/` 처럼
# 트리를 하나 더 얹을 때 42곳을 다시 세지 않는다
# (설계: docs/specs/GRM_다국어_영문판_설계_2026-09-03.md §3·§7).
#
# 언어 트리: 기본(한국어)은 접두 없음, 영어는 `en/` 접두. 같은 path 라도 lang 이 다르면
#   · site_path(출력 파일·canonical·sitemap)에는 접두가 붙고,
#   · rel_root(템플릿 내부 링크 `{{ rel_root }}findings/`)는 **그 언어 트리의 루트**를,
#   · asset_root(`assets/`·favicon 등 언어 무관 공유 자원)는 **사이트 루트**를 가리킨다.
# 한국어 트리에서는 셋이 같은 값이라 기존 산출물이 바이트 단위로 불변이다(리팩터 증명 =
# 전 파일 md5 동일). ★영어 트리를 실제로 렌더하는 것은 3단계 — 여기서는 규칙만 정한다.
# ── [다국어 3단계 2026-09-04] 영어 트리에 **실제로 내는** 페이지 ────────────────
# ★껍데기만 영어인 페이지는 만들지 않는다. 기준은 하나 — **그 페이지의 본문이 영어로
#   성립하는가**. 판정은 데이터 실측이다:
#     · `/findings/` 계열 조회 화면 = `findings_search` RPC 가 `finding_text`(원문)를
#       이미 돌려준다. 공개 지적 25,079건 중 22,974건(91.6%)이 원문 영어라, 표시 선호만
#       뒤집으면 진짜 영어 본문이 나온다(덧씌운 한국어를 걷어내는 일).
#     · 자료실 = 항목마다 `title_en` 을 갖고 있다.
#   반대로 **빼는 것**과 그 이유(수리 순서가 곧 설계 문서 §7 의 4·5단계다):
#     · 문서·모음·조항·업체 정적 페이지 = 본문이 `text_ko` 뿐이다(`findings_docs.json`·
#       `findings_facets.json` 에 영문 원문이 없다) → 4단계에서 데이터를 넣은 뒤.
#     · 용어사전 = 영문 풀이·영문 사례 정본이 갖춰진 뒤 영어 트리에 편입했다.
#     · 이용안내·주간 퀴즈·주간 브리프/아카이브 = 한국어 산문 그 자체 → 5단계.
#     · 마이페이지·Admin = 개인화·운영자 화면(언어 트리와 무관).
# 없는 페이지로 보내는 링크는 무링크보다 나쁘다는 저장소 규율 그대로, nav·푸터·언어
# 전환·hreflang·sitemap 이 **전부 이 집합 하나**를 본다(사본 0).
EN_TREE_STATIC: tuple[str, ...] = (
    "",                        # 영어 홈(landing_en.html — 주간 브리프 히어로가 없는 별도 면)
    "findings/",               # 지적사항 검색(원문 우선) — 영어판의 본체
    "findings/trends/",
    "findings/inspections/",
    "findings/coverage/",
    "findings/reply/",
    "findings/firm/",
    "findings/inspector/",
    "library/",
    "glossary/",
    # [다국어 2026-09-05] 이용안내·주간 퀴즈 — 정본이 영어로 **따로 있는** 면이다.
    # 아래 EN_TREE_DATA_GATED 참조: 정본이 없으면 이 두 줄은 집합에서 빠진다.
    "guide/",
    "quiz/",
    # ★[2026-09-06] 마이페이지 — 반응 계층(env)이 켜져야 서는 면이라 아래
    #   EN_TREE_DATA_GATED 에 함께 올린다. 종전에는 이 줄이 없는데 base.html 푸터가
    #   `reactions_enabled` 만 보고 영어 트리에도 링크를 찍어, 켠 빌드의 /en/ 푸터가
    #   존재하지 않는 /en/me/ 를 가리켰다(전면 점검이 잡은 404). 링크를 지우는 대신
    #   면을 낸다 — 셸(me.html)은 이미 _() 전량 포장이고 런타임 두 층(reactions.js
    #   150개 _t()·growth.js)도 완역이라, 빠진 것은 라우트 하나뿐이었다.
    "me/",
    # [소개 2026-09-06] 소개 페이지 — 영문 정본(about_content_en.md)이 있을 때만.
    "about/",
    # [법무 2026-11-03] 개인정보처리방침·이용약관 — 영문 번역본(web/data/legal/*_en.md)이 커밋돼 있다.
    "privacy/",
    "terms/",
    # [전역 검색 2026-11-12] 검색 결과 화면 — 셸 + 런타임(search.js). sitemap 제외.
    "search/",
    # [찾아보기 2026-11-12] 사이트 색인 — 메뉴 셋 중 하나.
    "browse/",
)


# ★위 목록 중 **데이터가 있어야 서는** 경로. 자료실 카탈로그가 그렇듯, 낼 수 있는지는
#   선언이 아니라 데이터가 정한다 — 정본 파일이 없는데 선언만 남으면 nav·푸터·sitemap 이
#   404 를 광고한다(이 저장소가 "손목록 금지"로 굳힌 자리). 선언은 위 한 곳에 두되
#   `en_tree_paths()` 가 실제 가용성으로 걸러 내보낸다.
EN_TREE_DATA_GATED: frozenset[str] = frozenset(
    {"guide/", "quiz/", "about/", "me/"})


# ★sitemap 에서 빼는 경로 — 한국어 트리와 **같은 정책**이어야 한다. 실사관 프로파일은
#   실명이 적시된 개인 집계라 베이스 경로조차 등록하지 않는다(noindex 는 템플릿이 건다).
#   언어판이라고 정책이 느슨해지면 안 된다(영어판에서 색인되면 정책 우회가 된다).
#   마이페이지도 같다 — 개인화 면이라 한국어 트리에서도 sitemap·canonical 에 넣지
#   않는다. 언어판이라고 정책이 달라지면 안 된다.
EN_SITEMAP_EXCLUDED: frozenset[str] = frozenset({"findings/inspector/", "me/", "search/"})


def glossary_tree_paths(terms: "list[dict[str, Any]] | None") -> "set[str]":
    """영어 용어사전 면 집합 — 정본에서 파생한다(색인 1 + 낱말 N).

    렌더와 테스트가 **같은 함수**를 부른다. 각자 세면 두 목록이 갈라지고, 갈라지면
    nav·hreflang·sitemap 이 없는 페이지를 가리킨다(`facet_tree_paths` 와 같은 계약).
    """
    if not terms:
        return set()
    return {"glossary/"} | {f"glossary/{t['id']}/" for t in terms}


def clause_tree_paths(views: "list[dict[str, Any]] | None") -> "set[str]":
    """영어 조항 면 집합 — **영어 모집단으로 다시 센 뷰**에서 파생한다.

    한국어 뷰에서 파생하면 임계 미달로 안 만든 조항까지 선언에 들어간다(없는 페이지를
    광고하는 것). 뷰가 곧 만들어질 페이지라, 뷰에서 파생하는 것이 유일하게 옳다.
    """
    if not views:
        return set()
    return {"findings/clause/"} | {f"findings/clause/{c['slug']}/" for c in views}


# [212] 사이트 안 검색어 모으기. 처리방침(web/data/legal/privacy_*.md)에 '검색어' 항목이 실리고 그 시행일이
# 지난 뒤에만 True 로 바꾼다 — 먼저 켜면 tests/test_search_term_log_212.py 가 막는다.
SEARCH_LOG_ENABLED = False


def reactions_enabled() -> bool:
    """반응 계층(스크랩·관심·구름이)이 서는가 — env 하나만 보는 **단일 판정**.

    ★[2026-09-06] 종전엔 이 판정이 `build_site` 안의 지역식이었고, 영어 트리 선언
      (`en_tree_paths`)과 테스트는 그 값을 볼 길이 없었다. 같은 질문에 답이 세 군데면
      언젠가 갈라진다 — 실제로 푸터가 켠 빌드에서 /en/me/ 404 를 광고했다.
      한 곳에서 답하고 셋이 그 답을 읽는다.
    """
    return bool(_safe_url(SUPABASE_URL) and SUPABASE_ANON_KEY)


def en_tree_paths(catalogs: "list[dict[str, Any]] | None" = None, *,
                  guide_en: "str | None" = None,
                  quiz_en: "list[dict[str, Any]] | None" = None,
                  about_en: "str | None" = None,
                  reactions_enabled: bool = False) -> set[str]:
    """영어 트리 경로 집합 — 정적 목록 + 실제로 로드된 자료실 카탈로그.

    카탈로그는 데이터 파일이 있는 것만 렌더되므로(`load_library`), 그 결과에서 파생해야
    "sitemap 에는 있는데 파일이 없다"가 생기지 않는다(손목록 금지 규율).

    ★`guide_en`·`quiz_en`·`about_en` 은 **렌더가 실제로 쓸 값 그대로** 받는다(본문 md·
      문항 뱅크). "있다/없다"를 호출부가 따로 판단해 boolean 으로 넘기면 그 판단이 렌더의
      판단과 갈라질 수 있다 — 같은 값을 보게 해서 갈라질 자리를 없앤다. 기본값(None)은
      정본 부재와 같으므로, 이 인자를 모르는 호출부는 그 면을 선언하지 않는다.
    """
    available = {
        "guide/": bool(guide_en),
        "quiz/": any(quiz_has_english(q) for q in (quiz_en or [])),
        "about/": bool(about_en),
        "me/": bool(reactions_enabled),
    }
    # 선언(EN_TREE_DATA_GATED)과 판정(available)이 갈라지면 즉시 실패한다 — 게이트 목록에
    # 경로만 늘리고 판정을 안 붙이면 그 면은 **정본 없이도 광고된다**(조용한 404). 반대로
    # 판정만 남기고 목록에서 빼면 영영 안 걸린다. 둘을 여기서 맞물려 둔다.
    if set(available) != EN_TREE_DATA_GATED:
        raise ValueError(
            f"게이트 선언과 판정이 갈라졌다: {sorted(EN_TREE_DATA_GATED)} vs {sorted(available)}")
    return {p for p in EN_TREE_STATIC if available.get(p, True)} | {
        f"library/{v['slug']}/" for v in (catalogs or [])}


class PagePath:
    """사이트 루트 기준 디렉터리 경로 1개(`""` = 홈, 그 외 `a/b/` 꼴) + 언어 → 모든 주소.

    값 객체(불변). 경로는 렌더가 실제로 쓰는 문자열 그대로 받으며, 디렉터리 페이지는
    `index.html` 로 끝나는 파일 하나를 낸다. 파일 이름이 다른 부속 산출물(`share.txt`·
    `404.html`)은 `file()` 로 같은 디렉터리 안의 이름을 만든다.

    ★빈 세그먼트를 거부한다 — 종전 `out_dir / "findings" / "doc" / slug / "index.html"` 은
      slug 가 "" 이면 Path 가 조용히 접어 **부모 색인을 덮어썼다**. 주소는 조용히 접히면 안 된다.
    """

    __slots__ = ("path", "lang")

    def __init__(self, path: str, lang: str = DEFAULT_LANG) -> None:
        if lang not in LANG_PREFIXES:
            raise ValueError(f"모르는 언어 코드: {lang!r} (허용: {sorted(LANG_PREFIXES)})")
        if path.startswith("/") or "\\" in path:
            raise ValueError(f"사이트 루트 기준 상대 경로여야 한다: {path!r}")
        if path and not path.endswith("/"):
            raise ValueError(f"디렉터리 경로는 '/' 로 끝나야 한다(부속 파일은 .file()): {path!r}")
        segments = path[:-1].split("/") if path else []
        if any(seg in ("", ".", "..") for seg in segments):
            raise ValueError(f"빈 세그먼트·상대 참조가 든 경로: {path!r}")
        self.path = path
        self.lang = lang

    # ── 파생값 ──
    @property
    def prefix(self) -> str:
        """언어 접두(`""` 또는 `"en/"`)."""
        return LANG_PREFIXES[self.lang]

    @property
    def site_path(self) -> str:
        """사이트 루트 기준 경로(접두 포함) — 출력·canonical·sitemap 이 쓰는 값."""
        return self.prefix + self.path

    @property
    def depth(self) -> int:
        """사이트 루트로부터의 디렉터리 깊이(홈 = 0)."""
        return self.site_path.count("/")

    @property
    def rel_root(self) -> str:
        """이 페이지에서 **언어 트리 루트**로 가는 상대 접두(`../` × 깊이). 템플릿 내부
        링크(`{{ rel_root }}findings/`)가 같은 언어 트리 안에 머물게 하는 값이다."""
        return "../" * self.path.count("/")

    @property
    def asset_root(self) -> str:
        """이 페이지에서 **사이트 루트**로 가는 상대 접두 — 언어 무관 공유 자원용."""
        return "../" * self.depth

    @property
    def out_file(self) -> str:
        """out_dir 기준 출력 파일(항상 `.../index.html`) — `written` 목록에 남는 문자열."""
        return self.site_path + "index.html"

    def file(self, name: str) -> str:
        """같은 디렉터리 안의 부속 파일 경로(`briefs/{pub}/share.txt`·`404.html`)."""
        if not name or "/" in name or name in (".", ".."):
            raise ValueError(f"파일 이름 하나여야 한다: {name!r}")
        return self.site_path + name

    @property
    def canonical(self) -> str:
        """절대 canonical URL(트레일링 슬래시 디렉터리형)."""
        return _abs_url(self.site_path)

    def alternate(self, lang: str) -> "PagePath":
        """같은 페이지의 다른 언어판(hreflang 상대) — path 는 그대로, 접두만 바뀐다."""
        return PagePath(self.path, lang)

    def breadcrumb_json_ld(self, trail: "list[tuple[str, str]]") -> str:
        """빵부스러기 JSON-LD — 절대 URL 이 이 페이지의 언어 트리 안에서 만들어진다."""
        return build_breadcrumb_json_ld(trail, lang=self.lang)

    # ── 값 객체 ──
    def __eq__(self, other: object) -> bool:
        return (isinstance(other, PagePath)
                and (self.path, self.lang) == (other.path, other.lang))

    def __hash__(self) -> int:
        return hash((self.path, self.lang))

    def __repr__(self) -> str:
        return f"PagePath({self.path!r}, lang={self.lang!r})"


# ── 검색 인덱스(P4 — 정적·결정론·무변형) ──────────────────────────────────────
# 인덱스는 **아카이브 페이지(`archive/index.html`, 깊이 1)** 전용 → href 는 그 페이지
# 기준 상대경로(`../`). render.py 가 페이지마다 새로 만들지 않는 단일 산출물이라 접두를
# 여기 고정한다(검색은 spec 상 아카이브에만 얹는다 — P4 §2.3). 값은 손으로 적지 않고
# 아카이브 페이지의 주소에서 파생한다(깊이 규칙의 단일 원천 = PagePath).
_ARCHIVE_REL = PagePath("archive/").rel_root


def _card_search_text(card: dict[str, Any]) -> str:
    """클라이언트 검색 대상 결합 문자열(소문자화는 클라이언트에서).

    카드 **기존 값 verbatim 결합만** — 새 텍스트 생성 0(무변형). 순서·구성은 P4 §2.1:
    target + issue + card_type + agency + facts[].value (+ summary·key_facts 있으면).
    빈 조각은 건너뛴다(공백 중복 방지 — 각 조각은 카드값의 verbatim 부분문자열로 유지).
    """
    parts: list[str] = [
        card.get("headline_target", ""),
        card.get("title_issue", ""),
        card.get("card_type", ""),
        card.get("agency", ""),
    ]
    parts += [f.get("value", "") for f in (card.get("facts") or [])]
    if card.get("summary"):
        parts.append(card["summary"])
    parts += [k for k in (card.get("key_facts") or []) if k]
    return " ".join(p for p in parts if p)


def _card_index_entry(card: dict[str, Any], *, issue_no: int, date: str,
                      month: str, vol_title: str,
                      tr: Translator = _KO,
                      lang: str = DEFAULT_LANG) -> dict[str, Any]:
    """카드 1개 → 검색 인덱스 엔트리. 전 필드 카드 기존 값 파생(무변형).

    ★[다국어 2026-09-05] 언어를 탄다. 종전에는 한국어 인덱스 하나뿐이었고, `archive.js`
      가 **자기 스크립트 경로**에서 인덱스 URL 을 만들기 때문에(`new URL("search-index.json",
      scriptEl.src)`) 영문 아카이브도 그 한국어 인덱스를 검색했다 — 화면은 영어인데
      검색 결과와 필터 라벨이 한국어로 뜨는 상태였다. 정적 테스트는 이걸 볼 수 없다
      (런타임에 주입되는 내용이라 HTML 에는 없다).
      서사 다섯은 `_card_view` 와 **같은 방식**으로 영어 슬롯을 덮어쓴다(구현을 두 벌
      두지 않는다). 제형 라벨은 한국어 값이 곧 사전 키라 `tr()` 을 태우고, 기관·분류는
      데이터가 이미 영문 고정값이라 그대로 둔다(다시 번역하면 사전에 없는 키가 된다).
    """
    card = _card_with_english_narrative(card, lang)
    # 카드 종류 라벨은 **지역 사본에** 번역해 둔다 — 그래야 아래 엔트리 필드와
    # `_card_search_text(card)` 가 같은 값을 본다(두 곳에서 따로 번역하면 검색어와
    # 화면 라벨이 갈라진다). 한국어는 항등이라 골든 바이트가 흔들리지 않는다.
    if card.get("card_type"):
        card = {**card, "card_type": tr(card["card_type"])}
    return {
        "issue_no": issue_no,
        "date": date,
        "month": month,
        "vol_title": vol_title,
        "agency": card.get("agency", ""),
        "category": card.get("category", ""),
        "modality": (tr(card["modality"]) if card.get("modality")
                     else card.get("modality")),        # null 가능(필터 미해당)
        "card_type": card.get("card_type", ""),
        "evidence_level": card.get("evidence_level", ""),
        "signal_tier": card.get("signal_tier", ""),
        "target": card.get("headline_target", ""),
        "issue": card.get("title_issue", ""),           # 빈값이면 "" (JS 가 처리)
        "summary": card.get("summary", ""),
        # 상세 카드 앵커 — 상세 article id 와 동일 함수 파생(항상 점프 일치).
        "href": f"{_ARCHIVE_REL}briefs/{date}/index.html#{_card_anchor(card)}",
        "text": _card_search_text(card),
    }


def build_search_index(briefs: list[dict[str, Any]], issue_no_by_date: dict[str, int],
                       latest_slug: str, tr: Translator = _KO,
                       lang: str = DEFAULT_LANG) -> "dict[str, Any] | None":
    """전 브리프 카드 → 검색 인덱스(facet 메타 + 호 메타 + 카드 엔트리).

    ★[다국어 2026-09-05] 언어판마다 자기 인덱스를 낸다. 영어판은 `brief_has_english` 인
      호만 싣는다 — 한 호라도 섞으면 영어 화면의 검색 결과에 한국어 카드가 뜬다.
      **호 번호는 다시 매기지 않는다**(피드와 같은 규율: 같은 브리프가 두 언어에서 다른
      Vol. 을 가지면 사람이 서로를 못 찾는다). 카드 href 는 `../briefs/…` 상대경로 그대로라
      언어와 무관하다 — `/en/archive/` 에서도 `/en/` 에서도 같은 트리 안에 떨어진다
      (popular.js 가 선행 `../` 를 벗겨 랜딩에서도 성립하는 기존 관례).
      영어로 낼 호가 없으면 `None` 을 돌려주고 호출부가 파일을 만들지 않는다.

    정렬(결정론): 카드 = date desc, 동일 호 내 render_order asc. facet 후보는 **실제
    존재값만** 노출(데이터 파생) — agency/category/modality 알파벳, months 최신순.
    호 메타(issues)는 baseline 서버목록과 JS 검색뷰가 동일하게 쓰는 단일 파생원
    (`_issue_row`)에서 만들어 두 경로 일관성 보장.
    """
    if lang != DEFAULT_LANG:
        briefs = [b for b in briefs if brief_has_english(b)]
        if not briefs:
            return None
    cards_idx: list[dict[str, Any]] = []
    issues_idx: list[dict[str, Any]] = []
    agencies: set[str] = set()
    categories: set[str] = set()
    modalities: set[str] = set()
    months: set[str] = set()

    # date desc 순 브리프 순회 → 각 호 내부는 render_order asc → 결합이 곧 최종 정렬.
    for b in sorted(briefs, key=lambda b: b["brief"].get("publish_date", ""), reverse=True):
        bm = b["brief"]
        date = bm.get("publish_date", "")
        month = date[:7]
        issue_no = issue_no_by_date[date]
        vol_title = _brief_title(bm, tr, lang)
        renderable = [c for c in (b.get("cards") or []) if _is_renderable(c)]
        cards_sorted = sorted(renderable,
                              key=lambda c: (c.get("render_order") is None,
                                             c.get("render_order")))
        for c in cards_sorted:
            entry = _card_index_entry(c, issue_no=issue_no, date=date,
                                      month=month, vol_title=vol_title,
                                      tr=tr, lang=lang)
            cards_idx.append(entry)
            if entry["agency"]:
                agencies.add(entry["agency"])
            if entry["category"]:
                categories.add(entry["category"])
            if entry["modality"]:
                modalities.add(entry["modality"])
        if month:
            months.add(month)

        row = _issue_row(b, issue_no, latest_slug, tr, lang)
        issues_idx.append({
            "issue_no": row["issue_no"],
            "slug": row["slug"],
            "date": row["date"],
            "month": row["month"],
            "title": row["title"],
            "agencies": row["agencies"],
            "count": row["count"],
            "ev": row["ev"],
            "latest": row["latest"],
            "href": f"{_ARCHIVE_REL}briefs/{row['slug']}/index.html",
        })

    issues_idx.sort(key=lambda r: r["date"], reverse=True)
    return {
        "schema": "grm-search-index/v1",
        "facets": {
            "agencies": sorted(agencies),
            "categories": sorted(categories),
            "modalities": sorted(modalities),
            "months": sorted(months, reverse=True),
        },
        "issues": issues_idx,
        "cards": cards_idx,
    }


# ── 검색 노출(robots.txt + sitemap.xml — 정적·결정론·입력 publish_date 파생) ────
# 사이트 베이스 URL(+env override) — 향후 커스텀 도메인은 이 한 줄/환경변수만 교체.
SITE_BASE_URL = os.environ.get(
    "GRM_SITE_BASE_URL", "https://grm-solutions.com").rstrip("/")


#: [구글 품질 1단계 2026-11-19] IndexNow 용 전체 sitemap 파일명(구글용 sitemap.xml 과 별개).
SITEMAP_FULL_NAME = "sitemap-full.xml"


def build_robots_txt(base_url: str = SITE_BASE_URL, *, disallow_admin: bool = False) -> str:
    """robots.txt — 공개 페이지 허용 + sitemap 포인터. Admin 은 비색인, /cdn-cgi/ 는 크롤 차단."""
    lines = [
        "User-agent: *",
        "Allow: /",
        # Cloudflare 가 이메일 난독화용 가상 경로(/cdn-cgi/l/email-protection)를 페이지에
        # 삽입한다 — 우리 콘텐츠가 아니고 크롤 시 404 라 차단(GSC 404 보고 소음 방지).
        "Disallow: /cdn-cgi/",
    ]
    if disallow_admin:
        lines.append("Disallow: /admin/")
    lines += [
        "",
        f"Sitemap: {base_url}/sitemap.xml",
    ]
    return "\n".join(lines) + "\n"


# Cloudflare Pages `_redirects` 정적 규칙 상한(초과분은 배포가 무시한다).
REDIRECTS_STATIC_MAX = 2000


def build_firm_alias_redirects(
        aliases: "dict[str, str]",
        slug_by_key: "dict[str, str]",
        en_slugs: "set[str]",
        *, slug_fn: "Any" = None) -> "list[tuple[str, str]]":
    """업체 별칭(옛 키)의 정적 페이지 주소 → 정본 업체 페이지 주소 301 규칙 (옛, 새).

    별칭 병합(105·115) 뒤 정적 업체 페이지는 정본 키로만 만들어져, 별칭 키로 만들어졌던
    옛 슬러그가 404 가 된다. 옛 슬러그는 `_firm_slug(별칭키)` — 그 키가 페이지를 가졌다면
    나왔을 주소다(실제로 있었는지 가릴 필요 없이 정본 페이지가 있는 별칭 전부).
    ★정본 페이지가 없는 별칭엔 규칙을 만들지 않는다(404 로 가는 리다이렉트 금지).
    영어판은 정본의 영어 페이지가 있을 때만(`en_slugs`). 옛=새·살아 있는 페이지와 같은
    주소(덮어쓰기 위험)는 건너뛴다.
    """
    slug_fn = slug_fn or _firm_slug
    live = set(slug_by_key.values())
    rules: list[tuple[str, str]] = []
    for alias in sorted(aliases):
        new = slug_by_key.get(aliases[alias])
        old = slug_fn(alias)
        if not new or not old or old == new or old in live:
            continue
        rules.append((f"/findings/firm/{old}/", f"/findings/firm/{new}/"))
        if new in en_slugs:
            rules.append((f"/en/findings/firm/{old}/", f"/en/findings/firm/{new}/"))
    return rules


def load_glossary_merged(path: Path = GLOSSARY_MERGED_FILE) -> "dict[str, str]":
    """[12-16 용어 병합] 합쳐 없앤 용어 id → 남은 표제어 id. 파일이 없으면 빈 표."""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(k): str(v) for k, v in (data.get("merged") or {}).items()}


def build_glossary_merge_redirects(
        merged: "dict[str, str]", term_ids: "set[str]") -> "list[tuple[str, str]]":
    """합쳐 없앤 용어의 옛 카드 주소 → 남은 표제어 카드 주소 301 규칙 (옛, 새).

    ★남은 id 가 이번 빌드에 없으면(404 로 가는 리다이렉트) 규칙을 만들지 않고, 옛 id 가
    아직 살아 있으면(카드를 가림) 역시 건너뛴다 — 데이터 쪽 확인은 glossary_lint 가 한다.
    영어판 카드는 국문과 같은 id 로 모든 용어에 나오므로 /en/ 규칙도 함께 낸다.
    """
    rules: list[tuple[str, str]] = []
    for old in sorted(merged):
        new = merged[old]
        if old == new or old in term_ids or new not in term_ids:
            continue
        rules.append((f"/glossary/{old}/", f"/glossary/{new}/"))
        rules.append((f"/en/glossary/{old}/", f"/en/glossary/{new}/"))
    return rules


#: [탭 3묶음 2026-11-11 · 대표 승인] 없앤 화면의 옛 주소 → 대신하는 화면. 둘러보기 면은 탭 묶음
#: (찾기·경향·점검)이 그 역할을 맡아 없앴다 — 옛 주소는 검색 면으로 넘긴다.
RETIRED_PAGE_REDIRECTS: tuple[tuple[str, str], ...] = (
    # [찾아보기 2026-11-12] 옛 '둘러보기'(/findings/browse/)는 이제 사이트 색인 /browse/ 로 잇는다.
    ("/findings/browse/", "/browse/"),
    ("/findings/browse/index.html", "/browse/"),
    ("/en/findings/browse/", "/en/browse/"),
    ("/en/findings/browse/index.html", "/en/browse/"),
    # [2026-11-15] 브리프 주소는 /briefs/{날짜}/ 인데 /briefs/ 자체는 면이 없어 404 였다(주소창에서
    # 날짜를 지워 올라가는 방문자). 지난 호 목록 /archive/ 로 잇는다.
    ("/briefs/", "/archive/"),
    ("/briefs/index.html", "/archive/"),
    ("/en/briefs/", "/en/archive/"),
    ("/en/briefs/index.html", "/en/archive/"),
    # [규정·조항 2026-12-22 · 대표 승인 A안] 옛 조항 원문 색인(/clauses/)은 /library/ 로 합쳤다. 정확 일치만
    # (와일드카드 금지) — 조항 원문 /clauses/{원천}/{문서}/{조항}/ 과 문서 목차 주소는 그대로 산다.
    ("/clauses", "/library/"),
    ("/clauses/", "/library/"),
    ("/clauses/index.html", "/library/"),
    ("/en/clauses", "/en/library/"),
    ("/en/clauses/", "/en/library/"),
    ("/en/clauses/index.html", "/en/library/"),
    # [2026-12-23 · 대표 승인] 자가점검 체크리스트를 내리고 '483 회신 점검'으로 잇는다.
    # 슬래시 없는 주소는 폴더가 사라지면 404 가 되므로 따로 적는다.
    ("/findings/checklist", "/findings/reply/"),
    ("/findings/checklist/", "/findings/reply/"),
    ("/findings/checklist/index.html", "/findings/reply/"),
    ("/en/findings/checklist", "/en/findings/reply/"),
    ("/en/findings/checklist/", "/en/findings/reply/"),
    ("/en/findings/checklist/index.html", "/en/findings/reply/"),
    # [2026-12-23] /firm/·/inspector/ 는 면이 없는 주소다(진짜는 /findings/firm/·/findings/inspector/).
    # 12-12 부터 /en/firm/index.html 이 방문 1위 404 였다 — 외부 직접 유입(SG 데스크톱 급증과 같은 날들)이라
    # 크롤러로 본다(확정 아님). 사이트 안 링크 탓은 아니다(검색 화면 findings.js 의 "firm/index.html?key=" 상대경로를 /en/findings
    # 기준으로 잘못 푼 것으로 보인다). 정확한 주소만 잇고, 쿼리(?key=)는 Cloudflare 가 그대로 넘긴다.
    ("/firm", "/findings/firm/"),
    ("/firm/", "/findings/firm/"),
    ("/firm/index.html", "/findings/firm/"),
    ("/en/firm", "/en/findings/firm/"),
    ("/en/firm/", "/en/findings/firm/"),
    ("/en/firm/index.html", "/en/findings/firm/"),
    ("/inspector", "/findings/inspector/"),
    ("/inspector/", "/findings/inspector/"),
    ("/inspector/index.html", "/findings/inspector/"),
    ("/en/inspector", "/en/findings/inspector/"),
    ("/en/inspector/", "/en/findings/inspector/"),
    ("/en/inspector/index.html", "/en/findings/inspector/"),
)


def company_redirects(me_built: bool) -> "list[tuple[str, str]]":
    """[2027-01-01] 회사 등록 소개 화면(/company/)은 등록 화면(/me/)으로 합쳤다. 정확 일치만, 슬래시 없는 주소도 따로 적는다.

    회원 기능 스위치와 무관하게 넘긴다(꺼도 /me/ 는 관심 목록으로 남는다). /me/ 가 없는 빌드에는 없는 화면을 가리키지 않게 내지 않는다.
    """
    return [(f"{p}/company{tail}", f"{p}/me/") for p in ("", "/en") for tail in ("", "/", "/index.html")] if me_built else []


#: [12-16] 정해진 문단(CLAUSE_BOILERPLATE)을 빼자 지적이 남지 않아 페이지가 서지 않는 조항 — 한때 라이브였던
#: 주소라 404 대신 조항 색인으로 잇는다. **그 조항 페이지가 서지 않을 때만** 규칙을 낸다(clause_retired_redirects)
#: — 나중에 실제 인용이 쌓여 페이지가 다시 서면 _redirects 가 정적 파일을 가리지 않게.
CLAUSE_RETIRED_SLUGS: tuple[str, ...] = ("210-1", "211-34")


def clause_retired_redirects(ko_slugs: "set[str]", en_slugs: "set[str]") -> "list[tuple[str, str]]":
    rules: list[tuple[str, str]] = []
    for slug in CLAUSE_RETIRED_SLUGS:
        if slug not in ko_slugs:
            rules.append((f"/findings/clause/{slug}/", "/findings/clause/"))
        if slug not in en_slugs:
            rules.append((f"/en/findings/clause/{slug}/", "/en/findings/clause/"))
    return rules

# ── [찾아보기 2026-11-12 · 대표 확정안 1] 사이트 색인 /browse/ ──────────────────────────
# "지적사항" 메뉴와 #1533 탭 3묶음(찾기·경향·점검)을 대신한다. 메뉴는 주간 브리프 / 찾아보기 /
# 관심 목록 셋이고, 그 밖의 면은 전부 여기서 한 번에 보인다(대상 → 기관·영역 → 문서 → 자료).
# ★목록은 손으로 적되 **그 트리에 실제로 쓰인 페이지만** 그린다(`written` 대조) — 없는 면을
#   광고하지 않는다. 분류 축(분류·기관·국가)은 facets_axes 가 정한 경로를 그대로 쓴다.
# ★설명은 숫자 없이 명사형 한 줄(낡는 숫자 금지).
BROWSE_DOORS: tuple[dict[str, Any], ...] = (
    # [찾아보기 세 갈래 2026-12-15 · 대표 결정] 지적사항 / 규정·기준 / 용어사전 — 짧은 명사 셋을 나란히.
    #   "번잡하지 않게": 문마다 같은 틀(이름·한 줄·바로가기·더 보기·전체), 숫자·기준일은 두지 않는다.
    #   실사 대비 노트·FDA 수입경보는 지적사항 문 안(수입경보는 업체 바로 옆). '483 회신 점검'은
    #   첫 화면에 두지 않고 푸터와 관련 화면에서 잇는다. 용어사전 문에는 용어사전만.
    {"key": "findings", "title": N_("지적사항"), "desc": N_("규제기관이 실제로 지적한 문장"),
     "all": ("findings/", N_("지적사항 전체")),
     "items": (("findings/", N_("지적 문장 검색"), "483 · WL · MFDS · HC · EU"),
               ("findings/firm/", N_("업체별"), ""),
               ("findings/import-alerts/", N_("FDA 수입경보"), ""),
               ("findings/inspector/", N_("실사관별"), ""),
               ("findings/docs/", N_("공개 실사 문서"), ""),
               ("findings/trends/", N_("경향 모아보기"), "")),
     # [찾아보기 정리 2026-12-22 · 대표 승인 A안] 작은 글자 링크 9개 → 6개. 조항별·많이 인용된 조항은
     #   규정·조항 문으로 옮겼다. 경향 화면(findings/trends/)은 분류·기관·국가 모음으로 잇지 않으므로
     #   세 축은 여기 짧은 줄에 남긴다(고아 금지 — 세 축 화면끼리는 보기 전환으로 이어진다).
     "more": (("@facets", ""),
              ("inspection-notes/", N_("실사 대비 노트")),
              ("findings/inspections/", N_("FDA 실사 결과")),
              ("findings/examples/", N_("지적 사례")))},
    # [규정·조항 2026-12-22 · 대표 승인 A안] 옛 '기준 조항 원문(/clauses/)'과 '규정·기준(/library/)'을
    #   한 화면(/library/)으로 합쳤다. 조항별 지적·많이 인용된 조항도 이 문에서 닿는다.
    {"key": "rules", "title": N_("규정·조항"), "desc": N_("조항 원문과 그 조항을 인용한 지적"),
     "all": ("library/", N_("규정·조항 전체")),
     "items": "@agencies",
     "more": (("findings/clause/", N_("조항별 지적")),
              ("findings/citations/", N_("많이 인용된 조항")))},
    {"key": "glossary", "title": N_("용어사전"), "desc": N_("GMP 용어를 쉬운 말로"),
     "all": None,
     "items": "@glossary"},
)
BROWSE_FOOT: tuple[tuple[str, str], ...] = (
    ("findings/coverage/", N_("데이터 현황")),
    ("guide/", N_("이용안내")),
)
_FACET_AXIS_SHORT: dict[str, str] = {"분류": N_("분류별"), "기관": N_("기관별"), "국가": N_("국가별")}

# [규정·기준 2026-12-15 · 대표 지시] 문서 이름이 아니라 **규제기관**으로 먼저 나눈다. 기관 안에
#   그 기관의 조항 원문(/clauses/…)과 지침·문서 목록(/library/<slug>/)이 함께 보인다.
#   [규정·조항 2026-12-22] 화면은 기관 탭 하나씩. 순서는 언어마다 — 국문 식약처 먼저, 영문 FDA 먼저
#   (REG_LEAD). 앵커(#kr·#us…)는 그대로라 찾아보기의 기관 링크가 그 탭을 연다.
#   (키, 이름, 짧은 표지, 조항 원문 원천 키들, 자료실 카탈로그 slug 들). 실제 자료가 있는 기관만 그린다.
#   21 CFR 자료실 카탈로그(cfr)는 조항 원문과 같은 원문이라 넣지 않는다(중복 제거).
REG_AGENCIES: tuple[tuple[str, str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("kr", N_("식약처"), "KR", ("mfds_gmp",), ("mfds",)),
    ("us", N_("미국 FDA"), "US", ("cfr21", "fda_guidance"), ("fda-guidance",)),
    ("eu", N_("EU"), "EU", ("eu_gmp",), ("eu-gmp", "ema")),
    ("ich", "ICH", "ICH", ("ich",), ("ich",)),
    ("uk", N_("영국 MHRA"), "UK", ("mhra_guidance",), ("mhra",)),
    ("ca", N_("캐나다 Health Canada"), "CA", (), ("health-canada",)),
    ("intl", "PIC/S · WHO", "", (), ("pics", "who")),
    ("jp", N_("일본 PMDA"), "JP", (), ("pmda",)),
)


def _reg_clause_line(d: "dict[str, Any]") -> "dict[str, str]":
    """규정·기준 목록 한 줄 — 굵은 이름 + 작은 보조. 식약처 별표처럼 같은 규정 이름이 줄마다 되풀이되면
    (코드 끝이 '[별표 N]') 굵은 이름은 별표 제목, 보조는 '별표 N' 으로 바꿔 읽기 쉽게 한다(번잡하지 않게)."""
    code, title = d["code"], d.get("title") or ""
    m = re.search(r"\[([^\]]+)\]\s*$", code)
    if m and title:
        return {"path": d["path"], "code": title, "title": m.group(1)}
    return {"path": d["path"], "code": code, "title": title}


#: 언어마다 첫 탭(=기본 탭)이 될 기관. 나머지 순서는 REG_AGENCIES 그대로.
REG_LEAD: dict[str, str] = {"ko": "kr", "en": "us"}
#: 조항 원문 묶음의 소제목 — 가이던스 원천은 '가이던스 원문', 나머지는 '조항 원문'.
_REG_GUIDANCE_SOURCES = frozenset({"fda_guidance", "mhra_guidance"})
#: 미국 FDA 탭의 '많이 인용된 조항' 줄 수.
REG_TOP_CITED_N = 4


def reg_top_cited(citations_data: "dict[str, Any] | None", clause_view: "dict[str, Any] | None",
                  lang: str = DEFAULT_LANG, n: int = REG_TOP_CITED_N) -> list[dict[str, Any]]:
    """미국 FDA 탭 — FDA 지적에서 많이 인용된 조항 상위 n개. 순위·숫자는 /findings/citations/ 와 같은
    clause_citations.ranking_view 에서 나온다(새 집계 없음). 그 조항 원문 페이지가 이 트리에 있으면
    href 를 단다(없으면 이름만). 국문은 조항 원문 화면의 국문 제목, 없으면 FDA 표기 그대로."""
    if not citations_data:
        return []
    by_href = {c["href"]: c for d in (clause_view or {}).get("index", {}).values()
               for c in d["clauses"] if c.get("href")}
    out = []
    for r in clause_citations.ranking_view(citations_data, limit=n)["rows"]:
        href = clause_text_page.ref_href(clause_view, r["code"]) if clause_view else ""
        c = by_href.get(href) or {}
        title = (c.get("title_ko") if lang == DEFAULT_LANG else "") or r["title"]
        out.append({"code": r["code"].removeprefix("21 CFR ").strip(), "title": title,
                    "inspections": r["inspections"], "href": href})
    return out


def build_reg_view(catalogs: "list[dict[str, Any]]", clause_view: "dict[str, Any] | None",
                   tr: Translator = _KO, *, lang: str = DEFAULT_LANG,
                   top_cited: "list[dict[str, Any]] | None" = None) -> list[dict[str, Any]]:
    """규정·조항 뷰 — 기관마다 {key,name,tag,clauses:[{path,code,title}],groups:[{label,items}],
    docs:[{href,title,blurb}],top:[…]}. 조항 원문도 문서 목록도 없는 기관은 뺀다(없는 면을 광고하지
    않는다). 순서는 REG_LEAD[lang] 기관이 맨 앞(탭의 기본값), 나머지는 REG_AGENCIES 순서.
    `top_cited`(reg_top_cited)는 미국 FDA 기관에만 붙는다."""
    by_slug = {c["slug"]: c for c in catalogs or []}
    by_src = {s["key"]: s for s in (clause_view or {}).get("sources") or []}
    out = []
    for key, name, tag, src_keys, slugs in REG_AGENCIES:
        groups = []
        for k in src_keys:
            items = [_reg_clause_line(d) for d in (by_src.get(k) or {}).get("docs") or []]
            if not items:
                continue
            label = tr(N_("가이던스 원문")) if k in _REG_GUIDANCE_SOURCES else tr(N_("조항 원문"))
            if groups and groups[-1]["label"] == label:
                groups[-1]["items"] += items
            else:
                groups.append({"label": label, "items": items})
        clauses = [c for g in groups for c in g["items"]]
        docs = [{"href": f"library/{s}/index.html", "title": by_slug[s]["title"],
                 "blurb": by_slug[s]["blurb"]} for s in slugs if s in by_slug]
        if clauses or docs:
            # 고유명(ICH, PIC/S · WHO)은 번역 대상이 아니다 — 한글이 든 이름만 카탈로그를 거친다.
            _nm = tr(name) if any("\uac00" <= ch <= "\ud7a3" for ch in name) else name
            out.append({"key": key, "name": _nm, "tag": tag, "clauses": clauses, "groups": groups,
                        "docs": docs, "top": list(top_cited or []) if key == "us" else []})
    lead = REG_LEAD.get(lang)
    out.sort(key=lambda a: a["key"] != lead)   # 안정 정렬 — 첫 탭만 앞으로
    return out


def build_browse_view(lang_prefix: str, written: "list[str]",
                      facet_axes: "list[dict[str, str]]", tr: Translator = _KO,
                      agencies: "list[dict[str, Any]] | None" = None,
                      glossary: "dict[str, Any] | None" = None) -> dict[str, Any]:
    """찾아보기 뷰 — {"doors": [...], "foot": [...]}. 그 트리에 실제로 쓰인 페이지만 남긴다
    (`written` 은 렌더 산출 목록, `lang_prefix` 는 "" 또는 "en/")."""
    have = set(written)

    def ok(path: str) -> bool:
        return f"{lang_prefix}{path}index.html" in have

    doors = []
    for i, d in enumerate(BROWSE_DOORS, 1):
        if d["items"] == "@glossary":
            bks = (glossary or {}).get("buckets") or [] if ok("glossary/") else []
            items = [{"path": "glossary/index.html", "name": tr(N_("가나다순 전체")), "tag": ""}] if bks else []
            more = [{"path": f"glossary/index.html#{bk['anchor']}", "name": bk["bucket"]} for bk in bks]
        elif d["items"] == "@agencies":
            ags = agencies or []
            items = [{"path": f"library/index.html#{a['key']}", "name": a["name"], "tag": a["tag"]}
                     for a in ags[:4]] if ok("library/") else []
            more = [{"path": f"library/index.html#{a['key']}", "name": a["name"]} for a in ags[4:]] if ok("library/") else []
            more += [{"path": f"{p}index.html", "name": tr(n)} for p, n in d.get("more") or () if ok(p)]
        else:
            items = [{"path": f"{p}index.html", "name": tr(n), "tag": t} for p, n, t in d["items"] if ok(p)]
            more = []
            for p, n in d.get("more") or ():
                if p == "@facets":
                    for a in facet_axes:
                        pth = f"findings/{a['path']}/"
                        if ok(pth):
                            more.append({"path": f"{pth}index.html",
                                         "name": tr(_FACET_AXIS_SHORT.get(a["label"], a["label"]))})
                elif ok(p):
                    more.append({"path": f"{p}index.html", "name": tr(n)})
        if not items:
            continue
        allp = None
        if d["all"] and ok(d["all"][0]):
            allp = {"path": f"{d['all'][0]}index.html", "name": tr(d["all"][1])}
        doors.append({"num": f"{i:02d}", "key": d["key"], "title": tr(d["title"]),
                      "desc": tr(d["desc"]), "items": items, "more": more, "all": allp})
    foot = [{"path": f"{p}index.html", "name": tr(n)} for p, n in BROWSE_FOOT if ok(p)]
    return {"doors": doors, "foot": foot}


def build_redirects_txt(rules: "list[tuple[str, str]]") -> str:
    """_redirects — `옛 새 301` 한 줄씩(정렬·중복 제거로 결정론). 규칙이 없어도 머리말은 낸다."""
    uniq = sorted(set(rules))
    if len(uniq) > REDIRECTS_STATIC_MAX:
        raise RuntimeError(f"_redirects 정적 규칙 {len(uniq)}개 > 상한 {REDIRECTS_STATIC_MAX}")
    head = "# 사라진 옛 주소 → 지금 주소 (Cloudflare Pages _redirects) — 업체 별칭 병합·없앤 화면·합친 용어\n"
    return head + "".join(f"{a} {b} 301\n" for a, b in uniq)


def build_headers_txt() -> str:
    """_headers — Cloudflare Pages 응답 헤더 규칙(공급망·보안 위생, 2026-09-10).

    Pages 는 배포 루트에 있는 `_headers` 파일을 그대로 읽어 규칙을 응답에 적용한다
    (wrangler pages deploy 가 `web/dist` 루트 파일을 그대로 올리는 것과 같은 관례 —
    robots.txt/llms.txt/sitemap.xml 과 나란히 이 함수도 `render_site()` 가 dist 루트에
    쓴다). `/*` 한 블록에 다섯 규칙만 둔다: HSTS(강제 HTTPS)·MIME 스니핑 차단·리퍼러
    최소화·클릭재킹 차단(iframe 임베드 금지)·권한(카메라·마이크·위치) 전면 차단.

    ★Content-Security-Policy 는 의도적으로 뺀다. 이 사이트는 jsdelivr(supabase-js·
    Tabler 아이콘)·Google Fonts·Brevo(뉴스레터 폼 POST)·Cloudflare RUM 스크립트를
    로드한다 — CSP 를 걸려면 이 출처들을 전부 허용목록에 올려야 하고, 위반 리포트를
    받을 `report-uri`/`report-to` 엔드포인트 없이 걸면 정책이 조용히 페이지를 깨뜨려도
    아무도 모른다. 이 프로젝트엔 그 수신 엔드포인트가 없다(운영비 추가 금지 제약과도
    맞물린다) — CSP 는 엔드포인트를 마련한 뒤 별도 작업으로 붙인다.
    """
    rules = [
        "Strict-Transport-Security: max-age=31536000; includeSubDomains",
        "X-Content-Type-Options: nosniff",
        "Referrer-Policy: strict-origin-when-cross-origin",
        "X-Frame-Options: DENY",
        "Permissions-Policy: camera=(), microphone=(), geolocation=()",
    ]
    lines = ["/*"] + [f"  {rule}" for rule in rules]
    # [마케팅 2026-09-28] 구독 확인 뒤에만 가는 두 경로 — 링크가 사이트 어디에도 없고
    # sitemap 에도 없지만, 주소가 퍼지면 검색엔진이 주울 수 있어 헤더로도 막는다
    # (도착 페이지는 템플릿 meta 로도 한 겹 더). PDF 는 meta 를 달 수 없어 헤더가 유일한 길.
    # [네이버 블로그 원고 쪽 2026-11-26] 대표가 붙여 넣을 원고 — 페이지 meta 와 두 겹. Pages 는 .html 을
    # 확장자 없는 주소로 308 하므로 두 꼴 모두 건다.
    # [구독 확정 한 번에 2026-12-15] 확인 메일 링크가 오는 확정 화면(/subscribe/confirm/)도 같은 이유로 막는다.
    for path in ("/files/*", "/welcome/*", "/subscribe/*", "/en/subscribe/*",
                 f"/briefs/:date/{NAVER_BLOG_PAGE}", f"/briefs/:date/{NAVER_BLOG_PAGE.removesuffix('.html')}"):
        lines += [path, "  X-Robots-Tag: noindex"]
    return "\n".join(lines) + "\n"


def build_llms_txt(briefs: list[dict[str, Any]],
                   base_url: str = SITE_BASE_URL,
                   *,
                   glossary_term_ids: "list[str] | None" = None,
                   facet_paths: "list[tuple[str, str]] | None" = None,
                   en_paths: "set[str] | None" = None) -> str:
    """llms.txt(llmstxt.org 관례) — AI 어시스턴트·AI 검색용 사이트 안내.

    RUM 실측(2026-08 30일)에서 AI 유입(chatgpt+gemini 합 30)이 이미 네이버(20)를
    넘었다 — AI 가 서비스 구조를 이해하고 정확한 페이지를 인용할 수 있게 핵심 URL 과
    데이터 규모를 한 파일로 안내한다. 숫자는 전부 렌더 입력(briefs·glossary_term_ids·
    facet_paths)에서 파생한다 — 문장에 박은 숫자는 낡는다. facet_paths 는 문서 렌더
    스위치와 무관하게 데이터에서 파생되므로(sitemap 과 같은 원천) 테스트 빌드와
    프로덕션의 llms.txt 가 같다. 생성시각/난수 0(byte 고정).

    ★[다국어 2026-09-04] 영어판 섹션을 더한다. 영문 트리 4,163장을 다 만들어 놓고도 이
      파일에는 `/en/` 이 한 번도 안 나왔다 — AI 어시스턴트는 이 파일로 사이트 구조를
      읽으므로, 영어로 물어본 사용자에게 **한국어 페이지만 인용**하게 된다. 만든 것과
      알리는 것은 다른 일이다(sitemap 에만 있고 링크가 없어 색인 안 되던 문서 3,202장과
      같은 실패의 다른 얼굴). 어떤 섹션을 적을지는 `en_paths` 가 정한다 — 없는 면을
      적으면 AI 에게 없는 페이지를 알려주는 것이고, 그건 무링크보다 나쁘다.
    """
    pubs = sorted((b["brief"].get("publish_date", "") for b in briefs),
                  reverse=True)
    latest_pub = pubs[0] if pubs else ""
    n_terms = len(glossary_term_ids or [])
    n_docs = sum(1 for path, _ in (facet_paths or [])
                 if path.startswith("findings/doc/"))
    lines = [
        "# GRM · Global Regulatory Monitor",
        "",
        "> 전 세계 제약 GMP·품질 규제 소식을 매주 한국어로 정리하는 무료 규제 정보 서비스.",
        "> FDA·EMA·MHRA·Health Canada·WHO·PIC/S·식약처(MFDS) 등 1차 출처에서 매일 자동",
        "> 수집한 실사 지적사항과 규제 문서를 한국어 번역·분류와 함께 공개한다.",
        "",
        "모든 페이지는 공식 1차 출처 문서에서 AI 로 자동 생성·번역된다. 인용하거나 판단에",
        "쓸 때는 각 페이지가 링크한 공식 원문을 확인해야 하며, 답변에 인용할 때는 해당",
        "페이지 URL 을 출처로 남겨 달라. 아래 URL 은 전부 로그인 없는 공개 페이지다.",
        "",
        "## 주간 브리프",
    ]
    if latest_pub:
        lines.append(f"- [최신 브리프]({base_url}/briefs/{latest_pub}/): "
                     "이번 주 글로벌·국내 규제 동향 (매주 월요일 발행)")
    lines += [
        f"- [브리프 아카이브]({base_url}/archive/): 지금까지 발행한 주간 브리프 {len(pubs)}건",
        "",
        "## 규제 지적사항 데이터",
        f"- [지적사항 검색]({base_url}/findings/): FDA 483 · Warning Letter · EU/영국"
        " GMP 비준수 · 캐나다 실사 · 식약처 지적사항 통합 검색",
        f"- [문서로 찾기]({base_url}/findings/docs/): 실사 문서 단위 한국어 정리"
        f" {n_docs:,}건 — 기관·연도별 색인",
        f"- [지적 경향]({base_url}/findings/trends/): 최근 12개월 지적 영역 순위 ·"
        " 많이 인용된 조항",
        f"- [FDA 실사 결과]({base_url}/findings/inspections/): FDA GMP 실사 등급"
        "(NAI·VAI·OAI) 연도별·국가별 집계",
        f"- [데이터 현황]({base_url}/findings/coverage/): 자료별 비중 · 연도별 확보량 ·"
        " 수집 범위와 한계",
        f"- [업체 조회]({base_url}/findings/firm/): 업체명으로 그 업체의 지적 이력 조회",
        f"- [483 회신 점검]({base_url}/findings/reply/): FDA가 회사 회신을 부족하다고 본"
        " 이유로 만든 질문과 근거 경고서한 문장",
        "",
        "## 참조 자료",
        f"- [규제 용어사전]({base_url}/glossary/): GMP·품질 용어 {n_terms}어 — 쉬운"
        " 한국어 풀이·공식 출처·실제 지적사례 연결",
        f"- [규정·조항]({base_url}/library/): 규제기관별 GMP 조항 원문(식약처 GMP·21 CFR·EU GMP·ICH)과"
        " FDA·EMA·PIC/S·ICH·WHO·식약처 지침·가이드라인 공식 원문 링크 — 21 CFR 조항은 그 조항을 인용한"
        " 실제 지적과 연결",
    ]
    # [검색 유입 점검 2026-11-26] 조항 원문·실사 대비 노트가 이 안내에 없었다 — 빙 유입의 둘째 묶음이
    # 조항 원문(en/clauses·en/library)인데 AI 검색에는 알리지 않았다. 국문 트리는 영문 트리와 같은
    # 렌더러가 함께 내므로 영문 면이 있으면 국문 면도 있다(없는 면은 적지 않는다).
    # [규정·조항 2026-12-22] 조항 원문 색인(/clauses/)은 /library/ 로 합쳤다 — 위 '규정·조항' 한 줄이 맡는다.
    _ep = en_paths or set()
    if "inspection-notes/" in _ep:
        lines.append(f"- [실사 대비 노트]({base_url}/inspection-notes/): 주제별로 실사에서 실제"
                     " 지적된 문장과 출처")
    lines += [
        f"- [이용안내]({base_url}/guide/): 서비스 활용법과 자주 묻는 질문",
        f"- [주간 퀴즈]({base_url}/quiz/): 그 주 규제 소식 기반 학습 퀴즈",
        f"- [소개]({base_url}/about/): 서비스를 만든 이유와 만드는 방식, 연락처",
    ]
    lines += _llms_english_section(base_url, en_paths or set())
    return "\n".join(lines) + "\n"


#: 영어판 섹션의 행 후보 — (경로, 라벨, 설명). ★한국어판과 **같은 갈래를 미리 다** 적어
#: 두고, 실제로 난 면만 출력한다. 그래서 아직 없는 아카이브·이용안내·퀴즈가 영어판으로
#: 서는 날 이 파일이 저절로 그것을 알린다(손으로 고쳐야 하는 목록은 반드시 낡는다).
#: 설명에 수치를 박지 않는다 — `{}` 자리는 아래에서 `en_paths` 로 센 값이 들어간다.
LLMS_EN_ROWS: tuple[tuple[str, str, str], ...] = (
    ("", "English edition home",
     "Entry point for the English tree"),
    ("findings/", "Findings search",
     "Search inspection findings in the regulator's original English — FDA 483s,"
     " Warning Letters, EU/UK GMP non-compliance reports, Health Canada inspections."
     " Defaults to English-original findings; one click widens it to the full corpus"),
    ("findings/docs/", "Documents by agency and year",
     "{docs:,} inspection documents whose source text is English"),
    ("findings/clause/", "Findings by regulation section",
     "{clause} sections of 21 CFR and Health Canada C.02, each with the findings that cite it"),
    ("findings/citations/", "Most-cited FDA clauses",
     "How often FDA cited each 21 CFR clause, by inspections and fiscal year"),
    ("findings/import-alerts/", "FDA Import Alert list",
     "Facilities on FDA Import Alerts 66-40 and 66-41 with country, alert number, listing date and status"),
    ("findings/examples/pmda/", "PMDA inspection deficiencies",
     "Every deficiency in PMDA's GMP annual report attachments, in PMDA's English text"),
    ("findings/examples/mhra/", "MHRA example deficiencies",
     "Every example deficiency from MHRA's GMP inspection deficiency trend reports"),
    ("findings/examples/mhra-data/", "EU GMP clauses cited by MHRA",
     "Counts of EU GMP chapter and paragraph citations by grade in MHRA's 2018-2019 deficiency data"),
    ("findings/trends/", "Findings trends",
     "Ranked deficiency areas over the last 12 months and the most-cited sections"),
    ("findings/inspections/", "FDA inspection classifications",
     "NAI/VAI/OAI counts by year and country"),
    ("findings/coverage/", "Data coverage",
     "Which sources are collected, how far back, and the known limits"),
    ("findings/firm/", "Company lookup",
     "{firms:,} companies with a static page listing that company's findings"),
    ("findings/reply/", "483 Response Check",
     "Questions drawn from the reasons FDA gave for finding firms' responses inadequate, with the letter text"),
    ("glossary/", "Regulatory glossary",
     "{terms} GMP and quality terms explained in plain English with official sources"),
    ("library/", "Regulations and clauses",
     "Regulation texts by agency (21 CFR, EU GMP, ICH, MFDS GMP) in their original wording,"
     " plus official FDA, EMA, PIC/S, ICH, WHO and MFDS guidance; 21 CFR clauses list"
     " the findings that cite them"),
    ("inspection-notes/", "Inspection readiness notes",
     "Topic notes built from sentences regulators actually wrote in findings, with sources"),
    ("archive/", "Weekly brief archive", "Past weekly regulatory briefs"),
    ("guide/", "Guide", "How to use the service, and frequently asked questions"),
    ("quiz/", "Weekly quiz", "Learning quiz based on that week's regulatory news"),
    ("about/", "About", "Why the service exists, how it is made, and how to get in touch"),
    ("privacy/", "Privacy Policy", "What information we collect, why, and how long we keep it"),
    ("terms/", "Terms of Service", "Terms for using the service"),
)


def _llms_english_section(base_url: str, en_paths: "set[str]") -> list[str]:
    """영어판 섹션 줄 — 실제로 난 면만. 영어 트리가 없으면 아무 줄도 내지 않는다."""
    if not en_paths:
        return []
    counts = {
        "docs": sum(1 for p in en_paths if p.startswith("findings/doc/")),
        "terms": sum(1 for p in en_paths
                     if p.startswith("glossary/") and p != "glossary/"),
        "clause": sum(1 for p in en_paths
                      if p.startswith("findings/clause/") and p != "findings/clause/"),
        # 색인(`findings/firm/`) 자신을 빼야 업체 수다 — 안 빼면 585 개가 586 으로 나간다.
        "firms": sum(1 for p in en_paths
                     if p.startswith("findings/firm/") and p != "findings/firm/"),
    }
    rows = [(path, label, desc) for path, label, desc in LLMS_EN_ROWS
            if path in en_paths]
    if not rows:
        return []
    out = [
        "",
        "## English edition (/en/)",
        "",
        "The same service in English. Every page under `/en/` is the English edition of"
        " the Korean page at the same path without the prefix, and the two declare each"
        " other with `hreflang`. Findings are shown in the regulator's own English"
        " wording rather than translated back from Korean.",
        "",
        "Some pages exist only in Korean because the source document is Korean — MFDS"
        " inspection findings, for example. Those have no `/en/` counterpart, and the"
        " English pages do not link to them. Where a Korean law or document name appears"
        " on an English page it is kept in the original, because translating the name"
        " would point at a document that does not exist.",
        "",
    ]
    out += [f"- [{label}]({base_url}/en/{path}): {desc.format(**counts)}"
            for path, label, desc in rows]
    return out


_HREFLANG_LINK_RE = re.compile(r'^<link rel="alternate" hreflang="[^"]*" href="[^"]*" />\n', re.M)


_HREFLANG_LINK_HEAD = '<link rel="alternate" hreflang="'


def hreflang_twin(site: str) -> str:
    """사이트 경로의 다른 언어판 경로(`p` ↔ `en/p`)."""
    en_prefix = LANG_PREFIXES["en"]
    return site[len(en_prefix):] if site.startswith(en_prefix) else en_prefix + site


def strip_hreflang_before_write(html: str, site: str, excluded: "set[str]", settled: "set[str]") -> str:
    """페이지를 쓰기 직전에, 제외가 이미 정해진 짝이면 hreflang 짝 선언을 걷어 낸다. 제외 집합은 커지기만 하므로
    지금 걷은 것은 끝에서도 걷을 것이다. 짝 선언이 남아 있지 않은 페이지는 `settled` 에 적는다 — 마지막 정리
    (`strip_hreflang_for_google_excluded`)가 그 파일을 다시 열지 않는다. 방금 쓴 파일 수천 개를 다시 여는 데
    Windows 에서 30분 넘게 걸렸다(2026-12-24)."""
    if _HREFLANG_LINK_HEAD in html and (site in excluded or hreflang_twin(site) in excluded):
        html = _HREFLANG_LINK_RE.sub("", html)
    if _HREFLANG_LINK_HEAD in html:
        settled.discard(site)
    else:
        settled.add(site)
    return html


def strip_hreflang_for_google_excluded(out_dir: Path, excluded: "set[str] | frozenset[str]",
                                       settled: "set[str] | frozenset[str]" = frozenset()) -> int:
    """[구글 회복 2026-12-11 · 조치 3] 구글에서 뺀(googlebot noindex) 페이지는 hreflang 짝에서도 뺀다 — **양방향**.

    `excluded` = `google_noindex_paths`(접두 포함 사이트 경로). 각 경로의 두 언어판(`p` 와 `en/p`) 파일에서
    `<link rel="alternate" hreflang=…>`(x-default 포함)를 지운다: 색인 불가 페이지를 가리키는 짝 선언도, 색인 불가
    페이지가 스스로 내는 짝 선언도 모순 신호다. 사용자용 언어 전환 버튼(`<a hreflang>`)은 그대로 둔다.
    제외 집합은 렌더 끝에서야 완성되므로(규칙 A2·F 는 렌더 중 정해진다) 쓰기 뒤 한 번 더 확인한다. 대부분은 쓰기 전에
    이미 걷었다(`strip_hreflang_before_write`) — `settled` 에 있는 페이지는 짝 선언이 없으므로 열지 않는다.
    반환 = 고친 파일 수."""
    sites: set[str] = set()
    for p in excluded:
        sites.add(p)
        sites.add(hreflang_twin(p))
    changed = 0
    for site in sorted(sites - settled):
        f = out_dir / site / "index.html"
        if not f.is_file():
            continue
        html = f.read_text(encoding="utf-8")
        new = _HREFLANG_LINK_RE.sub("", html)
        if new != html:
            _write(f, new)
            changed += 1
    return changed


def build_sitemap_xml(briefs: list[dict[str, Any]],
                      base_url: str = SITE_BASE_URL,
                      glossary_term_ids: "list[str] | None" = None,
                      facet_paths: "list[tuple[str, str]] | None" = None,
                      en_paths: "set[str] | None" = None,
                      exclude_paths: "set[str] | frozenset[str]" = frozenset()) -> str:
    """sitemap.xml — 랜딩 + 아카이브 + 각 호. canonical = 트레일링 슬래시 디렉터리형
    (`/`·`/archive/`·`/briefs/{pub}/`). lastmod = publish_date(YYYY-MM-DD)만 — 랜딩·
    아카이브는 최신 publish_date. 정렬 = publish_date desc. 생성시각/난수 0(byte 고정).

    URL·날짜는 전부 ASCII(http(s)·YYYY-MM-DD)라 XML 메타문자 부재 — 무변형 결합.

    exclude_paths: [구글 품질 1단계 2026-11-19] 뺄 사이트 경로(접두 포함, 예 `en/findings/doc/x/`).
    구글용 sitemap.xml 은 googlebot noindex 페이지를 빼고, IndexNow 용 sitemap-full.xml 은 비워 전부 싣는다.
    """
    pubs = sorted((b["brief"].get("publish_date", "") for b in briefs),
                  reverse=True)
    latest_pub = pubs[0] if pubs else ""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        f"  <url><loc>{base_url}/</loc><lastmod>{latest_pub}</lastmod></url>",
        f"  <url><loc>{base_url}/archive/</loc><lastmod>{latest_pub}</lastmod></url>",
        f"  <url><loc>{base_url}/browse/</loc><lastmod>{latest_pub}</lastmod></url>",
        f"  <url><loc>{base_url}/findings/</loc><lastmod>{latest_pub}</lastmod></url>",
        f"  <url><loc>{base_url}/findings/trends/</loc><lastmod>{latest_pub}</lastmod></url>",
        # [존 재편 2026-08-26] 트렌드 존 2·3면 — 조회 파라미터 없이 그 자체로 완결된
        # 집계 페이지라 체크리스트와 같은 근거로 등록한다(개인·업체 식별 정보 없음).
        f"  <url><loc>{base_url}/findings/inspections/</loc><lastmod>{latest_pub}</lastmod></url>",
        f"  <url><loc>{base_url}/findings/coverage/</loc><lastmod>{latest_pub}</lastmod></url>",
        # [483 회신 점검 2026-12-23] 커밋 자료로만 서는 상설 화면 — 브리프 발행일과 무관해 lastmod 생략.
        f"  <url><loc>{base_url}/findings/reply/</loc></url>",
        # 업체 프로파일(FIND-FIRM-ALIAS) — 쿼리스트링 기반 동적 조회(`?key=firm_key`)라
        # 개별 업체 URL 은 넣지 않고 베이스 경로 1건만 등록한다.
        f"  <url><loc>{base_url}/findings/firm/</loc><lastmod>{latest_pub}</lastmod></url>",
        # [자료실] 정적 참조 카탈로그(주간 발행과 무관한 독립 섹션). lastmod 는 브리프
        # publish_date 와 분리된 별개 데이터라 최신 브리프 날짜를 재사용하지 않고 생략.
        f"  <url><loc>{base_url}/library/</loc></url>",
        *(f"  <url><loc>{base_url}/library/{e['slug']}/</loc></url>"
          for e in LIBRARY_REGISTRY),
        # [이용안내·용어사전] 트랙 C 2차 웨이브 — library 와 동일하게 브리프 발행일과
        # 분리된 상설 참조 콘텐츠라 lastmod 는 생략(정적 커밋 데이터).
        f"  <url><loc>{base_url}/guide/</loc></url>",
        # [소개 2026-09-06] 정적 커밋 콘텐츠 — 이용안내와 같은 근거로 lastmod 생략.
        f"  <url><loc>{base_url}/about/</loc></url>",
        f"  <url><loc>{base_url}/privacy/</loc></url>",
        f"  <url><loc>{base_url}/terms/</loc></url>",
        f"  <url><loc>{base_url}/glossary/</loc></url>",
        # [용어사전 낱개] 색인 페이지 1건만 등록하면 226 어가 URL 하나에 묶여 검색 대상이
        # 되지 못한다("OOS 뜻"·"CAPA 란"). 용어당 URL 을 등록해 각 용어가 독립 색인 대상이
        # 되게 한다. id 는 glossary.json 정본의 slug(ASCII·검증됨)라 XML 무변형 결합.
        *(f"  <url><loc>{base_url}/glossary/{tid}/</loc></url>"
          for tid in (glossary_term_ids or [])),
        # [분류·국가·기관 모음] `/findings/` 는 런타임 RPC 검색 앱이라 그 자체로는 지적
        # 본문이 색인되지 않는다. 축별 정적 표면(축 색인 3 + 항목 N)을 등록해 24,797건이
        # 주제·국가·기관 단위로는 검색 대상이 되게 한다. 경로는 렌더가 실제로 쓴 것과
        # 같은 리스트라(손으로 다시 적지 않는다) 페이지와 sitemap 이 갈라질 수 없다.
        # ★lastmod 는 **진짜 날짜가 있을 때만** 넣는다. 지어낸 수정일은 없느니만 못하다 —
        # 구글은 신뢰할 수 없는 lastmod 를 무시하기 시작한다(사이트 전체가 손해). 그래서
        # 문서·목록·모음처럼 데이터에 실제 날짜가 있는 것만 달고, 용어사전처럼 날짜 개념이
        # 없는 페이지는 비운다.
        *(f"  <url><loc>{base_url}/{path}</loc>"
          + (f"<lastmod>{mod}</lastmod>" if mod else "")
          + "</url>"
          for path, mod in (facet_paths or []) if path not in exclude_paths),
        # [주간 퀴즈] 트랙 C — 상설 학습 콘텐츠라 brief publish_date 와 분리(lastmod 생략).
        f"  <url><loc>{base_url}/quiz/</loc></url>",
        # [다국어 3단계] 영어 트리 — 본문이 영어로 성립하는 면만 등록한다(EN_TREE_STATIC).
        # 경로는 렌더가 실제로 쓴 집합 그대로라(손으로 다시 적지 않는다) 페이지와 sitemap 이
        # 갈라질 수 없다. lastmod 는 비운다 — 한국어 짝과 같은 데이터라 별도 날짜가 없다.
        *(f"  <url><loc>{base_url}/{LANG_PREFIXES['en']}{p}</loc></url>"
          for p in sorted((en_paths or set()) - EN_SITEMAP_EXCLUDED)
          if f"{LANG_PREFIXES['en']}{p}" not in exclude_paths),
    ]
    for pub in pubs:
        lines.append(
            f"  <url><loc>{base_url}/briefs/{pub}/</loc><lastmod>{pub}</lastmod></url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"



# ── [검색 유입] RSS 피드 — 네이버 서치어드바이저는 사이트맵과 **별개 채널로 RSS 를 받는다** ─
# 사이트맵이 "우리 페이지 전부"라면 RSS 는 "새로 나온 것"이다. 주간 브리프가 정확히 그
# 성격이라(주 1회·시간순·편집된 글) 피드의 내용은 브리프로 한정한다 — 지적사항 문서는
# 시간순 발행물이 아니라 참조 자료라 sitemap 의 몫이다.
#
# 피드는 사람에게도 쓸모가 있다(피드 리더·사내 그룹웨어 RSS 위젯).
#
# ★RFC-822 날짜의 요일·월 약어는 **영어 고정**이다. `strftime("%a")` 는 로케일을 타서
#   한국어 Windows 에서 "월" 이 나올 수 있으므로 쓰지 않는다(사양이 정한 표라 낡지 않는다).
# Sakamoto 는 0=일요일을 돌려준다 — 표 순서를 그 규약에 맞춘다.
_RFC822_DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_RFC822_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# 브리프는 매주 월요일 07:30 KST 에 발행된다(grm-intake.yml). now() 를 쓰지 않는 고정값이다.
_BRIEF_PUBLISH_TIME = "07:30:00 +0900"


def rfc822_date(iso_date: str) -> str:
    """`2026-08-10` → `Mon, 10 Aug 2026 07:30:00 +0900`. 로케일 무관·결정론.

    ★`datetime` 을 쓰지 않는다 — 렌더러의 순수성 가드(`test_no_impure_imports`)가 그 모듈의
      **import 자체**를 막는다. `now()` 를 가능하게 만드는 문을 아예 닫아 두는 규율이고,
      요일 하나 때문에 그 문을 열 이유가 없다. 그래서 Sakamoto 알고리즘으로 직접 센다
      (그레고리력 요일 공식 — 사양이지 손목록이 아니라서 낡지 않는다).
      독립 검증은 테스트가 `datetime` 으로 대조해 준다(테스트는 가드 대상이 아니다).
    """
    y, m, d = int(iso_date[0:4]), int(iso_date[5:7]), int(iso_date[8:10])
    if not (1 <= m <= 12 and 1 <= d <= 31):
        raise SystemExit(f"발행일 형식이 아니다: {iso_date!r}")
    shift = (0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4)[m - 1]
    yy = y - 1 if m < 3 else y
    dow = (yy + yy // 4 - yy // 100 + yy // 400 + shift + d) % 7   # 0 = Sunday
    return (f"{_RFC822_DAYS[dow]}, {d:02d} {_RFC822_MONTHS[m - 1]} "
            f"{y} {_BRIEF_PUBLISH_TIME}")


def build_rss_xml(briefs: list[dict[str, Any]],
                  base_url: str = SITE_BASE_URL,
                  tr: Translator = _KO, lang: str = DEFAULT_LANG) -> str:
    """주간 브리프 RSS 2.0. 발행일 내림차순·생성시각 0(byte 고정).

    본문(tldr)은 한국어 산문이라 XML 메타문자가 실재한다 — `escape()` 로 반드시 감싼다
    (sitemap 은 URL·날짜뿐이라 무변형 결합이 성립하지만 여기는 다르다).

    ★[다국어 2026-09-05] 언어판마다 **자기 피드**를 낸다. 영어 피드에는 `brief.en` 이
      온전한 호만 싣는다 — 한국어 호를 영어 피드에 끼워 넣으면 피드 리더에 한국어 제목이
      뜨고, 그건 화면에서 반쪽 영어를 금지한 이유와 똑같다. **호 번호는 한국어 전체
      발행 순서를 그대로 쓴다**(영어에 없는 호가 있어도 Vol. 을 다시 매기지 않는다 —
      같은 브리프가 두 언어에서 다른 번호를 갖게 되면 사람이 서로를 못 찾는다).
      영어로 낼 호가 하나도 없으면 빈 문자열을 돌려주고, 호출부가 파일을 만들지 않는다.
    """
    nums = assign_issue_numbers(briefs)
    if lang != DEFAULT_LANG:
        briefs = [b for b in briefs if brief_has_english(b)]
        if not briefs:
            return ""
    ordered = sorted(briefs, key=lambda b: b["brief"].get("publish_date", ""),
                     reverse=True)
    latest = ordered[0]["brief"].get("publish_date", "") if ordered else ""
    feed_path = LANG_PREFIXES[lang] + "rss.xml"

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        f"    <title>{_x(tr(RSS_TITLE))}</title>",
        f"    <link>{base_url}/{LANG_PREFIXES[lang]}</link>",
        f"    <description>{_x(tr(RSS_DESCRIPTION))}</description>",
        f"    <language>{lang}</language>",
        f'    <atom:link href="{base_url}/{feed_path}" rel="self"'
        ' type="application/rss+xml" />',
    ]
    if latest:
        lines.append(f"    <lastBuildDate>{rfc822_date(latest)}</lastBuildDate>")

    for b in ordered:
        bm = b["brief"]
        pub = bm.get("publish_date", "")
        if not pub:
            continue
        url = f"{base_url}/{LANG_PREFIXES[lang]}briefs/{pub}/"
        # 설명은 지어내지 않는다 — 그 호의 tldr 을 **읽는 언어로** 그대로 잇는다.
        tldr = [t for t in _brief_tldr(bm, lang) if str(t).strip()]
        desc = " · ".join(str(t).strip() for t in tldr)
        lines += [
            "    <item>",
            f"      <title>{_x(tr('GRM 주간 브리프 Vol.{no} ({date})', no=nums.get(pub, 0), date=pub))}</title>",
            f"      <link>{url}</link>",
            f'      <guid isPermaLink="true">{url}</guid>',
            f"      <pubDate>{rfc822_date(pub)}</pubDate>",
            f"      <description>{_x(desc)}</description>",
            "    </item>",
        ]
    lines += ["  </channel>", "</rss>"]
    return "\n".join(lines) + "\n"


def build_glossary_term_json_ld(term: dict[str, Any],
                                base_url: str = SITE_BASE_URL,
                                tr: Translator = _KO, lang: str = DEFAULT_LANG) -> str:
    """schema.org DefinedTerm — 용어 페이지가 '사전 항목'임을 검색엔진에 명시.

    inLanguage 은 **그 페이지의 언어**다. `name` 은 그 언어의 표제어,
    `alternateName` 은 한국어판이면 영문 표제어(+동의어), 영어판이면 화면에 실린
    동의어(한글 표기는 뷰가 이미 걸러 냈다 — 영어 구조화 데이터에 한국어를 넣지
    않는다는 판단은 그대로다).
    값은 전부 정본 무변형이고 json.dumps 가 이스케이프를 책임진다(수동 문자열 결합 0).
    '<' 만 \\u003c 로 추가 치환한다 — `build_json_ld`·`build_breadcrumb_json_ld` 와 같은
    계약(`<script>` 안에 박히므로 정의문(easy) 값에 '<' 가 있으면 `</script` 조기종료
    위험이 있다. json.dumps 는 그 문자 자체를 이스케이프하지 않는다).
    """
    # 한국어판은 영문 표제어를 대체명 맨 앞에 싣는다(term_sub 는 한국어판에만 있다).
    # 두 트리 모두 그 뒤에 **화면과 같은 동의어 목록**을 잇는다 — 구조화 데이터가
    # 화면보다 더 말하거나 덜 말하면 그 자체가 어긋난 신호다.
    alt = ([term["term_sub"], *term.get("aliases", [])]
           if term.get("term_sub") else list(term.get("aliases") or []))
    node: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "DefinedTerm",
        "name": term.get("term") or term["term_ko"],
        "alternateName": [a for a in alt if a],
        "description": term.get("easy") or term.get("easy_ko") or "",
        # ★언어와 URL 이 실제 페이지와 어긋나면 구조화 데이터가 거짓말이 된다 —
        #   영어판이 "이 페이지는 한국어이고 주소는 /glossary/…"라고 말하게 된다.
        "inLanguage": lang,
        "url": f"{base_url}/{LANG_PREFIXES[lang]}glossary/{term['id']}/",
        "inDefinedTermSet": {
            "@type": "DefinedTermSet",
            "name": tr("GRM 규제 용어사전"),
            "url": f"{base_url}/{LANG_PREFIXES[lang]}glossary/",
        },
    }
    return json.dumps(node, ensure_ascii=False, sort_keys=True).replace("<", "\\u003c")


# ── SEO 메타·구조화데이터(description·canonical·OG·JSON-LD — 정적·결정론·한글안전) ──
def _env_or_default(key: str, default: str) -> str:
    """env-param 읽기 — 빈 문자열/미설정 모두 기본값으로 폴백.

    GitHub Actions 는 미설정 repo Variable(`vars.*`)을 워크플로 env 에 **빈 문자열**로
    주입한다. `os.environ.get(key, default)` 는 이때 default 가 아니라 ""를 돌려주므로,
    deploy build 스텝에 인증 토큰 var 를 배선(`vars.* → env`)해도 var 미설정 시 토큰이
    사라지지 않도록(메타 비활성 회귀 방지) 빈 값을 기본값으로 흡수한다.
    """
    return (os.environ.get(key) or "").strip() or default


# 소유권 인증 토큰(GSC·네이버) — 공개값(라이브 <head> 노출). 기본값 = 라이브 토큰을 단일
# 소스로 흡수(중복 <meta> 제거 + 골든 일치). **회전은 repo var 설정만으로(코드 수정 0)**:
# `grm-web-deploy.yml` build env 에 GRM_GOOGLE_SITE_VERIFICATION·GRM_NAVER_SITE_VERIFICATION
# 배선됨 → var 설정 시 그 값, 미설정/빈 값이면 아래 기본 토큰(무회귀) → 재배포 → 콘솔 "확인".
# (빈 env 로 메타를 '비활성'하던 경로는 제거 — 라이브 SEO 사이트 비활성은 비현실적.)
GOOGLE_SITE_VERIFICATION = _env_or_default(
    "GRM_GOOGLE_SITE_VERIFICATION", "pm3IGW80AsWscJVlQzMZel18pFcjFTxCxXrTDXqcjx4")
NAVER_SITE_VERIFICATION = _env_or_default(
    "GRM_NAVER_SITE_VERIFICATION", "51283dc3591917baf9e057d220f053a91131bbe2")

# 뉴스레터 구독 폼 action(관리형 SaaS 호스팅 endpoint) — env-param. 기본값 ""(빈 문자열)이면
# 폼 블록 미출력 → 테스트/기본 빌드 골든 영향 0, 프로덕션 var 설정 시에만 노출(인증 메타와 동일
# 패턴). 폼은 브라우저가 SaaS 로 직접 POST 하므로 사이트는 100% 정적 유지(외부 fetch·런타임
# 서버 0). 더블 옵트인·수신거부·구독자 PII 는 SaaS 가 소유(우리 비복제). 운영: SaaS 호스팅
# 구독 폼 생성 → action URL 을 repo var GRM_NEWSLETTER_FORM_ACTION 로 설정(이메일 필드명이
# 'email' 이 아닌 SaaS 면 템플릿 input name 도 함께 맞춘다). 추적 파라미터는 발송 시점에 SaaS
# 가 부착 — 우리 카드 원문/공식 URL(provenance 가드 대상)과 무관한 별개 endpoint.
NEWSLETTER_FORM_ACTION = os.environ.get("GRM_NEWSLETTER_FORM_ACTION", "").strip()
# [영문 구독 2026-10-18] 영어 페이지의 구독 폼 — 영문 리스트(별도 Brevo 폼·영문 확인 메일)로
# 들어간다. 비어 있으면 영어 페이지에는 구독 문을 내지 않는다(한국어 리스트로 받지 않는다 —
# 한국어 메일을 영어 독자에게 보내는 일이 된다).
NEWSLETTER_FORM_ACTION_EN = os.environ.get("GRM_NEWSLETTER_FORM_ACTION_EN", "").strip()
# [구독 접수 창구 2026-12-08] 사이트 자체 접수 창구(Supabase Edge Function newsletter-subscribe) 주소.
# 비어 있으면(기본·테스트·CI) 종전처럼 위 Brevo 호스팅 폼(sibforms)으로 직접 POST 한다 — 전환 스위치.
# 설정하면 구독 칸 전부(하단 밴드·줄형 칸·하단 팝업, 한·영)가 이 창구로 신청하고, 메일로 받은 숫자 코드를
# 사이트에서 입력해야 구독이 확정된다(링크 확인 없음 — 메일 보안 스캐너가 통과하지 못한다). 이때
# GRM_NEWSLETTER_FORM_ACTION(_EN) 은 쓰지 않는다(두 언어 모두 이 창구가 받고 언어는 신청에 실린다).
NEWSLETTER_SUBSCRIBE_URL = os.environ.get("GRM_NEWSLETTER_SUBSCRIBE_URL", "").strip()
# Cloudflare Turnstile 사이트 키(공개 값). 비어 있으면 사람 확인 위젯을 싣지 않는다(서버도 비밀키가 없으면 건너뜀).
TURNSTILE_SITE_KEY = os.environ.get("GRM_TURNSTILE_SITE_KEY", "").strip()
if not re.fullmatch(r"[0-9A-Za-z_-]{1,80}", TURNSTILE_SITE_KEY):
    TURNSTILE_SITE_KEY = ""
# [가입 페이지 경로 2026-11-09] "1" 이면 구독 폼이 가입 페이지 경로·언어(SIGNUP_PATH·SIGNUP_LANG)를
# hidden 으로 함께 보낸다. Brevo 에 연락처 속성과 폼 필드를 만든 **뒤에** 켠다 — 기본 꺼짐이라
# 이 PR 만 머지해서는 라이브 폼이 바뀌지 않는다(docs/ops_brevo_signup_path_attributes.md).
SIGNUP_PATH_FIELDS = os.environ.get("GRM_SIGNUP_PATH_FIELDS", "").strip() == "1"
# [회원 구독 안내 상태 확인 2026-11-09] "1" 이면 로그인 후 1회 안내(#1275)가 뜨기 전에 서버(newsletter-optin
# 의 status 동작)에 '이미 구독 중·수신거부'인지 묻고, 그렇다면 안내를 띄우지 않는다. 함수 배포 **뒤에**
# 켠다 — 기본 꺼짐이라 이 PR 만 머지해서는 라이브 변화 0(꺼진 빌드는 페이지 바이트도 동일).
MEMBER_NUDGE_STATUS = os.environ.get("GRM_MEMBER_NUDGE_STATUS", "").strip() == "1"
# [조항 알림 시범 2026-12-22 · 대표 승인 12-22] "1" 이면 시범 조항(web/data/clause_watch_pilot.json)의
# 지적 뒤 구독 칸이 '이 조항에 새 지적이 생기면 알려드립니다' 상자로 바뀌고, 숨은 칸 CLAUSE_WATCH 에 조항 키
# (예: eu-gmp/annex1/9-30)를 실어 같은 sibforms 폼으로 보낸다. Brevo 에 연락처 속성 CLAUSE_WATCH(텍스트)와
# 폼 필드를 만든 **뒤에** 켠다 — 기본 꺼짐이라 이 PR 만 머지해서는 라이브 폼이 바뀌지 않는다.
CLAUSE_WATCH_FIELD = os.environ.get("GRM_CLAUSE_WATCH", "").strip() == "1"
# [회원 마이페이지 2026-12-28] 회사 등록·제품·시그널 화면(web/member/). 비어 있으면(기본) 페이지도 파일도 나가지 않는다.
# "sample" = 표본 자료로 미리 보기(표본은 공개 도메인에서 스스로 멈춘다), "1" = 실제 자료(member-company-source.js).
# "local" = 실제 자료이되 회사 선택·확인함을 이 브라우저에만 둔다(member-company-local.js). 서버의 회원 저장 함수를 부르지 않고 알림 메일 칸이 없다.
MEMBER_COMPANY = os.environ.get("GRM_MEMBER_COMPANY", "").strip()
MEMBER_DIR = WEB_DIR / "member"


def member_company_files() -> list[str]:
    """마이페이지에 실을 파일(싣는 순서). 빈 목록 = 꺼짐. 실제 자료 파일이 없는데 "1" 이면 켜지 않고 알린다 —
    표본이 회원에게 나가는 것도, 스위치 하나 때문에 브리프 배포가 멈추는 것도 막는다."""
    # "1" 에는 브라우저 칸(local 방식)의 회사를 회원이 누를 때만 계정으로 옮기는 member-company-move.js 를 함께 싣는다.
    sources = {"1": ["member-company-source.js", "member-company-move.js"], "local": ["member-company-source.js", "member-company-local.js"],
               "sample": ["member-company-sample.js"]}.get(MEMBER_COMPANY)
    if not sources or not reactions_enabled():
        return []
    missing = [s for s in sources if not (MEMBER_DIR / s).is_file()]
    if missing:
        print(f"::warning::GRM_MEMBER_COMPANY={MEMBER_COMPANY} 인데 {', '.join(missing)} 가 없어 마이페이지를 켜지 않음")
        return []
    # 알림 메일 하단의 끄기(/me/#off=…)는 서버에 회사를 둔 회원에게만 메일이 가므로 "1" 에만 싣는다
    off = ["member-alert-off.js"] if MEMBER_COMPANY == "1" and (MEMBER_DIR / "member-alert-off.js").is_file() else []
    return ["member-company.css", "member-company-data.js", *sources, "member-company.js", *off]

# 웹 카드 반응 계층(하트·스크랩·회원, S1) — env-param(공개값). SUPABASE_URL·SUPABASE_ANON_KEY
# 둘 다 설정돼야 활성(reactions_enabled). 미설정(기본·테스트)이면 반응 블록 전체 미출력 →
# 전 페이지 골든 byte-diff 0(뉴스레터 form_action 선례 동형). anon key 는 publishable(RLS 로
# 보호)이라 클라이언트 노출 안전 — service_role 키는 절대 배선하지 않는다.
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "").strip()

# 서비스 캐논 카피(랜딩 description·OG·JSON-LD 공용). 한글 본문 — mono/자간/대문자 미적용.
SITE_NAME = "Global Regulatory Monitor"
# [다국어 2단계] 아래 카피는 N_ 로 키를 등록만 한다 — 번역은 쓰는 자리(render_site)에서
# `tr(상수)`. RSS 는 한국어 채널이라 그대로 둔다(영어 피드는 별도 결정).
SITE_DESCRIPTION = N_("전 세계 제약 GMP·품질 규제 소식을 매주 한자리에 모아 "
                      "기관별 정렬·시사점·점검까지 정리하는 규제뉴스.")
ARCHIVE_DESCRIPTION = N_("GRM 주간 브리프 아카이브 — 전 세계 제약 GMP·품질 규제 소식을 "
                         "주차별로 모아 기관·기간으로 검색·필터.")
FINDINGS_DESCRIPTION = N_("FDA 483 Observation · Warning Letter · 캐나다 실사 · 식약처 · "
                          "EU/영국 GMP 비준수 지적사항을 원문에서 자동 추출한 데이터베이스. "
                          "검색과 업체 이력·실사관 조회를 제공합니다.")
# [존 재편 2026-08-26] 트렌드 존이 세 면으로 갈리면서 이 설명도 '지적 경향' 면만 가리킨다 —
# 연도별 구성비·업체 랭킹은 데이터 현황 면으로 옮겼으므로 문안에서도 뺐다(설명이 실제
# 페이지 내용과 어긋나면 검색결과 스니펫이 먼저 거짓말을 한다).
TRENDS_DESCRIPTION = N_("식약처·FDA 중 기관을 골라 최근 12개월에 가장 많이 지적된 영역과 조항을 "
                        "확인합니다. 기관마다 상위 지적이 다릅니다. "
                        "FDA 483·Warning Letter·식약처·캐나다 실사·EU/영국 GMP 비준수 집계.")
INSPECTIONS_DESCRIPTION = N_("FDA가 의약품 제조소를 실사하고 매긴 등급(NAI·VAI·OAI) 통계 — "
                             "연도별·국가별 중대 지적 비율로 보는 FDA GMP 실사 결과.")
EXAMPLES_DESCRIPTION = N_("업무 영역(무균·데이터 완전성·변경관리 등)별로 규제기관(PMDA·MHRA)이 실제 실사에서 지적한 문장을 모았습니다. 원문 영어와 참고용 한국어 번역, 출처 링크 포함.")
NEWS_DESCRIPTION = N_("주간 브리프에 싣지 않은 규제기관·업계 단체의 최근 소식 — 식약처·EMA·FDA 회수·미국 관보·ECA·ISPE 등을 날짜순으로.")
CITATIONS_DESCRIPTION = N_("FDA 가 지적을 낸 의약품 실사에서 어느 21 CFR 조항이 얼마나 자주 인용됐는지 — "
                           "조항별 인용 실사 수·비율과 회계연도별 추이.")
CLAUSES_DESCRIPTION = N_("식약처 GMP 규정·별표, 21 CFR Part 4·210·211·212·600·601·606·610·1271, EU GMP Part I·Annex 1, ICH Q7·Q9·Q10 을 "
                         "조항 단위 원문으로 — 규제기관 공식 원문 그대로, 조항마다 공식 링크.")
CLAUSES_DOC_DESCRIPTION = N_("{code} {title} 조항 목차 — 조항 {n}개의 원문을 조항 단위로 읽습니다.")


def clause_title_subject(clause: dict[str, Any], lang: str) -> str:
    """조항 페이지 <title> 에 번호와 함께 싣는 주제 — 화면에 보이는 공식 글만 쓴다.

    조항 자신의 제목이 있으면 그것(한국어 화면에 국문 제목이 보이면 그 국문), 없으면 바로 위 소제목이다.
    둘 다 없으면 빈 문자열 — 지어내지 않는다. 각주 번호('[1]')·앞 번호('2. ')·끝 마침표는 뗀다."""
    own = (clause.get("title_ko") if lang == "ko" else "") or clause.get("title") or ""
    text = own or (clause.get("path") or [""])[-1]
    text = re.sub(r"\[\d+\]", "", text)
    if not own:
        text = re.sub(r"^\s*(?:[A-Z]?\d+(?:\.\d+)*|[IVX]+|[A-Z])\.\s+", "", text)
    text = re.sub(r"\s+", " ", text).strip().rstrip(".").rstrip()
    # 조항 번호가 곧 제목인 곳("Annex 2", "Glossary")은 같은 말을 두 번 쓰지 않는다.
    return "" if text and (clause.get("code") or "").casefold().endswith(text.casefold()) else text


def clause_text_description(clause: dict[str, Any], doc: dict[str, Any],
                            tr: Translator = _KO) -> str:
    """조항 페이지 meta description — 조항 번호·제목 + 원문 첫머리(검색 스니펫에 실제 문장이 보이게).
    원문 첫머리는 표시용으로만 줄인다(데이터는 무절단)."""
    head = clause["code"] + (f" {clause['title']}" if clause.get("title") else "")
    first = clause_text_page._preview(" ".join(clause.get("paras") or []), 120)
    return tr("{head} 원문: {first}", head=head, first=first)
DEFICIENCY_CASES_DESCRIPTION = {
    "PMDA": N_("일본 PMDA 가 GMP 실사 연차보고서 별첨으로 공개한 지적 {n}건 전부 — 원문(영문판) 그대로, 영역·연도·낱말로 찾기."),
    "MHRA": N_("영국 MHRA 가 GMP 실사 지적 경향 보고서에 실은 지적 예시 {n}건 전부 — 원문 그대로, 영역·연도·낱말로 찾기."),
    "MHRA_DATA": N_("영국 MHRA 2018·2019 GMP 실사 지적 원자료에서 EU GMP 장·문단별로 센 인용 횟수 {n}회 — Critical·Major·Other 등급별."),
}
INSPECTION_NOTES_DESCRIPTION = N_("실사 대비 노트 — 주제마다 FDA 실사에서 실제로 지적된 문장을 묶고 출처와 문서를 함께 적은 자료.")
INSPECTION_NOTE_DESCRIPTION = N_("{title} 실사 대비 노트 — 실사에서 지적된 문장과 출처, 근거 조항, 절차서와 대조할 질문.")
# 출처종류(DB 값) → 화면 표기. 한국어 키가 없는 값은 그대로 쓴다('FDA 483').
INSPECTION_NOTE_SOURCE_LABELS = {"FDA Warning Letter": N_("FDA 경고서한")}
CITATION_FIRMS_DESCRIPTION = N_("FDA 실사에서 21 CFR 조항 지적을 받은 제조소 {n}곳 전부 — 국가·실사 수·최근 실사일·지적된 조항을 필터로 찾기.")
IMPORT_ALERTS_DESCRIPTION = N_("FDA 수입경보 66-40·66-41 에 오른 의약품 제조소 {n}곳(한국 {k}곳) — "
                               "국가·경보 번호·등재일·상태와 FDA 원문 링크.")
COVERAGE_DESCRIPTION = N_("GRM 규제 지적사항 데이터의 수집 현황 — 기관별 자료 비중, 연도별 확보량, "
                          "연도별 지적 구성비로 트렌드 수치를 어디까지 믿을 수 있는지 밝힙니다.")
FIRM_DESCRIPTION = N_("특정 업체의 FDA 483·Warning Letter·캐나다 실사·식약처·EU/영국 GMP 비준수 지적사항 "
                      "누적 이력을 카테고리·연도별 추이·문서 이력으로 한 곳에서 확인하는 업체 프로파일.")
REPLY_DESCRIPTION = N_("FDA가 경고서한에서 회사 회신을 부족하다고 본 이유를 질문으로 옮겼습니다. "
                       "질문마다 근거가 된 서한 문장, 회사 회신과 FDA 판단을 함께 봅니다.")
INSPECTOR_DESCRIPTION = N_("공개된 FDA 483 문서에 서명한 실사관의 지적사항 이력을 "
                           "카테고리·연도별 추이·문서 이력으로 한 곳에서 확인하는 실사관 프로파일.")
LIBRARY_DESCRIPTION = N_("식약처·미국 FDA·EU·ICH·영국 MHRA 등 규제기관별 GMP 조항 원문과 지침·고시 목록 — "
                         "조항마다 공식 원문 링크와 그 조항을 인용한 실사 지적을 함께 봅니다.")
GUIDE_DESCRIPTION = N_("GRM 이용 안내 — 월요일 브리프 3분 활용법, findings 검색 실전 예시, "
                       "규정·조항·용어사전·퀴즈 활용법과 자주 묻는 질문을 한곳에 정리했습니다.")
# [소개 2026-09-06] 소개 페이지 meta description — 본문(about_content.md)과 별개의 짧은 문장.
ABOUT_DESCRIPTION = N_("Global Regulatory Monitor 소개 — 국내외 의약품 GMP·품질 규제 동향을 "
                       "제공하는 무료 정보 서비스의 제공 정보, 운영 방식, 정보 제공 원칙과 문의처.")
# [다국어 2026-09-05] 채널 문구도 사전을 탄다. 종전 주석은 "RSS 는 한국어 채널이라
# 그대로 둔다(영어 피드는 별도 결정)"였는데, 영문 브리프 10호가 서면서 그 결정을 내릴
# 때가 됐다 — 그때까지 **영어 4천 장이 전부 한국어 피드를 자기 대체본이라고 말하고
# 있었다**(`<language>ko</language>`, 한국어 제목). 설명문의 "한국어로 정리"가 영어
# 사전에서는 "in English"가 되는데, 그건 번역 오류가 아니라 각 피드가 자기 언어를
# 정확히 말하는 것이다.
RSS_TITLE = N_("GRM 주간 브리프 · 글로벌 규제 인텔리전스")
RSS_DESCRIPTION = N_("전 세계·국내 제약 GMP/품질 규제 소식을 매주 한국어로 정리해 드립니다. "
                   "FDA·EMA·식약처·캐나다 보건부 등의 공개 자료를 바탕으로 합니다.")
GLOSSARY_DESCRIPTION = N_("제약 GMP·규제 용어사전 — GMP·CAPA·데이터 완전성·무균 공정·ICH 등 "
                          "핵심 용어를 쉬운 풀이와 공식 출처로 설명합니다.")
QUIZ_DESCRIPTION = N_("GRM 주간 퀴즈 — 규제·품질 용어와 최근 공개 사례를 짧게 복습하는 "
                      "전 직원 학습 퀴즈. 선택 즉시 정답·해설·근거 링크를 확인하세요.")


# ── [설명문 최소 길이 2026-11-26] 빙 '메타 설명이 짧은 페이지가 많다' 권고 ─────────────────────
# 짧은 설명(한국어 80자·영어 110자 미만)에는 그 묶음이 무엇을 담는지 한 문장을 덧붙인다. 새 사실을 짓지
# 않고 묶음의 성격만 말한다(숫자·기관 목록 없음 — 낡지 않게). 가드: tests/test_meta_description_floor.py
# 덧붙일 문장이 끝맺는 명사(_DESC_TAIL_NOUNS)가 원래 설명에 이미 있으면 그 문장은 건너뛴다
# ('…용어사전 — … 용어사전입니다.' 같은 겹침 방지, 11-26 해밀턴 14 지적).
DESC_MIN_CHARS = {"ko": 80, "en": 110}
_DESC_TR: "dict[str, Translator]" = {}
_DESC_TAILS: tuple[tuple[str, str], ...] = (
    ("findings/firm/", N_("문서마다 지적 문장과 공식 원문 링크를 함께 실었습니다.")),
    ("findings/docs/", N_("문서를 열면 지적 전체를 읽고 업체·조항·분류로 이어서 찾아볼 수 있습니다.")),
    ("findings/type/", N_("문서를 열면 지적 전체를 읽고 업체·조항·분류로 이어서 찾아볼 수 있습니다.")),
    ("findings/c/", N_("분류마다 실제 지적 문장과 근거 조항, 원문 문서를 함께 볼 수 있습니다.")),
    ("glossary/", N_("GMP 실무 용어를 정의와 관련 조항, 실제 지적 문장으로 풀어 둔 용어사전입니다.")),
    ("inspection-notes/", N_("무균·데이터 신뢰성·일탈 조사처럼 실사에서 반복되는 주제별로 정리했습니다.")),
    ("briefs/", N_("FDA 483·경고서한, 식약처 처분·실사, 회수 소식을 카드로 정리한 주간 규제뉴스입니다.")),
    ("library/", N_("규제기관별 조항 원문과 지침·공식 문서를 원문 링크와 함께 모았습니다.")),
    ("clauses/", N_("조항마다 공식 원문 링크와 그 조항을 인용한 실사 지적을 함께 둡니다.")),
    ("", N_("GRM 은 규제기관이 공개한 실사 지적을 한국어로 정리해 매주 갱신합니다.")),
)


_DESC_TAIL_NOUNS: dict[str, str] = {
    "glossary/": N_("용어사전"),
    "briefs/": N_("주간 규제뉴스"),
    "library/": N_("규정·조항"),
}

def extend_short_description(desc: str, site_path: str, lang: str,
                             tr: "Translator | None" = None) -> str:
    """짧은 설명에 묶음 한 문장을 덧붙인다. 비어 있으면(404·관리 화면 등) 그대로 둔다."""
    desc = (desc or "").strip()
    floor = DESC_MIN_CHARS.get(lang, DESC_MIN_CHARS["en"])
    if not desc or len(desc) >= floor:
        return desc
    if tr is None:
        tr = _DESC_TR.get(lang) or _DESC_TR.setdefault(
            lang, _KO if lang == DEFAULT_LANG else Translator(lang))
    path = site_path[len("en/"):] if site_path.startswith("en/") else site_path
    # 묶음 문장 → 그래도 짧으면 사이트 한 문장(맨 끝 항목). 같은 문장은 두 번 붙이지 않는다.
    for pre, t in [next((x for x in _DESC_TAILS if path.startswith(x[0]))), _DESC_TAILS[-1]]:
        tail = tr(t)
        if len(desc) >= floor or tail in desc:
            continue
        noun = _DESC_TAIL_NOUNS.get(pre)
        if noun and tr(noun).casefold() in desc.casefold():
            continue
        sep = "" if desc.endswith((".", "다", "。")) else "."
        desc = f"{desc}{sep} {tail}"
    return desc


def _abs_url(rel_path: str = "") -> str:
    """SITE_BASE_URL + 경로 → 절대 canonical(트레일링 슬래시 디렉터리형). 랜딩=베이스/."""
    return f"{SITE_BASE_URL}/{rel_path}"


def _brief_description(brief_meta: dict[str, Any], tr: Translator = _KO,
                       lang: str = DEFAULT_LANG) -> str:
    """브리프 description = tldr[0] 있으면 사용, 없으면 날짜 파생 한 줄(결정론)."""
    tldr = _brief_tldr(brief_meta, lang)
    if tldr:
        return tldr[0]
    return tr("{date} 글로벌·국내 제약 GMP·품질 규제 소식.",
              date=title_dateform(brief_meta.get("publish_date", ""), tr))


def organization_node(base_url: str = SITE_BASE_URL, description: str = "",
                      with_context: bool = False, full: bool = True,
                      email: "str | None" = None) -> dict[str, Any]:
    """사이트 운영 주체(Organization) 노드의 **단일 정본** — 홈·소개·브리프가 전부 이 함수를 쓴다.

    [신뢰 신호 2026-12-11] 이름·URL·로고·연락처가 페이지마다 따로 적히면 한 곳만 고쳐도
    구조화 데이터끼리 어긋난다. 그래서 값은 여기서만 만든다. `@id` 를 달아 다른 노드가
    `{"@id": …}` 로 같은 기관을 가리킬 수 있게 한다.

    ★사실만 싣는다: 상호(SITE_NAME)·사이트 URL·파비콘 로고·연락 이메일(contact.json — 푸터와
    소개 페이지가 이미 공개하는 그 값). 법인명·대표자·주소·sameAs·평점·인증은 저장소 어디에도
    권위 있는 값이 없어 **넣지 않는다**(지어내지 않는다). `full=False` 면 참조용 최소형
    (@type·@id·name·url) — 브리프 publisher/author 가 쓴다.
    """
    node: dict[str, Any] = {}
    if with_context:
        node["@context"] = "https://schema.org"
    node["@type"] = "Organization"
    node["@id"] = f"{base_url}/#organization"
    node["name"] = SITE_NAME
    node["url"] = base_url
    if not full:
        return node
    if description:
        node["description"] = description
    node["logo"] = f"{base_url}/assets/favicon-512.png"
    mail = (load_contact().get("email") or "") if email is None else email
    if mail:
        node["contactPoint"] = {"@type": "ContactPoint", "contactType": "customer support",
                                "email": mail}
    return node


def build_about_json_ld(page_title: str, base_url: str = SITE_BASE_URL, tr: Translator = _KO,
                        lang: str = DEFAULT_LANG) -> str:
    """/about/ JSON-LD — Organization(정본 노드) + AboutPage(그 기관을 가리킨다).

    직렬화 계약은 build_json_ld 와 같다('<' → \\u003c). 새 문구를 짓지 않는다 —
    AboutPage.name 은 그 페이지 <title> 과 같은 값이다.
    """
    prefix = LANG_PREFIXES[lang]
    nodes = [
        organization_node(base_url, description=tr(SITE_DESCRIPTION), with_context=True),
        {"@context": "https://schema.org", "@type": "AboutPage", "name": page_title,
         "url": f"{base_url}/{prefix}about/", "inLanguage": lang,
         "about": {"@id": f"{base_url}/#organization"}},
    ]
    return json.dumps(nodes, ensure_ascii=False, indent=1).replace("<", "\\u003c")


def build_json_ld(base_url: str = SITE_BASE_URL, tr: Translator = _KO,
                  lang: str = DEFAULT_LANG) -> str:
    """랜딩 JSON-LD(Organization + WebSite) — 정적·결정론. <script> 임베드 안전 직렬화.

    값은 전부 렌더 보유 정적 카피 + base_url(무변형). '<' 만 \\u003c 로 치환해 </script>
    조기종료(브레이크아웃)를 원천 차단(데이터엔 '<' 부재 — 방어선). dict 삽입순 보존.

    ★[다국어 2026-09-04] `inLanguage` 와 설명이 **한국어로 박혀 있었다**. 영어 홈이
      "이 페이지는 한국어"라고 스스로 선언하면, 영어판을 만든 이유(영어 검색에 잡히는
      것) 자체가 무너진다 — 화면은 영어인데 기계가 읽는 선언만 한국어인, 가장 찾기
      어려운 종류의 거짓 신호다. `WebSite.url` 도 언어판 루트를 가리켜야 한다(그래야
      두 노드가 서로 다른 판을 말한다). `Organization.url` 은 그대로 사이트 루트다 —
      기관은 하나이고 언어판이 여럿인 것이지, 기관이 둘인 게 아니다.
    """
    # 한국어는 종전 값 그대로(끝 "/" 없음) — 골든 바이트를 흔들지 않는다.
    site_url = base_url if lang == DEFAULT_LANG else f"{base_url}/{LANG_PREFIXES[lang]}"
    desc = tr(SITE_DESCRIPTION)
    nodes = [
        organization_node(base_url, description=desc, with_context=True),
        {"@context": "https://schema.org", "@type": "WebSite",
         "name": SITE_NAME, "url": site_url, "description": desc,
         "inLanguage": lang},
    ]
    return json.dumps(nodes, ensure_ascii=False, indent=1).replace("<", "\\u003c")


def build_breadcrumb_json_ld(trail: "list[tuple[str, str]]",
                             base_url: str = SITE_BASE_URL,
                             lang: str = DEFAULT_LANG) -> str:
    """schema.org BreadcrumbList — 검색 결과의 **URL 자리**를 읽을 수 있는 경로로 바꾼다.

    [B2 2026-08-27] 문서·업체·모음 약 4천 장은 구조화 데이터가 하나도 없었고, 그래서
    검색 결과에 `grm-solutions.com/findings/doc/hc-insp-89240/` 같은 **날 슬러그**가
    그대로 노출됐다(우리 슬러그는 기관 원문 id 라 사람이 읽을 수 없다). 화면에는 이미
    빵부스러기가 있는데 마크업만 없었다 — 제목을 흔들지 않고 SERP 표시를 고치는 자리다.

    ★구글 요건: 마크업은 **화면에 보이는 빵부스러기와 같은 순서·같은 이름**이어야 한다.
    그래서 이 함수는 문자열을 지어내지 않고 템플릿이 그리는 것과 같은 trail 을 받는다.
    마지막 항목은 현재 페이지라 `item` 을 붙이지 않는다(자기 자신 링크 금지 관례).

    trail 은 (이름, **언어 트리 루트** 기준 상대경로) 목록이고, 마지막 항목의 경로는 빈 문자열.
    `lang` 이 접두를 정한다(한국어 = 접두 없음 → 종전과 동일, 영어 = `/en/...`) — 화면의
    빵부스러기 링크가 `{{ rel_root }}` 로 같은 언어 트리 안에 머무는 것과 같은 규칙이다.
    build_json_ld 와 동일한 직렬화 계약('<' 치환으로 </script> 조기종료 차단).
    """
    prefix = LANG_PREFIXES[lang]
    items = []
    for i, (name, path) in enumerate(trail, start=1):
        node: dict[str, Any] = {"@type": "ListItem", "position": i, "name": name}
        if path:
            node["item"] = f"{base_url}/{prefix}{path.lstrip('/')}"
        items.append(node)
    return json.dumps({"@context": "https://schema.org",
                       "@type": "BreadcrumbList",
                       "itemListElement": items},
                      ensure_ascii=False, indent=1).replace("<", "\\u003c")


def build_clause_json_ld(crumbs: str, canonical: str, lang: str, clause: dict[str, Any],
                         doc: dict[str, Any], checked: "dict[str, Any] | None",
                         base_url: str = SITE_BASE_URL) -> str:
    """조항 원문 페이지의 구조화 데이터 — 빵부스러기 + WebPage.

    ★화면에 보이는 값만 싣는다: 조항 이름·공식 제목·공식 원문 주소·발행 기관·원문 대조일.
    대조일(lastReviewed)은 화면의 '공식 원문과 대조' 줄과 같은 기록이다. 기록이 없거나 그 뒤 원문이
    바뀐 것이 확인된 문서에는 싣지 않는다(빌드 날짜로 채우지 않는다)."""
    page: dict[str, Any] = {"@type": "WebPage", "@id": canonical, "url": canonical,
                            "name": clause["code"], "inLanguage": lang}
    if clause.get("title"):
        page["alternateName"] = clause["title"]
    if checked and checked.get("date") and not checked.get("changed"):
        page["lastReviewed"] = checked["date"]
    page["isBasedOn"] = {"@type": "CreativeWork", "name": doc["code"], "url": clause["url"],
                         "publisher": {"@type": "Organization", "name": doc["source"]["publisher"]}}
    page["publisher"] = organization_node(base_url, full=False)
    trail = json.loads(crumbs)
    trail.pop("@context", None)
    return json.dumps({"@context": "https://schema.org", "@graph": [trail, page]},
                      ensure_ascii=False, indent=1).replace("<", "\\u003c")


def build_brief_article_json_ld(headline: str, canonical: str, publish_date: str,
                                base_url: str = SITE_BASE_URL,
                                lang: str = DEFAULT_LANG) -> str:
    """브리프 페이지 NewsArticle JSON-LD(S-05 2026-09-23) — 검색결과 리치 리절트용.

    값은 전부 **그 페이지가 이미 쓰는 값의 재사용**이다 — `headline` 은 호출부가 넘기는
    `page_title`(<title>/og:title 과 같은 문자열)이고 `mainEntityOfPage` 는 그 페이지의
    canonical(<link rel=canonical> 과 같은 값)이다. 여기서 새 문구를 짓지 않는다(사실/URL
    무변형 원칙과 동형).

    `publisher`/`author` 는 랜딩 Organization(build_json_ld)과 같은 name·url 을 그대로
    반복한다 — 브리프 페이지는 랜딩과 달리 별도 Organization/WebSite 블록을 내지 않으므로
    `@id` 로 참조할 기존 노드가 없다(있었다면 `{"@id": …}` 로 가리켰을 자리). `image` 는
    전 페이지 공용 og:image(env.globals["og_image"] 와 동일 산식)를 그대로 쓴다 — 브리프
    페이지도 이미 그 메타 태그를 갖고 있으므로 "og:image 가 있을 때만 image 를 낸다"는
    조건을 항상 만족한다.

    build_json_ld·build_breadcrumb_json_ld 와 동일 직렬화 계약('<' → \\u003c, </script>
    조기종료 차단). 정적 입력만 쓴다(now() 없음 — publish_date 는 브리프 데이터의 값).
    """
    node = {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": headline,
        "datePublished": publish_date,
        "dateModified": publish_date,
        "inLanguage": lang,
        "mainEntityOfPage": canonical,
        "image": f"{base_url}/assets/og-image.png",
        "publisher": organization_node(base_url, full=False),
        "author": organization_node(base_url, full=False),
    }
    return json.dumps(node, ensure_ascii=False, indent=1).replace("<", "\\u003c")


def build_site_webmanifest() -> str:
    """site.webmanifest — 정적·결정론(PWA 아이콘 메타). dict 삽입순 보존."""
    manifest = {
        "name": SITE_NAME,
        "short_name": "GRM",
        "icons": [
            {"src": "/assets/favicon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/assets/favicon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
        "theme_color": "#C2603F",
        "background_color": "#FAF9F5",
        "display": "standalone",
    }
    return json.dumps(manifest, ensure_ascii=False, indent=1) + "\n"


# ── 렌더 ─────────────────────────────────────────────────────────────────────
def _js_single_quoted(value) -> str:
    """작은따옴표 JS 문자열 리터럴 안에 번역문을 넣을 때의 이스케이프.
    번역문(It's 등)의 어포스트로피가 문자열을 닫아 스크립트 전체가 죽는 것을 막는다. 한글은 그대로 둔다."""
    from markupsafe import Markup
    t = str(value).replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
    return Markup(t.replace("</", "<\\/"))


def _clause_side_list() -> "Callable[[dict[str, Any], str, str], Markup]":
    """조항 페이지 왼쪽 목차의 `<li>` 들(clause_text.html 이 부른다).

    목차는 같은 문서의 모든 조항 페이지에 되풀이되고 다른 것은 현재 조항 표시뿐이다. 페이지마다 새로 그리면
    조항 수의 제곱으로 늘어 작은 시험용 사이트 빌드 시간의 절반을 썼다. 항목을 한 번만 만들고 현재 조항만 바꾼다."""
    memo: "dict[tuple[int, str], tuple[Any, list[str], dict[str, list[int]]]]" = {}

    def side(doc: "dict[str, Any]", current: str, rel_root: str) -> Markup:
        key = (id(doc), rel_root)
        got = memo.get(key)
        if got is None or got[0] is not doc:
            items: list[str] = []
            at: dict[str, list[int]] = {}
            lang_attr = _escape(doc["source"]["lang"])
            for c in doc["clauses"]:
                if not c.get("href"):
                    continue
                at.setdefault(c["href"], []).append(len(items))
                title = (f'<span lang="{lang_attr}">{_escape(c["title"])}</span>'
                         if c["title"] != c["number"] else "")
                items.append(f'        <li class="d{_escape(c["depth"])}"><a href="{_escape(rel_root)}{_escape(c["href"])}">'
                             f'<small>{_escape(c["number"])}</small>{title}</a></li>')
            got = memo[key] = (doc, items, at)
        _, items, at = got
        if current in at:
            items = list(items)
            for i in at[current]:
                items[i] = items[i].replace('"><small>', '" aria-current="page"><small>', 1)
        return Markup("".join(items))

    return side


def _make_env(lang: str = DEFAULT_LANG,
              translator: "Translator | None" = None) -> Environment:
    env = Environment(
        loader=FileSystemLoader([str(TEMPLATES_DIR), str(PARTIALS_PARENT)]),
        autoescape=select_autoescape(default=True, default_for_string=True),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        auto_reload=False,   # 한 빌드 안에서 템플릿은 안 바뀐다 — 페이지마다 파일 시각을 다시 묻지 않는다
    )
    # [상세 가독성 2026-07-27] 표현층 전용 필터 — 데이터는 verbatim, 렌더만 분해한다.
    env.filters["js_sq"] = _js_single_quoted
    env.filters["detail_blocks"] = split_detail_blocks
    env.filters["gmp_operations"] = split_gmp_operations
    # [별표 11 7.6 2026-12-23] 이전 판 본문을 '조항 원문' 상자와 같은 행(항 번호·들여쓰기)으로 — partials/clause_pending.html
    env.filters["clause_rows"] = clause_para_rows
    # [다국어 2단계] 템플릿 전역 `_("…")` — 문구 사전. 한국어는 항등(Markup 으로 그대로),
    # 영어는 카탈로그 결손 시 즉시 실패. 슬롯 `{name}` 값은 escape 된다.
    tr = translator or Translator(lang)
    env.globals["_"] = tr.template_gettext()
    env.globals["mfds_grades"] = frozenset(_MFDS_SEV)
    # [구독 권유 정리 2026-11-26] 구독 칸·하단 밴드·팝업이 말하는 기관 목록은 여기 한 곳에서만
    # 정한다. 곳마다 따로 적다가 "FDA·EU·영국·WHO·캐나다·식약처"·"FDA·EMA·PIC/S·식약처"·
    # "FDA·EU·식약처"가 한 화면에 섞였다. 템플릿은 {{ sub_agencies }}·{{ sub_agency_n }} 만 쓴다
    # (tests/test_subscribe_prompts.py 가 템플릿에 기관 목록을 손으로 적으면 실패한다).
    env.globals["sub_agencies"] = Markup(_escape(tr("FDA·EU·영국·WHO·캐나다·식약처")))
    env.globals["sub_agency_n"] = len(SUBSCRIBE_AGENCIES)
    # [조항 원문 대조일 2026-12-21] partials/clause_checked.html 이 부른다(기록 없으면 None → 줄 없음).
    env.globals["clause_checked"] = clause_check_status.lookup
    env.globals["clause_prev_edition"] = clause_prev_edition.lookup   # partials/clause_prev_edition.html
    env.globals["clause_side_list"] = _clause_side_list()
    return env


SUBSCRIBE_AGENCIES = ("FDA", "EU", "영국", "WHO", "캐나다", "식약처")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # 항상 LF/UTF-8 — OS 무관 결정론(Windows 의 \r\n 변환 차단).
    path.write_bytes(text.encode("utf-8"))


def _write_json(path: Path, obj: Any) -> None:
    """결정론 JSON 쓰기 — dict 삽입순서 보존(sort_keys 미사용), ensure_ascii=False,
    indent=1(레포 data 관례), 항상 LF/UTF-8 + 후행개행. 같은 입력 → byte 동일."""
    _write(path, json.dumps(obj, ensure_ascii=False, indent=1) + "\n")


def promo_more_annexes(cfg: "dict[str, Any]", per_line: int = 2) -> str:
    """홍보 카드의 '더 많은 부속서' 문자열 — 조항 페이지가 실제로 나오는 EU GMP 부속서 번호(탭에 이미
    있는 것 제외)를 숫자순으로 `·` 로 잇고 줄당 `per_line` 개씩 줄바꿈한다. 조항이 하나도 없으면 ''."""
    have: set[int] = set()
    for src in clause_text_page.load_sources():
        for c in src.get("clauses", []):
            if c.get("source") == "eu_gmp":
                m = re.fullmatch(r"annex(\d+)", str(c.get("doc", "")))
                if m:
                    have.add(int(m.group(1)))
    tabbed = {int(x["annex"]) for x in cfg.get("clauses", []) if str(x.get("annex", "")).isdigit()}
    nums = sorted(have - tabbed)
    rows = ["·".join(str(n) for n in nums[i:i + per_line]) for i in range(0, len(nums), per_line)]
    return "\n".join(rows)


def render_site(data_dir: Path = DATA_DIR, out_dir: Path = DIST_DIR,
                assets_dir: Path = ASSETS_DIR,
                render_doc_pages: bool = True,
                glance_file: "Path | None" = None) -> dict[str, Any]:
    """data_dir → out_dir 정적 사이트 빌드. 산출 메타(쓴 파일 목록) 반환.

    `render_doc_pages=False` 는 **테스트 전용 속도 스위치**다. 문서 단위 페이지는 3천 장이
    넘어 한 번 렌더에 ~27초가 드는데, 테스트 스위트는 사이트를 51번 다시 짓는다(= 23분).
    그래서 대부분의 테스트는 이 부분을 건너뛰고, **전용 테스트 클래스 하나만** 켠 채로 지어
    전수 검증한다(`WebFindingsDocPageTest`).

    ★기본값은 True 다 — 프로덕션 경로(CLI)는 아무것도 넘기지 않으므로 항상 렌더한다.
      기본값을 False 로 두면 배포가 조용히 sitemap 에만 있는 유령 URL 3천 개를 광고하게 된다.
    ★끄더라도 **sitemap 에는 문서 URL 을 그대로 넣는다** — sitemap 은 데이터에서 파생되지
      렌더 결과에서 파생되지 않으므로, 켜고 끄는 것이 골든을 흔들지 않는다(테스트가 보는
      sitemap 과 프로덕션 sitemap 이 같아야 대조가 의미 있다).
    """
    # [다국어 1·2단계] 이 빌드가 그리는 언어 트리와 그 언어의 번역기. 페이지 주소는 page()
    # 한 곳에서, 화면 문구는 tr()/템플릿 `_()` 한 곳에서 나온다. 영어 트리(3단계)는 이 둘을
    # 루프 변수로 바꾸는 것으로 얹는다.
    lang = DEFAULT_LANG
    tr = Translator(lang)
    env = _make_env(lang, tr)
    # 소유권 인증 메타(env-param) — 전 페이지 <head> 공통(미설정 시 미출력). 아래 전역들
    # (SITE_BASE_URL·NEWSLETTER_FORM_ACTION·*_SITE_VERIFICATION)은 import 시점에 os.environ
    # 에서 캡처된다. 여기서는 그 모듈 전역을 render_site() 호출 시점에 env.globals 로 주입 —
    # 테스트가 모듈 속성(render.SITE_BASE_URL 등)을 monkeypatch 하면 반영되지만 os.environ 을
    # 호출 시점에 재조회하진 않는다(monkeypatch 계약 = 모듈 속성 기준, os.environ 아님).
    env.globals["google_site_verification"] = GOOGLE_SITE_VERIFICATION
    env.globals["naver_site_verification"] = NAVER_SITE_VERIFICATION
    env.globals["og_image"] = f"{SITE_BASE_URL}/assets/og-image.png"
    env.globals["og_locale"] = LANG_OG_LOCALE[lang]
    # [소개 2026-09-06] 연락처(이메일) —푸터 법적 줄(전 페이지)과 소개 페이지가
    # 같은 값을 본다. 빈 값은 load_contact 가 걸러 내므로 템플릿의 {% if %} 가 링크를
    # 통째로 생략한다(죽은 링크 금지). 영어 env 는 아래 setdefault 복사로 같은 값을 받는다.
    env.globals["contact"] = load_contact()
    # [블로그 입구 2026-12-10] 푸터 '블로그' 링크(국문판만) — 주소는 NAVER_BLOG_HOME 한 곳.
    env.globals["naver_blog_home"] = NAVER_BLOG_HOME
    # RUM 비콘 게이트(base.html)의 프로덕션 호스트 허용목록 — SITE_BASE_URL 파생(단일원천:
    # 커스텀 도메인 교체 시 SITE_BASE_URL 한 줄만 바꾸면 게이트도 따라온다).
    env.globals["site_host"] = SITE_BASE_URL.split("://", 1)[-1].split("/", 1)[0]
    # 구독 폼 action — 스킴 화이트리스트(_safe_url) 통과분만(비http(s) 오설정은 ""→폼 미출력
    # fail-safe). 빈 값이면 base.html 의 {% if %} 가 폼 블록 전체를 생략(골든 영향 0).
    env.globals["newsletter_form_action"] = _safe_url(NEWSLETTER_FORM_ACTION)
    # [구독 접수 창구 2026-12-08] 창구 주소가 있으면 모든 구독 칸이 이 주소를 본다(게이트·action 모두).
    env.globals["sub_api"] = _safe_url(NEWSLETTER_SUBSCRIBE_URL)
    env.globals["turnstile_site_key"] = TURNSTILE_SITE_KEY if env.globals["sub_api"] else ""
    if env.globals["sub_api"]:
        env.globals["newsletter_form_action"] = env.globals["sub_api"]
    env.globals["signup_path_fields"] = SIGNUP_PATH_FIELDS
    env.globals["member_nudge_status"] = MEMBER_NUDGE_STATUS
    # 용어사전 구역의 "구독하면 용어집 PDF" 제안과 실물 링크(이번 주 소식) — 한국어 리스트의
    # 확인 메일·도착 페이지(/welcome/)와 짝이라 한국어 환경에서만 켠다. 영어 환경은 아래에서 끈다.
    env.globals["sub_offer_glossary_pdf"] = True
    # [2026-12-22] 483 회신 점검 질문지 — 확인을 마친 화면의 받기 버튼. 국문 자료라 한국어 환경에서만 켠다.
    env.globals["sub_offer_checklist"] = True
    # 홈 밴드의 질문 수 — PDF 와 같은 자료에서 센다(손으로 적으면 질문을 더할 때 낡는다).
    env.globals["sub_checklist_n"] = sum(
        len(g["items"]) for g in json.loads((WEB_DIR / "data" / "reply_checklist.json").read_text(encoding="utf-8"))["groups"])
    # [구독 언어 선택 2026-10-18] 두 리스트 폼 주소를 양쪽 언어 환경이 모두 받는다 — 구독자가
    # 받을 메일 언어를 고르면 그 폼으로 보낸다. 기본 선택은 페이지 언어(아래 영어 환경에서 덮는다).
    env.globals["sub_action_ko"] = _safe_url(NEWSLETTER_FORM_ACTION)
    env.globals["sub_action_en"] = _safe_url(NEWSLETTER_FORM_ACTION_EN)
    if env.globals["sub_api"]:
        # 받을 메일 언어 선택(KO/EN)은 창구가 언어를 신청에 실어 받으므로 두 주소가 같다.
        env.globals["sub_action_ko"] = env.globals["sub_action_en"] = env.globals["sub_api"]
    env.globals["sub_lang_default"] = DEFAULT_LANG
    env.globals["lang_endonym"] = LANG_ENDONYM
    env.globals["sub_peek_findings"] = False
    # [구독 유입 2026-11-17] 영문 홈·지적사항 첫 화면의 줄형 구독 칸 — 영문 방문이 1위인데 첫 화면에
    # 구독 문이 없었다(대표 확정안). 한국어 홈은 종전대로(헤더 버튼·밴드).
    # [구독 칸 정비 2026-12-15] 한국어 목록 화면(지적사항·업체·조항 목록·월간 주제)도 켠다 — 지금까지 이 화면들은
    # 페이지 끝 하단 밴드뿐이었고 그 밴드 제출이 끊겼다. 같은 장치를 켜는 것이라 한 화면에 칸 하나 규칙은 그대로다.
    env.globals["sub_inline_lists"] = True
    # [구독 칸 정비 2026-12-15] 영어 구독 문안을 한 벌로(칸 종류·하단 밴드·팝업이 같은 제목·설명). 영어 환경에서만 켠다.
    env.globals["sub_one_copy"] = False
    # [구독 칸 정비 2026-12-15] 지적이 많은 문서·조항 원문에서 칸을 지적 3건 뒤로 당긴다(영문 483 문서는 본문이 매우 길다).
    # 영어 환경에서만 켠다 — 영어 문서 화면은 Bing·ChatGPT 로 곧장 들어오는 착지다.
    env.globals["sub_early_n"] = 0
    # 자산 캐시버스팅 — grm.css/archive.js content-hash 쿼리(재배포 시 stale CSS 방지·결정론).
    def _asset_ver(name: str) -> str:
        p = assets_dir / name
        return hashlib.sha1(p.read_bytes()).hexdigest()[:8] if p.is_file() else "0"
    env.globals["css_ver"] = _asset_ver("grm.css")
    env.globals["archivejs_ver"] = _asset_ver("archive.js")
    env.globals["findingsjs_ver"] = _asset_ver("findings.js")
    env.globals["trendsjs_ver"] = _asset_ver("trends.js")
    env.globals["firmjs_ver"] = _asset_ver("firm.js")
    env.globals["inspectorjs_ver"] = _asset_ver("inspector.js")
    env.globals["mfdsdocjs_ver"] = _asset_ver("mfds-doc-inspectors.js")
    env.globals["docdetailjs_ver"] = _asset_ver("doc-detail.js")
    env.globals["glossaryjs_ver"] = _asset_ver("glossary.js")
    env.globals["searchjs_ver"] = _asset_ver("search.js")
    env.globals["wordmatchjs_ver"] = _asset_ver("word-match.js")
    env.globals["quizjs_ver"] = _asset_ver("quiz.js")
    env.globals["growthjs_ver"] = _asset_ver("growth.js")
    env.globals["petcss_ver"] = _asset_ver("pet.css")
    env.globals["petjs_ver"] = _asset_ver("pet.js")
    env.globals["sitepopupjs_ver"] = _asset_ver("site-popup.js")
    env.globals["sitepromojs_ver"] = _asset_ver("site-promo.js")
    env.globals["popularjs_ver"] = _asset_ver("popular.js")
    # 반응 계층 공개 설정 주입 — url 이 https(_safe_url 통과)이고 anon key 가 있을 때만 활성.
    # 미설정이면 base.html/card.html 의 {% if reactions_enabled %} 가 반응 블록 전체 생략.
    _supa_url = _safe_url(SUPABASE_URL)
    env.globals["reactions_enabled"] = reactions_enabled()
    env.globals["admin_enabled"] = env.globals["reactions_enabled"]
    env.globals["search_log_enabled"] = SEARCH_LOG_ENABLED
    member_files = member_company_files()
    env.globals["member_assets"] = [
        (n, hashlib.sha1((MEMBER_DIR / n).read_bytes()).hexdigest()[:8]) for n in member_files]
    env.globals["nav_me_label"] = "마이페이지" if member_files else ""
    # [회원 기능 알리기 2026-12-30] 배너와 푸터 링크가 모두 이 값을 본다 — 꺼진 빌드에는 둘 다 없다.
    env.globals["member_intro"] = member_intro.view(lang) if member_files else None
    env.globals["member_home_js"] = (member_intro.HOME_JS, hashlib.sha1(
        (MEMBER_DIR / member_intro.HOME_JS).read_bytes()).hexdigest()[:8]) if member_files else None
    env.globals["supabase_url"] = _supa_url
    env.globals["supabase_anon_key"] = SUPABASE_ANON_KEY
    env.globals["reactionsjs_ver"] = _asset_ver("reactions.js")
    env.globals["growthsyncjs_ver"] = _asset_ver("growth-sync.js")
    env.globals["feedbackjs_ver"] = _asset_ver("feedback.js")
    env.globals["adminjs_ver"] = _asset_ver("admin.js")
    env.globals["adminopsjs_ver"] = _asset_ver("admin-ops.js")
    briefs = load_briefs(data_dir)
    if not briefs:
        raise SystemExit(f"입력 브리프 없음: {data_dir}")

    issue_no_by_date = assign_issue_numbers(briefs)
    latest_slug = max(b["brief"].get("publish_date", "") for b in briefs)
    latest_brief = next(b for b in briefs if b["brief"].get("publish_date", "") == latest_slug)
    latest_issue_no = issue_no_by_date[latest_slug]

    written: list[str] = []
    # [구글 품질 1단계 2026-11-19] 구글에서만 뺄 페이지의 사이트 경로(접두 포함 — sitemap 줄과 같은 꼴).
    # 페이지의 googlebot noindex 와 **같은 판정 함수**에서 채운다 — 둘이 갈라지면 구글에 "색인하지 말라"와
    # "색인해 달라"를 동시에 보낸다(11-09 #1429 가 그랬다). 데이터에서 파생하므로 렌더 스위치와 무관하다.
    # sitemap.xml(구글이 읽는 것)은 이 집합을 빼고, sitemap-full.xml(IndexNow 용)은 전부 싣는다.
    google_noindex_paths: set[str] = set()
    # 짝 선언(hreflang)이 남아 있지 않다고 쓸 때 확인한 페이지 — 끝에서 다시 열지 않는다.
    hreflang_settled: set[str] = set()
    clause_page_terms: dict[str, set[str]] = {}   # 조항 페이지 파일 → 그 페이지가 링크한 용어 id (쓸 때 뽑는다)

    # [다국어 3단계] 영어 트리에 실제로 있는 경로 — nav·푸터·언어 전환·hreflang·sitemap 이
    # 전부 이 하나를 본다. 자료실 카탈로그가 섞이므로 **카탈로그 로드 직후** 확정된다
    # (아래 `en_paths = en_tree_paths(catalogs)`). 첫 렌더(랜딩)는 그 뒤라 항상 채워져 있고,
    # 어긋나면 `WebEnTreeTest.test_emitted_en_paths_match_the_declared_set` 이 잡는다.
    en_paths: set[str] = set()
    # 영어 피드가 실제로 나오는가 — `en_brief_slugs` 확정 직후 채워진다(en_paths 와 같은
    # 관례: 클로저는 호출 시점의 값을 읽는다). 영어 피드가 없으면 영어 페이지는 피드
    # 링크를 아예 걸지 않는다 — 한국어 피드를 자기 대체본이라고 말하지 않기 위해서다.
    en_feed = False

    # 페이지 주소는 전부 page() 한 곳에서 나온다 — 렌더 호출마다 rel_root·출력 경로·
    # canonical 을 손으로 적지 않는다(PagePath). 언어 트리마다 같은 헬퍼를 다시 만든다
    # (사본이 아니라 같은 공장에서 나온다 — ko/en 이 갈라질 자리가 없다).
    def _make_tree(tree_lang: str, tree_env: Environment):
        def page(path: str) -> PagePath:
            return PagePath(path, tree_lang)

        def render_page(template: str, pp: PagePath, **ctx: Any) -> str:
            """템플릿 1장 렌더 — 주소 파생값(rel_root·asset_root·lang·canonical)·언어 대체
            링크·latest_slug 를 여기서 한 번만 주입한다. ctx 가 같은 키를 주면 그쪽이
            이긴다(404·admin 처럼 canonical 을 비우는 페이지)."""
            # hreflang·언어 전환은 **양쪽에 실제로 있는 페이지만** 짝짓는다 — 없는 페이지로
            # 보내는 링크는 무링크보다 나쁘다(저장소 규율). 짝이 없으면 빈 목록이라
            # base.html 의 {% if %} 가 태그·버튼을 통째로 생략한다.
            # `href` = 절대 URL(hreflang 태그의 요건). `rel_href` = 이 페이지에서 그리로 가는
            # **상대경로** — 화면 링크는 상대경로여야 한다(README 불변식 #4 호스트 무관).
            # 절대 URL 로 걸면 도달성 BFS 가 못 따라가 영어 트리가 고립된 섬이 된다.
            alts = ([{"lang": lg, "href": PagePath(pp.path, lg).canonical,
                      "rel_href": pp.asset_root + PagePath(pp.path, lg).site_path
                      + "index.html",
                      "label": LANG_ENDONYM[lg], "current": lg == tree_lang}
                     for lg in SUPPORTED_LANGS]
                    if pp.path in en_paths else [])
            if ctx.get("description"):
                ctx["description"] = extend_short_description(
                    str(ctx["description"]), pp.site_path, pp.lang)
            return tree_env.get_template(template).render({
                "rel_root": pp.rel_root, "asset_root": pp.asset_root, "lang": pp.lang,
                "canonical": pp.canonical, "latest_slug": latest_slug,
                "alternates": alts, "en_paths": en_paths,
                # 자기 언어의 피드만 가리킨다. 영어 피드가 없으면 빈 문자열 —
                # 한국어 피드를 영어 페이지의 대체본이라고 말하지 않는다.
                "rss_href": ("/rss.xml" if pp.lang == DEFAULT_LANG
                             else ("/en/rss.xml" if en_feed else "")),
                # 헤더 전환 버튼이 쓸 "다른 언어" 하나(짝이 없으면 None → 버튼 미출력).
                "alt_other": next((a for a in alts if not a["current"]), None),
                **ctx,
            })

        def emit(template: str, pp: PagePath, **ctx: Any) -> None:
            """페이지 1장 = 렌더 + 쓰기 + 산출 목록. 출력 경로와 `written` 항목이 같은
            주소에서 나오므로 둘이 어긋날 수 없다."""
            html = render_page(template, pp, **ctx)
            if pp.out_file == pp.site_path + "index.html":
                html = strip_hreflang_before_write(html, pp.site_path, google_noindex_paths, hreflang_settled)
            _write(out_dir / pp.out_file, html)
            written.append(pp.out_file)
            ids = glossary_clause_links.page_term_ids(pp.out_file, html)
            if ids is not None:
                clause_page_terms[pp.out_file] = ids

        return page, render_page, emit

    page, render_page, emit = _make_tree(lang, env)

    # 클린 빌드(이전 산출 제거 — 결정론).
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # assets 복사(byte-verbatim — CSS 디자인 동결본).
    dist_assets = out_dir / "assets"
    dist_assets.mkdir(parents=True, exist_ok=True)
    for af in sorted(assets_dir.glob("*")):
        if af.is_file():
            shutil.copyfile(af, dist_assets / af.name)
            written.append(f"assets/{af.name}")
    for _mf in [*member_files, member_intro.HOME_JS] if member_files else []:
        shutil.copyfile(MEMBER_DIR / _mf, dist_assets / _mf)
        written.append(f"assets/{_mf}")
    # [홍보 카드 2026-12-18] 탭 옆 '더 많은 부속서' 목록은 손으로 적지 않고, 빌드 시점에 실제로
    # 조항 페이지가 나오는 EU GMP 부속서에서 뽑아 dist 의 site-promo.json 에만 채운다(원본은 그대로).
    _promo = assets_dir / "site-promo.json"
    if _promo.is_file():
        _cfg = json.loads(_promo.read_text(encoding="utf-8"))
        _more = promo_more_annexes(_cfg)
        for _lg in ("ko", "en"):
            if "more" in (_cfg.get(_lg) or {}):
                _cfg[_lg]["more"] = _more
        (dist_assets / "site-promo.json").write_text(
            json.dumps(_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 파비콘(dist 루트) — 브라우저가 /favicon.ico·/favicon.svg 를 루트에서 자동 요청.
    # 원본은 assets/ 에 두고(위 루프로 assets/ 복사됨) 루트에도 동일 바이트 복사.
    for icon_name in ("favicon.ico", "favicon.svg"):
        shutil.copyfile(assets_dir / icon_name, out_dir / icon_name)
        written.append(icon_name)

    # PWA 매니페스트(dist 루트) — 정적·결정론.
    _write(out_dir / "site.webmanifest", build_site_webmanifest())
    written.append("site.webmanifest")

    # [다국어 3단계] 영어 화면 스크립트용 문구 사전 — `/en/` 페이지의 <head> 가 다른 스크립트
    # **앞에서** 이 파일을 defer 로 싣는다(문서 순서 = defer 실행 순서). 카탈로그 전량을
    # 싣는다: JS 가 쓰는 키만 골라 담으면 그 선별이 낡는 순간 영어 화면에 한국어가 조용히
    # 남는다(이 저장소가 반복해서 데인 '조용한 결손'). 여분 키는 조회 테이블의 무해한 무게다.
    _en_translator = Translator("en")
    _i18n_en_js = build_js_catalog(_en_translator.catalog, _en_translator.catalog)
    _write(dist_assets / "i18n-en.js", _i18n_en_js)
    written.append("assets/i18n-en.js")
    # 캐시버스팅은 **생성된 내용**에서 파생한다(assets_dir 에 원본이 없는 유일한 자산).
    env.globals["i18nenjs_ver"] = hashlib.sha1(
        _i18n_en_js.encode("utf-8")).hexdigest()[:8]

    # [다국어 3·4단계] 영어 트리 환경 — 여기서 만들어 두면 아래 페이지 루프가 언어마다
    # 한 번씩 돌 수 있다(`trees`). 자산 해시·인증 메타·반응 게이트는 한국어 환경과 공유하고
    # 문구 함수와 og:locale 만 갈아 끼운다.
    en_tr = _en_translator
    en_env = _make_env("en", en_tr)
    for _k, _v in env.globals.items():
        en_env.globals.setdefault(_k, _v)
    en_env.globals["_"] = en_tr.template_gettext()
    en_env.globals["member_assets"] = env.globals["member_assets"]
    en_env.globals["nav_me_label"] = "My page" if member_files else ""
    en_env.globals["member_intro"] = member_intro.view("en") if member_files else None
    en_env.globals["og_locale"] = LANG_OG_LOCALE["en"]
    # [영문 구독 2026-10-18] 영어 페이지는 영문 리스트 폼만 본다(비면 구독 문 없음). 영문 메일의
    # 주인공은 그 주 새 지적 기록이라 실물 링크도 지적사항 면으로 보낸다.
    en_env.globals["newsletter_form_action"] = (
        _safe_url(NEWSLETTER_SUBSCRIBE_URL) or _safe_url(NEWSLETTER_FORM_ACTION_EN))
    en_env.globals["sub_offer_glossary_pdf"] = False
    en_env.globals["sub_offer_checklist"] = False
    en_env.globals["sub_peek_findings"] = True
    en_env.globals["sub_inline_lists"] = True
    en_env.globals["sub_one_copy"] = True
    en_env.globals["sub_early_n"] = 3
    en_env.globals["sub_lang_default"] = "en"
    en_page, _en_render, en_emit = _make_tree("en", en_env)
    # (언어, page 팩토리, emit, 번역기) — 한국어가 **먼저**여야 산출 순서가 종전과 같다.
    trees: list[tuple[str, Any, Any, Translator]] = [
        (DEFAULT_LANG, page, emit, tr),
        ("en", en_page, en_emit, en_tr),
    ]

    # [자료실] 카탈로그 스냅샷 + 최근 변경 이력 — 랜딩 카드·자료실 허브·아카이브 스트립이
    # 함께 쓰므로 세 렌더보다 먼저 한 번만 읽는다(같은 입력 → 같은 출력).
    catalogs = load_library(tr=tr)
    # [이용안내·주간 퀴즈] 정본은 **경로 집합을 정하기 전에** 읽는다 — 영어판을 낼 수
    # 있는지가 이 두 값에 달려 있고(en_tree_paths), 그 판단과 실제 렌더가 **같은 값**을
    # 봐야 "선언에는 있는데 페이지가 없다"가 생기지 않는다. 파일 읽기뿐이라 비용 0.
    guide_md = load_guide()
    guide_md_en = load_guide(GUIDE_EN_FILE)
    quiz_bank = load_quiz_bank()
    # [소개 2026-09-06] 같은 이유로 소개 본문도 여기서 읽는다(영문 정본 유무 = en 면 유무).
    about_md = load_guide(ABOUT_FILE)
    about_md_en = load_guide(ABOUT_EN_FILE)
    # [다국어 3단계] 영어 트리 경로 확정 — 여기부터 모든 렌더가 이 집합을 본다(위 선언 참조).
    en_paths = en_tree_paths(catalogs, guide_en=guide_md_en, quiz_en=quiz_bank,
                             about_en=about_md_en,
                             reactions_enabled=env.globals["reactions_enabled"])
    library_updates = load_library_updates(catalogs)
    # [다국어 2026-09-05] 영어 카탈로그·변경 이력 뷰는 **여기서 함께** 만든다. 자료실
    # 허브(트리 끝)뿐 아니라 아카이브·브리프 상세(트리 앞쪽)도 이 값을 쓰기 때문이다 —
    # 쓰는 자리마다 다시 읽으면 같은 파일을 두 번 파싱하고, 두 벌이 언젠가 갈라진다.
    en_catalogs = load_library(tr=en_tr)
    en_library_updates = load_library_updates(en_catalogs, lang="en")
    # [가이드라인→용어·조항 2026-12-17] 자료실 항목이 건 용어·조항 연결의 역방향 — 용어 카드·조항 문서 페이지가 싣는다.
    _gb_back = {DEFAULT_LANG: guideline_backlinks.invert(catalogs), "en": guideline_backlinks.invert(en_catalogs)}
    # [브리프 자료실 스트립] load_library_updates() 는 "최신 1건"만 보므로 브리프
    # 상세(과거 특정 주간)에는 못 쓴다 — 이력 전체를 한 번 더 확보해 브리프 루프에서
    # 각자의 window 로 걸러 쓴다(같은 파일을 두 번 파싱하지 않도록 여기서 한 번만 로드).
    lib_entries = load_library_update_entries()
    # 랜딩 자료실 카드용 집계 — **수치를 템플릿에 박지 않는다**. 카탈로그가 늘 때마다
    # 사람이 문구를 고쳐야 하면 반드시 낡는다(이용안내가 그렇게 낡았다 — 2026-07-25).
    library_summary = {
        "catalog_count": len(catalogs),
        "item_count": sum(v["count"] for v in catalogs),
    }

    # [검색 유입] findings 정본을 랜딩보다 먼저 읽는다 — 랜딩 '데이터 존' 섹션과 findings
    # 허브 셸이 같은 스냅샷(문서·지적 건수, 최근 공개 문서)을 쓰기 때문이다. 정적 표면으로
    # 가는 **유일한 진입 간선**(홈 BFS 도달 28/3,520 이던 고립을 메운 경로)도 이 데이터로
    # 렌더한다. 파일 로드일 뿐이라 렌더 비용이 아니다.
    facets = load_findings_facets()
    # 파일이 없으면 영어 모음 페이지가 0장이 된다 — 그건 의도된 상태다(생기면 저절로
    # 선다). 스키마가 어긋나면 로더가 실패한다 — 빈 페이지 수십 장을 내보내지 않는다.
    facets_en = restrict_facets_to_tree(load_findings_facets(FINDINGS_FACETS_EN_FILE), facets)
    docs_data = load_findings_docs()
    finding_order.attach(docs_data)
    ncr_labels = attach_ncr_notes(docs_data)
    # [회신 평가 2026-12-27 · 대표 승인] FDA 가 회신을 평가한 글을 문서 끝에 모은다. 어긋난 글은 평소처럼 지적으로 보인다.
    for _p in wl_reply_eval.attach(docs_data):
        print(f"::warning::회신 평가 명단 — {_p}", file=sys.stderr)
    # [회신 사례 2026-12-22] 인용문이 저장 원문과 한 글자라도 다르면 여기서 빌드가 멈춘다.
    response_cases = response_cases_page.load_checked(docs_data)
    reply_checklist = reply_page.load_checked(docs_data, response_cases)
    reply_topics = reply_page.load_topics(reply_checklist, docs_data, response_cases)
    reply_links = reply_page.finding_links(reply_checklist, response_cases)
    reply_card_data = reply_cards.load_checked(docs_data, reply_checklist, response_cases_page.load())
    env.globals["reply_links"] = en_env.globals["reply_links"] = reply_links
    # [조항 페이지] 조항 뷰는 **용어사전보다 먼저** 만든다 — 용어사전의 "관련 조항"이
    # 실제로 만들어진 조항 페이지에만 링크를 걸어야 하기 때문(없는 페이지로 보내는 링크는
    # 무링크보다 나쁘다). 커밋 정본 3종에서만 파생하므로 네트워크·순서 부담 0.
    # 용어사전 정본은 한 번만 읽어 조항 뷰와 용어사전 페이지가 **같은 값**을 본다(종전에는
    # 여기서 한 번, 아래 페이지에서 또 한 번 읽었다). 이용안내·퀴즈의 "용어사전으로 가는
    # 링크"도 이 값이 정한다 — 페이지가 서지 않으면 링크도 걸지 않는다.
    glossary_terms = load_glossary()
    # [2026-12-16] DB 조항 엣지(483 표준 관찰문 조항·캐나다 regulation)를 조항 집계에도 쓴다 — 문서 페이지의
    # 인용 조항과 같은 값을 한 번만 읽어 재사용한다(아래 문서 페이지 블록).
    findings_clauses_all = load_findings_clauses()
    clause_others = load_other_clause_findings()
    clause_views = build_clause_views(docs_data, load_cfr_catalog(), glossary_terms,
                                      clauses_by_doc=findings_clauses_all, other_findings=clause_others)
    clause_slugs = {c["slug"] for c in clause_views}
    # [FDA 지적 조항 화면] 커밋 집계본(web/data/fda_citations.json). 없으면 None → 화면 없음.
    citations_data = clause_citations.load_snapshot()
    # [다국어 2026-09-04] 영어판 조항 — **원문이 영어인 지적만** 다시 세어 만든다.
    # 문서 임계(CLAUSE_MIN_DOCUMENTS)를 그대로 다시 적용하므로 영어 모집단에서 얇아진
    # 조항은 페이지를 만들지 않는다(얇은 페이지는 색인에 해롭다 — 한국어판과 같은 규율).
    clause_views_en = build_clause_views(docs_data, load_cfr_catalog(), load_glossary(),
                                         lang="en", clauses_by_doc=findings_clauses_all,
                                         other_findings=clause_others)
    # [12-16] 문서 페이지 구글 제외(규칙 F·A2) 판정은 **본문 cfr_refs 로만 센 조항 페이지 집합**을 본다 —
    #   DB 엣지로 조항 페이지가 늘어난 것이 문서 페이지 색인 정책을 조용히 바꾸지 않게(#2247 과 같은 규율).
    clause_body_views_by_lang = {
        DEFAULT_LANG: build_clause_views(docs_data, load_cfr_catalog(), glossary_terms),
        "en": build_clause_views(docs_data, load_cfr_catalog(), load_glossary(), lang="en"),
    }
    doc_slugs: set[str] = {d["slug"] for d in (docs_data or {}).get("documents", [])}
    # [S-06 2026-09-23] 브리프 카드 → 문서 페이지 링크용 색인. 한 번만 짓고 브리프 루프의
    # 모든 카드(ko·en)가 재사용한다(build_doc_evidence_url_index 참조).
    doc_url_index = build_doc_evidence_url_index(docs_data)
    anatomy_slugs = build_doc_anatomy_slugs(docs_data)

    # ── [다국어 4단계 2026-09-04] 영어 트리에 실사 문서 표면을 더한다 ─────────────
    # 3단계는 조회 화면(런타임 RPC)만 영어로 냈다. 정적 문서 페이지는 그때 `findings_docs.json`
    # 에 원문이 없어 "영어 껍데기에 한국어 본문"이 될 수밖에 없었는데, 이제 `text_orig` 가
    # 들어와 그 조건이 풀렸다. **원문이 실제로 영어인 문서만** 낸다(doc_is_english).
    card_issue_index = build_card_issue_index(briefs)
    all_issue_slugs = {b["brief"].get("publish_date", "") for b in briefs} - {""}
    en_docs = [d for d in (docs_data or {}).get("documents", []) if doc_is_english(d)]
    en_doc_slugs = {d["slug"] for d in en_docs}
    # [업체 축 2026-12-16] 업체 페이지 — 그 업체의 **공개 문서 전부**(개별 페이지 문서 + 업체 기록 행).
    _firms = build_firm_pages((docs_data or {}).get("documents") or [],
                              (docs_data or {}).get("firm_records") or [], en_doc_slugs)

    # [다국어 5단계] 영문 브리프 — 서사 다섯과 tldr 이 전부 있는 호만. 오늘의 발행분에는
    # 그 슬롯이 없어 빈 집합이고, 다음 주 발행부터 Routine 이 채우면 저절로 채워진다.
    en_brief_slugs = {b["brief"].get("publish_date", "") for b in briefs
                      if brief_has_english(b)}
    en_brief_slugs.discard("")
    en_feed = bool(en_brief_slugs)
    if en_brief_slugs:
        en_paths |= {f"briefs/{s}/" for s in en_brief_slugs}
        en_paths.add("archive/")
    if en_docs:
        en_paths |= {f"findings/doc/{d['slug']}/" for d in en_docs}
        en_paths.add("findings/docs/")
        # 기관×연도 목록은 **영어로 낼 문서가 있는 묶음만** 만든다(빈 목록 금지).
        en_paths |= {f"findings/docs/{d['agency'].lower()}/{d['published_date'][:4]}/"
                     for d in en_docs}
        en_paths |= doc_type_tree_paths(en_docs)
    # [다국어 2026-09-04] 용어사전·조항 — **그리기 전에** 면 집합에 넣는다. 렌더 도중에
    # 넣으면 먼저 그려진 한국어 페이지가 짝을 몰라 hreflang·언어 전환이 한쪽에만 붙는다
    # (모음 페이지에서 같은 실수를 CI 가 잡았다).
    en_paths |= clause_tree_paths(clause_views_en)
    # [기준 조항 원문 2026-11-15] 커밋 정본(web/data/clauses/*.json)에서만 파생. 해외 기준(영어 원문)은
    # 두 트리가 같은 경로를 내고, 식약처 고시(국문 원문)는 국문 트리에만 싣는다 — 영문 뷰는 그 원천을 뺀
    # 같은 함수의 결과다. en_paths 는 영문 뷰만 본다(국문 전용 페이지는 hreflang 짝이 없다).
    _ct_sources = clause_text_page.load_sources()
    clause_text_view = clause_text_page.build(_ct_sources)
    clause_text_view_en = clause_text_page.build(clause_text_page.for_lang(_ct_sources, "en"))
    clause_text_views = {DEFAULT_LANG: clause_text_view, "en": clause_text_view_en}
    # [EU GMP 조항 2026-12-16] 장·부속서별 지적사례 — 커밋 정본(eu_gmp_findings.json) + 위 국문 원문 트리 뷰.
    #   한국어 트리에만 선다(영문 트리 조항 색인·sitemap·hreflang 과 무관).
    eu_clause_views = clause_eu_page.build_views(clause_eu_page.load(), clause_text_view)
    # [용어 페이지 보강 2026-12-11] 조항 원문의 '핵심 용어'·'같은 주제 지적'은 용어 페이지(아래 용어사전
    # 블록)가 거꾸로 읽는 재료이기도 하다 — 한 번만 계산해 조항 페이지와 용어 페이지가 같은 값을 본다.
    # 용어 페이지는 정본의 모든 용어에 서므로 id 집합은 정본 전체다(종전 glossary_term_ids 와 같다).
    _ct_extra = clause_text_extras(docs_data, clause_text_views, glossary_terms or [],
                                   [t["id"] for t in glossary_terms or []])
    # [규정·조항 2026-12-22] 색인(clauses/)은 내지 않는다 — /library/ 로 301. 문서 목차·조항 페이지만.
    en_paths |= clause_text_page.tree_paths(clause_text_view_en) - {clause_text_page.ROUTE}
    if citations_data:
        en_paths.add("findings/citations/")
    # [FDA 지적 조항 × 업체 전체 목록 2026-11-10] 스냅샷(web/data/fda_citation_firms.json)이 있고
    # 양 트리에 선다. 업체 링크는 문서 페이지 매칭이 있을 때만 붙는다(없으면 이름만).
    citation_firms_data = clause_firms_page.load_snapshot()
    if citation_firms_data:
        en_paths.add(citation_firms_page.ROUTE)
    en_paths |= glossary_tree_paths(load_glossary())
    # [지적 사례 화면] 정본(web/data/deficiency_examples.json)이 있을 때만 양 트리에 선언한다.
    example_data = example_page.load_examples()
    if example_data:
        en_paths.add(example_page.ROUTE)
    # [수입경보 2단계 2026-11-10] 전체 목록 화면 — 스냅샷(web/data/import_alerts.json)이 있을 때만
    # 양 트리에 선다. 없으면 페이지도 진입 링크도 없다(빌드는 계속).
    import_alerts_data = load_import_alerts(IMPORT_ALERTS_FILE)
    if import_alerts_data:
        en_paths.add(import_alerts_page.ROUTE)
    # [해외 지적 사례 전체 2026-11-10] PMDA·MHRA 지적 사례 전체(기관별 2장 + MHRA 조항 집계 1장) —
    # 스냅샷(web/data/deficiency_cases.json)이 있을 때만 양 트리에 선다. 조항·용어 페이지 블록과
    # 지적 사례 허브의 진입 줄은 템플릿이 env 전역 `intl_cases` 로 묻는다(emit 호출을 늘리지 않는다).
    deficiency_cases_data = deficiency_cases_page.load_snapshot(DEFICIENCY_CASES_FILE)
    en_paths.update(deficiency_cases_page.routes_present(deficiency_cases_data))
    _dc_labels: dict[str, tuple[str, str]] = {}
    if deficiency_cases_data:
        import grm_findings as _gf_dc
        _dc_labels = {c.code: (c.label_ko, c.label_en) for c in _gf_dc.FINDING_TAXONOMY}
        _dc_blocks = deficiency_cases_page.Blocks(deficiency_cases_data, _dc_labels,
                                                   load_glossary() or [])
        env.globals["intl_cases"] = _dc_blocks
        en_env.globals["intl_cases"] = _dc_blocks
    # [탭 3묶음 2026-11-11] `찾기 › 분류` 탭 — 트리마다 그 트리의 모음 정본에서 정한다.
    env.globals["fnd_facets_root"] = facets_root(facets)
    en_env.globals["fnd_facets_root"] = facets_root(facets_en)
    env.globals["fnd_facet_axes"] = facets_axes(facets)
    en_env.globals["fnd_facet_axes"] = facets_axes(facets_en)
    # [실사 대비 노트 2026-11-15] 노트(web/data/inspection_notes/*.json)가 있을 때만 양 트리에 선다
    # (목록 1 + 노트 N). 미리 지어 커밋한 파일을 그릴 뿐이다 — 빌드는 아무것도 부르지 않는다.
    inspection_notes = inspection_notes_page.load_notes()
    en_paths |= inspection_notes_page.routes_present(inspection_notes)
    # 용어 페이지의 '실사 대비 노트' 링크 블록 재료 — 트리마다 그 언어의 제목·첫 문장으로.
    env.globals["inspection_note_links"] = inspection_notes_page.glossary_links(
        inspection_notes, DEFAULT_LANG)
    en_env.globals["inspection_note_links"] = inspection_notes_page.glossary_links(
        inspection_notes, "en")
    # [월간 주제 모음 2026-12-11] 영어 **전용** 면 — 한국어 트리·en_paths(양 트리 짝 선언)에 넣지 않는다
    # (hreflang 짝이 없다). sitemap 은 facet_paths 로 영어 경로 그대로 올리고, 영어 '찾아보기'가 진입 줄을 건다.
    # 문서 링크는 영어 트리에 실제로 서는 문서 페이지(en_doc_slugs)만, 조항·관련 읽을거리 링크는 영어 조항 트리에 있는 것만.
    _mt_doc_slugs = {d["document_id"]: d["slug"] for d in en_docs}
    monthly_topic_views = monthly_topics_page.build_views(
        monthly_topics_page.load_snapshot(),
        doc_slugs=_mt_doc_slugs,
        clause_href=lambda key: clause_text_page.ref_href(clause_text_view_en, key),
        related_href=lambda label: clause_text_page.ref_href(clause_text_view_en, label),
        about_href="about/" if "about/" in en_paths else "",
        abs_url=lambda path: PagePath(path, "en").canonical,
    )
    # [조항 원문 → 월간 모음 링크 2026-12-11] 영어 조항 원문 페이지 주소 → 주제 색인 링크(주제 설정 표의 clause_links 선언).
    # 한국어 트리는 항상 빈 표 — 주제 면이 영어 전용이라 한국어 화면에서 갈 곳이 없다.
    monthly_topic_clause_links = {DEFAULT_LANG: {}, "en": monthly_topics_page.clause_links(
        monthly_topic_views, ref_href=lambda label: clause_text_page.ref_href(clause_text_view_en, label),
        page_hrefs=[c["href"] for _d, c in clause_text_page.pages(clause_text_view_en)])}
    env.globals["monthly_topic_links"] = []
    en_env.globals["monthly_topic_links"] = monthly_topics_page.browse_links(monthly_topic_views)
    # [최근 규제 소식 2026-11-10] 정본(web/data/news.json)이 있을 때만 양 트리에 선언한다.
    news_data = news_page.load_news()
    if news_data:
        en_paths.add(news_page.ROUTE)
    # ★모음(분류·국가·기관)도 여기서 넣는다 — 종전에는 그 트리를 그리기 직전(한참 아래)
    #   에 넣었는데, 그때는 이미 둘러보기 면이 그려진 뒤라 **영어 진입 카드가 자기
    #   트리에 난 면을 못 봤다**(실측: 영어 둘러보기 카드 1장 / 한국어 4장). 면 집합은
    #   "무엇을 그릴지"의 선언이므로 **어떤 렌더보다도 먼저** 확정한다.
    if facets_en:
        en_paths |= facet_tree_paths(facets_en)
    # [발견 허브 2026-08-26] 랜딩·findings 허브 공용 요약 — 수치를 템플릿에 박지 않는다
    # (자료실 카드와 같은 계약: 손으로 적은 수치는 반드시 낡는다). 데이터가 없으면 None
    # → 해당 섹션이 조용히 꺼진다(load_findings_facets 관례 동형).
    # ★[2026-09-06] 언어 트리마다 **그 트리의 정본**에서 뽑는다. 종전에는 영어 페이지에도
    #   한국어 스냅샷을 넘겨, 영문 `/findings/` 가 머리글에 24,895건이라고 적고 바로 아래
    #   목록은 22,886건(원문이 영어인 지적)을 보여줬다 — 같은 화면의 두 수가 서로 다른
    #   모집단을 세고 있었다. 영어 정본(`findings_facets_en.json`)은 이미 있고 영어
    #   둘러보기 축 카드가 그걸 쓰고 있었는데 **머리 숫자만** 한국어 파일을 봤다.
    # ★기준일(`measured_on`)을 함께 넘긴다. 이 수는 주 1회 재측정하는 **스냅샷**이라
    #   런타임 목록과 며칠씩 어긋나는데(실측 2026-09-06: 24,895 vs 24,956), 화면이 시점을
    #   안 밝히면 "같은 것을 세는데 값이 다르다"로 읽힌다. 값을 맞추는 게 아니라 언제
    #   기준인지를 적는다(자료실·둘러보기가 이미 쓰는 관례).
    def _zone_totals(data):
        if not data:
            return None
        return {
            "documents": f"{data['totals']['documents']:,}",
            "findings": f"{data['totals']['findings']:,}",
            "as_of": data.get("measured_on", ""),
        }

    findings_zone = _zone_totals(facets)
    findings_zone_en = _zone_totals(facets_en)

    # 랜딩.
    emit("landing.html", page(""),
        page_title="GRM · Global Regulatory Monitor",
        nav_active="home",
        description=tr(SITE_DESCRIPTION),
        json_ld=build_json_ld(tr=tr, lang=DEFAULT_LANG),
        cover=_cover_context(latest_brief, latest_issue_no, tr),
        library=library_summary,
        findings_zone=findings_zone,
        showcase=build_home_showcase(docs_data, facets, glossary_terms,
                                     load_glossary_cases(), tr, DEFAULT_LANG),
    )

    # 아카이브(최신호 desc 정렬).
    issues = sorted(
        (_issue_row(b, issue_no_by_date[b["brief"].get("publish_date", "")], latest_slug)
         for b in briefs),
        key=lambda r: r["date"], reverse=True,
    )
    # [다국어 5단계] 영문 아카이브 — **영어로 낸 호만** 싣는다(없는 페이지로 보내는 링크
    # 금지). 영문 브리프가 하나도 없으면 아카이브 자체를 만들지 않는다.
    if en_brief_slugs:
        # ★행을 **영어로 다시 만든다** — 한국어 행을 거르기만 하면 제목이 한국어 tldr[0]
        #   그대로 실린다(`_brief_title` 은 요약 첫 줄을 제목으로 쓴다).
        #   `latest`(이번 주 · LIVE)는 **전체 최신호** 기준 그대로다 — 영어로 낸 호 중
        #   가장 최근이라는 이유로 지난 호에 "이번 주" 배지를 달 수는 없다.
        en_issues = sorted(
            (_issue_row(b, issue_no_by_date[b["brief"].get("publish_date", "")],
                        latest_slug, en_tr, "en")
             for b in briefs
             if b["brief"].get("publish_date", "") in en_brief_slugs),
            key=lambda r: r["date"], reverse=True,
        )
        en_emit("archive.html", en_page("archive/"),
            page_title=en_tr("주간 브리프 아카이브 · GRM"),
            nav_active="board",
            description=en_tr(ARCHIVE_DESCRIPTION),
            issues=en_issues,
            news_link=bool(news_data),
            # [다국어 2026-09-05] 자료실 스트립은 **영어로도 성립한다** — 머리글·건수·
            # 링크 라벨은 전부 문구 사전을 타고, 제목은 카탈로그의 `title_en` 에서 온다.
            # 종전 주석("한국어 큐레이션 문구")은 실측과 다르다: 큐레이션한 문장은 없고
            # 데이터 조인뿐이다. 영문 제목이 없는 문서는 뷰가 개수로만 남긴다.
            lib_update=en_library_updates["compact"],
            # [2026-09-05] 이 화면의 검색은 영어 인덱스(= 영문으로 낼 수 있는 호의 카드
            # 전부)를 훑는다. 그 안에 한국 규제기관 문서의 업체·기관 실명이 섞여 있으면
            # 결과 제목에 한글이 그대로 뜬다 — 브리프 상세와 같은 상황이라 같은 방식으로
            # 밝힌다(이름은 옮기지 않는다: 옮기면 공식 기록에서 그 조직을 못 찾는다).
            # ★개수는 넘기지 않는다. 결과는 질의마다 달라지므로 "N건"은 화면과 어긋난다 —
            #   여기서 참인 것은 "그런 이름이 섞여 있다"는 사실뿐이다.
            ko_named_cards=any(
                _HANGUL_RE.search(c.get("headline_target") or "")
                for b in briefs if brief_has_english(b)
                for c in (b.get("cards") or []) if _is_renderable(c)),
        )

    emit("archive.html", page("archive/"),
        # [네이밍 2026-08-27] nav 탭·h1(주간 브리프 아카이브)과 정합 — 제목만 옛
        # 이름이면 검색 결과와 탭 사이에서 페이지 정체가 갈라진다.
        page_title=tr("주간 브리프 아카이브 · GRM"),
        nav_active="board",
        description=tr(ARCHIVE_DESCRIPTION),
        issues=issues,
        news_link=bool(news_data),
        lib_update=library_updates["compact"],
    )

    # facets/docs_data/doc_slugs 는 랜딩 직전에 이미 로드됐다(랜딩 '데이터 존' 섹션과
    # 공용). 모음 페이지의 사례가 문서 페이지로 이어지려면 "그 문서에 페이지가 있는가"
    # (doc_slugs)도 필요하다.

    # [검색엔진 인덱싱 2026-09-11] 검색 면(#fnd-results)의 정적 초안 — 최근 공개 문서
    # 24건(findings.js 의 DOCS_PER_PAGE=24 와 같은 수, 1페이지 분량). 이 면은 여태 서버가
    # 셸(로딩 상태)만 내고 findings.js 의 findings_search RPC 성공 이후에야 결과가 채워져,
    # 구글 캐시가 "불러오는 중…" 한 줄만 본 채 멈췄다(2026-09-03 실측 — 문서 단위 페이지
    # 3,310장은 전부 색인 가능한데 이 진입면만 없었다). 타이브레이크는 위 5건 미리보기
    # (slug)와 **다르게 document_id** 를 쓴다 — 두 계약이 다른 이유는 없지만 여기 지시가
    # 그렇게 못박았고, slug 도 document_id 파생값이라 실질적 순서 차이는 없다.
    # ★안정 정렬 2회로 혼합 방향(발행일 desc·문서id asc)을 구현한다: 오름차순으로
    # 먼저 정렬해 동률의 순서를 고정한 뒤, 발행일 내림차순으로 다시 정렬하면(Timsort는
    # 안정 정렬) 동일 발행일 안에서 앞선 정렬(문서id 오름차순)이 그대로 보존된다.
    def _findings_hub_static_docs(pool: "list[dict[str, Any]]", lang_: str,
                                  tr_: Translator) -> list[dict[str, Any]]:
        """검색 면 정적 목록(24건) — JS 이전에도 크롤러·무자바스크립트 방문자가 보는 실체.

        findings.js 의 render() 는 첫 성공 응답에서 `resultsEl.textContent = ""` 로
        #fnd-results 를 통째로 비운 뒤 다시 채운다(기존 계약 — 별도 수정 불요) — 이 목록은
        그 순간까지만 존재하는 **초기 콘텐츠**다. 실패 시(showState("error"))엔 아무도
        resultsEl 을 건드리지 않으므로 이 목록이 그대로 남는다.
        """
        ordered = sorted(pool, key=lambda x: x.get("document_id", ""))
        ordered = sorted(ordered, key=lambda x: x.get("published_date", ""), reverse=True)
        out: list[dict[str, Any]] = []
        for d in ordered[:24]:
            first = (d.get("findings") or [{}])[0]
            snippet = " ".join(finding_body(first, lang_).split())
            if len(snippet) > 160:
                snippet = snippet[:160].rstrip() + "…"
            agency = d.get("agency", "")
            raw_label = ((facets or {}).get("agency_labels") or {}).get(agency, agency)
            agency_label = tr_(raw_label) if raw_label != agency else agency
            out.append({
                "date": d.get("published_date", ""),
                # 공개일과 다를 때만 — 옛 실사가 최근 지적으로 읽히지 않게 두 날짜를 함께 적는다.
                "insp": (d.get("inspection_date") or "") if d.get("inspection_date") != d.get("published_date") else "",
                "src_label": doc_source_label(d) or agency_label,
                "firm": d.get("firm_name", ""),
                "slug": d.get("slug", ""),
                "cats": [tr_(c) for c in (d.get("categories") or [])],
                "snippet": snippet,
            })
        return out

    static_docs = (_findings_hub_static_docs(docs_data.get("documents", []), lang, tr)
                   if docs_data else [])
    en_static_docs = (_findings_hub_static_docs(en_docs, "en", en_tr) if en_docs else [])

    # 지적사항 검색(FIND-1 M3c) — 라이브 데이터(Supabase PostgREST)라 빌드시 목록을 고정할
    # 수 없다. 서버는 셸(로딩 상태)만 렌더 — env 미설정이면 findings.js 가 "준비 중" 안내로
    # 조용히 종료한다(cfg data 속성은 위 reactions_enabled 와 무관하게 항상 주입).
    # [2면 분리 2026-08-27] 발견 허브(#811)가 쌓은 세 섹션은 둘러보기 면으로 이동 —
    # 사용자 피드백("너무 많은 정보가 한 페이지에"). 이 면은 검색 도구 전용이다.
    emit("findings.html", page("findings/"),
        zone_totals=findings_zone,
        stated_labels={k: v[DEFAULT_LANG] for k, v in ncr_labels.items()},
        static_docs=static_docs,
        page_title=tr("지적사항 검색 · GRM"),
        nav_active="findings",
        description=tr(FINDINGS_DESCRIPTION),
        auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("지적 문장 검색"), None)],
    )

    # 트렌드 대시보드(FIND-1 F3b) — findings 와 동일 이유로 라이브 데이터는 빌드시 고정할
    # 수 없다(집계는 Supabase RPC findings_stats/findings_firm_stats 를 trends.js 가 직접
    # fetch). 서버는 셸(로딩 상태)만 렌더.
    # [1안 메뉴 정리 2026-11-10] 트렌드·실사 결과는 지적사항 존의 탭이다 — 상단 nav 의
    # '트렌드' 탭은 없앴고(nav_active="findings"), 면 전환은 partials/findings_seg.html
    # 하나가 맡는다(seg_active 가 활성 탭). 데이터 현황은 탭이 아니라 경향 줄 끝 링크다(seg_active="coverage").
    # 세 면 모두 trends.html 계열 셸이라 nav_active 는 동일하고, 셸의
    # cfg data-page 로 trends.js 가 "이 면이 그릴 수 있는 것"만 fetch 한다.
    emit("trends.html", page("findings/trends/"),
        auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("트렌드"), None)],
        page_title=tr("규제 지적사항 트렌드 · GRM"),
        nav_active="findings",
        seg_active="trends",
        description=tr(TRENDS_DESCRIPTION),
    )

    # 실사 결과(트렌드 존 2면) — 058/059 fda_inspection_stats() 전용. findings 계열과
    # **단위가 다르다**(실사 건 vs 지적 문장). 재편 전에는 지적사항 페이지에 얹혀 있어
    # "두 수치를 서로 나누지 마세요"라는 경고문이 필요했는데, 면을 가르면 그 경고가
    # 필요 없어진다 — 분모가 다른 것을 같은 페이지에 두지 않는 것이 이 재편의 핵심이다.
    emit("inspections.html", page("findings/inspections/"),
        auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("실사 결과"), None)],
        page_title=tr("FDA 실사 결과 · GRM"),
        nav_active="findings",
        seg_active="inspections",
        description=tr(INSPECTIONS_DESCRIPTION),
    )

    # 데이터 현황 — 소스 구성·연도별 공개량·연도별 구성비·수집량 상위 업체 +
    # (컨셉 재정의로 넘어온) 전 기간 누적 순위·해외vs미국. 전부 "규제가 어떻게 변하나"가
    # 아니라 **"우리가 무엇을 얼마나 모았나"**에 답하는 블록이다.
    # ★[컨셉 재정의 2026-08-26] **세그먼트에서 내렸다**(seg_active 를 넘기지 않는다) —
    #   이 면이 답하는 것은 사용자가 하려는 일이 아니라 우리가 신뢰를 얻으려는 일이라
    #   nav 여섯 탭 어느 job 에도 속하지 않는다. 라우트·sitemap·footer 도구 열은 그대로
    #   두고, 두 면의 꼬리 각주가 이 페이지를 연다(숫자를 의심하는 사람만 마주친다).
    emit("coverage.html", page("findings/coverage/"),
        auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("데이터 현황"), None)],
        page_title=tr("데이터 현황 · GRM"),
        nav_active="findings",
        seg_active="coverage",
        description=tr(COVERAGE_DESCRIPTION),
    )

    # 업체 프로파일(FIND-FIRM-ALIAS 웹 절반) — findings/trends 와 동일 이유로 라이브
    # 데이터는 빌드시 고정할 수 없다(013_findings_firm_key.sql 의 findings_firm_profile
    # RPC 를 firm.js 가 URL 파라미터(?key=)로 직접 fetch). 서버는 셸(로딩 상태)만 렌더.
    emit("firm.html", page("findings/firm/"),
        auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("업체"), None)],
        page_title=tr("업체 프로파일 · GRM"),
        nav_active="findings",
        description=tr(FIRM_DESCRIPTION),
        # [업체 축 2026-12-16] 정적 업체 페이지 색인 — 페이지를 실제로 쓰는 빌드에서만(고아 링크 금지).
        firm_index=(firm_index_view(_firms["firm_pages"], DEFAULT_LANG)
                    if render_doc_pages else []),
    )

    # 483 회신 점검 — 질문·인용·사례가 모두 커밋 자료라 빌드에서 다 그린다(네트워크 0).
    emit("reply_check.html", page(reply_page.ROUTE),
        auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("483 회신 점검"), None)],
        page_title=reply_topics["ui"][DEFAULT_LANG]["page_title"] if reply_topics else tr("483 회신 점검 · GRM"),
        nav_active="findings",
        description=tr(REPLY_DESCRIPTION),
        groups=reply_page.page_view(reply_checklist, docs_data, response_cases, DEFAULT_LANG),
        topics=reply_page.topics_view(reply_topics, reply_checklist, docs_data, response_cases, DEFAULT_LANG),
        ui=reply_topics["ui"][DEFAULT_LANG] if reply_topics else {},
    )

    # 실사관 프로파일(FDA 483 서명 실사관 집계, firm 프로파일의 미러링) — findings/firm 과
    # 동일 이유로 라이브 데이터는 빌드시 고정할 수 없다(findings_inspector_profile RPC 를
    # inspector.js 가 URL 파라미터(?key=)로 직접 fetch). 서버는 셸(로딩 상태)만 렌더.
    # ★sitemap 미등록(의도, firm 과 다름) — 실명이 적시된 개인 집계라 베이스 경로조차
    # 넣지 않는다. noindex 는 inspector.html 자체 <head> 오버라이드(meta_robots 블록)로
    # 배선하고, canonical 은 중복 URL 정리 목적으로 그대로 둔다.
    emit("inspector.html", page("findings/inspector/"),
        auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("실사관"), None)],
        page_title=tr("실사관 프로파일 · GRM"),
        nav_active="findings",
        description=tr(INSPECTOR_DESCRIPTION),
    )

    # 자료실(트랙 C) — findings/trends 와 달리 라이브 데이터가 아니라 커밋 스냅샷
    # (web/data/library/*.json)을 결정론 렌더한다(주간 발행 게이트와 무관한 독립 정적
    # 섹션). 데이터 파일이 없으면 해당 카탈로그·허브 항목을 조용히 건너뛴다.
    if catalogs:
        # [자료실·조항 원문 중복 2026-12-15] 21 CFR 은 /clauses/cfr21/ 에 조항 원문·국문 참고 번역이
        #   함께 있다. 자료실 카드가 그쪽으로 가게 해 같은 원문이 두 입구로 갈라지지 않게 한다.
        #   cfr.json 카탈로그와 그 페이지는 그대로 둔다(조항 페이지 조인 축·기존 주소).
        hub_catalogs = [{
            "href": ("library/index.html#us" if v["slug"] == "cfr" else f"library/{v['slug']}/index.html"),
            "title": v["title"],
            "count": v["count"],
            "unit": v["unit"],
            "blurb": v["blurb"],
            "latest_published": v["latest_published"],
            # ★날짜와 그 날짜의 **성격**은 함께 다녀야 한다. 여기서 날짜만 옮기면 허브는
            #   시행 예정일을 "최근 개정"이라 적고 카탈로그 페이지는 "시행 예정"이라 적어,
            #   같은 문서가 화면마다 달라진다(실측으로 한 번 그렇게 났다).
            "latest_is_future": v["latest_is_future"],
        } for v in catalogs]
        _lib = page("library/")
        emit("library.html", _lib,
            page_title=tr("규정·조항 · GRM"),
            reg=build_reg_view(catalogs, clause_text_view, tr, lang=DEFAULT_LANG,
                               top_cited=reg_top_cited(citations_data, clause_text_view, DEFAULT_LANG)),
            reg_links={"citations": bool(citations_data), "clause": bool(clause_views)},
            nav_active="library",
            description=tr(LIBRARY_DESCRIPTION),
            auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("규정·조항"), None)],
            json_ld=_lib.breadcrumb_json_ld([
                (tr("홈"), "/"), (tr("찾아보기"), "browse/"), (tr("규정·조항"), "")]),
            catalogs=hub_catalogs,
            lib_update=library_updates["latest"],
        )

    # 카탈로그 상세 — registry 전 항목을 공통 템플릿(library_catalog.html) 하나로 렌더.
    # 카탈로그 1개 추가 = 데이터 파일 + LIBRARY_REGISTRY 1항목(여기·템플릿 무수정).
    for v in catalogs:
        emit("library_catalog.html", page(f"library/{v['slug']}/"),
            page_title=tr("{title} · GRM", title=v["title"]),
            nav_active="library",
            description=v["desc"],
            lib=v,
        )

    # 이용 안내(트랙 C 2차 웨이브) — guide_content.md(정본)를 제한 md 서브셋으로 결정론
    # 렌더. 라이브 데이터가 아니라 커밋 콘텐츠라 골든으로 고정된다. 파일 부재 시 조용히 생략.
    # (정본 로드는 위 en_paths 확정 자리에서 이미 했다 — 같은 값을 두 번 읽지 않는다.)
    if guide_md:
        guide_title, guide_toc, guide_body = render_guide_html(guide_md)
        emit("guide.html", page("guide/"),
            page_title=tr("이용 안내 · GRM"),
            nav_active="guide",
            description=tr(GUIDE_DESCRIPTION),
            guide_title=guide_title,
            guide_toc=guide_toc,
            guide_body=guide_body,
            glossary_link=bool(glossary_terms),
        )

    # [소개 2026-09-06] 소개 페이지 — about_content.md(정본). 이용안내와 같은 관례(커밋
    # 콘텐츠·골든 고정·파일 부재 시 조용히 생략). nav 탭은 늘리지 않는다 — 진입은 전 페이지
    # 푸터 '서비스' 열의 '소개'다. 연락처(이메일)는 env.globals["contact"] 가 준다.
    if about_md:
        about_title, about_lead, about_sections = render_about_html(about_md)
        emit("about.html", page("about/"),
            page_title=tr("소개 · GRM"),
            nav_active="about",
            description=tr(ABOUT_DESCRIPTION),
            json_ld=build_about_json_ld(tr("소개 · GRM"), tr=tr, lang=DEFAULT_LANG),
            about_title=about_title,
            about_lead=about_lead,
            about_sections=about_sections,
        )

    # [법무] 개인정보처리방침·이용약관 — 한국어 트리에만. 가입 화면·푸터에서 링크한다.
    for _stem, _stem_en, _path in LEGAL_PAGES:
        _f = LEGAL_DIR / f"{_stem}.md"
        if _f.exists():
            _lt, _ll, _ls = render_about_html(_f.read_text(encoding="utf-8"))
            emit("legal.html", page(_path), page_title=_lt + " · GRM",
                 nav_active="about", description="", about_title=_lt,
                 about_lead=_ll, about_sections=_ls)

    # 용어사전(트랙 C 2차 웨이브) — glossary.json(정본)을 초성 색인 1페이지로 결정론 렌더.
    # 클라이언트 필터는 assets/glossary.js(신규·별도 asset). 파일 부재 시 조용히 생략.
    # nav_active="glossary"(8차 웨이브 A 2026-07-18 — nav 에 용어사전 전용 탭 신설).
    glossary_term_ids: list[str] = []
    # [용어→조항 2026-12-17] 용어 카드는 조항 페이지를 다 쓴 뒤에 쓴다(조항 페이지가 실제로 건 용어 링크의 역방향을
    # 싣기 때문). 여기서는 (쓰는 함수, 언어, 용어 id, 템플릿, 주소, 문맥)만 모아 두고 `_flush_glossary_terms` 가 쓴다.
    _gt_deferred: list[tuple[Any, str, str, str, Any, dict[str, Any]]] = []

    def _deferred_emit(fn: Any, lg: str) -> Any:
        def _emit(template: str, pp: Any, **ctx: Any) -> None:
            _gt_deferred.append((fn, lg, ctx["term"]["id"], template, pp, ctx))
        return _emit

    gt_emit = _deferred_emit(emit, DEFAULT_LANG)
    gt_en_emit = _deferred_emit(en_emit, "en")
    # [용어 저장] /me 가 읽는 용어 인덱스 — payload 는 뷰가 서는 여기서 만들고, 파일은
    # 검색 인덱스와 같은 자리에서 쓴다(자산 쓰기 관례를 한 곳에 모은다).
    glossary_index: "dict[str, Any] | None" = None
    glossary_index_en: "dict[str, Any] | None" = None
    # [전역 검색] '가장 가까운 답' 색인 재료 — 언어 트리별 용어 뷰·업체 페이지 뷰.
    lookup_glossary_views: "dict[str, Any]" = {}
    lookup_firm_pages: "dict[str, list[dict[str, Any]]]" = {}
    if glossary_terms:
        # B2: 관련 조항 라벨 → 공식 원문 URL — 자료실 커밋 카탈로그 재사용(신규 수집 0).
        # [C1] 용어→사례 링크: glossary_cases.json(정본, findings_search RPC 실측치).
        glossary_view = build_glossary_view(
            glossary_terms, _load_reg_ref_catalogs(), load_glossary_cases(),
            clause_slugs, clause_text_view=clause_text_view)
        emit("glossary.html", page("glossary/"),
            auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("용어사전"), None)],
            page_title=tr("규제 용어사전 · GRM"),
            nav_active="glossary",
            description=tr(GLOSSARY_DESCRIPTION),
            glossary=glossary_view,
        )
        glossary_index = build_glossary_index(glossary_view)
        lookup_glossary_views[DEFAULT_LANG] = glossary_view

        # ── [다국어 2026-09-04] 영어판 용어사전 ──────────────────────────────
        # 표제어(`term_en`)는 데이터에 이미 있었고, 설명 두 필드(`easy_en`·`detail_en`)를
        # 정본에 실어 본문이 영어로 성립하게 됐다. 색인은 **낱자 A–Z** 로 가른다 —
        # 한국어판의 라틴 버킷(A–Z 한 덩어리)을 그대로 쓰면 242개가 한 칸에 들어간다.
        # ★영문 사례는 전체 코퍼스 정본을 절대 재사용하지 않는다. `term_en` 후보를 실제
        #   `p_orig_lang=en` RPC로 확인해 다시 센 별도 정본만 쓴다. 없으면 링크·인용 모두
        #   비운다 — 숫자와 착지가 갈리는 반쪽 링크보다 낫다.
        glossary_en_cases = load_glossary_cases(GLOSSARY_CASES_EN_FILE) or {}
        glossary_en_view = build_glossary_view(
            glossary_terms, _load_reg_ref_catalogs(), glossary_en_cases,
            clause_slugs, lang="en",
            clause_text_view=clause_text_view_en) if glossary_terms else None
        if glossary_en_view:
            en_emit("glossary.html", en_page("glossary/"),
                auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("용어사전"), None)],
                page_title=en_tr("규제 용어사전 · GRM"),
                nav_active="glossary",
                description=en_tr(GLOSSARY_DESCRIPTION),
                glossary=glossary_en_view,
            )
            glossary_index_en = build_glossary_index(glossary_en_view, lang="en")
            lookup_glossary_views["en"] = glossary_en_view
            # 제외된 용어에는 정본 사례가 없으므로 인용 후보도 만들지 않는다. 이 필터는
            # 결과를 바꾸지 않고, 영문 문장 탐색 범위만 정본 링크 대상에 맞춘다.
            glossary_en_case_terms = [term for term in glossary_terms
                                      if term["id"] in glossary_en_cases]
            glossary_en_excerpts = build_glossary_case_excerpts(
                glossary_en_case_terms, docs_data, glossary_en_cases, lang="en")
            glossary_en_size = build_glossary_size(glossary_en_view)
            glossary_en_asof = glossary_cases_measured_on(GLOSSARY_CASES_EN_FILE)   # 용어마다 다시 읽지 않는다
            glossary_en_recent = build_glossary_recent_docs(
                glossary_en_case_terms, docs_data, glossary_en_cases, glossary_en_excerpts, lang="en")
            glossary_en_defs = glossary_definitions.build(clause_text_view_en, {
                t["id"]: t["easy"] for g in glossary_en_view["groups"] for t in g["terms"]})
            for group in glossary_en_view["groups"]:
                for term in group["terms"]:
                    gt_en_emit("glossary_term.html", en_page(f"glossary/{term['id']}/"),
                        next_strip=True,  # [1안 2026-11-10] 본문 끝 '다음으로 볼 것'(base.html)
                        page_title=glossary_term_page_title(term, en_tr),
                        nav_active="glossary",
                        description=glossary_term_description(term, en_tr),
                        json_ld=build_glossary_term_json_ld(term, tr=en_tr, lang="en"),
                        term=term,
                        figure_partial=_glossary_figure_partial(term["id"]),
                        case_excerpts=glossary_en_excerpts.get(term["id"]) or [],
                        cases_asof=glossary_en_asof,
                        glossary_size=glossary_en_size,
                        recent_docs=glossary_en_recent.get(term["id"]) or [],
                        official_defs=glossary_en_defs.get(term["id"]),
                    )

        # [용어사전 낱개] 용어당 1 페이지 — 검색 유입 트랙. 색인 페이지와 **같은 뷰모델**을
        # 재사용한다(별도 가공 0 → 두 화면이 갈라질 수 없다). 정렬은 뷰모델 순서 그대로라
        # 결정론이고, sitemap 도 이 순서를 쓴다.
        #   · title 은 `glossary_term_page_title` — 실제 검색어 형태("OOS 뜻")에 맞추고
        #     SERP 절단선 안에 들어가도록 영문은 약어로 접는다.
        #   · case_excerpts 는 커밋된 문서 정본에서 파생한 실제 지적 문장(순위 트랙).
        case_excerpts = build_glossary_case_excerpts(
            glossary_terms, docs_data, load_glossary_cases())
        glossary_size = build_glossary_size(glossary_view)
        glossary_asof = glossary_cases_measured_on()   # 용어마다 다시 읽지 않는다
        recent_docs = build_glossary_recent_docs(
            glossary_terms, docs_data, load_glossary_cases(), case_excerpts)
        official_defs = glossary_definitions.build(clause_text_view, {
            t["id"]: t["easy"] for g in glossary_view["groups"] for t in g["terms"]})
        for group in glossary_view["groups"]:
            for term in group["terms"]:
                gt_emit("glossary_term.html", page(f"glossary/{term['id']}/"),
                    next_strip=True,  # [1안 2026-11-10] 본문 끝 '다음으로 볼 것'(base.html)
                    page_title=glossary_term_page_title(term, tr),
                    nav_active="glossary",
                    description=glossary_term_description(term, tr),
                    json_ld=build_glossary_term_json_ld(term, tr=tr),
                    term=term,
                    figure_partial=_glossary_figure_partial(term["id"]),
                    case_excerpts=case_excerpts.get(term["id"]) or [],
                    cases_asof=glossary_asof,
                    glossary_size=glossary_size,
                    recent_docs=recent_docs.get(term["id"]) or [],
                    official_defs=official_defs.get(term["id"]),
                )
                glossary_term_ids.append(term["id"])

        # [마케팅 2026-09-28] 구독 확인 뒤 도착 페이지(/welcome/) — Brevo 더블 옵트인의 '확인 후 이동'
        # 주소가 여기를 가리키고, 여기서 GMP 용어집 PDF(glossary_pdf.py 가 배포 때 만든다)를
        # 받는다. 목록에 없는 페이지다: sitemap·llms·색인 어디에도 넣지 않고, noindex 는
        # 템플릿(meta_robots)과 _headers(X-Robots-Tag) 두 겹으로 건다. 구독 띠·배너는 방금
        # 구독을 마친 사람에게 다시 권하지 않도록 끈다(hide_subscribe). 한국어판만 — 영문
        # 뉴스레터가 없다.
        emit("glossary_welcome.html", page("welcome/"),
            page_title=tr("구독이 확인되었습니다 · GRM"),
            nav_active="welcome",
            description=tr("GRM 뉴스레터 구독이 확인되었습니다."),
            glossary_pdf_href=GLOSSARY_PDF_PATH,
            checklist_pdf_href=REPLY_CHECKLIST_PDF_PATH,
            hide_subscribe=True,
        )

    # [조항 읽기 블록 2026-12-16] 조항 툴팁 선택(흔한 용어 판정이 조항 전 문단을 훑는다 — 로컬 15초)은 빌드당 한 번만
    # 계산한다. 지적사례 페이지 블록과 /clauses/ 원문 페이지가 같은 입력·같은 결과를 쓴다(두 번 부르면 사이트를 그리는
    # 테스트 클래스마다 그만큼 늘어 CI 샤드가 45분을 넘었다). 용어 목록(glossary_term_ids)이 다 찬 뒤에만 부른다.
    _clause_tooltip_memo: dict[str, Any] = {}

    def _clause_tooltip_once() -> "tuple[dict[str, dict[str, str]], dict[str, list[tuple[str, str]]]]":
        if "v" not in _clause_tooltip_memo:
            _clause_tooltip_memo["v"] = clause_tooltip_selection(
                glossary_terms or [], set(glossary_term_ids), clause_text_view)
        return _clause_tooltip_memo["v"]

    # [구독 확정 한 번에 2026-12-15] 확인 메일의 '구독 확정' 링크가 오는 화면(/subscribe/confirm/?t=…).
    # 링크를 여는 것만으로는 아무것도 보내지 않는다 — 화면의 버튼을 사람이 눌러야 창구에 POST(confirm_link)가 간다
    # (메일 보안 스캐너의 미리 열기로 구독되지 않게). 메일 링크는 두 언어 모두 국문 주소로 오고, `l=en` 이면 국문 화면이
    # 영문 화면(/en/subscribe/confirm/)으로 넘긴다 — 함수 배포와 사이트 배포의 순서에 매이지 않는다(2026-12-25).
    # 창구(sub_api)가 켜진 빌드에서만 낸다 — 꺼진 빌드(로컬·CI 골든)는 출력 0. 목록·sitemap 에 없고 noindex.
    if env.globals["sub_api"]:
        for _emit, _page, _tr, _en_href in ((emit, page, tr, "../../en/subscribe/confirm/"),
                                            (en_emit, en_page, en_tr, "")):
            _emit("subscribe_confirm.html", _page("subscribe/confirm/"),
                page_title=_tr("구독 확정 · GRM"),
                nav_active="subscribe",
                description=_tr("GRM 주간 브리프 구독을 확정합니다."),
                glossary_pdf_href=GLOSSARY_PDF_PATH,
                checklist_pdf_href=REPLY_CHECKLIST_PDF_PATH,
                en_confirm_href=_en_href,
                hide_subscribe=True,
                canonical="",
            )

    # [검색 유입] 분류·국가·기관 모음 페이지 — 축 색인 3장 + 항목 페이지 N장.
    # 축 색인을 함께 내는 이유: 항목 페이지가 sitemap 에만 있으면 사이트 구조에서 그
    # 페이지들에 닿는 내부 링크가 없다(내부 링크가 곧 색인 경로다).
    # facets·docs_data·doc_slugs 는 findings 셸 렌더 직전에 이미 읽어 두었다(진입 간선
    # 카드가 그 데이터를 필요로 한다) — 여기서 다시 읽지 않는다.
    # (경로, lastmod) — lastmod 는 데이터에 실제 날짜가 있을 때만 채운다.
    # ── [다국어 2026-09-04] 모음 페이지를 언어 트리마다 그린다 ────────────────
    # ★영어판은 **영어 모집단으로 다시 잰 데이터**(`findings_facets_en.json`)를 쓴다.
    #   한국어 집계를 그대로 실으면 화면의 건수와 그 페이지가 보내는 검색 결과가 갈린다 —
    #   실측으로 `data_integrity` 는 134건 중 50%가 한국어 원문이라 두 배 어긋난다.
    #   사후 필터(표본에서 한글만 제거)로는 표본만 고쳐지고 머리 숫자가 거짓으로 남는다.
    # 사례 → 문서 링크는 **그 트리에 있는 문서**로만 잇는다(link_doc_slugs).
    facet_paths: list[tuple[str, str]] = []
    google_noindex_counts: dict[str, int] = {}

    def _mark_google_noindex(lang: str, path: str, kind: str) -> None:
        google_noindex_paths.add(f"{LANG_PREFIXES[lang]}{path}")
        ck = f"{kind}:{lang}"
        google_noindex_counts[ck] = google_noindex_counts.get(ck, 0) + 1

    def emit_facet_tree(facets_data, mkpage, emit_page, tr, lang_key, link_doc_slugs):
        def _fslug(key: str, _l: str = lang_key) -> "str | None":
            # 업체 페이지는 문서 페이지와 같은 스위치를 탄다 — 페이지를 쓰지 않는 빌드에서는 잇지 않는다.
            if not render_doc_pages:
                return None
            return firm_page_slug_for(_firms["slug_by_key"], _firms["en_firm_slugs"], key, _l)
        if not facets_data:
            return
        # ★기관 라벨은 **데이터에 한국어로** 실려 있고 템플릿이 그대로 찍는다.
        #   CI 가 `/en/findings/agency/` 에서 '미국·캐나다 보건부'를 잡아냈다.
        agency_labels = {k: tr(v) for k, v in
                         (facets_data.get("agency_labels") or {}).items()}
        measured_on = facets_data.get("measured_on") or ""
        # 분류 슬러그 → 그 분류의 조합(기관) 목록. 분류 페이지가 진입 간선을 걸 때와
        # 조합 페이지를 쓸 때 같은 원천을 본다(두 곳에서 따로 세면 갈라진다).
        combos_by_category: dict[str, list[dict[str, Any]]] = {}
        for combo in ((facets_data.get("combos") or {}).get("items") or []):
            combos_by_category.setdefault(combo["category_slug"], []).append(combo)
        for axis in facets_data.get("axes") or []:
            axis_key = axis["axis"]
            meta = facet_meta(axis_key, tr)            # 모르는 축 = KeyError(조용한 누락 금지)
            items = [build_facet_item_view(it, link_doc_slugs, lang_key, _fslug)
                     for it in axis.get("items") or []]
            # 표시용 이름은 언어를 타고, `label_ko` 는 정본 값으로 남는다(무변형).
            # 한 번만 번역해 돌려 쓴다 — 두 번 걸면 이미 영어인 값이 사전에 없어 실패한다.
            for _v in items:
                _v["label"] = tr(_v["label_ko"])
            siblings = [{"slug": it["slug"], "label": it["label"]} for it in items]
            excluded_view = facet_excluded_view(axis_key, axis.get("excluded"), tr)

            axis_page = mkpage(f"findings/{meta['path']}/")
            emit_page("findings_facet_index.html", axis_page,
                page_title=tr("{title} · GRM", title=meta["title"]),
                nav_active="findings",
                description=meta["index_lede"],
                axis=meta, items=items, excluded=excluded_view,
                # [B2] 화면 빵부스러기와 동일한 순서·이름(findings_facet_index.html 참조).
                json_ld=axis_page.breadcrumb_json_ld([
                    (tr("홈"), "/"), (tr("찾아보기"), "browse/"), (meta["title"], "")]),
                # 문서 목록 입구 — 문서 정본이 없으면 링크를 만들지 않는다(없는 페이지로
                # 보내는 링크는 무링크보다 나쁘다).
                doc_index_total=((docs_data or {}).get("totals") or {}).get("documents", 0)
                if render_doc_pages else 0,
            )
            # 축 색인의 갱신일 = 그 축 항목들이 실은 가장 최근 사례의 공개일.
            axis_mod = max((s.get("published_date") or ""
                            for it in items for s in it.get("samples") or []),
                           default="")
            if lang_key == DEFAULT_LANG:
                facet_paths.append((axis_page.site_path, axis_mod))

            for item in items:
                # 조합 페이지(분류 × 기관)로 가는 진입 간선 — 분류 축에서만, 그리고 그
                # 분류에 실제로 만들어진 조합에만 건다(없는 페이지로 보내는 링크 금지).
                narrow = [
                    {"href": f"findings/{meta['path']}/{item['slug']}/{c['slug']}/",
                     "label": tr(c["agency_label_ko"]), "findings": c["findings"]}
                    for c in combos_by_category.get(item["slug"], [])
                ] if axis_key == "category" else []
                item_page = mkpage(f"findings/{meta['path']}/{item['slug']}/")
                item_label = item["label"]
                emit_page("findings_facet.html", item_page,
                    page_title=tr("{label} {suffix} · GRM", label=item_label,
                                  suffix=meta["headline_suffix"]),
                    nav_active="findings",
                    description=facet_description(axis_key, item, agency_labels, tr),
                    axis=meta, item=item, siblings=siblings,
                    agency_labels=agency_labels, measured_on=measured_on,
                    crumb_mid=[{"href": f"findings/{meta['path']}/",
                                "label": meta["title"]}],
                    crumb_last=item_label,
                    # [B2] 위 crumb_mid/crumb_last 와 **같은 값**으로 만든다.
                    json_ld=item_page.breadcrumb_json_ld([
                        (tr("홈"), "/"), (tr("찾아보기"), "browse/"),
                        (meta["title"], f"findings/{meta['path']}/"),
                        (item_label, "")]),
                    headline=tr("{label} {suffix}", label=item_label,
                                suffix=meta["headline_suffix"]),
                    lede_prefix=meta["lede_prefix"],
                    # 값 인코딩은 템플릿의 `| urlencode` 가 한다 — 렌더러는 urllib 을
                    # import 할 수 없다(순수성 가드가 비결정/네트워크 모듈의 **문 자체**를
                    # 닫아 둔다). 조립만 여기서 하고 인코딩 규칙은 옮기지 않는다.
                    cta_params=[(meta["query_key"], item["key"])],
                    cta_label=tr("{label} 지적사항 전체 보기", label=item_label),
                    sibling_title=meta["sibling_title"],
                    sibling_base=f"findings/{meta['path']}/",
                    narrow_links=narrow,
                )
                item_mod = max((s.get("published_date") or ""
                                for s in item.get("samples") or []), default="")
                if lang_key == DEFAULT_LANG:
                    facet_paths.append((item_page.site_path, item_mod))

        # ── [검색 유입 2차] 분류 × 기관 조합 페이지 ─────────────────────────────
        # 사람들이 치는 말은 주제 하나가 아니라 "기관 + 주제"다("FDA 무균 지적사항").
        # 부모는 언제나 분류 페이지 하나뿐이라 URL 도 그 밑에 둔다 — 위 루프가 그
        # 부모에 진입 간선을 이미 걸었으므로 이 페이지들은 고립되지 않는다.
        cat_meta = facet_meta("category", tr)
        for cat_slug, combo_items in combos_by_category.items():
            sibs = [{"slug": c["slug"], "label": tr(c["agency_label_ko"])}
                    for c in combo_items]
            for combo in combo_items:
                view = build_facet_item_view(combo, link_doc_slugs, lang_key, _fslug)
                # by_agency 막대는 조합에선 뜻이 없다(기관이 하나뿐이라 100% 한 줄) —
                # 데이터에 아예 넣지 않아 템플릿의 {% if %} 가 섹션을 지운다.
                view["by_agency"] = []
                agency_label = tr(combo["agency_label_ko"])
                category_label = tr(combo["category_label_ko"])
                label = tr("{agency} {category}", agency=agency_label, category=category_label)
                base = f"findings/{cat_meta['path']}/{cat_slug}/"
                combo_page = mkpage(f"{base}{combo['slug']}/")
                emit_page("findings_facet.html", combo_page,
                    page_title=tr("{label} 지적사항 · GRM", label=label),
                    nav_active="findings",
                    description=combo_description(combo, tr),
                    axis=cat_meta, item=view, siblings=sibs,
                    agency_labels=agency_labels, measured_on=measured_on,
                    crumb_mid=[{"href": f"findings/{cat_meta['path']}/",
                                "label": cat_meta["title"]},
                               {"href": base, "label": category_label}],
                    crumb_last=agency_label,
                    # [B2] 위 crumb_mid/crumb_last 와 **같은 값**으로 만든다.
                    json_ld=combo_page.breadcrumb_json_ld([
                        (tr("홈"), "/"), (tr("찾아보기"), "browse/"),
                        (cat_meta["title"], f"findings/{cat_meta['path']}/"),
                        (category_label, base),
                        (agency_label, "")]),
                    headline=tr("{label} 지적사항", label=label),
                    # 기관명에 조사를 붙이지 않는다 — 한국어 조사는 앞말의 받침에
                    # 따라 갈리는데 기관명은 영문 약어가 섞여 있어(FDA·EMA·MHRA)
                    # 규칙이 성립하지 않는다. 이름은 제목이 이미 말하고 있다.
                    lede_prefix=tr("이 기관이 이 분류로"),
                    cta_params=[(cat_meta["query_key"], combo["category_key"]),
                                ("agency", combo["agency_key"])],
                    cta_label=tr("{label} 지적사항 전체 보기", label=label),
                    sibling_title=tr("다른 기관 보기"),
                    sibling_base=base,
                    narrow_links=[],
                )
                combo_mod = max((s.get("published_date") or ""
                                 for s in view.get("samples") or []), default="")
                if lang_key == DEFAULT_LANG:
                    facet_paths.append((combo_page.site_path, combo_mod))

    # 영어 면 집합(`facet_tree_paths(facets_en)`)은 **어떤 렌더보다도 먼저** 위 선언
    # 자리에서 en_paths 에 들어갔다 — 여기서 넣으면 그 전에 그려진 면(둘러보기 진입
    # 카드·한국어 페이지의 hreflang)이 짝을 몰라 단방향이 된다(단방향 짝은 짝이 아니다).
    emit_facet_tree(facets, page, emit, tr, DEFAULT_LANG, doc_slugs)
    if facets_en:
        emit_facet_tree(facets_en, en_page, en_emit, en_tr, "en", en_doc_slugs)

    # [조항 페이지] 21 CFR 조항별 지적사례 — 색인 1장 + 조항 34장.
    # 검색 실측(2026-09-03): `21 CFR 211.192` 류 쿼리는 결과가 전부 영문 법령 사이트라
    # 국문 해설이 공백이다. 데이터는 커밋 정본 셋(findings_docs·library/cfr·glossary)에서만
    # 나오므로 facets 유무와 무관하게 만들어진다.
    def register_clause_paths(views):
        """조항 색인 + 조항 N장의 sitemap 경로(한국어 트리). [2026-11-10] 렌더(emit_clause_tree)는
        업체 페이지 슬러그가 정해진 뒤로 옮겼고, sitemap 순서는 바뀌지 않게 등록만 여기 남긴다."""
        if not views:
            return
        facet_paths.append((page("findings/clause/").site_path,
                            max((s.get("published_date") or ""
                                 for c in views for s in c["samples"]), default="")))
        for clause in views:
            facet_paths.append((page(f"findings/clause/{clause['slug']}/").site_path,
                                max((s.get("published_date") or ""
                                     for s in clause["samples"]), default="")))

    def emit_clause_tree(views, mkpage, emit_page, tr, lang_key, agency_labels,
                         firm_cit_by_section=None, outcome_snapshot=None, eu_views=()):
        """조항 색인 + 조항 N장 — 구현을 두 벌 두지 않는다(두 벌이면 언젠가 갈라진다).
        sitemap 등록은 register_clause_paths 가 한다(lang_key 는 호출 쪽 구분용으로 남긴다)."""
        if not views:
            return
        clause_views = views
        clause_agency_labels = agency_labels
        page, emit = mkpage, emit_page
        clause_index = page("findings/clause/")
        emit("findings_clause_index.html", clause_index,
            page_title=tr("조항별 지적사례 · GRM"),
            nav_active="findings",
            description=tr("식약처 GMP 규칙 별표, 미국 21 CFR Part 210·211, 캐나다 C.02 조항별로 "
                           "실제 지적사항을 우리말로 모았습니다. 조항 {n}개.", n=len(clause_views)),
            json_ld=clause_index.breadcrumb_json_ld([
                (tr("홈"), "/"), (tr("찾아보기"), "browse/"), (tr("조항별"), "")]),
            clauses=clause_views, min_documents=CLAUSE_MIN_DOCUMENTS,
            clause_groups=build_clause_groups(clause_views, tr),
            citations_ready=bool(citations_data),
            eu_views=list(eu_views),
        )

        # 형제 목록 — 그 조항이 속한 묶음 하나만(70개 칩을 한 화면에 늘어놓지 않는다). 묶음은 한 번만 짓는다.
        groups = build_clause_groups(clause_views, tr)
        group_of = {c["slug"]: g for g in groups for c in g["clauses"]}
        for clause in clause_views:
            is_cfr = clause["family"] == "cfr"
            clause_page = page(f"findings/clause/{clause['slug']}/")
            emit("findings_clause.html", clause_page,
                page_title=tr("{code} 지적사례 · GRM", code=clause["code"]),
                nav_active="findings",
                description=clause_description(clause, tr),
                json_ld=clause_page.breadcrumb_json_ld([
                    (tr("홈"), "/"), (tr("찾아보기"), "browse/"),
                    (tr("조항별"), "findings/clause/"), (clause["code"], "")]),
                clause=clause, sib_group=group_of.get(clause["slug"]),
                agency_labels=clause_agency_labels,
                # FDA 전용 블록(인용 빈도·업체·결과·원문 페이지)은 21 CFR 조항에만 — 캐나다 섹션 키가 우연히
                # 맞는 일이 없도록 family 로 한 번 더 막는다.
                cit=clause_citations.section_view(citations_data, clause["section"]) if is_cfr else None,
                firm_cit=(firm_cit_by_section or {}).get(clause["section"]) if is_cfr else None,
                outcome=clause_outcome_page.clause_view(outcome_snapshot, clause["section"]) if is_cfr else None,
                text_href=clause_text_page.cfr_href(clause_text_view, clause["section"]) if is_cfr else None,
                # [조항 읽기 블록 2026-12-16] '조항 내용' — 원문(+국문 트리의 참고 번역)·항목별 건수·조항 링크·툴팁.
                reading=build_clause_reading(
                    clause, lang=lang_key, text_view=clause_text_views.get(lang_key, clause_text_view),
                    rel_root=clause_page.rel_root,
                    tooltip_definitions=_cr_tooltip[0], tooltip_surfaces=_cr_tooltip[1],
                    citations=citations_data, item_findings=_cr_item_findings,
                    doc_slugs=((doc_slugs if lang_key == DEFAULT_LANG else en_doc_slugs)
                               if render_doc_pages else set()),
                    clause_slugs={c["slug"] for c in clause_views}, hc_text=_cr_hc_text),
                reading_asset_versions=_cr_asset_versions,
                # [캐나다 GUI-0001 2026-12-22] Health Canada 해설서의 근거·해석(캐나다 조항만, 없으면 None).
                hc_gui=build_hc_gui_block(clause, lang_key, _cr_hc_gui),
                # [2026-12-16] 얇은 조항(지적 CLAUSE_GOOGLE_MIN_FINDINGS 미만)은 구글봇만 noindex — sitemap 과 같은 판정.
                google_noindex=clause_google_noindex(clause),
            )
        # [EU GMP 조항 2026-12-16] 장·부속서 1장씩. 데이터 모양이 달라 템플릿만 따로(findings_clause_eu.html).
        for clause in eu_views:
            clause_page = page(f"findings/clause/{clause['slug']}/")
            emit("findings_clause_eu.html", clause_page,
                page_title=tr("{code} 지적사례 · GRM", code=clause["code"]),
                nav_active="findings",
                description=clause_eu_page.description(clause),
                json_ld=clause_page.breadcrumb_json_ld([
                    (tr("홈"), "/"), (tr("찾아보기"), "browse/"),
                    (tr("조항별"), "findings/clause/"), (clause["code"], "")]),
                clause=clause, siblings=list(eu_views),
                google_noindex=clause_google_noindex(clause),
            )

    _clause_agency_labels = (docs_data or {}).get("agency_labels") or (
        facets.get("agency_labels") if facets else {}) or {}
    def emit_citations(mkpage, emit_page, tr, slugs, lang_key):
        """[FDA 지적 조항 화면] 조항별 인용 빈도 순위 — ko·en 같은 함수(두 벌 금지)."""
        cp = mkpage("findings/citations/")
        emit_page("clause_citations.html", cp,
            auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("많이 인용된 조항"), None)],
            page_title=tr("FDA 가 자주 지적하는 조항 · GRM"),
            nav_active="findings",
            description=tr(CITATIONS_DESCRIPTION),
            json_ld=cp.breadcrumb_json_ld([
                (tr("홈"), "/"), (tr("찾아보기"), "browse/"),
                (tr("많이 인용된 조항"), "")]),
            cit=clause_citations.ranking_view(citations_data), clause_slugs=slugs,
            # [제조소 전체 목록 2026-11-10] 홈→지적사항→FDA 지적 조항→제조소 목록 도달 경로
            citation_firms_link=bool(citation_firms_data),
        )
        if lang_key == DEFAULT_LANG:
            facet_paths.append((cp.site_path, citations_data["as_of"]))

    if citations_data:
        emit_citations(page, emit, tr, {c["slug"] for c in clause_views}, DEFAULT_LANG)
        emit_citations(en_page, en_emit, en_tr, {c["slug"] for c in clause_views_en}, "en")
    # [2026-11-10] 렌더는 업체 페이지 슬러그가 정해진 뒤(아래 docs_data 블록)로 옮겼다 —
    # 조항 페이지의 "이 조항으로 지적받은 업체" 목록이 업체 페이지로 링크한다. 경로 등록만 여기.
    register_clause_paths(clause_views)
    for _c in eu_clause_views:
        facet_paths.append((page(f"findings/clause/{_c['slug']}/").site_path, _c["as_of"]))
    # [2026-12-16] 얇은 조항 페이지의 구글 제외 — 렌더 스위치와 무관하게 데이터에서 파생(메타와 같은 술어).
    for _lg, _cv in ((DEFAULT_LANG, clause_views), ("en", clause_views_en)):
        for _c in _cv:
            if clause_google_noindex(_c):
                _mark_google_noindex(_lg, f"findings/clause/{_c['slug']}/", "clause_thin")
    for _c in eu_clause_views:
        if clause_google_noindex(_c):
            _mark_google_noindex(DEFAULT_LANG, f"findings/clause/{_c['slug']}/", "clause_thin")

    # [지적 사례 화면] 주제별 규제기관(PMDA·MHRA) 지적 사례 — 한 장. 한국어 화면은 참고용 번역 + 원문, 영어 화면은 원문만.
    if example_data:
        import grm_findings as _gf
        _ex_labels = {c.code: (c.label_ko, c.label_en) for c in _gf.FINDING_TAXONOMY}
        _ex_topics = example_page.build_topics(example_data, _ex_labels)
        for _pg, _em, _tr in ((page, emit, tr), (en_page, en_emit, en_tr)):
            _ep = _pg(example_page.ROUTE)
            _em("examples.html", _ep,
                page_title=_tr("지적 사례 · GRM"),
                nav_active="findings",
                description=_tr(EXAMPLES_DESCRIPTION),
                json_ld=_ep.breadcrumb_json_ld([
                    (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                    (_tr("지적 사례"), "")]),
                topics=_ex_topics, curated_on=example_data.get("curated_on", ""),
            )
        facet_paths.append((example_page.ROUTE, ""))

    # [최근 규제 소식] 월요일 브리프 사이의 상설 면. 최상단 nav 에는 아직 없다(nav PR 머지 후 연결).
    #   정본이 없어도 한국어 면은 빈 상태 문구로 선다(링크·sitemap·영어 면은 정본이 있을 때만).
    #   sitemap lastmod 는 비운다 — 정본이 매일 바뀌어도 sitemap 골든이 흔들리지 않게.
    _en_news_slugs = sorted(en_brief_slugs)
    for _pg, _em, _tr, _lg, _slug in (
            (page, emit, tr, "ko", latest_slug),
            (en_page, en_emit, en_tr, "en", _en_news_slugs[-1] if _en_news_slugs else "")):
        if _lg == "en" and not news_data:
            continue
        _np = _pg(news_page.ROUTE)
        _em("news.html", _np,
            page_title=_tr("최근 규제 소식 · GRM"),
            nav_active="board",
            description=_tr(NEWS_DESCRIPTION),
            json_ld=_np.breadcrumb_json_ld([(_tr("홈"), "/"), (_tr("최근 규제 소식"), "")]),
            news=news_page.build_view(news_data, _lg),
            news_brief_slug=_slug,
        )
    if news_data:
        facet_paths.append((news_page.ROUTE, ""))

    # [검색 유입] 문서 단위 페이지 — 실사 보고서 1건 = 1페이지(임계 3 + 소스 소거 면제).
    # 모음 페이지는 축마다 최근 6건만 싣기 때문에 나머지 본문은 여전히 정적으로 존재하지
    # 않는다. 여기가 그 구멍을 메운다.
    #   ★분류 라벨 → 모음 페이지 슬러그는 **facets 데이터에서 파생**한다(사본 금지). facets
    #     가 없거나 그 분류가 표본 미달로 페이지가 없으면 링크를 만들지 않는다 — 없는 페이지로
    #     보내는 링크가 무링크보다 나쁘다(자료실 조항 링크와 같은 판단).
    firm_alias_redirects: list[tuple[str, str]] = []
    # [수입경보 2단계] 목록 행(스냅샷 firm_key) → 그 언어 트리에 실제로 선 업체 페이지 slug.
    # 업체 페이지 블록(1단계)과 **같은 매칭 결과**에서만 채운다(목록이 따로 매칭하지 않는다).
    ia_firm_slugs: dict[str, dict[str, str]] = {DEFAULT_LANG: {}, "en": {}}
    # [FDA 지적 조항 × 업체 전체 목록] 제조소 firm_id → 업체 페이지 slug(조항 페이지 블록과 같은 매칭 결과).
    cf_site_slugs: dict[str, str] = {}
    cf_en_ok_slugs: set[str] = set()
    if docs_data:
        doc_agency_labels = docs_data.get("agency_labels") or (
            facets.get("agency_labels") if facets else {}) or {}
        cat_slug_by_label: dict[str, str] = {}
        for axis in (facets.get("axes") if facets else []) or []:
            if axis["axis"] != "category":
                continue
            for it in axis.get("items") or []:
                cat_slug_by_label[it["label_ko"]] = it["slug"]

        documents = docs_data.get("documents") or []
        # 제목은 슬러그별로 유일해야 한다 — 겹치면 검색 결과에서 서로 구분되지 않는다.
        doc_titles = build_doc_page_titles(documents, tr)
        # [다국어 4단계] 언어별 제목·기관 라벨. 제목의 유일성 계산은 언어 안에서 따로
        # 돌아야 한다(번역 뒤 겹칠 수 있으므로 같은 함수를 그 언어 번역기로 다시 부른다).
        doc_titles_by_lang = {DEFAULT_LANG: doc_titles}
        agency_labels_by_lang = {DEFAULT_LANG: doc_agency_labels}
        for _lg, _p, _e, _t in trees:
            if _lg == DEFAULT_LANG:
                continue
            doc_titles_by_lang[_lg] = build_doc_page_titles(documents, _t)
            agency_labels_by_lang[_lg] = {
                k: _t(v) for k, v in doc_agency_labels.items()}

        # [문서 페이지 멤버십 2026-08-31 · 전 화면 확장 2026-09-18] 런타임 RPC 화면
        # (지적사항 검색·업체 프로파일·실사관 프로파일)이 정적 문서 페이지(findings/doc/
        # {slug}/)로 링크하려면, 그 페이지가 **실제로 존재하는지** 먼저 알아야 한다 —
        # 정적 페이지는 두께 임계(apply_thickness_gate, 문서당 지적 3건 등)를 넘긴
        # 문서만 있어서, 확인 없이 링크하면 그 중 일부가 404 다(실측 약 16%). `documents`
        # 는 이미 그 게이트를 통과한 것들이므로 그대로 "존재 증명" 멤버십이 된다.
        # ★2026-09-18 까지 이 명단은 inspector_names 가 있는 문서(FDA 483 813건)뿐이었다.
        #   실사관 화면만 쓰던 시절의 범위인데, 같은 간선이 필요한 화면이 셋으로 늘어
        #   전 기관(3,330건)으로 넓힌다. 파일명·스키마도 실사관 이름을 뗀다.
        # ★키는 document_id(런타임 RPC 가 주는 값), 값은 slug(페이지가 실제로 있는 경로).
        #   대부분 둘이 같아 목록 하나로 충분하지만, MHRA 8건은 document_id 에 공백·
        #   슬래시가 있어 슬러그가 따로다 — 그 예외만 맵으로 싣는다(크기 낭비 없이).
        # ★영어 트리에는 원문이 한국어인 문서(식약처 135건)의 페이지가 아예 없다.
        #   영어 화면이 그 링크를 달면 404 이므로 제외 목록을 함께 싣는다.
        # ★렌더 스위치(render_doc_pages)와 무관하게 항상 쓴다 — sitemap·목록·색인과 같은
        # 이유다: 이 값은 documents 데이터에서만 파생하고 개별 HTML 3천 장을 실제로
        # 찍어내는 비용(약 27초)과 무관하므로, 테스트 빌드에서 스위치로 꺼도 이 파일은
        # 프로덕션과 같아야 한다(꺼진 채로 빠지면 멤버십 검사가 프로덕션과 달라진다).
        doc_slug_by_id = {d["document_id"]: d["slug"] for d in documents}
        _write_json(dist_assets / "doc-pages.json", {
            "schema": "grm-doc-pages/v1",
            "document_ids": sorted(i for i, sl in doc_slug_by_id.items() if i == sl),
            "slug_by_document_id": {
                i: sl for i, sl in sorted(doc_slug_by_id.items()) if i != sl},
            "ko_only_document_ids": sorted(
                i for i, sl in doc_slug_by_id.items() if sl not in en_doc_slugs),
        })
        written.append("assets/doc-pages.json")
        # [목록 실사일 2026-11-12] 목록은 공개일(published_date) 순이 원칙이다(그대로 둔다).
        # 다만 공개일만 적으면 8년 전 실사가 이번 주 일로 읽힌다 — 실사일이 공개일과 다른
        # 문서만 document_id → 실사일 맵으로 따로 싣는다. doc-pages.json(세 자산 공유 명단)
        # 에 붙이지 않는 이유: 그 파일은 실사관·업체 화면도 받으므로 쓰지 않는 무게를 늘린다.
        _write_json(dist_assets / "doc-inspection-dates.json", {
            "schema": "grm-doc-inspection-dates/v1",
            "inspection_date_by_document_id": {
                d["document_id"]: d["inspection_date"] for d in sorted(documents, key=lambda x: x["document_id"])
                if d.get("inspection_date") and d.get("inspection_date") != d.get("published_date")},
        })
        written.append("assets/doc-inspection-dates.json")

        # 본문 → 용어 페이지 자동 링크(희소 용어 우선). 언어마다 본문·표제어가 달라
        # 색인과 문서 빈도도 같은 언어로 다시 잰다. 용어 정본이 없으면 조용히 꺼진다.
        term_link_index_by_lang = {
            _lg: build_doc_term_link_index(glossary_terms, _lg)
            for _lg, _p, _e, _t in trees
        } if glossary_terms else {}
        term_doc_freq_by_lang = {
            _lg: (build_doc_term_doc_freq(term_link_index_by_lang[_lg], documents, _lg)
                  if term_link_index_by_lang[_lg] and render_doc_pages else {})
            for _lg, _p, _e, _t in trees
        }

        # ── 내부 링크 구조 ───────────────────────────────────────────────────
        # 문서 페이지 3천 장을 sitemap 에만 올려두면 사이트 구조에서 그 페이지에 닿는
        # 경로가 없다(크롤이 느리고 중요도 신호도 안 붙는다). 용어사전·모음 페이지에는
        # 축 색인을 함께 냈으면서 문서 페이지에만 빠뜨렸던 것을 메운다:
        #   ① 기관×연도 목록 `/findings/docs/{agency}/{year}/` 와 그 색인 `/findings/docs/`
        #   ② 같은 업체의 다른 기록(문서끼리 직접 연결)
        #   ③ 모음 페이지의 사례 → 그 문서 페이지(build_facet_item_view 가 doc_slug 를 채움)
        # [업체 축 2026-12-16] 업체 묶음·업체 페이지는 앞(build_firm_pages, en_doc_slugs 직후)에서
        # 한 번 만들었다 — 모음 페이지의 '지적이 많았던 업체'와 업체 목록도 같은 슬러그를 쓴다.
        by_firm = _firms["by_firm"]
        firm_pages = _firms["firm_pages"]
        firm_page_slug_by_key = _firms["slug_by_key"]
        en_firm_pages = _firms["en_firm_pages"]
        en_firm_slugs = _firms["en_firm_slugs"]
        if render_doc_pages:
            lookup_firm_pages = {DEFAULT_LANG: firm_pages, "en": en_firm_pages}
        if en_firm_slugs:
            en_paths |= {f"findings/firm/{sl}/" for sl in en_firm_slugs}
        firm_alias_redirects = build_firm_alias_redirects(
            FIRM_KEY_ALIASES, firm_page_slug_by_key, en_firm_slugs)

        def _firm_slug_for(doc: dict[str, Any], lg: str) -> "str | None":
            """그 언어 트리에 실제로 있는 업체 페이지 — 별칭 키는 대표 키로 접어 찾는다."""
            slug = firm_page_slug_by_key.get(_canonical_firm_key(doc.get("firm_key") or ""))
            if not slug:
                return None
            return slug if (lg == DEFAULT_LANG or slug in en_firm_slugs) else None

        # [FDA 지적 조항 × 업체 2026-11-10] 업체 페이지 ↔ 원장 제조소 매칭(규칙은
        # clause_firms_page 모듈 docstring). 업체 페이지와 같은 스위치 — 문서 페이지를 끈 빌드엔
        # 업체 페이지가 없어 링크가 고아가 된다. 스냅샷이 없으면 빈 값 → 두 블록 다 없음.
        _cf_snapshot = clause_firms_page.load_snapshot() if render_doc_pages else None
        firm_cit_sites = clause_firms_page.link_firm_pages(
            _cf_snapshot,
            {fp["key"]: [d.get("firm_name") or "" for d in _firms["by_firm_all"].get(fp["key"], [])]
             for fp in firm_pages},
            lambda n: _canonical_firm_key(_normalize_firm_name(n)))
        _cf_slug_by_site = {clause_firms_page.firm_id(s): firm_page_slug_by_key[k]
                            for k, ss in firm_cit_sites.items() for s in ss}
        cf_site_slugs = _cf_slug_by_site
        cf_en_ok_slugs = en_firm_slugs
        # [조항별 결과 통계] 스냅샷이 없으면 None → 조항 페이지에 블록이 나오지 않는다(출력 0).
        _co_snapshot = clause_outcome_page.load_snapshot() if render_doc_pages else None
        # [조항 읽기 블록 2026-12-16] 툴팁 표면은 /clauses/ 트리와 같은 함수·같은 입력(두 화면이 같은 용어를 잇는다).
        _cr_tooltip = _clause_tooltip_once()
        _cr_item_findings = clause_item_findings(docs_data)
        _cr_asset_versions = {name: _asset_ver(name) for name in ("clause_tooltip.js", "clause_read.js")}
        _cr_hc_text = load_hc_clause_text()
        _cr_hc_gui = load_hc_gui()
        for _lg, _views, _mk, _em, _t, _labels in (
                (DEFAULT_LANG, clause_views, page, emit, tr, _clause_agency_labels),
                ("en", clause_views_en, en_page, en_emit, en_tr,
                 {k: en_tr(v) for k, v in _clause_agency_labels.items()})):
            _ok_slugs = None if _lg == DEFAULT_LANG else en_firm_slugs
            emit_clause_tree(_views, _mk, _em, _t, _lg, _labels, firm_cit_by_section={
                c["section"]: clause_firms_page.clause_view(
                    _cf_snapshot, c["section"],
                    lambda f, _o=_ok_slugs: clause_firms_page.slug_if(
                        _cf_slug_by_site.get(clause_firms_page.firm_id(f)), _o))
                for c in _views} if _cf_snapshot else None,
                outcome_snapshot=_co_snapshot,
                eu_views=eu_clause_views if _lg == DEFAULT_LANG else ())

        # 기관×연도 그룹. 정렬은 전부 결정론(연도 내림차순·같은 연도 안은 날짜 내림차순).
        by_ay: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for d in documents:
            by_ay.setdefault((d["agency"], d["published_date"][:4]), []).append(d)
        for bucket in by_ay.values():
            bucket.sort(key=lambda x: (x["published_date"], x["slug"]), reverse=True)

        doc_agencies = sorted({a for a, _ in by_ay},
                              key=lambda a: -sum(len(v) for (aa, _), v in by_ay.items()
                                                 if aa == a))
        index_groups = [{
            "slug": a.lower(),
            "label_ko": tr(doc_agency_labels[a]) if a in doc_agency_labels else a,
            "total": sum(len(v) for (aa, _), v in by_ay.items() if aa == a),
            "years": [{"year": y, "count": len(by_ay[(a, y)])}
                      for y in sorted({yy for aa, yy in by_ay if aa == a}, reverse=True)],
        } for a in doc_agencies]

        newest_doc = max((d["published_date"] for d in documents), default="")
        docs_index = page("findings/docs/")
        facet_paths.append((docs_index.site_path, newest_doc))
        for g in index_groups:
            for y in g["years"]:
                bucket_mod = max(
                    (d["published_date"]
                     for d in by_ay[(g["slug"].upper(), y["year"])]), default="")
                facet_paths.append(
                    (page(f"findings/docs/{g['slug']}/{y['year']}/").site_path, bucket_mod))
        for _tp in sorted(doc_type_tree_paths(documents)):
            _parts = _tp.strip("/").split("/")
            _tdocs = [d for d in documents if DOC_TYPE_BY_SOURCE.get(d.get("source") or "") == _parts[2]
                      and (len(_parts) < 4 or d["published_date"][:4] == _parts[3])]
            facet_paths.append((page(_tp).site_path, max(d["published_date"] for d in _tdocs)))

        # ★목록·색인 21장은 **스위치와 무관하게 항상** 낸다. 비싼 것은 개별 문서 3,202장뿐
        # (한 번에 ~27초)이고, 목록을 함께 끄면 sitemap·진입 카드·404 페이지가 가리키는
        # 곳이 테스트 빌드에서만 없어져 **링크 무결성 검사가 프로덕션과 다른 것을 보게 된다**
        # (실제로 404 링크 검사가 이걸 잡았다).
        docs_total = f"{docs_data['totals']['documents']:,}"
        # [다국어 4단계] 영어 색인은 **영어로 낸 문서만** 센다(3,174/3,305). 빠진 것은
        # 원문이 한국어인 식약처 문서이고, 그 사실을 화면이 밝힌다(아래 en_excluded).
        en_by_ay: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for d in en_docs:
            en_by_ay.setdefault((d["agency"], d["published_date"][:4]), []).append(d)
        for _bucket in en_by_ay.values():
            _bucket.sort(key=lambda x: (x["published_date"], x["slug"]), reverse=True)
        for _lg, _mkpage, _emit, _tr in trees:
            _by_ay = by_ay if _lg == DEFAULT_LANG else en_by_ay
            if not _by_ay:
                continue
            _idx_page = docs_index if _lg == DEFAULT_LANG else _mkpage("findings/docs/")
            _agencies = sorted({a for a, _ in _by_ay},
                               key=lambda a: -sum(len(v) for (aa, _), v in _by_ay.items()
                                                  if aa == a))
            _groups = [{
                "slug": a.lower(),
                "label_ko": _tr(doc_agency_labels[a]) if a in doc_agency_labels else a,
                "total": sum(len(v) for (aa, _), v in _by_ay.items() if aa == a),
                "years": [{"year": y, "count": len(_by_ay[(a, y)])}
                          for y in sorted({yy for aa, yy in _by_ay if aa == a},
                                          reverse=True)],
            } for a in _agencies]
            _total = (docs_total if _lg == DEFAULT_LANG
                      else f"{sum(len(v) for v in _by_ay.values()):,}")
            # ★영어판은 뺀 문서 수를 밝힌다 — 원문이 한국어라 못 낸 것이지 누락이 아니다.
            _excluded = len(documents) - len(en_docs)
            # ★`<b>` 는 렌더러가 쓴 강조 마크업이라 그대로 나가야 한다 — 문자열로 넘기면
            #   autoescape 가 `&lt;b&gt;` 로 바꿔 화면에 태그가 글자로 보인다(라이브에
            #   실재하던 결함, 2026-09-04 발견). 값은 전부 렌더러·정본 파생이고 사용자
            #   입력이 없어 Markup 으로 감싸는 것이 안전하다.
            _lede = Markup(
                _tr("규제기관이 공개한 실사 문서 <b>{n}</b>건을 기관과 연도로"
                    " 묶었습니다. 문서 하나를 열면 그 실사에서 나온 지적을 모두"
                    " 우리말로 보실 수 있습니다.", n=_total)
                if _lg == DEFAULT_LANG or not _excluded else
                _tr("규제기관이 공개한 실사 문서 <b>{n}</b>건을 기관과 연도로"
                    " 묶었습니다. 원문이 한국어인 문서 {k}건은 이 목록에 없습니다.",
                    n=_total, k=f"{_excluded:,}"))
            _emit("findings_doc_list.html", _idx_page,
                 page_title=_tr("문서로 찾기 · GRM"),
                 nav_active="findings",
                 # [P1.5 잔재 수리 2026-08-27] "지적 3건 이상" 임계 문구는 면제
                 # 규칙 도입으로 더 이상 사실이 아니다 — 화면 고지는 고쳤는데
                 # meta description 이 낡은 채 남아 있었다(검색 스니펫이 먼저 거짓말).
                 description=_tr("규제기관이 공개한 실사 문서 {n}건을 기관·연도로"
                                 " 정리했습니다. FDA 483·Warning Letter·캐나다 실사·"
                                 "식약처·EU/영국 GMP 비준수 — 문서를 열면 지적 전체를"
                                 " 우리말로 볼 수 있습니다.", n=_total),
                 # [B2] 화면 빵부스러기와 동일(findings_doc_list.html index 모드).
                 json_ld=_idx_page.breadcrumb_json_ld([
                     (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                     (_tr("문서로 찾기"), "")]),
                 mode="index", heading=_tr("문서로 찾기"),
                 lede=_lede,
                 groups=_groups)

        for _lg, _mkpage, _emit, _tr in trees:
            # 언어별로 **그 언어에 낼 문서**만 묶는다. 영어는 목록·연도·건수가 전부
            # 영어 문서 기준이라, 열어 보면 없는 문서를 세는 일이 없다.
            _by_ay = by_ay if _lg == DEFAULT_LANG else en_by_ay
            if not _by_ay:
                continue
            _agencies = sorted({a for a, _ in _by_ay},
                               key=lambda a: -sum(len(v) for (aa, _), v in _by_ay.items()
                                                  if aa == a))
            _groups = [{
                "slug": a.lower(),
                "label_ko": _tr(doc_agency_labels[a]) if a in doc_agency_labels else a,
                "total": sum(len(v) for (aa, _), v in _by_ay.items() if aa == a),
                "years": [{"year": y, "count": len(_by_ay[(a, y)])}
                          for y in sorted({yy for aa, yy in _by_ay if aa == a},
                                          reverse=True)],
            } for a in _agencies]
            for g in _groups:
                for y in g["years"]:
                    bucket = _by_ay[(g["slug"].upper(), y["year"])]
                    list_page = _mkpage(f"findings/docs/{g['slug']}/{y['year']}/")
                    verb = date_axis_verb(bucket, _tr)
                    heading = _tr("{agency} · {year}년", agency=g["label_ko"],
                                  year=y["year"])
                    _emit("findings_doc_list.html", list_page,
                         page_title=_tr("{agency} {year}년 실사 문서 · GRM",
                                        agency=g["label_ko"], year=y["year"]),
                         nav_active="findings",
                         description=_tr("{agency}가 {year}년에 {verb} 실사 문서 {n}건의"
                                         " 지적사항을 우리말로 정리했습니다.",
                                         agency=g["label_ko"], year=y["year"], verb=verb,
                                         n=f"{y['count']:,}"),
                         # [B2] 화면 빵부스러기와 동일(list 모드는 '문서로 찾기'가 낀다).
                         json_ld=list_page.breadcrumb_json_ld([
                             (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                             (_tr("문서로 찾기"), "findings/docs/"),
                             (heading, "")]),
                         mode="list",
                         heading=heading,
                         # `<b>` 는 렌더러 강조 마크업 — 위 색인과 같은 이유로 Markup.
                         lede=Markup(
                             _tr("{agency}가 {year}년에 {verb} 실사 문서 <b>{n}</b>건입니다."
                                 " 문서를 열면 그 실사의 지적을 모두 보실 수 있습니다.",
                                 agency=g["label_ko"], year=y["year"], verb=verb,
                                 n=f"{y['count']:,}")),
                         # 목록 행의 분류 칩도 데이터가 한국어다 — 언어 트리에 맞춰
                         # 번역한 사본을 넘긴다(정본 무변형).
                         documents=(bucket if _lg == DEFAULT_LANG else
                                    [{**d, "categories": [_tr(c) for c in
                                                          (d.get("categories") or [])]}
                                     for d in bucket]),
                         agency_slug=g["slug"],
                         agency_label=g["label_ko"], year=y["year"],
                         sibling_years=g["years"],
                         # 유형이 섞인 기관(FDA)만 행에 유형을 붙이고 유형 목록으로 가는 길을 낸다.
                         type_labels=({src: _tr(DOC_TYPE_LABELS[t]) for src, t in DOC_TYPE_BY_SOURCE.items()}
                                      if g["slug"] == "fda" else None),
                         type_links=([(f"findings/type/{t}/", _tr(DOC_TYPE_LABELS[t]))
                                      for t in DOC_TYPE_LABELS
                                      if f"findings/type/{t}/" in doc_type_tree_paths(
                                          documents if _lg == DEFAULT_LANG else en_docs)]
                                     if g["slug"] == "fda" else None))

            # [기본 축 192] 유형 목록 — 위 연도 목록과 같은 틀(색인 모드 = 연도 칩, 목록 모드 = 문서 행).
            _tdocs_all = documents if _lg == DEFAULT_LANG else en_docs
            for _t, _tlabel in DOC_TYPE_LABELS.items():
                _by_y: dict[str, list[dict[str, Any]]] = {}
                for d in _tdocs_all:
                    if DOC_TYPE_BY_SOURCE.get(d.get("source") or "") == _t:
                        _by_y.setdefault(d["published_date"][:4], []).append(d)
                if not _by_y:
                    continue
                for _b in _by_y.values():
                    _b.sort(key=lambda x: (x["published_date"], x["slug"]), reverse=True)
                _base = f"findings/type/{_t}/"
                _label = _tr(_tlabel)
                _years = [{"year": yy, "count": len(_by_y[yy])} for yy in sorted(_by_y, reverse=True)]
                _n = f"{sum(len(v) for v in _by_y.values()):,}"
                _tidx = _mkpage(_base)
                _emit("findings_doc_list.html", _tidx,
                      page_title=_tr("{label} 문서 목록 · GRM", label=_label),
                      nav_active="findings",
                      description=_tr("{label} {n}건을 연도별로 모았습니다. 문서를 열면 지적 전체를"
                                      " 우리말로 볼 수 있습니다.", label=_label, n=_n),
                      json_ld=_tidx.breadcrumb_json_ld([
                          (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                          (_tr("문서로 찾기"), "findings/docs/"), (_label, "")]),
                      mode="index", heading=_label,
                      lede=Markup(_tr("{label} <b>{n}</b>건을 연도별로 모았습니다.", label=_label, n=_n)),
                      groups=[{"slug": _t, "label_ko": _label, "total": int(_n.replace(",", "")),
                               "years": _years, "base": _base}],
                      in_type=True)
                for _y in _years:
                    _bucket = _by_y[_y["year"]]
                    _tpage = _mkpage(f"{_base}{_y['year']}/")
                    _heading = _tr("{agency} · {year}년", agency=_label, year=_y["year"])
                    _emit("findings_doc_list.html", _tpage,
                          page_title=_tr("{label} {year}년 문서 · GRM", label=_label, year=_y["year"]),
                          nav_active="findings",
                          description=_tr("{year}년 {label} {n}건의 지적사항을 우리말로 정리했습니다.",
                                          label=_label, year=_y["year"], n=f"{_y['count']:,}"),
                          json_ld=_tpage.breadcrumb_json_ld([
                              (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                              (_tr("문서로 찾기"), "findings/docs/"), (_label, _base),
                              (_heading, "")]),
                          mode="list", heading=_heading,
                          lede=Markup(_tr("{year}년 {label} <b>{n}</b>건입니다. 문서를 열면 그 실사의"
                                          " 지적을 모두 보실 수 있습니다.",
                                          label=_label, year=_y["year"], n=f"{_y['count']:,}")),
                          documents=(_bucket if _lg == DEFAULT_LANG else
                                     [{**d, "categories": [_tr(c) for c in (d.get("categories") or [])]}
                                      for d in _bucket]),
                          agency_slug="fda", agency_label=_label, year=_y["year"],
                          sibling_years=_years, list_base=_base,
                          type_parent=(_base, _label))

        # [SEO 2단계 2026-11-09] GRM 고유 맥락 입력 — 비슷한 지적(정본 파일)·조항(뷰 재사용).
        similar_by_doc = load_findings_similar() if render_doc_pages else {}
        clauses_by_doc = findings_clauses_all if render_doc_pages else {}
        partial_detail_ids = load_partial_detail_ids() if render_doc_pages else frozenset()
        finding_details_en = load_findings_detail_en() if render_doc_pages else {}
        # [구글 품질 2단계 2026-11-20] GRM 요지(translations/doc_gist_outbox) — 지적 본문 해시가 같고 검사를 통과한 것만.
        doc_gists = doc_gist.load_outbox() if render_doc_pages else {}
        docs_by_id = {d["document_id"]: d for d in documents}
        # [이 실사 뒤 2026-12-25 · 대표 승인] 정본 파일만 읽는다(grm-findings-docs.yml 이 만든다). 검사에 걸리면 빌드를 멈춘다.
        aftermath_docs = doc_aftermath.load_checked()["docs"] if render_doc_pages else {}
        wl_slug_by_tail = {doc_aftermath.tail(d.get("evidence_url")): d["slug"] for d in documents
                           if d.get("source") == "FDA Warning Letter"}
        # 수입경보 목록은 그 목록에 있는 번호만 거를 수 있다(없는 번호를 넘기면 전체가 보인다) — 그 밖의 번호는 잇지 않는다.
        ia_alert_nos = {str(r.get("alert_no") or "") for r in ((import_alerts_data or {}).get("listings") or [])
                        if isinstance(r, dict)}
        clause_labels_by_lang = {_lg: clause_text_page.href_labels(_v)
                                 for _lg, _v in clause_text_views.items()}
        clause_by_section_by_lang = {
            DEFAULT_LANG: {c["section"]: c for c in clause_views if c["family"] == "cfr"},
            "en": {c["section"]: c for c in clause_views_en if c["family"] == "cfr"},
        }
        clause_body_by_section_by_lang = {
            _lg: {c["section"]: c for c in _v if c["family"] == "cfr"}
            for _lg, _v in clause_body_views_by_lang.items()}
        hc_by_section_by_lang = {
            DEFAULT_LANG: {c["section"]: c for c in clause_views if c["family"] == "hc"},
            "en": {c["section"]: c for c in clause_views_en if c["family"] == "hc"},
        }
        mfds_by_section_by_lang = {
            DEFAULT_LANG: {c["section"]: c for c in clause_views if c["family"] == "mfds"},
            "en": {c["section"]: c for c in clause_views_en if c["family"] == "mfds"},
        }
        _doc_slugs_by_lang = {DEFAULT_LANG: {d["slug"] for d in documents}, "en": en_doc_slugs}
        # [시안 2 2026-12-20] 조항 페이지 뷰(주소 → 뷰) — 문서 위쪽 '같은 조항, 다른 회사'가 그 페이지의 표본을 읽는다.
        clause_by_slug_by_lang = {DEFAULT_LANG: {c["slug"]: c for c in clause_views},
                                  "en": {c["slug"]: c for c in clause_views_en}}
        hc_clause_counts_by_lang = {_lg: hc_clause_doc_counts(documents, clauses_by_doc, _lg, _doc_slugs_by_lang[_lg])
                                    for _lg in (DEFAULT_LANG, "en")} if clauses_by_doc else {}
        # [구글 품질 1단계] 중복률은 언어마다 그 언어 본문으로 잰다(전 문서 모집단).
        dup_ratios_by_lang = {_lg: doc_duplicate_ratios(documents, _lg)
                              for _lg in (DEFAULT_LANG, "en")}
        # [K1] 검색 착지 수요 허용목록 — 영문 트리에만 적용(국문은 네이버 주력이라 기준이 다르다).
        en_google_allow = load_en_search_demand() & en_doc_slugs
        a2_open_slugs = load_a2_clause_open()
        google_noindex_doc = {
            _lg: {d["slug"] for d in documents
                  if (_lg == DEFAULT_LANG or d["slug"] in en_doc_slugs)
                  and google_noindex_doc_page(d, _lg, dup_ratios_by_lang[_lg], en_google_allow)}
            for _lg in (DEFAULT_LANG, "en")}
        for _lg, _slugs in google_noindex_doc.items():
            for d in documents:
                if d["slug"] not in _slugs:
                    continue
                _mark_google_noindex(
                    _lg, f"findings/doc/{d['slug']}/",
                    "doc_thin" if is_thin_doc_page(d, _lg)
                    else "doc_dup" if is_duplicate_doc_page(d, dup_ratios_by_lang[_lg])
                    else "doc_en")

        for doc in documents:
            # sitemap 은 **데이터에서** 파생한다 — 렌더를 껐다고 URL 이 빠지면 테스트가 보는
            # sitemap 과 프로덕션 sitemap 이 달라져 골든 대조가 의미를 잃는다.
            doc_page = page(f"findings/doc/{doc['slug']}/")
            facet_paths.append((doc_page.site_path, doc["published_date"]))
            if not render_doc_pages:
                continue
            related = [{"slug": cat_slug_by_label[label], "label_ko": label}
                       for label in (doc.get("categories") or [])
                       if label in cat_slug_by_label]
            # 같은 업체의 다른 기록 — 표시명이 아니라 정규화 키로 묶는다. 최신 6건만
            # 보여준다(30건짜리 업체가 있어 전부 실으면 목록이 본문을 덮는다).
            siblings = [s for s in by_firm.get(doc.get("firm_key") or "", [])
                        if s["slug"] != doc["slug"]]
            siblings.sort(key=lambda x: (x["published_date"], x["slug"]), reverse=True)
            # 형제 링크의 날짜는 **그 링크가 여는 페이지의 제목과 같은 날짜**여야 한다 —
            # 목록에서 "2024-01-17"을 보고 눌렀는데 도착한 문서 제목이 "(2015-07-10)"이면
            # 같은 문서인지 의심하게 된다. 그래서 doc_display_date 를 그대로 쓴다.
            # (문서 목록 페이지 `/findings/docs/{기관}/{연도}/` 는 반대다 — 거기는 공개
            #  연도로 묶인 축이라 공개일이 맞고, 페이지 문구도 "…년에 공개한"이다.)
            same_firm = [{"slug": s["slug"], "published_date": doc_display_date(s),
                          "agency": s["agency"], "count": len(s["findings"]),
                          "stated_label": s.get("stated_label"),
                          # [이 실사 뒤 2026-12-25] 기관 대신 문서 종류(경고서한·483)와 그 날짜가 무슨 날인지를 적는다 —
                          # '이 실사 뒤'에 오른 서한이 여기에도 나오므로 같은 기록임을 알아보게 한다.
                          "kind": SAME_FIRM_KIND.get(s.get("source") or "", ""),
                          "dated": "inspected" if (s.get("inspection_date") or "").strip() else "published"}
                         for s in siblings[:6]]
            _after = aftermath_docs.get(doc["document_id"]) if doc.get("source") == "FDA 483" else None
            # [다국어 4단계] 언어 트리마다 한 장씩 — 뷰모델은 같고 **본문과 라벨만** 언어를
            # 따른다. 영어판은 원문이 실제로 영어인 문서에만 낸다(doc_is_english).
            for _lg, _mkpage, _emit, _tr in trees:
                if _lg != DEFAULT_LANG and doc["slug"] not in en_doc_slugs:
                    continue
                _pp = (doc_page if _lg == DEFAULT_LANG
                       else _mkpage(f"findings/doc/{doc['slug']}/"))
                # 용어 링크는 렌더 직전에 본문 조각별로 끼운다. `used` 가 페이지 단위라
                # 같은 용어가 여러 지적에 나와도 첫 곳 하나만 링크된다. 영어도 실제로
                # 난 `/en/glossary/{id}/`만 목적지로 삼는 같은 용어 정본을 쓴다.
                _index = term_link_index_by_lang.get(_lg, [])
                _sel = (select_doc_term_links(
                    doc, _index, term_doc_freq_by_lang.get(_lg, {}), lang=_lg)
                    if _index else [])
                _used: set[str] = set()
                _labels = agency_labels_by_lang[_lg]
                _similar_cases = doc_similar_view(
                    doc, similar_by_doc.get(doc["document_id"]), docs_by_id, _lg,
                    _doc_slugs_by_lang.get(_lg), _canonical_firm_key)
                _cited_clauses = doc_clause_view(
                    doc, clause_by_section_by_lang.get(_lg, {}), _lg,
                    clauses_by_doc.get(doc["document_id"]), hc_clause_counts_by_lang.get(_lg),
                    hc_by_section_by_lang.get(_lg), mfds_by_section_by_lang.get(_lg))
                # [12-15] 색인(noindex)·'본문에 적은 기준' 대체 판정은 **본문 cfr_refs 기준 그대로** 둔다 — DB 조항
                # 엣지를 화면에 더한 것이 구글 색인 정책(규칙 F·A2)을 조용히 바꾸지 않게. 바꿀지는 따로 정한다.
                _cited_clauses_body = doc_clause_view(doc, clause_body_by_section_by_lang.get(_lg, {}), _lg)
                # 분류 라벨은 **데이터에 한국어로** 실려 있고 템플릿이 그대로 찍는다 —
                # 언어 트리에 맞춰 뷰에서 번역한 사본을 넘긴다(정본 데이터는 무변형).
                _doc = doc if _lg == DEFAULT_LANG else {
                    **doc,
                    "categories": [_tr(c) for c in (doc.get("categories") or [])],
                    "findings": [{**f, "category_label_ko":
                                  _tr(f["category_label_ko"])
                                  if f.get("category_label_ko") else ""}
                                 for f in (doc.get("findings") or [])],
                }
                _shown = wl_reply_eval.shown_findings(_doc)
                if _shown is not _doc.get("findings"):
                    _doc = {**_doc, "findings": _shown}
                # [WL 해부 2026-10-31] 지적마다 한 번에 처리한다 — 용어 링크는 페이지에서
                # 첫 곳 하나라, 나눈 지적과 안 나눈 지적을 따로 돌리면 링크 위치가 바뀐다.
                _link = (lambda t: link_terms_in_text(t, _sel, _pp.rel_root, _used, lang=_lg))
                if doc.get("source") == "FDA Warning Letter":
                    _link = (lambda t: break_o_items(link_terms_in_text(t, _sel, _pp.rel_root, _used, lang=_lg)))
                _views = []
                for f in _doc.get("findings") or []:
                    _a = doc_finding_anatomy(doc, f, _lg, _link)
                    _views.append(_a if _a is not None else {"body": _link(finding_body(f, _lg))})
                _anat = _views if any("lead" in v for v in _views) else None
                _reply_eval = wl_reply_eval.view(doc, _lg, lambda t: _link(hide_reply_address(t)), _tr)
                # [UI 2단 2026-11-12] 관련 용어 칸 — 본문에 실제로 링크된 용어만(선정 순서).
                _doc_terms = [{"id": tid, "label": surface} for surface, tid in _sel
                              if tid in _used]
                _std_refs = ([] if (_similar_cases or _cited_clauses_body) else doc_standard_view(
                    doc, clause_text_views.get(_lg, clause_text_view_en),
                    clause_labels_by_lang.get(_lg, {})))
                _backlinks = build_backlink_panel(
                    "doc", doc.get("document_id", ""), index=card_issue_index,
                    lang=_lg,
                    issue_slugs=(all_issue_slugs if _lg == DEFAULT_LANG else en_brief_slugs),
                    rel_root=_pp.rel_root, tr=_tr,
                    ko_issue_slugs=(frozenset() if _lg == DEFAULT_LANG else all_issue_slugs),
                    ko_root=("" if _lg == DEFAULT_LANG else _pp.asset_root))
                # [구글 유입 2026-11-27] 영문 문서에 GRM 덧붙임이 하나도 없으면(규칙 F) 구글만 뺀다.
                _doc_bare = (_lg != DEFAULT_LANG and doc["slug"] not in en_google_allow
                             and not doc_has_grm_addition(
                    _similar_cases, _cited_clauses_body, _std_refs, _doc_terms, _backlinks))
                if _doc_bare and doc["slug"] not in google_noindex_doc[_lg]:
                    _mark_google_noindex(_lg, f"findings/doc/{doc['slug']}/", "doc_bare")
                # [구글 회복 2026-12-11 규칙 A2] 국문: 한 단계 큰 얇음 + 강한 GRM 블록 없음. 메타·sitemap 이 이 값 하나를 본다.
                _doc_gist_view = (doc_gist.view(doc, doc_gists) if _lg == DEFAULT_LANG else None)
                _doc_a2 = (doc["slug"] not in google_noindex_doc[_lg]
                           and doc_a2_noindex(doc, _lg, _similar_cases, _cited_clauses_body, _doc_gist_view))
                if _doc_a2 and a2_clause_open(doc, _lg, _cited_clauses, a2_open_slugs):
                    _doc_a2 = False   # [A2 개방 표본 12-16] 고정 목록 — 조항 블록이 선 문서만
                    google_noindex_counts[f"doc_a2_open:{_lg}"] = google_noindex_counts.get(f"doc_a2_open:{_lg}", 0) + 1
                if _doc_a2:
                    _mark_google_noindex(_lg, f"findings/doc/{doc['slug']}/", "doc_a2")
                _emit("findings_doc.html", _pp,
                    next_strip=True,  # [1안 2026-11-10] 본문 끝 '다음으로 볼 것'(base.html)
                    doc_terms=_doc_terms,
                    page_title=_tr("{title} · GRM",
                                   title=doc_titles_by_lang[_lg][doc["slug"]]),
                    nav_active="findings",
                    description=doc_page_description(doc, doc_agency_labels, _tr),
                    # [B2] 화면 빵부스러기와 동일(findings_doc.html: 홈 › 찾아보기 ›
                    # 공개 문서 › 업체명). 이 4천 장이 SERP 에서 날 슬러그를 보이던 자리다.
                    # [B2] 마크업은 **화면 빵부스러기와 같은 순서·같은 이름**이어야 한다(구글 요건).
                    # [경로 보강 2026-12-02] 찾아보기에 없는 '지적사항 검색 › 규제기관별' 대신
                    # 찾아보기 고리 + '공개 문서'(언어 공통).
                    json_ld=_pp.breadcrumb_json_ld([
                        (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                        (_tr("공개 문서"), "findings/docs/"),
                        (doc["firm_name"], "")]),
                    doc=_doc, agency_labels=_labels,
                    # [신뢰 신호 2026-12-11] 'GRM 수록 기준일' — 스냅샷 재측정일(문서별 수집일은 데이터에 없다).
                    measured_on=docs_data.get("measured_on", ""),
                    google_noindex=(doc["slug"] in google_noindex_doc[_lg]) or _doc_bare or _doc_a2,
                    source_label=doc_heading_label(doc, _tr),
                    # [실사관 표기 · 정적 문서 페이지 2026-08-31] 최대 3명 + "외 N명"
                    # 조립된 표시 문자열(빈 값이면 템플릿이 행 자체를 렌더하지 않는다).
                    inspector_line=doc_inspector_line(doc, _tr),
                    mfds_attendees=doc_mfds_attendees(doc),
                    # ★없는 페이지로 보내지 않는다 — 분류 모음은 아직 한국어 트리에만
                    #   있다. 영어판에서는 그 링크를 만들지 않고, 같은 업체 기록은
                    #   **영어로 낸 문서만** 남긴다.
                    related_categories=(related if _lg == DEFAULT_LANG else []),
                    same_firm=(same_firm if _lg == DEFAULT_LANG else
                               [s for s in same_firm if s["slug"] in en_doc_slugs]),
                    # 경고서한은 그 언어 트리에 우리 문서가 있으면 그리로, 없으면 FDA 원문으로 보낸다.
                    aftermath_rows=(doc_aftermath.rows(
                        _after, _tr,
                        letter_href=lambda u, _lg=_lg: (
                            f"findings/doc/{_s}/" if (_s := wl_slug_by_tail.get(doc_aftermath.tail(u)))
                            and _s in _doc_slugs_by_lang[_lg] else u),
                        alert_href=lambda no: f"findings/import-alerts/?alert={no}" if no in ia_alert_nos else "")
                        if _after else []),
                    finding_bodies=(None if _anat else [v["body"] for v in _views]),
                    # [WL 해부 2026-10-31] 경고서한은 회신·판단·요구로 나눠 그린다. 나눈
                    # 지적이 하나도 없으면 None → 템플릿은 종전 문단만 낸다(바이트 불변).
                    finding_anatomies=_anat,
                    reply_eval=_reply_eval,
                    finding_nos=finding_order.numbers(doc),
                    # [B1] 이 업체의 정적 페이지가 있으면 그리로(색인 가능·팔로우),
                    # 없으면 종전대로 조회 화면으로(nofollow) — 템플릿이 가른다.
                    # [다국어] 그 언어 트리에 있는 것만 잇는다(_firm_slug_for).
                    firm_page_slug=_firm_slug_for(doc, _lg),
                    doc_gist=_doc_gist_view,
                    similar_cases=_similar_cases,
                    # [UI 2단 2026-11-12] 483 '구체 내용' — 본문은 런타임(doc-detail.js)이
                    # findings 의 상세 칸을 읽어 붙인다(파일에 싣지 않는다 — 국문만 830만 자).
                    detail_runtime=(doc.get("source") == "FDA 483"),
                    # [영문 483 정적 상세 2026-12-14 · 대표 결정] 영문은 상세를 HTML 에 직접 싣는다
                    # (검색엔진이 본다). 정적으로 실린 지적은 런타임이 다시 붙이지 않는다(.fd-detail 검사).
                    # 국문은 종전대로 런타임(detail_text_ko). 구글 개방 판정은 이 값을 보지 않는다(K1 4주 뒤 별도 결정).
                    static_details=(doc_static_details(_doc, finding_details_en, partial_detail_ids)
                                    if _lg != DEFAULT_LANG and doc.get("source") == "FDA 483"
                                    else None),
                    detail_partial_ids=sorted(
                        f["finding_id"] for f in (doc.get("findings") or [])
                        if f.get("finding_id") in partial_detail_ids),
                    cited_clauses=_cited_clauses,
                    clause_peers=doc_clause_peers(doc, _cited_clauses, clause_by_slug_by_lang.get(_lg, {}),
                                                  docs_by_id, _doc_slugs_by_lang.get(_lg), _canonical_firm_key),
                    standard_refs=_std_refs,
                    backlinks=_backlinks,
                )

        # [B1] 업체 페이지. sitemap 은 **데이터에서** 파생하고(렌더 스위치와 무관),
        # 실제 렌더는 문서 페이지와 같은 스위치를 탄다 — 이 페이지로 들어오는 링크가
        # 문서 상세에 있으므로, 문서 페이지를 끈 빌드에서 이것만 쓰면 고아가 된다.
        for fp in firm_pages:
            facet_paths.append((page(f"findings/firm/{fp['slug']}/").site_path,
                                fp["last_seen"]))
        # [구글 품질 1단계] 얇은 업체(규칙 C) — 페이지 메타와 같은 술어(is_thin_firm_page).
        for _lg, _fps in ((DEFAULT_LANG, firm_pages), ("en", en_firm_pages)):
            for fp in _fps:
                if google_noindex_firm_page(fp, _lg):
                    _mark_google_noindex(_lg, f"findings/firm/{fp['slug']}/",
                                         "firm_thin" if is_thin_firm_page(fp, _lg) else "firm_en")
        # [수입경보 1단계 2026-11-10] 업체 페이지 상단 표시. 매칭은 **업체 정본 키의 전체 문서
        # 표기명**으로 한 번만 한다(영어판도 같은 결과 — 언어 트리가 매칭을 바꾸면 안 된다).
        # 스냅샷이 없으면 빈 dict → 표시 없음(빌드 계속).
        _ia_snapshot = load_import_alerts(IMPORT_ALERTS_FILE) if render_doc_pages else None
        _ia_index = build_import_alert_index(_ia_snapshot)
        import_alerts_by_key = {
            fp["key"]: firm_import_alerts((d.get("firm_name") for d in _firms["by_firm_all"].get(fp["key"], [])),
                                          _ia_index)
            for fp in firm_pages} if _ia_index else {}
        import_alerts_on = (_ia_snapshot or {}).get("measured_on", "")
        if _ia_index:
            # [두 화면 맞추기 2026-12-28] 조회 화면(firm.js)도 위 매칭 결과를 읽는다 — 등재일·등재 유무가 갈리지 않게.
            _write_json(dist_assets / "firm-alerts.json", import_alerts_page.firm_alerts_asset(
                _ia_snapshot, import_alerts_by_key, FIRM_KEY_ALIASES,
                firm_record_pairs(lambda k: len(_firms["by_firm_all"].get(_canonical_firm_key(k), [])))))
            written.append("assets/firm-alerts.json")
        _gmp_snapshot = load_mfds_gmp_certs(MFDS_GMP_CERT_FILE) if render_doc_pages else None
        gmp_certs_on = (_gmp_snapshot or {}).get("measured_on", "")
        _names_ko = firm_screen_names_ko()
        gmp_certs_by_key = firm_gmp_current(firm_gmp_cert_index(_gmp_snapshot, _canonical_firm_key), gmp_certs_on)
        if render_doc_pages:
            for _lg, _fps in ((DEFAULT_LANG, firm_pages), ("en", en_firm_pages)):
                for fp in sorted(_fps, key=lambda f: f["slug"]):
                    for a in import_alerts_by_key.get(fp["key"], []):
                        if _lg != DEFAULT_LANG and _HANGUL_RE.search(a["firm_name"] + a["place"]):
                            continue
                        if a["listing_key"]:
                            ia_firm_slugs[_lg].setdefault(a["listing_key"], fp["slug"])
        if render_doc_pages:
            # [다국어 2026-09-04] 언어 트리마다 한 장씩. 뷰모델 구조는 같고 **집계는 그
            # 트리의 문서 집합에서** 나온다(firm_page_view). 분류 칩은 데이터에 한국어로
            # 실려 있어 뷰에서 번역한 사본을 넘긴다 — 정본 데이터는 무변형(문서 페이지와
            # 같은 규율).
            for _lg, _mkpage, _emit, _tr in trees:
                for fp in (firm_pages if _lg == DEFAULT_LANG else en_firm_pages):
                    # ★문서 행의 **분류 라벨과 대표 발췌**도 언어를 탄다. 종전 템플릿은
                    #   발췌를 `d.findings[0].text_ko` 로 못박아 두어, 영어 페이지에
                    #   한국어 한 문장이 그대로 실렸다(실측). 뷰에서 정해 넘긴다 —
                    #   템플릿이 데이터에 손을 뻗으면 언어를 알 방법이 없다.
                    _fp = {**fp, "documents": [
                        {**d,
                         "categories": [_tr(c) for c in (d.get("categories") or [])],
                         "excerpt": (finding_body(d["findings"][0], _lg)
                                     if d.get("findings") else
                                     # 업체 기록 행: 대표 문장(국문 원본)은 한국어 트리에만.
                                     (d.get("gist") or "" if _lg == DEFAULT_LANG else ""))}
                        for d in fp["documents"]],
                        "categories": [_tr(c) for c in fp["categories"]]}
                    _fp["groups"] = firm_doc_groups(_fp["documents"])
                    firm_page = _mkpage(f"findings/firm/{fp['slug']}/")
                    _name_ko = _names_ko.get(fp["key"], "") if _lg == DEFAULT_LANG else ""
                    _full_name = f"{_name_ko} {fp['name']}".strip()  # 제목·길 안내: 국문 이름 먼저
                    _emit("findings_firm_page.html", firm_page,
                         next_strip=True,  # [1안 2026-11-10] 본문 끝 '다음으로 볼 것'(base.html)
                         page_title=_tr("{name} 지적사항 이력 · GRM", name=_full_name),
                         nav_active="findings",
                         description=_tr(
                             "{name}의 공개 문서 {d}건에서 확인된 지적 {n}건을 우리말로"
                             " 정리했습니다({y1}~{y2}).",
                             name=fp["name"], d=f"{fp['doc_count']:,}",
                             n=f"{fp['finding_count']:,}",
                             y1=fp["first_seen"][:4], y2=fp["last_seen"][:4]).replace(
                                 f"({fp['first_seen'][:4]}~{fp['first_seen'][:4]})",
                                 f"({fp['first_seen'][:4]})"),
                         # [B2] 화면 빵부스러기와 동일(findings_firm_page.html).
                         json_ld=firm_page.breadcrumb_json_ld([
                             (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                             (_tr("업체"), "findings/firm/"), (_full_name, "")]),
                         firm=_fp, agency_labels=agency_labels_by_lang[_lg],
                         firm_name_ko=_name_ko,
                         google_noindex=google_noindex_firm_page(fp, _lg),
                         similar_firms=firm_similar_view(
                             [d for d in fp["documents"] if d.get("slug")],
                             similar_by_doc, docs_by_id, _lg,
                             _doc_slugs_by_lang.get(_lg), _canonical_firm_key,
                             lambda t, _l=_lg: _firm_slug_for(t, _l)),
                         # 원천(FDA)은 영문이다. 그래도 영어 트리에는 한글이 섞인 행을 싣지 않는다.
                         import_alerts=[
                             a for a in import_alerts_by_key.get(fp["key"], [])
                             if _lg == DEFAULT_LANG
                             or not _HANGUL_RE.search(a["firm_name"] + a["place"])],
                         import_alerts_on=import_alerts_on,
                         # [식약처 GMP 적합판정 2026-11-11] 원천 값이 한국어라 한국어 트리에만.
                         gmp_certs=(gmp_certs_by_key.get(fp["key"], [])
                                    if _lg == DEFAULT_LANG else []),
                         gmp_certs_on=gmp_certs_on,
                         # [FDA 지적 조항 × 업체 2026-11-10] 원천(FDA)이 영문이라 두 트리 같은 값.
                         fda_cit=clause_firms_page.firm_view(
                             firm_cit_sites.get(fp["key"], []), _cf_snapshot or {}),
                         clause_slugs={c["slug"] for c in (
                             clause_views if _lg == DEFAULT_LANG else clause_views_en)},
                         measured_on=docs_data.get("measured_on", ""),
                         min_findings=docs_data.get("min_findings"))

        # [지식 그래프 내보내기 2026-11-04] `graph/` 공개 정적 파일(노드·엣지 jsonl + manifest).
        # 문서 페이지와 같은 입력(역색인·용어 선정·업체 정본 키)을 재사용한다. 테스트 속도
        # 스위치(render_doc_pages=False)에서는 문서 입력이 없는 것과 같아 만들지 않는다.
        if render_doc_pages:
            _g_index = term_link_index_by_lang.get(DEFAULT_LANG, [])
            _g_freq = term_doc_freq_by_lang.get(DEFAULT_LANG, {})
            _g_rows = graph_export.build_graph(
                documents=documents,
                brief_slugs=all_issue_slugs, en_brief_slugs=en_brief_slugs,
                card_issue_index=card_issue_index, en_doc_slugs=en_doc_slugs,
                glossary_terms=glossary_terms or [], term_ids_with_pages=glossary_term_ids,
                doc_term_ids=lambda d: [tid for _s, tid in (
                    select_doc_term_links(d, _g_index, _g_freq, lang=DEFAULT_LANG)
                    if _g_index else [])],
                firm_page_slug_by_key=firm_page_slug_by_key,
                canonical_firm_key=_canonical_firm_key,
                cfr_section_of=_cfr_section_of,
                clause_slugs=clause_slugs, clause_slug_of=clause_slug,
                gmp_new_firms=[r for r in ((_gmp_snapshot or {}).get("new_firms") or [])
                               if isinstance(r, dict)])
            _g_errs = graph_export.validate_graph(_g_rows)
            if _g_errs:
                raise RuntimeError("graph/ 가드 위반 %d건: %s" % (len(_g_errs), _g_errs[:5]))
            _g_built = max([docs_data.get("measured_on") or ""] + sorted(all_issue_slugs)[-1:])
            written.extend(graph_export.write_graph(
                out_dir, graph_export.graph_files(_g_rows, built_at=_g_built)))

    # [수입경보 2단계 2026-11-10] FDA 수입경보(66-40·66-41) 전체 목록 — ko·en 같은 함수.
    # 서버가 전 행을 HTML 로 낸다(검색엔진이 읽는다). 필터·검색은 인라인 스크립트가 행을 숨길 뿐.
    if import_alerts_data:
        for _lg, _pg, _em, _tr in trees:
            _iav = import_alerts_page.list_view(import_alerts_data, tr=_tr, lang=_lg,
                                                firm_slugs=ia_firm_slugs.get(_lg))
            _iap = _pg(import_alerts_page.ROUTE)
            _em("findings_import_alerts.html", _iap,
                page_title=_tr("FDA 수입경보 대상 업체 · GRM"),
                nav_active="findings",
                # 검색 결과에 뜨는 "오른 제조소 N곳" — 해제된 곳을 세지 않는다.
                description=_tr(IMPORT_ALERTS_DESCRIPTION, n=f"{_iav['active']:,}",
                                k=f"{_iav['korea_active']:,}"),
                json_ld=_iap.breadcrumb_json_ld([
                    (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                    (_tr("FDA 수입경보"), "")]),
                ia=_iav,
            )
        facet_paths.append((import_alerts_page.ROUTE, import_alerts_data["measured_on"]))

    # [FDA 지적 조항 × 업체 전체 목록 2026-11-10] 전 제조소 서버 렌더. 업체 링크 = 조항 페이지 블록과 같은
    # 매칭(그 언어 트리에 선 페이지만), 조항 링크 = 그 언어 트리에 선 조항 페이지만.
    if citation_firms_data:
        for _lg, _pg, _em, _tr in trees:
            _cfv = citation_firms_page.list_view(
                citation_firms_data, tr=_tr, lang=_lg,
                site_slugs={k: v for k, v in cf_site_slugs.items()
                            if _lg == DEFAULT_LANG or v in cf_en_ok_slugs},
                clause_slugs=(clause_slugs if _lg == DEFAULT_LANG
                              else {c["slug"] for c in clause_views_en}),
                clause_slug=clause_slug)
            _cfp = _pg(citation_firms_page.ROUTE)
            _em("findings_citation_firms.html", _cfp,
                page_title=_tr("많이 인용된 조항 제조소 전체 목록 · GRM"),
                nav_active="findings",
                description=_tr(CITATION_FIRMS_DESCRIPTION, n=f"{_cfv['total']:,}"),
                json_ld=_cfp.breadcrumb_json_ld([
                    (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                    (_tr("많이 인용된 조항"), "findings/citations/"),
                    (_tr("조항별 지적 제조소"), "")]),
                cf=_cfv,
            )
        facet_paths.append((citation_firms_page.ROUTE, citation_firms_data["as_of"]))

    # [기준 조항 원문 2026-11-15] /clauses/ 색인·문서 목차·조항 페이지 — ko·en 같은 함수(두 벌 금지).
    # 본문은 영어 원문 그대로라 두 트리가 같은 경로를 낸다(en_paths 는 위에서 같은 뷰로 선언).
    # sitemap lastmod 는 비운다 — 조항에는 개정일 필드가 없고, 수집일은 수정일이 아니다(지어낸 날짜 금지).
    # [구글 품질 2단계 2026-11-20] 21 CFR 조항마다 "이 조항을 인용한 지적" — 언어마다 그 트리에 문서
    # 페이지가 있는 문서만 센다. 렌더와 sitemap 판정(바로 아래 D·E 루프)이 같은 값을 본다.
    _ct_cites = clause_text_cites(docs_data, clause_text_views)
    # [구글 품질 1단계] 조항 D·E — sitemap 제외 집합은 렌더 루프 밖에서 같은 술어로 채운다
    # (영문 트리 경로는 en_paths 로 sitemap 에 들어가므로 언어마다 따로 센다).
    # 조항 페이지를 쓰기 **전에** 정한다 — 그래야 hreflang 을 걷은 채로 한 번만 쓴다.
    for _lg in (DEFAULT_LANG, "en"):
        _gn_terms = clause_text_page.terms_by_href(
            clause_text_views[_lg], glossary_terms or [], _lg)
        _gn_cases = (clause_slugs if _lg == DEFAULT_LANG
                     else {c["slug"] for c in clause_views_en})
        for _d, _c in clause_text_page.pages(clause_text_views[_lg]):
            _gn_n = (_ct_cites[_lg].get(_c["href"]) or {}).get("documents", 0)
            _gn_sec = _c["number"] if _d["source_key"] == "cfr21" else ""
            _gn_case = (f"findings/clause/{clause_slug(_gn_sec)}/"
                        if _gn_sec and clause_slug(_gn_sec) in _gn_cases else "")
            _why = clause_text_page.google_noindex_reason(
                _d, _c, _lg, _gn_n,
                bare=not clause_text_page.has_grm_addition(
                    _gn_n, _gn_terms.get(_c["href"]), _gn_case,
                    _ct_extra[_lg]["key_terms"].get(_c["href"]),
                    _ct_extra[_lg]["topic_cases"].get(_c["href"]),
                    _ct_extra[_lg]["counterparts"].get(_c["href"])),
                grm_prose=bool(_ct_extra[_lg]["key_terms"].get(_c["href"])))
            if _why:
                _mark_google_noindex(_lg, _c["href"], f"clause_{_why}")
    if clause_text_view["sources"]:
        _ct_tooltip_definitions, _ct_tooltip_surfaces = _clause_tooltip_once()
        _ct_asset_versions = {name: _asset_ver(name) for name in ("clause_find.js", "clause_tooltip.js")}
        # [조항별 결과 통계 후속] 21 CFR 원문 페이지에도 같은 블록 — 스냅샷·뷰는 조항 페이지와 같은 것을 재사용
        # (새 계산 없음). 조항 페이지와 같은 스위치(render_doc_pages)·같은 로더라 스냅샷이 없거나 표본 30 미만이면 출력 0.
        _ct_outcome_snapshot = clause_outcome_page.load_snapshot() if render_doc_pages else None
        _ct_watch = load_clause_watch()
        for _lg, _pg, _em, _tr in trees:
            _ctv = clause_text_views.get(_lg, clause_text_view_en)
            if not _ctv["sources"]:
                continue
            _ct_cases = clause_slugs if _lg == DEFAULT_LANG else {c["slug"] for c in clause_views_en}
            _ct_terms = clause_text_page.terms_by_href(_ctv, glossary_terms, _lg)
            _ct_cite = _ct_cites.get(_lg) or {}
            _ct_labels = {k: _tr(v) for k, v in _clause_agency_labels.items()}
            # [규정·조항 2026-12-22 · 대표 승인 A안] 색인(/clauses/)은 내지 않는다 — /library/ 가 기관별로
            #   조항 원문을 잇고, 옛 주소는 RETIRED_PAGE_REDIRECTS 가 301 로 넘긴다.
            for _sv in _ctv["sources"]:
                for _d in _sv["docs"]:
                    _dp = _pg(_d["path"])
                    _em("clauses_doc.html", _dp,
                        page_title=_tr("{code} 조항 원문 · GRM", code=_d["code"]),
                        nav_active="findings",
                        description=_tr(CLAUSES_DOC_DESCRIPTION, code=_d["code"],
                                        title=_d["title"], n=f"{_d['n_pages']:,}"),
                        json_ld=_dp.breadcrumb_json_ld([
                            (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                            (_tr("규정·조항"), "library/"), (_d["code"], "")]),
                        doc=clause_front_rows(_d),
                        guideline_links=_gb_back[_lg][1].get(_d["path"]) or [],
                    )
            for _d, _c in clause_text_page.pages(_ctv):
                _cp = _pg(_c["href"])
                _source_lang = _d["source"]["lang"]
                _used: dict[str, set[str]] = {lg: set() for lg in SUPPORTED_LANGS}
                _ko_paras = clause_term_paragraphs(
                    clause_blank_tables(_c["ko_paras"], _c["ko_tables"]), _ct_tooltip_surfaces[DEFAULT_LANG], _ct_tooltip_definitions[DEFAULT_LANG],
                    _cp.rel_root, _used[DEFAULT_LANG], DEFAULT_LANG) if _lg == DEFAULT_LANG else []
                # 표가 될 문단은 용어 표시에서 뺀다(첫 등장 한 번뿐인 용어 표시를 표가 써 버리지 않게).
                _paras = clause_term_paragraphs(
                    clause_blank_tables(_c["paras"], _c["tables"]), _ct_tooltip_surfaces.get(_source_lang, []),
                    _ct_tooltip_definitions.get(_source_lang, {}), _cp.rel_root,
                    _used.get(_source_lang, set()), _source_lang)
                _head_src, _head_ko = clause_text_page.entry_head_lengths(_d["source_key"], _d["key"], _c)
                _paras = clause_bold_heads(_paras, _head_src)
                _ko_paras = clause_bold_heads(_ko_paras, _head_ko) if _ko_paras else _ko_paras
                _sec = _c["number"] if _d["source_key"] == "cfr21" else ""
                _cite = _ct_cite.get(_c["href"])
                _cases_href = (f"findings/clause/{clause_slug(_sec)}/"
                               if _sec and clause_slug(_sec) in _ct_cases else "")
                _kt = _ct_extra[_lg]["key_terms"].get(_c["href"]) or []
                _tc = _ct_extra[_lg]["topic_cases"].get(_c["href"]) or []
                _cps = _ct_extra[_lg]["counterparts"].get(_c["href"]) or []
                _ct_gni = clause_text_page.google_noindex_reason(
                    _d, _c, _lg, (_cite or {}).get("documents", 0),
                    bare=not clause_text_page.has_grm_addition(
                        (_cite or {}).get("documents", 0),
                        _ct_terms.get(_c["href"]), _cases_href, _kt, _tc, _cps),
                    grm_prose=bool(_kt))
                _em("clause_text.html", _cp,
                    page_title=_tr("{code} 원문 · GRM",
                                   code=" ".join(filter(None, (_c["code"], clause_title_subject(_c, _lg))))),
                    nav_active="findings",
                    description=clause_text_description(_c, _d, _tr),
                    json_ld=build_clause_json_ld(_cp.breadcrumb_json_ld([
                        (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                        (_tr("규정·조항"), "library/"),
                        (_d["code"], _d["path"]), (_c["number"], "")]),
                        _cp.canonical, _lg, _c, _d,
                        clause_check_status.lookup(_d["source_key"], _d["key"])),
                    doc=_d, clause=_c, ko_paragraphs=_ko_paras, source_paragraphs=_paras,
                    ko_rows=clause_place_tables(clause_para_rows(_ko_paras), _c["ko_paras"], _c["ko_tables"]) if _ko_paras else [],
                    source_rows=clause_place_tables(clause_para_rows(_paras), _c["paras"], _c["tables"]),
                    clause_asset_versions=_ct_asset_versions,
                    cases_href=_cases_href,
                    terms=_ct_terms.get(_c["href"]) or [],
                    key_terms=_kt, topic_cases=_tc, counterparts=_cps,
                    cite=_cite, agency_labels=_ct_labels,
                    outcome=clause_outcome_page.clause_view(_ct_outcome_snapshot, _sec) if _sec else None,
                    response_cases=response_cases_page.clause_view(response_cases, _sec, _lg),
                    google_noindex=bool(_ct_gni),
                    topic_links=monthly_topic_clause_links.get(_lg, {}).get(_c["href"]) or [],
                    clause_watch=clause_watch_key(_c["href"], _ct_watch),
                )
        for _path in sorted(clause_text_page.tree_paths(clause_text_view) - {clause_text_page.ROUTE}):
            facet_paths.append((page(_path).site_path, ""))

    # [용어→조항 2026-12-17] 조항 페이지가 다 써졌다 — 그 페이지들이 실제로 건 용어 링크를 읽어 용어 카드에 되돌려 싣는다.
    _gt_labels: dict[str, dict[str, dict[str, str]]] = {}
    for _lg, _ctv_l, _cvs, _trl in ((DEFAULT_LANG, clause_text_view, clause_views, tr),
                                    ("en", clause_text_view_en, clause_views_en, en_tr)):
        _lab: dict[str, dict[str, str]] = {}
        for _d, _c in clause_text_page.pages(_ctv_l):
            _lab[_c["href"]] = {"group": _d["code"], "code": _c["code"],
                                "title": (_c.get("title_ko") or _c["title"]) if _lg == DEFAULT_LANG else _c["title"]}
        for _cv in _cvs:
            _lab[f"findings/clause/{_cv['slug']}/"] = {
                "group": _trl("조항별 지적사례"), "code": _cv["code"], "title": _cv.get("title_en") or ""}
        _gt_labels[_lg] = _lab
    _gt_links = {
        _lg: glossary_clause_links.invert(glossary_clause_links.scan_clause_pages(
            out_dir, written, "" if _lg == DEFAULT_LANG else "en/", set(_gt_labels[_lg]),
            clause_page_terms))
        for _lg in (DEFAULT_LANG, "en")}
    for _fn, _lg, _tid, _tpl, _pp, _ctx in _gt_deferred:
        _fn(_tpl, _pp, clause_links=glossary_clause_links.groups_for_term(
            _gt_links[_lg].get(_tid) or [], _gt_labels[_lg]),
            guideline_links=_gb_back[_lg][0].get(_tid) or [], **_ctx)

    # [해외 지적 사례 전체 2026-11-10] 기관별 전체 목록(전 행 서버 렌더 — 필터는 인라인 스크립트가 숨길 뿐)
    # + MHRA 조항 집계표. ko·en 같은 함수, 본문은 원문(영어) 그대로.
    if deficiency_cases_data:
        _dc_tabs = [{"key": k, "route": r} for k, r in deficiency_cases_page.ROUTES.items()
                    if r in en_paths]
        _dc_cc = deficiency_cases_page.clause_counts_view(deficiency_cases_data)
        for _lg, _pg, _em, _tr in trees:
            for _ag in ("PMDA", "MHRA"):
                _dcv = deficiency_cases_page.cases_view(deficiency_cases_data, _ag, _dc_labels, _lg)
                if not _dcv:
                    continue
                _dcp = _pg(deficiency_cases_page.ROUTES[_ag])
                _em("findings_examples_cases.html", _dcp,
                    page_title=(_tr("일본 PMDA 실사 지적 사례 전체 · GRM") if _ag == "PMDA"
                                else _tr("영국 MHRA 실사 지적 사례 전체 · GRM")),
                    nav_active="findings",
                    description=_tr(DEFICIENCY_CASES_DESCRIPTION[_ag], n=f"{_dcv['total']:,}"),
                    json_ld=_dcp.breadcrumb_json_ld([
                        (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                        (_tr("지적 사례"), "findings/examples/"), (_ag, "")]),
                    dc=_dcv, dc_tabs=_dc_tabs, dc_on=_ag, dc_credit=deficiency_cases_page.CREDIT,
                )
                if _lg == DEFAULT_LANG:
                    facet_paths.append((_dcp.site_path, _dcv["measured_on"]))
            if _dc_cc:
                _dcp = _pg(deficiency_cases_page.ROUTES["MHRA_DATA"])
                _em("findings_examples_mhra_data.html", _dcp,
                    page_title=_tr("MHRA 실사에서 인용된 EU GMP 조항 · GRM"),
                    nav_active="findings",
                    description=_tr(DEFICIENCY_CASES_DESCRIPTION["MHRA_DATA"],
                                    n=f"{_dc_cc['rows_total']:,}"),
                    json_ld=_dcp.breadcrumb_json_ld([
                        (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                        (_tr("지적 사례"), "findings/examples/"), (_tr("MHRA 조항별 집계"), "")]),
                    cc=_dc_cc, dc_tabs=_dc_tabs, dc_on="MHRA_DATA", dc_credit=deficiency_cases_page.CREDIT,
                )
                if _lg == DEFAULT_LANG:
                    facet_paths.append((_dcp.site_path, _dc_cc["measured_on"]))

    # [실사 대비 노트 2026-11-15] 목록 1장 + 노트마다 1장, ko·en 같은 함수. 언어는 뷰가 정한다.
    # 문서 링크는 그 트리에 문서 페이지가 실제로 서는 것만(영어판은 원문이 영어인 문서만) —
    # 없으면 출처를 글자로만 적는다(깨진 링크 금지).
    if inspection_notes:
        _in_by_id = {n["id"]: n for n in inspection_notes}
        _in_docs = {d["document_id"]: d["slug"]
                    for d in (docs_data or {}).get("documents", []) if d.get("document_id")}
        _in_terms = {t["id"]: t for t in (glossary_terms or [])}
        for _lg, _pg, _em, _tr in trees:
            _in_slugs = (_in_docs if _lg == DEFAULT_LANG
                         else {k: v for k, v in _in_docs.items() if v in en_doc_slugs})
            _in_term_labels = {tid: (t.get(f"term_{_lg}") or t.get("term_ko") or tid)
                               for tid, t in _in_terms.items()
                               if _lg == DEFAULT_LANG or f"glossary/{tid}/" in en_paths}
            _in_sources = {s: (_tr(INSPECTION_NOTE_SOURCE_LABELS[s])
                               if s in INSPECTION_NOTE_SOURCE_LABELS else s)
                           for s in inspection_notes_page.SOURCES}
            _inp = _pg(inspection_notes_page.ROUTE)
            _em("inspection_notes.html", _inp,
                page_title=_tr("실사 대비 노트 · GRM"),
                nav_active="browse",
                description=_tr(INSPECTION_NOTES_DESCRIPTION),
                json_ld=_inp.breadcrumb_json_ld([
                    (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"), (_tr("실사 대비 노트"), "")]),
                groups=inspection_notes_page.index_view(inspection_notes, _lg),
            )
            if _lg == DEFAULT_LANG:
                facet_paths.append((_inp.site_path, max(n["as_of"] for n in inspection_notes)))
            for _note in inspection_notes:
                _inq = _note[f"search_q_{_lg}"]
                _inv = inspection_notes_page.note_view(
                    _note, _lg, doc_slugs=_in_slugs, notes_by_id=_in_by_id,
                    glossary_terms=_in_term_labels, source_labels=_in_sources,
                    # 용어사전 사례 링크와 같은 꼴(본문 전용 검색 `&text=1`).
                    search_href=f"findings/index.html?q={_url_quote(_inq, safe='')}&text=1",
                    abs_url=lambda path, _l=_lg: PagePath(path, _l).canonical,
                    copy_labels={"name": _tr("실사 대비 노트"), "as_of": _tr("기준일")},
                )
                _inpp = _pg(_inv["path"])
                _em("inspection_note.html", _inpp,
                    page_title=_tr("{title} 실사 대비 노트 · GRM", title=_inv["title"]),
                    nav_active="browse",
                    description=_tr(INSPECTION_NOTE_DESCRIPTION, title=_inv["title"]),
                    json_ld=_inpp.breadcrumb_json_ld([
                        (_tr("홈"), "/"), (_tr("찾아보기"), "browse/"),
                        (_tr("실사 대비 노트"), inspection_notes_page.ROUTE), (_inv["title"], "")]),
                    note=_inv,
                    # 한국어판 인용은 번역문, 영어판 인용은 원문이라 고지문이 다르다.
                    notice=(_tr("AI 가 공개 지적을 묶어 정리하고 사람이 확인했습니다. 인용문은 지적 번역문 "
                                "그대로이며, (b)(4) 는 원문에서 가려진 부분입니다. 기준일 {as_of}.",
                                as_of=_inv["as_of"])),
                )
                if _lg == DEFAULT_LANG:
                    facet_paths.append((_inpp.site_path, _note["as_of"]))

    # [월간 주제 모음 2026-12-11] 영어 트리에만 — 주제 색인 1장 + 임계를 넘은 달마다 1장. sitemap 은 영어 경로로
    # 올린다(lastmod = 그 달 지적의 마지막 공개일 — 데이터의 실제 날짜).
    for _mv in monthly_topic_views:
        _mix = _mv["index"]
        _mixp = en_page(_mix["path"])
        en_emit("monthly_topics_index.html", _mixp,
                page_title=_mix["title_tag"], nav_active="browse", description=_mix["description"],
                json_ld=_mix["json_ld"], ix=_mix)
        facet_paths.append((_mixp.site_path, max(m["lastmod"] for m in _mv["months"])))
        for _mm in _mv["months"]:
            _mmp = en_page(_mm["path"])
            en_emit("monthly_topic.html", _mmp,
                    page_title=_mm["title_tag"], nav_active="browse", description=_mm["description"],
                    json_ld=_mm["json_ld"], m=_mm)
            facet_paths.append((_mmp.site_path, _mm["lastmod"]))

    # 주간 퀴즈(트랙 C) — quiz_bank.json(정본)의 전 문항을 결정론 embed. "이번 주" 선택은
    # 렌더러가 하지 않고(now() 금지) 클라이언트 assets/quiz.js 가 ISO 주차 키로 결정론 회전
    # 선택한다(같은 주 = 전 직원 동일 세트). 파일 부재 시 조용히 생략.
    # (정본 로드는 위 en_paths 확정 자리에서 이미 했다 — 같은 값을 두 번 읽지 않는다.)
    if quiz_bank:
        emit("quiz.html", page("quiz/"),
            auto_crumbs=[(tr("홈"), ""), (tr("찾아보기"), "browse/"), (tr("주간 퀴즈"), None)],
            page_title=tr("주간 퀴즈 · GRM"),
            nav_active="guide",
            show_pet=True,
            description=tr(QUIZ_DESCRIPTION),
            quiz=build_quiz_view(quiz_bank, tr,
                                 glossary_link=bool(glossary_terms)),
        )

    # 검색 인덱스(P4 — 정적 클라이언트사이드 검색용). assets 옆에 둔다(archive.js 가 fetch).
    search_index = build_search_index(briefs, issue_no_by_date, latest_slug)
    _write_json(dist_assets / "search-index.json", search_index)
    written.append("assets/search-index.json")
    # 영어 인덱스 — 파일 이름으로 언어를 가른다(`archive.js` 가 `<html lang>` 을 보고
    # 고른다). 자산은 언어 트리 밖 `/assets/` 공용이라 트리마다 두지 않는다.
    # 낼 호가 없으면 파일도 만들지 않는다 — 그때 영문 아카이브 검색은 조용히 빈 결과를
    # 내는 대신 **한국어 인덱스로 폴백하지 않는다**(그게 지금까지의 결함이었다).
    search_index_en = build_search_index(briefs, issue_no_by_date, latest_slug,
                                         tr=en_tr, lang="en")
    if search_index_en is not None:
        _write_json(dist_assets / "search-index.en.json", search_index_en)
        written.append("assets/search-index.en.json")

    # [용어 저장] 용어 인덱스 — /me '저장한 용어' 가 id→표제어·링크로 푼다. 검색
    # 인덱스와 같은 관례로 언어를 **파일 이름**으로 가른다(자산은 언어 트리 밖 공용).
    # 용어사전 정본이 없으면 파일도 만들지 않는다 — 빈 인덱스로 폴백하지 않는다.
    if glossary_index is not None:
        _write_json(dist_assets / "glossary-index.json", glossary_index)
        written.append("assets/glossary-index.json")
    if glossary_index_en is not None:
        _write_json(dist_assets / "glossary-index.en.json", glossary_index_en)
        written.append("assets/glossary-index.en.json")

    # [전역 검색 2026-11-12] 검색 결과 화면(/search/)과 그 '가장 가까운 답' 색인. 화면은
    # 셸만 정적이고 결과는 search.js 가 채운다(검색어가 URL 쿼리라 빌드시 고정 불가).
    # 개인화·검색 결과 면이라 색인하지 않는다(noindex·sitemap 제외).
    _write(dist_assets / "firm-names.json", json.dumps(build_firm_names(
        (docs_data or {}).get("documents") or [], (docs_data or {}).get("firm_records") or [],
        firm_ko=_load_firm_names_ko(), pairs=_load_firm_pairs(), aliases=_load_firm_aliases()),
        ensure_ascii=False, separators=(",", ":")) + "\n")
    written.append("assets/firm-names.json")
    _write(dist_assets / "search-words.json", json.dumps(
        json.loads(SEARCH_WORDS_FILE.read_text(encoding="utf-8")), ensure_ascii=False, separators=(",", ":")) + "\n")
    written.append("assets/search-words.json")
    for _lg, _mkpage, _emit, _tr in trees:
        _lk = build_lookup_index(
            lookup_glossary_views.get(_lg), glossary_terms,
            lookup_firm_pages.get(_lg),
            clause_views if _lg == DEFAULT_LANG else clause_views_en, _lg,
            firm_ko=_load_firm_names_ko(),
            clause_docs=clause_text_views.get(_lg),
            agencies=lookup_agencies(facets if _lg == DEFAULT_LANG else facets_en, _tr),
            aliases=_load_search_aliases(),
            library=catalogs if _lg == DEFAULT_LANG else en_catalogs)
        _lk_name = "lookup.json" if _lg == DEFAULT_LANG else f"lookup.{_lg}.json"
        _write_json(dist_assets / _lk_name, _lk)
        written.append(f"assets/{_lk_name}")
        _emit("search.html", _mkpage("search/"),
              page_title=_tr("검색 · GRM"),
              nav_active="search",
              description=_tr("업체명, 조항, 용어, 지적 문장 검색 결과"),
              lookup_file=_lk_name,
              hide_subscribe=True,
              )

    # 마이페이지(/me) — 반응 계층 활성 시에만 생성(env-off=페이지 부재→골든 byte-diff 0).
    # 개인화 페이지라 sitemap/canonical 제외(비색인). 스크랩·관심 업체는 reactions.js 가,
    # 구름이 성장 현황은 growth.js 가 런타임 렌더(정적 셸·콘텐츠 골든 불침범).
    # nav_active="me" — nav 6탭 중 어느 것도 이 페이지를 대표하지 않으므로 아무 탭도 켜지
    # 않는다(13차 이전엔 "board"라 무관한 '모아보기'가 활성으로 보였다).
    if env.globals.get("reactions_enabled"):
        # [P2 관심 범위 · 067] 선택지 어휘는 **렌더가 정본에서 심는다**. reactions.js 는
        # 전 페이지에 실리는 전역 스크립트라 20개짜리 분류 사전을 복제하면 사이트 전체가
        # 무거워지고, 사본이 하나 더 늘면 파리티 검사도 하나 더 필요해진다(firm.js·
        # inspector.js 가 이미 그 값을 치르고 있다). 여기서는 facets 정본을 그대로 심어
        # JS 가 읽게 한다 — 사본 0·전역 무게 0·정본과 어긋날 자리 0.
        # 정본 어휘 1벌 — 표시 라벨은 **언어가 고른다**(정본 값이 곧 사전 키).
        # `label_ko` 를 그대로 심으면 영어 화면의 관심 범위 칩이 통째로 한국어가 된다.
        interest_src = [{"kind": _axis["axis"], "value": _item["key"],
                         "label_ko": _item["label_ko"]}
                        for _axis in (facets.get("axes") if facets else []) or []
                        for _item in _axis.get("items") or []]

        def _interest_vocab(_t):
            return [{"kind": v["kind"], "value": v["value"], "label": _t(v["label_ko"])}
                    for v in interest_src]

        interest_vocab = _interest_vocab(tr)
        # 개인화 페이지 — canonical 을 템플릿에 넘기지 않던 종전 계약 그대로(비색인).
        me_template = "me_company.html" if member_files else "me.html"
        emit(me_template, page("me/"),
            page_title="마이페이지 · GRM" if member_files else tr("관심 목록 · GRM"),
            nav_active="me",
            show_pet=True,
            canonical="",
            interest_vocab=interest_vocab,
        )
        # 영어 짝 — 셸은 같은 템플릿(본문 문자열 전량 _() 포장)이고, 계정 카드·스크랩·
        # 관심 업체·구름이는 reactions.js(_t 125개)·growth.js(25개)가 런타임에 사전으로
        # 그린다. 빠져 있던 건 라우트 하나뿐이었다. Admin 은 운영자 전용 한국어 콘솔이라
        # 짝을 내지 않는다(영어 트리 선언에도 없다).
        en_emit(me_template, en_page("me/"),
            page_title="My page · GRM" if member_files else en_tr("관심 목록 · GRM"),
            nav_active="me",
            show_pet=True,
            canonical="",
            interest_vocab=_interest_vocab(en_tr),
        )
        emit("admin.html", page("admin/"),
            page_title="Admin · GRM",
            nav_active="admin",
            description="",
            canonical="",
            json_ld="",
            newsletter_form_action="",
            reactions_enabled=False,
        )

    # [브리프 카드 용어 자동 링크 2026-09-08] 지적문서 페이지와 같은 엔진을 카드 본문에도
    # 쓴다 — 루프 앞에서 한 번만 색인·빈도를 짓는다(호마다 다시 지으면 희소도 분모가
    # 매번 달라진다). `glossary_terms` 가 없으면(파일 부재) 조용히 꺼진다(`load_glossary`
    # 부재 관례와 같다 — 링크 0, 빌드는 계속된다).
    brief_term_index_by_lang = (
        {lg: build_doc_term_link_index(glossary_terms, lg) for lg in (DEFAULT_LANG, "en")}
        if glossary_terms else {}
    )
    brief_term_freq_by_lang = (
        {lg: build_brief_term_card_freq(brief_term_index_by_lang[lg], briefs, lg)
         for lg in (DEFAULT_LANG, "en")}
        if glossary_terms else {}
    )

    # 브리프 상세(주차별).
    brief_tmpl = env.get_template("brief.html")
    # [브리프 4단] 주간 현황 국가·분류(DB 정본) — 경로는 **호출자가 넘긴다**(CLI 기본값 =
    # web/data/brief_glance.json). ★종전에는 브리프 데이터 폴더 옆에서 찾았는데, 배포는 링크체크한
    # 사본(runner.temp)으로 렌더해 옆에 파일이 없었다 — 라이브에서 줄이 통째로 빠졌다(11-12).
    # 테스트·픽스처 빌드는 넘기지 않아(None) 골든이 매일 갱신되는 정본에 흔들리지 않는다.
    glance_db = load_brief_glance(glance_file) if glance_file else {}
    # [12-25 검색 위생] "{Y}년 {M}월 {N}주차" 는 (일-1)//7+1 이라 같은 달 같은 주에 호가 둘이면
    # <title> 이 똑같아진다(라이브: 2026-06-22·06-26 두 쪽). 겹치는 호에만 발행 월/일을 덧붙인다.
    # 새 문구를 짓지 않고 {date} 자리 값만 바꾼다(번역 키 그대로). 겹치지 않는 호는 종전과 같다.
    _ko_week_labels: dict[str, int] = {}
    for _x in briefs:
        _lbl = title_dateform(_x["brief"].get("publish_date", ""))
        _ko_week_labels[_lbl] = _ko_week_labels.get(_lbl, 0) + 1
    for b in briefs:
        pub = b["brief"].get("publish_date", "")
        issue_no = issue_no_by_date[pub]
        renderable = [c for c in (b.get("cards") or []) if _is_renderable(c)]
        cards_sorted = sorted(renderable,
                              key=lambda c: (c.get("render_order") is None,
                                             c.get("render_order")))
        card_views = [_card_view(c, tr, lang, doc_url_index, en_paths, anatomy_slugs)
                      for c in cards_sorted]
        reply_cards.attach(card_views, cards_sorted, pub, reply_card_data, lang, tr, en_paths)
        _annotate_toc_distinguishers(card_views)        # P1-1: 동명 카드 목차 구분자
        _annotate_firm_groups(card_views, cards_sorted, tr)  # 업체 그룹 묶음·옛 실사 표시
        sections = _build_sections(card_views, tr)
        ctx = _brief_context(b, issue_no, tr)
        # [브리프 자료실 스트립] 이 브리프가 커버하는 주간(window)에 실제로 든 자료실
        # 변경만 싣는다 — window 파싱이 깨지면(형식 밖 표시 문자열 등) 조용히 생략한다
        # (깨진 스트립보다 무렌더가 낫다. 빈 상자 금지 원칙과 같은 결).
        _win = _parse_brief_window(ctx.get("window", ""))
        lib_update_week = (
            build_library_update_window_view(lib_entries, catalogs, _win[0], _win[1])
            if _win else None
        )
        brief_page = page(f"briefs/{pub}/")
        if brief_term_index_by_lang:
            _sel = select_brief_term_links(cards_sorted, brief_term_index_by_lang[lang],
                                           brief_term_freq_by_lang[lang], lang=lang)
            _used: set[str] = set()
            for cv in card_views:            # render_order 순 = 화면 순
                _link_card_view_terms(cv, _sel, brief_page.rel_root, _used, lang)
        # [S-05 2026-09-23] headline 은 <title>/og:title 과 **같은 문자열**을 재사용한다
        # (새 문구를 짓지 않는다 — 변수 하나에 담아 page_title 과 json_ld 양쪽에 넣는다).
        _title_date = ctx["title_dateform"]
        if _ko_week_labels.get(title_dateform(pub), 0) > 1:
            _y, _m, _d = _date_parts(pub)
            _title_date = f"{_title_date} ({_m}/{_d})"
        _brief_page_title = tr("{date} 규제뉴스 · GRM", date=_title_date)
        emit("brief.html", brief_page,
            page_title=_brief_page_title,
            nav_active="board",   # [11-15 점검] 호별 화면에서도 헤더 '주간 브리프'가 켜진다(현재 위치)
            description=_brief_description(b["brief"], tr),
            brief=ctx,
            sections=sections,
            glance=build_brief_glance(sections, card_views, cards_sorted, glance_db, tr),
            must_see=build_must_see(card_views, cards_sorted, tr),
            agency_counts=brief_agency_counts(cards_sorted, tr),
            card_weighted=any(cv.get("weight") for cv in card_views),
            has_reply_cards=reply_cards.any_shown(card_views),
            lib_update_week=lib_update_week,
            json_ld=build_brief_article_json_ld(
                _brief_page_title, brief_page.canonical, pub, lang=lang),
        )
        # [성장 3차] 링크드인/커뮤니티 공유 초안 — tldr(큐레이션된 핵심)+절대 URL 을 고정
        # 경로(briefs/{pub}/share.txt)로 낸다. 운영 루틴: 발행 후 이 URL 을 열어 복사·
        # 다듬어 게시(주 5분). 내용이 공개 브리프 요약뿐이라 공개 무해·sitemap 비등록.
        # tldr 이 비면 불릿 없이 헤더+링크만 남는다(파일 존재는 항상 — 경로 예측 가능성).
        share_lines = [tr("[GRM 주간 규제뉴스 · {date}]", date=ctx["title_dateform"]), ""]
        share_lines += [f"· {t}" for t in (ctx.get("tldr") or [])]
        share_lines += ["", tr("이번 주 전체 보기: {url}", url=brief_page.canonical), "",
                        tr("#GMP #제약규제 #품질관리 #RegulatoryIntelligence")]
        share_file = brief_page.file("share.txt")
        _write(out_dir / share_file, "\n".join(share_lines) + "\n")
        written.append(share_file)
        # [네이버 블로그 원고 2026-11-26] 이번 주 483 한 건 해설 — 고정 경로, 매주 저절로.
        # 원고 한 벌(doc)에서 평문·붙여넣기 쪽이 함께 나온다. 용어 칸은 브리프 카드 용어 빈도(드문 것부터)를 쓴다.
        # ★card_views 는 위에서 용어 링크(Markup)가 끼워졌을 수 있지만 원고는 원본 카드(cards_sorted) 문장만 읽는다.
        _blog_i = pick_blog_483(cards_sorted)
        blog_doc = naver_blog_483_doc(cards_sorted, card_views, brief_page.canonical, ctx["title_dateform"], pub,
                                      glossary_terms, brief_term_freq_by_lang.get(DEFAULT_LANG),
                                      load_naver_blog_why(pub, cards_sorted[_blog_i] if _blog_i is not None else None))
        blog_file = brief_page.file(NAVER_BLOG_FILE)
        _write(out_dir / blog_file, build_naver_blog_txt(blog_doc))
        written.append(blog_file)
        # 같은 원고의 붙여넣기 쪽(복사 단추 둘 + 점검 목록) — 브리프와 같은 자리라 상대 경로가 브리프와 같다.
        blog_page_file = brief_page.file(NAVER_BLOG_PAGE)
        _write(out_dir / blog_page_file, render_page(
            "naver_blog.html", brief_page, page_title=f"네이버 블로그 원고 · {pub} · GRM",
            nav_active="", description="", canonical="", hide_subscribe=True,
            blog_pub=pub, blog_title=blog_doc["title"], blog_write_url=NAVER_BLOG_WRITE_URL,
            blog_body_html=build_naver_blog_html(blog_doc),
            # 점검 목록 — 카드 풍부도에 달린 규칙(soft)과 겹침 값만 △/✓ 로. hard 규칙은 시험이 막는다.
            blog_checks=[r for r in naver_blog_checks(blog_doc)
                         if blog_doc["title"] and (not r["hard"] or r["name"] == "사이트 문장 겹침")]))
        written.append(blog_page_file)

        # [다국어 5단계 2026-09-04] 영문 브리프 — **서사 다섯과 tldr 이 전부 영어인 호만**
        # 낸다(반쪽 영어 금지). 오늘의 발행분에는 그 슬롯이 없으므로 아무 페이지도 나오지
        # 않고, 다음 주 발행부터 Routine 이 채우면 저절로 생긴다(전향적 — 설계 문서 §4).
        if pub in en_brief_slugs:
            en_ctx = _brief_context(b, issue_no, en_tr, "en")
            en_card_views = [_card_view(c, en_tr, "en", doc_url_index, en_paths)
                             for c in cards_sorted]
            reply_cards.attach(en_card_views, cards_sorted, pub, reply_card_data, "en", en_tr, en_paths)
            _annotate_toc_distinguishers(en_card_views)
            _annotate_firm_groups(en_card_views, cards_sorted, en_tr)
            en_brief_page = en_page(f"briefs/{pub}/")
            if brief_term_index_by_lang:
                _en_sel = select_brief_term_links(
                    cards_sorted, brief_term_index_by_lang["en"],
                    brief_term_freq_by_lang["en"], lang="en")
                _en_used: set[str] = set()
                for cv in en_card_views:      # render_order 순 = 화면 순
                    _link_card_view_terms(cv, _en_sel, en_brief_page.rel_root, _en_used, "en")
            _en_brief_page_title = en_tr("{date} 규제뉴스 · GRM", date=en_ctx["title_dateform"])
            en_emit("brief.html", en_brief_page,
                page_title=_en_brief_page_title,
                nav_active="board",
                description=_brief_description(b["brief"], en_tr, "en"),
                brief=en_ctx,
                sections=(_en_sections := _build_sections(en_card_views, en_tr)),
                glance=build_brief_glance(_en_sections, en_card_views, cards_sorted, glance_db,
                                          en_tr),
                must_see=build_must_see(en_card_views, cards_sorted, en_tr),
                agency_counts=brief_agency_counts(cards_sorted, en_tr),
                card_weighted=any(cv.get("weight") for cv in en_card_views),
                has_reply_cards=reply_cards.any_shown(en_card_views),
                ko_only_names=count_ko_only_names(en_card_views),
                # [다국어 2026-09-05] 한국어판과 **같은 창(window)** 을 영어 카탈로그로
                # 다시 조인한다 — 창은 브리프가 정하는 값이라 언어와 무관해야 한다.
                # 한국어 뷰를 물려주면 제목이 한국어인 채로 영어 페이지에 실린다.
                lib_update_week=(
                    build_library_update_window_view(
                        lib_entries, en_catalogs, _win[0], _win[1], lang="en")
                    if _win else None
                ),
                json_ld=build_brief_article_json_ld(
                    _en_brief_page_title, en_brief_page.canonical, pub, lang="en"),
            )

    # ── [다국어 3단계 2026-09-04] 영어 트리 `/en/` ────────────────────────────────
    # 한국어 트리를 다 그린 뒤, **본문이 영어로 성립하는 면만** 같은 템플릿으로 한 번 더
    # 그린다(EN_TREE_STATIC 주석에 무엇을 왜 넣고 뺐는지 적어 두었다). 페이지 주소는 같은
    # PagePath 공장에서, 문구는 같은 사전에서 나오므로 두 트리가 갈라질 자리가 없다.
    #
    # 화면 스크립트용 사전(`assets/i18n-en.js`)과 영어 환경(en_tr·en_page·en_emit)은
    # 자산 복사 직후에 이미 만들었다(위 참조). 여기서는 남은 셸 페이지만 그린다.
    # 자료실 카탈로그(카피가 사전을 타므로 영어로 다시 읽은 `en_catalogs`)와 그 변경
    # 이력 뷰는 **위 카탈로그 로드 자리에서** 함께 만들었다 — 아카이브·브리프가 먼저 쓴다.
    # [다국어 2026-09-05] 영어 홈 = **한국어와 같은 템플릿**. 히어로 표지는 영문으로 낼 수
    # 있는 가장 최근 호에서 뽑는다(한국어 최신호가 영어에 없을 수 있다 — 그때 한국어 표지를
    # 실으면 영어 홈 첫 화면이 한국어가 된다).
    en_cover_brief = max(
        (b for b in briefs if brief_has_english(b)),
        key=lambda b: b["brief"].get("publish_date", ""), default=None)
    en_emit("landing.html", en_page(""),
        page_title=en_tr(N_("GRM · 글로벌 규제 인텔리전스 · 영문판")),
        nav_active="home",
        description=en_tr(SITE_DESCRIPTION),
        json_ld=build_json_ld(tr=en_tr, lang="en"),
        # 낼 호가 없으면 None — 템플릿이 히어로의 표지 조각만 생략한다(한국어 표지를
        # 대신 싣지 않는다). 픽스처 빌드가 정확히 그 경우다.
        cover=(_cover_context(
            en_cover_brief,
            issue_no_by_date[en_cover_brief["brief"]["publish_date"]],
            en_tr, "en") if en_cover_brief is not None else None),
        library={"catalog_count": len(en_catalogs),
                 "item_count": sum(v["count"] for v in en_catalogs)},
        findings_zone=findings_zone_en,
        showcase=build_home_showcase(docs_data, facets_en, glossary_terms,
                                     load_glossary_cases(GLOSSARY_CASES_EN_FILE),
                                     en_tr, "en"),
    )
    en_emit("findings.html", en_page("findings/"),
        zone_totals=findings_zone_en,
        stated_labels={k: v["en"] for k, v in ncr_labels.items()},
        static_docs=en_static_docs,
        page_title=en_tr("지적사항 검색 · GRM"),
        nav_active="findings",
        description=en_tr(FINDINGS_DESCRIPTION),
        auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("지적 문장 검색"), None)],
    )
    en_emit("trends.html", en_page("findings/trends/"),
        auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("트렌드"), None)],
        page_title=en_tr("규제 지적사항 트렌드 · GRM"),
        nav_active="findings", seg_active="trends",
        description=en_tr(TRENDS_DESCRIPTION),
    )
    en_emit("inspections.html", en_page("findings/inspections/"),
        auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("실사 결과"), None)],
        page_title=en_tr("FDA 실사 결과 · GRM"),
        nav_active="findings", seg_active="inspections",
        description=en_tr(INSPECTIONS_DESCRIPTION),
    )
    en_emit("coverage.html", en_page("findings/coverage/"),
        auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("데이터 현황"), None)],
        page_title=en_tr("데이터 현황 · GRM"),
        nav_active="findings", seg_active="coverage",
        description=en_tr(COVERAGE_DESCRIPTION),
    )
    en_emit("reply_check.html", en_page(reply_page.ROUTE),
        auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("483 회신 점검"), None)],
        page_title=reply_topics["ui"]["en"]["page_title"] if reply_topics else en_tr("483 회신 점검 · GRM"),
        nav_active="findings",
        description=en_tr(REPLY_DESCRIPTION),
        groups=reply_page.page_view(reply_checklist, docs_data, response_cases, "en"),
        topics=reply_page.topics_view(reply_topics, reply_checklist, docs_data, response_cases, "en"),
        ui=reply_topics["ui"]["en"] if reply_topics else {},
    )
    en_emit("firm.html", en_page("findings/firm/"),
        auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("업체"), None)],
        page_title=en_tr("업체 프로파일 · GRM"),
        nav_active="findings",
        description=en_tr(FIRM_DESCRIPTION),
        firm_index=(firm_index_view(_firms["en_firm_pages"], "en")
                    if render_doc_pages else []),
    )
    en_emit("inspector.html", en_page("findings/inspector/"),
        auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("실사관"), None)],
        page_title=en_tr("실사관 프로파일 · GRM"),
        nav_active="findings",
        description=en_tr(INSPECTOR_DESCRIPTION),
    )
    if en_catalogs:
        _en_lib = en_page("library/")
        en_emit("library.html", _en_lib,
            page_title=en_tr("규정·조항 · GRM"),
            reg=build_reg_view(en_catalogs, clause_text_view_en, en_tr, lang="en",
                               top_cited=reg_top_cited(citations_data, clause_text_view_en, "en")),
            reg_links={"citations": "findings/citations/" in en_paths, "clause": bool(clause_views_en)},
            nav_active="library",
            description=en_tr(LIBRARY_DESCRIPTION),
            auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("규정·조항"), None)],
            json_ld=_en_lib.breadcrumb_json_ld([
                (en_tr("홈"), "/"), (en_tr("찾아보기"), "browse/"), (en_tr("규정·조항"), "")]),
            catalogs=[{"href": ("library/index.html#us" if v["slug"] == "cfr" else f"library/{v['slug']}/index.html"),
                       "title": v["title"],
                       "count": v["count"], "unit": v["unit"], "blurb": v["blurb"],
                       "latest_published": v["latest_published"],
                       "latest_is_future": v["latest_is_future"]} for v in en_catalogs],
            lib_update=en_library_updates["latest"],
        )
    for v in en_catalogs:
        en_emit("library_catalog.html", en_page(f"library/{v['slug']}/"),
            page_title=en_tr("{title} · GRM", title=v["title"]),
            nav_active="library",
            description=v["desc"],
            lib=v,
        )

    # [다국어 2026-09-05] 이용 안내 — 영문 정본(`guide_content_en.md`)이 있을 때만 낸다.
    # **번역이 아니라 같은 문서의 다른 언어 정본**이라 한국어 본문을 대신 끼우지 않는다
    # (끼우면 영어 셸에 한국어 산문 12,000자가 그대로 실린다 — 불변식 #13 이 말하는 자리).
    # 파일이 없으면 조용히 0장이고, 그 경우 en_paths 에도 없어 nav·푸터·sitemap 이 함께
    # 접힌다(위 en_tree_paths — 선언과 산출이 한 값에서 나온다).
    if guide_md_en:
        en_guide_title, en_guide_toc, en_guide_body = render_guide_html(guide_md_en)
        en_emit("guide.html", en_page("guide/"),
            page_title=en_tr("이용 안내 · GRM"),
            nav_active="guide",
            description=en_tr(GUIDE_DESCRIPTION),
            guide_title=en_guide_title,
            guide_toc=en_guide_toc,
            guide_body=en_guide_body,
            # 영어 트리에는 용어사전이 없다 — 없는 페이지로 보내는 상자를 그리지 않는다.
            glossary_link="glossary/" in en_paths,
        )

    # [소개 2026-09-06] 영문 소개 — 영문 정본(about_content_en.md)이 있을 때만(이용안내 동형).
    if about_md_en:
        en_about_title, en_about_lead, en_about_sections = render_about_html(about_md_en)
        en_emit("about.html", en_page("about/"),
            page_title=en_tr("소개 · GRM"),
            nav_active="about",
            description=en_tr(ABOUT_DESCRIPTION),
            json_ld=build_about_json_ld(en_tr("소개 · GRM"), tr=en_tr, lang="en"),
            about_title=en_about_title,
            about_lead=en_about_lead,
            about_sections=en_about_sections,
        )

    # [법무] 영문 처리방침·약관 — 한국어 정본과 같은 절 순서의 번역본.
    for _stem, _stem_en, _path in LEGAL_PAGES:
        _fe = LEGAL_DIR / f"{_stem_en}.md"
        if _fe.exists():
            _et, _el, _es = render_about_html(_fe.read_text(encoding="utf-8"))
            en_emit("legal.html", en_page(_path), page_title=_et + " · GRM",
                    nav_active="about", description="", about_title=_et,
                    about_lead=_el, about_sections=_es)

    # [다국어 2026-09-05] 주간 퀴즈 — 영문 세 필드가 다 있는 문항만(`quiz_has_english`).
    # 남은 문항이 0이면 페이지를 내지 않는다(빈 퀴즈 금지 = 빈 상자 금지 원칙).
    # ★뱅크가 두 언어에서 같은 순서·같은 `answer_index` 를 쓰므로, 영어에서 문항이 빠지면
    #   클라이언트 주차 회전이 뽑는 세트가 한국어와 달라질 수 있다 — 채점은 문항 안에서
    #   끝나므로 정합성 문제는 없고, 두 언어가 같은 주에 같은 문제를 풀려면 뱅크를 전부
    #   채워 두면 된다(현재 정본은 전량 영문이 있어 두 트리의 세트가 같다).
    if quiz_bank and "quiz/" in en_paths:
        en_emit("quiz.html", en_page("quiz/"),
            auto_crumbs=[(en_tr("홈"), ""), (en_tr("찾아보기"), "browse/"), (en_tr("주간 퀴즈"), None)],
            page_title=en_tr("주간 퀴즈 · GRM"),
            nav_active="guide",
            show_pet=True,
            description=en_tr(QUIZ_DESCRIPTION),
            quiz=build_quiz_view(quiz_bank, en_tr, "en",
                                 glossary_link="glossary/" in en_paths),
        )

    # 검색 노출(robots.txt + sitemap.xml) — 정적·결정론(입력 publish_date 파생).
    # [검색 유입] 404 페이지 — Cloudflare Pages 는 `/404.html` 이 **있을 때만** 매칭되지 않는
    # 경로에 404 를 돌려준다. 없으면 루트 index.html 을 **200 으로** 준다(soft 404) — 실측으로
    # `/findings/doc/zzz-does-not-exist/` 가 랜딩 페이지를 200 으로 돌려주고 있었다.
    # 문서 페이지 3천 장이 매주 재생성되며 낡은 URL 이 계속 생기는 구조라 특히 중요하다.
    # [검색 유입] RSS — 네이버 서치어드바이저가 사이트맵과 **별개로 받는 채널**이고,
    # 피드 리더·사내 그룹웨어 위젯에도 그대로 쓰인다. 내용은 주간 브리프로 한정한다
    # (지적사항 문서는 시간순 발행물이 아니라 참조 자료라 sitemap 의 몫이다).
    _write(out_dir / "rss.xml", build_rss_xml(briefs, tr=tr, lang=DEFAULT_LANG))
    written.append("rss.xml")
    # 영어 피드 — 낼 호가 하나도 없으면 파일을 만들지 않는다(빈 피드는 구독자에게
    # "이 서비스는 아무것도 안 낸다"고 말한다). 그때는 영어 페이지가 피드 링크 자체를
    # 걸지 않는다(`rss_href` 가 빈 문자열 → base.html 이 태그를 생략).
    _en_rss = build_rss_xml(briefs, tr=en_tr, lang="en")
    if _en_rss:
        _write(out_dir / "en" / "rss.xml", _en_rss)
        written.append("en/rss.xml")

    # 404 는 그 트리 루트의 파일 하나(`/404.html`)라 홈과 같은 깊이로 그린다(rel_root = 루트).
    # [다국어 6단계 2026-09-04] 영어판도 같은 자리에 그린다(`/en/404.html`) — Cloudflare 는
    # 매칭 실패 시 **가장 가까운 `404.html`** 을 돌려주므로 `/en/…` 오타는 영어 404 를 받는다.
    # ★이 동작은 문서가 아니라 배포 후 실측으로 확인한다(`docs/` 의 주장과 배포 결과가
    #   갈린 적이 있다). 만에 하나 루트만 본다면 영어 방문자는 지금처럼 한국어 404 를
    #   받을 뿐이라 **더 나빠지지는 않는다** — 그때는 루트 404 를 두 언어로 바꾼다.
    # ★번역자 인자 이름은 **`tr` 로 고정**한다 — 문구 추출기는 호출 이름으로 키를 찾으므로
    #   `_nf_tr(...)` 처럼 이름을 바꾸면 그 문구가 소스에서 사라진 것으로 보여 사전에서
    #   탈락한다(검사기가 "고아"로 잡아 줬다. 4단계에서 `en_tr` 로 같은 곳을 밟았다).
    def emit_not_found(nf_lang: str, nf_page, nf_render, tr: Translator) -> None:
        not_found = nf_page("").file("404.html")
        _write(out_dir / not_found, nf_render("404.html", nf_page(""),
            page_title=tr("페이지를 찾을 수 없습니다 · GRM"),
            nav_active="",
            description=tr("찾으시는 페이지가 없습니다. 지적사항 검색·규정·조항·용어사전에서 다시 찾아보세요."),
            canonical="",
            nf_cards=not_found_cards(tr, nf_lang, en_paths),
            # ★★404 만은 **사이트 절대경로**를 쓴다 — 이 페이지는 자기 주소에서 뜨지 않고
            #   **요청된 주소에서** 그 자리에 실려 나온다(Cloudflare 가 404 상태로 본문만
            #   바꿔 준다). 그래서 상대경로는 요청 URL 기준으로 풀린다:
            #   `/findings/doc/zzz/` 에서 `href="library/"` 는 `/findings/doc/zzz/library/`
            #   가 되어 **또 404** 다. 실측으로 확인했다(라이브에서 되돌림 카드 6장·nav·
            #   footer 30개 링크가 전부 죽어 있었다 — "막다른 길로 두지 않는다"는 이 페이지
            #   자신의 규율이 정반대로 깨져 있었다).
            #   README 불변식 #4(상대경로)의 근거는 "호스트에 묶이지 않는다"인데, 사이트
            #   절대경로도 호스트를 박지 않으므로 그 근거를 그대로 만족한다.
            rel_root="/" + nf_page("").prefix, asset_root="/",
            # [다국어 3단계] 404 는 홈과 같은 `PagePath("")` 로 그리지만 **홈이 아니다** —
            # noindex 이고 서버가 상태코드로 돌려주는 페이지라 hreflang·언어 전환을 달지
            # 않는다. 안 그러면 홈의 짝을 물려받아 "없는 페이지"끼리 짝을 짓는다.
            alternates=[], alt_other=None,
        ))
        written.append(not_found)

    # [찾아보기 2026-11-12] 사이트 색인 — 모든 면을 쓴 **뒤에** 낸다(written 대조).
    for _lg, _mkpage, _emit, _tr in trees:
        _pfx = "" if _lg == DEFAULT_LANG else f"{_lg}/"
        _emit("browse.html", _mkpage("browse/"),
              page_title=_tr("찾아보기 · GRM"),
              nav_active="browse",
              description=_tr("업체, 실사관, 조항, 용어, 기관별 경향, 공개 문서, 지침·고시 색인"),
              browse=build_browse_view(
                  _pfx, written,
                  (env if _lg == DEFAULT_LANG else en_env).globals.get("fnd_facet_axes") or [],
                  _tr,
                  build_reg_view(catalogs if _lg == DEFAULT_LANG else en_catalogs,
                                 clause_text_views.get(_lg), _tr, lang=_lg),
                  lookup_glossary_views.get(_lg)),
              )

    emit_not_found(lang, page, render_page, tr)
    emit_not_found("en", en_page, _en_render, en_tr)

    _write(out_dir / "robots.txt", build_robots_txt(
        disallow_admin=bool(env.globals.get("admin_enabled"))))
    written.append("robots.txt")
    # IndexNow 키 파일 — 네이버·빙 자동 URL 제출용(공개값). 내용은 키 그대로.
    _write(out_dir / f"{_INDEXNOW_KEY}.txt", _INDEXNOW_KEY)
    written.append(f"{_INDEXNOW_KEY}.txt")
    # _headers — Cloudflare Pages 보안 응답 헤더(정적·결정론, 입력 없음). 배포 루트에
    # robots.txt 와 나란히 둔다(Pages 관례).
    _write(out_dir / "_headers", build_headers_txt())
    written.append("_headers")
    # _redirects — 별칭 병합으로 잃은 옛 업체 페이지 주소(정본이 있는 것만)·없앤 화면의 301.
    _write(out_dir / "_redirects",
           build_redirects_txt(firm_alias_redirects + list(RETIRED_PAGE_REDIRECTS)
                               + company_redirects("me/index.html" in written)
                               + build_glossary_merge_redirects(
                                   load_glossary_merged(),
                                   {t["id"] for t in (glossary_terms or [])})
                               + clause_retired_redirects(clause_slugs,
                                                          {c["slug"] for c in clause_views_en})))
    written.append("_redirects")
    # llms.txt — AI 어시스턴트용 안내. sitemap 과 같은 입력에서 파생(결정론).
    _write(out_dir / "llms.txt",
           build_llms_txt(briefs, glossary_term_ids=glossary_term_ids, en_paths=en_paths,
                          facet_paths=facet_paths))
    written.append("llms.txt")
    # [구글 회복 2026-12-11 · 조치 3] 제외 집합이 완성된 지금, 짝 페이지의 hreflang 을 양방향으로 걷는다.
    strip_hreflang_for_google_excluded(out_dir, google_noindex_paths, hreflang_settled)
    # [구글 품질 1단계 2026-11-19] sitemap 두 벌.
    #   · sitemap.xml      — 구글용(GSC·robots.txt 가 가리키는 것). googlebot noindex 페이지를 뺀다 —
    #     noindex 와 "색인해 달라"를 동시에 보내지 않는다.
    #   · sitemap-full.xml — 전체 목록. IndexNow(네이버·빙) 증분 제출이 이것끼리 비교한다. robots.txt 에는
    #     싣지 않는다 — Sitemap 줄은 모든 크롤러가 읽어 구글에도 다시 noindex 페이지를 내밀게 된다.
    #     네이버·빙 계정에 추가 등록할지는 사람이 정한다(외부 계정 변경).
    _write(out_dir / "sitemap.xml",
           build_sitemap_xml(briefs, glossary_term_ids=glossary_term_ids,
                             facet_paths=facet_paths, en_paths=en_paths,
                             exclude_paths=google_noindex_paths))
    written.append("sitemap.xml")
    _write(out_dir / SITEMAP_FULL_NAME,
           build_sitemap_xml(briefs, glossary_term_ids=glossary_term_ids,
                             facet_paths=facet_paths, en_paths=en_paths))
    written.append(SITEMAP_FULL_NAME)

    return {"out_dir": str(out_dir), "written": written,
            "briefs": len(briefs), "latest": latest_slug,
            "google_noindex": dict(sorted(google_noindex_counts.items()))}


class Fda483ObservationValidationError(ValueError):
    """483 Observation 발행 게이트 위반(§16) — fail-closed. main() 전용(하단 참조)."""


# ── [483 발행 게이트 2026-07-14] Observation 상세 영문전용/서명푸터 오탐 차단 ──────────
# 실사고: 7/13 발행본에서 전 카드 deficiency_ko/detail_ko 백필 누락(조용한 결손)이 그대로
# 나갔고, 한 observation 의 detail 에 서명블록 OCR 잔재(EMPt..oYEECS) SIGNATURE ... 등)가
# 남아 원문(영문)조차 아닌 깨진 텍스트가 발행됐다. render_site()/build 헬퍼(=web/tests/
# test_render.py 가 fixture 로 직접 호출)에는 절대 넣지 않는다 — 여기 넣으면 골든/픽스처
# 테스트가 이 게이트에 얽매인다. 대신 main()(=배포 워크플로가 실행하는 `python web/render.py`
# 유일 경로) 안에서만, 실제 배포 대상 데이터를 검증한다.
_FOOTER_GARBAGE_RE = re.compile(
    r"(?-i:EMP)\S{0,6}?OY"           # 서명블록 EMPLOYEE(S) 마커(OCR 변형 포함) — 대문자 EMP 고정
    r"|(?-i:SIGNATURE|SIGJ)"          # SIGNATURE / OCR 변형 SIGJ… — 대문자 고정(소문자 산문 오탐 방지)
    r"|(?-i:AMENDMENT)"               # 483 양식 하단 개정 스탬프. EMP/SIGNATURE/DATE ISSUED 가
    #   OCR 로 완전히 파괴된 서명블록("AMENDMENT 1 Et,40LOYE£ SIS G•.,-.n,,~ oi:.1e 1ssueo",
    #   "AMENDMENTl EJ·.tP!.OYEE{S) Sa'.:;!l.\'ATI..RE OA\"E SSUED" — 2026-07-20 193490 실측)은
    #   위 마커가 전부 실패해 **게이트를 통과했다**(잔재가 그대로 발행될 뻔한 침묵 결함).
    r"|\bSEE\s+REVERSE\b"
    r"|\bFORM\s+FDA\s*4"
    # [오탐 수리 2026-07-27] 종전 `\bInvestigator\b` 는 **관찰 산문 자체**를 푸터로 오인했다 —
    # 483 본문에는 "Investigator Piechocki noted materials came off loose…" 처럼 실사관 이름을
    # 앞세운 서술이 흔하다(fda483-192342 obs#5 실측: 이 오탐 하나로 그 주 브리프 전체 발행이
    # 막혔다). 서명블록의 형태는 반대다 — 이름이 앞, 직함이 뒤(`Juanelma H Palmer, Investigator`).
    # 그 어순 차이를 그대로 조건에 둔다: 쉼표 뒤에 오면서 **뒤에 사람 이름이 오지 않는**
    # Investigator 만 푸터로 본다. (쉼표 조건만으로는 부족하다 — 산문도 "Specifically,
    # Investigator Piechocki…" 로 쉼표가 앞에 온다. 결정적 차이는 **뒤**에 이름이 오느냐다.)
    r"|,\s*Investigator\b(?!\s+[A-Z][a-z])"
    r"|\bPAGE\s+\d+\s+OF\s+\d+\b"
    # [2026-10-27] 수집기 `collect_fda_483._FDA483_FOOTER_RE` 와 같은 날 맞춘 3종 — 전자서명
    # 스탬프, 양식 뒷면 704(b) 고지문, Y→V 오인식 EMPLOVEE(S). 셋 다 위 마커를 빠져나가
    # 발행분 25관찰(07-20·08-03·09-28·10-26)에 그대로 실렸다(소급 청소 완료).
    r"|(?-i:Digitally\s+signed\s+by)"     # 대문자 D 스탬프만 — 산문 "digitally signed by the …" 제외
    r"|observations\s+of\s+objectionable\s+conditions"
    r"|PURSUANT\s+TO\s+SECTION\s+704\s*\(b\)"
    r"|(?-i:EMP[A-Za-z.]{0,3}O[VY]EE?\s*[({\[]?[S$5])"
    # [2026-10-27] 연속 기재 양식 마지막 줄의 실사일·서명자 나열(수집기 ④와 같은 마커).
    r"|(?-i:[*\"]?\s*DATES\s+OF\s+INSPECTION)|Dates\s+of\s+inspection\s*:",
    re.I,
)


_BARE_SIGNATURE_RE = re.compile(r"(?-i:SIGNATURE|SIGJ)")


def _footer_garbage_hit(detail: str) -> bool:
    """[11-26] `_FOOTER_GARBAGE_RE` 검출 — 단, 산문 표제의 맨 SIGNATURE("ELECTRONIC SIGNATURES")는 잔재로 보지
    않는다. 판정은 수집기 절단점과 같은 함수(`grm_findings.fda483_bare_signature_is_prose`)."""
    for m in _FOOTER_GARBAGE_RE.finditer(detail):
        if not _BARE_SIGNATURE_RE.fullmatch(m.group(0)):
            return True
        lo, hi = max(0, m.start() - 200), min(len(detail), m.end() + 200)
        near = any(not _BARE_SIGNATURE_RE.fullmatch(x.group(0)) for x in _FOOTER_GARBAGE_RE.finditer(detail, lo, hi))
        if not _gf_bare_signature_is_prose(detail, m.end(), other_marker_near=near):
            return True
    return False


def validate_483_observations(cards_or_briefs: list[dict[str, Any]]) -> list[str]:
    """FDA 483 Observation 카드 발행 게이트 — 브리프 리스트(각 {"brief":…, "cards":[...]}
    형태, load_briefs() 산출 그대로) 또는 카드 리스트를 받아 위반 목록(사람이 읽을 문자열)을
    돌려준다. 위반 0건이면 빈 리스트(호출측이 raise 여부 결정 — 순수 함수, 부작용 없음).

    검사 대상 = deterministic_detail.type == "fda_483_observations" 인 카드의 observations
    각 건:
      1. deficiency_ko 비어있음 → MISSING_DEFICIENCY_KO
      2. detail 비어있지 않은데 detail_ko 비어있음 → MISSING_DETAIL_KO
      3. detail 에 서명/양식 푸터 OCR 잔재(_FOOTER_GARBAGE_RE) 검출 → FOOTER_GARBAGE
    """
    violations: list[str] = []

    def _check_card(card: dict[str, Any], brief_label: str) -> None:
        dd = card.get("deterministic_detail")
        if not isinstance(dd, dict) or dd.get("type") != "fda_483_observations":
            return
        card_id = card.get("id") or card.get("render_order") or "?"
        for obs in (dd.get("observations") or []):
            num = obs.get("number", "?")
            loc = f"{brief_label} / card {card_id} / obs #{num}"
            if not (isinstance(obs.get("deficiency_ko"), str) and obs.get("deficiency_ko").strip()):
                violations.append(f"{loc}: MISSING_DEFICIENCY_KO")
            detail = obs.get("detail")
            if isinstance(detail, str) and detail.strip():
                if not (isinstance(obs.get("detail_ko"), str) and obs.get("detail_ko").strip()):
                    violations.append(f"{loc}: MISSING_DETAIL_KO")
                # [11-26] 판독 변형 서명란은 꼬리일 때만 — 수집기 trim_detail_tail 과 같은 함수.
                if (_footer_garbage_hit(detail)
                        or _gf_signer_variant_tail_start(detail) is not None):
                    violations.append(f"{loc}: FOOTER_GARBAGE")

    for item in cards_or_briefs:
        if "brief" in item and "cards" in item:
            label = item["brief"].get("publish_date") or item["brief"].get("run_date_kst") or "?"
            for card in (item.get("cards") or []):
                _check_card(card, label)
        else:
            _check_card(item, "?")

    return violations


class WlViolationValidationError(ValueError):
    """WL 위반항목 국문 병기 게이트 위반 — fail-closed. main() 전용(하단 참조)."""


def validate_wl_violations(cards_or_briefs: list[dict[str, Any]]) -> list[str]:
    """WL 위반항목 블록 발행 게이트 — `validate_483_observations` 의 WL 판(순수 함수).

    [2026-08-24] WL 은 템플릿이 영문 단독으로 조용히 degrade 해서, 국문 병기 결손이 5주를
    살았다(병합층 #670 신설 후에도 라우틴 미생산 — 08-24 발행분 5카드 14표제문 전건 영문).
    483 과 같은 2겹으로 끌어올린다: 조립 선행검출(`assemble_publish_brief._lint_wl_violation_ko`)
    + 여기 배포 fail-closed. 과거 발행분은 2026-08-24 소급 백필로 전건 병기 완료 상태라
    전 브리프 무조건 검사가 안전하다.

    검사 대상 = deterministic_detail.type == "wl_violations" 인 카드의 violations 각 건:
      1. statement_ko 비어있음 → MISSING_STATEMENT_KO
    """
    violations: list[str] = []

    def _check_card(card: dict[str, Any], brief_label: str) -> None:
        dd = card.get("deterministic_detail")
        if not isinstance(dd, dict) or dd.get("type") != "wl_violations":
            return
        card_id = card.get("id") or card.get("render_order") or "?"
        for v in (dd.get("violations") or []):
            num = v.get("number", "?")
            if not (isinstance(v.get("statement_ko"), str) and v.get("statement_ko").strip()):
                violations.append(
                    f"{brief_label} / card {card_id} / violation #{num}: MISSING_STATEMENT_KO")
            # [2026-11-24] 소제목(heading)이 있으면 국문 라벨(heading_ko)도 있어야 한다 — 카드 행 함수
            # (`card_scaffold.wl_violation_row`)가 닫힌 어휘 사전에서 만든다. 없으면 어휘가 늘었는데 사전이 안 따라온 것.
            if str(v.get("heading") or "").strip() and not str(v.get("heading_ko") or "").strip():
                violations.append(
                    f"{brief_label} / card {card_id} / violation #{num}: MISSING_HEADING_KO")

    for item in cards_or_briefs:
        if "brief" in item and "cards" in item:
            label = item["brief"].get("publish_date") or item["brief"].get("run_date_kst") or "?"
            for card in (item.get("cards") or []):
                _check_card(card, label)
        else:
            _check_card(item, "?")

    return violations


class BriefEnFactValidationError(ValueError):
    """영문 브리프가 한국어판·표에 없는 수치를 말한다 — 발행 차단."""


# 숫자 토큰: 두 자리 이상(한 자리는 영어가 'two' 처럼 풀어 쓰는 일이 잦아 대조가 무의미).
# 자릿구분 쉼표는 제거해 `1,234` 와 `1234` 를 같은 값으로 본다.
_FACT_NUM_RE = re.compile(r"\d[\d,]*\d")


def _fact_numbers(texts: "list[str]") -> set[str]:
    out: set[str] = set()
    for t in texts:
        for m in _FACT_NUM_RE.finditer(str(t)):
            out.add(m.group(0).replace(",", ""))
    return out


def _card_narrative_texts(source: dict[str, Any]) -> list[str]:
    """서사 다섯을 평문 리스트로(문자열·리스트 혼재를 평탄화)."""
    out: list[str] = []
    for field in CARD_NARRATIVE_FIELDS:
        v = source.get(field)
        if isinstance(v, list):
            out.extend(str(x) for x in v)
        elif v:
            out.append(str(v))
    return out


def validate_brief_en_facts(briefs: list[dict[str, Any]]) -> list[str]:
    """[다국어 5단계 2026-09-04] 영문 브리프 사실 일치 게이트 — **지어내지 않기**.

    영문 서사는 번역이 아니라 같은 원문을 요약한 **또 하나의 생성물**이다(설계 문서 §4).
    생성 경로가 하나 더 생기면 그것을 검사하는 게이트도 하나 더 있어야 한다는 것이 이
    저장소의 규율이다(`verify_deep_analysis.py` 의 근거 대조가 본보기).

    ★검사 방향은 **비대칭**이다 — 영문이 한국어판·표에 없는 수치를 말하면 위반이고,
      반대로 한국어에 있는 수치를 영문이 빼는 것은 위반이 아니다. 요약은 덜 말할 수
      있지만 **없는 것을 말할 수는 없다**. 이 방향이라야 "영어가 더 간결하다"는 정상적인
      차이를 잡지 않으면서 날조만 잡는다.
    ★한 자리 수는 대조하지 않는다 — 영어가 'two sites' 처럼 풀어 쓰는 일이 잦아 오탐이 된다.
    """
    violations: list[str] = []
    for brief in briefs:
        meta = brief.get("brief") or {}
        label = meta.get("publish_date", "?")
        for card in (brief.get("cards") or []):
            en = card.get("en")
            if not isinstance(en, dict):
                continue
            allowed = _fact_numbers(
                _card_narrative_texts(card)
                + [f.get("value", "") for f in (card.get("facts") or [])]
                + [q.get("original", "") for q in (card.get("quotes") or [])]
                + [meta.get("window", ""), meta.get("publish_date", "")])
            invented = sorted(_fact_numbers(_card_narrative_texts(en)) - allowed)
            if invented:
                violations.append(
                    f"{label} / card {card.get('id', '?')}: EN_INVENTED_NUMBER "
                    f"{invented[:6]}")
    return violations


def validate_quiz_en_facts(bank: list[dict[str, Any]]) -> list[str]:
    """[다국어 2026-09-05] 영문 퀴즈 사실 일치 게이트 — **지어내지 않기**.

    `validate_brief_en_facts` 와 같은 검사를 문항 단위로 건다. 허용 수치는 **그 문항의
    한국어 세 필드**(지문·선택지·해설)에 실제로 있는 값뿐이다 — 다른 문항이나 URL 에서
    빌려오지 않는다. 퀴즈는 정답이 걸린 글이라, "어디선가 본 숫자"가 아니라 이 문항이
    말한 숫자만 말해야 한다.

    ★방향은 비대칭이다 — 영문이 한국어에 없는 수치를 말하면 위반이고, 한국어에 있는
      수치를 영문이 빼는 것은 위반이 아니다(요약은 덜 말할 수 있다).
    ★한 자리 수는 대조하지 않는다(`_fact_numbers` — 영어가 'seven observations' 처럼
      풀어 쓰는 일이 잦아 오탐이 된다).
    """
    violations: list[str] = []
    for q in bank:
        if not any(q.get(f) for f in QUIZ_EN_FIELDS):
            continue
        allowed = _fact_numbers(
            [q.get("question_ko", ""), q.get("explanation_ko", "")]
            + list(q.get("choices") or []))
        invented = sorted(_fact_numbers(
            [q.get("question_en", ""), q.get("explanation_en", "")]
            + list(q.get("choices_en") or [])) - allowed)
        if invented:
            violations.append(
                f"quiz {q.get('id', '?')}: EN_INVENTED_NUMBER {invented[:6]}")
    return violations


class WhopirKoValidationError(ValueError):
    """WHOPIR 상세 국문 병기 게이트 위반 — fail-closed. main() 전용(하단 참조)."""


def validate_whopir_ko(cards_or_briefs: list[dict[str, Any]]) -> list[str]:
    """WHOPIR 상세 블록 발행 게이트 — `validate_wl_violations` 의 WHOPIR 판(순수 함수).

    [2026-08-25] WHOPIR 는 상세를 확보하고도 두 계층에서 조용히 빈약해질 수 있었다:
    수집 유실(#777 inmemory 가림·#784 섹션 회수율)과 **번역 미생산**(ncr_ko 는 프롬프트
    지시뿐, 빠지면 영문 단독으로 degrade). 483 `observations_ko`·WL `statement_ko` 와 같은
    2겹으로 끌어올린다: 조립 선행검출(`assemble_publish_brief._lint_whopir_ko` 게이트 7)
    + 여기 배포 fail-closed. 과거 발행분(07-27 #475 · 08-03 #779 · 08-24 #778/#784)은
    전건 병기 완료 실측(20카드 missing 0)이라 전 브리프 무조건 검사가 안전하다.

    검사 대상 = deterministic_detail.type == "whopir_report" 인 카드:
      1. outcome 이 있는데 outcome_ko 없음 → MISSING_OUTCOME_KO
      2. 섹션 text 가 있는데 text_ko 없음 → MISSING_SECTION_TEXT_KO
      3. 섹션 title 이 있는데 title_ko 없음 → MISSING_SECTION_TITLE_KO
    (reliance 인용 행은 기관명·일자 verbatim 설계라 국문 요구가 없다. 상세 블록이 없는
    링크 카드는 검사 대상이 아니다 — 구조화 실패의 정직한 degrade 는 허용.)
    """
    violations: list[str] = []

    def _ok(v: Any) -> bool:
        return isinstance(v, str) and bool(v.strip())

    def _check_card(card: dict[str, Any], brief_label: str) -> None:
        dd = card.get("deterministic_detail")
        if not isinstance(dd, dict) or dd.get("type") != "whopir_report":
            return
        card_id = card.get("id") or card.get("render_order") or "?"
        if _ok(dd.get("outcome")) and not _ok(dd.get("outcome_ko")):
            violations.append(f"{brief_label} / card {card_id} / outcome: MISSING_OUTCOME_KO")
        for s in (dd.get("sections") or []):
            no = s.get("no", "?")
            if _ok(s.get("text")) and not _ok(s.get("text_ko")):
                violations.append(
                    f"{brief_label} / card {card_id} / section #{no}: MISSING_SECTION_TEXT_KO")
            if _ok(s.get("title")) and not _ok(s.get("title_ko")):
                violations.append(
                    f"{brief_label} / card {card_id} / section #{no}: MISSING_SECTION_TITLE_KO")

    for item in cards_or_briefs:
        if "brief" in item and "cards" in item:
            label = item["brief"].get("publish_date") or item["brief"].get("run_date_kst") or "?"
            for card in (item.get("cards") or []):
                _check_card(card, label)
        else:
            _check_card(item, "?")

    return violations


# 이 호부터 막는다 — 앞 호의 어긋남은 정정 PR 이 따로 고친다(소급하면 배포가 전부 멈춘다).
FINDING_TOTAL_GATE_FROM = "2026-12-28"


class FindingTotalValidationError(RuntimeError):
    """맨 위 지적 건수가 같은 카드의 다른 칸과 어긋난다."""


def validate_finding_totals(briefs: list[dict[str, Any]]) -> list[str]:
    """483·경고서한 맨 위 건수 ↔ 본문 번호·요약 건수(판정은 card_weight 하나)."""
    out: list[str] = []
    for b in briefs:
        date = str((b.get("brief") or {}).get("publish_date") or "")
        if date < FINDING_TOTAL_GATE_FROM:
            continue
        for c in b.get("cards") or []:
            out += [f"{date} / card {c.get('id')} / {p}" for p in _cw.finding_total_problems(c)]
    return out


def _validate_briefs_or_raise(data_dir: Path) -> None:
    """main() 전용 fail-closed 게이트 호출부. 실제 배포 대상(`--data`) 브리프를 로드해
    검증하고, 위반이 하나라도 있으면 즉시 raise(빌드 전체 실패 → CI red)."""
    briefs = load_briefs(data_dir)
    violations = validate_483_observations(briefs)
    if violations:
        raise Fda483ObservationValidationError(
            "483 Observation 발행 게이트 위반 — 발행 차단(brief file / card id / "
            "observation number / fail code):\n" + "\n".join(f"  · {v}" for v in violations)
        )
    wl_violations = validate_wl_violations(briefs)
    if wl_violations:
        raise WlViolationValidationError(
            "WL 위반항목 국문 병기 게이트 위반 — 발행 차단(brief file / card id / "
            "violation number / fail code):\n" + "\n".join(f"  · {v}" for v in wl_violations)
        )
    whopir_missing = validate_whopir_ko(briefs)
    if whopir_missing:
        raise WhopirKoValidationError(
            "WHOPIR 상세 국문 병기 게이트 위반 — 발행 차단(brief file / card id / "
            "field / fail code):\n" + "\n".join(f"  · {v}" for v in whopir_missing)
        )
    totals = validate_finding_totals(briefs)
    if totals:
        raise FindingTotalValidationError(
            "지적 건수 게이트 위반 — 발행 차단(발행일 / card id / 사유):\n" + "\n".join(f"  · {v}" for v in totals))
    # [다국어 5단계] 영문 서사가 없는 수치를 말하면 발행을 막는다(생성 경로 하나 = 게이트 하나).
    en_invented = validate_brief_en_facts(briefs)
    if en_invented:
        raise BriefEnFactValidationError(
            "영문 브리프 사실 게이트 위반 — 발행 차단(brief / card id / fail code):\n"
            + "\n".join(f"  · {v}" for v in en_invented)
        )


def main(argv: list[str] | None = None) -> int:
    # 좁은 콘솔 인코딩(Windows cp949 등)에서 출력이 죽지 않게 한다 — cp949 는 한글은
    # 찍어도 em-dash/불릿 같은 글자를 못 찍어 UnicodeEncodeError 로 죽는다. ubuntu CI 는
    # UTF-8 이라 이 결함이 초록으로 숨는다. brief_lint.py 등과 동형.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(description="GRM 웹 렌더러 (JSON → 정적 사이트)")
    ap.add_argument("--data", type=Path, default=DATA_DIR, help="브리프 JSON 디렉터리")
    ap.add_argument("--out", type=Path, default=DIST_DIR, help="정적 사이트 출력 디렉터리")
    ap.add_argument("--glance", type=Path, default=BRIEF_GLANCE_FILE,
                    help="브리프 주간 현황 국가·분류 정본(brief_glance_refresh.py 산출)")
    args = ap.parse_args(argv)
    _validate_briefs_or_raise(args.data)  # fail-closed — 위반 시 여기서 raise, exit 0 도달 안 함
    meta = render_site(args.data, args.out, glance_file=args.glance)
    print(f"빌드 완료: {meta['briefs']}개 브리프 → {meta['out_dir']}  "
          f"(최신호 {meta['latest']}, {len(meta['written'])}개 파일)")
    for w in meta["written"]:
        print(f"  · {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
