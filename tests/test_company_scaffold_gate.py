# -*- coding: utf-8 -*-
"""데스크 계획 스캐폴드 게이트 — 스캐폴드에 없는 카드가 계획에 있으면 막는다(2026-12-07 사고 재현 + 거짓 차단 0)."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ED = os.path.join(ROOT, "company", "editorial")
sys.path.insert(0, ED)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ED, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ps = _load("plan_shards")
mp = _load("merge_parts")
WATCH_ID = "data0009-44340"


def _git_json(ref, path):
    """과거 회차 실제 산출물 — 저장소에 그 브랜치가 없으면(얕은 클론) None."""
    try:
        r = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=ROOT, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout.decode("utf-8"))
    except ValueError:
        return None


def _scaffold(ids):
    return {"cards": [{"id": i} for i in ids]}


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def _cli(args):
    r = subprocess.run([sys.executable, os.path.join(ED, "plan_shards.py")] + args, capture_output=True, timeout=60)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


class ScaffoldMissingTest(unittest.TestCase):
    def test_missing_keeps_order_and_ignores_present(self):
        self.assertEqual(ps.scaffold_missing(["a", "x", "b", "y"], _scaffold(["a", "b"])), ["x", "y"])

    def test_scaffold_without_cards_is_an_error_not_a_pass(self):
        with self.assertRaises(ValueError):
            ps.scaffold_missing(["a"], {"cards": None})


class PlanCliGateTest(unittest.TestCase):
    """12-07 재현 — watch 행 id 가 delta 에 들어가면 exit 1, 빼면 0."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.d = td.name
        self.ids = [f"c{i}" for i in range(20)]
        _write(os.path.join(self.d, "scaffold.json"), _scaffold(self.ids))
        _write(os.path.join(self.d, "handoff.json"), {"rows": [{"web_card_id": WATCH_ID, "section": "watch"}]})

    def _run(self, delta, deep=(), extra=()):
        _write(os.path.join(self.d, "in.json"), {"delta": list(delta), "deep": list(deep)})
        return _cli([os.path.join(self.d, "in.json"), "--scaffold", os.path.join(self.d, "scaffold.json"), *extra])

    def test_watch_id_in_delta_blocks_with_list(self):
        rc, out, _ = self._run(self.ids + [WATCH_ID], extra=["--handoff", os.path.join(self.d, "handoff.json")])
        self.assertEqual(rc, 1)
        self.assertIn(WATCH_ID, out)
        self.assertIn("section=watch", out)
        self.assertNotIn('"delta"', out)           # 계획 JSON 을 내지 않는다 — 조용히 빼지 않는다

    def test_without_watch_id_passes(self):
        rc, out, _ = self._run(self.ids)
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(c for v in json.loads(out)["delta"].values() for c in v), sorted(self.ids))

    def test_deep_id_missing_from_scaffold_also_blocks(self):
        rc, out, _ = self._run(self.ids, deep=[{"id": "ghost", "obs": 0}])
        self.assertEqual(rc, 1)
        self.assertIn("ghost", out)

    def test_unreadable_scaffold_blocks(self):
        _write(os.path.join(self.d, "in.json"), {"delta": self.ids, "deep": []})
        rc, out, _ = _cli([os.path.join(self.d, "in.json"), "--scaffold", os.path.join(self.d, "nope.json")])
        self.assertEqual(rc, 1)

    def test_no_scaffold_flag_keeps_old_behaviour(self):
        _write(os.path.join(self.d, "in.json"), {"delta": self.ids + [WATCH_ID], "deep": []})
        rc, _, _ = _cli([os.path.join(self.d, "in.json")])
        self.assertEqual(rc, 0)


