#!/usr/bin/env python3
"""수입경보 grm-ops 내려받기 — 인증 선택·호스트 키 고정·비밀값 비노출·실패 종류(네트워크 없음)."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("fetch_import_alert_relay", ROOT / ".github/scripts/fetch_import_alert_relay.py")
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)
WORKFLOW = (ROOT / ".github/workflows/grm-fda-import-alert.yml").read_text(encoding="utf-8")

KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\r\nc2VjcmV0LWtleS1ib2R5\r\n-----END OPENSSH PRIVATE KEY-----"
TOKEN = "github_pat_SECRETTOKEN"
RAW = b"<html>raw import alert page</html>"


class FakeRun:
    def __init__(self, fail: bytes = b"", dates=("2026-12-20", "2026-12-21", "README")):
        self.calls, self.fail, self.dates, self.key_text, self.key_path = [], fail, dates, None, None

    def __call__(self, args, env):
        self.calls.append((args, env))
        m = re.search(r"-i (\S+)", env.get("GIT_SSH_COMMAND", ""))
        if m:
            self.key_path = Path(m.group(1).strip("'"))
            self.key_text = self.key_path.read_bytes().decode()
        if self.fail:
            return 128, b"", self.fail
        if "clone" in args:
            return 0, b"", b""
        if "ls-tree" in args:
            return 0, "\n".join(f"import_alert_raw/{d}" for d in self.dates).encode(), b""
        if "--jq" in args:
            return 0, "\n".join(self.dates).encode(), b""
        return 0, RAW, b""


class FetchTest(unittest.TestCase):
    def go(self, run, **env):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            (tmp / "rt").mkdir()
            genv = tmp / "github_env"
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = F.main({"PATH": os.environ.get("PATH", ""), "RUNNER_TEMP": str(tmp / "rt"), "GITHUB_ENV": str(genv), **env},
                              run, tmp / "relay_in")
            files = {p.name: p.read_bytes() for p in (tmp / "relay_in").glob("*")} if (tmp / "relay_in").exists() else {}
            self.assertEqual(list((tmp / "rt").iterdir()), [], "키·복제본이 러너에 남았다")
            text = out.getvalue()
            for secret in ("c2VjcmV0", "PRIVATE KEY", TOKEN, "raw import alert"):
                self.assertNotIn(secret, text + genv.read_text(encoding="utf-8"))
            return code, files, genv.read_text(encoding="utf-8").strip(), text

    def test_deploy_key_wins_and_latest_date_is_used(self):
        run = FakeRun()
        code, files, env, _ = self.go(run, GRM_OPS_DEPLOY_KEY=KEY, GRM_OPS_READ_TOKEN=TOKEN)
        self.assertEqual((code, env, set(files)), (0, "OPS_DATE=2026-12-21", set(F.FILES)))
        self.assertTrue(all(args[0] == "git" for args, _ in run.calls))
        self.assertTrue(run.key_text.endswith("-----END OPENSSH PRIVATE KEY-----\n"))
        self.assertNotIn("\r", run.key_text)
        for args, env in run.calls:                      # 비밀값은 명령줄·하위 환경에 없다
            self.assertNotIn(TOKEN, repr((args, env)))
            self.assertNotIn("c2VjcmV0", repr((args, env)))

    def test_ssh_pins_host_key_and_only_this_key(self):
        run = FakeRun()
        self.go(run, GRM_OPS_DEPLOY_KEY=KEY)
        for _, env in run.calls:
            for opt in ("StrictHostKeyChecking=yes", "IdentitiesOnly=yes", "BatchMode=yes", "GlobalKnownHostsFile=/dev/null",
                        "UserKnownHostsFile="):
                self.assertIn(opt, env["GIT_SSH_COMMAND"])

    def test_known_hosts_match_published_fingerprints(self):
        got = {}
        for line in F.KNOWN_HOSTS.splitlines():
            host, kind, blob = line.split()
            self.assertEqual(host, "github.com")
            got[kind] = base64.b64encode(hashlib.sha256(base64.b64decode(blob)).digest()).decode().rstrip("=")
        self.assertEqual(got, {"ssh-ed25519": "+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU",
                               "ecdsa-sha2-nistp256": "p2QAMXNIC1TJYWeIOttrVc98/R1BUFWu3/LiyKgUfQM"})

    def test_token_is_used_only_without_a_key(self):
        run = FakeRun()
        code, files, env, _ = self.go(run, GRM_OPS_READ_TOKEN=TOKEN, OPS_DATE="2026-12-20")
        self.assertEqual((code, env, len(files)), (0, "OPS_DATE=2026-12-20", 3))
        self.assertTrue(all(args[0] == "gh" and e["GH_TOKEN"] == TOKEN for args, e in run.calls))

    def test_broken_key_does_not_fall_back_to_token(self):
        run = FakeRun(fail=b"git@github.com: Permission denied (publickey).")
        code, _, env, text = self.go(run, GRM_OPS_DEPLOY_KEY=KEY, GRM_OPS_READ_TOKEN=TOKEN)
        self.assertEqual((code, env, len(run.calls)), (2, "OPS_FETCH_FAILURE=auth_expired", 1))
        self.assertIn("읽기 인증 만료", text)

    def test_failure_kinds(self):
        for err, kind in ((b"gh: Bad credentials (HTTP 401)", "auth_expired"),          # run 50913393951
                          (b"ERROR: Repository not found.", "auth_expired"),
                          (b"Host key verification failed.", "host_key"),
                          (b"gh: Not Found (HTTP 404)", "missing_file"),
                          (b"fatal: path 'x' does not exist in 'HEAD'", "missing_file"),
                          (b"ssh: connect to host github.com port 22: Connection timed out", "fetch")):
            with self.subTest(err):
                code, _, env, _ = self.go(FakeRun(fail=err), GRM_OPS_READ_TOKEN=TOKEN)
                self.assertEqual((code, env), (2, f"OPS_FETCH_FAILURE={kind}"))

    def test_missing_auth_bad_date_and_empty_folder(self):
        self.assertEqual(self.go(FakeRun())[2], "OPS_FETCH_FAILURE=auth_missing")
        run = FakeRun()
        self.assertEqual(self.go(run, GRM_OPS_READ_TOKEN=TOKEN, OPS_DATE="../x")[0], 2)
        self.assertEqual(run.calls, [])
        self.assertEqual(self.go(FakeRun(dates=("README",)), GRM_OPS_DEPLOY_KEY=KEY)[2], "OPS_FETCH_FAILURE=missing_file")


class WorkflowTest(unittest.TestCase):
    def test_secrets_reach_only_the_download_step(self):
        for name in ("GRM_OPS_DEPLOY_KEY", "GRM_OPS_READ_TOKEN"):
            self.assertEqual(WORKFLOW.count("${{ secrets." + name + " }}"), 1)
        self.assertIn("run: python .github/scripts/fetch_import_alert_relay.py", WORKFLOW)

    def test_private_relay_raw_is_not_uploaded(self):
        upload = WORKFLOW.split("- name: Upload raw snapshot + report")[1].split("- name:")[0]
        self.assertIn("inputs.source != 'ops' && 'import_alert_raw/' || ''", upload)
        self.assertNotIn("relay_in", upload)

    def test_issue_names_expired_auth(self):
        issue = WORKFLOW.split("- name: Surface scheduled or PC-relay failure")[1]
        self.assertIn("process.env.OPS_FETCH_FAILURE", issue)
        for kind in F.MESSAGES:
            self.assertIn(f"{kind}:", issue)
        self.assertIn("'읽기 인증 만료'", issue)

    def test_collector_still_verifies_the_relay(self):
        self.assertIn("ARGS+=(--html-dir relay_in)", WORKFLOW)


if __name__ == "__main__":
    unittest.main()
