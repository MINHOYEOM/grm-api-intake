-- 256 품목 유효기간: 바뀌지 않은 줄은 매일 다시 쓰지 않는다 (2027-01-01, 미적용 — 1월 2일 19:07 첫 예약 받기 뒤, 받기 도구와 함께 적용)
--
-- 245 는 지문이 같아도 줄마다 본 날(last_seen_on)을 옮겨, 바뀐 것이 없는 날에도 6만여 줄을 모두 다시 썼다.
-- ① 표에 gone_on(끝까지 받은 판에 없었던 날)을 더한다. 화면은 gone_on 이 빈 줄만 쓴다.
--   지금 판(full_on)보다 앞서 본 줄은 이미 빠진 줄이라 gone_on = full_on 으로 적는다. 나머지는 비운다.
-- ② 넣기: 새 줄과 지문이 바뀐 줄만 쓴다(넣기와 고치기를 나눠, 같은 줄은 잠그지도 않는다)(last_seen_on = 마지막으로 쓴 날). 빠졌다 돌아온 줄은 gone_on 을 비운다. 같은 줄은 쓰지 않는다.
-- ③ 판 닫기 mfds_permit_validity_finish(p_today, p_total, p_distinct, p_seqs): 받은 품목코드를 한 번에 받아,
--   그 밖의 줄에만 gone_on 을 적는다. gone_on 이 빈 줄 수가 받은 수와 다르거나 앞 판의 90% 아래면 멈추고 아무것도 적지 않는다.
--   245 의 세 칸 판 닫기는 지운다(옛 받기 도구는 판을 닫지 못하고 실패한다 — 확인 시각이 밀려 late 로 보인다).
-- ④ 기한 줄·품목 상세: 판 날짜 대신 gone_on 이 빈 줄(끝까지 받은 판이 하나라도 있을 때). 두 함수는 그 자리만 바꾼다 —
--   자리가 없거나 둘이면 멈추고 아무것도 바꾸지 않는다. 이미 들어 있으면 그대로 둔다.
-- 받기 도구 mfds_validity_sync.py 는 같은 PR 에서 p_seqs 를 보낸다. 되돌리기: rollback/256_mfds_permit_validity_no_rewrite_down.sql

begin;

alter table public.mfds_permit_validity add column if not exists gone_on date;
update public.mfds_permit_validity v set gone_on = (s.state ->> 'full_on')::date
  from public.mfds_permit_sync_state s
 where s.job = 'validity' and v.gone_on is null and v.last_seen_on < (s.state ->> 'full_on')::date;

create or replace function public.mfds_permit_validity_upsert(p_rows jsonb, p_today date)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  n_new integer; n_changed integer; n_same integer; n_back integer; bad jsonb;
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
         count(*) filter (where v.content_sha = x.content_sha), count(*) filter (where v.content_sha = x.content_sha and v.gone_on is not null)
    into n_new, n_changed, n_same, n_back
    from _v x left join public.mfds_permit_validity v using (item_seq);
  -- 같은 줄은 건드리지 않는다. on conflict ... do update where 는 조건이 거짓이어도 줄마다 잠금을 WAL 에 남긴다(6만 줄 3.3MB) — 넣기와 고치기를 나눈다
  update public.mfds_permit_validity v set
    valid_until = x.valid_until, valid_until_raw = x.valid_until_raw, renew_due = x.renew_due, renew_due_raw = x.renew_due_raw,
    last_seen_on = greatest(v.last_seen_on, p_today), content_sha = x.content_sha, gone_on = null,
    updated_at = case when v.content_sha = x.content_sha then v.updated_at else now() end
    from _v x
   where v.item_seq = x.item_seq and (v.content_sha <> x.content_sha or v.gone_on is not null);
  insert into public.mfds_permit_validity (item_seq, valid_until, valid_until_raw, renew_due, renew_due_raw, first_seen_on, last_seen_on, content_sha)
  select x.item_seq, x.valid_until, x.valid_until_raw, x.renew_due, x.renew_due_raw, p_today, p_today, x.content_sha
    from _v x where not exists (select 1 from public.mfds_permit_validity v where v.item_seq = x.item_seq)
  on conflict (item_seq) do nothing;
  return jsonb_build_object('new', n_new, 'changed', n_changed, 'same', n_same, 'back', n_back, 'n_failed', jsonb_array_length(bad), 'failed', bad);
end;
$$;

