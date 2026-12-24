#!/usr/bin/env python3
"""apply_483_human_observations — 사람이 옮긴 483 관찰 넣기 시험."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import apply_483_human_observations as t  # noqa: E402
import grm_findings as gf  # noqa: E402
import raw_versioning as rv  # noqa: E402

PDF = b"%PDF-1.4 sample"
SHA = hashlib.sha256(PDF).hexdigest()
D1 = "Your firm failed to calibrate the (b)(4) balance according to the written procedure."
D2 = "Cleaning of the sampling room was not conducted as the written procedure requires."


def entry(**over):
    e = {"pdf_sha256": SHA, "handwritten": False, "needs_verification": False,
         "read_method": "human-pdf-image", "read_by": "A", "read_at": "2026-12-23", "verified_by": "", "verified_at": "",
         "inspection_date": {"date": "2016-07-15", "period": "7/12-15/16", "pdf_pages": "1"},
         "observations": [{"number": "1", "pages": "1", "deficiency": D1, "detail": "Specifically, (b)(4) was used."},
                          {"number": "2", "pages": "1", "deficiency": D2, "detail": ""}]}
    e["document_id"] = "fda483-9999001"
    e["source"] = "https://www.fda.gov/media/9999001/download"
    e.update(over)
    return e


def row(**raw_over):
    raw = {"firm": "Acme Pharma", "channel": "fda-483", "media_id": "9999001", "fei_number": "1",
           "record_type": "483", "record_date": "08/22/2016", "publish_date": "01/17/2024",
           "establishment_type": "Outsourcing Facility", "country": "United States",
           "pdf_url": "https://www.fda.gov/media/9999001/download", "fda483_excerpt": "old excerpt"}
    raw.update(raw_over)
    text, sha = rv.canonical_raw(raw)
    return {"schema_version": gf.RAW_SIGNAL_SCHEMA_VERSION, "raw_signal_id": "rid-1", "source": "FDA 483",
            "source_kind": "483", "document_id": "fda483-9999001", "title": "FDA 483 — Acme Pharma",
            "firm_name": "Acme Pharma", "published_date": "2024-01-17", "raw_json": text, "row_json": "{}",
            "raw_sha256": sha, "extraction_status": "ok",
            "source_url": "https://www.fda.gov/media/9999001/download"}


def go(e=None, r=None, *, published=0, pdf=PDF, **kw):
    calls = []

    def replacer(rw, new, **k):
        calls.append((rw, new, k))
        return {"status": "applied"}
    rep = t.run([e or entry()], [r or row()], published={"rid-1": published},
                pdf_loader=None if pdf == "none" else (lambda _e: pdf), replacer=replacer, **kw)
    return rep, calls


class PreviewAndApplyTest(unittest.TestCase):
    def test_default_is_preview_and_writes_nothing(self):
        rep, calls = go()
        self.assertEqual((rep.mode, rep.planned, rep.observations, rep.applied, calls), ("dry-run", 1, 2, 0, []))

    def test_apply_goes_through_versioned_write_and_keeps_other_fields(self):
        r = row()
        rep, calls = go(r=r, apply=True)
        self.assertEqual((rep.applied, rep.errors), (1, []))
        (rw, new, kw), = calls
        self.assertIs(rw, r)
        self.assertEqual(kw["change_kind"], "repair")
        old = json.loads(r["raw_json"])
        self.assertEqual({k: new[k] for k in old}, old, "있던 칸은 하나도 바뀌지 않는다")
        self.assertEqual(set(new) - set(old), {t.OBS_KEY, t.NOTE_KEY, t.DATE_KEY})
        self.assertEqual([o["deficiency"] for o in new[t.OBS_KEY]], [D1.replace("(b)(4)", "[redacted]"), D2])
        self.assertEqual(new[t.NOTE_KEY]["pdf_sha256"], SHA)
        self.assertEqual(gf.inspection_date_from_raw({"raw_json": new}), "2016-07-15", "원본 날짜가 목록 날짜를 이긴다")

    def test_ai_reading_is_recorded_as_ai_and_never_as_human(self):
        e = entry(read_method="ai-pdf-image", cross_checked_by="B", cross_checked_at="2026-12-23")
        rep, calls = go(e, apply=True)
        self.assertEqual(rep.applied, 1)
        (_rw, new, kw), = calls
        note = new[t.NOTE_KEY]
        self.assertEqual((note["method"], note["cross_checked_by"], note["verified_by"]), ("ai-pdf-image", "B", ""))
        self.assertEqual(kw["diff_summary"]["source"], "ai-pdf-image")
        self.assertNotIn("human", json.dumps([note, new[t.DATE_KEY], kw["diff_summary"]]))

    def test_no_observations_note_is_removed_when_observations_are_added(self):
        _rep, calls = go(r=row(fda483_body_check={"result": "no-observations", "method": "auto"}), apply=True)
        self.assertNotIn("fda483_body_check", calls[0][1])

    def test_read_method_has_no_default(self):
        for bad in ("", None, "human"):
            self.assertEqual(t.check_entry(entry(read_method=bad)), "no-read-method")

    def test_ai_cross_check_does_not_replace_human_verification(self):
        e = entry(handwritten=True, read_method="ai-pdf-image", cross_checked_by="B", cross_checked_at="2026-12-23")
        self.assertEqual(t.check_entry(e), "not-verified")

    def test_apply_uses_replace_raw_with_the_read_fingerprint(self):
        seen = {}

        class Resp:
            status_code = 200

            @staticmethod
            def json():
                return {"status": "applied"}

        def post(url, **kw):
            seen.update(url=url, body=kw["json"])
            return Resp()
        from functools import partial
        r = row()
        rep = t.run([entry()], [r], published={"rid-1": 0}, pdf_loader=lambda _e: PDF, apply=True,
                    replacer=partial(rv.replace_raw, "https://x.supabase.co", "k", post=post))
        self.assertEqual(rep.applied, 1)
        self.assertTrue(seen["url"].endswith("/rpc/raw_signal_apply_version"))
        self.assertEqual(seen["body"]["p_expected_raw_sha256"], r["raw_sha256"])

    def test_apply_without_original_check_is_impossible(self):
        with self.assertRaises(ValueError):
            go(pdf="none", apply=True)
        with mock.patch.object(sys, "stderr"):
            self.assertEqual(t.main(["--input", "x.json", "--apply"]), 2)

    def test_long_text_is_not_cut(self):
        e = entry()
        e["observations"][0]["detail"] = "Specifically, " + "the record was not reviewed. " * 1500
        _rep, calls = go(e, apply=True)
        self.assertEqual(len(calls[0][1][t.OBS_KEY][0]["detail"]), len(e["observations"][0]["detail"].strip()))

    def test_only_redaction_marks_change(self):
        for before, after in {
                "WP TAMC > (b)(4) CFU/ml": "WP TAMC > [redacted] CFU/ml",
                "(b) (6), (b) (4) | T4 **15ML** lot 07 14 2016@9": "[redacted] | T4 **15ML** lot 07 14 2016@9",
                "the (b)(4) (b)(4) wipes": "the [redacted] wipes",
                "batches: (b)(4), (b)(4). USP <71>": "batches: [redacted], [redacted]. USP <71>"}.items():
            self.assertEqual(t.unify_redactions(before), after)

    def test_context_sentence_is_kept_with_the_observation(self):
        e = entry()
        e["observations"][0]["context"] = "Observations 1-5 are applicable to ophthalmic drug products for animals."
        _rep, calls = go(e, apply=True)
        self.assertTrue(calls[0][1][t.OBS_KEY][0]["detail"].startswith("Observations 1-5 are applicable"))


class RefusalTest(unittest.TestCase):
    def assertRefused(self, reason, rep, calls):
        self.assertEqual((rep.rows[0]["reason"], rep.planned, calls), (reason, 0, []))

    def test_hash_mismatch_and_missing_original(self):
        self.assertRefused("pdf-hash-mismatch", *go(pdf=b"other", apply=True))
        self.assertRefused("pdf-unavailable", *go(pdf=None, apply=True))

    def test_handwritten_or_flagged_or_illegible_needs_a_second_person(self):
        ill = entry()
        ill["observations"][1]["detail"] = "Balance " + t.ILLEGIBLE
        for e in (entry(handwritten=True), entry(needs_verification=True), ill):
            self.assertRefused("not-verified", *go(e, apply=True))
            ok = dict(e, verified_by="B", verified_at="2026-12-24")
            self.assertEqual(go(ok, apply=True)[0].applied, 1)
        self.assertRefused("bad-verifier", *go(entry(handwritten=True, verified_by="a", verified_at="2026-12-24")))

    def test_required_fields(self):
        cases = {"bad-doc-id": {"document_id": "483-1"}, "bad-source": {"source": "https://example.com/1"},
                 "no-pdf-hash": {"pdf_sha256": ""}, "no-reader": {"read_by": ""}, "no-inspection-date": {"inspection_date": {}},
                 "no-handwritten-flag": {"handwritten": None}}
        for reason, over in cases.items():
            self.assertRefused(reason, *go(entry(**over)))
        for reason, over in {"no-page": {"pages": ""}, "bad-number": {"number": "1a"}, "duplicate-number": {"number": "2"},
                             "empty-observation": {"deficiency": " "}}.items():
            e = entry()
            e["observations"][0].update(over)
            self.assertRefused(reason, *go(e))

    def test_unknown_document_and_unknown_publication_state(self):
        rep = t.run([entry()], [], published={})
        self.assertEqual(rep.rows[0]["reason"], "not-found")
        rep = t.run([entry()], [row()], published={})
        self.assertEqual(rep.rows[0]["reason"], "published-unknown")

    def test_document_the_collector_would_drop_is_refused(self):
        self.assertRefused("out-of-scope-by-rule", *go(r=row(establishment_type="Shell Egg Producer")))

    def test_observation_the_extractor_would_lose_is_refused(self):
        e = entry()
        e["observations"][1]["deficiency"] = D1          # 같은 문장 둘은 findings 에서 한 행이 된다
        self.assertRefused("extractor-mismatch:1/2", *go(e))

    def test_date_a_person_already_confirmed_is_not_changed(self):
        self.assertRefused("verified-date-differs", *go(r=row(inspection_date_verified={"date": "2016-01-01"})))


class NeverOverwriteTest(unittest.TestCase):
    def test_published_document_gets_only_the_date(self):
        rep, calls = go(published=3, apply=True, patch_dates=lambda rid, d: 3 if (rid, d) == ("rid-1", "2016-07-15") else 0)
        new = calls[0][1]
        self.assertNotIn(t.OBS_KEY, new)
        self.assertEqual((rep.rows[0]["reason"], rep.observations, rep.findings_dates_patched), ("already-published", 0, 3))

    def test_existing_raw_observations_are_kept(self):
        kept = [{"number": "1", "deficiency": "old", "detail": ""}]
        _rep, calls = go(r=row(fda_483_observations=kept), apply=True)
        self.assertEqual(calls[0][1][t.OBS_KEY], kept)

    def test_second_run_changes_nothing(self):
        _rep, calls = go(apply=True)
        r2 = row()
        r2["raw_json"], r2["raw_sha256"] = rv.canonical_raw(copy.deepcopy(calls[0][1]))
        rep, calls2 = go(r=r2, published=2, apply=True)
        self.assertEqual((rep.planned, calls2), (0, []))

    def test_out_of_scope_mark_is_lifted_only_with_observations(self):
        r = row(fda483_text_status="out-of-scope")
        del_ex = json.loads(r["raw_json"])
        del_ex.pop("fda483_excerpt")
        r["raw_json"], r["raw_sha256"] = rv.canonical_raw(del_ex)
        _rep, calls = go(r=r, apply=True)
        self.assertNotIn(t.STATUS_KEY, calls[0][1])
        self.assertIn(D2, calls[0][1][t.EXCERPT_KEY])
        _rep, calls = go(r=r, published=1, apply=True)
        self.assertEqual(calls[0][1][t.STATUS_KEY], "out-of-scope")


class InputAndFetchTest(unittest.TestCase):
    def test_load_input_rejects_wrong_schema_and_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "in.json"
            for bad in ({"schema": "x", "documents": [entry()]}, {"schema": t.SCHEMA, "documents": []},
                        {"schema": t.SCHEMA, "documents": [entry(), entry()]}):
                p.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(t.InputError):
                    t.load_input(p)
            p.write_text(json.dumps({"schema": t.SCHEMA, "documents": [entry()]}), encoding="utf-8")
            self.assertEqual(len(t.load_input(p)), 1)

    def test_blocked_by_fda_stops_further_requests(self):
        import collect_fda_483 as f
        rep = t.Report()
        load = t.pdf_from_fda(rep)
        with mock.patch.object(f, "http_get_bytes", side_effect=f.FdaBotBlockError()) as get:
            self.assertIsNone(load(entry()))
            self.assertIsNone(load(entry()))
        self.assertEqual((get.call_count, rep.pdf_fetched, len(rep.errors)), (1, 1, 1))

    def test_workflow_is_manual_preview_by_default_and_main_only(self):
        y = (ROOT / ".github" / "workflows" / "grm-fda483-human-observations.yml").read_text(encoding="utf-8")
        self.assertNotIn("schedule:", y)
        self.assertNotIn("push:", y)
        self.assertRegex(y, r"apply:\n\s+description:[^\n]*\n\s+type: boolean\n\s+default: false")
        self.assertIn('!= "refs/heads/main"', y)
        self.assertIn("--apply --fetch-pdf", y)
        run = y.split("run: |")
        self.assertTrue(all("${{ inputs" not in part.split("\n      - name:")[0] for part in run[1:]))


if __name__ == "__main__":
    unittest.main()
