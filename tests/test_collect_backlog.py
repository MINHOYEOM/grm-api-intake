"""수집 완전성 N4-2 — 상한 이월 대기열(collect_backlog.py + 자동 메움·칸 대조·일보 연결).

합격 조건(설계서 N4 수용 기준): 상한을 일부러 작게 둔 실행에서 상한 밖 문서가 대기열에 들어가고,
비우기(자동 메움) 뒤 DB 에 모두 있으며, 버려진 문서가 0 이다. 대기열은 증거가 있어야만 닫힌다.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import collect_backlog as cb
import completeness_daily as daily
import completeness_refill as cr
import field_contract as fc
from grm_common import SOURCE_FDA_483, cap_health

RUN = date(2026, 11, 29)
NOW = datetime(2026, 11, 29, 11, 30, tzinfo=cr.KST)      # 483 요청 시간(KST 화~일 10~21시) 안
PHARMA = "Finished Pharmaceutical Manufacturer"


class FakeStore:
    """collect_backlog 표와 두 함수(migration 173)를 흉내 낸다 — 열림/닫힘·재열림·attempts."""

    def __init__(self):
        self.rows: dict[tuple[str, str], dict] = {}

    def record(self, rows):
        for r in rows:
            k = (r["source"], r["item_key"])
            cur = self.rows.get(k)
            if cur is None or cur["resolved_on"]:
                self.rows[k] = {**r, "first_seen": r["seen_on"], "last_seen": r["seen_on"], "attempts": 1,
                                "resolved_on": None, "resolved_by": None}
            else:
                if r["seen_on"] > cur["last_seen"]:
                    cur["attempts"] += 1
                cur["last_seen"] = max(cur["last_seen"], r["seen_on"])

    def resolve(self, keys):
        for k in keys:
            cur = self.rows.get((k["source"], k["item_key"]))
            if cur and not cur["resolved_on"]:
                cur["resolved_on"] = k.get("resolved_on") or "today"
                cur["resolved_by"] = k["resolved_by"]

    def open(self, sources=None):
        return [dict(r) for r in self.rows.values()
                if not r["resolved_on"] and (not sources or r["source"] in sources)]


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakeSession:
    """PostgREST 흉내(get = 열린 행 읽기, post rpc = 기록·닫기)."""

    def __init__(self, store: FakeStore, fail: bool = False):
        self.store, self.fail, self.calls = store, fail, []

    def get(self, url, *, params, headers, timeout):
        self.calls.append(("get", url))
        if self.fail:
            return _Resp(503, {})
        srcs = None
        if params.get("source", "").startswith("in.("):
            srcs = set(params["source"][4:-1].split(","))
        rows = self.store.open(srcs)
        off = int(params.get("offset") or 0)
        return _Resp(200, rows[off:off + int(params["limit"])])

    def post(self, url, *, json, headers, timeout):
        self.calls.append(("post", url))
        if self.fail:
            return _Resp(503, {})
        if url.endswith("collect_backlog_record"):
            self.store.record(json["p_rows"])
        elif url.endswith("collect_backlog_resolve"):
            self.store.resolve(json["p_keys"])
        return _Resp(200, 1)


ENV = {"ENABLE_COLLECT_BACKLOG": "true", "SUPABASE_URL": "https://x.supabase.co",
       "SUPABASE_SERVICE_ROLE_KEY": "k"}


def cap483(n_over: int) -> dict:
    ids = [f"fda483-{i}" for i in range(n_over)]
    return {**cap_health("FDA 483 PDF", 10, 5, cap_hit=True), "window": ["2026-10-30", "2026-11-29"],
            "overflow_ids": ids, "overflow_urls": {i: f"https://fda.gov/{i}.pdf" for i in ids}}


def capwin(label, hit, start="2026-10-30", end="2026-11-29"):
    return {**cap_health(label, 3000, 2000, cap_hit=hit), "window": [start, end]}


def r483(doc, body="FULL"):
    raw = {"establishment_type": PHARMA, "fda483_inspectors": ["A. Kim"],
           "fda_483_observations": [{"number": "1", "deficiency": "x", "detail": "y"}]}
    if body:
        raw["fda483_body_full"] = body
    return {"source": SOURCE_FDA_483, "document_id": doc, "raw_signal_id": f"rs-{doc}", "source_kind": "483",
            "official_url": "", "raw_json": json.dumps(raw), "row_json": "{}"}


class EntriesTest(unittest.TestCase):
    def test_uncapped_makes_nothing(self):
        self.assertEqual(cb.entries_from_caps({"식약처 회수": capwin("식약처 회수", False)}, RUN), [])

    def test_doc_overflow_one_row_per_document(self):
        es = cb.entries_from_caps({"FDA 483 PDF": cap483(3)}, RUN)
        self.assertEqual([(e.source, e.item_key, e.kind) for e in es],
                         [("fda483", f"fda483-{i}", "doc") for i in range(3)])
        self.assertEqual(es[0].official_url, "https://fda.gov/fda483-0.pdf")

    def test_paginated_cap_carries_the_window(self):
        [e] = cb.entries_from_caps({"식약처 행정처분": capwin("식약처 행정처분", True)}, RUN)
        self.assertEqual((e.source, e.kind, e.item_key), ("mfds_admin", "window", "window:2026-10-30..2026-11-29"))

    def test_unknown_label_and_missing_window_are_not_dropped(self):
        [e] = cb.entries_from_caps({"새 상한 X": cap_health("새 상한 X", None, 9, cap_hit=True)}, RUN)
        self.assertTrue(e.source.startswith("cap"))
        self.assertRegex(e.source, r"^[a-z0-9_]{2,40}$")
        self.assertEqual(e.item_key, "window:2026-11-29..2026-11-29")


class CoveredTest(unittest.TestCase):
    OPEN = [{"source": "mfds_recall", "item_key": "window:2026-11-01..2026-11-20", "kind": "window",
             "window_start": "2026-11-01", "window_end": "2026-11-20"},
            {"source": "ema_excerpt", "item_key": "window:2026-11-22..2026-11-29", "kind": "window",
             "window_start": "2026-11-22", "window_end": "2026-11-29"}]

    def test_uncapped_run_over_the_window_closes_it(self):
        keys = cb.covered(self.OPEN, {"식약처 회수": capwin("식약처 회수", False)})
        self.assertEqual([k["item_key"] for k in keys], ["window:2026-11-01..2026-11-20"])

    def test_capped_run_does_not_close(self):
        self.assertEqual(cb.covered(self.OPEN, {"식약처 회수": capwin("식약처 회수", True)}), [])

    def test_narrower_run_does_not_close(self):
        cap = capwin("식약처 회수", False, start="2026-11-10")
        self.assertEqual(cb.covered(self.OPEN, {"식약처 회수": cap}), [])

    def test_excerpt_cap_never_closes_by_coverage(self):
        cap = capwin("EMA 발췌", False, start="2026-11-01")
        self.assertEqual(cb.covered(self.OPEN, {"EMA 발췌": cap}), [])


class RecordRunTest(unittest.TestCase):
    def test_disabled_touches_nothing(self):
        session = FakeSession(FakeStore())
        with patch.dict(os.environ, {"ENABLE_COLLECT_BACKLOG": "false"}):
            self.assertEqual(cb.record_run({"FDA 483 PDF": cap483(2)}, RUN, session=session), {"enabled": False})
        self.assertEqual(session.calls, [])

    def test_records_and_closes_covered_windows(self):
        store = FakeStore()
        session = FakeSession(store)
        with patch.dict(os.environ, ENV):
            cb.record_run({"식약처 회수": capwin("식약처 회수", True)}, RUN, session=session)
            self.assertEqual(len(store.open()), 1)
            out = cb.record_run({"식약처 회수": capwin("식약처 회수", False)}, RUN + timedelta(days=1),
                                session=session)
        self.assertEqual(store.open(), [])
        self.assertEqual(out["resolved"], 1)

    def test_same_window_capped_again_counts_attempts(self):
        store = FakeStore()
        with patch.dict(os.environ, ENV):
            for d in range(3):
                cb.record_run({"식약처 회수": capwin("식약처 회수", True)}, RUN + timedelta(days=d),
                              session=FakeSession(store))
        [row] = store.open()
        self.assertEqual((row["attempts"], row["first_seen"]), (3, "2026-11-29"))

    def test_store_failure_does_not_raise(self):
        with patch.dict(os.environ, ENV):
            out = cb.record_run({"FDA 483 PDF": cap483(2)}, RUN, session=FakeSession(FakeStore(), fail=True))
        self.assertEqual((out["recorded"], out["failed"]), (0, 2))
        self.assertTrue(out["last_error"])

    def test_read_failure_is_none_not_empty(self):
        with patch.dict(os.environ, ENV):
            client = cb.Backlog.from_env(FakeSession(FakeStore(), fail=True))
        self.assertIsNone(client.load_open())


class FieldContractResolveTest(unittest.TestCase):
    def test_complete_rows_close_and_gaps_stay(self):
        open_rows = [{"source": "fda483", "item_key": d, "kind": "doc"} for d in ("fda483-1", "fda483-2", "fda483-3")]
        raw = [r483("fda483-1"), r483("fda483-2", body="")]           # 3 은 아직 행 없음
        keys = fc.backlog_resolutions(raw, {}, open_rows)
        self.assertEqual([k["item_key"] for k in keys], ["fda483-1"])

    def test_out_of_scope_row_closes(self):
        row = r483("fda483-9")
        raw = json.loads(row["raw_json"])
        raw["fda483_text_status"] = fc._483_OUT_OF_SCOPE
        row["raw_json"] = json.dumps(raw)
        keys = fc.backlog_resolutions([row], {}, [{"source": "fda483", "item_key": "fda483-9", "kind": "doc"}])
        self.assertEqual(keys[0]["resolved_by"], "field_contract_out_of_scope")


class WindowResolveTest(unittest.TestCase):
    """OCR 상한은 문서 번호 없이 창만 남긴다(12-03 창이 25일째 열려 있었다)."""
    WIN = [{"source": "fda483_ocr", "item_key": "window:2026-12-03..2026-12-03", "kind": "window",
            "window_start": "2026-12-03", "window_end": "2026-12-03"}]

    def _on(self, day, doc, **kw):
        return {**r483(doc, **kw), "collected_at": f"{day}T00:10:00+09:00"}

    def test_closes_only_when_every_document_of_the_day_is_settled(self):
        full, blank = self._on("2026-12-03", "fda483-1"), self._on("2026-12-03", "fda483-2", body="")
        other_day = self._on("2026-12-04", "fda483-3", body="")
        keys, left = fc.window_resolutions([full, other_day], {}, self.WIN)
        self.assertEqual([k["item_key"] for k in keys], ["window:2026-12-03..2026-12-03"])
        self.assertEqual(left, {})
        keys, left = fc.window_resolutions([full, blank], {}, self.WIN)
        self.assertEqual((keys, left), ([], {"window:2026-12-03..2026-12-03": ["fda483-2"]}))

    def _raw(self, doc, **change):
        """12-03 실제 꼴 — 값이 None 이면 그 칸을 비운다."""
        row = self._on("2026-12-03", doc)
        raw = {k: v for k, v in {**json.loads(row["raw_json"]), "fda483_excerpt": "E", **change}.items() if v is not None}
        return {**row, "raw_json": json.dumps(raw)}

    def test_gaps_the_page_cap_did_not_cause_do_not_hold_the_window(self):
        no_name = self._raw("fda483-196617", fda483_inspectors=None)
        body_only = self._raw("fda483-196704", fda483_body_full=None)      # 발췌·관찰은 읽혀 있다
        keys, left = fc.window_resolutions([no_name, body_only], {}, self.WIN)
        self.assertEqual(([k["item_key"] for k in keys], left), (["window:2026-12-03..2026-12-03"], {}))
        # 그 빈칸은 사라지지 않는다 — 483 칸 결손으로 그대로 센다.
        agg = fc.measure([no_name, body_only], {})["fda483"]
        self.assertEqual((agg[fc.INCOMPLETE], agg["by_field"]), (2, {"fda483_body_full": 1, "inspectors": 1}))

    def test_unread_text_holds_the_window(self):
        for change in ({"fda_483_observations": None},                                          # 관찰이 없다
                       {"fda483_body_full": None, "fda483_excerpt": None},                       # 글이 하나도 없다
                       {"fda_483_observations": None, "fda483_body_full": None, "fda483_excerpt": None,
                        "fda483_inspectors": None, "fda483_text_status": "scan-ocr-budget"}):    # 상한에 걸린 그대로
            keys, left = fc.window_resolutions([self._raw("fda483-1"), self._raw("fda483-2", **change)], {}, self.WIN)
            self.assertEqual((keys, left), ([], {"window:2026-12-03..2026-12-03": ["fda483-2"]}), change)

    def test_no_document_or_other_source_never_closes(self):
        self.assertEqual(fc.window_resolutions([self._on("2026-12-04", "fda483-3")], {}, self.WIN), ([], {}))
        wl = [{**self.WIN[0], "source": "wl"}]
        self.assertEqual(fc.window_resolutions([self._on("2026-12-03", "fda483-1")], {}, wl), ([], {}))


class _Refill:
    """자동 메움 한 회차를 이월 대기열과 함께 돌린다(FakeStore 를 정본으로)."""

    def __init__(self, store: FakeStore):
        self.store = store
        self.dispatches: list[tuple[str, dict]] = []

    def loader(self):
        return True, self.store.open()

    def resolver(self, keys):
        self.store.resolve(keys)
        return True

    def dispatcher(self, workflow, inputs):
        self.dispatches.append((workflow, inputs))
        return "sent"

    def run(self, now, *, reconcile=None, prev=None, apply=True):
        with tempfile.TemporaryDirectory() as tmp:
            return cr.run_pass(now, reconcile=reconcile, fields=None, prev_state=prev, apply=apply,
                               workdir=Path(tmp), runner=lambda argv: 0, dispatcher=self.dispatcher,
                               reconciler=lambda keys: None, backlog_loader=self.loader,
                               backlog_resolver=self.resolver)


def _lines(payload, key):
    return [l for l in payload["lines"] if l["key"] == key]


class AcceptanceTest(unittest.TestCase):
    """설계 수용 기준: 상한 5 로 둔 날 상한 밖 문서가 대기열에 들어가고, 비운 뒤 DB 에 모두 있으며, 버려진 것 0."""

    def test_small_cap_overflow_is_queued_drained_and_nothing_dropped(self):
        store, db = FakeStore(), {}
        source_docs = [f"fda483-{i}" for i in range(12)]
        cap = 5
        # ① 수집: 상한 5 → 5건만 본문을 받고 7건은 상한 밖(행은 메타만).
        for d in source_docs[:cap]:
            db[d] = r483(d)
        for d in source_docs[cap:]:
            db[d] = r483(d, body="")
        health = {**cap_health("FDA 483 PDF", 12, cap, cap_hit=True), "window": ["2026-10-30", "2026-11-29"],
                  "overflow_ids": source_docs[cap:], "overflow_urls": {}}
        with patch.dict(os.environ, ENV):
            cb.record_run({"FDA 483 PDF": health}, RUN, session=FakeSession(store))
        self.assertEqual(sorted(r["item_key"] for r in store.open()), sorted(source_docs[cap:]))

        # ② 자동 메움: 대기열 번호가 483 named 재판독으로 넘어간다(하루 한 번).
        refill = _Refill(store)
        # 요청 시간 밖 회차에서는 보내지 않고 대기열도 그대로 둔다 — 버려지지 않고 다음 회차에 나간다.
        payload, state = refill.run(NOW - timedelta(hours=2))
        self.assertEqual((refill.dispatches, len(store.open()), payload["remaining"]["fda483"]["count"]), ([], 7, 7))
        payload, state = refill.run(NOW, prev=state)
        [(wf, inputs)] = refill.dispatches
        self.assertEqual(wf, "grm-fda483-ocr-recovery.yml")
        self.assertEqual(sorted(inputs["doc_ids"].split(",")), sorted(source_docs[cap:]))
        self.assertEqual(payload["backlog"]["fda483"]["open"], 7)

        # ③ 재판독이 본문을 채운다 → 다음 날 칸 대조가 완전한 행을 닫는다.
        for d in inputs["doc_ids"].split(","):
            db[d] = r483(d)
        fc_keys = fc.backlog_resolutions(list(db.values()), {}, store.open(["fda483"]))
        store.resolve(fc_keys)

        # 버려진 것 0: 원천 12건 모두 DB 에 완전한 행으로 있고, 대기열은 비었다.
        self.assertEqual(store.open(), [])
        self.assertEqual(sorted(db), sorted(source_docs))
        self.assertTrue(all(fc.judge("fda483", r, {})[0] == fc.COMPLETE for r in db.values()))
        payload, _ = refill.run(NOW + timedelta(days=1), prev=state)
        self.assertEqual(payload["backlog"], {})

    def test_mutation_unrecorded_overflow_would_be_lost(self):
        """뮤테이션 확인: 상한 밖 번호를 health 에 안 남기면 대기열에 문서 번호가 하나도 안 생긴다."""
        store = FakeStore()
        health = {**cap_health("FDA 483 PDF", 12, 5, cap_hit=True), "window": ["2026-10-30", "2026-11-29"]}
        with patch.dict(os.environ, ENV):
            cb.record_run({"FDA 483 PDF": health}, RUN, session=FakeSession(store))
        # 번호가 없어도 버리지는 않는다 — 창으로 남아 사람 필요로 올라간다(483 대조 정상은 본문 증거가 아니다).
        [row] = store.open()
        self.assertEqual(row["kind"], "window")
        rec = {"run_date": NOW.date().isoformat(), "sources": [{"key": "fda483", "verdict": "ok", "missed": []}]}
        payload, _ = _Refill(store).run(NOW, reconcile=rec)
        self.assertEqual(_lines(payload, "fda483")[0]["state"], cr.HUMAN)
        self.assertEqual(len(store.open()), 1)


class RefillBacklogTest(unittest.TestCase):
    def _store_with(self, source, item, kind="window", start="2026-11-01", end="2026-11-29", seen="2026-11-29"):
        store = FakeStore()
        store.record([{"source": source, "item_key": item, "kind": kind, "window_start": start,
                       "window_end": end, "official_url": None, "cap_label": None, "seen_on": seen}])
        return store

    def test_mfds_window_dispatches_backfill_over_the_window(self):
        store = self._store_with("mfds_admin", "window:2026-11-01..2026-11-29")
        refill = _Refill(store)
        refill.run(NOW)
        [(wf, inputs)] = refill.dispatches
        self.assertEqual((wf, inputs["source"], inputs["from_date"], inputs["to_date"]),
                         ("grm-mfds-backfill.yml", "admin-action", "2026-11-01", "2026-11-29"))

    def test_reconcile_ok_closes_window_inside_its_range(self):
        store = self._store_with("mfds_admin", "window:2026-11-01..2026-11-29")
        rec = {"run_date": NOW.date().isoformat(),
               "sources": [{"key": "mfds_admin", "verdict": "ok", "missed": []}]}
        payload, _ = _Refill(store).run(NOW, reconcile=rec)
        self.assertEqual(store.open(), [])
        self.assertEqual(store.rows[("mfds_admin", "window:2026-11-01..2026-11-29")]["resolved_by"],
                         "source_reconcile")
        self.assertEqual(payload["backlog"], {})

    def test_reconcile_ok_does_not_close_window_older_than_its_range(self):
        store = self._store_with("wl", "window:2026-11-01..2026-11-07", start="2026-11-01", end="2026-11-07")
        rec = {"run_date": NOW.date().isoformat(), "sources": [{"key": "wl", "verdict": "ok", "missed": []}]}
        _Refill(store).run(NOW, reconcile=rec)
        self.assertEqual(len(store.open()), 1)              # WL 대조는 7일 창 — 11-01 은 못 본다

    def test_reconcile_missed_does_not_close(self):
        store = self._store_with("mfds_admin", "window:2026-11-01..2026-11-29")
        rec = {"run_date": NOW.date().isoformat(), "sources": [
            {"key": "mfds_admin", "verdict": "missed", "missed": [{"document_id": "x", "published": "2026-11-20"}]}]}
        _Refill(store).run(NOW, reconcile=rec)
        self.assertEqual(len(store.open()), 1)

    def test_window_ids_never_reach_an_id_tool(self):
        store = self._store_with("wl", "window:2026-11-25..2026-11-29", start="2026-11-25")
        runs = []
        with tempfile.TemporaryDirectory() as tmp:
            payload, _ = cr.run_pass(NOW, reconcile=None, fields=None, prev_state=None, apply=True,
                                     workdir=Path(tmp), runner=lambda argv: runs.append(argv) or 0,
                                     dispatcher=lambda w, i: "sent", reconciler=lambda k: None,
                                     backlog_loader=lambda: (True, store.open()),
                                     backlog_resolver=lambda keys: True)
        self.assertEqual(runs, [])
        self.assertEqual(_lines(payload, "wl")[0]["state"], cr.PENDING)

    def test_excerpt_cap_is_human(self):
        store = self._store_with("ema_excerpt", "window:2026-11-22..2026-11-29")
        payload, _ = _Refill(store).run(NOW)
        self.assertEqual(_lines(payload, "ema_excerpt")[0]["state"], cr.HUMAN)

    def test_coverage_window_pending_first_day_human_after(self):
        store = self._store_with("mfds_gmp_cert", "window:2026-11-22..2026-11-29")
        payload, _ = _Refill(store).run(NOW)
        self.assertEqual(_lines(payload, "mfds_gmp_cert")[0]["state"], cr.PENDING)
        store2 = self._store_with("mfds_gmp_cert", "window:2026-11-22..2026-11-28", seen="2026-11-28")
        payload, _ = _Refill(store2).run(NOW)
        self.assertEqual(_lines(payload, "mfds_gmp_cert")[0]["state"], cr.HUMAN)

    def test_read_failure_keeps_previous_backlog(self):
        store = self._store_with("ema_excerpt", "window:2026-11-22..2026-11-29")
        refill = _Refill(store)
        _p, state = refill.run(NOW)
        refill.loader = lambda: (True, None)
        payload, _ = refill.run(NOW + timedelta(hours=1), prev=state)
        self.assertEqual(payload["backlog"]["ema_excerpt"]["open"], 1)

    def test_disabled_backlog_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload, state = cr.run_pass(NOW, reconcile=None, fields=None, prev_state=None, apply=True,
                                         workdir=Path(tmp), backlog_loader=lambda: (False, None))
        self.assertEqual((payload["backlog"], payload["backlog_enabled"], payload["lines"]), ({}, False, []))

    def test_yesterday_count_carries_for_n6(self):
        store = self._store_with("ema_excerpt", "window:2026-11-22..2026-11-29")
        refill = _Refill(store)
        _p, state = refill.run(NOW)
        payload, _ = refill.run(NOW + timedelta(days=1), prev=state)
        self.assertEqual(payload["backlog"]["ema_excerpt"]["yesterday"], 1)


class DailyBacklogTest(unittest.TestCase):
    def _refill(self, backlog):
        return {"day": "2026-11-29", "apply": True, "lines": [], "backlog": backlog}

    def test_shrinking_queue_is_filling(self):
        [line] = daily.backlog_lines(self._refill({"fda483": {"open": 1595, "yesterday": 1625, "oldest": "2026-11-27"}}))
        self.assertEqual(line.state, daily.FILLING)
        self.assertIn("1625 → 오늘 1595", line.reason)

    def test_new_queue_is_filling(self):
        [line] = daily.backlog_lines(self._refill({"mfds_admin": {"open": 1, "yesterday": None, "oldest": ""}}))
        self.assertEqual(line.state, daily.FILLING)

    def test_stuck_queue_is_human(self):
        [line] = daily.backlog_lines(self._refill({"fda483": {"open": 30, "yesterday": 30, "oldest": "2026-11-27"}}))
        self.assertEqual(line.state, daily.HUMAN)

    def test_overlay_appends_backlog(self):
        out = daily.refill_overlay([], self._refill({"fda483": {"open": 2, "yesterday": 3}}), date(2026, 11, 29))
        self.assertEqual([l.key for l in out], ["backlog:fda483"])


class MigrationTest(unittest.TestCase):
    SQL = (Path(__file__).resolve().parent.parent / "web/migrations/173_collect_backlog.sql").read_text(encoding="utf-8")

    def test_service_role_only(self):
        sql = self.SQL
        self.assertIn("revoke all on public.collect_backlog from public, anon, authenticated;", sql)
        self.assertIn("enable row level security", sql)
        for fn in ("collect_backlog_record(jsonb)", "collect_backlog_resolve(jsonb)"):
            self.assertIn(f"revoke all on function public.{fn} from public, anon, authenticated;", sql)
            self.assertIn(f"grant execute on function public.{fn} to service_role;", sql)

    def test_python_sources_fit_the_check(self):
        import re
        for s in set(cb.LABEL_TO_SOURCE.values()):
            self.assertRegex(s, r"^[a-z0-9_]{2,40}$")
        for by in ("collect_coverage", "field_contract", "field_contract_out_of_scope", "source_reconcile"):
            self.assertTrue(re.match(r"^[a-z0-9_]{2,40}$", by))

    def test_coverage_sets_agree(self):
        self.assertEqual(cb.COVERAGE_SOURCES, cr.COVERAGE_SOURCES)


if __name__ == "__main__":
    unittest.main()
