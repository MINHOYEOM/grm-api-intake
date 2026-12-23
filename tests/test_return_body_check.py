"""반납 직전 본문 대조 — `본문 통과` 뒤에 바뀐 본문을 막고, 고치는 길은 열어 둔다. 실제 git 저장소로 시험한다. 오프라인."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "web", ROOT / "company" / "editorial"):
    sys.path.insert(0, str(_p))

import delta_bridge  # noqa: E402
import reply_stage as rs  # noqa: E402
import return_body_check as bc  # noqa: E402

D = "2026-12-28"
IA = "ia-66-40-X"


def _card(n):
    return {"title_issue": f"제목{n}", "summary": f"요약{n}", "key_facts": [f"가{n}", f"나{n}"],
            "en": {"title_issue": f"Title {n}", "summary": f"Summary {n}"}}


def _body():
    ids = ["wl1", "fda483-1", IA]
    return {"delta.json": {"cards": {c: _card(i) for i, c in enumerate(ids)}, "tldr": ["한 줄"], "tldr_en": ["One line"]},
            "deep_delta.json": {"wl1": {"deep_analysis": {"risk": "위험", "scope": "범위"}}},
            "scaffold.json": {"schema_version": "v1", "brief": {"run_date_kst": D},
                              "cards": [{"id": c, "headline_target": f"회사{i}", "facts": {"번호": i}} for i, c in enumerate(ids)]}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "company" / "run" / D
        self.folder.mkdir(parents=True)
        self._git("init", "-q", "-b", "work")
        for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
            self._git("config", k, v)
        for name, value in (("ROOT", self.root), ("assemble", None), ("materials", None)):
            p = mock.patch.object(rs, name, value) if name == "ROOT" else mock.patch.object(rs, name, return_value={"cards": []})
            p.start()
            self.addCleanup(p.stop)
        for p in (mock.patch.object(rs.reply_cards, "load", return_value={}),
                  mock.patch.object(rs, "settle", return_value={"filled": 1, "blank": [], "none": []})):
            p.start()
            self.addCleanup(p.stop)
        self.body = _body()

    def _git(self, *a):
        return subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True, encoding="utf-8").stdout.strip()

    def _put(self, name, value, indent=1):
        (self.folder / name).write_text(json.dumps(value, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8", newline="\n")

    def _commit(self, *names):
        self._git("add", "-A")
        self._git("commit", "-q", "-m", "x")
        return self._git("rev-parse", "HEAD")

    def _status(self, status, **more):
        self._put("copyedit.json", {"status": status, "published": status == "완료", "code_gate": {"ran": True, "exit": 0},
                                    "counts": {"reject": 0}, "cards": [], **more})

    def _write_body(self):
        for n, v in self.body.items():
            self._put(n, v)

    def _pass(self):
        self._write_body()
        self._status(bc.BODY_PASSED)
        return self._commit()

    def _run(self, fn, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = fn(*a)
        return rc, out.getvalue()

    def _finish(self, last=False):
        return self._run(rs.finish, self.folder, last)

    def _ce(self):
        return json.loads((self.folder / "copyedit.json").read_text(encoding="utf-8"))

    def _bridge(self):
        """브릿지처럼 커밋된 파일만 읽는다."""
        def read(_d, name):
            r = subprocess.run(["git", "show", f"HEAD:company/run/{D}/{name}"], cwd=self.root, capture_output=True)
            return r.stdout.decode("utf-8") if r.returncode == 0 else None
        return delta_bridge.load_git_run(D, read=read, baseline=lambda d: bc.baseline(self.root, "HEAD", f"company/run/{d}"))


class NormalReturnTest(Base):
    def test_reply_files_do_not_count_as_body(self):
        self._pass()
        for n in ("reply.json", "reply_check.json", "reply.r1.json", "reply_letters.json", "firm_aftermath.json"):
            self._put(n, {"issue": D, "wl": [n]})
        self._commit()
        self._put("reply.json", {"issue": D, "wl": ["고침"]})
        self._commit()
        self.assertEqual(self._finish()[0], 0)
        self._commit()
        self.assertTrue(self._bridge()["adoptable"])

    def test_week_without_reply_cards_or_late_reply_is_returned(self):
        self._pass()                                    # reply.json·reply_check.json 이 아예 없다
        rc, out = self._finish(last=True)
        self.assertEqual((rc, self._ce()["status"]), (0, "완료"), out)
        self._commit()
        self.assertTrue(self._bridge()["adoptable"])

    def test_old_flow_without_a_body_passed_record_is_returned(self):
        self._write_body()
        self._status("재작업")
        self._commit()
        self.body["delta.json"]["cards"]["wl1"]["summary"] = "고침"
        self._write_body()
        self._status("완료")
        self._commit()
        self.assertEqual(self._finish()[0], 0)
        self.assertTrue(self._bridge()["adoptable"])

    def test_manual_body_only_release_still_works(self):
        self._pass()
        run = delta_bridge.load_git_run(D, read=lambda _d, n: (self.folder / n).read_text(encoding="utf-8"), without_reply=True,
                                        baseline=lambda d: bc.baseline(self.root, "HEAD", f"company/run/{d}"))
        self.assertTrue(run["adoptable"], run["reason"])

    def test_spacing_only_is_the_same_body(self):
        self._pass()
        self._put("delta.json", self.body["delta.json"], indent=4)
        self.assertEqual(self._finish()[0], 0)


class BlockTest(Base):
    def _change(self, edit):
        edit(self.body)
        self._write_body()

    def test_each_kind_of_change_is_named_by_card_and_slot(self):
        def swap(b):
            c = b["delta.json"]["cards"]
            b["delta.json"]["cards"] = {k: c[k] for k in ("fda483-1", "wl1", IA)}

        def swap_scaffold(b):
            b["scaffold.json"]["cards"].reverse()
        cases = (
            (lambda b: b["delta.json"]["cards"][IA].update(summary="바꿈"), f"delta.json · 회사2 (`{IA}`): summary"),
            (lambda b: b["delta.json"]["cards"]["wl1"]["en"].update(summary="x"), "delta.json · 회사0 (`wl1`): en.summary"),
            (lambda b: b["delta.json"]["cards"]["wl1"]["key_facts"].reverse(), "회사0 (`wl1`): key_facts"),
            (lambda b: b["delta.json"]["cards"]["wl1"].pop("summary"), "회사0 (`wl1`): summary"),
            (lambda b: b["delta.json"]["cards"]["wl1"].update(hook_line="새 칸"), "회사0 (`wl1`): hook_line"),
            (lambda b: b["delta.json"]["cards"].pop("fda483-1"), "회사1 (`fda483-1`): 카드가 없어짐"),
            (lambda b: b["delta.json"]["cards"].update(new=_card(9)), "`new`: 카드가 늘어남"),
            (swap, "delta.json: 카드 순서"),
            (lambda b: b["delta.json"].update(tldr_en=["x"]), "delta.json: tldr_en"),
            (lambda b: b["deep_delta.json"]["wl1"]["deep_analysis"].update(risk="x"), "deep_delta.json · 회사0 (`wl1`): deep_analysis.risk"),
            (lambda b: b["scaffold.json"]["cards"][1]["facts"].update(번호=7), "scaffold.json · 회사1 (`fda483-1`): facts.번호"),
            (swap_scaffold, "scaffold.json: 카드 순서"),
        )
        self._pass()
        for edit, want in cases:
            self.body = _body()
            self._change(edit)
            with self.subTest(want):
                rc, out = self._finish(last=True)       # --last 로도 지나가지 못한다
                self.assertEqual(rc, 4)
                self.assertEqual(len([x for x in out.splitlines() if x.startswith("- ")]), 1, out)
                self.assertIn(want, out)
                self.assertEqual(self._ce()["status"], bc.BODY_PASSED)

    def test_missing_or_new_body_file(self):
        self._pass()
        (self.folder / "deep_delta.json").unlink()
        rc, out = self._finish()
        self.assertEqual(rc, 4)
        self.assertIn("deep_delta.json: 파일이 없어짐", out)

    def test_printed_command_brings_the_body_back(self):
        self._pass()
        self._change(lambda b: b["delta.json"]["cards"][IA].update(summary="바꿈"))
        self._commit()
        _, out = self._finish()
        cmd = next(x.strip() for x in out.splitlines() if x.strip().startswith("git checkout"))
        self._git(*cmd.split()[1:])
        self._commit()
        self.assertEqual(self._finish()[0], 0)
        self._commit()
        self.assertTrue(self._bridge()["adoptable"])

    def test_bridge_catches_a_return_that_skipped_the_tool(self):
        self._pass()
        self._change(lambda b: b["delta.json"]["cards"][IA].update(summary="바꿈"))
        self._status("완료")
        self._commit()
        run = self._bridge()
        self.assertFalse(run["adoptable"])
        self.assertIn(f"회사2 (`{IA}`): summary", run["reason"])
        self.assertEqual(self._finish()[0], 4)          # `완료` 여도 '이미 반납한 호' 로 지나치지 않는다

    def test_unreadable_history_is_not_a_pass_at_the_bridge(self):
        self._pass()
        self._status("완료")

        def broken(_d):
            raise bc.HistoryError("x")
        run = delta_bridge.load_git_run(D, read=lambda _d, n: (self.folder / n).read_text(encoding="utf-8"), baseline=broken)
        self.assertFalse(run["adoptable"])
        self.assertIn("대조하지 못함", run["reason"])

    def test_shallow_copy_is_not_mistaken_for_a_record(self):
        self._pass()
        self._change(lambda b: b["delta.json"]["cards"][IA].update(summary="바꿈"))
        self._commit()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            subprocess.run(["git", "clone", "-q", "--depth", "1", self.root.as_uri(), tmp + "/c"], check=True, capture_output=True)
            with self.assertRaises(bc.HistoryError):
                bc.baseline(tmp + "/c", "HEAD", f"company/run/{D}")

    def test_real_bridge_reads_the_record_by_default(self):
        with mock.patch.object(delta_bridge, "git_read_run_file", side_effect=lambda _d, n: (self.folder / n).read_text(encoding="utf-8")), \
                mock.patch.object(delta_bridge, "git_body_baseline", side_effect=lambda d: bc.baseline(self.root, "HEAD", f"company/run/{d}")) as b:
            self._pass()
            self._change(lambda x: x["delta.json"]["cards"][IA].update(summary="바꿈"))
            self._status("완료")
            self.assertFalse(delta_bridge.load_git_run(D)["adoptable"])
            b.assert_called_once_with(D)


class RecheckTest(Base):
    def setUp(self):
        super().setUp()
        self._pass()
        self._put("reply.json", {"issue": D, "by": "회신 칸 기자"})
        self.body["delta.json"]["cards"]["wl1"]["summary"] = "바르게 고침"
        self._write_body()
        self._commit()
        self.gates = mock.patch.object(rs.subprocess, "run", side_effect=self._sub)
        self.gate_exit, self.real = 0, subprocess.run
        self.gates.start()
        self.addCleanup(self.gates.stop)

    def _sub(self, cmd, **kw):
        if cmd[0] == "git":
            return self.real(cmd, **kw)
        return mock.Mock(returncode=self.gate_exit, stdout="빠진 카드", stderr="")

    def _recheck(self, by="본문 교열", reason="날짜 오기"):
        return self._run(rs.recheck, self.folder, by, reason)

    def test_corrected_body_passes_again_and_is_returned(self):
        self.assertEqual(self._finish()[0], 4)
        self.assertEqual(self._recheck()[0], 0)
        rec = self._ce()["body_recheck"][0]
        self.assertEqual((rec["by"], rec["reason"]), ("본문 교열", "날짜 오기"))
        self.assertIn("summary", rec["changed"][0])
        self.assertEqual(self._finish()[0], 4)          # 커밋하기 전에는 새 기준이 아니다
        self._commit()
        self.assertEqual(self._finish()[0], 0)
        self._commit()
        self.assertTrue(self._bridge()["adoptable"])

    def test_already_returned_issue_can_also_be_passed_again(self):
        self._status("완료")
        self._commit()
        self.assertFalse(self._bridge()["adoptable"])
        self.assertEqual(self._recheck()[0], 0)
        self.assertEqual((self._ce()["status"], self._ce()["published"]), (bc.BODY_PASSED, False))
        self._commit()
        self.assertEqual(self._finish()[0], 0)
        self._commit()
        self.assertTrue(self._bridge()["adoptable"])

    def test_reply_writer_and_failed_gate_cannot_pass_it(self):
        self.assertEqual(self._recheck(by="회신 칸 기자")[0], 2)
        self.gate_exit = 1
        self.assertEqual(self._recheck()[0], 1)
        self.assertNotIn("body_recheck", self._ce())

    def test_never_passed_body_cannot_use_it(self):
        for status in ("재작업", "보류", "실패"):
            self._status(status)
            self.assertEqual(self._recheck()[0], 2)


if __name__ == "__main__":
    unittest.main()
