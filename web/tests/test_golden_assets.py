#!/usr/bin/env python3
"""골든 자산 해시 자리표(golden_assets.mask) — 일부러 깨뜨린 산출물을 모두 잡는지 본다."""
from __future__ import annotations

import hashlib
import pathlib
import re
import sys
import tempfile
import unittest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))
import golden_assets as ga  # noqa: E402


def _sha(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()[:8]


class MaskTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.web, self.out = pathlib.Path(tmp.name, "web"), pathlib.Path(tmp.name, "out")
        for d in (self.web / "assets", self.web / "data" / "i18n", self.out / "assets"):
            d.mkdir(parents=True)
        self.js = b"var a=1;\n"
        self.i18n = 'window.GRM_I18N={"가":"A","나":"B"};\n'.encode("utf-8")
        (self.web / "assets" / "a.js").write_bytes(self.js)
        (self.out / "assets" / "a.js").write_bytes(self.js)
        (self.web / "data" / "i18n" / "en.json").write_text('{"나": "B", "가": "A"}', encoding="utf-8")
        (self.out / "assets" / "i18n-en.js").write_bytes(self.i18n)

    def mask(self, name="a.js", ver=None):
        ver = ver if ver is not None else _sha(self.js if name == "a.js" else self.i18n)
        return ga.mask(f'<script src="../assets/{name}?v={ver}" defer></script>'.encode(), self.out, self.web)

    def test_right_hash_becomes_placeholder_and_nothing_else_changes(self):
        for name in ("a.js", "i18n-en.js"):
            self.assertEqual(self.mask(name), f'<script src="../assets/{name}?v=@HASH@" defer></script>'.encode())
        self.assertEqual(ga.mask(b"<p>no assets</p>", self.out, self.web), b"<p>no assets</p>")

    def test_wrong_empty_or_missing_hash(self):
        for name in ("a.js", "i18n-en.js"):
            for bad in ("00000000", "0", "", _sha(self.js + self.i18n), _sha(self.js)[:7], _sha(self.js).upper() + "x"):
                with self.subTest(name=name, bad=bad), self.assertRaisesRegex(AssertionError, "해시가 틀리다"):
                    self.mask(name, bad)

    def test_built_asset_differs_from_source(self):
        (self.out / "assets" / "a.js").write_bytes(self.js + b"//")
        with self.assertRaisesRegex(AssertionError, "원본과 다르다"):
            self.mask(ver=_sha(self.js + b"//"))

    def test_generated_dictionary_differs_from_catalog(self):
        for bad in ('window.GRM_I18N={"가":"A"};\n', 'window.GRM_I18N={"나":"B","가":"A"};\n', 'window.GRM_I18N={"가":"A","나":"B"}\n'):
            data = bad.encode("utf-8")
            (self.out / "assets" / "i18n-en.js").write_bytes(data)
            with self.subTest(bad=bad), self.assertRaisesRegex(AssertionError, "원본과 다르다"):
                self.mask("i18n-en.js", _sha(data))

    def test_missing_unknown_and_crlf_assets(self):
        (self.out / "assets" / "a.js").unlink()
        with self.assertRaisesRegex(AssertionError, "자산이 없다"):
            self.mask()
        with self.assertRaisesRegex(AssertionError, "모르는 자산"):
            self.mask("b.js", "12345678")
        for d in (self.web, self.out):
            (d / "assets" / "a.js").write_bytes(b"x\r\n")
        with self.assertRaisesRegex(AssertionError, "CRLF"):
            self.mask(ver=_sha(b"x\r\n"))

    def test_placeholder_in_built_page_is_rejected(self):
        with self.assertRaisesRegex(AssertionError, "자리표가 그대로"):
            self.mask(ver="@HASH@")


class GoldenFilesTest(unittest.TestCase):
    def test_goldens_hold_no_hash_only_placeholders(self):
        n = 0
        for p in sorted((TESTS_DIR / "golden").iterdir()):
            for ver in re.findall(rb"assets/[A-Za-z0-9_.-]+\?v=([^\"'&\s<>]*)", p.read_bytes()):
                self.assertEqual(ver, ga.PLACEHOLDER, p.name)
                n += 1
        self.assertGreater(n, 100)

    def test_golden_test_and_freeze_both_go_through_mask(self):
        src = (TESTS_DIR / "test_render.py").read_text(encoding="utf-8")
        cmp_ = src[src.index("    def _assert_golden("):src.index("    def test_single_goldens(")]
        self.assertIn("golden_assets.mask((built_root / rel).read_bytes(), built_root)", cmp_)
        frz = src[src.index("\ndef freeze() -> None:"):src.index("골든 동결 완료")]
        self.assertEqual(frz.count("_freeze_one("), 3)
        self.assertNotIn("copyfile", frz)


if __name__ == "__main__":
    unittest.main()
