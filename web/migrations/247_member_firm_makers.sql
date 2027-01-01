-- 247 허가 제품이 없는 제조사도 회원 회사로 등록한다 (2026-12-31, 미적용, 대표 승인 뒤)
--
-- 앞선 것: 230(회사 찾기)·238(위탁제조업체 이름 읽기)·244(GMP 고시). 245(갱신 기한)와는 겹치지 않아 어느 쪽을 먼저 올려도 된다. 244 를 다시 적용하면 ③이 지워진다. 그때는 247 을 한 번 더 실행한다.
-- ① 회사 찾기(member_firm_search)의 후보에 두 가지를 더한다. 허가 자료에 있는 업체의 줄과 차례는 230 과 같다.
--    · 유효한 GMP 적합판정서가 있는 업체(12-31 운영 53곳, 원료의약품 52·완제의약품 1). 마지막으로 끝까지 받은 목록에 있고, 갱신되지 않았고, 유효기간이 지나지 않은 것.
--    · 사람이 확인한 제조소 명단(member_firm_extra). 허가 자료의 위탁제조업체 칸에 적힌 이름을 저절로 열지 않는다(옛 이름·머리말·해외 회사가 섞인다).
--    업체 키(법인 표기와 빈칸만 뺀 이름)가 같을 때만 한 줄로 묶는다. 허가 자료에 있는 업체 키는 그 줄 하나로만 나온다.
--    permits false 줄에 certs(판정서 수)·cert_kinds·consigned(위탁제조업체로 적힌 정상 제품 수, 명단의 회사만. 아니면 null)를 더한다.
--    이름이 바뀐 명단의 회사는 옛 이름(former_names)의 앞부분으로도 찾는다. 옛 이름으로 적힌 판정서·처분은 잇지 않는다(12-31 운영에는 없다. 생기면 제 이름의 줄로 따로 나온다).
-- ② 제조소와 적합판정서(member_firm_sites): 제조소마다 판정서의 종류·제형군·유효기간. 허가 제품이 0개인 회사 화면이 먼저 보일 것.
--    명단의 회사에는 위탁제조업체로 적힌 정상 제품을 함께 준다. 허가 자료는 지금 것이고, 제조소가 여럿인 제품(several)은 어느 곳에서 만들었는지 모른다.
--    판정서가 목록에 없는 것은 '없다'가 아니라 자료에 없는 것이다(listed 0).
-- ③ GMP 고시(member_signal_gmp_notice)에서 '허가 제품이 있어야 한다'를 뺀다. 유효한 판정서가 있어야 한다는 조건은 그대로다.
-- 되돌리기: rollback/247_member_firm_makers_down.sql

begin;

create table if not exists public.member_firm_extra (
  entp_key       text primary key,
  entp_name      text not null,
  entp_eng_name  text,
  basis          text not null check (btrim(basis) <> ''),                 -- 무엇을 보고 확인했는가
  evidence_url   text not null check (evidence_url like 'https://%'),
  checked_on     date not null,
  former_names   text[] not null default '{}',                             -- 옛 이름. basis 에 바뀐 날과 근거를 적는다
  check (entp_key <> '' and entp_key = public.mfds_entp_key(entp_name))
);
alter table public.member_firm_extra enable row level security;
revoke all on table public.member_firm_extra from public, anon, authenticated;
grant all on table public.member_firm_extra to service_role;

