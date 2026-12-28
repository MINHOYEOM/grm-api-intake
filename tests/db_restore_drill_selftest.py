#!/usr/bin/env python3
"""되살리기 연습 도구를 진짜 임시 Postgres 에서 돌리고, 일부러 깨뜨려 잡는지 본다. 비밀값·운영 DB 없음(지어낸 자료).

grm-db-restore-drill-check.yml 이 부른다(docker·gpg 필요, 이름이 test_ 로 시작하지 않아 전체 시험에는 안 들어간다).
모든 경우에 출력 어디에도 지어낸 회원 자료(CANARY)와 열쇠가 나오지 않는지 함께 본다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import db_restore_drill as drill  # noqa: E402

IMAGE = os.environ["IMAGE"]
NAME = "grm-restore-drill-selftest"
CANARY = "canary-member@example.invalid"
U1, U2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"

SCHEMA = '''SET statement_timeout = 0;
SET check_function_bodies = false;
CREATE SCHEMA IF NOT EXISTS "private";
ALTER SCHEMA "private" OWNER TO "postgres";
CREATE OR REPLACE FUNCTION "private"."is_admin"() RETURNS boolean
    LANGUAGE "sql" STABLE SECURITY DEFINER
    AS $$ select exists (select 1 from public.admin_user where user_id = auth.uid()) $$;
CREATE OR REPLACE FUNCTION "private"."cap"() RETURNS "trigger"
    LANGUAGE "plpgsql"
    AS $$ begin return new; end $$;
CREATE OR REPLACE FUNCTION "public"."findings_search"() RETURNS "jsonb"
    LANGUAGE "sql" STABLE
    AS $$ select jsonb_build_object('totals', jsonb_build_object('findings', (select count(*) from public.findings))) $$;
CREATE OR REPLACE FUNCTION "public"."findings_stats_compute"() RETURNS "jsonb"
    LANGUAGE "sql" STABLE SECURITY DEFINER
    AS $$ select jsonb_build_object('totals', jsonb_build_object('findings', (select count(*) from public.findings where scope_status = 'ok' and review_status <> 'rejected'))) $$;
CREATE OR REPLACE FUNCTION "public"."findings_stats"() RETURNS "jsonb"
    LANGUAGE "sql" STABLE SECURITY DEFINER
    AS $$ select public.findings_stats_compute() $$;
CREATE TABLE IF NOT EXISTS "private"."measure" (
    "id" integer
);
CREATE OR REPLACE FUNCTION "public"."fda_inspection_stats"() RETURNS "jsonb"
    LANGUAGE "sql" STABLE
    AS $$ select '{"totals": {"inspections": 7}}'::jsonb $$;
CREATE OR REPLACE FUNCTION "public"."mfds_inspector_index"() RETURNS "jsonb"
    LANGUAGE "sql" STABLE
    AS $$ select '[1, 2]'::jsonb $$;
CREATE TABLE IF NOT EXISTS "public"."raw_signals" (
    "id" "text" NOT NULL,
    "body" "text"
);
CREATE TABLE IF NOT EXISTS "public"."findings" (
    "id" "text" NOT NULL,
    "raw_id" "text",
    "scope_status" "text",
    "review_status" "text",
    "v" "extensions"."vector"(2)
);
CREATE TABLE IF NOT EXISTS "public"."admin_user" (
    "user_id" "uuid" NOT NULL
);
CREATE TABLE IF NOT EXISTS "public"."firm_watchlist" (
    "user_id" "uuid" NOT NULL,
    "note" "text"
);
ALTER TABLE ONLY "public"."raw_signals"
    ADD CONSTRAINT "raw_signals_pkey" PRIMARY KEY ("id");
ALTER TABLE ONLY "public"."findings"
    ADD CONSTRAINT "findings_pkey" PRIMARY KEY ("id");
ALTER TABLE ONLY "public"."firm_watchlist"
    ADD CONSTRAINT "firm_watchlist_pkey" PRIMARY KEY ("user_id");
CREATE INDEX "findings_v" ON "public"."findings" USING "hnsw" ("v" "extensions"."vector_cosine_ops");
CREATE OR REPLACE TRIGGER "cap" BEFORE INSERT ON "public"."firm_watchlist" FOR EACH ROW EXECUTE FUNCTION "private"."cap"();
ALTER TABLE ONLY "public"."findings"
    ADD CONSTRAINT "findings_raw_fkey" FOREIGN KEY ("raw_id") REFERENCES "public"."raw_signals"("id");
ALTER TABLE ONLY "public"."firm_watchlist"
    ADD CONSTRAINT "firm_watchlist_user_fkey" FOREIGN KEY ("user_id") REFERENCES "auth"."users"("id");
ALTER TABLE "public"."raw_signals" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."findings" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."admin_user" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "public"."firm_watchlist" ENABLE ROW LEVEL SECURITY;
CREATE POLICY "read" ON "public"."findings" FOR SELECT USING (("scope_status" = 'ok') AND ("review_status" <> 'rejected'));
CREATE POLICY "own" ON "public"."firm_watchlist" FOR SELECT USING (("auth"."uid"() = "user_id"));
CREATE POLICY "admins" ON "public"."admin_user" FOR SELECT USING ("private"."is_admin"());
GRANT USAGE ON SCHEMA "public" TO "anon";
GRANT SELECT ON ALL TABLES IN SCHEMA "public" TO "anon";
GRANT USAGE ON SCHEMA "private" TO "anon";
'''
ROWS = 200          # 지적 표의 행
HIDDEN = 40         # 그 가운데 일부러 숨긴 행
SHOWN = ROWS - HIDDEN


def data(findings=ROWS, measure=3, hidden=HIDDEN, members=((U1, CANARY), (U2, "두 번째 " + CANARY))) -> str:
    out = ["SET session_replication_role = replica;", 'COPY "public"."raw_signals" ("id", "body") FROM stdin;']
    out += [f"r{i}\t원문 {i}\\n둘째 줄" for i in range(ROWS)] + ["\\.", ""]
    out += ['COPY "public"."findings" ("id", "raw_id", "scope_status", "review_status", "v") FROM stdin;']
    state = lambda i: "ok\taccepted" if i >= hidden else ("non_pharma\taccepted" if i % 2 else "ok\trejected")  # noqa: E731
    out += [f"f{i}\tr{i}\t{state(i)}\t[1,{i}]" for i in range(findings)] + ["\\.", ""]
    out += ['COPY "public"."admin_user" ("user_id") FROM stdin;', U1, "\\.", ""]
    out += ['COPY "public"."firm_watchlist" ("user_id", "note") FROM stdin;']
    out += [f"{u}\t{n}" for u, n in members] + ["\\.", ""]
    out += ['COPY "private"."measure" ("id") FROM stdin;'] + [str(i) for i in range(measure)] + ["\\.", "", "RESET ALL;", ""]
    return "\n".join(out)


COUNTS = {"raw_signals": ROWS, "findings": ROWS, "admin_user": 1, "firm_watchlist": 2}
LIVE = {"findings_search": SHOWN, "findings_stats": SHOWN, "fda_inspection_stats": 7, "mfds_inspector_index": 2}


CRON = [{"jobid": 1, "jobname": "stats", "schedule": "55 14 * * *", "command": "set statement_timeout = '20s'; select public.findings_stats()",
         "database": "postgres", "username": "postgres", "active": True},
        {"jobid": 7, "jobname": "o'clock", "schedule": "1,31 * * * *", "command": "select private.is_admin(), E'a\\\\b'",
         "database": "postgres", "username": "postgres", "active": False}]


def swap(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, (text.count(old), old)
    return text.replace(old, new)


def drop_private(s: str) -> str:
    start, end = s.index('CREATE SCHEMA IF NOT EXISTS "private"'), s.index('CREATE OR REPLACE FUNCTION "public"."findings_search"')
    return s[:start] + s[end:].replace('GRANT USAGE ON SCHEMA "private" TO "anon";\n', "")


# 이름 -> (스키마, 자료, 개수, 운영 값, 불합격 사유에 있어야 할 말). 말이 None 이면 합격이어야 한다.
CASES = {
    "성한 백업": (SCHEMA, data(), COUNTS, LIVE, None),
    "private 스키마 빠짐(지금까지의 백업)": (drop_private(SCHEMA), data(), COUNTS, LIVE, "private 스키마가 백업에 없습니다"),
    "자료 파일이 중간에 잘림": (SCHEMA, data()[:-120], COUNTS, LIVE, "덤프 절단"),
    "운영보다 행이 크게 모자람": (SCHEMA, data(findings=150), COUNTS, LIVE, "findings: 덤프 150"),
    "지적 표가 빔": (SCHEMA, data(findings=0), COUNTS, LIVE, "덤프 0행"),
    "같은 회원 행이 두 번(중복 열쇠)": (SCHEMA, data(members=((U1, CANARY), (U1, CANARY))), COUNTS, LIVE, "자료 적재 오류: 23505"),
    "회원 표의 행이 덤프에서 빠짐": (SCHEMA, data(members=()), COUNTS, LIVE, "firm_watchlist: 라이브에는 행이 있는데 덤프 0행"),
    "회원 자료의 형식이 틀림": (SCHEMA, data(members=((CANARY, CANARY), (U2, "x"))), COUNTS, LIVE, "자료 적재 오류: 22P02"),
    "가리키는 원문이 없음": (SCHEMA, swap(data(), "f5\tr5\t", "f5\tr99999\t"), COUNTS, LIVE, "findings_raw_fkey: 가리키는 행이 없는 행 1개"),
    "표 만들기가 빠짐": (swap(SCHEMA, 'CREATE TABLE IF NOT EXISTS "public"."findings" (', 'CREATE TABLE IF NOT EXISTS "public"."findings" (oops'), data(), COUNTS, LIVE,
                  "findings: 표가 되살아나지 않음"),
    "회원 표의 행 단위 권한이 꺼짐": (swap(SCHEMA, 'ALTER TABLE "public"."firm_watchlist" ENABLE ROW LEVEL SECURITY;\n', ""), data(), COUNTS, LIVE,
                         "firm_watchlist: 로그인하지 않은 사람에게"),
    "회원 표가 모두에게 열림": (swap(SCHEMA, 'USING (("auth"."uid"() = "user_id"))', "USING (true)"), data(), COUNTS, LIVE,
                      "firm_watchlist: 로그인하지 않은 사람에게"),
    "색인을 못 만듦": (swap(SCHEMA, '"extensions"."vector_cosine_ops"', '"extensions"."none_ops"'), data(), COUNTS, LIVE, "스키마 오류 42704"),
    "검색 함수가 틀린 수를 냄": (swap(SCHEMA, "'findings', (select count(*) from public.findings))) $$;\nCREATE OR REPLACE FUNCTION \"public\".\"findings_stats_compute\"",
                            "'findings', 120)) $$;\nCREATE OR REPLACE FUNCTION \"public\".\"findings_stats_compute\""), data(), COUNTS, LIVE, "findings_search: 120인데 표에서 직접 세면 160"),
    "통계 함수가 숨긴 지적까지 셈": (swap(SCHEMA, " where scope_status = 'ok' and review_status <> 'rejected')))", ")))"), data(), COUNTS, dict(LIVE, findings_stats=ROWS),
                        "findings_stats: 200인데 표에서 직접 세면 160"),
    "통계 함수가 반려 하나를 더 셈(1% 안쪽)": (swap(SCHEMA, "review_status <> 'rejected')))", "(review_status <> 'rejected' or id = 'f0'))))"), data(), COUNTS, LIVE,
                               "findings_stats_compute: 161인데 표에서 직접 세면 160"),
    "숨긴 지적이 화면에 나옴": (swap(SCHEMA, """USING (("scope_status" = 'ok') AND ("review_status" <> 'rejected'))""", "USING (true)"), data(), COUNTS, LIVE,
                      "findings_search: 200인데 표에서 직접 세면 160"),
    "통계 함수가 없음": (SCHEMA.replace('FUNCTION "public"."findings_stats_compute"', 'FUNCTION "public"."findings_stats_other"'), data(), COUNTS, LIVE, "findings_stats_compute: 실패(42883)"),
    "private 표의 자료가 빠짐": (SCHEMA, data().replace('COPY "private"."measure" ("id") FROM stdin;\n0\n1\n2\n\\.\n', ""), COUNTS, LIVE, "private.measure: 덤프 None행인데 되살린 표 0행"),
    "검색 함수가 없음": (SCHEMA.replace('"public"."findings_search"', '"public"."findings_search_old"'), data(), COUNTS, LIVE, "화면 조회 findings_search: 실패(42883)"),
    "화면 함수가 빈 값을 냄": (swap(SCHEMA, "'[1, 2]'", "'[]'"), data(), COUNTS, LIVE, "mfds_inspector_index: 빈 결과"),
    "운영 화면과 수가 크게 다름": (SCHEMA, data(), COUNTS, dict(LIVE, findings_search=400), "되살린 값 160, 운영 400"),
    "운영 화면 값을 못 읽음": (SCHEMA, data(), COUNTS, {k: v for k, v in LIVE.items() if k != "findings_stats"}, "findings_stats: 운영 값과 대조하지 못함"),
}


# 이름 -> (예약 목록, 불합격 사유에 있어야 할 말)
CRON_CASES = {
    "예약이 부르는 함수가 없음": ([CRON[0], dict(CRON[1], command="select public.gone()")], "DB 예약 7: 부르는 함수가 되살아나지 않음"),
    "예약 목록이 빔": ([], "DB 예약: 백업 0개와"),
}


def start_database() -> None:
    subprocess.run(["docker", "rm", "-f", "-v", NAME], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--name", NAME, "--network", "none", "--log-driver", "none",
                    "-e", "POSTGRES_HOST_AUTH_METHOD=trust", IMAGE], check=True, capture_output=True)
    for _ in range(60):
        if not subprocess.run(["docker", "exec", NAME, "pg_isready", "-q", "-h", "127.0.0.1", "-U", "postgres"]).returncode:
            return
        time.sleep(1)
    raise SystemExit("임시 데이터베이스가 뜨지 않음")


def cli(*args: str, **env: str) -> tuple[int, str]:
    r = subprocess.run([sys.executable, "db_restore_drill.py", *args], cwd=ROOT, env={**os.environ, **env},
                       capture_output=True, text=True, encoding="utf-8")
    return r.returncode, r.stdout + r.stderr


def write(folder: Path, schema: str, rows: str, counts: dict, cron: list | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "schema.sql").write_text(schema, encoding="utf-8")
    (folder / "data.sql").write_text(rows, encoding="utf-8")
    (folder / "counts.json").write_text(json.dumps(counts), encoding="utf-8")
    (folder / "verify_report.md").write_text("x\n", encoding="utf-8")
    (folder / "cron.json").write_text(json.dumps(CRON if cron is None else cron), encoding="utf-8")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    failed = []

    def check(name: str, good: bool, out: str, extra: tuple[str, ...] = ()) -> None:
        leak = [w for w in (CANARY, "canary", U1, "PRIVATE KEY", *extra) if w in out]
        print(f"{'통과' if good and not leak else '★실패'}  {name}" + ("  (회원 자료나 열쇠가 출력에 나옴)" if leak else ""))
        if not good or leak:
            failed.append(name)
            print("    " + out.replace("\n", "\n    "))      # 지어낸 자료라 보여도 된다

    with tempfile.TemporaryDirectory(prefix="gs") as tmp:
        td = Path(tmp)
        # 암호화 백업 풀기: 이 시험에서만 쓰는 열쇠를 새로 만든다.
        home = td / "k"
        home.mkdir(mode=0o700)
        gpg = ["gpg", "--homedir", str(home), "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase", "pw-canary-1"]
        keys, fprs = [], []
        for who in ("one", "two"):
            subprocess.run([*gpg, "--quick-gen-key", f"{who}@example.invalid", "default", "default", "never"], check=True, capture_output=True)
            listing = subprocess.run([*gpg, "--with-colons", "--list-keys", f"{who}@example.invalid"], check=True, capture_output=True, text=True).stdout
            fprs.append(next(l.split(":")[9] for l in listing.splitlines() if l.startswith("fpr:")))
            keys.append(subprocess.run([*gpg, "--armor", "--export-secret-keys", fprs[-1]], check=True, capture_output=True, text=True).stdout)
        write(td / "src", SCHEMA, data(), COUNTS)

        def lock(name: str, members) -> Path:
            with tarfile.open(td / f"{name}.tar.gz", "w:gz") as tar:
                for m in members:
                    tar.add(td / "src" / m, arcname=m)
            enc = td / f"{name}.gpg"
            subprocess.run([*gpg, "--trust-model", "always", "-r", fprs[0], "-o", str(enc), "-e", str(td / f"{name}.tar.gz")], check=True, capture_output=True)
            return enc

        full = lock("full", drill.MEMBERS)
        with_cron = lock("cron", (*drill.MEMBERS, drill.CRON_MEMBER))
        broken = td / "broken.gpg"
        raw = bytearray(full.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        broken.write_bytes(raw)
        ok = {"DB_BACKUP_GPG_PRIVATE_KEY": keys[0], "DB_BACKUP_GPG_PASSPHRASE": "pw-canary-1", "DRILL_EXPECTED_FPR": fprs[0]}
        for name, enc, env, want in (
            ("암호화 백업을 푼다", with_cron, ok, None),
            ("예약 목록이 없던 때의 백업을 푼다", full, ok, None),
            ("열쇠가 없음", full, dict(ok, DB_BACKUP_GPG_PRIVATE_KEY=""), "개인키(DB_BACKUP_GPG_PRIVATE_KEY)가 없습니다"),
            ("열쇠 글자가 깨짐", full, dict(ok, DB_BACKUP_GPG_PRIVATE_KEY=keys[0][:200]), "개인키를 읽지 못했습니다"),
            ("다른 열쇠", full, dict(ok, DB_BACKUP_GPG_PRIVATE_KEY=keys[1]), "지문이 백업을 잠근 열쇠와 다릅니다"),
            ("암호가 틀림", full, dict(ok, DB_BACKUP_GPG_PASSPHRASE="no"), "백업을 풀지 못했습니다"),
            ("백업 파일이 상함", broken, ok, "백업을 풀지 못했습니다"),
            ("묶음에서 자료 파일이 빠짐", lock("part", ("schema.sql", "counts.json", "verify_report.md")), ok, "모자라거나 상했습니다"),
        ):
            out_dir = td / f"o{len(list(td.iterdir()))}"
            code, out = cli("unpack", "--enc", str(enc), "--out", str(out_dir), **env)
            good = (code == 0 and (out_dir / "data.sql").read_text(encoding="utf-8") == data()) if want is None else (code == 1 and want in out)
            good = good and not (out_dir / "backup.tar.gz").exists() and (want is not None or (out_dir / "cron.json").exists() == (enc is with_cron))
            check(name, good, out, ("pw-canary-1",))

        for i, (name, (schema, rows, counts, live, want)) in enumerate(CASES.items()):
            folder = td / f"c{i}"
            write(folder, schema, rows, counts)
            (folder / "live.json").write_text(json.dumps(live), encoding="utf-8")
            start_database()
            code, out = cli("restore", "--dir", str(folder), "--container", NAME, "--live", str(folder / "live.json"), "--min-tables", "4")
            extra = "= 화면에 나오는 160 + 숨긴 40(non_pharma 20, rejected 20)" in out and "함수 2개 · 표 1개 · 행 3개" in out and "예약 2개를 꺼진 상태로" in out
            extra = extra and "행 400개를" in out and "회원 표 2개도" in out
            check(name, (code == 0 and "연습: 합격" in out and extra) if want is None else (code == 1 and want in out), out)
        for i, (name, (cron, want)) in enumerate(CRON_CASES.items()):
            write(td / f"s{i}", SCHEMA, data(), COUNTS, cron)
            start_database()
            code, out = cli("restore", "--dir", str(td / f"s{i}"), "--container", NAME, "--min-tables", "4")
            check(name, code == 1 and want in out, out)
        (td / "c0" / "cron.json").unlink()
        start_database()
        code, out = cli("restore", "--dir", str(td / "c0"), "--container", NAME, "--min-tables", "4")
        check("예약 목록이 없던 때의 백업", code == 0 and "이 백업에는 목록이 없습니다" in out, out)
        subprocess.run(["docker", "rm", "-f", "-v", NAME], capture_output=True)
        code, out = cli("restore", "--dir", str(td / "c0"), "--container", NAME, "--min-tables", "4")
        check("데이터베이스가 없음", code == 1 and "연습: 합격" not in out, out)
    print(f"\n{'모두 통과' if not failed else '실패: ' + ', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
