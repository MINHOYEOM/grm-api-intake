\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 실서비스 SQL Editor에 붙이지 않는다.
-- 201_findings_supersede_recall.sql — 식약처 회수 옛 판 '대체됨' 계약 시험(2026-12-23).
begin;
create role anon;
create role authenticated;
create role service_role bypassrls;
create table public.findings (
  finding_id text primary key, raw_signal_id text not null, source text not null default 'MFDS',
  finding_text text not null, finding_language text, review_status text not null,
  finding_text_ko text not null default '', translation_method text not null default '',
  scope_status text not null default 'ok',
  constraint findings_scope_status_chk check (scope_status in ('ok', 'non_pharma', 'fragment'))
);
create table public.raw_signals (
  raw_signal_id text primary key, document_id text, source text, source_kind text, raw_json text
);
grant usage on schema public to service_role;
grant select, insert, update on public.findings to service_role;
grant select on public.raw_signals to service_role;
-- Supabase 처럼 새 함수에 anon·authenticated 실행 권한이 기본으로 붙게 한다 — migration 의 명시 revoke 를 시험한다.
alter default privileges in schema public grant execute on functions to anon, authenticated;

create function public.t_assert(ok boolean, message text) returns void language plpgsql as $$
begin if ok is distinct from true then raise exception 'assertion failed: %', message; end if; end $$;
create function public.t_why(res jsonb) returns text language sql as $$ select res->'items'->0->>'why' $$;

-- 같은 품목 원천 칸
-- old/new: 같은 회수(회수명령일 1일 차이), 사유만 다름 · far: 같은 품목 다른 회수(30일 차이)
-- other: 다른 제품 · fda: 식약처 회수가 아닌 문서 · bad: 원문 JSON 깨짐 · pend: 새 판이 번역 대기
insert into public.raw_signals values
  ('r-old',  'recall-old',  'MFDS', 'recall-quality',
   '{"ENTRPS":"(주)가","PRDUCT":"제품A","ITEM_SEQ":"1","STD_CD":"88","RECALL_COMMAND_DATE":"20261207","RTRVL_RESN":"자진회수"}'),
  ('r-new',  'recall-new',  'MFDS', 'recall-quality',
   '{"ENTRPS":"(주)가","PRDUCT":"제품A","ITEM_SEQ":"1","STD_CD":"88","RECALL_COMMAND_DATE":"20261208","RTRVL_RESN":"상세 사유"}'),
  ('r-far',  'recall-far',  'MFDS', 'recall-quality',
   '{"ENTRPS":"(주)가","PRDUCT":"제품A","ITEM_SEQ":"1","STD_CD":"88","RECALL_COMMAND_DATE":"20261107","RTRVL_RESN":"다른 회수"}'),
  ('r-other','recall-other','MFDS', 'recall-quality',
   '{"ENTRPS":"(주)가","PRDUCT":"제품B","ITEM_SEQ":"2","STD_CD":"89","RECALL_COMMAND_DATE":"20261208","RTRVL_RESN":"상세"}'),
  ('r-seq',  'recall-seq',  'MFDS', 'recall-quality',
   '{"ENTRPS":"(주)가","PRDUCT":"제품A","ITEM_SEQ":"9","STD_CD":"88","RECALL_COMMAND_DATE":"20261208","RTRVL_RESN":"상세"}'),
  ('r-prd',  'recall-prd',  'MFDS', 'recall-quality',
   '{"ENTRPS":"(주)가","PRDUCT":"제품A2","ITEM_SEQ":"1","STD_CD":"88","RECALL_COMMAND_DATE":"20261208","RTRVL_RESN":"상세"}'),
  ('r-ent',  'recall-ent',  'MFDS', 'recall-quality',
   '{"ENTRPS":"(주)나","PRDUCT":"제품A","ITEM_SEQ":"1","STD_CD":"88","RECALL_COMMAND_DATE":"20261208","RTRVL_RESN":"상세"}'),
  ('r-std',  'recall-std',  'MFDS', 'recall-quality',
   '{"ENTRPS":"(주)가","PRDUCT":"제품A","ITEM_SEQ":"1","STD_CD":"99","RECALL_COMMAND_DATE":"20261208","RTRVL_RESN":"상세"}'),
  ('r-fda',  'wl-1',        'FDA Warning Letter', 'CDER', '{}'),
  ('r-bad',  'recall-bad',  'MFDS', 'recall-quality', 'not json'),
  ('r-pend', 'recall-pend', 'MFDS', 'recall-quality',
   '{"ENTRPS":"(주)가","PRDUCT":"제품A","ITEM_SEQ":"1","STD_CD":"88","RECALL_COMMAND_DATE":"20261208","RTRVL_RESN":"번역 대기"}');
