-- 247 되돌리기 — 회사 찾기를 230 의 것으로, GMP 고시의 허가 제품 조건을 다시 넣고, 247 이 만든 함수·색인·표를 지운다. 245 보다 먼저 내린다.
-- '업체 키|-' 로 등록한 회원의 줄은 그대로 남는다(221). 명단은 247 파일에서 다시 넣는다. 손으로 더한 줄이 있으면 먼저 옮겨 적는다.
begin;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_gmp_notice(text[])'::regprocedure);
  a text := $t$     -- 247: 허가 제품이 없는 제조사도 잇는다
$t$;
  b text := $t$     where exists (select 1 from public.mfds_permit_item i where i.entp_key = c.k)
$t$;
begin
  if (length(d) - length(replace(d, a, ''))) <> length(a) then
    raise exception '247 되돌리기: member_signal_gmp_notice 의 자리를 하나로 찾지 못했다';
  end if;
  execute replace(d, a, b);
end;
$patch$;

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
  ), base as (
    select public.mfds_permit_firm_search(p_query, p_limit) as r
  ), sc as (
    select sc.raw_signal_id, sc.firm_name, sc.source_kind, public.mfds_entp_key(sc.firm_name) as k
      from q, public.mfds_signal_scope sc
     where q.k !~ '^[0-9]+$' and char_length(q.k) >= 2
       and sc.firm_name <> ''
       and strpos(public.mfds_entp_key(sc.firm_name), q.k) > 0
  ), sig as (
    -- 공개된 글이 있는 원문만(mfds_signal_pub). 허가 자료에 있는 업체는 222 쪽에 나오므로 먼저 뺀다.
    select s.k, s.firm_name, s.source_kind, p.published_date
      from sc s
      join public.mfds_signal_pub p on p.raw_signal_id = s.raw_signal_id
     where s.k <> ''
       and p.source_kind in ('recall-quality', 'admin-action')
       and not exists (select 1 from public.mfds_permit_firm i where i.entp_key = s.k)
  ), cand as (
    select s.k, mode() within group (order by s.firm_name) as entp_name,
           count(*) filter (where s.source_kind = 'recall-quality')::integer as recalls,
           count(*) filter (where s.source_kind = 'admin-action')::integer as actions,
           max(s.published_date) as last_published
      from sig s
     group by s.k
  ), cand_top as (
    select c.*, row_number() over (order by c.recalls + c.actions desc, c.k) as n
      from cand c
  )
  select jsonb_build_object(
    'query', p_query,
    'items', (select coalesce(jsonb_agg(x.it order by x.ord, x.n), '[]'::jsonb) from (
        select 0 as ord, b.n, b.it || '{"permits": true}'::jsonb as it
          from base, jsonb_array_elements(base.r -> 'items') with ordinality as b(it, n)
        union all
        select 1, c.n,
               jsonb_build_object('entp_key', c.k, 'entp_name', c.entp_name, 'entp_eng_name', null,
                                  'active', 0, 'total', 0, 'sample_items', '[]'::jsonb,
                                  'numbers', jsonb_build_array(jsonb_build_object('entp_no', null, 'entp_name', c.entp_name,
                                                                                  'active', 0, 'total', 0)),
                                  'permits', false, 'recalls', c.recalls, 'actions', c.actions,
                                  'last_published', c.last_published)
          from cand_top c
         where c.n <= (select lim from q)) x),
    'more', coalesce((select (r ->> 'more')::boolean from base), false)
            or (select count(*) from cand) > (select lim from q));
$$;
revoke all on function public.member_firm_search(text, integer) from public, anon, authenticated;
grant execute on function public.member_firm_search(text, integer) to authenticated, service_role;

drop function if exists public.member_firm_sites(text);
drop index if exists public.mfds_gmp_cert_live_idx;
drop index if exists public.mfds_permit_item_consign_gin;
drop table if exists public.member_firm_extra;

commit;
