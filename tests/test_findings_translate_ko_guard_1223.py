#!/usr/bin/env python3
"""국문 번역 검증 가드(2026-12-23) — 실행기 출력 잘림 흔적은 무조건 차단, 국문이 영문의 0.3배 미만이면 그 항목만 보류.

배경: 07-20 번역 배치의 공개 경고서한 10행에 '…6179 tokens truncated…' 같은 흔적이 그대로 저장됐다(가운데가 비고
다른 서한의 글이 붙음). 그때의 `_validate_item` 은 빈 값·한글 없음·원문과 같음만 막았다.

뮤테이션 확인(수동): `_validate_item` 의 ko_cut_mark 검사 줄을 지우면 CutMarkBlocksTest 가, `_held_short_ko` 가 항상 None 을
돌려주게 하면 ShortKoHeldTest 가 깨진다.
"""

from __future__ import annotations

import glob
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

import findings_translate as translate
import findings_translate_apply_service as svc
from tests.test_findings_translate import _pair, _seed_db
from tests.test_findings_translate_apply_service import (
    _BASE_URL,
    _SERVICE_KEY,
    _FakeResponse,
    _patch_get,
    _patch_patch,
    _write_outbox_file,
)

ROOT = Path(__file__).resolve().parent.parent
CUT = "…6179 tokens truncated… 뒤에 다른 서한의 글이 붙음"
LONG_EN = ("Your firm failed to establish written procedures for the cleaning of equipment. " * 8).strip()  # 400자 이상
assert len(LONG_EN) >= 400


def _db_rows(en: str) -> dict:
    return {"f-1": {"finding_id": "f-1", "finding_text": en, "finding_text_ko": ""}}


def _item(en: str, ko: str, **extra) -> dict:
    return {"finding_id": "f-1", "finding_text": en, "finding_text_ko": ko, "translation_method": "llm_assisted", **extra}


class CutMarkBlocksTest(unittest.TestCase):
    def test_clean_translation_passes(self) -> None:
        self.assertEqual(translate._validate_item(_item(LONG_EN, "귀사는 설비 세척 절차서를 수립하지 않았다. " * 8), _db_rows(LONG_EN)), [])

    def test_cut_mark_blocks_new_item(self) -> None:
        errs = translate._validate_item(_item(LONG_EN, "귀사는 " + CUT), _db_rows(LONG_EN))
        self.assertTrue(any("truncation mark" in e for e in errs), errs)

    def test_cut_mark_variants(self) -> None:
        for mark in ("9468 tokens truncated", "1,234 chars truncated", "50 lines truncated", "7300  tokens   truncated"):
            self.assertTrue(translate.ko_cut_mark(f"앞 …{mark}… 뒤"), mark)
        for ok in ("잘린 문서", "tokens", "truncated", "토큰이 잘렸다"):
            self.assertFalse(translate.ko_cut_mark(ok), ok)

    def test_cut_mark_blocks_restore_item_too(self) -> None:
        old = "old english text"
        db = {"f-1": {"finding_id": "f-1", "finding_text": old, "finding_text_ko": "옛 국문"}}
        import hashlib
        item = _item(LONG_EN, "귀사는 " + CUT, kind=translate.RESTORE_KIND,
                     finding_text_old_md5=hashlib.md5(old.encode()).hexdigest())
        errs = translate._validate_item(item, db)
        self.assertTrue(any("truncation mark" in e for e in errs), errs)

    def test_cut_mark_blocks_whole_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "g.sqlite3")
            _seed_db(db_path, [_pair(document_id="a", firm="A", finding_text="Batch record review was skipped."),
                               _pair(document_id="b", firm="B", finding_text="Cleaning residue exceeded limit.")])
            plan = translate.build_translation_plan(db_path)
            for i, it in enumerate(plan["items"]):
                it["finding_text_ko"] = "정상 번역 문장이다." if i else "앞부분 …9468 tokens truncated… 뒷부분"
                it["translation_method"] = "llm_assisted"
            res = translate.apply_translations(plan, db_path, write_file=False)
            self.assertFalse(res["ready"])
            self.assertEqual(res["updated"], 0)

    def test_regex_is_identical_in_apply_service(self) -> None:
        self.assertEqual(translate._KO_CUT_MARK_RE.pattern, svc._KO_CUT_MARK_RE.pattern)

    def test_apply_service_refuses_cut_mark_without_any_request(self) -> None:
        item = {"finding_id": "f-001", "finding_text": "English text.", "finding_text_ko": "국문 " + CUT,
                "translation_method": "llm_assisted"}
        with tempfile.TemporaryDirectory() as tmp:
            _write_outbox_file(tmp, "batch.json", [item])
            with _patch_get() as get, _patch_patch() as patch:
                report = svc.apply_outbox(tmp, _BASE_URL, _SERVICE_KEY)
        get.assert_not_called()
        patch.assert_not_called()
        self.assertEqual(report["items_errored"], 1)
        self.assertEqual(report["items_succeeded"], 0)


