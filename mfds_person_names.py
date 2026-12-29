"""식약처 글에 든 개인 이름 — 행정처분은 자동으로 가리고, 실사·회수는 사람이 읽을 문서로만 알린다(순수 함수).

행정처분 위반내용에는 '종사자 ○○○', '대표자 ○○○'처럼 식약처가 스스로 이름을 가린 글과 이름이 그대로 남은 글이 섞여 있다.
남은 이름을 같은 표기로 바꾼다. 지적(findings_extractors)과 브리프·심층 분석 입력(card_scaffold)이 이 함수를 함께 쓴다.
원자료(raw_signals)는 바꾸지 않는다 — 공개되지 않고, 고치면 원문 대조가 깨진다.

2026-12-29 실측: 행정처분 237문서에서 이름 6개를 모두 잡고 잘못 잡은 낱말은 없었다. 실사에서는 '책임자 권한을' 같은 꼴
3낱말을 잘못 잡아 실사·회수에는 자동으로 쓰지 않는다. 규칙은 이름 앞의 말(대표자·종사자 …)에 기대므로 앞말이 없는 이름은
놓칠 수 있다. 확실하지 않은 꼴은 바꾸지 않고 `needs_review` 로 넘긴다. 알림에는 문서 번호만 싣는다 — 이름을 로그에 쓰지 않는다.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

MASK = "○○○"
_SURNAME = ("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길"
            "연위표명기반라왕금옥육인맹제모탁국어은편용")
_COMPOUND = r"(?:남궁|황보|제갈|사공|선우|독고|서문)"
_ROLE = (r"(?:대표자|대표이사|대표|종사자|영업사원|직원|사원|공중보건의사|의사|한의사|약사|원장|이사|관리자|책임자|담당자|개설자)")
_AFTER = r"(?=(?:은|는|이|가|을|를|에게|와|과|의)?(?:[\s),.]|$))"
_NAME3_RE = re.compile(_ROLE + r"\s?\(?\s?([" + _SURNAME + r"][가-힣]{2})" + _AFTER)
# 이름일 수도 있는 다른 꼴 — 바꾸지 않고 사람이 읽는다.
_MAYBE_RES = (
    re.compile(_ROLE + r"\s?\(?\s?([" + _SURNAME + r"][가-힣])" + _AFTER),                      # 두 글자 이름
    re.compile(_ROLE + r"\s?\(?\s?(" + _COMPOUND + r"[가-힣]{1,2})" + _AFTER),                 # 두 글자 성
    re.compile(r"(?<![가-힣])([" + _SURNAME + r"][가-힣]{1,2})\s?(?:씨|님)" + _AFTER),
    re.compile(r"(?:성명|이름)\s*:?\s*([" + _SURNAME + r"][가-힣]{2})(?![가-힣])"),
    re.compile(MASK + r"\s*(?:,|·|및)\s*([" + _SURNAME + r"][가-힣]{2})" + _AFTER),              # 가린 이름 뒤에 이어진 말
)
_BEFORE_TITLE_RE = re.compile(r"(?<![가-힣])([" + _SURNAME + r"][가-힣]{2})\s?\(?(?:대표이사|대표자|원장|약사|의사)" + _AFTER)
# 앞말 뒤에 흔히 오는 보통 말 — '대표자 변경을', '종사자 전원이'. 이름일 수 없다고 못 박지 않고 사람에게 넘긴다.
_NOUNS = frozenset(
    "변경 신고 선임 지정 권한 서명 위임 장비 지점 전원 이외 이상 이하 이전 이후 이력 인원 인력 임명 임의 정보 조치 조사 조직 "
    "현장 현황 지시 지침 지도 주의 성명 명단 명의 명령 기록 기준 기관 표시 표기 허가 허위 안전 안내 양성 방문 방법 본인 "
    "제조 도매 수입 위탁 전문 기타 소속 공급 구매 주소 주관 한약 마약 의약 원료 자격 면허 근무 고용 채용 해임 겸직 성분 용도 제출 제품".split())
_PARTICLES = "은는이가을를의에로와과도만"


def _is_plain_word(word: str) -> bool:
    return word[-1] in "을를의에" or (word[:2] in _NOUNS and word[2] in _PARTICLES) or word in ("주성분", "제조소", "제조업", "위탁자")


def mask_admin_text(text: str) -> str:
    """행정처분 글의 개인 이름을 식약처 표기('○○○')로 바꾼다. 같은 글에 같은 이름이 또 나오면 함께 바꾼다."""
    if not isinstance(text, str) or not text:
        return text
    names = {m[1] for m in _NAME3_RE.finditer(text) if not _is_plain_word(m[1])}
    for name in names:
        text = re.sub(r"(?<![가-힣])" + name, MASK, text)
    return text


def mask_admin_raw(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """행정처분 원자료의 글 칸을 가린 **사본**. 바뀐 것이 없으면 받은 것을 그대로 돌려준다."""
    if not raw:
        return raw
    masked = {k: mask_admin_text(raw[k]) for k in ("EXPOSE_CONT", "admin_body_full") if isinstance(raw.get(k), str)}
    return raw if all(raw[k] == v for k, v in masked.items()) else {**raw, **masked}


def needs_review(text: str) -> bool:
    """이름일 수도 있는 말이 남아 사람이 읽어야 하는 글인가. 행정처분은 가린 뒤의 글을 준다."""
    text = str(text or "")
    return (bool(_NAME3_RE.search(text)) or any(r.search(text) for r in _MAYBE_RES)
            or any(b[1][:2] not in _NOUNS for b in _BEFORE_TITLE_RE.finditer(text)))


def review_document_ids(findings: Iterable[dict[str, Any]]) -> list[str]:
    """넣으려는 식약처 지적 가운데 사람이 읽어야 할 문서 번호(중복 없이, 이름은 싣지 않는다)."""
    return sorted({str(f.get("document_id") or "") for f in findings
                   if f.get("source") == "MFDS" and needs_review(str(f.get("finding_text") or ""))} - {""})


# 이번 실행에서 읽어야 할 문서로 알린 번호 — 수집 상태 점검(grm_health)이 읽어 경고 한 줄로 낸다.
_NOTED: set[str] = set()


def note(findings: Iterable[dict[str, Any]]) -> list[str]:
    ids = review_document_ids(findings)
    _NOTED.update(ids)
    return ids


def noted() -> list[str]:
    return sorted(_NOTED)


def reset_noted() -> None:
    _NOTED.clear()
