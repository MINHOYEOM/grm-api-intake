\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 221~224·227 위에 230 을 얹어
--   ① mfds_signal_pub 가 findings 의 넣기·고치기·숨김·되살림·번역·지우기·원문 옮김마다 맞게 바뀌는지,
--   ② 230 의 member_firm_search 가 227 과 같은 결과를 내는지,
--   ③ 운영 크기의 자료를 만들어 둔다(첫 호출 시간은 DB 를 다시 켜고 디스크 캐시를 비운 뒤 member_signal_pub_cache_cold.sql 이 잰다).
-- 업체·제품·원문 번호는 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
create schema private;
grant usage on schema private to authenticated;
create schema auth;
grant usage on schema auth to anon, authenticated, service_role;
create table auth.users (id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
create table public.raw_signals (
  raw_signal_id text primary key, source text, source_kind text, published_date text, title text, firm_name text,
  official_url text, raw_json text, row_json text, ingested_at timestamptz not null default now());
create table public.findings (
  finding_id text primary key, raw_signal_id text, finding_text text, finding_text_ko text, finding_language text,
  scope_status text, review_status text, source text, document_type text, firm_name text, inspection_date text,
  document_id text);
-- 운영과 같은 색인(원문 번호로 찾는 길)
create unique index findings_rawsig_text_md5_uq on public.findings (raw_signal_id, md5(finding_text));
create index ops_findings_measure_idx on public.findings (source, document_type, finding_id);
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/223_mfds_signal_product.sql
\ir ../../web/migrations/224_member_signal_list.sql
\ir ../../web/migrations/227_member_signal_own_recalls.sql

-- ── 작은 자료: 허가 업체 하나, 허가 밖 업체 셋 ─────────────────────────────────────────
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, entp_no, entp_eng_name, cancel_name, content_sha) values
  ('310000001', '공개정', '공개허가제약(주)', '공개허가제약', '21', 'Gonggae Pharm', '정상', repeat('a', 64)),
  ('310000002', '공개주', '공개허가제약(주)', '공개허가제약', '21', 'Gonggae Pharm', '정상', repeat('a', 64)),
  ('310000003', '공개캡슐', '공개허가제약(주)', '공개허가제약', '21', 'Gonggae Pharm', '취하', repeat('a', 64)),
  ('310000004', '공개시럽', '공개허가제약 둘째공장', '공개허가제약', '22', null, '정상', repeat('a', 64)),
  ('310000005', '바이오정', '공개바이오(주)', '공개바이오', null, 'Gonggae Bio Co', '정상', repeat('a', 64)),
  ('310000006', '바이오주', '공개바이오(주)', '공개바이오', null, 'Gonggae Bio Co', '유효기간만료', repeat('a', 64)),
  ('310000007', '셋째정', '셋째제약(주)', '셋째제약', '31', null, '정상', repeat('a', 64)),
  ('310000008', '셋째주', '셋째제약(주)', '셋째제약', '31', null, '정상', repeat('a', 64)),
  ('310000009', '셋째산', '셋째제약(주)', '셋째제약', '31', null, '정상', repeat('a', 64)),
  ('310000010', '셋째액', '셋째제약(주)', '셋째제약', '31', null, '정상', repeat('a', 64));
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json) values
  ('pc-1', 'MFDS', 'recall-quality', '2026-11-01', '회수 1', '공개밖제약(주)', 'https://example.test/1', '{}'),
  ('pc-2', 'MFDS', 'admin-action', '2026-11-02', '처분 1', '공개밖제약(주)', 'https://example.test/2', '{}'),
  ('pc-3', 'MFDS', 'recall-quality', '2026-11-03', '회수 2', '공개밖바이오(주)', 'https://example.test/3', '{}'),
  ('pc-4', 'MFDS', 'recall-quality', '2026-11-04', '회수 3', '공개허가제약(주)', 'https://example.test/4', '{}'),
  ('pc-5', 'MFDS', 'recall-quality', '날짜없음', '회수 4', '공개밖제약(주)', 'https://example.test/5', '{}'),
  ('pc-6', 'MFDS', 'recall-quality', '2026-11-06', '회수 5', '공개밖셋제약(주)', 'https://example.test/6', '{}'),
  ('pc-fda', 'FDA', 'warning-letter', '2026-11-07', 'WL', '공개밖제약(주)', 'https://example.test/7', '{}');
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version) values
  ('pc-1', 'recall-quality', '공개밖제약(주)', '{items}', '{}', repeat('1', 64), 't'),
  ('pc-2', 'admin-action', '공개밖제약(주)', '{firm}', '{}', repeat('2', 64), 't'),
  ('pc-3', 'recall-quality', '공개밖바이오(주)', '{items}', '{}', repeat('3', 64), 't'),
  ('pc-4', 'recall-quality', '공개허가제약(주)', '{items}', '{}', repeat('4', 64), 't'),
  ('pc-5', 'recall-quality', '공개밖제약(주)', '{items}', '{}', repeat('5', 64), 't'),
  ('pc-6', 'recall-quality', '공개밖셋제약(주)', '{items}', '{}', repeat('6', 64), 't');
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status, source, document_type, firm_name) values
  ('pf-1a', 'pc-1', '이물 혼입', '이물 혼입', 'KO', 'ok', 'auto', 'MFDS', 'recall', '공개밖제약(주)'),
  ('pf-1b', 'pc-1', '표시 오류', '표시 오류', 'KO', 'ok', 'auto', 'MFDS', 'recall', '공개밖제약(주)'),
  ('pf-2', 'pc-2', 'GMP 위반', 'GMP 위반', 'KO', 'ok', 'auto', 'MFDS', 'admin-action', '공개밖제약(주)'),
  ('pf-3', 'pc-3', 'foreign matter', '', 'EN', 'ok', 'auto', 'MFDS', 'recall', '공개밖바이오(주)'),
  ('pf-4', 'pc-4', '함량 부적합', '함량 부적합', 'KO', 'ok', 'auto', 'MFDS', 'recall', '공개허가제약(주)'),
  ('pf-5', 'pc-5', '날짜 없음', '날짜 없음', 'KO', 'ok', 'auto', 'MFDS', 'recall', '공개밖제약(주)'),
  ('pf-6', 'pc-6', '숨김 대상', '숨김 대상', 'KO', 'ok', 'rejected', 'MFDS', 'recall', '공개밖셋제약(주)'),
  ('pf-fda', 'pc-fda', 'not MFDS', '번역', 'EN', 'ok', 'auto', 'FDA', 'warning-letter', '공개밖제약(주)');