drop function if exists public.mfds_permit_validity_finish(date, integer, integer);
create or replace function public.mfds_permit_validity_finish(p_today date, p_total integer, p_distinct integer, p_seqs text[])
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  prev integer;
  alive integer;
  n_gone integer;
  st jsonb;
begin
  if p_today is null or coalesce(p_total, 0) <= 0 or coalesce(p_distinct, 0) <= 0 or p_distinct > p_total then
    raise exception 'mfds_permit_validity_finish: 받은 수가 이상하다 (%/%)', p_distinct, p_total;
  end if;
  if (select count(distinct k) from unnest(p_seqs) k where k is not null) <> p_distinct then
    raise exception 'mfds_permit_validity_finish: 품목코드 %개, 받은 품목 %', coalesce(cardinality(p_seqs), 0), p_distinct;
  end if;
  select (s.state ->> 'distinct')::integer into prev from public.mfds_permit_sync_state s where s.job = 'validity';
  if prev is not null and p_distinct < prev * 0.9 then
    raise exception 'mfds_permit_validity_finish: 앞 판(%)보다 품목이 너무 적다 %', prev, p_distinct;
  end if;
  create temp table if not exists _seen (item_seq text primary key) on commit drop;
  truncate _seen;
  insert into _seen select distinct k from unnest(p_seqs) k where k is not null;
  update public.mfds_permit_validity v set gone_on = p_today
   where v.gone_on is null and not exists (select 1 from _seen s where s.item_seq = v.item_seq);
  get diagnostics n_gone = row_count;
  select count(*) into alive from public.mfds_permit_validity v where v.gone_on is null;
  if alive <> p_distinct then
    raise exception 'mfds_permit_validity_finish: 저장된 품목 %, 받은 품목 %', alive, p_distinct;   -- 위의 gone_on 도 함께 되돌린다
  end if;
  st := jsonb_build_object('last_ok', now(), 'full_on', p_today, 'total', p_total, 'distinct', p_distinct, 'gone_now', n_gone,
          'gone', (select count(*) from public.mfds_permit_validity v where v.gone_on is not null));
  insert into public.mfds_permit_sync_state as s (job, state, updated_at) values ('validity', st, now())
  on conflict (job) do update set state = excluded.state, updated_at = excluded.updated_at;
  return st;
end;
$$;

-- 지금 쓰는 판의 줄. ★다른 함수 안에서 부르지 않는다(245 머리말)
create or replace function public.mfds_permit_validity_current()
returns setof public.mfds_permit_validity
language sql
stable
security definer
set search_path = public
as $$
  select v.* from public.mfds_permit_validity v
   where v.gone_on is null and exists (select 1 from public.mfds_permit_sync_state s where s.job = 'validity' and s.state ? 'full_on')
$$;

do $patch$
declare
  cond_old text := $t$v.last_seen_on >= (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity')$t$;
  cond_new text := $t$v.gone_on is null and exists (select 1 from public.mfds_permit_sync_state s where s.job = 'validity' and s.state ? 'full_on')$t$;
  seen_old text := $t$'seen_on', v.last_seen_on)$t$;
  seen_new text := $t$'seen_on', (select (s.state ->> 'full_on')::date from public.mfds_permit_sync_state s where s.job = 'validity'))$t$;
  x record;
  d text;
begin
  for x in select * from (values ('public.member_signal_renewals(text[])', false), ('public.mfds_permit_item_detail(text)', true)) v(fn, detail) loop
    d := pg_get_functiondef(x.fn::regprocedure);
    if position('v.gone_on is null' in d) > 0 then
      continue;   -- 한 번 더 실행
    end if;
    if (length(d) - length(replace(d, cond_old, ''))) <> length(cond_old) then
      raise exception '256: % 에서 판 날짜 견주기를 하나로 찾지 못했다', x.fn;
    end if;
    d := replace(d, cond_old, cond_new);
    if x.detail then
      if (length(d) - length(replace(d, seen_old, ''))) <> length(seen_old) then
        raise exception '256: % 에서 seen_on 을 하나로 찾지 못했다', x.fn;
      end if;
      d := replace(d, seen_old, seen_new);
    end if;
    execute d;
  end loop;
end;
$patch$;

revoke all on function public.mfds_permit_validity_upsert(jsonb, date), public.mfds_permit_validity_finish(date, integer, integer, text[]),
  public.mfds_permit_validity_current()
  from public, anon, authenticated, service_role;
grant execute on function public.mfds_permit_validity_upsert(jsonb, date), public.mfds_permit_validity_finish(date, integer, integer, text[]) to service_role;

commit;