insert into public.member_firm_extra (entp_key, entp_name, entp_eng_name, basis, evidence_url, checked_on, former_names) values
  ('삼성바이오로직스', '삼성바이오로직스 주식회사', 'Samsung Biologics Co., Ltd.',
   '식약처 의약품 제품 허가정보의 위탁제조업체 칸에 정상 제품 26개, 허가 업체 10곳의 제조소로 적혀 있다. 허가 업체와 GMP 적합판정서 발급현황에는 없다.',
   'https://www.data.go.kr/data/15095677/openapi.do', '2026-12-31', '{}'),
  ('비티젠', '비티젠(주)', 'BTGEN',
   '2026-05-01 에스티젠바이오에서 비티젠으로 이름을 바꿨다(데일리팜 2026-04-30). 에스티젠바이오는 2022-03-01 디엠바이오에서 바꾼 이름이다(데일리팜 2022-02-28, https://www.dailypharm.com/user/news/42373). 식약처 의약품 제품 허가정보에는 아이젠피주(애플리버셉트, 202601428)의 위탁제조업체 칸에 삼성바이오로직스, 한국백신과 함께 적혀 있다. 허가 업체와 GMP 적합판정서 발급현황에는 세 이름 모두 없다.',
   'https://www.dailypharm.com/user/news/338090', '2026-12-31', '{에스티젠바이오,디엠바이오}')
on conflict (entp_key) do update set entp_name = excluded.entp_name, entp_eng_name = excluded.entp_eng_name, basis = excluded.basis,
  evidence_url = excluded.evidence_url, checked_on = excluded.checked_on, former_names = excluded.former_names;

-- 찾기가 판정서 원문(raw)까지 읽지 않게, 필요한 칸만 색인에 둔다
create index if not exists mfds_gmp_cert_live_idx on public.mfds_gmp_cert (last_seen_on, valid_until) include (firm_name, product_kind)
  where superseded_by is null;
-- 위탁제조업체 이름 → 제품. 품목 표 전체를 읽지 않는다
create index if not exists mfds_permit_item_consign_gin on public.mfds_permit_item using gin (public.mfds_consign_keys(cnsgn_manuf))
  where cnsgn_manuf is not null;
reindex index public.mfds_permit_item_consign_gin;   -- 색인은 만든 때의 이름 읽기로 굳는다. mfds_consign_keys(238)를 고치면 247 을 한 번 더 실행한다
-- 허가 자료를 저장하는 계정(service_role)이 줄을 고칠 때 색인이 이 함수를 부른다. 권한이 없으면 저장이 42501 로 멈춘다(2027-01-01 38품목).
grant execute on function public.mfds_consign_keys(text) to service_role;
analyze public.mfds_permit_item;
analyze public.mfds_gmp_cert;

