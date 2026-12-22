"""ECA 사이트 뉴스 목록 보충 — RSS 에 실리지 않은 기사도 수집·대조한다(2026-12-22).

재현: ECA RSS 는 최근 10건뿐이고 사이트 기사 일부를 아예 싣지 않았다. 사이트 날짜 11-25 기사가
11-26~28 수집 때 RSS 창 안에 없었고(창 안 4건 = 이미 받은 4건), 그 뒤로도 RSS 에 나오지 않아
DB 에 없다. 원천 대조도 같은 RSS 를 원천으로 봐서 놓침을 세지 못했다.
"""
from __future__ import annotations

import os
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from unittest.mock import patch

import collect_intake as ci
import source_reconcile as sr

START = date(2026, 11, 19)
END = date(2026, 11, 26)

RSS = """<rss version="2.0"><channel>
  <item>
    <title>What is the Process for Cleaning Validation in the Pharmaceutical Industry?</title>
    <link>https://www.gmp-compliance.org/gmp-news/what-is-the-process-for-cleaning-validation-in-the-pharmaceutical-industry</link>
    <pubDate>24 Nov 2026 12:00:00 UTC</pubDate>
  </item>
  <item>
    <title>Swissmedic: New Self-Declaration Form for Veterinarians</title>
    <link>https://www.gmp-compliance.org/gmp-news/swissmedic-new-self-declaration-form-for-veterinarians-to-support-verification</link>
    <pubDate>23 Nov 2026 12:00:00 UTC</pubDate>
  </item>
</channel></rss>"""

SITE = {"news": {
    "0": {"types": "NEWS", "headline": "What is the Process for Cleaning Validation in the Pharmaceutical Industry?",
          "alias": "what-is-the-process-for-cleaning-validation-in-the-pharmaceutical-industry",
          "date_formatted": "24.11.2026", "teaser": "\nteaser a"},
    # 사이트 alias 가 RSS 주소보다 짧다(앞부분 일치) → 같은 기사
    "1": {"types": "NEWS", "headline": "Swissmedic: New Self-Declaration Form for Veterinarians to S",
          "alias": "swissmedic-new-self-declaration-form-for-veterinarians-to-su",
          "date_formatted": "25.11.2026", "teaser": ""},
    # RSS 에 없는 기사 → 보충 대상(실제 누락 사례와 같은 모양)
    "2": {"types": "NEWS", "headline": "Monotemperature Incubation of EM Samples - an Alternative or not?",
          "alias": "monotemperature-incubation-of-em-samples-an-alternative-or-not",
          "date_formatted": "25.11.2026", "teaser": "\nThe incubation conditions ..."},
    # 창 밖
    "3": {"types": "NEWS", "headline": "Old news", "alias": "old-news",
          "date_formatted": "01.10.2026", "teaser": ""},
    # 가이드라인 유형은 뉴스 RSS 대상이 아니다
    "4": {"types": "GUIDELINES", "headline": "Some guideline", "alias": "some-guideline",
          "date_formatted": "25.11.2026", "teaser": ""},
    # 날짜 모양이 깨진 항목은 버린다
    "5": {"types": "NEWS", "headline": "Broken date", "alias": "broken-date",
          "date_formatted": "2026-11-25", "teaser": ""},
}}

MISSING_URL = "https://www.gmp-compliance.org/gmp-news/monotemperature-incubation-of-em-samples-an-alternative-or-not"


def _xml(url, *a, **k):
    return ET.fromstring(RSS)


class SiteNewsParseTest(unittest.TestCase):
    def test_parse_keeps_news_with_valid_date(self) -> None:
        fields = ci.eca_site_news_fields(SITE)
        self.assertEqual([f.date_iso for f in fields], ["2026-11-24", "2026-11-25", "2026-11-25", "2026-10-01"])
        self.assertIn(MISSING_URL, [f.link for f in fields])

    def test_parse_list_shape_and_garbage(self) -> None:
        self.assertEqual(len(ci.eca_site_news_fields({"news": list(SITE["news"].values())})), 4)
        self.assertEqual(ci.eca_site_news_fields({"news": None}), [])
        self.assertEqual(ci.eca_site_news_fields([]), [])

    def test_site_only_drops_rss_matches_and_out_of_window(self) -> None:
        rss = [ci._ECA_FEED_SPEC.extract(el, "eca", ci.ECA_RSS_URL)
               for el in ci._ECA_FEED_SPEC.iter_items(ET.fromstring(RSS))]
        extra = ci.eca_site_only(ci.eca_site_news_fields(SITE), rss, START, END)
        self.assertEqual([f.link for f in extra], [MISSING_URL])

    def test_site_only_title_match_counts_as_same(self) -> None:
        site = ci.eca_site_news_fields({"news": [{"types": "NEWS", "headline": "Monotemperature Incubation of EM Samples - an Alternative or not?",
                                                   "alias": "totally-different-alias", "date_formatted": "25.11.2026"}]})
        rss = ci.eca_site_news_fields({"news": [{"types": "NEWS", "headline": "Monotemperature incubation of EM samples: an alternative or not",
                                                  "alias": "x", "date_formatted": "20.11.2026"}]})
        self.assertEqual(ci.eca_site_only(site, rss, START, END), [])


