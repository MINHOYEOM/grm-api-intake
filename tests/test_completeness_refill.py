"""수집 완전성 N3 — 자동 메움 공통 고리(completeness_refill.py).

합격 조건(설계 §N3 수용 기준):
  1. 빠짐 주입 — 대조가 놓친 문서는 그 회차 결과에 반드시 남는다(경보 대상).
  2. 자동 메움 — 다음 실행이 사람 개입 없이 재수집하고, 재대조가 정상으로 닫힌다.
  3. 원천 불가 — '정상'으로 닫히지 않고 간격을 늘려 다시 보며, 복구 뒤 회차에서 메워진다.
  4. 가드 — 기계 재시도로 풀지 않고 사람 필요로 남긴다.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import completeness_refill as cr

NOW = datetime(2026, 11, 27, 11, 30, tzinfo=cr.KST)            # 금요일, fda.gov 요청 시간 안
DAY = NOW.date().isoformat()


def workday(n):
    """NOW 부터 월요일을 뺀 n 번째 날 — 483 요청은 월요일에 나가지 않는다."""
    days = [d for i in range(3 * n + 3) if (d := NOW + timedelta(days=i)).weekday() != 0]
    return days[n]


def reconcile(*sources, day=DAY):
    return {"run_date": day, "sources": list(sources)}


def src(key, verdict="ok", missed=(), error="", published="2026-11-26"):
    return {"key": key, "verdict": verdict, "error": error,
            "missed": [{"document_id": d, "url": f"https://example.gov/{d}", "published": published} for d in missed]}


def fields(**ids):
    return {"sources": {k: {"incomplete_ids": list(v)} for k, v in ids.items()}}


OBS, BODY, INSP = "observations", "fda483_body_full", "inspectors"


def gaps(key="fda483", **docs):
    """문서별 빈 칸까지 실은 칸 대조(2026-12-23 판). 번호는 d1 → fda483-d1."""
    missing = {f"fda483-{d}": list(v) for d, v in docs.items()}
    return {"sources": {key: {"incomplete_ids": sorted(missing)[:200], "all_ids": sorted(missing), "missing": missing}}}


class FakeWorld:
    """원천 = source 목록, DB = store. WL 재수집 도구와 재대조를 흉내 낸다."""

    def __init__(self, source_ids, store_ids=(), *, reachable=True, guard=False):
        self.source = set(source_ids)
        self.store = set(store_ids)
        self.reachable = reachable
        self.guard = guard
        self.runs: list[list[str]] = []
        self.dispatches: list[tuple[str, dict]] = []
        self.dispatch_outcome = "sent"
        self.reconciles: list[list[str]] = []
        self.results: dict[str, str] | None = None      # 요청한 실행의 문서별 결과(None = 아직 안 끝남)

    def runner(self, argv):
        self.runs.append(argv)
        ids = argv[argv.index("--ids") + 1:argv.index("--report-path")]
        report_path = argv[argv.index("--report-path") + 1]
        apply = "--apply" in argv
        unresolved, reasons = [], {}
        for i in ids:
            if self.guard:
                unresolved.append(i)
                reasons["violations_shrunk"] = reasons.get("violations_shrunk", 0) + 1
            elif not self.reachable:
                unresolved.append(i)
            elif apply:
                self.store.add(i)
        Path(report_path).write_text(json.dumps({"unresolved_ids": unresolved, "failure_reasons": reasons}),
                                     encoding="utf-8")
        return 1 if unresolved else 0

    def reconcile(self, keys):
        self.reconciles.append(list(keys))
        out = []
        for k in keys:
            if not self.reachable:
                out.append(src(k, "source_unreachable", error="HTTP 503"))
            else:
                miss = sorted(self.source - self.store) if k == "wl" else []
                out.append(src(k, "missed" if miss else "ok", miss))
        return reconcile(*out)

    def load_results(self, workflow, sent_at):
        return None if self.results is None else {"conclusion": "success", "results": self.results}

    def dispatcher(self, workflow, inputs):
        self.dispatches.append((workflow, inputs))
        return self.dispatch_outcome


class _Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_pass(self, world, now=NOW, *, reconcile_report=None, field_report=None, state=None, apply=True):
        return cr.run_pass(now, reconcile=reconcile_report, fields=field_report, prev_state=state, apply=apply,
                           workdir=self.dir, runner=world.runner, dispatcher=world.dispatcher,
                           reconciler=world.reconcile, result_loader=world.load_results)

    @staticmethod
    def states(payload, key):
        return [l["state"] for l in payload["lines"] if l["key"] == key]

class PassTest(_Base):
    # 1·2 ---------------------------------------------------------------
    def test_injected_missed_doc_is_filled_and_rechecked_same_pass(self):
        world = FakeWorld({"wl-1", "wl-2"}, {"wl-2"})
        payload, state = self.run_pass(world, reconcile_report=reconcile(src("wl", "missed", ["wl-1"])))
        self.assertEqual(world.runs[0][:3], ["backfill_wl_body_recovery.py", "--ids", "wl-1"])
        self.assertIn("--apply", world.runs[0])
        self.assertIn("wl-1", world.store)
        self.assertEqual(world.reconciles, [["wl"]])
        self.assertEqual(self.states(payload, "wl"), [cr.DONE])
        self.assertEqual(cr.pending_ids(state["sources"]["wl"]), [])
        self.assertEqual(payload["remaining"], {})

    def test_injected_missed_doc_is_never_silent_without_apply(self):
        world = FakeWorld({"wl-1"})
        payload, state = self.run_pass(world, reconcile_report=reconcile(src("wl", "missed", ["wl-1"])), apply=False)
        self.assertNotIn("--apply", world.runs[0])
        self.assertEqual(world.reconciles, [])
        self.assertEqual(self.states(payload, "wl"), [cr.PENDING])
        left = payload["remaining"]["wl"]
        self.assertEqual((left["count"], left["oldest"]), (1, DAY))
        self.assertEqual(sum(r["count"] for r in left["by_reason"]), 1)

    def test_unfilled_doc_carries_to_next_hourly_pass(self):
        world = FakeWorld({"wl-1"}, reachable=True)
        world.runner = lambda argv, w=world: (FakeWorld.runner(w, argv), w.store.discard("wl-1"))[0]
        payload, state = self.run_pass(world, reconcile_report=reconcile(src("wl", "missed", ["wl-1"])))
        self.assertEqual(self.states(payload, "wl"), [cr.PENDING])
        self.assertEqual(state["sources"]["wl"]["first_seen"], {"wl-1": DAY})
        # 다음 회차: 대조 파일 없이 상태만으로 다시 대조하고 다시 받는다.
        world2 = FakeWorld({"wl-1"})
        payload2, state2 = self.run_pass(world2, NOW + timedelta(hours=1), state=state)
        self.assertEqual(world2.reconciles[0], ["wl"])
        self.assertEqual(len(world2.runs), 1)
        self.assertEqual(self.states(payload2, "wl"), [cr.DONE])

    # 3 -----------------------------------------------------------------
    def test_unreachable_is_not_closed_and_backs_off_then_fills(self):
        world = FakeWorld({"wl-1"}, reachable=False)
        state = cr.carry_state(None, DAY)
        cr.absorb(NOW, state, cr.observe(reconcile(src("wl", "missed", ["wl-1"])), None))
        payload, state = self.run_pass(world, reconcile_report=reconcile(src("wl", "source_unreachable",
                                                                             error="HTTP 503")), state=state)
        self.assertEqual(world.runs, [])
        self.assertEqual(self.states(payload, "wl"), [cr.WAIT])
        self.assertEqual(payload["remaining"]["wl"]["count"], 1)       # 놓침이 지워지지 않았다
        self.assertEqual(state["sources"]["wl"]["next_try"], cr._iso(NOW + timedelta(hours=1)))
        # 간격 안의 회차는 원천을 두드리지 않는다.
        _, state = self.run_pass(world, NOW + timedelta(minutes=30), state=state)
        self.assertEqual(world.reconciles, [])
        # 간격이 지나면 다시 보고, 또 불가면 간격이 두 배.
        t2 = NOW + timedelta(hours=1)
        _, state = self.run_pass(world, t2, state=state)
        self.assertEqual(world.reconciles, [["wl"]])
        self.assertEqual(state["sources"]["wl"]["next_try"], cr._iso(t2 + timedelta(hours=2)))
        self.assertEqual(len(state["sources"]["wl"]["attempt_log"]), 2)
        # 복구 뒤 회차에서 메워진다.
        world.reachable = True
        payload, state = self.run_pass(world, t2 + timedelta(hours=2), state=state)
        self.assertIn("wl-1", world.store)
        self.assertEqual(self.states(payload, "wl"), [cr.DONE])

    # 4 -----------------------------------------------------------------
    def test_guard_hit_needs_human_and_is_not_retried_that_day(self):
        world = FakeWorld({"wl-1"}, guard=True)
        payload, state = self.run_pass(world, reconcile_report=reconcile(src("wl", "missed", ["wl-1"])))
        self.assertIn(cr.HUMAN, self.states(payload, "wl"))
        self.assertEqual(state["sources"]["wl"]["guard_ids"], ["wl-1"])
        payload2, state2 = self.run_pass(world, NOW + timedelta(hours=1), state=state)
        self.assertEqual(len(world.runs), 1)                           # 다시 돌리지 않았다
        self.assertIn(cr.HUMAN, self.states(payload2, "wl"))
        # 다음 날엔 가드 기록을 풀고 첫 관측일은 잇는다.
        nxt = cr.carry_state(state2, "2026-11-28")
        self.assertNotIn("guard_ids", nxt["sources"]["wl"])
        self.assertEqual(nxt["sources"]["wl"]["first_seen"], {"wl-1": DAY})

    def test_missing_tool_report_needs_human(self):
        world = FakeWorld({"wl-1"})
        world.runner = lambda argv: 2
        payload, _ = self.run_pass(world, reconcile_report=reconcile(src("wl", "missed", ["wl-1"])))
        self.assertIn(cr.HUMAN, self.states(payload, "wl"))


class DispatchTest(_Base):
    def test_483_incomplete_dispatches_named_once_per_day(self):
        world = FakeWorld(set())
        ids = [f"fda483-{i}" for i in range(35)]
        payload, state = self.run_pass(world, reconcile_report=reconcile(src("fda483")),
                                       field_report=fields(fda483=ids))
        wf, inputs = world.dispatches[0]
        self.assertEqual(wf, "grm-fda483-ocr-recovery.yml")
        self.assertEqual(inputs["mode"], "named")
        self.assertEqual(inputs["apply"], "true")
        self.assertEqual(inputs["requested_by"], "completeness-refill")
        self.assertEqual(inputs["doc_ids"].split(","), ids[:30])        # 상한 30
        self.assertEqual(self.states(payload, "fda483"), [cr.PENDING, cr.PENDING])
        _, state = self.run_pass(world, NOW + timedelta(hours=1), state=state)
        self.assertEqual(len(world.dispatches), 1)                     # 같은 날 다시 부르지 않는다
        self.assertEqual(len(cr.pending_ids(state["sources"]["fda483"])), 35)   # 칸 대조 없는 회차도 결손을 잇는다

    def test_483_missed_without_row_needs_human(self):
        world = FakeWorld(set())
        payload, _ = self.run_pass(world, reconcile_report=reconcile(src("fda483", "missed", ["fda483-x"])))
        self.assertEqual(world.dispatches, [])
        self.assertEqual(self.states(payload, "fda483"), [cr.HUMAN])

    def test_one_dispatch_per_concurrency_group_per_pass(self):
        world = FakeWorld(set())
        payload, state = self.run_pass(world, reconcile_report=reconcile(src("mfds_admin", "missed", ["a1"])),
                                       field_report=fields(mfds_gmp=["gmpinspect-1"]))
        self.assertEqual(len(world.dispatches), 1)
        later = NOW + timedelta(hours=1)
        _, _ = self.run_pass(world, later, state=state)
        self.assertEqual(len(world.dispatches), 2)
        workflows = sorted(w for w, _ in world.dispatches)
        self.assertEqual(workflows, ["grm-mfds-backfill.yml", "grm-mfds-recollect-attachment.yml"])
        admin = next(i for w, i in world.dispatches if w == "grm-mfds-backfill.yml")
        self.assertEqual(admin, {"source": "admin-action", "from_date": "2026-11-26", "to_date": "2026-11-26",
                                 "dry_run": "false"})

    def test_busy_workflow_is_retried_next_pass(self):
        world = FakeWorld(set())
        world.dispatch_outcome = "busy"
        _, state = self.run_pass(world, reconcile_report=reconcile(src("fda483")), field_report=fields(fda483=["d"]))
        self.assertNotIn("dispatched_day", state["sources"]["fda483"])
        world.dispatch_outcome = "sent"
        _, state = self.run_pass(world, NOW + timedelta(hours=1), state=state)
        self.assertEqual(len(world.dispatches), 2)
        self.assertEqual(state["sources"]["fda483"]["dispatched_day"], DAY)

    def test_failed_dispatch_needs_human(self):
        world = FakeWorld(set())
        world.dispatch_outcome = "failed"
        payload, _ = self.run_pass(world, reconcile_report=reconcile(src("fda483")), field_report=fields(fda483=["d"]))
        self.assertIn(cr.HUMAN, self.states(payload, "fda483"))

    def test_without_apply_nothing_is_dispatched(self):
        world = FakeWorld(set())
        payload, _ = self.run_pass(world, reconcile_report=reconcile(src("fda483")),
                                   field_report=fields(fda483=["d"]), apply=False)
        self.assertEqual(world.dispatches, [])
        self.assertEqual(payload["actions"][0]["outcome"], "planned")

    def test_source_without_path_needs_human(self):
        world = FakeWorld(set())
        payload, _ = self.run_pass(world, reconcile_report=reconcile(src("ema", "missed", ["ema-1"])))
        self.assertEqual(self.states(payload, "ema"), [cr.HUMAN])
        self.assertEqual(payload["remaining"]["ema"]["count"], 1)


class RotationTest(_Base):
    """[2026-12-23] 12-08~12-21 에 같은 483 30건만 14번 요청했고 모두 '나아진 것 없음'인데 초록이었다."""

    def days(self, world, n, report, *, state=None, results="named_no_gain", start=0):
        """n 일을 돌린다. 매일 칸 대조 → 회차. 실행 결과는 요청한 문서 전부 results."""
        payloads = []
        for d in range(start, start + n):
            now = workday(d)
            if world.dispatches and results is not None:
                world.results = {i: results for i in self.asked(world)}
            day_report = report(d) if callable(report) else report
            payload, state = self.run_pass(world, now, field_report=day_report, state=state,
                                           reconcile_report=reconcile(src("fda483"), day=now.date().isoformat()))
            payloads.append(payload)
        return payloads, state

    @staticmethod
    def asked(world, n=-1):
        return world.dispatches[n][1].get("doc_ids", world.dispatches[n][1].get("ids", "")).split(",")

    @staticmethod
    def reasons(payload, state=cr.HUMAN):
        return [l["reason"] for l in payload["lines"] if l["state"] == state]

    def test_never_requested_docs_come_first_and_everyone_gets_a_turn(self):
        world = FakeWorld(set())
        report = gaps(**{f"d{i:03d}": [OBS] for i in range(250)})        # 표시 상한 200건을 넘는다
        self.days(world, 9, report)
        batches = [self.asked(world, n) for n in range(9)]
        self.assertTrue(all(len(b) <= 30 for b in batches))              # 하루 30건을 넘기지 않는다
        self.assertEqual(len({i for b in batches[:8] for i in b}), 240)  # 겹침 없이 앞으로 나아간다
        self.assertEqual(len({i for b in batches for i in b}), 250)      # 200건 뒤의 문서도 차례가 온다

    def test_inspector_only_gap_is_not_requested_but_still_counted(self):
        world = FakeWorld(set())
        payload, state = self.run_pass(world, reconcile_report=reconcile(src("fda483")),
                                       field_report=gaps(a=[INSP], b=[OBS, BODY, INSP], c=[INSP]))
        self.assertEqual(self.asked(world), ["fda483-b"])
        line = next(l for l in payload["lines"] if l["state"] == cr.UNFILLABLE)
        self.assertEqual((line["reason"], line["count"]), (cr.NO_ROUTE_INSPECTORS, 2))
        self.assertEqual(payload["remaining"]["fda483"]["count"], 3)     # 결손 수에서 사라지지 않는다
        self.assertIn("요청 안 함(2) · 실사관 이름만 빔 — 이 경로로 못 채움", cr.render_markdown(payload))

    def test_remaining_shows_the_whole_count_split_by_reason(self):
        docs = {f"n{i:03d}": [INSP] for i in range(260)} | {f"b{i:03d}": [BODY] for i in range(230)} \
            | {f"o{i:03d}": [OBS] for i in range(45)}
        payload, _ = self.run_pass(FakeWorld(set()), reconcile_report=reconcile(src("fda483")), field_report=gaps(**docs))
        left = payload["remaining"]["fda483"]
        self.assertEqual(left["count"], 535)                             # 번호 표시 상한 200 에 묶이지 않는다
        self.assertEqual(sum(r["count"] for r in left["by_reason"]), 535)
        counts = {r["reason"]: r["count"] for r in left["by_reason"]}
        self.assertEqual((counts[cr.NO_ROUTE_INSPECTORS], counts[cr.NO_ROUTE_BODY]), (260, 230))
        row = next(l for l in cr.render_markdown(payload).splitlines() if l.startswith("| fda483 |"))
        self.assertIn("| 535 |", row)
        self.assertIn("260 · 요청 안 함 · " + cr.NO_ROUTE_INSPECTORS, row)

    def test_overlapping_lines_are_counted_once(self):
        lines = [cr.Line("x", cr.HUMAN, "되풀이", ["a", "b"]), cr.Line("x", cr.PENDING, "다음 회차", ["b", "c"])]
        got = cr.count_by_reason(["a", "b", "c", "d"], lines)
        self.assertEqual({r["reason"]: r["count"] for r in got}, {"다음 회차": 2, "되풀이": 1, "사유 줄 없음": 1})

    def test_body_gap_waits_for_the_switch_then_goes_to_the_body_workflow(self):
        report = gaps(a=[BODY, INSP], b=[BODY], c=[OBS, BODY])
        world = FakeWorld(set())
        payload, _ = self.run_pass(world, reconcile_report=reconcile(src("fda483")), field_report=report)
        self.assertEqual(self.asked(world), ["fda483-c"])
        self.assertIn(cr.NO_ROUTE_BODY, self.reasons(payload, cr.UNFILLABLE))
        with patch.dict(os.environ, {cr.BODY_SWITCH: "true"}):
            world = FakeWorld(set())
            self.days(world, 2, report)
        self.assertEqual([w for w, _ in world.dispatches],               # 하루 한 경로 — FDA 요청이 겹치지 않는다
                         ["grm-fda483-ocr-recovery.yml", "grm-fda483-body-full-backfill.yml"])
        self.assertEqual(self.asked(world), ["fda483-a", "fda483-b"])
        self.assertEqual(world.dispatches[1][1]["requested_by"], "completeness-refill")

    def test_docs_waiting_for_approval_are_counted_but_never_requested(self):
        held = sorted(cr.HOLD_APPROVAL | cr.HOLD_HUMAN_READ)
        self.assertEqual(len(held), 13)
        self.assertFalse(cr.HOLD_APPROVAL & cr.HOLD_HUMAN_READ)
        report = gaps(**{i.removeprefix("fda483-"): [OBS, BODY] for i in held}, z=[OBS])
        world = FakeWorld(set())
        with patch.dict(os.environ, {cr.BODY_SWITCH: "true"}):          # 전문 소급을 켜도 새지 않는다
            payloads, _ = self.days(world, 3, report)
        self.assertEqual({i for n in range(len(world.dispatches)) for i in self.asked(world, n)}, {"fda483-z"})
        counts = {l["reason"]: l["count"] for l in payloads[-1]["lines"] if l["state"] == cr.UNFILLABLE}
        self.assertEqual(counts, {cr.WAIT_APPROVAL: 9, cr.WAIT_HUMAN_READ: 4})
        self.assertEqual(payloads[-1]["remaining"]["fda483"]["count"], 14)
        world = FakeWorld(set())                                         # 빈 칸을 모르는 번호로 와도 막힌다
        self.run_pass(world, reconcile_report=reconcile(src("fda483")), field_report=fields(fda483=held))
        self.assertEqual(world.dispatches, [])

    def test_docs_with_no_observation_to_find_are_counted_but_never_requested(self):
        """원본에 483 지적이 없는 문서는 다시 읽어도 소득이 없다 — 수만 남긴다."""
        docs = sorted(cr.NOT_A_483 | cr.NOT_PHARMA_483)
        self.assertFalse((cr.NOT_A_483 | cr.NOT_PHARMA_483) & (cr.HOLD_APPROVAL | cr.HOLD_HUMAN_READ))
        world = FakeWorld(set())
        payloads, _ = self.days(world, 2, gaps(**{i.removeprefix("fda483-"): [OBS, BODY] for i in docs}, z=[OBS]))
        self.assertEqual({i for n in range(len(world.dispatches)) for i in self.asked(world, n)}, {"fda483-z"})
        counts = {l["reason"]: l["count"] for l in payloads[-1]["lines"] if l["state"] == cr.UNFILLABLE}
        self.assertEqual(counts, {cr.WHY_NOT_A_483: 4, cr.WHY_NOT_PHARMA: 2})

    def test_483_requests_only_go_out_tuesday_to_sunday_10_to_21(self):
        kst = lambda d, h, m=0: datetime(2026, 12, d, h, m, tzinfo=cr.KST)      # noqa: E731 — 12-21 = 월요일
        for when, sent in ((kst(22, 9, 59), 0), (kst(22, 10), 1), (kst(22, 20, 59), 1), (kst(22, 21), 0),
                           (kst(23, 0, 50), 0), (kst(21, 14), 0), (kst(27, 14), 1)):
            with self.subTest(when=when):
                world = FakeWorld(set())
                payload, state = self.run_pass(world, when, field_report=gaps(a=[OBS]),
                                               reconcile_report=reconcile(src("fda483"), day=when.date().isoformat()))
                self.assertEqual(len(world.dispatches), sent)
                if not sent:
                    self.assertEqual(self.reasons(payload, cr.PENDING), [cr.OUTSIDE_FDA_HOURS])
                    self.assertNotIn("dispatched_day", state["sources"]["fda483"])   # 그날 몫을 쓰지 않는다
                    self.assertEqual(state["sources"]["fda483"].get("tries", {}), {})
        world = FakeWorld(set())
        _, state = self.run_pass(world, kst(22, 1), field_report=gaps(a=[OBS]),
                                 reconcile_report=reconcile(src("fda483"), day="2026-12-22"))
        self.run_pass(world, kst(22, 1).astimezone(timezone.utc) + timedelta(hours=10), state=state)
        self.assertEqual(len(world.dispatches), 1)                       # 같은 날 시간 안의 회차가 보낸다

    def test_no_gain_docs_are_reported_with_reason_then_rest(self):
        world = FakeWorld(set())
        payloads, state = self.days(world, 5, gaps(a=[OBS], b=[OBS]))
        self.assertEqual(len(world.dispatches), 3)                       # 3번 뒤에는 쉰다
        self.assertFalse(any("그대로" in r for r in self.reasons(payloads[2])))
        for p in payloads[3:]:                                           # 쉬는 동안에도 매일 보인다
            self.assertTrue(any("그대로 — named_no_gain 2" in r for r in self.reasons(p)))
        self.days(world, 1, gaps(a=[OBS], b=[OBS]), state=state, start=40)
        self.assertEqual(len(world.dispatches), 4)                       # 30일 뒤 다시 한 번

    def test_same_batch_and_no_gain_streak_raise_alarm(self):
        world = FakeWorld(set())
        payloads, _ = self.days(world, 4, gaps(a=[OBS], b=[OBS]))
        self.assertEqual(self.reasons(payloads[1]), [])
        text = " / ".join(self.reasons(payloads[3]))
        self.assertIn("같은 문서만 3번 잇달아", text)
        self.assertIn("요청 3번이 잇달아 나아진 것 없음", text)

    def test_no_gain_streak_alarms_even_when_batches_differ(self):
        world = FakeWorld(set())
        payloads, _ = self.days(world, 4, gaps(**{f"d{i:03d}": [OBS] for i in range(200)}))
        text = " / ".join(self.reasons(payloads[3]))
        self.assertIn("나아진 것 없음", text)
        self.assertNotIn("같은 문서만", text)

    def test_gain_clears_the_streak(self):
        docs = {f"d{i:03d}": [OBS] for i in range(200)}
        world = FakeWorld(set())
        payloads, state = self.days(
            world, 4, lambda d: gaps(**{k: v for k, v in docs.items() if not (d >= 2 and k == "d031")}))
        self.assertEqual(self.reasons(payloads[3]), [])
        self.assertEqual([r["gained"] for r in state["sources"]["fda483"]["requests"]], [0, 1, 0, None])

    def test_blocked_docs_keep_their_turn_and_the_day_stops(self):
        world = FakeWorld(set())
        report = gaps(**{f"d{i:03d}": [OBS] for i in range(60)})
        _, state = self.run_pass(world, reconcile_report=reconcile(src("fda483")), field_report=report)
        first = self.asked(world)
        world.results = {first[0]: "named_no_gain", first[1]: cr.BOT_BLOCK}
        _, state = self.run_pass(world, NOW + timedelta(hours=2), state=state)
        self.assertEqual(len(world.dispatches), 1)                       # 막힌 날은 더 부르지 않는다
        tomorrow = NOW + timedelta(days=1)
        self.run_pass(world, tomorrow, state=state, field_report=report,
                      reconcile_report=reconcile(src("fda483"), day=tomorrow.date().isoformat()))
        self.assertIn(first[1], self.asked(world))                       # 못 읽은 문서는 차례를 잃지 않는다
        self.assertNotIn(first[0], self.asked(world))

    def test_repeating_blocks_are_not_silent(self):
        world = FakeWorld(set())
        payloads, state = self.days(world, 4, gaps(a=[OBS]), results=cr.BOT_BLOCK)
        self.assertTrue(any("fda-bot-block 3회" in r for r in self.reasons(payloads[3])))
        self.assertFalse(any("그대로" in r for r in self.reasons(payloads[3])))   # 읽지 못한 것은 '나아지지 않음'이 아니다

    def test_mfds_repeat_is_caught_by_the_same_rule(self):
        world = FakeWorld(set())
        report = {"sources": {"mfds_gmp": {"incomplete_ids": ["gmpinspect-1"],
                                           "missing": {"gmpinspect-1": ["attachment_deficiency_assessment"]}}}}
        payloads, _ = self.days(world, 4, report, results="unchanged")
        self.assertTrue(any("그대로 — unchanged 1" in r for r in self.reasons(payloads[3])))

    def test_run_path_front_rows_do_not_starve_the_rest(self):
        """경고서한: 앞 40건이 안 풀려도 다음 회차에는 뒤 번호가 먼저 돈다."""
        ids = [f"wl-{i:03d}" for i in range(60)]
        world = FakeWorld(set(ids), guard=False)
        world.runner = lambda argv, w=world: (FakeWorld.runner(w, argv), w.store.clear())[0]
        _, state = self.run_pass(world, reconcile_report=reconcile(src("wl", "missed", ids)))
        self.run_pass(world, NOW + timedelta(hours=1), state=state)
        second = world.runs[1][2:world.runs[1].index("--report-path")]
        self.assertEqual(second[:20], ids[40:])

    def test_tool_reports_give_results_per_doc(self):
        from dataclasses import asdict
        import backfill_483_body_full as body
        import backfill_483_ocr_recovery as ocr
        rep = ocr.OcrRecoveryReport(mode="apply")
        for doc, why in (("fda483-1", "named_no_gain"), ("fda483-2", cr.BOT_BLOCK)):
            rep.doc_results[doc] = "read"
            ocr._bump(rep, why)
        self.assertEqual(cr.parse_results(asdict(rep)), {"fda483-1": "named_no_gain", "fda483-2": cr.BOT_BLOCK})
        full = body.Report()
        full.row("fda483-3", "pdf_no_observations")
        self.assertEqual(cr.parse_results(asdict(full)), {"fda483-3": "pdf_no_observations"})
        self.assertEqual(cr.parse_results({"rows": [{"doc_id": "1Oe", "result": "unchanged"}]}),
                         {"gmpinspect-1Oe": "unchanged"})

    def test_result_loader_reads_only_own_run_after_the_request(self):
        import subprocess
        mark = f"[by:{cr.REQUESTER}]"
        runs = [{"databaseId": 1, "createdAt": "2026-11-27T00:00:00Z", "status": "completed", "conclusion": "success",
                 "displayTitle": f"x {mark}"},
                {"databaseId": 2, "createdAt": "2026-11-27T02:31:00Z", "status": "completed", "conclusion": "success",
                 "displayTitle": "x"},
                {"databaseId": 3, "createdAt": "2026-11-27T02:32:00Z", "status": "completed", "conclusion": "failure",
                 "displayTitle": f"x {mark}"}]

        def gh(args):
            if args[1] == "download":
                self.assertEqual(args[2], "3")
                Path(args[args.index("-D") + 1], "ocr_recovery_report.json").write_text(
                    json.dumps({"doc_results": {"fda483-1": "named_no_gain"}}), encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, json.dumps(runs), "")
        with patch.object(cr, "_gh", side_effect=gh):
            got = cr._default_result_loader("grm-fda483-ocr-recovery.yml", cr._iso(NOW))
        self.assertEqual(got, {"conclusion": "failure", "results": {"fda483-1": "named_no_gain"}})

    def test_result_files_match_the_workflows(self):
        root = Path(cr.__file__).resolve().parent / ".github" / "workflows"
        for wf, (artifact, name) in cr.RESULT_FILES.items():
            text = (root / wf).read_text(encoding="utf-8")
            self.assertRegex(text, rf"name: {artifact}\n", wf)
            self.assertIn(name, text, wf)
            self.assertRegex(text, r"(?m)^run-name: .*\[by:\{0\}\].*inputs\.requested_by", wf)
        body = (root / cr.FDA483_BODY.workflow).read_text(encoding="utf-8")
        self.assertIn(f"group: {cr.FDA483_BODY.group}", body)
        for name in cr.dispatch_inputs("fda483", ["x"], {}, True, cr.FDA483_BODY):
            self.assertRegex(body, rf"\n      {name}:\n")
        self.assertIn(cr.BODY_SWITCH + ": ${{ vars." + cr.BODY_SWITCH + " || 'false' }}",
                      (root / "grm-completeness-refill.yml").read_text(encoding="utf-8"))


class StateTest(unittest.TestCase):
    def test_stale_reconcile_is_ignored(self):
        payload, state = cr.run_pass(NOW, reconcile=reconcile(src("wl", "missed", ["wl-1"]), day="2026-11-26"),
                                     fields=None, prev_state=None, apply=False, workdir=Path("."),
                                     reconciler=lambda keys: None)
        self.assertEqual(state["sources"], {})
        self.assertEqual(payload["lines"], [])

    def test_resolved_ids_drop_first_seen(self):
        state = cr.carry_state(None, DAY)
        cr.absorb(NOW, state, cr.observe(reconcile(src("wl", "missed", ["a", "b"])), None))
        cr.absorb(NOW, state, cr.observe(reconcile(src("wl", "missed", ["b"])), None))
        self.assertEqual(state["sources"]["wl"]["first_seen"], {"b": DAY})

    def test_contract_keys_map_to_paths(self):
        seen = cr.observe(None, fields(fda_wl=["w"], mfds_gmp=["g"], ema=["e"]))
        self.assertEqual(set(seen), {"wl", "mfds_gmp"})

    def test_paths_point_to_existing_workflows(self):
        root = Path(cr.__file__).resolve().parent / ".github" / "workflows"
        for key, path in cr.PATHS.items():
            if path.kind == "dispatch":
                text = (root / path.workflow).read_text(encoding="utf-8")
                self.assertIn(f"group: {path.group}", text, key)
                for name in cr.dispatch_inputs(key, ["x"], {"missed": {"x": {"published": "2026-11-26"}}}, True):
                    self.assertRegex(text, rf"\n      {name}:\n", f"{key}: 워크플로에 입력 {name} 없음")


class MainTest(unittest.TestCase):
    def test_main_dry_run_writes_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = Path(tmp, "r.json")
            rec.write_text(json.dumps(reconcile(src("ema", "missed", ["ema-1"]))), encoding="utf-8")
            outs = {n: str(Path(tmp, n)) for n in ("s.json", "p.json", "p.md")}
            with patch.object(cr, "now_kst", return_value=NOW), patch("sys.stdout"):
                code = cr.main(["--reconcile", str(rec), "--out-state", outs["s.json"],
                                "--json", outs["p.json"], "--report", outs["p.md"]])
            self.assertEqual(code, 0)
            payload = json.loads(Path(outs["p.json"]).read_text(encoding="utf-8"))
            self.assertEqual(payload["lines"][0]["state"], cr.HUMAN)
            self.assertIn("사람 필요", Path(outs["p.md"]).read_text(encoding="utf-8"))
            state = json.loads(Path(outs["s.json"]).read_text(encoding="utf-8"))
            self.assertEqual(state["schema"], cr.SCHEMA)


if __name__ == "__main__":
    unittest.main()
