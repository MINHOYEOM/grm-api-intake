"""조항 원문 페이지 읽는 순서 (2026-12-22 · 대표 승인 시안 03).

1. 순서: 제목·대조일 → 본문 → 이 조항을 인용한 지적 → 경고서한 통계 → 같은 주제 지적 → 용어 → 구독 칸 → 공식 원문 링크·앞뒤 조항.
2. 인용 지적 카드는 본문에서 고른 구체적인 한 문장을 **원문 그대로** 먼저 보이고, 전문은 같은 카드에 그대로 둔다.
   FDA 경고서한 지적은 첫 문장이 조항 요건을 되풀이하는 인용 문구라 세 건이 같아 보였다(211.192 국·영 실측).
   고를 문장이 없으면 종전 표시(전문 4줄 접기).
3. 휴대폰 목차는 한 줄로 접는다 — 목록은 HTML 에 그대로 남는다.
"""
from __future__ import annotations

import pathlib
import sys
import re
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "web"))
import clause_text_page as ctp  # noqa: E402

PAGE = (REPO / "web" / "templates" / "clause_text.html").read_text(encoding="utf-8")

# 2026-11 FDA 경고서한 지적(공개 원문, 211.192) 앞부분 — 실제 저장 본문의 꼴 그대로.
WL_EN = [
    "Your firm failed to thoroughly investigate any unexplained discrepancy or failure of a batch or any of its "
    "components to meet any of its specifications, whether or not the batch has already been distributed "
    "(21 CFR 211.192). You failed to adequately investigate multiple out-of-specification (OOS) and out-of-limit "
    "(OOL) results from your drug component and over-the-counter (OTC) drug product testing. For example, the "
    "following.",
    "Your firm failed to thoroughly investigate any unexplained discrepancy or failure of a batch or any of its "
    "components to meet any of its specifications, whether or not the batch has already been distributed "
    "(21 CFR 211.192). Your firm failed to adequately investigate out-of-limit 100% visual inspection findings "
    "for two batches of sterile ophthalmic drug products that exceeded the (b)(4) % total reject limit.",
]
WL_KO = (
    "귀사는 배치 또는 그 구성 성분이 규격을 충족하지 못했거나 원인을 알 수 없는 불일치가 발생한 경우, 해당 배치가 "
    "이미 유통되었는지 여부와 관계없이 철저히 조사하지 않았다(21 CFR 211.192). 귀사는 무균 점안제 2개 배치에서 "
    "100% 육안검사 결과가 총 부적합 한도 (b)(4) %를 초과한 허용한도 이탈에 대해 적절히 조사하지 않았다. "
    "100% 전수 재검사를 하는 대신 배치당 (b)(4)개 단위만 재검사했다."
)


