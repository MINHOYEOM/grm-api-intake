#!/usr/bin/env python3
"""intake_backfill — 대기열에 넣지 않음·이미 있는 문서 건너뜀·미리보기 기본·알림 창 밖·수집기 판정 그대로."""
from __future__ import annotations

import ast
import json
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import intake_backfill as ib  # noqa: E402
import intake_exclusion  # noqa: E402

TODAY = date(2026, 12, 24)


def _item(doc: str, d: str = "2026-07-08", source: str = "Health Canada") -> SimpleNamespace:
    return SimpleNamespace(source=source, document_id=doc, date_iso=d, headline=f"T {doc}",
                           signal_tier="Tier 3", qa_relevance="Likely")


class PlanTest(unittest.TestCase):
    def test_statuses(self) -> None:
        items = [_item("hc-1"), _item("hc-2")]
        existing = {ib.raw_signal_id_for("Health Canada", "hc-2")}
        rows, ok = ib.plan(["hc-1", "hc-2", "hc-3"], items, {"hc-3": "excluded_category"}, existing,
                           today=TODAY, allow_recent=False)
        self.assertTrue(ok)
        self.assertEqual([r["status"] for r in rows], ["would_insert", "exists", "excluded"])
        self.assertEqual(rows[2]["reason"], "excluded_category")

    def test_unexplained_missing_blocks_apply(self) -> None:
        rows, ok = ib.plan(["hc-9"], [], {}, set(), today=TODAY, allow_recent=False)
        self.assertFalse(ok)
        self.assertEqual(rows[0]["status"], "not_found")

    def test_recent_item_blocks_unless_allowed(self) -> None:
        recent = (TODAY - timedelta(days=5)).isoformat()
        rows, ok = ib.plan(["hc-1"], [_item("hc-1", recent)], {}, set(), today=TODAY, allow_recent=False)
        self.assertFalse(ok)
        self.assertEqual(rows[0]["status"], "too_recent")
        _, ok = ib.plan(["hc-1"], [_item("hc-1", recent)], {}, set(), today=TODAY, allow_recent=True)
        self.assertTrue(ok)

    def test_raw_signal_id_matches_queue_formula(self) -> None:
        import grm_queue
        self.assertEqual(ib.raw_signal_id_for("WHO", "abc"), grm_queue.raw_signal_id_for("WHO", "abc"))


class MfdsLawTest(unittest.TestCase):
    """행정규칙·법령 번호는 매일 수집의 법령 수집기로 읽고, 표에 시행일·본문·별표 수를 낸다."""

    def _law(self, doc: str) -> SimpleNamespace:
        it = _item(doc, "2026-10-30", source="MFDS")
        it.raw_payload = {"시행일자": "20261101", "law_go_kr_body_excerpt": "본문", "mfds_attachments": [{}, {}]}
        return it

    def test_named_law_ids_use_the_law_collector(self) -> None:
        found = [self._law("law-1"), self._law("admrul-2"), self._law("law-9")]
        with mock.patch.object(ib, "_read_mfds_law", return_value=(found, {"law-3": "relevance_pending"})), \
                mock.patch.object(ib, "_fill_bodies"), mock.patch.object(ib, "_read_mfds_boards") as boards:
            items, reasons = ib.read_mfds({"law-1", "admrul-2", "law-3"}, TODAY, TODAY)
        self.assertEqual([i.document_id for i in items], ["law-1", "admrul-2"])
        self.assertEqual(reasons, {"law-3": "relevance_pending"})
        boards.assert_not_called()
        row = ib.plan(["law-1"], items, {}, set(), today=TODAY, allow_recent=False)[0][0]
        self.assertEqual((row["effective_date"], row["body_chars"], row["annexes"]), ("20261101", 2, 2))

    def test_scan_lists_only_missing_and_never_writes(self) -> None:
        found = [self._law("law-1"), self._law("law-2")]
        have = {ib.raw_signal_id_for("MFDS", "law-1")}
        with mock.patch.object(ib, "_read_mfds_law", return_value=(found, {})), mock.patch.object(ib, "_fill_bodies"), \
                mock.patch.object(ib.fsa, "existing_raw_signal_ids", return_value=have), \
                mock.patch.object(ib, "apply_rows") as write, mock.patch("builtins.print") as out:
            self.assertEqual(ib.scan_law("https://x", "k", TODAY, TODAY), 0)
        data = json.loads(out.call_args[0][0])
        self.assertEqual([r["document_id"] for r in data["rows"]], ["law-2"])
        write.assert_not_called()

    def test_scan_refuses_apply(self) -> None:
        with self.assertRaises(SystemExit):
            ib.main(["--source", "mfds", "--since", "2026-07-01", "--until", "2026-10-03", "--apply"])


