"""[구글 개방 K1 2026-12-14] en_search_demand_refresh.py — 검색 착지 수요 → 영문 문서 구글 허용목록."""
from __future__ import annotations

import json
import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import en_search_demand_refresh as m  # noqa: E402


def _r(d, host, slug, v):
    return {"snap_date": d, "referer_host": host, "request_path": f"/en/findings/doc/{slug}/", "visits": v}


class BuildTest(unittest.TestCase):
    def test_search_hosts_only_window_threshold(self):
        rows = [
            _r("2026-12-10", "www.bing.com", "a", 2),
            _r("2026-12-10", "(direct)", "b", 9),                 # 직접은 수요가 아니다
            _r("2026-12-10", "teams.microsoft.com", "b", 9),
            _r("2026-12-10", "duckduckgo.com", "c", 1),           # 1회 → 미달
            _r("2026-12-11", "cn.bing.com", "c", 1),              # 합 2 → 통과
            _r("2026-10-01", "www.google.com", "d", 9),           # 창 밖
            {"snap_date": "2026-12-10", "referer_host": "www.bing.com",
             "request_path": "/en/findings/firm/x/", "visits": 9},  # 문서 아님
        ]
        snap = m.build_snapshot(rows, "2026-12-13")
        self.assertEqual(snap["slugs"], ["a", "c"])
        self.assertEqual(m.validate(snap), [])

    def test_cap_keeps_highest_demand(self):
        rows = [_r("2026-12-10", "www.bing.com", f"s{i:03d}", 2 + i) for i in range(80)]
        snap = m.build_snapshot(rows, "2026-12-13")
        self.assertEqual(len(snap["slugs"]), m.CAP)
        self.assertIn("s079", snap["slugs"])
        self.assertNotIn("s000", snap["slugs"])

    def test_serialized_file_has_no_visit_counts(self):
        snap = m.build_snapshot([_r("2026-12-10", "www.bing.com", "a", 7)], "2026-12-13")
        text = m.serialize(snap)
        self.assertEqual(json.loads(text), snap)
        self.assertNotIn("7", text.split('"slugs"')[1])


class MainTest(unittest.TestCase):
    def _run(self, rows, out):
        import os
        from unittest import mock
        # ★setdefault 로 심으면 같은 조의 뒤 테스트로 샌다(서비스 키가 생겨 test_site_probe 가 깨졌다).
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with mock.patch.dict(os.environ, env):
            return m.main(["--out", str(out), "--as-of", "2026-12-13"], fetch=lambda b, k, s: rows)

    def test_write_then_unchanged(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        out = pathlib.Path(tmp) / "d.json"
        rows = [_r("2026-12-10", "www.bing.com", "a", 3)]
        self.assertEqual(self._run(rows, out), 0)
        self.assertEqual(self._run(rows, out), m.EXIT_NO_CHANGE)

    def test_committed_snapshot_valid(self):
        self.assertEqual(m.validate(json.loads(m.DEFAULT_OUT.read_text(encoding="utf-8"))), [])

    def test_workflow_reads_clean_view_and_opens_pr_without_numbers(self):
        wf = (ROOT / ".github" / "workflows" / "grm-en-search-demand-refresh.yml").read_text(encoding="utf-8")
        self.assertIn("python en_search_demand_refresh.py", wf)
        self.assertIn('python3 ci_gate.py --branch "$BRANCH"', wf)
        self.assertNotIn("auto-merge", wf.lower().replace("자동 머지 없음", ""))
        self.assertEqual(m.VIEW, "rum_referrer_path_daily_clean")

    def test_workflow_freezes_goldens_before_pr_and_stages_them(self):
        # 허용목록이 바뀌면 사이트맵·llms 골든이 갈라진다 - 동결 단계가 PR 생성 앞에 있어야 한다.
        wf = (ROOT / ".github" / "workflows" / "grm-en-search-demand-refresh.yml").read_text(encoding="utf-8")
        build = wf.index("python en_search_demand_refresh.py")
        freeze = wf.index("python web/tests/test_render.py --freeze")
        commit = wf.index('git commit -m "chore: refresh EN search demand allowlist"')
        pr = wf.index("gh pr create")
        self.assertLess(build, freeze)
        self.assertLess(freeze, commit)
        self.assertLess(freeze, pr)
        self.assertIn('git add -- "$DATA_PATH" web/tests/golden', wf)
        step = wf[wf.rindex("- name:", 0, freeze):freeze]
        self.assertIn("steps.snap.outputs.changed == 'true'", step)

if __name__ == "__main__":
    unittest.main()
