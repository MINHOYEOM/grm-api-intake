-- 249 표적 시험: 권한·후보가 새지 않음·겹친 허가 묶기·개수·쪽 상한·시그널 갈래·되돌리기. 빈 DB 에서 247 없이 돈다. 회사는 모두 가상이다.
\set ON_ERROR_STOP on
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
create table public.mfds_permit_item (entp_key text, entp_eng_name text, cancel_name text);
create table public.raw_signals (raw_signal_id text primary key, source text, document_id text, published_date text, title text, firm_name text, official_url text, raw_json text);
create table public.firm_event (event_id text primary key, event_kind text, event_date date, occurred_on date, fei text, firm_name text, country_key text, match_basis text, source_ref text, doc_id text);
create table public.fda_inspections (inspection_id text, fei_number text, legal_name text, city text, state text, inspection_end_date date);
create table public.findings (finding_id text, cfr_refs jsonb, raw_signal_id text, scope_status text, review_status text, finding_text_ko text, finding_language text);
create table public.firm_site_link (source_ref text, fei text, kind text, basis text, only_site boolean);
create table public.import_alert_listing (alert_no text, firm_key text, firm_name text, country text, city text, firm_published date, active boolean, last_seen date);
\ir ../../web/migrations/246_foreign_permit_store.sql
\ir ../../web/migrations/249_foreign_member_read.sql
\ir ../../web/migrations/249_foreign_member_read.sql

-- 이름 규칙: 왼쪽 표기 → 열쇠. tests/test_foreign_member_read.py 가 같은 표를 파이썬 holder_key 로도 본다.
do $$
declare x record;
begin
  for x in select * from (values
    ('ACME PHARM CO., LTD', 'acme pharm co ltd'),
    ('Acme Pharm. Co.,Ltd.', 'acme pharm co ltd'),
    ('Acme Pharmaceutical Company Limited', 'acme pharmaceutical co ltd'),
    ('Acme & Sons, Incorporated', 'acme and sons inc'),
    ('Acme S.A.', 'acme sa'),
    ('Acme S.r.l.', 'acme srl'),
    ('Acme U.S.A. Corporation', 'acme usa corp'),
    ('Dr. Acme''s Labs a.b.c', 'dr acmes labs ab c'),
    ('  ACME_EU  B.V. ', 'acme_eu bv'),
    ('Companyon Limitedia', 'companyon limitedia'),
    ('', '')) v(name, key) loop
    assert public.foreign_holder_key(x.name) = x.key, x.name || ' → ' || public.foreign_holder_key(x.name);
  end loop;
end $$;

insert into public.mfds_permit_item values ('가', 'Acme, Inc.', '정상'), ('가', 'Acme, Inc.', '정상'), ('가', 'Acme, Inc.', '취하');
set role service_role;
select public.foreign_permit_upsert('[
  {"source":"us_ndc","product_key":"1-1","country":"US","permit_no":"ANDA000001","product_name":"Alpha","holder_name":"Acme, Inc.","holder_key":"acme inc","ingr_names":["A"],"ingr_strengths":["1 mg"],"ingr_ids":["U1"],"is_active":true,"is_original_packager":true,"source_ref":"set-1","packages":["10 VIAL (1-1-1)"],"content_sha":"a"},
  {"source":"us_drugsfda","product_key":"ANDA000001-001","country":"US","permit_no":"ANDA000001","product_name":"Alpha","holder_name":"ACME","holder_key":"acme","is_active":true,"source_ref":"ANDA000001","permit_date":"2001-02-03","content_sha":"b"},
  {"source":"us_ndc","product_key":"1-2#abc123","country":"US","permit_no":"M012","product_name":"Beta","holder_name":"Acme, Inc.","holder_key":"acme inc","is_active":true,"is_original_packager":true,"source_ref":"set-2","content_sha":"c"},
  {"source":"us_ndc","product_key":"1-3","country":"US","permit_no":"ANDA000009","product_name":"Gamma","holder_name":"Acme, Inc.","holder_key":"acme inc","is_active":true,"is_original_packager":false,"source_ref":"set-3","content_sha":"d"},
  {"source":"us_ndc","product_key":"5-1","country":"US","permit_no":"ANDA000001","product_name":"Alpha","holder_name":"Acme USA LLC","holder_key":"acme usa llc","is_active":true,"is_original_packager":true,"source_ref":"set-5","content_sha":"e"},
  {"source":"us_ndc","product_key":"5-2","country":"US","permit_no":"ANDA000005","product_name":"Delta","holder_name":"Acme USA LLC","holder_key":"acme usa llc","is_active":true,"is_original_packager":true,"source_ref":"set-6","content_sha":"f"},
  {"source":"us_drugsfda","product_key":"ANDA000007-001","country":"US","permit_no":"ANDA000007","product_name":"Old","holder_name":"ACME","holder_key":"acme","is_active":false,"status_raw":"Discontinued","source_ref":"ANDA000007","content_sha":"g"},
  {"source":"us_ndc","product_key":"8-1","country":"US","permit_no":"ANDA000008","product_name":"SecretCandidate","holder_name":"Acme Maybe Inc","holder_key":"acme maybe inc","is_active":true,"is_original_packager":true,"source_ref":"set-8","content_sha":"h"},
  {"source":"us_ndc","product_key":"9-1","country":"US","permit_no":"ANDA000010","product_name":"SecretRejected","holder_name":"Acme Not Inc","holder_key":"acme not inc","is_active":true,"is_original_packager":true,"source_ref":"set-9","content_sha":"i"},
  {"source":"us_ndc","product_key":"9-2","country":"US","permit_no":"ANDA000011","product_name":"SecretEnded","holder_name":"Acme Sold Inc","holder_key":"acme sold inc","is_active":true,"is_original_packager":true,"source_ref":"set-10","content_sha":"j"},
  {"source":"eu_ema","product_key":"EMEA/1","country":"EU","permit_no":"EMEA/1","product_name":"Epsilon","holder_name":"Acme EU B.V.","holder_key":"acme eu bv","is_active":true,"source_ref":"https://example.test/e1","content_sha":"k"}]', '2026-12-31');
