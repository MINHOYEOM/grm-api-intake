-- 별도 빈 테스트 DB 에서만 실행한다. 247 까지 올린 자리(member_firm_makers.sql)에 운영 크기의 허가 자료를 넣고,
-- 바뀌지 않은 품목을 다시 받는 전체 대조 한 판을 254 전(230 본문)과 뒤에 돌려 시간·WAL·표 크기를 잰다.
-- 그 뒤 254 의 뜻(사라진 품목을 지우지도 남겨 두지도 않게 날짜만 멈춤, 이어 받기 셈, 저장 계정, 되돌리기)을 본다. 업체·제품은 지어낸 것이다.
\set ON_ERROR_STOP on
\ir member_firm_makers.sql
\echo '── 254 운영 크기 ──'

-- 운영 크기: 42,664품목, 회사 3,000곳, 줄마다 성분·원료 글이 넓다(운영 1줄 약 1.6KB), 일곱에 하나는 수탁 제조소
create temp table big (n integer primary key, j jsonb not null);
insert into big
select g, jsonb_build_object(
    'item_seq', (600000000 + g)::text, 'item_name', '크기정' || g, 'item_eng_name', 'Size Tab ' || g,
    'entp_name', '크기제약' || (g % 3000) || '(주)', 'entp_key', '크기제약' || (g % 3000), 'entp_no', (7000 + g % 3000)::text,
    'cancel_name', case when g % 5 = 0 then '취하' else '정상' end, 'item_permit_date', '2015-01-01', 'etc_otc', '전문의약품',
    'main_ingr_raw', '[M' || lpad((g % 400)::text, 6, '0') || ']크기성분' || (g % 400),
    'main_codes', jsonb_build_array('M' || lpad((g % 400)::text, 6, '0')),
    'ingr_raw', (select string_agg('[M' || lpad(((g * 7 + i) % 900)::text, 6, '0') || ']첨가' || i, '|') from generate_series(1, 8) i),
    'ingr_codes', (select jsonb_agg('M' || lpad(((g * 7 + i) % 900)::text, 6, '0')) from generate_series(1, 8) i),
    'material_raw', (select string_agg(md5(g::text || i), '') from generate_series(1, 30) i),
    'storage_method', '기밀용기, 실온보관', 'valid_term', '제조일로부터 36 개월', 'pack_unit', '30정/병',
    'cnsgn_manuf', case when g % 7 = 0 then '크기수탁' || (g % 200) || '(주)' end,
    'content_sha', md5(g::text) || md5('s' || g))
  from generate_series(1, 42664) g;

-- 한 판: 운영처럼 500줄씩(한 쪽) 넣는다. 시간·WAL 을 함께 돌려준다
create function pg_temp.pass(p_day date, p_upto integer default 100000) returns jsonb language plpgsql as $$
declare lo integer := 0; hi integer; r jsonb; s integer := 0; c integer := 0; nw integer := 0; f integer := 0;
        t0 timestamptz := clock_timestamp(); w0 pg_lsn := pg_current_wal_lsn();
begin
  select least(max(n), p_upto) into hi from big;
  while lo < hi loop
    select public.mfds_permit_upsert(jsonb_agg(j order by n), false, p_day) into r from big where n > lo and n <= least(lo + 500, hi);
    s := s + (r->>'same')::int; c := c + (r->>'changed')::int; nw := nw + (r->>'new')::int; f := f + (r->>'n_failed')::int;
    lo := lo + 500;
  end loop;
  return jsonb_build_object('same', s, 'changed', c, 'new', nw, 'failed', f,
                            'ms', round(extract(epoch from clock_timestamp() - t0) * 1000),
                            'wal_bytes', pg_wal_lsn_diff(pg_current_wal_lsn(), w0));
end $$;
create function pg_temp.sz() returns jsonb language sql as $$
  select jsonb_build_object(
    'item_heap', pg_relation_size('public.mfds_permit_item'), 'item_index', pg_indexes_size('public.mfds_permit_item'),
    'item_total', pg_total_relation_size('public.mfds_permit_item'),
    'seen_total', coalesce(pg_total_relation_size(to_regclass('public.mfds_permit_seen')), 0),
    'item_indexes', (select count(*) from pg_index where indrelid = 'public.mfds_permit_item'::regclass)) $$;
