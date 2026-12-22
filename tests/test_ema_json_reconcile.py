#!/usr/bin/env python3
"""EMA 원천 대조 — RSS 4개와 독립된 공식 JSON 내보내기로 RSS 가 싣지 않은 뉴스·지침을 드러낸다. 네트워크는 전부 목.

재현(12-22 실측, 11-24~12-22): news RSS 가 뉴스 18건 중 2건(12-04 CVMP 회의 요약, 12-11 FOP 첫 의약품)을 싣지 않았고,
지침 RSS 는 GVP 문서 3건(11-25)·생약 성찰 문서 1건(12-08)을 싣지 않았다. 6건 모두 수집·제외 장부 어디에도 없었는데
대조기는 같은 RSS 만 원천으로 봐서 놓침 0 이었다.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_intake as ci  # noqa: E402
import source_reconcile as sr  # noqa: E402

START, END = date(2026, 11, 24), date(2026, 12, 22)
E = "https://www.ema.europa.eu"

NEWS = [
    {"title": "First medicine for FOP", "news_url": E + "/en/news/first-medicine-eu-fop",
     "first_published_date": "11/12/2026"},
    {"title": "EMA business hours", "news_url": E + "/en/news/ema-business-hours-3",
     "first_published_date": "18/12/2026"},                       # RSS 에 있음
    {"title": "Old news", "news_url": E + "/en/news/old", "first_published_date": "01/10/2026"},
    {"title": "No date", "news_url": E + "/en/news/nodate", "first_published_date": ""},
]
DOCS = [
    {"name": "GVP Annex I rev 6", "type": "scientific-guideline",
     "document_url": E + "/en/documents/scientific-guideline/gvp-annex-i-rev-6_en.pdf",
     "first_published_date": "2026-11-25T10:00:00Z"},
    {"name": "Annex 14 concept paper", "type": "scientific-guideline",     # RSS 는 system/files 표기
     "document_url": E + "/en/documents/scientific-guideline/concept-paper-annex-14_en.pdf",
     "first_published_date": "2026-12-11T10:00:00Z"},
    {"name": "Herbal reflection paper", "type": "regulatory-procedural-guideline",
     "document_url": E + "/en/documents/regulatory-procedural-guideline/herbal-reflection_en.pdf",
     "first_published_date": "2026-12-08T10:00:00Z"},
    {"name": "PIP decision", "type": "pip-decision",                       # 대조 유형 아님
     "document_url": E + "/en/documents/pip-decision/p-1_en.pdf", "first_published_date": "2026-12-08T10:00:00Z"},
]
RSS_URLS = {sr._ema_url_key(E + "/en/news/ema-business-hours-3"),
            sr._ema_url_key(E + "/system/files/documents/scientific-guideline/concept-paper-annex-14-en.pdf")}


class JsonDocsTest(unittest.TestCase):
    def test_only_rss_absent_in_window_news_and_guidelines(self):
        docs, undated = sr.ema_json_docs(NEWS, DOCS, RSS_URLS, START, END)
        self.assertEqual(sorted(d.title for d in docs),
                         ["First medicine for FOP", "GVP Annex I rev 6", "Herbal reflection paper"])
        self.assertEqual(undated, 1)
        self.assertTrue(all(d.url_match for d in docs))
        fop = next(d for d in docs if d.title.startswith("First"))
        self.assertEqual(fop.published, "2026-12-11")
        self.assertEqual(fop.document_id, ci._stable_doc_id(ci.SOURCE_EMA, fop.title, fop.url, "2026-12-11"))

    def test_url_key_joins_both_spellings(self):
        self.assertEqual(sr._ema_url_key(E + "/system/files/documents/other/x-en.pdf"),
                         sr._ema_url_key(E + "/en/documents/other/x_en.pdf"))

    def test_dates(self):
        self.assertEqual(sr._ema_date("11/12/2026"), "2026-12-11")
        self.assertEqual(sr._ema_date("2026-11-25T10:00:00Z"), "2026-11-25")
        self.assertEqual(sr._ema_date(None), "")


class JsonRowsTest(unittest.TestCase):
    def _resp(self, body: bytes):
        r = MagicMock(status_code=200, content=body)
        r.raise_for_status.return_value = None
        return r

    def test_bom_and_data_wrapper(self):
        body = "\ufeff".encode("utf-8") + json.dumps({"meta": {}, "data": DOCS}).encode("utf-8")
        with patch.object(sr.requests, "get", return_value=self._resp(body)):
            self.assertEqual(len(sr._ema_json_rows("u")), 4)

    def test_shape_change_is_error_not_empty(self):
        with patch.object(sr.requests, "get", return_value=self._resp(b'{"meta": {}}')):
            with self.assertRaises(sr.SourceFetchError):
                sr._ema_json_rows("u")


class FetchEmaTest(unittest.TestCase):
    RSS_DOC = sr.SourceDoc(document_id="rss-1", url=E + "/en/news/ema-business-hours-3", title="EMA business hours",
                           published="2026-12-18")

    def _run(self, flag: bool, rows=None):
        env = {k: v for k, v in os.environ.items() if k != "ENABLE_EMA_JSON_RECONCILE"}
        if flag:
            env["ENABLE_EMA_JSON_RECONCILE"] = "true"
        with patch.dict(os.environ, env, clear=True), \
                patch.object(sr, "fetch_rss_spec", return_value=sr.FetchOutcome(docs=[self.RSS_DOC])), \
                patch.object(sr, "_ema_rss_all_urls", return_value=RSS_URLS), \
                patch.object(sr, "_ema_json_rows", side_effect=rows) as jr:
            return sr.fetch_ema(START, END), jr

    def test_flag_on_adds_json_only_docs(self):
        out, _ = self._run(True, rows=[NEWS, DOCS])
        self.assertFalse(out.partial)
        self.assertEqual(len(out.docs), 4)                        # RSS 1 + JSON 만 3
        self.assertTrue(any("3건을 원천에 더함" in n for n in out.notes), out.notes)
        self.assertTrue(any("inspections" in n for n in out.notes), out.notes)

    def test_json_failure_is_partial(self):
        out, _ = self._run(True, rows=RuntimeError("503"))
        self.assertTrue(out.partial)
        self.assertEqual([d.document_id for d in out.docs], ["rss-1"])
        self.assertTrue(any("확인 못 함" in n for n in out.notes), out.notes)

    def test_flag_off_rss_only(self):
        out, jr = self._run(False)
        jr.assert_not_called()
        self.assertEqual(len(out.docs), 1)

    def test_registered(self):
        self.assertIs(sr.FETCHERS["ema"], sr.fetch_ema)


class ZeroReadIsUnverifiedTest(FetchEmaTest.__base__):
    """JSON 이 비었거나 칸 이름이 바뀌어 0건을 읽으면 '확인 못 함'."""
    def _run(self, rows):
        env = dict(os.environ, ENABLE_EMA_JSON_RECONCILE="true")
        with patch.dict(os.environ, env, clear=True), \
                patch.object(sr, "fetch_rss_spec", return_value=sr.FetchOutcome(docs=[FetchEmaTest.RSS_DOC])), \
                patch.object(sr, "_ema_rss_all_urls", return_value=RSS_URLS), \
                patch.object(sr, "_ema_json_rows", side_effect=rows):
            return sr.fetch_ema(START, END)

    def test_empty_data_raises(self):
        resp = MagicMock(status_code=200, content=b'{"meta": {}, "data": []}')
        resp.raise_for_status.return_value = None
        with patch.object(sr.requests, "get", return_value=resp):
            with self.assertRaises(sr.SourceFetchError):
                sr._ema_json_rows("u")

    def test_renamed_fields_are_unverified(self):
        renamed = [{"headline": "x", "url": E + "/en/news/x", "date": "2026-12-01"}]
        out = self._run([renamed, DOCS])
        self.assertTrue(out.partial)
        self.assertTrue(any("확인 못 함" in n for n in out.notes), out.notes)

class WorkflowTest(unittest.TestCase):
    def test_reconcile_workflow_turns_it_on(self):
        wf = (ROOT / ".github" / "workflows" / "grm-source-reconcile.yml").read_text(encoding="utf-8")
        self.assertIn("ENABLE_EMA_JSON_RECONCILE: ${{ vars.ENABLE_EMA_JSON_RECONCILE || 'true' }}", wf)


if __name__ == "__main__":
    unittest.main()
