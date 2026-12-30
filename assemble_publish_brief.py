"""라우틴 델타 + 빈슬롯 스캐폴드 → 발행본(채택분) 조립. 순수·결정론.

한 주치 웹 발행 파이프의 **코드 계약**(2026-07-06 수동 조립 사고의 코드화):

    scaffold(grm-web-card/v1, §1-B 이미터가 낸 전 intake 카드·빈 슬롯)
      + delta({"cards": {card.id: {슬롯}}, "tldr": [...]})
        1) inject_slots.inject_llm_slots  — LLM 슬롯 주입 + 코드 가드(마크업·길이·정합)
        2) 채택 필터              — 델타에 없는 카드(=Routine 이 Tier1/Skipped 처리) 제거
        3) render_order 재배열     — 채택분을 0..N-1 로 연속 재부여(라이브 06-26 규약)
        4) 브리프 메타 재계산       — agencies·categories·coverage.evidence 를 채택분으로
                                    재집계(assemble_web_brief 규약 미러). coverage.intake_total
                                    (실수집 총건)은 진실값으로 **보존**, rendered=채택 수.
        → 발행본 brief_web_{publish_date}.json

**왜 필요한가**: §1-B 컬렉터는 tier 를 모르므로 스캐폴드에 전 intake 카드(예: 89)를 방출한다.
Routine 이 그중 일부(예: 61)만 채택하고 나머지(Tier1)를 Skipped 한다. 따라서 발행 직전
"채택분만 남기고 메타를 재계산"하는 결정론 단계가 반드시 필요하다 — 이 단계가 지금까지
어떤 코드에도 없어 매주 수작업이었다(그리고 2026-07-06 에 89 vs 61 로 표면화됐다).

**불변식**:
- 코드 verbatim 필드(facts·quotes[].original·sources·headline_target·배지·id·group 등)는 절대
  변경하지 않는다(inject_slots 계승 — 이 모듈은 슬롯 주입을 inject_slots 에 위임하고, 그 외에는
  카드 부분집합 선택 + render_order 재부여 + 브리프 메타 재계산만 한다).
- 순수·결정론: 같은 (scaffold, delta) → 바이트 동일 출력(네트워크·현재시각·난수 0).
- data 관례(indent=1·ensure_ascii=False·LF·후행개행) = web/render._write_json / emit_web_brief_file 동형.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any

import inject_slots
import card_weight
import firm_groups
import inspection_card
import source_text_policy
from grm_taxonomy import is_out_of_scope_483

# [2026-12-22] 카드 틀 점검기는 **경고만** — 불러오기에 실패해도 조립은 계속하고 경고 한 줄을 남긴다.
try:
    import brief_card_lint
    _CARD_LINT_IMPORT_ERROR = ""
except Exception as _e:  # noqa: BLE001 — 경고만인 점검이 발행 조립을 멈추면 안 된다
    brief_card_lint = None  # type: ignore[assignment]
    _CARD_LINT_IMPORT_ERROR = type(_e).__name__

# [2026-12-28] 카드 문장 ↔ 실린 원문 대조 — 역시 **경고만**.
try:
    import source_claim_lint
except Exception:  # noqa: BLE001
    source_claim_lint = None  # type: ignore[assignment]

# 발행 카드가 반드시 채워야 하는 LLM 슬롯(빈값이면 발행 불가).
# [2026-11-10 브리프 재정비 — 결정 2·9] `implication`·`checks` 는 빠졌다: 쓸 원문 정보가 없는
# 카드(사유 한 단어 회수·지적 없는 실사·본문 미확보 고시)는 Routine 이 일부러 비운다. Routine 이
# 카드를 통째로 빠뜨린 경우는 제목·요약이 비어 여전히 여기서 걸린다. 빈 칸 수는 경고로 센다.
_REQUIRED_STR_SLOTS = ("title_issue", "summary")
_REQUIRED_LIST_SLOTS = ("key_facts",)
# [2026-11-16 브리프 품질 ③] 소식·지침·고시 카드는 원문에 머리말 사실이 없으면 `key_facts` 를 비운다(v16).
# 이 유형에서만 빈 `key_facts` 를 막지 않고 경고로 센다(inject_slots.KEY_FACTS_OPTIONAL_CARD_TYPES).
_OPTIONAL_PROSE_SLOTS = ("implication", "checks")

# [업계 브리핑 노트 2026-07-13, v2 명칭개편 2026-07-13] 해설·교육성 2차 소스(전문 매체) —
# 이벤트 카드가 아닌 '전문지 브리핑'으로 렌더(구 '업계 브리핑 노트'). 향후 RAPS·European
# Pharmaceutical Review 등 수집 추가 시 여기에 기관명만 추가.
# [전문지 브리핑 소스확장 2026-07-13] ISPE iSpeak 추가 — card_scaffold._REGULATOR_LABEL 의
# agency="ISPE" 와 일치.
RESOURCE_AGENCIES = ("ECA", "ISPE")

# ── [거짓 부재 서술 차단 2026-07-20] ──────────────────────────────────────────
# 2026-07-20 발행분 사고: 수집기가 Warning Letter 원문 전문(21k자·조항별 위반 3~5건)을 정상
# 확보했는데도 카드가 "세부 위반내용은 원문에 명시되지 않았다"고 발행됐다. 원인은 LLM 이 아니라
# 그 LLM 에게 **도입구 118자만 전달된 입력**이었지만, 결과물은 독자에게 그냥 거짓말이다.
# 그래서 입력 결함을 고치는 것(리드인 건너뛰기·결정론 위반항목 슬롯)과 별개로, **원문을 손에
# 쥔 카드가 "원문에 없다"고 주장하면 발행을 막는다.** 정직성은 재발 방지 장치가 필요하다.
#
# 판정 = ① 이 카드에 원문 확보 증거가 있고(결정론 상세 블록 또는 심층분석) ② 산문 슬롯에
# "위반/관찰/지적/결함"의 부재 주장이 함께 있을 때만 FAIL. 원문이 실제로 없는 카드
# (스캔 483 등)의 정직한 "원문 미기재" 서술은 ①이 성립하지 않아 걸리지 않는다.
#
# [주어 확장 2026-07-20] 전수 점검에서 "근거: 21 U.S.C.(세부 **조항** 원문 미기재)" 가 처음
# 목록(위반/관찰/지적/결함)에 안 걸려 빠져나갔다 — Genzyme WL 은 21 U.S.C. § 331(a)·§ 351(a)
# 를 명시하고 있었다. 부재 주장의 주어는 "위반"만이 아니다.
#
# [우리 쪽 어휘 확장 2026-07-27] 종전 정규식은 **소스를 탓하는 표현**(원문에 없다·미기재)만
# 잡았다. 그런데 2026-07-20 어휘 교정으로 그 표현이 "우리가 확보하지 못했다"로 바뀌었고,
# 스캔 483 을 OCR 로 복구한 뒤 그 서술이 **거짓이 된 카드 25장이 게이트를 그대로 통과했다**
# — 관찰 상세가 바로 아래 붙어 있는데 "관찰사항 본문을 확보하지 못했다"고 적힌 채 발행됐다
# (2026-07-27 실측: 07-27 24건·07-20 1건, 전부 key_facts 한 줄).
# 어휘를 정직하게 고치는 것과 그 서술이 여전히 참인지는 **별개 문제**다. 원문을 손에 쥔
# 카드에서는 주어가 소스든 우리든 부재 주장 자체가 거짓이므로 둘 다 막는다.
_FALSE_ABSENCE_RE = re.compile(
    r"(?:위반|관찰|지적|결함|조항|근거|사유|처분|상세|내용|본문)[^.\n]{0,24}?"
    r"(?:"
    r"(?:원문|본문|공개)[^.\n]{0,16}?"          # ← 12→16(실측 13자에 1글자 차이로 빠져나갔다)
    r"(?:미기재|미공개|명시되(?:어\s*있)?지\s*않|기재되(?:어\s*있)?지\s*않|"
    r"공개되(?:어\s*있)?지\s*않|나와\s*있지\s*않|없)"
    r"|"                                        # ↓ 우리 쪽 결손 어휘
    # ★ `못해` 가 빠져 있었다 — 라이브 결함 문구가 "확보하지 **못해** 원문 확인이 필요하다"
    # 였고, 어미 하나 차이로 이 게이트를 통째로 빠져나갔다(발행 11장). 활용형은 추측이 아니라
    # 발행 코퍼스 474장 실측 분포로 넓혔다: 못했·못한·못해 가 실제로 쓰였다. `못하` 는 그
    # 어간이라 못하고/못하여/못하는 을 함께 덮는다(모두 부정형이라 오탐이 없다).
    r"(?:확보|확인|수집|추출)[^.\n]{0,6}?(?:못했|못한|못해|못하|않았|않은|불가|실패)"
    r"|미확보|미확인"
    r")")
# [리허설 1120c] 원문 문서를 주어로 한 부재 단정 — "처분문에 가중·감경 사유는 없다"·"처분문에 형사고발에 관한
# 서술은 없다". 위 꼴은 원문·본문·공개 뒤의 부재만 봐서 빠져나갔다(교열 2-1 반려 10장). 주어를 '원문 문서'로
# 좁힌다 — 483 관찰의 "SOP 에 규정이 없다"(실사관이 찾은 사실)는 원문 부재가 아니므로 걸리면 안 된다(실측 0).
_SOURCE_DOC_ABSENCE_RE = re.compile(
    r"(?:처분문|공고문|공고|서한|보고서|원문|본문)(?:에는|에도|에|상)\s?[^.\n]{0,40}?"
    r"(?:서술|언급|기재|내용|사유|규정|정보|설명)(?:은|는|이|가|도)?\s*(?:따로\s*)?"
    r"(?:없|나와 있지 않|적혀 있지 않)")


def false_absence_match(text: str) -> "re.Match[str] | None":
    """원문 부재 단정 판정의 단일 원천(순수) — 게이트 3(카드 슬롯)과 편집팀 심층 사전 점검이 같이 부른다."""
    if not isinstance(text, str):
        return None
    return _FALSE_ABSENCE_RE.search(text) or _SOURCE_DOC_ABSENCE_RE.search(text)


# 검사 대상 산문 슬롯(코드 verbatim 필드인 facts 는 제외 — 거기서의 "원문 미기재"는
# 그 칸의 값이 실제로 원문에 없다는 정직한 표기다).
_FALSE_ABSENCE_SLOTS = ("summary", "implication", "title_issue")

# ── [게이트 5 — facts 칸 근거 없는 원문 부재 단정 2026-07-20] ──────────────────
# 위 게이트 3(`lint_false_absence_claims`)은 산문 슬롯만 본다. facts 는 "코드 verbatim 필드라
# 그 칸의 '원문 미기재'는 그 값이 실제로 원문에 없다는 정직한 표기"라는 가정으로 일부러
# 검사에서 뺐었는데, 그 가정이 반증됐다 — Health Canada 회수 카드 6건이 `업체 | 원문 미기재`
# 로 발행됐지만 원문에는 업체명(Apotex Inc.·Servier Canada Inc.·Kao Canada Inc.·Becton
# Dickinson Canada Inc.·Jamp Pharma·BC Cancer)이 분명히 적혀 있었다. facts 값은 수집기가
# 원문 dict 에서 특정 키를 못 찾았을 때 채우는 자리표시자일 뿐 원문을 필드 단위로 대조한
# 결과가 아니므로, "이 칸이 비었으니 원문에도 없다"고 말할 자격이 코드에는 없다.
#
# 값 **전체**가 부재 단정 표기일 때만 잡는다(앵커 fullmatch) — 값 안에 섞여 등장하는 서술
# (예: "관찰 1: 부적격 사유 미기재")은 업체가 실제로 기재를 누락했다는 **사실**이라 대상이
# 아니다. 새로 확보를 못 한 값은 이 표기 대신 `card_scaffold.VALUE_UNKNOWN`("미확인" — 우리
# 상태만 말하는 표기)을 쓰라는 뜻이다.
_UNVERIFIED_ABSENCE_RE = re.compile(
    r"^\s*(?:원문|본문)\s*(?:에는?|은|이)?\s*(?:"
    r"미기재|미상|미표기|미공개|"
    r"명시되(?:어\s*있)?지\s*않(?:음|다)?|"
    r"기재되(?:어\s*있)?지\s*않(?:음|다)?|"
    r"공개되(?:어\s*있)?지\s*않(?:음|다)?|"
    r"나와\s*있지\s*않(?:음|다)?|"
    r"없(?:음|다)?"
    r")\s*$")


@dataclass
class AssembleReport:
    """조립 결과 보고. errors 가 비어야 발행 가능(strict)."""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    style: Any = None   # inject_slots.StyleReport — 표현 검사 결과(경고 재료·평가 숫자)
    adopted: int = 0
    dropped: int = 0
    dropped_ids: list[str] = field(default_factory=list)
    resources: int = 0
    # [2026-07-20] 이번 조립에서 관찰 블록을 새로 만들거나 갱신한 483 카드 id.
    # 국문 병기 게이트(`_lint_483_observation_ko`)의 **적용 범위**다 — 손대지 않고 통과시킨
    # 과거 발행분까지 소급 검사하면 병기 기능(2026-07-09) 이전 브리프가 통째로 막힌다.
    refreshed_483_ids: list[str] = field(default_factory=list)
    # 델타가 채택했지만 범위 밖이라 뺀 483 카드 id(dropped_ids 의 부분집합).
    out_of_scope_483_ids: list[str] = field(default_factory=list)
    # [2026-11-25] 원문 상세의 개인 이름을 역할 표기로 바꾼 카드 id(`_redact_person_names`).
    redacted_name_ids: list[str] = field(default_factory=list)
    # [2026-12-14] 같은 식약처 회수 사건이 사유 문구만 달라 두 장으로 들어온 중복 카드 id(버린 쪽).
    # `dedupe_mfds_recall_events` 가 채운다 — 사전 점검(precheck)이 같은 함수를 불러 이 목록으로 막는다.
    duplicate_recall_ids: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class AssembleError(ValueError):
    """조립 검증 실패(코드 가드 위반)."""


def _distinct_in_order(values: list[str]) -> list[str]:
    seen: list[str] = []
    for v in values:
        if v and v not in seen:
            seen.append(v)
    return seen


def _is_content_less_483(c: dict[str, Any]) -> bool:
    """관찰 원문이 없는 FDA 483 공개 카드(스캔·비공개 PDF → 상세/심층 없음)인가.
    시설·실사일 메타만 있는 '공개 알림' 카드 — 분석된 483(deterministic_detail·deep_analysis
    보유)과 구별해 목록카드 1장으로 접는 대상(2026-07-13)."""
    is483 = (c.get("type_tag") == "483") or str(c.get("id", "")).startswith("fda483-")
    return bool(is483 and not c.get("deterministic_detail") and not c.get("deep_analysis"))


def _is_out_of_scope_483_card(c: dict[str, Any]) -> bool:
    """[2026-10-26] 이미 수집된 범위 밖 483(혈액·조직·임상·식품·기기)을 조립에서 거른다.

    수집기(collect_fda_483)가 같은 판정(grm_taxonomy.is_out_of_scope_483)으로 앞으로의
    유입을 막지만, 그 전에 들어온 스캐폴드 카드는 여기서만 뺄 수 있다(10-26 호 49장).
    시설 유형은 facts 의 "시설 · 유형" 값(`<Establishment Type> · 483`)에서 읽는다."""
    if not ((c.get("type_tag") == "483") or str(c.get("id", "")).startswith("fda483-")):
        return False
    est = ""
    for f in c.get("facts") or []:
        if f.get("label") == "시설 · 유형":
            est = str(f.get("value", "")).rsplit(" · ", 1)[0]
    dd = c.get("deterministic_detail") or {}
    body = " ".join(f"{o.get('deficiency', '')} {o.get('detail', '')}"
                    for o in (dd.get("observations") or []) if isinstance(o, dict))
    return is_out_of_scope_483(est, body)


def _fda483_facility_line(c: dict[str, Any]) -> str:
    """카드 facts 에서 '제조소/업체' + 실사일을 목록 항목 1줄로(결정론·사실 재작성 0)."""
    firm = ""
    insp = ""
    for f in c.get("facts") or []:
        lab = f.get("label", "")
        if ("제조소" in lab) or ("업체" in lab):
            firm = f.get("value", "")
        elif "실사" in lab:
            insp = f.get("value", "")
    firm = firm or c.get("headline_target", "") or str(c.get("id", ""))
    return f"{firm} · 실사 {insp}" if insp else firm


def _fact_value(c: dict[str, Any], label: str) -> str:
    for f in c.get("facts") or []:
        if isinstance(f, dict) and f.get("label") == label:
            return str(f.get("value") or "").strip()
    return ""


def _mfds_recall_event_key(c: dict[str, Any]) -> "tuple[str, ...] | None":
    """식약처 회수 카드의 '같은 사건' 키 — 사업자번호·발행일·품목 집합. 회수 사유 문구는 넣지 않는다.

    수집기의 문서 id(`collect_mfds_recall._document_id`)는 사유 문구까지 해시한다. 같은 사건을 나중에 더
    자세한 사유로 다시 모으면 id 가 달라져 두 장이 된다(2026-12-14 케이앤제이씨). 사유가 아닌, 원자료가
    안정적으로 공유하는 값으로 묶는다. 재료가 하나라도 없으면 None(묶지 않음 — 엉뚱한 병합 방지)."""
    if c.get("agency") != "MFDS" or not str(c.get("id") or "").startswith("recall-"):
        return None
    dd = c.get("deterministic_detail") or {}
    biz = str(dd.get("bizrno") or "").strip()
    day = _fact_value(c, "발행일")
    items = [str(x).strip() for x in (c.get("merged_items") or []) if str(x).strip()]
    if not items:
        one = _fact_value(c, "제품")
        items = [one] if one else []
    if not (biz and day and items):
        return None
    return (biz, day, "\x1f".join(sorted(set(items))))


def _recall_detail_score(c: dict[str, Any]) -> int:
    """회수 사유 원문이 더 자세한 쪽 = 인용 원문(quotes.original) 글자 수 합."""
    return sum(len(str(q.get("original") or "")) for q in (c.get("quotes") or []) if isinstance(q, dict))


def dedupe_mfds_recall_events(cards: list[dict[str, Any]], report: "AssembleReport | None" = None
                              ) -> list[dict[str, Any]]:
    """같은 식약처 회수 사건(사업자번호+발행일+품목 집합)이 여러 장이면 사유가 가장 자세한 1장만 남긴다.

    순수·결정론·순서보존. 동점이면 id 오름차순 첫 카드. 버린 id 는 `report.duplicate_recall_ids`·경고에 남긴다."""
    groups: dict[tuple, list[int]] = {}
    for i, c in enumerate(cards):
        k = _mfds_recall_event_key(c)
        if k is not None:
            groups.setdefault(k, []).append(i)
    drop: set[int] = set()
    for idxs in groups.values():
        if len(idxs) < 2:
            continue
        keep = min(idxs, key=lambda i: (-_recall_detail_score(cards[i]), str(cards[i].get("id"))))
        drop.update(i for i in idxs if i != keep)
        if report is not None:
            lost = [str(cards[i].get("id")) for i in idxs if i != keep]
            report.duplicate_recall_ids.extend(lost)
            report.warnings.append(
                f"같은 식약처 회수 사건 중복 카드 {', '.join(lost)} 제외 — 사유가 더 자세한 "
                f"{cards[keep].get('id')} 만 남김")
    return [c for i, c in enumerate(cards) if i not in drop]


def merge_fda483_disclosures(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """관찰 원문 없는 FDA 483 공개 카드 다건을 목록 카드 1장으로 접는다(순수·결정론).

    2건 미만이면 무변화. 대표 = `id` 오름차순 첫 카드 — 슬롯을 디제스트 문안으로 결정론
    재작성하고 `merged_count`/`merged_items`(시설·실사일 목록)/`merged_noun='건'` 을 실어
    렌더러의 '전체 N건' 토글이 목록을 편다. 나머지 멤버는 발행본에서 제외(그 카드들의
    Notion Status 는 Routine 이 이미 Processed 처리 — 유실 아님). 분석된 483(상세/심층 보유)
    과 회수 병합은 대상 아님(이 함수는 content-less 483 만)."""
    idxs = [i for i, c in enumerate(cards) if _is_content_less_483(c)]
    if len(idxs) < 2:
        return cards
    idxs.sort(key=lambda i: str(cards[i].get("id", "")))
    rep_src = cards[idxs[0]]
    n = len(idxs)
    facilities = [_fda483_facility_line(cards[i]) for i in idxs]
    rep_fac = _fda483_facility_line(rep_src).split(" · 실사")[0]
    rep = dict(rep_src)
    # [11-09] 대표 1건의 핵심 한 줄은 묶음 전체의 것이 아니다 — 싣지 않는다.
    rep.pop("hook_line", None)
    rep["title_issue"] = "483 실사기록 다건 공개"
    # [문구 정확화 2026-07-20] 종전 "스캔·비공개로" 는 단정이 지나쳤다 — 전수 점검(70건) 결과
    # 텍스트층은 정상인데 관찰 상세가 수록되지 않은 PDF 도 다수였다. 사유를 단정하지 않는다.
    #
    # [부재 어휘 재교정 2026-07-27] 그 다음 문구("개별 관찰 원문이 **제공되지 않아**")도 여전히
    # **소스가 안 줬다**는 단정이었고, 그것도 거짓이었다. 실측: 그 카드들의 원문 PDF 에는 관찰이
    # 멀쩡히 들어 있고 다만 **스캔 이미지**여서 우리가 못 읽었을 뿐이다(2026-07-26 실측 21건 —
    # 텍스트층은 마지막 장 FDA 정형 고지문뿐). 소스의 상태를 말하지 않고 **우리 상태만** 말한다.
    rep["summary"] = (
        f"FDA OII FOIA 전자열람실에 483 실사기록 {n}건이 공개됐다. 원문 PDF 는 공개돼 있으나 "
        "개별 관찰 본문을 자동으로 확보하지 못해 시설·실사일 목록만 정리했다.")
    rep["key_facts"] = [
        f"공개 건수: {n}건 (관찰 본문 자동 확보 실패 — 원문 PDF 는 공개돼 있음)",
        f"대표 시설: {rep_fac} 외 {n - 1}곳",
        "출처: FDA OII FOIA 전자열람실",
    ]
    rep["implication"] = (
        "관찰 본문을 확보하지 못한 실사기록 공개는 그 자체로 조치 신호는 아니다. "
        "국내 업체는 목록에 자사 공급망 시설이 있는지 확인하고, 있으면 원문(PDF)을 직접 "
        "열람할 필요가 있다.")
    rep["checks"] = [
        "목록에 자사 공급망·수급처 시설이 있는지 확인",
        "해당 시 FDA FOIA 원문(PDF) 직접 열람",
    ]
    # [영문 디제스트 2026-11-20] 한국어 서사를 위에서 통째로 갈아 쓰므로 영문 갈래도 같은 디제스트로 쓴다.
    # ★리허설 1120j: 대표(fda483-196348)는 기자가 **낱장 카드**로 쓴 en(시사점·점검 없음 — 관찰 원문이 없어
    #   한국어도 비웠다)을 그대로 들고 나가, 한국어만 디제스트 시사점·점검으로 채워진 반쪽 영어가 됐다 →
    #   영문 게이트(check_en_slots) exit 1. 접힘은 호 전체를 봐야 정해지므로(샤드마다 1장씩이면 기자는 모른다)
    #   기자가 막을 수 없다 — 한국어를 쓰는 이 자리에서 영어도 쓴다. 11-02 호 영문 디제스트는 손으로 써서
    #   건수가 한국어(4건)와 달랐다(11건) — 결정론으로 같은 n 을 쓴다.
    rep["en"] = {
        "title_issue": "Multiple 483 inspection records released",
        "summary": (
            f"FDA OII FOIA Electronic Reading Room released {n} Form 483 inspection records. "
            "The original PDFs are public, but the individual observation text could not be obtained "
            "automatically, so only the list of facilities and inspection dates is summarized."),
        "key_facts": [
            f"Records released: {n} (observation text not obtained automatically; original PDFs are public)",
            f"Representative facility: {rep_fac.replace(' · ', ', ')}, plus {n - 1} others",
            "Source: FDA OII FOIA Electronic Reading Room",
        ],
        "implication": (
            "Release of inspection records without the observation text is not in itself a signal for "
            "action. Domestic firms should check whether any facility in their supply chain appears on "
            "the list and, if so, read the original PDF directly."),
        "checks": [
            "Whether any facility in your supply chain or sourcing appears on the list",
            "If so, read the original FDA FOIA PDF directly",
        ],
    }
    rep["merged_count"] = n
    rep["merged_items"] = facilities
    rep["merged_noun"] = "건"
    rep.pop("quotes_translation", None)  # 디제스트엔 부적합(대표 1건의 번역 슬롯 제거)
    drop_ids = {str(cards[i].get("id")) for i in idxs[1:]}
    rep_id = str(rep_src.get("id"))
    out: list[dict[str, Any]] = []
    for c in cards:
        cid = str(c.get("id"))
        if cid in drop_ids:
            continue
        out.append(rep if cid == rep_id else c)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 동일 일괄 행정처분 접기 (2026-09-21)
# ─────────────────────────────────────────────────────────────────────────────
# 배경: 2026-09-21 호에 `재심사 자료 미제출` 행정처분 6장이 실렸는데, 6건 모두 최종처분일자
# ·위반사실·적용법령·처분기간이 **글자까지 동일**했다(원문 대조 확인 — 공동개발 제네릭
# 묶음이 같은 시판후조사 미달로 같은 날 일괄 처분). 독자 화면에는 업체명만 다른 같은
# 문단이 연속 6번 나왔고, 그 6장이 한 건의 사건이라는 사실은 어디에도 표시되지 않았다.
#
# 판정은 **형식이 아니라 성질**로 한다: 자기 품목명을 지운 뒤 발행일·처분·핵심사실이
# 전부 같으면 같은 일괄 처분이다. 형식이 바뀌면 키가 안 맞아 **접히지 않을 뿐**이고
# (fail-safe), 내용이 다른 처분이 잘못 묶일 길은 없다.

_MERGED_PRODUCT_LABEL = "업체별 대상 품목"


def _admin_action_fact(c: dict[str, Any]) -> str:
    """행정처분 카드의 `처분` 사실값(없으면 빈 문자열)."""
    for f in (c.get("facts") or []):
        if (f.get("label") or "").strip() == "처분":
            return str(f.get("value") or "")
    return ""


def _admin_single_product(c: dict[str, Any]) -> str:
    """`처분` 이 `…: {품목}` **한 줄** 형식일 때의 품목명. 아니면 빈 문자열.

    다품목·개조식(`○`/`*`/줄바꿈) 처분은 대상이 아니다 — 품목명을 한 개로 특정할 수
    없으면 키를 만들 수 없고, 키를 못 만들면 병합 후보에서 빠진다(보수적 기본값)."""
    v = _admin_action_fact(c)
    if not v or "\n" in v or "○" in v or "*" in v:
        return ""
    head, sep, tail = v.rpartition(":")
    if not sep:
        return ""
    return tail.strip()


def _admin_batch_key(c: dict[str, Any], product: str) -> "tuple[str, ...] | None":
    """같은 일괄 처분인지 가르는 키 — **자기 품목명을 지운 뒤** 남는 표시 문구 전체.

    발행일(=최종처분일자) + 처분 + 핵심사실(위반·처분·적용법령)이 품목명을 빼고 전부
    같아야 한 묶음이다. 업체명은 키에 넣지 않는다(업체가 다른 것이 바로 '일괄'의 정의).
    `summary` 도 넣지 않는다 — 업체명이 들어 있어 절대 안 맞는다."""
    if not product:
        return None
    issued = ""
    for f in (c.get("facts") or []):
        if (f.get("label") or "").strip() == "발행일":
            issued = str(f.get("value") or "")
    kfs = [str(k) for k in (c.get("key_facts") or [])]
    if not issued or not kfs:
        return None
    blank = lambda s: s.replace(product, "▮")  # noqa: E731
    return (issued, blank(_admin_action_fact(c)), *[blank(k) for k in kfs])


def _sub_product(value: Any, product: str) -> Any:
    """문자열/리스트 안의 품목명을 병합 표기로 치환(사실 재작성 0 — 치환만)."""
    if isinstance(value, str):
        return value.replace(product, _MERGED_PRODUCT_LABEL)
    if isinstance(value, list):
        return [_sub_product(v, product) for v in value]
    return value


def merge_admin_batch_dispositions(cards: list[dict[str, Any]]
                                   ) -> list[dict[str, Any]]:
    """같은 날·같은 사유·같은 처분으로 여러 업체가 받은 행정처분을 1장으로 접는다.

    순수·결정론·순서보존. 대표 = 그룹 내 `id` 오름차순 첫 카드(483/회수 병합과 같은 규약).
    대표의 6슬롯·심층분석은 그대로 쓰되 **대표 자신의 품목명만** 병합 표기로 치환한다
    (그 외 문구는 6건 공통이라 치환할 것이 없다). 멤버는 발행본에서 제외 — 그 카드들의
    Notion Status 는 이미 Processed 라 유실이 아니고, 업체·품목은 `merged_items` 로 전부
    남는다. 2건 미만·키 부재(다품목/개조식 처분)는 무변화."""
    groups: dict[tuple, list[int]] = {}
    for i, c in enumerate(cards):
        if c.get("type_tag") != "행정처분":
            continue
        product = _admin_single_product(c)
        key = _admin_batch_key(c, product)
        if key is not None:
            groups.setdefault(key, []).append(i)

    drop_ids: set[str] = set()
    replaced: dict[str, dict[str, Any]] = {}
    for idxs in groups.values():
        if len(idxs) < 2:
            continue
        members = sorted(idxs, key=lambda i: str(cards[i].get("id", "")))
        rep_src = cards[members[0]]
        n = len(members)
        rep_product = _admin_single_product(rep_src)
        rep = dict(rep_src)
        rep.pop("hook_line", None)  # 대표 1건의 핵심 한 줄 — 묶음 것이 아님
        for slot in ("title_issue", "summary", "implication", "key_facts", "checks"):
            if slot in rep:
                rep[slot] = _sub_product(rep[slot], rep_product)
        rep["title_issue"] = f"{rep.get('title_issue') or ''} ({n}개사 일괄)".strip()
        firm = rep_src.get("headline_target") or ""
        rep["headline_target"] = f"{firm} 외 {n - 1}개사" if firm else f"{n}개사"
        rep["summary"] = (
            f"식약처가 {n}개사에 대해 같은 날 동일한 위반사실·적용법령·처분으로 일괄 "
            f"행정처분을 내렸다. 각 사의 처분 대상은 품목 1건씩이며, 업체별 대상 품목은 "
            f"이 카드의 목록에 있다.")
        rep["merged_count"] = n
        rep["merged_noun"] = "건"
        # 여러 업체를 묶은 카드라는 표시 — 렌더가 업체 프로파일 브릿지를 생략한다
        # (업체 칸 `A 외 N개사` 로 키를 만들면 어느 업체와도 안 맞는다).
        rep["merged_multi_firm"] = True
        rep["merged_items"] = [
            f"{cards[i].get('headline_target') or ''} · {_admin_single_product(cards[i])}".strip(" ·")
            for i in members]
        # 사실 표도 대표 1건이 아니라 묶음 전체를 가리켜야 한다 — 업체·문서번호는 범위
        # 표기로, 나머지(처분 등)는 대표 품목명만 병합 표기로 치환한다.
        facts_out: list[dict[str, Any]] = []
        for f in (rep_src.get("facts") or []):
            label = (f.get("label") or "").strip()
            g = dict(f)
            if label == "문서번호":
                g["value"] = f"{f.get('value')} 외 {n - 1}건"
            elif label == "업체":
                g["value"] = f"{f.get('value')} 외 {n - 1}개사"
            else:
                g["value"] = _sub_product(f.get("value"), rep_product)
            facts_out.append(g)
        rep["facts"] = facts_out
        en = rep_src.get("en")
        if isinstance(en, dict):
            en_out = {k: _sub_product(v, rep_product) for k, v in en.items()
                      if k != "hook_line"}
            if en_out.get("title_issue"):
                en_out["title_issue"] = f"{en_out['title_issue']} ({n} companies)"
            en_out["summary"] = (
                f"MFDS issued the same administrative action against {n} domestic "
                f"manufacturers on the same date. The violation, legal basis and "
                f"suspension period are identical across all {n} cases; each company "
                f"was penalised for a single product, listed on this card.")
            rep["en"] = en_out
        replaced[str(rep_src.get("id"))] = rep
        drop_ids.update(str(cards[i].get("id")) for i in members[1:])

    if not replaced:
        return cards
    out: list[dict[str, Any]] = []
    for c in cards:
        cid = str(c.get("id"))
        if cid in drop_ids:
            continue
        out.append(replaced.get(cid, c))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 무지적 GMP 실사 접기 + 국내 구역 카드유형 소제목 (2026-09-21)
# ─────────────────────────────────────────────────────────────────────────────
_NO_FINDING_MARK = "지적(보완)사항(Deficiencies) 없음"


def _is_no_finding_inspection(c: dict[str, Any]) -> bool:
    """지적사항이 없는 GMP 실사 결과 카드인가.

    판정은 **결과 문구**로 한다 — 제목(`무지적`)은 Routine 이 쓴 산문이라 표현이
    바뀔 수 있지만, `key_facts` 의 결과 줄은 수집기가 원문에서 만든 결정론 문구다.
    (2026-09-21 실측: 제목 기준 11장 ≡ 결과 문구 기준 11장, 오탐 0.)
    """
    if c.get("card_type") != "GMP실사":
        return False
    return any(_NO_FINDING_MARK in str(k) for k in (c.get("key_facts") or []))


def _inspection_site_line(c: dict[str, Any]) -> str:
    """`제조소 · 실사기간` — 목록 한 줄(사실 재작성 0, facts 에서 파생)."""
    site = insp = ""
    for f in (c.get("facts") or []):
        lab = (f.get("label") or "").strip()
        if lab in ("제조소", "제조소/업체", "업체"):
            site = str(f.get("value") or "")
        elif "실사" in lab:
            insp = str(f.get("value") or "")
    site = site or c.get("headline_target") or str(c.get("id", ""))
    return f"{site} · {insp}" if insp else site


def merge_no_finding_inspections(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """지적 없는 GMP 실사 결과 다건을 목록 카드 1장으로 접는다(순수·결정론).

    2026-09-21 호 국내 구역 28장 중 11장이 "…제조소 무지적" 이었다(39%). 지적이
    없다는 것도 신호이긴 하나, 거의 같은 문장 11장이 연속으로 흐르면 정작 지적이
    있는 실사 결과가 묻힌다. 제조소·실사기간은 목록으로 전부 남으므로 유실은 없다.

    2건 미만이면 무변화. 대표 = `id` 오름차순 첫 카드(483 디제스트·회수·일괄처분
    병합과 같은 규약). 나머지 멤버는 발행본에서 제외(Notion Status 는 Routine 이 이미
    처리 — 유실 아님)."""
    idxs = [i for i, c in enumerate(cards) if _is_no_finding_inspection(c)]
    if len(idxs) < 2:
        return cards
    idxs.sort(key=lambda i: str(cards[i].get("id", "")))
    n = len(idxs)
    rep_src = cards[idxs[0]]
    sites = [_inspection_site_line(cards[i]) for i in idxs]
    rep = dict(rep_src)
    # [11-09] 대표 1건의 핵심 한 줄은 묶음 전체의 것이 아니다 — 싣지 않는다.
    rep.pop("hook_line", None)
    rep["title_issue"] = f"지적 없는 GMP 실사 결과 {n}건"
    rep["headline_target"] = f"{rep_src.get('headline_target') or ''} 외 {n - 1}곳".strip()
    rep["summary"] = (
        f"식약처가 공개한 GMP 실사 결과 가운데 지적(보완)사항이 없었던 {n}건을 한 장으로 "
        f"묶었다. 제조소와 실사기간은 이 카드의 목록에 있다.")
    rep["key_facts"] = [
        f"건수: {n}건 (평가 결과 지적(보완)사항 없음)",
        "출처: 식약처 GMP 실사 결과 공개",
    ]
    # [12-28] 시사점은 원문에 있는 정보만 쓴다 — 목록 카드에는 더 쓸 원문이 없어 비운다(국·영 함께).
    rep["implication"] = ""
    rep["checks"] = ["목록에 자사 위탁·수탁 제조소가 있는지 확인"]
    rep["merged_count"] = n
    rep["merged_noun"] = "건"
    rep["merged_items"] = sites
    rep["merged_multi_firm"] = True
    rep.pop("quotes_translation", None)
    rep.pop("quotes", None)          # 대표 1건의 인용을 묶음 전체의 것처럼 싣지 않는다
    en = rep_src.get("en")
    if isinstance(en, dict):
        rep["en"] = {
            **{k: v for k, v in en.items() if k != "hook_line"},
            "title_issue": f"GMP inspections with no findings ({n})",
            "summary": (f"MFDS published {n} GMP inspection results with no deficiencies "
                        f"raised. The sites and inspection dates are listed on this card."),
            "key_facts": [f"Count: {n} inspections with no deficiencies raised",
                          "Source: MFDS published GMP inspection results"],
            # [11-16] 국문과 영문의 빈 칸이 어긋나면 영문 슬롯 게이트가 호 전체 발행을 막는다 — 늘 짝으로.
            "implication": "",
            "checks": ["Check the list for your own contract manufacturing sites"],
        }
    drop = {str(cards[i].get("id")) for i in idxs[1:]}
    rep_id = str(rep_src.get("id"))
    out: list[dict[str, Any]] = []
    for c in cards:
        cid = str(c.get("id"))
        if cid in drop:
            continue
        out.append(rep if cid == rep_id else c)
    return out


def extract_resource_notes(cards: list[dict[str, Any]]
                           ) -> "tuple[list[dict[str, Any]], list[dict[str, Any]]]":
    """(event_cards, resources). resource 판정 = agency ∈ RESOURCE_AGENCIES ∧
    (type_tag=='GMP News' or card_type=='규제 소식'). 순수·순서보존.

    해설·교육성 2차 소스(현재 ECA GMP News 7장 유형)를 이벤트 카드 목록에서 분리해
    브리프 하단 '전문지 브리핑' 전용 섹션으로 렌더하기 위한 결정론 변환. 카드 dict 에서
    사실 재작성 0 으로 추출(§1 자료구조) — sources 는 그대로 통과하되, 렌더는 official_url
    (실기사)만 쓰고 info_url(RSS 피드)은 쓰지 않는다(렌더 쪽 책임).

    [전문지 브리핑 v2 2026-07-13 §3 정직성 게이트] `summary` 는 카드에 본문 흡수 흔적이 있을
    때만 포함한다. 수집 RSS 가 제목만 준 얇은 입력을 LLM 이 "원문에 없다"고 오서술하는 문제(§3
    배경)를 근본 차단 — 흡수 흔적이 없으면 summary 키 자체를 note 에서 제거한다(partial 의
    `{% if r.summary %}` 게이트가 그대로 요지 줄을 생략).

    [신호 일반화 2026-07-20] 판정은 `source_body_captured`(card_scaffold 전 소스 공통 신호)
    우선, 없으면 구 `source_excerpt_present`(ECA/전문지 소스 1곳에만 붙던 반창고)로 폴백한다.
    같은 결함(원문 확보 여부를 하류가 알 방법이 없음)이 Health Canada 회수 카드 6건에서
    재발한 것을 계기로 소스별 반창고를 걷어내고 전 소스 공통 신호로 옮겼다 — 구 키는 이미
    발행된 브리프(스캐폴드에 `source_excerpt_present` 만 있는 과거 발행분)를 재조립할 때도
    깨지지 않도록 호환 폴백으로만 남긴다.
    """
    events: list[dict[str, Any]] = []
    resources: list[dict[str, Any]] = []
    for c in cards:
        is_resource = (c.get("agency") in RESOURCE_AGENCIES
                       and (c.get("type_tag") == "GMP News"
                            or c.get("card_type") == "규제 소식"))
        if is_resource:
            note = {
                "id": c["id"],
                "title": c["title_issue"],
                "original_title": c.get("headline_target", ""),
                "agency": c["agency"],
                "type_tag": c.get("type_tag", ""),
                "sources": c.get("sources") or {},
            }
            if c.get("source_body_captured") or c.get("source_excerpt_present"):
                note["summary"] = c.get("summary", "")
            resources.append(note)
        else:
            events.append(c)
    return events, resources


def diagnose_ghost_ids(ghost: list[str], scaffold_ids: "set[Any]") -> str:
    """게이트 1 실패의 **원인**을 한 줄로 지목한다(판정 로직 불변 — 문구만).

    "스캐폴드에 없는 카드 id" 는 원인이 최소 둘인데 증상이 같다:
      (a) 스캐폴드가 다른 intake run — 진짜 run 불일치
      (b) **키 네임스페이스 회귀** — 라우틴이 카드 키를 `Source::document_id`(handoff
          card_id 형식)로 예치. 2026-07-20 실장애: 81건 전량이 이 이유로 거부됐는데
          오류 문구가 (a) 만 말해서 진단이 스캐폴드/intake run 쪽으로 샜다.

    (b) 는 결정론으로 구분된다 — 접두사를 떼면 스캐폴드에 있는지 보면 된다.
    브릿지는 예치 시점에 스캐폴드가 없어 이 검사를 할 수 없으므로(구조적 한계),
    조립이 이 판별의 유일한 지점이다. **자동 교정은 하지 않는다** — 키 형식이 틀린
    델타는 다른 것도 틀렸을 수 있어, 조용히 고치면 회귀가 영영 안 보인다.
    """
    if not ghost:
        return "델타 카드 id 불일치"
    stripped = [cid.split("::", 1)[1] for cid in ghost if isinstance(cid, str) and "::" in cid]
    if len(stripped) == len(ghost) and stripped and all(s in scaffold_ids for s in stripped):
        return (f"델타 카드 id {len(ghost)}건이 **키 네임스페이스 회귀** — 라우틴이 "
                f"`Source::document_id` 로 예치했고, 접두사를 떼면 전건이 스캐폴드에 있다. "
                f"스캐폴드/intake run 문제가 아니라 **델타 예치 형식** 문제다(2026-07-20 동일 사고). "
                f"조치 = 델타 `cards` 키를 bare document_id 로 다시 예치")
    return f"델타 카드 id {len(ghost)}건이 스캐폴드에 없음(스캐폴드가 다른 intake run?)"


# [새 실사 카드 틀 적용 시작일 2026-11-09] #1385 로 FDA 483·EU/UK GMP 비준수 등에 앞면 블록
# (`card["inspection"]`)이 붙는다. 대표 결정: "새 틀은 11-16호부터" 였고 11-09 호가 첫 적용
# 호가 됐다(#1405 로 라이브). 조립은 옛 호 재조립에도 돌므로 날짜로 막지 않으면 10-26·11-02
# 같은 옛 호가 소급으로 새 틀이 된다(11-02 재조립 PR #1409 에서 483 약 100장 실측).
INSPECTION_FRAME_FROM = "2026-11-09"


def inspection_frame_applies(brief_meta: dict[str, Any]) -> bool:
    """이 호에 새 실사 카드 틀(합치기+앞면 블록)을 적용하는가. 발행일 < 기준일이면 False.

    날짜를 못 구하거나 형식이 이상하면 True(현행 유지 — 안전 기본값)."""
    d = str((brief_meta or {}).get("publish_date") or (brief_meta or {}).get("run_date_kst") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return True
    return d >= INSPECTION_FRAME_FROM


def card_frame_warnings(cards: list[dict[str, Any]]) -> list[str]:
    """카드 틀·문장 점검(brief_card_lint) 경고 줄. **예외를 밖으로 내지 않는다** — 점검기가 죽으면
    '[카드틀] 점검을 실행하지 못했습니다: <예외 종류>' 한 줄로 바꾼다(경고만인 점검이 조립을 멈추지 않게).
    점검기는 카드를 읽기만 한다(입력 불변)."""
    if brief_card_lint is None:
        return [f"[카드틀] 점검을 실행하지 못했습니다: {_CARD_LINT_IMPORT_ERROR or 'ImportError'}"]
    try:
        return [f"[카드틀] {line}" for line in brief_card_lint.lint_cards(cards).lines()]
    except Exception as e:  # noqa: BLE001
        return [f"[카드틀] 점검을 실행하지 못했습니다: {type(e).__name__}"]


def source_claim_warnings(cards: list[dict[str, Any]]) -> list[str]:
    """원문 대조 점검(source_claim_lint) 경고 줄 — card_frame_warnings 와 같이 예외를 밖으로 내지 않는다."""
    try:
        return [f"[원문대조] {line}" for line in source_claim_lint.lines(cards)]
    except Exception as e:  # noqa: BLE001
        return [f"[원문대조] 점검을 실행하지 못했습니다: {type(e).__name__}"]


def assemble_publish_brief(scaffold: dict[str, Any], delta: dict[str, Any],
                           *, strict: bool = True,
                           deep_deltas: dict[str, dict[str, Any]] | None = None
                           ) -> tuple[dict[str, Any], AssembleReport]:
    """(scaffold, delta) → (발행본 브리프, 보고). 입력 불변(순수).

    strict=True(기본): 델타 카드가 스캐폴드에 없거나·채택 카드에 빈 슬롯이 남으면 AssembleError.

    deep_deltas(선택, additive): {document_id: {"deep_analysis": {...}, "source_text": str}}.
    지정 시 채택 필터 이후 inject_slots.inject_deep_analysis 로 카드별 게이트 검증 후 주입한다.
    게이트 FAIL 카드는 deep_analysis 없이 6슬롯만으로 발행(카드 단위 graceful degrade —
    이 실패는 report.errors 에 넣지 않고 report.warnings 에만 남겨 발행을 막지 않는다).
    """
    report = AssembleReport()
    delta_cards = delta.get("cards") or {}
    if not isinstance(delta_cards, dict):
        raise AssembleError("delta.cards 는 {card.id: {슬롯}} 객체여야 함")
    adopted_ids = set(delta_cards)

    scaffold_cards = scaffold.get("cards") or []
    scaffold_ids = {c.get("id") for c in scaffold_cards}

    # 게이트 1: 델타의 모든 카드 id 가 스캐폴드에 존재해야 한다(다른 run 스캐폴드 감지).
    ghost = sorted(cid for cid in adopted_ids if cid not in scaffold_ids)
    if ghost:
        report.errors.append(
            diagnose_ghost_ids(ghost, scaffold_ids)
            + ": " + ", ".join(ghost[:8]) + (" …" if len(ghost) > 8 else ""))

    # 슬롯 주입(코드 가드는 inject_slots 가 수행). strict 는 상위로 위임.
    injected = inject_slots.inject_llm_slots(scaffold, delta, strict=strict)

    # [2026-11-10 결정 4] 산문 표현 검사 — 지금은 경고만(STYLE_LINT_BLOCKING=False).
    report.style = inject_slots.lint_prose_style(delta)
    for line in report.style.lines():
        (report.errors if inject_slots.STYLE_LINT_BLOCKING else report.warnings).append(f"[표현] {line}")
    # [2026-11-16 ④⑤] 경고만 내는 검사 — 심층 칸 산문·행정처분 요약 주어. 발행을 막지 않는다.
    for line in report.style.warn_lines():
        report.warnings.append(f"[표현·경고] {line}")
    if deep_deltas:
        deep_style = inject_slots.lint_deep_prose_style(deep_deltas)
        # 심층 [용어·표기] 는 사전 점검(precheck deep)이 막는다 — 조립에서는 카드 표현 검사와 같은 수위.
        for line in deep_style.lines():
            (report.errors if inject_slots.STYLE_LINT_BLOCKING else report.warnings).append(f"[표현] {line}")
        for line in deep_style.warn_lines():
            report.warnings.append(f"[표현·경고] {line}")

    # 채택 필터 + render_order 정렬 보존.
    all_cards = injected.get("cards") or []
    ordered = sorted(all_cards, key=lambda c: c.get("render_order", 0))
    adopted_cards: list[dict[str, Any]] = []
    for c in ordered:
        if c.get("id") in adopted_ids and not _is_out_of_scope_483_card(c):
            adopted_cards.append(c)
        else:
            report.dropped += 1
            report.dropped_ids.append(c.get("id"))
            if c.get("id") in adopted_ids:
                report.out_of_scope_483_ids.append(c.get("id"))
    if report.out_of_scope_483_ids:
        report.warnings.append(
            f"범위 밖 483 {len(report.out_of_scope_483_ids)}장 제외(혈액·조직·임상·식품·기기): "
            + ", ".join(report.out_of_scope_483_ids[:8])
            + (" …" if len(report.out_of_scope_483_ids) > 8 else ""))

    # 낡은 스캐폴드가 들고 있는 구 어휘를 **가장 먼저** 교정한다 — 아래 483 디제스트 접기가
    # facts 에서 시설 줄(`merged_items`)을 만들어내므로, 여기서 안 고치면 구 어휘가 목록으로
    # 복제된다(2026-07-20 실측: '원문 미기재 · 실사 02/13/2026').
    _normalize_legacy_absence_labels(adopted_cards, report)

    # [2026-12-14] 같은 식약처 회수 사건이 사유 문구만 달라 두 장으로 들어온 것을 1장으로.
    # 채택 필터 직후 · render_order 재부여 전이라 coverage·표·묶음 건수가 모두 1장 기준으로 잡힌다.
    n_recall = len(adopted_cards)
    adopted_cards = dedupe_mfds_recall_events(adopted_cards, report)
    report.dropped += n_recall - len(adopted_cards)

    # [심층분석 fan-out 배선] deep_deltas 지정 시 채택분 카드에 한해 게이트 검증 후 주입.
    # additive·선택 — 미지정 시 기존 동작과 완전 동일. 게이트 FAIL 은 발행을 막지 않는다
    # (해당 카드는 deep_analysis=null 그대로 6슬롯만 발행 — inject_deep_analysis 자체 규약).
    #
    # ★ 디제스트 접기(`merge_fda483_disclosures`) **앞**이어야 한다(2026-07-20 순서 수정).
    #   접기 판정이 "결정론 상세도 심층분석도 없음"이므로, 원문 재추출로 관찰이 되살아나는
    #   카드를 접은 **뒤에** 주입하면 그 카드는 이미 사라진 뒤다 — 실제로 관찰이 있는 483 이
    #   "스캔·비공개" 목록으로 접혀 나갔다(전수 점검 실측 2건).
    if not deep_deltas:
        _refresh_483_observations({"cards": adopted_cards}, {}, report)   # 다시 뽑을 원문이 없어도 표지는 뗀다
    if deep_deltas:
        # ★ 번역(observations_ko) 병합 **전에** 483 관찰을 원문에서 재추출한다 — 순서 불가침.
        #   병합이 number 를 키로 쓰므로, 스캐폴드의 관찰 번호가 틀린 채로 병합하면 번역이
        #   엉뚱한 관찰에 붙는다(2026-07-20 193490: 번호 `1,1,3,4,2,3,4`).
        staged = {"cards": adopted_cards}
        _refresh_483_observations(staged, deep_deltas, report)
        _refresh_wl_violations(staged, deep_deltas, report)
        deep_report = inject_slots.inject_deep_analysis(staged, deep_deltas)
        for w in deep_report.warnings:
            report.warnings.append(f"[deep] {w}")
        for e in deep_report.errors:
            report.warnings.append(f"[deep] {e}")
        # [범위 밖 재판정 2026-10-27] 위 채택 필터는 **스캐폴드 카드**로 판정한다. 그런데 관찰
        # 블록이 재추출로 **새로 생긴** 카드는 그 시점에 본문이 없어, 시설 유형이 그냥
        # "Manufacturer" 인 기기·식품 483 이 판정을 통과했다(10-26 호 OCR 복구 7건 — 기기 6·
        # 식품 1). 본문이 생긴 지금 같은 판정을 한 번 더 한다. 재추출한 카드만 본다 — 나머지는
        # 위에서 같은 입력으로 이미 판정됐다.
        refreshed = set(report.refreshed_483_ids)
        late_oos = [c for c in adopted_cards
                    if str(c.get("id")) in refreshed and _is_out_of_scope_483_card(c)]
        if late_oos:
            late_ids = [c.get("id") for c in late_oos]
            adopted_cards = [c for c in adopted_cards if c.get("id") not in set(late_ids)]
            report.dropped += len(late_ids)
            report.dropped_ids.extend(late_ids)
            report.out_of_scope_483_ids.extend(late_ids)
            report.warnings.append(
                f"범위 밖 483 {len(late_ids)}장 추가 제외(재추출 본문 기준 — 기기·식품 등): "
                + ", ".join(str(i) for i in late_ids[:8])
                + (" …" if len(late_ids) > 8 else ""))

    # [개인 실명 자동 가림 2026-11-25] 재추출·번역 병합 **뒤**, 디제스트 접기·실사 앞면 블록 **앞** — 앞면 블록이
    # 가린 관찰에서 만들어지게. 원문(deep `source_text`·raw_signals)은 그대로, 화면 사본만 바꾼다.
    _redact_person_names(adopted_cards, deep_deltas or {}, report)

    # [FDA 483 공개 디제스트 2026-07-13] 관찰 원문 없는 483 공개 카드 다건 → 목록카드 1장.
    adopted_cards = merge_fda483_disclosures(adopted_cards)

    # [동일 일괄 행정처분 접기 2026-09-21] 같은 날·같은 사유·같은 처분으로 여러 업체가
    # 받은 행정처분 → 1장. 심층분석 주입 **뒤**여야 대표가 분석을 들고 접힌다(483 디제스트
    # 접기와 같은 이유 — 접은 뒤 주입하면 대표 아닌 카드의 분석이 갈 곳을 잃는다).
    adopted_cards = merge_admin_batch_dispositions(adopted_cards)

    # [무지적 실사 접기 2026-09-21] 지적 없는 GMP 실사 결과 다건 → 목록 카드 1장.
    adopted_cards = merge_no_finding_inspections(adopted_cards)

    # [실사 결과 카드 2026-11-08] ① 같은 실사의 비준수 판정서(범위·소재지별 분할) → 1장.
    # ② 실사 결과 카드(EU/MHRA 비준수·483·경고서한·식약처 GMP 실사)에 앞면 블록
    #    `inspection`(등급 칩·지적 목록·조치)을 결정론으로 붙인다. 렌더는 이 블록이 있는
    #    카드만 새 틀로 그린다 — 블록이 없는 과거 호는 다시 렌더해도 화면이 바뀌지 않는다.
    #    심층분석·번역 주입 **뒤**여야 국문(`*_ko`·`findings_ko`)을 쓸 수 있다.
    #    [소급 방지 2026-11-09] 새 틀은 INSPECTION_FRAME_FROM 이후 호에만 — 옛 호를 재조립해도
    #    합치기·블록이 붙지 않는다(`inspection_frame_applies`).
    if inspection_frame_applies((scaffold.get("brief") or {})):
        n_before = len(adopted_cards)
        adopted_cards = inspection_card.merge_same_inspection_ncr(adopted_cards)
        if len(adopted_cards) < n_before:
            report.warnings.append(
                f"같은 실사 비준수 판정서 {n_before - len(adopted_cards)}장을 대표 카드로 묶음")
        inspection_card.attach_inspection_blocks(adopted_cards)
    for c in adopted_cards:
        blk = c.get("inspection") or {}
        dd = c.get("deterministic_detail") or {}
        if dd.get("type") in ("eu_gmp_ncr_statement", "mhra_gmp_ncr_statement") and not blk.get("items"):
            report.warnings.append(
                f"비준수 카드 {c.get('id')!r}: 지적 목록 없음(원문 구조 없음·findings_ko 없음 또는 "
                "개수 불일치) — 등급·조치 칩과 접힌 원문으로 발행")

    # [카드 무게 2026-11-10 · 대표 결정 A·B] 카드마다 깊이·표준·표 한 줄을 코드가 정해 넣는다
    # (`card_weight.py` — 유형·등급·지적 건수·사유 원문 길이만 센다). 렌더는 이 값이 있는 호만
    # 묶음 안 순서·표 묶음·꼬리표를 새 짜임으로 그린다. 앞 호는 붙이지 않는다(소급 없음).
    # 실사 앞면 블록·합치기 **뒤**여야 묶인 카드·지적 건수가 최종값이다.
    if card_weight.card_weight_applies(scaffold.get("brief") or {}):
        _w = card_weight.assign_card_weights(adopted_cards)
        report.warnings.append(
            f"카드 무게: 깊이 {_w['deep']} · 표준 {_w['standard']} · 표 한 줄 {_w['row']}")


    # [업계 브리핑 노트 2026-07-13] 해설·교육성 2차 소스(ECA GMP News 등) → 이벤트 카드에서
    # 분리해 브리프 하단 전용 섹션으로. 아래 render_order 재부여·빈슬롯 게이트·adopted 집계는
    # 남은 이벤트 카드에만 적용된다(resource 는 별도 브리프 메타로 실린다).
    adopted_cards, resource_notes = extract_resource_notes(adopted_cards)

    # render_order 0..N-1 연속 재부여(원 상대순서 보존).
    for i, c in enumerate(adopted_cards):
        c["render_order"] = i

    # 게이트 2: 채택 카드에 빈 필수 슬롯 0.
    kf_empty_ok: list[str] = []
    for c in adopted_cards:
        for k in _REQUIRED_STR_SLOTS:
            if not c.get(k):
                report.errors.append(f"채택 카드 {c.get('id')!r}: 빈 슬롯 {k}")
        for k in _REQUIRED_LIST_SLOTS:
            if not c.get(k):
                if (k == "key_facts"
                        and c.get("card_type") in inject_slots.KEY_FACTS_OPTIONAL_CARD_TYPES):
                    kf_empty_ok.append(str(c.get("id")))
                    continue
                report.errors.append(f"채택 카드 {c.get('id')!r}: 빈 슬롯 {k}")
    if kf_empty_ok:
        report.warnings.append(
            f"key_facts 비움 {len(kf_empty_ok)}/{len(adopted_cards)}장(소식·지침·고시 — 원문에 머리말 "
            f"사실 없음, 정상일 수 있음, 예: {', '.join(kf_empty_ok[:3])})")
    for k in _OPTIONAL_PROSE_SLOTS:
        empty = [str(c.get("id")) for c in adopted_cards if not c.get(k)]
        if empty:
            report.warnings.append(
                f"{k} 비움 {len(empty)}/{len(adopted_cards)}장(쓸 원문 정보 없음 — 정상일 수 있음, "
                f"예: {', '.join(empty[:3])})")

    report.adopted = len(adopted_cards)
    report.resources = len(resource_notes)

    # [업체 그룹 묶음 2026-11-23] 화면 묶음은 렌더가 등록 원천(web/data/firm_groups.json)·같은 FEI
    # 로만 정한다. 여기서는 카드를 바꾸지 않고, 같은 이름 계열인데 한 묶음으로 덮이지 않는 카드를
    # '그룹 등록 후보'로 알린다(막지 않음). 원천 형식이 깨졌으면(근거 칸 비움 등) 발행을 막는다 —
    # 렌더가 같은 원천을 읽다 죽기 전에 원인을 조립에서 보이게.
    try:
        _fg_reg = firm_groups.load_registry()
        for line in firm_groups.candidate_lines(adopted_cards, _fg_reg):
            report.warnings.append(f"[그룹] {line}")
    except (firm_groups.RegistryError, ValueError) as e:
        report.errors.append(f"[그룹] {e}")

    # 브리프 메타 재계산(assemble_web_brief 규약 미러) — 채택분 기준.
    out = copy.deepcopy(injected)
    out["cards"] = adopted_cards
    brief = out.setdefault("brief", {})

    # 게이트 4: 483 관찰 블록의 국문 병기 결손 — 발행 차단(render fail-closed 게이트 선행 검출).
    # `web/render.py` 의 `validate_483_observations` 가 배포 단계에서 같은 검사를 하지만, 거기서
    # 죽으면 원인이 조립에서 멀어 진단이 오래 걸린다. 같은 규약을 조립에서 먼저 확인한다.
    report.errors.extend(
        _lint_483_observation_ko(out.get("cards") or [], report.refreshed_483_ids))

    # 게이트 3: 원문을 확보한 카드의 거짓 부재 서술(2026-07-20 사고) — 발행 차단.
    # deep/결정론 주입이 **끝난 뒤** 검사해야 확보 증거를 정확히 본다(순서 불가침).
    report.errors.extend(lint_false_absence_claims(out.get("cards") or []))

    # 게이트 5: 근거 없는 원문 부재 단정(facts 칸) — 발행 차단.
    # 게이트 3 이 산문만 보던 사각을 메운다 — facts 는 코드 verbatim 이라 검사 대상에서
    # 뺐었는데, 그 칸 값 자체가 근거 없는 부재 단정일 수 있다는 게 HC 회수 카드 6건 실측으로
    # 드러났다(lint_unverified_absence_labels docstring 참고).
    report.errors.extend(lint_unverified_absence_labels(out.get("cards") or []))

    # 게이트 6: WL 위반항목 블록의 국문 병기 결손 — 발행 차단(2026-08-24).
    # 483 게이트 4와 짝이다 — WL 은 템플릿이 영문 단독으로 조용히 degrade 해서, 병합층(#670)이
    # 생긴 뒤에도 라우틴이 `violations_ko` 를 안 채운 채 3주가 지나갔다(08-10 은 손 백필,
    # 08-17 은 WL 0장, 08-24 는 5장 14건 전건 영문 단독 발행). WARN 은 아무도 안 읽는다 —
    # 결손은 여기서 소리 나게 막고, 배포 단계 `web/render.validate_wl_violations` 가 한 번 더
    # fail-closed 로 잡는다(과거 발행분은 2026-08-24 소급 백필로 전건 병기 완료 — 소급 검사
    # 예외가 필요 없다).
    report.errors.extend(_lint_wl_violation_ko(out.get("cards") or []))

    # 게이트 7: WHOPIR 상세 블록의 국문 병기 결손 — 발행 차단(2026-08-25).
    # 게이트 6의 WHOPIR 판이다. 상세를 확보하고도(수집 유실은 #777/#784 로 수리) 라우틴이
    # `ncr_ko` 를 안 채우면 영문 단독으로 조용히 degrade 하던 마지막 구멍을 막는다 — 과거
    # 발행분(07-27 #475 · 08-03 #779 · 08-24 #778/#784)은 전건 병기 완료 실측이라 무조건
    # 검사가 안전하고, 배포 단계 `web/render.validate_whopir_ko` 가 한 번 더 fail-closed.
    report.errors.extend(_lint_whopir_ko(out.get("cards") or []))

    # 게이트 8: 본문 슬롯에 FDA 가림 표기 `(b)(4)` 노출 — 발행 차단(2026-11-09 이후 호).
    # 과거 호는 재조립이 막히지 않게 날짜 컷으로 제외한다(소급 수정 대상 아님).
    _pub = str((scaffold.get("brief") or {}).get("publish_date")
               or (scaffold.get("brief") or {}).get("run_date_kst") or "")
    if not _pub or _pub >= _MASKED_MARK_GATE_FROM:
        report.errors.extend(lint_masked_marks_in_body(out.get("cards") or []))

    # [2026-12-29 · MHRA 이용 조건] MHRA 비준수 카드의 원문 인용·위반내용·조치·제한사항(영문·번역)은 공개 브리프에
    # 싣지 않는다 — 요약·핵심 사실·공식 링크만 남는다(source_text_policy.py). 위 검사가 끝난 뒤에 걷는다.
    _n_withheld = sum(source_text_policy.strip_withheld_card(c) for c in out.get("cards") or [])
    if _n_withheld:
        report.warnings.append(f"MHRA 비준수 카드 원문 칸 {_n_withheld}곳을 걷음(이용 조건 — source_text_policy)")

    # [2026-12-22] 카드 유형별 고정 틀·문장 점검 — **경고만**(발행을 막지 않는다).
    # 사실 칸 표지·앞면 한 줄·점검 질문형·출처 번호·해석 맺음·상투어·삼단 나열·같은 문서 중복(brief_card_lint).
    # 점검기가 예외를 내거나 불러오지 못해도 조립은 계속하고, 조용히 삼키지 않고 경고 한 줄을 남긴다.
    report.warnings.extend(card_frame_warnings(out.get("cards") or []))
    report.warnings.extend(source_claim_warnings(out.get("cards") or []))

    # agencies = event 카드 + resource 노트의 agency 합집합(카드 순서 우선, 중복 제거) —
    # 리소스로 빠진 소스(예: ECA)가 헤더 기관 목록에서 사라지지 않게 한다.
    agencies = _distinct_in_order(
        [c.get("agency", "") for c in adopted_cards]
        + [r.get("agency", "") for r in resource_notes])
    categories = _distinct_in_order([c.get("category", "") for c in adopted_cards])
    evidence = {"A": 0, "B": 0, "C": 0}
    for c in adopted_cards:
        lvl = c.get("evidence_level")
        if lvl in evidence:
            evidence[lvl] += 1
    brief["agencies"] = agencies
    brief["categories"] = categories
    if resource_notes:
        brief["resources"] = resource_notes

    coverage = brief.setdefault("coverage", {})
    # intake_total = 실수집 총건(진실값) 보존. rendered = 채택(이벤트) 수. evidence = 채택 재집계.
    coverage["rendered"] = len(adopted_cards)
    coverage["evidence"] = evidence
    coverage.setdefault("intake_total", scaffold.get("brief", {})
                        .get("coverage", {}).get("intake_total", len(adopted_cards)))
    if resource_notes:
        coverage["resources"] = len(resource_notes)

    if strict and report.errors:
        raise AssembleError("발행본 조립 검증 실패:\n  - " + "\n  - ".join(report.errors))
    return out, report


def _write_json(path: str, payload: dict[str, Any]) -> None:
    """emit_web_brief_file / web.render._write_json 과 동형(indent=1·LF·후행개행·UTF-8)."""
    text = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
    with open(path, "wb") as f:
        f.write(text.encode("utf-8"))


def _refresh_483_observations(out: dict[str, Any], deep_deltas: dict[str, Any],
                              report: "AssembleReport") -> None:
    """483 카드의 결정론 관찰을 deep 델타의 `source_text` 로 **재추출**해 최신 파서 결과로 맞춘다.

    왜 필요한가 — 스캐폴드(grm-intake 아티팩트)는 수집 시점의 파서로 굳은 산출물이라, 그 뒤
    파서를 고쳐도 **이미 만들어진 그 주 스캐폴드는 영영 낡은 채로 남는다**. 재수집으로는 못
    고친다(스캐폴드는 Notion 의 New 행에서만 생성되는데 그 행들은 Routine 이 이미 소비했다 —
    2026-07-20 실측: 재수집 시 `handoff 후보 New row 0건`). 그러면 남는 길은 사람이 아티팩트를
    손으로 고쳐 로컬 조립하는 것뿐인데, 그 경로가 바로 이날 미발행 브리프를 main 에 흘려 사이트
    배포를 4시간 멈춘 사고의 원인이다.

    그래서 조립 시점에 원문에서 다시 뽑는다. `source_text` 는 deep 델타에 이미 커밋돼 있으므로
    (fan-out 이 원문 전문을 싣는다) 입력·코드 모두 저장소 안에 있고 **재현 가능**하다.

    **[신설도 한다 2026-07-20]** 종전엔 이미 관찰 블록이 있는 카드만 갱신했다. 그런데 수집
    시점에 추출이 실패하면 블록 자체가 없고, 그 카드는 "관찰 원문 없음"으로 디제스트에 접혀
    "스캔·비공개" 라고 발행된다 — 실제로는 원문에 관찰이 있는데도. 전수 점검(70건) 결과 그런
    카드가 실재했다(193570·193583). 그래서 `source_text` 만 있으면 **없던 블록도 만든다**.
    블록이 생기면 그 카드는 `merge_fda483_disclosures` 의 접힘 대상에서 자동으로 빠진다.

    안전 규약(하나라도 어긋나면 스캐폴드 값을 그대로 둔다 — 데이터를 지우지 않는 방향):
      · 483 카드만 대상(`deterministic_detail.type == "fda_483_observations"` 이거나,
        블록이 아예 없는 `fda483-` 카드)
      · deep 델타에 그 카드의 비어있지 않은 `source_text` 가 있을 때만
      · 재추출 결과가 **비어있지 않을 때만** 교체(파서가 degrade 해도 기존 관찰 보존)
      · 다른 타입의 `deterministic_detail` 을 덮어쓰지 않는다
    바뀐 카드는 report 에 남긴다 — 조용한 교체 금지(발행 로그로 육안 확인 가능).
    """
    import collect_fda_483 as _f          # 지연 import — 조립 경로가 수집기 로드에 묶이지 않게

    for card in out.get("cards", []):
        dd = card.get("deterministic_detail")
        page_seam = bool(isinstance(dd, dict) and dd.pop("page_seam", False))   # 발행본에는 싣지 않는다
        if isinstance(dd, dict):
            if dd.get("type") != "fda_483_observations":
                continue                  # 다른 결정론 블록 보유 — 덮어쓰지 않는다
        elif not str(card.get("id", "")).startswith("fda483-"):
            continue                      # 블록 없음 + 483 아님 — 대상 아님
        if page_seam and dd.get("observations"):
            continue                      # 저장된 글이 곧 공개 지적의 글 — 업체 정보 없이 다시 뽑으면 둘이 갈라진다
        payload = deep_deltas.get(card.get("id")) or {}
        source_text = payload.get("source_text") if isinstance(payload, dict) else None
        if not (isinstance(source_text, str) and source_text.strip()):
            continue
        seen: list[str] = []
        fresh = _f._extract_483_observations_from_text(source_text, seen=seen)
        if not fresh:
            continue                      # degrade — 기존 관찰 유지
        # [2026-11-23] 건수는 rows 길이가 아니라 원문 번호 표제에서 센다(fda483_observation_count
        # — 규칙의 단일 출처). 단정 못 하면 None → count 키를 비운다(조용히 틀린 숫자 금지).
        count = _f.fda483_observation_count(fresh, seen)
        before = [(o.get("number"), o.get("deficiency"), o.get("detail"))
                  for o in (dd or {}).get("observations", []) if isinstance(o, dict)]
        after = [(o["number"], o["deficiency"], o["detail"]) for o in fresh]
        if before == after and (dd or {}).get("count") == count:
            continue
        # 관찰과 무관한 블록 필드(실사관 이름 `inspectors` 등)는 그대로 물려준다 — 관찰만 바꾼다.
        # [2026-10-27] 종전엔 블록을 새로 만들어 `inspectors` 가 재추출 때마다 사라졌다.
        refreshed: dict[str, Any] = {"type": "fda_483_observations"}
        if count is not None:
            refreshed["count"] = count
        refreshed["observations"] = fresh
        refreshed.update({k: v for k, v in (dd or {}).items()
                          if k not in refreshed and k not in ("text_source", "count")})
        # [OCR 출처 표기 2026-07-27] 이 `source_text` 가 원문 텍스트층인지 우리 OCR 판독인지
        # 그대로 물려준다 — 판독물을 "원문"이라고 표시하지 않기 위해서다. 소급 복구 패치
        # (`fda483_ocr_backfill.py`)가 `source_text_status` 를 함께 싣는다. 없으면 기존과 동일
        # (원문 텍스트층 가정 — 이 필드가 없던 시절 델타는 전부 PDF 텍스트층 산출이었다).
        if str(payload.get("source_text_status") or "").split(":", 1)[0] == "pdf-ok-ocr":
            refreshed["text_source"] = "ocr"
        elif isinstance(dd, dict) and dd.get("text_source"):
            refreshed["text_source"] = dd["text_source"]      # 기존 표기 보존
        card["deterministic_detail"] = refreshed
        report.refreshed_483_ids.append(str(card.get("id")))
        report.warnings.append(
            f"[483] {card.get('id')}: 관찰 원문 재추출 — 번호 "
            f"{[b[0] for b in before]} → {[a[0] for a in after]} · 건수 "
            f"{(dd or {}).get('count')} → {count if count is not None else '비움(번호 불연속 — 단정 불가)'} "
            f"({'스캐폴드가 낡은 파서 산출' if before else '스캐폴드에 블록 없음 — 신설'})")


# ── 개인 실명 자동 가림(2026-11-25) ─────────────────────────────────────────────
# 11-21 대표 결정: 공직자·규제기관 공식 서명자 외 개인 실명은 싣지 않는다. 483 관찰 원문에는 수신인 머리글
# ('NAME AND TITLE OF INDIVIDUAL TO WHOM REPORT ISSUED Darvin G. Ostrell, Vice President')이 쪽마다 섞여 들어오고,
# WHO 실사 보고서 원문에는 업체 임원 이름('Mr. Torvel Danqui as Managing Director')이 있다. 11-25 #1937 은 이것을
# 손으로 바꿨다 — 이 함수가 매주 조립 때 같은 일을 한다. 판정은 편집팀 precheck·발행 사본 게이트와 **같은 함수**
# (`precheck.source_person_roles`·`person_name_spans`)이고, FDA 실사관 서명(`inspectors[]`)과 업체명은 가리지 않는다.
PERSON_NAME_LABELS = {
    "fda_483_observations": {
        "en": {"recipient": "[recipient]", "fda_contact": "[FDA contact]", "person": "[individual]"},
        "ko": {"recipient": "[수신인]", "fda_contact": "[FDA 담당자]", "person": "[개인]"},
    },
    "whopir_report": {
        "en": {"person": "[company executive]"},
        "ko": {"person": "[업체 임원]"},
    },
}
_PERSON_NAME_SKIP_KEYS = frozenset(("type", "inspectors", "number", "count", "text_source", "report_kind"))


def _detail_text_slots(node: Any, path: str = ""):
    """결정론 상세 → (경로, 문자열)들 — 실사관 칸·코드 칸은 뺀다."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k not in _PERSON_NAME_SKIP_KEYS:
                yield from _detail_text_slots(v, f"{path}.{k}" if path else k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _detail_text_slots(v, f"{path}[{i}]")
    elif isinstance(node, str) and node.strip():
        yield path, node


def _redact_detail_node(node: Any, roles: dict[str, str], labels: dict[str, dict[str, str]],
                        lang: str = "en") -> int:
    """결정론 상세를 제자리에서 가린다 — 바꾼 자리 수. `*_ko` 칸 아래는 국문 표기."""
    from company.editorial import precheck as _pc
    n = 0
    if isinstance(node, dict):
        for k, v in list(node.items()):
            if k in _PERSON_NAME_SKIP_KEYS:
                continue
            sub = "ko" if k.endswith("_ko") else lang
            if isinstance(v, str):
                new, cnt = _pc.redact_person_names(v, roles, labels[sub])
                if cnt:
                    node[k], n = new, n + cnt
            else:
                n += _redact_detail_node(v, roles, labels, sub)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, str):
                new, cnt = _pc.redact_person_names(v, roles, labels[lang])
                if cnt:
                    node[i], n = new, n + cnt
            else:
                n += _redact_detail_node(v, roles, labels, lang)
    return n


