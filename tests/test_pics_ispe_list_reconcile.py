#!/usr/bin/env python3
"""PIC/S 뉴스 목록·ISPE iSpeak 목록 원천 대조 — RSS 와 독립된 공식 목록으로 RSS 밖 글도 본다. 네트워크는 목.

목록 실패·구조 변경으로 0건을 읽음·쪽 한도는 '빠짐 없음'이 아니라 '확인 못 함'(partial)이어야 한다.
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

PICS_PAGE = """<div class="page_listing"><div class="pagecontenu "> <span class="date_listing"> December 2026</span>
<h2 >Concept Paper on the revision of Annex 14</h2><p>Geneva</p></div>
<div class="pagecontenu "> <span class="date_listing"> December 2026</span> <h2 >Press Release November 2026</h2></div>
<div class="pagecontenu "> <span class="date_listing"> October 2026</span> <h2 >Old news</h2></div></div>"""


def _ispe_item(slug, day):
    return (f'<div class="views-row"><a href="/pharmaceutical-engineering/ispeak/{slug}">t</a>'
            f'<time datetime="{day}T12:00:00Z">{day}</time></div>')


ISPE_P0 = "".join(_ispe_item(s, d) for s, d in [("in-rss", "2026-12-17"), ("only-list", "2026-12-04"),
                                                   ("only-list", "2026-12-04"), ("older", "2026-11-20")])


def _env(**flags):
    env = {k: v for k, v in os.environ.items() if not k.endswith("_RECONCILE")}
    env.update({k: "true" for k, v in flags.items() if v})
    return patch.dict(os.environ, env, clear=True)


class PicsTest(unittest.TestCase):
    RSS = sr.SourceDoc("pics-1", url="https://picscheme.org/en/news/annex-14", title="Concept Paper on the revision of Annex 14",
                       published="2026-12-14")

    def test_parse(self):
        rows = sr.parse_pics_news(PICS_PAGE)
        self.assertEqual([r["month"] for r in rows], ["2026-12", "2026-12", "2026-10"])

    def test_only_rss_absent_in_window(self):
        docs = sr.pics_news_docs(sr.parse_pics_news(PICS_PAGE), {sr._norm_title(self.RSS.title)}, START, END)
        self.assertEqual([d.title for d in docs], ["Press Release November 2026"])
        self.assertEqual(docs[0].published, "2026-12-01")
        self.assertEqual(docs[0].document_id,
                         ci._stable_doc_id(ci.SOURCE_PICS, docs[0].title, sr.PICS_NEWS_URL, "2026-12-01"))

    def _run(self, html, flag=True):
        with _env(ENABLE_PICS_NEWS_RECONCILE=flag), \
                patch.object(sr, "fetch_rss_spec", return_value=sr.FetchOutcome(docs=[self.RSS])), \
                patch.object(sr, "_pics_rss_titles", return_value={self.RSS.title}):
            return sr.fetch_pics(START, END, get_html=lambda u: html)

    def test_fetch_adds(self):
        out = self._run(PICS_PAGE)
        self.assertFalse(out.partial)
        self.assertEqual(len(out.docs), 2)

    def test_structure_change_is_unverified(self):
        out = self._run("<html><div class='news-new'></div></html>")
        self.assertTrue(out.partial)
        self.assertTrue(any("확인 못 함" in n for n in out.notes), out.notes)

    def test_failure_is_unverified(self):
        def boom(u):
            raise RuntimeError("timeout")
        with _env(ENABLE_PICS_NEWS_RECONCILE=True), \
                patch.object(sr, "fetch_rss_spec", return_value=sr.FetchOutcome(docs=[self.RSS])):
            out = sr.fetch_pics(START, END, get_html=boom)
        self.assertTrue(out.partial)

    def test_flag_off(self):
        out = self._run(PICS_PAGE, flag=False)
        self.assertEqual(len(out.docs), 1)


class IspeTest(unittest.TestCase):
    def test_parse_dedupes(self):
        rows = sr.parse_ispe_list(ISPE_P0)
        self.assertEqual([(r["url"].rsplit("/", 1)[-1], r["date"]) for r in rows],
                         [("in-rss", "2026-12-17"), ("only-list", "2026-12-04"), ("older", "2026-11-20")])

    def test_list_docs_skip_rss_and_stop_at_window(self):
        from grm_common import canonical_url_key
        rss = {canonical_url_key("ISPE", "https://ispe.org/pharmaceutical-engineering/ispeak/in-rss")}
        calls = []
        docs, partial, _ = sr.ispe_list_docs(START, rss, get_html=lambda u: calls.append(u) or ISPE_P0)
        self.assertEqual([d.url.rsplit("/", 1)[-1] for d in docs], ["only-list"])
        self.assertTrue(docs[0].url_match)
        self.assertFalse(partial)
        self.assertEqual(len(calls), 1)

    def test_page_limit_is_partial(self):
        page = _ispe_item("new", "2026-12-20")
        _, partial, notes = sr.ispe_list_docs(START, set(), get_html=lambda u: page, max_pages=2)
        self.assertTrue(partial)
        self.assertTrue(notes)

    def test_zero_read_is_unverified(self):
        with _env(ENABLE_ISPE_LIST_RECONCILE=True), \
                patch.object(sr, "fetch_rss_spec", return_value=sr.FetchOutcome(docs=[])), \
                patch.object(sr, "_list_html", return_value="<html>new layout</html>"):
            out = sr.fetch_ispe(START, END)
        self.assertTrue(out.partial)
        self.assertTrue(any("확인 못 함" in n for n in out.notes), out.notes)

    def test_registered_and_workflow(self):
        self.assertIs(sr.FETCHERS["pics"], sr.fetch_pics)
        self.assertIs(sr.FETCHERS["ispe"], sr.fetch_ispe)
        wf = (ROOT / ".github" / "workflows" / "grm-source-reconcile.yml").read_text(encoding="utf-8")
        for flag in ("ENABLE_PICS_NEWS_RECONCILE", "ENABLE_ISPE_LIST_RECONCILE"):
            self.assertIn(f"{flag}: ${{{{ vars.{flag} || 'true' }}}}", wf)


if __name__ == "__main__":
    unittest.main()
