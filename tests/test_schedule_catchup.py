"""예약 지각 보완기 — 예약 전수 분류·대상 정합·판정 시험."""
from __future__ import annotations

import base64
import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import schedule_catchup as sc  # noqa: E402

WF_DIR = os.path.join(ROOT, ".github", "workflows")
UTC = timezone.utc


def _read(name: str) -> str:
    with open(os.path.join(WF_DIR, name), encoding="utf-8") as fh:
        return fh.read()


def workflow_crons(name: str) -> tuple[str, ...]:
    """on.schedule 의 cron 목록 — 보완기가 시행 시각을 읽을 때 쓰는 것과 같은 함수로 읽는다."""
    return sc.schedule_crons(_read(name))


def has_workflow_schedule(name: str) -> bool:
    """on 블록에서 schedule 키를 찾는다. cron 값의 표기 방식과 무관하다."""
    for block in re.split(r"(?m)^(?=[^\s#])", _read(name)):
        trigger = re.match(r"""^(?:on|'on'|"on")[ \t]*:""", block)
        if trigger:
            return bool(re.search(r"""(?m)(?:^[ \t]+|[{,][ \t]*)(?:schedule|'schedule'|"schedule")[ \t]*:""",
                                  block[trigger.end():]))
    return False


def workflow_name(name: str) -> str:
    m = re.search(r"^name:\s*(.+?)\s*$", _read(name), re.M)
    return m.group(1).strip().strip("'\"") if m else ""


def entry_scripts(name: str) -> set[str]:
    """워크플로가 `python X.py` / `python -m X` 로 실행하는 루트 모듈."""
    found = set(re.findall(r"python3?\s+(?:-m\s+)?([A-Za-z_]\w*)(?:\.py)?\b", _read(name)))
    return {m for m in found if os.path.exists(os.path.join(ROOT, m + ".py"))}


def direct_imports(mod: str) -> set[str]:
    with open(os.path.join(ROOT, mod + ".py"), encoding="utf-8") as fh:
        text = fh.read()
    out: set[str] = set()
    for a, b in re.findall(r"^\s*(?:from\s+(\w+)\s+import|import\s+([\w, ]+))", text, re.M):
        for n in (a or b).split(","):
            out.add(n.strip().split(" ")[0])
    return out


def hits_fda(name: str) -> bool:
    """진입 스크립트가 FDA 요청 모듈이거나 그것을 직접 import 하면 FDA 계열."""
    fetch = set(sc.FDA_FETCH_MODULES)
    return any(m in fetch or direct_imports(m) & fetch for m in entry_scripts(name))


def run(event: str, created: datetime, status: str = "completed", conclusion: str = "success",
        actor: str = "someone", title: str = "") -> dict:
    out = {"event": event, "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": status,
           "conclusion": conclusion, "triggering_actor": {"login": actor}, "html_url": "u"}
    if title:
        out["display_title"] = title
    return out


BODY = next(t for t in sc.TARGETS if t.workflow == "grm-fda483-body-full-backfill.yml")
INTAKE = next(t for t in sc.TARGETS if t.workflow == "grm-intake.yml")
OCR = next(t for t in sc.TARGETS if t.workflow == "grm-fda483-ocr-recovery.yml")
EN_DEMAND = "grm-en-search-demand-refresh.yml"


class TargetsMatchWorkflows(unittest.TestCase):
    def test_every_scheduled_workflow_is_classified(self):
        scheduled = {name for name in os.listdir(WF_DIR)
                     if name.endswith((".yml", ".yaml")) and has_workflow_schedule(name)}
        self.assertSetEqual(scheduled, set(sc.CRON_AUDIT),
                            "새 예약은 CRON_AUDIT 에 분류·근거를 적고, 사라진 예약은 표에서 빼라")
        for name, (category, reason) in sc.CRON_AUDIT.items():
            with self.subTest(name):
                self.assertIn(category, {"A", "B", "C", "D"})
                self.assertTrue(reason.strip())

    def test_targets_match_data_gap_category(self):
        data_gaps = {name for name, (category, _) in sc.CRON_AUDIT.items() if category == "A"}
        self.assertSetEqual({t.workflow for t in sc.TARGETS}, data_gaps)

    def test_every_target_cron_equals_workflow_schedule(self):
        for t in sc.TARGETS:
            with self.subTest(t.workflow):
                self.assertTrue(os.path.exists(os.path.join(WF_DIR, t.workflow)), "워크플로 파일 없음")
                self.assertEqual(tuple(sorted(t.crons)), tuple(sorted(workflow_crons(t.workflow))),
                                 "TARGETS 의 cron 과 워크플로 on.schedule 이 어긋났다 — 둘을 같이 고쳐라")

    def test_every_target_accepts_dispatch_with_its_inputs(self):
        for t in sc.TARGETS:
            with self.subTest(t.workflow):
                text = _read(t.workflow)
                self.assertIn("workflow_dispatch", text)
                for key in sc.APPLY_INPUTS.get(t.workflow, sc.CHECK_INPUTS.get(t.workflow, {})):
                    self.assertRegex(text, rf"(?m)^      {re.escape(key)}:\s*$", f"dispatch 입력 {key} 없음")

    def test_targets_are_unique_and_parse(self):
        names = [t.workflow for t in sc.TARGETS]
        self.assertEqual(len(names), len(set(names)))
        for t in sc.TARGETS:
            for c in t.crons:
                sc.Cron.parse(c)
            self.assertGreater(t.grace_min, 0)
            self.assertGreater(t.max_late_min, t.grace_min)

    def test_outbound_send_is_never_a_target_or_allowed(self):
        outbound = {"grm-newsletter-send.yml", "grm-ops-decision-mail.yml", "grm-watchlist-notify.yml",
                    "grm-clause-watch-notify.yml", "grm-member-alert-mail.yml"}
        names = {t.workflow for t in sc.TARGETS}
        self.assertEqual(outbound.intersection(names | sc.APPLY_INPUTS.keys() | sc.CHECK_INPUTS.keys()), set())

    def test_only_approved_targets_can_apply(self):
        self.assertEqual(sc.APPLY_INPUTS.keys(),
                         {BODY.workflow, "grm-db-backup.yml", OCR.workflow, EN_DEMAND, INTAKE.workflow})
        self.assertTrue(sc.APPLY_INPUTS.keys().isdisjoint(sc.CHECK_INPUTS))
        self.assertLessEqual(sc.APPLY_INPUTS.keys() | sc.CHECK_INPUTS.keys(), {t.workflow for t in sc.TARGETS})

    def test_wakeup_paths_point_at_real_workflows(self):
        text = _read("grm-schedule-catchup.yml")
        block = text.split("workflow_run:", 1)[1].split("types:", 1)[0]
        listed = re.findall(r'-\s*"([^"]+)"', block)
        real = {workflow_name(n) for n in os.listdir(WF_DIR) if n.endswith(".yml")}
        self.assertGreaterEqual(len(listed), 2)
        for n in listed:
            self.assertIn(n, real, f"workflow_run 이 가리키는 워크플로 이름이 없다: {n}")
        # 예약에만 기대지 않는다 — 이벤트로 도는 CI 를 반드시 포함
        self.assertIn(workflow_name("grm-ci.yml"), listed)
        self.assertTrue(workflow_crons("grm-schedule-catchup.yml"))

    def test_fda_host_flag_matches_workflow_code(self):
        for t in sc.TARGETS:
            with self.subTest(t.workflow):
                self.assertEqual(t.fda_host, hits_fda(t.workflow),
                                 f"fda_host 분류가 워크플로 코드와 다르다(진입 스크립트 {sorted(entry_scripts(t.workflow))})")

    def test_fda_fetch_modules_really_call_www_fda_gov(self):
        for m in sc.FDA_FETCH_MODULES:
            with open(os.path.join(ROOT, m + ".py"), encoding="utf-8") as fh:
                self.assertIn("www.fda.gov", fh.read(), m)

    def test_known_fda_families(self):
        fda = {t.workflow for t in sc.TARGETS if t.fda_host}
        self.assertEqual(fda, {"grm-intake.yml", "grm-fda483-body-full-backfill.yml", "grm-fda483-ocr-recovery.yml"})

    def test_intake_is_a_capped_target(self):
        self.assertEqual((INTAKE.dispatch_cap, INTAKE.cap_window_min), (1, 12 * 60))
        self.assertEqual(sc.TARGETS[0].workflow, "grm-intake.yml")   # FDA 계열 우선순위: 수집 먼저

    def test_catchup_itself_is_not_a_target(self):
        self.assertNotIn("grm-schedule-catchup.yml", {t.workflow for t in sc.TARGETS})


