\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 106·113 위에 218 을 얹고 적용·다시 적용·되돌리기까지 본다. 문장은 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
end $$;

create table public.findings (
  finding_id text primary key, source text, finding_text text, cfr_refs jsonb, mfds_refs jsonb,
  ingested_at timestamptz not null default '2026-07-20');
create table public.axis_fix_backup (id bigserial primary key, table_name text not null, row_key text not null,
  column_name text not null, old_value text, new_value text, reason text not null, changed_at timestamptz not null default now());
\ir ../../web/migrations/106_finding_clause_edges.sql
\ir ../../web/migrations/113_finding_clause_from_text.sql

insert into public.findings (finding_id, source, finding_text, cfr_refs) values
  ('adv', 'FDA Warning Letter',
   'Your firm failed to test each component (21 CFR 211.84(d)(1) and 211.84(d)(2)). We strongly recommend engaging a consultant qualified as set forth in 21 CFR 211.34 to assist your firm.',
   '["21 CFR 211.84(d)(1)", "21 CFR 211.34"]'),
  ('sec', 'FDA 483', 'Compounding under section 503B of the FD&C Act.', '["section 503"]'),
  ('moved', 'FDA Warning Letter', 'Failure (21 CFR 211.22).', '["21 CFR 211.22", "21 CFR 211.25"]'),
  ('mfds', '식약처', '본문', '[]');
update public.findings set mfds_refs = '[]';
select public.grm_backfill_finding_clause();
select public.grm_backfill_finding_clause_text_since('-infinity');

do $$
begin
  if (select string_agg(finding_id || ':' || citation_key || citation_paragraph, ',' order by finding_id, citation_key, citation_paragraph)
        from public.finding_clause)
     <> 'adv:21 CFR 211.34,adv:21 CFR 211.84(d)(1),moved:21 CFR 211.22,moved:21 CFR 211.25,sec:21 USC 353'
  then raise exception '시작 엣지가 다르다: %', (select string_agg(finding_id || ':' || citation_key || citation_paragraph, ',') from public.finding_clause); end if;
end $$;

\ir ../../web/migrations/218_finding_cfr_refs_fix.sql

-- 매일 연결(113 경로)이 권고 문장의 211.34 를 읽지 않는다. 위반 문장의 조항은 그대로 읽는다.
do $$
begin
  if exists (select 1 from public.grm_text_citations('FDA Warning Letter',
       'We recommend you engage a consultant qualified as set forth in 21 CFR 211.34 to evaluate your operations.')) then
    raise exception '권고 문장을 읽었다'; end if;
  if (select string_agg(citation_key, ',') from public.grm_text_citations('FDA Warning Letter',
       'Your firm failed to establish a quality unit (21 CFR 211.22). Personnel lacked training (21 CFR 211.25(a)).'))
     <> '21 CFR 211.22,21 CFR 211.25' then raise exception '위반 문장 조항을 못 읽었다'; end if;
  if (select count(*) from public.grm_text_citations('EU GMP NCR (EudraGMDP)', 'Annex 1 consultant hire')) <> 1 then
    raise exception 'EU 분기가 바뀌었다'; end if;
end $$;

-- 뒤 글자를 살린 FD&C 조항은 제 U.S.C. 조항으로 잇는다(106 에서는 503A 가 대응표에 없어 아무 엣지도 없었다).
do $$
begin
  if (select string_agg(citation_key || citation_paragraph, ',' order by citation_key)
        from (select * from public.grm_parse_citation('section 503A(b)(1)') union all select * from public.grm_parse_citation('section 505G')
              union all select * from public.grm_parse_citation('section 506E') union all select * from public.grm_parse_citation('section 503B')) x)
     <> '21 USC 353a(b)(1),21 USC 353b,21 USC 355g,21 USC 356e' then raise exception '대응표가 다르다'; end if;
  if (select citation_key from public.grm_parse_citation('section 503')) <> '21 USC 353' then raise exception '503 이 바뀌었다'; end if;
end $$;

