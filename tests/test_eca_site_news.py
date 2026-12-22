"""ECA 사이트 뉴스 목록 보충 — RSS 에 실리지 않은 기사도 수집·대조한다(2026-12-22).

재현: ECA RSS 는 최근 10건뿐이고 사이트 기사 일부를 아예 싣지 않았다. 사이트 날짜 11-25 기사가
11-26~28 수집 때 RSS 창 안에 없었고(창 안 4건 = 이미 받은 4건), 그 뒤로도 RSS 에 나오지 않아
DB 에 없다. 원천 대조도 같은 RSS 를 원천으로 봐서 놓침을 세지 못했다.

중복 방지 계약: 보충은 '지금 RSS 피드 전체 + 정본(DB)의 ECA 기사'와 같은 기사(주소 끝 조각 일치·
≥40자 앞부분 일치·제목 일치)를 뺀다. 판정 재료(사이트 목록·RSS·DB) 중 하나라도 못 읽으면 보충하지 않는다.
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
BASE = "https://www.gmp-compliance.org/gmp-news/"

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

MISSING_ALIAS = "monotemperature-incubation-of-em-samples-an-alternative-or-not"
MISSING_URL = BASE + MISSING_ALIAS
# RSS 로 예전에 받았고 지금은 피드에서 밀려난 기사 — DB 에는 RSS 주소·RSS 날짜로 있다
OLD_RSS_SLUG = "supply-chain-under-the-microscope-fdas-now-samples-drugs-straight-from-pharmacies-and-distributors"
OLD_SITE_ALIAS = OLD_RSS_SLUG[:60]          # 사이트 alias 는 앞부분만(잘림)
RETITLED_DB = ("https://www.gmp-compliance.org/gmp-news/approval-cmdh-blue-box", "Approval: CMDH updates Blue Box requirements once again")


def _site(*extra):
    news = [
        {"types": "NEWS", "headline": "What is the Process for Cleaning Validation in the Pharmaceutical Industry?",
         "alias": "what-is-the-process-for-cleaning-validation-in-the-pharmaceutical-industry",
         "date_formatted": "24.11.2026", "teaser": "\nteaser a"},
        # 사이트 alias 가 RSS 주소보다 짧다(앞부분 일치, 60자) → 같은 기사
        {"types": "NEWS", "headline": "Swissmedic: New Self-Declaration Form for Veterinarians to S",
         "alias": "swissmedic-new-self-declaration-form-for-veterinarians-to-su",
         "date_formatted": "25.11.2026", "teaser": ""},
        # RSS·DB 어디에도 없는 기사 → 보충 대상(실제 누락 사례와 같은 모양)
        {"types": "NEWS", "headline": "Monotemperature Incubation of EM Samples - an Alternative or not?",
         "alias": MISSING_ALIAS, "date_formatted": "25.11.2026", "teaser": "\nThe incubation conditions ..."},
        {"types": "NEWS", "headline": "Old news", "alias": "old-news", "date_formatted": "01.10.2026", "teaser": ""},
        {"types": "GUIDELINES", "headline": "Some guideline", "alias": "some-guideline",
         "date_formatted": "25.11.2026", "teaser": ""},
        {"types": "NEWS", "headline": "Broken date", "alias": "broken-date", "date_formatted": "2026-11-25", "teaser": ""},
    ]
    return {"news": {str(i): e for i, e in enumerate(news + list(extra))}}


SITE = _site()
# 지적 1 재현: RSS 에서 밀려난 옛 기사가 사이트에서 다른 날짜·짧은 alias 로 창 안에 있다
SITE_WITH_OLD = _site(
    {"types": "NEWS", "headline": "Supply Chain under the Microscope: FDA now samples drugs from pharmacies",
     "alias": OLD_SITE_ALIAS, "date_formatted": "25.11.2026", "teaser": ""},
    {"types": "NEWS", "headline": "Approval: CMDH updates Blue Box Requirements once again",
     "alias": "approval-cmdh-updates-blue-box-requirements-once-again", "date_formatted": "25.11.2026", "teaser": ""},
)
DB_KNOWN = [(BASE + OLD_RSS_SLUG, "Supply Chain under the Microscope: FDA's now samples drugs straight from pharmacies"),
            RETITLED_DB]


def _xml(url, *a, **k):
    return ET.fromstring(RSS)


def _rss_fields():
    return [ci._ECA_FEED_SPEC.extract(el, "eca", ci.ECA_RSS_URL)
            for el in ci._ECA_FEED_SPEC.iter_items(ET.fromstring(RSS))]


class SiteNewsParseTest(unittest.TestCase):
    def test_parse_keeps_news_with_valid_date(self) -> None:
        fields = ci.eca_site_news_fields(SITE)
        self.assertEqual([f.date_iso for f in fields], ["2026-11-24", "2026-11-25", "2026-11-25", "2026-10-01"])
        self.assertIn(MISSING_URL, [f.link for f in fields])

    def test_parse_list_shape_and_garbage(self) -> None:
        self.assertEqual(len(ci.eca_site_news_fields({"news": list(SITE["news"].values())})), 4)
        self.assertEqual(ci.eca_site_news_fields({"news": None}), [])
        self.assertEqual(ci.eca_site_news_fields([]), [])


class SameArticleTest(unittest.TestCase):
    def test_site_only_drops_rss_matches_and_out_of_window(self) -> None:
        known = [(f.link, f.title) for f in _rss_fields()]
        extra = ci.eca_site_only(ci.eca_site_news_fields(SITE), known, START, END)
        self.assertEqual([f.link for f in extra], [MISSING_URL])

    def test_title_match_counts_as_same(self) -> None:
        site = ci.eca_site_news_fields({"news": [{"types": "NEWS", "headline": "Monotemperature Incubation of EM Samples - an Alternative or not?",
                                                   "alias": "totally-different-alias", "date_formatted": "25.11.2026"}]})
        known = [("https://x/gmp-news/x", "Monotemperature incubation of EM samples: an alternative or not")]
        self.assertEqual(ci.eca_site_only(site, known, START, END), [])

    def test_short_prefix_does_not_hide_real_missing(self) -> None:
        # 짧은 조각(<40자)이 다른 기사 주소의 앞부분이어도 같은 기사로 보지 않는다
        site = ci.eca_site_news_fields({"news": [{"types": "NEWS", "headline": "FDA Warning Letter to X",
                                                   "alias": "fda-warning-letter", "date_formatted": "25.11.2026"}]})
        known = [(BASE + "fda-warning-letter-300-oos-results-more-than-200-invalidated", "Other title")]
        self.assertEqual(len(ci.eca_site_only(site, known, START, END)), 1)
        self.assertFalse(ci.eca_same_slug("fda-warning-letter", "fda-warning-letter-300-oos"))
        self.assertTrue(ci.eca_same_slug(OLD_SITE_ALIAS, OLD_RSS_SLUG))

    def test_title_html_entities_are_unescaped(self) -> None:
        self.assertEqual(ci._eca_title_key("USP Publishes &lt;1068&gt; FDA&#39;s"),
                         ci._eca_title_key("USP Publishes <1068> FDA's"))

    def test_previously_collected_article_dropped_from_rss_is_not_resupplemented(self) -> None:
        # 지적 1: 지금 RSS 에는 없고 DB 에만 있는 기사(짧은 alias·다른 날짜·다른 제목 표기)
        known = [(f.link, f.title) for f in _rss_fields()] + DB_KNOWN
        extra = ci.eca_site_only(ci.eca_site_news_fields(SITE_WITH_OLD), known, START, END)
        self.assertEqual([f.link for f in extra], [MISSING_URL])


def _env(**kw):
    base = {"ENABLE_ECA_SITE_NEWS": "true", "ENABLE_ECA_ARTICLE_EXCERPT": "false"}
    base.update(kw)
    return patch.dict(os.environ, base)


class CollectEcaSupplementTest(unittest.TestCase):
    def test_flag_on_adds_only_the_missing_article(self) -> None:
        with _env(), patch.object(ci, "http_get_xml", side_effect=_xml), \
                patch.object(ci, "http_get_json", return_value=SITE_WITH_OLD), \
                patch.object(ci, "load_known_eca_articles", return_value=DB_KNOWN):
            items, err = ci.collect_eca_rss(START, END)
        self.assertIsNone(err)
        urls = [it.official_url for it in items]
        self.assertEqual(len(urls), 3)                       # RSS 2 + 사이트 보충 1
        self.assertEqual(urls.count(MISSING_URL), 1)
        extra = items[-1]
        self.assertEqual(extra.source, ci.SOURCE_ECA)
        self.assertEqual(extra.api_query, ci.ECA_SITE_NEWS_URL)
        self.assertEqual(extra.date_iso, "2026-11-25")
        self.assertEqual(extra.document_id,
                         ci._stable_doc_id(ci.SOURCE_ECA, extra.headline, MISSING_URL, "2026-11-25"))

    def test_rss_refetch_failure_skips_supplement(self) -> None:
        # 지적 2: 판정용 RSS 를 못 읽으면 사이트 기사 전부가 '새 기사'가 되면 안 된다
        calls = {"n": 0}

        def flaky(url, *a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                return ET.fromstring(RSS)
            raise RuntimeError("rss down")

        with _env(), patch.object(ci, "http_get_xml", side_effect=flaky), \
                patch.object(ci, "http_get_json", return_value=SITE), \
                patch.object(ci, "load_known_eca_articles", return_value=[]):
            items, err = ci.collect_eca_rss(START, END)
        self.assertIsNone(err)
        self.assertEqual(len(items), 2)

    def test_db_lookup_failure_skips_supplement(self) -> None:
        with _env(), patch.object(ci, "http_get_xml", side_effect=_xml), \
                patch.object(ci, "http_get_json", return_value=SITE), \
                patch.object(ci, "load_known_eca_articles", return_value=None):
            items, _ = ci.collect_eca_rss(START, END)
        self.assertEqual(len(items), 2)

    def test_flag_off_by_default_no_site_call(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENABLE_ECA_SITE_NEWS", None)
            with patch.object(ci, "http_get_xml", side_effect=_xml), \
                 patch.object(ci, "http_get_json", side_effect=AssertionError("must not call")):
                items, err = ci.collect_eca_rss(START, END)
        self.assertIsNone(err)
        self.assertEqual(len(items), 2)

    def test_site_failure_keeps_rss_items(self) -> None:
        with _env(), patch.object(ci, "http_get_xml", side_effect=_xml), \
                patch.object(ci, "http_get_json", side_effect=RuntimeError("boom")), \
                patch.object(ci, "load_known_eca_articles", return_value=[]):
            items, err = ci.collect_eca_rss(START, END)
        self.assertIsNone(err)
        self.assertEqual(len(items), 2)


class _Resp:
    def __init__(self, status, payload):
        self.status_code, self._p = status, payload

    def json(self):
        return self._p


class _Sess:
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(params)
        return self.pages.pop(0)


class LoadKnownTest(unittest.TestCase):
    def test_no_credentials_is_none(self) -> None:
        with patch.dict(os.environ, {"SUPABASE_URL": "", "SUPABASE_SERVICE_ROLE_KEY": ""}):
            self.assertIsNone(ci.load_known_eca_articles(START))

    def test_reads_rows_and_http_error_is_none(self) -> None:
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with patch.dict(os.environ, env):
            s = _Sess([_Resp(200, [{"official_url": "u", "title": "t"}])])
            self.assertEqual(ci.load_known_eca_articles(START, session=s), [("u", "t")])
            self.assertEqual(s.calls[0]["source"], f"eq.{ci.SOURCE_ECA}")
            self.assertEqual(s.calls[0]["published_date"], "gte.2026-11-19")
            self.assertIsNone(ci.load_known_eca_articles(START, session=_Sess([_Resp(500, {})])))


class ReconcileEcaTest(unittest.TestCase):
    def test_reconcile_source_list_includes_only_truly_missing(self) -> None:
        # 지적 3: DB 에 있는 옛 기사는 원천 목록에 더하지 않는다(더하면 다른 키로 '놓침')
        with _env(), patch.object(ci, "http_get_xml", side_effect=_xml), \
                patch.object(ci, "http_get_json", return_value=SITE_WITH_OLD), \
                patch.object(ci, "load_known_eca_articles", return_value=DB_KNOWN):
            out = sr.fetch_eca(START, END)
        self.assertEqual(sorted(d.url for d in out.docs if "gmp-compliance.org" in d.url and d.url.startswith(BASE)
                                and d.url not in {f.link for f in _rss_fields()}), [MISSING_URL])
        self.assertEqual(len(out.docs), 3)
        self.assertFalse(out.partial)

    def test_reconcile_supplement_failure_is_partial(self) -> None:
        with _env(), patch.object(ci, "http_get_xml", side_effect=_xml), \
                patch.object(ci, "http_get_json", return_value=SITE), \
                patch.object(ci, "load_known_eca_articles", return_value=None):
            out = sr.fetch_eca(START, END)
        self.assertTrue(out.partial)
        self.assertEqual(len(out.docs), 2)

    def test_reconcile_flag_off_is_rss_only(self) -> None:
        with _env(ENABLE_ECA_SITE_NEWS="false"), patch.object(ci, "http_get_xml", side_effect=_xml), \
                patch.object(ci, "http_get_json", side_effect=AssertionError("must not call")):
            out = sr.fetch_eca(START, END)
        self.assertEqual(len(out.docs), 2)

    def test_eca_spec_uses_fetch_eca(self) -> None:
        self.assertIs(sr.FETCHERS["eca"], sr.fetch_eca)


if __name__ == "__main__":
    unittest.main()
