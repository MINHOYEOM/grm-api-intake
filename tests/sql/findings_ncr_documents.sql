\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 213_findings_ncr_documents.sql — 공개 범위·칸·권한·되돌리기.
begin;
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
create table public.raw_signals (raw_signal_id text primary key, document_id text, source text, raw_json text not null);
create table public.findings (finding_id text primary key, raw_signal_id text, finding_text_ko text not null default '',
  finding_language text, review_status text not null, scope_status text not null default 'ok');
alter table public.raw_signals enable row level security;
create function public.t_assert(ok boolean, message text) returns void language plpgsql as $$
begin if ok is distinct from true then raise exception 'assertion failed: %', message; end if; end $$;

insert into public.raw_signals values
  ('r1','100','EU GMP NCR (EudraGMDP)','{"ncr_nature":"N1","ncr_action":"A1","ncr_additional":"X1","ncr_items":[{"no":1}],"etc":"비공개"}'),
  ('r2','M 2','MHRA GMP NCR','{"ncr_nature":"N2","ncr_additional":"제한사항"}'),
  ('r3','300','EU GMP NCR (EudraGMDP)','{"ncr_nature":"번역 전"}'),
  ('r4','400','EU GMP NCR (EudraGMDP)','{"ncr_nature":"반려"}'),
  ('r5','500','EU GMP NCR (EudraGMDP)','{"ncr_nature":"숨김"}'),
  ('r6','600','FDA 483','{"ncr_nature":"다른 소스"}');
insert into public.findings values
  ('f1','r1','공개','EN','accepted','ok'), ('f1b','r1','옛 줄','EN','accepted','superseded'),
  ('f2','r2','공개','EN','accepted','ok'), ('f3','r3','','EN','accepted','ok'),
  ('f4','r4','반려','EN','rejected','ok'), ('f5','r5','숨김','EN','accepted','superseded'),
  ('f6','r6','공개','EN','accepted','ok');

\ir ../../web/migrations/213_findings_ncr_documents.sql

set local role anon;
select public.t_assert((select array_agg(raw_signal_id order by raw_signal_id) from public.findings_ncr_documents()) = array['r1','r2'], 'public documents only, once each');
select public.t_assert((select ncr_nature || ncr_action || ncr_additional from public.findings_ncr_documents() where document_id='100') = 'N1A1X1', 'text columns');
select public.t_assert((select jsonb_array_length(ncr_items) from public.findings_ncr_documents() where document_id='100') = 1, 'items');
select public.t_assert((select ncr_additional is null from public.findings_ncr_documents() where document_id='M 2'), 'MHRA restrictions not exposed');
reset role;

\ir ../../web/migrations/rollback/213_findings_ncr_documents_down.sql
select public.t_assert(to_regprocedure('public.findings_ncr_documents()') is null, 'rollback drops the function');
rollback;