select public.foreign_permit_finish('us_ndc', '2026-12-31', '2026-12-29', 8), public.foreign_permit_finish('us_drugsfda', '2026-12-31', '2026-12-29', 2),
       public.foreign_permit_finish('eu_ema', '2026-12-31', '2026-12-30', 1);
insert into public.foreign_firm_link values
  ('가', 'US', 'acme inc', 'same_company', 'auto', 'exact_name', null, '2026-12-31', null),
  ('가', 'US', 'acme', 'same_company', 'confirmed', 'SECRETBASIS', 'https://secret.test/1', '2026-12-31', null),
  ('가', 'US', 'acme usa llc', 'affiliate', 'confirmed', 'SECRETBASIS', 'https://secret.test/2', '2026-12-31', null),
  ('가', 'EU', 'acme eu bv', 'parent_group', 'confirmed', 'SECRETBASIS', 'https://secret.test/3', '2026-12-31', null),
  ('가', 'US', 'acme maybe inc', 'affiliate', 'candidate', 'SECRETBASIS', 'https://secret.test/4', '2026-12-31', null),
  ('가', 'US', 'acme not inc', 'same_company', 'rejected', 'SECRETBASIS', 'https://secret.test/5', '2026-12-31', null),
  ('가', 'US', 'acme sold inc', 'affiliate', 'confirmed', 'SECRETBASIS', 'https://secret.test/6', '2026-12-31', '2026-01-01');
insert into public.foreign_maker_site values ('111', 'Acme Plant', '가', 'confirmed', 'SECRETBASIS', 'https://secret.test/7', '2026-12-31'),
  ('222', 'SecretPlant', '가', 'rejected', 'SECRETBASIS', null, '2026-12-31');
insert into public.foreign_permit_maker (label_id, product_code, maker_id, maker_name, roles, basis, product_name, permit_no, rx_otc, label_firm, label_firm_key, label_date, first_seen) values
  ('L1', '7-1', '111', 'Acme Plant', '{manufacture}', 'label_field', 'Zeta', 'NDA000070', 'rx', 'Seller', 'seller', '2026-01-01', '2026-12-31'),
  ('L2', '7-2', '222', 'SecretPlant', '{manufacture}', 'label_field', 'SecretMade', 'NDA000071', 'rx', 'Seller', 'seller', '2026-01-01', '2026-12-31');
reset role;
insert into public.raw_signals values
  ('r1', 'OpenFDA Recall', 'D-1', '2026-06-01', 'own ndc', 'Acme, Inc.', 'u', '{"classification":"Class II","reason_for_recall":"cGMP","code_info":"Lot 1","more_code_info":"","openfda":{"product_ndc":["1-1","77-7"],"application_number":["ANDA000001"]}}'),
  ('r2', 'OpenFDA Recall', 'D-2', '2026-06-02', 'other firm under own permit', 'Repack LLC', 'u', '{"openfda":{"product_ndc":["66-6"],"application_number":["ANDA000001"]}}'),
  ('r3', 'OpenFDA Recall', 'D-3', '2026-06-03', 'permit held by someone else', 'Repack LLC', 'u', '{"openfda":{"product_ndc":["66-7"],"application_number":["ANDA000009"]}}'),
  ('r4', 'OpenFDA Recall', 'D-4', '2026-06-04', 'no number, same name', 'ACME INC', 'u', '{"openfda":{}}'),
  ('r5', 'OpenFDA Recall', 'D-5', '2026-06-05', 'unii only', 'Else Inc', 'u', '{"openfda":{"unii":["U1"],"generic_name":["ALPHA"]}}'),
  ('r6', 'OpenFDA Recall', 'D-6', '2026-06-06', 'split ndc key', 'Else Inc', 'u', '{"openfda":{"product_ndc":["1-2"],"application_number":["M012"]}}'),
  ('r7', 'OpenFDA Recall', 'D-7', '2026-06-07', 'monograph number only', 'Else Inc', 'u', '{"openfda":{"application_number":["M012"]}}'),
  ('r8', 'OpenFDA Recall', 'D-8', '2026-06-08', 'candidate firm', 'Acme Maybe Inc', 'u', '{"openfda":{"product_ndc":["8-1"],"application_number":["ANDA000008"]}}'),
  ('r9', 'OpenFDA Recall', 'D-9', '', 'broken body', 'Else Inc', 'u', '{broken'),
  ('w1', 'FDA Warning Letter', 'w1', '2026-05-01', 'letter', 'Acme, Inc.', 'https://example.test/w1', '{}'),
  ('w2', 'FDA Warning Letter', 'w2', '2026-05-02', 'similar name', 'Acme Incorporated Labs', 'u', '{}'),
  ('w3', 'FDA 483', 'w3', '2026-05-03', 'hidden', 'Acme, Inc.', 'u', '{}'),
  ('w4', 'FDA 483', 'w4', '2026-05-04', 'form', 'ACME INCORPORATED', 'u', '{}');
insert into public.firm_event values
  ('e1', 'fda_warning_letter', '2026-05-01', null, '300', 'Acme, Inc.', 'US', 'name_country', 'w1', 'w1'),
  ('e2', 'fda_warning_letter', '2026-05-02', null, null, 'Acme Incorporated Labs', 'US', 'unmatched', 'w2', 'w2'),
  ('e3', 'fda_483', '2026-05-03', null, '300', 'Acme, Inc.', 'US', 'fei', 'w3', 'w3'),
  ('e4', 'fda_483', '2026-05-04', '2026-04-01', '300', 'ACME INCORPORATED', 'US', 'fei', 'w4', 'w4'),
  ('e5', 'fda_import_alert', '2026-04-01', null, null, 'Acme, Inc.', 'XX', 'unmatched', '66-40|66-40|X|ACME', '66-40');
