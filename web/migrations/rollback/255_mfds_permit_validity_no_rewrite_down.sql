-- 255 되돌리기 — 245(>= 판 날짜) 모양으로. 화면이 판 날짜로 다시 거르므로, 지금 판에 든 줄(gone_on 이 빈 줄)의 본 날을 판 날짜로 한 번 올린다.
begin;

update public.mfds_permit_validity v set last_seen_on = (s.state ->> 'full_on')::date
  from public.mfds_permit_sync_state s
 where s.job = 'validity' and v.gone_on is null and v.last_seen_on < (s.state ->> 'full_on')::date;

do $patch$
declare
  cond_old text := $t$v.gone_on is null and exists (select 1 from public.mfds_permit_sync_state s where s.job = 'validity' and s.state ? 'full_on')$t$;
  cond_new text := $t$v.last_seen_on >= (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity')$t$;
  seen_old text := $t$'seen_on', (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity'))$t$;
  seen_new text := $t$'seen_on', v.last_seen_on)$t$;
  x record;
  d text;
begin
  for x in select * from (values ('public.member_signal_renewals(text[])', false), ('public.mfds_permit_item_detail(text)', true)) v(fn, detail) loop
    d := pg_get_functiondef(x.fn::regprocedure);
    if (length(d) - length(replace(d, cond_old, ''))) <> length(cond_old) then
      raise exception '255 되돌리기: % 에서 gone_on 자리를 하나로 찾지 못했다', x.fn;
    end if;
    d := replace(d, cond_old, cond_new);
    if x.detail then
      if (length(d) - length(replace(d, seen_old, ''))) <> length(seen_old) then
        raise exception '255 되돌리기: % 에서 seen_on 을 하나로 찾지 못했다', x.fn;
      end if;
      d := replace(d, seen_old, seen_new);
    end if;
    execute d;
  end loop;
end;
$patch$;

create or replace function public.mfds_permit_validity_current()
returns setof public.mfds_permit_validity
language sql
stable
security definer
set search_path = public
as $$
  select v.* from public.mfds_permit_validity v
    join public.mfds_permit_sync_state s on s.job = 'validity' and v.last_seen_on = (s.state ->> 'full_on')::date
$$;

-- 245 의 넣기·판 닫기(세 칸)
create or replace function public.mfds_permit_validity_upsert(p_rows jsonb, p_today date)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  n_new integer; n_changed integer; n_same integer; bad jsonb;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or p_today is null then
    raise exception 'mfds_permit_validity_upsert: 줄 배열과 날짜가 필요하다';
  end if;
  create temp table if not exists _v (item_seq text, valid_until date, valid_until_raw text, renew_due date, renew_due_raw text, content_sha text) on commit drop;
  truncate _v;
  insert into _v
  select distinct on (x.item_seq) x.item_seq, x.valid_until, nullif(btrim(x.valid_until_raw), ''), x.renew_due, nullif(btrim(x.renew_due_raw), ''), x.content_sha
    from jsonb_to_recordset(p_rows) x(item_seq text, valid_until date, valid_until_raw text, renew_due date, renew_due_raw text, content_sha text)
   order by x.item_seq;
  select coalesce(jsonb_agg(item_seq order by item_seq), '[]'::jsonb) into bad
    from _v where item_seq is null or item_seq !~ '^\d{6,12}$' or content_sha is null or content_sha !~ '^[0-9a-f]{64}$';
  delete from _v where item_seq is null or item_seq !~ '^\d{6,12}$' or content_sha is null or content_sha !~ '^[0-9a-f]{64}$';
  select count(*) filter (where v.item_seq is null), count(*) filter (where v.item_seq is not null and v.content_sha <> x.content_sha),
         count(*) filter (where v.content_sha = x.content_sha)
    into n_new, n_changed, n_same
    from _v x left join public.mfds_permit_validity v using (item_seq);
  insert into public.mfds_permit_validity as v (item_seq, valid_until, valid_until_raw, renew_due, renew_due_raw, first_seen_on, last_seen_on, content_sha)
  select item_seq, valid_until, valid_until_raw, renew_due, renew_due_raw, p_today, p_today, content_sha from _v
  on conflict (item_seq) do update set
    valid_until = excluded.valid_until, valid_until_raw = excluded.valid_until_raw,
    renew_due = excluded.renew_due, renew_due_raw = excluded.renew_due_raw,
    last_seen_on = greatest(v.last_seen_on, excluded.last_seen_on), content_sha = excluded.content_sha,
    updated_at = case when v.content_sha = excluded.content_sha then v.updated_at else now() end;
  return jsonb_build_object('new', n_new, 'changed', n_changed, 'same', n_same, 'n_failed', jsonb_array_length(bad), 'failed', bad);
end;
$$;

drop function if exists public.mfds_permit_validity_finish(date, integer, integer, text[]);
create or replace function public.mfds_permit_validity_finish(p_today date, p_total integer, p_distinct integer)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  prev integer;
  seen integer;
  st jsonb;
begin
  if p_today is null or coalesce(p_total, 0) <= 0 or coalesce(p_distinct, 0) <= 0 or p_distinct > p_total then
    raise exception 'mfds_permit_validity_finish: 받은 수가 이상하다 (%/%)', p_distinct, p_total;
  end if;
  select (s.state ->> 'distinct')::integer into prev from public.mfds_permit_sync_state s where s.job = 'validity';
  if prev is not null and p_distinct < prev * 0.9 then
    raise exception 'mfds_permit_validity_finish: 앞 판(%)보다 품목이 너무 적다 %', prev, p_distinct;
  end if;
  select count(*) into seen from public.mfds_permit_validity v where v.last_seen_on = p_today;
  if seen <> p_distinct then
    raise exception 'mfds_permit_validity_finish: 저장된 품목 %, 받은 품목 %', seen, p_distinct;
  end if;
  st := jsonb_build_object('last_ok', now(), 'full_on', p_today, 'total', p_total, 'distinct', p_distinct,
          'gone', (select count(*) from public.mfds_permit_validity v where v.last_seen_on < p_today));
  insert into public.mfds_permit_sync_state as s (job, state, updated_at) values ('validity', st, now())
  on conflict (job) do update set state = excluded.state, updated_at = excluded.updated_at;
  return st;
end;
$$;

revoke all on function public.mfds_permit_validity_upsert(jsonb, date), public.mfds_permit_validity_finish(date, integer, integer),
  public.mfds_permit_validity_current()
  from public, anon, authenticated, service_role;
grant execute on function public.mfds_permit_validity_upsert(jsonb, date), public.mfds_permit_validity_finish(date, integer, integer) to service_role;

alter table public.mfds_permit_validity drop column if exists gone_on;

commit;
