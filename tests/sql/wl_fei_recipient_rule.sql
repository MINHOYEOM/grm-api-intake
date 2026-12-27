\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB에서만 실행한다. 110·112 위에 217 을 얹고 채우기·다시 돌리기·되돌리기까지 본다. 업체·번호는 모두 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role; end if;
end $$;
alter default privileges in schema public grant execute on functions to anon, authenticated;

create table public.findings (
  finding_id text primary key, raw_signal_id text, source text, firm_name text, country_key text, fei text,
  ingested_at timestamptz not null default '2026-07-20');
create table public.raw_signals (raw_signal_id text primary key, source text default 'FDA Warning Letter', raw_json text);
create table public.raw_signal_versions (raw_signal_id text, version_no integer, valid_to timestamptz);
create table public.fda_inspections (fei_number text, legal_name text, country_key text);
create table public.axis_fix_backup (id bigserial primary key, table_name text not null, row_key text not null,
  column_name text not null, old_value text, new_value text, reason text not null, changed_at timestamptz not null default now());
-- 매일 연결이 부르는 나머지 함수의 빈 자리(110 이 진입점을 다시 만든다).
create function public.grm_backfill_findings_fei_since(timestamptz) returns integer language sql as $$ select 0 $$;
create function public.grm_backfill_finding_clause_since(timestamptz) returns integer language sql as $$ select 0 $$;
create function public.grm_backfill_finding_clause_mfds_rule_since(timestamptz) returns integer language sql as $$ select 0 $$;

create function public.t_wl(p_ref text, p_firm text, p_country text, p_body text, p_filled text default null) returns void language sql as $$
  insert into public.raw_signals (raw_signal_id, raw_json) values (p_ref, jsonb_build_object('wl_body_excerpt', 'x', 'wl_body_full', p_body)::text);
  insert into public.findings (finding_id, raw_signal_id, source, firm_name, country_key, fei)
  values (p_ref || '-1', p_ref, 'FDA Warning Letter', p_firm, p_country, null), (p_ref || '-2', p_ref, 'FDA Warning Letter', p_firm, p_country, p_filled);
$$;

-- 채우는 꼴
select public.t_wl('ok_written', 'Alpha Labs', 'US', 'Identify your written response with FEI 3000000001 and ATTN: X.');
select public.t_wl('ok_paren', 'Parent Pharma Co., Ltd.', 'VN', 'documented during an inspection of your drug manufacturing facility, Parent-Sub (Vietnam) Co., Ltd., FDA Establishment Identifier (FEI) 3000000002, at No. 1, from');
select public.t_wl('ok_first', 'Beta Chem', 'US', 'The U.S. Food and Drug Administration inspected your drug manufacturing facility, Beta Chem, Inc. FEI 1000003, at 1 Road, from');
select public.t_wl('ok_corr', 'Gamma Co., Inc.', 'US', 'Also, please identify your correspondence with FEI 3000000004, and WL 687078.');
select public.t_wl('ok_your', 'Delta Health', 'US', 'your correspondence in this matter should refer to the Warning Letter Number above (CMS # 657886) and your FEI # 1000005. If');
select public.t_wl('ok_glued', 'Epsilon', 'FR', E'Identify your response with FEI\u00a03000000006and ATTN: X.');
select public.t_wl('ok_place', 'Zeta Instruments', 'US', 'During an inspection of your firm located at 1 Street, Houston, TX, FEI 1000007, on March 27');
select public.t_wl('ok_part', 'Eta Labs', 'US', 'Identify your response with FEI 3000000008 and ATTN: X.', '3000000008');
-- 비우는 꼴
select public.t_wl('no_multi', 'Theta Limited', 'IN', 'a Warning Letter was issued to Theta Limited, Goa FEI 3000000011, citing. Identify your response with FEI 3000000012 and ATTN');
select public.t_wl('no_list', 'Iota Corp', 'US', 'should refer to the Warning Letter and include FEI number’s 1000013, 3000000014, and 3000000015.');
select public.t_wl('no_web', 'Kappa Care', 'US', 'documented during a review of Kappa’s website, https://example.com, FDA Establishment Identifier (FEI) 3000000016, in March 2026.');
select public.t_wl('no_cmo', 'Lambda LLC', 'US', 'your firm and review of your import records indicated that you use Other Private Limited, FEI 3000000017, as your CMO');
select public.t_wl('no_cmo2', 'Lambda LLC', 'US', 'your firm, Lambda LLC, uses Other Private Limited, FEI 3000000017, as your supplier');
select public.t_wl('no_len', 'Mu Inc', 'US', 'Identify your response with FEI 300000018 and ATTN: X.');
select public.t_wl('no_num', 'Nu Inc', 'US', 'please include firm name and FEI # within email subject line.');
select public.t_wl('no_name', 'Xi Partners', 'US', 'Identify your response with FEI 3000000019 and ATTN: X.');
select public.t_wl('no_ctry', 'Omicron Pharma', 'CN', 'Identify your response with FEI 3000000020 and ATTN: X.');
select public.t_wl('no_diff', 'Pi Labs', 'US', 'Identify your response with FEI 3000000021 and ATTN: X.', '3000000099');
insert into public.fda_inspections values
  ('3000000001', 'ALPHA LABS, INC.', 'US'), ('3000000002', 'Parent-Sub (Vietnam) Co., Ltd.', 'VN'),
  ('3000000019', 'Chemdemo Corporation', 'US'), ('3000000020', 'Omicron Pharma', 'US');