insert into public.findings(finding_id, raw_signal_id, finding_text, finding_language, review_status, finding_text_ko, translation_method, scope_status) values
  ('f-old',  'r-old',  '자진회수', 'KO', 'accepted', '', '', 'ok'),
  ('f-old2', 'r-old',  '반려된 문장', 'KO', 'rejected', '', '', 'ok'),
  ('f-new',  'r-new',  '상세 사유', 'KO', 'accepted', '', '', 'ok'),
  ('f-far',  'r-far',  '다른 회수', 'KO', 'accepted', '', '', 'ok'),
  ('f-oth',  'r-other','상세', 'KO', 'accepted', '', '', 'ok'),
  ('f-seq',  'r-seq',  '상세', 'KO', 'accepted', '', '', 'ok'),
  ('f-prd',  'r-prd',  '상세', 'KO', 'accepted', '', '', 'ok'),
  ('f-ent',  'r-ent',  '상세', 'KO', 'accepted', '', '', 'ok'),
  ('f-std',  'r-std',  '상세', 'KO', 'accepted', '', '', 'ok'),
  ('f-fda',  'r-fda',  'Your firm', 'EN', 'accepted', '번역', 'llm_assisted', 'ok'),
  ('f-bad',  'r-bad',  '깨짐', 'KO', 'accepted', '', '', 'ok'),
  ('f-pend', 'r-pend', 'Pending', 'EN', 'needs_review', '', '', 'ok'),
  ('f-np',   'r-old',  '범위 밖', 'KO', 'accepted', '', '', 'non_pharma');

\ir ../../web/migrations/166_findings_superseded.sql
\ir ../../web/migrations/201_findings_supersede_recall.sql

-- 권한: 기존 숨김 함수와 같게 — anon·authenticated 실행 불가, service_role 만
select public.t_assert(not has_function_privilege('anon','public.grm_findings_supersede_recall(jsonb,text,boolean)','EXECUTE'), 'anon cannot run');
select public.t_assert(not has_function_privilege('authenticated','public.grm_findings_supersede_recall(jsonb,text,boolean)','EXECUTE'), 'authenticated cannot run');
select public.t_assert(has_function_privilege('service_role','public.grm_findings_supersede_recall(jsonb,text,boolean)','EXECUTE'), 'service_role can run');
select public.t_assert((select count(*) from pg_proc where proname = 'grm_findings_supersede_recall') = 1, 'single overload');
-- 166 함수는 그대로(이 migration 은 가산만)
select public.t_assert((select count(*) from pg_proc where proname = 'grm_findings_supersede') = 1, '166 function untouched');

set local role service_role;

-- 1) 기본은 미리보기 — 쓰기 0, 판정만
select public.t_assert(
  (select (public.grm_findings_supersede_recall(
     '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"]}]'::jsonb, 'test')
     ->>'would_supersede')::int) = 1, 'preview counts');
select public.t_assert((select scope_status from public.findings where finding_id='f-old') = 'ok', 'preview writes nothing');
-- 제조번호 칸이 없으니 두 판의 사유·날짜를 사람에게 돌려준다
select public.t_assert(
  (select r->'items'->0->>'lot_check' = 'no_lot_field'
      and r->'items'->0->'old'->>'reason' = '자진회수' and r->'items'->0->'keep'->>'reason' = '상세 사유'
      and r->'items'->0->'old'->>'recall_date' = '20261207' and r->'items'->0->'keep'->>'recall_date' = '20261208'
     from (select public.grm_findings_supersede_recall(
       '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"]}]'::jsonb, 'test') r) x),
  'both versions shown for human lot check');
