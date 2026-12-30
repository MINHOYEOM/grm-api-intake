#!/usr/bin/env python3
"""[검색 유입] 문서 단위 페이지(`/findings/doc/{id}/`)의 정본 데이터를 다시 만든다.

## 왜

`/findings/` 는 런타임 RPC 검색 앱이라 HTML 에 지적 본문이 없다. 분류·국가·기관 모음
페이지(`findings_facets_refresh.py`)가 축 단위 표면을 만들었지만, 그건 축마다 최근 6건만
싣는다 — 나머지 본문은 여전히 어디에도 정적으로 존재하지 않는다. 실사 보고서 한 건을
통째로 담는 문서 페이지가 그 구멍을 메운다.

## 무엇을 페이지로 만드나 — 지적 3건 이상(단, 소스를 통째로 지우는 임계는 면제)

지적 1~2건짜리 문서는 본문이 얇아 저품질 대량 페이지로 읽힌다(사이트 전체 평가에 손해).
3건 이상이면 실사 보고서로서 최소한의 서술이 성립한다.

**[2026-08-27] 다만 그 임계가 어떤 소스의 문서를 하나도 남기지 못한다면, 그 임계는 그
소스에 대해 '얇음'이 아니라 '존재'를 재고 있는 것이다.** 실측 문서당 지적 1건 비율:
EMA(EU GMP NCR) 100% · MHRA 100% · MFDS 89% · FDA 28% · HC 16%. EU 비준수 보고서는
지적 1건이 곧 보고서 전체라 얇은 게 아니라 그 문서의 전부이고, 실제로 두 기관이
'문서로 찾기'에서 통째로 사라져 있었다(사용자 피드백: "다른 정보도 있는데 왜 뺐는지").
그래서 **그 소스의 최대 지적 수가 임계 미만이면 면제**한다 — 판정은 손목록이 아니라
수집한 데이터에서 파생하므로 새 소스가 들어와도 자동이다. 임계가 실제로 얇은 문서를
거르는 소스(FDA·HC·MFDS)에서는 종전과 똑같이 동작한다.

뺀 것은 침묵시키지 않고 건수를 표준출력과 화면(축 색인)에 남긴다.

## 이 페이지가 다루는 것은 실명 업체의 규제 기록이다

그래서 문구 규율을 데이터·템플릿 양쪽에 못박는다:

  1. **원문이 권위다** — 모든 페이지가 규제기관 공개 원문(`evidence_url`)으로 직결된다.
     우리가 판단을 덧붙이지 않는다(요약·논평 필드 자체를 만들지 않는다).
  2. **날짜를 앞세운다** — 지적은 시점의 기록이다. 발행일이 없는 문서는 페이지를 만들지
     않는다(언제인지 모르는 지적은 현재 상태로 오독된다).
  3. **후속 조치 가능성을 밝힌다** — 483·실사 지적은 대개 시정 절차가 뒤따른다. 그 사실을
     템플릿 고정 문구로 적는다(데이터에는 없는 사실을 지어내지 않되, 없는 것을 있는 것처럼
     읽히게 두지도 않는다).
  4. **값 무변형** — 본문을 자르지 않는다. 저장소는 원문 절단으로 두 번 데였다.

## 권한

`findings_search` 를 **anon 키**로 부른다 — RLS 가 공개 집합을 정의하므로 anon 이라야
화면에 실제로 보이는 것과 같다. service-role 은 비공개 행까지 끌어와 공개 페이지가
존재하지 않는 기록을 노출하게 된다(= 이 스크립트에서는 사고).

## 게이트

  · 0건 가드 — 문서 0건이면 아무것도 쓰지 않는다(RPC 장애를 "문서가 없다"로 커밋하면
    다음 렌더가 페이지 수천 장을 지운다).
  · 페이지 조회가 재시도(PAGE_ATTEMPTS) 후에도 한 장이라도 실패하면 전면 중단(부분 상태를
    기준선으로 남기지 않는다 — 11-07 사례).
  · 발행일·원문 링크·국문 본문이 없는 문서는 제외하고 사유별로 센다.
"""
from __future__ import annotations

import argparse
import json
import os
import hashlib
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import requests

import source_text_policy
from ko_wording_guard import public_ko_text

import ncr_deficiencies
from grm_cli import normalize_supabase_url as _normalize_supabase_url

sys.path.append(str(Path(__file__).resolve().parent / "web"))
import finding_order  # noqa: E402

SCHEMA_VERSION = "grm-findings-docs/v1"
RPC_NAME = "findings_search"
DEFAULT_OUT = Path(__file__).resolve().parent / "web" / "data" / "findings_docs.json"

DEFAULT_MIN_FINDINGS = 3
# [12-23] 이미 공개된 문서 페이지는 지적이 임계 아래로 줄어도 1건이라도 남으면 계속 싣는다
# (apply_thickness_gate 의 previously_paged). 그 몫이 실린 문서의 이 비율을 넘으면 문서가
# 얇아진 게 아니라 상류 데이터 모양이 바뀐 것으로 보고 아무것도 쓰지 않는다 — 면제 과반
# 안전장치와 같은 계열이다. 12-23 실측은 6/약 2,600장(0.2%)이다.
RETAINED_MAX_FRACTION = 0.05
DEFAULT_PAGE_SIZE = 100
# [12-25] 부적합 문서는 결함을 나눠 담은 문서와 한 줄로 담긴 문서가 섞인다. 나눈 문서가 하나라도 생기면 소스
# 최대 지적 수가 임계를 넘어 위 '소스 소거 면제'가 풀리고, 새로 오는 한 줄짜리 문서가 페이지를 잃는다.
# 한 줄이어도 보고서 전체라 얇은 문서가 아니다 — 이 두 소스는 임계를 걸지 않는다.
WHOLE_DOCUMENT_SOURCES = frozenset({"EU GMP NCR (EudraGMDP)", "MHRA GMP NCR"})


# 페이지 한 장을 몇 번까지 쳐 보는가. 실패 원인은 대개 statement timeout 이고 일시적이다
# — 재시도가 없으면 한 번의 실패가 그 페이지의 문서 100건을 영구히 지운다.
PAGE_ATTEMPTS = 4
PAGE_RETRY_BACKOFF_SEC = 2.0
# 호출 사이 간격. RPC 한 장이 약 0.76초인데 anon 역할의 statement_timeout 은 3초라
# 여유가 4배뿐이다 — 62장을 쉼 없이 몰아치는 것이 타임아웃의 직접 원인이었다.
PAGE_PACING_SEC = 0.3
# 즉시 재시도(PAGE_ATTEMPTS)로도 안 된 페이지는 바로 포기하지 않고 맨 끝에 식힌 뒤 다시
# 친다 — 라운드마다 쉬는 초. [2026-11-15] 52/69 장이 3분 남짓한 즉시 재시도 4회 내내
# 500(statement timeout)이었고, 나머지 68장은 멀쩡했다. DB 가 잠깐 바쁜 구간에 같은 장을
# 연달아 친 것이 문제라, 시간을 두고 다시 치면 대개 지나간다. 그래도 남으면 종전대로
# 전면 중단한다(부분 스냅샷은 만들지 않는다).
DEFERRED_RETRY_COOLDOWNS_SEC = (30.0, 90.0)

# [12-24] 읽는 사이 DB 가 바뀌면(GRM API Intake (Daily) 가 같은 시각에 문서를 넣거나 숨김) 날짜순
# 페이지 경계가 밀린다. 다시 읽기 전 식히는 시간(라운드마다). 수집 런은 약 15분이라 두세 번이면 끝난다.
SNAPSHOT_REREAD_COOLDOWNS_SEC = (120.0, 300.0)

# document_id 가 그대로 URL 경로가 된다 — 안전하지 않은 값은 페이지를 만들지 않는다.
_SLUG_OK = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_SLUG_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_slug(doc_id: str) -> "str | None":
    """URL 안전 슬러그. 안전한 id 는 그대로(기존 URL 불변), 아니면 결정론 변환.

    [2026-08-27] 종전에는 안전하지 않은 id 를 통째로 기각했는데, 그 규칙이 MHRA 를
    **전량** 침묵 소실시켰다 — MHRA 문서 id 는 기관 원문 형식이 "Insp GMP/GDP/IMP
    322/14798-0032[I]" 라 공백·슬래시·대괄호가 항상 들어 있다. id 형식은 기관이 정하는
    것이라 우리 기각 규칙이 곧 기관 차별이 된다. 변환 규칙:
      · 안전하지 않은 문자 연쇄 → '-' 하나 (읽을 수 있는 몸통 유지)
      · 원본 id 의 sha1 앞 8자를 접미 (몸통 축약·문자 치환으로 인한 충돌 차단)
    같은 id 는 언제나 같은 슬러그다(재실행 안정). 빈 id 만 None."""
    if not doc_id:
        return None
    if _SLUG_OK.match(doc_id):
        return doc_id
    body = _SLUG_UNSAFE.sub("-", doc_id).strip("-")[:80].rstrip("-")
    tail = hashlib.sha1(doc_id.encode("utf-8")).hexdigest()[:8]
    slug = f"{body}-{tail}" if body else f"doc-{tail}"
    return slug if _SLUG_OK.match(slug) else None


