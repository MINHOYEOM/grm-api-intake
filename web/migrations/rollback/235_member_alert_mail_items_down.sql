-- 235 되돌리기: member_alert_inputs 를 225 의 본문으로.
begin;

create or replace function public.member_alert_inputs(p_after uuid default null, p_limit integer default 20)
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

revoke all on function public.member_alert_inputs(uuid, integer) from public, anon, authenticated, service_role;
grant execute on function public.member_alert_inputs(uuid, integer) to service_role;

drop function if exists public.member_ingr_hit(jsonb, text, text);
drop function if exists public.member_ingr_rule(jsonb);
drop function if exists public.member_ingr_graded(text, jsonb);
drop function if exists public.member_ingr_parts(text);
drop function if exists public.member_ingr_key(text);


commit;
