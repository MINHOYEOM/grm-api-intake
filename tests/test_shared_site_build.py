"""web/tests/shared_site_build.py 의 안전장치 시험 — 진짜 렌더 대신 가벼운 가짜 render_site 로 잰다.

① 두 번째 호출은 다시 짓지 않고 원본과 같은 바이트의 새 복사본을 준다
② 한 클래스가 복사본을 고쳐도 다음 복사본은 깨끗하다(원본 오염 없음)
③ 원본이 바뀌면(내용 해시 불일치) 공유하지 않고 새로 짓는다
④ render 전역이 패치된 채 부르면 공유하지 않고 새로 짓는다
⑤ doc_pages 켬/끔은 따로 공유한다
"""
from __future__ import annotations

import ast
import contextlib
import io
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "web" / "tests"))
import shared_site_build as ssb  # noqa: E402


class SharedSiteBuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="ssb_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.calls: list[bool] = []
        self.file_sig: tuple = (("a.json", 1, 1),)

        def fake_render_site(data, out, render_doc_pages=False):
            self.calls.append(render_doc_pages)
            out = pathlib.Path(out)
            (out / "sub").mkdir(parents=True, exist_ok=True)
            (out / "index.html").write_text(f"site doc={render_doc_pages}", encoding="utf-8")
            (out / "sub" / "a.txt").write_text("a", encoding="utf-8")

        # 원본 캐시·통계를 이 시험 전용으로 비운다(실제 CI 프로세스의 원본을 건드리지 않는다).
        for p in (mock.patch.object(ssb, "_MASTERS", {}),
                  mock.patch.object(ssb, "events", []),
                  mock.patch.dict(ssb.stats, {"built": 0, "reused": 0, "fallback": 0}),
                  mock.patch.object(ssb.render, "render_site", fake_render_site),
                  # 입력 파일 지문은 고정한다 — 저장소 파일의 실제 상태에 기대지 않는다.
                  # 파일이 바뀌면 다시 짓는지는 test_changed_input_file_falls_back 이 본다.
                  mock.patch.object(ssb, "_file_sig", lambda root: self.file_sig)):
            p.start()
            self.addCleanup(p.stop)

    def _read(self, d: pathlib.Path) -> dict:
        return {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*") if p.is_file()}

    def test_second_call_copies_instead_of_rebuilding(self):
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        ssb.build_single_shared(self.tmp / "b", doc_pages=False)
        self.assertEqual(self.calls, [False])
        self.assertEqual(self._read(self.tmp / "a"), self._read(self.tmp / "b"))
        self.assertEqual(ssb.stats, {"built": 1, "reused": 1, "fallback": 0})

    def test_mutating_a_copy_does_not_leak(self):
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        (self.tmp / "a" / "index.html").write_text("tampered", encoding="utf-8")
        (self.tmp / "a" / "sub" / "a.txt").unlink()
        ssb.build_single_shared(self.tmp / "b", doc_pages=False)
        self.assertEqual((self.tmp / "b" / "index.html").read_text(encoding="utf-8"), "site doc=False")
        self.assertTrue((self.tmp / "b" / "sub" / "a.txt").exists())
        self.assertEqual(self.calls, [False])

    def test_tampered_master_falls_back_to_fresh_build(self):
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        master = ssb._MASTERS[False][0][0]
        (master / "index.html").write_text("tampered", encoding="utf-8")
        ssb.build_single_shared(self.tmp / "b", doc_pages=False)
        self.assertEqual(self.calls, [False, False])
        self.assertEqual((self.tmp / "b" / "index.html").read_text(encoding="utf-8"), "site doc=False")
        self.assertEqual(ssb.stats["fallback"], 1)

    def test_patched_render_global_falls_back(self):
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        with mock.patch.object(ssb.render, "SUPABASE_URL", "https://example.invalid"):
            ssb.build_single_shared(self.tmp / "b", doc_pages=False)
        self.assertEqual(self.calls, [False, False])
        self.assertEqual(ssb.stats["fallback"], 1)
        # 패치가 풀리면 다시 공유한다
        ssb.build_single_shared(self.tmp / "c", doc_pages=False)
        self.assertEqual(self.calls, [False, False])
        self.assertEqual(ssb.stats["reused"], 1)

    def test_doc_pages_variants_are_separate(self):
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        ssb.build_single_shared(self.tmp / "b", doc_pages=True)
        ssb.build_single_shared(self.tmp / "c", doc_pages=True)
        self.assertEqual(self.calls, [False, True])
        self.assertEqual((self.tmp / "c" / "index.html").read_text(encoding="utf-8"), "site doc=True")

    def test_env_change_falls_back(self):
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        with mock.patch.dict("os.environ", {"GRM_SSB_TEST_FLAG": "1"}):
            ssb.build_single_shared(self.tmp / "b", doc_pages=False)
        self.assertEqual(self.calls, [False, False])

    def test_lasting_drift_becomes_the_new_master(self):
        # 다른 시험이 환경을 되돌리지 않고 바꿔 놓으면, 한 번만 새로 짓고 그 뒤로는 새 원본을 나눠 쓴다.
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        with mock.patch.dict("os.environ", {"GRM_SSB_TEST_FLAG": "1"}):
            for name in ("b", "c", "d"):
                ssb.build_single_shared(self.tmp / name, doc_pages=False)
            self.assertEqual(self.calls, [False, False])
        # 환경이 돌아오면 처음 원본을 다시 쓴다(변형별로 둘까지 남긴다).
        ssb.build_single_shared(self.tmp / "e", doc_pages=False)
        self.assertEqual(self.calls, [False, False])
        self.assertEqual(ssb.stats, {"built": 2, "reused": 3, "fallback": 1})
        self.assertLessEqual(len(ssb._MASTERS[False]), ssb._KEEP)

    def test_equal_plain_values_share_but_new_objects_do_not(self):
        # 같은 글자로 패치한 빌드끼리는 나눠 쓴다(글자 객체가 달라도).
        for name in ("a", "b"):
            url = "".join(["https://", "example.invalid"])
            with mock.patch.object(ssb.render, "SUPABASE_URL", url):
                ssb.build_single_shared(self.tmp / name, doc_pages=False)
        self.assertEqual(self.calls, [False])
        # 함수를 바꿔치기한 것은 내용이 같아 보여도 새로 짓는다.
        for name in ("c", "d"):
            with mock.patch.object(ssb.render, "load_contact", lambda: {}):
                ssb.build_single_shared(self.tmp / name, doc_pages=False)
        self.assertEqual(self.calls, [False] * 3)

    def test_values_of_different_type_are_not_equal(self):
        self.assertNotEqual(ssb._Val(1), ssb._Val(True))
        self.assertNotEqual(ssb._Val([]), ssb._Val([]))
        self.assertEqual(ssb._Val("a" * 3), ssb._Val("aaa"))

    def test_events_tell_who_built_and_who_copied(self):
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        ssb.build_single_shared(self.tmp / "b", doc_pages=False)
        self.assertEqual([n for n, _ in ssb.events], ["doc_pages=False"] * 2)
        self.assertGreater(ssb.events[0][1], 0)
        self.assertEqual(ssb.events[1][1], 0)

    def test_changed_input_file_falls_back(self):
        """web/data·픽스처 파일이 바뀌면 나눠 쓰지 않고 다시 짓는다."""
        ssb.build_single_shared(self.tmp / "a", doc_pages=False)
        self.file_sig = (("a.json", 1, 2),)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ssb.build_single_shared(self.tmp / "b", doc_pages=False)
        self.assertEqual(self.calls, [False, False])
        self.assertIn("'data'", err.getvalue())

    def test_input_changed_while_building_is_not_kept(self):
        def build(out):
            pathlib.Path(out).mkdir(parents=True)
            self.file_sig = (("a.json", 1, 2),)
            return {}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ssb.build_shared("x", self.tmp / "a", build)
        self.assertEqual(ssb.stats["built"], 0)
        self.assertIn("'data'", err.getvalue())

    def test_named_builds_are_separate(self):
        def make(text):
            def build(master):
                master.mkdir(parents=True)
                (master / "index.html").write_text(text, encoding="utf-8")
            return build
        ssb.build_shared("x", self.tmp / "a", make("x"))
        ssb.build_shared("y", self.tmp / "b", make("y"))
        ssb.build_shared("x", self.tmp / "c", make("다시 짓지 않는다"))
        self.assertEqual((self.tmp / "b" / "index.html").read_text(encoding="utf-8"), "y")
        self.assertEqual((self.tmp / "c" / "index.html").read_text(encoding="utf-8"), "x")

    def test_a_build_that_rebinds_a_global_is_not_kept_and_says_why(self):
        """짓는 동안 모듈 전역이 바뀌면 원본으로 삼지 않는다(종전 규칙). 그 까닭을 로그에 남긴다."""
        with mock.patch.object(ssb.render, "_ssb_probe", None, create=True):
            def build(out):
                ssb.render._ssb_probe = [1]
                pathlib.Path(out).mkdir(parents=True)
                return {}
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                ssb.build_shared("x", self.tmp / "a", build)
        self.assertEqual(ssb.stats["built"], 0)
        self.assertIn("render._ssb_probe", err.getvalue())


class FileSigTest(unittest.TestCase):
    """입력 파일 지문 자체 — 고치기·더하기·지우기를 모두 알아챈다."""

    def test_notices_edit_add_and_delete(self):
        with tempfile.TemporaryDirectory(prefix="ssb_sig_") as d:
            root = pathlib.Path(d)
            (root / "sub").mkdir()
            f = root / "sub" / "a.json"
            f.write_text("1", encoding="utf-8")
            sigs = [ssb._file_sig(root)]
            f.write_text("22", encoding="utf-8")
            sigs.append(ssb._file_sig(root))
            (root / "b.json").write_text("1", encoding="utf-8")
            sigs.append(ssb._file_sig(root))
            f.unlink()
            sigs.append(ssb._file_sig(root))
            self.assertEqual(len(set(sigs)), 4)
            self.assertEqual(ssb._file_sig(root), sigs[-1])


class NoLazyGlobalTest(unittest.TestCase):
    """web/ 모듈이 '처음 쓸 때 전역을 채우는' 방식이면, 프로세스마다 첫 공유 사이트가 버려지고 한 번 더 지어진다
    (2026-12-23 실측: 버려진 빌드 한 번에 약 120초). 기억은 functools.cache 나 그대로 두는 dict 로 한다."""

    def test_web_modules_do_not_rebind_module_globals(self):
        web = pathlib.Path(ssb.WEB_DIR)
        files = sorted(web.glob("*.py"))
        self.assertGreater(len(files), 20)
        found = [f"{p.name}:{n.lineno} global {', '.join(n.names)}" for p in files
                 for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))) if isinstance(n, ast.Global)]
        self.assertEqual(found, [], "전역을 다시 묶는다 — functools.cache 를 쓰세요")


if __name__ == "__main__":
    unittest.main()