insert into public.findings values ('f1', '[]', 'w1', 'ok', 'auto', '국문', 'EN'), ('f2', '[]', 'w2', 'ok', 'auto', '국문', 'EN'), ('f3', '[]', 'w3', 'ok', 'rejected', '국문', 'EN'),
  ('f4', '[]', 'w3', 'excluded', 'auto', '국문', 'EN'), ('f5', '[]', 'w3', 'ok', 'auto', '', 'EN'), ('f6', '["21 CFR 211.22", "21 CFR 211.42"]', 'w4', 'ok', 'auto', '국문', 'EN'),
  ('f7', '["21 CFR 211.22"]', 'w4', 'ok', 'auto', '국문', 'EN'), ('f8', null, 'w4', 'ok', 'auto', '국문', 'EN'), ('f9', '["21 CFR 999.9"]', 'w4', 'ok', 'rejected', '국문', 'EN');
insert into public.fda_inspections values ('1', '300', 'New Owner Inc', 'Springfield', 'ST', '2026-04-01');
insert into public.import_alert_listing values ('66-40', '66-40|X|ACME', 'Acme, Inc.', 'X', 'Town', '2026-04-01', true, '2026-12-30'),
  ('66-41', '66-41|X|ACME', 'Acme, Inc.', 'X', 'Town', '2026-04-02', true, '2026-12-30'),
  ('66-42', '66-42|X|ACME', 'Acme, Inc.', 'X', 'Town', '2026-04-03', false, '2026-12-30'),
  ('66-43', '66-43|X|ACME', 'Acme, Inc.', 'X', 'Town', '2026-04-04', true, '2026-12-30');
insert into public.firm_site_link values ('66-40|66-40|X|ACME', '300', 'fda_import_alert', 'name_address', true),
  ('66-40|66-40|X|ACME', '301', 'fda_import_alert', 'name_address', false),   -- 시설 둘이어도 한 줄
  ('66-41|66-41|X|ACME', '300', 'fda_import_alert', 'name_city', true),        -- 도시만 같음
  ('66-42|66-42|X|ACME', '300', 'fda_import_alert', 'name_address', true);     -- 등재 끝남. 66-43 은 확인된 시설이 없다

-- 회원으로 읽는다
set role authenticated;
do $$
declare r jsonb; s jsonb; t text; ok boolean;
begin
  r := public.foreign_firm_find('acme', 50)->'items';
  assert jsonb_array_length(r) = 7 and r @> '[{"holder_key":"acme inc","samples":["Alpha","Beta"],"entp_keys":["가"]},{"holder_key":"acme usa llc","entp_keys":["가"]}]', r::text;
  -- 후보·아닌 것·끝난 계열의 국내 회사 열쇠는 비어 있다
  assert (select count(*) = 3 and bool_and(i->'entp_keys' = '[]') from jsonb_array_elements(r) i
           where i->>'holder_key' in ('acme maybe inc', 'acme not inc', 'acme sold inc')), r::text;
  assert public.foreign_firm_find('zzz') = '{"items": []}', 'find none';
  r := public.foreign_counts_for_entp('가');
  assert r->>'domestic' = '2' and r->'made' = '{"rx": 1, "otc": 0}', r::text;
  -- 표기가 둘인 회사의 ANDA000001 은 하나로, 계열이 함께 낸 라벨도 자신의 허가 한 줄로 센다
  assert r->'us'->'own' = '{"n_permits": 1, "n_other": 1, "n_unmarked": 1, "n_discontinued": 1, "n_tentative": 0}', r::text;
  assert r->'us'->'affiliates' = '{"n_permits": 1, "n_other": 0, "n_unmarked": 0, "n_discontinued": 0, "n_tentative": 0}', r::text;
  assert r->'eu'->'own'->>'n_permits' = '0' and r->'eu'->'affiliates'->>'n_permits' = '1', r::text;
  r := public.foreign_items_for_entp('가', 'US', 'own');
  assert (r->>'total')::int = 3 and r->>'as_of' = '2026-12-31' and r->'items'->0->>'permit_no' = 'ANDA000001'
     and jsonb_array_length(r->'items'->0->'products') = 3 and r->'items'->0->>'approved_on' = '2001-02-03', r::text;
  assert r->'items'->1->>'permit_no' is null and r->'items'->1->'products'->0->>'ndc' = '1-2', r::text;
  assert r->'items'->0->'products' @> '[{"ndc":"1-1","firm":"Acme, Inc.","strengths":["1 mg"],"packages":["10 VIAL (1-1-1)"],"url":"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=set-1"}]', r::text;
  -- 회사 하나를 읽는 246 함수와 칸이 같다(products 에 firm·ndc 만 더 있다)
  s := public.foreign_permit_items('US', 'acme inc');
  assert (select array_agg(k order by k) from jsonb_object_keys(r->'items'->0) k) = (select array_agg(k order by k) from jsonb_object_keys(s->'items'->0) k), 'item keys';
  assert (r->'items'->0->'products'->0) - 'firm' - 'ndc' ?& (select array_agg(k) from jsonb_object_keys(s->'items'->0->'products'->0) k), 'product keys';
  assert (public.foreign_items_for_entp('가', 'US', 'affiliates')->>'total')::int = 1
     and public.foreign_items_for_entp('가', 'US', 'affiliates')->'items'->0->>'permit_no' = 'ANDA000005', 'affiliates';
  assert public.foreign_items_for_entp('가', 'US', 'own', 50, 0, 'discontinued')->'items'->0->>'permit_no' = 'ANDA000007', 'discontinued';
  r := public.foreign_items_for_entp('가', 'US', 'own', 1, 2);
  assert (r->>'total')::int = 3 and jsonb_array_length(r->'items') = 1 and r->'items'->0->>'name' = 'Gamma', r::text;

  r := public.foreign_signals_for_entp('가');
  select string_agg(i->>'id' || ':' || (i->>'level') || ':' || (i->>'by'), ' ' order by o) into t from jsonb_array_elements(r->'items') with ordinality x(i, o);
  assert t = 'r6:product:ndc r4:company:firm_name r2:product:permit r1:product:ndc e4:company:firm_name e1:company:firm_name ia:66-40|66-40|X|ACME:site:site', t;
  assert (r->>'total')::int = 7 and r->'counts' = '{"fda_recall": 4, "fda_483": 1, "fda_warning_letter": 1, "fda_import_alert": 1}'
     and r->>'recall_from' = '2026-06-01', r::text;
  assert r->'items'->3 @> '{"permits":["ANDA000001"],"ndcs":["1-1"],"class":"Class II","reason":"cGMP","recall_no":"D-1","group":"own","holder":"Acme, Inc.","lots":"Lot 1","public_findings":null}', r::text;
  assert r->'items'->2 @> '{"firm":"Repack LLC","ndcs":[],"holder":"ACME"}', r::text;
  assert r->'items'->3->'products' @> '[{"name":"Alpha","strengths":["1 mg"]}]', r::text;
  assert r->'items'->4 @> '{"inspected_on":"2026-04-01","public_findings":3}' and r->'items'->4->'cfr_refs' = '["21 CFR 211.22", "21 CFR 211.42"]', r::text;
  -- 시설번호가 확실한 것만 적고, 그 번호에 지금 등록된 남의 이름은 적지 않는다
  assert r->'items'->4->'site' = '{"fei": "300", "city": "Springfield", "state": "ST", "country": "US"}' and r->'items'->5->'site'->>'fei' is null
     and r::text not like '%New Owner%', r::text;
  assert r->'items'->6 @> '{"alert_no":"66-40","listed_as_of":"2026-12-30","site":{"fei":"300","country":"XX"}}', r::text;
  s := public.foreign_signals_for_entp('가', 2, 1);
  assert (s->>'total')::int = 7 and jsonb_array_length(s->'items') = 2 and s->'items'->0->>'id' = 'r4', s::text;
  s := public.foreign_signals_for_firm('US', 'acme');
  assert (s->>'total')::int = 2 and s->'items'->0->>'group' is null, s::text;   -- 가진 허가로 이어진 r2·r1
  assert public.foreign_signals_for_firm('US', '')->>'total' = '0' and public.foreign_signals_for_entp(null)->>'total' = '0'
     and public.foreign_signals_for_entp('나')->>'total' = '0' and public.foreign_items_for_entp('', 'US')->>'total' = '0', 'empty';

  -- 후보·아닌 것·끝난 계열·근거 메모는 국내 회사로 부르는 어떤 인자로도 나가지 않는다
  for t in
    select public.foreign_firms_for_entp('가')::text union all select public.foreign_counts_for_entp('가')::text
    union all select public.foreign_made_items('가', x, 500)::text from unnest(array['rx', 'otc', 'candidate', null]) x
    union all select public.foreign_items_for_entp('가', c, g, 500, 0, st)::text
      from unnest(array['US', 'EU', '%', null]) c, unnest(array['own', 'affiliates', 'candidate', 'rejected', '%', null]) g,
           unnest(array['active', 'discontinued', 'tentative', 'candidate', null]) st
    union all select public.foreign_signals_for_entp('가', n, 0)::text from unnest(array[1000, -1, null]) n
  loop
    assert t !~* 'secret|maybe|acme not|acme sold|candidate firm|evidence|checked_on|ended_on', t;
  end loop;
  -- 회사 이름으로 직접 찾아도 잇기의 상태나 근거는 나오지 않는다
  t := public.foreign_firm_search('acme', 50)::text || public.foreign_permit_items('US', 'acme maybe inc')::text || public.foreign_signals_for_firm('US', 'acme maybe inc')::text;
  assert t !~* 'secretbasis|secret\.test|evidence|checked_on|"(status|relation)": "(candidate|confirmed|rejected|affiliate|parent_group)', t;
  -- 안쪽 함수와 표는 닫혀 있다
  foreach t in array array['select public.foreign_signals_of(''[]'', 1, 0)', 'select public.foreign_member_links(''가'')', 'select public.foreign_member_rows(''가'')',
                           'select public.foreign_firm_link_sources()', 'select 1 from public.foreign_firm_link', 'select 1 from public.foreign_permit_item'] loop
    ok := false;
    begin execute t; exception when insufficient_privilege then ok := true; end;
    assert ok, t;
  end loop;
