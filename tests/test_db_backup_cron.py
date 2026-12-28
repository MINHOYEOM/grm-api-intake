#!/usr/bin/env python3
"""DB 예약 목록 백업: 목록이 비거나 일부면 실패하고, 열쇠는 담지 않으며, 되살릴 때는 꺼진 상태로 들어간다."""
from __future__ import annotations

import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import db_backup_cron as dbc  # noqa: E402

BACKUP = (ROOT / ".github/workflows/grm-db-backup.yml").read_text(encoding="utf-8")
ENV = {"SUPABASE_PROJECT_REF": "ref", "SUPABASE_ACCESS_TOKEN": "tok-canary"}


def job(n=1, **kw):
    return {"jobid": n, "jobname": f"job-{n}", "schedule": "5 0 * * *", "command": "select public.f()", "database": "postgres",
            "username": "postgres", "active": True, **kw}


def answer(jobs, sees_all=True):
    return io.BytesIO(json.dumps([{"sees_all": sees_all, "jobs": jobs}]).encode())


class DumpTest(unittest.TestCase):
    def run_dump(self, *responses):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", ENV), mock.patch.object(dbc.time, "sleep"), \
                mock.patch.object(dbc.urllib.request, "urlopen", side_effect=responses) as call:
            out, text = Path(td) / "cron.json", io.StringIO()
            with redirect_stdout(text), redirect_stderr(text):
                code = dbc.main(["dump", "--out", str(out)])
            self.assertNotIn("canary", text.getvalue())
            return code, text.getvalue(), json.loads(out.read_text(encoding="utf-8")) if out.exists() else None, call

    def test_all_jobs_are_written_and_only_counts_are_printed(self):
        jobs = [job(1), job(2, active=False, command="select public.canary('한글')")]
        code, text, saved, call = self.run_dump(answer(jobs))
        self.assertEqual((code, saved), (0, jobs))
        self.assertIn("예약 2/2개를 담았습니다(켜진 것 1개)", text)
        self.assertTrue(call.call_args[0][0].full_url.endswith("/projects/ref/database/query/read-only"))

    def test_partial_or_empty_lists_fail(self):
        for response in (answer([]), answer([job()], sees_all=False), answer([job(command=" ")]), answer([job(jobname=None)]),
                         io.BytesIO(b'{"message": "canary"}'), io.BytesIO(b"[]")):
            with self.subTest(response=response.getvalue()):
                code, text, saved, _ = self.run_dump(response)
                self.assertEqual((code, saved), (1, None))
                self.assertIn("::error::", text)

    def test_only_passing_trouble_is_retried(self):
        error = lambda c: urllib.error.HTTPError("u", c, "canary", {}, None)  # noqa: E731
        self.assertEqual(self.run_dump(error(503), OSError("canary"), answer([job()]))[0], 0)
        code, text, _, call = self.run_dump(error(403), answer([job()]))
        self.assertEqual((code, call.call_count), (1, 1))
        self.assertIn("HTTP 403", text)

    def test_commands_with_a_key_or_address_are_left_out_and_fail(self):
        for bad in ("select net.http_post('x')", "select f('https://canary.example')", "select f('eyJhbGciOi')", "select f('Bearer canary')",
                    "select f('0123456789abcdef0123456789abcdef')", "select decrypted_secret from vault.decrypted_secrets"):
            with self.subTest(command=bad):
                code, text, saved, _ = self.run_dump(answer([job(1), job(2, command=bad)]))
                self.assertEqual((code, saved), (1, [job(1)]))
                self.assertIn("예약 2:", text)

    def test_schedules_in_our_migrations_are_not_mistaken_for_keys(self):
        for good in ("set statement_timeout = '180s'; select public.findings_inspector_profile_cache_refresh(120000)",
                     "delete from cron.job_run_details where coalesce(end_time, start_time) < now() - interval '7 days'",
                     "set statement_timeout = '90s'; select public.findings_similar_cache_refresh(23000, 200)"):
            self.assertFalse(dbc.looks_secret(good), good)


class RestoreSqlTest(unittest.TestCase):
    def test_everything_goes_in_switched_off(self):
        sql = dbc.restore_sql([job(1, command="select f('a')"), job(2, active=False, jobname="b\\c")])
        live = [l for l in sql.splitlines() if l and not l.startswith("--")]
        self.assertEqual(live[0], "begin;")
        self.assertEqual(live[1], "select cron.schedule_in_database('job-1', '5 0 * * *', 'select f(''a'')', 'postgres', null, false);")
        self.assertIn(r"E'b\\c'", live[2])
        self.assertTrue(live[2].endswith("null, false);"))
        self.assertEqual(live[3:], ["commit;"])
        self.assertIn("active := true) from cron.job where jobname in ('job-1');", sql.splitlines()[-1])

    def test_a_line_break_in_a_name_stays_inside_the_comment(self):
        last = dbc.restore_sql([job(1, jobname="a\ndrop table x")]).splitlines()[-1]
        self.assertTrue(last.startswith("-- ") and "drop table x" in last)


class WiringTest(unittest.TestCase):
    def test_missing_list_still_uploads_data_but_ends_red(self):
        at = lambda s: BACKUP.index(s)  # noqa: E731
        order = [at("Verify dump against live counts"), at("id: cron\n        continue-on-error: true"), at("- name: Package and encrypt"),
                 at("uses: actions/upload-artifact"), at("if: steps.cron.outcome != 'success'"), at("- name: Surface scheduled failure")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(re.findall("(?m)^ +continue-on-error:", BACKUP)), 1)
        self.assertIn("exit 1", BACKUP[order[4]:order[5]])
        self.assertIn("set -euo pipefail\n          python db_backup_cron.py dump", BACKUP)


if __name__ == "__main__":
    unittest.main()
