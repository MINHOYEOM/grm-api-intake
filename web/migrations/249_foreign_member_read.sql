-- 249 해외 허가 제품 화면이 읽는 회원용 함수 (2026-12-31, 미적용)
--
-- 앞선 것: 246(저장층)·178(firm_event)·219(firm_site_link). 247 은 없어도 되고 앞뒤 어느 때 올려도 된다. 회원 시그널 목록(236~248)의 함수는 건드리지 않는다.
-- ① 246 의 읽기 함수 4개를 로그인 회원에게 연다(본문은 그대로). anon 은 닫힌 채다.
--    foreign_firm_find 는 foreign_firm_search 에 제품 이름 둘(samples)과 이어진 국내 회사 열쇠(entp_keys, 확인된 것만)를 더한 것이다.
-- ② foreign_counts_for_entp  국내 회사 하나의 개수: 국내 / 미국 / EU / 라벨에 제조소로 적힌 미국 제품. 네 수를 더하지 않는다.
-- ③ foreign_items_for_entp   국내 회사에 이어진 해외 허가 목록. 표기가 여럿인 회사의 같은 허가를 한 줄로 묶는다(반환 모양은 foreign_permit_items 와 같다).
-- ④ foreign_signals_for_entp·foreign_signals_for_firm  해외 시그널
--      회수      미국 회수 원문(openFDA)의 NDC 가 그 회사 제품이거나, 허가번호가 그 회사가 가진 허가일 때만 제품에 붙인다(level product).
--                성분 번호나 제품 이름으로는 잇지 않는다. 번호로 이어지지 않고 회수 회사 이름이 완전히 같으면 회사 단위(level company).
--      483·경고서한  받은 회사 이름이 완전히 같을 때만, 회사 단위. 사이트에 공개된 문서만.
--      수입경보   firm_site_link 가 주소로 시설을 확인했고 회사 이름도 같은 것만(level site). 지금 등재된 것만.
--      이름은 foreign_permit_sync.holder_key 와 같은 규칙(foreign_holder_key)으로 견준다. 법인 표기까지 같아야 한다.
-- 나가지 않는 것: 확인 전 후보(candidate)·아닌 것(rejected)·끝난 계열(ended_on)의 잇기, 근거 메모(basis·evidence_url·checked_on).
-- 없는 것: 부형제, 회사 허가 제품의 라벨 날짜(246 이 저장하지 않는다). 회수는 수집을 시작한 뒤 공개분만 있다(recall_from).
-- 되돌리기: rollback/249_foreign_member_read_down.sql. 246 을 내리려면 249 를 먼저 내린다.
-- 돌려주는 값은 코드값과 원문뿐이다. 화면 문구는 넣지 않는다.

begin;

grant execute on function public.foreign_firm_search(text, integer) to authenticated;
grant execute on function public.foreign_permit_items(text, text, integer, integer, text) to authenticated;
grant execute on function public.foreign_made_items(text, text, integer, integer) to authenticated;
grant execute on function public.foreign_firms_for_entp(text) to authenticated;

-- foreign_permit_sync.holder_key 의 SQL 판. 12-31 운영의 회사 표기 10,441개에서 결과가 모두 같았다. 한쪽을 고치면 다른 쪽도 고친다.
create or replace function public.foreign_holder_key(p_name text)
returns text
language sql
immutable
set search_path = public
as $$
  select btrim(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(
           replace(lower(coalesce(p_name, '')), '&', ' and '),
           '\m([a-z])\.(?=[a-z]\.)', '\1', 'g'), '[''’`]', '', 'g'), '[^\w]+', ' ', 'g'),
           '\mincorporated\M', 'inc', 'g'), '\mcorporation\M', 'corp', 'g'), '\mlimited\M', 'ltd', 'g'), '\mcompany\M', 'co', 'g'), ' +', ' ', 'g'))
$$;

-- 회원에게 보여도 되는 잇기만. 아래 함수는 모두 이것으로 회사를 고른다.
create or replace function public.foreign_member_links(p_entp_key text)
returns table (country text, holder_key text, holder_name text, grp text)
language sql
stable
set search_path = public
as $$
  select l.country, l.holder_key, f.holder_name, case when l.relation = 'same_company' then 'own' else 'affiliates' end
    from public.foreign_firm_link l
    join public.foreign_permit_firm f on f.country = l.country and f.holder_key = l.holder_key
   where l.entp_key = p_entp_key and p_entp_key <> '' and l.status in ('auto', 'confirmed')
     and (l.ended_on is null or l.ended_on > (now() at time zone 'Asia/Seoul')::date)