class LeadHeading(unittest.TestCase):
    """서한 소제목은 사람이 확인한 목록(web/data/clause_cite_headings.json)과 정확히 같을 때만 뗀다.
    문장 모양으로 추측하지 않는다 — 아래 '떼지 않는다' 예는 12-22 검토에서 실제로 잘못 잘렸던 문장(앞부분)이다."""

    def test_strips_listed_en_and_ko_headings(self):
        self.assertEqual(
            ctp.strip_lead_heading("Deficient investigations into unexpected dissolution test results "
                                   "You failed to adequately investigate unexpected discrepancies."),
            "You failed to adequately investigate unexpected discrepancies.")
        self.assertEqual(
            ctp.strip_lead_heading("예상치 못한 용출 시험 결과에 대한 부적절한 조사 귀사는 예상치 못한 불일치를 조사하지 않았다."),
            "귀사는 예상치 못한 불일치를 조사하지 않았다.")

    def test_listed_heading_needs_violation_sentence_after_it(self):
        s = "공정 밸리데이션 결과를 귀사는 제출하지 않았다."
        self.assertEqual(ctp.strip_lead_heading(s), s)

    def test_keeps_sentences_cut_wrongly_in_review(self):
        for s in (
            "조사의 모든 단계가 적절히 수행되도록 귀사가 어떻게 보장할 것인지 다루어라.",
            "제조에 사용할 입고 구성 성분 로트를 시험하고 출하 판정하는 데 귀사가 사용하는 화학 및 미생물 품질관리 규격.",
            "지속적인 CGMP 준수를 보장하기 위해 모든 결함과 시스템상 결함을 해결할 책임은 계속 귀사의 경영진에게 있다.",
            "현재까지 귀사는 (b)(4) 의약품을 회수하지 않았다.",
            "미국 유통용으로 제조되는 화장품 아울러 귀사가 제조하는 일부 제품은 화장품으로 규제될 수 있다.",
            "해당 바이알을 재시험했을 때 원래 결과가 확인되지 않자 귀사는 새 바이알을 준비했고 이는 적합 결과를 냈다.",
            "패혈증의 위험 요인이나 임상 증거가 있었으나 귀사가 적격으로 판정한 모든 공여자의 목록을 제출하라.",
            "적절한 뒷받침 문서가 없어 귀사의 일부 시정조치는 완전히 평가할 수 없다.",
            "자격을 갖춘 컨설턴트의 도움을 받아 귀사 무균공정의 기류 일방향성에 대한 비판적 평가를 수행하라.",
            "조사관이 이를 발견한 뒤 귀사가 해당 시료 주입 데이터를 처리하자, 성분 함량 시험에서 OOS로 판정되었다.",
            "• 검증되지 않았거나 밸리데이션되지 않은 시험법을 사용하여 의약품을 출하함으로써 귀사의 Quality Manual에서 벗어난 것에 대한 독립적인 조사.",
            "본 서한 일자 현재 귀사의 제품은 미국 시장에 있다.",
            "예를 들어 귀사는 시험 기록을 남기지 않았다.",
            "Public Notification About Your Hand Sanitizer Product On January 26, 2022, the FDA sent a letter.",
            "Other Concerns Drug Suppliers in Your Supply Chain with a History of Non-Compliance We note this.",
            "Failure to Ensure that Your System for Evaluating Suppliers was Adequate FDA found gaps.",
            "During the inspection, You failed to provide records.",
            "You failed to adequately investigate unexpected discrepancies.",
            # 목록에 없는 새 소제목은 모양이 소제목 같아도 떼지 않는다(사람이 확인한 뒤 목록에 넣는다).
            "Inadequate Lighting Controls You failed to maintain adequate lighting.",
            "부적절한 조명 관리 귀사는 적절한 조명을 유지하지 않았다.",
        ):
            self.assertEqual(ctp.strip_lead_heading(s), s)

    def test_list_has_only_noun_ending_headings(self):
        """목록 위생 — 조사·연결어미·부사로 끝나거나 글머리표로 시작하는 문구는 넣지 않는다."""
        bad_end = re.compile(r"(?:[은는을를에서고여며면게도로록데러라지자나어아써뒤]|아울러|현재|동안|따라)$")
        bad_en = re.compile(r"\b(?:about|in|of|for|to|with|and|or|the|that|which)$", re.I)
        for h in ctp.cite_headings():
            self.assertFalse(h[:1] in "•·-*", h)
            self.assertIsNone(bad_end.search(h), h)
            self.assertIsNone(bad_en.search(h), h)


class CiteExcerpt(unittest.TestCase):
    def test_skips_the_citation_sentence(self):
        ex = [ctp.cite_excerpt(t) for t in WL_EN]
        for t, e in zip(WL_EN, ex):
            self.assertTrue(e, t[:60])
            self.assertNotIn("21 CFR", e)
            self.assertIn(e, t, "고른 문장은 본문의 일부 그대로여야 한다(재작성 금지)")
        self.assertNotEqual(ex[0], ex[1])
        ko = ctp.cite_excerpt(WL_KO)
        self.assertTrue(ko.startswith("귀사는 무균 점안제 2개 배치에서"), ko)
        self.assertIn(ko, WL_KO)

    def test_no_choice_keeps_current_display(self):
        self.assertEqual(ctp.cite_excerpt("Your firm failed to establish written procedures (21 CFR 211.100(a))."), "")
        self.assertEqual(ctp.cite_excerpt(""), "")

    def test_preamble_boilerplate_and_list_intro_skipped(self):
        t = ("Your firm failed to establish an adequate quality unit (21 CFR 211.22(a)). Based on the records and "
             "information you provided, your firm failed to establish an adequate quality unit with authority. "
             "For example, your QU did not ensure the following. "
             "Specifically, the records you provided demonstrate that you lack an adequate (b)(4) system monitoring program.")
        self.assertTrue(ctp.cite_excerpt(t).startswith("Specifically, the records you provided"))

    def test_eg_does_not_split(self):
        t = ("Failed to follow procedures (21 CFR 211.160(b)). Your specification limit for (b)(4) (e.g. not more "
             "than (b)(4) parts per million) exceeded the USP monograph limit.")
        self.assertIn("parts per million) exceeded", ctp.cite_excerpt(t))

    def test_same_page_does_not_repeat_a_near_identical_sentence(self):
        a = ("Failed (21 CFR 211.100(a)). Specifically, your response states that your firm does not have process "
             "validation procedures or process validation studies. Process validation evaluates the soundness of "
             "design and state of control of a process throughout its lifecycle.")
        first = ctp.cite_excerpt(a)
        second = ctp.cite_excerpt(a, [first])
        self.assertTrue(first.startswith("Specifically"))
        self.assertTrue(second.startswith("Process validation evaluates"))