def card_person_roles(card: dict[str, Any], source_text: str = "") -> dict[str, str]:
    """카드의 원문 개인 이름 {낱말: 역할}(순수) — deep `source_text` + 결정론 상세 원문에서, 업체명·실사관 낱말은 뺀다."""
    from company.editorial import precheck as _pc
    dd = card.get("deterministic_detail") if isinstance(card.get("deterministic_detail"), dict) else {}
    firm = f"{_pc._firm_text(None, card)} {card.get('headline_target') or ''}"
    inspectors = " ".join(str(x.get("name") if isinstance(x, dict) else x) for x in dd.get("inspectors") or [])
    texts = ([source_text] if isinstance(source_text, str) and source_text.strip() else []) \
        + [v for _, v in _detail_text_slots(dd)]
    return _pc.merge_person_roles(texts, firm, exclude_text=inspectors)


def _redact_person_names(cards: list[dict[str, Any]], deep_deltas: dict[str, Any],
                         report: "AssembleReport") -> None:
    """483 관찰·WHO 실사 보고서 상세의 개인 이름 → 역할 표기(제자리). 카드 산문(LLM 칸)은 사전 점검·게이트가 막는다."""
    for card in cards:
        dd = card.get("deterministic_detail")
        if not (isinstance(dd, dict) and dd.get("type") in PERSON_NAME_LABELS):
            continue
        payload = deep_deltas.get(card.get("id")) or {}
        src = payload.get("source_text") if isinstance(payload, dict) else ""
        roles = card_person_roles(card, src or "")
        if not roles:
            continue
        n = _redact_detail_node(dd, roles, PERSON_NAME_LABELS[dd["type"]])
        if n:
            report.redacted_name_ids.append(str(card.get("id")))
            report.warnings.append(f"[실명 가림] {card.get('id')}: 원문 상세 {n}곳의 개인 이름을 역할 표기로 바꿈")
    _redact_debarred_persons(cards, report)


