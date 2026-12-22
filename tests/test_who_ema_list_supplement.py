#!/usr/bin/env python3
"""수집 보충 — WHO PQ 뉴스 목록·EMA 공식 JSON 에서 RSS 밖 글을 RSS 와 같은 키·같은 제외 규칙으로 받는다. 네트워크는 목.

재현(12-22 실측): WHO PQ RSS 는 뉴스를 거의 싣지 않아 목록에만 있는 제품 PQ·API PQ 공지가 수집되지 않았고,
EMA 뉴스·지침 RSS 가 싣지 않은 글도 수집되지 않았다. 대조만 넣으면 같은 놓침이 매일 울린다.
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

START, END = date(2026, 12, 15), date(2026, 12, 22)
N = "https://extranet.who.int/prequal/news/"
RSS = f"""<rss><channel>
<item><title>In RSS</title><link>{N}in-rss</link><pubDate>Mon, 14 Dec 2026 10:00:00 +0100</pubDate></item>
</channel></rss>"""
ROWS = [
    {"title": "In RSS", "url": N + "in-rss", "date_iso": "2026-12-16", "blob": "In RSS body"},
    {"title": "Product X prequalified", "url": N + "product-x", "date_iso": "2026-12-16",
     "blob": "Product X prequalified finished pharmaceutical product"},
    {"title": "New IVD EUL listing", "url": N + "ivd", "date_iso": "2026-12-17", "blob": "New IVD EUL listing body"},
    {"title": "Too fresh", "url": N + "fresh", "date_iso": "2026-12-21", "blob": "Too fresh"},
    {"title": "Old", "url": N + "old", "date_iso": "2026-12-01", "blob": "Old"},
]


class WhoSupplementTest(unittest.TestCase):
    def _run(self, rows=ROWS, fail=False):
        recorded = []
        fetch = (lambda s: (_ for _ in ()).throw(RuntimeError("503"))) if fail else (lambda s: (list(rows), True))
        with patch.object(who, "http_get_xml", return_value=ET.fromstring(RSS)), \
                patch.object(who, "fetch_pq_news", side_effect=fetch), \
                patch.object(who._xl, "record", side_effect=lambda **k: recorded.append(k) or True):
            items, err = who._collect_pq_news(START, END)
        return items, err, recorded

    def test_adds_only_rss_absent_with_rss_key(self):
        items, err, recorded = self._run()
        self.assertIsNone(err)
        self.assertEqual([i.headline for i in items], ["Product X prequalified"])
        it = items[0]
        self.assertEqual(it.document_id, ci._stable_doc_id(ci.SOURCE_WHO, "Product X prequalified", N + "product-x",
                                                           "2026-12-16"))
        self.assertEqual(it.raw_payload["channel"], "pq_news_list")
        self.assertIn("finished pharmaceutical product", it.body)

    def test_ivd_rule_recorded_with_same_key(self):
        _, _, recorded = self._run()
        self.assertEqual([r["title"] for r in recorded], ["New IVD EUL listing"])
        self.assertEqual(recorded[0]["reason_code"], "out_of_scope_program")
        self.assertEqual(recorded[0]["document_id"],
                         ci._stable_doc_id(ci.SOURCE_WHO, "New IVD EUL listing", N + "ivd", "2026-12-17"))

    def test_failure_is_warning_not_core(self):
        items, err, _ = self._run(fail=True)
        self.assertEqual(items, [])
        self.assertIn("보충 실패", err)
        with patch.dict(os.environ, {"ENABLE_WHO_PQ_NEWS_SUPPLEMENT": "true"}), \
                patch.object(who, "_collect_rss", return_value=([], None)), \
                patch.object(who, "_collect_whopir", return_value=([], None)), \
                patch.object(who, "_collect_noc", return_value=([], None)), \
                patch.object(who, "_collect_pq_news", return_value=([], "WHO PQ 뉴스 목록 보충 실패: x")):
            _items, top_err = who.collect_who(START, END)
        # 보충 실패만으로 핵심 실패가 되지 않는다(항목이 없어 errors 는 남지만 core_failed 아님)
        self.assertIn("보충 실패", top_err or "")

    def test_flag_off_not_called(self):
        env = {k: v for k, v in os.environ.items() if k != "ENABLE_WHO_PQ_NEWS_SUPPLEMENT"}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(who, "_collect_rss", return_value=([], None)), \
                patch.object(who, "_collect_whopir", return_value=([], None)), \
                patch.object(who, "_collect_noc", return_value=([], None)), \
                patch.object(who, "_collect_pq_news") as pq:
            who.collect_who(START, END)
        pq.assert_not_called()


E = "https://www.ema.europa.eu"


class EmaSupplementTest(unittest.TestCase):
    NEWS = [{"title": "In RSS", "news_url": E + "/en/news/in-rss", "first_published_date": "16/12/2026"},
            {"title": "JSON only", "news_url": E + "/en/news/json-only", "first_published_date": "17/12/2026"},
            {"title": "Fresh", "news_url": E + "/en/news/fresh", "first_published_date": "21/12/2026"}]
    DOCS = [{"name": "GL only", "type": "scientific-guideline", "document_url": E + "/en/documents/x/gl_en.pdf",
             "first_published_date": "2026-12-16T10:00:00Z"}]

    def _run(self, rows):
        rss_item = ci.IntakeItem(source=ci.SOURCE_EMA, document_id="r", date_iso="2026-12-16", headline="In RSS",
                                 official_url=E + "/en/news/in-rss", type_or_class="EMA News", body="",
                                 api_query="", qa_relevance="Possible", osd_relevance="N/A",
                                 source_type=ci.SRC_TYPE_OFFICIAL_API, signal_tier="Tier 1", raw_payload={})
        with patch.object(sr, "_ema_json_rows", side_effect=rows), patch.object(sr, "_ema_rss_all_urls", return_value=set()):
            return ci.ema_json_supplement_items(START, END, [rss_item])

    def test_adds_json_only_with_reconcile_key(self):
        items = self._run([self.NEWS, self.DOCS])
        self.assertEqual(sorted(i.headline for i in items), ["GL only", "JSON only"])
        jo = next(i for i in items if i.headline == "JSON only")
        self.assertEqual(jo.document_id, ci._stable_doc_id(ci.SOURCE_EMA, "JSON only", E + "/en/news/json-only",
                                                           "2026-12-17"))
        self.assertEqual(jo.raw_payload["channel"], "ema_json")
        docs, _ = sr.ema_json_docs(self.NEWS, self.DOCS, set(), START, END)
        self.assertIn(jo.document_id, {d.document_id for d in docs}, "대조기와 같은 키여야 한다")

    def test_failure_returns_nothing(self):
        self.assertEqual(self._run(RuntimeError("503")), [])

    def test_collect_ema_rss_flag(self):
        with patch.dict(os.environ, {"ENABLE_EMA_JSON_SUPPLEMENT": "true"}), \
                patch.object(ci, "collect_rss_feed", return_value=([], None)), \
                patch.object(ci, "ema_json_supplement_items", return_value=["x"]) as sup:
            items, _ = ci.collect_ema_rss(START, END)
        sup.assert_called_once()
        self.assertEqual(items, ["x"])

    def test_intake_workflow_turns_them_on(self):
        wf = (ROOT / ".github" / "workflows" / "grm-intake.yml").read_text(encoding="utf-8")
        for flag in ("ENABLE_WHO_PQ_NEWS_SUPPLEMENT", "ENABLE_EMA_JSON_SUPPLEMENT"):
            self.assertIn(f"{flag}: ${{{{ vars.{flag} || 'true' }}}}", wf)


if __name__ == "__main__":
    unittest.main()
