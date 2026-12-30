"""회원 시그널 워크플로 네 곳의 스크립트를 가짜 gh·jq·python 으로 실제 `bash -e` 에서 돌린다.

깃허브의 기본 셸이 `bash -e` 라 python 이 실패로 끝나면 요약과 이슈를 쓰지 못하고 멈춰 있었다.
실패는 그대로 실패로 끝나야 하고, 그 전에 요약과 이슈를 남겨야 한다."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")          # 윈도의 bash 는 WSL 일 수 있다
BASH = str(_GIT_BASH) if _GIT_BASH.is_file() else shutil.which("bash")

GH = """#!/bin/bash
echo "$1 $2 $3" >> calls.txt
[ "$2" = list ] && echo '[]'
[ "$2" = "${GH_FAILS:-}" ] && exit 1
exit 0
"""
JQ = """#!/bin/bash
case "$2" in *OPEN*) printf '%s' "$OPEN" ;; esac
"""
PY = """#!/bin/bash
case "$1" in *.py) ;; *) exec "$REAL_PY" "$@" ;; esac
echo '{"가짜": 1}' | tee mfds_signal_product_report.json mfds_signal_lookup_report.json
[ -n "$NEW" ] && printf '%s' "$NEW" > new.md
exit "$PY_RC"
"""


def script(workflow: str, step: str) -> str:
    text = (ROOT / f".github/workflows/grm-{workflow}.yml").read_text(encoding="utf-8")
    body = text.split(f"- name: {step}\n")[1].split("        run: |\n")[1]
    return textwrap.dedent(body[:body.index("          exit $rc\n") + len("          exit $rc\n")])


ISSUE = [("ema-signals", "Read the EMA recommendations"), ("mhra-signals", "Read the MHRA list")]
ALL = ISSUE + [("ema-nitrosamines", "Read the EMA table"), ("mfds-signal-products", "Link (dry-run unless apply=true)"),
               ("mfds-signal-products", "Look up (dry-run unless apply=true)")]


@unittest.skipUnless(BASH, "bash 가 없다")
class Scripts(unittest.TestCase):
    def go(self, where, rc, *, new="", open_="", apply=True, **env):
        with tempfile.TemporaryDirectory() as d:
            box = Path(d)
            (box / "bin").mkdir()
            for name, text in (("gh", GH), ("jq", JQ), ("python", PY)):
                (box / "bin" / name).write_text(text, encoding="utf-8", newline="\n")
                (box / "bin" / name).chmod(0o755)
            (box / "run.sh").write_text(script(*where), encoding="utf-8", newline="\n")
            (box / "calls.txt").touch()
            got = subprocess.run([BASH, "-c", 'export PATH="$PWD/bin:$PATH"; exec bash -e run.sh'], cwd=box, capture_output=True, text=True, encoding="utf-8", timeout=60,
                                 env={**os.environ, "APPLY": str(apply).lower(), "IN_APPLY": str(apply).lower(), "IN_MAX_LOOKUPS": "5", "OPEN": open_, "NEW": new, "PY_RC": str(rc),
                                      "REAL_PY": Path(sys.executable).as_posix(), "GITHUB_STEP_SUMMARY": "summary.md", "PYTHONUTF8": "1", **env})
            summary = box / "summary.md"
            calls = [c for c in (box / "calls.txt").read_text(encoding="utf-8").splitlines() if not c.startswith("issue list")]
            return got.returncode, summary.read_text(encoding="utf-8") if summary.exists() else "", calls

    def test_exit_code_stays_and_the_summary_is_always_written(self):
        for where in ALL:
            for rc in (0, 1, 2):
                with self.subTest(where=where, rc=rc):
                    code, summary, _calls = self.go(where, rc)
                    self.assertEqual(code, rc)
                    self.assertRegex(summary, rf"exit: `?{rc}\b")

    def test_a_partly_failed_run_still_reports_what_it_read(self):
        for where in ISSUE:
            with self.subTest(where=where):
                self.assertEqual(self.go(where, 1, new="새 글")[::2], (1, ["issue create --title"]))
                self.assertEqual(self.go(where, 1, new="새 글", open_="7")[::2], (1, ["issue comment 7"]))
                self.assertEqual(self.go(where, 1, new="새 글", apply=False)[::2], (1, []))
                self.assertEqual(self.go(where, 0, new="새 글", open_="7", GH_FAILS="comment")[0], 2)

    def test_unread_issue_list_stops_before_reading(self):
        for where in ISSUE:                                    # 이미 알린 것을 모르면 같은 글을 다시 알리게 된다
            self.assertEqual(self.go(where, 0, new="새 글", GH_FAILS="list"), (2, "", []), where)


if __name__ == "__main__":
    unittest.main()