class ShortKoHeldTest(unittest.TestCase):
    def test_short_ko_is_held_with_reason(self) -> None:
        held = translate._held_short_ko(_item(LONG_EN, "귀사는 세척 절차서를 두지 않았다."))
        self.assertIsNotNone(held)
        self.assertEqual(held["reason"], "ko_too_short")
        self.assertLess(held["ratio"], 0.3)

    def test_boundary_and_exemptions(self) -> None:
        en = "a" * 500
        self.assertIsNone(translate.ko_too_short(en, "가" * 150))          # 0.30 → 정상(미만만 보류)
        self.assertEqual(translate.ko_too_short(en, "가" * 149), 0.298)
        self.assertIsNone(translate.ko_too_short("a" * 399, "가"))          # 400자 미만은 보지 않는다
        self.assertIsNone(translate.ko_too_short("세척 밸리데이션 기준 미달. " * 40, "가"))  # 원문이 한국어
        self.assertIsNone(translate._held_short_ko(_item(LONG_EN, "짧은 국문", short_ko_ok=True)))  # 번역자 표시

    def test_short_item_is_held_but_batch_still_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "g.sqlite3")
            _seed_db(db_path, [_pair(document_id="a", firm="A", finding_text="Batch record review was skipped."),
                               _pair(document_id="b", firm="B", finding_text=LONG_EN)])
            plan = translate.build_translation_plan(db_path)
            for it in plan["items"]:
                it["finding_text_ko"] = "배치 기록 검토가 누락되었다." if len(it["finding_text"]) < 100 else "짧다."
                it["translation_method"] = "llm_assisted"
            res = translate.apply_translations(plan, db_path, write_file=False)
            self.assertTrue(res["ready"], res)
            self.assertEqual(res["errors"], [])
            self.assertEqual(res["updated"], 1)
            self.assertEqual([h["reason"] for h in res["held"]], ["ko_too_short"])


class DemandLostHeldTest(unittest.TestCase):
    """[2026-12-29] 식약처가 요구한 '~할 것'을 '~하지 않았다'로 단정한 국문은 그 항목만 보류한다."""

    SRC = "시험실 기타 [별표 1] 7.1 시험에서 얻은 모든 기록을 보존할 것"

    def test_statement_is_held_and_demand_passes(self) -> None:
        held = translate._held_item(_item(self.SRC, "시험에서 얻은 모든 기록을 보존하지 않았다(별표 1 제7.1호, 시험실, 기타)."))
        self.assertEqual(held["reason"], "ko_demand_lost")
        for ko in ("시험에서 얻은 모든 기록을 보존할 것(별표 1 제7.1호).", "모든 기록을 보존해야 한다.", "모든 기록의 보존을 요구했다."):
            self.assertIsNone(translate._held_item(_item(self.SRC, ko)), ko)

    def test_demand_in_the_middle_counts(self) -> None:
        src = "품질경영 기타 [별표 1] - 절차를 개선할 것 - 교육을 실시할 것. (담당: 의약품안전과)"
        self.assertTrue(translate.ko_demand_lost(src, "절차가 미흡했고 교육을 실시하지 않았다."))
        self.assertFalse(translate.ko_demand_lost(src, "절차를 개선할 것. 교육을 실시할 것."))

    def test_other_sources_are_not_touched(self) -> None:
        self.assertFalse(translate.ko_demand_lost("시설장비 기타 [별표 1] 차압 관리 미흡", "차압 관리가 미흡했다."))
        self.assertFalse(translate.ko_demand_lost("장비를 사용할 것으로 예상하고 기록하지 않았다", "기록하지 않았다."))
        self.assertFalse(translate.ko_demand_lost("Records were not kept.", "기록을 보관하지 않았다."))

    def test_daily_brief_tells_the_translator(self) -> None:
        text = (ROOT / "company" / "translation" / "findings-daily.md").read_text(encoding="utf-8")
        self.assertIn("원문이 '~할 것'이면 국문도 '~할 것'으로 둔다", text)
        self.assertIn("ko_demand_lost", text)


class EveryAppliedBatchStillPassesTest(unittest.TestCase):
    """지금까지 적용된 번역(translations/applied·outbox 전수)이 새 가드에 막히지 않는다."""

    # 2026-12-23 전수: 하한에 걸린 5건 — 모두 영문이 OCR 중복이거나 목록 요약인 정상 행(보류만 되고 오류는 아니다).
    KNOWN_SHORT = {
        "finding-1476f6163241d64f8a252bec", "finding-f0928ddc3ed7bf40aa64090e", "finding-417e3f67264fa24b7d3fabfd",
        "finding-51da6ace62bac0a31b33e164", "finding-77927c8ba7d458dd3fa233e3",
    }

    def test_no_cut_marks_and_only_known_rows_are_held(self) -> None:
        files = sorted(glob.glob(str(ROOT / "translations" / "applied" / "*.json")) + glob.glob(str(ROOT / "translations" / "outbox" / "*.json")))
        self.assertGreater(len(files), 100)
        total = 0
        held: set[str] = set()
        for p in files:
            data = json.loads(Path(p).read_text(encoding="utf-8"))
            items = data if isinstance(data, list) else data.get("items", [])
            for it in items:
                if not isinstance(it, dict):
                    continue
                total += 1
                self.assertFalse(translate.ko_cut_mark(str(it.get("finding_text_ko") or "")), (p, it.get("finding_id")))
                h = translate._held_short_ko(it)
                if h:
                    held.add(h["finding_id"])
        self.assertGreater(total, 20000)
        self.assertLessEqual(held, self.KNOWN_SHORT, sorted(held - self.KNOWN_SHORT))


if __name__ == "__main__":
    unittest.main()