_DATE_OK = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _collect_inspector_names(doc: dict[str, Any]) -> list[str]:
    """[실사관 표기 · 문서 페이지 2026-08-31] 문서의 여러 finding 행에 흩어진
    `inspector_names`(jsonb 배열 — 036 마이그레이션이 `findings_search` RPC 의 finding[]
    투영에 실은 컬럼)를 문서 단위로 모은다.

    같은 실사관이 여러 지적 행에 반복해서 실리므로(FDA 483 은 관찰마다 서명자 배열을
    되풀이해 담는다) **등장 순서를 보존한 채 중복만 제거**한다.

    ★정제(비문자열 방어·공백 제거·strip·개수 상한)는 **여기서 하지 않는다** — 카드
    경로(FDA483 관찰 카드)의 선례를 따른다: card_scaffold 는 raw.fda483_inspectors 를
    무변형으로 옮기고(수집기=무변형 producer), `web/render.py` 의 `_sanitize_inspector_names`
    가 표시 직전 딱 한 곳에서 방어적으로 정제한다. 이 스크립트도 같은 계약을 따라 수집
    단계에서는 원값을 그대로 모으기만 하고(중복 제거는 정제가 아니라 문서 단위로 접는
    구조적 조작이라 producer 층에서 해도 안전), 정제는 `web/render.py` 의
    `doc_inspector_line()` 이 표시 직전에 한 번만 한다 — 두 곳에서 정제하면 계약이
    갈라질 위험만 커진다(findings.js sanitizeInspectorNames() 와의 3자 계약 동일성이
    이미 주석으로 명시돼 있다)."""
    seen: list[str] = []
    seen_set: set[str] = set()
    for f in doc.get("findings") or []:
        names = f.get("inspector_names")
        # ★list 가 아니면 건너뛴다(단순 truthy 검사가 아니다) — `for name in "a string"`
        # 은 문자열을 한 글자씩 순회해 각 글자가 isinstance(str) 을 통과하므로, 값이
        # 문자열 하나로 잘못 들어와도 "정제 없음" 원칙과 무관하게 글자 단위 오염이
        # 생긴다. 이건 정제(내용 판단)가 아니라 자료형 방어라 producer 층에서 해도 된다.
        if not isinstance(names, list):
            continue
        for name in names:
            if not isinstance(name, str):
                continue
            if name not in seen_set:
                seen_set.add(name)
                seen.append(name)
    return seen


def post_search(base_url: str, anon_key: str, payload: dict[str, Any],
                *, timeout: int = 120) -> dict[str, Any]:
    resp = requests.post(
        f"{base_url}/rest/v1/rpc/{RPC_NAME}",
        headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}",
                 "Content-Type": "application/json"},
        json=payload, timeout=timeout,
    )
    resp.raise_for_status()
    # [2026-12-29 · MHRA 이용 조건] DB 가 아직 옛 원문을 내려줘도 커밋되는 자료에는 요약만 실린다.
    return source_text_policy.sanitize_search_response(resp.json())


def document_view(doc: dict[str, Any], *, min_findings: int,
                  reject: Counter) -> "dict[str, Any] | None":
    """문서 1건의 표시용 투영. 규율을 못 지키면 None(사유를 세어 침묵을 막는다)."""
    doc_id = (doc.get("document_id") or "").strip()
    slug = _safe_slug(doc_id)
    if slug is None:
        reject["URL 로 쓸 수 없는 문서 id"] += 1
        return None

    published = (doc.get("published_date") or "").strip()
    if not _DATE_OK.match(published):
        # 언제인지 모르는 지적은 현재 상태로 오독된다.
        reject["발행일 없음"] += 1
        return None

    firm = (doc.get("firm_name") or doc.get("firm_key") or "").strip()
    if not firm or firm.isdigit():
        # 업체명이 비었거나 숫자뿐이면(실측 FDA 2건 — 수집 원천의 결손) 제목이
        # "1021343 — FDA 483 지적사항"이 된다. 누구에 대한 기록인지 말할 수 없는
        # 페이지는 만들지 않는다.
        reject["업체명 없음(숫자뿐이거나 빈 값)"] += 1
        return None

    evidence = (doc.get("evidence_url") or "").strip()
    if not evidence.startswith(("http://", "https://")):
        # 원문으로 못 보내는 페이지는 우리 주장만 남는다.
        reject["원문 링크 없음"] += 1
        return None

    findings = []
    for f in doc.get("findings") or []:
        text = public_ko_text(f).strip()
        if not text:
            continue
        # 화면에 쓰는 것만 싣는다 — 이 파일은 국문 본문 167만 자를 담아 이미 9MB 급이라
        # "혹시 쓸까 봐" 넣는 필드 하나가 수백 KB 다(category_code 는 label 과 중복).
        row: dict[str, Any] = {
            "finding_id": f["finding_id"],
            "text_ko": text,                              # 무변형 — 자르지 않는다
            "category_label_ko": f.get("category_label_ko") or "",
        }
        # [다국어 4단계 2026-09-04] 규제기관이 쓴 **원문**. 영어판 문서 페이지의 본문이
        # 이것이다 — 공개 지적의 91.6%가 원문 영어라, 새로 번역하는 게 아니라 덧씌운
        # 한국어 층을 걷어내면 된다(설계 문서 §1).
        #   ★국문과 **다를 때만** 싣는다. 원문이 한국어인 지적(식약처 등 8.4%)은 두 값이
        #     같아서, 넣으면 같은 문장을 파일에 두 번 적는 것이다. `cfr_refs`·
        #     `inspector_names` 와 같은 "값이 있을 때만 키를 싣는다" 규율의 연장이다.
        #   ★위 "혹시 쓸까 봐 금지" 규율과 어긋나지 않는 근거: 소비처가 확정됐다
        #     (영어 문서·모음·조항 페이지). 소비처 없이 미리 넣지 않는다는 뜻이지,
        #     쓰는 값을 빼 두라는 뜻이 아니다.
        orig = (f.get("finding_text") or "").strip()
        if orig and orig != text:
            row["text_orig"] = orig
        # [조항 착지 2026-09-03] 인용 조항(21 CFR 등). **값이 있을 때만** 키를 싣는다 —
        # inspector_names 와 같은 규율이다(빈 배열을 넣으면 조항 없는 88% 레코드가 전부
        # `"cfr_refs": []` 를 새로 얻어 기존 바이트가 흔들린다).
        #
        # 위 "혹시 쓸까 봐 금지" 규율과 어긋나지 않는 근거: 용어사전 "관련 조항"이 지금
        # 체크리스트로만 착지하는데(#883), 그건 런타임 RPC 라 검색엔진에 보이지 않는다.
        # 조항별 정적 페이지를 만들려면 렌더 시점에 이 값이 있어야 하고, 그 소비처가
        # 이 커밋의 직후 작업이다. 실측 부담은 +310KB(8.8MB 대비 3.5%)로 국문 본문
        # 4.4MB·영문 원문 8.5MB 와 자릿수가 다르다 — 영문 원문을 싣지 않는 이유이기도 하다.
        cfr_refs = [str(r).strip() for r in (f.get("cfr_refs") or []) if str(r).strip()]
        if cfr_refs:
            row["cfr_refs"] = cfr_refs
        findings.append(row)
    if not findings:
        # 국문 본문이 하나도 없으면 페이지를 만들 수 없다(임계와 무관한 절대 조건).
        reject["국문 지적 0건"] += 1
        return None

    seen: list[str] = []
    for f in findings:
        label = f["category_label_ko"]
        if label and label not in seen:
            seen.append(label)

    view: dict[str, Any] = {
        "document_id": doc_id,
        "slug": slug,
        "agency": doc.get("agency") or "",
        "source": doc.get("source") or "",
        "firm_name": firm,
        # 같은 업체의 다른 기록을 잇는 데 쓴다. **표시명이 아니라 정규화 키로 묶는다** —
        # "Intas Pharmaceuticals Limited"와 "Intas Pharmaceuticals Ltd."는 표시명이 다르지만
        # 같은 업체이고, 그 정규화는 이미 FIND-FIRM-ALIAS 가 `firm_key` 로 해 두었다.
        "firm_key": doc.get("firm_key") or "",
        "published_date": published,
        # 규제기관이 실사한 날. `published_date`(우리가 문서를 확보한 날)를 **대체하지
        # 않고** 나란히 싣는다 — 둘은 다른 축이라 화면이 어느 쪽인지 밝힐 수 있어야 한다.
        # 경고서한은 실사 문서가 아니라 대상에서 뺐다(mig 066 의 범위 주석 참조).
        # ★캐나다 실사는 두 값이 **같다** — 원천이 공개일을 주지 않아 수집기가 실사
        #   시작일을 published_date 에 넣기 때문이다(mig 069). 화면은 같으면 한 번만
        #   적는다(render.doc_page_description).
        "inspection_date": (doc.get("inspection_date") or "").strip(),
        "evidence_url": evidence,
        "categories": seen,
        "findings": findings,
    }
    # [실사관 표기 · 문서 페이지 2026-08-31] 있을 때만 키를 싣는다 — 빈 배열을 넣으면
    # 기존 레코드(FDA 483 이 아닌 대다수)가 전부 `"inspector_names": []`를 새로 얻어
    # 바이트가 흔들린다(기존 레코드 바이트 불변이 목적). 정제는 여기서 하지 않는다
    # (_collect_inspector_names 주석 참조 — 표시 직전 render.doc_inspector_line() 이
    # 유일한 정제 지점).
    inspector_names = _collect_inspector_names(doc)
    if inspector_names:
        view["inspector_names"] = inspector_names
    return view