end $$;
reset role;

-- 쪽 상한
insert into public.foreign_permit_item (source, product_key, country, permit_no, product_name, holder_name, holder_key, is_active, content_sha, first_seen, changed_on)
  select 'us_ndc', 'p-' || n, 'US', 'ANDA9' || lpad(n::text, 5, '0'), 'P' || n, 'Acme, Inc.', 'acme inc', true, 'x', '2026-12-31', '2026-12-31' from generate_series(1, 600) n;
insert into public.raw_signals select 'x' || n, 'OpenFDA Recall', 'X-' || n, '2026-07-01', 't', 'Acme, Inc.', 'u', '{}' from generate_series(1, 150) n;
do $$
declare f text; r record;
begin
  assert jsonb_array_length(public.foreign_items_for_entp('가', 'US', 'own', 100000)->'items') = 200
     and jsonb_array_length(public.foreign_items_for_entp('가', 'US', 'own', null, -5)->'items') = 50, 'items cap';
  assert jsonb_array_length(public.foreign_signals_for_entp('가', 100000)->'items') = 100
     and jsonb_array_length(public.foreign_signals_for_firm('US', 'acme inc', null, null)->'items') = 50, 'signals cap';
  for r in select p.oid::regprocedure::text as f, p.prosecdef, p.proconfig,
                  p.proname in ('foreign_firm_search', 'foreign_permit_items', 'foreign_made_items', 'foreign_firms_for_entp', 'foreign_firm_find', 'foreign_counts_for_entp',
                                'foreign_items_for_entp', 'foreign_signals_for_entp', 'foreign_signals_for_firm') as open
             from pg_proc p where p.pronamespace = 'public'::regnamespace and p.proname like 'foreign\_%' loop
    assert not has_function_privilege('anon', r.f, 'execute'), 'anon ' || r.f;
    assert has_function_privilege('authenticated', r.f, 'execute') = r.open, 'authenticated ' || r.f;
    assert r.proconfig @> array['search_path=public'], 'search_path ' || r.f;
    assert not r.open or r.prosecdef, 'definer ' || r.f;
  end loop;
end $$;

