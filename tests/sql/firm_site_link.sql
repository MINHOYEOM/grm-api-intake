\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 219(같은 공장의 다른 기관 기록)를 얹고 되돌리기까지 본다. 값은 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
end $$;
alter default privileges in schema public grant execute on functions to anon, authenticated;
alter default privileges in schema public grant all on tables to anon, authenticated;

create table public.findings (finding_id bigserial, raw_signal_id text, source text, firm_name text, country_key text, fei text,
  published_date text, finding_text_ko text default '지적', finding_language text default 'EN', scope_status text default 'ok', review_status text default 'ok');
create table public.raw_signals (raw_signal_id text primary key, source text, source_kind text, site_country text, published_date text, raw_json text);
create table public.fda_inspections (fei_number text, legal_name text, city text, country_key text, zip_code text);
create table public.import_alert_listing (alert_no text, firm_key text, firm_name text, country text, address text, addresses jsonb,
  firm_published date, active boolean, first_seen date, last_seen date);

insert into public.raw_signals values
  ('m1', 'MFDS', 'gmp-inspection', 'IN', '2026-02-01', '{"manufacturer":"Demo Pharma Ltd","address":"Plot 7, Demo Road","country":"인도","inspection_end":"2025-10-23","registered_date":"2026-02-01","attachment_deficiency_assessment":"none","attachment_text":"실태조사 결과\n지적(보완)사항 (Deficiencies)\n없음","download_url":"https://nedrug.mfds.go.kr/cmn/edms/down/x1"}'),
  ('m2', 'MFDS', 'gmp-inspection', 'IN', '2026-02-02', '{"manufacturer":"Demo Pharma Ltd","address":"Plot 7","country":"인도","inspection_end":"2024-01-05","registered_date":"2024-03-01","attachment_deficiency_assessment":"present","download_url":"https://evil.example/x"}'),
  ('n1', 'EU GMP', 'gmp-non-compliance', 'IN', '2025-05-05', '{"site_name":"Demo Pharma","site_address":"Plot 7","city":"Demo","postcode":"1","country":"India","issue_date":"2025-05-05"}'),
  ('n2', 'EU GMP', 'gmp-non-compliance', 'IN', '2025-05-06', '{"site_name":"Demo Pharma","site_address":"Plot 7","country":"India","issue_date":"2025-05-06"}'),
  ('f1', 'FDA 483', 'x', 'India', '2024-01-01', '{"fei_number":"3000000001","firm":"Demo Pharma","country":"India","fda483_body_full":"body"}'),
  ('f2', 'FDA 483', 'x', 'United States', '2024-01-01', '{"fei_number":"3000000009","firm":"US Demo"}'),
  ('w1', 'FDA Warning Letter', 'x', 'India', '2024-05-01', '{"wl_body_full":"FDA inspected Demo Pharma,\n FEI 3000000001, at Plot 7"}');
insert into public.raw_signals values ('m4', 'MFDS', 'gmp-inspection', 'IN', '2022-02-01',
  '{"manufacturer":"Demo Pharma Ltd","address":"Plot 7","country":"인도","inspection_end":"2022-01-01","attachment_deficiency_assessment":"none","attachment_text":"평가 결과: 적합"}');
insert into public.raw_signals values
  ('m5', 'MFDS', 'gmp-inspection', 'IN', '2021-02-01', '{"manufacturer":"Demo Pharma Ltd","address":"Plot 7","country":"인도","inspection_end":"2021-01-01","attachment_deficiency_assessment":"present","gmp_deficiency_table_status":"extracted","attachment_text":"지적(보완)사항 중요 1건, 기타 1건"}'),
  ('m6', 'MFDS', 'gmp-inspection', 'IN', '2020-02-01', '{"manufacturer":"Demo Pharma Ltd","address":"Plot 7","country":"인도","inspection_end":"2020-01-01","attachment_deficiency_assessment":"present","gmp_deficiency_table_status":"extracted","attachment_text":"지적(보완)사항 기타 2건"}');
insert into public.raw_signals values
  ('m7', 'MFDS', 'gmp-inspection', 'IN', '2019-02-01', '{"manufacturer":"Demo Pharma Ltd","address":"Plot 7","country":"인도","inspection_end":"2019-01-01","attachment_deficiency_assessment":"none","attachment_text":"평가 결과: 부적합"}'),
  ('m8', 'MFDS', 'gmp-inspection', 'IN', '2018-02-01', '{"manufacturer":"Demo Pharma Ltd","address":"Plot 7","country":"인도","inspection_end":"2018-01-01","attachment_deficiency_assessment":"none","attachment_text":"평가 결과: 부 적합"}');
