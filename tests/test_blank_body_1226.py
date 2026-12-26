"""본문이 빈 채 저장되던 EMA 소식·ECA 기사(12-26 조사 30건)가 다시 생기지 않는지."""
from __future__ import annotations

import inspect
import json
import unittest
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
    return SimpleNamespace(qa_relevance=relevance, official_url=url, raw_payload={}, source=SOURCE_EMA)


def response(code: int, text: str = "") -> requests.Response:
    r = requests.Response()
    r.status_code, r._content, r.encoding = code, text.encode(), "utf-8"
    return r


def read_ok(url, **_k):
    return ema_document.EmaDocument(url, "body", ema_document.STATUS_HTML_OK, "html", 0, 4)


class EmaPending(unittest.TestCase):
    def test_new_pending_news_is_read_and_unrelated_is_not(self):
        news, other = item("Pending", NEWS + "a"), item("Unrelated", NEWS + "b")
        with patch.object(ci.ema_document, "read_ema_fulltext", side_effect=read_ok) as read:
            health = ci.enrich_new_ema_news([news, other])
        self.assertEqual(news.raw_payload["article_excerpt"], "body")
        self.assertEqual(other.raw_payload, {})
        self.assertEqual((read.call_count, health["ok"]), (1, 1))

    def test_already_tried_document_is_not_fetched_twice(self):
        done, failed = item("Pending", PDF), item("Pending", PDF)
        done.raw_payload["article_excerpt"] = "x"
        failed.raw_payload["ema_document"] = {"status": "http-404"}
        with patch.object(ci.ema_document, "read_ema_fulltext", side_effect=read_ok) as read:
            ci.enrich_new_ema_news([done, failed])
        read.assert_not_called()

    def test_cap_is_reported_and_leaves_no_reason(self):
        items = [item("Pending", NEWS + str(i)) for i in range(3)]
        with patch.object(ci, "EMA_ARTICLE_EXCERPT_CAP", 2), \
                patch.object(ci.ema_document, "read_ema_fulltext", side_effect=read_ok):
            health = ci.enrich_new_ema_news(items)
        self.assertEqual(health, {"attempted": 2, "ok": 2, "capped": 1})
        self.assertEqual(items[2].raw_payload, {})       # 까닭이 없으니 칸 대조가 결손으로 센다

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