-- 회수 1건의 제품(허가 목록 밖) — 허가 제품이 없는 회사를 등록한 회원에게 나와야 한다
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role, mention, firm_name) values
  ('pc-1', 1, null, 'none', 'holder', '공개밖정', '공개밖제약(주)');
-- 227·222 의 결과를 적어 둔다(230 이 같은 결과를 내야 한다)
create temp table firm_search_227 as
select q, public.member_firm_search(q, 20) as r
  from unnest(array['제약', '공개밖', '바이오', '공개허가', '없는이름', '12', '21', 'gonggae', 'gonggaebio', '셋째', '공개']) q;
create temp table permit_search_222 as
select q, l, public.mfds_permit_firm_search(q, l) as r
  from unnest(array['제약', '바이오', '공개', 'gonggae', '21', '31', '없는이름', '셋째', '공']) q, unnest(array[1, 2, 20]) l;
create temp table items_222 as
select k, n, public.mfds_permit_items_for_firm(k, n, 2, o) as r, o
  from (values ('공개허가제약', null), ('공개허가제약', '22'), ('공개바이오', ''), ('', '31'), (null, null), ('없는회사', null)) v(k, n),
       unnest(array[0, 1]) o;

\ir ../../web/migrations/230_member_signal_pub_cache.sql

create function pg_temp.pub() returns text language sql as $$
  select coalesce(string_agg(raw_signal_id || ':' || source_kind || ':' || published_date, ' ' order by raw_signal_id), '')
    from public.mfds_signal_pub $$;
create function pg_temp.expect(label text, got text, want text) returns void language plpgsql as $$
begin
  if got is distinct from want then raise exception '%: % (기대 %)', label, got, want; end if;
end $$;

-- 처음 채우기: 공개된 글 있음(pc-1·2·4), 번역 전(pc-3)·날짜 없음(pc-5)·숨김(pc-6)·FDA 는 없음
select pg_temp.expect('처음 채우기', pg_temp.pub(),
  'pc-1:recall-quality:2026-11-01 pc-2:admin-action:2026-11-02 pc-4:recall-quality:2026-11-04');

