"""구독 폭탄 경보 — 경로 빈칸 비율 판정(뮤테이션 검증 대상)."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import signup_path_alarm as sa  # noqa: E402

NOW = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)


def c(i, created, path=None):
    a = {"DOUBLE_OPT-IN": "1"}
    if path:
        a["SIGNUP_PATH"] = path
    return {"id": i, "email": f"user{i}@example.com", "createdAt": created, "attributes": a}


class Evaluate(unittest.TestCase):
    def test_burst_of_blank_paths_alarms(self):
        rows = [c(i, "2026-12-04T15:00:00+01:00") for i in range(3)] + [c(9, "2026-12-04T16:00:00+01:00", "/")]
        r = sa.evaluate(rows, now=NOW)
        self.assertEqual((r["new"], r["blank_path"], r["verdict"]), (4, 3, "alarm"))

    def test_normal_signups_ok(self):
        rows = [c(i, "2026-12-04T15:00:00+01:00", "/glossary/") for i in range(4)]
        self.assertEqual(sa.evaluate(rows, now=NOW)["verdict"], "ok")

    def test_too_few_new_is_ok(self):
        rows = [c(1, "2026-12-04T15:00:00+01:00"), c(2, "2026-12-04T15:10:00+01:00")]
        self.assertEqual(sa.evaluate(rows, now=NOW)["verdict"], "ok")

    def test_old_contacts_outside_window_ignored(self):
        rows = [c(i, "2026-12-01T15:00:00+01:00") for i in range(5)]
        r = sa.evaluate(rows, now=NOW)
        self.assertEqual((r["new"], r["verdict"]), (0, "ok"))

    def test_result_has_no_address(self):
        rows = [c(i, "2026-12-04T15:00:00+01:00") for i in range(3)]
        out = str(sa.evaluate(rows, now=NOW))
        self.assertNotIn("@", out)
        self.assertNotIn("***", out)


if __name__ == "__main__":
    unittest.main()
