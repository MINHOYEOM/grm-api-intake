"""본문 없는 행정규칙·법령 행 다시 채우기 — dry 는 쓰지 않고, 본문 없는 행만 건드린다. 통신 없음."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import grm_common  # noqa: E402
import mfds_attachment as ma  # noqa: E402
import recollect_mfds_law_body as tool  # noqa: E402


def row(doc, **raw):
    return {"raw_signal_id": doc, "document_id": doc, "raw_sha256": "x", "official_url": "",
            "raw_json": json.dumps({"target": "admrul", **raw})}


class RecollectLawBodyTest(unittest.TestCase):
    rows = [row("admrul-1", law_go_kr_body_error="옛 실패"), row("admrul-2", **{ma.LAW_TEXT_KEY: "본문"})]

    def run_tool(self, apply, patch):
        saved = []
        report = tool.run(self.rows, apply, read=lambda item, get: patch, get=None,
                          save=lambda r, new: saved.append((r["document_id"], new)))
        return report, saved

    def test_dry_run_writes_nothing(self):
        report, saved = self.run_tool(False, {ma.LAW_TEXT_KEY: "[시행] 글", ma.STATUS_KEY: "ok"})
        self.assertEqual((report["blank"], report["filled"], saved), (1, 1, []))

    def test_apply_replaces_only_blank_rows(self):
        _, saved = self.run_tool(True, {ma.LAW_TEXT_KEY: "[시행] 글", ma.STATUS_KEY: "ok"})
        self.assertEqual([d for d, _ in saved], ["admrul-1"])
        self.assertNotIn("law_go_kr_body_error", saved[0][1])

    def test_empty_page_is_a_failure_not_a_write(self):
        report, saved = self.run_tool(True, {ma.STATUS_KEY: "law-page-empty"})
        self.assertEqual((report["failed"], saved), (1, []))


class ParseFailureSaysWhatCameTest(unittest.TestCase):
    def test_html_page_is_named_without_ids(self):
        body = b"<!DOCTYPE html><html><head><title>\xec\x95\x88\xeb\x82\xb4 OC=someid</title></head><body><br></body></html>"
        shape = grm_common.describe_non_xml(body)
        self.assertIn("HTML", shape)
        self.assertNotIn("someid", shape)


if __name__ == "__main__":
    unittest.main()