def firm_record_view(doc: dict[str, Any]) -> "dict[str, Any] | None":
    """[업체 축 2026-12-16] 업체 페이지에 싣는 문서 한 줄 — 개별 페이지가 없는 문서용.

    업체 페이지는 그 업체의 **공개 문서 전부**를 보여야 한다. 개별 페이지는 지적 3건
    이상만 만들므로(두께 게이트), 회수·행정처분·짧은 경고서한 같은 문서는 업체 이력에서
    통째로 빠져 있었다. 그 문서들을 원문 링크로 이어 주는 최소한의 칸만 싣는다.

    ★업체 키·발행일·원문 링크가 있어야 한다 — 누구의, 언제의, 어디 원문인지 못 대는
      줄은 업체 이력에 실을 수 없다. 대표 문장(`gist`)은 첫 지적의 국문 그대로다(자르지
      않는다 — 길이는 화면이 정한다).
    """
    doc_id = (doc.get("document_id") or "").strip()
    firm_key = (doc.get("firm_key") or "").strip()
    firm = (doc.get("firm_name") or firm_key).strip()
    published = (doc.get("published_date") or "").strip()
    evidence = (doc.get("evidence_url") or "").strip()
    if (not doc_id or not firm_key or not firm or firm.isdigit()
            or not _DATE_OK.match(published)
            or not evidence.startswith(("http://", "https://"))):
        return None
    findings = doc.get("findings") or []
    gist = ""
    cats: list[str] = []
    for f in findings:
        text = public_ko_text(f).strip()
        if text and not gist:
            gist = text
        label = f.get("category_label_ko") or ""
        if label and label not in cats:
            cats.append(label)
    row: dict[str, Any] = {
        "document_id": doc_id,
        "agency": doc.get("agency") or "",
        "source": doc.get("source") or "",
        "firm_name": firm,
        "firm_key": firm_key,
        "published_date": published,
        "evidence_url": evidence,
        "n_findings": len(findings),
    }
    if gist:
        row["gist"] = gist
    if cats:
        row["categories"] = cats
    return row