-- 483 은 건드리지 않는다.
insert into public.findings values ('f483', 'f483', 'FDA 483', 'Alpha Labs', 'US', null);

\ir ../../web/migrations/110_wl_fei_backfill.sql
\ir ../../web/migrations/112_wl_fei_backfill_narrow.sql
\ir ../../web/migrations/217_wl_fei_recipient_rule.sql

-- 판정표
do $$
declare
  bad text;
begin
  with want(ref, fei, reason) as (values
    ('ok_written', '3000000001', 'ok'), ('ok_paren', '3000000002', 'ok'), ('ok_first', '1000003', 'ok'), ('ok_corr', '3000000004', 'ok'),
    ('ok_your', '1000005', 'ok'), ('ok_glued', '3000000006', 'ok'), ('ok_place', '1000007', 'ok'), ('ok_part', '3000000008', 'ok'),
    ('no_multi', null, 'multiple'), ('no_list', null, 'multiple'), ('no_web', null, 'website'), ('no_cmo', null, 'no_sentence'),
    ('no_cmo2', null, 'no_sentence'), ('no_len', null, 'bad_length'), ('no_num', null, 'none'),
    ('no_name', '3000000019', 'name'), ('no_ctry', '3000000020', 'country'), ('no_diff', '3000000021', 'filled_diff'))
  select string_agg(coalesce(w.ref, p.raw_signal_id) || ' ' || coalesce(p.reason, '-') || ' ' || coalesce(p.fei, '-'), '; ') into bad
    from want w full join public.grm_wl_fei_plan('-infinity') p on p.raw_signal_id = w.ref
   where (p.fei, p.reason) is distinct from (w.fei, w.reason);
  if bad is not null then raise exception '판정이 다르다: %', bad; end if;
end $$;

-- 매일 연결: 지적도 본문도 창 밖이면 아무것도 안 하고, 본문이 최근에 바뀐 편지는 다시 읽는다(40통이 비어 있던 까닭).
do $$
declare
  r jsonb;
begin
  r := public.grm_link_new_findings(7);
  if (r ->> 'wl_fei_filled')::int <> 0 then raise exception '창 밖 편지를 채웠다: %', r; end if;
  insert into public.raw_signal_versions values ('ok_written', 1, now() - interval '1 day'), ('no_web', 1, now());
  r := public.grm_link_new_findings(7);
  if (r ->> 'wl_fei_filled')::int <> 2 then raise exception '본문이 바뀐 편지를 다시 읽지 않았다: %', r; end if;
end $$;

-- 전체 1회 → 나머지 7통(2행씩, 한 통은 1행). 다시 돌리면 0.
do $$
begin
  if public.grm_backfill_wl_fei() <> 13 then raise exception '채운 행 수가 다르다'; end if;
  if public.grm_backfill_wl_fei() <> 0 then raise exception '다시 돌렸는데 또 채웠다'; end if;
  if exists (select 1 from public.findings where raw_signal_id like 'no\_%' and fei is not null and finding_id <> 'no_diff-2') then raise exception '비워야 할 편지를 채웠다'; end if;
  if (select fei from public.findings where finding_id = 'no_diff-2') <> '3000000099' then raise exception '있던 값을 바꿨다'; end if;
  if (select fei from public.findings where finding_id = 'f483') is not null then raise exception '483 을 건드렸다'; end if;
  if (select count(*) from public.axis_fix_backup where reason = '217 wl_fei') <> 15 then raise exception '채운 기록이 없다'; end if;
end $$;

-- 권한: 방문자는 못 부르고, 매일 연결(service_role)은 부를 수 있다.
do $$
declare
  fn text;
begin
  foreach fn in array array['grm_wl_body_line(text)', 'grm_wl_fei_read(text)', 'grm_wl_fei_conflict(text,text,text,text)',
                            'grm_wl_fei_plan(timestamptz)', 'grm_backfill_wl_fei_since(timestamptz)'] loop
    if has_function_privilege('anon', 'public.' || fn, 'execute') or has_function_privilege('authenticated', 'public.' || fn, 'execute') then
      raise exception '% 이 열려 있다', fn; end if;
    if not has_function_privilege('service_role', 'public.' || fn, 'execute') then raise exception '% 를 매일 연결이 못 부른다', fn; end if;
  end loop;
end $$;

-- 되돌리기: 217 이 채운 행만 비운다. 전에 있던 값과, 그 뒤 고쳐진 값은 둔다.
update public.findings set fei = '3000000077' where finding_id = 'ok_corr-1';
\ir ../../web/migrations/rollback/217_wl_fei_recipient_rule_down.sql
do $$
begin
  if (select string_agg(finding_id || '=' || fei, ',' order by finding_id) from public.findings where fei is not null)
     <> 'no_diff-2=3000000099,ok_corr-1=3000000077,ok_part-2=3000000008' then raise exception '되돌린 값이 다르다'; end if;
  if to_regprocedure('public.grm_wl_fei_plan(timestamptz)') is not null then raise exception '217 함수가 남았다'; end if;
  if exists (select 1 from public.axis_fix_backup) then raise exception '기록이 남았다'; end if;
  -- 112 규칙으로 돌아왔다: 옛 꼴만 읽는다(ok_part 의 빈 행 1개 + 창 전체).
  if public.grm_backfill_wl_fei() < 1 then raise exception '112 로 돌아오지 않았다'; end if;
  if (select fei from public.findings where finding_id = 'ok_written-1') is not null then raise exception '217 규칙이 남았다'; end if;
end $$;
select 'wl_fei_recipient_rule: ok' as result;
