\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 회원·회사·제품은 모두 지어낸 것이다.
-- 부르는 쪽이 파일 자리를 준다: -v up=<새 표 파일> -v down=<되돌리기 파일> (번호가 바뀌어도 이 시험은 그대로다)
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
  alter role service_role bypassrls;
end $$;
grant usage on schema public to anon, authenticated, service_role;
-- 운영과 같은 기본 권한(새 표·함수를 모두에게 연다) — 스스로 거두는지 본다
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
create schema private;
grant usage on schema private to authenticated;
create schema auth;
grant usage on schema auth to anon, authenticated, service_role;
create table auth.users (id uuid primary key, email_confirmed_at timestamptz);
create function auth.uid() returns uuid language sql stable as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
insert into auth.users values
  ('00000000-0000-0000-0000-00000000000a', now()), ('00000000-0000-0000-0000-00000000000b', now()),
  ('00000000-0000-0000-0000-00000000000c', now()), ('00000000-0000-0000-0000-00000000000d', null);

\ir ../../web/migrations/221_member_items.sql
\ir ../../web/migrations/222_mfds_permit_store.sql
\ir ../../web/migrations/224_member_signal_list.sql
\i :up

\set a '00000000-0000-0000-0000-00000000000a'
\set b '00000000-0000-0000-0000-00000000000b'
\set c '00000000-0000-0000-0000-00000000000c'
\set d '00000000-0000-0000-0000-00000000000d'

create function public.t_is(p_got anyelement, p_want anyelement, p_what text) returns void language plpgsql as $$
begin if p_got is distinct from p_want then raise exception '%: got %, want %', p_what, p_got, p_want; end if; end $$;
create function public.t_denied(p_sql text, p_state text) returns void language plpgsql as $$
declare st text;
begin
  begin execute p_sql; exception when others then
    get stacked diagnostics st = returned_sqlstate;
    if st <> p_state then raise exception 'wrong error % (want %) for: %', st, p_state, p_sql; end if;
    return;
  end;
  raise exception 'was allowed: %', p_sql;
end $$;

-- 공고 자료는 224 의 넣기 함수로 넣는다. 파일은 워크플로가 mfds_reeval.py payload 로 쓴다.
\set payload `cat tests/sql/_member_signals_payload.json`
select public.t_is((public.mfds_member_signal_load(:'payload'::jsonb) ->> 'targets_changed')::int > 0, true, 'signals loaded');

-- 품목은 527호 목록에 있는 번호(업체는 가상). 201602393 은 취하.
select public.mfds_permit_upsert(jsonb_build_array(
  jsonb_build_object('item_seq', '198500227', 'item_name', '가상주', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '정상', 'content_sha', repeat('a', 64)),
  jsonb_build_object('item_seq', '201602393', 'item_name', '가상주2', 'entp_name', '가상제약(주)', 'entp_key', '가상제약',
                     'entp_no', '11', 'cancel_name', '취하', 'content_sha', repeat('b', 64))), false, '2026-12-28');

-- 1. 네 회원이 같은 회사를 등록한다. A 는 켜고, B 는 묻기만 하고 안 켜고, C 는 켰다 끄고, D 는 메일 주소를 확인하지 않았다.
set role authenticated;
select set_config('request.jwt.claim.sub', :'b', false);
select public.member_item_add('[{"kind":"company","key":"가상제약|11","label":"가상제약"}]');
select public.t_is(public.member_alert_status() ->> 'enabled', 'false', 'default is off');
select set_config('request.jwt.claim.sub', :'c', false);
select public.member_item_add('[{"kind":"company","key":"가상제약|11","label":"가상제약"}]');
select public.member_alert_set(true, 'en');
select public.member_alert_set(false);
select public.t_is(public.member_alert_status() ->> 'lang', 'en', 'language is kept');
select set_config('request.jwt.claim.sub', :'d', false);
select public.member_item_add('[{"kind":"company","key":"가상제약|11","label":"가상제약"}]');
select public.member_alert_set(true);
select set_config('request.jwt.claim.sub', :'a', false);
select public.member_item_add('[{"kind":"company","key":"가상제약|11","label":"가상제약"}]');
select public.member_alert_set(true, 'ko');
select public.member_note_set('mfds-notice:ntc0004:16397', 'doing', 'SECRET 메모');
select public.t_denied('select public.member_alert_set(null)', '22023');
select public.t_denied($$select public.member_alert_set(true, 'fr')$$, '22023');