class NoQueueTest(unittest.TestCase):
    """브리프 후보는 intake_queue 에서만 나온다 — 백필 도구는 대기열에 닿지 않는다."""

    def test_module_never_imports_queue(self) -> None:
        tree = ast.parse((ROOT / "intake_backfill.py").read_text(encoding="utf-8"))
        names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                 for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertNotIn("grm_queue", names)
        self.assertNotIn("intake_queue", (ROOT / "intake_backfill.py").read_text(encoding="utf-8")
                         .split('"""', 2)[2])   # 문서 설명 밖 코드에 대기열 표 이름이 없다

    def test_apply_writes_only_through_append(self) -> None:
        import grm_queue
        calls = []

        def fake_append(base, key, item, *, collected_at=""):
            calls.append(item.document_id)
            return SimpleNamespace(status="inserted", raw_signal_status="inserted", findings_inserted=0)

        with mock.patch.dict(ib.READERS, {"hc": lambda ids, s, e: ([_item("hc-1")], {})}), \
             mock.patch.object(ib, "resolve_supabase_service_credentials",
                               return_value=("https://x.supabase.co", "k")), \
             mock.patch.object(ib.fsa, "existing_raw_signal_ids", return_value=set()), \
             mock.patch.object(ib.fsa, "append_intake_item_with_findings_to_supabase", side_effect=fake_append), \
             mock.patch.object(grm_queue, "enqueue_items", side_effect=AssertionError("대기열")), \
             mock.patch.object(grm_queue, "run_shadow", side_effect=AssertionError("대기열")), \
             mock.patch("sys.stdout"):
            self.assertEqual(ib.main(["--source", "hc", "--ids", "hc-1", "--apply"]), 0)
        self.assertEqual(calls, ["hc-1"])


class PreviewAndSkipTest(unittest.TestCase):
    def _run(self, argv, existing):
        out = []
        with mock.patch.dict(ib.READERS, {"hc": lambda ids, s, e: ([_item("hc-1"), _item("hc-2")], {})}), \
             mock.patch.object(ib, "resolve_supabase_service_credentials",
                               return_value=("https://x.supabase.co", "k")), \
             mock.patch.object(ib.fsa, "existing_raw_signal_ids", return_value=existing), \
             mock.patch.object(ib.fsa, "append_intake_item_with_findings_to_supabase",
                               return_value=SimpleNamespace(status="inserted", raw_signal_status="inserted",
                                                            findings_inserted=0)) as app, \
             mock.patch("builtins.print", side_effect=lambda s, **k: out.append(s)):
            code = ib.main(argv)
        return code, app, json.loads(out[-1])

    def test_preview_is_default_and_writes_nothing(self) -> None:
        code, app, res = self._run(["--source", "hc", "--ids", "hc-1,hc-2"], set())
        self.assertEqual(code, 0)
        app.assert_not_called()
        self.assertEqual(res["mode"], "preview")

    def test_existing_documents_are_skipped(self) -> None:
        existing = {ib.raw_signal_id_for("Health Canada", "hc-2")}
        code, app, res = self._run(["--source", "hc", "--ids", "hc-1,hc-2", "--apply"], existing)
        self.assertEqual(code, 0)
        self.assertEqual([c.args[2].document_id for c in app.call_args_list], ["hc-1"])
        self.assertEqual({r["document_id"]: r["status"] for r in res["rows"]}["hc-2"], "exists")

    def test_apply_stops_when_any_document_is_unexplained(self) -> None:
        # hc-1·hc-2 는 넣을 수 있지만 hc-9 는 수집기 목록에도 제외 사유에도 없다 → 하나도 쓰지 않는다
        code, app, res = self._run(["--source", "hc", "--ids", "hc-1,hc-2,hc-9", "--apply"], set())
        self.assertEqual(code, 1)
        app.assert_not_called()
        self.assertEqual(res["mode"], "preview")

    def test_lookup_failure_writes_nothing(self) -> None:
        code, app, res = self._run(["--source", "hc", "--ids", "hc-1", "--apply"], None)
        self.assertEqual(code, 2)
        app.assert_not_called()

    def test_reader_failure_is_not_zero(self) -> None:
        def boom(ids, s, e):
            raise RuntimeError("403")
        out = []
        with mock.patch.dict(ib.READERS, {"who": boom}), \
             mock.patch.object(ib, "resolve_supabase_service_credentials",
                               return_value=("https://x.supabase.co", "k")), \
             mock.patch("builtins.print", side_effect=lambda s, **k: out.append(s)):
            self.assertEqual(ib.main(["--source", "who", "--ids", "a"]), 2)
        self.assertIn("원천 읽기 실패", out[-1])

    def test_partial_append_counts_as_failure(self) -> None:
        rows, _ = ib.plan(["hc-1"], [_item("hc-1")], {}, set(), today=TODAY, allow_recent=False)
        ok = ib.apply_rows(rows, base="b", key="k", collected_at="t", append=lambda *a, **k: SimpleNamespace(
            status="partial", raw_signal_status="inserted", findings_inserted=1))
        self.assertFalse(ok)
        self.assertEqual(rows[0]["status"], "partial")


