#!/usr/bin/env python3
"""main CI 이어받기 판정 — 방금 머지된 내용이 PR 에서 이미 전부 초록이었으면 같은 시험을 다시 돌리지 않는다.

7일 실측(2026-12-16~23): 시험이 돈 main CI 90건 중 46건이 PR 검사와 내용(tree)까지 같았다.

아래를 **모두** 확인했을 때만 이어받는다. 하나라도 아니거나 확인하지 못하면(API 오류 포함) 전부 돌린다.
  1. main push 의 첫 시도이고, 그 커밋을 만든 PR 이 하나이며 저장소 안의 브랜치다(포크 제외).
  2. 그 PR 마지막 커밋의 가장 최근 pull_request CI 실행이 24시간 안의 success 이고 첫 시도다
     (수동 실행·일부 재실행 제외).
  3. 그 실행의 모든 샤드 잡과 시험 스텝, `test` 집계가 success 다.
  4. 모든 샤드가 실제로 체크아웃한 merge 커밋의 tree 가 이 main 커밋의 tree 와 같다.
  5. main 의 마지막 전체 실행이 초록이고 24시간 안이다(날짜·외부 패키지 때문에 깨지는 것을 잡는다).
  6. 그 전체 실행 뒤로 CI 를 정하는 파일(GUARDED)이 바뀌지 않았다. 직전 커밋이 아니라 마지막 전체 실행과
     견준다 — 대기하다 밀려난 실행의 변경도 빠지지 않는다.

PR 이 써낸 아티팩트나 출력은 근거로 쓰지 않는다. merge 커밋 번호는 체크아웃 스텝의 fetch 명령에서 읽는데,
이 스텝은 PR 코드보다 먼저 돈다. 읽은 번호는 다시 GitHub 의 커밋 기록(서명·부모·tree)으로 확인한다.

`gh` CLI 와 표준 라이브러리만 쓴다. 판정은 `GITHUB_OUTPUT` 의 `inherit=true|false` 다. 언제나 0 으로 끝난다.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

WORKFLOW_PATH = ".github/workflows/grm-ci.yml"
GUARDED = (WORKFLOW_PATH, "ci_inherit.py", "ci_quick.py", "ci_shard.py", "ci_network_guard.py",
           ".github/actions/setup-ocr/action.yml")
MAX_AGE = dt.timedelta(hours=24)
MAIN_PAGE = 60   # 마지막 전체 실행을 찾으려고 거슬러 보는 main 실행 수
SHARD_JOB = "unittest (shard "
FETCH = re.compile(r"\[command\]\S*git .*\bfetch\b.* \+([0-9a-f]{40}):refs/remotes/pull/(\d+)/merge\s*$", re.M)


class RunAll(Exception):
    """이어받지 않고 전부 돌려야 하는 까닭."""


def need(ok, why: str) -> None:
    if not ok:
        raise RunAll(why)


def gh_api(path: str, raw: bool = False):
    # 로그에는 색상 제어 문자가 있어 새 gh(2.107 실측)는 이 플래그 없이는 거부한다. 옛 gh(2.93)는 플래그를 모른다.
    p = subprocess.run(["gh", "api", *(["--allow-escape-sequences"] if raw else []), path], capture_output=True, timeout=60)
    if p.returncode and b"unknown flag" in p.stderr:
        p = subprocess.run(["gh", "api", path], capture_output=True, timeout=60)
    if p.returncode:   # 어느 조회가 왜 실패했는지 요약에 남긴다 — 안 남기면 이어받기가 늘 꺼져 있어도 모른다
        err = (p.stderr.decode("utf-8", errors="replace").strip().splitlines() or ["(오류 메시지 없음)"])[0]
        raise RunAll(f"GitHub 조회 실패: `{path.split('?')[0]}` — {err[:200]}")
    text = p.stdout.decode("utf-8", errors="replace")
    return text if raw else json.loads(text)


def shard_numbers(workflow_text: str) -> list[int]:
    found = re.findall(r"^\s*shard: \[([\d, ]+)\]\s*$", workflow_text, re.M)
    need(len(found) == 1, "워크플로에서 샤드 목록을 읽지 못했다")
    return [int(x) for x in found[0].split(",")]


def age_ok(run: dict, now: dt.datetime) -> bool:
    """실행이 '시작된' 때부터 센다 — 끝난 때보다 이르므로 더 엄하다."""
    age = now - dt.datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
    return dt.timedelta(0) <= age <= MAX_AGE


def jobs_of(api, repo: str, run_id: int) -> list[dict]:
    d = api(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100")
    need(d["total_count"] == len(d["jobs"]), f"실행 {run_id} 의 잡 목록이 잘렸다")
    return d["jobs"]


def full_green(run: dict, jobs: list[dict], shards: list[int]) -> str:
    """모든 샤드가 실제로 돌아 초록이면 빈 문자열, 아니면 까닭."""
    if (run["status"], run["conclusion"], run["run_attempt"]) != ("completed", "success", 1):
        return f"실행 {run['id']} 이 첫 시도의 success 가 아니다({run['conclusion']}, {run['run_attempt']}번째)"
    by: dict[str, list[dict]] = {}
    for j in jobs:
        by.setdefault(j["name"], []).append(j)
    want = {f"{SHARD_JOB}{n})" for n in shards}
    if {n for n in by if n.startswith(SHARD_JOB)} != want:
        return f"실행 {run['id']} 의 샤드 구성이 다르다"
    for name in sorted(want) + ["test"]:
        if [j["conclusion"] for j in by.get(name, [])] != ["success"]:
            return f"실행 {run['id']} 의 {name} 이 success 가 아니다"
    for n in shards:
        steps = [s for s in by[f"{SHARD_JOB}{n})"][0]["steps"] if s["name"].startswith(f"{SHARD_JOB}{n}/")]
        if [s["conclusion"] for s in steps] != ["success"]:
            return f"실행 {run['id']} 의 샤드 {n} 시험 스텝이 success 가 아니다"
    return ""


def tested_merge(log: str) -> tuple[str, str]:
    """(merge 커밋, PR 번호) — 로그에서 처음 나오는 체크아웃 fetch 명령. PR 코드는 그 뒤에야 돈다."""
    m = FETCH.search(log.replace("\r", ""))
    need(m, "체크아웃한 merge 커밋을 로그에서 찾지 못했다")
    return m.group(1), m.group(2)


def last_full_main_run(api, repo: str, shards: list[int], self_id: int) -> dict:
    """main 에서 시험이 실제로 돈 가장 최근 실행. 그것이 초록이 아니면 전부 돌린다."""
    d = api(f"repos/{repo}/actions/workflows/grm-ci.yml/runs?branch=main&per_page={MAIN_PAGE}")
    for run in sorted(d["workflow_runs"], key=lambda r: r["id"], reverse=True):
        if run["id"] == self_id or run["event"] not in ("push", "workflow_dispatch") or run["status"] != "completed":
            continue
        jobs = jobs_of(api, repo, run["id"])
        # 이어받은 실행과 대기 중 밀려난 실행은 시험이 돌지 않았다(샤드에 실행기가 붙지 않았다).
        if not any(j["name"].startswith(SHARD_JOB) and j.get("runner_name") for j in jobs):
            continue
        why = full_green(run, jobs, shards)
        need(not why, f"main 의 마지막 전체 실행이 초록이 아니다: {why}")
        return run
    raise RunAll(f"최근 main 실행 {MAIN_PAGE}개 안에 전체 실행이 없다")


def blob(api, repo: str, path: str, ref: str) -> str:
    d = api(f"repos/{repo}/contents/{path}?ref={ref}")
    need(d["type"] == "file" and d["path"] == path, f"{path} 를 읽지 못했다")
    return d["sha"]


def decide(api, *, repo: str, sha: str, run_id: int, attempt: int, event: str, ref: str,
           workflow_text: str, now: dt.datetime) -> dict:
    """이어받을 근거를 돌려준다. 조건이 하나라도 어긋나면 RunAll."""
    need(event == "push" and ref == "refs/heads/main", "main push 가 아니다")
    need(attempt == 1, "사람이 다시 돌린 실행이다")
    shards = shard_numbers(workflow_text)

    commit = api(f"repos/{repo}/git/commits/{sha}")
    need(commit["sha"] == sha and len(commit["parents"]) == 1, "squash 머지 커밋이 아니다")
    tree = commit["tree"]["sha"]

    prs = [p for p in api(f"repos/{repo}/commits/{sha}/pulls")
           if p["merge_commit_sha"] == sha and p["merged_at"] and p["base"]["ref"] == "main"]
    need(len(prs) == 1, "이 커밋을 만든 PR 을 하나로 정하지 못했다")
    pr = prs[0]
    need((pr["head"].get("repo") or {}).get("full_name") == repo, "저장소 밖(포크) PR 이다")
    head = pr["head"]["sha"]

    d = api(f"repos/{repo}/actions/workflows/grm-ci.yml/runs?head_sha={head}&event=pull_request&per_page=100")
    runs = [r for r in d["workflow_runs"] if r["head_sha"] == head and r["event"] == "pull_request"]
    need(runs, "PR 마지막 커밋의 pull_request CI 실행이 없다")
    run = max(runs, key=lambda r: r["id"])
    need(run["path"].split("@")[0] == WORKFLOW_PATH, "다른 워크플로의 실행이다")
    need(run["repository"]["full_name"] == repo
         and (run.get("head_repository") or {}).get("full_name") == repo, "저장소 밖(포크) 실행이다")
    need(age_ok(run, now), f"PR 실행 {run['id']} 이 24시간을 넘었다")
    jobs = jobs_of(api, repo, run["id"])
    why = full_green(run, jobs, shards)
    need(not why, f"PR 검사가 전부 초록이 아니다: {why}")

    found = {tested_merge(api(f"repos/{repo}/actions/jobs/{j['id']}/logs", raw=True))
             for j in jobs if j["name"].startswith(SHARD_JOB)}
    need(len(found) == 1, "샤드마다 체크아웃한 커밋이 다르다")
    merge_sha, number = found.pop()
    need(number == str(pr["number"]), "다른 PR 을 체크아웃한 실행이다")
    merge = api(f"repos/{repo}/git/commits/{merge_sha}")
    need(merge["sha"] == merge_sha and merge["verification"]["verified"] is True
         and merge["committer"]["name"] == "GitHub", "GitHub 이 만든 merge 커밋이 아니다")
    need(len(merge["parents"]) == 2 and merge["parents"][1]["sha"] == head, "merge 커밋의 PR 쪽 부모가 다르다")
    need(merge["tree"]["sha"] == tree, "PR 이 시험한 내용과 main 내용(tree)이 다르다")

    full = last_full_main_run(api, repo, shards, run_id)
    need(age_ok(full, now), f"main 의 마지막 전체 실행 {full['id']} 이 24시간을 넘었다")
    changed = [p for p in GUARDED if blob(api, repo, p, sha) != blob(api, repo, p, full["head_sha"])]
    need(not changed, "마지막 전체 실행 뒤로 CI 파일이 바뀌었다: " + ", ".join(changed))
    return {"run_id": run["id"], "pr": pr["number"], "tree": tree, "merge": merge_sha, "full_run_id": full["id"]}


def report(repo: str, basis: dict | None, why: str) -> str:
    if basis is None:
        return f"### main CI: 전부 돌림\n\n- 까닭: {why}\n"
    url = f"https://github.com/{repo}/actions/runs"
    return ("### main CI: PR 검사 결과를 이어받음\n\n"
            f"- 근거 실행: [{basis['run_id']}]({url}/{basis['run_id']}) (PR {repo}#{basis['pr']}, 모든 샤드와 test 초록)\n"
            f"- 같은 내용(tree): `{basis['tree']}`\n- PR 이 시험한 merge 커밋: `{basis['merge']}`\n"
            f"- main 의 마지막 전체 실행: [{basis['full_run_id']}]({url}/{basis['full_run_id']})\n")


def main(api=gh_api, env=os.environ, now: dt.datetime | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    basis, why, repo = None, "", env.get("GITHUB_REPOSITORY", "")
    try:
        basis = decide(api, repo=repo, sha=env["GITHUB_SHA"], run_id=int(env["GITHUB_RUN_ID"]),
                       attempt=int(env["GITHUB_RUN_ATTEMPT"]), event=env["GITHUB_EVENT_NAME"], ref=env["GITHUB_REF"],
                       workflow_text=(Path(__file__).resolve().parent / WORKFLOW_PATH).read_text(encoding="utf-8"),
                       now=now or dt.datetime.now(dt.timezone.utc))
    except RunAll as e:
        why = str(e)
    except Exception as e:  # 확인하지 못한 것은 모두 '전부 돌림'이다
        why = f"확인하지 못했다({type(e).__name__})"
    text = report(repo, basis, why)
    print(text, flush=True)
    for key, body in (("GITHUB_STEP_SUMMARY", text),
                      ("GITHUB_OUTPUT", f"inherit={'true' if basis else 'false'}\n"
                                        f"basis={basis['run_id'] if basis else ''}\n")):
        if env.get(key):
            with open(env[key], "a", encoding="utf-8") as fh:
                fh.write(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
