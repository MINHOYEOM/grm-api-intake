#!/usr/bin/env python3
"""자동 PR 의 CI 를 한 번만 돌린다 — `python3 ci_gate.py --branch B --sha S [--watch]`.

자동 갱신 워크플로는 후보 PR 을 연 뒤 `gh workflow run grm-ci.yml` 로 CI 를 직접 불렀다.
GITHUB_TOKEN 이 연 PR 은 `pull_request` 이벤트를 깨우지 않기 때문이다. 그런데 지금은 PAT 로
PR 을 열어 `pull_request` CI 도 함께 뜬다 — 같은 커밋이 전체 시험을 두 번 돌았다(2026-12-20~22
자동 PR 7건 중 7건).

그래서 먼저 그 커밋의 `pull_request` 실행을 잠깐 기다려 있으면 그것을 쓰고, 없을 때만
dispatch 한다. PAT 가 없어 GITHUB_TOKEN 으로 떨어져도 종전처럼 CI 가 돈다.

- `--watch`: 고른 실행이 끝날 때까지 기다리고, success 가 아니면 1 로 끝난다(머지 스텝의 문).
- `GITHUB_OUTPUT` 이 있으면 `run_id` 를 남긴다.

`gh` CLI 와 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

WORKFLOW = "grm-ci.yml"
PR_WAIT_TRIES = 18        # x POLL_SECONDS = 90초
DISPATCH_WAIT_TRIES = 30  # x POLL_SECONDS = 150초(종전과 같다)
POLL_SECONDS = 5
# 시험이 돌지 않은 채 끝난 실행 — 이것을 쓰면 CI 가 영영 안 돈다.
UNUSABLE = {"action_required", "cancelled", "skipped", "stale", "startup_failure"}


def _gh(args: list[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def find_run(gh, branch: str, sha: str, event: str, exclude: frozenset = frozenset()) -> int | None:
    """그 커밋·이벤트의 가장 최근 쓸 수 있는 실행 id. 조회 실패는 '아직 없음'으로 본다."""
    try:
        runs = json.loads(gh(["run", "list", "--workflow", WORKFLOW, "--branch", branch,
                              "--event", event, "--limit", "20",
                              "--json", "databaseId,headSha,conclusion"]))
    except (subprocess.CalledProcessError, ValueError):
        return None
    ids = [r["databaseId"] for r in runs
           if r["headSha"] == sha and (r.get("conclusion") or "") not in UNUSABLE
           and r["databaseId"] not in exclude]
    return max(ids, default=None)


def _poll(tries: int, sleep, probe):
    for i in range(tries):
        found = probe()
        if found is not None:
            return found
        if i + 1 < tries:
            sleep(POLL_SECONDS)
    return None


def ensure_run(branch: str, sha: str, *, gh=_gh, sleep=time.sleep) -> tuple[int | None, str]:
    """(실행 id, 이벤트). pull_request 실행이 있으면 그것, 없으면 dispatch 해서 찾는다."""
    run_id = _poll(PR_WAIT_TRIES, sleep, lambda: find_run(gh, branch, sha, "pull_request"))
    if run_id is not None:
        return run_id, "pull_request"
    before = find_run(gh, branch, sha, "workflow_dispatch")
    gh(["workflow", "run", WORKFLOW, "--ref", branch])
    seen = frozenset() if before is None else frozenset({before})
    return _poll(DISPATCH_WAIT_TRIES, sleep,
                 lambda: find_run(gh, branch, sha, "workflow_dispatch", seen)), "workflow_dispatch"


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--branch", required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--watch", action="store_true")
    a = ap.parse_args(argv)
    run_id, event = ensure_run(a.branch, a.sha)
    if run_id is None:
        print("::error::CI 실행을 찾지 못했다", file=sys.stderr)
        return 1
    print(f"CI 실행 {run_id} ({event})", flush=True)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"run_id={run_id}\n")
    if not a.watch:
        return 0
    # 기본 3초 폴링은 공유 API 한도(시간당 5,000)를 바닥냈다(12-16) — 30초로 둔다.
    return subprocess.run(["gh", "run", "watch", str(run_id), "--interval", "30",
                           "--exit-status"]).returncode


if __name__ == "__main__":
    raise SystemExit(main())
