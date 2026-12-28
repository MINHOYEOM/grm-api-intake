#!/usr/bin/env python3
"""DB 예약(pg_cron) 목록을 주간 백업에 담고, 되살릴 때 쓸 문장을 만든다.

예약은 확장이 가진 표(cron.job)에 있어 public·private 덤프에 들어가지 않는다. 읽기 전용 관리 API 로 목록만 읽는다.
★실행 로그는 누구나 본다. 출력은 개수와 예약 번호뿐이고 명령 원문은 내보내지 않는다.

  dump        --out cron.json      env SUPABASE_ACCESS_TOKEN · SUPABASE_PROJECT_REF
  restore-sql --in cron.json       되살릴 DB 에서 돌릴 문장을 낸다. 모두 꺼진 상태로 들어간다.

명령에 주소나 열쇠로 보이는 글자가 있으면 그 명령은 담지 않고 실패한다(열쇠는 백업에 두지 않는다).
종료 코드: 0 성공 · 1 실패.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

FIELDS = ("jobid", "jobname", "schedule", "command", "database", "username", "active")
QUERY = """select (select r.rolsuper or r.rolbypassrls from pg_catalog.pg_roles r where r.rolname = current_user) as sees_all,
  (select coalesce(pg_catalog.json_agg(pg_catalog.json_build_object('jobid', j.jobid, 'jobname', j.jobname, 'schedule', j.schedule,
    'command', j.command, 'database', j.database, 'username', j.username, 'active', j.active) order by j.jobid), '[]') from cron.job j) as jobs"""

_SECRET = re.compile(
    r"\w+://|\beyJ|\bsb_|\bsk-|\bgh[pousr]_|bearer|api_?-?key|authorization|passw|secret|token|credential|service_role|\bvault\b|\bnet\.http"
    r"|(?=[A-Za-z+/=-]*\d)[A-Za-z0-9+/=-]{32,}", re.I)


class CronError(Exception):
    """출력해도 되는 말만 담는다."""


def looks_secret(command: str) -> bool:
    return bool(_SECRET.search(command))


def jobs_from(payload) -> list[dict]:
    """API 응답에서 예약 목록을 꺼낸다. 일부만 보이는 역할이거나 비었으면 실패한다(cron.job 은 행 단위 권한이 켜져 있다)."""
    try:
        row, = payload
        jobs = [{k: j[k] for k in FIELDS} for j in row["jobs"]]
        sees_all = row["sees_all"]
    except (TypeError, ValueError, KeyError):
        raise CronError("예약 목록 응답의 모양이 다릅니다") from None
    if sees_all is not True:
        raise CronError("예약 전체를 볼 수 없는 역할입니다")
    if not jobs:
        raise CronError("예약 목록이 비었습니다")
    for j in jobs:
        if not all(isinstance(j[k], str) and j[k].strip() for k in ("jobname", "schedule", "command", "database")):
            raise CronError(f"예약 {j['jobid']}: 이름·시각·명령·데이터베이스 가운데 빈 값이 있습니다")
    return jobs


def fetch(ref: str, token: str, attempts: int = 3, pause: float = 5) -> list[dict]:
    req = urllib.request.Request(
        f"https://api.supabase.com/v1/projects/{ref}/database/query/read-only", data=json.dumps({"query": QUERY}).encode(), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "grm-db-backup"})
    for left in range(attempts - 1, -1, -1):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return jobs_from(json.load(r))
        except urllib.error.HTTPError as e:
            reason, again = f"HTTP {e.code}", e.code >= 500 or e.code == 429
            e.close()
        except (OSError, ValueError) as e:
            reason, again = type(e).__name__, True
        if not (left and again):
            break
        time.sleep(pause)
    raise CronError(f"예약 목록을 읽지 못했습니다({reason})")


def quote(text: str) -> str:
    body = text.replace("'", "''")
    return f"E'{body.replace(chr(92), chr(92) * 2)}'" if "\\" in body else f"'{body}'"


def restore_sql(jobs: list[dict]) -> str:
    """꺼진 상태로 넣는 문장. 원래 켜져 있던 예약은 아래 주석의 문장으로 하나씩 켠다."""
    out = ["-- 예약을 모두 꺼진 상태로 넣는다. 자료를 확인한 뒤 맨 아래 문장으로 켠다.", "begin;"]
    out += [f"select cron.schedule_in_database({quote(j['jobname'])}, {quote(j['schedule'])}, {quote(j['command'])}, "
            f"{quote(j['database'])}, null, false);" for j in jobs]
    out += ["commit;", ""]
    names = [j["jobname"] for j in jobs if j["active"]]
    if names:
        # 이름에 줄바꿈이 있어도 주석 밖으로 나오지 않게 한 줄로 만든다.
        listed = " ".join(", ".join(quote(n) for n in names).split())
        out.append(f"-- select cron.alter_job(jobid, active := true) from cron.job where jobname in ({listed});")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("dump").add_argument("--out", required=True, type=Path)
    sub.add_parser("restore-sql").add_argument("--in", dest="src", required=True, type=Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "restore-sql":
            sys.stdout.write(restore_sql(json.loads(a.src.read_text(encoding="utf-8"))))
            return 0
        jobs = fetch(os.environ["SUPABASE_PROJECT_REF"], os.environ["SUPABASE_ACCESS_TOKEN"])
        held = [j["jobid"] for j in jobs if looks_secret(j["command"])]
        a.out.write_text(json.dumps([j for j in jobs if j["jobid"] not in held], ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"- DB 예약 {len(jobs) - len(held)}/{len(jobs)}개를 담았습니다(켜진 것 {sum(j['active'] is True for j in jobs)}개)")
        if held:
            print(f"::error::예약 {', '.join(map(str, held))}: 주소나 열쇠로 보이는 글자가 있어 담지 않았습니다")
            return 1
    except CronError as e:
        print(f"::error::{e}")
        return 1
    except Exception as e:  # noqa: BLE001 — 원문에는 명령이나 열쇠가 실릴 수 있다
        print(f"::error::예상 밖 오류({type(e).__name__}) — 원문은 싣지 않습니다")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