def split_firm_records(records: dict[str, dict[str, Any]],
                       docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """개별 페이지가 있는 문서를 뺀 나머지 업체 기록(문서 id 순 — 결정론·작은 diff)."""
    paged = {d["document_id"] for d in docs}
    return [records[k] for k in sorted(records) if k not in paged]


def check_firm_record_parity(reported: "int | None", seen: set[str],
                             records: dict[str, dict[str, Any]],
                             docs: list[dict[str, Any]],
                             firm_records: list[dict[str, Any]]) -> None:
    """[게이트] 공개 문서 하나하나가 업체 이력에 실리는지 DB 숫자와 맞춘다.

    · RPC 가 말한 공개 문서 수(totals.documents) = 실제로 받은 서로 다른 문서 수
    · 받은 문서 가운데 업체 기록이 되는 것 = 개별 페이지 문서 ∪ 업체 기록(빠짐·겹침 0)
    하나라도 어긋나면 아무것도 쓰지 않는다 — 업체 페이지가 다시 조용히 가벼워지는 것을 막는다.
    """
    if reported is not None and reported != len(seen):
        raise SystemExit(f"업체 기록 대조 실패: 공개 문서 {reported:,}건인데 받은 문서는 "
                         f"{len(seen):,}건입니다. 아무것도 쓰지 않습니다.")
    paged = {d["document_id"] for d in docs}
    light = {r["document_id"] for r in firm_records}
    if paged & light:
        raise SystemExit(f"업체 기록 대조 실패: 페이지 문서와 업체 기록이 {len(paged & light)}건 겹칩니다.")
    missing = set(records) - paged - light
    if missing:
        raise SystemExit(f"업체 기록 대조 실패: 업체 기록에서 빠진 공개 문서 {len(missing):,}건 "
                         f"(예: {sorted(missing)[:3]}). 아무것도 쓰지 않습니다.")


def previously_paged_ids(path: Path, log=None) -> set[str]:
    """직전에 커밋된 정본에 페이지가 있던 문서 id.

    · 파일이 **없으면** 경고하고 빈 집합(유지 없이 종전 규칙). 처음 만드는 정본이거나 경로가
      바뀐 경우라, 막으면 첫 생성이 불가능하다. 워크플로 요약에 보이도록 ::warning:: 으로 찍는다.
    · 파일이 **있는데 못 읽거나 문서가 0건이면 멈춘다** — 그대로 가면 이미 공개된 얇은 문서들이
      조용히 빠지고, 몇 장뿐이라 문서 수 축소 게이트(10%)도 못 잡는다.
    """
    if not path.exists():
        msg = (f"::warning::직전 정본이 없습니다({path}) — 이미 실린 문서 유지 규칙 없이 "
               f"새 문서 기준으로만 거릅니다.")
        (log or print)(msg)
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ids = {str(d.get("document_id") or "") for d in data.get("documents") or []} - {""}
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        raise SystemExit(f"직전 정본을 읽지 못했습니다({path}: {type(exc).__name__}: {exc}) — "
                         f"이미 실린 문서가 조용히 빠질 수 있어 아무것도 쓰지 않습니다.")
    if not ids:
        raise SystemExit(f"직전 정본에 문서가 0건입니다({path}) — 이미 실린 문서가 조용히 빠질 수 "
                         f"있어 아무것도 쓰지 않습니다.")
    return ids


def apply_thickness_gate(docs: list[dict[str, Any]], *, min_findings: int,
                         reject: Counter, log=None,
                         previously_paged: "set[str] | None" = None,
                         retained: "list[str] | None" = None) -> list[dict[str, Any]]:
    """얇은 문서를 거르되, **임계가 소스를 통째로 지우는 경우는 면제**한다.

    판정은 수집한 데이터에서 파생한다 — 그 소스의 최대 지적 수가 임계 미만이면 임계는
    그 소스에 대해 얇음이 아니라 존재를 재고 있는 것이다(파일 상단 docstring 참조).
    손열거가 아니라 규칙이라 새 소스가 들어와도 자동으로 판정된다.

    [12-23] ``previously_paged`` = 직전에 커밋된 정본에 페이지가 있던 문서 id. 임계는
    **새 문서**에만 건다. 겹친 지적을 정리(superseded·not_finding)하면 3건이던 서한이 1~2건이
    되는데, 그것만으로 공개된 페이지(브리프에 실린 서한 포함)가 404 가 되면 안 된다. 그런
    문서는 지적이 1건이라도 남으면 계속 싣고 ``retained`` 에 id 를 적는다(침묵 금지). 지적이
    0건이 된 문서는 document_view 단계에서 이미 빠진다.
    """
    peak: dict[str, int] = {}
    for d in docs:
        a = d.get("agency") or ""
        peak[a] = max(peak.get(a, 0), len(d["findings"]))
    exempt = {a for a, mx in peak.items() if mx < min_findings}
    # ★안전장치 — 면제가 **과반**이면 그건 소스의 성질이 아니라 데이터 모양이 바뀐 것이다.
    #   상류가 findings 배열을 잘라 보내면 모든 소스가 얇아져 전량 면제되고, 두께 게이트가
    #   통째로 사라진 채 문서가 배로 불어난 스냅샷이 조용히 커밋된다(축소 게이트는 증가를
    #   못 잡는다). 그 상태를 기준선으로 남기지 않는다.
    if peak and len(exempt) * 2 > len(peak):
        raise SystemExit(
            f"임계 면제가 과반입니다({len(exempt)}/{len(peak)} 소스) — 소스 성질이 아니라 "
            f"상류 데이터 모양이 바뀐 것으로 봅니다. 아무것도 쓰지 않습니다. "
            f"소스별 최대 지적 수: {dict(sorted(peak.items()))}")
    if exempt and log:
        for a in sorted(exempt):
            log(f"  · 임계 면제: {a} — 최대 지적 {peak[a]}건 < {min_findings}"
                f"(임계가 이 소스를 통째로 지운다)")
    prev = previously_paged or set()
    kept = []
    held: list[str] = []
    for d in docs:
        if (len(d["findings"]) >= min_findings or (d.get("agency") or "") in exempt
                or d.get("source") in WHOLE_DOCUMENT_SOURCES):
            kept.append(d)
        elif d.get("document_id") in prev:
            kept.append(d)
            held.append(d["document_id"])
        else:
            reject[f"국문 지적 {min_findings}건 미만"] += 1
    if held and len(held) > len(kept) * RETAINED_MAX_FRACTION:
        raise SystemExit(
            f"임계 미만인데 이미 실려 있어 남긴 문서가 {len(held):,}/{len(kept):,}장입니다"
            f"(상한 {RETAINED_MAX_FRACTION:.0%}) — 문서가 얇아진 것이 아니라 상류 데이터 모양이 "
            f"바뀐 것으로 봅니다. 아무것도 쓰지 않습니다.")
    if held and log:
        log(f"  · 이미 실린 문서 유지: {len(held)}장 — 지적이 {min_findings}건 아래로 줄었지만 "
            f"1건 이상 남음: {sorted(held)}")
    if retained is not None:
        retained.extend(sorted(held))
    return kept


def fetch_page(base_url: str, anon_key: str, page: int, page_size: int, log,
               *, total: "int | None" = None) -> dict[str, Any]:
    """페이지 한 장. 실패하면 물러섰다 다시 친다. 끝내 안 되면 마지막 예외를 올린다.

    ★첫 장도 여기를 지난다. 처음에는 2페이지부터만 재시도를 걸었는데, 바로 그 다음
    실행에서 **첫 장이 500 으로 죽어 런 전체가 중단**됐다 — 실패는 페이지 번호를 가리지
    않는다(부하성이다). 한 곳으로 모아 모든 호출이 같은 보호를 받게 한다.

    실측 근거: `findings_search` 한 장의 소요는 약 0.76초인데 anon 역할의
    statement_timeout 은 **3초**다. 여유가 4배뿐이라, 62장을 쉼 없이 몰아치면 몇 장이
    넘어간다. 그래서 재시도와 함께 호출 사이에 짧게 쉰다.
    """
    where = f"{page}/{total}" if total else str(page)
    payload = {"p_q": "", "p_page": page, "p_docs_per_page": page_size}
    last_exc: "Exception | None" = None
    for attempt in range(1, PAGE_ATTEMPTS + 1):
        try:
            return post_search(base_url, anon_key, payload)
        except Exception as exc:                          # noqa: BLE001 — 재시도 대상
            last_exc = exc
            if attempt < PAGE_ATTEMPTS:
                log(f"  · page {where} 재시도 {attempt}/{PAGE_ATTEMPTS - 1}: {exc}")
                time.sleep(PAGE_RETRY_BACKOFF_SEC * attempt)
    assert last_exc is not None
    raise last_exc


def read_snapshot(base_url: str, anon_key: str, *, page_size: int, log) -> dict[str, Any]:
    """공개 문서 전부를 한 번 읽는다 — 문서 id 마다 **한 번만** 담는다.

    [12-24] `findings_search` 는 날짜 내림차순 + LIMIT/OFFSET 이라, 읽는 도중 새 문서가 들어오면
    뒤 페이지가 한 칸씩 밀려 경계의 문서가 **다음 장에 또** 나온다. 12-24 08:13 실행은 같은
    시각에 돈 수집(Daily, 08:03~08:18)과 겹쳐 3건이 두 번씩 담겼고(문서 3,827 = 실제 3,824),
    `seen` 이 집합이라 총계 대조는 통과했다. 거꾸로 문서가 숨겨지면 경계 문서 하나를 건너뛴다.

    같은 id 가 다시 오면 **나중에 읽은 쪽**을 남긴다 — 더 늦은 DB 상태라서다. 다만 겹침이
    하나라도 있으면 그 스냅샷은 두 시점이 섞인 것이라 collect_documents 가 통째로 다시 읽는다.
    문서 판정(document_view)·업체 기록·사유 집계는 여기서 하지 않는다 — 겹친 문서가 두 번
    세이지 않도록 다 읽은 뒤 한 번만 한다."""
    first = fetch_page(base_url, anon_key, 1, page_size, log)
    pages = int(first.get("pages") or 1)
    raw: dict[str, dict[str, Any]] = {}
    no_id: list[dict[str, Any]] = []
    dup = {"n": 0, "differ": 0, "ids": []}

    def absorb(resp: dict[str, Any]) -> None:
        for doc in resp.get("documents") or []:
            did = (doc.get("document_id") or "").strip()
            if not did:
                no_id.append(doc)          # document_view 가 사유로 센다
                continue
            if did in raw:
                dup["n"] += 1
                dup["differ"] += raw[did] != doc
                dup["ids"].append(did)
            raw[did] = doc

    absorb(first)
    deferred: list[int] = []
    for page in range(2, pages + 1):
        # 호출 사이에 짧게 쉰다 — 62장을 쉼 없이 몰아치는 것이 타임아웃의 직접 원인이다
        # (한 장 0.76초 / anon 한계 3초). 전체로는 20초 남짓이라 값싼 보험이다.
        time.sleep(PAGE_PACING_SEC)
        try:
            absorb(fetch_page(base_url, anon_key, page, page_size, log, total=pages))
        except Exception as exc:                          # noqa: BLE001 — 페이지별 격리
            deferred.append(page)
            log(f"  ! page {page}/{pages} 즉시 재시도 {PAGE_ATTEMPTS}회 실패 — 끝에 다시 친다: {exc}")
        if page % 10 == 0:
            log(f"  · {page}/{pages} 페이지 · 문서 {len(raw)}건")

    # 미룬 장은 식힌 뒤 라운드마다 다시 친다. 끝내 못 읽은 장만 실패로 센다.
    for rnd, cool in enumerate(DEFERRED_RETRY_COOLDOWNS_SEC, 1):
        if not deferred:
            break
        log(f"  · 미룬 페이지 {len(deferred)}장 {cool:.0f}초 뒤 재조회(라운드 {rnd}/"
            f"{len(DEFERRED_RETRY_COOLDOWNS_SEC)}): {deferred}")
        time.sleep(cool)
        still: list[int] = []
        for page in deferred:
            time.sleep(PAGE_PACING_SEC)
            try:
                absorb(fetch_page(base_url, anon_key, page, page_size, log, total=pages))
                log(f"  · page {page}/{pages} 재조회 성공(라운드 {rnd})")
            except Exception as exc:                      # noqa: BLE001 — 페이지별 격리
                still.append(page)
                log(f"  ! page {page}/{pages} 재조회 실패(라운드 {rnd}): {exc}")
        deferred = still

    reported = (first.get("totals") or {}).get("documents")
    reported_end = None
    if reported is not None:
        # 다 읽은 뒤 총계를 한 번 더 묻는다 — 처음과 다르면 읽는 사이 DB 가 바뀐 것이다.
        time.sleep(PAGE_PACING_SEC)
        reported_end = (fetch_page(base_url, anon_key, 1, page_size, log).get("totals") or {}).get("documents")
    return {"first": first, "pages": pages, "raw": raw, "no_id": no_id, "dup": dup,
            "failed_pages": deferred,
            "reported": int(reported) if reported is not None else None,
            "reported_end": int(reported_end) if reported_end is not None else None}


def snapshot_drift(snap: dict[str, Any]) -> "str | None":
    """읽는 사이 DB 가 바뀐 흔적. 없으면 None.

    · 같은 문서가 두 번 왔다(새 문서가 들어와 페이지가 밀림)
    · 처음과 끝의 공개 문서 총계가 다르다(넣음·숨김)
    · 받은 서로 다른 문서 수가 처음 총계와 다르다(숨김으로 경계 문서를 건너뜀) — 못 읽은 장이
      있으면 이 비교는 하지 않는다(그건 수집 실패로 따로 멈춘다)."""
    why = []
    if snap["dup"]["n"]:
        why.append(f"같은 문서 {snap['dup']['n']}건이 두 번 옴(내용 다름 {snap['dup']['differ']}건, "
                   f"예: {snap['dup']['ids'][:3]})")
    rep, end = snap["reported"], snap["reported_end"]
    if rep is not None and end is not None and rep != end:
        why.append(f"공개 문서 총계가 읽는 사이 {rep:,} → {end:,}")
    if rep is not None and not snap["failed_pages"] and len(snap["raw"]) + len(snap["no_id"]) != rep:
        why.append(f"받은 문서 {len(snap['raw']) + len(snap['no_id']):,}건 ≠ 공개 문서 {rep:,}건")
    return "; ".join(why) or None


def collect_documents(base_url: str, anon_key: str, *, min_findings: int,
                      page_size: int, log,
                      firm_records: "dict[str, Any] | None" = None,
                      previously_paged: "set[str] | None" = None,
                      retained: "list[str] | None" = None,
                      other_findings: "list[dict[str, Any]] | None" = None,
                      ) -> tuple[list[dict[str, Any]], Counter]:
    # 첫 장이 죽으면 pages 를 모르니 런 자체가 불가능하다 — 그래서 여기도 재시도를 거치고,
    # 그래도 안 되면 예외를 그대로 올려 **아무것도 쓰지 않는다**(빈 정본은 페이지 수천
    # 장을 지운다).
    snap = read_snapshot(base_url, anon_key, page_size=page_size, log=log)
    # [12-24] 읽는 사이 DB 가 바뀌었으면 식힌 뒤 통째로 다시 읽는다. 끝내 안정되지 않으면 멈춘다 —
    # 두 시점이 섞인 스냅샷은 겹침만 걸러도 그 사이 들어온 문서가 빠져 있다(부분 스냅샷과 같다).
    for rnd, cool in enumerate(SNAPSHOT_REREAD_COOLDOWNS_SEC, 1):
        why = snapshot_drift(snap)
        if not why or snap["failed_pages"]:
            break
        log(f"  ! 읽는 사이 DB 가 바뀜 — {why}. {cool:.0f}초 뒤 처음부터 다시 읽습니다"
            f"(라운드 {rnd}/{len(SNAPSHOT_REREAD_COOLDOWNS_SEC)})")
        time.sleep(cool)
        snap = read_snapshot(base_url, anon_key, page_size=page_size, log=log)
    why = None if snap["failed_pages"] else snapshot_drift(snap)
    if why:
        raise SystemExit(f"문서 스냅샷이 안정되지 않음 — {why}. 다시 읽기 "
                         f"{len(SNAPSHOT_REREAD_COOLDOWNS_SEC)}회 뒤에도 같아 아무것도 쓰지 않습니다.")
    if snap["dup"]["n"]:      # 못 읽은 장이 있어 위 판정을 건너뛴 경우에도 겹침은 남긴다
        log(f"  · 겹쳐 온 문서 {snap['dup']['n']}건은 한 번만 담음")

    first, pages = snap["first"], snap["pages"]
    reject: Counter = Counter()
    out: list[dict[str, Any]] = []
    failures = 0
    # [업체 축 2026-12-16] 받은 모든 공개 문서를 업체 기록 후보로도 모은다(두께 게이트와 무관).
    seen: set[str] = set(snap["raw"])
    records: dict[str, dict[str, Any]] = {}
    for doc in [snap["raw"][k] for k in snap["raw"]] + snap["no_id"]:
        rec = firm_record_view(doc)
        if rec:
            records[rec["document_id"]] = rec
        # ★임계는 여기서 걸지 않는다 — 소스 전체의 분포를 봐야 판정할 수 있다.
        view = document_view(doc, min_findings=1, reject=reject)
        if view:
            out.append(view)
    for page in snap["failed_pages"]:
        failures += 1
        # ★실패도 사유로 센다. log 로만 흘리면 그 페이지에 있던 문서 100건이 조용히
        # 사라지고, 축소 게이트(10%)를 넘지 않으면 그대로 자동 머지된다.
        reject[f"페이지 조회 실패(문서 최대 {page_size}건 누락)"] += 1

    out = apply_thickness_gate(out, min_findings=min_findings, reject=reject, log=log,
                               previously_paged=previously_paged, retained=retained)

    # ★한 장이라도 끝내 못 읽었으면(재시도 PAGE_ATTEMPTS 회 뒤에도) 스냅샷을 확정하지
    # 않는다. [2026-11-07] 한 장(문서 최대 100건)이 빠진 채 커밋됐는데 축소가 1.6% 라
    # 10% 게이트를 통과해 PR #1370 이 열렸고, 그 값이 링크드인 슬롯 숫자와 어긋나 CI 가
    # 3일간 빨갰다. 부분 스냅샷은 "덜 수집된 것"이지 "세상이 바뀐 것"이 아니다.
    if failures:
        raise SystemExit(
            f"페이지 수집 실패 {failures}/{pages} — 즉시 재시도({PAGE_ATTEMPTS}회)와 식힌 뒤 재조회"
            f"({len(DEFERRED_RETRY_COOLDOWNS_SEC)}라운드) 후에도 조회하지 "
            f"못한 페이지가 있어 불완전한 스냅샷입니다. 아무것도 쓰지 않습니다.")
    if not out:
        raise SystemExit("문서 0건 — 0건 가드. 아무것도 쓰지 않습니다.")

    # 문서 id 오름차순 = 결정론이자 **작은 diff**. 실사 기록은 한 번 발행되면 바뀌지 않아
    # 주간 재생성의 실제 변경분은 신규분뿐인데, 순서가 흔들리면 전 파일이 diff 로 잡힌다.
    out.sort(key=lambda d: d["document_id"])
    if firm_records is not None:
        light = split_firm_records(records, out)
        reported = (first.get("totals") or {}).get("documents")
        check_firm_record_parity(int(reported) if reported is not None else None,
                                 seen, records, out, light)
        firm_records["rows"] = light
    if other_findings is not None:
        paged = {d["document_id"] for d in out}
        other_findings.extend(other_finding_rows(
            [doc for did, doc in snap["raw"].items() if did not in paged]))
    return out, reject


ATTENDEE_RPC_ATTEMPTS = 4
ATTENDEE_RPC_BACKOFF_SEC = (5.0, 20.0, 45.0)


def _post_attendees_with_retry(base_url: str, anon_key: str, batch: list[str], *,
                               sleep=time.sleep, post=requests.post) -> Any:
    """MFDS 참석자 RPC 한 묶음. 5xx·시간초과·연결오류는 식혀 가며 재시도한다.

    [2026-12-03 #2064] 11-28 주간 갱신이 이 RPC 의 일시 500 한 번에 통째로 실패했다 — 페이지 조회에는
    재시도가 있는데 이 보강 호출만 없었다. 4xx 는 요청 오류라 재시도하지 않는다."""
    last: Exception | None = None
    for attempt in range(ATTENDEE_RPC_ATTEMPTS):
        try:
            response = post(
                f"{base_url}/rest/v1/rpc/mfds_inspection_document_attendees",
                headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}", "Content-Type": "application/json"},
                json={"p_document_ids": batch}, timeout=60,
            )
            if response.status_code >= 500:
                last = requests.exceptions.HTTPError(f"{response.status_code} Server Error", response=response)
            else:
                response.raise_for_status()
                return response.json()
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            last = exc
        if attempt < ATTENDEE_RPC_ATTEMPTS - 1:
            sleep(ATTENDEE_RPC_BACKOFF_SEC[min(attempt, len(ATTENDEE_RPC_BACKOFF_SEC) - 1)])
    assert last is not None
    raise last