-- 서로 가리키는 명단(A→B, B→A): 미리보기에서도 둘 다 처음부터 건너뛴다(적용 때만 막히는 일 없음)
select public.t_assert(
  (select (r->>'would_supersede')::int = 0
      and r->'items'->0->>'why' = 'bad_superseded_by' and r->'items'->1->>'why' = 'bad_superseded_by'
     from (select public.grm_findings_supersede_recall(
       '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"]},
         {"finding_id":"f-new","raw_signal_id":"r-new","keep_raw_signal_id":"r-old","superseded_by":["f-old"]}]'::jsonb, 'test') r) x),
  'mutual list skipped in preview');
select public.t_assert(
  (select (public.grm_findings_supersede_recall(
       '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"]},
         {"finding_id":"f-new","raw_signal_id":"r-new","keep_raw_signal_id":"r-old","superseded_by":["f-old"]}]'::jsonb, 'test', true)
     ->>'superseded')::int) = 0, 'mutual list skipped on apply');
select public.t_assert((select count(*) from public.findings where scope_status = 'superseded') = 0, 'mutual list wrote nothing');
select public.t_assert((select count(*) from public.findings_supersessions) = 0, 'preview records nothing');
select public.t_assert(
  (public.grm_findings_supersede_recall(
     '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"]}]'::jsonb, 'test')
     ->>'apply')::boolean = false, 'preview flag reported');

-- 2) 건너뜀 사유 — 하나라도 아니면 숨기지 않는다
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"nope","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"]}]', 't', true)) = 'not_found', 'not_found');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-new","keep_raw_signal_id":"r-new","superseded_by":["f-new"]}]', 't', true)) = 'raw_signal_mismatch', 'raw mismatch');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-np","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"]}]', 't', true)) = 'not_ok:non_pharma', 'not ok untouched');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-old","superseded_by":["f-old2"]}]', 't', true)) = 'bad_keep_raw_signal', 'same document');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","superseded_by":["f-new"]}]', 't', true)) = 'bad_keep_raw_signal', 'keep missing');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-zzz","superseded_by":["f-new"]}]', 't', true)) = 'keep_raw_missing', 'keep raw missing');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-fda","superseded_by":["f-fda"]}]', 't', true)) = 'not_mfds_recall', 'not mfds recall');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-bad","superseded_by":["f-bad"]}]', 't', true)) = 'raw_json_invalid', 'bad json');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-other","superseded_by":["f-oth"]}]', 't', true)) = 'not_same_item', 'other product');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-seq","superseded_by":["f-seq"]}]', 't', true)) = 'not_same_item', 'other item code');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-prd","superseded_by":["f-prd"]}]', 't', true)) = 'not_same_item', 'product name only differs');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-ent","superseded_by":["f-ent"]}]', 't', true)) = 'not_same_item', 'firm only differs');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-std","superseded_by":["f-std"]}]', 't', true)) = 'not_same_item', 'standard code only differs');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-far","superseded_by":["f-far"]}]', 't', true)) = 'not_same_recall', 'repeat recall');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":[]}]', 't', true)) = 'bad_superseded_by', 'empty replacement');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-old"]}]', 't', true)) = 'bad_superseded_by', 'self replacement');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-far"]}]', 't', true)) = 'superseded_by_missing', 'replacement in other doc');
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-pend","superseded_by":["f-pend"]}]', 't', true)) = 'replacement_not_public', 'replacement not public');
select public.t_assert((select count(*) from public.findings where scope_status = 'superseded') = 0, 'skips wrote nothing');
select public.t_assert((select count(*) from public.findings_supersessions) = 0, 'skips recorded nothing');

-- 3) 적용 — 숨기고 기록, 사람 결정 칸은 그대로
select public.t_assert(
  (select (public.grm_findings_supersede_recall(
     '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"],"reason":"원천에서 사라짐"}]'::jsonb,
     'test', true)->>'superseded')::int) = 1, 'applied');
select public.t_assert((select scope_status from public.findings where finding_id='f-old') = 'superseded', 'hidden');
select public.t_assert((select review_status from public.findings where finding_id='f-old') = 'accepted', 'review kept');
select public.t_assert((select scope_status from public.findings where finding_id='f-new') = 'ok', 'keep row untouched');
select public.t_assert((select scope_status from public.findings where finding_id='f-old2') = 'ok', 'sibling row untouched');
select public.t_assert((select prev_scope_status || '|' || raw_signal_id || '|' || reason || '|' || changed_by
                          from public.findings_supersessions where finding_id='f-old')
                       = 'ok|r-old|recall_old_version:r-new 원천에서 사라짐|test', 'recorded');
select public.t_assert((select superseded_by from public.findings_supersessions where finding_id='f-old') = '["f-new"]'::jsonb, 'replacement recorded');

-- 4) 다시 불러도 멱등
select public.t_assert(public.t_why(public.grm_findings_supersede_recall(
  '[{"finding_id":"f-old","raw_signal_id":"r-old","keep_raw_signal_id":"r-new","superseded_by":["f-new"]}]', 't', true)) = 'not_ok:superseded', 'idempotent');

-- 5) 되돌리기(166 함수 그대로) — 이전 값으로, 기록 삭제
select public.t_assert((select (public.grm_findings_unsupersede(array['f-old'])->>'restored')::int) = 1, 'restored');
select public.t_assert((select scope_status from public.findings where finding_id='f-old') = 'ok', 'visible again');
select public.t_assert((select count(*) from public.findings_supersessions) = 0, 'record removed');

reset role;
-- 6) 배열이 아니면 예외
do $$ begin
  perform public.grm_findings_supersede_recall('{}'::jsonb);
  raise exception 'should have failed';
exception when others then
  if sqlerrm not like '%배열%' then raise; end if;
end $$;

rollback;
