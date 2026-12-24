#!/usr/bin/env python3
"""raw_row_repair — 정정표 검증·전수 대조·멈춤·다른 칸 불변·내용 지문 불변·되돌리기."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import raw_row_repair as rr  # noqa: E402
import raw_update  # noqa: E402
from grm_findings import canonical_json  # noqa: E402

FR = "Federal Register"
PLAN_FILE = ROOT / "docs/specs/data_fix_2026-12-24.json"


def _row(doc: str, meta: dict, raw: dict | None = None, source: str = FR) -> dict:
    raw = raw if raw is not None else {"title": f"T {doc}", "abstract": "a", "type": "Notice"}
    return {"source": source, "document_id": doc, "raw_signal_id": f"rs-{doc}",
            "raw_sha256": f"sha-{doc}", "raw_json": canonical_json(raw), "row_json": canonical_json(meta)}


def _plan(*items: dict) -> dict:
    return {"label": "t-fix", "items": list(items)}


def _item(doc: str, field: str = "signal_tier", before: str = "Tier 2", after: str = "Tier 1",
          **extra) -> dict:
    return {"source": FR, "document_id": doc, "evidence": "e",
            "changes": [{"field": field, "before": before, "after": after}], **extra}


def _write(plan: dict) -> Path:
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(plan, f)
    f.close()
    return Path(f.name)


class LoadPlanTest(unittest.TestCase):
    def test_rejects_duplicate_document(self) -> None:
        with self.assertRaises(rr.PlanError):
            rr.load_plan(_write(_plan(_item("1"), _item("1", field="qa_relevance"))))

    def test_rejects_raw_set_on_content_field(self) -> None:
        content = raw_update.CONTENT_FIELDS[FR][0]
        with self.assertRaises(rr.PlanError):
            rr.load_plan(_write(_plan(_item("1", raw_set={content: "x"}))))

    def test_rejects_same_before_after_and_repair_key(self) -> None:
        with self.assertRaises(rr.PlanError):
            rr.load_plan(_write(_plan(_item("1", before="A", after="A"))))
        with self.assertRaises(rr.PlanError):
            rr.load_plan(_write(_plan(_item("1", field=rr.REPAIR_KEY))))


class CheckTest(unittest.TestCase):
    def test_all_rows_pass_then_would_apply(self) -> None:
        plan = _plan(_item("1"), _item("2", field="comments_close", before="", after="2027-01-11",
                                       raw_set={"comments_close_on": "2027-01-11"}))
        rows = [_row("1", {"signal_tier": "Tier 2", "title": "x"}),
                _row("2", {"comments_close": "", "signal_tier": "Tier 1"})]
        results, ok = rr.check(plan, rows)
        self.assertTrue(ok)
        self.assertEqual([r["status"] for r in results], ["would_apply", "would_apply"])
        new_meta = results[1]["_new_meta"]
        self.assertEqual(new_meta["comments_close"], "2027-01-11")
        self.assertEqual(new_meta["signal_tier"], "Tier 1")          # 다른 칸 그대로
        self.assertEqual(results[1]["_new_raw"]["comments_close_on"], "2027-01-11")
        self.assertEqual(results[1]["_new_raw"][rr.REPAIR_KEY][0]["previous_raw_sha256"], "sha-2")

    def test_one_unexpected_row_blocks_everything(self) -> None:
        plan = _plan(_item("1"), _item("2"))
        rows = [_row("1", {"signal_tier": "Tier 2"}), _row("2", {"signal_tier": "Tier 3"})]
        results, ok = rr.check(plan, rows)
        self.assertFalse(ok)
        self.assertEqual(results[1]["status"], "unexpected_current")

    def test_partly_changed_multi_field_row_blocks(self) -> None:
        it = _item("1")
        it["changes"].append({"field": "qa_relevance", "before": "Unrelated", "after": "Likely"})
        _, ok = rr.check(_plan(it), [_row("1", {"signal_tier": "Tier 1", "qa_relevance": "Unrelated"})])
        self.assertFalse(ok)

    def test_already_applied_is_skipped_not_error(self) -> None:
        results, ok = rr.check(_plan(_item("1")), [_row("1", {"signal_tier": "Tier 1"})])
        self.assertTrue(ok)
        self.assertEqual(results[0]["status"], "already")

    def test_missing_and_duplicate_rows_block(self) -> None:
        _, ok = rr.check(_plan(_item("1")), [])
        self.assertFalse(ok)
        _, ok = rr.check(_plan(_item("1")), [_row("1", {"signal_tier": "Tier 2"})] * 2)
        self.assertFalse(ok)

    def test_content_fingerprint_unchanged(self) -> None:
        raw = {"title": "T", "abstract": "a", "type": "Rule", "html_url": "u"}
        results, _ = rr.check(_plan(_item("1", raw_set={"comments_close_on": "2027-01-01"})),
                              [_row("1", {"signal_tier": "Tier 2"}, raw)])
        self.assertEqual(raw_update.content_sha256(FR, raw),
                         raw_update.content_sha256(FR, results[0]["_new_raw"]))
        # raw_update.decide 도 새 판을 같은 문서로 본다 — 다음 수집이 '바뀐 문서'로 다시 쓰지 않는다
        self.assertEqual(raw_update.decide(FR, results[0]["_new_raw"], raw), {"kind": "same"})

    def test_content_change_in_new_raw_blocks(self) -> None:
        orig = rr.build_raw
        with mock.patch.object(rr, "build_raw",
                               side_effect=lambda *a: {**orig(*a), "title": "바뀐 제목"}):
            results, ok = rr.check(_plan(_item("1")), [_row("1", {"signal_tier": "Tier 2"})])
        self.assertFalse(ok)
        self.assertEqual(results[0]["status"], "content_fingerprint_changed")

    def test_others_equal_catches_extra_change(self) -> None:
        self.assertFalse(rr.others_equal({"a": 1, "b": 2}, {"a": 9, "b": 3}, {"a"}))
        self.assertFalse(rr.others_equal({"a": 1}, {"a": 9, "c": 1}, {"a"}))
        self.assertTrue(rr.others_equal({"a": 1, "b": 2}, {"a": 9, "b": 2}, {"a"}))


class ApplyTest(unittest.TestCase):
    def test_apply_uses_versioned_repair_and_stops_on_failure(self) -> None:
        plan = _plan(_item("1"), _item("2"))
        rows = [_row("1", {"signal_tier": "Tier 2"}), _row("2", {"signal_tier": "Tier 2"})]
        results, ok = rr.check(plan, rows)
        self.assertTrue(ok)
        calls = []

        def fake(base, key, row, new_raw, **kw):
            calls.append((row["document_id"], kw))
            if row["document_id"] == "2":
                raise rr.rv.ApplyVersionError("conflict")
            return {"status": "applied", "new_raw_sha256": "n"}

        with mock.patch.object(rr.rv, "replace_raw", side_effect=fake):
            done = rr.apply(results, label="t-fix", base="b", key="k")
        self.assertFalse(done)
        self.assertEqual(results[0]["status"], "applied")
        self.assertEqual(results[1]["status"], "conflict")
        kw = calls[0][1]
        self.assertEqual(kw["change_kind"], "repair")
        self.assertEqual(kw["changed_by"], "raw_row_repair:t-fix")
        self.assertEqual(json.loads(kw["record_extra"]["row_json"])["signal_tier"], "Tier 1")

    def test_main_preview_never_writes(self) -> None:
        path = _write(_plan(_item("1")))
        with mock.patch.object(rr, "resolve_supabase_service_credentials",
                               return_value=("https://x.supabase.co", "k")), \
             mock.patch.object(rr, "fetch_rows", return_value=[_row("1", {"signal_tier": "Tier 2"})]), \
             mock.patch.object(rr.rv, "replace_raw") as rep, \
             mock.patch("sys.stdout"):
            self.assertEqual(rr.main([str(path)]), 0)
        rep.assert_not_called()

    def test_main_apply_with_blocked_check_never_writes(self) -> None:
        path = _write(_plan(_item("1"), _item("2")))   # 1 은 정상, 2 만 어긋남 → 1 도 쓰지 않는다
        rows = [_row("1", {"signal_tier": "Tier 2"}), _row("2", {"signal_tier": "Tier 3"})]
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(rr, "resolve_supabase_service_credentials",
                               return_value=("https://x.supabase.co", "k")), \
             mock.patch.object(rr, "fetch_rows", return_value=rows), \
             mock.patch.object(rr.rv, "replace_raw") as rep, \
             mock.patch("sys.stdout"):
            self.assertEqual(rr.main([str(path), "--apply", "--backup", str(Path(d) / "b.json")]), 1)
        rep.assert_not_called()

    def test_verify_after(self) -> None:
        plan = _plan(_item("1"))
        before = [_row("1", {"signal_tier": "Tier 2", "x": 1})]
        self.assertEqual(rr.verify_after(plan, before, [_row("1", {"signal_tier": "Tier 1", "x": 1})]), [])
        self.assertTrue(rr.verify_after(plan, before, [_row("1", {"signal_tier": "Tier 1", "x": 2})]))
        self.assertTrue(rr.verify_after(plan, before, [_row("1", {"signal_tier": "Tier 2", "x": 1})]))


class RollbackTest(unittest.TestCase):
    def _version(self, doc: str, meta: dict, no: int = 3, by: str = "raw_row_repair:t-fix") -> dict:
        return {"raw_signal_id": f"rs-{doc}", "version_no": no, "changed_by": by,
                "raw_json": canonical_json({"title": "old"}), "row_json": canonical_json(meta)}

    def test_restores_old_version_exactly(self) -> None:
        plan = _plan(_item("1"))
        rows = [_row("1", {"signal_tier": "Tier 1"})]
        versions = [self._version("1", {"signal_tier": "Tier 2"}),
                    self._version("1", {"signal_tier": "Tier 9"}, no=1, by="other")]
        with mock.patch.object(rr.rv, "replace_raw", return_value={"status": "applied"}) as rep:
            results, ok = rr.rollback(plan, rows, versions, do_write=True, base="b", key="k")
        self.assertTrue(ok)
        self.assertEqual(results[0]["status"], "restored")
        args, kw = rep.call_args
        self.assertEqual(args[3], {"title": "old"})
        self.assertEqual(json.loads(kw["record_extra"]["row_json"]), {"signal_tier": "Tier 2"})

    def test_changed_since_blocks_all_writes(self) -> None:
        plan = _plan(_item("1"), _item("2"))
        rows = [_row("1", {"signal_tier": "Tier 1"}), _row("2", {"signal_tier": "Tier 3"})]
        versions = [self._version("1", {"signal_tier": "Tier 2"}), self._version("2", {"signal_tier": "Tier 2"})]
        with mock.patch.object(rr.rv, "replace_raw") as rep:
            results, ok = rr.rollback(plan, rows, versions, do_write=True, base="b", key="k")
        self.assertFalse(ok)
        rep.assert_not_called()
        self.assertEqual(results[1]["status"], "changed_since")


class EmitSqlTest(unittest.TestCase):
    def test_quotes_and_counts(self) -> None:
        sql = rr.emit_check_sql(_plan(_item("O'Brien")))
        self.assertIn("'O''Brien'", sql)
        self.assertNotIn("update", sql.lower())
        self.assertNotIn("delete", sql.lower())


class PlanFile20261224Test(unittest.TestCase):
    """승인 요청 묶음 — 문서번호·칸·전후 값이 승인안과 같은지."""

    def setUp(self) -> None:
        self.plan = rr.load_plan(PLAN_FILE)
        self.changes = [(i["document_id"], c) for i in self.plan["items"] for c in i["changes"]]

    def test_counts(self) -> None:
        from collections import Counter
        self.assertEqual(len(self.plan["items"]), 187)
        self.assertEqual(Counter(c["field"] for _, c in self.changes),
                         {"comments_close": 171, "signal_tier": 19, "qa_relevance": 2})

    def test_excluded_deadlines_are_not_filled(self) -> None:
        excluded = {"2026-24021", "2026-17229", "2026-15429", "2026-12937", "2026-18297", "2026-18298",
                    "2026-18300", "2026-16246", "2026-16247", "2026-13006", "2026-15339", "2026-15341"}
        filled = {d for d, c in self.changes if c["field"] == "comments_close"}
        self.assertFalse(filled & excluded)

    def test_deadlines_are_dates_and_mirror_raw(self) -> None:
        import re
        for it in self.plan["items"]:
            for c in it["changes"]:
                if c["field"] == "comments_close":
                    self.assertEqual(c["before"], "")
                    self.assertRegex(c["after"], r"^\d{4}-\d{2}-\d{2}$")
                    self.assertEqual(it["raw_set"], {"comments_close_on": c["after"]})
                    # FR 문서번호 연도보다 앞선 마감은 없다(게재일 이전 마감 가드와 같은 뜻)
                    self.assertGreaterEqual(c["after"][:4], it["document_id"][:4])
                    self.assertTrue(re.match(r"^\d{4}-\d{5}$", it["document_id"]))

    def test_tier_and_relevance_rows(self) -> None:
        tiers = {(d, c["before"], c["after"]) for d, c in self.changes if c["field"] == "signal_tier"}
        self.assertIn(("hc-82902", "Tier 1", "Tier 2"), tiers)
        self.assertIn(("D-0554-2026", "Tier 1", "Tier 2"), tiers)
        self.assertIn(("D-0184-2027", "Tier 1", "Tier 2"), tiers)
        fr_dev = {d for d, b, a in tiers if (b, a) == ("Tier 2", "Tier 1")}
        self.assertEqual(len(fr_dev), 16)
        rel = {(d, c["before"], c["after"]) for d, c in self.changes if c["field"] == "qa_relevance"}
        self.assertEqual(rel, {("D-0554-2026", "Unrelated", "Likely"), ("D-0184-2027", "Unrelated", "Likely")})


if __name__ == "__main__":
    unittest.main()
