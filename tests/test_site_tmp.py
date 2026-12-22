"""web/tests/site_tmp.py — 시험 임시 폴더가 스스로 지워지는지, 남의 폴더는 그대로인지."""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
WEB_TESTS = REPO / "web" / "tests"
sys.path.insert(0, str(WEB_TESTS))
import site_tmp  # noqa: E402

HEAD = "import sys, tempfile, pathlib; sys.path.insert(0, sys.argv[1]); import site_tmp\n" \
       "d = pathlib.Path(tempfile.mkdtemp(prefix='grmweb_x_')); (d / 'page.html').write_text('x')\n"
OLD = site_tmp.MAX_AGE_SEC + 60


class Base(unittest.TestCase):
    def setUp(self):
        self.base = pathlib.Path(tempfile.mkdtemp(prefix="st_"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    def start(self, body: str) -> subprocess.Popen:
        env = dict(os.environ, TEMP=str(self.base), TMP=str(self.base), TMPDIR=str(self.base))
        p = subprocess.Popen([sys.executable, "-c", HEAD + body, str(WEB_TESTS)], env=env, text=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self._end, p)
        return p

    @staticmethod
    def _end(p):
        if p.poll() is None:
            p.kill()
        p.communicate()

    def hold(self) -> tuple[subprocess.Popen, pathlib.Path]:
        """시험 사이트를 만든 채 살아 있는 프로세스와 그 묶음 폴더."""
        p = self.start("print(site_tmp.ROOT, flush=True); import time; time.sleep(120)\n")
        return p, pathlib.Path(p.stdout.readline().strip())

    def names(self) -> set:
        return {x.name for x in self.base.iterdir()}

    def left(self, code="abcd1234", age=OLD, name=None, **over) -> pathlib.Path:
        """강제 종료로 남은 폴더 흉내."""
        d = self.base / (name or f"grmweb_run_{code}")
        (d / "grmweb_g_1" / "single").mkdir(parents=True)
        (d / "grmweb_g_1" / "single" / "index.html").write_text("x")
        info = {"kind": site_tmp.KIND, "name": f"grmweb_run_{code}", "pid": 1, "created": time.time() - age}
        (d / site_tmp.MARKER).write_text(json.dumps({**info, **over}))
        (d / site_tmp.LOCK).write_text("")
        return d


class OwnCleanupTest(Base):
    def test_normal_exit_leaves_nothing(self):
        p = self.start("print(d.parent.name)\n")
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertRegex(out.strip(), r"^grmweb_run_.{8}$")      # 묶음 폴더 안에 만들어졌고
        self.assertEqual(self.names(), set())                    # 끝나면 없다

    def test_failed_setup_leaves_nothing(self):
        p = self.start(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    @classmethod\n"
            "    def setUpClass(cls): tempfile.mkdtemp(prefix='grmweb_y_'); raise RuntimeError('boom')\n"
            "    def test_x(self): pass\n"
            "unittest.main(argv=['x'])\n")
        _, err = p.communicate(timeout=60)
        self.assertNotEqual(p.returncode, 0, err)   # 시험이 0개 돌면 파이썬 판에 따라 1 또는 5
        self.assertIn("RuntimeError: boom", err)
        self.assertEqual(self.names(), set())

    def test_killed_run_is_removed_by_a_later_run_only_after_48h(self):
        p, root = self.hold()
        p.kill()
        p.wait(30)
        self.assertTrue((root / site_tmp.MARKER).is_file())
        self.assertEqual(site_tmp.sweep(self.base), [])          # 아직 48시간 전
        self.assertTrue(root.is_dir())
        self.assertEqual(site_tmp.sweep(self.base, time.time() + OLD), [root.name])
        self.assertEqual(self.names(), set())

    def test_new_run_sweeps_by_itself(self):
        old = self.left()
        p = self.start("")
        _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertFalse(old.exists())


class OthersAreKeptTest(Base):
    def test_live_process_is_kept_however_old(self):
        """동시에 도는 다른 세션 — 48시간이 넘어도 살아 있으면 지우지 않는다."""
        p, root = self.hold()
        self.assertEqual(site_tmp.sweep(self.base, time.time() + OLD), [])
        self.assertIsNone(p.poll())
        self.assertEqual(len(list(root.glob("grmweb_x_*/page.html"))), 1)

    def test_runs_side_by_side_do_not_touch_each_other(self):
        p, root = self.hold()
        q = self.start("print(site_tmp.ROOT)\n")
        out, err = q.communicate(timeout=60)
        self.assertEqual(q.returncode, 0, err)
        self.assertNotEqual(out.strip(), str(root))
        self.assertEqual(self.names(), {root.name})
        self.assertEqual(len(list(root.glob("grmweb_x_*/page.html"))), 1)

    def test_shared_master_lives_in_its_own_process_folder(self):
        """공유 원본도 만든 프로세스의 묶음 폴더 안에 있어 같은 보호를 받는다."""
        src = (WEB_TESTS / "shared_site_build.py").read_text(encoding="utf-8")
        self.assertIn('tempfile.mkdtemp(prefix="grmweb_shared_")', src)
        self.assertIn("import site_tmp", src)

    def test_unmarked_or_foreign_folders_are_kept(self):
        keep = [self.left("aaaaaaaa", kind="other"), self.left("bbbbbbbb", name="grmweb_run_cccccccc"),
                self.left("dddddddd", age=3600), self.left("eeeeeeee", name="grmweb_shared_eeeeeeee"),
                self.left("ffffffff", created="old")]
        bare = self.base / "grmweb_run_gggggggg"                 # 표식 없음
        bare.mkdir()
        broken = self.left("hhhhhhhh")
        (broken / site_tmp.MARKER).write_text("{")
        self.assertEqual(site_tmp.sweep(self.base), [])
        for d in [*keep, bare, broken]:
            self.assertTrue(d.is_dir(), d.name)

    def test_half_removed_folder_is_finished(self):
        self.left("abcd1234", name="grmweb_del_abcd1234")
        self.assertEqual(site_tmp.sweep(self.base), ["grmweb_del_abcd1234"])
        self.assertEqual(self.names(), set())


class LinksAreNotFollowedTest(Base):
    def link(self, at: pathlib.Path, to: pathlib.Path) -> None:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], check=True, capture_output=True)
        else:
            os.symlink(to, at, target_is_directory=True)

    def test_link_targets_survive(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        d = self.left()
        self.link(d / "top", outside)
        self.link(d / "grmweb_g_1" / "deep", outside)
        self.assertEqual(site_tmp.sweep(self.base), [d.name])
        self.assertEqual((outside / "keep.txt").read_text(), "keep")

    def test_linked_root_is_kept(self):
        real = self.left(name="real_folder")
        self.link(self.base / "grmweb_run_abcd1234", real)
        self.assertEqual(site_tmp.sweep(self.base), [])
        self.assertTrue((real / "grmweb_g_1" / "single" / "index.html").is_file())


class EverySiteTestUsesItTest(unittest.TestCase):
    def test_files_that_make_site_folders_import_it(self):
        missing = []
        for folder in (REPO / "tests", WEB_TESTS):
            for f in folder.glob("*.py"):
                src = f.read_text(encoding="utf-8")
                makes_site = 'prefix="grmweb_' in src or ("render_site(" in src and "mkdtemp(" in src)
                if f.name in ("site_tmp.py", "test_site_tmp.py") or not makes_site:
                    continue
                if not re.search(r"^import (?:site_tmp|shared_site_build)\b", src, re.M):
                    missing.append(f.name)
        self.assertEqual(missing, [], "사이트 폴더를 만드는 시험은 site_tmp 를 import 해야 한다")


if __name__ == "__main__":
    unittest.main()
