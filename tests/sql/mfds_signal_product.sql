\set ON_ERROR_STOP on
-- 별도 빈 테스트 DB 에서만 실행한다. 222(허가 자료) 위에 223 을 얹어 저장·같은 성분 찾기·못 이은 까닭·권한·되돌리기를 돌린다.
-- 제품·업체·시그널 번호는 지어낸 것이다.
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then create role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
-- Supabase 처럼 새 표·함수가 방문자에게 열린 채 만들어지는 바탕. 223 이 스스로 닫아야 통과한다.
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;

\ir ../../web/migrations/222_mfds_permit_store.sql
-- 두 번 돌려도 같다
\ir ../../web/migrations/223_mfds_signal_product.sql
\ir ../../web/migrations/223_mfds_signal_product.sql

insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, main_codes, content_sha)
select v.seq, v.nm, v.firm, v.firm, v.codes, repeat('0', 64) from (values
  ('200000001', '에소정', '가', array['M000001']),              -- 에스오메프라졸 삼수화물
  ('200000002', '오메정', '나', array['M000002']),              -- 오메프라졸
  ('200000003', '에소복합정', '다', array['M000003', 'M000004']), -- 에스오메프라졸 + 나프록센
  ('200000004', '에소정이', '라', array['M000003']),            -- 에스오메프라졸(염만 같고 수화물 없음)
  ('200000005', '빈정', '마', '{}'::text[]),                   -- 주성분이 비어 온 제품
  ('200000006', '유당정', '바', array['M000006']),
  ('200000007', '유당정이', '사', array['M000007']),            -- 이름은 같고 코드만 다르다
  ('200000008', '열쇠없는정', '아', array['M000099'])            -- 키를 아직 안 만든 성분
) as v(seq, nm, firm, codes);
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, main_uncoded, content_sha) values
  ('200000011', '이름만정', '자', '자', array['에스오메프라졸마그네슘'], repeat('0', 64)),  -- 코드 없이 이름만, 사전에 있는 이름
  ('200000012', '낯선정', '차', '차', array['모르는성분'], repeat('0', 64));               -- 사전에도 없는 이름
insert into public.mfds_ingredient_code (m_code, name_raw, name_norm, group_key) values
  ('M000001', '에스오메프라졸마그네슘삼수화물', 'x', 'x'), ('M000002', '오메프라졸', 'x', 'x'),
  ('M000003', '에스오메프라졸마그네슘', 'x', 'x'), ('M000004', '나프록센', 'x', 'x');
insert into public.mfds_ingredient_key (m_code, name_key, base_key, rule_version) values
  ('M000001', '에스오메프라졸마그네슘삼수화물', '에스오메프라졸', 'v1'), ('M000002', '오메프라졸', '오메프라졸', 'v1'),
  ('M000003', '에스오메프라졸마그네슘', '에스오메프라졸', 'v1'), ('M000004', '나프록센', '나프록센', 'v1'),
  ('M000006', '유당수화물', '유당', 'v1'), ('M000007', '유당수화물', '유당', 'v1');
insert into public.mfds_item_unlisted (item_seq, gubun) values ('200000010', '의약외품');

create function pg_temp.sig(p_id text, p_products jsonb) returns integer language sql as $$
  select public.mfds_signal_product_replace(jsonb_build_array(jsonb_build_object(
    'raw_signal_id', p_id, 'source_kind', 'admin-action', 'firm_name', '가', 'scopes', '["items"]'::jsonb,
    'forms', '[]'::jsonb, 'incomplete', false, 'input_sha', repeat('a', 64), 'rule_version', 'v1',
    'products', p_products))) $$;
create function pg_temp.p(p_seq text, p_basis text) returns jsonb language sql as $$
  select jsonb_build_object('item_seq', p_seq, 'basis', p_basis, 'role', 'holder', 'mention', '이름', 'firm_name', '가') $$;
create function pg_temp.want(p_what text, p_got text, p_expect text) returns void language plpgsql as $$
begin
  if p_got is distinct from p_expect then raise exception '%: 기대 [%] 실제 [%]', p_what, p_expect, p_got; end if;
