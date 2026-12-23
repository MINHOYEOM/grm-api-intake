#!/usr/bin/env python3
"""국문 어미 깨짐 가드(2026-12-23) — '않했다'·'했했다'·'없했다'·'부족한다' 꼴이 든 국문은 적용 전에 막는다.

배경: FDA 483 공개 행 2024년분에서 "않았다"가 "않했다"로 저장된 517행, "없었다"가 "없했다"·"부족하다"가 "부족한다"로
저장된 행이 나왔다(517행은 대표 승인으로 수리, 나머지는 승인 대기). 이 꼴이 새 번역에 다시 들어오지 않게 한다.
일일 번역 경로에서는 그 항목만 보류(held, reason=ko_broken_ending)하고 나머지는 적용한다. 손으로 만든 outbox 를 읽는
적용기는 그 항목을 오류로 거부한다.

뮤테이션 확인(수동): findings_translate._KO_BROKEN_ENDING_RE 에서 한 줄(예: `부족한다`)을 지우면 그 꼴의
BadEndingBlockedTest 항목이, `_held_item` 이 `_held_broken_ending` 을 부르지 않게 하면 HeldNotBatchStopTest 가 깨진다.
"""

from __future__ import annotations

import os
import tempfile
import unittest

import findings_translate as translate
import findings_translate_apply_service as svc
from tests.test_findings_translate import _pair, _seed_db
from tests.test_findings_translate_apply_service import (
    _BASE_URL,
    _SERVICE_KEY,
    _patch_get,
    _patch_patch,
    _write_outbox_file,
)

EN = "Your firm failed to follow written procedures for equipment cleaning."

# 꼴마다: (나쁜 예, 비슷하지만 정상인 예)
CASES = {
    "않했": ("절차를 따르지 않했다.", "절차를 따르지 않았다."),
    "않았했": ("검증하지 않았했다.", "검증하지 않았다."),
    "했했": ("점검을 실시했했다.", "점검을 실시했다."),
    "되었했": ("기록이 유지되었했다.", "기록이 유지되었다."),
    "없했": ("서면 절차가 없했다.", "서면 절차가 없었다."),
    "있했": ("결함이 있했다.", "결함이 있었다."),
    "낮했": ("수율이 낮했다.", "수율이 낮았다."),
    "부족한다": ("교육이 부족한다.", "교육이 부족하다."),
}
# 이 꼴과 글자가 겹치지만 정상인 문장들
BENIGN = [
    "부족하다고 한다.", "교육이 부족했다.", "온도를 낮추었다.", "수치를 높였다.", "문제를 지적했다.",
    "시험을 시작했다.", "화물을 선적했다.", "기록을 조작했다.", "충분했다.", "절차가 적합했다.", "결함이 있었다.",
    "절차가 없었다.", "따르지 않았다.", "설비를 점검했었다.", "많았다.", "부족한 점이 있다.",
]


def _item(ko: str, **extra) -> dict:
    return {"finding_id": "f-1", "finding_text": EN, "finding_text_ko": ko, "translation_method": "llm_assisted", **extra}


def _db() -> dict:
    return {"f-1": {"finding_id": "f-1", "finding_text": EN, "finding_text_ko": ""}}


class BadEndingBlockedTest(unittest.TestCase):
    def test_each_bad_form_is_found(self) -> None:
        for name, (bad, _good) in CASES.items():
            self.assertTrue(translate.ko_broken_ending(bad), name)

    def test_each_good_twin_passes(self) -> None:
        for name, (_bad, good) in CASES.items():
            self.assertEqual(translate.ko_broken_ending(good), [], name)

    def test_benign_sentences_pass(self) -> None:
        for s in BENIGN:
            self.assertEqual(translate.ko_broken_ending(s), [], s)

    def test_empty_and_none(self) -> None:
        self.assertEqual(translate.ko_broken_ending(""), [])
        self.assertEqual(translate.ko_broken_ending(None), [])  # type: ignore[arg-type]


class HeldNotBatchStopTest(unittest.TestCase):
    def test_bad_ending_is_not_a_validation_error(self) -> None:
        self.assertEqual(translate._validate_item(_item("귀사는 절차를 따르지 않했다."), _db()), [])

    def test_held_reason_and_forms(self) -> None:
        hold = translate._held_item(_item("귀사는 절차를 따르지 않했다."))
        self.assertEqual(hold["reason"], "ko_broken_ending")
        self.assertIn("않했", hold["forms"])
        self.assertIsNone(translate._held_item(_item("귀사는 절차를 따르지 않았다.")))

    def test_only_that_row_is_held_rest_applied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "g.sqlite3")
            _seed_db(db_path, [_pair(document_id="a", firm="A", finding_text="Batch record review was skipped."),
                               _pair(document_id="b", firm="B", finding_text="Cleaning residue exceeded limit.")])
            plan = translate.build_translation_plan(db_path)
            for i, it in enumerate(plan["items"]):
                it["finding_text_ko"] = "정상 번역 문장이다." if i else "절차를 따르지 않했다."
                it["translation_method"] = "llm_assisted"
            res = translate.apply_translations(plan, db_path, write_file=False)
            self.assertTrue(res["ready"], res.get("errors"))
            self.assertEqual(len(res["held"]), 1)
            self.assertEqual(res["held"][0]["reason"], "ko_broken_ending")
            self.assertEqual(res["updated"], 1)

    def test_regex_is_identical_in_apply_service(self) -> None:
        self.assertEqual(translate._KO_BROKEN_ENDING_RE.pattern, svc._KO_BROKEN_ENDING_RE.pattern)


class ApplyServiceRefusesTest(unittest.TestCase):
    def test_apply_service_refuses_without_any_request(self) -> None:
        item = {"finding_id": "f-001", "finding_text": "English text.", "finding_text_ko": "교육이 부족한다.",
                "translation_method": "llm_assisted"}
        with tempfile.TemporaryDirectory() as tmp:
            _write_outbox_file(tmp, "batch.json", [item])
            with _patch_get() as get, _patch_patch() as patch:
                report = svc.apply_outbox(tmp, _BASE_URL, _SERVICE_KEY)
        get.assert_not_called()
        patch.assert_not_called()
        self.assertEqual(report["items_errored"], 1)
        self.assertEqual(report["items_succeeded"], 0)


if __name__ == "__main__":
    unittest.main()
