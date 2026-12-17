"""합친 용어(web/data/glossary_merged.json) — 옛 카드 주소 301 과 검사기 가드.

  python -m unittest tests.test_glossary_merged
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "web"))
import glossary_lint as gl  # noqa: E402
import render  # noqa: E402


class GlossaryMergeRedirectTest(unittest.TestCase):
    def test_rules_for_both_languages(self):
        rules = render.build_glossary_merge_redirects({"old-a": "new-a"}, {"new-a"})
        self.assertEqual(rules, [("/glossary/old-a/", "/glossary/new-a/"),
                                 ("/en/glossary/old-a/", "/en/glossary/new-a/")])

    def test_no_rule_to_missing_target_or_over_live_card(self):
        self.assertEqual(render.build_glossary_merge_redirects({"a": "gone"}, {"x"}), [])
        self.assertEqual(render.build_glossary_merge_redirects({"a": "b"}, {"a", "b"}), [])

    def test_repo_map_points_at_live_terms(self):
        """실제 표: 옛 id 는 사라졌고 새 id 는 살아 있어 규칙이 옛 id 마다 2개씩 나온다."""
        merged = render.load_glossary_merged()
        ids = {t["id"] for t in render.load_glossary()}
        rules = render.build_glossary_merge_redirects(merged, ids)
        self.assertEqual(len(rules), 2 * len(merged))
        self.assertIn(("/glossary/air-handling/", "/glossary/hvac/"), rules)

    def test_redirects_txt_carries_rule(self):
        txt = render.build_redirects_txt(
            render.build_glossary_merge_redirects({"written-procedure": "procedure"}, {"procedure"}))
        self.assertIn("/glossary/written-procedure/ /glossary/procedure/ 301\n", txt)


class GlossaryMergeLintTest(unittest.TestCase):
    def _lint(self, merged: dict) -> set[str]:
        with tempfile.TemporaryDirectory() as d:
            src = Path(d)
            terms = json.loads(gl.DEFAULT_GLOSSARY.read_text(encoding="utf-8"))
            (src / "glossary.json").write_text(json.dumps(terms, ensure_ascii=False), encoding="utf-8")
            (src / "glossary_cases.json").write_text(
                gl.DEFAULT_GLOSSARY_CASES.read_text(encoding="utf-8"), encoding="utf-8")
            (src / "glossary_merged.json").write_text(
                json.dumps({"merged": merged}, ensure_ascii=False), encoding="utf-8")
            report = gl.lint_glossary(src / "glossary.json", src / "glossary_cases.json")
            return {i.code for i in report.issues}

    def test_repo_file_is_clean(self):
        report = gl.lint_glossary()
        self.assertFalse([i for i in report.issues if i.code.startswith("MERGED")])

    def test_old_id_alive_is_error(self):
        self.assertIn("MERGED_OLD_ALIVE", self._lint({"hvac": "cleanroom"}))

    def test_missing_target_is_error(self):
        self.assertIn("MERGED_TARGET_MISSING", self._lint({"zz-old": "zz-missing"}))

    def test_chain_is_error(self):
        self.assertIn("MERGED_CHAIN", self._lint({"zz-a": "zz-b", "zz-b": "hvac"}))


if __name__ == "__main__":
    unittest.main()