-- 2. 발송 작업이 받는 것
reset role;
select set_config('request.jwt.claim.sub', '', false);
set role service_role;
select public.t_is((select string_agg(user_id::text, ',') from public.member_alert_inputs()), :'a', 'only members who turned it on');
-- 12-30: 등록만 하고 고르지 않은 회원(B)은 켠 기록이 아예 없고, 회사는 등록돼 있어도 받지 않는다
reset role;
select public.t_is((select count(*) from public.member_alert_pref where user_id = :'b') || '/' ||
                   (select count(*) from public.member_item where user_id = :'b' and kind = 'company'), '0/1', 'registered without opting in has no record');
set role service_role;
do $$
declare r record; t text;
begin
  select * into r from public.member_alert_inputs();
  t := row_to_json(r)::text;
  if t ~ 'SECRET|가상제약|가상주|use_grade|doing' then raise exception '답·메모·이름이 섞였다'; end if;
  perform public.t_is(r.active, '["198500227"]'::jsonb, 'active items only');
  perform public.t_is(r.since, (now() at time zone 'Asia/Seoul')::date, 'joined today');
  perform public.t_is(r.confirmed, '[]'::jsonb, 'doing is not confirmed');
  perform public.t_is(r.told, '[]'::jsonb, 'nothing told');
  if not r.seen @> '["mfds-notice:ntc0004:16397"]' then raise exception '켜기 전 시그널이 새것으로 나간다: %', r.seen; end if;
  if (select count(*) from jsonb_array_elements(r.signals) s where s ->> 'kind_code' = 'reevaluation' and jsonb_array_length(s -> 'stages') > 0) < 1 then
    raise exception '단계가 없다'; end if;
end $$;
select public.t_is((select count(*) from public.member_alert_inputs(:'a')), 0::bigint, 'paging');
reset role;
update public.mfds_member_signal set created_at = now() + interval '1 hour' where id = 'mfds-notice:ntc0004:16397';
set role service_role;
select public.t_is((select seen @> '["mfds-notice:ntc0004:16397"]' from public.member_alert_inputs()), false, 'later signal is new');

-- '확인함' 은 시그널과 날짜만 나오고, 되돌리면 사라진다. 다른 상태(doing)는 나오지 않는다. 메모는 읽지 않는다.
reset role;
select public.t_is((select prosrc ~ 'memo' from pg_proc where oid = 'public.member_alert_inputs(uuid, integer)'::regprocedure), false, 'answers are never read');
update public.member_note set status = 'done' where user_id = :'a';
set role service_role;
select public.t_is((select confirmed from public.member_alert_inputs()), jsonb_build_array(jsonb_build_object(
  'signal', 'mfds-notice:ntc0004:16397', 'day', (now() at time zone 'Asia/Seoul')::date)), 'confirmed signal and day only');
select public.t_is((select signals @> '[{"id": "mfds-notice:ntc0004:16397"}]' from public.member_alert_inputs()), true, 'confirmed signal still counts for 7 days before');
reset role;
update public.member_note set status = 'open' where user_id = :'a';
set role service_role;
select public.t_is((select signals @> '[{"id": "mfds-notice:ntc0004:16397"}]' from public.member_alert_inputs()), true, 'undo keeps the signal');
select public.t_is((select confirmed from public.member_alert_inputs()), '[]'::jsonb, 'undo clears the mark');

