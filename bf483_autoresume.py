"""483 전문 소급 자동 재개 판정 — FDA 차단(fda-bot-block)으로 멈추면 쉬었다가 작게 다시 시도한다.

규칙(최근 완료 회차 기준, 오래된 것부터 읽어 꼬리만 본다):
  · 진행 중·대기 중 회차가 있으면 → wait
  · 마지막 회차가 대상 0건(끝) → done
  · 마지막 회차가 차단 → 연속 차단 2회면 stop(멈춤·장부 알림), 아니면 쿨다운(기본 6h) 뒤 resume_small
  · 마지막 회차가 성공(차단 아님, 대상>0) → 회차 간격(기본 90분) 뒤 resume
  · 마지막 회차가 비-차단 실패 → stop
  · 마지막 회차가 대상은 있었는데 전문도 '읽어 봄' 기록도 하나도 못 남김 → stop(같은 문서만 되풀이하는 헛돌기)
  · 매일 예약 회차(최근 45일)·문서 지목 회차는 차단된 경우만 본다 — 그 '대상 0' 은 전체 소급의 끝이 아니다
  · 조용한 창(22:07 예약 회차·일 21:00~월 10:00 발행 경로)에는 dispatch 하지 않는다 → wait
성공 뒤 이어 가기: 차단이 풀려 성공하면 쿨다운 없이 회차 간격만 두고 정상 크기로 돌아간다.
차단 요청을 우회·위장하지 않는다 — 간격·양만 조절한다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
WF = "grm-fda483-body-full-backfill.yml"
COOLDOWN_AFTER_BLOCK_H = 6.0
GAP_AFTER_SUCCESS_MIN = 90
BACKFILL_SINCE = "2016-01-01"     # 전체 소급 회차의 게시일 하한 — 이 값으로 돈 회차만 진척·완료를 말해 준다
NORMAL = {"limit": "40", "pdf_delay_s": "60"}
SMALL = {"limit": "20", "pdf_delay_s": "90"}


@dataclass
class Run:
    id: int
    status: str            # queued|in_progress|completed ...
    conclusion: str        # success|failure|...
    finished_at: datetime  # UTC
    blocked: bool = False
    targets: int = -1      # 리포트 없으면 -1
    progressed: int = -1   # 전문 적용 + '읽었지만 관찰 없음' 기록 수(리포트에 칸이 없으면 -1)
    since: str = BACKFILL_SINCE   # 리포트의 게시일 하한(리포트가 없으면 전체 소급으로 본다)


def in_quiet_window(now_utc: datetime) -> bool:
    k = now_utc.astimezone(KST)
    hm = k.hour * 100 + k.minute
    if 2150 <= hm <= 2320:
        return True
    if k.isoweekday() == 7 and hm >= 2100:
        return True
    if k.isoweekday() == 1 and hm < 1000:
        return True
    return False


def decide(runs: list[Run], now: datetime) -> tuple[str, dict[str, str], str]:
    """runs 는 최신순. (행동, dispatch 입력, 사유)."""
    if any(r.status != "completed" for r in runs):
        return "wait", {}, "진행 중인 회차가 있다"
    done = [r for r in runs if r.status == "completed"
            and (r.since == BACKFILL_SINCE or r.blocked or r.conclusion != "success")]
    if not done:
        return "wait", {}, "회차 기록 없음 — 수동으로 먼저 한 번 돌린다"
    last = done[0]
    if last.conclusion != "success":
        return "stop", {}, f"회차 {last.id} 결론 {last.conclusion} — 차단이 아닌 실패, 사람이 확인"
    if last.blocked:
        streak = 0
        for r in done:
            if r.conclusion == "success" and r.blocked:
                streak += 1
            else:
                break
        if streak >= 2:
            return "stop", {}, f"연속 차단 {streak}회 — 멈춤"
        if now - last.finished_at < timedelta(hours=COOLDOWN_AFTER_BLOCK_H):
            return "wait", {}, "차단 쿨다운 중"
        action, inputs, why = "resume_small", dict(SMALL), "쿨다운 뒤 작게 재시도"
    else:
        if last.targets == 0:
            return "done", {}, "대상 0 — 소급 완료"
        if last.targets > 0 and last.progressed == 0:
            return "stop", {}, f"회차 {last.id} 진척 0(대상 {last.targets}) — 같은 문서만 되풀이, 사람이 확인"
        if now - last.finished_at < timedelta(minutes=GAP_AFTER_SUCCESS_MIN):
            return "wait", {}, "회차 간격 대기"
        action, inputs, why = "resume", dict(NORMAL), "이어서 진행"
    if in_quiet_window(now):
        return "wait", {}, "조용한 창(예약·발행 경로)"
    return action, inputs, why


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def load_runs(limit: int = 8) -> list[Run]:
    raw = json.loads(_gh("run", "list", "--workflow", WF, "--limit", str(limit),
                         "--json", "databaseId,status,conclusion,updatedAt"))
    runs: list[Run] = []
    for item in raw:
        fin = datetime.fromisoformat(item["updatedAt"].replace("Z", "+00:00"))
        run = Run(int(item["databaseId"]), item["status"], item.get("conclusion") or "", fin)
        if run.status == "completed" and run.conclusion == "success":
            try:
                d = os.path.join(os.environ.get("RUNNER_TEMP", "."), f"r{run.id}")
                _gh("run", "download", str(run.id), "-n", "fda483-body-full-report", "-D", d)
                rep = json.load(open(os.path.join(d, "fda483_body_full_report.json"), encoding="utf-8"))
                run.blocked = bool(rep.get("fda_bot_block"))
                run.since = str(rep.get("since") or BACKFILL_SINCE)
                run.targets = int(rep.get("targets", -1))
                if rep.get("mode") == "apply" and "checks_recorded" in rep:
                    run.progressed = int(rep.get("applied") or 0) + int(rep["checks_recorded"] or 0)
            except Exception:  # noqa: BLE001 — 리포트 없는 회차는 차단 아님·대상 미상으로 둔다
                pass
        runs.append(run)
    return runs


def main() -> int:
    for stream in (sys.stdout, sys.stderr):   # Windows cp949 콘솔에서 한글·기호 출력 보호
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    now = datetime.now(timezone.utc)
    action, inputs, why = decide(load_runs(), now)
    print(f"action={action} why={why} inputs={inputs}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"action={action}\nreason={why}\n")
    if action in ("resume", "resume_small"):
        args = ["workflow", "run", WF, "-f", "apply=true", "-f", f"since={BACKFILL_SINCE}"]
        for k, v in inputs.items():
            args += ["-f", f"{k}={v}"]
        _gh(*args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