create or replace function public.member_firm_search(p_query text, p_limit integer default 20)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with q as (
    select public.mfds_entp_key(p_query) as k, least(greatest(coalesce(p_limit, 20), 1), 50) as lim
  ), base as materialized (
    select public.mfds_permit_firm_search(p_query, p_limit) as r
  ), sc as materialized (
    -- 업체 키는 줄마다 한 번만 만든다(offset 0 은 아래 조건이 안으로 들어가 두 번 셈하는 것을 막는다)
    select z.* from q, (select s.raw_signal_id, s.firm_name, public.mfds_entp_key(s.firm_name) as k
                          from public.mfds_signal_scope s where s.firm_name <> '' offset 0) z
     where q.k !~ '^[0-9]+$' and char_length(q.k) >= 2 and strpos(z.k, q.k) > 0
  ), sig as (
    -- 공개된 글이 있는 원문만(mfds_signal_pub). 허가 자료에 있는 업체는 222 쪽에 나오므로 먼저 뺀다.
    select s.k, mode() within group (order by s.firm_name) as entp_name,
           count(*) filter (where p.source_kind = 'recall-quality')::integer as recalls,
           count(*) filter (where p.source_kind = 'admin-action')::integer as actions,
           max(p.published_date) as last_published
      from sc s
      join public.mfds_signal_pub p on p.raw_signal_id = s.raw_signal_id
     where s.k <> ''
       and p.source_kind in ('recall-quality', 'admin-action')
       and not exists (select 1 from public.mfds_permit_firm i where i.entp_key = s.k)
     group by s.k
  ), cert as (
    select z.k, mode() within group (order by z.firm_name) as entp_name, count(*)::integer as certs,
           jsonb_agg(distinct z.product_kind) filter (where z.product_kind <> '') as kinds
      from q, (select c.firm_name, c.product_kind, public.mfds_entp_key(c.firm_name) as k from public.mfds_gmp_cert c
                where c.superseded_by is null and c.valid_until >= (now() at time zone 'Asia/Seoul')::date
                  and c.last_seen_on = (select max(s.snapshot_on) from public.mfds_gmp_cert_snapshot s where s.complete) offset 0) z
     where q.k !~ '^[0-9]+$' and char_length(q.k) >= 2 and strpos(z.k, q.k) > 0
       and not exists (select 1 from public.mfds_permit_firm i where i.entp_key = z.k)
     group by z.k
  ), extra as (
    select x.entp_key as k, x.entp_name, x.entp_eng_name, x.former_names,
           (select count(*)::integer from public.mfds_permit_item i
             where i.cnsgn_manuf is not null and public.mfds_consign_keys(i.cnsgn_manuf) @> array[x.entp_key] and btrim(i.cancel_name) = '정상') as consigned
      from q, public.member_firm_extra x
     where q.k !~ '^[0-9]+$' and char_length(q.k) >= 2
       and (strpos(x.entp_key, q.k) > 0 or exists (select 1 from unnest(x.former_names) f where starts_with(public.mfds_entp_key(f), q.k))
            or strpos(lower(regexp_replace(coalesce(x.entp_eng_name, ''), '\s+', '', 'g')), lower(q.k)) > 0)
       and not exists (select 1 from public.mfds_permit_firm i where i.entp_key = x.entp_key)
  ), cand as (
    select k, coalesce(x.entp_name, s.entp_name, c.entp_name) as entp_name, x.entp_eng_name, x.consigned, x.former_names,
           coalesce(s.recalls, 0) as recalls, coalesce(s.actions, 0) as actions, s.last_published,
           coalesce(c.certs, 0) as certs, coalesce(c.kinds, '[]'::jsonb) as kinds
      from sig s full join cert c using (k) full join extra x using (k)
  ), cand_top as (
    select c.*, row_number() over (order by c.k = q.k desc, c.recalls + c.actions desc, c.k) as n
      from cand c, q
  )
  select jsonb_build_object(
    'query', p_query,
    'items', (select coalesce(jsonb_agg(x.it order by x.ord, x.n), '[]'::jsonb) from (
        select 0 as ord, b.n, b.it || '{"permits": true}'::jsonb as it
          from base, jsonb_array_elements(base.r -> 'items') with ordinality as b(it, n)
        union all
        select 1, c.n,
               jsonb_build_object('entp_key', c.k, 'entp_name', c.entp_name, 'entp_eng_name', c.entp_eng_name,
                                  'active', 0, 'total', 0, 'sample_items', '[]'::jsonb,
                                  'numbers', jsonb_build_array(jsonb_build_object('entp_no', null, 'entp_name', c.entp_name,
                                                                                  'active', 0, 'total', 0)),
                                  'permits', false, 'recalls', c.recalls, 'actions', c.actions,
                                  'last_published', c.last_published,
                                  'certs', c.certs, 'cert_kinds', c.kinds, 'consigned', c.consigned,
                                  'former_names', to_jsonb(coalesce(c.former_names, '{}')))
          from cand_top c
         where c.n <= (select lim from q)) x),
    'more', coalesce((select (r ->> 'more')::boolean from base), false)
            or (select count(*) from cand) > (select lim from q));
$$;
revoke all on function public.member_firm_search(text, integer) from public, anon, authenticated;
grant execute on function public.member_firm_search(text, integer) to authenticated, service_role;

