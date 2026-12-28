"""[2026-08-03] MFDS 한국어 tier 어휘 공백 회귀 테스트.

배경 — Tier 1 로 떨어진 MFDS 30건 중 기존 한국어 목록(`MFDS_GMP_TERMS`·`MFDS_KO_BOOST`)에
걸리는 것이 **0건**이었다. 영어 목록은 같은 개념을 이미 알고 있는데(recall·stability·
container closure) 한국어 목록에만 없던 **어휘 비대칭**이다.

이 파일이 지키는 것은 두 가지다:
  ① 그 4건이 다시 Tier 1 로 떨어지지 않는다(회수).
  ② 새 어휘가 **식품·화장품·의료기기 제외 게이트를 뚫지 않는다**(가장 큰 위험).
     `MFDS_GMP_TERMS` 에 순진하게 넣었을 때 "식품 회수"가 Pending → Likely 로 뒤집혀
     수집·승격되는 것을 실측으로 확인했고, 그래서 tier 전용 층으로 분리했다.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collect_mfds as M


class TestMfdsQaTopicFloor(unittest.TestCase):
    TYPE_GUIDE = "guidance-industry"

    def _tier(self, title, type_or_class=None, body=""):
        toc = type_or_class or self.TYPE_GUIDE
        return M._mfds_tier(toc, M._mfds_relevance(title, body), title, body)

    # ── ① 회수돼야 하는 실제 항목(실측 기반) ─────────────────────────────────
    def test_recovered_real_headlines(self):
        cases = [
            "의약품등 회수·폐기 처리 운영 지침",
            "의약품 수입자 약사감시 수행 절차",
            "의약품등 안정성시험기준 질의응답집",
            "의약품 유사 용기·포장 및 표시 개선 사례집",
        ]
        for title in cases:
            self.assertEqual(self._tier(title), "Tier 2", msg=title)

    # ── ② 제외 도메인은 뚫리면 안 된다(핵심 회귀 가드) ───────────────────────
    def test_excluded_domains_stay_pending_and_tier1(self):
        """식품·화장품·의료기기에 같은 주제어가 있어도 수집 제외·Tier 1 이어야 한다."""
        cases = [
            "식품 회수 명령 안내",
            "건강기능식품 회수 조치",
            "수입식품 회수 절차",
            "화장품 용기·포장 표시 개선",
            "의료기기 안정성시험 가이드",
            "축산물 회수 지침",
        ]
        for title in cases:
            self.assertEqual(M._mfds_relevance(title, ""), "Pending", msg=title)
            self.assertEqual(self._tier(title), "Tier 1", msg=title)

    def test_topic_floor_never_applies_to_pending(self):
        """Pending(수집 제외)인 항목에는 주제어 바닥을 적용하지 않는다."""
        self.assertFalse(M._qa_topic_floor_applies("Pending", 0, "회수 지침", ""))

    def test_topic_floor_never_applies_when_excluded(self):
        """제외어가 하나라도 있으면 적용하지 않는다(관련성이 통과했더라도)."""
        self.assertFalse(M._qa_topic_floor_applies("Likely", 1, "의약품 회수", ""))

    # ── ③ 관련성 판정은 **바뀌지 않았다** ────────────────────────────────────
    def test_relevance_is_untouched_by_topic_terms(self):
        """주제어는 tier 전용이다 — 이게 깨지면 제외 게이트가 약해진다.

        `MFDS_GMP_TERMS` 에 넣었다면 gmp_hits 가 올라 제외 구제 조건이 무너졌을 것이다.
        """
        for term in M.MFDS_QA_TOPIC_TERMS:
            self.assertNotIn(term, M.MFDS_GMP_TERMS,
                              msg=f"{term!r} 가 MFDS_GMP_TERMS 에 들어가면 관련성 판정을 바꾼다")
            self.assertNotIn(term, M.MFDS_KO_BOOST,
                              msg=f"{term!r} 를 KO_BOOST 에 넣으면 Tier 3 로 과승격된다")

    def test_pharma_only_topic_still_pending_without_pharma_signal(self):
        """의약품 신호가 전혀 없는 일반 문서는 주제어만으로 수집되지 않는다."""
        self.assertEqual(M._mfds_relevance("재고 회수 절차 안내", ""), "Pending")

    # ── ④ 기존 동작 불변 ────────────────────────────────────────────────────
    def test_existing_tier3_boost_unchanged(self):
        for title in ["무균 제조소 실태조사 결과", "데이터 완전성 위반 적발"]:
            self.assertEqual(self._tier(title), "Tier 3", msg=title)

    def test_existing_gmp_floor_unchanged(self):
        self.assertEqual(self._tier("의약품 제조소 품질관리 안내"), "Tier 2")

    def test_internal_review_procedures_stay_tier1(self):
        """식약처 **내부** 심사 업무절차는 QA 독자 대상이 아니다 — 승격 금지."""
        cases = [
            "신약 품목허가·심사 업무절차",
            "의약품 심사자문단 구성 및 운영",
            "의약품심사부 민원상담 처리절차",
            "2025년 의약품 허가보고서",
        ]
        for title in cases:
            self.assertEqual(self._tier(title, "guidance-internal"), "Tier 1", msg=title)



class TestMfdsPharmacopoeia(unittest.TestCase):
    """[2026-12-24] 「대한민국약전」은 '의약품' 낱말 없이도 수집 대상이다. 식품·화장품 기준은 딸려 오지 않는다."""

    def test_pharmacopoeia_notices_are_collected(self):
        cases = [
            ("「대한민국약전」 전부개정고시 (제2026-44호, 2026.6.29.)", "notice-final", "Tier 2"),
            ("「대한민국약전」 전부개정고시 (제2026-44호, 2026.6.29.)", "regulation-final", "Tier 2"),
            ("대한민국약전 개정안 작성지침(공무원지침서)", "guidance-internal", "Tier 1"),
            ("「대한민국 약전」 일부개정고시(안) 행정예고", "legislative-notice", "Tier 1"),
        ]
        for title, toc, tier in cases:
            rel = M._mfds_relevance(title, "")
            self.assertEqual(rel, "Possible", msg=title)
            self.assertEqual(M._mfds_tier(toc, rel, title, ""), tier, msg=title)

    def test_food_and_cosmetics_citing_pharmacopoeia_stay_excluded(self):
        for title, body in [
            ("「식품첨가물의 기준 및 규격」 일부개정고시", "시험법은 대한민국약전 일반시험법을 따른다"),
            ("「화장품 안전기준 등에 관한 규정」 일부개정고시", "대한민국약전에 따른 정제수"),
            ("「식품의 기준 및 규격」 고시 전문", ""),
            ("「의료기기 기준규격」 일부개정고시", "대한민국 약전 준용"),
        ]:
            self.assertEqual(M._mfds_relevance(title, body), "Pending", msg=title)

    def test_pharmacopoeia_not_in_rescue_list(self):
        for term in ("대한민국약전", "대한민국 약전"):
            self.assertNotIn(term, M.MFDS_KO_RESCUE_TERMS)
            self.assertNotIn(term, M.MFDS_GMP_TERMS)


class TestMfdsVaccineLyophilisationTerms(unittest.TestCase):
    """[2026-12-24] 백신·국가출하승인·동결건조·보툴리눔 안내서는 '의약품' 낱말 없이도 수집 대상이다.
    식품·화장품·의료기기 문서는 이 낱말이 있어도 제외 그대로다."""

    TERMS = ("백신", "국가출하승인", "동결건조", "보툴리눔")

    def test_missed_guidance_titles_are_collected(self):
        # 장부(intake_exclusion)의 relevance_pending 에 남아 있던 실제 제목들.
        for title in [
            "코로나19 바이러스벡터 백신 국가출하승인 가이드라인",
            "코로나19 유전자재조합 백신 국가출하승인 가이드라인",
            "코로나19 mRNA 백신 국가출하승인 가이드라인",
            "동결건조공정 중 작업원 간섭 최소화 관련 고려사항",
            "보툴리눔 독소제제 심사 시 고려사항",
            "예방용 mRNA 백신 평가 가이드라인",
        ]:
            self.assertEqual(M._mfds_relevance(title, ""), "Possible", msg=title)

    def test_food_cosmetics_device_with_terms_stay_excluded(self):
        for title in [
            "동결건조 커피 등 식품의 기준 및 규격 일부개정고시",
            "동결건조 화장품 표시·광고 가이드라인",
            "식품 동결건조 과일 제조 안내",
            "보툴리눔 독소 유사 성분 화장품 광고 관리 지침",
            "백신 보관용 의료기기 냉장고 허가심사 가이드라인",
        ]:
            self.assertEqual(M._mfds_relevance(title, ""), "Pending", msg=title)

    def test_terms_not_in_rescue_or_gmp_lists(self):
        for term in self.TERMS:
            self.assertIn(term, M.MFDS_PHARMA_LEGISLATIVE_TERMS)
            self.assertNotIn(term, M.MFDS_KO_RESCUE_TERMS)
            self.assertNotIn(term, M.MFDS_GMP_TERMS)


class TestMfdsPharmaTitleTerms(unittest.TestCase):
    """[2026-12-26] '의약품' 낱말 없이 약의 종류·법령 이름만 쓴 제목도 수집한다. 제목은 모두 실제 게시글이다."""

    def test_missed_drug_titles_are_collected(self):
        for title in [
            "첨단재생바이오법 자주묻는 질의응답집(인체세포등 관리업 분야)",
            "의료용 마약류 프로포폴 안전사용기준",
            "「마약류 관리에 관한 법률 시행규칙」 일부개정령(안) 입법예고(식품의약품안전처 공고 제2026-480호)",
            "항체-약물 복합체의 임상시험 시 비임상시험 가이드라인",
            "비근치적 환경에서 항암제 초기 임상시험의 대상자 선정시 고려사항",
            "초기 알츠하이머병 치료제의 임상시험 시 고려사항",
            "호흡기 세포융합 바이러스 감염: 치료를 위한 항바이러스제 개발 시 고려사항",
            "정맥주사용 B형 간염 사람면역글로불린제제의 안전성·유효성 평가 가이드라인",
            "고혈압과 이상지질혈증 치료 복합제 질의응답집",
            "개량신약 허가사례집",
            "함량이 다른 경구용 고형제제의 생동성시험 가이드라인",
            "2026년 바이오생약국 소관 제조ㆍ유통관리 기본계획",
        ]:
            self.assertEqual(M._mfds_relevance(title, ""), "Possible", msg=title)

    def test_other_field_titles_stay_excluded(self):
        for title in [
            # 의료기기
            "디지털치료기기의 임상시험계획서 작성 가이드라인 우울장애",
            "디지털치료제 허가 사례집", "디지털 치료제 허가 사례집",
            "디지털의료기기(치료용 소프트웨어)의 임상시험 설계 시 고려사항(민원인 안내서): 틱장애",
            "자가검사용 마약류 검사 체외진단의료기기 개발 및 성능 평가 시 고려사항",
            "서방형 약물전달재 기술문서 및 임상시험계획서 작성 가이드라인",
            "고위험성감염체 체외진단시약 성능평가 가이드라인", "정형용 이식용뼈 심사 가이드라인",
            "2026년 의료기기분야 제조ㆍ유통관리 기본계획",
            # 식품·화장품·위생용품
            "「식품 및 축산물 안전관리인증기준」 일부개정고시(제2026-101호, 2026.12.24.)",
            "기능성화장품 심사를 위한 질의응답집",
            "식품첨가물 복합제제 표시 안내", "복합제제 세척제 표시 안내",
            "「위생용품 관리법 시행규칙」일부개정령안 재입법예고(식품의약품안전처 공고 제2026-587호)",
            # 조직 내부 업무
            "바이오생약심사부 심사자 교육훈련",
            "식품의약품안전처와 그 소속기관 직제 시행규칙 일부 개정령(안) 입법예고(식품의약품안전처 공고 제2026-592호)",
        ]:
            self.assertEqual(M._mfds_relevance(title, ""), "Pending", msg=title)

    def test_terms_are_read_from_the_title_only(self):
        self.assertEqual(M._mfds_relevance("2026년 식중독 표준업무 지침", "항암제·치료제 복용 환자 주의"), "Pending")

    def test_rule_change_is_visible_to_the_exclusion_ledger(self):
        # 이미 버린 글이 새 규칙으로 다시 판정되려면 지문이 이 목록을 따라가야 한다
        import intake_exclusion
        names = [n for n, _ in intake_exclusion.rule_closure(("_mfds_relevance",), ("collect_mfds",))]
        self.assertIn("MFDS_PHARMA_TITLE_RE", names)


if __name__ == "__main__":
    unittest.main()
