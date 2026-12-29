\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 229(캐나다 보고서의 시설 이름·도시). 값은 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
end $$;
create table public.raw_signals (raw_signal_id text primary key, source text, raw_json text);
create table public.findings (raw_signal_id text, finding_text_ko text default '지적', finding_language text default 'EN',
  scope_status text default 'ok', review_status text default 'accepted');
insert into public.raw_signals values
  ('a', 'Health Canada Inspection', '{"establishment_name":" Demo Gas Inc. ","city":"Sydney","province":"Nova Scotia"}'),
  ('b', 'Health Canada Inspection', '{"establishment_name":"Demo Gas Inc.","city":"Nepean","province":"N/A"}'),
  ('c', 'Health Canada Inspection', '{"establishment_name":"Hidden","city":"Barrie","province":"Ontario"}'),
  ('d', 'FDA 483', '{"establishment_name":"Other source","city":"Ripley"}'),
  ('e', 'Health Canada Inspection', '{"establishment_name":"No city","city":"","province":"Ontario"}'),
  ('f', 'Health Canada Inspection', '{"establishment_name":"Not asked","city":"London","province":"Ontario"}');
insert into public.findings (raw_signal_id) values ('a'), ('a'), ('b'), ('d'), ('e'), ('f');
insert into public.findings (raw_signal_id, review_status) values ('c', 'rejected');
insert into public.findings (raw_signal_id, finding_text_ko) values ('c', '');

\ir ../../web/migrations/229_firm_hc_sites.sql
\ir ../../web/migrations/229_firm_hc_sites.sql
do $$ begin
  assert public.firm_hc_sites(array['a', 'a', 'b', 'c', 'd', 'e', 'zzz']) =
    '{"a": {"name": "Demo Gas Inc.", "city": "Sydney", "state": "Nova Scotia"}, "b": {"name": "Demo Gas Inc.", "city": "Nepean", "state": ""}}',
    'only public Canadian documents with a city: ' || public.firm_hc_sites(array['a', 'a', 'b', 'c', 'd', 'e', 'zzz'])::text;
  assert public.firm_hc_sites(array[]::text[]) = '{}' and public.firm_hc_sites(null) = '{}', 'empty';
  assert has_function_privilege('anon', 'public.firm_hc_sites(text[])', 'execute'), 'anon';
  assert not has_table_privilege('anon', 'public.raw_signals', 'select'), 'raw table stays closed';
end $$;
\ir ../../web/migrations/rollback/229_firm_hc_sites_down.sql
do $$ begin assert to_regprocedure('public.firm_hc_sites(text[])') is null, 'rollback'; end $$;
