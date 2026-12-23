"""회신 칸 단계 — 본문 통과 뒤 회신 칸을 채워 한 번에 반납한다. 회신 칸이 안 돼도 발행은 멈추지 않는다."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "web", ROOT / "tests", ROOT / "company" / "editorial"):
    sys.path.insert(0, str(_p))

import backup_gate  # noqa: E402
import delta_bridge  # noqa: E402
import reply_stage as rs  # noqa: E402
from test_delta_bridge import _COPYEDIT_OK, _git_delta, _git_reader  # noqa: E402

D = "2026-07-13"
KST = timezone(timedelta(hours=9))
BRIEF = {"cards": [{"id": "a", "headline_target": "가"}, {"id": "b", "headline_target": "나"}]}


def _body_passed() -> str:
    ce = json.loads(_COPYEDIT_OK) if isinstance(_COPYEDIT_OK, str) else dict(_COPYEDIT_OK)
    ce["status"] = rs.BODY_PASSED
    return json.dumps(ce, ensure_ascii=False)


class BridgeWaitTest(unittest.TestCase):
    def setUp(self):
        files = {"delta.json": json.dumps(_git_delta(), ensure_ascii=False), "copyedit.json": _body_passed()}
        self.read = lambda date, name: files.get(name)

    def test_same_word_everywhere(self):
        self.assertEqual(rs.BODY_PASSED, delta_bridge.BODY_PASSED)
        for name in ("copyedit.md", "next/copyedit.md", "RUN.md", "next/RUN.md"):
            self.assertIn(rs.BODY_PASSED, (ROOT / "company/editorial" / name).read_text(encoding="utf-8"), name)
        self.assertIn(f'"{rs.BODY_PASSED}"', (ROOT / ".github/workflows/grm-reply-prep.yml").read_text(encoding="utf-8"))

    def test_waits_until_1320_then_takes_it(self):
        self.assertFalse(delta_bridge.reply_wait_over(D, datetime(2026, 7, 13, 13, 19, tzinfo=KST)))
        self.assertTrue(delta_bridge.reply_wait_over(D, datetime(2026, 7, 13, 13, 20, tzinfo=KST)))
        for over in (False, True):
            with mock.patch.object(delta_bridge, "reply_wait_over", return_value=over):
                self.assertIs(delta_bridge.load_git_run(D, read=self.read)["adoptable"], over)

    def test_backup_folder_never_uses_it(self):
        self.assertFalse(delta_bridge.load_git_run(D, read=self.read, sub="backup", body_passed_ok=True)["adoptable"])

    def test_backup_treats_it_as_done(self):
        with mock.patch.object(delta_bridge, "reply_wait_over", return_value=False), \
                mock.patch.object(delta_bridge, "git_read_handoff", return_value=None):
            self.assertTrue(backup_gate.usable(delta_bridge, D, self.read, "")[0])


class FinishTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / D
        self.folder.mkdir()
        for name, value in (("assemble", BRIEF), ("materials", {})):
            self.enterContext(mock.patch.object(rs, name, return_value=value))
        self.enterContext(mock.patch.object(rs.reply_cards, "load", return_value={}))

    def _put(self, status):
        (self.folder / "copyedit.json").write_text(json.dumps({"status": status, "published": False, "counts": {"reject": 0}},
                                                              ensure_ascii=False), encoding="utf-8")

    def _get(self):
        return json.loads((self.folder / "copyedit.json").read_text(encoding="utf-8"))

    def _finish(self, blank, last=False):
        with mock.patch.object(rs, "settle", return_value={"filled": 1, "blank": blank, "none": []}):
            return rs.finish(self.folder, last)

    def test_all_filled_returns(self):
        self._put(rs.BODY_PASSED)
        self.assertEqual(self._finish([]), 0)
        ce = self._get()
        self.assertEqual((ce["status"], ce["published"], ce["reply"]["filled"], ce["counts"]), ("완료", True, 1, {"reject": 0}))

    def test_blank_asks_for_rework_and_last_records_why(self):
        self._put(rs.BODY_PASSED)
        blank = [{"card_id": "a", "firm": "가", "reason": "교열 reject: 국문에 없는 말"}]
        self.assertEqual(self._finish(blank), 3)
        self.assertEqual(self._get()["status"], rs.BODY_PASSED)
        self.assertEqual(self._finish(blank, last=True), 0)
        self.assertEqual((self._get()["status"], self._get()["reply"]["blank"]), ("완료", blank))

    def test_never_overrides_a_body_that_did_not_pass(self):
        for status in ("재작업", "보류", "실패"):
            self._put(status)
            self.assertEqual(self._finish([], last=True), 2)
            self.assertEqual(self._get()["status"], status)

    def test_broken_tool_still_returns_on_last(self):
        self._put(rs.BODY_PASSED)
        with mock.patch.object(rs, "settle", side_effect=RuntimeError("고장")):
            self.assertEqual(rs.finish(self.folder, True), 0)
        self.assertIn("고장", self._get()["reply"]["blank"][0]["reason"])


class SettleTest(unittest.TestCase):
    def _settle(self, raw, check):
        with mock.patch.object(rs, "todo", return_value=[("a", "가", "회신 옮기기")]):
            return rs.settle(raw, check, BRIEF, {}, {"docs": {}, "pool": {}, "after": {}}, D)

    def test_missing_files_leave_a_reason(self):
        self.assertEqual(self._settle(None, None)["blank"][0]["reason"], "기자 결과 없음")
        self.assertEqual(self._settle(b"{}", None)["blank"][0]["reason"], "교열 결과 없음")

    def test_unusable_material_leaves_a_reason(self):
        for raw in (b"not json", b'{"issue": "2026-07-06"}', b"[]"):
            self.assertIn("쓸 수 없음", self._settle(raw, {})["blank"][0]["reason"])

    def test_rejected_card_carries_its_reason(self):
        with mock.patch.object(rs.reply_cards, "land", return_value=(0, ["a (wl): 교열 reject: 뒤바뀜"])):
            res = self._settle(json.dumps({"issue": D}).encode(), {})
        self.assertEqual(res["blank"], [{"card_id": "a", "firm": "가", "reason": "교열 reject: 뒤바뀜"}])
        self.assertIn("가 (`a`): 교열 reject: 뒤바뀜", rs.lines(res))


class PublishTest(unittest.TestCase):
    def test_failure_restores_the_data_file_and_does_not_raise(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data, brief, out = tmp / "reply_cards.json", tmp / "b.json", tmp / "lines.md"
        data.write_text('{"wl": []}', encoding="utf-8")
        brief.write_text(json.dumps(BRIEF), encoding="utf-8")
        with mock.patch.object(rs.reply_cards, "DATA_FILE", data), mock.patch.object(rs, "_show", return_value=None), \
                mock.patch.object(rs.reply_cards, "load", return_value={}), \
                mock.patch.object(rs, "materials", return_value={"docs": {}, "pool": {}, "after": {}}), \
                mock.patch.object(rs, "settle", return_value={"filled": 1, "blank": [], "none": []}), \
                mock.patch.object(rs.reply_cards, "save", side_effect=lambda d: data.write_text("깨짐", encoding="utf-8")), \
                mock.patch.object(rs.reply_cards, "problems", return_value=["인용이 원문에 없음"]):
            self.assertEqual(rs.publish(D, brief, "origin/x", out), 10)
        self.assertEqual(data.read_text(encoding="utf-8"), '{"wl": []}')
        self.assertIn("인용이 원문에 없음", out.read_text(encoding="utf-8"))


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.wf = (ROOT / ".github/workflows/grm-web-publish.yml").read_text(encoding="utf-8")

    def test_publish_step_order_and_landing(self):
        self.assertLess(self.wf.index("reply_stage.py publish"), self.wf.index("name: 영문 슬롯 게이트"))
        self.assertLess(self.wf.index("name: 이 회사의 그 뒤"), self.wf.index("reply_stage.py publish"))
        self.assertIn("web/data/firm_aftermath.json web/data/reply_cards.json", self.wf)
        step = self.wf.split("name: 회신 칸 — 편집팀 교열", 1)[1].split("- name:", 1)[0]
        self.assertIn("continue-on-error: true", step)
        self.assertIn("git checkout -- web/data/reply_cards.json", step)

    def test_prep_runs_main_code_and_writes_one_file(self):
        prep = (ROOT / ".github/workflows/grm-reply-prep.yml").read_text(encoding="utf-8")
        self.assertIn("ref: main", prep)
        self.assertEqual(prep.count("git add"), 1)
        self.assertIn('git add -f -- "company/run/$D/firm_aftermath.json"', prep)


if __name__ == "__main__":
    unittest.main()
