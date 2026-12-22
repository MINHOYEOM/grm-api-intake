#!/usr/bin/env python3
"""WHO PQ 원천 대조 — RSS 와 독립된 공식 뉴스 목록으로 RSS 밖 공지를 놓침으로 드러낸다. 네트워크는 전부 목.

재현: WHO PQ RSS 는 최근 10건만 싣고 그 10건이 몇 달에 걸쳐 있다(12-22 실측: 11-24 이후 1건). 뉴스 목록에는
같은 기간 공지가 여럿 있었고(제품·API 사전적격·니트로사민 정책 등) 수집·제외 장부 어디에도 없었다. 대조기도 같은
RSS 만 원천으로 봐서 놓침 0 으로 보고했다.
"""
from __future__ import annotations

import os
import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import collect_intake as ci  # noqa: E402
import collect_who as who  # noqa: E402
import source_reconcile as sr  # noqa: E402

START, END = date(2026, 12, 8), date(2026, 12, 21)
BASE = "https://extranet.who.int"

RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>PQ</title>
 <item><title>Notice on Fee Adjustments for the WHO Prequalification Programme</title>
  <link>https://extranet.who.int/prequal/news/notice-fee-adjustments-who-prequalification-programme</link>
  <pubDate>Mon, 14 Dec 2026 09:00:00 +0000</pubDate><description>fees</description></item>
 <item><title>WHO PQT launches eCTD submissions through the ePQS Portal</title>
  <link>https://extranet.who.int/prequal/news/who-pqt-launches-ectd</link>
  <pubDate>Thu, 01 Oct 2026 09:00:00 +0000</pubDate><description>ectd</description></item>
</channel></rss>"""


def _article(slug: str, title: str, when: str, program: str = "M", body: str = "") -> str:
    date_div = (f'<div class="field field--name-field-date field--type-daterange">'
                f'<i class="fa-solid fa-clock"></i> {when}</div>') if when else ""
    return f"""
<article data-history-node-id="1" about="/prequal/news/{slug}" class="node node--type-news node--view-mode-teaser clearfix">
  <header><h2 class="node__title"><a href="/prequal/news/{slug}" rel="bookmark">
  <span class="field field--name-title">{title}</span></a></h2></header>
  <div class="node__content">
   <article about="/prequal/medicines" class="node node--type-stream"><div>{program}</div></article>
   <div class="highlighted-info-teaser"><div>Announcement</div>{date_div}</div>
   <div class="field--name-body"><p>{body}</p></div>
  </div>