end $$;
create function pg_temp.want_error(p_what text, p_sql text) returns void language plpgsql as $$
begin
  begin
    execute p_sql;
  exception when check_violation then return;
  end;
  raise exception '%: 막혀야 하는데 됐다', p_what;
end $$;

-- ── 저장: service_role 로 쓴다 ──
set role service_role;
select pg_temp.sig('s1', jsonb_build_array(pg_temp.p('200000001', 'code')));
select pg_temp.sig('s2', jsonb_build_array(pg_temp.p('200000002', 'code')));
select pg_temp.sig('s3', jsonb_build_array(pg_temp.p('200000003', 'code'), pg_temp.p('200000004', 'name')));
select pg_temp.sig('s4', jsonb_build_array(pg_temp.p('200000005', 'code'), pg_temp.p('200000009', 'code'),
                                           pg_temp.p('200000010', 'code'), pg_temp.p(null, 'none'),
                                           pg_temp.p('200000002', 'check')));
select pg_temp.sig('s5', jsonb_build_array(pg_temp.p('200000007', 'code'), pg_temp.p('200000008', 'code')));
select pg_temp.sig('s6', '[]'::jsonb);     -- 공장 전체 정지처럼 제품이 없는 처분도 범위는 남는다
select pg_temp.sig('s7', jsonb_build_array(pg_temp.p('200000011', 'code')));
select pg_temp.sig('s8', jsonb_build_array(pg_temp.p('200000012', 'code')));
select pg_temp.want('빈 입력', public.mfds_signal_product_replace(null)::text, '0');
select pg_temp.want('순서', (select string_agg(ordinal || ':' || coalesce(item_seq, '-'), ' ' order by ordinal)
                              from public.mfds_signal_product where raw_signal_id = 's4'),
                    '1:200000005 2:200000009 3:200000010 4:- 5:200000002');
select pg_temp.want('제품 없는 처분', (select count(*)::text from public.mfds_signal_scope where raw_signal_id = 's6'), '1');

-- ── 같은 성분 찾기 ──
create function pg_temp.same(p_seq text) returns text language sql as $$
  select string_agg(raw_signal_id || '/' || item_seq || '/' || case when is_same_item then '자기' else '남' end || '/'
                    || coverage || '/' || case when same_form then '같은꼴' else '다른꼴' end, ' ' order by ord)
    from public.mfds_signals_same_ingredient(p_seq) with ordinality as t(raw_signal_id, item_seq, item_name, entp_name,
         basis, is_same_item, coverage, same_form, shared_names, products_with_ingredient, ord) $$;
-- 오메프라졸(200000002)은 나오지 않는다. 자기 제품 → 구성이 같은 것 → 일부만 같은 것 순서.
select pg_temp.want('에스오메프라졸', pg_temp.same('200000001'),
  's1/200000001/자기/all/같은꼴 s3/200000004/남/all/다른꼴 s7/200000011/남/all/다른꼴 s3/200000003/남/part/다른꼴');
select pg_temp.want('오메프라졸', pg_temp.same('200000002'), 's2/200000002/자기/all/같은꼴 s4/200000002/자기/all/같은꼴');
select pg_temp.want('복합제', pg_temp.same('200000003'),
  's3/200000003/자기/all/같은꼴 s3/200000004/남/part/같은꼴 s7/200000011/남/part/같은꼴 s1/200000001/남/part/다른꼴');
select pg_temp.want('코드만 다른 같은 이름', pg_temp.same('200000006'), 's5/200000007/남/all/같은꼴');
select pg_temp.want('키 없는 성분은 코드로', pg_temp.same('200000008'), 's5/200000008/자기/all/같은꼴');
select pg_temp.want('이름만 온 성분', pg_temp.same('200000012'), 's8/200000012/자기/all/같은꼴');
select pg_temp.want('주성분을 모르는 제품', pg_temp.same('200000005'), null);
select pg_temp.want('이어진 이름과 쓰는 제품 수',
  (select shared_names::text || products_with_ingredient from public.mfds_signals_same_ingredient('200000001')
    where item_seq = '200000003'), '{에스오메프라졸마그네슘}4');

