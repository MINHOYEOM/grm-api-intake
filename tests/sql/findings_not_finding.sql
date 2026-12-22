\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 실서비스 SQL Editor에 붙이지 않는다.
-- 183_findings_not_finding.sql — '지적 아님' 표식 계약 시험(2026-12-10). 166 을 먼저 적용한 상태에서 돈다.
begin;
create role anon;
create role authenticated;
create role service_role bypassrls;
create table public.findings (
  finding_id text primary key, raw_signal_id text not null, source text not null default 'FDA Warning Letter',
  finding_text text not null, finding_language text, review_status text not null,
  finding_text_ko text not null default '', translation_method text not null default '',
  scope_status text not null default 'ok',
  constraint findings_scope_status_chk check (scope_status in ('ok', 'non_pharma', 'fragment'))
);
grant usage on schema public to service_role;
grant select, insert, update on public.findings to service_role;

create function public.t_assert(ok boolean, message text) returns void language plpgsql as $$
begin if ok is distinct from true then raise exception 'assertion failed: %', message; end if; end $$;

-- r1: 각주 fn1 · 위반 v1(공개) / r2: 각주 fn2 하나뿐(다른 공개 행 없음) / r3: 각주 fn3·fn4 + 반려 행만
-- r4: 이미 범위 밖 fn5
insert into public.findings(finding_id, raw_signal_id, finding_text, finding_language, review_status, finding_text_ko, translation_method, scope_status) values
  ('fn1','r1','Specifically, FDA determined that chloroquine …','EN','accepted','각주 번역','llm_assisted','ok'),
  ('v1','r1','1. Your firm sold unapproved drugs','EN','accepted','위반','llm_assisted','ok'),
  ('fn2','r2','5 These substances are also not eligible …','EN','accepted','각주','llm_assisted','ok'),
  ('fn3','r3','Footnote A','EN','accepted','각주 A','llm_assisted','ok'),
  ('fn4','r3','Footnote B','EN','accepted','각주 B','llm_assisted','ok'),
  ('rj3','r3','Rejected row','EN','rejected','반려','llm_assisted','ok'),
  ('fn5','r4','Food footnote','EN','accepted','식품','llm_assisted','non_pharma'),
  ('v4','r4','1. Public','EN','accepted','공개','llm_assisted','ok');

\ir ../../web/migrations/166_findings_superseded.sql
\ir ../../web/migrations/183_findings_not_finding.sql
\ir ../../web/migrations/194_findings_exclude_allow_last.sql

-- 제약·권한
select public.t_assert(pg_get_constraintdef((select oid from pg_constraint where conname='findings_scope_status_chk')) like '%not_finding%', 'constraint allows not_finding');
select public.t_assert(pg_get_constraintdef((select oid from pg_constraint where conname='findings_scope_status_chk')) like '%superseded%', 'constraint keeps superseded');
select public.t_assert((select relrowsecurity from pg_class where oid='public.findings_exclusions'::regclass), 'RLS enabled');
select public.t_assert(not has_table_privilege('anon','public.findings_exclusions','SELECT'), 'anon cannot read exclusions');
select public.t_assert(not has_function_privilege('anon','public.grm_findings_exclude(jsonb,text)','EXECUTE'), 'anon cannot exclude');
select public.t_assert(not has_function_privilege('authenticated','public.grm_findings_exclude(jsonb,text)','EXECUTE'), 'authenticated cannot exclude');
select public.t_assert(not has_function_privilege('anon','public.grm_findings_unexclude(text[])','EXECUTE'), 'anon cannot unexclude');
select public.t_assert(has_function_privilege('service_role','public.grm_findings_exclude(jsonb,text)','EXECUTE'), 'service_role can exclude');

-- 1) 정상 숨김 — 기록·이전 값·번역 칸 보존
select public.t_assert(
  (select (public.grm_findings_exclude(
     '[{"finding_id":"fn1","expected_raw_signal_id":"r1","reason":"footnote_after_signature"}]'::jsonb, 'test')->>'excluded')::int) = 1,
  'fn1 excluded');