$$;

-- 이어진 회사들의 제품 줄. 허가번호(base) 하나는 한 상태(cls)와 한 갈래(grp)에만 든다: 자신의 허가이면 own, 계열만의 것이면 affiliates.
create or replace function public.foreign_member_rows(p_entp_key text)
returns table (country text, base text, has_permit boolean, cls text, grp text, item public.foreign_permit_item)
language sql
stable
set search_path = public
as $$
  with a as (
    select i, l.grp, public.foreign_permit_status(i.source, i.is_active, i.status_raw) as st,
           public.foreign_permit_base(i.country, i.permit_no) is not null as has_permit,
           coalesce(public.foreign_permit_base(i.country, i.permit_no), i.source || ':' || i.product_key) as base
      from public.foreign_member_links(p_entp_key) l
      join public.foreign_permit_item i on i.country = l.country and i.holder_key = l.holder_key
     where i.gone_on is null),
  b as (
    select a.*, case when bool_or(st = 'active') over w then 'active' when bool_or(st = 'discontinued') over w then 'discontinued'
                     else 'tentative' end as cls
      from a where st is not null window w as (partition by (i).country, base))
  select (i).country, base, has_permit, cls,
         case when bool_or(grp = 'own') over (partition by (i).country, base) then 'own' else 'affiliates' end, i
    from b where cls <> 'active' or st = 'active'
$$;

create or replace function public.foreign_firm_find(p_query text, p_limit integer default 20)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select jsonb_build_object('items', coalesce(jsonb_agg(x.j || jsonb_build_object(
           'samples', (select coalesce(jsonb_agg(s.product_name order by s.product_name), '[]'::jsonb)
                         from (select distinct i.product_name from public.foreign_permit_item i
                                where i.country = x.j->>'country' and i.holder_key = x.j->>'holder_key' and i.gone_on is null
                                  and public.foreign_permit_status(i.source, i.is_active, i.status_raw) is not null
                                order by i.product_name limit 2) s),
           'entp_keys', (select coalesce(jsonb_agg(l.entp_key order by l.entp_key), '[]'::jsonb) from public.foreign_firm_link l
                          where l.country = x.j->>'country' and l.holder_key = x.j->>'holder_key' and l.status in ('auto', 'confirmed')
                            and (l.ended_on is null or l.ended_on > (now() at time zone 'Asia/Seoul')::date))) order by x.n), '[]'::jsonb))
    from jsonb_array_elements(public.foreign_firm_search(p_query, p_limit)) with ordinality x(j, n);
$$;

create or replace function public.foreign_counts_for_entp(p_entp_key text)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  -- 네 갈래를 더한 수는 주지 않는다. n_unmarked 는 모든 라벨에 원 포장 표시가 없는 줄이고 n_permits·n_other 에 넣지 않는다.
  with b as (
    select r.country, r.grp, r.base, bool_or(r.has_permit) as has_permit, min(r.cls) as cls,
           bool_and((r.item).is_original_packager is false) as unmarked
      from public.foreign_member_rows(p_entp_key) r group by 1, 2, 3),
  n as (
    select c.country, g.grp, jsonb_build_object(
             'n_permits', count(*) filter (where cls = 'active' and has_permit and not unmarked),
             'n_other', count(*) filter (where cls = 'active' and not has_permit and not unmarked),
             'n_unmarked', count(*) filter (where cls = 'active' and unmarked),
             'n_discontinued', count(*) filter (where cls = 'discontinued'),
             'n_tentative', count(*) filter (where cls = 'tentative')) as j
      from (values ('US'), ('EU')) c(country) cross join (values ('own'), ('affiliates')) g(grp)
      left join b on b.country = c.country and b.grp = g.grp
     group by 1, 2)
  select jsonb_build_object(
    'domestic', (select count(*) from public.mfds_permit_item i where i.entp_key = p_entp_key and i.cancel_name = '정상'),
    'us', (select jsonb_object_agg(grp, j) from n where country = 'US'),
    'eu', (select jsonb_object_agg(grp, j) from n where country = 'EU'),
    'made', jsonb_build_object('rx', public.foreign_made_items(p_entp_key, 'rx', 1)->'total',
                               'otc', public.foreign_made_items(p_entp_key, 'otc', 1)->'total'));
$$;

