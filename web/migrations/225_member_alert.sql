-- 회원 시그널 알림 메일 — 보낸 기록과 켬·끔 (미적용, 대표 승인 뒤). 번호는 파일 이름에만 적는다(바뀔 수 있음).
--
-- 앞선 것: 221 회원 표, 222 허가 자료, 224 시그널(member_signal_list_for(uuid, text)·mfds_member_signal.created_at).
-- member_alert_mail: 회원·날짜마다 한 줄이라 하루 한 통을 표가 막는다. keys 는 '시그널|품목|기한 날짜|구간'.
--   이메일 주소, 회사·제품 이름, 메일 본문, 열어 봤는지는 담지 않는다.
-- member_alert_pref: 켬·끔과 언어. 회원이 직접 켠 줄만 보낸다. 줄이 없으면 끔이다.
-- 서버 작업은 회원의 메모를 받지 않는다. member_alert_inputs 가 주는 회원의 표시는 '확인함'을 누른 시그널과 그 날짜뿐이다.
-- 보관: 1년이 지난 보낸 기록은 발송 작업이 지운다(member_alert_prune). 담긴 기한이 아직 남은 줄은 그 기한까지 둔다.
-- 탈퇴(on delete cascade)와 한꺼번에 지우기(member_data_clear) 때 함께 지워진다.

begin;

create table public.member_alert_mail (
  user_id    uuid not null references auth.users(id) on delete cascade,
  day        date not null,
  status     text not null check (status in ('sending', 'sent', 'delivered', 'bounced', 'blocked', 'failed')),
  reason     text check (reason in ('bounce', 'unsubscribed')),
  keys       text[] not null check (cardinality(keys) > 0),
  counts     jsonb not null check (jsonb_typeof(counts) = 'object'),
  items      jsonb not null check (jsonb_typeof(items) = 'array'),
  message_id text check (char_length(message_id) <= 300),
  created_at timestamptz not null default now(),
  primary key (user_id, day)
);
create index member_alert_mail_open_idx on public.member_alert_mail (day) where status in ('sending', 'sent');

create table public.member_alert_pref (
  user_id    uuid primary key references auth.users(id) on delete cascade,
  enabled    boolean not null default false,
  lang       text not null default 'ko' check (lang in ('ko', 'en')),
  enabled_at timestamptz,                 -- 마지막으로 켠 때(동의한 때)
  updated_at timestamptz not null default now()
);

comment on table public.member_alert_mail is '회원 알림 메일의 보낸 기록. 본인과 발송 작업만. 이메일·이름 없음.';
comment on table public.member_alert_pref is '회원 알림 메일 켬·끔과 언어. 본인과 발송 작업만.';

alter table public.member_alert_mail enable row level security;
alter table public.member_alert_pref enable row level security;
create policy member_alert_mail_select_own on public.member_alert_mail for select to authenticated using ((select auth.uid()) = user_id);
create policy member_alert_mail_delete_own on public.member_alert_mail for delete to authenticated using ((select auth.uid()) = user_id);
create policy member_alert_pref_select_own on public.member_alert_pref for select to authenticated using ((select auth.uid()) = user_id);
create policy member_alert_pref_insert_own on public.member_alert_pref for insert to authenticated with check ((select auth.uid()) = user_id);
create policy member_alert_pref_update_own on public.member_alert_pref for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy member_alert_pref_delete_own on public.member_alert_pref for delete to authenticated using ((select auth.uid()) = user_id);

revoke all on public.member_alert_mail, public.member_alert_pref from public, anon, authenticated, service_role;
grant select, delete on public.member_alert_mail to authenticated;
grant select, insert, delete on public.member_alert_pref to authenticated;
grant update (enabled, lang, enabled_at, updated_at) on public.member_alert_pref to authenticated;
grant select, insert, update on public.member_alert_mail to service_role;
grant select on public.member_alert_pref to service_role;

-- 발송 작업의 입력. 알림을 직접 켰고, 회사를 등록했고, 메일 주소를 확인한 회원만. 번호 순서로 p_limit 명씩.
create function public.member_alert_inputs(p_after uuid default null, p_limit integer default 20)
returns table (user_id uuid, lang text, since date, signals jsonb, active jsonb, seen jsonb,
               confirmed jsonb, told jsonb, lost jsonb, starts jsonb)