-- ── 못 이은 까닭 ──
select pg_temp.want('까닭', (select string_agg(raw_signal_id || ordinal || '=' || reason || coalesce('(' || gubun || ')', ''),
                                               ' ' order by raw_signal_id, ordinal) from public.mfds_signal_product_gaps()),
  's41=no_main_ingredient s42=permit_not_loaded s43=not_in_permit_data(의약외품) s44=product_not_found s45=several_candidates s81=uncoded_ingredient');

-- ── 다시 쓰면 통째로 바뀐다. 한 건이 틀리면 그 묶음은 아무것도 남기지 않는다 ──
select pg_temp.sig('s4', jsonb_build_array(pg_temp.p('200000001', 'code')));
select pg_temp.want('바꿔 넣기', (select string_agg(item_seq, ' ') from public.mfds_signal_product where raw_signal_id = 's4'),
                    '200000001');
select pg_temp.want_error('basis 와 코드가 어긋남', $q$select pg_temp.sig('s4', jsonb_build_array(pg_temp.p(null, 'code')))$q$);
select pg_temp.want('실패 뒤 보존', (select string_agg(item_seq, ' ') from public.mfds_signal_product where raw_signal_id = 's4'),
                    '200000001');
select pg_temp.want_error('없는 범위 말', $q$update public.mfds_signal_scope set scopes = array['factory'] where raw_signal_id = 's1'$q$);
select pg_temp.want_error('빈 범위', $q$update public.mfds_signal_scope set scopes = '{}' where raw_signal_id = 's1'$q$);
reset role;

-- ── 권한: 방문자·회원은 표도 함수도 못 쓴다 ──
do $$ declare r text; t text; f text;
begin
  foreach r in array array['anon', 'authenticated'] loop
    foreach t in array array['mfds_signal_scope', 'mfds_signal_product', 'mfds_item_unlisted', 'mfds_ingredient_key'] loop
      if has_table_privilege(r, 'public.' || t, 'select, insert, update, delete') then
        raise exception '% 에게 표 % 가 열려 있다', r, t;
      end if;
      if not (select relrowsecurity from pg_class where oid = ('public.' || t)::regclass) then
        raise exception '% 에 RLS 가 꺼져 있다', t;
      end if;
    end loop;
    foreach f in array array['mfds_signal_product_replace(jsonb)', 'mfds_signals_same_ingredient(text)',
                             'mfds_signal_product_gaps()'] loop
      if has_function_privilege(r, 'public.' || f, 'execute') then
        raise exception '% 에게 함수 % 가 열려 있다', r, f;
      end if;
    end loop;
  end loop;
end $$;

-- ── 허가 품목 2만 건: 1초 안에 끝나고, 허가 표를 통째로 훑지 않는다 ──
begin;
insert into public.mfds_ingredient_key (m_code, name_key, base_key, rule_version)
select 'M1' || lpad(n::text, 5, '0'), '성분' || n, '뿌리' || (n / 2), 'v1' from generate_series(0, 1999) n;
insert into public.mfds_ingredient_code (m_code, name_raw, name_norm, group_key)
select m_code, name_key, name_key, name_key from public.mfds_ingredient_key where m_code like 'M1%';
-- 13번째마다 흔한 성분(0번), 5번째마다 복합제, 50번째마다 코드 없이 이름만. 줄 너비는 실제(약 1.5KB)에 맞춘다.
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, main_codes, main_uncoded, ingr_raw, content_sha)
select (300000000 + g)::text, '품목' || g, '업체' || g % 700, '업체' || g % 700,
       case when g % 50 = 0 then '{}'
            when g % 5 = 1 then array[c.one, 'M1' || lpad(((g * 31) % 2000)::text, 5, '0')] else array[c.one] end,
       case when g % 50 = 0 then array['성분' || g % 400] else '{}' end,
       (select string_agg(md5(g::text || k), '') from generate_series(1, 45) k), repeat('0', 64)
  from generate_series(1, 20000) g
  cross join lateral (select 'M1' || lpad((case when g % 13 = 0 then 0 else (g * 7) % 2000 end)::text, 5, '0') as one) c;
