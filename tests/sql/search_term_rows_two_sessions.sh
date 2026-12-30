#!/usr/bin/env bash
# 231 search_term_rows — 접속 둘이 겹칠 때: 검색이 다른 거래를 기다리지 않는지, 낡은 답이 저장되지 않는지.
# 격리 PostgreSQL 에서만 돈다(운영 DB 에 닿지 않는다). 모두 돌린 뒤 실패를 모아 알린다.
# 쓰는 법: tests/sql/search_term_rows_two_sessions.sh <빈 데이터베이스 이름>
set -u
DB="$1"
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
q() { sudo -u postgres psql -X -At -q -v ON_ERROR_STOP=1 -d "$DB" -c "$1"; }
fails=0
ok() { if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "FAIL  $1 — 기대 $3, 실제 $2"; fails=$((fails + 1)); fi; }
# 걸린 시간(ms)은 MS 에, 답은 OUT 에.
# 시계가 맞춰지며 뒤로 가는 일이 있어, 켜진 뒤 흐른 시간(/proc/uptime)으로 잰다.
now() { awk '{ printf "%d", $1 * 1000 }' /proc/uptime; }
timed() { local a; a=$(now); OUT=$(q "$1"); MS=$(($(now) - a)); }
# 준비하는 문장 — 실패하면 그 뒤의 시험이 헛것이 되므로 실패로 센다.
run() { q "$1" > /dev/null || { echo "FAIL  준비: $1"; fails=$((fails + 1)); }; }
quick() { if [ "$MS" -lt 2000 ]; then echo "ok    $1 (${MS}ms)"; else echo "FAIL  $1 — ${MS}ms 걸렸다"; fails=$((fails + 1)); fi; }
S="select public.search_term_rows('[{\"ko\":\"장갑\"}]')->>'n'"
add() { echo "insert into public.findings(finding_id, finding_text_ko, published_date) values ('$1', '장갑이 찢어졌다', '2026-01-01')"; }

sudo -u postgres psql -X -q -v ON_ERROR_STOP=1 -d "$DB" <<'SQL' || exit 1
do $$ declare r text; begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if not exists (select 1 from pg_roles where rolname = r) then execute format('create role %I', r); end if;
  end loop;
end $$;
create table public.findings (
  finding_id text primary key, source text default 's', document_type text default 'warning-letter', agency text default 'FDA',
  published_date text, firm_name text default '', firm_key text default '', finding_text text default '', finding_text_ko text default '',
  evidence_url text default '', document_id text default '', scope_status text default 'ok', review_status text default 'auto',
  finding_language text default 'EN', original_is_english boolean default true);
create table public.finding_clause (finding_id text, citation_key text, citation_paragraph text default '', confidence numeric default 1);
create table public.finding_term (finding_id text, term_id text, surface text, confidence numeric);
create table public.t_delay (s numeric);
insert into public.t_delay values (0);
SQL
# 계산이 오래 걸리는 때를 만들려고, 시험에서만 계산 조회에 쉬는 시간을 끼운다(조회가 자료를 본 시점은 쉬기 전이다).
sed "s/where f\.scope_status = 'ok'/where (select pg_sleep(s) from public.t_delay) is not null and f.scope_status = 'ok'/" \
  "$HERE/web/migrations/231_search_term_rows.sql" | sudo -u postgres psql -X -q -v ON_ERROR_STOP=1 -d "$DB" || exit 1
ok "시험용 쉬는 시간이 들어갔다" "$(q "select count(*) from pg_proc where proname = 'search_term_rows' and prosrc like '%t_delay%'")" 1
run "$(add a1)"

echo "== 저장한 답을 쓴다"
ok "처음 답" "$(q "$S")" 1
run "update public.t_delay set s = 3"
timed "$S"; ok "두 번째 답" "$OUT" 1; quick "두 번째는 다시 계산하지 않는다"
run "update public.t_delay set s = 0"

