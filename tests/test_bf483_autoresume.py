import unittest
from datetime import datetime, timedelta, timezone

import bf483_autoresume as ar

U = timezone.utc
NOW = datetime(2026, 12, 2, 10, 0, tzinfo=U)  # 수요일 19:00 KST (조용한 창 아님)


def run(i, h_ago, blocked=False, concl="success", status="completed", targets=40):
    return ar.Run(i, status, concl, NOW - timedelta(hours=h_ago), blocked, targets)


class DecideTest(unittest.TestCase):
    def test_running_waits(self):
        self.assertEqual(ar.decide([run(2, 0, status="in_progress")], NOW)[0], "wait")

    def test_block_cooldown_then_small(self):
        self.assertEqual(ar.decide([run(1, 2, blocked=True)], NOW)[0], "wait")
        a, inp, _ = ar.decide([run(1, 7, blocked=True)], NOW)
        self.assertEqual((a, inp["limit"]), ("resume_small", "20"))

    def test_two_blocks_stop(self):
        self.assertEqual(ar.decide([run(2, 7, blocked=True), run(1, 20, blocked=True)], NOW)[0], "stop")

    def test_success_after_block_continues_normal(self):
        a, inp, _ = ar.decide([run(3, 2), run(2, 9, blocked=True)], NOW)
        self.assertEqual((a, inp["pdf_delay_s"]), ("resume", "60"))

    def test_success_gap_and_done(self):
        self.assertEqual(ar.decide([run(1, 0.5)], NOW)[0], "wait")
        self.assertEqual(ar.decide([run(1, 3, targets=0)], NOW)[0], "done")

    def test_daily_window_run_does_not_mean_backfill_done(self):
        daily = ar.Run(2, "completed", "success", NOW - timedelta(hours=2), False, 0, 0, "2026-10-18")
        full = run(1, 5)
        self.assertEqual(ar.decide([daily, full], NOW)[0], "resume")
        self.assertEqual(ar.decide([daily], NOW)[0], "wait")          # 전체 소급 기록이 없으면 스스로 시작하지 않는다
        daily.blocked = True
        self.assertEqual(ar.decide([daily, full], NOW)[0], "wait")    # 차단은 어느 회차든 쿨다운

    def test_no_progress_stops_instead_of_looping(self):
        stuck = ar.Run(1, "completed", "success", NOW - timedelta(hours=3), False, 7, 0)
        self.assertEqual(ar.decide([stuck], NOW)[0], "stop")
        moved = ar.Run(1, "completed", "success", NOW - timedelta(hours=3), False, 7, 3)
        self.assertEqual(ar.decide([moved], NOW)[0], "resume")

    def test_other_failure_stops(self):
        self.assertEqual(ar.decide([run(1, 3, concl="failure")], NOW)[0], "stop")

    def test_quiet_window(self):
        sun = datetime(2026, 12, 6, 13, 0, tzinfo=U)  # 일 22:00 KST
        self.assertTrue(ar.in_quiet_window(sun))
        r = ar.Run(1, "completed", "success", sun - timedelta(hours=3))
        self.assertEqual(ar.decide([r], sun)[0], "wait")


if __name__ == "__main__":
    unittest.main()
