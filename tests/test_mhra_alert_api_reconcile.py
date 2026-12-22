#!/usr/bin/env python3
"""MHRA 경보 원천 대조 — atom 피드와 독립된 GOV.UK 검색 API 로 atom 이 싣지 않은 의약품 경보도 본다. 네트워크는 목.

API 실패·응답 형식 변경·창 안 0건(atom 에는 있는데)은 '빠짐 없음'이 아니라 '확인 못 함'(partial)이어야 한다.
"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_intake as ci  # noqa: E402
import source_reconcile as sr  # noqa: E402

START, END = date(2026, 11, 24), date(2026, 12, 22)
G = "https://www.gov.uk"
IN_ATOM = {"title": "Class 2 Medicines Recall: A Ltd, Drug A, EL(26)A/50",
           "link": "/drug-device-alerts/class-2-medicines-recall-a", "public_timestamp": "2026-12-01T10:00:00Z",
           "alert_type": ["medicines-recall"]}
ONLY_API = {"title": "Class 4 Medicines Defect Notification: B Ltd, Drug B, EL(26)A/57",
            "link": "/drug-device-alerts/class-4-medicines-defect-b", "public_timestamp": "2026-12-17T14:00:06Z",
            "alert_type": ["medicines-recall-notification"]}
DEVICE = {"title": "Field Safety Notices: 8 to 12 December", "link": "/drug-device-alerts/fsn-8-12-dec",
          "public_timestamp": "2026-12-15T10:00:00Z", "alert_type": ["field-safety-notices"]}
OLD = dict(ONLY_API, link="/drug-device-alerts/old", public_timestamp="2026-10-01T10:00:00Z")
ATOM_DOC = sr.SourceDoc(document_id="atom-1", url=G + IN_ATOM["link"], title=IN_ATOM["title"], published="2026-12-01")


class ApiDocsTest(unittest.TestCase):
    def test_only_api_medicines_alerts_added(self):
        urls = {sr._mhra_url_key(ATOM_DOC.url)}
        docs, excluded = sr.mhra_alert_api_docs([IN_ATOM, ONLY_API, DEVICE, OLD], urls, set(), START, END)
        self.assertEqual([d.title for d in docs], [ONLY_API["title"]])
        self.assertTrue(docs[0].url_match)
        self.assertEqual(docs[0].document_id,
                         ci._stable_doc_id(ci.SOURCE_MHRA, ONLY_API["title"], G + ONLY_API["link"], "2026-12-17"))
        self.assertEqual(excluded, {"not_medicines_alert": 1})

    def test_title_match_counts_as_in_atom(self):
        docs, _ = sr.mhra_alert_api_docs([IN_ATOM], set(), {sr._norm_title(IN_ATOM["title"])}, START, END)
        self.assertEqual(docs, [])


class RowsTest(unittest.TestCase):
    def test_paging_until_total(self):
        pages = [{"results": [ONLY_API] * 100, "total": 150}, {"results": [ONLY_API] * 50, "total": 150}]
        rows = sr._govuk_alert_rows(START, get_json=lambda u, p: pages[p["start"] // 100])
        self.assertEqual(len(rows), 150)

    def test_shape_change_raises(self):
        with self.assertRaises(sr.SourceFetchError):
            sr._govuk_alert_rows(START, get_json=lambda u, p: {"items": []})


class FetchTest(unittest.TestCase):
    def _run(self, flag=True, rows=None, atom=(ATOM_DOC,)):
        env = {k: v for k, v in os.environ.items() if k != "ENABLE_MHRA_ALERT_API_RECONCILE"}
        if flag:
            env["ENABLE_MHRA_ALERT_API_RECONCILE"] = "true"
        with patch.dict(os.environ, env, clear=True), \
                patch.object(sr, "fetch_rss_spec", return_value=sr.FetchOutcome(docs=list(atom))), \
                patch.object(sr, "_govuk_alert_rows", side_effect=rows) as gr:
            return sr.fetch_mhra_alert(START, END), gr

    def test_flag_on_adds_api_only(self):
        out, _ = self._run(rows=[[IN_ATOM, ONLY_API, DEVICE]])
        self.assertFalse(out.partial)
        self.assertEqual(len(out.docs), 2)
        self.assertTrue(any("1건을 원천에 더함" in n for n in out.notes), out.notes)
        self.assertTrue(any("not_medicines_alert" in n for n in out.notes), out.notes)

    def test_api_failure_is_unverified(self):
        out, _ = self._run(rows=RuntimeError("503"))
        self.assertTrue(out.partial)
        self.assertTrue(any("확인 못 함" in n for n in out.notes), out.notes)

    def test_zero_read_while_atom_has_docs_is_unverified(self):
        out, _ = self._run(rows=[[]])
        self.assertTrue(out.partial)
        self.assertTrue(any("확인 못 함" in n for n in out.notes), out.notes)

    def test_quiet_week_both_empty_is_fine(self):
        out, _ = self._run(rows=[[]], atom=())
        self.assertFalse(out.partial)

    def test_flag_off(self):
        out, gr = self._run(flag=False)
        gr.assert_not_called()
        self.assertEqual(len(out.docs), 1)

    def test_registered_and_workflow(self):
        self.assertIs(sr.FETCHERS["mhra_alert"], sr.fetch_mhra_alert)
        wf = (ROOT / ".github" / "workflows" / "grm-source-reconcile.yml").read_text(encoding="utf-8")
        self.assertIn("ENABLE_MHRA_ALERT_API_RECONCILE: ${{ vars.ENABLE_MHRA_ALERT_API_RECONCILE || 'true' }}", wf)


if __name__ == "__main__":
    unittest.main()
