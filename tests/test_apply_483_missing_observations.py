"""빠진 FDA 483 관찰 넣기(`apply_483_missing_observations.py`) — 넣기·떼어 내기·되돌리기·거부."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import apply_483_missing_observations as m  # noqa: E402
import findings_extractors as fe  # noqa: E402
import raw_versioning as rv  # noqa: E402

T1 = "Utensils used for drug preparation are not suitable for the operation."
T2 = "Equipment and utensils are not cleaned at appropriate intervals to prevent contamination."
T3 = "Written procedures are not followed for the cleaning of the filling room."
OWN = "Specifically, we observed discolored spatulas in the drawer used for mixing drug products."
MOVED = "Specifically, the mixer was wiped with a discolored rag that had been near the sink."
BEFORE = f"{OWN} OBSERV ATON 2 {T2} {MOVED}"


def raw() -> dict:
    return {"firm": "Example Pharma", "media_id": "1", "record_date": "2024-01-05", "establishment_type": "Drug Manufacturer",
            "pdf_url": "https://www.fda.gov/media/1/download",
            "fda_483_observations": [{"number": "1", "deficiency": T1, "detail": BEFORE},
                                     {"number": "3", "deficiency": T3, "detail": "Specifically, no record was kept."}]}


def row(data: dict | None = None) -> dict:
    text, sha = rv.canonical_raw(data or raw())
    return {"raw_signal_id": "rawsig-" + "a" * 24, "source": "FDA 483", "document_id": "fda483-10001", "firm_name": "Example Pharma",
            "schema_version": "grm-raw-signal/v1", "raw_json": text, "raw_sha256": sha, "row_json": "{}",
            "source_url": "https://www.fda.gov/media/1/download", "collected_at": "2024-02-01T00:00:00+00:00",
            "published_date": "2024-02-01", "event_date": "2024-01-05", "title": "Example",
            "source_kind": "483", "extraction_status": "complete"}


def entry() -> dict:
    e = {"document_id": "fda483-10001",
         "cut": [{"number": "1", "deficiency_md5": m._md5(T1), "detail_before": BEFORE, "detail_after": OWN}],
         "add": [{"number": "2", "deficiency": T2, "detail": MOVED, "finding_id": "x"}]}
    data = raw()
    data["fda_483_observations"] = m.plan(data["fda_483_observations"], e)
    ids = {f["finding_text"]: f["finding_id"] for f in fe.findings_from_raw_signal(row(data))}
    e["add"][0]["finding_id"] = ids[T2]
    return e


class PlanTest(unittest.TestCase):
    def test_added_in_number_order_and_host_cut(self):
        out = m.plan(raw()["fda_483_observations"], entry())
        self.assertEqual([(o["number"], o["detail"]) for o in out],
                         [("1", OWN), ("2", MOVED), ("3", "Specifically, no record was kept.")])

    def test_revert_restores_the_original(self):
        old = raw()["fda_483_observations"]
        self.assertEqual(m.plan(m.plan(old, entry()), entry(), revert=True), old)

    def test_second_run_does_nothing(self):
        old = raw()["fda_483_observations"]
        self.assertIsNone(m.plan(m.plan(old, entry()), entry()))
        self.assertIsNone(m.plan(old, entry(), revert=True))

    def test_changed_host_is_refused(self):
        old = raw()["fda_483_observations"]
        old[0]["detail"] += " Edited later."
        with self.assertRaisesRegex(m.PlanError, "host-changed:1"):
            m.plan(old, entry())

    def test_masked_old_text_is_matched_by_md5(self):
        """옛 글의 이름을 가려 적은 입력 — 원래 글은 md5 로 찾고, 되돌리면 가린 글, 그 뒤 다시 넣기도 된다."""
        old, e = raw()["fda_483_observations"], entry()
        cut = e["cut"][0]
        cut["detail_before"] = BEFORE.replace("the sink", "[recipient]")
        with self.assertRaisesRegex(m.PlanError, "host-changed:1"):
            m.plan(old, e)
        cut["detail_before_md5"] = m._md5(BEFORE)
        done = m.plan(old, e)
        self.assertEqual(done, m.plan(old, entry()))
        back = m.plan(done, e, revert=True)
        self.assertEqual(back[0]["detail"], cut["detail_before"])
        self.assertEqual(m.plan(back, e), done)
        old[0]["detail"] += " Edited later."
        with self.assertRaisesRegex(m.PlanError, "host-changed:1"):
            m.plan(old, e)

    def test_lost_sentence_is_refused_unless_listed(self):
        e = entry()
        e["add"][0]["detail"] = "Specifically, the mixer was wiped."
        with self.assertRaisesRegex(m.PlanError, "text-lost"):
            m.plan(raw()["fda_483_observations"], e)
        e["dropped"] = ["with a discolored rag that had been near the sink"]
        self.assertEqual(len(m.plan(raw()["fda_483_observations"], e)), 3)
        del e["dropped"]
        e["dropped_md5"] = [hashlib.md5(b"with a discolored rag that had been near the sink").hexdigest()]
        self.assertEqual(len(m.plan(raw()["fda_483_observations"], e)), 3)
        e["dropped_md5"] = ["0" * 32]
        with self.assertRaisesRegex(m.PlanError, "text-lost"):
            m.plan(raw()["fda_483_observations"], e)

    def test_half_added_document_is_refused(self):
        e = entry()
        e["add"].append({"number": "4", "deficiency": "Another observation title that is long enough.", "detail": "", "finding_id": "y"})
        half = m.plan(raw()["fda_483_observations"], entry())
        with self.assertRaisesRegex(m.PlanError, "partly-added"):
            m.plan(half, e)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.writes: list = []
        self.inserts: list = []

    def replacer(self, r, new_raw, **kw):
        text, sha = rv.canonical_raw(new_raw)
        self.writes.append((r["raw_sha256"], json.loads(text), kw))
        return {"status": "applied", "new_raw_json": text, "new_raw_sha256": sha}

    def insert(self, old, new):
        self.inserts.append((old, new))
        return 1

    def test_preview_writes_nothing(self):
        rep = m.run([entry()], [row()])
        self.assertEqual((rep.mode, rep.planned, rep.added, rep.cut, rep.applied, rep.skipped), ("dry-run", 1, 1, 1, 0, 0))

    def test_apply_then_insert_findings(self):
        rep = m.run([entry()], [row()], replacer=self.replacer, insert_findings=self.insert)
        self.assertEqual((rep.applied, rep.findings_inserted, rep.errors), (1, 1, []))
        self.assertEqual(self.writes[0][0], row()["raw_sha256"])
        self.assertEqual(self.writes[0][2]["change_kind"], "repair")
        only = {k for k, v in self.writes[0][1].items() if v != raw().get(k)}
        self.assertEqual(only, {"fda_483_observations"})

    def test_rerun_finishes_missing_findings_only(self):
        data = raw()
        data["fda_483_observations"] = m.plan(data["fda_483_observations"], entry())
        rep = m.run([entry()], [row(data)], replacer=self.replacer, insert_findings=self.insert)
        self.assertEqual((rep.unchanged, self.writes, len(self.inserts)), (1, [], 1))
        self.assertEqual(json.loads(self.inserts[0][0]["raw_json"]), raw())

    def test_rerun_insert_failure_is_reported_not_raised(self):
        data = raw()
        data[m.OBS_KEY] = m.plan(data[m.OBS_KEY], entry())

        def boom(old, new):
            raise RuntimeError("insert failed")
        rep = m.run([entry()], [row(data)], replacer=self.replacer, insert_findings=boom)
        self.assertEqual((rep.unchanged, rep.findings_inserted, len(rep.errors)), (1, 0, 1))

    def test_revert_does_not_insert(self):
        data = raw()
        data["fda_483_observations"] = m.plan(data["fda_483_observations"], entry())
        rep = m.run([entry()], [row(data)], revert=True, replacer=self.replacer, insert_findings=self.insert)
        self.assertEqual((rep.applied, self.inserts, self.writes[0][1]), (1, [], raw()))

    def test_wrong_finding_id_is_refused(self):
        e = entry()
        e["add"][0]["finding_id"] = "finding-wrong"
        rep = m.run([e], [row()], replacer=self.replacer)
        self.assertEqual((rep.skipped, self.writes), (1, []))
        self.assertIn("extractor-mismatch", rep.rows[0]["result"])

    def test_vanishing_fragment_title_must_be_listed(self):
        """새 관찰이 "AMENDMENT 1" 조각을 밀어내는 문서 — 명단에 적은 조각만 사라질 수 있다."""
        def ids(old, new, retired):
            with mock.patch.object(fe, "findings_from_raw_signal", side_effect=[old, new]):
                return m.extraction_problem(row(), raw(), raw(), {**entry_ids, "retired": retired})
        entry_ids = {"add": [{"number": "2", "deficiency": T2, "finding_id": "f2"}]}
        old = [{"finding_id": "f1", "finding_text": T1}, {"finding_id": "fx", "finding_text": "AMENDMENT 1"}]
        new = [{"finding_id": "f1", "finding_text": T1}, {"finding_id": "f2", "finding_text": T2}]
        self.assertEqual(ids(old, new, ["AMENDMENT 1"]), "")
        self.assertEqual(ids(old, new, []), "finding-lost:AMENDMENT 1")
        self.assertIn("finding-lost", ids([*old, {"finding_id": "f3", "finding_text": T3}], new, ["AMENDMENT 1"]))

    def test_missing_document_is_reported(self):
        self.assertEqual(m.run([entry()], []).rows[0]["result"], "skip:not-found")


class InsertTest(unittest.TestCase):
    def call(self, entries, new):
        seen: dict = {}

        def followup(base, key, changes, **kw):
            seen.update(kw)
            seen["live"] = kw["get_rows"]()
            return {"errors": [], "write_errors": 0, "inserted": 1}, {}

        live = [{"finding_id": "finding-a", "scope_status": "fragment"}, {"finding_id": "finding-b", "scope_status": "ok"}]
        n = m.insert_added("u", "k", entries, {}, new, followup=followup, get_rows=lambda *a, **k: live)
        return n, seen

    def test_only_listed_ids_and_fragment_rows_do_not_pair(self):
        e = entry()
        n, seen = self.call([e], {"document_id": e["document_id"]})
        self.assertEqual(n, 1)
        self.assertEqual(seen["insert_ids"], {a["finding_id"] for a in e["add"]})
        self.assertEqual([r["finding_id"] for r in seen["live"]], ["finding-b"])

    def test_unknown_document_inserts_nothing(self):
        with self.assertRaises(RuntimeError):
            self.call([entry()], {"document_id": "fda483-none"})


class InputTest(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "in.json"
            p.write_text(json.dumps(data), encoding="utf-8")
            return m.load_input(p)

    def test_input_rules(self):
        good = {"schema": m.SCHEMA, "documents": [entry()]}
        self.assertEqual(len(self.load(good)), 1)
        twice = copy.deepcopy(good)
        twice["documents"].append(entry())
        empty = copy.deepcopy(good)
        empty["documents"][0]["add"] = []
        no_before = copy.deepcopy(good)
        del no_before["documents"][0]["cut"][0]["detail_before"]
        bad_md5 = copy.deepcopy(good)
        bad_md5["documents"][0]["cut"][0]["detail_before_md5"] = "abc"
        for bad in (twice, empty, no_before, bad_md5, {"schema": "x", "documents": [entry()]}):
            with self.assertRaises(m.InputError):
                self.load(bad)


class WorkflowTest(unittest.TestCase):
    def test_manual_preview_by_default_and_main_only(self):
        root = Path(__file__).resolve().parents[1]
        y = (root / ".github" / "workflows" / "grm-fda483-missing-observations.yml").read_text(encoding="utf-8")
        self.assertNotIn("schedule:", y)
        self.assertNotIn("push:", y)
        for name in ("apply", "revert"):
            self.assertRegex(y, name + r":\n\s+description:[^\n]*\n\s+type: boolean\n\s+default: false")
        self.assertIn('!= "refs/heads/main"', y)
        self.assertTrue(all("${{ inputs" not in part.split("\n      - name:")[0] for part in y.split("run: |")[1:]))


if __name__ == "__main__":
    unittest.main()
