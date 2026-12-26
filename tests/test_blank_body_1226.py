"""본문이 빈 채 저장되던 EMA 소식·ECA 기사(12-26 조사 30건)가 다시 생기지 않는지."""
from __future__ import annotations

import inspect
import json
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

import backfill_blank_excerpts as b
import collect_intake as ci
import ema_document
import field_contract as fc
from grm_common import SOURCE_ECA, SOURCE_EMA

NEWS = "https://www.ema.europa.eu/en/news/"
PDF = "https://www.ema.europa.eu/en/documents/report/x_en.pdf"


def item(relevance: str, url: str) -> SimpleNamespace:
    return SimpleNamespace(qa_relevance=relevance, official_url=url, raw_payload={}, source=SOURCE_EMA,
                           document_id=url.rsplit("/", 1)[-1])


def response(code: int, text: str = "") -> requests.Response:
    r = requests.Response()
    r.status_code, r._content, r.encoding = code, text.encode(), "utf-8"
    return r


def read_ok(url, **_k):
    return ema_document.EmaDocument(url, "body", ema_document.STATUS_HTML_OK, "html", 0, 4)


def warnings_of(grm_health, stats) -> list:
    """켜고 끄는 인자는 모두 끈 채 건강 점검만 돌린다."""
    params = inspect.signature(grm_health._evaluate_health).parameters.values()
    kw = {p.name: False for p in params if p.default is inspect.Parameter.empty}
    kw.update(stats=stats, active=set())
    for name, value in (("handoff_error_msg", ""), ("run_date", date(2026, 12, 26))):
        if name in kw:
            kw[name] = value
    return grm_health._evaluate_health(**kw).warnings


class EmaPending(unittest.TestCase):
    def test_new_pending_news_is_read_and_unrelated_is_not(self):
        news, other = item("Pending", NEWS + "a"), item("Unrelated", NEWS + "b")
        with patch.object(ci.ema_document, "read_ema_fulltext", side_effect=read_ok) as read:
            health = ci.enrich_new_ema_news([news, other])
        self.assertEqual(news.raw_payload["article_excerpt"], "body")
        self.assertEqual(other.raw_payload, {})
        self.assertEqual((read.call_count, health["ok"]), (1, 1))

    def test_known_or_already_tried_news_is_not_fetched(self):
        known, done, failed = (item("Pending", NEWS + x) for x in "abc")
        done.raw_payload["article_excerpt"] = "x"
        failed.raw_payload["ema_document"] = {"status": "http-404"}
        with patch.object(ci.ema_document, "read_ema_fulltext", side_effect=read_ok) as read:
            ci.enrich_new_ema_news([known, done, failed], {f"{SOURCE_EMA}::{known.document_id}"})
        read.assert_not_called()

    def _assert_left(self, items, health, reason):
        for it in items:
            self.assertEqual(it.raw_payload, {"ema_document": {"status": reason}})
            self.assertEqual(fc.judge("ema", {"source": SOURCE_EMA, "document_id": "e", "row_json": "{}",
                                              "raw_json": json.dumps(it.raw_payload)})[0], fc.INCOMPLETE)
        self.assertEqual(health["reasons"][reason], len(items))
        self.assertTrue({it.document_id for it in items} <= set(health["docs"]))

    def test_count_limit(self):
        items = [item("Pending", NEWS + str(i)) for i in range(3)]
        with patch.object(ci, "EMA_ARTICLE_EXCERPT_CAP", 2), \
                patch.object(ci.ema_document, "read_ema_fulltext", side_effect=read_ok):
            health = ci.enrich_new_ema_news(items)
        self.assertEqual((health["attempted"], health["ok"]), (2, 2))
        self._assert_left(items[2:], health, "not-read:count-limit")

    def test_time_limit_covers_the_whole_step(self):
        items, now, waits = [item("Pending", NEWS + str(i)) for i in range(5)], [0.0], []

        def slow(url, *, timeout, retry_429):
            waits.append(timeout)
            now[0] += 100
            return read_ok(url)
        with patch.object(ci.ema_document, "read_ema_fulltext", side_effect=slow):
            health = ci.enrich_new_ema_news(items, clock=lambda: now[0], budget_seconds=210)
        self.assertEqual(health["attempted"], 3)
        self.assertEqual(waits, [20, 20, 8])             # 마지막 요청은 남은 시간만큼만 기다린다
        self._assert_left(items[3:], health, "not-read:time-limit")

    def test_403_or_429_stops_the_run_without_retry(self):
        for code in (403, 429):
            items = [item("Pending", NEWS + str(i)) for i in range(3)]
            with patch.object(ci.ema_document.requests, "get", return_value=response(code)) as get, \
                    patch.object(ci.ema_document.time, "sleep") as sleep:
                health = ci.enrich_new_ema_news(items)
            self.assertEqual(get.call_count, 1, code)
            self.assertEqual([c.args[0] for c in sleep.call_args_list],
                             [ema_document.BACKFILL_ARTICLE_DELAY_SECONDS])      # 재시도 대기가 없다
            self.assertEqual(health["reasons"][f"http-{code}"], 1)
            self._assert_left(items[1:], health, "not-read:blocked")

    def test_block_met_earlier_in_the_run_is_respected(self):
        blocked, news = item("Likely", NEWS + "a"), item("Pending", NEWS + "b")
        blocked.raw_payload["ema_document"] = {"status": "http-429"}
        with patch.object(ci.ema_document, "read_ema_fulltext", side_effect=read_ok) as read:
            health = ci.enrich_new_ema_news([blocked, news])
        read.assert_not_called()
        self._assert_left([news], health, "not-read:blocked")

    def test_health_shows_reason_and_count(self):
        import grm_health
        stats = ci.CollectionStats()
        stats.ema_news_body = {"targets": 5, "attempted": 3, "ok": 3,
                               "reasons": {"not-read:time-limit": 2}, "docs": ["d1", "d2"]}
        found = [f for f in warnings_of(grm_health, stats) if "ema-news-body-gap" in str(f)]
        self.assertEqual(len(found), 1)
        self.assertIn("not-read:time-limit 2건", str(found[0]))

    def test_failure_leaves_its_reason(self):
        news = item("Pending", NEWS + "a")
        with patch.object(ci.ema_document, "read_ema_fulltext",
                          return_value=ema_document.EmaDocument(NEWS + "a", "", "http-404")):
            ci.enrich_new_ema_news([news])
        self.assertEqual(news.raw_payload["ema_document"]["status"], "http-404")
        self.assertNotIn("article_excerpt", news.raw_payload)

    def test_runs_after_dedupe_and_before_storing(self):
        src = inspect.getsource(ci.main)
        self.assertLess(src.index("queue_only_keys ="), src.index("enrich_new_ema_news("))
        self.assertLess(src.index("enrich_new_ema_news("), src.index("insert_items("))