-- 'moved' 는 계획을 만든 뒤 값이 바뀌었다 → 건너뛴다.
update public.findings set cfr_refs = '["21 CFR 211.22"]' where finding_id = 'moved';
create table public.t_r as select public.grm_cfr_refs_fix_apply('[
  {"finding_id": "adv", "old": ["21 CFR 211.84(d)(1)", "21 CFR 211.34"], "new": ["21 CFR 211.84(d)(1)", "21 CFR 211.84(d)(2)"]},
  {"finding_id": "sec", "old": ["section 503"], "new": ["section 503B"]},
  {"finding_id": "moved", "old": ["21 CFR 211.22", "21 CFR 211.25"], "new": ["21 CFR 211.22"]}
]'::jsonb) as j;
do $$
begin
  if (select j from public.t_r) <> '{"plan": 3, "updated": 2, "skipped": 1, "edges_deleted": 2, "edges_inserted": 2, "skipped_ids": ["moved"]}'::jsonb then
    raise exception '적용 결과가 다르다: %', (select j from public.t_r); end if;
  if (select cfr_refs from public.findings where finding_id = 'adv') <> '["21 CFR 211.84(d)(1)", "21 CFR 211.84(d)(2)"]' then
    raise exception 'adv 조항칸'; end if;
  if (select cfr_refs from public.findings where finding_id = 'moved') <> '["21 CFR 211.22"]' then raise exception 'moved 를 건드렸다'; end if;
  if (select finding_text from public.findings where finding_id = 'adv') not like 'Your firm failed%' then raise exception '본문이 바뀌었다'; end if;
  -- 211.34·USC 353 은 지우고 211.84(d)(2)·USC 353b 를 더한다.
  if (select string_agg(finding_id || ':' || citation_key || citation_paragraph, ',' order by finding_id, citation_key, citation_paragraph)
        from public.finding_clause)
     <> 'adv:21 CFR 211.84(d)(1),adv:21 CFR 211.84(d)(2),moved:21 CFR 211.22,moved:21 CFR 211.25,sec:21 USC 353b'
  then raise exception '적용 뒤 엣지가 다르다: %', (select string_agg(finding_id || ':' || citation_key || citation_paragraph, ',') from public.finding_clause); end if;
  if (select count(*) from public.axis_fix_backup where reason = '218 cfr_refs') <> 6 then raise exception '기록 수가 다르다'; end if;
end $$;

-- 다시 적용해도 아무것도 바뀌지 않는다(old 가 더는 맞지 않는다).
create table public.t_r2 as select public.grm_cfr_refs_fix_apply('[{"finding_id": "adv", "old": ["21 CFR 211.84(d)(1)", "21 CFR 211.34"], "new": ["21 CFR 211.84(d)(1)"]}]'::jsonb) as j;
do $$ begin if ((select j from public.t_r2) ->> 'updated')::int <> 0 then raise exception '두 번 적용됐다'; end if; end $$;

-- 권한: 방문자는 못 부른다.
do $$
declare fn text;
begin
  foreach fn in array array['grm_without_advice(text)', 'grm_text_citations(text,text)', 'grm_cfr_refs_fix_apply(jsonb)', 'grm_parse_citation(text)'] loop
    if has_function_privilege('anon', 'public.' || fn, 'execute') or has_function_privilege('authenticated', 'public.' || fn, 'execute') then
      raise exception '% 이 열려 있다', fn; end if;
  end loop;
  if not has_function_privilege('service_role', 'public.grm_cfr_refs_fix_apply(jsonb)', 'execute') then
    raise exception '워크플로가 적용 함수를 못 부른다'; end if;
end $$;

-- 되돌리기
\ir ../../web/migrations/rollback/218_finding_cfr_refs_fix_down.sql
do $$
begin
  if (select cfr_refs from public.findings where finding_id = 'adv') <> '["21 CFR 211.84(d)(1)", "21 CFR 211.34"]' then raise exception 'adv 되돌림'; end if;
  if (select cfr_refs from public.findings where finding_id = 'sec') <> '["section 503"]' then raise exception 'sec 되돌림'; end if;
  if (select string_agg(finding_id || ':' || citation_key || citation_paragraph, ',' order by finding_id, citation_key, citation_paragraph)
        from public.finding_clause)
     <> 'adv:21 CFR 211.34,adv:21 CFR 211.84(d)(1),moved:21 CFR 211.22,moved:21 CFR 211.25,sec:21 USC 353'
  then raise exception '되돌린 엣지가 다르다'; end if;
  if exists (select 1 from public.axis_fix_backup) then raise exception '기록이 남았다'; end if;
  if to_regprocedure('public.grm_cfr_refs_fix_apply(jsonb)') is not null then raise exception '218 함수가 남았다'; end if;
  if exists (select 1 from public.grm_parse_citation('section 503A')) then raise exception '106 대응표로 돌아오지 않았다'; end if;
  if not exists (select 1 from public.grm_text_citations('FDA Warning Letter', 'a consultant qualified as set forth in 21 CFR 211.34')) then
    raise exception '113 본문으로 돌아오지 않았다'; end if;
end $$;
select 'finding_cfr_refs_fix: ok' as result;