create temp table m (label text primary key, pass jsonb, size_before jsonb, size_after jsonb);

-- 적재는 한 번에 넣고 회사 요약을 한 번 센다(넣기 함수로 넣으면 500줄마다 회사 요약을 다시 세어 오래 걸린다). 지문은 같은 글
insert into public.mfds_permit_item (item_seq, item_name, item_eng_name, entp_name, entp_key, entp_no, cancel_name, item_permit_date, etc_otc,
       main_ingr_raw, main_codes, ingr_raw, ingr_codes, material_raw, storage_method, valid_term, pack_unit, cnsgn_manuf, content_sha, first_seen, last_seen)
select x.item_seq, x.item_name, x.item_eng_name, x.entp_name, x.entp_key, x.entp_no, x.cancel_name, x.item_permit_date, x.etc_otc,
       x.main_ingr_raw, x.main_codes, x.ingr_raw, x.ingr_codes, x.material_raw, x.storage_method, x.valid_term, x.pack_unit, x.cnsgn_manuf,
       x.content_sha, current_date + 10, current_date + 10
  from big, jsonb_populate_record(null::public.mfds_permit_item, big.j) x;
select public.mfds_permit_firm_refresh(array(select distinct entp_key from public.mfds_permit_item)) is not null as refreshed \gset
select t.ok((select count(*) from public.mfds_permit_item where item_seq like '6%') = 42664, '운영 크기 적재');
vacuum analyze public.mfds_permit_item;
checkpoint;

-- 254 전: 230 본문으로 바뀌지 않은 4만 2천여 줄을 다시 받는다
insert into m (label, size_before) values ('230 (before)', pg_temp.sz());
update m set pass = pg_temp.pass(current_date + 11) where label = '230 (before)';
update m set size_after = pg_temp.sz() where label = '230 (before)';
vacuum analyze public.mfds_permit_item;
checkpoint;

\ir ../../web/migrations/254_mfds_permit_seen.sql
select t.ok((select count(*) from public.mfds_permit_seen) = (select count(*) from public.mfds_permit_item)
        and not exists (select 1 from public.mfds_permit_item i join public.mfds_permit_seen s using (item_seq) where s.last_seen <> i.last_seen),
        '254 가 있는 품목의 날짜를 모두 옮긴다');
select t.ok(to_regclass('public.mfds_permit_item_last_seen_idx') is null, '넓은 표의 last_seen 색인은 지운다');
vacuum analyze public.mfds_permit_item;
vacuum analyze public.mfds_permit_seen;
checkpoint;

-- 254 뒤: 같은 판
create temp table before_row as select item_seq, ctid::text as tid, xmin::text as xid from public.mfds_permit_item;
insert into m (label, size_before) values ('254 (after)', pg_temp.sz());
update m set pass = pg_temp.pass(current_date + 12) where label = '254 (after)';
update m set size_after = pg_temp.sz() where label = '254 (after)';

\echo '── 바뀌지 않은 42,664줄 전체 대조 한 판 ──'
select label, pass ->> 'same' as same, pass ->> 'ms' as ms,
       pg_size_pretty((pass ->> 'wal_bytes')::bigint) as wal,
       pg_size_pretty((size_after ->> 'item_total')::bigint - (size_before ->> 'item_total')::bigint) as item_growth,
       pg_size_pretty((size_after ->> 'seen_total')::bigint - (size_before ->> 'seen_total')::bigint) as seen_growth,
       size_after ->> 'item_indexes' as item_indexes
  from m order by label;
select t.ok((select (pass ->> 'same')::int from m where label = '230 (before)') = 42664
        and (select (pass ->> 'same')::int from m where label = '254 (after)') = 42664, '두 판 모두 4만 2천여 줄이 같다');
select t.ok((select (pass ->> 'wal_bytes')::bigint from m where label = '254 (after)') * 4
          < (select (pass ->> 'wal_bytes')::bigint from m where label = '230 (before)'), '254 뒤 WAL 이 1/4 아래');