class EcaReason(unittest.TestCase):
    def _status(self, **get):
        fail: dict[str, str] = {}
        with patch.object(ci.requests, "get", **get):
            self.assertEqual(ci._fetch_eca_article_excerpt("https://e/x", fail), "")
        return fail["status"]

    def test_why_it_is_blank(self):
        self.assertEqual(self._status(return_value=response(404)), "http-404")
        self.assertEqual(self._status(return_value=response(403)), "http-403")
        self.assertEqual(self._status(return_value=response(200, "<div>x</div>")), "html-no-paragraph")
        self.assertEqual(self._status(side_effect=requests.Timeout("slow")), "fetch-fail:Timeout")

    def test_ema_transient_failure_stays_incomplete(self):
        def judge(status):
            return fc.judge("ema", {"source": SOURCE_EMA, "document_id": "e", "row_json": "{}",
                                    "raw_json": json.dumps({"ema_document": {"status": status}})})[0]
        for status in ("fetch-fail:Timeout", "http-403", "http-429", "http-503"):
            self.assertEqual(judge(status), fc.INCOMPLETE, status)
        for status in ("http-404", "http-410", "scan-no-text"):
            self.assertEqual(judge(status), fc.REASONED, status)

    def test_only_a_removed_page_is_confirmed(self):
        def judge(status):
            return fc.judge("eca", {"source": SOURCE_ECA, "document_id": "e", "row_json": "{}",
                                    "raw_json": json.dumps({"eca_article_status": status})})[0]
        self.assertEqual(judge("http-404"), fc.REASONED)
        for status in ("http-403", "http-500", "fetch-fail:Timeout", "html-no-paragraph", ""):
            self.assertEqual(judge(status), fc.INCOMPLETE, status)


class RecordAbsent(unittest.TestCase):
    def _run(self, source, status, *, apply=True, record=True, raw=None):
        write = Mock()
        readers = b.Readers(Mock(), Mock(), Mock(),
                            ema=lambda u: ema_document.EmaDocument(u, "", status), eca=lambda _u: ("", status))
        row = {"source": source, "document_id": "d", "official_url": PDF, "raw_json": json.dumps(raw or {"title": "t"}),
               "row_json": "{}"}
        got = b.backfill([row], readers, apply=apply, record_absent=record, write=write)
        return got[0]["status"], write

    def test_404_reason_is_written_without_touching_the_body(self):
        for source, key in ((SOURCE_EMA, "ema_document"), (SOURCE_ECA, "eca_article_status")):
            status, write = self._run(source, "http-404")
            self.assertEqual(status, "absent_recorded")
            saved = write.call_args.args[1]
            self.assertEqual(set(saved), {"title", key})

    def test_nothing_is_written_otherwise(self):
        for source in (SOURCE_EMA, SOURCE_ECA):
            for kw, want in (({"apply": False}, "would_record_absent"), ({"record": False}, "http-404")):
                status, write = self._run(source, "http-404", **kw)
                self.assertEqual(status, want)
                write.assert_not_called()
            for status in ("http-403", "http-500", "fetch-fail:Timeout"):
                got, write = self._run(source, status)
                self.assertEqual(got, status)
                write.assert_not_called()

    def test_second_run_does_not_write_again(self):
        status, write = self._run(SOURCE_ECA, "http-404", raw={"eca_article_status": "http-404"})
        self.assertEqual(status, "absent_recorded")
        write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
