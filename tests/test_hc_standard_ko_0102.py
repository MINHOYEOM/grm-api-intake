"""캐나다 표준 번역표 — 같은 문장은 같은 국문, 새 문장만 번역."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import findings_translate_pick as picker
import hc_standard_ko as hc
import ko_source_check

A = "The temperature and/or humidity control was inadequate."
B = "The maintenance of records was inadequate."


def _item(fid: str, text: str, source: str = hc.SOURCE) -> dict:
    return {"finding_id": fid, "source": source, "published_date": "2027-01-02", "finding_text": text,
            "finding_text_ko": "", "translation_method": ""}


class TableTest(unittest.TestCase):
    def test_every_entry_is_one_sentence_and_passes_the_source_check(self):
        table = hc.load()
        self.assertGreaterEqual(len(table), 327)
        for en, ko in table.items():
            self.assertEqual(hc.split_en(en), [en])
            self.assertEqual(ko_source_check.check(en, ko), [], en)

    def test_compose_needs_every_sentence(self):
        table = {A: "가.", B: "나."}
        self.assertEqual(hc.compose(f"{B} {A}", table), "나. 가.")
        self.assertIsNone(hc.compose(f"{A} A new sentence was found.", table))

    def test_prefill_fills_known_text_and_hints_partial_one(self):
        items = [_item("a", A), _item("b", f"{A} A new sentence was found."), _item("c", A, "FDA 483")]
        done, rest = hc.prefill(items, {A: "가."})
        self.assertEqual([(x["finding_id"], x["finding_text_ko"]) for x in done], [("a", "가.")])
        self.assertEqual(rest[0][hc.HINT_KEY], {A: "가."})
        self.assertEqual(rest[1], items[2])

    def test_add_keeps_existing_and_needs_matching_sentence_count(self):
        table = {A: "가."}
        self.assertEqual(hc.add(table, f"{A} {B}", "다른 가. 나다."), 1)
        self.assertEqual(table, {A: "가.", B: "나다."})
        self.assertEqual(hc.add(table, "New one. It has two.", "한 문장이다."), 0)


class PickerTest(unittest.TestCase):
    def test_picker_prefills_outside_the_budget(self):
        known = next(iter(hc.load()))
        plan = {"schema_version": "x", "items": [_item("a", known), _item("b", "Brand new sentence.", "MFDS")]}
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "plan.json", Path(tmp) / "pick.json"
            src.write_text(json.dumps(plan), encoding="utf-8")
            self.assertEqual(picker.main([str(src), "--output", str(out), "--max-rows", "1",
                                          "--held-list", str(Path(tmp) / "none.json")]), 0)
            picked = json.loads(out.read_text(encoding="utf-8"))
        ko = {x["finding_id"]: x["finding_text_ko"] for x in picked["items"]}
        self.assertEqual(ko, {"b": "", "a": hc.load()[known]})
        self.assertEqual(picked["standard_rows"], 1)
        self.assertEqual(picked["remaining_rows"], 0)


if __name__ == "__main__":
    unittest.main()
