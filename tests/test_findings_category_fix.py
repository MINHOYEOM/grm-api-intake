"""명단대로만 분류를 바꾸는 도구: 하나라도 다르면 아무것도 쓰지 않는다, 되돌릴 수 있다."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import findings_category_fix as cf
import findings_reclassify_service as rs

ROOT = Path(__file__).resolve().parent.parent


def _item(n, a="material_supplier_control", b="labeling_packaging", text="글"):
    return {"finding_id": f"finding-{n}", "from": a, "to": b, "reason": "원문 확인",
            "text_sha256": hashlib.sha256(text.encode()).hexdigest()}


class _Db:
    def __init__(self, n=3):
        self.rows = {f"finding-{i}": {"finding_id": f"finding-{i}", "source": cf.SOURCE_FDA_WL, "scope_status": "ok",
                                      "review_status": "accepted", "finding_text": "글",
                                      "category_code": "material_supplier_control"} for i in range(n)}
        self.writes = 0

    def get(self, ids):
        return [dict(self.rows[i]) for i in ids if i in self.rows]

    def patch(self, item):
        flt, body = cf.patch_request(item)
        row = self.rows[flt["finding_id"][3:]]
        if row["category_code"] != flt["category_code"][3:]:
            return 0
        row.update(body)
        self.writes += 1
        return 1

    def run(self, items, **kw):
        return cf.run(items, get_fn=self.get, patch_fn=self.patch, **{"apply": True, **kw})


class CategoryFixTest(unittest.TestCase):
    def setUp(self):
        self.db, self.items = _Db(), [_item(i) for i in range(3)]

    def test_preview_writes_nothing(self):
        rep = self.db.run(self.items, apply=False)
        self.assertEqual((rep["to_change"], rep["changed"], self.db.writes), (3, 0, 0))

    def test_any_difference_stops_every_write(self):
        for change, why in (({"category_code": "qc_lab_controls"}, "category"), ({"finding_text": "다른 글"}, "text_changed"),
                            ({"scope_status": "superseded"}, "not_public"), ({"review_status": "rejected"}, "not_public"),
                            ({"source": "FDA 483"}, "source"), (None, "not_found")):
            with self.subTest(why=why, change=change):
                db = _Db()
                if change is None:
                    del db.rows["finding-2"]
                else:
                    db.rows["finding-2"].update(change)
                rep = db.run(self.items)
                self.assertEqual((rep["mismatch"], rep["changed"], db.writes), (1, 0, 0))
                self.assertEqual(rep["rows"][2]["outcome"], f"mismatch:{why}")

    def test_apply_then_undo_file_and_reverse_restore(self):
        for how in ("undo", "reverse"):
            with self.subTest(how=how), tempfile.TemporaryDirectory() as d:
                db, undo = _Db(), str(Path(d) / "undo.json")
                before = {k: v["category_code"] for k, v in db.rows.items()}
                self.assertEqual(db.run(self.items, undo_path=undo)["changed"], 3)
                self.assertEqual({(r["category_code"], r["category_label_ko"]) for r in db.rows.values()},
                                 {("labeling_packaging", "표시/포장")})
                back = cf.load_list(undo) if how == "undo" else cf.reverse(self.items)
                self.assertEqual(db.run(back)["changed"], 3)
                self.assertEqual({k: v["category_code"] for k, v in db.rows.items()}, before)

    def test_rerun_continues_and_undo_holds_only_this_runs_rows(self):
        with tempfile.TemporaryDirectory() as d:
            undo = str(Path(d) / "undo.json")
            self.db.rows["finding-0"]["category_code"] = "labeling_packaging"
            rep = self.db.run(self.items, undo_path=undo)
            self.assertEqual((rep["already"], rep["changed"]), (1, 2))
            self.assertEqual([i["finding_id"] for i in cf.load_list(undo)], ["finding-1", "finding-2"])

    def test_failed_or_raced_write_is_reported(self):
        def patch(item):
            if item["finding_id"] == "finding-1":
                raise RuntimeError("http_500")
            return 0 if item["finding_id"] == "finding-2" else self.db.patch(item)
        rep = cf.run(self.items, apply=True, get_fn=self.db.get, patch_fn=patch)
        self.assertEqual((rep["changed"], len(rep["failed"])), (1, 2))

    def test_only_category_columns_are_written_behind_current_value_filter(self):
        flt, body = cf.patch_request(self.items[0])
        self.assertEqual(set(body), {"category_code", "category_label_ko"})
        self.assertEqual((flt["category_code"], flt["scope_status"]), ("eq.material_supplier_control", "eq.ok"))

    def test_bad_lists_are_refused(self):
        good = {"schema_version": cf.SCHEMA_VERSION, "source": cf.SOURCE_FDA_WL}
        for data in ({**good, "items": []}, {**good, "source": "FDA 483", "items": self.items},
                     {**good, "schema_version": "x", "items": self.items}, {**good, "items": [self.items[0]] * 2},
                     {**good, "items": [{**self.items[0], "to": "없는 분류"}]},
                     {**good, "items": [{**self.items[0], "to": self.items[0]["from"]}]},
                     {**good, "items": [{**self.items[0], "text_sha256": ""}]}):
            with tempfile.TemporaryDirectory() as d:
                f = Path(d) / "l.json"
                f.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    cf.load_list(str(f))

    def test_exit_code_tells_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "l.json"
            f.write_text(json.dumps({"schema_version": cf.SCHEMA_VERSION, "source": cf.SOURCE_FDA_WL,
                                     "items": self.items}), encoding="utf-8")
            args = ["--list", str(f), "--output", str(Path(d) / "o.json"), "--summary-md", str(Path(d) / "s.md"), "--undo", str(Path(d) / "u.json"),
                    "--supabase-url", "https://x.supabase.co", "--service-role-key", "k"]
            with mock.patch.object(cf, "_request", side_effect=lambda m, b, k, p, body=None: self.db.get(["finding-0", "finding-1", "finding-2"])):
                self.assertEqual(cf.main(args), 0)
                self.db.rows["finding-1"]["category_code"] = "qc_lab_controls"
                self.assertEqual(cf.main(args + ["--apply"]), 1)
            self.assertIn("아무것도 쓰지 않습니다", (Path(d) / "s.md").read_text(encoding="utf-8"))

    def test_reclassify_and_drift_monitor_leave_warning_letters_alone(self):
        """바로잡은 행을 매주 도는 표류 점검·재분류가 되돌리면 이 도구가 소용없다."""
        row = {**self.db.rows["finding-0"], "category_code": "labeling_packaging", "taxonomy_version": "old",
               "finding_text": "Your firm failed to clean equipment."}
        self.assertEqual(rs.plan_reclassification([row]), [])
        self.assertEqual(len(rs.plan_reclassification([{**row, "source": "FDA 483"}])), 1)

    def test_workflow_previews_by_default_and_takes_only_merged_lists(self):
        yml = (ROOT / ".github/workflows/grm-wl-findings-fix.yml").read_text(encoding="utf-8")
        self.assertIn("python findings_category_fix.py", yml)
        self.assertIn(r"^docs/findings_category_fix_[0-9A-Za-z_-]+\.json$", yml)
        self.assertIn("category_fix_undo.json", yml.split("upload-artifact", 1)[1])

    def test_lists_in_the_repo_load_and_never_name_a_row_twice(self):
        """두 명단이 같은 행을 다르게 바꾸면 나중에 적용한 쪽이 조용히 이긴다."""
        lists = sorted((ROOT / "docs").glob("findings_category_fix_*.json"))
        self.assertTrue(lists)
        ids = [i["finding_id"] for p in lists for i in cf.load_list(str(p))]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
