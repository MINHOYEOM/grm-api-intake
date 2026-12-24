"""[12-24] --sync-findings-from-raw — 옛 값이 보관본과 같을 때만, 기본 미리보기."""
from __future__ import annotations

import json
import unittest

import backfill_483_inspectors_from_body as ib

RAW = ["Bryan A Galvez", "Stephanie A Slater"]
OLD = ["Bryan A Galvez"]


def raw_row(names=RAW):
    return {"document_id": "d1", "raw_signal_id": "r1", "raw_json": json.dumps({"fda483_inspectors": names})}


BACKUP = [{"doc": "d1", "rsid": "r1", "fnames": OLD, "rnames": RAW, "fids": ["f1", "f2", "f3"]}]


class Fake:
    def __init__(self, cur):
        self.cur = dict(cur)
        self.patches = []

    def fetch(self, rid):
        return [{"finding_id": k, "inspector_names": v} for k, v in self.cur.items()], ""

    def patch(self, ids, old, new):
        self.patches.append((list(ids), list(old), list(new)))
        n = 0
        for i in ids:
            if self.cur.get(i) == old:      # 서버 쪽 정확 일치 조건
                self.cur[i] = list(new); n += 1
        return n, ""


class SyncTest(unittest.TestCase):
    def run_sync(self, cur, *, apply, rows=None, docs=("d1",)):
        fk = Fake(cur)
        res = ib.sync_findings_from_raw(rows or [raw_row()], BACKUP, list(docs), apply=apply,
                                        fetch_findings=fk.fetch, patcher=fk.patch if apply else None)
        return res, fk

    def test_preview_counts_and_never_writes(self):
        res, fk = self.run_sync({"f1": OLD, "f2": OLD, "f3": OLD}, apply=False)
        self.assertEqual((res["mode"], res["expected_rows"], res["matching_rows"], res["patched_rows"]), ("preview", 3, 3, 0))
        self.assertEqual(fk.patches, [])

    def test_apply_changes_only_rows_equal_to_old_value_and_reports_remaining(self):
        res, fk = self.run_sync({"f1": OLD, "f2": OLD, "f3": ["Somebody Else"]}, apply=True)
        self.assertEqual(res["patched_rows"], 2)
        self.assertEqual(fk.cur["f3"], ["Somebody Else"])                     # 다른 값은 건드리지 않는다
        self.assertEqual(res["remaining_mismatch"], 1)
        self.assertTrue(any("drifted 1" in e for e in res["errors"]))

    def test_already_synced_rows_are_left_alone(self):
        res, fk = self.run_sync({"f1": RAW, "f2": OLD, "f3": RAW}, apply=True)
        self.assertEqual(res["patched_rows"], 1)
        self.assertEqual(res["remaining_mismatch"], 0)
        self.assertEqual(res["errors"], [])

    def test_raw_changed_since_backup_skips_the_document(self):
        res, fk = self.run_sync({"f1": OLD}, apply=True, rows=[raw_row(["Someone New"])])
        self.assertEqual(fk.patches, [])
        self.assertTrue(any("raw-changed" in e for e in res["errors"]))

    def test_only_listed_documents(self):
        res, fk = self.run_sync({"f1": OLD}, apply=True, docs=())
        self.assertEqual(res["docs"], [])
        self.assertEqual(fk.patches, [])

    def test_document_not_in_backup_is_an_error(self):
        res, _ = self.run_sync({"f1": OLD}, apply=False, docs=("dX",))
        self.assertTrue(any("not-in-backup" in e for e in res["errors"]))

    def test_two_old_value_groups_in_one_document(self):
        backup = [dict(BACKUP[0], fids=["f1"]), {"doc": "d1", "rsid": "r1", "fnames": ["B"], "rnames": RAW, "fids": ["f2"]}]
        fk = Fake({"f1": OLD, "f2": ["B"]})
        res = ib.sync_findings_from_raw([raw_row()], backup, ["d1"], apply=True, fetch_findings=fk.fetch, patcher=fk.patch)
        self.assertEqual((res["patched_rows"], res["remaining_mismatch"], len(res["docs"])), (2, 0, 2))

    def test_fingerprint_backup_has_no_names_and_report_has_no_names(self):
        old = ["Ivo Quellmar", "Tess Brandor"]       # 지어낸 이름
        sha = ib.names_sha256(old)
        backup = [{"doc": "d1", "rsid": "r1", "old_sha256": sha, "rnames": RAW, "fids": ["f1", "f2"]}]
        fk = Fake({"f1": old, "f2": old})
        res = ib.sync_findings_from_raw([raw_row()], backup, ["d1"], apply=True, fetch_findings=fk.fetch, patcher=fk.patch)
        self.assertEqual((res["patched_rows"], res["remaining_mismatch"], res["errors"]), (2, 0, []))
        self.assertEqual(fk.patches[0][1], old)                 # 조건엔 방금 읽은 현재 값
        text = json.dumps(res, ensure_ascii=False)
        for n in old:
            self.assertNotIn(n, text)
        self.assertIn(sha[:8], text)

    def test_fingerprint_mismatch_is_skipped(self):
        backup = [{"doc": "d1", "rsid": "r1", "old_sha256": ib.names_sha256(["Ivo Quellmar"]), "rnames": RAW, "fids": ["f1"]}]
        fk = Fake({"f1": ["Someone Else"]})
        res = ib.sync_findings_from_raw([raw_row()], backup, ["d1"], apply=True, fetch_findings=fk.fetch, patcher=fk.patch)
        self.assertEqual((res["patched_rows"], fk.patches), (0, []))
        self.assertTrue(any("drifted 1" in e for e in res["errors"]))
        self.assertNotIn("Someone Else", json.dumps(res, ensure_ascii=False))

    def test_cli_requires_doc_ids(self):
        with self.assertRaises(SystemExit):
            ib.main(["--sync-findings-from-raw", "x.json"])


if __name__ == "__main__":
    unittest.main()