-- 3. 하루 한 줄, 알린 것과 닿지 못한 것
insert into public.member_alert_mail (user_id, day, status, keys, counts, items)
  values (:'a', '2026-12-20', 'delivered', array['s|1|2027-01-20|90'], '{"due90":1}', '[{"signal":"s","kind":"due90"}]'),
         (:'a', '2026-12-22', 'bounced', array['s|1|2027-01-20|30'], '{"due30":1}', '[{"signal":"s","kind":"due30"}]'),
         (:'a', '2026-12-23', 'failed', array['s|1|2027-01-20|7'], '{"due7":1}', '[{"signal":"s","kind":"due7"}]'),
         (:'b', '2026-12-22', 'sent', array['s|1|2027-01-20|30'], '{"due30":1}', '[]');
update public.member_alert_mail set reason = 'bounce' where status = 'bounced';
select public.t_denied(format($$insert into public.member_alert_mail (user_id, day, status, keys, counts, items)
  values (%L, '2026-12-22', 'sending', array['x'], '{}', '[]')$$, :'a'), '23505');
select public.t_is((select told::text || lost::text from public.member_alert_inputs()),
  '["s|1|2027-01-20|90"]["s|1|2027-01-20|30"]', 'told and lost');

-- 4. 누가 무엇을 부를 수 있나. anon·authenticated 는 이름을 적어 거뒀는지 본다.
reset role;
do $$
declare f text; r text;
begin
  foreach f in array array['public.member_alert_inputs(uuid, integer)', 'public.member_alert_prune()'] loop
    foreach r in array array['anon', 'authenticated'] loop
      if has_function_privilege(r, f, 'execute') then raise exception '% 가 % 를 부를 수 있다', r, f; end if; end loop;
    if not has_function_privilege('service_role', f, 'execute') then raise exception 'service_role 이 % 를 못 부른다', f; end if;
  end loop;
  foreach f in array array['public.member_alert_status()', 'public.member_alert_set(boolean, text)'] loop
    if has_function_privilege('anon', f, 'execute') or has_function_privilege('service_role', f, 'execute') then raise exception '% 가 열려 있다', f; end if;
    if not has_function_privilege('authenticated', f, 'execute') then raise exception '회원이 % 를 못 부른다', f; end if;
  end loop;
  foreach f in array array['public.member_alert_mail', 'public.member_alert_pref'] loop
    if has_table_privilege('anon', f, 'select, insert, update, delete, truncate') then raise exception 'anon 이 % 에 닿는다', f; end if;
    if has_table_privilege('service_role', f, 'delete, truncate') then raise exception 'service_role 이 % 를 지울 수 있다', f; end if;
  end loop;
  if has_table_privilege('authenticated', 'public.member_alert_mail', 'insert, update') then raise exception '회원이 보낸 기록을 고칠 수 있다'; end if;
end $$;
set role anon;
select public.t_denied('select * from public.member_alert_inputs()', '42501');
select public.t_denied('select public.member_alert_status()', '42501');
reset role;
set role service_role;
-- 회원 번호를 넣어 시그널을 직접 부르는 길은 서버 열쇠에도 없다
select public.t_denied(format('select public.member_signal_list_for(%L)', :'a'), '42501');
select public.t_denied('select memo from public.member_note', '42501');

-- 5. 본인 것만 보인다
reset role;
set role authenticated;
select set_config('request.jwt.claim.sub', :'a', false);
select public.t_denied('select * from public.member_alert_inputs()', '42501');
select public.t_denied('select public.member_alert_prune()', '42501');
select public.t_is((select count(*) from public.member_alert_mail), 3::bigint, 'own mails only');
select public.t_is(public.member_alert_status() - 'enabled' - 'lang',
  '{"last_ok": "2026-12-20", "lost_since": "2026-12-22", "lost_count": 1, "reason": "bounce",
    "lost": [{"day": "2026-12-22", "items": [{"kind": "due30", "signal": "s", "title": null, "title_en": null}]}]}'::jsonb, 'lost after the last arrival');