def enrich_mfds_attendees(base_url: str, anon_key: str, docs: list[dict[str, Any]], *, post=None) -> int:
    """공개 문서 사실만 보강한다. 코호트 여부·프로파일 링크는 정적 정본에 저장하지 않는다."""
    targets = {d["document_id"]: d for d in docs if d.get("agency") == "MFDS"}
    ids = sorted(targets)
    enriched = 0
    for start in range(0, len(ids), 200):
        batch = ids[start:start + 200]
        if post is None:
            rows = _post_attendees_with_retry(base_url, anon_key, batch)
        else:
            rows = post(batch)
        if not isinstance(rows, list):
            raise RuntimeError("invalid MFDS document attendee response")
        seen = set()
        for row in rows:
            doc_id = row.get("document_id")
            attendees = row.get("attendees")
            if doc_id not in batch or doc_id in seen or not isinstance(attendees, list) or not attendees:
                raise RuntimeError("invalid MFDS document attendee row")
            seen.add(doc_id)
            for attendee in attendees:
                if not isinstance(attendee, dict) or not re.fullmatch(r"[가-힣]{2,5}", str(attendee.get("name", ""))) or type(attendee.get("is_observer")) is not bool:
                    raise RuntimeError("invalid MFDS attendee fact")
            targets[doc_id]["mfds_attendees"] = attendees
            enriched += 1
        if start + 200 < len(ids):
            time.sleep(1)
    return enriched


# ── [SEO 2단계 2026-11-09] 다른 업체의 비슷한 지적 — 문서 페이지에 붙는 GRM 고유 맥락 ──
# 원천은 지식그래프 엣지 `finding_similar`(114·116·117, 점수 0.40 이상·같은 문서 유형 안에서만)다.
# 표 자체는 anon 에 닫혀 있어, **양 끝이 모두 공개 행**인 엣지만 돌려주는 RPC
# `findings_similar_edges`(137)로 읽는다. 문서 페이지는 원문을 옮긴 것이라 그대로는 "공개 문서의
# 사본"이지만, 다른 업체의 같은 종류 지적으로 잇는 것은 원문 어디에도 없는 우리 쪽 정보다.
# 별도 파일(findings_similar.json)로 쓴다 — RPC 가 아직 없거나 실패하면 **파일을 건드리지 않고**
# 지난 값을 둔다. 렌더러는 현재 문서 집합에 없는 대상을 버리므로 낡은 값이 깨진 링크가 되지 않는다.
SIMILAR_SCHEMA_VERSION = "grm-findings-similar/v1"
SIMILAR_RPC_NAME = "findings_similar_edges"
DEFAULT_SIMILAR_OUT = DEFAULT_OUT.parent / "findings_similar.json"
SIMILAR_PER_DOC = 5          # 문서당 대상 문서 수(업체당 1건)
SIMILAR_MIN_SCORE = 0.40     # 114 의 저장 하한과 같은 값(수동 대조 적합 약 98%)
SIMILAR_BATCH = 150          # RPC 한 번에 넘기는 지적 id 수 — 11-10 실측 300개 콜드 1.6~2.6s(anon 3초에 근접) → 절반


def fetch_similar_edges(base_url: str, anon_key: str, finding_ids: list[str], *,
                        post=None, batch: int = SIMILAR_BATCH,
                        pacing: float = PAGE_PACING_SEC) -> list[tuple[str, str, float]]:
    """주어진 지적 id 들에 닿는 공개 엣지(양방향)를 모은다. 실패는 예외로 올린다."""
    ids = sorted(set(finding_ids))
    out: set[tuple[str, str, float]] = set()
    for start in range(0, len(ids), batch):
        chunk = ids[start:start + batch]
        if post is None:
            response = requests.post(
                f"{base_url}/rest/v1/rpc/{SIMILAR_RPC_NAME}",
                headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}",
                         "Content-Type": "application/json"},
                json={"p_finding_ids": chunk}, timeout=60,
            )
            response.raise_for_status()
            rows = response.json()
        else:
            rows = post(chunk)
        if not isinstance(rows, list):
            raise RuntimeError("invalid findings_similar_edges response")
        for row in rows:
            a, b, s = row.get("finding_id"), row.get("similar_id"), row.get("score")
            if not isinstance(a, str) or not isinstance(b, str) or not a or not b or a == b:
                raise RuntimeError("invalid findings_similar_edges row")
            out.add((a, b, round(float(s), 4)))
        if pacing and start + batch < len(ids):
            time.sleep(pacing)
    return sorted(out)


def select_similar_by_document(docs: list[dict[str, Any]],
                               edges: "list[tuple[str, str, float]]", *,
                               per_doc: int = SIMILAR_PER_DOC,
                               min_score: float = SIMILAR_MIN_SCORE) -> dict[str, list[list[Any]]]:
    """문서마다 **다른 업체**의 비슷한 지적을 업체당 1건, 점수순 최대 `per_doc` 건 고른다.

    엣지는 방향이 있으므로(새 지적 → 옛 지적) 양쪽으로 읽는다. 양 끝이 모두 이 문서 집합에
    있는 것만 쓴다(문서 페이지가 없는 대상으로는 잇지 않는다). 같은 문서·같은 업체는 뺀다.
    결과: {document_id: [[이 문서의 finding_id, 대상 document_id, 대상 finding_id, score], ...]}.
    정렬은 점수 내림차순 → 대상 문서 id → 지적 id 로 결정론이다."""
    where: dict[str, dict[str, Any]] = {}
    for d in docs:
        for f in d.get("findings") or []:
            fid = f.get("finding_id")
            if fid:
                where[fid] = d
    best: dict[tuple[str, str], tuple] = {}
    for a, b, score in edges:
        if score < min_score:
            continue
        for x, y in ((a, b), (b, a)):
            dx, dy = where.get(x), where.get(y)
            if dx is None or dy is None or dx is dy:
                continue
            fx, fy = (dx.get("firm_key") or ""), (dy.get("firm_key") or "")
            if fx and fx == fy:
                continue
            group = fy or dy["document_id"]
            key = (dx["document_id"], group)
            cand = (-score, dy["document_id"], y, x)
            if key not in best or cand < best[key]:
                best[key] = cand
    by_doc: dict[str, list[tuple]] = {}
    for (src, _g), cand in best.items():
        by_doc.setdefault(src, []).append(cand)
    out: dict[str, list[list[Any]]] = {}
    for src in sorted(by_doc):
        rows = sorted(by_doc[src])[:per_doc]
        out[src] = [[x, tdoc, y, -neg] for neg, tdoc, y, x in rows]
    return out