_DEBARRED_SKIP_KEYS = frozenset(("sources", "official_url", "url", "evidence_url", "href", "id"))
_HANGUL_RE = re.compile(r"[가-힣]")


def _redact_debarred_persons(cards: list[dict[str, Any]], report: "AssembleReport") -> None:
    """FDA 자격박탈 명령 대상 개인 이름 → '[debarred individual]'(한글 칸은 '[자격박탈 대상자]')(제자리).
    이름은 카드의 원문 칸(제목·사실값·인용)에서 `grm_findings.debarred_person_names` 로 찾는다 — 판정 게이트와 같은 함수.
    출처 링크(URL)는 원문 주소라 그대로 둔다."""
    import grm_findings as _gf

    def walk(node: Any, names: list[str]) -> int:
        n = 0
        if isinstance(node, dict):
            for k, v in list(node.items()):
                if k in _DEBARRED_SKIP_KEYS:
                    continue
                if isinstance(v, str):
                    new = _gf.redact_debarred_person(v, names, "ko" if _HANGUL_RE.search(v) else "en")
                    if new != v:
                        node[k], n = new, n + 1
                else:
                    n += walk(v, names)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                if isinstance(v, str):
                    new = _gf.redact_debarred_person(v, names, "ko" if _HANGUL_RE.search(v) else "en")
                    if new != v:
                        node[i], n = new, n + 1
                else:
                    n += walk(v, names)
        return n

    for card in cards:
        names: list[str] = []
        for _, text in _detail_text_slots({k: v for k, v in card.items() if k not in _DEBARRED_SKIP_KEYS}):
            for name in _gf.debarred_person_names(text):
                if name not in names:
                    names.append(name)
        if names and walk(card, names):
            report.redacted_name_ids.append(str(card.get("id")))
            report.warnings.append(f"[실명 가림] {card.get('id')}: 자격박탈 명령 대상 개인 이름을 역할 표기로 바꿈")


