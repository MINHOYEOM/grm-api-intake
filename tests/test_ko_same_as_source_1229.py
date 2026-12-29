"""한국어 원문을 그대로 둔 항목은 그 항목만 건너뛰고, '따라야 한다' 같은 요구는 보류하지 않는다(2026-12-29).

뮤테이션: findings_translate._is_ko_same_as_source 를 늘 False 로 하면 SameAsSourceTest 의 한국어 시험이, is_korean_source
조건을 지우면 영문 시험이 깨진다. DEMAND_KEPT_RE 의 마지막 갈래를 지우면 test_new_endings_*, '한다(?!는)' 의 부정을
지우면 test_claims_with_same_stem_* 가 깨진다.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import findings_translate as translate
import findings_translate_apply_service as svc
import ko_wording_guard as g
from tests.test_findings_translate import _findings_rows, _pair, _seed_db

KO_SOURCE = "제조 기타 [별표 1] 6.4 설비를 건조하여 보관할 것"
EN_SOURCE = "Batch record review was skipped."
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ko_demand_lost_63_1229.json"


class SameAsSourceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = os.path.join(self._tmp.name, "g.sqlite3")
        _seed_db(self.db_path, [_pair(document_id="a", firm="A", finding_text=KO_SOURCE, source="MFDS"),
                                _pair(document_id="b", firm="B", finding_text=EN_SOURCE)])
        self.plan = translate.build_translation_plan(self.db_path)
        self.ids = {it["finding_text"]: it["finding_id"] for it in self.plan["items"]}

    def _fill(self, ko_for_ko: str, ko_for_en: str) -> None:
        for it in self.plan["items"]:
            it["finding_text_ko"] = ko_for_ko if it["finding_text"] == KO_SOURCE else ko_for_en
            it["translation_method"] = "llm_assisted"

    def _check_skipped(self, res: dict) -> None:
        self.assertTrue(res["ready"], res)
        self.assertEqual((res["validated"], res["updated"], res["held"]), (2, 1, []))
        self.assertEqual(res["skipped_ko_same_as_source"], 1)
        self.assertEqual(res["ko_same_as_source_ids"], [self.ids[KO_SOURCE]])

    def test_korean_verbatim_is_skipped_and_the_rest_is_written(self) -> None:
        self._fill(KO_SOURCE, "배치 기록 검토가 누락되었다.")
        outbox = Path(self._tmp.name) / "o.json"
        self._check_skipped(translate.apply_translations(self.plan, self.db_path, write_file=True, outbox_output=outbox))
        rows = _findings_rows(self.db_path)
        self.assertEqual(rows[self.ids[EN_SOURCE]]["finding_text_ko"], "배치 기록 검토가 누락되었다.")
        self.assertEqual(rows[self.ids[KO_SOURCE]]["finding_text_ko"], "")
        self.assertEqual([i["finding_id"] for i in json.loads(outbox.read_text(encoding="utf-8"))], [self.ids[EN_SOURCE]])

    def test_live_path_skips_the_same_way(self) -> None:
        self._fill(KO_SOURCE, "배치 기록 검토가 누락되었다.")
        live = {i: {"finding_id": i, "finding_text": t, "finding_text_ko": ""} for t, i in self.ids.items()}
        outbox = Path(self._tmp.name) / "o.json"
        with mock.patch.object(translate, "_fetch_live_rows_for_ids_supabase", return_value=(live, "")):
            self._check_skipped(translate.apply_translations_supabase(
                self.plan, "https://example.supabase.co", "anon", sql_output=Path(self._tmp.name) / "o.sql", outbox_output=outbox))
        self.assertEqual([i["finding_id"] for i in json.loads(outbox.read_text(encoding="utf-8"))], [self.ids[EN_SOURCE]])

    def test_english_verbatim_still_blocks_the_whole_batch(self) -> None:
        self._fill("설비를 건조하여 보관할 것.", EN_SOURCE)
        res = translate.apply_translations(self.plan, self.db_path, write_file=True)
        self.assertFalse(res["ready"])
        self.assertTrue(any("identical to finding_text" in e for e in res["errors"]), res["errors"])
        self.assertTrue(all(r["finding_text_ko"] == "" for r in _findings_rows(self.db_path).values()))

    def test_other_errors_of_a_verbatim_item_still_block(self) -> None:
        self._fill(KO_SOURCE, "배치 기록 검토가 누락되었다.")
        for it in self.plan["items"]:
            if it["finding_text"] == KO_SOURCE:
                it["translation_method"] = "아무 값"
        self.assertFalse(translate.apply_translations(self.plan, self.db_path)["ready"])

    def test_nothing_skipped_reports_zero(self) -> None:
        self._fill("설비를 건조하여 보관할 것.", "배치 기록 검토가 누락되었다.")
        res = translate.apply_translations(self.plan, self.db_path)
        self.assertEqual((res["updated"], res["skipped_ko_same_as_source"], res["ko_same_as_source_ids"]), (2, 0, []))


class DemandEndingsTest(unittest.TestCase):
    def test_new_endings_are_kept_demands(self) -> None:
        for ko in ("승인된 절차를 따라야 한다.", "오차를 줄여야 한다.", "표시를 붙여야 한다.", "기준을 높여야 하며 기록한다.",
                   "이력을 남겨야 함.", "검체를 옮겨야 하고 기록한다.", "구역을 나눠야 된다.", "필터를 바꿔야 한다고 했다."):
            with self.subTest(ko=ko):
                self.assertIsNone(g.wording_hold_reason(KO_SOURCE, ko))

    def test_claims_with_same_stem_are_still_held(self) -> None:
        for ko in ("따라야 할 절차를 따르지 않았다.", "절차를 따라야 하는데 따르지 않았다.", "절차를 따라야 한다는 규정을 어겼다.",
                   "표시를 붙여야 함에도 붙이지 않았다.", "오차를 줄여야 했으나 줄이지 않았다."):
            with self.subTest(ko=ko):
                self.assertEqual(g.wording_hold_reason(KO_SOURCE, ko), g.DEMAND_LOST)

    def test_every_one_of_the_63_claims_is_still_held(self) -> None:
        # 공개 식약처 실사에서 요구가 단정으로 바뀌어 있던 63건(#2864 가 고치는 글). 회사·사람 이름은 없다.
        rows = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(len(rows), 63)
        self.assertEqual([r["ko"] for r in rows if g.wording_hold_reason(r["source"], r["ko"]) != g.DEMAND_LOST], [])
        for r in rows:   # 적용 직전 검사도 요청을 보내기 전에 막는다
            item = {"finding_id": "f", "finding_text": r["source"], "finding_text_ko": r["ko"], "translation_method": "llm_assisted"}
            self.assertEqual(svc._apply_one_finding("https://example.supabase.co", "k", item)[0], "ko_wording_held")

    def test_remark_is_held_even_when_the_demand_is_kept(self) -> None:
        for tail in ("원문 말미가 비어 있다.", "세부 내용은 미확인이다.", "(발행 부서: 안전과)"):
            with self.subTest(tail=tail):
                self.assertEqual(g.wording_hold_reason(KO_SOURCE, "절차를 따라야 한다. " + tail), g.REMARK_ABOUT_DOCUMENT)


if __name__ == "__main__":
    unittest.main()