create or replace function public.member_firm_sites(p_entp_key text)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with last as (
    select max(s.snapshot_on) as d, max(s.created_at) as at from public.mfds_gmp_cert_snapshot s where s.complete
  ), a as materialized (
    select c.firm_name, btrim(regexp_replace(c.factory_addr, '\s+', ' ', 'g')) as addr, c.product_kind, btrim(c.dosage_group) as scope,
           c.valid_until, c.valid_until >= (now() at time zone 'Asia/Seoul')::date as ok
      from public.mfds_gmp_cert c join last on c.last_seen_on = last.d
     where coalesce(p_entp_key, '') <> '' and c.superseded_by is null and public.mfds_entp_key(c.firm_name) = p_entp_key
  ), c as (
    -- 유효한 것만. 같은 제조소·종류·제형군에 더 늦은 판정서가 있으면 갱신된 것이다(238 과 같은 규칙)
    select distinct a.firm_name, a.addr, a.product_kind, a.scope, a.valid_until from a
     where a.ok and not exists (select 1 from a n where (n.addr, n.product_kind, n.scope) = (a.addr, a.product_kind, a.scope) and n.valid_until > a.valid_until)
  ), site as (
    select c.firm_name, c.addr, min(c.valid_until) as first_end,
           jsonb_agg(jsonb_build_object('product_kind', c.product_kind, 'scope', nullif(c.scope, ''), 'valid_until', c.valid_until)
                     order by c.product_kind, c.valid_until, c.scope) as certs
      from c group by 1, 2
  ), made as (
    select i.item_seq, i.item_name, i.entp_name, cardinality(public.mfds_consign_keys(i.cnsgn_manuf)) > 1 as several
      from public.member_firm_extra x
      join public.mfds_permit_item i on i.cnsgn_manuf is not null and public.mfds_consign_keys(i.cnsgn_manuf) @> array[x.entp_key]
     where x.entp_key = p_entp_key and btrim(i.cancel_name) = '정상'
  )
  select jsonb_build_object(
    'entp_key', p_entp_key,
    'certs', jsonb_build_object('name', '식약처 GMP 적합판정서', 'name_en', 'MFDS GMP certificates', 'url', 'https://www.data.go.kr/data/15097207/openapi.do',
                                'as_of', (select d from last), 'ok_at', (select at from last),
                                'late', coalesce((select d from last) < date_trunc('month', (now() at time zone 'Asia/Seoul')::date - 2)::date + 1, true),
                                -- 목록에 이 업체 이름으로 적힌 판정서 수(끝난 것 포함). 0 이면 자료에 없는 것이다
                                'listed', (select count(*) from a), 'valid', (select count(*) from c),
                                'last_ended', (select max(a.valid_until) from a where not a.ok)),
    'sites', (select coalesce(jsonb_agg(jsonb_build_object('name', s.firm_name, 'addr', nullif(s.addr, ''), 'certs', s.certs)
                                        order by s.firm_name, s.addr), '[]'::jsonb) from site s),
    -- 확인한 명단의 회사만. 아니면 null
    'maker', (select jsonb_build_object('entp_name', x.entp_name, 'entp_eng_name', x.entp_eng_name, 'former_names', to_jsonb(x.former_names), 'basis', x.basis, 'evidence_url', x.evidence_url,
                                        'checked_on', x.checked_on, 'total', (select count(*) from made), 'firms', (select count(distinct entp_name) from made),
                                        'items', (select coalesce(jsonb_agg(to_jsonb(m) order by m.entp_name, m.item_name, m.item_seq), '[]'::jsonb)
                                                    from (select * from made order by entp_name, item_name, item_seq limit 200) m))
                from public.member_firm_extra x where x.entp_key = p_entp_key));
$$;
revoke all on function public.member_firm_sites(text) from public, anon, authenticated;
grant execute on function public.member_firm_sites(text) to authenticated, service_role;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_gmp_notice(text[])'::regprocedure);
  a text := $t$     where exists (select 1 from public.mfds_permit_item i where i.entp_key = c.k)
$t$;
  b text := $t$     -- 247: 허가 제품이 없는 제조사도 잇는다
$t$;
begin
  if position(b in d) > 0 then return; end if;
  if (length(d) - length(replace(d, a, ''))) <> length(a) then
    raise exception '247: member_signal_gmp_notice 의 자리를 하나로 찾지 못했다';
  end if;
  execute replace(d, a, b);
end;
$patch$;

commit;
