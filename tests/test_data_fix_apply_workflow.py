"""grm-data-fix-apply.yml 가드 — 수동 전용·미리보기 기본·apply 때 백업 필수·실패를 삼키지 않음."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WF = (ROOT / ".github/workflows/grm-data-fix-apply.yml").read_text(encoding="utf-8")


class DataFixApplyWorkflowTest(unittest.TestCase):
    def test_dispatch_only(self):
        self.assertIn("workflow_dispatch:", WF)
        for trigger in ("schedule:", "push:", "pull_request:", "workflow_run:"):
            self.assertNotIn("\n  " + trigger, WF)

    def test_preview_is_default_and_apply_carries_backup(self):
        self.assertIn("default: preview", WF)
        self.assertEqual(WF.count("--apply"), 1)
        self.assertIn("args+=(--apply --backup data_fix_backup.json)", WF)
        self.assertIn('if [[ "$MODE" == "apply" ]]; then', WF)

    def test_fixed_plan_file(self):
        self.assertIn("python raw_row_repair.py docs/specs/data_fix_2026-12-24.json", WF)
        self.assertTrue((ROOT / "docs/specs/data_fix_2026-12-24.json").exists())

    def test_failures_are_not_swallowed(self):
        self.assertIn("set -o pipefail", WF)
        self.assertNotIn("continue-on-error", WF)
        self.assertNotIn("|| true", WF)

    def test_service_key_comes_from_secrets_only(self):
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}", WF)
        self.assertIn("contents: read", WF)


if __name__ == "__main__":
    unittest.main()