# ── 결정론 상세 유형 분류 — "원문 서사를 손에 쥐었는가" ────────────────────────
# 판정 단위가 **키가 아니라 유형**인 이유: 같은 키 이름이 유형마다 다른 것을 뜻한다.
# `action` 은 NCR 에서 당국 조치 **전문**이지만 hc_recall_detail 에서는 "이렇게 하세요" 한
# 줄이다. 키로 판정하면 이 둘을 못 가른다.
#
# 서사 본문(원문 문장)을 싣는 유형 — 이 카드가 "원문에 없다"고 말하면 거짓이다.
_BODY_DETAIL_TYPES = frozenset({
    "fda_483_observations",      # observations[].deficiency/detail
    "gmp_deficiencies",          # rows[] 지적 전문
    "wl_violations",             # violations[] 조항별 위반 전문
    "whopir_report",             # outcome + sections[].text
    "eu_gmp_ncr_statement",      # nature/action/operations 전문
    "mhra_gmp_ncr_statement",
    # [2026-08-27] 회수 4종 중 **이것만 서사층**이다 — 형제 3종(openfda/mfds/hc)은 로트·수량
    # 같은 사실표라 아래 _FACTS 로 가지만, MHRA 알림은 gov.uk Content API 가 주는 공고 전문
    # 이라 `Background` 에 회수 사유 서술이 그대로 들어 있다(발행 3장 전건 확인: 포장공정
    # 무균성 결함 / 외부 카톤 표시 오류 / 금속 입자 오염 가능성). 즉 이 카드가 "세부 사유를
    # 확보하지 못했다"고 적으면 거짓이므로 부재 서술 게이트가 검사해야 한다.
    "mhra_recall_alert",
})
# 구조화 **사실표**만 싣는 유형 — 로트·수량·유통범위·처리경과처럼 값이 짧은 통제어휘다.
# 이런 카드는 상세를 싣고도 "당국이 세부 일탈 사유를 공개하지 않았다"가 **여전히 참**이라
# 부재 서술을 막으면 안 된다(실측: 회수 카드 3장이 그렇게 잘못 걸렸다).
_FACTS_DETAIL_TYPES = frozenset({
    "openfda_recall_detail", "mfds_recall_detail", "hc_recall_detail",
})
# 미분류 유형은 **fail-open**(부재 서술을 막지 않는다) — 새 상세 유형이 생겼다고 발행이
# 갑자기 막히면 안 된다. 대신 CI 가 `tests/test_published_briefs_integrity.py` 의
# 완전성 검사로 "분류되지 않은 유형이 발행분에 있다"를 실패로 알린다(조용한 표류 차단).