create or replace function public.foreign_items_for_entp(p_entp_key text, p_country text, p_group text default 'own',
                                                         p_limit integer default 50, p_offset integer default 0,
                                                         p_status text default 'active')
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with a as materialized (
    select r.base, r.has_permit, (r.item).* from public.foreign_member_rows(p_entp_key) r
     where r.country = p_country and r.grp = p_group and r.cls = p_status),
  g as (
    select base, bool_or(has_permit) as has_permit,
           (array_agg(product_name order by (source = 'us_ndc'), product_key))[1] as name,
           bool_and(is_original_packager is false) as unmarked
      from a group by base),
  p as (select g.*, row_number() over (order by name, base) as rn from g
         order by name, base limit least(greatest(coalesce(p_limit, 50), 1), 200) offset greatest(coalesce(p_offset, 0), 0)),
  d as (
    select a.base,
           (array_agg(generic_name order by product_key) filter (where generic_name is not null))[1] as generic,
           (array_agg(permit_kind order by (source = 'us_ndc'), product_key))[1] as kind,
           (array_agg(atc_code order by product_key) filter (where atc_code is not null))[1] as atc,
           min(permit_date) filter (where source <> 'us_ndc') as approved_on,
           min(permit_date) filter (where source = 'us_ndc') as marketed_on,
           jsonb_agg(jsonb_build_object(
             'source', source, 'product_key', product_key, 'ndc', case when source = 'us_ndc' then split_part(product_key, '#', 1) end,
             'firm', holder_name, 'name', product_name, 'form', dosage_form, 'route', route,
             'ingredients', ingr_names, 'strengths', ingr_strengths, 'ingredient_ids', ingr_ids, 'rx_otc', rx_otc,
             'status', status_raw, 'original_packager', is_original_packager, 'packages', packages,
             'url', case source
               when 'us_ndc' then 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=' || source_ref
               when 'us_drugsfda' then 'https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo='
                                       || regexp_replace(source_ref, '\D', '', 'g')
               else source_ref end) order by (source = 'us_ndc'), product_key) as products
      from a where a.base in (select base from p) group by a.base)
  select jsonb_build_object(
    'status', p_status, 'group', p_group, 'total', (select count(*) from g),
    'as_of', (select min(last_ok) from public.foreign_permit_state s where s.source in (select source from a)),
    'items', coalesce(jsonb_agg(jsonb_build_object('permit_no', case when p.has_permit then p.base end, 'name', p.name,
      'permit_holder', (select min(h.holder_name) from public.foreign_permit_item h
                         where p.has_permit and h.permit_no = p.base and h.source <> 'us_ndc' and h.gone_on is null),
      'unmarked', p.unmarked, 'generic', d.generic, 'kind', d.kind, 'atc', d.atc,
      'approved_on', d.approved_on, 'marketed_on', d.marketed_on, 'products', d.products) order by p.rn), '[]'::jsonb))
    from p join d using (base);
$$;

