"""식약처 국문 두 가지 흠을 적용 직전에 막는 검사 시험(2026-12-29).

 1) 원문 '~할 것'이 국문에서 '~하지 않았다·미흡했다'로 바뀐 글(공개 104건)
 2) 국문에 '미확인이다', '원문 말미에…', '발행 부서' 같이 문서에 대해 한 말이 든 글(공개 63건)

사례는 운영 DB 에 실제로 있던 글에서 가져왔다(회사·사람 이름이 없는 것만).
뮤테이션: ko_wording_guard.demand_lost 의 KEPT 검사를 지우면 test_kept_demand_is_not_held 와
test_new_wording_of_batch_is_not_held 가, _apply_one_finding 의 ko_wording_hold 호출을 지우면 test_apply_* 가 깨진다.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import findings_translate_apply_service as svc
import ko_wording_guard as g

# (원문, 지금 운영에 있는 국문) — 요구가 단정이 된 실제 글
REQUEST_BECAME_CLAIM = [
    ("시험실 기타 [별표 1] 7.1 보관검체실의 온습도 기록을 관리할 것",
     "보관검체실의 온습도 기록 관리가 미흡했다(별표 1 제7.1호, 시험실, 기타)."),
    ("제조 [별표 1] 8.3 재포장한 제품에는 재포장한 것임을 나타내는 표시를 할 것",
     "재포장한 제품에 재포장 사실을 나타내는 표시가 되어 있지 않았다(별표 1 제8.3호, 제조)."),
    ("제조 [별표 1] 9.2 청정구역이 청정등급에 따라 청정도가 유지되도록 관리하고 정기적으로 점검할 것",
     "청정구역이 지정된 청정등급에 따라 청정도를 유지하도록 관리되지 않았으며 정기점검도 미흡했다(별표 1 제9.2호, 제조)."),
    ("시험실 기타 [별표 1] 7.1 조제시액의 사용기한을 설정할 것",
     "조제시액(調製試液)의 사용기한이 설정되어 있지 않았다(별표 1 제7.1호, 시험실, 기타)."),
    ("시험실 [별표 1] 7.1 조제시액 사용기한을 타당한 근거에 기반하여 설정할 것",
     "시험실 [별표 1] 7.1 — 조제시액 사용기한 설정의 타당한 근거가 미흡했다."),
    ("시험실 기타 [별표 1] 7.1 보관검체의 보관기간을 적절히 설정할 것",
     "시험실 기타 [별표 1] 7.1 — 보관검체의 보관기간 설정이 적절하지 않았다."),
    # 처음 규칙(#2863)이 놓쳤던 꼴: 국문의 '필요한 조치', 원문 '~않을 것', 뜻이 뒤집힌 판정, 한 줄로 뭉친 글
    ("기타 [별표1] 7.3 제품품질평가 결과에 따라 편향(공정능력 지수 등)에 대해서 조사 수행 후 필요한 조치를 마련할 것",
     "제품품질평가 결과 편향(공정능력지수 등)이 확인되었으나 이에 대한 조사 및 필요한 조치가 이루어지지 않았다(별표 1 제7.3호, 기타)."),
    ("품질경영 기타 [별표 1] 1의2 작업원에게 제품의 품질에 부정 적인 영향을 줄 만큼 과도한 책임을 부여하지 않을 것",
     "작업원에게 제품 품질에 부정적 영향을 줄 만큼 과도한 책임이 부여되었다(별표 1 제1의2호, 품질경영, 기타)."),
    ("시험실 기타 [별표 1] 7.1 제품 시험 시 안정화되는 시간을 고려하여 판정할 것",
     "제품 시험 시 안정화 소요 시간을 고려하지 않고 판정했다(별표 1 제7.1호, 시험실, 기타)."),
    ("평가 결과지적보완사항 있음 분야1) 구분2) 시설장비 기타 별표 [ 1] 9.3 제조설비에 대하여 청결 을 유지할 수 있도록 세 척 절차를 검토하여 적 절히 관리할 것 보완완료 시설장비 기타 별표 [ 1] 2.1 저울의 점검항목의 선정 근거를 마련할 것 보완완료",
     "[평가결과: 지적보완사항 있음] 1) 시설장비 [별표 1] 9.3 — 제조설비의 청결 유지를 위한 세척 절차의 검토·관리가 적절하지 않았다. "
     "2) 시설장비 [별표 1] 2.1 — 저울의 점검항목 선정 근거 마련이 미흡했다. (담당: 의료제품안전과)"),
]
# 위 원문을 요구 그대로 옮긴 새 국문
REQUEST_KEPT = [
    ("시험실 기타 [별표 1] 7.1 보관검체실의 온습도 기록을 관리할 것",
     "[시험실 · 기타] [별표 1] 7.1 — 보관검체실의 온습도 기록을 관리할 것."),
    ("제조 [별표 1] 8.3 재포장한 제품에는 재포장한 것임을 나타내는 표시를 할 것",
     "[제조] [별표 1] 8.3 — 재포장한 제품에는 재포장한 것임을 나타내는 표시를 할 것."),
    # 요구를 '~할 것을 지적받았다'로 옮긴 글은 요구가 남은 것이다(공개 글에 이런 꼴이 많다)
    ("기타 시험기기에 대한 접근 권한을 설정할 것",
     "기타 사항으로, 시험기기에 대한 접근 권한을 설정할 것을 지적받았다."),
]
# 옮긴이가 문서에 대해 한 말이 든 실제 글: (원문, 국문)
REMARK_ABOUT_DOC = [
    ("시험실 기타 [별표 1의2] 제11.1호 - 표준품 원액, 시액 등 사용기한을 타당하게 설정할 것 -",
     "시험실 기타 - [별표 1의2] 제11.1호 관련 지적이다. ① 표준품 원액, 시액 등 사용기한을 타당하게 설정할 것. "
     "원문 말미에 내용이 비어 있는 항목 기호가 있어 해당 부분은 미확인이다."),
    ("제조 기타 [별표 1] 제8.1호 - 제조기록서의 작성내용과 기록지가 일치하는지 확인하는 절차를 마련할 것 - 반제품을 즉시 충전하지 않는 경우",
     "제조 분야 기타 지적사항이다. 관련 조항: [별표 1] 제8.1호. 일부 지적 항목은 원문 문장이 중간에서 끊겨 있어 세부 내용은 미확인이다."),
    ("품질경영 중요 [별표 1의2] 제2호 - 대하여 허가 받지 않은 제조방법으로 제조 진행",
     "[품질경영] 구분: 중요 · 근거: [별표 1의2] 제2호 — 허가받지 않은 제조방법으로 제조를 진행한 점. (원문 문두 일부가 잘려 있다.)"),
    ("평가 결과: 지적(보완)사항 있음 - 의 료 제 품 안 전 과",
     "평가 결과: 지적(보완)사항 있음. (발행 부서: 의료제품안전과)"),
]


class DemandLostTest(unittest.TestCase):
    def test_every_real_case_is_held(self):
        for source, ko in REQUEST_BECAME_CLAIM:
            with self.subTest(source=source):
                self.assertTrue(g.demand_lost(source, ko))
                self.assertEqual(g.wording_hold_reason(source, ko), g.DEMAND_LOST)

    def test_kept_demand_is_not_held(self):
        for source, ko in REQUEST_KEPT:
            with self.subTest(source=source):
                self.assertFalse(g.demand_lost(source, ko))
                self.assertIsNone(g.wording_hold_reason(source, ko))

    def test_demand_kept_beside_a_claim_is_not_held(self):
        # 요구가 원문만큼 남아 있으면(kept >= asked) 단정이 같이 있어도 이 규칙의 대상이 아니다.
        source = "제조 기타 [별표 1] 6.4 설비를 건조하여 보관할 것"
        ko = "[제조 · 기타] [별표 1] 6.4 — 설비를 건조하여 보관할 것. 건조 상태가 확인되지 않았다."
        self.assertFalse(g.demand_lost(source, ko))

    def test_source_that_already_says_not_done_is_not_held(self):
        # 원문 자체가 '~하지 않은'을 말하고 요구 수와 같은 만큼 요구가 남은 글은 흠이 아니다.
        source = "제조 기타 [별표 1] 6.4 교육을 이수하지 않은 작업원이 작업하지 않도록 관리할 것"
        ko = "교육을 이수하지 않은 작업원이 작업하지 않도록 관리할 것."
        self.assertIsNone(g.wording_hold_reason(source, ko))

    def test_statement_about_doing_is_not_a_kept_demand(self):
        # '하는 것이 미흡했다' 의 '것'은 요구가 아니다
        self.assertTrue(g.demand_lost("제조 기타 [별표 1] 8.1 제조와 관련된 모든 중요 작업을 기록하여 관리할 것",
                                      "제조 관련 모든 중요 작업을 기록·관리하는 것이 미흡했다."))

    def test_english_source_is_not_looked_at(self):
        source = "Procedures were not established, and the firm must document them."
        self.assertIsNone(g.wording_hold_reason(source, "절차가 수립되지 않았다."))


class RemarkAboutDocumentTest(unittest.TestCase):
    def test_every_real_case_is_held(self):
        for source, ko in REMARK_ABOUT_DOC:
            with self.subTest(ko=ko[:30]):
                self.assertTrue(g.remark_about_document(source, ko))
                self.assertIn(g.wording_hold_reason(source, ko), (g.REMARK_ABOUT_DOCUMENT, g.DEMAND_LOST))   # 요구가 사라진 글이면 앞 규칙이 먼저 잡는다

    def test_source_marks_are_not_remarks(self):
        source = "Warning letter text 원문 그대로"
        self.assertFalse(g.remark_about_document("한국어 원문 문장이다", "문장이다 [원문 표기 오류] (원문에서 강조됨)"))
        self.assertFalse(g.remark_about_document(source, "원문 그대로 옮긴다"))   # 원문에 이미 '원문'이 있으면 옮긴이의 말이 아니다

    def test_plain_ko_is_not_held(self):
        self.assertIsNone(g.wording_hold_reason("제조 기타 [별표 1] 6.4 설비를 건조하여 보관할 것",
                                                "[제조 · 기타] [별표 1] 6.4 — 설비를 건조하여 보관할 것."))

    def test_empty_ko_is_not_held(self):
        self.assertIsNone(g.wording_hold_reason("제조 기타 [별표 1] 6.4 보관할 것", ""))


class ApplyServiceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _write(self, items):
        (Path(self._tmp.name) / "2026-12-29-z.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _item(source, ko, fid="finding-aaa"):
        return {"finding_id": fid, "finding_text": source, "finding_text_ko": ko, "translation_method": "llm_assisted"}

    def test_apply_holds_without_any_request(self):
        source, ko = REQUEST_BECAME_CLAIM[0]
        self._write([self._item(source, ko)])
        with mock.patch("findings_translate_apply_service.requests.get") as get, \
                mock.patch("findings_translate_apply_service.requests.patch") as patch:
            report = svc.apply_outbox(self._tmp.name, "https://example.supabase.co", "key")
        get.assert_not_called()
        patch.assert_not_called()
        self.assertEqual(report["items_ko_wording_held"], 1)
        self.assertEqual(report["items_succeeded"], 0)
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("finding-aaa", report["errors"][0])
        self.assertIn(g.DEMAND_LOST, report["errors"][0])

    def test_apply_holds_remark(self):
        source, ko = REMARK_ABOUT_DOC[0]
        self._write([self._item(source, ko)])
        with mock.patch("findings_translate_apply_service.requests.patch") as patch:
            report = svc.apply_outbox(self._tmp.name, "https://example.supabase.co", "key")
        patch.assert_not_called()
        self.assertEqual(report["items_ko_wording_held"], 1)
        self.assertIn(g.REMARK_ABOUT_DOCUMENT, report["errors"][0])

    def test_dry_run_shows_held_item(self):
        source, ko = REQUEST_BECAME_CLAIM[1]
        self._write([self._item(source, ko, "finding-a"), self._item(*REQUEST_KEPT[0], fid="finding-b")])
        report = svc.apply_outbox(self._tmp.name, "https://example.supabase.co", "key", dry_run=True)
        self.assertEqual((report["items_ko_wording_held"], report["items_succeeded"]), (1, 1))

    def test_good_item_still_reaches_the_write(self):
        source, ko = REQUEST_KEPT[0]
        self._write([self._item(source, ko)])

        class _R:
            def __init__(self, code, payload):
                self.status_code, self._p = code, payload

            def json(self):
                return self._p

        live = [{"finding_text": source, "finding_text_ko": "옛 국문", "translation_method": "llm_assisted"}]
        with mock.patch("findings_translate_apply_service.requests.get", return_value=_R(200, live)), \
                mock.patch("findings_translate_apply_service.requests.patch",
                           return_value=_R(200, [{"finding_id": "finding-aaa"}])) as patch:
            report = svc.apply_outbox(self._tmp.name, "https://example.supabase.co", "key")
        self.assertEqual(patch.call_count, 1)
        self.assertEqual((report["items_succeeded"], report["items_ko_wording_held"]), (1, 0))


class QueuedBatchesTest(unittest.TestCase):
    """이미 outbox 에 있는 모든 묶음은 이 검사에 걸리지 않아야 한다(걸리면 적용이 빨갛게 멈춘다)."""

    def test_new_wording_of_batch_is_not_held(self):
        outbox = Path(__file__).resolve().parent.parent / svc.DEFAULT_OUTBOX_DIR
        held = []
        for path in sorted(outbox.glob("*.json")):
            for item in json.loads(path.read_text(encoding="utf-8")):
                why = g.wording_hold_reason(str(item.get("finding_text") or ""), str(item.get("finding_text_ko") or ""))
                if why:
                    held.append((path.name, item.get("finding_id"), why))
        self.assertEqual(held, [])


if __name__ == "__main__":
    unittest.main()
