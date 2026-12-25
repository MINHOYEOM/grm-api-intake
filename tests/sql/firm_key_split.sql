\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB(PostgreSQL 17 이상)에서만 실행한다. 값은 업체명·FEI 를 빼고 지어낸 것이다.
create role anon; create role authenticated; create role service_role;
create function public.grm_normalize_firm_name(p_name text) returns text language sql immutable as $$
  select trim(regexp_replace(regexp_replace(regexp_replace(lower(coalesce(p_name, '')), '[.,]', '', 'g'),
    '\y(inc|llc|ltd|co|corp|corporation|company|limited|lp|llp|pvt|private|gmbh|sa|srl|dba)\y', '', 'g'), '\s+', ' ', 'g')) $$;
create table public.findings (finding_id text primary key, firm_name text, fei text, site_country text,
  firm_key text generated always as (public.grm_normalize_firm_name(firm_name)) stored);
create index idx_findings_firm_key on public.findings (firm_key);
create table public.fda_inspections (inspection_id text primary key, legal_name text, fei_number text, country_name text,
  firm_key text generated always as (public.grm_normalize_firm_name(legal_name)) stored);
create table public.firm_alias (alias_key text primary key, canonical_key text not null);
create table public.firm_watchlist (user_id int, firm_key text, firm_display text not null default '',
  created_at timestamptz not null default now(), primary key (user_id, firm_key));
create function public.t_cap() returns trigger language plpgsql as $$ begin
  if (select count(*) from public.firm_watchlist where user_id = new.user_id) >= 50 then raise exception 'cap'; end if;
  return new; end $$;
create trigger t_cap before insert on public.firm_watchlist for each row execute function public.t_cap();
create table public.finding_similar_member (finding_id text primary key, firm_key text);

insert into public.firm_alias values ('the wellness pharmacy', 'wellness pharmacy'), ('akorn ag', 'akorn');
insert into public.findings (finding_id, firm_name, fei, site_country) values
  ('us1', 'Delta Pharma, Inc.', '3004034796', 'United States'), ('us2', 'Delta Pharma Inc.', null, 'United States'),
  ('us3', 'Delta Pharma Inc', '3004034796', ''), ('ca1', 'Delta Pharma Inc.', null, 'Canada'),
  ('ar1', 'Custom Compounding Center', '3002401385', 'United States'),
  ('la1', 'Custom Compounding Center', '3009855773', 'United States'),
  ('plz1', 'PLZ Corp.', null, 'Canada'), ('plz2', 'PLZ Corp', '2027302', 'USA'), ('nul', null, null, null);
insert into public.fda_inspections (inspection_id, legal_name, fei_number, country_name) values
  ('1', 'Delta Pharma Inc.', '3003264747', 'Canada'), ('2', 'Delta Pharma, Inc.', '3004034796', 'United States');
insert into public.finding_similar_member select finding_id, firm_key from public.findings;
insert into public.firm_watchlist (user_id, firm_key) values (1, 'delta pharma'), (2, 'the wellness pharmacy'), (3, 'plz'), (4, 'delta pharma');
insert into public.firm_watchlist (user_id, firm_key) select 4, 'other ' || g from generate_series(1, 49) g;
create table public.t_before as select finding_id, firm_key from public.findings;

\ir ../../web/migrations/214_firm_key_split.sql
do $$ begin
  assert (select array_agg(finding_id || '=' || firm_key order by finding_id) from public.findings where firm_key ~ '\(')
       = array['ca1=delta pharma (canada)', 'la1=custom compounding center (los alamitos)'], '나뉜 행';
  assert not exists (select 1 from public.findings f join public.t_before b using (finding_id)
                      where f.finding_id not in ('ca1', 'la1') and f.firm_key is distinct from b.firm_key), '다른 행이 바뀜';
  assert (select firm_key from public.fda_inspections where inspection_id = '1') = 'delta pharma (canada)', '실사';
  assert (select firm_key from public.fda_inspections where inspection_id = '2') = 'delta pharma', '실사 미국';
  assert (select array_agg(alias_key) from public.firm_alias) = array['akorn ag'], '별칭';
  assert (select array_agg(user_id || ':' || firm_key order by user_id, firm_key) from public.firm_watchlist where user_id < 4)
       = array['1:delta pharma', '1:delta pharma (canada)', '2:the wellness pharmacy', '2:wellness pharmacy', '3:plz'], '관심 업체';
  assert (select count(*) from public.firm_watchlist where user_id = 4) = 50, '상한';
  assert (select count(*) from public.finding_similar_member m join public.findings f using (finding_id)
           where m.firm_key is distinct from f.firm_key) = 0, '비슷한 사례';
  assert exists (select 1 from pg_indexes where indexname = 'idx_findings_firm_key'), '색인';
end $$;
-- 새로 들어오는 행도 같은 규칙(수집이 쓰는 service_role 로). 공개 역할은 읽기만 된다.
grant select, insert on public.findings to service_role;
grant select on public.findings to anon;
set role service_role;
insert into public.findings (finding_id, firm_name, site_country) values ('ca2', 'Delta Pharma Inc.', 'Canada');
do $$ begin assert (select firm_key from public.findings where finding_id = 'ca2') = 'delta pharma (canada)'; end $$;
set role anon;
do $$ begin assert (select firm_key from public.findings where finding_id = 'ca2') = 'delta pharma (canada)'; end $$;
reset role;
do $$ begin
  assert not has_function_privilege('anon', 'public.grm_firm_key(text,text,text)', 'execute');
  assert not has_function_privilege('authenticated', 'public.grm_firm_key(text,text,text)', 'execute');
end $$;

delete from public.firm_watchlist where user_id = 1 and firm_key = 'delta pharma';
\ir ../../web/migrations/rollback/214_firm_key_split_down.sql
do $$ begin
  assert not exists (select 1 from public.findings f join public.t_before b using (finding_id) where f.firm_key is distinct from b.firm_key), '되돌리기';
  assert not exists (select 1 from public.finding_similar_member m join public.t_before b using (finding_id) where m.firm_key is distinct from b.firm_key);
  assert (select count(*) from public.firm_alias) = 2;
  assert (select array_agg(firm_key) from public.firm_watchlist where user_id = 1) = array['delta pharma'], '등록이 사라짐';
  assert to_regprocedure('public.grm_firm_key(text,text,text)') is null;
end $$;
\echo firm_key_split ok
