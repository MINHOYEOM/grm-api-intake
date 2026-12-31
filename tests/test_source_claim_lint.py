"""source_claim_lint — 실제 발행본에서 났던 잘못(2026-11~12월 호)과 헛잡음 본보기로 시험한다."""
import copy
import unittest

import assemble_publish_brief as apb
import source_claim_lint as scl


def f483(detail, **kw):
    return {"id": "x", "card_type": "483", "deterministic_detail": {
        "type": "fda_483_observations", "observations": [{"number": "1", "deficiency": "Equipment is not maintained.", "detail": detail}]}, **kw}


def recall(original, title, summary="정제가 회수됐다."):
    return {"id": "r", "card_type": "Recall(HC)", "title_issue": title, "summary": summary, "quotes": [{"original": original}]}


def codes(card):
    return [c for c, _ in scl.lint_card(card)]


class PriorInspection(unittest.TestCase):
    SRC = "This is a repeat observation from the previous inspection."

    def test_missing_mention_is_flagged(self):
        self.assertEqual(codes(f483(self.SRC, implication="설비를 관리하지 않았다(관찰 1).")), ["PRIOR-INSPECTION"])

    def test_mention_anywhere_is_enough(self):
        self.assertEqual(codes(f483(self.SRC, implication="이전 실사에 이어 설비를 관리하지 않았다(관찰 1).")), [])
        self.assertEqual(codes(f483(self.SRC, implication="설비를 관리하지 않았다(관찰 1).", checks=["이전 지적을 확인했는가? (관찰 1)"])), [])

    def test_since_previous_inspection_is_a_period(self):
        self.assertEqual(codes(f483("Since the previous inspection, 12 batches were made.", implication="12개 배치를 만들었다(관찰 1).")), [])


class ConcernAsFact(unittest.TestCase):
    def test_possible_contamination_told_as_fact(self):
        c = f483("Damaged gloves could contaminate the product.", implication="손상된 장갑으로 제품이 오염됐다(관찰 1).")
        self.assertEqual(codes(c), ["CONCERN-AS-FACT"])

    def test_hedged_or_really_happened_is_quiet(self):
        self.assertEqual(codes(f483("Damaged gloves could contaminate the product.", implication="제품이 오염될 수 있다(관찰 1).")), [])
        self.assertEqual(codes(f483("The product was contaminated with mold.", implication="제품이 오염됐다(관찰 1).")), [])

    def test_affected_batches_is_an_adjective(self):
        self.assertEqual(codes(f483("Lots were shipped.", en={"implication": "Some of the affected batches were shipped (Observation 1)."})), [])

    def test_recall_reason_is_only_a_category(self):
        self.assertEqual(codes(recall("Product quality", "용출 기준일탈 회수")), ["CONCERN-AS-FACT"])
        self.assertEqual(codes(recall("Product quality", "용출 기준일탈 우려 회수")), [])
        self.assertEqual(codes(recall("due to failed dissolution at 12 months", "용출 기준일탈 회수")), [])


class ActionProposed(unittest.TestCase):
    def wl(self, *facts, **kw):
        return {"id": "w", "card_type": "WL", "key_facts": list(facts), "deterministic_detail": {"type": "wl_violations", "violations": []}, **kw}

    def test_recommendation_is_not_an_action(self):
        self.assertEqual(codes(self.wl("당국 조치: 15영업일 안에 회신, CGMP 컨설턴트 고용 권고")), ["ACTION-PROPOSED"])
        self.assertEqual(codes(self.wl(en={"key_facts": ["Agency action: CGMP consultant recommended"]})), ["ACTION-PROPOSED"])

    def test_firm_recall_told_as_agency_action(self):
        self.assertEqual(codes(self.wl("당국 조치: 상업 배치 회수")), ["ACTION-PROPOSED"])
        self.assertEqual(codes(self.wl("업체 조치: 상업 배치 회수")), [])

    def test_real_actions_are_quiet(self):
        self.assertEqual(codes(self.wl("당국 조치: 2026-09-30 수입경보 66-40 등재, 15영업일 안에 회신 요구")), [])

    def test_month_may_is_not_a_hedge(self):
        c = f483("On 12-May-2026 the firm suspended batch release.", key_facts=["조치: 출하를 중단했다"])
        self.assertEqual(codes(c), [])


class Wiring(unittest.TestCase):
    def test_assembly_warns_and_never_raises(self):
        card = recall("Contamination", "오염 회수")
        before = copy.deepcopy(card)
        self.assertTrue(apb.source_claim_warnings([card])[0].startswith("[원문대조] CONCERN-AS-FACT r"))
        self.assertEqual(card, before)
        self.assertEqual(len(apb.source_claim_warnings([{"id": 1, "deterministic_detail": "깨짐"}])), 1)


if __name__ == "__main__":
    unittest.main()