def write_similar(path: Path, docs: list[dict[str, Any]],
                  edges: "list[tuple[str, str, float]]", measured_on: str) -> int:
    by_doc = select_similar_by_document(docs, edges)
    head = {
        "schema_version": SIMILAR_SCHEMA_VERSION,
        "measured_on": measured_on,
        "min_score": SIMILAR_MIN_SCORE,
        "per_doc": SIMILAR_PER_DOC,
    }
    # 문서 한 줄 = diff 한 줄(주간 재생성의 실제 변경분만 보이게).
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + ', "by_document": {']
    items = list(by_doc.items())
    for i, (k, v) in enumerate(items):
        lines.append(json.dumps(k) + ": " + json.dumps(v, separators=(",", ":"))
                     + ("," if i < len(items) - 1 else ""))
    lines.append("}}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(by_doc)


# ── [지식그래프 빈틈 12-15] 문서 페이지 "이 문서가 인용한 조항" 의 정본 ─────────────────────────
# 지금까지 문서 페이지는 본문 정규식 `cfr_refs` 만 보았다. 그래서 DB 의 finding_clause 엣지 —
# 483 표준 관찰문 조항(177, fda_std_citation)·캐나다 원문 regulation 필드(hc_regulation_raw) — 가 화면에
# 나오지 않았다(경고서한은 본문에 21 CFR 이 적혀 있어 나왔다). 표는 anon 에 닫혀 있어 **공개 지적의
# 확실도 0.90 이상 엣지만** 돌려주는 RPC `findings_clause_edges`(189)로 읽는다.
# 화면이 쓰는 키만 싣는다 — 조항 페이지가 있는 21 CFR 섹션, 캐나다 C.02.xxx, 식약처 GMP(「의약품 등의 안전에
# 관한 규칙」 별표 1·1의2 의 호 — 2026-12-16 식약처 조항 페이지). 규칙명이 확인되지 않은 '[규칙 미상]' 키는 RPC 의
# 확실도 0.90 문턱에서 이미 빠지고, 이 정규식도 받지 않는다(별표 번호만으로 어느 규칙인지 단정하지 않는다).
# 실패하면 지난 파일을 둔다.
CLAUSES_SCHEMA_VERSION = "grm-findings-clauses/v1"
CLAUSES_RPC_NAME = "findings_clause_edges"
DEFAULT_CLAUSES_OUT = DEFAULT_OUT.parent / "findings_clauses.json"
CLAUSES_BATCH = 300
_CLAUSE_KEY_OK = re.compile(
    r"^(?:21 CFR \d{1,4}\.\d+|Canada C\.\d{2}[A-Z]?\.\d{3}"
    r"|의약품 등의 안전에 관한 규칙 별표1(?:의2)? 제\d+(?:의\d+|\.\d+)?호)$")


def fetch_clause_edges(base_url: str, anon_key: str, finding_ids: list[str], *,
                       post=None, batch: int = CLAUSES_BATCH,
                       pacing: float = PAGE_PACING_SEC) -> list[tuple[str, str, str]]:
    """[(finding_id, citation_key, raw_ref)] — 화면이 쓰는 키만. 실패는 예외로 올린다."""
    ids = sorted(set(finding_ids))
    out: set[tuple[str, str, str]] = set()
    for start in range(0, len(ids), batch):
        chunk = ids[start:start + batch]
        if post is None:
            response = requests.post(
                f"{base_url}/rest/v1/rpc/{CLAUSES_RPC_NAME}",
                headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}",
                         "Content-Type": "application/json"},
                json={"p_finding_ids": chunk}, timeout=60,
            )
            response.raise_for_status()
            rows = response.json()
        else:
            rows = post(chunk)
        if not isinstance(rows, list):
            raise RuntimeError("invalid findings_clause_edges response")
        for row in rows:
            fid, key = row.get("finding_id"), row.get("citation_key")
            if not isinstance(fid, str) or not isinstance(key, str) or not fid:
                raise RuntimeError("invalid findings_clause_edges row")
            if _CLAUSE_KEY_OK.match(key.strip()):
                out.add((fid, key.strip(), str(row.get("raw_ref") or "").strip()))
        if pacing and start + batch < len(ids):
            time.sleep(pacing)
    return sorted(out)