def _card_has_source_body(card: dict[str, Any]) -> bool:
    """이 카드가 원문 본문을 실제로 확보했는가(결정론 상세 블록 또는 심층분석 보유).

    [2026-08-26] 종전 판정은 `deterministic_detail.count` **하나만** 봤다. 그런데 count 를
    쓰는 상세는 표 형태 셋뿐(fda_483_observations·gmp_deficiencies·wl_violations)이고,
    **본문 전문을 싣고도 count 가 없는** 유형이 있다 — whopir_report(outcome·sections·
    reliance) · eu/mhra_gmp_ncr_statement(nature·action). 발행분 실측으로 그런 카드가 35장
    이었고, 그 결과 게이트 3(`lint_false_absence_claims`)이 이들을 **아예 검사하지 않았다**.
    실제 피해: 07-27 WHOPIR 11장이 결론(+항목별 요약)을 카드에 싣고서도 "실사 결과 세부
    내용은 확보하지 못해 원문 확인이 필요하다"고 적힌 채 발행됐다.

    ★ 첫 수리는 "메타 키 말고 값이 하나라도 있으면 본문"으로 넓혔는데 **과잉이었다** —
    회수 상세(#796 로 발행분 102장에 추가)는 로트·수량·처리경과 같은 **사실표**라, 그 카드가
    "당국이 세부 일탈 사유를 공개하지 않았다"고 적은 것은 여전히 참인데도 차단됐다(CI 가
    잡았다·실측 3장). 그래서 판정 단위를 **유형**으로 바꾼다 — 위 두 집합 참조.
    """
    dd = card.get("deterministic_detail")
    if isinstance(dd, dict) and dd.get("type") in _BODY_DETAIL_TYPES:
        return True
    return isinstance(card.get("deep_analysis"), dict) and bool(card["deep_analysis"])