class WatchlistWindowTest(unittest.TestCase):
    """구독 알림(관심 업체 메일)은 게시 21일 이내만 — 백필한 옛 글은 오늘 적재돼도 알림에 안 걸린다."""

    def test_guard_matches_watchlist_window(self) -> None:
        import watchlist_notify_service as wl
        self.assertEqual(ib.RECENT_GUARD_DAYS, wl.PUBLISHED_WINDOW_DAYS)

    def test_backfilled_finding_is_filtered_out(self) -> None:
        import watchlist_notify_service as wl
        now = datetime(2026, 12, 24, 3, tzinfo=timezone.utc)
        w = wl.time_window_params(now)
        finding = {"finding_id": "f1", "firm_key": "k", "published_date": "2026-07-08",
                   "ingested_at": "2026-12-24T03:00:00Z", "scope_status": "in_scope"}
        self.assertEqual(wl.filter_candidate_findings([finding], ingested_since=w["ingested_since"],
                                                      published_since=w["published_since"]), [])


class CollectorReuseTest(unittest.TestCase):
    def test_exclusion_capture_restores_ledger(self) -> None:
        original = intake_exclusion.record
        with ib.captured_exclusions() as seen:
            intake_exclusion.record(document_id="x", reason_code="out_of_scope_program")
        self.assertEqual(seen, {"x": "out_of_scope_program"})
        self.assertIs(intake_exclusion.record, original)

    def test_who_reader_uses_collector_and_keeps_reasons(self) -> None:
        import collect_who

        def fake(start, end):
            intake_exclusion.record(document_id="b", reason_code="out_of_scope_program")
            return [_item("a", source="WHO"), _item("z", source="WHO")], None

        with mock.patch.object(collect_who, "_collect_pq_news", side_effect=fake):
            items, reasons = ib.read_who({"a", "b"}, date(2026, 5, 15), TODAY)
        self.assertEqual([i.document_id for i in items], ["a"])
        self.assertEqual(reasons, {"b": "out_of_scope_program"})

    def test_hc_reader_uses_scope_and_to_item(self) -> None:
        import collect_hc
        feed = [{"NID": "1", "Title": "t", "Organization": "x"},
                {"NID": "2", "Title": "t", "Organization": "y"},
                {"NID": "3", "Title": "t"}]
        with mock.patch("grm_common.http_get_json", return_value=feed), \
             mock.patch.object(collect_hc, "_record_in_scope", side_effect=lambda r: r["NID"] != "2"), \
             mock.patch.object(collect_hc, "_to_item",
                               side_effect=lambda r, s, e, detail_fetcher=None: _item(f"hc-{r['NID']}")) as to:
            items, reasons = ib.read_hc({"hc-1", "hc-2"}, date(2026, 4, 1), TODAY)
        self.assertEqual([i.document_id for i in items], ["hc-1"])
        self.assertEqual(reasons, {"hc-2": "out_of_scope_org"})
        self.assertEqual(to.call_count, 1)        # 지정 안 한 NID 3 은 상세 보강도 하지 않는다