class MergePartsGateTest(unittest.TestCase):
    """교열 합치기가 같은 함수로 계획을 앞단에서 잡는다."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = td.name
        self.cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.cwd)
        self.folder = os.path.join(self.root, "company", "run", "2099-01-05")
        self.plan = {"delta": {"A": ["c1"], "B": ["c2", WATCH_ID]}, "deep": {"A": []}, "tldr": "T"}
        _write(os.path.join(self.folder, "desk.json"), {"status": "완료", "run_date_kst": "2099-01-05",
                                                        "handoff_ref": {"date": "2099-01-05"}, "shards": self.plan})

    def _scaffold(self, ids):
        _write(os.path.join(self.root, "_scaffold", "brief_web_2099_01_05.json"), _scaffold(ids))

    def test_plan_card_missing_from_scaffold_is_reported_first(self):
        self._scaffold(["c1", "c2"])
        probs = mp.scaffold_problems(self.folder, self.plan)
        self.assertEqual(len(probs), 1)
        self.assertIn(WATCH_ID, probs[0])
        _, _, problems = mp.merge(self.folder)
        self.assertIn(WATCH_ID, problems[0])        # 기존 '파일 없음' 보다 앞에 나온다

    def test_full_plan_passes_gate(self):
        self._scaffold(["c1", "c2", WATCH_ID])
        self.assertEqual(mp.scaffold_problems(self.folder, self.plan), [])

    def test_no_scaffold_copy_skips_gate(self):
        self.assertEqual(mp.scaffold_problems(self.folder, self.plan), [])

    def test_precheck_find_scaffold_uses_same_function(self):
        self._scaffold(["c1"])
        want = mp.find_scaffold(self.folder)
        self.assertTrue(want and os.path.samefile(want, os.path.join(self.root, "_scaffold", "brief_web_2099_01_05.json")))
        with open(os.path.join(ED, "precheck.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("merge_parts.find_scaffold(", src)


class PastRunsNoFalseBlockTest(unittest.TestCase):
    """지난 회차 실제 desk 계획 × 그 주 스캐폴드 — 거짓 차단 0. 브랜치가 없으면(얕은 클론) 그 회차는 건너뛴다."""

    RUNS = ("2026-11-23", "2026-11-30", "2026-12-07")

    def test_completed_desk_plans_are_inside_their_scaffold(self):
        checked = 0
        for d in self.RUNS:
            u = d.replace("-", "_")
            desk = _git_json(f"origin/claude/company-{d}", f"company/run/{d}/desk.json")
            sc = (_git_json("origin/claude/queue-handoff", f"brief_web_{u}.json")
                  or _git_json("origin/main", f"web/data/scaffolds/brief_web_{u}.json"))
            if not (desk and desk.get("shards") and sc):
                continue
            ids = [c for part in ("delta", "deep") for v in desk["shards"][part].values() for c in v]
            with self.subTest(run=d):
                self.assertEqual(ps.scaffold_missing(list(dict.fromkeys(ids)), sc), [])
            checked += 1
        if not checked:
            self.skipTest("과거 회차 브랜치를 받아 둔 저장소에서만 돈다")

    def test_1207_real_case_blocked_with_watch_id_and_clean_without(self):
        desk = _git_json("origin/claude/company-2026-12-07", "company/run/2026-12-07/desk.json")
        sc = _git_json("origin/claude/queue-handoff", "brief_web_2026_12_07.json")
        if not (desk and sc):
            self.skipTest("12-07 산출물 없음")
        delta = [c for v in desk["shards"]["delta"].values() for c in v]
        self.assertEqual(ps.scaffold_missing(delta, sc), [])
        self.assertEqual(ps.scaffold_missing(delta + [WATCH_ID], sc), [WATCH_ID])


class DocsWiredTest(unittest.TestCase):
    def _t(self, rel):
        with open(os.path.join(ED, rel), encoding="utf-8") as f:
            return f.read()

    def test_desk_and_run_require_scaffold_flag(self):
        for rel in ("desk.md", "RUN.md"):
            with self.subTest(rel):
                t = self._t(rel)
                self.assertIn("--scaffold", t)
                self.assertIn("plan_shards.py", t)

    def test_desk_says_watch_rows_are_not_rendered(self):
        t = self._t("desk.md")
        self.assertIn("`watch`", t)
        self.assertIn("render 대상이 아니다", t)

    def test_desk_md_result_is_charter_three_lines_not_a_copy(self):
        t = self._t("desk.md")
        self.assertNotIn("헌장의 맨 위 3줄만", t)
        for needle in ("상태:", "한 일:", "대표가 볼 것:", "복사하지 않는다"):
            self.assertIn(needle, t)


if __name__ == "__main__":
    unittest.main()