-- 결과가 227 과 같다
do $$
declare d record;
begin
  for d in select o.q, o.r as old_r, public.member_firm_search(o.q, 20) as new_r from firm_search_227 o loop
    if d.old_r is distinct from d.new_r then
      raise exception '230 회사 찾기가 227 과 다르다(%): % / %', d.q, d.old_r, d.new_r;
    end if;
  end loop;
end $$;
do $$
declare d record;
begin
  for d in select o.q, o.l, o.r as old_r, public.mfds_permit_firm_search(o.q, o.l) as new_r from permit_search_222 o loop
    if d.old_r is distinct from d.new_r then
      raise exception '230 허가 회사 찾기가 222 와 다르다(%, %): % / %', d.q, d.l, d.old_r, d.new_r;
    end if;
  end loop;
  for d in select o.k, o.n, o.o, o.r as old_r, public.mfds_permit_items_for_firm(o.k, o.n, 2, o.o) as new_r from items_222 o loop
    if d.old_r is distinct from d.new_r then
      raise exception '230 회사 제품 목록이 222 와 다르다(%, %, %): % / %', d.k, d.n, d.o, d.old_r, d.new_r;
    end if;
  end loop;
end $$;
-- 허가 제품이 없는 회사를 등록하면 빈 제품 목록이 아니라 그 회사의 회수·처분이 나온다
insert into auth.users values ('00000000-0000-0000-0000-0000000000b1');
insert into public.member_item (user_id, kind, item_key, label, mark) values
  ('00000000-0000-0000-0000-0000000000b1', 'company', '공개밖제약|-', '공개밖제약', null);
select pg_temp.expect('허가 밖 회사의 회수·처분', (
  select string_agg((i ->> 'id') || ':' || (i ->> 'kind_code'), ' ' order by i ->> 'id')
    from jsonb_array_elements(public.member_signal_list_for('00000000-0000-0000-0000-0000000000b1') -> 'items') i),
  'mfds-raw:pc-1:recall mfds-raw:pc-2:action');
-- 허가 회사 요약은 upsert 가 바뀐 회사만 다시 센다: 새 품목·취하·다른 회사로 옮김
select (public.mfds_permit_upsert(jsonb_build_array(
  jsonb_build_object('item_seq', '310000011', 'item_name', '셋째새정', 'entp_name', '셋째제약(주)', 'entp_key', '셋째제약',
                     'entp_no', '31', 'cancel_name', '정상', 'content_sha', repeat('b', 64)),
  jsonb_build_object('item_seq', '310000007', 'item_name', '셋째정', 'entp_name', '셋째제약(주)', 'entp_key', '셋째제약',
                     'entp_no', '31', 'cancel_name', '취하', 'content_sha', repeat('c', 64)),
  jsonb_build_object('item_seq', '310000005', 'item_name', '바이오정', 'entp_name', '새바이오(주)', 'entp_key', '새바이오',
                     'entp_no', '41', 'entp_eng_name', 'New Bio', 'cancel_name', '정상', 'content_sha', repeat('d', 64))),
  false, '2026-12-29'))->>'n_failed' as upsert_failed;
select pg_temp.expect('요약 갱신', (select string_agg(entp_key || ':' || active || '/' || total, ' ' order by entp_key)
  from public.mfds_permit_firm), '공개바이오:0/1 공개허가제약:3/4 새바이오:1/1 셋째제약:4/5');
select pg_temp.expect('요약 = 다시 센 값', (select count(*)::text from (
  select entp_key, active, total from public.mfds_permit_firm
  except select entp_key, count(*) filter (where cancel_name = '정상')::int, count(*)::int from public.mfds_permit_item group by 1) d), '0');
select pg_temp.expect('영문으로 찾기', (select string_agg(i ->> 'entp_key', ' ')
  from jsonb_array_elements(public.mfds_permit_firm_search('newbio', 20) -> 'items') i), '새바이오');
select pg_temp.expect('허가 회사 요약 권한', has_table_privilege('authenticated', 'public.mfds_permit_firm', 'select')::text, 'false');
select pg_temp.expect('허가 밖 업체 하나', (select string_agg(i ->> 'entp_key' || ':' || (i ->> 'recalls') || '/' || (i ->> 'actions'), ' ')
  from jsonb_array_elements(public.member_firm_search('공개밖', 20) -> 'items') i where not (i ->> 'permits')::boolean), '공개밖제약:1/1');

