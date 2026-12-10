"""월간 집계본 갱신 워크플로가 sitemap 골든을 같이 재동결하는지(배선) 고정한다.

/findings/citations/ 의 sitemap lastmod 가 web/data/fda_citations.json 의 as_of 에서 나오므로,
데이터만 커밋하면 PR 의 CI(test_render 골든)가 매달 빨개진다.
"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF = os.path.join(ROOT, ".github", "workflows", "grm-fda-citations-snapshot.yml")


class SnapshotWorkflowFreezeTest(unittest.TestCase):
    def setUp(self):
        with open(WF, encoding="utf-8") as fh:
            self.wf = fh.read()

    def test_freeze_runs_after_data_copy_and_before_commit(self):
        copy = self.wf.index('cp "$RUNNER_TEMP/fda_citations.new.json" "$DATA_PATH"')
        freeze = self.wf.index("python web/tests/test_render.py --freeze")
        commit = self.wf.index('git commit -m "chore: refresh FDA citations snapshot"')
        self.assertLess(copy, freeze)
        self.assertLess(freeze, commit)

    def test_goldens_are_staged_with_data(self):
        self.assertIn('git add -- "$DATA_PATH" web/tests/golden', self.wf)


if __name__ == "__main__":
    unittest.main()