class CollectEcaSupplementTest(unittest.TestCase):
    def test_flag_on_adds_rss_missing_article(self) -> None:
        with patch.dict(os.environ, {"ENABLE_ECA_SITE_NEWS": "true", "ENABLE_ECA_ARTICLE_EXCERPT": "false"}):
            with patch.object(ci, "http_get_xml", side_effect=_xml), \
                 patch.object(ci, "http_get_json", return_value=SITE) as get_json:
                items, err = ci.collect_eca_rss(START, END)
        self.assertIsNone(err)
        get_json.assert_called_once()
        urls = [it.official_url for it in items]
        self.assertEqual(len(urls), 3)                       # RSS 2 + 사이트 보충 1
        self.assertEqual(urls.count(MISSING_URL), 1)
        extra = items[-1]
        self.assertEqual(extra.source, ci.SOURCE_ECA)
        self.assertEqual(extra.api_query, ci.ECA_SITE_NEWS_URL)
        self.assertEqual(extra.date_iso, "2026-11-25")
        self.assertEqual(extra.document_id,
                         ci._stable_doc_id(ci.SOURCE_ECA, extra.headline, MISSING_URL, "2026-11-25"))

    def test_flag_off_by_default_no_site_call(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENABLE_ECA_SITE_NEWS", None)
            with patch.object(ci, "http_get_xml", side_effect=_xml), \
                 patch.object(ci, "http_get_json", side_effect=AssertionError("must not call")):
                items, err = ci.collect_eca_rss(START, END)
        self.assertIsNone(err)
        self.assertEqual(len(items), 2)

    def test_site_failure_keeps_rss_items(self) -> None:
        with patch.dict(os.environ, {"ENABLE_ECA_SITE_NEWS": "true", "ENABLE_ECA_ARTICLE_EXCERPT": "false"}):
            with patch.object(ci, "http_get_xml", side_effect=_xml), \
                 patch.object(ci, "http_get_json", side_effect=RuntimeError("boom")):
                items, err = ci.collect_eca_rss(START, END)
        self.assertIsNone(err)
        self.assertEqual(len(items), 2)


class ReconcileEcaTest(unittest.TestCase):
    def test_reconcile_source_list_includes_site_only_article(self) -> None:
        with patch.dict(os.environ, {"ENABLE_ECA_SITE_NEWS": "true"}):
            with patch.object(ci, "http_get_xml", side_effect=_xml), \
                 patch.object(ci, "http_get_json", return_value=SITE):
                out = sr.fetch_eca(START, END)
        self.assertIn(MISSING_URL, [d.url for d in out.docs])
        self.assertEqual(len(out.docs), 3)
        self.assertFalse(out.partial)

    def test_reconcile_site_failure_is_partial(self) -> None:
        with patch.dict(os.environ, {"ENABLE_ECA_SITE_NEWS": "true"}):
            with patch.object(ci, "http_get_xml", side_effect=_xml), \
                 patch.object(ci, "http_get_json", side_effect=RuntimeError("boom")):
                out = sr.fetch_eca(START, END)
        self.assertTrue(out.partial)
        self.assertEqual(len(out.docs), 2)

    def test_reconcile_flag_off_is_rss_only(self) -> None:
        with patch.dict(os.environ, {"ENABLE_ECA_SITE_NEWS": "false"}):
            with patch.object(ci, "http_get_xml", side_effect=_xml), \
                 patch.object(ci, "http_get_json", side_effect=AssertionError("must not call")):
                out = sr.fetch_eca(START, END)
        self.assertEqual(len(out.docs), 2)

    def test_eca_spec_uses_fetch_eca(self) -> None:
        self.assertIs(sr.FETCHERS["eca"], sr.fetch_eca)


if __name__ == "__main__":
    unittest.main()
