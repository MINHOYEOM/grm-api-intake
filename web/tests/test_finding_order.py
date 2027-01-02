#!/usr/bin/env python3
"""지적의 원문 차례와 번호(web/finding_order.py). CI 는 `tests/test_web_finding_order.py` 로 순회한다."""
from __future__ import annotations

import json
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
    fo.attach({"documents": [doc]}, orders)
    return orders


def _signal(observations: list[tuple[int, str]]) -> dict:
    raw = {"fda_483_observations": [{"number": n, "deficiency": t, "detail": ""} for n, t in observations]}
    signal = {k: "x" for k in gf.RAW_SIGNAL_REQUIRED_FIELDS}
    return {**signal, "schema_version": gf.RAW_SIGNAL_SCHEMA_VERSION, "raw_signal_id": RAW, "document_id": "F",
            "source": "FDA 483", "source_kind": "483", "published_date": "2026-12-01", "official_url": "https://www.fda.gov/media/1/download",
            "raw_json": json.dumps(raw), "row_json": "{}", "raw_sha256": "0" * 64}


class FindingOrderTest(unittest.TestCase):
    def _page(self, doc: dict) -> list:
        nos = fo.numbers(doc)
        return [(f["text_ko"], nos.get(f["finding_id"])) for f in wl_reply_eval.shown_findings(doc)]

    def _committed_page(self, document_id: str) -> list:
        """커밋된 자료로 그 문서 화면에 나오는 차례대로의 번호."""
        docs = json.loads(fo.DOCS_FILE.read_text(encoding="utf-8"))["documents"]
        doc = next(d for d in docs if d["document_id"] == document_id)
        fo.attach({"documents": [doc]})
        return [n for _, n in self._page(doc)]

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
        by = {f["text_ko"][-1]: f["finding_id"] for f in doc["findings"]}
        fo.attach({"documents": [doc]}, {"D": {by["1"]: [None, None], by["2"]: [2, 2], by["3"]: [3, 3]}})
        self.assertEqual(self._page(doc), [("국문 2", 2), ("국문 3", 3), ("국문 1", None)])

    def test_unsolved_or_repeated_waits_for_the_original(self):
        lost = _doc("FDA 483", [1, 2, 3])
        lost["findings"][0]["text_orig"] = "고친 글"
        for doc in (lost, _doc("FDA 483", [1, 2, 2, 3]), _doc("FDA Warning Letter", [1, 2, 3])):
            self.assertEqual(_built(doc), {})
            self.assertTrue(fo.missing(doc, {}))

    def test_position_is_not_a_printed_number(self):
        doc = _doc("MFDS", [3, 1, 2])
        _built(doc)
        self.assertEqual(self._page(doc), [("국문 1", None), ("국문 2", None), ("국문 3", None)])

    def test_stray_numbers_are_dropped(self):
        def nos(*ns):
            return [v[1] for v in fo.drop_stray_numbers({f"f{i:02}": [i + 1, n] for i, n in enumerate(ns)}).values()]
        self.assertEqual(nos(7, 8, 40, 11, 12), [7, 8, None, 11, 12])
        self.assertEqual(nos(1, 2, 14, 3), [1, 2, None, 3])
        self.assertEqual(nos(1, 2, 3, 1, 2), [1, 2, 3, 1, 2])           # 절마다 다시 센다
        self.assertEqual(nos(1, 2, 4, 3, 5), [1, 2, 4, 3, 5])
        self.assertEqual(nos(1, 2, 5, 9, 10), [1, 2, 5, 9, 10])         # 건너뛴 번호는 그대로

    def test_warning_letter_from_the_stored_letter(self):
        texts = ["Your firm failed to clean.", "Your firm failed to test.", "Repeat observations at the site.",
                 "The scope of the investigation was narrow."]
        doc = {"document_id": "W", "source": "FDA Warning Letter",
               "findings": [{"finding_id": f"finding-{i}", "text_ko": "국문", "text_orig": t}
                            for i, t in zip("dbca", texts)]}
        body = (f"Intro. 1. {texts[0]} More text.\n 2. {texts[1]} See OOS No. 14. {texts[3]} "
                f"Misbranded drugs 1) {texts[2]}")
        orders: dict = {}
        self.assertEqual(fo.fill([doc], orders, {"W": {"raw_json": json.dumps({"wl_body_full": body})}}), ["W"])
        self.assertEqual(orders["W"], {"finding-d": [1, 1], "finding-b": [2, 2], "finding-a": [3, None],
                                       "finding-c": [4, 1]})
        self.assertFalse(fo.missing(doc, orders))
        gone: dict = {}
        fo.fill([doc], gone, {"W": {"raw_json": "{}"}})                # 원문에서 못 찾아도 다시 읽지 않는다
        self.assertEqual(gone["W"]["finding-a"], [None, None])
        self.assertFalse(fo.missing(doc, gone))

    def test_number_one_inside_the_lead_sentence(self):
        def first(text, after=2):
            rows = {"a": [1, None], "b": [2, after], "c": [3, 3]}
            return fo.number_after_lead(rows, {"a": text})["a"][1]
        self.assertEqual(first("Your website is misleading. More specifically, 1. The product label is false."), 1)
        self.assertEqual(first("These include the following: 1) Failure to test a specimen."), 1)
        self.assertIsNone(first("Specifically, 1. The label is false.", after=3))           # 2 로 이어지지 않는다
        self.assertIsNone(first("Specifically, 1. The label is false. 2. The site is false."))   # 번호가 둘
        self.assertIsNone(first("The study started on July 18. Consequently, it failed."))
        self.assertIsNone(first("You failed to submit an IND under section 505(i)(1) of the Act."))
        self.assertEqual(self._committed_page("4ab0607cc164"), [1, 2, 3, 4])

    def test_483_with_two_forms_follows_the_original_list(self):
        obs = [(1, "Written procedures are not followed for cleaning."), (2, "Laboratory records are not complete."),
               (1, "Equipment is not maintained at suitable intervals."), (2, "Employees are not trained in their duties.")]
        signal = _signal(obs)
        import findings_extractors as fx
        found = fx.findings_from_raw_signal(signal)
        self.assertEqual(len(found), 4)
        doc = {"document_id": "F", "source": "FDA 483", "findings": sorted(
            ({"finding_id": f["finding_id"], "text_ko": "국문", "text_orig": f["finding_text"]} for f in found),
            key=lambda f: f["finding_id"])}
        orders: dict = {}
        fo.fill([doc], orders, {"F": signal})
        self.assertEqual(list(orders["F"]), [f["finding_id"] for f in found])
        self.assertEqual(list(orders["F"].values()), [[1, 1], [2, 2], [3, 1], [4, 2]])

    def test_fill_never_touches_the_file_on_failure(self):
        class Broken:
            @staticmethod
            def get(*a, **k):
                raise OSError("down")
        with tempfile.TemporaryDirectory() as tmp:
            docs, out = pathlib.Path(tmp) / "d.json", pathlib.Path(tmp) / "o.json"
            doc = _doc("FDA Warning Letter", [1, 2])
            docs.write_text(json.dumps({"measured_on": "2026-12-29", "documents": [doc]}), encoding="utf-8")
            argv = ["--docs", str(docs), "--out", str(out), "--supabase-url", "https://x.supabase.co",
                    "--service-role-key", "k"]
            self.assertEqual(fo.main(argv, http=Broken), 3)
            self.assertFalse(out.exists())
            fo.write(out, {"D": {f["finding_id"]: [1, None] for f in doc["findings"]}}, "2026-12-29")
            self.assertEqual(fo.main(argv, http=Broken), 0)              # 새 문서가 없으면 읽지 않는다

    def test_repeated_numbers_show_and_references_stay_unambiguous(self):
        doc = _doc("FDA 483", [1, 2, 3])
        ids = [f["finding_id"] for f in doc["findings"]]
        fo.attach({"documents": [doc]}, {"D": {ids[2]: [1, 1], ids[0]: [2, 2], ids[1]: [3, 2]}})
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

    def test_refresh_keeps_the_lines_as_they_were(self):
        doc = _doc("FDA 483", [4, 3, 2, 1])          # 문서 자료의 차례는 지적 id 순이다
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "o.json"
            raws = {f["finding_id"]: RAW for f in doc["findings"]}
            fo.write(path, fo.build([doc], raws), "2026-12-29")
            first = path.read_bytes()
            self.assertEqual([p for p, _ in fo.load(path)["D"].values()], [1, 2, 3, 4])
            again = fo.build([doc], raws, fo.load(path))
            self.assertNotEqual(list(again["D"]), list(fo.load(path)["D"]), "차례가 이미 같다 — 검사가 헛돈다")
            fo.write(path, again, "2026-12-29")
            self.assertEqual(path.read_bytes(), first)

    def test_raw_ids_are_read_page_by_page(self):
        pages = {"": [{"finding_id": "a", "raw_signal_id": "r1"}, {"finding_id": "b", "raw_signal_id": "r1"}],
                 "b": [{"finding_id": "c", "raw_signal_id": "r2"}], "c": []}
        self.assertEqual(refresh.fetch_raw_ids("", "", get=pages.__getitem__, pacing=0), {"a": "r1", "b": "r1", "c": "r2"})
        with self.assertRaises(RuntimeError):       # 같은 자리만 되풀이해 읽으면 멈춘다
            refresh.fetch_raw_ids("", "", get=lambda last: pages[""], pacing=0)

    def test_committed_data(self):
        orders = fo.load()
        docs = json.loads(fo.DOCS_FILE.read_text(encoding="utf-8"))["documents"]
        self.assertLess(sum(fo.missing(d, orders) for d in docs), 40)
        self.assertEqual(self._committed_page("fda483-82552"), [1, 2, 3, 4, 5, 7, 8, 9, 10])
        self.assertEqual(orders["fda483-82552"]["finding-94dc755c5b0989159e0afb93"], [1, 1])
        self.assertTrue(all(n is None for d in docs if d["source"] == "MFDS"
                            for _, n in orders.get(d["document_id"], {}).values()))

    def test_pinned_rows_survive_a_recompute(self):
        doc = _doc("FDA 483", [1, 2, 3])
        by_text = {f["text_orig"]: f["finding_id"] for f in doc["findings"]}
        hand = {by_text["Observation text 3-2"]: [1, 1], by_text["Observation text 1-0"]: [2, 2],
                by_text["Observation text 2-1"]: [3, None]}
        with tempfile.TemporaryDirectory() as tmp:
            path, pins = pathlib.Path(tmp) / "order.json", pathlib.Path(tmp) / "pins.json"
            pins.write_text(json.dumps({"schema_version": "grm-finding-order-pins/v1", "documents": {"D": hand}}),
                            encoding="utf-8")
            fo.write(path, _built(doc), "2027-01-02")               # 갱신이 순번으로 다시 계산한 값
            self.assertNotEqual(fo.load(path)["D"], hand, "계산값이 이미 같다 — 검사가 헛돈다")
            self.assertEqual(fo.load(path, pins)["D"], hand)

    def test_committed_pins(self):
        orders, pins = fo.load(), fo._read(fo.PINS_FILE, "grm-finding-order-pins/v1")
        for did, rows in pins.items():
            self.assertEqual([p for p, _ in rows.values()], list(range(1, len(rows) + 1)), did)
            nos = [n for _, n in rows.values() if n]
            self.assertEqual(nos, sorted(set(nos)), did)            # 번호가 겹치거나 뒤집히지 않는다
            self.assertEqual({k: orders[did][k] for k in rows}, rows, did)

    def test_daily_refresh_commits_the_file(self):
        for name in ("grm-findings-docs.yml", "grm-findings-refresh-bundle.yml"):
            wf = (REPO_ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            self.assertIn("FINDING_ORDER_PATH: web/data/finding_order.json", wf)
            self.assertEqual(wf.count('"$FINDING_ORDER_PATH"'), 2, name)
            self.assertNotIn("--skip-order", wf)
            run = wf.index("python -X utf8 web/finding_order.py")
            self.assertLess(wf.index("findings_docs_refresh.py \\"), run)
            self.assertLess(run, wf.index("name: Freeze renderer-produced goldens"))


if __name__ == "__main__":
    unittest.main()