select public.t_is(public.member_alert_set(true), '{"enabled": true, "reason": "bounce"}'::jsonb, 'turning on tells a blocked address');
reset role;
update public.member_alert_mail set items = '[{"signal":"mfds-notice:ntc0004:16397","kind":"due30"}]' where user_id = :'a' and status = 'bounced';
set role authenticated;
select public.t_is((public.member_alert_status() #>> '{lost,0,items,0,title}') like '%재평가%', true, 'title comes from the signal');
select set_config('request.jwt.claim.sub', :'b', false);
select public.t_is((public.member_alert_status() ->> 'lost_count'), '0', 'B sees nothing of A');

-- 6. 보관 1년: 지난 기록은 지우고, 기한이 남은 줄은 둔다
reset role;
insert into public.member_alert_mail (user_id, day, status, keys, counts, items) values
  (:'c', current_date - 400, 'delivered', array['s|1|' || (current_date - 390) || '|7', 's|new'], '{}', '[]'),
  (:'c', current_date - 401, 'delivered', array['s|1|' || (current_date - 390) || '|7', 's|1|' || (current_date + 30) || '|90'], '{}', '[]'),
  (:'c', current_date - 300, 'delivered', array['s|new'], '{}', '[]');
set role service_role;
select public.t_is(public.member_alert_prune(), 1, 'prune one');
reset role;
select public.t_is((select count(*) from public.member_alert_mail where user_id = :'c'), 2::bigint, 'kept');

-- 7. 한꺼번에 지우기와 탈퇴
set role authenticated;
select set_config('request.jwt.claim.sub', :'a', false);
select public.member_data_clear();
select public.t_is(public.member_alert_status() ->> 'enabled', 'false', 'clear turns it off');
reset role;
select public.t_is((select count(*) from public.member_alert_mail where user_id = :'a'), 0::bigint, 'clear deletes mails');
select public.t_is((select count(*) from public.member_alert_mail where user_id = :'b'), 1::bigint, 'others stay');
delete from auth.users where id = :'c';
select public.t_is((select count(*) from public.member_alert_mail where user_id = :'c')
  + (select count(*) from public.member_alert_pref where user_id = :'c'), 0::bigint, 'account deletion');

-- 8. 회수·처분·실사 줄(시그널 표에 없음): 들어온 때와 공개일로 새것을 가린다. 목록 함수를 같은 모양의 가짜로 바꿔 본다(뒤에 이 함수를 쓰는 시험 없음).
create or replace function public.member_signal_list_for(p_user uuid, p_entp_key text default null) returns jsonb language sql stable as $$
  select jsonb_build_object('items', jsonb_agg(jsonb_strip_nulls(jsonb_build_object('id', x.id, 'kind_code', x.kind, 'title', '제목 ' || x.id,
    'match', '{}'::jsonb, 'published', ((now() at time zone 'Asia/Seoul')::date - x.pub)::text, 'added_at', now() + x.added))))
    from (values ('fresh', 'action', 1, interval '1 minute'), ('before', 'action', 1, interval '-1 day'),
      ('backfill', 'action', 200, interval '1 minute'), ('unknown', 'action', 1, null),
      -- 실사: 켠 날 공개된 것만 새것. 켜기 하루 전에 공개된 것·들어온 때가 앞선 것·공개일을 모르는 것은 아니다.
      ('i-fresh', 'inspection', 0, interval '1 minute'), ('i-old', 'inspection', 1, interval '1 minute'),
      ('i-before', 'inspection', 0, interval '-1 day'), ('i-nodate', 'inspection', null, interval '1 minute')) x(id, kind, pub, added) $$;
set role authenticated;
select set_config('request.jwt.claim.sub', :'b', false);
select public.member_alert_set(true);
reset role;
insert into public.member_alert_mail (user_id, day, status, reason, keys, counts, items)
  values (:'b', '2027-01-02', 'bounced', 'bounce', array['fresh|new'], '{}', '[{"signal":"fresh","kind":"new"}]');
set role service_role;
select public.t_is((select string_agg(v, ',' order by v) from public.member_alert_inputs() m, jsonb_array_elements_text(m.seen) v where m.user_id = :'b'),
  'backfill,before,i-before,i-nodate,i-old,unknown', 'only a fresh action and an inspection published since opting in are new');
reset role;
set role authenticated;
select public.t_is(public.member_alert_status() #>> '{lost,0,items,0,title}', '제목 fresh', 'title of a recall or action');

-- 켠 지 오래된 회원이 회사를 더하거나 바꿀 때: 기준은 켠 때와 회사를 마지막으로 등록한 때 가운데 늦은 쪽이다.
reset role;
update public.member_alert_pref set enabled_at = now() - interval '30 days' where user_id = :'b';
update public.member_item set created_at = now() - interval '30 days' where user_id = :'b' and kind = 'company';
create function public.t_seen(p_user uuid) returns text language sql security definer as $$
  select string_agg(v, ',' order by v) from public.member_alert_inputs() m, jsonb_array_elements_text(m.seen) v where m.user_id = p_user $$;
select public.t_is(public.t_seen(:'b'), 'backfill,i-nodate,unknown', 'on for 30 days: what came since then is new');
set role authenticated;
select public.member_item_add('[{"kind":"company","key":"가상제약|11","label":"이름만 고침"}]');
reset role;
select public.t_is(public.t_seen(:'b'), 'backfill,i-nodate,unknown', 'renaming a company does not move the start');
set role authenticated;
select public.member_item_add('[{"kind":"company","key":"둘째제약|12","label":"둘째제약"}]');
reset role;
select public.t_is(public.t_seen(:'b'), 'backfill,before,i-before,i-nodate,i-old,unknown', 'adding a company: only what comes after that is new');
set role authenticated;
select public.member_item_remove('company', array['둘째제약|12']);
reset role;
select public.t_is(public.t_seen(:'b'), 'backfill,i-nodate,unknown', 'the added company is gone');
set role authenticated;
select public.member_item_remove('company', array['가상제약|11']);
select public.member_item_add('[{"kind":"company","key":"셋째제약|13","label":"셋째제약"}]');
reset role;
select public.t_is(public.t_seen(:'b'), 'backfill,before,i-before,i-nodate,i-old,unknown', 'changing the company: only what comes after that is new');

-- 줄에 회사(firm_keys)가 있으면 회사마다 따로 본다: 회사를 더해도 기존 회사의 보내지 않은 시그널은 남고, 새 회사의 지난 시그널은 나가지 않는다.
select public.mfds_permit_upsert(jsonb_build_array(
  jsonb_build_object('item_seq', '199900001', 'item_name', '가상주3', 'entp_name', '둘째제약(주)', 'entp_key', '둘째제약',
                     'entp_no', '12', 'cancel_name', '정상', 'content_sha', repeat('c', 64))), false, '2026-12-28');
create or replace function public.member_signal_list_for(p_user uuid, p_entp_key text default null) returns jsonb language sql stable as $$
  select jsonb_build_object('items', jsonb_agg(jsonb_strip_nulls(jsonb_build_object('id', x.id, 'kind_code', x.kind,
    'match', case when x.seq is null then '{}'::jsonb else jsonb_build_object('seqs', jsonb_build_array(x.seq)) end,
    'firm_keys', to_jsonb(x.firms), 'published', ((now() at time zone 'Asia/Seoul')::date - x.pub)::text, 'added_at', now() + x.added))))
    from (values
      ('a-unsent', 'recall', '198500227', array['가상제약'], 1, interval '-1 day'), ('a-insp', 'inspection', null, array['가상제약'], 1, interval '-1 day'),
      ('a-past', 'recall', null, array['가상제약'], 40, interval '-40 days'),
      ('b-past', 'recall', '199900001', array['둘째제약'], 1, interval '-1 day'), ('b-insp', 'inspection', null, array['둘째제약'], 1, interval '1 minute'),
      ('b-after', 'recall', null, array['둘째제약'], 0, interval '1 minute'),
      ('both', 'action', null, array['가상제약', '둘째제약'], 1, interval '-1 day'),
      ('nokey', 'action', null, null, 1, interval '-1 day'), ('stranger', 'action', null, array['없는제약'], 1, interval '-1 day')
    ) x(id, kind, seq, firms, pub, added) $$;
set role authenticated;
select public.member_item_remove('company', array['셋째제약|13']);
select public.member_item_add('[{"kind":"company","key":"가상제약|11","label":"가상제약"}]');
reset role;
update public.member_item set created_at = now() - interval '30 days' where user_id = :'b' and kind = 'company';
set role authenticated;
select public.member_item_add('[{"kind":"company","key":"둘째제약|12","label":"둘째제약"}]');
reset role;
select public.t_is(public.t_seen(:'b'), 'a-past,b-insp,b-past,nokey,stranger', 'the other company keeps its unsent signals, the added one starts now');
select public.t_is((select m.starts from public.member_alert_inputs() m where m.user_id = :'b'),
  jsonb_build_object('198500227', (now() at time zone 'Asia/Seoul' - interval '30 days')::date, '199900001', (now() at time zone 'Asia/Seoul')::date), 'start of each product');
select public.t_is((select row_to_json(m)::text ~ '제약|firm_keys' from public.member_alert_inputs() m where m.user_id = :'b'), false, 'no company in the input of the mail');
-- 켠 때보다 앞서지는 않는다
update public.member_alert_pref set enabled_at = now() - interval '1 hour' where user_id = :'b';
select public.t_is(public.t_seen(:'b'), 'a-insp,a-past,a-unsent,b-insp,b-past,both,nokey,stranger', 'never before the mail was turned on');
set role authenticated;
select public.member_item_remove('company', array['둘째제약|12']);
reset role;
reset role;

-- 연결 뒤 실행과 예비 실행이 같은 날 모두 돌 때: 둘째는 줄을 잡지 못한다(발송 코드의 claim 과 같은 두 문장). 확실히 못 보낸 줄만 다시 잡는다.
create temp table claim_log (n integer);
grant all on claim_log to service_role;
set role service_role;
with w as (insert into public.member_alert_mail (user_id, day, status, keys, counts, items)
  values (:'b', '2027-01-05', 'sending', array['x|new'], '{}', '[]') on conflict do nothing returning 1) insert into claim_log select count(*) from w;
with w as (insert into public.member_alert_mail (user_id, day, status, keys, counts, items)
  values (:'b', '2027-01-05', 'sending', array['y|new'], '{}', '[]') on conflict do nothing returning 1) insert into claim_log select count(*) from w;
with w as (update public.member_alert_mail set status = 'sending' where user_id = :'b' and day = '2027-01-05' and status = 'failed' returning 1) insert into claim_log select count(*) from w;
select public.t_is((select array_agg(n order by ctid) from claim_log), array[1, 0, 0], 'second run of the day cannot claim');
select public.t_is((select keys from public.member_alert_mail where user_id = :'b' and day = '2027-01-05'), array['x|new'], 'first claim is kept');
reset role;

-- 9. 되돌리기 뒤에도 221 의 지우기가 돈다
\i :down
select public.t_is(to_regclass('public.member_alert_mail') is null and to_regclass('public.member_alert_pref') is null, true, 'rollback');
set role authenticated;
select set_config('request.jwt.claim.sub', :'b', false);
select public.t_is(public.member_data_clear(), 1, 'clear after rollback');
reset role;
\echo member_alert ok