-- 번역이 들어오면 생긴다
update public.findings set finding_text_ko = '이물 혼입' where finding_id = 'pf-3';
select pg_temp.expect('번역 뒤', pg_temp.pub(),
  'pc-1:recall-quality:2026-11-01 pc-2:admin-action:2026-11-02 pc-3:recall-quality:2026-11-03 pc-4:recall-quality:2026-11-04');
-- 숨기면 빠지고 되살리면 돌아온다(글이 둘이면 하나만 숨겨서는 남는다)
update public.findings set review_status = 'rejected' where finding_id = 'pf-1a';
select pg_temp.expect('둘 중 하나 숨김', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-1'), '1');
update public.findings set review_status = 'rejected' where finding_id = 'pf-1b';
select pg_temp.expect('둘 다 숨김', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-1'), '0');
select pg_temp.expect('숨김 뒤 회사 찾기', (select string_agg(i ->> 'entp_key' || ':' || (i ->> 'recalls') || '/' || (i ->> 'actions'), ' ')
  from jsonb_array_elements(public.member_firm_search('공개밖', 20) -> 'items') i where not (i ->> 'permits')::boolean),
  '공개밖바이오:1/0 공개밖제약:0/1');
update public.findings set review_status = 'auto' where finding_id = 'pf-1a';
select pg_temp.expect('되살림', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-1'), '1');
-- 숨겼던 원문을 되살리면 생긴다
update public.findings set review_status = 'auto' where finding_id = 'pf-6';
select pg_temp.expect('숨김 원문 되살림', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-6'), '1');
-- 범위 밖(scope_status)으로 바뀌면 빠진다
update public.findings set scope_status = 'superseded' where finding_id = 'pf-6';
select pg_temp.expect('범위 밖', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-6'), '0');
-- 글을 다른 원문으로 옮기면 두 원문을 다 센다
update public.findings set raw_signal_id = 'pc-6', scope_status = 'ok' where finding_id = 'pf-2';
select pg_temp.expect('옮긴 뒤 옛 원문', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-2'), '0');
select pg_temp.expect('옮긴 뒤 새 원문', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-6'), '1');
-- 지우면 빠진다
delete from public.findings where raw_signal_id = 'pc-6';
select pg_temp.expect('지운 뒤', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-6'), '0');
-- 공개 여부와 상관없는 칸만 고치면 트리거가 깨지 않아도 값이 맞다
update public.findings set document_type = 'recall-x' where finding_id = 'pf-4';
select pg_temp.expect('딴 칸 고침', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-4'), '1');
-- FDA 줄은 건드리지 않는다
update public.findings set finding_text_ko = '바뀜' where finding_id = 'pf-fda';
select pg_temp.expect('FDA', (select count(*)::text from public.mfds_signal_pub where raw_signal_id = 'pc-fda'), '0');
-- 표가 다시 센 값과 같다(운영 점검 쿼리와 같은 식)
select pg_temp.expect('다시 센 값과 같다', (
  select count(*)::text from (
    (select raw_signal_id from public.mfds_signal_pub
     except
     select r.raw_signal_id from public.raw_signals r
      where r.source = 'MFDS' and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
        and exists (select 1 from public.findings f where f.raw_signal_id = r.raw_signal_id and f.source = 'MFDS'
                      and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO')))
    union all
    (select r.raw_signal_id from public.raw_signals r
      where r.source = 'MFDS' and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
        and exists (select 1 from public.findings f where f.raw_signal_id = r.raw_signal_id and f.source = 'MFDS'
                      and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
     except
     select raw_signal_id from public.mfds_signal_pub)) d), '0');
-- 클라이언트 역할은 표도 함수도 못 쓴다
select pg_temp.expect('anon 표', has_table_privilege('anon', 'public.mfds_signal_pub', 'select')::text, 'false');
select pg_temp.expect('authenticated 표', has_table_privilege('authenticated', 'public.mfds_signal_pub', 'select')::text, 'false');
select pg_temp.expect('authenticated 다시 세기', has_function_privilege('authenticated', 'public.mfds_signal_pub_refresh(text)', 'execute')::text, 'false');

-- 되돌리기 → 다시 올리기
create temp table pub_before as select * from public.mfds_signal_pub;
\ir ../../web/migrations/rollback/230_member_signal_pub_cache_down.sql
select pg_temp.expect('되돌린 뒤 표', (to_regclass('public.mfds_signal_pub') is null)::text, 'true');
select pg_temp.expect('되돌린 뒤 요약 표', (to_regclass('public.mfds_permit_firm') is null)::text, 'true');
select pg_temp.expect('되돌린 뒤 222 찾기', (jsonb_array_length(public.mfds_permit_firm_search('셋째', 20) -> 'items'))::text, '1');
select pg_temp.expect('되돌린 뒤 트리거', (select count(*)::text from pg_trigger where tgname like 'mfds_signal_pub_%'), '0');
-- 되돌린 222 본문은 다른 이름으로 남겨 첫 호출 읽기 쪽 수를 견준다(시험 DB 에서만)
alter function public.member_firm_search(text, integer) rename to member_firm_search_227;
alter function public.mfds_permit_firm_search(text, integer) rename to mfds_permit_firm_search_222;
alter function public.mfds_permit_items_for_firm(text, text, integer, integer) rename to mfds_permit_items_for_firm_222;
-- 227 본문이 고치기 전 222 찾기를 부르게(이름으로 부르므로 그대로 두면 230 찾기를 부른다)
do $$ begin
  execute replace(pg_get_functiondef('public.member_firm_search_227(text, integer)'::regprocedure),
                  'public.mfds_permit_firm_search(', 'public.mfds_permit_firm_search_222(');
end $$;
\ir ../../web/migrations/230_member_signal_pub_cache.sql
select pg_temp.expect('다시 올린 뒤 같은 줄', (select count(*)::text from (
  (select * from public.mfds_signal_pub except select * from pub_before)
  union all (select * from pub_before except select * from public.mfds_signal_pub)) d), '0');

-- ── 운영 크기 자료(12-29 운영: raw_signals 10,475줄 19MB · findings 31,970줄 49MB · 범위 1,329줄 · 허가 42,664품목) ──
-- 회수·처분 원문 1,330건 가운데 '제약' 이 든 업체 606건, 그중 허가 밖 업체 212건(운영과 같은 비율). 다른 원문과 섞어 넣어
-- 한 원문이 디스크 여기저기 흩어지게 한다. 실사 지적 1,200줄은 회원 회사 5곳 중 3곳에 이어진다.
delete from public.findings; delete from public.mfds_signal_scope; delete from public.raw_signals; delete from public.mfds_signal_pub;
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, entp_no, cancel_name, main_ingr_raw, content_sha)
select (400000000 + g)::text, '크기정' || g, '허가제약' || (g % 3000) || '(주)', '허가제약' || (g % 3000),
       (5000 + g % 3000)::text, case when g % 5 = 0 then '취하' else '정상' end, '[M000001]크기성분' || (g % 400), repeat('a', 64)
  from generate_series(1, 42024) g;
-- 큰 회사 하나(운영 최대 639품목): 회사 제품 목록·회원 목록 미리 보기를 잰다. 품목 줄은 운영처럼 넓다.
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, entp_no, cancel_name, main_ingr_raw, ingr_raw, material_raw, content_sha)
select (450000000 + g)::text, '큰정' || g, '큰제약(주)', '큰제약', '9001', case when g % 4 = 0 then '취하' else '정상' end,
       '[M000002]큰성분' || (g % 50), (select string_agg('[M' || lpad((g * 7 + i)::text, 6, '0') || ']첨가' || i, '|') from generate_series(1, 12) i),
       (select string_agg(md5(g::text || i), '') from generate_series(1, 25) i), repeat('a', 64)
  from generate_series(1, 640) g;
update public.mfds_permit_item set material_raw = (select string_agg(md5(item_seq || i), '') from generate_series(1, 25) i)
 where material_raw is null;
select public.mfds_permit_firm_refresh(array(select distinct entp_key from public.mfds_permit_item)) as firms;
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json, row_json)
select 'sz-' || g,
       case when g % 8 = 0 then 'MFDS' else 'FDA' end,
       case when g % 8 <> 0 then 'warning-letter' when g % 16 = 0 then 'admin-action' else 'recall-quality' end,
       to_char(date '2020-01-01' + (g % 2500), 'YYYY-MM-DD'), '크기 원문 ' || g,
       case when g % 8 <> 0 then 'FDA 업체' when g % 24 < 9 then '허가밖제약' || (g % 90) || '(주)'
            when g % 24 < 17 then '허가제약' || (g % 3000) || '(주)' else '기타업체' || (g % 300) || '(주)' end,
       'https://example.test/sz/' || g, (select string_agg(md5(g::text || i), '') from generate_series(1, 40) i), md5(g::text)
  from generate_series(1, 10640) g;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, firm_name, scopes, forms, input_sha, rule_version)
select r.raw_signal_id, r.source_kind, r.firm_name, case when r.source_kind = 'admin-action' then '{firm}' else '{items}' end::text[],
       '{}', repeat('a', 64), 't'
  from public.raw_signals r where r.source = 'MFDS';
-- 지적 줄: 원문마다 2~3줄(국문 공개 80%, 번역 전 15%, 숨김 5%)
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status, source, document_type, firm_name)
select 'szf-' || r.n || '-' || k, r.raw_signal_id, (select string_agg(md5(r.n::text || k || i), '') from generate_series(1, 30) i),
       case when (r.n + k) % 20 < 3 then '' else '번역 ' || r.n end,
       case when (r.n + k) % 20 < 3 then 'EN' else 'KO' end, 'ok',
       case when (r.n + k) % 20 = 19 then 'rejected' else 'auto' end, r.source,
       case when r.source = 'MFDS' then r.source_kind else 'warning-letter' end, r.firm_name
  from (select raw_signal_id, source, source_kind, firm_name, row_number() over (order by raw_signal_id) n from public.raw_signals) r,
       generate_series(1, 3) k
 where k <= 2 + (r.n % 2);
-- 실사: 원문 300건·지적 1,200줄, 제조소는 회원 회사 셋(허가제약1~3)과 그 밖
insert into public.raw_signals (raw_signal_id, source, source_kind, published_date, title, firm_name, official_url, raw_json)
select 'szi-' || g, 'MFDS', 'gmp-inspection', '2026-10-01', '크기 실사 ' || g, '허가제약' || (g % 100) || '(주)', 'https://example.test/i', '{}'
  from generate_series(1, 300) g;
insert into public.findings (finding_id, raw_signal_id, finding_text, finding_text_ko, finding_language, scope_status, review_status, source, document_type, firm_name, inspection_date, document_id)
select 'szif-' || g || '-' || k, 'szi-' || g, (select string_agg(md5(g::text || k || i), '') from generate_series(1, 30) i), '실사 지적 ' || g, 'KO', 'ok', 'auto',
       'MFDS', 'gmp-inspection', '허가제약' || (g % 100) || '(주)', '2026-09-30', 'gmpinspect-' || g
  from generate_series(1, 300) g, generate_series(1, 4) k;
-- 회원: 허가제약1~5(회사 5곳 상한)
insert into auth.users values ('00000000-0000-0000-0000-0000000000c1');
insert into public.member_item (user_id, kind, item_key, label, mark)
select '00000000-0000-0000-0000-0000000000c1', 'company', '허가제약' || g || '|' || (5000 + g), '허가제약' || g, null
  from generate_series(1, 5) g;
vacuum analyze public.raw_signals;
vacuum analyze public.findings;
vacuum analyze public.mfds_signal_scope;
vacuum analyze public.mfds_signal_pub;
vacuum analyze public.mfds_permit_item;
vacuum analyze public.mfds_permit_firm;
select (select count(*) from public.raw_signals) as raw_rows, pg_size_pretty(pg_relation_size('public.raw_signals')) as raw_heap,
       (select count(*) from public.findings) as finding_rows, pg_size_pretty(pg_relation_size('public.findings')) as finding_heap,
       (select count(*) from public.mfds_signal_scope) as scope_rows,
       (select count(*) from public.mfds_signal_scope where strpos(public.mfds_entp_key(firm_name), '제약') > 0) as scope_jeyak,
       (select count(*) from public.mfds_signal_pub) as pub_rows,
       pg_size_pretty(pg_total_relation_size('public.mfds_signal_pub')) as pub_size,
       pg_size_pretty(pg_relation_size('public.mfds_permit_item')) as permit_heap,
       (select count(*) from public.mfds_permit_firm) as permit_firms,
       pg_size_pretty(pg_total_relation_size('public.mfds_permit_firm')) as permit_firm_size;
