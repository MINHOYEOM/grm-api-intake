"""품목 변경 규제 후보 — 제목은 2026년에 실제로 올라온 글이다."""
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mfds_reeval  # noqa: E402
import product_change_candidates as pc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WF = (ROOT / ".github/workflows/grm-product-change-candidates.yml").read_text(encoding="utf-8")
FR = "Federal Register"
RED3 = ("The Food and Drug Administration received objections on the order granting a color additive petition requesting "
        "that we repeal specified regulations to no longer provide for the safe use of FD&C Red No. 3 in food "
        "(including dietary supplements) and ingested drugs.")


def row(doc, source, kind, title, **raw):
    return {"document_id": doc, "source": source, "source_kind": kind, "title": title, "published_date": "2026-12-01",
            "official_url": "https://example.org/" + doc, "raw_json": json.dumps(raw)}


class Judge(unittest.TestCase):
    def test_ingredient_only_in_abstract_is_found(self):
        title = "Micro-Tracers, Inc.; Response to Objections and Requests for a Public Hearing"
        self.assertIsNone(pc.judge(FR, "Rule", title))
        self.assertEqual(pc.judge(FR, "Rule", title, RED3)["topics"], ["색소"])

    def test_picks(self):
        for s, k, t in (
            ("MFDS", "notice-final", "「대한민국약전」 전부개정고시 (제2026-44호, 2026.6.29.)"),
            ("MFDS", "notice-final", "생물학적제제 기준 및 시험방법"),
            ("MFDS", "regulation-final", "「의약품 표준제조기준」 일부개정고시 (제2026-57호, 2026. 8. 6.)"),
            ("MFDS", "guidance-industry", "한약(생약)제제 벤조피렌 안전성 평가 및 자료작성 방법"),
            ("WHO", "who-news", "Updated nitrosamines contamination policy"),
            ("ECA Academy", "GMP News", "New USP Requirements for Asbestos Testing in Pharmaceutical Talc"),
        ):
            with self.subTest(t):
                self.assertEqual(pc.judge(s, k, t)["branch"], "ingredient")

    def test_leaves_out(self):
        for s, k, t in (
            ("MFDS", "public-notice", "생물학적동등성 인정품목 공고(2026년 9월)"),
            ("MFDS", "public-notice", "생물학적동등성 인정품목 공고(2026년 8월)"),
            ("MFDS", "public-notice", "임시마약류 지정 공고"),
            ("MFDS", "public-notice", "의료기기 재평가 실시 공고"),
            ("MFDS", "guidance-industry", "의약외품 반창고의 기준 및 시험방법 작성을 위한 가이드라인"),
            ("MFDS", "notice-final", "비보존제약 기준 변경"),
            ("MFDS", "admin-action", "[행정처분] 글리세린 제한"),
            (FR, "Proposed Rule", "GNT USA, LLC.; Filing of Color Additive Petition"),
            (FR, "Rule", "Revocation of the Color Additive Listing for Use of Orange B on Casings or Surfaces of "
                         "Frankfurters and Sausages"),
            ("ECA Academy", "GMP News",
             "Several FDA Warning Letters and Untitled Letters on Asbestos Testing of Talc in OTC Drug Products"),
            ("WHO", "who-news", "Active Pharmaceutical Ingredient (API) Prequalified"),
        ):
            with self.subTest(t):
                self.assertIsNone(pc.judge(s, k, t))

    def test_reevaluation_and_amendment(self):
        a = pc.judge("MFDS", "public-notice", "의약품 재평가 실시 공고")
        b = pc.judge("MFDS", "public-notice", "2026년도 의약품동등성 재평가 실시 변경 공고")
        self.assertEqual((a["branch"], a["topics"], b["topics"]),
                         ("reevaluation", ["재평가 공고"], ["재평가 변경 공고"]))


