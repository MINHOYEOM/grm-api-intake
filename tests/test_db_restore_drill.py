#!/usr/bin/env python3
"""되살리기 연습의 배선과 순수 함수. 진짜 Postgres 로 깨뜨려 보는 시험은 tests/db_restore_drill_selftest.py(PR 검사)."""
from __future__ import annotations

import datetime as dt
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import db_restore_drill as drill  # noqa: E402

WF = ROOT / ".github" / "workflows"
DRILL = (WF / "grm-db-restore-drill.yml").read_text(encoding="utf-8")
CHECK = (WF / "grm-db-restore-drill-check.yml").read_text(encoding="utf-8")
BACKUP = (WF / "grm-db-backup.yml").read_text(encoding="utf-8")


def steps(text: str) -> dict[str, str]:
    return {m[1].strip('"'): b for b in re.split(r"\n      - ", text[text.index("    steps:\n"):])
            if (m := re.match(r"name: (.+)", b))}


class WiringTest(unittest.TestCase):
    def test_manual_only_read_only_and_no_artifact(self):
        on = DRILL[DRILL.index("\non:\n"):DRILL.index("\npermissions:")]
        self.assertEqual(re.findall(r"(?m)^  (\w+):", on), ["workflow_dispatch"])
        self.assertEqual(re.search(r"\npermissions:\n((?:  .*\n)+)", DRILL)[1].split("#")[0].split(), ["contents:", "read", "actions:", "read"])
        for text in (DRILL, CHECK):
            self.assertNotRegex(text, r"upload-artifact|actions/cache|docker logs|set -x|continue-on-error")

    def test_database_has_no_network_and_no_log(self):
        run = steps(DRILL)["Start throwaway database (no network, no log)"]
        self.assertIn("--network none --log-driver none", run)
        self.assertNotRegex(run, r"\s-p\s|--publish")

    def test_secrets_only_in_the_steps_that_need_them(self):
        want = {"[fresh] Dump with the weekly backup commands": {"SUPABASE_ACCESS_TOKEN", "SUPABASE_DB_PASSWORD", "SUPABASE_SERVICE_ROLE_KEY"},
                "[artifact] Decrypt": {"DB_BACKUP_GPG_PRIVATE_KEY", "DB_BACKUP_GPG_PASSPHRASE"},
                "Check provider daily backups (list only)": {"SUPABASE_ACCESS_TOKEN"}}
        got = {n: set(re.findall(r"secrets\.(\w+)", b)) for n, b in steps(DRILL).items() if "secrets." in b}
        self.assertEqual(got, want)
        self.assertEqual(len(re.findall(r"secrets\.", DRILL)), 6)
        self.assertNotIn("secrets.", CHECK)

    def test_cleanup_always_runs_last_and_fails_if_anything_is_left(self):
        names = list(steps(DRILL))
        self.assertEqual(names[-1], "Destroy database and plaintext")
        last = steps(DRILL)[names[-1]]
        self.assertIn("if: always()", last)
        for piece in ('docker rm -f -v "$CONTAINER"', 'rm -rf "$RUNNER_TEMP/drill" work', "docker ps -a", "exit 1"):
            self.assertIn(piece, last)

    @unittest.skipUnless(shutil.which("bash"), "bash 필요")
    def test_cleanup_really_deletes_and_reports_leftovers(self):
        script = textwrap.dedent(steps(DRILL)["Destroy database and plaintext"].split("run: |\n", 1)[1])
        # (docker ps 가 내는 것, rm 을 막는가) -> 종료 코드
        for left, blocked, want in (("", False, 0), ("abc123", False, 1), ("", True, 1)):
            with self.subTest(left=left, blocked=blocked), tempfile.TemporaryDirectory() as td:
                for folder in ("drill", "work"):
                    (Path(td) / folder).mkdir()
                    (Path(td) / folder / "data.sql").write_text("x", encoding="utf-8")
                head = f'docker() {{ if [ "$1" = ps ]; then printf "%s" "{left}"; fi; }}\n' + ("rm() { :; }\n" if blocked else "")
                r = subprocess.run([shutil.which("bash"), "-c", head + script], cwd=td, capture_output=True, timeout=60,
                                   env={**os.environ, "RUNNER_TEMP": ".", "CONTAINER": "c", "GITHUB_STEP_SUMMARY": "s.md"})
                self.assertEqual(r.returncode, want, r.stderr.decode("utf-8", "replace"))
                self.assertEqual((Path(td) / "drill").exists(), blocked)
                self.assertEqual((Path(td) / "s.md").exists(), want == 0)

    def test_fresh_dump_uses_the_backup_commands(self):
        dump = lambda t: re.findall(r"(?m)^\s+(supabase db dump --linked .+)$", t)  # noqa: E731
        self.assertEqual(dump(DRILL), dump(BACKUP))
        self.assertEqual(len(dump(BACKUP)), 2)
        for line in dump(BACKUP):
            self.assertIn("-s public,private ", line)
        self.assertIn("group: grm-db-backup\n", DRILL)

    def test_key_and_file_names_match_the_backup(self):
        self.assertIn(f"EXPECTED_FPR: {drill.EXPECTED_FPR}\n", BACKUP)
        self.assertIn("tar -C work -czf \"${NAME}.tar.gz\" " + " ".join(drill.MEMBERS) + ' "${CRON[@]}"\n', BACKUP)
        self.assertIn(f"CRON=({drill.CRON_MEMBER})", BACKUP)
        image = re.search(r"IMAGE: (\S+@sha256:[0-9a-f]{64})", DRILL)[1]
        self.assertIn(f"IMAGE: {image}\n", CHECK)


