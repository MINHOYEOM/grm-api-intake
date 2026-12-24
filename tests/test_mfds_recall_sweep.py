#!/usr/bin/env python3
"""식약처 회수 주간 전체 훑기(--only-missing + grm-mfds-recall-sweep.yml) — 네트워크는 전부 목.

① 수집기는 '이미 정본에 있는 document_id' 를 허가정보 조회(_to_item) 전에 건너뛴다. 매일 수집은 그대로.
② 백필 --only-missing 은 정본 목록(날짜 조건 없음)을 읽어 넘기고, 끝나면 원래 값으로 되돌린다.
   목록을 못 읽으면 전체를 다시 넘기지 않고 정지한다.
③ 옛 날짜로 새로 들어온 행이 이번 주 브리프 후보로 뜨지 않는다 — 적재 경로는 intake_queue 를 안 쓰고,
   영문 메일 창은 published_date 로도 자른다.
④ 워크플로 — 주 1회(수요일), 쓰기는 기본 꺼짐(변수/입력이 정확히 'true' 일 때만), KR 프록시.
"""
from __future__ import annotations

import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import collect_mfds_backfill as bf  # noqa: E402
import collect_mfds_recall as rc  # noqa: E402

WORKFLOW = ROOT / ".github" / "workflows" / "grm-mfds-recall-sweep.yml"


class _Pag:
    truncated = False

    def __init__(self, pages, total):
        self.pages, self.total_count = pages, total

    def __iter__(self):
        for p in self.pages:
            yield p, "https://apis.data.go.kr/masked"

    def health(self, label):
        return {}


def _raw(product, ymd, firm="업체", seq="200000001"):
    return {"PRDUCT": product, "ENTRPS": firm, "ITEM_SEQ": seq, "STD_CD": "",
            "RECALL_COMMAND_DATE": ymd, "RTRVL_RESN": "자진회수"}


class CollectorSkipsKnownTest(unittest.TestCase):
    def _collect(self, pages, known=frozenset()):
        enrich = mock.Mock()
        with mock.patch.object(rc, "datago_paginate", return_value=_Pag(pages, sum(map(len, pages)))), \
                mock.patch.object(rc, "enrich_raw_payload", enrich), \
                mock.patch.object(rc, "KNOWN_DOCUMENT_IDS", frozenset(known)):
            items, err = rc.collect_mfds_recall(date(2015, 1, 1), date(2026, 12, 23), "k")
        return items, err, enrich

    def test_known_ids_skip_before_item_lookup(self):
        old, new = _raw("아트라센정", "20251002", "한국유니온제약(주)"), _raw("아트라센정", "20251002", "부광유니파마(주)")
        items, err, enrich = self._collect([[old, new]], known={rc._document_id(old)})
        self.assertIsNone(err)
        self.assertEqual([i.document_id for i in items], [rc._document_id(new)])
        self.assertEqual(enrich.call_count, 1)                # 이미 있는 문서는 허가정보 조회도 안 한다
        self.assertEqual(rc.LAST_HEALTH["known_count"], 1)
        self.assertEqual(len(rc.LAST_SOURCE_ROWS), 2)         # 원천 전체 목록에는 그대로 남는다

    def test_daily_default_skips_nothing(self):
        self.assertEqual(rc.KNOWN_DOCUMENT_IDS, frozenset())
        items, _, _ = self._collect([[_raw("가", "20261210"), _raw("나", "20261211")]])
        self.assertEqual(len(items), 2)
        self.assertEqual(rc.LAST_HEALTH["known_count"], 0)


class _Resp:
    def __init__(self, rows, status=200):
        self.rows, self.status_code = rows, status

    def json(self):
        return self.rows


class LoadKnownIdsTest(unittest.TestCase):
    def test_get_only_no_date_filter_and_paginates(self):
        session = mock.MagicMock()
        session.get.side_effect = [_Resp([{"document_id": "recall-a"}, {"document_id": "recall-b"}]),
                                   _Resp([{"document_id": "recall-c"}])]
        ids = bf.load_known_document_ids("https://x.supabase.co", "k", "recall-", session=session, page=2)
        self.assertEqual(ids, {"recall-a", "recall-b", "recall-c"})
        params = dict(session.get.call_args_list[0].kwargs["params"])
        self.assertEqual((params["source"], params["document_id"]), ("eq.MFDS", "like.recall-*"))
        self.assertNotIn("published_date", params)
        self.assertEqual(dict(session.get.call_args_list[1].kwargs["params"])["offset"], "2")
        self.assertFalse(session.post.called or session.patch.called or session.delete.called)

    def test_http_error_and_truncation_raise(self):
        session = mock.MagicMock()
        session.get.return_value = _Resp([], status=503)
        with self.assertRaises(bf.KnownIdsError):
            bf.load_known_document_ids("https://x", "k", "recall-", session=session)
        session.get.return_value = _Resp([{"document_id": "recall-a"}])
        with self.assertRaises(bf.KnownIdsError):
            bf.load_known_document_ids("https://x", "k", "recall-", session=session, page=1, max_pages=3)


