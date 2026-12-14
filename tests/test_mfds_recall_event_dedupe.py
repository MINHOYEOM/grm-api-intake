# -*- coding: utf-8 -*-
"""같은 식약처 회수 사건이 사유 문구만 달라 두 장으로 들어온 것을 조립·사전 점검이 막는지.

계기(2026-12-14 호): 케이앤제이씨 회수가 같은 날·같은 두 품목·같은 사업자번호인데, 재수집 때 사유가 더
자세해져 `collect_mfds_recall._document_id`(사유 문구까지 해시)가 다른 id 를 냈다. 카드·표 행·건수가 두 배.
fixture 는 그 실제 쌍(스캐폴드 카드 2장 + 델타 슬롯)이다.
"""
import copy
import importlib.util
import json
import unittest
from pathlib import Path

import assemble_publish_brief as apb

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("company_precheck_dup", ROOT / "company" / "editorial" / "precheck.py")
precheck = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(precheck)

FX = json.loads((ROOT / "tests" / "fixtures" / "mfds_recall_dup_pair_2026_12_14.json").read_text(encoding="utf-8"))
THIN, RICH = "recall-5e535830db85", "recall-6a69ba537668"


def _pair():
    return copy.deepcopy(FX["scaffold"]["cards"])


class DedupeUnitTest(unittest.TestCase):
    def test_keeps_the_card_with_the_longer_reason(self):
        rep = apb.AssembleReport()
        out = apb.dedupe_mfds_recall_events(_pair(), rep)
        self.assertEqual([c["id"] for c in out], [RICH])
        self.assertEqual(rep.duplicate_recall_ids, [THIN])

    def test_order_of_input_does_not_matter(self):
        out = apb.dedupe_mfds_recall_events(list(reversed(_pair())))
        self.assertEqual([c["id"] for c in out], [RICH])

    def test_tie_keeps_lowest_id(self):
        a, b = _pair()
        b["quotes"] = copy.deepcopy(a["quotes"])
        out = apb.dedupe_mfds_recall_events([b, a])
        self.assertEqual([c["id"] for c in out], [THIN])

    def test_single_card_untouched(self):
        a, _ = _pair()
        self.assertEqual(apb.dedupe_mfds_recall_events([a]), [a])

    # ── 안전성: 다르면 절대 안 묶인다(병합은 사실을 지우는 연산) ──
    def test_different_issue_date_is_kept(self):
        a, b = _pair()
        for f in b["facts"]:
            if f["label"] == "발행일":
                f["value"] = "2026-12-09"
        self.assertEqual(len(apb.dedupe_mfds_recall_events([a, b])), 2)

    def test_different_firm_bizrno_is_kept(self):
        a, b = _pair()
        b["deterministic_detail"]["bizrno"] = "9999999999"
        self.assertEqual(len(apb.dedupe_mfds_recall_events([a, b])), 2)

    def test_different_product_set_is_kept(self):
        a, b = _pair()
        b["merged_items"] = b["merged_items"][:1]
        self.assertEqual(len(apb.dedupe_mfds_recall_events([a, b])), 2)

    def test_missing_bizrno_is_never_grouped(self):
        a, b = _pair()
        a["deterministic_detail"].pop("bizrno")
        b["deterministic_detail"].pop("bizrno")
        self.assertEqual(len(apb.dedupe_mfds_recall_events([a, b])), 2)

    def test_non_mfds_or_non_recall_is_never_grouped(self):
        a, b = _pair()
        a["agency"] = b["agency"] = "Health Canada"
        self.assertEqual(len(apb.dedupe_mfds_recall_events([a, b])), 2)
        a, b = _pair()
        a["id"], b["id"] = "admin-1", "admin-2"
        self.assertEqual(len(apb.dedupe_mfds_recall_events([a, b])), 2)


class AssemblyPathTest(unittest.TestCase):
    def _assemble(self):
        return apb.assemble_publish_brief(copy.deepcopy(FX["scaffold"]), copy.deepcopy(FX["delta"]), strict=False)

    def test_assembled_brief_has_one_card_and_one_count(self):
        out, rep = self._assemble()
        self.assertEqual([c["id"] for c in out["cards"]], [RICH])
        self.assertEqual(out["brief"]["coverage"]["rendered"], 1)
        self.assertEqual(rep.duplicate_recall_ids, [THIN])

    def test_precheck_blocks_the_duplicate_in_the_delta(self):
        lines = precheck.assembly_lines(copy.deepcopy(FX["delta"]), copy.deepcopy(FX["scaffold"]))
        self.assertTrue(any(THIN in x and "중복" in x for x in lines), lines)

    def test_precheck_passes_when_the_duplicate_is_removed(self):
        delta = copy.deepcopy(FX["delta"])
        del delta["cards"][THIN]
        lines = precheck.assembly_lines(delta, copy.deepcopy(FX["scaffold"]))
        self.assertFalse(any("중복" in x for x in lines), lines)


if __name__ == "__main__":
    unittest.main()
