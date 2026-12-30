-- 246 표적 시험: 넣기·다시 넣기·사라짐·회사 찾기·잇기·권한·되돌리기. 빈 DB 에서 돈다.
\set ON_ERROR_STOP on
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
create table public.mfds_permit_item (entp_key text, entp_eng_name text, cancel_name text);
grant select on public.mfds_permit_item to service_role;
insert into public.mfds_permit_item values ('가', 'Acme, Inc.', '정상'), ('나', 'Gone Inc.', '취하');
\ir ../../web/migrations/246_foreign_permit_store.sql
\ir ../../web/migrations/246_foreign_permit_store.sql
set role service_role;
do $$
declare r jsonb; n integer; ok boolean;
begin
  r := '[{"source":"us_ndc","product_key":"1-1","country":"US","permit_no":"BLA000001","product_name":"Alpha","holder_name":"Acme, Inc.","holder_key":"acme inc","ingr_names":["A","B"],"ingr_strengths":["1 mg","2 mg"],"ingr_ids":["U1",""],"rx_otc":"rx","status_raw":"listed","is_active":true,"is_original_packager":true,"source_ref":"set-1","content_sha":"s1"},
         {"source":"us_ndc","product_key":"1-2","country":"US","permit_no":"M012","product_name":"Beta","holder_name":"ACME INC","holder_key":"acme inc","is_active":true,"is_original_packager":false,"content_sha":"s2"},
         {"source":"us_drugsfda","product_key":"BLA000001-001","country":"US","permit_no":"BLA000001","product_name":"Alpha","holder_name":"ACME INC","holder_key":"acme inc","is_active":true,"source_ref":"BLA000001","content_sha":"s3"},
         {"source":"eu_ema","product_key":"E1","country":"EU","product_name":"Gamma","holder_name":"Acme_EU B.V.","holder_key":"acme_eu bv","is_active":true,"source_ref":"https://example.test/e1","content_sha":"s4"}]';
  n := public.foreign_permit_upsert(r, '2026-12-31'); assert n = 4, 'upsert';
  assert public.foreign_permit_shas('us_ndc', '', 100) = '{"1-1":"s1","1-2":"s2"}', 'shas';
  assert public.foreign_permit_shas('us_ndc', '1-1', 100) = '{"1-2":"s2"}', 'shas after';
  perform public.foreign_permit_finish('us_ndc', '2026-12-31', '2026-12-29', 2);
  perform public.foreign_permit_finish('us_drugsfda', '2026-12-31', '2026-12-29', 1);
  perform public.foreign_permit_finish('eu_ema', '2026-12-31', '2026-12-30', 1);
  ok := false;
  begin perform public.foreign_permit_finish('us_ndc', '2026-12-31', '2026-12-29', 3); exception when raise_exception then ok := true; end;
  assert ok, '줄 수가 다르면 멈춰야 한다';
  -- 미국 두 원천은 한 줄로, 와일드카드 글자는 글자 그대로
  assert jsonb_array_length(public.foreign_firm_search('acme', 20)) = 2, 'search';
  assert jsonb_array_length(public.foreign_firm_search('acme_', 20)) = 1, 'wildcard _';
  assert jsonb_array_length(public.foreign_firm_search('%%', 20)) = 0, 'wildcard %';
  assert jsonb_array_length(public.foreign_firm_search('a', 20)) = 0, 'short';
  r := public.foreign_permit_items('US', 'acme inc', 200, 0);
  -- 허가번호 하나 = 한 줄(Drugs@FDA 와 NDC 가 그 아래), monograph 번호는 허가번호가 아니다
  assert (r->>'total')::int = 2 and r->'items'->0->>'permit_no' = 'BLA000001'
     and jsonb_array_length(r->'items'->0->'products') = 2 and r->'items'->1->>'permit_no' is null, r::text;
  assert r->'items'->0->>'permit_holder' = 'ACME INC' and r->'items'->1->>'unmarked' = 'true', 'holder';
  assert (public.foreign_permit_items('US', 'acme inc', 1, 1)->>'total')::int = 2
     and public.foreign_permit_items('US', 'acme inc', 1, 1)->'items'->0->>'name' = 'Beta', 'page';
  assert (select (n_permits, n_other, n_unmarked) = (1, 0, 1) from public.foreign_permit_firm where country = 'US'), 'firm count';
  assert r::text like '%drugInfo.cfm?setid=set-1%' and r::text like '%ApplNo=000001%', 'url';
  -- 사라졌다가 다시 나타남
  assert public.foreign_permit_gone('us_ndc', array['1-2'], '2027-01-07') = 1, 'gone';
  assert (public.foreign_permit_items('US', 'acme inc')->>'total')::int = 1, 'gone hidden';
  perform public.foreign_permit_upsert('[{"source":"us_ndc","product_key":"1-2","country":"US","product_name":"Beta","holder_name":"ACME INC","holder_key":"acme inc","is_active":true,"content_sha":"s2"}]', '2027-01-14');
  assert (select gone_on is null and first_seen = '2026-12-31' and changed_on = '2027-01-14' from public.foreign_permit_item where product_key = '1-2'), 'back';
  -- 잇기: 후보는 회원에게 보이지 않는다
  insert into public.foreign_firm_link values ('에이씨엠이', 'US', 'acme inc', 'same_company', 'auto', 'exact_name'),
    ('에이씨엠이', 'EU', 'acme_eu bv', 'affiliate', 'candidate', 'name_part');
  assert public.foreign_firms_for_entp('에이씨엠이')->'affiliates' = '[]'::jsonb
     and jsonb_array_length(public.foreign_firms_for_entp('에이씨엠이')->'own') = 1, 'candidate hidden';
  ok := false;
  begin update public.foreign_firm_link set status = 'auto' where country = 'EU'; exception when check_violation then ok := true; end;
  assert ok, '비슷한 이름은 저절로 이을 수 없다';
  ok := false;
  begin update public.foreign_firm_link set status = 'confirmed' where country = 'EU'; exception when check_violation then ok := true; end;
  assert ok, '근거 주소 없이 확인할 수 없다';
  -- 다시 이을 때 사람이 정한 줄은 그대로, 근거가 사라진 후보는 지운다
  update public.foreign_firm_link set status = 'confirmed', evidence_url = 'https://example.test/doc' where country = 'EU';
  insert into public.foreign_firm_link values ('다', 'US', 'old inc', 'affiliate', 'candidate', 'name_starts_same');
  r := public.foreign_firm_link_sources();
  assert r->'domestic' = '[["가", "Acme, Inc."]]' and jsonb_array_length(r->'firms') >= 2, r::text;
  r := public.foreign_firm_link_put('[{"entp_key":"에이씨엠이","country":"US","holder_key":"acme inc","relation":"same_company","status":"auto","basis":"exact_name"},
        {"entp_key":"에이씨엠이","country":"EU","holder_key":"acme_eu bv","relation":"affiliate","status":"candidate","basis":"name_starts_same"}]', '2027-01-14');
  assert r = '{"written": 0, "removed": 1}', r::text;
  assert (select status from public.foreign_firm_link where country = 'EU') = 'confirmed', 'kept';
  assert jsonb_array_length(public.foreign_firms_for_entp('에이씨엠이')->'own') = 1
     and jsonb_array_length(public.foreign_firms_for_entp('에이씨엠이')->'affiliates') = 1, 'confirmed shown apart';
end $$;
reset role;
do $$
declare f text;
begin
  foreach f in array array['foreign_permit_base(text,text)','foreign_permit_shas(text,text,integer)','foreign_permit_upsert(jsonb,date)',
                           'foreign_permit_gone(text,text[],date)','foreign_firm_link_sources()','foreign_firm_link_put(jsonb,date)',
                           'foreign_permit_finish(text,date,date,integer)','foreign_firm_search(text,integer)',
                           'foreign_permit_items(text,text,integer,integer)','foreign_firms_for_entp(text)'] loop
    assert not has_function_privilege('authenticated', 'public.' || f, 'execute'), f;
    assert not has_function_privilege('anon', 'public.' || f, 'execute'), f;
  end loop;
  assert not has_table_privilege('authenticated', 'public.foreign_permit_item', 'select'), 'table';
  assert not has_table_privilege('anon', 'public.foreign_firm_link', 'select'), 'table anon';
end $$;
\ir ../../web/migrations/rollback/246_foreign_permit_store_down.sql
do $$ begin assert to_regclass('public.foreign_permit_item') is null, 'rollback'; end $$;
\ir ../../web/migrations/246_foreign_permit_store.sql
