-- 231 회원 회사 찾기 첫 호출을 빠르게: '공개된 글이 있는 식약처 원문'을 작은 표에 미리 둔다.
-- 운영 12-29: 227 적용 뒤 member_firm_search('제약') 첫 호출 7.2초(함수 제한 5초), 두 번째부터 200~240ms.
-- 후보 업체 원문(606건)마다 raw_signals(공개일)·findings(공개된 글 있음)를 한 줄씩 디스크에서 읽은 탓이다.
--
--   mfds_signal_pub   식약처 원문 가운데 공개 조건(findings_public_read 와 같은 식)을 만족하는 글이 하나라도 있는 것:
--                     원문 번호·종류·공개일. 지적 글이 들어오고·고쳐지고·숨겨지고·되살려지고·지워질 때마다
--                     findings 의 줄 트리거가 그 원문 하나를 다시 센다 — 따로 돌리는 갱신이 없어 낡지 않는다.
--   member_firm_search  227 과 같은 결과. 후보 업체 원문을 raw_signals·findings 대신 이 표에서 읽고,
--                     허가 자료에 있는 업체는 먼저 뺀다(허가 업체는 222 쪽 결과로 나온다).
--   findings 색인      식약처 실사 지적을 제조소 업체 키로 찾는 색인(227 member_signal_list_for 의 실사 갈래).
--                     지금은 식약처 실사 지적 전부를 읽은 뒤 업체로 거른다.
-- 되돌리기: rollback/231_member_signal_pub_cache_down.sql (member_firm_search 는 227 본문으로).

create table if not exists public.mfds_signal_pub (
  raw_signal_id   text primary key,
  source_kind     text not null,
  published_date  text not null
);
alter table public.mfds_signal_pub enable row level security;
revoke all on public.mfds_signal_pub from public, anon, authenticated;
grant all on public.mfds_signal_pub to service_role;

-- 원문 하나를 다시 센다. 공개된 글이 있으면 넣고(공개일은 원문에서), 없으면 뺀다.
create or replace function public.mfds_signal_pub_refresh(p_raw_signal_id text)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if p_raw_signal_id is null or p_raw_signal_id = '' then
    return;
  end if;
  if exists (select 1 from public.findings f
              where f.raw_signal_id = p_raw_signal_id and f.source = 'MFDS'
                and f.scope_status = 'ok' and f.review_status <> 'rejected'
                and (f.finding_text_ko <> '' or f.finding_language = 'KO')) then
    insert into public.mfds_signal_pub (raw_signal_id, source_kind, published_date)
    select r.raw_signal_id, r.source_kind, r.published_date
      from public.raw_signals r
     where r.raw_signal_id = p_raw_signal_id and r.source = 'MFDS'
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
    on conflict (raw_signal_id) do update
      set source_kind = excluded.source_kind, published_date = excluded.published_date;
  else
    delete from public.mfds_signal_pub where raw_signal_id = p_raw_signal_id;
  end if;
end;
$$;

create or replace function public.mfds_signal_pub_on_finding()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  if tg_op in ('UPDATE', 'DELETE') then
    perform public.mfds_signal_pub_refresh(old.raw_signal_id);
  end if;
  if tg_op in ('INSERT', 'UPDATE') and (tg_op = 'INSERT' or new.raw_signal_id is distinct from old.raw_signal_id) then
    perform public.mfds_signal_pub_refresh(new.raw_signal_id);
  end if;
  return null;
end;
$$;

-- 식약처 줄만 깨운다. 공개 여부를 바꾸는 칸이 그대로인 고침(분류·번역 보조 칸 등)은 건너뛴다.
drop trigger if exists mfds_signal_pub_ins on public.findings;
drop trigger if exists mfds_signal_pub_upd on public.findings;
drop trigger if exists mfds_signal_pub_del on public.findings;
create trigger mfds_signal_pub_ins after insert on public.findings
  for each row when (new.source = 'MFDS')
  execute function public.mfds_signal_pub_on_finding();
create trigger mfds_signal_pub_upd after update on public.findings
  for each row when ((old.source = 'MFDS' or new.source = 'MFDS')
                     and (old.raw_signal_id, old.source, old.scope_status, old.review_status, old.finding_text_ko, old.finding_language)
                         is distinct from
                         (new.raw_signal_id, new.source, new.scope_status, new.review_status, new.finding_text_ko, new.finding_language))
  execute function public.mfds_signal_pub_on_finding();
create trigger mfds_signal_pub_del after delete on public.findings
  for each row when (old.source = 'MFDS')
  execute function public.mfds_signal_pub_on_finding();

-- 지금 있는 것을 한 번 채운다(트리거가 생긴 같은 거래 안이라 사이에 빠지는 줄이 없다).
insert into public.mfds_signal_pub (raw_signal_id, source_kind, published_date)
select r.raw_signal_id, r.source_kind, r.published_date
  from public.raw_signals r
 where r.source = 'MFDS' and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
   and exists (select 1 from public.findings f
                where f.raw_signal_id = r.raw_signal_id and f.source = 'MFDS'
                  and f.scope_status = 'ok' and f.review_status <> 'rejected'
                  and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
on conflict (raw_signal_id) do update
  set source_kind = excluded.source_kind, published_date = excluded.published_date;

revoke all on function public.mfds_signal_pub_refresh(text) from public, anon, authenticated;
revoke all on function public.mfds_signal_pub_on_finding() from public, anon, authenticated;
grant execute on function public.mfds_signal_pub_refresh(text) to service_role;

create index if not exists findings_mfds_insp_firm_key_idx
  on public.findings (public.mfds_entp_key(firm_name))
  where source = 'MFDS' and document_type = 'gmp-inspection'
    and scope_status = 'ok' and review_status <> 'rejected';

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
       and not exists (select 1 from public.mfds_permit_item i where i.entp_key = s.k)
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
