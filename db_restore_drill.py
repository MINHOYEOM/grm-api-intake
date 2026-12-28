#!/usr/bin/env python3
"""백업을 임시 데이터베이스에 실제로 되살려 보고 대조한다 — grm-db-restore-drill.yml 전용.

운영 DB 에는 쓰지 않는다. 되살리는 곳은 GitHub 실행 안의 컨테이너(네트워크 없음)이고 끝나면 지운다.
★이 저장소의 실행 로그는 누구나 본다. 그래서 psql·gpg 의 오류 원문을 절대 출력하지 않는다 — COPY 오류의 DETAIL·CONTEXT 에는
  회원 자료가 그대로 실린다. 내보내는 것은 오류 코드(SQLSTATE), 스키마 문장의 머리(코드라서 공개), 표 이름, 개수뿐이다.

  unpack   --enc X.tar.gz.gpg --out DIR     개인키(env DB_BACKUP_GPG_PRIVATE_KEY)로 풀어 정해진 파일만 꺼낸다
  live     --out live.json                  운영 공개 조회(anon)의 개수만 읽어 둔다
  restore  --dir DIR --container NAME [--live live.json] [--live-tolerance 0.05] [--report FILE]
  provider-backups                          Supabase 자체 일일 백업의 최신 시각을 읽는다(되살리지 않는다)

종료 코드: 0 합격 · 1 불합격 · 2 사용 오류.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from collections import Counter
from pathlib import Path

import db_backup_cron as dbc
import db_backup_verify as dbv

EXPECTED_FPR = "23C48C109F69820B410C3612F21828B7E6566191"
MEMBERS = ("schema.sql", "data.sql", "counts.json", "verify_report.md")
CRON_MEMBER = "cron.json"   # 2026-12-28 까지의 백업에는 없다
# 로그인하지 않은 사람에게 한 줄도 보이면 안 되는 표. 되살린 DB 에서 권한까지 살아났는지 본다.
MEMBER_TABLES = ("firm_watchlist", "user_interest", "user_feedback", "admin_user", "admin_audit_log", "newsletter_dispatch_log")
SELF_TOLERANCE = 0.01
PROVIDER_MAX_AGE_H = 36

# 덤프(public·private)가 기대지만 담고 있지 않은 것: Supabase 가 만들어 주는 역할·스키마·확장·auth 함수.
PRELUDE = """
create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
create role authenticator nologin; create role supabase_admin nologin superuser; create role supabase_auth_admin nologin;
grant anon, authenticated, service_role to postgres;
create schema extensions; create schema auth;
create extension vector schema extensions; create extension pg_trgm schema extensions;
create extension pgcrypto schema extensions; create extension "uuid-ossp" schema extensions;
create table auth.users (id uuid primary key, email text, created_at timestamptz);
create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
create function auth.role() returns text language sql stable as $$ select nullif(current_setting('request.jwt.claim.role', true), '') $$;
create function auth.email() returns text language sql stable as $$ select nullif(current_setting('request.jwt.claim.email', true), '') $$;
create function auth.jwt() returns jsonb language sql stable as $$ select nullif(current_setting('request.jwt.claims', true), '')::jsonb $$;
grant usage on schema extensions, auth to anon, authenticated, service_role;
create publication supabase_realtime;
alter database postgres set search_path to "$user", public, extensions;
"""

# 임시 DB 에는 예약 확장(pg_cron)이 없다. 같은 이름·같은 인자의 표와 함수로 되살리는 문장만 돌려 본다. 예약은 실행되지 않는다.
CRON_STUB = """
create schema cron;
create table cron.job (jobid bigint generated always as identity, jobname text, schedule text, command text, database text, active boolean);
create function cron.schedule_in_database(job_name text, schedule text, command text, database text, username text default null, active boolean default true)
  returns bigint language sql as $$ insert into cron.job (jobname, schedule, command, database, active) values ($1, $2, $3, $4, $6) returning jobid $$;