</article>"""


PAGE0 = "<html><body><!-- x -->" + "".join([
    _article("updated-nitrosamines-contamination-policy", "Updated nitrosamines contamination policy",
             "21 December, 2026 - 10:55 (CET)"),
    _article("new-pq-listing-ivd", "New PQ Listing of an IVD", "18 December, 2026 - 09:00 (CET)",
             program="IVD", body="in vitro diagnostic"),
    # RSS 에 있는 글 — 목록 날짜가 RSS pubDate 와 달라도 RSS 쪽 하나로만 센다(주소 일치)
    _article("notice-fee-adjustments-who-prequalification-programme",
             "Notice on Fee Adjustments for the WHO Prequalification Programme", "15 December, 2026 - 08:00 (CET)"),
    _article("mylans-linezolid-prequalified", "Mylan&#039;s paediatric linezolid tablet product prequalified",
             "14 December, 2026 - 12:12 (CET)"),
    _article("mylans-linezolid-prequalified", "Mylan&#039;s paediatric linezolid tablet product prequalified",
             "14 December, 2026 - 12:12 (CET)"),   # 같은 주소 두 번 — 하나로
    _article("pinned-without-date", "PQT medicines at CPHI", ""),
    _article("active-pharmaceutical-ingredient-api-prequalified-31", "Active Pharmaceutical Ingredient (API) Prequalified",
             "25 November, 2026 - 15:42 (CET)"),
]) + "</body></html>"


class ParseTest(unittest.TestCase):
    def test_parse_items_dates_and_dedup(self):
        rows = who.parse_pq_news(PAGE0)
        self.assertEqual(len(rows), 6)
        first = rows[0]
        self.assertEqual(first["url"], BASE + "/prequal/news/updated-nitrosamines-contamination-policy")
        self.assertEqual(first["title"], "Updated nitrosamines contamination policy")
        self.assertEqual(first["date_iso"], "2026-12-21")
        self.assertEqual(rows[3]["title"], "Mylan's paediatric linezolid tablet product prequalified")
        self.assertEqual([r["date_iso"] for r in rows if not r["date_iso"]], [""])
        ivd = rows[1]
        self.assertTrue(who._excluded(ivd["blob"]), "제목·본문이 제외 규칙에 넘어가야 한다")
        self.assertNotIn("IVD", rows[0]["blob"].replace(rows[0]["title"], ""))

    def test_program_tag_alone_does_not_exclude(self):
        """여러 프로그램 공통 공지(M·IVD·MD 태그)도 제목·본문에 IVD 가 없으면 수집 범위 안 — 수집기와 같은 판정."""
        page = _article("contraceptive-device-workshop", "WHO PQ Workshop for Contraceptive Device Manufacturers",
                        "25 November, 2026 - 10:00 (CET)", program="ID IVD MD", body="workshop for manufacturers")
        row = who.parse_pq_news(page)[0]
        self.assertFalse(who._excluded(row["blob"]))

    def test_empty_or_unrelated_html(self):
        self.assertEqual(who.parse_pq_news(""), [])
        self.assertEqual(who.parse_pq_news("<article about='/prequal/medicines' class='node'></article>"), [])


class PageDocsTest(unittest.TestCase):
    def setUp(self):
        self.rows = who.parse_pq_news(PAGE0)
        self.urls, self.titles = sr._who_rss_keys(ET.fromstring(RSS))

    def test_only_rss_absent_in_window_kept_items_become_docs(self):
        docs, excluded, undated = sr.who_news_page_docs(self.rows, self.urls, self.titles, START, END)
        self.assertEqual([d.title for d in docs], ["Updated nitrosamines contamination policy",
                                                   "Mylan's paediatric linezolid tablet product prequalified"])
        self.assertEqual(excluded, {"out_of_scope_program": 1})   # IVD
        self.assertEqual(undated, 1)                               # 날짜 없는 고정 글 — 놓침으로 세지 않음
        d = docs[0]
        self.assertEqual(d.document_id, ci._stable_doc_id(ci.SOURCE_WHO, d.title, d.url, "2026-12-21"))

    def test_rss_item_with_other_date_not_double_counted(self):
        docs, _, _ = sr.who_news_page_docs(self.rows, self.urls, self.titles, START, END)
        self.assertFalse(any("fee" in d.title.lower() for d in docs))

    def test_title_match_counts_as_rss(self):
        rows = [{"url": BASE + "/prequal/news/other-slug", "title": "Updated Nitrosamines contamination policy!",
                 "date_iso": "2026-12-21", "blob": "x"}]
        docs, _, _ = sr.who_news_page_docs(rows, set(), {sr._who_title_key("Updated nitrosamines contamination policy")},
                                           START, END)
        self.assertEqual(docs, [])


class FetchTest(unittest.TestCase):
    def _run(self, *, flag: str | None, news=None):
        env = {k: v for k, v in os.environ.items() if k != "ENABLE_WHO_PQ_NEWS_RECONCILE"}
        if flag is not None:
            env["ENABLE_WHO_PQ_NEWS_RECONCILE"] = flag
        with patch.dict(os.environ, env, clear=True), \
                patch("grm_common.http_get_xml", return_value=ET.fromstring(RSS)), \
                patch.object(who, "fetch_pq_news", side_effect=news) as fp:
            return sr.fetch_who_rss(START, END), fp

    def test_flag_on_adds_rss_absent_items(self):
        out, _ = self._run(flag="true", news=lambda start: (who.parse_pq_news(PAGE0), True))
        self.assertFalse(out.partial)
        titles = {d.title for d in out.docs}
        self.assertIn("Updated nitrosamines contamination policy", titles)
        self.assertIn("Notice on Fee Adjustments for the WHO Prequalification Programme", titles)
        self.assertEqual(len(out.docs), 3)
        self.assertTrue(any("규칙상 제외 대상 1건(out_of_scope_program)" in n for n in out.notes), out.notes)

    def test_news_failure_is_partial_not_zero(self):
        def boom(start):
            raise RuntimeError("timeout")
        out, _ = self._run(flag="true", news=boom)
        self.assertTrue(out.partial)
        self.assertEqual(len(out.docs), 1)          # RSS 문서는 그대로
        self.assertTrue(any("확인 못 함" in n for n in out.notes), out.notes)

    def test_page_limit_before_window_start_is_partial(self):
        out, _ = self._run(flag="true", news=lambda start: (who.parse_pq_news(PAGE0), False))
        self.assertTrue(out.partial)
        self.assertTrue(any("전수 아님" in n for n in out.notes), out.notes)

    def test_flag_off_is_rss_only(self):
        out, fp = self._run(flag=None)
        fp.assert_not_called()
        self.assertEqual(len(out.docs), 1)
        self.assertFalse(out.partial)


class PagingTest(unittest.TestCase):
    def test_stops_once_older_than_start(self):
        old = _article("old", "Old notice", "1 November, 2026 - 10:00 (CET)")
        pages = [PAGE0, "<html>" + old + "</html>", "<html>never</html>"]
        calls = []

        def get(url):
            calls.append(url)
            return pages[len(calls) - 1]
        with patch.object(who, "_get_html", side_effect=get), patch.object(who.time, "sleep"):
            rows, complete = who.fetch_pq_news(date(2026, 11, 20))
        self.assertTrue(complete)
        self.assertEqual(len(calls), 2)   # 첫 쪽 가장 오래된 글 11-25 ≥ 11-20 → 둘째 쪽(11-01)에서 멈춤, 셋째 쪽은 안 받음
        self.assertEqual(len(rows), 7)

    def test_page_limit_reports_incomplete(self):
        def get(url):
            n = url.rsplit("=", 1)[-1] if "page=" in url else "0"
            return "<html>" + _article(f"p{n}", f"Notice {n}", "20 December, 2026 - 10:00 (CET)") + "</html>"
        with patch.object(who, "_get_html", side_effect=get), patch.object(who.time, "sleep"):
            rows, complete = who.fetch_pq_news(date(2026, 11, 1), max_pages=3)
        self.assertFalse(complete)
        self.assertEqual(len(rows), 3)


class UrlMatchClassificationTest(unittest.TestCase):
    """목록에서만 본 문서는 예전에 RSS 로 받은 같은 글과 키가 다를 수 있다(게시일 차이) — 주소로도 맞춰 헛경보를 막는다."""
    SPEC = sr.SPEC_BY_KEY["who_rss"]
    URL = BASE + "/prequal/news/api-prequalified-31"

    def _doc(self, url_match: bool) -> sr.SourceDoc:
        return sr.SourceDoc(document_id="page-key", url=self.URL, title="API Prequalified",
                            published="2026-12-10", url_match=url_match)

    def _run(self, doc, *, collected_urls=frozenset(), ledger=None):
        from grm_common import canonical_url_key
        urls = {canonical_url_key("WHO", u) for u in collected_urls}
        return sr.reconcile_source(self.SPEC, sr.FetchOutcome(docs=[doc]), run_date=date(2026, 12, 22),
                                   window=(START, END), collected={"WHO::rss-key"}, ledger=ledger or {},
                                   collected_urls=urls)

    def test_stored_url_counts_as_collected(self):
        res = self._run(self._doc(True), collected_urls={self.URL + "/"})
        self.assertEqual((res.counts["collected"], res.counts["missed"]), (1, 0))

    def test_ledger_url_counts_as_excluded(self):
        from grm_common import canonical_url_key
        ledger = {sr.LEDGER_URL_PREFIX + canonical_url_key("WHO", self.URL):
                  sr.LedgerRow(basis="metadata", reason_code="out_of_scope_program")}
        res = self._run(self._doc(True), ledger=ledger)
        self.assertEqual((res.counts["excluded"], res.counts["missed"]), (1, 0))

    def test_rss_docs_keep_id_only_rule(self):
        """RSS 문서(url_match 아님)는 종전 규칙 그대로 — WHO 는 수집기가 주소 dedup 을 안 하므로 주소 일치를 쓰지 않는다."""
        res = self._run(self._doc(False), collected_urls={self.URL})
        self.assertEqual(res.counts["missed"], 1)

    def test_load_ledger_adds_url_keys(self):
        from unittest.mock import MagicMock
        from grm_common import canonical_url_key
        r = MagicMock(status_code=200)
        r.json.return_value = [{"document_id": "e28dcf8a8903", "basis": "metadata",
                                "reason_code": "out_of_scope_program", "official_url": self.URL}]
        http = MagicMock()
        http.get.return_value = r
        out = sr.load_ledger("https://x.supabase.co", "KEY", ["WHO"], session=http)["WHO"]
        self.assertEqual(out["e28dcf8a8903"].reason_code, "out_of_scope_program")
        self.assertIs(out[sr.LEDGER_URL_PREFIX + canonical_url_key("WHO", self.URL)], out["e28dcf8a8903"])
        self.assertIn("official_url", http.get.call_args.kwargs["params"]["select"])

    def test_page_docs_are_url_match(self):
        rows = who.parse_pq_news(PAGE0)
        urls, titles = sr._who_rss_keys(ET.fromstring(RSS))
        docs, _, _ = sr.who_news_page_docs(rows, urls, titles, START, END)
        self.assertTrue(docs and all(d.url_match for d in docs))


class ZeroReadIsUnverifiedTest(unittest.TestCase):
    """목록 구조가 바뀌어 0건을 읽으면 '빠짐 없음'이 아니라 '확인 못 함'이어야 한다."""
    def test_structure_change_raises(self):
        with patch.object(who, "_get_html", return_value="<html><div class='new-layout'>…</div></html>"), \
                patch.object(who.time, "sleep"):
            with self.assertRaises(RuntimeError):
                who.fetch_pq_news(date(2026, 11, 1))

    def test_fetch_who_rss_reports_partial_on_zero_read(self):
        env = dict(os.environ, ENABLE_WHO_PQ_NEWS_RECONCILE="true")
        with patch.dict(os.environ, env, clear=True), \
                patch("grm_common.http_get_xml", return_value=ET.fromstring(RSS)), \
                patch.object(who, "_get_html", return_value="<html></html>"), patch.object(who.time, "sleep"):
            out = sr.fetch_who_rss(START, END)
        self.assertTrue(out.partial)
        self.assertTrue(any("확인 못 함" in n for n in out.notes), out.notes)

class WorkflowTest(unittest.TestCase):
    def test_reconcile_workflow_turns_it_on(self):
        wf = (ROOT / ".github" / "workflows" / "grm-source-reconcile.yml").read_text(encoding="utf-8")
        self.assertIn("ENABLE_WHO_PQ_NEWS_RECONCILE: ${{ vars.ENABLE_WHO_PQ_NEWS_RECONCILE || 'true' }}", wf)


if __name__ == "__main__":
    unittest.main()
