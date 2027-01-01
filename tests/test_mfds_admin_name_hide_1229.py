"""위반 내용 자리에 처분 이름이 실린 행정처분 줄 숨기기 시험."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import backfill_mfds_admin_name_hide as tool  # noqa: E402
import backfill_mfds_row_split as split  # noqa: E402


def row(fid, text, scope="ok", review="accepted"):
    return {"finding_id": fid, "raw_signal_id": "r1", "document_id": "admin-1", "finding_text": text,
            "finding_text_ko": text + " 국문", "finding_language": "KO", "scope_status": scope, "review_status": review}


class FakeStore:
    """166 의 조건(옛 줄 ok · 대체 글이 모두 있고 하나 이상 공개)을 흉내 낸다."""

    def __init__(self, *rows):
        self.rows, self.writes, self.silent = {r["finding_id"]: r for r in rows}, [], False

    def findings(self, rid):
        return [dict(r) for r in self.rows.values() if r["raw_signal_id"] == rid]

    def supersede(self, items):
        self.writes.append(items)
        for it in items:
            assert self.rows[it["finding_id"]]["scope_status"] == "ok"
            assert any(self.rows[b]["scope_status"] == "ok" for b in it["superseded_by"])
            if not self.silent:
                self.rows[it["finding_id"]]["scope_status"] = "superseded"

    def unsupersede(self, ids):
        self.writes.append(ids)
        for i in ids:
            self.rows[i]["scope_status"] = "ok"


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.bad, self.good = row("bad", "처분명: 제조업무정지"), row("good", "위반 내용")
        self.store = FakeStore(self.bad, self.good)
        self.entry = {"document_id": "admin-1", "raw_signal_id": "r1", "finding_id": "bad", "keep_id": "good",
                      "finding_text_md5": split.md5(self.bad["finding_text"]),
                      "finding_text_ko_md5": split.md5(self.bad["finding_text_ko"])}

    def go(self, mode, pieces=None, **kw):
        return tool.run([self.entry], self.store, mode=mode, pieces=pieces or {}, **kw)

    def test_preview_writes_nothing(self):
        self.assertEqual(self.go("preview")["planned"], 1)
        self.assertEqual(self.store.writes, [])

    def test_apply_rollback_apply(self):
        self.assertEqual(self.go("rollback")["done"], 1)
        for mode, scope in (("apply", "superseded"), ("rollback", "ok"), ("apply", "superseded")):
            self.assertEqual(self.go(mode)["written"], 1)
            self.assertEqual((self.bad["scope_status"], self.good["scope_status"]), (scope, "ok"))
        self.assertEqual(self.go("apply")["done"], 1)
        self.assertEqual(len(self.store.writes), 3)

    def test_blocked_rows_write_nothing(self):
        cases = {"글": lambda: self.bad.update(finding_text="다른 글"), "국문": lambda: self.bad.update(finding_text_ko="다름"),
                 "문서": lambda: self.bad.update(document_id="admin-2"), "반려": lambda: self.bad.update(review_status="rejected"),
                 "따로 숨김": lambda: self.bad.update(scope_status="not_finding"),
                 "옳은 줄 숨김": lambda: self.good.update(scope_status="superseded"),
                 "옳은 줄 없음": lambda: self.store.rows.pop("good"), "숨길 줄 없음": lambda: self.store.rows.pop("bad")}
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                change()
                self.assertEqual(self.go("apply")["blocked"], 1)
                self.assertEqual(self.store.writes, [])

    def test_works_after_the_good_row_was_split(self):
        self.good["scope_status"] = "superseded"
        self.store.rows.update(p1=row("p1", "하나"), p2=row("p2", "둘", scope="fragment"))
        pieces = {"good": ["p1", "p2"]}
        self.assertEqual(self.go("apply", pieces)["blocked"], 1)      # 새 줄이 다 보이지 않는다
        self.store.rows["p2"]["scope_status"] = "ok"
        self.assertEqual(self.go("apply", pieces)["written"], 1)
        self.assertEqual(self.store.writes[0][0]["superseded_by"], ["p1", "p2"])

    def test_rollback_never_shows_a_row_someone_else_hid(self):
        self.bad["scope_status"] = "not_finding"
        self.assertEqual(self.go("rollback")["blocked"], 1)
        self.assertEqual(self.store.writes, [])

    def test_rereads_after_writing(self):
        self.store.silent = True
        self.assertEqual(self.go("apply")["failed"], 1)

    def test_only_the_asked_document(self):
        self.assertEqual(self.go("apply", doc_ids={"admin-9"})["documents"], 0)
        self.assertEqual(self.store.writes, [])


class SpecTest(unittest.TestCase):
    def test_eight_rows_known_to_the_split_table(self):
        spec = tool.load_spec()
        self.assertEqual(len({e["document_id"] for e in spec}), 8)
        self.assertEqual(len({e["finding_id"] for e in spec} | {e["keep_id"] for e in spec}), 16)
        # 나누기(2792)와 겹치는 문서: 나누기는 이 줄을 '알고 있는 줄'로 두므로 어느 쪽을 먼저 해도 된다.
        table = {e["document_id"]: e for e in split.load_spec()}
        both = [e for e in spec if e["document_id"] in table]
        self.assertEqual({e["document_id"] for e in both}, {"admin-2026008776", "admin-2026009255"})
        for e in both:
            self.assertEqual(table[e["document_id"]]["finding_id"], e["keep_id"])
            self.assertIn(e["finding_id"], table[e["document_id"]]["siblings"])
        self.assertEqual(set(tool.split_pieces()) & {e["keep_id"] for e in spec}, {e["keep_id"] for e in both})

    def test_workflow_runs_it_from_the_same_guarded_job(self):
        wf = (ROOT / ".github/workflows/grm-mfds-row-split.yml").read_text(encoding="utf-8")
        self.assertIn("options: [split, restore, names]", wf)
        self.assertIn('backfill_mfds_admin_name_hide.py "--mode=${IN_MODE}" "--doc-ids=${IN_DOC_IDS}"', wf)


if __name__ == "__main__":
    unittest.main()