select t.ok(not exists (select 1 from public.mfds_permit_item i join before_row b using (item_seq) where i.ctid::text <> b.tid or i.xmin::text <> b.xid),
        '254 뒤 바뀌지 않은 품목의 넓은 줄은 한 줄도 다시 쓰지 않는다');
select t.ok((select count(*) from public.mfds_permit_seen where last_seen = current_date + 12) = 42664
        and public.mfds_permit_seen_since(current_date + 12) = 42664, '본 날은 좁은 표에 남고 이어 받기 셈이 센다');

-- 이어 받기: 앞 2만 줄만 받은 날의 셈
select (pg_temp.pass(current_date + 13, 20000) ->> 'same')::int as part \gset
select t.ok(:part = 20000 and public.mfds_permit_seen_since(current_date + 13) = 20000
        and public.mfds_permit_seen_since(current_date + 12) = 42664, '이어 받기 셈은 그날 이후 본 품목만');

-- 같은 날 같은 쪽을 또 받으면(이어 받기 중 다시 읽은 쪽) 좁은 줄도 그대로
create temp table seen_x as select xmin::text as xid from public.mfds_permit_seen where item_seq = '600000001';
select public.mfds_permit_upsert((select jsonb_agg(j) from big where n = 1), false, current_date + 13) ->> 'same' as again \gset
select t.ok(:again = 1 and (select xmin::text from public.mfds_permit_seen where item_seq = '600000001') = (select xid from seen_x), '같은 날 다시 본 품목은 쓰지 않는다');
-- 늦게 온 옛 날짜는 날짜를 되돌리지 않는다
select public.mfds_permit_upsert((select jsonb_agg(j) from big where n = 1), false, current_date + 10) ->> 'same' as late \gset
select t.ok(:late = 1 and (select last_seen from public.mfds_permit_seen where item_seq = '600000001') = current_date + 13, '옛 날짜로 되돌아가지 않는다');

-- 바뀐 품목: 넓은 줄을 고치고 바뀐 칸을 남기며 날짜도 고친다
update big set j = j || jsonb_build_object('item_name', '크기정5 새이름', 'content_sha', repeat('e', 64)) where n = 5;
select public.mfds_permit_upsert((select jsonb_agg(j) from big where n = 5), false, current_date + 14) ->> 'changed' as chg \gset
select t.ok(:chg = 1 and (select item_name from public.mfds_permit_item where item_seq = '600000005') = '크기정5 새이름'
        and (select last_seen from public.mfds_permit_item where item_seq = '600000005') = current_date + 14
        and (select last_seen from public.mfds_permit_seen where item_seq = '600000005') = current_date + 14
        and exists (select 1 from public.mfds_permit_item_change where item_seq = '600000005' and kind = 'changed' and 'item_name' = any(fields)),
        '바뀐 품목은 넓은 줄·바뀐 칸 기록·본 날을 모두 고친다');
-- 새 품목: 두 표에 들어간다
select public.mfds_permit_upsert(jsonb_build_array((select j from big where n = 2) || jsonb_build_object('item_seq', '699999999', 'content_sha', repeat('f', 64))),
                                 true, current_date + 14) ->> 'new' as nw \gset
select t.ok(:nw = 1 and exists (select 1 from public.mfds_permit_item where item_seq = '699999999')
        and (select last_seen from public.mfds_permit_seen where item_seq = '699999999') = current_date + 14
        and exists (select 1 from public.mfds_permit_item_change where item_seq = '699999999' and kind = 'new'), '새 품목은 두 표에 들어간다');
-- 사라진 품목(뒤 판에 없는 30000번): 지우지 않고 본 날만 멈춘다
select t.ok(exists (select 1 from public.mfds_permit_item where item_seq = '600030000')
        and (select last_seen from public.mfds_permit_seen where item_seq = '600030000') = current_date + 12
        and public.mfds_permit_seen_since(current_date + 14) = 2, '목록에서 사라진 품목은 남고 본 날만 멈춘다');

