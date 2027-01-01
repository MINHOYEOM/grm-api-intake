\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 237(규제 글을 제품에 저절로 잇는 시그널)을 224·227·233 위에 얹는다. 업체·제품은 지어낸 것이다.
-- 확인: 정본만 있을 때 목록이 그대로 · 적재가 막아야 할 것 · 다시 넣기 · 끄기 · 정본 적재와 서로 건드리지 않음 · 확인 시각 · 권한 · 되돌리기.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
create schema private;
create schema auth;
create table auth.users (id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
create table public.raw_signals (
  raw_signal_id text primary key, document_id text, source text, source_kind text, published_date text, title text,
  firm_name text, official_url text, raw_json text, row_json text, ingested_at timestamptz not null default now());
-- 국문 칸은 운영처럼 not null default ''
create table public.findings (
  finding_id text primary key, raw_signal_id text, document_id text, document_type text, source text,
  firm_name text, firm_key text, published_date text, inspection_date text,
  finding_text text, finding_text_ko text not null default '', finding_language text, scope_status text, review_status text);
create table public.firm_alias (alias_key text primary key, canonical_key text not null);
-- 운영과 같은 정의(105·178) — tests/sql/firm_mfds_cert_timeline.sql 과 같다.
create or replace function public.grm_firm_group_keys(p_key text)
returns text[] language sql stable security definer set search_path = public as $$
  with c as (select coalesce((select a.canonical_key from public.firm_alias a where a.alias_key = p_key), p_key) as ck)
  select array(select ck from c union select a.alias_key from public.firm_alias a, c where a.canonical_key = c.ck);
$$;
create or replace function public.grm_firm_event_key(p_name text)
returns text language sql stable set search_path = public as $$
  select coalesce((select a.canonical_key from public.firm_alias a where a.alias_key = z.v), z.v)
    from (select nullif(regexp_replace(regexp_replace(coalesce(p_name, ''), '\(\s*[주유사]\s*\)|㈜|주식회사|유한회사', '', 'g'),
                                       '[\s.,]+', '', 'g'), '') as v) z;
$$;
\ir ../../web/migrations/142_mfds_gmp_cert.sql
\ir ../../web/migrations/143_mfds_gmp_cert_link_rules.sql
\ir ../../web/migrations/144_mfds_gmp_cert_new_firm_nodes.sql
\ir ../../web/migrations/204_mfds_gmp_cert_lineage.sql
\ir ../../web/migrations/205_firm_mfds_cert_by_firm_key.sql
\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/223_mfds_signal_product.sql
\ir ../../web/migrations/224_member_signal_list.sql
\ir ../../web/migrations/227_member_signal_own_recalls.sql
\ir ../../web/migrations/233_mfds_ko_original_text.sql
\ir ../../web/migrations/236_member_signal_other_firm_cases.sql
\set payload `cat tests/sql/_member_signals_payload.json`
select (public.mfds_member_signal_load(:'payload'::jsonb))->>'targets_changed';

do $$ begin
  if (public.mfds_permit_upsert(jsonb_build_array(
    jsonb_build_object('item_seq', '300000001', 'item_name', '가상정', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                       'entp_no', '11', 'cancel_name', '정상', 'content_sha', repeat('a', 64)),
    jsonb_build_object('item_seq', '300000002', 'item_name', '가상점안액', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                       'entp_no', '11', 'cancel_name', '정상', 'content_sha', repeat('b', 64)),
    jsonb_build_object('item_seq', '300000009', 'item_name', '남의정', 'entp_name', '남의제약(주)', 'entp_key', '남의제약',
                       'entp_no', '99', 'cancel_name', '정상', 'content_sha', repeat('c', 64))), false, '2026-12-28') ->> 'n_failed')::int <> 0
  then raise exception '허가 준비 실패'; end if;
end $$;

create schema t;
create table t.snap (label text primary key, list jsonb);
create function t.take(p text) returns void language sql as $$ insert into t.snap select p, public.member_signal_list_for(null, '가상제약') $$;
create function t.item(p_id text, p_firm text default '가상제약') returns jsonb language sql as $$
  select i from jsonb_array_elements(public.member_signal_list_for(null, p_firm) -> 'items') i where i ->> 'id' = p_id $$;
create function t.src(p_name text) returns jsonb language sql as $$
  select i from jsonb_array_elements(public.member_signal_list_for(null, '가상제약') -> 'sources') i where i ->> 'name' = p_name $$;
create function t.ok(p boolean, p_what text) returns void language plpgsql as $$
begin if p is not true then raise exception '실패: %', p_what; end if; end $$;
create function t.refuses(p_sql text, p_what text) returns void language plpgsql as $$
begin
  begin execute p_sql; exception when others then
    if sqlerrm like '%' || p_what || '%' then return; end if;
    raise exception '다른 까닭으로 멈춤: % (기대 %)', sqlerrm, p_what;
  end;
  raise exception '막지 않았다: %', p_what;
end $$;
create function t.fp(variadic p text[]) returns text language sql as $$
  select left(encode(sha256(convert_to(string_agg(x, E'\n' order by x collate "C"), 'UTF8')), 'hex'), 16) from unnest(p) x $$;
-- 시험용 시그널 하나
create function t.sig(p_id text, p_change jsonb, p_seqs text[], p_via text default null) returns jsonb language sql as $$
  select jsonb_build_array(jsonb_build_object('signal', jsonb_build_object(
      'id', p_id, 'kind_code', 'ingredient', 'kind', '성분별 주의정보', 'kind_en', 'Cautions', 'src', '식약처', 'src_en', 'MFDS',
      'title', '시험 고시', 'published', '2026-12-15', 'url', 'https://example.test/n', 'source_name', '규제 공고 자동 연결',
      'match_rule', '{"rule":"ingredient","role":"active"}'::jsonb, 'fingerprint', t.fp(variadic p_seqs)) || p_change,
    'targets', (select jsonb_agg(jsonb_strip_nulls(jsonb_build_object('s', x, 'v', case when p_via is not null then jsonb_build_array(p_via) end))) from unnest(p_seqs) x))) $$;

select t.take('233');
\ir ../../web/migrations/237_member_signal_auto.sql
select t.take('237');
select t.ok((select a.list -> 'items' = b.list -> 'items' from t.snap a, t.snap b where a.label = '233' and b.label = '237'), '정본만 있으면 목록이 그대로');
select t.ok((select jsonb_array_length(b.list -> 'sources') = jsonb_array_length(a.list -> 'sources') + 1
               from t.snap a, t.snap b where a.label = '233' and b.label = '237'), '원천 한 줄이 는다');
select t.ok(t.src('원료·품목 규제 공고') -> 'ok_at' = 'null'::jsonb, '돌기 전에는 확인 시각이 없다');

-- 막아야 할 것
select t.refuses($q$select public.mfds_member_signal_auto_load(t.sig('mfds-notice:x', '{}', array['300000001']))$q$, 'auto: 로 시작하지');
select t.refuses($q$select public.mfds_member_signal_auto_load(t.sig('auto:x', '{}', array['300000001','399999999']))$q$, '허가 자료에 없는 품목');
select t.refuses($q$select public.mfds_member_signal_auto_load(t.sig('auto:x', '{"published":"2999-01-01"}', array['300000001']))$q$, '오늘보다 뒤');
select t.refuses($q$select public.mfds_member_signal_auto_load(t.sig('auto:x', '{"fingerprint":"0"}', array['300000001']))$q$, '지문이 다르다');
select t.refuses($q$select public.mfds_member_signal_auto_load(t.sig('auto:x', '{"url":"http://example.test"}', array['300000001']))$q$, 'check constraint');
select t.refuses($q$select public.mfds_member_signal_auto_load(t.sig('auto:x', '{"url":null}', array['300000001']))$q$, 'check constraint');
select t.refuses($q$select public.mfds_member_signal_auto_load(t.sig('auto:x', '{}', array['300000001','300000001']))$q$, '겹친다');
select t.refuses($q$select public.mfds_member_signal_load(t.sig('auto:x', '{"match_by":"seqs"}', array['300000001']))$q$, '정본에 쓸 수 없다');
select t.ok(not exists (select 1 from public.mfds_member_signal where origin = 'auto'), '막힌 것은 남지 않는다');

-- 넣기: 이은 품목만, 이름은 허가 자료에서, 까닭은 성분 이름
select t.ok(public.mfds_member_signal_auto_load(t.sig('auto:d-1', '{}', array['300000001'], '가상성분')) = '{"new":1,"changed":0,"same":0}', '새로 넣음');
select t.ok(t.item('auto:d-1') @> '{"auto":true,"via":{"300000001":["가상성분"]},"via_role":"active","match":{"seqs":["300000001"]},"firm_keys":["가상제약"]}', '회원 목록 모양');
select t.ok(not (t.item('auto:d-1') ? 'stages') and not (t.item('auto:d-1') ? 'unlinked'), '없는 칸은 싣지 않는다');
select t.ok(t.item('auto:d-1', '남의제약') is null, '다른 회사에는 없다');
select t.ok((select item_name = '가상정' and entp_key = '가상제약' from public.mfds_member_signal_target where signal_id = 'auto:d-1'), '이름은 허가 자료에서');
-- 다시 넣기: 같으면 쓰지 않고, 바뀌면 들어온 때를 지킨다
create table t.at as select created_at, xmin::text as x from public.mfds_member_signal where id = 'auto:d-1';
select t.ok(public.mfds_member_signal_auto_load(t.sig('auto:d-1', '{}', array['300000001'], '가상성분')) = '{"new":0,"changed":0,"same":1}', '같은 것');
select t.ok((select m.xmin::text = a.x from public.mfds_member_signal m, t.at a where m.id = 'auto:d-1'), '같으면 줄을 고쳐 쓰지 않는다');
select t.ok(public.mfds_member_signal_auto_load(t.sig('auto:d-1', '{"title":"고친 제목"}', array['300000001','300000009'])) = '{"new":0,"changed":1,"same":0}', '바뀐 것');
select t.ok((select m.created_at = a.created_at and m.title = '고친 제목' from public.mfds_member_signal m, t.at a where m.id = 'auto:d-1'), '들어온 때는 그대로');
select t.ok(t.item('auto:d-1', '남의제약') is not null, '줄이거나 늘릴 수 있다');
-- 옛 글 채우기·갱신 기한은 새 시그널 메일이 되지 않는다(225 는 created_at 이 회원 시작 뒤인 것만 새것으로 친다)
select public.mfds_member_signal_auto_load(t.sig('auto:old', '{"published":"2026-02-03"}', array['300000001']), true);
select t.ok((select (created_at at time zone 'Asia/Seoul')::date = '2026-02-03' from public.mfds_member_signal where id = 'auto:old'), '채운 글은 공고일');
select public.mfds_member_signal_auto_load(t.sig('auto:renewal:2027-03-31',
  '{"kind_code":"renewal","stages":[{"key":"renewal","due":"2027-03-31","label":"갱신신청기한"}]}', array['300000001']));
select t.ok((select created_at = to_timestamp(0) from public.mfds_member_signal where id = 'auto:renewal:2027-03-31'), '갱신 기한은 1970년');
-- 끄기: 다시 넣어도 켜지지 않는다. 갱신 기한 묶음만 다시 켜진다
select t.refuses($q$select public.mfds_member_signal_auto_off()$q$, '하나');
select t.refuses($q$select public.mfds_member_signal_auto_off(p_prefix => 'auto:renewal:', p_keep => '{}')$q$, '하나');
select t.ok(public.mfds_member_signal_auto_off(array['auto:d-1']) = 1 and t.item('auto:d-1') is null, '끄면 빠진다');
select public.mfds_member_signal_auto_load(t.sig('auto:d-1', '{}', array['300000001']));
select t.ok(t.item('auto:d-1') is null, '끈 것은 다시 켜지지 않는다');
select t.ok(public.mfds_member_signal_auto_off(p_prefix => 'auto:renewal:', p_keep => array['auto:renewal:2027-04-30']) = 1, '없어진 기한 묶음을 끈다');
select t.ok(t.item('auto:old') is not null, '다른 묶음은 그대로');
select public.mfds_member_signal_auto_load(t.sig('auto:renewal:2027-03-31',
  '{"kind_code":"renewal","stages":[{"key":"renewal","due":"2027-03-31","label":"갱신신청기한"}]}', array['300000001']));
select t.ok(t.item('auto:renewal:2027-03-31') is not null, '다시 생기면 켜진다');
-- 행정예고: 고시가 들어오면 고시의 근거 줄로 옮겨 가고 따로 뜨지 않는다. 고시가 먼저 들어와도 같다
select public.mfds_member_signal_auto_load(t.sig('auto:draft-1', '{"kind":"행정예고, 성분별 주의정보"}', array['300000001']));
select t.ok(t.item('auto:draft-1') @> '{"kind":"행정예고, 성분별 주의정보"}', '예고만 있을 때는 예고가 뜬다');
select public.mfds_member_signal_auto_load(t.sig('auto:final-1', '{"refs":[{"text":"고시"},{"id":"auto:draft-1","draft":true,"text":"예고"}]}', array['300000001']));
select t.ok(t.item('auto:draft-1') is null and t.item('auto:final-1') -> 'refs' -> 1 ->> 'text' = '예고', '고시 아래로 접힌다');
select public.mfds_member_signal_auto_load(t.sig('auto:draft-1', '{}', array['300000001']));
select public.mfds_member_signal_auto_load(t.sig('auto:final-2', '{"refs":[{"id":"auto:draft-2","draft":true,"text":"예고"}]}', array['300000001']));
select public.mfds_member_signal_auto_load(t.sig('auto:draft-2', '{}', array['300000001']));
select t.ok(t.item('auto:draft-1') is null and t.item('auto:draft-2') is null, '늦게 들어온 예고도 켜지지 않는다');
select t.ok(t.item('auto:old') is not null and t.item('auto:final-2') is not null, '다른 시그널은 그대로');
-- 정본 적재는 저절로 이은 것이 있어도 그대로 돌고, 셈에도 넣지 않는다
select t.ok((public.mfds_member_signal_load(:'payload'::jsonb)) @> '{"targets_changed":0}', '정본 적재');
select t.ok(not exists (select 1 from jsonb_array_elements(public.mfds_member_signal_counts()) c where c ->> 'id' like 'auto:%'), '정본 셈');
-- 확인 시각: 게시판만 읽은 날과 모두 읽은 날을 가른다
insert into public.mfds_permit_sync_state (job, state) values ('product_change', '{"last_ok":{"board":"2026-12-30T01:00:00Z"}}');
select t.ok(t.src('식약처 재평가 공고') ->> 'ok_at' = '2026-12-30T01:00:00Z' and t.src('원료·품목 규제 공고') -> 'ok_at' = 'null'::jsonb, '밀린 원천은 확인 시각이 없다');
-- 권한
select t.ok(not has_function_privilege('authenticated', 'public.mfds_member_signal_auto_load(jsonb, boolean)', 'execute')
        and not has_function_privilege('anon', 'public.mfds_member_signal_auto_off(text[], text, text[])', 'execute')
        and not has_function_privilege('anon', 'public.member_signal_list_for(uuid, text)', 'execute')
        and has_function_privilege('service_role', 'public.mfds_member_signal_auto_load(jsonb, boolean)', 'execute'), '권한');

\ir ../../web/migrations/rollback/237_member_signal_auto_down.sql
select t.take('down');
select t.ok((select a.list = b.list from t.snap a, t.snap b where a.label = '233' and b.label = 'down'), '되돌리면 처음과 같다');
select t.refuses($q$insert into public.mfds_member_signal (id, kind_code, kind, src, title, published, match_by, source_name) values ('z', 'notice', 'k', 's', 't', '2026-01-01', 'seqs', 'n')$q$, 'check constraint');
\ir ../../web/migrations/237_member_signal_auto.sql
select t.take('again');
select t.ok((select a.list = b.list from t.snap a, t.snap b where a.label = '237' and b.label = 'again'), '다시 올려도 같다');
\echo '237 확인 끝'