def lint_false_absence_claims(cards: list[dict[str, Any]]) -> list[str]:
    """원문을 확보한 카드가 "원문에 위반내용이 없다"고 주장하면 그 사유 목록을 돌려준다.

    반환이 비어있지 않으면 호출부가 `report.errors` 로 올려 **발행을 차단**한다(strict).
    상수 `_FALSE_ABSENCE_RE` 주석의 2026-07-20 사고 재발 방지 게이트.
    """
    errs: list[str] = []
    for c in cards:
        if not _card_has_source_body(c):
            continue
        for slot in _FALSE_ABSENCE_SLOTS:
            m = false_absence_match(c.get(slot))
            if m:
                errs.append(
                    f"카드 {c.get('id')!r}: 원문을 확보했는데 {slot} 가 부재를 주장 — {m.group(0)!r}")
        for i, v in enumerate(c.get("key_facts") or []):
            m = false_absence_match(v)
            if m:
                errs.append(
                    f"카드 {c.get('id')!r}: 원문을 확보했는데 key_facts[{i}] 가 부재를 주장 — {m.group(0)!r}")
    return errs


_MASKED_MARK_GATE_FROM = "2026-11-09"
# 처방약 조항 `503(b)(1)`(21 U.S.C. `353(b)(1)`)은 가림이 아니라 조항 번호다 — 이 둘만 뺀다.
_MASKED_MARK_RE = re.compile(r"(?<!\b503)(?<!\b353)\(b\)\(\d\)|\(b\)\([02-9]\)")
_MASKED_MARK_SLOTS = ("title_issue", "summary", "implication")
_MASKED_MARK_LIST_SLOTS = ("key_facts", "checks")