select public.t_assert((select scope_status from public.findings where finding_id='fn1') = 'not_finding', 'fn1 hidden');
select public.t_assert((select finding_text_ko from public.findings where finding_id='fn1') = '각주 번역', 'ko untouched');
select public.t_assert((select review_status from public.findings where finding_id='fn1') = 'accepted', 'review untouched');
select public.t_assert((select prev_scope_status from public.findings_exclusions where finding_id='fn1') = 'ok', 'prev recorded');

-- 2) 서한의 마지막 공개 행은 숨기지 않는다(묶음 안의 다른 행·반려 행은 '남는 공개 행'으로 치지 않는다)
select public.t_assert(
  (select public.grm_findings_exclude('[{"finding_id":"fn2","reason":"footnote"}]'::jsonb, 'test')->'skipped'->0->>'why') = 'no_other_public_row',
  'last public row kept');
select public.t_assert(
  (select (public.grm_findings_exclude('[{"finding_id":"fn3","reason":"footnote"},{"finding_id":"fn4","reason":"footnote"}]'::jsonb, 'test')->>'excluded')::int) = 0,
  'batch cannot empty a letter');

-- 3) 사유 없음·raw_signal 불일치·범위 밖·없는 행
select public.t_assert(
  (select public.grm_findings_exclude('[{"finding_id":"v1"}]'::jsonb, 'test')->'skipped'->0->>'why') = 'no_reason', 'reason required');
select public.t_assert(
  (select public.grm_findings_exclude('[{"finding_id":"v1","expected_raw_signal_id":"r9","reason":"x"}]'::jsonb, 'test')->'skipped'->0->>'why') = 'raw_signal_mismatch',
  'raw_signal mismatch');
select public.t_assert(
  (select public.grm_findings_exclude('[{"finding_id":"fn5","reason":"x"}]'::jsonb, 'test')->'skipped'->0->>'why') = 'not_ok:non_pharma',
  'non_pharma untouched');
select public.t_assert(
  (select public.grm_findings_exclude('[{"finding_id":"nope","reason":"x"}]'::jsonb, 'test')->'skipped'->0->>'why') = 'not_found',
  'missing row');

-- 4) 멱등 — 이미 not_finding
select public.t_assert(
  (select public.grm_findings_exclude('[{"finding_id":"fn1","reason":"x"}]'::jsonb, 'test')->'skipped'->0->>'why') = 'not_ok:not_finding',
  'idempotent');

-- 5) 되돌리기
select public.t_assert((select (public.grm_findings_unexclude(array['fn1'])->>'restored')::int) = 1, 'restored one');
select public.t_assert((select scope_status from public.findings where finding_id='fn1') = 'ok', 'fn1 visible again');
select public.t_assert((select count(*) from public.findings_exclusions) = 0, 'record removed');

-- 6) 166 함수는 not_finding 행을 대체 대상으로 받지 않는다(둘이 섞이지 않는다)
update public.findings set scope_status = 'not_finding' where finding_id = 'fn1';
select public.t_assert(
  (select public.grm_findings_supersede('[{"finding_id":"fn1","raw_signal_id":"r1","superseded_by":["v1"]}]'::jsonb, 'test')->'skipped'->0->>'why') = 'not_ok:not_finding',
  'supersede leaves not_finding alone');

-- 7) 194 — allow_last_public_row: 플래그가 있을 때만 문서의 마지막 공개 행도 숨긴다(기본은 183 과 같다)
select public.t_assert(
  (select public.grm_findings_exclude('[{"finding_id":"fn2","reason":"x"}]'::jsonb, 'test')->'skipped'->0->>'why') = 'no_other_public_row',
  '194 default keeps last public row');
select public.t_assert(
  (select (public.grm_findings_exclude('[{"finding_id":"fn2","reason":"x","allow_last_public_row":true}]'::jsonb, 'test')->>'excluded')::int) = 1,
  '194 opt-in hides last public row');
select public.t_assert((select scope_status from public.findings where finding_id='fn2') = 'not_finding', 'fn2 hidden');
select public.t_assert((select (public.grm_findings_unexclude(array['fn2'])->>'restored')::int) = 1, 'fn2 restored');
select public.t_assert((select scope_status from public.findings where finding_id='fn2') = 'ok', 'fn2 visible again');

rollback;
