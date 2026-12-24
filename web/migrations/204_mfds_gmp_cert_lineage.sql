-- 204 식약처 GMP 적합판정 — 같은 판정서의 표기가 바뀌어도 이어지게 한다 (2026-12-24)
--
-- 문제: cert_id 는 원천 행 **전체 칸**의 해시라, 원천이 칸 하나만 고쳐도 새 행이 된다. 2026-12-24 실측에서
--   원천이 제형군 칸을 채우면서 567행 중 565행의 cert_id 가 바뀌었다. 그대로 넣으면 같은 판정서가 두 벌이 되고
--   처음 본 날(first_seen_on)이 끊긴다.
-- 고침: 행 = '표기 한 벌', 판정서 = '이어진 행의 묶음'. cert_id 는 그대로 두고 칸 둘을 더한다.
--   lineage_id    그 판정서를 처음 본 행의 cert_id(묶음 이름). 첫 행은 자기 자신.
--   superseded_by 같은 판정서의 새 표기 행. 비어 있으면 지금 쓰는 표기.
--   옛 행의 raw·first_seen_on·last_seen_on 은 고치지 않는다. 짝짓기는 mfds_gmp_cert_snapshot.py settle_lineage().
-- 읽는 쪽 셋(142 mfds_gmp_cert_public · 142 뷰 kg_firm_mfds_gmp_cert · 144 mfds_gmp_cert_new_firms_public):
--   ① superseded_by 가 채워진 옛 표기 행을 뺀다. ② '현재 목록에 있음'을 **가장 최근의 완전한 스냅샷 이후에**
--   본 행으로 판정한다(>=) — 적재가 중간에 멈춘 날 이미 넣은 행이 '목록에 없음'으로 보이지 않게.
--   반환 칸·정렬·권한은 그대로다.
-- firm_mfds_timeline(203)은 찾아보기 팀 소관이라 여기서 고치지 않는다.
--
-- 사람이 정한 연결(143·145)은 사업자번호 + 판정서 업체명 기준이라 새 표기 행에도 그대로 붙는다.
-- 적재 순서: 새 행 → 업체 연결 → 옛 표기 표시. 표시가 먼저면 연결 전까지(연결이 실패하면 다시 돌릴 때까지)
--   업체 화면에서 판정서가 빠진다. 그래서 아래 함수도 '옛 행은 연결됐는데 새 행이 연결되지 않은' 짝은 표시하지 않는다.
-- 적용 순서: 204 → firm_mfds_timeline 이 superseded_by 를 보게 → 적재. 적용만으로는 화면 값이 바뀌지 않는다
--   (superseded_by 가 모두 비어 있고, 완전한 스냅샷은 11-11 하나·모든 행이 11-11 이후).
-- 되돌리기: rollback/204_mfds_gmp_cert_lineage_down.sql. 적용은 대표 승인 뒤.

begin;

alter table public.mfds_gmp_cert
  add column if not exists lineage_id    text,
  add column if not exists superseded_by text references public.mfds_gmp_cert (cert_id);
alter table public.mfds_gmp_cert drop constraint if exists mfds_gmp_cert_not_self_superseded;
alter table public.mfds_gmp_cert add constraint mfds_gmp_cert_not_self_superseded
  check (superseded_by <> cert_id);

update public.mfds_gmp_cert set lineage_id = cert_id where lineage_id is null;

comment on column public.mfds_gmp_cert.lineage_id is
  '같은 판정서 묶음의 이름 = 처음 본 행의 cert_id. first_seen_on 은 묶음에서 물려받는다. 204';
comment on column public.mfds_gmp_cert.superseded_by is
  '같은 판정서의 새 표기 행(cert_id). 비어 있으면 지금 쓰는 표기. 204';

