"""MFDS GMP 실태조사 수집기 회귀 — P6(표지 너머 지적/결론 추출).

GMP 실사 결과 PDF 는 [표지 → 제조소 현황 → 실태조사 개요 → 실태조사 결과 →
평가 결과 지적(보완)사항] 순서다. 카드 인용/요약이 표지 보일러플레이트가 아니라
실제 지적/결론을 가리키도록 _extract_deficiency_excerpt 가 결론 섹션부터 잘라낸다.
"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collect_mfds_gmp_inspection as g

# 실제 PDF 본문(평탄화) 형태 — 표지/개요 보일러플레이트 + 평가 결과 지적사항.
_FULL_PRESENT = (
    "- 1 - 의약품 제조소 GMP 정기실태조사(정기실사) 결과 "
    "제조소 현황(Name & full address of the Inspected site) "
    "제조소명: 에이치디엑스(주)(제6공장) 소재지: 전라남도 순천시 순광로 221 "
    "실태조사 개요(Overview of the inspection) 실사 목적: 「약사법」 제38조의3 및 "
    "제69조에 따라 의약품 GMP 준수 여부를 확인·조사 실사 방식: 현장실사 "
    "실사 기간: 2026. 1. 13. ∼ 2026. 1. 15. (3일) "
    "실태조사 결과(Inspection Results) 실사 대상 제형 및 제조방법: "
    "무균-일반제제(방사성의약품)-주사제 완제 "
    "평가 결과 지적(보완)사항(Deficiencies) 품질경영 기타 [별표 1] 제1.2호 "
    "오염관리전략 수립 미흡 보완 완료 시설장비 기타 제2.3호 공기조화장치 정기 점검 미흡"
)
_FULL_NONE = (
    "- 1 - 의약품 제조소 GMP 정기실태조사(정기실사) 결과 제조소 현황 "
    "제조소명: 대상(주) 소재지: 전북특별자치도 군산시 외항1길 208 "
    "실태조사 개요 실사 목적: 「약사법」 제38조의3 실사 기간: 2026. 4. 24. (1일) "
    "실태조사 결과 실사 대상 제형: 비무균-일반제제-정제 원료 "
    "의약품 제조 및 품질관리기준(GMP) 평가 결과 지적(보완)사항(Deficiencies) 없음"
)


class TestDeficiencyExcerpt(unittest.TestCase):
    def test_excerpt_skips_cover_and_starts_at_findings(self):
        ex = g._extract_deficiency_excerpt(_FULL_PRESENT)
        # 표지(제조소명·실사목적·실사기간)는 제외된다.
        self.assertNotIn("제조소명", ex)
        self.assertNotIn("실사 목적", ex)
        self.assertNotIn("실사 기간", ex)
        # 결론 섹션과 실제 지적사항은 포함된다.
        self.assertTrue(ex.startswith("평가 결과 지적(보완)사항(Deficiencies)"))
        self.assertIn("오염관리전략 수립 미흡", ex)

    def test_excerpt_none_case_is_short_conclusion(self):
        ex = g._extract_deficiency_excerpt(_FULL_NONE)
        self.assertNotIn("제조소명", ex)
        self.assertIn("없음", ex)

    def test_excerpt_empty_when_no_marker(self):
        self.assertEqual(g._extract_deficiency_excerpt("표지만 있는 문서"), "")

    def test_excerpt_empty_on_empty_text(self):
        self.assertEqual(g._extract_deficiency_excerpt(""), "")

    def test_excerpt_is_not_truncated(self):
        # 2026-11-10: 저장 단계 절단 제거 — 6000자를 넘어도 전문 보존.
        big = "평가 결과 지적(보완)사항 " + ("가" * 6500)
        self.assertGreater(len(g._extract_deficiency_excerpt(big)), 6500)

    def test_long_attachment_text_and_excerpt_kept_whole_in_body(self):
        att = g._AttachmentParse(status="pdf-ok", text="가" * 13000,
                                 deficiency="present",
                                 deficiency_excerpt="나" * 700)
        body = g._body({"manufacturer": "m"}, att)
        self.assertIn("가" * 13000, body)
        self.assertIn("나" * 700, body)

    def test_pdf_text_not_capped(self):
        import types
        pages = [types.SimpleNamespace(get_text=lambda m: "가" * 20000)]

        class _Doc(list):
            needs_pass = False
            is_encrypted = False
            def __enter__(self): return self
            def __exit__(self, *a): return False
        fake = types.SimpleNamespace(open=lambda **kw: _Doc(pages))
        with mock.patch.dict("sys.modules", {"fitz": fake}):
            text, status = g._extract_pdf_text(b"x")
        self.assertEqual(status, "pdf-ok")
        self.assertEqual(len(text), 20000)

    def test_assess_deficiency_still_present(self):
        # 추출이 판정을 바꾸지 않는다(회귀).
        self.assertEqual(g._assess_deficiency(_FULL_PRESENT), "present")
        self.assertEqual(g._assess_deficiency(_FULL_NONE), "none")

    def test_present_wins_over_incidental_no_deficiency(self):
        """실제 지적 + 부수적 '이상 없음' 공존 → present (A1 수정 검증)."""
        text = (
            "- 1 - 의약품 제조소 GMP 정기실태조사(정기실사) 결과 "
            "제조소 현황(Name & full address of the Inspected site) "
            "제조소명: 테스트제약(주) 소재지: 서울특별시 "
            "실태조사 개요(Overview of the inspection) 실사 목적: 정기 "
            "평가 결과 지적(보완)사항(Deficiencies) "
            "제조 공정 일탈 발견 보완 필요 설비 외관 이상 없음"
        )
        self.assertEqual(g._assess_deficiency(text), "present")

    def test_incidental_no_deficiency_only_stays_none(self):
        """지적 단서 없이 '이상 없음'만 있는 정상 보고서 → none (과교정 방지)."""
        text = (
            "평가 결과 지적(보완)사항(Deficiencies) 없음 "
            "설비 외관 이상 없음"
        )
        self.assertEqual(g._assess_deficiency(text), "none")

    def test_b3_none_then_header_stays_none(self):
        """결론 '없음' 뒤 '제조소 현황' 헤더의 '제조' 오승격 차단 (B3 잠금)."""
        text = (
            "평가 결과 지적(보완)사항(Deficiencies) 없음 "
            "제조소 현황 제조소명: 정상제약(주)"
        )
        self.assertEqual(g._assess_deficiency(text), "none")

    def test_b3_none_then_general_header_stays_none(self):
        """결론 '없음' 뒤 '제조소 일반현황' 헤더 변형도 none 유지 (B3 잠금)."""
        text = (
            "평가 결과 지적(보완)사항(Deficiencies) 없음 "
            "제조소 일반현황 제조소명: 정상제약(주)"
        )
        self.assertEqual(g._assess_deficiency(text), "none")

    def test_b3_header_then_boilerplate_without_verdict_not_present(self):
        """'없음' 앵커조차 없는 정상 보고서: 헤더+보일러플레이트만 → present 금지 (B3).

        '제조소 (일반)현황' 의 '제조' 가 80자 창에 걸리던 오탐과,
        "Deficiencies 존재+'없음' 부재 → present" fallback 오탐을 함께 잠근다.
        판정 근거가 없으므로 unknown(→ manual_review_required)으로 떨어져야 한다.
        """
        cases = [
            "평가 결과 지적(보완)사항(Deficiencies) 제조소 일반현황 표.",
            "목차 1. 제조소 현황 2. 실태조사 개요 "
            "3. 지적(보완)사항(Deficiencies) 4. 제조소 일반현황",
            "지적(보완)사항 다음 페이지: 제조소 현황",
        ]
        for text in cases:
            with self.subTest(text=text[:40]):
                self.assertNotEqual(g._assess_deficiency(text), "present")
                self.assertEqual(g._assess_deficiency(text), "unknown")

    def test_premarket_pass_verdict_is_none_not_unknown(self):
        """★2026-08-02 실측. 수입 **사전 GMP 평가** 보고서는 "지적(보완)사항" 섹션 자체가
        없고 결론이 `❍ 실사 결과: 적합` 한 줄뿐이다. 그 어법을 몰라 7건이 `unknown`
        (판정 불능)으로 적재됐다 — 원문이 "적합"이라고 명시했는데 우리가 "모르겠다"고
        기록한 것이다. 그 결과 카드 본문에서 "지적사항 판정" 줄이 통째로 빠져, 적합
        판정을 받은 실사인데 그 사실을 말하지 않는 카드가 나갔다."""
        text = (
            "- 1 - 의약품 사전 GMP 평가 실태조사 결과 1 제조소 현황 "
            "❍ 제조소명: Baxter Oncology GmbH ❍ 소 재 지: Halle/Westfalen, Germany (독일) "
            "2 실태조사 개요 ❍ 실사 방식: 현지실사 ❍ 실사 기간: 2024. 09. 23. ∼2024. 09. 27. "
            "3 실태조사 결과 ❍ 실사 대상 품목 수입업체 제품명 비고 (주)박스터 케릭스주사 "
            "무균/완제 ❍ 실사 결과: 적합")
        self.assertEqual(g._assess_deficiency(text), "none")
        self.assertEqual(g._extract_deficiency_excerpt(text), "실사 결과: 적합")

    def test_pass_verdict_never_overrides_a_real_deficiency(self):
        """★안전의 핵심. 지적사항이 실재하면 `적합` 문구가 있어도 present 를 유지한다 —
        새 분기를 `_DEFICIENCY_PRESENT_RE` **뒤**에 두어 오늘 unknown 인 문서만 바뀐다."""
        text = ("평가 결과 지적(보완)사항(Deficiencies) 3건 "
                "품질경영 부적합 사항이 확인됨. 실사 결과: 적합 판정 보류")
        self.assertEqual(g._assess_deficiency(text), "present")

    def test_bare_pass_word_is_not_enough(self):
        """★단순 문자열 `적합` 은 쓰지 않는다 — 실측상 '적합'을 포함한 문서 24건 중
        17건이 실제 지적사항을 갖고 있다(부적합·적합성·적합하지 등). `실사 결과` 앵커에
        붙은 형태만 본다."""
        for text in ("제조소는 기준에 적합하게 관리되고 있는지 확인하였다.",
                     "적합성 평가 절차를 검토하였다.",
                     "실사 결과: 부적합",
                     "실사 결과: 불적합"):
            with self.subTest(text=text[:24]):
                self.assertNotEqual(g._assess_deficiency(text), "none")

    def test_pass_anchor_tolerates_colon_and_spacing(self):
        for text in ("❍ 실사 결과: 적합", "실사결과 적합", "실사 결과 ： 적합"):
            with self.subTest(text=text):
                self.assertEqual(g._assess_deficiency(text), "none")

    def test_evaluation_result_pass_is_also_a_verdict(self):
        """★[앵커 확장 2026-08-12] `실사 결과` 는 실제로 **소수 어법**이었다.

        2026-08-02 에 이 앵커를 만들 때 모집단이 7건뿐이라 그게 전부인 줄 알았는데,
        전수 실측(08-12)에서 findings 0건 + assessment≠none 인 사전평가 87건 중
        `실사 결과: 적합` 은 7건뿐이고 **`평가 결과: 적합` 이 42건**이었다. 원문이
        "적합"이라고 명시했는데 우리가 "모르겠다"로 적어 둔 상태가 3개월 남아 있었다.
        """
        for text in ("평가 결과: 적합", "평가결과 : 적합", "❍ 평가 결과 ： 적합"):
            with self.subTest(text=text):
                self.assertEqual(g._assess_deficiency(text), "none")

    def test_evaluation_result_anchor_does_not_touch_periodic_conclusions(self):
        """★안전의 핵심 — `평가 결과` 는 periodic 결론 어법과 **접두어가 같다**.

        `적합` 이 바로 뒤에 붙는 형태만 보므로 사이에 '지적(보완)사항' 이 끼면 매칭되지
        않는다. 전수 실측 검증: 이 앵커는 findings 를 가진 251건(present 146 +
        unknown 105) 중 **0건**을 잡고 `평가 결과: 부적합` 형태도 0건이다.
        """
        periodic = ("평가 결과: 지적(보완)사항 있음 - 지적(보완)사항 분류 : 중요 3건, 기타 20건 "
                    "분야 구분 근거 법령 지적(보완)사항 요약 품질경영 중요 [별표 1] 제3.2호")
        self.assertEqual(g._assess_deficiency(periodic), "present")
        for text in ("평가 결과: 부적합", "평가 결과: 불적합", "적합성 평가 결과를 검토하였다"):
            with self.subTest(text=text):
                self.assertNotEqual(g._assess_deficiency(text), "none")

    def test_widened_present_is_a_superset_never_a_downgrade(self):
        """★회귀 불가능성을 **성질**로 잠근다 — 넓힌 present 는 옛 패턴의 상위집합이다.

        옛 `지적\\s*\\(?보완\\)?\\s*사항` 에 걸리던 문자열은 새 패턴에도 반드시 걸린다
        (`보완` 그룹 전체가 선택이 됐을 뿐). present 는 pass 앵커보다 **먼저** 판정되고
        none 은 그보다 더 먼저이므로, `present → unknown` 강등은 구조적으로 불가능하다.
        """
        import re as _re
        old = _re.compile(r"지적\s*\(?보완\)?\s*사항\s*(?:\(Deficiencies\))?")
        new = _re.compile(r"지적\s*(?:\(?\s*보완\s*\)?)?\s*사항\s*(?:\(Deficiencies\))?")
        for text in ("지적(보완)사항", "지적 (보완) 사항", "지적보완사항",
                     "지적(보완)사항(Deficiencies)", "지적 (보완)사항 있음"):
            with self.subTest(text=text):
                self.assertTrue(old.search(text))
                self.assertTrue(new.search(text), "넓힌 패턴이 옛 매칭을 잃었다(강등 위험)")
        # 판정 순서도 함께 고정 — present 가 pass 앵커보다 먼저다.
        both = "평가 결과: 적합 그리고 지적(보완)사항 2건"
        self.assertEqual(g._assess_deficiency(both), "present")

    def test_pass_anchor_tolerates_broken_bullet_glyph(self):
        """★실측 43건이 `실사 涫 결과적합` — 글머리표(❍)가 깨진 글리프로 남아 앵커를 갈랐다.

        비한글·비영숫자 3자까지만 건너뛴다. `결과 적합` 만으로 느슨하게 잡으면 2026-08-02
        에 금지한 '단순 적합' 함정으로 되돌아간다. 전수 실측: 관대형도 findings 보유
        251건 중 0건이고 회수는 58→96(/128).
        """
        for text in ("비무균/DMF 실사 涫 결과적합",
                     "무균완제 / 실사 涫 결과적합",
                     "❍ 실사 ○ 결과: 적합"):
            with self.subTest(text=text):
                self.assertEqual(g._assess_deficiency(text), "none")

    def test_conditional_pass_with_deficiencies_is_present_not_none(self):
        """★`보완적합` = 조건부 적합(지적 있음) — 통과로 읽으면 지적사항을 잃는다.

        실측: `평가결과 : 보완적합 - 지적사항 분류 : 기타 1건`. 종전엔
        ①`_INSPECTION_PASS_RE` 가 못 잡고(정상) ②`_DEFICIENCY_PRESENT_RE` 도 `보완` 을
        필수로 요구해 "지적사항"(보완 없는 표기)을 못 잡아 **unknown** 이었다.
        """
        text = ("○의약품 제조 및 품질관리 기준(GMP) 실시상황 평가결과 : 보완적합 "
                "- 지적사항 분류 : 기타 1건 분야 구분 근거법령")
        self.assertEqual(g._assess_deficiency(text), "present")
        # 앵커가 `보완적합` 을 통과로 읽지 않는다(`(?<![부불완])`).
        self.assertIsNone(g._INSPECTION_PASS_RE.search("평가결과 : 보완적합"))

    def test_evaluation_result_excerpt_does_not_shift_periodic_documents(self):
        # excerpt 앵커도 **맨 뒤**라 periodic 문서는 1번 앵커가 먼저 잡는다(기존 값 불변).
        periodic = "평가 결과: 지적(보완)사항 있음 - 분류 : 중요 1건"
        self.assertTrue(g._extract_deficiency_excerpt(periodic).startswith("평가 결과: 지적"))
        self.assertEqual(g._extract_deficiency_excerpt("2 실태조사 개요 평가 결과: 적합"),
                         "평가 결과: 적합")

    def test_c4_encrypted_pdf_labeled_pdf_encrypted(self):
        """암호화 PDF → 'pdf-encrypted' 진단 (scan-no-text/parse-fail 오라벨 정정, C4).

        fitz(PyMuPDF) 를 sys.modules 스텁으로 대체 — 무의존·무파일.
        """
        import sys as _sys

        class _FakeDoc:
            def __init__(self, needs_pass, is_encrypted):
                self.needs_pass = needs_pass
                self.is_encrypted = is_encrypted

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def __iter__(self):                      # 잠긴 문서는 page 순회 안 됨
                raise AssertionError("encrypted doc must not be iterated")

        class _FakeFitz:
            def __init__(self, doc):
                self._doc = doc

            def open(self, **kwargs):
                return self._doc

        saved = _sys.modules.get("fitz")
        try:
            for needs_pass, is_enc in ((True, True), (True, False), (False, True)):
                with self.subTest(needs_pass=needs_pass, is_encrypted=is_enc):
                    _sys.modules["fitz"] = _FakeFitz(_FakeDoc(needs_pass, is_enc))
                    text, status = g._extract_pdf_text(b"%PDF-1.7 fake")
                    self.assertEqual(text, "")
                    self.assertEqual(status, "pdf-encrypted")
        finally:
            if saved is not None:
                _sys.modules["fitz"] = saved
            else:
                _sys.modules.pop("fitz", None)

    def test_b3_real_findings_with_verdict_stay_present(self):
        """실제 지적(판정어 동반)은 형태별로 present 유지 (B3 과교정 방지)."""
        cases = [
            # 분류 명사 + 판정어(미흡)
            "평가 결과 지적(보완)사항(Deficiencies) 품질경영 기타 [별표 1] "
            "제1.2호 오염관리전략 수립 미흡",
            # '제조' 비-제조소 형태 + 판정어(일탈)
            "평가 결과 지적(보완)사항(Deficiencies) 제조 공정 일탈 발견 보완 필요",
            # 명시적 '있음'
            "지적(보완)사항 있음",
            # 건수 직접 표기
            "지적(보완)사항(Deficiencies) 총 3건",
            # 분류 명사 + N건
            "지적(보완)사항 허가관리 변경허가 미신청 1건",
        ]
        for text in cases:
            with self.subTest(text=text[:40]):
                self.assertEqual(g._assess_deficiency(text), "present")


# ── [상세보기 결정론 승격 2026-07-02 · spec §16] 지적 표 결정론 추출 회귀 ──────────
def _has_fitz() -> bool:
    try:
        import fitz  # noqa: F401
        return True
    except ImportError:
        return False


def _build_pdf(title: str, table_rows=None, extra_text: str = "",
               redact_cells=()) -> bytes:
    """지적 표 회귀용 합성 PDF. 내장 CJK 폰트 'korea' 사용 — 외부 폰트 불요·CI 이식성.

    table_rows=None → 표 없는 문서(사전평가/적합). 리스트면 5컬럼 ruled 표를 그린다
    (find_tables 는 벡터 선 격자를 결정론으로 인식 — 실측 PDF 와 동형 구조).

    redact_cells = [(데이터행 인덱스, 컬럼 인덱스), …] — 그 칸에 **검은 가림막**을 덧그린다.
    ★핵심: 글자를 지우지 않는다. 실측 문서와 같은 구조로 **살아 있는 텍스트 위에** 채워진
    사각형을 얹을 뿐이라, 가드가 없으면 `get_text()` 가 막대 아래 글자를 그대로 돌려준다
    (그 사실 자체를 `test_defect_reintroduced_leaks_hidden_text` 가 못박는다).
    ★막대는 칸 경계에 **정확히** 맞춰 그린다 — 칸 안쪽에 그리면 그 네 변이 새 격자선으로
    보여 find_tables 가 열/행을 더 쪼갤 수 있고, 그러면 픽스처가 가드가 아니라 표 검출을
    시험하게 된다.
    """
    import fitz
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    kw = dict(fontname="korea")
    page.insert_text((50, 50), title, fontsize=11, **kw)
    if extra_text:
        page.insert_text((50, 78), extra_text, fontsize=10, **kw)
    if table_rows:
        header = ["분야", "구분", "근거 법령", "지적(보완)사항 요약", "비고"]
        cols_x = [40, 100, 150, 275, 470, 555]
        rows_y = [110 + 34 * i for i in range(len(table_rows) + 2)]
        for x in cols_x:
            page.draw_line((x, rows_y[0]), (x, rows_y[-1]))
        for y in rows_y:
            page.draw_line((cols_x[0], y), (cols_x[-1], y))
        for r, row in enumerate([header] + table_rows):
            for c, cell in enumerate(row):
                page.insert_text((cols_x[c] + 2, rows_y[r] + 18), cell, fontsize=7, **kw)
        for data_row, col in redact_cells:
            r = data_row + 1                       # 0 = 헤더행
            page.draw_rect(
                fitz.Rect(cols_x[col], rows_y[r], cols_x[col + 1], rows_y[r + 1]),
                color=(0, 0, 0), fill=(0, 0, 0),
            )
    return doc.tobytes()


class _FlagCtx:
    """ENABLE_GMP_DEFICIENCY_TABLE 를 임시로 설정/복원(테스트 격리)."""
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        import os
        self._saved = os.environ.get("ENABLE_GMP_DEFICIENCY_TABLE")
        if self.value is None:
            os.environ.pop("ENABLE_GMP_DEFICIENCY_TABLE", None)
        else:
            os.environ["ENABLE_GMP_DEFICIENCY_TABLE"] = self.value
        return self

    def __exit__(self, *exc):
        import os
        if self._saved is None:
            os.environ.pop("ENABLE_GMP_DEFICIENCY_TABLE", None)
        else:
            os.environ["ENABLE_GMP_DEFICIENCY_TABLE"] = self._saved
        return False


class TestInspectionTypeDetection(unittest.TestCase):
    def test_periodic(self):
        self.assertEqual(
            g._detect_inspection_type("의약품 제조소 GMP 정기실태조사(정기실사) 결과"),
            "periodic")

    def test_pre_market(self):
        self.assertEqual(
            g._detect_inspection_type("의약품 사전 GMP 평가 실태조사 결과 실사 결과: 적합"),
            "pre_market")

    def test_unknown(self):
        self.assertEqual(g._detect_inspection_type("무관한 공지문"), "unknown")
        self.assertEqual(g._detect_inspection_type(""), "unknown")

    def test_pre_market_wins_when_both_present(self):
        # 사전평가 문서에 '정기실태조사' 참조가 섞여도 pre_market(표 미추출=안전 쪽).
        self.assertEqual(
            g._detect_inspection_type("사전 GMP 평가 결과 — 정기실태조사 규정 준용"),
            "pre_market")

    def test_overseas_onsite_inspection_is_periodic(self):
        """★해외 제조소 현지실사 결과서도 국내 정기실사와 **같은 지적 표**를 싣는다.

        2026-08-05 전량 실측(626문서)에서 발견: 이 표제가 두 정규식 어디에도 안 걸려
        unknown 으로 떨어졌고, 표 추출이 **시도조차 안 된 채** skipped-type 으로 넘어갔다.
        게시판 626문서 중 398건(64%)이 skipped-type 이었고, 그중 지적이 있어야 할
        102문서가 findings 66건뿐(36문서는 0건). 표본을 열어 보니 지적 표는 전부 있었다 —
        파서가 아니라 유형 게이트가 원인이었다.
        """
        for title in (
            "의약품 해외 제조소 현지실사 결과",
            "[붙임] 의약품 해외제조소 현지실사 결과",
            "의약품 해외 제조소 현지실사(비대면 실사) 결과",
            "의약품 해외제조소 실태조사(실사) 결과",
        ):
            with self.subTest(title=title):
                self.assertEqual(g._detect_inspection_type(title), "periodic")

    def test_overseas_pre_market_still_wins(self):
        # 해외 제조소라도 사전평가 표지가 있으면 pre_market(표 없음) — 안전 쪽 유지.
        self.assertEqual(
            g._detect_inspection_type("의약품 해외 제조소 사전 GMP 평가 결과"),
            "pre_market")


class TestNormalizeDeficiencyTable(unittest.TestCase):
    _HEADER = ["분야", "구분", "근거 법령", "지적(보완)사항 요약", "비고"]

    def test_maps_columns_by_header_token(self):
        rows = [self._HEADER,
                ["시설장비", "기타", "[별표1] 2.1호", "교차오염 방지", "이행 인정"]]
        self.assertEqual(g._normalize_deficiency_table(rows), [{
            "area": "시설장비", "severity": "기타", "legal_basis": "[별표1] 2.1호",
            "summary": "교차오염 방지", "followup": "이행 인정"}])

    def test_skips_rows_without_legal_or_summary(self):
        rows = [self._HEADER,
                ["", "", "", "", ""],                     # 빈행
                ["구분줄", "", "", "", "비고만"],           # 근거·지적 없음 → 주석/구분줄 제외
                ["제조", "중요", "[별표1] 6호", "밸리데이션", "행정처분"]]
        out = g._normalize_deficiency_table(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["area"], "제조")

    def test_returns_empty_without_deficiency_header(self):
        # 제조소 현황 표(분야/근거/지적 헤더 부재) → 지적 표 아님 → [].
        rows = [["구분", "내용"], ["제조소명", "테스트제약"]]
        self.assertEqual(g._normalize_deficiency_table(rows), [])

    def test_cleans_newlines_and_whitespace(self):
        rows = [self._HEADER,
                ["제조", "기타", "[별표1]\n6.1호", "밸리데이션\n 실시  할 것", "이행"]]
        out = g._normalize_deficiency_table(rows)
        self.assertEqual(out[0]["legal_basis"], "[별표1] 6.1호")
        self.assertEqual(out[0]["summary"], "밸리데이션 실시 할 것")

    def test_handles_none_cells(self):
        rows = [self._HEADER, ["제조", None, "[별표1] 6호", None, None]]
        self.assertEqual(g._normalize_deficiency_table(rows), [{
            "area": "제조", "severity": "", "legal_basis": "[별표1] 6호",
            "summary": "", "followup": ""}])

    def test_repeated_header_row_skipped(self):
        rows = [self._HEADER, self._HEADER,
                ["제조", "기타", "[별표1] 6호", "밸리데이션", "이행"]]
        self.assertEqual(len(g._normalize_deficiency_table(rows)), 1)

    def test_empty_input(self):
        self.assertEqual(g._normalize_deficiency_table([]), [])


@unittest.skipUnless(_has_fitz(), "PyMuPDF(fitz) 필요")
class TestExtractDeficiencyTablePDF(unittest.TestCase):
    def test_extracts_rows_from_ruled_table(self):
        data = _build_pdf(
            "의약품 제조소 GMP 정기실태조사(정기실사) 결과",
            [["시설장비", "기타", "[별표1] 2.1호", "교차오염 방지 시설", "이행 인정"],
             ["제조", "중요", "[별표1] 6.1호", "밸리데이션 실시", "행정처분 예정"]])
        rows = g._extract_deficiency_table(data)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["area"], "시설장비")
        self.assertEqual(rows[0]["legal_basis"], "[별표1] 2.1호")
        self.assertEqual(rows[1]["severity"], "중요")
        self.assertEqual(rows[1]["followup"], "행정처분 예정")

    def test_deterministic_same_bytes_same_rows(self):
        data = _build_pdf("정기실태조사",
                          [["제조", "기타", "[별표1] 6호", "밸리데이션", "이행"]])
        self.assertEqual(g._extract_deficiency_table(data),
                         g._extract_deficiency_table(data))

    def test_no_table_returns_empty(self):
        data = _build_pdf("의약품 사전 GMP 평가 실태조사 결과", None,
                          extra_text="실사 결과: 적합")
        self.assertEqual(g._extract_deficiency_table(data), [])


@unittest.skipUnless(_has_fitz(), "PyMuPDF(fitz) 필요")
class TestParseDeficiencyTableGate(unittest.TestCase):
    _PERIODIC_TITLE = "의약품 제조소 GMP 정기실태조사(정기실사) 결과"
    _ROWS = [["제조", "중요", "[별표1] 6호", "밸리데이션 실시", "행정처분 예정"]]

    def test_flag_off_no_extraction(self):
        data = _build_pdf(self._PERIODIC_TITLE, self._ROWS)
        with _FlagCtx(None):
            self.assertEqual(
                g._parse_deficiency_table(data, "pdf", self._PERIODIC_TITLE,
                                          "present", "doc1"),
                ([], ""))

    def test_enabled_periodic_extracts(self):
        data = _build_pdf(self._PERIODIC_TITLE, self._ROWS)
        with _FlagCtx("true"):
            rows, status = g._parse_deficiency_table(
                data, "pdf", self._PERIODIC_TITLE, "present", "doc1")
        self.assertEqual(status, "extracted")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["area"], "제조")

    def test_enabled_pre_market_skipped(self):
        data = _build_pdf(self._PERIODIC_TITLE, self._ROWS)  # 데이터 무관 — 유형이 우선
        with _FlagCtx("true"):
            rows, status = g._parse_deficiency_table(
                data, "pdf", "의약품 사전 GMP 평가 실태조사 결과 적합", "none", "doc2")
        self.assertEqual((rows, status), ([], "skipped-type"))

    def test_pdf_page_count_is_recorded(self):
        """★[얇은 텍스트층 관측 2026-08-12] `pdf-ok` 는 "본문을 다 읽었다"가 아니다.

        `scan-no-text` 는 **완전히 빈** 경우만 잡아서, 본문이 스캔 이미지이고 텍스트층엔
        표지 몇 줄만 있는 PDF 도 `pdf-ok` 로 통과한다(실측 08-12: findings 0건인 128건이
        전부 `pdf-ok`·평균 517자, 정상군은 1,051~1,248자). 문서당 밀도를 사후에 재려면
        페이지 수가 필요한데 여태 기록하지 않았다. **판정은 아직 바꾸지 않는다** —
        임계를 실측 없이 세우면 멀쩡한 글자를 덮어쓰는 쪽으로 틀린다.
        """
        data = _build_pdf(self._PERIODIC_TITLE, self._ROWS)
        text, status = g._extract_pdf_text(data)
        self.assertEqual(status, "pdf-ok")               # 동작 무변경
        self.assertTrue(text)
        self.assertGreaterEqual(g._pdf_page_count(data), 1)   # 재료는 남는다

    def test_pdf_page_count_never_raises(self):
        # 관측 실패가 수집 실패가 되면 안 된다 — 손상 입력은 0 을 돌려준다.
        self.assertEqual(g._pdf_page_count(b"not a pdf"), 0)
        self.assertEqual(g._pdf_page_count(b""), 0)

    def test_shared_pdf_engine_still_returns_two_tuple(self):
        """★회귀 가드: `_extract_pdf_text` 는 483·WHO 가 공유하는 엔진이다.

        반환값을 3-튜플로 바꾸면 `collect_fda_483`(2곳)·`collect_who`(3곳)가 런타임에
        깨지는데, 그 테스트들은 이 함수를 스텁으로 갈아끼워 **CI 는 초록인 채 프로덕션만
        죽는다**. 페이지 수는 별도 `_pdf_page_count` 로 뽑는다.
        """
        import inspect as _inspect
        sig = str(_inspect.signature(g._extract_pdf_text))
        self.assertIn("tuple[str, str]", sig)
        self.assertNotIn("tuple[str, str, int]", sig)

    def test_unknown_title_is_attempted_not_skipped(self):
        """★[기본값 반전 2026-08-12] 표제를 몰라도 표 추출을 **시도**한다.

        실측(08-12): 국내 "의약품 제조소 실태조사 결과"(제목에 '정기'가 없는 형태) 8건이
        `unknown` 으로 떨어져 `skipped-type` 으로 넘어갔다 — 08-05 에 해외 현지실사 3종을
        손으로 덧붙여 고친 그 손목록이 **열흘 만에 또 낡은** 것이다. 목록을 늘리는 대신
        pre_market 만 차단하도록 기본을 뒤집었다.
        """
        title = "- 1 - 의약품 제조소 실태조사 결과 1 제조소 현황 ❍ 제조소명: 주식회사큐러블"
        self.assertEqual(g._detect_inspection_type(title), "unknown")   # 표제는 여전히 미상
        data = _build_pdf(title, self._ROWS)
        with _FlagCtx("true"):
            rows, status = g._parse_deficiency_table(data, "pdf", title, "present", "doc-unk")
        self.assertEqual(status, "extracted")       # 종전엔 ([], "skipped-type") 이었다
        self.assertEqual(len(rows), 1)

    def test_unknown_title_without_table_degrades_quietly(self):
        # 반전의 안전성: 표가 없으면 종전과 똑같이 조용히 요약카드로 강등된다(오탐 없음).
        title = "무관한 공지문"
        data = _build_pdf(title, None)
        with _FlagCtx("true"):
            rows, status = g._parse_deficiency_table(data, "pdf", title, "none", "doc-unk2")
        self.assertEqual((rows, status), ([], "empty"))

    def test_gate_degraded_when_present_but_no_table(self):
        # periodic·지적사항 present 인데 표가 안 잡히면 조용히 강등(요약카드 유지) + gate-degraded.
        data = _build_pdf(self._PERIODIC_TITLE, None)  # 표 없음
        with _FlagCtx("true"):
            rows, status = g._parse_deficiency_table(
                data, "pdf", self._PERIODIC_TITLE, "present", "doc3")
        self.assertEqual((rows, status), ([], "gate-degraded"))

    def test_empty_when_none_and_no_table(self):
        # '지적사항 없음'(none)은 표 없음이 정상 → empty(경고 없음).
        data = _build_pdf(self._PERIODIC_TITLE, None)
        with _FlagCtx("true"):
            self.assertEqual(
                g._parse_deficiency_table(data, "pdf", self._PERIODIC_TITLE,
                                          "none", "doc4"),
                ([], "empty"))

    def test_unsupported_format_or_empty_text_no_extraction(self):
        """비지원 포맷·본문 없음 → 추출 시도 자체를 안 한다.

        ★2026-08-27 정정 — 종전엔 이 예시가 `hwpx` 였다. hwpx 는 표가 명시 마크업이라
        추출 경로가 신설되면서 **지원 포맷이 됐다**(`_DEFICIENCY_TABLE_FORMATS`).
        읽을 경로가 없는 구형 바이너리 `hwp-ole` 로 예시를 옮긴다."""
        with _FlagCtx("true"):
            self.assertEqual(
                g._parse_deficiency_table(b"", "hwp-ole", "정기실태조사", "present", "d"),
                ([], ""))
            self.assertEqual(
                g._parse_deficiency_table(b"%PDF", "pdf", "", "present", "d"),
                ([], ""))

    def test_unknown_and_no_table_is_unreadable(self):
        data = _build_pdf(self._PERIODIC_TITLE, None)  # 표 없음
        captured: list[tuple[str, str]] = []
        with _FlagCtx("true"), mock.patch.object(
                g, "log", side_effect=lambda lvl, msg: captured.append((lvl, msg))):
            rows, status = g._parse_deficiency_table(
                data, "pdf", self._PERIODIC_TITLE, "unknown", "doc-unk-warn")
        self.assertEqual((rows, status), ([], "unreadable"))
        self.assertTrue(
            any(lvl == "WARN" and "판독 불명" in msg and "doc-unk-warn" in msg
                for lvl, msg in captured))

    def test_item_preserves_unreadable_status_for_source_review(self):
        data = _hwpx_bytes([[["제조소명", "테스트제약"]]])
        raw = {"doc_id": "doc-review", "manufacturer": "테스트제약",
               "registered_date": "2026-11-20"}
        with _FlagCtx("true"), mock.patch.object(g, "_get_bytes", return_value=data), \
             mock.patch.object(g, "ATTACHMENT_REQUEST_DELAY_SECONDS", 0):
            item = g._to_item(raw, "")

        self.assertIsNotNone(item)
        payload = item.raw_payload
        self.assertEqual(payload["attachment_parse_status"], "hwpx-ok")
        self.assertEqual(payload["attachment_deficiency_assessment"], "unknown")
        self.assertEqual(payload["gmp_deficiency_table_status"], "unreadable")
        self.assertNotIn("gmp_deficiencies", payload)
        self.assertTrue(payload["manual_review_required"])
        self.assertIn("결함표 판독 불명", item.body)
        self.assertEqual(item.signal_tier, "Tier 2")

    def test_no_warn_when_none_and_no_table(self):
        # 비발화 대조군: '지적사항 없음'(none) + 표 없음은 정상 — 경고가 없어야 한다.
        data = _build_pdf(self._PERIODIC_TITLE, None)
        captured: list[tuple[str, str]] = []
        with _FlagCtx("true"), mock.patch.object(
                g, "log", side_effect=lambda lvl, msg: captured.append((lvl, msg))):
            rows, status = g._parse_deficiency_table(
                data, "pdf", self._PERIODIC_TITLE, "none", "doc-none-quiet")
        self.assertEqual((rows, status), ([], "empty"))
        self.assertEqual([c for c in captured if c[0] == "WARN"], [])

    def test_extracted_with_unknown_assess_stays_quiet(self):
        # 비발화 대조군 2: unknown 이어도 표가 잡히면 정상 추출 — 경고가 없어야 한다.
        data = _build_pdf(self._PERIODIC_TITLE, self._ROWS)
        captured: list[tuple[str, str]] = []
        with _FlagCtx("true"), mock.patch.object(
                g, "log", side_effect=lambda lvl, msg: captured.append((lvl, msg))):
            rows, status = g._parse_deficiency_table(
                data, "pdf", self._PERIODIC_TITLE, "unknown", "doc-unk-ok")
        self.assertEqual(status, "extracted")
        self.assertEqual(len(rows), 1)
        self.assertEqual([c for c in captured if c[0] == "WARN"], [])


class TestDeficiencyTableHealthTally(unittest.TestCase):
    """지적 표 판독 상태의 health 카운터와 경고를 확인한다."""

    @staticmethod
    def _item(status: str, assess: str, firm: str = "테스트제약") -> SimpleNamespace:
        return SimpleNamespace(
            raw_payload={"gmp_deficiency_table_status": status,
                         "attachment_deficiency_assessment": assess},
            firm=firm)

    @staticmethod
    def _fresh() -> dict:
        return {"enabled": True, "attempted": 0, "extracted": 0, "failed": 0, "warnings": []}

    def test_empty_unknown_records_observation(self):
        h = self._fresh()
        g._tally_deficiency_table_health(h, self._item("empty", "unknown"))
        self.assertEqual(h["attempted"], 1)     # 카운터는 종전 그대로
        self.assertEqual(h["failed"], 0)
        self.assertEqual(h["warnings"], ["empty-unknown: 테스트제약"])

    def test_unreadable_records_source_review_warning(self):
        h = self._fresh()
        g._tally_deficiency_table_health(h, self._item("unreadable", "unknown"))
        self.assertEqual(h["attempted"], 1)
        self.assertEqual(h["extracted"], 0)
        self.assertEqual(h["failed"], 0)
        self.assertEqual(h["warnings"], ["unreadable: 테스트제약"])

    def test_empty_none_stays_silent(self):
        # 비발화: '지적사항 없음' + 표 없음은 정상이라 관측 항목도 없다.
        h = self._fresh()
        g._tally_deficiency_table_health(h, self._item("empty", "none"))
        self.assertEqual(h["attempted"], 1)
        self.assertEqual(h["warnings"], [])

    def test_gate_degraded_path_unchanged(self):
        # 기존 present 경로 회귀 가드: failed 카운트·경고 형식 종전 그대로.
        h = self._fresh()
        g._tally_deficiency_table_health(h, self._item("gate-degraded", "present"))
        self.assertEqual(h["attempted"], 1)
        self.assertEqual(h["failed"], 1)
        self.assertEqual(h["warnings"], ["gate-degraded: 테스트제약"])


class TestAnchorColonForm(unittest.TestCase):
    def test_colon_form_now_matched(self):
        # 실문 콜론형("평가 결과: 지적(보완)사항") — 종전 1번 앵커 MISS → 콜론 허용 수정 검증.
        text = ("- 1 - GMP 정기실태조사 결과 제조소명: 콜론제약 실사 목적: 정기 "
                "평가 결과: 지적(보완)사항 품질경영 기타 오염관리 미흡")
        ex = g._extract_deficiency_excerpt(text)
        self.assertTrue(ex.startswith("평가 결과: 지적(보완)사항"))
        self.assertNotIn("제조소명", ex)


def _hwpx_bytes(tables):
    """hp:tbl/hp:tr/hp:tc 마크업을 가진 최소 HWPX(zip) 생성 — 바이너리 픽스처 불요."""
    import io as _io
    import zipfile as _zip
    ns = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
    body = []
    for rows in tables:
        trs = []
        for row in rows:
            tcs = "".join(
                f"<hp:tc><hp:subList><hp:p><hp:run><hp:t>{c}</hp:t>"
                f"</hp:run></hp:p></hp:subList></hp:tc>" for c in row)
            trs.append(f"<hp:tr>{tcs}</hp:tr>")
        body.append(f"<hp:tbl>{''.join(trs)}</hp:tbl>")
    xml = f"<?xml version='1.0' encoding='UTF-8'?><hp:sec {ns}>{''.join(body)}</hp:sec>"
    buf = _io.BytesIO()
    with _zip.ZipFile(buf, "w") as zf:
        zf.writestr("Contents/section0.xml", xml.encode("utf-8"))
    return buf.getvalue()


class TestHwpxDeficiencyTable(unittest.TestCase):
    """HWPX 지적 표 추출 — PDF 와 달리 표가 **명시 마크업**이라 추정이 필요 없다.

    실측 계기: hwpx 16건은 게이트가 `file_format == "pdf"` 라 표 추출이 시도조차 되지 않아
    `gmp_deficiency_table_status` 가 통째로 비어 있었다(본문 텍스트는 이미 뽑고 있었다).
    전건 실측(2026-08-27): 지적 present 7건 → 23행 · none 6건 → 0행(오탐 0)."""

    HEADER = ["분야", "구분", "근거 법령", "지적(보완)사항 요약", "비고"]

    def test_extracts_rows_from_markup(self):
        data = _hwpx_bytes([[
            self.HEADER,
            ["제조", "기타", "[별표 1의2] 제6.4호", "제조기록서를 작업과 동시에 작성하지 않았음",
             "보완완료"],
            ["시험실", "기타", "[별표 1의2] 제11.1호", "품질관리기록서에 근거자료 미첨부",
             "보완완료"],
        ]])
        rows = g._extract_hwpx_deficiency_table(data)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["area"], "제조")
        self.assertEqual(rows[0]["legal_basis"], "[별표 1의2] 제6.4호")
        self.assertEqual(rows[1]["summary"], "품질관리기록서에 근거자료 미첨부")

    def _merged(self, rows, addressed=True):
        """rows = 줄마다 (열, 걸친 줄 수, 글). 합쳐진 칸은 첫 줄에만 적힌다."""
        import io
        import zipfile
        body = "".join("<hp:tr>" + "".join(
            f"<hp:tc><hp:t>{text}</hp:t>" + (
                f'<hp:cellAddr colAddr="{col}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="{span}"/>'
                if addressed else "") + "</hp:tc>"
            for col, span, text in row) + "</hp:tr>" for r, row in enumerate(rows))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("Contents/section0.xml", f'<s xmlns:hp="h"><hp:tbl>{body}</hp:tbl></s>')
        return g._extract_hwpx_deficiency_table(buf.getvalue())

    def test_merged_cells_keep_every_value_in_its_column(self):
        head = [(c, 1, t) for c, t in enumerate(self.HEADER)]
        rows = self._merged([
            head,
            [(0, 3, "제조"), (1, 2, "기타"), (2, 1, "제1호"), (3, 1, "가"), (4, 1, "완료")],
            [(2, 1, "제2호"), (3, 1, "나"), (4, 1, "완료")],
            [(1, 1, "중요"), (2, 1, "제3호"), (3, 1, "다"), (4, 1, "완료")],
            [(0, 1, ""), (1, 2, "-*"), (2, 1, "제4호"), (3, 1, "라"), (4, 1, "")],
            [(0, 1, "시험실"), (2, 1, "제5호"), (3, 1, "마"), (4, 1, "")]])
        self.assertEqual([[r[k] for k in g._DEFICIENCY_FIELDS] for r in rows], [
            ["제조", "기타", "제1호", "가", "완료"], ["제조", "기타", "제2호", "나", "완료"],
            ["제조", "중요", "제3호", "다", "완료"], ["", "", "제4호", "라", ""],
            ["시험실", "", "제5호", "마", ""]])
        self.assertEqual([r.get("merged_cells") for r in rows], [
            None, {"area": "merged", "severity": "merged"}, {"area": "merged"}, None, None])
        tall = self._merged([[(0, 2, "분야"), *head[1:]], [(c, 1, t) for c, t in enumerate("abcd", 1)]])
        self.assertEqual([r["area"] for r in tall], [""])
        self.assertEqual(len(self._merged([head, [(c, 1, "제조") for c in range(5)]], False)), 1)

    def test_non_deficiency_table_is_ignored(self):
        """제조소 현황 표 등은 헤더 토큰이 없어 채택되지 않는다(오탐 0 실측과 동형)."""
        data = _hwpx_bytes([[["제조소명", "소재지"], ["A사", "서울"]]])
        self.assertEqual(g._extract_hwpx_deficiency_table(data), [])

    def test_broken_zip_degrades_quietly(self):
        """첨부 붕괴는 요약카드 유지로 degrade — 수집을 죽이지 않는다."""
        self.assertEqual(g._extract_hwpx_deficiency_table(b"not a zip"), [])

    def test_shares_the_pdf_normalizer(self):
        """별도 정규화기를 두면 산출 모양이 갈린다 — 같은 함수를 쓰는지 못박는다."""
        import inspect
        src = inspect.getsource(g._extract_hwpx_deficiency_table)
        self.assertIn("_normalize_deficiency_table", src)


class TestCollapsedColmapGuard(unittest.TestCase):
    """★병합 셀 하나에 페이지 전체 텍스트가 담기면 헤더 토큰 3개가 우연히 다 들어간다.

    그대로 채택하면 모든 필드가 같은 열을 가리켜 데이터행 한 칸이 다섯 필드에 복제된
    **가짜 행**(`분야=근거법령=지적내용='한약정책과'`)이 나온다 — HWPX 실측 6건에서 발생했다.
    PDF 경로도 같은 정규화기를 쓰므로, 채택 전 회귀 코퍼스 194문서/934행이 **바이트 불변**
    임을 실측했다."""

    def test_merged_single_cell_header_is_rejected(self):
        merged = [["실사 결과 분야 구분 근거 법령 지적(보완)사항 요약 비고 기타 안내문"],
                  ["한약정책과"]]
        idx, colmap = g._match_deficiency_header(merged)
        self.assertIsNone(idx)
        self.assertEqual(colmap, {})
        self.assertEqual(g._normalize_deficiency_table(merged), [])

    def test_real_multi_column_header_still_matches(self):
        """음성 검사 — 가드가 정상 표를 훔치면 안 된다."""
        real = [["분야", "구분", "근거 법령", "지적(보완)사항 요약"],
                ["제조", "기타", "[별표 1] 제6호", "기록 미비"]]
        idx, colmap = g._match_deficiency_header(real)
        self.assertEqual(idx, 0)
        self.assertGreaterEqual(
            len({v for v in colmap.values() if v is not None}),
            g._DEFICIENCY_MIN_COLUMNS)
        self.assertEqual(len(g._normalize_deficiency_table(real)), 1)


class TestDeficiencyTableFormats(unittest.TestCase):
    def test_pdf_and_hwpx_only(self):
        self.assertEqual(set(g._DEFICIENCY_TABLE_FORMATS), {"pdf", "hwpx"})

    def test_hwp_ole_still_excluded(self):
        """구형 바이너리 hwp 는 읽을 경로가 없다 — 늘리지 않는다."""
        self.assertNotIn("hwp-ole", g._DEFICIENCY_TABLE_FORMATS)

    def test_gate_routes_hwpx_to_hwpx_extractor(self):
        data = _hwpx_bytes([[
            ["분야", "구분", "근거 법령", "지적(보완)사항 요약"],
            ["제조", "기타", "[별표 1] 제6호", "기록 미비"],
        ]])
        with mock.patch.object(g, "_deficiency_table_enabled", return_value=True), \
             mock.patch.object(g, "_detect_inspection_type", return_value="periodic"):
            rows, status = g._parse_deficiency_table(
                data, "hwpx", "정기 실태조사 결과", "present", "doc-1")
        self.assertEqual(status, "extracted")
        self.assertEqual(len(rows), 1)

    def test_gate_still_skips_unsupported_format(self):
        with mock.patch.object(g, "_deficiency_table_enabled", return_value=True):
            rows, status = g._parse_deficiency_table(
                b"x", "hwp-ole", "text", "present", "doc-2")
        self.assertEqual((rows, status), ([], ""))


# ── [가림막 가드 2026-08-27 · docs/specs/GMP_지적표_추출불가_실측_2026-08-27.md] ──────
# 식약처가 지적사항 일부를 검은 막대로 가려 배포하는데, 그 막대는 글자를 지우지 않고
# **살아 있는 텍스트 위에 덧그려져** 있어 `get_text()` 가 아래를 읽는다. 우리 파서는
# 원천이 의도적으로 감춘 문장을 추출하고 있었다(CONTROL 194문서 중 13문서/35행).
# 행 단위로 버리는 근거는 collect_mfds_gmp_inspection.py 상단 상수 블록 주석 참조.

class TestZeroMaskGuard(unittest.TestCase):
    """텍스트층 가림(`0000…`) — 좌표가 없어 **PDF·HWPX 두 경로 공통**으로 걸린다."""

    _HEADER = ["분야", "구분", "근거 법령", "지적(보완)사항 요약", "비고"]

    def test_is_zero_masked_predicate(self):
        for masked in ("0000", "00000000", "0000 0000 0000", " 0000\n0000 "):
            with self.subTest(value=masked):
                self.assertTrue(g._is_zero_masked(masked))
        for clean in ("", "0", "000", "제0000호", "[별표 1] 제6.4호",
                      "2026-08-27", "밸리데이션 실시할 것"):
            with self.subTest(value=clean):
                self.assertFalse(g._is_zero_masked(clean))

    def test_fully_masked_row_dropped(self):
        rows = [self._HEADER,
                ["0000", "0000", "0000 0000", "0000 0000 0000", "0000"],
                ["제조", "기타", "[별표 1] 제6호", "기록 미비", "보완완료"]]
        out = g._normalize_deficiency_table(rows)
        self.assertEqual([r["summary"] for r in out], ["기록 미비"])

    def test_single_masked_field_drops_the_whole_row(self):
        """근거법령이 살아 있어도 지적내용이 가려졌으면 그 행은 나가면 안 된다 —
        남은 칸만 실으면 '근거법령만 있고 지적은 없다'는 거짓 진술이 된다."""
        rows = [self._HEADER,
                ["제조", "기타", "[별표 1] 제6호", "000000000000", "보완완료"]]
        self.assertEqual(g._normalize_deficiency_table(rows), [])

    def test_masked_legal_basis_drops_the_row(self):
        rows = [self._HEADER,
                ["제조", "기타", "0000 0000", "제조기록서 미작성", "보완완료"]]
        self.assertEqual(g._normalize_deficiency_table(rows), [])

    def test_legitimate_zero_bearing_citation_survives(self):
        """`제0000호` 처럼 0 이 넷 박힌 정상 표기는 살아야 한다(과잉 차단 방지)."""
        rows = [self._HEADER,
                ["제조", "기타", "고시 제0000호", "기록 미비", "0"]]
        out = g._normalize_deficiency_table(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["legal_basis"], "고시 제0000호")

    def test_hwpx_path_shares_the_guard(self):
        """HWPX 는 좌표가 없지만 같은 정규화기를 쓰므로 이 가드가 자동으로 걸린다."""
        data = _hwpx_bytes([[
            self._HEADER,
            ["0000", "0000", "0000 0000", "0000 0000 0000", "0000"],
            ["시험실", "기타", "[별표 1의2] 제11.1호", "근거자료 미첨부", "보완완료"],
        ]])
        rows = g._extract_hwpx_deficiency_table(data)
        self.assertEqual([r["summary"] for r in rows], ["근거자료 미첨부"])


class TestRedactedRowIndexPlumbing(unittest.TestCase):
    """`redacted_rows` 인덱스는 **원본 표 행렬 기준**이다(헤더 뒤 슬라이스 기준이 아니다)."""

    _HEADER = ["분야", "구분", "근거 법령", "지적(보완)사항 요약", "비고"]
    _ROW_A = ["제조", "기타", "[별표 1] 제6호", "제조기록서 미작성", "보완완료"]
    _ROW_B = ["시험실", "중요", "[별표 1] 제11호", "근거자료 미첨부", "행정처분"]

    def test_default_is_a_no_op(self):
        rows = [self._HEADER, self._ROW_A, self._ROW_B]
        self.assertEqual(g._normalize_deficiency_table(rows),
                         g._normalize_deficiency_table(rows, redacted_rows=frozenset()))

    def test_marked_row_is_dropped(self):
        rows = [self._HEADER, self._ROW_A, self._ROW_B]
        out = g._normalize_deficiency_table(rows, redacted_rows=frozenset({1}))
        self.assertEqual([r["summary"] for r in out], ["근거자료 미첨부"])

    def test_index_is_matrix_relative_not_slice_relative(self):
        """★헤더 앞에 표지행이 있으면 슬라이스 기준 인덱스는 통째로 밀린다.

        행렬: 0=표지 · 1=단위 · 2=헤더 · **3=`_ROW_A`** · 4=`_ROW_B`.
        인덱스 3 을 가리면 `_ROW_A` 가 빠지고 `_ROW_B` 만 남아야 한다. 슬라이스(헤더+1)
        기준으로 셌다면 3 은 그 슬라이스의 범위 밖이라 **아무것도 안 버려지고** 두 행이
        다 나간다 — 가드가 조용히 통과되는 형태라 이 테스트가 그걸 못박는다.
        """
        rows = [["의약품 제조소 실태조사 결과"], ["(단위: 건)"],
                self._HEADER, self._ROW_A, self._ROW_B]
        out = g._normalize_deficiency_table(rows, redacted_rows=frozenset({3}))
        self.assertEqual([r["summary"] for r in out], ["근거자료 미첨부"])

    def test_all_rows_marked_yields_nothing(self):
        rows = [self._HEADER, self._ROW_A, self._ROW_B]
        self.assertEqual(
            g._normalize_deficiency_table(rows, redacted_rows=frozenset({0, 1, 2})), [])


class _StubRow:
    def __init__(self, cells):
        self.cells = cells


class _StubTable:
    def __init__(self, rows, bbox):
        self.rows = rows
        self.bbox = bbox


@unittest.skipUnless(_has_fitz(), "PyMuPDF(fitz) 필요")
class TestRedactionBarDetection(unittest.TestCase):
    """막대 판별 하한 — 표 괘선·밑줄을 막대로 오인하면 멀쩡한 표가 통째로 사라진다."""

    def _bars(self, drawings):
        class _Page:
            def get_drawings(self_inner):
                return drawings
        return g._pdf_redaction_bars(_Page())

    def _rect(self, x0, y0, x1, y1):
        import fitz
        return fitz.Rect(x0, y0, x1, y1)

    def test_black_bar_detected(self):
        bars = self._bars([{"fill": (0.0, 0.0, 0.0),
                            "items": [("re", self._rect(100, 100, 300, 118))]}])
        self.assertEqual(len(bars), 1)

    def test_scalar_grayscale_black_fill_detected(self):
        """★회색조 단일 채널 `0.0` 은 falsy 다 — `if not fill` 로 걸러 내면 진짜 검은
        막대를 통째로 놓친다(가드가 조용히 무력화되는 형태)."""
        bars = self._bars([{"fill": 0.0,
                            "items": [("re", self._rect(100, 100, 300, 118))]}])
        self.assertEqual(len(bars), 1)

    def test_table_rule_is_not_a_bar(self):
        """괘선은 세로 두께가 사실상 0 — 이걸 막대로 보면 모든 표가 가려진 게 된다."""
        bars = self._bars([{"fill": (0.0, 0.0, 0.0),
                            "items": [("re", self._rect(40, 110, 555, 110.4))]}])
        self.assertEqual(bars, [])

    def test_short_mark_is_not_a_bar(self):
        bars = self._bars([{"fill": (0.0, 0.0, 0.0),
                            "items": [("re", self._rect(100, 100, 112, 118))]}])
        self.assertEqual(bars, [])

    def test_light_fill_is_not_a_bar(self):
        """셀 음영(연회색 배경)은 가림막이 아니다."""
        bars = self._bars([{"fill": (0.9, 0.9, 0.9),
                            "items": [("re", self._rect(100, 100, 300, 118))]}])
        self.assertEqual(bars, [])

    def test_unfilled_rect_is_not_a_bar(self):
        bars = self._bars([{"fill": None,
                            "items": [("re", self._rect(100, 100, 300, 118))]}])
        self.assertEqual(bars, [])

    def test_non_rect_item_ignored(self):
        bars = self._bars([{"fill": (0.0, 0.0, 0.0),
                            "items": [("l", self._rect(100, 100, 300, 118))]}])
        self.assertEqual(bars, [])

    def test_unreadable_drawings_degrade_to_no_bars(self):
        """`get_drawings()` 붕괴는 [] — 여기서 fail-closed 로 가면 가림막 없는 194문서
        전부가 영향을 받아 '안 가려진 문서는 바이트 불변'이라는 대전제가 깨진다."""
        class _Page:
            def get_drawings(self_inner):
                raise RuntimeError("broken")
        self.assertEqual(g._pdf_redaction_bars(_Page()), [])

    def test_no_bars_never_touches_the_text_layer(self):
        """막대가 없으면 단어 추출 자체를 하지 않는다 — 기존 문서 산출 불변의 근거이자
        비용 근거. page 로 None 을 줘도 통과한다는 것이 곧 '건드리지 않았다'는 증거다."""
        self.assertEqual(g._pdf_covered_word_rects(None, []), [])


@unittest.skipUnless(_has_fitz(), "PyMuPDF(fitz) 필요")
class TestRedactedRowIndicesFailClosed(unittest.TestCase):
    """좌표를 행에 대응 못 시키면 '안 가려졌다'가 아니라 '모른다' → 표 전체를 버린다."""

    def _rect(self, x0, y0, x1, y1):
        import fitz
        return fitz.Rect(x0, y0, x1, y1)

    def test_no_covered_words_is_a_no_op(self):
        table = _StubTable([_StubRow([(0, 0, 10, 10)])], (0, 0, 100, 100))
        self.assertEqual(g._pdf_redacted_row_indices(table, 1, []), frozenset())

    def test_row_count_mismatch_drops_whole_table(self):
        table = _StubTable([_StubRow([(0, 0, 10, 10)])], (0, 0, 100, 100))
        self.assertEqual(g._pdf_redacted_row_indices(table, 3, [self._rect(1, 1, 5, 5)]),
                         frozenset({0, 1, 2}))

    def test_missing_geometry_drops_whole_table(self):
        class _Broken:
            @property
            def rows(self):
                raise RuntimeError("no geometry")
            bbox = (0, 0, 100, 100)
        self.assertEqual(g._pdf_redacted_row_indices(_Broken(), 2, [self._rect(1, 1, 5, 5)]),
                         frozenset({0, 1}))

    def test_word_inside_table_but_outside_every_cell_drops_whole_table(self):
        """병합 셀·좌표 누락으로 어느 행인지 말할 수 없으면 통째로 버린다."""
        table = _StubTable([_StubRow([(0, 0, 10, 10)]), _StubRow([(0, 20, 10, 30)])],
                           (0, 0, 100, 100))
        # (50,50)-(60,60) 은 표 안이지만 어느 칸에도 안 들어간다.
        self.assertEqual(
            g._pdf_redacted_row_indices(table, 2, [self._rect(50, 50, 60, 60)]),
            frozenset({0, 1}))

    def test_word_outside_the_table_is_ignored(self):
        """다른 곳(표지·머리말)의 가림막은 이 표와 무관하다."""
        table = _StubTable([_StubRow([(0, 0, 10, 10)]), _StubRow([(0, 20, 10, 30)])],
                           (0, 0, 100, 100))
        self.assertEqual(
            g._pdf_redacted_row_indices(table, 2, [self._rect(500, 500, 520, 520)]),
            frozenset())

    def test_only_the_covered_row_is_marked(self):
        table = _StubTable([_StubRow([(0, 0, 10, 10)]), _StubRow([(0, 20, 10, 30)])],
                           (0, 0, 100, 100))
        self.assertEqual(
            g._pdf_redacted_row_indices(table, 2, [self._rect(2, 22, 8, 28)]),
            frozenset({1}))


@unittest.skipUnless(_has_fitz(), "PyMuPDF(fitz) 필요")
class TestRedactionGuardPDF(unittest.TestCase):
    """PDF 경로 통합 — 실측 문서와 같은 구조(살아 있는 글자 위 검은 막대)로 재현."""

    _ROWS = [["시설장비", "기타", "[별표 1] 제2.1호", "교차오염 방지시설 미비", "이행 인정"],
             ["제조", "중요", "[별표 1] 제6.1호", "밸리데이션 미실시", "행정처분 예정"]]
    _TITLE = "의약품 제조소 GMP 정기실태조사(정기실사) 결과"
    _HIDDEN = "밸리데이션 미실시"
    _VISIBLE = "교차오염 방지시설 미비"

    def _redacted_pdf(self):
        # 데이터행 1(두 번째 지적)의 '지적(보완)사항 요약' 칸(컬럼 3)을 가린다.
        return _build_pdf(self._TITLE, self._ROWS, redact_cells=[(1, 3)])

    def test_fixture_really_hides_live_text(self):
        """★픽스처 자신을 assert — 막대 아래 글자가 텍스트층에 **살아 있어야** 이 테스트가
        의미를 갖는다. 글자가 지워진 픽스처였다면 가드가 없어도 초록이라 무의미하다."""
        import fitz
        with fitz.open(stream=self._redacted_pdf(), filetype="pdf") as doc:
            text = doc[0].get_text()
        self.assertIn("밸리데이션", text)

    def test_defect_reintroduced_leaks_hidden_text(self):
        """★네거티브 — 막대 탐지를 꺼서(가드 도입 직전 상태) 결함을 되살리면 가려진
        문장이 그대로 추출된다. 이 테스트가 빨갛지 않으면 가드가 아니라 픽스처가
        일하고 있는 것이다."""
        data = self._redacted_pdf()
        with mock.patch.object(g, "_pdf_redaction_bars", return_value=[]):
            leaked = g._extract_deficiency_table(data)
        self.assertIn(self._HIDDEN, [r["summary"] for r in leaked])

    def test_covered_row_is_dropped(self):
        rows = g._extract_deficiency_table(self._redacted_pdf())
        summaries = [r["summary"] for r in rows]
        self.assertNotIn(self._HIDDEN, summaries)
        self.assertIn(self._VISIBLE, summaries)          # 안 가려진 행은 살아남는다

    def test_hidden_text_absent_from_every_field(self):
        """지적사항 칸만 보고 넘어가면 다른 칸으로 새는 것을 놓친다."""
        rows = g._extract_deficiency_table(self._redacted_pdf())
        for row in rows:
            for value in row.values():
                self.assertNotIn("밸리데이션", value)

    def test_unredacted_table_is_untouched(self):
        """가림막이 없는 문서는 가드가 있으나 없으나 **같은 산출**이어야 한다 —
        회귀 코퍼스 194문서 바이트 불변 주장의 최소 재현."""
        data = _build_pdf(self._TITLE, self._ROWS)
        guarded = g._extract_deficiency_table(data)
        with mock.patch.object(g, "_pdf_redaction_bars", return_value=[]):
            baseline = g._extract_deficiency_table(data)
        self.assertEqual(guarded, baseline)
        self.assertEqual(len(guarded), 2)

    def test_guard_logs_when_it_fires(self):
        """조용한 가드는 '표가 없는 문서'와 구분이 안 된다 — 발동은 반드시 남는다."""
        with mock.patch.object(g, "log") as logged:
            g._extract_deficiency_table(self._redacted_pdf(), "gmpinspect-TEST")
        messages = [" ".join(str(a) for a in call.args) for call in logged.call_args_list]
        self.assertTrue(any("가림막" in m and "gmpinspect-TEST" in m for m in messages),
                        f"가드 발동 로그 없음: {messages}")

    def test_no_log_when_nothing_is_redacted(self):
        with mock.patch.object(g, "log") as logged:
            g._extract_deficiency_table(_build_pdf(self._TITLE, self._ROWS))
        self.assertEqual(logged.call_args_list, [])

    def test_gate_still_reports_extracted_for_surviving_rows(self):
        """가드가 일부 행만 먹으면 나머지는 정상 발행 경로로 간다(전면 강등 금지)."""
        data = self._redacted_pdf()
        with mock.patch.object(g, "_deficiency_table_enabled", return_value=True):
            rows, status = g._parse_deficiency_table(
                data, "pdf", self._TITLE, "present", "gmpinspect-TEST")
        self.assertEqual(status, "extracted")
        self.assertEqual([r["summary"] for r in rows], [self._VISIBLE])

    def _parse(self, data):
        with mock.patch.object(g, "_get_bytes", return_value=data), \
                mock.patch.object(g.time, "sleep"), \
                mock.patch.object(g, "_deficiency_table_enabled", return_value=True):
            return g._parse_attachment("TEST")

    _RESULT = "평가 결과: 지적(보완)사항 있음"

    def test_summary_is_held_when_anything_is_covered(self):
        """표가 안 잡혀 요약으로 떨어지는 문서에서도 가려진 글을 싣지 않는다."""
        data = _build_pdf(self._TITLE, self._ROWS, self._RESULT, redact_cells=[(0, 3), (1, 3)])
        att = self._parse(data)
        payload = g.attachment_payload_fields(att, g.attachment_manual_review(att))
        self.assertGreater(att.covered_words, 0)
        self.assertNotIn("attachment_deficiency_excerpt", payload)
        self.assertTrue(payload["manual_review_required"])
        for hidden in ("밸리데이션", "교차오염"):
            self.assertNotIn(hidden, str(payload))
        self.assertIn("시설장비", att.text)          # 보이는 글은 본문에 남는다
        self.assertEqual(att.deficiency, "present")

    def test_summary_guard_reintroduced_defect_leaks(self):
        data = _build_pdf(self._TITLE, self._ROWS, self._RESULT, redact_cells=[(0, 3), (1, 3)])
        with mock.patch.object(g, "_pdf_redaction_bars", return_value=[]):
            self.assertIn("밸리데이션", self._parse(data).deficiency_excerpt)

    def test_uncovered_document_keeps_bytes_and_summary(self):
        data = _build_pdf(self._TITLE, None, self._RESULT)
        self.assertEqual(g._pdf_uncovered(data), (data, 0))
        att = self._parse(data)
        self.assertIn("지적(보완)사항 있음", att.deficiency_excerpt)
        self.assertNotIn("attachment_covered_words", g.attachment_payload_fields(att, False))

    def test_text_is_blank_when_covered_words_cannot_be_removed(self):
        data = _build_pdf(self._TITLE, self._ROWS, self._RESULT, redact_cells=[(1, 3)])
        with mock.patch("fitz.Page.apply_redactions", side_effect=RuntimeError):
            att = self._parse(data)
        self.assertEqual((att.text, att.deficiency_excerpt), ("", ""))

    def test_bar_drawn_with_four_lines_is_a_bar(self):
        import fitz
        doc = fitz.open()
        page = doc.new_page()
        for pts in ([(50, 50), (150, 50), (150, 62), (50, 62)], [(50, 90), (150, 120), (90, 160)]):
            page.draw_polyline(pts, color=None, fill=(0, 0, 0), closePath=True)
        self.assertEqual(len(g._pdf_redaction_bars(page)), 1)   # 사선 도형은 막대가 아니다

    def test_fully_redacted_table_degrades_to_summary_card(self):
        """모든 지적행이 가려지면 표 없음과 같은 강등 경로로 간다(요약카드 유지)."""
        data = _build_pdf(self._TITLE, self._ROWS, redact_cells=[(0, 3), (1, 3)])
        with mock.patch.object(g, "_deficiency_table_enabled", return_value=True):
            rows, status = g._parse_deficiency_table(
                data, "pdf", self._TITLE, "present", "gmpinspect-TEST")
        self.assertEqual((rows, status), ([], "gate-degraded"))


# ── #9 판정 보강 2026-11-25 ────────────────────────────────────────────────
_FOOTNOTE_TABLE_TEXT = '평가 결과: 지적(보완)사항(Deficiencies)\n1) GMP 감시 분야(6개): 품질경영, 시설장비, 제조, 시험실, 원자재, 포장표시\n2) PIC/S 정의에 따라 중대, 중요, 기타로 작성\n3) 지적사항 중 ‘중대･중요’ 건은 행정처분 부과, ‘기타’ 건은 시정·보완토록 함\n분야1)\n구분2)\n근거 법령\n지적(보완)사항 요약3)\n비고\n시험실\n중요\n의약품 등의 안전에 관한 규칙[별표1의2]\n11.2 라목\n시판 후 안정성시험\n미실시\n보완완료\n기타\n의약품 등의 안전에 관한 규칙[별표1의2]\n11.3\n보관검체의 포장형태\n상이\n보완완료\n'
_HEADER_ONLY_TEXT = "지적(보완)사항 분류 : 분야 구분 근거 법령 지적(보완)사항 요약 한약정책과"


@unittest.skipUnless(_has_fitz(), "PyMuPDF(fitz) 필요")
class TestContinuedTable(unittest.TestCase):
    """다음 쪽으로 이어진 지적 표 — 제목 줄이 다시 찍히지 않아도 읽는다.

    실측 계기(2026-12-28): 2쪽에 제목 줄이 없는 문서에서 2쪽 지적이 통째로 빠졌는데
    상태는 `extracted` 였다. 반대로 상관없는 표가 지적으로 섞이거나, 가려진 줄이
    이어진 쪽에서 새어 나오면 안 된다.
    """

    X = (40, 90, 130, 230, 440, 555)
    KO = ["분야", "구분", "근거 법령", "지적(보완)사항 요약", "비고"]

    def _pdf(self, pages):
        """pages = 쪽마다 표 목록. 표 = (x 경계, y 시작, 줄 목록, 가릴 줄 번호)."""
        import fitz
        doc = fitz.open()
        for tables in pages:
            page = doc.new_page()
            for xs, top, rows, covered in tables:
                for r, row in enumerate(rows):
                    y = top + r * 26
                    for c, text in enumerate(row):
                        page.draw_rect(fitz.Rect(xs[c], y, xs[c + 1], y + 26), width=0.7)
                        page.insert_text((xs[c] + 3, y + 16), text, fontname="korea", fontsize=8)
                    if r in covered:
                        page.draw_rect(fitz.Rect(xs[-3] + 1, y + 4, xs[-2] - 1, y + 22),
                                       color=(0, 0, 0), fill=(0, 0, 0))
        data = doc.tobytes()
        doc.close()
        return data

    def _row(self, n, sev="기타"):
        return ["제조", sev, f"[별표 1] {n}.1", f"지적 {n}번 내용", "보완완료"]

    def _summaries(self, pages):
        return [r["summary"] for r in g._extract_deficiency_table(self._pdf(pages), "doc")]

    def _first(self, *rows, covered=()):
        return [(self.X, 500, [self.KO, *rows], covered)]

    def test_next_pages_without_header_are_read(self):
        out = self._summaries([
            self._first(self._row(1), self._row(2)),
            [(self.X, 60, [self._row(3), self._row(4, "중요")], ())],
            [(self.X, 60, [self._row(5)], ())],
        ])
        self.assertEqual(out, [f"지적 {n}번 내용" for n in range(1, 6)])

    def test_repeated_header_is_not_counted_twice(self):
        out = self._summaries([
            self._first(self._row(1)), [(self.X, 60, [self.KO, self._row(2)], ())]])
        self.assertEqual(out, ["지적 1번 내용", "지적 2번 내용"])

    def test_unrelated_table_is_not_a_finding(self):
        """앞 표와 하나라도 다르면 물려받지 않는다."""
        first = self._first(self._row(1))
        moved = tuple(x + (0 if i in (0, 5) else 12) for i, x in enumerate(self.X))
        other = ["제품", "정제", "2026", "해당 없음", "비고 없음"]
        cases = {
            "열 위치가 다름": [first, [(moved, 60, [self._row(2)], ())]],
            "열 수가 다름": [first, [(self.X[:5], 60, [self._row(2)[:4]], ())]],
            "중대도 낱말이 없음": [first, [(self.X, 60, [other, other], ())]],
            "그 쪽의 두 번째 표": [first, [((40, 300, 555), 60, [["참고", "안내"]], ()),
                                    (self.X, 200, [self._row(2)], ())]],
            "한 쪽 건너뜀": [first, [], [(self.X, 60, [self._row(2)], ())]],
            "앞에 지적 표가 없음": [[(self.X, 500, [other], ())],
                              [(self.X, 60, [self._row(2)], ())]],
        }
        for name, pages in cases.items():
            with self.subTest(name):
                want = [] if name.startswith("앞에") else ["지적 1번 내용"]
                self.assertEqual(self._summaries(pages), want)

    def test_covered_row_on_continued_page_is_dropped(self):
        pages = [self._first(self._row(1)),
                 [(self.X, 60, [self._row(2), self._row(3), self._row(4)], (1,))]]
        self.assertEqual(self._summaries(pages),
                         ["지적 1번 내용", "지적 2번 내용", "지적 4번 내용"])
        with mock.patch.object(g, "_pdf_redaction_bars", return_value=[]):   # 시험 자체의 확인
            self.assertIn("지적 3번 내용", self._summaries(pages))

    def test_pieces_of_a_covered_row_leave_nothing(self):
        """막대가 칸을 쪼개도 근거 법령만 남은 반쪽 지적이 나오지 않는다."""
        rows = g._extract_deficiency_table(self._pdf([
            self._first(self._row(1), self._row(2), self._row(3), covered=(2,))]), "doc")
        self.assertEqual([r["legal_basis"] for r in rows], ["[별표 1] 1.1", "[별표 1] 3.1"])

    def test_zero_mask_on_continued_page_is_dropped(self):
        masked = ["제조", "기타", "[별표 1] 2.1", "0000 0000 0000", "보완완료"]
        self.assertEqual(self._summaries([
            self._first(self._row(1)), [(self.X, 60, [masked, self._row(3)], ())]]),
            ["지적 1번 내용", "지적 3번 내용"])

    def test_row_split_across_pages_is_one_finding(self):
        tail = ["", "", "", "이어진 뒷말", ""]
        for name, rest in {"뒤에 더 있음": [self._row(3)], "뒷말만 있음": []}.items():
            with self.subTest(name):
                out = self._summaries([
                    self._first(self._row(1), self._row(2)),
                    [(self.X, 60, [tail, *rest], ())]])
                self.assertEqual(out[:2], ["지적 1번 내용", "지적 2번 내용 이어진 뒷말"])
                self.assertEqual(len(out), 2 + len(rest))

    def test_split_row_under_a_repeated_header(self):
        """제목 줄이 되풀이된 쪽의 첫머리에 지적 칸만 찬 줄은 앞 지적의 뒷부분이다."""
        tail, more = ["", "", "", "이어진 뒷말", ""], ["", "", "", "끝말", ""]
        first = self._first(self._row(1), self._row(2))
        joined = "지적 2번 내용 이어진 뒷말"
        cases = {
            "뒤에 더 있음": ([[self.KO, tail, self._row(3)]], [joined, "지적 3번 내용"]),
            "뒷말만 있음": ([[self.KO, tail]], [joined]),
            "두 줄": ([[self.KO, tail, more, self._row(3)]], [joined + " 끝말", "지적 3번 내용"]),
            "세 쪽": ([[self.KO, tail], [self.KO, more, self._row(3)]],
                     [joined + " 끝말", "지적 3번 내용"]),
            "근거가 있으면 새 지적": ([[self.KO, ["", "", "[별표 1] 9.1", "새 지적 내용", ""]]],
                              ["지적 2번 내용", "새 지적 내용"]),
            "첫머리가 아님": ([[self.KO, self._row(3), tail]],
                         ["지적 2번 내용", "지적 3번 내용", "이어진 뒷말"]),
        }
        for name, (pages, want) in cases.items():
            with self.subTest(name):
                self.assertEqual(self._summaries(
                    [first, *([(self.X, 60, rows, ())] for rows in pages)]), ["지적 1번 내용", *want])
        moved = tuple(x + (0 if i in (0, 5) else 12) for i, x in enumerate(self.X))
        for name, pages in {"한 쪽 건너뜀": [first, [], [(self.X, 60, [self.KO, tail], ())]],
                            "열 위치가 다름": [first, [(moved, 60, [self.KO, tail], ())]]}.items():
            with self.subTest(name):
                self.assertEqual(self._summaries(pages),
                                 ["지적 1번 내용", "지적 2번 내용", "이어진 뒷말"])

    def test_split_row_under_a_repeated_header_with_either_half_covered(self):
        tail = ["", "", "", "이어진 뒷말", ""]
        for name, first, second, want in (
                ("앞쪽이 가려짐", (2,), (), ["지적 1번 내용", "지적 3번 내용", "지적 4번 내용"]),
                ("뒤쪽이 가려짐", (), (1,), ["지적 1번 내용", "지적 3번 내용", "지적 4번 내용"]),
                ("다음 지적이 가려짐", (), (2,),
                 ["지적 1번 내용", "지적 2번 내용 이어진 뒷말", "지적 4번 내용"])):
            with self.subTest(name):
                self.assertEqual(self._summaries([
                    self._first(self._row(1), self._row(2), covered=first),
                    [(self.X, 60, [self.KO, tail, self._row(3), self._row(4)], second)]]), want)
        # 칸을 꽉 채운 막대는 줄을 쪼개지 않는다. 그때도 앞쪽 반을 남기지 않는다.
        import fitz
        with fitz.open(stream=self._pdf([
                self._first(self._row(1), self._row(2)),
                [(self.X, 60, [self.KO, tail, self._row(3)], ())]]), filetype="pdf") as doc:
            doc[1].draw_rect(fitz.Rect(self.X[3], 86, self.X[4], 112), color=(0, 0, 0), fill=(0, 0, 0))
            data = doc.tobytes()
        self.assertEqual([r["summary"] for r in g._extract_deficiency_table(data, "doc")],
                         ["지적 1번 내용", "지적 3번 내용"])

    def test_bare_symbols_are_dropped_from_new_rows(self):
        def read(sev, text):
            row = g._extract_deficiency_table(self._pdf([
                self._first(["제조", sev, "[별표 1] 1.1", text, ""])]), "doc")[0]
            return row["severity"], row["summary"]
        for sev, want in (("-*", ""), ("**", ""), ("-", ""), ("기타", "기타"), ("중요", "중요"),
                          ("중대", "중대"), ("치명", "치명"), ("기타*", "기타*")):
            with self.subTest(sev=sev):
                self.assertEqual(read(sev, "지적 내용")[0], want)
        for text, want in (("기록할 것 - - -", "기록할 것"), ("기록할 것 · ·", "기록할 것"),
                           ("- 기록할 것 - 관리할 것", "- 기록할 것 - 관리할 것"),
                           ("- - 기록할 것", "- - 기록할 것"), ("기록할 것 -", "기록할 것 -"),
                           ("구역 A - - B 관리", "구역 A - - B 관리"),
                           ("기록할 것 * *", "기록할 것 * *"), ("- - -", "- - -")):
            with self.subTest(text=text):
                self.assertEqual(read("기타", text)[1], want)

    def test_symbols_before_a_page_break_are_not_a_tail(self):
        out = self._summaries([
            self._first(["제조", "기타", "[별표 1] 1.1", "- 앞 항목 - -", ""]),
            [(self.X, 60, [["", "", "", "뒤 항목", ""]], ())]])
        self.assertEqual(out, ["- 앞 항목 - - 뒤 항목"])

    def test_stored_symbols_stay(self):
        """이미 저장된 줄은 기호까지 저장된 글 그대로다. 글자가 다르면 오늘 글을 쓴다."""
        def row(sev, text, **more):
            return {"area": "제조", "severity": sev, "legal_basis": "[별표 1] 1.1",
                    "summary": text, "followup": "", **more}
        stored = [row("-*", "가 기록할 것"), row("기타", "나 기록할 것 - - -"),
                  row("-*", "다 기록할 것 - -", area="")]
        today = [row("", "가 기록할 것"), row("기타", "나 기록할 것"),
                 row("", "다 기록할 것", merged_cells={"area": "merged"})]
        self.assertEqual(g.keep_stored_wording(stored, today), stored)
        changed = [row("", "라 기록할 것")]
        self.assertEqual(g.keep_stored_wording(stored, changed), changed)

    def test_split_row_over_pages_with_a_title_above_the_header(self):
        title, tail = ["지적(보완)사항 분류", "", "", "", ""], ["", "", "", "이어진 뒷말", ""]
        merged = ["", "기타", "[별표 1] 3.1", "지적 3번 내용", ""]
        rows = g._extract_deficiency_table(self._pdf([
            self._first(self._row(1)),
            [(self.X, 60, [title, self.KO, tail], ())],
            [(self.X, 60, [self.KO, merged], ())]]), "doc")
        self.assertEqual([(r["area"], r["summary"]) for r in rows],
                         [("제조", "지적 1번 내용 이어진 뒷말"), ("제조", "지적 3번 내용")])

    def test_split_note_keeps_the_finding(self):
        rows = g._extract_deficiency_table(self._pdf([
            self._first(["제조", "기타", "[별표 1] 1.1", "지적 1번 내용", "이행계획서"]),
            [(self.X, 60, [["", "", "", "", "타당성 인정"], self._row(2)], ())]]), "doc")
        self.assertEqual([r["followup"] for r in rows], ["이행계획서 타당성 인정", "보완완료"])

    def test_split_row_with_either_half_covered_is_dropped(self):
        tail = ["", "", "", "이어진 뒷말", ""]
        for name, first, second in (("앞쪽이 가려짐", (2,), ()), ("뒤쪽이 가려짐", (), (0,))):
            with self.subTest(name):
                out = self._summaries([
                    self._first(self._row(1), self._row(2), covered=first),
                    [(self.X, 60, [tail, self._row(3)], second)]])
                self.assertEqual(out, ["지적 1번 내용", "지적 3번 내용"])

    def test_extra_empty_columns_are_folded(self):
        """쪽 테두리까지 표로 잡혀도 앞 표의 열에 맞춰 읽는다. 바깥 칸에 글이 있으면 안 읽는다."""
        wide = (20, *self.X, 580)
        first = self._first(self._row(1))
        self.assertEqual(self._summaries([first, [(wide, 60, [["", *self._row(2), ""]], ())]]),
                         ["지적 1번 내용", "지적 2번 내용"])
        self.assertEqual(self._summaries([first, [(wide, 60, [["1", *self._row(2), ""]], ())]]),
                         ["지적 1번 내용"])

    def test_header_table_lost_on_the_page_is_searched_again(self):
        """첫 쪽 여백의 로고 선 때문에 쪽 전체 찾기에서 지적 표가 사라지는 결과서."""
        import fitz
        data = self._pdf([self._first(self._row(1), self._row(2)),
                          [(self.X, 60, [self._row(3)], ())]])
        real = fitz.Page.find_tables

        def lose_header_page(page, *args, **kwargs):
            if page.number == 0 and "clip" not in kwargs:
                return SimpleNamespace(tables=[])
            return real(page, *args, **kwargs)

        with mock.patch.object(fitz.Page, "find_tables", lose_header_page):
            rows = g._extract_deficiency_table(data, "doc")
        self.assertEqual([r["summary"] for r in rows], [f"지적 {n}번 내용" for n in (1, 2, 3)])

    def test_covered_row_stays_out_of_the_second_search(self):
        import fitz
        data = self._pdf([self._first(self._row(1), self._row(2), covered=(2,))])
        real = fitz.Page.find_tables
        with mock.patch.object(fitz.Page, "find_tables", lambda page, *a, **k: (
                real(page, *a, **k) if "clip" in k else SimpleNamespace(tables=[]))):
            rows = g._extract_deficiency_table(data, "doc")
        self.assertEqual([r["summary"] for r in rows], ["지적 1번 내용"])

    def test_split_row_with_zero_masked_half_is_dropped(self):
        out = self._summaries([
            self._first(self._row(1), self._row(2)),
            [(self.X, 60, [["", "", "", "0000 0000", ""], self._row(3)], ())]])
        self.assertEqual(out, ["지적 1번 내용", "지적 3번 내용"])

    def test_split_over_three_pages_with_covered_middle(self):
        """가운데가 가려져 버린 지적의 셋째 쪽 뒷말이 앞의 다른 지적에 붙지 않는다."""
        def tail(text):
            return ["", "", "", text, ""]
        out = self._summaries([
            self._first(self._row(1), self._row(2)),
            [(self.X, 60, [tail("둘째 쪽")], (0,))],
            [(self.X, 60, [tail("셋째 쪽"), self._row(3)], ())]])
        self.assertEqual(out, ["지적 1번 내용", "지적 3번 내용"])

    def _with_bar(self, data, page, rect):
        import fitz
        doc = fitz.open(stream=data, filetype="pdf")
        doc[page].draw_rect(fitz.Rect(*rect), color=(0, 0, 0), fill=(0, 0, 0))
        out = doc.tobytes()
        doc.close()
        return out

    def _withheld(self, data):
        count = {}
        rows = g._extract_deficiency_table(data, "doc", count)
        return [r["summary"] for r in rows], count

    def test_bar_with_nothing_under_it_still_drops_the_row(self):
        """막대 아래 글자가 이미 지워진 결과서 — 남은 앞말만 지적으로 싣지 않고 수를 남긴다."""
        data = self._pdf([self._first(self._row(1)),
                          [(self.X, 60, [self._row(2), self._row(3), self._row(4)], ())]])
        out, count = self._withheld(self._with_bar(data, 1, (330, 90, 430, 108)))
        self.assertEqual(out, ["지적 1번 내용", "지적 2번 내용", "지적 4번 내용"])
        self.assertEqual(count, {"rows": 1, "tables": 0})

    def test_bar_off_the_rows_changes_nothing(self):
        data = self._pdf([self._first(self._row(1), self._row(2))])
        for name, rect in {"표 바깥": (330, 300, 430, 318),
                           "괘선에 살짝 닿음": (330, 577, 430, 595)}.items():
            with self.subTest(name):
                out, count = self._withheld(self._with_bar(data, 0, rect))
                self.assertEqual(out, ["지적 1번 내용", "지적 2번 내용"])
                self.assertEqual(count, {"rows": 0, "tables": 0})

    def test_withheld_rows_are_counted_once(self):
        tail = ["", "", "", "이어진 뒷말", ""]
        masked = ["제조", "기타", "[별표 1] 9.1", "0000 0000", "보완완료"]
        first = self._first(self._row(1), self._row(2))
        cases = {
            "가려진 두 줄": (1, 2, [[(self.X, 500, [self.KO, self._row(1), self._row(2),
                                             self._row(3)], (1, 3))]]),
            "뒷말이 가려진 지적": (2, 1, [first, [(self.X, 60, [tail, self._row(3)], (0,))]]),
            "앞이 가려진 지적": (2, 1, [self._first(self._row(1), self._row(2), covered=(2,)),
                                 [(self.X, 60, [tail, self._row(3)], ())]]),
            "0000 줄": (2, 1, [[(self.X, 500, [self.KO, self._row(1), masked, self._row(2)], ())]]),
        }
        for name, (kept, dropped, pages) in cases.items():
            with self.subTest(name):
                out, count = self._withheld(self._pdf(pages))
                self.assertEqual((len(out), count["rows"]), (kept, dropped))

    def test_bar_that_fits_no_row_drops_the_table_and_is_marked(self):
        import fitz
        table = _StubTable([_StubRow([(0, 0, 40, 20)]), _StubRow([(0, 20, 40, 40)])], (0, 0, 100, 40))
        bar = fitz.Rect(60, 5, 95, 15)
        self.assertEqual(g._pdf_redacted_rows(table, 2, [], [bar]), (frozenset({0, 1}), False))
        self.assertEqual(g._pdf_redacted_rows(table, 2, [], []), (frozenset(), True))
        data = self._pdf([self._first(self._row(1), self._row(2))])
        with mock.patch.object(g, "_pdf_redacted_rows", return_value=(frozenset({0, 1, 2}), False)):
            self.assertEqual(self._withheld(data), ([], {"rows": 2, "tables": 1}))

    def test_row_with_its_own_key_cells_is_not_a_piece(self):
        """여백 때문에 빈 열이 더 잡힌 표 — 가려진 줄 다음의 멀쩡한 줄까지 버리지 않는다."""
        import fitz
        def row(y, *xs):
            return _StubRow([(x, y, x + 9, y + 20) if x is not None else None for x in xs])
        n = None
        table = _StubTable([row(0, 0, 10, 20, 30, 40, 50, 60, 70),
                            row(20, n, 10, 20, 30, 40, n, n, n),
                            row(40, n, n, n, n, 40, 50, n, n)], (0, 0, 80, 60))
        bar = fitz.Rect(40, 4, 49, 14)
        self.assertEqual(g._pdf_redacted_rows(table, 3, [], [bar], (10.0, 20.0, 30.0)),
                         (frozenset({0}), True))
        self.assertEqual(g._pdf_redacted_rows(table, 3, [], [bar]), (frozenset({0, 1, 2}), True))
        lower = fitz.Rect(40, 44, 49, 54)
        self.assertEqual(g._pdf_redacted_rows(table, 3, [], [lower], (10.0, 20.0, 30.0)),
                         (frozenset({1, 2}), True))

    def test_key_column_edges_need_matching_columns(self):
        colmap = {"area": 0, "severity": 1, "legal_basis": 2, "summary": 3}
        self.assertEqual(g._key_column_edges(colmap, (1.0, 2.0, 3.0, 4.0, 5.0), 4), (1.0, 2.0, 3.0))
        self.assertEqual(g._key_column_edges(colmap, (1.0, 2.0, 3.0, 4.0, 5.0), 5), ())

    def test_wide_continued_table_keeps_rows_after_a_covered_tail(self):
        """앞 쪽 지적의 가려진 뒷말 다음 줄들은 빈 열이 많아도 남는다."""
        real = g._pdf_redacted_rows
        seen = []
        def spy(table, count, covered, bars, key_edges=()):
            seen.append(key_edges)
            return real(table, count, covered, bars, key_edges)
        data = self._pdf([self._first(self._row(1)),
                          [(self.X, 60, [self._row(2), self._row(3)], ())]])
        with mock.patch.object(g, "_pdf_redacted_rows", side_effect=spy):
            self.assertEqual(self._withheld(data)[1], {"rows": 0, "tables": 0})
        self.assertEqual([len(k) for k in seen], [3, 3])

    BAR = "█"

    def _items_page(self, page, top, lines, *, head=True, side_bar=False, cells=True):
        """요약 칸에 여러 글줄이 든 표 한 줄. 글줄 앞 두 칸 = 들여쓰기, █ = 거기서 끝까지 막대,
        █(글) = 막대 아래에 글자가 남음."""
        import fitz
        font, xs, y = {"fontname": "korea", "fontsize": 8}, self.X, top
        if head:
            for c, text in enumerate(self.KO):
                page.draw_rect(fitz.Rect(xs[c], y, xs[c + 1], y + 26), width=0.7)
                page.insert_text((xs[c] + 3, y + 16), text, **font)
            y += 26
        bottom = y + 8 + 15 * len(lines)
        for c, text in enumerate(["제조", "기타", "[별표 1] 6.2", "", "보완완료"] if cells else [""] * 5):
            page.draw_rect(fitz.Rect(xs[c], y, xs[c + 1], bottom), width=0.7)
            page.insert_text((xs[c] + 3, y + 16), text, **font)
        for n, line in enumerate(lines):
            base = y + 14 + 15 * n
            shown, _, under = line.partition(self.BAR)
            indent = 10 if shown[:2] == "  " else 0
            x = xs[3] + 4 + indent
            page.insert_text((x, base), shown.strip(), **font)
            if self.BAR in line:
                if shown.strip():
                    x += 10 if shown.strip() == "-" else 90
                page.insert_text((x + 4, base), under, **font)
                page.draw_rect(fitz.Rect(x, base - 8, xs[4] - 6, base + 2),
                               color=(0, 0, 0), fill=(0, 0, 0))
        if side_bar:
            page.draw_rect(fitz.Rect(xs[2] + 4, y + 20, xs[3] - 6, y + 30),
                           color=(0, 0, 0), fill=(0, 0, 0))
        return bottom

    def _items(self, *lines, tail=(), **kw):
        import fitz
        doc = fitz.open()
        self._items_page(doc.new_page(), 500, lines, **kw)
        if tail:
            page = doc.new_page()
            y = self._items_page(page, 60, tail, head=False, cells=False)
            for c, text in enumerate(self._row(3)):
                page.draw_rect(fitz.Rect(self.X[c], y, self.X[c + 1], y + 26), width=0.7)
                page.insert_text((self.X[c] + 3, y + 16), text, fontname="korea", fontsize=8)
        count = {}
        rows = g._extract_deficiency_table(doc.tobytes(), "doc", count)
        doc.close()
        return rows, count["rows"]

    def test_whole_items_survive_when_other_items_are_hidden(self):
        """식약처가 몇 항목만 통째로 가린 줄 — 남은 항목은 온전하니 싣고, 가린 수를 남긴다."""
        cases = {
            "가운데": (["- 첫째 항목을", "  마련할 것", "█", "  █", "- 셋째 항목을 정할 것"], 1),
            "앞과 뒤": (["█", "- 둘째 항목을 정할 것", "█", "  █"], 2),
            "잇달아": (["- 첫째 항목을 정할 것", "█", "█", "  █"], 2),
            "항목 표시가 보임": (["- 첫째 항목을 정할 것", "- █", "  █", "- █"], 2),
        }
        for name, (lines, hidden) in cases.items():
            with self.subTest(name):
                rows, withheld = self._items(*lines)
                self.assertEqual((len(rows), withheld), (1, 0))
                self.assertEqual(rows[0]["hidden_items"], hidden)
                self.assertIn("항목을 정할 것", rows[0]["summary"])

    def test_row_is_dropped_when_any_condition_fails(self):
        whole = "- 첫째 항목을 정할 것"
        cases = {
            "막대가 항목 첫머리에서 시작하지 않음": [whole, "- 둘째 항목은", "  █"],
            "첫 글줄이 들여쓴 막대": ["  █", whole, "█"],
            "막대와 같은 줄에 보이는 글": [whole, "- 앞말 █"],
            "막대 다음 글이 새 항목이 아님": [whole, "█", "  뒷말을 정할 것"],
            "막대 아래 글자가 남음": [whole, "█가려진 글자", "- 셋째 항목을 정할 것"],
            "막대 아래 줄표가 남음": [whole, "█-", "- 셋째 항목을 정할 것"],
            "항목 표시가 없음": ["첫째 항목을 정할 것", "█"],
            "모두 가려짐": ["- █", "- █"],
        }
        for name, lines in cases.items():
            with self.subTest(name):
                self.assertEqual(self._items(*lines), ([], 1))
        with self.subTest("다른 칸에도 막대"):
            self.assertEqual(self._items(whole, "█", side_bar=True), ([], 1))

    def test_untouched_rows_carry_no_mark(self):
        rows, withheld = self._items("- 첫째 항목을 정할 것", "- 둘째 항목을 정할 것")
        self.assertEqual((len(rows), withheld), (1, 0))
        self.assertNotIn("hidden_items", rows[0])

    def test_partly_hidden_row_across_pages(self):
        whole = "- 첫째 항목을 정할 것"
        cases = {
            "보이는 문장이 이어짐": ([whole, "█", "- 셋째 항목을"], ["  마련할 것"], 2, 0),
            "가려진 채 끝나고 새 항목": ([whole, "█"], ["- 셋째 항목을 정할 것"], 2, 0),
            "가려진 항목의 뒷말이 보임": ([whole, "█"], ["  뒷말을 정할 것"], 1, 1),
            "뒷부분에 막대": ([whole, "█"], ["- 셋째 항목을 정할 것", "█"], 1, 1),
        }
        for name, (lines, tail, kept, dropped) in cases.items():
            with self.subTest(name):
                rows, withheld = self._items(*lines, tail=tail)
                self.assertEqual((len(rows), withheld), (kept, dropped))
                self.assertEqual(rows[-1]["summary"], "지적 3번 내용")
                self.assertEqual(rows[0].get("hidden_items"), 1 if kept == 2 else None)

    def test_split_word_is_joined_only_when_sure(self):
        joined = [("세척 밸", "리데이션을 실시할 것"), ("절차를 마", "련할 것"), ("시험에 사용", "되는 장비"),
                  ("제조설비에 대하여 청결", "을 유지할 것"), ("데이터를 관리", "할 것"), ("공정에 대한 평", "가를 수행")]
        apart = [("추가 설명", "자료를 제출할 것"), ("교차오염 방지 세부", "방안을 마련할 것"),
                 ("절차 및", "주기 등을 마련할 것"), ("점검을", "할 것"), ("오염되지 않도록", "할 것"),
                 ("평가가", "되지 않음"), ("구성요소", "(시험자 등)"), ("미흡,", "정기청소"), ("관련한", "이 장비"),
                 ("시료를 본", "균주에"),
                 ("크로마토", "이 장비"), ("엑셀 스프", "레드시트에")]
        for left, right in joined:
            with self.subTest(left):
                self.assertTrue(g._is_split_word(left, right))
        for left, right in apart:
            with self.subTest(left):
                self.assertFalse(g._is_split_word(left, right))
        with mock.patch.object(g, "_known_words", return_value=frozenset()):
            self.assertFalse(any(g._is_split_word(*pair) for pair in joined))

    def _narrow(self, lines, tail=()):
        """요약 칸 글줄을 적힌 그대로(줄 끝 빈칸까지) 찍은 표."""
        import fitz
        font, xs = {"fontname": "korea", "fontsize": 8}, (40, 90, 130, 230, 230 + 8 * 8 + 8)
        doc = fitz.open()

        def row(page, y, cells, texts):
            bottom = y + 10 + 14 * len(texts)
            for c in range(4):
                page.draw_rect(fitz.Rect(xs[c], y, xs[c + 1], bottom), width=0.7)
                if c < 3:
                    page.insert_text((xs[c] + 3, y + 14), cells[c], **font)
            for n, text in enumerate(texts):
                page.insert_text((xs[3] + 4, y + 14 + 14 * n), text, **font)
            return bottom
        page = doc.new_page()
        y = row(page, 600, self.KO[:3], [self.KO[3]])
        row(page, y, ["제조", "기타", "제6.2호"], lines)
        if tail:
            page = doc.new_page()
            y = row(page, 60, ["", "", ""], tail)
            row(page, y, ["시험실", "기타", "제7호"], ["가나다라마바관리", "할 것"])
        rows = g._extract_deficiency_table(doc.tobytes(), "doc")
        doc.close()
        return [r["summary"] for r in rows]

    def test_line_end_space_decides_the_joint(self):
        cases = {
            "낱말 중간": (["가나다라마바 밸", "리데이션을"], "가나다라마바 밸리데이션을"),
            "빈칸 글자가 있음": (["가나다라마바관리 ", "할 것"], "가나다라마바관리 할 것"),
            "짧은 줄": (["데이터 관리", "할 것을 정하"], "데이터 관리 할 것을 정하"),
        }
        for name, (lines, text) in cases.items():
            with self.subTest(name):
                self.assertEqual(self._narrow(lines), [text])

    def test_split_word_across_pages(self):
        self.assertEqual(self._narrow(["가나다라마바관리"], ["할 것"]), ["가나다라마바관리할 것"] * 2)
        self.assertEqual(self._narrow(["가나다라마바관리 "], ["할 것"])[0], "가나다라마바관리 할 것")

    def test_stored_wording_survives_a_spacing_change(self):
        def row(summary, **extra):
            return {"area": "제조", "severity": "기타", "legal_basis": "제1호", "summary": summary,
                    "followup": "", **extra}
        stored = [row("세척 밸 리데이션을 할 것"), row("기록할 것")]
        today = [row("세척 밸리데이션을 할 것", hidden_items=1), row("기록할 것"), row("새 지 적")]
        kept = g.keep_stored_wording(stored, today)
        self.assertEqual([r["summary"] for r in kept], ["세척 밸 리데이션을 할 것", "기록할 것", "새 지 적"])
        self.assertEqual(kept[0]["hidden_items"], 1)
        self.assertEqual(today[0]["summary"], "세척 밸리데이션을 할 것")
        self.assertEqual(g.keep_stored_wording(None, today), today)

        import raw_update
        text = "본문 " * 40
        old = {"attachment_text": text, "gmp_deficiencies": stored}
        same = raw_update.decide(g.SOURCE_MFDS, old, {"attachment_text": text, "gmp_deficiencies": [
            row("세척 밸리데이션을 할 것"), row("기록할 것")]})
        self.assertEqual(same["kind"], "same")
        self.assertNotIn("observations_held", same)   # 글이 같다고 본 것이지 표를 붙잡아 둔 것이 아니다
        more = raw_update.decide(g.SOURCE_MFDS, old, {"attachment_text": text, "gmp_deficiencies": today})
        self.assertEqual(more["kind"], "same")   # 새 줄이 늘면 저장된 표를 그대로 두고 알린다(#2829)
        self.assertEqual(more["observations_held"]["observations"], [2, 3])

    def _spans(self, pages, bar=None):
        """pages = (y 시작, 줄마다 [(열, 걸친 줄 수, 글)], 옮긴 x). bar = (쪽, 줄, 열) 칸을 막대로 덮는다."""
        import fitz
        doc = fitz.open()
        for number, (top, rows, *moved) in enumerate(pages):
            page = doc.new_page()
            xs = [x + sum(moved) for x in self.X]
            for r, row in enumerate(rows):
                for c, span, text in row:
                    y = top + r * 26
                    page.draw_rect(fitz.Rect(xs[c], y, xs[c + 1], y + 26 * span), width=0.7)
                    page.insert_text((xs[c] + 3, y + 16), text, fontname="korea", fontsize=8)
                    if bar == (number, r, c):
                        page.draw_rect(fitz.Rect(xs[c] + 2, y + 18, xs[c + 1] - 2, y + 25),
                                       color=(0, 0, 0), fill=(0, 0, 0))
        rows = g._extract_deficiency_table(doc.tobytes(), "doc")
        doc.close()
        return [(r["area"], r["severity"], r.get("merged_cells")) for r in rows]

    def _line(self, n, *front):
        return [*front, (2, 1, f"제{n}호"), (3, 1, f"지적 {n}번"), (4, 1, "완료")]

    def test_merged_cells_are_filled_and_blank_cells_stay_blank(self):
        head = [(c, 1, t) for c, t in enumerate(self.KO)]
        both = {"area": "merged", "severity": "merged"}
        page = (400, [
            head, self._line(1, (0, 2, "제조"), (1, 3, "기타")), self._line(2), self._line(3, (0, 1, "")),
            self._line(4, (0, 2, "시험실"), (1, 2, "-*")), self._line(5)])
        self.assertEqual(self._spans([page]), [
            ("제조", "기타", None), ("제조", "기타", both), ("", "기타", {"severity": "merged"}),
            ("시험실", "", None), ("시험실", "", {"area": "merged"})])
        self.assertEqual(self._spans([page], bar=(0, 1, 0))[1], ("", "기타", {"severity": "merged"}))

    def test_area_carries_to_the_first_row_of_the_next_page_only(self):
        head = [(c, 1, t) for c, t in enumerate(self.KO)]
        first = (400, [head, self._line(1, (0, 1, "제조"), (1, 1, "기타"))])
        rest = [self._line(2, (0, 2, ""), (1, 1, "기타")), self._line(3, (1, 1, "중요")),
                self._line(4, (0, 1, ""), (1, 1, "기타"))]
        prev = {"area": "prev_page"}
        want = [("제조", "기타", None), ("제조", "기타", prev), ("제조", "중요", prev), ("", "기타", None)]
        self.assertEqual(self._spans([first, (60, rest)]), want)
        self.assertEqual(self._spans([first, (60, [head, *rest])]), want)
        self.assertEqual(self._spans([first, (60, [head, *rest], 10)])[1], ("", "기타", None))
        self.assertEqual(self._spans([first, (60, rest)], bar=(0, 1, 3))[0], ("", "기타", None))
        blank = self._line(2, (0, 1, "시험실"), (1, 1, ""))
        self.assertEqual(self._spans([first, (60, [blank, self._line(3, (0, 1, "제조"), (1, 1, "기타"))])])[1],
                         ("시험실", "", None))
        self.assertEqual(self._spans([first, (60, [head, self._line(2, (0, 1, ""), (1, 1, ""))])])[1],
                         ("", "", None))
        self.assertEqual(self._spans([first, (60, []), (60, [head, *rest])])[1], ("", "기타", None))

    def test_merged_grade_cell_that_crosses_the_page(self):
        """합쳐진 중대도 칸이 쪽을 넘어와도 지적이 빠지거나 앞 지적에 붙지 않는다. 중대도는 짐작하지 않는다."""
        ko = [(c, 1, t) for c, t in enumerate(self.KO)]

        def line(n, *front, basis=None):
            return [*front, (2, 1, f"별표 {n}" if basis is None else basis), (3, 1, f"지적 {n}번"), (4, 1, "완료")]
        first = (400, [ko, line(1, (0, 1, "제조"), (1, 1, "기타"))])
        prev = {"area": "prev_page"}
        new = [line(2, (0, 1, "시험실"), (1, 2, "")), line(3, (0, 1, "원자재"))]
        self.assertEqual(self._spans([first, (60, new)])[1:], [("시험실", "", None), ("원자재", "", None)])
        self.assertEqual(len(self._spans([first, (60, [new[0], line(3, (0, 1, "원자재"), basis="없음")])])), 1)
        self.assertEqual(len(self._spans([first, (60, [new[0], line(3, (0, 1, "원자재"), (1, 1, "합계"))])])), 1)
        tail = line("끝", (0, 2, ""), (1, 2, ""), basis="")
        self.assertEqual(self._spans([first, (60, [tail, line(2)])]),
                         [("제조", "기타", None), ("제조", "", prev)])
        self.assertEqual(self._spans([first, (60, [tail, line("또", basis="")])]), [("제조", "기타", None)])
        # 첫 줄은 근거까지 두 쪽에 걸쳐 갈릴 수 있어 앞 지적에 잇는다.
        split = [(0, 1, ""), (1, 1, ""), (2, 1, "제2호"), (3, 1, "할 것"), (4, 1, "")]
        self.assertEqual(self._spans([first, (60, [split])]), [("제조", "기타", None)])

    def test_only_a_cell_that_reaches_the_row_is_copied(self):
        import fitz

        def fill(cells, texts, **more):
            rows = [_StubRow(c) for c in cells]
            for n, row in enumerate(rows):
                row.bbox = (0, n * 10, 20, n * 10 + 10)
            texts = [list(t) for t in texts]
            marks, start = more.pop("marks", []), more.pop("start", 0)
            made = g._fill_merged_cells(_StubTable(rows, (0, 0, 20, len(rows) * 10)), texts,
                                        {"area": 0, "severity": 1}, (0., 10., 20.), 0, marks,
                                        more.pop("above", ""), start)
            return texts, made
        tall, short, sev = (0, 0, 10, 20), (0, 0, 10, 10), [(10, 0, 20, 10), (10, 10, 20, 20)]
        texts = [["제조", "기타"], [None, "기타"]]
        filled = [["제조", "기타"], ["제조", "기타"]]
        self.assertEqual(fill([[tall, sev[0]], [None, sev[1]]], texts), (filled, {1: {"area": "merged"}}))
        self.assertEqual(fill([[short, sev[0]], [None, sev[1]]], texts), (texts, {}))
        self.assertEqual(fill([[tall, sev[0]], [None, sev[1]]], texts, marks=[fitz.Rect(1, 12, 9, 18)]),
                         (texts, {}))
        self.assertEqual(fill([[tall, sev[0]], [None, sev[1]]], texts, start=2), (texts, {}))
        hollow = [["시험실", ""], ["시험실", None]]
        self.assertEqual(fill([[short, (10, 0, 20, 20)], [(0, 10, 10, 20), None]], hollow, above="제조"),
                         (hollow, {}))
        for text, value in (("시설\n장비", "시설 장비"), ("-*", ""), ("**", ""), ("시험" + "0" * 12, ""), (None, "")):
            self.assertEqual(g._merged_value(text), value)

    def test_stored_rows_survive_merged_cell_values(self):
        def row(*cells, **extra):
            return {**dict(zip(g._DEFICIENCY_FIELDS, cells)), **extra}
        stored = [row("", "기타", "제1호", "가", "완료"), row("기타", "제2호", "나", "완료", "")]
        today = [row("제조", "기타", "제1호", "가", "완료", merged_cells={"area": "merged"}),
                 row("제조", "기타", "제2호", "나", "완료", merged_cells={"area": "merged"}),
                 row("제조", "기타", "제3호", "다", "완료", merged_cells={"area": "merged"})]
        self.assertEqual(g.keep_stored_wording(stored, today), [*stored, today[2]])
        self.assertEqual(g.keep_stored_wording([row("시험실", "기타", "제3호", "다", "완료")], today[2:]), today[2:])

    def test_partly_hidden_row_on_a_page_without_header(self):
        import fitz
        doc = fitz.open()
        self._items_page(doc.new_page(), 500, ["- 첫째 항목을 정할 것"])
        self._items_page(doc.new_page(), 60, ["- 둘째 항목을 정할 것", "█"], head=False)
        rows = g._extract_deficiency_table(doc.tobytes(), "doc")
        doc.close()
        self.assertEqual([r.get("hidden_items") for r in rows], [None, 1])

    def test_row_split_by_bar_edges_is_not_trusted(self):
        import fitz
        table = _StubTable([_StubRow([(x, 0, x + 9, 20) for x in (0, 10, 20, 30)]),
                            _StubRow([None, None, None, (30, 20, 39, 40)])], (0, 0, 40, 40))
        table.rows[0].bbox = (0, 0, 40, 20)
        columns = ({"area": 0, "severity": 1, "legal_basis": 2, "summary": 3}, (0., 10., 20., 30., 40.))
        with mock.patch.object(g, "_hidden_item_count", return_value=(1, False)):
            def found(t):
                return g._partly_hidden_rows(None, t, [0], [fitz.Rect(30, 2, 39, 12)], [],
                                             (0., 10., 20.), columns)
            self.assertEqual(found(table), {})
            self.assertEqual(found(_StubTable(table.rows[:1], (0, 0, 40, 20))), {0: (1, False)})

    def test_partly_hidden_rows_hold_the_summary_text(self):
        rows = [{"area": "제조", "severity": "기타", "legal_basis": "제1호", "summary": "- 가", "followup": ""}]
        text = "의약품 제조소 정기 실태조사 결과 지적(보완)사항 있음 품질경영 기타 [별표 1] 제1호 앞말"
        for hidden in (0, 2):
            marked = [{**rows[0], **({"hidden_items": hidden} if hidden else {})}]
            with self.subTest(hidden), mock.patch.object(g, "_get_bytes", return_value=b"%PDF-1.7"), \
                    mock.patch.object(g.time, "sleep"), \
                    mock.patch.object(g, "_pdf_uncovered", return_value=(b"x", 0)), \
                    mock.patch.object(g, "_extract_pdf_text", return_value=(text, "pdf-ok")), \
                    mock.patch.object(g, "_extract_deficiency_excerpt", return_value="요약"), \
                    mock.patch.object(g, "_parse_deficiency_table", return_value=(marked, "extracted")):
                parsed = g._parse_attachment("doc")
                self.assertEqual(parsed.deficiency_excerpt, "" if hidden else "요약")
                self.assertEqual(g.attachment_payload_fields(parsed, False)["gmp_deficiencies"], marked)

    def test_withheld_count_reaches_the_payload_and_holds_the_summary(self):
        """줄을 모두 뺀 결과서가 끊긴 요약문으로 대신 실리지 않는다."""
        title = "의약품 제조소 정기 실태조사 결과"
        text = f"{title} 평가 결과: 지적(보완)사항 있음 품질경영 기타 [별표 1] 제1호 앞말"
        with mock.patch.object(g, "_get_bytes", return_value=b"%PDF-1.7"), \
                mock.patch.object(g.time, "sleep"), \
                mock.patch.object(g, "_deficiency_table_enabled", return_value=True), \
                mock.patch.object(g, "_pdf_uncovered", return_value=(b"x", 0)), \
                mock.patch.object(g, "_extract_pdf_text", return_value=(text, "pdf-ok")), \
                mock.patch.object(g, "_extract_deficiency_table",
                                  side_effect=lambda d, i, w: w.update(rows=2, tables=1) or []):
            parsed = g._parse_attachment("doc")
        self.assertEqual(parsed.deficiency_excerpt, "")
        self.assertTrue(g.attachment_manual_review(parsed))
        fields = g.attachment_payload_fields(parsed, True)
        self.assertEqual(fields["gmp_deficiency_withheld_rows"], 2)
        self.assertEqual(fields["gmp_deficiency_unlocated_tables"], 1)
        from recollect_mfds_gmp_attachment import _ATTACHMENT_KEYS
        self.assertLessEqual({"gmp_deficiency_withheld_rows", "gmp_deficiency_unlocated_tables"},
                             set(_ATTACHMENT_KEYS))

    def test_unread_table_leaves_a_warning(self):
        moved = tuple(x + (0 if i in (0, 5) else 12) for i, x in enumerate(self.X))
        with mock.patch.object(g, "log") as log:
            self._summaries([self._first(self._row(1)), [(moved, 60, [self._row(2)], ())]])
        self.assertTrue(any("읽지 못한 표" in str(c) and "[2]" in str(c)
                            for c in log.call_args_list))


class DeficiencyRowGapTest(unittest.TestCase):
    """원문에 보이는 지적 줄·적힌 총 건수와 읽은 줄 수의 자동 대조."""

    TEXT = ("평가 결과: 지적(보완)사항 있음\n- 지적(보완)사항 분류 : 중요 1건, 기타 2건\n"
            "분야 구분 근거 법령 지적(보완)사항 요약\n제조 중요 [별표 1] 6.1 가\n"
            "시험실\n기타\n[별표 1] 7.1 나\n제조 기타 [별표 1] 8.1 다")

    def _gap(self, rows, text=None, **extra):
        return g.deficiency_row_gap({
            "attachment_text": self.TEXT if text is None else text,
            "gmp_deficiency_table_status": "extracted",
            "gmp_deficiencies": [{"summary": "x"}] * rows, **extra})

    def test_stated_total(self):
        cases = {
            self.TEXT: 3,
            "지적(보완)사항 분류 : 기타(Other) 6건": 6,
            "지적(보완)사항 문류: 기타 4건 분야": 4,
            "지적사항 분류 : ** 2건": 2,
            "보완 기한 30건 이내": None,
            "": None,
        }
        for text, want in cases.items():
            with self.subTest(text=text[:30]):
                self.assertEqual(g.stated_deficiency_total(text), want)

    def test_complete_reading_is_quiet(self):
        self.assertEqual(self._gap(3), "")

    def test_missing_rows_are_reported(self):
        self.assertIn("원문 지적 줄 3 · 적힌 총 건수 3 · 읽은 줄 2", self._gap(2))

    def test_stated_total_without_any_row_is_reported(self):
        self.assertTrue(self._gap(0, "지적사항 분류 : 기타 2건"))

    def test_more_rows_than_stated_is_reported(self):
        self.assertTrue(self._gap(4))

    def test_several_findings_in_one_row_is_quiet(self):
        self.assertEqual(self._gap(1, "지적사항 분류 : 기타 5건 제조 기타 [별표 1] - 가 - 나"), "")

    def test_covered_documents_without_a_count_are_not_compared(self):
        self.assertEqual(self._gap(1, attachment_covered_words=4), "")

    def test_withheld_rows_count_as_accounted(self):
        self.assertEqual(self._gap(1, gmp_deficiency_withheld_rows=2), "")
        self.assertEqual(self._gap(0, gmp_deficiency_withheld_rows=3, attachment_covered_words=9), "")
        self.assertIn("가려져 싣지 않은 줄 1", self._gap(1, gmp_deficiency_withheld_rows=1))
        self.assertTrue(self._gap(1, gmp_deficiency_withheld_rows=1, attachment_covered_words=9))

    def test_untried_documents_are_not_compared(self):
        self.assertEqual(self._gap(0, gmp_deficiency_table_status=""), "")

    def test_gap_reaches_the_collection_health(self):
        import collect_intake as ci
        health = {"enabled": True, "attempted": 0, "extracted": 0, "failed": 0,
                  "warnings": [], "row_gaps": []}
        item = SimpleNamespace(document_id="gmpinspect-x", firm="", raw_payload={
            "attachment_text": self.TEXT, "gmp_deficiency_table_status": "extracted",
            "gmp_deficiencies": [{"summary": "x"}]})
        g._tally_deficiency_table_health(health, item)
        self.assertEqual(len(health["row_gaps"]), 1)
        self.assertTrue(health["row_gaps"][0].startswith("gmpinspect-x: "))
        self.assertEqual(ci.CollectionStats().gmp_deficiency_row_gaps, [])


class TableTextAssessmentTest(unittest.TestCase):
    def test_footnoted_deficiency_table_is_present(self):
        """각주(1)~3))가 낀 결론 줄 + 표 데이터 행 → present(한국코러스 11-20 형)."""
        self.assertEqual(g._assess_deficiency(_FOOTNOTE_TABLE_TEXT), "present")

    def test_header_without_data_row_stays_unknown(self):
        """헤더만 있고 행이 없으면 추정하지 않는다(사람이 본다)."""
        self.assertEqual(g._assess_deficiency(_HEADER_ONLY_TEXT), "unknown")

    def test_footnote_enumeration_alone_is_not_a_row(self):
        """각주의 '품질경영, 시설장비, …' 나열·'중대, 중요, 기타' 는 데이터 행이 아니다."""
        text = ("지적(보완)사항(Deficiencies) 1) 분야: 품질경영, 시설장비, 제조, 시험실 "
                "2) 중대, 중요, 기타로 작성 분야 구분 근거 법령 지적(보완)사항 요약")
        self.assertEqual(g._assess_deficiency(text), "unknown")

    def test_none_wins_over_table_rule(self):
        """'없음' 명시 문서는 표 규칙이 건드리지 않는다(승격 전용·none 우선)."""
        text = "평가 결과 지적(보완)사항 없음 분야 구분 근거 법령 지적(보완)사항 요약 시험실 중요"
        self.assertEqual(g._assess_deficiency(text), "none")

    def test_existing_present_and_none_verdicts_unchanged(self):
        self.assertEqual(g._assess_deficiency("평가 결과: 지적(보완)사항 있음"), "present")
        self.assertEqual(g._assess_deficiency("평가 결과: 적합"), "none")
        self.assertEqual(g._assess_deficiency(""), "unknown")


class AssessWithRowsTest(unittest.TestCase):
    def test_rows_promote_unknown_to_present(self):
        self.assertEqual(g.assess_deficiency_with_rows("판정 불능 본문", 3), "present")

    def test_rows_never_override_none(self):
        self.assertEqual(g.assess_deficiency_with_rows("지적(보완)사항 없음", 2), "none")

    def test_no_rows_keeps_text_verdict(self):
        self.assertEqual(g.assess_deficiency_with_rows("판정 불능 본문", 0), "unknown")


class DeriveTableStatusTest(unittest.TestCase):
    def test_rows_extracted(self):
        self.assertEqual(g.derive_table_status("x", 2, "present"), "extracted")

    def test_none_is_empty(self):
        self.assertEqual(g.derive_table_status("지적(보완)사항 없음", 0, "none"), "empty")

    def test_present_without_rows_is_gate_degraded(self):
        self.assertEqual(g.derive_table_status("본문", 0, "present"), "gate-degraded")

    def test_unknown_without_rows_is_unreadable(self):
        self.assertEqual(g.derive_table_status("본문", 0, "unknown"), "unreadable")

    def test_no_text_is_blank(self):
        self.assertEqual(g.derive_table_status("", 0, "unknown"), "")

    def test_matches_collector_zero_row_rule(self):
        """수집기 `_parse_deficiency_table` 0행 분기와 같은 값을 낸다(규칙 복제 어긋남 방지)."""
        with mock.patch.object(g, "_deficiency_table_enabled", return_value=True), \
                mock.patch.object(g, "_extract_deficiency_table", return_value=[]):
            for text, verdict in (("지적(보완)사항 없음", "none"),
                                  ("평가 결과: 지적(보완)사항 있음", "present"),
                                  ("판정 불능", "unknown")):
                _rows, status = g._parse_deficiency_table(b"", "pdf", text, verdict, "T")
                self.assertEqual(status, g.derive_table_status(text, 0, verdict), verdict)


class ExcerptTrailingNoiseTest(unittest.TestCase):
    """문서 끝 부서명 머리글(글자 사이 공백)이 발췌 꼬리에 붙는 서식 잡음 제거."""

    _GAS = ("❍ 의약품 제조 및 품질관리기준(GMP) 평가 결과: 지적(보완)사항 없음\n"
            "의\n료\n제\n품\n안\n전\n과")

    def test_spaced_department_header_is_stripped(self):
        self.assertEqual(g._extract_deficiency_excerpt(self._GAS),
                         "평가 결과: 지적(보완)사항 없음")

    def test_other_department_headers_are_stripped(self):
        self.assertEqual(g.strip_excerpt_noise("지적(보완)사항 없음 한 약 정 책 과"),
                         "지적(보완)사항 없음")

    def test_real_sentences_and_short_runs_are_kept(self):
        for keep in ("지적(보완)사항 3건 품질경영 미흡",
                     "지적(보완)사항 없음 의 료 제",           # 3토큰 — 문장일 수 있음
                     "지적(보완)사항 있음 시험실 중요 보완완료 의약품안전관리과"):
            self.assertEqual(g.strip_excerpt_noise(keep), keep)

    def test_mid_text_spaced_letters_are_not_touched(self):
        text = "지적(보완)사항 있음 의 료 제 품 안 전 과 관련 시정 요청"
        self.assertEqual(g.strip_excerpt_noise(text), text)

    def test_idempotent(self):
        once = g.strip_excerpt_noise("지적(보완)사항 없음 의 료 제 품 안 전 과")
        self.assertEqual(g.strip_excerpt_noise(once), once)


if __name__ == "__main__":
    unittest.main()