"""
_CALL = re.compile(r"\b(public|private)\.(\w+)\s*\(")

# 화면이 실제로 부르는 공개 조회. (이름, 부를 문장, 개수를 꺼내는 길)
SCREENS = (
    ("findings_search", "public.findings_search()", ("totals", "findings")),
    ("findings_stats", "public.findings_stats()", ("totals", "findings")),
    ("fda_inspection_stats", "public.fda_inspection_stats()", ("totals", "inspections")),
    ("mfds_inspector_index", "public.mfds_inspector_index()", ()),
)

# 화면에 나오는 지적의 조건. findings_stats_compute()(085)와 공개 읽기 정책이 쓰는 것과 같다(tests/test_db_restore_drill.py 가 대조).
# 나머지는 일부러 숨긴 행이다: 의약품 아님·잘린 조각·새 글로 대체됨·지적 아님·검수에서 반려.
FINDINGS_SHOWN = "scope_status = 'ok' and review_status <> 'rejected'"

_PRIVATE_FUNCTION = re.compile(r'^CREATE (?:OR REPLACE )?FUNCTION "?private"?\.', re.M)
_PRIVATE_TABLE = re.compile(r'^CREATE TABLE (?:IF NOT EXISTS )?"?private"?\."?(\w+)"?', re.M)
_PRIVATE_COPY = re.compile(r'^COPY "?private"?\."?(\w+)"? ')

_ERR = re.compile(r"^psql:<stdin>:(\d+): (?:ERROR|FATAL|PANIC):\s+([0-9A-Z]{5})\s*$")
_STATEMENT = re.compile(r"^(CREATE|ALTER|COMMENT|GRANT|REVOKE|DROP|SELECT|SET|COPY)\b")


class DrillError(Exception):
    """출력해도 되는 말만 담는다."""


def number_of(value, path: tuple[str, ...]) -> int | None:
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    if isinstance(value, list):
        return len(value)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def close(a: int, b: int, tolerance: float) -> bool:
    return abs(a - b) <= max(a, b) * tolerance


def psql_errors(stderr: str) -> list[tuple[int, str]]:
    """(줄, SQLSTATE). 모양을 모르는 줄은 내용을 버리고 '?????' 로만 센다 — 조용히 넘기지 않는다."""
    out = []
    for line in stderr.splitlines():
        m = _ERR.match(line)
        if m:
            out.append((int(m[1]), m[2]))
        elif line.strip() and not re.search(r"\b(NOTICE|WARNING|INFO):\s", line):
            out.append((0, "?????"))
    return out


def schema_statement(lines: list[str], number: int) -> str:
    """오류 줄이 속한 스키마 문장의 머리. 스키마는 공개 코드라 이름을 적어도 된다."""
    for i in range(min(number, len(lines)) - 1, -1, -1):
        if _STATEMENT.match(lines[i]):
            return lines[i].strip()[:110]
    return "(문장 위치 모름)"


# ── unpack ────────────────────────────────────────────────────────────────────
def unpack(enc: Path, out: Path, key: str, passphrase: str = "", expected_fpr: str = EXPECTED_FPR) -> None:
    if not key.strip():
        raise DrillError("개인키(DB_BACKUP_GPG_PRIVATE_KEY)가 없습니다 — 저장된 백업은 열 수 없습니다")
    # gpg-agent 소켓 경로는 길이 제한이 있어 짧은 임시 폴더를 쓴다. 끝나면 열쇠째 지운다.
    home = Path(tempfile.mkdtemp(prefix="gd"))
    plain = out / "backup.tar.gz"
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("DB_BACKUP_GPG")}, "GNUPGHOME": str(home)}
    try:
        home.chmod(0o700)

        def gpg(*args: str, data: str | None = None) -> str:
            r = subprocess.run(["gpg", "--batch", "--quiet", *args], input=data, env=env, text=True,
                               encoding="utf-8", capture_output=True)
            if r.returncode:
                raise DrillError(f"gpg {args[-2] if len(args) > 1 else args[0]} 실패(종료 {r.returncode})")
            return r.stdout

        try:
            gpg("--import", "-", data=key)
        except DrillError:
            raise DrillError("개인키를 읽지 못했습니다") from None
        fprs = [l.split(":")[9] for l in gpg("--with-colons", "--list-secret-keys").splitlines() if l.startswith("fpr:")]
        if expected_fpr not in fprs:
            raise DrillError("개인키 지문이 백업을 잠근 열쇠와 다릅니다")
        out.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            gpg("--yes", "--pinentry-mode", "loopback", "--passphrase-fd", "0", "--output", str(plain),
                "--decrypt", str(enc), data=passphrase + "\n")
        except DrillError:
            raise DrillError("백업을 풀지 못했습니다(파일이 상했거나 열쇠·암호가 다릅니다)") from None
        try:
            with tarfile.open(plain) as tar:
                has_cron = CRON_MEMBER in tar.getnames()
                for name in (*MEMBERS, CRON_MEMBER) if has_cron else MEMBERS:
                    src = tar.extractfile(name)
                    if src is None:
                        raise KeyError(name)
                    with src, open(out / name, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        except (tarfile.TarError, KeyError, EOFError, OSError):
            raise DrillError("백업 묶음 안의 파일이 모자라거나 상했습니다") from None
    finally:
        plain.unlink(missing_ok=True)   # 상한 백업은 풀리다 만 평문을 남긴다 — 실패해도 지운다
        subprocess.run(["gpgconf", "--kill", "all"], env=env, capture_output=True)
        shutil.rmtree(home, ignore_errors=True)


def private_row_counts(lines) -> dict[str, int]:
    """data.sql 안 private 표의 행 수(db_backup_verify 는 public 만 센다)."""
    counts: dict[str, int] = {}
    current, copying = None, False
    for raw in lines:
        line = raw.rstrip("\n")
        if copying:
            if line == "\\.":
                copying = False
            elif current:
                counts[current] += 1
        elif line.startswith("COPY ") and line.endswith("FROM stdin;"):
            copying, m = True, _PRIVATE_COPY.match(line)
            current = m[1] if m else None
            if current:
                counts[current] = 0
    return counts


# ── restore ───────────────────────────────────────────────────────────────────
class Database:
    def __init__(self, container: str):
        self.base = ["docker", "exec", "-i", container, "psql", "-X", "-q", "-U", "postgres", "-d", "postgres",
                     "-v", "VERBOSITY=sqlstate"]

    def load(self, path: Path) -> list[tuple[int, str]]:
        with open(path, "rb") as fh:
            r = subprocess.run([*self.base, "-o", "/dev/null", "-f", "-"], stdin=fh, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE)
        errors = psql_errors(r.stderr.decode("utf-8", "replace"))
        return errors or ([(0, "?????")] if r.returncode else [])

    def json(self, sql: str, role: str = ""):
        """한 값(JSON)을 읽는다. 실패하면 SQLSTATE 만 담아 던진다."""
        script = "set statement_timeout = '120s';\n" + (f"set role {role};\n" if role else "") + sql + ";\n"
        r = subprocess.run([*self.base, "-A", "-t", "-v", "ON_ERROR_STOP=1", "-f", "-"], input=script.encode("utf-8"),
                           capture_output=True)
        if r.returncode:
            codes = [c for _, c in psql_errors(r.stderr.decode("utf-8", "replace"))]
            raise DrillError(codes[0] if codes else "?????")
        text = r.stdout.decode("utf-8").strip()
        return json.loads(text) if text else None


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


FK_SQL = """select coalesce(json_agg(json_build_object('table', c.conrelid::regclass::text, 'ref', c.confrelid::regclass::text,
  'name', c.conname, 'auth', c.confrelid = 'auth.users'::regclass,
  'on', (select string_agg(format('r.%I = t.%I', ra.attname, ta.attname), ' and ') from unnest(c.conkey, c.confkey) k(a, b)
         join pg_attribute ta on ta.attrelid = c.conrelid and ta.attnum = k.a
         join pg_attribute ra on ra.attrelid = c.confrelid and ra.attnum = k.b),
  'filled', (select string_agg(format('t.%I is not null', ta.attname), ' and ') from unnest(c.conkey) k(a)
         join pg_attribute ta on ta.attrelid = c.conrelid and ta.attnum = k.a))), '[]')
  from pg_constraint c where c.contype = 'f' and c.connamespace = 'public'::regnamespace"""


def restore_cron(folder: Path, db: Database) -> tuple[list[str], list[str]]:
    """예약 목록을 꺼진 상태로 넣어 보고, 예약이 부르는 함수가 되살아났는지 본다."""
    path = folder / CRON_MEMBER
    if not path.exists():
        return ["- DB 예약: 이 백업에는 목록이 없습니다"], []
    jobs = json.loads(path.read_text(encoding="utf-8"))
    sql = folder / "cron.sql"
    sql.write_text(CRON_STUB + dbc.restore_sql(jobs), encoding="utf-8")
    if errors := db.load(sql):
        return [], ["DB 예약을 넣지 못함: " + ", ".join(sorted({c for _, c in errors}))]
    bad = []
    got = db.json("select coalesce(json_agg(json_build_array(jobname, schedule, command, database, active) order by jobid), '[]') from cron.job")
    if not jobs or got != [[j["jobname"], j["schedule"], j["command"], j["database"], False] for j in jobs]:
        bad.append(f"DB 예약: 백업 {len(jobs)}개와 되살린 {len(got)}개가 다릅니다")
    known = {tuple(f) for f in db.json("select json_agg(distinct array[n.nspname::text, p.proname::text]) from pg_proc p "
                                       "join pg_namespace n on n.oid = p.pronamespace where n.nspname in ('public', 'private')")}
    bad += [f"DB 예약 {j['jobid']}: 부르는 함수가 되살아나지 않음" for j in jobs if set(_CALL.findall(j["command"])) - known]
    return [f"- DB 예약 {len(got)}개를 꺼진 상태로 넣어 백업과 대조(원래 켜져 있던 것 {sum(j['active'] is True for j in jobs)}개)"], bad


def restore(folder: Path, db: Database, live: dict | None, live_tolerance: float, min_tables: int = 20) -> tuple[list[str], list[str]]:
    """(보고 줄, 불합격 사유)."""
    lines, bad = [], []
    schema_text = (folder / "schema.sql").read_text(encoding="utf-8")
    hide = dbv.member_tables(schema_text)   # 대조는 하되 행 수를 내보내지 않는 회원 표
    counts = json.loads((folder / "counts.json").read_text(encoding="utf-8"))
    approx = set(counts.pop(dbv.APPROX_KEY, []))
    with open(folder / "data.sql", encoding="utf-8", newline="\n") as fh:
        dumped = dbv.copy_row_counts(fh)
        fh.seek(0)
        private_dumped = private_row_counts(fh)

    # 1. 파일 자체: 백업 때 센 운영 행 수와 덤프 안 행 수
    ok, _, problems = dbv.compare(counts, dict(dumped), min_ratio=0.99, require=["findings", "raw_signals"],
                                  min_tables=min_tables, approx=approx, hide=hide)
    bad += [f"덤프 파일: {p}" for p in problems]
    dumped.pop("__truncated__", None)

    # 2. 되살리기
    prelude = folder / "prelude.sql"
    prelude.write_text(PRELUDE, encoding="utf-8")
    if db.load(prelude):
        raise DrillError("임시 데이터베이스 준비 실패")
    started = time.monotonic()
    schema_errors = db.load(folder / "schema.sql")
    schema_s, mark = time.monotonic() - started, time.monotonic()
    data_errors = db.load(folder / "data.sql")
    db.json("analyze")
    data_s = time.monotonic() - mark
    schema_lines = schema_text.splitlines()
    for number, code in schema_errors[:30]:
        bad.append(f"스키마 오류 {code}: `{schema_statement(schema_lines, number)}`")
    if len(schema_errors) > 30:
        bad.append(f"스키마 오류 {len(schema_errors) - 30}건 더 있음")
    if any(ident("private") + "." in schema_statement(schema_lines, n) or code == "3F000" for n, code in schema_errors):
        bad.append("private 스키마가 백업에 없습니다 — 회원 표의 권한과 방아쇠가 되살아나지 않습니다")
    if data_errors:
        bad.append("자료 적재 오류: " + ", ".join(f"{c} {n}건" for c, n in sorted(Counter(c for _, c in data_errors).items())))
    lines += [f"- 스키마 {schema_s:.0f}초 · 자료와 색인 {data_s:.0f}초"]

    # 3. 표마다 행 수: 덤프 파일 = 되살린 DB(정확히)
    tables = dbv.tables_from_schema(schema_text)
    existing = set(db.json("select coalesce(json_agg(relname), '[]') from pg_class where relnamespace = 'public'::regnamespace and relkind in ('r','p')"))
    missing = [t for t in tables if t not in existing]
    bad += [f"{t}: 표가 되살아나지 않음" for t in missing]
    restored = {}
    for name in tables:
        if name in existing:
            restored[name] = db.json(f"select count(*) from public.{ident(name)}")
            if restored[name] != dumped.get(name, 0):
                bad.append(f"{name}: 덤프와 되살린 표의 행 수가 다름(행 수 가림)" if name in hide else
                           f"{name}: 덤프 {dumped.get(name, 0)}행인데 되살린 표 {restored[name]}행")
    lines.append(f"- 표 {len(restored)}/{len(tables)}개 · 행 {sum(n for t, n in restored.items() if t not in hide):,}개를 덤프와 하나씩 대조(회원 표 "
                 f"{len(hide & restored.keys())}개도 대조했고 그 행 수는 뺐습니다)")

    # private: 권한 함수와 방아쇠가 여기 있다. 백업 파일에 있는 만큼 되살아났는지 센다.
    functions = len(_PRIVATE_FUNCTION.findall(schema_text))
    private_tables = _PRIVATE_TABLE.findall(schema_text)
    got = db.json("select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'private'")
    if not functions or got != functions:
        bad.append(f"private 함수 {got}개(백업 스키마 {functions}개)")
    private_rows = 0
    for name in private_tables:
        try:
            n = db.json(f"select count(*) from private.{ident(name)}")
        except DrillError as e:
            bad.append(f"private.{name}: 읽지 못함({e})")
            continue
        private_rows += n
        if n != private_dumped.get(name):
            bad.append(f"private.{name}: 덤프 {private_dumped.get(name)}행인데 되살린 표 {n}행")
    lines.append(f"- private 스키마: 함수 {got}개 · 표 {len(private_tables)}개 · 행 {private_rows:,}개")

    cron_lines, cron_bad = restore_cron(folder, db)
    lines += cron_lines
    bad += cron_bad

    # 4. 표 사이 연결. 자료 적재 중에는 외래키 검사가 꺼지므로(session_replication_role) 여기서 센다.
    unlinked = False
    for fk in db.json(FK_SQL):
        n = db.json(f"select count(*) from {fk['table']} t where {fk['filled']} and not exists (select 1 from {fk['ref']} r where {fk['on']})")
        if fk["auth"]:
            unlinked = unlinked or n > 0
        elif n:
            hidden_fk = fk["table"].split(".")[-1].strip('"') in hide
            bad.append(f"{fk['name']}: 가리키는 행이 없는 행 {'있음(행 수 가림)' if hidden_fk else f'{n}개'}")
    lines.append("- 로그인 계정은 이 백업에 없습니다" + (" — 회원 표의 행은 있지만 계정과 이어지지 않습니다(Supabase 일일 백업에서만 되살아남)" if unlinked else ""))

    # 5. 권한: 로그인하지 않은 사람에게 회원 표가 보이지 않아야 한다
    for name in MEMBER_TABLES:
        if name not in existing:
            continue
        try:
            seen = db.json(f"select count(*) from public.{ident(name)}", role="anon")
        except DrillError as e:
            seen = 0 if str(e) == "42501" else None
        if seen != 0:
            bad.append(f"{name}: 로그인하지 않은 사람에게 막혀 있음을 확인하지 못했습니다")
    rls_want = len(re.findall(r'^ALTER TABLE (?:ONLY )?"?public"?\.\S+ ENABLE ROW LEVEL SECURITY', schema_text, re.M))
    rls_got = db.json("select count(*) from pg_class where relnamespace = 'public'::regnamespace and relrowsecurity")
    if rls_got != rls_want or not rls_want:
        bad.append(f"행 단위 권한이 켜진 표 {rls_got}개(백업 스키마 {rls_want}개)")

    # 6. 핵심 화면 조회(로그인하지 않은 방문자 권한으로)
    numbers = {}
    for name, call, path in SCREENS:
        try:
            numbers[name] = number_of(db.json(f"select to_json({call})", role="anon"), path)
        except DrillError as e:
            bad.append(f"화면 조회 {name}: 실패({e})")
            continue
        if not numbers[name]:
            bad.append(f"화면 조회 {name}: 빈 결과")
    if "findings" in existing:
        states = db.json("select coalesce(json_agg(json_build_array(k, n) order by n desc, k), '[]') from (select case when "
                         f"{FINDINGS_SHOWN} then '' when scope_status <> 'ok' then scope_status else 'rejected' end k, count(*) n "
                         "from public.findings group by 1) s")
        shown = next((n for k, n in states if not k), 0)
        hidden = [(k, n) for k, n in states if k]
        lines.append(f"- 지적 {sum(n for _, n in states):,}건 = 화면에 나오는 {shown:,} + 숨긴 {sum(n for _, n in hidden):,}"
                     + (f"({', '.join(f'{k} {n:,}' for k, n in hidden)})" if hidden else ""))
        # 계산 함수는 표를 그 자리에서 세므로 한 건도 다르면 안 된다.
        try:
            computed = number_of(db.json("select public.findings_stats_compute()"), ("totals", "findings"))
        except DrillError as e:
            computed = None
            bad.append(f"findings_stats_compute: 실패({e})")
        else:
            if computed != shown:
                bad.append(f"findings_stats_compute: {computed}인데 표에서 직접 세면 {shown}")
        # 화면 조회 둘은 저장해 둔 값(085·086)을 돌려줄 수 있어 몇 시간 늦은 만큼만 봐준다.
        for name in ("findings_search", "findings_stats"):
            if numbers.get(name) and not close(numbers[name], shown, SELF_TOLERANCE):
                bad.append(f"화면 조회 {name}: {numbers[name]}인데 표에서 직접 세면 {shown}")
    for name, value in numbers.items():
        if live is None:
            continue
        if name not in live or not value:
            bad.append(f"화면 조회 {name}: 운영 값과 대조하지 못함")
        elif not close(value, live[name], live_tolerance):
            bad.append(f"화면 조회 {name}: 되살린 값 {value}, 운영 {live[name]}")
    lines += [f"- {n}: 되살린 값 {v}" + (f" · 운영 {live.get(n)}" if live is not None else "") for n, v in numbers.items()]
    return lines, bad


def fetch_live(url: str, key: str) -> dict:
    out = {}
    for name, _, path in SCREENS:
        req = urllib.request.Request(f"{url.rstrip('/')}/rest/v1/rpc/{name}", data=b"{}", method="POST",
                                     headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                value = number_of(json.load(r), path)
        except (OSError, ValueError) as e:
            raise DrillError(f"운영 공개 조회 {name} 실패({type(e).__name__})") from None
        if not value:
            raise DrillError(f"운영 공개 조회 {name} 가 비었습니다")
        out[name] = value
    return out


def provider_status(payload: dict, now: dt.datetime) -> tuple[str, bool]:
    done = [dt.datetime.fromisoformat(b["inserted_at"].replace("Z", "+00:00"))
            for b in payload.get("backups") or [] if b.get("status") == "COMPLETED" and b.get("inserted_at")]
    done = [d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc) for d in done]
    if not done:
        return "- Supabase 자체 백업: 끝난 백업이 없습니다", False
    age = (now - max(done)).total_seconds() / 3600
    return (f"- Supabase 자체 백업: {len(done)}개 · 가장 최근 {max(done):%Y-%m-%d %H:%M} UTC({age:.0f}시간 전) · "
            f"가장 오래된 것 {min(done):%Y-%m-%d} UTC"), 0 <= age <= PROVIDER_MAX_AGE_H


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("unpack")
    p.add_argument("--enc", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p = sub.add_parser("live")
    p.add_argument("--out", required=True, type=Path)
    p = sub.add_parser("restore")
    p.add_argument("--dir", required=True, type=Path)
    p.add_argument("--container", required=True)
    p.add_argument("--live", type=Path)
    p.add_argument("--live-tolerance", type=float, default=0.05)
    p.add_argument("--min-tables", type=int, default=20)
    sub.add_parser("provider-backups")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "unpack":
            unpack(a.enc, a.out, os.environ.get("DB_BACKUP_GPG_PRIVATE_KEY", ""), os.environ.get("DB_BACKUP_GPG_PASSPHRASE", ""),
                   os.environ.get("DRILL_EXPECTED_FPR") or EXPECTED_FPR)
            print("백업을 풀었습니다")
        elif a.cmd == "live":
            a.out.write_text(json.dumps(fetch_live(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"])), encoding="utf-8")
            print("운영 공개 조회 개수를 적었습니다")
        elif a.cmd == "restore":
            live = json.loads(a.live.read_text(encoding="utf-8")) if a.live else None
            lines, bad = restore(a.dir, Database(a.container), live, a.live_tolerance, a.min_tables)
            print(f"### 되살리기 연습: {'불합격' if bad else '합격'}\n")
            print("\n".join(lines))
            if bad:
                print("\n불합격 사유:\n" + "\n".join(f"- {b}" for b in bad))
            return 1 if bad else 0
        else:
            req = urllib.request.Request(
                f"https://api.supabase.com/v1/projects/{os.environ['SUPABASE_PROJECT_REF']}/database/backups",
                headers={"Authorization": f"Bearer {os.environ['SUPABASE_ACCESS_TOKEN']}", "User-Agent": "grm-restore-drill"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    line, ok = provider_status(json.load(r), dt.datetime.now(dt.timezone.utc))
            except (OSError, ValueError, KeyError, AttributeError) as e:
                raise DrillError(f"Supabase 자체 백업 목록을 읽지 못했습니다({type(e).__name__})") from None
            print(line)
            return 0 if ok else 1
    except DrillError as e:
        print(f"::error::{e}")
        return 1
    except Exception as e:  # noqa: BLE001 — 예상 밖 오류의 원문에는 자료가 실릴 수 있다
        print(f"::error::예상 밖 오류({type(e).__name__}) — 원문은 싣지 않습니다")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
