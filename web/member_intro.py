"""회원 기능 알리기 — 첫 화면 배너와 기능 소개 화면(/company/)의 문구.

GRM_MEMBER_COMPANY 가 켜진 빌드에서만 render.py 가 쓴다. 꺼진 빌드에는 배너도 화면도 링크도 없다.
칸 이름은 마이페이지(web/member/member-company.js)의 T(국문, 영문)와 같다 — tests/test_member_intro.py 가 견준다.
지금 되는 것만 적는다. 알림 메일은 켜진 뒤 더한다. signals 는 실무자가 따로 챙기기 어려운 것부터 여덟 줄까지만 둔다.
공고 제목과 날짜(병용금기 2026-12-15, 카보머)는 실제 것이고 회사·제품·성분은 가상이다.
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
    "description": "회사를 등록하면 식약처 허가 품목이 모두 나오고, 회수·행정처분, 수탁사 처분, GMP 실사, 적합판정서 유효기간, 재평가와 재심사 기한, 고시·가이드라인을 봅니다. 회원 무료.",
    "example": "예시 화면",
    "banner": {
        "new": "새 기능 · 회원 무료",
        "guest": ["회사를 등록하면 허가 품목별", "회수·처분·기한이 나옵니다."], "guest_btn": "회사 등록",
        "member": ["회사를 등록하면", "허가 품목이 모두 나옵니다."], "member_btn": "회사 등록",
        "line": "허가 품목별 회수·처분·기한", "see": "규제 현황 보기", "me": "마이페이지",
        "product": "예시현탁액", "product_sub": "",
        "rows": [("회수·처분", "함량 부적합 회수", "2026-12-18"), ("기한", "생물학적동등성시험 결과보고서", "2027-03-31"),
                 ("고시·가이드라인", "카보머, USP 수재 삭제", "2026-08-01")],
        "company": "예시제약", "count": "허가 품목 512개",
        "products": [("예시현탁액", "현탁제"), ("예시정 5밀리그램", "정제"), ("예시겔", "겔제")],
    },
    "h1": ["회사를 한 번 등록하면", "허가 품목마다 규제 정보가 모입니다"],
    "cta": "회사 등록",
    "steps": ["회사 이름으로 찾아 등록", "식약처 허가 품목 전체", "품목별 규제 정보, 성분, 허가사항", "규제 현황"],
    "find": {"title": "회사 등록", "label": "회사 이름", "query": "예시", "button": "등록",
             "rows": [("예시제약", "허가 품목 512개"), ("예시바이오", "허가 품목 9개")]},
    "company": "예시제약", "count": "허가 품목 512개",
    "heads": ["제품명", "주성분", "규제 정보"],
    "products": [("예시현탁액", "현탁제", "예시성분 A", "회수·처분, 기한, 고시·가이드라인"),
                 ("예시정 5밀리그램", "정제", "예시성분 B", "회수·처분, 기한, 고시·가이드라인, EMA·MHRA"),
                 ("예시겔", "겔제", "예시성분 C", "기한, 고시·가이드라인")],
    "product": "예시현탁액", "product_sub": "현탁제, 전문의약품, 정상",
    "hits": ("규제 정보 3건", [("회수·처분", "예시현탁액 회수", "2026-12-18", ""), ("기한", "생물학적동등성시험 결과보고서", "2027-03-31", ""),
                         ("고시·가이드라인", "카보머 934·934P·940·941·1342 각조의 USP 수재 삭제", "2026-08-01", "")]),
    "active": ("주성분", [("예시성분 A", "1밀리리터 중 10밀리그램")]),
    "excipients": ("첨가제 4개", [("카보머", "USP 수재 삭제"), ("농글리세린", ""), ("백당", ""), ("정제수", "")]),
    "licence": ("허가사항", [("업체", "예시제약"), ("저장방법", "기밀용기, 실온보관"), ("유효기간", "제조일로부터 36개월"),
                         ("포장단위", "500밀리리터/병"), ("성상", "흰색의 균질한 현탁액"), ("허가일", "2005-04-18")]),
    "signals": [("회수·처분", "2026-12-22", "수탁사 예시수탁제약(주) 정제 제조업무정지", "2027-01-11 ~ 2027-02-10, 위탁제조 품목 3개", "식약처"),
                ("기한", "2027-02-26", "완제의약품 GMP 적합판정서 유효기간 만료", "제조소 예시제약 1공장", "식약처"),
                ("기한", "2027-03-31", "생물학적동등성시험 결과보고서", "예시현탁액, 예시정 5밀리그램", "식약처"),
                ("기한", "2027-06-14", "재심사기간 만료", "예시겔", "식약처"),
                ("동일 성분 회수", "2026-11-27", "회수 4건, 업체 3곳", "동일 성분·제형, 최근 12개월, 최근 사유: 용출 부적합", "식약처"),
                ("고시·가이드라인", "2026-12-15", "「의약품 병용금기 성분 등의 지정에 관한 규정」 일부개정고시", "해당 성분 예시성분 B", "식약처"),
                ("EMA·MHRA", "2026-12-01", "유럽 EMA 니트로사민 허용량 표에 오른 성분: 예시성분 B", "동일 성분 품목 1개", "EMA"),
                ("회수·처분", "2026-12-18", "예시현탁액 회수", "함량 부적합, 제조번호 SB24011", "식약처")],
    "end": "회원가입 뒤 마이페이지에서 등록합니다",
}
_EN: dict[str, Any] = {
    "nav": "Company registration",
    "page_title": "Company registration · GRM",
    "description": "Add a company to list every product it has licensed in Korea, with recalls and actions, contract manufacturer suspensions, GMP inspections, certificate expiry, re-evaluation and re-examination dates and notices and guidelines. Free for members.",
    "example": "Example",
    "banner": {
        "new": "New · Free for members",
        "guest": ["Recalls, actions, deadlines", "by Korean-licensed product"], "guest_btn": "Add a company",
        "member": ["Add a company to list all", "its Korean-licensed products"], "member_btn": "Add",
        "line": "Korean-licensed products", "see": "View regulatory status", "me": "My page",
        "product": "예시현탁액", "product_sub": "Suspension",
        "rows": [("Recall", "Failed assay", "2026-12-18"), ("Deadline", "Re-evaluation report", "2027-03-31"),
                 ("Notice", "Carbomer, USP", "2026-08-01")],
        "company": "예시제약", "count": "512 licensed products",
        "products": [("예시현탁액", "Suspension"), ("예시정 5밀리그램", "Tablet"), ("예시겔", "Gel")],
    },
    "h1": ["Add a company once and follow", "every product it has licensed in Korea"],
    "cta": "Add a company",
    "steps": ["Find the company and add it", "Every product licensed by MFDS", "Regulatory items, ingredients and licence details by product",
              "Regulatory status"],
    "find": {"title": "Add a company", "label": "Company name in Korean", "query": "예시", "button": "Add",
             "rows": [("예시제약", "512 products"), ("예시바이오", "9 products")]},
    "company": "예시제약", "count": "512 products licensed in Korea",
    "heads": ["Product", "Active ingredient", "Regulatory items"],
    "products": [("예시현탁액", "Suspension", "Example A", "Recalls and administrative actions, deadline, notices and guidelines"),
                 ("예시정 5밀리그램", "Tablet", "Example B", "Recalls and administrative actions, deadline, notices and guidelines, EMA and MHRA"),
                 ("예시겔", "Gel", "Example C", "Deadline, notices and guidelines")],
    "product": "예시현탁액", "product_sub": "Suspension, prescription, active",
    "hits": ("3 regulatory items", [("Recalls and administrative actions", "Recall", "2026-12-18", "예시현탁액 회수"), ("Deadline", "Re-evaluation study report", "2027-03-31", ""),
                           ("Notices and guidelines", "USP omission of Carbomer 934, 934P, 940, 941 and 1342", "2026-08-01", "")]),
    "active": ("Active ingredient", [("Example A", "10 mg per mL")]),
    "excipients": ("4 excipients", [("Carbomer", "USP omission"), ("Concentrated glycerin", ""), ("Sucrose", ""), ("Purified water", "")]),
    "licence": ("Licence details", [("Company", "예시제약"), ("Storage", "Tight container, room temperature"), ("Shelf life", "36 months"),
                                    ("Pack size", "500 mL bottle"), ("Appearance", "White, homogeneous suspension"), ("Licensed", "2005-04-18")]),
    "signals": [("Recalls and administrative actions", "2026-12-22", "Contract manufacturer 예시수탁제약(주): Manufacturing suspended (tablets)",
                 "2027-01-11 to 2027-02-10, 3 products made by this contract manufacturer", "MFDS"),
                ("Deadline", "2027-02-26", "GMP certificate expiry, finished products", "Site: 예시제약 1공장", "MFDS"),
                ("Deadline", "2027-03-31", "Re-evaluation study report", "예시현탁액, 예시정 5밀리그램", "MFDS"),
                ("Deadline", "2027-06-14", "Re-examination period ends", "예시겔", "MFDS"),
                ("Recalls of same-ingredient products", "2026-11-27", "4 recalls, 3 companies",
                 "Same active ingredients and form, past 12 months, latest reason: failed dissolution", "MFDS"),
                ("Notices and guidelines", "2026-12-15", "Ingredient-specific cautions", "「의약품 병용금기 성분 등의 지정에 관한 규정」 일부개정고시", "MFDS"),
                ("EMA and MHRA", "2026-12-01", "Listed in the EMA nitrosamine intake table: Example B", "1 product with the same active ingredient", "EMA"),
                ("Recalls and administrative actions", "2026-12-18", "Recall", "예시현탁액 회수", "MFDS")],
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