class Template(unittest.TestCase):
    def test_section_order(self):
        marks = [
            'class="ct-h1"',
            "{% include \"partials/clause_checked.html\" %}",
            "_rows(source_rows)",
            "_('이 조항을 인용한 지적')",
            'include "partials/clause_outcome_block.html"',
            "_('이 주제의 실제 지적')",
            "_('이 조항의 핵심 용어')",
            "_('이 조항을 근거로 든 용어')",
            "{{ _sub_box }}",
            "_('공식 원문 보기')",
            'class="ct-pn"',
        ]
        pos = [PAGE.index(m) for m in marks]
        self.assertEqual(pos, sorted(pos), list(zip(marks, pos)))
        self.assertEqual(PAGE.count("{{ _sub_box }}"), 1, "구독 칸은 한 자리")

    def test_clause_text_comes_before_the_contents_list(self):
        """목차가 먼저면 글로 읽는 쪽(검색엔진·AI·화면낭독기)은 조항 수십 줄을 지나야 본문을 만난다."""
        self.assertLess(PAGE.index('data-find-block class="ct-p'), PAGE.index('class="ct-side"'))
        self.assertLess(PAGE.index('class="ct-pn"'), PAGE.index('class="ct-side"'))
        # 화면 자리는 그대로: 넓은 화면은 왼쪽 칸, 휴대폰은 본문 위.
        css = (REPO / "web" / "templates" / "partials" / "clauses_style.html").read_text(encoding="utf-8")
        wide, narrow = css.split("@media(max-width:899px){", 1)
        self.assertRegex(wide, r"\.ct-side\{grid-column:1;grid-row:1;")
        self.assertRegex(wide, r"\.ct-read \.ct-body\{[^}]*grid-column:2;grid-row:1\}")
        self.assertRegex(narrow, r"\.ct-read \.ct-body\{grid-column:1;grid-row:2\}")

    def test_excerpt_first_full_body_kept(self):
        self.assertIn('<p class="ct-cite-t ct-cite-x">{{ s.excerpt }}</p>', PAGE)
        self.assertIn('<p class="ct-cite-t ct-cite-full">{{ s.body }}</p>', PAGE)
        self.assertIn('<p class="ct-cite-t ct-clamp">{{ s.body }}</p>', PAGE)  # 못 고른 카드는 종전 표시

    def test_mobile_toc_folds_but_list_stays(self):
        self.assertIn('<details class="ct-side-d" open>', PAGE)
        self.assertIn("removeAttribute('open')", PAGE)
        self.assertIn('class="ct-side-cur"', PAGE)