language sql stable security definer set search_path = '' as $$
  with who as (
    select m.user_id as uid, p.lang, p.enabled_at, greatest(max(m.created_at), p.enabled_at) as joined
      from public.member_item m
      join public.member_alert_pref p on p.user_id = m.user_id and p.enabled
      join auth.users u on u.id = m.user_id and u.email_confirmed_at is not null
     where m.kind = 'company' and (p_after is null or m.user_id > p_after)
     group by m.user_id, p.lang, p.enabled_at order by m.user_id
     limit least(greatest(coalesce(p_limit, 20), 1), 100)
  ), firm as (
    -- 회사마다의 시작 = 켠 때와 그 회사를 등록한 때 가운데 늦은 쪽(허가번호가 여럿이면 마지막 것). 회사를 더해도 다른 회사의 시작은 그대로다.
    select w.uid, split_part(m.item_key, '|', 1) as k, greatest(max(m.created_at), w.enabled_at) as start_at
      from who w join public.member_item m on m.user_id = w.uid and m.kind = 'company'
     group by w.uid, split_part(m.item_key, '|', 1), w.enabled_at
  ), sig as materialized (
    -- 줄의 시작 = 걸린 등록 회사(firm_keys) 가운데 가장 먼저 시작한 회사. 회사를 모르는 줄은 회원의 시작(joined).
    select w.uid, s.item, coalesce((select min(f.start_at) from firm f where f.uid = w.uid
             and case when jsonb_typeof(s.item -> 'firm_keys') = 'array' then s.item -> 'firm_keys' ? f.k end), w.joined) as start_at
      from who w cross join lateral jsonb_array_elements(public.member_signal_list_for(w.uid) -> 'items') s(item)
  ), seqs as (
    select distinct g.uid, q.seq
      from sig g cross join lateral (
        select jsonb_array_elements_text(coalesce(g.item #> '{match,seqs}', '[]'::jsonb))
        union all select jsonb_array_elements_text(coalesce(g.item #> '{match,check_seqs}', '[]'::jsonb))) q(seq)
  )
  select w.uid, w.lang, (w.joined at time zone 'Asia/Seoul')::date,
    coalesce((select jsonb_agg(jsonb_strip_nulls(jsonb_build_object('id', g.item -> 'id', 'kind_code', g.item -> 'kind_code', 'match', g.item -> 'match'))
        || case when g.item ? 'stages' then jsonb_build_object('stages', g.item -> 'stages') else '{}'::jsonb end)
      from sig g where g.uid = w.uid), '[]'::jsonb),
    coalesce((select jsonb_agg(q.seq) from seqs q join public.mfds_permit_item i on i.item_seq = q.seq
      where q.uid = w.uid and btrim(i.cancel_name) = '정상'), '[]'::jsonb),
    -- 그 회사를 등록하고 알림을 켜기 전부터 있던 시그널은 화면에서 본 것이다. 오래된 것은 기록을 지운 뒤에도 새것이 되지 않게 함께 뺀다.
    -- 들어온 때는 목록의 added_at, 없으면 시그널 표의 created_at. 둘 다 모르면 새것으로 치지 않는다(과거 회수·처분이 한꺼번에 나가지 않게).
    -- 회수·처분은 공개된 지 90일이 넘었으면 늦게 들어왔어도 새것이 아니다(옛 자료를 채워 넣은 것).
    -- 실사(inspection)는 줄의 시작(start_at)이 든 날(KST)부터 공개된 것만 새것이다. 공개일(식약처 게시판 등록일)을 모르면 새것으로 치지 않는다.
    coalesce((select jsonb_agg(g.item -> 'id') from sig g
      left join public.mfds_member_signal d on d.id = g.item ->> 'id'
      cross join lateral (select coalesce((g.item ->> 'added_at')::timestamptz, d.created_at) as at) a
      where g.uid = w.uid and (a.at is null or a.at <= g.start_at or a.at < now() - interval '330 days'
        or (g.item ->> 'kind_code' in ('recall', 'action')
            and left(g.item ->> 'published', 10) < ((now() at time zone 'Asia/Seoul')::date - 90)::text)
        or (g.item ->> 'kind_code' = 'inspection'
            and coalesce(left(g.item ->> 'published', 10), '') < ((g.start_at at time zone 'Asia/Seoul')::date)::text))), '[]'::jsonb),
    -- 확인함(done, 예전 값 not_applicable 도 같다)을 누른 시그널과 누른 날
    coalesce((select jsonb_agg(jsonb_build_object('signal', n.signal_id, 'day', (n.updated_at at time zone 'Asia/Seoul')::date))
      from public.member_note n join sig g on g.uid = n.user_id and g.item ->> 'id' = n.signal_id
      where n.user_id = w.uid and n.status in ('done', 'not_applicable')), '[]'::jsonb),
    coalesce((select jsonb_agg(distinct k) from public.member_alert_mail a, unnest(a.keys) k
      where a.user_id = w.uid and a.status in ('sending', 'sent', 'delivered')), '[]'::jsonb),
    coalesce((select jsonb_agg(distinct k) from public.member_alert_mail a, unnest(a.keys) k
      where a.user_id = w.uid and a.status in ('bounced', 'blocked')), '[]'::jsonb),
    -- 품목마다의 시작한 날: 그 품목 회사의 시작. 지난 기한은 이 날 뒤의 것만 알린다.
    coalesce((select jsonb_object_agg(q.seq, (f.start_at at time zone 'Asia/Seoul')::date)
      from seqs q join public.mfds_permit_item i on i.item_seq = q.seq join firm f on f.uid = q.uid and f.k = i.entp_key
      where q.uid = w.uid), '{}'::jsonb)
  from who w
  order by w.uid
$$;

-- 마이페이지의 '알림 메일'과 '메일로 받지 못한 알림'. 마지막으로 닿은 날 뒤에 닿지 못한 것만.
-- 제목은 저장하지 않고 회원의 시그널 목록에서 그때 읽는다(안쪽 함수라 소유자 권한으로 돈다. 회원은 auth.uid() 로만 정한다).
-- 목록은 닿지 못한 것이 있을 때만 읽는다.
create function public.member_alert_status() returns jsonb
language sql stable security definer set search_path = '' as $$
  with mine as (
    select m.day, m.status, m.reason, m.items from public.member_alert_mail m where m.user_id = auth.uid()
  ), ok as (select max(day) as day from mine where status in ('sent', 'delivered')),
  lost as (
    select m.* from mine m, ok where m.status in ('bounced', 'blocked') and (ok.day is null or m.day > ok.day)
  ), title as materialized (
    select t.v ->> 'id' as id, t.v ->> 'title' as title, t.v ->> 'title_en' as title_en
      from jsonb_array_elements(case when exists (select 1 from lost)
             then public.member_signal_list_for(auth.uid()) -> 'items' else '[]'::jsonb end) t(v)
  )
  select jsonb_build_object(
    'enabled', coalesce((select p.enabled from public.member_alert_pref p where p.user_id = auth.uid()), false),
    'lang', coalesce((select p.lang from public.member_alert_pref p where p.user_id = auth.uid()), 'ko'),
    'last_ok', (select day from ok),
    'lost_since', (select min(day) from lost), 'lost_count', (select count(*) from lost),
    'reason', (select reason from lost order by day desc limit 1),
    'lost', coalesce((select jsonb_agg(jsonb_build_object('day', l.day, 'items', (
        select coalesce(jsonb_agg(i.v || jsonb_build_object('title', s.title, 'title_en', s.title_en) order by i.n), '[]'::jsonb)
          from jsonb_array_elements(l.items) with ordinality i(v, n)
          left join title s on s.id = i.v ->> 'signal')) order by l.day desc) from lost l), '[]'::jsonb))
$$;

-- 답: {enabled, reason}. reason 은 이 주소에 마지막으로 닿지 못한 까닭(없으면 null). 켜 두어도 주소가 막혀 있으면 메일은 가지 않는다.
create function public.member_alert_set(p_enabled boolean, p_lang text default null) returns jsonb
language plpgsql security invoker set search_path = '' as $$
begin
  if auth.uid() is null then raise exception 'member_alert: sign in' using errcode = '42501'; end if;
  if p_enabled is null or (p_lang is not null and p_lang not in ('ko', 'en')) then
    raise exception 'member_alert: bad value' using errcode = '22023'; end if;
  insert into public.member_alert_pref as p (user_id, enabled, lang, enabled_at)
  values (auth.uid(), p_enabled, coalesce(p_lang, 'ko'), case when p_enabled then now() end)
  on conflict (user_id) do update set enabled = excluded.enabled, lang = coalesce(p_lang, p.lang), updated_at = now(),
    enabled_at = case when excluded.enabled and not p.enabled then now() else p.enabled_at end;
  return jsonb_build_object('enabled', p_enabled, 'reason', public.member_alert_status() -> 'reason');
end $$;

-- 1년 지난 보낸 기록을 지운다. 열쇠의 셋째 칸이 기한 날짜다. 남은 기한이 하나라도 있으면 그 줄은 둔다.
create function public.member_alert_prune() returns integer
language plpgsql volatile security definer set search_path = '' as $$
declare n integer; today date := (now() at time zone 'Asia/Seoul')::date;
begin
  delete from public.member_alert_mail m
   where m.day < today - 365
     and not exists (select 1 from unnest(m.keys) k where split_part(k, '|', 3) >= today::text);
  get diagnostics n = row_count;
  return n;
end $$;

-- 221 의 한꺼번에 지우기에 두 표를 더한다. 다시 등록하면 알림도 다시 켜야 온다.
create or replace function public.member_data_clear() returns integer
language plpgsql security invoker set search_path = '' as $$
declare a integer; b integer;
begin
  if auth.uid() is null then raise exception 'member_data: sign in' using errcode = '42501'; end if;
  delete from public.member_item m where m.user_id = auth.uid();
  get diagnostics a = row_count;
  delete from public.member_note m where m.user_id = auth.uid();
  get diagnostics b = row_count;
  delete from public.member_alert_mail m where m.user_id = auth.uid();
  delete from public.member_alert_pref m where m.user_id = auth.uid();
  return a + b;
end $$;

revoke all on function
  public.member_alert_inputs(uuid, integer), public.member_alert_prune(), public.member_alert_status(), public.member_alert_set(boolean, text)
  from public, anon, authenticated, service_role;
grant execute on function public.member_alert_inputs(uuid, integer), public.member_alert_prune() to service_role;
grant execute on function public.member_alert_status(), public.member_alert_set(boolean, text) to authenticated;

commit;