\ir ../../web/migrations/rollback/249_foreign_member_read_down.sql
do $$ begin
  assert to_regprocedure('public.foreign_counts_for_entp(text)') is null and to_regprocedure('public.foreign_holder_key(text)') is null, 'dropped';
  assert to_regprocedure('public.foreign_firms_for_entp(text)') is not null
     and not has_function_privilege('authenticated', 'public.foreign_firms_for_entp(text)', 'execute')
     and has_function_privilege('service_role', 'public.foreign_firms_for_entp(text)', 'execute'), 'closed again';
  assert (select count(*) from public.foreign_firm_link) = 7, 'rows kept';
end $$;
\ir ../../web/migrations/249_foreign_member_read.sql

-- 250 자료별 확인 시각
create table public.mfds_permit_sync_state (job text primary key, state jsonb not null default '{}'::jsonb);
create table public.import_alert_snapshot (alert_no text, run_date date);
create temp table before250 as select p.oid::regprocedure::text as f, p.prosrc, (select string_agg(a::text, ',' order by a::text) from unnest(p.proacl) a) as acl from pg_proc p
  where p.pronamespace = 'public'::regnamespace and p.proname like 'foreign\_%';
\ir ../../web/migrations/250_foreign_source_checks.sql
\ir ../../web/migrations/250_foreign_source_checks.sql
set role authenticated;
do $$
declare r jsonb; none jsonb := '{"at": null, "late": true}';
begin
  -- 아무 기록이 없어도, 이어진 해외 회사가 없는 회사도 네 자료가 모두 나온다
  r := public.foreign_signals_for_entp('나');
  assert r->>'total' = '0' and r->'checked' = jsonb_build_object('fda_483', none, 'fda_warning_letter', none, 'fda_recall', none, 'fda_import_alert', none), r::text;
end $$;
reset role;
insert into public.mfds_permit_sync_state values ('fda_483', jsonb_build_object('last_ok', jsonb_build_object('at', now() - interval '1 hour', 'since', 'SECRET'))),
  ('fda_recall', jsonb_build_object('last_ok', jsonb_build_object('at', now() - interval '4 days'))), ('fda_warning_letter', '{"last_run": 1}'),
  ('delta', jsonb_build_object('last_ok', jsonb_build_object('at', now())));
insert into public.import_alert_snapshot select a, (now() at time zone 'Asia/Seoul')::date - d from (values ('66-40', 0), ('66-40', 9), ('66-41', 2)) v(a, d);
set role authenticated;
do $$
declare r jsonb; c jsonb;
begin
  r := public.foreign_signals_for_entp('가', 2, 1); c := r->'checked';
  assert (r->>'total')::int > 2 and jsonb_array_length(r->'items') = 2 and (r - 'checked') ?& array['total', 'counts', 'recall_from', 'items'], 'same list';
  assert (c->'fda_483'->>'at')::timestamptz between now() - interval '70 minutes' and now() - interval '59 minutes' and c->'fda_483'->>'late' = 'false', c::text;
  assert c->'fda_recall'->>'late' = 'true' and c->'fda_warning_letter' = '{"at": null, "late": true}', c::text;
  -- 두 경보 가운데 늦게 확인한 쪽
  assert c->'fda_import_alert' = jsonb_build_object('at', ((now() at time zone 'Asia/Seoul')::date - 2)::text, 'late', false), c::text;
  assert c = public.foreign_signals_for_firm('US', 'acme')->'checked' and c = public.foreign_signals_for_firm('US', 'none')->'checked', 'every firm';
  assert c::text not like '%SECRET%' and (select count(*) from jsonb_object_keys(c)) = 4, c::text;
  begin perform public.foreign_source_checks(); assert false, 'open'; exception when insufficient_privilege then null; end;
end $$;
reset role;
do $$ begin
  assert not has_function_privilege('anon', 'public.foreign_signals_for_entp(text, integer, integer)', 'execute')
     and not has_function_privilege('anon', 'public.foreign_signals_for_firm(text, text, integer, integer)', 'execute'), 'anon';
end $$;
-- 251 국내 회사 ↔ FEI
create function public.mfds_entp_key(p text) returns text language sql immutable as $$ select regexp_replace(p, '\s+', '', 'g') $$;
create temp table before251 as select p.oid::regprocedure::text as f, p.prosrc, (select string_agg(a::text, ',' order by a::text) from unnest(p.proacl) a) as acl from pg_proc p
  where p.pronamespace = 'public'::regnamespace and p.proname like 'foreign\_%';
create temp table ga as select public.foreign_signals_for_entp('가', 100) as r;
\ir ../../web/migrations/251_member_firm_fda.sql
\ir ../../web/migrations/251_member_firm_fda.sql
do $$ begin
  assert (select count(*) = 2 and count(distinct entp_key) = 2 from public.member_firm_fda), 'seed once';
  -- FEI 를 넣지 않은 회사의 답은 그대로다
  assert (select r from ga) || '{"fda_linked": true}' = public.foreign_signals_for_entp('가', 100), 'unchanged';
end $$;
insert into public.raw_signals select k, 'FDA 483', k, '2026-08-01', k, n, 'https://example.test/' || k, '{}' from (values
  ('m1', 'Mock Maker Co., Ltd.'), ('m2', 'Mock Makers'), ('m3', 'Mock Maker Co., Ltd.'), ('m4', 'Mock Maker Co., Ltd'), ('m5', 'Mock Maker America'), ('m6', 'Mock Maker'), ('m7', 'Mock Makers')) v(k, n);