class MfdsReaderTest(unittest.TestCase):
    """식약처: 공식 게시판 목록 + 매일 RSS 수집과 같은 게이트·_build_item."""

    def _docs(self):
        from source_reconcile import SourceDoc
        u = "https://www.mfds.go.kr/brd/m_211/view.do?seq="
        return [
            SourceDoc(document_id="data0005-14975", url=u + "14975", published="2026-06-29",
                      title="「대한민국약전」 전부개정고시 (제2026-44호, 2026.6.29.)"),
            SourceDoc(document_id="data0005-14979", url=u + "14979", published="2026-07-08",
                      title="「유전자변형식품등의 표시기준」 고시 전문"),
            SourceDoc(document_id="data0005-14981", url=u + "14981", published="2026-07-21",
                      title="「의약품 병용금기 성분 등의 지정에 관한 규정」 고시 전문(제2026-52호)"),
            SourceDoc(document_id="data0005-99999", url=u + "99999", published="2026-07-22",
                      title="지정하지 않은 글"),
        ]

    def _read(self, ids, docs=None, partial=False):
        import source_reconcile as sr
        with mock.patch.object(sr, "mfds_board_list_docs",
                               return_value=(docs if docs is not None else self._docs(), partial, ["n"], 0)) as f, \
                mock.patch("mfds_attachment.enrich_items") as self.enrich:
            out = ib.read_mfds(set(ids), date(2026, 6, 1), TODAY)
        return out, f

    def test_gate_and_build_item(self) -> None:
        import collect_mfds as m
        (items, reasons), f = self._read(["data0005-14979", "data0005-14981"])
        self.assertEqual(f.call_args.args[0], ["data0005"])          # 지정한 글의 보드만 읽는다
        self.assertEqual(reasons, {"data0005-14979": "relevance_pending"})
        self.assertEqual([i.document_id for i in items], ["data0005-14981"])
        self.enrich.assert_called_once_with(items)                  # 받은 글은 본문까지 채운다
        it = items[0]
        self.assertEqual((it.source, it.type_or_class, it.body), (m.SOURCE_MFDS, m.TYPE_NOTICE_FINAL, ""))
        self.assertEqual(it.raw_payload["format"], "board_list")
        self.assertEqual(it.qa_relevance, m._mfds_relevance(it.headline, ""))
        self.assertEqual(it.signal_tier, m._mfds_tier(m.TYPE_NOTICE_FINAL, it.qa_relevance, it.headline, ""))

    def test_same_verdict_as_daily_rss_gate(self) -> None:
        """같은 제목을 RSS 수집 경로(_collect_rss_feed)에 넣은 결과와 들어오는 글·등급이 같다."""
        import xml.etree.ElementTree as ET
        import collect_mfds as m
        docs = self._docs()[:3]
        rss = "<rss><channel>" + "".join(
            f"<item><title>{d.title}</title><link>{d.url}</link>"
            f"<pubDate>{datetime.fromisoformat(d.published).strftime('%a, %d %b %Y 09:00:00 +0900')}</pubDate>"
            f"<description></description></item>" for d in docs) + "</channel></rss>"
        with mock.patch.object(m, "http_get_xml", return_value=ET.fromstring(rss)):
            daily = m._collect_rss_feed(m.TYPE_NOTICE_FINAL, "data0005", date(2026, 6, 1), TODAY)
        (items, _), _f = self._read([d.document_id for d in docs], docs=docs)
        self.assertEqual(sorted((i.document_id, i.qa_relevance, i.signal_tier) for i in items),
                         sorted((i.document_id, i.qa_relevance, i.signal_tier) for i in daily))

    def test_partial_list_with_missing_ids_is_unconfirmed(self) -> None:
        with self.assertRaises(RuntimeError):
            self._read(["data0005-14981", "data0005-11111"], partial=True)

    def test_partial_list_is_fine_when_every_id_was_found(self) -> None:
        (items, _), _f = self._read(["data0005-14981"], partial=True)
        self.assertEqual(len(items), 1)

    def test_unknown_board_is_refused(self) -> None:
        with self.assertRaises(RuntimeError):
            self._read(["m_999-1"])



class ApprovedLists20261224Test(unittest.TestCase):
    """대표 승인용으로 고정한 목록 — 건수·중복 없음·문서번호 형식·21일 창 밖(이 날짜 기준)."""
    DIR = ROOT / "docs/specs/backfill_2026-12-24"
    EXPECT = {"hc": 5, "who": 58, "ema": 31, "mfds": 23}

    def _ids(self, name):
        return [s.strip() for s in (self.DIR / f"{name}.txt").read_text(encoding="utf-8").splitlines() if s.strip()]

    def test_counts_and_no_duplicates(self) -> None:
        for name, n in self.EXPECT.items():
            ids = self._ids(name)
            self.assertEqual(len(ids), n, msg=name)
            self.assertEqual(len(set(ids)), n, msg=name)

    def test_id_shapes(self) -> None:
        import re
        self.assertTrue(all(re.fullmatch(r"hc-\d+", i) for i in self._ids("hc")))
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{12}", i) for i in self._ids("who") + self._ids("ema")))
        self.assertTrue(all(re.fullmatch(r"(data00(05|08|09|10|11|13))-\d+", i) for i in self._ids("mfds")))

    def test_excluded_items_are_not_listed(self) -> None:
        self.assertNotIn("hc-73357", self._ids("hc"))       # 수집기가 '옛 공지 정정'으로 제외
        self.assertNotIn("hc-82041", self._ids("hc"))       # 상시 안내 — 승인 목록에서 뺌
        self.assertNotIn("data0008-15174", self._ids("mfds"))  # 두 보드 같은 약전 글은 data0005-14975 하나만


if __name__ == "__main__":
    unittest.main()