class CronParse(unittest.TestCase):
    def test_lists_ranges_steps(self):
        c = sc.Cron.parse("7,37 0-5 * * 1")
        self.assertTrue(c.matches(datetime(2026, 11, 23, 4, 37, tzinfo=UTC)))     # 월
        self.assertFalse(c.matches(datetime(2026, 11, 24, 4, 37, tzinfo=UTC)))    # 화
        s = sc.Cron.parse("41 */6 * * *")
        self.assertEqual(sorted(s.hours), [0, 6, 12, 18])

    def test_sunday_zero_and_seven(self):
        sun = datetime(2026, 11, 22, 22, 7, tzinfo=UTC)
        self.assertTrue(sc.Cron.parse("7 22 * * 0").matches(sun))
        self.assertTrue(sc.Cron.parse("7 22 * * 7").matches(sun))

    def test_latest_slot(self):
        now = datetime(2026, 11, 24, 1, 30, tzinfo=UTC)
        self.assertEqual(sc.latest_slot(["7 13 * * *"], now, 24 * 60), datetime(2026, 11, 23, 13, 7, tzinfo=UTC))
        self.assertIsNone(sc.latest_slot(["7 13 * * *"], now, 60))

    def test_bad_cron(self):
        with self.assertRaises(ValueError):
            sc.Cron.parse("7 13 * *")
        with self.assertRaises(ValueError):
            sc.Cron.parse("61 13 * * *")


class Decide(unittest.TestCase):
    slot = datetime(2026, 11, 23, 13, 7, tzinfo=UTC)

    def test_11_23_missing_run_dispatches_with_schedule_inputs(self):
        now = datetime(2026, 11, 24, 1, 20, tzinfo=UTC)          # 실제 사고: 이튿날까지 기록 없음
        d = sc.decide(BODY, now, [run("schedule", datetime(2026, 11, 22, 20, 17, tzinfo=UTC))])
        self.assertEqual(d.action, "dispatch")
        self.assertEqual(d.slot, self.slot)
        self.assertEqual(d.inputs, {"apply": "true", "since": "2026-10-09", "ocr_page_budget": "1500"})

    def test_11_24_ocr_gap_dispatches_approved_recovery(self):
        slot = datetime(2026, 11, 24, 23, 37, tzinfo=UTC)
        d = sc.decide(OCR, slot + timedelta(hours=2), [])
        self.assertEqual((d.action, d.slot), ("dispatch", slot))
        self.assertEqual(d.inputs, {"apply": "true", "mode": "recoverable", "target": "all", "ocr_page_budget": "600"})

    def test_within_grace_does_nothing(self):
        d = sc.decide(BODY, self.slot + timedelta(minutes=60), [])
        self.assertEqual(d.action, "not-due")       # 허용 지각 안 — 전날 슬롯은 보완 기한 밖

    def test_late_schedule_run_counts(self):
        now = self.slot + timedelta(hours=8)
        d = sc.decide(BODY, now, [run("schedule", self.slot + timedelta(hours=7), status="in_progress")])
        self.assertEqual(d.action, "ok")

    def test_own_dispatch_makes_it_idempotent(self):
        now = self.slot + timedelta(hours=3)
        d = sc.decide(BODY, now, [run("workflow_dispatch", self.slot + timedelta(hours=2), status="queued",
                                      conclusion=None, actor=sc.BOT_LOGIN)])
        self.assertEqual(d.action, "ok")

    def test_failed_catchup_run_alarms_but_does_not_redispatch(self):
        now = self.slot + timedelta(hours=3)
        d = sc.decide(BODY, now, [run("workflow_dispatch", self.slot + timedelta(hours=2),
                                      conclusion="failure", actor=sc.BOT_LOGIN)])
        self.assertEqual(d.action, "alarm-failed")

    def test_failed_schedule_run_is_left_to_its_own_alarm(self):
        now = self.slot + timedelta(hours=3)
        d = sc.decide(BODY, now, [run("schedule", self.slot + timedelta(minutes=5), conclusion="failure")])
        self.assertEqual(d.action, "ok")

    def test_run_before_slot_does_not_cover(self):
        now = self.slot + timedelta(hours=2)
        d = sc.decide(BODY, now, [run("workflow_dispatch", self.slot - timedelta(minutes=1))])
        self.assertEqual(d.action, "dispatch")

    def test_other_events_do_not_cover(self):
        now = self.slot + timedelta(hours=2)
        d = sc.decide(BODY, now, [run("push", self.slot + timedelta(minutes=10))])
        self.assertEqual(d.action, "dispatch")

    def test_too_old_slot_is_left_alone(self):
        weekly = sc.Target("x.yml", ("0 0 * * 1",), 30, 120)
        self.assertEqual(sc.decide(weekly, datetime(2026, 11, 23, 2, 0, tzinfo=UTC), []).action, "late")
        self.assertEqual(sc.decide(weekly, datetime(2026, 11, 23, 2, 31, tzinfo=UTC), []).action, "not-due")

    def test_disabled_workflow_is_not_dispatched(self):
        d = sc.decide(BODY, self.slot + timedelta(hours=2), [], state="disabled_manually")
        self.assertEqual(d.action, "disabled")

    def test_monday_stranded_pr_slot(self):
        stranded = next(t for t in sc.TARGETS if t.workflow == "grm-stranded-batch-pr.yml")
        now = datetime(2026, 11, 23, 9, 50, tzinfo=UTC)          # 월 08:41Z 슬롯 + 69분
        d = sc.decide(stranded, now, [run("schedule", datetime(2026, 11, 23, 7, 40, tzinfo=UTC))])
        self.assertEqual((d.action, d.slot, d.inputs), ("late", datetime(2026, 11, 23, 8, 41, tzinfo=UTC), {}))


class EnSearchDemandWeekly(unittest.TestCase):
    """화요일 영문 허용목록 PR 은 빠진 주를 건너뛰지 않는다(12-15 첫 화요일 예약 미발화)."""

    def setUp(self):
        self.target = next(t for t in sc.TARGETS if t.workflow == EN_DEMAND)
        self.slot = datetime(2026, 12, 15, 1, 41, tzinfo=UTC)

    def test_classified_a_not_b(self):
        self.assertEqual(sc.CRON_AUDIT[EN_DEMAND][0], "A")

    def test_missed_tuesday_is_dispatched_same_day(self):
        d = sc.decide(self.target, self.slot + timedelta(hours=5), [])
        self.assertEqual((d.action, d.slot), ("dispatch", self.slot))

    def test_ran_on_time_is_left_alone(self):
        d = sc.decide(self.target, self.slot + timedelta(hours=5), [run("schedule", self.slot + timedelta(minutes=3))])
        self.assertEqual(d.action, "ok")

    def test_workflow_skips_when_refresh_pr_is_open(self):
        text = _read(EN_DEMAND)
        self.assertIn("automation/en-search-demand-", text)
        self.assertRegex(text, r"gh pr list --state open")
        for step in ("Build allowlist", "Create candidate branch", "Dispatch CI"):
            block = text.split("- name: " + step, 1)[1].split("- name:", 1)[0]
            self.assertIn("steps.open_pr.outputs.open == '0'", block, step)

    def test_workflow_never_auto_merges(self):
        self.assertNotRegex(_read(EN_DEMAND), r"gh pr merge|--auto|enable-auto-merge")