-- 옛 표기 표시. {옛 cert_id: 새 cert_id} 를 받아 한 번에 처리하고 고친 행 수를 돌려준다(멱등).
-- 같은 묶음이 아니거나, 새 행 자신이 옛 표기이거나, 새 행만 업체와 이어지지 않았으면 고치지 않는다 — 호출한 쪽이 수가 모자란 것을 보고 멈춘다.
create or replace function public.grm_mfds_gmp_cert_supersede(p_pairs jsonb)
returns integer
language sql
volatile
security definer
set search_path = public
as $$
  with p as (
    select key as old_id, value as new_id from jsonb_each_text(coalesce(p_pairs, '{}'::jsonb))
  ),
  u as (
    update public.mfds_gmp_cert o
       set superseded_by = n.cert_id
      from p join public.mfds_gmp_cert n on n.cert_id = p.new_id
     where o.cert_id = p.old_id
       and o.cert_id <> n.cert_id
       and coalesce(o.lineage_id, o.cert_id) = n.lineage_id
       and n.superseded_by is null
       and (o.firm_key is null or n.firm_key is not null)
    returning 1
  )
  select count(*)::integer from u
$$;
revoke all on function public.grm_mfds_gmp_cert_supersede(jsonb) from public, anon, authenticated;
grant execute on function public.grm_mfds_gmp_cert_supersede(jsonb) to service_role;

create or replace view public.kg_firm_mfds_gmp_cert
with (security_invoker = true) as
select c.firm_key,
       '식약처 GMP 적합판정'::text as relation,
       c.cert_id,
       c.firm_name,
       c.factory_addr        as site,
       c.product_kind,
       c.dosage_group,
       null::date            as judged_on,          -- 원천에 판정일 칸이 없다(2026-11-11 실측)
       (c.valid_until - interval '3 years' + interval '1 day')::date as judged_on_est,
       c.valid_until,
       c.last_seen_on >= (select max(snapshot_on) from public.mfds_gmp_cert_snapshot where complete) as listed_now,
       c.link_method,
       c.link_confidence
from public.mfds_gmp_cert c
where c.firm_key is not null and c.superseded_by is null;
revoke all on table public.kg_firm_mfds_gmp_cert from public, anon, authenticated;

create or replace function public.mfds_gmp_cert_public()
returns table (firm_key text, firm_name text, factory_addr text, product_kind text,
               dosage_group text, valid_until date, listed_now boolean, measured_on date)
language sql
stable
security definer
set search_path = public
as $$
  with latest as (select max(snapshot_on) as d from public.mfds_gmp_cert_snapshot where complete)
  select c.firm_key, c.firm_name, c.factory_addr, c.product_kind, c.dosage_group,
         c.valid_until, c.last_seen_on >= latest.d, latest.d
  from public.mfds_gmp_cert c, latest
  where c.firm_key is not null and c.superseded_by is null
  order by c.firm_key, c.valid_until desc nulls last, c.cert_id
$$;
revoke all on function public.mfds_gmp_cert_public() from public;
grant execute on function public.mfds_gmp_cert_public() to anon, authenticated, service_role;

create or replace function public.mfds_gmp_cert_new_firms_public()
returns table (node_key text, firm_name text, cert_count integer, product_kinds text,
               listed_now boolean, measured_on date)
language sql
stable
security definer
set search_path = public
as $$
  with latest as (select max(snapshot_on) as d from public.mfds_gmp_cert_snapshot where complete),
  u as (
    select 'mfds-gmp-' || left(encode(sha256(convert_to(
             coalesce(nullif(c.bizrno, ''), 'name:' || c.firm_name), 'UTF8')), 'hex'), 12) as node_key,
           c.firm_name, c.product_kind, c.last_seen_on
    from public.mfds_gmp_cert c
    where c.firm_key is null and c.link_note = 'no_firm_node' and c.candidate_firm_key is null
      and c.superseded_by is null
  )
  select u.node_key,
         (array_agg(u.firm_name order by u.last_seen_on desc, u.firm_name))[1],
         count(*)::integer,
         string_agg(distinct u.product_kind, ',' order by u.product_kind),
         bool_or(u.last_seen_on >= latest.d),
         latest.d
  from u, latest
  group by u.node_key, latest.d
  order by u.node_key
$$;
revoke all on function public.mfds_gmp_cert_new_firms_public() from public;
grant execute on function public.mfds_gmp_cert_new_firms_public() to anon, authenticated, service_role;

commit;
