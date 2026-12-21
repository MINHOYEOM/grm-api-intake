"""조항 원문 대조일(2026-12-21) — 감시 결과 → 화면 기록 → 조항 페이지 한 줄. 날짜를 지어내거나 앞당기지 않는다(네트워크 0)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import jinja2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
import clause_check_status as cs  # noqa: E402
import clause_revision_watch as w  # noqa: E402

EN = json.loads((ROOT / "web/data/i18n/en.json").read_text(encoding="utf-8"))
PARTIAL = ROOT / "web/templates/partials/clause_checked.html"
D1, D2 = date(2026, 12, 9), date(2026, 12, 16)


def _r(doc, state, **kw):
    return {"doc": doc, "state": state, "detail": "", **kw}


class UpdateStatusTest(unittest.TestCase):
    def test_ok_records_run_date_as_matched(self):
        st = w.update_status(None, [_r("eu_gmp/ch1", "ok")], D2)
        self.assertEqual(st["schema"], cs.STATUS_SCHEMA)
        self.assertEqual(st["docs"]["eu_gmp/ch1"], {"state": "ok", "checked": "2026-12-16", "matched": "2026-12-16"})

    def test_drift_keeps_last_matched_date(self):
        prev = w.update_status(None, [_r("eu_gmp/ch1", "ok")], D1)
        st = w.update_status(prev, [_r("eu_gmp/ch1", "drift")], D2)
        self.assertEqual(st["docs"]["eu_gmp/ch1"], {"state": "drift", "checked": "2026-12-16", "matched": "2026-12-09"})

    def test_drift_without_history_has_no_matched_date(self):
        st = w.update_status(None, [_r("eu_gmp/ch1", "drift")], D2)
        self.assertNotIn("matched", st["docs"]["eu_gmp/ch1"])

    def test_fetch_failure_keeps_previous_record_untouched(self):
        prev = w.update_status(None, [_r("ich/q7", "ok"), _r("ich/q10", "drift")], D1)
        st = w.update_status(prev, [_r("ich/q7", "manual", fetch_failed=True),
                                    _r("ich/q10", "manual", fetch_failed=True)], D2)
        self.assertEqual(st["docs"]["ich/q7"], prev["docs"]["ich/q7"])
        self.assertEqual(st["docs"]["ich/q10"], prev["docs"]["ich/q10"])

    def test_first_fetch_failure_writes_nothing(self):
        st = w.update_status(None, [_r("ich/q7", "manual", fetch_failed=True)], D2)
        self.assertNotIn("ich/q7", st["docs"])

    def test_standing_manual_has_no_date(self):
        st = w.update_status(None, [_r("x/y", "manual", standing=True)], D2)
        self.assertEqual(st["docs"]["x/y"], {"state": "manual"})

    def test_docs_gone_from_results_are_dropped(self):
        prev = w.update_status(None, [_r("a/b", "ok")], D1)
        self.assertNotIn("a/b", w.update_status(prev, [_r("c/d", "ok")], D2)["docs"])

    def test_status_file_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "s.json"
            w.write_json(p, w.update_status(None, [_r("cfr21/211", "ok")], D2))
            self.assertEqual(cs.line(cs.load(p), "cfr21", "211"), {"date": "2026-12-16", "changed": False})
            p.write_text("{broken", encoding="utf-8")
            self.assertEqual(cs.load(p), {})
            self.assertEqual(cs.load(Path(td) / "missing.json"), {})


class LineTest(unittest.TestCase):
    DOCS = {"a/ok": {"state": "ok", "matched": "2026-12-16"},
            "a/dr": {"state": "drift", "matched": "2026-12-09"},
            "a/dr0": {"state": "drift"},
            "a/man": {"state": "manual"},
            "a/bad": {"state": "ok", "matched": "16 Dec 2026"}}

    def test_states(self):
        self.assertEqual(cs.line(self.DOCS, "a", "ok"), {"date": "2026-12-16", "changed": False})
        self.assertEqual(cs.line(self.DOCS, "a", "dr"), {"date": "2026-12-09", "changed": True})
        self.assertEqual(cs.line(self.DOCS, "a", "dr0"), {"date": "", "changed": True})
        self.assertIsNone(cs.line(self.DOCS, "a", "man"))
        self.assertIsNone(cs.line(self.DOCS, "a", "bad"))
        self.assertIsNone(cs.line(self.DOCS, "a", "none"))


class PartialTest(unittest.TestCase):
    def _render(self, val, lang):
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / "web/templates")),
                                 autoescape=True, trim_blocks=True, lstrip_blocks=True)
        env.globals["_"] = (lambda s, **kw: (EN[s] if lang == "en" else s).format(**kw))
        env.globals["clause_checked"] = lambda src, doc: val
        return env.get_template("partials/clause_checked.html").render(
            doc={"source_key": "eu_gmp", "key": "ch1"}).strip()

    def test_ok_line(self):
        v = {"date": "2026-12-16", "changed": False}
        self.assertEqual(self._render(v, "ko"), '<p class="ct-path ct-checked">공식 원문과 대조: 2026-12-16</p>')
        self.assertIn("Checked against the official source: 2026-12-16", self._render(v, "en"))

    def test_drift_line_keeps_old_date_and_says_under_review(self):
        out = self._render({"date": "2026-12-09", "changed": True}, "ko")
        self.assertIn("공식 원문과 대조: 2026-12-09", out)
        self.assertIn("검토 중", out)
        en = self._render({"date": "", "changed": True}, "en")
        self.assertIn("under review", en)
        self.assertNotIn("Checked against", en)

    def test_nothing_without_record(self):
        self.assertEqual(self._render(None, "ko"), "")


class WiringTest(unittest.TestCase):
    def test_templates_include_partial_and_env_has_global(self):
        for name in ("clause_text.html", "clauses_doc.html"):
            self.assertIn('{% include "partials/clause_checked.html" %}',
                          (ROOT / "web/templates" / name).read_text(encoding="utf-8"), name)
        render_src = (ROOT / "web/render.py").read_text(encoding="utf-8")
        self.assertIn('env.globals["clause_checked"] = clause_check_status.lookup', render_src)

    def test_partial_strings_are_in_en_catalog(self):
        src = PARTIAL.read_text(encoding="utf-8")
        for k in ("공식 원문과 대조: {d}", "이후 공식 원문에서 변경이 확인되어 검토 중입니다",
                  "공식 원문에서 변경이 확인되어 검토 중입니다"):
            self.assertIn(f"_('{k}'", src)
            self.assertIn(k, EN)

    def test_workflow_records_and_proposes_with_pat(self):
        wf = (ROOT / ".github/workflows/grm-clause-revision-watch.yml").read_text(encoding="utf-8")
        self.assertIn("--status-file web/data/clause_revision_status.json", wf)
        self.assertIn("secrets.GRM_PUBLISH_TOKEN || secrets.ADMIN_GITHUB_ACTIONS_TOKEN", wf)
        self.assertIn("persist-credentials: false", wf)
        self.assertIn("clause(check):", wf)
        self.assertNotIn("cron: '17 19 * * 2'", wf)   # 04:17 KST — push 혼잡대 경계에서 뗐다
        wd = (ROOT / ".github/workflows/grm-stranded-batch-pr.yml").read_text(encoding="utf-8")
        self.assertIn("{ prefix: 'clause(check):', path: 'web/data/clause_revision_status.json' }", wd)


if __name__ == "__main__":
    unittest.main()
