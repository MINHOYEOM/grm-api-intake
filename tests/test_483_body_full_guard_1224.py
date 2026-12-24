"""[12-24] 483 전문 소급 — 문서 하나가 실행 전체를 멈추지 못하게 하는 시간·메모리 상한과 중간 보고서."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest

import backfill_483_body_full as bb
import raw_versioning as rv


def worker_ok(conn, raw, doc, mem_mb, budget_left=-1):
    conn.send(("ok", "FULL TEXT " + doc, "ok", 3))
    conn.close()


def worker_sleep(conn, raw, doc, mem_mb, budget_left=-1):
    time.sleep(60)


def worker_die(conn, raw, doc, mem_mb, budget_left=-1):
    os._exit(9)


def worker_memory(conn, raw, doc, mem_mb, budget_left=-1):
    conn.send(("memory", "", bb.DOC_MEMORY_STATUS, 0))
    conn.close()


def _row(doc):
    raw = {"media_id": "1", "firm": "Acme", "fda_483_observations": [{"number": "1"}], "fda483_excerpt": "x"}
    text, sha = rv.canonical_raw(raw)
    return {"raw_signal_id": f"rid-{doc}", "document_id": doc, "published_date": "2026-10-20",
            "raw_json": text, "row_json": "{}", "raw_sha256": sha}


class GuardedBodyTest(unittest.TestCase):
    def test_normal_document_returns_text_and_status(self):
        self.assertEqual(bb.guarded_pdf_body({}, "fda483-1", timeout_s=60, worker=worker_ok), ("FULL TEXT fda483-1", "ok"))

    def test_over_time_limit_is_skipped_without_text(self):
        t0 = time.time()
        self.assertEqual(bb.guarded_pdf_body({}, "fda483-1", timeout_s=3, worker=worker_sleep), ("", bb.DOC_TIMEOUT_STATUS))
        self.assertLess(time.time() - t0, 30)

    def test_killed_worker_is_reported_as_crash(self):
        body, status = bb.guarded_pdf_body({}, "fda483-1", timeout_s=30, worker=worker_die)
        self.assertEqual(body, "")
        self.assertTrue(status.startswith(bb.DOC_CRASH_STATUS), status)

    def test_memory_error_is_reported(self):
        self.assertEqual(bb.guarded_pdf_body({}, "fda483-1", timeout_s=30, worker=worker_memory),
                         ("", bb.DOC_MEMORY_STATUS))


class RunSkipsOneDocumentTest(unittest.TestCase):
    def test_skipped_document_does_not_stop_the_rest_and_saves_nothing_for_it(self):
        rows = [_row("fda483-1"), _row("fda483-2"), _row("fda483-3")]
        saved: list[str] = []
        seen: list[dict] = []

        def pdf(raw, doc):
            return ("", bb.DOC_TIMEOUT_STATUS) if doc == "fda483-2" else ("BODY " + doc, "ok")

        def applier(**kw):
            saved.append(kw["raw_signal_id"])
            return {"status": "applied"}

        rep = bb.run(rows, set(), apply=True, probe_pdf=False, since="2016-01-01", pdf_body=pdf, applier=applier,
                     sleeper=lambda _s: None, progress=lambda r: seen.append(
                         {"cur": r.in_progress, "rows": len(r.rows)}), doc_timeout_s=600)
        self.assertEqual(saved, ["rid-fda483-1", "rid-fda483-3"])
        self.assertEqual(rep.skipped_docs, [{"document_id": "fda483-2", "reason": bb.DOC_TIMEOUT_STATUS}])
        self.assertEqual(rep.pdf_failed, 1)
        self.assertEqual(rep.in_progress, "")
        # 시작 때마다 '지금 읽는 문서' 가 남고, 앞 문서 결과가 쌓인 채로 이어진다
        self.assertEqual([x["cur"] for x in seen], ["fda483-1", "fda483-2", "fda483-3", ""])
        self.assertEqual([x["rows"] for x in seen], [0, 1, 2, 3])

    def test_third_skip_defers_the_rest_to_next_run(self):
        rows = [_row(f"fda483-{i}") for i in range(1, 7)]
        asked: list[str] = []

        def pdf(raw, doc):
            asked.append(doc)
            return "", bb.DOC_TIMEOUT_STATUS

        rep = bb.run(rows, set(), apply=True, probe_pdf=False, since="2016-01-01", pdf_body=pdf,
                     applier=lambda **kw: {"status": "applied"}, sleeper=lambda _s: None, max_doc_skips=3)
        self.assertEqual(len(asked), 3)
        self.assertEqual((len(rep.skipped_docs), rep.aborted_remaining), (3, 3))

    def test_main_writes_report_before_each_document(self):
        written: list[str] = []
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.json")

            def progress(r):
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"in_progress": r.in_progress, "rows": r.rows}, fh)
                written.append(json.load(open(path, encoding="utf-8"))["in_progress"])

            bb.run([_row("fda483-1")], set(), apply=False, probe_pdf=True, since="2016-01-01",
                   pdf_body=lambda raw, doc: ("", "no-observations"), applier=None, sleeper=lambda _s: None,
                   progress=progress)
        self.assertEqual(written, ["fda483-1", ""])


if __name__ == "__main__":
    unittest.main()