class BackfillOnlyMissingTest(unittest.TestCase):
    def _run(self, **kw):
        base = dict(source="recall", start=date(2015, 1, 1), end=date(2026, 12, 23), dry_run=True,
                    base_url="https://x", service_key="k", datago_key="dk", collected_at="2026-12-23T00:00:00Z",
                    only_missing=True)
        base.update(kw)
        return bf.run(**base)

    def test_passes_known_ids_to_collector_and_restores(self):
        seen = []

        def collector(s, e, k):
            seen.append(rc.KNOWN_DOCUMENT_IDS)
            rc.LAST_HEALTH = {**rc.LAST_HEALTH, "known_count": 7}
            return [], None
        loader = mock.Mock(return_value={"recall-a", "recall-b"})
        report, code = self._run(collector=collector, known_loader=loader)
        self.assertEqual(code, 0)
        loader.assert_called_once_with("https://x", "k", "recall-")
        self.assertEqual(seen, [frozenset({"recall-a", "recall-b"})])
        self.assertEqual(rc.KNOWN_DOCUMENT_IDS, frozenset())
        self.assertEqual((report.only_missing, report.known_ids, report.known_skipped), (True, 2, 7))

    def test_loader_failure_stops_before_collect(self):
        collector = mock.Mock(return_value=([], None))
        loader = mock.Mock(side_effect=bf.KnownIdsError("정본 document_id 조회 HTTP 500"))
        report, code = self._run(collector=collector, known_loader=loader)
        self.assertEqual(code, 2)
        self.assertFalse(collector.called)
        self.assertTrue(any(e.startswith("known_ids_failed:") for e in report.errors))

    def test_unsupported_source_refused(self):
        collector = mock.Mock(return_value=([], None))
        report, code = self._run(source="admin-action", collector=collector, known_loader=mock.Mock())
        self.assertEqual(code, 2)
        self.assertFalse(collector.called)

    def test_without_flag_does_not_load(self):
        loader = mock.Mock()
        self._run(only_missing=False, collector=mock.Mock(return_value=([], None)), known_loader=loader)
        self.assertFalse(loader.called)

    def test_dry_run_only_missing_still_needs_store_credentials(self):
        with mock.patch.dict("os.environ", {"SUPABASE_URL": "", "SUPABASE_SERVICE_ROLE_KEY": ""}), \
                mock.patch.object(bf, "run") as run:
            code = bf.main(["--source", "recall", "--from-date", "2015-01-01", "--dry-run", "--only-missing"])
        self.assertEqual(code, 2)
        self.assertFalse(run.called)     # 정본 목록 없이 원천 조회로 넘어가지 않는다


class NotABriefCandidateTest(unittest.TestCase):
    """옛 날짜로 새로 들어온 행이 이번 주 브리프 후보로 뜨지 않는다."""

    def test_write_path_never_touches_the_brief_queue(self):
        for name in ("collect_mfds_backfill.py", "findings_supabase_append.py"):
            src = (ROOT / name).read_text(encoding="utf-8")
            for word in ("intake_queue", "grm_queue", "enqueue", "intake_handoffs"):
                self.assertNotIn(word, src, f"{name} 가 {word} 를 쓴다 — 주간 훑기 적재가 브리프 후보가 된다")

    def test_en_newsletter_window_also_cuts_by_published_date(self):
        import newsletter_en
        w = newsletter_en.window_for("2026-12-28")
        self.assertGreaterEqual(w["published_from"], "2026-11-01")   # 옛 날짜(예: 2025-10-02) 행은 '새 기록' 아님


class WorkflowTest(unittest.TestCase):
    TEXT = WORKFLOW.read_text(encoding="utf-8")

    def test_weekly_wednesday_outside_collection_and_freeze(self):
        crons = re.findall(r"cron:\s*'([^']+)'", self.TEXT)
        self.assertEqual(crons, ["7 5 * * 3"])   # 수 05:07 UTC = 14:07 KST

    def test_writes_off_by_default(self):
        self.assertIn('[ "$GRM_APPLY_VAR" = "true" ]', self.TEXT)
        self.assertIn('[ "$GRM_APPLY_INPUT" = "true" ]', self.TEXT)
        self.assertIn('if [ "$apply" != "true" ]; then ARGS+=(--dry-run); fi', self.TEXT)
        self.assertRegex(self.TEXT, r"apply:\n\s+description:[^\n]*\n\s+type: boolean\n\s+default: false")

    def test_runs_only_missing_through_kr_proxy_and_serializes_with_backfill(self):
        self.assertIn("--only-missing", self.TEXT)
        self.assertIn("--source recall", self.TEXT)
        self.assertIn("MFDS_HTTP_PROXY: ${{ secrets.MFDS_HTTP_PROXY }}", self.TEXT)
        self.assertIn("group: mfds-backfill", self.TEXT)
        self.assertNotIn("ENABLE_MFDS_URL_VERIFY", self.TEXT)


if __name__ == "__main__":
    unittest.main()