insert into public.mfds_permit_item (item_seq, item_name, entp_name, entp_key, main_codes, content_sha)
select '300090000', '열두 성분', '가', '가', array_agg('M1' || lpad((n * 14)::text, 5, '0')), repeat('0', 64)
  from generate_series(0, 11) n;
insert into public.mfds_signal_scope (raw_signal_id, source_kind, scopes, input_sha, rule_version)
select 'big' || n, 'admin-action', array['items'], repeat('b', 64), 'v1' from generate_series(1, 3000) n;
insert into public.mfds_signal_product (raw_signal_id, ordinal, item_seq, basis, role)
select 'big' || n, 1, (300000000 + 1 + (n * 7) % 20000)::text, 'code', 'holder' from generate_series(1, 3000) n;
analyze public.mfds_permit_item;
analyze public.mfds_ingredient_key;
analyze public.mfds_signal_product;
do $$
declare r record; t0 timestamptz; ms numeric; scans bigint; n bigint; missing bigint; bad text := '';
begin
  for r in select * from (values ('흔한 성분', '300000013'), ('드문 성분', '300000002'), ('복합제', '300000006'),
                                 ('이름만 온 성분', '300000050'), ('열두 성분', '300090000')) as v(what, seq) loop
    scans := pg_stat_get_xact_numscans('public.mfds_permit_item'::regclass);
    t0 := clock_timestamp();
    select count(*) into n from public.mfds_signals_same_ingredient(r.seq);
    ms := round(extract(epoch from clock_timestamp() - t0) * 1000, 1);
    scans := pg_stat_get_xact_numscans('public.mfds_permit_item'::regclass) - scans;
    -- 색인을 쓰지 않고 정의 그대로 센 제품과 하나도 다르지 않아야 한다
    with ing as (
      select i.item_seq, k.base_key from public.mfds_permit_item i cross join unnest(i.main_codes) c(code)
        join public.mfds_ingredient_key k on k.m_code = c.code
      union
      select i.item_seq, k.base_key from public.mfds_permit_item i cross join unnest(i.main_uncoded) u(name)
        join public.mfds_ingredient_key k on k.name_key = u.name
    ), expected as (
      select distinct o.item_seq from ing m join ing o on o.base_key = m.base_key
        join public.mfds_signal_product p on p.item_seq = o.item_seq where m.item_seq = r.seq
    ), got as (
      select distinct item_seq from public.mfds_signals_same_ingredient(r.seq)
    )
    select count(*) into missing from expected e full join got g on g.item_seq = e.item_seq
     where e.item_seq is null or g.item_seq is null;
    raise notice '품목 2만 건 · %: % ms · 결과 %줄 · 허가 표 전체 훑기 %번', r.what, ms, n, scans;
    if n = 0 then bad := bad || r.what || ' 결과 없음; '; end if;
    if missing > 0 then bad := bad || r.what || ' 제품 ' || missing || '개 어긋남; '; end if;
    if ms >= 1000 then bad := bad || r.what || ' 1초 넘음; '; end if;
    if scans > 0 then bad := bad || r.what || ' 전체 훑기; '; end if;
  end loop;
  if bad <> '' then raise exception '%', bad; end if;
end $$;
rollback;

-- ── 되돌리기: 223 것만 사라지고 222 자료는 남는다 ──
\ir ../../web/migrations/rollback/223_mfds_signal_product_down.sql
select pg_temp.want('남은 표', (select string_agg(relname::text, ' ' order by relname) from pg_class c
    join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relkind = 'r'
     and relname in ('mfds_signal_scope', 'mfds_signal_product', 'mfds_item_unlisted', 'mfds_ingredient_key')), null);
select pg_temp.want('남은 함수', (select string_agg(proname::text, ' ') from pg_proc where proname like 'mfds\_signal%'), null);
select pg_temp.want('허가 자료', (select count(*)::text from public.mfds_permit_item), '10');
\ir ../../web/migrations/rollback/223_mfds_signal_product_down.sql
\ir ../../web/migrations/223_mfds_signal_product.sql
\echo 'mfds_signal_product: ok'
