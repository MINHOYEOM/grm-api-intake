"""회원 기능 알리기 — 첫 화면 배너와 푸터 '회사 등록' 링크의 문구.

GRM_MEMBER_COMPANY 가 켜진 빌드에서만 render.py 가 쓴다. 꺼진 빌드에는 배너도 링크도 없다.
등록 전에 보는 예시는 등록 화면(/me/)의 '등록 후 조회 항목'(web/member/member-company.js example)에 있다.
옛 소개 화면 /company/ 는 /me/ 로 넘긴다(render.company_redirects).
배너의 칸 이름은 마이페이지의 T(국문, 영문)와 같다 — tests/test_member_intro.py 가 견준다.
지금 되는 것만 적는다. 카보머 날짜는 실제 것이고 제품은 가상이라 '예시'를 붙인다.
"""
from __future__ import annotations

import re
from typing import Any

from markupsafe import Markup, escape

HOME_JS = "member-home.js"   # 첫 화면에서만 싣는다. 마이페이지에는 싣지 않는다

_KO: dict[str, Any] = {
    "nav": "회사 등록",
    "banner": {
        "guest": ["허가 품목별", "회수·처분·기한 조회"], "guest_btn": "회사 등록", "see": "규제 현황 보기", "example": "예시",
        "product": "예시현탁액",
        "rows": [("회수·처분", "함량 부적합 회수", "2026-12-18"), ("기한", "재심사기간 만료", "2027-06-14"),
                 ("고시·가이드라인", "카보머, USP 수재 삭제", "2026-08-01")],
    },
}
_EN: dict[str, Any] = {
    "nav": "Add a company",
    "banner": {
        "guest": ["Recalls and deadlines", "by licensed product"], "guest_btn": "Add a company", "see": "Regulatory status", "example": "Example",
        "product": "예시현탁액",
        "rows": [("Recall", "Failed assay", "2026-12-18"), ("Deadline", "Re-examination ends", "2027-06-14"),
                 ("Notice", "Carbomer, USP", "2026-08-01")],
    },
}
_HANGUL = re.compile(r"[가-힣]+(?:[ \d]+[가-힣]+)*")


def _mark(value: Any) -> Any:
    """영문 화면에 남는 국문 이름(회사·제품)에 lang="ko" 를 붙인다."""
    if isinstance(value, str):
        return Markup(_HANGUL.sub(lambda m: f'<span lang="ko">{m[0]}</span>', str(escape(value))))
    if isinstance(value, dict):
        return {k: _mark(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mark(v) for v in value]
    return value


def view(lang: str) -> dict[str, Any]:
    if lang != "en":
        return _KO
    return _mark(_EN)
