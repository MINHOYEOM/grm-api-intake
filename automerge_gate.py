#!/usr/bin/env python3
"""`automerge` 라벨 PR 자동 머지 판정 — grm-automerge.yml 이 부르는 단일 판정 함수.

배경(2026-12-16): 비서 세션이 PR 을 올린 뒤 CI(35~50분)를 지켜보다 직접 머지하느라 토큰과
시간이 샜다. 저장소 설정(allow_auto_merge·ruleset)은 바꾸지 않는다. GitHub 기본 자동 머지는
필수 검사가 없으면 검사 결과와 무관하게 바로 머지하기 때문이다. 대신 이 판정이 "라벨 + 모든
검사 초록 + 머지 가능"을 직접 확인하고, head 커밋을 고정(`--match-head-commit`)해 머지한다.

판정 순서(위에서 먼저 걸리는 것이 결과):
  skip    — 닫힘·라벨 없음·draft. 아무것도 하지 않는다(코멘트 없음).
  reject  — `do-not-merge` 라벨·브리프 발행 PR·포크·base 가 main 아님·검사 실패·충돌.
            머지하지 않고 같은 사유·같은 head 커밋에 코멘트를 한 번만 남긴다. 라벨은 둔다.
  wait    — head 가 바뀜(이 검사 결과는 옛 커밋 것)·검사 진행 중·필수 검사 미도착·머지 가능
            여부 계산 중. 다음 CI 완료 이벤트가 다시 깨운다.
  merge   — 위 어디에도 안 걸림.

발행 PR 정의 — 대표 승인 뒤 사람이 머지한다(자동 머지 금지). 셋 중 하나면 발행 PR:
  ① head 브랜치가 `publish/` 로 시작(grm-web-publish.yml 이 `publish/brief-날짜` 를 만든다)
  ② PR 제목이 publish_trigger.classify_commit 에서 발행으로 판정됨 — squash 머지 커밋 제목이
     곧 PR 제목이라, 이 제목이 main 에 들어가면 뉴스레터 발송이 깨어난다. 규칙을 베끼지 않고
     같은 함수를 부른다.
  ③ 바뀐 파일에 `web/data/briefs/` 아래 파일이 있음 — 라이브 브리프 본문을 바꾸는 PR.

필수 검사: `test`(GRM CI 집계 잡)는 늘 필요하다. `build-deploy`(GRM Web Deploy)는 그 워크플로가
`web/**` 경로에서만 돌기 때문에, PR 이 `web/` 아래를 바꿀 때만 필수다. 그 밖의 검사도 실패나
진행 중인 것이 하나라도 있으면 머지하지 않는다. **같은 워크플로의** 같은 이름 검사가 여러 번 돌았으면
가장 최근 것(id 가 가장 큰 것)만 본다. 다른 워크플로의 같은 이름은 따로 센다 — SQL 시험 워크플로들이 잡 이름
`sql` 을 함께 쓴다. 이 워크플로 자신의 잡(`automerge` 로 시작)은 세지 않는다.

CLI: `python automerge_gate.py --repo OWNER/NAME --pr N [--expected-sha SHA] [--dry-run]`
`gh` CLI 로 PR·검사를 읽고 판정대로 머지·코멘트한다. 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass

import publish_trigger

LABEL = "automerge"
BLOCK_LABEL = "do-not-merge"
BASE_BRANCH = "main"
ALWAYS_REQUIRED = ("test",)
WEB_REQUIRED = ("build-deploy",)
WEB_PREFIX = "web/"
PUBLISH_BRANCH_PREFIX = "publish/"
PUBLISH_PATH_PREFIX = "web/data/briefs/"
SELF_CHECK_PREFIX = "automerge"
COMMENT_MARKER = "<!-- grm-automerge:{code}:{sha} -->"

OK_CONCLUSIONS = {"success", "neutral", "skipped"}
FAILED_STATUS_STATES = {"failure", "error"}


@dataclass(frozen=True)
class Decision:
    action: str          # merge | wait | skip | reject
    code: str            # 사유 코드(코멘트 중복 방지 표식에도 쓴다)
    message: str         # 사람이 읽는 한국어 사유

    @property
    def comment(self) -> bool:
        return self.action == "reject"


def _label_names(pr: dict) -> set[str]:
    return {(lb.get("name") if isinstance(lb, dict) else str(lb)) or "" for lb in pr.get("labels") or []}


def is_publish_pr(pr: dict, files: list[str]) -> tuple[bool, str]:
    """브리프 발행 PR 인가 — (여부, 사유)."""
    head = pr.get("headRefName") or ""
    if head.startswith(PUBLISH_BRANCH_PREFIX):
        return True, f"head 브랜치가 발행 브랜치({head})"
    is_pub, _, _ = publish_trigger.classify_commit(pr.get("title") or "")
    if is_pub:
        return True, "PR 제목이 발행 커밋 제목 형식(publish(web)…)"
    hits = [f for f in files if f.startswith(PUBLISH_PATH_PREFIX)]
    if hits:
        return True, f"발행 브리프 경로 변경({hits[0]})"
    return False, ""


def attach_workflow(check_runs: list[dict], suite_paths: dict[int, str]) -> list[dict]:
    """체크런마다 `workflow` 를 붙인다 — 워크플로 파일 경로, 모르면 check suite 번호.

    suite 는 실행마다 새로 생기므로 suite 만 열쇠로 쓰면 다시 돌려 초록이 된 뒤에도 옛 실패가 남는다. 경로를
    모를 때만 suite 로 갈라 센다(실패가 가려지지 않는 쪽).
    """
    return [{**r, "workflow": suite_paths.get(r.get("suite")) or f"suite {r.get('suite')}"} for r in check_runs]


def latest_checks(check_runs: list[dict]) -> dict[tuple[str, str], dict]:
    """(워크플로, 이름)별 가장 최근 체크런(id 최대). 이 워크플로 자신의 잡은 뺀다."""
    out: dict[tuple[str, str], dict] = {}
    for run in check_runs:
        name = run.get("name") or ""
        if name.startswith(SELF_CHECK_PREFIX):
            continue
        key = (run.get("workflow") or "", name)
        if key not in out or (run.get("id") or 0) > (out[key].get("id") or 0):
            out[key] = run
    return out


def summarize_checks(check_runs: list[dict], statuses: list[dict]) -> tuple[list[str], list[str], list[dict]]:
    """(실패 이름들, 진행 중 이름들, 워크플로·이름별 최신 체크런)."""
    latest = latest_checks(check_runs)
    failed, pending = [], []
    names = [name for _, name in latest]
    for (workflow, name), run in sorted(latest.items()):
        if names.count(name) > 1:            # 이름이 겹치면 어느 워크플로인지 적는다
            name = f"{name}({workflow.rsplit('/', 1)[-1]})"
        if run.get("status") != "completed":
            pending.append(name)
        elif (run.get("conclusion") or "") not in OK_CONCLUSIONS:
            failed.append(f"{name}={run.get('conclusion')}")
    for st in statuses:
        ctx, state = st.get("context") or "", st.get("state") or ""
        if state in FAILED_STATUS_STATES:
            failed.append(f"{ctx}={state}")
        elif state != "success":
            pending.append(ctx)
    return failed, pending, list(latest.values())


def required_checks(files: list[str]) -> tuple[str, ...]:
    if any(f.startswith(WEB_PREFIX) for f in files):
        return ALWAYS_REQUIRED + WEB_REQUIRED
    return ALWAYS_REQUIRED


def evaluate(pr: dict, files: list[str], check_runs: list[dict], statuses: list[dict],
             expected_sha: str | None = None) -> Decision:
    head = pr.get("headRefOid") or ""
    if (pr.get("state") or "").upper() != "OPEN":
        return Decision("skip", "not_open", "PR 이 열려 있지 않음")
    labels = _label_names(pr)
    if LABEL not in labels:
        return Decision("skip", "no_label", f"`{LABEL}` 라벨 없음")
    if BLOCK_LABEL in labels:
        return Decision("reject", "do_not_merge", f"`{BLOCK_LABEL}` 라벨이 있어 자동 머지하지 않습니다.")
    pub, why = is_publish_pr(pr, files)
    if pub:
        return Decision("reject", "publish_pr",
                        f"브리프 발행 PR 은 대표 승인 뒤 사람이 머지합니다. 자동 머지하지 않습니다({why}).")
    if pr.get("isCrossRepository"):
        return Decision("reject", "fork", "포크 브랜치 PR 은 자동 머지하지 않습니다.")
    if pr.get("isDraft"):
        return Decision("skip", "draft", "draft PR")
    if (pr.get("baseRefName") or "") != BASE_BRANCH:
        return Decision("reject", "base_not_main", f"base 가 {BASE_BRANCH} 가 아님({pr.get('baseRefName')}).")
    if expected_sha and expected_sha != head:
        return Decision("wait", "head_moved",
                        f"검사한 커밋({expected_sha[:8]})과 현재 head({head[:8]})가 다름; 새 커밋 검사를 기다림")
    failed, pending, latest = summarize_checks(check_runs, statuses)
    if failed:
        return Decision("reject", "checks_failed",
                        "검사가 실패해 자동 머지하지 않습니다: " + ", ".join(failed)
                        + ". 고쳐서 새 커밋을 올리면 라벨은 그대로이므로 초록이 될 때 다시 머지를 시도합니다.")
    required = {n: [r.get("conclusion") for r in latest if r.get("name") == n] for n in required_checks(files)}
    missing = [n for n, got in required.items() if not got]
    if pending or missing:
        return Decision("wait", "checks_pending",
                        "검사 대기: " + ", ".join(pending + [f"{n}(미도착)" for n in missing]))
    not_green = [f"{n}={c}" for n, got in required.items() for c in got if c != "success"]
    if not_green:
        return Decision("reject", "required_not_success",
                        "필수 검사가 success 가 아님: " + ", ".join(not_green))
    mergeable = (pr.get("mergeable") or "UNKNOWN").upper()
    state = (pr.get("mergeStateStatus") or "").upper()
    if mergeable == "CONFLICTING" or state == "DIRTY":
        return Decision("reject", "conflict",
                        "main 과 충돌이 있어 자동 머지하지 않습니다. rebase 후 push 하면 다시 시도합니다.")
    if mergeable != "MERGEABLE":
        return Decision("wait", "mergeable_unknown", "머지 가능 여부를 GitHub 이 계산 중")
    return Decision("merge", "ok", "모든 검사 초록·머지 가능")


# ── gh CLI 배선 ──────────────────────────────────────────────────────────────

def _gh(args: list[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def _gh_lines(args: list[str]) -> list[dict]:
    return [json.loads(line) for line in _gh(args).splitlines() if line.strip()]


PR_FIELDS = ("number,state,isDraft,labels,baseRefName,headRefName,headRefOid,"
             "isCrossRepository,title,mergeable,mergeStateStatus")


def fetch(repo: str, pr_number: int) -> tuple[dict, list[str], list[dict], list[dict]]:
    pr = json.loads(_gh(["pr", "view", str(pr_number), "-R", repo, "--json", PR_FIELDS]))
    sha = pr["headRefOid"]
    files = [f["filename"] for f in _gh_lines(
        ["api", f"repos/{repo}/pulls/{pr_number}/files", "--paginate", "--jq", ".[] | {filename}"])]
    runs = _gh_lines(["api", f"repos/{repo}/commits/{sha}/check-runs?per_page=100", "--paginate",
                      "--jq", ".check_runs[] | {id, name, status, conclusion, suite: .check_suite.id}"])
    try:
        paths = {r["suite"]: r["path"] for r in _gh_lines(
            ["api", f"repos/{repo}/actions/runs?head_sha={sha}&per_page=100", "--paginate",
             "--jq", ".workflow_runs[] | {suite: .check_suite_id, path}"])}
    except subprocess.CalledProcessError as exc:
        paths = {}
        print(f"워크플로 목록을 읽지 못해 check suite 별로 판정한다: {(exc.stderr or '').strip()[:200]}")
    runs = attach_workflow(runs, paths)
    statuses = _gh_lines(["api", f"repos/{repo}/commits/{sha}/status", "--jq",
                          ".statuses[] | {context, state}"])
    return pr, files, runs, statuses


def already_commented(repo: str, pr_number: int, marker: str) -> bool:
    bodies = _gh(["api", f"repos/{repo}/issues/{pr_number}/comments", "--paginate", "--jq", ".[].body"])
    return marker in bodies


def run(repo: str, pr_number: int, expected_sha: str | None, dry_run: bool,
        unknown_retries: int = 6, unknown_sleep: float = 10.0) -> Decision:
    for attempt in range(unknown_retries + 1):
        pr, files, runs, statuses = fetch(repo, pr_number)
        decision = evaluate(pr, files, runs, statuses, expected_sha)
        if decision.code != "mergeable_unknown" or attempt == unknown_retries:
            break
        time.sleep(unknown_sleep)
    sha = pr.get("headRefOid") or ""
    print(f"PR #{pr_number} head={sha[:12]} → {decision.action} ({decision.code}): {decision.message}")
    if dry_run:
        return decision
    if decision.action == "merge":
        _gh(["pr", "merge", str(pr_number), "-R", repo, "--squash", "--match-head-commit", sha])
        print(f"PR #{pr_number} 머지 완료(head {sha[:12]} 고정)")
    elif decision.comment:
        marker = COMMENT_MARKER.format(code=decision.code, sha=sha)
        if already_commented(repo, pr_number, marker):
            print("같은 사유·같은 커밋 코멘트가 이미 있음 — 다시 남기지 않음")
        else:
            body = f"{marker}\n**자동 머지 보류** — {decision.message}\n\n(`{LABEL}` 라벨은 그대로 둡니다.)"
            _gh(["pr", "comment", str(pr_number), "-R", repo, "--body", body])
    return decision


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--expected-sha", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    run(a.repo, a.pr, a.expected_sha or None, a.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
