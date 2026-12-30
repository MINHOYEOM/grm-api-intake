"""회원 기능 알리기 — 첫 화면 배너와 기능 소개 화면(/company/)의 문구.

GRM_MEMBER_COMPANY 가 켜진 빌드에서만 render.py 가 쓴다. 꺼진 빌드에는 배너도 화면도 링크도 없다.
칸 이름은 마이페이지(web/member/member-company.js)의 T(국문, 영문)와 같다 — tests/test_member_intro.py 가 견준다.
지금 되는 것만 적는다. 알림 메일은 켜진 뒤 더한다. signals 는 등록한 회사의 것, cases 는 다른 회사의 것(236)이다.
회사와 제품은 가상이고, 그림마다 '예시 화면'을 붙인다.
"""
from __future__ import annotations

import re
from typing import Any

from markupsafe import Markup, escape

ROUTE = "company/"
HOME_JS = "member-home.js"   # 첫 화면에서만 싣는다. 마이페이지에는 싣지 않는다

_KO: dict[str, Any] = {
    "nav": "회사 등록 기능",
    "page_title": "회사 등록 기능 · GRM",
    "description": "회사를 등록하면 식약처 허가 제품이 모두 나오고, 제품마다 회수·행정처분, GMP 실사, 재평가 제출 기한, 원료 규제를 봅니다. 회원 무료.",
    "example": "예시 화면",
    "banner": {
        "new": "새 기능 · 회원 무료",
        "guest": ["회사를 등록하면 허가 제품별", "회수·처분·기한이 나옵니다."], "guest_btn": "기능 보기",
        "member": ["회사를 등록하면", "허가 제품이 모두 나옵니다."], "member_btn": "회사 등록",
        "line": "허가 제품별 회수·처분·기한", "see": "소식 보기", "me": "마이페이지",
        "product": "예시현탁액", "product_sub": "",
        "rows": [("회수·처분", "함량 부적합 회수", "2026-12-18"), ("제출 기한", "재평가 결과보고서", "2027-03-31"),
                 ("원료 규제", "카보머, USP 수재 삭제", "2026-08-01")],
        "company": "예시제약", "count": "허가 제품 512개",
        "products": [("예시현탁액", "현탁제"), ("예시정 5밀리그램", "정제"), ("예시겔", "겔제")],
    },
    "h1": ["회사를 한 번 등록하면", "허가 제품마다 규제 소식이 모입니다"],
    "cta": "회사 등록",
    "steps": ["회사 이름으로 찾아 등록", "식약처 허가 제품 전체", "제품별 주성분, 첨가제, 허가사항", "회사와 제품에 걸린 시그널"],
    "find": {"title": "회사 등록", "label": "회사 이름", "query": "예시", "button": "등록",
             "rows": [("예시제약", "제품 512개"), ("예시바이오", "제품 9개")]},
    "company": "예시제약", "count": "허가 제품 512개",
    "heads": ["제품", "주성분", "시그널"],
    "products": [("예시현탁액", "현탁제", "예시성분 A", "회수·처분, 제출 기한, 원료 규제"),
                 ("예시정 5밀리그램", "정제", "예시성분 B", "회수·처분, 제출 기한"), ("예시겔", "겔제", "예시성분 C", "원료 규제")],
    "product": "예시현탁액", "product_sub": "현탁제, 전문의약품, 정상",
    "active": ("주성분", [("예시성분 A", "1밀리리터 중 10밀리그램")]),
    "excipients": ("첨가제 4개", [("카보머", "USP 수재 삭제"), ("농글리세린", ""), ("백당", ""), ("정제수", "")]),
    "licence": ("허가사항", [("업체", "예시제약"), ("저장방법", "기밀용기, 실온보관"), ("유효기간", "제조일로부터 36개월"),
                         ("포장단위", "500밀리리터/병"), ("성상", "흰색의 균질한 현탁액"), ("허가일", "2005-04-18")]),
    "signals": [("회수·처분", "2026-12-18", "예시현탁액 회수", "함량 부적합, 제조번호 SB24011", "식약처"),
                ("회수·처분", "2026-12-10", "제조업무정지 1개월", "2027-01-11 ~ 2027-02-10, 예시정 5밀리그램", "식약처"),
                ("회수·처분", "2026-10-22", "마약류 취급업무정지 1개월", "2026-11-09 ~ 2026-12-08", "식약처"),
                ("실사", "2026-11-20", "예시제약 GMP 실사", "제조소 예시제약 1공장, 지적 3건", "식약처"),
                ("제출 기한", "2027-03-31", "재평가 결과보고서", "예시현탁액, 예시정 5밀리그램", "식약처"),
                ("원료 규제", "2026-08-01", "카보머 934·934P·940·941·1342 각조의 USP 수재 삭제", "카보머가 든 제품 2개", "USP")],
    "cases": [("다른 회사 사례", "2026-11-27", "회수 4건, 업체 3곳", "등록한 회사 제품과 주성분·제형이 같은 제품, 최근 12개월, 최근 사유: 용출 부적합", "식약처")],
    "end": "회원가입 뒤 마이페이지에서 등록합니다",
}
_EN: dict[str, Any] = {
    "nav": "Company registration",
    "page_title": "Company registration · GRM",
    "description": "Add a company to list every product it has licensed in Korea, with recalls and actions, GMP inspections, re-evaluation deadlines and ingredient rules for each. Free for members.",
    "example": "Example",
    "banner": {
        "new": "New · Free for members",
        "guest": ["Recalls, actions, deadlines", "by Korean-licensed product"], "guest_btn": "See how",
        "member": ["Add a company to list all", "its Korean-licensed products"], "member_btn": "Add",
        "line": "Korean-licensed products", "see": "View updates", "me": "My page",
        "product": "예시현탁액", "product_sub": "Suspension",
        "rows": [("Recall", "Failed assay", "2026-12-18"), ("Deadline", "Re-evaluation report", "2027-03-31"),
                 ("Ingredient", "Carbomer, USP", "2026-08-01")],
        "company": "예시제약", "count": "512 licensed products",
        "products": [("예시현탁액", "Suspension"), ("예시정 5밀리그램", "Tablet"), ("예시겔", "Gel")],
    },
    "h1": ["Add a company once and follow", "every product it has licensed in Korea"],
    "cta": "Add a company",
    "steps": ["Find the company and add it", "Every product licensed by MFDS", "Active ingredient, excipients and licence details",
              "Signals on the company and its products"],
    "find": {"title": "Add a company with Korean licences", "label": "Company name in Korean", "query": "예시", "button": "Add",
             "rows": [("예시제약", "512 products"), ("예시바이오", "9 products")]},
    "company": "예시제약", "count": "512 products licensed in Korea",
    "heads": ["Product", "Active ingredient", "Signals"],
    "products": [("예시현탁액", "Suspension", "Example A", "Recalls and actions, submission deadline, ingredient rule"),
                 ("예시정 5밀리그램", "Tablet", "Example B", "Recalls and actions, submission deadline"),
                 ("예시겔", "Gel", "Example C", "Ingredient rule")],
    "product": "예시현탁액", "product_sub": "Suspension, prescription, active",
    "active": ("Active ingredient", [("Example A", "10 mg per mL")]),
    "excipients": ("4 excipients", [("Carbomer", "USP omission"), ("Concentrated glycerin", ""), ("Sucrose", ""), ("Purified water", "")]),
    "licence": ("Licence details", [("Company", "예시제약"), ("Storage", "Tight container, room temperature"), ("Shelf life", "36 months"),
                                    ("Pack size", "500 mL bottle"), ("Appearance", "White, homogeneous suspension"), ("Licensed", "2005-04-18")]),
    "signals": [("Recalls and actions", "2026-12-18", "예시현탁액 recall", "Failed assay, lot SB24011", "MFDS"),
                ("Recalls and actions", "2026-12-10", "One-month manufacturing suspension", "2027-01-11 to 2027-02-10, 예시정 5밀리그램", "MFDS"),
                ("Recalls and actions", "2026-10-22", "One-month suspension of narcotics handling", "2026-11-09 to 2026-12-08", "MFDS"),
                ("Inspection", "2026-11-20", "GMP inspection of 예시제약", "Site: 예시제약 1공장, 3 observations", "MFDS"),
                ("Submission deadline", "2027-03-31", "Re-evaluation study report", "예시현탁액, 예시정 5밀리그램", "MFDS"),
                ("Ingredient rule", "2026-08-01", "USP omission of Carbomer 934, 934P, 940, 941 and 1342", "2 products with carbomer", "USP")],
    "cases": [("Cases at other companies", "2026-11-27", "4 recalls, 3 companies",
               "Same active ingredients and form as a product of the added company, past 12 months, latest reason: failed dissolution", "MFDS")],
    "end": "Create an account, then add the company on My page",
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
    plain = {"nav", "page_title", "description"}   # 태그가 들어가면 안 되는 자리
    return {k: v if k in plain else _mark(v) for k, v in _EN.items()}