insert into public.raw_signals select 'm3', source, source_kind, site_country, published_date, raw_json from public.raw_signals where raw_signal_id = 'm1';
insert into public.findings (raw_signal_id, source, firm_name, country_key, fei, published_date, review_status) values
  ('n1', 'EU GMP', 'Demo Pharma', 'IN', null, '2025-05-05', 'ok'), ('n2', 'EU GMP', 'Demo Pharma', 'IN', null, '2025-05-06', 'rejected'),
  ('m2', 'MFDS', 'Demo Pharma Ltd', 'IN', null, '2024-03-01', 'ok'), ('w1', 'FDA Warning Letter', 'Demo Pharma', 'IN', '3000000001', '2024-05-01', 'ok');
insert into public.findings (raw_signal_id, source, firm_name, country_key, published_date) values
  ('m5', 'MFDS', 'Demo Pharma Ltd', 'IN', '2021-02-01'), ('m5', 'MFDS', 'Demo Pharma Ltd', 'IN', '2021-02-01'), ('m6', 'MFDS', 'Demo Pharma Ltd', 'IN', '2020-02-01');
insert into public.fda_inspections values ('3000000001', 'Demo Pharma Ltd.', 'Demo', 'IN', '110001'), ('3000000001', 'Demo Pharma Limited', 'Demo', 'IN', null), ('3000000009', 'US Demo', 'Reno', 'US', '89501-1234');
insert into public.import_alert_listing values
  ('66-40', '66-40|INDIA|DEMO', 'Demo Pharma', 'INDIA', 'Plot 7', '[{"address":"Plot 7"}]', '2023-06-01', true, '2025-01-01', '2026-12-01'),
  ('66-40', '66-40|INDIA|GONE', 'Gone Pharma', 'INDIA', 'Plot 8', null, '2023-06-01', false, '2025-01-01', '2025-12-01');

\ir ../../web/migrations/219_firm_site_link.sql
\ir ../../web/migrations/219_firm_site_link.sql