insert into public.raw_signals values ('m8', 'OpenFDA Recall', 'D-88', '2026-08-02', 'recall', 'MOCK MAKER COMPANY LIMITED', 'u', '{}');
insert into public.firm_event values
  ('m1', 'fda_483', '2026-08-01', null, '7000001', 'Mock Maker Co., Ltd.', 'KR', 'fei', 'm1', 'm1'),           -- 이름과 FEI 가 모두 맞다
  ('m2', 'fda_warning_letter', '2026-08-02', null, '7000001', 'Mock Makers', 'KR', 'fei', 'm2', 'm2'),         -- 표기만 다르다
  ('m3', 'fda_483', '2026-08-03', null, null, 'Mock Maker Co., Ltd.', 'KR', 'unmatched', 'm3', 'm3'),          -- 번호가 없고 이름이 같다
  ('m4', 'fda_483', '2026-08-04', null, '7000002', 'Mock Maker Co., Ltd', 'KR', 'fei', 'm4', 'm4'),            -- 둘째 시설
  ('m5', 'fda_483', '2026-08-05', null, '7000009', 'Mock Maker America', 'US', 'fei', 'm5', 'm5'),             -- 이름이 비슷한 다른 회사
  ('m6', 'fda_483', '2026-08-06', null, '7000001', 'Mock Maker', 'KR', 'name_country', 'm6', 'm6'),            -- 번호를 이름으로 짐작했다
  ('m7', 'fda_483', '2026-08-07', null, '7000001', 'Mock Makers', 'KR', 'fei', 'm7', 'm7');                    -- 공개된 지적이 없다
insert into public.findings select 'n' || k, '[]', k, 'ok', 'auto', '국문', 'EN' from unnest(array['m1', 'm2', 'm3', 'm4', 'm5', 'm6']) k;
insert into public.import_alert_listing values ('66-40', '66-40|K|MOCK', 'Mock Mkr', 'K', 'Town', '2026-07-01', true, '2026-12-30'), ('66-41', '66-41|K|MOCK', 'Mock Mkr', 'K', 'Town', '2026-07-02', true, '2026-12-30');
insert into public.firm_site_link values ('66-40|66-40|K|MOCK', '7000001', 'fda_import_alert', 'name_address', true), ('66-40|66-40|K|MOCK', '7000002', 'fda_import_alert', 'name_address', false),
  ('66-41|66-41|K|MOCK', '7000001', 'fda_import_alert', 'name_city', true);   -- 도시만 같음
set role authenticated;
do $$ declare r jsonb; begin
  r := public.foreign_signals_for_entp('목제조');
  assert r->>'total' = '0' and r->'fda_linked' = 'false' and r ? 'checked', r::text;
end $$;
reset role;
insert into public.member_firm_fda values ('7000001', '목제조', 'Mock Maker Co., Ltd.', 'SECRETBASIS', 'https://secret.test/8', '2027-01-01'),
  ('7000002', '목제조', 'Mock Maker Co., Ltd.', 'SECRETBASIS', 'https://secret.test/9', '2027-01-01');
set role authenticated;
do $$
declare r jsonb; t text; ok boolean;
begin
  r := public.foreign_signals_for_entp('목제조');
  select string_agg((i->>'id') || ':' || (i->>'level') || ':' || (i->>'by'), ' ' order by o) into t from jsonb_array_elements(r->'items') with ordinality x(i, o);
  assert t = 'm4:company:fei m3:company:firm_name m2:company:fei m8:company:firm_name m1:company:fei ia:66-40|66-40|K|MOCK:site:site', t;
  assert (r->>'total')::int = 6 and r->'counts' = '{"fda_483": 3, "fda_warning_letter": 1, "fda_recall": 1, "fda_import_alert": 1}' and r->'fda_linked' = 'true', r::text;
  assert (select bool_and(i->>'group' = 'own' and i->>'holder' is null) from jsonb_array_elements(r->'items') i), 'not a licence holder';
  assert r->'checked' = public.foreign_signals_for_entp('나')->'checked' and (select count(*) from jsonb_object_keys(r->'checked')) = 4, 'checked';
  assert r::text !~* 'secret|evidence|checked_on|basis', r::text;
  r := public.foreign_signals_for_entp('목제조', 2, 1);
  assert (r->>'total')::int = 6 and jsonb_array_length(r->'items') = 2 and r->'items'->0->>'id' = 'm3', r::text;
  -- 허가 수나 품목은 생기지 않는다
  assert public.foreign_counts_for_entp('목제조')->'us'->'own'->>'n_permits' = '0' and public.foreign_signals_for_entp('')->'fda_linked' = 'false'
     and public.foreign_signals_for_entp(null)->>'total' = '0', 'nothing else';
  foreach t in array array['select 1 from public.member_firm_fda', 'select public.foreign_signals_of(''[]'', 1, 0)'] loop
    ok := false;
    begin execute t; exception when insufficient_privilege then ok := true; end;
    assert ok, t;
  end loop;
end $$;
reset role;
do $$ declare x text; ok boolean; begin
  foreach x in array array[$q$('300', '목제조', 'n', 'b', 'https://x.test', '2027-01-01')$q$, $q$('7000003', '목 제조', 'n', 'b', 'https://x.test', '2027-01-01')$q$,
                           $q$('7000003', '목제조', 'n', ' ', 'https://x.test', '2027-01-01')$q$, $q$('7000003', '목제조', 'n', 'b', 'http://x.test', '2027-01-01')$q$] loop
    ok := false;
    begin execute 'insert into public.member_firm_fda values ' || x; exception when check_violation then ok := true; end;
    assert ok, x;
  end loop;
  assert not has_function_privilege('anon', 'public.foreign_signals_for_entp(text, integer, integer)', 'execute') and not has_table_privilege('anon', 'public.member_firm_fda', 'select'), 'anon';
end $$;
-- 허가 회사와 이어진 회사에 FEI 를 더해도 겹친 줄이 없다
insert into public.firm_event values ('e6', 'fda_483', '2026-05-05', null, '7000007', 'Acme, Inc.', 'US', 'fei', 'w4', 'w4');
insert into public.member_firm_fda values ('7000007', '가', 'Acme, Inc.', 'b', 'https://secret.test/10', '2027-01-01');
do $$ declare r jsonb; begin
  r := public.foreign_signals_for_entp('가', 100);
  assert (r->>'total')::int = (select (g.r->>'total')::int + 1 from ga g) and (r->'counts'->>'fda_483')::int = 2, r->>'counts';
  r := public.foreign_signals_of('[{"country":"US","holder_key":"acme inc","name":"Acme, Inc.","grp":"own"},{"country":"US","holder_key":"acme inc","grp":"own","fei":"7000007"}]', 100, 0);
  assert (select count(*) = count(distinct i->>'id') from jsonb_array_elements(r->'items') i), 'no twice';
  assert (select count(*) = 1 from jsonb_array_elements(public.foreign_signals_of('[{"country":"US","holder_key":"acme inc","name":"Acme, Inc.","grp":"own"},{"country":"US","holder_key":"acme inc","grp":"own","fei":"7000007"}]', 100, 100)->'items') i
           where i->>'id' = 'e6' and i->>'holder' = 'Acme, Inc.' and i->>'by' = 'fei'), 'holder kept';
