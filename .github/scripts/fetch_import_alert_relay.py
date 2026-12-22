#!/usr/bin/env python3
"""비공개 grm-ops 에서 수입경보 중계 원문을 내려받는다(grm-fda-import-alert.yml source=ops 전용, 읽기만).

인증: GRM_OPS_DEPLOY_KEY(만료 없는 읽기 전용 deploy key, SSH)가 있으면 그것만 쓰고, 없으면 GRM_OPS_READ_TOKEN 을 쓴다.
키가 있는데 실패하면 토큰으로 넘어가지 않는다 — 키 고장을 만료된 토큰 오류가 덮지 않게.

이 저장소는 공개다: 키와 원문은 화면·산출물에 남기지 않는다. 키는 러너 임시 폴더에 본인만 읽는 파일로 쓰고 끝나면 지운다.
git·gh 의 오류 문구도 그대로 찍지 않고 실패 종류만 남긴다. 호스트 키는 아래 값으로 고정하고 처음 보는 키는 거부한다.
실패 종류는 GITHUB_ENV 의 OPS_FETCH_FAILURE(auth_expired | auth_missing | host_key | missing_file | fetch)로 넘겨 이슈에 쓴다.
파일 내용 검증(sha256·크기)은 여기서 하지 않는다 — collect_fda_import_alert.py --html-dir 가 manifest 로 한다.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

REPO = "MINHOYEOM/grm-ops"
ROOT = "import_alert_raw"
FILES = ("manifest.json", "66-40.html.gz", "66-41.html.gz")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# https://api.github.com/meta 의 ssh_keys(2026-12-22 대조). 지문은 시험이 GitHub 공개 문서 값과 맞춘다.
KNOWN_HOSTS = """\
github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl
github.com ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87uRgg6CLrbo5wAdT/y6v0mKV0U2w0WZ2YB/++Tpockg=
"""

Runner = Callable[[list, dict], "tuple[int, bytes, bytes]"]


class FetchError(Exception):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def _run(args: list, env: dict) -> "tuple[int, bytes, bytes]":
    try:
        p = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        return 124, b"", b"timeout"
    return p.returncode, p.stdout, p.stderr


def classify(stderr: bytes) -> str:
    """git·gh 오류 문구 → 실패 종류. 원문은 돌려주지 않는다."""
    t = stderr.decode("utf-8", "replace").lower()
    if "host key verification failed" in t or "remote host identification has changed" in t:
        return "host_key"
    if any(s in t for s in ("http 401", "bad credentials", "permission denied (publickey", "error: repository not found",
                            "error in libcrypto", "invalid format")):
        return "auth_expired"
    if any(s in t for s in ("http 404", "does not exist in", "exists on disk, but not in", "not a valid object name",
                            "not a tree object")):
        return "missing_file"
    return "fetch"


MESSAGES = {
    "auth_expired": "grm-ops 읽기 인증 만료 또는 거부",
    "auth_missing": "GRM_OPS_DEPLOY_KEY 와 GRM_OPS_READ_TOKEN 이 모두 없다",
    "host_key": "GitHub SSH 호스트 키가 고정값과 다르다 — 접속을 중단했다",
    "missing_file": "grm-ops 에 그 날짜의 중계 파일이 없다",
    "fetch": "grm-ops 내려받기 실패",
}


def _checked(run: Runner, args: list, env: dict) -> bytes:
    code, out, err = run(args, env)
    if code != 0:
        kind = classify(err)
        raise FetchError(kind, f"{MESSAGES[kind]}(exit {code})")
    return out


class SshSource:
    """deploy key 로 얕게 복제하고 필요한 파일만 받는다."""

    def __init__(self, key: str, tmp: Path, env: dict, run: Runner) -> None:
        self.run, self.dir = run, tmp / "ops.git"
        key_file, hosts = tmp / "key", tmp / "known_hosts"
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii", errors="strict", newline="\n") as f:
            f.write(key.replace("\r\n", "\n").strip() + "\n")      # 끝 줄바꿈이 없으면 ssh 가 키를 못 읽는다
        hosts.write_text(KNOWN_HOSTS, encoding="ascii", newline="\n")
        ssh = ["ssh", "-F", "/dev/null", "-i", key_file.as_posix(), "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
               "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={hosts.as_posix()}",
               "-o", "GlobalKnownHostsFile=/dev/null", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=30"]
        self.env = {**env, "GIT_SSH_COMMAND": shlex.join(ssh), "GIT_TERMINAL_PROMPT": "0",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        _checked(run, ["git", "clone", "--quiet", "--bare", "--depth", "1", "--filter=blob:none",
                       f"git@github.com:{REPO}.git", self.dir.as_posix()], self.env)

    def _git(self, *args: str) -> bytes:
        return _checked(self.run, ["git", "--git-dir", self.dir.as_posix(), *args], self.env)

    def dates(self) -> list:
        return [p.rsplit("/", 1)[-1] for p in self._git("ls-tree", "-d", "--name-only", "HEAD", f"{ROOT}/").decode().splitlines()]

    def read(self, path: str) -> bytes:
        return self._git("cat-file", "blob", f"HEAD:{path}")


class TokenSource:
    def __init__(self, token: str, env: dict, run: Runner) -> None:
        self.run, self.env = run, {**env, "GH_TOKEN": token}

    def dates(self) -> list:
        return _checked(self.run, ["gh", "api", f"repos/{REPO}/contents/{ROOT}", "--jq",
                                   '.[] | select(.type=="dir") | .name'], self.env).decode().splitlines()

    def read(self, path: str) -> bytes:
        return _checked(self.run, ["gh", "api", f"repos/{REPO}/contents/{path}",
                                   "-H", "Accept: application/vnd.github.raw"], self.env)


def fetch(environ: dict, out_dir: Path, run: Runner = _run) -> str:
    """세 파일을 out_dir 에 쓰고 기준 날짜를 돌려준다. 실패하면 FetchError."""
    want = environ.get("OPS_DATE", "").strip()
    if want and not DATE_RE.fullmatch(want):
        raise FetchError("fetch", "ops_date 형식 오류(YYYY-MM-DD)")
    key, token = environ.get("GRM_OPS_DEPLOY_KEY", "").strip(), environ.get("GRM_OPS_READ_TOKEN", "").strip()
    # 하위 프로세스에는 비밀값을 넘기지 않는다(토큰 경로의 GH_TOKEN 만 예외).
    env = {k: v for k, v in environ.items() if k not in ("GRM_OPS_DEPLOY_KEY", "GRM_OPS_READ_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")}
    if not key and not token:
        raise FetchError("auth_missing", MESSAGES["auth_missing"])
    print(f"grm-ops 읽기 인증: {'deploy key(SSH)' if key else '토큰'}")
    with tempfile.TemporaryDirectory(dir=environ.get("RUNNER_TEMP") or None) as tmp:
        src = SshSource(key, Path(tmp), env, run) if key else TokenSource(token, env, run)
        day = want or max((d for d in src.dates() if DATE_RE.fullmatch(d)), default="")
        if not day:
            raise FetchError("missing_file", MESSAGES["missing_file"])
        out_dir.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            data = src.read(f"{ROOT}/{day}/{name}")
            (out_dir / name).write_bytes(data)
            print(f"{name}: {len(data):,} bytes")
    return day


def main(environ: "dict | None" = None, run: Runner = _run, out_dir: Path = Path("relay_in")) -> int:
    environ = dict(os.environ if environ is None else environ)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass
    try:
        line, code = f"OPS_DATE={fetch(environ, out_dir, run)}", 0
    except FetchError as exc:
        print(f"::error::{exc} — docs/ops_fda_import_alert_relay.md")
        line, code = f"OPS_FETCH_FAILURE={exc.kind}", 2
    if environ.get("GITHUB_ENV"):
        with open(environ["GITHUB_ENV"], "a", encoding="utf-8") as f:
            f.write(line + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
