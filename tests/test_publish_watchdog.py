"""발행 워치독 판정 로직 테스트 — 멱등·유한·기동조건·경보조건 계약 고정.

이 로직이 워크플로 bash 에 남아 있으면 검증할 방법이 배포뿐이라, 판정만 순수 함수로
분리했다(publish_watchdog.py). 여기서 고정하는 계약이 곧 자가 복구의 안전 계약이다.
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import publish_watchdog as w  # noqa: E402


class DecideDispatchIdempotencyTest(unittest.TestCase):
    """멱등 — 이미 결과가 있으면 절대 기동하지 않는다."""

    def test_delta_exists_blocks_dispatch(self):
        ok, reason = w.decide_dispatch(delta_exists=True, publish_pr_exists=False,
                                       dispatches_today=0)
        self.assertFalse(ok)
        self.assertIn("이관 완료", reason)

    def test_publish_pr_exists_blocks_dispatch(self):
        # 델타가 없어 보여도 발행 PR 이 있으면 조립까지 끝난 것 — 기동 금지.
        ok, reason = w.decide_dispatch(delta_exists=False, publish_pr_exists=True,
                                       dispatches_today=0)
        self.assertFalse(ok)
        self.assertIn("발행 PR", reason)

    def test_both_present_blocks_dispatch(self):
        ok, _ = w.decide_dispatch(delta_exists=True, publish_pr_exists=True,
                                  dispatches_today=0)
        self.assertFalse(ok)

    def test_repeated_calls_after_recovery_stay_blocked(self):
        # 복구된 뒤 남은 회차들이 다시 때리지 않는지(워치독 3회 구조의 핵심).
        for n in range(3):
            ok, _ = w.decide_dispatch(delta_exists=True, publish_pr_exists=False,
                                      dispatches_today=n)
            self.assertFalse(ok)


class DecideDispatchCapTest(unittest.TestCase):
    """유한 — 상한을 넘겨 계속 때리지 않는다."""

    def test_dispatches_below_cap_allowed(self):
        ok, reason = w.decide_dispatch(False, False, dispatches_today=0, cap=2)
        self.assertTrue(ok)
        self.assertIn("1/2", reason)
        ok, reason = w.decide_dispatch(False, False, dispatches_today=1, cap=2)
        self.assertTrue(ok)
        self.assertIn("2/2", reason)

    def test_at_cap_blocks(self):
        ok, reason = w.decide_dispatch(False, False, dispatches_today=2, cap=2)
        self.assertFalse(ok)
        self.assertIn("상한", reason)

    def test_over_cap_blocks(self):
        ok, _ = w.decide_dispatch(False, False, dispatches_today=99, cap=2)
        self.assertFalse(ok)

    def test_watchdog_three_runs_never_exceed_cap(self):
        """워치독이 3회 도는 최악의 주(브릿지가 매번 실패)에도 기동은 상한까지만."""
        dispatched = 0
        for _ in range(3):
            ok, _ = w.decide_dispatch(False, False, dispatches_today=dispatched,
                                      cap=w.DEFAULT_DISPATCH_CAP)
            if ok:
                dispatched += 1
        self.assertEqual(dispatched, w.DEFAULT_DISPATCH_CAP)

    def test_human_dispatches_count_toward_cap(self):
        # 사람이 이미 2회 손으로 돌린 주에는 워치독이 더 얹지 않는다.
        ok, _ = w.decide_dispatch(False, False, dispatches_today=2)
        self.assertFalse(ok)


class DecideDispatchTriggerTest(unittest.TestCase):
    """기동 조건 — 부재일 때만 기동한다."""

    def test_missing_both_triggers(self):
        ok, reason = w.decide_dispatch(False, False, 0)
        self.assertTrue(ok)
        self.assertIn("부재", reason)


class DecideEscalateTest(unittest.TestCase):
    """경보 조건 — 과알림 0 과 침묵 방지 사이의 계약."""

    def test_normal_no_escalation(self):
        """정상 = 델타가 있고 **발행 PR 까지** 있는 것.

        2026-09-03 정정: 종전 이 테스트는 `delta_exists=True` 만으로 정상이라 단언했고,
        그 전제가 곧 사각지대였다(감사 실측 6주 중 4주는 델타만 있고 조립이 실패한 주).
        발행이 끝났다는 증거는 델타가 아니라 발행 PR 이므로 그것을 정상 조건으로 쓴다.
        """
        ok, _ = w.decide_escalate(delta_exists=True, recovered=False, kst_hour=13,
                                  publish_pr_exists=True)
        self.assertFalse(ok)

    def test_delta_without_publish_pr_escalates(self):
        """델타는 있는데 발행 PR 이 없다 = 조립 실패. 이 조합이 종전엔 초록이었다.

        실측 근거: 07-26·08-03·08-09·08-16 네 주가 이 상태였고 워치독은 매번
        "델타 정상 — 경보 없음" 을 찍었다(런 31986188073 로그).
        """
        ok, reason = w.decide_escalate(delta_exists=True, recovered=False, kst_hour=14,
                                       publish_pr_exists=False)
        self.assertTrue(ok)
        self.assertIn("발행 PR 부재", reason)

    def test_delta_without_pr_stays_quiet_early(self):
        # 델타 push 직후 조립이 도는 중일 수 있다 — 이른 회차는 기존 규율대로 침묵.
        ok, reason = w.decide_escalate(delta_exists=True, recovered=False, kst_hour=13)
        self.assertFalse(ok)
        self.assertIn("이른 회차", reason)

    def test_assemble_recovery_suppresses_alarm(self):
        ok, reason = w.decide_escalate(delta_exists=True, recovered=False, kst_hour=14,
                                       assemble_recovered=True)
        self.assertFalse(ok)
        self.assertIn("기록", reason)

    def test_recovered_no_escalation(self):
        ok, reason = w.decide_escalate(delta_exists=False, recovered=True, kst_hour=14)
        self.assertFalse(ok)
        self.assertIn("기록", reason)

    def test_early_run_stays_quiet(self):
        # 13:43 회차 — 편집팀 반납 직후라 이관이 늦은 경우와 구분 불가하므로 경보하지 않는다.
        ok, reason = w.decide_escalate(delta_exists=False, recovered=False, kst_hour=13)
        self.assertFalse(ok)
        self.assertIn("이른 회차", reason)

    def test_late_run_escalates(self):
        for hour in (14, 16):
            ok, _ = w.decide_escalate(delta_exists=False, recovered=False, kst_hour=hour)
            self.assertTrue(ok, f"{hour}시에는 경보해야 한다")

    def test_boundary_hour_escalates(self):
        # 경계값(quiet_before_hour 와 같은 시각)은 경보 쪽 — 미만일 때만 조용하다.
        ok, _ = w.decide_escalate(False, False, kst_hour=w.DEFAULT_QUIET_BEFORE_KST_HOUR)
        self.assertTrue(ok)

    def test_scheduled_slots_behaviour(self):
        """실제 크론 3회차(13/14/16 KST)에서 최악의 주 = 경보 2회(첫 회차는 침묵)."""
        alarms = [w.decide_escalate(False, False, h)[0] for h in (13, 14, 16)]
        self.assertEqual(alarms, [False, True, True])

    def test_publish_pr_suppresses_alarm(self):
        """발행 PR 이 있으면 델타가 안 보여도 경보하지 않는다(오탐 가드).

        2026-07-20 시뮬레이션에서 발견: 기동은 발행 PR 로 막으면서 경보는 안 막아,
        발행이 정상 완료된 주에 "델타 없음" 경보가 뜨는 조합이 있었다.
        """
        ok, reason = w.decide_escalate(delta_exists=False, recovered=False, kst_hour=14,
                                       publish_pr_exists=True)
        self.assertFalse(ok)
        self.assertIn("발행 PR", reason)

    def test_dispatch_and_escalate_agree_on_publish_pr(self):
        # 같은 사실(발행 PR 존재)에 대해 기동·경보가 엇갈리지 않아야 한다.
        d, _ = w.decide_dispatch(delta_exists=False, publish_pr_exists=True, dispatches_today=0)
        e, _ = w.decide_escalate(delta_exists=False, recovered=False, kst_hour=14,
                                 publish_pr_exists=True)
        self.assertFalse(d)
        self.assertFalse(e)


class DecideAssembleTest(unittest.TestCase):
    """조립 재기동 조건 — 브릿지 기동으로는 닿지 않는 사각지대의 복구 레인."""

    def test_delta_without_pr_triggers_assemble(self):
        ok, reason = w.decide_assemble(delta_exists=True, publish_pr_exists=False,
                                       kst_hour=14, assembles_today=0)
        self.assertTrue(ok)
        self.assertIn("발행 PR 부재", reason)

    def test_publish_pr_blocks_assemble(self):
        ok, reason = w.decide_assemble(True, True, 14, 0)
        self.assertFalse(ok)
        self.assertIn("조립 완료", reason)

    def test_no_delta_is_bridge_lane(self):
        # 델타가 없으면 조립할 입력 자체가 없다 — 브릿지 판정이 맡는다.
        ok, reason = w.decide_assemble(False, False, 14, 0)
        self.assertFalse(ok)
        self.assertIn("델타 부재", reason)

    def test_early_run_does_not_reassemble(self):
        ok, reason = w.decide_assemble(True, False, 9, 0)
        self.assertFalse(ok)
        self.assertIn("이른 회차", reason)

    def test_cap_is_one(self):
        # 조립 실패는 결정론적일 수 있어 한 번만 재시도한다.
        self.assertEqual(w.DEFAULT_ASSEMBLE_CAP, 1)
        ok, reason = w.decide_assemble(True, False, 14, assembles_today=1)
        self.assertFalse(ok)
        self.assertIn("상한", reason)

    def test_bridge_lane_ignores_this_case(self):
        """같은 사실에 두 레인이 겹치지 않는지 — 델타 존재 시 브릿지는 안 돌고 조립이 돈다."""
        d, _ = w.decide_dispatch(delta_exists=True, publish_pr_exists=False, dispatches_today=0)
        a, _ = w.decide_assemble(delta_exists=True, publish_pr_exists=False,
                                 kst_hour=14, assembles_today=0)
        self.assertFalse(d)
        self.assertTrue(a)


class NonAsciiOutputTest(unittest.TestCase):
    """사유 문자열의 비ASCII(—)가 cp949 stdout 에서 죽지 않는지.

    2026-07-20 로컬 시뮬레이션에서 발견한 잠복 결함. Actions(UTF-8 리눅스)에서는 재현되지
    않지만, 이 저장소 개발환경은 Windows 라 로컬 실행 시 UnicodeEncodeError 로 죽었고,
    워크플로의 `set -e` 가 그 실패를 스텝 실패로 올려 **복구가 시작조차 못 한다**.
    """

    def test_reasons_encode_under_cp949_stdout(self):
        import io
        import contextlib
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp949", errors="strict")
        with contextlib.redirect_stdout(stream):
            rc = w.main(["dispatch"])          # 사유에 em dash 포함
        self.assertEqual(rc, 0)

    def test_all_reasons_are_utf8_safe(self):
        # 모든 분기의 사유가 출력 가능한지(문자열 자체 검증).
        reasons = [
            w.decide_dispatch(True, False, 0)[1], w.decide_dispatch(False, True, 0)[1],
            w.decide_dispatch(False, False, 9, 2)[1], w.decide_dispatch(False, False, 0)[1],
            w.decide_escalate(True, False, 14)[1], w.decide_escalate(False, True, 14)[1],
            w.decide_escalate(False, False, 9)[1], w.decide_escalate(False, False, 14)[1],
            w.decide_escalate(False, False, 14, publish_pr_exists=True)[1],
            w.decide_escalate(True, False, 9)[1],
            w.decide_escalate(True, False, 14, assemble_recovered=True)[1],
            w.decide_assemble(True, False, 14, 0)[1], w.decide_assemble(True, True, 14, 0)[1],
            w.decide_assemble(False, False, 14, 0)[1], w.decide_assemble(True, False, 9, 0)[1],
            w.decide_assemble(True, False, 14, 1)[1],
        ]
        for r in reasons:
            self.assertTrue(r.strip())
            self.assertNotIn("\n", r)
            r.encode("utf-8")


class CliContractTest(unittest.TestCase):
    """워크플로가 쓰는 CLI 계약 — key=value 출력·항상 exit 0."""

    def _run(self, argv):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = w.main(argv)
        return rc, dict(line.split("=", 1) for line in buf.getvalue().strip().splitlines())

    def test_dispatch_cli_true(self):
        rc, out = self._run(["dispatch", "--dispatches-today", "0"])
        self.assertEqual(rc, 0)
        self.assertEqual(out["dispatch"], "true")

    def test_dispatch_cli_blocked_by_delta(self):
        rc, out = self._run(["dispatch", "--delta-exists"])
        self.assertEqual(rc, 0)
        self.assertEqual(out["dispatch"], "false")

    def test_dispatch_cli_blocked_by_publish_pr(self):
        _, out = self._run(["dispatch", "--publish-pr-exists"])
        self.assertEqual(out["dispatch"], "false")

    def test_escalate_cli(self):
        _, out = self._run(["escalate", "--kst-hour", "14"])
        self.assertEqual(out["escalate"], "true")
        _, out = self._run(["escalate", "--kst-hour", "9"])
        self.assertEqual(out["escalate"], "false")
        _, out = self._run(["escalate", "--kst-hour", "14", "--recovered"])
        self.assertEqual(out["escalate"], "false")

    def test_reason_is_single_line(self):
        # 사유에 줄바꿈이 섞이면 GITHUB_OUTPUT 파싱이 깨진다.
        for argv in (["dispatch"], ["escalate", "--kst-hour", "14"]):
            _, out = self._run(argv)
            for v in out.values():
                self.assertNotIn("\n", v)


class MonitorOnlyTest(unittest.TestCase):
    """[2026-12-28] 예약 보완기가 대신 띄운 감시는 어떤 상태에서도 발행 단계를 기동하지 않는다."""

    WF = (Path(w.__file__).parent / ".github/workflows/grm-publish-watchdog.yml").read_text(encoding="utf-8")

    def test_never_starts_a_publish_step(self):
        for delta in (False, True):
            for pr in (False, True):
                for n in range(4):
                    self.assertFalse(w.decide_dispatch(delta, pr, n, monitor_only=True)[0])
                    for hour in range(24):
                        self.assertFalse(w.decide_assemble(delta, pr, hour, n, monitor_only=True)[0])

    def test_alarm_verdict_is_the_same_as_a_failed_recovery(self):
        for delta in (False, True):
            for pr in (False, True):
                for hour in range(24):
                    self.assertEqual(w.decide_escalate(delta, False, hour, publish_pr_exists=pr, monitor_only=True)[0],
                                     w.decide_escalate(delta, False, hour, publish_pr_exists=pr)[0])
        self.assertNotIn("자가 복구 실패", w.decide_escalate(False, False, 16, monitor_only=True)[1])

    def test_every_starting_step_is_closed_in_monitor_only(self):
        steps = self.WF.split("\n      - ")
        starts = [s for s in steps if re.search(r"(?m)^\s+(?:if ! )?gh workflow run|/dispatches|createWorkflowDispatch|createDispatchEvent", s)]
        self.assertEqual(len(starts), 2)            # 브릿지·조립. 늘면 여기서 다시 판단한다
        for s in starts:
            self.assertRegex(s, r"\n        if: [^\n]*&& github\.event\.inputs\.monitor_only != 'true'\n")
        self.assertEqual(self.WF.count("ARGS+=(--monitor-only)"), self.WF.count("python publish_watchdog.py "))

    def test_watchdog_has_no_mail_path(self):
        self.assertNotRegex(self.WF.lower(), r"brevo|smtp|newsletter")
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", self.WF)), set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