def lint_masked_marks_in_body(cards: list[dict[str, Any]]) -> list[str]:
    """카드 본문 슬롯(한·영)에 FDA 가림 표기 `(b)(4)` 등이 남았으면 사유 목록을 돌려준다.

    [게이트 8, 2026-11-09] 11-09 호 WL 카드 3장의 key_facts 에 "소르비톨 용액 약 (b)(4) 회
    입고분" 같은 가림 기호가 그대로 발행됐다 — 독자에게 의미 없는 기호다. 원문 인용·위반 본문
    (`deterministic_detail`·`quotes`·`source_text`)에는 원문 그대로 남는 게 맞으므로 검사하지
    않는다. 산문 슬롯만 본다. 고치는 방법: "(비공개)" 로 옮기거나 수치·대상 단정 없이 다시 쓴다.
    """
    errs: list[str] = []

    def _scan(cid: Any, prefix: str, node: Any) -> None:
        if not isinstance(node, dict):
            return
        for slot in _MASKED_MARK_SLOTS:
            v = node.get(slot)
            if isinstance(v, str) and _MASKED_MARK_RE.search(v):
                errs.append(f"카드 {cid!r}: {prefix}{slot} 에 가림 표기 노출 — {v[:60]!r}")
        for slot in _MASKED_MARK_LIST_SLOTS:
            for i, v in enumerate(node.get(slot) or []):
                if isinstance(v, str) and _MASKED_MARK_RE.search(v):
                    errs.append(
                        f"카드 {cid!r}: {prefix}{slot}[{i}] 에 가림 표기 노출 — {v[:60]!r}")

    for c in cards:
        _scan(c.get("id"), "", c)
        _scan(c.get("id"), "en.", c.get("en"))
    return errs


def _normalize_legacy_absence_labels(cards: list[dict[str, Any]],
                                     report: "AssembleReport") -> None:
    """스캐폴드에 굳어 있는 구 어휘(`"원문 미기재"` 등)를 값 부재 표기로 교정한다.

    왜 필요한가 — 스캐폴드는 수집 시점에 굳는 아티팩트라, 어휘를 고쳐도 **이미 만들어진 그 주
    스캐폴드는 낡은 문자열을 그대로 들고 있다**. 그대로 발행하면 거짓이고(원문에 값이 있는데도
    "원문에 없다"고 말한다), 게이트 5 가 막으면 그 주 브리프를 **영영 재조립할 수 없다**
    (2026-07-20 실측: 07-20 스캐폴드에 HC 4장).

    이 교정은 **사실을 바꾸지 않는다** — 값이 비어 있다는 사실은 그대로이고, 그 사실에 대한
    거짓 진술("원문에 없다")을 참인 진술("우리가 확인하지 못했다")로 바꿀 뿐이다. 그래서
    코드-verbatim 불변식(사실 보존)을 깨지 않는다. 원문이 실제로 무엇을 담았는지는 수집기
    수정으로만 회복되며(예: HC `Brand(s)` 폴백), 이 함수는 그 회복을 대신하지 않는다.

    바뀐 항목은 전부 report 에 남긴다 — 조용한 교정 금지.
    """
    from card_scaffold import VALUE_UNKNOWN     # 지연 import — 표기 값의 단일 출처

    for card in cards:
        for fact in card.get("facts") or []:
            value = fact.get("value")
            if isinstance(value, str) and _UNVERIFIED_ABSENCE_RE.match(value):
                fact["value"] = VALUE_UNKNOWN
                report.warnings.append(
                    f"[표기] {card.get('id')}: facts[{fact.get('label')}] {value!r} → "
                    f"{VALUE_UNKNOWN!r} (낡은 스캐폴드의 구 어휘 교정 — 원문 부재 단정 제거)")


def lint_unverified_absence_labels(cards: list[dict[str, Any]]) -> list[str]:
    """facts 칸 값이 "원문에 이 값이 없다"를 근거 없이 단정하면 사유 목록을 돌려준다.

    [게이트 5, 2026-07-20] 게이트 3(`lint_false_absence_claims`)는 summary·implication·
    title_issue·key_facts 같은 산문 슬롯만 검사한다 — facts 칸은 "코드 verbatim 필드라 그 칸의
    '원문 미기재'는 그 값이 실제로 원문에 없다는 정직한 표기"라는 가정 아래 일부러 검사 대상에서
    뺐다. **그 가정이 반증됐다**: Health Canada 회수 카드 6건이 `업체 | 원문 미기재` 로
    발행됐는데(Apotex Inc.·Servier Canada Inc.·Kao Canada Inc.·Becton Dickinson Canada
    Inc.·Jamp Pharma·BC Cancer), 원문에는 업체명이 분명히 명시돼 있었다. facts 값은 수집기가
    원문 dict 에서 특정 키를 못 찾았을 때 채우는 자리표시자일 뿐 원문을 필드 단위로 대조한
    결과가 아니므로, 코드는 애초에 "원문에 없다"고 단정할 자격이 없다.

    그래서 facts 값이 **그 값 전체로서** 원문/본문 부재 단정 표기(원문 미기재·원문에 없음·
    원문 미상·원문 미표기 등, `_UNVERIFIED_ABSENCE_RE`)이면 발행을 막는다. 값 **안에** 그런
    문구가 섞여 있을 뿐인 경우(예: "관찰 1: 부적격 사유 미기재" — 업체가 실제로 사유를 안
    적었다는 **사실** 서술)는 정상 통과해야 하므로 부분일치가 아니라 값 전체 일치만 잡는다.

    `merged_items`(483 디제스트가 facts 에서 만들어내는 시설 목록)도 함께 본다. 정상 흐름에선
    `_normalize_legacy_absence_labels` 가 접기 **전에** facts 를 고쳐 이 목록이 오염되지 않지만,
    실제로 오염된 채 발행된 전례가 있다("원문 미기재 · 실사 02/13/2026"). 두 장치가 어긋나면
    조용히 새는 자리라 **사후 조건**으로 한 번 더 확인한다.
    """
    errs: list[str] = []
    for c in cards:
        for f in c.get("facts") or []:
            if not isinstance(f, dict):
                continue
            label = f.get("label", "")
            value = f.get("value", "")
            if isinstance(value, str) and _UNVERIFIED_ABSENCE_RE.match(value):
                errs.append(
                    f"카드 {c.get('id')!r}: facts[{label}] 가 원문 부재를 단정 — {value!r}. "
                    f"코드는 원문을 필드 단위로 확인하지 않는다(card_scaffold.VALUE_UNKNOWN 사용)")
        for i, item in enumerate(c.get("merged_items") or []):
            # 목록 항목은 "<업체> · 실사 <일자>" 형태라 앞부분만 떼어 값 전체 일치로 본다.
            head = str(item).split(" · ")[0] if isinstance(item, str) else ""
            if head and _UNVERIFIED_ABSENCE_RE.match(head):
                errs.append(
                    f"카드 {c.get('id')!r}: merged_items[{i}] 가 원문 부재를 단정 — {item!r}. "
                    f"접기 전 facts 교정이 누락됐다(_normalize_legacy_absence_labels)")
    return errs