def other_finding_rows(raw_docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[조항 건수 2026-12-30] 자기 페이지가 없는 공개 문서의 지적 — 조항 건수를 세는 데 쓰는 칸만.

    두께 게이트(3건 미만)에 걸린 문서의 지적도 검색 목록에는 나온다. 조항 카드·조항 페이지가 같은 수를
    말하도록 함께 센다. 국문 본문이 없는 지적은 화면 어디에도 없으므로 세지 않는다(document_view 와 같은 기준).
    원문은 국문과 다를 때만 싣는다 — 정해진 문단 판정·영문 판정·표현 묶음에 쓴다(자르지 않는다)."""
    rows: list[dict[str, Any]] = []
    for doc in raw_docs:
        for f in doc.get("findings") or []:
            text = public_ko_text(f).strip()
            if not text or not f.get("finding_id"):
                continue
            orig = (f.get("finding_text") or "").strip()
            row = {"finding_id": f["finding_id"], "document_id": (doc.get("document_id") or "").strip(),
                   "source": doc.get("source") or "", "published_date": (doc.get("published_date") or "").strip()}
            if orig and orig != text:
                row["text_orig"] = orig
            refs = [str(r).strip() for r in (f.get("cfr_refs") or []) if str(r).strip()]
            if refs:
                row["cfr_refs"] = refs
            rows.append(row)
    return rows


def write_clauses(path: Path, docs: list[dict[str, Any]],
                  edges: "list[tuple[str, str, str]]", measured_on: str,
                  others: "list[dict[str, Any]] | None" = None) -> int:
    """{document_id: [[finding_id, citation_key, raw_ref], ...]} — 문서 집합 안의 지적만, 결정론 정렬.
    others(other_finding_rows)는 조항이 하나라도 있는 지적만 `other_findings` 에 한 줄씩 싣는다."""
    where = {f["finding_id"]: d["document_id"] for d in docs for f in d["findings"] if f.get("finding_id")}
    by_doc: dict[str, list[list[str]]] = {}
    for fid, key, raw in edges:
        doc_id = where.get(fid)
        if doc_id is not None:
            by_doc.setdefault(doc_id, []).append([fid, key, raw])
    head = {"schema_version": CLAUSES_SCHEMA_VERSION, "measured_on": measured_on}
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + ', "by_document": {']
    items = sorted(by_doc.items())
    for i, (k, v) in enumerate(items):
        lines.append(json.dumps(k) + ": " + json.dumps(sorted(v), ensure_ascii=False, separators=(",", ":"))
                     + ("," if i < len(items) - 1 else ""))
    lines.append('}, "other_findings": [')
    of: dict[str, list[list[str]]] = {}
    for fid, key, raw in edges:
        of.setdefault(fid, []).append([key, raw])
    kept = [{**{k: v for k, v in r.items() if k != "cfr_refs"},
             "clauses": sorted(of.get(r["finding_id"], []) + [[c, c] for c in r.get("cfr_refs") or []])}
            for r in sorted(others or [], key=lambda r: (r["document_id"], r["finding_id"]))
            if r["finding_id"] not in where and (of.get(r["finding_id"]) or r.get("cfr_refs"))]
    for i, r in enumerate(kept):
        lines.append(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + ("," if i < len(kept) - 1 else ""))
    lines.append("]}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(by_doc)


# ── [영문 483 정적 상세 2026-12-14 · 대표 결정] 영문 문서 페이지의 '구체 내용' 원문 ──
# 지금은 브라우저(doc-detail.js)가 findings.detail_text 를 읽어 붙여, 정적 HTML 에 없다(검색엔진이
# 못 본다). 영문 페이지에 서버 렌더로 싣기 위해 FDA 483 문서 지적의 원문 상세를 별도 파일로 쓴다.
# · anon 키, 지적 id(기본키)로 묻는다 — 화면 JS 와 같은 표·같은 RLS(document_id 색인이 없다).
# · 국문 상세(detail_text_ko)는 싣지 않는다 — 국문 페이지는 종전대로 런타임이 붙인다.
# · 값 무변형 — 자르지 않는다. 줄이는 것(양식 바닥글 걷기)은 화면 렌더에서만 한다.
# · 부가 정보라 실패하면 파일을 건드리지 않고 지난 값을 둔다(비슷한 지적과 같은 규율).
DETAIL_EN_SCHEMA_VERSION = "grm-finding-detail-en/v1"
DEFAULT_DETAIL_EN_OUT = DEFAULT_OUT.parent / "findings_detail_en.json"
DETAIL_EN_SOURCES = frozenset({"FDA 483"})
DETAIL_EN_BATCH = 200


def detail_en_finding_ids(docs: list[dict[str, Any]]) -> list[str]:
    return sorted({f["finding_id"] for d in docs if d.get("source") in DETAIL_EN_SOURCES
                   for f in (d.get("findings") or []) if f.get("finding_id")})


def fetch_details_en(base_url: str, anon_key: str, finding_ids: list[str], *,
                     get=None, batch: int = DETAIL_EN_BATCH,
                     pacing: float = PAGE_PACING_SEC) -> dict[str, str]:
    """지적 id → 원문 상세(detail_text). 비었거나 없는 행은 뺀다. 실패는 예외로 올린다."""
    ids = sorted(set(finding_ids))
    out: dict[str, str] = {}
    for start in range(0, len(ids), batch):
        chunk = ids[start:start + batch]
        if get is None:
            response = requests.get(
                f"{base_url}/rest/v1/findings",
                headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}"},
                params={"select": "finding_id,detail_text",
                        "finding_id": "in.(" + ",".join(chunk) + ")",
                        "detail_text": "not.is.null"},
                timeout=60,
            )
            response.raise_for_status()
            rows = response.json()
        else:
            rows = get(chunk)
        if not isinstance(rows, list):
            raise RuntimeError("invalid findings detail response")
        for row in rows:
            fid = row.get("finding_id") if isinstance(row, dict) else None
            text = row.get("detail_text") if isinstance(row, dict) else None
            if not isinstance(fid, str) or fid not in chunk:
                raise RuntimeError("invalid findings detail row")
            if isinstance(text, str) and text.strip():
                out[fid] = text.strip()
        if pacing and start + batch < len(ids):
            time.sleep(pacing)
    return out


# ── [원문 번호 2026-12-29] 지적의 원문 차례·번호(web/finding_order.py 머리 주석) ──
DEFAULT_ORDER_OUT = finding_order.ORDER_FILE
RAW_ID_PAGE = 1000


def fetch_raw_ids(base_url: str, anon_key: str, *, get=None, pacing: float = PAGE_PACING_SEC) -> dict[str, str]:
    """공개 지적 id → raw_signal_id. id 순서로 이어 읽는다(기본 키만 탄다). 실패는 예외로 올린다."""
    out: dict[str, str] = {}
    last = ""
    while True:
        if get is None:
            params = {"select": "finding_id,raw_signal_id", "order": "finding_id.asc", "limit": str(RAW_ID_PAGE)}
            if last:
                params["finding_id"] = "gt." + last
            response = requests.get(f"{base_url}/rest/v1/findings", params=params, timeout=60,
                                    headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}"})
            response.raise_for_status()
            rows = response.json()
        else:
            rows = get(last)
        if not isinstance(rows, list):
            raise RuntimeError("invalid findings raw id response")
        if not rows:
            return out
        for row in rows:
            out[row["finding_id"]] = row["raw_signal_id"]
        if rows[-1]["finding_id"] <= last:
            raise RuntimeError("findings raw id paging did not advance")
        last = rows[-1]["finding_id"]
        if pacing:
            time.sleep(pacing)


def write_details_en(path: Path, details: dict[str, str], measured_on: str) -> int:
    head = {"schema_version": DETAIL_EN_SCHEMA_VERSION, "measured_on": measured_on}
    # 지적 한 줄 = diff 한 줄(주간 재생성의 실제 변경분만 보이게).
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + ', "details": {']
    items = sorted(details.items())
    for i, (k, v) in enumerate(items):
        lines.append(json.dumps(k) + ": " + json.dumps(v, ensure_ascii=False)
                     + ("," if i < len(items) - 1 else ""))
    lines.append("}}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(items)


# ── [식약처 GMP 적합판정 2026-11-11] 업체 페이지 "식약처 GMP 적합판정 이력" 한 줄의 정본 ──
# 원장은 `mfds_gmp_cert`(142, 월 1회 전체 목록 — mfds_gmp_cert_snapshot.py)이고 anon 에 닫혀 있다.
# 업체와 **연결된 행만**, 사업자번호를 뺀 칸으로 돌려주는 RPC `mfds_gmp_cert_public` 으로 읽는다.
# 부가 정보라 실패하면 파일을 건드리지 않고 지난 값을 둔다(비슷한 지적과 같은 규율).
GMP_CERT_SCHEMA_VERSION = "grm-mfds-gmp-cert-public/v1"
GMP_CERT_RPC_NAME = "mfds_gmp_cert_public"
DEFAULT_GMP_CERT_OUT = DEFAULT_OUT.parent / "mfds_gmp_cert.json"
_GMP_CERT_FIELDS = ("firm_key", "firm_name", "factory_addr", "product_kind", "dosage_group",
                    "valid_until", "listed_now")


def fetch_gmp_certs(base_url: str, anon_key: str, *, post=None) -> list[dict[str, Any]]:
    if post is None:
        response = requests.post(
            f"{base_url}/rest/v1/rpc/{GMP_CERT_RPC_NAME}",
            headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}",
                     "Content-Type": "application/json"},
            json={}, timeout=60)
        response.raise_for_status()
        rows = response.json()
    else:
        rows = post()
    if not isinstance(rows, list):
        raise RuntimeError("invalid mfds_gmp_cert_public response")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("firm_key"), str) or not row["firm_key"]:
            raise RuntimeError("invalid mfds_gmp_cert_public row")
    return rows


GMP_NEW_FIRMS_RPC_NAME = "mfds_gmp_cert_new_firms_public"
_GMP_NEW_FIRM_FIELDS = ("node_key", "firm_name", "cert_count", "product_kinds", "listed_now")


def fetch_gmp_new_firms(base_url: str, anon_key: str, *, post=None) -> list[dict[str, Any]]:
    """우리 업체 목록에 없는 판정서 업체(144) — 지식 그래프 업체 노드로만 쓴다(페이지 없음)."""
    if post is None:
        response = requests.post(
            f"{base_url}/rest/v1/rpc/{GMP_NEW_FIRMS_RPC_NAME}",
            headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}",
                     "Content-Type": "application/json"},
            json={}, timeout=60)
        response.raise_for_status()
        rows = response.json()
    else:
        rows = post()
    if not isinstance(rows, list):
        raise RuntimeError("invalid mfds_gmp_cert_new_firms_public response")
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("node_key"), str)
                or not row["node_key"].startswith("mfds-gmp-") or not row.get("firm_name")):
            raise RuntimeError("invalid mfds_gmp_cert_new_firms_public row")
    return rows


def write_gmp_certs(path: Path, rows: list[dict[str, Any]],
                    new_firms: "list[dict[str, Any]] | None" = None) -> int:
    """업체 키 한 줄 = diff 한 줄. 0행이면 쓰지 않는다(원장이 비었으면 지난 파일 유지).

    `new_firms`(144)는 `new_firms` 배열로 덧붙인다 — 노드 하나 = 한 줄.
    """
    if not rows:
        raise RuntimeError("mfds_gmp_cert_public 0행")
    by_firm: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_firm.setdefault(r["firm_key"], []).append(
            {k: r.get(k) for k in _GMP_CERT_FIELDS if k != "firm_key"})
    measured = max(str(r.get("measured_on") or "") for r in rows)
    head = {"schema_version": GMP_CERT_SCHEMA_VERSION, "measured_on": measured,
            "source": "data.go.kr 15097207 (식약처 의약품 GMP 적합판정서 발급 현황)"}
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + ', "by_firm": {']
    keys = sorted(by_firm)
    for i, k in enumerate(keys):
        lines.append(json.dumps(k, ensure_ascii=False) + ": "
                     + json.dumps(by_firm[k], ensure_ascii=False, separators=(",", ":"))
                     + ("," if i < len(keys) - 1 else ""))
    if new_firms:
        lines.append("}, \"new_firms\": [")
        nf = sorted(new_firms, key=lambda r: r["node_key"])
        for i, r in enumerate(nf):
            lines.append(json.dumps({k: r.get(k) for k in _GMP_NEW_FIRM_FIELDS},
                                    ensure_ascii=False, separators=(",", ":"))
                         + ("," if i < len(nf) - 1 else ""))
        lines.append("]}")
    else:
        lines.append("}}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(by_firm)


# ── [부적합 문서 개수 2026-12-25] EU·MHRA 문서 화면의 "중대 2 · 주요 3" 과 나눈 문서의 나머지 글 ──
# 원문 칸(raw_signals)은 anon 에 닫혀 있어 **공개 지적이 있는 두 소스 문서만** 돌려주는 RPC(213)로 읽는다.
# 213 적용 전(404)에는 파일을 건드리지 않는다 — 커밋된 빈 파일이면 화면은 종전 그대로다.
NCR_RPC_NAME = "findings_ncr_documents"
DEFAULT_NCR_OUT = DEFAULT_OUT.parent / "ncr_doc_notes.json"


def fetch_ncr_documents(base_url: str, anon_key: str, *, post=None) -> list[dict[str, Any]]:
    if post is None:
        response = requests.post(
            f"{base_url}/rest/v1/rpc/{NCR_RPC_NAME}",
            headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}",
                     "Content-Type": "application/json"},
            json={}, timeout=60)
        response.raise_for_status()
        rows = response.json()
    else:
        rows = post()
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("invalid findings_ncr_documents response")
    for row in rows:
        if not isinstance(row, dict) or not row.get("document_id") or not row.get("raw_signal_id"):
            raise RuntimeError("invalid findings_ncr_documents row")
    return rows


def write_ncr_notes(path: Path, rows: list[dict[str, Any]], measured_on: str) -> int:
    notes = ncr_deficiencies.document_notes(rows, ncr_deficiencies.load_spec())
    head = {"schema_version": ncr_deficiencies.NOTES_SCHEMA_VERSION, "measured_on": measured_on}
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + ', "documents": {']
    items = sorted(notes.items())
    for i, (k, v) in enumerate(items):
        lines.append(json.dumps(k, ensure_ascii=False) + ": " + json.dumps(v, ensure_ascii=False)
                     + ("," if i < len(items) - 1 else ""))
    lines.append("}}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(items)


def main(argv: "list[str] | None" = None) -> int:
    # 좁은 콘솔 인코딩(Windows cp949 등)에서 출력이 죽지 않게 한다 — 아래 요약의 em-dash
    # 한 글자가 cp949 에서 UnicodeEncodeError 를 낸다. findings_facets_refresh.py 와 동형.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(description="문서 단위 페이지 정본 재측정")
    ap.add_argument("--supabase-url", default=os.environ.get("SUPABASE_URL", ""))
    ap.add_argument("--supabase-anon-key", default=os.environ.get("SUPABASE_ANON_KEY", ""))
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--min-findings", type=int, default=DEFAULT_MIN_FINDINGS)
    ap.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
    ap.add_argument("--measured-on", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--similar-out", type=Path, default=DEFAULT_SIMILAR_OUT)
    ap.add_argument("--skip-similar", action="store_true")
    ap.add_argument("--clauses-out", type=Path, default=DEFAULT_CLAUSES_OUT)
    ap.add_argument("--skip-clauses", action="store_true")
    ap.add_argument("--gmp-cert-out", type=Path, default=DEFAULT_GMP_CERT_OUT)
    ap.add_argument("--skip-gmp-cert", action="store_true")
    ap.add_argument("--detail-en-out", type=Path, default=DEFAULT_DETAIL_EN_OUT)
    ap.add_argument("--skip-detail-en", action="store_true")
    ap.add_argument("--order-out", type=Path, default=DEFAULT_ORDER_OUT)
    ap.add_argument("--skip-order", action="store_true")
    ap.add_argument("--ncr-out", type=Path, default=DEFAULT_NCR_OUT)
    ap.add_argument("--skip-ncr", action="store_true")
    args = ap.parse_args(argv)

    if not args.supabase_url or not args.supabase_anon_key:
        raise SystemExit("SUPABASE_URL·SUPABASE_ANON_KEY 가 필요합니다(anon 키 — service-role 금지).")

    def log(msg: str) -> None:
        print(msg, flush=True)

    base_url = _normalize_supabase_url(args.supabase_url)
    firm_rec: dict[str, Any] = {}
    retained: list[str] = []
    others: list[dict[str, Any]] = []
    docs, reject = collect_documents(base_url, args.supabase_anon_key,
                                     min_findings=args.min_findings,
                                     page_size=args.page_size, log=log,
                                     firm_records=firm_rec,
                                     previously_paged=previously_paged_ids(args.out, log),
                                     retained=retained, other_findings=others)
    firm_records = firm_rec.get("rows") or []
    mfds_enriched = enrich_mfds_attendees(base_url, args.supabase_anon_key, docs)

    by_agency = Counter(d["agency"] for d in docs)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "measured_on": args.measured_on or date.today().isoformat(),
        "min_findings": args.min_findings,
        "totals": {
            "documents": len(docs),
            "findings": sum(len(d["findings"]) for d in docs),
            "firm_records": len(firm_records),
            "retained_below_floor": len(retained),
        },
        "by_agency": [{"v": a, "c": c} for a, c in sorted(by_agency.items())],
        # 뺀 것을 침묵시키지 않는다 — 화면(축 색인)도 이 숫자를 그대로 보여준다.
        "excluded": [{"reason": r, "documents": c} for r, c in sorted(reject.items())],
        # [12-23] 지적이 임계 아래로 줄었지만 이미 공개돼 있어 남긴 문서(apply_thickness_gate).
        "retained_below_floor": retained,
        "documents": docs,
        # [업체 축 2026-12-16] 개별 페이지가 없는 공개 문서(두께 게이트 미달 등) — 업체 페이지가
        # 그 업체의 공개 문서 전부를 싣도록 원문 링크 한 줄씩만 싣는다(firm_record_view).
        "firm_records": firm_records,
    }

    # 산출물을 요약 로그보다 **먼저** 쓴다(findings_facets_refresh.py 와 같은 이유).
    # 여기도 수천 건을 페이지네이션으로 긁은 뒤라, 출력 한 줄의 실패가 그 작업을 통째로
    # 버리게 두면 안 된다.
    wrote: "Path | None" = None
    if not args.dry_run:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                            encoding="utf-8")
        wrote = args.out

    # 비슷한 지적은 부가 정보다 — 실패해도 문서 정본은 이미 썼고, 지난 파일을 그대로 둔다.
    if not args.dry_run and not args.skip_similar:
        try:
            edges = fetch_similar_edges(
                base_url, args.supabase_anon_key,
                [f["finding_id"] for d in docs for f in d["findings"] if f.get("finding_id")])
            n_sim = write_similar(args.similar_out, docs, edges, payload["measured_on"])
            log(f"비슷한 지적: 엣지 {len(edges):,}개 → 문서 {n_sim:,}건에 연결 ({args.similar_out})")
        except Exception as exc:  # noqa: BLE001 — 부가 정보라 본 정본을 실패시키지 않는다
            log(f"비슷한 지적 갱신 건너뜀(지난 파일 유지): {type(exc).__name__}: {exc}")

    # 인용 조항도 부가 정보다 — 189 미적용(404)·실패면 지난 파일을 그대로 둔다.
    if not args.dry_run and not args.skip_clauses:
        try:
            cl_edges = fetch_clause_edges(
                base_url, args.supabase_anon_key,
                [f["finding_id"] for d in docs for f in d["findings"] if f.get("finding_id")]
                + [r["finding_id"] for r in others])
            n_cl = write_clauses(args.clauses_out, docs, cl_edges, payload["measured_on"], others)
            log(f"인용 조항: 엣지 {len(cl_edges):,}개 → 문서 {n_cl:,}건 ({args.clauses_out})")
        except Exception as exc:  # noqa: BLE001 — 부가 정보라 본 정본을 실패시키지 않는다
            log(f"인용 조항 갱신 건너뜀(지난 파일 유지): {type(exc).__name__}: {exc}")

    if not args.dry_run and not args.skip_gmp_cert:
        try:
            gmp_rows = fetch_gmp_certs(base_url, args.supabase_anon_key)
            try:
                gmp_new = fetch_gmp_new_firms(base_url, args.supabase_anon_key)
            except Exception as exc:  # noqa: BLE001 — 노드 목록만 빠지고 업체 페이지 줄은 갱신
                log(f"식약처 GMP 새 업체 노드 건너뜀: {type(exc).__name__}: {exc}")
                gmp_new = None
            n_gmp = write_gmp_certs(args.gmp_cert_out, gmp_rows, gmp_new)
            log(f"식약처 GMP 적합판정: 업체 {n_gmp:,}곳 · 새 업체 노드 {len(gmp_new or []):,}곳 "
                f"({args.gmp_cert_out})")
        except Exception as exc:  # noqa: BLE001 — 부가 정보라 본 정본을 실패시키지 않는다
            log(f"식약처 GMP 적합판정 갱신 건너뜀(지난 파일 유지): {type(exc).__name__}: {exc}")

    if not args.dry_run and not args.skip_detail_en:
        try:
            details = fetch_details_en(base_url, args.supabase_anon_key, detail_en_finding_ids(docs))
            if not details:
                raise RuntimeError("상세 0건")
            n_det = write_details_en(args.detail_en_out, details, payload["measured_on"])
            log(f"영문 483 상세: 지적 {n_det:,}건 ({args.detail_en_out})")
        except Exception as exc:  # noqa: BLE001 — 부가 정보라 본 정본을 실패시키지 않는다
            log(f"영문 483 상세 갱신 건너뜀(지난 파일 유지): {type(exc).__name__}: {exc}")

    if not args.dry_run and not args.skip_order:
        try:
            known = finding_order.load(args.order_out)
            todo = any(finding_order.missing(d, known) for d in docs)      # 새 지적이 없으면 읽지 않는다
            raw_ids = fetch_raw_ids(base_url, args.supabase_anon_key) if todo else {}
            if todo and not raw_ids:
                raise RuntimeError("지적 0건")
            orders = finding_order.build(docs, raw_ids, known)
            n_ord = finding_order.write(args.order_out, orders, payload["measured_on"])
            log(f"원문 차례: 지적 {n_ord:,}건 · 문서 {len(orders):,}건 ({args.order_out})")
        except Exception as exc:  # noqa: BLE001 — 부가 정보라 본 정본을 실패시키지 않는다
            log(f"원문 차례 갱신 건너뜀(지난 파일 유지): {type(exc).__name__}: {exc}")

    if not args.dry_run and not args.skip_ncr:
        try:
            n_ncr = write_ncr_notes(args.ncr_out, fetch_ncr_documents(base_url, args.supabase_anon_key),
                                    payload["measured_on"])
            log(f"부적합 문서 개수: 문서 {n_ncr:,}건 ({args.ncr_out})")
        except Exception as exc:  # noqa: BLE001 — 부가 정보라 본 정본을 실패시키지 않는다
            log(f"부적합 문서 개수 갱신 건너뜀(지난 파일 유지): {type(exc).__name__}: {exc}")

    log(f"문서 {len(docs):,}건 · 지적 {payload['totals']['findings']:,}건")
    log(f"MFDS 실사자 표 보강 문서 {mfds_enriched:,}건")
    log(f"업체 기록(개별 페이지 없는 공개 문서) {len(firm_records):,}건")
    log(f"이미 실린 문서 유지(지적 {args.min_findings}건 미만) {len(retained):,}건")
    for a, c in sorted(by_agency.items()):
        log(f"  {a}: {c:,}건")
    for r, c in sorted(reject.items()):
        log(f"  제외 — {r}: {c:,}건")

    if wrote is None:
        log("dry-run — 파일을 쓰지 않았습니다.")
        return 0
    log(f"기록: {wrote}")
    return 0


if __name__ == "__main__":                                       # pragma: no cover
    sys.exit(main())