class FakeGH:
    def __init__(self, runs=None, state="active", fail_dispatch=False):
        self.runs, self.state, self.fail_dispatch = list(runs or []), state, fail_dispatch
        self.dispatched, self.alarms = [], []

    def workflow_state(self, wf):
        return self.state

    def runs_since(self, wf, since):
        return [r for r in self.runs if sc._ts(r["created_at"]) >= since]

    versions: list = []                          # 예약표가 바뀐 적 없음

    def cron_versions(self, wf, since, ref):
        if isinstance(self.versions, Exception):
            raise self.versions
        return self.versions

    def dispatch(self, wf, ref, inputs):
        if self.fail_dispatch:
            raise RuntimeError("403")
        self.dispatched.append((wf, ref, inputs))
        self.runs.append(run("workflow_dispatch", datetime.now(UTC), status="queued", actor=sc.BOT_LOGIN))

    def alarm(self, marker, text):
        if any(m == marker for m, _ in self.alarms):
            return "이슈 #1 이미 표기됨"
        self.alarms.append((marker, text))
        return "이슈 #1 댓글"


class RunAll(unittest.TestCase):
    now = datetime(2026, 11, 24, 1, 20, tzinfo=UTC)
    before = run("schedule", datetime(2026, 11, 23, 12, 0, tzinfo=UTC))      # 앞 슬롯은 정상 — 11-23 13:07 만 빈다

    def test_dispatch_once_then_idempotent(self):
        gh = FakeGH([self.before])
        sc.run_all(gh, self.now, ref="main", dry_run=False, targets=[BODY], sleeper=lambda s: None, log=lambda m: None)
        self.assertEqual(len(gh.dispatched), 1)
        self.assertEqual(gh.alarms, [])          # 보완 기동은 지각 기록일 뿐 — 이슈에 적지 않는다
        # 다음 보완기 실행 — 방금 만든 실행이 슬롯을 덮는다
        gh.runs[-1]["created_at"] = (self.now + timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sc.run_all(gh, self.now + timedelta(minutes=30), ref="main", dry_run=False, targets=[BODY],
                   sleeper=lambda s: None, log=lambda m: None)
        self.assertEqual(len(gh.dispatched), 1)

    def test_dry_run_never_writes(self):
        gh = FakeGH(fail_dispatch=True)
        ds = sc.run_all(gh, self.now, ref="main", dry_run=True, targets=[BODY], sleeper=lambda s: None, log=lambda m: None)
        self.assertEqual((ds[0].action, gh.dispatched, gh.alarms), ("dispatch", [], []))

    def test_dispatch_failure_alarms_once_per_slot(self):
        gh = FakeGH([self.before], fail_dispatch=True)
        a = sc.run_all(gh, self.now, ref="main", dry_run=False, targets=[BODY], sleeper=lambda s: None, log=lambda m: None)
        b = sc.run_all(gh, self.now + timedelta(minutes=30), ref="main", dry_run=False, targets=[BODY],
                       sleeper=lambda s: None, log=lambda m: None)
        self.assertEqual(a[0].action, "alarm-dispatch-failed")
        self.assertTrue(a[0].alerted)
        self.assertFalse(b[0].alerted)
        self.assertEqual(len(gh.alarms), 1)
        self.assertIn("grm-fda483-body-full-backfill.yml:2026-11-23T13:07Z", gh.alarms[0][0])

    def test_missing_slots_use_only_the_workflow_policy(self):
        cases = {
            "grm-intake.yml": ("2026-11-23T18:17Z", {}, "apply"),
            "grm-delta-bridge.yml": ("2026-11-22T22:07Z", {"compare_only": "true", "publish_date": "2026-11-23"}, "점검"),
            "grm-mfds-gmp-cert-monthly.yml": ("2026-11-01T18:40Z", {"mode": "dry-run"}, "점검"),
            "grm-rum-analytics.yml": ("2026-11-23T04:30Z", {"probe": "true"}, "점검"),
            "grm-stranded-batch-pr.yml": ("2026-11-23T08:41Z", None, "경보"),
            "grm-fda-citations-snapshot.yml": ("2026-11-02T16:47Z", None, "경보"),
            "grm-fda-citation-firms-refresh.yml": ("2026-11-02T16:13Z", None, "경보"),
            "grm-publish-watchdog.yml": ("2026-11-23T04:43Z", {"monitor_only": "true"}, "점검"),
            "grm-completeness-daily.yml": ("2026-11-23T14:07Z", None, "경보"),
            "grm-db-backup.yml": ("2026-11-22T20:37Z", {}, "apply"),
        }
        targets = {t.workflow: t for t in sc.TARGETS}
        self.assertEqual(cases.keys() - {"grm-db-backup.yml", "grm-intake.yml"}, targets.keys() - sc.APPLY_INPUTS.keys())
        for name, (stamp, inputs, mode) in cases.items():
            with self.subTest(name):
                target = targets[name]
                slot = sc._ts(stamp)
                now = slot + timedelta(minutes=target.grace_min)
                gh = FakeGH([run("schedule", slot - timedelta(minutes=1))])      # 앞 슬롯까지는 정상
                first = sc.run_all(gh, now, ref="main", dry_run=False, targets=[target],
                                   sleeper=lambda s: None, log=lambda m: None)
                self.assertEqual(gh.dispatched, [] if inputs is None else [(name, "main", inputs)])
                self.assertEqual((first[0].action, first[0].slot), ("late" if mode == "경보" else "dispatch", slot))
                self.assertEqual(gh.alarms, [])
                if gh.dispatched:
                    gh.runs[-1]["created_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
                again = sc.run_all(gh, now, ref="main", dry_run=False, targets=[target],
                                   sleeper=lambda s: None, log=lambda m: None)
                if mode == "점검":
                    self.assertEqual(again[0].action, "check-recorded")
                self.assertEqual(gh.alarms, [])


class LateVersusMissed(unittest.TestCase):
    """[2026-12-22] 단순 지각 = 초록·기록만 / 실제 누락·고장 = 빨강 + 이슈. 둘 중 어느 쪽도 다른 쪽으로 새면 안 된다."""

    targets = {t.workflow: t for t in sc.TARGETS}

    def tick(self, gh, now, name):
        with contextlib.redirect_stdout(io.StringIO()):
            return sc.main(["--summary", ""], gh=gh, now=now, targets=[self.targets[name]], sleeper=lambda s: None)

    def test_run_51005774025_79_minutes_late_is_green(self):
        slot = datetime(2026, 12, 22, 6, 41, tzinfo=UTC)
        gh = FakeGH([run("schedule", slot - timedelta(hours=1))])
        self.assertEqual(self.tick(gh, slot + timedelta(minutes=79), "grm-stranded-batch-pr.yml"), 0)
        self.assertEqual(gh.alarms, [])

    def test_missed_past_deadline_is_red_and_recorded_once(self):
        for name, target in self.targets.items():
            limit = target.miss_min or target.max_late_min
            slot = sc.latest_slot(target.crons, datetime(2026, 12, 16, tzinfo=UTC), 40 * 24 * 60)
            before = sc.latest_slot(target.crons, slot - timedelta(minutes=1), 40 * 24 * 60)
            with self.subTest(name):
                gh = FakeGH([run("schedule", before)])
                gh.dispatch = lambda *a: None                    # 요청은 받아들여졌지만 실행이 생기지 않는 경우
                now = slot + timedelta(minutes=limit)
                missed = sc.find_missed(target, now, gh.runs)
                self.assertEqual((missed.action, missed.slot), ("alarm-missed", slot))
                self.assertEqual(self.tick(gh, now, name), 1)
                self.assertEqual(len(gh.alarms), 1)
                self.assertIn("alarm-missed", gh.alarms[0][0])
                self.assertEqual(self.tick(gh, now + timedelta(minutes=5), name), 0)      # 같은 누락은 한 번만
                self.assertEqual(len(gh.alarms), 1)

    def test_check_run_does_not_hide_a_missing_real_run(self):
        """점검(dry-run) 보완이 성공해도 본작업이 안 돌았으면 누락이다."""
        for name in sc.CHECK_INPUTS:
            target = self.targets[name]
            slot = sc.latest_slot(target.crons, datetime(2026, 12, 16, tzinfo=UTC), 40 * 24 * 60)
            now = slot + timedelta(minutes=target.miss_min or target.max_late_min)
            check = run("workflow_dispatch", slot + timedelta(minutes=target.grace_min), actor=sc.BOT_LOGIN)
            with self.subTest(name):
                self.assertEqual(sc.find_missed(target, now, [check]).action, "alarm-missed")
                self.assertIsNone(sc.find_missed(target, now, [check, run("schedule", now)]))
                self.assertIsNone(sc.find_missed(target, now, [run("workflow_dispatch", now, actor="MINHOYEOM")]))

    def test_apply_catchup_run_covers_the_slot(self):
        slot = datetime(2026, 12, 21, 13, 7, tzinfo=UTC)
        covered = run("workflow_dispatch", slot + timedelta(hours=2), actor=sc.BOT_LOGIN)
        self.assertIsNone(sc.find_missed(BODY, slot + timedelta(hours=21), [covered]))

    def test_monday_publish_slots_have_a_shorter_deadline(self):
        ran_saturday = run("schedule", datetime(2026, 12, 19, 23, 0, tzinfo=UTC))
        monday_0719 = datetime(2026, 12, 20, 22, 19, tzinfo=UTC)
        self.assertEqual(sc.find_missed(INTAKE, monday_0719, [ran_saturday]).action, "alarm-missed")
        self.assertIsNone(sc.find_missed(INTAKE, monday_0719 + timedelta(days=1), [run("schedule", monday_0719)]))

    def test_half_hourly_slots_are_one_alarm(self):
        bridge = self.targets["grm-delta-bridge.yml"]
        gh = FakeGH([run("schedule", datetime(2026, 12, 14, 6, 0, tzinfo=UTC))])
        for h in range(3, 12):
            self.tick(gh, datetime(2026, 12, 21, h, 0, tzinfo=UTC), bridge.workflow)
        self.assertEqual([m for m, _ in gh.alarms if "alarm-missed" in m],
                         ["<!-- catchup:grm-delta-bridge.yml:2026-12-20T22:07Z:경보:alarm-missed -->"])

    def test_long_outage_is_raised_again_every_day(self):
        name = "grm-stranded-batch-pr.yml"
        gh = FakeGH([run("schedule", datetime(2026, 12, 15, 1, 0, tzinfo=UTC))])
        slot = datetime(2026, 12, 15, 6, 41, tzinfo=UTC)
        reds = [self.tick(gh, slot + timedelta(hours=12 + 6 * i), name) for i in range(8)]
        self.assertEqual(reds, [1, 0, 0, 0, 1, 0, 0, 0])

    def test_failed_catchup_run_is_red(self):
        slot = datetime(2026, 12, 21, 13, 7, tzinfo=UTC)
        gh = FakeGH([run("workflow_dispatch", slot + timedelta(hours=2), conclusion="failure", actor=sc.BOT_LOGIN)])
        self.assertEqual(self.tick(gh, slot + timedelta(hours=3), BODY.workflow), 1)
        self.assertIn("alarm-failed", gh.alarms[0][0])

    def test_disabled_workflow_is_red(self):
        gh = FakeGH(state="disabled_manually")
        self.assertEqual(self.tick(gh, datetime(2026, 12, 21, 16, 0, tzinfo=UTC), BODY.workflow), 1)
        self.assertEqual(len(gh.alarms), 1)

    def test_fault_that_cannot_be_written_to_the_issue_is_still_red(self):
        gh = FakeGH(state="disabled_manually")
        gh.alarm = mock.Mock(side_effect=RuntimeError("403"))
        self.assertEqual(self.tick(gh, datetime(2026, 12, 21, 16, 0, tzinfo=UTC), BODY.workflow), 1)

    def test_lookup_error_is_red(self):
        gh = FakeGH()
        gh.runs_since = mock.Mock(side_effect=RuntimeError("500"))
        self.assertEqual(self.tick(gh, datetime(2026, 12, 21, 16, 0, tzinfo=UTC), BODY.workflow), 1)


class NewScheduleIsNotRetroactive(unittest.TestCase):
    """[2026-12-23] #2460 이 07:11Z 에 새 cron 을 넣자 8분 뒤 이틀 전 월요일 슬롯을 누락으로 알렸다(이슈 2105)."""
    NAME = "grm-publish-watchdog.yml"
    OLD, NEW = ("13 0,2,4 * * 1",), ("43 4,5,7 * * 1",)
    MERGED = datetime(2026, 12, 23, 7, 11, 6, tzinfo=UTC)
    TARGET = sc.Target(NAME, NEW, 60, 6 * 60)
    LAST = run("schedule", datetime(2026, 12, 21, 5, 21, 12, tzinfo=UTC))        # run 50734559098

    def tick(self, now, *, runs=None, versions=None, target=None, fail_dispatch=False):
        gh = FakeGH([self.LAST] if runs is None else runs, fail_dispatch=fail_dispatch)
        gh.versions = [(None, self.OLD), (self.MERGED, self.NEW)] if versions is None else versions
        out, env = io.StringIO(), {"GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "x"}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            code = sc.main(["--summary", ""], gh=gh, now=now, targets=[target or self.TARGET], sleeper=lambda s: None)
        return code, gh, out.getvalue()

    def test_slot_before_the_new_cron_reached_main_is_not_judged(self):
        for now in (datetime(2026, 12, 23, 7, 19, tzinfo=UTC), datetime(2026, 12, 23, 12, 5, tzinfo=UTC)):
            with self.subTest(now=now):
                code, gh, _ = self.tick(now)
                self.assertEqual((code, gh.alarms), (0, []))

    def test_without_the_history_the_same_ticks_were_red(self):
        code, gh, _ = self.tick(datetime(2026, 12, 23, 7, 19, tzinfo=UTC), versions=[])
        self.assertEqual(code, 1)
        self.assertIn("2026-12-21T05:43Z", gh.alarms[0][0])

    def test_missed_slot_after_the_change_is_red(self):
        code, gh, _ = self.tick(datetime(2026, 12, 28, 13, 50, tzinfo=UTC))
        self.assertEqual(code, 1)
        self.assertEqual(len(gh.alarms), 1)
        self.assertIn(f"{self.NAME}:2026-12-28T04:43Z:경보:alarm-missed", gh.alarms[0][0])

    def test_run_after_the_change_is_green(self):
        done = run("schedule", datetime(2026, 12, 28, 7, 50, tzinfo=UTC))
        code, gh, _ = self.tick(datetime(2026, 12, 28, 13, 50, tzinfo=UTC), runs=[self.LAST, done])
        self.assertEqual((code, gh.alarms), (0, []))

    def test_history_lookup_failure_keeps_the_alarm(self):
        code, gh, log = self.tick(datetime(2026, 12, 28, 13, 50, tzinfo=UTC), versions=RuntimeError("502"))
        self.assertEqual((code, len(gh.alarms)), (1, 1))
        self.assertIn("예약표 이력 조회 실패", log)

    def test_edit_that_keeps_the_cron_does_not_restart_the_clock(self):
        """주석만 고친 커밋이 그 전의 진짜 누락을 가리면 안 된다."""
        edited = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
        code, gh, _ = self.tick(datetime(2026, 12, 28, 13, 50, tzinfo=UTC),
                                versions=[(None, self.NEW), (edited, self.NEW)])
        self.assertEqual((code, len(gh.alarms)), (1, 1))

    def test_adding_one_cron_does_not_excuse_the_others(self):
        target = sc.Target("grm-intake.yml", ("17 18 * * *", "19 16 * * 0"), 240, 18 * 60, fda_host=True)
        added = datetime(2026, 12, 23, 7, 0, tzinfo=UTC)
        code, gh, _ = self.tick(datetime(2026, 12, 23, 13, 0, tzinfo=UTC), runs=[], target=target,
                                versions=[(None, ("17 18 * * *",)), (added, target.crons)])
        self.assertEqual(code, 1)
        self.assertIn("alarm-missed", gh.alarms[0][0])

    def test_new_cron_does_not_dispatch_for_an_earlier_slot(self):
        target = sc.Target(BODY.workflow, ("7 5 * * *",), 90, 20 * 60, fda_host=True)
        now, merged = datetime(2026, 12, 23, 7, 19, tzinfo=UTC), datetime(2026, 12, 23, 7, 0, tzinfo=UTC)
        _, gh, _ = self.tick(now, runs=[], target=target, versions=[(None, BODY.crons), (merged, target.crons)])
        self.assertEqual((gh.dispatched, gh.alarms), ([], []))
        _, gh, _ = self.tick(now + timedelta(days=1), runs=[], target=target,
                             versions=[(None, BODY.crons), (merged, target.crons)])
        self.assertEqual(len(gh.dispatched), 1)

    def test_readded_cron_counts_from_its_last_return(self):
        a, b = datetime(2026, 12, 20, tzinfo=UTC), datetime(2026, 12, 22, tzinfo=UTC)
        self.assertEqual(sc.cron_since(self.NEW, [(None, self.NEW), (a, self.OLD), (b, self.NEW)]), {self.NEW[0]: b})
        self.assertEqual(sc.cron_since(self.NEW, [(None, self.NEW), (a, self.NEW)]), {})
        self.assertEqual(sc.cron_since(self.NEW, []), {})

    def test_github_history_is_read_from_the_workflow_file(self):
        def body(crons):
            text = "on:\n  schedule:\n    # - cron: '1 1 * * *'\n" + "".join(f"    - cron: '{c}'\n" for c in crons) + "jobs:\n"
            return {"content": base64.b64encode(text.encode()).decode()}
        path = f".github/workflows/{self.NAME}"
        commit = {"sha": "new", "parents": [{"sha": "old"}], "commit": {"committer": {"date": "2026-12-23T07:11:06Z"}}}
        answers = {f"/contents/{path}?ref=old": body(self.OLD), f"/contents/{path}?ref=new": body(self.NEW)}
        gh, seen = sc.GitHub("o/r", "t"), []

        def call(method, url, _body=None):
            seen.append(url)
            return [commit] if url.startswith("/commits?") else answers[url]
        with mock.patch.object(gh, "call", side_effect=call):
            got = gh.cron_versions(self.NAME, datetime(2026, 12, 16, tzinfo=UTC), "main")
        self.assertEqual(got, [(None, self.OLD), (self.MERGED, self.NEW)])
        self.assertIn(f"path={path}&sha=main&since=2026-12-16T00:00:00Z", seen[0])


class RunsRequestedByOtherBots(unittest.TestCase):
    """[2026-12-22] 재수집 봇이 요청한 실행(51093997738)의 실패가 이미 성공한 슬롯의 보완 실패로 적혔다(이슈 2105)."""
    slot = datetime(2026, 12, 21, 23, 37, tzinfo=UTC)
    now = datetime(2026, 12, 22, 15, 35, tzinfo=UTC)
    TITLE = "GRM FDA 483 OCR Recovery"
    own_ok = run("workflow_dispatch", datetime(2026, 12, 22, 1, 34, tzinfo=UTC), actor=sc.BOT_LOGIN, title=TITLE)
    own_failed = run("workflow_dispatch", datetime(2026, 12, 22, 1, 34, tzinfo=UTC), conclusion="failure",
                     actor=sc.BOT_LOGIN, title=TITLE)
    scheduled = run("schedule", datetime(2026, 12, 22, 4, 10, tzinfo=UTC), title=TITLE)
    before = run("schedule", datetime(2026, 12, 21, 2, 37, tzinfo=UTC), title=TITLE)

    def refill(self, conclusion="failure", who="completeness-refill"):
        return run("workflow_dispatch", datetime(2026, 12, 22, 15, 19, tzinfo=UTC), conclusion=conclusion,
                   actor=sc.BOT_LOGIN, title=f"{self.TITLE} [by:{who}]")

    def tick(self, runs, gh=None):
        gh = gh or FakeGH(runs)
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "x"}), \
                contextlib.redirect_stdout(io.StringIO()):
            return sc.main(["--summary", ""], gh=gh, now=self.now, targets=[OCR], sleeper=lambda s: None), gh

    def test_other_bots_failure_is_red_under_its_own_name(self):
        for who in ("completeness-refill", "fda-coverage-gate"):
            with self.subTest(who):
                code, gh = self.tick([self.before, self.own_ok, self.scheduled, self.refill(who=who)])
                self.assertEqual((code, len(gh.alarms), gh.dispatched), (1, 1, []))
                marker, text = gh.alarms[0]
                self.assertIn("2026-12-22T15:19Z:경보:alarm-request-failed", marker)
                self.assertIn(f"{who} 가 요청한 실행이 failure", text)
                self.assertNotIn("보완 실행", text)
                self.assertNotIn("슬롯", text)
                self.assertEqual(self.tick([], gh)[0], 0)             # 같은 실패는 한 번만
                self.assertEqual(len(gh.alarms), 1)

    def test_own_failure_is_still_a_catchup_failure(self):
        code, gh = self.tick([self.before, self.own_failed])
        self.assertEqual((code, len(gh.alarms)), (1, 1))
        self.assertIn("2026-12-21T23:37Z:apply:alarm-failed", gh.alarms[0][0])
        self.assertIn("보완 실행이 failure", gh.alarms[0][1])

    def test_other_bots_success_does_not_hide_own_failure(self):
        code, gh = self.tick([self.before, self.own_failed, self.refill("success")])
        self.assertEqual((code, len(gh.alarms)), (1, 1))
        self.assertIn(":alarm-failed", gh.alarms[0][0])

    def test_both_failures_are_two_records(self):
        _, gh = self.tick([self.before, self.own_failed, self.refill()])
        self.assertEqual(sorted(m.rsplit(":", 1)[1] for m, _ in gh.alarms),
                         ["alarm-failed -->", "alarm-request-failed -->"])

    def test_requested_run_does_not_cover_the_slot(self):
        """지목 문서만 다시 읽은 실행이 그날 회수를 대신한 것으로 치면 진짜 누락이 가려진다."""
        code, gh = self.tick([self.before, self.refill("success")])
        self.assertEqual((code, len(gh.dispatched)), (0, 1))
        missed = sc.find_missed(OCR, self.slot + timedelta(minutes=OCR.max_late_min + 1),
                                [self.before, self.refill("success")])
        self.assertEqual((missed.action, missed.slot), ("alarm-missed", self.slot))

    def test_every_automatic_caller_names_itself(self):
        """이름을 안 넘기는 호출이 생기면 그 실패가 다시 보완 실패로 적힌다."""
        import completeness_refill
        name = OCR.workflow
        self.assertRegex(_read(name), r"(?m)^run-name: .*\[by:\{0\}\].*inputs\.requested_by")
        self.assertRegex(_read(name), r"(?m)^      requested_by:\s*$")
        sent = completeness_refill.dispatch_inputs("fda483", ["fda483-1"], {}, True)
        self.assertEqual(sc._requester({"display_title": f"[by:{sent['requested_by']}]"}), "completeness-refill")
        callers = set()
        for wf in os.listdir(WF_DIR):
            for m in re.finditer(rf"(?m)^\s*(?:if !?\s*)?gh workflow run {re.escape(name)}((?:.*\\\n)*.*)", _read(wf)):
                callers.add(wf)
                self.assertRegex(m.group(1), r"-f requested_by=[\w-]+", wf)
        self.assertEqual(callers, {"grm-fda-coverage-gate.yml"})


class IntakeCap(unittest.TestCase):
    slot = datetime(2026, 11, 23, 18, 17, tzinfo=UTC)

    def test_11_23_intake_gap_dispatches(self):
        now = datetime(2026, 11, 23, 22, 30, tzinfo=UTC)      # 슬롯 + 4h13m, 실행 없음(실사고)
        d = sc.decide(INTAKE, now, [run("schedule", datetime(2026, 11, 22, 23, 37, tzinfo=UTC))])
        self.assertEqual((d.action, d.slot, d.inputs), ("dispatch", self.slot, {}))

    def test_within_four_hours_waits_for_late_schedule(self):
        d = sc.decide(INTAKE, self.slot + timedelta(hours=3, minutes=50), [])
        self.assertNotEqual(d.action, "dispatch")

    def test_manual_dispatch_within_12h_caps(self):
        now = datetime(2026, 11, 23, 22, 30, tzinfo=UTC)
        manual = run("workflow_dispatch", self.slot - timedelta(hours=2))     # 슬롯 전 사람 수동 실행
        d = sc.decide(INTAKE, now, [manual])
        self.assertEqual(d.action, "capped")

    def test_old_manual_dispatch_does_not_cap(self):
        now = datetime(2026, 11, 23, 22, 30, tzinfo=UTC)
        d = sc.decide(INTAKE, now, [run("workflow_dispatch", now - timedelta(hours=13))])
        self.assertEqual(d.action, "dispatch")

    def test_sunday_monday_slots(self):
        now = datetime(2026, 11, 29, 20, 30, tzinfo=UTC)      # 일 16:19Z 슬롯 + 4h11m
        d = sc.decide(INTAKE, now, [])
        self.assertEqual((d.action, d.slot), ("dispatch", datetime(2026, 11, 29, 16, 19, tzinfo=UTC)))


class PartialAndDryRuns(unittest.TestCase):
    """12-22 01:05 KST sources="who ema" 수동 실행이 12시간 상한에 걸려 그날 03:17 슬롯 보완이 멈췄다."""
    slot = datetime(2026, 12, 22, 18, 17, tzinfo=UTC)
    now = datetime(2026, 12, 22, 22, 30, tzinfo=UTC)
    PARTIAL = "GRM API Intake (Daily) [partial] who ema"
    DRY = "GRM API Intake (Daily) [dry-run]"

    def test_12_22_partial_manual_run_does_not_cap(self):
        manual = run("workflow_dispatch", datetime(2026, 12, 22, 16, 5, tzinfo=UTC), title=self.PARTIAL)
        d = sc.decide(INTAKE, self.now, [manual])
        self.assertEqual((d.action, d.slot), ("dispatch", self.slot))

    def test_manual_dry_run_does_not_cap(self):
        manual = run("workflow_dispatch", self.slot - timedelta(hours=2), title=self.DRY)
        self.assertEqual(sc.decide(INTAKE, self.now, [manual]).action, "dispatch")

    def test_full_manual_run_still_caps(self):
        manual = run("workflow_dispatch", self.slot - timedelta(hours=2), title="GRM API Intake (Daily)")
        self.assertEqual(sc.decide(INTAKE, self.now, [manual]).action, "capped")

    def test_partial_run_after_slot_is_not_the_days_collection(self):
        after = run("workflow_dispatch", self.slot + timedelta(minutes=30), title=self.PARTIAL)
        self.assertEqual(sc.decide(INTAKE, self.now, [after]).action, "dispatch")
        dry = run("workflow_dispatch", self.slot + timedelta(minutes=30), title=self.DRY)
        self.assertEqual(sc.decide(INTAKE, self.now, [dry]).action, "dispatch")

    def test_partial_run_does_not_hide_a_missed_slot(self):
        late = self.slot + timedelta(hours=19)
        runs = [run("workflow_dispatch", self.slot + timedelta(hours=1), title=self.PARTIAL)]
        d = sc.find_missed(INTAKE, late, runs)
        self.assertIsNotNone(d)
        self.assertEqual(d.action, "alarm-missed")
        self.assertIsNone(sc.find_missed(INTAKE, late, [run("workflow_dispatch", self.slot + timedelta(hours=1))]))

    def test_bot_dry_run_is_not_the_days_collection(self):
        """12-29 전에는 보완기의 점검 실행이 슬롯을 덮었다. 이제 수집은 본 수집만 슬롯을 덮고 상한에 든다."""
        dry = run("workflow_dispatch", self.slot + timedelta(hours=4), actor=sc.BOT_LOGIN, title=self.DRY)
        self.assertEqual(sc.decide(INTAKE, self.now, [dry]).action, "dispatch")

    def test_intake_run_name_carries_both_marks(self):
        m = re.search(r"^run-name:\s*(.+)$", _read("grm-intake.yml"), re.M)
        self.assertIsNotNone(m, "grm-intake.yml 에 run-name 이 없다 — 보완기가 부분·dry 실행을 가를 수 없다")
        expr = m.group(1)
        self.assertIn(sc.PARTIAL_RUN_MARK, expr)
        self.assertIn(sc.DRY_RUN_MARK, expr)
        self.assertIn("inputs.sources", expr)
        self.assertIn("inputs.dry_run", expr)
        self.assertIn(workflow_name("grm-intake.yml"), expr)   # 예약 실행 이름은 워크플로 이름 그대로


class FdaGate(unittest.TestCase):
    now = datetime(2026, 11, 24, 3, 30, tzinfo=UTC)

    def _gh(self, extra=None):
        gh = FakeGH(runs=extra or [run("schedule", datetime(2026, 11, 23, 12, 0, tzinfo=UTC))])
        return gh

    def test_only_one_fda_dispatch_per_tick(self):
        gh = self._gh()
        ds = sc.run_all(gh, self.now, ref="main", dry_run=False, targets=[BODY, OCR, INTAKE],
                        sleeper=lambda s: None, log=lambda m: None)
        acts = {d.workflow: d.action for d in ds}
        self.assertEqual(len(gh.dispatched), 1)
        self.assertEqual(list(acts.values()).count("dispatch"), 1)
        self.assertGreaterEqual(list(acts.values()).count("deferred"), 1)

    def test_priority_follows_targets_order(self):
        planned = [(t, sc.Decision(t.workflow, "dispatch")) for t in (INTAKE, BODY, OCR)]
        sc.gate_fda(planned, [])
        self.assertEqual([d.action for _, d in planned], ["dispatch", "deferred", "deferred"])

    def test_running_fda_job_defers_all(self):
        planned = [(t, sc.Decision(t.workflow, "dispatch")) for t in (BODY, OCR)]
        sc.gate_fda(planned, ["grm-intake.yml"])
        self.assertEqual([d.action for _, d in planned], ["deferred", "deferred"])

    def test_non_fda_targets_are_not_gated(self):
        stranded = next(t for t in sc.TARGETS if t.workflow == "grm-stranded-batch-pr.yml")
        planned = [(BODY, sc.Decision(BODY.workflow, "dispatch")), (stranded, sc.Decision(stranded.workflow, "dispatch"))]
        sc.gate_fda(planned, ["grm-intake.yml"])
        self.assertEqual([d.action for _, d in planned], ["deferred", "dispatch"])

    def test_in_progress_intake_run_blocks_body_full(self):
        busy = run("schedule", self.now - timedelta(minutes=5), status="in_progress")
        gh = FakeGH(runs=[busy])
        # 같은 FakeGH 가 모든 워크플로에 같은 runs 를 돌려주므로, BODY 슬롯(11-23 13:07)은 이 실행이 덮지 않게 이전 시각으로
        busy["created_at"] = "2026-11-23T12:00:00Z"
        ds = sc.run_all(gh, self.now, ref="main", dry_run=False, targets=[INTAKE, BODY],
                        sleeper=lambda s: None, log=lambda m: None)
        self.assertEqual(gh.dispatched, [])
        self.assertIn("deferred", [d.action for d in ds])



INTAKE_NAME = "GRM API Intake (Daily)"


def intake(rid: int, event: str, created: datetime, **kw) -> dict:
    return {**run(event, created, title=kw.pop("title", INTAKE_NAME), **kw), "id": rid, "head_branch": "main"}


class RealIntakeCatchup(unittest.TestCase):
    """[2026-12-29] 보완기는 본 수집을 띄우고, 그 수집은 12시간 상한과 FDA 수동 실행 셈에 든다."""
    slot = datetime(2026, 12, 28, 18, 17, tzinfo=UTC)      # 화요일(KST) 회차

    def test_bot_intake_counts_toward_the_cap(self):
        before = intake(1, "workflow_dispatch", self.slot - timedelta(hours=2), actor=sc.BOT_LOGIN)
        self.assertEqual(sc.decide(INTAKE, self.slot + timedelta(hours=5), [before]).action, "capped")

    def test_bot_intake_covers_the_slot_and_failure_is_an_alarm(self):
        now = self.slot + timedelta(hours=6)
        ok = intake(1, "workflow_dispatch", self.slot + timedelta(hours=5), actor=sc.BOT_LOGIN)
        self.assertEqual(sc.decide(INTAKE, now, [ok]).action, "ok")
        self.assertIsNone(sc.find_missed(INTAKE, self.slot + timedelta(hours=19), [ok]))
        bad = {**ok, "conclusion": "failure"}
        self.assertEqual(sc.decide(INTAKE, now, [bad]).action, "alarm-failed")

    def test_manual_run_warning_counts_bot_intake(self):
        with open(os.path.join(ROOT, ".github", "scripts", "fda_manual_run_warning.py"), encoding="utf-8") as fh:
            text = fh.read()
        block = text.split("WORKFLOWS = (", 1)[1].split(")", 1)[0]
        listed = {n + ".yml" for n in re.findall(r'"([^"]+)"', block)}
        self.assertIn(INTAKE.workflow, listed)
        self.assertNotIn("actor", text)                    # 누가 띄웠는지 가리지 않고 센다
        # 진행 중 판정이 보는 범위와 이 목록이 같다
        self.assertEqual(listed, set(sc.FDA_NEIGHBORS) | {t.workflow for t in sc.TARGETS if t.fda_host})


class AlreadyCollected(unittest.TestCase):
    """늦게 온 예약은 그 회차의 본 수집이 성공했을 때만 끝낸다."""
    slot = datetime(2026, 12, 28, 18, 17, tzinfo=UTC)
    now = datetime(2026, 12, 29, 1, 0, tzinfo=UTC)         # 화 10:00 KST

    def hit(self, *runs, now=None):
        return sc.already_collected(now or self.now, list(runs), 99)

    def real(self, **kw):
        return intake(7, kw.pop("event", "workflow_dispatch"), kw.pop("at", self.slot + timedelta(hours=5)), **kw)

    def test_successful_real_run_is_enough_whoever_started_it(self):
        self.assertEqual(self.hit(self.real(actor=sc.BOT_LOGIN))["id"], 7)
        self.assertEqual(self.hit(self.real(actor="owner"))["id"], 7)

    def test_dry_partial_and_requested_runs_are_not_enough(self):
        for mark in ("[dry-run]", "[partial] who ema", "[by:some-bot]"):
            with self.subTest(mark):
                self.assertIsNone(self.hit(self.real(title=f"{INTAKE_NAME} {mark}")))

    def test_failed_cancelled_or_running_is_not_enough(self):
        for status, end in (("completed", "failure"), ("completed", "cancelled"), ("in_progress", None), ("queued", None)):
            with self.subTest(status=status, end=end):
                self.assertIsNone(self.hit(self.real(status=status, conclusion=end)))

    def test_run_before_the_slot_itself_or_on_a_branch_is_not_enough(self):
        self.assertIsNone(self.hit(self.real(at=self.slot - timedelta(minutes=1))))
        self.assertIsNone(self.hit({**self.real(event="schedule"), "id": 99}))
        self.assertIsNone(self.hit({**self.real(), "head_branch": "claude/x"}))

    def test_monday_kst_always_collects(self):
        slot = datetime(2026, 12, 27, 15, 7, tzinfo=UTC)
        done = self.real(at=slot + timedelta(minutes=5))
        for now in (slot + timedelta(hours=1), datetime(2026, 12, 27, 23, 0, tzinfo=UTC)):
            self.assertIsNone(self.hit(done, now=now))

    def test_schedule_arriving_after_midnight_kst_collects(self):
        self.assertIsNone(self.hit(self.real(), now=datetime(2026, 12, 29, 15, 30, tzinfo=UTC)))

    def _gate(self, gh):
        with tempfile.TemporaryDirectory() as d:
            out, summary = os.path.join(d, "o"), os.path.join(d, "s")
            with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": out}), contextlib.redirect_stdout(io.StringIO()):
                rc = sc.main(["--intake-gate", "99", "--summary", summary], gh=gh, now=self.now)
            read = lambda p: open(p, encoding="utf-8").read() if os.path.exists(p) else ""   # noqa: E731
            return rc, read(out), read(summary)

    def test_gate_writes_skip_and_summary(self):
        rc, out, summary = self._gate(FakeGH([self.real()]))
        self.assertEqual((rc, out), (0, "skip=true\n"))
        self.assertIn("이미 수집됨", summary)

    def test_gate_collects_when_it_cannot_tell(self):
        gh = FakeGH()
        gh.runs_since = mock.Mock(side_effect=OSError("down"))
        self.assertEqual(self._gate(gh), (0, "skip=false\n", ""))

    def test_workflow_skips_the_whole_collect_job(self):
        """건너뛴 실행에서 0건 경보·소스별 기록·이슈 닫기가 돌지 않으려면 그 단계가 전부 collect 잡 안에 있어야 한다."""
        jobs = _read("grm-intake.yml").split("\njobs:\n", 1)[1]
        self.assertEqual(re.findall(r"(?m)^  ([A-Za-z_-]+):$", jobs), ["gate", "collect"])
        gate, collect = jobs.split("\n  collect:\n", 1)
        self.assertIn("github.event_name == 'schedule' && github.run_attempt == 1", gate)
        self.assertIn("schedule_catchup.py --intake-gate", gate)
        self.assertIn("    needs: gate\n    if: ${{ !cancelled() && needs.gate.outputs.skip != 'true' }}\n", collect)
        # 원천 대조가 건너뛴 예약을 알아보는 잡 이름
        name = re.search(r"(?m)^    name: (.+)$", collect).group(1)
        rec = _read("grm-source-reconcile.yml")
        self.assertIn(f'.name == "{name}" and .conclusion == "skipped"', rec)
        self.assertEqual(rec.count("needs.source_run.outputs.skipped != 'true'"), 2)


class FollowUps(unittest.TestCase):
    """github.token 이 띄운 수집은 workflow_run 을 만들지 않는다 — 뒤따르는 작업을 보완기가 한 번씩 띄운다."""
    began = datetime(2026, 12, 28, 23, 0, tzinfo=UTC)
    now = datetime(2026, 12, 29, 0, 10, tzinfo=UTC)

    class GH(FakeGH):
        def __init__(self, by_wf):
            super().__init__()
            self.by = {k: list(v) for k, v in by_wf.items()}

        def runs_since(self, wf, since):
            return [r for r in self.by.get(wf, []) if sc._ts(r["created_at"]) >= since]

        def dispatch(self, wf, ref, inputs):
            self.dispatched.append((wf, inputs))
            self.by.setdefault(wf, []).append(run("workflow_dispatch", FollowUps.now, status="queued", actor=sc.BOT_LOGIN))

    def tick(self, gh):
        sc.run_all(gh, self.now, ref="main", dry_run=False, targets=[INTAKE], sleeper=lambda s: None, log=lambda m: None)
        return dict(gh.dispatched)

    def src(self, **kw):
        return intake(555, "workflow_dispatch", kw.pop("at", self.began), actor=kw.pop("actor", sc.BOT_LOGIN), **kw)

    def test_each_follow_up_starts_once(self):
        gh = self.GH({INTAKE.workflow: [self.src()]})
        got = self.tick(gh)
        self.assertEqual(got, {"grm-queue-handoff-mirror.yml": {"intake_run_id": "555"},
                               "grm-scaffold-mirror.yml": {"intake_run_id": "555"}, "grm-ops-status.yml": {},
                               "grm-mfds-signal-products.yml": {"intake_run_id": "555"}, "grm-source-reconcile.yml": {}})
        self.tick(gh)
        self.assertEqual(len(gh.dispatched), 5)

    def test_monday_run_also_starts_the_fda_coverage_gate(self):
        at = datetime(2026, 12, 27, 22, 30, tzinfo=UTC)
        plan = sc.follow_ups(self.GH({}), at + timedelta(hours=1), [self.src(at=at)])
        self.assertIn("grm-fda-coverage-gate.yml", [d.workflow for _, d in plan])

    def test_only_for_a_successful_real_run_started_by_the_bot(self):
        for kw in ({"actor": "owner"}, {"conclusion": "failure"}, {"status": "in_progress", "conclusion": None},
                   {"title": INTAKE_NAME + " [dry-run]"}, {"title": INTAKE_NAME + " [partial] who"},
                   {"at": self.now - timedelta(hours=13)}):
            with self.subTest(kw):
                self.assertEqual(sc.follow_ups(self.GH({}), self.now, [self.src(**kw)]), [])

    def test_wakeup_from_a_skipped_late_schedule_does_not_count(self):
        woke = run("workflow_run", self.now, actor="owner")
        gh = self.GH({INTAKE.workflow: [self.src()], "grm-queue-handoff-mirror.yml": [woke]})
        self.assertIn("grm-queue-handoff-mirror.yml", self.tick(gh))

    def test_fda_follow_up_waits_for_a_running_neighbor(self):
        busy = run("schedule", self.now - timedelta(minutes=9), status="in_progress")
        gh = self.GH({INTAKE.workflow: [self.src()], "grm-fda-import-alert.yml": [busy]})
        got = self.tick(gh)
        self.assertNotIn("grm-source-reconcile.yml", got)
        self.assertIn("grm-scaffold-mirror.yml", got)

    def test_intake_waits_for_a_running_neighbor(self):
        busy = run("schedule", self.now - timedelta(minutes=9), status="in_progress")
        for wf in sc.FDA_NEIGHBORS:
            with self.subTest(wf):
                self.assertEqual(self.tick(self.GH({wf: [busy]})), {})
        self.assertEqual(self.tick(self.GH({})), {INTAKE.workflow: {}})

    def test_list_matches_workflows_that_follow_intake(self):
        """수집 완료(workflow_run)로 도는 작업이 새로 생기면 여기서 드러난다."""
        follows = set()
        for n in os.listdir(WF_DIR):
            text = _read(n) if n.endswith(".yml") else ""
            m = re.search(r"(?ms)^  workflow_run:\n(.*?)^    types:", text)
            if m and re.search(r"[\"']" + re.escape(INTAKE_NAME) + r"[\"']", m.group(1)):
                follows.add(n)
        listed = {f.workflow for f in sc.FOLLOW_UPS}
        self.assertEqual(follows - {"grm-schedule-catchup.yml"}, listed | set(sc.FOLLOW_UP_EXEMPT))
        for f in sc.FOLLOW_UPS:
            text = _read(f.workflow)
            self.assertIn("workflow_dispatch:", text)
            self.assertEqual(f.needs_run_id, bool(re.search(r"(?m)^      intake_run_id:\s*$", text)), f.workflow)

    def test_no_new_secret_or_permission(self):
        text = _read("grm-schedule-catchup.yml")
        self.assertNotIn("secrets.", text)
        self.assertRegex(text, r"(?m)^  actions: write\b")


class AlarmIssueReuseTest(unittest.TestCase):
    def _github(self, listed):
        gh, posts = sc.GitHub("o/r", "t"), []

        def call(method, path, body=None):
            if method == "POST":
                posts.append((path, body))
                return {"number": 7}
            return [] if "/comments" in path else listed
        gh.call = call
        return gh, posts

    def test_second_alarm_in_same_run_comments_on_the_issue_just_made(self):
        # 목록 API 가 방금 만든 이슈를 아직 돌려주지 않는 상황(2104·2105)
        gh, posts = self._github([])
        self.assertEqual(gh.alarm("<!-- a -->", "하나"), "이슈 #7 생성")
        self.assertEqual(gh.alarm("<!-- b -->", "둘"), "이슈 #7 댓글")
        self.assertEqual(gh.alarm("<!-- a -->", "하나"), "이슈 #7 이미 표기됨")
        self.assertEqual([p for p, _ in posts], ["/issues", "/issues/7/comments"])

    def test_listed_open_issue_is_used(self):
        gh, posts = self._github([{"number": 3, "title": sc.ALARM_TITLE, "body": ""}])
        self.assertEqual(gh.alarm("<!-- a -->", "하나"), "이슈 #3 댓글")
        self.assertEqual([p for p, _ in posts], ["/issues/3/comments"])


if __name__ == "__main__":
    unittest.main()