echo "== ① 자료를 고치는 거래가 길 때 검색이 기다리지 않는다"
run "update public.search_term_cache set refreshed_at = now() - interval '7 hours'"   # 때가 지난 답 → 다시 계산해 저장하려 한다
q "begin; $(add a2); select pg_sleep(6); commit" > /dev/null & W=$!
sleep 1.5
timed "$S"; ok "거래가 끝나기 전의 답" "$OUT" 1; quick "같은 말 검색"
timed "$(add b1)"; quick "다른 거래도 자료를 넣을 수 있다"
wait $W
ok "거래가 끝난 뒤의 답" "$(q "$S")" 3

echo "== ① 저장 줄이 200개를 넘어 지울 때"
run "insert into public.search_term_cache(key, version, payload, refreshed_at) select 'x' || g, 'x', '{}', now() - interval '1 day' from generate_series(1, 210) g"
q "begin; $(add a3); select pg_sleep(6); commit" > /dev/null & W=$!
sleep 1.5
timed "${S/장갑/찢}"; ok "새로운 말의 답" "$OUT" 3; quick "새로운 말 검색"
ok "저장은 200개까지" "$(q "select count(*) from public.search_term_cache")" 200
wait $W

echo "== ① 저장 표가 통째로 잠겨도 답은 나온다"
q "begin; lock table public.search_term_cache in share mode; select pg_sleep(6); commit" > /dev/null & W=$!
sleep 1.5
timed "${S/장갑/장갑이}"; ok "저장 못 한 답" "$OUT" 4; quick "저장을 못 하면 답만 준다"
wait $W

echo "== ② 계산하는 사이에 자료가 바뀌면 낡은 답이 남지 않는다"
run "$(add a4)"                       # 앞 답을 비운다
run "update public.t_delay set s = 4"
q "$S" > /tmp/during.$$ & R=$!
sleep 1.5
run "$(add a5)"
wait $R
ok "계산하던 검색의 답(바뀌기 전)" "$(cat /tmp/during.$$)" 5
run "update public.t_delay set s = 0"
ok "그다음 검색의 답" "$(q "$S")" 6
run "insert into public.finding_clause(finding_id, citation_key) values ('a1', 'X 1')"
ok "조항 연결이 바뀐 뒤" "$(q "select public.search_term_rows('[{\"k\":[\"X 1\"]}]')->>'n'")" 1
run "delete from public.finding_clause"
ok "조항 연결을 지운 뒤" "$(q "select public.search_term_rows('[{\"k\":[\"X 1\"]}]')->>'n'")" 0

echo "== 자료 판 줄을 치워도 옛 답이 되살아나지 않는다"
run "insert into public.search_data_change(xid, at) values ('1', now() - interval '2 days')"
run "insert into public.search_term_cache(key, version, payload) select key || 'old', version, payload from public.search_term_cache limit 1"
run "${S/장갑/어졌다}"
ok "하루 지난 줄은 치운다" "$(q "select count(*) from public.search_data_change where at < now() - interval '1 day'")" 0
ok "치운 거래도 줄을 남긴다" "$(q "select count(*) > 0 from public.search_data_change")" t
run "begin; $(add z1); $(add z2); commit"
ok "한 거래는 한 줄" "$(q "select max(n) from (select count(*) n from public.search_data_change group by xid, at) x")" 1
ok "비운 뒤의 답" "$(q "begin; truncate public.findings; $(add a1); commit; $S")" 1
run "$(add a2); $(add a3); $(add a4); $(add a5); $(add b1)"

echo "== 자료를 고치던 거래 안에서 찾아도 낡은 답을 저장하지 않는다"
run "begin; $(add c1); $S; $(add c2); commit"
ok "그 거래 뒤의 답" "$(q "$S")" 8
run "delete from public.findings where finding_id in ('c1', 'c2')"

echo "== 읽기 전용 거래·방문자 권한"
ok "읽기 전용 거래에서도 답한다" "$(q "begin read only; ${S/장갑/찢어}; commit")" 6
ok "방문자가 부를 수 있다" "$(q "set role anon; $S")" 6
ok "방문자는 저장 표를 못 읽는다" "$(q "select has_table_privilege('anon', 'public.search_term_cache', 'select')")" f

echo "실패 $fails"
test "$fails" = 0