-- p_firms = [{country, holder_key, name, grp}]. 회원에게 직접 열지 않는다.
create or replace function public.foreign_signals_of(p_firms jsonb, p_limit integer, p_offset integer)
returns jsonb
language sql
stable
set search_path = public
as $$
  with f as materialized (
    select x.country, x.holder_key, x.name, x.grp
      from jsonb_to_recordset(p_firms) as x(country text, holder_key text, name text, grp text) where x.holder_key <> ''),
  fk as materialized (   -- 이름 하나에 한 줄. 자신의 허가 회사가 먼저다
    select holder_key, (array_agg(name order by (grp = 'own') desc nulls last, country desc))[1] as name,
           (array_agg(grp order by (grp = 'own') desc nulls last))[1] as grp
      from f group by holder_key),
  fi as materialized (
    select i.source, i.holder_key, split_part(i.product_key, '#', 1) as ndc, public.foreign_permit_base('US', i.permit_no) as permit,
           jsonb_build_object('name', i.product_name, 'strengths', i.ingr_strengths) as product
      from f join public.foreign_permit_item i on i.country = f.country and i.holder_key = f.holder_key
     where f.country = 'US' and i.gone_on is null),
  rr as materialized (
    select r.raw_signal_id, r.document_id, r.published_date, r.title, r.firm_name, r.official_url,
           case when pg_input_is_valid(r.raw_json, 'jsonb') then r.raw_json::jsonb end as j
      from public.raw_signals r where r.source = 'OpenFDA Recall'),
  hit as (
    select r.raw_signal_id, fi.holder_key, fi.ndc, fi.permit, fi.product, 1 as w
      from rr r cross join lateral jsonb_array_elements_text(
             case when jsonb_typeof(r.j #> '{openfda,product_ndc}') = 'array' then r.j #> '{openfda,product_ndc}' else '[]' end) x(v)
      join fi on fi.source = 'us_ndc' and fi.ndc = x.v
    union all   -- 허가번호는 그 회사가 허가를 가진 것(Drugs@FDA)만. 남의 허가로 라벨을 낸 회사에는 붙이지 않는다
    select r.raw_signal_id, fi.holder_key, null, fi.permit, fi.product, 2
      from rr r cross join lateral jsonb_array_elements_text(
             case when jsonb_typeof(r.j #> '{openfda,application_number}') = 'array' then r.j #> '{openfda,application_number}' else '[]' end) x(v)
      join fi on fi.source = 'us_drugsfda' and fi.permit = x.v),
  prod as (
    select h.raw_signal_id, min(h.w) as w, (array_agg(fk.name order by h.w, (fk.grp = 'own') desc nulls last, fk.name))[1] as holder,
           (array_agg(fk.grp order by h.w, (fk.grp = 'own') desc nulls last, fk.name))[1] as grp,
           coalesce(jsonb_agg(distinct h.permit) filter (where h.permit is not null), '[]') as permits,
           coalesce(jsonb_agg(distinct h.ndc) filter (where h.ndc is not null), '[]') as ndcs,
           jsonb_agg(distinct h.product) as products
      from hit h join fk using (holder_key) group by h.raw_signal_id),
  s as (
    select r.raw_signal_id as id, 'fda_recall' as kind, case when p.w is null then 'company' else 'product' end as level,
           case p.w when 1 then 'ndc' when 2 then 'permit' else 'firm_name' end as by, nullif(r.published_date, '')::date as at,
           r.title, r.firm_name as firm, coalesce(p.grp, c.grp) as grp, coalesce(p.holder, c.name) as holder,
           coalesce(p.permits, '[]') as permits, coalesce(p.ndcs, '[]') as ndcs, coalesce(p.products, '[]') as products,
           r.j ->> 'classification' as class, r.j ->> 'reason_for_recall' as reason, r.document_id as recall_no,
           nullif(btrim(concat_ws(' ', r.j ->> 'code_info', r.j ->> 'more_code_info')), '') as lots,
           null::date as inspected_on, null::integer as public_findings, '[]'::jsonb as cfr_refs,
           r.raw_signal_id, r.document_id as doc_id, null::jsonb as site, null::text as alert_no, null::date as listed_as_of, r.official_url as url
      from rr r left join prod p using (raw_signal_id)
      left join fk c on c.holder_key = public.foreign_holder_key(r.firm_name)
     where p.w is not null or c.holder_key is not null
    union all
    select e.event_id, e.event_kind, 'company', 'firm_name', e.event_date, r.title, e.firm_name, c.grp, c.name, '[]', '[]', '[]',
           null, null, null, null, e.occurred_on, g.n, g.refs, e.source_ref, e.doc_id,
           jsonb_build_object('fei', case when e.match_basis = 'fei' then e.fei end,
             'city', a.city, 'state', a.state, 'country', e.country_key), null, null, r.official_url
      from (select e.*, public.foreign_holder_key(e.firm_name) as k from public.firm_event e
             where e.event_kind in ('fda_483', 'fda_warning_letter') offset 0) e
      join fk c on c.holder_key = e.k
      left join public.raw_signals r on r.raw_signal_id = e.source_ref
      left join lateral (select i.city, i.state from public.fda_inspections i where e.match_basis = 'fei' and i.fei_number = e.fei
                          order by i.inspection_end_date desc nulls last limit 1) a on true
      cross join lateral (   -- 공개된 지적만. findings_public_read 정책과 같은 세 조건
        select count(distinct d.finding_id)::integer as n, coalesce(jsonb_agg(distinct c.v) filter (where c.v is not null), '[]') as refs
          from public.findings d left join lateral jsonb_array_elements_text(case when jsonb_typeof(d.cfr_refs) = 'array' then d.cfr_refs else '[]' end) c(v) on true
         where d.raw_signal_id = e.source_ref and d.scope_status = 'ok' and d.review_status <> 'rejected'
           and (d.finding_text_ko <> '' or d.finding_language = 'KO')) g
     where g.n > 0
    union all
    select * from (
      select distinct on (l.alert_no, l.firm_key) 'ia:' || k.source_ref, 'fda_import_alert', 'site', 'site', l.firm_published, null::text, l.firm_name,
             c.grp, c.name, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, null::text, null::text, null::text, null::text,
             null::date, null::integer, '[]'::jsonb, null::text, null::text,
             jsonb_build_object('fei', k.fei, 'city', l.city, 'state', null, 'country',
               coalesce((select min(e.country_key) from public.firm_event e where e.source_ref = k.source_ref and e.event_kind = 'fda_import_alert'), l.country)), l.alert_no, l.last_seen, null::text
        from public.firm_site_link k
        join public.import_alert_listing l on l.alert_no || '|' || l.firm_key = k.source_ref and l.active
        join fk c on c.holder_key = public.foreign_holder_key(l.firm_name)
       where k.kind = 'fda_import_alert' and k.basis in ('name_address', 'name_zip', 'by_hand_address')
       order by l.alert_no, l.firm_key, k.only_site desc, k.fei) ia),
  p as (select s.*, row_number() over (order by at desc nulls last, id) as rn from s
         order by at desc nulls last, id limit least(greatest(coalesce(p_limit, 50), 1), 100) offset greatest(coalesce(p_offset, 0), 0))
  select jsonb_build_object(
    'total', (select count(*) from s),
    'counts', (select coalesce(jsonb_object_agg(kind, n), '{}') from (select kind, count(*) as n from s group by kind) z),
    'recall_from', (select min(nullif(published_date, '')) from rr),
    'items', coalesce(jsonb_agg(jsonb_build_object('id', id, 'kind', kind, 'level', level, 'by', by, 'date', at, 'title', title, 'firm', firm,
      'group', grp, 'holder', holder, 'permits', permits, 'ndcs', ndcs, 'products', products, 'class', class, 'reason', reason, 'recall_no', recall_no, 'lots', lots,
      'inspected_on', inspected_on, 'public_findings', public_findings, 'cfr_refs', cfr_refs,
      'raw_signal_id', raw_signal_id, 'doc_id', doc_id, 'site', site, 'alert_no', alert_no, 'listed_as_of', listed_as_of, 'url', url)
      order by rn), '[]'::jsonb))
    from p;
$$;

create or replace function public.foreign_signals_for_entp(p_entp_key text, p_limit integer default 50, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select public.foreign_signals_of(coalesce((select jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name, 'grp', grp))
                                               from public.foreign_member_links(p_entp_key)), '[]'::jsonb), p_limit, p_offset);
$$;

create or replace function public.foreign_signals_for_firm(p_country text, p_holder_key text, p_limit integer default 50, p_offset integer default 0)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select public.foreign_signals_of(coalesce((select jsonb_agg(jsonb_build_object('country', country, 'holder_key', holder_key, 'name', holder_name))
                                               from public.foreign_permit_firm where country = p_country and holder_key = p_holder_key), '[]'::jsonb), p_limit, p_offset);
$$;

revoke all on function public.foreign_holder_key(text) from public, anon, authenticated;
revoke all on function public.foreign_member_links(text) from public, anon, authenticated;
revoke all on function public.foreign_member_rows(text) from public, anon, authenticated;
revoke all on function public.foreign_signals_of(jsonb, integer, integer) from public, anon, authenticated;
revoke all on function public.foreign_firm_find(text, integer) from public, anon, authenticated;
revoke all on function public.foreign_counts_for_entp(text) from public, anon, authenticated;
revoke all on function public.foreign_items_for_entp(text, text, text, integer, integer, text) from public, anon, authenticated;
revoke all on function public.foreign_signals_for_entp(text, integer, integer) from public, anon, authenticated;
revoke all on function public.foreign_signals_for_firm(text, text, integer, integer) from public, anon, authenticated;
grant execute on function public.foreign_holder_key(text) to service_role;
grant execute on function public.foreign_member_links(text) to service_role;
grant execute on function public.foreign_member_rows(text) to service_role;
grant execute on function public.foreign_signals_of(jsonb, integer, integer) to service_role;
grant execute on function public.foreign_firm_find(text, integer) to authenticated, service_role;
grant execute on function public.foreign_counts_for_entp(text) to authenticated, service_role;
grant execute on function public.foreign_items_for_entp(text, text, text, integer, integer, text) to authenticated, service_role;
grant execute on function public.foreign_signals_for_entp(text, integer, integer) to authenticated, service_role;
grant execute on function public.foreign_signals_for_firm(text, text, integer, integer) to authenticated, service_role;

commit;
