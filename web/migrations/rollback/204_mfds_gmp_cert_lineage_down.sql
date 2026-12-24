-- 204 되돌리기 (운영 적용 뒤 문제가 생겼을 때만, 적용 담당이 실행한다)
--
-- 읽는 쪽 셋을 142·144 본문으로 돌리고 칸 둘과 표시 함수를 지운다. 원천 행은 하나도 지우지 않는다.
-- ★204 뒤에 새 표기를 적재했다면 잃는 것이 있다: 어느 행이 어느 행의 옛 표기인지(superseded_by·lineage_id).
--   그러면 화면에 같은 판정서가 두 줄로 보인다. 칸을 남기고 함수만 돌리는 편이 낫다.
-- ★firm_mfds_timeline 이 superseded_by 를 쓰고 있으면 그 함수부터 되돌린다(칸이 없으면 실행 때 실패한다).
-- 이 폴더(web/migrations/rollback/)는 번호 마이그레이션 glob(web/migrations/*.sql) 밖이다.

begin;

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
       c.last_seen_on = (select max(snapshot_on) from public.mfds_gmp_cert_snapshot) as listed_now,
       c.link_method,
       c.link_confidence
from public.mfds_gmp_cert c
where c.firm_key is not null;
revoke all on table public.kg_firm_mfds_gmp_cert from public, anon, authenticated;

create or replace function public.mfds_gmp_cert_public()
returns table (firm_key text, firm_name text, factory_addr text, product_kind text,
               dosage_group text, valid_until date, listed_now boolean, measured_on date)
language sql
stable
security definer
set search_path = public
as $$
  with latest as (select max(snapshot_on) as d from public.mfds_gmp_cert_snapshot)
  select c.firm_key, c.firm_name, c.factory_addr, c.product_kind, c.dosage_group,
         c.valid_until, c.last_seen_on = latest.d, latest.d
  from public.mfds_gmp_cert c, latest
  where c.firm_key is not null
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
  with latest as (select max(snapshot_on) as d from public.mfds_gmp_cert_snapshot),
  u as (
    select 'mfds-gmp-' || left(encode(sha256(convert_to(
             coalesce(nullif(c.bizrno, ''), 'name:' || c.firm_name), 'UTF8')), 'hex'), 12) as node_key,
           c.firm_name, c.product_kind, c.last_seen_on
    from public.mfds_gmp_cert c
    where c.firm_key is null and c.link_note = 'no_firm_node' and c.candidate_firm_key is null
  )
  select u.node_key,
         (array_agg(u.firm_name order by u.last_seen_on desc, u.firm_name))[1],
         count(*)::integer,
         string_agg(distinct u.product_kind, ',' order by u.product_kind),
         bool_or(u.last_seen_on = latest.d),
         latest.d
  from u, latest
  group by u.node_key, latest.d
  order by u.node_key
$$;
revoke all on function public.mfds_gmp_cert_new_firms_public() from public;
grant execute on function public.mfds_gmp_cert_new_firms_public() to anon, authenticated, service_role;

drop function if exists public.grm_mfds_gmp_cert_supersede(jsonb);
alter table public.mfds_gmp_cert drop constraint if exists mfds_gmp_cert_not_self_superseded;
alter table public.mfds_gmp_cert drop column if exists superseded_by, drop column if exists lineage_id;

commit;
