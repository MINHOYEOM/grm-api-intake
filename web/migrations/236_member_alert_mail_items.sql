-- 236 회원 알림 메일에 소식 줄을 싣는다 (미적용, 대표 승인 뒤). 번호는 파일 이름에만 적는다(바뀔 수 있음).
--
-- 앞선 것: 225 member_alert_inputs. 반환 열은 그대로이고 signals 의 각 줄에 칸을 더하기만 한다(가산).
--   더한 칸: title·title_en·kind·kind_en·src·src_en·published·due — 회원 화면 목록(member_signal_list_for)과 같은 값.
--   products = {name, name_en, n}: 코드·이름이 정확히 맞은 등록 회사 제품(match.seqs)의 이름 하나(가나다 첫째)와 수.
--     check_seqs('확인 필요')는 넣지 않는다. 회사 단위 처분·실사·원료 규제는 match.seqs 가 비어 칸이 없다.
--   12-30: 옛 원칙 '회사·제품·공고 이름은 메일에 넣지 않는다'는 처리방침 예고문에 이 내용이 실리는 것을 전제로 거뒀다.
--   그대로인 것: 메일 주소(링크)·발송 기록 표·공개 실행 기록에는 이름을 남기지 않는다.
--   옛 발송 작업은 더한 칸을 읽지 않으므로 배포 순서와 상관없이 돈다.
-- confirmed 는 늘 빈 배열이다('확인함'을 화면에서 뺐다). 표 member_note 와 그 함수는 그대로 둔다.
-- 표 member_alert_mail 에는 여전히 제목·본문을 저장하지 않는다(열쇠·건수·시그널 id 만).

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
    coalesce((select jsonb_agg(jsonb_strip_nulls(jsonb_build_object('id', g.item -> 'id', 'kind_code', g.item -> 'kind_code', 'match', g.item -> 'match',
          -- 236: 메일의 소식 줄(제목은 원문 그대로, 기관·종류·공개일). 회원 화면 목록과 같은 값이다.
          'title', g.item -> 'title', 'title_en', g.item -> 'title_en', 'kind', g.item -> 'kind', 'kind_en', g.item -> 'kind_en',
          'src', g.item -> 'src', 'src_en', g.item -> 'src_en', 'published', g.item -> 'published', 'due', g.item -> 'due',
          'products', (select case when count(*) > 0 then jsonb_build_object('name', (array_agg(i.item_name order by i.item_name, i.item_seq))[1],
                                'name_en', (array_agg(nullif(btrim(i.item_eng_name), '') order by i.item_name, i.item_seq))[1], 'n', count(distinct i.item_seq)) end
                         from jsonb_array_elements_text(coalesce(g.item #> '{match,seqs}', '[]'::jsonb)) ms(seq)
                         join public.mfds_permit_item i on i.item_seq = ms.seq)))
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
    -- 236: '확인함'을 화면에서 뺐다(12-30). 칸은 남기고 늘 빈 배열이다 — 발송 작업이 member_note 를 읽지 않는다.
    '[]'::jsonb,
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

commit;