do $$ declare v jsonb; r jsonb; begin
  -- 견줄 자료: 여섯 갈래, 나눠 읽기, 모르는 이름은 멈춤.
  v := public.grm_firm_site_inputs('mfds');
  assert jsonb_array_length(v) = 8 and v -> 0 ->> 'n' = 'Demo Pharma Ltd' and v -> 0 ->> 'c' = '인도', 'mfds ' || v::text;
  assert jsonb_array_length(public.grm_firm_site_inputs('mfds', 'm1', 1)) = 1, 'paging';
  assert public.grm_firm_site_inputs('ncr') -> 0 ->> 'a' = 'Plot 7 , Demo , 1', 'ncr address';
  assert jsonb_array_length(public.grm_firm_site_inputs('alert')) = 1 and public.grm_firm_site_inputs('alert') -> 0 ->> 'id' = '66-40|66-40|INDIA|DEMO', 'active alerts only';
  v := public.grm_firm_site_inputs('inspection');
  assert jsonb_array_length(v) = 2 and v -> 0 -> 'z' = 'null'::jsonb and v -> 1 -> 'z' = '["89501"]'::jsonb, 'inspection ' || v::text;
  assert jsonb_array_length(public.grm_firm_site_inputs('f483')) = 1, 'foreign 483 only';
  assert public.grm_firm_site_inputs('letter') -> 0 ->> 'b' like '%Demo Pharma, FEI 3000000001%', 'letter';
  begin perform public.grm_firm_site_inputs('x'); raise exception 'accepted'; exception when others then assert sqlerrm like '모르는 자료%', sqlerrm; end;

  -- 넣기: 미리보기는 쓰지 않는다. 다시 넣으면 같고, 빠진 줄은 지운다. 절반 아래면 쓰지 않는다.
  r := '[{"source_ref":"m1","fei":"3000000001","kind":"mfds_gmp_inspection","basis":"name_address","evidence":"7","only_site":true},
         {"source_ref":"m2","fei":"3000000001","kind":"mfds_gmp_inspection","basis":"by_hand_address"},
         {"source_ref":"m3","fei":"3000000001","kind":"mfds_gmp_inspection","basis":"name_city"},
         {"source_ref":"m5","fei":"3000000001","kind":"mfds_gmp_inspection","basis":"name_zip"},
         {"source_ref":"m6","fei":"3000000001","kind":"mfds_gmp_inspection","basis":"name_zip"},
         {"source_ref":"m7","fei":"3000000001","kind":"mfds_gmp_inspection","basis":"name_zip"},
         {"source_ref":"m8","fei":"3000000001","kind":"mfds_gmp_inspection","basis":"name_zip"},
         {"source_ref":"m4","fei":"3000000001","kind":"mfds_gmp_inspection","basis":"name_zip"},
         {"source_ref":"n1","fei":"3000000001","kind":"eu_ncr","basis":"name_address"},
         {"source_ref":"n2","fei":"3000000001","kind":"eu_ncr","basis":"name_address"},
         {"source_ref":"66-40|66-40|INDIA|DEMO","fei":"3000000001","kind":"fda_import_alert","basis":"name_address","only_site":false},
         {"source_ref":"66-40|66-40|INDIA|GONE","fei":"3000000001","kind":"fda_import_alert","basis":"name_address"}]';
  assert (public.grm_apply_firm_site_links(r) ->> 'rows')::int = 12 and not exists (select 1 from public.firm_site_link), 'dry run';
  perform public.grm_apply_firm_site_links(r, false);
  perform public.grm_apply_firm_site_links(r, false);
  assert (select count(*) from public.firm_site_link) = 12, 'applied';
  assert (public.grm_apply_firm_site_links('[]', false) ->> 'skipped')::boolean and (select count(*) from public.firm_site_link) = 12, 'half guard';

  -- 화면: 지적 없음은 적힌 것만, 다른 곳 링크는 버리고, 거절된 문서와 등재가 풀린 경보는 나오지 않는다.
  v := public.firm_site_records(array['3000000001', 'x'' or 1=1', null]) -> 'records';
  assert (select array_agg(e ->> 'source_ref' order by o) from jsonb_array_elements(v) with ordinality t(e, o))
         = array['m1', 'n1', 'm2', '66-40|66-40|INDIA|DEMO', 'm4', 'm5', 'm6', 'm7', 'm8'], 'records ' || v::text;
  assert (v -> 0 ->> 'no_findings')::boolean and v -> 0 ->> 'pdf' like 'https://nedrug%' and v -> 0 -> 'doc' = 'null'::jsonb and v -> 0 ->> 'at' = '2025-10-23', 'm1';
  assert not (v -> 0 ->> 'passed')::boolean and not (v -> 2 ->> 'passed')::boolean and v -> 1 -> 'passed' = 'null'::jsonb, 'passed only when said';
  assert not (v -> 7 ->> 'passed')::boolean and not (v -> 7 ->> 'no_findings')::boolean
     and not (v -> 8 ->> 'passed')::boolean and not (v -> 8 ->> 'no_findings')::boolean, 'm7·m8: 부적합은 적합이 아니다';
  assert (v -> 5 -> 'doc' ->> 'obs_cnt')::int = 2, 'm5: 결과서 총 건수와 같으면 건수를 준다';
  assert v -> 6 -> 'doc' -> 'obs_cnt' = 'null'::jsonb and v -> 2 -> 'doc' -> 'obs_cnt' = 'null'::jsonb, 'm6·m2: 모자라거나 확인할 수 없으면 비운다';
  assert (v -> 1 -> 'doc' ->> 'obs_cnt')::int = 1, 'n1: 식약처가 아니면 그대로';
  assert (v -> 4 ->> 'passed')::boolean and not (v -> 4 ->> 'no_findings')::boolean, 'm4: 적합만 적힌 결과서';
  assert not (v -> 2 ->> 'no_findings')::boolean and v -> 2 -> 'pdf' = 'null'::jsonb and (v -> 2 -> 'doc' ->> 'public_obs_cnt')::int = 1, 'm2';
  assert v -> 1 -> 'inspected_on' = 'null'::jsonb and v -> 1 -> 'no_findings' = 'null'::jsonb, 'n1';
  assert not (v -> 3 ->> 'only_site')::boolean and v -> 3 ->> 'listed_as_of' = '2026-12-01', 'alert';
  assert public.firm_site_records(null) = '{"records": []}'::jsonb and public.firm_site_records('{}') = '{"records": []}'::jsonb, 'empty';

  assert has_function_privilege('anon', 'public.firm_site_records(text[])', 'execute'), 'anon read';
  assert not has_function_privilege('anon', 'public.grm_firm_site_inputs(text, text, integer)', 'execute')
     and not has_function_privilege('anon', 'public.grm_apply_firm_site_links(jsonb, boolean)', 'execute')
     and not has_table_privilege('anon', 'public.firm_site_link', 'select')
     and not has_table_privilege('authenticated', 'public.firm_site_link', 'insert'), 'closed';
  assert has_function_privilege('service_role', 'public.grm_apply_firm_site_links(jsonb, boolean)', 'execute'), 'service';
end $$;

\ir ../../web/migrations/rollback/219_firm_site_link_down.sql
do $$ begin
  assert to_regclass('public.firm_site_link') is null and to_regprocedure('public.firm_site_records(text[])') is null, 'dropped';
end $$;
select 'firm_site_link: ok' as result;