end $$;
-- 255 같은 회사의 두 표기 묶기
insert into public.foreign_permit_item (source, product_key, country, permit_no, product_name, holder_name, holder_key, is_active, is_original_packager, content_sha, first_seen, changed_on)
select case when v.fda then 'us_drugsfda' else 'us_ndc' end, v.firm || '-' || n, 'US', 'ANDA9' || lpad(n::text, 5, '0'), 'P' || n, v.firm, public.foreign_holder_key(v.firm), true,
       case when not v.fda then v.orig end, 'x', '2026-12-31', '2026-12-31'
  from (values ('PAIR LAB', true, null, array[1, 2, 3]), ('Pair Lab, Inc.', false, true, array[1, 2, 4]),
               ('Pair Lab USA Inc', false, true, array[1, 2, 5]),                                            -- 허가번호는 같지만 이름이 다르다
               ('BOXIT', true, null, array[11, 12]), ('Boxit LLC', false, false, array[11, 12]),            -- 재포장 회사
               ('TWIN', true, null, array[21, 22]), ('Twin Inc', false, true, array[21, 22]), ('Twin Ltd', false, true, array[21, 22]),   -- 짝이 둘
               ('Forma SA', true, null, array[31, 32]), ('Forma SpA', false, true, array[31, 32]),          -- 법인 표기가 서로 다르다
               ('ONLYONE', true, null, array[41, 42]), ('Onlyone Inc', false, true, array[41, 43])) v(firm, fda, orig, nos), unnest(v.nos) n;   -- 같은 번호가 하나
create function pg_temp.fin() returns void language sql as $$
  select public.foreign_permit_finish(s, '2027-01-01', '2026-12-31', (select count(*)::integer from public.foreign_permit_item i where i.source = s and i.gone_on is null))
    from unnest(array['us_ndc', 'us_drugsfda']) s $$;
create function pg_temp.found(q text) returns text language sql as $$
  select string_agg(i->>'holder_key' || ':' || (i->>'n_permits'), ' ' order by i->>'holder_key') from jsonb_array_elements(public.foreign_firm_find(q)->'items') i $$;
create function pg_temp.nos(k text) returns text language sql as $$
  select string_agg(right(i->>'permit_no', 2), ' ' order by i->>'permit_no') from jsonb_array_elements(public.foreign_permit_items('US', k)->'items') i $$;
select pg_temp.fin();
insert into public.raw_signals values ('p1', 'OpenFDA Recall', 'D-90', '2026-08-03', 'recall', 'Pair Lab, Inc.', 'u', '{}'), ('p2', 'OpenFDA Recall', 'D-91', '2026-08-04', 'recall', 'Pair Lab', 'u', '{}');
insert into public.foreign_firm_link values ('나', 'US', 'pair lab', 'same_company', 'confirmed', 'b', 'https://secret.test/11', '2026-12-31', null);
create temp table link255 as select public.foreign_counts_for_entp('나') as c, public.foreign_items_for_entp('나', 'US') as i, public.foreign_signals_for_entp('나') as s, public.foreign_counts_for_entp('가') as g;
create temp table find255 as select q, public.foreign_firm_find(q) as r from unnest(array['acme', 'boxit', 'twin', 'forma', 'onlyone']) q;
create temp table before255 as select p.oid::regprocedure::text as f, p.prosrc, (select string_agg(a::text, ',' order by a::text) from unnest(p.proacl) a) as acl from pg_proc p
  where p.pronamespace = 'public'::regnamespace and p.proname like 'foreign\_%';
do $$ begin
  assert pg_temp.found('pair lab') = 'pair lab:3 pair lab inc:3 pair lab usa inc:3', pg_temp.found('pair lab');
end $$;
\ir ../../web/migrations/255_foreign_firm_same.sql
\ir ../../web/migrations/255_foreign_firm_same.sql
do $$
declare r jsonb; t text;
begin
  select string_agg(s.holder_key || '>' || s.group_key || ':' || s.status || ':' || s.shared_permits, ' ') into t from public.foreign_firm_same s;
  assert t = 'pair lab>pair lab inc:auto:2', t;
  assert pg_temp.found('pair lab') = 'pair lab inc:4 pair lab usa inc:3', pg_temp.found('pair lab');
  assert pg_temp.nos('pair lab') = '01 02 03 04' and pg_temp.nos('pair lab inc') = '01 02 03 04' and pg_temp.nos('pair lab usa inc') = '01 02 05', pg_temp.nos('pair lab');
  assert (select bool_and(jsonb_array_length(i->'products') = 2) from jsonb_array_elements(public.foreign_permit_items('US', 'pair lab')->'items') i where right(i->>'permit_no', 2) in ('01', '02')), 'one row per permit';
  assert public.foreign_permit_items('US', 'pair lab') = public.foreign_permit_items('US', 'pair lab inc') and public.foreign_permit_items('US', '')->>'total' = '0', 'either name';
  r := public.foreign_signals_for_firm('US', 'pair lab');
  assert r = public.foreign_signals_for_firm('US', 'pair lab inc') and r->>'total' = '2' and public.foreign_signals_for_firm('US', 'pair lab usa inc')->>'total' = '0', r::text;
  r := public.foreign_firm_find('pair lab')->'items'->0;
  assert r->>'name' = 'Pair Lab, Inc.' and r->'entp_keys' = '["나"]' and jsonb_array_length(r->'samples') = 2, r::text;
  assert jsonb_array_length(public.foreign_firm_find('pair lab', 1)->'items') = 1 and public.foreign_firm_find('p')->'items' = '[]', 'limit';
  -- 묶이지 않은 회사와 국내 회사에 이어진 자료는 그대로다
  assert not exists (select 1 from find255 x where x.r <> public.foreign_firm_find(x.q)), 'others unchanged';
  assert (select c = public.foreign_counts_for_entp('나') and i = public.foreign_items_for_entp('나', 'US') and s = public.foreign_signals_for_entp('나') and g = public.foreign_counts_for_entp('가') from link255), 'links unchanged';