-- 저장 계정(service_role)으로 같은·바뀐·새 품목과 이어 받기 셈
-- 저장 계정은 임시 표를 못 읽으니 넣을 줄을 먼저 글로 만든다
select ((select jsonb_agg(j order by n) from big where n in (3, 4)) ||
        jsonb_build_array((select j from big where n = 6) || jsonb_build_object('content_sha', repeat('d', 64)),
                          (select j from big where n = 7) || jsonb_build_object('item_seq', '699999998', 'content_sha', repeat('c', 64))))::text as sr_rows \gset
begin;
set local role service_role;
select public.mfds_permit_upsert(:'sr_rows'::jsonb, true, current_date + 15) as sr_full \gset
select (:'sr_full'::jsonb - 'failed' - 'failed_why')::text as sr,
       public.mfds_permit_seen_since(current_date + 15) as sr_seen \gset
rollback;
select t.ok(:'sr' = '{"new": 1, "same": 2, "changed": 1, "n_failed": 0}' and :sr_seen = 4, '저장 계정으로 넣기·고치기·이어 받기 셈 ' || :'sr_full' || ' 이어 받기 ' || :sr_seen);
select t.ok(not has_table_privilege('anon', 'public.mfds_permit_seen', 'select') and not has_table_privilege('authenticated', 'public.mfds_permit_seen', 'select')
        and not has_function_privilege('authenticated', 'public.mfds_permit_seen_since(date)', 'execute'), '회원·손님은 좁은 표와 셈을 못 본다');
-- 두 표의 색인·제약이 부르는 함수는 모두 저장 계정이 실행할 수 있다(247 색인 42501, 2027-01-01 의 재발 막기)
select t.ok(not exists (select 1 from pg_depend d
  join pg_class c on d.classid = 'pg_class'::regclass and c.oid = d.objid
  join pg_index i on i.indexrelid = c.oid
  where i.indrelid in ('public.mfds_permit_item'::regclass, 'public.mfds_permit_seen'::regclass) and d.refclassid = 'pg_proc'::regclass
    and not has_function_privilege('service_role', d.refobjid, 'execute'))
  and not exists (select 1 from pg_depend d join pg_constraint k on d.classid = 'pg_constraint'::regclass and k.oid = d.objid
  where k.conrelid in ('public.mfds_permit_item'::regclass, 'public.mfds_permit_seen'::regclass) and d.refclassid = 'pg_proc'::regclass
    and not has_function_privilege('service_role', d.refobjid, 'execute')), '색인·제약이 부르는 함수 권한');

-- 두 번 올려도 같다
\ir ../../web/migrations/254_mfds_permit_seen.sql
select t.ok((select count(*) from public.mfds_permit_seen) = (select count(*) from public.mfds_permit_item)
        and (select last_seen from public.mfds_permit_seen where item_seq = '600000001') = current_date + 13
        and public.mfds_permit_seen_since(current_date + 13) = 20001, '두 번 올려도 같다');

-- 되돌리기: 본 날은 넓은 표로 돌아가고 셈도 같다
\ir ../../web/migrations/rollback/254_mfds_permit_seen_down.sql
select t.ok(to_regclass('public.mfds_permit_seen') is null and to_regclass('public.mfds_permit_item_last_seen_idx') is not null
        and (select last_seen from public.mfds_permit_item where item_seq = '600000001') = current_date + 13
        and (select last_seen from public.mfds_permit_item where item_seq = '600030000') = current_date + 12
        and public.mfds_permit_seen_since(current_date + 13) = 20001 and public.mfds_permit_seen_since(current_date + 12) = 42665,
        '되돌리면 본 날이 넓은 표로 돌아간다');
select public.mfds_permit_upsert((select jsonb_agg(j) from big where n = 8), false, current_date + 16) ->> 'same' as old_body \gset
select t.ok(:old_body = 1 and (select last_seen from public.mfds_permit_item where item_seq = '600000008') = current_date + 16, '되돌린 뒤는 230 본문');
-- 다시 올리면 옮겨 온다
\ir ../../web/migrations/254_mfds_permit_seen.sql
select t.ok(public.mfds_permit_seen_since(current_date + 13) = 20001 and public.mfds_permit_seen_since(current_date + 16) = 1, '되돌린 뒤 다시 올려도 같다');
\echo '254 확인 끝'
