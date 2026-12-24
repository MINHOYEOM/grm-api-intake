"""grm-intake-backfill.yml 가드 — 수동 전용·미리보기 기본·입력은 env 로만·실패를 삼키지 않음."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WF = (ROOT / ".github/workflows/grm-intake-backfill.yml").read_text(encoding="utf-8")


class IntakeBackfillWorkflowTest(unittest.TestCase):
    def test_dispatch_only(self):
        self.assertIn("workflow_dispatch:", WF)
        for trigger in ("schedule:", "push:", "pull_request:", "workflow_run:"):
            self.assertNotIn("\n  " + trigger, WF)

    def test_apply_defaults_false_and_flag_only_when_true(self):
        self.assertIn("default: false", WF)
        self.assertIn('if [[ "$APPLY" == "true" ]]; then', WF)
        self.assertEqual(WF.count("--apply"), 1)
        self.assertNotIn("--allow-recent", WF)   # 21일 이내 글은 이 워크플로로 넣지 않는다

    def test_inputs_reach_shell_only_through_env(self):
        run = WF.split("run: |", 1)[1]
        self.assertNotIn("${{ inputs.", run.split("- name:", 1)[0])

    def test_failures_are_not_swallowed(self):
        self.assertIn("set -o pipefail", WF)
        self.assertNotIn("continue-on-error", WF)
        self.assertNotIn("|| true", WF)

    def test_service_key_comes_from_secrets_only(self):
        self.assertIn("SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}", WF)

    def test_ids_file_is_confined_to_committed_specs(self):
        self.assertIn('"$IDS_FILE" != docs/specs/*', WF)
        self.assertIn('"$IDS_FILE" == *..*', WF)
        self.assertIn('args+=(--ids-file "$IDS_FILE")', WF)

    def test_mfds_choice_rides_the_kr_egress_proxy(self):
        self.assertIn("options: [hc, who, ema, mfds]", WF)
        self.assertIn("MFDS_HTTP_PROXY: ${{ secrets.MFDS_HTTP_PROXY }}", WF)


if __name__ == "__main__":
    unittest.main()
