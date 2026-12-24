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

    PLANS = ("data_fix_2026-12-24.json", "data_fix_2026-12-24b.json")

    def test_fixed_plan_file(self):
        # 정정표는 선택지(choice)와 셸 case 두 곳에 적힌 파일만 — 자유 경로를 받지 않는다.
        self.assertIn('python raw_row_repair.py "docs/specs/$PLAN"', WF)
        self.assertIn("options: [" + ", ".join(self.PLANS) + "]", WF)
        self.assertIn("|".join(self.PLANS) + ") ;;", WF)
        self.assertIn("default: data_fix_2026-12-24.json", WF)
        for plan in self.PLANS:
            self.assertTrue((ROOT / "docs/specs" / plan).exists(), plan)

    def test_every_plan_loads(self):
        import sys
        sys.path.insert(0, str(ROOT))
        import raw_row_repair
        for plan in self.PLANS:
            loaded = raw_row_repair.load_plan(ROOT / "docs/specs" / plan)
            self.assertTrue(loaded["items"], plan)

    def test_failures_are_not_swallowed(self):
        self.assertIn("set -o pipefail", WF)
        self.assertNotIn("continue-on-error", WF)
        self.assertNotIn("|| true", WF)

    def test_service_key_comes_from_secrets_only(self):
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}", WF)
        self.assertIn("contents: read", WF)


if __name__ == "__main__":
    unittest.main()