end $$;
-- 사람이 아니라고 하면 풀리고 다시 묶이지 않는다. 맞다고 하면 이름이 달라도 묶인다
update public.foreign_firm_same set status = 'rejected', evidence_url = 'https://secret.test/12' where holder_key = 'pair lab';
select pg_temp.fin();
do $$ begin
  assert pg_temp.found('pair lab') = 'pair lab:3 pair lab inc:3 pair lab usa inc:3' and pg_temp.nos('pair lab') = '01 02 03', pg_temp.found('pair lab');
end $$;
delete from public.foreign_firm_same;
insert into public.foreign_firm_same (country, holder_key, group_key, status, evidence_url, checked_on) values ('US', 'pair lab usa inc', 'pair lab inc', 'confirmed', 'https://secret.test/13', '2027-01-01');
do $$ begin assert pg_temp.nos('pair lab usa inc') = '01 02 04 05' and pg_temp.found('pair lab') = 'pair lab:3 pair lab inc:3', 'before refresh'; end $$;
select pg_temp.fin();
do $$ declare ok boolean := false; begin
  assert pg_temp.found('pair lab') = 'pair lab inc:5' and pg_temp.nos('pair lab usa inc') = '01 02 03 04 05', pg_temp.found('pair lab');
  assert (select count(*) from public.foreign_firm_keys('US', 'pair lab')) = 3 and (select array_agg(k) from public.foreign_firm_keys('US', 'none') k) = '{none}', 'keys';
  begin   -- 대표 이름을 다시 다른 이름에 묶으면 멈춘다
    insert into public.foreign_firm_same (country, holder_key, group_key, status, evidence_url, checked_on) values ('US', 'pair lab inc', 'twin inc', 'confirmed', 'https://secret.test/14', '2027-01-01');
    perform public.foreign_firm_same_refresh('2027-01-01');
  exception when raise_exception then ok := true; end;
  assert ok, 'chain';
end $$;
-- 조건이 깨지면 자동 줄만 풀리고, 돌아오면 다시 묶인다
update public.foreign_permit_item set gone_on = '2027-01-01' where source = 'us_ndc' and holder_key = 'pair lab inc' and permit_no = 'ANDA900002';
select pg_temp.fin();
do $$ begin assert (select string_agg(holder_key, ' ') from public.foreign_firm_same) = 'pair lab usa inc', 'auto dropped'; end $$;
update public.foreign_permit_item set gone_on = null where holder_key = 'pair lab inc';
set role service_role;
select public.foreign_firm_same_refresh('2027-01-01');
reset role;
do $$ declare x text; ok boolean; begin
  assert (select count(*) from public.foreign_firm_same) = 2, 'auto back';
  assert not exists (select 1 from before255 b where not exists (select 1 from pg_proc p where p.oid::regprocedure::text = b.f
    and (select string_agg(a::text, ',' order by a::text) from unnest(p.proacl) a) is not distinct from b.acl)), 'grants unchanged';
  foreach x in array array['anon', 'authenticated'] loop
    assert not has_table_privilege(x, 'public.foreign_firm_same', 'select') and not has_function_privilege(x, 'public.foreign_firm_keys(text, text)', 'execute')
       and not has_function_privilege(x, 'public.foreign_firm_same_refresh(date)', 'execute'), x;
  end loop;
end $$;
set role authenticated;
do $$ begin assert public.foreign_firm_find('pair lab')->'items'->0->>'n_permits' = '5' and public.foreign_permit_items('US', 'pair lab')->>'total' = '5' and public.foreign_signals_for_firm('US', 'pair lab')->>'total' = '2', 'member reads'; end $$;
reset role;
\ir ../../web/migrations/rollback/255_foreign_firm_same_down.sql
select pg_temp.fin();   -- 되돌린 함수로 회사별 수를 다시 센다
do $$ begin
  assert (select count(*) from before255) = (select count(*) from pg_proc p where p.pronamespace = 'public'::regnamespace and p.proname like 'foreign\_%')
     and not exists (select f, prosrc, acl from before255 except
                     select p.oid::regprocedure::text, p.prosrc, (select string_agg(a::text, ',' order by a::text) from unnest(p.proacl) a) from pg_proc p where p.pronamespace = 'public'::regnamespace), 'back';
  assert to_regclass('public.foreign_firm_same') is null and pg_temp.found('pair lab') = 'pair lab:3 pair lab inc:3 pair lab usa inc:3', 'dropped';
end $$;
\ir ../../web/migrations/rollback/251_member_firm_fda_down.sql
do $$ begin
  assert not exists (select f, prosrc, acl from before251 except
                     select p.oid::regprocedure::text, p.prosrc, (select string_agg(a::text, ',' order by a::text) from unnest(p.proacl) a) from pg_proc p where p.pronamespace = 'public'::regnamespace), 'back to 250';
  assert to_regclass('public.member_firm_fda') is null, 'dropped';
end $$;

\ir ../../web/migrations/rollback/250_foreign_source_checks_down.sql
do $$ begin
  assert not exists (select f, prosrc, acl from before250 except
                     select p.oid::regprocedure::text, p.prosrc, (select string_agg(a::text, ',' order by a::text) from unnest(p.proacl) a) from pg_proc p where p.pronamespace = 'public'::regnamespace), 'back to 249';
  assert to_regprocedure('public.foreign_source_checks()') is null, 'dropped';
end $$;
\ir ../../web/migrations/rollback/249_foreign_member_read_down.sql
\ir ../../web/migrations/rollback/246_foreign_permit_store_down.sql
