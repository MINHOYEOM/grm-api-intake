"""뒤 명령이 먼저 끝나 앞 명령이 SIGPIPE(141)로 죽을 때, 그 코드가 판정을 바꾸지 않는지.

pipefail 아래 `printf 'y' | supabase …`·`… | grep -q` 는 뒤 명령이 성공해도 141 이 된다(#2686 검사에서 실제로 실패).
YAML 안의 셸을 그대로 꺼내 돌린다. 출력이 파이프 용량(64KB)을 넘는 스텁이라 옛 코드는 늘 실패한다.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_admin_backend_deploy_gate import DRIFT_MSG, WORKFLOW, _push_script

ROOT = Path(__file__).resolve().parents[1]
_BASH = shutil.which("bash")
_LONG = "i=0; while [ $i -lt 4000 ]; do echo 'filler filler filler filler filler'; i=$((i+1)); done\n"


def _run(script: str, name: str, stub: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as td:
        binp = Path(td) / "bin"
        binp.mkdir()
        (binp / name).write_bytes(("#!/bin/sh\n" + stub).encode())
        (binp / name).chmod(0o755)
        # PATH 는 셸 안에서 잡는다(윈도 bash 에서도 스텁이 먼저 잡히게).
        head = f'PATH="$(cd "{binp.as_posix()}" && pwd):/usr/bin:/bin"\nSUPABASE_DB_PASSWORD=pw\n'
        return subprocess.run([_BASH, "-c", head + script], capture_output=True, text=True,
                              timeout=60, encoding="utf-8", errors="replace")


@unittest.skipUnless(_BASH, "bash 필요")
class DbPush(unittest.TestCase):
    def test_success_is_always_zero_when_input_is_not_read(self):
        for i in range(25):
            r = _run(_push_script(), "supabase", "exit 0\n")
            self.assertEqual(r.returncode, 0, f"{i}번째: {r.stderr}")

    def test_real_exit_codes_pass_through(self):
        for rc in (1, 2, 7, 141):
            with self.subTest(rc=rc):
                self.assertEqual(_run(_push_script(), "supabase", f"echo boom; exit {rc}\n").returncode, rc)

    def test_the_answer_still_reaches_supabase(self):
        r = _run(_push_script(), "supabase", 'read a; echo "answer=[$a]"; [ "$a" = y ]\n')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("answer=[y]", r.stdout)

    def test_drift_is_recognised_in_long_output(self):
        r = _run(_push_script(), "supabase", f"echo '{DRIFT_MSG}'\n{_LONG}exit 1\n")
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        self.assertIn("::warning::", r.stdout)

    def test_nothing_is_piped_into_supabase(self):
        self.assertNotRegex(WORKFLOW.read_text(encoding="utf-8"), r"\|[ \t]*supabase\b")


@unittest.skipUnless(_BASH, "bash 필요")
class OcrLanguage(unittest.TestCase):
    def _has_eng(self, stub: str) -> bool:
        text = (ROOT / ".github/actions/setup-ocr/action.yml").read_text(encoding="utf-8")
        func = re.search(r"^ *(has_eng\(\) \{.*\})$", text, re.M).group(1)
        return _run(f"set -o pipefail\n{func}\nhas_eng", "tesseract", stub).returncode == 0

    def test_found_even_when_more_languages_follow(self):
        self.assertTrue(self._has_eng(f"echo 'List of available languages (2):'; echo eng\n{_LONG}"))

    def test_missing_or_failed_is_still_missing(self):
        self.assertFalse(self._has_eng("echo 'List of available languages (1):'; echo osd\n"))
        self.assertFalse(self._has_eng("echo header; echo eng; exit 1\n"))


class FirstLines(unittest.TestCase):
    def test_programs_are_not_cut_off_by_head(self):
        """대입의 종료 코드로 스텝이 멈추는 곳 — 끝까지 읽는 sed 로 앞줄만 고른다."""
        for name in ("grm-web-publish.yml", "grm-cloud-request.yml"):
            text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\bgit [^\n]*\|\s*head\b", name)
        backup = (ROOT / ".github/workflows/grm-db-backup.yml").read_text(encoding="utf-8")
        self.assertNotRegex(backup, r"\|\s*awk [^\n]*\bexit\b")


if __name__ == "__main__":
    unittest.main()
