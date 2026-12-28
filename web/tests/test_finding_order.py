#!/usr/bin/env python3
"""지적의 원문 차례와 번호(web/finding_order.py). CI 는 `tests/test_web_finding_order.py` 로 순회한다."""
from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = WEB_DIR.parent
for _p in (str(WEB_DIR), str(REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import finding_order as fo  # noqa: E402
import findings_docs_refresh as refresh  # noqa: E402
import grm_findings as gf  # noqa: E402
import render  # noqa: E402
import wl_reply_eval  # noqa: E402

RAW = "rawsig-1"


def _doc(source: str, ordinals: list[int]) -> dict:
    """지적 고유 id 순서로 놓은 문서 — 저장 자료와 같은 모양."""
    fs = []
    for i, n in enumerate(ordinals):
        text = f"Observation text {n}-{i}"
        fid = gf.finding_from_raw_signal({"raw_signal_id": RAW}, finding_text=text, ordinal=n)["finding_id"]
        fs.append({"finding_id": fid, "text_ko": f"국문 {n}", "text_orig": text, "category_label_ko": "분류"})
    return {"document_id": "D", "source": source, "findings": sorted(fs, key=lambda f: f["finding_id"])}


def _built(doc: dict, previous=None, raw=RAW) -> dict:
    orders = fo.build([doc], {f["finding_id"]: raw for f in doc["findings"]} if raw else {}, previous)
    fo.attach({"documents": [doc]}, orders, {})
    return orders


class FindingOrderTest(unittest.TestCase):
    def _page(self, doc: dict) -> list:
        nos = fo.numbers(doc)
        return [(f["text_ko"], nos.get(f["finding_id"])) for f in wl_reply_eval.shown_findings(doc)]

    def test_original_numbers_and_gaps(self):
        doc = _doc("FDA 483", [10, 3, 1, 5])
        before = [f["finding_id"] for f in doc["findings"]]
        _built(doc)
        self.assertEqual(self._page(doc), [("국문 1", 1), ("국문 3", 3), ("국문 5", 5), ("국문 10", 10)])
        # GRM 요지의 해시가 기대는 저장 순서는 그대로다.
        self.assertEqual([f["finding_id"] for f in doc["findings"]], before)

    def test_changed_text_keeps_the_known_number(self):
        doc = _doc("FDA 483", [1, 2, 4])
        orders = _built(doc)
        for f in doc["findings"]:
            f["text_orig"] += " (고친 글)"
        self.assertEqual(fo.build([doc], {f["finding_id"]: RAW for f in doc["findings"]}, orders), orders)
        self.assertEqual(fo.build([doc], {f["finding_id"]: RAW for f in doc["findings"]}), {})

    def test_unknown_finding_has_no_number_and_goes_last(self):
        doc = _doc("FDA 483", [1, 2, 3])
        lost = next(f for f in doc["findings"] if f["text_ko"] == "국문 1")
        lost["text_orig"] = "고친 글"
        _built(doc)
        self.assertEqual(self._page(doc), [("국문 2", 2), ("국문 3", 3), ("국문 1", None)])

    def test_repeated_number_is_not_shown(self):
        doc = _doc("FDA 483", [1, 2, 2, 3])
        _built(doc)
        self.assertEqual([n for _, n in self._page(doc)], [1, None, None, 3])

    def test_position_is_not_a_printed_number(self):
        for source in ("MFDS", "FDA Warning Letter"):
            doc = _doc(source, [3, 1, 2])
            _built(doc)
            self.assertEqual(self._page(doc), [("국문 1", None), ("국문 2", None), ("국문 3", None)], source)
            part = _doc(source, [3, 1, 2])
            part["findings"][0]["text_orig"] = "고친 글"
            self.assertEqual(_built(part), {}, source)       # 일부만 알면 차례를 바꾸지 않는다

    def test_fixed_rows_win_and_references_stay_unambiguous(self):
        doc = _doc("FDA 483", [1, 2, 3])
        ids = [f["finding_id"] for f in doc["findings"]]
        fo.attach({"documents": [doc]}, {}, {"D": {ids[2]: [1, 1], ids[0]: [2, 2], ids[1]: [3, 2]}})
        self.assertEqual([f["finding_id"] for f in wl_reply_eval.shown_findings(doc)], [ids[2], ids[0], ids[1]])
        self.assertEqual(fo.numbers(doc), {ids[2]: 1, ids[0]: 2, ids[1]: 2})
        self.assertEqual(wl_reply_eval.finding_numbers(doc), {ids[2]: 1})      # '2번 지적'은 어느 것인지 모른다

    def test_details_follow_the_page_order(self):
        doc = _doc("FDA 483", [2, 1])
        _built(doc)
        page = {**doc, "findings": wl_reply_eval.shown_findings(doc)}
        details = {f["finding_id"]: f"Detail of {f['text_ko']}" for f in doc["findings"]}
        self.assertEqual([d["text"] for d in render.doc_static_details(page, details, frozenset())],
                         ["Detail of 국문 1", "Detail of 국문 2"])
        src = (WEB_DIR / "render.py").read_text(encoding="utf-8")
        self.assertIn("static_details=(doc_static_details(_doc,", src)

    def test_file_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "o.json"
            self.assertEqual(fo.load(path), {})
            fo.write(path, {"D": {"finding-a": [1, None], "finding-b": [2, 2]}}, "2026-12-29")
            self.assertEqual(fo.load(path), {"D": {"finding-a": [1, None], "finding-b": [2, 2]}})

    def test_raw_ids_are_read_page_by_page(self):
        pages = {"": [{"finding_id": "a", "raw_signal_id": "r1"}, {"finding_id": "b", "raw_signal_id": "r1"}],
                 "b": [{"finding_id": "c", "raw_signal_id": "r2"}], "c": []}
        self.assertEqual(refresh.fetch_raw_ids("", "", get=pages.__getitem__, pacing=0), {"a": "r1", "b": "r1", "c": "r2"})
        with self.assertRaises(RuntimeError):       # 같은 자리만 되풀이해 읽으면 멈춘다
            refresh.fetch_raw_ids("", "", get=lambda last: pages[""], pacing=0)

    def test_committed_data(self):
        orders, fixed = fo.load(), fo.load(fo.FIXED_FILE)
        self.assertGreater(len(orders), 3000)
        six = orders["fda483-82552"]
        self.assertEqual([n for _, n in six.values()], [1, 2, 3, 5, 9, 10])
        self.assertEqual(six["finding-94dc755c5b0989159e0afb93"], [1, 1])
        self.assertTrue(fixed)

    def test_daily_refresh_commits_the_file(self):
        for name in ("grm-findings-docs.yml", "grm-findings-refresh-bundle.yml"):
            wf = (REPO_ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            self.assertIn("FINDING_ORDER_PATH: web/data/finding_order.json", wf)
            self.assertEqual(wf.count('"$FINDING_ORDER_PATH"'), 2, name)
            self.assertNotIn("--skip-order", wf)


if __name__ == "__main__":
    unittest.main()
