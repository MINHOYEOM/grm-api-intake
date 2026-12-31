"""최근 실행 가운데 아티팩트가 실제로 있는 가장 새 것에서 받는다(gh CLI).

늦게 온 예약 수집은 '이미 수집됨'으로 30초 만에 success 로 끝나고 아티팩트를 남기지 않는다(grm-intake.yml gate 잡).
그 수집이 깨운 원천 대조도 똑같이 빈 채로 success 다. '가장 최근 성공 실행 하나'만 보면 그 빈 실행을 집는다(12-31 실행 52882590243).
받은 것이 오늘 것인지는 여기서 정하지 않는다. 읽는 쪽이 기록 안의 날짜로 판정한다.

없음과 조회 실패를 가른다.
  0  받았거나, 본 실행 어디에도 없다(로그: '없음')
  1  GitHub 조회·내려받기 실패(로그: ::error::). 옛 실행으로 넘어가지 않는다 — 어제 것을 받아 오면 '오늘 수집이 아직 없다'로 잘못 읽힌다
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from typing import Any, Callable

from schedule_catchup import DRY_RUN_MARK, PARTIAL_RUN_MARK

TRIES = 3


def gh(args: list[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8", timeout=120).stdout


def fetch(repo: str, workflow: str, artifact: str, dest: str, *, limit: int = 10, success: bool = False, branch: str = "",
          before: str = "", full_only: bool = False, run: Callable[[list[str]], str] = gh,
          sleep: Callable[[float], None] = time.sleep, say: Callable[[str], None] = print) -> int:
    def again(do: Callable[[], str]) -> str:
        for _ in range(TRIES - 1):
            try:
                return do()
            except (subprocess.SubprocessError, OSError):
                sleep(5)
        return do()

    def download(rid: str) -> str:
        shutil.rmtree(dest, ignore_errors=True)      # 반쯤 받은 파일을 남기지 않는다
        return run(["run", "download", rid, "-R", repo, "-n", artifact, "-D", dest])

    step = "실행 목록 조회"
    try:
        args = ["run", "list", "-R", repo, "--workflow", workflow, "--limit", str(limit), "--json", "databaseId,createdAt,displayTitle"]
        args += (["--branch", branch] if branch else []) + (["--status", "success"] if success else [])
        runs: list[dict[str, Any]] = json.loads(again(lambda: run(args)))
        for r in sorted(runs, key=lambda x: x["createdAt"], reverse=True):
            rid, title = str(r["databaseId"]), r.get("displayTitle") or ""
            if before and r["createdAt"] >= before:
                continue
            if full_only and (PARTIAL_RUN_MARK in title or DRY_RUN_MARK in title):
                say(f"실행 {rid}: 부분 실행·미리보기라 넘어간다")
                continue
            step = f"실행 {rid} 의 아티팩트 조회"
            found = json.loads(again(lambda: run(["api", f"repos/{repo}/actions/runs/{rid}/artifacts?name={artifact}"])))["artifacts"]
            if not any(a["name"] == artifact and not a["expired"] for a in found):
                say(f"실행 {rid}({r['createdAt']}): {artifact} {'만료' if found else '없음'}. 다음 실행을 본다")
                continue
            step = f"실행 {rid} 의 {artifact} 내려받기"
            again(lambda: download(rid))
            say(f"실행 {rid}({r['createdAt']}): {artifact} 받음")
            return 0
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as exc:
        shutil.rmtree(dest, ignore_errors=True)
        why = str(getattr(exc, "stderr", "") or "").strip().replace("\n", " ")[:300]
        say(f"::error::{step} 실패({type(exc).__name__}) {why}".rstrip())
        return 1
    say(f"::warning::{workflow} 최근 실행 {len(runs)}개에 받을 {artifact} 없음")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--workflow", required=True)
    ap.add_argument("--artifact", required=True)
    ap.add_argument("--dir", required=True, help="받을 폴더(있으면 비우고 받는다)")
    ap.add_argument("--limit", type=int, default=10, help="새 것부터 볼 실행 수")
    ap.add_argument("--branch", default="")
    ap.add_argument("--success", action="store_true", help="성공한 실행만")
    ap.add_argument("--before", default="", help="이 시각(UTC ISO) 전에 만든 실행만")
    ap.add_argument("--full-only", action="store_true", help="수집의 부분 실행·미리보기는 뺀다")
    a = ap.parse_args(argv)
    return fetch(os.environ["GITHUB_REPOSITORY"], a.workflow, a.artifact, a.dir, limit=a.limit, success=a.success,
                 branch=a.branch, before=a.before, full_only=a.full_only)


if __name__ == "__main__":
    sys.exit(main())