class Reviews(unittest.TestCase):
    def setUp(self):
        self.doc = pc.load_reviews()

    def test_ready_signals_fit_the_member_table(self):
        n = 0
        for it in self.doc["items"]:
            if "signal" in it:
                n += 1
                sig = mfds_reeval._signal_row(it["signal"])
                self.assertEqual((sig["id"], sig["due"]), (it["id"], it["due"]))
                self.assertTrue(it["status"] == "ready")
        self.assertGreaterEqual(n, 1)

    def test_nothing_unreviewed_reaches_members(self):
        """회원 쪽 자료에는 live 만 있다."""
        live = {i["id"] for i in self.doc["items"] if i["status"] == "live"}
        self.assertEqual({s["id"] for s in mfds_reeval.load_ingredients()["signals"]}, live)
        source = (ROOT / "mfds_reeval.py").read_text(encoding="utf-8")
        self.assertNotIn("product_change", source)

    def test_bad_reviews_are_refused(self):
        base = {"id": "x", "status": "ready", "due": None, "docs": [], "refs": [{"read": True}]}
        for change in ({"status": "maybe"}, {"refs": []}, {"refs": [{"read": False}]}, {"due": "2027-01-01"}):
            with self.subTest(change), tempfile.TemporaryDirectory() as d:
                p = Path(d) / "r.json"
                p.write_text(json.dumps({"items": [{**base, **change}]}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    pc.load_reviews(p)


class Run(unittest.TestCase):
    ROWS = [row("n1", "MFDS", "public-notice", "의약품 재평가 실시 공고"),
            row("n2", FR, "Rule", "Micro-Tracers, Inc.; Response", abstract=RED3),
            row("n3", "MFDS", "public-notice", "임시마약류 지정 공고")]

    def go(self, told="", rows=None, **patch):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d)
            (t / "told").write_text(told, encoding="utf-8")
            fetch = patch.get("fetch") or mock.Mock(return_value=rows or self.ROWS)
            err = io.StringIO()
            with mock.patch.dict(os.environ, {"SUPABASE_URL": "https://db.example", "SUPABASE_SERVICE_ROLE_KEY": "k-secret"}), \
                    mock.patch.object(pc, "fetch_signals", fetch), redirect_stdout(io.StringIO()), redirect_stderr(err):
                rc = pc.main(["--told", str(t / "told"), "--out", str(t / "o.json"), "--markdown", str(t / "m.md")])
            return (rc, json.loads((t / "o.json").read_text(encoding="utf-8")) if rc == 0 else None,
                    (t / "m.md").read_text(encoding="utf-8") if rc == 0 else err.getvalue())

    def test_reports_only_new(self):
        rc, out, md = self.go()
        self.assertEqual((rc, out["n_read"], [i["document_id"] for i in out["items"]]), (0, 3, ["n1", "n2"]))
        _rc, again, _md = self.go(told=md)
        self.assertEqual((again["n_found"], again["n_new"]), (2, 0))

    def test_reviewed_and_known_notices_are_skipped(self):
        known = sorted(pc.known_notices())[0]
        _rc, out, _md = self.go(rows=[row(known, "MFDS", "public-notice", "의약품 재평가 실시 공고"),
                                      row("2026-15920", FR, "Rule", "x", abstract=RED3)])
        self.assertEqual(out["n_found"], 0)

    def test_read_failure_is_not_an_empty_list(self):
        rc, _out, err = self.go(fetch=mock.Mock(side_effect=RuntimeError("https://db.example k-secret")))
        self.assertEqual(rc, 2)
        self.assertNotIn("k-secret", err)

    def test_fetch_reads_every_page_and_never_writes(self):
        http = mock.Mock(spec=["get"])
        pages = [[{"document_id": str(i)} for i in range(pc.PAGE)], [{"document_id": "last"}]]
        http.get.side_effect = [mock.Mock(json=mock.Mock(return_value=p)) for p in pages + [[]] * len(pc.KINDS)]
        rows = pc.fetch_signals("https://db.example/", "k", "2026-12-01", http=http)
        self.assertEqual((len(rows), http.get.call_count), (pc.PAGE + 1, len(pc.KINDS) + 1))

    def test_title_cannot_break_the_table_or_call_people(self):
        md = pc.markdown([{"document_id": "a", "published": "", "topics": ["색소"], "title": "a | b\n@someone",
                           "url": "javascript:x"}], "2026-12-01")
        self.assertIn("a / b @\u200bsomeone", md)
        self.assertNotIn("javascript", md)


class Workflow(unittest.TestCase):
    def test_off_by_default_and_read_only(self):
        self.assertIn("vars.ENABLE_PRODUCT_CHANGE_CANDIDATES == 'true'", WF)
        self.assertNotRegex(WF, r"git (?:push|commit)|--apply|mfds_permit_sync")
        self.assertIn("contents: read", WF)

    def test_only_its_own_comments_count_as_told(self):
        self.assertIn('select(.author.login == "github-actions")', WF)
        self.assertIn('select(.author.login == "app/github-actions")', WF)

    def test_inputs_do_not_enter_the_script_directly(self):
        self.assertFalse(re.search(r"\$\{\{ *inputs", WF.split("run: |", 1)[1].split("failure-issue:")[0]))


if __name__ == "__main__":
    unittest.main()
