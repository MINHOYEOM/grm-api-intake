#!/usr/bin/env python3
"""표준 관찰문과 낱말 몇 개만 다른 483 지적의 조항 연결(kg_fda_std_near.py)과 점검 분모. 오프라인."""

from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import kg_fda_std_near as near
import kg_link_health

AREAS = ("Employees engaged in the processing of a drug product lack the training and experience required "
         "to perform their assigned functions.")
REVIEW = ("There is a failure to thoroughly review any unexplained discrepancy and the failure of a batch or any of its "
          "components to meet any of its specifications whether or not the batch has been already distributed.")
ROWS = [{"pn": near.norm(AREAS), "citation_key": "21 CFR 211.25", "citation_paragraph": "(a)", "act": "21 CFR 211.25(a)"},
        {"pn": near.norm(REVIEW), "citation_key": "21 CFR 211.192", "citation_paragraph": "", "act": "21 CFR 211.192"}]
PHRASES = near.build_phrases(ROWS)
NEAR_TEXT = ("There is a failure to thoroughly review any unexplained discrepancy, the failure of a batch or any of its "
             "components to meet any of its specifications, whether or not the batch has been already distributed.")
NARRATIVE = "BHQ did not review the regional deviations. SP #545 was opened 9/20/00."


def _row(text, bases=(), keys=(), fei="1", day="2026-01-01", fid="f1"):
    return {"finding_id": fid, "fei": fei, "inspection_date": day, "finding_text": text,
            "bases": set(bases), "keys": set(keys)}


class Classify(unittest.TestCase):
    def test_dropped_word_still_links(self):
        sim, clause = near.classify(NEAR_TEXT, PHRASES)
        self.assertGreaterEqual(sim, near.LINK_SIM)
        self.assertEqual(clause, ("21 CFR 211.192", "", "21 CFR 211.192"))

    def test_extra_text_around_the_sentence_does_not_matter(self):
        _, clause = near.classify("Observation 3. " + NEAR_TEXT + " Specifically, lots [redacted] were released. " * 5, PHRASES)
        self.assertEqual(clause[0], "21 CFR 211.192")

    def test_narrative_is_not_linked_nor_counted(self):
        self.assertEqual(near.classify(NARRATIVE, PHRASES), (0.0, None))

    def test_two_clauses_is_no_link(self):
        twin = near.build_phrases(ROWS + [{**ROWS[1], "citation_key": "21 CFR 211.100"}])
        self.assertIsNone(near.classify(NEAR_TEXT, twin)[1])

    def test_drug_substance_text_is_not_linked_to_part_211(self):
        """211 은 완제의약품 조항 — 관찰문의 drug product 를 drug substance·API 로 바꾼 글은 잇지 않는다."""
        phrase = "There is no written testing program designed to assess the stability characteristics of drug products."
        ph = near.build_phrases([{"pn": near.norm(phrase), "citation_key": "21 CFR 211.166", "citation_paragraph": "(a)", "act": ""}])
        for other, linked in (("drug product", True), ("rapid drug products", True), ("drug substances", False), ("drug substances and intermediates", False)):
            sim, clause = near.classify(phrase.replace("drug products", other), ph)
            self.assertGreaterEqual(sim, near.LINK_SIM, other)
            self.assertEqual(clause is not None, linked, other)
        for batch, linked in (("a batch", True), ("an API batch", False), ("an APT batch", False)):
            sim, clause = near.classify(NEAR_TEXT.replace("a batch", batch), PHRASES)
            self.assertGreaterEqual(sim, near.LINK_SIM, batch)
            self.assertEqual(clause is not None, linked, batch)

    def test_missing_not_changes_the_paragraph(self):
        phrase = "Procedures designed to prevent objectionable microorganisms in drug products not required to be sterile are not established."
        ph = near.build_phrases([{"pn": near.norm(phrase), "citation_key": "21 CFR 211.113", "citation_paragraph": "(a)", "act": ""}])
        self.assertEqual(near.classify(phrase.replace("are not", "were n ot"), ph)[1][1], "(a)")
        sim, clause = near.classify(phrase.replace("not required", "required"), ph)
        self.assertGreaterEqual(sim, near.LINK_SIM)
        self.assertIsNone(clause)

    def test_similar_but_below_link_line_is_only_counted(self):
        text = "Employees engaged in the processing of a drug product lack the training required to perform their functions."
        sim, clause = near.classify(text, PHRASES)
        self.assertGreaterEqual(sim, near.LIKE_SIM)
        self.assertLess(sim, near.LINK_SIM)
        self.assertIsNone(clause)