class WeakStarts(unittest.TestCase):
    """[12-23] 국문 최소 길이·앞 문장을 받는 시작·업체 소개 문장 — 다른 후보가 있으면 고르지 않는다."""

    # 2026-11 Alkem Laboratories 경고서한(211.192) 지적 앞부분 — 저장 본문 그대로.
    ALKEM_KO = (
        "귀사는 배치 또는 그 구성 성분이 규격을 충족하지 못한 설명되지 않는 불일치나 실패를, 해당 배치가 이미 유통되었는지 "
        "여부와 관계없이 철저히 조사하지 않았다(21 CFR 211.192). A. 예상치 못한 용출 시험 결과에 대한 부적절한 조사 "
        "귀사는 예상치 못한 불일치를 적절히 조사하지 않았다. 예를 들어 귀사의 2021년 타당성 시험(feasibility study)은 "
        "새로운 공급업체의 부형제를 (b)(4) 정제, USP 제조에 사용했을 때 용출률이 현저히 감소함을 보여주었다."
    )
    ALKEM_EN = (
        "Your firm failed to thoroughly investigate any unexplained discrepancy or failure of a batch or any of its "
        "components to meet any of its specifications, whether or not the batch has already been distributed "
        "(21 CFR 211.192). A. Deficient investigations into unexpected dissolution test results You failed to "
        "adequately investigate unexpected discrepancies. For example, your 2021 feasibility study showed a notable "
        "decrease in dissolution rate when excipients from new suppliers were used in the manufacture of (b)(4) tablets."
    )

    def test_alkem_ko_and_en_pick_the_same_sentence(self):
        self.assertEqual(ctp.cite_excerpt(self.ALKEM_KO), "귀사는 예상치 못한 불일치를 적절히 조사하지 않았다.")
        self.assertEqual(ctp.cite_excerpt(self.ALKEM_EN), "You failed to adequately investigate unexpected discrepancies.")

    def test_ko_minimum_is_shorter_than_en(self):
        s = "귀사는 예상치 못한 불일치를 적절히 조사하지 않았다."  # 28자 — 같은 뜻 영문은 61자
        self.assertLess(len(s), ctp.CITE_EXCERPT_MIN)
        self.assertGreaterEqual(len(s), ctp.CITE_EXCERPT_MIN_KO)
        self.assertNotIn("귀사는 조사하지 않았다.", ctp.cite_candidates("가나다라마바사아자차카타파하 문장. 귀사는 조사하지 않았다."))

    def test_dependent_start_only_when_nothing_else(self):
        dep = "예를 들어 귀사의 2021년 타당성 시험은 용출률이 현저히 감소함을 보여주었다."
        lead = "귀사는 이 조항의 요건을 지키지 않았다(21 CFR 211.192)."
        self.assertEqual(ctp.cite_excerpt(lead + " " + dep), dep)  # 다른 후보가 없으면 쓴다
        for w in ("예를 들어", "또한", "이러한 결과로", "이는", "그러나", "이 항은", "여기에는"):
            self.assertTrue(ctp._cite_weak(w + " 귀사는 기록을 남기지 않았다."), w)
        for w in ("For example,", "In addition,", "Furthermore,", "This", "These", "However,"):
            self.assertTrue(ctp._cite_weak(w + " your firm did not record the results."), w)
        for s in ("이물 관리가 미흡했다.", "그는 기록을 남기지 않았다.", "Thistle extract was not tested."):
            self.assertFalse(ctp._cite_weak(s), s)

    def test_firm_intro_is_weak_but_a_violation_is_not(self):
        self.assertTrue(ctp._cite_weak("귀사는 일반의약품(OTC) 외용 의약품을 제조한다."))
        self.assertTrue(ctp._cite_weak("Your firm manufactures OTC drug products including (b)(4) ."))
        self.assertFalse(ctp._cite_weak("귀사는 밸리데이션 없이 의약품을 제조한다."))
        self.assertFalse(ctp._cite_weak("You manufacture drugs without validated processes."))
        body = ("귀사는 건물을 청결하게 유지하지 않았다(21 CFR 211.56(a)). 귀사는 일반의약품(OTC) 외용 의약품을 제조한다. "
                "우리 조사관은 원료 보관 구역에서 해충 활동을 관찰했다.")
        self.assertEqual(ctp.cite_excerpt(body), "우리 조사관은 원료 보관 구역에서 해충 활동을 관찰했다.")

    def test_dependent_start_is_replaced_only_by_the_next_standalone_finding(self):
        lead = "Your firm failed to determine donor eligibility (21 CFR 1271.75(d)(1))."
        ex = "For example, you failed to determine as ineligible (b)(4) deceased donors with a diagnosis of sepsis."
        later = ("Tissues from these donors were distributed for implantation. "
                 "We acknowledge receipt of your letters dated September 16, 2022. "
                 "The deviations identified above are not intended to be an all-inclusive list of deficiencies at your facility.")
        self.assertEqual(ctp.cite_excerpt(" ".join([lead, ex, later])), ex)  # 멀리 있는 회신·목록 안내로 내려가지 않는다
        nxt = "You did not investigate the sepsis diagnosis before release."
        self.assertEqual(ctp.cite_excerpt(" ".join([lead, ex.replace("you failed", "the records show"), nxt])), nxt)

    def test_usc_fragment_is_never_picked(self):
        # 12-23 대장 검토(Advanced Nutriceuticals 211.87): 법률 조문 인용 문장부터는 서한의 다른 절(미승인 신약)이다 —
        # 그 뒤 문장을 조항 카드에 싣지 않는다. 위반 문장이 첫 문장(조항 표기)뿐이면 발췌를 비운다(문장을 만들지 않는다).
        t = ("Your firm failed to retest components (21 CFR 211.87). Under section 301(a) of the FDCA [21 U.S.C. § 331(a)], "
             "introducing adulterated drugs is prohibited. Unapproved New Drug Products You do not have any FDA-approved "
             "applications on file for the drug products that you compounded.")
        self.assertEqual(ctp.cite_excerpt(t), "")
        ko = ("귀사는 원료에 대해 재시험하지 않았다(21 CFR 211.87). FDCA 제301(a)항[21 U.S.C. § 331(a)]에 따라 불량의약품을 "
              "반입하는 것은 금지 행위이다. 미승인 신약 제품 귀사가 조제한 부적격 의약품에 대해 FDA가 승인한 신청서는 등록되어 있지 않다.")
        self.assertEqual(ctp.cite_excerpt(ko), "")
        # 조문 인용 앞의 지적 문장은 그대로 고른다.
        mid = "You did not test each lot of the incoming active ingredient for identity before use."
        self.assertEqual(ctp.cite_excerpt(t.replace("Under section", mid + " Under section", 1)), mid)

    def test_firm_intro_then_however_violation(self):
        # 12-23 대장 검토(Wuxi 211.167): '제조 및 유통하였습니다' 는 사실 소개 — 바로 뒤 '그러나 … 못하였습니다' 가 지적이다.
        t = ("귀사는 무균 및 발열원 부재를 표방하는 의약품의 각 배치에 대해 적절한 실험실 시험을 수행하지 못하였습니다 (21 CFR 211.167(a)). "
             "귀사는 \"무균\"으로 표시된 (b)(4) 제품을 제조 및 유통하였습니다. 그러나 귀사는 무균시험을 수행하지 못하였습니다. "
             "배치 처분 결정 이전에 이들 제품 및 기타 무균을 표방하는 의약품에 대해 무균시험을 수행하는 것이 필수적입니다.")
        self.assertEqual(ctp.cite_excerpt(t), "그러나 귀사는 무균시험을 수행하지 못하였습니다.")
        en = ("Your firm failed to conduct appropriate laboratory testing to determine whether each batch of drug product "
              "purporting to be sterile conforms to such requirements (21 CFR 211.167(a)). You manufactured and distributed "
              "an (b)(4) product labeled as \"sterile.\" However, you failed to perform sterility testing. It is essential "
              "that you conduct sterility testing on these and other purportedly sterile drugs prior to batch disposition decisions.")
        self.assertEqual(ctp.cite_excerpt(en), "However, you failed to perform sterility testing.")
        # 닫는 따옴표는 앞 문장에 남는다(원문 그대로).
        self.assertIn('You manufactured and distributed an (b)(4) product labeled as "sterile."', ctp.cite_candidates(en))

    def test_lone_redaction_joins_previous_sentence(self):
        # 12-23 대장 검토(Guangdong 211.84): 앞 문장 끝 가림 표시가 다음 문장 머리에 남으면 앞 문장에 붙인다.
        t = ("귀사는 각 원료의 시료에 대해 확인시험을 실시하지 않았다(21 CFR 211.84(d)(1)). 귀사는 (b)(4) 를 포함한 OTC 의약품을 제조한다. "
             "또한 귀사는 공급업체 시험 분석의 신뢰성을 입증하지 않은 채 (b)(4) 에 대한 공급업체 시험성적서(COA)에 의존했다. "
             "(b)(4) 귀사의 (b)(4) 유효성분 입고 검사 기록에는 적절한 공정서 확인시험, 함량 또는 불순물 시험이 포함되어 있지 않았다.")
        ex = ctp.cite_excerpt(t)
        self.assertEqual(ex, "귀사의 (b)(4) 유효성분 입고 검사 기록에는 적절한 공정서 확인시험, 함량 또는 불순물 시험이 포함되어 있지 않았다.")
        for c in ctp.cite_candidates(t):
            self.assertFalse(c.startswith("(b)(4) "), c)
        # 가림 표시가 주어인 문장은 그대로 둔다.
        keep = "Your firm failed to test components (21 CFR 211.84). (b)(4) samples were never tested for identity before release."
        self.assertIn("(b)(4) samples were never tested for identity before release.", ctp.cite_candidates(keep))


    def test_list_opening_is_never_picked(self):
        for s in ("귀사의 시설에 적용되는 CGMP 위반사항에는 다음이 포함되며 이에 국한되지 않는다.",
                  "The CGMP violations applicable to your facilities include, but are not limited to, the following items."):
            self.assertEqual(ctp.cite_candidates("앞 문장(21 CFR 211.166). " + s), [])


if __name__ == "__main__":
    unittest.main()
