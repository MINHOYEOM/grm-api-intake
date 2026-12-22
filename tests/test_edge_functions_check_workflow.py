"""PR 단계 Edge Function 타입 검사 workflow 가 배포 workflow 와 어긋나지 않게 묶는다.

2026-12-22 #2374 의 TS2345 는 PR CI 를 통과하고 main push 뒤 Admin Backend Deploy 의 deno check 에서야
드러났다. grm-edge-functions-check.yml 이 PR 에서 같은 검사를 돌린다. 파일 목록·deno 버전·액션 핀이
배포 쪽과 갈라지면 PR 검사가 배포 검사를 대신하지 못하므로 여기서 막는다.
"""

from pathlib import Path
import re
import unittest

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows"
CHECK = WF / "grm-edge-functions-check.yml"
DEPLOY = WF / "grm-admin-backend-deploy.yml"

FILE = re.compile(r"^\s*(supabase/functions/[\w./-]+\.ts)\s*\\?\s*$", re.M)
USES = re.compile(r"uses:\s*(\S+)")
DENO_VER = re.compile(r"deno-version:\s*(\S+)")


def _read(p):
    return p.read_text(encoding="utf-8")


class EdgeFunctionsCheckWorkflowTest(unittest.TestCase):
    def test_runs_on_pull_request_for_functions(self):
        text = _read(CHECK)
        self.assertIn("pull_request:", text)
        self.assertIn("'supabase/functions/**'", text)
        self.assertNotIn("push:", text)
        self.assertNotIn("secrets.", text)

    def test_same_files_as_deploy(self):
        check_files = FILE.findall(_read(CHECK))
        deploy_files = FILE.findall(_read(DEPLOY))
        self.assertTrue(deploy_files)
        self.assertEqual(check_files, deploy_files)

    def test_same_deno_and_actions_as_deploy(self):
        check, deploy = _read(CHECK), _read(DEPLOY)
        self.assertEqual(DENO_VER.findall(check), DENO_VER.findall(deploy)[:1])
        deploy_uses = set(USES.findall(deploy))
        for use in USES.findall(check):
            self.assertIn(use, deploy_uses)
        self.assertIn('deno check "$file"', check)


if __name__ == "__main__":
    unittest.main()