class PureTest(unittest.TestCase):
    def test_error_text_is_reduced_to_codes(self):
        text = ("psql:<stdin>:12: ERROR:  23505\npsql:<stdin>:3: NOTICE:  00000\n"
                "psql:<stdin>:9: ERROR:  duplicate key member@example.invalid\n")
        got = drill.psql_errors(text)
        self.assertEqual(got, [(12, "23505"), (0, "?????")])
        self.assertNotIn("member", repr(got))

    def test_private_rows_are_counted_from_the_dump(self):
        dump = ['COPY "public"."a" ("x") FROM stdin;\n', 'COPY "private"."b" ("x") FROM stdin;\n', "\\.\n",
                'COPY "private"."b" ("x") FROM stdin;\n', "1\n", "2\n", "\\.\n", 'COPY "private"."c" ("x") FROM stdin;\n', "\\.\n"]
        self.assertEqual(drill.private_row_counts(dump), {"b": 2, "c": 0})

    def test_shown_condition_is_the_one_the_screens_use(self):
        """통계 함수 본문(034 에서 정의, 085 가 findings_stats_compute 로 이름만 바꿈)의 모든 where 가 이 조건이어야 한다."""
        head = re.compile(r"function public\.findings_stats(?:_compute)?\(\)\s+returns jsonb.*?as \$\$(.*?)\$\$", re.S | re.I)
        bodies = [(int(p.name.split("_")[0]), m[1]) for p in (ROOT / "web" / "migrations").glob("*.sql")
                  if (m := head.search(p.read_text(encoding="utf-8"))) and "from public.findings" in m[1]]
        body = max(bodies)[1]
        wheres = re.findall(r"where\s+(scope_status = '\w+' and review_status <> '\w+')", " ".join(body.split()))
        self.assertGreaterEqual(len(wheres), 8)
        self.assertEqual(set(wheres), {drill.FINDINGS_SHOWN})

    def test_number_of_and_close(self):
        self.assertEqual(drill.number_of({"totals": {"findings": 3}}, ("totals", "findings")), 3)
        self.assertEqual(drill.number_of([1, 2], ()), 2)
        for bad in (None, {}, {"totals": None}, {"totals": {"findings": "3"}}, {"totals": {"findings": True}}):
            self.assertIsNone(drill.number_of(bad, ("totals", "findings")))
        self.assertTrue(drill.close(95, 100, 0.05))
        self.assertFalse(drill.close(94, 100, 0.05))

    def test_provider_backup_age(self):
        now = dt.datetime(2026, 12, 28, 12, tzinfo=dt.timezone.utc)
        row = lambda t, s="COMPLETED": {"inserted_at": t, "status": s}  # noqa: E731
        self.assertTrue(drill.provider_status({"backups": [row("2026-12-28T01:00:00Z"), row("2026-12-22T01:00:00Z")]}, now)[1])
        self.assertFalse(drill.provider_status({"backups": [row("2026-12-26T01:00:00.123Z")]}, now)[1])
        self.assertFalse(drill.provider_status({"backups": [row("2026-12-28T01:00:00Z", "FAILED")]}, now)[1])
        self.assertFalse(drill.provider_status({}, now)[1])

    def test_unexpected_error_text_is_not_printed(self):
        out = io.StringIO()
        with mock.patch.object(drill, "restore", side_effect=RuntimeError("member@example.invalid")), redirect_stdout(out):
            code = drill.main(["restore", "--dir", ".", "--container", "x"])
        self.assertEqual(code, 1)
        self.assertNotIn("member", out.getvalue())
        self.assertIn("RuntimeError", out.getvalue())


if __name__ == "__main__":
    unittest.main()