class Run(unittest.TestCase):
    def _run(self, rows, official, *, apply=True, stored=()):
        sent = []
        tables = {"finding_clause": list(stored)}
        with mock.patch.object(near, "fetch_phrases", return_value=PHRASES), \
                mock.patch.object(near, "fetch_findings", return_value=rows), \
                mock.patch.object(near, "_official", return_value=official), \
                mock.patch.object(near, "_get_all", side_effect=lambda b, k, t, p: tables[t]), \
                mock.patch.object(near, "_write", side_effect=lambda b, k, r, w: sent.extend(r)):
            try:
                return near.run("https://x.supabase.co", "k", "2026-12-25T00:00:00Z", apply=apply), sent
            except near.GateFailed as exc:
                return exc, sent

    ROWS = [_row(NEAR_TEXT, fid=f"f{i}") for i in range(25)]

    def test_writes_when_official_citations_agree(self):
        line, sent = self._run(self.ROWS, {("1", "2026-01-01"): {"21 CFR 211.192"}})
        self.assertIn("25/25", line)
        self.assertEqual(len(sent), 25)
        self.assertEqual({r["basis"] for r in sent}, {"fda_std_citation_near"})
        self.assertGreaterEqual(min(r["confidence"] for r in sent), 0.90)   # 조항 화면 RPC(189)의 문턱

    def test_gate_blocks_when_official_citations_differ(self):
        exc, sent = self._run(self.ROWS, {("1", "2026-01-01"): {"21 CFR 211.42"}})
        self.assertIsInstance(exc, near.GateFailed)
        self.assertEqual(sent, [])

    def test_no_sample_means_no_write(self):
        exc, sent = self._run(self.ROWS, {})
        self.assertIsInstance(exc, near.GateFailed)
        self.assertEqual(sent, [])

    def test_small_window_uses_stored_links(self):
        stored = [{"citation_key": "21 CFR 211.192", "findings": {"fei": "1", "inspection_date": "2026-01-01"}}] * 20
        line, sent = self._run(self.ROWS[:1], {("1", "2026-01-01"): {"21 CFR 211.192"}}, stored=stored)
        self.assertIn("(stored) 20/20", line)
        self.assertEqual(len(sent), 1)

    def test_preview_writes_nothing(self):
        line, sent = self._run(self.ROWS, {("1", "2026-01-01"): {"21 CFR 211.192"}}, apply=False)
        self.assertIn("쓰기 0", line)
        self.assertEqual(sent, [])

    def test_exact_or_already_linked_clause_is_left_alone(self):
        rows = [_row(NEAR_TEXT, bases={"fda_std_citation"}, keys={"21 CFR 211.192"}),
                _row(NEAR_TEXT, bases={"cfr"}, keys={"21 CFR 211.192"})]
        _, sent = self._run(rows, {})
        self.assertEqual(sent, [])


class Health(unittest.TestCase):
    """2027-01-01 이슈 3027: 서술형 글이 몰린 주에 멈추지 않되, 연결·추출이 무너지면 멈춘다."""

    def _check(self, like, **std):
        base = {"window_days": 7, "fei": {"fillable": 100, "filled": 100}, "clause": [], "term": []}
        exact = {"findings": like["findings"], "expected": 40, "linked": 40, "any_std": 40, **std}
        return kg_link_health.summarize({**base, "std483": exact, "std483_like": like})

    def test_narrative_week_passes_and_shows_the_share(self):
        line, br = self._check({"findings": 245, "like": 53, "linked": 46, "near_expected": 6, "near_linked": 6})
        self.assertEqual(br, [])
        self.assertIn("clause483-like 21.6% (53/245)", line)

    def test_same_week_without_near_links_still_warns(self):
        _, br = self._check({"findings": 245, "like": 54, "linked": 40, "near_expected": 25, "near_linked": 0})
        self.assertEqual(len(br), 2)  # 가까운 문장 단계가 멈춤 + 표준 관찰문을 쓴 글의 연결률 바닥

    def test_link_step_stopped_warns(self):
        _, br = self._check({"findings": 400, "like": 150, "linked": 0, "near_expected": 30, "near_linked": 0},
                            linked=0, any_std=0)
        self.assertEqual(len(br), 3)

    def test_broken_extraction_warns_even_if_every_match_is_linked(self):
        _, br = self._check({"findings": 400, "like": 24, "linked": 24, "near_expected": 0, "near_linked": 0})
        self.assertEqual([b.split()[0] for b in br], ["clause483-like"])

    def test_counts(self):
        rows = [_row(AREAS, {"fda_std_citation"}, {"21 CFR 211.25"}), _row(NEAR_TEXT), _row(NARRATIVE),
                _row(NEAR_TEXT, {"fda_std_citation_near"}, {"21 CFR 211.192"}),
                _row(NEAR_TEXT, {"cfr"}, {"21 CFR 211.192"})]
        self.assertEqual(near.health_counts(rows, PHRASES),
                         {"findings": 5, "like": 4, "linked": 3, "near_expected": 3, "near_linked": 2})


class Cli(unittest.TestCase):
    def test_default_is_preview(self):
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "SECRETKEY"}
        for argv, want in (([], False), (["--all", "--apply"], True)):
            with mock.patch.dict("os.environ", env), mock.patch.object(near, "run", return_value="") as run, \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(near.main(argv), 0)
            self.assertIs(run.call_args.kwargs["apply"], want)

    def test_http_error_hides_key(self):
        resp = mock.Mock(status_code=500)
        env = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "SECRETKEY"}
        err = io.StringIO()
        with mock.patch.dict("os.environ", env), mock.patch.object(near.requests, "get", return_value=resp), \
                redirect_stderr(err):
            self.assertEqual(near.main([]), 1)
        self.assertNotIn("SECRETKEY", err.getvalue())

    def test_workflow_has_full_history_switch_off_by_default(self):
        wf = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "grm-kg-link.yml").read_text(encoding="utf-8")
        block = wf.split("std_near_all:", 1)[1].split("permissions:", 1)[0]
        self.assertIn('default: "off"', block)
        self.assertIn("python kg_fda_std_near.py --all --apply", wf)


if __name__ == "__main__":
    unittest.main()