def _lint_483_observation_ko(cards: list[dict[str, Any]],
                             only_ids: "list[str] | None" = None) -> list[str]:
    """483 관찰 블록의 국문 병기 결손을 조립 단계에서 잡는다(발행 차단 사유 목록 반환).

    정본 규약은 `web/render.validate_483_observations`(배포 fail-closed)다. 여기서는 같은
    규약을 **먼저** 확인만 한다 — 결정론 관찰을 새로 되살린 카드가 번역 없이 조립을 통과하면
    배포 단계에서 브리프 전체가 막히고, 그때는 원인이 조립에서 멀어 진단이 오래 걸린다.

    `only_ids` 를 주면 그 카드들만 본다(운영 기본 = 이번 조립에서 관찰을 새로 만든 카드).
    소급 검사를 하지 않는 이유: 원문·국문 병기는 2026-07-09 에 생긴 요구라, 그 이전 발행분을
    지금 기준으로 재검사하면 손대지도 않은 과거 브리프가 통째로 막힌다.
    """
    errs: list[str] = []
    targets = set(only_ids) if only_ids is not None else None
    for c in cards:
        if targets is not None and str(c.get("id")) not in targets:
            continue
        dd = c.get("deterministic_detail")
        if not (isinstance(dd, dict) and dd.get("type") == "fda_483_observations"):
            continue
        for obs in dd.get("observations") or []:
            num = obs.get("number", "?")
            if not str(obs.get("deficiency_ko") or "").strip():
                errs.append(f"카드 {c.get('id')!r} 관찰 #{num}: deficiency_ko 없음")
            if str(obs.get("detail") or "").strip() and not str(obs.get("detail_ko") or "").strip():
                errs.append(f"카드 {c.get('id')!r} 관찰 #{num}: detail 이 있는데 detail_ko 없음")
    return errs


def _lint_wl_violation_ko(cards: list[dict[str, Any]]) -> list[str]:
    """WL 위반항목 블록의 국문 병기 결손을 조립 단계에서 잡는다(발행 차단 사유 목록 반환).

    [게이트 6, 2026-08-24] `_lint_483_observation_ko`(게이트 4)의 WL 판이다. 다른 점 둘:
      · **무조건 검사**(`only_ids` 스코프 없음) — 483 은 병기 요구(2026-07-09) 이전 발행분이
        미백필 상태라 소급 예외가 필요했지만, WL 은 이 게이트와 함께 과거 발행분 전건
        (06-26~08-24, 14카드 44표제문)을 소급 백필했으므로 예외를 둘 이유가 없다. 예외 스코프는
        곧 사각이다 — 라우틴이 카드 하나를 통째로 빠뜨리면(델타 항목 자체가 없으면) 델타 스코프
        게이트는 침묵한다.
      · 검사 필드가 `statement_ko` 하나다(위반 표제 블록은 statement 단층 구조).
    복구 경로: deep 델타 항목에 `violations_ko: [{number, statement_ko}]` 를 채워 재조립
    (라우틴 재예치 또는 `backfill_wl_violation_ko.py` — 발행본 직접 병합용)."""
    errs: list[str] = []
    for c in cards:
        dd = c.get("deterministic_detail")
        if not (isinstance(dd, dict) and dd.get("type") == "wl_violations"):
            continue
        for v in dd.get("violations") or []:
            if not str(v.get("statement_ko") or "").strip():
                errs.append(f"카드 {c.get('id')!r} 위반 #{v.get('number', '?')}: "
                            f"statement_ko 없음 (WL 위반항목 국문 병기 결손)")
    return errs


def _lint_whopir_ko(cards: list[dict[str, Any]]) -> list[str]:
    """WHOPIR 상세 블록의 국문 병기 결손을 조립 단계에서 잡는다(발행 차단 사유 목록 반환).

    [게이트 7, 2026-08-25] 게이트 6(`_lint_wl_violation_ko`)의 WHOPIR 판 — 무조건 검사
    (과거 발행분 전건 병기 완료 실측·소급 예외 불요). 검사 필드는 상세 구조를 따른다:
    `outcome`↔`outcome_ko` · 섹션 `text`↔`text_ko` · 섹션 `title`↔`title_ko`.
    reliance 인용 행(기관명·일자)은 verbatim 설계라 국문 요구가 없고, 상세 블록이 없는
    링크 카드(구조화 실패의 정직한 degrade)는 대상이 아니다.
    복구 경로: deep 델타 항목에 `ncr_ko: {outcome_ko, s<번호>_ko, s<번호>_title_ko}` 를
    채워 재조립(라우틴 재예치 — `card_scaffold.whopir_translation_input` 이 키 계약의
    단일 정의처)."""
    errs: list[str] = []
    for c in cards:
        dd = c.get("deterministic_detail")
        if not (isinstance(dd, dict) and dd.get("type") == "whopir_report"):
            continue
        cid = c.get("id")
        if str(dd.get("outcome") or "").strip() and not str(dd.get("outcome_ko") or "").strip():
            errs.append(f"카드 {cid!r} outcome: outcome_ko 없음 (WHOPIR 상세 국문 병기 결손)")
        for s in dd.get("sections") or []:
            no = s.get("no", "?")
            if str(s.get("text") or "").strip() and not str(s.get("text_ko") or "").strip():
                errs.append(f"카드 {cid!r} 항목 #{no}: text_ko 없음 (WHOPIR 상세 국문 병기 결손)")
            if str(s.get("title") or "").strip() and not str(s.get("title_ko") or "").strip():
                errs.append(f"카드 {cid!r} 항목 #{no}: title_ko 없음 (WHOPIR 상세 국문 병기 결손)")
    return errs


def _refresh_wl_violations(out: dict[str, Any], deep_deltas: dict[str, Any],
                           report: "AssembleReport") -> None:
    """[2026-07-20] Warning Letter 카드의 **결정론 위반항목 블록을 조립 시점에 원문에서 만든다.**

    `_refresh_483_observations` 와 같은 이유(스캐폴드는 수집 시점 파서로 굳는다)에 더해, WL 은
    한 발 더 나간다 — 결정론 상세층 자체가 2026-07-20 에야 생겼으므로 그 이전 스캐폴드에는
    `deterministic_detail` **키가 아예 없다.** 그래서 이 함수는 갱신뿐 아니라 **신설**도 한다.
    입력(`source_text`)은 deep 델타로 저장소에 커밋돼 있고 파서도 저장소 안에 있으므로
    산출은 재현 가능하다(사람이 아티팩트를 손으로 고치는 경로를 만들지 않는다 — 그 경로가
    2026-07-20 미발행 브리프 유입 사고의 원인이었다).

    안전 규약(하나라도 어긋나면 카드를 그대로 둔다):
      · `card_type == "Warning Letter"` 인 카드만 대상
      · deep 델타에 그 카드의 비어있지 않은 `source_text` 가 있을 때만
      · 추출 결과가 비어있지 않을 때만(형식이 다른 편지 → 블록 없이 발행)
      · 이미 다른 타입의 `deterministic_detail` 이 있으면 건드리지 않는다(덮어쓰기 금지)
    바뀐 카드는 report 에 남긴다 — 조용한 주입 금지.
    """
    import collect_intake as _ci          # 지연 import — 조립 경로가 수집기 로드에 묶이지 않게
    from card_scaffold import wl_violation_row

    for card in out.get("cards", []):
        if card.get("card_type") != "Warning Letter":
            continue
        dd = card.get("deterministic_detail")
        if isinstance(dd, dict) and dd.get("type") != "wl_violations":
            continue                      # 다른 결정론 블록 보유 — 덮어쓰지 않는다
        payload = deep_deltas.get(card.get("id")) or {}
        source_text = payload.get("source_text") if isinstance(payload, dict) else None
        if not (isinstance(source_text, str) and source_text.strip()):
            continue
        fresh = [wl_violation_row(v) for v in _ci.extract_wl_violations_from_text(source_text)]   # 스캐폴드와 같은 행 함수(heading 유지)
        if not fresh:
            continue                      # degrade — 기존 상태 유지
        before = [(v.get("number"), v.get("statement")) for v in (dd or {}).get("violations", [])
                  if isinstance(v, dict)]
        after = [(v["number"], v["statement"]) for v in fresh]
        if before == after:
            continue
        card["deterministic_detail"] = {
            "type": "wl_violations", "count": len(fresh), "violations": fresh,
        }
        report.warnings.append(
            f"[WL] {card.get('id')}: 위반항목 {len(fresh)}건을 원문에서 결정론 추출 "
            f"(조항 {[v['citation'] for v in fresh]}) — 스캐폴드에 {'낡은 블록' if before else '블록 없음'}")


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_style_report(path: str, style: Any) -> None:
    """표현 검사 결과를 발행 PR 본문용 마크다운으로(경고 0이면 숫자 한 줄만)."""
    lines = style.lines() if style is not None else []
    counts = style.counts if style is not None else {}
    head = (f"[style-lint] 맺음 반복 {counts.get('ending_ratio', 0):.0%} · 금지 표현 "
            f"{counts.get('banned', 0)}장 · 용어 표기 {counts.get('terms', 0)}장 (경고만 — 발행 차단 아님)")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(head + "\n")
        for line in lines:
            fh.write(f"- {line}\n")


def main(argv: list[str] | None = None) -> int:
    # 좁은 콘솔 인코딩(Windows cp949 등)에서 출력이 죽지 않게 한다 — cp949 는 한글은
    # 찍어도 em-dash/불릿 같은 글자를 못 찍어 UnicodeEncodeError 로 죽는다. ubuntu CI 는
    # UTF-8 이라 이 결함이 초록으로 숨는다. brief_lint.py 등과 동형.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(
        description="빈슬롯 스캐폴드 + 라우틴 델타 → 발행본(채택분) 조립(순수·결정론).")
    ap.add_argument("--scaffold", required=True,
                    help="§1-B 이미터 스캐폴드 JSON(전 intake 카드·빈 슬롯, grm-web-card/v1)")
    ap.add_argument("--delta", required=True,
                    help="라우틴 델타 JSON({cards:{id:{슬롯}}, tldr:[]})")
    ap.add_argument("--out", required=True,
                    help="발행본 출력 경로(web/data/briefs/brief_web_{date}.json)")
    ap.add_argument("--deep", default=None,
                    help="[선택] 심층분석 델타 JSON 경로 "
                         "({document_id:{deep_analysis,source_text}}). 미지정 시 기존 동작과 완전 동일.")
    ap.add_argument("--style-report", default=None,
                    help="[선택] 표현 검사 결과를 마크다운으로 쓸 경로(발행 PR 본문·요약에 붙인다)")
    args = ap.parse_args(argv)

    scaffold = _load_json(args.scaffold)
    delta = _load_json(args.delta)
    deep_deltas = _load_json(args.deep) if args.deep else None
    try:
        out, report = assemble_publish_brief(scaffold, delta, strict=True, deep_deltas=deep_deltas)
    except (inject_slots.SlotInjectionError, AssembleError) as e:
        print(f"조립 거부:\n{e}", file=sys.stderr)
        return 2

    for w in report.warnings:
        print(f"WARN {w}", file=sys.stderr)
    if args.style_report:
        _write_style_report(args.style_report, report.style)
    _write_json(args.out, out)
    cov = out["brief"]["coverage"]
    deep_merged = sum(1 for c in out["cards"] if c.get("deep_analysis"))
    print(f"조립 완료: 채택 {report.adopted}카드 (스킵 {report.dropped}) → {args.out}")
    print(f"  브리핑 노트 {report.resources}건")
    if args.deep:
        print(f"  deep_analysis: 병합 {deep_merged}카드 (게이트 보류는 위 WARN 참고)")
    print(f"  coverage: 수집 {cov.get('intake_total')} · 카드 {cov['rendered']} · "
          f"Evidence A{cov['evidence']['A']}/B{cov['evidence']['B']}/C{cov['evidence']['C']}")
    print(f"  agencies: {out['brief']['agencies']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
