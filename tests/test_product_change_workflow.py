"""grm-product-change-candidates.yml 의 'Link and report' 스크립트를 가짜 gh·python 으로 실제 bash 에서 돌린다.

글자 검사로는 잡히지 않는 것: 깃허브의 기본 셸은 `bash -e` 라, 읽지 못한 원천이 있어 python 이 1 로 끝나면
요약도 이슈도 쓰지 못하고 멈춰 있었다(실행 52781943631)."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import product_change_auto as a

ROOT = Path(__file__).resolve().parents[1]
WF = (ROOT / ".github/workflows/grm-product-change-candidates.yml").read_text(encoding="utf-8")
# CI 에는 PyYAML 이 없다: 'Link and report' 의 run: | 덩어리를 들여쓰기로 잘라 낸다
SCRIPT = textwrap.dedent(WF.split("- name: Link and report\n")[1].split("        run: |\n")[1].split("\n  failure-issue:")[0])
_GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")          # 윈도의 bash 는 WSL 일 수 있다
BASH = str(_GIT_BASH) if _GIT_BASH.is_file() else shutil.which("bash")

GH = """#!/bin/bash
echo "$1 $2 $3" >> calls.txt
if [ "$2" = list ]; then printf '%s' "$OPEN"; fi
if [ "$2" = comment ] && [ "${COMMENT_FAILS:-}" = 1 ]; then exit 1; fi
exit 0
"""
PY = """#!/bin/bash
if [ "$1" != product_change_auto.py ]; then exec "$REAL_PY" "$@"; fi
for n in new issue all; do cp "given_$n.md" "$n.md"; done
cp given_report.json product_change_report.json
exit "$PY_RC"
"""
ROW = "| `data0008-3` | 2026-12-01 | [고시](https://a.b/3) | 까닭 |"
LINE = "- [공고](https://a.b/1) 2026-02-26: 없는정"
NONE_LEFT = "지금 남은 0건입니다.\n\n<!-- 처리한 글: `data0008-3` -->\n"
NOT_YET = {"stored": "오늘 수집이 아직 없다(마지막 2026-12-30)"}


@unittest.skipUnless(BASH, "bash 가 없다")
class LinkAndReport(unittest.TestCase):
    def go(self, *, late=None, rc=None, new="", issue=NONE_LEFT, open_="7", manual=False, report=True, **env):
        rc = (1 if late else 0) if rc is None else rc
        with tempfile.TemporaryDirectory() as d:
            box = Path(d)
            (box / "bin").mkdir()
            for name, text in (("bin/gh", GH), ("bin/python", PY), ("run.sh", SCRIPT), ("given_new.md", new), ("given_issue.md", issue),
                               ("given_all.md", "요약\n"), ("given_report.json", json.dumps({"late": late or {}}, ensure_ascii=False))):
                (box / name).write_text(text, encoding="utf-8", newline="\n")
            for name in ("gh", "python"):
                (box / "bin" / name).chmod(0o755)
            got = subprocess.run([BASH, "-c", 'export PATH="$PWD/bin:$PATH"; exec bash -e run.sh'], cwd=box, capture_output=True, text=True, encoding="utf-8", timeout=60,
                                 env={**os.environ, "IN_DAYS": "14", "REPORT": str(report).lower(), "APPLY": "true", "BACKFILL": "false", "MANUAL": str(manual).lower(),
                                      "OPEN": open_, "PY_RC": str(rc), "REAL_PY": Path(sys.executable).as_posix(), "GITHUB_STEP_SUMMARY": "summary.md", "PYTHONUTF8": "1", **env})
            calls = [c for c in (box / "calls.txt").read_text(encoding="utf-8").splitlines() if not c.startswith(("issue list", "issue view"))]
            self.assertIn("요약", (box / "summary.md").read_text(encoding="utf-8"), got.stderr)
            return got.returncode, calls

    def test_nothing_left_closes_the_issue(self):
        self.assertEqual(self.go(), (0, ["issue edit 7", "issue close 7"]))
        self.assertEqual(self.go(open_=""), (0, []))                                 # 닫힌 뒤에는 할 일이 없다
        self.assertEqual(self.go(report=False), (0, []))

    def test_anything_left_keeps_it_open(self):
        for body in (ROW, LINE):
            self.assertEqual(self.go(issue=f"본문\n\n{body}\n"), (0, ["issue edit 7"]), body)
        self.assertEqual(self.go(issue=""), (0, []))                                 # 너무 길어 본문을 새로 쓰지 못한 실행

    def test_the_marks_are_what_the_code_writes(self):
        d = a.Doc("data0008-3", "MFDS", "notice-final", "2026-12-01", "고시", "https://a.b/3")
        self.assertTrue(a._row(d, a.Result("hold", why="까닭")).startswith("| `"))
        self.assertTrue(a._unmatched_line(d, a.Result("auto", unlinked=["없는정"])).startswith("- ["))
        self.assertNotRegex("\n".join([*a.HELD_HEAD, a.HELD_FOOT, a.UNMATCHED_HEAD]), r"(?m)^(\| `|- \[)")
        rec = {"schema": "grm-intake-counts/v1", "created_at": "x", "run_date_kst": "2026-12-30", "ran": list(a.INTAKE_KEYS), "sources": [{"key": k} for k in a.INTAKE_KEYS]}
        self.assertEqual(a.intake_read(rec, dt.date(2026, 12, 31)), NOT_YET["stored"])

    def test_unread_source_still_reports_but_never_closes(self):
        for late in (NOT_YET, {"board": "Timeout"}):
            self.assertEqual(self.go(late=late), (1, ["issue edit 7"]), late)
        self.assertEqual(self.go(late={"fr": "HTTP 500"}, new=ROW, issue=ROW), (1, ["issue comment 7", "issue edit 7"]))
        self.assertEqual(self.go(late=NOT_YET, manual=True), (0, ["issue edit 7"]))

    def test_new_finding_after_closing_opens_a_new_issue(self):
        self.assertEqual(self.go(open_="", new=ROW, issue=ROW), (0, ["issue create --title"]))

    def test_only_a_manual_run_before_the_intake_is_forgiven(self):
        self.assertEqual(self.go(late=NOT_YET, manual=True)[0], 0)
        self.assertEqual(self.go(late=NOT_YET)[0], 1)                                 # 예약 실행의 판정은 그대로
        for late in ({"stored": "mfds: 오류"}, {**NOT_YET, "board": "Timeout"}, {"board": "Timeout"}):
            self.assertEqual(self.go(late=late, manual=True)[0], 1, late)
        self.assertEqual(self.go(late=NOT_YET, rc=2, manual=True)[0], 2)
        self.assertEqual(self.go(late=NOT_YET, manual=True, new=ROW, issue=ROW, COMMENT_FAILS="1")[0], 2)


if __name__ == "__main__":
    unittest.main()
