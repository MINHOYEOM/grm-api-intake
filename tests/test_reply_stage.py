"""회신 칸 단계 — 본문 통과 뒤 회신 칸을 채워 한 번에 반납한다. 회신 칸 하나가 안 돼도 발행은 멈추지 않는다."""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "web", ROOT / "tests", ROOT / "company" / "editorial"):
    sys.path.insert(0, str(_p))

import backup_gate  # noqa: E402
import reply_stage as rs  # noqa: E402

D = "2026-07-13"
BRIEF = {"cards": [{"id": "a", "headline_target": "가"}, {"id": "b", "headline_target": "나"}]}


class StatusWordTest(unittest.TestCase):
    def test_same_word_everywhere(self):
        self.assertEqual(rs.BODY_PASSED, backup_gate.BODY_PASSED)
        for name in ("company/editorial/copyedit.md", "company/editorial/next/copyedit.md", "company/editorial/RUN.md",
                     "company/editorial/next/RUN.md", "company/situation-room/brief-prep.md", "company/situation-room/reply-cards.md",
                     ".github/workflows/grm-reply-prep.yml"):
            self.assertIn(rs.BODY_PASSED, (ROOT / name).read_text(encoding="utf-8"), name)


class ManualReleaseTest(unittest.TestCase):
    """`본문 통과` 는 자동 회차가 못 가져간다. 대표가 정해 손으로 켤 때만 가져간다."""

    @staticmethod
    def _read(status):
        files = {"delta.json": '{"cards": {}}', "copyedit.json": json.dumps(
            {"status": status, "code_gate": {"ran": True, "exit": 0}, "counts": {"reject": 0}, "cards": []})}
        return lambda _d, name: files.get(name)

    def test_only_the_manual_switch_takes_a_body_passed_issue(self):
        import delta_bridge
        self.assertFalse(delta_bridge.load_git_run("2026-12-28", read=self._read("본문 통과"))["adoptable"])
        self.assertTrue(delta_bridge.load_git_run("2026-12-28", read=self._read("본문 통과"), without_reply=True)["adoptable"])
        for bad in ("재작업", "보류", "실패", None):
            self.assertFalse(delta_bridge.load_git_run("2026-12-28", read=self._read(bad), without_reply=True)["adoptable"], bad)

    def test_scheduled_and_push_runs_cannot_switch_it_on(self):
        import delta_bridge
        for event in ("schedule", "push"):
            with mock.patch.dict("os.environ", {"GITHUB_EVENT_NAME": event}), \
                    mock.patch.object(delta_bridge, "bridge_from_git") as run, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(delta_bridge.main(["--publish-date", "2026-12-28", "--without-reply"]), 1)
                run.assert_not_called()
        with mock.patch.dict("os.environ", {"GITHUB_EVENT_NAME": "schedule"}), \
                mock.patch.object(delta_bridge, "bridge_from_git", return_value=0) as run:
            delta_bridge.main(["--publish-date", "2026-12-28"])
            self.assertFalse(run.call_args.kwargs["without_reply"])

    def test_workflow_input_is_off_by_default(self):
        wf = (ROOT / ".github/workflows/grm-delta-bridge.yml").read_text(encoding="utf-8")      # CI 에는 PyYAML 이 없다
        block = re.search(r"\n      without_reply:\n((?:        .*\n)+)", wf).group(1)
        self.assertRegex(block, r"(?m)^        default: false\s*$")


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


class ApprovedCardTest(unittest.TestCase):
    def test_import_alert_cards_never_enter_the_reply_stage(self):
        """승인 글 카드(수입경보)는 회신 칸 할 일이 아니고, 이 단계는 본문을 바꾸지 않는다."""
        import plan_shards
        cards = [{"id": c, "card_type": "FDA 수입경보", "headline_target": "가", "sources": {}, **slots}
                 for c, slots in plan_shards.approved_cards().items()]
        brief, kept = {"cards": cards}, json.dumps(cards, ensure_ascii=False)
        self.assertTrue(cards)
        with mock.patch.object(rs.reply_cards, "split_letters", return_value=([{"findings": []}], [{"url": "x"}])):
            res = rs.settle(None, None, brief, {}, {"docs": {"documents": []}, "edges": {}, "pool": {}, "after": {}}, D)
        self.assertEqual((res["filled"], res["blank"]), (0, []))
        self.assertEqual(json.dumps(brief["cards"], ensure_ascii=False), kept)


class PublishTest(unittest.TestCase):
    def test_failure_restores_the_data_file_and_does_not_raise(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data, brief, out = tmp / "reply_cards.json", tmp / "b.json", tmp / "lines.md"
        data.write_text('{"wl": []}', encoding="utf-8")
        brief.write_text(json.dumps(BRIEF), encoding="utf-8")
        with mock.patch.object(rs.reply_cards, "DATA_FILE", data), mock.patch.object(rs, "_show", return_value=None), \
                mock.patch.object(rs.reply_cards, "load", return_value={}), \
                mock.patch.object(rs, "materials", return_value={"docs": {}, "base": {}, "pool": {}, "after": {}}), \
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

    def test_blank_cards_come_first_in_the_publish_pr(self):
        body = self.wf.split('BODY="assemble_publish_brief', 1)[1]
        self.assertLess(body.index("회신 칸을 채우지 못한 카드가 있습니다"), body.index("FDA 본문 결손"))
        self.assertIn('          ${BODY}"', body.split("FDA 본문 결손", 1)[0])

    def test_only_unfilled_cards_go_to_the_top_and_the_issue(self):
        text = rs.lines({"filled": 0, "blank": [{"firm": "가", "card_id": "a", "reason": "대조\n실패"}],
                         "none": [{"firm": "나", "card_id": "b", "reason": "서한에 회신이 없음"}]})
        self.assertEqual([x for x in text.splitlines() if x.startswith("- 못 채움")], ["- 못 채움 · 가 (`a`): 대조 실패"])
        self.assertIn("- 실을 것 없음 · 나", text)
        self.assertEqual(self.wf.count("grep '^- 못 채움' reply_lines.md"), 2)
        self.assertNotIn("$(cat reply_lines.md)", self.wf)

    def test_prep_runs_main_code_and_adds_only_its_own_files(self):
        prep = (ROOT / ".github/workflows/grm-reply-prep.yml").read_text(encoding="utf-8")
        self.assertIn("ref: main", prep)
        self.assertEqual(prep.count("git add"), 1)
        self.assertIn('(cd "$RUNNER_TEMP/out" && ls) | sed "s|^|company/run/$D/|" | git add -f --pathspec-from-file=-', prep)
        self.assertEqual(set(re.findall(r'"\$RUNNER_TEMP/out/(\w+\.json)"', prep)), {rs.AFTERMATH, rs.LETTERS})


if __name__ == "__main__":
    unittest.main()
